"""Tests for the standalone datasets validation tool (scripts/validate_datasets.py).

All fixtures are small synthetic JSON/JSONL trees built inside temporary
directories; the tests never read or write the real ``datasets/`` contents or
the default artifact path.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_datasets.py"
DEFAULT_ARTIFACT = ROOT / "artifacts" / "validation" / "datasets_validation_v013.json"

_spec = importlib.util.spec_from_file_location("validate_datasets_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
validator = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = validator
_spec.loader.exec_module(validator)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------
def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_jsonl(path: Path, lines: list[str]) -> Path:
    return _write(path, "\n".join(lines) + "\n")


def _external(record_id: str = "rec-1", **overrides) -> dict:
    rec = {
        "record_id": record_id,
        "title": "Planar transformer via loss measurement",
        "source_url": "https://example.org/papers/planar-via-loss",
        "doi": "10.1234/planar.2026.001",
        "retrieved_at": "2026-12-28T10:00:00+08:00",
        "license": "CC-BY-4.0",
        "usage": "research-benchmark-comparison",
        "status": "UNVERIFIED",
        "value_si": 1.5,
        "unit": "1",
    }
    rec.update(overrides)
    return rec


def _internal(record_id: str = "syn-1", **overrides) -> dict:
    rec = {
        "record_id": record_id,
        "source_type": "synthetic",
        "generated_at": "2026-12-28T00:00:00+00:00",
        "license": "internal-use-only",
        "usage": "unit-test-fixture",
        "status": "UNVERIFIED",
        "value_si": 2.5,
    }
    rec.update(overrides)
    return rec


def _build_clean_fixture(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _write(root / "README.md", "# Synthetic fixture readme\n")
    _write(root / "SCHEMA.md", "# Synthetic fixture schema\n")
    (root / "empty_dir").mkdir(exist_ok=True)
    _write_jsonl(
        root / "web" / "records.jsonl",
        [
            json.dumps(_external(record_id="web-1")),
            # A URL whose path contains /home/alice is NOT a local path leak.
            json.dumps(
                _external(
                    record_id="web-2",
                    doi="10.1234/planar.2026.002",
                    source_url="https://example.org/home/alice/paper",
                )
            ),
        ],
    )
    _write_jsonl(
        root / "internal" / "generated.jsonl",
        [
            json.dumps(_internal(record_id="syn-1")),
            json.dumps(
                {
                    "record_id": "syn-2",
                    "generated_at": "2026-12-28",
                    "internal": True,
                    "source_type": "synthetic",
                    "license": "internal-use-only",
                    "usage_note": "synthetic fixture",
                }
            ),
        ],
    )
    _write(
        root / "wrapper.json",
        json.dumps(
            {
                "dataset": "wrapper with shared provenance",
                "source_url": "https://example.org/datasets/planar-vias",
                "retrieved_at": "2026-12-28T12:00:00Z",
                "license": "CC-BY-4.0",
                "usage": "benchmark-reference",
                "records": [
                    {"record_id": "wrap-1", "value_si": 0.1, "unit": "ohm"},
                    {"record_id": "wrap-2", "value_si": 0.2, "unit": "ohm"},
                ],
            },
            indent=2,
        ),
    )
    return root


def _run_cli(root: Path, output: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--output", str(output), *extra],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _default_artifact_state():
    if DEFAULT_ARTIFACT.exists():
        return hashlib.sha256(DEFAULT_ARTIFACT.read_bytes()).hexdigest()
    return None


def _raise_constant(token: str):
    raise AssertionError(f"report JSON contains non-finite literal: {token}")


# ---------------------------------------------------------------------------
# Clean fixtures
# ---------------------------------------------------------------------------
class TestCleanDatasets(unittest.TestCase):
    def test_clean_jsonl_and_wrapped_json_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_clean_fixture(Path(tmp) / "fixture")
            report = validator.validate_root(root)

            self.assertEqual(report["status"], "VERIFIED", msg=report["failures"])
            self.assertEqual(report["exit_code"], 0)
            self.assertEqual(report["records"], 6)
            self.assertEqual(report["failure_count"], 0)
            self.assertEqual(report["warning_count"], 0, msg=report["warnings"])
            self.assertEqual(len(report["files"]), 3)
            self.assertEqual([f["records"] for f in report["files"]], [2, 2, 2])
            for entry in report["files"]:
                self.assertEqual(entry["status"], "VERIFIED")
                self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
                self.assertFalse(Path(entry["path"]).is_absolute())
            self.assertEqual(report["root"], "fixture")
            # README.md / SCHEMA.md and the empty directory are skipped
            self.assertEqual(sorted(report["skipped"]["documentation_files"]), ["README.md", "SCHEMA.md"])
            self.assertEqual(report["skipped"]["empty_directories"], ["empty_dir"])
            self.assertFalse(any("README" in f["path"] or "SCHEMA" in f["path"] for f in report["files"]))
            # Report never embeds the absolute temp directory.
            self.assertNotIn(str(root), json.dumps(report, ensure_ascii=False))
            self.assertEqual(report["duplicates"], {"records": [], "dois": []})

    def test_json_container_forms_and_shared_or_nested_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "forms"
            root.mkdir()
            _write(
                root / "array.json",
                json.dumps(
                    [
                        _external(record_id="arr-1", doi="10.1234/forms.1"),
                        _external(record_id="arr-2", doi="10.1234/forms.2"),
                    ]
                ),
            )
            _write(
                root / "wrapper_items.json",
                json.dumps(
                    {
                        "source_url": "https://example.org/ds",
                        "retrieved_at": "2026-12-28",
                        "license": "CC-BY-4.0",
                        "usage": "benchmark",
                        "items": [{"record_id": "it-1", "v": 1}, {"record_id": "it-2", "v": 2}],
                    }
                ),
            )
            _write(root / "single.json", json.dumps(_external(record_id="single-1", doi="10.1234/forms.3")))
            # "data" inside a record-like object is a data field, not a wrapper.
            _write(
                root / "record_with_data.json",
                json.dumps(
                    {
                        "record_id": "data-record",
                        "source_url": "https://example.org/d",
                        "retrieved_at": "2026-12-28",
                        "license": "CC-BY-4.0",
                        "usage": "benchmark",
                        "data": [{"x": 1}, {"x": 2}],
                    }
                ),
            )
            # "data" in a non-record metadata object is a record container.
            _write(
                root / "wrapper_data.json",
                json.dumps(
                    {
                        "source_url": "https://example.org/ds2",
                        "retrieved_at": "2026-12-28",
                        "license": "CC-BY-4.0",
                        "usage": "benchmark",
                        "data": [{"v": 1}, {"v": 2}],
                    }
                ),
            )
            _write(
                root / "nested_provenance.json",
                json.dumps(
                    {
                        "record_id": "prov-1",
                        "provenance": {
                            "source_url": "https://example.org/p",
                            "retrieved_at": "2026-12-28",
                            "license": "CC-BY-4.0",
                            "usage": "benchmark",
                        },
                        "value": 1,
                    }
                ),
            )
            _write(root / "empty_array.json", "[]")
            _write(
                root / "wrapper_empty.json",
                json.dumps(
                    {
                        "source_url": "https://example.org/ds3",
                        "retrieved_at": "2026-12-28",
                        "license": "CC-BY-4.0",
                        "records": [],
                    }
                ),
            )

            report = validator.validate_root(root)
            self.assertEqual(report["failure_count"], 0, msg=report["failures"])
            self.assertEqual(report["records"], 9)
            self.assertEqual(report["status"], "VERIFIED")
            self.assertEqual(Counter(w["code"] for w in report["warnings"]), Counter({"empty_dataset_file": 2}))
            by_name = {f["path"].split("/")[-1]: f for f in report["files"]}
            self.assertEqual(by_name["array.json"]["records"], 2)
            self.assertEqual(by_name["record_with_data.json"]["records"], 1)
            self.assertEqual(by_name["wrapper_data.json"]["records"], 2)
            self.assertEqual(by_name["nested_provenance.json"]["records"], 1)
            self.assertEqual(by_name["empty_array.json"]["records"], 0)
            self.assertEqual(by_name["empty_array.json"]["status"], "UNVERIFIED")
            self.assertEqual(by_name["wrapper_empty.json"]["status"], "UNVERIFIED")


# ---------------------------------------------------------------------------
# Syntax / numeric strictness
# ---------------------------------------------------------------------------
class TestSyntaxAndNumbers(unittest.TestCase):
    def test_bad_json_and_jsonl_syntax_fail_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "bad_json"
            _write_jsonl(
                root / "mixed.jsonl",
                [
                    json.dumps(_external(record_id="ok-1")),
                    '{"broken": ',
                    json.dumps(_external(record_id="ok-2", doi="10.1234/planar.2026.002")),
                ],
            )
            _write(root / "broken.json", '{"record_id": "x", }')
            out = tmp_path / "out" / "bad.json"

            proc = _run_cli(root, out)
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["status"], "FAILED")
            self.assertEqual(written["exit_code"], 1)
            invalid = [p for p in written["failures"] if p["code"] == "invalid_json"]
            self.assertEqual(len(invalid), 2)
            jsonl_err = next(p for p in invalid if p["file"].endswith("mixed.jsonl"))
            self.assertEqual(jsonl_err["line"], 2)
            self.assertEqual(jsonl_err["record"], 2)
            by_name = {f["path"].split("/")[-1]: f for f in written["files"]}
            self.assertEqual(by_name["mixed.jsonl"]["records"], 2)
            self.assertEqual(by_name["mixed.jsonl"]["status"], "FAILED")
            self.assertEqual(by_name["broken.json"]["records"], 0)
            self.assertEqual(by_name["broken.json"]["status"], "FAILED")

    def test_invalid_structures_and_record_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "shapes"
            _write(root / "scalar.json", "42")
            _write(
                root / "array.json",
                json.dumps([1, "x", _external(record_id="ok-in-array", doi="10.1234/shape.1")]),
            )
            report = validator.validate_root(root)
            codes = Counter(p["code"] for p in report["failures"])
            self.assertEqual(codes["invalid_structure"], 1)
            self.assertEqual(codes["invalid_record_type"], 2)
            self.assertEqual(report["status"], "FAILED")
            by_name = {f["path"].split("/")[-1]: f for f in report["files"]}
            self.assertEqual(by_name["scalar.json"]["records"], 0)
            self.assertEqual(by_name["array.json"]["records"], 1)
            invalid_records = [p for p in report["failures"] if p["code"] == "invalid_record_type"]
            self.assertEqual(sorted(p["record"] for p in invalid_records), [1, 2])

    def test_nan_infinity_and_overflow_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "nan"
            _write_jsonl(
                root / "values.jsonl",
                [
                    json.dumps(_external(record_id="ok")),
                    '{"record_id": "nan-literal", "source_url": "https://example.org/x", '
                    '"retrieved_at": "2026-12-28", "license": "CC-BY-4.0", "value": NaN}',
                    '{"record_id": "inf-overflow", "source_url": "https://example.org/y", '
                    '"retrieved_at": "2026-12-28", "license": "CC-BY-4.0", "value": 1e999}',
                    '{"record_id": "nan-string", "source_url": "https://example.org/z", '
                    '"retrieved_at": "2026-12-28", "license": "CC-BY-4.0", "value": "NaN"}',
                ],
            )
            _write(
                root / "infinity.json",
                '{"record_id": "inf-literal", "source_url": "https://example.org/i", '
                '"retrieved_at": "2026-12-28", "license": "CC-BY-4.0", "value": Infinity}',
            )
            report = validator.validate_root(root)
            nonfinite = [p for p in report["failures"] if p["code"] == "non_finite_number"]
            self.assertEqual(len(nonfinite), 4, msg=report["failures"])
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["exit_code"], 1)
            by_loc = {(p["file"].split("/")[-1], p["line"], p["field"]) for p in nonfinite}
            self.assertIn(("values.jsonl", 2, None), by_loc)
            self.assertIn(("values.jsonl", 3, "value"), by_loc)
            self.assertIn(("values.jsonl", 4, "value"), by_loc)
            self.assertIn(("infinity.json", None, None), by_loc)

            # The report itself must be strict JSON without NaN/Infinity tokens.
            out = validator.write_report(report, tmp_path / "nan_report.json")
            text = out.read_text(encoding="utf-8")
            parsed = json.loads(text, parse_constant=_raise_constant)
            self.assertEqual(parsed["status"], "FAILED")

            def assert_no_non_finite(value):
                if isinstance(value, float):
                    self.assertTrue(value == value and value not in (float("inf"), float("-inf")))
                elif isinstance(value, dict):
                    for item in value.values():
                        assert_no_non_finite(item)
                elif isinstance(value, list):
                    for item in value:
                        assert_no_non_finite(item)

            assert_no_non_finite(parsed)
            # No raw non-finite JSON literal survived into the report body.
            self.assertNotRegex(text, r":\s*(?:NaN|-?Infinity)\s*[,}\]]")

    def test_non_finite_in_wrapper_context_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            _write(
                root / "wrapper.json",
                '{"source_url": "https://example.org/d", "retrieved_at": "2026-12-28", '
                '"license": "CC-BY-4.0", "limit": 1e999, "records": [{"record_id": "w1"}]}',
            )
            report = validator.validate_root(root)
            codes = [p["code"] for p in report["failures"]]
            self.assertIn("non_finite_number", codes)
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["records"], 1)


# ---------------------------------------------------------------------------
# Provenance rules
# ---------------------------------------------------------------------------
class TestProvenanceRules(unittest.TestCase):
    def test_missing_source_fails_but_internal_markers_are_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            _write_jsonl(
                root / "records.jsonl",
                [
                    json.dumps(_external(record_id="no-source", source_url=None, doi=None)),
                    json.dumps(
                        {
                            "record_id": "int-1",
                            "internal": True,
                            "generated_at": "2026-12-28T00:00:00Z",
                            "license": "internal-use-only",
                        }
                    ),
                    json.dumps(
                        {
                            "record_id": "int-2",
                            "source_type": "synthetic",
                            "generated_at": "2026-12-28T00:00:00Z",
                        }
                    ),
                    json.dumps(
                        {
                            "record_id": "int-3",
                            "internal": True,
                            "generated_at": "2026-12-28T00:00:00Z",
                        }
                    ),
                    json.dumps(
                        {
                            "record_id": "ext-doi",
                            "source_doi": "10.1234/planar.ext.1",
                            "recorded_at": "2026-12-28",
                            "terms": "metadata-only",
                        }
                    ),
                ],
            )
            report = validator.validate_root(root)
            self.assertEqual([p["code"] for p in report["failures"]], ["missing_source"])
            self.assertEqual(report["failures"][0]["record"], 1)
            # Only int-3 lacks a license/usage/source_type description: WARN, not FAIL.
            self.assertEqual([p["code"] for p in report["warnings"]], ["missing_license_usage"])
            self.assertEqual(report["warnings"][0]["record"], 4)
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["exit_code"], 1)

    def test_missing_or_invalid_timestamp_fails_even_for_internal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "timestamps"
            base = {"source_url": "https://example.org/t", "license": "CC-BY-4.0", "usage": "benchmark"}
            records = [
                {"record_id": "no-ts", **base},
                {"record_id": "bad-ts", **base, "retrieved_at": "yesterday"},
                {"record_id": "num-ts", **base, "retrieved_at": 20261228},
                {"record_id": "int-no-ts", "internal": True, "license": "internal-use-only"},
                {"record_id": "date-ok", **base, "retrieved_at": "2026-12-28"},
                {"record_id": "dt-ok", **base, "generated_at": "2026-12-28T10:00:00+08:00"},
                {"record_id": "z-ok", **base, "recorded_at": "2026-12-28T02:00:00Z"},
                {"record_id": "created-alias-ok", **base, "created_at": "2026-12-28T02:00:00+00:00"},
            ]
            _write_jsonl(root / "records.jsonl", [json.dumps(r) for r in records])
            report = validator.validate_root(root)
            codes = Counter(p["code"] for p in report["failures"])
            self.assertEqual(codes["missing_timestamp"], 2)
            self.assertEqual(codes["invalid_timestamp"], 2)
            self.assertEqual(report["failure_count"], 4)
            missing_records = sorted(p["record"] for p in report["failures"] if p["code"] == "missing_timestamp")
            self.assertEqual(missing_records, [1, 4])
            invalid = [p for p in report["failures"] if p["code"] == "invalid_timestamp"]
            self.assertEqual(sorted(p["field"] for p in invalid), ["retrieved_at", "retrieved_at"])
            self.assertEqual(report["records"], 8)
            self.assertEqual(report["status"], "FAILED")

    def test_missing_license_usage_is_warning_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "license"
            _write_jsonl(
                root / "records.jsonl",
                [
                    json.dumps(
                        {
                            "record_id": "no-license",
                            "source_url": "https://example.org/a",
                            "retrieved_at": "2026-12-28",
                        }
                    ),
                    json.dumps(
                        {
                            "record_id": "with-usage",
                            "source_url": "https://example.org/b",
                            "retrieved_at": "2026-12-28",
                            "usage": "internal benchmark only",
                        }
                    ),
                    json.dumps(
                        {
                            "record_id": "with-terms",
                            "source_url": "https://example.org/c",
                            "retrieved_at": "2026-12-28",
                            "terms_of_use": "metadata only; no redistribution",
                        }
                    ),
                ],
            )
            report = validator.validate_root(root)
            self.assertEqual(report["status"], "VERIFIED")
            self.assertEqual(report["exit_code"], 0)
            self.assertEqual(report["failures"], [])
            self.assertEqual(len(report["warnings"]), 1)
            self.assertEqual(report["warnings"][0]["code"], "missing_license_usage")
            self.assertEqual(report["warnings"][0]["record"], 1)

    def test_loose_source_aliases_and_local_library_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "loose"
            _write_jsonl(
                root / "records.jsonl",
                [
                    # OpenAlex-style record without DOI: landing_page_url/openalex_id + source_api.
                    json.dumps(
                        {
                            "record_id": "openalex-no-doi",
                            "title": "A planar transformer paper without DOI",
                            "doi": None,
                            "landing_page_url": "https://openalex.org/W123",
                            "openalex_id": "https://openalex.org/W123",
                            "retrieved_at": "2026-12-28T03:41:50+00:00",
                            "source_api": "OpenAlex",
                        }
                    ),
                    # Zotero PDF snippet without DOI: local key/hash identifies the source.
                    json.dumps(
                        {
                            "record_id": "zotero-snip",
                            "title": "PowerPAD Layout Guidelines",
                            "doi": None,
                            "source_type": "ZOTERO_PDF_SNIPPET",
                            "zotero_key": "22DIPXAJ",
                            "attachment_key": "K5BRSXB9",
                            "pdf_filename": "TI_SLOA120_PowerPAD-Layout-Guidelines.pdf",
                            "pdf_sha256": "455041312fee0cee",
                            "retrieved_at": "2026-12-28T03:46:14Z",
                            "interpretation_status": "UNVERIFIED_SNIPPET_NOT_CURATED",
                        }
                    ),
                    # Local-library source_type but no URL/DOI/key/hash -> missing_source.
                    json.dumps(
                        {
                            "record_id": "local-no-locator",
                            "source_type": "ZOTERO_PDF_SNIPPET",
                            "retrieved_at": "2026-12-28T03:46:14Z",
                        }
                    ),
                    # Local key alone identifies the source; missing usage/license -> WARN only.
                    json.dumps(
                        {
                            "record_id": "zotero-key-only",
                            "zotero_key": "ABCD1234",
                            "retrieved_at": "2026-12-28",
                        }
                    ),
                ],
            )
            report = validator.validate_root(root)
            self.assertEqual([p["code"] for p in report["failures"]], ["missing_source"])
            self.assertEqual(report["failures"][0]["record"], 3)
            self.assertEqual([w["code"] for w in report["warnings"]], ["missing_license_usage"])
            self.assertEqual(report["warnings"][0]["record"], 4)
            self.assertEqual(report["status"], "FAILED")

    def test_summary_and_manifest_like_json_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # OpenAlex-style summary object: api_endpoint + generated_at + source_api.
            summary_root = tmp_path / "summary"
            _write(
                summary_root / "openalex_summary.json",
                json.dumps(
                    {
                        "dataset_id": "openalex_test",
                        "source_api": "OpenAlex",
                        "api_endpoint": "https://api.openalex.org/works",
                        "generated_at": "2026-12-28T03:42:14+00:00",
                        "counts": {"total": 3},
                    }
                ),
            )
            summary_report = validator.validate_root(summary_root)
            self.assertEqual(summary_report["failures"], [])
            self.assertEqual(summary_report["warnings"], [])
            self.assertEqual(summary_report["status"], "VERIFIED")
            self.assertEqual(summary_report["records"], 1)

            # Zotero-style manifest: nested "source" provenance + db hash, but the
            # absolute Zotero path is still a path-leak FAIL by default.
            manifest_root = tmp_path / "manifest"
            _write(
                manifest_root / "zotero_manifest.json",
                json.dumps(
                    {
                        "artifact": "zotero_numeric_manifest_test",
                        "generated_at": "2026-12-28T03:46:14Z",
                        "retrieved_at": "2026-12-28T03:46:14Z",
                        "source": {
                            "zotero_db": "D:\\文献\\ZoteroData\\zotero.sqlite",
                            "zotero_db_sha256": "c" * 64,
                        },
                        "compliance": {"zotero_read_only": True, "full_text_copied": False},
                    }
                ),
            )
            manifest_report = validator.validate_root(manifest_root)
            self.assertEqual([p["code"] for p in manifest_report["failures"]], ["absolute_path"])
            self.assertEqual(manifest_report["failures"][0]["details"]["rule"], "windows_absolute_path")
            self.assertEqual(manifest_report["warnings"], [])
            self.assertEqual(manifest_report["status"], "FAILED")
            text = json.dumps(manifest_report, ensure_ascii=False)
            self.assertNotIn("ZoteroData", text)
            self.assertNotIn("文献", text)

            # The path rule is configurable: warn keeps it visible without failing.
            warned = validator.validate_root(manifest_root, abs_path_severity="warn")
            self.assertEqual(warned["failures"], [])
            self.assertEqual([w["code"] for w in warned["warnings"]], ["absolute_path"])
            self.assertEqual(warned["status"], "VERIFIED")

    def test_cases_wrapper_and_upstream_posix_comment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cases_wrapper"
            _write(
                root / "reference_cases.json",
                json.dumps(
                    {
                        "dataset_id": "external-reference-v013",
                        "generated_at": "2026-12-28T03:48:59Z",
                        "license": {"spdx": "MIT", "copyright": "Copyright (c) upstream"},
                        "source": {
                            "repository": "Example/Upstream",
                            "repository_url": "https://github.com/Example/Upstream",
                            "commit": "0" * 40,
                        },
                        "usage_limits": ["reference values only"],
                        "cases": [
                            {
                                "case_id": "case-1",
                                "provenance": {
                                    "source_url": "https://raw.githubusercontent.com/Example/Upstream/x/tests/Test.cpp",
                                    "license": "MIT",
                                    "source_comments": "// triage logs live in /home/alf/runs/wl2/fem",
                                },
                                "points": [{"frequency_hz": 10000.0, "r_ac_over_r_dc": 1.5}],
                            },
                            {
                                "case_id": "case-2",
                                "provenance": {
                                    "source_url": "https://raw.githubusercontent.com/Example/Upstream/x/tests/Test.cpp",
                                    "license": "MIT",
                                    "source_comments": "// no local path here",
                                },
                                "points": [{"frequency_hz": 20000.0, "r_ac_over_r_dc": 1.8}],
                            },
                        ],
                    }
                ),
            )
            report = validator.validate_root(root)
            self.assertEqual(report["failures"], [])
            self.assertEqual(report["records"], 2)
            self.assertEqual(report["status"], "VERIFIED")
            self.assertEqual(
                [(w["code"], w["details"]["rule"], w["record"]) for w in report["warnings"]],
                [("absolute_path", "posix_user_path", 1)],
            )
            text = json.dumps(report, ensure_ascii=False)
            self.assertNotIn("alf", text)

            strict = validator.validate_root(root, posix_path_severity="fail")
            self.assertEqual([p["code"] for p in strict["failures"]], ["absolute_path"])
            self.assertEqual(strict["failures"][0]["details"]["rule"], "posix_user_path")
            self.assertEqual(strict["status"], "FAILED")

    def test_conflicting_internal_flag_is_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "conflict"
            _write_jsonl(
                root / "records.jsonl",
                [
                    json.dumps(
                        {
                            "record_id": "c1",
                            "internal": True,
                            "source_type": "web_scrape",
                            "generated_at": "2026-12-28",
                        }
                    )
                ],
            )
            report = validator.validate_root(root)
            self.assertEqual(report["status"], "VERIFIED")
            self.assertEqual([w["code"] for w in report["warnings"]], ["conflicting_source_classification"])


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------
class TestDuplicates(unittest.TestCase):
    def test_duplicate_doi_and_duplicate_records_are_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "dups"
            dup_row = _internal(record_id="dup-row")
            ext_a = _external(record_id="doi-a", doi="10.1234/DUP.2026.7", source_url="https://example.org/a")
            ext_b = _external(
                record_id="doi-b",
                doi=None,
                source_url="https://doi.org/10.1234/dup.2026.7",
                value_si=9.9,
            )
            _write_jsonl(
                root / "a.jsonl",
                [json.dumps(ext_a), json.dumps(ext_b), json.dumps(dup_row), json.dumps(dup_row)],
            )
            _write(
                root / "b.json",
                json.dumps(
                    [
                        dup_row,
                        _external(record_id="bad-doi", doi="not-a-doi", source_url="https://example.org/bad"),
                    ]
                ),
            )
            report = validator.validate_root(root)
            self.assertEqual(report["failures"], [])
            self.assertEqual(report["status"], "VERIFIED")
            self.assertEqual(report["exit_code"], 0)
            warn_codes = Counter(w["code"] for w in report["warnings"])
            self.assertEqual(warn_codes["duplicate_record"], 1)
            self.assertEqual(warn_codes["duplicate_doi"], 1)
            self.assertEqual(warn_codes["malformed_doi"], 1)

            self.assertEqual(len(report["duplicates"]["records"]), 1)
            rec_dup = report["duplicates"]["records"][0]
            self.assertEqual(rec_dup["count"], 3)
            self.assertEqual(len(rec_dup["locations"]), 3)
            self.assertTrue(any(loc.endswith("a.jsonl:3") for loc in rec_dup["locations"]))
            self.assertTrue(any(loc.endswith("a.jsonl:4") for loc in rec_dup["locations"]))
            self.assertTrue(any("b.json#[" in loc for loc in rec_dup["locations"]))

            self.assertEqual(len(report["duplicates"]["dois"]), 1)
            doi_dup = report["duplicates"]["dois"][0]
            self.assertEqual(doi_dup["doi"], "10.1234/dup.2026.7")
            self.assertEqual(doi_dup["count"], 2)
            self.assertEqual(len(doi_dup["locations"]), 2)

            dup_warn = next(w for w in report["warnings"] if w["code"] == "duplicate_doi")
            self.assertEqual(dup_warn["details"]["doi"], "10.1234/dup.2026.7")
            self.assertEqual(dup_warn["file"].split("/")[-1], "a.jsonl")
            self.assertEqual(dup_warn["line"], 1)


# ---------------------------------------------------------------------------
# Absolute local path policy
# ---------------------------------------------------------------------------
class TestAbsolutePathPolicy(unittest.TestCase):
    def _build_path_fixture(self, root: Path) -> Path:
        records = [
            _external(record_id="p1", note="see C:\\Users\\alice\\Documents\\paper.pdf"),
            _external(record_id="p2", doi="10.1234/planar.2026.002", note="D:\\Temp\\run\\out.json"),
            _external(record_id="p3", doi="10.1234/planar.2026.003", note="/home/bob/data/table.csv"),
            _external(record_id="p4", doi="10.1234/planar.2026.004", note="\\\\fileserver\\share\\paper.pdf"),
            _external(record_id="p5", doi="10.1234/planar.2026.005", note="file:///home/carol/secret.txt"),
            _external(
                record_id="p6",
                doi="10.1234/planar.2026.006",
                note="https://example.org/home/dave/paper.pdf",
            ),
        ]
        _write_jsonl(root / "paths.jsonl", [json.dumps(r) for r in records])
        return root

    def test_absolute_paths_fail_by_default_and_are_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_path_fixture(Path(tmp) / "paths")
            report = validator.validate_root(root)
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["exit_code"], 1)
            # Windows drive/user paths, UNC shares and file:// URIs FAIL by default.
            fails = [p for p in report["failures"] if p["code"] == "absolute_path"]
            self.assertEqual(len(fails), 4, msg=report["failures"])
            self.assertEqual(
                {p["details"]["rule"] for p in fails},
                {
                    "windows_user_path",
                    "windows_absolute_path",
                    "unc_path",
                    "file_uri_path",
                },
            )
            self.assertTrue(all(p["field"] == "note" for p in fails))
            self.assertEqual(sorted(p["record"] for p in fails), [1, 2, 4, 5])
            # POSIX /home/<user> is a WARN by default (e.g. quoted upstream comments).
            warn_hits = [w for w in report["warnings"] if w["code"] == "absolute_path"]
            self.assertEqual(len(warn_hits), 1)
            self.assertEqual(warn_hits[0]["details"]["rule"], "posix_user_path")
            self.assertEqual(warn_hits[0]["record"], 3)
            text = json.dumps(report, ensure_ascii=False)
            for secret in ("alice", "bob", "carol", "fileserver", "D:\\\\Temp", "secret.txt"):
                self.assertNotIn(secret, text)
            # the clean https URL in p6 is not flagged
            flagged = [p["record"] for p in fails] + [w["record"] for w in warn_hits]
            self.assertNotIn(6, flagged)

            # POSIX paths can be made a hard failure explicitly.
            strict = validator.validate_root(root, posix_path_severity="fail")
            strict_fails = [p for p in strict["failures"] if p["code"] == "absolute_path"]
            self.assertEqual(len(strict_fails), 5, msg=strict["failures"])
            self.assertIn("posix_user_path", {p["details"]["rule"] for p in strict_fails})
            self.assertEqual(strict["status"], "FAILED")

    def test_abs_path_severity_is_configurable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = self._build_path_fixture(tmp_path / "paths")

            warn_report = validator.validate_root(root, abs_path_severity="warn")
            self.assertEqual(warn_report["failures"], [])
            self.assertEqual(warn_report["status"], "VERIFIED")
            self.assertEqual(warn_report["exit_code"], 0)
            self.assertEqual(
                [w["code"] for w in warn_report["warnings"]].count("absolute_path"), 5
            )

            # Turning off the Windows/UNC/file-URI rule leaves the POSIX WARN active.
            off_report = validator.validate_root(root, abs_path_severity="off")
            self.assertEqual(off_report["failures"], [])
            self.assertEqual(
                [(w["code"], w["details"]["rule"]) for w in off_report["warnings"]],
                [("absolute_path", "posix_user_path")],
            )
            self.assertEqual(off_report["status"], "VERIFIED")

            # Turning off both rules suppresses path problems entirely.
            all_off = validator.validate_root(
                root, abs_path_severity="off", posix_path_severity="off"
            )
            self.assertEqual(all_off["failures"], [])
            self.assertEqual(all_off["warnings"], [])
            self.assertEqual(all_off["status"], "VERIFIED")

            out = tmp_path / "warn_report.json"
            proc = _run_cli(root, out, "--abs-path-severity", "warn")
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["status"], "VERIFIED")
            self.assertEqual(written["failures"], [])
            self.assertEqual(
                [w["code"] for w in written["warnings"]].count("absolute_path"), 5
            )

            proc_default = _run_cli(root, tmp_path / "fail_report.json")
            self.assertEqual(proc_default.returncode, 1)

            out_strict = tmp_path / "strict_report.json"
            proc_strict = _run_cli(root, out_strict, "--posix-path-severity", "fail")
            self.assertEqual(proc_strict.returncode, 1)
            written_strict = json.loads(out_strict.read_text(encoding="utf-8"))
            self.assertEqual(len(written_strict["failures"]), 5)

    def test_path_allow_regex_exempts_matching_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "allow"
            _write_jsonl(
                root / "x.jsonl",
                [
                    json.dumps(_external(record_id="allow-1", note="D:\\Temp\\fixture\\out.json")),
                    json.dumps(
                        _external(
                            record_id="still-bad",
                            doi="10.1234/planar.2026.009",
                            note="C:\\Users\\alice\\paper.pdf",
                        )
                    ),
                ],
            )
            allowed = validator.validate_root(root, path_allow_regex=[r"D:\\Temp\\fixture"])
            fails = [p for p in allowed["failures"] if p["code"] == "absolute_path"]
            self.assertEqual(len(fails), 1, msg=allowed["failures"])
            self.assertEqual(fails[0]["record"], 2)
            self.assertEqual(fails[0]["details"]["rule"], "windows_user_path")

            default = validator.validate_root(root)
            self.assertEqual(len([p for p in default["failures"] if p["code"] == "absolute_path"]), 2)

            out = Path(tmp) / "allow_out.json"
            proc = _run_cli(root, out, "--path-allow-regex", r"D:\\Temp\\fixture")
            self.assertEqual(proc.returncode, 1)  # the /Users/alice record still fails
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len([p for p in written["failures"] if p["code"] == "absolute_path"]), 1)


# ---------------------------------------------------------------------------
# File types and limits
# ---------------------------------------------------------------------------
class TestFileTypesAndLimits(unittest.TestCase):
    def test_pdf_fails_and_unsupported_file_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "types"
            _write_jsonl(root / "ok.jsonl", [json.dumps(_internal(record_id="ok"))])
            _write(root / "paper.pdf", "%PDF-1.4 synthetic bytes")
            _write(root / "notes.csv", "a,b\n1,2\n")
            report = validator.validate_root(root)
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["exit_code"], 1)
            self.assertEqual(Counter(p["code"] for p in report["failures"]), Counter({"prohibited_file_type": 1}))
            self.assertEqual(Counter(w["code"] for w in report["warnings"]), Counter({"unsupported_file_type": 1}))
            self.assertEqual(sorted(report["skipped"]["other_files"]), ["notes.csv", "paper.pdf"])
            self.assertEqual([f["path"].split("/")[-1] for f in report["files"]], ["ok.jsonl"])

            csv_only = tmp_path / "csv_only"
            _write_jsonl(csv_only / "ok.jsonl", [json.dumps(_internal(record_id="ok"))])
            _write(csv_only / "notes.csv", "a,b\n1,2\n")
            report_csv = validator.validate_root(csv_only)
            self.assertEqual(report_csv["status"], "VERIFIED")
            self.assertEqual(report_csv["failure_count"], 0)
            self.assertEqual([w["code"] for w in report_csv["warnings"]], ["unsupported_file_type"])

    def test_oversized_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "big"
            _write_jsonl(
                root / "big.jsonl",
                [json.dumps(_internal(record_id="big-1", padding="x" * 2000))],
            )
            report = validator.validate_root(root, max_file_mb=1.0 / 1024.0)  # 1024 bytes
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual([p["code"] for p in report["failures"]], ["file_too_large"])
            self.assertEqual(report["files"][0]["records"], 0)
            self.assertIsNone(report["files"][0]["sha256"])
            self.assertEqual(report["files"][0]["status"], "FAILED")
            self.assertEqual(report["records"], 0)

            fine = validator.validate_root(root, max_file_mb=1.0)
            self.assertEqual(fine["status"], "VERIFIED")
            self.assertEqual(fine["records"], 1)


# ---------------------------------------------------------------------------
# UNVERIFIED / no datasets
# ---------------------------------------------------------------------------
class TestUnverified(unittest.TestCase):
    def test_no_datasets_gives_unverified_and_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # missing root (CLI)
            out = tmp_path / "out" / "missing.json"
            proc = _run_cli(tmp_path / "does_not_exist", out)
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["status"], "UNVERIFIED")
            self.assertEqual(written["exit_code"], 2)
            self.assertEqual(written["files"], [])
            self.assertEqual(written["records"], 0)
            self.assertEqual(written["failures"], [])
            self.assertIn("no_dataset_files", [w["code"] for w in written["warnings"]])
            self.assertFalse(written["root_exists"])

            # docs and empty subdirectory only
            docs_only = tmp_path / "docs_only"
            docs_only.mkdir()
            _write(docs_only / "README.md", "# readme\n")
            _write(docs_only / "SCHEMA.md", "# schema\n")
            (docs_only / "sub_empty").mkdir()
            rep_docs = validator.validate_root(docs_only)
            self.assertEqual(rep_docs["status"], "UNVERIFIED")
            self.assertEqual(rep_docs["exit_code"], 2)
            self.assertEqual(rep_docs["failures"], [])
            self.assertEqual(rep_docs["files"], [])
            self.assertIn("no_dataset_files", [w["code"] for w in rep_docs["warnings"]])
            self.assertEqual(sorted(rep_docs["skipped"]["documentation_files"]), ["README.md", "SCHEMA.md"])
            self.assertEqual(rep_docs["skipped"]["empty_directories"], ["sub_empty"])

            # empty JSONL file -> empty_dataset_file warning, still UNVERIFIED
            empty_jsonl = tmp_path / "empty_jsonl"
            _write(empty_jsonl / "empty.jsonl", "\n\n")
            rep_empty = validator.validate_root(empty_jsonl)
            self.assertEqual(rep_empty["status"], "UNVERIFIED")
            self.assertEqual(rep_empty["exit_code"], 2)
            self.assertEqual(rep_empty["failures"], [])
            self.assertEqual(rep_empty["files"][0]["records"], 0)
            self.assertEqual(rep_empty["files"][0]["status"], "UNVERIFIED")
            self.assertEqual(
                Counter(w["code"] for w in rep_empty["warnings"]),
                Counter({"empty_dataset_file": 1, "no_records_validated": 1}),
            )


# ---------------------------------------------------------------------------
# CLI / report contract
# ---------------------------------------------------------------------------
class TestCliAndReport(unittest.TestCase):
    def test_cli_output_path_exit_codes_and_default_artifact_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            clean = _build_clean_fixture(tmp_path / "clean")
            out = tmp_path / "nested" / "out" / "datasets.json"
            before = _default_artifact_state()
            proc = _run_cli(clean, out)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn("Dataset validation: VERIFIED", proc.stdout)
            self.assertTrue(out.exists())
            self.assertEqual(_default_artifact_state(), before)
            self.assertFalse((clean / "artifacts").exists())

            written = json.loads(out.read_text(encoding="utf-8"))
            for key in (
                "files",
                "records",
                "failures",
                "warnings",
                "status",
                "exit_code",
                "duplicates",
                "skipped",
                "policy",
            ):
                self.assertIn(key, written)
            self.assertEqual(written["status"], "VERIFIED")
            self.assertEqual(written["exit_code"], 0)
            self.assertEqual(written["records"], 6)
            self.assertNotIn(str(tmp_path), out.read_text(encoding="utf-8"))
            self.assertEqual(written["policy"]["abs_path_severity"], "fail")
            self.assertEqual(written["policy"]["posix_path_severity"], "warn")
            self.assertEqual(written["policy"]["max_file_mb"], 5.0)

            # FAIL -> exit 1
            bad = tmp_path / "bad"
            _write_jsonl(
                bad / "bad.jsonl",
                [json.dumps({"record_id": "x", "retrieved_at": "2026-12-28", "license": "CC-BY-4.0"})],
            )
            out_bad = tmp_path / "out_bad.json"
            proc_bad = _run_cli(bad, out_bad)
            self.assertEqual(proc_bad.returncode, 1, msg=proc_bad.stdout + proc_bad.stderr)
            written_bad = json.loads(out_bad.read_text(encoding="utf-8"))
            self.assertEqual(written_bad["status"], "FAILED")
            self.assertEqual(written_bad["failures"][0]["code"], "missing_source")

            # UNVERIFIED -> exit 2
            empty = tmp_path / "empty_root"
            empty.mkdir()
            out_empty = tmp_path / "out_empty.json"
            proc_empty = _run_cli(empty, out_empty)
            self.assertEqual(proc_empty.returncode, 2, msg=proc_empty.stdout + proc_empty.stderr)
            written_empty = json.loads(out_empty.read_text(encoding="utf-8"))
            self.assertEqual(written_empty["status"], "UNVERIFIED")
            self.assertEqual(written_empty["exit_code"], 2)

    def test_pure_function_report_contains_no_absolute_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_clean_fixture(Path(tmp) / "fixture")
            report = validator.validate_root(root)
            text = json.dumps(report, ensure_ascii=False, allow_nan=False)
            self.assertNotIn(str(root), text)
            self.assertNotIn(str(root).replace("\\", "\\\\"), text)
            self.assertEqual(report["tool"], "validate_datasets")
            self.assertEqual(report["report_tag"], "datasets_validation_v013")
            self.assertEqual(validator.exit_code_for(report), 0)


class TestShippedContractFiles(unittest.TestCase):
    def test_default_paths_and_cli_contract(self):
        self.assertEqual(validator.DEFAULT_ROOT, ROOT / "datasets")
        self.assertEqual(
            validator.DEFAULT_OUTPUT,
            ROOT / "artifacts" / "validation" / "datasets_validation_v013.json",
        )
        parser = validator.build_parser()
        args = parser.parse_args([])
        self.assertEqual(args.root, validator.DEFAULT_ROOT)
        self.assertEqual(args.output, validator.DEFAULT_OUTPUT)
        self.assertEqual(args.abs_path_severity, "fail")
        self.assertEqual(args.posix_path_severity, "warn")
        self.assertEqual(args.max_file_mb, 5.0)
        self.assertEqual(args.path_allow_regex, [])
        self.assertEqual(validator.EXIT_CODES, {"VERIFIED": 0, "FAILED": 1, "UNVERIFIED": 2})

    def test_script_and_schema_doc_present(self):
        self.assertTrue(SCRIPT.exists())
        schema = ROOT / "datasets" / "SCHEMA.md"
        self.assertTrue(schema.exists(), "datasets/SCHEMA.md is a required deliverable")
        text = schema.read_text(encoding="utf-8")
        for token in (
            "UNVERIFIED",
            "retrieved_at",
            "generated_at",
            "recorded_at",
            "source_url",
            "source_doi",
            "validate_datasets.py",
            "datasets_validation_v013.json",
            "docs/research/",
        ):
            self.assertIn(token, text, msg=f"SCHEMA.md should mention {token}")


if __name__ == "__main__":
    unittest.main()
