"""Offline round-trip checks. All volumes and manifests are generated in a temporary directory."""
import contextlib
import csv
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    import restore_archived_fields as tool
finally:
    sys.path.pop(0)


class FieldArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.volumes = self.root / 'volumes'
        self.volumes.mkdir()
        self.out = self.root / 'export'
        self.csv = self.root / 'fields.csv'
        self.rows = []
        self.saved = {}
        for cycle, kind in [(1, 'em'), (1, 'thermal'), (2, 'em')]:
            target = f'round-{cycle}/{kind}.zip'
            data = io.BytesIO()
            with ZipFile(data, 'w') as archive:
                archive.writestr('sample.txt', target)
            payload = data.getvalue()
            volume = f'part-{cycle}.zip'
            member = 'source/' + target
            with ZipFile(self.volumes / volume, 'a', ZIP_DEFLATED) as archive:
                archive.writestr(member, payload)
            self.rows.append([cycle, kind, volume, member, target, len(payload), hashlib.sha256(payload).hexdigest()])
            self.saved[target] = payload
        self.save()
        self.args = ['--volumes', str(self.volumes), '--manifest', str(self.csv)]

    def save(self):
        with self.csv.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(tool.COLUMNS)
            writer.writerows(self.rows)

    def invoke(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return tool.main([*self.args, *map(str, args)])

    def test_cli_checks_without_extracting(self):
        before = set(self.root.rglob('*'))
        result = subprocess.run([sys.executable, '-I', '-B', tool.__file__, *self.args],
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count(b'verified cycle='), 3)
        self.assertEqual(set(self.root.rglob('*')), before)

    def test_select_round_and_kind(self):
        self.assertEqual(self.invoke('--cycle', 1, '--kind', 'thermal', '--out', self.out), 0)
        found = [i.relative_to(self.out).as_posix() for i in self.out.rglob('*.zip')]
        self.assertEqual(found, ['round-1/thermal.zip'])
        self.assertEqual((self.out / found[0]).read_bytes(), self.saved[found[0]])

    def test_roundtrip_is_idempotent(self):
        self.assertEqual(self.invoke('--out', self.out), 0)
        ids = [(self.out / n).stat().st_ino for n in self.saved]
        self.assertEqual(self.invoke('--out', self.out), 0)
        self.assertEqual(ids, [(self.out / n).stat().st_ino for n in self.saved])
        for name, data in self.saved.items():
            self.assertEqual((self.out / name).read_bytes(), data)

    def test_conflicting_output_is_preserved(self):
        target = self.out / self.rows[0][4]
        target.parent.mkdir(parents=True)
        target.write_bytes(b'X' * self.rows[0][5])
        self.assertEqual(self.invoke('--out', self.out), 1)
        self.assertEqual(target.read_bytes(), b'X' * self.rows[0][5])

    def test_bad_digest_leaves_no_partial_file(self):
        self.rows[0][-1] = 'a' * 64
        self.save()
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.invoke('--out', self.out), 1)
        self.assertFalse(any(f.is_file() for f in self.out.rglob('*')))

    def test_missing_volume_and_missing_member(self):
        self.rows[0][3] = 'missing.zip'
        self.save()
        self.assertEqual(self.invoke(), 1)
        (self.volumes / 'part-2.zip').unlink()
        self.assertEqual(self.invoke('--cycle', 2), 1)

    def test_ambiguous_member(self):
        with warnings.catch_warnings(), ZipFile(self.volumes / 'part-1.zip', 'a') as archive:
            warnings.simplefilter('ignore', UserWarning)
            archive.writestr(self.rows[0][3], self.saved[self.rows[0][4]])
        self.assertEqual(self.invoke(), 1)

    def test_duplicate_path_or_cycle_kind(self):
        for col in (1, 4):
            original = self.rows[1][col]
            self.rows[1][col] = self.rows[0][col]
            self.save()
            self.assertEqual(self.invoke('--out', self.out), 1)
            self.assertFalse(self.out.exists())
            self.rows[1][col] = original

    def test_invalid_selection_or_overlapping_output(self):
        self.assertEqual(self.invoke('--cycle', 99), 1)
        self.assertEqual(self.invoke('--out', self.volumes / 'extracted'), 1)
        self.assertEqual(self.invoke('--out', self.root), 1)

    def test_paths_and_metadata(self):
        for col, value in [(0, 0), (1, 'other'), (2, '../other.zip'), (3, '/abs.zip'),
                           (4, '../escape.zip'), (4, 'NUL.zip'), (4, 'a:bad.zip'),
                           (4, 'a\\b.zip'), (5, 1), (6, 'invalid')]:
            with self.subTest(col=col, value=value):
                original = self.rows[0][col]
                self.rows[0][col] = value
                self.save()
                self.assertEqual(self.invoke('--out', self.out), 1)
                self.rows[0][col] = original
        self.assertFalse((self.root / 'escape.zip').exists())

    def test_incomplete_manifests(self):
        for body in ('', ','.join(tool.COLUMNS) + '\n', ','.join(tool.COLUMNS) + '\n1,em\n'):
            self.csv.write_text(body, encoding='utf-8')
            self.assertEqual(self.invoke(), 1)


if __name__ == '__main__':
    unittest.main()
