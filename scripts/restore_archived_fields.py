"""Verify or restore selected field ZIPs stored as members of local backup volumes."""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from zipfile import BadZipFile, ZipFile
import zlib


COLUMNS = ['cycle', 'kind', 'volume', 'member', 'relative_path', 'bytes', 'sha256']
CHUNK = 1024 * 1024


def clean(name: str) -> str:
    """Use the same relative path rules on Windows and POSIX."""
    for component in name.split('/'):
        if (not component or component.endswith((' ', '.'))
                or re.search(r'[\x00-\x1f\\:*?"<>|]', component)
                or re.fullmatch(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:LPT|COM)[0-9¹²³]',
                                component.split('.')[0].rstrip(), re.I)):
            raise ValueError(f'Invalid path component in {name!r}')
    return name


def read_manifest(path: Path) -> list[dict[str, str]]:
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != COLUMNS:
            raise ValueError('Expected CSV header ' + ','.join(COLUMNS))
        rows = list(reader)
    if not rows:
        raise ValueError('Empty manifest')
    seen_paths, seen_ids = set(), set()
    for row in rows:
        if None in row or not all(row.values()):
            raise ValueError('Incomplete or extra CSV columns')
        volume = clean(row['volume'])
        target = clean(row['relative_path'])
        clean(row['member'])
        if '/' in volume or not all(s.lower().endswith('.zip') for s in (volume, target, row['member'])):
            raise ValueError('Expected ZIP volume, ZIP member and ZIP destination')
        if (not re.fullmatch('[1-9][0-9]*', row['cycle']) or row['kind'] not in ('em', 'thermal')
                or not re.fullmatch('[1-9][0-9]*', row['bytes'])
                or not re.fullmatch('[0-9a-f]{64}', row['sha256'])):
            raise ValueError('Invalid cycle, kind, byte count or SHA-256')
        key = (row['cycle'], row['kind'])
        if key in seen_ids or target.casefold() in seen_paths:
            raise ValueError('Duplicate cycle/kind pair or output path')
        seen_ids.add(key)
        seen_paths.add(target.casefold())
    return rows


def child(root: Path, relative: str) -> Path:
    current = root
    for part in clean(relative).split('/'):
        current = current / part
        if current.is_symlink() or (os.name == 'nt' and os.path.lexists(current)
                                    and current.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f'Linked path refused: {current}')
    if not current.resolve().is_relative_to(root):
        raise ValueError(f'Path outside root: {relative}')
    return current


def verify_copy(path: Path, row: dict[str, str]) -> None:
    if not path.is_file() or path.stat().st_size != int(row['bytes']):
        raise ValueError(f'Unexpected file or size: {path}')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != row['sha256']:
            raise ValueError(f'File digest mismatch: {path}')


def transfer(row: dict[str, str], volumes: Path, out: Path | None) -> str:
    volume = child(volumes, row['volume'])
    target = child(out, row['relative_path']) if out is not None else None
    if target is not None and target.exists():
        verify_copy(target, row)
        return 'existing'
    expected = int(row['bytes'])
    digest = hashlib.sha256()
    total = 0
    temp = None
    try:
        with ZipFile(volume) as archive:
            matches = [z for z in archive.infolist() if z.filename == row['member']]
            if len(matches) != 1 or matches[0].file_size != expected:
                raise ValueError('Missing, ambiguous or incorrectly sized ZIP member')
            with archive.open(matches[0]) as source:
                if target is not None:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temp = tempfile.NamedTemporaryFile(dir=target.parent, prefix='.field-', delete=False)
                while chunk := source.read(CHUNK):
                    total += len(chunk)
                    if total > expected:
                        raise ValueError('Member exceeds declared length')
                    digest.update(chunk)
                    if temp is not None:
                        temp.write(chunk)
        if total != expected or digest.hexdigest() != row['sha256']:
            raise ValueError('Archive member digest mismatch')
        if temp is None:
            return 'verified'
        temp.close()
        verify_copy(Path(temp.name), row)
        # Publish one verified file without clobbering a concurrent writer.
        os.link(temp.name, target)
        return 'restored'
    finally:
        if temp is not None:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--volumes', required=True, type=Path)
    parser.add_argument('--cycle', type=int)
    parser.add_argument('--kind', choices=('em', 'thermal'))
    parser.add_argument('--out', type=Path, help='Restore here. Omit to verify archive members only.')
    args = parser.parse_args(argv)
    try:
        rows = read_manifest(args.manifest)
        selected = [r for r in rows if (args.cycle is None or int(r['cycle']) == args.cycle)
                    and (args.kind is None or r['kind'] == args.kind)]
        if not selected:
            raise ValueError('No matching fields')
        volumes = args.volumes.resolve(strict=True)
        out = args.out.resolve() if args.out else None
        if not volumes.is_dir() or (out and (out.is_relative_to(volumes) or volumes.is_relative_to(out))):
            raise ValueError('Use separate archive and output trees')
        for row in selected:
            state = transfer(row, volumes, out)
            print(f"{state} cycle={row['cycle']} kind={row['kind']} bytes={row['bytes']}")
    except (OSError, ValueError, RuntimeError, BadZipFile, csv.Error, EOFError, zlib.error) as error:
        print(f'Field archive error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
