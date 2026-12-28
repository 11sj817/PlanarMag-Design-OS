"""Offline unit tests for the PLECS adapter (no real RPC, no network, no config writes).

All XML-RPC "success"/"fault" scenarios use fake HTTP connections or mocked sockets.
Anything labelled VERIFIED_LIVE below is a mocked fixture used to test the status
logic, not a real PLECS run.
"""

from __future__ import annotations

import hashlib
import json
import socket
import tempfile
import unittest
import xmlrpc.client
from pathlib import Path
from unittest import mock

from planarmag.solvers.plecs import adapter


SAMPLE_MODEL = (
    "Plecs {\n"
    '  Name          "SAMPLE_LLC"\n'
    '  Version       "4.7"\n'
    '  CircuitModel  "ContStateSpace"\n'
    '  StartTime     "0.0"\n'
    '  TimeSpan      "0.001"\n'
    '  Timeout       ""\n'
    '  Solver        "radau"\n'
    '  MaxStep       "2.0e-7"\n'
    '  InitStep      "1"\n'
    '  FixedStep     "1e-3"\n'
    '  Refine        "1"\n'
    '  InitializationCommands "% line 1\\n"\n'
    '"% continuation line"\n'
    '"R = 1;"\n'
    "  Terminal {\n"
    "    Type          Output\n"
    '    Index         "1"\n'
    "  }\n"
    "}\n"
)


def _fake_rpc_config(state: str = "enabled", enabled: bool = True, port: int | None = 1080) -> dict:
    return {
        "source": "test_fixture",
        "state": state,
        "enabled": enabled,
        "port": port,
        "endpoint": f"http://127.0.0.1:{port}/RPC2" if enabled and port else None,
        "host": "127.0.0.1",
        "path": "/RPC2",
        "registry_key": None,
        "settings_path": None,
        "raw": {"XmlRpcEnabled": enabled, "XmlRpcPort": port},
        "read_only": True,
        "config_modified": False,
        "notes": [],
    }


class _FakeResponse:
    def __init__(self, status: int, body: bytes, reason: str = "OK"):
        self.status = status
        self.reason = reason
        self._body = body

    def read(self, amt: int | None = None) -> bytes:
        if amt is None or amt >= len(self._body):
            return self._body
        return self._body[:amt]


class _RefusedSocket:
    """Stand-in for socket.socket whose connect() refuses immediately (no OS socket)."""

    def __init__(self, *args, **kwargs):
        self.timeout = None
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, address):
        raise ConnectionRefusedError(10061, "Connection refused")

    def close(self):
        self.closed = True


