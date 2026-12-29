"""Offline, read-only tests for the V0.1.8 low-energy L4 experiment package template.

No experiment is executed, no instrument is read, no database is touched and no
project data directory is written.  Synthetic fixtures are built in memory or
inside automatically cleaned temporary directories solely to prove that the
placeholder template field structure is compatible with the strict
``l4_measurements`` intake gate; the template artifact itself is never a
measurement record and is rejected by the measured-data intake.
"""

from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import importlib.util
import io
import json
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

TEMPLATE_PATH = ROOT / "artifacts" / "workflows" / "l4_package_template_v018.json"
CSV_PATH = ROOT / "artifacts" / "workflows" / "l4_package_template_v018.csv"
DOC_PATH = ROOT / "docs" / "workflows" / "l4_low_energy_experiment_package_v018.md"
SCRIPT_PATH = ROOT / "scripts" / "validate_l4_package_v018.py"

MARKER = "TEMPLATE_NOT_MEASUREMENT"
PLACEHOLDER_FIXED_LEAVES = {
    "schema_version": "0.1.0",
    "record_type": "L4_MEASUREMENT_RECORD_V016",
    "tier": "L4_EXPERIMENT",
    "verification_status": "UNVERIFIED_L4_IMPORT",
}
PLACEHOLDER_RE = re.compile(r"^<[^<>]+>$")
HOST_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"),
    re.compile(r"\\\\[A-Za-z0-9_.\-$]+\\"),
    re.compile(r"(?<![A-Za-z0-9_.\-/])/(?:home|Users|users|root|mnt|media|tmp|var|etc|opt|srv|data)/"),
    re.compile(r"file://", re.IGNORECASE),
)

# Synthetic fixture values used ONLY in temporary directories to exercise the
# template's field compatibility with the strict intake.  They are never
# written into the repository, datasets or database and are not evidence.
QUANTITY_FIXTURES: dict[str, dict[str, Any]] = {
    "r_dc": {
        "coupon_class": "A_single_foil",
        "measurement_type": "dc_4wire",
        "unit": "ohm",
        "value_si": 0.001,
        "reported_value": 1.0,
        "reported_unit": "mohm",
        "factor": 0.001,
        "frequency_hz": 0.0,
        "excitation": {"kind": "current", "level": 0.1, "unit": "A_dc", "convention": "dc", "reversed": True},
        "calibration": None,
    },
    "r_ac": {
        "coupon_class": "A_single_foil",
        "measurement_type": "ac_impedance",
        "unit": "ohm",
        "value_si": 0.0015,
        "reported_value": 1.5,
        "reported_unit": "mohm",
        "factor": 0.001,
        "frequency_hz": 100000.0,
        "excitation": {"kind": "current", "level": 0.01, "unit": "A_rms", "convention": "rms", "reversed": False},
        "calibration": "open_short",
    },
    "r_ac_over_r_dc": {
        "coupon_class": "A_single_foil",
        "measurement_type": "ac_impedance",
        "unit": "1",
        "value_si": 1.5,
        "reported_value": 1.5,
        "reported_unit": "1",
        "factor": 1.0,
        "frequency_hz": 400000.0,
        "excitation": {"kind": "current", "level": 0.01, "unit": "A_rms", "convention": "rms", "reversed": False},
        "calibration": "open_short",
    },
    "leakage_inductance": {
        "coupon_class": "D_transformer",
        "measurement_type": "short_circuit_lcr",
        "unit": "H",
        "value_si": 1.5e-6,
        "reported_value": 1.5,
        "reported_unit": "uH",
        "factor": 1e-6,
        "frequency_hz": 100000.0,
        "excitation": {"kind": "voltage", "level": 0.5, "unit": "V_rms", "convention": "rms", "reversed": False},
        "calibration": "open_short",
    },
    "magnetizing_inductance": {
        "coupon_class": "D_transformer",
        "measurement_type": "open_circuit_lcr",
        "unit": "H",
        "value_si": 1e-4,
        "reported_value": 100.0,
        "reported_unit": "uH",
        "factor": 1e-6,
        "frequency_hz": 10000.0,
        "excitation": {"kind": "voltage", "level": 0.5, "unit": "V_rms", "convention": "rms", "reversed": False},
        "calibration": "open_short",
    },
    "temperature_rise": {
        "coupon_class": "D_transformer",
        "measurement_type": "temperature_rise",
        "unit": "K",
        "value_si": 10.0,
        "reported_value": 10.0,
        "reported_unit": "degC",
        "factor": 1.0,
        "frequency_hz": 0.0,
        "excitation": {"kind": "current", "level": 1.0, "unit": "A_dc", "convention": "dc", "reversed": False},
        "calibration": None,
    },
    "thermal_resistance": {
        "coupon_class": "D_transformer",
        "measurement_type": "thermal_resistance",
        "unit": "K/W",
        "value_si": 5.0,
        "reported_value": 5.0,
        "reported_unit": "K/W",
        "factor": 1.0,
        "frequency_hz": 0.0,
        "excitation": {"kind": "current", "level": 1.0, "unit": "A_dc", "convention": "dc", "reversed": False},
        "calibration": None,
    },
}

