"""Offline unit tests for the Maxwell/PyAEDT adapter (NO live AEDT launch, NO solve).

These tests never start Ansys Electronics Desktop and never call ``analyze``.  Real
environment probes run only with ``deep=False`` (local import + filesystem/PE metadata)
and are validated for structure/status invariants rather than host-specific success.
"""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from planarmag.solvers.maxwell import adapter

ROOT = Path(__file__).resolve().parents[1]
SCAFFOLD = ROOT / "adapters" / "maxwell" / "maxwell_via_scaffold_UNVERIFIED.py"

CORE_KEYS = {
    "schema_version",
    "probe_timestamp_utc",
    "capability",
    "status",
    "status_legacy",
    "interface_status",
    "live_status",
    "deep",
    "live_solve_executed",
    "verified_live",
    "live_session_attempted",
    "live_session",
    "hardware_release_status",
    "python",
    "ansysedt_paths",
    "ansysedt",
    "ansys_aedt_core_importable",
    "ansys_aedt_core_version",
    "pyaedt_distribution_version",
    "has_Desktop",
    "has_Maxwell3d",
    "has_Maxwell2d",
    "maxwell_eddy_current_available",
    "eddy_current_api",
    "summary",
}


def _not_importable_core() -> dict:
    return {
        "importable": False,
        "module": None,
        "version": None,
        "module_file": None,
        "error": "ModuleNotFoundError(\"No module named 'ansys.aedt.core'\")",
        "pyaedt_distribution_version": None,
        "ansys_aedt_core_distribution_version": None,
        "pyaedt_module_importable": False,
    }


def _fake_core_info() -> dict:
    fake_module = SimpleNamespace(Maxwell3d=object, Desktop=object, Maxwell2d=object, __version__="1.9.0")
    return {
        "importable": True,
        "module": fake_module,
        "version": "1.9.0",
        "module_file": "<fake>/ansys/aedt/core/__init__.py",
        "error": None,
        "pyaedt_distribution_version": "1.9.0",
        "ansys_aedt_core_distribution_version": None,
        "pyaedt_module_importable": False,
    }


def _fake_available_api() -> dict:
    return {
        "available": True,
        "sweep_api_available": True,
        "core_version": "1.9.0",
        "api_baseline": adapter.API_BASELINE,
        "api_checked_dynamically": True,
        "classes": {"Maxwell3d": True, "Desktop": True, "Maxwell2d": True},
        "support_classes": {"Modeler3D": True, "SetupMaxwell": True},
        "signatures": {},
        "support_signatures": {},
        "setup_template": {"ok": True, "missing_keys": []},
        "sweep_signature": {"ok": True},
        "missing": [],
        "reason": "ok",
        "solve_executed": False,
    }


class FakeModeler:
    def __init__(self, calls: list):
        self.calls = calls

    def create_box(self, **kwargs):
        self.calls.append(("m3d.modeler.create_box", kwargs))
        return SimpleNamespace(name=kwargs["name"])

    def create_region(self, **kwargs):
        self.calls.append(("m3d.modeler.create_region", kwargs))
        return SimpleNamespace(name=kwargs["name"])


class FakeSetup:
    def __init__(self, calls: list):
        self.calls = calls

    def add_eddy_current_sweep(self, **kwargs):
        self.calls.append(("setup.add_eddy_current_sweep", kwargs))
        return True


class FakeMaxwell3d:
    calls: list = []

    def __init__(self, **kwargs):
        self.calls = type(self).calls
        self.calls.append(("ansys.aedt.core.Maxwell3d", kwargs))
        self.modeler = FakeModeler(self.calls)

    def assign_winding(self, **kwargs):
        self.calls.append(("m3d.assign_winding", kwargs))
        return SimpleNamespace(name=kwargs["name"])

    def create_setup(self, **kwargs):
        self.calls.append(("m3d.create_setup", kwargs))
        return FakeSetup(self.calls)

    def save_project(self, **kwargs):
        self.calls.append(("m3d.save_project", kwargs))
        return True

    def release_desktop(self, **kwargs):
        self.calls.append(("m3d.release_desktop", kwargs))
        return True

    def analyze(self, **kwargs):  # must never be called by build_eddy_current_model
        raise AssertionError("analyze() must not be called by model build")


