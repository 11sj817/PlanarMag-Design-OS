#!/usr/bin/env python
"""Offline, read-only validator for the V0.1.8 low-energy L4 experiment package.

Two modes, both strictly offline and read-only (never writes files, never
touches a database, never calls a solver or any instrument):

1. Template mode (default): validates
   ``artifacts/workflows/l4_package_template_v018.json`` and the companion
   ``.csv`` slot tracker:
   * explicit ``TEMPLATE_NOT_MEASUREMENT`` / ``NOT_RELEASED`` labels and
     unapproved-by-default approval gate;
   * no synthetic-example marker, no fabricated measurement numbers (numeric
     leaves are allowed only in the proposed safety envelope and planned
     repetition counts);
   * complete placeholder-only ``l4_record_template`` whose field set matches
     ``L4MeasurementRecord`` / nested models (``extra="forbid"``);
   * record quantity rules identical to ``QUANTITY_SPECS``;
   * required matrix, instrument, raw-package and strict-import sections;
   * no absolute host paths, UNC shares, ``file://`` URIs or POSIX host paths.

2. Records mode (``--records PATH --archive-root DIR``): checks a supposedly
   measured records file with the strict V0.1.6 intake gate
   ``load_l4_records(path, archive_root=..., require_raw_files_present=True)``
   and rejects files carrying template or synthetic markers.  This is the
   only allowed intake route for real data; the template itself is rejected.

Exit codes: 0 = ok, 1 = validation failed, 2 = argument error.
No physical hardware is touched, energized or released by this tool.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from planarmag.experiments import l4_measurements as l4  # noqa: E402

TOOL_NAME = "validate_l4_package_v018"
TEMPLATE_ARTIFACT_TYPE = "L4_LOW_ENERGY_PACKAGE_TEMPLATE_V018"
TEMPLATE_STATUS = "TEMPLATE_NOT_MEASUREMENT"
DEFAULT_TEMPLATE_PATH = ROOT / "artifacts" / "workflows" / "l4_package_template_v018.json"
DEFAULT_CSV_PATH = ROOT / "artifacts" / "workflows" / "l4_package_template_v018.csv"

REQUIRED_APPROVAL_IDS = (
    "user_or_project_lead_written_authorization",
    "independent_engineering_review",
    "test_plan_and_criteria_freeze",
    "lab_ehs_approval",
    "data_management_approval",
    "procurement_or_fab_approval_if_needed",
    "model_or_code_change_approval_if_needed",
)

REQUIRED_TOP_LEVEL_KEYS = (
    "schema_version",
    "artifact_type",
    "artifact_status",
    "contains_real_measurements",
    "notice",
    "companion_document",
    "validation_plan",
    "intake_spec",
    "intake_module",
    "validator_script",
    "hardware_status",
    "energization_authorized",
    "template_status_legend",
    "package_cover_template",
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
    "l4_record_template_notes",
    "strict_import_workflow",
    "limitations",
)

REQUIRED_CSV_COLUMNS = (
    "slot_id",
    "matrix_id",
    "coupon_class",
    "target_quantity",
    "measurement_type",
    "planned_condition",
    "repetitions_planned",
    "criterion_ref",
    "measurement_id",
    "value_si",
    "uncertainty_k1_si",
    "measured_at_utc",
    "raw_files_manifest_ref",
    "slot_status",
    "notes",
)

CSV_EMPTY_RESULT_COLUMNS = (
    "measurement_id",
    "value_si",
    "uncertainty_k1_si",
    "measured_at_utc",
    "raw_files_manifest_ref",
    "notes",
)

REQUIRED_RAW_CSV_TEMPLATES = ("dc_4wire", "ac_4tp", "lcr_short_open", "thermal", "environment_log")
REQUIRED_MANIFEST_FIELDS = ("relative_path", "kind", "size_bytes", "sha256", "description", "captured_at_utc")
REQUIRED_INSTRUMENT_CATEGORIES = (
    "dc_4wire",
    "four_terminal_pair_ac",
    "calibration_references",
    "temperature_measurement",
    "low_energy_source_and_protection",
    "data_capture_and_archive",
)
REQUIRED_CSV_ANALYSIS_FREQUENCIES = ("100 kHz", "400 kHz", "1 MHz", "10 kHz")
STATUS_KEYS = frozenset({"status", "row_status", "slot_status", "registration_status", "record_template_status"})
PLANNED_PRIORITIES = frozenset({"core", "optional", "exploratory"})
ALLOWED_TOP_LEVEL_BOOL_PATHS = frozenset({"contains_real_measurements", "energization_authorized"})

_PLACEHOLDER_RE = re.compile(r"^<[^<>]+>$")
_ALLOWED_PLANNED_INT_PATH_RE = re.compile(r"^test_matrix\[\d+\]\.repetitions_planned$")

# Same host-path patterns as planarmag.experiments.l4_measurements (scanned
# over every string leaf in the template and CSV, including free text).
_WIN_DRIVE_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
_UNC_RE = re.compile(r"\\\\[A-Za-z0-9_.\-$]+\\")
_POSIX_HOST_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-/])/(?:home|Users|users|root|mnt|media|tmp|var|etc|opt|srv|data)/"
)
_FILE_URI_RE = re.compile(r"file://", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _iter_leaves(value: Any, path: str = "") -> list[tuple[str, Any]]:
    """Flatten a JSON-like structure into ``(dotted/indexed path, scalar leaf)``."""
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


def _find_host_path_offenders(value: Any, path: str = "") -> list[str]:
    """Flag absolute host paths, UNC shares, ``file://`` URIs and control chars."""
    offenders: list[str] = []
    if isinstance(value, str):
        if (
            _WIN_DRIVE_RE.search(value)
            or _UNC_RE.search(value)
            or _POSIX_HOST_PREFIX_RE.search(value)
            or _FILE_URI_RE.search(value)
        ):
            offenders.append(f"{path or '<root>'}: absolute host path or file URI is not allowed")
        if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in value):
            offenders.append(f"{path or '<root>'}: control character is not allowed")
    elif isinstance(value, dict):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            offenders.extend(_find_host_path_offenders(item, child))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            offenders.extend(_find_host_path_offenders(item, f"{path}[{idx}]"))
    return offenders


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _strict_json_loads(text: str) -> Any:
    def _reject_constant(token: str) -> Any:
        raise ValueError(f"JSON constant {token!r} is not allowed")

    def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_reject_duplicate_keys)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ---------------------------------------------------------------------------
