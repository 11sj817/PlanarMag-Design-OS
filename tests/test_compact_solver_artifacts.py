"""Tests for the solver artifact compact-retention helper.

All scenarios run on synthetic run directories inside ``tempfile`` temporary
directories.  The real project ``artifacts/`` tree and databases are never read
or modified.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "compact_solver_artifacts.py"

_spec = importlib.util.spec_from_file_location("compact_solver_artifacts_under_test", SCRIPT)
compact = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules[_spec.name] = compact
_spec.loader.exec_module(compact)

MAX_KEEP = 256
MANIFEST_NAME = "raw_cleanup_manifest.json"

SAMPLE_FILES: dict[str, bytes] = {
    # Kept files (match default patterns and are <= MAX_KEEP bytes).
    "result.json": b'{"k_geom": 1.234}\n',
    "metrics.csv": b"metric,value\nk_geom,1.234\n",
    "notes.md": b"# solver notes\nconverged=true\n",
    "readme.txt": b"solver run summary\n",
    "nested/settings.json": b'{"mesh": "fine", "order": 2}\n',
    # Raw files: oversize JSON (matches pattern but too large) and solver files.
    "oversize_dump.json": b'{"blob": "' + b"x" * 400 + b'"}',
    "project/design.aedt": b"aedt-project-" * 100,
    "project/design.aedtresults/solution.aedtresults": b"results-" * 150,
    "project/design.aedtresults/grid.anc": b"anc-" * 120,
    "project/design.aedtresults/grid.fec": b"fec-" * 120,
    "mesh/coarse.fem": b"fem-" * 120,
    "mesh/coarse.ans": b"ans-" * 120,
    "solver.log": b"log line\n" * 80,
}
KEPT_REL = {
    "result.json",
    "metrics.csv",
    "notes.md",
    "readme.txt",
    "nested/settings.json",
}
RAW_REL = set(SAMPLE_FILES) - KEPT_REL


def _sha256(path: Path) -> str:
    """Independent SHA-256 helper (does not call the implementation under test)."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(4096)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class CompactArtifactTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make_sample_run(self, name: str = "run_sample") -> tuple[Path, dict[str, bytes]]:
        run = self.root / name
        for rel, data in SAMPLE_FILES.items():
            _write(run / rel, data)
        # Pre-existing empty directory not related to any raw deletion.
        (run / "empty_outdir").mkdir(parents=True, exist_ok=True)
        return run, dict(SAMPLE_FILES)

    def assert_run_intact(self, run: Path, files: dict[str, bytes]) -> None:
        for rel, data in files.items():
            path = run / rel
            self.assertTrue(path.is_file(), f"missing: {rel}")
            self.assertEqual(path.read_bytes(), data, f"content changed: {rel}")

    def read_manifest(self, dest: Path) -> dict:
        return json.loads((dest / MANIFEST_NAME).read_text(encoding="utf-8"))


