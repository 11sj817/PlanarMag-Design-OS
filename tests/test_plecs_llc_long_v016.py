"""Offline tests for the V0.1.6 long-budget LLC PLECS attempt and its artifacts.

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
import xmlrpc.client
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_plecs_llc_sim.py"
LIVE_DIR = ROOT / "artifacts" / "plecs_live"
SOURCE_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"
SOURCE_SIZE_BYTES = 100_882
SOURCE_PATH = Path(
    r"C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs"
)
TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
_HEX64 = set("0123456789abcdef")

_spec = importlib.util.spec_from_file_location("run_plecs_llc_sim_long_v016_under_test", SCRIPT)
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


def _rpc_fault(method, message="Simulation error: Simulation exceeded maximum runtime of 600 seconds. "):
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
        "timeout_s": 620.0,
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


def _rpc_timeout(method, timeout_s=620.0):
    return {
        "status": "UNVERIFIED",
        "verified_live": False,
        "called": False,
        "network_call_attempted": True,
        "connected": False,
        "response_received": False,
        "method": method,
        "host": "127.0.0.1",
        "port": 1080,
        "endpoint": "http://127.0.0.1:1080/RPC2",
        "timeout_s": timeout_s,
        "timeout_clamped": False,
        "allow_network_call": True,
        "http_status": None,
        "result": None,
        "fault_code": None,
        "fault_string": None,
        "error": f"timeout after {timeout_s}s: timed out",
        "error_type": "TimeoutError",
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


def _sample_sim_result(n_time=1001, span=0.475):
    times = [span * i / float(n_time - 1) for i in range(n_time)]
    values = []
    for i in range(n_time):
        sig1 = 1.0 + 0.5 * math.sin(2.0 * math.pi * i / 100.0)
        sig2 = -2.5 if i == n_time // 3 else 0.25 * math.cos(i / 50.0)
        values.append([sig1, sig2, float(i % 7)])
    return {"Time": times, "Values": values}


class TestExtendedTimeoutAndCli(unittest.TestCase):
    def test_default_and_extended_timeout_constants_are_separate(self):
        self.assertEqual(sim_script.MAX_SCRIPT_RPC_TIMEOUT_S, 120.0)
        self.assertEqual(sim_script.MAX_EXTENDED_SCRIPT_RPC_TIMEOUT_S, 620.0)
        self.assertEqual(sim_script.LONG_SUMMARY_SCHEMA_VERSION, "plecs_llc_long_summary_v016")
        self.assertEqual(sim_script.LONG_SUMMARY_STATUS, "UNVERIFIED_LIVE_WAVEFORM_RETURNED")

    def test_partial_window_override_sets_solver_timespan_only_when_requested(self):
        default = sim_script.build_simulate_options(600.0, [0.0, 0.475])
        self.assertNotIn("TimeSpan", default["SolverOpts"])
        bounded = sim_script.build_simulate_options(600.0, [0.0, 0.005], time_span_s=0.005)
        self.assertEqual(bounded["SolverOpts"]["TimeSpan"], 0.005)
        self.assertEqual(bounded["SolverOpts"]["Timeout"], 600.0)
        self.assertEqual(bounded["OutputFormat"], "Plain")

    def test_local_client_default_cap_120_and_explicit_cap_620(self):
        recorded = []

        class _Conn:
            def __init__(self, host, port, timeout=None):
                self.host, self.port, self.timeout = host, port, timeout
                self.closed = False
                self.request = mock.Mock()
                recorded.append(self)

            def getresponse(self):
                body = xmlrpc.client.dumps((None,), methodresponse=True, allow_none=True).encode("utf-8")

                class _Resp:
                    status = 200
                    reason = "OK"

                    def read(self, n=None):
                        return body

                return _Resp()

            def close(self):
                self.closed = True

        def factory(host, port, timeout=None):
            return _Conn(host, port, timeout)

        default = sim_script._local_bounded_rpc_call(
            "plecs.simulate", [], allow_network_call=True, port=1080, timeout_s=500.0, connection_factory=factory
        )
        self.assertEqual(default["timeout_s"], 120.0)
        self.assertTrue(default["timeout_clamped"])
        self.assertEqual(recorded[-1].timeout, 120.0)
        extended = sim_script._local_bounded_rpc_call(
            "plecs.simulate",
            [],
            allow_network_call=True,
            port=1080,
            timeout_s=620.0,
            max_timeout_s=620.0,
            connection_factory=factory,
        )
        self.assertEqual(extended["timeout_s"], 620.0)
        self.assertFalse(extended["timeout_clamped"])
        self.assertEqual(extended["max_timeout_s"], 620.0)
        self.assertEqual(recorded[-1].timeout, 620.0)
        over = sim_script._local_bounded_rpc_call(
            "plecs.simulate",
            [],
            allow_network_call=True,
            port=1080,
            timeout_s=700.0,
            max_timeout_s=620.0,
            connection_factory=factory,
        )
        self.assertEqual(over["timeout_s"], 620.0)
        self.assertTrue(over["timeout_clamped"])
        bad_cap = sim_script._local_bounded_rpc_call(
            "plecs.simulate",
            [],
            allow_network_call=True,
            port=1080,
            timeout_s=10.0,
            max_timeout_s=0.0,
            connection_factory=factory,
        )
        self.assertEqual(bad_cap["error_type"], "ValueError")
        self.assertFalse(bad_cap["network_call_attempted"])

    def _run_main_closed(self, extra_args):
        with tempfile.TemporaryDirectory(prefix="pmdos_llc_long_cli_") as td:
            base = Path(td)
            model = base / "LLC16K.plecs"
            model.write_bytes(MODEL_TEXT.encode("utf-8"))
            out = base / "plan.json"
            args = [
                "--output",
                str(out),
                "--model",
                str(model),
                "--temp-root",
                str(base / "temp"),
                "--result-dir",
                str(base / "results"),
                "--port-probe-timeout",
                "0.1",
                "--rpc-timeout",
                "1.0",
                "--sim-rpc-timeout",
                "620",
                "--plecs-timeout",
                "600",
                "--output-samples",
                "1001",
                "--quiet",
            ] + extra_args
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
                try:
                    rc = sim_script.main(args)
                except SystemExit as exc:
                    rc = exc.code
            doc = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None
            return rc, doc, out_buf.getvalue(), err_buf.getvalue(), rpc_mock

    def test_cli_requires_opt_in_for_above_120_and_allows_620_with_opt_in(self):
        rc, doc, _stdout, _stderr, rpc_mock = self._run_main_closed([])
        self.assertEqual(rc, 2)
        self.assertIsNone(doc)
        rpc_mock.assert_not_called()

        rc, doc, _stdout, _stderr, rpc_mock = self._run_main_closed(
            ["--allow-extended-sim-timeout", "--long-summary-output", "ignored_summary.json", "--long-waveform-output", "ignored_waveform.csv"]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(doc["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertTrue(doc["flags"]["allow_extended_sim_timeout"])
        self.assertTrue(doc["flags"]["long_outputs_requested"])
        self.assertEqual(doc["planned_calls"][1]["timeout_s"], 620.0)
        self.assertEqual(doc["planned_calls"][1]["params"][1]["SolverOpts"]["Timeout"], 600.0)
        self.assertEqual(len(doc["planned_calls"][1]["params"][1]["SolverOpts"]["OutputTimes"]), 1001)
        self.assertFalse(doc["execution"]["attempted"])
        rpc_mock.assert_not_called()

    def test_cli_rejects_above_620_even_with_opt_in(self):
        # argparse error exits 2 before any file/network action.
        parser = sim_script.build_parser()
        args = parser.parse_args(
            ["--allow-extended-sim-timeout", "--sim-rpc-timeout", "621", "--plecs-timeout", "600", "--quiet"]
        )
        self.assertEqual(args.sim_rpc_timeout, 621.0)
        with mock.patch.object(sim_script, "probe_tcp_port", side_effect=AssertionError("must not probe")), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            sim_script.main(["--allow-extended-sim-timeout", "--sim-rpc-timeout", "621", "--quiet"])
        self.assertEqual(ctx.exception.code, 2)

    def test_cli_waveform_output_requires_summary_output(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            sim_script.main(["--long-waveform-output", "x.csv", "--quiet"])
        self.assertEqual(ctx.exception.code, 2)


class _LongFlowCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="pmdos_llc_long_flow_")
        self.base = Path(self._td.name)
        self.model = self.base / "LLC16K.plecs"
        self.model.write_bytes(MODEL_TEXT.encode("utf-8"))
        self.model_sha = _file_digest(self.model)
        self.temp_root = self.base / "temp_root"
        self.temp_root.mkdir()
        self.summary = self.base / "results" / "llc_sim_long_summary_v016.json"
        self.waveform = self.base / "results" / "llc16k_waveforms_long_v016.csv"

    def tearDown(self):
        self._td.cleanup()

    def _run(self, *, simulate_payload, waveform_max_bytes=150_000, waveform_output=True):
        rpc = _FakeRpc(load=_rpc_ok("plecs.load", result=0, timeout_s=5.0), close=_rpc_ok("plecs.close", result=0, timeout_s=5.0))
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
                rpc_timeout_s=5.0,
                sim_rpc_timeout_s=620.0,
                sim_rpc_timeout_cap_s=620.0,
                plecs_timeout_s=600.0,
                output_samples=1001,
                long_summary_output=self.summary,
                long_waveform_output=self.waveform if waveform_output else None,
                long_waveform_max_bytes=waveform_max_bytes,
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


class TestLongMockFlow(_LongFlowCase):
    def test_success_writes_summary_and_small_csv_and_cleans_raw(self):
        raw = _sample_sim_result(n_time=1001)
        payload = lambda method, params, **kw: _rpc_ok(method, result=raw, timeout_s=kw["timeout_s"])
        plan, rpc, local_mock, cap = self._run(simulate_payload=payload)

        self.assertEqual(rpc.methods, ["plecs.load", "plecs.close"])
        local_mock.assert_called_once()
        self.assertEqual(cap["method"], "plecs.simulate")
        self.assertEqual(cap["params"][0], plan["execution"]["temp_model_name"])
        self.assertEqual(cap["kwargs"]["timeout_s"], 620.0)
        self.assertEqual(cap["kwargs"]["max_timeout_s"], 620.0)
        self.assertTrue(cap["kwargs"]["allow_network_call"])
        opts = cap["params"][1]
        self.assertEqual(opts["OutputFormat"], "Plain")
        self.assertEqual(opts["SolverOpts"]["Timeout"], 600.0)
        self.assertEqual(opts["SolverOpts"]["OutputTimesOption"], "specified")
        self.assertEqual(len(opts["SolverOpts"]["OutputTimes"]), 1001)
        self.assertAlmostEqual(opts["SolverOpts"]["OutputTimes"][-1], 0.475, places=12)

        self.assertEqual(plan["status"], "UNVERIFIED")
        self.assertIsNone(plan["block_code"])
        self.assertTrue(plan["live_simulation_executed"])
        self.assertTrue(plan["simulation_result_received"])
        self.assertEqual(plan["physical_verification"], "UNVERIFIED")
        self.assertTrue(plan["flags"]["allow_extended_sim_timeout"])
        self.assertTrue(plan["flags"]["long_outputs_requested"])
        self.assertEqual(plan["execution"]["result_mode"], "long_v016")
        self.assertEqual(plan["execution"]["simulate_client"], "script_local_bounded_xmlrpc")
        self.assertEqual(plan["execution"]["source_sha256_after"], self.model_sha)
        self.assertEqual(_file_digest(self.model), self.model_sha)
        self.assertTrue(plan["model"]["source_unchanged"])

        roles = {item["role"]: item for item in plan["execution"]["result_files"]}
        self.assertEqual(set(roles), {"waveform_csv", "result_json"})
        self.assertEqual(roles["result_json"]["path"], str(self.summary))
        self.assertEqual(roles["waveform_csv"]["path"], str(self.waveform))
        self.assertTrue(self.summary.is_file())
        self.assertTrue(self.waveform.is_file())
        self.assertLess(self.summary.stat().st_size, 100_000)
        self.assertLess(self.waveform.stat().st_size, 150_000)
        self.assertEqual(roles["result_json"]["sha256"], _file_digest(self.summary))
        self.assertEqual(roles["waveform_csv"]["sha256"], _file_digest(self.waveform))

        summary = json.loads(self.summary.read_text(encoding="utf-8"))
        self.assertEqual(summary["schema_version"], "plecs_llc_long_summary_v016")
        self.assertEqual(summary["status"], "UNVERIFIED_LIVE_WAVEFORM_RETURNED")
        self.assertEqual(summary["verification_status"], "UNVERIFIED")
        self.assertEqual(summary["physical_verification"], "UNVERIFIED")
        self.assertEqual(summary["hardware_release"], "NOT_RELEASED")
        self.assertIn("No convergence", summary["verification_note"])
        self.assertEqual(summary["source_model"]["sha256"], self.model_sha)
        temp_model = plan["execution"]["temp_model_name"]
        self.assertEqual(summary["temp_model"]["model_name"], temp_model)
        self.assertEqual(summary["temp_model"]["temp_copy_sha256_before"], plan["execution"]["temp_copy_sha256_before"])
        self.assertEqual(summary["temp_model"]["temp_copy_expected_sha256"], plan["execution"]["temp_copy_expected_sha256"])
        self.assertEqual(summary["output"]["parse_ok"], True)
        self.assertEqual(summary["output"]["output_points"], 1001)
        self.assertEqual(summary["output"]["time_count"], 1001)
        self.assertEqual(summary["output"]["signal_count"], 3)
        self.assertEqual(summary["output"]["time_first_s"], 0.0)
        self.assertAlmostEqual(summary["output"]["time_last_s"], 0.475, places=12)
        self.assertTrue(summary["output"]["time_monotonic_non_decreasing"])
        self.assertEqual(summary["rpc"]["methods"], ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(summary["rpc"]["elapsed_s"]["simulate"], plan["execution"]["rpc_calls"][1]["elapsed_s"])
        self.assertGreaterEqual(summary["rpc"]["elapsed_s"]["total_all_recorded_calls"], summary["rpc"]["elapsed_s"]["simulate"])
        # Parameters/include timeout in summary RPC record.
        sim_call = [c for c in summary["rpc"]["calls"] if c["method"] == "plecs.simulate"][0]
        self.assertEqual(sim_call["timeout_s_requested"], 620.0)
        self.assertEqual(sim_call["params_summary"][1]["SolverOpts"]["Timeout"], 600.0)
        self.assertEqual(sim_call["params_summary"][1]["OutputFormat"], "Plain")

        # Independent stats check against the raw mock values.
        times = raw["Time"]
        cols = [[row[j] for row in raw["Values"]] for j in range(3)]
        stats = summary["statistics"]["per_signal"]
        self.assertEqual(len(stats), 3)
        for j, col in enumerate(cols):
            item = stats[j]
            self.assertEqual(item["signal"], f"signal_{j + 1}")
            self.assertEqual(item["sample_count"], 1001)
            self.assertAlmostEqual(item["start"], col[0], places=12)
            self.assertAlmostEqual(item["end"], col[-1], places=12)
            self.assertAlmostEqual(item["min"], min(col), places=12)
            self.assertAlmostEqual(item["max"], max(col), places=12)
            peak_idx = max(range(len(col)), key=lambda i: (abs(col[i]), -i))
            self.assertAlmostEqual(item["peak_abs"], abs(col[peak_idx]), places=12)
            self.assertAlmostEqual(item["peak_signed"], col[peak_idx], places=12)
            self.assertEqual(item["peak_index"], peak_idx)
            self.assertAlmostEqual(item["peak_time_s"], times[peak_idx], places=12)
            self.assertEqual(item["head_window_samples"], 101)
            self.assertEqual(item["tail_window_samples"], 101)
            head = col[:101]
            tail = col[-101:]
            self.assertAlmostEqual(item["head_rms_10pct"], math.sqrt(sum(v * v for v in head) / len(head)), places=12)
            self.assertAlmostEqual(item["tail_rms_10pct"], math.sqrt(sum(v * v for v in tail) / len(tail)), places=12)
        self.assertAlmostEqual(stats[1]["peak_signed"], -2.5, places=12)

        # CSV consistency with summary.
        wf = summary["waveform_csv"]
        self.assertTrue(wf["written"])
        self.assertEqual(wf["path"], str(self.waveform))
        self.assertEqual(wf["sha256"], _file_digest(self.waveform))
        self.assertEqual(wf["rows"], 1001)
        self.assertEqual(wf["columns"], 4)
        self.assertEqual(wf["decimation_stride"], 1)
        with open(self.waveform, "r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["time_s", "signal_1", "signal_2", "signal_3"])
        self.assertEqual(len(rows), 1002)
        self.assertAlmostEqual(float(rows[1][0]), 0.0, places=12)
        self.assertAlmostEqual(float(rows[-1][0]), 0.475, places=12)
        self.assertAlmostEqual(float(rows[1][1]), stats[0]["start"], places=9)
        self.assertAlmostEqual(float(rows[-1][1]), stats[0]["end"], places=9)

        # Raw result hash recorded and temp dir + raw file cleaned with manifest.
        cleanup = plan["execution"]["cleanup"]
        self.assertTrue(cleanup["deleted"])
        self.assertFalse(cleanup["kept"])
        self.assertFalse(Path(cleanup["temp_dir"]).exists())
        self.assertEqual(list(self.temp_root.iterdir()), [])
        manifest = {item["path"]: item for item in cleanup["manifest"]}
        self.assertEqual(set(manifest), {f"{temp_model}.plecs", "raw_plecs_simulate_result.json"})
        self.assertEqual(cleanup["manifest_files"], 2)
        self.assertEqual(cleanup["manifest_total_bytes"], sum(item["size_bytes"] for item in manifest.values()))
        raw_entry = manifest["raw_plecs_simulate_result.json"]
        self.assertGreater(raw_entry["size_bytes"], 0)
        self.assertTrue(_is_hex64(raw_entry["sha256"]))
        self.assertEqual(plan["execution"]["raw_result_file"]["sha256"], raw_entry["sha256"])
        self.assertEqual(plan["execution"]["raw_result_file"]["size_bytes"], raw_entry["size_bytes"])
        self.assertEqual(summary["raw_result"]["sha256"], raw_entry["sha256"])
        self.assertEqual(summary["raw_result"]["size_bytes"], raw_entry["size_bytes"])
        self.assertEqual(manifest[f"{temp_model}.plecs"]["sha256"], plan["execution"]["temp_copy_sha256_before"])
        self.assertEqual(manifest[f"{temp_model}.plecs"]["sha256"], plan["execution"]["temp_copy_sha256_after"])

    def test_waveform_csv_is_omitted_when_compact_size_not_below_limit(self):
        raw = _sample_sim_result(n_time=101)
        payload = lambda method, params, **kw: _rpc_ok(method, result=raw, timeout_s=kw["timeout_s"])
        plan, _, _, _ = self._run(simulate_payload=payload, waveform_max_bytes=50)
        self.assertEqual(plan["status"], "UNVERIFIED")
        self.assertTrue(plan["live_simulation_executed"])
        roles = {item["role"] for item in plan["execution"]["result_files"]}
        self.assertEqual(roles, {"result_json"})
        self.assertTrue(self.summary.is_file())
        self.assertFalse(self.waveform.exists())
        summary = json.loads(self.summary.read_text(encoding="utf-8"))
        wf = summary["waveform_csv"]
        self.assertFalse(wf["written"])
        self.assertEqual(wf["reason"], "compact_csv_not_below_max_bytes")
        self.assertGreaterEqual(wf["would_be_size_bytes"], 50)
        self.assertTrue(wf["sample_rows"])
        self.assertLess(self.summary.stat().st_size, 100_000)
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])

    def test_simulate_fault_writes_no_summary_and_cleans_without_raw(self):
        payload = lambda method, params, **kw: _rpc_fault(method)
        plan, rpc, local_mock, cap = self._run(simulate_payload=payload)
        self.assertEqual(rpc.methods, ["plecs.load", "plecs.close"])
        local_mock.assert_called_once()
        self.assertEqual(cap["kwargs"]["timeout_s"], 620.0)
        self.assertEqual(cap["kwargs"]["max_timeout_s"], 620.0)
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_SIMULATE")
        self.assertFalse(plan["live_simulation_executed"])
        self.assertFalse(plan["simulation_result_received"])
        self.assertEqual(plan["physical_verification"], "UNVERIFIED")
        self.assertEqual(plan["execution"]["result_files"], [])
        self.assertEqual(plan["execution"]["result_summary"], None)
        self.assertIsNone(plan["execution"]["raw_result_file"])
        self.assertFalse(self.summary.exists())
        self.assertFalse(self.waveform.exists())
        methods = [c["method"] for c in plan["execution"]["rpc_calls"]]
        self.assertEqual(methods, ["plecs.load", "plecs.simulate", "plecs.close"])
        sim_rec = plan["execution"]["rpc_calls"][1]
        self.assertEqual(sim_rec["timeout_s_requested"], 620.0)
        self.assertEqual(sim_rec["fault_code"], -34000)
        self.assertIn("exceeded maximum runtime", sim_rec["fault_string"])
        self.assertIn("exceeded maximum runtime", plan["execution"]["error"])
        cleanup = plan["execution"]["cleanup"]
        self.assertTrue(cleanup["deleted"])
        self.assertEqual(cleanup["manifest_files"], 1)
        self.assertEqual(cleanup["manifest_total_bytes"], cleanup["manifest"][0]["size_bytes"])
        self.assertGreater(cleanup["manifest_total_bytes"], 0)
        self.assertEqual([i["path"] for i in cleanup["manifest"]], [f"{plan['execution']['temp_model_name']}.plecs"])
        self.assertEqual(cleanup["manifest"][0]["sha256"], plan["execution"]["temp_copy_sha256_before"])
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertEqual(_file_digest(self.model), self.model_sha)

    def test_simulate_client_timeout_is_classified_and_cleaned(self):
        payload = lambda method, params, **kw: _rpc_timeout(method, timeout_s=620.0)
        plan, _, _, _ = self._run(simulate_payload=payload)
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_SIMULATE_TIMEOUT")
        self.assertFalse(plan["live_simulation_executed"])
        self.assertFalse(self.summary.exists())
        self.assertFalse(self.waveform.exists())
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(plan["execution"]["rpc_calls"][1]["error_type"], "TimeoutError")
        self.assertIn("timed out", plan["execution"]["error"])


class TestRecordedV016ArtifactsReadOnly(unittest.TestCase):
    """Read-only consistency checks for the actual recorded V0.1.6 attempt."""

    def _load(self, name):
        path = LIVE_DIR / name
        if not path.is_file():
            self.skipTest(f"recorded artifact not present: {name}")
        return path, json.loads(path.read_text(encoding="utf-8"))

    def test_v015_artifacts_remain_untouched(self):
        expected = {
            "llc_sim_run_v015.json": "bada58e50fac90968303f1912597a28d8b03e620347bdb6f53a21e45499d3eb3",
            "llc_sim_run_partial_v015.json": "4cfba38b2836cc15bf1aff72dd121a9055b296e0dbcead25bc849061c78ea9a7",
            "llc_sim_plan_v015.json": "e0c7ba7b314a3083a952054570d4f9869eb48368173deb72ce4f074c4347cc89",
            "llc_sim_live_attempt_summary_v015.json": "a0e5495c97d577b4e27b9af096560035bd0b65d7bcc5b8a740c1edbedb242bb9",
            "probe_summary.json": "fad828881002ed0f64ab9afe92d68ea5a6773eb5be19409f9c4951050dad7482",
            "rpc_transport_probe_v015.json": "f8c4bbaed3c165d65ca3bf249b992d9e0eca4db14ea1ab74874a478404d1c0f6",
        }
        for name, sha in expected.items():
            path = LIVE_DIR / name
            if path.is_file():
                # Pinned hashes were recorded on Windows CRLF checkout; Linux CI
                # checks out LF. Verify raw or equivalent line-ending variant.
                raw = path.read_bytes()
                lf = raw.replace(b"\r\n", b"\n")
                crlf = lf.replace(b"\n", b"\r\n")
                variants = {hashlib.sha256(b).hexdigest() for b in (raw, lf, crlf)}
                self.assertIn(sha, variants, msg=name)

    def test_run_long_v016_schema_hashes_and_outcome(self):
        path, doc = self._load("llc_sim_run_long_v016.json")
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
        if SOURCE_PATH.is_file():
            self.assertEqual(_file_digest(SOURCE_PATH), SOURCE_SHA256)
            self.assertEqual(SOURCE_PATH.stat().st_size, SOURCE_SIZE_BYTES)

        execution = doc["execution"]
        self.assertTrue(execution["attempted"])
        self.assertEqual(execution["source_sha256_after"], SOURCE_SHA256)
        self.assertIsNotNone(datetime.fromisoformat(doc["generated_at"]).tzinfo)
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
        self.assertEqual(execution["result_mode"], "long_v016")

        planned = doc["planned_calls"]
        self.assertEqual([c["method"] for c in planned], ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(planned[0]["params"][0], execution["temp_copy_template"])
        self.assertEqual(
            execution["temp_copy"].replace("\\", "/"),
            execution["temp_dir"].replace("\\", "/").rstrip("/") + f"/{temp_model}.plecs",
        )
        sim_plan = planned[1]
        self.assertEqual(sim_plan["params"][0], temp_model)
        self.assertEqual(sim_plan["timeout_s"], 620.0)
        opts = sim_plan["params"][1]
        self.assertEqual(opts["OutputFormat"], "Plain")
        self.assertEqual(opts["SolverOpts"]["Timeout"], 600.0)
        self.assertEqual(opts["SolverOpts"]["OutputTimesOption"], "specified")
        self.assertEqual(len(opts["SolverOpts"]["OutputTimes"]), 1001)
        self.assertEqual(opts["SolverOpts"]["OutputTimes"][0], 0.0)
        self.assertAlmostEqual(opts["SolverOpts"]["OutputTimes"][-1], 0.475, places=12)
        self.assertEqual(planned[2]["params"], [temp_model])

        window = doc["simulation_window"]
        self.assertEqual(window["source"], "model_header")
        self.assertTrue(window["covers_full_model_header_window"])
        self.assertEqual(window["time_span_s"], 0.475)
        self.assertEqual(window["stop_time_s"], 0.475)
        self.assertEqual(window["output_times_points"], 1001)

        calls = execution["rpc_calls"]
        self.assertEqual([c["method"] for c in calls], ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(calls[0]["status"], "VERIFIED_LIVE")
        self.assertTrue(calls[0]["called"])
        self.assertEqual(calls[0]["params_summary"]["path"], execution["temp_copy"])
        self.assertEqual(calls[1]["params_summary"][0], temp_model)
        self.assertEqual(calls[1]["timeout_s_requested"], 620.0)
        self.assertEqual(calls[2]["params_summary"], [temp_model])

        cleanup = execution["cleanup"]
        self.assertTrue(cleanup["deleted"])
        self.assertFalse(cleanup["kept"])
        self.assertFalse(Path(cleanup["temp_dir"]).exists())
        manifest = {item["path"]: item for item in cleanup["manifest"]}
        self.assertIn(f"{temp_model}.plecs", manifest)
        self.assertEqual(manifest[f"{temp_model}.plecs"]["sha256"], execution["temp_copy_sha256_before"])
        self.assertEqual(cleanup["manifest_files"], len(manifest))
        self.assertEqual(cleanup["manifest_total_bytes"], sum(item["size_bytes"] for item in manifest.values()))
        for item in manifest.values():
            self.assertTrue(_is_hex64(item["sha256"]))
            self.assertGreater(item["size_bytes"], 0)
        if TEMP_ROOT.is_dir():
            leftovers = sorted(
                p.name for p in TEMP_ROOT.iterdir() if p.name.startswith(("plecs_llc_sim_tmp_", "plecs_llc_long_tmp_"))
            )
            self.assertEqual(leftovers, [])

        summary_path = LIVE_DIR / "llc_sim_long_summary_v016.json"
        waveform_path = LIVE_DIR / "llc16k_waveforms_long_v016.csv"
        if doc["live_simulation_executed"]:
            self.assertTrue(doc["simulation_result_received"])
            self.assertEqual(doc["status"], "UNVERIFIED")
            self.assertIsNone(doc["block_code"])
            self.assertFalse(doc["blocked"])
            self.assertEqual(calls[1]["status"], "VERIFIED_LIVE")
            self.assertTrue(calls[1]["result_received"])
            self.assertIsNone(calls[1]["fault_code"])
            self.assertTrue(summary_path.is_file())
            self.assertLess(summary_path.stat().st_size, 100_000)
            self.assertIsNotNone(execution["raw_result_file"])
            self.assertIn("raw_plecs_simulate_result.json", manifest)
            raw_entry = manifest["raw_plecs_simulate_result.json"]
            self.assertEqual(raw_entry["sha256"], execution["raw_result_file"]["sha256"])
            self.assertEqual(raw_entry["size_bytes"], execution["raw_result_file"]["size_bytes"])
            roles = {item["role"]: item for item in execution["result_files"]}
            self.assertEqual(roles["result_json"]["path"], str(summary_path))
            self.assertEqual(roles["result_json"]["sha256"], _file_digest(summary_path))
            self.assertEqual(roles["result_json"]["size_bytes"], summary_path.stat().st_size)

            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["schema_version"], "plecs_llc_long_summary_v016")
            self.assertEqual(summary["status"], "UNVERIFIED_LIVE_WAVEFORM_RETURNED")
            self.assertEqual(summary["verification_status"], "UNVERIFIED")
            self.assertEqual(summary["physical_verification"], "UNVERIFIED")
            self.assertEqual(summary["hardware_release"], "NOT_RELEASED")
            self.assertIn("No convergence", summary["verification_note"])
            self.assertEqual(summary["source_model"]["sha256"], SOURCE_SHA256)
            self.assertEqual(summary["temp_model"]["model_name"], temp_model)
            self.assertEqual(summary["temp_model"]["temp_copy_sha256_before"], execution["temp_copy_sha256_before"])
            self.assertEqual(summary["raw_result"]["sha256"], raw_entry["sha256"])
            self.assertEqual(summary["raw_result"]["size_bytes"], raw_entry["size_bytes"])
            self.assertEqual(summary["rpc"]["methods"], ["plecs.load", "plecs.simulate", "plecs.close"])
            self.assertEqual(summary["rpc"]["elapsed_s"]["simulate"], calls[1]["elapsed_s"])
            self.assertEqual(summary["rpc"]["elapsed_s"]["load"], calls[0]["elapsed_s"])
            self.assertEqual(summary["rpc"]["elapsed_s"]["close"], calls[2]["elapsed_s"])
            sim_call = [c for c in summary["rpc"]["calls"] if c["method"] == "plecs.simulate"][0]
            self.assertEqual(sim_call["timeout_s_requested"], 620.0)
            self.assertEqual(sim_call["timeout_s"], 620.0)
            self.assertFalse(sim_call["timeout_clamped"])
            self.assertEqual(sim_call["params_summary"][1]["SolverOpts"]["Timeout"], 600.0)
            self.assertEqual(sim_call["params_summary"][1]["SolverOpts"]["OutputTimesOption"], "specified")
            self.assertEqual(sim_call["params_summary"][1]["OutputFormat"], "Plain")

            output = summary["output"]
            self.assertTrue(output["parse_ok"])
            self.assertEqual(output["output_points"], 1001)
            self.assertEqual(output["time_count"], 1001)
            self.assertGreaterEqual(output["signal_count"], 1)
            self.assertEqual(output["time_first_s"], 0.0)
            self.assertAlmostEqual(output["time_last_s"], 0.475, places=12)
            self.assertTrue(output["time_monotonic_non_decreasing"])
            stats = summary["statistics"]["per_signal"]
            self.assertEqual(len(stats), min(output["signal_count"], 64))
            for item in stats:
                for key in ("start", "end", "min", "max", "peak_abs", "peak_signed", "mean", "rms", "head_rms_10pct", "tail_rms_10pct"):
                    self.assertIsInstance(item[key], (int, float), msg=f"{item['signal']}.{key}")
                    self.assertTrue(math.isfinite(item[key]), msg=f"{item['signal']}.{key}")
                self.assertEqual(item["head_window_samples"], max(1, math.ceil(0.10 * output["sample_count"])))
                self.assertEqual(item["tail_window_samples"], max(1, math.ceil(0.10 * output["sample_count"])))
                self.assertEqual(item["sample_count"], output["sample_count"])
                self.assertGreaterEqual(item["peak_abs"], 0.0)
            self.assertIn("unverified", " ".join(summary["limitations"]).lower())

            wf = summary["waveform_csv"]
            if wf["written"]:
                self.assertTrue(waveform_path.is_file())
                self.assertEqual(wf["path"], str(waveform_path))
                self.assertEqual(wf["sha256"], _file_digest(waveform_path))
                self.assertEqual(wf["size_bytes"], waveform_path.stat().st_size)
                self.assertLess(waveform_path.stat().st_size, 150_000)
                self.assertEqual(roles["waveform_csv"]["sha256"], wf["sha256"])
                self.assertEqual(wf["numeric_format"], ".9g")
                self.assertLessEqual(wf["rows"], 2001)
                with open(waveform_path, "r", encoding="utf-8", newline="") as handle:
                    rows = list(csv.reader(handle))
                self.assertEqual(rows[0], ["time_s"] + [f"signal_{i + 1}" for i in range(output["signal_count"])])
                self.assertEqual(len(rows) - 1, wf["rows"])
                self.assertEqual(len(rows[0]), output["signal_count"] + 1)
                self.assertAlmostEqual(float(rows[1][0]), 0.0, places=12)
                self.assertAlmostEqual(float(rows[-1][0]), 0.475, places=12)
                if wf["decimation_stride"] == 1:
                    for j, item in enumerate(stats):
                        self.assertAlmostEqual(float(rows[1][j + 1]), item["start"], places=7)
                        self.assertAlmostEqual(float(rows[-1][j + 1]), item["end"], places=7)
            else:
                self.assertEqual(wf["reason"], "compact_csv_not_below_max_bytes")
                self.assertTrue(wf["sample_rows"])
                self.assertGreaterEqual(wf["would_be_size_bytes"], wf["max_size_bytes"])
                self.assertFalse(waveform_path.exists())
        else:
            self.assertEqual(doc["status"], "FAILED")
            self.assertIn(doc["block_code"], {"FAILED_RPC_SIMULATE", "FAILED_RPC_SIMULATE_TIMEOUT"})
            self.assertFalse(doc["simulation_result_received"])
            self.assertEqual(execution["result_files"], [])
            self.assertEqual(execution["result_summary"], None)
            self.assertIsNone(execution["raw_result_file"])
            self.assertNotIn("raw_plecs_simulate_result.json", manifest)
            self.assertEqual(len(manifest), 1)
            self.assertFalse(summary_path.exists())
            self.assertFalse(waveform_path.exists())
            self.assertTrue(calls[1].get("fault_string") or calls[1].get("error"))
            self.assertFalse(calls[1].get("called"))
            self.assertTrue(calls[1]["timeout_s_requested"] == 620.0)
            if calls[1]["error_type"] == "TimeoutError":
                self.assertEqual(doc["block_code"], "FAILED_RPC_SIMULATE_TIMEOUT")
            else:
                self.assertEqual(calls[1]["fault_code"], -34000)
                self.assertIn("exceeded maximum runtime", calls[1]["fault_string"])
                self.assertEqual(doc["block_code"], "FAILED_RPC_SIMULATE")


if __name__ == "__main__":
    unittest.main()