class TestProbeOffline(unittest.TestCase):
    def test_probe_structure_and_invariants_on_this_host(self):
        with mock.patch.object(adapter, "_run_live_desktop_probe", side_effect=AssertionError("deep probe launched")):
            probe = adapter.probe_maxwell(deep=False)
        self.assertTrue(CORE_KEYS.issubset(probe.keys()), CORE_KEYS - set(probe.keys()))
        self.assertEqual(probe["schema_version"], "maxwell_probe_v012")
        self.assertEqual(probe["capability"], "M08_Maxwell3D")
        self.assertEqual(probe["hardware_release_status"], "NOT_RELEASED")
        self.assertIn(probe["status"], {"INTERFACE_AVAILABLE", "BLOCKED"})
        self.assertFalse(probe["deep"])
        self.assertFalse(probe["live_solve_executed"])
        self.assertFalse(probe["verified_live"])
        self.assertFalse(probe["live_session_attempted"])
        self.assertIsNone(probe["live_session"])
        self.assertEqual(probe["live_status"], "NOT_EXECUTED")
        self.assertIsInstance(probe["ansysedt_paths"], list)
        self.assertIsInstance(probe["python"]["executable"], str)
        self.assertTrue(probe["python"]["executable"])
        self.assertIsInstance(probe["eddy_current_api"], dict)
        self.assertIn("available", probe["eddy_current_api"])
        if probe["status"] == "INTERFACE_AVAILABLE":
            self.assertEqual(probe["interface_status"], "INTERFACE_AVAILABLE")
            self.assertEqual(probe["status_legacy"], "INTERFACE_AVAILABLE_NOT_EXECUTED")
            self.assertTrue(probe["maxwell_eddy_current_available"])
            self.assertTrue(probe["ansysedt_paths"])
            self.assertIsNotNone(probe["ansysedt"])
        else:
            self.assertEqual(probe["interface_status"], "BLOCKED")
            self.assertEqual(probe["status_legacy"], "BLOCKED")
            self.assertFalse(probe["maxwell_eddy_current_available"])
        # Must be JSON-serializable (no module objects leaked into probe payload)
        json.dumps(probe)

    def test_probe_without_pyaedt_is_blocked(self):
        with mock.patch.object(adapter, "_import_aedt_core", return_value=_not_importable_core()), mock.patch.object(
            adapter, "_find_ansysedt", return_value=[r"D:\Fake\ansysedt.exe"]
        ), mock.patch.object(adapter, "_file_version_info", return_value={"file_version": "2026.1.0.1", "product_version": "2026.1.0.0"}):
            probe = adapter.probe_maxwell(deep=False)
            legacy = adapter.probe_maxwell_environment()
        self.assertEqual(probe["status"], "BLOCKED")
        self.assertEqual(probe["status_legacy"], "BLOCKED")
        self.assertEqual(probe["interface_status"], "BLOCKED")
        self.assertFalse(probe["ansys_aedt_core_importable"])
        self.assertFalse(probe["maxwell_eddy_current_available"])
        self.assertFalse(probe["has_Maxwell3d"])
        self.assertFalse(probe["has_Desktop"])
        self.assertIn("not importable", probe["summary"])
        self.assertEqual(legacy["status"], "BLOCKED")
        self.assertEqual(legacy["canonical_status"], "BLOCKED")
        self.assertFalse(legacy["live_solve_executed"])
        self.assertFalse(legacy["verified_live"])

    def test_probe_without_ansysedt_is_blocked_even_if_pyaedt_imports(self):
        with mock.patch.object(adapter, "_find_ansysedt", return_value=[]), mock.patch.object(
            adapter, "_import_aedt_core", return_value=_fake_core_info()
        ), mock.patch.object(adapter, "_evaluate_eddy_current_api", return_value=_fake_available_api()), mock.patch.object(
            adapter, "_detected_aedt_versions", return_value={"installed_versions": {}, "latest_version": None, "error": None}
        ):
            probe = adapter.probe_maxwell(deep=False)
        self.assertEqual(probe["status"], "BLOCKED")
        self.assertIn("ansysedt.exe not found", probe["summary"])
        self.assertIsNone(probe["ansysedt"])

    def test_probe_with_missing_api_is_blocked(self):
        fake_api = _fake_available_api()
        fake_api.update({"available": False, "reason": "class Maxwell3d missing", "missing": ["class Maxwell3d missing"]})
        with mock.patch.object(adapter, "_find_ansysedt", return_value=[r"D:\Fake\ansysedt.exe"]), mock.patch.object(
            adapter, "_import_aedt_core", return_value=_fake_core_info()
        ), mock.patch.object(adapter, "_evaluate_eddy_current_api", return_value=fake_api), mock.patch.object(
            adapter, "_detected_aedt_versions", return_value={"installed_versions": {}, "latest_version": None, "error": None}
        ), mock.patch.object(adapter, "_file_version_info", return_value={}):
            probe = adapter.probe_maxwell(deep=False)
        self.assertEqual(probe["status"], "BLOCKED")
        self.assertFalse(probe["maxwell_eddy_current_available"])
        self.assertIn("eddy-current API check failed", probe["summary"])

    def test_deep_probe_skipped_when_interface_unavailable(self):
        with mock.patch.object(adapter, "_import_aedt_core", return_value=_not_importable_core()), mock.patch.object(
            adapter, "_find_ansysedt", return_value=[]
        ), mock.patch.object(adapter, "_run_live_desktop_probe", side_effect=AssertionError("must not launch")):
            probe = adapter.probe_maxwell(deep=True)
        self.assertEqual(probe["status"], "BLOCKED")
        self.assertFalse(probe["live_session_attempted"])
        self.assertEqual(probe["live_status"], "NOT_EXECUTED")
        self.assertIsNone(probe["live_session"])

    def test_deep_probe_session_only_is_unverified_live_never_verified(self):
        session = {
            "attempted": True,
            "non_graphical": True,
            "session_opened": True,
            "closed_cleanly": True,
            "aedt_version_id": "2026.1",
            "aedt_process_id": 1234,
            "aedt_install_dir": "D:/FAKE/AnsysEM",
            "close_on_exit": True,
            "elapsed_s": 1.0,
            "error": None,
            "close_error": None,
        }
        with mock.patch.object(adapter, "_find_ansysedt", return_value=[r"D:\Fake\ansysedt.exe"]), mock.patch.object(
            adapter, "_file_version_info", return_value={"file_version": "2026.1.0.1", "product_version": "2026.1.0.0"}
        ), mock.patch.object(adapter, "_import_aedt_core", return_value=_fake_core_info()), mock.patch.object(
            adapter, "_evaluate_eddy_current_api", return_value=_fake_available_api()
        ), mock.patch.object(
            adapter, "_detected_aedt_versions", return_value={"installed_versions": {}, "latest_version": None, "error": None}
        ), mock.patch.object(adapter, "_run_live_desktop_probe", return_value=session) as probe_mock:
            probe = adapter.probe_maxwell(deep=True)
        probe_mock.assert_called_once_with(version="2026.1")
        self.assertEqual(probe["status"], "UNVERIFIED_LIVE")
        self.assertEqual(probe["status_legacy"], "UNVERIFIED_LIVE_SESSION_ONLY")
        self.assertEqual(probe["live_status"], "SESSION_PROBE_ONLY_NO_SOLVE")
        self.assertTrue(probe["live_session_attempted"])
        self.assertTrue(probe["live_session"]["session_opened"])
        self.assertTrue(probe["live_session"]["closed_cleanly"])
        self.assertFalse(probe["live_solve_executed"])
        self.assertFalse(probe["verified_live"])
        self.assertIn("no Maxwell result is claimed", probe["summary"])
        json.dumps(probe)

    def test_deep_probe_failed_session_keeps_interface_available(self):
        session = {
            "attempted": True,
            "non_graphical": True,
            "session_opened": False,
            "closed_cleanly": False,
            "aedt_version_id": None,
            "aedt_process_id": None,
            "aedt_install_dir": None,
            "close_on_exit": True,
            "elapsed_s": 0.5,
            "error": "RuntimeError('license checkout failed')",
            "close_error": None,
        }
        with mock.patch.object(adapter, "_find_ansysedt", return_value=[r"D:\Fake\ansysedt.exe"]), mock.patch.object(
            adapter, "_file_version_info", return_value={"file_version": "2026.1.0.1", "product_version": "2026.1.0.0"}
        ), mock.patch.object(adapter, "_import_aedt_core", return_value=_fake_core_info()), mock.patch.object(
            adapter, "_evaluate_eddy_current_api", return_value=_fake_available_api()
        ), mock.patch.object(
            adapter, "_detected_aedt_versions", return_value={"installed_versions": {}, "latest_version": None, "error": None}
        ), mock.patch.object(adapter, "_run_live_desktop_probe", return_value=session):
            probe = adapter.probe_maxwell(deep=True)
        self.assertEqual(probe["status"], "INTERFACE_AVAILABLE")
        self.assertEqual(probe["live_status"], "SESSION_PROBE_FAILED")
        self.assertFalse(probe["live_solve_executed"])
        self.assertFalse(probe["verified_live"])
        self.assertIn("Deep session probe failed", probe["summary"])

    def test_legacy_probe_environment_never_reports_solved(self):
        legacy = adapter.probe_maxwell_environment()
        self.assertIn(legacy["status"], {"INTERFACE_AVAILABLE_NOT_EXECUTED", "BLOCKED"})
        self.assertFalse(legacy["live_solve_executed"])
        self.assertFalse(legacy["verified_live"])
        self.assertIn(legacy["canonical_status"], {"INTERFACE_AVAILABLE", "BLOCKED"})
        for key in (
            "capability",
            "status",
            "live_solve_executed",
            "automation_mode",
            "ansysedt_paths",
            "ansys_aedt_core_importable",
            "ansys_aedt_core_version",
            "has_Desktop",
            "has_Maxwell3d",
            "has_Maxwell2d",
            "pyaedt_distribution_version",
            "summary",
            "existing_local_evidence",
        ):
            self.assertIn(key, legacy)

    def test_raw_vs_unverified_contract_unchanged(self):
        contract = adapter.raw_vs_unverified_contract()
        self.assertEqual(contract["module"], "M08")
        self.assertFalse(contract["live_execution_supported_in_v01"])
        self.assertIn("solver_settings", contract["mandatory_records"])


