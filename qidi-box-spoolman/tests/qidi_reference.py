"""Offline smoke test with the reference QIDI Klipper source tree.

Run with a local clone of QIDITECH/QIDI_Q2. The only file writes go into
a temporary directory. The fake printer never opens a connection.
"""
import contextlib
from collections import defaultdict
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if len(sys.argv) != 2:
    raise SystemExit('Usage: python -B tests/qidi_reference.py /path/to/QIDI_Q2/klipper/klippy')
KLIPPY = Path(sys.argv[1]).resolve(strict=True)
for module in ('gcode.py', 'configfile.py', 'extras/gcode_macro.py', 'extras/delayed_gcode.py',
               'extras/save_variables.py'):
    if not (KLIPPY / module).is_file():
        raise SystemExit('Missing ' + module)
sys.path[:0] = [str(KLIPPY), str(KLIPPY / 'extras')]
import configfile
import delayed_gcode
import gcode
import gcode_macro
import save_variables


class Printer:
    command_error = gcode.CommandError
    config_error = configfile.error
    NEVER = 1e15

    def __init__(self, path):
        self.events = defaultdict(list)
        self.objects = {'print_stats': self, 'webhooks': self}
        self.calls, self.out = [], []
        self.state = 'standby'
        self.g = self.objects['gcode'] = gcode.GCodeDispatch(self)
        self.g.register_output_handler(self.out.append)
        config = configfile.PrinterConfig(self)
        text = (ROOT / 'spoolman_qidi.cfg').read_text(encoding='utf-8')
        self.config = config._build_config_wrapper(
            f'[save_variables]\nfilename: {path}\n{text}', 'offline.cfg')
        self.objects['gcode_macro'] = gcode_macro.load_config(self.config)
        modules = {'delayed_gcode': delayed_gcode, 'gcode_macro': gcode_macro,
                   'save_variables': save_variables}
        for section in self.config.fileconfig.sections():
            mod = modules[section.split()[0]]
            loader = mod.load_config if section == 'save_variables' else mod.load_config_prefix
            self.objects[section] = loader(self.config.getsection(section))
        for handler in self.events['klippy:ready']:
            handler()
        self.objects['delayed_gcode _QIDI_SPOOL_BOOT']._gcode_timer_event(0.5)
        self.tick()

    def get_start_args(self):
        return {}

    def register_event_handler(self, key, fn):
        self.events[key].append(fn)

    def get_reactor(self):
        return self

    def mutex(self):
        return contextlib.nullcontext()

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def load_object(self, config, name):
        return self.objects[name]

    def monotonic(self):
        return time.monotonic()

    def register_timer(self, fn, when):
        return fn, when

    def update_timer(self, handler, wake):
        self.scheduled = wake

    def invoke_shutdown(self, msg):
        raise AssertionError(msg)

    def send_event(self, *args):
        raise AssertionError(args)

    def get_status(self, eventtime):
        return {'state': self.state}

    def call_remote_method(self, method, spool_id):
        assert method == 'spoolman_set_active_spool'
        self.calls.append(spool_id)

    def tick(self):
        assert self.objects['delayed_gcode _QIDI_SPOOL_TICK']._gcode_timer_event(12) == 13

    def run(self, cmd):
        self.g.run_script(cmd)


with tempfile.TemporaryDirectory(dir='.') as tmp:
    path = Path(tmp) / 'vars.cfg'
    if '#' in str(path) or ';' in str(path):
        raise SystemExit('Run from a path without Klipper comment characters')
    path.write_text("""[Variables]
box1_slot1__spool_id = 100
box1_slot2__spool_id = 101
box1_slot3__spool_id = 102
box1_slot4__spool_id = 103
box_count = 2
enable_box = 1
last_load_slot = 'slot3'
slot0 = 1
slot1 = 1
slot2 = 3
slot3 = 2
slot4 = 0
slot_sync = 'slot3'
value_t0 = 'slot3'
value_t1 = 'slot2'
value_t2 = 'slot2'
value_t3 = 'slot3'
""")
    old = path.read_bytes()
    p = Printer(path)
    p.run('QIDI_SPOOL_STATUS')
    assert 'expected=103' in p.out[-1]
    assert p.calls == [103] and old == path.read_bytes()
    p.state = 'printing'
    for _ in range(300):
        p.tick()
    assert p.calls == [103, 103] and old == path.read_bytes()
    retry = p.objects['delayed_gcode _QIDI_SPOOL_RECHECK']
    assert retry._gcode_timer_event(35.5) == p.NEVER
    assert p.calls == [103, 103, 103] and old == path.read_bytes()
    for i in (118, 119, None):
        p.run(f'SET_GCODE_VARIABLE MACRO=BOX1_SLOT4 VARIABLE=spool_id VALUE={i}\n'
              f'SAVE_VARIABLE VARIABLE=BOX1_SLOT4__SPOOL_ID VALUE={i}')
        p.tick()
        assert p.calls[-1] == i
        p = Printer(path)
        assert p.calls == [i]
    p.run('SET_GCODE_VARIABLE MACRO=BOX2_SLOT1 VARIABLE=spool_id VALUE=120\n'
          'SAVE_VARIABLE VARIABLE=box2_slot1__spool_id VALUE=120')
    p.tick()
    p.run("SAVE_VARIABLE VARIABLE=slot3 VALUE=1\n"
          "SAVE_VARIABLE VARIABLE=slot4 VALUE=2\n"
          "SAVE_VARIABLE VARIABLE=last_load_slot VALUE=\"'slot4'\"\n"
          "SAVE_VARIABLE VARIABLE=slot_sync VALUE=\"'slot4'\"")
    p.run('QIDI_SPOOL_SYNC')
    assert p.calls[-1] == 120
    p = Printer(path)
    assert p.calls == [120]
    p.run('SAVE_VARIABLE VARIABLE=slot4 VALUE=1')
    p.tick()
    assert p.calls[-1] is None
    print('QIDI Klipper reference checks passed with simulated hardware and Moonraker.')