class TestPlecsProbeStructure(unittest.TestCase):
    def test_probe_structure_with_fake_install_and_no_network(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_unit_") as tmp:
            root = Path(tmp) / "PLECS"
            (root / "examples").mkdir(parents=True)
            exe = root / "PLECS.exe"
            server_exe = root / "PLECS_server.exe"
            exe.write_bytes(b"not a real PE")
            server_exe.write_bytes(b"not a real PE")
            model = Path(tmp) / "Sample.plecs"
            model.write_text(SAMPLE_MODEL, encoding="utf-8")

            fake_conn = mock.Mock(side_effect=AssertionError("network must not be used by default"))
            with mock.patch.object(adapter.http.client, "HTTPConnection", fake_conn):
                probe = adapter.probe_plecs(
                    roots=[root],
                    rpc_config=_fake_rpc_config(),
                    model_paths=[model],
                )
            fake_conn.assert_not_called()

            # Legacy keys remain present and compatible.
            for key in (
                "capability",
                "status",
                "live_simulation_executed",
                "executables",
                "examples_dir_exists",
                "documented_in_pm_dos",
                "contract",
            ):
                self.assertIn(key, probe)
            self.assertEqual(probe["capability"], "M09_PLECS")
            self.assertEqual(probe["status"], "INSTALLED_UNVERIFIED_AUTOMATION")
            self.assertFalse(probe["live_simulation_executed"])
            self.assertEqual(probe["executables"], [str(exe), str(server_exe)])
            self.assertTrue(probe["examples_dir_exists"])
            self.assertEqual(probe["schema_version"], "plecs_probe_v012")
            self.assertIsInstance(probe["generated_at"], str)

            inst = probe["installation"]
            self.assertTrue(inst["found"])
            self.assertEqual(inst["primary_executable"], str(exe))
            self.assertEqual(inst["server_executable"], str(server_exe))
            self.assertEqual(inst["examples_dir"], str(root / "examples"))
            self.assertFalse(inst["launch_attempted"])
            self.assertEqual(len(inst["executables"]), 2)
            self.assertEqual([e["name"] for e in inst["executables"]], ["PLECS.exe", "PLECS_server.exe"])
            self.assertEqual(inst["executables"][0]["size_bytes"], exe.stat().st_size)
            # A fake non-PE file has no version resource; version is None (or a real version on a real install).
            if inst["version"] is not None:
                self.assertRegex(inst["version"], r"^\d+\.\d+")

            parsing = probe["model_header_parsing"]
            self.assertTrue(parsing["supported"])
            self.assertTrue(parsing["self_test_passed"])
            self.assertTrue(parsing["read_only"])
            self.assertFalse(parsing["file_writes"])
            self.assertFalse(parsing["model_execution"])
            self.assertEqual(len(parsing["models_inspected"]), 1)
            header = parsing["models_inspected"][0]
            self.assertEqual(header["Name"], "SAMPLE_LLC")
            self.assertEqual(header["Version"], "4.7")
            self.assertEqual(header["Solver"], "radau")
            self.assertTrue(header["parsed"])
            self.assertTrue(header["is_native_plecs_text"])
            self.assertFalse(header["executed"])
            self.assertTrue(parsing["existing_default_sibling_found"])

            self.assertEqual(probe["rpc"]["state"], "enabled")
            auto = probe["automation"]
            self.assertEqual(auto["status"], "UNVERIFIED")
            self.assertFalse(auto["verified_live"])
            self.assertFalse(auto["live_simulation_executed"])
            self.assertFalse(auto["launch_attempted"])
            self.assertFalse(auto["network_call_permitted_in_this_probe"])
            self.assertEqual(auto["rpc_config_state"], "enabled")
            self.assertTrue(auto["rpc_config_enabled"])
            self.assertEqual(auto["rpc_port"], 1080)
            self.assertEqual(auto["rpc_endpoint"], "http://127.0.0.1:1080/RPC2")
            self.assertFalse(auto["rpc_transport_reachable"])
            live = auto["live_rpc_probe"]
            self.assertEqual(live["status"], "UNVERIFIED")
            self.assertFalse(live["verified_live"])
            self.assertFalse(live["called"])
            self.assertFalse(live["network_call_attempted"])
            self.assertIsNone(live["result"])
            self.assertIn("allow_network_call=False", live["error"])

            # Must be JSON serialisable for artifact storage.
            encoded = json.dumps(probe, ensure_ascii=False)
            self.assertIn("INSTALLED_UNVERIFIED_AUTOMATION", encoded)

    def test_probe_not_found_and_unknown_rpc(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_missing_") as tmp:
            missing_root = Path(tmp) / "DoesNotExist"
            rpc = adapter.probe_plecs_rpc_config(version="4.7.5", registry_reader=lambda: [])
            fake_conn = mock.Mock(side_effect=AssertionError("network must not be used"))
            with mock.patch.object(adapter.http.client, "HTTPConnection", fake_conn):
                probe = adapter.probe_plecs(
                    roots=[missing_root],
                    rpc_config=rpc,
                    model_paths=[],
                )
            fake_conn.assert_not_called()
            self.assertEqual(probe["status"], "NOT_FOUND")
            self.assertFalse(probe["installation"]["found"])
            self.assertEqual(probe["executables"], [])
            self.assertIsNone(probe["version"])
            self.assertIsNone(probe["installation"]["primary_executable"])
            self.assertFalse(probe["examples_dir_exists"])
            self.assertFalse(probe["live_simulation_executed"])
            self.assertEqual(probe["rpc"]["state"], "unknown")
            self.assertFalse(probe["rpc"]["enabled"])
            self.assertIsNone(probe["rpc"]["port"])
            self.assertIsNone(probe["rpc"]["endpoint"])
            self.assertEqual(probe["automation"]["status"], "UNVERIFIED")
            self.assertFalse(probe["automation"]["verified_live"])
            self.assertFalse(probe["automation"]["rpc_config_enabled"])
            self.assertEqual(probe["model_header_parsing"]["models_inspected"], [])
            # Parser capability self-test is in-memory and still passes without any file.
            self.assertTrue(probe["model_header_parsing"]["self_test_passed"])
            self.assertTrue(probe["model_header_parsing"]["supported"])

    def test_legacy_probe_plecs_environment_is_offline_and_compatible(self):
        with mock.patch.object(adapter.http.client, "HTTPConnection", side_effect=AssertionError("network used")):
            with mock.patch.object(socket, "socket", side_effect=AssertionError("socket used")):
                probe = adapter.probe_plecs_environment()
        self.assertEqual(probe["capability"], "M09_PLECS")
        self.assertIn(probe["status"], ("INSTALLED_UNVERIFIED_AUTOMATION", "NOT_FOUND"))
        self.assertIsInstance(probe["executables"], list)
        self.assertIsInstance(probe["examples_dir_exists"], bool)
        self.assertFalse(probe["live_simulation_executed"])
        self.assertIsInstance(probe["documented_in_pm_dos"], str)
        self.assertIsInstance(probe["contract"], dict)
        self.assertFalse(probe["automation"]["live_rpc_probe"]["network_call_attempted"])
        self.assertFalse(probe["automation"]["verified_live"])


class TestPlecsRpcConfig(unittest.TestCase):
    def test_registry_reader_enabled_disabled_and_missing(self):
        enabled_reader = lambda: [
            {
                "key": r"HKCU\Software\Plexim\PLECS4.7",
                "subkey": "PLECS4.7",
                "values": {"XmlRpcEnabled": "true", "XmlRpcPort": 1080},
            }
        ]
        enabled = adapter.probe_plecs_rpc_config(version="4.7.5", registry_reader=enabled_reader)
        self.assertEqual(enabled["state"], "enabled")
        self.assertTrue(enabled["enabled"])
        self.assertEqual(enabled["port"], 1080)
        self.assertEqual(enabled["endpoint"], "http://127.0.0.1:1080/RPC2")
        self.assertEqual(enabled["registry_key"], r"HKCU\Software\Plexim\PLECS4.7")
        self.assertEqual(enabled["source"], "windows_registry")
        self.assertTrue(enabled["read_only"])
        self.assertFalse(enabled["config_modified"])
        self.assertEqual(len(enabled["candidates_checked"]), 1)

        multi_reader = lambda: [
            {
                "key": r"HKCU\Software\Plexim\PLECS4.6",
                "subkey": "PLECS4.6",
                "values": {"XmlRpcEnabled": "false", "XmlRpcPort": 1080},
            },
            {
                "key": r"HKCU\Software\Plexim\PLECS4.7",
                "subkey": "PLECS4.7",
                "values": {"XmlRpcEnabled": True, "XmlRpcPort": 1081},
            },
        ]
        multi = adapter.probe_plecs_rpc_config(version="4.7.5", registry_reader=multi_reader)
        self.assertEqual(multi["state"], "enabled")
        self.assertEqual(multi["port"], 1081)
        self.assertEqual(multi["registry_key"], r"HKCU\Software\Plexim\PLECS4.7")
        self.assertEqual(len(multi["candidates_checked"]), 2)

        disabled_reader = lambda: [
            {"key": r"HKCU\Software\Plexim\PLECS4.7", "subkey": "PLECS4.7", "values": {"XmlRpcEnabled": "false", "XmlRpcPort": 1080}}
        ]
        disabled = adapter.probe_plecs_rpc_config(registry_reader=disabled_reader)
        self.assertEqual(disabled["state"], "disabled")
        self.assertFalse(disabled["enabled"])
        self.assertEqual(disabled["port"], 1080)
        self.assertIsNone(disabled["endpoint"])

        missing = adapter.probe_plecs_rpc_config(version="4.7.5", registry_reader=lambda: [])
        self.assertEqual(missing["state"], "unknown")
        self.assertFalse(missing["enabled"])
        self.assertIsNone(missing["port"])
        self.assertIsNone(missing["endpoint"])
        self.assertEqual(missing["source"], "not_found")
        self.assertTrue(missing["read_only"])
        self.assertFalse(missing["config_modified"])

        invalid_port = adapter.probe_plecs_rpc_config(
            registry_reader=lambda: [
                {"key": r"HKCU\Software\Plexim\PLECS4.7", "subkey": "PLECS4.7", "values": {"XmlRpcEnabled": "true", "XmlRpcPort": "abc"}}
            ]
        )
        self.assertEqual(invalid_port["state"], "unknown")
        self.assertTrue(invalid_port["enabled"])
        self.assertIsNone(invalid_port["port"])
        self.assertIsNone(invalid_port["endpoint"])

    def test_settings_file_json_ini_and_missing_are_read_only(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_settings_") as tmp:
            json_file = Path(tmp) / "plecs_prefs.json"
            json_file.write_text(
                json.dumps({"General": {"XmlRpcEnabled": True, "XmlRpcPort": 1090}}),
                encoding="utf-8",
            )
            before = json_file.read_bytes()
            json_result = adapter.probe_plecs_rpc_config(settings_file=json_file)
            self.assertEqual(json_file.read_bytes(), before)
            self.assertEqual(json_result["source"], "settings_file")
            self.assertEqual(json_result["state"], "enabled")
            self.assertTrue(json_result["enabled"])
            self.assertEqual(json_result["port"], 1090)
            self.assertEqual(json_result["settings_path"], str(json_file))
            self.assertFalse(json_result["config_modified"])
            self.assertIsNone(json_result["registry_key"])

            ini_file = Path(tmp) / "plecs_prefs.ini"
            ini_file.write_text("[General]\nXmlRpcEnabled=false\nXmlRpcPort=1080\n", encoding="utf-8")
            before_ini = ini_file.read_bytes()
            ini_result = adapter.probe_plecs_rpc_config(settings_file=ini_file)
            self.assertEqual(ini_file.read_bytes(), before_ini)
            self.assertEqual(ini_result["state"], "disabled")
            self.assertFalse(ini_result["enabled"])
            self.assertEqual(ini_result["port"], 1080)
            self.assertIsNone(ini_result["endpoint"])

            missing_file = Path(tmp) / "missing.json"
            missing = adapter.probe_plecs_rpc_config(settings_file=missing_file)
            self.assertFalse(missing_file.exists())
            self.assertEqual(missing["state"], "unknown")
            self.assertFalse(missing["enabled"])
            self.assertIsNone(missing["port"])
            self.assertIsNone(missing["endpoint"])
            self.assertEqual(missing["candidates_checked"][0]["error"], "file_not_found")


class TestPlecsRpcClientOffline(unittest.TestCase):
    def test_default_call_never_opens_network(self):
        fake_conn = mock.Mock(side_effect=AssertionError("network must not be used"))
        with mock.patch.object(adapter.http.client, "HTTPConnection", fake_conn):
            with mock.patch.object(socket, "socket", side_effect=AssertionError("socket must not be used")):
                result = adapter.call_plecs_rpc("plecs.get", ["M/Comp"], port=1080, timeout_s=0.2)
        fake_conn.assert_not_called()
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertFalse(result["verified_live"])
        self.assertFalse(result["called"])
        self.assertFalse(result["network_call_attempted"])
        self.assertFalse(result["connected"])
        self.assertFalse(result["response_received"])
        self.assertIsNone(result["result"])
        self.assertEqual(result["error_type"], "NetworkCallNotAllowed")
        self.assertFalse(result["allow_network_call"])
        self.assertFalse(result["live_simulation_executed"])

    def test_allow_true_but_bad_host_or_port_is_blocked_without_network(self):
        fake_conn = mock.Mock(side_effect=AssertionError("network must not be used"))
        with mock.patch.object(adapter.http.client, "HTTPConnection", fake_conn):
            with mock.patch.object(socket, "socket", side_effect=AssertionError("socket must not be used")):
                localhost = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, host="localhost", port=1080)
                remote = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, host="192.168.1.50", port=1080)
                bad_port = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, port=70000)
                zero_port = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, port=0)
                bad_timeout = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, port=1080, timeout_s=0)
        fake_conn.assert_not_called()
        for result in (localhost, remote, bad_port, zero_port, bad_timeout):
            self.assertEqual(result["status"], "UNVERIFIED")
            self.assertFalse(result["verified_live"])
            self.assertFalse(result["network_call_attempted"])
            self.assertEqual(result["error_type"], "ValueError")
            self.assertIsNone(result["result"])

    def test_connection_refused_is_caught_and_unverified_with_mocked_socket(self):
        # socket.socket is replaced by a fake whose connect() raises ConnectionRefusedError;
        # no real OS socket is created and no packet leaves the process.
        with mock.patch.object(socket, "socket", _RefusedSocket):
            result = adapter.call_plecs_rpc(
                "plecs.get",
                ["M/Comp"],
                allow_network_call=True,
                host="127.0.0.1",
                port=1080,
                timeout_s=0.5,
            )
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertFalse(result["verified_live"])
        self.assertFalse(result["called"])
        self.assertTrue(result["network_call_attempted"])
        self.assertFalse(result["connected"])
        self.assertFalse(result["response_received"])
        self.assertIsNone(result["result"])
        self.assertEqual(result["error_type"], "ConnectionRefusedError")
        self.assertIn("connection refused", result["error"].lower())
        self.assertEqual(result["endpoint"], "http://127.0.0.1:1080/RPC2")
        self.assertEqual(result["timeout_s"], 0.5)
        self.assertFalse(result["live_simulation_executed"])

    def test_mocked_success_response_is_verified_live_only_then(self):
        # MOCKED XML-RPC response fixture (no socket, no PLECS). Exercises parsing/status logic.
        payload = xmlrpc.client.dumps(
            ({"Time": [0.0, 1e-6], "Values": [[1.0], [2.0]]},),
            methodresponse=True,
            allow_none=True,
        ).encode("utf-8")
        instances: list = []

        class FakeConn:
            def __init__(self, host, port, timeout=None):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.closed = False
                self.method = None
                self.path = None
                self.body = None
                self.headers = None
                instances.append(self)

            def request(self, method, path, body=None, headers=None):
                self.method = method
                self.path = path
                self.body = body
                self.headers = headers

            def getresponse(self):
                return _FakeResponse(200, payload)

            def close(self):
                self.closed = True

        with mock.patch.object(adapter.http.client, "HTTPConnection", FakeConn):
            result = adapter.call_plecs_rpc(
                "plecs.get",
                ["M/Comp"],
                allow_network_call=True,
                port=1080,
                timeout_s=0.25,
            )
        self.assertEqual(len(instances), 1)
        conn = instances[0]
        self.assertEqual(conn.host, "127.0.0.1")
        self.assertEqual(conn.port, 1080)
        self.assertEqual(conn.timeout, 0.25)
        self.assertEqual(conn.method, "POST")
        self.assertEqual(conn.path, "/RPC2")
        self.assertIn(b"plecs.get", conn.body)
        self.assertIn(b"M/Comp", conn.body)
        self.assertEqual(conn.headers["Content-Type"], "text/xml; charset=utf-8")
        self.assertTrue(conn.closed)

        self.assertEqual(result["status"], "VERIFIED_LIVE")
        self.assertTrue(result["verified_live"])
        self.assertTrue(result["called"])
        self.assertTrue(result["network_call_attempted"])
        self.assertTrue(result["connected"])
        self.assertTrue(result["response_received"])
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["result"], {"Time": [0.0, 1e-6], "Values": [[1.0], [2.0]]})
        self.assertIsNone(result["error"])
        self.assertFalse(result["live_simulation_executed"])
        self.assertEqual(result["endpoint"], "http://127.0.0.1:1080/RPC2")

    def test_mocked_fault_non_200_and_invalid_xml_are_unverified(self):
        instances: list = []
        responses: list = []

        class FakeConn:
            def __init__(self, host, port, timeout=None):
                self.closed = False
                instances.append(self)

            def request(self, method, path, body=None, headers=None):
                pass

            def getresponse(self):
                return responses.pop(0)

            def close(self):
                self.closed = True

        fault_payload = xmlrpc.client.dumps(
            xmlrpc.client.Fault(1, "unknown component"), methodresponse=True
        ).encode("utf-8")
        with mock.patch.object(adapter.http.client, "HTTPConnection", FakeConn):
            responses.append(_FakeResponse(200, fault_payload))
            fault = adapter.call_plecs_rpc("plecs.get", ["missing"], allow_network_call=True, port=1080)
            responses.append(_FakeResponse(500, b"server error", reason="Internal Server Error"))
            non_200 = adapter.call_plecs_rpc("plecs.get", ["missing"], allow_network_call=True, port=1080)
            responses.append(_FakeResponse(200, b"this is not xml"))
            bad_xml = adapter.call_plecs_rpc("plecs.get", ["missing"], allow_network_call=True, port=1080)

        self.assertEqual(fault["status"], "UNVERIFIED")
        self.assertFalse(fault["verified_live"])
        self.assertFalse(fault["called"])
        self.assertTrue(fault["response_received"])
        self.assertEqual(fault["fault_code"], 1)
        self.assertEqual(fault["fault_string"], "unknown component")
        self.assertEqual(fault["error_type"], "xmlrpc.client.Fault")
        self.assertIsNone(fault["result"])

        self.assertEqual(non_200["status"], "UNVERIFIED")
        self.assertFalse(non_200["verified_live"])
        self.assertEqual(non_200["http_status"], 500)
        self.assertEqual(non_200["error_type"], "HTTPStatusError")
        self.assertIsNone(non_200["result"])

        self.assertEqual(bad_xml["status"], "UNVERIFIED")
        self.assertFalse(bad_xml["verified_live"])
        self.assertIsNone(bad_xml["result"])
        self.assertTrue(bad_xml["response_received"])
        self.assertIsNotNone(bad_xml["error_type"])
        self.assertTrue(all(c.closed for c in instances))

    def test_timeout_is_clamped_and_connection_errors_do_not_raise(self):
        payload = xmlrpc.client.dumps((True,), methodresponse=True).encode("utf-8")
        seen_timeouts: list = []

        class FakeConn:
            def __init__(self, host, port, timeout=None):
                seen_timeouts.append(timeout)

            def request(self, method, path, body=None, headers=None):
                pass

            def getresponse(self):
                return _FakeResponse(200, payload)

            def close(self):
                pass

        with mock.patch.object(adapter.http.client, "HTTPConnection", FakeConn):
            clamped = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, port=1080, timeout_s=999)
        self.assertEqual(seen_timeouts, [adapter.MAX_RPC_TIMEOUT_S])
        self.assertEqual(clamped["status"], "VERIFIED_LIVE")
        self.assertEqual(clamped["timeout_s"], adapter.MAX_RPC_TIMEOUT_S)
        self.assertTrue(clamped["timeout_clamped"])

        class RefusingConn:
            def __init__(self, host, port, timeout=None):
                self.closed = False

            def request(self, method, path, body=None, headers=None):
                raise ConnectionRefusedError(10061, "Connection refused")

            def close(self):
                self.closed = True

        with mock.patch.object(adapter.http.client, "HTTPConnection", RefusingConn):
            refused = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, port=1080, timeout_s=0.1)
        self.assertEqual(refused["status"], "UNVERIFIED")
        self.assertFalse(refused["verified_live"])
        self.assertTrue(refused["network_call_attempted"])
        self.assertFalse(refused["connected"])
        self.assertEqual(refused["error_type"], "ConnectionRefusedError")

        class TimeoutConn(RefusingConn):
            def request(self, method, path, body=None, headers=None):
                raise socket.timeout("timed out")

        with mock.patch.object(adapter.http.client, "HTTPConnection", TimeoutConn):
            timed_out = adapter.call_plecs_rpc("plecs.get", ["X"], allow_network_call=True, port=1080, timeout_s=0.1)
        self.assertEqual(timed_out["status"], "UNVERIFIED")
        self.assertFalse(timed_out["verified_live"])
        self.assertTrue(timed_out["network_call_attempted"])
        self.assertIn(timed_out["error_type"], ("TimeoutError", "timeout"))

    def test_probe_live_probe_only_runs_when_allowed_enabled_and_uses_mock(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_liveflag_") as tmp:
            root = Path(tmp) / "PLECS"
            root.mkdir()
            (root / "PLECS.exe").write_bytes(b"fake exe")

            # Disabled config + allow_network_call=True: must not attempt any connection.
            fake_conn = mock.Mock(side_effect=AssertionError("network must not be used when RPC disabled"))
            with mock.patch.object(adapter.http.client, "HTTPConnection", fake_conn):
                disabled_probe = adapter.probe_plecs(
                    roots=[root],
                    rpc_config=_fake_rpc_config(state="disabled", enabled=False, port=1080),
                    model_paths=[],
                    allow_network_call=True,
                )
            fake_conn.assert_not_called()
            self.assertEqual(disabled_probe["automation"]["status"], "UNVERIFIED")
            self.assertFalse(disabled_probe["automation"]["live_rpc_probe"]["network_call_attempted"])
            self.assertIn("not attempted", disabled_probe["automation"]["live_rpc_probe"]["error"])

            # Enabled config + allow_network_call=True: mocked success marks the RPC round-trip
            # VERIFIED_LIVE, but live_simulation_executed stays False (no simulate call).
            payload = xmlrpc.client.dumps(({"ok": True},), methodresponse=True).encode("utf-8")

            class SuccessConn:
                def __init__(self, host, port, timeout=None):
                    self.host = host
                    self.port = port
                    self.timeout = timeout

                def request(self, method, path, body=None, headers=None):
                    self.body = body

                def getresponse(self):
                    return _FakeResponse(200, payload)

                def close(self):
                    pass

            with mock.patch.object(adapter.http.client, "HTTPConnection", SuccessConn):
                live_probe = adapter.probe_plecs(
                    roots=[root],
                    rpc_config=_fake_rpc_config(),
                    model_paths=[],
                    allow_network_call=True,
                    rpc_timeout_s=0.5,
                )
            auto = live_probe["automation"]
            self.assertEqual(auto["status"], "VERIFIED_LIVE")
            self.assertTrue(auto["verified_live"])
            self.assertFalse(auto["live_simulation_executed"])
            self.assertFalse(live_probe["live_simulation_executed"])
            self.assertTrue(auto["network_call_permitted_in_this_probe"])
            rpc_probe = auto["live_rpc_probe"]
            self.assertEqual(rpc_probe["status"], "VERIFIED_LIVE")
            self.assertTrue(rpc_probe["called"])
            self.assertTrue(rpc_probe["network_call_attempted"])
            self.assertEqual(rpc_probe["method"], "plecs.get")
            self.assertEqual(rpc_probe["result"], {"ok": True})
            self.assertEqual(rpc_probe["timeout_s"], 0.5)

            # Enabled config + allow_network_call=True + refused connection: UNVERIFIED.
            class RefusingConn:
                def __init__(self, host, port, timeout=None):
                    self.closed = False

                def request(self, method, path, body=None, headers=None):
                    raise ConnectionRefusedError(10061, "Connection refused")

                def close(self):
                    self.closed = True

            with mock.patch.object(adapter.http.client, "HTTPConnection", RefusingConn):
                refused_probe = adapter.probe_plecs(
                    roots=[root],
                    rpc_config=_fake_rpc_config(),
                    model_paths=[],
                    allow_network_call=True,
                )
            auto_refused = refused_probe["automation"]
            self.assertEqual(auto_refused["status"], "UNVERIFIED")
            self.assertFalse(auto_refused["verified_live"])
            self.assertFalse(auto_refused["live_simulation_executed"])
            self.assertTrue(auto_refused["live_rpc_probe"]["network_call_attempted"])
            self.assertEqual(auto_refused["live_rpc_probe"]["error_type"], "ConnectionRefusedError")


class TestPlecsHeaderInspection(unittest.TestCase):
    def test_inspect_sample_header_readonly(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_header_") as tmp:
            model = Path(tmp) / "Sample.plecs"
            raw = SAMPLE_MODEL.encode("utf-8")
            model.write_bytes(raw)
            info = adapter.inspect_plecs_header(model)
            self.assertEqual(model.read_bytes(), raw)
            self.assertTrue(info["exists"])
            self.assertEqual(info["size_bytes"], len(raw))
            self.assertEqual(info["model_hash_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertFalse(info["executed"])
            self.assertTrue(info["read_only"])
            self.assertFalse(info["file_modified"])
            self.assertTrue(info["parsed"])
            self.assertTrue(info["is_native_plecs_text"])
            self.assertEqual(info["Name"], "SAMPLE_LLC")
            self.assertEqual(info["Version"], "4.7")
            self.assertEqual(info["CircuitModel"], "ContStateSpace")
            self.assertEqual(info["StartTime"], "0.0")
            self.assertEqual(info["TimeSpan"], "0.001")
            self.assertEqual(info["Timeout"], "")
            self.assertEqual(info["Solver"], "radau")
            self.assertEqual(info["MaxStep"], "2.0e-7")
            self.assertEqual(info["InitStep"], "1")
            self.assertEqual(info["FixedStep"], "1e-3")
            self.assertEqual(info["missing_legacy_keys"], [])
            # Non-legacy top-level keys are captured; nested Terminal fields are not.
            self.assertEqual(info["header_fields"]["Refine"], "1")
            self.assertIn("InitializationCommands", info["header_fields"])
            self.assertNotIn("Index", info["header_fields"])
            self.assertNotIn("Type", info["header_fields"])

    def test_missing_non_plecs_and_bom_parse(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_header_edge_") as tmp:
            missing = Path(tmp) / "missing.plecs"
            missing_info = adapter.inspect_plecs_header(missing)
            self.assertFalse(missing_info["exists"])
            self.assertFalse(missing_info["executed"])
            self.assertFalse(missing_info["parsed"])
            self.assertEqual(missing_info["error"], "file_not_found")
            self.assertEqual(missing_info["model_hash_sha256"] if "model_hash_sha256" in missing_info else None, None)

            plain = Path(tmp) / "plain.txt"
            plain.write_text("not a PLECS model\n", encoding="utf-8")
            plain_info = adapter.inspect_plecs_header(plain)
            self.assertTrue(plain_info["exists"])
            self.assertFalse(plain_info["executed"])
            self.assertFalse(plain_info["parsed"])
            self.assertFalse(plain_info["is_native_plecs_text"])
            self.assertEqual(plain_info["header_fields"], {})

            bom_model = Path(tmp) / "bom.plecs"
            bom_model.write_text("\ufeff" + SAMPLE_MODEL, encoding="utf-8")
            bom_info = adapter.inspect_plecs_header(bom_model)
            self.assertTrue(bom_info["parsed"])
            self.assertTrue(bom_info["is_native_plecs_text"])
            self.assertEqual(bom_info["Name"], "SAMPLE_LLC")

            parsed_empty = adapter.parse_plecs_header_text("")
            self.assertFalse(parsed_empty["is_native_plecs_text"])
            self.assertEqual(parsed_empty["header_fields"], {})

    def test_existing_sibling_model_header_if_present_is_readonly(self):
        sibling = adapter._default_sibling_model_path()
        if not sibling.is_file():
            self.skipTest("sibling LLC16K.plecs not present in this environment")
        before = sibling.read_bytes()
        info = adapter.inspect_plecs_header(sibling)
        after = sibling.read_bytes()
        self.assertEqual(before, after)
        self.assertTrue(info["exists"])
        self.assertTrue(info["parsed"])
        self.assertTrue(info["is_native_plecs_text"])
        self.assertFalse(info["executed"])
        self.assertTrue(info["read_only"])
        self.assertEqual(info["size_bytes"], len(before))
        self.assertEqual(info["model_hash_sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(info["header_fields"].get("Name"), "LLC16K")
        self.assertEqual(info["header_fields"].get("Version"), "4.7")
        self.assertEqual(info["header_fields"].get("Solver"), "radau")
        self.assertEqual(info["header_fields"].get("TimeSpan"), "0.475")
        self.assertEqual(info["header_fields"].get("MaxStep"), "2.0e-7")


if __name__ == "__main__":
    unittest.main()