class TestStatusClassification(unittest.TestCase):
    def test_status_matrix(self):
        classify = adapter.classify_maxwell_status
        self.assertEqual(classify(interface_available=False), "BLOCKED")
        self.assertEqual(classify(interface_available=True), "INTERFACE_AVAILABLE")
        self.assertEqual(classify(interface_available=True, live_session_opened=True), "UNVERIFIED_LIVE")
        self.assertEqual(classify(interface_available=True, live_solve_completed=True), "UNVERIFIED_LIVE")
        self.assertEqual(
            classify(interface_available=True, live_solve_completed=True, postchecks_passed=True), "UNVERIFIED_LIVE"
        )
        self.assertEqual(
            classify(interface_available=True, live_session_opened=True, live_solve_completed=True, postchecks_passed=True, evidence_saved=True),
            "VERIFIED_LIVE",
        )
        self.assertEqual(classify(interface_available=False, live_session_opened=True), "UNVERIFIED_LIVE")
        # VERIFIED_LIVE requires all four conditions
        for missing in ("interface_available", "live_solve_completed", "postchecks_passed", "evidence_saved"):
            kwargs = {
                "interface_available": True,
                "live_session_opened": True,
                "live_solve_completed": True,
                "postchecks_passed": True,
                "evidence_saved": True,
            }
            kwargs[missing] = False
            self.assertNotEqual(classify(**kwargs), "VERIFIED_LIVE", missing)


