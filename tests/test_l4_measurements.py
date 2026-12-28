"""Tests for the V0.1.6 L4 measurement intake / validation / comparison module.

All records are synthetic in-memory or temporary-directory fixtures.  The
tests never write to the project's data directories and never touch the
primary database.  They prove software behaviour only: no L4 measurement
exists in this repository and nothing here makes a model or hardware valid.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from planarmag.core.models import MeasurementResult, SourceKind, ValidationStatus  # noqa: E402
from planarmag.experiments import l4_measurements as l4  # noqa: E402

EXAMPLE_PATH = ROOT / "artifacts" / "workflows" / "l4_measurement_intake_example_v016.json"
DOC_PATH = ROOT / "docs" / "workflows" / "l4_measurement_intake_v016.md"
MARKER = l4.SYNTHETIC_EXAMPLE_MARKER
RAW_BYTES = b"SYNTHETIC_TEST_RAW_BYTES_NOT_A_MEASUREMENT\n"
RAW_SHA = hashlib.sha256(RAW_BYTES).hexdigest()


def _base_coupon(sample_id: str, coupon_class: str = "A_single_foil") -> dict[str, Any]:
    return {
        "sample_id": sample_id,
        "coupon_class": coupon_class,
        "geometry_id": f"SYN-GEOM-{sample_id}",
        "geometry_basis": "as_built",
        "material_id": "SYN-MAT-CU-001",
        "material_name": "synthetic test copper (not real)",
    }


def make_record(quantity: str = "r_dc", **overrides: Any) -> dict[str, Any]:
    """Build a valid synthetic record for one of the four core quantities."""
    measurement_id = overrides.pop("measurement_id", f"SYN-TEST-{quantity.upper().replace('_', '-')}-001")
    sample_id = overrides.pop("sample_id", f"SYN-SAMPLE-{quantity.upper().replace('_', '-')}-001")
    coupon_class = overrides.pop("coupon_class", "A_single_foil" if quantity in {"r_dc", "r_ac"} else (
        "D_transformer" if quantity == "leakage_inductance" else "C_via"
    ))
    record: dict[str, Any] = {
        "schema_version": "0.1.0",
        "record_type": "L4_MEASUREMENT_RECORD_V016",
        "measurement_id": measurement_id,
        "sample_id": sample_id,
        "coupon": _base_coupon(sample_id, coupon_class),
        "uncertainty": {
            "standard_k1_si": 8.0e-6,
            "coverage_factor": 2.0,
            "expanded_si": 1.6e-5,
            "method": "GUM Type A+B",
            "budget_id": "SYN-UB-001",
        },
        "temperature_k": 296.15,
        "conditions": {
            "measurement_type": "dc_4wire",
            "frequency_hz": 0.0,
            "excitation": {
                "kind": "current",
                "level": 0.1,
                "unit": "A_dc",
                "convention": "dc",
                "reversed": True,
            },
            "sop_id": "SYN-SOP-DC-001",
            "humidity_rh": 45.0,
            "repetitions": 5,
            "fixture": "SYN-FIXTURE-A",
        },
        "measured_at": "2026-01-15T09:30:00Z",
        "operator": "SYN-OPERATOR-TEST",
        "instrument": {
            "model": "SYNTHETIC-DMM-MODEL",
            "serial": "SYN-SN-001",
            "cal_due_utc": "2027-06-30",
        },
        "tier": "L4_EXPERIMENT",
        "raw_files": [
            {
                "kind": "instrument_csv",
                "path": "raw/foil_dc.csv",
                "sha256": RAW_SHA,
                "size_bytes": len(RAW_BYTES),
                "description": "synthetic raw file fixture",
            }
        ],
        "verification_status": "UNVERIFIED_L4_IMPORT",
        "provenance": {
            "source_ref": "SYN-TEST-REPORT-001",
            "version": "l4-intake-test",
            "note": "synthetic unit test fixture",
        },
        "notes": "synthetic test record",
    }
    if quantity == "r_dc":
        record.update(
            target_quantity="r_dc",
            value_si=0.00069,
            unit="ohm",
            reported_value=0.69,
            reported_unit="mohm",
            unit_conversion={
                "from_unit": "mohm",
                "to_unit": "ohm",
                "factor": 0.001,
                "provenance": "SI prefix definition 1 mohm = 1e-3 ohm",
            },
        )
    elif quantity == "r_ac":
        record.update(
            target_quantity="r_ac",
            value_si=0.00066,
            unit="ohm",
            reported_value=0.66,
            reported_unit="mohm",
            unit_conversion={
                "from_unit": "mohm",
                "to_unit": "ohm",
                "factor": 0.001,
                "provenance": "SI prefix definition 1 mohm = 1e-3 ohm",
            },
            uncertainty={
                "standard_k1_si": 1.0e-5,
                "coverage_factor": 2.0,
                "expanded_si": 2.0e-5,
                "method": "GUM Type A+B",
                "budget_id": "SYN-UB-002",
            },
            conditions={
                "measurement_type": "ac_impedance",
                "frequency_hz": 100000.0,
                "excitation": {
                    "kind": "current",
                    "level": 0.01,
                    "unit": "A_rms",
                    "convention": "rms",
                    "reversed": False,
                },
                "calibration": {"open": True, "short": True, "load": False, "reference_check": "pass"},
                "sop_id": "SYN-SOP-AC-001",
            },
        )
    elif quantity == "leakage_inductance":
        record.update(
            target_quantity="leakage_inductance",
            value_si=1.5e-6,
            unit="H",
            reported_value=1.5,
            reported_unit="uH",
            unit_conversion={
                "from_unit": "uH",
                "to_unit": "H",
                "factor": 1e-6,
                "provenance": "SI prefix definition 1 uH = 1e-6 H",
            },
            uncertainty={
                "standard_k1_si": 3.0e-8,
                "coverage_factor": 2.0,
                "expanded_si": 6.0e-8,
                "method": "GUM Type A+B",
                "budget_id": "SYN-UB-003",
            },
            conditions={
                "measurement_type": "short_circuit_lcr",
                "frequency_hz": 100000.0,
                "excitation": {
                    "kind": "voltage",
                    "level": 0.5,
                    "unit": "V_rms",
                    "convention": "rms",
                    "reversed": False,
                },
                "calibration": {"open": True, "short": True, "load": False, "reference_check": "pass"},
                "sop_id": "SYN-SOP-LEAK-001",
            },
        )
    elif quantity == "temperature_rise":
        record.update(
            target_quantity="temperature_rise",
            value_si=12.5,
            unit="K",
            reported_value=12.5,
            reported_unit="degC",
            unit_conversion={
                "from_unit": "degC",
                "to_unit": "K",
                "factor": 1.0,
                "provenance": "temperature difference: 1 degC delta = 1 K delta",
            },
            uncertainty={
                "standard_k1_si": 0.8,
                "coverage_factor": 2.0,
                "expanded_si": 1.6,
                "method": "GUM Type A+B",
                "budget_id": "SYN-UB-004",
            },
            conditions={
                "measurement_type": "temperature_rise",
                "frequency_hz": 0.0,
                "excitation": {
                    "kind": "current",
                    "level": 1.0,
                    "unit": "A_dc",
                    "convention": "dc",
                    "reversed": False,
                },
                "sop_id": "SYN-SOP-THERM-001",
                "ambient_temperature_k": 296.15,
            },
        )
    else:
        raise ValueError(f"unsupported test quantity {quantity!r}")
    record.update(overrides)
    return record


def _validate(record: dict[str, Any], **kwargs: Any) -> l4.RecordValidation:
    return l4.validate_l4_record(record, **kwargs)


def _error_text(validation: l4.RecordValidation) -> str:
    return "\n".join(validation.errors).lower()


class TestQuantityUnits(unittest.TestCase):
    def test_quantity_specs_cover_required_quantities_with_si_units(self) -> None:
        self.assertEqual(l4.QUANTITY_SPECS["r_dc"].si_unit, "ohm")
        self.assertEqual(l4.QUANTITY_SPECS["r_ac"].si_unit, "ohm")
        self.assertEqual(l4.QUANTITY_SPECS["leakage_inductance"].si_unit, "H")
        self.assertEqual(l4.QUANTITY_SPECS["temperature_rise"].si_unit, "K")
        for spec in l4.QUANTITY_SPECS.values():
            self.assertEqual(spec.units[spec.si_unit], 1.0)
            self.assertIn(spec.si_unit, l4.SI_UNITS)

    def test_convert_to_si_supported_units(self) -> None:
        self.assertTrue(math.isclose(l4.convert_to_si("r_dc", 0.69, "mohm"), 0.00069))
        self.assertTrue(math.isclose(l4.convert_to_si("r_ac", 660.0, "uohm"), 0.00066))
        self.assertTrue(math.isclose(l4.convert_to_si("r_dc", 0.00069, "kohm"), 0.69))
        self.assertTrue(math.isclose(l4.convert_to_si("leakage_inductance", 1.5, "uH"), 1.5e-6))
        self.assertTrue(math.isclose(l4.convert_to_si("leakage_inductance", 1500.0, "nH"), 1.5e-6))
        self.assertTrue(math.isclose(l4.convert_to_si("leakage_inductance", 1.5, "mH"), 1.5e-3))
        self.assertTrue(math.isclose(l4.convert_to_si("temperature_rise", 12.5, "K"), 12.5))
        self.assertTrue(math.isclose(l4.convert_to_si("temperature_rise", 12.5, "degC"), 12.5))
        self.assertTrue(math.isclose(l4.convert_to_si("r_ac_over_r_dc", 192.05, "%"), 1.9205))
        self.assertTrue(math.isclose(l4.convert_to_si("thermal_resistance", 261.0, "K/W"), 261.0))

    def test_convert_to_si_rejects_bad_inputs(self) -> None:
        for args in [
            ("unknown_quantity", 1.0, "ohm"),
            ("r_dc", 1.0, "H"),
            ("r_dc", 1.0, "furlong"),
            ("r_dc", float("nan"), "ohm"),
            ("r_dc", float("inf"), "ohm"),
            ("r_dc", True, "ohm"),
            ("r_dc", -1.0, "mohm"),
        ]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    l4.convert_to_si(*args)


class TestValidRecords(unittest.TestCase):
    def test_valid_records_for_core_quantities_pass_schema(self) -> None:
        for quantity in ("r_dc", "r_ac", "leakage_inductance", "temperature_rise"):
            with self.subTest(quantity=quantity):
                validation = _validate(make_record(quantity))
                self.assertTrue(validation.ok, validation.errors)
                self.assertEqual(validation.errors, [])
                self.assertIsNotNone(validation.record)
                assert validation.record is not None
                self.assertEqual(validation.record.target_quantity, quantity)
                self.assertEqual(validation.record.tier, "L4_EXPERIMENT")
                self.assertEqual(validation.record.verification_status, "UNVERIFIED_L4_IMPORT")

    def test_to_measurement_result_reuses_core_protocol_without_auto_validation(self) -> None:
        record = l4.L4MeasurementRecord.model_validate(make_record("r_ac"))
        result = record.to_measurement_result()
        self.assertIsInstance(result, MeasurementResult)
        self.assertEqual(result.measurement_id, record.measurement_id)
        self.assertEqual(result.sample_id, record.sample_id)
        self.assertEqual(result.geometry_id, record.coupon.geometry_id)
        self.assertEqual(result.values, {"r_ac": 0.00066})
        self.assertEqual(result.units, {"r_ac": "ohm"})
        self.assertEqual(result.uncertainties, {"r_ac": 1.0e-5})
        self.assertEqual(len(result.raw_artifacts), 1)
        self.assertEqual(result.raw_artifacts[0].sha256, RAW_SHA)
        self.assertEqual(result.raw_artifacts[0].path, "raw/foil_dc.csv")
        self.assertEqual(result.provenance.source_kind, SourceKind.MEASUREMENT)
        self.assertEqual(result.provenance.validation_status, ValidationStatus.UNVALIDATED)
        self.assertIn("UNVERIFIED_L4_IMPORT", result.provenance.note or "")
        self.assertEqual(result.conditions["tier"], "L4_EXPERIMENT")
        self.assertEqual(result.conditions["verification_status"], "UNVERIFIED_L4_IMPORT")
        self.assertEqual(result.conditions["temperature_k"], 296.15)
        self.assertEqual(result.conditions["l4_intake"]["target_quantity"], "r_ac")
        roundtrip = MeasurementResult.model_validate(result.model_dump(mode="json"))
        self.assertEqual(roundtrip.values, result.values)

    def test_verification_status_defaults_to_unverified_import(self) -> None:
        raw = make_record("r_dc")
        raw.pop("verification_status")
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)
        assert validation.record is not None
        self.assertEqual(validation.record.verification_status, "UNVERIFIED_L4_IMPORT")

    def test_record_without_reported_fields_accepts_si_only(self) -> None:
        raw = make_record("r_dc")
        raw.pop("reported_value")
        raw.pop("reported_unit")
        raw.pop("unit_conversion")
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)

    def test_nominal_geometry_basis_is_accepted_with_warning(self) -> None:
        raw = make_record("r_dc")
        raw["coupon"]["geometry_basis"] = "nominal"
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)
        self.assertTrue(any("nominal" in w for w in validation.warnings), validation.warnings)

    def test_temperature_rise_zero_is_allowed(self) -> None:
        raw = make_record("temperature_rise")
        raw["value_si"] = 0.0
        raw["reported_value"] = 0.0
        raw["uncertainty"]["standard_k1_si"] = 0.1
        raw["uncertainty"]["expanded_si"] = 0.2
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)


class TestSchemaRejections(unittest.TestCase):
    def _assert_rejected(self, raw: Any, needle: str = "") -> l4.RecordValidation:
        validation = _validate(raw)
        self.assertFalse(validation.ok, f"expected rejection, got ok: {raw}")
        text = _error_text(validation)
        if needle:
            self.assertIn(needle.lower(), text)
        return validation

    def test_missing_required_fields_are_rejected(self) -> None:
        for field_name in (
            "measurement_id",
            "sample_id",
            "coupon",
            "target_quantity",
            "value_si",
            "unit",
            "uncertainty",
            "temperature_k",
            "conditions",
            "measured_at",
            "operator",
            "instrument",
            "tier",
            "raw_files",
        ):
            with self.subTest(missing=field_name):
                raw = make_record("r_dc")
                raw.pop(field_name)
                self._assert_rejected(raw, field_name)

    def test_empty_required_subfields_are_rejected(self) -> None:
        cases = {
            "empty operator": {"operator": "   "},
            "empty measurement_id": {"measurement_id": ""},
            "bad measurement_id characters": {"measurement_id": "meas id with spaces"},
            "empty raw_files": {"raw_files": []},
            "empty coupon geometry": {"coupon": {**_base_coupon("SYN-SAMPLE-R-DC-001"), "geometry_id": ""}},
            "empty material": {"coupon": {**_base_coupon("SYN-SAMPLE-R-DC-001"), "material_id": ""}},
            "missing instrument serial": {"instrument": {"model": "M", "cal_due_utc": "2027-06-30"}},
            "missing instrument model": {"instrument": {"serial": "S", "cal_due_utc": "2027-06-30"}},
            "missing uncertainty budget": {
                "uncertainty": {"standard_k1_si": 8e-6, "coverage_factor": 2.0, "method": "GUM"}
            },
            "missing uncertainty method": {
                "uncertainty": {"standard_k1_si": 8e-6, "coverage_factor": 2.0, "budget_id": "B"}
            },
            "missing coverage factor": {"uncertainty": {"standard_k1_si": 8e-6, "method": "GUM", "budget_id": "B"}},
        }
        for name, patch in cases.items():
            with self.subTest(case=name):
                raw = make_record("r_dc")
                raw.update(patch)
                self._assert_rejected(raw)

    def test_tier_must_be_l4(self) -> None:
        for tier in ("L2_FEMM_2D", "L3_MAXWELL_3D", "L1_DOWELL", "L0_THEORY", "l4_experiment", ""):
            with self.subTest(tier=tier):
                raw = make_record("r_dc")
                raw["tier"] = tier
                self._assert_rejected(raw, "tier")

    def test_unknown_extra_fields_are_rejected(self) -> None:
        raw = make_record("r_dc")
        raw["unexpected_field"] = 1
        self._assert_rejected(raw, "extra")
        raw = make_record("r_dc")
        raw["conditions"]["frequncy_hz"] = 1000.0
        self._assert_rejected(raw, "extra")
        raw = make_record("r_dc")
        raw["conditions"]["temperature_k"] = 296.15  # temperature is top-level in v016
        self._assert_rejected(raw, "extra")

    def test_non_si_unit_or_wrong_unit_is_rejected(self) -> None:
        cases = {
            "mohm as top-level unit": {"value_si": 0.00069, "unit": "mohm", "reported_value": None, "reported_unit": None, "unit_conversion": None},
            "wrong dimension H": {"unit": "H", "reported_value": None, "reported_unit": None, "unit_conversion": None},
            "wrong dimension K": {"unit": "K", "reported_value": None, "reported_unit": None, "unit_conversion": None},
            "dimensionless 1": {"unit": "1", "reported_value": None, "reported_unit": None, "unit_conversion": None},
        }
        for name, patch in cases.items():
            with self.subTest(case=name):
                raw = make_record("r_dc")
                raw.update(patch)
                self._assert_rejected(raw, "unit")

    def test_non_si_reported_unit_requires_explicit_conversion_provenance(self) -> None:
        raw = make_record("r_dc")
        raw.pop("unit_conversion")
        self._assert_rejected(raw, "unit_conversion")
        raw = make_record("r_dc")
        raw["unit_conversion"]["provenance"] = ""
        self._assert_rejected(raw, "provenance")
        raw = make_record("r_dc")
        raw["unit_conversion"]["factor"] = 0.01
        self._assert_rejected(raw, "factor")
        raw = make_record("r_dc")
        raw["unit_conversion"]["from_unit"] = "uohm"
        self._assert_rejected(raw, "from_unit")
        raw = make_record("r_dc")
        raw["unit_conversion"]["to_unit"] = "mohm"
        self._assert_rejected(raw, "to_unit")

    def test_reported_value_must_agree_with_si_value(self) -> None:
        raw = make_record("r_dc")
        raw["value_si"] = 0.0007
        self._assert_rejected(raw, "inconsistent")
        raw = make_record("r_dc")
        raw["reported_unit"] = "uohm"  # 0.69 uohm != 0.00069 ohm
        raw["unit_conversion"]["from_unit"] = "uohm"
        self._assert_rejected(raw, "inconsistent")

    def test_reported_value_and_unit_must_be_paired(self) -> None:
        raw = make_record("r_dc")
        raw["reported_unit"] = None
        raw["unit_conversion"] = None
        self._assert_rejected(raw, "together")
        raw = make_record("r_dc")
        raw["reported_value"] = None
        raw["reported_unit"] = None
        self._assert_rejected(raw, "unit_conversion requires")

    def test_unreasonable_reported_units_rejected(self) -> None:
        for unit in ("furlong", "V", "K", "mohm/s"):
            with self.subTest(unit=unit):
                raw = make_record("r_dc")
                raw["reported_unit"] = unit
                raw["unit_conversion"] = {
                    "from_unit": unit,
                    "to_unit": "ohm",
                    "factor": 1.0,
                    "provenance": "bogus",
                }
                self._assert_rejected(raw, "reported_unit")

    def test_si_reported_unit_with_optional_conversion_is_checked(self) -> None:
        raw = make_record("r_dc")
        raw.update(
            reported_value=0.00069,
            reported_unit="ohm",
            unit_conversion={"from_unit": "ohm", "to_unit": "ohm", "factor": 1.0, "provenance": "identity"},
        )
        self.assertTrue(_validate(raw).ok)
        raw["unit_conversion"]["factor"] = 0.001
        self._assert_rejected(raw, "factor")

    def test_nan_and_infinity_rejected_even_in_memory(self) -> None:
        paths = [
            ("value_si", lambda r: r.__setitem__("value_si", float("nan"))),
            ("value_si inf", lambda r: r.__setitem__("value_si", float("inf"))),
            ("reported_value", lambda r: r.__setitem__("reported_value", float("-inf"))),
            ("temperature_k", lambda r: r.__setitem__("temperature_k", float("nan"))),
            ("uncertainty", lambda r: r["uncertainty"].__setitem__("standard_k1_si", float("nan"))),
            ("frequency", lambda r: r["conditions"].__setitem__("frequency_hz", float("inf"))),
            ("excitation", lambda r: r["conditions"]["excitation"].__setitem__("level", float("nan"))),
            ("ambient temperature", lambda r: r["conditions"].__setitem__("ambient_temperature_k", float("nan"))),
        ]
        for name, mutate in paths:
            with self.subTest(case=name):
                raw = make_record("r_dc")
                mutate(raw)
                validation = self._assert_rejected(raw)
                self.assertIn("finite", _error_text(validation))
        raw = make_record("r_dc")
        raw["value_si"] = "0.00069"
        self._assert_rejected(raw, "finite")

    def test_non_finite_json_tokens_rejected_at_parse_time(self) -> None:
        valid_text = json.dumps(make_record("r_dc"))
        for token in ("NaN", "Infinity", "-Infinity"):
            bad_text = valid_text.replace("0.00069", token, 1)
            with self.subTest(token=token):
                result = l4.parse_l4_text(bad_text, fmt="json")
                self.assertFalse(result.ok)
                self.assertEqual(result.records, [])
                self.assertTrue(any("invalid JSON" in e for e in result.batch_errors), result.batch_errors)

    def test_duplicate_json_keys_rejected(self) -> None:
        text = json.dumps(make_record("r_dc"))
        dup = text.replace('"tier": "L4_EXPERIMENT"', '"tier": "L4_EXPERIMENT", "tier": "L4_EXPERIMENT"', 1)
        self.assertNotEqual(text, dup)
        result = l4.parse_l4_text(dup, fmt="json")
        self.assertFalse(result.ok)
        self.assertTrue(any("duplicate JSON key" in e for e in result.batch_errors), result.batch_errors)

    def test_negative_or_zero_resistance_rejected(self) -> None:
        for quantity in ("r_dc", "r_ac"):
            with self.subTest(quantity=quantity, value="negative"):
                raw = make_record(quantity)
                raw["value_si"] = -0.00069
                raw["reported_value"] = -0.69
                self._assert_rejected(raw, "positive")
            with self.subTest(quantity=quantity, value="zero"):
                raw = make_record(quantity)
                raw["value_si"] = 0.0
                raw["reported_value"] = 0.0
                self._assert_rejected(raw, "positive")

    def test_negative_leakage_inductance_rejected(self) -> None:
        raw = make_record("leakage_inductance")
        raw["value_si"] = -1.5e-6
        raw["reported_value"] = -1.5
        self._assert_rejected(raw, "positive")
        raw = make_record("leakage_inductance")
        raw["value_si"] = 0.0
        raw["reported_value"] = 0.0
        self._assert_rejected(raw, "positive")

    def test_negative_temperature_rise_rejected(self) -> None:
        raw = make_record("temperature_rise")
        raw["value_si"] = -1.0
        raw["reported_value"] = -1.0
        self._assert_rejected(raw, "non-negative")

    def test_uncertainty_rules(self) -> None:
        # negative k=1 uncertainty
        raw = make_record("r_dc")
        raw["uncertainty"]["standard_k1_si"] = -1e-6
        self._assert_rejected(raw, "greater than or equal to 0")
        # k=1 uncertainty not smaller than the value (< 100 % relative)
        raw = make_record("r_dc")
        raw["uncertainty"]["standard_k1_si"] = 0.00069
        raw["uncertainty"]["expanded_si"] = 0.00138
        self._assert_rejected(raw, "100%")
        raw = make_record("r_dc")
        raw["uncertainty"]["standard_k1_si"] = 0.001
        raw["uncertainty"]["expanded_si"] = 0.002
        self._assert_rejected(raw, "100%")
        # expanded uncertainty inconsistent with k * u1
        raw = make_record("r_dc")
        raw["uncertainty"]["expanded_si"] = 9.0e-5
        self._assert_rejected(raw, "expanded_si")
        # coverage factor out of plausible range
        for k in (0.5, 0.99, 10.5):
            raw = make_record("r_dc")
            raw["uncertainty"]["coverage_factor"] = k
            raw["uncertainty"].pop("expanded_si")
            self._assert_rejected(raw, "coverage_factor")
        # zero uncertainty passes but warns
        raw = make_record("r_dc")
        raw["uncertainty"]["standard_k1_si"] = 0.0
        raw["uncertainty"]["expanded_si"] = 0.0
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)
        self.assertTrue(any("no uncertainty budget" in w.lower() for w in validation.warnings), validation.warnings)

    def test_temperature_rules(self) -> None:
        for temp in (-5.0, 0.0, 20.0, 50.0, 600.0):
            with self.subTest(temp=temp):
                raw = make_record("r_dc")
                raw["temperature_k"] = temp
                self._assert_rejected(raw, "temperature_k")
        raw = make_record("r_dc")
        raw["conditions"]["ambient_temperature_k"] = 10.0
        self._assert_rejected(raw, "ambient_temperature_k")
        raw = make_record("r_dc")
        raw["conditions"]["humidity_rh"] = 120.0
        self._assert_rejected(raw, "humidity_rh")

    def test_condition_frequency_measurement_type_and_excitation_rules(self) -> None:
        # DC quantity with AC frequency
        raw = make_record("r_dc")
        raw["conditions"]["frequency_hz"] = 100000.0
        raw["conditions"]["excitation"].update(convention="rms", unit="A_rms")
        self._assert_rejected(raw, "0.0")
        # AC quantity with DC frequency
        raw = make_record("r_ac")
        raw["conditions"]["frequency_hz"] = 0.0
        raw["conditions"]["excitation"].update(convention="dc", unit="A_dc")
        self._assert_rejected(raw, "> 0")
        # measurement_type mismatch
        raw = make_record("r_dc")
        raw["conditions"]["measurement_type"] = "ac_impedance"
        self._assert_rejected(raw, "measurement_type")
        raw = make_record("leakage_inductance")
        raw["conditions"]["measurement_type"] = "open_circuit_lcr"
        self._assert_rejected(raw, "measurement_type")
        # excitation unit inconsistent with kind/convention
        raw = make_record("r_dc")
        raw["conditions"]["excitation"]["unit"] = "V_dc"
        self._assert_rejected(raw, "excitation.unit")
        # convention dc with frequency > 0
        raw = make_record("r_ac")
        raw["conditions"]["excitation"].update(convention="dc", unit="A_dc")
        self._assert_rejected(raw, "convention")
        # convention rms with frequency 0
        raw = make_record("r_dc")
        raw["conditions"]["excitation"].update(convention="rms", unit="A_rms")
        self._assert_rejected(raw, "convention")
        # excitation level must be > 0
        raw = make_record("r_dc")
        raw["conditions"]["excitation"]["level"] = 0.0
        self._assert_rejected(raw, "level")
        # unknown excitation kind / convention
        raw = make_record("r_dc")
        raw["conditions"]["excitation"]["kind"] = "power"
        self._assert_rejected(raw)

    def test_boolean_flags_must_be_json_booleans_and_huge_numbers_rejected(self) -> None:
        for value in (1, 0, "true", None):
            with self.subTest(field="reversed", value=value):
                raw = make_record("r_dc")
                raw["conditions"]["excitation"]["reversed"] = value
                self._assert_rejected(raw, "reversed")
        for value in (1, "true", 0):
            with self.subTest(field="calibration.open", value=value):
                raw = make_record("r_ac")
                raw["conditions"]["calibration"]["open"] = value
                self._assert_rejected(raw, "calibration")
        raw = make_record("r_dc")
        raw["value_si"] = 10**400
        self._assert_rejected(raw, "float range")
        with self.assertRaises(ValueError):
            l4.convert_to_si("r_dc", 10**400, "ohm")

    def test_calibration_and_reversal_gaps_are_warnings_not_errors(self) -> None:
        raw = make_record("r_ac")
        raw["conditions"]["calibration"] = {"open": False, "short": True, "reference_check": "pending"}
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)
        joined = " ".join(validation.warnings).lower()
        self.assertIn("open/short", joined)
        self.assertIn("reference_check", joined)
        raw = make_record("r_ac")
        raw["conditions"].pop("calibration")
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)
        self.assertTrue(any("calibration block missing" in w.lower() for w in validation.warnings))
        raw = make_record("r_dc")
        raw["conditions"]["excitation"]["reversed"] = False
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)
        self.assertTrue(any("reversed" in w for w in validation.warnings))

    def test_coupon_tie_and_geometry_material_validation(self) -> None:
        raw = make_record("r_dc")
        raw["coupon"]["sample_id"] = "SYN-OTHER-SAMPLE"
        self._assert_rejected(raw, "coupon.sample_id")
        raw = make_record("r_dc")
        raw["coupon"]["coupon_class"] = "E_unknown"
        self._assert_rejected(raw, "coupon_class")
        raw = make_record("r_dc")
        raw["coupon"]["geometry_basis"] = "estimated"
        self._assert_rejected(raw, "geometry_basis")
        raw = make_record("r_dc")
        raw.pop("coupon")
        raw["geometry_id"] = "SYN-GEOM-001"  # not allowed at top level
        self._assert_rejected(raw, "geometry_id")

    def test_measured_at_requires_timezone_and_iso_format(self) -> None:
        for bad in ("2026-01-15T09:30:00", "2026-01-15", "15/01/2026 09:30", "not-a-date", " 2026-01-15T09:30:00Z"):
            with self.subTest(bad=bad):
                raw = make_record("r_dc")
                raw["measured_at"] = bad
                self._assert_rejected(raw, "measured_at")
        raw = make_record("r_dc")
        raw["measured_at"] = "2026-01-15T17:30:00+08:00"
        self.assertTrue(_validate(raw).ok)

    def test_instrument_calibration_expiry_and_date_format(self) -> None:
        raw = make_record("r_dc")
        raw["instrument"]["cal_due_utc"] = "2026-01-14"
        self._assert_rejected(raw, "expired")
        raw = make_record("r_dc")
        raw["instrument"]["cal_due_utc"] = "2026-01-15"  # same day as measurement is allowed
        self.assertTrue(_validate(raw).ok)
        raw = make_record("r_dc")
        raw["instrument"]["cal_due_utc"] = "2026/06/30"
        self._assert_rejected(raw, "cal_due_utc")
        raw = make_record("r_dc")
        raw["instrument"]["cal_due_utc"] = "2026-02-30"
        self._assert_rejected(raw, "cal_due_utc")

    def test_verification_status_cannot_self_declare_verified(self) -> None:
        for status in (
            "VERIFIED",
            "VALIDATED",
            "VALIDATED_INTERNAL",
            "VALIDATED_EXTERNAL",
            "REVIEWED",
            "UNVALIDATED",
            "REJECTED",
            "verified",
            "UNVERIFIED",
            "",
        ):
            with self.subTest(status=status):
                raw = make_record("r_dc")
                raw["verification_status"] = status
                validation = self._assert_rejected(raw, "verification_status")
                self.assertIn("unverified_l4_import", _error_text(validation))
        raw = make_record("r_dc")
        raw["verification_status"] = None
        self._assert_rejected(raw, "verification_status")


class TestRawFiles(unittest.TestCase):
    def _assert_rejected(self, raw: Any, needle: str = "") -> l4.RecordValidation:
        validation = _validate(raw)
        self.assertFalse(validation.ok, "expected rejection")
        if needle:
            self.assertIn(needle.lower(), _error_text(validation))
        return validation

    def test_sha256_format_and_placeholder_rejected(self) -> None:
        for bad in (
            "abc",
            "a" * 63,
            "a" * 65,
            "A" * 64,
            "g" * 64,
            "0" * 64,
            "f" * 64,
            "not-a-hash",
            "",
            None,
        ):
            with self.subTest(sha=bad):
                raw = make_record("r_dc")
                raw["raw_files"][0]["sha256"] = bad
                self._assert_rejected(raw, "sha256")

    def test_absolute_and_placeholder_raw_paths_rejected(self) -> None:
        bad_paths = [
            "C:\\Users\\alice\\raw\\foil.csv",
            "c:/Users/alice/raw/foil.csv",
            "C:raw/foil.csv",
            "/home/alice/raw/foil.csv",
            "/raw/foil.csv",
            "\\\\server\\share\\raw\\foil.csv",
            "file:///C:/raw/foil.csv",
            "~/raw/foil.csv",
            "../outside/raw.csv",
            "raw/../outside.csv",
            "raw/./foil.csv",
            "raw//foil.csv",
            "raw/foil/",
            "<L4_ARCHIVE>/raw/foil.csv",
            "$TEMP/raw/foil.csv",
            "raw/foil.csv\x00",
            " raw/foil.csv",
            "raw/foil.csv ",
            "",
        ]
        for path in bad_paths:
            with self.subTest(path=path):
                raw = make_record("r_dc")
                raw["raw_files"][0]["path"] = path
                self._assert_rejected(raw, "raw_files")

    def test_relative_path_is_normalized(self) -> None:
        raw = make_record("r_dc")
        raw["raw_files"][0]["path"] = "raw\\sub\\foil_dc.csv"
        validation = _validate(raw)
        self.assertTrue(validation.ok, validation.errors)
        assert validation.record is not None
        self.assertEqual(validation.record.raw_files[0].path, "raw/sub/foil_dc.csv")

    def test_host_paths_in_free_text_and_provenance_rejected(self) -> None:
        for field, value in [
            ("notes", "raw data copied from C:\\Users\\alice\\Desktop\\l4.csv"),
            ("notes", "see /home/alice/l4/raw.csv"),
            ("notes", "mounted at file:///mnt/share/raw.csv"),
            ("notes", "network path \\\\labnas\\l4\\raw.csv"),
            ("operator", "D:\\lab\\operator.csv"),
        ]:
            with self.subTest(field=field, value=value):
                raw = make_record("r_dc")
                raw[field] = value
                self._assert_rejected(raw, "absolute host path")
        raw = make_record("r_dc")
        raw["provenance"]["source_ref"] = "C:/Users/alice/report.pdf"
        self._assert_rejected(raw, "absolute host path")

    def test_duplicate_raw_paths_rejected(self) -> None:
        raw = make_record("r_dc")
        raw["raw_files"].append(copy.deepcopy(raw["raw_files"][0]))
        self._assert_rejected(raw, "unique")

    def test_raw_file_size_bytes_validation(self) -> None:
        raw = make_record("r_dc")
        raw["raw_files"][0]["size_bytes"] = -1
        self._assert_rejected(raw, "size_bytes")
        raw = make_record("r_dc")
        raw["raw_files"][0]["size_bytes"] = True
        self._assert_rejected(raw, "size_bytes")

    def test_raw_file_kind_must_be_whitelisted(self) -> None:
        raw = make_record("r_dc")
        raw["raw_files"][0]["kind"] = "usb_dump"
        self._assert_rejected(raw, "kind")

    def test_hash_verified_when_archive_file_exists(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l4_raw_ok_") as tmp:
            target = Path(tmp) / "raw" / "foil_dc.csv"
            target.parent.mkdir(parents=True)
            target.write_bytes(RAW_BYTES)
            validation = _validate(make_record("r_dc"), archive_root=tmp)
            self.assertTrue(validation.ok, validation.errors)
            self.assertEqual(len(validation.raw_file_checks), 1)
            check = validation.raw_file_checks[0]
            self.assertEqual(check.status, "HASH_VERIFIED")
            self.assertEqual(check.sha256_actual, RAW_SHA)
            self.assertEqual(check.size_bytes_actual, len(RAW_BYTES))
            self.assertFalse(any("SHA-256" in w for w in validation.warnings), validation.warnings)

    def test_tampered_file_hash_mismatch_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l4_raw_bad_") as tmp:
            target = Path(tmp) / "raw" / "foil_dc.csv"
            target.parent.mkdir(parents=True)
            target.write_bytes(RAW_BYTES + b"tampered")
            validation = _validate(make_record("r_dc"), archive_root=tmp)
            self.assertFalse(validation.ok)
            self.assertIn("sha-256 mismatch", _error_text(validation))
            self.assertEqual(validation.raw_file_checks[0].status, "HASH_MISMATCH")

    def test_size_mismatch_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l4_raw_size_") as tmp:
            target = Path(tmp) / "raw" / "foil_dc.csv"
            target.parent.mkdir(parents=True)
            target.write_bytes(RAW_BYTES)
            raw = make_record("r_dc")
            raw["raw_files"][0]["size_bytes"] = len(RAW_BYTES) + 1
            validation = _validate(raw, archive_root=tmp)
            self.assertFalse(validation.ok)
            self.assertIn("size_bytes mismatch", _error_text(validation))

    def test_missing_file_is_warning_or_error_in_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l4_raw_missing_") as tmp:
            validation = _validate(make_record("r_dc"), archive_root=tmp)
            self.assertTrue(validation.ok, validation.errors)
            self.assertEqual(validation.raw_file_checks[0].status, "FILE_ABSENT")
            self.assertTrue(any("file absent" in w.lower() for w in validation.warnings), validation.warnings)
            strict = _validate(make_record("r_dc"), archive_root=tmp, require_raw_files_present=True)
            self.assertFalse(strict.ok)
            self.assertIn("file absent", _error_text(strict))

    def test_no_archive_root_warns_hash_unverified(self) -> None:
        validation = _validate(make_record("r_dc"))
        self.assertTrue(validation.ok, validation.errors)
        self.assertEqual(validation.raw_file_checks[0].status, "ARCHIVE_ROOT_NOT_PROVIDED")
        self.assertTrue(any("not verified" in w.lower() for w in validation.warnings), validation.warnings)

    def test_directory_entry_is_not_a_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l4_raw_dir_") as tmp:
            (Path(tmp) / "raw" / "foil_dc.csv").mkdir(parents=True)
            validation = _validate(make_record("r_dc"), archive_root=tmp)
            self.assertFalse(validation.ok)
            self.assertIn("not a regular file", _error_text(validation))

    def test_synthetic_data_class_rejected_by_default(self) -> None:
        raw = make_record("r_dc")
        raw["data_class"] = MARKER
        validation = _validate(raw)
        self.assertFalse(validation.ok)
        self.assertIn("synthetic example", _error_text(validation))
        allowed = _validate(raw, allow_synthetic_example=True)
        self.assertTrue(allowed.ok, allowed.errors)
        assert allowed.record is not None
        self.assertEqual(allowed.record.data_class, MARKER)


class TestBatchLoading(unittest.TestCase):
    def test_json_single_record_and_batch_container(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l4_batch_") as tmp:
            root = Path(tmp)
            (root / "raw").mkdir()
            (root / "raw" / "foil_dc.csv").write_bytes(RAW_BYTES)
            raw = make_record("r_dc")
            single = root / "single.json"
            single.write_text(json.dumps(raw), encoding="utf-8")
            result = l4.load_l4_records(single, archive_root=root)
            self.assertTrue(result.ok, result.summary())
            self.assertEqual(len(result.records), 1)
            self.assertEqual(result.records[0].measurement_id, raw["measurement_id"])
            json.dumps(result.summary())  # summary must be JSON serializable

            batch = root / "batch.json"
            batch.write_text(
                json.dumps({"batch_type": l4.L4_BATCH_TYPE, "records": [raw]}),
                encoding="utf-8",
            )
            batch_result = l4.load_l4_records(batch, archive_root=root)
            self.assertTrue(batch_result.ok, batch_result.summary())

    def test_jsonl_loads_multiple_records_and_ignores_blank_lines(self) -> None:
        raw1 = make_record("r_dc", measurement_id="SYN-TEST-BATCH-001")
        raw2 = make_record("r_ac", measurement_id="SYN-TEST-BATCH-002", sample_id="SYN-TEST-BATCH-S2")
        with tempfile.TemporaryDirectory(prefix="l4_jsonl_") as tmp:
            root = Path(tmp)
            (root / "raw").mkdir()
            (root / "raw" / "foil_dc.csv").write_bytes(RAW_BYTES)
            path = root / "records.jsonl"
            path.write_text(
                "\n" + json.dumps(raw1) + "\n\n" + json.dumps(raw2) + "\n",
                encoding="utf-8",
            )
            result = l4.load_l4_records(path, archive_root=root)
            self.assertTrue(result.ok, result.summary())
            self.assertEqual(len(result.records), 2)
            self.assertEqual([r.target_quantity for r in result.records], ["r_dc", "r_ac"])
            self.assertEqual(result.error_count, 0)

    def test_jsonl_duplicate_measurement_id_is_batch_error(self) -> None:
        raw = make_record("r_dc")
        result = l4.parse_l4_text(json.dumps(raw) + "\n" + json.dumps(raw) + "\n", fmt="jsonl")
        self.assertFalse(result.ok)
        self.assertTrue(any("duplicate measurement_id" in e for e in result.batch_errors), result.batch_errors)

    def test_jsonl_malformed_line_and_bad_record_are_collected(self) -> None:
        good = make_record("r_dc")
        bad = make_record("r_dc", measurement_id="SYN-TEST-BAD-001")
        bad.pop("tier")
        text = json.dumps(good) + "\n{broken json\n" + json.dumps(bad) + "\n"
        result = l4.parse_l4_text(text, fmt="jsonl")
        self.assertFalse(result.ok)
        self.assertEqual(len(result.validations), 3)
        self.assertTrue(result.validations[0].ok)
        self.assertFalse(result.validations[1].ok)
        self.assertIn("invalid json", result.validations[1].errors[0].lower())
        self.assertFalse(result.validations[2].ok)
        self.assertTrue(any("tier" in e for e in result.validations[2].errors))
        self.assertEqual(len(result.records), 1)

    def test_empty_jsonl_reports_no_records(self) -> None:
        result = l4.parse_l4_text("\n  \n", fmt="jsonl")
        self.assertFalse(result.ok)
        self.assertIn("no L4 records found", result.batch_errors)

    def test_jsonl_nan_token_rejected(self) -> None:
        text = json.dumps(make_record("r_dc")).replace("0.00069", "NaN", 1)
        result = l4.parse_l4_text(text, fmt="jsonl")
        self.assertFalse(result.ok)
        self.assertEqual(result.records, [])
        self.assertTrue(any("invalid json" in e.lower() for e in result.validations[0].errors))

    def test_intake_rejects_synthetic_marked_files(self) -> None:
        raw = make_record("r_dc")
        raw["data_class"] = MARKER
        result = l4.parse_l4_text(json.dumps(raw), fmt="json")
        self.assertFalse(result.ok)
        self.assertEqual(result.records, [])
        self.assertTrue(any(MARKER in e for e in result.batch_errors), result.batch_errors)
        self.assertFalse(result.is_synthetic_example)

        raw2 = make_record("r_dc")
        raw2["notes"] = f"{MARKER} should never be imported"
        result2 = l4.parse_l4_text(json.dumps(raw2), fmt="json")
        self.assertFalse(result2.ok)
        self.assertEqual(result2.records, [])
        self.assertTrue(any(MARKER in e for e in result2.batch_errors), result2.batch_errors)

    def test_unknown_batch_type_and_malformed_top_level(self) -> None:
        raw = make_record("r_dc")
        result = l4.parse_l4_text(json.dumps({"batch_type": "OTHER", "records": [raw]}), fmt="json")
        self.assertFalse(result.ok)
        self.assertTrue(any("batch_type" in e for e in result.batch_errors), result.batch_errors)
        result = l4.parse_l4_text(json.dumps({"records": "not-a-list"}), fmt="json")
        self.assertFalse(result.ok)
        result = l4.parse_l4_text("42", fmt="json")
        self.assertFalse(result.ok)
        result = l4.parse_l4_text("{not json", fmt="json")
        self.assertFalse(result.ok)
        self.assertTrue(any("invalid JSON" in e for e in result.batch_errors), result.batch_errors)

    def test_raw_file_hash_mismatch_fails_batch(self) -> None:
        raw = make_record("r_dc")
        with tempfile.TemporaryDirectory(prefix="l4_batch_bad_hash_") as tmp:
            root = Path(tmp)
            (root / "raw").mkdir()
            (root / "raw" / "foil_dc.csv").write_bytes(b"different content")
            path = root / "record.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            result = l4.load_l4_records(path, archive_root=root)
            self.assertFalse(result.ok)
            self.assertEqual(result.records, [])
            self.assertTrue(any("SHA-256 mismatch" in e for e in result.validations[0].errors))


class TestExampleArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not EXAMPLE_PATH.is_file():
            raise AssertionError(f"example artifact missing: {EXAMPLE_PATH}")
        cls.text = EXAMPLE_PATH.read_text(encoding="utf-8")
        cls.payload = json.loads(cls.text)
        cls.result = l4.validate_l4_example_artifact(EXAMPLE_PATH)

    def test_example_is_small_marked_and_not_real_data(self) -> None:
        self.assertLess(EXAMPLE_PATH.stat().st_size, 50 * 1024)
        self.assertEqual(self.payload["artifact_type"], "L4_MEASUREMENT_INTAKE_EXAMPLE_V016")
        self.assertEqual(self.payload["artifact_status"], MARKER)
        self.assertIs(self.payload["contains_real_measurements"], False)
        self.assertIn(MARKER, self.payload["notice"])
        self.assertNotIn("databases/", self.text.replace("\\", "/"))
        self.assertNotIn("datasets/", self.text.replace("\\", "/"))
        self.assertIsNone(re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", self.text))
        self.assertNotIn("file://", self.text.lower())

    def test_example_validates_and_every_record_is_marked_synthetic(self) -> None:
        self.assertTrue(self.result.ok, self.result.summary())
        self.assertTrue(self.result.is_synthetic_example)
        self.assertEqual(self.result.artifact_status, MARKER)
        self.assertEqual(len(self.result.records), 4)
        quantities = {r.target_quantity for r in self.result.records}
        self.assertEqual(quantities, {"r_dc", "r_ac", "leakage_inductance", "temperature_rise"})
        for record in self.result.records:
            self.assertEqual(record.data_class, MARKER)
            self.assertEqual(record.verification_status, "UNVERIFIED_L4_IMPORT")
            self.assertEqual(record.tier, "L4_EXPERIMENT")
            self.assertIn(MARKER, record.notes or "")
            for raw in record.raw_files:
                self.assertRegex(raw.sha256, r"^[0-9a-f]{64}$")
                self.assertFalse(raw.path.startswith("/") or ":" in raw.path)
            measurement = record.to_measurement_result()
            self.assertEqual(measurement.provenance.validation_status, ValidationStatus.UNVALIDATED)

    def test_example_reference_values_are_labelled_synthetic(self) -> None:
        refs = self.payload["example_reference_values"]
        self.assertEqual(len(refs), 4)
        for ref in refs:
            self.assertEqual(ref["model_id"], "SYNTHETIC_REFERENCE_NOT_A_MODEL_OUTPUT")
            self.assertIn("not a PM-DOS model result", ref["note"])
            self.assertTrue(math.isfinite(ref["model_value_si"]))

    def test_measured_intake_rejects_example_artifact(self) -> None:
        intake = l4.load_l4_records(EXAMPLE_PATH)
        self.assertFalse(intake.ok)
        self.assertEqual(intake.records, [])
        self.assertTrue(any(MARKER in e for e in intake.batch_errors), intake.batch_errors)
        self.assertEqual(intake.valid_record_count, 0)

    def test_example_with_marker_removed_or_record_unmarked_is_rejected(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["records"][0]["data_class"] = "MEASURED_L4"
        res = l4.parse_l4_text(
            json.dumps(payload),
            fmt="json",
            allow_synthetic_example=True,
            require_synthetic_example=True,
        )
        self.assertFalse(res.ok)
        self.assertTrue(any("data_class" in e for e in res.validations[0].errors), res.validations[0].errors)

        payload = copy.deepcopy(self.payload)
        payload["contains_real_measurements"] = True
        res = l4.parse_l4_text(
            json.dumps(payload),
            fmt="json",
            allow_synthetic_example=True,
            require_synthetic_example=True,
        )
        self.assertFalse(res.ok)
        self.assertTrue(any("contains_real_measurements" in e for e in res.batch_errors), res.batch_errors)

        payload = copy.deepcopy(self.payload)
        payload.pop("artifact_status")
        res = l4.parse_l4_text(
            json.dumps(payload),
            fmt="json",
            allow_synthetic_example=True,
            require_synthetic_example=True,
        )
        self.assertFalse(res.ok)
        self.assertTrue(any("artifact_status" in e for e in res.batch_errors), res.batch_errors)

    def test_companion_document_exists_and_documents_key_rules(self) -> None:
        self.assertTrue(DOC_PATH.is_file(), f"companion doc missing: {DOC_PATH}")
        doc = DOC_PATH.read_text(encoding="utf-8")
        for needle in (
            "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT",
            "UNVERIFIED_L4_IMPORT",
            "l4_measurement_intake_example_v016.json",
            "l4_measurement_intake_example_v016",
            "L4_EXPERIMENT",
            "sha256",
            "k=1",
            "NOT_RELEASED",
            "l4_validation_plan_v015.md",
        ):
            self.assertIn(needle, doc, f"doc missing required reference: {needle!r}")


class TestComparison(unittest.TestCase):
    def _records(self) -> list[l4.L4MeasurementRecord]:
        return [
            l4.L4MeasurementRecord.model_validate(make_record("r_dc")),  # within band
            l4.L4MeasurementRecord.model_validate(
                make_record("r_ac", measurement_id="SYN-TEST-R-AC-002", sample_id="SYN-SAMPLE-R-AC-002")
            ),  # outside band
        ]

    def test_relative_error_and_coverage_calculation(self) -> None:
        rdc, rac = self._records()
        refs = {
            rdc.measurement_id: {
                "model_value_si": 0.00070,
                "model_id": "SYN-REF-MODEL",
                "model_version": "v0",
                "target_quantity": "r_dc",
                "unit": "ohm",
            },
            rac.measurement_id: 0.00063,
        }
        report = l4.compare_l4_to_reference([rdc, rac], refs)
        self.assertEqual(report["report_type"], "L4_REFERENCE_COMPARISON_OBSERVATION_V016")
        self.assertTrue(report["observation_only"])
        self.assertFalse(report["calibration_performed"])
        self.assertFalse(report["model_updated"])
        self.assertFalse(report["model_status_changed"])
        self.assertFalse(report["contains_synthetic_examples"])
        self.assertEqual(report["hardware_status"], "NOT_RELEASED")
        self.assertEqual(report["verification_status_effect"], "NONE_RECORDS_REMAIN_UNVERIFIED_L4_IMPORT")
        self.assertEqual(len(report["rows"]), 2)

        row_a, row_b = report["rows"]
        # (model - meas)/meas = (0.00070 - 0.00069)/0.00069
        expected_rel_a = (0.00070 - 0.00069) / 0.00069
        self.assertTrue(math.isclose(row_a["signed_relative_error"], expected_rel_a, rel_tol=1e-12))
        self.assertTrue(math.isclose(row_a["signed_relative_error_pct"], expected_rel_a * 100.0, rel_tol=1e-12))
        self.assertTrue(math.isclose(row_a["signed_error_si"], 1.0e-5, rel_tol=1e-12))
        self.assertTrue(math.isclose(row_a["normalized_residual_sigma"], 1.0e-5 / 8.0e-6, rel_tol=1e-12))
        self.assertTrue(math.isclose(row_a["coverage_band_si"], 1.6e-5, rel_tol=1e-12))
        self.assertIs(row_a["within_coverage_band"], True)
        self.assertEqual(row_a["coverage_status"], "WITHIN_UNCERTAINTY_BAND")
        self.assertEqual(row_a["verification_status"], "UNVERIFIED_L4_IMPORT")
        self.assertEqual(row_a["model_id"], "SYN-REF-MODEL")
        self.assertEqual(row_a["tolerance_status"], "NOT_EVALUATED")

        expected_rel_b = (0.00063 - 0.00066) / 0.00066
        self.assertTrue(math.isclose(row_b["signed_relative_error"], expected_rel_b, rel_tol=1e-12))
        self.assertTrue(math.isclose(row_b["abs_error_si"], 3.0e-5, rel_tol=1e-12))
        self.assertIs(row_b["within_coverage_band"], False)
        self.assertEqual(row_b["coverage_status"], "OUTSIDE_UNCERTAINTY_BAND")
        self.assertEqual(row_b["model_id"], "unspecified_reference")

        self.assertEqual(report["summary"]["rows_total"], 2)
        self.assertEqual(report["summary"]["within_uncertainty_band_rows"], [rdc.measurement_id])
        self.assertEqual(report["summary"]["outside_uncertainty_band_rows"], [rac.measurement_id])
        self.assertEqual(report["missing_reference_ids"], [])
        self.assertEqual(report["unmatched_reference_ids"], [])

    def test_observation_tolerance_gate(self) -> None:
        rdc, rac = self._records()
        refs = {rdc.measurement_id: 0.00070, rac.measurement_id: 0.00063}
        report = l4.compare_l4_to_reference([rdc, rac], refs, observation_tolerance_fraction=0.10)
        row_a, row_b = report["rows"]
        # band 1.6e-5 <= 0.10/3 -> gate satisfied; |1.449%| <= 10%
        self.assertEqual(row_a["tolerance_status"], "WITHIN_TOLERANCE_OBSERVATION")
        # band 2.0e-5 <= 0.10/3; |4.545%| <= 10% even though outside its uncertainty band
        self.assertEqual(row_b["tolerance_status"], "WITHIN_TOLERANCE_OBSERVATION")
        self.assertEqual(row_b["coverage_status"], "OUTSIDE_UNCERTAINTY_BAND")
        for row in report["rows"]:
            self.assertNotIn("PASS", row["tolerance_status"])
            self.assertNotIn("FAIL", row["tolerance_status"])

        # Large uncertainty: k * u1 > tolerance / 3 -> gate unverified
        raw = make_record("r_dc", measurement_id="SYN-TEST-GATE-001", sample_id="SYN-SAMPLE-GATE-001")
        raw["value_si"] = 1.0
        raw["reported_value"] = 1000.0
        raw["uncertainty"]["standard_k1_si"] = 0.02
        raw["uncertainty"]["expanded_si"] = 0.04
        gate_record = l4.L4MeasurementRecord.model_validate(raw)
        gate_report = l4.compare_l4_to_reference(
            [gate_record], {gate_record.measurement_id: 1.01}, observation_tolerance_fraction=0.10
        )
        gate_row = gate_report["rows"][0]
        self.assertEqual(gate_row["tolerance_status"], "UNVERIFIED_UNCERTAINTY_EXCEEDS_TOLERANCE_GATE")
        self.assertEqual(gate_row["coverage_status"], "WITHIN_UNCERTAINTY_BAND")

        # Outside tolerance but gate satisfied
        raw2 = make_record("r_dc", measurement_id="SYN-TEST-OUT-001", sample_id="SYN-SAMPLE-OUT-001")
        raw2["value_si"] = 1.0
        raw2["reported_value"] = 1000.0
        raw2["uncertainty"]["standard_k1_si"] = 0.005
        raw2["uncertainty"]["expanded_si"] = 0.01
        out_record = l4.L4MeasurementRecord.model_validate(raw2)
        out_report = l4.compare_l4_to_reference(
            [out_record], {out_record.measurement_id: 1.2}, observation_tolerance_fraction=0.10
        )
        self.assertEqual(out_report["rows"][0]["tolerance_status"], "OUTSIDE_TOLERANCE_OBSERVATION")
        self.assertEqual(out_report["rows"][0]["coverage_status"], "OUTSIDE_UNCERTAINTY_BAND")

    def test_zero_uncertainty_missing_reference_and_mismatch(self) -> None:
        raw_zero = make_record("r_dc", measurement_id="SYN-TEST-ZERO-001", sample_id="SYN-SAMPLE-ZERO-001")
        raw_zero["uncertainty"]["standard_k1_si"] = 0.0
        raw_zero["uncertainty"]["expanded_si"] = 0.0
        zero_record = l4.L4MeasurementRecord.model_validate(raw_zero)

        raw_ok = make_record("r_dc", measurement_id="SYN-TEST-NOREF-001", sample_id="SYN-SAMPLE-NOREF-001")
        no_ref_record = l4.L4MeasurementRecord.model_validate(raw_ok)

        raw_mismatch = make_record("r_dc", measurement_id="SYN-TEST-MISMATCH-001", sample_id="SYN-SAMPLE-MISMATCH-001")
        mismatch_record = l4.L4MeasurementRecord.model_validate(raw_mismatch)

        refs = {
            zero_record.measurement_id: 0.0005,
            mismatch_record.measurement_id: {
                "model_value_si": 0.0005,
                "target_quantity": "r_ac",
                "unit": "ohm",
            },
            "SYN-TEST-UNMATCHED-REF": 1.0,
        }
        report = l4.compare_l4_to_reference(
            [zero_record, no_ref_record, mismatch_record], refs, observation_tolerance_fraction=0.10
        )
        rows = {row["measurement_id"]: row for row in report["rows"]}
        zr = rows[zero_record.measurement_id]
        self.assertEqual(zr["coverage_status"], "UNVERIFIED_ZERO_UNCERTAINTY")
        self.assertIsNone(zr["within_coverage_band"])
        self.assertIsNone(zr["normalized_residual_sigma"])
        self.assertEqual(zr["tolerance_status"], "UNVERIFIED_ZERO_UNCERTAINTY")
        self.assertTrue(math.isclose(zr["signed_relative_error"], (0.0005 - 0.00069) / 0.00069))

        nr = rows[no_ref_record.measurement_id]
        self.assertEqual(nr["coverage_status"], "NO_REFERENCE")
        self.assertEqual(nr["tolerance_status"], "NOT_EVALUATED")
        self.assertIsNone(nr["model_value_si"])
        self.assertEqual(report["missing_reference_ids"], [no_ref_record.measurement_id])

        mr = rows[mismatch_record.measurement_id]
        self.assertEqual(mr["coverage_status"], "NOT_EVALUATED_REFERENCE_MISMATCH")
        self.assertEqual(mr["tolerance_status"], "NOT_EVALUATED_REFERENCE_MISMATCH")
        self.assertIn("target_quantity", mr["comparison_note"])
        self.assertIsNone(mr["signed_relative_error"])
        self.assertEqual(report["unmatched_reference_ids"], ["SYN-TEST-UNMATCHED-REF"])

    def test_intake_result_input_counts_invalid_records_as_excluded(self) -> None:
        good = make_record("r_dc")
        bad = make_record("r_dc", measurement_id="SYN-TEST-BAD-X-001")
        bad["value_si"] = -1.0
        bad["reported_value"] = -1000.0
        result = l4.parse_l4_text(json.dumps([good, bad]), fmt="json")
        self.assertFalse(result.ok)
        self.assertEqual(len(result.records), 1)
        report = l4.compare_l4_to_reference(result, {good["measurement_id"]: 0.0007})
        self.assertFalse(report["source_intake_ok"])
        self.assertEqual(report["invalid_records_excluded"], 1)
        self.assertEqual(report["summary"]["rows_total"], 1)
        self.assertEqual(report["rows"][0]["measurement_id"], good["measurement_id"])

    def test_invalid_inputs_raise_value_error(self) -> None:
        rdc = l4.L4MeasurementRecord.model_validate(make_record("r_dc"))
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([], {})
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([rdc], {rdc.measurement_id: float("nan")})
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([rdc], {rdc.measurement_id: float("inf")})
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference(
                [rdc], {rdc.measurement_id: {"model_value_si": 0.0007, "unit": "mohm"}}
            )
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference(
                [rdc], {rdc.measurement_id: {"model_value_si": 0.0007, "unknown_key": 1}}
            )
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([rdc], [rdc.measurement_id, rdc.measurement_id])
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([rdc], {}, observation_tolerance_fraction=0.0)
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([rdc], [], observation_tolerance_fraction=float("nan"))
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference(
                [rdc],
                [{"measurement_id": rdc.measurement_id, "model_value_si": 0.0007},
                 {"measurement_id": rdc.measurement_id, "model_value_si": 0.0008}],
            )
        with self.assertRaises(TypeError):
            l4.compare_l4_to_reference("not-a-record-list", {})

    def test_synthetic_example_records_are_refused_unless_explicitly_allowed(self) -> None:
        payload = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
        example = l4.validate_l4_example_artifact(EXAMPLE_PATH)
        self.assertTrue(example.ok)
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference(example, payload["example_reference_values"])
        report = l4.compare_l4_to_reference(
            example,
            payload["example_reference_values"],
            observation_tolerance_fraction=0.10,
            allow_synthetic_example=True,
        )
        self.assertTrue(report["contains_synthetic_examples"])
        self.assertEqual(len(report["rows"]), 4)
        for row in report["rows"]:
            self.assertIs(row["not_measurement_evidence"], True)
            self.assertEqual(row["data_class"], MARKER)
            self.assertEqual(row["evidence_status"], MARKER)
            self.assertEqual(row["coverage_status"], MARKER)
            self.assertEqual(row["tolerance_status"], MARKER)
            self.assertEqual(row["verification_status"], "UNVERIFIED_L4_IMPORT")
            self.assertIsInstance(row["within_coverage_band"], bool)
        # Illustrative comparison numbers still computed (RDC within, RAC outside)
        by_id = {row["measurement_id"]: row for row in report["rows"]}
        self.assertIs(by_id["SYN-EX-L4-RDC-001"]["within_coverage_band"], True)
        self.assertIs(by_id["SYN-EX-L4-RAC-002"]["within_coverage_band"], False)
        self.assertTrue(report["observation_only"])
        self.assertFalse(report["calibration_performed"])
        self.assertEqual(report["hardware_status"], "NOT_RELEASED")
        self.assertEqual(set(report["summary"]["synthetic_example_rows"]), set(by_id))


if __name__ == "__main__":
    unittest.main()