_AUTOMATIC_TEMP_DIRS: list[tempfile.TemporaryDirectory[str]] = []


def _validator_module() -> Any:
    spec = importlib.util.spec_from_file_location("validate_l4_package_v018_under_test", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = _validator_module()


def _load_template() -> dict[str, Any]:
    return validator._strict_json_loads(TEMPLATE_PATH.read_text(encoding="utf-8-sig"))


def _iter_leaves(value: Any, path: str = "") -> list[tuple[str, Any]]:
    leaves: list[tuple[str, Any]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            leaves.extend(_iter_leaves(item, child))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            leaves.extend(_iter_leaves(item, f"{path}[{idx}]"))
    else:
        leaves.append((path, value))
    return leaves


def _assert_no_host_paths_in_strings(test: unittest.TestCase, value: Any, label: str) -> None:
    if isinstance(value, str):
        for pattern in HOST_PATH_PATTERNS:
            test.assertIsNone(pattern.search(value), f"{label}: host path/URI pattern {pattern.pattern!r} found in {value!r}")
    elif isinstance(value, dict):
        for key, item in value.items():
            _assert_no_host_paths_in_strings(test, item, f"{label}.{key}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_host_paths_in_strings(test, item, f"{label}[{idx}]")


def _assert_no_placeholders(test: unittest.TestCase, value: Any, path: str = "") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_no_placeholders(test, item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_placeholders(test, item, f"{path}[{idx}]")
    elif isinstance(value, str):
        test.assertFalse(
            value.startswith("<") and value.endswith(">"),
            f"unfilled placeholder left in synthetic fixture at {path}: {value!r}",
        )


def _fill_record_from_template(
    template_record: dict[str, Any],
    quantity: str,
    raw_path: str,
    raw_sha256: str,
    raw_size_bytes: int,
) -> dict[str, Any]:
    """Fill every placeholder of the template skeleton for one synthetic fixture.

    The result lives only in memory or an automatically cleaned temporary
    directory.  It is never written to the repository, datasets or database.
    """
    case = QUANTITY_FIXTURES[quantity]
    record = copy.deepcopy(template_record)
    measurement_id = f"TEST-L4-{quantity.upper().replace('_', '-')}-001"
    sample_id = "TEST-SAMPLE-001"
    record["data_class"] = "MEASURED_L4"
    record["measurement_id"] = measurement_id
    record["sample_id"] = sample_id
    record["coupon"] = {
        "sample_id": sample_id,
        "coupon_class": case["coupon_class"],
        "geometry_id": "TEST-GEOM-001",
        "geometry_version": "test-fixture-v1",
        "geometry_basis": "as_built",
        "material_id": "TEST-MAT-001",
        "material_version": "test-fixture-v1",
        "material_name": "test fixture material (not a real material)",
    }
    record["target_quantity"] = quantity
    record["value_si"] = case["value_si"]
    record["unit"] = case["unit"]
    record["reported_value"] = case["reported_value"]
    record["reported_unit"] = case["reported_unit"]
    record["unit_conversion"] = {
        "from_unit": case["reported_unit"],
        "to_unit": case["unit"],
        "factor": case["factor"],
        "provenance": "test fixture explicit unit conversion provenance",
    }
    u1 = case["value_si"] * 0.01
    record["uncertainty"] = {
        "standard_k1_si": u1,
        "coverage_factor": 2.0,
        "expanded_si": 2.0 * u1,
        "method": "GUM Type A+B (test fixture)",
        "budget_id": "TEST-UB-001",
    }
    record["temperature_k"] = 296.15
    conditions = record["conditions"]
    conditions["measurement_type"] = case["measurement_type"]
    conditions["frequency_hz"] = case["frequency_hz"]
    conditions["excitation"] = dict(case["excitation"])
    if case["calibration"] is None:
        conditions["calibration"] = {
            "open": None,
            "short": None,
            "load": None,
            "reference_check": "pending",
            "notes": "DC path; calibration block not applicable in this test fixture",
        }
    else:
        conditions["calibration"] = {
            "open": True,
            "short": True,
            "load": False,
            "reference_check": "pass",
            "notes": "OPEN/SHORT compensation and reference check recorded in test fixture",
        }
    conditions["sop_id"] = "TEST-SOP-L4-001"
    conditions["humidity_rh"] = 45.0
    conditions["ambient_temperature_k"] = 296.15
    conditions["repetitions"] = 5
    conditions["fixture"] = "TEST-FIXTURE-001"
    conditions["notes"] = "temporary test fixture; not a measurement"
    record["measured_at"] = "2026-02-01T10:00:00Z"
    record["operator"] = "TEST-OPERATOR"
    record["instrument"] = {
        "model": "TEST-INSTRUMENT-MODEL",
        "serial": "TEST-SN-0001",
        "cal_due_utc": "2027-12-31",
        "fixture": "TEST-FIXTURE-001",
    }
    record["raw_files"] = [
        {
            "kind": "instrument_csv",
            "path": raw_path,
            "sha256": raw_sha256,
            "size_bytes": raw_size_bytes,
            "description": "temporary test fixture raw bytes",
        }
    ]
    record["provenance"] = {
        "source_ref": "TEST-REPORT-001",
        "version": "l4-package-v018-test",
        "note": "temporary test fixture; not a measurement",
    }
    record["notes"] = "temporary test fixture derived from the placeholder template; not a measurement"
    return record


class TestTemplateArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_text = TEMPLATE_PATH.read_text(encoding="utf-8-sig")
        cls.template = validator._strict_json_loads(cls.raw_text)
        cls.csv_text = CSV_PATH.read_text(encoding="utf-8-sig")

    def test_template_exists_and_identity_labels(self) -> None:
        self.assertTrue(TEMPLATE_PATH.is_file())
        self.assertTrue(DOC_PATH.is_file(), f"companion doc missing: {DOC_PATH}")
        self.assertTrue(SCRIPT_PATH.is_file(), f"validator script missing: {SCRIPT_PATH}")
        self.assertLess(TEMPLATE_PATH.stat().st_size, 64 * 1024, "template should stay compact")
        self.assertEqual(self.template["artifact_type"], "L4_LOW_ENERGY_PACKAGE_TEMPLATE_V018")
        self.assertEqual(self.template["artifact_status"], MARKER)
        self.assertIs(self.template["contains_real_measurements"], False)
        self.assertEqual(self.template["hardware_status"], "NOT_RELEASED")
        self.assertIs(self.template["energization_authorized"], False)
        self.assertEqual(self.template["companion_document"], "docs/workflows/l4_low_energy_experiment_package_v018.md")
        self.assertIn(MARKER, self.template["notice"])
        self.assertIn("NOT_RELEASED", self.template["notice"])
        self.assertNotIn(l4.SYNTHETIC_EXAMPLE_MARKER, self.raw_text)
        self.assertNotIn('"records"', self.raw_text)
        self.assertNotIn("example_reference_values", self.template)

    def test_every_status_field_is_explicit_template_marker(self) -> None:
        checked = 0
        for path, leaf in _iter_leaves(self.template):
            key = path.split(".")[-1]
            if key in {"status", "row_status", "registration_status"}:
                self.assertEqual(leaf, MARKER, f"{path} must be {MARKER}")
                checked += 1
        self.assertGreaterEqual(checked, 30, "expected explicit template status labels across sections")
        self.assertEqual(self.template["artifact_status"], MARKER)
        for item in self.template["approval_checklist"]:
            self.assertEqual(item["approval_state"], "PENDING")
            self.assertEqual(item["status"], MARKER)
        for item in self.template["test_matrix"]:
            self.assertEqual(item["row_status"], MARKER)
        for item in self.template["instrument_fixture_checklist"]:
            self.assertEqual(item["status"], MARKER)
            self.assertIn(item["readiness"], {"PENDING", "PENDING_OPTIONAL"})
        self.assertEqual(self.template["safety_envelope_proposed"]["approval_state"], "PROPOSED_PENDING_EHS_APPROVAL")
        self.assertEqual(
            self.template["acceptance_rejection_criteria"]["freeze_state"], "PROPOSED_PENDING_ENGINEERING_REVIEW"
        )

    def test_no_fabricated_measurement_numbers_in_template(self) -> None:
        allowed_plan_int = re.compile(r"^test_matrix\[\d+\]\.repetitions_planned$")
        for path, leaf in _iter_leaves(self.template):
            if isinstance(leaf, bool):
                if path in {"contains_real_measurements", "energization_authorized"}:
                    continue
                if path.startswith("safety_envelope_proposed.") or path.startswith(
                    "strict_import_workflow.post_import_invariants."
                ):
                    continue
                self.fail(f"unexpected boolean literal at {path}: {leaf!r}")
            if isinstance(leaf, (int, float)):
                if path.startswith("safety_envelope_proposed."):
                    continue
                if allowed_plan_int.fullmatch(path) and isinstance(leaf, int):
                    self.assertTrue(1 <= leaf <= 1000)
                    continue
                self.fail(f"numeric literal outside allowed plan/safety fields at {path}: {leaf!r}")

        # The record skeleton must be placeholder-only (no numeric or boolean values).
        record_template = self.template["l4_record_template"]
        for path, leaf in _iter_leaves(record_template):
            if leaf is None:
                continue
            self.assertIsInstance(leaf, str, f"l4_record_template.{path} must be a placeholder string or null")
            root_key = re.split(r"[.\[]", path, maxsplit=1)[0]
            if root_key in PLACEHOLDER_FIXED_LEAVES and "." not in path and "[" not in path:
                self.assertEqual(leaf, PLACEHOLDER_FIXED_LEAVES[root_key], f"fixed rule leaf mismatch at {path}")
            else:
                self.assertRegex(leaf, PLACEHOLDER_RE, f"l4_record_template.{path} must be a <PLACEHOLDER> or null")

        # Proposed safety limits stay inside the low-energy envelope.
        safety = self.template["safety_envelope_proposed"]
        self.assertLessEqual(safety["max_open_circuit_voltage_dc_v"], 30)
        self.assertLessEqual(safety["max_open_circuit_voltage_ac_rms_v"], 25)
        self.assertLessEqual(safety["max_continuous_power_w"], 5)
        self.assertLessEqual(safety["max_peak_power_w"], 10)
        self.assertLessEqual(safety["proposed_surface_temp_stop_c"], 70)
        for flag in (
            "requires_current_limit_and_fast_trip",
            "requires_fuse_or_electronic_breaker",
            "requires_emergency_stop_or_main_disconnect",
            "requires_insulation_mat_and_shield",
            "unattended_operation_prohibited",
        ):
            self.assertIs(safety[flag], True, flag)
        self.assertIs(safety["high_voltage_hipot_or_partial_discharge_in_scope"], False)

    def test_template_contains_no_absolute_host_paths(self) -> None:
        self.assertEqual(validator._find_host_path_offenders(self.template), [])
        _assert_no_host_paths_in_strings(self, self.template, "template")
        for token in ("C:\\Users", "C:/Users", "D:\\Temp", "file://", "\\\\server\\"):
            self.assertNotIn(token, self.raw_text)
        # CSV cells as well.
        rows = list(csv.DictReader(io.StringIO(self.csv_text)))
        self.assertTrue(rows)
        self.assertEqual(validator._find_host_path_offenders(rows), [])

    def test_required_sections_approval_gate_matrix_and_workflow(self) -> None:
        for key in (
            "approval_checklist",
            "safety_envelope_proposed",
            "sample_registration_template",
            "test_matrix",
            "instrument_fixture_checklist",
            "raw_package_template",
            "stop_conditions",
            "acceptance_rejection_criteria",
            "record_quantity_rules",
            "l4_record_template",
            "strict_import_workflow",
            "limitations",
        ):
            self.assertIn(key, self.template)

        approvals = self.template["approval_checklist"]
        self.assertEqual(len(approvals), 7)
        self.assertEqual(
            [item["approval_id"] for item in approvals],
            [
                "user_or_project_lead_written_authorization",
                "independent_engineering_review",
                "test_plan_and_criteria_freeze",
                "lab_ehs_approval",
                "data_management_approval",
                "procurement_or_fab_approval_if_needed",
                "model_or_code_change_approval_if_needed",
            ],
        )
        approval_text = json.dumps(approvals, ensure_ascii=False)
        for needle in ("User", "engineering", "EHS", "data", "NOT_RELEASED"):
            self.assertIn(needle, approval_text)

        matrix = self.template["test_matrix"]
        self.assertEqual(len(matrix), 15)
        self.assertEqual(
            {row["coupon_class"] for row in matrix},
            {"A_single_foil", "B_stack", "C_via", "D_transformer"},
        )
        self.assertEqual({row["target_quantity"] for row in matrix}, set(l4.QUANTITY_SPECS))
        joined_plans = " ".join(row["frequency_plan"] + " " + row["temperature_plan"] for row in matrix)
        for needle in ("0 Hz", "10 kHz", "100 kHz", "400 kHz", "1 MHz", "23 +/- 2 degC", "60 degC"):
            self.assertIn(needle, joined_plans)

        checklist = self.template["instrument_fixture_checklist"]
        categories = {item["category"] for item in checklist}
        for required in (
            "dc_4wire",
            "four_terminal_pair_ac",
            "calibration_references",
            "temperature_measurement",
            "low_energy_source_and_protection",
            "data_capture_and_archive",
        ):
            self.assertIn(required, categories)
        requirements = json.dumps(checklist, ensure_ascii=False).lower()
        for needle in ("nanovoltmeter", "4-terminal-pair", "thermocouple", "thermal imager", "emergency stop", "fuse"):
            self.assertIn(needle, requirements)

        raw = self.template["raw_package_template"]
        for name in ("dc_4wire", "ac_4tp", "lcr_short_open", "thermal", "environment_log"):
            self.assertIn(name, raw["raw_csv_templates"])
        self.assertIn("sha256", raw["file_manifest_fields"])
        self.assertIn("size_bytes", raw["file_manifest_fields"])

        self.assertGreaterEqual(len(self.template["stop_conditions"]), 5)
        criteria = self.template["acceptance_rejection_criteria"]
        self.assertIn("NOT_RELEASED", criteria["never"])
        self.assertGreaterEqual(len(criteria["data_validity_reject_if"]), 6)
        self.assertGreaterEqual(len(criteria["decision_rules"]), 3)

        workflow = self.template["strict_import_workflow"]
        self.assertEqual(workflow["execution_state"], "NOT_EXECUTED")
        self.assertEqual(workflow["hardware_status"], "NOT_RELEASED")
        self.assertIn("strict=True", workflow["step_4_python_strict_load"])
        self.assertIn("require_raw_files_present=True", workflow["step_4_python_strict_load"])
        self.assertIn("formal_acceptance", workflow["step_4_python_strict_load"])
        invariants = workflow["post_import_invariants"]
        self.assertEqual(invariants["intake_mode_required"], "strict")
        self.assertEqual(invariants["formal_acceptance_status"], "STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED")
        self.assertIs(invariants["formal_acceptance_required_for_persist_or_calibration"], True)
        self.assertEqual(invariants["record_verification_status"], "UNVERIFIED_L4_IMPORT")
        self.assertIs(invariants["db_write_performed_by_intake"], False)
        self.assertIs(invariants["calibration_performed"], False)
        self.assertIs(invariants["model_updated"], False)
        self.assertIs(invariants["model_status_changed"], False)
        self.assertEqual(invariants["hardware_status"], "NOT_RELEASED")

        limits = " ".join(self.template["limitations"])
        self.assertIn(MARKER, limits)
        self.assertIn("NOT_RELEASED", limits)
        self.assertIn("remain 0", limits)

    def test_record_template_fields_match_intake_models_and_quantity_rules(self) -> None:
        record = self.template["l4_record_template"]
        self.assertEqual(set(record), set(l4.L4MeasurementRecord.model_fields))
        self.assertEqual(set(record["coupon"]), set(l4.L4Coupon.model_fields))
        self.assertEqual(set(record["uncertainty"]), set(l4.L4Uncertainty.model_fields))
        self.assertEqual(set(record["conditions"]), set(l4.L4Conditions.model_fields))
        self.assertEqual(set(record["conditions"]["excitation"]), set(l4.L4Excitation.model_fields))
        self.assertEqual(set(record["conditions"]["calibration"]), set(l4.L4Calibration.model_fields))
        self.assertEqual(set(record["instrument"]), set(l4.L4Instrument.model_fields))
        self.assertEqual(set(record["unit_conversion"]), set(l4.L4UnitConversion.model_fields))
        self.assertEqual(set(record["provenance"]), set(l4.L4Provenance.model_fields))
        self.assertEqual(len(record["raw_files"]), 1)
        self.assertEqual(set(record["raw_files"][0]), set(l4.L4RawFile.model_fields))

        rules = self.template["record_quantity_rules"]
        self.assertEqual(set(rules), set(l4.QUANTITY_SPECS))
        for quantity, spec in l4.QUANTITY_SPECS.items():
            rule = rules[quantity]
            self.assertEqual(rule["si_unit"], spec.si_unit, quantity)
            self.assertEqual(set(rule["measurement_types"]), set(spec.measurement_types), quantity)
            self.assertEqual(rule["frequency_rule"], spec.frequency_rule, quantity)
            self.assertEqual(set(rule["accepted_reported_units"]), set(spec.units), quantity)
            self.assertEqual(rule["sign"], spec.sign, quantity)

        # Validator agrees with the artifact as committed.
        report = validator.validate_package_files(TEMPLATE_PATH, CSV_PATH)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["errors"], [])
        self.assertTrue(report["template_report"]["ok"])
        self.assertTrue(report["csv_report"]["ok"])
        self.assertEqual(report["template_report"]["summary"]["matrix_rows"], 15)
        self.assertEqual(report["template_report"]["summary"]["approval_items"], 7)
        self.assertEqual(report["csv_report"]["summary"]["rows"], 15)

    def test_csv_template_has_planned_slots_and_no_results(self) -> None:
        reader = csv.DictReader(io.StringIO(self.csv_text))
        self.assertEqual(tuple(reader.fieldnames or []), validator.REQUIRED_CSV_COLUMNS)
        rows = list(reader)
        matrix_ids = [row["matrix_id"] for row in self.template["test_matrix"]]
        self.assertEqual([row["slot_id"] for row in rows], matrix_ids)
        self.assertEqual([row["matrix_id"] for row in rows], matrix_ids)
        for row in rows:
            self.assertEqual(row["slot_status"], MARKER)
            for column in ("measurement_id", "value_si", "uncertainty_k1_si", "measured_at_utc", "raw_files_manifest_ref", "notes"):
                self.assertEqual(row[column], "", f"CSV result column {column} must be empty in template")
            self.assertTrue(row["planned_condition"].strip())
        report = validator.validate_csv_text(self.csv_text, self.template["test_matrix"])
        self.assertTrue(report["ok"], report["errors"])

    def test_template_is_rejected_by_measured_intake_and_example_validator(self) -> None:
        # Measured-data loader rejects the template file as a record.
        result = l4.load_l4_records(TEMPLATE_PATH)
        self.assertFalse(result.ok)
        self.assertEqual(result.records, [])
        self.assertGreater(result.error_count, 0)

        # Strict-mode loader without archive_root also rejects it.
        strict_result = l4.load_l4_records(TEMPLATE_PATH, strict=True)
        self.assertFalse(strict_result.ok)
        self.assertFalse(strict_result.formal_acceptance)
        self.assertEqual(strict_result.records, [])

        # The record skeleton itself never validates as measured data.
        skeleton_validation = l4.validate_l4_record(self.template["l4_record_template"])
        self.assertFalse(skeleton_validation.ok)
        self.assertIsNone(skeleton_validation.record)
        self.assertFalse(skeleton_validation.formal_acceptance)
        self.assertEqual(skeleton_validation.acceptance_status, l4.ACCEPTANCE_REJECTED)
        self.assertGreater(len(skeleton_validation.errors), 0)

        # The synthetic-example validator only accepts its own v016 artifact type.
        example_result = l4.validate_l4_example_artifact(TEMPLATE_PATH)
        self.assertFalse(example_result.ok)
        self.assertFalse(example_result.is_synthetic_example)
        self.assertEqual(example_result.records, [])


class TestSyntheticEmptyTemplateStrictCompatibility(unittest.TestCase):
    """Prove template-shape -> strict intake compatibility with temp fixtures only."""

    def setUp(self) -> None:
        self.template = _load_template()
        self.template_record = self.template["l4_record_template"]
        self._tmp = tempfile.TemporaryDirectory(prefix="l4pkg_v018_test_")
        _AUTOMATIC_TEMP_DIRS.append(self._tmp)
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_raw(self, relative_path: str, content: bytes) -> tuple[str, int]:
        target = self.tmp_root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return hashlib.sha256(content).hexdigest(), len(content)

    def test_unfilled_template_record_fails_strict_validation(self) -> None:
        validation = l4.validate_l4_record(
            self.template_record,
            archive_root=self.tmp_root,
            require_raw_files_present=True,
            strict=True,
        )
        self.assertFalse(validation.ok)
        self.assertIsNone(validation.record)
        self.assertFalse(validation.formal_acceptance)
        self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_REJECTED)

    def test_all_seven_quantities_fill_from_template_pass_strict_mode_in_temp_archive(self) -> None:
        template_sha_before = hashlib.sha256(TEMPLATE_PATH.read_bytes()).hexdigest()
        records: list[dict[str, Any]] = []
        record_dir = self.tmp_root / "records"
        record_dir.mkdir(parents=True, exist_ok=True)

        for quantity, case in QUANTITY_FIXTURES.items():
            raw_relative = f"raw/TEST-PKG/{quantity}.csv"
            raw_bytes = f"temporary test fixture raw bytes for {quantity}\n".encode("utf-8")
            raw_sha, raw_size = self._write_raw(raw_relative, raw_bytes)
            record = _fill_record_from_template(
                self.template_record, quantity, raw_relative, raw_sha, raw_size
            )
            _assert_no_placeholders(self, record)
            records.append(record)

            validation = l4.validate_l4_record(
                record,
                archive_root=self.tmp_root,
                require_raw_files_present=True,
                strict=True,
            )
            self.assertTrue(validation.ok, f"{quantity}: {validation.errors}")
            self.assertTrue(validation.formal_acceptance, f"{quantity}: {validation.formal_acceptance_blockers}")
            self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_STRICT_FORMAL)
            self.assertEqual(validation.errors, [])
            self.assertEqual(validation.warnings, [])
            self.assertEqual(validation.raw_file_checks[0].status, "HASH_VERIFIED")
            parsed = validation.record
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed.tier, "L4_EXPERIMENT")
            self.assertEqual(parsed.verification_status, "UNVERIFIED_L4_IMPORT")
            self.assertEqual(parsed.data_class, "MEASURED_L4")
            self.assertEqual(parsed.target_quantity, quantity)
            self.assertEqual(parsed.unit, case["unit"])
            self.assertEqual(parsed.value_si, case["value_si"])

            core = parsed.to_measurement_result()
            self.assertIsInstance(core, MeasurementResult)
            self.assertEqual(core.provenance.source_kind, SourceKind.MEASUREMENT)
            self.assertEqual(core.provenance.validation_status, ValidationStatus.UNVALIDATED)
            self.assertEqual(core.values, {quantity: case["value_si"]})
            self.assertEqual(core.uncertainties, {quantity: record["uncertainty"]["standard_k1_si"]})
            self.assertEqual(core.raw_artifacts[0].sha256, raw_sha)

        jsonl_path = record_dir / "l4_records.jsonl"
        jsonl_path.write_text(
            "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
            encoding="utf-8",
        )
        intake = l4.load_l4_records(
            jsonl_path,
            archive_root=self.tmp_root,
            require_raw_files_present=True,
            strict=True,
        )
        self.assertTrue(intake.ok)
        self.assertTrue(intake.formal_acceptance, intake.formal_acceptance_blockers)
        self.assertEqual(intake.acceptance_status, l4.ACCEPTANCE_STRICT_FORMAL)
        self.assertEqual(intake.mode, l4.INTAKE_MODE_STRICT)
        self.assertEqual(intake.valid_record_count, 7)
        self.assertEqual(intake.error_count, 0)
        self.assertEqual(intake.warning_count, 0)
        self.assertEqual(len(intake.formally_accepted_records), 7)
        for parsed in intake.formally_accepted_records:
            self.assertEqual(parsed.verification_status, "UNVERIFIED_L4_IMPORT")

        report = validator.validate_records_strict(jsonl_path, self.tmp_root)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["errors"], [])
        self.assertTrue(report["summary"]["formal_acceptance"])
        self.assertEqual(report["summary"]["acceptance_status"], l4.ACCEPTANCE_STRICT_FORMAL)
        self.assertEqual(report["summary"]["raw_checks_hash_verified"], 7)
        self.assertIs(report["summary"]["db_write_performed_by_intake"], False)
        self.assertEqual(report["summary"]["hardware_status"], "NOT_RELEASED")

        # The template file was never modified by these synthetic checks.
        template_sha_after = hashlib.sha256(TEMPLATE_PATH.read_bytes()).hexdigest()
        self.assertEqual(template_sha_before, template_sha_after)

    def test_strict_rejects_tampered_missing_and_synthetic_records(self) -> None:
        raw_relative = "raw/TEST-PKG/r_dc.csv"
        raw_bytes = b"temporary tamper test raw bytes\n"
        raw_sha, raw_size = self._write_raw(raw_relative, raw_bytes)
        base = _fill_record_from_template(self.template_record, "r_dc", raw_relative, raw_sha, raw_size)

        # Tampered hash -> strict hard rejection.
        tampered = copy.deepcopy(base)
        tampered["raw_files"][0]["sha256"] = "a" * 63 + "b"
        validation = l4.validate_l4_record(
            tampered, archive_root=self.tmp_root, require_raw_files_present=True, strict=True
        )
        self.assertFalse(validation.ok)
        self.assertFalse(validation.formal_acceptance)
        self.assertEqual(validation.raw_file_checks[0].status, "HASH_MISMATCH")

        # Missing raw file: preflight is ok but not formal acceptance; strict rejects.
        missing = copy.deepcopy(base)
        missing["raw_files"][0]["path"] = "raw/TEST-PKG/absent.csv"
        missing["raw_files"][0]["sha256"] = "0123456789abcdef" * 4
        preflight = l4.validate_l4_record(
            missing, archive_root=self.tmp_root, require_raw_files_present=False, strict=False
        )
        self.assertTrue(preflight.ok)
        self.assertFalse(preflight.formal_acceptance)
        self.assertEqual(preflight.acceptance_status, l4.ACCEPTANCE_PREFLIGHT_ONLY)
        strict_validation = l4.validate_l4_record(
            missing, archive_root=self.tmp_root, require_raw_files_present=True, strict=True
        )
        self.assertFalse(strict_validation.ok)
        self.assertFalse(strict_validation.formal_acceptance)
        self.assertEqual(strict_validation.raw_file_checks[0].status, "FILE_ABSENT")

        # Synthetic-tagged record is never formally accepted by strict mode.
        synthetic = copy.deepcopy(base)
        synthetic["data_class"] = l4.SYNTHETIC_EXAMPLE_MARKER
        synthetic_validation = l4.validate_l4_record(
            synthetic, archive_root=self.tmp_root, require_raw_files_present=True, strict=True
        )
        self.assertFalse(synthetic_validation.ok)
        self.assertFalse(synthetic_validation.formal_acceptance)

        # A records file carrying TEMPLATE_NOT_MEASUREMENT is refused by the validator.
        records_dir = self.tmp_root / "records"
        records_dir.mkdir(parents=True, exist_ok=True)
        marked = copy.deepcopy(base)
        marked["notes"] = f"{MARKER}: this must never be imported as measured data"
        marked_path = records_dir / "marked.jsonl"
        marked_path.write_text(json.dumps(marked, ensure_ascii=False) + "\n", encoding="utf-8")
        marked_report = validator.validate_records_strict(marked_path, self.tmp_root)
        self.assertFalse(marked_report["ok"])
        self.assertTrue(any(MARKER in error for error in marked_report["errors"]), marked_report["errors"])

        # Passing the template file itself as records must be refused too.
        template_as_records = validator.validate_records_strict(TEMPLATE_PATH, self.tmp_root)
        self.assertFalse(template_as_records["ok"])
        self.assertEqual(template_as_records["summary"].get("source_name"), TEMPLATE_PATH.name)

    def test_validator_rejects_mutated_template_and_csv(self) -> None:
        base = _load_template()
        self.assertTrue(validator.validate_template(base)["ok"])

        def _mutated_errors(mutator: Any) -> list[str]:
            candidate = copy.deepcopy(base)
            mutator(candidate)
            report = validator.validate_template(candidate)
            self.assertFalse(report["ok"], "mutated template unexpectedly passed validation")
            return report["errors"]

        errors = _mutated_errors(lambda t: t["l4_record_template"].__setitem__("value_si", 0.001))
        self.assertTrue(any("l4_record_template.value_si" in e for e in errors), errors)

        errors = _mutated_errors(lambda t: t.__setitem__("artifact_status", "MEASURED_L4"))
        self.assertTrue(any("artifact_status" in e for e in errors), errors)

        errors = _mutated_errors(lambda t: t.__setitem__("energization_authorized", True))
        self.assertTrue(any("energization_authorized" in e for e in errors), errors)

        errors = _mutated_errors(lambda t: t["approval_checklist"][0].__setitem__("approval_state", "APPROVED"))
        self.assertTrue(any("approval_state" in e or "PENDING" in e for e in errors), errors)

        errors = _mutated_errors(lambda t: t.__setitem__("notice", "C:\\Users\\alice\\l4\\package notice"))
        self.assertTrue(any("host path" in e for e in errors), errors)

        errors = _mutated_errors(
            lambda t: t.__setitem__("test_matrix", [r for r in t["test_matrix"] if r["coupon_class"] != "D_transformer"])
        )
        self.assertTrue(any("coupon classes" in e or "target quantities" in e for e in errors), errors)

        errors = _mutated_errors(lambda t: t["l4_record_template"].pop("uncertainty"))
        self.assertTrue(any("l4_record_template" in e for e in errors), errors)

        errors = _mutated_errors(
            lambda t: t["test_matrix"][0].__setitem__("repetitions_planned", 99999)
        )
        self.assertTrue(any("repetitions_planned" in e for e in errors), errors)

        # CSV mutations.
        csv_text = CSV_PATH.read_text(encoding="utf-8-sig")
        self.assertTrue(validator.validate_csv_text(csv_text, base["test_matrix"])["ok"])

        def _mutated_csv(mutator: Any) -> dict[str, Any]:
            reader = csv.DictReader(io.StringIO(csv_text))
            rows = [dict(row) for row in reader]
            fieldnames = list(reader.fieldnames or [])
            mutator(rows)
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            return validator.validate_csv_text(buffer.getvalue(), base["test_matrix"])

        report = _mutated_csv(lambda rows: rows[0].__setitem__("value_si", "0.001"))
        self.assertFalse(report["ok"])
        self.assertTrue(any("value_si" in e for e in report["errors"]), report["errors"])

        report = _mutated_csv(lambda rows: rows[0].__setitem__("slot_status", "MEASURED_L4"))
        self.assertFalse(report["ok"])
        self.assertTrue(any("slot_status" in e for e in report["errors"]), report["errors"])

        report = _mutated_csv(lambda rows: rows[0].__setitem__("notes", "D:\\Temp\\raw.csv"))
        self.assertFalse(report["ok"])
        self.assertTrue(any("host path" in e for e in report["errors"]), report["errors"])

    def test_validator_cli_exit_codes_and_read_only_script(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = validator.main(["--summary-only"])
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "package")
        _assert_no_host_paths_in_strings(self, payload, "cli-output")

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                validator.main(["--records", str(TEMPLATE_PATH)])
        self.assertEqual(ctx.exception.code, 2)

        # Mutated template file -> exit code 1, read-only on the input copy.
        candidate = _load_template()
        candidate["l4_record_template"]["value_si"] = 0.002
        bad_dir = self.tmp_root / "bad_template"
        bad_dir.mkdir(parents=True, exist_ok=True)
        bad_path = bad_dir / "template.json"
        bad_path.write_text(json.dumps(candidate, ensure_ascii=False), encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = validator.main(["--template", str(bad_path), "--skip-csv"])
        self.assertEqual(code, 1)
        payload = json.loads(stdout.getvalue())
        self.assertFalse(payload["ok"])

        # Static read-only guarantee: the validator script never writes or uses a DB.
        source = SCRIPT_PATH.read_text(encoding="utf-8")
        for forbidden in ("sqlite3", "write_text(", "write_bytes(", "json.dump(", ".write(", "subprocess", "socket"):
            self.assertNotIn(forbidden, source, f"validator script must stay read-only/offline; found {forbidden!r}")

        # This test module itself never imports sqlite3 or touches databases.
        test_source = Path(__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"^\s*(?:import|from)\s+sqlite3\b", test_source, flags=re.MULTILINE))
        self.assertNotIn("sqlite" + "3.connect", test_source)


