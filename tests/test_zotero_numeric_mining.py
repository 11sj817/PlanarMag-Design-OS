"""Tests for scripts/mine_zotero_numeric_data.py (v0.1.3 Zotero numeric snippets).

All synthetic tests use temporary SQLite/PDF fixtures only.  They never call the
mining entry point with the real Zotero database as an output source and never
write to it; live Zotero checks are metadata-only, read-only and skipped when the
local database is absent.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

try:  # PyMuPDF is a declared project dependency; tests skip PDF fixtures if absent.
    import fitz  # type: ignore
except ImportError:  # pragma: no cover
    fitz = None

_SPEC = importlib.util.spec_from_file_location(
    "pmdos_mine_zotero_numeric_data", ROOT / "scripts" / "mine_zotero_numeric_data.py"
)
assert _SPEC is not None and _SPEC.loader is not None
mn = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = mn  # required for dataclasses when loading a script by path
_SPEC.loader.exec_module(mn)

REAL_DB = Path(r"D:\文献\ZoteroData\zotero.sqlite")
REAL_STORAGE = Path(r"D:\文献\ZoteroData\storage")
JSONL_PATH = ROOT / "datasets" / "literature" / "zotero_numeric_extracts_v013.jsonl"
MANIFEST_PATH = ROOT / "datasets" / "literature" / "zotero_numeric_manifest_v013.json"
DOC_PATH = ROOT / "docs" / "research" / "literature_zotero_data_v013.md"

REQUIRED_RECORD_FIELDS = {
    "source_type",
    "zotero_key",
    "title",
    "doi",
    "year",
    "page",
    "keyword",
    "snippet",
    "pdf_sha256",
    "retrieved_at",
    "interpretation_status",
}
HEX16_RE = re.compile(r"^[0-9a-f]{16}$")


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _make_text_pdf(path: Path, pages: list[str]) -> None:
    """Create a small synthetic text PDF (ASCII Helvetica) with PyMuPDF."""
    assert fitz is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    for text in pages:
        page = doc.new_page(width=612, height=792)
        y = 60.0
        for line in text.split("\n"):
            if line.strip():
                page.insert_text((40, y), line, fontsize=9)
            y += 14.0
    doc.save(str(path))
    doc.close()


def _make_encrypted_pdf(path: Path, text: str) -> None:
    assert fitz is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 60), text, fontsize=9)
    doc.save(
        str(path),
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="synthetic-owner-pw",
        user_pw="synthetic-user-pw",
    )
    doc.close()


_SYNTH_SCHEMA = """
CREATE TABLE items (itemID INTEGER PRIMARY KEY, key TEXT NOT NULL, itemTypeID INTEGER);
CREATE TABLE itemAttachments (itemID INTEGER PRIMARY KEY, parentItemID INTEGER, path TEXT, contentType TEXT);
CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT NOT NULL UNIQUE);
CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE itemData (itemID INTEGER, fieldID INTEGER, valueID INTEGER);
CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY, dateDeleted TEXT);
"""


class _SyntheticZotero:
    """Minimal Zotero-like SQLite fixture + synthetic PDF storage."""

    def __init__(self, base: Path):
        self.base = Path(base)
        self.db_path = self.base / "zotero.sqlite"
        self.storage_dir = self.base / "storage"
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.db_path)
        self._con.executescript(_SYNTH_SCHEMA)
        self._field_ids: dict[str, int] = {}
        self._next_value_id = 1

    def close(self) -> None:
        self._con.commit()
        self._con.close()

    def _field_id(self, name: str) -> int:
        if name in self._field_ids:
            return self._field_ids[name]
        fid = len(self._field_ids) + 1
        self._con.execute("insert into fields(fieldID, fieldName) values (?, ?)", (fid, name))
        self._field_ids[name] = fid
        return fid

    def add_item(self, item_id: int, key: str, fields: dict[str, str] | None = None) -> None:
        self._con.execute("insert into items(itemID, key, itemTypeID) values (?, ?, 1)", (item_id, key))
        for name, value in (fields or {}).items():
            fid = self._field_id(name)
            vid = self._next_value_id
            self._next_value_id += 1
            self._con.execute("insert into itemDataValues(valueID, value) values (?, ?)", (vid, value))
            self._con.execute("insert into itemData(itemID, fieldID, valueID) values (?, ?, ?)", (item_id, fid, vid))

    def add_attachment(
        self,
        item_id: int,
        key: str,
        parent_item_id: int | None,
        raw_path: str | None,
        content_type: str = "application/pdf",
    ) -> None:
        self._con.execute("insert into items(itemID, key, itemTypeID) values (?, ?, 2)", (item_id, key))
        self._con.execute(
            "insert into itemAttachments(itemID, parentItemID, path, contentType) values (?, ?, ?, ?)",
            (item_id, parent_item_id, raw_path, content_type),
        )

    def trash(self, item_id: int) -> None:
        self._con.execute("insert into deletedItems(itemID, dateDeleted) values (?, '2026-01-01 00:00:00')", (item_id,))

    def storage_pdf(self, attachment_key: str, filename: str) -> Path:
        return self.storage_dir / attachment_key / filename


def _build_fixture(base: Path) -> tuple[_SyntheticZotero, dict[str, Path]]:
    """Build the complete synthetic fixture (including a standalone attachment)."""
    assert fitz is not None
    fx = _SyntheticZotero(base)
    paths: dict[str, Path] = {}

    # 1) Main paper with many keyword/numeric lines (forces the 5-snippet cap).
    good_pages = [
        "\n".join(
            [
                "Planar Transformer winding loss is 12.5 W at 500 kHz.",
                "Dowell model predicts AC resistance 55.6 mOhm.",
                "Dowell test line 1 gives 1.1 W at 100 kHz.",
                "Dowell test line 2 gives 2.2 W at 200 kHz.",
                "Dowell test line 3 gives 3.3 W at 300 kHz.",
                "Dowell test line 4 gives 4.4 W at 400 kHz.",
                "Dowell test line 5 gives 5.5 W at 500 kHz.",
                "Dowell test line 6 gives 6.6 W at 600 kHz.",
            ]
        ),
        "\n".join(
            [
                "Thermal vias diameter 0.3 mm and spacing 1 mm.",
                "Core loss 3.2 W at 100 kHz.",
                "Leakage inductance 12.15 uH at 1 MHz.",
                "This non numeric Dowell sentence must be filtered out.",
            ]
        ),
    ]
    fx.add_item(1, "GOOD0001", {"title": "Planar Transformer Winding Loss Study", "DOI": "10.1234/test.2024.001", "date": "2024-05-00"})
    fx.add_attachment(10, "ATTGOOD1", 1, "storage:good_planar.pdf")
    paths["good"] = fx.storage_pdf("ATTGOOD1", "good_planar.pdf")
    _make_text_pdf(paths["good"], good_pages)

    fx.add_item(2, "GOOD0002", {"title": "Second Matrix Transformer Paper", "date": "2019-11-01"})
    fx.add_attachment(20, "ATTGOOD2", 2, "storage:second.pdf")
    paths["second"] = fx.storage_pdf("ATTGOOD2", "second.pdf")
    _make_text_pdf(paths["second"], ["Matrix transformer leakage inductance 15 uH at 400 kHz."])

    fx.add_item(3, "NOHIT001", {"title": "Rectifier Paper Without Target Keywords", "date": "2024"})
    fx.add_attachment(30, "ATTNOHIT", 3, "storage:no_hits.pdf")
    paths["nohit"] = fx.storage_pdf("ATTNOHIT", "no_hits.pdf")
    _make_text_pdf(paths["nohit"], ["Rectifier operation reports 99 percent efficiency in 2024."])

    fx.add_item(4, "ENCITEM1", {"title": "Encrypted Paper", "date": "2023"})
    fx.add_attachment(40, "ATTENC001", 4, "storage:encrypted.pdf")
    paths["encrypted"] = fx.storage_pdf("ATTENC001", "encrypted.pdf")
    _make_encrypted_pdf(paths["encrypted"], "Dowell encrypted text 1.5 W at 100 kHz.")

    fx.add_item(5, "BADITEM1", {"title": "Corrupt PDF Paper", "date": "2022"})
    fx.add_attachment(50, "ATTBAD001", 5, "storage:corrupt.pdf")
    paths["corrupt"] = fx.storage_pdf("ATTBAD001", "corrupt.pdf")
    paths["corrupt"].parent.mkdir(parents=True, exist_ok=True)
    paths["corrupt"].write_bytes(b"%PDF-1.4 this is not a valid pdf body")

    fx.add_item(6, "MISSITEM", {"title": "Missing PDF Paper", "date": "2021"})
    fx.add_attachment(60, "ATTMISS01", 6, "storage:missing.pdf")

    # Standalone attachment: the attachment item itself (key STANDAL1) carries the metadata
    # and parentItemID is NULL; Zotero stores its file under storage/<item-key>/.
    fx.add_item(70, "STANDAL1", {"title": "Standalone Steinmetz Note", "DOI": "10.5555/standalone.7", "date": "2020"})
    fx._con.execute(
        "insert into itemAttachments(itemID, parentItemID, path, contentType) values (70, NULL, 'storage:standalone.pdf', 'application/pdf')"
    )
    paths["standalone"] = fx.storage_pdf("STANDAL1", "standalone.pdf")
    _make_text_pdf(paths["standalone"], ["Steinmetz core loss 3.2 W at 100 kHz."])

    # Trashed item + attachment -> skipped.
    fx.add_item(8, "TRASHED1", {"title": "Trashed Paper", "date": "2018"})
    fx.add_attachment(80, "ATTTRASH1", 8, "storage:trashed.pdf")
    paths["trashed"] = fx.storage_pdf("ATTTRASH1", "trashed.pdf")
    _make_text_pdf(paths["trashed"], ["Dowell trashed text 9.9 W at 100 kHz."])
    fx.trash(8)

    # Non-PDF attachment -> skipped, not counted as missing PDF.
    fx.add_item(9, "SNAPSHOT1", {"title": "HTML Snapshot Paper", "date": "2017"})
    fx.add_attachment(90, "ATTNONPDF", 9, "storage:snapshot.html", content_type="text/html")
    html = fx.storage_pdf("ATTNONPDF", "snapshot.html")
    html.parent.mkdir(parents=True, exist_ok=True)
    html.write_text("<html><body>Dowell 1.5 W</body></html>", encoding="utf-8")

    fx.close()
    return fx, paths


class TestPureSnippetExtraction(unittest.TestCase):
    def setUp(self) -> None:
        self.specs = mn.compile_keyword_specs()

    def test_normalize_whitespace_removes_control_and_private_use_glyphs(self) -> None:
        raw = "  AC\u200b resistance\n\t0.1\u00a0mΩ  \uf020  ok\x00  "
        self.assertEqual(mn.normalize_whitespace(raw), "AC resistance 0.1 mΩ ok")
        self.assertEqual(mn.normalize_whitespace("平面变压器\n绕组损耗  25"), "平面变压器 绕组损耗 25")

    def test_keyword_matching_word_boundaries_and_case(self) -> None:
        def labels(text: str) -> list[str]:
            return [m[0] for m in mn.find_keyword_matches(text, self.specs)]

        self.assertEqual(labels("previous deviation is trivial"), [])
        self.assertIn("via", labels("Thermal vias diameter 0.3 mm"))
        self.assertIn("Dowell", labels("DOWELL model and planar transformers"))
        self.assertIn("planar transformer", labels("DOWELL model and planar transformers"))
        self.assertEqual(labels("An interleaved boost converter is used"), [])
        self.assertIn("interleaved winding", labels("interleaved boost converter with a PCB winding"))
        self.assertEqual(labels("平面变压器绕组损耗与漏感"), ["平面变压器", "绕组损耗", "漏感"])

    def test_extract_filters_lines_without_digits(self) -> None:
        text = "\n".join(
            [
                "Dowell model without any numbers in this sentence.",
                "Dowell model gives 6% error at 1 MHz.",
                "The thermal vias are described without a size.",
                "The thermal vias diameter is 0.3 mm.",
                "previous work via a trivial deviation",
            ]
        )
        cands = mn.extract_page_candidates(3, text, self.specs)
        snippets = [c["snippet"] for c in cands]
        self.assertEqual(len(cands), 2)
        self.assertTrue(all(any(ch.isdigit() for ch in s) for s in snippets))
        self.assertTrue(all(c["page"] == 3 for c in cands))
        self.assertTrue(any("Dowell model gives 6% error" in s for s in snippets))
        self.assertTrue(any("0.3 mm" in s for s in snippets))

    def test_adjacent_lines_merge_only_when_keyword_and_digit_are_split(self) -> None:
        merged = mn.extract_page_candidates(
            1, "Table II AC resistance\n55.6 mOhm at 1 MHz", self.specs
        )
        self.assertEqual(len(merged), 1)
        self.assertIn("AC resistance", merged[0]["snippet"])
        self.assertIn("55.6 mOhm", merged[0]["snippet"])
        self.assertEqual(merged[0]["keyword"], "AC resistance")

        separated = mn.extract_page_candidates(
            1, "Table II AC resistance\n\n55.6 mOhm at 1 MHz", self.specs
        )
        self.assertEqual(separated, [])

    def test_snippet_length_cap_ellipsis_and_digit_retention(self) -> None:
        long_line = (
            "intro " + "filler " * 30 + "Dowell model gives 55.6 mOhm at 1 MHz " + "tail " * 40
        )
        cands = mn.extract_page_candidates(2, long_line, self.specs, max_chars=80)
        self.assertEqual(len(cands), 1)
        snippet = cands[0]["snippet"]
        self.assertLessEqual(len(snippet), 80)
        self.assertIn("Dowell", snippet)
        self.assertIn("55.6", snippet)
        self.assertTrue(snippet.startswith("…") or snippet.endswith("…"))

        # Digit too far from the keyword to survive truncation -> candidate dropped.
        far_digit = "Dowell " + "filler " * 80 + "12345"
        self.assertEqual(mn.extract_page_candidates(1, far_digit, self.specs, max_chars=80), [])

        # A 300-char hard ceiling.
        very_long = ("Dowell " + "number 1.5 W at 1 MHz " * 40).strip()
        c300 = mn.extract_page_candidates(1, very_long, self.specs)
        self.assertTrue(c300)
        self.assertTrue(all(len(c["snippet"]) <= 300 for c in c300))

    def test_deduplicate_exact_and_contained_snippets(self) -> None:
        cands = [
            {"page": 1, "order": 0, "keyword": "Dowell", "snippet": "Dowell gives 5.5 mOhm at 1 MHz.", "score": 8},
            {"page": 1, "order": 1, "keyword": "Dowell", "snippet": "Dowell gives 5.5 mOhm at 1 MHz.", "score": 8},
            {"page": 1, "order": 2, "keyword": "Dowell", "snippet": "Dowell gives 5.5 mOhm", "score": 5},
            {"page": 1, "order": 3, "keyword": "via", "snippet": "Thermal vias 0.3 mm diameter.", "score": 7},
        ]
        deduped = mn.deduplicate_candidates(cands)
        texts = [c["snippet"] for c in deduped]
        self.assertEqual(texts, ["Dowell gives 5.5 mOhm at 1 MHz.", "Thermal vias 0.3 mm diameter."])
        self.assertEqual([c["order"] for c in deduped], [0, 3])

    def test_select_snippets_caps_five_and_prefers_keyword_diversity(self) -> None:
        cands = []
        for i in range(8):
            cands.append({"page": 1, "order": i, "keyword": "Dowell", "snippet": f"Dowell line {i} gives {i + 1}.5 W at 1 MHz.", "score": 20})
        cands.append({"page": 2, "order": 9, "keyword": "core loss", "snippet": "Core loss 3.2 W at 100 kHz.", "score": 4})
        cands.append({"page": 2, "order": 10, "keyword": "漏感", "snippet": "漏感实测值为 12.15 μH。", "score": 3})
        cands.append({"page": 2, "order": 11, "keyword": "leakage inductance", "snippet": "Leakage inductance is 12.15 uH at 1 MHz.", "score": 2})
        selected = mn.select_snippets(cands, max_snippets=5)
        self.assertEqual(len(selected), 5)
        self.assertEqual(len({c["snippet"] for c in selected}), 5)
        kws = Counter(c["keyword"] for c in selected)
        self.assertIn("core loss", kws)
        self.assertIn("漏感", kws)
        self.assertIn("leakage inductance", kws)
        self.assertEqual(kws["Dowell"], 2)  # diversity passes cap Dowell at 2 before filling
        self.assertEqual([(c["page"], c["order"]) for c in selected], sorted((c["page"], c["order"]) for c in selected))
        self.assertEqual(mn.select_snippets(cands, max_snippets=0), [])

    def test_compile_keyword_specs_subset_and_validation(self) -> None:
        specs = mn.compile_keyword_specs(["Dowell", "via"])
        self.assertEqual([label for label, _ in specs], ["Dowell", "via"])
        with self.assertRaises(ValueError):
            mn.compile_keyword_specs(["not-a-keyword"])
        with self.assertRaises(ValueError):
            mn.compile_keyword_specs([])

    def test_scoring_penalises_reference_lines_and_rewards_via_context(self) -> None:
        ref_score = mn.score_snippet("[12] P. L. Dowell, IEEE Trans. Power Electron., vol. 30, pp. 1-9, 2015", "Dowell")
        body_score = mn.score_snippet("Dowell model gives AC resistance 55.6 mOhm at 1 MHz.", "Dowell")
        self.assertLess(ref_score, body_score)
        self.assertGreater(
            mn.score_snippet("Thermal vias diameter 0.3 mm and spacing 1 mm.", "via"),
            mn.score_snippet("Signal propagates via the parasitic path 2 times.", "via"),
        )

    def test_readonly_uri_and_limits_validation(self) -> None:
        uri = mn.build_readonly_uri(Path(r"D:\文献\ZoteroData\zotero.sqlite"))
        self.assertTrue(uri.startswith("file:"))
        self.assertIn("?mode=ro&immutable=1", uri)
        with self.assertRaises(ValueError):
            mn.mine_zotero_numeric_data(max_snippets_per_pdf=6, write_outputs=False)
        with self.assertRaises(ValueError):
            mn.mine_zotero_numeric_data(snippet_max_chars=301, write_outputs=False)
        with self.assertRaises(ValueError):
            mn.mine_zotero_numeric_data(max_pdfs=0, write_outputs=False)

    def test_resolve_paths_precedence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_zotero_paths_") as td:
            env_dir = Path(td) / "env_zotero"
            arg_dir = Path(td) / "arg_zotero"
            env = {"PLANARMAG_ZOTERO_DIR": str(env_dir), "PLANARMAG_ZOTERO_DB": str(env_dir / "custom.sqlite")}
            with mock.patch.dict(os.environ, env, clear=False):
                db, storage = mn.resolve_zotero_paths()
                self.assertEqual(db, env_dir / "custom.sqlite")
                self.assertEqual(storage, env_dir / "storage")
                db2, storage2 = mn.resolve_zotero_paths(zotero_dir=str(arg_dir))
                self.assertEqual(db2, arg_dir / "zotero.sqlite")
                self.assertEqual(storage2, arg_dir / "storage")


@unittest.skipIf(fitz is None, "PyMuPDF not installed")
class TestSyntheticEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="pmdos_zotero_mine_")
        self.base = Path(self._tmp.name)
        self.fx, self.paths = _build_fixture(self.base)
        self.out_jsonl = self.base / "out" / "extracts.jsonl"
        self.out_manifest = self.base / "out" / "manifest.json"
        self.stamp = "2026-12-28T00:00:00Z"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, **kwargs):
        return mn.mine_zotero_numeric_data(
            db_path=self.fx.db_path,
            storage_dir=self.fx.storage_dir,
            out_jsonl=self.out_jsonl,
            out_manifest=self.out_manifest,
            retrieved_at=self.stamp,
            **kwargs,
        )

    def test_full_synthetic_run_schema_counts_and_readonly_db(self) -> None:
        db_hash_before = _sha256(self.fx.db_path)
        db_mtime_before = self.fx.db_path.stat().st_mtime_ns
        # Sanity: the read-only connection rejects writes.
        con = mn.connect_zotero_readonly(self.fx.db_path)
        try:
            self.assertEqual(con.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("create table should_fail (x integer)")
        finally:
            con.close()

        manifest = self._run()
        # Zotero fixture database must be byte-identical and no journal files left behind.
        self.assertEqual(_sha256(self.fx.db_path), db_hash_before)
        self.assertEqual(self.fx.db_path.stat().st_mtime_ns, db_mtime_before)
        self.assertFalse((self.fx.db_path.parent / "zotero.sqlite-wal").exists())
        self.assertFalse((self.fx.db_path.parent / "zotero.sqlite-shm").exists())
        self.assertFalse((self.fx.db_path.parent / "zotero.sqlite-journal").exists())

        c = manifest["counts"]
        self.assertEqual(c["attachments_total_in_db"], 9)
        self.assertEqual(c["attachments_trashed_skipped"], 1)
        self.assertEqual(c["attachments_non_pdf_skipped"], 1)
        self.assertEqual(c["pdf_attachments_in_db"], 7)
        self.assertEqual(c["pdfs_located"], 6)
        self.assertEqual(c["pdfs_missing"], 1)
        self.assertEqual(c["pdfs_attempted"], 6)
        self.assertEqual(c["pdfs_scanned"], 4)
        self.assertEqual(c["pdfs_open_or_encrypted_failures"], 2)
        self.assertEqual(c["pdfs_with_errors"], 2)
        self.assertEqual(c["pdfs_with_hits"], 3)
        self.assertEqual(c["pdfs_without_hits"], 1)
        self.assertEqual(c["errors_total"], 2)
        self.assertEqual(c["missing_pdfs_total"], 1)
        self.assertEqual(c["snippets_total"], 7)
        self.assertEqual(sum(manifest["by_keyword"].values()), c["snippets_total"])
        self.assertEqual(manifest["source"]["sqlite_readonly_flags"], ["mode=ro", "immutable=1", "PRAGMA query_only=ON"])
        self.assertFalse(manifest["source"]["zotero_db_modified"])
        self.assertEqual(manifest["source"]["zotero_db"], "<ZOTERO_DATA>/zotero.sqlite")
        self.assertEqual(manifest["source"]["zotero_storage_dir"], "<ZOTERO_DATA>/storage")
        self.assertNotIn(str(self.base), json.dumps(manifest["source"]))
        self.assertEqual(manifest["source"]["zotero_db_sha256"], _sha256(self.fx.db_path))
        self.assertEqual(manifest["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")

        # Errors / missing lists contain the right records and no fabricated entries.
        error_types = sorted(e["error_type"] for e in manifest["errors"])
        self.assertEqual(error_types, ["ENCRYPTED_PDF", "PDF_OPEN_ERROR"])
        self.assertEqual([m["attachment_key"] for m in manifest["missing_pdfs"]], ["ATTMISS01"])
        missing = manifest["missing_pdfs"][0]
        self.assertEqual(missing["raw_path"], "storage:missing.pdf")
        self.assertEqual(missing["resolved_path"], "<ZOTERO_DATA>/storage/ATTMISS01/missing.pdf")
        self.assertNotIn(str(self.base), json.dumps(manifest["missing_pdfs"]))
        status_by_att = {p["attachment_key"]: p["status"] for p in manifest["scanned_pdfs"]}
        self.assertEqual(status_by_att["ATTENC001"], "ENCRYPTED_PDF")
        self.assertEqual(status_by_att["ATTBAD001"], "PDF_OPEN_ERROR")
        self.assertEqual(status_by_att["ATTGOOD1"], "OK")
        self.assertNotIn("ATTTRASH1", status_by_att)
        self.assertNotIn("ATTNONPDF", status_by_att)

        # JSONL records.
        raw = self.out_jsonl.read_text(encoding="utf-8")
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 7)
        records = [json.loads(ln) for ln in lines]
        for rec in records:
            self.assertTrue(REQUIRED_RECORD_FIELDS.issubset(rec.keys()), rec.keys())
            self.assertEqual(rec["source_type"], "ZOTERO_PDF_SNIPPET")
            self.assertEqual(rec["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
            self.assertEqual(rec["retrieved_at"], self.stamp)
            self.assertIsInstance(rec["page"], int)
            self.assertGreaterEqual(rec["page"], 1)
            self.assertIsInstance(rec["snippet"], str)
            self.assertLessEqual(len(rec["snippet"]), 300)
            self.assertTrue(any(ch.isdigit() for ch in rec["snippet"]))
            self.assertRegex(rec["pdf_sha256"], HEX16_RE)
            self.assertTrue(mn.find_keyword_matches(rec["snippet"], mn.compile_keyword_specs([rec["keyword"]])))
            self.assertIn("attachment_key", rec)
            self.assertIn("pdf_filename", rec)

        by_att = defaultdict(list)
        for rec in records:
            by_att[rec["attachment_key"]].append(rec)
        self.assertNotIn("ATTTRASH1", by_att)
        self.assertNotIn("ATTNONPDF", by_att)
        self.assertNotIn("ATTENC001", by_att)
        self.assertNotIn("ATTBAD001", by_att)
        self.assertNotIn("ATTMISS01", by_att)
        self.assertEqual(len(by_att["ATTGOOD1"]), 5)
        self.assertLessEqual(max(len(v) for v in by_att.values()), 5)
        self.assertEqual(len(by_att["ATTGOOD2"]), 1)
        self.assertEqual(len(by_att["STANDAL1"]), 1)
        for att, recs in by_att.items():
            lower = [r["snippet"].lower() for r in recs]
            self.assertEqual(len(lower), len(set(lower)), f"duplicate snippets inside {att}")

        # Metadata, hash prefix and page fidelity.
        good = by_att["ATTGOOD1"]
        self.assertTrue(all(r["zotero_key"] == "GOOD0001" for r in good))
        self.assertTrue(all(r["doi"] == "10.1234/test.2024.001" and r["year"] == 2024 for r in good))
        self.assertTrue(all(r["pdf_sha256"] == _sha256(self.paths["good"])[:16] for r in good))
        self.assertEqual({r["page"] for r in good}, {1, 2})
        self.assertTrue(any(r["keyword"] == "via" and "0.3 mm" in r["snippet"] for r in good))
        second = by_att["ATTGOOD2"][0]
        self.assertIsNone(second["doi"])
        self.assertEqual(second["year"], 2019)
        self.assertEqual(second["page"], 1)
        self.assertEqual(second["pdf_sha256"], _sha256(self.paths["second"])[:16])
        standalone = by_att["STANDAL1"][0]
        self.assertEqual(standalone["zotero_key"], "STANDAL1")
        self.assertEqual(standalone["title"], "Standalone Steinmetz Note")
        self.assertEqual(standalone["doi"], "10.5555/standalone.7")
        self.assertEqual(standalone["keyword"], "Steinmetz")

        # Deterministic record ordering.
        keys = [(r["zotero_key"], r["attachment_key"], r["page"]) for r in records]
        self.assertEqual(keys, sorted(keys))

        # Manifest <-> files.
        on_disk_manifest = json.loads(self.out_manifest.read_text(encoding="utf-8"))
        self.assertEqual(on_disk_manifest["counts"], c)
        self.assertEqual(on_disk_manifest["outputs"]["snippets_total"], 7)
        self.assertEqual(on_disk_manifest["outputs"]["jsonl_bytes"], len(raw.encode("utf-8")))
        self.assertEqual(on_disk_manifest["outputs"]["jsonl_sha256"], hashlib.sha256(raw.encode("utf-8")).hexdigest())
        self.assertLess(on_disk_manifest["outputs"]["jsonl_bytes"], 1_000_000)
        self.assertEqual(manifest, on_disk_manifest)

    def test_max_pdfs_limit_and_zero_snippet_document(self) -> None:
        manifest = self._run(max_pdfs=2, max_snippets_per_pdf=2)
        c = manifest["counts"]
        self.assertEqual(c["pdfs_attempted"], 2)
        self.assertEqual(c["pdfs_scanned"], 2)
        self.assertEqual(c["pdfs_not_scanned_due_to_limit"], 4)
        self.assertEqual(c["pdfs_with_hits"], 2)
        self.assertEqual(len(manifest["not_scanned_due_to_limit"]), 4)
        # Missing PDFs are still inventoried from the DB even under a scan limit.
        self.assertEqual(c["missing_pdfs_total"], 1)
        records = [json.loads(l) for l in self.out_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(records), 3)  # GOOD1 gets 2, GOOD2 gets 1
        self.assertTrue(all(len(r["snippet"]) <= 300 for r in records))
        self.assertEqual(c["snippets_total"], len(records))

    def test_analyze_pdf_reports_encrypted_and_corrupt(self) -> None:
        enc = mn.analyze_pdf(self.paths["encrypted"])
        self.assertEqual(enc["status"], "ENCRYPTED_PDF")
        self.assertEqual(enc["error_type"], "ENCRYPTED_PDF")
        self.assertEqual(enc["snippets"], [])
        bad = mn.analyze_pdf(self.paths["corrupt"])
        self.assertEqual(bad["status"], "PDF_OPEN_ERROR")
        self.assertEqual(bad["error_type"], "PDF_OPEN_ERROR")
        self.assertTrue(bad["message"])
        good = mn.analyze_pdf(self.paths["good"], max_snippets=5, max_chars=300)
        self.assertEqual(good["status"], "OK")
        self.assertEqual(good["pages"], 2)
        self.assertEqual(len(good["snippets"]), 5)

    def test_keyword_subset_limits_records(self) -> None:
        manifest = self._run(keywords=["Steinmetz"])
        records = [json.loads(l) for l in self.out_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["keyword"], "Steinmetz")
        self.assertEqual(manifest["keywords"], ["Steinmetz"])
        self.assertEqual(manifest["counts"]["snippets_total"], 1)


@unittest.skipIf(fitz is None, "PyMuPDF not installed")
class TestRealZoteroAndPersistedArtifacts(unittest.TestCase):
    def test_real_zotero_metadata_is_read_only_if_available(self) -> None:
        if not REAL_DB.exists():
            self.skipTest("local Zotero database not present on this machine")
        hash_before = _sha256(REAL_DB)
        mtime_before = REAL_DB.stat().st_mtime_ns
        con = mn.connect_zotero_readonly(REAL_DB)
        try:
            attachments, counters = mn.load_pdf_attachments(con, REAL_STORAGE)
            self.assertGreaterEqual(counters["rows"], 100)
            self.assertGreaterEqual(sum(1 for a in attachments if a.exists), 60)
            self.assertTrue(all(a.title for a in attachments))
            self.assertTrue(any(a.doi for a in attachments))
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("create table zotero_write_probe (x integer)")
        finally:
            con.close()
        self.assertEqual(_sha256(REAL_DB), hash_before)
        self.assertEqual(REAL_DB.stat().st_mtime_ns, mtime_before)

    def test_persisted_v013_artifacts_schema_and_counts(self) -> None:
        self.assertTrue(JSONL_PATH.exists(), f"missing {JSONL_PATH}")
        self.assertTrue(MANIFEST_PATH.exists(), f"missing {MANIFEST_PATH}")
        self.assertTrue(DOC_PATH.exists(), f"missing {DOC_PATH}")
        manifest_raw = MANIFEST_PATH.read_text(encoding="utf-8")
        manifest = json.loads(manifest_raw)
        raw_bytes = JSONL_PATH.read_bytes()
        raw = raw_bytes.decode("utf-8")
        records = [json.loads(ln) for ln in raw.splitlines() if ln.strip()]

        c = manifest["counts"]
        self.assertEqual(manifest["schema_version"], "v013")
        self.assertEqual(manifest["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
        self.assertGreaterEqual(c["pdfs_scanned"], 60)
        self.assertEqual(c["snippets_total"], len(records))
        self.assertEqual(c["errors_total"], len(manifest["errors"]))
        self.assertEqual(c["missing_pdfs_total"], len(manifest["missing_pdfs"]))
        self.assertEqual(c["pdfs_with_hits"] + c["pdfs_without_hits"], c["pdfs_scanned"])
        self.assertEqual(c["pdfs_scanned"] + c["pdfs_open_or_encrypted_failures"], c["pdfs_attempted"])
        self.assertEqual(sum(manifest["by_keyword"].values()), len(records))
        self.assertLess(len(raw_bytes), 1_000_000)
        self.assertEqual(manifest["outputs"]["jsonl_bytes"], len(raw_bytes))
        self.assertEqual(manifest["outputs"]["jsonl_sha256"], hashlib.sha256(raw_bytes).hexdigest())
        self.assertFalse(manifest["source"]["zotero_db_modified"])
        self.assertEqual(manifest["source"]["zotero_db"], "<ZOTERO_DATA>/zotero.sqlite")
        self.assertEqual(manifest["source"]["zotero_storage_dir"], "<ZOTERO_DATA>/storage")
        self.assertTrue(manifest["source"]["zotero_db_sha256"])
        self.assertTrue(manifest["compliance"]["zotero_read_only"])
        # Dataset manifest must not embed workstation absolute paths (drive-letter paths).
        self.assertIsNone(re.search(r"[A-Za-z]:\\", manifest_raw), "absolute Windows path leaked into manifest")
        self.assertNotIn("ZoteroData", manifest_raw)
        self.assertNotIn("D:/", manifest_raw)
        self.assertFalse(manifest["compliance"]["full_text_copied"])
        self.assertEqual([p["status"] for p in manifest["scanned_pdfs"]].count("OK") + [p["status"] for p in manifest["scanned_pdfs"]].count("PARTIAL_PAGE_ERROR"), c["pdfs_scanned"])

        by_att = defaultdict(list)
        stamps = set()
        for rec in records:
            self.assertTrue(REQUIRED_RECORD_FIELDS.issubset(rec.keys()))
            self.assertEqual(rec["source_type"], "ZOTERO_PDF_SNIPPET")
            self.assertEqual(rec["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
            self.assertRegex(rec["pdf_sha256"], HEX16_RE)
            self.assertIsInstance(rec["page"], int)
            self.assertGreaterEqual(rec["page"], 1)
            self.assertIsInstance(rec["snippet"], str)
            self.assertGreaterEqual(len(rec["snippet"]), 1)
            self.assertLessEqual(len(rec["snippet"]), 300)
            self.assertTrue(any(ch.isdigit() for ch in rec["snippet"]))
            self.assertTrue(mn.find_keyword_matches(rec["snippet"], mn.compile_keyword_specs([rec["keyword"]])))
            stamps.add(rec["retrieved_at"])
            by_att[rec["attachment_key"]].append(rec)
        self.assertEqual(len(stamps), 1)
        self.assertLessEqual(max(len(v) for v in by_att.values()), 5)
        for att, recs in by_att.items():
            lower = [r["snippet"].lower() for r in recs]
            self.assertEqual(len(lower), len(set(lower)), f"duplicate snippets inside attachment {att}")
        keys = [(r["zotero_key"], r["attachment_key"], r["page"]) for r in records]
        self.assertEqual(keys, sorted(keys))

        # Optional real-PDF traceability spot check: snippet text must exist on the recorded page.
        if REAL_STORAGE.exists():
            checked = 0
            verified = 0
            sample_atts = sorted(by_att.keys())
            step = max(1, len(sample_atts) // 8)
            for att in sample_atts[::step][:8]:
                rec = by_att[att][0]
                pdf_path = REAL_STORAGE / att / (rec["pdf_filename"] or "")
                if not rec["pdf_filename"] or not pdf_path.exists():
                    continue
                if _sha256(pdf_path)[:16] != rec["pdf_sha256"]:
                    self.fail(f"PDF SHA-256 prefix mismatch for attachment {att}")
                doc = fitz.open(str(pdf_path))
                try:
                    self.assertLessEqual(rec["page"], doc.page_count)
                    page_text = mn.normalize_whitespace(doc.load_page(rec["page"] - 1).get_text("text"))
                finally:
                    doc.close()
                core = rec["snippet"].strip("…").strip()
                checked += 1
                self.assertIn(core.lower(), page_text.lower(), f"snippet not found on recorded page for {att}")
                verified += 1
            if checked:
                self.assertEqual(checked, verified)
                self.assertGreaterEqual(checked, 5)


if __name__ == "__main__":
    unittest.main()
