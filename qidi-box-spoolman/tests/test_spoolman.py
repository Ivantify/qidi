"""Render the real config using Klipper delimiters and a snapshot per command."""
import ast
import configparser
import copy
from pathlib import Path
import shlex
import unittest

from jinja2 import Environment, StrictUndefined


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'spoolman_qidi.cfg'
ENV = Environment('{%', '%}', '{', '}', undefined=StrictUndefined)


def selector(i):
    return f'BOX{i // 4 + 1}_SLOT{i % 4 + 1}'


def key(i):
    return selector(i).lower() + '__spool_id'


def qidi_save(sv, name, value):
    # QIDI writes sorted case-sensitive keys into a case-folding ConfigParser.
    ini = configparser.ConfigParser()
    ini.add_section('Variables')
    for k, val in sorted({**sv, name: value}.items()):
        ini.set('Variables', k, repr(val))
    sv.clear()
    sv.update({k: ast.literal_eval(v) for k, v in ini.items('Variables')})


class Klipper:
    def __init__(self, saved, source=None):
        cfg = configparser.RawConfigParser(inline_comment_prefixes=(';', '#'))
        cfg.read_string(source or CONFIG.read_text(encoding='utf-8'))
        self.calls, self.saves, self.messages, self.timers = [], [], [], {}
        self.saved = saved
        self.printer = {'save_variables': {'variables': saved}, 'print_stats': {'state': 'standby'}}
        self.scripts = {}
        for section in cfg.sections():
            kind, name = section.split()
            assert kind in ('gcode_macro', 'delayed_gcode')
            if kind == 'gcode_macro':
                self.printer[section] = {k[9:]: ast.literal_eval(v)
                                         for k, v in cfg.items(section) if k.startswith('variable_')}
            else:
                self.timers[name] = float(cfg[section].get('initial_duration', 0))
            assert name not in self.scripts
            self.scripts[name] = ENV.from_string(cfg[section]['gcode'])

    def remote(self, method, spool_id):
        assert method == 'spoolman_set_active_spool'
        assert spool_id is None or type(spool_id) is int and spool_id > 0
        self.calls.append(spool_id)
        return ''

    def run(self, name, **params):
        snapshot = copy.deepcopy(self.printer)
        script = self.scripts[name].render(
            **snapshot.get('gcode_macro ' + name, {}), params=params,
            printer=snapshot, action_call_remote_method=self.remote,
            action_respond_info=lambda s: self.messages.append(s) or '')
        for line in script.splitlines():
            if not line.strip():
                continue
            command, *args = shlex.split(line)
            opts = dict(a.split('=', 1) for a in args)
            if command == 'SET_GCODE_VARIABLE':
                target = self.printer['gcode_macro ' + opts['MACRO']]
                assert opts['VARIABLE'] in target
                target[opts['VARIABLE']] = ast.literal_eval(opts['VALUE'])
            elif command == 'SAVE_VARIABLE':
                k, v = opts['VARIABLE'], ast.literal_eval(opts['VALUE'])
                assert k in {key(i) for i in range(16)}
                self.saves.append((k, v))
                qidi_save(self.saved, k, v)
            elif command == 'UPDATE_DELAYED_GCODE':
                assert opts['ID'] in self.timers
                self.timers[opts['ID']] = float(opts['DURATION'])
            elif command in self.scripts:
                self.run(command, **opts)
            else:
                raise AssertionError(f'unexpected command: {line}')

    def boot(self):
        self.run('_QIDI_SPOOL_BOOT')
        self.tick()

    def tick(self):
        self.run('_QIDI_SPOOL_TICK')

    def select(self, i, value, patched=False):
        self.printer['gcode_macro ' + selector(i)]['spool_id'] = value
        qidi_save(self.saved, key(i) if patched else key(i).upper(), value)

    def load(self, i):
        self.saved.update({f'slot{j}': 2 if i == j else 1 for j in range(16)})
        self.saved.update(last_load_slot=f'slot{i}', slot_sync=f'slot{i}')


