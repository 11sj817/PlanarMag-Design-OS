"""Offline tests for scripts/run_maxwell_via_validation.py (no AEDT launched).

Coverage:
* SI config / case plan / dry-run payload / CLI validation (no ansys import, no writes);
* convergence.prop parser + adaptive-pass energy posterior;
* hash-manifest cleanup safety and sanitized manifests;
* real wall-clock timebox around a dummy runaway child;
* synthetic case records (success + timeout + explicit solver error);
* mesh/frequency/energy/reproducibility/cleanup criteria and strict status logic;
* summary schema validation, compactness and markdown;
* end-to-end parent orchestration with a fake non-AEDT child (success + failure +
  budget-skip paths);
* read-only checks of the committed compact validation summary when present.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_maxwell_via_validation.py"
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
_spec = importlib.util.spec_from_file_location("run_maxwell_via_validation_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
val = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = val
_spec.loader.exec_module(val)

from planarmag.solvers.maxwell.via3d_runner import RESULT_FILENAME as RUNNER_RESULT_FILENAME  # noqa: E402
from planarmag.solvers.maxwell.via3d_runner import Via3DConfig  # noqa: E402

SUMMARY_PATH = ROOT / "artifacts" / "maxwell_via3d_validation" / val.SUMMARY_JSON_NAME
SUMMARY_MD_PATH = ROOT / "artifacts" / "maxwell_via3d_validation" / val.SUMMARY_MD_NAME


def _empty_snapshot():
    return {name: [] for name in val.PROCESS_NAMES}


def _args(*extra):
    return val.build_parser().parse_args([str(x) for x in extra])


def _mesh_stats_text(total, tets, max_edge=0.20):
    return (
        "Maxwell 3D Mesh Statistics\n"
        "  Project:           pmdos_via3d_coupon\n"
        "  Design:            via3d_coupon_EC\n"
        "  Solution setup:    Setup_EC_via3d\n\n"
        f"Total number of mesh elements: {total}\n"
        "         |     Num Tets  | Min edge length  | Max edge length  | RMS edge length  |     Min tet vol  |     Max tet vol  |    Mean tet vol  |  Std Devn (vol)  |\n"
        f"top_copper | {tets:>11}  |        0.010  |        {max_edge:.3f}  |        0.100  |     1.0e-08  |     1.0e-05  |     1.0e-06  |     1.0e-07  |\n"
        f"  Region | {max(total - tets, 100):>11}  |        0.100  |        6.000  |        2.000  |     1.0e-05  |     1.0e-01  |     1.0e-02  |     1.0e-03  |\n"
    )


def _profile_text(passes=2, converged=True):
    lines = ["Maxwell 3D Solver Profile"]
    for idx in range(1, passes + 1):
        lines.append(f"Name='Pass {idx}'")
        lines.append(f"  I(1, 2, 'Tetrahedra', {100000 + idx * 1000}, false)")
    lines.append("Adaptive Passes converged" if converged else "Adaptive Passes did not converge")
    return "\n".join(lines) + "\n"


def _convergence_text(tets=102000, energy_err=0.031, delta_err=0.105, completed=2, maximum=12, target=1.0):
    delta_txt = "N/A" if delta_err is None else f"{delta_err}"
    return (
        "Setup : Setup_EC_via3d\n\n"
        "==================\n"
        "Number of Passes\n"
        f"Completed : {completed}\n"
        f"Maximum   : {maximum}\n"
        "Minimum   : 1\n"
        "==================\n"
        "Criterion : Energy Error/Delta Energy (%)\n"
        f"Target    : ({target:g}, {target:g})\n"
        f"Current   : ({energy_err}, {delta_err if delta_err is not None else 0.0})\n"
        "==================\n"
        "Pass|# Tetrahedra|Total Energy (J)|Energy Error (%)|Delta Energy (%)|\n"
        f"   1|      {tets - 5000}|      6.7000e-10|         0.15000|             N/A|\n"
        f"   2|      {tets}|      6.6500e-10|        {energy_err}|          {delta_txt}|\n\n"
    )


_SD_LOSS_RE = __import__("re").compile(r"^\s*(?P<freq>[0-9eE.+\-]+)\s+(?P<body>.*?SL\((?P<sl>[^)]*)\).*)$")


def _write_raw_case(
    workdir: Path,
    freq_hz: float,
    solid_loss_w: float,
    *,
    total=200000,
    tets=40000,
    energy_err=0.031,
    delta_err=0.105,
    converged=True,
    profile_error=False,
    pad_extra_file_bytes=0,
):
    results = workdir / "pmdos_via3d_coupon.aedtresults" / "via3d_coupon_EC.results"
    results.mkdir(parents=True, exist_ok=True)
    sd = results / "DV57_SOL20_PD0_V0.sd"
    sd.write_text(f"1  SL(0.5) DL(0) CL(0)\n{freq_hz:g}  SL({solid_loss_w}) DL(0) CL(0)\n", encoding="utf-8")
    prof = results / "DV57_S18_V0.profile"
    prof.write_text(_profile_text(converged=converged), encoding="utf-8")
    if pad_extra_file_bytes:
        (workdir / "dummy_field_blob.bin").write_bytes(b"\x00\x01\x02" * pad_extra_file_bytes)
    return sd, prof


def _runner_result(
    case_id: str,
    freq_hz: float,
    loss_w: float,
    *,
    total=200000,
    tets=40000,
    energy_err=0.031,
    delta_err=0.105,
    messages=None,
    is_solved=True,
    analyze_returned=True,
    status="UNVERIFIED_LIVE",
    error=None,
    error_stage=None,
    max_passes=12,
    percent_error=1.0,
    post_value_w=None,
):
    cfg = val.build_case_config(
        {
            "case_id": case_id,
            "frequency_hz": freq_hz,
            "mesh_level": "coarse",
            "mesh_max_length_mm": 0.2,
            "mesh_max_elements": 150000,
        }
    )
    post_val = loss_w if post_value_w is None else post_value_w
    freq_str = val.hz_to_aedt_string(freq_hz)
    return {
        "status": status,
        "execute_requested": True,
        "executed": True,
        "session_opened": True,
        "model_built": True,
        "project_saved": True,
        "project_saved_after_solve": True,
        "solve_executed": True,
        "solve_completed": bool(is_solved and analyze_returned and status == "UNVERIFIED_LIVE"),
        "analyze_called": True,
        "analyze_calls": 1,
        "analyze_returned": analyze_returned,
        "is_solved": is_solved,
        "desktop_released": True,
        "verified_live": False,
        "runtime_solution_type": "AC Magnetic",
        "pyaedt_version": "1.9.0",
        "aedt_version_id_runtime": "2026.1",
        "aedt_process_id": 12345,
        "model_units_readback": "mm",
        "material_conductivity_readback_s_per_m": 58.0e6,
        "united_copper_object": "top_copper",
        "object_names_after_region": ["top_copper", "Region"],
        "region": {
            "name": "Region",
            "pad_type": "Absolute Offset",
            "pad_value_mm": [0.0, 0.0, 6.0, 6.0, 6.0, 6.0],
            "bounding_box_mm": [0.0, -7.5, -6.0, 12.0, 7.5, 7.6],
        },
        "terminal_face_ids": {"top_in": 10, "bottom_out": 38},
        "terminal_props": {
            "I_in": {"Faces": [10], "Current": "1.0A", "IsSolid": True, "Point out of terminal": False},
            "I_out": {"Faces": [38], "Current": "1.0A", "IsSolid": True, "Point out of terminal": True},
        },
        "setup_props_readback": {
            "Frequency": freq_str,
            "MaximumPasses": max_passes,
            "MinimumPasses": 1,
            "PercentError": percent_error,
        },
        "aedt_messages": messages
        if messages is not None
        else [
            "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info] Verify conduction path: Conduction path validate success.",
            "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info] Normal completion of simulation on server: Local Machine.",
        ],
        "messages_error": None,
        "profile_entries": [{"key": "Setup_EC_via3d", "status": "Normal Completion"}],
        "mesh_stats_text": _mesh_stats_text(total, tets),
        "convergence_text": _convergence_text(tets=tets, energy_err=energy_err, delta_err=delta_err),
        "postprocess": {
            "attempted": True,
            "ok": True,
            "active_category": "AC Magnetic",
            "categories": {"AC Magnetic": {"quantities": ["CoreLoss", "SolidLoss"]}},
            "available_quantities": ["CoreLoss", "SolidLoss"],
            "loss_expression_candidates": ["CoreLoss", "SolidLoss"],
            "extracted": {
                "SolidLoss": {"x_as_returned": [freq_hz], "value_as_returned": [post_val]},
                "CoreLoss": {"x_as_returned": [freq_hz], "value_as_returned": [0.0]},
            },
            "errors": [],
        },
        "calls": [{"target": "ansys.aedt.core.Maxwell3d", "kwargs": {}}, {"target": "m3d.analyze", "kwargs": {}}],
        "warnings": [],
        "error": error,
        "error_stage": error_stage,
        "release_error": None,
        "settings": cfg.to_dict(),
    }


def _checkpoints(freq_hz=400000.0):
    return [
        {"stage": "parent:spawn_prepared", "status": "RUNNING", "at_utc": "2026-12-28T05:00:00+00:00", "elapsed_s": 0.0},
        {"stage": "runner:analyze_started", "status": "RUNNING", "at_utc": "2026-12-28T05:00:30+00:00", "elapsed_s": 30.0},
        {"stage": "runner:solve_confirmed", "status": "RUNNING", "at_utc": "2026-12-28T05:02:00+00:00", "elapsed_s": 120.0},
        {"stage": "child:runner_returned", "status": "UNVERIFIED_LIVE", "at_utc": "2026-12-28T05:02:10+00:00", "elapsed_s": 130.0},
    ]


def _process_info():
    return {
        "pids_before": {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []},
        "pids_after": {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []},
        "killed_pids": [],
        "leftover_pids": {},
        "cleanup_ok": True,
    }


def _make_case(
    case_id,
    *,
    freq_hz,
    mesh_level,
    required,
    r_ac_ohm,
    total=200000,
    tets=40000,
    max_len_mm=0.2,
    max_elements=150000,
    status="SOLVED",
    solved=True,
    energy_passed=True,
    failed_postchecks=None,
    explicit_solver_error=False,
    removed=True,
    cleanup_status="deleted_after_hash_manifest",
    raw_cleanup=True,
    geom_match=True,
):
    amplitude = 1.0
    loss = 0.5 * r_ac_ohm * amplitude * amplitude if r_ac_ohm is not None else None
    row = (
        {
            "frequency_hz": freq_hz,
            "raw_solid_loss_w": loss,
            "amplitude_a": amplitude,
            "r_ac_equivalent_ohm": r_ac_ohm,
            "r_ac_mohm": r_ac_ohm * 1000.0 if r_ac_ohm is not None else None,
            "r_ac_over_r_dc_naive": (r_ac_ohm / 0.0025108102652911645) if r_ac_ohm is not None else None,
        }
        if r_ac_ohm is not None
        else None
    )
    case = {
        "case_id": case_id,
        "frequency_hz": freq_hz,
        "frequency_khz": freq_hz / 1e3,
        "mesh_level": mesh_level,
        "required": required,
        "purpose": "synthetic",
        "mesh_max_length_mm": max_len_mm,
        "mesh_max_elements": max_elements,
        "case_status": status,
        "solved": solved,
        "explicit_solver_error": explicit_solver_error,
        "postchecks_passed": not failed_postchecks,
        "failed_postchecks": list(failed_postchecks or []),
        "failure_reason": None,
        "results": [row] if row is not None and status == "SOLVED" else [],
        "postchecks": {
            "energy_posterior": {
                "passed": bool(energy_passed),
                "required": True,
                "energy_error_pct": 0.03 if energy_passed else 1.8,
                "delta_energy_pct": 0.1 if energy_passed else 2.5,
                "criterion": "final pass Energy Error/Delta Energy <= 1%",
                "problems": [] if energy_passed else ["Energy Error (%) 1.8 > 1.0"],
            }
        }
        if status not in ("SKIPPED_BUDGET", "NOT_RUN")
        else {},
        "solve": {
            "analyze_returned": True if solved else None,
            "is_solved": True if solved else None,
            "solve_completed": bool(solved),
        },
        "mesh_and_convergence": {
            "statistics": {
                "total_mesh_elements": total,
                "objects": {"top_copper": {"num_tets": tets}},
            }
        },
        "geometry_mesh_settings": {
            "frequency_hz": freq_hz,
            "aedt_version_requested": "2026.1",
            "non_graphical": True,
            "current_amplitude_a": amplitude,
            "model_units_readback": "mm",
            "mesh_max_length_mm": max_len_mm,
            "mesh_max_elements": max_elements,
            "maximum_passes": 12,
            "minimum_passes": 1,
            "percent_error": 1.0,
            "geometry_signature_sha256": (
                "e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815"
                if geom_match
                else "0" * 64
            ),
            "geometry_signature_matches_reference_v014": geom_match,
        },
        "geometry_signature_matches_reference_v014": geom_match,
        "raw_cleanup": (
            {
                "workdir": f"<TEMP>/{val.WORKDIR_PREFIX}test_{case_id}",
                "allowed_root": "<TEMP>",
                "removed": removed,
                "status": cleanup_status,
                "deleted_file_count": 0,
                "total_bytes_deleted": 0,
                "deleted_files": [],
                "error": None,
            }
            if raw_cleanup
            else None
        ),
    }
    if status in ("SKIPPED_BUDGET", "NOT_RUN"):
        case["skipped_reason"] = "synthetic skip"
    return case


def _make_reference(
    *,
    r_ac_ohm=2.416328138e-3,
    total=179101,
    tets=31085,
    max_len_mm=0.2,
    max_elements=150000,
):
    return {
        "available": True,
        "valid": True,
        "real_solved": True,
        "status": "UNVERIFIED_LIVE",
        "run_id": "20261228T051542Z_56228",
        "frequency_hz": 100000.0,
        "mesh_max_length_mm": max_len_mm,
        "mesh_max_elements": max_elements,
        "maximum_passes": 12,
        "minimum_passes": 1,
        "percent_error": 1.0,
        "current_a": 1.0,
        "raw_solid_loss_w": 1.208164069e-3,
        "r_ac_equivalent_ohm": r_ac_ohm,
        "r_ac_mohm": r_ac_ohm * 1000.0,
        "total_mesh_elements": total,
        "top_copper_tets": tets,
        "energy_error_pct": 0.029817,
        "delta_energy_pct": 0.10037,
        "source_sha256": "b10695c68e8b38a85c2ecf093f69d45db03688fe61a7e660ac3ab16db0d155b0",
        "geometry_signature_sha256": "e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815",
    }


def _good_cases():
    return [
        _make_case("400k_coarse", freq_hz=400000.0, mesh_level="coarse", required=True, r_ac_ohm=2.80e-3, total=181000, tets=31200, max_len_mm=0.2, max_elements=150000),
        _make_case("100k_fine", freq_hz=100000.0, mesh_level="fine", required=True, r_ac_ohm=2.40e-3, total=420000, tets=74000, max_len_mm=0.15, max_elements=300000),
        _make_case("400k_fine", freq_hz=400000.0, mesh_level="fine", required=True, r_ac_ohm=2.78e-3, total=425000, tets=74500, max_len_mm=0.15, max_elements=300000),
        _make_case("100k_coarse_repro", freq_hz=100000.0, mesh_level="coarse", required=False, r_ac_ohm=2.4160e-3, total=179101, tets=31085, max_len_mm=0.2, max_elements=150000),
    ]


def _specs():
    return val.build_case_specs(_args())


def _resume_prior_cases():
    cases = _good_cases()
    cases[2] = _make_case(
        "400k_fine",
        freq_hz=400000.0,
        mesh_level="fine",
        required=True,
        r_ac_ohm=None,
        total=None,
        tets=None,
        status="FAILED",
        solved=False,
    )
    cases[3] = val.skipped_case_record(_specs()[3], "SKIPPED_BUDGET", "prior budget skip")
    return cases


def _summary_for(cases=None, reference=None, *, process_cleanup_ok=True, temp_dirs_remaining=None, campaign_complete=True):
    cases = _good_cases() if cases is None else cases
    reference = _make_reference() if reference is None else reference
    return val.build_campaign_summary(
        run_id="test_run",
        reference=reference,
        specs=_specs(),
        cases=cases,
        campaign_meta={
            "total_budget_s": 1200.0,
            "per_case_timebox_s": 600.0,
            "mesh_tolerance_rel": 0.05,
            "repro_tolerance_rel": 0.01,
        },
        checkpoint_meta={},
        process_cleanup={
            "cleanup_ok": process_cleanup_ok,
            "temp_cleanup_ok": not (temp_dirs_remaining or []),
            "leftover_pids": {} if process_cleanup_ok else {"ansysedt.exe": [999]},
            "temp_dirs_remaining_after": list(temp_dirs_remaining or []),
            "new_temp_dirs_remaining": list(temp_dirs_remaining or []),
        },
        temp_dirs_remaining=list(temp_dirs_remaining or []),
        campaign_complete=campaign_complete,
        started_at_utc="2026-12-28T06:00:00+00:00",
        finished_at_utc="2026-12-28T06:10:00+00:00",
        elapsed_s=600.0,
    )


class TestConfigPlanAndDryRun(unittest.TestCase):
    def test_case_plan_order_meshes_and_geometry_unchanged(self):
        specs = val.build_case_specs(_args())
        self.assertEqual([s["case_id"] for s in specs], ["400k_coarse", "100k_fine", "400k_fine", "100k_coarse_repro"])
        self.assertEqual([s["required"] for s in specs], [True, True, True, False])
        self.assertEqual(specs[0]["frequency_hz"], 400000.0)
        self.assertEqual(specs[1]["frequency_hz"], 100000.0)
        self.assertEqual(specs[2]["frequency_hz"], 400000.0)
        self.assertEqual(specs[3]["frequency_hz"], 100000.0)
        self.assertEqual(specs[0]["mesh_max_length_mm"], 0.2)
        self.assertEqual(specs[0]["mesh_max_elements"], 150000)
        self.assertEqual(specs[1]["mesh_max_length_mm"], 0.15)
        self.assertEqual(specs[1]["mesh_max_elements"], 300000)
        self.assertEqual(specs[2]["mesh_max_length_mm"], specs[1]["mesh_max_length_mm"])
        self.assertEqual(specs[3]["mesh_max_length_mm"], specs[0]["mesh_max_length_mm"])
        cfg = val.build_case_config(specs[0])
        self.assertIsInstance(cfg, Via3DConfig)
        self.assertEqual(cfg.via_layout, "2via")
        self.assertEqual(cfg.frequencies_hz, (400000.0,))
        self.assertAlmostEqual(cfg.mesh_max_length_m, 0.2e-3, places=15)
        self.assertEqual(cfg.copper_conductivity_s_per_m, 58.0e6)
        self.assertEqual(cfg.live_region_pad_mm(), [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])
        fine_cfg = val.build_case_config(specs[1])
        self.assertAlmostEqual(fine_cfg.mesh_max_length_m, 0.15e-3, places=15)
        # geometry signature equals the read-only V0.1.4 reference config when present
        ref = val.load_reference_v014()
        if ref.get("available") and ref.get("geometry_signature_sha256"):
            self.assertEqual(val.geometry_signature(cfg), ref["geometry_signature_sha256"])
            self.assertEqual(val.geometry_signature(fine_cfg), ref["geometry_signature_sha256"])
            self.assertTrue(ref["valid"])
            self.assertAlmostEqual(ref["r_ac_mohm"], 2.416328138, places=9)
            self.assertAlmostEqual(ref["energy_error_pct"], 0.029817, places=9)
            self.assertAlmostEqual(ref["delta_energy_pct"], 0.10037, places=9)

    def test_dry_run_payload_and_default_cli_write_nothing(self):
        args = _args()
        specs = val.build_case_specs(args)
        ref = val.load_reference_v014()
        before_modules = set(sys.modules)
        payload = val.build_dry_run_payload(args, "dryrun", specs, ref)
        new_ansys = [name for name in sys.modules if name.startswith("ansys") and name not in before_modules]
        self.assertEqual(new_ansys, [])
        self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertEqual(payload["schema_version"], val.DRY_RUN_SCHEMA_VERSION)
        self.assertFalse(payload["executed"])
        self.assertFalse(payload["solve_executed"])
        self.assertFalse(payload["verified_live"])
        self.assertEqual(payload["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(len(payload["cases_planned"]), 4)
        self.assertEqual(payload["cases_planned"][0]["frequency_hz"], 400000.0)
        self.assertNotIn("deleted_files", json.dumps(payload["reference_v014"]))
        json.dumps(payload, allow_nan=False)

        with tempfile.TemporaryDirectory() as tmp:
            outdir = Path(tmp) / "out"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--outdir", str(outdir), "--run-id", "dry_cli_test"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            parsed = json.loads(completed.stdout)
            self.assertEqual(parsed["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertFalse(outdir.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_bad_cli_args_rejected_before_aedt(self):
        bad_lists = [
            ["--timebox-s", "0"],
            ["--timebox-s", "-5"],
            ["--total-budget-s", "0"],
            ["--fine-mesh-mm", "0.2"],
            ["--fine-mesh-mm", "0.25", "--coarse-mesh-mm", "0.2"],
            ["--max-passes", "0"],
            ["--cores", "0"],
            ["--percent-error", "0"],
            ["--run-id", "bad id"],
            ["--outdir", str(ROOT / "artifacts" / "maxwell_via3d")],
            ["--outdir", str(ROOT / "artifacts" / "maxwell_via3d" / "nested")],
        ]
        for argv in bad_lists:
            with self.subTest(argv=argv):
                with mock.patch("sys.stderr"):
                    with self.assertRaises(SystemExit) as ctx:
                        val.main(argv)
                self.assertEqual(ctx.exception.code, 2)


class TestConvergenceAndEnergy(unittest.TestCase):
    def test_convergence_prop_parser_and_energy_posterior(self):
        conv = val.parse_convergence_prop(_convergence_text(tets=102000, energy_err=0.031, delta_err=0.105))
        self.assertTrue(conv["available"])
        self.assertEqual(conv["completed_passes"], 2)
        self.assertEqual(conv["max_passes"], 12)
        self.assertEqual(len(conv["passes"]), 2)
        self.assertEqual(conv["passes"][0]["pass"], 1)
        self.assertIsNone(conv["passes"][0]["delta_energy_pct"])
        self.assertAlmostEqual(conv["last_pass"]["energy_error_pct"], 0.031, places=9)
        self.assertAlmostEqual(conv["last_pass"]["delta_energy_pct"], 0.105, places=9)
        self.assertAlmostEqual(conv["last_pass"]["total_energy_j"], 6.65e-10, places=18)
        energy = val.evaluate_energy_posterior(conv, 1.0)
        self.assertTrue(energy["passed"])
        self.assertEqual(energy["problems"], [])

        conv_ee = val.parse_convergence_prop(_convergence_text(energy_err=1.5, delta_err=0.2))
        e1 = val.evaluate_energy_posterior(conv_ee, 1.0)
        self.assertFalse(e1["passed"])
        self.assertTrue(any("Energy Error" in p for p in e1["problems"]))

        conv_de = val.parse_convergence_prop(_convergence_text(energy_err=0.2, delta_err=None))
        e2 = val.evaluate_energy_posterior(conv_de, 1.0)
        self.assertFalse(e2["passed"])
        self.assertTrue(any("Delta Energy" in p for p in e2["problems"]))

        conv_max = val.parse_convergence_prop(_convergence_text(completed=13, maximum=12))
        e3 = val.evaluate_energy_posterior(conv_max, 1.0)
        self.assertFalse(e3["passed"])
        self.assertTrue(any("completed passes" in p for p in e3["problems"]))

        empty = val.parse_convergence_prop("")
        self.assertFalse(empty["available"])
        e4 = val.evaluate_energy_posterior(empty, 1.0)
        self.assertFalse(e4["passed"])
        self.assertTrue(e4["problems"])


class TestCleanupAndTimebox(unittest.TestCase):
    def test_workdir_confinement_and_hashed_cleanup_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = val.resolve_validation_workdir(None, "runA", "100k_fine", allowed_root=root)
            self.assertEqual(wd.parent, root.resolve())
            self.assertTrue(wd.name.startswith(val.WORKDIR_PREFIX))
            self.assertIn("runA_100k_fine", wd.name)
            with self.assertRaises(ValueError):
                val.resolve_validation_workdir(root / "wrong_prefix_tmp_x", "runA", "100k_fine", allowed_root=root)
            with self.assertRaises(ValueError):
                val.resolve_validation_workdir(root / "nested" / f"{val.WORKDIR_PREFIX}x", "runA", "100k_fine", allowed_root=root)
            wd.mkdir()
            (wd / "a.txt").write_bytes(b"alpha")
            (wd / "sub").mkdir()
            (wd / "sub" / "b.bin").write_bytes(b"\x00\x01beta")
            nonempty = root / f"{val.WORKDIR_PREFIX}busy"
            nonempty.mkdir()
            (nonempty / "keep.txt").write_text("user data", encoding="utf-8")
            with self.assertRaises(ValueError):
                val.resolve_validation_workdir(nonempty, "runA", "100k_fine", allowed_root=root)
            self.assertTrue((nonempty / "keep.txt").is_file())

            manifest = val.via_live.cleanup_workdir_with_manifest(wd, allowed_root=root, prefix=val.WORKDIR_PREFIX)
            clean = val.sanitize_cleanup_manifest(manifest, wd)
            self.assertTrue(clean["removed"])
            self.assertEqual(clean["status"], "deleted_after_hash_manifest")
            self.assertEqual(clean["workdir"], f"<TEMP>/{wd.name}")
            self.assertEqual(clean["allowed_root"], "<TEMP>")
            self.assertEqual(clean["deleted_file_count"], 2)
            self.assertEqual(clean["total_bytes_deleted"], 11)
            self.assertFalse(wd.exists())
            got = {f["relative_path"]: (f["size_bytes"], f["sha256"]) for f in clean["deleted_files"]}
            self.assertEqual(
                got,
                {
                    "a.txt": (5, hashlib.sha256(b"alpha").hexdigest()),
                    "sub/b.bin": (6, hashlib.sha256(b"\x00\x01beta").hexdigest()),
                },
            )
            self.assertNotIn(str(root), json.dumps(clean))

    def test_ensure_safe_outdir_refuses_old_v014_directory(self):
        self.assertEqual(val.ensure_safe_outdir(val.DEFAULT_ARTIFACT_DIR), val.DEFAULT_ARTIFACT_DIR.resolve())
        with self.assertRaises(ValueError):
            val.ensure_safe_outdir(ROOT / "artifacts" / "maxwell_via3d")
        with self.assertRaises(ValueError):
            val.ensure_safe_outdir(ROOT / "artifacts" / "maxwell_via3d" / "child")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(val.ensure_safe_outdir(tmp), Path(tmp).resolve())

    def test_timebox_kills_dummy_runaway_child_and_keeps_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / f"{val.WORKDIR_PREFIX}timeout"
            workdir.mkdir()
            code = (
                "import json,pathlib,time;"
                f"p=pathlib.Path(r'{workdir / 'checkpoint.json'}');"
                "p.write_text(json.dumps({'stage':'dummy:running','history':[{'stage':'dummy:running'}]}),encoding='utf-8');"
                "print('dummy validation child started',flush=True);"
                "time.sleep(30)"
            )
            t0 = time.monotonic()
            result = val.RUN_MANAGED_CHILD(
                [sys.executable, "-c", code],
                workdir,
                0.8,
                pids_before=_empty_snapshot(),
                snapshot_fn=_empty_snapshot,
                post_wait_s=0.0,
                kill_wait_s=0.0,
                poll_interval_s=0.05,
            )
            self.assertLess(time.monotonic() - t0, 25.0)
            self.assertTrue(result["timed_out"])
            self.assertIn("dummy validation child started", "\n".join(result["child_log_tail"]))
            history, last, _ = val.via_live.read_checkpoint_history(workdir / "checkpoint.json")
            self.assertEqual([e["stage"] for e in history], ["dummy:running"])
            self.assertEqual(last, "dummy:running")
            self.assertTrue(result["process_info"]["cleanup_ok"])


class TestCaseRecordAndSummarySchema(unittest.TestCase):
    def _build_record(self, workdir: Path, spec: dict, rr: dict | None, *, timed_out=False, checkpoints=None, messages_error=None):
        cfg = val.build_case_config(spec)
        rr = dict(rr) if rr is not None else None
        if rr is not None and messages_error is not None:
            rr["messages_error"] = messages_error
        process_info = _process_info()
        if timed_out:
            process_info = {
                **_process_info(),
                "pids_after": {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []},
            }
        return val.build_case_record(
            spec=spec,
            workdir=workdir,
            config=cfg,
            reference=_make_reference(),
            runner_result=rr,
            child_status={"ok": True} if rr else None,
            child_exit_code=0,
            timed_out=timed_out,
            timebox_s=600.0,
            effective_timebox_s=600.0,
            timebox_limited_by_budget=False,
            checkpoints=_checkpoints() if checkpoints is None else checkpoints,
            timeout_last_stage="runner:analyze_started" if timed_out else None,
            child_log_tail=[f"PyAEDT INFO: dummy line at {workdir / 'convergence.prop'}", "second"],
            process_info=process_info,
            started_at_utc="2026-12-28T05:00:00+00:00",
            finished_at_utc="2026-12-28T05:02:10+00:00",
            elapsed_s=130.0,
        )

    def test_synthetic_success_case_record_all_required_postchecks(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / f"{val.WORKDIR_PREFIX}case1"
            workdir.mkdir()
            spec = val.build_case_specs(_args())[0]
            loss = 0.0014
            _write_raw_case(workdir, 400000.0, loss, total=181000, tets=31200)
            rr = _runner_result("400k_coarse", 400000.0, loss, total=181000, tets=31200)
            rec = self._build_record(workdir, spec, rr)
            self.assertEqual(rec["case_status"], "SOLVED")
            self.assertTrue(rec["solved"])
            self.assertEqual(rec["failed_postchecks"], [])
            self.assertTrue(rec["postchecks"]["energy_posterior"]["passed"])
            self.assertAlmostEqual(rec["postchecks"]["energy_posterior"]["energy_error_pct"], 0.031, places=9)
            self.assertAlmostEqual(rec["postchecks"]["energy_posterior"]["delta_energy_pct"], 0.105, places=9)
            row = rec["results"][0]
            self.assertAlmostEqual(row["raw_solid_loss_w"], loss, places=15)
            self.assertAlmostEqual(row["r_ac_equivalent_ohm"], 2 * loss, places=15)
            self.assertAlmostEqual(row["r_ac_mohm"], 2000 * loss, places=12)
            self.assertEqual(rec["mesh_and_convergence"]["statistics"]["total_mesh_elements"], 181000)
            self.assertEqual(rec["mesh_and_convergence"]["statistics"]["objects"]["top_copper"]["num_tets"], 31200)
            self.assertEqual(rec["geometry_mesh_settings"]["mesh_max_length_mm"], 0.2)
            self.assertEqual(rec["geometry_mesh_settings"]["mesh_max_elements"], 150000)
            self.assertTrue(rec["geometry_mesh_settings"]["geometry_signature_matches_reference_v014"])
            self.assertAlmostEqual(rec["solve"]["solve_s"], 90.0, places=6)
            self.assertEqual(rec["solve"]["analyze_returned"], True)
            self.assertEqual(rec["solve"]["is_solved"], True)
            self.assertEqual(rec["raw_extraction"]["raw_points"][0]["frequency_hz"], 400000.0)
            self.assertNotIn(str(workdir), json.dumps(rec))
            self.assertIn(f"<TEMP>/{workdir.name}", rec["child_log_tail"][0])
            self.assertTrue(rec["child_log_tail"][0].endswith("convergence.prop"))

            # wrong frequency readback must fail settings postcheck
            rr_bad = _runner_result("400k_coarse", 100000.0, loss, total=181000, tets=31200)
            rr_bad["setup_props_readback"]["Frequency"] = "100kHz"
            rec_bad = self._build_record(workdir, spec, rr_bad)
            self.assertIn("geometry_mesh_settings_recorded", rec_bad["failed_postchecks"])

    def test_explicit_solver_error_forces_case_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / f"{val.WORKDIR_PREFIX}case_err"
            workdir.mkdir()
            spec = val.build_case_specs(_args())[0]
            loss = 0.0014
            _write_raw_case(workdir, 400000.0, loss)
            rr = _runner_result(
                "400k_coarse",
                400000.0,
                loss,
                messages=[
                    "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info] Normal completion of simulation on server: Local Machine.",
                    "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC, [error] Engine Detected Error",
                ],
            )
            rec = self._build_record(workdir, spec, rr)
            self.assertEqual(rec["case_status"], "FAILED")
            self.assertFalse(rec["solved"])
            self.assertTrue(rec["explicit_solver_error"])
            self.assertIn("normal_completion_message", rec["failed_postchecks"])

    def test_timeout_without_runner_result_is_recorded_not_faked(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / f"{val.WORKDIR_PREFIX}case_to"
            workdir.mkdir()
            spec = val.build_case_specs(_args())[0]
            rec = self._build_record(workdir, spec, None, timed_out=True)
            self.assertEqual(rec["case_status"], "TIMEOUT")
            self.assertFalse(rec["solved"])
            self.assertIn("timebox", rec["failure_reason"])
            self.assertEqual(rec["results"], [])
            self.assertIsNone(rec["solve"]["analyze_returned"])
            self.assertEqual(rec["harness"]["timeout_last_stage"], "runner:analyze_started")

    def test_failed_non_aedt_attempt_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / f"{val.WORKDIR_PREFIX}case_fail"
            workdir.mkdir()
            spec = val.build_case_specs(_args())[0]
            rr = {
                "status": "FAILED",
                "analyze_called": False,
                "analyze_returned": None,
                "is_solved": None,
                "solve_completed": False,
                "error": "RuntimeError: dummy child failure",
                "error_stage": "construct",
                "aedt_messages": [],
                "calls": [],
            }
            rec = self._build_record(workdir, spec, rr)
            self.assertEqual(rec["case_status"], "FAILED")
            self.assertFalse(rec["solved"])
            self.assertIn("dummy child failure", rec["failure_reason"])
            self.assertIn("solve_completed", rec["failed_postchecks"])

    def test_good_synthetic_summary_is_verified_and_schema_valid(self):
        summary = _summary_for()
        self.assertEqual(summary["status"], "VERIFIED_LIVE_BENCHMARK")
        self.assertTrue(summary["verified_live_benchmark"])
        self.assertTrue(summary["verified_live"])
        self.assertTrue(summary["criteria"]["all_passed"])
        self.assertEqual(summary["criteria"]["failed_criteria"], [])
        self.assertTrue(summary["mesh_convergence"]["all_passed"])
        self.assertTrue(summary["mesh_convergence"]["per_frequency"]["100k"]["passed"])
        self.assertTrue(summary["mesh_convergence"]["per_frequency"]["400k"]["passed"])
        p100 = summary["mesh_convergence"]["per_frequency"]["100k"]
        self.assertAlmostEqual(p100["abs_relative_change"], abs(2.40 - 2.416328138) / 2.416328138, places=12)
        self.assertLess(p100["signed_relative_change_pct"], 0.0)
        p400 = summary["mesh_convergence"]["per_frequency"]["400k"]
        self.assertAlmostEqual(p400["abs_relative_change"], abs(2.78 - 2.80) / 2.80, places=12)
        self.assertTrue(summary["frequency_trend"]["passed"])
        self.assertEqual(summary["frequency_trend"]["direction"], "increasing")
        self.assertAlmostEqual(summary["frequency_trend"]["coarse"]["ratio_400k_over_100k"], 2.80 / 2.416328138, places=9)
        self.assertAlmostEqual(summary["frequency_trend"]["fine"]["ratio_400k_over_100k"], 2.78 / 2.40, places=9)
        self.assertTrue(summary["reproducibility"]["performed"])
        self.assertTrue(summary["reproducibility"]["passed"])
        self.assertTrue(summary["reproducibility"]["mesh_stats_identical"])
        self.assertEqual(val.validate_summary_schema(summary), [])
        md = val.render_markdown(summary)
        self.assertIn("VERIFIED_LIVE_BENCHMARK", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("2.416328", md)
        self.assertIn("网格收敛", md)
        with tempfile.TemporaryDirectory() as tmp:
            json_path, md_path = val.write_summary_artifacts(summary, tmp)
            self.assertLess(json_path.stat().st_size, val.MAX_SUMMARY_BYTES)
            self.assertTrue(md_path.is_file())
            on_disk = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(val.validate_summary_schema(on_disk), [])

    def test_strict_degradation_when_mesh_not_converged(self):
        cases = _good_cases()
        cases[1] = _make_case("100k_fine", freq_hz=100000.0, mesh_level="fine", required=True, r_ac_ohm=2.62e-3, total=420000, tets=74000, max_len_mm=0.15, max_elements=300000)
        summary = _summary_for(cases)
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
        self.assertFalse(summary["verified_live_benchmark"])
        self.assertIn("mesh_convergence_100k", summary["criteria"]["failed_criteria"])
        self.assertFalse(summary["mesh_convergence"]["per_frequency"]["100k"]["passed"])
        self.assertEqual(val.validate_summary_schema(summary), [])

        cases2 = _good_cases()
        cases2[2] = _make_case("400k_fine", freq_hz=400000.0, mesh_level="fine", required=True, r_ac_ohm=2.97e-3, total=425000, tets=74500, max_len_mm=0.15, max_elements=300000)
        summary2 = _summary_for(cases2)
        self.assertEqual(summary2["status"], "UNVERIFIED_LIVE")
        self.assertIn("mesh_convergence_400k", summary2["criteria"]["failed_criteria"])

    def test_strict_degradation_when_frequency_trend_or_energy_or_cleanup_fails(self):
        # negative frequency trend
        cases = _good_cases()
        cases[0] = _make_case("400k_coarse", freq_hz=400000.0, mesh_level="coarse", required=True, r_ac_ohm=2.20e-3, total=181000, tets=31200, max_len_mm=0.2, max_elements=150000)
        cases[2] = _make_case("400k_fine", freq_hz=400000.0, mesh_level="fine", required=True, r_ac_ohm=2.18e-3, total=425000, tets=74500, max_len_mm=0.15, max_elements=300000)
        summary = _summary_for(cases)
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
        self.assertIn("frequency_trend_positive", summary["criteria"]["failed_criteria"])
        self.assertFalse(summary["frequency_trend"]["passed"])

        # energy posterior failure on one required case
        cases_e = _good_cases()
        cases_e[0] = _make_case(
            "400k_coarse",
            freq_hz=400000.0,
            mesh_level="coarse",
            required=True,
            r_ac_ohm=2.80e-3,
            total=181000,
            tets=31200,
            energy_passed=False,
            failed_postchecks=["energy_posterior"],
        )
        summary_e = _summary_for(cases_e)
        self.assertEqual(summary_e["status"], "UNVERIFIED_LIVE")
        self.assertIn("energy_posterior_all_passed", summary_e["criteria"]["failed_criteria"])
        self.assertIn("required_case_postchecks_passed", summary_e["criteria"]["failed_criteria"])

        # cleanup failure (case manifest removed False)
        cases_c = _good_cases()
        cases_c[0] = _make_case(
            "400k_coarse",
            freq_hz=400000.0,
            mesh_level="coarse",
            required=True,
            r_ac_ohm=2.80e-3,
            total=181000,
            tets=31200,
            removed=False,
            cleanup_status="cleanup_failed",
        )
        summary_c = _summary_for(cases_c)
        self.assertEqual(summary_c["status"], "UNVERIFIED_LIVE")
        self.assertIn("process_and_temp_cleanup", summary_c["criteria"]["failed_criteria"])

        # process leftover / temp dir remaining
        summary_p = _summary_for(_good_cases(), process_cleanup_ok=False, temp_dirs_remaining=["maxwell_via_validation_tmp_xyz"])
        self.assertEqual(summary_p["status"], "UNVERIFIED_LIVE")
        self.assertIn("process_and_temp_cleanup", summary_p["criteria"]["failed_criteria"])

    def test_failed_or_missing_or_solver_error_cases_degrade_honestly(self):
        # one required case TIMEOUT while others succeed -> UNVERIFIED, case recorded
        cases = _good_cases()
        cases[2] = _make_case("400k_fine", freq_hz=400000.0, mesh_level="fine", required=True, r_ac_ohm=None, total=None, tets=None, status="TIMEOUT", solved=False)
        summary = _summary_for(cases)
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
        self.assertFalse(summary["verified_live_benchmark"])
        self.assertIn("required_cases_all_solved", summary["criteria"]["failed_criteria"])
        self.assertIn("400k_fine:TIMEOUT", summary["status_reason"])

        # all failed -> FAILED
        all_failed = [_make_case(s["case_id"], freq_hz=s["frequency_hz"], mesh_level=s["mesh_level"], required=s["required"], r_ac_ohm=None, total=None, tets=None, status="FAILED", solved=False) for s in _specs()]
        summary_failed = _summary_for(all_failed)
        self.assertEqual(summary_failed["status"], "FAILED")
        self.assertFalse(summary_failed["verified_live_benchmark"])
        self.assertEqual(val.validate_summary_schema(summary_failed), [])

        # explicit solver error in one solved case -> FAILED
        cases_err = _good_cases()
        cases_err[0] = _make_case("400k_coarse", freq_hz=400000.0, mesh_level="coarse", required=True, r_ac_ohm=2.80e-3, total=181000, tets=31200, explicit_solver_error=True, failed_postchecks=["normal_completion_message"])
        summary_err = _summary_for(cases_err)
        self.assertEqual(summary_err["status"], "FAILED")
        self.assertIn("no_explicit_solver_errors", summary_err["criteria"]["failed_criteria"])

        # provisional campaign (not complete) never claims VERIFIED
        summary_prov = _summary_for(campaign_complete=False)
        self.assertEqual(summary_prov["status"], "UNVERIFIED_LIVE")
        self.assertFalse(summary_prov["verified_live_benchmark"])
        self.assertEqual(val.validate_summary_schema(summary_prov), [])

    def test_reproducibility_optional_rule_and_mismatch(self):
        # skipped optional reproduction still allows VERIFIED
        cases = _good_cases()
        cases[3] = {"case_id": "100k_coarse_repro", "frequency_hz": 100000.0, "frequency_khz": 100.0, "mesh_level": "coarse", "required": False, "mesh_max_length_mm": 0.2, "mesh_max_elements": 150000, "case_status": "SKIPPED_BUDGET", "solved": False, "explicit_solver_error": False, "failed_postchecks": ["not_executed"], "results": [], "postchecks": {}, "raw_cleanup": None, "skipped_reason": "budget gate"}
        summary = _summary_for(cases)
        self.assertEqual(summary["status"], "VERIFIED_LIVE_BENCHMARK")
        self.assertFalse(summary["reproducibility"]["performed"])
        self.assertIsNone(summary["reproducibility"]["passed"])
        self.assertFalse(summary["criteria"]["evaluations"]["reproducibility_100k_coarse"]["required"])
        self.assertEqual(val.validate_summary_schema(summary), [])

        # executed reproduction with >1% difference blocks VERIFIED
        cases_bad = _good_cases()
        cases_bad[3] = _make_case("100k_coarse_repro", freq_hz=100000.0, mesh_level="coarse", required=False, r_ac_ohm=2.50e-3, total=179101, tets=31085, max_len_mm=0.2, max_elements=150000)
        summary_bad = _summary_for(cases_bad)
        self.assertEqual(summary_bad["status"], "UNVERIFIED_LIVE")
        self.assertIn("reproducibility_100k_coarse", summary_bad["criteria"]["failed_criteria"])
        self.assertTrue(summary_bad["reproducibility"]["performed"])
        self.assertFalse(summary_bad["reproducibility"]["passed"])

    def test_schema_validator_rejects_tampering(self):
        summary = _summary_for()
        self.assertEqual(val.validate_summary_schema(summary), [])
        bad = json.loads(json.dumps(summary))
        bad["status"] = "UNVERIFIED_LIVE"
        bad["verified_live_benchmark"] = True
        self.assertTrue(any("verified_live_benchmark" in p for p in val.validate_summary_schema(bad)))

        bad2 = json.loads(json.dumps(summary))
        bad2["criteria"]["evaluations"]["mesh_convergence_100k"]["passed"] = False
        self.assertNotEqual(val.validate_summary_schema(bad2), [])

        bad3 = json.loads(json.dumps(summary))
        bad3["cases"][0]["results"][0]["r_ac_equivalent_ohm"] = 99.0
        self.assertTrue(any("r_ac_equivalent_ohm" in p for p in val.validate_summary_schema(bad3)))

        bad4 = json.loads(json.dumps(summary))
        bad4["cases"][0]["raw_cleanup"]["deleted_file_count"] = 3
        self.assertTrue(any("deleted_file_count" in p for p in val.validate_summary_schema(bad4)))

        bad5 = json.loads(json.dumps(summary))
        bad5["cases"][0]["raw_cleanup"]["workdir"] = "D:\\Temp\\absolute\\path"
        self.assertTrue(any("absolute host path" in p for p in val.validate_summary_schema(bad5)))

        bad6 = json.loads(json.dumps(summary))
        bad6["schema_version"] = "wrong"
        self.assertTrue(any("schema_version" in p for p in val.validate_summary_schema(bad6)))

        bad7 = json.loads(json.dumps(summary))
        bad7["cases"][0]["raw_cleanup"]["deleted_files"] = [{"relative_path": "x", "size_bytes": 1, "sha256": "nothex"}]
        bad7["cases"][0]["raw_cleanup"]["deleted_file_count"] = 1
        bad7["cases"][0]["raw_cleanup"]["total_bytes_deleted"] = 1
        self.assertTrue(any("sha256" in p for p in val.validate_summary_schema(bad7)))

    def test_compactness_trims_optional_text_under_budget(self):
        summary = _summary_for()
        big = "x" * 50000
        summary["cases"][0]["mesh_and_convergence"]["statistics_raw_text"] = big
        summary["cases"][0]["solve"]["aedt_messages_tail"] = [big] * 8
        summary["cases"][0]["child_log_tail"] = [big] * 30
        summary["cases"][0]["raw_cleanup"]["deleted_dirs"] = ["d" * 1000] * 50
        compact = val.ensure_compact_summary(summary, max_bytes=120000)
        text = json.dumps(compact, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        self.assertLess(len(text.encode("utf-8")), 120000)
        self.assertTrue(compact.get("compactness_adjustments"))
        self.assertEqual(val.validate_summary_schema(compact), [])


def _fake_success_child(r_map, stats_map, calls):
    """Build a fake non-AEDT managed child that writes valid synthetic case files."""
    def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
        workdir = Path(workdir)
        spec = json.loads((workdir / "case_spec.json").read_text(encoding="utf-8"))
        cid = spec["case_id"]
        calls.append(cid)
        if cid not in r_map:
            raise AssertionError(f"unexpected case executed: {cid}")
        total, tets = stats_map[cid]
        loss = 0.5 * r_map[cid]
        _write_raw_case(workdir, spec["frequency_hz"], loss, total=total, tets=tets)
        rr = _runner_result(cid, spec["frequency_hz"], loss, total=total, tets=tets)
        (workdir / RUNNER_RESULT_FILENAME).write_text(json.dumps(rr), encoding="utf-8")
        (workdir / "live_child_status.json").write_text(json.dumps({"ok": True, "case_id": cid}), encoding="utf-8")
        (workdir / "pmdos_via3d_coupon.aedt").write_text("dummy project", encoding="utf-8")
        hist = _checkpoints(spec["frequency_hz"])
        (workdir / "checkpoint.json").write_text(json.dumps({"stage": hist[-1]["stage"], "history": hist}), encoding="utf-8")
        return {
            "timed_out": False,
            "child_exit_code": 0,
            "elapsed_s": 2.0,
            "pids_before": pids_before if pids_before is not None else _empty_snapshot(),
            "process_info": _process_info(),
            "child_log_tail": ["fake non-AEDT child ok"],
        }

    return fake_managed


class TestParentOrchestrationOffline(unittest.TestCase):
    def test_parent_success_with_fake_non_aedt_child_and_budget_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            temp_root = tmp / "temp_root"
            outdir = tmp / "artifacts"
            temp_root.mkdir()
            args = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "1200",
                    "--timebox-s",
                    "600",
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir),
                    "--run-id",
                    "offline_ok",
                ]
            )
            r_map = {
                "400k_coarse": 2.80e-3,
                "100k_fine": 2.40e-3,
                "400k_fine": 2.78e-3,
                "100k_coarse_repro": 2.4160e-3,
            }
            stats_map = {
                "400k_coarse": (181000, 31200),
                "100k_fine": (420000, 74000),
                "400k_fine": (425000, 74500),
                "100k_coarse_repro": (179101, 31085),
            }

            def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
                workdir = Path(workdir)
                spec = json.loads((workdir / "case_spec.json").read_text(encoding="utf-8"))
                cid = spec["case_id"]
                total, tets = stats_map[cid]
                loss = 0.5 * r_map[cid]
                _write_raw_case(workdir, spec["frequency_hz"], loss, total=total, tets=tets, pad_extra_file_bytes=256)
                rr = _runner_result(cid, spec["frequency_hz"], loss, total=total, tets=tets)
                (workdir / RUNNER_RESULT_FILENAME).write_text(json.dumps(rr), encoding="utf-8")
                (workdir / "live_child_status.json").write_text(json.dumps({"ok": True, "case_id": cid}), encoding="utf-8")
                (workdir / "pmdos_via3d_coupon.aedt").write_text("dummy project", encoding="utf-8")
                hist = _checkpoints(spec["frequency_hz"])
                (workdir / "checkpoint.json").write_text(json.dumps({"stage": hist[-1]["stage"], "history": hist}), encoding="utf-8")
                return {
                    "timed_out": False,
                    "child_exit_code": 0,
                    "elapsed_s": 2.0,
                    "pids_before": pids_before if pids_before is not None else _empty_snapshot(),
                    "process_info": _process_info(),
                    "child_log_tail": ["fake non-AEDT child ok"],
                }

            summary = val.run_validation_parent(
                args,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=fake_managed,
            )
            self.assertEqual(summary["status"], "VERIFIED_LIVE_BENCHMARK", summary["status_reason"])
            self.assertTrue(summary["verified_live_benchmark"])
            self.assertTrue(summary["campaign_complete"])
            self.assertEqual(len(summary["cases"]), 4)
            self.assertTrue(all(c["case_status"] == "SOLVED" for c in summary["cases"]))
            self.assertTrue(all(c["raw_cleanup"]["removed"] for c in summary["cases"]))
            self.assertEqual(summary["raw_cleanup_total"]["executed_cases_with_cleanup"], 4)
            self.assertGreaterEqual(summary["raw_cleanup_total"]["deleted_file_count"], 16)
            self.assertTrue(summary["process_cleanup"]["cleanup_ok"])
            self.assertTrue(summary["process_cleanup"]["temp_cleanup_ok"])
            self.assertEqual(summary["process_cleanup"]["temp_dirs_remaining_after"], [])
            self.assertEqual(list(temp_root.iterdir()), [])
            json_path = outdir / val.SUMMARY_JSON_NAME
            md_path = outdir / val.SUMMARY_MD_NAME
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            self.assertLess(json_path.stat().st_size, val.MAX_SUMMARY_BYTES)
            on_disk = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(val.validate_summary_schema(on_disk), [])
            self.assertEqual(on_disk["status"], "VERIFIED_LIVE_BENCHMARK")
            serialized = json.dumps(on_disk)
            self.assertNotIn("D:\\\\", serialized)
            self.assertNotIn("C:\\\\", serialized)
            self.assertEqual(on_disk["cases"][0]["child_argv_summary"][0], "python")
            for case in on_disk["cases"]:
                self.assertNotIn("D:\\", json.dumps(case["raw_cleanup"]))
                self.assertEqual(case["raw_cleanup"]["allowed_root"], "<TEMP>")
                rels = {f["relative_path"] for f in case["raw_cleanup"]["deleted_files"]}
                self.assertIn("pmdos_via3d_coupon.aedt", rels)
                for item in case["raw_cleanup"]["deleted_files"]:
                    self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")

            # ---- budget-skip path: nothing can start, no AEDT, honest FAILED ----
            outdir_skip = tmp / "artifacts_skip"
            args_skip = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "10",
                    "--min-case-budget-s",
                    "90",
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir_skip),
                    "--run-id",
                    "offline_skip",
                ]
            )
            calls = []

            def fail_if_called(*a, **k):
                calls.append(1)
                raise AssertionError("managed child must not run when budget gate rejects every case")

            summary_skip = val.run_validation_parent(
                args_skip,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=fail_if_called,
            )
            self.assertEqual(calls, [])
            self.assertEqual(summary_skip["status"], "FAILED")
            self.assertTrue(all(c["case_status"] == "SKIPPED_BUDGET" for c in summary_skip["cases"]))
            self.assertTrue(summary_skip["campaign"]["budget_exhausted"])
            self.assertEqual(val.validate_summary_schema(summary_skip), [])
            self.assertTrue((outdir_skip / val.SUMMARY_JSON_NAME).is_file())

    def test_parent_failure_path_with_fake_dummy_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            temp_root = tmp / "temp_root"
            outdir = tmp / "artifacts"
            temp_root.mkdir()
            args = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "1200",
                    "--timebox-s",
                    "60",
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir),
                    "--run-id",
                    "offline_fail",
                ]
            )

            def fake_fail(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
                workdir = Path(workdir)
                (workdir / "partial.tmp").write_text("partial", encoding="utf-8")
                (workdir / RUNNER_RESULT_FILENAME).write_text(
                    json.dumps(
                        {
                            "status": "FAILED",
                            "analyze_called": False,
                            "analyze_returned": None,
                            "is_solved": None,
                            "solve_completed": False,
                            "error": "RuntimeError: dummy child failure",
                            "error_stage": "construct",
                            "aedt_messages": [],
                            "calls": [],
                        }
                    ),
                    encoding="utf-8",
                )
                return {
                    "timed_out": False,
                    "child_exit_code": 1,
                    "elapsed_s": 0.5,
                    "pids_before": pids_before if pids_before is not None else _empty_snapshot(),
                    "process_info": _process_info(),
                    "child_log_tail": ["dummy failure child ran"],
                }

            summary = val.run_validation_parent(
                args,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=fake_fail,
            )
            self.assertEqual(summary["status"], "FAILED")
            self.assertFalse(summary["verified_live_benchmark"])
            self.assertTrue(all(c["case_status"] == "FAILED" for c in summary["cases"]))
            self.assertTrue(all(c["raw_cleanup"]["removed"] for c in summary["cases"]))
            rels = {f["relative_path"] for f in summary["cases"][0]["raw_cleanup"]["deleted_files"]}
            self.assertIn("partial.tmp", rels)
            self.assertIn("case_spec.json", rels)
            self.assertEqual(list(temp_root.iterdir()), [])
            json_path = outdir / val.SUMMARY_JSON_NAME
            on_disk = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(val.validate_summary_schema(on_disk), [])
            self.assertIn("dummy child failure", on_disk["status_reason"])
            md = (outdir / val.SUMMARY_MD_NAME).read_text(encoding="utf-8")
            self.assertIn("失败 case 证据", md)
            self.assertIn("FAILED", md)


    def test_stop_after_first_memory_failure_skips_remaining_and_records_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            temp_root = tmp / "temp_root"
            outdir = tmp / "artifacts"
            temp_root.mkdir()
            args = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "900",
                    "--timebox-s",
                    "600",
                    "--cores",
                    "2",
                    "--memory-gate-gb",
                    "5.0",
                    "--stop-after-first-memory-failure",
                    "--campaign-label",
                    "V0.1.6",
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir),
                    "--run-id",
                    "offline_memory_stop",
                ]
            )
            calls = []
            mem_snap = {"available_physical_gb": 4.0, "total_physical_gb": 15.8, "source": "test_fake", "error": None}

            def fake_memory_failure(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
                workdir = Path(workdir)
                spec = json.loads((workdir / "case_spec.json").read_text(encoding="utf-8"))
                cid = spec["case_id"]
                calls.append(cid)
                rr = {
                    "status": "FAILED",
                    "analyze_called": True,
                    "analyze_returned": False,
                    "is_solved": None,
                    "solve_completed": False,
                    "error": "RuntimeError: m3d.analyze returned falsy (False)",
                    "error_stage": "analyze",
                    "aedt_messages": [
                        "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info] Verify conduction path: Conduction path validate success.",
                        "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [error] Process '3dedy' terminated abnormally.  It may have run out of memory or could have been killed by the user.",
                        "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [error] Simulation completed with execution error on server: Local Machine.",
                    ],
                    "calls": [],
                }
                (workdir / RUNNER_RESULT_FILENAME).write_text(json.dumps(rr), encoding="utf-8")
                (workdir / "live_child_status.json").write_text(json.dumps({"ok": True, "case_id": cid}), encoding="utf-8")
                (workdir / "pmdos_via3d_coupon.aedt").write_text("dummy project", encoding="utf-8")
                hist = _checkpoints(spec["frequency_hz"])
                (workdir / "checkpoint.json").write_text(json.dumps({"stage": hist[-1]["stage"], "history": hist}), encoding="utf-8")
                return {
                    "timed_out": False,
                    "child_exit_code": 0,
                    "elapsed_s": 1.0,
                    "pids_before": pids_before if pids_before is not None else _empty_snapshot(),
                    "process_info": _process_info(),
                    "child_log_tail": ["fake memory failure child ran"],
                }

            summary = val.run_validation_parent(
                args,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=fake_memory_failure,
                memory_snapshot_fn=lambda: dict(mem_snap),
            )
            self.assertEqual(calls, ["400k_coarse"])
            self.assertEqual(summary["status"], "FAILED")
            self.assertFalse(summary["verified_live_benchmark"])
            self.assertEqual(
                [c["case_status"] for c in summary["cases"]],
                ["FAILED", "NOT_RUN", "NOT_RUN", "NOT_RUN"],
            )
            self.assertEqual(summary["campaign"]["executed_case_count"], 1)
            self.assertEqual(summary["campaign"]["failed_case_count"], 1)
            self.assertEqual(summary["campaign"]["not_run_count"], 3)
            self.assertEqual(summary["campaign"]["early_stop_case_id"], "400k_coarse")
            for case in summary["cases"][1:]:
                self.assertIn("stopped after explicit memory failure in 400k_coarse", case["skipped_reason"])
                self.assertIsNone(case["raw_cleanup"])
            c0 = summary["cases"][0]
            self.assertEqual(c0["memory_failure"]["tokens"], ["process '3dedy' terminated abnormally"])
            self.assertTrue(any("3dedy" in m for m in c0["solve"]["aedt_messages_tail"]))
            self.assertEqual(c0["harness"]["memory_before"]["available_physical_gb"], 4.0)
            self.assertEqual(c0["harness"]["memory_after"]["available_physical_gb"], 4.0)
            self.assertEqual(c0["harness"]["memory_before"]["source"], "test_fake")
            self.assertEqual(summary["memory"]["start"]["available_physical_gb"], 4.0)
            self.assertEqual(summary["memory"]["end"]["available_physical_gb"], 4.0)
            self.assertEqual(summary["memory"]["early_stop"]["case_id"], "400k_coarse")
            self.assertEqual(val.validate_summary_schema(summary), [])
            self.assertEqual(list(temp_root.iterdir()), [])
            on_disk = json.loads((outdir / val.SUMMARY_JSON_NAME).read_text(encoding="utf-8"))
            self.assertEqual(val.validate_summary_schema(on_disk), [])
            md = (outdir / val.SUMMARY_MD_NAME).read_text(encoding="utf-8")
            self.assertIn("V0.1.6", md)
            self.assertIn("内存失败早停", md)
            self.assertIn("3dedy", md)

    def test_memory_gate_allows_required_after_first_solve_but_skips_optional(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            temp_root = tmp / "temp_root"
            outdir = tmp / "artifacts"
            temp_root.mkdir()
            args = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "1200",
                    "--timebox-s",
                    "600",
                    "--cores",
                    "2",
                    "--memory-gate-gb",
                    "5.0",
                    "--stop-after-first-memory-failure",
                    "--campaign-label",
                    "V0.1.6",
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir),
                    "--run-id",
                    "offline_memory_gate_or",
                ]
            )
            calls = []
            r_map = {"400k_coarse": 2.80e-3, "100k_fine": 2.40e-3, "400k_fine": 2.78e-3}
            stats_map = {"400k_coarse": (181000, 31200), "100k_fine": (420000, 74000), "400k_fine": (425000, 74500)}
            mem_snap = {"available_physical_gb": 4.0, "total_physical_gb": 15.8, "source": "test_fake", "error": None}
            summary = val.run_validation_parent(
                args,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=_fake_success_child(r_map, stats_map, calls),
                memory_snapshot_fn=lambda: dict(mem_snap),
            )
            # 400k_coarse succeeded, so later required cases proceed even though free memory < 5 GB;
            # the optional reproduction still requires available memory >= gate and is NOT_RUN.
            self.assertEqual(calls, ["400k_coarse", "100k_fine", "400k_fine"])
            self.assertEqual(
                [c["case_status"] for c in summary["cases"]],
                ["SOLVED", "SOLVED", "SOLVED", "NOT_RUN"],
            )
            self.assertEqual(summary["status"], "VERIFIED_LIVE_BENCHMARK", summary["status_reason"])
            self.assertEqual(summary["campaign"]["executed_case_count"], 3)
            self.assertEqual(summary["campaign"]["solved_case_count"], 3)
            self.assertEqual(summary["campaign"]["not_run_count"], 1)
            opt = summary["cases"][3]
            self.assertIn("memory gate 5 GB not met", opt["skipped_reason"])
            self.assertIn("optional", opt["skipped_reason"])
            self.assertIsNone(opt["raw_cleanup"])
            self.assertFalse(summary["reproducibility"]["performed"])
            self.assertIn("memory gate", summary["reproducibility"]["skipped_reason"])
            self.assertEqual(len(summary["memory"]["gate_skips"]), 1)
            self.assertEqual(summary["memory"]["gate_skips"][0]["case_id"], "100k_coarse_repro")
            self.assertIsNone(summary["memory"]["early_stop"])
            self.assertEqual(val.validate_summary_schema(summary), [])
            self.assertEqual(list(temp_root.iterdir()), [])

    def test_memory_gate_blocks_later_required_when_first_fails_without_memory_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            temp_root = tmp / "temp_root"
            outdir = tmp / "artifacts"
            temp_root.mkdir()
            args = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "900",
                    "--timebox-s",
                    "600",
                    "--cores",
                    "2",
                    "--memory-gate-gb",
                    "5.0",
                    "--stop-after-first-memory-failure",
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir),
                    "--run-id",
                    "offline_memory_gate_block",
                ]
            )
            calls = []
            mem_snap = {"available_physical_gb": 4.0, "total_physical_gb": 15.8, "source": "test_fake", "error": None}

            def fake_nonmemory_failure(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
                workdir = Path(workdir)
                spec = json.loads((workdir / "case_spec.json").read_text(encoding="utf-8"))
                cid = spec["case_id"]
                calls.append(cid)
                rr = {
                    "status": "FAILED",
                    "analyze_called": True,
                    "analyze_returned": False,
                    "is_solved": None,
                    "solve_completed": False,
                    "error": "RuntimeError: dummy non-memory failure",
                    "error_stage": "analyze",
                    "aedt_messages": [
                        "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info] Verify conduction path: Conduction path validate success."
                    ],
                    "calls": [],
                }
                (workdir / RUNNER_RESULT_FILENAME).write_text(json.dumps(rr), encoding="utf-8")
                (workdir / "live_child_status.json").write_text(json.dumps({"ok": True, "case_id": cid}), encoding="utf-8")
                hist = _checkpoints(spec["frequency_hz"])
                (workdir / "checkpoint.json").write_text(json.dumps({"stage": hist[-1]["stage"], "history": hist}), encoding="utf-8")
                return {
                    "timed_out": False,
                    "child_exit_code": 0,
                    "elapsed_s": 1.0,
                    "pids_before": pids_before if pids_before is not None else _empty_snapshot(),
                    "process_info": _process_info(),
                    "child_log_tail": ["fake non-memory failure child ran"],
                }

            summary = val.run_validation_parent(
                args,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=fake_nonmemory_failure,
                memory_snapshot_fn=lambda: dict(mem_snap),
            )
            self.assertEqual(calls, ["400k_coarse"])
            self.assertEqual(summary["cases"][0]["case_status"], "FAILED")
            self.assertIsNone(summary["cases"][0]["memory_failure"])
            self.assertEqual(
                [c["case_status"] for c in summary["cases"][1:]],
                ["NOT_RUN", "NOT_RUN", "NOT_RUN"],
            )
            self.assertEqual(summary["status"], "FAILED")
            self.assertIsNone(summary["memory"]["early_stop"])
            self.assertEqual(
                [g["case_id"] for g in summary["memory"]["gate_skips"]],
                ["100k_fine", "400k_fine", "100k_coarse_repro"],
            )
            self.assertIn("required_after_first", summary["cases"][1]["skipped_reason"])
            self.assertIn("optional", summary["cases"][3]["skipped_reason"])
            self.assertEqual(val.validate_summary_schema(summary), [])
            self.assertEqual(list(temp_root.iterdir()), [])

    def test_memory_guard_flags_cli_validation_dry_run_and_detection(self):
        default_args = _args()
        self.assertEqual(default_args.memory_gate_gb, 0.0)
        self.assertFalse(default_args.stop_after_first_memory_failure)
        self.assertEqual(default_args.campaign_label, "V0.1.5")
        default_payload = val.build_dry_run_payload(default_args, "dry", val.build_case_specs(default_args), val.load_reference_v014())
        self.assertEqual(default_payload["memory_gate_gb"], 0.0)
        self.assertFalse(default_payload["stop_after_first_memory_failure"])
        self.assertEqual(default_payload["campaign_label"], "V0.1.5")
        self.assertEqual(len(default_payload["cases_planned"]), 4)

        guarded_args = _args(
            "--cores",
            "2",
            "--memory-gate-gb",
            "5.0",
            "--stop-after-first-memory-failure",
            "--campaign-label",
            "V0.1.6",
        )
        guarded_payload = val.build_dry_run_payload(guarded_args, "dry", val.build_case_specs(guarded_args), val.load_reference_v014())
        self.assertEqual(guarded_payload["cores"], 2)
        self.assertEqual(guarded_payload["memory_gate_gb"], 5.0)
        self.assertTrue(guarded_payload["stop_after_first_memory_failure"])
        self.assertEqual(guarded_payload["campaign_label"], "V0.1.6")
        json.dumps(guarded_payload, allow_nan=False)

        with mock.patch("sys.stderr"):
            for argv in (
                ["--memory-gate-gb", "-0.1"],
                ["--memory-gate-gb", "nan"],
                ["--campaign-label", ""],
                ["--campaign-label", "x" * 61],
            ):
                with self.subTest(argv=argv):
                    with self.assertRaises(SystemExit) as ctx:
                        val.main(argv)
                    self.assertEqual(ctx.exception.code, 2)

        self.assertIsNotNone(
            val.detect_memory_failure(
                {"failure_reason": None, "solve": {"aedt_messages_tail": ["[error] Memory allocation error."]}}
            )
        )
        self.assertIsNotNone(
            val.detect_memory_failure(
                {
                    "failure_reason": "Process '3dedy' terminated abnormally. It may have run out of memory",
                    "solve": {"aedt_messages_tail": []},
                }
            )
        )
        self.assertIsNone(
            val.detect_memory_failure(
                {"failure_reason": "timebox exceeded", "solve": {"aedt_messages_tail": ["[error] Engine Detected Error"]}}
            )
        )
        sanitized = val.sanitize_host_paths(
            'PyAEDT ERROR:   File "D:\\DevTools\\Python313\\Lib\\site-packages\\ansys\\aedt\\core\\desktop.py", line 2245'
        )
        self.assertNotIn("D:\\DevTools", sanitized)
        self.assertNotIn("C:\\Users", sanitized.replace("<HOST>", ""))
        self.assertIn("<HOST>", sanitized)
        self.assertIn("line 2245", sanitized)


    def test_resume_reuses_solved_cases_and_runs_only_missing_400k_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prior_dir = tmp / "prior"
            temp_root = tmp / "temp_root"
            outdir = tmp / "artifacts_resumed"
            temp_root.mkdir()
            prior_summary = _summary_for(_resume_prior_cases())
            self.assertEqual(prior_summary["status"], "UNVERIFIED_LIVE")
            self.assertEqual(val.validate_summary_schema(prior_summary), [])
            prior_json, prior_md = val.write_summary_artifacts(prior_summary, prior_dir)
            prior_json_hash = hashlib.sha256(prior_json.read_bytes()).hexdigest()
            prior_md_hash = hashlib.sha256(prior_md.read_bytes()).hexdigest()

            args = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "900",
                    "--timebox-s",
                    "600",
                    "--cores",
                    "2",
                    "--memory-gate-gb",
                    "5.0",
                    "--stop-after-first-memory-failure",
                    "--campaign-label",
                    "V0.1.6",
                    "--resume-from",
                    str(prior_json),
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir),
                    "--run-id",
                    "offline_resume_400kfine",
                ]
            )
            calls = []
            mem_snap = {"available_physical_gb": 4.0, "total_physical_gb": 15.8, "source": "test_fake", "error": None}
            summary = val.run_validation_parent(
                args,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=_fake_success_child(
                    {"400k_fine": 2.78e-3}, {"400k_fine": (425000, 74500)}, calls
                ),
                memory_snapshot_fn=lambda: dict(mem_snap),
            )
            self.assertEqual(calls, ["400k_fine"])
            self.assertEqual(
                [c["case_status"] for c in summary["cases"]],
                ["SOLVED", "SOLVED", "SOLVED", "NOT_RUN"],
            )
            self.assertEqual(summary["status"], "VERIFIED_LIVE_BENCHMARK", summary["status_reason"])
            self.assertTrue(summary["verified_live_benchmark"])
            self.assertEqual(summary["criteria"]["failed_criteria"], [])
            self.assertTrue(summary["mesh_convergence"]["all_passed"])
            self.assertTrue(summary["frequency_trend"]["passed"])
            self.assertEqual(val.validate_summary_schema(summary), [])

            by_id_new = {c["case_id"]: c for c in summary["cases"]}
            by_id_old = {c["case_id"]: c for c in prior_summary["cases"]}
            # reused SOLVED evidence and cleanup manifests stay byte-for-byte equivalent
            for cid in ("400k_coarse", "100k_fine"):
                self.assertEqual(by_id_new[cid], by_id_old[cid])
                self.assertTrue(by_id_new[cid]["raw_cleanup"]["removed"])
            self.assertAlmostEqual(by_id_new["400k_fine"]["results"][0]["r_ac_mohm"], 2.78, places=12)
            self.assertEqual(by_id_new["400k_fine"]["raw_cleanup"]["deleted_file_count"], 7)
            self.assertGreater(by_id_new["400k_fine"]["raw_cleanup"]["total_bytes_deleted"], 0)
            self.assertIn(
                "pmdos_via3d_coupon.aedt",
                {f["relative_path"] for f in by_id_new["400k_fine"]["raw_cleanup"]["deleted_files"]},
            )
            opt = by_id_new["100k_coarse_repro"]
            self.assertEqual(opt["case_status"], "NOT_RUN")
            self.assertIn("memory gate 5 GB not met", opt["skipped_reason"])
            self.assertIsNone(opt["raw_cleanup"])
            self.assertFalse(summary["reproducibility"]["performed"])
            self.assertIn("memory gate", summary["reproducibility"]["skipped_reason"])

            resume_meta = summary["campaign"]["resume"]
            self.assertEqual(resume_meta["resume_from"], val.SUMMARY_JSON_NAME)
            self.assertEqual(resume_meta["resume_source_sha256"], prior_json_hash)
            self.assertEqual(resume_meta["prior_run_id"], "test_run")
            self.assertEqual(resume_meta["reused_case_ids"], ["400k_coarse", "100k_fine"])
            self.assertEqual(resume_meta["pending_case_ids"], ["400k_fine", "100k_coarse_repro"])
            self.assertEqual(
                resume_meta["prior_raw_cleanup_total"]["total_bytes_deleted"],
                prior_summary["raw_cleanup_total"]["total_bytes_deleted"],
            )
            self.assertGreaterEqual(resume_meta["cumulative_elapsed_s"], resume_meta["prior_elapsed_s"])
            self.assertEqual(summary["checkpoint_meta"]["reused_case_ids"], ["100k_fine", "400k_coarse"])
            self.assertEqual(summary["checkpoint_meta"]["new_case_ids"], ["400k_fine"])
            self.assertTrue(summary["memory"]["gate_enabled"])

            self.assertEqual(hashlib.sha256(prior_json.read_bytes()).hexdigest(), prior_json_hash)
            self.assertEqual(hashlib.sha256(prior_md.read_bytes()).hexdigest(), prior_md_hash)
            self.assertTrue((outdir / val.SUMMARY_JSON_NAME).is_file())
            self.assertTrue((outdir / val.SUMMARY_MD_NAME).is_file())
            md = (outdir / val.SUMMARY_MD_NAME).read_text(encoding="utf-8")
            self.assertIn("续跑/合并（resume）", md)
            self.assertIn("V0.1.6", md)
            self.assertEqual(list(temp_root.iterdir()), [])

    def test_resume_runs_optional_repro_when_budget_and_memory_allow(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prior_dir = tmp / "prior"
            temp_root = tmp / "temp_root"
            outdir = tmp / "artifacts_resumed_optional"
            temp_root.mkdir()
            prior_json, _ = val.write_summary_artifacts(_summary_for(_resume_prior_cases()), prior_dir)
            args = val.build_parser().parse_args(
                [
                    "--execute",
                    "--total-budget-s",
                    "1200",
                    "--timebox-s",
                    "600",
                    "--cores",
                    "2",
                    "--memory-gate-gb",
                    "5.0",
                    "--stop-after-first-memory-failure",
                    "--campaign-label",
                    "V0.1.6",
                    "--resume-from",
                    str(prior_json),
                    "--temp-root",
                    str(temp_root),
                    "--outdir",
                    str(outdir),
                    "--run-id",
                    "offline_resume_optional",
                ]
            )
            calls = []
            mem_snap = {"available_physical_gb": 6.0, "total_physical_gb": 15.8, "source": "test_fake", "error": None}
            summary = val.run_validation_parent(
                args,
                allowed_root=temp_root,
                snapshot_fn=_empty_snapshot,
                run_managed_child_fn=_fake_success_child(
                    {"400k_fine": 2.78e-3, "100k_coarse_repro": 2.4160e-3},
                    {"400k_fine": (425000, 74500), "100k_coarse_repro": (179101, 31085)},
                    calls,
                ),
                memory_snapshot_fn=lambda: dict(mem_snap),
            )
            self.assertEqual(calls, ["400k_fine", "100k_coarse_repro"])
            self.assertEqual([c["case_status"] for c in summary["cases"]], ["SOLVED"] * 4)
            self.assertEqual(summary["status"], "VERIFIED_LIVE_BENCHMARK", summary["status_reason"])
            self.assertTrue(summary["reproducibility"]["performed"])
            self.assertTrue(summary["reproducibility"]["passed"])
            self.assertEqual(val.validate_summary_schema(summary), [])
            self.assertEqual(list(temp_root.iterdir()), [])

    def test_resume_cli_and_spec_safety_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prior_dir = tmp / "prior"
            prior_json, _ = val.write_summary_artifacts(_summary_for(_resume_prior_cases()), prior_dir)
            prior_hash = hashlib.sha256(prior_json.read_bytes()).hexdigest()
            outdir = tmp / "resumed_out"
            with mock.patch("sys.stderr"):
                for argv in (
                    ["--resume-from", str(tmp / "missing.json"), "--outdir", str(outdir)],
                    ["--resume-from", str(prior_json), "--outdir", str(prior_dir)],
                ):
                    with self.subTest(argv=argv):
                        with self.assertRaises(SystemExit) as ctx:
                            val.main(argv)
                        self.assertEqual(ctx.exception.code, 2)
            self.assertEqual(hashlib.sha256(prior_json.read_bytes()).hexdigest(), prior_hash)

            mismatched_args = val.build_parser().parse_args(
                ["--fine-mesh-mm", "0.14", "--resume-from", str(prior_json), "--outdir", str(outdir)]
            )
            mismatched_specs = val.build_case_specs(mismatched_args)
            with self.assertRaises(ValueError) as ctx:
                val.prepare_resume_records(prior_json, mismatched_specs, val.load_reference_v014())
            self.assertIn("cannot reuse resume case", str(ctx.exception))
            self.assertIn("mesh_max_length_mm mismatch", str(ctx.exception))

            dry_args = val.build_parser().parse_args(
                ["--resume-from", str(prior_json), "--outdir", str(outdir)]
            )
            dry_payload = val.build_dry_run_payload(
                dry_args, "dry_resume", val.build_case_specs(dry_args), val.load_reference_v014()
            )
            self.assertEqual(dry_payload["resume_from"], val.SUMMARY_JSON_NAME)
            self.assertFalse(outdir.exists())


class TestCommittedValidationSummaryReadOnly(unittest.TestCase):
    """If the real validation campaign summary exists, verify it read-only."""

    def test_committed_summary_schema_trends_and_cleanup(self):
        if not SUMMARY_PATH.is_file():
            self.skipTest("artifacts/maxwell_via3d_validation/via3d_validation_summary.json not present yet")
        size = SUMMARY_PATH.stat().st_size
        self.assertLess(size, val.MAX_SUMMARY_BYTES)
        summary_text = SUMMARY_PATH.read_text(encoding="utf-8")
        self.assertNotIn("D:\\\\Temp", summary_text)
        self.assertNotIn("D:\\\\DevTools", summary_text)
        self.assertNotIn("C:\\\\Users", summary_text)
        summary = json.loads(summary_text)
        self.assertEqual(val.validate_summary_schema(summary), [])
        self.assertTrue(SUMMARY_MD_PATH.is_file())
        self.assertLess(SUMMARY_MD_PATH.stat().st_size, val.MAX_SUMMARY_BYTES)
        art_dir = SUMMARY_PATH.parent
        self.assertEqual(list(art_dir.rglob("*.aedt")), [])
        self.assertEqual(list(art_dir.rglob("*.aedtresults")), [])
        self.assertFalse(any(p.is_dir() and p.name.endswith(".aedtresults") for p in art_dir.iterdir()))

        # old V0.1.4 reference is read-only and hash matches
        ref = summary["reference_v014"]
        self.assertEqual(ref["source_path"], val.REFERENCE_SUMMARY_REL)
        if val.REFERENCE_SUMMARY_PATH.is_file():
            # Reference hash was recorded on Windows (CRLF checkout); GitHub Linux
            # checkout is LF. Accept raw or equivalent LF/CRLF forms of the JSON file.
            raw_ref = val.REFERENCE_SUMMARY_PATH.read_bytes()
            lf_ref = raw_ref.replace(b"\r\n", b"\n")
            crlf_ref = lf_ref.replace(b"\n", b"\r\n")
            ref_variants = {hashlib.sha256(b).hexdigest() for b in (raw_ref, lf_ref, crlf_ref)}
            self.assertIn(ref["source_sha256"], ref_variants)
            self.assertTrue(ref["valid"])
            self.assertAlmostEqual(ref["r_ac_mohm"], 2.416328138, places=6)
        self.assertTrue(summary["geometry"]["matches_reference_v014"] in (True, None))

        # cleanup manifests are complete and removed
        cleanup = summary["raw_cleanup_total"]
        self.assertTrue(cleanup["all_removed"])
        self.assertTrue(summary["process_cleanup"]["temp_cleanup_ok"])
        self.assertEqual(summary["process_cleanup"]["new_temp_dirs_remaining"], [])
        for case in summary["cases"]:
            if case["case_status"] in ("SKIPPED_BUDGET", "NOT_RUN"):
                continue
            rc = case["raw_cleanup"]
            self.assertTrue(rc["removed"])
            self.assertEqual(rc["status"], "deleted_after_hash_manifest")
            self.assertEqual(rc["deleted_file_count"], len(rc["deleted_files"]))
            self.assertEqual(rc["total_bytes_deleted"], sum(int(f["size_bytes"]) for f in rc["deleted_files"]))
            self.assertTrue(rc["workdir"].startswith("<TEMP>/"))

        # recompute trend / convergence consistency from case rows
        by_id = {c["case_id"]: c for c in summary["cases"]}
        mc = summary["mesh_convergence"]
        p100 = mc["per_frequency"]["100k"]
        if by_id.get("100k_fine", {}).get("solved") and ref.get("valid"):
            expected = abs(by_id["100k_fine"]["results"][0]["r_ac_equivalent_ohm"] - ref["r_ac_equivalent_ohm"]) / ref["r_ac_equivalent_ohm"]
            self.assertAlmostEqual(p100["abs_relative_change"], expected, places=12)
        p400 = mc["per_frequency"]["400k"]
        if by_id.get("400k_coarse", {}).get("solved") and by_id.get("400k_fine", {}).get("solved"):
            r_c = by_id["400k_coarse"]["results"][0]["r_ac_equivalent_ohm"]
            r_f = by_id["400k_fine"]["results"][0]["r_ac_equivalent_ohm"]
            self.assertAlmostEqual(p400["abs_relative_change"], abs(r_f - r_c) / r_c, places=12)
            self.assertAlmostEqual(summary["frequency_trend"]["fine"]["ratio_400k_over_100k"], r_f / by_id["100k_fine"]["results"][0]["r_ac_equivalent_ohm"], places=9)
        if by_id.get("100k_fine", {}).get("solved") and by_id.get("400k_fine", {}).get("solved") and by_id.get("400k_coarse", {}).get("solved"):
            self.assertAlmostEqual(
                summary["frequency_trend"]["coarse"]["ratio_400k_over_100k"],
                by_id["400k_coarse"]["results"][0]["r_ac_equivalent_ohm"] / ref["r_ac_equivalent_ohm"],
                places=9,
            )
        for case in summary["cases"]:
            if case.get("solved"):
                row = case["results"][0]
                self.assertAlmostEqual(row["r_ac_equivalent_ohm"], 2.0 * row["raw_solid_loss_w"] / (row["amplitude_a"] ** 2), places=12)
                self.assertAlmostEqual(row["r_ac_mohm"], 1000.0 * row["r_ac_equivalent_ohm"], places=9)
                self.assertTrue(case["postchecks"]["energy_posterior"]["passed"])
                self.assertTrue(case["harness"]["process_cleanup_ok"])
        if summary["status"] == "VERIFIED_LIVE_BENCHMARK":
            self.assertTrue(summary["verified_live_benchmark"])
            self.assertTrue(summary["criteria"]["all_passed"])
            self.assertTrue(mc["all_passed"])
            self.assertTrue(summary["frequency_trend"]["passed"])
        else:
            self.assertFalse(summary["verified_live_benchmark"])


if __name__ == "__main__":
    unittest.main()
