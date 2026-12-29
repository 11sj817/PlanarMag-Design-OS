"""Read-only validation of the v018 curated benchmark points.

The tests read ``datasets/literature/curated_benchmark_points_v018.jsonl`` (and
``docs/research/curated_benchmarks_v018.md`` for a cross-reference check) only.
They never write to the dataset, never modify Zotero and never use the network.

If the JSONL holds no records, every content test is skipped with an explicit
UNVERIFIED message: the suite never fabricates benchmark entries to make itself
pass.  Passing these tests proves only schema/hygiene/consistency of the file,
not that any PM-DOS model reproduces the benchmark values.

Checked invariants
------------------
* strict JSON per line (NaN/Infinity rejected), unique ``case_id``, required
  schema fields with valid types, finite and strictly positive values;
* whitelisted reported units with a consistent raw -> SI conversion
  (``value``/``unit`` are kept separate from ``value_si``/``unit_si``);
* the v016/v017 topic vocabulary plus the v018 additions, and ``source_kind``
  values;
* provenance fields: DOI or local ``<ZOTERO_DATA>/...`` placeholder
  ``source_url``, ``zotero_key``, ``attachment_key``, ``pdf_sha256`` (16 or 64
  lowercase hex), ``page`` >= 1, ISO-8601 ``retrieved_at``,
  ``verification_status``/``status`` markers, and a ``provenance`` block that
  is consistent with the top-level locators and with the read-only v013 Zotero
  manifest (``pdf_filename``/``pdf_sha256`` per ``zotero_key``+``attachment_key``);
* ``quote`` non-empty, single line, <= 300 characters, carrying a digit and
  the reported ``value``;
* every record passes ``scripts/validate_datasets.py`` (no failures and no
  warnings) and a temporary copy of the file validates as VERIFIED;
* no ``case_id``, no ``(DOI, value)``, no
  ``(zotero_key, attachment_key, quantity)`` and no
  ``(zotero_key, attachment_key, value_si, unit_si)`` collides with the
  v014/v015/v016/v017 curated benchmark sets (read-only checks);
* every independent quantity is explicit: ``quantity`` is unique per source,
  ``(source, value)`` is unique within v018 and ``notes`` carries an
  "Independent quantity" statement;
* v014/v015/v016/v017 files are unchanged (documented SHA-256 hashes);
* every ``case_id`` is referenced in the companion research document;
* optionally (only when ``ZOTERO_STORAGE_DIR`` points to a readable storage
  tree) the actual local PDF SHA-256 starts with the recorded 16-hex prefix;
  when unavailable the check is skipped, never faked.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v018.jsonl"
DOC_PATH = ROOT / "docs" / "research" / "curated_benchmarks_v018.md"
V014_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v014.jsonl"
V015_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v015.jsonl"
V016_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v016.jsonl"
V017_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v017.jsonl"
MANIFEST_PATH = ROOT / "datasets" / "literature" / "zotero_numeric_manifest_v013.json"
VALIDATOR_PATH = ROOT / "scripts" / "validate_datasets.py"

OLD_VERSION_HASHES = {
    V014_PATH: "ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5",
    V015_PATH: "03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c",
    V016_PATH: "94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5",
    V017_PATH: "9339c5cb7891255feba5e50cb7e7ab8a36420dd88eb9ea8499e2700ef40f20b2",
}

_spec = importlib.util.spec_from_file_location("validate_datasets_for_curated_v018", VALIDATOR_PATH)
assert _spec is not None and _spec.loader is not None
validator = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = validator
_spec.loader.exec_module(validator)

VSTATUS = "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET"
STATUS = "CURATED_NOT_REPRODUCED"
QUOTE_NORM = (
    "PDF text layer, whitespace collapsed to single spaces and private-use blank glyphs "
    "normalized to spaces; quote is a verbatim substring after this normalization"
)
REQUIRED_FIELDS = (
    "case_id",
    "topic",
    "quantity",
    "value",
    "unit",
    "value_si",
    "unit_si",
    "conditions",
    "source_kind",
    "doi",
    "zotero_key",
    "attachment_key",
    "page",
    "source_url",
    "quote",
    "pdf_sha256",
    "pdf_filename",
    "retrieved_at",
    "verification_status",
    "notes",
    "scope_limits",
    "provenance",
)
STRING_FIELDS = (
    "case_id",
    "topic",
    "quantity",
    "source_kind",
    "zotero_key",
    "attachment_key",
    "source_url",
    "quote",
    "pdf_sha256",
    "pdf_filename",
    "retrieved_at",
    "verification_status",
    "notes",
    "scope_limits",
)
# reported unit -> (multiplicative factor to SI, SI unit label)
UNIT_TO_SI: dict[str, tuple[float, str]] = {
    "ohm": (1.0, "ohm"),
    "mohm": (1.0e-3, "ohm"),
    "uH": (1.0e-6, "H"),
    "nH": (1.0e-9, "H"),
    "W": (1.0, "W"),
    "K": (1.0, "K"),
    "degC": (1.0, "degC"),
    "K/W": (1.0, "K/W"),
    "%": (0.01, "1"),
    "mm": (1.0e-3, "m"),
    "uohm": (1.0e-6, "ohm"),
    "mW/cm^3": (1.0e3, "W/m^3"),
    "W/m^3": (1.0, "W/m^3"),
    "kW/m^3": (1.0e3, "W/m^3"),
    "1": (1.0, "1"),
    # v018 additions
    "V": (1.0, "V"),
    "MHz": (1.0e6, "Hz"),
    "pF": (1.0e-12, "F"),
}
ALLOWED_SOURCE_KINDS = frozenset(
    {
        "PAPER_EXPERIMENT",
        "PAPER_SIMULATION",
        "PAPER_ANALYTICAL_MODEL",
        "ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT",
        "ENGINEERING_TECHNICAL_GUIDE_CALCULATION",
        "MANUFACTURER_DESIGN_REPORT_MEASUREMENT",
        "ENGINEERING_PRESENTATION",
    }
)
TOPICS = frozenset(
    {
        # v016 topic vocabulary
        "planar_winding_ac_resistance",
        "ac_resistance_model_deviation",
        "dowell_model_deviation",
        "leakage_inductance",
        "converter_loss",
        "planar_transformer_thermal",
        "via_ac_resistance",
        "via_thermal",
        "core_loss",
        "winding_loss",
        "transformer_loss",
        "via_dc_resistance",
        # v018 additions
        "partial_discharge",
        "common_mode_inductance",
        "parasitic_capacitance",
        "planar_winding_thermal",
        "pcb_conductor_thermal",
        "via_current",
    }
)
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
SHA_RE = re.compile(r"^(?:[0-9a-f]{16}|[0-9a-f]{64})$")
PDF_FILENAME_RE = re.compile(r"^[^\\/:]+\.pdf$")
LOCAL_URL_PREFIX = "<ZOTERO_DATA>/storage/"
QUOTE_MAX_CHARS = 300
EMPTY_SKIP_MESSAGE = (
    "curated_benchmark_points_v018.jsonl has 0 entries; content checks are skipped. "
    "Benchmark points remain absent/UNVERIFIED; synthetic rows must not be substituted."
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _reject_non_finite(token: str) -> None:
    raise ValueError(f"JSON constant {token!r} is not allowed (NaN/Infinity)")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_numbers(item)


def _rel_close(observed: float, expected: float, rel_tol: float = 1e-9) -> bool:
    return (
        math.isfinite(observed)
        and math.isfinite(expected)
        and abs(observed - expected) <= rel_tol * max(abs(observed), abs(expected), 1e-300)
    )


def _value_token(value: Any) -> str:
    """Render a reported number the way it appears in a PDF quote (strip .0)."""
    _require(_is_number(value), "value must be numeric")
    if isinstance(value, int):
        return str(value)
    if float(value).is_integer():
        return str(int(value))
    return repr(float(value))


def _load_rows(path: Path | None = None) -> list[dict[str, Any]]:
    target = DATASET_PATH if path is None else path
    rows: list[dict[str, Any]] = []
    with target.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line, parse_constant=_reject_non_finite)
            except ValueError as exc:
                raise AssertionError(f"line {line_no} is not strict JSON: {exc}") from exc
            if not isinstance(obj, dict):
                raise AssertionError(f"line {line_no} is not a JSON object")
            rows.append(obj)
    return rows


def _optional_load(path: Path) -> list[dict[str, Any]] | None:
    if not path.is_file():
        return None
    return _load_rows(path)


def _require_content(rows: list[dict[str, Any]]) -> None:
    """Skip content tests (never fabricate data) when the dataset has no rows."""
    if not rows:
        raise unittest.SkipTest(EMPTY_SKIP_MESSAGE)


def _load_manifest_sources() -> dict[tuple[str, str], dict[str, Any]]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {
        (item["zotero_key"], item["attachment_key"]): item
        for item in manifest.get("scanned_pdfs", [])
    }


def _validate_row_structure(row: dict[str, Any]) -> None:
    """Raise AssertionError when a row violates the curated-benchmark contract."""
    for field in REQUIRED_FIELDS:
        _require(field in row, f"missing required field {field!r}")
    for field in STRING_FIELDS:
        _require(isinstance(row[field], str), f"{field} must be a string")
        _require(bool(row[field].strip()), f"{field} must be non-empty")
    # doi may be null for Zotero items without DOI, but must be valid when present.
    _require(row["doi"] is None or isinstance(row["doi"], str), "doi must be string or null")
    if row["doi"] is not None:
        _require(bool(DOI_RE.match(row["doi"])), f"doi {row['doi']!r} is not DOI-shaped")
    _require(row["topic"] in TOPICS, f"topic {row['topic']!r} not in TOPICS")
    _require(row["source_kind"] in ALLOWED_SOURCE_KINDS, f"source_kind {row['source_kind']!r} not whitelisted")

    # numeric positivity and unit whitelist / SI conversion
    for field in ("value", "value_si"):
        _require(_is_number(row[field]), f"{field} must be numeric")
        _require(not isinstance(row[field], bool), f"{field} must not be boolean")
        _require(math.isfinite(row[field]), f"{field} must be finite")
        _require(row[field] > 0.0, f"{field} must be strictly positive")
    _require(row["unit"] in UNIT_TO_SI, f"unit {row['unit']!r} not whitelisted")
    factor, unit_si = UNIT_TO_SI[row["unit"]]
    _require(row["unit_si"] == unit_si, f"unit_si {row['unit_si']!r} != {unit_si!r}")
    _require(
        _rel_close(row["value_si"], row["value"] * factor),
        f"value_si {row['value_si']!r} != value {row['value']!r} * {factor!r}",
    )

    # conditions dict with finite numbers only
    _require(isinstance(row["conditions"], dict), "conditions must be a dict")
    _require(bool(row["conditions"]), "conditions must not be empty")
    for number in _iter_numbers(row["conditions"]):
        _require(math.isfinite(number), f"non-finite number in conditions: {number!r}")
    if "frequency_hz" in row["conditions"]:
        freq = row["conditions"]["frequency_hz"]
        _require(
            _is_number(freq) and math.isfinite(freq) and freq > 0.0,
            "frequency_hz must be a positive finite number",
        )

    # provenance fields
    _require(bool(row["zotero_key"].strip()), "zotero_key must be non-empty")
    _require(bool(row["attachment_key"].strip()), "attachment_key must be non-empty")
    _require(bool(SHA_RE.match(row["pdf_sha256"])), "pdf_sha256 must be 16 or 64 lowercase hex characters")
    _require(bool(PDF_FILENAME_RE.match(row["pdf_filename"])), "pdf_filename must be a bare file name")
    _require(isinstance(row["page"], int) and not isinstance(row["page"], bool), "page must be an int")
    _require(row["page"] >= 1, "page must be >= 1")
    _require(row["verification_status"] == VSTATUS, f"verification_status must be {VSTATUS!r}")
    _require(row["status"] == STATUS, f"status must be {STATUS!r}")
    expected_url_prefix = "https://doi.org/" if row["doi"] else LOCAL_URL_PREFIX
    _require(
        row["source_url"].startswith(expected_url_prefix),
        f"source_url must start with {expected_url_prefix!r}",
    )
    if row["doi"]:
        _require(row["source_url"] == f"https://doi.org/{row['doi']}", "source_url must be the DOI URL")
    else:
        _require(
            row["source_url"] == f"{LOCAL_URL_PREFIX}{row['attachment_key']}/{row['pdf_filename']}",
            "local source_url must match <ZOTERO_DATA>/storage/<attachment_key>/<pdf_filename>",
        )
    # timestamp is valid ISO-8601
    _require(bool(re.match(r"^\d{4}-\d{2}-\d{2}T", row["retrieved_at"])), "retrieved_at must be ISO-8601")
    try:
        datetime.fromisoformat(row["retrieved_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise AssertionError(f"retrieved_at is not parseable ISO-8601: {exc}") from exc
    # no Windows drive / UNC / file:// path in any string value
    blob = json.dumps(row, ensure_ascii=False)
    _require(
        re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", blob) is None,
        "absolute Windows path found in record",
    )
    _require("file://" not in blob, "file:// URI found in record")
    # usage / license note present
    _require(isinstance(row.get("usage"), str) and bool(row["usage"].strip()), "usage must be non-empty")
    _require(
        isinstance(row.get("license_note"), str) and bool(row["license_note"].strip()),
        "license_note must be non-empty",
    )

    # explicit provenance block must agree with the top-level locators
    provenance = row["provenance"]
    _require(isinstance(provenance, dict), "provenance must be a dict")
    _require(
        set(provenance) == {
            "attachment_key", "full_text_copied", "page", "pdf_filename", "pdf_modified",
            "pdf_sha256", "quote_normalization", "source_type", "zotero_key",
        },
        "provenance keys must match the v017 key set",
    )
    _require(provenance.get("source_type") == "ZOTERO_PDF_PAGE", "provenance.source_type must be ZOTERO_PDF_PAGE")
    for field in ("zotero_key", "attachment_key", "pdf_filename", "pdf_sha256", "page"):
        _require(provenance.get(field) == row[field], f"provenance.{field} must equal top-level {field}")
    _require(provenance.get("full_text_copied") is False, "provenance.full_text_copied must be false")
    _require(provenance.get("pdf_modified") is False, "provenance.pdf_modified must be false")
    _require(
        provenance.get("quote_normalization") == QUOTE_NORM,
        "provenance.quote_normalization must document the v018 normalization",
    )

    # quote sanity
    quote = row["quote"]
    _require(isinstance(quote, str), "quote must be a string")
    _require(0 < len(quote) <= QUOTE_MAX_CHARS, f"quote length {len(quote)} outside 1..{QUOTE_MAX_CHARS}")
    _require("\n" not in quote, "quote must be a single line")
    _require(re.search(r"\d", quote) is not None, "quote must carry at least one digit")
    _require(_value_token(row["value"]) in quote, f"reported value {row['value']!r} does not appear in quote")
    # independent quantity must be explicit in the notes
    _require(
        isinstance(row["notes"], str) and "Independent quantity" in row["notes"],
        "notes must state the independent quantity explicitly",
    )


class TestCuratedBenchmarkPointsV018(unittest.TestCase):
    rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        if not DATASET_PATH.is_file():
            raise AssertionError(f"dataset file missing: {DATASET_PATH}")
        cls.rows = _load_rows()
        _require_content(cls.rows)

    # ------------------------------------------------------------------
    # File-level and schema checks
    # ------------------------------------------------------------------

    def test_load_is_read_only_and_in_scope(self) -> None:
        # Loading twice must return the same actual content (the helper never writes).
        again = _load_rows()
        self.assertEqual(len(again), len(self.rows))
        self.assertGreaterEqual(len(self.rows), 6, "v018 target is 6-10 new curated points")
        self.assertLessEqual(len(self.rows), 10, "v018 scope is 6-10 new curated points")

    def test_schema_units_sources_and_quotes(self) -> None:
        for row in self.rows:
            with self.subTest(case_id=row.get("case_id", "<missing>")):
                _validate_row_structure(row)

    def test_case_ids_unique_and_match_doi_or_local_locator(self) -> None:
        ids = [row["case_id"] for row in self.rows]
        self.assertEqual(len(ids), len(set(ids)), "case_id values must be unique")
        for row in self.rows:
            self.assertTrue(bool(re.search(r"\d", row["quote"])), "quote must carry a digit")
            self.assertTrue(
                bool(row["doi"]) or row["source_url"].startswith(LOCAL_URL_PREFIX),
                "each row needs a DOI or a <ZOTERO_DATA>/storage placeholder locator",
            )

    def test_source_hashes_and_filenames_match_v013_manifest(self) -> None:
        manifest = _load_manifest_sources()
        self.assertGreater(len(manifest), 0, "v013 Zotero manifest is empty or missing")
        for row in self.rows:
            with self.subTest(case_id=row["case_id"]):
                key = (row["zotero_key"], row["attachment_key"])
                self.assertIn(key, manifest, f"source {key} not found in v013 Zotero manifest")
                entry = manifest[key]
                self.assertEqual(row["pdf_sha256"], entry["pdf_sha256"])
                self.assertEqual(row["pdf_filename"], entry["pdf_filename"])
                self.assertTrue(row["pdf_sha256"].startswith(entry["pdf_sha256"]))

    def test_local_zotero_pdf_hashes_when_storage_is_available(self) -> None:
        """Optional read-only check of real PDF files; skipped when storage is absent."""
        storage = os.environ.get("ZOTERO_STORAGE_DIR")
        if not storage or not Path(storage).is_dir():
            self.skipTest(
                "ZOTERO_STORAGE_DIR is not set or unavailable; local PDF hash check skipped "
                "(manifest hash consistency is still checked by the previous test)"
            )
        storage_path = Path(storage)
        for row in self.rows:
            with self.subTest(case_id=row["case_id"]):
                pdf = storage_path / row["attachment_key"] / row["pdf_filename"]
                if not pdf.is_file():
                    self.skipTest(f"local Zotero PDF not present for {row['attachment_key']}; hash check skipped")
                digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
                self.assertTrue(
                    digest.startswith(row["pdf_sha256"]),
                    f"local PDF sha256 {digest[:16]} does not match recorded prefix {row['pdf_sha256']}",
                )

    def test_old_versions_are_unchanged(self) -> None:
        for path, expected in OLD_VERSION_HASHES.items():
            with self.subTest(path=path.name):
                self.assertTrue(path.is_file(), f"older curated file missing: {path}")
                raw = path.read_bytes()
                lf = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                candidates = {
                    hashlib.sha256(raw).hexdigest(),
                    hashlib.sha256(lf).hexdigest(),
                    hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest(),
                }
                self.assertIn(expected, candidates, f"{path.name} changed since v017")

    def test_case_ids_doi_value_pairs_and_quantities_do_not_repeat_older_versions(self) -> None:
        older: list[dict[str, Any]] = []
        loaded_any = False
        for path in (V014_PATH, V015_PATH, V016_PATH, V017_PATH):
            rows = _optional_load(path)
            if rows is not None:
                older.extend(rows)
                loaded_any = True
        if not loaded_any:
            self.skipTest("v014-v017 curated files are not present; cross-version uniqueness not checked")

        old_ids = {row["case_id"] for row in older}
        overlap = {row["case_id"] for row in self.rows} & old_ids
        self.assertEqual(overlap, set(), f"v018 repeats older case_id(s): {sorted(overlap)}")

        # same DOI + same reported value must not be re-entered under a new name
        old_doi_value = {
            (row["doi"].lower(), row["value_si"], row["unit_si"])
            for row in older
            if row["doi"] is not None
        }
        for row in self.rows:
            if row["doi"] is not None:
                key = (row["doi"].lower(), row["value_si"], row["unit_si"])
                self.assertNotIn(key, old_doi_value, f"DOI+value duplicate of older row: {row['case_id']}")

        # same source + same quantity is a rename duplicate even if DOI/value wording changes
        old_quantities = {
            (row["zotero_key"], row["attachment_key"], row["quantity"]) for row in older
        }
        for row in self.rows:
            key = (row["zotero_key"], row["attachment_key"], row["quantity"])
            self.assertNotIn(key, old_quantities, f"same source+quantity repeated: {row['case_id']}")

        # same source + same SI value (also covers no-DOI sources) must not be a new row
        old_source_value = {
            (row["zotero_key"], row["attachment_key"], row["value_si"], row["unit_si"])
            for row in older
        }
        for row in self.rows:
            key = (row["zotero_key"], row["attachment_key"], row["value_si"], row["unit_si"])
            self.assertNotIn(key, old_source_value, f"same source+value repeated: {row['case_id']}")

        # v018 sources must be new sources (no source reused from v014-v017)
        old_sources = {(row["zotero_key"], row["attachment_key"]) for row in older}
        reused = {(row["zotero_key"], row["attachment_key"]) for row in self.rows} & old_sources
        self.assertEqual(reused, set(), f"v018 reuses older source(s): {sorted(reused)}")

    def test_independent_quantities_are_distinct_within_v018(self) -> None:
        seen_quantity: set[tuple[str, str, str]] = set()
        seen_doi_value: set[tuple[str, float, str]] = set()
        seen_source_value: set[tuple[str, str, float, str]] = set()
        for row in self.rows:
            qkey = (row["zotero_key"], row["attachment_key"], row["quantity"])
            self.assertNotIn(qkey, seen_quantity, f"quantity repeated within v018: {row['case_id']}")
            seen_quantity.add(qkey)
            skey = (row["zotero_key"], row["attachment_key"], row["value_si"], row["unit_si"])
            self.assertNotIn(skey, seen_source_value, f"same source+value repeated within v018: {row['case_id']}")
            seen_source_value.add(skey)
            if row["doi"] is not None:
                dkey = (row["doi"].lower(), row["value_si"], row["unit_si"])
                self.assertNotIn(dkey, seen_doi_value, f"DOI+value repeated within v018: {row['case_id']}")
                seen_doi_value.add(dkey)
            self.assertIn("Independent quantity", row["notes"])

    def test_topics_and_source_kinds_cover_new_benchmark_families(self) -> None:
        topics = {row["topic"] for row in self.rows}
        for expected in (
            "partial_discharge",
            "common_mode_inductance",
            "parasitic_capacitance",
            "planar_winding_thermal",
            "pcb_conductor_thermal",
            "via_current",
            "planar_transformer_thermal",
            "winding_loss",
            "planar_winding_ac_resistance",
        ):
            self.assertIn(expected, topics)
        kinds = {row["source_kind"] for row in self.rows}
        for expected in ("PAPER_EXPERIMENT", "PAPER_SIMULATION"):
            self.assertIn(expected, kinds)
        # curated values are provenance-checked, never marked reproduced by PM-DOS
        for row in self.rows:
            self.assertEqual(row["status"], STATUS)
            self.assertEqual(row["verification_status"], VSTATUS)
            self.assertNotIn(row["source_kind"], {"VERIFIED", "MANUFACTURER_CONFIRMED"})

    # ------------------------------------------------------------------
    # Provenance via the standalone dataset validator
    # ------------------------------------------------------------------

    def test_each_record_passes_validate_record_without_warnings(self) -> None:
        for row in self.rows:
            with self.subTest(case_id=row["case_id"]):
                result = validator.validate_record(row)
                self.assertEqual(result["failures"], [], f"validator failures: {result['failures']}")
                self.assertEqual(result["warnings"], [], f"validator warnings: {result['warnings']}")

    def test_temporary_copy_validates_as_verified_whole_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="curated_v018_") as tmp:
            target = Path(tmp) / "datasets" / "literature" / DATASET_PATH.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(DATASET_PATH, target)
            report = validator.validate_root(Path(tmp) / "datasets")
            self.assertEqual(report["status"], "VERIFIED")
            self.assertEqual(report["exit_code"], 0)
            self.assertEqual(report["failure_count"], 0, report["failures"])
            self.assertEqual(report["records"], len(self.rows))
            self.assertEqual(
                report["files"][0]["sha256"],
                validator.hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest(),
            )

    # ------------------------------------------------------------------
    # Companion documentation cross-reference
    # ------------------------------------------------------------------

    def test_all_case_ids_are_documented(self) -> None:
        self.assertTrue(DOC_PATH.is_file(), f"companion document missing: {DOC_PATH}")
        doc_text = DOC_PATH.read_text(encoding="utf-8")
        for row in self.rows:
            with self.subTest(case_id=row["case_id"]):
                self.assertIn(row["case_id"], doc_text)


class TestCuratedBenchmarkV018Helpers(unittest.TestCase):
    """Pure helper checks that do not depend on the delivered rows."""

    def test_unit_whitelist_conversions_are_exact(self) -> None:
        self.assertEqual(UNIT_TO_SI["mohm"], (1.0e-3, "ohm"))
        self.assertEqual(UNIT_TO_SI["uH"], (1.0e-6, "H"))
        self.assertEqual(UNIT_TO_SI["nH"], (1.0e-9, "H"))
        self.assertEqual(UNIT_TO_SI["degC"], (1.0, "degC"))
        self.assertEqual(UNIT_TO_SI["K/W"], (1.0, "K/W"))
        self.assertEqual(UNIT_TO_SI["W"], (1.0, "W"))
        self.assertEqual(UNIT_TO_SI["%"], (0.01, "1"))
        self.assertEqual(UNIT_TO_SI["1"], (1.0, "1"))
        self.assertEqual(UNIT_TO_SI["V"], (1.0, "V"))
        self.assertEqual(UNIT_TO_SI["MHz"], (1.0e6, "Hz"))
        self.assertEqual(UNIT_TO_SI["pF"], (1.0e-12, "F"))
        self.assertTrue(_rel_close(603 * UNIT_TO_SI["V"][0], 603.0))
        self.assertTrue(_rel_close(94.3 * UNIT_TO_SI["uH"][0], 9.43e-05))
        self.assertTrue(_rel_close(128.31 * UNIT_TO_SI["MHz"][0], 128310000.0))
        self.assertTrue(_rel_close(7.4 * UNIT_TO_SI["pF"][0], 7.4e-12))
        self.assertTrue(_rel_close(22.1 * UNIT_TO_SI["mohm"][0], 0.0221))
        self.assertEqual(_value_token(603), "603")
        self.assertEqual(_value_token(94.3), "94.3")
        self.assertEqual(_value_token(108.5), "108.5")
        self.assertEqual(_value_token(128.31), "128.31")
        self.assertEqual(_value_token(7.4), "7.4")
        self.assertEqual(_value_token(0.083), "0.083")
        self.assertEqual(_value_token(4.8), "4.8")

    def test_topics_and_units_are_whitelisted(self) -> None:
        for topic in (
            "partial_discharge",
            "common_mode_inductance",
            "parasitic_capacitance",
            "planar_winding_thermal",
            "pcb_conductor_thermal",
            "via_current",
            "planar_transformer_thermal",
            "winding_loss",
            "planar_winding_ac_resistance",
        ):
            self.assertIn(topic, TOPICS)
        for unit in ("1", "V", "MHz", "pF"):
            self.assertIn(unit, UNIT_TO_SI)

    def test_empty_rows_skip_with_unverified_message(self) -> None:
        with self.assertRaises(unittest.SkipTest) as ctx:
            _require_content([])
        message = str(ctx.exception)
        self.assertIn("UNVERIFIED", message)
        self.assertIn("skipped", message)
        self.assertIn("synthetic rows must not be substituted", message)

    def test_empty_temp_file_loads_as_empty_without_fabrication(self) -> None:
        with tempfile.TemporaryDirectory(prefix="curated_v018_empty_") as tmp:
            empty = Path(tmp) / "curated_benchmark_points_v018.jsonl"
            empty.write_text("", encoding="utf-8")
            rows = _load_rows(empty)
            self.assertEqual(rows, [])
            with self.assertRaises(unittest.SkipTest):
                _require_content(rows)

    def test_row_checker_rejects_bad_synthetic_rows(self) -> None:
        # Synthetic copies are built in memory only to prove the checker has teeth;
        # nothing here is written to the dataset.
        base = {
            "case_id": "synthetic-v018-unit-probe",
            "topic": "via_thermal",
            "quantity": "probe_via_temperature",
            "value": 109,
            "unit": "degC",
            "value_si": 109.0,
            "unit_si": "degC",
            "conditions": {"frequency_hz": 1000.0},
            "source_kind": "ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT",
            "doi": "10.1234/example.1",
            "zotero_key": "ABCDEFGH",
            "attachment_key": "12345678",
            "page": 1,
            "source_url": "https://doi.org/10.1234/example.1",
            "quote": "the via temperature was 109 degC",
            "pdf_sha256": "0123456789abcdef",
            "pdf_filename": "synthetic.pdf",
            "retrieved_at": "2026-12-29T00:00:00Z",
            "verification_status": VSTATUS,
            "status": STATUS,
            "notes": "probe. Independent quantity: synthetic test-only quantity.",
            "scope_limits": "probe",
            "usage": "probe",
            "license_note": "probe",
            "provenance": {
                "source_type": "ZOTERO_PDF_PAGE",
                "zotero_key": "ABCDEFGH",
                "attachment_key": "12345678",
                "pdf_filename": "synthetic.pdf",
                "pdf_sha256": "0123456789abcdef",
                "page": 1,
                "full_text_copied": False,
                "pdf_modified": False,
                "quote_normalization": QUOTE_NORM,
            },
        }
        _validate_row_structure(base)
        bad_cases = {
            "zero value": {"value": 0.0, "value_si": 0.0},
            "negative value": {"value": -1.0, "value_si": -1.0},
            "unknown unit": {"unit": "furlong", "value_si": 1.0, "unit_si": "m"},
            "wrong si conversion": {"value": 100.0, "unit": "mohm", "value_si": 1.0, "unit_si": "ohm"},
            "dimensionless wrong si": {"value": 17.98, "unit": "1", "value_si": 0.1798, "unit_si": "1"},
            "wrong MHz si conversion": {"value": 128.31, "unit": "MHz", "value_si": 128.31, "unit_si": "Hz"},
            "wrong pF si conversion": {"value": 7.4, "unit": "pF", "value_si": 7.4, "unit_si": "F"},
            "quote too long": {"quote": "x" * QUOTE_MAX_CHARS + " 109"},
            "quote without digit": {"quote": "no digits here"},
            "quote without reported value": {"quote": "the value is 99.9 degC"},
            "bad sha": {"pdf_sha256": "not-a-sha"},
            "bad verification status": {"verification_status": "VERIFIED"},
            "bad source kind": {"source_kind": "MANUFACTURER_CONFIRMED"},
            "unknown topic": {"topic": "not_a_topic"},
            "absolute path quote": {"quote": "see C:\\Users\\someone\\file.pdf 109"},
            "missing field": {"notes": None},
            "missing independent quantity": {"notes": "probe without the required phrase."},
            "provenance hash mismatch": {"provenance": dict(base["provenance"], pdf_sha256="fedcba9876543210")},
            "provenance copied text": {"provenance": dict(base["provenance"], full_text_copied=True)},
            "provenance normalization missing": {"provenance": dict(base["provenance"], quote_normalization="raw")},
            "provenance extra key": {"provenance": dict(base["provenance"], extra="x")},
            "wrong local url for doi": {"source_url": "<ZOTERO_DATA>/storage/12345678/synthetic.pdf"},
        }
        for name, patch in bad_cases.items():
            with self.subTest(case=name):
                probe = dict(base)
                if patch == {"notes": None}:
                    probe.pop("notes")
                else:
                    probe.update(patch)
                with self.assertRaises(AssertionError):
                    _validate_row_structure(probe)


if __name__ == "__main__":
    unittest.main()