class TestAuditDirectory(CompactArtifactTestBase):
    def test_audit_counts_sizes_extensions_and_top_files_without_writing(self):
        run, files = self.make_sample_run()
        before_dirs = sorted(p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_dir())
        before_hashes = {rel: _sha256(run / rel) for rel in files}

        report = compact.audit_directory(run, top_n=3)

        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(Path(report["path"]), run)
        self.assertEqual(report["file_count"], len(files))
        self.assertEqual(report["total_bytes"], sum(len(v) for v in files.values()))
        self.assertEqual(report["top_limit"], 3)
        self.assertEqual(len(report["top_files"]), 3)

        # Top files sorted by size descending.
        sizes = [entry["size_bytes"] for entry in report["top_files"]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        all_sizes = {rel: len(data) for rel, data in files.items()}
        biggest = max(all_sizes.values())
        self.assertEqual(report["top_files"][0]["size_bytes"], biggest)
        self.assertEqual(report["top_files"][0]["path"], "project/design.aedt")

        # Per-extension buckets aggregated and sorted by total size descending.
        buckets = {b["extension"]: b for b in report["by_extension"]}
        self.assertEqual(buckets[".json"]["file_count"], 3)
        self.assertEqual(
            buckets[".json"]["size_bytes"],
            len(files["result.json"]) + len(files["nested/settings.json"]) + len(files["oversize_dump.json"]),
        )
        self.assertEqual(buckets[".aedt"]["file_count"], 1)
        self.assertEqual(buckets[".aedt"]["size_bytes"], len(files["project/design.aedt"]))
        ext_totals = [b["size_bytes"] for b in report["by_extension"]]
        self.assertEqual(ext_totals, sorted(ext_totals, reverse=True))
        self.assertEqual(sum(ext_totals), report["total_bytes"])

        # Strictly read-only: nothing added/removed, all hashes unchanged.
        after_dirs = sorted(p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_dir())
        self.assertEqual(before_dirs, after_dirs)
        for rel, digest in before_hashes.items():
            self.assertEqual(_sha256(run / rel), digest)

    def test_audit_rejects_missing_and_non_directory_paths(self):
        with self.assertRaises(FileNotFoundError):
            compact.audit_directory(self.root / "does_not_exist")
        file_path = _write(self.root / "plain.txt", b"x")
        with self.assertRaises(ValueError):
            compact.audit_directory(file_path)
        with self.assertRaises(ValueError):
            compact.audit_directory(self.root, top_n=-1)


class TestCompactRunDir(CompactArtifactTestBase):
    def test_dry_run_is_default_and_writes_nothing(self):
        run, files = self.make_sample_run()
        dest = self.root / "compact_out"

        summary = compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP)

        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["status"], "dry_run")
        self.assertEqual(summary["deleted_bytes"], 0)
        self.assertEqual(summary["deleted_files"], [])
        self.assertEqual(summary["deleted_file_count"], 0)
        self.assertFalse(summary["manifest_written"])
        self.assertFalse(summary["manifest_preserved"])
        self.assertFalse(dest.exists())
        self.assert_run_intact(run, files)

        self.assertEqual(summary["kept_bytes"], sum(len(files[r]) for r in KEPT_REL))
        self.assertEqual(summary["raw_bytes"], sum(len(files[r]) for r in RAW_REL))
        self.assertEqual({e["path"] for e in summary["kept_files"]}, KEPT_REL)
        self.assertEqual({e["path"] for e in summary["raw_files"]}, RAW_REL)
        raw_by_path = {e["path"]: e for e in summary["raw_files"]}
        self.assertEqual(raw_by_path["oversize_dump.json"]["reason"], "exceeds_max_keep_file_bytes")
        self.assertEqual(raw_by_path["project/design.aedt"]["reason"], "pattern_mismatch")
        for rel in RAW_REL:
            self.assertEqual(raw_by_path[rel]["sha256"], _sha256(run / rel))
            self.assertEqual(raw_by_path[rel]["size_bytes"], len(files[rel]))

    def test_apply_copies_kept_records_manifest_and_deletes_raw_and_empty_dirs(self):
        run, files = self.make_sample_run()
        dest = self.root / "compact_out"
        expected_hashes = {rel: _sha256(run / rel) for rel in files}

        summary = compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)

        self.assertFalse(summary["dry_run"])
        self.assertEqual(summary["status"], "compacted")
        self.assertTrue(summary["manifest_written"])
        self.assertEqual(set(summary["copied_files"]), KEPT_REL)
        self.assertEqual(summary["already_present_files"], [])
        self.assertEqual({e["path"] for e in summary["deleted_files"]}, RAW_REL)
        self.assertEqual(summary["deleted_file_count"], len(RAW_REL))
        self.assertEqual(summary["deleted_bytes"], sum(len(files[r]) for r in RAW_REL))
        self.assertEqual(
            summary["removed_empty_dirs"],
            ["project/design.aedtresults", "mesh", "project"],
        )

        # Kept files exist in dest with identical content/hash, relative layout preserved.
        for rel in KEPT_REL:
            dst = dest / rel
            self.assertTrue(dst.is_file(), rel)
            self.assertEqual(dst.read_bytes(), files[rel], rel)
            self.assertEqual(_sha256(dst), expected_hashes[rel], rel)
            self.assertTrue((run / rel).is_file(), rel)
        # Raw files are gone from run_dir and never copied to dest.
        for rel in RAW_REL:
            self.assertFalse((run / rel).exists(), rel)
            self.assertFalse((dest / rel).exists(), rel)
        # Directories emptied by raw deletion are removed; dirs with kept files remain.
        self.assertFalse((run / "project").exists())
        self.assertFalse((run / "mesh").exists())
        self.assertTrue((run / "nested" / "settings.json").is_file())
        # Pre-existing unrelated empty directory was not touched.
        self.assertTrue((run / "empty_outdir").is_dir())
        self.assertTrue(run.is_dir())

        # Manifest saved in dest (never inside run_dir).
        manifest_path = dest / MANIFEST_NAME
        self.assertTrue(manifest_path.is_file())
        self.assertEqual(Path(summary["manifest_path"]), manifest_path)
        self.assertFalse((run / MANIFEST_NAME).exists())
        manifest = self.read_manifest(dest)
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["state"], "compacted")
        self.assertEqual(Path(manifest["run_dir"]), run)
        self.assertEqual(Path(manifest["dest_dir"]), dest)
        self.assertEqual(set(manifest["removed_empty_dirs"]), {"project/design.aedtresults", "project", "mesh"})
        self.assertEqual({e["path"] for e in manifest["kept_files"]}, KEPT_REL)

        raw_entries = {e["path"]: e for e in manifest["raw_files"]}
        self.assertEqual(set(raw_entries), RAW_REL)
        for rel in RAW_REL:
            entry = raw_entries[rel]
            self.assertEqual(entry["path"], rel)
            self.assertEqual(entry["size_bytes"], len(files[rel]))
            self.assertEqual(entry["sha256"], expected_hashes[rel])
            self.assertTrue(entry["deleted"])
            self.assertNotIn("\\", entry["path"])
        self.assertEqual(manifest["summary"]["raw_file_count"], len(RAW_REL))
        self.assertEqual(manifest["summary"]["raw_bytes"], sum(len(files[r]) for r in RAW_REL))
        self.assertEqual(manifest["summary"]["deleted_file_count"], len(RAW_REL))
        self.assertEqual(manifest["summary"]["deleted_bytes"], sum(len(files[r]) for r in RAW_REL))
        self.assertEqual(manifest["summary"]["kept_file_count"], len(KEPT_REL))

    def test_delete_raw_false_copies_and_records_without_deleting(self):
        run, files = self.make_sample_run()
        dest = self.root / "compact_out"

        summary = compact.compact_run_dir(
            run, dest, max_keep_file_bytes=MAX_KEEP, delete_raw=False, dry_run=False
        )

        self.assertEqual(summary["status"], "recorded")
        self.assertEqual(summary["deleted_bytes"], 0)
        self.assertEqual(summary["deleted_files"], [])
        self.assertFalse(summary["delete_raw"])
        # Raw files are all still in place; kept files copied.
        self.assert_run_intact(run, files)
        for rel in KEPT_REL:
            self.assertTrue((dest / rel).is_file(), rel)

        manifest = self.read_manifest(dest)
        self.assertEqual(manifest["state"], "retained")
        self.assertFalse(manifest["delete_raw"])
        raw_entries = {e["path"]: e for e in manifest["raw_files"]}
        self.assertEqual(set(raw_entries), RAW_REL)
        for entry in raw_entries.values():
            self.assertFalse(entry["deleted"])
        self.assertEqual(manifest["summary"]["deleted_file_count"], 0)
        self.assertEqual(manifest["summary"]["deleted_bytes"], 0)
        self.assertTrue(all((run / rel).is_file() for rel in RAW_REL))

    def test_idempotent_second_apply_preserves_manifest_and_kept_files(self):
        run, files = self.make_sample_run()
        dest = self.root / "compact_out"
        first = compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertEqual(first["status"], "compacted")
        manifest_path = dest / MANIFEST_NAME
        manifest_bytes = manifest_path.read_bytes()
        manifest_mtime = manifest_path.stat().st_mtime_ns
        dest_hashes = {rel: _sha256(dest / rel) for rel in KEPT_REL}

        second = compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)

        self.assertEqual(second["status"], "already_compacted")
        self.assertTrue(second["manifest_preserved"])
        self.assertFalse(second["manifest_written"])
        self.assertEqual(second["deleted_bytes"], 0)
        self.assertEqual(second["raw_file_count"], 0)
        self.assertEqual(second["copied_files"], [])
        self.assertEqual(sorted(second["already_present_files"]), sorted(KEPT_REL))
        self.assertEqual(second["kept_bytes"], sum(len(files[r]) for r in KEPT_REL))
        self.assertEqual(manifest_path.read_bytes(), manifest_bytes)
        self.assertEqual(manifest_path.stat().st_mtime_ns, manifest_mtime)
        for rel, digest in dest_hashes.items():
            self.assertEqual(_sha256(dest / rel), digest)

        # A dry-run after apply also leaves everything untouched.
        third = compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP)
        self.assertTrue(third["dry_run"])
        self.assertTrue(third["manifest_preserved"])
        self.assertEqual(third["raw_file_count"], 0)
        self.assertEqual(manifest_path.read_bytes(), manifest_bytes)

    def test_kept_only_and_empty_run_write_manifest(self):
        run = self.root / "kept_only"
        _write(run / "summary.json", b'{"ok": true}\n')
        dest = self.root / "out_kept_only"
        summary = compact.compact_run_dir(run, dest, dry_run=False)
        self.assertEqual(summary["status"], "kept_only")
        self.assertEqual(summary["deleted_bytes"], 0)
        manifest = self.read_manifest(dest)
        self.assertEqual(manifest["state"], "kept_only")
        self.assertEqual(manifest["raw_files"], [])
        self.assertTrue((dest / "summary.json").is_file())

        empty_run = self.root / "empty_run"
        empty_run.mkdir()
        empty_dest = self.root / "out_empty"
        empty_summary = compact.compact_run_dir(empty_run, empty_dest, dry_run=False)
        self.assertEqual(empty_summary["status"], "kept_only")
        self.assertEqual(empty_summary["kept_file_count"], 0)
        self.assertEqual(empty_summary["raw_file_count"], 0)
        empty_manifest = self.read_manifest(empty_dest)
        self.assertEqual(empty_manifest["raw_files"], [])
        self.assertEqual(empty_manifest["kept_files"], [])
        self.assertTrue(empty_run.is_dir())

    def test_existing_dest_conflict_aborts_before_copy_or_delete(self):
        run, files = self.make_sample_run()
        dest = self.root / "compact_out"
        dest.mkdir()
        _write(dest / "result.json", b'{"different": true}\n')

        with self.assertRaises(FileExistsError):
            compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)

        # Nothing deleted, nothing else copied, manifest not written, conflict untouched.
        self.assert_run_intact(run, files)
        self.assertEqual((dest / "result.json").read_bytes(), b'{"different": true}\n')
        self.assertFalse((dest / "metrics.csv").exists())
        self.assertFalse((dest / MANIFEST_NAME).exists())

    def test_hash_failure_aborts_without_writing_or_deleting(self):
        run, files = self.make_sample_run()
        dest = self.root / "compact_out"
        original = compact.sha256_file

        # Failure during the initial scan.
        def fail_first(path):
            if Path(path).name == "design.aedt":
                raise OSError("simulated hash failure during scan")
            return original(path)

        with mock.patch.object(compact, "sha256_file", side_effect=fail_first):
            with self.assertRaises(OSError):
                compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertFalse(dest.exists())
        self.assert_run_intact(run, files)

        # Failure during the pre-deletion re-hash (second read of the same raw file).
        calls = {"n": 0}

        def fail_second(path):
            if Path(path).name == "design.aedt":
                calls["n"] += 1
                if calls["n"] >= 2:
                    raise OSError("simulated hash failure before deletion")
            return original(path)

        with mock.patch.object(compact, "sha256_file", side_effect=fail_second):
            with self.assertRaises(OSError):
                compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertEqual(calls["n"], 2)
        self.assertFalse(dest.exists())
        self.assert_run_intact(run, files)

    def test_corrupt_or_foreign_manifest_aborts_without_deleting(self):
        run, files = self.make_sample_run()
        dest = self.root / "compact_out"
        dest.mkdir()
        _write(dest / MANIFEST_NAME, b"{not valid json")
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertEqual((dest / MANIFEST_NAME).read_bytes(), b"{not valid json")
        self.assert_run_intact(run, files)
        self.assertFalse((dest / "result.json").exists())

        # Manifest belonging to a different run_dir must not be overwritten.
        other_run, other_files = self.make_sample_run("other_run")
        other_dest = self.root / "other_out"
        compact.compact_run_dir(other_run, other_dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        other_manifest = (other_dest / MANIFEST_NAME).read_bytes()

        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, other_dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertEqual((other_dest / MANIFEST_NAME).read_bytes(), other_manifest)
        self.assert_run_intact(run, files)
        self.assertEqual(other_files, files)

    def test_rejects_dest_inside_run_run_as_dest_and_bad_run_paths(self):
        run, files = self.make_sample_run()
        dest_inside = run / "compact_out"
        for dest in (run, dest_inside, self.root):  # equal, inside, ancestor
            with self.assertRaises(ValueError):
                compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
            self.assertFalse(dest_inside.exists())
            self.assert_run_intact(run, files)

        file_dest = _write(self.root / "dest_file.txt", b"not a dir")
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, file_dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        with self.assertRaises(FileNotFoundError):
            compact.compact_run_dir(self.root / "missing_run", self.root / "out", dry_run=False)
        run_file = _write(self.root / "run_file.txt", b"not a dir")
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run_file, self.root / "out", dry_run=False)
        self.assert_run_intact(run, files)

    def test_reserved_manifest_filename_in_run_is_rejected(self):
        run = self.root / "reserved"
        _write(run / "raw_cleanup_manifest.json", b'{"mine": 1}\n')
        _write(run / "model.aedt", b"raw" * 150)
        dest = self.root / "out_reserved"
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertTrue((run / "raw_cleanup_manifest.json").is_file())
        self.assertTrue((run / "model.aedt").is_file())
        self.assertFalse(dest.exists())

    def test_custom_keep_patterns_and_size_limit(self):
        run = self.root / "custom"
        _write(run / "result.json", b'{"k": 1}\n')
        _write(run / "keep.log", b"small log\n")
        _write(run / "big.dat", b"z" * 500)
        dest = self.root / "out_custom"
        # Default: .log is raw; custom pattern keeps small .log, and size limit still applies.
        summary = compact.compact_run_dir(
            run,
            dest,
            keep_patterns=("*.json", "*.log"),
            max_keep_file_bytes=64,
            dry_run=False,
        )
        self.assertEqual({e["path"] for e in summary["kept_files"]}, {"result.json", "keep.log"})
        self.assertEqual({e["path"] for e in summary["deleted_files"]}, {"big.dat"})
        self.assertTrue((dest / "keep.log").is_file())
        self.assertTrue((run / "keep.log").is_file())  # kept files stay, only raw files are deleted
        self.assertFalse((run / "big.dat").exists())

    def test_rejects_invalid_arguments(self):
        run, files = self.make_sample_run()
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, self.root / "o1", keep_patterns=())
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, self.root / "o2", keep_patterns=("",))
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, self.root / "o3", max_keep_file_bytes=-1)
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, self.root / "o4", max_keep_file_bytes=True)
        self.assert_run_intact(run, files)


