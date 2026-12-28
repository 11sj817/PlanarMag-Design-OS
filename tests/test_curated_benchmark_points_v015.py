"""Read-only validation of the v015 curated benchmark points.

The tests read ``datasets/literature/curated_benchmark_points_v015.jsonl`` (and
``docs/research/curated_benchmarks_v015.md`` for a cross-reference check) only.
They never write to the dataset, never touch Zotero and never use the network.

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
* whitelisted topics and ``source_kind`` values;
* provenance fields: DOI or local ``<ZOTERO_DATA>/...`` placeholder
  ``source_url``, ``zotero_key``, ``attachment_key``, ``pdf_sha256`` (16 or 64
  lowercase hex), ``page`` >= 1, ISO-8601 ``retrieved_at``,
  ``verification_status``/``status`` markers, and a ``provenance`` block that
  is consistent with the top-level locators;
* ``quote`` non-empty, single line, <= 300 characters, carrying a digit and
  the reported ``value``;
* every record passes ``scripts/validate_datasets.py`` (no failures and no
  warnings) and a temporary copy of the file validates as VERIFIED;
* no ``case_id`` collides with the v014 curated benchmark set (read-only check);
* every ``case_id`` is referenced in the companion research document.
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v015.jsonl"
DOC_PATH = ROOT / "docs" / "research" / "curated_benchmarks_v015.md"
V014_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v014.jsonl"
VALIDATOR_PATH = ROOT / "scripts" / "validate_datasets.py"

_spec = importlib.util.spec_from_file_location("validate_datasets_for_curated_v015", VALIDATOR_PATH)
assert _spec is not None and _spec.loader is not None
validator = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = validator
_spec.loader.exec_module(validator)

VSTATUS = "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET"
STATUS = "CURATED_NOT_REPRODUCED"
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
    "mW/cm^3": (1.0e3, "W/m^3"),
    "W/m^3": (1.0, "W/m^3"),
    "kW/m^3": (1.0e3, "W/m^3"),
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
        "planar_winding_ac_resistance",
        "ac_resistance_model_deviation",
        "dowell_model_deviation",
        "leakage_inductance",
        "converter_loss",
        "planar_transformer_thermal",
        "via_ac_resistance",
        "via_thermal",
        "core_loss",
    }
)
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
SHA_RE = re.compile(r"^(?:[0-9a-f]{16}|[0-9a-f]{64})$")
PDF_FILENAME_RE = re.compile(r"^[^\\/:]+\.pdf$")
LOCAL_URL_PREFIX = "<ZOTERO_DATA>/storage/"
QUOTE_MAX_CHARS = 300
EMPTY_SKIP_MESSAGE = (
    "curated_benchmark_points_v015.jsonl has 0 entries; content checks are skipped. "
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
            except Exception as exc:  # noqa: BLE001 - re-raised with line context
                raise AssertionError(f"line {line_no} is not strict JSON: {exc}") from exc
            if not isinstance(obj, dict):
                raise AssertionError(f"line {line_no} is not a JSON object")
            rows.append(obj)
    return rows


def _require_content(rows: list[dict[str, Any]]) -> None:
    """Skip content tests (never fabricate data) when the dataset has no rows."""
    if not rows:
        raise unittest.SkipTest(EMPTY_SKIP_MESSAGE)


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
    _require(provenance.get("source_type") == "ZOTERO_PDF_PAGE", "provenance.source_type must be ZOTERO_PDF_PAGE")
    for field in ("zotero_key", "attachment_key", "pdf_filename", "pdf_sha256", "page"):
        _require(provenance.get(field) == row[field], f"provenance.{field} must equal top-level {field}")
    _require(provenance.get("full_text_copied") is False, "provenance.full_text_copied must be false")
    _require(provenance.get("pdf_modified") is False, "provenance.pdf_modified must be false")

    # quote sanity
    quote = row["quote"]
    _require(isinstance(quote, str), "quote must be a string")
    _require(0 < len(quote) <= QUOTE_MAX_CHARS, f"quote length {len(quote)} outside 1..{QUOTE_MAX_CHARS}")
    _require("\n" not in quote, "quote must be a single line")
    _require(re.search(r"\d", quote) is not None, "quote must carry at least one digit")
    _require(_value_token(row["value"]) in quote, f"reported value {row['value']!r} does not appear in quote")


class TestCuratedBenchmarkPointsV015(unittest.TestCase):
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
        self.assertGreaterEqual(len(self.rows), 6, "v015 target is 6-10 new curated points")
        self.assertLessEqual(len(self.rows), 10, "v015 scope is 6-10 new curated points")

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

    def test_case_ids_do_not_repeat_v014(self) -> None:
        if not V014_PATH.is_file():
            self.skipTest("v014 curated file is not present; uniqueness against v014 not checked")
        v014_ids = {row["case_id"] for row in _load_rows(V014_PATH)}
        overlap = {row["case_id"] for row in self.rows} & v014_ids
        self.assertEqual(overlap, set(), f"v015 repeats v014 case_id(s): {sorted(overlap)}")

    def test_topics_and_source_kinds_cover_new_benchmark_families(self) -> None:
        topics = {row["topic"] for row in self.rows}
        for expected in ("planar_winding_ac_resistance", "leakage_inductance", "planar_transformer_thermal", "via_thermal"):
            self.assertIn(expected, topics)
        kinds = {row["source_kind"] for row in self.rows}
        self.assertIn("PAPER_EXPERIMENT", kinds)
        self.assertIn("PAPER_SIMULATION", kinds)
        # curated values are provenance-checked, never marked reproduced by PM-DOS
        for row in self.rows:
            self.assertEqual(row["status"], STATUS)
            self.assertEqual(row["verification_status"], VSTATUS)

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
        with tempfile.TemporaryDirectory(prefix="curated_v015_") as tmp:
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


class TestCuratedBenchmarkV015Helpers(unittest.TestCase):
    """Pure helper checks that do not depend on the delivered rows."""

    def test_unit_whitelist_conversions_are_exact(self) -> None:
        self.assertEqual(UNIT_TO_SI["mohm"], (1.0e-3, "ohm"))
        self.assertEqual(UNIT_TO_SI["uH"], (1.0e-6, "H"))
        self.assertEqual(UNIT_TO_SI["nH"], (1.0e-9, "H"))
        self.assertEqual(UNIT_TO_SI["degC"], (1.0, "degC"))
        self.assertEqual(UNIT_TO_SI["K/W"], (1.0, "K/W"))
        self.assertEqual(UNIT_TO_SI["W"], (1.0, "W"))
        self.assertTrue(_rel_close(54.3 * UNIT_TO_SI["mohm"][0], 0.0543))
        self.assertTrue(_rel_close(61.9 * UNIT_TO_SI["nH"][0], 6.19e-8))
        self.assertTrue(_rel_close(1.98 * UNIT_TO_SI["uH"][0], 1.98e-6))
        self.assertEqual(_value_token(32.0), "32")
        self.assertEqual(_value_token(1.5), "1.5")

    def test_empty_rows_skip_with_unverified_message(self) -> None:
        with self.assertRaises(unittest.SkipTest) as ctx:
            _require_content([])
        message = str(ctx.exception)
        self.assertIn("UNVERIFIED", message)
        self.assertIn("skipped", message)
        self.assertIn("synthetic rows must not be substituted", message)

    def test_empty_temp_file_loads_as_empty_without_fabrication(self) -> None:
        with tempfile.TemporaryDirectory(prefix="curated_v015_empty_") as tmp:
            empty = Path(tmp) / "curated_benchmark_points_v015.jsonl"
            empty.write_text("", encoding="utf-8")
            rows = _load_rows(empty)
            self.assertEqual(rows, [])
            with self.assertRaises(unittest.SkipTest):
                _require_content(rows)

    def test_row_checker_rejects_bad_synthetic_rows(self) -> None:
        # Synthetic copies are built in memory only to prove the checker has teeth;
        # nothing here is written to the dataset.
        base = {
            "case_id": "synthetic-v015-unit-probe",
            "topic": "via_thermal",
            "quantity": "probe",
            "value": 261.0,
            "unit": "K/W",
            "value_si": 261.0,
            "unit_si": "K/W",
            "conditions": {"frequency_hz": 1000.0},
            "source_kind": "PAPER_SIMULATION",
            "doi": "10.1234/example.1",
            "zotero_key": "ABCDEFGH",
            "attachment_key": "12345678",
            "page": 1,
            "source_url": "https://doi.org/10.1234/example.1",
            "quote": "the value is 261 K/W",
            "pdf_sha256": "0123456789abcdef",
            "pdf_filename": "synthetic.pdf",
            "retrieved_at": "2026-12-28T00:00:00Z",
            "verification_status": VSTATUS,
            "status": STATUS,
            "notes": "probe",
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
            },
        }
        _validate_row_structure(base)
        bad_cases = {
            "zero value": {"value": 0.0, "value_si": 0.0},
            "negative value": {"value": -1.0, "value_si": -1.0},
            "unknown unit": {"unit": "furlong", "value_si": 1.0, "unit_si": "m"},
            "wrong si conversion": {"value": 100.0, "unit": "mohm", "value_si": 1.0, "unit_si": "ohm"},
            "quote too long": {"quote": "x" * QUOTE_MAX_CHARS + " 261"},
            "quote without digit": {"quote": "no digits here"},
            "quote without reported value": {"quote": "the value is 999 K/W"},
            "bad sha": {"pdf_sha256": "not-a-sha"},
            "bad verification status": {"verification_status": "VERIFIED"},
            "bad source kind": {"source_kind": "MANUFACTURER_CONFIRMED"},
            "absolute path quote": {"quote": "see C:\\Users\\someone\\file.pdf 261"},
            "missing field": {"notes": None},
            "provenance hash mismatch": {"provenance": dict(base["provenance"], pdf_sha256="fedcba9876543210")},
            "provenance copied text": {"provenance": dict(base["provenance"], full_text_copied=True)},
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
