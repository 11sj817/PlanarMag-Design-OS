"""Offline tests for scripts/run_maxwell_via_live.py (no AEDT launched).

The live path is never executed here.  Coverage:
* SI config / dry-run payload / live boundary-region override;
* checkpoint tracker + schema validation;
* safe hashed cleanup manifest and safety refusals;
* real wall-clock timebox around a dummy runaway child process;
* summary construction from synthetic raw .sd/profile/mesh-stat fixtures for
  both FAILED and UNVERIFIED_LIVE cases;
* end-to-end parent orchestration failure path with a dummy no-AEDT child;
* read-only checks of the committed compact summary/hashes when present.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_maxwell_via_live.py"
_spec = importlib.util.spec_from_file_location("run_maxwell_via_live_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
live = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = live
_spec.loader.exec_module(live)

from planarmag.solvers.maxwell.via3d_runner import RESULT_FILENAME  # noqa: E402
from planarmag.solvers.maxwell.via3d_runner import Via3DConfig  # noqa: E402

SUMMARY_PATH = ROOT / "artifacts" / "maxwell_via3d" / live.SUMMARY_JSON_NAME
SUMMARY_MD_PATH = ROOT / "artifacts" / "maxwell_via3d" / live.SUMMARY_MD_NAME


def _empty_snapshot():
    return {name: [] for name in live.PROCESS_NAMES}


def _make_args(**overrides):
    argv = ["--execute"]
    overrides = dict(overrides)
    for key, value in overrides.items():
        argv.extend([f"--{key.replace('_', '-')}", str(value)])
    return live.build_parser().parse_args(argv)


def _mesh_stats_text(total=1000, tets=400):
    return (
        "Maxwell 3D Mesh Statistics\n"
        "  Project:           pmdos_via3d_coupon\n"
        "  Design:            via3d_coupon_EC\n"
        "  Solution setup:    Setup_EC_via3d\n\n"
        f"Total number of mesh elements: {total}\n"
        "         |     Num Tets  | Min edge length  | Max edge length  | RMS edge length  |     Min tet vol  |     Max tet vol  |    Mean tet vol  |  Std Devn (vol)  |\n"
        f"top_copper | {tets:>11}  |        0.010  |        0.200  |        0.100  |     1.0e-08  |     1.0e-05  |     1.0e-06  |     1.0e-07  |\n"
        "  Region |          600  |        0.100  |        6.000  |        2.000  |     1.0e-05  |     1.0e-01  |     1.0e-02  |     1.0e-03  |\n"
    )


def _profile_text(passes=3):
    lines = ["Maxwell 3D Solver Profile"]
    for idx in range(1, passes + 1):
        lines.append(f"Name='Pass {idx}'")
        lines.append(f"  I(1, 2, 'Tetrahedra', {1000 * idx}, false)")
    lines.append("Adaptive Passes converged")
    return "\n".join(lines) + "\n"


def _success_runner_result(mesh_text=None, messages=None, post_value=0.0025):
    return {
        "status": "UNVERIFIED_LIVE",
        "execute_requested": True,
        "executed": True,
        "session_opened": True,
        "model_built": True,
        "project_saved": True,
        "project_saved_after_solve": True,
        "solve_executed": True,
        "solve_completed": True,
        "analyze_called": True,
        "analyze_calls": 1,
        "analyze_returned": True,
        "is_solved": True,
        "desktop_released": True,
        "verified_live": False,
        "runtime_solution_type": "AC Magnetic",
        "model_units_readback": "mm",
        "material_conductivity_readback_s_per_m": 58.0e6,
        "united_copper_object": "top_copper",
        "object_names_after_unite": ["top_copper"],
        "object_names_after_region": ["top_copper", "Region"],
        "region": {
            "name": "Region",
            "pad_type": "Absolute Offset",
            "pad_value_mm": [0.0, 0.0, 6.0, 6.0, 6.0, 6.0],
            "bounding_box_mm": [0.0, -7.5, -6.0, 12.0, 7.5, 7.6],
            "bounding_box_error": None,
        },
        "terminal_face_ids": {"top_in": 11, "bottom_out": 12},
        "terminal_props": {
            "I_in": {"Faces": [11], "Current": "1.0A", "Point out of terminal": False},
            "I_out": {"Faces": [12], "Current": "1.0A", "Point out of terminal": True},
        },
        "setup_props_readback": {
            "Frequency": "100kHz",
            "MaximumPasses": 12,
            "MinimumPasses": 1,
            "PercentError": 1.0,
        },
        "aedt_messages": messages
        if messages is not None
        else [
            "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info] Verify conduction path: Conduction path validate success.",
            "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info] Normal completion of simulation on server: Local Machine.",
        ],
        "messages_error": None,
        "pyaedt_version": "1.9.0",
        "aedt_version_id_runtime": "2026.1",
        "aedt_process_id": 12345,
        "profile_entries": [{"key": "Setup_EC_via3d", "status": "Normal Completion"}],
        "mesh_stats_text": mesh_text if mesh_text is not None else _mesh_stats_text(),
        "convergence_text": "Pass 1 5.0\nPass 2 1.5\nPass 3 0.6\n",
        "postprocess": {
            "attempted": True,
            "ok": True,
            "active_category": "AC Magnetic",
            "categories": {
                "AC Magnetic": {"quantities": ["CoreLoss", "SolidLoss"]},
                "EddyCurrent": {"error": "category not available"},
            },
            "available_quantities": ["CoreLoss", "SolidLoss"],
            "loss_expression_candidates": ["CoreLoss", "SolidLoss"],
            "extracted": {
                "SolidLoss": {"x_as_returned": [100000.0], "value_as_returned": [post_value]},
                "CoreLoss": {"x_as_returned": [100000.0], "value_as_returned": [0.0]},
            },
            "errors": [],
        },
        "calls": [{"target": "ansys.aedt.core.Maxwell3d", "kwargs": {}}, {"target": "m3d.analyze", "kwargs": {}}],
        "warnings": [],
        "error": None,
        "error_stage": None,
        "release_error": None,
    }


def _write_raw_sd(workdir: Path, project_name="pmdos_via3d_coupon", design="via3d_coupon_EC"):
    sd_dir = workdir / f"{project_name}.aedtresults" / f"{design}.results"
    sd_dir.mkdir(parents=True, exist_ok=True)
    sd_file = sd_dir / "DV45_SOL8_PD0_V0.sd"
    sd_file.write_text("1  SL(0.0001) DL(0) CL(0)\n100000  SL(0.0025) DL(0) CL(0)\n", encoding="utf-8")
    profile = sd_dir / "DV45_S6_V0.profile"
    profile.write_text(_profile_text(), encoding="utf-8")
    return sd_file, profile


def _checkpoints():
    return [
        {"stage": "parent:spawn_prepared", "at_utc": "2026-12-28T05:00:00+00:00", "elapsed_s": 0.0},
        {"stage": "runner:session_constructed", "at_utc": "2026-12-28T05:00:02+00:00", "elapsed_s": 2.0},
        {"stage": "runner:analyze_started", "at_utc": "2026-12-28T05:00:10+00:00", "elapsed_s": 10.0},
        {"stage": "runner:solve_confirmed", "at_utc": "2026-12-28T05:00:40+00:00", "elapsed_s": 40.0},
        {"stage": "child:runner_returned", "at_utc": "2026-12-28T05:00:45+00:00", "elapsed_s": 45.0},
    ]


def _process_info():
    return {
        "pids_before": {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []},
        "pids_after": {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []},
        "killed_pids": [],
        "leftover_pids": {},
        "cleanup_ok": True,
    }


class TestConfigAndDryRun(unittest.TestCase):
    def test_default_config_and_dry_run_payload(self):
        args = live.build_parser().parse_args([])
        cfg = live.build_config(args)
        self.assertEqual(cfg.solution_type, "EddyCurrent")
        self.assertEqual(cfg.frequencies_hz, (100000.0,))
        self.assertEqual(cfg.via_layout, "2via")
        self.assertAlmostEqual(cfg.via_finished_diameter_m, 0.3e-3, places=15)
        self.assertAlmostEqual(cfg.via_plating_thickness_m, 25e-6, places=15)
        self.assertAlmostEqual(cfg.via_barrel_length_m, 1.6e-3, places=15)
        self.assertAlmostEqual(cfg.mesh_max_length_m, 0.2e-3, places=15)
        self.assertEqual(cfg.live_region_pad_mm(), [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])
        plan = cfg.to_geometry_plan()
        self.assertEqual(plan["boundary_plan"]["region"]["kwargs"]["pad_type"], "Percentage Offset")
        self.assertEqual(plan["boundary_plan"]["region"]["live_kwargs"]["pad_type"], "Absolute Offset")
        self.assertEqual(plan["boundary_plan"]["region"]["live_kwargs"]["pad_value"], [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])

        modules_before = set(sys.modules)
        payload = live.build_dry_run_payload(args, cfg, "test_run")
        self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertEqual(payload["schema_version"], live.DRY_RUN_SCHEMA_VERSION)
        self.assertFalse(payload["executed"])
        self.assertFalse(payload["solve_executed"])
        self.assertFalse(payload["verified_live"])
        self.assertEqual(payload["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(payload["live_region_pad_mm"], [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])
        self.assertEqual(payload["config"], cfg.to_dict())
        self.assertEqual(payload["geometry_plan"], plan)
        new_ansys_modules = sorted(
            name for name in sys.modules if name.startswith("ansys") and name not in modules_before
        )
        self.assertEqual(new_ansys_modules, [])
        json.dumps(payload, allow_nan=False)

    def test_dry_run_cli_is_default_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            before = {p.relative_to(tmp).as_posix() for p in Path(tmp).rglob("*")}
            env = os.environ.copy()
            completed = subprocess.run(
                [sys.executable, str(SCRIPT)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(completed.stdout)
            self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertEqual(payload["live_region_pad_mm"], [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])
            after = {p.relative_to(tmp).as_posix() for p in Path(tmp).rglob("*")}
            self.assertEqual(before, after)

    def test_bad_cli_args_rejected_before_any_aedt(self):
        for argv in (
            ["--timebox-s", "0"],
            ["--timebox-s", "-5"],
            ["--freq-hz", "0"],
            ["--max-passes", "0"],
            ["--mesh-max-length-mm", "0"],
            ["--run-id", "bad id"],
        ):
            with self.subTest(argv=argv):
                with mock.patch("sys.stderr"):
                    with self.assertRaises(SystemExit) as ctx:
                        live.main(argv)
                self.assertEqual(ctx.exception.code, 2)

    def test_workdir_resolution_is_confined_to_allowed_root_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = live.resolve_workdir(None, "run1", allowed_root=root)
            self.assertEqual(good.parent, root.resolve())
            self.assertTrue(good.name.startswith(live.WORKDIR_PREFIX))
            with self.assertRaises(ValueError):
                live.resolve_workdir(root / "other_tmp_run", "run1", allowed_root=root)
            with self.assertRaises(ValueError):
                live.resolve_workdir(root / "nested" / f"{live.WORKDIR_PREFIX}x", "run1", allowed_root=root)
            nonempty = root / f"{live.WORKDIR_PREFIX}busy"
            nonempty.mkdir()
            (nonempty / "keep.txt").write_text("user data", encoding="utf-8")
            with self.assertRaises(ValueError):
                live.resolve_workdir(nonempty, "run1", allowed_root=root)
            self.assertTrue((nonempty / "keep.txt").is_file())


class TestCheckpointAndCleanup(unittest.TestCase):
    def test_checkpoint_tracker_persists_history_and_stage_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            tracker = live.CheckpointTracker(path, "run-x", echo=False)
            tracker.advance("stage_a", details={"n": 1})
            tracker.advance("stage_b", status="DONE", details={"n": 2})
            self.assertTrue(path.is_file())
            on_disk = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["schema_version"], live.CHECKPOINT_SCHEMA_VERSION)
            self.assertEqual(on_disk["stage"], "stage_b")
            self.assertEqual(on_disk["status"], "DONE")
            self.assertEqual([e["stage"] for e in on_disk["history"]], ["stage_a", "stage_b"])

            second = live.CheckpointTracker(path, "run-x", echo=False)
            second.advance("stage_c")
            history, last, raw = live.read_checkpoint_history(path)
            self.assertEqual([e["stage"] for e in history], ["stage_a", "stage_b", "stage_c"])
            self.assertEqual(last, "stage_c")
            self.assertEqual(raw["run_id"], "run-x")

            sample = _checkpoints()
            self.assertEqual(live._stage_duration_s(sample, "runner:analyze_started", "runner:solve_confirmed"), 30.0)
            self.assertIsNone(live._stage_duration_s(sample, "missing", "runner:solve_confirmed"))

            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(live.read_checkpoint_history(path), ([], None, {}))

    def test_safe_cleanup_hashes_every_file_then_deletes_only_allowed_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workdir = root / f"{live.WORKDIR_PREFIX}ok"
            sub = workdir / "nested"
            sub.mkdir(parents=True)
            file_a = workdir / "a.txt"
            file_b = sub / "b.bin"
            file_a.write_bytes(b"alpha")
            file_b.write_bytes(b"\x00\x01beta")
            expected = {
                "a.txt": (5, hashlib.sha256(b"alpha").hexdigest()),
                "nested/b.bin": (6, hashlib.sha256(b"\x00\x01beta").hexdigest()),
            }
            manifest = live.cleanup_workdir_with_manifest(workdir, allowed_root=root)
            self.assertTrue(manifest["removed"])
            self.assertEqual(manifest["status"], "deleted_after_hash_manifest")
            self.assertEqual(manifest["deleted_file_count"], 2)
            self.assertEqual(manifest["total_bytes_deleted"], 11)
            self.assertIn("nested", manifest["deleted_dirs"])
            got = {f["relative_path"]: (f["size_bytes"], f["sha256"]) for f in manifest["deleted_files"]}
            self.assertEqual(got, expected)
            self.assertFalse(workdir.exists())

            # outside allowed root / wrong prefix must be refused and left untouched
            other = Path(tmp) / "other_dir"
            other.mkdir()
            (other / "keep.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(ValueError):
                live.cleanup_workdir_with_manifest(other, allowed_root=root)
            self.assertTrue((other / "keep.txt").is_file())
            wrong = root / "wrong_prefix_tmp"
            wrong.mkdir()
            with self.assertRaises(ValueError):
                live.cleanup_workdir_with_manifest(wrong, allowed_root=root)
            self.assertTrue(wrong.is_dir())


class TestManagedChildTimebox(unittest.TestCase):
    def test_timebox_kills_runaway_dummy_child_and_checkpoints_survive(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / f"{live.WORKDIR_PREFIX}timeout"
            workdir.mkdir()
            code = (
                "import json,pathlib,time;"
                f"p=pathlib.Path(r'{workdir / 'checkpoint.json'}');"
                "p.write_text(json.dumps({'stage':'dummy:running','history':[{'stage':'dummy:running'}]}),encoding='utf-8');"
                "print('dummy child started',flush=True);"
                "time.sleep(30)"
            )
            t0 = time.monotonic()
            result = live.run_managed_child(
                [sys.executable, "-c", code],
                workdir,
                0.8,
                pids_before=_empty_snapshot(),
                snapshot_fn=_empty_snapshot,
                post_wait_s=0.0,
                kill_wait_s=0.0,
                poll_interval_s=0.05,
            )
            elapsed = time.monotonic() - t0
            self.assertTrue(result["timed_out"])
            self.assertLess(elapsed, 25.0)
            # On some platforms a force-killed child has no numeric exit code.
            self.assertTrue(result["child_exit_code"] is None or isinstance(result["child_exit_code"], int))
            self.assertIn("dummy child started", "\n".join(result["child_log_tail"]))
            history, last, _ = live.read_checkpoint_history(workdir / "checkpoint.json")
            self.assertEqual([e["stage"] for e in history], ["dummy:running"])
            self.assertEqual(last, "dummy:running")
            self.assertTrue(result["process_info"]["cleanup_ok"])

    def test_short_child_completes_and_new_pids_are_killed_only_when_still_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / f"{live.WORKDIR_PREFIX}short"
            workdir.mkdir()
            result = live.run_managed_child(
                [sys.executable, "-c", "print('short ok', flush=True)"],
                workdir,
                5.0,
                pids_before=_empty_snapshot(),
                snapshot_fn=_empty_snapshot,
                post_wait_s=0.0,
                kill_wait_s=0.0,
            )
            self.assertFalse(result["timed_out"])
            self.assertEqual(result["child_exit_code"], 0)
            self.assertIn("short ok", "\n".join(result["child_log_tail"]))

            snapshots = iter(
                [
                    {"ansysedt.exe": [111], "MAXWELLCOMENGINE.exe": [222]},
                    {"ansysedt.exe": [111], "MAXWELLCOMENGINE.exe": [222]},
                    {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []},
                    {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": []},
                ]
            )
            killed = []

            def fake_kill(pid, tree=True):
                killed.append(pid)
                return {"pid": pid, "returncode": 0}

            with mock.patch.object(live, "_kill_pid_tree", side_effect=fake_kill):
                cleanup = live.cleanup_new_aedt_processes(
                    _empty_snapshot(),
                    wait_first_s=0.0,
                    kill_wait_s=0.0,
                    snapshot_fn=lambda: next(snapshots),
                )
            self.assertEqual(killed, [111, 222])
            self.assertTrue(cleanup["cleanup_ok"])
            self.assertEqual(cleanup["leftover_pids"], {})
            self.assertEqual(len(cleanup["killed_pids"]), 2)

            # pre-existing PIDs are never treated as ours
            before = {"ansysedt.exe": [999], "MAXWELLCOMENGINE.exe": []}
            self.assertEqual(live._new_pids(before, before), {})


class TestSummaryAndFailurePaths(unittest.TestCase):
    def _build(self, workdir: Path, runner_result, **overrides):
        cfg = Via3DConfig(frequencies_hz=(100000.0,), mesh_max_length_m=0.2e-3, mesh_max_elements=150000, cores=4)
        params = dict(
            workdir=workdir,
            config=cfg,
            run_id="test_run",
            runner_result=runner_result,
            child_status={"ok": True},
            child_exit_code=0,
            timed_out=False,
            timebox_s=900.0,
            checkpoints=_checkpoints(),
            timeout_last_stage=None,
            child_log_tail=["line 1", "line 2"],
            process_info=_process_info(),
            started_at_utc="2026-12-28T05:00:00+00:00",
            finished_at_utc="2026-12-28T05:00:45+00:00",
            elapsed_s=45.0,
        )
        params.update(overrides)
        return live.build_live_summary(**params)

    def _finalize(self, summary: dict, workdir: Path, allowed_root: Path, outdir: Path):
        cleanup = live.cleanup_workdir_with_manifest(workdir, allowed_root=allowed_root)
        summary["raw_cleanup"] = cleanup
        json_path, md_path = live.write_summary_artifacts(summary, outdir)
        return cleanup, json_path, md_path

    def test_failed_attempt_summary_schema_and_log_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            workdir = tmp / f"{live.WORKDIR_PREFIX}fail"
            workdir.mkdir()
            failed = {
                "status": "FAILED",
                "analyze_called": True,
                "analyze_calls": 1,
                "analyze_returned": False,
                "is_solved": None,
                "solve_completed": False,
                "error": "RuntimeError: m3d.analyze returned falsy (False)",
                "error_stage": "analyze",
                "aedt_messages": [
                    "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [error] Illegal external terminal 'I_in': An external terminal must border the edge of the problem region."
                ],
                "calls": [{"target": "m3d.analyze", "kwargs": {}}],
            }
            summary = self._build(workdir, failed)
            self.assertEqual(summary["status"], "FAILED")
            self.assertFalse(summary["verified_live"])
            self.assertIn("m3d.analyze returned falsy", summary["status_reason"])
            self.assertEqual(summary["solve"]["analyze_returned"], False)
            self.assertEqual(summary["results"], [])
            self.assertIn("solve_completed", summary["failed_postchecks"])
            cleanup, json_path, md_path = self._finalize(summary, workdir, tmp, tmp / "artifacts")
            self.assertTrue(cleanup["removed"])
            self.assertLess(json_path.stat().st_size, live.MAX_SUMMARY_BYTES)
            self.assertTrue(md_path.is_file())
            on_disk = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["status"], "FAILED")
            self.assertEqual(live.validate_summary_schema(on_disk), [])
            md = md_path.read_text(encoding="utf-8")
            self.assertIn("失败根因", md)
            self.assertIn("Illegal external terminal", md)

    def test_synthetic_success_computes_r_ac_and_all_core_postchecks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            workdir = tmp / f"{live.WORKDIR_PREFIX}ok"
            workdir.mkdir()
            sd_file, profile_file = _write_raw_sd(workdir)
            sd_sha = hashlib.sha256(sd_file.read_bytes()).hexdigest()
            profile_size = profile_file.stat().st_size
            (workdir / "checkpoint.json").write_text(
                json.dumps({"stage": "child:runner_returned", "history": _checkpoints()}), encoding="utf-8"
            )
            summary = self._build(workdir, _success_runner_result())
            self.assertEqual(summary["status"], "UNVERIFIED_LIVE")
            self.assertFalse(summary["verified_live"])
            self.assertEqual(summary["failed_postchecks"], [])
            self.assertEqual(len(summary["results"]), 1)
            row = summary["results"][0]
            self.assertAlmostEqual(row["raw_solid_loss_w"], 0.0025, places=15)
            self.assertAlmostEqual(row["r_ac_equivalent_ohm"], 0.005, places=15)  # 2*P/I_peak^2
            self.assertAlmostEqual(row["r_ac_over_r_dc_naive"], 0.005 / summary["r_dc_naive_reference"]["r_dc_naive_total_ohm"], places=12)
            self.assertAlmostEqual(summary["solve"]["solve_s"], 30.0, places=6)
            for key in (
                "solve_completed",
                "normal_completion_message",
                "adaptive_mesh_converged",
                "mesh_statistics_captured",
                "raw_loss_points_complete",
                "r_ac_finite_positive",
                "pyaedt_sd_unit_crosscheck",
            ):
                self.assertTrue(summary["postchecks"][key]["passed"], key)
            self.assertEqual(summary["postchecks"]["mesh_statistics_captured"]["total_mesh_elements"], 1000)
            self.assertEqual(summary["postchecks"]["mesh_statistics_captured"]["top_copper_tets"], 400)
            self.assertEqual(len(summary["mesh_and_convergence"]["adaptive_passes"]), 3)
            self.assertTrue(summary["mesh_and_convergence"]["profile_converged_footnote"])
            self.assertEqual(len(summary["raw_extraction"]["raw_points"]), 1)
            self.assertEqual(len(summary["raw_extraction"]["indexed_loss_table_entries"]), 1)
            self.assertTrue(
                (summary["mesh_and_convergence"]["profile_file"] or "").endswith("DV45_S6_V0.profile")
            )

            cleanup, json_path, md_path = self._finalize(summary, workdir, tmp, tmp / "artifacts")
            self.assertTrue(cleanup["removed"])
            self.assertFalse(workdir.exists())
            self.assertGreater(json_path.stat().st_size, 1000)
            self.assertLess(json_path.stat().st_size, live.MAX_SUMMARY_BYTES)
            on_disk = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(live.validate_summary_schema(on_disk), [])
            manifest = {f["relative_path"]: f for f in on_disk["raw_cleanup"]["deleted_files"]}
            self.assertEqual(manifest[sd_file.relative_to(workdir).as_posix()]["sha256"], sd_sha)
            self.assertEqual(manifest[profile_file.relative_to(workdir).as_posix()]["size_bytes"], profile_size)
            self.assertEqual(
                on_disk["raw_cleanup"]["total_bytes_deleted"],
                sum(f["size_bytes"] for f in on_disk["raw_cleanup"]["deleted_files"]),
            )
            md = md_path.read_text(encoding="utf-8")
            self.assertIn("UNVERIFIED_LIVE", md)
            self.assertIn("0.005", md)
            self.assertIn("NOT_RELEASED", md)

    def test_solver_error_message_or_engine_error_forces_failed_even_with_is_solved_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            workdir = tmp / f"{live.WORKDIR_PREFIX}bad"
            workdir.mkdir()
            _write_raw_sd(workdir)
            bad = _success_runner_result(
                messages=[
                    "Normal completion of simulation on server: Local Machine.",
                    "Project: pmdos_via3d_coupon, Design: via3d_coupon_EC, [error] Engine Detected Error",
                ]
            )
            summary = self._build(workdir, bad)
            self.assertEqual(summary["status"], "FAILED")
            self.assertIn("solver error", summary["status_reason"])
            self.assertFalse(summary["postchecks"]["normal_completion_message"]["passed"])

            bad2 = _success_runner_result(messages=["Adaptive Passes did not converge based on specified criteria."])
            summary2 = self._build(workdir, bad2)
            # A real solve with finite raw loss but non-converged adaptive mesh stays UNVERIFIED_LIVE
            # (same wording as the archived coarse block probe) while failing required post-checks.
            self.assertEqual(summary2["status"], "UNVERIFIED_LIVE")
            self.assertIn("adaptive_mesh_converged", summary2["failed_postchecks"])
            self.assertTrue(summary2["mesh_and_convergence"]["adaptive_converged_warning_present"])
            self.assertFalse(summary2["postchecks"]["adaptive_mesh_converged"]["passed"])

    def test_timebox_failure_without_runner_result_still_reports_failed_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            workdir = tmp / f"{live.WORKDIR_PREFIX}timeout"
            workdir.mkdir()
            (workdir / "partial.tmp").write_text("partial", encoding="utf-8")
            summary = self._build(
                workdir,
                None,
                timed_out=True,
                child_exit_code=None,
                timeout_last_stage="runner:analyze_started",
                elapsed_s=900.5,
            )
            self.assertEqual(summary["status"], "FAILED")
            self.assertIn("Timebox", summary["status_reason"])
            self.assertIn("runner:analyze_started", summary["status_reason"])
            self.assertTrue(summary["timed_out"])
            cleanup, json_path, _ = self._finalize(summary, workdir, tmp, tmp / "artifacts")
            self.assertTrue(cleanup["removed"])
            self.assertEqual(cleanup["deleted_file_count"], 1)
            self.assertLess(json_path.stat().st_size, live.MAX_SUMMARY_BYTES)
            on_disk = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(live.validate_summary_schema(on_disk), [])

    def test_parent_orchestration_failure_path_with_dummy_no_aedt_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            allowed_root = tmp / "temp_root"
            allowed_root.mkdir()
            outdir = tmp / "artifacts"
            args = live.build_parser().parse_args(
                ["--execute", "--timebox-s", "30", "--outdir", str(outdir), "--run-id", "dummy_fail"]
            )
            cfg = live.build_config(args)
            worker_code = (
                "import json,pathlib,sys;"
                "wd=pathlib.Path(sys.argv[1]);"
                "print('dummy no-aedt child ran',flush=True);"
                "(wd/'checkpoint.json').write_text(json.dumps({'stage':'dummy:failed','history':[{'stage':'dummy:failed'}]}),encoding='utf-8');"
                "(wd/'maxwell_via3d_result.json').write_text(json.dumps({"
                "'status':'FAILED','analyze_called':False,'analyze_calls':0,'analyze_returned':None,"
                "'is_solved':None,'solve_completed':False,'error':'RuntimeError: dummy child failure',"
                "'error_stage':'construct','aedt_messages':[],'calls':[]}),encoding='utf-8')"
            )

            def fake_build_child_command(_args, workdir, _run_id):
                return [sys.executable, "-c", worker_code, str(workdir)]

            with mock.patch.object(live, "build_child_command", side_effect=fake_build_child_command):
                summary = live.run_live_parent(
                    args, cfg, "dummy_fail", allowed_root=allowed_root, snapshot_fn=_empty_snapshot
                )
            self.assertEqual(summary["status"], "FAILED")
            self.assertIn("dummy child failure", summary["status_reason"])
            self.assertTrue(summary["raw_cleanup"]["removed"])
            self.assertFalse(Path(summary["raw_cleanup"]["workdir"]).exists())
            self.assertEqual(summary["raw_cleanup"]["allowed_root"], str(allowed_root.resolve()))
            self.assertGreaterEqual(summary["raw_cleanup"]["deleted_file_count"], 3)  # checkpoint, log, runner result
            json_path = outdir / live.SUMMARY_JSON_NAME
            md_path = outdir / live.SUMMARY_MD_NAME
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            self.assertLess(json_path.stat().st_size, live.MAX_SUMMARY_BYTES)
            on_disk = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(live.validate_summary_schema(on_disk), [])
            # workdir was removed; nothing left in allowed root
            self.assertEqual(list(allowed_root.iterdir()), [])
            # cleanup manifest matches logs/results that existed before deletion
            rels = {f["relative_path"] for f in on_disk["raw_cleanup"]["deleted_files"]}
            self.assertIn("checkpoint.json", rels)
            self.assertIn("live_child.log", rels)
            self.assertIn(RESULT_FILENAME, rels)


class TestCommittedLiveSummaryReadOnly(unittest.TestCase):
    """If the real live run has been archived, verify only the small JSON and hashes."""

    def test_committed_summary_is_compact_schema_valid_and_cleaned(self):
        if not SUMMARY_PATH.is_file():
            self.skipTest("artifacts/maxwell_via3d/via3d_live_summary.json not present yet")
        size = SUMMARY_PATH.stat().st_size
        self.assertLess(size, live.MAX_SUMMARY_BYTES)
        summary = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(live.validate_summary_schema(summary), [])
        self.assertTrue(SUMMARY_MD_PATH.is_file())
        self.assertLess(SUMMARY_MD_PATH.stat().st_size, live.MAX_SUMMARY_BYTES)
        cleanup = summary["raw_cleanup"]
        self.assertTrue(cleanup["removed"])
        self.assertEqual(cleanup["status"], "deleted_after_hash_manifest")
        self.assertFalse(Path(cleanup["workdir"]).exists())
        files = cleanup["deleted_files"]
        self.assertEqual(cleanup["deleted_file_count"], len(files))
        self.assertEqual(cleanup["total_bytes_deleted"], sum(int(f["size_bytes"]) for f in files))
        for item in files:
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreaterEqual(item["size_bytes"], 0)
            self.assertNotIn("\\", item["relative_path"])
        art_dir = SUMMARY_PATH.parent
        self.assertEqual(list(art_dir.rglob("*.aedt")), [])
        self.assertEqual(list(art_dir.rglob("*.aedtresults")), [])
        self.assertFalse(any(p.is_dir() and p.name.endswith(".aedtresults") for p in art_dir.iterdir()))
        if summary["status"] == "UNVERIFIED_LIVE":
            self.assertTrue(summary["solve"]["is_solved"])
            self.assertTrue(summary["solve"]["analyze_returned"])
            self.assertFalse(summary["verified_live"])
            self.assertNotEqual(summary["status"], "VERIFIED_LIVE")
            self.assertTrue(summary["results"])
            for row in summary["results"]:
                expected_r = 2.0 * row["raw_solid_loss_w"] / (row["amplitude_a"] ** 2)
                self.assertAlmostEqual(row["r_ac_equivalent_ohm"], expected_r, places=12)
                self.assertGreater(row["raw_solid_loss_w"], 0.0)
            self.assertTrue(summary["postchecks"]["solve_completed"]["passed"])
            self.assertTrue(summary["postchecks"]["raw_loss_points_complete"]["passed"])
            self.assertTrue(summary["harness"]["process_cleanup_ok"])
            self.assertEqual(summary["harness"]["leftover_pids"], {})


if __name__ == "__main__":
    unittest.main()