# Template validation
# ---------------------------------------------------------------------------


def _validate_record_template(record: Any, errors: list[str]) -> None:
    if not isinstance(record, dict):
        errors.append("l4_record_template must be a JSON object")
        return

    expected_top = set(l4.L4MeasurementRecord.model_fields)
    actual_top = set(record)
    if actual_top != expected_top:
        missing = sorted(expected_top - actual_top)
        extra = sorted(actual_top - expected_top)
        errors.append(f"l4_record_template top-level fields mismatch (missing={missing}, extra={extra})")

    nested_models = (
        ("coupon", l4.L4Coupon, record.get("coupon")),
        ("uncertainty", l4.L4Uncertainty, record.get("uncertainty")),
        ("conditions", l4.L4Conditions, record.get("conditions")),
        ("instrument", l4.L4Instrument, record.get("instrument")),
        ("provenance", l4.L4Provenance, record.get("provenance")),
    )
    for label, model, obj in nested_models:
        if not isinstance(obj, dict):
            errors.append(f"l4_record_template.{label} must be a JSON object")
            continue
        expected = set(model.model_fields)
        actual = set(obj)
        if actual != expected:
            errors.append(
                f"l4_record_template.{label} fields mismatch (missing={sorted(expected - actual)}, "
                f"extra={sorted(actual - expected)})"
            )

    conditions = record.get("conditions") if isinstance(record.get("conditions"), dict) else {}
    for label, model, obj in (
        ("conditions.excitation", l4.L4Excitation, conditions.get("excitation")),
        ("conditions.calibration", l4.L4Calibration, conditions.get("calibration")),
        ("unit_conversion", l4.L4UnitConversion, record.get("unit_conversion")),
    ):
        if not isinstance(obj, dict):
            errors.append(f"l4_record_template.{label} must be a JSON object")
            continue
        expected = set(model.model_fields)
        actual = set(obj)
        if actual != expected:
            errors.append(
                f"l4_record_template.{label} fields mismatch (missing={sorted(expected - actual)}, "
                f"extra={sorted(actual - expected)})"
            )

    raw_files = record.get("raw_files")
    if not isinstance(raw_files, list) or not raw_files:
        errors.append("l4_record_template.raw_files must be a non-empty list with one placeholder entry")
    else:
        if len(raw_files) != 1:
            errors.append("l4_record_template.raw_files must contain exactly one placeholder entry")
        first = raw_files[0]
        if not isinstance(first, dict):
            errors.append("l4_record_template.raw_files[0] must be a JSON object")
        else:
            expected = set(l4.L4RawFile.model_fields)
            actual = set(first)
            if actual != expected:
                errors.append(
                    f"l4_record_template.raw_files[0] fields mismatch (missing={sorted(expected - actual)}, "
                    f"extra={sorted(actual - expected)})"
                )

    fixed_values = {
        "schema_version": l4.L4_INTAKE_SCHEMA_VERSION,
        "record_type": l4.L4_RECORD_TYPE,
        "tier": l4.TIER_L4,
        "verification_status": l4.DEFAULT_VERIFICATION_STATUS,
    }
    for path, leaf in _iter_leaves(record):
        if leaf is None:
            continue
        if not isinstance(leaf, str):
            errors.append(
                f"l4_record_template.{path}: must be a placeholder string or null, "
                f"got {type(leaf).__name__} (fabricated numeric/boolean measurement values are forbidden)"
            )
            continue
        root_key = re.split(r"[.\[]", path, maxsplit=1)[0]
        if root_key in fixed_values and "." not in path and "[" not in path:
            if leaf != fixed_values[root_key]:
                errors.append(
                    f"l4_record_template.{path}: fixed rule value must be {fixed_values[root_key]!r}, got {leaf!r}"
                )
            continue
        if not _PLACEHOLDER_RE.fullmatch(leaf):
            errors.append(
                f"l4_record_template.{path}: literal {leaf!r} is neither an allowed fixed rule value "
                "nor a <PLACEHOLDER> (template may not contain fabricated measurement values)"
            )

    validation = l4.validate_l4_record(record)
    if validation.ok:
        errors.append("l4_record_template passed measured-data validation; the template must never be importable")