class TestApiCheck(unittest.TestCase):
    def test_missing_pyaedt_reports_unavailable_without_import(self):
        with mock.patch.object(adapter, "_import_aedt_core", return_value=_not_importable_core()):
            result = adapter.check_eddy_current_api()
            available = adapter.maxwell_eddy_current_available()
        self.assertFalse(result["available"])
        self.assertFalse(result["solve_executed"])
        self.assertTrue(result["missing"])
        self.assertIn("not importable", result["reason"])
        self.assertFalse(available)

    def test_fake_module_with_missing_methods_is_unavailable(self):
        fake_module = SimpleNamespace(
            Maxwell3d=type("Maxwell3d", (), {}),
            Desktop=type("Desktop", (), {}),
            Maxwell2d=type("Maxwell2d", (), {}),
        )
        result = adapter.check_eddy_current_api(fake_module)
        self.assertFalse(result["available"])
        self.assertFalse(result["solve_executed"])
        missing_text = " ".join(result["missing"])
        self.assertIn("Maxwell3d.create_setup", missing_text)
        self.assertIn("Maxwell3d.assign_winding", missing_text)
        self.assertIn("Maxwell3d.analyze", missing_text)
        self.assertIn("maxwell2d", json.dumps(result["classes"]).lower())

    def test_installed_pyaedt_api_check_on_this_host(self):
        info = adapter._import_aedt_core()
        if not info.get("importable"):
            self.skipTest("ansys.aedt.core not importable on this host")
        result = adapter.check_eddy_current_api()
        self.assertTrue(result["api_checked_dynamically"])
        self.assertFalse(result["solve_executed"])
        self.assertEqual(result["core_version"], info.get("version"))
        self.assertTrue(result["signatures"]["Maxwell3d.assign_winding"]["ok"], result["signatures"])
        self.assertTrue(result["signatures"]["Maxwell3d.create_setup"]["ok"], result["signatures"])
        self.assertTrue(result["support_signatures"]["Modeler3D.create_box"]["ok"], result["support_signatures"])
        self.assertTrue(result["setup_template"]["ok"], result["setup_template"])
        if result["available"]:
            self.assertTrue(adapter.maxwell_eddy_current_available())
        else:
            self.skipTest(f"installed PyAEDT lacks checked API: {result['reason']}")