class TestDocumentation(unittest.TestCase):
    def test_doc_exists_and_documents_key_rules(self) -> None:
        self.assertTrue(DOC_PATH.is_file(), f"package doc missing: {DOC_PATH}")
        doc = DOC_PATH.read_text(encoding="utf-8")
        for needle in (
            "TEMPLATE_NOT_MEASUREMENT",
            "NOT_EXECUTED",
            "NOT_RELEASED",
            "l4_package_template_v018.json",
            "l4_package_template_v018.csv",
            "validate_l4_package_v018.py",
            "test_l4_package_template_v018.py",
            "l4_measurements",
            "l4_validation_plan_v015.md",
            "l4_measurement_intake_v016.md",
            "analytical_modules_audit_v017.md",
            "require_raw_files_present=True",
            "archive_root",
            "strict=True",
            "formal_acceptance",
            "UNVERIFIED_L4_IMPORT",
            "STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED",
            "L4_EXPERIMENT",
            "SHA-256",
            "4TP",
            "四线",
            "热电偶",
            "热像",
            "EHS",
            "急停",
            "100 kHz",
            "400 kHz",
            "1 MHz",
            "10 kHz",
            "J1",
            "J10",
            "energization_authorized=false",
            "真实 L4",
        ):
            self.assertIn(needle, doc, f"doc missing required reference: {needle!r}")
        # The companion document itself must not embed absolute host paths.
        for pattern in HOST_PATH_PATTERNS:
            self.assertIsNone(pattern.search(doc), f"host path pattern {pattern.pattern!r} found in doc")

    def test_doc_states_current_l4_zero_and_no_execution(self) -> None:
        doc = DOC_PATH.read_text(encoding="utf-8")
        for needle in ("真实 L4 实测数据仍为 0 条", "L4=0", "未加电", "不构成", "不得加电"):
            self.assertIn(needle, doc)
        lowered = doc.lower()
        self.assertNotIn("fabrication-ready", lowered)
        self.assertNotIn("safe to energize", lowered)


def tearDownModule() -> None:
    for tmp in _AUTOMATIC_TEMP_DIRS:
        try:
            tmp.cleanup()
        except OSError:
            pass
    _AUTOMATIC_TEMP_DIRS.clear()


if __name__ == "__main__":
    unittest.main()