def validate_template(data: Any) -> dict[str, Any]:
    """Validate the parsed template JSON object. Pure function, no I/O."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(data, dict):
        return {
            "ok": False,
            "tool": TOOL_NAME,
            "mode": "template",
            "errors": ["template top-level must be a JSON object"],
            "warnings": [],
        }

    # --- identity, labels, approval gate -----------------------------------
    if data.get("schema_version") != "0.1.0":
        errors.append("schema_version must be '0.1.0'")
    if data.get("artifact_type") != TEMPLATE_ARTIFACT_TYPE:
        errors.append(f"artifact_type must be {TEMPLATE_ARTIFACT_TYPE!r}")
    if data.get("artifact_status") != TEMPLATE_STATUS:
        errors.append(f"artifact_status must be {TEMPLATE_STATUS!r}")
    if data.get("contains_real_measurements") is not False:
        errors.append("contains_real_measurements must be false")
    if data.get("hardware_status") != "NOT_RELEASED":
        errors.append("hardware_status must be 'NOT_RELEASED'")
    if data.get("energization_authorized") is not False:
        errors.append("energization_authorized must be false (approval pending)")

    missing_keys = [key for key in REQUIRED_TOP_LEVEL_KEYS if key not in data]
    if missing_keys:
        errors.append(f"missing required top-level key(s): {', '.join(missing_keys)}")

    if "records" in data or "example_reference_values" in data:
        errors.append("template must not contain 'records' or 'example_reference_values' keys")

    serialized = json.dumps(data, ensure_ascii=False)
    if l4.SYNTHETIC_EXAMPLE_MARKER in serialized:
        errors.append(
            f"template must not contain the {l4.SYNTHETIC_EXAMPLE_MARKER!r} marker "
            "(reserved for the v016 example; the template uses TEMPLATE_NOT_MEASUREMENT)"
        )

    notice = data.get("notice")
    if not _non_empty_str(notice) or TEMPLATE_STATUS not in notice or "NOT_RELEASED" not in notice:
        errors.append("notice must contain TEMPLATE_NOT_MEASUREMENT, NOT_RELEASED and the no-energization warning")

    if data.get("companion_document") != "docs/workflows/l4_low_energy_experiment_package_v018.md":
        errors.append("companion_document must point to docs/workflows/l4_low_energy_experiment_package_v018.md")
    if data.get("intake_spec") != "docs/workflows/l4_measurement_intake_v016.md":
        errors.append("intake_spec must point to docs/workflows/l4_measurement_intake_v016.md")
    if data.get("intake_module") != "src/planarmag/experiments/l4_measurements.py":
        errors.append("intake_module must point to src/planarmag/experiments/l4_measurements.py")

    # --- host paths, numeric leaves, status labels ---------------------------
    host_offenders = _find_host_path_offenders(data)
    errors.extend(host_offenders)

    for path, leaf in _iter_leaves(data):
        if isinstance(leaf, bool) or _is_number(leaf):
            if path in ALLOWED_TOP_LEVEL_BOOL_PATHS and isinstance(leaf, bool):
                continue
            if path.startswith("safety_envelope_proposed.") or path.startswith(
                "strict_import_workflow.post_import_invariants."
            ):
                continue
            if _ALLOWED_PLANNED_INT_PATH_RE.fullmatch(path) and isinstance(leaf, int) and not isinstance(leaf, bool):
                continue
            errors.append(
                f"{path}: numeric/boolean literal is not allowed outside proposed safety limits "
                "and planned repetition counts (template may not contain fabricated measurement values)"
            )
        if isinstance(leaf, str) and len(leaf) > 4000:
            errors.append(f"{path}: string too long for a compact template ({len(leaf)} chars)")

    for path, leaf in _iter_leaves(data):
        key = path.split(".")[-1]
        if key in STATUS_KEYS and leaf != TEMPLATE_STATUS:
            errors.append(f"{path}: status must be {TEMPLATE_STATUS!r}, got {leaf!r}")
    legend = data.get("template_status_legend")
    if not isinstance(legend, dict) or TEMPLATE_STATUS not in legend:
        errors.append("template_status_legend must explain TEMPLATE_NOT_MEASUREMENT")

    # --- approvals ------------------------------------------------------------
    approvals = data.get("approval_checklist")
    seen_approvals: list[str] = []
    if not isinstance(approvals, list) or not approvals:
        errors.append("approval_checklist must be a non-empty list")
    else:
        for idx, item in enumerate(approvals):
            if not isinstance(item, dict):
                errors.append(f"approval_checklist[{idx}] must be an object")
                continue
            for key in ("approval_id", "required_approval", "approver_role", "evidence_required", "approval_state", "status"):
                if not _non_empty_str(item.get(key)):
                    errors.append(f"approval_checklist[{idx}].{key} must be a non-empty string")
            seen_approvals.append(str(item.get("approval_id")))
            if item.get("approval_state") != "PENDING":
                errors.append(f"approval_checklist[{idx}] must start as PENDING (got {item.get('approval_state')!r})")
            if item.get("status") != TEMPLATE_STATUS:
                errors.append(f"approval_checklist[{idx}].status must be {TEMPLATE_STATUS!r}")
        if tuple(seen_approvals) != REQUIRED_APPROVAL_IDS:
            errors.append(
                f"approval_checklist ids/order must equal {list(REQUIRED_APPROVAL_IDS)}, got {seen_approvals}"
            )

    # --- proposed safety envelope --------------------------------------------
    safety = data.get("safety_envelope_proposed")
    if not isinstance(safety, dict):
        errors.append("safety_envelope_proposed must be an object")
    else:
        if safety.get("status") != TEMPLATE_STATUS:
            errors.append("safety_envelope_proposed.status must be TEMPLATE_NOT_MEASUREMENT")
        if safety.get("approval_state") != "PROPOSED_PENDING_EHS_APPROVAL":
            errors.append("safety_envelope_proposed.approval_state must be PROPOSED_PENDING_EHS_APPROVAL")
        for flag in (
            "requires_current_limit_and_fast_trip",
            "requires_fuse_or_electronic_breaker",
            "requires_emergency_stop_or_main_disconnect",
            "requires_insulation_mat_and_shield",
            "unattended_operation_prohibited",
        ):
            if safety.get(flag) is not True:
                errors.append(f"safety_envelope_proposed.{flag} must be true")
        if safety.get("high_voltage_hipot_or_partial_discharge_in_scope") is not False:
            errors.append("high_voltage_hipot_or_partial_discharge_in_scope must be false (out of low-energy scope)")
        limits = {
            "max_open_circuit_voltage_dc_v": (30, 60),
            "max_open_circuit_voltage_ac_rms_v": (25, 30),
            "max_continuous_power_w": (5, 10),
            "max_peak_power_w": (10, 10),
            "proposed_surface_temp_stop_c": (70, 80),
            "proposed_temperature_rise_stop_k": (40, 50),
            "max_self_heating_for_rtd_measurement_k": (0.5, 1.0),
        }
        for key, (planned_max, hard_max) in limits.items():
            value = safety.get(key)
            if not _is_number(value) or value <= 0 or value > hard_max:
                errors.append(f"safety_envelope_proposed.{key} must be > 0 and <= {hard_max} (proposed limit {planned_max})")
        if (
            _is_number(safety.get("max_continuous_power_w"))
            and _is_number(safety.get("max_peak_power_w"))
            and safety["max_peak_power_w"] < safety["max_continuous_power_w"]
        ):
            errors.append("max_peak_power_w must be >= max_continuous_power_w")
        if not _non_empty_str(safety.get("notes")):
            errors.append("safety_envelope_proposed.notes must be a non-empty string")

    # --- test matrix ------------------------------------------------------------
    matrix = data.get("test_matrix")
    matrix_by_id: dict[str, dict[str, Any]] = {}
    classes_seen: set[str] = set()
    quantities_seen: set[str] = set()
    frequency_text_parts: list[str] = []
    if not isinstance(matrix, list) or not matrix:
        errors.append("test_matrix must be a non-empty list")
    else:
        for idx, row in enumerate(matrix):
            if not isinstance(row, dict):
                errors.append(f"test_matrix[{idx}] must be an object")
                continue
            required_row_keys = (
                "matrix_id",
                "coupon_class",
                "target_quantity",
                "measurement_type",
                "frequency_plan",
                "temperature_plan",
                "repetitions_planned",
                "additional_boundary",
                "reference_models",
                "criterion_ref",
                "priority",
                "row_status",
            )
            missing = [key for key in required_row_keys if key not in row]
            if missing:
                errors.append(f"test_matrix[{idx}] missing key(s): {', '.join(missing)}")
                continue
            mid = row["matrix_id"]
            if not _non_empty_str(mid) or mid in matrix_by_id:
                errors.append(f"test_matrix[{idx}].matrix_id must be a unique non-empty string")
                continue
            matrix_by_id[mid] = row
            if row["coupon_class"] not in {"A_single_foil", "B_stack", "C_via", "D_transformer"}:
                errors.append(f"test_matrix[{idx}].coupon_class is invalid: {row['coupon_class']!r}")
            classes_seen.add(str(row["coupon_class"]))
            quantity = row["target_quantity"]
            spec = l4.QUANTITY_SPECS.get(quantity) if isinstance(quantity, str) else None
            if spec is None:
                errors.append(f"test_matrix[{idx}].target_quantity is unknown: {quantity!r}")
            else:
                quantities_seen.add(quantity)
                if row["measurement_type"] not in spec.measurement_types:
                    errors.append(
                        f"test_matrix[{idx}]: measurement_type {row['measurement_type']!r} is invalid for {quantity!r}"
                    )
            reps = row["repetitions_planned"]
            if isinstance(reps, bool) or not isinstance(reps, int) or not (1 <= reps <= 1000):
                errors.append(f"test_matrix[{idx}].repetitions_planned must be an integer in 1..1000")
            for key in ("frequency_plan", "temperature_plan", "additional_boundary", "reference_models", "criterion_ref"):
                if not _non_empty_str(row[key]):
                    errors.append(f"test_matrix[{idx}].{key} must be a non-empty string")
            if row["priority"] not in PLANNED_PRIORITIES:
                errors.append(f"test_matrix[{idx}].priority must be one of {sorted(PLANNED_PRIORITIES)}")
            if row["row_status"] != TEMPLATE_STATUS:
                errors.append(f"test_matrix[{idx}].row_status must be {TEMPLATE_STATUS!r}")
            frequency_text_parts.append(str(row["frequency_plan"]))
            frequency_text_parts.append(str(row["temperature_plan"]))

        if classes_seen != {"A_single_foil", "B_stack", "C_via", "D_transformer"}:
            errors.append(f"test_matrix must cover all four coupon classes, got {sorted(classes_seen)}")
        if quantities_seen != set(l4.QUANTITY_SPECS):
            errors.append(
                f"test_matrix must cover all target quantities {sorted(l4.QUANTITY_SPECS)}, got {sorted(quantities_seen)}"
            )
        joined_freq = " | ".join(frequency_text_parts)
        for needle in ("0 Hz",) + REQUIRED_CSV_ANALYSIS_FREQUENCIES:
            if needle not in joined_freq:
                errors.append(f"test_matrix frequency/temperature plans must mention {needle!r}")
        joined_all = json.dumps(matrix, ensure_ascii=False)
        for needle in ("room 23", "60 degC"):
            if needle not in joined_all:
                errors.append(f"test_matrix must mention temperature plan {needle!r}")

    # --- instrument / fixture checklist ----------------------------------------
    checklist = data.get("instrument_fixture_checklist")
    categories_seen: set[str] = set()
    if not isinstance(checklist, list) or not checklist:
        errors.append("instrument_fixture_checklist must be a non-empty list")
    else:
        item_ids: list[str] = []
        for idx, item in enumerate(checklist):
            if not isinstance(item, dict):
                errors.append(f"instrument_fixture_checklist[{idx}] must be an object")
                continue
            for key in ("item_id", "category", "requirement", "readiness", "status"):
                if not _non_empty_str(item.get(key)):
                    errors.append(f"instrument_fixture_checklist[{idx}].{key} must be a non-empty string")
            evidence = item.get("evidence_to_record")
            if not isinstance(evidence, list) or not evidence or not all(_non_empty_str(x) for x in evidence):
                errors.append(f"instrument_fixture_checklist[{idx}].evidence_to_record must be a non-empty string list")
            if item.get("status") != TEMPLATE_STATUS:
                errors.append(f"instrument_fixture_checklist[{idx}].status must be {TEMPLATE_STATUS!r}")
            if item.get("readiness") not in {"PENDING", "PENDING_OPTIONAL"}:
                errors.append(f"instrument_fixture_checklist[{idx}].readiness must be PENDING or PENDING_OPTIONAL")
            item_ids.append(str(item.get("item_id")))
            categories_seen.add(str(item.get("category")))
        if len(set(item_ids)) != len(item_ids):
            errors.append("instrument_fixture_checklist item_id values must be unique")
        missing_categories = [c for c in REQUIRED_INSTRUMENT_CATEGORIES if c not in categories_seen]
        if missing_categories:
            errors.append(f"instrument_fixture_checklist missing categories: {missing_categories}")

    # --- raw package template ------------------------------------------------------
    raw = data.get("raw_package_template")
    if not isinstance(raw, dict):
        errors.append("raw_package_template must be an object")
    else:
        if raw.get("status") != TEMPLATE_STATUS:
            errors.append("raw_package_template.status must be TEMPLATE_NOT_MEASUREMENT")
        layout = raw.get("directory_layout")
        if not isinstance(layout, list) or not layout or not all(_non_empty_str(x) for x in layout):
            errors.append("raw_package_template.directory_layout must be a non-empty string list")
        manifest_fields = raw.get("file_manifest_fields")
        if not isinstance(manifest_fields, list) or any(f not in manifest_fields for f in REQUIRED_MANIFEST_FIELDS):
            errors.append(f"raw_package_template.file_manifest_fields must include {list(REQUIRED_MANIFEST_FIELDS)}")
        for key in ("hash_rule", "immutability_rule", "path_rule"):
            if not _non_empty_str(raw.get(key)):
                errors.append(f"raw_package_template.{key} must be a non-empty string")
        hash_rule = str(raw.get("hash_rule", ""))
        if "SHA-256" not in hash_rule or "lowercase" not in hash_rule:
            errors.append("raw_package_template.hash_rule must require lowercase SHA-256")
        if "read-only" not in str(raw.get("immutability_rule", "")):
            errors.append("raw_package_template.immutability_rule must require read-only raw files")
        csv_templates = raw.get("raw_csv_templates")
        if not isinstance(csv_templates, dict):
            errors.append("raw_package_template.raw_csv_templates must be an object")
        else:
            for name in REQUIRED_RAW_CSV_TEMPLATES:
                columns = csv_templates.get(name)
                if not isinstance(columns, list) or not columns or not all(_non_empty_str(c) for c in columns):
                    errors.append(f"raw_package_template.raw_csv_templates.{name} must be a non-empty column list")
                elif len(set(columns)) != len(columns):
                    errors.append(f"raw_package_template.raw_csv_templates.{name} has duplicate columns")
            dc_cols = set(csv_templates.get("dc_4wire", []) or [])
            for col in ("polarity", "zero_offset_v", "current_measured_a", "voltage_measured_v"):
                if col not in dc_cols:
                    errors.append(f"raw_csv_templates.dc_4wire must include column {col!r}")
            ac_cols = set(csv_templates.get("ac_4tp", []) or [])
            for col in ("frequency_hz", "r_s_ohm", "x_s_ohm", "compensation_state"):
                if col not in ac_cols:
                    errors.append(f"raw_csv_templates.ac_4tp must include column {col!r}")
            thermal_cols = set(csv_templates.get("thermal", []) or [])
            for col in ("t_hot_c", "t_ambient_c", "t_thermal_image_c", "power_w", "steady_state_flag"):
                if col not in thermal_cols:
                    errors.append(f"raw_csv_templates.thermal must include column {col!r}")
        test_log_fields = raw.get("test_log_fields")
        if not isinstance(test_log_fields, list) or any(
            f not in test_log_fields for f in ("stop_triggered", "stop_reason", "anomaly_events", "raw_file_list")
        ):
            errors.append("raw_package_template.test_log_fields must include stop_triggered/stop_reason/anomaly_events/raw_file_list")
        env_fields = raw.get("environment_record_fields")
        if not isinstance(env_fields, list) or any(
            f not in env_fields for f in ("timestamp_utc", "room_temperature_c", "relative_humidity_rh", "bench_id")
        ):
            errors.append("raw_package_template.environment_record_fields is incomplete")
        cal_records = raw.get("required_calibration_records")
        if not isinstance(cal_records, list) or not cal_records:
            errors.append("raw_package_template.required_calibration_records must be a non-empty list")

    # --- stop conditions and acceptance/rejection criteria ----------------------
    stops = data.get("stop_conditions")
    if not isinstance(stops, list) or len(stops) < 5 or not all(_non_empty_str(x) for x in stops):
        errors.append("stop_conditions must list at least five explicit stop conditions")
    criteria = data.get("acceptance_rejection_criteria")
    if not isinstance(criteria, dict):
        errors.append("acceptance_rejection_criteria must be an object")
    else:
        if criteria.get("status") != TEMPLATE_STATUS:
            errors.append("acceptance_rejection_criteria.status must be TEMPLATE_NOT_MEASUREMENT")
        if criteria.get("freeze_state") != "PROPOSED_PENDING_ENGINEERING_REVIEW":
            errors.append("acceptance_rejection_criteria.freeze_state must be PROPOSED_PENDING_ENGINEERING_REVIEW")
        for key in ("measurement_system_gate", "consistency_criteria_plan_only", "never"):
            if not _non_empty_str(criteria.get(key)):
                errors.append(f"acceptance_rejection_criteria.{key} must be a non-empty string")
        for key in ("data_validity_reject_if", "decision_rules"):
            value = criteria.get(key)
            if not isinstance(value, list) or not value or not all(_non_empty_str(x) for x in value):
                errors.append(f"acceptance_rejection_criteria.{key} must be a non-empty string list")
        if "NOT_RELEASED" not in str(criteria.get("never", "")):
            errors.append("acceptance_rejection_criteria.never must state NOT_RELEASED")

    # --- record quantity rules match l4_measurements.QUANTITY_SPECS -----------
    rules = data.get("record_quantity_rules")
    if not isinstance(rules, dict):
        errors.append("record_quantity_rules must be an object")
    else:
        if set(rules) != set(l4.QUANTITY_SPECS):
            errors.append(f"record_quantity_rules keys must equal {sorted(l4.QUANTITY_SPECS)}")
        for quantity, spec in l4.QUANTITY_SPECS.items():
            rule = rules.get(quantity)
            if not isinstance(rule, dict):
                errors.append(f"record_quantity_rules.{quantity} must be an object")
                continue
            if rule.get("si_unit") != spec.si_unit:
                errors.append(f"record_quantity_rules.{quantity}.si_unit must be {spec.si_unit!r}")
            if not isinstance(rule.get("measurement_types"), list) or set(rule["measurement_types"]) != set(spec.measurement_types):
                errors.append(
                    f"record_quantity_rules.{quantity}.measurement_types must equal {sorted(spec.measurement_types)}"
                )
            if rule.get("frequency_rule") != spec.frequency_rule:
                errors.append(f"record_quantity_rules.{quantity}.frequency_rule must be {spec.frequency_rule!r}")
            if (
                not isinstance(rule.get("accepted_reported_units"), list)
                or set(rule["accepted_reported_units"]) != set(spec.units)
            ):
                errors.append(
                    f"record_quantity_rules.{quantity}.accepted_reported_units must equal {sorted(spec.units)}"
                )
            if rule.get("sign") != spec.sign:
                errors.append(f"record_quantity_rules.{quantity}.sign must be {spec.sign!r}")

    # --- the placeholder-only L4 record template --------------------------------
    _validate_record_template(data.get("l4_record_template"), errors)
    record_notes = data.get("l4_record_template_notes")
    if not isinstance(record_notes, list) or not record_notes or not all(_non_empty_str(x) for x in record_notes):
        errors.append("l4_record_template_notes must be a non-empty string list")

    # --- strict import workflow ---------------------------------------------------
    workflow = data.get("strict_import_workflow")
    if not isinstance(workflow, dict):
        errors.append("strict_import_workflow must be an object")
    else:
        if workflow.get("status") != TEMPLATE_STATUS:
            errors.append("strict_import_workflow.status must be TEMPLATE_NOT_MEASUREMENT")
        if workflow.get("execution_state") != "NOT_EXECUTED":
            errors.append("strict_import_workflow.execution_state must be NOT_EXECUTED")
        if workflow.get("hardware_status") != "NOT_RELEASED":
            errors.append("strict_import_workflow.hardware_status must be NOT_RELEASED")
        step3 = str(workflow.get("step_3_offline_strict_validate", ""))
        if "--records" not in step3 or "--archive-root" not in step3:
            errors.append("strict_import_workflow.step_3_offline_strict_validate must use --records and --archive-root")
        step4 = str(workflow.get("step_4_python_strict_load", ""))
        if (
            "load_l4_records" not in step4
            or "require_raw_files_present=True" not in step4
            or "archive_root" not in step4
            or "strict=True" not in step4
            or "formal_acceptance" not in step4
        ):
            errors.append(
                "strict_import_workflow.step_4_python_strict_load must call load_l4_records with "
                "archive_root, require_raw_files_present=True, strict=True and check formal_acceptance"
            )
        step6 = str(workflow.get("step_6_observation_compare", ""))
        if "compare_l4_to_reference" not in step6 or "observation_only=True" not in step6:
            errors.append("strict_import_workflow.step_6_observation_compare must describe observation-only compare_l4_to_reference")
        invariants = workflow.get("post_import_invariants")
        expected_invariants = {
            "intake_mode_required": l4.INTAKE_MODE_STRICT,
            "formal_acceptance_status": l4.ACCEPTANCE_STRICT_FORMAL,
            "formal_acceptance_required_for_persist_or_calibration": True,
            "record_verification_status": l4.DEFAULT_VERIFICATION_STATUS,
            "db_write_performed_by_intake": False,
            "calibration_performed": False,
            "model_updated": False,
            "model_status_changed": False,
            "hardware_status": l4.HARDWARE_STATUS,
            "verification_status_effect": "NONE_RECORDS_REMAIN_UNVERIFIED_L4_IMPORT",
        }
        if not isinstance(invariants, dict):
            errors.append("strict_import_workflow.post_import_invariants must be an object")
        else:
            for key, expected in expected_invariants.items():
                if invariants.get(key) != expected:
                    errors.append(f"strict_import_workflow.post_import_invariants.{key} must be {expected!r}")
        for key in ("required_strict_preconditions", "forbidden"):
            value = workflow.get(key)
            if not isinstance(value, list) or not value or not all(_non_empty_str(x) for x in value):
                errors.append(f"strict_import_workflow.{key} must be a non-empty string list")

    # --- limitations ---------------------------------------------------------------
    limitations = data.get("limitations")
    if not isinstance(limitations, list) or not limitations or not all(_non_empty_str(x) for x in limitations):
        errors.append("limitations must be a non-empty string list")
    else:
        joined_limits = " ".join(limitations)
        for needle in (TEMPLATE_STATUS, "NOT_RELEASED", "remain 0"):
            if needle not in joined_limits:
                errors.append(f"limitations must state {needle!r}")

    # --- informational summary -------------------------------------------------------
    summary = {
        "artifact_type": data.get("artifact_type"),
        "artifact_status": data.get("artifact_status"),
        "hardware_status": data.get("hardware_status"),
        "energization_authorized": data.get("energization_authorized"),
        "approval_items": len(approvals) if isinstance(approvals, list) else 0,
        "matrix_rows": len(matrix) if isinstance(matrix, list) else 0,
        "coupon_classes": sorted(classes_seen),
        "quantities": sorted(quantities_seen),
        "instrument_items": len(checklist) if isinstance(checklist, list) else 0,
        "record_template_fields": len(data.get("l4_record_template", {})) if isinstance(data.get("l4_record_template"), dict) else 0,
    }
    return {
        "ok": not errors,
        "tool": TOOL_NAME,
        "mode": "template",
        "errors": errors,
        "warnings": warnings,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# CSV slot-tracker validation
# ---------------------------------------------------------------------------


def validate_csv_text(text: str, matrix_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Validate the template CSV slot tracker against the template test matrix."""
    errors: list[str] = []
    warnings: list[str] = []

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = reader.fieldnames or []
    if tuple(fieldnames) != REQUIRED_CSV_COLUMNS:
        errors.append(f"CSV header must equal {list(REQUIRED_CSV_COLUMNS)}, got {fieldnames}")
    rows = list(reader)
    if not rows:
        errors.append("CSV template must contain the planned slots (no rows found)")

    matrix_by_id = {
        str(row.get("matrix_id")): row
        for row in (matrix_rows or [])
        if isinstance(row, dict) and row.get("matrix_id")
    }
    seen_slots: set[str] = set()
    for idx, row in enumerate(rows, start=2):
        slot_id = (row.get("slot_id") or "").strip()
        matrix_id = (row.get("matrix_id") or "").strip()
        if not slot_id or slot_id in seen_slots:
            errors.append(f"CSV row {idx}: slot_id must be a unique non-empty string")
        seen_slots.add(slot_id)
        if row.get("slot_status") != TEMPLATE_STATUS:
            errors.append(f"CSV row {idx}: slot_status must be {TEMPLATE_STATUS!r}")
        for column in CSV_EMPTY_RESULT_COLUMNS:
            if (row.get(column) or "").strip() != "":
                errors.append(
                    f"CSV row {idx}: result column {column!r} must be empty in the template "
                    "(no fabricated measurement values)"
                )
        if not (row.get("planned_condition") or "").strip():
            errors.append(f"CSV row {idx}: planned_condition must be non-empty")
        if matrix_by_id:
            matrix_row = matrix_by_id.get(matrix_id)
            if matrix_row is None:
                errors.append(f"CSV row {idx}: matrix_id {matrix_id!r} not found in template test_matrix")
            else:
                if slot_id != matrix_id:
                    errors.append(f"CSV row {idx}: slot_id must equal matrix_id {matrix_id!r}")
                for column in ("coupon_class", "target_quantity", "measurement_type"):
                    if (row.get(column) or "").strip() != str(matrix_row.get(column)):
                        errors.append(f"CSV row {idx}: {column} does not match test_matrix row {matrix_id!r}")
                reps = matrix_row.get("repetitions_planned")
                if (row.get("repetitions_planned") or "").strip() != str(reps):
                    errors.append(f"CSV row {idx}: repetitions_planned does not match test_matrix row {matrix_id!r}")
        else:
            warnings.append("CSV validated without a test_matrix reference")
    if matrix_by_id:
        missing = sorted(set(matrix_by_id) - seen_slots)
        extra = sorted(seen_slots - set(matrix_by_id))
        if missing:
            errors.append(f"CSV template is missing slots for matrix rows: {missing}")
        if extra:
            errors.append(f"CSV template has slots without matrix rows: {extra}")

    host_offenders = _find_host_path_offenders(rows)
    errors.extend(host_offenders)

    return {
        "ok": not errors,
        "mode": "csv",
        "errors": errors,
        "warnings": warnings,
        "summary": {"rows": len(rows), "columns": len(fieldnames), "slot_status": TEMPLATE_STATUS},
    }


