"""Offline tests for the Studio V1 read-only environment scanner.

These tests exercise the real, read-only probe on the repository (local git,
tasklist/ps, TCP connect_ex, kicad-cli version) and mocked branches for missing
dependencies, low/unknown memory, missing solvers and collector exceptions.
No solver (AEDT/FEMM/PLECS) is launched, no PLECS XML-RPC payload is sent and
no repository file is written by the scanner.  Hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio import environment  # noqa: E402

ALL_DEPENDENCY_KEYS = (
    "numpy",
    "scipy",
    "pandas",
    "matplotlib",
    "pydantic",
    "jsonschema",
    "pymupdf",
    "requests",
)
OPTIONAL_DEPENDENCY_KEYS = ("sklearn", "xgboost", "lightgbm", "docx", "openpyxl", "reportlab")


def _stub_collector(data=None, checks=None, diagnostics=None):
    def collector(*args, **kwargs):
        return dict(data or {}), list(checks or []), list(diagnostics or [])

    return collector


def _check_by_name(env, name):
    for item in env.get("checks", []):
        if item.get("name") == name:
            return item
    raise AssertionError(f"check not found: {name}")


def _mock_dep(spec, *, imported=True, version="9.9.9", installed=None):
    if installed is None:
        installed = bool(imported)
    return {
        "key": spec["key"],
        "label": spec.get("label", spec["key"]),
        "distribution": spec["distributions"][0] if installed else None,
        "candidate_distributions": list(spec["distributions"]),
        "import_name": spec["import_names"][0],
        "candidate_import_names": list(spec["import_names"]),
        "version": version if imported else None,
        "installed": bool(installed),
        "importable": bool(imported),
        "required": bool(spec.get("required", False)),
        "group": spec.get("group", "optional"),
        "method": "mock",
    }


class _NoPayloadSocket:
    """Delegating socket wrapper that fails if any payload method is called."""

    instances: list["_NoPayloadSocket"] = []

    def __init__(self, real_socket_cls, *args, **kwargs):
        self.inner = real_socket_cls(*args, **kwargs)
        self.calls: list[tuple] = []
        _NoPayloadSocket.instances.append(self)

    def settimeout(self, value):
        self.calls.append(("settimeout", value))
        return self.inner.settimeout(value)

    def connect_ex(self, address):
        self.calls.append(("connect_ex", address))
        return self.inner.connect_ex(address)

    def send(self, *args, **kwargs):
        raise AssertionError("socket.send must not be called by the environment scanner")

    def sendall(self, *args, **kwargs):
        raise AssertionError("socket.sendall must not be called by the environment scanner")

    def sendto(self, *args, **kwargs):
        raise AssertionError("socket.sendto must not be called by the environment scanner")

    def recv(self, *args, **kwargs):
        raise AssertionError("socket.recv must not be called by the environment scanner")

    def close(self):
        self.calls.append(("close",))
        return self.inner.close()


class StudioEnvironmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One real read-only scan shared by the structure / report tests.
        cls.real_env = environment.scan_environment()

    def _patch_other_collectors(self, keep: str):
        mapping = {
            "python": "_collect_python",
            "project": "_collect_project",
            "git": "_collect_git",
            "dependencies": "_collect_dependencies",
            "solvers": "_collect_solvers",
            "resources": "_collect_resources",
            "directories": "_collect_directories",
        }
        stack = contextlib.ExitStack()
        for key, attr in mapping.items():
            if key != keep:
                stack.enter_context(mock.patch.object(environment, attr, _stub_collector()))
        return stack

    # ------------------------------------------------------------------
    # Real scan
    # ------------------------------------------------------------------
    def test_real_scan_structure_status_and_json_serializable(self):
        import planarmag

        env = self.real_env
        for key in (
            "schema_version",
            "status",
            "hardware",
            "scanned_at_utc",
            "root",
            "root_exists",
            "python",
            "project",
            "git",
            "dependencies",
            "solvers",
            "resources",
            "directories",
            "v1_workspace",
            "versions",
            "checks",
            "diagnostics",
        ):
            self.assertIn(key, env)
        self.assertEqual(env["hardware"], "NOT_RELEASED")
        self.assertIn(env["status"], {"OK", "WARNINGS", "ERRORS"})
        self.assertEqual(env["schema_version"], environment.SCHEMA_VERSION)
        self.assertTrue(env["scanned_at_utc"].endswith("Z"))
        self.assertEqual(Path(env["root"]), ROOT.resolve())
        self.assertTrue(env["root_exists"])

        self.assertEqual(env["project"]["version"], planarmag.__version__)
        self.assertEqual(env["project"]["hardware"], "NOT_RELEASED")
        self.assertTrue(env["python"]["version"])
        self.assertEqual(env["python"]["executable"], sys.executable)

        git = env["git"]
        for key in ("available", "branch", "head", "head_short", "worktree_entries", "dirty", "method", "error"):
            self.assertIn(key, git)
        if git["available"]:
            self.assertIsInstance(git["worktree_entries"], int)
            self.assertGreaterEqual(git["worktree_entries"], 0)
            if git["head"]:
                self.assertEqual(len(git["head"]), 40)
                self.assertEqual(git["head_short"], git["head"][:7])
            self.assertIn(git["method"], {"git", "dotgit"})

        deps = env["dependencies"]
        for key in ALL_DEPENDENCY_KEYS:
            self.assertIn(key, deps["required"])
            entry = deps["required"][key]
            self.assertIn("importable", entry)
            self.assertIsInstance(entry["importable"], bool)
            self.assertTrue(entry["required"])
            self.assertIn(key, env["versions"])
        for key in OPTIONAL_DEPENDENCY_KEYS:
            self.assertIn(key, deps["optional"])
            self.assertIn(key, env["versions"])
        self.assertEqual(set(deps["ml"]), {"sklearn", "xgboost", "lightgbm"})
        self.assertEqual(set(deps["office"]), {"docx", "openpyxl", "reportlab"})

        solvers = env["solvers"]
        for key in ("pyaedt", "ansysedt", "femm", "plecs", "kicad", "process_probe"):
            self.assertIn(key, solvers)
        self.assertIsInstance(solvers["pyaedt"]["importable"], bool)
        self.assertIsInstance(solvers["ansysedt"]["found"], bool)
        self.assertIsInstance(solvers["ansysedt"]["running"], bool)
        self.assertIsInstance(solvers["ansysedt"]["paths"], list)
        self.assertIsInstance(solvers["femm"]["found"], bool)
        self.assertIsInstance(solvers["femm"]["pyfemm"]["importable"], bool)
        self.assertIsInstance(solvers["plecs"]["installed"], bool)
        self.assertIsInstance(solvers["plecs"]["port_1080_listening"], bool)
        self.assertEqual(solvers["plecs"]["port"]["port"], 1080)
        self.assertEqual(solvers["plecs"]["port"]["method"], "tcp_connect_ex_no_payload")
        self.assertLessEqual(solvers["plecs"]["port"]["timeout_s"], 0.5)
        self.assertIsInstance(solvers["kicad"]["found"], bool)

        resources = env["resources"]
        memory = resources["memory"]
        for key in ("available_bytes", "total_bytes", "available_gb", "total_gb", "source", "ok"):
            self.assertIn(key, memory)
        if memory["ok"] and memory["available_bytes"] is not None:
            self.assertGreater(memory["total_bytes"], 0)
            self.assertGreaterEqual(memory["available_bytes"], 0)
            self.assertAlmostEqual(memory["available_gb"], round(memory["available_bytes"] / environment.GIB, 2))
        self.assertIsInstance(resources["cpu"]["logical_cores"], int)
        self.assertGreaterEqual(resources["cpu"]["logical_cores"], 1)
        for which in ("project", "temp"):
            disk = resources["disk"][which]
            self.assertIn("free_bytes", disk)
            self.assertIn("free_gb", disk)
            if disk["ok"]:
                self.assertGreater(disk["total_bytes"], 0)
                self.assertGreaterEqual(disk["free_bytes"], 0)
                self.assertAlmostEqual(disk["free_gb"], round(disk["free_bytes"] / environment.GIB, 2))

        directories = env["directories"]
        for key in ("datasets", "artifacts", "projects", "v1_workspace", "pyproject", "readme"):
            self.assertIn(key, directories)
        ws = directories["v1_workspace"]
        self.assertEqual(env["v1_workspace"], ws)
        self.assertEqual(ws["relative"], "artifacts/v1_studio")
        self.assertIsInstance(ws["exists"], bool)
        self.assertIsInstance(ws["writable"], bool)
        self.assertEqual(ws["writable"], bool(ws["exists"] and ws["is_dir"] and os.access(ROOT / "artifacts" / "v1_studio", os.W_OK)))

        checks = env["checks"]
        self.assertGreater(len(checks), 10)
        names = [item["name"] for item in checks]
        self.assertEqual(len(names), len(set(names)))
        for item in checks:
            self.assertTrue({"name", "status", "detail", "required"}.issubset(item))
            self.assertIn(item["status"], {"PASS", "WARN", "FAIL"})
            self.assertIsInstance(item["required"], bool)
            self.assertIsInstance(item["detail"], str)
            self.assertTrue(item["detail"])
        self.assertEqual(env["status"], environment._overall_status(checks))
        counts = env["check_counts"]
        self.assertEqual(counts["total"], len(checks))
        self.assertEqual(counts["PASS"] + counts["WARN"] + counts["FAIL"], len(checks))
        self.assertIsInstance(env["diagnostics"], list)
        self.assertTrue(all(isinstance(d, str) and d for d in env["diagnostics"]))
        if env["status"] != "OK":
            self.assertTrue(env["diagnostics"])
        self.assertTrue(all(v is None or isinstance(v, str) for v in env["versions"].values()))
        self.assertEqual(env["versions"]["python"], env["python"]["version"])
        self.assertEqual(env["versions"]["planarmag"], env["project"]["version"])

        encoded = json.dumps(env, ensure_ascii=False)
        self.assertEqual(json.loads(encoded), env)

    def test_real_scan_is_read_only_no_solver_launch_no_rpc_and_no_env_leak(self):
        real_run = subprocess.run
        commands: list[list[str]] = []

        def spy_run(cmd, *args, **kwargs):
            commands.append([str(part) for part in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)])
            return real_run(cmd, *args, **kwargs)

        real_socket_cls = socket.socket
        _NoPayloadSocket.instances = []
        sentinel_env = {
            "PMDOS_TEST_SECRET_TOKEN": "sk-live-SENTINEL-TOKEN-12345",
            "HTTP_PROXY": "http://proxy.sentinel.invalid:9999",
            "HTTPS_PROXY": "http://proxy.sentinel.invalid:9999",
            "ALL_PROXY": "socks5://proxy.sentinel.invalid:1080",
        }
        with mock.patch.dict(os.environ, sentinel_env), mock.patch.object(
            environment.subprocess, "run", side_effect=spy_run
        ), mock.patch.object(environment.socket, "socket", lambda *a, **k: _NoPayloadSocket(real_socket_cls, *a, **k)):
            env = environment.scan_environment()

        self.assertTrue(commands, "expected read-only subprocess probes (git/tasklist/kicad-cli)")
        allowed_exe = {"git", "git.exe", "tasklist", "tasklist.exe", "ps", "kicad-cli", "kicad-cli.exe"}
        forbidden_exe = {"ansysedt", "ansysedt.exe", "femm", "femm.exe", "plecs", "plecs.exe", "plecs_server.exe"}
        for cmd in commands:
            exe = os.path.basename(cmd[0]).lower()
            self.assertIn(exe, allowed_exe, f"unexpected executable in scan: {cmd}")
            self.assertNotIn(exe, forbidden_exe)
            self.assertNotIn("rpc", " ".join(cmd).lower())
            self.assertNotIn("simulate", " ".join(cmd).lower())
            if exe.startswith("kicad-cli"):
                self.assertEqual(cmd[1:], ["version"])
            if exe.startswith("git"):
                self.assertIn(cmd[1], {"-C"})
                self.assertIn(cmd[3], {"rev-parse", "status"})

        self.assertTrue(_NoPayloadSocket.instances, "expected one localhost TCP connect_ex probe")
        for sock in _NoPayloadSocket.instances:
            self.assertTrue(sock.calls)
            for call in sock.calls:
                self.assertIn(call[0], {"settimeout", "connect_ex", "close"})
                if call[0] == "settimeout":
                    self.assertLessEqual(call[1], 0.5)
                elif call[0] == "connect_ex":
                    self.assertEqual(tuple(call[1]), ("127.0.0.1", 1080))
        port = env["solvers"]["plecs"]["port"]
        self.assertEqual(port["method"], "tcp_connect_ex_no_payload")
        self.assertEqual(port["listening"], port.get("connect_ex_result") == 0)

        blob = json.dumps(env, ensure_ascii=False)
        self.assertNotIn("sk-live-SENTINEL-TOKEN-12345", blob)
        self.assertNotIn("proxy.sentinel.invalid", blob)
        self.assertNotIn("PMDOS_TEST_SECRET_TOKEN", blob)

    # ------------------------------------------------------------------
    # Dependency probing
    # ------------------------------------------------------------------
    def test_probe_dependency_does_not_import_target_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = Path(tmp) / "planarmag_env_sentinel_mod.py"
            sentinel.write_text("raise RuntimeError('module must not be imported')\n", encoding="utf-8")
            sys.path.insert(0, tmp)
            try:
                entry = environment._probe_dependency(
                    {
                        "key": "sentinel",
                        "label": "sentinel",
                        "import_names": ("planarmag_env_sentinel_mod",),
                        "distributions": ("definitely-not-an-installed-dist-xyz",),
                        "required": False,
                        "group": "test",
                    }
                )
            finally:
                sys.path.remove(tmp)
                sys.modules.pop("planarmag_env_sentinel_mod", None)
        self.assertTrue(entry["importable"])
        self.assertTrue(entry["installed"])
        self.assertIsNone(entry["version"])
        self.assertNotIn("planarmag_env_sentinel_mod", sys.modules)

    def test_missing_required_dependency_errors_with_hint(self):
        real_probe = environment._probe_dependency

        def fake_probe(spec):
            entry = real_probe(spec)
            if spec["key"] == "numpy":
                entry.update({"installed": False, "importable": False, "version": None, "distribution": None})
            return entry

        with self._patch_other_collectors("dependencies"), mock.patch.object(
            environment, "_probe_dependency", side_effect=fake_probe
        ):
            env = environment.scan_environment()
        self.assertEqual(env["status"], "ERRORS")
        check = _check_by_name(env, "dep_numpy")
        self.assertEqual(check["status"], "FAIL")
        self.assertTrue(check["required"])
        self.assertIn("numpy", check["detail"].lower())
        self.assertTrue(any("pip install numpy" in item for item in env["diagnostics"]))
        self.assertGreaterEqual(env["check_counts"]["FAIL"], 1)
        json.dumps(env, ensure_ascii=False)

    def test_missing_optional_dependency_warns_with_hint(self):
        def fake_probe(spec):
            if spec["key"] == "xgboost":
                return _mock_dep(spec, imported=False, installed=False)
            return _mock_dep(spec, imported=True)

        with self._patch_other_collectors("dependencies"), mock.patch.object(
            environment, "_probe_dependency", side_effect=fake_probe
        ):
            env = environment.scan_environment()
        self.assertEqual(env["status"], "WARNINGS")
        check = _check_by_name(env, "opt_xgboost")
        self.assertEqual(check["status"], "WARN")
        self.assertFalse(check["required"])
        self.assertTrue(any("xgboost" in item and "pip install xgboost" in item for item in env["diagnostics"]))
        self.assertTrue(_check_by_name(env, "dep_numpy")["status"] == "PASS")
        self.assertEqual(env["check_counts"]["FAIL"], 0)

    def test_pydantic_v1_is_rejected_as_required_failure(self):
        def fake_probe(spec):
            if spec["key"] == "pydantic":
                return _mock_dep(spec, imported=True, version="1.10.14")
            return _mock_dep(spec, imported=True)

        with self._patch_other_collectors("dependencies"), mock.patch.object(
            environment, "_probe_dependency", side_effect=fake_probe
        ):
            env = environment.scan_environment()
        self.assertEqual(env["status"], "ERRORS")
        check = _check_by_name(env, "dep_pydantic")
        self.assertEqual(check["status"], "FAIL")
        self.assertTrue(check["required"])
        self.assertIn("pydantic>=2", " ".join(env["diagnostics"]))

    # ------------------------------------------------------------------
    # Memory / resources
    # ------------------------------------------------------------------
    def test_memory_fallback_order_and_failure_do_not_crash(self):
        fake_os = environment._memory_payload(6 * environment.GIB, 16 * environment.GIB, "mock_os")
        with mock.patch.object(environment, "_memory_from_psutil", return_value=None), mock.patch.object(
            environment, "_memory_from_os", return_value=fake_os
        ):
            info = environment._memory_info()
        self.assertEqual(info["source"], "mock_os")
        self.assertTrue(info["ok"])
        self.assertEqual(info["available_gb"], 6.0)
        self.assertIn("fallback_reason", info)

        with mock.patch.object(environment, "_memory_from_psutil", return_value=None), mock.patch.object(
            environment, "_memory_from_os", side_effect=OSError("no memory api")
        ):
            failed = environment._memory_info()
            data, checks, diagnostics = environment._collect_resources(ROOT)
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["source"], "unavailable")
        self.assertIsNone(failed["available_bytes"])
        self.assertIn("OSError", failed["error"])
        mem_check = next(item for item in checks if item["name"] == "memory_available")
        self.assertEqual(mem_check["status"], "WARN")
        self.assertFalse(mem_check["required"])
        self.assertTrue(any("物理内存" in item for item in diagnostics))
        self.assertFalse(data["memory"]["ok"])

        if os.name == "nt":
            win = environment._memory_from_windows()
            self.assertEqual(win["source"], "ctypes_GlobalMemoryStatusEx")
            self.assertTrue(win["ok"])
            self.assertGreater(win["total_bytes"], 0)
            self.assertGreaterEqual(win["available_bytes"], 0)

    def test_low_memory_warns_and_healthy_memory_passes(self):
        low = environment._memory_payload(256 * 1024 * 1024, 16 * environment.GIB, "mock")
        with mock.patch.object(environment, "_memory_info", return_value=low):
            data, checks, diagnostics = environment._collect_resources(ROOT)
        mem_check = next(item for item in checks if item["name"] == "memory_available")
        self.assertEqual(mem_check["status"], "WARN")
        self.assertFalse(mem_check["required"])
        self.assertIn("0.25", mem_check["detail"])
        self.assertTrue(any("内存" in item and "5.0" in item for item in diagnostics))
        self.assertEqual(data["memory"]["available_gb"], 0.25)

        with self._patch_other_collectors("resources"), mock.patch.object(environment, "_memory_info", return_value=low):
            env = environment.scan_environment()
        self.assertEqual(env["status"], "WARNINGS")
        self.assertEqual(_check_by_name(env, "memory_available")["status"], "WARN")
        self.assertEqual(env["check_counts"]["FAIL"], 0)

        healthy = environment._memory_payload(8 * environment.GIB, 16 * environment.GIB, "mock")
        with mock.patch.object(environment, "_memory_info", return_value=healthy):
            _, healthy_checks, _ = environment._collect_resources(ROOT)
        healthy_check = next(item for item in healthy_checks if item["name"] == "memory_available")
        self.assertEqual(healthy_check["status"], "PASS")
        self.assertFalse(healthy_check["required"])

    # ------------------------------------------------------------------
    # Solvers
    # ------------------------------------------------------------------
    def _missing_solver_mocks(self, stack: contextlib.ExitStack):
        stack.enter_context(
            mock.patch.object(
                environment,
                "_probe_pyaedt",
                return_value={
                    "version": None,
                    "distribution": None,
                    "distributions": {},
                    "installed": False,
                    "importable": False,
                    "import_name": None,
                    "core_importable": False,
                    "legacy_importable": False,
                    "method": "mock",
                },
            )
        )
        stack.enter_context(mock.patch.object(environment, "_find_ansysedt", return_value=[]))
        stack.enter_context(
            mock.patch.object(environment, "_find_femm", return_value={"found": False, "paths": [], "path": None})
        )
        stack.enter_context(
            mock.patch.object(
                environment,
                "_find_plecs",
                return_value={"found": False, "roots_checked": [], "executables": [], "path": None},
            )
        )
        stack.enter_context(
            mock.patch.object(environment, "_find_kicad_cli", return_value={"found": False, "paths": [], "path": None})
        )
        stack.enter_context(
            mock.patch.object(environment, "_pe_version_strings", return_value={})
        )
        stack.enter_context(
            mock.patch.object(
                environment,
                "_list_processes",
                return_value={"available": True, "platform": "mock", "processes": {}, "error": None},
            )
        )
        stack.enter_context(
            mock.patch.object(
                environment,
                "_probe_tcp_port",
                return_value={
                    "host": "127.0.0.1",
                    "port": 1080,
                    "listening": False,
                    "timeout_s": 0.25,
                    "method": "mock",
                    "error": None,
                },
            )
        )
        stack.enter_context(
            mock.patch.object(
                environment,
                "_probe_dependency",
                side_effect=lambda spec: _mock_dep(spec, imported=False, installed=False),
            )
        )

    def test_missing_solvers_warn_with_installation_hints(self):
        with contextlib.ExitStack() as stack:
            self._missing_solver_mocks(stack)
            data, checks, diagnostics = environment._collect_solvers()
        by_name = {item["name"]: item for item in checks}
        for name in (
            "solver_pyaedt",
            "solver_ansysedt",
            "solver_pyfemm",
            "solver_femm",
            "solver_plecs_install",
            "solver_plecs_port_1080",
            "solver_kicad_cli",
        ):
            self.assertIn(name, by_name)
            self.assertEqual(by_name[name]["status"], "WARN")
            self.assertFalse(by_name[name]["required"])
        self.assertFalse(any(item["status"] == "FAIL" for item in checks))
        self.assertEqual(by_name["process_list_readable"]["status"], "PASS")
        self.assertFalse(data["pyaedt"]["importable"])
        self.assertFalse(data["ansysedt"]["found"])
        self.assertFalse(data["femm"]["found"])
        self.assertFalse(data["plecs"]["installed"])
        self.assertFalse(data["plecs"]["port_1080_listening"])
        self.assertFalse(data["kicad"]["found"])

        hints = "\n".join(diagnostics)
        for token in ("PyAEDT", "pip install pyaedt", "ansysedt.exe", "pyfemm", "femm.exe", "PLECS", "端口 1080", "kicad-cli"):
            self.assertIn(token, hints)

        with contextlib.ExitStack() as stack:
            self._missing_solver_mocks(stack)
            stack.enter_context(self._patch_other_collectors("solvers"))
            env = environment.scan_environment()
        self.assertEqual(env["status"], "WARNINGS")
        self.assertEqual(env["check_counts"]["FAIL"], 0)
        self.assertTrue(all(not item["required"] for item in env["checks"]))

    def test_solvers_report_running_processes_and_listening_port(self):
        processes = {
            "ansysedt.exe": [{"pid": 111, "name": "ansysedt.exe", "memory": "1 K"}],
            "femm.exe": [{"pid": 333, "name": "femm.exe", "memory": "2 K"}],
            "plecs.exe": [
                {"pid": 222, "name": "PLECS.exe", "memory": "3 K"},
                {"pid": 223, "name": "PLECS.exe", "memory": "4 K"},
            ],
        }
        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_probe_pyaedt",
                    return_value={
                        "version": "1.9.0",
                        "distribution": "pyaedt",
                        "distributions": {"pyaedt": "1.9.0"},
                        "installed": True,
                        "importable": True,
                        "import_name": "ansys.aedt.core",
                        "core_importable": True,
                        "legacy_importable": False,
                        "method": "mock",
                    },
                )
            )
            stack.enter_context(mock.patch.object(environment, "_find_ansysedt", return_value=[r"C:\fake\ansysedt.exe"]))
            stack.enter_context(
                mock.patch.object(environment, "_find_femm", return_value={"found": True, "paths": [r"C:\fake\femm.exe"], "path": r"C:\fake\femm.exe"})
            )
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_find_plecs",
                    return_value={
                        "found": True,
                        "roots_checked": [r"C:\fake\plecs"],
                        "executables": [r"C:\fake\PLECS.exe"],
                        "path": r"C:\fake\PLECS.exe",
                    },
                )
            )
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_find_kicad_cli",
                    return_value={"found": True, "paths": [r"C:\fake\kicad-cli.exe"], "path": r"C:\fake\kicad-cli.exe"},
                )
            )
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_pe_version_strings",
                    return_value={"file_version": "1.0", "product_version": "1.0"},
                )
            )
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_kicad_cli_version",
                    return_value={"version": "10.0.3", "returncode": 0, "output": "10.0.3", "error": None},
                )
            )
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_list_processes",
                    return_value={"available": True, "platform": "mock", "processes": processes, "error": None},
                )
            )
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_probe_tcp_port",
                    return_value={
                        "host": "127.0.0.1",
                        "port": 1080,
                        "listening": True,
                        "timeout_s": 0.25,
                        "method": "tcp_connect_ex_no_payload",
                        "error": None,
                    },
                )
            )
            stack.enter_context(
                mock.patch.object(
                    environment,
                    "_probe_dependency",
                    side_effect=lambda spec: _mock_dep(spec, imported=True, version="0.1.4"),
                )
            )
            data, checks, diagnostics = environment._collect_solvers()

        self.assertTrue(data["ansysedt"]["running"])
        self.assertEqual([p["pid"] for p in data["ansysedt"]["processes"]], [111])
        self.assertTrue(data["femm"]["running"])
        self.assertEqual([p["pid"] for p in data["femm"]["processes"]], [333])
        self.assertTrue(data["plecs"]["running"])
        self.assertEqual([p["pid"] for p in data["plecs"]["processes"]], [222, 223])
        self.assertTrue(data["plecs"]["port_1080_listening"])
        self.assertTrue(data["kicad"]["found"])
        self.assertEqual(data["kicad"]["version"], "10.0.3")
        self.assertTrue(all(item["status"] == "PASS" for item in checks))
        self.assertTrue(all(not item["required"] for item in checks))
        text = "\n".join(diagnostics)
        self.assertIn("PID 111", text)
        self.assertIn("只读", text)
        self.assertIn("不发送 RPC", text)

    def test_tcp_port_probe_uses_connect_ex_only_and_short_timeout(self):
        class FakeSocket:
            def __init__(self, result=0, fail_connect=False):
                self.result = result
                self.fail_connect = fail_connect
                self.calls = []

            def settimeout(self, value):
                self.calls.append(("settimeout", value))

            def connect_ex(self, address):
                self.calls.append(("connect_ex", address))
                if self.fail_connect:
                    raise OSError("connect failed")
                return self.result

            def send(self, *args, **kwargs):
                self.calls.append(("send", args))
                raise AssertionError("send must not be called")

            def sendall(self, *args, **kwargs):
                self.calls.append(("sendall", args))
                raise AssertionError("sendall must not be called")

            def recv(self, *args, **kwargs):
                self.calls.append(("recv", args))
                raise AssertionError("recv must not be called")

            def close(self):
                self.calls.append(("close",))

        open_sock = FakeSocket(result=0)
        with mock.patch.object(environment.socket, "socket", return_value=open_sock):
            info = environment._probe_tcp_port("127.0.0.1", 1080, timeout=0.2)
        self.assertTrue(info["listening"])
        self.assertIsNone(info["error"])
        self.assertEqual(info["timeout_s"], 0.2)
        self.assertEqual(
            open_sock.calls,
            [("settimeout", 0.2), ("connect_ex", ("127.0.0.1", 1080)), ("close",)],
        )

        closed_sock = FakeSocket(result=10061)
        with mock.patch.object(environment.socket, "socket", return_value=closed_sock):
            info_closed = environment._probe_tcp_port("127.0.0.1", 1080, timeout=0.25)
        self.assertFalse(info_closed["listening"])
        self.assertEqual(info_closed["connect_ex_result"], 10061)

        failing_sock = FakeSocket(fail_connect=True)
        with mock.patch.object(environment.socket, "socket", return_value=failing_sock):
            info_error = environment._probe_tcp_port("127.0.0.1", 1080, timeout=0.25)
        self.assertFalse(info_error["listening"])
        self.assertIn("OSError", info_error["error"])
        self.assertNotIn("send", [call[0] for call in failing_sock.calls])

        with mock.patch.object(environment.socket, "socket", side_effect=OSError("no socket")):
            info_init_error = environment._probe_tcp_port("127.0.0.1", 1080, timeout=0.25)
        self.assertFalse(info_init_error["listening"])
        self.assertIn("OSError", info_init_error["error"])

    # ------------------------------------------------------------------
    # Directories / workspace
    # ------------------------------------------------------------------
    def test_directories_workspace_writability_and_no_auto_create(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in ("datasets", "artifacts", "projects", "src/planarmag/studio/static", "docs/v1"):
                (root / relative).mkdir(parents=True, exist_ok=True)
            (root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (root / "README.md").write_text("# x\n", encoding="utf-8")
            (root / "artifacts" / "DELIVERY_MANIFEST.json").write_text("{}", encoding="utf-8")
            (root / "docs" / "v1" / "STUDIO_API_CONTRACT.md").write_text("# contract\n", encoding="utf-8")

            data, checks, diagnostics = environment._collect_directories(root)
            ws = data["v1_workspace"]
            self.assertFalse(ws["exists"])
            self.assertFalse(ws["writable"])
            self.assertFalse((root / "artifacts" / "v1_studio").exists(), "scanner must not create workspace")
            ws_check = next(item for item in checks if item["name"] == "workspace_v1_writable")
            self.assertEqual(ws_check["status"], "WARN")
            self.assertFalse(ws_check["required"])
            self.assertTrue(any("未创建" in item for item in diagnostics))
            for name in ("dir_datasets", "dir_artifacts", "dir_projects", "file_pyproject", "file_readme"):
                item = next(c for c in checks if c["name"] == name)
                self.assertEqual(item["status"], "PASS", name)

            (root / "artifacts" / "v1_studio").mkdir()
            data2, checks2, _ = environment._collect_directories(root)
            self.assertTrue(data2["v1_workspace"]["exists"])
            self.assertTrue(data2["v1_workspace"]["writable"])
            self.assertEqual(next(c for c in checks2 if c["name"] == "workspace_v1_writable")["status"], "PASS")

            with mock.patch.object(environment.os, "access", return_value=False):
                data3, checks3, diagnostics3 = environment._collect_directories(root)
            self.assertTrue(data3["v1_workspace"]["exists"])
            self.assertFalse(data3["v1_workspace"]["writable"])
            self.assertEqual(next(c for c in checks3 if c["name"] == "workspace_v1_writable")["status"], "WARN")
            self.assertTrue(any("不可写" in item for item in diagnostics3))

            # Full scan with a root that has none of the required directories and no workspace.
            with tempfile.TemporaryDirectory() as empty_tmp:
                empty_root = Path(empty_tmp)
                with self._patch_other_collectors("directories"):
                    env = environment.scan_environment(empty_root)
                self.assertEqual(env["root"], str(empty_root.resolve()))
                self.assertEqual(env["status"], "ERRORS")
                for name in ("dir_datasets", "dir_artifacts", "dir_projects"):
                    item = _check_by_name(env, name)
                    self.assertEqual(item["status"], "FAIL")
                    self.assertTrue(item["required"])
                self.assertFalse(_check_by_name(env, "workspace_v1_writable")["required"])
                self.assertFalse((empty_root / "artifacts" / "v1_studio").exists())
                self.assertTrue(any("缺少必需目录" in item for item in env["diagnostics"]))

    # ------------------------------------------------------------------
    # Status aggregation / exception isolation / report / CLI
    # ------------------------------------------------------------------
    def test_status_aggregation_rules(self):
        def check(name, status, required):
            return {"name": name, "status": status, "detail": "d", "required": required}

        self.assertEqual(environment._overall_status([]), "OK")
        self.assertEqual(environment._overall_status([check("a", "PASS", True)]), "OK")
        self.assertEqual(environment._overall_status([check("a", "PASS", True), check("b", "WARN", False)]), "WARNINGS")
        self.assertEqual(environment._overall_status([check("b", "FAIL", False)]), "WARNINGS")
        self.assertEqual(environment._overall_status([check("a", "FAIL", True), check("b", "WARN", False)]), "ERRORS")

    def test_collector_exception_is_isolated_into_check_and_diagnostic(self):
        with contextlib.ExitStack() as stack:
            stack.enter_context(self._patch_other_collectors("dependencies"))
            stack.enter_context(mock.patch.object(environment, "_collect_dependencies", side_effect=RuntimeError("dep boom")))
            env = environment.scan_environment()
        self.assertEqual(env["status"], "ERRORS")
        self.assertEqual(env["dependencies"], {"error": "RuntimeError: dep boom"})
        item = _check_by_name(env, "dependencies_probe")
        self.assertEqual(item["status"], "FAIL")
        self.assertTrue(item["required"])
        self.assertIn("dep boom", item["detail"])
        self.assertTrue(any("探测异常" in diag for diag in env["diagnostics"]))
        json.dumps(env, ensure_ascii=False)

        with contextlib.ExitStack() as stack:
            stack.enter_context(self._patch_other_collectors("solvers"))
            stack.enter_context(mock.patch.object(environment, "_collect_solvers", side_effect=ValueError("solver boom")))
            env_optional = environment.scan_environment()
        self.assertEqual(env_optional["status"], "WARNINGS")
        item = _check_by_name(env_optional, "solvers_probe")
        self.assertEqual(item["status"], "WARN")
        self.assertFalse(item["required"])
        self.assertEqual(env_optional["check_counts"]["FAIL"], 0)

    def test_invalid_root_argument_falls_back_with_warning(self):
        with contextlib.ExitStack() as stack:
            for attr in (
                "_collect_python",
                "_collect_project",
                "_collect_git",
                "_collect_dependencies",
                "_collect_solvers",
                "_collect_resources",
                "_collect_directories",
            ):
                stack.enter_context(mock.patch.object(environment, attr, _stub_collector()))
            env = environment.scan_environment(root=object())
        self.assertEqual(Path(env["root"]), environment.DEFAULT_ROOT.resolve())
        self.assertEqual(env["status"], "WARNINGS")
        item = _check_by_name(env, "root_argument")
        self.assertEqual(item["status"], "WARN")
        self.assertFalse(item["required"])
        self.assertTrue(any("invalid" in d.lower() or "TypeError" in d for d in env["diagnostics"]))

    def test_format_report_and_cli(self):
        env = self.real_env
        report = environment.format_report(env)
        self.assertIn("PM-DOS Studio V1 环境检查报告", report)
        self.assertIn("NOT_RELEASED", report)
        self.assertIn(env["status"], report)
        self.assertIn("检查项", report)
        self.assertIn("诊断与建议", report)
        self.assertIn("V1 工作区", report)
        self.assertIn("Git:", report)
        self.assertTrue(report.endswith("\n"))

        # format_report tolerates empty/partial mappings without crashing.
        empty_report = environment.format_report({})
        self.assertIn("NOT_RELEASED", empty_report)
        self.assertIn("UNKNOWN", empty_report)

        expected_rc = 1 if env["status"] == "ERRORS" else 0
        with mock.patch.object(environment, "scan_environment", return_value=env):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = environment.main(["--json"])
            self.assertEqual(rc, expected_rc)
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed["status"], env["status"])
            self.assertEqual(parsed["hardware"], "NOT_RELEASED")

            out_text = io.StringIO()
            with contextlib.redirect_stdout(out_text):
                rc_text = environment.main([])
            self.assertEqual(rc_text, expected_rc)
            self.assertIn("PM-DOS Studio V1 环境检查报告", out_text.getvalue())

        with mock.patch.object(environment, "scan_environment", return_value=env) as mocked_scan:
            with contextlib.redirect_stdout(io.StringIO()):
                environment.main(["--json", "--root", "some-root"])
            mocked_scan.assert_called_once_with("some-root")


if __name__ == "__main__":
    unittest.main()
