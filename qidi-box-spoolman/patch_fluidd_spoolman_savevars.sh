#!/bin/sh
# Optional Fluidd 1.30.x workaround for fluidd-core/fluidd#1563.
# No arguments means inspect only. Debian / Python 3.8+.
exec python3 - "$@" <<'PY'
import argparse
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import urlsplit


OLD = b'SAVE_VARIABLE VARIABLE=${this.targetMacro.toUpperCase()}__SPOOL_ID VALUE='
NEW = b'SAVE_VARIABLE VARIABLE=${this.targetMacro.toLowerCase()}__spool_id VALUE='


class Index(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag != 'script' or not attrs.get('src'):
            return
        src = urlsplit(attrs['src'])
        if src.netloc or src.scheme:
            return
        path = re.fullmatch(r'(?:\./|/)?(assets/index-[\w-]+\.js)', src.path)
        if path:
            self.scripts.append((path.group(1), 'integrity' in attrs))


def entrypoint(root):
    page = Index()
    page.feed((root / 'index.html').read_text(encoding='utf-8'))
    if len(page.scripts) != 1:
        raise SystemExit('Expected exactly one local Fluidd index bundle. No change.')
    name, protected = page.scripts[0]
    path = root / name
    if path.resolve() != path or not path.is_file() or protected:
        raise SystemExit('Missing, linked or integrity-protected bundle. No change.')
    return path


def replace(path, previous, data):
    meta = path.stat()
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        if hasattr(os, 'chown'):
            os.chown(temp.name, meta.st_uid, meta.st_gid)
        shutil.copymode(path, temp.name)
        if path.read_bytes() != previous:
            raise SystemExit('File changed during inspection. No replacement.')
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description='Inspect or patch QIDI Fluidd Spoolman persistence')
    parser.add_argument('--root', type=Path, default=Path('/home/mks/fluidd'))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check', action='store_true', help='inspect only (default)')
    modes.add_argument('--apply', action='store_true', help='back up and patch the exact match')
    modes.add_argument('--restore', type=Path, metavar='BACKUP', help='undo this exact patch only')
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    path = entrypoint(root)
    original = path.read_bytes()
    print('Indexed bundle:', path)
    counts = original.count(OLD), original.count(NEW)
    if counts not in ((1, 0), (0, 1)) or original.lower().count(b'__spool_id') != 1:
        raise SystemExit('Unknown, duplicate or mixed signature. No change.')
    fixed = counts == (0, 1)
    print('Lowercase fix present.' if fixed else 'Uppercase save detected.')
    if not (args.apply or args.restore) or (fixed and args.apply):
        return
    if any(Path(str(path) + ext).exists() for ext in ('.gz', '.br')):
        raise SystemExit('Precompressed assets exist. No change.')
    if args.restore:
        before = args.restore.read_bytes()
        if not fixed or before != original.replace(NEW, OLD, 1):
            raise SystemExit('Backup does not match this version and patch. No change.')
        replace(path, original, before)
        print('Original restored. Hard-refresh Fluidd.')
        return
    folder = Path(tempfile.mkdtemp(dir=root.parent, prefix='fluidd-spoolman-'))
    backup = folder / path.name
    shutil.copy2(path, backup)
    if backup.read_bytes() != original:
        raise SystemExit('Backup verification failed. No replacement.')
    print('Backup:', backup)
    replace(path, original, original.replace(OLD, NEW, 1))
    print('Patched one save expression. Hard-refresh Fluidd.')


if __name__ == '__main__':
    main()
PY
