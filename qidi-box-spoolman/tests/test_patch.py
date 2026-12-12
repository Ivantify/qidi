"""Exercise the shipped shell script's Python payload on an isolated fake webroot."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'patch_fluidd_spoolman_savevars.sh'
BODY = SCRIPT.read_text(encoding='utf-8').split("<<'PY'\n", 1)[1].rsplit('\nPY', 1)[0]
OLD = b'SAVE_VARIABLE VARIABLE=${this.targetMacro.toUpperCase()}__SPOOL_ID VALUE='
NEW = b'SAVE_VARIABLE VARIABLE=${this.targetMacro.toLowerCase()}__spool_id VALUE='
SAMPLE = b'a.toUpperCase();\x60' + OLD + b'${this.selectedSpool??"None"}\x60;z.toUpperCase()'


class TestPatch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'fluidd'
        (self.root / 'assets').mkdir(parents=True)
        self.index = self.root / 'index.html'
        self.index.write_text('<script type="module" src="./assets/index-A_b-12.js"></script>')
        self.js = self.root / 'assets/index-A_b-12.js'
        self.js.write_bytes(SAMPLE)
        self.other = self.root / 'assets/index-old.js'
        self.other.write_bytes(SAMPLE)

    def invoke(self, *extra, ok=True):
        args = [sys.executable, '-B', '-']
        body = BODY
        if sys.platform != 'win32' and shutil.which('sh'):
            args, body = ['sh', str(SCRIPT)], None
        result = subprocess.run([*args, '--root', str(self.root), *extra], input=body,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result.stdout

    def test_default_is_inspection_only(self):
        self.assertIn('Uppercase', self.invoke())
        self.assertEqual(self.js.read_bytes(), SAMPLE)
        self.assertEqual(len(list(self.root.parent.iterdir())), 1)

    def test_exact_edit_repeat_and_restore(self):
        self.invoke('--apply')
        self.assertEqual(self.js.read_bytes(), SAMPLE.replace(OLD, NEW))
        self.assertEqual(self.other.read_bytes(), SAMPLE)
        self.assertIn('Lowercase', self.invoke('--apply'))
        backups = list(self.root.parent.glob('fluidd-spoolman-*/*.js'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), SAMPLE)
        self.invoke('--restore', str(backups[0]))
        self.assertEqual(self.js.read_bytes(), SAMPLE)

    def test_reject_unknown_mixed_duplicate(self):
        for sample in (b'', OLD + OLD, NEW + OLD, NEW + NEW, b'__SPOOL_ID', OLD+b'__spool_id'):
            self.js.write_bytes(sample)
            self.invoke('--apply', ok=False)
            self.assertEqual(self.js.read_bytes(), sample)

    def test_reject_mismatched_backup(self):
        self.invoke('--apply')
        self.other.write_bytes(b'not the matching backup')
        self.invoke('--restore', str(self.other), ok=False)
        self.assertEqual(self.js.read_bytes(), SAMPLE.replace(OLD, NEW))

    def test_reject_precompressed_or_unrecognized_index(self):
        br = self.js.with_suffix('.js.br')
        br.write_bytes(b'compressed')
        self.invoke('--apply', ok=False)
        br.unlink()
        for src in ('/unknown.js', 'https://other/assets/index-A_b-12.js',
                    '../assets/index-A_b-12.js'):
            self.index.write_text(f'<script src="{src}"></script>')
            self.invoke('--apply', ok=False)
        self.assertEqual(self.js.read_bytes(), SAMPLE)

    def test_reject_multiple_or_integrity_checked_entries(self):
        tag = self.index.read_text()
        self.index.write_text(tag * 2)
        self.invoke('--apply', ok=False)
        self.index.write_text(tag.replace('<script ', '<script integrity="abc" '))
        self.invoke('--apply', ok=False)
        self.assertEqual(self.js.read_bytes(), SAMPLE)


if __name__ == '__main__':
    unittest.main()
