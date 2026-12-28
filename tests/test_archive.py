"""Tests for archiving Simulation Data Factory state before a ``--fresh`` rebuild.

All tests operate on temporary directories; the real project ``artifacts/``
tree is never touched.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from planarmag.experiments.archive import archive_factory_state

ARCHIVE_DIR_NAME_RE = re.compile(r"^\d{8}T\d{6}Z_fresh$")


def _sha256(path: Path) -> str:
    """Independent SHA-256 helper (does not use the implementation under test)."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4096)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class _FixedDateTime(datetime):
    """Freeze UTC time so conflict-suffix behaviour is deterministic."""

    @classmethod
    def now(cls, tz=None):
        base = cls(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        if tz is None:
            return base.replace(tzinfo=None)
        return base.astimezone(tz)


class TestArchiveFactoryState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def _read_manifest(self, archived_dir: Path) -> dict:
        return json.loads((archived_dir / "archive_manifest.json").read_text(encoding="utf-8"))

    def test_archives_files_and_dirs_with_hashes_and_manifest(self):
        db = self.root / "databases" / "simulation_factory.sqlite"
        db.parent.mkdir(parents=True)
        db.write_bytes(b"sqlite-bytes-" + bytes(range(256)))

        model_file = self.root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v001" / "model.bin"
        model_file.parent.mkdir(parents=True)
        model_file.write_bytes(b"model-binary-contents")
        nested = self.root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v002" / "nested" / "meta.json"
        nested.parent.mkdir(parents=True)
        nested.write_text('{"version": "v002"}\n', encoding="utf-8")

        summary_file = self.root / "artifacts" / "data_factory" / "data_factory_summary.json"
        summary_file.parent.mkdir(parents=True)
        summary_file.write_text('{"runs": 1}\n', encoding="utf-8")
        run_file = self.root / "artifacts" / "data_factory" / "dowell_l1" / "summary.json"
        run_file.parent.mkdir(parents=True)
        run_file.write_text('{"n": 24}\n', encoding="utf-8")
        empty_dir = self.root / "artifacts" / "data_factory" / "femm_active"
        empty_dir.mkdir(parents=True)

        unrelated = self.root / "artifacts" / "keep_me.txt"
        unrelated.write_text("keep", encoding="utf-8")

        expected_hashes = {
            "databases/simulation_factory.sqlite": _sha256(db),
            "artifacts/models/via-coupon-kgeom-dc/v001/model.bin": _sha256(model_file),
            "artifacts/models/via-coupon-kgeom-dc/v002/nested/meta.json": _sha256(nested),
            "artifacts/data_factory/data_factory_summary.json": _sha256(summary_file),
            "artifacts/data_factory/dowell_l1/summary.json": _sha256(run_file),
        }
        db_size = db.stat().st_size
        expected_total_bytes = sum(p.stat().st_size for p in [db, model_file, nested, summary_file, run_file])

        paths = [
            "databases/simulation_factory.sqlite",
            self.root / "artifacts" / "models" / "via-coupon-kgeom-dc",
            "artifacts/data_factory/data_factory_summary.json",
            "artifacts/data_factory/dowell_l1",
            "artifacts/data_factory/femm_active",
            "artifacts/data_factory/does_not_exist",
        ]
        archived_dir = archive_factory_state(self.root, paths, "fresh")

        self.assertIsInstance(archived_dir, Path)
        self.assertTrue(archived_dir.is_dir())
        self.assertEqual(archived_dir.parent, self.root / "artifacts" / "archive")
        self.assertRegex(archived_dir.name, ARCHIVE_DIR_NAME_RE)

        # Originals removed, unrelated files untouched.
        self.assertFalse(db.exists())
        self.assertFalse((self.root / "artifacts" / "models" / "via-coupon-kgeom-dc").exists())
        self.assertFalse(summary_file.exists())
        self.assertFalse((self.root / "artifacts" / "data_factory" / "dowell_l1").exists())
        self.assertFalse(empty_dir.exists())
        self.assertTrue(unrelated.is_file())
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")

        # Archived copies exist with identical content.
        archive_rel = archived_dir.relative_to(self.root).as_posix()
        archived_files = {
            "databases/simulation_factory.sqlite": archived_dir / "databases" / "simulation_factory.sqlite",
            "artifacts/models/via-coupon-kgeom-dc/v001/model.bin": archived_dir / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v001" / "model.bin",
            "artifacts/models/via-coupon-kgeom-dc/v002/nested/meta.json": archived_dir / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v002" / "nested" / "meta.json",
            "artifacts/data_factory/data_factory_summary.json": archived_dir / "artifacts" / "data_factory" / "data_factory_summary.json",
            "artifacts/data_factory/dowell_l1/summary.json": archived_dir / "artifacts" / "data_factory" / "dowell_l1" / "summary.json",
        }
        for rel, archived_file in archived_files.items():
            self.assertTrue(archived_file.is_file(), rel)
            self.assertEqual(_sha256(archived_file), expected_hashes[rel], rel)
        self.assertTrue((archived_dir / "artifacts" / "data_factory" / "femm_active").is_dir())

        manifest = self._read_manifest(archived_dir)
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["reason"], "fresh")
        self.assertEqual(manifest["reason_slug"], "fresh")
        self.assertEqual(Path(manifest["project_root"]), self.root)
        self.assertEqual(Path(manifest["archive_dir"]), archived_dir)
        self.assertEqual(manifest["archive_dir_relative"], archive_rel)
        created = datetime.fromisoformat(manifest["created_at_utc"])
        self.assertIsNotNone(created.tzinfo)
        self.assertEqual(created.utcoffset(), timedelta(0))

        entries = manifest["entries"]
        self.assertEqual([e["original_path"] for e in entries], [
            "databases/simulation_factory.sqlite",
            "artifacts/models/via-coupon-kgeom-dc",
            "artifacts/data_factory/data_factory_summary.json",
            "artifacts/data_factory/dowell_l1",
            "artifacts/data_factory/femm_active",
            "artifacts/data_factory/does_not_exist",
        ])
        by_path = {e["original_path"]: e for e in entries}

        db_entry = by_path["databases/simulation_factory.sqlite"]
        self.assertEqual(db_entry["status"], "archived")
        self.assertEqual(db_entry["kind"], "file")
        self.assertEqual(db_entry["archive_path"], f"{archive_rel}/databases/simulation_factory.sqlite")
        self.assertEqual(db_entry["sha256"], expected_hashes["databases/simulation_factory.sqlite"])
        self.assertEqual(db_entry["file_count"], 1)
        self.assertEqual(db_entry["total_bytes"], db_size)
        self.assertEqual(db_entry["size_bytes"], db_size)
        self.assertTrue((self.root / db_entry["archive_path"]).is_file())

        model_entry = by_path["artifacts/models/via-coupon-kgeom-dc"]
        self.assertEqual(model_entry["status"], "archived")
        self.assertEqual(model_entry["kind"], "directory")
        self.assertEqual(model_entry["archive_path"], f"{archive_rel}/artifacts/models/via-coupon-kgeom-dc")
        self.assertEqual(model_entry["file_count"], 2)
        model_files = {f["path"]: f for f in model_entry["files"]}
        self.assertEqual(set(model_files), {"v001/model.bin", "v002/nested/meta.json"})
        self.assertEqual(model_files["v001/model.bin"]["sha256"], expected_hashes["artifacts/models/via-coupon-kgeom-dc/v001/model.bin"])
        self.assertEqual(model_files["v002/nested/meta.json"]["sha256"], expected_hashes["artifacts/models/via-coupon-kgeom-dc/v002/nested/meta.json"])
        self.assertEqual(
            model_entry["total_bytes"],
            model_files["v001/model.bin"]["size_bytes"] + model_files["v002/nested/meta.json"]["size_bytes"],
        )
        # A directory itself has no single hash field; hashes live per file.
        self.assertNotIn("sha256", model_entry)

        dowell_entry = by_path["artifacts/data_factory/dowell_l1"]
        self.assertEqual(dowell_entry["kind"], "directory")
        self.assertEqual(dowell_entry["file_count"], 1)
        self.assertEqual(dowell_entry["files"][0]["path"], "summary.json")
        self.assertEqual(dowell_entry["files"][0]["sha256"], expected_hashes["artifacts/data_factory/dowell_l1/summary.json"])

        empty_entry = by_path["artifacts/data_factory/femm_active"]
        self.assertEqual(empty_entry["status"], "archived")
        self.assertEqual(empty_entry["kind"], "directory")
        self.assertEqual(empty_entry["file_count"], 0)
        self.assertEqual(empty_entry["total_bytes"], 0)
        self.assertEqual(empty_entry["files"], [])
        self.assertTrue((self.root / empty_entry["archive_path"]).is_dir())

        missing_entry = by_path["artifacts/data_factory/does_not_exist"]
        self.assertEqual(missing_entry["status"], "skipped_missing")
        self.assertIsNone(missing_entry["archive_path"])

        summary = manifest["summary"]
        self.assertEqual(summary["n_requested"], 6)
        self.assertEqual(summary["n_archived"], 5)
        self.assertEqual(summary["n_skipped_missing"], 1)
        self.assertEqual(summary["n_errors"], 0)
        self.assertEqual(summary["files_hashed"], 5)
        self.assertEqual(summary["total_bytes_archived"], expected_total_bytes)

    def test_repeated_calls_do_not_overwrite_previous_archive(self):
        target = self.root / "databases" / "simulation_factory.sqlite"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"first-generation")
        first_hash = _sha256(target)

        with mock.patch("planarmag.experiments.archive.datetime", _FixedDateTime):
            first_dir = archive_factory_state(self.root, ["databases/simulation_factory.sqlite"], "fresh")
            self.assertEqual(first_dir.name, "20260102T030405Z_fresh")
            first_manifest_bytes = (first_dir / "archive_manifest.json").read_bytes()

            target.write_bytes(b"second-generation")
            second_hash = _sha256(target)
            second_dir = archive_factory_state(self.root, ["databases/simulation_factory.sqlite"], "fresh")
            self.assertEqual(second_dir.name, "20260102T030405Z_fresh_2")

            target.write_bytes(b"third-generation")
            third_hash = _sha256(target)
            third_dir = archive_factory_state(self.root, ["databases/simulation_factory.sqlite"], "fresh")
            self.assertEqual(third_dir.name, "20260102T030405Z_fresh_3")

        # First archive untouched by later calls.
        self.assertEqual((first_dir / "archive_manifest.json").read_bytes(), first_manifest_bytes)
        first_archived = first_dir / "databases" / "simulation_factory.sqlite"
        self.assertEqual(first_archived.read_bytes(), b"first-generation")
        self.assertEqual(_sha256(first_archived), first_hash)
        first_manifest = self._read_manifest(first_dir)
        self.assertEqual(first_manifest["entries"][0]["sha256"], first_hash)
        self.assertEqual(first_manifest["archive_dir"], str(first_dir))

        # Later archives hold their own generation with matching hashes.
        second_archived = second_dir / "databases" / "simulation_factory.sqlite"
        third_archived = third_dir / "databases" / "simulation_factory.sqlite"
        self.assertEqual(second_archived.read_bytes(), b"second-generation")
        self.assertEqual(_sha256(second_archived), second_hash)
        self.assertEqual(self._read_manifest(second_dir)["entries"][0]["sha256"], second_hash)
        self.assertEqual(third_archived.read_bytes(), b"third-generation")
        self.assertEqual(_sha256(third_archived), third_hash)
        self.assertEqual(self._read_manifest(third_dir)["entries"][0]["sha256"], third_hash)
        self.assertFalse(target.exists())

    def test_all_missing_paths_recorded_and_empty_archive_written(self):
        archived_dir = archive_factory_state(
            self.root,
            ["databases/simulation_factory.sqlite", "artifacts/data_factory/nope"],
            "fresh",
        )
        self.assertTrue(archived_dir.is_dir())
        self.assertEqual(archived_dir.parent, self.root / "artifacts" / "archive")
        manifest = self._read_manifest(archived_dir)
        self.assertEqual(len(manifest["entries"]), 2)
        for entry in manifest["entries"]:
            self.assertEqual(entry["status"], "skipped_missing")
            self.assertIsNone(entry["archive_path"])
        self.assertEqual(manifest["summary"]["n_requested"], 2)
        self.assertEqual(manifest["summary"]["n_archived"], 0)
        self.assertEqual(manifest["summary"]["n_skipped_missing"], 2)
        self.assertEqual(manifest["summary"]["files_hashed"], 0)
        self.assertEqual(manifest["summary"]["total_bytes_archived"], 0)

    def test_rejects_paths_outside_root_root_itself_and_archive_tree(self):
        valid = self.root / "databases" / "simulation_factory.sqlite"
        valid.parent.mkdir(parents=True)
        valid.write_bytes(b"keep-me")

        with tempfile.TemporaryDirectory() as other_tmp:
            outside = Path(other_tmp).resolve() / "outside.txt"
            outside.write_text("outside", encoding="utf-8")
            for bad_paths in ([outside], ["../outside.txt"], [self.root], ["artifacts/archive/old_run"], [valid, outside]):
                with self.assertRaises(ValueError):
                    archive_factory_state(self.root, bad_paths, "fresh")
            self.assertTrue(outside.is_file())
            self.assertEqual(outside.read_text(encoding="utf-8"), "outside")

        # Validation happens before anything moves or any archive directory is created.
        self.assertTrue(valid.is_file())
        self.assertEqual(valid.read_bytes(), b"keep-me")
        self.assertFalse((self.root / "artifacts" / "archive").exists())

        with self.assertRaises(ValueError):
            archive_factory_state(self.root, [valid], "   ")

    def test_reason_is_sanitized_into_single_safe_directory_name(self):
        target = self.root / "note.txt"
        target.write_text("note", encoding="utf-8")
        reason = "fresh: rebuild/../weird reason"
        with mock.patch("planarmag.experiments.archive.datetime", _FixedDateTime):
            archived_dir = archive_factory_state(self.root, ["note.txt"], reason)
        self.assertEqual(archived_dir.parent, self.root / "artifacts" / "archive")
        self.assertEqual(archived_dir.name, "20260102T030405Z_fresh_rebuild_weird_reason")
        manifest = self._read_manifest(archived_dir)
        self.assertEqual(manifest["reason"], reason)
        self.assertEqual(manifest["reason_slug"], "fresh_rebuild_weird_reason")
        self.assertEqual((archived_dir / "note.txt").read_text(encoding="utf-8"), "note")

    def test_duplicate_requested_paths_are_recorded_once(self):
        target = self.root / "artifacts" / "data_factory" / "a.json"
        target.parent.mkdir(parents=True)
        target.write_text('{"a": 1}', encoding="utf-8")
        archived_dir = archive_factory_state(
            self.root,
            ["artifacts/data_factory/a.json", target],
            "fresh",
        )
        manifest = self._read_manifest(archived_dir)
        statuses = [e["status"] for e in manifest["entries"]]
        self.assertEqual(statuses, ["archived", "skipped_duplicate"])
        self.assertEqual(manifest["summary"]["n_archived"], 1)
        self.assertEqual(manifest["summary"]["n_skipped_duplicate"], 1)
        self.assertTrue((archived_dir / "artifacts" / "data_factory" / "a.json").is_file())


if __name__ == "__main__":
    unittest.main()
