"""Offline unit tests for scripts/run_plecs_llc_sim.py (V0.1.5).

No real socket, no HTTP connection, no PLECS process and no real RPC call is made:
TCP results come from fake socket classes, the environment probe and
``adapter.call_plecs_rpc`` are mocked, and every file write goes to temporary
directories.  The only "VERIFIED_LIVE" payloads below are mocked fixtures used to
exercise the script's state machine; they are not simulation evidence.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
import xmlrpc.client
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_plecs_llc_sim.py"
PROBE_ARTIFACT = ROOT / "artifacts" / "plecs_live" / "probe_summary.json"

_spec = importlib.util.spec_from_file_location("run_plecs_llc_sim_under_test", SCRIPT)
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


# ---------------------------------------------------------------------------
# Fake sockets (no OS socket is created)
# ---------------------------------------------------------------------------


class _RefusedSocket:
    instances: list["_RefusedSocket"] = []

    def __init__(self, *args, **kwargs):
        self.args = args
        self.timeout = None
        self.closed = False
        self.address = None
        _RefusedSocket.instances.append(self)

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, address):
        self.address = address
        raise ConnectionRefusedError(10061, "Connection refused")

    def close(self):
        self.closed = True


class _OpenSocket:
    instances: list["_OpenSocket"] = []

    def __init__(self, *args, **kwargs):
        self.args = args
        self.timeout = None
        self.closed = False
        self.address = None
        _OpenSocket.instances.append(self)

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, address):
        self.address = address
        # Accepts immediately; the port probe never sends bytes.

    def close(self):
        self.closed = True


class _TimeoutSocket(_OpenSocket):
    instances: list["_TimeoutSocket"] = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _TimeoutSocket.instances.append(self)

    def connect(self, address):
        self.address = address
        raise TimeoutError("timed out")


def _socket_factory(cls, created=None):
    def factory(*args, **kwargs):
        sock = cls(*args, **kwargs)
        if created is not None:
            created.append(sock)
        return sock

    return factory


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _fake_env(state="enabled", enabled=True, port=1080, version="4.7.5"):
    return {
        "capability": "M09_PLECS",
        "schema_version": "plecs_probe_v012",
        "version": version,
        "installation": {
            "found": True,
            "version": version,
            "version_source": "windows_file_versioninfo",
            "primary_executable": r"D:\PLECS\PLECS.exe",
            "server_executable": r"D:\PLECS\PLECS_server.exe",
            "executable_paths": [r"D:\PLECS\PLECS.exe", r"D:\PLECS\PLECS_server.exe"],
            "examples_dir_exists": True,
            "launch_attempted": False,
        },
        "rpc": {
            "source": "windows_registry",
            "state": state,
            "enabled": enabled,
            "port": port,
            "endpoint": f"http://127.0.0.1:{port}/RPC2" if enabled and port else None,
            "host": "127.0.0.1",
            "path": "/RPC2",
            "registry_key": r"HKCU\Software\Plexim\PLECS4.7",
            "settings_path": None,
            "raw": {"XmlRpcEnabled": "true" if enabled else "false", "XmlRpcPort": port},
            "read_only": True,
            "config_modified": False,
            "notes": [],
        },
        "automation": {"status": "UNVERIFIED", "verified_live": False, "live_simulation_executed": False},
    }


def _rpc_ok(method, result=None, *, timeout_s=5.0, timeout_clamped=False):
    """MOCKED adapter.call_plecs_rpc payload for a parsed, non-fault response."""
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


def _rpc_fault(method, message="model not found"):
    """MOCKED XML-RPC fault payload."""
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
        "timeout_s": 5.0,
        "timeout_clamped": False,
        "allow_network_call": True,
        "http_status": 200,
        "result": None,
        "fault_code": 1,
        "fault_string": message,
        "error": f"XML-RPC fault 1: {message}",
        "error_type": "xmlrpc.client.Fault",
        "live_simulation_executed": False,
    }


def _rpc_timeout(method):
    """MOCKED timeout payload."""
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
        "timeout_s": 5.0,
        "timeout_clamped": False,
        "allow_network_call": True,
        "http_status": None,
        "result": None,
        "fault_code": None,
        "fault_string": None,
        "error": "timeout after 5.0s: timed out",
        "error_type": "TimeoutError",
        "live_simulation_executed": False,
    }


def _sample_sim_result(n_time=6, n_signals=3):
    times = [round(i * 0.01, 6) for i in range(n_time)]
    values = [[float((i + 1) * (j + 1)) + 0.5 * j for j in range(n_signals)] for i in range(n_time)]
    return {"Time": times, "Values": values}


class _FakeRpc:
    """Method-keyed fake for adapter.call_plecs_rpc that records every call."""

    def __init__(self, *, load=None, simulate=None, close=None):
        self.responses = {"plecs.load": load, "plecs.simulate": simulate, "plecs.close": close}
        self.calls: list[dict] = []

    def __call__(self, method, params, **kwargs):
        self.calls.append({"method": method, "params": params, "kwargs": kwargs})
        responder = self.responses.get(method)
        if responder is None:
            raise AssertionError(f"unexpected RPC call: {method}")
        if callable(responder):
            return responder(method, params, **kwargs)
        return responder

    @property
    def methods(self):
        return [c["method"] for c in self.calls]


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# TCP port probe
# ---------------------------------------------------------------------------


class TestPortProbe(unittest.TestCase):
    def test_closed_socket(self):
        created: list = []
        result = sim_script.probe_tcp_port(
            host="127.0.0.1", port=1080, timeout_s=0.3, socket_factory=_socket_factory(_RefusedSocket, created)
        )
        self.assertFalse(result["listening"])
        self.assertEqual(result["state"], "CLOSED")
        self.assertEqual(result["error_type"], "ConnectionRefusedError")
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].address, ("127.0.0.1", 1080))
        self.assertEqual(created[0].timeout, 0.3)
        self.assertTrue(created[0].closed)
        self.assertEqual(result["probe"], "tcp_connect_then_close_no_bytes_sent")

    def test_open_socket(self):
        created: list = []
        result = sim_script.probe_tcp_port(
            host="127.0.0.1", port=1080, timeout_s=0.3, socket_factory=_socket_factory(_OpenSocket, created)
        )
        self.assertTrue(result["listening"])
        self.assertEqual(result["state"], "LISTENING")
        self.assertIsNone(result["error"])
        self.assertTrue(created[0].closed)

    def test_timeout_socket_is_not_listening(self):
        created: list = []
        result = sim_script.probe_tcp_port(
            host="127.0.0.1", port=1080, timeout_s=0.2, socket_factory=_socket_factory(_TimeoutSocket, created)
        )
        self.assertFalse(result["listening"])
        self.assertEqual(result["state"], "TIMEOUT")
        self.assertEqual(result["error_type"], "TimeoutError")
        self.assertTrue(created[0].closed)

    def test_default_socket_patched(self):
        with mock.patch.object(sim_script.socket, "socket", _RefusedSocket):
            closed = sim_script.probe_tcp_port(host="127.0.0.1", port=1080, timeout_s=0.1)
        self.assertFalse(closed["listening"])
        with mock.patch.object(sim_script.socket, "socket", _OpenSocket):
            opened = sim_script.probe_tcp_port(host="127.0.0.1", port=1080, timeout_s=0.1)
        self.assertTrue(opened["listening"])


# ---------------------------------------------------------------------------
# Helpers / option builders
# ---------------------------------------------------------------------------


class TestOptionBuilders(unittest.TestCase):
    def test_build_output_times(self):
        times = sim_script.build_output_times(0.0, 0.475, 1001)
        self.assertEqual(len(times), 1001)
        self.assertEqual(times[0], 0.0)
        self.assertAlmostEqual(times[-1], 0.475, places=12)
        steps = {round(b - a, 12) for a, b in zip(times, times[1:])}
        self.assertEqual(len(steps), 1)
        with self.assertRaises(ValueError):
            sim_script.build_output_times(0.0, 0.475, 1)
        with self.assertRaises(ValueError):
            sim_script.build_output_times(0.0, 0.0, 10)
        with self.assertRaises(ValueError):
            sim_script.build_output_times(0.0, -1.0, 10)

    def test_build_simulate_options(self):
        opts = sim_script.build_simulate_options(4.0, [0.0, 0.5, 1.0])
        self.assertEqual(opts["OutputFormat"], "Plain")
        self.assertEqual(opts["SolverOpts"]["Timeout"], 4.0)
        self.assertEqual(opts["SolverOpts"]["OutputTimes"], [0.0, 0.5, 1.0])
        self.assertEqual(opts["SolverOpts"]["OutputTimesOption"], "specified")
        self.assertEqual(set(opts.keys()), {"OutputFormat", "SolverOpts"})

    def test_build_renamed_model_bytes_only_changes_name_header(self):
        data = MODEL_TEXT.encode("utf-8")
        renamed, info = sim_script.build_renamed_model_bytes(data, "LLC16K_PMDOS_TEST")
        self.assertEqual(info["replaced_line"], 2)
        self.assertEqual(info["source_model_name"], "LLC16K")
        self.assertEqual(info["temp_model_name"], "LLC16K_PMDOS_TEST")
        self.assertTrue(info["only_name_header_changed"])
        self.assertEqual(
            renamed.decode("utf-8"), MODEL_TEXT.replace('Name "LLC16K"', 'Name "LLC16K_PMDOS_TEST"')
        )
        self.assertEqual(data.decode("utf-8"), MODEL_TEXT)  # input bytes untouched
        self.assertNotEqual(hashlib.sha256(renamed).hexdigest(), hashlib.sha256(data).hexdigest())
        self.assertEqual(renamed.count(b'Name "LLC16K_PMDOS_TEST"'), 1)
        for bad_name in ('bad"name', "line\nbreak", "", "   "):
            with self.assertRaises(ValueError):
                sim_script.build_renamed_model_bytes(data, bad_name)
        with self.assertRaises(ValueError):
            sim_script.build_renamed_model_bytes(b'Plecs {\r\n  Version "4.7"\r\n}\r\n', "X")
        with self.assertRaises(ValueError):
            sim_script.build_renamed_model_bytes(b"not a plecs model", "X")

    def test_constants(self):
        self.assertEqual(sim_script.SCHEMA_VERSION, "plecs_llc_sim_plan_v015")
        self.assertEqual(sim_script.MAX_SCRIPT_RPC_TIMEOUT_S, 120.0)
        self.assertEqual(sim_script.DEFAULT_OUTPUT, ROOT / "artifacts" / "plecs_live" / "llc_sim_plan_v015.json")
        self.assertEqual(sim_script.DEFAULT_RESULT_DIR, ROOT / "artifacts" / "plecs_live")
        self.assertEqual(sim_script.DEFAULT_TEMP_ROOT, Path(r"D:\Temp\19863\opencode"))
        self.assertEqual(sim_script.TEMP_PREFIX, "plecs_llc_sim_tmp_")
        self.assertEqual(sim_script.adapter.DEFAULT_RPC_HOST, "127.0.0.1")
        self.assertEqual(sim_script.adapter.DEFAULT_RPC_PORT, 1080)
        # No shell/launch capability is imported or referenced.
        source = SCRIPT.read_text(encoding="utf-8")
        for forbidden in ("subprocess", "taskkill", "Start-Process", "os.startfile", "winreg"):
            self.assertNotIn(forbidden, source)


class _FlowCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="pmdos_llc_sim_test_")
        self.base = Path(self._td.name)
        self.model_dir = self.base / "model_src"
        self.model_dir.mkdir()
        self.model = self.model_dir / "LLC16K.plecs"
        self.model.write_bytes(MODEL_TEXT.encode("utf-8"))
        self.model_sha = _file_digest(self.model)
        self.model_mtime = self.model.stat().st_mtime_ns
        self.temp_root = self.base / "temp_root"
        self.temp_root.mkdir()
        self.result_dir = self.base / "results"

    def tearDown(self):
        self._td.cleanup()

    def run_flow(self, *, socket_cls=_RefusedSocket, allow_rpc=False, execute=False, rpc_call=None, **overrides):
        created: list = []
        rpc = rpc_call if rpc_call is not None else mock.Mock(side_effect=AssertionError("RPC must not be called"))
        kwargs = {
            "allow_rpc": allow_rpc,
            "execute": execute,
            "model_path": self.model,
            "temp_root": self.temp_root,
            "result_dir": self.result_dir,
            "port_probe_timeout_s": 0.3,
            "rpc_timeout_s": 1.25,
            "sim_rpc_timeout_s": 4.5,
            "plecs_timeout_s": 3.5,
            "output_samples": 7,
            "keep_temp": False,
            "port_probe": lambda **kw: sim_script.probe_tcp_port(
                socket_factory=_socket_factory(socket_cls, created), **kw
            ),
            "environment_probe": _fake_env,
            "rpc_call": rpc,
        }
        kwargs.update(overrides)
        plan = sim_script.run_llc_sim(**kwargs)
        return plan, rpc, created

    def assert_no_side_effects(self, plan, rpc):
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertFalse(self.result_dir.exists())
        self.assertEqual(_file_digest(self.model), self.model_sha)
        self.assertEqual(self.model.stat().st_mtime_ns, self.model_mtime)
        self.assertFalse(plan["execution"]["attempted"])
        self.assertFalse(plan["rpc_call_attempted"])
        self.assertFalse(plan["live_simulation_executed"])
        self.assertFalse(plan["simulation_result_received"])
        self.assertIsNone(plan["execution"]["temp_dir"])
        self.assertEqual(plan["execution"]["rpc_calls"], [])
        self.assertEqual(plan["execution"]["result_files"], [])
        if hasattr(rpc, "assert_not_called"):
            rpc.assert_not_called()


# ---------------------------------------------------------------------------
# Gates: closed port / dry run / missing authorization
# ---------------------------------------------------------------------------


class TestGates(_FlowCase):
    def _assert_common_plan(self, plan):
        required = (
            "schema_version",
            "capability",
            "generated_at",
            "mode",
            "flags",
            "status",
            "block_code",
            "blocked",
            "live_simulation_executed",
            "simulation_result_received",
            "physical_verification",
            "rpc_call_attempted",
            "port_check",
            "environment",
            "model",
            "limits",
            "planned_calls",
            "execution",
            "warnings",
            "next_steps",
        )
        for key in required:
            self.assertIn(key, plan)
        self.assertEqual(plan["schema_version"], sim_script.SCHEMA_VERSION)
        self.assertEqual(plan["capability"], "M09_PLECS")
        self.assertIsNotNone(datetime.fromisoformat(plan["generated_at"]).tzinfo)
        self.assertEqual(plan["physical_verification"], "UNVERIFIED")
        self.assertEqual(plan["model"]["sha256"], self.model_sha)
        self.assertTrue(plan["model"]["read_only"])
        self.assertEqual(plan["model"]["model_name"], "LLC16K")
        self.assertEqual(plan["model"]["time_span_s"], 0.475)
        self.assertEqual(plan["environment"]["installation"]["version"], "4.7.5")
        self.assertTrue(plan["environment"]["rpc_config"]["read_only"])
        self.assertFalse(plan["environment"]["rpc_config"]["config_modified"])
        self.assertEqual([c["method"] for c in plan["planned_calls"]], ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual([c["order"] for c in plan["planned_calls"]], [1, 2, 3])
        planned_model = plan["execution"]["planned_temp_model_name"]
        self.assertTrue(planned_model.startswith("LLC16K_PMDOS_"))
        self.assertNotEqual(planned_model, "LLC16K")
        sim_call = plan["planned_calls"][1]
        self.assertEqual(sim_call["params"][0], planned_model)
        self.assertEqual(plan["planned_calls"][2]["params"][0], planned_model)
        opts = sim_call["params"][1]
        self.assertEqual(opts["OutputFormat"], "Plain")
        self.assertEqual(opts["SolverOpts"]["Timeout"], 3.5)
        self.assertEqual(len(opts["SolverOpts"]["OutputTimes"]), 7)
        self.assertEqual(opts["SolverOpts"]["OutputTimes"][0], 0.0)
        self.assertAlmostEqual(opts["SolverOpts"]["OutputTimes"][-1], 0.475, places=12)
        self.assertEqual(opts["SolverOpts"]["OutputTimesOption"], "specified")
        self.assertIn("plecs_llc_sim_tmp_<run_id>", plan["planned_calls"][0]["params"][0])
        self.assertTrue(plan["planned_calls"][0]["params"][0].endswith("LLC16K_PMDOS_<run_id>.plecs"))
        self.assertTrue(plan["limits"])
        self.assertTrue(plan["next_steps"])
        # JSON round-trips.
        decoded = json.loads(json.dumps(plan, ensure_ascii=False))
        self.assertEqual(decoded["status"], plan["status"])
        self.assertLessEqual(len(json.dumps(plan, ensure_ascii=False)), 100_000)

    def test_closed_port_default_blocks_without_rpc_or_copy(self):
        plan, rpc, created = self.run_flow(socket_cls=_RefusedSocket)
        self._assert_common_plan(plan)
        self.assert_no_side_effects(plan, rpc)
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertTrue(plan["blocked"])
        self.assertEqual(plan["mode"], "dry_run")
        self.assertFalse(plan["port_check"]["listening"])
        self.assertEqual(plan["port_check"]["state"], "CLOSED")
        self.assertTrue(created[0].closed)
        self.assertTrue(any("nothing is listening" in step for step in plan["next_steps"]))

    def test_closed_port_with_allow_rpc_and_execute_still_never_calls_rpc(self):
        plan, rpc, created = self.run_flow(socket_cls=_RefusedSocket, allow_rpc=True, execute=True)
        self._assert_common_plan(plan)
        self.assert_no_side_effects(plan, rpc)
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertEqual(plan["mode"], "dry_run")
        self.assertTrue(plan["flags"]["allow_rpc"])
        self.assertTrue(plan["flags"]["execute"])
        self.assertEqual(len(created), 1)

    def test_timeout_port_is_blocked_like_closed(self):
        plan, rpc, _ = self.run_flow(socket_cls=_TimeoutSocket, allow_rpc=True, execute=True)
        self.assert_no_side_effects(plan, rpc)
        self.assertEqual(plan["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertEqual(plan["port_check"]["state"], "TIMEOUT")

    def test_time_span_override_marks_partial_window(self):
        plan, rpc, _ = self.run_flow(
            socket_cls=_RefusedSocket, allow_rpc=True, execute=True, time_span_override_s=0.005, output_samples=11
        )
        self.assert_no_side_effects(plan, rpc)
        self.assertEqual(plan["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        window = plan["simulation_window"]
        self.assertEqual(window["source"], "cli_override")
        self.assertFalse(window["covers_full_model_header_window"])
        self.assertEqual(window["time_span_s"], 0.005)
        self.assertEqual(window["model_header_time_span_s"], 0.475)
        self.assertEqual(window["output_times_points"], 11)
        self.assertIn("PARTIAL WINDOW", window["note"])
        opts = plan["planned_calls"][1]["params"][1]
        self.assertEqual(len(opts["SolverOpts"]["OutputTimes"]), 11)
        self.assertAlmostEqual(opts["SolverOpts"]["OutputTimes"][-1], 0.005, places=12)

    def test_full_window_is_default(self):
        plan, _, _ = self.run_flow()
        window = plan["simulation_window"]
        self.assertEqual(window["source"], "model_header")
        self.assertTrue(window["covers_full_model_header_window"])
        self.assertEqual(window["time_span_s"], 0.475)
        self.assertEqual(plan["model"]["time_span_s"], 0.475)

    def test_open_port_default_dry_run_does_not_copy_or_call(self):
        plan, rpc, _ = self.run_flow(socket_cls=_OpenSocket)
        self._assert_common_plan(plan)
        self.assert_no_side_effects(plan, rpc)
        self.assertTrue(plan["port_check"]["listening"])
        self.assertEqual(plan["port_check"]["state"], "LISTENING")
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_DRY_RUN")
        self.assertTrue(plan["blocked"])
        self.assertFalse(plan["flags"]["allow_rpc"])
        self.assertFalse(plan["flags"]["execute"])

    def test_open_port_allow_rpc_without_execute_stays_dry_run(self):
        plan, rpc, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=False)
        self.assert_no_side_effects(plan, rpc)
        self.assertEqual(plan["block_code"], "BLOCKED_DRY_RUN")
        self.assertTrue(plan["flags"]["allow_rpc"])
        self.assertFalse(plan["flags"]["execute"])

    def test_open_port_execute_without_allow_rpc_is_blocked(self):
        plan, rpc, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=False, execute=True)
        self._assert_common_plan(plan)
        self.assert_no_side_effects(plan, rpc)
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_RPC_NOT_AUTHORIZED")
        self.assertFalse(plan["execution"]["attempted"])
        self.assertTrue(any("--allow-rpc" in step for step in plan["next_steps"]))

    def test_missing_model_blocks_execution_without_rpc(self):
        missing = self.base / "missing" / "LLC16K.plecs"
        plan, rpc, _ = self.run_flow(
            socket_cls=_OpenSocket, allow_rpc=True, execute=True, model_path=missing
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_MODEL_NOT_FOUND")
        self.assertFalse(plan["execution"]["attempted"])
        self.assertFalse(plan["rpc_call_attempted"])
        rpc.assert_not_called()
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertIsNone(plan["model"]["sha256"])
        self.assertEqual(plan["warnings"], [])

    def test_model_without_time_span_blocks_execution(self):
        bad_model = self.model_dir / "BadModel.plecs"
        bad_model.write_bytes(b'Plecs {\r\n  Name "BadModel"\r\n  Version "4.7"\r\n}\r\n')
        plan, rpc, _ = self.run_flow(
            socket_cls=_OpenSocket, allow_rpc=True, execute=True, model_path=bad_model
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_MODEL_HEADER_INVALID")
        self.assertFalse(plan["execution"]["attempted"])
        rpc.assert_not_called()
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertEqual(plan["planned_calls"], [])

    def test_environment_probe_failure_is_recorded_not_raised(self):
        def broken_env():
            raise RuntimeError("registry access denied")

        plan, rpc, _ = self.run_flow(socket_cls=_RefusedSocket, environment_probe=broken_env)
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertTrue(any("registry access denied" in w for w in plan["warnings"]))
        rpc.assert_not_called()


# ---------------------------------------------------------------------------
# Execution flow (mocked RPC only)
# ---------------------------------------------------------------------------


class TestExecuteFlow(_FlowCase):
    def test_success_call_sequence_result_files_and_cleanup(self):
        sim_result = _sample_sim_result(n_time=6, n_signals=3)
        seen = {}

        def fake_load(method, params, **kwargs):
            path = Path(params[0])
            seen["load_path"] = path
            seen["load_existed"] = path.is_file()
            seen["load_text"] = path.read_bytes().decode("utf-8") if path.is_file() else None
            seen["load_dir"] = path.parent
            return _rpc_ok(method, result=None, timeout_s=kwargs["timeout_s"])

        def fake_simulate(method, params, **kwargs):
            seen["sim_params"] = params
            return _rpc_ok(method, result=sim_result, timeout_s=kwargs["timeout_s"])

        rpc = _FakeRpc(
            load=fake_load,
            simulate=fake_simulate,
            close=lambda method, params, **kwargs: _rpc_ok(method, result=None, timeout_s=kwargs["timeout_s"]),
        )
        plan, _, created = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)

        # Call sequence and arguments.
        self.assertEqual(rpc.methods, ["plecs.load", "plecs.simulate", "plecs.close"])
        load_call, sim_call, close_call = rpc.calls
        for call in rpc.calls:
            self.assertTrue(call["kwargs"]["allow_network_call"])
            self.assertEqual(call["kwargs"]["host"], "127.0.0.1")
            self.assertEqual(call["kwargs"]["port"], 1080)
        self.assertEqual(load_call["kwargs"]["timeout_s"], 1.25)
        self.assertEqual(sim_call["kwargs"]["timeout_s"], 4.5)
        self.assertEqual(close_call["kwargs"]["timeout_s"], 1.25)

        # The loaded file is a uniquely named temp copy, never the source model.
        temp_model = plan["execution"]["temp_model_name"]
        self.assertTrue(temp_model.startswith("LLC16K_PMDOS_"))
        self.assertNotEqual(temp_model, "LLC16K")
        load_path: Path = seen["load_path"]
        self.assertNotEqual(load_path, self.model)
        self.assertEqual(load_path.name, f"{temp_model}.plecs")
        self.assertTrue(load_path.parent.name.startswith("plecs_llc_sim_tmp_"))
        self.assertEqual(load_path.parent.parent, self.temp_root)
        self.assertTrue(seen["load_existed"])
        expected_text = MODEL_TEXT.replace('Name "LLC16K"', f'Name "{temp_model}"')
        self.assertEqual(seen["load_text"], expected_text)
        expected_sha = hashlib.sha256(expected_text.encode("utf-8")).hexdigest()
        self.assertNotEqual(expected_sha, self.model_sha)
        self.assertEqual(plan["execution"]["temp_copy_expected_sha256"], expected_sha)
        self.assertEqual(plan["execution"]["model_rename"]["replaced_line"], 2)
        self.assertEqual(plan["execution"]["model_rename"]["source_model_name"], "LLC16K")
        self.assertEqual(plan["execution"]["model_rename"]["temp_model_name"], temp_model)
        self.assertEqual(plan["execution"]["simulate_client"], "adapter.call_plecs_rpc")

        # Simulate/close arguments use only the unique temp model name.
        self.assertEqual(sim_call["params"][0], temp_model)
        opts = sim_call["params"][1]
        self.assertEqual(opts["OutputFormat"], "Plain")
        ser = json.loads(json.dumps(opts))
        self.assertEqual(ser["SolverOpts"]["Timeout"], 3.5)
        self.assertEqual(ser["SolverOpts"]["OutputTimesOption"], "specified")
        self.assertEqual(len(ser["SolverOpts"]["OutputTimes"]), 7)
        self.assertEqual(close_call["params"], [temp_model])
        self.assertNotIn("LLC16K", close_call["params"])

        # Plan/result state.
        self.assertEqual(plan["status"], "UNVERIFIED")
        self.assertIsNone(plan["block_code"])
        self.assertFalse(plan["blocked"])
        self.assertEqual(plan["mode"], "execute")
        self.assertTrue(plan["execution"]["attempted"])
        self.assertTrue(plan["simulation_result_received"])
        self.assertTrue(plan["live_simulation_executed"])
        self.assertTrue(plan["rpc_call_attempted"])
        self.assertEqual(plan["physical_verification"], "UNVERIFIED")
        self.assertEqual([c["method"] for c in plan["execution"]["rpc_calls"]], ["plecs.load", "plecs.simulate", "plecs.close"])
        sim_record = plan["execution"]["rpc_calls"][1]
        self.assertTrue(sim_record["result_received"])
        self.assertNotIn("result", sim_record)  # raw waveform is not embedded in the plan
        self.assertEqual(plan["execution"]["temp_dir"], str(seen["load_dir"]))
        self.assertEqual(plan["execution"]["temp_copy"], str(load_path))
        self.assertEqual(plan["execution"]["temp_copy_sha256_before"], expected_sha)
        self.assertEqual(plan["execution"]["temp_copy_sha256_after"], expected_sha)

        # Source model untouched.
        self.assertEqual(_file_digest(self.model), self.model_sha)
        self.assertEqual(self.model.stat().st_mtime_ns, self.model_mtime)
        self.assertTrue(plan["model"]["source_unchanged"])

        # Compact result files.
        roles = {item["role"]: item for item in plan["execution"]["result_files"]}
        self.assertEqual(set(roles), {"waveform_csv", "result_json"})
        csv_path = Path(roles["waveform_csv"]["path"])
        json_path = Path(roles["result_json"]["path"])
        self.assertEqual(csv_path.parent, self.result_dir)
        self.assertEqual(json_path.parent, self.result_dir)
        for item, path in ((roles["waveform_csv"], csv_path), (roles["result_json"], json_path)):
            self.assertTrue(path.is_file())
            self.assertEqual(item["sha256"], _file_digest(path))
            self.assertEqual(item["size_bytes"], path.stat().st_size)
        with open(csv_path, "r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["time_s", "signal_1", "signal_2", "signal_3"])
        self.assertEqual(len(rows), 7)
        self.assertEqual(float(rows[1][0]), 0.0)
        self.assertEqual([float(v) for v in rows[1][1:]], [1.0, 2.5, 4.0])
        result_doc = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(result_doc["verification_status"], "UNVERIFIED")
        self.assertEqual(result_doc["source_model_sha256"], self.model_sha)
        self.assertEqual(result_doc["model_name"], temp_model)
        self.assertEqual(result_doc["result_shape"]["time_count"], 6)
        self.assertEqual(result_doc["result_shape"]["signal_count"], 3)
        self.assertEqual(result_doc["result_shape"]["csv_rows"], 6)
        self.assertEqual(result_doc["result_shape"]["values_orientation"], "rows_time_by_signal")
        self.assertEqual(len(result_doc["per_signal_stats"]), 3)
        self.assertEqual(result_doc["waveform_csv"]["path"], str(csv_path))

        # Temp directory removed with hash manifest.
        cleanup = plan["execution"]["cleanup"]
        self.assertTrue(cleanup["deleted"])
        self.assertFalse(cleanup["kept"])
        self.assertFalse(seen["load_dir"].exists())
        self.assertEqual(list(self.temp_root.iterdir()), [])
        manifest = {item["path"]: item for item in cleanup["manifest"]}
        self.assertEqual(set(manifest), {f"{temp_model}.plecs", "raw_plecs_simulate_result.json"})
        self.assertEqual(manifest[f"{temp_model}.plecs"]["sha256"], expected_sha)
        self.assertEqual(manifest[f"{temp_model}.plecs"]["size_bytes"], len(expected_text.encode("utf-8")))
        self.assertGreater(manifest["raw_plecs_simulate_result.json"]["size_bytes"], 0)
        self.assertEqual(plan["execution"]["raw_result_file"]["sha256"], manifest["raw_plecs_simulate_result.json"]["sha256"])
        result_doc_after = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(result_doc_after["raw_result"]["sha256"], manifest["raw_plecs_simulate_result.json"]["sha256"])
        self.assertTrue(any("UNVERIFIED" in step for step in plan["next_steps"]))

    def test_load_fault_stops_before_simulate_and_close(self):
        rpc = _FakeRpc(load=_rpc_fault("plecs.load", "cannot open model file"))
        plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)
        self.assertEqual(rpc.methods, ["plecs.load"])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_LOAD")
        self.assertTrue(plan["rpc_call_attempted"])
        self.assertFalse(plan["live_simulation_executed"])
        self.assertFalse(plan["simulation_result_received"])
        self.assertIn("plecs.load failed", plan["execution"]["error"])
        self.assertEqual(plan["execution"]["rpc_calls"][0]["fault_string"], "cannot open model file")
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertFalse(self.result_dir.exists())

    def test_load_timeout_is_classified(self):
        rpc = _FakeRpc(load=_rpc_timeout("plecs.load"))
        plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)
        self.assertEqual(rpc.methods, ["plecs.load"])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_LOAD_TIMEOUT")
        self.assertFalse(plan["live_simulation_executed"])
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_simulate_fault_still_closes_and_cleans(self):
        rpc = _FakeRpc(
            load=_rpc_ok("plecs.load"),
            simulate=_rpc_fault("plecs.simulate", "solver error"),
            close=_rpc_ok("plecs.close"),
        )
        plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)
        self.assertEqual(rpc.methods, ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_SIMULATE")
        self.assertFalse(plan["live_simulation_executed"])
        self.assertFalse(plan["simulation_result_received"])
        self.assertIn("solver error", plan["execution"]["error"])
        self.assertIsNone(plan["execution"]["raw_result_file"])
        self.assertEqual(plan["execution"]["result_files"], [])
        self.assertFalse(self.result_dir.exists())
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_simulate_timeout_is_classified_and_close_still_attempted(self):
        rpc = _FakeRpc(
            load=_rpc_ok("plecs.load"),
            simulate=_rpc_timeout("plecs.simulate"),
            close=_rpc_timeout("plecs.close"),
        )
        plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)
        self.assertEqual(rpc.methods, ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_SIMULATE_TIMEOUT")
        self.assertFalse(plan["live_simulation_executed"])
        self.assertIn("timed out", plan["execution"]["error"])
        records = plan["execution"]["rpc_calls"]
        self.assertEqual([r["error_type"] for r in records], [None, "TimeoutError", "TimeoutError"])
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_simulate_unexpected_result_shape_is_failure(self):
        for unexpected in ("some error string", {"Time": [0.0, 1.0]}, {"Values": [[1.0]]}, [1, 2, 3]):
            with self.subTest(unexpected=unexpected):
                rpc = _FakeRpc(
                    load=_rpc_ok("plecs.load"),
                    simulate=_rpc_ok("plecs.simulate", result=unexpected),
                    close=_rpc_ok("plecs.close"),
                )
                with tempfile.TemporaryDirectory(prefix="pmdos_llc_sim_unexpected_") as td:
                    result_dir = Path(td) / "results"
                    plan, _, _ = self.run_flow(
                        socket_cls=_OpenSocket,
                        allow_rpc=True,
                        execute=True,
                        rpc_call=rpc,
                        result_dir=result_dir,
                    )
                    self.assertEqual(rpc.methods, ["plecs.load", "plecs.simulate", "plecs.close"])
                    self.assertEqual(plan["status"], "FAILED")
                    self.assertEqual(plan["block_code"], "FAILED_SIMULATE_UNEXPECTED_RESULT")
                    self.assertFalse(plan["live_simulation_executed"])
                    self.assertFalse(plan["simulation_result_received"])
                    self.assertFalse(result_dir.exists())
                    self.assertTrue(plan["execution"]["cleanup"]["deleted"])

    def test_close_failure_does_not_discard_returned_result(self):
        rpc = _FakeRpc(
            load=_rpc_ok("plecs.load"),
            simulate=_rpc_ok("plecs.simulate", result=_sample_sim_result()),
            close=_rpc_fault("plecs.close", "close failed"),
        )
        plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)
        self.assertEqual(rpc.methods, ["plecs.load", "plecs.simulate", "plecs.close"])
        self.assertEqual(plan["status"], "UNVERIFIED")
        self.assertIsNone(plan["block_code"])
        self.assertTrue(plan["live_simulation_executed"])
        self.assertEqual(plan["execution"]["rpc_calls"][2]["fault_string"], "close failed")
        self.assertEqual(len(plan["execution"]["result_files"]), 2)
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_copy_hash_mismatch_blocks_rpc(self):
        def tampered_copy(dst, data):
            Path(dst).write_bytes(data + b"\r\n% tampered")

        rpc = _FakeRpc()  # any call would raise
        plan, _, _ = self.run_flow(
            socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc, write_copy=tampered_copy
        )
        self.assertEqual(rpc.calls, [])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_TEMP_COPY_HASH_MISMATCH")
        self.assertTrue(plan["execution"]["attempted"])
        self.assertFalse(plan["rpc_call_attempted"])
        self.assertFalse(plan["live_simulation_executed"])
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertEqual(_file_digest(self.model), self.model_sha)

    def test_rpc_exception_is_caught_and_recorded(self):
        def raising_load(method, params, **kwargs):
            raise ConnectionError("boom")

        rpc = _FakeRpc(load=raising_load)
        plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)
        self.assertEqual(rpc.methods, ["plecs.load"])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RPC_LOAD")
        self.assertEqual(plan["execution"]["rpc_calls"][0]["error_type"], "ConnectionError")
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])

    def test_keep_temp_preserves_directory_for_debugging(self):
        rpc = _FakeRpc(
            load=_rpc_ok("plecs.load"),
            simulate=_rpc_ok("plecs.simulate", result=_sample_sim_result()),
            close=_rpc_ok("plecs.close"),
        )
        plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc, keep_temp=True)
        self.assertEqual(plan["status"], "UNVERIFIED")
        cleanup = plan["execution"]["cleanup"]
        self.assertTrue(cleanup["kept"])
        self.assertFalse(cleanup["deleted"])
        kept_dir = Path(cleanup["temp_dir"])
        temp_model = plan["execution"]["temp_model_name"]
        try:
            self.assertTrue(kept_dir.is_dir())
            self.assertTrue((kept_dir / f"{temp_model}.plecs").is_file())
            self.assertTrue((kept_dir / "raw_plecs_simulate_result.json").is_file())
            self.assertTrue(plan["flags"]["keep_temp"])
        finally:
            shutil.rmtree(kept_dir, ignore_errors=True)

    def test_compaction_failure_marks_failed_but_cleans_temp(self):
        rpc = _FakeRpc(
            load=_rpc_ok("plecs.load"),
            simulate=_rpc_ok("plecs.simulate", result=_sample_sim_result()),
            close=_rpc_ok("plecs.close"),
        )
        with mock.patch.object(sim_script, "compact_simulate_result", side_effect=OSError("disk full")):
            plan, _, _ = self.run_flow(socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc)
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_RESULT_COMPACTION")
        self.assertTrue(plan["simulation_result_received"])
        self.assertIn("disk full", plan["execution"]["error"])
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_model_without_name_header_fails_rename_without_rpc(self):
        unnamed = self.model_dir / "NoName.plecs"
        unnamed.write_bytes(b'Plecs {\r\n  Version "4.7"\r\n  StartTime "0.0"\r\n  TimeSpan "0.1"\r\n}\r\n')
        rpc = _FakeRpc()
        plan, _, _ = self.run_flow(
            socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc, model_path=unnamed
        )
        self.assertEqual(rpc.calls, [])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_TEMP_COPY_RENAME")
        self.assertFalse(plan["rpc_call_attempted"])
        self.assertFalse(plan["live_simulation_executed"])
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_long_simulate_timeout_routes_to_local_bounded_client(self):
        captured = {}

        def fake_local(method, params, **kwargs):
            captured.update({"method": method, "params": params, "kwargs": kwargs})
            return _rpc_ok(method, result=_sample_sim_result(), timeout_s=kwargs["timeout_s"])

        rpc = _FakeRpc(load=_rpc_ok("plecs.load"), close=_rpc_ok("plecs.close"))
        with mock.patch.object(sim_script, "_local_bounded_rpc_call", side_effect=fake_local) as local_mock:
            plan, _, _ = self.run_flow(
                socket_cls=_OpenSocket,
                allow_rpc=True,
                execute=True,
                rpc_call=rpc,
                sim_rpc_timeout_s=95.0,
                plecs_timeout_s=80.0,
            )
        # simulate never goes through the injected adapter mock; load/close still do
        self.assertEqual(rpc.methods, ["plecs.load", "plecs.close"])
        local_mock.assert_called_once()
        self.assertEqual(captured["method"], "plecs.simulate")
        self.assertEqual(captured["params"][0], plan["execution"]["temp_model_name"])
        self.assertEqual(captured["params"][1]["SolverOpts"]["Timeout"], 80.0)
        self.assertEqual(captured["kwargs"]["timeout_s"], 95.0)
        self.assertTrue(captured["kwargs"]["allow_network_call"])
        self.assertEqual(captured["kwargs"]["host"], "127.0.0.1")
        self.assertEqual(captured["kwargs"]["port"], 1080)
        self.assertEqual(plan["execution"]["simulate_client"], "script_local_bounded_xmlrpc")
        self.assertEqual(plan["status"], "UNVERIFIED")
        self.assertIsNone(plan["block_code"])
        self.assertTrue(plan["live_simulation_executed"])
        self.assertEqual(len(plan["execution"]["result_files"]), 2)
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_temp_dir_creation_failure_is_recorded(self):
        blocker = self.base / "not_a_dir"
        blocker.write_text("file", encoding="utf-8")
        rpc = _FakeRpc()
        plan, _, _ = self.run_flow(
            socket_cls=_OpenSocket, allow_rpc=True, execute=True, rpc_call=rpc, temp_root=blocker
        )
        self.assertEqual(rpc.calls, [])
        self.assertEqual(plan["status"], "FAILED")
        self.assertEqual(plan["block_code"], "FAILED_INTERNAL_ERROR")
        self.assertFalse(plan["rpc_call_attempted"])
        self.assertFalse(plan["live_simulation_executed"])


# ---------------------------------------------------------------------------
# Result compaction
# ---------------------------------------------------------------------------


class TestResultCompaction(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="pmdos_llc_sim_compact_")
        self.out = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_row_oriented_matrix(self):
        result = {"Time": [0.0, 1.0, 2.0], "Values": [[1.0, 10.0], [2.0, 20.0], [3.0, 30.0]]}
        window = {"start_time_s": 0.0, "time_span_s": 0.475, "source": "model_header"}
        out = sim_script.compact_simulate_result(
            result, result_dir=self.out, run_id="run_rows", model_name="LLC16K", source_sha256="abc", window_info=window
        )
        self.assertTrue(out["parse_ok"])
        summary = out["summary"]
        self.assertEqual(summary["simulation_window"], window)
        self.assertEqual(summary["result_shape"]["values_orientation"], "rows_time_by_signal")
        self.assertEqual(summary["result_shape"]["time_count"], 3)
        self.assertEqual(summary["result_shape"]["signal_count"], 2)
        self.assertEqual(summary["verification_status"], "UNVERIFIED")
        self.assertEqual([s["signal"] for s in summary["per_signal_stats"]], ["signal_1", "signal_2"])
        self.assertEqual(summary["per_signal_stats"][0]["min"], 1.0)
        self.assertEqual(summary["per_signal_stats"][0]["max"], 3.0)
        self.assertEqual(summary["per_signal_stats"][0]["mean"], 2.0)
        self.assertEqual(summary["per_signal_stats"][0]["last"], 3.0)
        csv_entry = [f for f in out["files"] if f["role"] == "waveform_csv"][0]
        lines = Path(csv_entry["path"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ["time_s,signal_1,signal_2", "0,1,10", "1,2,20", "2,3,30"])
        self.assertEqual(len(out["files"]), 2)

    def test_column_oriented_matrix_is_transposed(self):
        result = {"Time": [0.0, 1.0, 2.0], "Values": [[1.0, 2.0, 3.0], [10.0, 20.0, 30.0]]}
        out = sim_script.compact_simulate_result(
            result, result_dir=self.out, run_id="run_cols", model_name="LLC16K", source_sha256="abc"
        )
        self.assertTrue(out["parse_ok"])
        self.assertEqual(out["summary"]["result_shape"]["values_orientation"], "columns_time_transposed")
        csv_entry = [f for f in out["files"] if f["role"] == "waveform_csv"][0]
        lines = Path(csv_entry["path"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ["time_s,signal_1,signal_2", "0,1,10", "1,2,20", "2,3,30"])

    def test_flat_single_signal_vector(self):
        result = {"Time": [0.0, 1.0, 2.0], "Values": [5.0, 6.0, 7.0]}
        out = sim_script.compact_simulate_result(
            result, result_dir=self.out, run_id="run_flat", model_name="LLC16K", source_sha256="abc"
        )
        self.assertTrue(out["parse_ok"])
        self.assertEqual(out["summary"]["result_shape"]["values_orientation"], "single_signal_vector")
        self.assertEqual(out["summary"]["result_shape"]["signal_count"], 1)

    def test_decimation_caps_csv_rows(self):
        n = 10
        result = {"Time": [float(i) for i in range(n)], "Values": [[float(i)] for i in range(n)]}
        out = sim_script.compact_simulate_result(
            result, result_dir=self.out, run_id="run_dec", model_name="LLC16K", source_sha256="abc", max_csv_rows=4
        )
        shape = out["summary"]["result_shape"]
        self.assertEqual(shape["decimation_stride"], 3)
        self.assertEqual(shape["csv_rows"], 4)  # indices 0, 3, 6, 9 (last row appended)
        csv_entry = [f for f in out["files"] if f["role"] == "waveform_csv"][0]
        lines = Path(csv_entry["path"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "time_s,signal_1")
        self.assertEqual([line.split(",")[0] for line in lines[1:]], ["0", "3", "6", "9"])
        # statistics still use all source rows
        stats = out["summary"]["per_signal_stats"][0]
        self.assertEqual(stats["min"], 0.0)
        self.assertEqual(stats["max"], 9.0)

    def test_unparseable_values_yields_json_only(self):
        result = {"Time": [0.0, 1.0], "Values": [[1.0, 2.0], [3.0]]}
        out = sim_script.compact_simulate_result(
            result, result_dir=self.out, run_id="run_ragged", model_name="LLC16K", source_sha256="abc"
        )
        self.assertFalse(out["parse_ok"])
        self.assertEqual(out["summary"]["result_shape"]["values_orientation"], "ragged_matrix")
        roles = [f["role"] for f in out["files"]]
        self.assertEqual(roles, ["result_json"])
        self.assertIsNone(out["summary"]["waveform_csv"])
        self.assertTrue(Path(out["files"][0]["path"]).is_file())


# ---------------------------------------------------------------------------
# Script-local bounded XML-RPC client (fake HTTP connection, no real socket)
# ---------------------------------------------------------------------------


class _FakeHTTPResponse:
    def __init__(self, status, body, reason="OK"):
        self.status = status
        self.reason = reason
        self._body = body

    def read(self, n=None):
        return self._body if n is None else self._body[:n]


class _FakeHTTPConnection:
    instances: list["_FakeHTTPConnection"] = []

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.requests: list[dict] = []
        self.closed = False
        self.response = None
        self.raise_on_request = None
        _FakeHTTPConnection.instances.append(self)

    def request(self, method, path, body=None, headers=None):
        self.requests.append({"method": method, "path": path, "body": body, "headers": headers})
        if self.raise_on_request is not None:
            raise self.raise_on_request

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


def _xmlrpc_ok_body(value):
    return xmlrpc.client.dumps((value,), methodresponse=True, allow_none=True).encode("utf-8")


def _xmlrpc_fault_body(code, message):
    return xmlrpc.client.dumps(xmlrpc.client.Fault(code, message), methodresponse=True, allow_none=True).encode("utf-8")


class TestLocalBoundedRpcClient(unittest.TestCase):
    def _call(self, body, *, status=200, timeout_s=95.0, **overrides):
        recorded: list[_FakeHTTPConnection] = []

        def factory(host, port, timeout=None):
            conn = _FakeHTTPConnection(host, port, timeout)
            conn.response = _FakeHTTPResponse(status, body)
            recorded.append(conn)
            return conn

        kwargs = {
            "allow_network_call": True,
            "host": "127.0.0.1",
            "port": 1080,
            "timeout_s": timeout_s,
            "connection_factory": factory,
        }
        kwargs.update(overrides)
        result = sim_script._local_bounded_rpc_call("plecs.simulate", ["LLC16K_PMDOS_T", {"OutputFormat": "Plain"}], **kwargs)
        return result, recorded

    def test_long_timeout_success_is_not_clamped_and_parsed(self):
        payload = {"Time": [0.0, 0.001], "Values": [[1.0], [2.0]]}
        result, recorded = self._call(_xmlrpc_ok_body(payload), timeout_s=95.0)
        self.assertEqual(result["status"], "VERIFIED_LIVE")
        self.assertTrue(result["called"])
        self.assertTrue(result["verified_live"])
        self.assertTrue(result["network_call_attempted"])
        self.assertTrue(result["connected"])
        self.assertTrue(result["response_received"])
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["result"], payload)
        self.assertEqual(result["timeout_s"], 95.0)
        self.assertFalse(result["timeout_clamped"])
        self.assertFalse(result["live_simulation_executed"])
        self.assertEqual(result["endpoint"], "http://127.0.0.1:1080/RPC2")
        self.assertEqual(len(recorded), 1)
        conn = recorded[0]
        self.assertEqual((conn.host, conn.port, conn.timeout), ("127.0.0.1", 1080, 95.0))
        self.assertTrue(conn.closed)
        self.assertEqual(conn.requests[0]["method"], "POST")
        self.assertEqual(conn.requests[0]["path"], "/RPC2")
        self.assertIn(b"plecs.simulate", conn.requests[0]["body"])
        self.assertIn(b"LLC16K_PMDOS_T", conn.requests[0]["body"])
        self.assertEqual(conn.requests[0]["headers"]["User-Agent"], sim_script.LOCAL_RPC_USER_AGENT)

    def test_timeout_clamped_to_script_bounds(self):
        result, recorded = self._call(_xmlrpc_ok_body(None), timeout_s=500.0)
        self.assertEqual(result["timeout_s"], 120.0)
        self.assertTrue(result["timeout_clamped"])
        self.assertEqual(recorded[0].timeout, 120.0)
        low, low_recorded = self._call(_xmlrpc_ok_body(None), timeout_s=0.001)
        self.assertEqual(low["timeout_s"], 0.05)
        self.assertTrue(low["timeout_clamped"])
        self.assertEqual(low_recorded[0].timeout, 0.05)

    def test_requires_explicit_network_permission_and_loopback(self):
        created: list = []

        def factory(host, port, timeout=None):
            created.append(host)
            raise AssertionError("connection must not be created")

        off = sim_script._local_bounded_rpc_call(
            "plecs.simulate", [], allow_network_call=False, port=1080, timeout_s=10.0, connection_factory=factory
        )
        self.assertEqual(off["error_type"], "NetworkCallNotAllowed")
        self.assertFalse(off["network_call_attempted"])
        self.assertEqual(created, [])
        remote = sim_script._local_bounded_rpc_call(
            "plecs.simulate", [], allow_network_call=True, host="192.168.1.50", port=1080, timeout_s=10.0, connection_factory=factory
        )
        self.assertEqual(remote["error_type"], "ValueError")
        self.assertIn("loopback", remote["error"])
        self.assertEqual(created, [])
        bad_port = sim_script._local_bounded_rpc_call(
            "plecs.simulate", [], allow_network_call=True, port=0, timeout_s=10.0, connection_factory=factory
        )
        self.assertEqual(bad_port["error_type"], "ValueError")
        bad_path = sim_script._local_bounded_rpc_call(
            "plecs.simulate", [], allow_network_call=True, port=1080, timeout_s=10.0, path="http://evil", connection_factory=factory
        )
        self.assertEqual(bad_path["error_type"], "ValueError")
        self.assertEqual(created, [])

    def test_xmlrpc_fault_is_recorded(self):
        result, recorded = self._call(_xmlrpc_fault_body(-32500, "method execution error: solver timeout"))
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertFalse(result["called"])
        self.assertFalse(result["verified_live"])
        self.assertEqual(result["fault_code"], -32500)
        self.assertIn("solver timeout", result["fault_string"])
        self.assertEqual(result["error_type"], "xmlrpc.client.Fault")
        self.assertTrue(result["response_received"])
        self.assertTrue(recorded[0].closed)

    def test_timeout_exception_is_recorded(self):
        recorded: list[_FakeHTTPConnection] = []

        def factory(host, port, timeout=None):
            conn = _FakeHTTPConnection(host, port, timeout)
            conn.raise_on_request = TimeoutError("timed out")
            recorded.append(conn)
            return conn

        result = sim_script._local_bounded_rpc_call(
            "plecs.simulate", [], allow_network_call=True, port=1080, timeout_s=95.0, connection_factory=factory
        )
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertEqual(result["error_type"], "TimeoutError")
        self.assertFalse(result["connected"])
        self.assertTrue(result["network_call_attempted"])
        self.assertTrue(recorded[0].closed)

    def test_http_error_and_oversize_response(self):
        result, _ = self._call(b"error", status=500)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertEqual(result["error_type"], "HTTPStatusError")
        self.assertEqual(result["http_status"], 500)
        with mock.patch.object(sim_script, "MAX_RPC_RESPONSE_BYTES", 16):
            big, _ = self._call(_xmlrpc_ok_body("x" * 100))
        self.assertEqual(big["status"], "UNVERIFIED")
        self.assertEqual(big["error_type"], "ResponseTooLarge")


# ---------------------------------------------------------------------------
# Model inspection (read-only)
# ---------------------------------------------------------------------------


class TestModelInspection(_FlowCase):
    def test_inspect_model_is_read_only(self):
        info = sim_script.inspect_model(self.model)
        self.assertTrue(info["exists"])
        self.assertTrue(info["is_file"])
        self.assertEqual(info["sha256"], self.model_sha)
        self.assertEqual(info["sha256_after"], self.model_sha)
        self.assertEqual(info["size_bytes"], len(MODEL_TEXT.encode("utf-8")))
        self.assertEqual(info["model_name"], "LLC16K")
        self.assertEqual(info["header"]["Name"], "LLC16K")
        self.assertEqual(info["header"]["Solver"], "radau")
        self.assertEqual(info["start_time_s"], 0.0)
        self.assertEqual(info["time_span_s"], 0.475)
        self.assertTrue(info["read_only"])
        self.assertIsNone(info["error"])
        self.assertEqual(_file_digest(self.model), self.model_sha)
        # No temp/copy files created beside the source model.
        self.assertEqual(sorted(p.name for p in self.model_dir.iterdir()), ["LLC16K.plecs"])

    def test_inspect_model_missing_and_directory(self):
        missing = sim_script.inspect_model(self.model_dir / "Missing.plecs")
        self.assertFalse(missing["exists"])
        self.assertEqual(missing["error"], "file_not_found")
        self.assertIsNone(missing["sha256"])
        directory = sim_script.inspect_model(self.model_dir)
        self.assertEqual(directory["error"], "not_a_file")
        self.assertFalse(directory["is_file"])

    def test_default_model_path_uses_adapter_locator(self):
        with mock.patch.object(sim_script.adapter, "_default_sibling_model_path", return_value=self.model):
            self.assertEqual(sim_script.default_model_path(), self.model)


# ---------------------------------------------------------------------------
# CLI (temporary paths only; probe_summary.json untouched)
# ---------------------------------------------------------------------------


class TestCli(_FlowCase):
    def _invoke_cli(self, argv, *, socket_cls=_RefusedSocket, rpc_mock=None, model_path=None):
        rpc_mock = rpc_mock if rpc_mock is not None else mock.Mock(side_effect=AssertionError("RPC must not be called"))
        created: list = []
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        real_probe = sim_script.probe_tcp_port
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(sim_script.adapter, "probe_plecs", return_value=_fake_env()))
            stack.enter_context(
                mock.patch.object(
                    sim_script,
                    "probe_tcp_port",
                    side_effect=lambda **kw: real_probe(
                        socket_factory=_socket_factory(socket_cls, created), **kw
                    ),
                )
            )
            stack.enter_context(mock.patch.object(sim_script.adapter, "call_plecs_rpc", rpc_mock))
            stack.enter_context(contextlib.redirect_stdout(out_buf))
            stack.enter_context(contextlib.redirect_stderr(err_buf))
            rc = sim_script.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue(), rpc_mock, created

    def _base_argv(self, out_path):
        return [
            "--output",
            str(out_path),
            "--model",
            str(self.model),
            "--temp-root",
            str(self.temp_root),
            "--result-dir",
            str(self.result_dir),
            "--port-probe-timeout",
            "0.2",
            "--rpc-timeout",
            "1.0",
            "--sim-rpc-timeout",
            "3.0",
            "--plecs-timeout",
            "2.0",
            "--output-samples",
            "5",
        ]

    def test_cli_default_dry_run_writes_plan_and_preserves_probe_summary(self):
        probe_before = PROBE_ARTIFACT.read_bytes() if PROBE_ARTIFACT.exists() else None
        out = self.base / "nested" / "llc_sim_plan_v015.json"
        rc, stdout, stderr, rpc_mock, created = self._invoke_cli(self._base_argv(out) + ["--quiet"])
        self.assertEqual(rc, 0)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "")
        self.assertTrue(out.is_file())
        self.assertLessEqual(out.stat().st_size, 100_000)
        plan = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(plan["schema_version"], "plecs_llc_sim_plan_v015")
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertFalse(plan["live_simulation_executed"])
        self.assertFalse(plan["rpc_call_attempted"])
        self.assertEqual(plan["mode"], "dry_run")
        self.assertEqual(plan["model"]["sha256"], self.model_sha)
        self.assertEqual(plan["environment"]["installation"]["version"], "4.7.5")
        self.assertFalse(plan["port_check"]["listening"])
        rpc_mock.assert_not_called()
        self.assertEqual(len(created), 1)
        self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["llc_sim_plan_v015.json"])
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertFalse(self.result_dir.exists())
        self.assertEqual(_file_digest(self.model), self.model_sha)
        probe_after = PROBE_ARTIFACT.read_bytes() if PROBE_ARTIFACT.exists() else None
        self.assertEqual(probe_before, probe_after)

    def test_cli_open_port_execute_without_allow_rpc_is_blocked(self):
        out = self.base / "plan_no_allow.json"
        rc, _, _, rpc_mock, _ = self._invoke_cli(
            self._base_argv(out) + ["--execute", "--quiet"], socket_cls=_OpenSocket
        )
        self.assertEqual(rc, 0)
        plan = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["block_code"], "BLOCKED_RPC_NOT_AUTHORIZED")
        self.assertFalse(plan["execution"]["attempted"])
        rpc_mock.assert_not_called()
        self.assertEqual(list(self.temp_root.iterdir()), [])

    def test_cli_open_port_allow_rpc_execute_mocked_success(self):
        sim_result = _sample_sim_result(n_time=4, n_signals=2)
        rpc_mock = mock.Mock(
            side_effect=[
                _rpc_ok("plecs.load", timeout_s=1.0),
                _rpc_ok("plecs.simulate", result=sim_result, timeout_s=3.0),
                _rpc_ok("plecs.close", timeout_s=1.0),
            ]
        )
        out = self.base / "llc_sim_run_v015.json"
        rc, stdout, stderr, _, _ = self._invoke_cli(
            self._base_argv(out) + ["--allow-rpc", "--execute", "--quiet"],
            socket_cls=_OpenSocket,
            rpc_mock=rpc_mock,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "")
        self.assertEqual([c.args[0] for c in rpc_mock.call_args_list], ["plecs.load", "plecs.simulate", "plecs.close"])
        for call in rpc_mock.call_args_list:
            self.assertTrue(call.kwargs["allow_network_call"])
            self.assertEqual(call.kwargs["host"], "127.0.0.1")
            self.assertEqual(call.kwargs["port"], 1080)
        self.assertEqual(rpc_mock.call_args_list[0].kwargs["timeout_s"], 1.0)
        self.assertEqual(rpc_mock.call_args_list[1].kwargs["timeout_s"], 3.0)
        plan = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(plan["status"], "UNVERIFIED")
        self.assertEqual(plan["mode"], "execute")
        self.assertTrue(plan["live_simulation_executed"])
        self.assertTrue(plan["execution"]["cleanup"]["deleted"])
        self.assertEqual(len(plan["execution"]["result_files"]), 2)
        for item in plan["execution"]["result_files"]:
            self.assertTrue(Path(item["path"]).is_file())
            self.assertEqual(Path(item["path"]).parent, self.result_dir)
        self.assertEqual(list(self.temp_root.iterdir()), [])
        self.assertEqual(_file_digest(self.model), self.model_sha)

    def test_cli_prints_compact_console_line(self):
        out = self.base / "plan_console.json"
        rc, stdout, stderr, _, _ = self._invoke_cli(self._base_argv(out))
        self.assertEqual(rc, 0)
        self.assertEqual(stderr, "")
        lines = [line for line in stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        view = json.loads(lines[0])
        self.assertEqual(view["status"], "BLOCKED")
        self.assertEqual(view["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertEqual(view["port"], 1080)
        self.assertFalse(view["port_listening"])
        self.assertFalse(view["rpc_call_attempted"])
        self.assertFalse(view["live_simulation_executed"])
        self.assertEqual(view["model_sha256"], self.model_sha)
        self.assertEqual(view["plan_path"], str(out))

    def test_cli_rejects_bad_arguments(self):
        out = self.base / "bad.json"
        bad_variants = (
            ["--port-probe-timeout", "0"],
            ["--rpc-timeout", "-1"],
            ["--sim-rpc-timeout", "0"],
            ["--plecs-timeout", "0"],
            ["--output-samples", "1"],
            ["--output-samples", "5001"],
            ["--sim-rpc-timeout", "121"],
            ["--time-span", "0"],
            ["--time-span", "-0.001"],
            ["--temp-model-name", 'bad"name'],
            ["--temp-model-name", "   "],
        )
        for extra in bad_variants:
            with self.subTest(extra=extra):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as ctx:
                    sim_script.main(self._base_argv(out) + extra)
                self.assertEqual(ctx.exception.code, 2)
                self.assertFalse(out.exists())

    def test_cli_write_failure_returns_error_code(self):
        out = self.base / "fail.json"
        err_buf = io.StringIO()
        real_probe = sim_script.probe_tcp_port
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(sim_script.adapter, "probe_plecs", return_value=_fake_env()))
            stack.enter_context(
                mock.patch.object(
                    sim_script,
                    "probe_tcp_port",
                    side_effect=lambda **kw: real_probe(
                        socket_factory=_socket_factory(_RefusedSocket), **kw
                    ),
                )
            )
            stack.enter_context(mock.patch.object(sim_script, "write_json_atomic", side_effect=OSError("disk full")))
            stack.enter_context(contextlib.redirect_stderr(err_buf))
            rc = sim_script.main(self._base_argv(out) + ["--quiet"])
        self.assertEqual(rc, 1)
        self.assertIn("ERROR: failed to write plan", err_buf.getvalue())
        self.assertFalse(out.exists())


# ---------------------------------------------------------------------------
# Recorded V0.1.5 live artifacts: read-only consistency checks (no network, no RPC)
# ---------------------------------------------------------------------------


LIVE_DIR = ROOT / "artifacts" / "plecs_live"
_HEX64 = set("0123456789abcdef")


def _is_hex64(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value.lower()) <= _HEX64


class TestRecordedLiveArtifactsReadOnly(unittest.TestCase):
    """Validates the recorded V0.1.5 evidence files without touching PLECS or the network."""

    def _load(self, name):
        path = LIVE_DIR / name
        if not path.is_file():
            self.skipTest(f"recorded artifact not present: {name}")
        return path, json.loads(path.read_text(encoding="utf-8"))

    def test_transport_probe_artifact_is_consistent(self):
        path, doc = self._load("rpc_transport_probe_v015.json")
        self.assertEqual(doc["schema_version"], "plecs_live_probe_v1")
        self.assertIsNotNone(datetime.fromisoformat(doc["generated_at"]).tzinfo)
        self.assertFalse(doc["live_simulation_executed"])
        probe = doc["rpc_probe"]
        self.assertEqual(probe["method"], "plecs.get")
        self.assertEqual(probe["params"], ["__pm_dos_probe__"])
        self.assertEqual(doc["rpc_call_attempted"], bool(probe["attempted"]))
        if probe["attempted"]:
            result = probe["result"]
            self.assertIsInstance(result, dict)
            self.assertTrue(result["network_call_attempted"])
            self.assertEqual(result["method"], "plecs.get")
            self.assertEqual(result["host"], "127.0.0.1")
            self.assertEqual(result["port"], 1080)
            self.assertFalse(result["live_simulation_executed"])
            if result.get("response_received"):
                self.assertEqual(result.get("http_status"), 200)
                if result.get("fault_code") is not None:
                    # An XML-RPC application fault is not a verified non-fault round-trip.
                    self.assertEqual(result["status"], "UNVERIFIED")
                    self.assertFalse(result["verified_live"])
                    self.assertFalse(result["called"])
                    self.assertTrue(result.get("fault_string"))
        self.assertLessEqual(path.stat().st_size, 100_000)

    def test_plan_and_dry_run_artifacts_stay_non_executing(self):
        for name in ("llc_sim_plan_v015.json", "llc_sim_dryrun_v015_pre_exec.json"):
            with self.subTest(artifact=name):
                path, doc = self._load(name)
                self.assertEqual(doc["schema_version"], "plecs_llc_sim_plan_v015")
                self.assertEqual(doc["capability"], "M09_PLECS")
                self.assertLessEqual(path.stat().st_size, 100_000)
                self.assertEqual(doc["mode"], "dry_run")
                self.assertEqual(doc["status"], "BLOCKED")
                self.assertEqual(doc["block_code"], "BLOCKED_DRY_RUN")
                self.assertFalse(doc["execution"]["attempted"])
                self.assertFalse(doc["rpc_call_attempted"])
                self.assertFalse(doc["live_simulation_executed"])
                self.assertFalse(doc["simulation_result_received"])
                self.assertEqual(doc["execution"]["rpc_calls"], [])
                self.assertIsNone(doc["execution"]["temp_dir"])
                self.assertTrue(doc["limits"])
                self.assertEqual(
                    [c["method"] for c in doc["planned_calls"]], ["plecs.load", "plecs.simulate", "plecs.close"]
                )
                self.assertTrue(doc["planned_calls"][1]["params"][0])
                if name == "llc_sim_dryrun_v015_pre_exec.json":
                    # pre-execution dry run (after the unique temp-name change)
                    self.assertIn("PMDOS", doc["planned_calls"][1]["params"][0])
                    self.assertEqual(
                        doc["planned_calls"][1]["params"][0], doc["execution"]["planned_temp_model_name"]
                    )
                    self.assertEqual(doc["planned_calls"][1]["timeout_s"], 95.0)
                    self.assertEqual(doc["planned_calls"][1]["params"][1]["SolverOpts"]["Timeout"], 75.0)
                if doc["model"]["exists"]:
                    self.assertTrue(_is_hex64(doc["model"]["sha256"]))

    def test_recorded_run_artifacts_are_self_consistent(self):
        for name in ("llc_sim_run_v015.json", "llc_sim_run_partial_v015.json"):
            with self.subTest(artifact=name):
                path, doc = self._load(name)
                self.assertEqual(doc["schema_version"], "plecs_llc_sim_plan_v015")
                self.assertEqual(doc["capability"], "M09_PLECS")
                self.assertIsNotNone(datetime.fromisoformat(doc["generated_at"]).tzinfo)
                execution = doc["execution"]
                model = doc["model"]
                self.assertEqual(doc["mode"], "execute")
                self.assertTrue(execution["attempted"])
                self.assertTrue(_is_hex64(model["sha256"]))
                self.assertTrue(model["read_only"])
                self.assertTrue(model["source_unchanged"])
                self.assertEqual(execution["source_sha256_after"], model["sha256"])
                source = Path(model["source_path"])
                if source.is_file():
                    self.assertEqual(_file_digest(source), model["sha256"])
                methods = [c["method"] for c in execution["rpc_calls"]]
                self.assertTrue(methods)
                self.assertEqual(methods[0], "plecs.load")
                self.assertTrue(set(methods) <= {"plecs.load", "plecs.simulate", "plecs.close"})
                self.assertEqual(methods, sorted(methods, key=["plecs.load", "plecs.simulate", "plecs.close"].index))
                # Unique temp model/copy naming: close may only use the unique temp name.
                temp_model = execution["temp_model_name"]
                self.assertTrue(temp_model.startswith("LLC16K_PMDOS_"))
                self.assertNotEqual(temp_model, model["model_name"])
                for call in execution["rpc_calls"]:
                    if call["method"] in ("plecs.simulate", "plecs.close"):
                        self.assertEqual(call["params_summary"][0], temp_model)
                # A returned simulation result is required for live_simulation_executed,
                # and it must be honestly labelled UNVERIFIED (never VERIFIED).
                if doc["live_simulation_executed"]:
                    self.assertTrue(doc["simulation_result_received"])
                    self.assertIsNone(doc["block_code"])
                    self.assertTrue(execution["result_files"])
                    self.assertEqual(doc["physical_verification"], "UNVERIFIED")
                    for item in execution["result_files"]:
                        result_path = Path(item["path"])
                        if result_path.is_file():
                            self.assertEqual(_file_digest(result_path), item["sha256"])
                else:
                    self.assertEqual(execution["result_files"], [])
                    self.assertIsNone(execution["raw_result_file"])
                    self.assertEqual(doc["block_code"], "FAILED_RPC_SIMULATE")
                # Each recorded simulate failure must carry the real fault/error text.
                for call in execution["rpc_calls"]:
                    if call["method"] == "plecs.simulate" and not call.get("result_received"):
                        self.assertEqual(call["status"], "UNVERIFIED")
                        self.assertTrue(call.get("fault_string") or call.get("error"))
                # Recorded path uses Windows separators (host that ran PLECS); normalize
                # before comparing so this read-only check is portable to Linux CI.
                self.assertEqual(
                    execution["temp_copy"].replace("\\", "/"),
                    execution["temp_dir"].replace("\\", "/").rstrip("/") + f"/{temp_model}.plecs",
                )
                self.assertEqual(execution["temp_copy_sha256_before"], execution["temp_copy_expected_sha256"])
                self.assertEqual(execution["temp_copy_sha256_before"], execution["temp_copy_sha256_after"])
                self.assertEqual(execution["model_rename"]["temp_model_name"], temp_model)
                self.assertEqual(execution["model_rename"]["source_model_name"], "LLC16K")
                self.assertNotEqual(execution["temp_copy_sha256_before"], model["sha256"])
                if doc.get("simulation_window") is not None:
                    self.assertEqual(doc["simulation_window"]["model_header_time_span_s"], 0.475)
                # Cleanup manifest and deleted temp directory.
                cleanup = execution["cleanup"]
                self.assertTrue(cleanup["deleted"])
                self.assertFalse(cleanup["kept"])
                self.assertFalse(Path(cleanup["temp_dir"]).exists())
                manifest = {item["path"]: item for item in cleanup["manifest"]}
                self.assertIn(f"{temp_model}.plecs", manifest)
                self.assertEqual(manifest[f"{temp_model}.plecs"]["sha256"], execution["temp_copy_expected_sha256"])
                for item in manifest.values():
                    self.assertTrue(_is_hex64(item["sha256"]))
                    self.assertGreater(item["size_bytes"], 0)
                self.assertLessEqual(path.stat().st_size, 100_000)

    def test_recorded_partial_and_full_attempt_windows(self):
        _, full = self._load("llc_sim_run_v015.json")
        _, partial = self._load("llc_sim_run_partial_v015.json")
        # The first full-window run was recorded before the optional simulation_window
        # field existed; its window equals the model header TimeSpan (0.475 s).
        if full.get("simulation_window") is not None:
            self.assertEqual(full["simulation_window"]["source"], "model_header")
            self.assertTrue(full["simulation_window"]["covers_full_model_header_window"])
            self.assertEqual(full["simulation_window"]["time_span_s"], 0.475)
        else:
            self.assertEqual(full["model"]["time_span_s"], 0.475)
            opts = full["planned_calls"][1]["params"][1]["SolverOpts"]
            self.assertAlmostEqual(opts["OutputTimes"][-1], 0.475, places=12)
        self.assertEqual(full["execution"]["simulate_client"], "script_local_bounded_xmlrpc")
        self.assertEqual(partial["simulation_window"]["source"], "cli_override")
        self.assertFalse(partial["simulation_window"]["covers_full_model_header_window"])
        self.assertEqual(partial["simulation_window"]["time_span_s"], 0.005)
        self.assertEqual(partial["simulation_window"]["output_times_points"], 2501)
        self.assertEqual(partial["execution"]["simulate_client"], "script_local_bounded_xmlrpc")

    def test_live_attempt_summary_matches_artifacts(self):
        path, summary = self._load("llc_sim_live_attempt_summary_v015.json")
        self.assertEqual(summary["schema_version"], "plecs_live_attempt_summary_v015")
        self.assertLessEqual(path.stat().st_size, 100_000)
        overall = summary["overall"]
        self.assertFalse(overall["live_simulation_executed"])
        self.assertFalse(overall["simulation_result_received"])
        self.assertEqual(overall["physical_verification"], "UNVERIFIED")
        self.assertEqual(overall["hardware_release"], "NOT_RELEASED")
        self.assertEqual(overall["temp_leftover_dirs"], [])
        self.assertEqual(overall["model_source_sha256"], summary["runs"][0]["source_model_sha256"])
        self.assertEqual(len(summary["runs"]), 2)
        for run in summary["runs"]:
            run_path = LIVE_DIR / run["file"]
            self.assertTrue(run_path.is_file())
            self.assertEqual(_file_digest(run_path), run["file_sha256"])
            self.assertEqual(run["status"], "FAILED")
            self.assertEqual(run["block_code"], "FAILED_RPC_SIMULATE")
            self.assertFalse(run["live_simulation_executed"])
            self.assertEqual(run["result_files"], [])
            self.assertTrue(run["cleanup"]["deleted"])
            self.assertGreaterEqual(run["cleanup"]["deleted_total_bytes"], 100_000)
            self.assertEqual(
                [c["method"] for c in run["rpc_calls"]], ["plecs.load", "plecs.simulate", "plecs.close"]
            )
            self.assertEqual(run["rpc_calls"][0]["status"], "VERIFIED_LIVE")
            self.assertEqual(run["rpc_calls"][1]["fault_code"], -34000)
            self.assertIn("exceeded maximum runtime", run["rpc_calls"][1]["fault_string"])
            self.assertEqual(run["rpc_calls"][2]["status"], "VERIFIED_LIVE")
        for name, key in (("probe_summary.json", "probe_summary_sha256"), ("llc_sim_plan_v015.json", "plan_v015_sha256")):
            target = LIVE_DIR / name
            if target.is_file():
                self.assertEqual(_file_digest(target), overall[key])
        probe_meta = summary["transport_probe"]
        self.assertTrue(probe_meta["connected"])
        self.assertTrue(probe_meta["response_received"])
        self.assertEqual(probe_meta["http_status"], 200)
        self.assertEqual(probe_meta["fault_code"], -32500)
        self.assertFalse(probe_meta["live_simulation_executed"])
        self.assertTrue(probe_meta["assessment"].startswith("TRANSPORT_REACHABLE_XMLRPC_APPLICATION_FAULT"))

    def test_no_temp_dirs_left_behind(self):
        temp_root = Path(r"D:\Temp\19863\opencode")
        if not temp_root.is_dir():
            self.skipTest("temp root not present on this host")
        leftovers = sorted(p.name for p in temp_root.iterdir() if p.name.startswith("plecs_llc_sim_tmp_"))
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