# ---------------------------------------------------------------------------
# Strict measured-records validation (read-only)
# ---------------------------------------------------------------------------


def validate_records_strict(records_path: str | Path, archive_root: str | Path) -> dict[str, Any]:
    """Strictly validate a measured records file using the V0.1.6 intake gate.

    Read-only: calls ``load_l4_records(..., require_raw_files_present=True)``
    and never writes files or database rows.  Template/synthetic markers in the
    records file are rejected before intake.
    """
    path = Path(records_path)
    root = Path(archive_root)
    errors: list[str] = []
    summary: dict[str, Any] = {}

    if not path.is_file():
        return {
            "ok": False,
            "tool": TOOL_NAME,
            "mode": "records_strict",
            "errors": [f"records file not found: {path.name}"],
            "warnings": [],
            "summary": {},
        }
    if not root.is_dir():
        return {
            "ok": False,
            "tool": TOOL_NAME,
            "mode": "records_strict",
            "errors": ["archive_root must be an existing directory"],
            "warnings": [],
            "summary": {},
        }

    text = path.read_text(encoding="utf-8-sig")
    if TEMPLATE_STATUS in text or l4.SYNTHETIC_EXAMPLE_MARKER in text:
        return {
            "ok": False,
            "tool": TOOL_NAME,
            "mode": "records_strict",
            "errors": [
                "records file contains TEMPLATE_NOT_MEASUREMENT or SYNTHETIC_EXAMPLE_NOT_MEASUREMENT markers; "
                "refused by measured-data intake"
            ],
            "warnings": [],
            "summary": {"source_name": path.name},
        }

    result = l4.load_l4_records(
        path,
        archive_root=root,
        require_raw_files_present=True,
        strict=True,
    )
    intake_summary = result.summary()
    raw_checks = [
        check
        for record in intake_summary.get("records", [])
        for check in record.get("raw_file_checks", [])
    ]
    not_verified = [
        {"path": check.get("path"), "status": check.get("status")}
        for check in raw_checks
        if check.get("status") != "HASH_VERIFIED"
    ]
    ok = bool(result.formal_acceptance) and not not_verified
    if not_verified:
        errors.append(f"{len(not_verified)} raw file check(s) not HASH_VERIFIED")
    if not result.formal_acceptance:
        errors.append(
            "strict intake formal acceptance not achieved: "
            + (", ".join(result.formal_acceptance_blockers[:8]) or "unknown")
        )
    summary = {
        "source_name": intake_summary.get("source_name"),
        "format": intake_summary.get("format"),
        "mode": intake_summary.get("mode"),
        "strict": intake_summary.get("strict"),
        "ok": intake_summary.get("ok"),
        "formal_acceptance": intake_summary.get("formal_acceptance"),
        "acceptance_status": intake_summary.get("acceptance_status"),
        "formal_acceptance_blockers": intake_summary.get("formal_acceptance_blockers"),
        "record_count": intake_summary.get("record_count"),
        "valid_record_count": intake_summary.get("valid_record_count"),
        "error_count": intake_summary.get("error_count"),
        "warning_count": intake_summary.get("warning_count"),
        "raw_checks_hash_verified": len(raw_checks) - len(not_verified),
        "raw_checks_not_verified": not_verified,
        "verification_status_effect": "NONE_RECORDS_REMAIN_UNVERIFIED_L4_IMPORT",
        "hardware_status": l4.HARDWARE_STATUS,
        "db_write_performed_by_intake": False,
    }
    errors.extend(result.batch_errors)
    for record in intake_summary.get("records", []):
        for message in record.get("errors", []):
            errors.append(f"{record.get('measurement_id')}: {message}")
    warnings = list(result.batch_warnings)
    for record in intake_summary.get("records", []):
        for message in record.get("warnings", []):
            warnings.append(f"{record.get('measurement_id')}: {message}")

    return {
        "ok": ok,
        "tool": TOOL_NAME,
        "mode": "records_strict",
        "errors": errors,
        "warnings": warnings,
        "summary": summary,
        "records": intake_summary.get("records", []),
    }