class TestSymlinkSafety(CompactArtifactTestBase):
    def test_rejects_symlink_file_directory_run_root_and_dest(self):
        outside_dir = self.root / "outside"
        outside_file = _write(outside_dir / "outside.json", b'{"outside": true}\n')
        outside_hash = _sha256(outside_file)

        run, files = self.make_sample_run()
        dest = self.root / "compact_out"
        link_file = run / "link.json"
        try:
            os.symlink(outside_file, link_file)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation not permitted on this host: {exc}")

        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertFalse(dest.exists())
        self.assert_run_intact(run, files)
        self.assertTrue(outside_file.is_file())
        self.assertEqual(_sha256(outside_file), outside_hash)
        link_file.unlink()

        # Symlinked directory inside run_dir.
        link_dir = run / "linked_dir"
        os.symlink(outside_dir, link_dir, target_is_directory=True)
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertFalse(dest.exists())
        self.assert_run_intact(run, files)
        self.assertTrue(outside_file.is_file())
        if link_dir.is_symlink():
            link_dir.unlink()
        else:
            link_dir.rmdir()

        # run_dir itself is a symlink.
        run_link = self.root / "run_link"
        os.symlink(run, run_link, target_is_directory=True)
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run_link, dest, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assert_run_intact(run, files)

        # dest_dir is a symlink (even if it points outside).
        dest_link = self.root / "dest_link"
        os.symlink(outside_dir, dest_link, target_is_directory=True)
        with self.assertRaises(ValueError):
            compact.compact_run_dir(run, dest_link, max_keep_file_bytes=MAX_KEEP, dry_run=False)
        self.assertEqual(_sha256(outside_file), outside_hash)
        self.assertEqual(sorted(p.name for p in outside_dir.iterdir()), ["outside.json"])
        self.assert_run_intact(run, files)

    def test_audit_rejects_symlink_entries(self):
        run, files = self.make_sample_run()
        outside_file = _write(self.root / "outside.txt", b"outside\n")
        link_file = run / "link.txt"
        try:
            os.symlink(outside_file, link_file)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation not permitted on this host: {exc}")
        with self.assertRaises(ValueError):
            compact.audit_directory(run)
        self.assert_run_intact(run, files)


