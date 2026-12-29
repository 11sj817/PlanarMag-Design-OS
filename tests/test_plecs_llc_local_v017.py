"""Offline tests for the V0.1.7 bounded local-window LLC PLECS attempt.

No test opens a real socket, starts/inspects PLECS processes, touches PLECS
configuration or calls a real XML-RPC server.  Network-facing paths are either
mocked or read from already-written JSON/CSV artifacts.  Mock payloads are
fixtures only and are not simulation evidence.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import importlib.util
import io
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_plecs_llc_sim.py"
LIVE_DIR = ROOT / "artifacts" / "plecs_live"
SOURCE_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"
SOURCE_SIZE_BYTES = 100_882
TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
_HEX64 = set("0123456789abcdef")

_spec = importlib.util.spec_from_file_location("run_plecs_llc_sim_local_v017_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
sim_script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = sim_script
_spec.loader.exec_module(sim_script)

MODEL_TEXT = (
    "Plecs {\r\n"
    '  Name "LLC16K"\r\n'
    '  Version "4.7"\r\n'
    '  CircuitModel "ContStateSpace"\r\n'
    '  StartTime "0.0"\r\n'
    '  TimeSpan "0.475"\r\n'
    '  Solver "radau"\r\n'
    '  MaxStep "2.0e-7"\r\n'
    '  InitStep "1"\r\n'
    '  FixedStep "1e-3"\r\n'
    "}\r\n"
    "\r\n"
    "Schematic {\r\n"
    "}\r\n"
)


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_hex64(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value.lower()) <= _HEX64


def _recorded_path(value) -> Path:
    path = Path(str(value).replace("\\", "/"))
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def _fake_env():
    return {
        "capability": "M09_PLECS",
        "schema_version": "plecs_probe_v012",
        "version": "4.7.5",
        "installation": {
            "found": True,
            "version": "4.7.5",
            "primary_executable": r"D:\PLECS\PLECS.exe",
            "server_executable": r"D:\PLECS\PLECS_server.exe",
            "executable_paths": [r"D:\PLECS\PLECS.exe", r"D:\PLECS\PLECS_server.exe"],
            "launch_attempted": False,
        },
        "rpc": {
            "source": "windows_registry",
            "state": "enabled",
            "enabled": True,
            "port": 1080,
            "registry_key": r"HKCU\Software\Plexim\PLECS4.7",
            "read_only": True,
            "config_modified": False,
        },
    }


def _rpc_ok(method, result=None, *, timeout_s=5.0, timeout_clamped=False):
    return {
        "status": "VERIFIED_LIVE",
        "verified_live": True,
        "called": True,
        "network_call_attempted": True,
        "connected": True,
        "response_received": True,
        "method": method,
        "host": "127.0.0.1",
        "port": 1080,
        "endpoint": "http://127.0.0.1:1080/RPC2",
        "timeout_s": timeout_s,
        "timeout_clamped": timeout_clamped,
        "allow_network_call": True,
        "http_status": 200,
        "result": result,
        "fault_code": None,
        "fault_string": None,
        "error": None,
        "error_type": None,
        "live_simulation_executed": False,
    }


def _rpc_fault(method, message="Simulation error: Simulation exceeded maximum runtime of 150 seconds. "):
    return {
        "status": "UNVERIFIED",
        "verified_live": False,
        "called": False,
        "network_call_attempted": True,
        "connected": True,
        "response_received": True,
        "method": method,
        "host": "127.0.0.1",
        "port": 1080,
        "endpoint": "http://127.0.0.1:1080/RPC2",
        "timeout_s": 180.0,
        "timeout_clamped": False,
        "allow_network_call": True,
        "http_status": 200,
        "result": None,
        "fault_code": -34000,
        "fault_string": message,
        "error": f"XML-RPC fault -34000: {message}",
        "error_type": "xmlrpc.client.Fault",
        "live_simulation_executed": False,
    }


class _FakeRpc:
    def __init__(self, *, load=None, close=None):
        self.responses = {"plecs.load": load, "plecs.close": close}
        self.calls: list[dict] = []

    def __call__(self, method, params, **kwargs):
        self.calls.append({"method": method, "params": params, "kwargs": kwargs})
        responder = self.responses.get(method)
        if responder is None:
            raise AssertionError(f"unexpected RPC call in mock: {method}")
        if callable(responder):
            return responder(method, params, **kwargs)
        return responder

    @property
    def methods(self):
        return [c["method"] for c in self.calls]


def _sample_partial_sim_result(n_time=1001, span=0.0002):
    times = [span * i / float(n_time - 1) for i in range(n_time)]
    values = []
    for i in range(n_time):
        sig1 = 1.0 + 0.5 * math.sin(2.0 * math.pi * i / 100.0)
        sig2 = -2.5 if i == n_time // 3 else 0.25 * math.cos(i / 50.0)
        values.append([sig1, sig2, float(i % 7)])
    return {"Time": times, "Values": values}


# ---------------------------------------------------------------------------
# Script behaviour: partial window (mocked RPC only, no sockets)
# ---------------------------------------------------------------------------


class _LocalFlowCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="pmdos_llc_local_flow_")
        self.base = Path(self._td.name)
        self.model = self.base / "LLC16K.plecs"
        self.model.write_bytes(MODEL_TEXT.encode("utf-8"))
        self.model_sha = _file_digest(self.model)
        self.temp_root = self.base / "temp_root"
        self.temp_root.mkdir()
        self.summary = self.base / "results" / "llc_sim_local_summary_v017.json"
        self.waveform = self.base / "results" / "llc16k_waveforms_local_v017.csv"

    def tearDown(self):
        self._td.cleanup()

    def _run(
        self,
        *,
        simulate_payload,
        time_span_override_s=0.0002,
        long_summary_output=True,
        sim_rpc_timeout_s=180.0,
        sim_rpc_timeout_cap_s=620.0,
        plecs_timeout_s=150.0,
        output_samples=1001,
    ):
        rpc = _FakeRpc(load=_rpc_ok("plecs.load", result=0, timeout_s=2.0), close=_rpc_ok("plecs.close", result=0, timeout_s=2.0))
        local_captured: dict = {}

        def fake_local(method, params, **kwargs):
            local_captured.update({"method": method, "params": params, "kwargs": kwargs})
            payload = simulate_payload(method, params, **kwargs) if callable(simulate_payload) else simulate_payload
            return payload

        with mock.patch.object(sim_script, "_local_bounded_rpc_call", side_effect=fake_local) as local_mock:
            plan = sim_script.run_llc_sim(
                allow_rpc=True,
                execute=True,
                model_path=self.model,
                temp_root=self.temp_root,
                result_dir=self.base / "unused_results",
                port_probe_timeout_s=0.1,
                rpc_timeout_s=2.0,
                sim_rpc_timeout_s=sim_rpc_timeout_s,
                sim_rpc_timeout_cap_s=sim_rpc_timeout_cap_s,
                plecs_timeout_s=plecs_timeout_s,
                output_samples=output_samples,
                time_span_override_s=time_span_override_s,
                long_summary_output=self.summary if long_summary_output else None,
                long_waveform_output=self.waveform if long_summary_output else None,
                long_waveform_max_bytes=150_000,
                port_probe=lambda **kw: {
                    "host": "127.0.0.1",
                    "port": 1080,
                    "timeout_s": 0.1,
                    "listening": True,
                    "state": "LISTENING",
                    "error_type": None,
                    "error": None,
                },
                environment_probe=_fake_env,
                rpc_call=rpc,
            )
        return plan, rpc, local_mock, local_captured


class TestPartialWindowMockFlow(_LocalFlowCase):
    def test_partial_window_sends_real_timespan_and_marks_partial_status(self):
        raw = _sample_partial_sim_result(n_time=1001, span=0.0002)
        payload = lambda method, params, **kw: _rpc_ok(method, result=raw, timeout_s=kw["timeout_s"])
        plan, rpc, local_mock, cap = self._run(simulate_payload=payload)

        self.assertEqual(rpc.methods, ["plecs.load", "plecs.close"])
        local_mock.assert_called_once()
        self.assertEqual(cap["method"], "plecs.simulate")
        self.assertEqual(cap["params"][0], plan["execution"]["temp_model_name"])
        self.assertEqual(cap["kwargs"]["timeout_s"], 180.0)
        self.assertEqual(cap["kwargs"]["max_timeout_s"], 620.0)
        self.assertTrue(cap["kwargs"]["allow_network_call"])
        opts = cap["params"][1]
        self.assertEqual(opts["OutputFormat"], "Plain")
        self.assertEqual(opts["SolverOpts"]["Timeout"], 150.0)
        self.assertEqual(opts["SolverOpts"]["TimeSpan"], 0.0002)
        self.assertEqual(opts["SolverOpts"]["OutputTimesOption"], "specified")
        self.assertEqual(len(opts["SolverOpts"]["OutputTimes"]), 1001)
        self.assertEqual(opts["SolverOpts"]["OutputTimes"][0], 0.0)
        self.assertAlmostEqual(opts["SolverOpts"]["OutputTimes"][-1], 0.0002, places=12)

        window = plan["simulation_window"]
        self.assertEqual(window["source"], "cli_override")
        self.assertEqual(window["time_span_s"], 0.0002)
        self.assertEqual(window["stop_time_s"], 0.0002)
        self.assertFalse(window["covers_full_model_header_window"])
        self.assertTrue(window["solver_opts_timespan_field_sent"])
        self.assertEqual(window["solver_opts_timespan_s"], 0.0002)
        self.assertEqual(window["model_header_time_span_s"], 0.475)
        self.assertEqual(window["output_times_points"], 1001)
        self.assertIn("PARTIAL WINDOW", window["note"])

        self.assertEqual(plan["status"], "UNVERIFIED")
        self.assertIsNone(plan["block_code"])
        self.assertTrue(plan["live_simulation_executed"])
        self.assertTrue(plan["simulation_result_received"])
        self.assertEqual(plan["physical_verification"], "UNVERIFIED")
        self.assertTrue(plan["flags"]["allow_extended_sim_timeout"])
        self.assertTrue(plan["flags"]["long_outputs_requested"])
        self.assertEqual(plan["execution"]["simulate_client"], "script_local_bounded_xmlrpc")
        self.assertTrue(plan["model"]["source_unchanged"])
        self.assertEqual(_file_digest(self.model), self.model_sha)

        # The recorded simulate RPC params summary must carry the real TimeSpan.
        sim_rec = plan["execution"]["rpc_calls"][1]
        self.assertEqual(sim_rec["method"], "plecs.simulate")
        self.assertEqual(sim_rec["params_summary"][0], plan["execution"]["temp_model_name"])
        self.assertEqual(sim_rec["params_summary"][1]["SolverOpts"]["TimeSpan"], 0.0002)
        self.assertEqual(sim_rec["params_summary"][1]["SolverOpts"]["Timeout"], 150.0)
        self.assertEqual(sim_rec["timeout_s_requested"], 180.0)

        # Summary/CSV outputs.
        self.assertTrue(self.summary.is_file())
        self.assertTrue(self.waveform.is_file())
        self.assertLess(self.summary.stat().st_size, 100_000)
        self.assertLess(self.waveform.stat().st_size, 150_000)
        summary = json.loads(self.summary.read_text(encoding="utf-8"))
        self.assertEqual(summary["schema_version"], "plecs_llc_long_summary_v016")
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE_PARTIAL_WAVEFORM")
        self.assertEqual(summary["window_classification"], "PARTIAL_WINDOW_SIMULATION_UNVERIFIED")
        self.assertIs(summary["partial_window"], True)
        self.assertEqual(summary["verification_status"], "UNVERIFIED")
        self.assertEqual(summary["physical_verification"], "UNVERIFIED")
        self.assertEqual(summary["hardware_release"], "NOT_RELEASED")
        for key in (
            "convergence_checked",
            "steady_state_checked",
            "energy_balance_checked",
            "accuracy_checked",
            "startup_transient_complete_checked",
        ):
            self.assertIs(summary["validation_flags"][key], False, msg=key)
        self.assertIn("PARTIAL WINDOW", summary["verification_note"])
        self.assertIn("No convergence", summary["verification_note"])
        self.assertIn("steady-state", summary["verification_note"])
        startup = summary["startup_transient"]
        self.assertEqual(startup["time_first_s"], 0.0)
        self.assertAlmostEqual(startup["time_last_s"], 0.0002, places=12)
        self.assertIs(startup["includes_model_start"], True)
        self.assertEqual(startup["startup_transient_complete"], "UNVERIFIED")
        joined = " ".join(summary["limitations"]).lower()
        self.assertIn("partial window", joined)
        self.assertIn("unverified", joined)
        self.assertIn("steady state", joined)
        self.assertEqual(summary["output"]["output_points"], 1001)
        self.assertEqual(summary["output"]["signal_count"], 3)
        self.assertEqual(summary["output"]["time_first_s"], 0.0)
        self.assertAlmostEqual(summary["output"]["time_last_s"], 0.0002, places=12)
        self.assertEqual(summary["source_model"]["sha256"], self.model_sha)
        self.assertEqual(summary["temp_model"]["model_name"], plan["execution"]["temp_model_name"])
        sim_summary_call = [c for c in summary["rpc"]["calls"] if c["method"] == "plecs.simulate"][0]
        self.assertEqual(sim_summary_call["params_summary"][1]["SolverOpts"]["TimeSpan"], 0.0002)
        self.assertTrue(summary["waveform_csv"]["written"])
        self.assertEqual(summary["waveform_csv"]["sha256"], _file_digest(self.waveform))
        self.assertEqual(summary["waveform_csv"]["size_bytes"], self.waveform.stat().st_size)
        self.assertEqual(summary["waveform_csv"]["rows"], 1001)
        self.assertEqual(summary["waveform_csv"]["columns"], 4)

        # Temp directory cleaned with hash manifest.
        cleanup = plan["execution"]["cleanup"]
        self.assertTrue(cleanup["deleted"])
        self.assertFalse(cleanup["kept"])
        self.assertFalse(Path(cleanup["temp_dir"]).exists())
        self.assertEqual(list(self.temp_root.iterdir()), [])
        manifest = {item["path"]: item for item in cleanup["manifest"]}
        self.assertEqual(set(manifest), {f"{plan['execution']['temp_model_name']}.plecs", "raw_plecs_simulate_result.json"})
        self.assertEqual(cleanup["manifest_files"], 2)
        self.assertEqual(cleanup["manifest_total_bytes"], sum(item["size_bytes"] for item in manifest.values()))

    def test_full_window_default_keeps_v016_labels_and_omits_timespan(self):
        raw = _sample_partial_sim_result(n_time=1001, span=0.475)
        payload = lambda method, params, **kw: _rpc_ok(method, result=raw, timeout_s=kw["timeout_s"])
        plan, _rpc, _local_mock, cap = self._run(
            simulate_payload=payload, time_span_override_s=None, sim_rpc_timeout_s=620.0, plecs_timeout_s=600.0
        )
        opts = cap["params"][1]
        self.assertNotIn("TimeSpan", opts["SolverOpts"])
        self.assertEqual(plan["simulation_window"]["source"], "model_header")
        self.assertTrue(plan["simulation_window"]["covers_full_model_header_window"])
        self.assertFalse(plan["simulation_window"]["solver_opts_timespan_field_sent"])
        self.assertIsNone(plan["simulation_window"]["solver_opts_timespan_s"])
        summary = json.loads(self.summary.read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE_WAVEFORM_RETURNED")
        self.assertEqual(summary["window_classification"], "FULL_WINDOW_SIMULATION_UNVERIFIED")
        self.assertIs(summary["partial_window"], False)
        self.assertEqual(summary["validation_flags"]["steady_state_checked"], False)
        self.assertTrue(summary["startup_transient"]["includes_model_start"])
        self.assertNotIn("TimeSpan", summary["rpc"]["calls"][1]["params_summary"][1]["SolverOpts"])
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])

    def test_partial_window_simulate_fault_is_failed_once_without_summary(self):
        payload = lambda method, params, **kw: _rpc_fault(method)
        plan, rpc, local_mock, cap = self._run(simulate_payload=payload)
        self.assertEqual(rpc.methods, ["plecs.load", "plecs.close"])
        local_mock.assert_called_once()  # single simulate attempt, no retry
        self.assertEqual(cap["params"][1]["SolverOpts"]["TimeSpan"], 0.0002)
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_SIMULATE")
        self.assertFalse(plan["live_simulation_executed"])
        self.assertFalse(plan["simulation_result_received"])
        self.assertFalse(self.summary.exists())
        self.assertFalse(self.waveform.exists())
        self.assertEqual(plan["execution"]["result_files"], [])
        self.assertEqual(plan["execution"]["cleanup"]["manifest_files"], 1)
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])


class TestLocalCliOffline(unittest.TestCase):
    def test_cli_partial_window_args_on_closed_port_never_call_rpc(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_llc_local_cli_") as td:
            base = Path(td)
            model = base / "LLC16K.plecs"
            model.write_bytes(MODEL_TEXT.encode("utf-8"))
            out = base / "run.json"
            summary = base / "summary.json"
            waveform = base / "waveform.csv"
            args = [
                "--allow-rpc",
                "--execute",
                "--allow-extended-sim-timeout",
                "--time-span",
                "0.0002",
                "--plecs-timeout",
                "150",
                "--sim-rpc-timeout",
                "180",
                "--output-samples",
                "1001",
                "--output",
                str(out),
                "--long-summary-output",
                str(summary),
                "--long-waveform-output",
                str(waveform),
                "--long-waveform-max-bytes",
                "150000",
                "--model",
                str(model),
                "--temp-root",
                str(base / "temp"),
                "--result-dir",
                str(base / "results"),
                "--port-probe-timeout",
                "0.1",
                "--rpc-timeout",
                "2.0",
                "--quiet",
            ]
            out_buf, err_buf = io.StringIO(), io.StringIO()
            rpc_mock = mock.Mock(side_effect=AssertionError("RPC must not be called"))
            with contextlib.ExitStack() as stack:
                stack.enter_context(
                    mock.patch.object(
                        sim_script,
                        "probe_tcp_port",
                        return_value={
                            "host": "127.0.0.1",
                            "port": 1080,
                            "timeout_s": 0.1,
                            "listening": False,
                            "state": "CLOSED",
                            "error_type": "ConnectionRefusedError",
                            "error": "mock closed",
                        },
                    )
                )
                stack.enter_context(mock.patch.object(sim_script.adapter, "probe_plecs", return_value=_fake_env()))
                stack.enter_context(mock.patch.object(sim_script.adapter, "call_plecs_rpc", rpc_mock))
                stack.enter_context(contextlib.redirect_stdout(out_buf))
                stack.enter_context(contextlib.redirect_stderr(err_buf))
                rc = sim_script.main(args)
            self.assertEqual(rc, 0)
            doc = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(doc["status"], "BLOCKED")
            self.assertEqual(doc["block_code"], "BLOCKED_PORT_NOT_LISTENING")
            self.assertFalse(doc["execution"]["attempted"])
            self.assertFalse(doc["rpc_call_attempted"])
            self.assertTrue(doc["flags"]["allow_extended_sim_timeout"])
            self.assertTrue(doc["flags"]["long_outputs_requested"])
            self.assertFalse(doc["simulation_window"]["covers_full_model_header_window"])
            self.assertTrue(doc["simulation_window"]["solver_opts_timespan_field_sent"])
            self.assertEqual(doc["simulation_window"]["time_span_s"], 0.0002)
            sim_plan = doc["planned_calls"][1]
            self.assertEqual(sim_plan["timeout_s"], 180.0)
            self.assertEqual(sim_plan["params"][1]["SolverOpts"]["Timeout"], 150.0)
            self.assertEqual(sim_plan["params"][1]["SolverOpts"]["TimeSpan"], 0.0002)
            self.assertEqual(len(sim_plan["params"][1]["SolverOpts"]["OutputTimes"]), 1001)
            self.assertAlmostEqual(sim_plan["params"][1]["SolverOpts"]["OutputTimes"][-1], 0.0002, places=12)
            self.assertFalse(summary.exists())
            self.assertFalse(waveform.exists())
            self.assertFalse((base / "temp").exists() and any((base / "temp").iterdir()))
            rpc_mock.assert_not_called()


# ---------------------------------------------------------------------------
# Recorded V0.1.7 artifacts: read-only consistency checks (no network, no RPC)
# ---------------------------------------------------------------------------


class TestRecordedV017ArtifactsReadOnly(unittest.TestCase):
    """Read-only checks for the recorded V0.1.7 bounded local-window attempt."""

    @classmethod
    def setUpClass(cls):
        run_path = LIVE_DIR / "llc_sim_run_local_v017.json"
        if not run_path.is_file():
            raise unittest.SkipTest("recorded V0.1.7 run artifact not present")
        cls.run_path = run_path
        cls.run_doc = json.loads(run_path.read_text(encoding="utf-8"))
        cls.summary_path = LIVE_DIR / "llc_sim_local_summary_v017.json"
        cls.waveform_path = LIVE_DIR / "llc16k_waveforms_local_v017.csv"

    def test_constants_and_script_static_safety(self):
        self.assertEqual(sim_script.PARTIAL_WINDOW_CLASSIFICATION, "PARTIAL_WINDOW_SIMULATION_UNVERIFIED")
        self.assertEqual(sim_script.PARTIAL_WAVEFORM_STATUS, "UNVERIFIED_LIVE_PARTIAL_WAVEFORM")
        self.assertEqual(sim_script.LONG_SUMMARY_SCHEMA_VERSION, "plecs_llc_long_summary_v016")
        source = SCRIPT.read_text(encoding="utf-8")
        for forbidden in ("subprocess", "taskkill", "Start-Process", "os.startfile", "winreg"):
            self.assertNotIn(forbidden, source)

    def test_run_local_v017_schema_window_hashes_and_cleanup(self):
        doc = self.run_doc
        path = self.run_path
        self.assertEqual(doc["schema_version"], sim_script.SCHEMA_VERSION)
        self.assertEqual(doc["capability"], "M09_PLECS")
        self.assertIsNotNone(datetime.fromisoformat(doc["generated_at"]).tzinfo)
        self.assertEqual(doc["mode"], "execute")
        self.assertTrue(doc["flags"]["allow_rpc"])
        self.assertTrue(doc["flags"]["execute"])
        self.assertTrue(doc["flags"]["allow_extended_sim_timeout"])
        self.assertTrue(doc["flags"]["long_outputs_requested"])
        self.assertFalse(doc["flags"]["keep_temp"])
        self.assertEqual(doc["physical_verification"], "UNVERIFIED")
        self.assertTrue(doc["rpc_call_attempted"])
        self.assertTrue(doc["port_check"]["listening"])
        self.assertEqual(doc["port_check"]["state"], "LISTENING")
        self.assertTrue(doc["port_check"]["checked_at"])

        model = doc["model"]
        self.assertEqual(model["sha256"], SOURCE_SHA256)
        self.assertEqual(model["size_bytes"], SOURCE_SIZE_BYTES)
        self.assertTrue(model["read_only"])
        self.assertTrue(model["source_unchanged"])
        self.assertEqual(model["model_name"], "LLC16K")
        self.assertEqual(model["time_span_s"], 0.475)
        self.assertEqual(model["header"]["Name"], "LLC16K")
        self.assertEqual(model["header"]["Solver"], "radau")
        self.assertEqual(model["header"]["MaxStep"], "2.0e-7")

        # Window: explicit, bounded 0.0002 s partial override with real SolverOpts.TimeSpan.
        window = doc["simulation_window"]
        self.assertEqual(window["source"], "cli_override")
        self.assertEqual(window["start_time_s"], 0.0)
        self.assertEqual(window["time_span_s"], 0.0002)
        self.assertEqual(window["stop_time_s"], 0.0002)
        self.assertEqual(window["model_header_time_span_s"], 0.475)
        self.assertFalse(window["covers_full_model_header_window"])
        self.assertTrue(window["solver_opts_timespan_field_sent"])
        self.assertEqual(window["solver_opts_timespan_s"], 0.0002)
        self.assertEqual(window["output_times_points"], 1001)
        self.assertIn("PARTIAL WINDOW", window["note"])

        planned = doc["planned_calls"]
        self.assertEqual([c["method"] for c in planned], ["plecs.load", "plecs.simulate", "plecs.close"])
        sim_plan = planned[1]
        opts = sim_plan["params"][1]
        self.assertEqual(opts["OutputFormat"], "Plain")
        self.assertEqual(opts["SolverOpts"]["Timeout"], 150.0)
        self.assertEqual(opts["SolverOpts"]["TimeSpan"], 0.0002)
        self.assertEqual(opts["SolverOpts"]["OutputTimesOption"], "specified")
        self.assertEqual(len(opts["SolverOpts"]["OutputTimes"]), 1001)
        self.assertEqual(opts["SolverOpts"]["OutputTimes"][0], 0.0)
        self.assertAlmostEqual(opts["SolverOpts"]["OutputTimes"][-1], 0.0002, places=12)
        self.assertEqual(sim_plan["timeout_s"], 180.0)
        self.assertEqual(planned[2]["params"], [sim_plan["params"][0]])

        execution = doc["execution"]
        self.assertTrue(execution["attempted"])
        self.assertEqual(execution["source_sha256_after"], SOURCE_SHA256)
        self.assertGreater(execution["wall_elapsed_s"], 0.0)
        temp_model = execution["temp_model_name"]
        self.assertTrue(temp_model.startswith("LLC16K_PMDOS_"))
        self.assertNotEqual(temp_model, "LLC16K")
        self.assertEqual(execution["model_rename"]["temp_model_name"], temp_model)
        self.assertEqual(execution["model_rename"]["source_model_name"], "LLC16K")
        self.assertTrue(execution["model_rename"]["only_name_header_changed"])
        self.assertEqual(execution["temp_copy_sha256_before"], execution["temp_copy_expected_sha256"])
        self.assertEqual(execution["temp_copy_sha256_before"], execution["temp_copy_sha256_after"])
        self.assertTrue(_is_hex64(execution["temp_copy_sha256_before"]))
        self.assertNotEqual(execution["temp_copy_sha256_before"], SOURCE_SHA256)
        self.assertEqual(execution["simulate_client"], "script_local_bounded_xmlrpc")
        self.assertEqual(
            execution["temp_copy"].replace("\\", "/"),
            execution["temp_dir"].replace("\\", "/").rstrip("/") + f"/{temp_model}.plecs",
        )

        # Cleanup manifest and deleted temp directory.
        cleanup = execution["cleanup"]
        self.assertTrue(cleanup["deleted"])
        self.assertFalse(cleanup["kept"])
        self.assertIsNone(cleanup["error"])
        self.assertIsNone(cleanup["manifest_error"])
        self.assertFalse(Path(cleanup["temp_dir"]).exists())
        manifest = {item["path"]: item for item in cleanup["manifest"]}
        self.assertEqual(cleanup["manifest_files"], len(manifest))
        self.assertEqual(cleanup["manifest_total_bytes"], sum(item["size_bytes"] for item in manifest.values()))
        for item in manifest.values():
            self.assertTrue(_is_hex64(item["sha256"]))
            self.assertGreater(item["size_bytes"], 0)
        self.assertIn(f"{temp_model}.plecs", manifest)
        self.assertEqual(manifest[f"{temp_model}.plecs"]["sha256"], execution["temp_copy_sha256_before"])
        self.assertEqual(manifest[f"{temp_model}.plecs"]["sha256"], execution["temp_copy_expected_sha256"])

        calls = execution["rpc_calls"]
        self.assertEqual([c["method"] for c in calls], ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(calls[0]["params_summary"]["path"], execution["temp_copy"])
        self.assertEqual(calls[0]["status"], "VERIFIED_LIVE")
        self.assertTrue(calls[0]["called"])
        self.assertEqual(calls[1]["params_summary"][0], temp_model)
        self.assertEqual(calls[1]["timeout_s_requested"], 180.0)
        self.assertEqual(calls[1]["params_summary"][1]["SolverOpts"]["TimeSpan"], 0.0002)
        self.assertEqual(calls[1]["params_summary"][1]["SolverOpts"]["Timeout"], 150.0)
        self.assertEqual(calls[2]["params_summary"], [temp_model])
        self.assertEqual(calls[2]["status"], "VERIFIED_LIVE")
        self.assertTrue(calls[2]["called"])
        for call in calls:
            self.assertEqual(call["host"], "127.0.0.1")
            self.assertEqual(call["port"], 1080)

        if doc["live_simulation_executed"]:
            self.assertTrue(doc["simulation_result_received"])
            self.assertEqual(doc["status"], "UNVERIFIED")
            self.assertIsNone(doc["block_code"])
            self.assertFalse(doc["blocked"])
            self.assertEqual(calls[1]["status"], "VERIFIED_LIVE")
            self.assertTrue(calls[1]["result_received"])
            self.assertTrue(calls[1]["called"])
            self.assertIsNone(calls[1]["fault_code"])
            self.assertIsNone(calls[1]["error_type"])

            # Result files: compact summary <100 KB and compact CSV <150 KB.
            self.assertTrue(self.summary_path.is_file())
            self.assertTrue(self.waveform_path.is_file())
            self.assertLess(self.summary_path.stat().st_size, 100_000)
            self.assertLess(self.waveform_path.stat().st_size, 150_000)
            roles = {item["role"]: item for item in execution["result_files"]}
            self.assertEqual(set(roles), {"waveform_csv", "result_json"})
            for role, target in (("result_json", self.summary_path), ("waveform_csv", self.waveform_path)):
                item = roles[role]
                self.assertEqual(_recorded_path(item["path"]), target.resolve())
                self.assertEqual(item["sha256"], _file_digest(target))
                self.assertEqual(item["size_bytes"], target.stat().st_size)

            raw_entry = manifest["raw_plecs_simulate_result.json"]
            self.assertEqual(execution["raw_result_file"]["sha256"], raw_entry["sha256"])
            self.assertEqual(execution["raw_result_file"]["size_bytes"], raw_entry["size_bytes"])
            self.assertGreater(raw_entry["size_bytes"], 0)

            summary = json.loads(self.summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["schema_version"], "plecs_llc_long_summary_v016")
            self.assertEqual(summary["status"], "UNVERIFIED_LIVE_PARTIAL_WAVEFORM")
            self.assertEqual(summary["window_classification"], "PARTIAL_WINDOW_SIMULATION_UNVERIFIED")
            self.assertIs(summary["partial_window"], True)
            self.assertEqual(summary["verification_status"], "UNVERIFIED")
            self.assertEqual(summary["physical_verification"], "UNVERIFIED")
            self.assertEqual(summary["hardware_release"], "NOT_RELEASED")
            for key in (
                "convergence_checked",
                "steady_state_checked",
                "energy_balance_checked",
                "accuracy_checked",
                "startup_transient_complete_checked",
            ):
                self.assertIs(summary["validation_flags"][key], False, msg=key)
            self.assertIn("No convergence", summary["verification_note"])
            self.assertIn("PARTIAL WINDOW", summary["verification_note"])
            self.assertIn("steady-state", summary["verification_note"])
            self.assertIn("NOT_RELEASED", summary["verification_note"])
            self.assertEqual(summary["run_id"], execution["run_id"])
            self.assertEqual(summary["source_model"]["sha256"], SOURCE_SHA256)
            self.assertEqual(summary["temp_model"]["model_name"], temp_model)
            self.assertEqual(summary["temp_model"]["temp_copy_sha256_before"], execution["temp_copy_sha256_before"])
            self.assertEqual(summary["temp_model"]["temp_copy_expected_sha256"], execution["temp_copy_expected_sha256"])
            self.assertEqual(summary["simulation_window"], window)
            self.assertEqual(summary["raw_result"]["sha256"], raw_entry["sha256"])
            self.assertEqual(summary["raw_result"]["size_bytes"], raw_entry["size_bytes"])

            self.assertEqual(summary["rpc"]["methods"], ["plecs.load", "plecs.simulate", "plecs.close"])
            self.assertEqual(summary["rpc"]["elapsed_s"]["load"], calls[0]["elapsed_s"])
            self.assertEqual(summary["rpc"]["elapsed_s"]["simulate"], calls[1]["elapsed_s"])
            self.assertEqual(summary["rpc"]["elapsed_s"]["close"], calls[2]["elapsed_s"])
            total_elapsed = round(calls[0]["elapsed_s"] + calls[1]["elapsed_s"] + calls[2]["elapsed_s"], 3)
            self.assertAlmostEqual(summary["rpc"]["elapsed_s"]["total_all_recorded_calls"], total_elapsed, places=6)
            self.assertGreater(calls[1]["elapsed_s"], 0.0)
            sim_summary_call = [c for c in summary["rpc"]["calls"] if c["method"] == "plecs.simulate"][0]
            self.assertEqual(sim_summary_call["timeout_s_requested"], 180.0)
            self.assertEqual(sim_summary_call["timeout_s"], 180.0)
            self.assertFalse(sim_summary_call["timeout_clamped"])
            self.assertEqual(sim_summary_call["params_summary"][1]["SolverOpts"]["Timeout"], 150.0)
            self.assertEqual(sim_summary_call["params_summary"][1]["SolverOpts"]["TimeSpan"], 0.0002)
            self.assertEqual(sim_summary_call["params_summary"][1]["OutputFormat"], "Plain")
            self.assertEqual(sim_summary_call["params_summary"][1]["SolverOpts"]["OutputTimesOption"], "specified")
            self.assertEqual(sim_summary_call["params_summary"][1]["SolverOpts"]["OutputTimes"], "<1001 linspace points 0.0..0.0002 s>")

            output = summary["output"]
            self.assertIs(output["parse_ok"], True)
            self.assertEqual(output["time_count"], 1001)
            self.assertEqual(output["output_points"], 1001)
            self.assertEqual(output["sample_count"], 1001)
            self.assertEqual(output["signal_count"], 53)
            self.assertEqual(output["time_first_s"], 0.0)
            self.assertAlmostEqual(output["time_last_s"], 0.0002, places=12)
            self.assertEqual(output["time_finite_count"], 1001)
            self.assertIs(output["time_monotonic_non_decreasing"], True)
            self.assertAlmostEqual(output["time_step_min_s"], 2.0e-7, delta=1e-15)
            self.assertAlmostEqual(output["time_step_max_s"], 2.0e-7, delta=1e-15)

            startup = summary["startup_transient"]
            self.assertEqual(startup["time_first_s"], 0.0)
            self.assertAlmostEqual(startup["time_last_s"], 0.0002, places=12)
            self.assertAlmostEqual(startup["window_duration_s"], 0.0002, places=12)
            self.assertEqual(startup["model_start_time_s"], 0.0)
            self.assertIs(startup["includes_model_start"], True)
            self.assertEqual(startup["startup_transient_complete"], "UNVERIFIED")
            self.assertIn("NOT verified", startup["note"])

            stats = summary["statistics"]["per_signal"]
            self.assertEqual(summary["statistics"]["signals_total"], 53)
            self.assertIs(summary["statistics"]["signals_truncated"], False)
            self.assertEqual(len(stats), 53)
            for index, item in enumerate(stats, start=1):
                self.assertEqual(item["signal"], f"signal_{index}")
                self.assertEqual(item["sample_count"], 1001)
                self.assertEqual(item["finite_count"], 1001)
                self.assertEqual(item["head_window_samples"], 101)
                self.assertEqual(item["tail_window_samples"], 101)
                for key in ("start", "end", "min", "max", "peak_abs", "peak_signed", "mean", "rms", "head_rms_10pct", "tail_rms_10pct"):
                    self.assertIsInstance(item[key], (int, float), msg=f"{item['signal']}.{key}")
                    self.assertTrue(math.isfinite(item[key]), msg=f"{item['signal']}.{key}")
                self.assertGreaterEqual(item["peak_abs"], 0.0)
                self.assertLessEqual(item["min"], item["max"])

            wf = summary["waveform_csv"]
            self.assertTrue(wf["written"])
            self.assertEqual(_recorded_path(wf["path"]), self.waveform_path.resolve())
            self.assertEqual(wf["sha256"], _file_digest(self.waveform_path))
            self.assertEqual(wf["size_bytes"], self.waveform_path.stat().st_size)
            self.assertLess(wf["size_bytes"], 150_000)
            self.assertEqual(wf["max_size_bytes"], 150_000)
            self.assertEqual(wf["rows"], 1001)
            self.assertEqual(wf["columns"], 54)
            self.assertEqual(wf["decimation_stride"], 1)
            self.assertEqual(wf["numeric_format"], ".9g")
            self.assertEqual(roles["waveform_csv"]["sha256"], wf["sha256"])
            self.assertIn("PARTIAL WINDOW", " ".join(summary["limitations"]))
            self.assertIn("UNVERIFIED", " ".join(summary["limitations"]))
            self.assertLessEqual(path.stat().st_size, 100_000)
        else:
            # Failed-attempt branch (kept for completeness if artifacts are ever replaced).
            self.assertEqual(doc["status"], "FAILED")
            self.assertIn(doc["block_code"], {"FAILED_RPC_SIMULATE", "FAILED_RPC_SIMULATE_TIMEOUT", "FAILED_RPC_LOAD"})
            self.assertFalse(doc["simulation_result_received"])
            self.assertEqual(execution["result_files"], [])
            self.assertIsNone(execution["raw_result_file"])
            self.assertNotIn("raw_plecs_simulate_result.json", manifest)
            self.assertFalse(self.summary_path.exists())
            self.assertFalse(self.waveform_path.exists())
            if len(calls) > 1 and not calls[1].get("result_received"):
                self.assertTrue(calls[1].get("fault_string") or calls[1].get("error"))

    def test_partial_summary_statistics_match_csv_samples(self):
        if not self.run_doc["live_simulation_executed"]:
            self.skipTest("recorded run did not return a waveform")
        summary = json.loads(self.summary_path.read_text(encoding="utf-8"))
        with open(self.waveform_path, "r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        header = rows[0]
        data = rows[1:]
        self.assertEqual(len(header), 54)
        self.assertEqual(header[0], "time_s")
        self.assertEqual(header[1:], [f"signal_{i}" for i in range(1, 54)])
        self.assertEqual(len(data), 1001)
        times = [float(r[0]) for r in data]
        self.assertEqual(times[0], 0.0)
        self.assertAlmostEqual(times[-1], 0.0002, places=12)
        for a, b in zip(times, times[1:]):
            self.assertAlmostEqual(b - a, 2.0e-7, delta=1e-12)

        stats = summary["statistics"]["per_signal"]
        self.assertEqual(len(stats), 53)
        constant_zero = []
        constant_nonzero = []
        varying = []
        for j, item in enumerate(stats, start=1):
            col = [float(r[j]) for r in data]
            self.assertAlmostEqual(col[0], item["start"], delta=max(1e-12, abs(item["start"]) * 1e-8), msg=item["signal"])
            self.assertAlmostEqual(col[-1], item["end"], delta=max(1e-12, abs(item["end"]) * 1e-8), msg=item["signal"])
            self.assertAlmostEqual(min(col), item["min"], delta=max(1e-12, abs(item["min"]) * 1e-8), msg=item["signal"])
            self.assertAlmostEqual(max(col), item["max"], delta=max(1e-12, abs(item["max"]) * 1e-8), msg=item["signal"])
            mean_csv = math.fsum(col) / len(col)
            rms_csv = math.sqrt(math.fsum(v * v for v in col) / len(col))
            self.assertAlmostEqual(mean_csv, item["mean"], delta=max(1e-9, abs(item["mean"]) * 1e-7), msg=item["signal"])
            self.assertAlmostEqual(rms_csv, item["rms"], delta=max(1e-9, abs(item["rms"]) * 1e-7), msg=item["signal"])
            if all(v == col[0] for v in col):
                if col[0] == 0.0:
                    constant_zero.append(header[j])
                else:
                    constant_nonzero.append((header[j], col[0]))
            else:
                varying.append((header[j], col))

        # Descriptive facts about this recorded return (no physical interpretation).
        self.assertEqual(len(constant_zero), 46)
        self.assertEqual(constant_nonzero, [("signal_34", 999.0), ("signal_38", 999.0)])
        self.assertEqual([name for name, _ in varying], ["signal_17", "signal_19", "signal_40", "signal_43", "signal_45"])
        for name, col in varying:
            self.assertEqual(len(set(col)), 2, msg=name)
            self.assertNotEqual(col[0], col[1], msg=name)
            self.assertTrue(all(v == col[1] for v in col[1:]), msg=name)
            self.assertIn(col[0], (min(col), max(col)), msg=name)
            self.assertIn(col[1], (min(col), max(col)), msg=name)

    def test_v015_v016_artifacts_remain_untouched(self):
        expected = {
            "llc_sim_run_v015.json": "bada58e50fac90968303f1912597a28d8b03e620347bdb6f53a21e45499d3eb3",
            "llc_sim_run_partial_v015.json": "4cfba38b2836cc15bf1aff72dd121a9055b296e0dbcead25bc849061c78ea9a7",
            "llc_sim_plan_v015.json": "e0c7ba7b314a3083a952054570d4f9869eb48368173deb72ce4f074c4347cc89",
            "llc_sim_live_attempt_summary_v015.json": "a0e5495c97d577b4e27b9af096560035bd0b65d7bcc5b8a740c1edbedb242bb9",
            "probe_summary.json": "fad828881002ed0f64ab9afe92d68ea5a6773eb5be19409f9c4951050dad7482",
            "rpc_transport_probe_v015.json": "f8c4bbaed3c165d65ca3bf249b992d9e0eca4db14ea1ab74874a478404d1c0f6",
            "llc_sim_run_long_v016.json": "de2b661d6b07383eb3895e1ae2f9d42bc9bf9241811a59ccf40b8be18d0de800",
        }
        for name, sha in expected.items():
            path = LIVE_DIR / name
            if not path.is_file():
                self.skipTest(f"recorded artifact not present: {name}")
            raw = path.read_bytes()
            lf = raw.replace(b"\r\n", b"\n")
            crlf = lf.replace(b"\n", b"\r\n")
            variants = {hashlib.sha256(b).hexdigest() for b in (raw, lf, crlf)}
            self.assertIn(sha, variants, msg=name)

    def test_no_temp_leftovers(self):
        if not TEMP_ROOT.is_dir():
            self.skipTest("temp root not present on this host")
        leftovers = sorted(
            p.name
            for p in TEMP_ROOT.iterdir()
            if p.name.startswith(("plecs_llc_sim_tmp_", "plecs_llc_local_tmp_"))
        )
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