# ---------------------------------------------------------------------------
# File-level helpers and CLI
# ---------------------------------------------------------------------------


def validate_template_file(template_path: str | Path = DEFAULT_TEMPLATE_PATH) -> dict[str, Any]:
    path = Path(template_path)
    if not path.is_file():
        return {
            "ok": False,
            "tool": TOOL_NAME,
            "mode": "template",
            "errors": [f"template file not found: {path.name}"],
            "warnings": [],
        }
    try:
        data = _strict_json_loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        return {
            "ok": False,
            "tool": TOOL_NAME,
            "mode": "template",
            "errors": [f"invalid strict JSON in {path.name}: {exc}"],
            "warnings": [],
        }
    return validate_template(data)


def validate_package_files(
    template_path: str | Path = DEFAULT_TEMPLATE_PATH,
    csv_path: str | Path | None = DEFAULT_CSV_PATH,
) -> dict[str, Any]:
    """Validate the template JSON and (optionally) the CSV slot tracker."""
    template_report = validate_template_file(template_path)
    errors = list(template_report["errors"])
    warnings = list(template_report["warnings"])
    csv_report: dict[str, Any] | None = None
    matrix_rows: list[dict[str, Any]] | None = None
    try:
        parsed = _strict_json_loads(Path(template_path).read_text(encoding="utf-8-sig"))
        if isinstance(parsed, dict) and isinstance(parsed.get("test_matrix"), list):
            matrix_rows = parsed["test_matrix"]
    except (OSError, ValueError):
        matrix_rows = None

    if csv_path is not None:
        csv_file = Path(csv_path)
        if not csv_file.is_file():
            errors.append(f"CSV template not found: {csv_file.name}")
        else:
            try:
                csv_text = csv_file.read_text(encoding="utf-8-sig")
            except OSError as exc:
                errors.append(f"cannot read CSV template {csv_file.name}: {exc.__class__.__name__}")
            else:
                csv_report = validate_csv_text(csv_text, matrix_rows)
                errors.extend([f"csv: {msg}" for msg in csv_report["errors"]])
                warnings.extend([f"csv: {msg}" for msg in csv_report["warnings"]])

    ok = template_report["ok"] and (csv_report is None or csv_report["ok"]) and not errors
    return {
        "ok": ok,
        "tool": TOOL_NAME,
        "mode": "package",
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "template": template_report.get("summary", {}),
            "csv": csv_report.get("summary") if csv_report is not None else None,
        },
        "template_report": template_report,
        "csv_report": csv_report,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline, read-only validator for the V0.1.8 low-energy L4 experiment package template."
    )
    parser.add_argument("--template", help="path to l4_package_template_v018.json (default: bundled template)")
    parser.add_argument("--csv", help="path to l4_package_template_v018.csv (default: bundled CSV)")
    parser.add_argument("--skip-csv", action="store_true", help="validate only the JSON template")
    parser.add_argument("--records", help="measured records JSON/JSONL to validate in strict mode (read-only)")
    parser.add_argument("--archive-root", help="read-only archive root containing the raw files (required with --records)")
    parser.add_argument("--summary-only", action="store_true", help="omit per-record details from the printed report")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.records is not None:
        if args.archive_root is None:
            parser.error("--records requires --archive-root (strict mode; read-only)")
        if args.template is not None or args.csv is not None:
            parser.error("--records cannot be combined with --template/--csv")
        report = validate_records_strict(args.records, args.archive_root)
        if args.summary_only:
            report = {k: v for k, v in report.items() if k != "records"}
    else:
        if args.skip_csv and args.csv is not None:
            parser.error("--skip-csv cannot be combined with --csv")
        if args.records is None and args.archive_root is not None:
            parser.error("--archive-root is only valid together with --records")
        template_path = args.template or DEFAULT_TEMPLATE_PATH
        csv_path = None if args.skip_csv else (args.csv or DEFAULT_CSV_PATH)
        report = validate_package_files(template_path, csv_path)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
