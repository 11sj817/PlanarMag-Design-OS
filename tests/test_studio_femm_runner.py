"""Offline tests for the Studio V1 FEMM 2-D automation entry (femm_runner).

All tests are fully offline: no real FEMM/pyfemm call is made, no ADC/COM
session is opened, no solver process is started/stopped and no network is
used.  Live paths are exercised only through mocked ``FemmSession`` and
patched adapter/probe functions operating on temporary directories.  Hardware
remains NOT_RELEASED.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity  # noqa: E402
from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.femm import ac_probe as femm_ac_probe  # noqa: E402
from planarmag.solvers.femm import adapter as femm_adapter  # noqa: E402
from planarmag.solvers.femm import coupled as femm_coupled  # noqa: E402
from planarmag.studio import femm_runner as fr  # noqa: E402

DEMO_PROJECT_PATH = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"


def _load_demo_project() -> dict:
    return json.loads(DEMO_PROJECT_PATH.read_text(encoding="utf-8"))


def _strict_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False)


def _fake_preflight_ok() -> dict:
    return {
        "schema_version": fr.PREFLIGHT_SCHEMA,
        "hardware": fr.HARDWARE,
        "ok": True,
        "status": "OK",
        "checks": [{"name": "pyfemm_importable", "status": "PASS", "detail": "mock ok", "required": True}],
        "diagnostics": ["mock preflight ok"],
    }


def _fake_preflight_blocked() -> dict:
    return {
        "schema_version": fr.PREFLIGHT_SCHEMA,
        "hardware": fr.HARDWARE,
        "ok": False,
        "status": "BLOCKED",
        "checks": [
            {"name": "pyfemm_importable", "status": "FAIL", "detail": "mock pyfemm missing", "required": True},
            {"name": "femm_executable", "status": "FAIL", "detail": "mock femm.exe missing", "required": True},
        ],
        "diagnostics": ["mock preflight blocked: pyfemm missing"],
    }


class _FakeSession:
    """Deterministic in-process stand-in for adapter.FemmSession (never opens FEMM)."""

    instances: list["_FakeSession"] = []

    def __init__(self) -> None:
        self.entered = False
        self.exited = False
        self.exit_calls = 0
        type(self).instances.append(self)

    def __enter__(self) -> "_FakeSession":
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.exited = True
        self.exit_calls += 1
        return False


class _FailingEnterSession(_FakeSession):
    def __enter__(self) -> "_FailingEnterSession":
        raise RuntimeError("mock COM dispatch failed before any solve")


def _fake_dc_result(coupon, n_vias: int | None = None) -> dict:
    n = n_vias if n_vias is not None else coupon.n_rows * coupon.n_cols
    i_total = float(coupon.total_current_a)
    r_sheet = 1.0e-4
    r_barrel = 5.0e-5
    r_total = r_sheet + r_barrel
    return {
        "status": "PASSED",
        "converged": True,
        "solver": "FEMM current-flow (csolv) 2-D planar",
        "solver_version": "FEMM 4.2 test / pyfemm mock 0.1.4",
        "physics": "DC conduction (f=0 Hz); mock",
        "tier": "L2_FEMM_2D",
        "problem_info": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "mesh": {"reported_nodes": 1234, "reported_elements": 2345},
        "metrics": {
            "p_sheet_w": r_sheet * i_total * i_total,
            "i_total_a": i_total,
            "i_in_a": i_total,
            "i_in_residual_rel": 1e-8,
            "kcl_via_residual_rel": 2e-8,
            "sum_via_current_a": i_total,
            "sharing_factor": 1.05,
            "r_sheet_eff_ohm": r_sheet,
            "r_barrel_eff_ohm": r_barrel,
            "r_total_eff_ohm": r_total,
            "geometry_factor_total": 1.2,
            "geometry_factor_sheet": 1.1,
            "via_current_max_over_mean": 1.04,
            "via_current_min_over_mean": 0.96,
            "elapsed_s": 0.01,
        },
        "via_currents_a": [i_total / n] * n,
    }


def _fake_dc_solver_factory(raw_files: bool = True, fail: bool = False, sleep_s: float = 0.0):
    calls: list[dict] = []

    def fake_solve(coupon, out_dir, *, session=None, write_artifacts=True):
        calls.append({"coupon": coupon, "out_dir": Path(out_dir), "session": session, "write_artifacts": write_artifacts})
        out = Path(out_dir)
        if raw_files:
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{fr._safe_slug(coupon.coupon_id)}.fec").write_bytes(b"fake fec ascii content\n")
            (out / f"{fr._safe_slug(coupon.coupon_id)}.anc").write_bytes(b"fake anc solution content " * 20)
        if sleep_s:
            time.sleep(sleep_s)
        if fail:
            if raw_files:
                (out / "partial_failure.log").write_text("partial raw before failure", encoding="ascii")
            raise RuntimeError("mock FEMM solver exploded")
        return _fake_dc_result(coupon)

    fake_solve.calls = calls  # type: ignore[attr-defined]
    return fake_solve


def _fake_ac_single_factory(mode: str = "ok", raw_files: bool = True):
    calls: list[dict] = []

    def fake_simulate(spec, frequency_hz, work_dir, *, session=None, case_id=None, mesh_copper_m=None):
        calls.append({"spec": spec, "frequency_hz": frequency_hz, "work_dir": Path(work_dir), "case_id": case_id, "mesh_copper_m": mesh_copper_m})
        work = Path(work_dir)
        if raw_files:
            work.mkdir(parents=True, exist_ok=True)
            (work / f"{case_id}.fem").write_text("fake fem data", encoding="ascii")
            (work / f"{case_id}.ans").write_text("fake ans data " * 30, encoding="ascii")
        if mode == "readout_error":
            raise femm_ac_probe.FemmAcProbeError("readout", "mock incomplete readout", str(case_id))
        if mode == "raise":
            raise RuntimeError("mock AC FEMM failure")
        rdc = spec.r_dc_analytic_ohm
        ratio = 2.5 if mode != "gating_failure" else 0.5
        r_ac = rdc * ratio
        x_eq = rdc * 0.8
        p_loss = 0.5 * r_ac * spec.current_peak_a ** 2
        power_rel = 1e-7 if mode != "gating_failure" else 0.2
        return {
            "case_id": case_id,
            "frequency_hz": float(frequency_hz),
            "mesh_copper_mm": float(mesh_copper_m) * 1e3,
            "mesh_air_mm": spec.mesh_air_m * 1e3,
            "depth_mm": spec.depth_m * 1e3,
            "femm_problem_info": [0.0, 1.0, 2.0],
            "mesh": {"nodes": 321, "elements": 654},
            "circuit_excitation": {"circuit_name": spec.circuit_name, "turns": 1, "prescribed_current_peak_a": spec.current_peak_a},
            "circuit": {"current": {"re": spec.current_peak_a, "im": 0.0}, "voltage": {"re": r_ac * spec.current_peak_a, "im": x_eq * spec.current_peak_a}, "flux_linkage": {"re": 1e-7, "im": 0.0}},
            "impedance": {
                "re_ohm": r_ac,
                "im_ohm": x_eq,
                "magnitude_ohm": math.hypot(r_ac, x_eq),
                "phase_deg": math.degrees(math.atan2(x_eq, r_ac)),
                "equivalent_inductance_from_X_h": float(x_eq / (2 * math.pi * float(frequency_hz))),
                "equivalent_inductance_from_flux_h": 1e-7,
            },
            "losses": {
                "resistive_loss_block_integral_w": p_loss,
                "total_loss_block_integral_w": p_loss,
                "magnetic_energy_block_integral_j": 1.5e-9,
                "expected_power_from_circuit_w": p_loss,
                "power_basis": "mock",
            },
            "checks": {"current_residual_rel": 1e-7, "power_identity_rel": power_rel},
            "raw_files": {"fem": f"{case_id}.fem", "ans": f"{case_id}.ans"},
            "timings_s": {"setup": 0.01, "solve": 0.1, "total": 0.11},
        }

    fake_simulate.calls = calls  # type: ignore[attr-defined]
    return fake_simulate


class _FakeMultilayerConfig:
    def __init__(self, **kwargs) -> None:
        self.kwargs = dict(kwargs)


class _FakeMultilayerModule:
    MultilayerScanConfig = _FakeMultilayerConfig

    def __init__(self, passed: bool = True, readout_failure: bool = False) -> None:
        self.passed = passed
        self.readout_failure = readout_failure
        self.calls: list[dict] = []

    def simulate_multilayer_case(self, cfg, entry, work_dir, *, session=None):
        self.calls.append({"cfg": cfg, "entry": dict(entry), "work_dir": Path(work_dir), "session": session})
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)
        (work / f"{entry['case_id']}.fem").write_text("fake multilayer fem", encoding="ascii")
        (work / f"{entry['case_id']}.ans").write_text("fake multilayer ans " * 20, encoding="ascii")
        return {
            "case_id": entry["case_id"],
            "frequency_hz": entry["frequency_hz"],
            "femm_problem_info": [4.0, 5.0, 6.0],
            "mesh": {"nodes": 500, "elements": 900},
            "layers": [
                {"layer_index": k + 1, "magnetic_energy_j": 1.0e-8 * (k + 1), "block_resistive_loss_w": 1.0e-4}
                for k in range(4)
            ],
            "circuits": [],
            "raw_files": {},
            "timings_s": {"setup": 0.02, "solve": 0.2, "total": 0.22},
        }

    def build_case_record(self, entry, rec, cfg, dowell=None):
        if self.readout_failure:
            raise RuntimeError("mock build_case_record readout crash")
        passed = self.passed
        return {
            "case_id": entry["case_id"],
            "topology": entry["topology"],
            "mesh": {"nodes": 500, "elements": 900},
            "totals": {
                "r_ac_total_series_equiv_ohm": 0.002,
                "r_dc_total_series_equiv_ohm": 0.0011,
                "p_total_block_loss_w": 0.0005,
                "p_total_terminal_w": 0.0005,
                "q_total_terminal_var": 0.0001,
                "f_r_total": 1.818,
            },
            "layers": [
                {
                    "layer_index": k + 1,
                    "circuit_name": f"L{k + 1}",
                    "y_center_mm": -0.85 + 0.55 * k,
                    "current_set_peak_a": 0.5 if k < 2 else -0.5,
                    "block_resistive_loss_w": 1.25e-4,
                    "r_ac_from_loss_ohm": 0.001,
                    "f_r_from_loss": 1.6 if passed else 0.8,
                }
                for k in range(4)
            ],
            "checks": {
                "finite": True,
                "current_ok": True,
                "net_ampturn_ok": True,
                "block_current_ok": True,
                "net_block_current_ok": True,
                "power_identity_total_ok": True,
                "per_layer_nonnegative_ok": True,
                "f_r_ge_one_ok": bool(passed),
                "passed": bool(passed),
                "kcl_limit": 1e-5,
                "block_kcl_limit": 1e-5,
                "power_limit": 1e-5,
                "fr_ge_one_tol": 1e-6,
            },
            "raw_files": [],
            "timings_s": {"setup": 0.02, "solve": 0.2, "total": 0.22},
        }


class _BaseFemmTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="t10_femm_runner_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        _FakeSession.instances.clear()

    def _patch_live_common(self, preflight: dict | None = None, session_cls=_FakeSession) -> Path:
        p1 = mock.patch.object(fr, "preflight_femm", return_value=dict(preflight or _fake_preflight_ok()))
        p1.start()
        self.addCleanup(p1.stop)
        lock_path = self.tmp / "locks" / "femm.lock"
        p2 = mock.patch.object(femm_adapter._FemmFileLock, "path", lock_path)
        p2.start()
        self.addCleanup(p2.stop)
        p3 = mock.patch.object(femm_adapter, "FemmSession", session_cls)
        p3.start()
        self.addCleanup(p3.stop)
        return lock_path

    def _temp_root(self) -> Path:
        return self.tmp / "temp_root"


# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------
class PreflightTests(_BaseFemmTest):
    def test_preflight_real_readonly_structure(self) -> None:
        temp_root = self._temp_root()
        pf = fr.preflight_femm(temp_root=temp_root)
        _strict_json(pf)
        for key in ("ok", "status", "checks", "diagnostics", "environment", "hardware", "schema_version"):
            self.assertIn(key, pf)
        self.assertEqual(pf["hardware"], "NOT_RELEASED")
        self.assertIn(pf["status"], ("OK", "BLOCKED"))
        self.assertEqual(pf["ok"], pf["status"] == "OK")
        names = {c["name"] for c in pf["checks"]}
        for required_name in (
            "pyfemm_importable",
            "femm_executable",
            "lock_path_writable",
            "femm_lock_state",
            "staging_root_ascii_writable",
            "memory_available",
            "disk_temp_free",
            "disk_project_free",
            "femm_processes",
            "recent_results",
        ):
            self.assertIn(required_name, names)
        for check in pf["checks"]:
            self.assertIn(check["status"], ("PASS", "WARN", "FAIL"))
            self.assertIsInstance(check["required"], bool)
            self.assertIsInstance(check["detail"], str)
        self.assertTrue(pf["diagnostics"])
        # Read-only: preflight must not create the temp root, lock files or FEMM result directories.
        self.assertFalse(temp_root.exists())
        self.assertFalse((temp_root / "femm.lock").exists())
        env = pf["environment"]
        self.assertIn("pyfemm", env)
        self.assertIn("femm_executable", env)
        self.assertIn("lock", env)
        self.assertIn("memory", env)
        self.assertIn("disk", env)
        self.assertIn("processes", env)
        self.assertIn("recent_results", env)

    def test_preflight_missing_pyfemm_returns_blocked_not_crash(self) -> None:
        lock_path = self.tmp / "locks" / "femm.lock"
        fake_pf = {
            "distribution": "pyfemm",
            "import_name": "femm",
            "importable": False,
            "module_origin": None,
            "version": None,
            "find_spec_error": None,
            "win32com_importable": True,
            "method": "mock",
        }
        with mock.patch.object(fr, "_probe_pyfemm", return_value=fake_pf), mock.patch.object(
            fr, "_find_femm_executable", return_value={"found": True, "paths": [sys.executable], "path": sys.executable}
        ), mock.patch.object(fr, "_adapter_lock_path", return_value=lock_path):
            pf = fr.preflight_femm(temp_root=self._temp_root())
        _strict_json(pf)
        self.assertFalse(pf["ok"])
        self.assertEqual(pf["status"], "BLOCKED")
        check = next(c for c in pf["checks"] if c["name"] == "pyfemm_importable")
        self.assertEqual(check["status"], "FAIL")
        self.assertTrue(check["required"])
        self.assertTrue(any("pyfemm" in d for d in pf["diagnostics"]))

    def test_preflight_stale_lock_blocks_and_live_lock_warns(self) -> None:
        lock_path = self.tmp / "locks" / "femm.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fake_pf = {
            "distribution": "pyfemm",
            "import_name": "femm",
            "importable": True,
            "module_origin": "mock_femm.py",
            "version": "0.1.4",
            "find_spec_error": None,
            "win32com_importable": True,
            "method": "mock",
        }
        lock_path.write_text("pid=99999999 acquired_unix=0\n", encoding="ascii")
        with mock.patch.object(fr, "_probe_pyfemm", return_value=fake_pf), mock.patch.object(
            fr, "_find_femm_executable", return_value={"found": True, "paths": [sys.executable], "path": sys.executable}
        ), mock.patch.object(fr, "_adapter_lock_path", return_value=lock_path):
            stale = fr.preflight_femm(temp_root=self._temp_root())
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["status"], "BLOCKED")
        state = next(c for c in stale["checks"] if c["name"] == "femm_lock_state")
        self.assertEqual(state["status"], "FAIL")
        self.assertTrue(stale["environment"]["lock"]["stale"])
        # Lock file is untouched by preflight (never deleted/modified).
        self.assertTrue(lock_path.exists())
        # Live holder pid -> WARN, not gating by itself.
        lock_path.write_text(f"pid={os.getpid()} acquired_unix=0\n", encoding="ascii")
        with mock.patch.object(fr, "_probe_pyfemm", return_value=fake_pf), mock.patch.object(
            fr, "_find_femm_executable", return_value={"found": True, "paths": [sys.executable], "path": sys.executable}
        ), mock.patch.object(fr, "_adapter_lock_path", return_value=lock_path):
            held = fr.preflight_femm(temp_root=self._temp_root())
        state2 = next(c for c in held["checks"] if c["name"] == "femm_lock_state")
        self.assertEqual(state2["status"], "WARN")
        self.assertTrue(held["environment"]["lock"]["holder_alive"])
        self.assertTrue(any("femm.lock" in d or "共享锁" in d for d in held["diagnostics"]))

    def test_preflight_low_memory_blocked(self) -> None:
        lock_path = self.tmp / "locks" / "femm.lock"
        fake_pf = {
            "distribution": "pyfemm",
            "import_name": "femm",
            "importable": True,
            "module_origin": "mock_femm.py",
            "version": "0.1.4",
            "find_spec_error": None,
            "win32com_importable": True,
            "method": "mock",
        }
        low_mem = {
            "ok": True,
            "available_bytes": int(0.1 * 1024 ** 3),
            "total_bytes": int(16 * 1024 ** 3),
            "available_gb": 0.1,
            "total_gb": 16.0,
            "source": "mock",
            "error": None,
        }
        with mock.patch.object(fr, "_probe_pyfemm", return_value=fake_pf), mock.patch.object(
            fr, "_find_femm_executable", return_value={"found": True, "paths": [sys.executable], "path": sys.executable}
        ), mock.patch.object(fr, "_adapter_lock_path", return_value=lock_path), mock.patch.object(
            fr._studio_environment, "_memory_info", return_value=low_mem
        ):
            pf = fr.preflight_femm(temp_root=self._temp_root())
        self.assertFalse(pf["ok"])
        self.assertEqual(pf["status"], "BLOCKED")
        mem = next(c for c in pf["checks"] if c["name"] == "memory_available")
        self.assertEqual(mem["status"], "FAIL")
        self.assertTrue(any("内存" in d for d in pf["diagnostics"]))


# ---------------------------------------------------------------------------
# Existing evidence catalog
# ---------------------------------------------------------------------------
class CatalogTests(_BaseFemmTest):
    def test_catalog_real_evidence_summary(self) -> None:
        cat = fr.catalog_existing_evidence()
        _strict_json(cat)
        self.assertTrue(cat["read_only"])
        self.assertTrue(cat["ok"])
        self.assertEqual(cat["status"], "OK")
        self.assertEqual(cat["hardware"], "NOT_RELEASED")
        summary = cat["summary"]
        self.assertEqual(summary["l2_dc_fixed0v"]["db_runs"], 58)
        self.assertEqual(summary["l2_dc_fixed0v"]["db_passed"], 58)
        self.assertEqual(summary["l2_dc_fixed0v"]["artifact_coupon_json"], 58)
        self.assertEqual(summary["dc_coupled"]["n20_layouts_total"], 12)
        self.assertEqual(summary["dc_coupled"]["n20_layouts_verified"], 12)
        self.assertEqual(summary["dc_coupled"]["n20_status"], "VERIFIED")
        ac = summary["ac_research"]
        self.assertEqual(ac["studies"], 13)
        self.assertEqual(ac["manifest_research_records"], 137)
        self.assertEqual(ac["base_probe_cases"], 4)
        self.assertGreater(ac["raw_case_entries"], 0)
        ids = {s["id"] for s in cat["sources"]}
        for expected_id in (
            "l2_dc_fixed0v",
            "n20_coupled_full",
            "n20_mesh_sensitivity",
            "ac_magnetics_probe",
            "foil_scan_v014",
            "multilayer_scan_v015",
            "ac_coupled_research_v018_manifest",
        ):
            self.assertIn(expected_id, ids)
        # Every declared source path exists relative to the repo root (catalog is read-only).
        for src in cat["sources"]:
            for f in src.get("files", []):
                if f.get("path") and f.get("exists"):
                    self.assertTrue((ROOT / f["path"]).is_file(), f["path"])
        self.assertTrue(cat["non_mixing_rules"])
        self.assertTrue(any("never" in r.lower() or "不" in r for r in cat["non_mixing_rules"]))
        # L2 DC source explicitly warns not to mix with coupled/AC.
        l2 = next(s for s in cat["sources"] if s["id"] == "l2_dc_fixed0v")
        self.assertEqual(l2["tier"], "L2_FEMM_2D")
        self.assertTrue(any("never" in x.lower() or "mix" in x.lower() for x in l2["caveats"]))

    def test_catalog_missing_root_returns_partial_without_raising(self) -> None:
        empty = self.tmp / "empty_root"
        empty.mkdir()
        cat = fr.catalog_existing_evidence(root=empty)
        _strict_json(cat)
        self.assertFalse(cat["ok"])
        self.assertIn(cat["status"], ("PARTIAL", "MISSING"))
        self.assertEqual(cat["summary"]["l2_dc_fixed0v"]["db_runs"], 0)
        self.assertTrue(cat["warnings"])
        self.assertEqual(cat["non_mixing_rules"] != [], True)


# ---------------------------------------------------------------------------
# Case generation
# ---------------------------------------------------------------------------
class CaseGenerationTests(_BaseFemmTest):
    def test_demo_project_default_cases(self) -> None:
        project = _load_demo_project()
        cases = fr.list_femm_cases(project)
        _strict_json(cases)
        self.assertEqual(len(cases), 3)
        by_type = {c["case_type"]: c for c in cases}
        self.assertEqual(set(by_type), {"dc_current_flow", "coupled_via_wall", "ac_eddy_current"})
        self.assertEqual(by_type["dc_current_flow"]["model_scope"], "2D_DC_CURRENT_FLOW")
        self.assertEqual(by_type["coupled_via_wall"]["model_scope"], "2D_DC_COUPLED_VIA_WALL")
        self.assertEqual(by_type["ac_eddy_current"]["model_scope"], "2D_AC_EDDY_CURRENT")
        self.assertEqual(len({c["tier"] for c in cases}), 3)
        self.assertEqual(len({c["case_id"] for c in cases}), 3)
        # L2 DC fixed-0 V vs coupled vs AC mixing flags
        self.assertTrue(by_type["dc_current_flow"]["is_l2_dc_target"])
        self.assertTrue(by_type["dc_current_flow"]["may_enter_l2_dc_training"])
        self.assertFalse(by_type["coupled_via_wall"]["is_l2_dc_target"])
        self.assertFalse(by_type["coupled_via_wall"]["may_enter_l2_dc_training"])
        self.assertFalse(by_type["ac_eddy_current"]["is_l2_dc_target"])
        self.assertTrue(by_type["ac_eddy_current"]["is_ac_research_probe"])
        self.assertFalse(by_type["ac_eddy_current"]["may_enter_l2_dc_training"])
        for c in cases:
            self.assertIsInstance(c["input_hash"], str)
            self.assertEqual(len(c["input_hash"]), 64)
            self.assertIn("limitations", c)
            self.assertTrue(c["limitations"])
            self.assertEqual(c["hardware"], "NOT_RELEASED")
        # DC / coupled are 0 Hz only
        for key in ("dc_current_flow", "coupled_via_wall"):
            c = by_type[key]
            self.assertEqual(c["frequency_hz"], 0.0)
            coupon = c["coupon"]
            self.assertEqual(coupon["n_rows"], 2)
            self.assertEqual(coupon["n_cols"], 3)
            self.assertEqual(coupon["pattern"], "rect")
            self.assertAlmostEqual(coupon["finished_diameter_m"], 0.00030)
            self.assertAlmostEqual(coupon["plating_thickness_m"], 2.5e-5)
            self.assertAlmostEqual(coupon["barrel_length_m"], 0.0016)
            self.assertAlmostEqual(coupon["copper_thickness_m"], 7.0e-5)
            self.assertEqual(c["geometry"]["via_array"]["n_vias"], 6)
            self.assertEqual(c["geometry"]["layer_count"], 1)
            self.assertAlmostEqual(c["materials"]["conductor"]["rho_20_ohm_m"], COPPER_RHO_20_OHM_M)
            self.assertFalse(c["core"]["present"])
            self.assertTrue(c["live_supported"])
        # AC stack from winding sequence SPPS: bottom-to-top S1,P1,P2,S2 (RMS -> peak * sqrt(2))
        ac = by_type["ac_eddy_current"]
        self.assertEqual(ac["frequency_hz"], 200000.0)
        self.assertEqual(ac["ac"]["model"], "multilayer_stack")
        self.assertEqual(ac["geometry"]["stack_order"], "bottom_to_top")
        layers = ac["layer_stack"]
        self.assertEqual([l["name"] for l in layers], ["S1", "P1", "P2", "S2"])
        self.assertEqual([l["side"] for l in layers], ["secondary", "primary", "primary", "secondary"])
        self.assertAlmostEqual(layers[0]["width_m"], 0.006)
        self.assertAlmostEqual(layers[0]["thickness_m"], 7.0e-5)
        self.assertAlmostEqual(layers[0]["current_peak_a"], -4.170 * math.sqrt(2.0))
        self.assertAlmostEqual(layers[1]["current_peak_a"], 2.170 * math.sqrt(2.0))
        self.assertEqual([l["current_sign"] for l in layers], [-1, 1, 1, -1])
        self.assertAlmostEqual(layers[1]["gap_below_m"], 0.2e-3)
        # V1 demo stack is NOT compatible with the fixed 4-layer equal-current live bridge.
        self.assertFalse(ac["live_supported"])
        self.assertTrue(ac["live_supported_reason"])
        self.assertIn("ac_mode='per_layer'", ac["live_supported_reason"])

    def test_kinds_and_ac_modes(self) -> None:
        project = _load_demo_project()
        self.assertEqual([c["case_type"] for c in fr.list_femm_cases(project, {"kinds": ["dc"]})], ["dc_current_flow"])
        self.assertEqual(
            [c["case_type"] for c in fr.list_femm_cases(project, {"kinds": ["coupled"]})], ["coupled_via_wall"]
        )
        per_layer = fr.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "per_layer"})
        self.assertEqual(len(per_layer), 4)
        _strict_json(per_layer)
        for idx, case in enumerate(per_layer):
            self.assertEqual(case["ac"]["model"], "single_foil_isolated")
            self.assertTrue(case["live_supported"])
            self.assertEqual(case["frequency_hz"], 200000.0)
            spec = case["ac"]["spec"]
            self.assertAlmostEqual(spec["width_m"], 0.006)
            self.assertAlmostEqual(spec["thickness_m"], 7.0e-5)
            self.assertGreater(spec["current_peak_a"], 0.0)
            femm_ac_probe.FemmAcFoilSpec(**spec)  # spec must be valid for the existing probe
            self.assertFalse(case["is_l2_dc_target"])
            self.assertTrue(case["is_ac_research_probe"])
        both = fr.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "both"})
        self.assertEqual(len(both), 5)
        self.assertEqual(sum(1 for c in both if c["ac"]["model"] == "multilayer_stack"), 1)
        # illegal kinds / ac_mode rejected
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, {"kinds": ["not_a_kind"]})
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, {"kinds": []})
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "mystery"})

    def test_explicit_layers_multilayer_bridge_capability(self) -> None:
        def make_layers(signs, widths=None, thicks=None, currents=None):
            widths = widths or [10e-3] * 4
            thicks = thicks or [0.5e-3] * 4
            currents = currents or [0.5] * 4
            return [
                {
                    "name": f"L{k + 1}",
                    "width_m": widths[k],
                    "thickness_m": thicks[k],
                    "current_peak_a": signs[k] * currents[k],
                }
                for k in range(4)
            ]

        base_opts = {"kinds": ["ac"], "frequencies_hz": [100e3], "layer_gap_m": 0.2e-3, "ac_mode": "stack"}
        block = fr.list_femm_cases({"id": "demo-flow"}, {**base_opts, "layers": make_layers([1, 1, -1, -1])})[0]
        self.assertTrue(block["live_supported"])
        bridge = block["ac"]["bridge"]
        self.assertEqual(bridge["topology"], "block")
        self.assertEqual(bridge["entry"]["topology"], "block")
        self.assertEqual(bridge["entry"]["frequency_khz"], 100.0)
        self.assertAlmostEqual(bridge["config"]["width_mm"], 10.0)
        self.assertAlmostEqual(bridge["config"]["thickness_mm"], 0.5)
        self.assertAlmostEqual(bridge["config"]["layer_gap_mm"], 0.2)
        self.assertEqual(bridge["config"]["n_layers"], 4)
        self.assertAlmostEqual(bridge["config"]["current_per_layer_peak_a"], 0.5)
        self.assertEqual(bridge["config"]["temperature_c"], 20.0)
        self.assertAlmostEqual(bridge["config"]["frequencies_khz"][0], 100.0)
        inter = fr.list_femm_cases({"id": "demo-flow"}, {**base_opts, "layers": make_layers([-1, 1, -1, 1])})[0]
        self.assertTrue(inter["live_supported"])
        self.assertEqual(inter["ac"]["bridge"]["topology"], "interleaved")
        bad_signs = fr.list_femm_cases({"id": "demo-flow"}, {**base_opts, "layers": make_layers([1, 1, 1, -1])})[0]
        self.assertFalse(bad_signs["live_supported"])
        self.assertIn("block", bad_signs["live_supported_reason"])
        unequal = fr.list_femm_cases(
            {"id": "demo-flow"}, {**base_opts, "layers": make_layers([1, 1, -1, -1], currents=[0.5, 0.5, 0.5, 0.25])}
        )[0]
        self.assertFalse(unequal["live_supported"])
        self.assertIn("current", unequal["live_supported_reason"])
        hot = fr.list_femm_cases(
            {"id": "demo-flow"}, {**base_opts, "temperature_c": 100.0, "layers": make_layers([1, 1, -1, -1])}
        )[0]
        self.assertFalse(hot["live_supported"])
        self.assertIn("20 degC", hot["live_supported_reason"])
        three = {"kinds": ["ac"], "frequencies_hz": [100e3], "layers": make_layers([1, 1, -1, -1])[:3], "layer_gap_m": 0.2e-3}
        case3 = fr.list_femm_cases({"id": "demo-flow"}, three)[0]
        self.assertFalse(case3["live_supported"])
        self.assertIn("exactly 4 layers", case3["live_supported_reason"])

    def test_single_layer_ac_cases_for_multiple_frequencies(self) -> None:
        opts = {
            "kinds": ["ac"],
            "layers": [{"name": "P1", "side": "primary", "width_m": 10e-3, "thickness_m": 0.5e-3, "current_peak_a": 1.0}],
            "frequencies_hz": [400e3, 100e3],
        }
        cases = fr.list_femm_cases({"id": "single"}, opts)
        self.assertEqual(len(cases), 2)
        self.assertEqual([c["frequency_hz"] for c in cases], [100000.0, 400000.0])
        for case in cases:
            self.assertEqual(case["ac"]["model"], "single_foil_isolated")
            self.assertTrue(case["live_supported"])
            spec = case["ac"]["spec"]
            self.assertAlmostEqual(spec["width_m"], 10e-3)
            self.assertAlmostEqual(spec["thickness_m"], 0.5e-3)
            self.assertEqual(spec["ac_frequencies_hz"], [case["frequency_hz"]])
            self.assertEqual(case["tier"], "L2_FEMM_2D_AC_RESEARCH_PROBE")
            self.assertFalse(case["is_l2_dc_target"])

    def test_core_and_gap_option(self) -> None:
        project = _load_demo_project()
        cases = fr.list_femm_cases(
            project, {"kinds": ["ac"], "ac_mode": "per_layer", "include_core": True, "core_gap_m": 0.00025}
        )
        self.assertEqual(len(cases), 4)
        for case in cases:
            self.assertTrue(case["core"]["present"])
            self.assertFalse(case["core"]["modeled"])
            self.assertAlmostEqual(case["core"]["gap_m"], 0.00025)
            self.assertEqual(case["core"]["material"], "3C95")
            self.assertFalse(case["live_supported"])
            self.assertIn("core", case["live_supported_reason"])
            self.assertTrue(any("core" in x.lower() for x in case["limitations"]))
        # DC/coupled cases ignore core metadata (not applicable to conduction coupon)
        dc_cases = fr.list_femm_cases(project, {"kinds": ["dc", "coupled"], "include_core": True, "core_gap_m": 0.00025})
        for case in dc_cases:
            self.assertFalse(case["core"]["present"])
            self.assertIsNone(case["core"]["gap_m"])
            self.assertTrue(case["live_supported"])
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, {"kinds": ["ac"], "include_core": "yes"})
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, {"kinds": ["ac"], "include_core": True, "core_gap_m": -1e-3})

    def test_illegal_inputs_rejected(self) -> None:
        project = _load_demo_project()
        with self.assertRaises(ValueError):
            fr.list_femm_cases("not a dict")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, "not options")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            fr.list_femm_cases({})
        with self.assertRaises(ValueError):
            fr.list_femm_cases({"id": "x", "vias": {"count": 2}})  # missing diameter/plating/length
        # invalid via coupon geometry: hole-to-hole web < 0.2 mm teaching rule
        bad_via = {
            "id": "bad-via",
            "vias": {
                "count": 4,
                "finished_diameter_m": 0.30e-3,
                "plating_m": 25e-6,
                "length_m": 1.6e-3,
                "pitch_m": 0.35e-3,
            },
        }
        with self.assertRaises(ValueError):
            fr.list_femm_cases(bad_via, {"kinds": ["dc"]})
        # count mismatch rows*cols
        with self.assertRaises(ValueError):
            fr.list_femm_cases(
                project,
                {"kinds": ["dc"], "via_layout": {"rows": 2, "cols": 2}, "via_coupon": {"count": 6}},
            )
        with self.assertRaises(ValueError):
            fr.list_femm_cases(
                project,
                {"kinds": ["ac"], "layers": [{"name": "L1", "width_m": -1.0, "thickness_m": 0.5e-3, "current_peak_a": 1.0}]},
            )
        with self.assertRaises(ValueError):
            fr.list_femm_cases(
                project,
                {"kinds": ["ac"], "layers": [{"name": "L1", "width_m": 10e-3, "current_peak_a": 1.0}]},
            )
        with self.assertRaises(ValueError):
            fr.list_femm_cases(
                project,
                {"kinds": ["ac"], "layers": [{"name": "L1", "width_m": 10e-3, "thickness_m": 0.5e-3, "current_peak_a": 0.0}]},
            )
        with self.assertRaises(ValueError):
            fr.list_femm_cases(
                {"id": "bad-seq", "winding": {"sequence": "PS12", "foil_width_m": 10e-3, "foil_thickness_m": 0.5e-3}},
                {"kinds": ["ac"]},
            )
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, {"kinds": ["ac"], "frequencies_hz": [0.0]})
        with self.assertRaises(ValueError):
            fr.list_femm_cases(project, {"kinds": ["ac"], "frequencies_hz": [-100e3]})
        # explicit DC/coupled kind without via data must fail clearly
        with self.assertRaises(ValueError):
            fr.list_femm_cases({"id": "no-vias", "winding": {"sequence": "PS", "foil_width_m": 0.01, "foil_thickness_m": 0.5e-3}}, {"kinds": ["dc"]})

    def test_benchmark_project_uses_options_via_layout(self) -> None:
        bench = json.loads((ROOT / "projects" / "BENCHMARK-001" / "project_spec.json").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            fr.list_femm_cases(bench, {"kinds": ["dc"]})
        cases = fr.list_femm_cases(
            bench,
            {
                "kinds": ["dc", "coupled"],
                "via_layout": {
                    "rows": 5,
                    "cols": 4,
                    "pattern": "rect",
                    "pitch_x_m": 1.0e-3,
                    "pitch_y_m": 1.0e-3,
                    "pad_width_m": 6.5e-3,
                },
                "via_coupon": {
                    "finished_diameter_m": 0.30e-3,
                    "plating_thickness_m": 25e-6,
                    "barrel_length_m": 1.6e-3,
                },
            },
        )
        self.assertEqual(len(cases), 2)
        self.assertEqual(cases[0]["coupon"]["n_rows"], 5)
        self.assertEqual(cases[0]["coupon"]["n_cols"], 4)
        self.assertAlmostEqual(cases[0]["coupon"]["pad_width_m"], 6.5e-3)
        self.assertEqual(cases[0]["frequency_hz"], 0.0)
        self.assertEqual(cases[1]["case_type"], "coupled_via_wall")
        self.assertFalse(cases[1]["is_l2_dc_target"])


# ---------------------------------------------------------------------------
# validate_case / illegal case inputs
# ---------------------------------------------------------------------------
class ValidateCaseTests(_BaseFemmTest):
    def setUp(self) -> None:
        super().setUp()
        project = _load_demo_project()
        cases = fr.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "per_layer"})
        self.dc = copy.deepcopy(fr.list_femm_cases(project, {"kinds": ["dc"]})[0])
        self.coupled = copy.deepcopy(fr.list_femm_cases(project, {"kinds": ["coupled"]})[0])
        self.ac = copy.deepcopy(cases[0])
        self.ac_stack = copy.deepcopy(fr.list_femm_cases(project, {"kinds": ["ac"]})[0])

    def _no_hash(self, case: dict) -> dict:
        case = copy.deepcopy(case)
        case.pop("input_hash", None)
        return case

    def test_illegal_cases_rejected(self) -> None:
        with self.assertRaises(ValueError):
            fr.validate_case("not a case")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            fr.validate_case({"case_id": "x"})
        with self.assertRaises(ValueError):
            fr.validate_case({**self._no_hash(self.dc), "model_scope": "2D_AC_EDDY_CURRENT"})
        with self.assertRaises(ValueError):
            fr.validate_case({**self._no_hash(self.dc), "frequency_hz": 100e3})
        bad_ac = self._no_hash(self.ac)
        bad_ac["frequency_hz"] = 0.0
        with self.assertRaises(ValueError):
            fr.validate_case(bad_ac)
        bad_ac = self._no_hash(self.ac)
        bad_ac["is_l2_dc_target"] = True
        with self.assertRaises(ValueError):
            fr.validate_case(bad_ac)
        bad_ac = self._no_hash(self.ac)
        bad_ac["may_enter_l2_dc_training"] = True
        with self.assertRaises(ValueError):
            fr.validate_case(bad_ac)
        bad_ac = self._no_hash(self.ac)
        bad_ac["coupon"] = self.dc["coupon"]
        with self.assertRaises(ValueError):
            fr.validate_case(bad_ac)
        bad_dc = self._no_hash(self.dc)
        bad_dc["ac"] = self.ac["ac"]
        with self.assertRaises(ValueError):
            fr.validate_case(bad_dc)
        bad_dc = self._no_hash(self.coupled)
        bad_dc["is_l2_dc_target"] = True
        with self.assertRaises(ValueError):
            fr.validate_case(bad_dc)
        bad_dc = self._no_hash(self.dc)
        bad_dc["is_ac_research_probe"] = True
        with self.assertRaises(ValueError):
            fr.validate_case(bad_dc)
        bad_dc = self._no_hash(self.dc)
        bad_dc["core"] = {**bad_dc["core"], "present": True}
        with self.assertRaises(ValueError):
            fr.validate_case(bad_dc)
        bad_dc = self._no_hash(self.dc)
        bad_dc["coupon"] = {**bad_dc["coupon"], "unknown_field": 1}
        with self.assertRaises(ValueError):
            fr.validate_case(bad_dc)
        bad_dc = self._no_hash(self.dc)
        bad_dc["coupon"] = {**bad_dc["coupon"], "n_rows": 0}
        with self.assertRaises(ValueError):
            fr.validate_case(bad_dc)
        bad_dc = self._no_hash(self.dc)
        bad_dc["case_id"] = "bad id with spaces"
        with self.assertRaises(ValueError):
            fr.validate_case(bad_dc)
        # tampered input_hash rejected
        tampered = copy.deepcopy(self.dc)
        tampered["coupon"]["total_current_a"] = 2.0
        with self.assertRaises(ValueError):
            fr.validate_case(tampered)
        # dropping input_hash re-validates and recomputes a different hash
        revalidated = fr.validate_case(self._no_hash(tampered))
        self.assertNotEqual(revalidated["input_hash"], self.dc["input_hash"])

    def test_valid_cases_normalized_and_hash_stable(self) -> None:
        for case in (self.dc, self.coupled, self.ac, self.ac_stack):
            normalized = fr.validate_case(case)
            self.assertEqual(normalized["input_hash"], case["input_hash"])
            self.assertEqual(normalized["schema_version"], fr.CASE_SCHEMA)
            self.assertEqual(normalized["hardware"], "NOT_RELEASED")
            self.assertEqual(fr.case_input_hash(normalized), case["input_hash"])
            _strict_json(normalized)
        with self.assertRaises(ValueError):
            fr.run_femm_case(self.dc, timeout_s=0.0)
        with self.assertRaises(ValueError):
            fr.run_femm_case(self.dc, timeout_s=float("nan"))
        with self.assertRaises(ValueError):
            fr.run_femm_case(self.dc, run_id="bad run id")


# ---------------------------------------------------------------------------
# Dry-run
# ---------------------------------------------------------------------------
class DryRunTests(_BaseFemmTest):
    def test_dry_run_never_calls_solver_or_writes(self) -> None:
        project = _load_demo_project()
        out_dir = self.tmp / "dry_out_must_not_exist"

        def forbidden_session(*args, **kwargs):
            raise AssertionError("dry-run must not open FemmSession")

        with mock.patch.object(femm_adapter, "FemmSession", forbidden_session), mock.patch.object(
            femm_adapter, "solve_via_coupon", side_effect=AssertionError("dry-run must not call adapter")
        ):
            for case in fr.list_femm_cases(project):
                result = fr.run_femm_case(case, out_dir=out_dir, allow_live=False)
                _strict_json(result)
                self.assertEqual(result["status"], "DRY_RUN")
                self.assertFalse(result["executed"])
                self.assertFalse(result["solver_invoked"])
                self.assertFalse(result["allow_live"])
                self.assertIsNone(result["output_dir"])
                self.assertIsNone(result["artifact"])
                self.assertIsNone(result["raw_cleanup"])
                self.assertEqual(result["hardware"], "NOT_RELEASED")
                self.assertTrue(result["timestamps_utc"]["finished"])
                for key, value in result["metrics"].items():
                    self.assertIsNone(value, f"dry-run metric {key} must stay null")
                self.assertEqual(result["input_hash"], case["input_hash"])
                self.assertIn("dry_run_note", result)
        self.assertFalse(out_dir.exists())

    def test_dry_run_does_not_touch_existing_out_dir(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        out_dir = self.tmp / "existing_out"
        out_dir.mkdir()
        sentinel = out_dir / "sentinel.txt"
        sentinel.write_text("keep me", encoding="utf-8")
        before = sorted(p.name for p in out_dir.iterdir())
        result = fr.run_femm_case(case, out_dir=out_dir, allow_live=False)
        self.assertEqual(result["status"], "DRY_RUN")
        self.assertEqual(sorted(p.name for p in out_dir.iterdir()), before)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep me")


# ---------------------------------------------------------------------------
# Mocked live paths
# ---------------------------------------------------------------------------
class LiveMockTests(_BaseFemmTest):
    def test_live_dc_success_cleanup_manifest_and_artifact(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        lock_path = self._patch_live_common()
        assert not lock_path.exists()
        fake_solve = _fake_dc_solver_factory()
        out_dir = self.tmp / "live_dc_out"
        temp_root = self._temp_root()
        old_workdir = os.environ.pop("PMDOS_FEMM_WORKDIR", None)
        self.addCleanup(lambda: os.environ.pop("PMDOS_FEMM_WORKDIR", None) if old_workdir is None else os.environ.__setitem__("PMDOS_FEMM_WORKDIR", old_workdir))
        with mock.patch.object(femm_adapter, "solve_via_coupon", side_effect=fake_solve):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=temp_root, timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "VERIFIED_LIVE_DC")
        self.assertTrue(result["executed"])
        self.assertTrue(result["solver_invoked"])
        self.assertEqual(result["tier"], "L2_FEMM_2D_DC_FIXED0V")
        self.assertEqual(result["output_dir"], str(out_dir.resolve()))
        self.assertTrue((out_dir / "result.json").is_file())
        # artifact metadata matches the written result file
        artifact = result["artifact"]
        self.assertEqual(artifact["json"], str(out_dir / "result.json"))
        data = (out_dir / "result.json").read_bytes()
        self.assertEqual(artifact["bytes"], len(data))
        self.assertEqual(artifact["sha256"], hashlib.sha256(data).hexdigest())
        on_disk = json.loads(data.decode("utf-8"))
        self.assertEqual(on_disk["status"], "VERIFIED_LIVE_DC")
        self.assertEqual(on_disk["artifact"]["json"], str(out_dir / "result.json"))
        # metrics / mesh / checks
        self.assertEqual(result["mesh"]["nodes"], 1234)
        self.assertEqual(result["mesh"]["elements"], 2345)
        self.assertAlmostEqual(result["metrics"]["resistance_ohm"], 1.5e-4)
        self.assertAlmostEqual(result["metrics"]["loss_w"], 1.5e-4 * 1.0)
        self.assertTrue(all(v is True for v in result["checks"].values()))
        self.assertEqual(result["errors"], [])
        self.assertIn("FEMM 4.2", result["solver"]["version"])
        # temp staging/cleanup manifest
        cleanup = result["raw_cleanup"]
        self.assertIsNotNone(cleanup)
        self.assertTrue(cleanup["all_deleted"])
        self.assertFalse(cleanup["temp_dir_exists_after_cleanup"])
        self.assertTrue(Path(cleanup["temp_dir"]).name.endswith("_tmp"))
        self.assertTrue(Path(cleanup["temp_dir"]).parent == temp_root.resolve())
        self.assertFalse(Path(cleanup["temp_dir"]).exists())
        names = {f["name"]: f for f in cleanup["files"]}
        self.assertIn("dc_coupon/studio-V1-STUDIO-DEMO-LLC-100W-r2c3-rect.fec", names)
        fec = names["dc_coupon/studio-V1-STUDIO-DEMO-LLC-100W-r2c3-rect.fec"]
        self.assertTrue(fec["deleted"])
        self.assertEqual(fec["bytes"], len(b"fake fec ascii content\n"))
        self.assertEqual(fec["sha256"], hashlib.sha256(b"fake fec ascii content\n").hexdigest())
        self.assertGreater(cleanup["total_bytes"], 0)
        self.assertEqual(cleanup["file_count"], len(cleanup["files"]))
        # fake session opened and exited once; env restored
        self.assertEqual(len(_FakeSession.instances), 1)
        self.assertTrue(_FakeSession.instances[0].entered)
        self.assertTrue(_FakeSession.instances[0].exited)
        self.assertEqual(os.environ.get("PMDOS_FEMM_WORKDIR"), old_workdir)
        self.assertEqual(len(fake_solve.calls), 1)
        self.assertFalse(lock_path.exists())

    def test_live_does_not_overwrite_existing_out_dir(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        self._patch_live_common()
        out_dir = self.tmp / "existing_live_out"
        out_dir.mkdir()
        sentinel = out_dir / "sentinel.txt"
        sentinel.write_text("existing user data", encoding="utf-8")
        fake_solve = _fake_dc_solver_factory()
        with mock.patch.object(femm_adapter, "solve_via_coupon", side_effect=fake_solve):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        self.assertEqual(result["status"], "VERIFIED_LIVE_DC")
        new_dir = Path(result["output_dir"])
        self.assertNotEqual(new_dir, out_dir)
        self.assertEqual(new_dir.parent, out_dir.resolve())
        self.assertTrue(new_dir.name.startswith("run_"))
        self.assertTrue((new_dir / "result.json").is_file())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing user data")
        self.assertFalse((out_dir / "result.json").exists())

    def test_live_failure_preserved_with_manifest_and_cleanup(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        self._patch_live_common()
        fake_solve = _fake_dc_solver_factory(fail=True)
        out_dir = self.tmp / "live_fail_out"
        with mock.patch.object(femm_adapter, "solve_via_coupon", side_effect=fake_solve):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "FAILED")
        self.assertTrue(result["executed"])
        self.assertTrue(result["solver_invoked"])
        self.assertEqual(result["errors"][0]["stage"], "solve")
        self.assertIn("mock FEMM solver exploded", result["errors"][0]["message"])
        self.assertTrue((out_dir / "result.json").is_file())
        on_disk = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["status"], "FAILED")
        self.assertEqual(on_disk["errors"][0]["stage"], "solve")
        cleanup = result["raw_cleanup"]
        self.assertFalse(cleanup["temp_dir_exists_after_cleanup"])
        self.assertTrue(cleanup["all_deleted"])
        files = {f["name"]: f for f in cleanup["files"]}
        self.assertIn("dc_coupon/partial_failure.log", files)
        self.assertTrue(files["dc_coupon/partial_failure.log"]["deleted"])
        self.assertTrue(files["dc_coupon/partial_failure.log"]["sha256"])
        self.assertTrue(_FakeSession.instances[0].exited)

    def test_live_timeout_is_failed_and_cleaned(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        self._patch_live_common()
        fake_solve = _fake_dc_solver_factory(sleep_s=0.12)
        out_dir = self.tmp / "live_timeout_out"
        with mock.patch.object(femm_adapter, "solve_via_coupon", side_effect=fake_solve):
            result = fr.run_femm_case(
                case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=0.03
            )
        _strict_json(result)
        self.assertEqual(result["status"], "FAILED")
        self.assertTrue(any(e["stage"] == "timeout" for e in result["errors"]))
        self.assertGreaterEqual(result["timestamps_utc"]["elapsed_s"], 0.1)
        self.assertFalse(result["raw_cleanup"]["temp_dir_exists_after_cleanup"])
        self.assertTrue(result["raw_cleanup"]["all_deleted"])
        self.assertTrue((out_dir / "result.json").is_file())
        self.assertTrue(_FakeSession.instances[0].exited)

    def test_live_blocked_when_preflight_not_ok(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        lock_path = self._patch_live_common(preflight=_fake_preflight_blocked())
        # FemmSession patched to _FakeSession; must stay unused.
        out_dir = self.tmp / "blocked_preflight_out"
        temp_root = self._temp_root()
        result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=temp_root, timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["executed"])
        self.assertFalse(result["solver_invoked"])
        self.assertEqual(len(_FakeSession.instances), 0)
        self.assertIn("pyfemm_importable", result["blocked_reason"])
        self.assertEqual(result["errors"][0]["stage"], "preflight")
        self.assertTrue((out_dir / "result.json").is_file())
        self.assertIsNone(result["raw_cleanup"])
        self.assertFalse(temp_root.exists())
        self.assertFalse(lock_path.exists())

    def test_live_blocked_for_unsupported_stack_and_core(self) -> None:
        project = _load_demo_project()
        stack_case = fr.list_femm_cases(project, {"kinds": ["ac"]})[0]
        self.assertFalse(stack_case["live_supported"])
        self._patch_live_common()
        temp_root = self._temp_root()
        out1 = self.tmp / "blocked_stack_out"
        result = fr.run_femm_case(stack_case, out_dir=out1, allow_live=True, temp_root=temp_root, timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["executed"])
        self.assertFalse(result["solver_invoked"])
        self.assertEqual(len(_FakeSession.instances), 0)
        self.assertIn("live_supported=false", result["blocked_reason"])
        self.assertEqual(result["errors"][0]["stage"], "capability")
        self.assertTrue((out1 / "result.json").is_file())
        self.assertFalse(temp_root.exists())
        core_case = fr.list_femm_cases(
            project, {"kinds": ["ac"], "ac_mode": "per_layer", "include_core": True, "core_gap_m": 0.0002}
        )[0]
        self.assertFalse(core_case["live_supported"])
        out2 = self.tmp / "blocked_core_out"
        res2 = fr.run_femm_case(core_case, out_dir=out2, allow_live=True, temp_root=temp_root, timeout_s=30)
        self.assertEqual(res2["status"], "BLOCKED")
        self.assertIn("core", res2["blocked_reason"])
        self.assertEqual(len(_FakeSession.instances), 0)
        self.assertTrue((out2 / "result.json").is_file())

    def test_live_session_open_failure_is_blocked(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        self._patch_live_common(session_cls=_FailingEnterSession)
        out_dir = self.tmp / "session_fail_out"
        temp_root = self._temp_root()
        result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=temp_root, timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["executed"])
        self.assertFalse(result["solver_invoked"])
        self.assertEqual(result["errors"][0]["stage"], "session_open")
        self.assertIn("mock COM dispatch failed", result["errors"][0]["message"])
        self.assertTrue((out_dir / "result.json").is_file())
        self.assertIsNotNone(result["raw_cleanup"])
        self.assertFalse(result["raw_cleanup"]["temp_dir_exists_after_cleanup"])

    def test_live_lock_busy_blocks_without_solver_and_keeps_lock(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        lock_path = self._patch_live_common()
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path.write_text(f"pid={os.getpid()} acquired_unix=0\n", encoding="ascii")
        out_dir = self.tmp / "lock_busy_out"
        temp_root = self._temp_root()
        with mock.patch.object(femm_adapter, "solve_via_coupon", side_effect=AssertionError("must not solve while locked")):
            result = fr.run_femm_case(
                case, out_dir=out_dir, allow_live=True, temp_root=temp_root, timeout_s=5, lock_wait_s=0.05
            )
        _strict_json(result)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["executed"])
        self.assertFalse(result["solver_invoked"])
        self.assertEqual(len(_FakeSession.instances), 0)
        self.assertEqual(result["errors"][0]["stage"], "lock")
        self.assertIn("lock", result["blocked_reason"].lower())
        self.assertTrue(lock_path.exists())
        self.assertTrue((out_dir / "result.json").is_file())
        self.assertFalse(result["raw_cleanup"]["temp_dir_exists_after_cleanup"])

    def test_live_coupled_success(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["coupled"]})[0]
        self._patch_live_common()
        n_vias = case["coupon"]["n_rows"] * case["coupon"]["n_cols"]
        g_each = 0.5
        g_mat = [[0.0] * (n_vias + 1) for _ in range(n_vias + 1)]
        for k in range(1, n_vias + 1):
            g_mat[0][0] += g_each
            g_mat[0][k] = -g_each
            g_mat[k][0] = -g_each
            g_mat[k][k] = g_each
        calls: dict[str, int] = {"extract": 0, "direct": 0}

        def fake_extract(coupon, *, session=None, artifact_dir=None):
            calls["extract"] += 1
            if artifact_dir is not None:
                ad = Path(artifact_dir)
                ad.mkdir(parents=True, exist_ok=True)
                (ad / "extract.fec").write_text("fake coupled extract fec", encoding="ascii")
                (ad / "extract.anc").write_text("fake coupled extract anc " * 10, encoding="ascii")
            return {
                "method": "mock N+1 voltage-excitation",
                "port_names": ["IN"] + [f"V{k}" for k in range(1, n_vias + 1)],
                "n_ports": n_vias + 1,
                "n_vias": n_vias,
                "n_solves": n_vias + 1,
                "conductance_s": g_mat,
                "raw_conductance_s": g_mat,
                "checks": {
                    "reciprocity_rel": 0.0,
                    "row_sum_raw_rel": 0.0,
                    "row_sum_sym_rel": 0.0,
                    "min_eigenvalue_full_s": 0.0,
                    "max_diagonal_s": g_each * n_vias,
                    "min_eigenvalue_full_rel": 0.0,
                    "passivity_ok": True,
                    "min_eigenvalue_vv_s": g_each,
                    "vv_positive_definite_ok": True,
                    "max_voltage_prescription_deviation_v": 1e-12,
                    "max_block_vs_driven_power_rel": 1e-10,
                    "max_net_injected_rel": 1e-10,
                    "same_mesh_counts_all_ports": True,
                },
                "solves": [],
                "elapsed_s": 0.02,
                "per_solve_elapsed_s": [0.002] * (n_vias + 1),
                "mesh": {
                    "reported_nodes": 777,
                    "reported_elements": 1500,
                    "same_counts_all_ports": True,
                    "per_port_nodes": [777] * (n_vias + 1),
                    "per_port_elements": [1500] * (n_vias + 1),
                },
                "problem_info": [0.0] * 8,
                "settings": {"frequency_hz": 0.0},
                "artifacts": {},
            }

        def fake_direct(direct_coupon, via_potentials_v, out_dir, *, session=None, write_artifacts=True):
            calls["direct"] += 1
            out = Path(out_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / "direct.fec").write_text("fake coupled direct fec", encoding="ascii")
            (out / "direct.anc").write_text("fake coupled direct anc " * 12, encoding="ascii")
            r_b = direct_coupon.analytical()["single_via_r_dc_ohm"]
            net = femm_coupled.solve_coupled_network(g_mat, r_b, direct_coupon.total_current_a)
            return {
                "status": "PASSED",
                "converged": True,
                "solver": "FEMM current-flow mock direct check",
                "prescribed_via_potentials_v": list(via_potentials_v),
                "via_currents_a": list(net["via_currents_a"]),
                "via_electrode_voltages_v": [0.0] * n_vias,
                "problem_info": [0.0] * 8,
                "mesh": {"reported_nodes": 778, "reported_elements": 1501},
                "metrics": {
                    "p_sheet_w": net["p_sheet_w"],
                    "v_in_v": net["v_in_v"],
                    "i_in_residual_rel": 1e-9,
                    "kcl_via_residual_rel": 1e-9,
                },
            }

        out_dir = self.tmp / "coupled_out"
        with mock.patch.object(femm_coupled, "extract_port_conductance_matrix", side_effect=fake_extract), mock.patch.object(
            femm_coupled, "solve_femm_with_via_potentials", side_effect=fake_direct
        ):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "VERIFIED_LIVE_DC")
        self.assertEqual(result["tier"], "L2_FEMM_2D_DC_COUPLED")
        self.assertEqual(calls, {"extract": 1, "direct": 1})
        self.assertTrue(result["checks"])
        self.assertTrue(all(v is True for k, v in result["checks"].items() if isinstance(v, bool)))
        self.assertIn("extraction_reciprocity_ok", result["checks"])
        self.assertIn("direct_via_currents_agree_ok", result["checks"])
        self.assertIn("coupled_kcl_ok", result["checks"])
        self.assertEqual(result["mesh"]["nodes"], 777)
        self.assertEqual(result["mesh"]["elements"], 1500)
        self.assertIsNotNone(result["metrics"]["sharing_factor"])
        self.assertIsNotNone(result["metrics"]["resistance_ohm"])
        self.assertIsNotNone(result["metrics"]["loss_w"])
        self.assertFalse(result["mixing_policy"]["is_l2_dc_target"])
        self.assertFalse(result["mixing_policy"]["may_enter_l2_dc_training"])
        # raw cleanup across extraction + direct dirs
        files = {f["name"]: f for f in result["raw_cleanup"]["files"]}
        self.assertIn("coupled_extraction/extract.fec", files)
        self.assertIn("coupled_direct/direct.anc", files)
        self.assertTrue(all(f["deleted"] and f["sha256"] for f in files.values()))
        self.assertTrue(result["raw_cleanup"]["all_deleted"])
        self.assertTrue((out_dir / "result.json").is_file())

    def test_live_ac_single_success(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "per_layer"})[0]
        self._patch_live_common()
        fake_sim = _fake_ac_single_factory("ok")
        out_dir = self.tmp / "ac_single_out"
        with mock.patch.object(femm_ac_probe, "simulate_ac_foil_case", side_effect=fake_sim):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "VERIFIED_LIVE_AC")
        self.assertEqual(result["tier"], "L2_FEMM_2D_AC_RESEARCH_PROBE")
        self.assertFalse(result["is_l2_dc_target"] if "is_l2_dc_target" in result else False)
        self.assertFalse(result["mixing_policy"]["is_l2_dc_target"])
        self.assertFalse(result["mixing_policy"]["may_enter_l2_dc_training"])
        self.assertTrue(result["checks"]["finite_impedance"])
        self.assertTrue(result["checks"]["current_matches_prescribed"])
        self.assertTrue(result["checks"]["block_loss_power_identity"])
        self.assertTrue(result["checks"]["r_ac_not_below_r_dc"])
        self.assertTrue(result["checks"]["mesh_reported"])
        self.assertTrue(all(v is True for v in result["checks"].values()))
        self.assertAlmostEqual(result["source_result_summary"]["gating"]["observations"]["r_ac_over_r_dc"], 2.5)
        self.assertTrue(result["source_result_summary"]["gating"]["observations"]["r_ac_above_rdc_by_1pct"])
        self.assertEqual(result["mesh"]["nodes"], 321)
        self.assertEqual(result["mesh"]["elements"], 654)
        self.assertIsNotNone(result["metrics"]["resistance_ohm"])
        self.assertIsNotNone(result["metrics"]["reactance_ohm"])
        self.assertIsNotNone(result["metrics"]["energy_j"])
        self.assertIsNotNone(result["metrics"]["loss_w"])
        self.assertAlmostEqual(result["metrics"]["f_r"], 2.5)
        self.assertEqual(len(fake_sim.calls), 1)
        self.assertEqual(fake_sim.calls[0]["frequency_hz"], case["frequency_hz"])
        files = {f["name"]: f for f in result["raw_cleanup"]["files"]}
        self.assertIn(f"ac_single/{case['case_id']}.fem", files)
        self.assertIn(f"ac_single/{case['case_id']}.ans", files)
        self.assertTrue(all(f["deleted"] and f["sha256"] for f in files.values()))
        self.assertFalse(result["raw_cleanup"]["temp_dir_exists_after_cleanup"])
        self.assertTrue((out_dir / "result.json").is_file())

    def test_live_ac_single_gating_failure_is_failed_kept(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "per_layer"})[0]
        self._patch_live_common()
        fake_sim = _fake_ac_single_factory("gating_failure")
        out_dir = self.tmp / "ac_gate_fail_out"
        with mock.patch.object(femm_ac_probe, "simulate_ac_foil_case", side_effect=fake_sim):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "FAILED")
        self.assertTrue(result["executed"])
        self.assertFalse(result["checks"]["r_ac_not_below_r_dc"])
        self.assertFalse(result["checks"]["block_loss_power_identity"])
        self.assertTrue((out_dir / "result.json").is_file())
        self.assertTrue(result["raw_cleanup"]["all_deleted"])

    def test_live_ac_single_readout_error_is_solved_unverified(self) -> None:
        project = _load_demo_project()
        case = fr.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "per_layer"})[0]
        self._patch_live_common()
        fake_sim = _fake_ac_single_factory("readout_error")
        out_dir = self.tmp / "ac_readout_out"
        with mock.patch.object(femm_ac_probe, "simulate_ac_foil_case", side_effect=fake_sim):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "SOLVED_UNVERIFIED")
        self.assertEqual(result["errors"][0]["stage"], "readout")
        self.assertTrue((out_dir / "result.json").is_file())
        self.assertTrue(result["raw_cleanup"]["all_deleted"])
        self.assertFalse(result["raw_cleanup"]["temp_dir_exists_after_cleanup"])

    def _block_stack_case(self) -> dict:
        opts = {
            "kinds": ["ac"],
            "ac_mode": "stack",
            "frequencies_hz": [100e3],
            "layer_gap_m": 0.2e-3,
            "layers": [
                {"name": f"L{k + 1}", "width_m": 10e-3, "thickness_m": 0.5e-3, "current_peak_a": s * 0.5}
                for k, s in enumerate([1, 1, -1, -1])
            ],
        }
        case = fr.list_femm_cases({"id": "stack-demo"}, opts)[0]
        self.assertTrue(case["live_supported"])
        return case

    def test_live_ac_multilayer_bridge_success(self) -> None:
        case = self._block_stack_case()
        self._patch_live_common()
        fake_module = _FakeMultilayerModule(passed=True)
        out_dir = self.tmp / "ac_multi_out"
        with mock.patch.object(fr, "_load_multilayer_probe_module", return_value=fake_module):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "VERIFIED_LIVE_AC")
        self.assertEqual(result["tier"], "L2_FEMM_2D_AC_RESEARCH_PROBE")
        self.assertEqual(result["checks"]["f_r_ge_one_ok"], True)
        self.assertEqual(result["checks"]["passed"], True)
        self.assertEqual(result["checks"]["mesh_reported"], True)
        self.assertTrue(all(v is True for v in result["checks"].values()))
        self.assertEqual(result["source_result_summary"]["research_topology"], "block")
        self.assertEqual(result["mesh"]["nodes"], 500)
        self.assertEqual(result["mesh"]["elements"], 900)
        self.assertAlmostEqual(result["metrics"]["resistance_ohm"], 0.002)
        self.assertAlmostEqual(result["metrics"]["loss_w"], 0.0005)
        self.assertAlmostEqual(result["metrics"]["f_r"], 1.818)
        self.assertAlmostEqual(result["metrics"]["energy_j"], 1.0e-8 + 2.0e-8 + 3.0e-8 + 4.0e-8)
        self.assertEqual(len(fake_module.calls), 1)
        self.assertEqual(fake_module.calls[0]["entry"]["topology"], "block")
        self.assertAlmostEqual(fake_module.calls[0]["cfg"].kwargs["width_mm"], 10.0)
        files = {f["name"]: f for f in result["raw_cleanup"]["files"]}
        self.assertIn(f"ac_multilayer/{case['case_id']}.fem", files)
        self.assertTrue(all(f["deleted"] and f["sha256"] for f in files.values()))
        self.assertTrue((out_dir / "result.json").is_file())

    def test_live_ac_multilayer_gating_failure_and_readout_failure(self) -> None:
        case = self._block_stack_case()
        self._patch_live_common()
        fake_fail = _FakeMultilayerModule(passed=False)
        out_dir = self.tmp / "ac_multi_fail_out"
        with mock.patch.object(fr, "_load_multilayer_probe_module", return_value=fake_fail):
            result = fr.run_femm_case(case, out_dir=out_dir, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        _strict_json(result)
        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result["checks"]["f_r_ge_one_ok"])
        self.assertTrue((out_dir / "result.json").is_file())
        self.assertTrue(result["raw_cleanup"]["all_deleted"])
        fake_readout = _FakeMultilayerModule(passed=True, readout_failure=True)
        out_dir2 = self.tmp / "ac_multi_readout_out"
        with mock.patch.object(fr, "_load_multilayer_probe_module", return_value=fake_readout):
            result2 = fr.run_femm_case(case, out_dir=out_dir2, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        self.assertEqual(result2["status"], "SOLVED_UNVERIFIED")
        self.assertEqual(result2["errors"][0]["stage"], "readout")
        self.assertTrue(result2["raw_cleanup"]["all_deleted"])


# ---------------------------------------------------------------------------
# Sweep queue + CLI
# ---------------------------------------------------------------------------
class SweepAndCliTests(_BaseFemmTest):
    def test_sweep_dry_run_and_existing_out_dir(self) -> None:
        project = _load_demo_project()
        cases = fr.list_femm_cases(project)
        out_root = self.tmp / "sweep_root"
        with mock.patch.object(femm_adapter, "FemmSession", side_effect=AssertionError("dry-run sweep must not open session")):
            summary = fr.run_femm_sweep(cases, out_root, allow_live=False)
        _strict_json(summary)
        self.assertEqual(summary["status"], "DRY_RUN")
        self.assertTrue(summary["dry_run"])
        self.assertFalse(summary["allow_live"])
        self.assertEqual(summary["counts"]["DRY_RUN"], 3)
        self.assertEqual(len(summary["cases"]), 3)
        sweep_dir = Path(summary["out_dir"])
        self.assertEqual(sweep_dir, out_root.resolve())
        self.assertTrue((sweep_dir / "sweep_summary.json").is_file())
        self.assertFalse((sweep_dir / "cases").exists())  # dry-run case dirs are not created
        for entry in summary["cases"]:
            self.assertEqual(entry["status"], "DRY_RUN")
            self.assertFalse(entry["executed"])
            self.assertIsNone(entry["output_dir"])
        # Second sweep with an existing out_root creates a fresh nested run directory, first untouched.
        sentinel = sweep_dir / "sentinel.txt"
        sentinel.write_text("first sweep kept", encoding="utf-8")
        summary2 = fr.run_femm_sweep([cases[0]], out_root, allow_live=False)
        sweep_dir2 = Path(summary2["out_dir"])
        self.assertNotEqual(sweep_dir2, sweep_dir)
        self.assertEqual(sweep_dir2.parent, out_root.resolve())
        self.assertTrue(sweep_dir2.name.startswith("sweep_"))
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "first sweep kept")
        self.assertTrue((sweep_dir2 / "sweep_summary.json").is_file())
        self.assertEqual(summary2["counts"]["DRY_RUN"], 1)

    def test_sweep_max_cases_stop_on_failure_and_blocked(self) -> None:
        project = _load_demo_project()
        dc_case = fr.list_femm_cases(project, {"kinds": ["dc"]})[0]
        second = copy.deepcopy(dc_case)
        second["case_id"] = "dc-second-case"
        self._patch_live_common()
        fake_solve = _fake_dc_solver_factory(fail=True)
        out_root = self.tmp / "sweep_live_fail"
        with mock.patch.object(femm_adapter, "solve_via_coupon", side_effect=fake_solve):
            summary = fr.run_femm_sweep(
                [dc_case, second, copy.deepcopy(second)],
                out_root,
                allow_live=True,
                stop_on_failure=True,
                max_cases=2,
                temp_root=self._temp_root(),
                timeout_s=30,
            )
        _strict_json(summary)
        self.assertTrue(summary["truncated_by_max_cases"])
        self.assertEqual(summary["requested_cases"], 2)
        self.assertEqual(summary["status"], "FAILED")
        self.assertTrue(summary["stopped_early"])
        self.assertEqual(summary["counts"]["FAILED"], 1)
        self.assertEqual(summary["counts"]["SKIPPED"], 1)
        self.assertEqual([c["status"] for c in summary["cases"]], ["FAILED", "SKIPPED"])
        self.assertEqual(len(fake_solve.calls), 1)
        self.assertTrue((Path(summary["out_dir"]) / "sweep_summary.json").is_file())
        # Preflight blocked sweep -> BLOCKED overall, no session opened
        _FakeSession.instances.clear()
        blocked_pf = _fake_preflight_blocked()
        p = mock.patch.object(fr, "preflight_femm", return_value=dict(blocked_pf))
        p.start()
        self.addCleanup(p.stop)
        out2 = self.tmp / "sweep_blocked"
        summary2 = fr.run_femm_sweep([dc_case], out2, allow_live=True, temp_root=self._temp_root(), timeout_s=30)
        self.assertEqual(summary2["status"], "BLOCKED")
        self.assertEqual(summary2["counts"]["BLOCKED"], 1)
        self.assertEqual(len(_FakeSession.instances), 0)
        case_out = Path(summary2["cases"][0]["output_dir"])
        self.assertTrue((case_out / "result.json").is_file())

    def test_sweep_illegal_inputs_rejected(self) -> None:
        out_root = self.tmp / "sweep_bad"
        with self.assertRaises(ValueError):
            fr.run_femm_sweep([], out_root)
        with self.assertRaises(ValueError):
            fr.run_femm_sweep("not cases", out_root)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            fr.run_femm_sweep([{"bad": 1}], out_root)
        with self.assertRaises(ValueError):
            fr.run_femm_sweep([], "")

    def test_cli_dry_run_list_cases_and_conflict(self) -> None:
        with mock.patch.object(femm_adapter, "FemmSession", side_effect=AssertionError("dry-run CLI must not open session")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = fr.main(["--project", str(DEMO_PROJECT_PATH), "--dry-run"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "DRY_RUN")
            self.assertTrue(payload["dry_run"])
            self.assertEqual(payload["case_count"], 3)
            self.assertEqual(payload["hardware"], "NOT_RELEASED")
            self.assertEqual(len(payload["cases"]), 3)
            # list-cases
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = fr.main(["--project", str(DEMO_PROJECT_PATH), "--list-cases"])
            self.assertEqual(rc2, 0)
            listed = json.loads(buf2.getvalue())
            self.assertEqual(listed["case_count"], 3)
            # mutual exclusion
            with self.assertRaises(SystemExit) as ctx:
                with contextlib.redirect_stderr(io.StringIO()):
                    fr.main(["--project", str(DEMO_PROJECT_PATH), "--dry-run", "--allow-live"])
            self.assertEqual(ctx.exception.code, 2)
            # missing project
            with self.assertRaises(SystemExit) as ctx2:
                with contextlib.redirect_stderr(io.StringIO()):
                    fr.main(["--dry-run"])
            self.assertEqual(ctx2.exception.code, 2)

    def test_cli_dry_run_with_out_writes_only_dry_summary(self) -> None:
        out_root = self.tmp / "cli_sweep_out"
        with mock.patch.object(femm_adapter, "FemmSession", side_effect=AssertionError("dry-run CLI must not open session")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = fr.main(["--project", str(DEMO_PROJECT_PATH), "--dry-run", "--out", str(out_root)])
        self.assertEqual(rc, 0)
        summary = json.loads(buf.getvalue())
        self.assertEqual(summary["status"], "DRY_RUN")
        self.assertEqual(summary["counts"]["DRY_RUN"], 3)
        sweep_dir = Path(summary["out_dir"])
        self.assertTrue((sweep_dir / "sweep_summary.json").is_file())
        self.assertFalse((sweep_dir / "cases").exists())
        on_disk = json.loads((sweep_dir / "sweep_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["status"], "DRY_RUN")
        self.assertEqual(on_disk["hardware"], "NOT_RELEASED")

    def test_cli_catalog_and_preflight_read_only(self) -> None:
        with mock.patch.object(femm_adapter, "FemmSession", side_effect=AssertionError("read-only CLI must not open session")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = fr.main(["--catalog"])
            self.assertEqual(rc, 0)
            cat = json.loads(buf.getvalue())
            self.assertEqual(cat["schema_version"], fr.CATALOG_SCHEMA)
            self.assertTrue(cat["summary"]["l2_dc_fixed0v"]["db_runs"] == 58)
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = fr.main(["--preflight", "--temp-root", str(self._temp_root())])
            self.assertIn(rc2, (0, 3))
            pf = json.loads(buf2.getvalue())
            self.assertEqual(pf["schema_version"], fr.PREFLIGHT_SCHEMA)
            self.assertIn("checks", pf)
            _strict_json(pf)
            self.assertFalse(self._temp_root().exists())


if __name__ == "__main__":
    unittest.main()
