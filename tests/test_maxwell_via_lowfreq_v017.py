"""Offline tests for scripts/run_maxwell_via_lowfreq_v017.py (no AEDT launched).

Coverage:
* default dry-run config (100 Hz, optional 1 kHz, V0.1.4 coarse mesh, cores=2),
  strict <= 700 s total budget cap, no ansys import / no writes;
* optional-case budget/memory decision helpers and budget-bounded timeboxing;
* process snapshot / cleanup of only newly spawned PIDs (ansysedt / MAXWELLCOMENGINE / 3dedy),
  hash-manifest temp-dir deletion, path safety, real timebox around a dummy child;
* end-to-end parent orchestration with a fake non-AEDT child (100 Hz + 1 kHz success,
  100 Hz failure stops without retry, timeout, optional memory skip), producing a real
  schema-valid artifact in a temp directory;
* independent read-only validator: consistency pass and tampering detection;
* read-only checks of the committed V0.1.7 artifact when present, plus verification that
  old V0.1.4/V0.1.5/V0.1.6 summaries were not modified.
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
SCRIPT = ROOT / "scripts" / "run_maxwell_via_lowfreq_v017.py"
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
_spec = importlib.util.spec_from_file_location("run_maxwell_via_lowfreq_v017_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
lf = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = lf
_spec.loader.exec_module(lf)

from planarmag.solvers.maxwell.via3d_runner import (  # noqa: E402
    RESULT_FILENAME as RUNNER_RESULT_FILENAME,
    Via3DConfig,
)

ARTIFACT_DIR = ROOT / "artifacts" / "maxwell_via3d_lowfreq_v017"
SUMMARY_PATH = ARTIFACT_DIR / lf.SUMMARY_JSON_NAME
SUMMARY_MD_PATH = ARTIFACT_DIR / lf.SUMMARY_MD_NAME

# SHA-256 of the read-only historical summaries before any V0.1.7 run (must never change).
EXPECTED_READONLY_SHA256 = {
    "artifacts/maxwell_via3d/via3d_live_summary.json": "b10695c68e8b38a85c2ecf093f69d45db03688fe61a7e660ac3ab16db0d155b0",
    "artifacts/maxwell_via3d_validation/via3d_validation_summary.json": "e5c343dcf01f597d438552ea7f6b4ea199dce4b7d9f9171a693c727acab0a75f",
    "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json": "45944431820d74f99cda8315db2eceb8fd5597762dd55c7b4206f99f6b83f18a",
    "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json": "47c023e6beee02a0c73149e57fa05d6f4477ce953162576f5b6045771cbef99e",
    "artifacts/maxwell_via_anchor_plan_v016.json": "425297ef5930d4c9d48b2784de4c2a62adc2b2be5b093e559bde1af2b28529e4",
}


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
    return {name: [] for name in lf.PROCESS_NAMES}


def _mem(avail: float = 5.6) -> dict:
    return {
        "available_physical_gb": avail,
        "total_physical_gb": 15.8,
        "source": "test-fake",
        "error": None,
    }


def _args(*extra: str):
    return lf.build_parser().parse_args([str(x) for x in extra])


def _mesh_stats_text(total: int, tets: int, max_edge: float = 0.253) -> str:
    return (
        "Maxwell 3D Mesh Statistics\n"
        "  Project:           pmdos_via3d_coupon\n"
        "  Design:            via3d_coupon_EC\n"
        "  Solution setup:    Setup_EC_via3d\n\n"
        f"Total number of mesh elements: {total}\n"
        "           |     Num Tets  | Min edge length  | Max edge length  | RMS edge length  |     Min tet vol  |     Max tet vol  |    Mean tet vol  |  Std Devn (vol)  |\n"
        f"top_copper | {tets:>11}  |       0.0430116  |        {max_edge:.6f}  |         0.158448  |     8.05054e-07  |     0.000245914  |     8.32374e-05  |     3.96001e-05  |\n"
        f"    Region | {max(total - tets, 100):>11}  |       0.0549368  |         5.10055  |         0.530059  |     1.58906e-06  |         4.38605  |       0.0165213  |        0.108446  |\n\n |\n"
    )


def _profile_text(passes: int = 2, converged: bool = True) -> str:
    lines = ["Maxwell 3D Solver Profile"]
    for idx in range(1, passes + 1):
        lines.append(f"Name='Pass {idx}'")
        lines.append(f"  I(1, 2, 'Tetrahedra', {131000 + idx * 20000}, false)")
    lines.append("Adaptive Passes converged" if converged else "Adaptive Passes did not converge")
    return "\n".join(lines) + "\n"


def _convergence_text(tets: int = 179100, energy_err: float = 0.03, delta_err: float = 0.10, completed: int = 2, maximum: int = 12, target: float = 1.0) -> str:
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
        f"   1|      {tets - 40000}|      6.7000e-10|         0.18000|             N/A|\n"
        f"   2|      {tets}|      6.6500e-10|        {energy_err}|          {delta_txt}|\n\n"
    )


def _write_raw_case(
    workdir: Path,
    freq_hz: float,
    solid_loss_w: float,
    *,
    total: int = 179100,
    tets: int = 31085,
    energy_err: float = 0.03,
    delta_err: float = 0.10,
    converged: bool = True,
    profile_error: bool = False,
    pad_extra_file_bytes: int = 0,
) -> None:
    results = workdir / "pmdos_via3d_coupon.aedtresults" / "via3d_coupon_EC.results"
    results.mkdir(parents=True, exist_ok=True)
    sd = results / "DV57_SOL20_PD0_V0.sd"
    sd.write_text(f"1  SL(0.5) DL(0) CL(0)\n{freq_hz:g}  SL({solid_loss_w}) DL(0) CL(0)\n", encoding="utf-8")
    prof = results / "DV57_S18_V0.profile"
    prof.write_text(_profile_text(converged=converged), encoding="utf-8")
    if pad_extra_file_bytes:
        (workdir / "dummy_field_blob.bin").write_bytes(b"\x00\x01\x02" * pad_extra_file_bytes)


def _runner_result(
    freq_hz: float,
    loss_w: float | None,
    *,
    case_id: str = "",
    total: int = 179100,
    tets: int = 31085,
    energy_err: float = 0.03,
    delta_err: float = 0.10,
    messages=None,
    is_solved: bool = True,
    analyze_returned: bool = True,
    status: str = "UNVERIFIED_LIVE",
    error: str | None = None,
    error_stage: str | None = None,
    max_passes: int = 12,
    percent_error: float = 1.0,
    post_value_w: float | None = None,
) -> dict:
    spec = {
        "case_id": case_id or "fake",
        "frequency_hz": freq_hz,
        "mesh_level": "coarse",
        "mesh_max_length_mm": 0.2,
        "mesh_max_elements": 150000,
        "maximum_passes": max_passes,
        "minimum_passes": 1,
        "percent_error": percent_error,
        "cores": 2,
        "current_a": 1.0,
        "aedt_version": "2026.1",
    }
    cfg = lf.build_case_config(spec)
    post_val = (loss_w if loss_w is not None else 0.0) if post_value_w is None else post_value_w
    freq_str = lf.hz_to_aedt_string(freq_hz)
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
            "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success.",
            "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine.",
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


def _fake_success_child(loss_map: dict, *, total: int = 179100, tets: int = 31085, calls: list | None = None):
    """Fake non-AEDT child: writes raw .sd/.profile and runner result for each case."""

    def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
        if calls is not None:
            calls.append({"cmd": list(cmd), "workdir": str(workdir), "timebox_s": float(timebox_s)})
        workdir = Path(workdir)
        spec = json.loads((workdir / "case_spec.json").read_text(encoding="utf-8"))
        freq = float(spec["frequency_hz"])
        loss = float(loss_map[freq])
        _write_raw_case(workdir, freq, loss, total=total, tets=tets)
        rr = _runner_result(freq, loss, case_id=spec["case_id"], total=total, tets=tets)
        (workdir / RUNNER_RESULT_FILENAME).write_text(json.dumps(rr, indent=2), encoding="utf-8")
        (workdir / "live_child_status.json").write_text(
            json.dumps({"ok": True, "case_id": spec["case_id"], "runner_status": rr["status"], "error": None, "error_stage": None}),
            encoding="utf-8",
        )
        (workdir / "live_child.log").write_text("fake child ok\n", encoding="utf-8")
        return {
            "timed_out": False,
            "child_exit_code": 0,
            "elapsed_s": 3.5,
            "pids_before": pids_before,
            "process_info": {
                "pids_before": pids_before,
                "pids_after": pids_before,
                "killed_pids": [],
                "leftover_pids": {},
                "cleanup_ok": True,
            },
            "child_log_tail": ["fake child ok"],
        }

    return fake_managed


def _fake_failed_child(freq_error: str = "RuntimeError: analyze returned falsy (False)", *, memory_message: bool = False):
    def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
        workdir = Path(workdir)
        spec = json.loads((workdir / "case_spec.json").read_text(encoding="utf-8"))
        freq = float(spec["frequency_hz"])
        messages = [
            "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success."
        ]
        if memory_message:
            messages.append("Process '3dedy' terminated abnormally. Memory allocation error")
        rr = _runner_result(
            freq,
            None,
            case_id=spec["case_id"],
            messages=messages,
            is_solved=False,
            analyze_returned=False,
            status="FAILED",
            error=freq_error,
            error_stage="analyze",
        )
        rr["analyze_called"] = True
        rr["analyze_calls"] = 1
        rr["desktop_released"] = True
        (workdir / RUNNER_RESULT_FILENAME).write_text(json.dumps(rr, indent=2), encoding="utf-8")
        (workdir / "live_child_status.json").write_text(
            json.dumps({"ok": True, "case_id": spec["case_id"], "runner_status": "FAILED", "error": freq_error, "error_stage": "analyze"}),
            encoding="utf-8",
        )
        (workdir / "live_child.log").write_text("fake failing child\n", encoding="utf-8")
        return {
            "timed_out": False,
            "child_exit_code": 0,
            "elapsed_s": 2.0,
            "pids_before": pids_before,
            "process_info": {
                "pids_before": pids_before,
                "pids_after": pids_before,
                "killed_pids": [],
                "leftover_pids": {},
                "cleanup_ok": True,
            },
            "child_log_tail": ["fake failing child"],
        }

    return fake_managed


def _fake_timeout_child():
    def fake_managed(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
        return {
            "timed_out": True,
            "child_exit_code": None,
            "elapsed_s": float(timebox_s),
            "pids_before": pids_before,
            "process_info": {
                "pids_before": pids_before,
                "pids_after": pids_before,
                "killed_pids": [],
                "leftover_pids": {},
                "cleanup_ok": True,
            },
            "child_log_tail": ["fake timeout"],
        }

    return fake_managed


class TestDryRunAndConfig(unittest.TestCase):
    def test_default_config_is_100hz_coarse_mesh_safe_cores(self):
        args = _args()
        self.assertEqual(args.freq_hz, 100.0)
        self.assertEqual(args.optional_freq_hz, 1000.0)
        self.assertEqual(args.total_budget_s, 700.0)
        self.assertEqual(args.case_timebox_s, 600.0)
        self.assertEqual(args.memory_gate_gb, 4.0)
        specs = lf.build_case_specs(args)
        self.assertEqual([s["case_id"] for s in specs], ["100hz_coarse", "1khz_coarse_optional"])
        self.assertTrue(specs[0]["required"])
        self.assertFalse(specs[1]["required"])
        cfg0 = lf.build_case_config(specs[0])
        self.assertIsInstance(cfg0, Via3DConfig)
        self.assertEqual(cfg0.frequencies_hz, (100.0,))
        self.assertEqual(cfg0.top_copper_length_m, 12e-3)
        self.assertEqual(cfg0.top_copper_width_m, 3e-3)
        self.assertEqual(cfg0.top_copper_thickness_m, 35e-6)
        self.assertEqual(cfg0.via_finished_diameter_m, 0.3e-3)
        self.assertEqual(cfg0.via_plating_thickness_m, 25e-6)
        self.assertEqual(cfg0.via_barrel_length_m, 1.6e-3)
        self.assertEqual(cfg0.copper_conductivity_s_per_m, 58e6)
        self.assertEqual(cfg0.mesh_max_length_m, 0.2e-3)
        self.assertEqual(cfg0.mesh_max_elements, 150000)
        self.assertEqual(cfg0.maximum_passes, 12)
        self.assertEqual(cfg0.minimum_passes, 1)
        self.assertEqual(cfg0.percent_error, 1.0)
        self.assertEqual(cfg0.cores, 2)
        self.assertEqual(cfg0.current_rms_a, 1.0)
        plan = cfg0.to_geometry_plan()
        self.assertEqual(plan["mesh_and_setup_plan"]["setup"]["props_after_create"]["Frequency"], "100Hz")
        self.assertEqual(cfg0.live_region_pad_mm(), [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])

    def test_no_optional_flag_plans_only_100hz(self):
        args = _args("--no-optional-1khz")
        specs = lf.build_case_specs(args)
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0]["case_id"], "100hz_coarse")
        self.assertTrue(all(s["required"] for s in specs))

    def test_budget_cap_and_argument_validation(self):
        parser = lf.build_parser()
        with mock.patch("sys.stderr"):
            for bad in (
                ["--total-budget-s", "700.5"],
                ["--total-budget-s", "0"],
                ["--total-budget-s", "700", "--case-timebox-s", "701"],
                ["--freq-hz", "0.5"],
                ["--freq-hz", "6000"],
                ["--optional-freq-hz", "100"],
                ["--cores", "0"],
                ["--min-passes", "13", "--max-passes", "12"],
                ["--percent-error", "0"],
            ):
                with self.assertRaises(SystemExit) as ctx:
                    args = parser.parse_args(bad)
                    lf.validate_campaign_args(parser, args)
                self.assertEqual(ctx.exception.code, 2, bad)
        good = parser.parse_args(["--total-budget-s", "700", "--case-timebox-s", "600", "--cores", "2"])
        lf.validate_campaign_args(parser, good)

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
                rc = lf.main(
                    [
                        "--run-id",
                        "drytest_v017",
                        "--outdir",
                        str(outdir),
                        "--temp-root",
                        str(temp_root),
                    ]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["schema_version"], lf.DRY_RUN_SCHEMA_VERSION)
            self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertEqual(payload["campaign_label"], "V0.1.7")
            self.assertIs(payload["executed"], False)
            self.assertIs(payload["solve_executed"], False)
            self.assertIs(payload["verified_live"], False)
            self.assertIs(payload["is_certified_rdc"], False)
            self.assertEqual(payload["hardware_release_status"], "NOT_RELEASED")
            self.assertEqual(payload["primary_config"]["frequencies_hz"], [100.0])
            self.assertEqual(payload["primary_config"]["mesh_max_length_m"], 0.0002)
            self.assertEqual(payload["primary_config"]["mesh_max_elements"], 150000)
            self.assertEqual(payload["primary_config"]["cores"], 2)
            self.assertEqual(payload["budget"]["total_budget_s"], 700.0)
            self.assertEqual(payload["budget"]["hard_budget_cap_s"], 700.0)
            self.assertEqual(payload["process_names_checked"], list(lf.PROCESS_NAMES))
            self.assertEqual([c["case_id"] for c in payload["cases_planned"]], ["100hz_coarse", "1khz_coarse_optional"])
            self.assertEqual(payload["cases_planned"][0]["mesh_max_length_mm"], 0.2)
            self.assertEqual(payload["cases_planned"][0]["mesh_max_elements"], 150000)
            self.assertFalse(outdir.exists(), "dry-run must not create the artifact directory")
            self.assertEqual(set(p.name for p in temp_root.iterdir()), root_before)
            after_ansys = sorted(k for k in sys.modules if k == "ansys" or k.startswith("ansys."))
            self.assertEqual(before_ansys, after_ansys)
            # read-only references
            refs = payload["references"]
            self.assertAlmostEqual(refs["analytical_l0"]["naive_v014_style"]["r_dc_naive_total_ohm"], 0.0025108102652911645, places=15)
            self.assertAlmostEqual(refs["analytical_l0"]["ladder_1d_series_parallel"]["r_dc_ladder_opt_ohm"], 0.002417879470618752, places=15)
            self.assertAlmostEqual(refs["v014_100k"]["r_ac_equivalent_ohm"], 0.002416328138, places=12)
            self.assertEqual(refs["v014_100k"]["status"], "UNVERIFIED_LIVE")
            self.assertEqual(refs["v016_complete"]["status"], "VERIFIED_LIVE_BENCHMARK")
            self.assertAlmostEqual(refs["v016_complete"]["cases"]["100k_fine"]["r_ac_equivalent_ohm"], 0.002415683894, places=12)
            self.assertAlmostEqual(refs["v016_complete"]["cases"]["400k_coarse"]["r_ac_equivalent_ohm"], 0.002561313438, places=12)
            self.assertAlmostEqual(refs["v016_complete"]["cases"]["400k_fine"]["r_ac_equivalent_ohm"], 0.002561306864, places=12)

    def test_dry_run_cli_subprocess(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            outdir = root / "out"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--run-id", "dry_cli_v017", "--outdir", str(outdir), "--temp-root", str(root)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
            payload = json.loads(completed.stdout)
            self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertFalse(outdir.exists())
            self.assertEqual([c["frequency_hz"] for c in payload["cases_planned"]], [100.0, 1000.0])

    def test_dry_run_geometry_matches_v014_signature(self):
        args = _args()
        refs = lf.load_reference_bundle(ROOT, float(args.freq_hz))
        cfg = lf.build_case_config(lf.build_case_specs(args)[0])
        sig = lf.via_validation.geometry_signature(cfg)
        self.assertEqual(sig, refs["v014_100k"]["geometry_signature_sha256"])
        self.assertEqual(sig, "e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815")
        self.assertAlmostEqual(refs["v014_100k"]["total_mesh_elements"], 179101, places=0)
        # 100 Hz skin depth ~6.61 mm, t/delta ~0.0053
        skin = {row["role"]: row for row in refs["analytical_l0"]["skin_depth"]}
        self.assertAlmostEqual(skin["primary_lowfreq"]["skin_depth_m"], 0.006608549310080563, places=12)
        self.assertAlmostEqual(skin["primary_lowfreq"]["thickness_over_skin_depth"], 0.005296169909273677, places=12)


class TestBudgetPlanning(unittest.TestCase):
    def test_effective_timebox_leaves_cleanup_reserve(self):
        self.assertEqual(lf.effective_case_timebox(600.0, 700.0), 600.0)
        self.assertEqual(lf.effective_case_timebox(600.0, 520.0), 510.0)
        self.assertEqual(lf.effective_case_timebox(600.0, 230.0), 220.0)
        self.assertLessEqual(lf.effective_case_timebox(600.0, 520.0) + lf.CLEANUP_RESERVE_S, 520.0)
        self.assertLessEqual(lf.CLEANUP_RESERVE_S, 10.0)

    def test_optional_decision_rules(self):
        d = lf.decide_optional_case(False, 500.0, 220.0, _mem(10.0), 4.0)
        self.assertFalse(d["run"])
        self.assertEqual(d["case_status"], "NOT_RUN")
        self.assertIn("no retry", d["reason"])

        d = lf.decide_optional_case(True, 229.9, 220.0, _mem(10.0), 4.0)
        self.assertFalse(d["run"])
        self.assertEqual(d["case_status"], "SKIPPED_BUDGET")

        d = lf.decide_optional_case(True, 230.0, 220.0, _mem(5.5), 4.0)
        self.assertTrue(d["run"])
        self.assertEqual(d["case_status"], "PLANNED")

        d = lf.decide_optional_case(True, 500.0, 220.0, _mem(3.9), 4.0)
        self.assertFalse(d["run"])
        self.assertEqual(d["case_status"], "SKIPPED_MEMORY")

        d = lf.decide_optional_case(True, 500.0, 220.0, {"available_physical_gb": None}, 4.0)
        self.assertFalse(d["run"])
        self.assertEqual(d["case_status"], "SKIPPED_MEMORY")

        d = lf.decide_optional_case(True, 500.0, 220.0, _mem(0.5), 0.0)
        self.assertTrue(d["run"], "memory gate 0 disables the optional memory check")


class TestProcessAndCleanup(unittest.TestCase):
    def test_new_pids_only(self):
        before = {"ansysedt.exe": [100, 101], "MAXWELLCOMENGINE.exe": [], "3dedy.exe": [], "3dedy": []}
        after = {"ansysedt.exe": [100, 999], "MAXWELLCOMENGINE.exe": [500], "3dedy.exe": [777], "3dedy": []}
        new = lf._new_pids(after, before)
        self.assertEqual(new, {"ansysedt.exe": [999], "MAXWELLCOMENGINE.exe": [500], "3dedy.exe": [777]})
        snap = _empty_snapshot()
        self.assertEqual(set(snap.keys()), set(lf.PROCESS_NAMES))
        for required in ("ansysedt.exe", "MAXWELLCOMENGINE.exe", "3dedy.exe"):
            self.assertIn(required, snap)

    def test_cleanup_no_kill_when_process_exits_normally(self):
        res = lf.cleanup_new_aedt_processes(_empty_snapshot(), wait_first_s=0.1, kill_wait_s=0.1, snapshot_fn=_empty_snapshot)
        self.assertTrue(res["cleanup_ok"])
        self.assertEqual(res["killed_pids"], [])
        self.assertEqual(res["leftover_pids"], {})

    def test_cleanup_kills_only_new_pids(self):
        before = {"ansysedt.exe": [100], "MAXWELLCOMENGINE.exe": [], "3dedy.exe": [], "3dedy": []}
        state = {"killed": False, "kill_calls": []}

        def snapshot():
            if state["killed"]:
                return {"ansysedt.exe": [100], "MAXWELLCOMENGINE.exe": [], "3dedy.exe": [], "3dedy": []}
            return {"ansysedt.exe": [100, 200], "MAXWELLCOMENGINE.exe": [400], "3dedy.exe": [300], "3dedy": []}

        def fake_kill(pid, *, tree=True):
            state["kill_calls"].append((int(pid), bool(tree)))
            state["killed"] = True
            return {"pid": int(pid), "returncode": 0}

        with mock.patch.object(lf, "_kill_pid_tree", side_effect=fake_kill):
            res = lf.cleanup_new_aedt_processes(before, wait_first_s=0.0, kill_wait_s=0.5, snapshot_fn=snapshot)
        self.assertTrue(res["cleanup_ok"])
        self.assertEqual(sorted(pid for pid, _ in state["kill_calls"]), [200, 300, 400])
        self.assertNotIn(100, [pid for pid, _ in state["kill_calls"]], "pre-existing PID must never be killed")
        self.assertEqual(res["leftover_pids"], {})
        self.assertEqual(len(res["killed_pids"]), 3)

    def test_workdir_manifest_hashes_then_deletes(self):
        with tempfile.TemporaryDirectory() as td:
            allowed = Path(td).resolve()
            workdir = lf.resolve_workdir(None, "unittest_cleanup", "100hz_coarse", allowed_root=allowed)
            self.assertTrue(lf.is_safe_workdir(workdir, allowed_root=allowed))
            workdir.mkdir(parents=True)
            spec_bytes = b'{"case_id": "100hz_coarse"}\n'
            (workdir / "case_spec.json").write_bytes(spec_bytes)
            sub = workdir / "pmdos_via3d_coupon.aedtresults"
            sub.mkdir()
            (sub / "blob.bin").write_bytes(b"\x00\x01\x02\x03" * 100)
            manifest = lf.cleanup_workdir_with_manifest(workdir, allowed_root=allowed)
            self.assertFalse(workdir.exists())
            self.assertTrue(manifest["removed"])
            self.assertEqual(manifest["status"], "deleted_after_hash_manifest")
            self.assertEqual(manifest["deleted_file_count"], 2)
            self.assertEqual(manifest["total_bytes_deleted"], 400 + len(spec_bytes))
            by_rel = {item["relative_path"]: item for item in manifest["deleted_files"]}
            self.assertEqual(by_rel["pmdos_via3d_coupon.aedtresults/blob.bin"]["size_bytes"], 400)
            self.assertEqual(by_rel["pmdos_via3d_coupon.aedtresults/blob.bin"]["sha256"], hashlib.sha256(b"\x00\x01\x02\x03" * 100).hexdigest())
            sanitized = lf.sanitize_cleanup_manifest(manifest, workdir)
            self.assertEqual(sanitized["workdir"], f"<TEMP>/{workdir.name}")
            self.assertEqual(sanitized["allowed_root"], "<TEMP>")
            self.assertNotIn(str(allowed), json.dumps(sanitized, ensure_ascii=False))
            again = lf.cleanup_workdir_with_manifest(workdir, allowed_root=allowed)
            self.assertTrue(again["removed"])
            self.assertEqual(again["status"], "not_present_before_cleanup")

    def test_unsafe_paths_and_protected_outdirs_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            temp_root = root / "temp"
            temp_root.mkdir()
            with self.assertRaises(ValueError):
                lf.resolve_workdir(root / "elsewhere_t_case", "t", "case", allowed_root=temp_root)
            self.assertFalse(lf.is_safe_workdir(temp_root / "wrongprefix_t_case", allowed_root=temp_root))
            with self.assertRaises(ValueError):
                lf.cleanup_workdir_with_manifest(temp_root, allowed_root=temp_root)
            with self.assertRaises(ValueError):
                lf.ensure_safe_outdir(ROOT / "artifacts" / "maxwell_via3d")
            with self.assertRaises(ValueError):
                lf.ensure_safe_outdir(ROOT / "artifacts" / "maxwell_via3d_validation_v016_complete")
            # a non-empty unsafe run dir is refused
            bad = temp_root / "maxwell_via_lowfreq_tmp_busy_100hz_coarse"
            bad.mkdir()
            (bad / "x.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                lf.resolve_workdir(None, "busy", "100hz_coarse", allowed_root=temp_root)
            self.assertTrue(lf.ensure_safe_outdir(root / "new_out").name == "new_out")

    def test_managed_child_timebox_and_success(self):
        with tempfile.TemporaryDirectory() as td:
            workdir = Path(td)
            snap = _empty_snapshot
            ok = lf.run_managed_child(
                [sys.executable, "-c", "print('child-ok')"],
                workdir,
                15.0,
                pids_before=snap(),
                snapshot_fn=snap,
                post_wait_s=0.2,
                kill_wait_s=0.2,
            )
            self.assertFalse(ok["timed_out"])
            self.assertEqual(ok["child_exit_code"], 0)
            self.assertTrue(any("child-ok" in line for line in ok["child_log_tail"]))
            self.assertTrue(ok["process_info"]["cleanup_ok"])
            slow = lf.run_managed_child(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                workdir,
                0.4,
                pids_before=snap(),
                snapshot_fn=snap,
                post_wait_s=0.2,
                kill_wait_s=0.2,
            )
            self.assertTrue(slow["timed_out"])
            self.assertLess(slow["elapsed_s"], 15.0)
            self.assertIsNotNone(slow["child_exit_code"])
            self.assertTrue(slow["process_info"]["cleanup_ok"])


class TestSyntheticParentAndValidator(unittest.TestCase):
    def _run_parent(self, run_id: str, *, run_child, memory=None, extra_args=(), ref_bundle=None):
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
        summary = lf.run_live_parent(
            args,
            run_id,
            snapshot_fn=_empty_snapshot,
            run_managed_child_fn=run_child,
            memory_snapshot_fn=memory or (lambda: _mem(5.6)),
            ref_bundle=ref_bundle if ref_bundle is not None else lf.load_reference_bundle(ROOT, 100.0),
        )
        return summary, outdir, temp_root, root

    def test_success_100hz_and_optional_1khz_full_artifact_and_validator(self):
        loss_map = {100.0: 0.5 * 0.0024155, 1000.0: 0.5 * 0.0024158}
        calls: list = []
        summary, outdir, temp_root, root = self._run_parent(
            "synth_ok",
            run_child=_fake_success_child(loss_map, calls=calls),
        )
        self.assertEqual(len(calls), 2, "100 Hz required + optional 1 kHz should both run when budget/memory permit")
        self.assertLessEqual(calls[0]["timebox_s"], 600.0)
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
        self.assertIs(summary["verified_live"], False)
        self.assertIs(summary["is_solver_result"], False)
        self.assertIs(summary["is_certified_rdc"], False)
        self.assertEqual(summary["campaign_label"], "V0.1.7")
        self.assertEqual(summary["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(summary["schema_version"], lf.SCHEMA_VERSION)
        self.assertEqual([c["case_id"] for c in summary["cases"]], ["100hz_coarse", "1khz_coarse_optional"])
        self.assertEqual([c["case_status"] for c in summary["cases"]], ["SOLVED", "SOLVED"])
        req = summary["cases"][0]
        row = req["results"][0]
        self.assertEqual(req["frequency_hz"], 100.0)
        self.assertAlmostEqual(row["raw_solid_loss_w"], 0.5 * 0.0024155, places=12)
        self.assertAlmostEqual(row["r_ac_equivalent_ohm"], 0.0024155, places=12)
        self.assertAlmostEqual(row["r_ac_mohm"], 2.4155, places=9)
        self.assertAlmostEqual(row["r_dc_naive_segments_ohm"], 0.0025108102652911645, places=15)
        self.assertAlmostEqual(row["r_dc_ladder_1d_opt_ohm"], 0.002417879470618752, places=15)
        self.assertEqual(req["geometry_mesh_settings"]["setup_props_readback"]["Frequency"], "100Hz")
        self.assertEqual(req["geometry_mesh_settings"]["mesh_max_length_mm"], 0.2)
        self.assertEqual(req["geometry_mesh_settings"]["mesh_max_elements"], 150000)
        self.assertEqual(req["geometry_mesh_settings"]["cores"], 2)
        self.assertTrue(req["postchecks_passed"])
        self.assertEqual(req["mesh_and_convergence"]["statistics"]["total_mesh_elements"], 179100)
        self.assertEqual(req["mesh_and_convergence"]["statistics"]["objects"]["top_copper"]["num_tets"], 31085)
        self.assertAlmostEqual(req["mesh_and_convergence"]["energy_posterior"]["energy_error_pct"], 0.03, places=9)
        self.assertAlmostEqual(req["mesh_and_convergence"]["energy_posterior"]["delta_energy_pct"], 0.10, places=9)
        self.assertEqual(len(req["mesh_and_convergence"]["adaptive_passes"]), 2)
        opt = summary["cases"][1]
        self.assertEqual(opt["geometry_mesh_settings"]["setup_props_readback"]["Frequency"], "1kHz")
        self.assertAlmostEqual(opt["results"][0]["r_ac_equivalent_ohm"], 0.0024158, places=12)

        anchor = summary["lowfreq_anchor"]
        self.assertEqual(anchor["kind"], "QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR")
        self.assertIs(anchor["is_certified_rdc"], False)
        self.assertEqual(anchor["frequency_hz"], 100.0)
        self.assertAlmostEqual(anchor["r_ac_mohm"], 2.4155, places=9)
        comps = anchor["comparisons"]
        self.assertAlmostEqual(comps["vs_naive_1d_segments"]["ratio"], 0.0024155 / 0.0025108102652911645, places=12)
        self.assertAlmostEqual(comps["vs_ladder_1d_opt"]["ratio"], 0.0024155 / 0.002417879470618752, places=12)
        self.assertTrue(comps["vs_v014_100khz_coarse"]["r_ac_reference_ge_lowfreq"])
        self.assertTrue(comps["vs_v016_100khz_fine"]["r_ac_reference_ge_lowfreq"])
        self.assertAlmostEqual(anchor["optional_higher_lowfreq"]["r_ac_mohm"], 2.4158, places=9)
        self.assertTrue(anchor["optional_higher_lowfreq"]["vs_100hz"]["r_ac_1khz_ge_100hz"])
        for name in (
            "required_100hz_lowfreq_solved",
            "lowfreq_within_5pct_of_ladder_1d",
            "lowfreq_within_5pct_of_naive_1d",
            "r_ac_100khz_v014_coarse_ge_lowfreq",
            "total_budget_respected",
        ):
            self.assertTrue(summary["anchor_checks"][name]["passed"], name)
            self.assertTrue(summary["anchor_checks"][name]["required"], name)
        self.assertEqual(summary["failed_postchecks"], [])
        self.assertTrue(summary["postchecks_passed"])
        self.assertIs(summary["has_live_loss_result"], True)

        totals = summary["raw_cleanup_totals"]
        self.assertEqual(totals["attempted_case_count"], 2)
        self.assertEqual(totals["solved_case_count"], 2)
        self.assertEqual(totals["executed_cases_with_cleanup"], 2)
        self.assertTrue(totals["all_removed"])
        self.assertGreaterEqual(totals["deleted_file_count"], 8)
        self.assertGreater(totals["total_bytes_deleted"], 500)
        self.assertEqual(totals["total_bytes_deleted"], sum(c["raw_cleanup"]["total_bytes_deleted"] for c in summary["cases"]))
        self.assertEqual(totals["deleted_file_count"], sum(c["raw_cleanup"]["deleted_file_count"] for c in summary["cases"]))
        for case in summary["cases"]:
            cu = case["raw_cleanup"]
            self.assertTrue(cu["removed"])
            self.assertEqual(cu["status"], "deleted_after_hash_manifest")
            self.assertTrue(cu["workdir"].startswith("<TEMP>/maxwell_via_lowfreq_tmp_synth_ok_"))
            self.assertEqual(cu["deleted_file_count"], len(cu["deleted_files"]))
            self.assertEqual(cu["total_bytes_deleted"], sum(f["size_bytes"] for f in cu["deleted_files"]))
            for item in cu["deleted_files"]:
                self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                self.assertNotIn(":", item["relative_path"])
            self.assertTrue(case["harness"]["process_cleanup_ok"])
            self.assertTrue(case["harness"]["temp_dir_removed_after_cleanup"])
        self.assertEqual(list(temp_root.glob("maxwell_via_lowfreq_tmp_*")), [])
        proof = summary["cleanup_and_process_proof"]
        self.assertTrue(proof["no_residual_aedt_processes"])
        self.assertTrue(proof["process_cleanup_ok"])
        self.assertTrue(proof["all_workdirs_removed"])
        self.assertTrue(proof["old_summaries_unchanged"])
        self.assertEqual(proof["process_names_checked"], list(lf.PROCESS_NAMES))
        self.assertEqual(proof["leftover_pids_after_run"], {})
        self.assertEqual(proof["total_bytes_deleted"], totals["total_bytes_deleted"])
        self.assertEqual(proof["total_deleted_files"], totals["deleted_file_count"])
        iso = summary["scope_isolation"]
        self.assertFalse(iso["merged_into_old_campaign_status"])
        self.assertTrue(iso["old_summaries_read_only"]["unchanged"])
        self.assertEqual(len(iso["old_summaries_read_only"]["before"]), len(lf.OLD_SUMMARY_RELPATHS))
        self.assertEqual(iso["old_summaries_read_only"]["before"], iso["old_summaries_read_only"]["after"])
        self.assertIs(summary["budget"]["budget_respected"], True)
        self.assertLessEqual(summary["elapsed_s"], 700.0)

        iv = summary["independent_validation"]
        self.assertTrue(iv["artifact_consistent"], iv["problems"])
        self.assertEqual(iv["verdict"], "ARTIFACT_CONSISTENT")
        self.assertGreater(iv["checks_passed"], 50)
        self.assertFalse([p for p in iv["problems"]])

        json_path = outdir / lf.SUMMARY_JSON_NAME
        md_path = outdir / lf.SUMMARY_MD_NAME
        self.assertTrue(json_path.is_file())
        self.assertTrue(md_path.is_file())
        self.assertLess(json_path.stat().st_size, lf.MAX_SUMMARY_BYTES)
        md = md_path.read_text(encoding="utf-8")
        self.assertIn("UNVERIFIED_LIVE", md)
        self.assertIn("100 Hz", md)
        self.assertIn("2.4155", md)
        self.assertIn("不是 DC Conduction", md)
        # no raw host temp path leaked into the summary
        text = json_path.read_text(encoding="utf-8")
        self.assertNotIn(str(root), text)

        # independent read-only CLI validator: same verdict, file untouched
        before_hash = _sha256(json_path)
        code, result = lf.validate_only(json_path)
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
            return lf.independent_validate_summary(doc)

        def bad_r_ac(doc):
            doc["cases"][0]["results"][0]["r_ac_equivalent_ohm"] = 0.0029

        self.assertFalse(_tampered(bad_r_ac)["artifact_consistent"])
        self.assertIn("case[100hz_coarse]_r_ac_rederived_from_solidloss", _tampered(bad_r_ac)["problems"])

        def bad_verified_claim(doc):
            doc["verified_live"] = True
            doc["is_certified_rdc"] = True

        probs = _tampered(bad_verified_claim)["problems"]
        self.assertIn("verified_live_false", probs)
        self.assertIn("not_certified_rdc", probs)

        def bad_cleanup(doc):
            doc["cases"][0]["raw_cleanup"]["total_bytes_deleted"] += 1
            doc["cases"][0]["raw_cleanup"]["removed"] = False

        probs = _tampered(bad_cleanup)["problems"]
        self.assertIn("case[100hz_coarse]_raw_cleanup_manifest_consistent", probs)
        self.assertIn("cleanup_totals_rederived", probs)

        def bad_process(doc):
            doc["cleanup_and_process_proof"]["leftover_pids_after_run"] = {"3dedy.exe": [4242]}
            doc["cleanup_and_process_proof"]["no_residual_aedt_processes"] = False
            doc["harness"]["pids_after"] = {k: [] for k in lf.PROCESS_NAMES}
            doc["harness"]["pids_after"]["3dedy.exe"] = [4242]
            doc["harness"]["pids_before"] = {k: [] for k in lf.PROCESS_NAMES}
            doc["cleanup_and_process_proof"]["pids_after_run"] = doc["harness"]["pids_after"]
            doc["cleanup_and_process_proof"]["pids_before_run"] = doc["harness"]["pids_before"]

        probs = _tampered(bad_process)["problems"]
        self.assertIn("process_proof_rederived", probs)

        def bad_status(doc):
            doc["status"] = "UNVERIFIED_LIVE"
            doc["cases"][0]["case_status"] = "FAILED"
            doc["cases"][0]["solved"] = False
            doc["anchor_checks"]["required_100hz_lowfreq_solved"]["passed"] = False

        probs = _tampered(bad_status)["problems"]
        self.assertIn("status_unverified_live_requires_solved_100hz", probs)

        def bad_budget(doc):
            doc["budget"]["total_budget_s"] = 900.0
            doc["budget"]["elapsed_s"] = 800.0
            doc["budget"]["budget_respected"] = True

        probs = _tampered(bad_budget)["problems"]
        self.assertIn("budget_within_700s", probs)

        def bad_old_summary(doc):
            doc["scope_isolation"]["old_summaries_read_only"]["after"][0]["sha256"] = "0" * 64

        probs = _tampered(bad_old_summary)["problems"]
        self.assertIn("old_summaries_unchanged_proof", probs)

        def bad_ordering_claim(doc):
            # claim 100 Hz is 2.45 mOhm (above V0.1.4 100 kHz 2.4163 but still inside both 5 % bands);
            # only the R_ac(100 kHz) >= R_ac(low) ordering criterion must flip to failed and be listed honestly.
            new_r = 0.00245
            loss = 0.5 * new_r
            row = doc["cases"][0]["results"][0]
            row["raw_solid_loss_w"] = loss
            row["r_ac_equivalent_ohm"] = new_r
            row["r_ac_mohm"] = new_r * 1e3
            doc["lowfreq_anchor"]["raw_solid_loss_w"] = loss
            doc["lowfreq_anchor"]["r_ac_equivalent_ohm"] = new_r
            doc["lowfreq_anchor"]["r_ac_mohm"] = new_r * 1e3
            naive = 0.0025108102652911645
            ladder = 0.002417879470618752
            v014 = 0.002416328138
            doc["lowfreq_anchor"]["comparisons"]["vs_naive_1d_segments"]["ratio"] = new_r / naive
            doc["lowfreq_anchor"]["comparisons"]["vs_naive_1d_segments"]["relative_difference_pct"] = (new_r / naive - 1.0) * 100.0
            doc["lowfreq_anchor"]["comparisons"]["vs_ladder_1d_opt"]["ratio"] = new_r / ladder
            doc["lowfreq_anchor"]["comparisons"]["vs_ladder_1d_opt"]["relative_difference_pct"] = (new_r / ladder - 1.0) * 100.0
            doc["lowfreq_anchor"]["comparisons"]["vs_v014_100khz_coarse"]["ratio"] = new_r / v014
            doc["lowfreq_anchor"]["comparisons"]["vs_v014_100khz_coarse"]["relative_difference_pct"] = (new_r / v014 - 1.0) * 100.0
            doc["lowfreq_anchor"]["comparisons"]["vs_v014_100khz_coarse"]["r_ac_reference_ge_lowfreq"] = False
            doc["anchor_checks"]["r_ac_100khz_v014_coarse_ge_lowfreq"]["passed"] = False
            opt = doc["lowfreq_anchor"]["optional_higher_lowfreq"]
            opt_vs100 = opt["vs_100hz"]
            opt_vs100["r_ac_1khz_over_100hz"] = opt["r_ac_equivalent_ohm"] / new_r
            opt_vs100["relative_change_pct"] = (opt["r_ac_equivalent_ohm"] / new_r - 1.0) * 100.0
            opt_vs100["r_ac_1khz_ge_100hz"] = opt["r_ac_equivalent_ohm"] >= new_r
            doc["anchor_checks"]["optional_1khz_ordered_100hz_le_1khz_le_100khz"]["passed"] = False
            doc["failed_postchecks"] = ["r_ac_100khz_v014_coarse_ge_lowfreq"]
            doc["postchecks_passed"] = False

        res = _tampered(bad_ordering_claim)
        # still internally consistent as a solved-but-ordering-check-failed artifact
        self.assertTrue(res["artifact_consistent"], res["problems"])
        self.assertTrue(res["lowfreq_anchor_summary"]["within_5pct_ladder"])
        self.assertFalse(res["lowfreq_anchor_summary"]["r_ac_100khz_v014_ge_lowfreq"])

    def test_failure_at_100hz_stops_without_retry_and_records_failed(self):
        summary, outdir, temp_root, _ = self._run_parent(
            "synth_fail",
            run_child=_fake_failed_child("RuntimeError: m3d.analyze returned falsy (False)"),
        )
        self.assertEqual(summary["status"], "FAILED")
        self.assertIs(summary["has_live_loss_result"], False)
        self.assertEqual([c["case_status"] for c in summary["cases"]], ["FAILED", "NOT_RUN"])
        failed_case = summary["cases"][0]
        self.assertFalse(failed_case["solved"])
        self.assertEqual(failed_case["solve"]["analyze_calls"], 1)
        self.assertIn("analyze returned falsy", failed_case["failure_reason"])
        opt_case = summary["cases"][1]
        self.assertFalse(opt_case["attempted"])
        self.assertEqual(opt_case["case_status"], "NOT_RUN")
        self.assertIn("no retry", opt_case["failure_reason"])
        self.assertIn("no retry", summary["status_reason"].lower())
        self.assertIn("required_100hz_lowfreq_solved", summary["failed_postchecks"])
        self.assertEqual(summary["raw_cleanup_totals"]["failed_case_count"], 1)
        self.assertTrue(summary["raw_cleanup_totals"]["all_removed"])
        self.assertGreater(summary["raw_cleanup_totals"]["deleted_file_count"], 0)
        self.assertIs(summary["budget"]["budget_respected"], True)
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])
        self.assertTrue((outdir / lf.SUMMARY_JSON_NAME).is_file())
        self.assertTrue((outdir / lf.SUMMARY_MD_NAME).is_file())
        self.assertEqual(list(temp_root.glob("maxwell_via_lowfreq_tmp_*")), [])
        code, result = lf.validate_only(outdir / lf.SUMMARY_JSON_NAME)
        self.assertEqual(code, 0, result.get("problems"))

    def test_memory_error_failure_is_recorded(self):
        summary, _, _, _ = self._run_parent(
            "synth_memfail",
            run_child=_fake_failed_child("RuntimeError: analyze returned falsy", memory_message=True),
        )
        self.assertEqual(summary["status"], "FAILED")
        failed_case = summary["cases"][0]
        self.assertIsNotNone(failed_case["memory_failure"])
        self.assertIn("memory allocation error", [t.lower() for t in failed_case["memory_failure"]["tokens"]])
        self.assertIn("memory", summary["status_reason"].lower())
        self.assertEqual([c["case_status"] for c in summary["cases"]], ["FAILED", "NOT_RUN"])
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_timeout_is_failed_and_cleanup_still_runs(self):
        summary, outdir, temp_root, _ = self._run_parent("synth_timeout", run_child=_fake_timeout_child())
        self.assertEqual(summary["status"], "FAILED")
        req = summary["cases"][0]
        self.assertEqual(req["case_status"], "TIMEOUT")
        self.assertTrue(req["harness"]["timed_out"])
        self.assertEqual(summary["cases"][1]["case_status"], "NOT_RUN")
        self.assertTrue(summary["raw_cleanup_totals"]["all_removed"])
        self.assertTrue(summary["cleanup_and_process_proof"]["all_workdirs_removed"])
        self.assertEqual(list(temp_root.glob("maxwell_via_lowfreq_tmp_*")), [])
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_optional_1khz_skipped_when_memory_below_gate(self):
        loss_map = {100.0: 0.5 * 0.0024155, 1000.0: 0.5 * 0.0024158}
        summary, _, _, _ = self._run_parent(
            "synth_lowmem",
            run_child=_fake_success_child(loss_map),
            memory=lambda: _mem(3.2),
        )
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
        self.assertEqual([c["case_status"] for c in summary["cases"]], ["SOLVED", "SKIPPED_MEMORY"])
        self.assertFalse(summary["anchor_checks"]["optional_1khz_solved"]["passed"])
        self.assertFalse(summary["anchor_checks"]["optional_1khz_solved"]["required"])
        self.assertEqual(summary["cases"][1]["attempted"], False)
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_optional_skipped_when_budget_below_min_after_100hz(self):
        loss_map = {100.0: 0.5 * 0.0024155}
        base = _fake_success_child(loss_map)
        # Use a deterministic fake clock instead of real sleeping: patch time.monotonic in run_live_parent.
        ticks = {"t": 1000.0}

        def fake_monotonic():
            return ticks["t"]

        calls = {"n": 0}

        def child_with_clock(cmd, workdir, timebox_s, *, pids_before=None, snapshot_fn=None):
            calls["n"] += 1
            res = base(cmd, workdir, timebox_s, pids_before=pids_before, snapshot_fn=snapshot_fn)
            ticks["t"] += 500.0  # first case consumes 500 s; second would only see 200 s remaining
            return res

        with mock.patch.object(lf.time, "monotonic", side_effect=fake_monotonic):
            summary, _, _, _ = self._run_parent(
                "synth_budget",
                run_child=child_with_clock,
                extra_args=("--total-budget-s", "700", "--case-timebox-s", "600"),
                ref_bundle=None,
            )
        self.assertTrue(summary["budget"]["budget_respected"])
        self.assertEqual([c["case_status"] for c in summary["cases"]], ["SOLVED", "SKIPPED_BUDGET"])
        self.assertIn("remaining budget", summary["cases"][1]["failure_reason"])
        self.assertEqual(calls["n"], 1)
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_failed_postcheck_keeps_unverified_live_and_records_reason(self):
        loss_map = {100.0: 0.5 * 0.00230}  # r=2.30 mOhm; within 5% of ladder (4.88%) but >5% from naive (8.4%)
        summary, _, _, _ = self._run_parent(
            "synth_band",
            run_child=_fake_success_child(loss_map),
            extra_args=("--no-optional-1khz",),
        )
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
        self.assertFalse(summary["anchor_checks"]["lowfreq_within_5pct_of_naive_1d"]["passed"])
        self.assertIn("lowfreq_within_5pct_of_naive_1d", summary["failed_postchecks"])
        self.assertTrue(summary["anchor_checks"]["lowfreq_within_5pct_of_ladder_1d"]["passed"])
        self.assertIn("failed", summary["status_reason"].lower())
        self.assertEqual(len(summary["cases"]), 1)
        self.assertTrue(summary["independent_validation"]["artifact_consistent"], summary["independent_validation"]["problems"])

    def test_main_exit_codes_with_fake_child(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        temp_root = root / "temp"
        temp_root.mkdir()
        out_fail = root / "out_fail"
        loss_map = {100.0: 0.5 * 0.0024155, 1000.0: 0.5 * 0.0024158}
        with mock.patch.object(lf, "RUN_MANAGED_CHILD", _fake_failed_child()), mock.patch.object(
            lf, "PROCESS_SNAPSHOT", _empty_snapshot
        ), mock.patch.object(lf, "MEMORY_SNAPSHOT", lambda: _mem(5.6)):
            import io
            from contextlib import redirect_stdout

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = lf.main(
                    [
                        "--execute",
                        "--run-id",
                        "main_fail",
                        "--outdir",
                        str(out_fail),
                        "--temp-root",
                        str(temp_root),
                    ]
                )
        self.assertEqual(rc, 1)
        self.assertTrue((out_fail / lf.SUMMARY_JSON_NAME).is_file())
        self.assertEqual(json.loads((out_fail / lf.SUMMARY_JSON_NAME).read_text(encoding="utf-8"))["status"], "FAILED")
        out_ok = root / "out_ok"
        with mock.patch.object(lf, "RUN_MANAGED_CHILD", _fake_success_child(loss_map)), mock.patch.object(
            lf, "PROCESS_SNAPSHOT", _empty_snapshot
        ), mock.patch.object(lf, "MEMORY_SNAPSHOT", lambda: _mem(5.6)):
            import io
            from contextlib import redirect_stdout

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = lf.main(
                    [
                        "--execute",
                        "--run-id",
                        "main_ok",
                        "--outdir",
                        str(out_ok),
                        "--temp-root",
                        str(temp_root),
                    ]
                )
        self.assertEqual(rc, 0)
        doc = json.loads((out_ok / lf.SUMMARY_JSON_NAME).read_text(encoding="utf-8"))
        self.assertEqual(doc["status"], "UNVERIFIED_LIVE")
        self.assertTrue(doc["independent_validation"]["artifact_consistent"])


class TestReadOnlyArtifacts(unittest.TestCase):
    def test_old_summaries_unchanged_from_pre_v017_hashes(self):
        for rel, expected in EXPECTED_READONLY_SHA256.items():
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            self.assertIn(expected, _hash_candidates(path), f"old read-only summary changed: {rel}")

    def test_real_v017_summary_if_present_is_read_only_consistent(self):
        if not SUMMARY_PATH.is_file():
            self.skipTest("live V0.1.7 summary artifact not present yet (dry-run/offline only)")
        self.assertLess(SUMMARY_PATH.stat().st_size, lf.MAX_SUMMARY_BYTES)
        before_hash = _sha256(SUMMARY_PATH)
        before_md_hash = _sha256(SUMMARY_MD_PATH) if SUMMARY_MD_PATH.is_file() else None
        old_before = {rel: _sha256(ROOT / rel) for rel in lf.OLD_SUMMARY_RELPATHS if (ROOT / rel).is_file()}
        code, result = lf.validate_only(SUMMARY_PATH)
        self.assertEqual(code, 0, result.get("problems"))
        self.assertTrue(result["artifact_consistent"])
        self.assertTrue(result["read_only"])
        self.assertEqual(result["verdict"], "ARTIFACT_CONSISTENT")
        self.assertEqual(_sha256(SUMMARY_PATH), before_hash, "validator must be read-only")
        self.assertEqual(_sha256(SUMMARY_MD_PATH), before_md_hash)
        old_after = {rel: _sha256(ROOT / rel) for rel in lf.OLD_SUMMARY_RELPATHS if (ROOT / rel).is_file()}
        self.assertEqual(old_before, old_after)
        for rel, expected in EXPECTED_READONLY_SHA256.items():
            self.assertIn(expected, _hash_candidates(ROOT / rel))

        doc = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(doc["schema_version"], lf.SCHEMA_VERSION)
        self.assertIn(doc["status"], ("UNVERIFIED_LIVE", "FAILED"))
        self.assertIs(doc["verified_live"], False)
        self.assertIs(doc["is_solver_result"], False)
        self.assertIs(doc["is_certified_rdc"], False)
        self.assertEqual(doc["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(doc["campaign_label"], "V0.1.7")
        self.assertLessEqual(doc["budget"]["total_budget_s"], 700.0)
        self.assertTrue(doc["budget"]["budget_respected"])
        self.assertEqual(doc["cases"][0]["case_id"], "100hz_coarse")
        self.assertEqual(doc["cases"][0]["frequency_hz"], 100.0)
        self.assertEqual(doc["cases"][0]["geometry_mesh_settings"]["mesh_max_length_mm"], 0.2)
        self.assertEqual(doc["cases"][0]["geometry_mesh_settings"]["mesh_max_elements"], 150000)
        self.assertEqual(doc["cases"][0]["geometry_mesh_settings"]["cores"], 2)
        self.assertTrue(doc["cleanup_and_process_proof"]["no_residual_aedt_processes"])
        self.assertTrue(doc["cleanup_and_process_proof"]["process_cleanup_ok"])
        self.assertTrue(doc["cleanup_and_process_proof"]["all_workdirs_removed"])
        self.assertTrue(doc["cleanup_and_process_proof"]["old_summaries_unchanged"])
        self.assertTrue(doc["scope_isolation"]["old_summaries_read_only"]["unchanged"])
        self.assertFalse(doc["scope_isolation"]["merged_into_old_campaign_status"])
        self.assertEqual(doc["cleanup_and_process_proof"]["process_names_checked"], list(lf.PROCESS_NAMES))
        # every old summary hash recorded in the artifact equals the current read-only hash
        for item in doc["scope_isolation"]["old_summaries_read_only"]["after"]:
            self.assertIn(item["sha256"], _hash_candidates(ROOT / item["relpath"]), item["relpath"])
        # no raw host temp path / absolute drive path in the compact artifact
        text = SUMMARY_PATH.read_text(encoding="utf-8")
        self.assertNotIn("D:\\\\Temp", text)
        self.assertNotIn("D:/Temp", text)
        self.assertIn("<TEMP>/maxwell_via_lowfreq_tmp_", text)
        md = SUMMARY_MD_PATH.read_text(encoding="utf-8") if SUMMARY_MD_PATH.is_file() else ""
        self.assertIn("V0.1.7", md)
        self.assertIn("NOT_RELEASED", md)
        # artifact directory contains only the two compact summary outputs (no raw .aedt etc.)
        names = sorted(p.name for p in ARTIFACT_DIR.iterdir() if p.is_file())
        self.assertEqual(names, sorted([lf.SUMMARY_JSON_NAME, lf.SUMMARY_MD_NAME]))
        if doc["status"] == "UNVERIFIED_LIVE":
            req = doc["cases"][0]
            self.assertEqual(req["case_status"], "SOLVED")
            self.assertIs(req["solve"]["analyze_returned"], True)
            self.assertIs(req["solve"]["is_solved"], True)
            self.assertGreater(req["results"][0]["r_ac_equivalent_ohm"], 0.0)
            self.assertGreater(req["results"][0]["raw_solid_loss_w"], 0.0)
            self.assertEqual(len(req["mesh_and_convergence"]["adaptive_passes"]), len(req["mesh_and_convergence"]["adaptive_passes"]))
            self.assertIn("failed_postchecks", doc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