class TestCompactManyAndCli(CompactArtifactTestBase):
    def _make_small_run(self, rel_path: str, tag: bytes) -> Path:
        run = self.root / rel_path
        _write(run / "result.json", b'{"tag": "' + tag + b'"}\n')
        _write(run / "big.aedt", tag * 200)
        return run

    def test_compact_many_dry_run_apply_and_name_collisions(self):
        run_a = self._make_small_run("runs/a/run", b"a")
        run_b = self._make_small_run("runs/b/run", b"b")
        dest_root = self.root / "many_out"

        dry = compact.compact_many([run_a, run_b], dest_root)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["totals"]["run_count"], 2)
        self.assertEqual(dry["totals"]["compacted_run_count"], 2)
        self.assertEqual(dry["totals"]["error_count"], 0)
        self.assertEqual(dry["totals"]["deleted_bytes"], 0)
        self.assertFalse(dest_root.exists())
        self.assertTrue((run_a / "big.aedt").is_file())
        self.assertTrue((run_b / "big.aedt").is_file())

        applied = compact.compact_many([run_a, run_b], dest_root, dry_run=False)
        self.assertEqual(applied["errors"], [])
        self.assertEqual([Path(r["dest_dir"]).name for r in applied["runs"]], ["run", "run_2"])
        self.assertTrue((dest_root / "run" / MANIFEST_NAME).is_file())
        self.assertTrue((dest_root / "run_2" / MANIFEST_NAME).is_file())
        self.assertTrue((dest_root / "run" / "result.json").is_file())
        self.assertTrue((dest_root / "run_2" / "result.json").is_file())
        self.assertFalse((run_a / "big.aedt").exists())
        self.assertFalse((run_b / "big.aedt").exists())
        self.assertEqual(applied["totals"]["deleted_bytes"], 200 + 200)

    def test_compact_many_rejects_overlapping_dest_and_collects_errors(self):
        run_a = self._make_small_run("runs/a/run", b"a")
        with self.assertRaises(ValueError):
            compact.compact_many([run_a], run_a / "out")
        with self.assertRaises(ValueError):
            compact.compact_many([run_a], run_a.parent.parent.parent)  # ancestor of runs

        missing = self.root / "missing_run"
        dest_root = self.root / "many_out"
        mixed = compact.compact_many([missing, run_a], dest_root, dry_run=False)
        self.assertEqual(len(mixed["errors"]), 1)
        self.assertEqual(len(mixed["runs"]), 1)
        self.assertEqual(mixed["totals"]["error_count"], 1)
        self.assertFalse((run_a / "big.aedt").exists())
        self.assertTrue((dest_root / "run" / MANIFEST_NAME).is_file())

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(ROOT),
        )

    def test_cli_audit_dry_run_default_apply_and_no_delete_raw(self):
        run, files = self.make_sample_run("cli_run")

        audit_proc = self._run_cli("--audit", str(run), "--top", "2")
        self.assertEqual(audit_proc.returncode, 0, audit_proc.stderr)
        audit_json = json.loads(audit_proc.stdout)
        self.assertEqual(audit_json["file_count"], len(files))
        self.assertEqual(len(audit_json["top_files"]), 2)
        self.assert_run_intact(run, files)

        dest = self.root / "cli_out"
        dry_proc = self._run_cli(
            "--run-dir", str(run), "--dest-dir", str(dest), "--max-keep-file-bytes", str(MAX_KEEP)
        )
        self.assertEqual(dry_proc.returncode, 0, dry_proc.stderr)
        dry_json = json.loads(dry_proc.stdout)
        self.assertTrue(dry_json["dry_run"])
        self.assertEqual(dry_json["status"], "dry_run")
        self.assertFalse(dest.exists())
        self.assert_run_intact(run, files)

        copy_proc = self._run_cli(
            "--run-dir", str(run), "--dest-dir", str(dest),
            "--max-keep-file-bytes", str(MAX_KEEP), "--apply", "--no-delete-raw",
        )
        self.assertEqual(copy_proc.returncode, 0, copy_proc.stderr)
        copy_json = json.loads(copy_proc.stdout)
        self.assertEqual(copy_json["status"], "recorded")
        self.assertEqual(copy_json["deleted_bytes"], 0)
        self.assert_run_intact(run, files)
        self.assertTrue((dest / MANIFEST_NAME).is_file())

        apply_proc = self._run_cli(
            "--run-dir", str(run), "--dest-dir", str(dest),
            "--max-keep-file-bytes", str(MAX_KEEP), "--apply",
        )
        self.assertEqual(apply_proc.returncode, 0, apply_proc.stderr)
        apply_json = json.loads(apply_proc.stdout)
        self.assertEqual(apply_json["status"], "compacted")
        self.assertEqual(apply_json["deleted_file_count"], len(RAW_REL))
        self.assertEqual(apply_json["deleted_bytes"], sum(len(files[r]) for r in RAW_REL))
        for rel in RAW_REL:
            self.assertFalse((run / rel).exists(), rel)
        for rel in KEPT_REL:
            self.assertTrue((dest / rel).is_file(), rel)

        manifest = self.read_manifest(dest)
        self.assertEqual({e["path"] for e in manifest["raw_files"]}, RAW_REL)
        self.assertTrue(all(e["deleted"] for e in manifest["raw_files"]))

    def test_cli_error_paths_return_nonzero_without_deleting(self):
        run, files = self.make_sample_run("cli_bad_run")
        proc = self._run_cli("--run-dir", str(run), "--dest-dir", str(run), "--apply")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("error", json.loads(proc.stderr))
        self.assert_run_intact(run, files)

        missing_dest = self._run_cli("--run-dir", str(run))
        self.assertEqual(missing_dest.returncode, 2)
        self.assert_run_intact(run, files)


if __name__ == "__main__":
    unittest.main()