class TestModelConfig(unittest.TestCase):
    def test_default_config_is_valid_and_serializable(self):
        cfg = adapter.minimal_eddy_current_config()
        self.assertEqual(cfg.solution_type, "EddyCurrent")
        self.assertEqual(cfg.winding_type, "Current")
        self.assertTrue(cfg.non_graphical)
        self.assertEqual(cfg.conductor_size_m, (6.0e-3, 3.0e-3, 35.0e-6))
        data = cfg.to_dict()
        self.assertEqual(data["conductor_origin_m"], [0.0, 0.0, 0.0])
        self.assertEqual(data["conductor_size_m"], [6.0e-3, 3.0e-3, 35.0e-6])
        self.assertEqual(data["frequency_hz"], 100.0e3)
        json.dumps(data)
        self.assertEqual(adapter._hz_to_aedt_string(cfg.frequency_hz), "100kHz")
        self.assertEqual(adapter._hz_to_aedt_string(1.0e6), "1MHz")
        self.assertEqual(adapter._hz_to_aedt_string(50.0), "50Hz")

    def test_custom_config_overrides(self):
        cfg = adapter.minimal_eddy_current_config(
            project_name="p2",
            aedt_version="2026.1",
            current_a=2.5,
            frequency_hz=250.0e3,
            maximum_passes=8,
            minimum_passes=2,
            percent_error=0.5,
            sweep_enabled=True,
            sweep_start_hz=100.0e3,
            sweep_stop_hz=500.0e3,
            sweep_step_hz=100.0e3,
        )
        self.assertEqual(cfg.project_name, "p2")
        self.assertEqual(cfg.aedt_version, "2026.1")
        self.assertEqual(cfg.frequency_hz, 250.0e3)
        self.assertTrue(cfg.sweep_enabled)

    def test_unknown_config_key_raises_type_error(self):
        with self.assertRaises(TypeError):
            adapter.minimal_eddy_current_config(not_a_real_field=1)

    def test_config_validation_rejects_bad_parameters(self):
        bad_cases = [
            {"solution_type": "Magnetostatic"},
            {"solution_type": "EddyCurrent "},
            {"project_name": ""},
            {"design_name": "   "},
            {"aedt_version": "v261"},
            {"conductor_name": "Region"},
            {"conductor_material": ""},
            {"winding_type": "Voltage"},
            {"winding_name": ""},
            {"setup_name": ""},
            {"conductor_origin_m": (0.0, 0.0)},
            {"conductor_origin_m": (0.0, 0.0, float("nan"))},
            {"conductor_size_m": (6.0e-3, 0.0, 35.0e-6)},
            {"conductor_size_m": (6.0e-3, -1.0, 35.0e-6)},
            {"conductor_size_m": (6.0e-3, 3.0e-3, float("inf"))},
            {"region_padding_percent": 0.0},
            {"region_padding_percent": -5.0},
            {"region_padding_percent": float("nan")},
            {"current_a": 0.0},
            {"current_a": float("nan")},
            {"current_a": True},
            {"frequency_hz": 0.0},
            {"frequency_hz": -1.0e3},
            {"frequency_hz": float("nan")},
            {"frequency_hz": "100kHz"},
            {"maximum_passes": 0},
            {"maximum_passes": 3.5},
            {"maximum_passes": True},
            {"minimum_passes": 0},
            {"minimum_passes": 13, "maximum_passes": 12},
            {"percent_error": 0.0},
            {"percent_error": -1.0},
            {"percent_error": 51.0},
            {"percent_error": float("nan")},
            {"sweep_enabled": True},
            {"sweep_enabled": True, "sweep_start_hz": 200.0e3, "sweep_stop_hz": 100.0e3, "sweep_step_hz": 10.0e3},
            {"sweep_enabled": True, "sweep_start_hz": 100.0e3, "sweep_stop_hz": 100.0e3, "sweep_step_hz": 10.0e3},
            {"sweep_enabled": True, "sweep_start_hz": 100.0e3, "sweep_stop_hz": 200.0e3, "sweep_step_hz": 0.0},
            {"sweep_enabled": True, "sweep_start_hz": 100.0e3, "sweep_stop_hz": 200.0e3, "sweep_step_hz": 500.0e3},
            {"sweep_enabled": True, "sweep_start_hz": -100.0, "sweep_stop_hz": 200.0, "sweep_step_hz": 10.0},
            {"sweep_enabled": True, "sweep_start_hz": 100.0, "sweep_stop_hz": float("nan"), "sweep_step_hz": 10.0},
            {"sweep_enabled": "yes"},
            {"sweep_enabled": False, "sweep_start_hz": float("nan")},
            {"non_graphical": False},
            {"model_scope": ""},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    adapter.EddyCurrentModelConfig(**kwargs)

    def test_valid_sweep_ranges_accepted(self):
        cfg = adapter.minimal_eddy_current_config(
            sweep_enabled=True, sweep_start_hz=100.0e3, sweep_stop_hz=1.0e6, sweep_step_hz=100.0e3
        )
        self.assertEqual(cfg.sweep_stop_hz, 1.0e6)
        # step equal to span is allowed (two points)
        cfg2 = adapter.minimal_eddy_current_config(
            sweep_enabled=True, sweep_start_hz=100.0, sweep_stop_hz=200.0, sweep_step_hz=100.0
        )
        self.assertEqual(cfg2.sweep_step_hz, 100.0)


class TestApiPlan(unittest.TestCase):
    def test_plan_is_config_only_and_never_claims_solve(self):
        cfg = adapter.minimal_eddy_current_config()
        with tempfile.TemporaryDirectory() as tmp:
            plan = adapter.eddy_current_api_plan(cfg, project_dir=tmp)
            expected_file = str(Path(tmp) / f"{cfg.project_name}.aedt")
        self.assertTrue(plan["unverified_scaffold"])
        self.assertFalse(plan["executed"])
        self.assertFalse(plan["is_solver_result"])
        self.assertEqual(plan["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(plan["project_file"], expected_file)
        self.assertEqual(plan["config"]["frequency_hz"], 100.0e3)
        targets = [c["target"] for c in plan["model_build_calls"]]
        self.assertEqual(
            targets,
            [
                "ansys.aedt.core.Maxwell3d",
                "m3d.modeler.create_box",
                "m3d.modeler.create_region",
                "m3d.assign_winding",
                "m3d.create_setup",
                "m3d.save_project",
                "m3d.release_desktop",
            ],
        )
        self.assertNotIn("m3d.analyze", targets)
        init_kwargs = plan["model_build_calls"][0]["kwargs"]
        self.assertEqual(init_kwargs["solution_type"], "EddyCurrent")
        self.assertTrue(init_kwargs["non_graphical"])
        box_kwargs = plan["model_build_calls"][1]["kwargs"]
        self.assertEqual(box_kwargs["origin"], [0.0, 0.0, 0.0])
        self.assertEqual(box_kwargs["sizes"], [6.0e-3, 3.0e-3, 35.0e-6])
        setup_kwargs = plan["model_build_calls"][4]["kwargs"]
        self.assertEqual(setup_kwargs["setup_type"], "EddyCurrent")
        self.assertEqual(setup_kwargs["Frequency"], "100kHz")
        self.assertEqual(setup_kwargs["MaximumPasses"], 12)
        self.assertEqual(setup_kwargs["MinimumPasses"], 1)
        self.assertEqual(setup_kwargs["PercentError"], 1.0)
        winding_kwargs = plan["model_build_calls"][3]["kwargs"]
        self.assertEqual(winding_kwargs["assignment"], ["copper_coupon"])
        self.assertTrue(winding_kwargs["is_solid"])
        self.assertIsNone(plan["sweep_call"])
        solve_call = plan["solve_call"]
        self.assertEqual(solve_call["target"], "m3d.analyze")
        self.assertFalse(solve_call["executed"])
        self.assertTrue(solve_call["requires_explicit_live_opt_in"])
        self.assertTrue(plan["post_checks_required_for_verified_live"])
        json.dumps(plan)

    def test_plan_sweep_and_placeholder_project_file(self):
        cfg = adapter.minimal_eddy_current_config(
            sweep_enabled=True, sweep_start_hz=100.0e3, sweep_stop_hz=500.0e3, sweep_step_hz=100.0e3
        )
        plan = adapter.eddy_current_api_plan(cfg)
        self.assertEqual(plan["project_file"], f"<project_dir>/{cfg.project_name}.aedt")
        sweep = plan["sweep_call"]
        self.assertIsNotNone(sweep)
        self.assertEqual(sweep["target"], "setup.add_eddy_current_sweep")
        self.assertFalse(sweep["executed"])
        self.assertEqual(sweep["kwargs"]["units"], "Hz")
        self.assertEqual(sweep["kwargs"]["start_frequency"], 100.0e3)
        self.assertEqual(sweep["kwargs"]["stop_frequency"], 500.0e3)
        self.assertEqual(sweep["kwargs"]["step_size"], 100.0e3)
        self.assertEqual(sweep["kwargs"]["clear"], True)
        self.assertEqual(sweep["kwargs"]["save_all_fields"], True)

    def test_plan_rejects_wrong_config_type(self):
        with self.assertRaises(TypeError):
            adapter.eddy_current_api_plan({"frequency_hz": 1.0})  # type: ignore[arg-type]


class TestBuildModelContract(unittest.TestCase):
    def test_no_pyaedt_returns_blocked_and_never_solves(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_dir = Path(tmp) / "should_not_exist"
            with mock.patch.object(adapter, "_import_aedt_core", return_value=_not_importable_core()):
                result = adapter.build_eddy_current_model(adapter.minimal_eddy_current_config(), project_dir)
            self.assertFalse(project_dir.exists())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["built"])
        self.assertFalse(result["project_saved"])
        self.assertFalse(result["solve_executed"])
        self.assertFalse(result["verified_live"])
        self.assertEqual(result["calls"], [])
        self.assertIn("not importable", result["error"])
        self.assertEqual(result["hardware_release_status"], "NOT_RELEASED")

    def test_build_model_with_fake_module_never_calls_analyze(self):
        FakeMaxwell3d.calls = []
        fake_module = SimpleNamespace(Maxwell3d=FakeMaxwell3d)
        cfg = adapter.minimal_eddy_current_config()
        with tempfile.TemporaryDirectory() as tmp:
            result = adapter.build_eddy_current_model(cfg, tmp, aedt_module=fake_module)
            expected_file = str(Path(tmp) / f"{cfg.project_name}.aedt")
        self.assertEqual(result["status"], "UNVERIFIED_LIVE")
        self.assertTrue(result["built"])
        self.assertTrue(result["project_saved"])
        self.assertFalse(result["solve_executed"])
        self.assertFalse(result["verified_live"])
        self.assertEqual(result["project_file"], expected_file)
        self.assertIsNone(result["error"])
        targets = [c[0] for c in FakeMaxwell3d.calls]
        self.assertEqual(
            targets,
            [
                "ansys.aedt.core.Maxwell3d",
                "m3d.modeler.create_box",
                "m3d.modeler.create_region",
                "m3d.assign_winding",
                "m3d.create_setup",
                "m3d.save_project",
                "m3d.release_desktop",
            ],
        )
        self.assertNotIn("m3d.analyze", targets)
        self.assertEqual(FakeMaxwell3d.calls[0][1]["solution_type"], "EddyCurrent")
        self.assertTrue(FakeMaxwell3d.calls[0][1]["non_graphical"])
        self.assertEqual(FakeMaxwell3d.calls[1][1]["sizes"], [6.0e-3, 3.0e-3, 35.0e-6])
        self.assertEqual(FakeMaxwell3d.calls[4][1]["Frequency"], "100kHz")
        self.assertEqual(FakeMaxwell3d.calls[-1][1], {"close_projects": True, "close_desktop": True})
        # Result payload must not look like a solver result
        self.assertIn("no Maxwell result exists", result["note"])
        json.dumps(result)

    def test_build_model_with_fake_module_supports_sweep(self):
        FakeMaxwell3d.calls = []
        fake_module = SimpleNamespace(Maxwell3d=FakeMaxwell3d)
        cfg = adapter.minimal_eddy_current_config(
            sweep_enabled=True, sweep_start_hz=100.0e3, sweep_stop_hz=300.0e3, sweep_step_hz=100.0e3
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = adapter.build_eddy_current_model(cfg, tmp, aedt_module=fake_module)
        self.assertEqual(result["status"], "UNVERIFIED_LIVE")
        self.assertFalse(result["solve_executed"])
        targets = [c[0] for c in FakeMaxwell3d.calls]
        self.assertIn("setup.add_eddy_current_sweep", targets)
        self.assertLess(targets.index("setup.add_eddy_current_sweep"), targets.index("m3d.save_project"))
        self.assertNotIn("m3d.analyze", targets)

    def test_build_failure_reports_failed_and_releases_desktop(self):
        class FailingMaxwell3d:
            calls: list = []

            def __init__(self, **kwargs):
                FailingMaxwell3d.calls = []
                self.calls = FailingMaxwell3d.calls
                self.calls.append(("ansys.aedt.core.Maxwell3d", kwargs))
                self.modeler = self._FailingModeler(self.calls)

            class _FailingModeler:
                def __init__(self, calls):
                    self.calls = calls

                def create_box(self, **kwargs):
                    self.calls.append(("m3d.modeler.create_box", kwargs))
                    return False

                def create_region(self, **kwargs):  # pragma: no cover - not reached
                    raise AssertionError("must not continue after failed create_box")

            def save_project(self, **kwargs):  # pragma: no cover - not reached
                raise AssertionError("must not save after failed create_box")

            def release_desktop(self, **kwargs):
                self.calls.append(("m3d.release_desktop", kwargs))
                return True

            def analyze(self, **kwargs):  # pragma: no cover - never reached
                raise AssertionError("analyze must not be called")

        fake_module = SimpleNamespace(Maxwell3d=FailingMaxwell3d)
        with tempfile.TemporaryDirectory() as tmp:
            result = adapter.build_eddy_current_model(adapter.minimal_eddy_current_config(), tmp, aedt_module=fake_module)
        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result["built"])
        self.assertFalse(result["project_saved"])
        self.assertFalse(result["solve_executed"])
        self.assertFalse(result["verified_live"])
        self.assertIn("create_box", result["error"])
        targets = [c[0] for c in FailingMaxwell3d.calls]
        self.assertNotIn("m3d.save_project", targets)
        self.assertNotIn("m3d.analyze", targets)
        self.assertEqual(targets[-1], "m3d.release_desktop")


class TestScaffold(unittest.TestCase):
    def test_writer_generates_unverified_plan_only_scaffold(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "scaffold_UNVERIFIED.py"
            project_dir = Path(tmp) / "isolated_project"
            written = adapter.write_unverified_maxwell_script(out, project_dir)
            text = written.read_text(encoding="utf-8")
            self.assertEqual(written, out)
            self.assertIn("UNVERIFIED", text)
            self.assertIn("NOT_RELEASED", text)
            self.assertIn("NEVER calls analyze", text)
            self.assertIn("Prerequisites", text)
            self.assertIn("ansysedt.exe", text)
            self.assertIn("PyAEDT 1.9.0", text)
            self.assertIn("if __name__ == \"__main__\":", text)
            self.assertIn(repr(str(project_dir)), text)
            # The scaffold source itself must not invoke analyze() anywhere.
            self.assertNotIn(".analyze(", text)
            self.assertIn("from planarmag.solvers.maxwell import adapter", text)
            # --plan executes without opening AEDT and never reports a solver result.
            proc = subprocess.run(
                [sys.executable, "-B", str(written), "--plan"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("UNVERIFIED / NOT_RELEASED", proc.stdout)
            self.assertIn('"executed": false', proc.stdout)
            self.assertIn('"is_solver_result": false', proc.stdout)
            self.assertIn("Plan only: no AEDT session was started", proc.stdout)
            self.assertFalse(project_dir.exists())

    def test_committed_scaffold_default_does_not_execute_model_build(self):
        self.assertTrue(SCAFFOLD.exists())
        text = SCAFFOLD.read_text(encoding="utf-8")
        self.assertIn("UNVERIFIED", text)
        self.assertIn("NOT_RELEASED", text)
        self.assertNotIn(".analyze(", text)
        spec = importlib.util.spec_from_file_location("pmdos_maxwell_scaffold_under_test", SCAFFOLD)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        # Importing the scaffold module performs no build/solve; default main() only prints.
        buffer = io.StringIO()
        with mock.patch.object(module, "build_model", side_effect=AssertionError("build_model must not run by default")):
            with mock.patch.object(sys, "stdout", buffer):
                rc = module.main([])
        self.assertEqual(rc, 0)
        printed = buffer.getvalue()
        self.assertIn("UNVERIFIED", printed)
        self.assertIn("NOT_RELEASED", printed)
        self.assertIn("Default mode: no AEDT session was started, no model was built, no solve was executed.", printed)

    def test_committed_scaffold_default_subprocess_exits_zero_without_launch(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCAFFOLD)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("UNVERIFIED / NOT_RELEASED", proc.stdout)
        self.assertIn("Hardware: NOT_RELEASED", proc.stdout)
        self.assertIn("no AEDT session was started, no model was built, no solve was executed", proc.stdout)
        self.assertIn("live solve executed: False", proc.stdout)
        self.assertNotIn("VERIFIED_LIVE", proc.stdout.replace("UNVERIFIED_LIVE", ""))


if __name__ == "__main__":
    unittest.main()
