"""Offline tests for the independent read-only Maxwell 3D via-coupon validator.

All fixtures are synthetic JSON documents created in temporary directories; no
real Maxwell result, no AEDT session and no repository artifact is required or
modified.  The V0.1.4-style fixture mirrors ``via3d_live_summary.json`` and the
campaign fixture mirrors the ``maxwell_via3d_validation_v1`` summary produced
by ``scripts/run_maxwell_via_validation.py`` (read-only schema compatibility).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_maxwell_via_results.py"
DEFAULT_OUTPUT = ROOT / "artifacts" / "validation" / "maxwell_via_validation_summary.json"
REAL_V014_SUMMARY = ROOT / "artifacts" / "maxwell_via3d" / "via3d_live_summary.json"
REAL_V015_DIR = ROOT / "artifacts" / "maxwell_via3d_validation"

_spec = importlib.util.spec_from_file_location("validate_maxwell_via_results_under_test", SCRIPT)
validator = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules[_spec.name] = validator
_spec.loader.exec_module(validator)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=True), encoding="utf-8")


def _success_postchecks(total_mesh_elements: int = 179101) -> dict:
    return {
        "solve_completed": {
            "passed": True,
            "required": True,
            "detail": "analyze_returned=True, setup.is_solved=True, solve_completed=True",
        },
        "normal_completion_message": {
            "passed": True,
            "required": True,
            "detail": "AEDT messages contain 'Normal completion of simulation' with no [error]/execution-error entries",
            "normal_completion_found": True,
            "error_message_count": 0,
            "messages_error": None,
        },
        "adaptive_mesh_converged": {
            "passed": True,
            "required": True,
            "detail": "No 'Adaptive Passes did not converge' warning; profile has 'Adaptive Passes converged' and >=1 pass",
            "adaptive_passes_recorded": 2,
            "non_convergence_warning_present": False,
            "profile_converged_footnote": True,
        },
        "mesh_statistics_captured": {
            "passed": True,
            "required": True,
            "detail": "export_mesh_stats parsed total element count and top_copper tetrahedra",
            "total_mesh_elements": total_mesh_elements,
            "top_copper_tets": 31085,
        },
        "raw_loss_points_complete": {
            "passed": True,
            "required": True,
            "detail": "Raw solver .sd SolidLoss SL(<W>) present, consistent and positive for every requested frequency",
        },
        "r_ac_finite_positive": {
            "passed": True,
            "required": True,
            "detail": "Derived R_ac = 2*SolidLoss/I_peak^2 finite and positive",
        },
        "pyaedt_sd_unit_crosscheck": {
            "passed": True,
            "required": False,
            "detail": {"available": True, "consistent": True, "raw_over_pyaedt_ratio": 1.0},
        },
    }


def _result_row(frequency_hz: float, r_ac_ohm: float, *, mesh_elements: int | None = None, mesh_max_length_m: float | None = None) -> dict:
    loss_w = r_ac_ohm / 2.0  # I_peak = 1 A, peak phasor: R_ac = 2 P / I^2
    row = {
        "frequency_hz": frequency_hz,
        "raw_solid_loss_w": loss_w,
        "source": [f"via3d_coupon_EC.results/DV57_SOL20_f{frequency_hz:.0f}.sd"],
        "amplitude_a": 1.0,
        "amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
        "loss_convention": "R_ac = 2*P_solid_w/I_peak^2 (time-average loss, peak phasor)",
        "r_ac_equivalent_ohm": r_ac_ohm,
        "r_dc_naive_segments_ohm": 0.0025108102652911645,
        "r_ac_over_r_dc_naive": r_ac_ohm / 0.0025108102652911645,
    }
    if mesh_elements is not None:
        row["mesh_elements"] = mesh_elements
    if mesh_max_length_m is not None:
        row["mesh_max_length_m"] = mesh_max_length_m
    return row


def _raw_extraction(rows: list[dict]) -> dict:
    entries = []
    raw_points = []
    sd_files = []
    seen_sd: set[str] = set()
    for row in rows:
        f = float(row["frequency_hz"])
        loss = float(row["raw_solid_loss_w"])
        src = row["source"][0]
        entries.append({"frequency_hz": f, "solid_loss_w": loss, "dielectric_loss_w": 0.0, "core_loss_w": 0.0})
        raw_points.append(
            {
                "frequency_hz": f,
                "solid_loss_w": loss,
                "duplicate_count": 1,
                "consistent": True,
                "sources": [src],
            }
        )
        sd_full = f"pmdos_via3d_coupon.aedtresults/{src}"
        if sd_full not in seen_sd:
            seen_sd.add(sd_full)
            sd_files.append(
                {
                    "relative_path": sd_full,
                    "size_bytes": 148,
                    "sha256": hashlib.sha256(sd_full.encode("utf-8")).hexdigest(),
                    "entries": [{"frequency_hz": f, "solid_loss_w": loss, "dielectric_loss_w": 0.0, "core_loss_w": 0.0}],
                }
            )
    single = len(rows) == 1
    return {
        "authoritative_source": "solver raw *.sd SolidLoss SL(<watts>); SI time-average watts",
        "results_root_exists": True,
        "sd_files": sd_files,
        "raw_points": raw_points,
        "indexed_loss_table_entries": [],
        "notes": [],
        "pyaedt_vs_raw_unit_crosscheck": {
            "available": single,
            "pyaedt_value": rows[0]["raw_solid_loss_w"] if single else None,
            "raw_w": rows[0]["raw_solid_loss_w"] if single else None,
            "raw_over_pyaedt_ratio": 1.0 if single else None,
            "relative_difference": 0.0 if single else None,
            "consistent": True if single else None,
            "note": "synthetic",
        },
    }


def _live_doc(
    *,
    frequency_hz: float = 100000.0,
    r_ac_ohm: float = 0.002416328138,
    mesh_elements: int = 179101,
    mesh_max_length_m: float = 2.0e-4,
    status: str = "UNVERIFIED_LIVE",
    verified_live: bool = False,
    run_id: str = "synthetic_run",
) -> dict:
    row = _result_row(frequency_hz, r_ac_ohm)
    loss = row["raw_solid_loss_w"]
    return {
        "schema_version": "maxwell_via3d_live_v1",
        "run_id": run_id,
        "status": status,
        "status_reason": "synthetic test fixture",
        "verified_live": verified_live,
        "is_solver_result": False,
        "has_live_loss_result": True,
        "source_tier": "L3_MAXWELL_3D_LIVE",
        "hardware_release_status": "NOT_RELEASED",
        "solver": "Ansys Maxwell 3D EddyCurrent (PyAEDT) live attempt",
        "generated_at_utc": "2026-12-28T05:18:43+00:00",
        "model": {
            "scope": "TWO_LAYER_COPPER_STRIPS_WITH_VERTICAL_PLATED_VIA_BARRELS_COUPON_NOT_A_TRANSFORMER_NO_CAPTURE_PADS",
            "config": {
                "project_name": "pmdos_via3d_coupon",
                "design_name": "via3d_coupon_EC",
                "solution_type": "EddyCurrent",
                "setup_name": "Setup_EC_via3d",
                "aedt_version": "2026.1",
                "non_graphical": True,
                "top_copper_thickness_m": 3.5e-05,
                "top_copper_width_m": 0.003,
                "top_copper_length_m": 0.012,
                "bottom_copper_thickness_m": 3.5e-05,
                "bottom_copper_width_m": 0.003,
                "bottom_copper_length_m": 0.012,
                "via_finished_diameter_m": 0.0003,
                "via_plating_thickness_m": 2.5e-05,
                "via_barrel_length_m": 0.0016,
                "via_layout": "2via",
                "via_pitch_m": 0.001,
                "via_pitch_y_m": None,
                "via_centers_m": [[0.0055, 0.0], [0.0065, 0.0]],
                "copper_material_name": "copper_via3d",
                "copper_conductivity_s_per_m": 58000000.0,
                "frequencies_hz": [frequency_hz],
                "current_rms_a": 1.0,
                "maximum_passes": 12,
                "minimum_passes": 1,
                "percent_error": 1.0,
                "mesh_max_length_m": mesh_max_length_m,
                "mesh_max_elements": 150000,
                "cores": 4,
            },
            "material": {
                "name": "copper_via3d",
                "conductivity_s_per_m_set": 58000000.0,
                "conductivity_s_per_m_readback": 58000000.0,
            },
        },
        "operating_point": {
            "frequencies_hz": [frequency_hz],
            "current_amplitude_a": 1.0,
            "config_field_name": "current_rms_a",
            "applied_amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
            "r_ac_formula": "R_ac = 2*P_solid/I_peak^2",
            "note": "synthetic test fixture",
        },
        "setup": {
            "name": "Setup_EC_via3d",
            "requested": {"Frequency": f"{frequency_hz / 1e3:g}kHz", "MaximumPasses": 12, "MinimumPasses": 1, "PercentError": 1.0},
            "mesh_operation": {
                "enabled": True,
                "name": "Length_Copper",
                "maximum_length_m": mesh_max_length_m,
                "maximum_elements": 150000,
            },
        },
        "solve": {
            "attempted": True,
            "analyze_called": True,
            "analyze_calls": 1,
            "analyze_returned": True,
            "is_solved": True,
            "solve_completed": True,
            "runner_status": "UNVERIFIED_LIVE",
            "aedt_messages": [
                "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine."
            ],
            "messages_error": None,
            "profile_entries": [{"key": "Setup_EC_via3d", "status": "Normal Completion"}],
            "profile_error": None,
            "runner_error": None,
        },
        "mesh_and_convergence": {
            "statistics": {
                "total_mesh_elements": mesh_elements,
                "objects": {"top_copper": {"num_tets": 31085}},
            },
            "statistics_raw_text": f"Maxwell 3D Mesh Statistics\nTotal number of mesh elements: {mesh_elements}\n",
            "profile_file": "pmdos_via3d_coupon.aedtresults/via3d_coupon_EC.results/DV57_S18_V0.profile",
            "adaptive_passes": [
                {"pass": 1, "tetrahedra": 137227},
                {"pass": 2, "tetrahedra": mesh_elements},
            ],
            "profile_converged_footnote": True,
            "adaptive_converged_warning_present": False,
            "convergence_text_tail": (
                "Number of Passes\nCompleted : 2\nMaximum : 12\nMinimum : 1\n"
                "Criterion : Energy Error/Delta Energy (%)\nTarget : (1, 1)\nCurrent : (0.029817, 0.10037)\n"
            ),
            "mesh_convergence_study_performed": False,
        },
        "raw_extraction": _raw_extraction([row]),
        "results": [row],
        "postchecks": _success_postchecks(mesh_elements),
        "failed_postchecks": [],
        "postchecks_not_performed": ["synthetic"],
        "limitations": ["synthetic test fixture; hardware NOT_RELEASED"],
        "raw_cleanup": {
            "workdir": "D:/Temp/example",
            "removed": True,
            "status": "deleted_after_hash_manifest",
            "deleted_file_count": 3,
            "total_bytes_deleted": 123,
            "deleted_files": [{"relative_path": "a", "size_bytes": 1, "sha256": "0" * 64}],
        },
    }


def _flat_multi_point_doc(points: list[dict]) -> dict:
    """V0.1.4-style single record with multiple result rows (per-row mesh fields)."""
    rows = [
        _result_row(p["frequency_hz"], p["r_ac_ohm"], mesh_elements=p["mesh_elements"], mesh_max_length_m=p.get("mesh_max_length_m"))
        for p in points
    ]
    for row, p in zip(rows, points):
        row["source"] = [
            f"via3d_coupon_EC.results/DV57_SOL20_f{int(p['frequency_hz'])}_m{int(p['mesh_elements'])}.sd"
        ]
    doc = _live_doc(
        frequency_hz=points[0]["frequency_hz"],
        r_ac_ohm=points[0]["r_ac_ohm"],
        mesh_elements=points[0].get("root_mesh_elements", 179101),
    )
    doc["model"]["config"]["frequencies_hz"] = [p["frequency_hz"] for p in points]
    doc["operating_point"]["frequencies_hz"] = [p["frequency_hz"] for p in points]
    doc["results"] = rows
    doc["raw_extraction"] = _raw_extraction(rows)
    return doc


# ---------------------------------------------------------------------------
# V0.1.5 campaign-style fixtures (schema of run_maxwell_via_validation.py)
# ---------------------------------------------------------------------------


def _case_record(
    case_id: str,
    *,
    frequency_hz: float,
    r_ac_ohm: float,
    mesh_elements: int,
    mesh_max_length_mm: float,
    mesh_level: str = "fine",
    required: bool = True,
    case_status: str = "SOLVED",
    solved: bool = True,
    with_evidence: bool = True,
) -> dict:
    row = _result_row(frequency_hz, r_ac_ohm)
    row["source"] = [f"via3d_coupon_EC.results/DV57_SOL20_{case_id}.sd"]
    rows = [row] if (with_evidence and solved) else []
    mesh_max_length_m = mesh_max_length_mm * 1.0e-3
    postchecks = _success_postchecks(mesh_elements) if rows else {}
    if case_status in {"NOT_RUN", "SKIPPED_BUDGET"}:
        # Mirrors skipped_case_record() in scripts/run_maxwell_via_validation.py:
        # no solve / mesh / raw evidence blocks at all.
        return {
            "case_id": case_id,
            "frequency_hz": frequency_hz,
            "frequency_khz": frequency_hz / 1e3,
            "mesh_level": mesh_level,
            "required": bool(required),
            "purpose": "synthetic test case",
            "mesh_max_length_mm": mesh_max_length_mm,
            "mesh_max_elements": 300000 if mesh_level == "fine" else 150000,
            "case_status": case_status,
            "solved": False,
            "explicit_solver_error": False,
            "postchecks_passed": False,
            "failed_postchecks": ["not_executed"],
            "failure_reason": None,
            "skipped_reason": "synthetic skip",
            "results": [],
            "postchecks": {},
            "raw_cleanup": None,
        }
    geometry_mesh_settings = {
        "project_name": "pmdos_via3d_coupon",
        "design_name": "via3d_coupon_EC",
        "setup_name": "Setup_EC_via3d",
        "aedt_version_requested": "2026.1",
        "non_graphical": True,
        "frequency_hz": frequency_hz,
        "current_amplitude_a": 1.0,
        "current_field_name": "current_rms_a",
        "current_applied_convention": "peak_phasor_AEDT_assign_current_numeric",
        "mesh_max_length_m": mesh_max_length_m,
        "mesh_max_length_mm": mesh_max_length_mm,
        "mesh_max_elements": 300000 if mesh_level == "fine" else 150000,
        "mesh_operation": {
            "name": "Length_Copper",
            "maximum_length": f"{mesh_max_length_mm:.12g}mm",
            "maximum_elements": 300000 if mesh_level == "fine" else 150000,
        },
        "maximum_passes": 12,
        "minimum_passes": 1,
        "percent_error": 1.0,
        "model_units_readback": "mm",
        "setup_props_readback": {"Frequency": f"{frequency_hz / 1e3:g}kHz", "MaximumPasses": 12, "MinimumPasses": 1, "PercentError": 1.0},
        "nodes_note": "synthetic fixture",
    }
    record = {
        "case_id": case_id,
        "frequency_hz": frequency_hz,
        "frequency_khz": frequency_hz / 1e3,
        "mesh_level": mesh_level,
        "required": required,
        "purpose": "synthetic test case",
        "mesh_max_length_mm": mesh_max_length_mm,
        "mesh_max_elements": 300000 if mesh_level == "fine" else 150000,
        "case_status": case_status,
        "solved": solved,
        "explicit_solver_error": False,
        "postchecks_passed": bool(rows),
        "failed_postchecks": [],
        "failure_reason": None,
        "started_at_utc": "2026-12-28T12:00:00+00:00",
        "finished_at_utc": "2026-12-28T12:03:00+00:00",
        "elapsed_s": 180.0,
        "geometry_mesh_settings": geometry_mesh_settings,
        "solve": {
            "attempted": True,
            "analyze_called": True,
            "analyze_calls": 1,
            "analyze_returned": True if rows else None,
            "is_solved": True if rows else None,
            "solve_completed": bool(rows),
            "runner_status": "UNVERIFIED_LIVE" if rows else "FAILED",
            "solve_s": 130.0,
            "aedt_messages_tail": (
                [
                    "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine."
                ]
                if rows
                else []
            ),
            "messages_error": None,
            "profile_entries": [{"key": "Setup_EC_via3d", "status": "Normal Completion"}] if rows else [],
            "profile_error": None,
            "runner_error": None if rows else "RuntimeError: synthetic case failure",
            "runner_error_stage": None if rows else "analyze",
            "api_call_count": 30 if rows else 5,
            "api_call_sequence": ["m3d.analyze"] if rows else [],
        },
        "mesh_and_convergence": {
            "statistics": {"total_mesh_elements": mesh_elements, "objects": {"top_copper": {"num_tets": 31085}}} if rows else {"total_mesh_elements": None, "objects": {}},
            "statistics_raw_text": f"Maxwell 3D Mesh Statistics\nTotal number of mesh elements: {mesh_elements}\n" if rows else "",
            "profile_file": "pmdos_via3d_coupon.aedtresults/via3d_coupon_EC.results/DV57_S18_V0.profile" if rows else None,
            "profile_files": ["x.profile"] if rows else [],
            "adaptive_passes": [{"pass": 1, "tetrahedra": 137227}, {"pass": 2, "tetrahedra": mesh_elements}] if rows else [],
            "profile_converged_footnote": True if rows else None,
            "adaptive_converged_warning_present": False,
            "convergence": {"available": bool(rows), "completed_passes": 2 if rows else 0},
            "convergence_text_tail": (
                "Number of Passes\nCompleted : 2\nMaximum : 12\nMinimum : 1\n"
                "Criterion : Energy Error/Delta Energy (%)\nTarget : (1, 1)\nCurrent : (0.029817, 0.10037)\n"
                if rows
                else ""
            ),
            "mesh_convergence_study_role": "per-case mesh; campaign mesh convergence computed in summary.mesh_convergence",
        },
        "postprocess": {},
        "raw_extraction": _raw_extraction(rows) if rows else {},
        "results": rows,
        "postchecks": postchecks,
        "checkpoints": [],
        "child_log_tail": [],
        "harness": {
            "timed_out": False,
            "process_cleanup_ok": True,
            "leftover_pids": {},
            "child_exit_code": 0,
        },
        "raw_cleanup": {
            "workdir": "D:/Temp/example_case",
            "removed": True,
            "status": "deleted_after_hash_manifest",
            "deleted_file_count": 3,
            "total_bytes_deleted": 123,
        },
    }
    if case_status in {"NOT_RUN", "SKIPPED_BUDGET"}:
        record["results"] = []
        record["postchecks"] = {}
        record["failed_postchecks"] = ["not_executed"]
        record["failure_reason"] = None
        record["skipped_reason"] = "synthetic skip"
    return record


def _campaign_doc(
    cases: list[dict],
    *,
    status: str = "UNVERIFIED_LIVE",
    campaign_complete: bool = True,
    derived_all_passed: bool | None = None,
) -> dict:
    if derived_all_passed is None:
        derived_all_passed = status == "VERIFIED_LIVE_BENCHMARK"
    verified = status == "VERIFIED_LIVE_BENCHMARK"
    return {
        "schema_version": "maxwell_via3d_validation_v1",
        "run_id": "synthetic_validation_campaign",
        "status": status,
        "status_reason": "synthetic test fixture",
        "verified_live_benchmark": verified,
        "verified_live": verified,
        "is_solver_result": any(c.get("solved") is True for c in cases),
        "has_live_loss_result": any(c.get("solved") is True for c in cases),
        "campaign_complete": bool(campaign_complete),
        "hardware_release_status": "NOT_RELEASED",
        "source_tier": "L3_MAXWELL_3D_LIVE",
        "solver": "Ansys Maxwell 3D EddyCurrent (PyAEDT) live validation campaign",
        "generated_at_utc": "2026-12-28T12:10:00+00:00",
        "geometry": {
            "stackup_mm": {"top_copper_thickness_mm": 0.035},
            "via_array": {"layout": "2via", "via_count": 2},
            "material": {"name": "copper_via3d", "conductivity_s_per_m": 58000000.0},
            "excitation": {
                "current_field_name": "current_rms_a",
                "amplitude_a": 1.0,
                "applied_amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
                "r_ac_formula": "R_ac = 2*P_solid/I_peak^2 (time-average loss, peak phasor)",
            },
        },
        "cases": cases,
        # Derived/self-reported blocks that the independent validator must not
        # trust: they are intentionally populated from the claimed result only.
        "mesh_convergence": {
            "criterion": "synthetic derived block",
            "tolerance_relative": 0.05,
            "all_passed": bool(derived_all_passed),
            "per_frequency": {
                "100k": {"passed": bool(derived_all_passed), "abs_relative_change": 0.001, "coarse": {"r_ac_equivalent_ohm": 0.0024, "total_mesh_elements": 179101}, "fine": {"r_ac_equivalent_ohm": 0.002416, "total_mesh_elements": 300000}},
                "400k": {"passed": bool(derived_all_passed), "abs_relative_change": 0.001, "coarse": {"r_ac_equivalent_ohm": 0.0029, "total_mesh_elements": 179101}, "fine": {"r_ac_equivalent_ohm": 0.00292, "total_mesh_elements": 300000}},
            },
        },
        "frequency_trend": {"passed": bool(derived_all_passed), "direction": "increasing" if derived_all_passed else "not_confirmed_increasing"},
        "reproducibility": {"performed": False, "required": False, "passed": None},
        "comparison_to_v014": {
            "reference_r_ac_mohm": 2.4163,
            "cases": [{"case_id": "100k_fine", "frequency_hz": 100000.0, "r_ac_mohm": 2.4163, "relative_difference_vs_v014": 0.0}],
        },
        "criteria": {"thresholds": {"mesh_convergence_max_abs_relative_change": 0.05}, "all_passed": bool(derived_all_passed), "evaluations": {}},
        "reference_v014": {
            "available": True,
            "frequency_hz": 100000.0,
            "r_ac_equivalent_ohm": 0.002416328138,
            "raw_solid_loss_w": 0.001208164069,
            "total_mesh_elements": 179101,
            "status": "UNVERIFIED_LIVE",
        },
        "raw_cleanup_total": {"all_removed": True, "deleted_file_count": 9, "total_bytes_deleted": 369},
        "process_cleanup": {"cleanup_ok": True, "temp_cleanup_ok": True, "leftover_pids": {}},
        "limitations": ["synthetic test fixture; hardware NOT_RELEASED"],
    }


def _standard_campaign_cases(
    *,
    r_100k_fine: float = 0.002416328138,
    r_400k_coarse: float = 0.00290,
    r_400k_fine: float = 0.00292,
    fine_elements: int = 300000,
    coarse_elements: int = 180000,
) -> list[dict]:
    return [
        _case_record(
            "400k_coarse",
            frequency_hz=400000.0,
            r_ac_ohm=r_400k_coarse,
            mesh_elements=coarse_elements,
            mesh_max_length_mm=0.2,
            mesh_level="coarse",
        ),
        _case_record(
            "100k_fine",
            frequency_hz=100000.0,
            r_ac_ohm=r_100k_fine,
            mesh_elements=fine_elements,
            mesh_max_length_mm=0.1,
            mesh_level="fine",
        ),
        _case_record(
            "400k_fine",
            frequency_hz=400000.0,
            r_ac_ohm=r_400k_fine,
            mesh_elements=fine_elements,
            mesh_max_length_mm=0.1,
            mesh_level="fine",
        ),
    ]


def _run_cli(args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def _checks_by_id(file_result: dict) -> dict[str, dict]:
    return {c["id"]: c for c in file_result["checks"]}


class TestMaxwellViaValidation(unittest.TestCase):
    def test_v014_style_single_frequency_100khz_is_unverified_live_and_readonly(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc_path = tmp / "via3d_live_summary.json"
            _write_json(doc_path, _live_doc())
            out_path = tmp / "summary.json"
            before_hash = _sha256(doc_path)
            before_mtime = doc_path.stat().st_mtime_ns
            default_before = _sha256(DEFAULT_OUTPUT) if DEFAULT_OUTPUT.exists() else None

            proc = _run_cli(["--via-summary", str(doc_path), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "UNVERIFIED_LIVE")
            self.assertEqual(summary["counts"]["unverified_live"], 1)
            self.assertEqual(summary["counts"]["verified"], 0)
            self.assertEqual(summary["counts"]["failed"], 0)
            f = summary["files"][0]
            self.assertEqual(f["status"], "UNVERIFIED_LIVE")
            self.assertEqual(f["file"], doc_path.name)
            self.assertEqual(f["sha256"], before_hash)
            checks = _checks_by_id(f)
            for cid in (
                "json_parse",
                "result_points",
                "numeric_values",
                "r_ac_finite_positive",
                "solve_evidence",
                "normal_completion",
                "adaptive_convergence",
                "mesh_statistics",
                "raw_sd_source",
                "raw_loss_consistency",
                "amplitude_convention_peak",
                "r_ac_peak_arithmetic",
                "hardware_release_status",
                "declared_status_not_failed",
                "claim_consistency",
                "frequency_list_consistency",
            ):
                self.assertEqual(checks[cid]["status"], "PASS", msg=f"{cid}: {checks[cid]}")
            self.assertEqual(checks["frequency_coverage"]["status"], "UNVERIFIED")
            self.assertFalse(checks["frequency_coverage"]["observed"]["multi_frequency_verified"])
            self.assertEqual(checks["frequency_coverage"]["observed"]["missing_frequencies_hz"], [400000.0])
            self.assertEqual(checks["mesh_convergence"]["status"], "UNVERIFIED")
            self.assertEqual(checks["mesh_convergence"]["observed"]["n_distinct_mesh_levels"], 1)
            self.assertIsNone(checks["mesh_convergence"]["observed"]["max_relative_change"])
            self.assertEqual(f["coverage"]["frequencies"]["frequencies_hz"], [100000.0])
            self.assertEqual(f["coverage"]["mesh"]["mesh_levels"][0]["mesh_elements"], 179101)
            self.assertEqual(f["points"][0]["r_ac_ohm"], 0.002416328138)
            self.assertTrue(f["points"][0]["core_checks_passed"])
            self.assertTrue(any("400000" in m for m in f["missing_evidence"]))
            self.assertTrue(any("mesh convergence" in m for m in f["missing_evidence"]))
            self.assertEqual(f["errors"], [])
            self.assertEqual(summary["aggregate_groups"][0]["status"], "UNVERIFIED_LIVE")
            self.assertEqual(summary["thresholds"]["mesh_relative_change_max"], 0.05)
            self.assertEqual(summary["thresholds"]["required_frequencies_hz"], [100000.0, 400000.0])
            # input untouched (content + mtime) and repo default output not written
            self.assertEqual(_sha256(doc_path), before_hash)
            self.assertEqual(doc_path.stat().st_mtime_ns, before_mtime)
            if default_before is None:
                self.assertFalse(DEFAULT_OUTPUT.exists())
            else:
                self.assertEqual(_sha256(DEFAULT_OUTPUT), default_before)

    def test_multi_frequency_with_single_mesh_is_unverified_live_not_verified(self):
        # Two campaign-style cases at 100 kHz and 400 kHz but the SAME mesh level
        # (same total element count): multi-frequency coverage passes, mesh
        # convergence cannot be verified -> UNVERIFIED_LIVE, never VERIFIED.
        cases = [
            _case_record("100k_fine", frequency_hz=100000.0, r_ac_ohm=0.002416328138, mesh_elements=300000, mesh_max_length_mm=0.1, mesh_level="fine"),
            _case_record("400k_fine", frequency_hz=400000.0, r_ac_ohm=0.00292, mesh_elements=300000, mesh_max_length_mm=0.1, mesh_level="fine"),
        ]
        doc = _campaign_doc(cases, status="UNVERIFIED_LIVE")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            p = tmp / "via3d_validation_summary.json"
            out_path = tmp / "out.json"
            _write_json(p, doc)
            proc = _run_cli(["--via-summary", str(p), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "UNVERIFIED_LIVE")
            f = summary["files"][0]
            self.assertEqual(f["status"], "UNVERIFIED_LIVE")
            checks = _checks_by_id(f)
            self.assertEqual(checks["frequency_coverage"]["status"], "PASS")
            self.assertEqual(checks["mesh_convergence"]["status"], "UNVERIFIED")
            self.assertEqual(checks["mesh_convergence"]["observed"]["n_distinct_mesh_levels"], 1)
            self.assertEqual(checks["mesh_convergence"]["observed"]["mesh_levels"][0]["mesh_elements"], 300000)
            for cid in ("solve_evidence", "normal_completion", "adaptive_convergence", "mesh_statistics", "raw_sd_source", "raw_loss_consistency", "amplitude_convention_peak", "r_ac_peak_arithmetic", "claim_consistency"):
                self.assertEqual(checks[cid]["status"], "PASS", msg=f"{cid}: {checks[cid]}")
            self.assertEqual(summary["aggregate_groups"][0]["status"], "UNVERIFIED_LIVE")

    def test_multi_frequency_multi_mesh_within_tolerance_verified(self):
        doc = _campaign_doc(_standard_campaign_cases(), status="VERIFIED_LIVE_BENCHMARK")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            p = tmp / "via3d_validation_summary.json"
            out_path = tmp / "out.json"
            _write_json(p, doc)
            before_hash = _sha256(p)
            before_mtime = p.stat().st_mtime_ns
            proc = _run_cli(["--via-summary", str(p), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "VERIFIED")
            self.assertEqual(summary["counts"]["verified"], 1)
            self.assertEqual(summary["counts"]["failed"], 0)
            f = summary["files"][0]
            self.assertEqual(f["status"], "VERIFIED")
            checks = _checks_by_id(f)
            self.assertEqual(checks["frequency_coverage"]["status"], "PASS")
            self.assertEqual(checks["mesh_convergence"]["status"], "PASS")
            self.assertEqual(checks["campaign_cases_status"]["status"], "PASS")
            self.assertEqual(checks["claim_consistency"]["status"], "PASS")
            for cid in (
                "solve_evidence",
                "normal_completion",
                "adaptive_convergence",
                "mesh_statistics",
                "raw_sd_source",
                "raw_loss_consistency",
                "amplitude_convention_peak",
                "r_ac_peak_arithmetic",
                "postchecks_consistent",
                "hardware_release_status",
            ):
                self.assertEqual(checks[cid]["status"], "PASS", msg=f"{cid}: {checks[cid]}")
            mesh_obs = checks["mesh_convergence"]["observed"]
            self.assertEqual(mesh_obs["n_distinct_mesh_levels"], 2)
            self.assertGreater(mesh_obs["max_relative_change"], 0.0)
            self.assertLessEqual(mesh_obs["max_relative_change"], 0.05)
            # only the 400 kHz pair shares two mesh levels among campaign cases
            self.assertEqual(len(mesh_obs["comparisons"]), 1)
            self.assertEqual(mesh_obs["comparisons"][0]["frequency_hz"], 400000.0)
            self.assertEqual(len(f["points"]), 3)
            self.assertEqual(summary["aggregate_groups"][0]["status"], "VERIFIED")
            self.assertEqual(_sha256(p), before_hash)
            self.assertEqual(p.stat().st_mtime_ns, before_mtime)

            # Same data with a stricter --mesh-tolerance (0.001 < ~0.0068) -> FAILED.
            out_strict = tmp / "out_strict.json"
            proc2 = _run_cli(["--via-summary", str(p), "--output", str(out_strict), "--mesh-tolerance", "0.001"])
            self.assertEqual(proc2.returncode, 1, msg=proc2.stdout + "\n" + proc2.stderr)
            summary2 = json.loads(out_strict.read_text(encoding="utf-8"))
            self.assertEqual(summary2["overall_status"], "FAILED")
            self.assertEqual(summary2["thresholds"]["mesh_relative_change_max"], 0.001)
            f2 = summary2["files"][0]
            self.assertEqual(f2["status"], "FAILED")
            checks2 = _checks_by_id(f2)
            self.assertEqual(checks2["mesh_convergence"]["status"], "FAIL")
            self.assertEqual(checks2["claim_consistency"]["status"], "FAIL")
            self.assertTrue(any("mesh_convergence" in e for e in f2["errors"]))

            # Mesh variation above the default 5 % tolerance -> FAILED.
            bad_doc = _campaign_doc(_standard_campaign_cases(r_400k_fine=0.0034), status="UNVERIFIED_LIVE")
            p_bad = tmp / "bad_mesh.json"
            _write_json(p_bad, bad_doc)
            res_bad = validator.validate_file(p_bad)
            self.assertEqual(res_bad["status"], "FAILED")
            checks_bad = _checks_by_id(res_bad)
            self.assertEqual(checks_bad["mesh_convergence"]["status"], "FAIL")
            self.assertGreater(checks_bad["mesh_convergence"]["observed"]["max_relative_change"], 0.05)

    def test_flat_multi_point_results_rows_with_per_row_mesh_fields_verified(self):
        points = [
            {"frequency_hz": 100000.0, "r_ac_ohm": 0.00240, "mesh_elements": 180000, "mesh_max_length_m": 2.0e-4},
            {"frequency_hz": 100000.0, "r_ac_ohm": 0.0024163, "mesh_elements": 300000, "mesh_max_length_m": 1.0e-4},
            {"frequency_hz": 400000.0, "r_ac_ohm": 0.00290, "mesh_elements": 180000, "mesh_max_length_m": 2.0e-4},
            {"frequency_hz": 400000.0, "r_ac_ohm": 0.00292, "mesh_elements": 300000, "mesh_max_length_m": 1.0e-4},
        ]
        doc = _flat_multi_point_doc(points)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            p = tmp / "flat_multi.json"
            out_path = tmp / "out.json"
            _write_json(p, doc)
            proc = _run_cli(["--via-summary", str(p), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            f = summary["files"][0]
            self.assertEqual(f["status"], "VERIFIED")
            checks = _checks_by_id(f)
            self.assertEqual(checks["frequency_coverage"]["status"], "PASS")
            self.assertEqual(checks["mesh_convergence"]["status"], "PASS")
            self.assertEqual(len(checks["mesh_convergence"]["observed"]["comparisons"]), 2)
            self.assertEqual(len(f["points"]), 4)
            self.assertEqual(sorted(p["mesh_elements"] for p in f["points"] if p["frequency_hz"] == 100000.0), [180000, 300000])

    def test_optional_skipped_case_allowed_but_required_skipped_or_failed_not_verified(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)

            # (a) optional fourth case skipped by budget -> required coverage complete -> VERIFIED
            cases = _standard_campaign_cases()
            cases.append(
                _case_record(
                    "100k_coarse_repro",
                    frequency_hz=100000.0,
                    r_ac_ohm=0.002416328138,
                    mesh_elements=179101,
                    mesh_max_length_mm=0.2,
                    mesh_level="coarse",
                    required=False,
                    case_status="SKIPPED_BUDGET",
                    solved=False,
                    with_evidence=False,
                )
            )
            doc = _campaign_doc(cases, status="VERIFIED_LIVE_BENCHMARK")
            p_ok = tmp / "campaign_optional_skipped.json"
            out_ok = tmp / "out_ok.json"
            _write_json(p_ok, doc)
            proc = _run_cli(["--via-summary", str(p_ok), "--output", str(out_ok)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            f_ok = json.loads(out_ok.read_text(encoding="utf-8"))["files"][0]
            self.assertEqual(f_ok["status"], "VERIFIED")
            self.assertEqual(_checks_by_id(f_ok)["campaign_cases_status"]["status"], "PASS")
            self.assertEqual(len(f_ok["points"]), 3)

            # (b) required case skipped -> partial UNVERIFIED_LIVE
            cases_b = _standard_campaign_cases()
            cases_b[0]["required"] = True
            cases_b[0]["case_status"] = "NOT_RUN"
            cases_b[0]["solved"] = False
            cases_b[0]["results"] = []
            cases_b[0]["postchecks"] = {}
            cases_b[0]["failed_postchecks"] = ["not_executed"]
            doc_b = _campaign_doc(cases_b, status="UNVERIFIED_LIVE", campaign_complete=False)
            p_b = tmp / "campaign_required_skipped.json"
            _write_json(p_b, doc_b)
            res_b = validator.validate_file(p_b)
            self.assertEqual(res_b["status"], "UNVERIFIED_LIVE")
            checks_b = _checks_by_id(res_b)
            self.assertEqual(checks_b["campaign_cases_status"]["status"], "UNVERIFIED")
            self.assertEqual(checks_b["mesh_convergence"]["status"], "UNVERIFIED")  # only fine level remains

            # (c) required case FAILED -> FAILED (no false VERIFIED)
            cases_c = _standard_campaign_cases()
            cases_c[1] = _case_record(
                "100k_fine",
                frequency_hz=100000.0,
                r_ac_ohm=0.002416328138,
                mesh_elements=300000,
                mesh_max_length_mm=0.1,
                mesh_level="fine",
                required=True,
                case_status="FAILED",
                solved=False,
                with_evidence=False,
            )
            doc_c = _campaign_doc(cases_c, status="FAILED")
            p_c = tmp / "campaign_required_failed.json"
            _write_json(p_c, doc_c)
            res_c = validator.validate_file(p_c)
            self.assertEqual(res_c["status"], "FAILED")
            checks_c = _checks_by_id(res_c)
            self.assertEqual(checks_c["campaign_cases_status"]["status"], "FAIL")
            self.assertEqual(checks_c["declared_status_not_failed"]["status"], "FAIL")

    def test_self_claimed_verified_without_evidence_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)

            # (a) single-frequency doc claims VERIFIED_LIVE / verified_live=true
            doc_a = _live_doc(status="VERIFIED_LIVE", verified_live=True)
            p_a = tmp / "self_claim_single_freq.json"
            out_a = tmp / "out_a.json"
            _write_json(p_a, doc_a)
            proc = _run_cli(["--via-summary", str(p_a), "--output", str(out_a)])
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_a.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "FAILED")
            f = summary["files"][0]
            self.assertEqual(f["status"], "FAILED")
            checks = _checks_by_id(f)
            self.assertEqual(checks["claim_consistency"]["status"], "FAIL")
            self.assertFalse(checks["claim_consistency"]["observed"]["unsupported_claims"] == [])
            self.assertEqual(checks["frequency_coverage"]["status"], "UNVERIFIED")
            self.assertEqual(checks["mesh_convergence"]["status"], "UNVERIFIED")

            # (b) multi-frequency + single-mesh campaign claims VERIFIED_LIVE_BENCHMARK
            cases = [
                _case_record("100k_fine", frequency_hz=100000.0, r_ac_ohm=0.002416328138, mesh_elements=300000, mesh_max_length_mm=0.1, mesh_level="fine"),
                _case_record("400k_fine", frequency_hz=400000.0, r_ac_ohm=0.00292, mesh_elements=300000, mesh_max_length_mm=0.1, mesh_level="fine"),
            ]
            doc_b = _campaign_doc(cases, status="VERIFIED_LIVE_BENCHMARK")
            p_b = tmp / "self_claim_single_mesh.json"
            _write_json(p_b, doc_b)
            res_b = validator.validate_file(p_b)
            self.assertEqual(res_b["status"], "FAILED")
            checks_b = _checks_by_id(res_b)
            self.assertEqual(checks_b["mesh_convergence"]["status"], "UNVERIFIED")
            self.assertEqual(checks_b["claim_consistency"]["status"], "FAIL")

            # (c) derived mesh_convergence block claims all_passed=true while the
            # actual case points violate the 5 % mesh tolerance -> FAILED.
            bad_cases = _standard_campaign_cases(r_400k_coarse=0.0025, r_400k_fine=0.0032)
            doc_c = _campaign_doc(bad_cases, status="VERIFIED_LIVE_BENCHMARK", derived_all_passed=True)
            p_c = tmp / "self_claim_bad_mesh_derived_ok.json"
            _write_json(p_c, doc_c)
            res_c = validator.validate_file(p_c)
            self.assertEqual(res_c["status"], "FAILED")
            checks_c = _checks_by_id(res_c)
            self.assertEqual(checks_c["mesh_convergence"]["status"], "FAIL")
            self.assertEqual(checks_c["claim_consistency"]["status"], "FAIL")

    def test_tampering_and_missing_core_evidence_fails(self):
        base = _live_doc()

        def tamper(case_name: str, mutate, expected_failed_check: str) -> None:
            with self.subTest(case=case_name), tempfile.TemporaryDirectory() as td:
                doc = copy.deepcopy(base)
                mutate(doc)
                p = Path(td) / "tampered.json"
                _write_json(p, doc)
                res = validator.validate_file(p)
                self.assertEqual(res["status"], "FAILED", msg=str(res["missing_evidence"]))
                checks = _checks_by_id(res)
                check = checks[expected_failed_check]
                self.assertEqual(check["status"], "FAIL", msg=f"{expected_failed_check}: {check}")
                return res

        # R_ac tampered (loss unchanged) -> peak arithmetic check fails
        def m_rac(d):
            d["results"][0]["r_ac_equivalent_ohm"] *= 1.10
        tamper("r_ac_tampered", m_rac, "r_ac_peak_arithmetic")

        # loss and R_ac both tampered consistently but raw .sd / raw point unchanged
        def m_loss(d):
            d["results"][0]["raw_solid_loss_w"] *= 1.10
            d["results"][0]["r_ac_equivalent_ohm"] *= 1.10
        tamper("loss_tampered_vs_raw_sd", m_loss, "raw_loss_consistency")

        # raw .sd provenance advertised in mW -> fail
        def m_mw(d):
            d["raw_extraction"]["authoritative_source"] = "solver raw *.sd SolidLoss SL(<mW>); mW display values"
        tamper("raw_units_mw", m_mw, "raw_sd_source")

        # PyAEDT vs raw unit crosscheck inconsistent (ratio ~0.001) -> fail
        def m_ratio(d):
            d["raw_extraction"]["pyaedt_vs_raw_unit_crosscheck"]["raw_over_pyaedt_ratio"] = 0.001
            d["raw_extraction"]["pyaedt_vs_raw_unit_crosscheck"]["consistent"] = False
        tamper("unit_crosscheck_inconsistent", m_ratio, "raw_sd_source")

        # missing .sd file provenance -> fail
        def m_sd(d):
            d["raw_extraction"]["sd_files"] = []
        tamper("sd_files_missing", m_sd, "raw_sd_source")

        # RMS-only convention declared -> fail
        def m_rms(d):
            d["operating_point"]["applied_amplitude_convention"] = "rms"
            d["results"][0]["amplitude_convention"] = "rms"
        tamper("rms_convention", m_rms, "amplitude_convention_peak")

        # missing peak convention
        def m_conv(d):
            d["operating_point"].pop("applied_amplitude_convention")
            d["results"][0].pop("amplitude_convention")
        tamper("peak_convention_missing", m_conv, "amplitude_convention_peak")

        # solve evidence false
        def m_solved(d):
            d["solve"]["is_solved"] = False
        tamper("is_solved_false", m_solved, "solve_evidence")

        def m_analyze(d):
            d["solve"]["analyze_returned"] = False
        tamper("analyze_returned_false", m_analyze, "solve_evidence")

        # normal completion message and profile entry removed
        def m_normal(d):
            d["solve"]["aedt_messages"] = []
            d["solve"]["profile_entries"] = []
            d["postchecks"]["normal_completion_message"]["passed"] = False
        tamper("normal_completion_missing", m_normal, "normal_completion")

        # solver error text recorded despite is_solved true
        def m_error(d):
            d["solve"]["aedt_messages"].append("Project: x, [error] Engine Detected Error")
        tamper("solver_error_text", m_error, "normal_completion")

        # adaptive warning / non-convergence
        def m_adaptive(d):
            d["mesh_and_convergence"]["adaptive_converged_warning_present"] = True
        tamper("adaptive_warning", m_adaptive, "adaptive_convergence")

        # mesh statistics inconsistency between statistics and postcheck
        def m_mesh(d):
            d["postchecks"]["mesh_statistics_captured"]["total_mesh_elements"] = 123456
        tamper("mesh_statistics_conflict", m_mesh, "mesh_statistics")

        # raw extraction block missing entirely
        def m_raw_missing(d):
            d.pop("raw_extraction")
        tamper("raw_extraction_missing", m_raw_missing, "raw_sd_source")

        # hardware release status wrongly promoted
        def m_hw(d):
            d["hardware_release_status"] = "RELEASED"
        tamper("hardware_released_claim", m_hw, "hardware_release_status")

        # declared failed status
        def m_failed(d):
            d["status"] = "FAILED"
        tamper("declared_failed", m_failed, "declared_status_not_failed")

    def test_missing_fields_non_finite_and_invalid_json(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # non-finite R_ac (NaN) and non-finite loss (Inf) and negative R_ac
            for name, mutate, expected_check in (
                ("nan_r_ac", lambda d: d["results"][0].__setitem__("r_ac_equivalent_ohm", float("nan")), "r_ac_finite_positive"),
                ("inf_loss", lambda d: d["results"][0].__setitem__("raw_solid_loss_w", float("inf")), "numeric_values"),
                ("neg_r_ac", lambda d: d["results"][0].__setitem__("r_ac_equivalent_ohm", -0.002), "r_ac_finite_positive"),
                ("zero_r_ac", lambda d: d["results"][0].__setitem__("r_ac_equivalent_ohm", 0.0), "r_ac_finite_positive"),
                ("missing_results", lambda d: d.__setitem__("results", []), "result_points"),
            ):
                with self.subTest(name=name):
                    doc = _live_doc()
                    mutate(doc)
                    p = tmp / f"{name}.json"
                    _write_json(p, doc)
                    res = validator.validate_file(p)
                    self.assertEqual(res["status"], "FAILED", msg=name)
                    self.assertEqual(_checks_by_id(res)[expected_check]["status"], "FAIL", msg=name)

            # malformed JSON
            bad_dir = tmp / "bad_json_dir"
            bad_dir.mkdir()
            bad_file = bad_dir / "broken.json"
            bad_file.write_text("{not valid json", encoding="utf-8")
            out_bad = tmp / "bad_out.json"
            proc = _run_cli(["--input-dir", str(bad_dir), "--output", str(out_bad)])
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_bad.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "FAILED")
            f = summary["files"][0]
            self.assertEqual(f["status"], "FAILED")
            self.assertEqual(f["checks"][0]["id"], "json_parse")
            self.assertEqual(f["checks"][0]["status"], "FAIL")
            self.assertTrue(f["errors"])

            # empty directory -> UNVERIFIED exit 2
            empty_dir = tmp / "empty"
            empty_dir.mkdir()
            out_empty = tmp / "empty_out.json"
            proc_empty = _run_cli(["--input-dir", str(empty_dir), "--output", str(out_empty)])
            self.assertEqual(proc_empty.returncode, 2, msg=proc_empty.stdout + "\n" + proc_empty.stderr)
            summary_empty = json.loads(out_empty.read_text(encoding="utf-8"))
            self.assertEqual(summary_empty["overall_status"], "UNVERIFIED")
            self.assertEqual(summary_empty["files"], [])
            self.assertEqual(summary_empty["counts"]["failed"], 0)
            self.assertTrue(any("no JSON files" in p or "no via summary" in p for p in summary_empty["problems"]))

            # missing directory -> UNVERIFIED exit 2
            missing_dir = tmp / "does_not_exist"
            out_missing = tmp / "missing_out.json"
            proc_missing = _run_cli(["--input-dir", str(missing_dir), "--output", str(out_missing)])
            self.assertEqual(proc_missing.returncode, 2, msg=proc_missing.stdout + "\n" + proc_missing.stderr)
            summary_missing = json.loads(out_missing.read_text(encoding="utf-8"))
            self.assertEqual(summary_missing["overall_status"], "UNVERIFIED")
            self.assertTrue(any("input directory not found" in p for p in summary_missing["problems"]))

            # explicitly requested but missing summary file -> FAILED exit 1
            out_missing_file = tmp / "missing_file_out.json"
            proc_missing_file = _run_cli(["--via-summary", str(tmp / "nope.json"), "--output", str(out_missing_file)])
            self.assertEqual(proc_missing_file.returncode, 1, msg=proc_missing_file.stdout + "\n" + proc_missing_file.stderr)
            summary_missing_file = json.loads(out_missing_file.read_text(encoding="utf-8"))
            self.assertEqual(summary_missing_file["overall_status"], "FAILED")
            self.assertEqual(summary_missing_file["files"][0]["status"], "FAILED")
            self.assertEqual(summary_missing_file["files"][0]["kind"], "missing_file")

    def test_directory_scan_aggregates_per_run_summaries_and_handles_auxiliary(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "maxwell_via3d_validation"
            in_dir.mkdir()
            specs = [
                ("run_100k_coarse.json", 100000.0, 0.00240, 179101, 2.0e-4),
                ("run_100k_fine.json", 100000.0, 0.0024163, 300000, 1.0e-4),
                ("run_400k_coarse.json", 400000.0, 0.00290, 179101, 2.0e-4),
                ("run_400k_fine.json", 400000.0, 0.00292, 300000, 1.0e-4),
            ]
            hashes = {}
            mtimes = {}
            for name, freq, rac, elements, max_len in specs:
                p = in_dir / name
                _write_json(
                    p,
                    _live_doc(frequency_hz=freq, r_ac_ohm=rac, mesh_elements=elements, mesh_max_length_m=max_len, run_id=name),
                )
                hashes[name] = _sha256(p)
                mtimes[name] = p.stat().st_mtime_ns
            manifest = in_dir / "session_cleanup_manifest.json"
            _write_json(
                manifest,
                {
                    "schema_version": "maxwell_via3d_live_v1",
                    "record_type": "cleanup_manifest",
                    "created_at_utc": "2026-12-28T12:20:00+00:00",
                    "hardware_release_status": "NOT_RELEASED",
                    "removed_workdirs": [{"workdir": "D:/Temp/example", "removed": True, "deleted_file_count": 3}],
                },
            )
            hashes[manifest.name] = _sha256(manifest)
            mtimes[manifest.name] = manifest.stat().st_mtime_ns
            out_path = tmp / "summary.json"
            proc = _run_cli(["--input-dir", str(in_dir), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "VERIFIED")
            self.assertEqual(summary["counts"]["verified"], 0)
            self.assertEqual(summary["counts"]["unverified_live"], 4)
            self.assertEqual(summary["counts"]["auxiliary"], 1)
            self.assertEqual(summary["counts"]["failed"], 0)
            via_files = [f for f in summary["files"] if f["kind"] == "via_summary"]
            aux_files = [f for f in summary["files"] if f["kind"] == "auxiliary"]
            self.assertEqual(len(via_files), 4)
            self.assertEqual(len(aux_files), 1)
            self.assertEqual(aux_files[0]["file"], "session_cleanup_manifest.json")
            self.assertEqual(aux_files[0]["status"], "UNVERIFIED")
            for f in via_files:
                self.assertEqual(f["status"], "UNVERIFIED_LIVE")
                checks = _checks_by_id(f)
                self.assertEqual(checks["frequency_coverage"]["status"], "UNVERIFIED")
                self.assertEqual(checks["mesh_convergence"]["status"], "UNVERIFIED")
            self.assertEqual(len(summary["aggregate_groups"]), 1)
            group = summary["aggregate_groups"][0]
            self.assertEqual(group["status"], "VERIFIED")
            self.assertEqual(sorted(group["files"]), sorted(name for name, *_ in specs))
            gchecks = {c["id"]: c for c in group["checks"]}
            self.assertEqual(gchecks["frequency_coverage"]["status"], "PASS")
            self.assertEqual(gchecks["mesh_convergence"]["status"], "PASS")
            self.assertEqual(len(gchecks["mesh_convergence"]["observed"]["comparisons"]), 2)
            self.assertLessEqual(gchecks["mesh_convergence"]["observed"]["max_relative_change"], 0.05)
            # all inputs untouched
            for name in hashes:
                path = in_dir / name
                self.assertEqual(_sha256(path), hashes[name])
                self.assertEqual(path.stat().st_mtime_ns, mtimes[name])

            # Repeatable --via-summary form, plus one good campaign summary,
            # plus the V0.1.4-style partial summary + auxiliary manifest.
            campaign_path = tmp / "via3d_validation_summary.json"
            _write_json(campaign_path, _campaign_doc(_standard_campaign_cases(), status="VERIFIED_LIVE_BENCHMARK"))
            mixed_dir = tmp / "mixed"
            mixed_dir.mkdir()
            _write_json(mixed_dir / "old_v014_style_100k.json", _live_doc(run_id="old_100k"))
            _write_json(mixed_dir / "session_cleanup_manifest.json", {"record_type": "cleanup_manifest", "removed_workdirs": [{"removed": True}]})
            out_mixed = tmp / "mixed_out.json"
            proc2 = _run_cli(
                [
                    "--via-summary",
                    str(campaign_path),
                    "--via-summary",
                    str(mixed_dir / "old_v014_style_100k.json"),
                    "--input-dir",
                    str(mixed_dir),
                    "--output",
                    str(out_mixed),
                ]
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stdout + "\n" + proc2.stderr)
            summary_mixed = json.loads(out_mixed.read_text(encoding="utf-8"))
            self.assertEqual(summary_mixed["overall_status"], "VERIFIED")
            self.assertEqual(summary_mixed["counts"]["verified"], 1)
            self.assertEqual(summary_mixed["counts"]["unverified_live"], 1)
            self.assertEqual(summary_mixed["counts"]["auxiliary"], 1)
            self.assertEqual(summary_mixed["counts"]["failed"], 0)

            # auxiliary record that falsely claims VERIFIED fails
            bad_dir = tmp / "bad_aux"
            bad_dir.mkdir()
            _write_json(
                bad_dir / "probe.json",
                {
                    "record_type": "exploratory_probe",
                    "status": "VERIFIED_LIVE",
                    "verified_live": True,
                    "derived": {"r_ac_total_ohm": 1.5e-4},
                },
            )
            out_aux = tmp / "bad_aux_out.json"
            proc3 = _run_cli(["--input-dir", str(bad_dir), "--output", str(out_aux)])
            self.assertEqual(proc3.returncode, 1, msg=proc3.stdout + "\n" + proc3.stderr)
            summary_aux = json.loads(out_aux.read_text(encoding="utf-8"))
            self.assertEqual(summary_aux["overall_status"], "FAILED")
            self.assertEqual(summary_aux["files"][0]["status"], "FAILED")
            self.assertEqual(_checks_by_id(summary_aux["files"][0])["auxiliary_no_verified_claim"]["status"], "FAIL")

    def test_output_path_cannot_overwrite_input_file(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            p = tmp / "via3d_live_summary.json"
            _write_json(p, _live_doc())
            before = _sha256(p)
            proc = _run_cli(["--via-summary", str(p), "--output", str(p)])
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + "\n" + proc.stderr)
            self.assertEqual(_sha256(p), before)
            self.assertTrue(p.exists())

            # Inside a scanned directory, an existing non-validator input file at
            # the --output path must never be overwritten.
            in_dir = tmp / "dir_case"
            in_dir.mkdir()
            real_input = in_dir / "summary_target.json"
            _write_json(real_input, _live_doc())
            before2 = _sha256(real_input)
            proc2 = _run_cli(["--input-dir", str(in_dir), "--output", str(real_input)])
            self.assertEqual(proc2.returncode, 2, msg=proc2.stdout + "\n" + proc2.stderr)
            self.assertEqual(_sha256(real_input), before2)
            self.assertTrue(real_input.exists())

    def test_real_v014_summary_is_unverified_live_and_untouched_if_present(self):
        if not REAL_V014_SUMMARY.is_file():
            self.skipTest("artifacts/maxwell_via3d/via3d_live_summary.json not present")
        before_hash = _sha256(REAL_V014_SUMMARY)
        before_mtime = REAL_V014_SUMMARY.stat().st_mtime_ns
        res = validator.validate_file(REAL_V014_SUMMARY)
        self.assertEqual(res["status"], "UNVERIFIED_LIVE", msg=str(res["errors"]))
        checks = _checks_by_id(res)
        self.assertEqual(checks["frequency_coverage"]["status"], "UNVERIFIED")
        self.assertFalse(checks["frequency_coverage"]["observed"]["multi_frequency_verified"])
        self.assertEqual(checks["frequency_coverage"]["observed"]["frequencies_hz"], [100000.0])
        self.assertEqual(checks["mesh_convergence"]["status"], "UNVERIFIED")
        self.assertEqual(checks["mesh_convergence"]["observed"]["n_distinct_mesh_levels"], 1)
        for cid in (
            "solve_evidence",
            "normal_completion",
            "adaptive_convergence",
            "mesh_statistics",
            "raw_sd_source",
            "raw_loss_consistency",
            "amplitude_convention_peak",
            "r_ac_peak_arithmetic",
        ):
            self.assertEqual(checks[cid]["status"], "PASS", msg=f"{cid}: {checks[cid]}")
        self.assertEqual(_sha256(REAL_V014_SUMMARY), before_hash)
        self.assertEqual(REAL_V014_SUMMARY.stat().st_mtime_ns, before_mtime)

        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "v014_out.json"
            proc = _run_cli(["--via-summary", str(REAL_V014_SUMMARY), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "UNVERIFIED_LIVE")
            self.assertEqual(summary["files"][0]["status"], "UNVERIFIED_LIVE")
            self.assertEqual(_sha256(REAL_V014_SUMMARY), before_hash)

    def test_real_v015_validation_dir_readonly_if_present(self):
        if not REAL_V015_DIR.is_dir():
            self.skipTest("artifacts/maxwell_via3d_validation not present yet")
        json_files = sorted(REAL_V015_DIR.rglob("*.json"))
        if not json_files:
            self.skipTest("artifacts/maxwell_via3d_validation has no JSON summaries yet")
        hashes = {p: _sha256(p) for p in json_files}
        mtimes = {p: p.stat().st_mtime_ns for p in json_files}
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "v015_out.json"
            proc = _run_cli(["--input-dir", str(REAL_V015_DIR), "--output", str(out_path)])
            self.assertIn(proc.returncode, (0, 1, 2), msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertIn(summary["overall_status"], {"VERIFIED", "UNVERIFIED_LIVE", "FAILED", "UNVERIFIED"})
            self.assertEqual(summary["counts"]["total"], len(json_files))
            # Real campaign summary schema compatibility: if the campaign itself
            # reports VERIFIED_LIVE_BENCHMARK, the independent validator must
            # either verify it or expose a concrete evidence failure.
            campaign_path = REAL_V015_DIR / "via3d_validation_summary.json"
            if campaign_path.is_file():
                campaign = json.loads(campaign_path.read_text(encoding="utf-8"))
                if campaign.get("status") == "VERIFIED_LIVE_BENCHMARK":
                    self.assertEqual(
                        summary["overall_status"],
                        "VERIFIED",
                        msg="independent validator did not confirm a real VERIFIED_LIVE_BENCHMARK campaign; "
                        + "; ".join(summary["problems"][:6]),
                    )
        for p in json_files:
            self.assertEqual(_sha256(p), hashes[p])
            self.assertEqual(p.stat().st_mtime_ns, mtimes[p])


if __name__ == "__main__":
    unittest.main()
