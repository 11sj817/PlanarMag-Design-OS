"""Tests for the explicit, traceable Steinmetz material lookup/calculation layer.

Two kinds of data are used:

* the real v013 dataset ``datasets/core_loss/steinmetz_parameters_v013.jsonl``
  is only ever read (its SHA-256 is checked before/after use); and
* small synthetic JSONL files written to a temporary directory clearly marked
  "Synthetic software-test fixture" exercise schema validation, missing
  fields/ranges and computable-k fallbacks.  Synthetic numbers are software
  test values, not material data.

No test writes to the repository or to ``artifacts/``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import tempfile
import unittest
from pathlib import Path
from typing import Any

from planarmag.analytical import (
    load_steinmetz_records as exported_load_steinmetz_records,
)
from planarmag.analytical.core_loss import (
    steinmetz_k_to_igse_ki,
    volumetric_loss_steinmetz,
)
from planarmag.analytical.core_materials import (
    ALLOWED_VERIFICATION_STATUSES,
    DATASET_RELATIVE_PATH,
    DEFAULT_DATASET_PATH,
    find_steinmetz_records,
    load_steinmetz_records,
    steinmetz_loss_density,
)

ROOT = Path(__file__).resolve().parents[1]
REAL_DATASET = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"
REAL_DATASET_SHA256 = "42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553"
REAL_DATASET_SIZE = 125341
EXPECTED_MATERIALS = {
    "3C90", "3C94", "3C95", "3C96", "3C98", "3F3", "3F4", "3F36", "N87", "PC95",
}
REQUIRED_RESULT_KEYS = {
    "pv_w_m3",
    "record_id",
    "material",
    "source_url",
    "conditions",
    "units",
    "warnings",
    "extrapolation",
}


def _rel_err(observed: float, expected: float) -> float:
    return abs(observed - expected) / max(abs(observed), abs(expected))


def _poly_k(record: dict[str, Any], temperature_c: float) -> float:
    """Synthetic/real vendor temperature_factor polynomial k_SI(T)."""
    tf = record["temperature_factor"]
    return float(record["k_value_as_reported"]) * (
        float(tf["ct2"]) * temperature_c * temperature_c
        - float(tf["ct1"]) * temperature_c
        + float(tf["ct0"])
    )


def _read_raw_rows(path: Path = REAL_DATASET) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _write_lines(directory: Path, lines: list[str], name: str) -> Path:
    path = directory / name
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return path


def _write_records(directory: Path, records: list[dict[str, Any]], name: str) -> Path:
    return _write_lines(directory, [json.dumps(record) for record in records], name)


# ---------------------------------------------------------------------------
# Synthetic fixtures (software test values only -- NOT material data)
# ---------------------------------------------------------------------------


def _base_record(record_id: str, material: str = "SYN-A", **overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "record_id": record_id,
        "material": material,
        "manufacturer": "Synthetic Test Vendor",
        "k_value_as_reported": 4.0,
        "f_unit_as_reported": "Hz",
        "b_unit_as_reported": "T",
        "p_unit_as_reported": "W/m^3",
        "alpha": 1.5,
        "beta": 2.5,
        "k_value_SI_per_m3_Hz_T": 4.0,
        "f_min_hz": 100000.0,
        "f_max_hz": 200000.0,
        "b_max_t": 0.2,
        "temp_c": 100.0,
        "waveform": "sinusoidal",
        "source_url": "https://example.invalid/synthetic/core-loss-fixture",
        "source_title": "Synthetic software-test fixture (not material data)",
        "source_page_or_table": "synthetic table row 0",
        "retrieved_at": "2026-12-28",
        "verification_status": "SECONDARY_VERIFIED",
        "notes": "Synthetic software-test fixture only; not a real manufacturer parameter.",
    }
    record.update(overrides)
    return record


def _poly_record(record_id: str = "syn_poly", material: str = "SYN-E", **overrides: Any) -> dict[str, Any]:
    cm, ct2, ct1, ct0 = 3.0, 0.0001, 0.02, 2.0
    temp_c = 100.0
    factor = ct2 * temp_c * temp_c - ct1 * temp_c + ct0  # 1.0 (synthetic)
    record = _base_record(
        record_id,
        material,
        manufacturer="Synthetic Workbook Vendor",
        k_value_as_reported=cm,
        f_unit_as_reported="Hz",
        b_unit_as_reported="T",
        p_unit_as_reported="mW/cm^3",
        alpha=1.6,
        beta=2.7,
        k_value_SI_per_m3_Hz_T=cm * factor,
        f_min_hz=50000.0,
        f_max_hz=150000.0,
        b_max_t=0.1,
        temp_c=temp_c,
        temperature_factor={
            "model": "ct2*T_c^2 - ct1*T_c + ct0",
            "ct0": ct0,
            "ct1": ct1,
            "ct2": ct2,
            "value_at_temp_c": factor,
        },
        source_type="manufacturer_file",
        notes="Synthetic polynomial fixture only; not material data.",
    )
    record.update(overrides)
    return record


def _derived_record(record_id: str = "syn_derived", material: str = "SYN-C", **overrides: Any) -> dict[str, Any]:
    alpha, beta = 1.8, 2.6
    ref_f_hz, ref_b_t, ref_pv_kw_m3 = 100000.0, 0.1, 50.0
    f_khz = ref_f_hz / 1000.0
    b_mt = ref_b_t / 1.0e-3
    k_src = ref_pv_kw_m3 / ((f_khz**alpha) * (b_mt**beta))
    k_si = k_src * (1000.0 ** (1.0 + beta - alpha))
    record = _base_record(
        record_id,
        material,
        manufacturer="Synthetic Tool Vendor",
        k_value_as_reported=None,
        f_unit_as_reported="kHz",
        b_unit_as_reported="mT",
        p_unit_as_reported="kW/m^3",
        alpha=alpha,
        beta=beta,
        k_value_SI_per_m3_Hz_T=k_si,
        f_min_hz=None,
        f_max_hz=None,
        b_max_t=None,
        temp_c=90.0,
        reference_f_hz=ref_f_hz,
        reference_b_t=ref_b_t,
        reference_pv_kw_per_m3=ref_pv_kw_m3,
        k_value_derived_source_units=k_src,
        source_type="manufacturer_tool",
        notes="Synthetic tool-derived fixture only; not material data.",
    )
    record.update(overrides)
    return record


def _synthetic_records() -> list[dict[str, Any]]:
    missing_k = _base_record(
        "syn_missing_k",
        "SYN-B",
        k_value_as_reported=None,
        notes="Synthetic fixture with missing k_SI and no computable k fields.",
    )
    missing_k.pop("k_value_SI_per_m3_Hz_T")

    missing_k_but_reported = _base_record(
        "syn_missing_k_reported",
        "SYN-D",
        k_value_as_reported=2.0,
        f_unit_as_reported="kHz",
        b_unit_as_reported="mT",
        p_unit_as_reported="kW/m^3",
        alpha=1.5,
        beta=2.5,
        b_max_t=0.3,
        temp_c=25.0,
        notes="Synthetic fixture missing k_SI but with reported k and units.",
    )
    missing_k_but_reported.pop("k_value_SI_per_m3_Hz_T")

    derived_missing_k = _derived_record("syn_derived_missing_k", "SYN-G")
    derived_missing_k.pop("k_value_SI_per_m3_Hz_T")

    undeclared = _base_record(
        "syn_undeclared",
        "SYN-F",
        f_min_hz=None,
        f_max_hz=None,
        b_max_t=None,
        temp_c=100.0,
        notes="Synthetic fixture with no declared ranges or reference points.",
    )
    return [
        _base_record("syn_reported_si", "SYN-A"),
        missing_k,
        _derived_record("syn_derived", "SYN-C"),
        missing_k_but_reported,
        _poly_record("syn_poly", "SYN-E"),
        undeclared,
        derived_missing_k,
    ]


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


class TestLoadSteinmetzRecords(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = load_steinmetz_records()
        cls.by_id = {row["record_id"]: row for row in cls.rows}

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="planarmag_core_materials_")
        self.addCleanup(self._tmp.cleanup)
        self.tmpdir = Path(self._tmp.name)

    def test_default_path_is_project_root_relative(self) -> None:
        self.assertEqual(
            DATASET_RELATIVE_PATH,
            Path("datasets") / "core_loss" / "steinmetz_parameters_v013.jsonl",
        )
        self.assertEqual(DEFAULT_DATASET_PATH, REAL_DATASET)
        self.assertTrue(DEFAULT_DATASET_PATH.is_file())
        self.assertEqual(len(self.rows), 41)
        self.assertEqual({row["material"] for row in self.rows}, EXPECTED_MATERIALS)
        self.assertEqual(len({row["record_id"] for row in self.rows}), 41)
        # Explicit path (str and Path) gives the same records.
        self.assertEqual(load_steinmetz_records(str(REAL_DATASET)), self.rows)
        self.assertEqual(load_steinmetz_records(REAL_DATASET), self.rows)

    def test_real_dataset_provenance_preserved_and_read_only(self) -> None:
        before = REAL_DATASET.read_bytes()
        self.assertEqual(len(before), REAL_DATASET_SIZE)
        self.assertEqual(hashlib.sha256(before).hexdigest(), REAL_DATASET_SHA256)
        raw_rows = _read_raw_rows()
        raw_by_id = {row["record_id"]: row for row in raw_rows}

        loaded = load_steinmetz_records()
        find_steinmetz_records(material="3C95", frequency_hz=100e3)
        steinmetz_loss_density("3C95", 100e3, 0.1, 100, allow_extrapolation=True)
        steinmetz_loss_density("PC95", 100e3, 0.1, 100)

        after = REAL_DATASET.read_bytes()
        self.assertEqual(after, before)
        self.assertEqual(len(loaded), 41)
        provenance_fields = (
            "source_url",
            "source_title",
            "source_page_or_table",
            "retrieved_at",
            "verification_status",
            "notes",
        )
        for row in loaded:
            with self.subTest(record=row["record_id"]):
                self.assertEqual(row, raw_by_id[row["record_id"]])
                for field in provenance_fields:
                    self.assertIn(field, row)
                    self.assertTrue(str(row[field]).strip())
                self.assertTrue(row["source_url"].startswith("https://"))
                self.assertIn(row["verification_status"], ALLOWED_VERIFICATION_STATUSES)

    def test_returns_fresh_objects_without_shared_mutable_cache(self) -> None:
        baseline = load_steinmetz_records()
        snapshot = copy.deepcopy(baseline)
        first = load_steinmetz_records()
        second = load_steinmetz_records()
        self.assertIsNot(first, second)
        self.assertIsNot(first[0], second[0])
        self.assertIsNot(first[0], baseline[0])

        first[0]["material"] = "MUTATED"
        first[0]["notes"] = "MUTATED"
        if "temperature_factor" in first[0]:
            first[0]["temperature_factor"]["ct0"] = -12345.0
        first.append({"record_id": "fake"})

        self.assertEqual(second, baseline)
        self.assertEqual(baseline, snapshot)
        self.assertEqual(load_steinmetz_records(), snapshot)

    def test_verify_status_filter(self) -> None:
        counts = {
            "PRIMARY_MANUFACTURER_FILE_READ": 21,
            "PRIMARY_DATASHEET_READ": 6,
            "PRIMARY_MANUFACTURER_TOOL_READ": 14,
        }
        for status, expected in counts.items():
            with self.subTest(status=status):
                rows = load_steinmetz_records(verify_status=status)
                self.assertEqual(len(rows), expected)
                self.assertTrue(all(row["verification_status"] == status for row in rows))
        datasheet = load_steinmetz_records(verify_status="PRIMARY_DATASHEET_READ")
        self.assertEqual({row["material"] for row in datasheet}, {"PC95"})
        tool = load_steinmetz_records(verify_status="PRIMARY_MANUFACTURER_TOOL_READ")
        self.assertEqual({row["material"] for row in tool}, {"N87"})

        combined = load_steinmetz_records(
            verify_status=["PRIMARY_DATASHEET_READ", "PRIMARY_MANUFACTURER_TOOL_READ"]
        )
        self.assertEqual(len(combined), 20)
        self.assertEqual(
            {row["verification_status"] for row in combined},
            {"PRIMARY_DATASHEET_READ", "PRIMARY_MANUFACTURER_TOOL_READ"},
        )
        # SECONDARY_VERIFIED is allowed but unused by v013.
        self.assertEqual(load_steinmetz_records(verify_status="SECONDARY_VERIFIED"), [])
        for bad in ("NOT_A_STATUS", "", [], ["PRIMARY_DATASHEET_READ", "BOGUS"], 123):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    load_steinmetz_records(verify_status=bad)

    def test_path_parameter_synthetic_file_and_missing_file(self) -> None:
        records = _synthetic_records()
        path = _write_records(self.tmpdir, records, "synthetic.jsonl")
        loaded = load_steinmetz_records(path)
        self.assertEqual(len(loaded), len(records))
        self.assertEqual([row["record_id"] for row in loaded], [row["record_id"] for row in records])
        self.assertEqual(load_steinmetz_records(str(path)), loaded)
        # Blank lines are ignored.
        blank_path = _write_lines(
            self.tmpdir,
            ["", json.dumps(records[0]), "   ", json.dumps(records[1]), ""],
            "blank_lines.jsonl",
        )
        self.assertEqual(len(load_steinmetz_records(blank_path)), 2)
        # Empty file yields an empty list (no fabricated rows).
        empty_path = _write_lines(self.tmpdir, [], "empty.jsonl")
        self.assertEqual(load_steinmetz_records(empty_path), [])

        with self.assertRaises(FileNotFoundError):
            load_steinmetz_records(self.tmpdir / "does_not_exist.jsonl")
        with self.assertRaises(TypeError):
            load_steinmetz_records(12345)

    def test_strict_json_rejections(self) -> None:
        valid = _base_record("raw_valid")
        valid_line = json.dumps(valid)
        bad_files = {
            "truncated_json": "{not json",
            "not_an_object": "[1, 2, 3]",
            "nan_constant": valid_line.replace('"alpha": 1.5', '"alpha": NaN'),
            "infinity_constant": valid_line.replace('"alpha": 1.5', '"alpha": Infinity'),
            "overflow_float": valid_line.replace('"alpha": 1.5', '"alpha": 1e400'),
            "nested_overflow": valid_line.replace('"alpha": 1.5', '"extra": [1e400], "alpha": 1.5'),
        }
        for label, text in bad_files.items():
            with self.subTest(case=label):
                path = _write_lines(self.tmpdir, [text], f"{label}.jsonl")
                with self.assertRaises(ValueError):
                    load_steinmetz_records(path)

    def test_strict_schema_rejections(self) -> None:
        def mutated(**changes: Any) -> dict[str, Any]:
            record = _base_record("mut_case")
            for key, value in changes.items():
                if value is _DELETE:
                    record.pop(key, None)
                else:
                    record[key] = value
            return record

        _DELETE = object()
        derived = _derived_record("mut_derived")
        poly = _poly_record("mut_poly")

        cases: dict[str, list[dict[str, Any]]] = {
            "missing_record_id": [mutated(record_id=_DELETE)],
            "empty_record_id": [mutated(record_id="  ")],
            "missing_material": [mutated(material=_DELETE)],
            "missing_manufacturer": [mutated(manufacturer=_DELETE)],
            "missing_alpha": [mutated(alpha=_DELETE)],
            "missing_beta": [mutated(beta=_DELETE)],
            "missing_temp_c": [mutated(temp_c=_DELETE)],
            "missing_source_url": [mutated(source_url=_DELETE)],
            "missing_notes": [mutated(notes=_DELETE)],
            "missing_waveform": [mutated(waveform=_DELETE)],
            "missing_retrieved_at": [mutated(retrieved_at=_DELETE)],
            "missing_verification_status": [mutated(verification_status=_DELETE)],
            "missing_k_value_as_reported_key": [mutated(k_value_as_reported=_DELETE)],
            "missing_f_min_key": [mutated(f_min_hz=_DELETE)],
            "missing_f_max_key": [mutated(f_max_hz=_DELETE)],
            "missing_b_max_key": [mutated(b_max_t=_DELETE)],
            "alpha_string": [mutated(alpha="1.5")],
            "alpha_bool": [mutated(alpha=True)],
            "alpha_zero": [mutated(alpha=0.0)],
            "beta_negative": [mutated(beta=-1.0)],
            "k_si_zero": [mutated(k_value_SI_per_m3_Hz_T=0.0)],
            "k_si_string": [mutated(k_value_SI_per_m3_Hz_T="4.0")],
            "k_si_bool": [mutated(k_value_SI_per_m3_Hz_T=True)],
            "k_reported_string": [mutated(k_value_as_reported="4.0")],
            "k_reported_zero": [mutated(k_value_as_reported=0.0)],
            "f_order_wrong": [mutated(f_min_hz=200000.0, f_max_hz=100000.0)],
            "f_equal_bounds": [mutated(f_min_hz=100000.0, f_max_hz=100000.0)],
            "f_min_zero": [mutated(f_min_hz=0.0)],
            "b_max_zero": [mutated(b_max_t=0.0)],
            "b_max_above_1T": [mutated(b_max_t=1.5)],
            "temp_too_high": [mutated(temp_c=250.0)],
            "temp_too_low": [mutated(temp_c=-50.0)],
            "temp_bool": [mutated(temp_c=True)],
            "waveform_not_sinusoidal": [mutated(waveform="triangular")],
            "bad_frequency_unit": [mutated(f_unit_as_reported="MHz")],
            "bad_flux_unit": [mutated(b_unit_as_reported="G")],
            "bad_power_unit": [mutated(p_unit_as_reported="kW/m3")],
            "http_source_url": [mutated(source_url="http://example.invalid/x")],
            "bad_retrieved_format": [mutated(retrieved_at="28-12-2026")],
            "bad_retrieved_calendar": [mutated(retrieved_at="2026-13-40")],
            "unknown_verification_status": [mutated(verification_status="PRIMARY_READ")],
            "k_si_inconsistent_with_units": [mutated(k_value_SI_per_m3_Hz_T=4.1)],
            "duplicate_record_id": [
                _base_record("dup_id"),
                _base_record("dup_id", notes="duplicate id"),
            ],
            "poly_factor_inconsistent": [
                copy.deepcopy(poly),
            ],
            "derived_missing_ref_f": [
                {k: v for k, v in derived.items() if k != "reference_f_hz"},
            ],
            "derived_bad_k_source": [dict(derived, k_value_derived_source_units=1.0e-9)],
            "derived_bad_k_si": [dict(derived, k_value_SI_per_m3_Hz_T=derived["k_value_SI_per_m3_Hz_T"] * 1.01)],
            "derived_bad_units": [dict(derived, f_unit_as_reported="Hz")],
            "range_hz_inconsistent": [
                _base_record("range_hz", calculation_range_hz=[100000.0, 250000.0])
            ],
            "range_hz_bad_order": [
                _base_record("range_hz_order", calculation_range_hz=[200000.0, 100000.0])
            ],
            "range_b_inconsistent": [
                _base_record("range_b", calculation_range_b_t=[0.05, 0.15])
            ],
            "range_b_bad_shape": [
                _base_record("range_b_shape", calculation_range_b_t=[0.05])
            ],
            "optional_reference_string": [mutated(reference_f_hz="100000")],
        }
        cases["poly_factor_inconsistent"][0]["temperature_factor"]["value_at_temp_c"] = 1.25

        for label, records in cases.items():
            with self.subTest(case=label):
                path = _write_records(self.tmpdir, records, f"bad_{label}.jsonl")
                with self.assertRaises(ValueError):
                    load_steinmetz_records(path)

    def test_missing_k_si_loads_only_when_no_inconsistent_k_fields(self) -> None:
        # Missing k_SI is allowed at load time (calculation raises clearly, or
        # derives from the record's own computable fields).
        records = _synthetic_records()
        loaded = load_steinmetz_records(_write_records(self.tmpdir, records, "ok.jsonl"))
        by_id = {row["record_id"]: row for row in loaded}
        self.assertNotIn("k_value_SI_per_m3_Hz_T", by_id["syn_missing_k"])
        self.assertIsNone(by_id["syn_missing_k"]["k_value_as_reported"])
        self.assertNotIn("k_value_SI_per_m3_Hz_T", by_id["syn_missing_k_reported"])
        self.assertNotIn("k_value_SI_per_m3_Hz_T", by_id["syn_derived_missing_k"])
        # Missing any other required field still fails.
        bad = _base_record("missing_material_field")
        bad.pop("material")
        with self.assertRaises(ValueError):
            load_steinmetz_records(_write_records(self.tmpdir, [bad], "bad_missing.jsonl"))

    def test_optional_temperature_range_c_validation(self) -> None:
        valid = _poly_record("tr_valid", "SYN-H", temperature_range_c=[20.0, 120.0])
        loaded = load_steinmetz_records(
            _write_records(self.tmpdir, [valid], "ok_temperature_range.jsonl")
        )
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["temperature_range_c"], [20.0, 120.0])

        bad_cases: dict[str, dict[str, Any]] = {
            "not_a_list": _poly_record("tr_bad_1", temperature_range_c="20-120"),
            "wrong_length": _poly_record("tr_bad_2", temperature_range_c=[20.0]),
            "reversed": _poly_record("tr_bad_3", temperature_range_c=[120.0, 20.0]),
            "equal_bounds": _poly_record("tr_bad_4", temperature_range_c=[100.0, 100.0]),
            "temp_c_outside": _poly_record("tr_bad_5", temperature_range_c=[20.0, 90.0]),
            "below_absolute_zero": _poly_record("tr_bad_6", temperature_range_c=[-300.0, 100.0]),
            "non_numeric": _poly_record("tr_bad_7", temperature_range_c=[20.0, "120"]),
            "on_non_polynomial_row": _base_record(
                "tr_bad_8", "SYN-X", temperature_range_c=[20.0, 120.0]
            ),
        }
        for label, record in bad_cases.items():
            with self.subTest(case=label):
                path = _write_records(self.tmpdir, [record], f"bad_tr_{label}.jsonl")
                with self.assertRaises(ValueError):
                    load_steinmetz_records(path)


# ---------------------------------------------------------------------------
# Query -- real dataset
# ---------------------------------------------------------------------------


class TestFindSteinmetzRecordsReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = load_steinmetz_records()
        cls.raw_by_id = {row["record_id"]: row for row in _read_raw_rows()}

    def _ids(self, result: dict[str, Any]) -> list[str]:
        return [record["record_id"] for record in result["matches"]]

    def test_query_without_filters_returns_all_records_and_diagnostics(self) -> None:
        result = find_steinmetz_records()
        self.assertEqual(set(result), {"matches", "diagnostics"})
        self.assertEqual(len(result["matches"]), 41)
        diag = result["diagnostics"]
        self.assertEqual(diag["total_records_considered"], 41)
        self.assertEqual(diag["matched_count"], 41)
        self.assertEqual(diag["excluded_count"], 0)
        self.assertEqual(diag["exclusions"], [])
        self.assertEqual(diag["conditions_queried"], [])
        self.assertTrue(diag["notes"])
        json.dumps(result)  # diagnostics and matches are JSON-serializable

    def test_identity_filters(self) -> None:
        pc95 = find_steinmetz_records(material="PC95")
        self.assertEqual(len(pc95["matches"]), 6)
        self.assertEqual({record["material"] for record in pc95["matches"]}, {"PC95"})
        # Case-insensitive matching, trimmed.
        self.assertEqual(self._ids(find_steinmetz_records(material=" pc95 ")), self._ids(pc95))

        self.assertEqual(len(find_steinmetz_records(manufacturer="Ferroxcube")["matches"]), 21)
        self.assertEqual(len(find_steinmetz_records(manufacturer="TDK Corporation")["matches"]), 6)
        self.assertEqual(
            len(find_steinmetz_records(manufacturer="TDK Electronics (EPCOS)")["matches"]), 14
        )
        self.assertEqual(
            sorted(self._ids(find_steinmetz_records(material="n87", manufacturer="tdk electronics (epcos)"))),
            sorted(self._ids(find_steinmetz_records(material="N87"))),
        )
        none = find_steinmetz_records(material="N87", manufacturer="TDK Corporation")
        self.assertEqual(none["matches"], [])
        self.assertEqual(none["diagnostics"]["excluded_count"], 41)
        self.assertTrue(
            any("manufacturer" in reason for item in none["diagnostics"]["exclusions"] for reason in item["reasons"])
        )
        unknown = find_steinmetz_records(material="3C99")
        self.assertEqual(unknown["matches"], [])
        self.assertEqual(len(unknown["diagnostics"]["exclusions"]), 41)
        one = find_steinmetz_records(record_id="tdk_pc95_100c")
        self.assertEqual(self._ids(one), ["tdk_pc95_100c"])

    def test_pc95_in_domain_query_and_copy_semantics(self) -> None:
        result = find_steinmetz_records(
            material="PC95", temperature_c=100, frequency_hz=100e3, b_pk_t=0.1
        )
        self.assertEqual(self._ids(result), ["tdk_pc95_100c"])
        record = result["matches"][0]
        self.assertEqual(record, self.raw_by_id["tdk_pc95_100c"])
        details = result["diagnostics"]["match_details"][0]
        self.assertEqual(details["record_id"], "tdk_pc95_100c")
        self.assertEqual(details["range_basis"]["frequency_hz"]["status"], "in_declared_range")
        self.assertEqual(details["range_basis"]["b_pk_t"]["status"], "in_declared_range")
        self.assertEqual(details["range_basis"]["temperature_c"]["status"], "discrete_exact")
        self.assertTrue(any("PC95" in warning and "reference-fit" in warning for warning in details["warnings"]))
        self.assertIn("temperature_c", result["diagnostics"]["conditions_queried"])
        json.dumps(result)

        # Returned records are copies: mutating them must not affect later calls.
        record["material"] = "MUTATED"
        record["notes"] = "MUTATED"
        again = find_steinmetz_records(
            material="PC95", temperature_c=100, frequency_hz=100e3, b_pk_t=0.1
        )
        self.assertEqual(again["matches"][0], self.raw_by_id["tdk_pc95_100c"])
        self.assertEqual(self.rows[0], load_steinmetz_records()[0])

    def test_pc95_closed_boundaries_out_of_range_and_no_interpolation(self) -> None:
        top = find_steinmetz_records(
            material="PC95", temperature_c=140, frequency_hz=300e3, b_pk_t=0.2
        )
        self.assertEqual(self._ids(top), ["tdk_pc95_140c"])
        low = find_steinmetz_records(
            material="PC95", temperature_c=25, frequency_hz=100e3, b_pk_t=0.05
        )
        self.assertEqual(self._ids(low), ["tdk_pc95_25c"])

        out_of_range = {
            "f_above": dict(frequency_hz=300000.001, b_pk_t=0.1, temperature_c=100),
            "f_below": dict(frequency_hz=99999.0, b_pk_t=0.1, temperature_c=100),
            "f_far_below": dict(frequency_hz=50000.0, b_pk_t=0.1, temperature_c=100),
            "b_above": dict(frequency_hz=100e3, b_pk_t=0.2001, temperature_c=100),
            "b_below_printed_range": dict(frequency_hz=100e3, b_pk_t=0.049, temperature_c=100),
            "b_zero": dict(frequency_hz=100e3, b_pk_t=0.0, temperature_c=100),
            "temp_off_grid": dict(frequency_hz=100e3, b_pk_t=0.1, temperature_c=90.0),
            "temp_between": dict(frequency_hz=100e3, b_pk_t=0.1, temperature_c=110.0),
            "temp_too_high": dict(frequency_hz=100e3, b_pk_t=0.1, temperature_c=150.0),
        }
        pc95_ids = {row["record_id"] for row in self.rows if row["material"] == "PC95"}
        for label, kwargs in out_of_range.items():
            with self.subTest(case=label):
                result = find_steinmetz_records(material="PC95", **kwargs)
                self.assertEqual(result["matches"], [])
                pc95_exclusions = [
                    item for item in result["diagnostics"]["exclusions"]
                    if item["record_id"] in pc95_ids
                ]
                self.assertEqual(len(pc95_exclusions), 6)
                # Every excluded record is reported with a reason (41 total).
                self.assertEqual(len(result["diagnostics"]["exclusions"]), 41)
                reasons = [reason for item in pc95_exclusions for reason in item["reasons"]]
                if label.startswith("temp"):
                    self.assertTrue(any("interpolation" in reason for reason in reasons))
                elif label.startswith("f"):
                    self.assertTrue(any("outside declared frequency range" in reason for reason in reasons))
                else:
                    self.assertTrue(any("b_max_t" in reason or "calculation range minimum" in reason for reason in reasons))

        # Temperature is not interpolated between the discrete columns.
        between = find_steinmetz_records(material="PC95", temperature_c=90.0)
        self.assertEqual(between["matches"], [])
        between_pc95 = [
            item for item in between["diagnostics"]["exclusions"]
            if item["record_id"] in pc95_ids
        ]
        self.assertEqual(len(between_pc95), 6)
        for item in between_pc95:
            self.assertTrue(any("does not match" in reason and "interpolation" in reason for reason in item["reasons"]))

    def test_ferroxcube_half_open_frequency_bands_and_polynomial_temperature(self) -> None:
        def freq_ids(material: str, frequency_hz: float) -> list[str]:
            return self._ids(
                find_steinmetz_records(material=material, frequency_hz=frequency_hz)
            )

        self.assertEqual(freq_ids("3C95", 100e3), ["ferroxcube_3c95_row17"])
        self.assertEqual(freq_ids("3C95", 150e3), ["ferroxcube_3c95_row18"])
        self.assertEqual(freq_ids("3C95", 300e3), ["ferroxcube_3c95_row19"])
        self.assertEqual(freq_ids("3C95", 20e3), ["ferroxcube_3c95_row17"])
        self.assertEqual(freq_ids("3C95", 19999.0), [])
        self.assertEqual(freq_ids("3C95", 400000.5), ["ferroxcube_3c95_row19"])
        self.assertEqual(freq_ids("3C95", 400001.0), [])
        self.assertEqual(freq_ids("3C96", 100e3), ["ferroxcube_3c96_row21"])
        self.assertEqual(freq_ids("3C94", 400e3), ["ferroxcube_3c94_row16"])
        # Documented workbook boundary overlap for 3C98 (both rows returned).
        self.assertEqual(
            sorted(freq_ids("3C98", 100e3)),
            ["ferroxcube_3c98_row26", "ferroxcube_3c98_row27"],
        )
        self.assertEqual(
            sorted(freq_ids("3C98", 300e3)),
            ["ferroxcube_3c98_row27", "ferroxcube_3c98_row28"],
        )

        # No b_pk_t filter here: all three 3C95 frequency bands match.
        poly = find_steinmetz_records(material="3C95", temperature_c=80.0)
        self.assertEqual(
            sorted(self._ids(poly)),
            ["ferroxcube_3c95_row17", "ferroxcube_3c95_row18", "ferroxcube_3c95_row19"],
        )
        for detail in poly["diagnostics"]["match_details"]:
            self.assertEqual(detail["range_basis"]["temperature_c"]["status"], "temperature_polynomial")
            self.assertTrue(
                any("temperature_factor" in warning and "no temperature validity range" in warning
                    for warning in detail["warnings"]),
                detail["warnings"],
            )

        # 3C98 at 100 kHz matches two records; a b_pk_t query removes both
        # because neither declares b_max_t.
        with_b = find_steinmetz_records(material="3C98", frequency_hz=100e3, b_pk_t=0.1)
        self.assertEqual(with_b["matches"], [])

    def test_missing_ranges_are_never_treated_as_coverage(self) -> None:
        # 3C95 declares frequency bands but b_max_t=null -> excluded on b query.
        no_b = find_steinmetz_records(material="3C95", frequency_hz=100e3, b_pk_t=0.1)
        self.assertEqual(no_b["matches"], [])
        row17_exclusion = [
            item for item in no_b["diagnostics"]["exclusions"]
            if item["record_id"] == "ferroxcube_3c95_row17"
        ]
        self.assertEqual(len(row17_exclusion), 1)
        self.assertTrue(
            any("b_max_t is not declared" in reason for reason in row17_exclusion[0]["reasons"]),
            row17_exclusion,
        )
        only_b = find_steinmetz_records(material="3C95", b_pk_t=0.1)
        self.assertEqual(only_b["matches"], [])
        c95_exclusions = [
            item for item in only_b["diagnostics"]["exclusions"]
            if item["record_id"].startswith("ferroxcube_3c95_")
        ]
        self.assertEqual(len(c95_exclusions), 3)
        for item in c95_exclusions:
            self.assertTrue(any("b_max_t is not declared" in reason for reason in item["reasons"]))

        # 3F4 declares b_max_t=0.05 on both rows; without an f filter both match.
        self.assertEqual(
            self._ids(find_steinmetz_records(material="3F4", temperature_c=100, b_pk_t=0.05)),
            ["ferroxcube_3f4_row29", "ferroxcube_3f4_row30"],
        )
        self.assertEqual(
            self._ids(find_steinmetz_records(material="3F4", temperature_c=100, b_pk_t=0.0)),
            ["ferroxcube_3f4_row29", "ferroxcube_3f4_row30"],
        )
        self.assertEqual(
            self._ids(find_steinmetz_records(
                material="3F4", temperature_c=100, frequency_hz=1e6, b_pk_t=0.05
            )),
            ["ferroxcube_3f4_row29"],
        )
        self.assertEqual(
            find_steinmetz_records(material="3F4", temperature_c=100, b_pk_t=0.0500001)["matches"],
            [],
        )
        self.assertEqual(
            self._ids(find_steinmetz_records(material="3F4", temperature_c=100, frequency_hz=3e6)),
            ["ferroxcube_3f4_row30"],
        )
        self.assertEqual(
            find_steinmetz_records(material="3F4", temperature_c=100, frequency_hz=3000001.0)["matches"],
            [],
        )

        # N87 has no frequency/B range: only exact reference points match.
        # All nine pl_temp rows share reference_f_hz=100 kHz (one per temperature).
        n87_100k = find_steinmetz_records(material="N87", frequency_hz=100e3)
        expected_100k = [
            row["record_id"] for row in self.rows
            if row["material"] == "N87" and row["reference_f_hz"] == 100000.0
        ]
        self.assertEqual(len(expected_100k), 9)
        self.assertEqual(self._ids(n87_100k), expected_100k)
        for detail in n87_100k["diagnostics"]["match_details"]:
            self.assertEqual(detail["range_basis"]["frequency_hz"]["status"], "reference_point_exact")
            self.assertTrue(any("reference point" in warning for warning in detail["warnings"]))
            self.assertTrue(any("not printed by the vendor" in warning for warning in detail["warnings"]))
        n87_exclusions = [
            item for item in n87_100k["diagnostics"]["exclusions"]
            if item["record_id"].startswith("tdk_n87_")
        ]
        self.assertEqual(len(n87_exclusions), 5)
        for item in n87_exclusions:
            self.assertTrue(item["record_id"].startswith("tdk_n87_mdt_ffreq_"), item)
            self.assertTrue(
                any("reference_f_hz" in reason and "no frequency range is declared" in reason
                    for reason in item["reasons"]),
                item,
            )
        self.assertEqual(find_steinmetz_records(material="N87", frequency_hz=150e3)["matches"], [])
        self.assertEqual(find_steinmetz_records(material="N87", b_pk_t=0.2)["matches"], [])
        # Adding the temperature selects rows whose stored temp_c is 100 C;
        # among those only the reference_f_hz=100 kHz row still matches.
        n87_100k_100c = find_steinmetz_records(
            material="N87", frequency_hz=100e3, temperature_c=100
        )
        self.assertEqual(
            self._ids(n87_100k_100c), ["tdk_n87_mdt_ftemp_f100k_b100m_t100c"]
        )

        n87_ref = find_steinmetz_records(
            material="N87", temperature_c=100, frequency_hz=100e3, b_pk_t=0.1
        )
        self.assertEqual(self._ids(n87_ref), ["tdk_n87_mdt_ftemp_f100k_b100m_t100c"])
        basis = n87_ref["diagnostics"]["match_details"][0]["range_basis"]
        self.assertEqual(basis["frequency_hz"]["status"], "reference_point_exact")
        self.assertEqual(basis["b_pk_t"]["status"], "reference_point_exact")
        self.assertEqual(basis["temperature_c"]["status"], "discrete_exact")

        n87_200k = find_steinmetz_records(
            material="N87", temperature_c=100, frequency_hz=200e3, b_pk_t=0.1
        )
        self.assertEqual(self._ids(n87_200k), ["tdk_n87_mdt_ffreq_b100m_t100c_f200k"])
        self.assertEqual(n87_200k["diagnostics"]["match_details"][0]["range_basis"]["frequency_hz"]["status"], "reference_point_exact")

        n87_45c = find_steinmetz_records(
            material="N87", temperature_c=45.0, frequency_hz=100e3, b_pk_t=0.1
        )
        self.assertEqual(n87_45c["matches"], [])
        self.assertTrue(
            any(
                "interpolation" in reason
                for item in n87_45c["diagnostics"]["exclusions"]
                for reason in item["reasons"]
            )
        )

    def test_require_k_si_and_verify_status(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="planarmag_core_materials_")
        self.addCleanup(tmp.cleanup)
        path = _write_records(Path(tmp.name), _synthetic_records(), "synthetic.jsonl")
        with_k = find_steinmetz_records(path=path, require_k_si=True)
        # require_k_si checks for a stored k_value_SI_per_m3_Hz_T field.
        self.assertEqual(
            self._ids(with_k),
            ["syn_reported_si", "syn_derived", "syn_poly", "syn_undeclared"],
        )
        for missing_id in ("syn_missing_k", "syn_missing_k_reported", "syn_derived_missing_k"):
            missing = [
                item for item in with_k["diagnostics"]["exclusions"]
                if item["record_id"] == missing_id
            ]
            self.assertEqual(len(missing), 1, missing_id)
            self.assertTrue(any("k_value_SI_per_m3_Hz_T" in reason for reason in missing[0]["reasons"]))
        without_k = find_steinmetz_records(path=path, require_k_si=False)
        self.assertEqual(len(without_k["matches"]), len(_synthetic_records()))
        for missing_id in ("syn_missing_k", "syn_missing_k_reported", "syn_derived_missing_k"):
            self.assertIn(missing_id, self._ids(without_k))

        # verify_status filters the candidate pool before material evaluation.
        filtered = find_steinmetz_records(
            material="PC95", verify_status="PRIMARY_MANUFACTURER_FILE_READ"
        )
        self.assertEqual(filtered["matches"], [])
        self.assertEqual(filtered["diagnostics"]["total_records_considered"], 21)
        datasheet = find_steinmetz_records(
            material="PC95", verify_status=["PRIMARY_DATASHEET_READ"]
        )
        self.assertEqual(len(datasheet["matches"]), 6)

    def test_invalid_query_inputs_raise(self) -> None:
        bad_calls = [
            {"material": ""},
            {"material": "   "},
            {"material": 123},
            {"manufacturer": ""},
            {"manufacturer": 5},
            {"record_id": ""},
            {"temperature_c": "100"},
            {"temperature_c": True},
            {"temperature_c": float("nan")},
            {"temperature_c": float("inf")},
            {"frequency_hz": 0.0},
            {"frequency_hz": -1.0},
            {"frequency_hz": float("nan")},
            {"frequency_hz": float("inf")},
            {"frequency_hz": True},
            {"frequency_hz": "100e3"},
            {"b_pk_t": -0.01},
            {"b_pk_t": float("nan")},
            {"b_pk_t": float("inf")},
            {"b_pk_t": True},
            {"require_k_si": "yes"},
            {"require_k_si": 1},
            {"verify_status": "BOGUS"},
        ]
        for kwargs in bad_calls:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    find_steinmetz_records(**kwargs)

    def test_inline_records_parameter_is_validated(self) -> None:
        synthetic = _synthetic_records()
        result = find_steinmetz_records(records=synthetic, material="SYN-A")
        self.assertEqual(self._ids(result), ["syn_reported_si"])
        bad = copy.deepcopy(synthetic[0])
        bad["alpha"] = 0.0
        with self.assertRaises(ValueError):
            find_steinmetz_records(records=[bad])
        with self.assertRaises(ValueError):
            find_steinmetz_records(records="not-a-list-of-records")

    def test_polynomial_temperature_bound_in_queries(self) -> None:
        # v013 has no recorded temperature range -> conservative implementation
        # bound [-40, 200] degC (inclusive) is applied to polynomial rows.
        for temperature_c in (-40.0, 80.0, 100.0, 120.0, 200.0):
            with self.subTest(in_bound=temperature_c):
                result = find_steinmetz_records(
                    material="3F4", temperature_c=temperature_c, frequency_hz=1e6, b_pk_t=0.04
                )
                self.assertEqual(self._ids(result), ["ferroxcube_3f4_row29"])
                detail = result["diagnostics"]["match_details"][0]
                self.assertEqual(detail["range_basis"]["temperature_c"]["status"], "temperature_polynomial")
                self.assertTrue(any(
                    "implementation temperature bound" in warning and "not vendor-declared" in warning
                    for warning in detail["warnings"]
                ), detail["warnings"])

        f4_ids = {"ferroxcube_3f4_row29", "ferroxcube_3f4_row30"}
        for temperature_c in (200.0001, 201.0, 500.0, 1000.0, -40.0001, -41.0, -100.0):
            with self.subTest(out_of_bound=temperature_c):
                result = find_steinmetz_records(
                    material="3F4", temperature_c=temperature_c, frequency_hz=1e6, b_pk_t=0.04
                )
                self.assertEqual(result["matches"], [])
                f4_exclusions = [
                    item for item in result["diagnostics"]["exclusions"]
                    if item["record_id"] in f4_ids
                ]
                self.assertEqual(len(f4_exclusions), 2)
                for item in f4_exclusions:
                    reasons = " ".join(item["reasons"])
                    self.assertIn("outside the implementation temperature bound", reasons)
                    self.assertIn("[-40, 200] C", reasons)
                    self.assertIn("not a vendor statement", reasons)

        # 3C95 polynomial rows are also excluded at 1000 C without allow flag.
        hot = find_steinmetz_records(material="3C95", temperature_c=1000.0)
        self.assertEqual(hot["matches"], [])
        c95_exclusions = [
            item for item in hot["diagnostics"]["exclusions"]
            if item["record_id"].startswith("ferroxcube_3c95_")
        ]
        self.assertEqual(len(c95_exclusions), 3)
        for item in c95_exclusions:
            self.assertTrue(any("implementation temperature bound" in reason for reason in item["reasons"]))

    def test_3c98_overlap_warnings_and_multiple_matches(self) -> None:
        result = find_steinmetz_records(material="3C98", frequency_hz=100e3, temperature_c=100)
        self.assertEqual(
            self._ids(result), ["ferroxcube_3c98_row26", "ferroxcube_3c98_row27"]
        )
        overlap = result["diagnostics"]["overlap"]
        self.assertTrue(overlap["has_overlap"])
        self.assertEqual(len(overlap["groups"]), 1)
        group = overlap["groups"][0]
        self.assertEqual(group["record_ids"], ["ferroxcube_3c98_row26", "ferroxcube_3c98_row27"])
        self.assertEqual(group["ranges"]["ferroxcube_3c98_row26"]["max"], 100001.0)
        self.assertEqual(group["ranges"]["ferroxcube_3c98_row27"]["min"], 100000.0)
        self.assertIn("overlap", group["message"])
        for detail in result["diagnostics"]["match_details"]:
            self.assertTrue(
                any(
                    warning.startswith("overlap:")
                    and "ferroxcube_3c98_row26" in warning
                    and "ferroxcube_3c98_row27" in warning
                    for warning in detail["warnings"]
                ),
                detail["warnings"],
            )
        multiple = result["diagnostics"]["multiple_matches"]
        self.assertTrue(multiple["has_multiple_matches"])
        self.assertEqual(multiple["matched_count"], 2)
        self.assertEqual(
            multiple["groups_with_multiple_matches"][0]["record_ids"],
            ["ferroxcube_3c98_row26", "ferroxcube_3c98_row27"],
        )
        self.assertTrue(any("matched_count=2" in note for note in result["diagnostics"]["notes"]))
        self.assertTrue(any("diagnostics.overlap" in note for note in result["diagnostics"]["notes"]))
        json.dumps(result)

        # Explicit record_id filter: only one match, but overlap is still reported.
        one = find_steinmetz_records(
            material="3C98",
            frequency_hz=100e3,
            temperature_c=100,
            record_id="ferroxcube_3c98_row26",
        )
        self.assertEqual(self._ids(one), ["ferroxcube_3c98_row26"])
        self.assertTrue(one["diagnostics"]["overlap"]["has_overlap"])
        self.assertEqual(
            one["diagnostics"]["overlap"]["groups"][0]["record_ids"],
            ["ferroxcube_3c98_row26", "ferroxcube_3c98_row27"],
        )
        self.assertTrue(
            any(
                warning.startswith("overlap:")
                and "selected explicitly" in warning
                and "ferroxcube_3c98_row27" in warning
                for warning in one["diagnostics"]["match_details"][0]["warnings"]
            ),
            one["diagnostics"]["match_details"][0]["warnings"],
        )

        # Second overlap region at 300 kHz: row27 + row28.
        hi = find_steinmetz_records(material="3C98", frequency_hz=300e3, temperature_c=100)
        self.assertEqual(self._ids(hi), ["ferroxcube_3c98_row27", "ferroxcube_3c98_row28"])
        self.assertTrue(hi["diagnostics"]["overlap"]["has_overlap"])
        self.assertEqual(
            hi["diagnostics"]["overlap"]["groups"][0]["record_ids"],
            ["ferroxcube_3c98_row27", "ferroxcube_3c98_row28"],
        )

        # Just outside the overlapping interval: unique band, no overlap info.
        edge = find_steinmetz_records(material="3C98", frequency_hz=100001.0, temperature_c=100)
        self.assertEqual(self._ids(edge), ["ferroxcube_3c98_row27"])
        self.assertFalse(edge["diagnostics"]["overlap"]["has_overlap"])
        self.assertFalse(any(
            warning.startswith("overlap:")
            for warning in edge["diagnostics"]["match_details"][0]["warnings"]
        ))

        # PC95 has six temperature variants over the same printed range: that is
        # multiple_matches, NOT a declared-band overlap (temperature selects).
        pc95 = find_steinmetz_records(material="PC95", frequency_hz=150e3)
        self.assertEqual(len(pc95["matches"]), 6)
        self.assertFalse(pc95["diagnostics"]["overlap"]["has_overlap"])
        self.assertTrue(pc95["diagnostics"]["multiple_matches"]["has_multiple_matches"])
        self.assertEqual(
            pc95["diagnostics"]["multiple_matches"]["groups_with_multiple_matches"][0]["record_ids"],
            [
                "tdk_pc95_25c",
                "tdk_pc95_60c",
                "tdk_pc95_80c",
                "tdk_pc95_100c",
                "tdk_pc95_120c",
                "tdk_pc95_140c",
            ],
        )
        self.assertFalse(any(
            warning.startswith("overlap:")
            for detail in pc95["diagnostics"]["match_details"]
            for warning in detail["warnings"]
        ))

    def test_3f36_gap_and_single_point_find_diagnostics(self) -> None:
        gap_cases = (
            (499999.0, [499999.0, 500000.0], "ferroxcube_3f36_row31", "ferroxcube_3f36_row32"),
            (499999.5, [499999.0, 500000.0], "ferroxcube_3f36_row31", "ferroxcube_3f36_row32"),
            (799999.0, [799999.0, 800000.0], "ferroxcube_3f36_row32", "ferroxcube_3f36_row33"),
            (799999.5, [799999.0, 800000.0], "ferroxcube_3f36_row32", "ferroxcube_3f36_row33"),
        )
        f36_ids = {
            "ferroxcube_3f36_row31",
            "ferroxcube_3f36_row32",
            "ferroxcube_3f36_row33",
        }
        for frequency_hz, expected_gap, lower_id, upper_id in gap_cases:
            with self.subTest(frequency_hz=frequency_hz):
                result = find_steinmetz_records(
                    material="3F36", temperature_c=100, frequency_hz=frequency_hz
                )
                self.assertEqual(result["matches"], [])
                gap_info = result["diagnostics"]["frequency_gap"]
                self.assertTrue(gap_info["in_declared_gap"])
                self.assertEqual(len(gap_info["gaps"]), 1)
                gap = gap_info["gaps"][0]
                self.assertEqual(gap["gap_hz"], expected_gap)
                self.assertAlmostEqual(gap["width_hz"], 1.0, delta=1e-12)
                self.assertEqual(gap["lower_band_record_id"], lower_id)
                self.assertEqual(gap["upper_band_record_id"], upper_id)
                self.assertIn("gap", gap["message"])
                self.assertIn("no record is invented", gap["message"])
                f36_exclusions = [
                    item for item in result["diagnostics"]["exclusions"]
                    if item["record_id"] in f36_ids
                ]
                self.assertEqual(len(f36_exclusions), 3)
                for item in f36_exclusions:
                    self.assertTrue(
                        any("gap" in reason and "no record is invented" in reason for reason in item["reasons"]),
                        item,
                    )

        for frequency_hz, expected_ids in (
            (499998.999, ["ferroxcube_3f36_row31"]),
            (500000.0, ["ferroxcube_3f36_row32"]),
            (799998.999, ["ferroxcube_3f36_row32"]),
            (800000.0, ["ferroxcube_3f36_row33"]),
        ):
            with self.subTest(outside_gap=frequency_hz):
                result = find_steinmetz_records(
                    material="3F36", temperature_c=100, frequency_hz=frequency_hz
                )
                self.assertEqual(self._ids(result), expected_ids)
                self.assertFalse(result["diagnostics"]["frequency_gap"]["in_declared_gap"])

        # Single-point / 1 Hz extension segment warnings in find.
        span = find_steinmetz_records(
            material="3F4", temperature_c=100, frequency_hz=3e6, b_pk_t=0.04
        )
        self.assertEqual(self._ids(span), ["ferroxcube_3f4_row30"])
        self.assertTrue(any(
            "Single-point / extension frequency segment" in warning
            and "[3000000, 3000001) Hz" in warning
            and "1 Hz wide" in warning
            for warning in span["diagnostics"]["match_details"][0]["warnings"]
        ), span["diagnostics"]["match_details"][0]["warnings"])
        row16 = find_steinmetz_records(material="3C94", temperature_c=100, frequency_hz=400e3)
        self.assertEqual(self._ids(row16), ["ferroxcube_3c94_row16"])
        self.assertTrue(any(
            "Single-point / extension frequency segment" in warning
            and "[400000, 400001) Hz" in warning
            for warning in row16["diagnostics"]["match_details"][0]["warnings"]
        ))


# ---------------------------------------------------------------------------
# Calculation -- real dataset
# ---------------------------------------------------------------------------


class TestSteinmetzLossDensityReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = load_steinmetz_records()
        cls.by_id = {row["record_id"]: row for row in cls.rows}
        cls.raw_by_id = {row["record_id"]: row for row in _read_raw_rows()}

    def _assert_pv_matches_row(self, result: dict[str, Any], frequency_hz: float, b_pk_t: float) -> None:
        row = self.raw_by_id[result["record_id"]]
        # Exact identity with core_loss.volumetric_loss_steinmetz for the k_SI used.
        self.assertEqual(
            result["pv_w_m3"],
            volumetric_loss_steinmetz(
                frequency_hz, b_pk_t, result["k_si"], result["alpha"], result["beta"]
            ),
        )
        # Agreement with the row's stored k_SI (Ferroxcube polynomial rows store
        # k_SI rounded to ~12 significant digits, hence the 1e-9 tolerance).
        expected = volumetric_loss_steinmetz(
            frequency_hz, b_pk_t, row["k_value_SI_per_m3_Hz_T"], row["alpha"], row["beta"]
        )
        self.assertLessEqual(_rel_err(result["pv_w_m3"], expected), 1e-9)

    def test_explicit_material_and_temperature_required(self) -> None:
        with self.assertRaises(TypeError):
            steinmetz_loss_density(frequency_hz=100e3, b_pk_t=0.1, temperature_c=100)  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            steinmetz_loss_density("PC95", 100e3, 0.1)  # type: ignore[call-arg]
        for bad_material in (None, "", "   ", 123):
            with self.subTest(bad_material=bad_material):
                with self.assertRaises(ValueError):
                    steinmetz_loss_density(bad_material, 100e3, 0.1, 100)
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("3C99", 100e3, 0.1, 100)
        self.assertIn("no default material", str(ctx.exception).lower())

    def test_pc95_all_temperatures_in_domain_match_core_loss(self) -> None:
        pc95_rows = [row for row in self.rows if row["material"] == "PC95"]
        self.assertEqual(len(pc95_rows), 6)
        for row in pc95_rows:
            with self.subTest(record=row["record_id"]):
                result = steinmetz_loss_density("PC95", 150e3, 0.1, row["temp_c"])
                self.assertTrue(REQUIRED_RESULT_KEYS.issubset(result))
                self.assertEqual(result["record_id"], row["record_id"])
                self.assertEqual(result["material"], "PC95")
                self.assertEqual(result["source_url"], row["source_url"])
                self.assertEqual(result["verification_status"], "PRIMARY_DATASHEET_READ")
                self.assertFalse(result["extrapolation"])
                self.assertEqual(result["extrapolation_reasons"], [])
                self.assertEqual(result["k_source"], "vendor_reported_k_converted_to_SI")
                self.assertAlmostEqual(result["k_si"], row["k_value_SI_per_m3_Hz_T"], places=15)
                self.assertEqual(result["alpha"], row["alpha"])
                self.assertEqual(result["beta"], row["beta"])
                self._assert_pv_matches_row(result, 150e3, 0.1)
                self.assertEqual(result["units"]["pv_w_m3"], "W/m^3")
                self.assertEqual(result["conditions"]["frequency_hz"], 150e3)
                self.assertEqual(result["conditions"]["b_pk_t"], 0.1)
                self.assertEqual(result["conditions"]["temperature_c"], row["temp_c"])
                self.assertEqual(result["conditions"]["waveform"], "sinusoidal")
                self.assertEqual(
                    result["conditions"]["domain_assessment"]["temperature_c"]["status"],
                    "discrete_exact",
                )
                self.assertTrue(
                    any("PC95" in warning and "reference-fit" in warning and "236 vs 280" in warning
                        for warning in result["warnings"]),
                    result["warnings"],
                )
                self.assertFalse(any(warning.startswith("extrapolation:") for warning in result["warnings"]))
                json.dumps(result)

    def test_pc95_boundaries_rejection_and_explicit_extrapolation(self) -> None:
        top = steinmetz_loss_density("PC95", 300e3, 0.2, 140)
        self.assertEqual(top["record_id"], "tdk_pc95_140c")
        self.assertFalse(top["extrapolation"])
        self._assert_pv_matches_row(top, 300e3, 0.2)
        low = steinmetz_loss_density("PC95", 100e3, 0.05, 25)
        self.assertEqual(low["record_id"], "tdk_pc95_25c")
        self.assertFalse(low["extrapolation"])

        rejected = [
            dict(frequency_hz=50e3, b_pk_t=0.1, temperature_c=100),
            dict(frequency_hz=300001.0, b_pk_t=0.1, temperature_c=100),
            dict(frequency_hz=100e3, b_pk_t=0.25, temperature_c=100),
            dict(frequency_hz=100e3, b_pk_t=0.02, temperature_c=100),
            dict(frequency_hz=100e3, b_pk_t=0.1, temperature_c=90),
            dict(frequency_hz=100e3, b_pk_t=0.1, temperature_c=10),
        ]
        for kwargs in rejected:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    steinmetz_loss_density("PC95", **kwargs)

        # Out-of-frequency: exact discrete temperature identifies the record
        # uniquely, but allow_extrapolation=True is still required and flagged.
        f_out = steinmetz_loss_density(
            "PC95", 50e3, 0.1, 100, allow_extrapolation=True
        )
        self.assertEqual(f_out["record_id"], "tdk_pc95_100c")
        self.assertTrue(f_out["extrapolation"])
        self.assertTrue(f_out["extrapolation_reasons"])
        self.assertTrue(any("outside declared frequency range" in reason for reason in f_out["extrapolation_reasons"]))
        self.assertTrue(any(warning.startswith("extrapolation:") for warning in f_out["warnings"]))
        self._assert_pv_matches_row(f_out, 50e3, 0.1)

        b_out = steinmetz_loss_density(
            "PC95", 100e3, 0.25, 100, allow_extrapolation=True
        )
        self.assertEqual(b_out["record_id"], "tdk_pc95_100c")
        self.assertTrue(b_out["extrapolation"])
        self.assertTrue(any("exceeds declared b_max_t" in reason for reason in b_out["extrapolation_reasons"]))
        self._assert_pv_matches_row(b_out, 100e3, 0.25)

        # No temperature interpolation: 90 C does not select a record on its own.
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density(
                "PC95", 100e3, 0.1, 90, allow_extrapolation=True
            )
        self.assertIn("interpolation", str(ctx.exception).lower())
        self.assertIn("record_id", str(ctx.exception))

        # With an explicit record_id the non-matching temperature is an explicit
        # extrapolation using that record's own stored k_SI (never interpolated).
        t_out = steinmetz_loss_density(
            "PC95", 100e3, 0.1, 90, record_id="tdk_pc95_100c", allow_extrapolation=True
        )
        self.assertEqual(t_out["record_id"], "tdk_pc95_100c")
        self.assertTrue(t_out["extrapolation"])
        self.assertTrue(
            any("does not match the record's discrete temp_c=100" in reason
                for reason in t_out["extrapolation_reasons"])
        )
        self.assertAlmostEqual(t_out["k_si"], self.raw_by_id["tdk_pc95_100c"]["k_value_SI_per_m3_Hz_T"], places=15)
        self._assert_pv_matches_row(t_out, 100e3, 0.1)

        # allow_extrapolation=True must not alter an in-domain result.
        in_domain = steinmetz_loss_density("PC95", 100e3, 0.1, 100, allow_extrapolation=True)
        normal = steinmetz_loss_density("PC95", 100e3, 0.1, 100)
        self.assertFalse(in_domain["extrapolation"])
        self.assertEqual(in_domain["pv_w_m3"], normal["pv_w_m3"])
        self.assertEqual(in_domain["record_id"], normal["record_id"])

    def test_ferroxcube_missing_b_max_requires_explicit_extrapolation(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("3C95", 100e3, 0.1, 100)
        message = str(ctx.exception)
        self.assertIn("b_max_t", message)
        self.assertIn("allow_extrapolation", message)
        self.assertIn("ferroxcube_3c95_row17", message)

        result = steinmetz_loss_density(
            "3C95", 100e3, 0.1, 100, allow_extrapolation=True
        )
        row = self.raw_by_id["ferroxcube_3c95_row17"]
        self.assertEqual(result["record_id"], "ferroxcube_3c95_row17")
        self.assertTrue(result["extrapolation"])
        self.assertEqual(len(result["extrapolation_reasons"]), 1)
        self.assertIn("b_max_t is not declared", result["extrapolation_reasons"][0])
        self.assertTrue(result["warnings"][0].startswith("extrapolation:"))
        self.assertFalse(any("temperature_factor polynomial" in warning for warning in result["warnings"]))
        self.assertEqual(result["k_source"], "vendor_temperature_polynomial")
        tf = row["temperature_factor"]
        expected_k = row["k_value_as_reported"] * (
            tf["ct2"] * 100.0**2 - tf["ct1"] * 100.0 + tf["ct0"]
        )
        self.assertLessEqual(_rel_err(result["k_si"], expected_k), 1e-12)
        self.assertLessEqual(_rel_err(result["k_si"], row["k_value_SI_per_m3_Hz_T"]), 1e-9)
        self._assert_pv_matches_row(result, 100e3, 0.1)
        self.assertAlmostEqual(result["pv_w_m3"], 56178.84253086288, delta=1e-6)
        self.assertEqual(result["conditions"]["domain_assessment"]["frequency_hz"]["status"], "in_declared_range")
        self.assertEqual(result["conditions"]["domain_assessment"]["b_pk_t"]["status"], "undeclared")
        self.assertEqual(result["conditions"]["domain_assessment"]["temperature_c"]["status"], "temperature_polynomial")
        self.assertTrue(any("toroid" in warning and "T25/15/10" in warning for warning in result["warnings"]))
        self.assertEqual(result["verification_status"], "PRIMARY_MANUFACTURER_FILE_READ")
        self.assertEqual(result["provenance"]["source_sha256"], row["source_sha256"])

    def test_ferroxcube_temperature_polynomial_recomputation(self) -> None:
        row = self.raw_by_id["ferroxcube_3c95_row17"]
        tf = row["temperature_factor"]
        temperature = 80.0
        expected_factor = tf["ct2"] * temperature**2 - tf["ct1"] * temperature + tf["ct0"]
        expected_k = row["k_value_as_reported"] * expected_factor
        self.assertGreater(abs(expected_k - row["k_value_SI_per_m3_Hz_T"]), 1e-3)

        result = steinmetz_loss_density(
            "3C95", 100e3, 0.1, temperature, allow_extrapolation=True
        )
        self.assertEqual(result["record_id"], "ferroxcube_3c95_row17")
        self.assertLessEqual(_rel_err(result["k_si"], expected_k), 1e-12)
        self.assertFalse(math.isclose(result["k_si"], row["k_value_SI_per_m3_Hz_T"], rel_tol=1e-6))
        expected_pv = volumetric_loss_steinmetz(100e3, 0.1, expected_k, row["alpha"], row["beta"])
        self.assertLessEqual(_rel_err(result["pv_w_m3"], expected_pv), 1e-12)
        self.assertTrue(result["extrapolation"])
        # Only the undeclared b_max causes extrapolation; temperature uses the vendor polynomial.
        self.assertEqual(len(result["extrapolation_reasons"]), 1)
        self.assertIn("b_max_t", result["extrapolation_reasons"][0])
        self.assertTrue(
            any("recomputed at temperature_c=80" in warning and "temperature_factor" in warning
                and "no temperature validity range" in warning
                for warning in result["warnings"]),
            result["warnings"],
        )
        temp_conditions = result["conditions"]["record_temperature_model"]
        self.assertEqual(temp_conditions["type"], "vendor_temperature_polynomial")
        self.assertLessEqual(_rel_err(temp_conditions["evaluated_factor_at_temperature_c"], expected_factor), 1e-12)
        self.assertFalse(temp_conditions["temperature_validity_range_declared"])

    def test_3f4_fully_bounded_records_in_domain(self) -> None:
        for record_id, frequency_hz in (
            ("ferroxcube_3f4_row29", 1.0e6),
            ("ferroxcube_3f4_row30", 3.0e6),
        ):
            with self.subTest(record=record_id):
                result = steinmetz_loss_density("3F4", frequency_hz, 0.04, 100)
                self.assertEqual(result["record_id"], record_id)
                self.assertFalse(result["extrapolation"])
                self.assertEqual(result["extrapolation_reasons"], [])
                self.assertEqual(result["k_source"], "vendor_temperature_polynomial")
                self._assert_pv_matches_row(result, frequency_hz, 0.04)
                self.assertEqual(result["conditions"]["record_b_range_t"], {"min": 0.0, "max": 0.05})
                self.assertTrue(any("toroid" in warning for warning in result["warnings"]))

        with self.assertRaises(ValueError):
            steinmetz_loss_density("3F4", 1.0e6, 0.06, 100)
        over_b = steinmetz_loss_density("3F4", 1.0e6, 0.06, 100, allow_extrapolation=True)
        self.assertEqual(over_b["record_id"], "ferroxcube_3f4_row29")
        self.assertTrue(over_b["extrapolation"])
        self.assertTrue(any("exceeds declared b_max_t=0.05" in reason for reason in over_b["extrapolation_reasons"]))
        self._assert_pv_matches_row(over_b, 1.0e6, 0.06)

    def test_ferroxcube_half_open_band_selection_and_ambiguity(self) -> None:
        at_150k = steinmetz_loss_density(
            "3C95", 150e3, 0.1, 100, allow_extrapolation=True
        )
        self.assertEqual(at_150k["record_id"], "ferroxcube_3c95_row18")
        just_below = steinmetz_loss_density(
            "3C95", 149999.5, 0.1, 100, allow_extrapolation=True
        )
        self.assertEqual(just_below["record_id"], "ferroxcube_3c95_row17")

        # 400.001 kHz is outside all 3C95 bands -> three equally compatible
        # candidates; extrapolation never picks one silently.
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("3C95", 400001.0, 0.1, 100, allow_extrapolation=True)
        message = str(ctx.exception)
        self.assertIn("ambiguous", message)
        self.assertIn("ferroxcube_3c95_row17", message)
        self.assertIn("ferroxcube_3c95_row19", message)
        explicit = steinmetz_loss_density(
            "3C95",
            400001.0,
            0.1,
            100,
            record_id="ferroxcube_3c95_row19",
            allow_extrapolation=True,
        )
        self.assertEqual(explicit["record_id"], "ferroxcube_3c95_row19")
        self.assertTrue(explicit["extrapolation"])
        self.assertIn("outside declared frequency range", explicit["extrapolation_reasons"][0])
        expected_k = self.raw_by_id["ferroxcube_3c95_row19"]["k_value_SI_per_m3_Hz_T"]
        self.assertLessEqual(_rel_err(explicit["k_si"], expected_k), 1e-9)

    def test_3c98_band_overlap_requires_explicit_record_id(self) -> None:
        with self.assertRaises(ValueError):
            steinmetz_loss_density("3C98", 100e3, 0.1, 100)
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("3C98", 100e3, 0.1, 100, allow_extrapolation=True)
        message = str(ctx.exception)
        self.assertIn("ambiguous", message)
        self.assertIn("ferroxcube_3c98_row26", message)
        self.assertIn("ferroxcube_3c98_row27", message)

        for record_id in ("ferroxcube_3c98_row26", "ferroxcube_3c98_row27"):
            with self.subTest(record=record_id):
                result = steinmetz_loss_density(
                    "3C98", 100e3, 0.1, 100, record_id=record_id, allow_extrapolation=True
                )
                self.assertEqual(result["record_id"], record_id)
                self.assertTrue(result["extrapolation"])
                self._assert_pv_matches_row(result, 100e3, 0.1)

        # Away from the overlap only one 3C98 band is not violated.
        mid = steinmetz_loss_density("3C98", 250e3, 0.1, 100, allow_extrapolation=True)
        self.assertEqual(mid["record_id"], "ferroxcube_3c98_row27")
        self.assertTrue(mid["extrapolation"])
        self.assertTrue(any("b_max_t is not declared" in reason for reason in mid["extrapolation_reasons"]))

    def test_n87_reference_points_and_derived_k_warning(self) -> None:
        n87_rows = [row for row in self.rows if row["material"] == "N87"]
        self.assertEqual(len(n87_rows), 14)
        for row in n87_rows:
            with self.subTest(record=row["record_id"]):
                result = steinmetz_loss_density(
                    "N87", row["reference_f_hz"], row["reference_b_t"], row["temp_c"]
                )
                self.assertEqual(result["record_id"], row["record_id"])
                self.assertEqual(result["material"], "N87")
                self.assertFalse(result["extrapolation"])
                self.assertEqual(result["extrapolation_reasons"], [])
                self.assertEqual(result["k_source"], "derived_from_vendor_tool_output")
                self.assertLessEqual(_rel_err(result["k_si"], row["k_value_SI_per_m3_Hz_T"]), 1e-12)
                self._assert_pv_matches_row(result, row["reference_f_hz"], row["reference_b_t"])
                expected_pv = row["reference_pv_kw_per_m3"] * 1000.0
                self.assertLessEqual(_rel_err(result["pv_w_m3"], expected_pv), 1e-9)
                derived_warning = [
                    warning for warning in result["warnings"]
                    if "not printed by the vendor" in warning
                ]
                self.assertEqual(len(derived_warning), 1, result["warnings"])
                self.assertIn("derived", derived_warning[0])
                self.assertIn("P_vsin", derived_warning[0])
                self.assertIn("reference point", derived_warning[0])
                self.assertEqual(
                    result["conditions"]["reference_point"]["frequency_hz"], row["reference_f_hz"]
                )
                self.assertEqual(
                    result["conditions"]["reference_point"]["b_t"], row["reference_b_t"]
                )
                self.assertEqual(result["k_source"], "derived_from_vendor_tool_output")

        # Specific known reference values from the dataset documentation.
        self.assertAlmostEqual(
            steinmetz_loss_density("N87", 100e3, 0.1, 100)["pv_w_m3"], 50700.0, delta=1e-6
        )
        self.assertAlmostEqual(
            steinmetz_loss_density("N87", 200e3, 0.1, 100)["pv_w_m3"], 175000.0, delta=1e-6
        )

    def test_n87_off_reference_requires_extrapolation_and_explicit_record_id(self) -> None:
        with self.assertRaises(ValueError):
            steinmetz_loss_density("N87", 150e3, 0.1, 100)
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("N87", 150e3, 0.1, 100, allow_extrapolation=True)
        self.assertIn("record_id", str(ctx.exception))

        chosen = "tdk_n87_mdt_ffreq_b100m_t100c_f200k"
        result = steinmetz_loss_density(
            "N87", 150e3, 0.1, 100, record_id=chosen, allow_extrapolation=True
        )
        self.assertEqual(result["record_id"], chosen)
        self.assertTrue(result["extrapolation"])
        self.assertTrue(
            any("does not equal" in reason and "reference_f_hz=200000" in reason
                for reason in result["extrapolation_reasons"])
        )
        self.assertTrue(any(warning.startswith("extrapolation:") for warning in result["warnings"]))
        self.assertTrue(any("not printed by the vendor" in warning for warning in result["warnings"]))
        self._assert_pv_matches_row(result, 150e3, 0.1)

        # At 100 kHz / 0.15 T / 100 C only the 100 kHz reference row is not
        # frequency-violating, so extrapolation resolves it uniquely.
        over_b = steinmetz_loss_density("N87", 100e3, 0.15, 100, allow_extrapolation=True)
        self.assertEqual(over_b["record_id"], "tdk_n87_mdt_ftemp_f100k_b100m_t100c")
        self.assertTrue(over_b["extrapolation"])
        self.assertTrue(any("does not equal reference_b_t=0.1" in reason for reason in over_b["extrapolation_reasons"]))
        self._assert_pv_matches_row(over_b, 100e3, 0.15)

    def test_3c90_datasheet_discrepancy_warning(self) -> None:
        with self.assertRaises(ValueError):
            steinmetz_loss_density("3C90", 100e3, 0.2, 100)
        result = steinmetz_loss_density("3C90", 100e3, 0.2, 100, allow_extrapolation=True)
        self.assertEqual(result["record_id"], "ferroxcube_3c90_row7")
        self.assertTrue(result["extrapolation"])
        self.assertEqual(len(result["extrapolation_reasons"]), 1)
        self.assertIn("b_max_t", result["extrapolation_reasons"][0])
        self.assertAlmostEqual(result["pv_w_m3"], 763804.9461517682, delta=1e-3)
        self._assert_pv_matches_row(result, 100e3, 0.2)
        c90_warning = [w for w in result["warnings"] if "3C90" in w and "datasheet" in w]
        self.assertEqual(len(c90_warning), 1, result["warnings"])
        self.assertIn("764", c90_warning[0])
        self.assertIn("450", c90_warning[0])
        self.assertIn("not validated design data", c90_warning[0])

    def test_3f3_obsolete_and_3f36_beta_lt_alpha_warnings(self) -> None:
        obsolete = steinmetz_loss_density("3F3", 200e3, 0.1, 100, allow_extrapolation=True)
        self.assertEqual(obsolete["record_id"], "ferroxcube_3f3_row46")
        self.assertTrue(obsolete["extrapolation"])
        self.assertTrue(any("Obsolete" in warning for warning in obsolete["warnings"]))
        self._assert_pv_matches_row(obsolete, 200e3, 0.1)

        row33 = self.raw_by_id["ferroxcube_3f36_row33"]
        self.assertLess(row33["beta"], row33["alpha"])
        beta_lt_alpha = steinmetz_loss_density(
            "3F36", 1.0e6, 0.1, 100, allow_extrapolation=True
        )
        self.assertEqual(beta_lt_alpha["record_id"], "ferroxcube_3f36_row33")
        self.assertTrue(beta_lt_alpha["extrapolation"])
        igse_warnings = [w for w in beta_lt_alpha["warnings"] if "beta" in w and "iGSE" in w]
        self.assertEqual(len(igse_warnings), 1, beta_lt_alpha["warnings"])
        self.assertTrue(
            any("1000 mW/cm^3" in warning and "not reliable" in warning for warning in beta_lt_alpha["warnings"])
        )
        self._assert_pv_matches_row(beta_lt_alpha, 1.0e6, 0.1)
        with self.assertRaises(ValueError):
            steinmetz_k_to_igse_ki(row33["k_value_SI_per_m3_Hz_T"], row33["alpha"], row33["beta"])

    def test_explicit_record_id_selection_and_validation(self) -> None:
        without_override = dict(material="PC95", frequency_hz=100e3, b_pk_t=0.1, temperature_c=100)
        with self.assertRaises(ValueError):
            steinmetz_loss_density(**without_override, record_id="tdk_pc95_120c")
        other = steinmetz_loss_density(
            **without_override, record_id="tdk_pc95_120c", allow_extrapolation=True
        )
        self.assertEqual(other["record_id"], "tdk_pc95_120c")
        self.assertTrue(other["extrapolation"])
        self.assertTrue(any("discrete temp_c=120" in reason for reason in other["extrapolation_reasons"]))
        self._assert_pv_matches_row(other, 100e3, 0.1)
        # Explicit record_id is honoured even when another record would be an exact match.
        exact_same_call = steinmetz_loss_density(**without_override)
        self.assertEqual(exact_same_call["record_id"], "tdk_pc95_100c")
        self.assertNotEqual(other["pv_w_m3"], exact_same_call["pv_w_m3"])

        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("N87", 100e3, 0.1, 100, record_id="tdk_pc95_100c")
        self.assertIn("belongs to material", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("PC95", 100e3, 0.1, 100, record_id="no_such_record")
        self.assertIn("not found", str(ctx.exception))
        with self.assertRaises(ValueError):
            steinmetz_loss_density(
                "PC95", 100e3, 0.1, 100, record_id="tdk_pc95_100c", manufacturer="Ferroxcube",
                allow_extrapolation=True,
            )
        with self.assertRaises(ValueError):
            steinmetz_loss_density(
                "PC95", 100e3, 0.1, 100, record_id="tdk_pc95_100c", manufacturer="TDK Electronics (EPCOS)",
                allow_extrapolation=True,
            )

    def test_invalid_calculation_inputs_raise(self) -> None:
        base = dict(material="PC95", frequency_hz=100e3, b_pk_t=0.1, temperature_c=100)
        bad_values = {
            "frequency_hz": [0.0, -1.0, float("nan"), float("inf"), -float("inf"), True, "100e3"],
            "b_pk_t": [-1e-12, float("nan"), float("inf"), True, "0.1"],
            "temperature_c": [float("nan"), float("inf"), -float("inf"), True, "100"],
            "material": [None, "", "   ", 123, True],
            "manufacturer": ["", "   ", 123],
            "record_id": ["", "   ", 123],
            "allow_extrapolation": ["yes", 1, 0],
        }
        for key, values in bad_values.items():
            for bad in values:
                args = dict(base)
                args[key] = bad
                with self.subTest(key=key, bad=bad):
                    with self.assertRaises(ValueError):
                        steinmetz_loss_density(**args)
        with self.assertRaises(ValueError):
            steinmetz_loss_density(**base, records=5)
        with self.assertRaises(ValueError):
            steinmetz_loss_density(**base, verify_status="BOGUS")

    def test_polynomial_temperature_bound_rejects_and_marks_extrapolation(self) -> None:
        row29 = self.raw_by_id["ferroxcube_3f4_row29"]
        # Inside the implementation temperature bound [-40, 200] degC (inclusive):
        # 3F4 is otherwise fully bounded, so extrapolation stays False.
        for temperature_c in (-40.0, 80.0, 100.0, 120.0, 200.0):
            with self.subTest(in_bound=temperature_c):
                result = steinmetz_loss_density("3F4", 1.0e6, 0.04, temperature_c)
                self.assertEqual(result["record_id"], "ferroxcube_3f4_row29")
                self.assertFalse(result["extrapolation"])
                self.assertEqual(result["extrapolation_reasons"], [])
                expected_k = _poly_k(row29, temperature_c)
                self.assertLessEqual(_rel_err(result["k_si"], expected_k), 1e-12)
                expected_pv = volumetric_loss_steinmetz(
                    1.0e6, 0.04, expected_k, row29["alpha"], row29["beta"]
                )
                self.assertLessEqual(_rel_err(result["pv_w_m3"], expected_pv), 1e-12)
                self.assertTrue(any(
                    "implementation temperature bound" in warning
                    and "not vendor-declared" in warning
                    and "not a vendor statement" in warning
                    for warning in result["warnings"]
                ), result["warnings"])
                self.assertFalse(any(
                    "outside the implementation temperature bound" in warning
                    for warning in result["warnings"]
                ))
                model = result["conditions"]["record_temperature_model"]
                self.assertFalse(model["temperature_validity_range_declared"])
                self.assertEqual(model["temperature_bound_c"], {"min": -40.0, "max": 200.0})
                self.assertEqual(
                    model["temperature_bound_source"], "implementation_default_not_vendor_declared"
                )
                self.assertTrue(model["temperature_bound_is_implementation_default"])
                self.assertIn("not a vendor statement", model["temperature_bound_note"])
                temp_detail = result["conditions"]["domain_assessment"]["temperature_c"]["detail"]
                self.assertIn("implementation temperature bound", temp_detail)
                self.assertIn("not a vendor statement", temp_detail)

        extreme_temperatures = (200.0001, 201.0, 500.0, 1000.0, -40.0001, -41.0, -100.0)
        for temperature_c in extreme_temperatures:
            with self.subTest(out_of_bound=temperature_c):
                with self.assertRaises(ValueError) as ctx:
                    steinmetz_loss_density("3F4", 1.0e6, 0.04, temperature_c)
                message = str(ctx.exception)
                self.assertIn("implementation temperature bound", message)
                self.assertIn("[-40, 200] C", message)
                self.assertIn("not a vendor statement", message)

                allowed = steinmetz_loss_density(
                    "3F4", 1.0e6, 0.04, temperature_c, allow_extrapolation=True
                )
                self.assertEqual(allowed["record_id"], "ferroxcube_3f4_row29")
                self.assertTrue(allowed["extrapolation"])
                self.assertEqual(len(allowed["extrapolation_reasons"]), 1)
                self.assertIn(
                    "outside the implementation temperature bound",
                    allowed["extrapolation_reasons"][0],
                )
                self.assertIn("not a vendor statement", allowed["extrapolation_reasons"][0])
                self.assertTrue(any(
                    warning.startswith("extrapolation:")
                    and "outside the implementation temperature bound" in warning
                    for warning in allowed["warnings"]
                ))
                expected_k = _poly_k(row29, temperature_c)
                self.assertLessEqual(_rel_err(allowed["k_si"], expected_k), 1e-12)
                expected_pv = volumetric_loss_steinmetz(
                    1.0e6, 0.04, expected_k, row29["alpha"], row29["beta"]
                )
                self.assertLessEqual(_rel_err(allowed["pv_w_m3"], expected_pv), 1e-12)
                self.assertTrue(allowed["conditions"]["record_temperature_model"]["temperature_bound_is_implementation_default"])
                self.assertEqual(
                    allowed["conditions"]["domain_assessment"]["temperature_c"]["status"],
                    "temperature_out_of_range",
                )
                if temperature_c == 1000.0:
                    self.assertTrue(any(
                        "1000 mW/cm^3" in warning and "not reliable" in warning
                        for warning in allowed["warnings"]
                    ))

        # 3C95 at 1000 C: rejected without allow; with allow it selects row17
        # (only frequency-compatible band) and reports BOTH the undeclared b_max
        # and the temperature bound violation.
        with self.assertRaises(ValueError):
            steinmetz_loss_density("3C95", 100e3, 0.1, 1000.0)
        hot = steinmetz_loss_density(
            "3C95", 100e3, 0.1, 1000.0, allow_extrapolation=True
        )
        self.assertEqual(hot["record_id"], "ferroxcube_3c95_row17")
        self.assertTrue(hot["extrapolation"])
        self.assertEqual(len(hot["extrapolation_reasons"]), 2)
        hot_reasons = " ".join(hot["extrapolation_reasons"])
        self.assertIn("b_max_t is not declared", hot_reasons)
        self.assertIn("implementation temperature bound", hot_reasons)
        expected_k = _poly_k(self.raw_by_id["ferroxcube_3c95_row17"], 1000.0)
        self.assertLessEqual(_rel_err(hot["k_si"], expected_k), 1e-12)

    def test_3c98_overlap_warning_with_explicit_record_id_and_rejection_unchanged(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("3C98", 100e3, 0.1, 100)
        strict_message = str(ctx.exception)
        self.assertIn("b_max_t is not declared", strict_message)
        self.assertIn("overlap", strict_message)
        self.assertIn("ferroxcube_3c98_row26", strict_message)
        self.assertIn("ferroxcube_3c98_row27", strict_message)

        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("3C98", 100e3, 0.1, 100, allow_extrapolation=True)
        ambiguity_message = str(ctx.exception)
        self.assertIn("ambiguous", ambiguity_message)
        self.assertIn("equally compatible records", ambiguity_message)
        self.assertIn("overlapping declared frequency ranges", ambiguity_message)

        for record_id in ("ferroxcube_3c98_row26", "ferroxcube_3c98_row27"):
            with self.subTest(record=record_id):
                result = steinmetz_loss_density(
                    "3C98", 100e3, 0.1, 100, record_id=record_id, allow_extrapolation=True
                )
                self.assertEqual(result["record_id"], record_id)
                # Rejection logic/numeric semantics unchanged: b_max_t is still undeclared.
                self.assertTrue(result["extrapolation"])
                self._assert_pv_matches_row(result, 100e3, 0.1)
                overlap_warnings = [w for w in result["warnings"] if w.startswith("overlap:")]
                self.assertEqual(len(overlap_warnings), 1, result["warnings"])
                self.assertIn("ferroxcube_3c98_row26", overlap_warnings[0])
                self.assertIn("ferroxcube_3c98_row27", overlap_warnings[0])
                self.assertIn("selected explicitly", overlap_warnings[0])
                overlap_cond = result["conditions"]["frequency_overlap"]
                self.assertTrue(overlap_cond["has_overlap"])
                self.assertEqual(
                    overlap_cond["groups"][0]["record_ids"],
                    ["ferroxcube_3c98_row26", "ferroxcube_3c98_row27"],
                )

        hi = steinmetz_loss_density(
            "3C98", 300e3, 0.1, 100,
            record_id="ferroxcube_3c98_row27", allow_extrapolation=True,
        )
        self.assertTrue(any(
            warning.startswith("overlap:") and "ferroxcube_3c98_row28" in warning
            for warning in hi["warnings"]
        ))

        # 250 kHz is inside only row27's band -> no overlap warning.
        mid = steinmetz_loss_density("3C98", 250e3, 0.1, 100, allow_extrapolation=True)
        self.assertEqual(mid["record_id"], "ferroxcube_3c98_row27")
        self.assertFalse(mid["conditions"]["frequency_overlap"]["has_overlap"])
        self.assertFalse(any(w.startswith("overlap:") for w in mid["warnings"]))

        # PC95 selects its row by discrete temperature; no false overlap warning.
        pc = steinmetz_loss_density("PC95", 100e3, 0.1, 100)
        self.assertFalse(pc["conditions"]["frequency_overlap"]["has_overlap"])
        self.assertFalse(any(w.startswith("overlap:") for w in pc["warnings"]))

    def test_3f36_gap_known_boundary_rejection_and_explicit_record(self) -> None:
        gap_cases = (
            (499999.0, "[499999, 500000)"),
            (499999.5, "[499999, 500000)"),
            (799999.0, "[799999, 800000)"),
            (799999.5, "[799999, 800000)"),
        )
        for frequency_hz, gap_text in gap_cases:
            with self.subTest(frequency_hz=frequency_hz):
                with self.assertRaises(ValueError) as ctx:
                    steinmetz_loss_density("3F36", frequency_hz, 0.1, 100)
                strict_message = str(ctx.exception)
                self.assertIn("gap", strict_message)
                self.assertIn(gap_text, strict_message)
                self.assertIn("no record is invented", strict_message)

                with self.assertRaises(ValueError) as ctx:
                    steinmetz_loss_density(
                        "3F36", frequency_hz, 0.1, 100, allow_extrapolation=True
                    )
                ambiguity_message = str(ctx.exception)
                self.assertIn("ambiguous", ambiguity_message)
                self.assertIn("3 equally compatible records", ambiguity_message)
                self.assertIn(gap_text, ambiguity_message)
                for record_id in (
                    "ferroxcube_3f36_row31",
                    "ferroxcube_3f36_row32",
                    "ferroxcube_3f36_row33",
                ):
                    self.assertIn(record_id, ambiguity_message)

        result = steinmetz_loss_density(
            "3F36", 499999.5, 0.1, 100,
            record_id="ferroxcube_3f36_row31", allow_extrapolation=True,
        )
        self.assertEqual(result["record_id"], "ferroxcube_3f36_row31")
        self.assertTrue(result["extrapolation"])
        gap_warnings = [w for w in result["warnings"] if w.startswith("gap:")]
        self.assertEqual(len(gap_warnings), 1, result["warnings"])
        self.assertIn("[499999, 500000)", gap_warnings[0])
        self.assertIn("width 1 Hz", gap_warnings[0])
        self.assertIn("ferroxcube_3f36_row31", gap_warnings[0])
        self.assertIn("ferroxcube_3f36_row32", gap_warnings[0])
        gap_cond = result["conditions"]["frequency_gap"]
        self.assertTrue(gap_cond["in_declared_gap"])
        self.assertEqual(gap_cond["gaps"][0]["gap_hz"], [499999.0, 500000.0])
        self.assertEqual(gap_cond["gaps"][0]["width_hz"], 1.0)
        reasons = " ".join(result["extrapolation_reasons"])
        self.assertIn("outside declared frequency range", reasons)
        self.assertIn("b_max_t is not declared", reasons)
        self._assert_pv_matches_row(result, 499999.5, 0.1)

        hi = steinmetz_loss_density(
            "3F36", 799999.5, 0.1, 100,
            record_id="ferroxcube_3f36_row32", allow_extrapolation=True,
        )
        self.assertEqual(hi["record_id"], "ferroxcube_3f36_row32")
        gap_text = " ".join(w for w in hi["warnings"] if w.startswith("gap:"))
        self.assertIn("[799999, 800000)", gap_text)
        self.assertIn("ferroxcube_3f36_row33", gap_text)

        # At 500 kHz the ordinary band selection (row32) is unchanged; no gap warning.
        inside = steinmetz_loss_density("3F36", 500000.0, 0.1, 100, allow_extrapolation=True)
        self.assertEqual(inside["record_id"], "ferroxcube_3f36_row32")
        self.assertFalse(inside["conditions"]["frequency_gap"]["in_declared_gap"])
        self.assertFalse(any(w.startswith("gap:") for w in inside["warnings"]))
        self.assertTrue(inside["extrapolation"])  # b_max_t still undeclared

    def test_single_point_extension_and_inferred_b_floor_transparency(self) -> None:
        for frequency_hz in (3.0e6, 3000000.5):
            with self.subTest(frequency_hz=frequency_hz):
                result = steinmetz_loss_density("3F4", frequency_hz, 0.05, 100)
                self.assertEqual(result["record_id"], "ferroxcube_3f4_row30")
                self.assertFalse(result["extrapolation"])
                self.assertEqual(result["extrapolation_reasons"], [])
                self._assert_pv_matches_row(result, frequency_hz, 0.05)
                single = [
                    w for w in result["warnings"]
                    if "Single-point / extension frequency segment" in w
                ]
                self.assertEqual(len(single), 1, result["warnings"])
                self.assertIn("[3000000, 3000001) Hz", single[0])
                self.assertIn("1 Hz wide", single[0])
                self.assertIn("broad frequency band", single[0])

        row16 = steinmetz_loss_density("3C94", 400e3, 0.1, 100, allow_extrapolation=True)
        self.assertEqual(row16["record_id"], "ferroxcube_3c94_row16")
        self.assertTrue(row16["extrapolation"])
        self.assertTrue(any(
            "Single-point / extension frequency segment" in w and "[400000, 400001) Hz" in w
            for w in row16["warnings"]
        ))
        row16b = steinmetz_loss_density("3C94", 400000.5, 0.05, 100, allow_extrapolation=True)
        self.assertEqual(row16b["record_id"], "ferroxcube_3c94_row16")
        self._assert_pv_matches_row(row16b, 400000.5, 0.05)

        # 400001 Hz lies outside all 3C94 bands: strict rejection and allow-mode
        # ambiguity are unchanged from before this fix.
        with self.assertRaises(ValueError):
            steinmetz_loss_density("3C94", 400001.0, 0.1, 100)
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("3C94", 400001.0, 0.1, 100, allow_extrapolation=True)
        self.assertIn("ambiguous", str(ctx.exception))

        # 3F4 lower B floor 0 T is inferred, not vendor-declared (b=0 allowed, pv=0).
        zero = steinmetz_loss_density("3F4", 1.0e6, 0.0, 100)
        self.assertEqual(zero["record_id"], "ferroxcube_3f4_row29")
        self.assertEqual(zero["pv_w_m3"], 0.0)
        self.assertFalse(zero["extrapolation"])

        f4 = steinmetz_loss_density("3F4", 1.0e6, 0.04, 100)
        self.assertEqual(f4["conditions"]["record_b_range_t"], {"min": 0.0, "max": 0.05})
        basis = f4["conditions"]["record_b_range_basis"]
        self.assertFalse(basis["min_declared"])
        self.assertTrue(basis["min_inferred"])
        self.assertEqual(basis["min_source"], "inferred_nonnegative_floor_not_vendor_declared")
        self.assertEqual(basis["max_source"], "b_max_t")
        self.assertIn("not vendor-declared", basis["note"])
        detail = f4["conditions"]["domain_assessment"]["b_pk_t"]["detail"]
        self.assertIn("declared upper bound b_max_t=0.05 T", detail)
        self.assertIn("implementation inference", detail)
        self.assertIn("not vendor-declared", detail)
        self.assertTrue(any(
            "lower bound 0 T" in w
            and "implementation inference" in w
            and "not vendor-declared" in w
            for w in f4["warnings"]
        ))

        pc = steinmetz_loss_density("PC95", 100e3, 0.1, 100)
        pc_basis = pc["conditions"]["record_b_range_basis"]
        self.assertTrue(pc_basis["min_declared"])
        self.assertFalse(pc_basis["min_inferred"])
        self.assertEqual(pc_basis["min_source"], "calculation_range_b_t")
        self.assertFalse(any("lower bound 0 T" in w for w in pc["warnings"]))


# ---------------------------------------------------------------------------
# Synthetic dataset (temporary files only)
# ---------------------------------------------------------------------------


class TestSyntheticDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="planarmag_core_materials_cls_")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmpdir = Path(cls._tmp.name)
        cls.records = _synthetic_records()
        cls.path = _write_records(cls.tmpdir, cls.records, "synthetic.jsonl")
        cls.loaded = load_steinmetz_records(cls.path)
        cls.by_id = {row["record_id"]: row for row in cls.loaded}

    def test_all_synthetic_records_validate_and_preserve_fields(self) -> None:
        self.assertEqual(len(self.loaded), 7)
        self.assertEqual(
            [row["record_id"] for row in self.loaded],
            [row["record_id"] for row in self.records],
        )
        self.assertTrue(all(row["verification_status"] == "SECONDARY_VERIFIED" for row in self.loaded))
        self.assertTrue(all(row["notes"].startswith("Synthetic") for row in self.loaded))
        self.assertEqual(len(load_steinmetz_records(self.path, verify_status="SECONDARY_VERIFIED")), 7)

    def test_query_filters_on_synthetic_records(self) -> None:
        def ids(**kwargs: Any) -> list[str]:
            kwargs.setdefault("path", self.path)
            return [row["record_id"] for row in find_steinmetz_records(**kwargs)["matches"]]

        def reasons_for(result: dict[str, Any], record_id: str) -> list[str]:
            items = [
                item["reasons"] for item in result["diagnostics"]["exclusions"]
                if item["record_id"] == record_id
            ]
            self.assertEqual(len(items), 1, (record_id, result["diagnostics"]["exclusions"]))
            return items[0]

        # In-domain conditions at 100 C, 120 kHz, 0.1 T:
        #   SYN-A in closed [100k, 200k], b<=0.2, discrete 100            -> match
        #   SYN-B in range but missing k_SI                                -> excluded with require_k_si=True
        #   SYN-E poly temp, in [50k, 150k), b=0.1<=0.1                    -> match
        #   SYN-F no declared frequency or B range                         -> excluded
        #   SYN-C (90 C), SYN-D (25 C), SYN-G (90 C)                       -> temperature mismatch
        result = find_steinmetz_records(
            path=self.path, temperature_c=100, frequency_hz=120e3, b_pk_t=0.1
        )
        self.assertEqual(sorted(ids(temperature_c=100, frequency_hz=120e3, b_pk_t=0.1)),
                         ["syn_poly", "syn_reported_si"])
        self.assertEqual(result["diagnostics"]["matched_count"], 2)
        excluded = {item["record_id"]: item["reasons"] for item in result["diagnostics"]["exclusions"]}
        self.assertEqual(set(excluded), {
            "syn_missing_k", "syn_derived", "syn_missing_k_reported", "syn_undeclared", "syn_derived_missing_k",
        })
        for missing_id in ("syn_missing_k", "syn_missing_k_reported", "syn_derived_missing_k"):
            self.assertTrue(
                any("k_value_SI_per_m3_Hz_T is missing" in r for r in excluded[missing_id]),
                excluded[missing_id],
            )
        self.assertTrue(any("does not match the record's discrete temp_c=90" in r for r in excluded["syn_derived"]))
        self.assertTrue(any("frequency range is not declared" in r for r in excluded["syn_undeclared"]))

        # Without require_k_si the missing-k records proceed to condition checks.
        no_k_required = find_steinmetz_records(
            path=self.path, temperature_c=100, frequency_hz=120e3, b_pk_t=0.1, require_k_si=False
        )
        self.assertEqual(sorted(row["record_id"] for row in no_k_required["matches"]),
                         ["syn_missing_k", "syn_poly", "syn_reported_si"])
        excluded_no_k = {item["record_id"]: item["reasons"] for item in no_k_required["diagnostics"]["exclusions"]}
        self.assertTrue(any("does not match the record's discrete temp_c=25" in r for r in excluded_no_k["syn_missing_k_reported"]))
        self.assertTrue(any("does not match the record's discrete temp_c=90" in r for r in excluded_no_k["syn_derived"]))
        self.assertTrue(any("frequency range is not declared" in r for r in excluded_no_k["syn_undeclared"]))
        self.assertTrue(any("b_max_t is not declared" in r for r in excluded_no_k["syn_undeclared"]))

        # SYN-F has null f_min/f_max/b_max and no reference point: a condition
        # query must exclude it with an explicit "not declared" reason.
        for condition in ({"frequency_hz": 1e5}, {"b_pk_t": 0.1}):
            with self.subTest(condition=condition):
                res = find_steinmetz_records(path=self.path, material="SYN-F", **condition)
                self.assertEqual(res["matches"], [])
                undeclared = [
                    item for item in res["diagnostics"]["exclusions"]
                    if item["record_id"] == "syn_undeclared"
                ]
                self.assertEqual(len(undeclared), 1)
                reasons = undeclared[0]["reasons"]
                self.assertTrue(any("is not declared" in reason for reason in reasons), reasons)
        # No condition query still returns the record (unfiltered).
        self.assertEqual(ids(material="SYN-F"), ["syn_undeclared"])

        # Closed boundary for SYN-A vs half-open upper bound for SYN-E.
        self.assertEqual(ids(material="SYN-A", frequency_hz=200000.0), ["syn_reported_si"])
        self.assertEqual(ids(material="SYN-A", frequency_hz=200000.001), [])
        self.assertEqual(ids(material="SYN-A", frequency_hz=100000.0), ["syn_reported_si"])
        self.assertEqual(ids(material="SYN-A", frequency_hz=99999.999), [])
        self.assertEqual(ids(material="SYN-A", b_pk_t=0.2), ["syn_reported_si"])
        self.assertEqual(ids(material="SYN-A", b_pk_t=0.200001), [])
        res_over = find_steinmetz_records(path=self.path, material="SYN-A", b_pk_t=0.200001)
        self.assertTrue(any("exceeds declared b_max_t" in reason for reason in reasons_for(res_over, "syn_reported_si")))

        self.assertEqual(ids(material="SYN-E", frequency_hz=149999.999), ["syn_poly"])
        self.assertEqual(ids(material="SYN-E", frequency_hz=150000.0), [])
        res_e = find_steinmetz_records(path=self.path, material="SYN-E", frequency_hz=150000.0)
        poly_exclusion = [
            item for item in res_e["diagnostics"]["exclusions"]
            if item["record_id"] == "syn_poly"
        ]
        self.assertEqual(len(poly_exclusion), 1)
        self.assertTrue(any("outside declared frequency range" in reason for reason in poly_exclusion[0]["reasons"]))

        # SYN-E polynomial temperature matches with warning; discrete SYN-A at 80 C does not.
        poly_t = find_steinmetz_records(path=self.path, material="SYN-E", frequency_hz=50000.0, temperature_c=80.0)
        self.assertEqual([row["record_id"] for row in poly_t["matches"]], ["syn_poly"])
        basis = poly_t["diagnostics"]["match_details"][0]["range_basis"]
        self.assertEqual(basis["temperature_c"]["status"], "temperature_polynomial")
        self.assertEqual(basis["frequency_hz"]["status"], "in_declared_range")
        self.assertEqual(basis["b_pk_t"]["status"], "not_evaluated")
        self.assertTrue(any("temperature_factor" in warning and "no temperature validity range" in warning
                            for warning in poly_t["diagnostics"]["match_details"][0]["warnings"]))
        discrete_t = find_steinmetz_records(path=self.path, material="SYN-A", temperature_c=80.0)
        self.assertEqual(discrete_t["matches"], [])
        self.assertTrue(any("interpolation" in reason for reason in reasons_for(discrete_t, "syn_reported_si")))

        # Reference-point-only record SYN-C: exact reference query matches; anything else does not.
        ref = find_steinmetz_records(
            path=self.path, material="SYN-C", temperature_c=90, frequency_hz=100e3, b_pk_t=0.1
        )
        self.assertEqual([row["record_id"] for row in ref["matches"]], ["syn_derived"])
        ref_basis = ref["diagnostics"]["match_details"][0]["range_basis"]
        self.assertEqual(ref_basis["frequency_hz"]["status"], "reference_point_exact")
        self.assertEqual(ref_basis["b_pk_t"]["status"], "reference_point_exact")
        ref_warnings = ref["diagnostics"]["match_details"][0]["warnings"]
        self.assertTrue(any("not printed by the vendor" in warning for warning in ref_warnings))
        self.assertTrue(any("reference point" in warning for warning in ref_warnings))

        off_f = find_steinmetz_records(path=self.path, material="SYN-C", frequency_hz=200e3)
        self.assertEqual(off_f["matches"], [])
        self.assertTrue(any("reference_f_hz" in reason and "does not equal" in reason
                            for reason in reasons_for(off_f, "syn_derived")))
        off_b = find_steinmetz_records(path=self.path, material="SYN-C", b_pk_t=0.2)
        self.assertEqual(off_b["matches"], [])
        self.assertTrue(any("reference_b_t" in reason and "does not equal" in reason
                            for reason in reasons_for(off_b, "syn_derived")))

    def test_missing_k_si_and_computable_k_calculations(self) -> None:
        # SYN-B: no k_SI and no computable k fields -> clear ValueError.
        with self.assertRaises(ValueError) as ctx:
            steinmetz_loss_density("SYN-B", 120e3, 0.1, 100, path=self.path)
        message = str(ctx.exception)
        self.assertIn("k_value_SI_per_m3_Hz_T", message)
        self.assertIn("no computable k fields", message)
        self.assertIn("syn_missing_k", message)

        # SYN-D: k_SI missing, but k_value_as_reported + units are computable.
        derived_reported = steinmetz_loss_density(
            "SYN-D", 120e3, 0.1, 25, path=self.path
        )
        self.assertEqual(derived_reported["record_id"], "syn_missing_k_reported")
        self.assertEqual(derived_reported["k_source"], "derived_from_k_value_as_reported")
        expected_k = 2.0 * 1000.0 ** (1.0 + 2.5 - 1.5)
        self.assertLessEqual(_rel_err(derived_reported["k_si"], expected_k), 1e-12)
        expected_pv = volumetric_loss_steinmetz(120e3, 0.1, expected_k, 1.5, 2.5)
        self.assertLessEqual(_rel_err(derived_reported["pv_w_m3"], expected_pv), 1e-12)
        self.assertFalse(derived_reported["extrapolation"])
        self.assertTrue(
            any("k_value_SI_per_m3_Hz_T is missing" in warning and "derived" in warning
                for warning in derived_reported["warnings"]),
            derived_reported["warnings"],
        )

        # SYN-C: N87-like derived k from the tool formula, stored in the record.
        derived = steinmetz_loss_density("SYN-C", 100e3, 0.1, 90, path=self.path)
        self.assertEqual(derived["record_id"], "syn_derived")
        self.assertFalse(derived["extrapolation"])
        self.assertEqual(derived["k_source"], "derived_from_vendor_tool_output")
        self.assertLessEqual(_rel_err(derived["k_si"], self.by_id["syn_derived"]["k_value_SI_per_m3_Hz_T"]), 1e-12)
        self.assertLessEqual(_rel_err(derived["pv_w_m3"], 50.0 * 1000.0), 1e-9)
        self.assertTrue(
            any("not printed by the vendor" in warning and "derived" in warning and "reference point" in warning
                for warning in derived["warnings"]),
            derived["warnings"],
        )
        # SYN-C away from its reference point needs explicit extrapolation.
        with self.assertRaises(ValueError):
            steinmetz_loss_density("SYN-C", 80e3, 0.1, 90, path=self.path)
        away = steinmetz_loss_density(
            "SYN-C", 80e3, 0.1, 90, allow_extrapolation=True, path=self.path
        )
        self.assertEqual(away["record_id"], "syn_derived")
        self.assertTrue(away["extrapolation"])
        self.assertTrue(away["extrapolation_reasons"])

        # SYN-G: N87-like record with k_SI missing; computed from derived source k.
        derived_missing = steinmetz_loss_density("SYN-G", 100e3, 0.1, 90, path=self.path)
        self.assertEqual(derived_missing["record_id"], "syn_derived_missing_k")
        self.assertEqual(derived_missing["k_source"], "derived_from_k_value_derived_source_units")
        expected_k = self.by_id["syn_derived"]["k_value_SI_per_m3_Hz_T"]
        self.assertLessEqual(_rel_err(derived_missing["k_si"], expected_k), 1e-12)
        self.assertLessEqual(_rel_err(derived_missing["pv_w_m3"], 50.0 * 1000.0), 1e-9)
        self.assertTrue(
            any("k_value_SI_per_m3_Hz_T is missing" in warning and "k_value_derived_source_units" in warning
                for warning in derived_missing["warnings"]),
            derived_missing["warnings"],
        )
        self.assertTrue(any("not printed by the vendor" in warning for warning in derived_missing["warnings"]))

    def test_polynomial_temperature_and_half_open_bounds_calculation(self) -> None:
        row = self.by_id["syn_poly"]
        tf = row["temperature_factor"]
        expected_factor_80 = tf["ct2"] * 80.0**2 - tf["ct1"] * 80.0 + tf["ct0"]
        expected_k_80 = row["k_value_as_reported"] * expected_factor_80

        result = steinmetz_loss_density("SYN-E", 120e3, 0.08, 80, path=self.path)
        self.assertEqual(result["record_id"], "syn_poly")
        self.assertFalse(result["extrapolation"])
        self.assertEqual(result["extrapolation_reasons"], [])
        self.assertEqual(result["k_source"], "vendor_temperature_polynomial")
        self.assertLessEqual(_rel_err(result["k_si"], expected_k_80), 1e-12)
        self.assertAlmostEqual(result["k_si"], 3.12, delta=1e-12)
        self.assertLessEqual(
            _rel_err(result["pv_w_m3"], volumetric_loss_steinmetz(120e3, 0.08, expected_k_80, 1.6, 2.7)),
            1e-12,
        )
        self.assertTrue(
            any("recomputed at temperature_c=80" in warning and "no temperature validity range" in warning
                for warning in result["warnings"]),
            result["warnings"],
        )
        model = result["conditions"]["record_temperature_model"]
        self.assertEqual(model["type"], "vendor_temperature_polynomial")
        self.assertLessEqual(_rel_err(model["evaluated_factor_at_temperature_c"], expected_factor_80), 1e-12)
        self.assertFalse(model["temperature_validity_range_declared"])
        self.assertEqual(result["conditions"]["record_frequency_range_hz"]["rule"], "[f_min, f_max)")
        self.assertFalse(result["conditions"]["record_frequency_range_hz"]["upper_inclusive"])

        at_100 = steinmetz_loss_density("SYN-E", 120e3, 0.08, 100, path=self.path)
        self.assertFalse(at_100["extrapolation"])
        self.assertLessEqual(_rel_err(at_100["k_si"], 3.0), 1e-12)
        self.assertFalse(any("recomputed at temperature_c" in warning for warning in at_100["warnings"]))
        # Lower frequency boundary is included (half-open upper bound only).
        boundary = steinmetz_loss_density("SYN-E", 50000.0, 0.08, 100, path=self.path)
        self.assertFalse(boundary["extrapolation"])
        self.assertEqual(boundary["record_id"], "syn_poly")

        # Half-open upper frequency bound: 150 kHz is outside -> rejected.
        with self.assertRaises(ValueError):
            steinmetz_loss_density("SYN-E", 150000.0, 0.08, 100, path=self.path)
        over_f = steinmetz_loss_density(
            "SYN-E", 150000.0, 0.08, 100, allow_extrapolation=True, path=self.path
        )
        self.assertEqual(over_f["record_id"], "syn_poly")
        self.assertTrue(over_f["extrapolation"])
        self.assertTrue(any("outside declared frequency range" in reason for reason in over_f["extrapolation_reasons"]))
        self.assertTrue(over_f["warnings"][0].startswith("extrapolation:"))

        # Flux density above the declared b_max_t=0.1.
        with self.assertRaises(ValueError):
            steinmetz_loss_density("SYN-E", 120e3, 0.11, 100, path=self.path)
        over_b = steinmetz_loss_density(
            "SYN-E", 120e3, 0.11, 100, allow_extrapolation=True, path=self.path
        )
        self.assertEqual(over_b["record_id"], "syn_poly")
        self.assertTrue(over_b["extrapolation"])
        self.assertTrue(any("exceeds declared b_max_t=0.1" in reason for reason in over_b["extrapolation_reasons"]))

    def test_default_temperature_bound_on_synthetic_polynomial_row(self) -> None:
        with self.assertRaises(ValueError):
            steinmetz_loss_density("SYN-E", 120e3, 0.08, 201.0, path=self.path)
        with self.assertRaises(ValueError):
            steinmetz_loss_density("SYN-E", 120e3, 0.08, -40.001, path=self.path)
        for boundary in (-40.0, 200.0):
            with self.subTest(boundary=boundary):
                at_boundary = steinmetz_loss_density("SYN-E", 120e3, 0.08, boundary, path=self.path)
                self.assertFalse(at_boundary["extrapolation"])
                self.assertLessEqual(
                    _rel_err(at_boundary["k_si"], _poly_k(self.by_id["syn_poly"], boundary)), 1e-12
                )
        over = steinmetz_loss_density(
            "SYN-E", 120e3, 0.08, 201.0, allow_extrapolation=True, path=self.path
        )
        self.assertTrue(over["extrapolation"])
        self.assertTrue(any(
            "implementation temperature bound" in reason for reason in over["extrapolation_reasons"]
        ))
        self.assertLessEqual(_rel_err(over["k_si"], _poly_k(self.by_id["syn_poly"], 201.0)), 1e-12)
        model = over["conditions"]["record_temperature_model"]
        self.assertEqual(model["temperature_bound_c"], {"min": -40.0, "max": 200.0})
        self.assertEqual(model["temperature_bound_source"], "implementation_default_not_vendor_declared")
        self.assertFalse(model["temperature_validity_range_declared"])
        self.assertTrue(model["temperature_bound_is_implementation_default"])
        self.assertIn("not a vendor statement", model["temperature_bound_note"])

        query = find_steinmetz_records(path=self.path, material="SYN-E", temperature_c=201.0)
        self.assertEqual(query["matches"], [])
        poly_exclusions = [
            item for item in query["diagnostics"]["exclusions"] if item["record_id"] == "syn_poly"
        ]
        self.assertEqual(len(poly_exclusions), 1)
        self.assertTrue(any(
            "outside the implementation temperature bound" in reason
            and "not a vendor statement" in reason
            for reason in poly_exclusions[0]["reasons"]
        ))
        ok = find_steinmetz_records(
            path=self.path, material="SYN-E", temperature_c=200.0, frequency_hz=120e3, b_pk_t=0.08
        )
        self.assertEqual([row["record_id"] for row in ok["matches"]], ["syn_poly"])

    def test_declared_temperature_range_c_is_preferred_and_enforced(self) -> None:
        record = _poly_record("syn_declared_range", "SYN-H", temperature_range_c=[20.0, 120.0])
        path = _write_records(self.tmpdir, [record], "declared_temperature_range.jsonl")
        result = steinmetz_loss_density("SYN-H", 120e3, 0.08, 80.0, path=path)
        self.assertEqual(result["record_id"], "syn_declared_range")
        self.assertFalse(result["extrapolation"])
        self.assertLessEqual(_rel_err(result["k_si"], _poly_k(record, 80.0)), 1e-12)
        model = result["conditions"]["record_temperature_model"]
        self.assertEqual(model["temperature_bound_c"], {"min": 20.0, "max": 120.0})
        self.assertEqual(model["temperature_bound_source"], "record_field:temperature_range_c")
        self.assertTrue(model["temperature_validity_range_declared"])
        self.assertFalse(model["temperature_bound_is_implementation_default"])
        self.assertIn("temperature_range_c", model["temperature_bound_note"])
        self.assertTrue(any(
            "declares temperature_range_c [20, 120] C" in warning for warning in result["warnings"]
        ))
        self.assertFalse(any("implementation temperature bound" in warning for warning in result["warnings"]))

        for boundary in (20.0, 120.0):
            with self.subTest(boundary=boundary):
                at_boundary = steinmetz_loss_density("SYN-H", 120e3, 0.08, boundary, path=path)
                self.assertFalse(at_boundary["extrapolation"])

        # 150 C lies inside the implementation default bound but outside the
        # recorded temperature_range_c [20, 120] C -> must be rejected.
        for out_temp in (19.0, 120.001, 150.0, 201.0):
            with self.subTest(out_temp=out_temp):
                with self.assertRaises(ValueError) as ctx:
                    steinmetz_loss_density("SYN-H", 120e3, 0.08, out_temp, path=path)
                self.assertIn("declared temperature_range_c [20, 120] C", str(ctx.exception))
                allowed = steinmetz_loss_density(
                    "SYN-H", 120e3, 0.08, out_temp, allow_extrapolation=True, path=path
                )
                self.assertTrue(allowed["extrapolation"])
                self.assertTrue(any(
                    "declared temperature_range_c [20, 120] C" in reason
                    for reason in allowed["extrapolation_reasons"]
                ))
                expected_k = _poly_k(record, out_temp)
                self.assertLessEqual(_rel_err(allowed["k_si"], expected_k), 1e-12)
                expected_pv = volumetric_loss_steinmetz(
                    120e3, 0.08, expected_k, record["alpha"], record["beta"]
                )
                self.assertLessEqual(_rel_err(allowed["pv_w_m3"], expected_pv), 1e-12)
                self.assertTrue(any(
                    warning.startswith("extrapolation:") for warning in allowed["warnings"]
                ))

        query = find_steinmetz_records(path=path, material="SYN-H", temperature_c=150.0)
        self.assertEqual(query["matches"], [])
        self.assertTrue(any(
            "declared temperature_range_c [20, 120] C" in reason
            for reason in query["diagnostics"]["exclusions"][0]["reasons"]
        ))
        ok = find_steinmetz_records(
            path=path, material="SYN-H", temperature_c=120.0, frequency_hz=120e3, b_pk_t=0.08
        )
        self.assertEqual([row["record_id"] for row in ok["matches"]], ["syn_declared_range"])

    def test_inline_records_and_exports(self) -> None:
        result = steinmetz_loss_density(
            "SYN-A", 120e3, 0.1, 100, records=self.records
        )
        self.assertEqual(result["record_id"], "syn_reported_si")
        self.assertFalse(result["extrapolation"])
        self.assertEqual(result["k_source"], "vendor_reported_k_SI")
        expected = volumetric_loss_steinmetz(120e3, 0.1, 4.0, 1.5, 2.5)
        self.assertLessEqual(_rel_err(result["pv_w_m3"], expected), 1e-12)
        self.assertIs(exported_load_steinmetz_records, load_steinmetz_records)


if __name__ == "__main__":
    unittest.main()
