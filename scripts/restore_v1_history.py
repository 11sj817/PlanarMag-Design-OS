"""Restore archived Maxwell results and exported fields without overwriting existing files."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'artifacts/archive/PM020-20261229-01a2c024/github'
sys.path.insert(0, str(ARCHIVE))
import restore_pm020 as r12


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--check', action='store_true', help='Check installed members, exit 1 if absent')
    source.add_argument('--github', action='store_true', help='Use the original private R12 release')
    source.add_argument('--from-dir', type=Path, help='Directory of downloaded R12 ZIP assets')
    parser.add_argument('--scope', choices=['results', 'fields', 'all'], default='results',
                        help='R2 result directories, exported field samples, or both plus prior R12 results')
    parser.add_argument('--to', type=Path, default=ROOT)
    parser.add_argument('--asset', help='Restore only the named R12 ZIP subset')
    args = parser.parse_args()
    data = r12.read_index()
    root = r12.long_path(args.to)
    members = {}
    for name, meta in data['files'].items():
        if not name.startswith('artifacts/experiments/') or (args.asset and meta['asset'] != args.asset):
            continue
        if '.aedtresults/' in name:
            if args.scope == 'all' or (args.scope == 'results' and not meta['offload']):
                members[name] = meta
        elif name.endswith('.fld') and args.scope in ('fields', 'all'):
            members[name] = meta
    if not members:
        parser.error('No matching archived Maxwell files')
    with ExitStack() as locks:
        for experiment in sorted({name.split('/')[2] for name in members}):
            target = 'artifacts/experiments/' + experiment
            # The original lock helper addresses the first R12 experiment only.
            r12.EXPERIMENT = target
            locks.enter_context(r12.lock_existing_project(root))
        return r12.restore(args, root, members, data)


if __name__ == '__main__':
    raise SystemExit(main())
