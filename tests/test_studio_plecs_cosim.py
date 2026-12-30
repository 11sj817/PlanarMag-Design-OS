"""Offline tests for the Studio V1 PLECS steady-window / co-simulation module.

All tests are fully offline: no connection to 127.0.0.1:1080, no XML-RPC call,
no PLECS process start/stop, no real model modification.  Preflight and live
runner tests inject fake sockets/process lists/RPC callables and use temporary
fixtures.  Real read-only evidence tests only read files under the repository.
Hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio import plecs_cosim as pc  # noqa: E402

ANALYSIS_DIR = ROOT / "artifacts/experiments/PM020-20261229-01a2c024/analysis/1798527798-a9087ff1"
WAVE_NPZ = ROOT / "artifacts/experiments/PM020-20261229-01a2c024/runs/plecs/86e5e229acd97900/1798527798-a9087ff1/wave.npz"
OLD_CSV = ROOT / "artifacts/plecs_live/llc16k_waveforms_local_v017.csv"


def _strict_json(obj) -> str:
    return json.dumps(obj, allow_nan=False, ensure_ascii=False)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _FakeSocket:
    """Read-only socket double: connect/close only; any payload method fails."""

    def __init__(self, listening: bool = True):
        self.listening = listening
        self.addr = None
        self.closed = False
        self.timeout = None
        self.payload_calls = 0

    def settimeout(self, value):
        self.timeout = value

    def connect(self, addr):
        self.addr = addr
        if not self.listening:
            raise ConnectionRefusedError("connection refused (fake)")

    def connect_ex(self, addr):
        self.addr = addr
        return 0 if self.listening else 111

    def send(self, *a, **k):
        self.payload_calls += 1
        raise AssertionError("preflight must never send data")

    def sendall(self, *a, **k):
        self.payload_calls += 1
        raise AssertionError("preflight must never send data")

    def sendto(self, *a, **k):
        self.payload_calls += 1
        raise AssertionError("preflight must never send data")

    def recv(self, *a, **k):
        self.payload_calls += 1
        raise AssertionError("preflight must never receive data")

    def close(self):
        self.closed = True


def _make_fixture(tmp: Path) -> tuple[Path, Path, str, str]:
    model_text = (
        "Plecs {\n"
        '  Name "LLC16K"\n'
        '  Version "4.7"\n'
        '  CircuitModel "ContStateSpace"\n'
        '  StartTime "0.0"\n'
        '  TimeSpan "0.0012"\n'
        '  Solver "radau"\n'
        "}\n"
        '"na3 = 2.0;\\n"\n'
        '"nb3 = 2.0;\\n"\n'
        '"V_DC = 48;\\n"\n'
    )
    model_path = tmp / "LLC16K.plecs"
    model_path.write_text(model_text, encoding="utf-8")
    model_sha = _sha256(model_path)
    seed = {
        "model": model_sha,
        "jobs": [
            [
                "eqA48_5",
                1.2,
                {
                    "V_DC": 48,
                    "labHot": 1,
                    "Ctl": 0,
                    "Pdel": 0,
                    "Bus_Td": -1,
                    "R_o": 1.4290964389435337,
                    "Watch_steady": 0.0009,
                    "Watch_step": 0.0009,
                },
            ]
        ],
    }
    seed_path = tmp / "seed.json"
    seed_path.write_text(json.dumps(seed), encoding="utf-8")
    return model_path, seed_path, model_sha, _sha256(seed_path)


def _fixture_plan(tmp: Path, **kwargs):
    model_path, seed_path, msha, ssha = _make_fixture(tmp)
    plan = pc.plan_steady_window_run(
        None,
        root=tmp,
        model_path=model_path,
        seed_path=seed_path,
        expected_model_sha256=msha,
        expected_seed_sha256=ssha,
        temp_root=tmp / "temp_root",
        **kwargs,
    )
    return plan, model_path, seed_path, msha


def _periodic_waveform(n_complete_cycles: int, spc: int = 256, f: float = 100e3, signal_fn=None, params_extra=None):
    """Waveform spanning n+1 periods with a 0/1 gate -> exactly n complete cycles."""
    T = 1.0 / f
    n_periods = n_complete_cycles + 1
    t = np.linspace(0.0, n_periods * T, n_periods * spc + 1)
    phase = 2.0 * np.pi * f * t
    gate = np.where(((t / T) % 1.0) < 0.5, 1.0, 0.0)
    values = signal_fn(t, phase) if signal_fn is not None else {}
    values["GH"] = gate
    params = {"V_DC": 48.0, "na3": 2.0, "nb3": 4.0}
    if params_extra:
        params.update(params_extra)
    return t, values, params


def _llc_like_signal(t, phase):
    return {
        "Ir_A": 2.0 + 3.0 * np.sin(phase),
        "Im_A": 1.0 + np.cos(phase),
        "Ia_A": 2.0 + 6.0 * np.sin(phase) - 2.0 * np.cos(phase),
        "Ib_A": np.zeros_like(phase),
        "Vp_V": np.full_like(phase, 20.0),
        "Iin_A": 2.0 + 0.5 * np.sin(phase),
        "Vload_V": np.full_like(phase, 12.0),
        "Iload_A": np.full_like(phase, 8.0),
    }


def _mock_plcs_waveform(n_points: int = 20001, signal_count: int = 53, start: float = 0.0008, end: float = 0.0012):
    """Stationary 125 kHz (50 cycles over 0.4 ms) synthetic 53-column PLECS-shaped wave."""
    t = np.linspace(start, end, n_points)
    idx = np.arange(n_points)
    period_samples = 400  # 125 kHz at 20 ns
    gate = np.where(((idx + 200) % period_samples) < 200, 1.0, 0.0)
    phase = 2.0 * np.pi * (idx % period_samples) / float(period_samples)
    vals = np.zeros((n_points, signal_count), dtype=float)
    vals[:, 0] = 5.0 * np.sin(phase)          # Ir_A
    vals[:, 1] = 1.0 * np.sin(phase)          # Im_A -> Ip = 4 sin
    vals[:, 6] = 6.0 * np.sin(phase)          # Ia_A (na3 = 2 -> 3 sin)
    vals[:, 7] = -2.0 * np.sin(phase)         # Ib_A (nb3 = 2 -> -1 sin; KCL 4-3-1=0)
    vals[:, 8] = 2.0 + 0.2 * np.sin(phase)    # Iin_A
    vals[:, 12] = gate                         # GH
    vals[:, 51] = 12.0                         # Vload_V
    vals[:, 52] = 8.0                          # Iload_A
    return t, vals, gate


class StudioPlecsPreflightTests(unittest.TestCase):
    def _calls_kwargs(self, tmp, model_path, seed_path, msha, ssha, **overrides):
        listening = overrides.pop("listening", True)
        sockets: list[_FakeSocket] = []

        def factory(*_a, **_k):
            sock = _FakeSocket(listening)
            sockets.append(sock)
            return sock

        kwargs = dict(
            root=tmp,
            model_path=model_path,
            seed_path=seed_path,
            temp_root=tmp / "temp_root",
            socket_factory=factory,
            process_lister=lambda: {
                "available": True,
                "processes": {"plecs.exe": [{"pid": 4242, "name": "PLECS.exe", "memory": "100 K"}]},
            },
            memory_reader=lambda: {"ok": True, "available_gb": 8.0, "total_gb": 16.0, "source": "mock"},
            disk_reader=lambda p: {"ok": True, "free_gb": 25.0, "path": str(p)},
            expected_model_sha256=msha,
            expected_seed_sha256=ssha,
        )
        kwargs.update(overrides)
        return kwargs, sockets

    def test_preflight_ready_structure_no_rpc_no_process_control(self):
        with tempfile.TemporaryDirectory(prefix="pm13_pf_") as td:
            tmp = Path(td)
            model_path, seed_path, msha, ssha = _make_fixture(tmp)
            kwargs, sockets = self._calls_kwargs(tmp, model_path, seed_path, msha, ssha)
            install = {
                "found": True,
                "version": "4.7.5",
                "primary_executable": r"D:\PLECS\PLECS.exe",
                "server_executable": None,
                "executable_paths": [r"D:\PLECS\PLECS.exe"],
                "roots_checked": [r"D:\PLECS"],
                "launch_attempted": False,
            }
            with mock.patch.object(pc, "_discover_plecs_installation", return_value=install), mock.patch.object(
                pc.plecs_adapter,
                "probe_plecs_rpc_config",
                return_value={"state": "enabled", "enabled": True, "port": 1080, "registry_key": "mock", "source": "mock"},
            ), mock.patch.object(
                pc.plecs_adapter, "call_plecs_rpc", side_effect=AssertionError("preflight must never call RPC")
            ):
                res = pc.preflight_plecs(**kwargs)
            _strict_json(res)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "READY_FOR_AUTHORIZED_LIVE_RUN")
            self.assertEqual(res["hardware"], "NOT_RELEASED")
            self.assertIs(res["read_only"], True)
            self.assertIs(res["rpc_called"], False)
            self.assertIs(res["launch_attempted"], False)
            self.assertIs(res["process_control_attempted"], False)
            self.assertTrue(res["model"]["matches_expected"])
            self.assertTrue(res["seed"]["matches_expected"])
            self.assertEqual(res["seed"]["case"], "eqA48_5")
            self.assertEqual(res["seed"]["case_duration_ms"], 1.2)
            self.assertEqual(res["environment"]["port"]["port"], 1080)
            self.assertEqual(res["environment"]["port"]["state"], "LISTENING")
            self.assertEqual(len(sockets), 1)
            self.assertTrue(sockets[0].closed)
            self.assertEqual(sockets[0].payload_calls, 0)
            self.assertEqual(sockets[0].addr, ("127.0.0.1", 1080))
            names = {c["name"]: c for c in res["checks"]}
            for expected in (
                "plecs_installation",
                "model_source_sha256",
                "seed_eqA48_5_sha256",
                "port_1080_listening",
                "plecs_processes",
                "unresolved_pending_markers",
                "memory_available",
                "disk_free",
            ):
                self.assertIn(expected, names)
            self.assertEqual(names["port_1080_listening"]["status"], "PASS")
            self.assertEqual(names["memory_available"]["status"], "PASS")
            self.assertEqual(res["existing"]["pending_markers"], [])

    def test_preflight_port_closed_is_blocked_not_exception(self):
        with tempfile.TemporaryDirectory(prefix="pm13_pf_") as td:
            tmp = Path(td)
            model_path, seed_path, msha, ssha = _make_fixture(tmp)
            kwargs, sockets = self._calls_kwargs(tmp, model_path, seed_path, msha, ssha, listening=False)
            install = {"found": True, "version": "4.7.5", "primary_executable": r"D:\PLECS\PLECS.exe", "server_executable": None, "executable_paths": [r"D:\PLECS\PLECS.exe"], "roots_checked": [], "launch_attempted": False}
            with mock.patch.object(pc, "_discover_plecs_installation", return_value=install), mock.patch.object(
                pc.plecs_adapter, "probe_plecs_rpc_config", return_value={"state": "unknown", "enabled": False, "port": None}
            ):
                res = pc.preflight_plecs(**kwargs)
            _strict_json(res)
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "BLOCKED")
            self.assertIn("port_1080_listening", res["failed_required_checks"])
            self.assertEqual(res["environment"]["port"]["state"], "CLOSED")
            self.assertTrue(any("1080" in d for d in res["diagnostics"]))

    def test_preflight_missing_model_and_seed_graceful(self):
        with tempfile.TemporaryDirectory(prefix="pm13_pf_") as td:
            tmp = Path(td)
            kwargs, _sockets = self._calls_kwargs(
                tmp, tmp / "missing.plecs", tmp / "missing_seed.json", "a" * 64, "b" * 64, listening=False
            )
            install = {"found": True, "version": "4.7.5", "primary_executable": r"D:\PLECS\PLECS.exe", "server_executable": None, "executable_paths": [r"D:\PLECS\PLECS.exe"], "roots_checked": [], "launch_attempted": False}
            with mock.patch.object(pc, "_discover_plecs_installation", return_value=install), mock.patch.object(
                pc.plecs_adapter, "probe_plecs_rpc_config", return_value={"state": "unknown", "enabled": False, "port": None}
            ):
                res = pc.preflight_plecs(**kwargs)
            _strict_json(res)
            self.assertFalse(res["ok"])
            self.assertFalse(res["model"]["exists"])
            self.assertEqual(res["model"]["error"], "file_not_found")
            self.assertIn("model_source_sha256", res["failed_required_checks"])
            self.assertIn("seed_eqA48_5_sha256", res["failed_required_checks"])
            self.assertIn("port_1080_listening", res["failed_required_checks"])

    def test_preflight_sha_mismatch_and_pending_marker_block(self):
        with tempfile.TemporaryDirectory(prefix="pm13_pf_") as td:
            tmp = Path(td)
            model_path, seed_path, _msha, _ssha = _make_fixture(tmp)
            pending = tmp / "artifacts/experiments/PM020-20261229-01a2c024/runs/plecs/x/y/pending.json"
            pending.parent.mkdir(parents=True)
            pending.write_text("{}", encoding="utf-8")
            kwargs, _sockets = self._calls_kwargs(tmp, model_path, seed_path, "0" * 64, "1" * 64)
            install = {"found": False, "version": None, "primary_executable": None, "server_executable": None, "executable_paths": [], "roots_checked": [], "launch_attempted": False}
            with mock.patch.object(pc, "_discover_plecs_installation", return_value=install), mock.patch.object(
                pc.plecs_adapter, "probe_plecs_rpc_config", return_value={"state": "unknown", "enabled": False, "port": None}
            ):
                res = pc.preflight_plecs(**kwargs)
            _strict_json(res)
            self.assertFalse(res["ok"])
            failed = set(res["failed_required_checks"])
            self.assertIn("plecs_installation", failed)
            self.assertIn("model_source_sha256", failed)
            self.assertIn("seed_eqA48_5_sha256", failed)
            self.assertIn("unresolved_pending_markers", failed)
            self.assertEqual(res["existing"]["pending_markers"], ["artifacts/experiments/PM020-20261229-01a2c024/runs/plecs/x/y/pending.json"])
            # invalid arguments are rejected
            with self.assertRaises(ValueError):
                pc.preflight_plecs(port=0, socket_factory=lambda *a, **k: _FakeSocket(False))
            with self.assertRaises(ValueError):
                pc.preflight_plecs(timeout_s=-1, socket_factory=lambda *a, **k: _FakeSocket(False))


class StudioPlecsCatalogTests(unittest.TestCase):
    def test_catalog_real_evidence_numbers_and_status(self):
        cat = pc.catalog_plecs_evidence()
        _strict_json(cat)
        self.assertEqual(cat["hardware"], "NOT_RELEASED")
        self.assertIs(cat["read_only"], True)
        self.assertIs(cat["rpc_called"], False)
        self.assertEqual(cat["status"], "COMPLETE")
        self.assertEqual(cat["missing"], [])
        h = cat["hot_start"]
        self.assertEqual(h["case"], "eqA48_5")
        self.assertEqual(h["voltage_v"], 48.0)
        self.assertEqual(h["lab_hot"], 1)
        self.assertEqual(h["ctl"], 0)
        self.assertAlmostEqual(h["simulation_duration_ms"], 1.2, places=9)
        self.assertAlmostEqual(h["returned_window_duration_us"], 240.0, places=6)
        self.assertEqual(h["raw_samples"], 12001)
        self.assertEqual(h["cycles"], 16)
        self.assertEqual(h["samples"], 4096)
        self.assertAlmostEqual(h["frequency_hz"], 123915.73729863699, places=6)
        self.assertAlmostEqual(h["pin_w"], 103.95737454197679, places=9)
        self.assertAlmostEqual(h["pout_w"], 99.99490959254186, places=9)
        self.assertAlmostEqual(h["unallocated_w"], 1.2158344072792648, places=9)
        self.assertIs(h["unallocated_is_measured"], False)
        self.assertAlmostEqual(h["max_half_window_drift_pct"], 0.049865559, places=6)
        self.assertAlmostEqual(h["kcl_fraction"], 1.267643555424056e-16, places=20)
        self.assertEqual(h["available_complete_cycles"], 29)
        self.assertEqual(h["raw_rising_edges"], 30)
        t20 = h["task_20plus20"]
        self.assertEqual(t20["required_cycles"], 40)
        self.assertEqual(t20["cycles_per_window"], 20)
        self.assertEqual(t20["shortfall_cycles"], 11)
        self.assertEqual(t20["status"], "UNVERIFIED")
        self.assertIs(t20["evaluable"], False)
        self.assertIs(t20["satisfied"], False)
        self.assertIs(t20["unsatisfiable_with_current_evidence"], True)
        self.assertAlmostEqual(t20["required_duration_us"], 322.79, places=1)
        self.assertEqual(h["task_20plus20_status"], "UNVERIFIED")
        self.assertEqual(h["half_window_check_16_cycles"], "PASS")
        self.assertEqual(h["rpc"]["calls"], ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(h["rpc"]["call_statuses"], ["VERIFIED_LIVE"] * 3)
        self.assertAlmostEqual(h["rpc"]["simulate_runtime_s"], 29.88422559999981, places=6)
        old = cat["old_startup_window"]
        self.assertEqual(old["status"], "REJECTED_UNVERIFIED")
        self.assertIs(cat["old_startup_window_rejected"], True)
        self.assertEqual(old["waveform"]["gh_edges"], 0)
        self.assertEqual(old["waveform"]["complete_cycles"], 0)
        self.assertIs(old["waveform"]["zero_power"], True)
        self.assertEqual(old["waveform"]["pin_w"], 0.0)
        self.assertEqual(old["waveform"]["pout_w"], 0.0)
        self.assertEqual(old["waveform"]["rows"], 1001)
        self.assertEqual(old["summary"]["status"], "UNVERIFIED_LIVE_PARTIAL_WAVEFORM")
        self.assertTrue(any("before_cold_start_gate_drive_enable" in r for r in old["rejection_reasons"]))
        cold = cat["cold_start"]
        self.assertEqual(cold["status"], "UNVERIFIED")
        self.assertIs(cold["verified"], False)
        self.assertIs(cold["cold_start_verified"], False)
        self.assertEqual(len(cold["failed_attempts"]), 3)
        self.assertEqual(cat["temperature_c"], 20.0)
        self.assertTrue(any(g["id"] == "GAP-20PLUS20" for g in cat["gaps"]))

    def test_catalog_missing_files_graceful(self):
        with tempfile.TemporaryDirectory(prefix="pm13_cat_") as td:
            cat = pc.catalog_plecs_evidence(root=td)
            _strict_json(cat)
            self.assertTrue(cat["ok"])
            self.assertEqual(cat["status"], "MISSING")
            self.assertGreater(len(cat["missing"]), 3)
            self.assertEqual(cat["hot_start"]["status"], "MISSING")
            self.assertIsNone(cat["hot_start"]["frequency_hz"])
            self.assertIsNone(cat["hot_start"]["available_complete_cycles"])
            self.assertEqual(cat["old_startup_window"]["status"], "MISSING")
            self.assertIsNone(cat["old_startup_window_rejected"])
            self.assertEqual(cat["cold_start"]["status"], "UNVERIFIED")
            self.assertIs(cat["cold_start"]["verified"], False)

    def test_catalog_partial_evidence_harmonics_only(self):
        # wave.npz removed, result/rpc/old files remain -> hot_start PARTIAL with 16-cycle fallback cycles
        with tempfile.TemporaryDirectory(prefix="pm13_cat_") as td:
            tmp = Path(td)
            analysis_dst = tmp / pc.ANALYSIS_REL
            run_dst = tmp / pc.RUN_REL
            live_dst = tmp / pc.PLECS_LIVE_REL
            analysis_dst.mkdir(parents=True)
            live_dst.mkdir(parents=True)
            shutil.copy2(ANALYSIS_DIR / "result.json", analysis_dst / "result.json")
            shutil.copy2(ANALYSIS_DIR / "harmonics.json", analysis_dst / "harmonics.json")
            # no wave.npz / rpc.json / job.json
            (tmp / pc.CAMPAIGN_REL).parent.mkdir(parents=True)
            shutil.copy2(ROOT / pc.CAMPAIGN_REL, tmp / pc.CAMPAIGN_REL)
            cat = pc.catalog_plecs_evidence(root=tmp)
            _strict_json(cat)
            self.assertEqual(cat["status"], "PARTIAL")
            self.assertEqual(cat["hot_start"]["status"], "PARTIAL")
            self.assertEqual(cat["hot_start"]["available_complete_cycles"], 16)
            self.assertEqual(cat["hot_start"]["task_20plus20_status"], "UNVERIFIED")
            self.assertTrue(any("wave.npz" in m for m in cat["missing"]))


class StudioPlecsWaveformTests(unittest.TestCase):
    def test_sine_50_periods_auto_zero_crossing_gives_20plus20_pass(self):
        f = 100e3
        T = 1.0 / f
        spc = 256
        t = np.linspace(0.0, 50.0 * T, 50 * spc + 1)
        sig = 10.0 * np.sin(2.0 * np.pi * f * t)
        res = pc.validate_waveform_arrays(t, sig, cycles=16, samples_per_cycle=spc)
        _strict_json(res)
        self.assertGreaterEqual(res["available_complete_cycles"], 40)
        # zero-crossing with +/-2%-span hysteresis: 50 periods give 48 complete cycles (>=40)
        self.assertEqual(res["available_complete_cycles"], 48)
        self.assertEqual(res["cycles_used"], 16)
        self.assertEqual(res["task_20plus20_status"], "PASS")
        task = res["task_20plus20"]
        self.assertIs(task["evaluable"], True)
        self.assertIs(task["satisfied"], True)
        self.assertIs(task["unsatisfiable"], False)
        self.assertEqual(task["required_cycles"], 40)
        self.assertEqual(task["deficit_cycles"], 0)
        self.assertIsNotNone(task["windows"])
        self.assertEqual(task["windows"]["a"]["cycles"], 20)
        self.assertEqual(task["windows"]["b"]["cycles"], 20)
        self.assertIs(task["windows"]["consecutive_non_overlapping"], True)
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(res["half_window_check"], "PASS")
        self.assertIs(res["old_startup_window_rejected"], False)
        self.assertLess(res["max_half_window_drift_pct"], 1.0)
        self.assertAlmostEqual(res["frequency_hz"], f, delta=1.0)
        self.assertAlmostEqual(res["signals"]["signal_1"]["rms"], 10.0 / math.sqrt(2.0), delta=0.01)
        self.assertAlmostEqual(res["signals"]["signal_1"]["mean"], 0.0, delta=0.01)
        self.assertIn("zero_crossing", res["gate_detection"]["mode"])

    def test_29_complete_cycles_is_unverified_unsatisfiable(self):
        t, values, params = _periodic_waveform(29, signal_fn=_llc_like_signal)
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16, samples_per_cycle=256)
        _strict_json(res)
        self.assertEqual(res["available_complete_cycles"], 29)
        self.assertEqual(res["cycles_used"], 16)
        self.assertEqual(res["task_20plus20_status"], "UNVERIFIED")
        task = res["task_20plus20"]
        self.assertEqual(task["required_cycles"], 40)
        self.assertEqual(task["deficit_cycles"], 11)
        self.assertIs(task["evaluable"], False)
        self.assertIs(task["satisfied"], False)
        self.assertIs(task["unsatisfiable"], True)
        self.assertEqual(res["status"], "UNVERIFIED")
        self.assertIs(res["old_startup_window_rejected"], False)
        self.assertEqual(res["half_window_check"], "PASS")
        self.assertAlmostEqual(res["frequency_hz"], 100e3, delta=1.0)

    def test_hand_calculated_rms_mean_power_kcl(self):
        t, values, params = _periodic_waveform(16, spc=256, f=100e3, signal_fn=_llc_like_signal)
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16, samples_per_cycle=256)
        _strict_json(res)
        self.assertEqual(res["available_complete_cycles"], 16)
        self.assertEqual(res["cycles_used"], 16)
        self.assertEqual(res["status"], "UNVERIFIED")  # < 40 cycles
        self.assertEqual(res["half_window_check"], "PASS")
        s = res["signals"]
        self.assertAlmostEqual(s["Ir_A"]["mean"], 2.0, delta=5e-3)
        self.assertAlmostEqual(s["Ir_A"]["rms"], math.sqrt(8.5), delta=5e-3)
        self.assertAlmostEqual(s["Im_A"]["mean"], 1.0, delta=5e-3)
        self.assertAlmostEqual(s["Im_A"]["rms"], math.sqrt(1.5), delta=5e-3)
        self.assertAlmostEqual(s["Ip_A"]["mean"], 1.0, delta=5e-3)
        self.assertAlmostEqual(s["Ip_A"]["rms"], math.sqrt(6.0), delta=5e-3)
        self.assertAlmostEqual(s["Ia_A"]["mean"], 2.0, delta=5e-3)
        self.assertAlmostEqual(s["Ia_A"]["rms"], math.sqrt(24.0), delta=5e-3)
        self.assertAlmostEqual(s["Ib_A"]["rms"], 0.0, places=9)
        self.assertAlmostEqual(s["Vp_V"]["mean"], 20.0, delta=1e-9)
        self.assertAlmostEqual(s["Va_V"]["mean"], 10.0, delta=1e-9)
        self.assertAlmostEqual(s["Vb_V"]["mean"], -5.0, delta=1e-9)
        self.assertAlmostEqual(s["Iin_A"]["mean"], 2.0, delta=5e-3)
        self.assertAlmostEqual(s["Iin_A"]["rms"], math.sqrt(4.125), delta=5e-3)
        p = res["power"]
        self.assertAlmostEqual(p["pin_w"], 96.0, delta=0.05)
        self.assertAlmostEqual(p["pout_w"], 96.0, places=9)
        self.assertAlmostEqual(p["efficiency_pct"], 100.0, places=6)
        self.assertAlmostEqual(p["t1_in_w"], 20.0, delta=0.05)
        self.assertAlmostEqual(p["t1_out_w"], 20.0, delta=0.05)
        self.assertLess(p["t1_balance_fraction"], 1e-9)
        self.assertEqual(p["v_dc_v"], 48.0)
        self.assertIs(p["v_dc_assumed"], False)
        kcl = res["kcl"]
        self.assertIs(kcl["available"], True)
        self.assertLess(kcl["fraction"], 1e-12)
        self.assertAlmostEqual(res["frequency_hz"], 100e3, delta=1.0)
        self.assertAlmostEqual(s["Ir_A"]["drift_pct"], 0.0, delta=1e-3)

    def test_kcl_nonzero_counterexample_detected(self):
        def bad_sig(t, phase):
            d = _llc_like_signal(t, phase)
            d["Ia_A"] = d["Ia_A"] + 1.0  # violates Ip - Ia/na3 + Ib/nb3 = 0
            return d

        t, values, params = _periodic_waveform(16, signal_fn=bad_sig)
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16)
        kcl = res["kcl"]
        self.assertIs(kcl["available"], True)
        # residual = -1/na3 = -0.5 A; rms(Ip) = sqrt(6)
        self.assertAlmostEqual(kcl["residual_rms_a"], 0.5, delta=1e-3)
        self.assertAlmostEqual(kcl["fraction"], 0.5 / math.sqrt(6.0), delta=1e-3)

    def test_harmonics_complex_phasors_and_thd(self):
        def two_tone(t, phase):
            return {"Ir_A": 5.0 * np.sin(phase) + 1.0 * np.sin(3.0 * phase + 0.5)}

        t, values, params = _periodic_waveform(16, signal_fn=two_tone)
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16, samples_per_cycle=256, max_harmonic=15)
        h = res["harmonics"]
        self.assertTrue(h["available"])
        self.assertAlmostEqual(h["fundamental_hz"], 100e3, delta=1.0)
        sig_h = h["signals"]["Ir_A"]
        fund = sig_h["fundamental"]
        self.assertEqual(fund["order"], 1)
        self.assertAlmostEqual(fund["rms_a"], 5.0 / math.sqrt(2.0), delta=0.01)
        self.assertAlmostEqual(fund["phase_rad"], -math.pi / 2.0, delta=0.05)
        self.assertAlmostEqual(fund["complex_rms"]["re"], fund["rms_a"] * math.cos(fund["phase_rad"]), places=9)
        self.assertAlmostEqual(fund["complex_rms"]["im"], fund["rms_a"] * math.sin(fund["phase_rad"]), places=9)
        orders = {o["order"]: o for o in sig_h["orders"]}
        self.assertEqual(sorted(orders), list(range(2, 16)))
        self.assertAlmostEqual(orders[3]["rms_a"], 1.0 / math.sqrt(2.0), delta=0.01)
        self.assertAlmostEqual(orders[3]["phase_rad"], 0.5 - math.pi / 2.0, delta=0.06)
        self.assertAlmostEqual(orders[3]["relative_to_fundamental"], 0.2, delta=0.01)
        self.assertAlmostEqual(sig_h["thd_2_to_k"], 0.2, delta=0.005)
        self.assertLess(sig_h["parseval_rel_error"], 1e-9)
        self.assertAlmostEqual(sig_h["dc"], 0.0, delta=0.01)

    def test_zero_edge_zero_power_startup_window_rejected(self):
        t = np.linspace(0.0, 0.0002, 1001)
        z = np.zeros_like(t)
        values = {
            "Ir_A": z,
            "Im_A": z,
            "Ia_A": z,
            "Ib_A": z,
            "Iin_A": z,
            "Vload_V": z,
            "Iload_A": z,
            "GH": z,
        }
        params = {"V_DC": 48.0, "na3": 2.0, "nb3": 4.0, "Pdel": 0.003222857142857143, "labHot": 0}
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16)
        _strict_json(res)
        self.assertEqual(res["status"], "REJECTED")
        self.assertIs(res["old_startup_window_rejected"], True)
        self.assertEqual(res["available_complete_cycles"], 0)
        self.assertEqual(res["cycles_used"], 0)
        self.assertEqual(res["task_20plus20_status"], "UNVERIFIED")
        task = res["task_20plus20"]
        self.assertIs(task["evaluable"], False)
        self.assertIs(task["satisfied"], False)
        self.assertIs(task["unsatisfiable"], True)
        reasons = set(res["rejection_reasons"])
        self.assertIn("no_complete_switching_cycles", reasons)
        self.assertIn("zero_or_negative_pin", reasons)
        self.assertIn("zero_or_negative_pout", reasons)
        self.assertIn("no_switching_activity", reasons)
        self.assertIn("window_before_gate_drive_enable", reasons)
        self.assertIn("old_0p2ms_startup_partial_window", reasons)
        self.assertIs(res["usable_for_steady_analysis"], False)

    def test_gate_edges_but_zero_power_startup_rejected(self):
        def dead_sig(t, phase):
            z = np.zeros_like(phase)
            return {"Ir_A": z, "Ia_A": z, "Ib_A": z, "Iin_A": z, "Vload_V": z, "Iload_A": z}

        t, values, params = _periodic_waveform(29, signal_fn=dead_sig, params_extra={"Pdel": 0.003222857142857143, "labHot": 0})
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16)
        self.assertEqual(res["status"], "REJECTED")
        self.assertIs(res["old_startup_window_rejected"], True)
        self.assertGreater(res["available_complete_cycles"], 0)
        reasons = set(res["rejection_reasons"])
        self.assertIn("zero_or_negative_pin", reasons)
        self.assertIn("zero_or_negative_pout", reasons)
        self.assertIn("window_before_gate_drive_enable", reasons)
        self.assertEqual(res["task_20plus20_status"], "UNVERIFIED")

    def test_half_window_drift_numeric_and_fail(self):
        f = 100e3
        T = 1.0 / f
        t, values, params = _periodic_waveform(16, f=f, signal_fn=lambda t, ph: {})
        amp = np.where(t < 9.0 * T, 10.0, 11.0)
        values["Ir_A"] = amp * np.sin(2.0 * np.pi * f * t)
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16, samples_per_cycle=256)
        expected_drift_pct = abs(11.0 - 10.0) / math.sqrt((100.0 + 121.0) / 2.0) * 100.0
        self.assertAlmostEqual(res["max_half_window_drift_pct"], expected_drift_pct, delta=0.05)
        self.assertAlmostEqual(res["signals"]["Ir_A"]["first_half"], 10.0 / math.sqrt(2.0), delta=0.02)
        self.assertAlmostEqual(res["signals"]["Ir_A"]["second_half"], 11.0 / math.sqrt(2.0), delta=0.02)
        self.assertEqual(res["half_window_check"], "FAIL")
        self.assertEqual(res["status"], "UNVERIFIED")  # still <40 cycles
        self.assertEqual(res["task_20plus20_status"], "UNVERIFIED")

    def test_20plus20_fail_on_amplitude_step(self):
        f = 100e3
        T = 1.0 / f
        t, values, params = _periodic_waveform(49, f=f, signal_fn=lambda t, ph: {})
        amp = np.where(t < 30.0 * T, 10.0, 11.0)
        values["Ir_A"] = amp * np.sin(2.0 * np.pi * f * t)
        res = pc.validate_waveform_arrays(t, values, params=params, cycles=16, samples_per_cycle=256)
        _strict_json(res)
        self.assertEqual(res["available_complete_cycles"], 49)
        self.assertEqual(res["task_20plus20_status"], "FAIL")
        task = res["task_20plus20"]
        self.assertIs(task["evaluable"], True)
        self.assertIs(task["satisfied"], False)
        self.assertAlmostEqual(task["max_winding_rms_change_pct"], 100.0 / 10.5, delta=0.15)
        self.assertEqual(task["status"], "FAIL")
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["half_window_check"], "PASS")  # last 16 cycles all amp 11
        self.assertIn("Ir_A", task["failed_signals"])

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            pc.validate_waveform_arrays([0.0, 1.0], [1.0, 2.0], cycles=0)
        with self.assertRaises(ValueError):
            pc.validate_waveform_arrays([0.0, 1.0], [1.0, 2.0], samples_per_cycle=4)
        with self.assertRaises(ValueError):
            pc.validate_waveform_arrays([0.0, 0.0, 1.0], [1.0, 2.0, 3.0])
        with self.assertRaises(ValueError):
            pc.validate_waveform_arrays([0.0, 1.0, 2.0], [1.0, float("nan"), 3.0])
        with self.assertRaises(ValueError):
            pc.validate_waveform_arrays([0.0, 1.0, 2.0], [1.0, 2.0])
        with self.assertRaises(ValueError):
            pc.validate_waveform_arrays([], [])
        with self.assertRaises(ValueError):
            pc.validate_waveform_arrays([[0.0, 1.0], [1.0, 2.0]], [1.0, 2.0])
        with self.assertRaises(ValueError):
            pc.assess_steady_window({"foo": 1})
        with self.assertRaises(ValueError):
            pc.assess_steady_window(123)
        with self.assertRaises((ValueError, OSError)):
            pc.assess_steady_window(ROOT / "does_not_exist_plecs_wave.npz")
        with self.assertRaises(ValueError):
            pc.assess_steady_window({"t": [0.0, 1.0], "values": [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]], "signal_names": ["a"]})

    def test_real_evidence_result_json_npz_and_summary(self):
        res_path = pc.assess_steady_window(ANALYSIS_DIR / "result.json", cycles=16, samples_per_cycle=256)
        _strict_json(res_path)
        self.assertEqual(res_path["source_kind"], "analysis_summary_with_linked_waveform")
        self.assertEqual(res_path["status"], "UNVERIFIED")
        self.assertEqual(res_path["available_complete_cycles"], 29)
        self.assertEqual(res_path["cycles_used"], 16)
        self.assertAlmostEqual(res_path["frequency_hz"], 123915.73729863699, places=6)
        self.assertAlmostEqual(res_path["max_half_window_drift_pct"], 0.049865559, delta=2e-4)
        self.assertAlmostEqual(res_path["power"]["pin_w"], 103.95737454197679, places=6)
        self.assertAlmostEqual(res_path["power"]["pout_w"], 99.99490959254186, places=5)
        self.assertLess(res_path["kcl"]["fraction"], 1e-12)
        self.assertEqual(res_path["half_window_check"], "PASS")
        self.assertEqual(res_path["task_20plus20_status"], "UNVERIFIED")
        self.assertIs(res_path["task_20plus20"]["evaluable"], False)
        self.assertEqual(res_path["task_20plus20"]["deficit_cycles"], 11)
        self.assertIs(res_path["old_startup_window_rejected"], False)

        res_npz = pc.assess_steady_window(WAVE_NPZ, cycles=16, samples_per_cycle=256, params={"V_DC": 48.0, "na3": 2.2472258528184392, "nb3": 2.240889653957258})
        self.assertEqual(res_npz["available_complete_cycles"], 29)
        self.assertEqual(res_npz["cycles_used"], 16)
        self.assertAlmostEqual(res_npz["max_half_window_drift_pct"], 0.049865559, delta=2e-4)
        self.assertEqual(res_npz["task_20plus20_status"], "UNVERIFIED")
        h = res_npz["harmonics"]["signals"]
        self.assertAlmostEqual(h["Ir_A"]["fundamental"]["rms_a"], 5.205812397502288, delta=1e-5)
        self.assertAlmostEqual(h["Ir_A"]["thd_2_to_k"], 0.13425622140108917, delta=1e-6)
        self.assertEqual(len(h["Ir_A"]["orders"]), 14)
        self.assertAlmostEqual(h["Ia_A"]["thd_2_to_k"], 0.587090, delta=1e-4)

        summary = json.loads((ANALYSIS_DIR / "result.json").read_text(encoding="utf-8"))
        res_sum = pc.assess_steady_window(summary, cycles=16, samples_per_cycle=256)
        _strict_json(res_sum)
        self.assertEqual(res_sum["source_kind"], "analysis_summary")
        self.assertEqual(res_sum["available_complete_cycles"], 16)
        self.assertEqual(res_sum["cycles_used"], 16)
        self.assertEqual(res_sum["status"], "UNVERIFIED")
        self.assertAlmostEqual(res_sum["max_half_window_drift_pct"], 0.04986555904970423, places=6)
        self.assertEqual(res_sum["half_window_check"], "PASS")
        self.assertEqual(res_sum["task_20plus20_status"], "UNVERIFIED")
        self.assertEqual(res_sum["task_20plus20"]["deficit_cycles"], 24)
        self.assertAlmostEqual(res_sum["power"]["pin_w"], 103.95737454197679, places=6)
        self.assertIs(res_sum["power"]["unallocated_is_measured"], False)

    def test_real_old_0p2ms_csv_rejected(self):
        res = pc.assess_steady_window(OLD_CSV, cycles=16)
        _strict_json(res)
        self.assertEqual(res["status"], "REJECTED")
        self.assertIs(res["old_startup_window_rejected"], True)
        self.assertEqual(res["available_complete_cycles"], 0)
        self.assertEqual(res["task_20plus20_status"], "UNVERIFIED")
        self.assertIs(res["task_20plus20"]["unsatisfiable"], True)
        self.assertIn("no_complete_switching_cycles", res["rejection_reasons"])
        self.assertIn("old_0p2ms_startup_partial_window", res["rejection_reasons"])
        self.assertEqual(res["window"]["t_end_s"], 0.0002)

    def test_assess_window_dict_shapes(self):
        # 18001 pts at 20 ns = 0.36 ms = 45 cycles of 125 kHz; 45 rising edges -> 44 complete cycles >= 40
        t, vals, gate = _mock_plcs_waveform(n_points=18001, signal_count=53, start=0.00084, end=0.0012)
        res = pc.validate_waveform_arrays(t, vals, params={"V_DC": 48.0, "na3": 2.0, "nb3": 2.0}, cycles=16, samples_per_cycle=256)
        self.assertGreaterEqual(res["available_complete_cycles"], 40)
        self.assertEqual(res["task_20plus20_status"], "PASS")
        self.assertEqual(res["status"], "PASS")
        # column-major orientation accepted
        res_t = pc.validate_waveform_arrays(t, vals.T, params={"V_DC": 48.0, "na3": 2.0, "nb3": 2.0}, cycles=16)
        self.assertEqual(res_t["available_complete_cycles"], res["available_complete_cycles"])
        # dict raw PLECS form + assess_steady_window
        res_dict = pc.assess_steady_window({"Time": t, "Values": vals.T}, cycles=16, params={"V_DC": 48.0, "na3": 2.0, "nb3": 2.0})
        self.assertEqual(res_dict["task_20plus20_status"], "PASS")
        # explicit signals mapping via indices
        res_map = pc.validate_waveform_arrays(
            t,
            vals,
            signals={"Ir_A": 0, "Im_A": 1, "Ia_A": 6, "Ib_A": 7, "Iin_A": 8, "GH": 12, "Vload_V": 51, "Iload_A": 52},
            params={"V_DC": 48.0, "na3": 2.0, "nb3": 2.0},
            cycles=16,
        )
        self.assertEqual(res_map["task_20plus20_status"], "PASS")
        self.assertIs(res_map["kcl"]["available"], True)
        self.assertLess(res_map["kcl"]["fraction"], 1e-9)


class StudioPlecsCosimTests(unittest.TestCase):
    @staticmethod
    def _project(temp_c: float = 85.0):
        return {
            "id": "PM020-TEST",
            "operating_point": {"v_dc_v": 48.0, "temperature_c": temp_c, "drive_hz": 100000.0, "load_ohm": 1.2},
            "material": {"temperature_c": temp_c, "sigma_s_m": 58000000.0},
            "plecs": {"drive_hz": 100000.0},
        }

    @staticmethod
    def _explicit_plecs_result(freq: float = 100000.0):
        currents = {}
        for name, rms0 in (("Ir_A", 5.0), ("Ia_A", 4.0), ("Ib_A", 3.0)):
            fund_rms = rms0 * 0.95
            harmonics = []
            for k in range(2, 16):
                amp = 0.0 if k > 3 else 0.2 / (k - 1)
                harmonics.append(
                    {
                        "order": k,
                        "frequency_hz": k * freq,
                        "complex_rms": {"re": amp, "im": -0.5 * amp},
                        "rms_a": math.hypot(amp, -0.5 * amp),
                    }
                )
            fund = {
                "order": 1,
                "frequency_hz": freq,
                "rms_a": fund_rms,
                "complex_rms": {"re": fund_rms * 0.8, "im": fund_rms * 0.6},
            }
            currents[name] = {"rms_a": rms0, "dc_a": 0.0, "fundamental": fund, "harmonics": harmonics, "thd_2_15": 0.1}
        return {"frequency_hz": freq, "temperature_c": 85.0, "currents": currents}

    @staticmethod
    def _maxwell_result():
        return {
            "source": "synthetic Maxwell 3D research result (unit-test fixture)",
            "status": "SOLVED_UNVERIFIED_TEST",
            "is_solved": True,
            "temperature_c": 85.0,
            "frequency_hz": 100000.0,
            "Lm": {"value": 100.0, "unit": "uH"},
            "leakage_inductance_h": 5.0e-6,
            "windings": {
                "primary": {"R_dc_mohm": 15.0, "R_ac_mohm": 30.0, "F_R": 2.0, "frequency_hz": 100000.0},
                "secondary_a": {
                    "R_dc": {"value": 4.0, "unit": "mohm"},
                    "R_ac": {"value": 8.0, "unit": "mohm"},
                    "F_R": 2.0,
                    "frequency_hz": 100000.0,
                },
                "secondary_b": {"R_dc": 0.004, "R_ac": 0.008, "F_R": 2.0, "frequency_hz": 100000.0},
            },
            "ports": ["primary_top", "secondary_a_top", "secondary_b_top"],
        }

    def test_cosim_default_existing_evidence_and_missing_maxwell(self):
        res = pc.build_cosim_exchange({"id": "PM020", "material": {"temperature_c": 20.0}, "operating_point": {"v_dc_v": 48.0}})
        _strict_json(res)
        self.assertEqual(res["hardware"], "NOT_RELEASED")
        self.assertEqual(res["status"], "UNVERIFIED")  # Maxwell side missing
        p2m = res["plecs_to_maxwell"]
        self.assertEqual(p2m["status"], "AVAILABLE")
        self.assertEqual(p2m["missing"], [])
        self.assertAlmostEqual(p2m["frequency_hz"], 123915.73729863699, places=6)
        self.assertEqual(p2m["temperature_c"], 20.0)
        self.assertEqual(p2m["operating_condition"]["v_dc_v"], 48.0)
        cur = p2m["excitation_currents"]
        for name in ("Ir_A", "Ia_A", "Ib_A"):
            self.assertIn(name, cur)
            e = cur[name]
            self.assertIsInstance(e["rms_a"], float)
            self.assertIsInstance(e["fundamental"]["complex_rms"]["re"], float)
            self.assertEqual(len(e["harmonics_2_to_15"]), 14)
            self.assertEqual([h["order"] for h in e["harmonics_2_to_15"]], list(range(2, 16)))
        self.assertAlmostEqual(cur["Ir_A"]["rms_a"], 5.253085400903159, places=5)
        self.assertAlmostEqual(cur["Ia_A"]["rms_a"], 7.103586347316496, places=5)
        self.assertAlmostEqual(cur["Ib_A"]["rms_a"], 7.157995074450169, places=5)
        self.assertAlmostEqual(cur["Ir_A"]["fundamental"]["rms_a"], 5.205812397502288, places=5)
        self.assertAlmostEqual(cur["Ir_A"]["thd_2_15"], 0.13425622140108917, places=5)
        self.assertEqual(p2m["assessment_brief"]["available_complete_cycles"], 29)
        self.assertEqual(p2m["assessment_brief"]["task_20plus20_status"], "UNVERIFIED")
        m2p = res["maxwell_to_plecs"]
        self.assertEqual(m2p["status"], "UNVERIFIED")
        self.assertIs(m2p["available"], False)
        self.assertIn("via/foil coupon", m2p["reason"])
        dr = res["duplicate_risk"]
        self.assertIs(dr["present"], False)
        self.assertEqual(dr["level"], "UNVERIFIED")
        builtins = dr["plecs_model_already_contains"]
        self.assertAlmostEqual(builtins["Lmag3"]["value"], 1.2238751426830944e-05, places=12)
        self.assertAlmostEqual(builtins["R_wp"]["value"], 0.0125, places=9)
        self.assertAlmostEqual(builtins["R_ws"]["value"], 0.00371405, places=9)
        self.assertAlmostEqual(builtins["series_inductance"]["value"], 3.443879520879055e-06, places=12)
        self.assertEqual(dr["policy"], "override_or_loss_post_process_never_add")
        self.assertEqual(res["joint_validation"]["status"], "UNVERIFIED")

    def test_cosim_synthetic_exchange_units_harmonics_and_duplicate_counterexample(self):
        res = pc.build_cosim_exchange(self._project(85.0), self._maxwell_result(), self._explicit_plecs_result())
        _strict_json(res)
        self.assertEqual(res["status"], "READY_FOR_JOINT_REVIEW")
        p2m = res["plecs_to_maxwell"]
        self.assertEqual(p2m["status"], "AVAILABLE")
        self.assertAlmostEqual(p2m["frequency_hz"], 100000.0)
        self.assertEqual(p2m["temperature_c"], 85.0)
        self.assertIs(p2m["operating_condition"]["temperature_assumed_default_20c"], False)
        e = p2m["excitation_currents"]["Ir_A"]
        self.assertEqual(e["rms_a"], 5.0)
        self.assertAlmostEqual(e["fundamental"]["rms_a"], 4.75)
        self.assertAlmostEqual(e["fundamental"]["complex_rms"]["re"], 3.8)
        self.assertAlmostEqual(e["fundamental"]["complex_rms"]["im"], 2.85)
        self.assertEqual(len(e["harmonics_2_to_15"]), 14)
        self.assertEqual(e["harmonics_2_to_15"][0]["order"], 2)
        self.assertAlmostEqual(e["harmonics_2_to_15"][0]["complex_rms"]["re"], 0.2)

        m2p = res["maxwell_to_plecs"]
        self.assertEqual(m2p["status"], "AVAILABLE")
        params = m2p["parameters"]
        self.assertAlmostEqual(params["Lm"]["value"], 1.0e-4, places=12)
        self.assertEqual(params["Lm"]["unit"], "H")
        self.assertEqual(params["leakage_inductance"]["unit"], "H")
        self.assertAlmostEqual(params["leakage_inductance"]["value"], 5.0e-6, places=12)
        w = params["windings"]
        self.assertIn("primary", w)
        self.assertIn("secondary_a", w)
        self.assertIn("secondary_b", w)
        self.assertAlmostEqual(w["primary"]["R_dc"]["value"], 0.015, places=9)
        self.assertAlmostEqual(w["primary"]["R_ac"]["value"], 0.030, places=9)
        self.assertEqual(w["primary"]["R_dc"]["unit"], "ohm")
        self.assertAlmostEqual(w["primary"]["F_R"]["value"], 2.0, places=9)
        self.assertEqual(w["primary"]["frequency_hz"]["unit"], "Hz")
        self.assertAlmostEqual(w["secondary_a"]["R_dc"]["value"], 0.004, places=9)
        self.assertAlmostEqual(w["secondary_a"]["R_ac"]["value"], 0.008, places=9)
        self.assertAlmostEqual(w["secondary_b"]["R_dc"]["value"], 0.004, places=9)
        self.assertEqual(params["ports"]["value"], ["primary_top", "secondary_a_top", "secondary_b_top"])
        self.assertIn("synthetic Maxwell", m2p["source"]["source"])
        self.assertEqual(m2p["source"]["verification"]["temperature_c"], 85.0)

        dr = res["duplicate_risk"]
        self.assertIs(dr["present"], True)
        self.assertEqual(dr["level"], "HIGH")
        self.assertEqual(dr["policy"], "override_or_loss_post_process_never_add")
        checked = {c["parameter"]: c for c in dr["checked_parameters"]}
        self.assertEqual(
            set(checked),
            {"Lm", "leakage_inductance", "primary_winding_resistance", "secondary_winding_resistance"},
        )
        self.assertEqual(checked["Lm"]["plecs_builtin"]["variable"], "Lmag3")
        self.assertEqual(checked["leakage_inductance"]["plecs_builtin"]["variables"], ["L_ext", "Lp3", "L_stray"])
        self.assertEqual(checked["primary_winding_resistance"]["plecs_builtin"]["variable"], "R_wp")
        self.assertEqual(checked["secondary_winding_resistance"]["plecs_builtin"]["variable"], "R_ws")
        for c in checked.values():
            self.assertIs(c["already_in_plecs_model"], True)
            self.assertIs(c["naive_add_double_counts"], True)
            self.assertIn(c["recommended_mode"], ("override_modelvar_or_crosscheck_only", "override_existing_series_path_or_crosscheck_only", "override_modelvar_or_loss_postprocess_replace"))
        counter = dr["double_count_counterexample"]
        plecs_w = counter["plecs_winding_loss_already_in_model_w"]
        self.assertAlmostEqual(plecs_w["total"], 0.7226471625857592, places=6)
        self.assertAlmostEqual(plecs_w["primary"], 0.344936, places=4)
        self.assertAlmostEqual(plecs_w["secondary"], 0.377711, places=4)
        self.assertAlmostEqual(counter["if_maxwell_copper_loss_is_added_on_top_w"]["double_counted_total_w"], 0.722647, places=4)
        self.assertEqual(dr["recommended_modes"]["loss_postprocess"]["replace_terms"], ["R_wp*rms(Ir_A)^2", "R_ws*(rms(Ia_A)^2 + rms(Ib_A)^2)"])
        self.assertIn("不得", dr["forbidden"])
        self.assertEqual(res["joint_validation"]["status"], "CONSISTENT_FOR_REVIEW")

    def test_cosim_missing_data_unverified_graceful(self):
        for plecs_missing in ({}, str(ROOT / "nope_missing_plecs.json"), 12345):
            res = pc.build_cosim_exchange({}, maxwell_result=None, plecs_result=plecs_missing)
            _strict_json(res)
            self.assertEqual(res["status"], "UNVERIFIED")
            self.assertEqual(res["plecs_to_maxwell"]["status"], "UNVERIFIED")
            self.assertEqual(res["plecs_to_maxwell"]["excitation_currents"], {})
            self.assertEqual(res["maxwell_to_plecs"]["status"], "UNVERIFIED")
            self.assertIs(res["duplicate_risk"]["present"], False)
            self.assertEqual(res["duplicate_risk"]["level"], "UNVERIFIED")
            self.assertEqual(res["joint_validation"]["status"], "UNVERIFIED")
        # incomplete Maxwell result (only Lm) -> PARTIAL
        res_partial = pc.build_cosim_exchange({}, maxwell_result={"Lm_h": 1.0e-4}, plecs_result={})
        self.assertEqual(res_partial["maxwell_to_plecs"]["status"], "PARTIAL")
        self.assertIn("windings(R_dc/R_ac/F_R)", res_partial["maxwell_to_plecs"]["missing"])
        self.assertEqual(res_partial["duplicate_risk"]["checked_parameters"][0]["parameter"], "Lm")
        with self.assertRaises(ValueError):
            pc.build_cosim_exchange([])  # type: ignore[arg-type]

    def test_cosim_legacy_harmonics_json_fallback_unverified_fundamental(self):
        res = pc.build_cosim_exchange(
            {"operating_point": {"v_dc_v": 48.0, "temperature_c": 20.0}},
            plecs_result=ANALYSIS_DIR / "harmonics.json",
        )
        _strict_json(res)
        p2m = res["plecs_to_maxwell"]
        self.assertEqual(p2m["status"], "UNVERIFIED")
        # legacy harmonics.json stores order>=2 frequency_hz = order * f0, so f0 is inferred
        self.assertAlmostEqual(p2m["frequency_hz"], 123915.73729863699, places=4)
        self.assertTrue(any("fundamental complex_rms missing" in m for m in p2m["missing"]))
        e = p2m["excitation_currents"]["Ir_A"]
        self.assertIsNone(e["fundamental"]["complex_rms"])
        self.assertEqual(len(e["harmonics_2_to_15"]), 14)
        order3 = next(h for h in e["harmonics_2_to_15"] if h["order"] == 3)
        legacy = json.loads((ANALYSIS_DIR / "harmonics.json").read_text(encoding="utf-8"))["Ir_A"]["harmonics"][1]
        self.assertEqual(legacy["order"], 3)
        self.assertAlmostEqual(order3["rms_a"], legacy["amplitude_rms"], places=9)
        # waveform_analysis y=A cos(wt - phase) -> complex_rms = rms * exp(-j*phase)
        self.assertAlmostEqual(order3["complex_rms"]["re"], legacy["amplitude_rms"] * math.cos(-legacy["phase_rad"]), places=9)
        self.assertAlmostEqual(order3["complex_rms"]["im"], legacy["amplitude_rms"] * math.sin(-legacy["phase_rad"]), places=9)

    def test_cosim_frequency_mismatch_flagged(self):
        mw = self._maxwell_result()
        mw["frequency_hz"] = 400000.0
        for entry in mw["windings"].values():
            entry["frequency_hz"] = 400000.0
        res = pc.build_cosim_exchange(self._project(85.0), mw, self._explicit_plecs_result(100000.0))
        jv = {c["name"]: c for c in res["joint_validation"]["checks"]}
        self.assertEqual(jv["frequency_consistency"]["status"], "FAIL")
        self.assertEqual(res["joint_validation"]["status"], "UNVERIFIED")


class StudioPlecsPlanTests(unittest.TestCase):
    def test_default_plan_structure_cost_hashes_planned_only(self):
        plan = pc.plan_steady_window_run()
        _strict_json(plan)
        self.assertEqual(plan["status"], "PLANNED")
        self.assertIs(plan["executed"], False)
        self.assertIs(plan["rpc_called"], False)
        self.assertIs(plan["model_modified"], False)
        self.assertEqual(plan["hardware"], "NOT_RELEASED")
        self.assertEqual(plan["blocking_issues"], [])
        self.assertRegex(plan["plan_hash"], r"^[0-9a-f]{64}$")
        self.assertEqual(plan["source_model"]["matches_expected"], True)
        self.assertEqual(plan["source_model"]["sha256"], pc.EXPECTED_MODEL_SHA256)
        self.assertEqual(plan["seed"]["matches_expected"], True)
        self.assertEqual(plan["seed"]["sha256"], pc.EXPECTED_SEED_SHA256)
        self.assertEqual(plan["seed"]["case"], "eqA48_5")
        self.assertEqual(plan["seed"]["params"]["V_DC"], 48)
        self.assertEqual(plan["seed"]["params"]["labHot"], 1)
        self.assertEqual(plan["seed"]["params"]["Ctl"], 0)
        w = plan["window"]
        self.assertEqual((w["start_s"], w["end_s"]), (0.0008, 0.0012))
        self.assertAlmostEqual(w["duration_s"], 0.0004, places=15)
        self.assertEqual(w["output_times_count"], 20001)
        self.assertEqual(w["dt_s"], 2.0e-8)
        self.assertEqual(w["expected_complete_cycles_nominal"], 49)
        self.assertEqual(w["min_guaranteed_complete_cycles"], 48)
        self.assertGreaterEqual(w["min_guaranteed_complete_cycles"], plan["target_cycles"])
        self.assertEqual(plan["target_cycles"], 40)
        self.assertEqual(plan["cycles_per_window"], 20)
        self.assertEqual(plan["task_20plus20"]["required_cycles"], 40)
        self.assertAlmostEqual(plan["task_20plus20"]["required_cycle_span_us"], 322.79, places=1)
        self.assertAlmostEqual(plan["task_20plus20"]["required_span_worst_case_phase_us"], 330.87, places=1)
        self.assertAlmostEqual(plan["task_20plus20"]["nominal_period_us"], 8.0697, places=3)
        self.assertIs(plan["task_20plus20"]["satisfied_now"], False)
        self.assertEqual(plan["task_20plus20"]["current_status"], "UNVERIFIED")
        self.assertTrue(w["native_dt_allows_256_per_cycle"])
        alts = {a["label"]: a for a in w["alternatives"]}
        self.assertEqual(alts["wider_0p76_to_1p2ms"]["output_times_count"], 22001)
        self.assertEqual(alts["wider_0p76_to_1p2ms"]["expected_complete_cycles_nominal"], 54)
        self.assertEqual(alts["wider_0p76_to_1p2ms"]["min_guaranteed_complete_cycles"], 53)
        self.assertEqual(alts["default_0p8_to_1p2ms"]["output_times_count"], 20001)
        sim = plan["simulate"]
        self.assertEqual(sim["plecs_timeout_s"], 150.0)  # campaign project plecs.timeout_s
        self.assertEqual(sim["rpc_timeout_s"], 195.0)
        self.assertEqual(sim["time_span_s"], 0.0012)
        self.assertEqual(sim["output_format"], "Plain")
        self.assertEqual(sim["solver_opts"]["OutputTimesOption"], "specified")
        self.assertEqual(sim["solver_opts"]["OutputTimes_count"], 20001)
        self.assertEqual(sim["solver_opts"]["TimeSpan"], 0.0012)
        self.assertEqual(sim["simulate_calls_planned"], 1)
        self.assertEqual(sim["model_vars"]["V_DC"], 48)
        cost = plan["estimated_cost"]
        self.assertAlmostEqual(cost["baseline_simulate_s"], 29.88422559999981, places=6)
        self.assertEqual(cost["planned_output_points"], 20001)
        self.assertAlmostEqual(cost["output_point_ratio"], 20001 / 12001, places=6)
        self.assertLessEqual(cost["simulate_s_estimate_range"][0], cost["simulate_s_estimate_range"][1])
        self.assertEqual(plan["temp_copy"]["mode"], "unique_renamed_copy")
        self.assertTrue(plan["temp_copy"]["only_top_level_Name_header_changed"])
        self.assertIn("cleanup_manifest.json", plan["temp_copy"]["cleanup"])
        self.assertTrue(plan["failure_retention"]["keep_out_dir_records"])
        gates = plan["acceptance_gates"]
        self.assertEqual(gates["rpc_calls"], ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(gates["waveform_shape"], [20001, 53])
        self.assertEqual(gates["min_available_complete_cycles"], 40)
        self.assertEqual(gates["task_20plus20_status_must_be"], "PASS")
        self.assertEqual(gates["on_pass_status"], "PASS_20PLUS20_HOT_START_NUMERICS_ONLY")
        self.assertTrue(plan["safety"]["requires_parent_or_user_authorization"])
        self.assertTrue(plan["safety"]["subagent_prohibited_from_live_run"])
        self.assertIs(plan["safety"]["default_allow_live"], False)
        # deterministic plan hash for same inputs
        plan2 = pc.plan_steady_window_run()
        self.assertEqual(plan["plan_hash"], plan2["plan_hash"])

    def test_plan_project_overrides_and_invalid_inputs(self):
        plan = pc.plan_steady_window_run({"id": "X", "plecs": {"timeout_s": 210, "drive_hz": 125000}, "material": {"temperature_c": 25}})
        self.assertEqual(plan["simulate"]["plecs_timeout_s"], 210.0)
        self.assertEqual(plan["simulate"]["rpc_timeout_s"], 225.0)
        self.assertEqual(plan["operating"]["temperature_c"], 25.0)
        plan_explicit = pc.plan_steady_window_run(None, solver_timeout_s=240.0, rpc_timeout_s=260.0)
        self.assertEqual(plan_explicit["simulate"]["plecs_timeout_s"], 240.0)
        self.assertEqual(plan_explicit["simulate"]["rpc_timeout_s"], 260.0)
        with self.assertRaises(ValueError):
            pc.plan_steady_window_run(None, target_cycles=41)  # odd
        with self.assertRaises(ValueError):
            pc.plan_steady_window_run(None, target_cycles=60)  # 0.4 ms cannot guarantee 60 cycles
        with self.assertRaises(ValueError):
            pc.plan_steady_window_run(None, window_start_s=0.0011, window_end_s=0.0012)  # too short for 40
        with self.assertRaises(ValueError):
            pc.plan_steady_window_run(None, dt_s=3.0e-8)  # non-integer output grid
        with self.assertRaises(ValueError):
            pc.plan_steady_window_run(None, window_end_s=0.0020)  # beyond duration 1.2 ms
        with self.assertRaises(ValueError):
            pc.plan_steady_window_run([])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            pc.plan_steady_window_run(None, target_cycles=0)

    def test_plan_fixture_and_graceful_missing_model(self):
        with tempfile.TemporaryDirectory(prefix="pm13_plan_") as td:
            tmp = Path(td)
            plan, model_path, seed_path, msha = _fixture_plan(tmp)
            _strict_json(plan)
            self.assertEqual(plan["status"], "PLANNED")
            self.assertEqual(plan["blocking_issues"], [])
            self.assertEqual(plan["source_model"]["sha256"], msha)
            self.assertEqual(plan["simulate"]["plecs_timeout_s"], 180.0)
            self.assertEqual(plan["seed"]["params"]["R_o"], 1.4290964389435337)
            # missing model/seed -> PLANNED_BLOCKED gracefully (still JSON, executed False)
            missing = pc.plan_steady_window_run(
                None,
                root=tmp,
                model_path=tmp / "missing.plecs",
                seed_path=tmp / "missing_seed.json",
                expected_model_sha256=msha,
                expected_seed_sha256="f" * 64,
            )
            _strict_json(missing)
            self.assertEqual(missing["status"], "PLANNED_BLOCKED")
            self.assertIs(missing["executed"], False)
            self.assertGreaterEqual(len(missing["blocking_issues"]), 2)
            self.assertTrue(any("source_model_missing" in b for b in missing["blocking_issues"]))


class StudioPlecsRunnerTests(unittest.TestCase):
    def _fixture(self, tmp: Path):
        plan, model_path, seed_path, msha = _fixture_plan(tmp)
        return plan, model_path, seed_path, msha

    def test_run_dry_run_no_rpc_no_writes(self):
        with tempfile.TemporaryDirectory(prefix="pm13_run_") as td:
            tmp = Path(td)
            plan, _model, _seed, _msha = self._fixture(tmp)
            out = tmp / "out_dry"
            rpc_calls = []

            def forbidden(*a, **k):
                rpc_calls.append(a)
                raise AssertionError("dry-run must not call RPC")

            res = pc.run_hot_start_window(plan, out, allow_live=False, rpc_call=forbidden, sim_rpc_call=forbidden)
            _strict_json(res)
            self.assertEqual(res["status"], "PLANNED_DRY_RUN")
            self.assertIs(res["executed"], False)
            self.assertIs(res["rpc_called"], False)
            self.assertIs(res["live_simulation_executed"], False)
            self.assertEqual(res["calls"], [])
            self.assertEqual(rpc_calls, [])
            self.assertFalse(out.exists())
            self.assertEqual(res["plan_hash"], plan["plan_hash"])
            self.assertEqual(res["spec_summary"]["output_times_count"], 20001)
            self.assertEqual(res["hardware"], "NOT_RELEASED")
            with self.assertRaises(ValueError):
                pc.run_hot_start_window({}, out, allow_live=False)
            with self.assertRaises(ValueError):
                pc.run_hot_start_window(plan, out, allow_live="yes")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                pc.run_hot_start_window(plan, "", allow_live=False)
            bad_spec = copy.deepcopy(plan)
            bad_spec["window"]["output_times_count"] = 100
            with self.assertRaises(ValueError):
                pc.run_hot_start_window(bad_spec, out, allow_live=False)

    def test_run_live_blocked_gates_no_rpc(self):
        with tempfile.TemporaryDirectory(prefix="pm13_run_") as td:
            tmp = Path(td)
            plan, model_path, seed_path, msha = self._fixture(tmp)
            rpc_calls = []

            def forbidden(*a, **k):
                rpc_calls.append(a)
                raise AssertionError("blocked gates must not call RPC")

            # port closed
            out1 = tmp / "out_port_closed"
            res1 = pc.run_hot_start_window(
                plan, out1, allow_live=True, rpc_call=forbidden, sim_rpc_call=forbidden,
                port_checker=lambda: {"listening": False, "state": "CLOSED", "error": "refused"},
                temp_root=tmp / "temp_root",
            )
            _strict_json(res1)
            self.assertEqual(res1["status"], "BLOCKED")
            self.assertEqual(res1["failure_code"], "BLOCKED_PORT_NOT_LISTENING")
            self.assertEqual(rpc_calls, [])
            self.assertTrue((out1 / "result.json").is_file())
            self.assertFalse((out1 / "wave.npz").exists())
            self.assertFalse(list((tmp / "temp_root").glob("plecs_hot_window_*")))

            # model SHA mismatch (different fixture file content)
            other = tmp / "other.plecs"
            other.write_text(model_path.read_text(encoding="utf-8").replace("LLC16K", "OTHER"), encoding="utf-8")
            bad_model_spec = copy.deepcopy(plan)
            bad_model_spec["source_model"]["path"] = str(other)
            out2 = tmp / "out_sha_mismatch"
            res2 = pc.run_hot_start_window(
                bad_model_spec, out2, allow_live=True, rpc_call=forbidden, sim_rpc_call=forbidden,
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            self.assertEqual(res2["status"], "BLOCKED")
            self.assertEqual(res2["failure_code"], "BLOCKED_MODEL_SHA_MISMATCH")
            self.assertEqual(rpc_calls, [])
            self.assertTrue((out2 / "result.json").is_file())

            # model missing
            missing_spec = copy.deepcopy(plan)
            missing_spec["source_model"]["path"] = str(tmp / "nope.plecs")
            out3 = tmp / "out_model_missing"
            res3 = pc.run_hot_start_window(
                missing_spec, out3, allow_live=True, rpc_call=forbidden, sim_rpc_call=forbidden,
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            self.assertEqual(res3["status"], "BLOCKED")
            self.assertEqual(res3["failure_code"], "BLOCKED_MODEL_NOT_FOUND")

            # seed SHA mismatch
            bad_seed_spec = copy.deepcopy(plan)
            bad_seed_spec["seed"]["sha256_expected"] = "0" * 64
            out4 = tmp / "out_seed_mismatch"
            res4 = pc.run_hot_start_window(
                bad_seed_spec, out4, allow_live=True, rpc_call=forbidden, sim_rpc_call=forbidden,
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            self.assertEqual(res4["status"], "BLOCKED")
            self.assertEqual(res4["failure_code"], "BLOCKED_SEED_SHA_MISMATCH")

            # out_dir not fresh
            out5 = tmp / "out_not_fresh"
            out5.mkdir()
            (out5 / "result.json").write_text("{}", encoding="utf-8")
            res5 = pc.run_hot_start_window(
                plan, out5, allow_live=True, rpc_call=forbidden, sim_rpc_call=forbidden,
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            self.assertEqual(res5["status"], "BLOCKED")
            self.assertEqual(res5["failure_code"], "BLOCKED_OUT_DIR_NOT_FRESH")
            self.assertEqual(rpc_calls, [])

    def test_run_live_mock_success_full_contract(self):
        with tempfile.TemporaryDirectory(prefix="pm13_run_") as td:
            tmp = Path(td)
            plan, model_path, seed_path, msha = self._fixture(tmp)
            original_bytes = model_path.read_bytes()
            out = tmp / "out_success"
            t_mock, vals_mock, _gate = _mock_plcs_waveform()
            rpc_calls = []
            sim_calls = []

            def fake_rpc(method, params, **kwargs):
                rpc_calls.append((method, list(params), dict(kwargs)))
                if method == "plecs.load":
                    return {"status": "VERIFIED_LIVE", "verified_live": True, "called": True, "result": 0}
                if method == "plecs.close":
                    return {"status": "VERIFIED_LIVE", "verified_live": True, "called": True, "result": 0}
                raise AssertionError(f"unexpected non-sim RPC {method}")

            def fake_sim(method, params, **kwargs):
                sim_calls.append((method, list(params), dict(kwargs)))
                return {"status": "VERIFIED_LIVE", "verified_live": True, "called": True, "result": {"Time": t_mock, "Values": vals_mock.T}}

            res = pc.run_hot_start_window(
                plan,
                out,
                allow_live=True,
                rpc_call=fake_rpc,
                sim_rpc_call=fake_sim,
                port_checker=lambda: {"listening": True, "state": "LISTENING"},
                temp_root=tmp / "temp_root",
            )
            _strict_json(res)
            self.assertEqual(res["status"], "WAVEFORM_RETURNED")
            self.assertIs(res["executed"], True)
            self.assertIs(res["rpc_called"], True)
            self.assertIs(res["live_simulation_executed"], True)
            self.assertEqual([c["method"] for c in res["calls"]], ["plecs.load", "plecs.simulate", "plecs.close"])
            self.assertEqual([c["status"] for c in res["calls"]], ["VERIFIED_LIVE"] * 3)
            self.assertEqual(len(sim_calls), 1)
            self.assertEqual(len(rpc_calls), 2)
            self.assertEqual(sim_calls[0][0], "plecs.simulate")
            model_name_arg, options_arg = sim_calls[0][1]
            self.assertTrue(model_name_arg.startswith("PM020_STEADY_"))
            self.assertEqual(options_arg["OutputFormat"], "Plain")
            self.assertEqual(options_arg["ModelVars"]["V_DC"], 48)
            so = options_arg["SolverOpts"]
            self.assertEqual(so["Timeout"], 180.0)
            self.assertEqual(so["TimeSpan"], 0.0012)
            self.assertEqual(so["OutputTimesOption"], "specified")
            self.assertEqual(len(so["OutputTimes"]), 20001)
            self.assertEqual(so["OutputTimes"][0], 0.0008)
            self.assertEqual(so["OutputTimes"][-1], 0.0012)
            self.assertEqual(len(set(so["OutputTimes"])), 20001)
            # load/close targeted unique temp copy, never the source model
            self.assertNotEqual(rpc_calls[0][1][0], str(model_path))
            self.assertIn("PM020_STEADY_", rpc_calls[0][1][0])
            self.assertEqual(rpc_calls[1][1], [model_name_arg])
            # safety / provenance
            self.assertIs(res["source_model"]["original_unchanged"], True)
            self.assertEqual(res["source_model"]["sha256_before"], msha)
            self.assertEqual(res["source_model"]["sha256_after"], msha)
            self.assertEqual(model_path.read_bytes(), original_bytes)
            self.assertIs(res["temp_copy"]["only_name_header_changed"], True)
            self.assertIs(res["temp_copy"]["restored_sha256_equals_source"], True)
            self.assertNotEqual(res["temp_copy"]["copy_sha256"], msha)
            self.assertIs(res["cleanup"]["removed"], True)
            self.assertEqual(len(res["cleanup"]["files"]), 1)
            self.assertEqual(res["cleanup"]["files"][0]["relative_path"], f"{model_name_arg}.plecs")
            self.assertEqual(res["cleanup"]["files"][0]["sha256"], res["temp_copy"]["copy_sha256"])
            self.assertFalse(list((tmp / "temp_root").glob("plecs_hot_window_*")))
            # waveform + acceptance
            wf = res["waveform"]
            self.assertIs(wf["saved"], True)
            self.assertEqual(wf["shape"], [20001, 53])
            self.assertAlmostEqual(wf["time_first_s"], 0.0008)
            self.assertAlmostEqual(wf["time_last_s"], 0.0012)
            self.assertEqual(res["assessment"]["available_complete_cycles"], 49)
            self.assertEqual(res["assessment"]["task_20plus20_status"], "PASS")
            self.assertEqual(res["acceptance"]["status"], "PASS_20PLUS20_HOT_START_NUMERICS_ONLY")
            self.assertEqual(res["acceptance"]["checks"]["kcl_fraction"], "PASS")
            self.assertIs(res["acceptance"]["checks"]["temp_removed"], True)
            self.assertIn("hardware NOT_RELEASED", res["acceptance"]["non_claims"][-1])
            # files on disk
            for name in ("result.json", "rpc.json", "run.log", "wave.npz", "cleanup_manifest.json", "assessment.json"):
                self.assertTrue((out / name).is_file(), name)
            with np.load(out / "wave.npz", allow_pickle=False) as wf_npz:
                self.assertEqual(wf_npz["t"].shape, (20001,))
                self.assertEqual(wf_npz["values"].shape, (20001, 53))
            disk_res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(disk_res["status"], "WAVEFORM_RETURNED")
            disk_rpc = json.loads((out / "rpc.json").read_text(encoding="utf-8"))
            self.assertEqual([c["method"] for c in disk_rpc["calls"]], ["plecs.load", "plecs.simulate", "plecs.close"])
            disk_cleanup = json.loads((out / "cleanup_manifest.json").read_text(encoding="utf-8"))
            self.assertIs(disk_cleanup["removed"], True)
            self.assertIn("plecs.load", (out / "run.log").read_text(encoding="utf-8"))

    def test_run_live_mock_load_failure_keeps_records_and_cleans_temp(self):
        with tempfile.TemporaryDirectory(prefix="pm13_run_") as td:
            tmp = Path(td)
            plan, model_path, _seed, _msha = self._fixture(tmp)
            out = tmp / "out_load_fail"
            calls = []
            sim_calls = []

            def fake_rpc(method, params, **kwargs):
                calls.append(method)
                return {"status": "UNVERIFIED", "called": False, "error_type": "ConnectionRefusedError", "error": "connection refused (mock)"}

            def fake_sim(*a, **k):
                sim_calls.append(a)
                raise AssertionError("simulate must not be called after failed load")

            res = pc.run_hot_start_window(
                plan, out, allow_live=True, rpc_call=fake_rpc, sim_rpc_call=fake_sim,
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            _strict_json(res)
            self.assertEqual(res["status"], "FAILED")
            self.assertEqual(res["failure_code"], "FAILED_RPC_LOAD")
            self.assertEqual(calls, ["plecs.load"])
            self.assertEqual(sim_calls, [])
            self.assertEqual(res["calls"][0]["method"], "plecs.load")
            self.assertIn("connection refused", res["calls"][0]["error"])
            self.assertIs(res["cleanup"]["removed"], True)
            self.assertEqual(len(res["cleanup"]["files"]), 1)
            self.assertFalse((out / "wave.npz").exists())
            self.assertTrue((out / "result.json").is_file())
            self.assertTrue((out / "cleanup_manifest.json").is_file())
            self.assertEqual(model_path.read_bytes(), model_path.read_bytes())
            self.assertIs(res["source_model"]["original_unchanged"], True)
            self.assertFalse(list((tmp / "temp_root").glob("plecs_hot_window_*")))

    def test_run_live_mock_simulate_timeout_fault_keeps_records(self):
        with tempfile.TemporaryDirectory(prefix="pm13_run_") as td:
            tmp = Path(td)
            plan, model_path, _seed, _msha = self._fixture(tmp)
            original = model_path.read_bytes()
            out = tmp / "out_sim_fault"
            calls = []
            sim_calls = []

            def fake_rpc(method, params, **kwargs):
                calls.append(method)
                return {"status": "VERIFIED_LIVE", "verified_live": True, "called": True, "result": 0}

            def fake_sim(method, params, **kwargs):
                sim_calls.append(method)
                return {
                    "status": "UNVERIFIED",
                    "verified_live": False,
                    "called": False,
                    "error_type": "xmlrpc.client.Fault",
                    "fault_code": -34000,
                    "fault_string": "Simulation exceeded maximum runtime of 180 seconds",
                    "error": "XML-RPC fault -34000: Simulation exceeded maximum runtime of 180 seconds",
                }

            res = pc.run_hot_start_window(
                plan, out, allow_live=True, rpc_call=fake_rpc, sim_rpc_call=fake_sim,
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            _strict_json(res)
            self.assertEqual(res["status"], "FAILED")
            self.assertEqual(res["failure_code"], "FAILED_RPC_SIMULATE")
            self.assertEqual(sim_calls, ["plecs.simulate"])  # single attempt, no retry
            self.assertEqual(calls, ["plecs.load", "plecs.close"])  # close still attempted
            self.assertEqual([c["method"] for c in res["calls"]], ["plecs.load", "plecs.simulate", "plecs.close"])
            sim_rec = res["calls"][1]
            self.assertEqual(sim_rec["fault_code"], -34000)
            self.assertIn("maximum runtime", sim_rec["fault_string"])
            self.assertIsNone(res["waveform"])
            self.assertFalse((out / "wave.npz").exists())
            self.assertIs(res["cleanup"]["removed"], True)
            self.assertEqual(model_path.read_bytes(), original)
            self.assertIs(res["source_model"]["original_unchanged"], True)
            self.assertTrue((out / "result.json").is_file())
            self.assertTrue((out / "rpc.json").is_file())
            self.assertIn("-34000", (out / "run.log").read_text(encoding="utf-8"))
            self.assertFalse(list((tmp / "temp_root").glob("plecs_hot_window_*")))

    def test_run_live_mock_bad_shape_and_timeout_and_exception(self):
        with tempfile.TemporaryDirectory(prefix="pm13_run_") as td:
            tmp = Path(td)
            plan, model_path, _seed, _msha = self._fixture(tmp)
            original = model_path.read_bytes()

            def load_ok(method, params, **kwargs):
                return {"status": "VERIFIED_LIVE", "verified_live": True, "called": True, "result": 0}

            # wrong waveform shape -> FAILED_WAVEFORM_SHAPE, close called, cleanup done
            out1 = tmp / "out_bad_shape"
            t_bad = np.linspace(0.0008, 0.0012, 20001)
            vals_bad = np.zeros((20001, 10))
            calls1 = []

            def rpc_track1(method, params, **kwargs):
                calls1.append(method)
                return load_ok(method, params, **kwargs)

            res1 = pc.run_hot_start_window(
                plan, out1, allow_live=True, rpc_call=rpc_track1,
                sim_rpc_call=lambda m, p, **k: {"status": "VERIFIED_LIVE", "called": True, "result": {"Time": t_bad, "Values": vals_bad}},
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            self.assertEqual(res1["status"], "FAILED")
            self.assertEqual(res1["failure_code"], "FAILED_WAVEFORM_SHAPE")
            self.assertEqual(calls1, ["plecs.load", "plecs.close"])
            self.assertIs(res1["cleanup"]["removed"], True)
            self.assertFalse((out1 / "wave.npz").exists())
            self.assertTrue((out1 / "result.json").is_file())

            # timeout error type -> FAILED_RPC_SIMULATE_TIMEOUT
            out2 = tmp / "out_timeout"
            res2 = pc.run_hot_start_window(
                plan, out2, allow_live=True, rpc_call=load_ok,
                sim_rpc_call=lambda m, p, **k: {"status": "UNVERIFIED", "called": False, "error_type": "TimeoutError", "error": "timeout after 195s"},
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            self.assertEqual(res2["status"], "FAILED")
            self.assertEqual(res2["failure_code"], "FAILED_RPC_SIMULATE_TIMEOUT")
            self.assertIs(res2["cleanup"]["removed"], True)

            # injected exception on load is caught as real FAILED
            out3 = tmp / "out_exception"

            def raising_rpc(method, params, **kwargs):
                raise RuntimeError("injected transport explosion")

            res3 = pc.run_hot_start_window(
                plan, out3, allow_live=True, rpc_call=raising_rpc,
                sim_rpc_call=lambda *a, **k: (_ for _ in ()).throw(AssertionError("simulate must not run")),
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            _strict_json(res3)
            self.assertEqual(res3["status"], "FAILED")
            self.assertEqual(res3["failure_code"], "FAILED_RPC_LOAD")
            self.assertIn("injected transport explosion", res3["calls"][0]["error"])
            self.assertIs(res3["cleanup"]["removed"], True)
            self.assertTrue((out3 / "result.json").is_file())
            self.assertEqual(model_path.read_bytes(), original)
            self.assertFalse(list((tmp / "temp_root").glob("plecs_hot_window_*")))

    def test_run_live_mock_simulate_exception_caught(self):
        with tempfile.TemporaryDirectory(prefix="pm13_run_") as td:
            tmp = Path(td)
            plan, model_path, _seed, _msha = self._fixture(tmp)
            out = tmp / "out_sim_exc"

            def load_ok(method, params, **kwargs):
                return {"status": "VERIFIED_LIVE", "verified_live": True, "called": True, "result": 0}

            def boom(method, params, **kwargs):
                raise TimeoutError("socket timed out in injected sim")

            res = pc.run_hot_start_window(
                plan, out, allow_live=True, rpc_call=load_ok, sim_rpc_call=boom,
                port_checker=lambda: {"listening": True}, temp_root=tmp / "temp_root",
            )
            _strict_json(res)
            self.assertEqual(res["status"], "FAILED")
            self.assertEqual(res["failure_code"], "FAILED_RPC_SIMULATE_TIMEOUT")
            self.assertIn("socket timed out", res["calls"][1]["error"])
            self.assertEqual([c["method"] for c in res["calls"]], ["plecs.load", "plecs.simulate", "plecs.close"])
            self.assertIs(res["cleanup"]["removed"], True)
            self.assertTrue((out / "result.json").is_file())
            self.assertEqual(model_path.read_bytes(), model_path.read_bytes())
            self.assertFalse(list((tmp / "temp_root").glob("plecs_hot_window_*")))


class StudioPlecsJsonAndCliTests(unittest.TestCase):
    def test_all_public_outputs_strict_json_serializable(self):
        plan = pc.plan_steady_window_run()
        outputs = {
            "catalog_missing": pc.catalog_plecs_evidence(root=tempfile.gettempdir() + "/__definitely_missing_pm13_root__"),
            "plan": plan,
            "cosim": pc.build_cosim_exchange({}, plecs_result={}),
        }
        for name, obj in outputs.items():
            text = json.dumps(obj, allow_nan=False, ensure_ascii=False)
            self.assertGreater(len(text), 100, name)
            json.loads(text)

    def test_cli_plan_read_only_no_output_file(self):
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = pc.main(["plan", "--target-cycles", "40"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["status"], "PLANNED")
        self.assertIs(data["executed"], False)
        self.assertEqual(data["window"]["output_times_count"], 20001)


if __name__ == "__main__":
    unittest.main(verbosity=2)
