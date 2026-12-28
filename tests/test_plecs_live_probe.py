"""Offline unit tests for scripts/run_plecs_live_probe.py.

No real socket, no HTTP connection, no tasklist process and no PLECS installation is
touched: TCP results use fake socket classes, process enumeration uses a fake runner,
and the CLI tests write only to temporary directories.  A real PLECS RPC call is never
made here; the only "VERIFIED_LIVE" payload below is a mocked fixture used to test the
status logic.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_plecs_live_probe.py"
MAIN_ARTIFACT = ROOT / "artifacts" / "plecs_live" / "probe_summary.json"

_spec = importlib.util.spec_from_file_location("run_plecs_live_probe_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
probe_script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = probe_script
_spec.loader.exec_module(probe_script)


REQUIRED_TOP_LEVEL_KEYS = (
    "schema_version",
    "capability",
    "generated_at",
    "mode",
    "status",
    "verified_live",
    "block_code",
    "blocked",
    "rpc_call_attempted",
    "live_simulation_executed",
    "installation",
    "port_check",
    "rpc_config",
    "rpc_probe",
    "processes",
    "headless_batch_investigation",
    "limits",
    "next_steps",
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
        # Accepts immediately; never called with send()/recv() by the probe.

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
            "notes": ["Preferences are read only; this probe never writes PLECS settings."],
        },
        "automation": {"status": "UNVERIFIED", "verified_live": False, "live_simulation_executed": False},
    }


def _fake_processes():
    return {
        "method": "tasklist_read_only",
        "available": True,
        "images_queried": ["PLECS.exe", "PLECS_server.exe"],
        "processes": [{"image": "PLECS.exe", "pid": 111}, {"image": "PLECS.exe", "pid": 222}],
        "count": 2,
        "pids": [111, 222],
        "plecs_exe_count": 2,
        "server_exe_count": 0,
        "error": None,
        "checked_at": "2026-12-28T00:00:00+00:00",
        "note": "fixture: read-only enumeration only",
    }


def _fake_headless(install_dir=None):
    return {
        "verified_no_gui_batch_available": False,
        "status": "UNVERIFIED",
        "local_readonly_inspection": {
            "install_dir": install_dir,
            "inspected": True,
            "plecs_exe_present": True,
            "plecs_server_exe_present": True,
            "onlinehelp_dir_present": True,
            "compact_help_files": ["plecshelp.qch"],
            "plain_text_doc_files": ["license.txt"],
            "command_line_reference_found_in_plain_text_docs": False,
            "executables_run": False,
            "error": None,
        },
        "documented_facts": ["fixture fact"],
        "not_attempted": ["fixture: no executable was run"],
        "conclusion": "fixture: UNVERIFIED",
    }


def _fake_listener_table(port=1080, has=False, available=True):
    return {
        "method": "netstat_read_only",
        "command": "netstat -ano -p TCP",
        "available": available,
        "port": port,
        "port_has_listening_socket": has if available else None,
        "listening_entries": [{"local_address": f"127.0.0.1:{port}", "pid": 4321}] if (available and has) else [],
        "error": None if available else "fixture: netstat unavailable",
        "checked_at": "2026-12-28T00:00:00+00:00",
    }


def _port_result(listening: bool, state: str):
    return {
        "host": "127.0.0.1",
        "port": 1080,
        "timeout_s": 0.5,
        "listening": listening,
        "state": state,
        "error_type": None if listening else "ConnectionRefusedError",
        "error": None if listening else "ConnectionRefusedError: [WinError 10061] Connection refused",
        "probe": "tcp_connect_then_close_no_bytes_sent",
        "checked_at": "2026-12-28T00:00:00+00:00",
    }


def _verified_live_rpc_result():
    # MOCKED payload: exercises status logic only, no real PLECS.
    return {
        "status": "VERIFIED_LIVE",
        "verified_live": True,
        "called": True,
        "network_call_attempted": True,
        "connected": True,
        "response_received": True,
        "method": "plecs.get",
        "host": "127.0.0.1",
        "port": 1080,
        "endpoint": "http://127.0.0.1:1080/RPC2",
        "timeout_s": 0.75,
        "timeout_clamped": False,
        "allow_network_call": True,
        "http_status": 200,
        "result": {"ok": True},
        "fault_code": None,
        "fault_string": None,
        "error": None,
        "error_type": None,
        "live_simulation_executed": False,
    }


def _run_probe(
    *, allow_rpc=False, env=None, socket_cls=_RefusedSocket, rpc_probe=None, created=None, os_has_listener=None
):
    has_listener = (socket_cls is _OpenSocket) if os_has_listener is None else os_has_listener
    return probe_script.run_live_probe(
        allow_rpc=allow_rpc,
        port_probe_timeout_s=0.25,
        rpc_timeout_s=0.75,
        environment_probe=lambda: (env if env is not None else _fake_env()),
        port_probe=lambda **kwargs: probe_script.probe_tcp_port(
            socket_factory=_socket_factory(socket_cls, created), **kwargs
        ),
        listener_table_probe=lambda **kwargs: _fake_listener_table(
            port=kwargs.get("port", 1080), has=has_listener
        ),
        rpc_probe=rpc_probe,
        process_probe=_fake_processes,
        headless_probe=_fake_headless,
    )


def _assert_common_summary(case: unittest.TestCase, summary: dict) -> None:
    for key in REQUIRED_TOP_LEVEL_KEYS:
        case.assertIn(key, summary)
    case.assertEqual(summary["schema_version"], probe_script.SCHEMA_VERSION)
    case.assertEqual(summary["capability"], "M09_PLECS")
    generated = datetime.fromisoformat(summary["generated_at"])
    case.assertIsNotNone(generated.tzinfo)
    case.assertFalse(summary["live_simulation_executed"])
    case.assertIsInstance(summary["limits"], list)
    case.assertTrue(summary["limits"])
    case.assertIsInstance(summary["next_steps"], list)
    case.assertTrue(summary["next_steps"])
    config = summary["rpc_config"]
    case.assertTrue(config["read_only"])
    case.assertFalse(config["config_modified"])
    port_check = summary["port_check"]
    for key in ("host", "port", "listening", "state", "os_listener_table"):
        case.assertIn(key, port_check)
    for key in ("method", "available", "port_has_listening_socket", "listening_entries"):
        case.assertIn(key, port_check["os_listener_table"])
    probe = summary["rpc_probe"]
    for key in ("attempted", "method", "params", "allow_rpc_flag", "result", "reason"):
        case.assertIn(key, probe)
    case.assertEqual(probe["method"], "plecs.get")
    case.assertNotIn(probe["method"], probe_script.SIMULATION_RPC_COMMANDS)
    # JSON-serialisable and round-trips without loss.
    decoded = json.loads(json.dumps(summary, ensure_ascii=False))
    case.assertEqual(decoded["status"], summary["status"])
    case.assertEqual(decoded["schema_version"], summary["schema_version"])


# ---------------------------------------------------------------------------
# TCP port probe
# ---------------------------------------------------------------------------


class TestTcpPortProbe(unittest.TestCase):
    def test_closed_socket(self):
        created: list = []
        result = probe_script.probe_tcp_port(
            host="127.0.0.1", port=1080, timeout_s=0.3, socket_factory=_socket_factory(_RefusedSocket, created)
        )
        self.assertFalse(result["listening"])
        self.assertEqual(result["state"], "CLOSED")
        self.assertEqual(result["error_type"], "ConnectionRefusedError")
        self.assertIn("Connection refused", result["error"])
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].address, ("127.0.0.1", 1080))
        self.assertEqual(created[0].timeout, 0.3)
        self.assertTrue(created[0].closed)

    def test_open_socket(self):
        created: list = []
        result = probe_script.probe_tcp_port(
            host="127.0.0.1", port=1080, timeout_s=0.3, socket_factory=_socket_factory(_OpenSocket, created)
        )
        self.assertTrue(result["listening"])
        self.assertEqual(result["state"], "LISTENING")
        self.assertIsNone(result["error"])
        self.assertIsNone(result["error_type"])
        self.assertEqual(result["host"], "127.0.0.1")
        self.assertEqual(result["port"], 1080)
        self.assertEqual(created[0].address, ("127.0.0.1", 1080))
        self.assertTrue(created[0].closed)

    def test_timeout_socket_is_not_listening(self):
        created: list = []
        result = probe_script.probe_tcp_port(
            host="127.0.0.1", port=1080, timeout_s=0.2, socket_factory=_socket_factory(_TimeoutSocket, created)
        )
        self.assertFalse(result["listening"])
        self.assertEqual(result["state"], "TIMEOUT")
        self.assertEqual(result["error_type"], "TimeoutError")
        self.assertTrue(created[0].closed)

    def test_default_socket_patched_closed_and_open(self):
        with mock.patch.object(probe_script.socket, "socket", _RefusedSocket):
            closed = probe_script.probe_tcp_port(host="127.0.0.1", port=1080, timeout_s=0.1)
        self.assertFalse(closed["listening"])
        self.assertEqual(closed["state"], "CLOSED")
        self.assertTrue(_RefusedSocket.instances[-1].closed)

        with mock.patch.object(probe_script.socket, "socket", _OpenSocket):
            opened = probe_script.probe_tcp_port(host="127.0.0.1", port=1080, timeout_s=0.1)
        self.assertTrue(opened["listening"])
        self.assertEqual(opened["state"], "LISTENING")
        self.assertTrue(_OpenSocket.instances[-1].closed)


# ---------------------------------------------------------------------------
# Probe status logic
# ---------------------------------------------------------------------------


class TestRunLiveProbeClosedPort(unittest.TestCase):
    def test_closed_port_blocks_with_and_without_allow_rpc_and_never_calls_rpc(self):
        for allow_rpc in (False, True):
            with self.subTest(allow_rpc=allow_rpc):
                created: list = []
                with mock.patch.object(
                    probe_script.adapter, "call_plecs_rpc", side_effect=AssertionError("RPC must not be called")
                ) as fake_call:
                    summary = _run_probe(allow_rpc=allow_rpc, env=_fake_env(), created=created)
                fake_call.assert_not_called()
                self.assertEqual(len(created), 1)
                self.assertTrue(created[0].closed)

                _assert_common_summary(self, summary)
                self.assertEqual(summary["status"], "UNVERIFIED")
                self.assertFalse(summary["verified_live"])
                self.assertEqual(summary["block_code"], "BLOCKED_PORT_NOT_LISTENING")
                self.assertTrue(summary["blocked"])
                self.assertFalse(summary["rpc_call_attempted"])
                self.assertFalse(summary["live_simulation_executed"])
                self.assertEqual(summary["mode"], "allow_rpc" if allow_rpc else "read_only")

                self.assertEqual(summary["installation"]["version"], "4.7.5")
                self.assertTrue(summary["installation"]["found"])
                self.assertEqual(summary["installation"]["primary_executable"], r"D:\PLECS\PLECS.exe")
                self.assertEqual(summary["installation"]["server_executable"], r"D:\PLECS\PLECS_server.exe")
                self.assertFalse(summary["installation"]["launch_attempted"])

                self.assertFalse(summary["port_check"]["listening"])
                self.assertEqual(summary["port_check"]["state"], "CLOSED")
                self.assertEqual(summary["port_check"]["port"], 1080)
                self.assertFalse(summary["port_check"]["os_listener_table"]["port_has_listening_socket"])

                self.assertEqual(summary["rpc_config"]["state"], "enabled")
                self.assertTrue(summary["rpc_config"]["enabled"])
                self.assertEqual(summary["rpc_config"]["port"], 1080)
                self.assertEqual(summary["rpc_config"]["registry_key"], r"HKCU\Software\Plexim\PLECS4.7")

                self.assertFalse(summary["rpc_probe"]["attempted"])
                self.assertIsNone(summary["rpc_probe"]["result"])
                self.assertEqual(summary["rpc_probe"]["allow_rpc_flag"], allow_rpc)
                self.assertIn("not listening", summary["rpc_probe"]["reason"])
                self.assertIn("not launched", summary["rpc_probe"]["reason"])
                self.assertTrue(any("restart" in step.lower() for step in summary["next_steps"]))
                self.assertEqual(summary["processes"]["count"], 2)
                self.assertFalse(summary["headless_batch_investigation"]["verified_no_gui_batch_available"])

    def test_tcp_timeout_with_no_os_listener_is_blocked_port_not_listening(self):
        with mock.patch.object(
            probe_script.adapter, "call_plecs_rpc", side_effect=AssertionError("RPC must not be called")
        ) as fake_call:
            summary = _run_probe(
                allow_rpc=True, env=_fake_env(), socket_cls=_TimeoutSocket, os_has_listener=False
            )
        fake_call.assert_not_called()
        _assert_common_summary(self, summary)
        self.assertEqual(summary["status"], "UNVERIFIED")
        self.assertEqual(summary["block_code"], "BLOCKED_PORT_NOT_LISTENING")
        self.assertFalse(summary["port_check"]["listening"])
        self.assertEqual(summary["port_check"]["state"], "TIMEOUT")
        self.assertFalse(summary["port_check"]["os_listener_table"]["port_has_listening_socket"])
        self.assertFalse(summary["rpc_call_attempted"])
        self.assertFalse(summary["live_simulation_executed"])
        self.assertIn("os_listening_socket=False", summary["rpc_probe"]["reason"])
        self.assertIn("tcp_state=TIMEOUT", summary["rpc_probe"]["reason"])


class TestRunLiveProbeOpenPort(unittest.TestCase):
    def test_open_port_without_allow_rpc_does_not_call_rpc(self):
        with mock.patch.object(
            probe_script.adapter, "call_plecs_rpc", side_effect=AssertionError("RPC must not be called")
        ) as fake_call:
            summary = _run_probe(allow_rpc=False, env=_fake_env(), socket_cls=_OpenSocket)
        fake_call.assert_not_called()
        _assert_common_summary(self, summary)
        self.assertTrue(summary["port_check"]["listening"])
        self.assertEqual(summary["port_check"]["state"], "LISTENING")
        self.assertTrue(summary["port_check"]["os_listener_table"]["port_has_listening_socket"])
        self.assertEqual(summary["status"], "UNVERIFIED")
        self.assertEqual(summary["block_code"], "BLOCKED_RPC_NOT_AUTHORIZED")
        self.assertFalse(summary["rpc_call_attempted"])
        self.assertFalse(summary["live_simulation_executed"])
        self.assertFalse(summary["rpc_probe"]["attempted"])
        self.assertIsNone(summary["rpc_probe"]["result"])
        self.assertTrue(any("--allow-rpc" in step for step in summary["next_steps"]))

    def test_open_port_with_allow_rpc_calls_only_plecs_get(self):
        rpc_mock = mock.Mock(return_value=_verified_live_rpc_result())
        created: list = []
        summary = _run_probe(
            allow_rpc=True, env=_fake_env(), socket_cls=_OpenSocket, rpc_probe=rpc_mock, created=created
        )
        rpc_mock.assert_called_once_with(
            "plecs.get",
            probe_script.adapter.RPC_PROBE_PARAMS,
            allow_network_call=True,
            host="127.0.0.1",
            port=1080,
            timeout_s=0.75,
        )
        self.assertEqual(rpc_mock.call_args.args[0], probe_script.adapter.RPC_PROBE_METHOD)
        self.assertNotIn(rpc_mock.call_args.args[0], probe_script.SIMULATION_RPC_COMMANDS)
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].closed)

        _assert_common_summary(self, summary)
        self.assertEqual(summary["mode"], "allow_rpc")
        self.assertEqual(summary["status"], "VERIFIED_LIVE")
        self.assertTrue(summary["verified_live"])
        self.assertIsNone(summary["block_code"])
        self.assertFalse(summary["blocked"])
        self.assertTrue(summary["rpc_call_attempted"])
        self.assertFalse(summary["live_simulation_executed"])
        self.assertTrue(summary["rpc_probe"]["attempted"])
        self.assertEqual(summary["rpc_probe"]["result"]["status"], "VERIFIED_LIVE")
        self.assertFalse(summary["rpc_probe"]["result"]["live_simulation_executed"])
        self.assertFalse(summary["rpc_config"]["config_modified"])
        self.assertTrue(any("separate" in step.lower() for step in summary["next_steps"]))

    def test_open_port_allow_rpc_but_config_disabled_never_calls(self):
        rpc_mock = mock.Mock(side_effect=AssertionError("RPC must not be called when config is disabled"))
        summary = _run_probe(
            allow_rpc=True,
            env=_fake_env(state="disabled", enabled=False, port=1080),
            socket_cls=_OpenSocket,
            rpc_probe=rpc_mock,
        )
        rpc_mock.assert_not_called()
        _assert_common_summary(self, summary)
        self.assertTrue(summary["port_check"]["listening"])
        self.assertEqual(summary["status"], "UNVERIFIED")
        self.assertEqual(summary["block_code"], "BLOCKED_RPC_CONFIG_NOT_ENABLED")
        self.assertFalse(summary["rpc_call_attempted"])
        self.assertFalse(summary["live_simulation_executed"])
        self.assertFalse(summary["rpc_probe"]["attempted"])

    def test_open_port_allow_rpc_but_invalid_config_port_never_calls(self):
        rpc_mock = mock.Mock(side_effect=AssertionError("RPC must not be called without a valid configured port"))
        summary = _run_probe(
            allow_rpc=True,
            env=_fake_env(state="enabled", enabled=True, port=None),
            socket_cls=_OpenSocket,
            rpc_probe=rpc_mock,
        )
        rpc_mock.assert_not_called()
        self.assertEqual(summary["status"], "UNVERIFIED")
        self.assertEqual(summary["block_code"], "BLOCKED_RPC_CONFIG_NOT_ENABLED")
        self.assertEqual(summary["port_check"]["port"], 1080)
        self.assertFalse(summary["rpc_call_attempted"])

    def test_unverified_rpc_result_stays_unverified(self):
        unverified = {
            "status": "UNVERIFIED",
            "verified_live": False,
            "called": False,
            "network_call_attempted": True,
            "connected": False,
            "response_received": False,
            "method": "plecs.get",
            "host": "127.0.0.1",
            "port": 1080,
            "error_type": "ConnectionRefusedError",
            "error": "connection refused: [WinError 10061]",
            "live_simulation_executed": False,
        }
        rpc_mock = mock.Mock(return_value=unverified)
        summary = _run_probe(allow_rpc=True, env=_fake_env(), socket_cls=_OpenSocket, rpc_probe=rpc_mock)
        _assert_common_summary(self, summary)
        self.assertEqual(summary["status"], "UNVERIFIED")
        self.assertFalse(summary["verified_live"])
        self.assertEqual(summary["block_code"], "RPC_PROBE_UNVERIFIED")
        self.assertTrue(summary["rpc_call_attempted"])
        self.assertFalse(summary["live_simulation_executed"])
        self.assertEqual(summary["rpc_probe"]["result"]["error_type"], "ConnectionRefusedError")


# ---------------------------------------------------------------------------
# OS listener table (netstat parse, fake runner only)
# ---------------------------------------------------------------------------


class TestOsListenerTableProbe(unittest.TestCase):
    def test_listening_entry_is_detected(self):
        sample = (
            "\r\nActive Connections\r\n\r\n"
            "  Proto  Local Address          Foreign Address        State           PID\r\n"
            "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       1664\r\n"
            "  TCP    127.0.0.1:1080         0.0.0.0:0              LISTENING       4321\r\n"
            "  TCP    127.0.0.1:10800        0.0.0.0:0              LISTENING       9999\r\n"
            "  TCP    127.0.0.1:1080         127.0.0.1:50000        ESTABLISHED     7777\r\n"
        )
        calls: list = []

        def runner(command, timeout_s):
            calls.append(list(command))
            return 0, sample, ""

        result = probe_script.probe_os_listener_table(port=1080, runner=runner)
        self.assertTrue(result["available"])
        self.assertTrue(result["port_has_listening_socket"])
        self.assertEqual(result["listening_entries"], [{"local_address": "127.0.0.1:1080", "pid": 4321}])
        self.assertIsNone(result["error"])
        self.assertEqual(calls, [["netstat", "-ano", "-p", "TCP"]])

    def test_no_entry_on_port(self):
        sample = (
            "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       1664\r\n"
            "  TCP    127.0.0.1:10800        0.0.0.0:0              LISTENING       9999\r\n"
            "  TCP    127.0.0.1:1080         127.0.0.1:50000        ESTABLISHED     7777\r\n"
        )
        result = probe_script.probe_os_listener_table(
            port=1080, runner=lambda command, timeout_s: (0, sample, "")
        )
        self.assertTrue(result["available"])
        self.assertFalse(result["port_has_listening_socket"])
        self.assertEqual(result["listening_entries"], [])

    def test_runner_failures_are_reported_not_raised(self):
        def raising_runner(command, timeout_s):
            raise FileNotFoundError("netstat not found")

        failed = probe_script.probe_os_listener_table(port=1080, runner=raising_runner)
        self.assertFalse(failed["available"])
        self.assertIsNone(failed["port_has_listening_socket"])
        self.assertIn("FileNotFoundError", failed["error"])

        nonzero = probe_script.probe_os_listener_table(
            port=1080, runner=lambda command, timeout_s: (1, "", "access denied")
        )
        self.assertFalse(nonzero["available"])
        self.assertIsNone(nonzero["port_has_listening_socket"])
        self.assertIn("rc=1", nonzero["error"])


# ---------------------------------------------------------------------------
# Process and headless investigations
# ---------------------------------------------------------------------------


class TestProcessProbe(unittest.TestCase):
    def test_tasklist_parsing_is_read_only(self):
        calls: list = []

        def runner(command, timeout_s):
            calls.append((list(command), timeout_s))
            if "PLECS.exe" in command[-4]:
                return (
                    0,
                    '"PLECS.exe","111","Console","1","50,000 K"\r\n"PLECS.exe","222","Console","1","60,000 K"\r\n',
                    "",
                )
            return (0, "INFO: No tasks are running which match the specified criteria.\r\n", "")

        result = probe_script.probe_plecs_processes(runner=runner, timeout_s=3.0)
        self.assertTrue(result["available"])
        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["pids"], [111, 222])
        self.assertEqual(result["plecs_exe_count"], 2)
        self.assertEqual(result["server_exe_count"], 0)
        self.assertEqual(result["processes"], [{"image": "PLECS.exe", "pid": 111}, {"image": "PLECS.exe", "pid": 222}])
        self.assertEqual(len(calls), 2)
        for command, timeout_s in calls:
            self.assertEqual(timeout_s, 3.0)
            self.assertEqual(command[0], "tasklist")
            self.assertIn("/FO", command)
            self.assertIn("CSV", command)
            self.assertIn("/NH", command)
            self.assertNotIn("taskkill", " ".join(command).lower())
            self.assertNotIn("powershell", " ".join(command).lower())
        self.assertIn("not started, stopped", result["note"])

    def test_tasklist_failures_are_reported_not_raised(self):
        def failing_runner(command, timeout_s):
            raise FileNotFoundError("tasklist not found")

        failed = probe_script.probe_plecs_processes(runner=failing_runner)
        self.assertFalse(failed["available"])
        self.assertIsNone(failed["count"])
        self.assertEqual(failed["pids"], [])
        self.assertIn("FileNotFoundError", failed["error"])

        nonzero = probe_script.probe_plecs_processes(runner=lambda command, timeout_s: (1, "", "access denied"))
        self.assertFalse(nonzero["available"])
        self.assertIsNone(nonzero["count"])
        self.assertIn("rc=1", nonzero["error"])

        empty = probe_script.probe_plecs_processes(runner=lambda command, timeout_s: (0, "", ""))
        self.assertTrue(empty["available"])
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["pids"], [])


class TestHeadlessBatchProbe(unittest.TestCase):
    def test_local_inspection_is_readonly(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_headless_") as tmp:
            root = Path(tmp)
            (root / "onlinehelp").mkdir()
            (root / "PLECS.exe").write_bytes(b"fake exe")
            (root / "PLECS_server.exe").write_bytes(b"fake server")
            (root / "license.txt").write_text("license text", encoding="utf-8")
            (root / "onlinehelp" / "plecshelp.qch").write_bytes(b"fake qch")
            before = {
                str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(root.rglob("*"))
                if p.is_file()
            }

            result = probe_script.probe_headless_batch_options(root)

            after = {
                str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(root.rglob("*"))
                if p.is_file()
            }
            self.assertEqual(before, after)
            self.assertFalse(result["verified_no_gui_batch_available"])
            self.assertEqual(result["status"], "UNVERIFIED")
            local = result["local_readonly_inspection"]
            self.assertTrue(local["inspected"])
            self.assertEqual(local["install_dir"], str(root))
            self.assertTrue(local["plecs_exe_present"])
            self.assertTrue(local["plecs_server_exe_present"])
            self.assertTrue(local["onlinehelp_dir_present"])
            self.assertEqual(local["compact_help_files"], ["plecshelp.qch"])
            self.assertIn("license.txt", local["plain_text_doc_files"])
            self.assertFalse(local["command_line_reference_found_in_plain_text_docs"])
            self.assertFalse(local["executables_run"])
            self.assertIsNone(local["error"])
            self.assertGreaterEqual(len(result["documented_facts"]), 2)
            self.assertTrue(any("PLECS.exe" in item for item in result["not_attempted"]))
            self.assertIn("UNVERIFIED", result["conclusion"])

    def test_missing_or_unknown_install_dir(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_headless_missing_") as tmp:
            missing = probe_script.probe_headless_batch_options(Path(tmp) / "Missing")
        self.assertFalse(missing["verified_no_gui_batch_available"])
        self.assertEqual(missing["status"], "UNVERIFIED")
        self.assertFalse(missing["local_readonly_inspection"]["inspected"])
        self.assertEqual(missing["local_readonly_inspection"]["error"], "install_dir_not_found")

        unknown = probe_script.probe_headless_batch_options(None)
        self.assertFalse(unknown["local_readonly_inspection"]["inspected"])
        self.assertIsNone(unknown["local_readonly_inspection"]["install_dir"])
        self.assertEqual(unknown["status"], "UNVERIFIED")


# ---------------------------------------------------------------------------
# CLI / JSON output (temporary paths only)
# ---------------------------------------------------------------------------


class TestCli(unittest.TestCase):
    def _invoke_cli(self, argv, *, env=None, port_result=None, rpc_mock=None, stdout=None, stderr=None):
        env = env if env is not None else _fake_env()
        port_result = port_result if port_result is not None else _port_result(False, "CLOSED")
        rpc_mock = rpc_mock if rpc_mock is not None else mock.Mock(side_effect=AssertionError("RPC must not be called"))
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.ExitStack() as stack:
            probe_mock = stack.enter_context(mock.patch.object(probe_script.adapter, "probe_plecs", return_value=env))
            port_mock = stack.enter_context(mock.patch.object(probe_script, "probe_tcp_port", return_value=port_result))
            listener_mock = stack.enter_context(
                mock.patch.object(
                    probe_script,
                    "probe_os_listener_table",
                    side_effect=lambda **kwargs: _fake_listener_table(
                        port=kwargs.get("port", 1080), has=bool(port_result.get("listening"))
                    ),
                )
            )
            proc_mock = stack.enter_context(
                mock.patch.object(probe_script, "probe_plecs_processes", return_value=_fake_processes())
            )
            head_mock = stack.enter_context(
                mock.patch.object(probe_script, "probe_headless_batch_options", side_effect=_fake_headless)
            )
            call_mock = stack.enter_context(mock.patch.object(probe_script.adapter, "call_plecs_rpc", rpc_mock))
            stack.enter_context(contextlib.redirect_stdout(out_buf if stdout is None else stdout))
            stack.enter_context(contextlib.redirect_stderr(err_buf if stderr is None else stderr))
            rc = probe_script.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue(), {
            "probe_plecs": probe_mock,
            "probe_tcp_port": port_mock,
            "probe_os_listener_table": listener_mock,
            "probe_plecs_processes": proc_mock,
            "probe_headless_batch_options": head_mock,
            "call_plecs_rpc": call_mock,
        }

    def test_cli_writes_temp_summary_without_touching_main_artifact(self):
        main_before = MAIN_ARTIFACT.read_bytes() if MAIN_ARTIFACT.exists() else None
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_cli_") as tmp:
            out = Path(tmp) / "nested" / "probe_summary.json"
            rc, stdout, stderr, mocks = self._invoke_cli(
                ["--output", str(out), "--quiet", "--port-probe-timeout", "0.2", "--rpc-timeout", "0.8"],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(stdout, "")
            self.assertEqual(stderr, "")
            self.assertTrue(out.is_file())
            summary = json.loads(out.read_text(encoding="utf-8"))
            _assert_common_summary(self, summary)
            self.assertEqual(summary["status"], "UNVERIFIED")
            self.assertEqual(summary["block_code"], "BLOCKED_PORT_NOT_LISTENING")
            self.assertFalse(summary["rpc_call_attempted"])
            self.assertFalse(summary["live_simulation_executed"])
            self.assertEqual(summary["mode"], "read_only")
            self.assertEqual(summary["processes"]["count"], 2)
            self.assertEqual(summary["headless_batch_investigation"]["status"], "UNVERIFIED")
            self.assertFalse(summary["port_check"]["os_listener_table"]["port_has_listening_socket"])
            self.assertTrue(summary["port_check"]["os_listener_table"]["available"])
            mocks["probe_plecs"].assert_called_once_with(include_default_sibling=False, allow_network_call=False)
            mocks["probe_tcp_port"].assert_called_once_with(host="127.0.0.1", port=1080, timeout_s=0.2)
            mocks["probe_os_listener_table"].assert_called_once_with(port=1080)
            mocks["probe_plecs_processes"].assert_called_once_with()
            expected_install_dir = r"D:\PLECS" if os.name == "nt" else "."
            mocks["probe_headless_batch_options"].assert_called_once_with(expected_install_dir)
            mocks["call_plecs_rpc"].assert_not_called()
            # No temp files left next to the summary.
            self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["probe_summary.json"])

        main_after = MAIN_ARTIFACT.read_bytes() if MAIN_ARTIFACT.exists() else None
        self.assertEqual(main_before, main_after)
        if main_before is None:
            self.assertFalse(MAIN_ARTIFACT.exists())

    def test_cli_allow_rpc_with_listening_port_calls_adapter_mock_only(self):
        rpc_mock = mock.Mock(return_value=_verified_live_rpc_result())
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_cli_rpc_") as tmp:
            out = Path(tmp) / "probe_summary.json"
            rc, stdout, stderr, mocks = self._invoke_cli(
                ["--output", str(out), "--allow-rpc", "--quiet"],
                env=_fake_env(),
                port_result=_port_result(True, "LISTENING"),
                rpc_mock=rpc_mock,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(stdout, "")
            self.assertEqual(stderr, "")
            summary = json.loads(out.read_text(encoding="utf-8"))
            _assert_common_summary(self, summary)
            self.assertEqual(summary["mode"], "allow_rpc")
            self.assertEqual(summary["status"], "VERIFIED_LIVE")
            self.assertTrue(summary["verified_live"])
            self.assertTrue(summary["rpc_call_attempted"])
            self.assertFalse(summary["live_simulation_executed"])
            self.assertIsNone(summary["block_code"])
            rpc_mock.assert_called_once()
            self.assertEqual(rpc_mock.call_args.args[0], "plecs.get")
            self.assertTrue(rpc_mock.call_args.kwargs["allow_network_call"])
            self.assertEqual(rpc_mock.call_args.kwargs["host"], "127.0.0.1")
            self.assertEqual(rpc_mock.call_args.kwargs["port"], 1080)

    def test_cli_prints_compact_console_line(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_cli_console_") as tmp:
            out = Path(tmp) / "probe_summary.json"
            rc, stdout, stderr, _ = self._invoke_cli(["--output", str(out)])
            self.assertEqual(rc, 0)
            self.assertEqual(stderr, "")
            lines = [line for line in stdout.splitlines() if line.strip()]
            self.assertEqual(len(lines), 1)
            view = json.loads(lines[0])
            self.assertEqual(view["status"], "UNVERIFIED")
            self.assertEqual(view["block_code"], "BLOCKED_PORT_NOT_LISTENING")
            self.assertFalse(view["rpc_call_attempted"])
            self.assertFalse(view["live_simulation_executed"])
            self.assertEqual(view["plecs_version"], "4.7.5")
            self.assertTrue(view["plecs_found"])
            self.assertEqual(view["port"], 1080)
            self.assertFalse(view["port_listening"])
            self.assertFalse(view["os_listening_socket"])
            self.assertEqual(view["summary_path"], str(out))
            self.assertTrue(out.is_file())

    def test_cli_rejects_nonpositive_timeouts(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_cli_bad_") as tmp:
            out = Path(tmp) / "probe_summary.json"
            for argv in (
                ["--output", str(out), "--port-probe-timeout", "0"],
                ["--output", str(out), "--rpc-timeout", "-1"],
            ):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as ctx:
                    probe_script.main(argv)
                self.assertEqual(ctx.exception.code, 2)
                self.assertIn("must be > 0", err_buf.getvalue())
                self.assertFalse(out.exists())

    def test_cli_write_failure_returns_error_code_without_touching_output(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_cli_fail_") as tmp:
            out = Path(tmp) / "probe_summary.json"
            err_buf = io.StringIO()
            with mock.patch.object(probe_script.adapter, "probe_plecs", return_value=_fake_env()), \
                    mock.patch.object(probe_script, "probe_tcp_port", return_value=_port_result(False, "CLOSED")), \
                    mock.patch.object(probe_script, "probe_plecs_processes", return_value=_fake_processes()), \
                    mock.patch.object(probe_script, "probe_headless_batch_options", side_effect=_fake_headless), \
                    mock.patch.object(probe_script, "write_json_atomic", side_effect=OSError("disk full")), \
                    contextlib.redirect_stderr(err_buf):
                rc = probe_script.main(["--output", str(out), "--quiet"])
            self.assertEqual(rc, 1)
            self.assertIn("ERROR: failed to write summary", err_buf.getvalue())
            self.assertFalse(out.exists())

    def test_default_output_constant(self):
        self.assertEqual(probe_script.DEFAULT_OUTPUT, ROOT / "artifacts" / "plecs_live" / "probe_summary.json")
        self.assertEqual(probe_script.SCHEMA_VERSION, "plecs_live_probe_v1")


if __name__ == "__main__":
    unittest.main()
