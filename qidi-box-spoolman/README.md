# QIDI Box spool tracking for Spoolman

Bind each Spoolman ID to a **physical** QIDI Box slot in Fluidd. One Klipper
configuration restores all selectors and follows the slot that QIDI reports as
loaded. Tool remaps, an already-loaded print start and automatic reloads do not
require the slicer to emit an extra T command.

The supplied file exposes eight selectors for two Boxes. On a Q2 with two
Boxes, ALT Config and Fluidd 1.30.4, we verified automatic spool selection
after a Klipper restart, restoration of both Boxes, reassignment and clearing
through Fluidd. All 16 vendor tool commands remained installed. Physical
cross-Box changes, runout, purge timing and Plus4 compatibility still need
hardware testing.

## Before installing

- Confirm that [Moonraker Spoolman](https://moonraker.readthedocs.io/en/latest/configuration/#spoolman)
  is connected. The tracker calls `spoolman_set_active_spool` directly.
  Existing `SET_ACTIVE_SPOOL` and `CLEAR_ACTIVE_SPOOL` macros may stay.
- Klipper needs `[save_variables]`, `[print_stats]` and QIDI's Box state.
  This integration expects `enable_box`, `box_count`, `last_load_slot` and
  `slot0` through `slotN` in the saved variables. A loaded slot has state 2.
  If `slot_sync` exists, it must agree with `last_load_slot`.
- Check the existing physical spool assignments first. At startup the tracker
  can **replace Moonraker's current active spool** with the saved assignment.
  An enabled Box with no unambiguous assigned slot clears the active spool.
- Wait until idle. Back up `printer.cfg`, the previous tracking files and the
  file configured by `[save_variables]`. Do not edit live saved variables.

## Install or migrate

1. Upload [spoolman_qidi.cfg](./spoolman_qidi.cfg) to the configuration root.
2. In `printer.cfg`, replace both old `spoolman_qidi_box1.cfg` and
   `spoolman_qidi_box2.cfg` includes with a single include. Remove any
   duplicate inclusions through wildcards. Keep QIDI's own Box configuration.

   ```ini
   [include box.cfg]
   # Keep any existing [box_control] section.
   [include spoolman_qidi.cfg]
   ```

3. Save and restart Klipper while idle. Wait for Klipper to be ready, then
   allow up to 36 seconds for automatic selection before printing. Existing
   lowercase `box1_slot1__spool_id` through `box2_slot4__spool_id` keys are
   reused. The migration does not copy assignments across Boxes.
4. In Fluidd, open **Spoolman → Change Spool**. Assign actual spools to the
   corresponding selector. An empty selector means unassigned. Wait for
   `QIDI_SPOOL_STATUS` to show matching live and saved values before restarting.
5. Verify the loaded slot and the active spool in Moonraker. No change to
   `PRINT_START`, `M603`, slicer profiles, `T0…T15` or generated Box files is
   required for normal tracking. Remove a legacy unconditional
   `CLEAR_ACTIVE_SPOOL` from M603 only if you added it for the old setup
   and it conflicts with your manual-spool workflow.

| Physical position | Fluidd selector | QIDI value |
| --- | --- | --- |
| Box 1 A–D | BOX1_SLOT1 through BOX1_SLOT4 | slot0 through slot3 |
| Box 2 A–D | BOX2_SLOT1 through BOX2_SLOT4 | slot4 through slot7 |

For one Box, leave the unused selectors empty or remove those four selector
sections. Additional selectors can follow the same naming convention up to
`BOX4_SLOT4`. The scan supports indices 0–15. Boxes 3 and 4 are simulation-only.

## Operation and limits

- `QIDI_SPOOL_STATUS` is read-only. It prints the selector values, saved IDs,
  and tool map for comparison, followed by the expected active ID. The T
  field is a separate mapping entry. It does not identify a slot's owner.
  Check the actual Moonraker ID in Fluidd or at `GET /server/spoolman/spool_id`.
- `QIDI_SPOOL_SYNC` reasserts the current selection. Run it after a Moonraker
  reconnect or manual change to the global active spool. The macro cannot
  confirm delivery of Klipper's remote call.
- While the Box is enabled, exactly one connected slot must report state 2
  and agree with the loaded slot. Empty, conflicting or unassigned states
  request a clear. Leaving Box mode releases an active Box selection once.
  While disabled, disconnected or using external `slot16`, manually selected
  spools are left alone. Check manual mode before extruding.
- Selectors restore at startup. The first scan runs about 12 seconds later.
  A single additional sync at 35 seconds reads the current physical slot
  again in case Moonraker had not registered its remote methods yet.
  The watcher checks once per second when Klipper can run delayed commands.
  After startup it sends requests on transitions, print start/resume or an
  explicit sync. An unchanged scan writes no saved variables.
- During long macros a delayed check can run **after an initial purge**.
  For precise attribution, a host macro can call `QIDI_SPOOL_SYNC` after a
  confirmed load and before extrusion. The integration does not issue motion,
  change heaters, initiate a load or override the vendor's T commands.
- Spoolman measures the extrusion Moonraker observes. The tracker cannot
  correct historic consumption, infer a spool from color or validate an ID
  against the physical roll.

## Fluidd 1.30.x persistence

Older Fluidd builds send an uppercase `SAVE_VARIABLE` key for Spoolman.
On QIDI, a previously saved lowercase key may win, restoring the old spool
on reboot. See [Fluidd PR #1563](https://github.com/fluidd-core/fluidd/pull/1563).

The tracker compares each changed selector to its lowercase saved value and
repairs a mismatch once, including clearing a selection. This requires a scan
before power-off. Updated Fluidd normally needs no extra write.

### Optional frontend patch

Prefer an updated Fluidd build when supported. If the printer still serves
the affected build, [the helper](./patch_fluidd_spoolman_savevars.sh) checks
the exact indexed JavaScript save expression. Run on the printer in the
directory containing the helper. Python 3.8 or newer is required.

```sh
sh patch_fluidd_spoolman_savevars.sh --check
# Only for a confirmed uppercase save
sh patch_fluidd_spoolman_savevars.sh --apply
```

Use `--root /path/to/fluidd` if the active webroot differs from
`/home/mks/fluidd`. Confirm that the indexed filename matches the one your
browser loads. A check reads the on-disk file only. The helper backs up one
bundle outside the webroot, changes one exact expression and leaves an
already-correct bundle alone. It refuses ambiguous signatures, linked
bundles, integrity protection and compressed sidecars on writes.
Hard-refresh Fluidd and confirm the lowercase command in the browser.
To undo this helper's change, use the backup path it printed.

```sh
sh patch_fluidd_spoolman_savevars.sh --restore /path/from/backup/output.js
```

## Validation and rollback

Run `python -m unittest discover -s tests -v` here with Python 3.9+ and Jinja2
installed. The tests render the real configuration with Klipper delimiters,
simulate command snapshots, and exercise the patch on temporary files.

An additional offline smoke test runs the vendor's config parser, G-code
dispatcher, macro and delayed-command handlers, and on-disk save logic.
With Jinja2 and requests installed and a local checkout of
[QIDI_Q2](https://github.com/QIDITECH/QIDI_Q2/tree/3f6bcc8bc295ecf067b45345c5bdb2139b287f17/klipper/klippy),
run `python -B tests/qidi_reference.py /path/to/QIDI_Q2/klipper/klippy`.
Hardware and the Moonraker call are simulated.

On the printer, check startup, a reassignment, a second change, a clear and a
restart with a spare selector. Restore its original value. At the next
supervised job verify reuse of a loaded slot, a cross-Box tool change, the
initial purge and unloading. Record any consumption under the wrong ID.

To roll back, restore the previous includes from your backup while idle and
restart Klipper. Keep the previous files outside auto-included folders until
needed. Confirm the active spool manually after rollback. Only Fluidd's
per-slot keys are persisted. Clearing a slot can leave a key set to `None`.
