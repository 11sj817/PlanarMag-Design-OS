"""Offline tests for scripts/run_maxwell_via_dc_v018.py (NO AEDT launched).

Coverage:
* default dry-run config (DC Conduction, 1 A, coupon geometry/mesh, cores=2),
  strict <= 700 s budget cap, >= 5 GB memory gate default, no ansys import / no writes;
* API baseline fields recorded (DC Conduction construction/setup/excitation/postprocess);
* process snapshot / hash-manifest temp-dir cleanup / path safety / protected old dirs;
* end-to-end parent orchestration with a fake non-AEDT child:
  - success (VERIFIED_LIVE_DC) artifact, >= 96 independent validator checks,
  - failed post-check keeps UNVERIFIED_LIVE with honest reason,
  - analyze failure -> FAILED, timeout -> FAILED with cleanup, runtime not DC -> FAILED,
  - memory below 5 GB -> BLOCKED without spawning, residual AEDT PID -> BLOCKED,
  - main() exit codes;
* independent read-only validator: consistency and tamper detection;
* read-only check of the real committed V0.1.8 artifact if present, old summary hashes.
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
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_maxwell_via_dc_v018.py"
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
_spec = importlib.util.spec_from_file_location("run_maxwell_via_dc_v018_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
dc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = dc
_spec.loader.exec_module(dc)

ARTIFACT_DIR = ROOT / "artifacts" / "maxwell_via3d_dc_v018"
SUMMARY_PATH = ARTIFACT_DIR / dc.SUMMARY_JSON_NAME
SUMMARY_MD_PATH = ARTIFACT_DIR / dc.SUMMARY_MD_NAME

# SHA-256 of the read-only historical summaries before any V0.1.8 run (must never change).
EXPECTED_READONLY_SHA256 = {
    "artifacts/maxwell_via3d/via3d_live_summary.json": "b10695c68e8b38a85c2ecf093f69d45db03688fe61a7e660ac3ab16db0d155b0",
    "artifacts/maxwell_via3d_validation/via3d_validation_summary.json": "e5c343dcf01f597d438552ea7f6b4ea199dce4b7d9f9171a693c727acab0a75f",
    "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json": "45944431820d74f99cda8315db2eceb8fd5597762dd55c7b4206f99f6b83f18a",
    "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json": "47c023e6beee02a0c73149e57fa05d6f4477ce953162576f5b6045771cbef99e",
    "artifacts/maxwell_via_anchor_plan_v016.json": "425297ef5930d4c9d48b2784de4c2a62adc2b2be5b093e559bde1af2b28529e4",
    "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json": "78b4ffbeb3288278df7d22afbe19f07b6f13c203e49ef47929a0f2abf60a3f71",
    "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.md": "2921536ac1118165f0571a4ca107d896a9d997144752417cf3a87407e467d04b",
    "artifacts/validation/maxwell_via_validation_v016_summary.json": "d276001b6df03cf923aed53e365b71226ae500ff4573f0556ca54ddb081c9ab8",
}

LOSS_W = 0.002386  # P_ohmic = I^2 * R => R = 2.386 mOhm (within plausibility bands)
VOLTAGE_V = 0.002386


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hash_candidates(path: Path) -> set[str]:
    raw = path.read_bytes()
    lf = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return {
        hashlib.sha256(raw).hexdigest(),
        hashlib.sha256(lf).hexdigest(),
        hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest(),
    }


def _empty_snapshot() -> dict[str, list[int]]:
    return {name: [] for name in dc.PROCESS_NAMES}


def _mem(avail: float = 5.6) -> dict:
    return {"available_physical_gb": avail, "total_physical_gb": 15.8, "source": "test-fake", "error": None}


def _fake_env(ok: bool = True) -> dict:
    return {
        "checked_at_utc": "2026-12-29T00:00:00+00:00",
        "pyaedt_distribution_version": "1.9.0" if ok else "1.8.0",
        "ansys_aedt_core_distribution_version": None,
        "pyaedt_1_9_available": ok,
        "aedt_version_requested": "2026.1",
        "ansysedt_found_count": 1 if ok else 0,
        "ansysedt_paths": ["<HOST>/ansysedt.exe"] if ok else [],
        "ansysedt_version_infos": [
            {"path": "<HOST>/ansysedt.exe", "file_version": "2026.1.0.1", "product_version": "2026.1.0.0", "is_requested_version": True}
        ]
        if ok
        else [],
        "aedt_2026_1_available": ok,
        "checks_ok": ok,
    }


def _args(*extra: str):
    return dc.build_parser().parse_args([str(x) for x in extra])


def _mesh_stats_text(total: int = 42000, tets: int = 42000) -> str:
    return (
        "Maxwell 3D Mesh Statistics\n"
        "  Project:           pmdos_via_dc_v018\n"
        "  Design:            via3d_coupon_DC\n"
        "  Solution setup:    Setup_DC_via3d\n\n"
        f"Total number of mesh elements: {total}\n"
        "           |     Num Tets  | Min edge length  | Max edge length  | RMS edge length  |     Min tet vol  |     Max tet vol  |    Mean tet vol  |  Std Devn (vol)  |\n"
        f"top_copper | {tets:>11}  |       0.0430116  |        0.253156  |         0.15849  |     8.05054e-07  |     0.000245914  |     8.32374e-05  |     3.95581e-05  |\n\n |\n"
    )


def _profile_text(passes: int = 2, converged: bool = True) -> str:
    lines = ["Maxwell 3D Solver Profile"]
    for idx in range(1, passes + 1):
        lines.append(f"Name='Pass {idx}'")
        lines.append(f"  I(1, 2, 'Tetrahedra', {21000 + idx * 21000}, false)")
    lines.append("Adaptive Passes converged" if converged else "Adaptive Passes did not converge")
    return "\n".join(lines) + "\n"


def _convergence_text(tets: int = 42000, energy_err: float = 0.04, delta_err: float = 0.12, completed: int = 2, maximum: int = 12, target: float = 1.0) -> str:
    delta_txt = "N/A" if delta_err is None else f"{delta_err}"
    return (
        "Setup : Setup_DC_via3d\n\n"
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
        f"   1|      {tets - 21000}|      2.3000e-06|         0.18000|             N/A|\n"
        f"   2|      {tets}|      2.2900e-06|        {energy_err}|          {delta_txt}|\n\n"
    )


def _fld_texts(loss_w: float, voltage_v: float) -> tuple[str, str]:
    ohmic = "Ansys Electronics Desktop Fields Calculator export\n$begin 'Named_Expression'\nName('pmdos_dc_ohmic_0')\n$end 'Named_Expression'\n" + f"{loss_w:.12g}\n"
    voltage = "Ansys Electronics Desktop Fields Calculator export\n$begin 'Named_Expression'\nName('pmdos_dc_vmax_0')\n$end 'Named_Expression'\n" + f"{voltage_v:.12g}\n"
    return ohmic, voltage


def _write_case_files(workdir: Path, loss_w: float = LOSS_W, voltage_v: float = VOLTAGE_V, *, converged: bool = True, with_fld: bool = True) -> dict:
    results = workdir / "pmdos_via_dc_v018.aedtresults" / "via3d_coupon_DC.results"
    results.mkdir(parents=True, exist_ok=True)
    (results / "DV57_S18_V0.profile").write_text(_profile_text(converged=converged), encoding="utf-8")
    (results / "DV57_SOL20_PD0_V0.sd").write_text(f"1 Ohmic_Loss({loss_w:.12g})\n", encoding="utf-8")
    out = {"ohmic_sha": None, "voltage_sha": None, "ohmic_size": 0, "voltage_size": 0}
    if with_fld:
        ohmic_text, voltage_text = _fld_texts(loss_w, voltage_v)
        ohmic_bytes = ohmic_text.encode("utf-8")
        voltage_bytes = voltage_text.encode("utf-8")
        (workdir / "pmdos_dc_ohmic_0.fld").write_bytes(ohmic_bytes)
        (workdir / "pmdos_dc_vmax_0.fld").write_bytes(voltage_bytes)
        out.update(
            {
                "ohmic_sha": hashlib.sha256(ohmic_bytes).hexdigest(),
                "voltage_sha": hashlib.sha256(voltage_bytes).hexdigest(),
                "ohmic_size": len(ohmic_bytes),
                "voltage_size": len(voltage_bytes),
            }
        )
    return out


def _runner_result(
    loss_w: float | None = LOSS_W,
    voltage_v: float | None = VOLTAGE_V,
    *,
    files: dict | None = None,
    status: str = dc.RUNNER_STATUS_SOLVED,
    runtime_solution_type: str = "DC Conduction",
    analyze_returned: bool = True,
    is_solved: bool = True,
    analyze_called: bool = True,
    analyze_calls: int = 1,
    error: str | None = None,
    error_stage: str | None = None,
    messages=None,
    max_passes: int = 12,
    percent_error: float = 1.0,
    percent_refinement: float = 30.0,
    include_postprocess: bool = True,
) -> dict:
    files = files or {}
    readback = {
        "MaximumPasses": max_passes,
        "MinimumPasses": 1,
        "MinimumConvergedPasses": 1,
        "PercentError": percent_error,
        "PercentRefinement": percent_refinement,
        "SolveMatrixAtLast": True,
    }
    post = None
    if include_postprocess:
        post = {
            "attempted": True,
            "setup_sweep_name": "Setup_DC_via3d : LastAdaptive",
            "report_types": ["DC Conduction", "Fields"],
            "report_enumeration": {
                "DC Conduction": {
                    "display_types": ["Data Table", "Rectangular Plot"],
                    "chosen_display_type": "Data Table",
                    "categories": {},
                    "quantities": ["Ohmic_Loss", "Voltage"],
                }
            },
            "report_extractions": {
                "DC Conduction::Ohmic_Loss": {
                    "report_category": "DC Conduction",
                    "expression": "Ohmic_Loss",
                    "context": None,
                    "setup_sweep_name": "Setup_DC_via3d : LastAdaptive",
                    "ok": loss_w is not None,
                    "si_convert": True,
                    "x_as_returned": [1.0],
                    "si_values": [loss_w] if loss_w is not None else [],
                    "value_si": loss_w,
                    "display_values": [loss_w] if loss_w is not None else [],
                },
                "DC Conduction::Voltage": {
                    "report_category": "DC Conduction",
                    "expression": "Voltage",
                    "context": None,
                    "setup_sweep_name": "Setup_DC_via3d : LastAdaptive",
                    "ok": voltage_v is not None,
                    "si_convert": True,
                    "x_as_returned": [1.0],
                    "si_values": [voltage_v] if voltage_v is not None else [],
                    "value_si": voltage_v,
                },
            },
            "fields_calculator": {
                "attempted": True,
                "get_expressions_ok": True,
                "fields_type_used": "Fields",
                "expression_count": 4,
                "expression_names_sample": ["Ohmic_Loss", "Voltage", "Mag_E", "Mag_J"],
                "ohmic_expression_names": ["Ohmic_Loss"],
                "voltage_expression_names": ["Voltage"],
                "definitions": {"Ohmic_Loss": "Smooth(<Ohmic-Loss>)", "Voltage": "Voltage"},
                "ohmic_attempts": [
                    {
                        "source_expression": "Ohmic_Loss",
                        "registered_name": "pmdos_dc_ohmic_0",
                        "operation": "Integrate",
                        "operations": ["NameOfExpression('Ohmic_Loss')", "EnterVolume('top_copper')", "Operation('VolumeValue')", "Operation('Integrate')"],
                        "ok": loss_w is not None,
                        "add_expression_returned": "pmdos_dc_ohmic_0",
                        "write_returned": True,
                        "fld_file": "pmdos_dc_ohmic_0.fld",
                        "fld_size_bytes": files.get("ohmic_size", 0),
                        "fld_sha256": files.get("ohmic_sha"),
                        "text_tail": "<fld>",
                        "parsed_value": loss_w,
                    }
                ],
                "voltage_attempts": [
                    {
                        "source_expression": "Voltage",
                        "registered_name": "pmdos_dc_vmax_0",
                        "operation": "Maximum",
                        "operations": ["NameOfExpression('Voltage')", "EnterVolume('top_copper')", "Operation('VolumeValue')", "Operation('Maximum')"],
                        "ok": voltage_v is not None,
                        "add_expression_returned": "pmdos_dc_vmax_0",
                        "write_returned": True,
                        "fld_file": "pmdos_dc_vmax_0.fld",
                        "fld_size_bytes": files.get("voltage_size", 0),
                        "fld_sha256": files.get("voltage_sha"),
                        "text_tail": "<fld>",
                        "parsed_value": voltage_v,
                    }
                ],
                "errors": [],
            },
            "sd_ohmic_candidates": [],
            "errors": [],
            "notes": [],
        }
    return {
        "status": status,
        "execute_requested": True,
        "executed": True,
        "session_opened": True,
        "model_built": True,
        "project_saved": True,
        "project_saved_after_solve": True,
        "solve_executed": True,
        "solve_completed": bool(is_solved and analyze_returned and status == dc.RUNNER_STATUS_SOLVED),
        "analyze_called": analyze_called,
        "analyze_calls": analyze_calls,
        "analyze_returned": analyze_returned,
        "is_solved": is_solved,
        "desktop_released": True,
        "verified_live": False,
        "is_solver_result": False,
        "runtime_solution_type": runtime_solution_type,
        "runtime_design_type": "Maxwell 3D",
        "pyaedt_version": "1.9.0",
        "aedt_version_requested": "2026.1",
        "aedt_version_id_runtime": "2026.1",
        "aedt_process_id": 12345,
        "dc_api_check": {
            "ok": True,
            "missing": [],
            "details": {"setup_template_keys": ["Enabled", "MeshLink", "MaximumPasses", "MinimumPasses", "MinimumConvergedPasses", "PercentRefinement", "SolveFieldOnly", "PercentError"]},
        },
        "model_units_readback": "mm",
        "material_conductivity_readback_s_per_m": 58.0e6,
        "united_copper_object": "top_copper",
        "object_names_after_unite": ["top_copper"],
        "object_names_after_region": ["top_copper"],
        "region": {"created": False, "reason": "DC Conduction needs no Region"},
        "eddy_effects": {"called": False, "reason": "not applicable"},
        "terminal_face_ids": {"top_in": 10, "bottom_out": 38},
        "terminal_props": {
            "I_in": {"Faces": [10], "Current": "1A", "Point out of terminal": False},
            "Sink_out": {"Faces": [38]},
        },
        "boundary_names": ["I_in", "Sink_out"],
        "mesh_op_name": "Length_Copper",
        "setup_props_before": {},
        "setup_props_requested": {
            "MaximumPasses": max_passes,
            "MinimumPasses": 1,
            "MinimumConvergedPasses": 1,
            "PercentError": percent_error,
            "PercentRefinement": percent_refinement,
        },
        "setup_props_readback": readback,
        "setup_props_after": readback,
        "aedt_messages": messages
        if messages is not None
        else [
            "Project: pmdos_via_dc_v018, Design: via3d_coupon_DC (DC Conduction), [info] Normal completion of simulation on server: Local Machine."
        ],
        "messages_error": None,
        "profile_entries": [{"key": "Setup_DC_via3d", "status": "Normal Completion"}],
        "mesh_stats_text": _mesh_stats_text(),
        "convergence_text": _convergence_text(),
        "postprocess": post,
        "calls": [
            {"target": "ansys.aedt.core.Maxwell3d", "kwargs": {}},
            {"target": "m3d.modeler.create_box", "kwargs": {}},
            {"target": "m3d.modeler.unite", "kwargs": {}},
            {"target": "m3d.assign_current", "kwargs": {}},
            {"target": "m3d.assign_sink", "kwargs": {}},
            {"target": "m3d.mesh.assign_length_mesh", "kwargs": {}},
            {"target": "m3d.create_setup", "kwargs": {}},
            {"target": "m3d.analyze", "kwargs": {}},
            {"target": "m3d.release_desktop", "kwargs": {}},
        ],
        "warnings": [],
        "error": error,
        "error_stage": error_stage,
        "release_error": None,
    }


def _fake_success_child(loss_w: float = LOSS_W, voltage_v: float = VOLTAGE_V, *, runtime_solution_type: str = "DC Conduction", converged: bool = True, calls: list | None = None):
    def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
        if calls is not None:
            calls.append({"cmd": list(cmd), "workdir": str(workdir), "timebox_s": float(timebox_s)})
        workdir = Path(workdir)
        files = _write_case_files(workdir, loss_w, voltage_v, converged=converged)
        rr = _runner_result(loss_w, voltage_v, files=files, runtime_solution_type=runtime_solution_type)
        (workdir / "dc_runner_result.json").write_text(json.dumps(rr, indent=2), encoding="utf-8")
        (workdir / "live_child_status.json").write_text(
            json.dumps({"ok": True, "case_id": dc.CASE_ID, "runner_status": rr["status"], "error": None, "error_stage": None}),
            encoding="utf-8",
        )
        (workdir / "live_child.log").write_text("fake DC child ok\n", encoding="utf-8")
        return {
            "timed_out": False,
            "child_exit_code": 0,
            "elapsed_s": 42.0,
            "pids_before": pids_before,
            "process_info": {"pids_before": pids_before, "pids_after": pids_before, "killed_pids": [], "leftover_pids": {}, "cleanup_ok": True},
            "child_log_tail": ["fake DC child ok"],
        }

    return fake_managed


def _fake_failed_child(error: str = "RuntimeError: m3d.analyze returned falsy (False)", *, memory_message: bool = False, runtime_solution_type: str = "DC Conduction"):
    def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
        workdir = Path(workdir)
        messages = ["Project: pmdos_via_dc_v018, Design: via3d_coupon_DC (DC Conduction), [info] Verify conduction path: Conduction path validate success."]
        if memory_message:
            messages.append("Process '3dedy' terminated abnormally. Memory allocation error")
        rr = _runner_result(
            None,
            None,
            files={},
            status=dc.RUNNER_STATUS_FAILED,
            runtime_solution_type=runtime_solution_type,
            analyze_returned=False,
            is_solved=False,
            error=error,
            error_stage="analyze",
            messages=messages,
            include_postprocess=False,
        )
        (workdir / "dc_runner_result.json").write_text(json.dumps(rr, indent=2), encoding="utf-8")
        (workdir / "live_child_status.json").write_text(
            json.dumps({"ok": True, "case_id": dc.CASE_ID, "runner_status": "FAILED", "error": error, "error_stage": "analyze"}),
            encoding="utf-8",
        )
        (workdir / "live_child.log").write_text("fake failing DC child\n", encoding="utf-8")
        return {
            "timed_out": False,
            "child_exit_code": 0,
            "elapsed_s": 4.0,
            "pids_before": pids_before,
            "process_info": {"pids_before": pids_before, "pids_after": pids_before, "killed_pids": [], "leftover_pids": {}, "cleanup_ok": True},
            "child_log_tail": ["fake failing DC child"],
        }

    return fake_managed


def _fake_timeout_child():
    def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
        (Path(workdir) / "live_child.log").write_text("fake timeout\n", encoding="utf-8")
        return {
            "timed_out": True,
            "child_exit_code": None,
            "elapsed_s": float(timebox_s),
            "pids_before": pids_before,
            "process_info": {"pids_before": pids_before, "pids_after": pids_before, "killed_pids": [], "leftover_pids": {}, "cleanup_ok": True},
            "child_log_tail": ["fake timeout"],
        }

    return fake_managed


class TestDryRunAndConfig(unittest.TestCase):
    def test_default_config_is_dc_conduction_coupon_coarse(self):
        args = _args()
        self.assertEqual(args.total_budget_s, 700.0)
        self.assertEqual(args.case_timebox_s, 600.0)
        self.assertEqual(args.memory_gate_gb, 5.0)
        self.assertEqual(args.cores, 2)
        self.assertEqual(args.current_a, 1.0)
        self.assertEqual(args.mesh_max_length_mm, 0.2)
        self.assertEqual(args.mesh_max_elements, 150000)
        self.assertEqual(args.max_passes, 12)
        self.assertEqual(args.min_passes, 1)
        self.assertEqual(args.min_converged_passes, 1)
        self.assertEqual(args.percent_error, 1.0)
        self.assertEqual(args.percent_refinement, 30.0)
        cfg = dc.build_case_config(args)
        self.assertIsInstance(cfg, dc.ViaDCConfig)
        self.assertEqual(cfg.current_a, 1.0)
        self.assertEqual(cfg.top_copper_length_m, 12e-3)
        self.assertEqual(cfg.top_copper_width_m, 3e-3)
        self.assertEqual(cfg.top_copper_thickness_m, 35e-6)
        self.assertEqual(cfg.via_finished_diameter_m, 0.3e-3)
        self.assertEqual(cfg.via_plating_thickness_m, 25e-6)
        self.assertEqual(cfg.via_barrel_length_m, 1.6e-3)
        self.assertEqual(cfg.copper_conductivity_s_per_m, 58e6)
        self.assertEqual(cfg.mesh_max_length_m, 0.2e-3)
        self.assertEqual(cfg.mesh_max_elements, 150000)
        self.assertEqual(cfg.cores, 2)
        plan = cfg.to_dc_plan()
        self.assertEqual(plan["solution_type"], "DC Conduction")
        self.assertEqual(plan["mesh_and_setup_plan"]["setup"]["kwargs"]["setup_type"], "DC Conduction")
        self.assertEqual(plan["mesh_and_setup_plan"]["setup"]["props_after_create"]["MaximumPasses"], 12)
        self.assertNotIn("Frequency", plan["mesh_and_setup_plan"]["setup"]["props_after_create"])
        self.assertFalse(plan["boundary_policy"]["region_created"])
        self.assertEqual([t["boundary"] for t in plan["excitation_plan"]["terminals"]], ["Current", "Sink"])
        self.assertTrue(any(o.get("op") == "unite" for o in plan["geometry_objects"]))
        self.assertFalse(any(o.get("op") == "region" for o in plan["geometry_objects"]))
        # canonical geometry signature matches V0.1.4 2via coupon
        self.assertEqual(cfg.canonical_geometry_signature(), dc._V014_CANONICAL_SIGNATURE)
        self.assertNotEqual(cfg.geometry_signature(), cfg.canonical_geometry_signature())

    def test_config_validation_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(current_a=0.0)
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(via_layout="3x3")
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(non_graphical=False)
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(minimum_passes=13, maximum_passes=12)
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(minimum_converged_passes=13, maximum_passes=12)
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(percent_error=0.0)
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(percent_refinement=0.0)
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(cores=0)
        with self.assertRaises(ValueError):
            dc.ViaDCConfig(copper_material_name="copper")

    def test_budget_cap_and_argument_validation(self):
        parser = dc.build_parser()
        with mock.patch("sys.stderr"):
            for bad in (
                ["--total-budget-s", "700.5"],
                ["--total-budget-s", "0"],
                ["--total-budget-s", "700", "--case-timebox-s", "701"],
                ["--memory-gate-gb", "-1"],
                ["--cores", "0"],
                ["--min-passes", "13", "--max-passes", "12"],
                ["--min-converged-passes", "13", "--max-passes", "12"],
                ["--percent-error", "0"],
                ["--percent-refinement", "101"],
                ["--current-a", "0"],
                ["--aedt-version", "2026"],
            ):
                with self.assertRaises(SystemExit) as ctx:
                    args = parser.parse_args(bad)
                    dc.validate_campaign_args(parser, args)
                self.assertEqual(ctx.exception.code, 2, bad)
        good = parser.parse_args(["--total-budget-s", "700", "--case-timebox-s", "600", "--cores", "2", "--memory-gate-gb", "5.0"])
        dc.validate_campaign_args(parser, good)

    def test_dry_run_payload_does_not_import_ansys_or_write(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            outdir = root / "artifact_out"
            temp_root = root / "temp_root"
            temp_root.mkdir()
            before_ansys = sorted(k for k in sys.modules if k == "ansys" or k.startswith("ansys."))
            root_before = set(p.name for p in temp_root.iterdir())
            import io
            from contextlib import redirect_stdout

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = dc.main(["--run-id", "drytest_v018", "--outdir", str(outdir), "--temp-root", str(temp_root)])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["schema_version"], dc.DRY_RUN_SCHEMA_VERSION)
            self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertEqual(payload["campaign_label"], "V0.1.8")
            self.assertIs(payload["executed"], False)
            self.assertIs(payload["solve_executed"], False)
            self.assertIs(payload["verified_live"], False)
            self.assertIs(payload["is_solver_result"], False)
            self.assertIs(payload["is_certified_rdc"], False)
            self.assertEqual(payload["hardware_release_status"], "NOT_RELEASED")
            self.assertEqual(payload["primary_config"]["current_a"], 1.0)
            self.assertEqual(payload["primary_config"]["mesh_max_length_m"], 0.0002)
            self.assertEqual(payload["primary_config"]["mesh_max_elements"], 150000)
            self.assertEqual(payload["primary_config"]["cores"], 2)
            self.assertEqual(payload["budget"]["total_budget_s"], 700.0)
            self.assertEqual(payload["budget"]["memory_gate_gb"], 5.0)
            self.assertEqual(payload["process_names_checked"], list(dc.PROCESS_NAMES))
            self.assertEqual([c["case_id"] for c in payload["cases_planned"]], [dc.CASE_ID])
            self.assertEqual(payload["cases_planned"][0]["solution_type"], "DC Conduction")
            self.assertEqual(payload["geometry_plan"]["solution_type"], "DC Conduction")
            self.assertEqual(payload["api_baseline"]["dc_solution_type_requested"], "DC Conduction")
            self.assertIn("assign_sink", payload["api_baseline"]["excitations"]["sink"])
            self.assertIn("Region", payload["api_baseline"]["boundaries_region"]["example_evidence"])
            self.assertIn("Ohmic_Loss", payload["api_baseline"]["postprocess"]["primary"])
            self.assertFalse(outdir.exists(), "dry-run must not create the artifact directory")
            self.assertEqual(set(p.name for p in temp_root.iterdir()), root_before)
            after_ansys = sorted(k for k in sys.modules if k == "ansys" or k.startswith("ansys."))
            self.assertEqual(before_ansys, after_ansys)
            refs = payload["references"]
            self.assertAlmostEqual(refs["analytical_l0"]["naive_v014_style"]["r_dc_naive_total_ohm"], 0.0025108102652911645, places=15)
            self.assertAlmostEqual(refs["analytical_l0"]["ladder_1d_series_parallel"]["r_dc_ladder_opt_ohm"], 0.002417879470618752, places=15)
            self.assertAlmostEqual(refs["v014_100k"]["r_ac_equivalent_ohm"], 0.002416328138, places=12)
            self.assertEqual(refs["v014_100k"]["status"], "UNVERIFIED_LIVE")
            self.assertAlmostEqual(refs["v017_lowfreq"]["r_ac_100hz_ohm"], 0.002386988992, places=12)
            self.assertEqual(refs["v017_lowfreq"]["status"], "UNVERIFIED_LIVE")

    def test_dry_run_cli_subprocess(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            outdir = root / "out"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--run-id", "dry_cli_v018", "--outdir", str(outdir), "--temp-root", str(root)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
            payload = json.loads(completed.stdout)
            self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertFalse(outdir.exists())
            self.assertEqual(payload["cases_planned"][0]["case_id"], dc.CASE_ID)

    def test_parse_helpers(self):
        self.assertEqual(dc._parse_amplitude_a("1A"), 1.0)
        self.assertEqual(dc._parse_amplitude_a("1.0A"), 1.0)
        self.assertEqual(dc._parse_amplitude_a("1000mA"), 1.0)
        self.assertIsNone(dc._parse_amplitude_a("abc"))
        self.assertEqual(dc._parse_fld_value("header\n0.002386\n"), 0.002386)
        self.assertEqual(dc._parse_fld_value("header\n2.386e-03 W\n"), 0.002386)
        self.assertEqual(dc._parse_sd_ohmic_values("1 Ohmic_Loss(0.002386)\n"), {"Ohmic_Loss": [0.002386]})
        self.assertEqual(dc._parse_sd_ohmic_values("1 SolidLoss(1.0)\n"), {})

    def test_environment_preflight_structure(self):
        env = dc.environment_preflight("2026.1")
        for key in ("pyaedt_distribution_version", "pyaedt_1_9_available", "aedt_2026_1_available", "ansysedt_found_count", "ansysedt_version_infos", "checks_ok"):
            self.assertIn(key, env)
        if env["pyaedt_distribution_version"]:
            self.assertEqual(env["pyaedt_1_9_available"], env["pyaedt_distribution_version"].startswith("1.9"))
        compact = dc._compact_env(env)
        self.assertNotIn("D:", json.dumps(compact))
        self.assertNotIn("C:", json.dumps(compact))


class TestProcessAndCleanup(unittest.TestCase):
    def test_new_pids_only(self):
        before = {"ansysedt.exe": [100], "MAXWELLCOMENGINE.exe": [], "3dedy.exe": [], "3dedy": []}
        after = {"ansysedt.exe": [100, 999], "MAXWELLCOMENGINE.exe": [500], "3dedy.exe": [777], "3dedy": []}
        self.assertEqual(
            dc._new_pids(after, before),
            {"ansysedt.exe": [999], "MAXWELLCOMENGINE.exe": [500], "3dedy.exe": [777]},
        )

    def test_workdir_manifest_hashes_then_deletes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            workdir = root / dc.WORKDIR_NAME
            (workdir / "sub").mkdir(parents=True)
            (workdir / "a.bin").write_bytes(b"hello world")
            (workdir / "sub" / "b.txt").write_text("abc", encoding="utf-8")
            manifest = dc.cleanup_workdir_with_manifest(workdir, allowed_root=root, prefix=dc.WORKDIR_PREFIX)
            self.assertTrue(manifest["removed"])
            self.assertEqual(manifest["status"], "deleted_after_hash_manifest")
            self.assertFalse(workdir.exists())
            self.assertEqual(manifest["deleted_file_count"], 2)
            self.assertEqual(manifest["total_bytes_deleted"], 11 + 3)
            sanitized = dc.sanitize_cleanup_manifest(manifest, workdir)
            self.assertEqual(sanitized["workdir"], "<TEMP>/" + dc.WORKDIR_NAME)
            self.assertEqual(sanitized["allowed_root"], "<TEMP>")
            for item in sanitized["deleted_files"]:
                self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                self.assertNotIn(":", item["relative_path"])

    def test_unsafe_paths_and_protected_outdirs_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertFalse(dc.is_safe_workdir(root / "other_name", allowed_root=root, prefix=dc.WORKDIR_PREFIX))
            self.assertFalse(dc.is_safe_workdir(root / dc.WORKDIR_NAME / "nested", allowed_root=root, prefix=dc.WORKDIR_PREFIX))
            self.assertTrue(dc.is_safe_workdir(root / dc.WORKDIR_NAME, allowed_root=root, prefix=dc.WORKDIR_PREFIX))
            bad = root / dc.WORKDIR_NAME
            bad.mkdir()
            (bad / "junk.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                dc.resolve_workdir(bad, allowed_root=root)
        for protected in (
            ROOT / "artifacts" / "maxwell_via3d",
            ROOT / "artifacts" / "maxwell_via3d_lowfreq_v017",
            ROOT / "artifacts" / "maxwell_via3d_lowfreq_v017" / "sub",
        ):
            with self.assertRaises(ValueError):
                dc.ensure_safe_outdir(protected)

    def test_effective_timebox_leaves_cleanup_reserve(self):
        self.assertEqual(dc.effective_case_timebox(600.0, 700.0), 600.0)
        self.assertEqual(dc.effective_case_timebox(600.0, 520.0), 505.0)
        self.assertLessEqual(dc.effective_case_timebox(600.0, 520.0) + dc.CLEANUP_RESERVE_S, 520.0)


class TestSyntheticParentAndValidator(unittest.TestCase):
    def _run_parent(self, run_id: str, *, run_child, memory=None, env=None, snapshot=None, extra_args=(), ref_bundle=None):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        temp_root = root / "temp"
        temp_root.mkdir()
        outdir = root / "out"
        args = _args(
            "--execute",
            "--run-id",
            run_id,
            "--outdir",
            str(outdir),
            "--temp-root",
            str(temp_root),
            *extra_args,
        )
        memory_fn = memory or (lambda: _mem(5.6))
        snapshot_fn = snapshot or _empty_snapshot
        summary = dc.run_live_parent(
            args,
            run_id,
            outdir=outdir,
            allowed_root=temp_root,
            snapshot_fn=snapshot_fn,
            run_managed_child_fn=run_child,
            memory_snapshot_fn=memory_fn,
            env_check_fn=lambda: (env if env is not None else _fake_env()),
            ref_bundle=ref_bundle if ref_bundle is not None else dc.load_reference_bundle(ROOT),
        )
        return summary, outdir, temp_root, root

    def test_success_full_artifact_and_validator(self):
        calls: list = []
        summary, outdir, temp_root, root = self._run_parent("synth_ok", run_child=_fake_success_child(calls=calls))
        self.assertEqual(len(calls), 1, "single case only; no retry")
        self.assertLessEqual(calls[0]["timebox_s"], 600.0)
        self.assertEqual(summary["status"], "VERIFIED_LIVE_DC")
        self.assertIs(summary["verified_live"], True)
        self.assertIs(summary["is_solver_result"], True)
        self.assertIs(summary["is_dc_conduction_result"], True)
        self.assertIs(summary["is_certified_rdc"], True)
        self.assertEqual(summary["rdc_certification_scope"], "SIMPLIFIED_2VIA_COUPON_SINGLE_COARSE_MESH_ONLY_NOT_TRANSFORMER_NOT_MANUFACTURING_RELEASE")
        self.assertEqual(summary["campaign_label"], "V0.1.8")
        self.assertEqual(summary["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(summary["schema_version"], dc.SCHEMA_VERSION)
        self.assertEqual([c["case_id"] for c in summary["cases"]], [dc.CASE_ID])
        case = summary["cases"][0]
        self.assertEqual(case["case_status"], "SOLVED")
        self.assertTrue(case["solved"])
        self.assertTrue(case["postchecks_passed"])
        self.assertEqual(case["failed_postchecks"], [])
        row = case["results"][0]
        self.assertAlmostEqual(row["raw_ohmic_loss_w"], LOSS_W, places=12)
        self.assertAlmostEqual(row["r_dc_ohm"], LOSS_W, places=12)
        self.assertAlmostEqual(row["r_dc_mohm"], 2.386, places=9)
        self.assertAlmostEqual(row["terminal_voltage_v"], VOLTAGE_V, places=12)
        self.assertEqual(row["terminal_voltage_source"], "fields_calculator_volume_max_voltage")
        self.assertEqual(row["power_source"], "fields_calculator_volume_integral")
        comps = row["comparisons"]
        self.assertAlmostEqual(comps["vs_naive_1d_segments"]["ratio"], 0.002386 / 0.0025108102652911645, places=12)
        self.assertAlmostEqual(comps["vs_ladder_1d_opt"]["ratio"], 0.002386 / 0.002417879470618752, places=12)
        self.assertTrue(comps["vs_v014_100khz_coarse"]["r_dc_le_reference"])
        self.assertTrue(comps["vs_v017_100hz"]["r_dc_le_reference"])
        self.assertEqual(case["geometry_mesh_settings"]["setup_props_readback"]["MaximumPasses"], 12)
        self.assertEqual(case["geometry_mesh_settings"]["mesh_max_length_mm"], 0.2)
        self.assertEqual(case["geometry_mesh_settings"]["mesh_max_elements"], 150000)
        self.assertEqual(case["geometry_mesh_settings"]["cores"], 2)
        self.assertEqual(case["mesh_and_convergence"]["statistics"]["total_mesh_elements"], 42000)
        self.assertEqual(len(case["mesh_and_convergence"]["adaptive_passes"]), 2)
        self.assertAlmostEqual(case["mesh_and_convergence"]["energy_posterior"]["energy_error_pct"], 0.04, places=9)
        for name in (
            "required_dc_conduction_case_solved_and_postchecks_passed",
            "r_dc_within_10pct_of_ladder_1d",
            "r_dc_within_15pct_of_naive_1d",
            "total_budget_respected",
            "preflight_gates_passed",
            "raw_cleanup_complete",
            "no_residual_aedt_processes",
            "old_summaries_unchanged",
        ):
            self.assertTrue(summary["anchor_checks"][name]["passed"], name)
            self.assertTrue(summary["anchor_checks"][name]["required"], name)
        self.assertEqual(summary["failed_postchecks"], [])
        self.assertTrue(summary["postchecks_passed"])
        self.assertEqual(summary["dc_anchor"]["kind"], "MAXWELL_3D_DC_CONDUCTION_COUPON_RDC")
        self.assertAlmostEqual(summary["dc_anchor"]["r_dc_mohm"], 2.386, places=9)
        self.assertIs(summary["dc_anchor"]["is_certified_rdc_coupon_scope"], True)
        self.assertIs(summary["dc_anchor"]["not_full_transformer"], True)

        totals = summary["raw_cleanup_totals"]
        self.assertEqual(totals["attempted_case_count"], 1)
        self.assertEqual(totals["solved_case_count"], 1)
        self.assertEqual(totals["deleted_file_count"], len(case["raw_cleanup"]["deleted_files"]))
        self.assertGreaterEqual(totals["deleted_file_count"], 8)
        self.assertGreater(totals["total_bytes_deleted"], 500)
        self.assertTrue(totals["all_removed"])
        cu = case["raw_cleanup"]
        self.assertTrue(cu["removed"])
        self.assertEqual(cu["status"], "deleted_after_hash_manifest")
        self.assertEqual(cu["workdir"], "<TEMP>/" + dc.WORKDIR_NAME)
        self.assertEqual(cu["deleted_file_count"], len(cu["deleted_files"]))
        self.assertEqual(cu["total_bytes_deleted"], sum(f["size_bytes"] for f in cu["deleted_files"]))
        for item in cu["deleted_files"]:
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
            self.assertNotIn(":", item["relative_path"])
        # cleanup actually deleted the workdir
        self.assertFalse((temp_root / dc.WORKDIR_NAME).exists())
        self.assertEqual(list(temp_root.glob(dc.WORKDIR_PREFIX + "*")), [])
        self.assertTrue(case["harness"]["temp_dir_removed_after_cleanup"])
        self.assertTrue(case["harness"]["process_cleanup_ok"])
        proof = summary["cleanup_and_process_proof"]
        self.assertTrue(proof["no_residual_aedt_processes"])
        self.assertTrue(proof["process_cleanup_ok"])
        self.assertTrue(proof["all_workdirs_removed"])
        self.assertTrue(proof["old_summaries_unchanged"])
        self.assertEqual(proof["process_names_checked"], list(dc.PROCESS_NAMES))
        self.assertEqual(proof["leftover_pids_after_run"], {})
        self.assertEqual(proof["total_bytes_deleted"], totals["total_bytes_deleted"])
        iso = summary["scope_isolation"]
        self.assertFalse(iso["merged_into_old_campaign_status"])
        self.assertTrue(iso["old_summaries_read_only"]["unchanged"])
        self.assertEqual(len(iso["old_summaries_read_only"]["before"]), len(dc.OLD_SUMMARY_RELPATHS))
        self.assertEqual(iso["old_summaries_read_only"]["before"], iso["old_summaries_read_only"]["after"])
        self.assertIs(summary["budget"]["budget_respected"], True)
        self.assertLessEqual(summary["elapsed_s"], 700.0)
        self.assertTrue(summary["preflight"]["all_gates_passed"])
        self.assertTrue(summary["preflight"]["memory_gate_passed"])
        self.assertEqual(summary["preflight"]["memory_gate_gb"], 5.0)

        iv = summary["independent_validation"]
        self.assertTrue(iv["artifact_consistent"], iv["problems"])
        self.assertEqual(iv["verdict"], "ARTIFACT_CONSISTENT")
        self.assertGreaterEqual(iv["checks_total"], 96, "validator must expose >= 96 checks for solved artifacts")
        self.assertEqual(iv["checks_passed"], iv["checks_total"])
        self.assertEqual(iv["problems"], [])

        json_path = outdir / dc.SUMMARY_JSON_NAME
        md_path = outdir / dc.SUMMARY_MD_NAME
        self.assertTrue(json_path.is_file())
        self.assertTrue(md_path.is_file())
        self.assertLess(json_path.stat().st_size, dc.MAX_SUMMARY_BYTES)
        text = json_path.read_text(encoding="utf-8")
        self.assertNotIn(str(root), text)
        self.assertNotIn("D:\\\\Temp", text)
        md = md_path.read_text(encoding="utf-8")
        self.assertIn("VERIFIED_LIVE_DC", md)
        self.assertIn("DC Conduction", md)
        self.assertIn("2.386", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("不是完整变压器", md)

        # independent read-only CLI validator: same verdict, file untouched
        before_hash = _sha256(json_path)
        code, result = dc.validate_only(json_path)
        self.assertEqual(code, 0, result.get("problems"))
        self.assertTrue(result["artifact_consistent"])
        self.assertEqual(result["verdict"], "ARTIFACT_CONSISTENT")
        self.assertEqual(result["summary_size_bytes"], json_path.stat().st_size)
        self.assertEqual(_sha256(json_path), before_hash)

        # ---- tamper detection ----
        original = json.loads(json_path.read_text(encoding="utf-8"))

        def _tampered(mutate):
            doc = copy.deepcopy(original)
            doc.pop("independent_validation", None)
            mutate(doc)
            return dc.independent_validate_summary(doc)

        def bad_r_loss(doc):
            doc["cases"][0]["results"][0]["raw_ohmic_loss_w"] = 0.0029

        probs = _tampered(bad_r_loss)["problems"]
        self.assertIn("case[dc_1a_coarse]_r_dc_rederived_from_ohmic_loss", probs)
        self.assertIn("case[dc_1a_coarse]_row_power_matches_postprocess_selection", probs)

        def bad_verified_claim(doc):
            doc["status"] = "FAILED"
            doc["cases"][0]["case_status"] = "FAILED"
            doc["cases"][0]["solved"] = False
            doc["verified_live"] = True
            doc["is_certified_rdc"] = True

        probs = _tampered(bad_verified_claim)["problems"]
        self.assertIn("verified_live_matches_status", probs)
        self.assertIn("is_certified_rdc_matches_status", probs)

        def bad_cleanup(doc):
            doc["cases"][0]["raw_cleanup"]["total_bytes_deleted"] += 1
            doc["cases"][0]["raw_cleanup"]["removed"] = False

        probs = _tampered(bad_cleanup)["problems"]
        self.assertIn("case[dc_1a_coarse]_raw_cleanup_manifest_consistent", probs)
        self.assertIn("cleanup_totals_rederived", probs)

        def bad_process(doc):
            doc["cleanup_and_process_proof"]["leftover_pids_after_run"] = {"3dedy.exe": [4242]}
            doc["cleanup_and_process_proof"]["no_residual_aedt_processes"] = False
            doc["harness"]["pids_after"] = {k: [] for k in dc.PROCESS_NAMES}
            doc["harness"]["pids_after"]["3dedy.exe"] = [4242]
            doc["harness"]["pids_before"] = {k: [] for k in dc.PROCESS_NAMES}
            doc["cleanup_and_process_proof"]["pids_after_run"] = doc["harness"]["pids_after"]
            doc["cleanup_and_process_proof"]["pids_before_run"] = doc["harness"]["pids_before"]

        probs = _tampered(bad_process)["problems"]
        self.assertIn("process_proof_rederived", probs)

        def bad_status(doc):
            doc["status"] = "UNVERIFIED_LIVE"
            doc["cases"][0]["case_status"] = "FAILED"
            doc["cases"][0]["solved"] = False
            doc["real_dc_conduction_solved"] = False
            doc["anchor_checks"]["required_dc_conduction_case_solved_and_postchecks_passed"]["passed"] = False

        probs = _tampered(bad_status)["problems"]
        self.assertIn("status_unverified_live_consistent", probs)

        def bad_budget(doc):
            doc["budget"]["total_budget_s"] = 900.0
            doc["budget"]["elapsed_s"] = 800.0
            doc["budget"]["budget_respected"] = True
            doc["elapsed_s"] = 800.0
            doc["harness"]["elapsed_s"] = 800.0
            doc["harness"]["budget_respected"] = True

        probs = _tampered(bad_budget)["problems"]
        self.assertIn("budget_within_700s", probs)

        def bad_old_summary(doc):
            doc["scope_isolation"]["old_summaries_read_only"]["after"][0]["sha256"] = "0" * 64

        probs = _tampered(bad_old_summary)["problems"]
        self.assertIn("old_summaries_unchanged_proof", probs)

        def bad_runtime_type(doc):
            for blob in (doc["cases"][0]["solve"], doc["cases"][0]["geometry_mesh_settings"], doc["harness"], doc["setup"]):
                blob["runtime_solution_type"] = "AC Magnetic"
            doc["cases"][0]["runtime_solution_type_is_dc_conduction"] = False

        probs = _tampered(bad_runtime_type)["problems"]
        self.assertIn("case[dc_1a_coarse]_runtime_solution_type_dc_conduction", probs)
        self.assertIn("real_dc_conduction_solved_rederived", probs)

        def bad_setup_readback(doc):
            doc["cases"][0]["geometry_mesh_settings"]["setup_props_readback"]["MaximumPasses"] = 6

        probs = _tampered(bad_setup_readback)["problems"]
        self.assertIn("case[dc_1a_coarse]_setup_readback_max_passes", probs)
        self.assertIn("case[dc_1a_coarse]_settings_postcheck_matches_readback", probs)

        def bad_fc_evidence(doc):
            doc["cases"][0]["postprocess"]["fields_calculator"]["ohmic_attempts"][0]["parsed_value"] = 0.5

        probs = _tampered(bad_fc_evidence)["problems"]
        self.assertIn("case[dc_1a_coarse]_fields_calc_candidates_match_raw_attempts", probs)

        def bad_host_path(doc):
            doc["limitations"][0] = "leaked path D:\\Temp\\19863\\opencode\\v018_maxwell_dc_tmp"

        probs = _tampered(bad_host_path)["problems"]
        self.assertIn("no_host_absolute_paths", probs)

        def bad_memory_gate(doc):
            doc["preflight"]["memory_gate_gb"] = 4.0
            doc["preflight"]["memory_gate_passed"] = True

        probs = _tampered(bad_memory_gate)["problems"]
        self.assertIn("preflight_gate_5gb", probs)

    def test_failed_postcheck_keeps_unverified_live(self):
        # R_dc = 2.0 mOhm: outside +/-10 % ladder band (2.4179 mOhm) but solve itself succeeded.
        summary, outdir, temp_root, _ = self._run_parent("synth_band", run_child=_fake_success_child(loss_w=0.0020, voltage_v=0.0020))
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
        self.assertIs(summary["verified_live"], False)
        self.assertIs(summary["is_solver_result"], True)
        self.assertIs(summary["is_certified_rdc"], False)
        case = summary["cases"][0]
        self.assertEqual(case["case_status"], "SOLVED")
        self.assertFalse(case["postchecks_passed"])
        self.assertIn("r_dc_within_10pct_of_ladder_1d", case["failed_postchecks"])
        self.assertIn("r_dc_within_10pct_of_ladder_1d", summary["failed_postchecks"])
        self.assertIn("failed", summary["status_reason"].lower())
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])
        self.assertEqual(list(temp_root.glob(dc.WORKDIR_PREFIX + "*")), [])
        code, result = dc.validate_only(outdir / dc.SUMMARY_JSON_NAME)
        self.assertEqual(code, 0, result.get("problems"))

    def test_analyze_failure_records_failed(self):
        summary, outdir, temp_root, _ = self._run_parent("synth_fail", run_child=_fake_failed_child())
        self.assertEqual(summary["status"], "FAILED")
        self.assertIs(summary["verified_live"], False)
        self.assertIs(summary["is_solver_result"], False)
        self.assertIs(summary["real_dc_conduction_solved"], False)
        self.assertIs(summary["has_live_loss_result"], False)
        case = summary["cases"][0]
        self.assertEqual(case["case_status"], "FAILED")
        self.assertFalse(case["solved"])
        self.assertEqual(case["solve"]["analyze_calls"], 1)
        self.assertIn("analyze returned falsy", case["failure_reason"])
        self.assertIn("No retry", summary["status_reason"])
        self.assertTrue(summary["raw_cleanup_totals"]["all_removed"])
        self.assertGreater(summary["raw_cleanup_totals"]["deleted_file_count"], 0)
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])
        self.assertTrue((outdir / dc.SUMMARY_JSON_NAME).is_file())
        self.assertTrue((outdir / dc.SUMMARY_MD_NAME).is_file())
        self.assertEqual(list(temp_root.glob(dc.WORKDIR_PREFIX + "*")), [])
        code, result = dc.validate_only(outdir / dc.SUMMARY_JSON_NAME)
        self.assertEqual(code, 0, result.get("problems"))

    def test_memory_failure_recorded(self):
        summary, _, _, _ = self._run_parent("synth_memfail", run_child=_fake_failed_child(memory_message=True))
        self.assertEqual(summary["status"], "FAILED")
        mf = summary["cases"][0]["memory_failure"]
        self.assertIsNotNone(mf)
        self.assertIn("memory allocation error", [t.lower() for t in mf["tokens"]])
        self.assertIn("memory", summary["status_reason"].lower())
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_runtime_non_dc_solution_rejected_no_fallback(self):
        summary, _, _, _ = self._run_parent(
            "synth_wrong_solver",
            run_child=_fake_success_child(runtime_solution_type="AC Magnetic"),
        )
        self.assertEqual(summary["status"], "FAILED")
        self.assertIs(summary["real_dc_conduction_solved"], False)
        case = summary["cases"][0]
        self.assertEqual(case["case_status"], "FAILED")
        self.assertIn("not DC Conduction", case["failure_reason"])
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_timeout_is_failed_and_cleanup_still_runs(self):
        summary, outdir, temp_root, _ = self._run_parent("synth_timeout", run_child=_fake_timeout_child())
        self.assertEqual(summary["status"], "FAILED")
        case = summary["cases"][0]
        self.assertEqual(case["case_status"], "TIMEOUT")
        self.assertTrue(case["harness"]["timed_out"])
        self.assertIn("timebox", case["failure_reason"])
        self.assertTrue(summary["raw_cleanup_totals"]["all_removed"])
        self.assertTrue(summary["cleanup_and_process_proof"]["all_workdirs_removed"])
        self.assertEqual(list(temp_root.glob(dc.WORKDIR_PREFIX + "*")), [])
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])
        code, result = dc.validate_only(outdir / dc.SUMMARY_JSON_NAME)
        self.assertEqual(code, 0, result.get("problems"))

    def test_memory_below_5gb_blocks_without_spawning(self):
        calls: list = []

        def never_child(cmd, workdir, timebox_s, **kw):
            calls.append(cmd)
            raise AssertionError("child must not be spawned when pre-flight memory gate fails")

        summary, outdir, temp_root, _ = self._run_parent(
            "synth_lowmem",
            run_child=never_child,
            memory=lambda: _mem(4.5),
        )
        self.assertEqual(len(calls), 0)
        self.assertEqual(summary["status"], "BLOCKED")
        self.assertIs(summary["verified_live"], False)
        self.assertEqual(summary["cases"][0]["case_status"], "BLOCKED_PREFLIGHT")
        self.assertIs(summary["cases"][0]["attempted"], False)
        self.assertFalse(summary["preflight"]["memory_gate_passed"])
        self.assertFalse(summary["preflight"]["all_gates_passed"])
        self.assertEqual(list(temp_root.glob(dc.WORKDIR_PREFIX + "*")), [])
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])
        self.assertTrue((outdir / dc.SUMMARY_JSON_NAME).is_file())
        code, result = dc.validate_only(outdir / dc.SUMMARY_JSON_NAME)
        self.assertEqual(code, 0, result.get("problems"))

    def test_residual_aedt_process_blocks_without_spawning(self):
        calls: list = []

        def never_child(cmd, workdir, timebox_s, **kw):
            calls.append(cmd)
            raise AssertionError("child must not be spawned when residual AEDT processes exist")

        residual = {"ansysedt.exe": [4321], "MAXWELLCOMENGINE.exe": [], "3dedy.exe": [], "3dedy": []}
        summary, _, temp_root, _ = self._run_parent(
            "synth_residual",
            run_child=never_child,
            snapshot=lambda: copy.deepcopy(residual),
        )
        self.assertEqual(len(calls), 0)
        self.assertEqual(summary["status"], "BLOCKED")
        self.assertIn("pre-existing AEDT-related processes", summary["cases"][0]["failure_reason"])
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_missing_pyaedt_blocks_without_spawning(self):
        summary, _, _, _ = self._run_parent(
            "synth_noenv",
            run_child=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not spawn")),
            env=_fake_env(ok=False),
        )
        self.assertEqual(summary["status"], "BLOCKED")
        self.assertIn("PyAEDT 1.9", summary["cases"][0]["failure_reason"])
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_main_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            temp_root = root / "temp"
            temp_root.mkdir()
            out_ok = root / "out_ok"
            with mock.patch.object(dc, "RUN_MANAGED_CHILD", _fake_success_child()), mock.patch.object(
                dc, "PROCESS_SNAPSHOT", _empty_snapshot
            ), mock.patch.object(dc, "MEMORY_SNAPSHOT", lambda: _mem(5.6)), mock.patch.object(
                dc, "environment_preflight", lambda *a, **k: _fake_env()
            ):
                import io
                from contextlib import redirect_stdout

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = dc.main(["--execute", "--run-id", "main_ok", "--outdir", str(out_ok), "--temp-root", str(temp_root)])
            self.assertEqual(rc, 0)
            doc = json.loads((out_ok / dc.SUMMARY_JSON_NAME).read_text(encoding="utf-8"))
            self.assertEqual(doc["status"], "VERIFIED_LIVE_DC")
            self.assertTrue(doc["independent_validation"]["artifact_consistent"])

            out_fail = root / "out_fail"
            with mock.patch.object(dc, "RUN_MANAGED_CHILD", _fake_failed_child()), mock.patch.object(
                dc, "PROCESS_SNAPSHOT", _empty_snapshot
            ), mock.patch.object(dc, "MEMORY_SNAPSHOT", lambda: _mem(5.6)), mock.patch.object(
                dc, "environment_preflight", lambda *a, **k: _fake_env()
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = dc.main(["--execute", "--run-id", "main_fail", "--outdir", str(out_fail), "--temp-root", str(temp_root)])
            self.assertEqual(rc, 1)
            doc_f = json.loads((out_fail / dc.SUMMARY_JSON_NAME).read_text(encoding="utf-8"))
            self.assertEqual(doc_f["status"], "FAILED")

            out_blocked = root / "out_blocked"
            with mock.patch.object(dc, "PROCESS_SNAPSHOT", _empty_snapshot), mock.patch.object(
                dc, "MEMORY_SNAPSHOT", lambda: _mem(4.2)
            ), mock.patch.object(dc, "environment_preflight", lambda *a, **k: _fake_env()):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = dc.main(["--execute", "--run-id", "main_blocked", "--outdir", str(out_blocked), "--temp-root", str(temp_root)])
            self.assertEqual(rc, 3)
            doc_b = json.loads((out_blocked / dc.SUMMARY_JSON_NAME).read_text(encoding="utf-8"))
            self.assertEqual(doc_b["status"], "BLOCKED")

    def test_validate_only_missing_or_bad_file_is_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            code, res = dc.validate_only(root / "missing.json")
            self.assertEqual(code, 1)
            self.assertEqual(res["verdict"], "FILE_NOT_FOUND")
            bad = root / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            code, res = dc.validate_only(bad)
            self.assertEqual(code, 1)
            self.assertEqual(res["verdict"], "JSON_PARSE_ERROR")
            self.assertEqual(bad.read_text(encoding="utf-8"), "{not json")


class TestReadOnlyArtifacts(unittest.TestCase):
    def test_old_summaries_unchanged_from_pre_v018_hashes(self):
        for rel, expected in EXPECTED_READONLY_SHA256.items():
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            self.assertIn(expected, _hash_candidates(path), f"old read-only summary changed: {rel}")

    def test_real_v018_summary_if_present_is_read_only_consistent(self):
        if not SUMMARY_PATH.is_file():
            self.skipTest("live V0.1.8 summary artifact not present yet (dry-run/offline only)")
        self.assertLess(SUMMARY_PATH.stat().st_size, dc.MAX_SUMMARY_BYTES)
        before_hash = _sha256(SUMMARY_PATH)
        before_md_hash = _sha256(SUMMARY_MD_PATH) if SUMMARY_MD_PATH.is_file() else None
        old_before = {rel: _sha256(ROOT / rel) for rel in dc.OLD_SUMMARY_RELPATHS if (ROOT / rel).is_file()}
        code, result = dc.validate_only(SUMMARY_PATH)
        self.assertEqual(code, 0, result.get("problems"))
        self.assertTrue(result["artifact_consistent"])
        self.assertTrue(result["read_only"])
        self.assertEqual(result["verdict"], "ARTIFACT_CONSISTENT")
        self.assertEqual(_sha256(SUMMARY_PATH), before_hash, "validator must be read-only")
        self.assertEqual(_sha256(SUMMARY_MD_PATH), before_md_hash)
        old_after = {rel: _sha256(ROOT / rel) for rel in dc.OLD_SUMMARY_RELPATHS if (ROOT / rel).is_file()}
        self.assertEqual(old_before, old_after)
        for rel, expected in EXPECTED_READONLY_SHA256.items():
            self.assertIn(expected, _hash_candidates(ROOT / rel))

        doc = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(doc["schema_version"], dc.SCHEMA_VERSION)
        self.assertIn(doc["status"], dc.ALLOWED_SUMMARY_STATUSES)
        self.assertEqual(doc["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(doc["campaign_label"], "V0.1.8")
        self.assertLessEqual(doc["budget"]["total_budget_s"], 700.0)
        self.assertTrue(doc["budget"]["budget_respected"])
        self.assertGreaterEqual(doc["preflight"]["memory_gate_gb"], 5.0)
        self.assertEqual(doc["cases"][0]["case_id"], dc.CASE_ID)
        self.assertEqual(doc["harness"]["process_names_checked"], list(dc.PROCESS_NAMES))
        proof = doc["cleanup_and_process_proof"]
        self.assertTrue(proof["no_residual_aedt_processes"])
        self.assertTrue(proof["process_cleanup_ok"])
        self.assertTrue(proof["all_workdirs_removed"])
        self.assertTrue(proof["old_summaries_unchanged"])
        self.assertEqual(proof["process_names_checked"], list(dc.PROCESS_NAMES))
        iso = doc["scope_isolation"]
        self.assertTrue(iso["old_summaries_read_only"]["unchanged"])
        self.assertFalse(iso["merged_into_old_campaign_status"])
        for item in iso["old_summaries_read_only"]["after"]:
            self.assertIn(item["sha256"], _hash_candidates(ROOT / item["relpath"]), item["relpath"])
        text = SUMMARY_PATH.read_text(encoding="utf-8")
        self.assertNotIn("D:\\\\Temp", text)
        self.assertNotIn("D:/Temp", text)
        self.assertIn("<TEMP>/" + dc.WORKDIR_NAME, text)
        md = SUMMARY_MD_PATH.read_text(encoding="utf-8") if SUMMARY_MD_PATH.is_file() else ""
        self.assertIn("V0.1.8", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("DC Conduction", md)
        names = sorted(p.name for p in ARTIFACT_DIR.iterdir() if p.is_file())
        self.assertEqual(names, sorted([dc.SUMMARY_JSON_NAME, dc.SUMMARY_MD_NAME]))
        if doc["status"] in ("VERIFIED_LIVE_DC", "UNVERIFIED_LIVE"):
            case = doc["cases"][0]
            self.assertEqual(case["case_status"], "SOLVED")
            self.assertIs(case["solve"]["analyze_returned"], True)
            self.assertIs(case["solve"]["is_solved"], True)
            self.assertEqual(dc._normalize_solution_type(case["solve"]["runtime_solution_type"]), "dcconduction")
            self.assertGreater(case["results"][0]["r_dc_ohm"], 0.0)
            self.assertGreater(case["results"][0]["raw_ohmic_loss_w"], 0.0)
            self.assertIs(doc["verified_live"], doc["status"] == "VERIFIED_LIVE_DC")
            if doc["status"] == "VERIFIED_LIVE_DC":
                self.assertEqual(doc["failed_postchecks"], [])
                self.assertTrue(case["postchecks_passed"])
                self.assertGreaterEqual(doc["independent_validation"]["checks_total"], 96)
        elif doc["status"] == "FAILED":
            self.assertIs(doc["verified_live"], False)
            self.assertIs(doc["is_certified_rdc"], False)
            self.assertFalse(doc["cases"][0]["solved"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