class TestSpoolman(unittest.TestCase):
    def setUp(self):
        self.sv = {key(i): 100 + i for i in range(8)}
        self.sv.update({f'value_t{i}': f'slot{7-i}' for i in range(8)})
        self.sv.update(enable_box=1, box_count=2)
        self.k = Klipper(self.sv)
        self.k.load(3)
        self.k.boot()

    def test_single_startup_no_tool_replacements(self):
        self.assertEqual(sum(t > 0 for t in Klipper(self.sv).timers.values()), 1)
        self.assertEqual(self.k.timers['_QIDI_SPOOL_TICK'], 1)
        self.assertEqual(self.k.calls, [103])
        self.assertEqual(self.k.saves, [])
        for i in range(8):
            self.assertNotIn('T' + str(i), self.k.scripts)
            self.assertEqual(self.k.printer['gcode_macro ' + selector(i)]['spool_id'], 100+i)

    def test_boot_recovers_when_first_remote_call_is_lost(self):
        k = Klipper(self.sv)
        k.run('_QIDI_SPOOL_BOOT')
        self.assertEqual(k.timers['_QIDI_SPOOL_TICK'], 12)
        self.assertEqual(k.timers['_QIDI_SPOOL_RECHECK'], 35)
        self.assertEqual(k.calls, [])
        k.remote = lambda method, spool_id: ''
        k.tick()
        self.assertEqual(k.calls, [])
        del k.remote
        k.run('_QIDI_SPOOL_RECHECK')
        k.tick()
        self.assertEqual(k.calls, [103])
        self.assertEqual(k.saves, [])

    def test_boot_recheck_reads_current_slot_and_respects_manual_mode(self):
        self.k.load(6)
        self.k.run('_QIDI_SPOOL_RECHECK')
        self.assertEqual(self.k.calls, [103, 106])
        self.sv['enable_box'] = 0
        self.k.tick()
        self.k.run('_QIDI_SPOOL_RECHECK')
        self.assertEqual(self.k.calls, [103, 106, None])

    def test_all_slots_and_mapping_reset(self):
        for i in range(8):
            self.k.load(i)
            self.k.tick()
            self.assertEqual(self.k.calls[-1], 100+i)
        n = len(self.k.calls)
        self.sv.update({f'value_t{i}': f'slot{i}' for i in range(16)})
        self.k.tick()
        self.assertEqual(len(self.k.calls), n)

    def test_remapped_first_tool_with_multiple_tools_per_slot(self):
        # The job starts with T0 and the fourth position already loaded.
        # Another position has state 3. The T map isn't a permutation.
        self.sv.update(value_t0='slot3', value_t1='slot2', value_t2='slot2',
                       value_t3='slot3', slot2=3, auto_reload_detect=1)
        k = Klipper(self.sv)
        k.boot()
        k.printer['print_stats']['state'] = 'printing'
        k.tick()
        self.assertEqual(k.calls, [103, 103])
        self.assertEqual(k.saves, [])

    def test_alt_reuse_and_resume(self):
        for state in ('printing', 'printing', 'paused', 'printing', 'complete'):
            self.k.printer['print_stats']['state'] = state
            self.k.tick()
        self.assertEqual(self.k.calls, [103, 103, 103])

    def test_failed_change_no_speculation(self):
        self.sv['value_t0'] = 'slot4'
        self.k.tick()
        self.assertEqual(self.k.calls, [103])
        self.sv['last_load_slot'] = 'slot4'
        self.k.tick()
        self.assertEqual(self.k.calls, [103, None])
        self.k.load(4)
        self.k.tick()
        self.assertEqual(self.k.calls[-1], 104)

    def test_unload_ambiguous_unknown_and_invalid(self):
        for bad in ({'slot3': 1}, {'slot4': 2}, {'slot_sync': 'slot2'},
                    {'last_load_slot': 'slot-1'}, {'last_load_slot': 'slot03'},
                    {'last_load_slot': 'slotX'}, {'last_load_slot': None}):
            with self.subTest(bad=bad):
                self.k.load(3)
                self.k.tick()
                self.sv.update(bad)
                self.k.tick()
                self.assertIsNone(self.k.calls[-1])
        self.k.load(4)
        self.sv['box_count'] = 1
        self.k.tick()
        self.assertIsNone(self.k.calls[-1])

    def test_empty_and_invalid_assignments(self):
        for v in (None, 0, -1, '17X', 1.1, True, ''):
            self.sv[key(3)] = v
            k = Klipper(self.sv)
            k.boot()
            self.assertEqual(k.calls, [None])
            self.assertEqual(k.saves, [])

    def test_manual_mode_does_not_override_user(self):
        for flag in ({'box_count': 0}, {'enable_box': 0}, {'last_load_slot': 'slot16'}):
            manual = {**self.sv, **flag}
            k = Klipper(manual)
            k.boot()
            k.run('QIDI_SPOOL_SYNC')
            self.assertEqual(k.calls, [])
        self.sv['enable_box'] = 0
        self.k.tick()
        self.k.tick()
        self.k.run('QIDI_SPOOL_SYNC')
        self.assertEqual(self.k.calls, [103, None])
        self.sv['enable_box'] = 1
        self.k.tick()
        self.assertEqual(self.k.calls[-1], 103)

    def test_old_fluidd_repeated_edits_and_clear(self):
        for value in (500, 300, None):
            old = self.sv[key(3)]
            self.k.select(3, value)
            self.assertEqual(self.sv[key(3)], old)
            self.k.tick()
            self.assertEqual(self.sv[key(3)], value)
            self.assertEqual(self.k.calls[-1], value)
            restarted = Klipper(self.sv)
            restarted.boot()
            self.assertEqual(restarted.calls, [value])
        self.assertEqual(self.k.saves, [(key(3), x) for x in (500, 300, None)])

    def test_lowercase_and_first_save_do_not_write_twice(self):
        del self.sv[key(6)]
        self.k.select(6, 70)
        self.k.tick()
        self.k.select(6, 71, patched=True)
        self.k.select(3, None, patched=True)
        self.k.tick()
        self.assertEqual(self.k.calls, [103, None])
        self.assertEqual(self.k.saves, [])
        self.assertEqual(self.sv[key(6)], 71)

    def test_idle_and_unrelated_saves(self):
        self.sv['unrelated'] = 42
        for _ in range(20):
            self.k.tick()
        self.assertEqual(self.sv['unrelated'], 42)
        self.assertEqual(self.k.calls, [103])
        self.assertEqual(self.k.saves, [])

    def test_force_immediate_and_reconnect(self):
        self.k.load(7)
        self.k.run('QIDI_SPOOL_SYNC')
        self.k.tick()
        self.k.run('QIDI_SPOOL_SYNC')
        self.assertEqual(self.k.calls, [103, 107, 107])

    def test_read_only_status(self):
        self.k.select(3, 333)
        before = copy.deepcopy(self.k.printer)
        self.k.run('QIDI_SPOOL_STATUS')
        self.assertEqual(self.k.printer, before)
        self.assertEqual(self.k.saves, [])
        self.assertEqual(self.k.calls, [103])
        self.assertIn('expected=333', self.k.messages[-1])
        self.assertIn('BOX2_SLOT1 (slot4)', self.k.messages[4])

    def test_one_box_and_more_selectors(self):
        source = CONFIG.read_text(encoding='utf-8')
        short = source[:source.index('[gcode_macro BOX2_SLOT1]')] + source[source.index('# One restore'):]
        k = Klipper(self.sv, short)
        k.load(4)
        k.boot()
        self.assertEqual(k.calls, [None])
        extra = ''.join(f'\n[gcode_macro {selector(i)}]\nvariable_spool_id: None\ngcode:\n'
                        for i in range(8, 16))
        self.sv.update({key(i): 100+i for i in range(8, 16)})
        self.sv['box_count'] = 4
        k = Klipper(self.sv, source + extra)
        k.boot()
        for i in range(16):
            k.load(i)
            k.tick()
            self.assertEqual(k.calls[-1], 100+i)


if __name__ == '__main__':
    unittest.main()
