"""Tests for the independent read-only Maxwell result validator.

All fixtures are synthetic JSON documents created in temporary directories; no
real Maxwell result, no AEDT session and no repository artifact is required or
modified.  The valid synthetic fixtures use an independently coded closed-form
1-D slab factor so the validator's inline complex formula is cross-checked.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_maxwell_results.py"
DEFAULT_OUTPUT = ROOT / "artifacts" / "validation" / "maxwell_validation_summary.json"

_spec = importlib.util.spec_from_file_location("validate_maxwell_results_under_test", SCRIPT)
validator = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules[_spec.name] = validator
_spec.loader.exec_module(validator)

MU0 = 4.0e-7 * math.pi
SIGMA_COPPER = 5.8e7
RHO_COPPER = 1.0 / SIGMA_COPPER

BLOCK_T = 2.0e-4
BLOCK_W = 0.01
BLOCK_L = 0.02
BLOCK_I = 2.0
BLOCK_FREQS = [1.0e3, 5.0e4, 1.0e5, 2.5e5, 5.0e5, 1.0e6]

FOIL_T = 1.0e-4
FOIL_W = 5.0e-3
FOIL_L = 0.02
FOIL_FREQS = [1.0e4, 5.0e4, 1.0e5, 2.0e5, 5.0e5, 1.0e6]


def _slab_factor_reference(thickness_m: float, frequency_hz: float, rho_ohm_m: float, convention: str, mu_r: float = 1.0) -> float:
    """Independent closed-form factor: Delta*(sinh 2d + sin 2d)/(cosh 2d - cos 2d).

    ``d = Delta`` for one-sided field (Dowell m=1), ``d = Delta/2`` for the
    isolated plate with symmetric fields on both faces.
    """
    if frequency_hz <= 0.0:
        return 1.0
    delta = math.sqrt(rho_ohm_m / (math.pi * frequency_hz * MU0 * mu_r))
    big_delta = thickness_m / delta
    d = big_delta if convention == "one_sided" else big_delta / 2.0
    x = 2.0 * d
    return d * (math.sinh(x) + math.sin(x)) / (math.cosh(x) - math.cos(x))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, doc: dict, *, allow_nan: bool = True) -> None:
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=allow_nan), encoding="utf-8")


def _block_doc(
    convention: str = "two_sided",
    *,
    bias: float = 0.01,
    freqs: list[float] | None = None,
    record_boundary: bool = True,
    include_rdc: bool = True,
) -> dict:
    freqs = list(freqs or BLOCK_FREQS)
    rdc_ana = RHO_COPPER * BLOCK_L / (BLOCK_W * BLOCK_T)
    results = []
    for frequency in freqs:
        fr = _slab_factor_reference(BLOCK_T, frequency, RHO_COPPER, convention)
        rac = rdc_ana * fr * (1.0 + bias)
        results.append({"frequency_hz": frequency, "r_ac_ohm": rac, "solid_loss_w": BLOCK_I**2 * rac})
    doc = {
        "schema_version": "maxwell_v012_test",
        "model_type": "maxwell_3d_block_eddy",
        "solver": {"name": "Ansys Maxwell 3D", "solution_type": "EddyCurrent", "version": "2026.1"},
        "status": "VERIFIED_LIVE",
        "verified_live": True,
        "solve_status": {"status": "completed", "converged": True, "passes_completed": 8, "solved": True},
        "analyze_executed": True,
        "converged": True,
        "report_quantities": ["SolidLoss", "Matrix1.R(Winding1,Winding1)"],
        "frequency_points_solved": len(freqs),
        "geometry": {"length_m": BLOCK_L, "width_m": BLOCK_W, "thickness_m": BLOCK_T},
        "material": {"name": "copper", "conductivity_s_per_m": SIGMA_COPPER},
        "current_a": BLOCK_I,
        "frequencies_hz": freqs,
        "results": results,
        "timestamp_utc": "2026-12-28T04:00:00+00:00",
        "raw_file_cleanup": {"cleaned": True, "removed_paths": ["D:/Temp/pmdos_block.aedtresults"], "retained_raw_files": []},
        "hardware_release_status": "NOT_RELEASED",
    }
    if include_rdc:
        doc["r_dc_ohm"] = rdc_ana * 1.005
    if record_boundary:
        if convention == "one_sided":
            doc["boundary_condition"] = "one_sided (Dowell m=1, H=0 back / H=K front)"
            doc["geometry_type"] = "block_single_sided_field"
        else:
            doc["boundary_condition"] = "two_sided (isolated plate, symmetric field H=+/-K/2 on both faces)"
            doc["geometry_type"] = "isolated_block_symmetric_fields"
    return doc


def _foil_sweep(freqs: list[float], base_factors: list[float], shape: list[float] | None = None) -> list[dict]:
    rdc = RHO_COPPER * FOIL_L / (FOIL_W * FOIL_T)
    shape = shape or [1.0] * len(freqs)
    results = []
    for frequency, factor, multiplier in zip(freqs, base_factors, shape):
        rac = rdc * factor * multiplier
        results.append({"frequency_hz": frequency, "r_ac_ohm": rac, "solid_loss_w": 1.0 * rac})
    return results


def _two_foil_doc(*, record_boundary_scope: bool = False, bad_monotonic: bool = False, cases: list[dict] | None = None) -> dict:
    freqs = list(FOIL_FREQS)
    doc = {
        "schema_version": "maxwell_v012_test",
        "model_type": "maxwell_3d_two_foils",
        "solver": {"name": "Ansys Maxwell 3D", "solution_type": "EddyCurrent", "version": "2026.1"},
        "status": "VERIFIED_LIVE",
        "verified_live": True,
        "solve_status": {"status": "completed", "converged": True, "passes_completed": 8, "solved": True},
        "analyze_executed": True,
        "converged": True,
        "report_quantities": ["SolidLoss", "Matrix1.R(Winding1,Winding1)"],
        "frequency_points_solved": len(freqs),
        "geometry": {"length_m": FOIL_L, "width_m": FOIL_W, "thickness_m": FOIL_T, "gap_m": 5.0e-4},
        "material": {"name": "copper", "conductivity_s_per_m": SIGMA_COPPER},
        "current_a": 1.0,
        "timestamp_utc": "2026-12-28T04:10:00+00:00",
        "raw_file_cleanup": {"cleaned": True, "removed_paths": ["D:/Temp/pmdos_two_foils.aedtresults"]},
        "hardware_release_status": "NOT_RELEASED",
    }
    if record_boundary_scope:
        doc["boundary_condition"] = "one_sided (opposite-current foil pair, Dowell m=1, H=K between foils)"
        doc["r_ac_scope"] = "per_foil"
    if cases is not None:
        doc["cases"] = cases
    else:
        factors = [
            _slab_factor_reference(FOIL_T, f, RHO_COPPER, "one_sided") * 1.01 for f in freqs
        ]
        results = _foil_sweep(freqs, factors)
        if bad_monotonic:
            results[-1]["r_ac_ohm"] = results[-2]["r_ac_ohm"] * 0.8
            results[-1]["solid_loss_w"] = results[-1]["r_ac_ohm"]
        doc["frequencies_hz"] = freqs
        doc["results"] = results
    return doc


def _structure_cases(reverse: bool = False) -> list[dict]:
    freqs = list(FOIL_FREQS)
    base = [1.0, 1.05, 1.12, 1.25, 1.45, 1.70]
    # Wider gap -> weaker proximity effect -> lower high-frequency R_ac than tight gap.
    wide_shape = [1.0, 1.0, 1.0, 1.06, 1.17, 1.32] if reverse else [1.0, 1.0, 1.0, 0.98, 0.92, 0.86]
    cases = []
    for label, gap, shape in (("tight_gap_0.2mm", 2.0e-4, [1.0] * len(freqs)), ("wide_gap_1.0mm", 1.0e-3, wide_shape)):
        cases.append(
            {
                "name": label,
                "geometry": {"length_m": FOIL_L, "width_m": FOIL_W, "thickness_m": FOIL_T, "gap_m": gap},
                "frequencies_hz": freqs,
                "results": _foil_sweep(freqs, base, shape),
            }
        )
    return cases


def _live_style_doc(kind: str = "block", *, bias: float = 0.01, all_postchecks_pass: bool = True) -> dict:
    """Synthetic record shaped like the live_benchmark.py compact JSON schema.

    Uses peak-phasor convention (P = 0.5 I^2 R), model.sigma_s_per_m,
    model.matching_reference, model.conductors[*].size_mm, postchecks,
    report_quantities_available, raw_cleanup and results[*].r_ac_total_ohm.
    """
    sigma = 58.0e6
    rho = 1.0 / sigma
    t = 0.5e-3
    w = 5.0e-3
    length = 20.0e-3
    current = 1.0
    freqs = [1.0e3, 1.0e4, 1.0e5, 4.0e5]
    rdc_single = rho * length / (w * t)
    is_foils = kind == "two_foils"
    convention = "one_sided" if is_foils else "two_sided"
    results = []
    for f in freqs:
        fr = _slab_factor_reference(t, f, rho, convention)
        if is_foils:
            rac_foil = rdc_single * fr * (1.0 + bias)
            loss_total = 2 * 0.5 * current**2 * rac_foil  # two equal foils, peak phasor
            entry = {
                "frequency_hz": f,
                "raw_solid_loss_w": loss_total,
                "r_dc_uniform_total_ohm": 2 * rdc_single,
                "r_ac_total_ohm": 2 * rac_foil,
                "r_ac_over_r_dc_total": (2 * rac_foil) / (2 * rdc_single),
                "amplitude_convention": "peak",
                "r_dc_uniform_per_foil_ohm": rdc_single,
                "r_ac_per_foil_ohm": rac_foil,
                "r_ac_over_r_dc_per_foil": rac_foil / rdc_single,
            }
        else:
            rac = rdc_single * fr * (1.0 + bias)
            loss = 0.5 * current**2 * rac
            entry = {
                "frequency_hz": f,
                "raw_solid_loss_w": loss,
                "r_dc_uniform_total_ohm": rdc_single,
                "r_ac_total_ohm": rac,
                "r_ac_over_r_dc_total": rac / rdc_single,
                "amplitude_convention": "peak",
            }
        results.append(entry)

    postchecks = {
        "solve_completed": {"passed": True, "detail": "analyze() returned True and setup.is_solved is True"},
        "normal_completion_message": {"passed": True, "detail": "Normal completion"},
        "adaptive_mesh_converged": {"passed": True, "detail": "no non-convergence warning"},
        "mesh_statistics_captured": {"passed": True, "detail": "mesh stats"},
        "raw_loss_points_complete": {"passed": True, "detail": "all points"},
        "pyaedt_sd_unit_crosscheck": {"passed": True, "detail": "mW crosscheck"},
        "r_ac_non_decreasing_with_frequency": {"passed": True, "detail": "monotonic"},
        "low_frequency_dc_scale_consistency": {"passed": True, "detail": "low frequency"},
        "highest_frequency_within_20pct_of_analytic": {"passed": True, "detail": "high frequency"},
    }
    if not all_postchecks_pass:
        postchecks["highest_frequency_within_20pct_of_analytic"]["passed"] = False

    if is_foils:
        conductors = [
            {"name": "cu_foil_1", "origin_mm": [0.0, 0.0, 0.0], "size_mm": [20.0, 5.0, 0.5], "current_a": 1.0, "current_direction": "+x", "material": "copper_58e6"},
            {"name": "cu_foil_2", "origin_mm": [0.0, 0.0, 0.7], "size_mm": [20.0, 5.0, 0.5], "current_a": 1.0, "current_direction": "-x", "material": "copper_58e6"},
        ]
        description = (
            "Two parallel solid copper foils of equal thickness carrying equal opposite currents "
            "separated by a vacuum insulation gap; all four terminal faces lie on the +/-X air-region boundary."
        )
        model = {
            "benchmark_id": "model_B_two_parallel_foils",
            "description": description,
            "conductors": conductors,
            "sigma_s_per_m": sigma,
            "material_name": "copper_58e6",
            "matching_reference": "single_sided_dowell_m1",
            "trailing_reference": "isolated_two_sided",
        }
    else:
        conductors = [
            {"name": "cu_block", "origin_mm": [0.0, 0.0, 0.0], "size_mm": [20.0, 5.0, 0.5], "current_a": 1.0, "current_direction": "+x", "material": "copper_58e6"}
        ]
        description = (
            "Single isolated solid copper block (length X = current direction, width Y, thickness Z); "
            "terminals on both X end faces which lie on the +/-X air-region boundary."
        )
        model = {
            "benchmark_id": "model_A_single_copper_block",
            "description": description,
            "conductors": conductors,
            "sigma_s_per_m": sigma,
            "material_name": "copper_58e6",
            "matching_reference": "isolated_two_sided",
            "trailing_reference": "single_sided_dowell_m1",
        }
    return {
        "schema_version": "maxwell_live_benchmark_v012",
        "benchmark_id": model["benchmark_id"],
        "capability": "M08_Maxwell3D",
        "source_tier": "L3_MAXWELL_3D_LIVE",
        "hardware_release_status": "NOT_RELEASED",
        "status": "VERIFIED_LIVE" if all_postchecks_pass else "UNVERIFIED_LIVE",
        "verified_live": bool(all_postchecks_pass),
        "status_reason": "synthetic test fixture",
        "failed_postchecks": [] if all_postchecks_pass else ["highest_frequency_within_20pct_of_analytic"],
        "postchecks": postchecks,
        "description": description,
        "model": model,
        "excitation": {
            "type": "Current terminals on both X end faces of each conductor",
            "amplitude_a": 1.0,
            "amplitude_convention": "peak",
            "loss_convention": "R_ac = 2*P/I^2 (peak phasor)",
        },
        "solver": {
            "engine": "Ansys Maxwell 3D AC Magnetic (created with solution_type='EddyCurrent')",
            "solution_type_requested": "EddyCurrent",
            "solution_type_runtime": "AC Magnetic",
            "ansysedt_version_requested": "2026.1",
        },
        "setup": {
            "name": "Setup_EC",
            "requested": {"frequencies_hz": freqs, "solution_type": "EddyCurrent", "adaptive_frequency_hz": 4.0e5},
        },
        "solve": {
            "attempted": True,
            "analyze_returned": True,
            "is_solved": True,
            "started_at_utc": "2026-12-28T03:50:01.000000+00:00",
            "finished_at_utc": "2026-12-28T03:51:46.000000+00:00",
            "error": None,
        },
        "mesh_and_convergence": {
            "statistics": {"total_mesh_elements": 26131, "objects": {}},
            "adaptive_passes": [{"pass": 1}, {"pass": 2}, {"pass": 3}],
            "adaptive_converged_warning_present": False,
        },
        "report_quantities_available": {"AC Magnetic": ["CoreLoss", "SolidLoss", "OhmicLoss"], "EddyCurrent": ["SolidLoss"]},
        "raw_extraction": {
            "raw_points": [{"frequency_hz": r["frequency_hz"], "solid_loss_w": r["raw_solid_loss_w"]} for r in results],
        },
        "r_dc_uniform_single_conductor_ohm": rdc_single,
        "current_a": current,
        "results": results,
        "raw_cleanup": {"workdir": "D:/Temp/example", "removed": True, "status": "deleted_after_hash_manifest", "deleted_file_count": 3},
    }


def _run_cli(input_dir: Path, output: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--input-dir", str(input_dir), "--output", str(output)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def _checks_by_id(summary_file: dict) -> dict[str, dict]:
    return {c["id"]: c for c in summary_file["checks"]}


class TestValidateMaxwellResults(unittest.TestCase):
    def test_cli_valid_solved_block_matches_analytic_exit_0_and_inputs_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "maxwell_v012"
            in_dir.mkdir()
            out_path = tmp / "summary.json"
            doc_path = in_dir / "maxwell_3d_block_eddy.json"
            _write_json(doc_path, _block_doc("two_sided"))
            before_hash = _sha256(doc_path)
            before_mtime = doc_path.stat().st_mtime_ns
            default_existed_before = DEFAULT_OUTPUT.exists()

            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            self.assertTrue(out_path.exists())
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "VERIFIED")
            self.assertEqual(summary["counts"]["verified"], 1)
            self.assertEqual(summary["problems"], [])
            self.assertEqual(len(summary["files"]), 1)
            f = summary["files"][0]
            self.assertEqual(f["file"], "maxwell_3d_block_eddy.json")
            self.assertEqual(f["status"], "VERIFIED")
            self.assertEqual(f["kind"], "block_eddy")
            self.assertEqual(f["sha256"], before_hash)
            for check in f["checks"]:
                for key in ("id", "status", "observed", "threshold"):
                    self.assertIn(key, check)
                self.assertEqual(check["status"], "PASS", msg=f"{check['id']}: {check}")
            comparison = f["comparison"]
            self.assertEqual(comparison["status"], "PASS")
            self.assertEqual(comparison["convention"], "two_sided")
            self.assertAlmostEqual(comparison["max_relative_error"], 0.01, delta=0.002)
            self.assertGreater(len(comparison["points"]), 2)
            self.assertEqual(comparison["points"][-1]["frequency_hz"], BLOCK_FREQS[-1])
            # input untouched (content + mtime) and repo default output not written
            self.assertEqual(_sha256(doc_path), before_hash)
            self.assertEqual(doc_path.stat().st_mtime_ns, before_mtime)
            if not default_existed_before:
                self.assertFalse(DEFAULT_OUTPUT.exists())

    def test_one_sided_metadata_selects_one_sided_reference(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "in"
            in_dir.mkdir()
            out_path = tmp / "out.json"
            _write_json(in_dir / "maxwell_3d_block_eddy.json", _block_doc("one_sided"))
            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "VERIFIED")
            comparison = summary["files"][0]["comparison"]
            self.assertEqual(comparison["convention"], "one_sided")
            self.assertEqual(comparison["status"], "PASS")
            self.assertAlmostEqual(comparison["max_relative_error"], 0.01, delta=0.002)
            # the same FE numbers are far from the two-sided reference at high frequency
            self.assertGreater(comparison["two_sided_max_relative_error"], 0.2)

    def test_unrecorded_boundary_condition_reports_both_references_and_is_unverified_not_failed(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "in"
            in_dir.mkdir()
            out_path = tmp / "out.json"
            doc = _block_doc("two_sided", record_boundary=False)
            self.assertNotIn("boundary_condition", doc)
            self.assertNotIn("geometry_type", doc)
            _write_json(in_dir / "maxwell_3d_block_eddy.json", doc)
            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "UNVERIFIED")
            f = summary["files"][0]
            self.assertEqual(f["status"], "UNVERIFIED")
            checks = _checks_by_id(f)
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "UNVERIFIED")
            self.assertNotIn("FAIL", [c["status"] for c in f["checks"]])
            comparison = f["comparison"]
            self.assertEqual(comparison["status"], "UNVERIFIED")
            self.assertIsNone(comparison["convention"])
            self.assertIsNone(comparison["max_relative_error"])
            self.assertIn("one_sided_max_relative_error", comparison)
            self.assertIn("two_sided_max_relative_error", comparison)
            self.assertAlmostEqual(comparison["two_sided_max_relative_error"], 0.01, delta=0.002)
            self.assertGreater(comparison["one_sided_max_relative_error"], 0.2)
            for point in comparison["points"]:
                self.assertIn("one_sided", point)
                self.assertIn("two_sided", point)

    def test_recorded_boundary_condition_with_wrong_values_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "in"
            in_dir.mkdir()
            out_path = tmp / "out.json"
            doc = _block_doc("two_sided")
            # Declare one-sided while the numbers follow the two-sided reference.
            doc["boundary_condition"] = "one_sided (Dowell m=1, H=0 back / H=K front)"
            doc["geometry_type"] = "block_single_sided_field"
            _write_json(in_dir / "maxwell_3d_block_eddy.json", doc)
            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "FAILED")
            f = summary["files"][0]
            checks = _checks_by_id(f)
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "FAIL")
            self.assertEqual(f["comparison"]["status"], "FAIL")
            self.assertGreater(f["comparison"]["max_relative_error"], 0.1)

    def test_missing_solved_status_and_honest_not_run(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # (a) no status/solve evidence fields at all -> not VERIFIED
            in_a = tmp / "in_a"
            in_a.mkdir()
            doc_missing = _block_doc("two_sided")
            for key in ("status", "verified_live", "solve_status", "analyze_executed", "converged", "report_quantities", "frequency_points_solved"):
                doc_missing.pop(key, None)
            p_missing = in_a / "missing_solved.json"
            _write_json(p_missing, doc_missing)
            out_missing = tmp / "out_missing.json"
            proc = _run_cli(in_a, out_missing)
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
            res_missing = json.loads(out_missing.read_text(encoding="utf-8"))
            self.assertEqual(res_missing["overall_status"], "FAILED")
            self.assertNotEqual(res_missing["files"][0]["status"], "VERIFIED")
            checks = _checks_by_id(res_missing["files"][0])
            self.assertEqual(checks["field_solve_status"]["status"], "FAIL")

            # (b) honest not_run status without false VERIFIED claim -> UNVERIFIED, exit 2
            in_b = tmp / "in_b"
            in_b.mkdir()
            doc_not_run = copy.deepcopy(doc_missing)
            doc_not_run["status"] = "not_run"
            doc_not_run["solve_status"] = {"status": "not_run", "converged": False, "solved": False}
            p_not_run = in_b / "not_run.json"
            _write_json(p_not_run, doc_not_run)
            out_not_run = tmp / "out_not_run.json"
            proc2 = _run_cli(in_b, out_not_run)
            self.assertEqual(proc2.returncode, 2, msg=proc2.stdout + "\n" + proc2.stderr)
            res_not_run = json.loads(out_not_run.read_text(encoding="utf-8"))
            self.assertEqual(res_not_run["overall_status"], "UNVERIFIED")
            self.assertEqual(res_not_run["files"][0]["status"], "UNVERIFIED")
            self.assertNotIn("FAIL", [c["status"] for c in res_not_run["files"][0]["checks"]])

    def test_self_claimed_verified_without_evidence_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _block_doc("two_sided")
            # Keep only self-reported claims; remove objective solve evidence.
            doc["status"] = "VERIFIED_LIVE"
            doc["verified_live"] = True
            doc.pop("solve_status", None)
            doc.pop("analyze_executed", None)
            doc.pop("converged", None)
            doc.pop("report_quantities", None)
            _write_json(tmp / "self_claim.json", doc)
            out_path = tmp / "summary.json"
            proc = _run_cli(tmp, out_path)
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "FAILED")
            f = summary["files"][0]
            self.assertEqual(f["status"], "FAILED")
            checks = _checks_by_id(f)
            self.assertEqual(checks["claim_consistency"]["status"], "FAIL")
            self.assertEqual(checks["solve_evidence"]["status"], "FAIL")
            self.assertTrue(checks["solve_evidence"]["observed"]["claims_verified"])
            self.assertTrue(checks["solve_evidence"]["observed"]["missing"])
            # numeric/slab parts are still fine; failure is specifically the unsupported claim
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "PASS")

    def test_non_finite_values_fail(self):
        cases = {
            "nan_r_ac": lambda d: d["results"][2].__setitem__("r_ac_ohm", float("nan")),
            "inf_loss": lambda d: d["results"][3].__setitem__("solid_loss_w", float("inf")),
            "neg_r_ac": lambda d: d["results"][1].__setitem__("r_ac_ohm", -abs(d["results"][1]["r_ac_ohm"])),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                doc = _block_doc("two_sided")
                mutate(doc)
                p = tmp / "maxwell_3d_block_eddy.json"
                _write_json(p, doc)
                out_path = tmp / "summary.json"
                proc = _run_cli(tmp, out_path)
                self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
                summary = json.loads(out_path.read_text(encoding="utf-8"))
                self.assertEqual(summary["overall_status"], "FAILED")
                res = validator.validate_file(p)
                checks = _checks_by_id(res)
                self.assertEqual(checks["numeric_finite_positive"]["status"], "FAIL", msg=str(checks["numeric_finite_positive"]))

    def test_tampered_r_ac_fails(self):
        # (a) tamper R_ac only at one frequency (also breaks loss = I^2 R_ac)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _block_doc("two_sided")
            doc["results"][3]["r_ac_ohm"] *= 1.5
            p = tmp / "tampered_only_r.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "FAILED")
            checks = _checks_by_id(res)
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "FAIL")
            self.assertEqual(checks["loss_resistance_consistency"]["status"], "FAIL")

        # (b) tamper R_ac and loss consistently at one frequency -> slab comparison must catch it
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _block_doc("two_sided")
            doc["results"][3]["r_ac_ohm"] *= 1.5
            doc["results"][3]["solid_loss_w"] *= 1.5
            p = tmp / "tampered_consistent.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "FAILED")
            checks = _checks_by_id(res)
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "FAIL")
            self.assertEqual(checks["loss_resistance_consistency"]["status"], "PASS")
            self.assertGreater(res["comparison"]["max_relative_error"], 0.1)

        # (c) globally inflated R_ac (and loss) -> slab max error > 10 %
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _block_doc("two_sided")
            for row in doc["results"]:
                row["r_ac_ohm"] *= 1.4
                row["solid_loss_w"] *= 1.4
            p = tmp / "tampered_global.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "FAILED")
            self.assertEqual(_checks_by_id(res)["slab_analytic_comparison"]["status"], "FAIL")

    def test_invalid_or_missing_geometry_fails(self):
        mutators = {
            "negative_thickness": lambda d: d["geometry"].__setitem__("thickness_m", -2.0e-4),
            "zero_width": lambda d: d["geometry"].__setitem__("width_m", 0.0),
            "non_numeric_length": lambda d: d["geometry"].__setitem__("length_m", "20mm"),
            "non_finite_thickness": lambda d: d["geometry"].__setitem__("thickness_m", float("nan")),
            "missing_geometry": lambda d: d.pop("geometry", None),
        }
        for name, mutate in mutators.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                doc = _block_doc("two_sided")
                mutate(doc)
                p = tmp / "maxwell_3d_block_eddy.json"
                _write_json(p, doc)
                out_path = tmp / "summary.json"
                proc = _run_cli(tmp, out_path)
                self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
                summary = json.loads(out_path.read_text(encoding="utf-8"))
                self.assertEqual(summary["overall_status"], "FAILED")
                res = validator.validate_file(p)
                self.assertEqual(res["status"], "FAILED")
                checks = _checks_by_id(res)
                expected_failed = "field_geometry" if name == "missing_geometry" else "geometry_valid"
                self.assertEqual(checks[expected_failed]["status"], "FAIL", msg=str(checks[expected_failed]))

    def test_missing_material_timestamp_and_cleanup_fail(self):
        removals = {
            "material": "field_materials",
            "timestamp_utc": "timestamp",
            "raw_file_cleanup": "raw_file_cleanup_record",
        }
        for key, check_id in removals.items():
            with self.subTest(key=key), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                doc = _block_doc("two_sided")
                doc.pop(key)
                p = tmp / "maxwell_3d_block_eddy.json"
                _write_json(p, doc)
                res = validator.validate_file(p)
                self.assertEqual(res["status"], "FAILED")
                self.assertEqual(_checks_by_id(res)[check_id]["status"], "FAIL")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _block_doc("two_sided")
            doc["material"] = {"name": "copper", "conductivity_s_per_m": -1.0}
            p = tmp / "bad_material.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "FAILED")
            self.assertEqual(_checks_by_id(res)["material_properties"]["status"], "FAIL")

    def test_empty_directory_and_missing_directory_are_unverified_exit_2(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "empty_v012"
            in_dir.mkdir()
            out_path = tmp / "summary.json"
            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "UNVERIFIED")
            self.assertEqual(summary["files"], [])
            self.assertEqual(summary["counts"], {"verified": 0, "failed": 0, "unverified": 0})
            self.assertTrue(any("no JSON files" in p for p in summary["problems"]))

            missing_dir = tmp / "does_not_exist"
            out_missing = tmp / "summary_missing.json"
            proc2 = _run_cli(missing_dir, out_missing)
            self.assertEqual(proc2.returncode, 2, msg=proc2.stdout + "\n" + proc2.stderr)
            summary2 = json.loads(out_missing.read_text(encoding="utf-8"))
            self.assertEqual(summary2["overall_status"], "UNVERIFIED")
            self.assertTrue(any("input directory not found" in p for p in summary2["problems"]))

    def test_invalid_json_is_failed_exit_1(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "broken.json").write_text("{not valid json", encoding="utf-8")
            out_path = tmp / "summary.json"
            proc = _run_cli(tmp, out_path)
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "FAILED")
            self.assertEqual(summary["files"][0]["checks"][0]["id"], "json_parse")
            self.assertEqual(summary["files"][0]["checks"][0]["status"], "FAIL")

    def test_two_foils_trends_and_unresolved_analytic_marked_unverified(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "in"
            in_dir.mkdir()
            out_path = tmp / "out.json"
            doc = _two_foil_doc(record_boundary_scope=False)
            _write_json(in_dir / "maxwell_3d_two_foils.json", doc)
            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "VERIFIED")
            f = summary["files"][0]
            self.assertEqual(f["kind"], "two_foils")
            self.assertEqual(f["status"], "VERIFIED")
            checks = _checks_by_id(f)
            self.assertEqual(checks["resistance_monotonic_vs_frequency"]["status"], "PASS")
            self.assertEqual(checks["loss_trend_vs_frequency"]["status"], "PASS")
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "UNVERIFIED")
            self.assertFalse(checks["slab_analytic_comparison"]["required"])
            self.assertEqual(checks["structure_trend"]["status"], "UNVERIFIED")
            comparison = f["comparison"]
            self.assertEqual(comparison["status"], "UNVERIFIED")
            self.assertEqual(comparison["points"], [])
            self.assertIsNone(comparison.get("max_relative_error"))
            self.assertNotIn("one_sided_max_relative_error", comparison)
            self.assertNotIn("two_sided_max_relative_error", comparison)

            # non-monotonic two-foil sweep must fail
            in_bad = tmp / "in_bad"
            in_bad.mkdir()
            out_bad = tmp / "out_bad.json"
            _write_json(in_bad / "maxwell_3d_two_foils.json", _two_foil_doc(bad_monotonic=True))
            proc_bad = _run_cli(in_bad, out_bad)
            self.assertEqual(proc_bad.returncode, 1, msg=proc_bad.stdout + "\n" + proc_bad.stderr)
            summary_bad = json.loads(out_bad.read_text(encoding="utf-8"))
            self.assertEqual(summary_bad["overall_status"], "FAILED")
            checks_bad = _checks_by_id(summary_bad["files"][0])
            self.assertEqual(checks_bad["resistance_monotonic_vs_frequency"]["status"], "FAIL")
            self.assertEqual(checks_bad["loss_trend_vs_frequency"]["status"], "FAIL")

    def test_two_foils_analytic_comparison_when_boundary_and_scope_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _two_foil_doc(record_boundary_scope=True)
            p = tmp / "maxwell_3d_two_foils.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            checks = _checks_by_id(res)
            self.assertEqual(res["status"], "VERIFIED", msg=str(res["problems"]))
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "PASS")
            self.assertEqual(res["comparison"]["convention"], "one_sided")
            self.assertEqual(res["comparison"]["quantity_scope"], "per_foil")
            self.assertAlmostEqual(res["comparison"]["max_relative_error"], 0.01, delta=0.002)

    def test_two_foils_structure_trend_cases(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            p_ok = tmp / "ok" / "maxwell_3d_two_foils.json"
            p_ok.parent.mkdir()
            _write_json(p_ok, _two_foil_doc(cases=_structure_cases(reverse=False)))
            res_ok = validator.validate_file(p_ok)
            self.assertEqual(res_ok["status"], "VERIFIED", msg=str(res_ok["problems"]))
            checks_ok = _checks_by_id(res_ok)
            self.assertEqual(checks_ok["structure_trend"]["status"], "PASS")
            self.assertEqual(checks_ok["structure_trend"]["observed"]["parameter"], "spacing/gap")
            self.assertLess(checks_ok["structure_trend"]["observed"]["ratio_max_over_min_spacing"], 1.0)

            p_bad = tmp / "bad" / "maxwell_3d_two_foils.json"
            p_bad.parent.mkdir()
            _write_json(p_bad, _two_foil_doc(cases=_structure_cases(reverse=True)))
            res_bad = validator.validate_file(p_bad)
            self.assertEqual(res_bad["status"], "FAILED")
            checks_bad = _checks_by_id(res_bad)
            self.assertEqual(checks_bad["structure_trend"]["status"], "FAIL")
            self.assertGreater(checks_bad["structure_trend"]["observed"]["ratio_max_over_min_spacing"], 1.02)

    def test_alternate_schema_alias_and_unit_extraction(self):
        """Flexible extraction: mm keys, parallel-array results, copper-name fallback material."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rdc_ana = RHO_COPPER * BLOCK_L / (BLOCK_W * BLOCK_T)
            factors = [_slab_factor_reference(BLOCK_T, f, RHO_COPPER, "two_sided") * 1.01 for f in BLOCK_FREQS]
            r_ac_list = [rdc_ana * fr for fr in factors]
            loss_list = [BLOCK_I**2 * r for r in r_ac_list]
            doc = {
                "model_type": "maxwell_3d_block_eddy",
                "solver": {"name": "Ansys Maxwell 3D", "solution_type": "EddyCurrent"},
                "status": "completed",
                "solve_status": {"status": "completed", "converged": True, "passes_completed": 6},
                "analyze_executed": True,
                "report_quantities": ["SolidLoss"],
                "n_frequencies": len(BLOCK_FREQS),
                "boundary_condition": "one-sided (Dowell m=1, H=0 back / H=K front)",
                "geometry": {"thickness_mm": 0.2, "width_mm": 10.0, "length_mm": 20.0},
                "material": {"name": "copper"},
                "rms_current_a": BLOCK_I,
                "results": {"frequencies_hz": BLOCK_FREQS, "r_ac_ohm": r_ac_list, "loss_w": loss_list},
                "timestamp": "2026-12-28T04:00:00Z",
                "raw_file_cleanup": ["removed D:/Temp/block.aedtresults after exporting compact JSON"],
            }
            p = tmp / "maxwell_3d_block_eddy.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            # boundary_condition says one-sided but numbers follow two-sided -> must NOT pass silently
            self.assertEqual(_checks_by_id(res)["slab_analytic_comparison"]["status"], "FAIL")

            # fix boundary metadata to two-sided -> schema flexibility fully verified
            doc["boundary_condition"] = "two_sided (isolated plate, symmetric field H=+/-K/2 on both faces)"
            _write_json(p, doc)
            res2 = validator.validate_file(p)
            self.assertEqual(res2["status"], "VERIFIED", msg=str(res2["problems"]))
            checks = _checks_by_id(res2)
            self.assertEqual(checks["material_properties"]["observed"]["property_status"], "FALLBACK_COPPER")
            self.assertAlmostEqual(res2["comparison"]["max_relative_error"], 0.01, delta=0.002)
            self.assertEqual(res2["comparison"]["convention"], "two_sided")
            self.assertEqual(res2["comparison"]["n_points"], len(BLOCK_FREQS))

    def test_directory_multiple_files_any_failed_dominates(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "in"
            in_dir.mkdir()
            good_path = in_dir / "maxwell_3d_block_eddy.json"
            bad_path = in_dir / "other_bad.json"
            _write_json(good_path, _block_doc("two_sided"))
            bad = _block_doc("two_sided")
            bad["results"][2]["r_ac_ohm"] *= 2.0
            _write_json(bad_path, bad)
            hashes = {p.name: _sha256(p) for p in (good_path, bad_path)}
            out_path = tmp / "out.json"
            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "FAILED")
            self.assertEqual(summary["counts"], {"verified": 1, "failed": 1, "unverified": 0})
            self.assertEqual(len(summary["files"]), 2)
            self.assertTrue(summary["problems"])
            # sha256 recorded for every file and inputs unchanged
            for f in summary["files"]:
                self.assertEqual(f["sha256"], hashes[f["file"]])
            for path in (good_path, bad_path):
                self.assertEqual(_sha256(path), hashes[path.name])

    def test_output_path_cannot_overwrite_input_file(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "in"
            in_dir.mkdir()
            p = in_dir / "maxwell_3d_block_eddy.json"
            _write_json(p, _block_doc("two_sided"))
            before = _sha256(p)
            proc = _run_cli(in_dir, p)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(_sha256(p), before)
            self.assertTrue(p.exists())

    def test_live_benchmark_style_block_verified_with_peak_convention_and_postchecks(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _live_style_doc("block")
            p = tmp / "maxwell_3d_block_eddy.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "VERIFIED", msg=str(res["problems"]))
            checks = _checks_by_id(res)
            for check in res["checks"]:
                self.assertEqual(check["status"], "PASS", msg=f"{check['id']}: {check['observed']}")
            self.assertEqual(checks["solve_evidence"]["observed"]["state"], "COMPLETE")
            self.assertEqual(checks["solve_evidence"]["observed"]["postcheck_failed"], [])
            self.assertEqual(checks["loss_resistance_consistency"]["status"], "PASS")
            self.assertEqual(checks["loss_resistance_consistency"]["observed"]["points"][0]["amplitude_convention"], "peak")
            comp = res["comparison"]
            self.assertEqual(comp["status"], "PASS")
            self.assertEqual(comp["convention"], "two_sided")
            self.assertEqual(comp["convention_source"], "model/matching_reference")
            self.assertIn("sigma_s_per_m", comp["rho_source"])
            self.assertAlmostEqual(comp["max_relative_error"], 0.01, delta=0.002)
            self.assertEqual(comp["n_points"], 4)
            self.assertTrue(res["extraction"]["records_path"] == "results")

        # Same live schema but an honestly failed post-check (UNVERIFIED_LIVE, verified_live false):
        # solve evidence must be UNVERIFIED, not VERIFIED; no false claim.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _live_style_doc("block", all_postchecks_pass=False)
            p = tmp / "maxwell_3d_block_eddy.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "UNVERIFIED")
            checks = _checks_by_id(res)
            self.assertEqual(checks["solve_evidence"]["status"], "UNVERIFIED")
            self.assertEqual(checks["claim_consistency"]["status"], "PASS")
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "PASS")

        # Claim VERIFIED_LIVE while a recorded postcheck fails -> claim contradiction FAILED.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _live_style_doc("block", all_postchecks_pass=False)
            doc["status"] = "VERIFIED_LIVE"
            doc["verified_live"] = True
            p = tmp / "maxwell_3d_block_eddy.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "FAILED")
            checks = _checks_by_id(res)
            self.assertEqual(checks["claim_consistency"]["status"], "FAIL")
            self.assertEqual(checks["solve_evidence"]["status"], "FAIL")

    def test_live_benchmark_style_two_foils_verified_with_inferred_geometry_and_scope(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            doc = _live_style_doc("two_foils")
            p = tmp / "maxwell_3d_two_foils.json"
            _write_json(p, doc)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "VERIFIED", msg=str(res["problems"]))
            checks = _checks_by_id(res)
            self.assertEqual(checks["slab_analytic_comparison"]["status"], "PASS")
            self.assertEqual(checks["resistance_monotonic_vs_frequency"]["status"], "PASS")
            self.assertEqual(checks["loss_trend_vs_frequency"]["status"], "PASS")
            self.assertEqual(checks["structure_trend"]["status"], "UNVERIFIED")  # single sweep, non-blocking
            self.assertFalse(checks["structure_trend"]["required"])
            self.assertEqual(checks["loss_resistance_consistency"]["status"], "UNVERIFIED")
            comp = res["comparison"]
            self.assertEqual(comp["convention"], "one_sided")
            self.assertEqual(comp["convention_source"], "model/matching_reference")
            self.assertEqual(comp["quantity_scope"], "per_foil")
            self.assertIn("r_ac_per_foil_ohm", str(comp["quantity_scope_source"]))
            self.assertAlmostEqual(comp["max_relative_error"], 0.01, delta=0.002)
            self.assertEqual(len(comp["points"]), 4)
            # geometry was mapped from ordered size_mm via recorded metadata, not guessed arbitrarily
            self.assertIn("one-sided", comp["delta_definition"].lower())

            # Tampered per-foil R_ac (and total/loss consistently) -> slab FAIL.
            doc2 = _live_style_doc("two_foils")
            for row in doc2["results"]:
                row["r_ac_per_foil_ohm"] *= 1.45
                row["r_ac_total_ohm"] *= 1.45
                row["raw_solid_loss_w"] *= 1.45
            p2 = tmp / "maxwell_3d_two_foils.json"
            _write_json(p2, doc2)
            res2 = validator.validate_file(p2)
            self.assertEqual(res2["status"], "FAILED")
            self.assertEqual(_checks_by_id(res2)["slab_analytic_comparison"]["status"], "FAIL")

    def test_auxiliary_manifest_and_derived_probe_records_are_unverified_not_fabricated(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_dir = tmp / "in"
            in_dir.mkdir()
            _write_json(in_dir / "maxwell_3d_block_eddy.json", _block_doc("two_sided"))
            manifest = {
                "schema_version": "maxwell_live_benchmark_v012",
                "created_at_utc": "2026-12-28T03:58:29+00:00",
                "hardware_release_status": "NOT_RELEASED",
                "note": "exploratory workdirs removed after recording SHA-256",
                "removed_workdirs": [{"workdir": "D:/Temp/example", "removed": True, "deleted_file_count": 3}],
            }
            _write_json(in_dir / "session_cleanup_manifest.json", manifest)
            probe = {
                "schema_version": "maxwell_live_benchmark_v012",
                "record_type": "exploratory_coarse_single_point_probe",
                "benchmark_id": "model_A_single_copper_block",
                "status": "UNVERIFIED_LIVE",
                "verified_live": False,
                "timestamp_utc": "2026-12-28T03:45:00Z (approx)",
                "derived": {"r_ac_total_ohm": 1.5e-4},
                "raw_cleanup": {"removed": True, "status": "deleted_after_hash_manifest"},
            }
            _write_json(in_dir / "maxwell_3d_block_eddy_coarse_100khz.json", probe)
            out_path = tmp / "summary.json"
            proc = _run_cli(in_dir, out_path)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "VERIFIED")
            self.assertEqual(summary["counts"], {"verified": 1, "failed": 0, "unverified": 2})
            by_name = {f["file"]: f for f in summary["files"]}
            for aux_name in ("session_cleanup_manifest.json", "maxwell_3d_block_eddy_coarse_100khz.json"):
                aux = by_name[aux_name]
                self.assertEqual(aux["status"], "UNVERIFIED")
                self.assertEqual(aux["kind"], "auxiliary")
                checks = _checks_by_id(aux)
                self.assertEqual(checks["artifact_role"]["status"], "UNVERIFIED")
                self.assertEqual(checks["auxiliary_no_verified_claim"]["status"], "PASS")
                self.assertEqual(aux["comparison"]["status"], "UNVERIFIED")
                self.assertEqual(aux["comparison"].get("points", []), [])
            self.assertEqual(by_name["session_cleanup_manifest.json"]["artifact_role"], "cleanup_manifest")
            self.assertEqual(by_name["maxwell_3d_block_eddy_coarse_100khz.json"]["artifact_role"], "auxiliary_probe_record")

        # An auxiliary record that falsely claims VERIFIED must fail, not pass silently.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            probe = {
                "record_type": "exploratory_coarse_single_point_probe",
                "status": "VERIFIED_LIVE",
                "verified_live": True,
                "derived": {"r_ac_total_ohm": 1.5e-4},
            }
            p = tmp / "probe.json"
            _write_json(p, probe)
            res = validator.validate_file(p)
            self.assertEqual(res["status"], "FAILED")
            self.assertEqual(_checks_by_id(res)["auxiliary_no_verified_claim"]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
