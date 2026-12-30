"""Offline tests for the Studio V1 Maxwell complete-transformer design layer.

All tests are read-only against the repository and write only into temporary
directories under ``D:\\Temp\\19863\\opencode``.  No AEDT / Maxwell / PyAEDT /
PLECS / RPC / network / subprocess call is made (asserted explicitly via
patches).  Hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import pathlib
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from planarmag.studio import maxwell_design as md
from planarmag.studio.maxwell_design import (
    DISK_GATE_GIB,
    HARDWARE_STATUS,
    MEMORY_GATE_FLOOR_GIB,
    MEMORY_GATE_GIB,
    MONITORED_PROCESS_NAMES,
    QUANTITY_KEYS,
    SOLVER_BY_QUANTITY,
    STAGE_IDS,
    STAGE_NAMES,
    build_pyaedt_case_spec,
    build_stage_plans,
    import_existing_maxwell_results,
    maxwell_stage_specs,
    preflight_maxwell_design,
)

ROOT = Path(__file__).resolve().parents[1]
DEMO_PATH = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
MODULE_PATH = ROOT / "src" / "planarmag" / "studio" / "maxwell_design.py"
TEST_TEMP_BASE = Path(r"D:\Temp\19863\opencode")
if not TEST_TEMP_BASE.is_dir():  # pragma: no cover - fallback for non-Windows CI
    TEST_TEMP_BASE = Path(tempfile.gettempdir())

STAGE_REQUIRED_KEYS = {
    "stage", "name", "geometry", "materials", "regions", "boundaries", "excitations",
    "ports", "terminals", "mesh_adaptive", "solver_by_quantity", "parameters",
    "extraction_targets", "preflight", "status", "executed", "input_status",
    "missing_inputs", "design_only", "hardware",
}
QUANTITY_KEYS_EXPECTED = [
    "dc_resistance_conduction_loss",
    "inductance_matrix_coupling",
    "ac_winding_loss_skin_proximity",
    "core_loss",
    "local_hotspot_thermal",
]


def demo_project() -> dict:
    return json.loads(DEMO_PATH.read_text(encoding="utf-8"))


def extension_project(layer_count: int, sequence: str, *, project_id: str, extra: dict | None = None) -> dict:
    project = demo_project()
    project["id"] = project_id
    project["name"] = project_id
    project["winding"]["layer_count"] = layer_count
    project["winding"]["layers"] = layer_count
    project["winding"]["layer_sequence"] = sequence
    project["winding"].pop("layer_currents_a", None)
    project["winding"].pop("current_direction", None)
    project["winding"]["parallel_secondary"] = max(sequence.count("S"), 1)
    for key in ("secondary_turns_total", "secondary_turns"):
        if key in project["winding"]:
            project["winding"][key] = 1
    if extra:
        for key, value in extra.items():
            if isinstance(value, dict) and isinstance(project.get(key), dict):
                project[key].update(value)
            else:
                project[key] = value
    return project


@contextlib.contextmanager
def temp_dir():
    base = TEST_TEMP_BASE
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="t12_maxwell_", dir=str(base)) as td:
        yield Path(td)


@contextlib.contextmanager
def resource_patches(*, available_gib=32.0, total_gib=64.0, free_gib=100.0, running=(), probe_ok=True, mem_error=None):
    memory = {"available_gib": available_gib, "total_gib": total_gib, "source": "unit-test", "error": mem_error}
    processes = {
        "probe_available": probe_ok,
        "source": "unit-test",
        "checked_names": list(MONITORED_PROCESS_NAMES),
        "running": list(running),
        "error": None if probe_ok else "probe unavailable",
    }
    disk = {"path": "unit-test", "free_gib": free_gib, "total_gib": 500.0}
    with mock.patch.object(md, "_probe_memory", return_value=memory), \
         mock.patch.object(md, "_probe_processes", return_value=processes), \
         mock.patch.object(md, "_probe_disk", return_value=disk):
        yield


def forbidden(*args, **kwargs):
    raise AssertionError("forbidden external call attempted")


@contextlib.contextmanager
def no_process_or_network_calls():
    patches = [
        mock.patch.object(subprocess, "Popen", forbidden),
        mock.patch.object(subprocess, "run", forbidden),
        mock.patch.object(subprocess, "call", forbidden),
        mock.patch.object(subprocess, "check_output", forbidden),
        mock.patch.object(subprocess, "check_call", forbidden),
        mock.patch.object(os, "system", forbidden),
        mock.patch.object(os, "popen", forbidden),
        mock.patch.object(socket, "socket", forbidden),
        mock.patch.object(socket, "create_connection", forbidden),
    ]
    for p in patches:
        p.start()
    try:
        yield
    finally:
        for p in reversed(patches):
            p.stop()


@contextlib.contextmanager
def forbid_solver_imports():
    """Fail if the wrapped code attempts to import ansys / pyaedt (even if already in sys.modules)."""
    import builtins

    real_import = builtins.__import__
    forbidden_roots = {"ansys", "pyaedt"}

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = str(name).split(".")[0]
        if root in forbidden_roots:
            raise AssertionError(f"forbidden solver import attempted: {name}")
        return real_import(name, globals, locals, fromlist, level)

    builtins.__import__ = guarded_import
    try:
        yield
    finally:
        builtins.__import__ = real_import


def new_forbidden_solver_modules(before: set[str], after: set[str]) -> set[str]:
    """Return only ansys*/pyaedt* modules newly added relative to ``before``.

    Pre-existing solver modules in ``sys.modules`` (for example imported by a
    previously-run test module in the same process) are intentionally ignored;
    only modules added by the code under test count.
    """
    added = set(after) - set(before)
    return {
        name for name in added
        if name == "ansys" or name.startswith("ansys.")
        or name == "pyaedt" or name.startswith("pyaedt.")
    }


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# 1. Contract, A-F fields, solver mapping, no false execution
# ---------------------------------------------------------------------------


class TestStageSpecContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = demo_project()
        cls.result = maxwell_stage_specs(cls.project)

    def test_top_level_contract(self):
        r = self.result
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "DRY_RUN_PLANNED")
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertEqual(HARDWARE_STATUS, "NOT_RELEASED")
        self.assertIs(r["executed"], False)
        self.assertIs(r["solver_invoked"], False)
        self.assertIs(r["any_stage_executed"], False)
        self.assertEqual(r["stage_ids"], list(STAGE_IDS))
        self.assertEqual(r["project_id"], self.project["id"])
        self.assertEqual([s["stage"] for s in r["stages"]], ["A", "B", "C", "D", "E", "F"])
        self.assertEqual(set(r["by_stage"].keys()), set(STAGE_IDS))
        self.assertEqual(r["counts"], {"PLANNED": 3, "DESIGN_ONLY": 3})
        self.assertEqual(r["memory_gate_floor_gib"], 5.0)
        self.assertGreaterEqual(min(r["memory_gate_gib"].values()), 5.0)
        self.assertEqual(r["disk_gate_gib"], 20.0)
        self.assertIn("NOT_RELEASED", " ".join(r["limitations"]))

    def test_build_stage_plans_alias(self):
        alias = build_stage_plans(self.project)
        again = maxwell_stage_specs(self.project)
        self.assertEqual(md.canonical_sha256(alias), md.canonical_sha256(again))

    def test_a_f_stage_fields_complete(self):
        r = self.result
        self.assertEqual(len(r["stages"]), 6)
        for spec in r["stages"]:
            stage = spec["stage"]
            self.assertEqual(spec["name"], STAGE_NAMES[stage])
            self.assertTrue(STAGE_REQUIRED_KEYS.issubset(spec.keys()), f"stage {stage} missing keys: {STAGE_REQUIRED_KEYS - set(spec.keys())}")
            self.assertIs(spec["executed"], False)
            self.assertIs(spec["solver_invoked"], False)
            self.assertEqual(spec["hardware"], "NOT_RELEASED")
            self.assertIn(spec["status"], {"PLANNED", "DESIGN_ONLY", "BLOCKED"})
            self.assertIsInstance(spec["missing_inputs"], list)
            self.assertIsInstance(spec["warnings"], list)
            self.assertIsInstance(spec["assumptions"], list)
            self.assertIsInstance(spec["extraction_targets"], list)
            self.assertGreater(len(spec["extraction_targets"]), 0)
            for key in ("geometry", "materials", "regions", "boundaries", "excitations", "ports", "terminals", "mesh_adaptive", "solver_by_quantity", "parameters", "preflight", "provenance"):
                self.assertIn(key, spec, f"stage {stage} {key}")
            self.assertIs(spec["preflight"]["live_resources_checked"], False)
            self.assertIs(spec["preflight"]["solver_launched"], False)
            self.assertIs(spec["preflight"]["executed"], False)

    def test_demo_stage_statuses(self):
        statuses = {s["stage"]: s["status"] for s in self.result["stages"]}
        self.assertEqual(statuses, {"A": "PLANNED", "B": "PLANNED", "C": "PLANNED", "D": "DESIGN_ONLY", "E": "DESIGN_ONLY", "F": "DESIGN_ONLY"})
        for stage in ("D", "E", "F"):
            spec = self.result["by_stage"][stage]
            self.assertTrue(spec["design_only"])
            self.assertEqual(spec["input_status"], "MISSING_INPUTS")
            self.assertGreater(len(spec["missing_inputs"]), 0)
            self.assertIn("DESIGN_ONLY_MISSING_3D_INPUTS", spec["blocked_reasons"])
        for stage in ("A", "B", "C"):
            spec = self.result["by_stage"][stage]
            self.assertEqual(spec["input_status"], "COMPLETE")
            self.assertFalse(spec["design_only"])
            self.assertEqual(spec["missing_inputs"], [])

    def test_solver_by_quantity_mapping_every_stage(self):
        self.assertEqual(list(QUANTITY_KEYS), QUANTITY_KEYS_EXPECTED)
        self.assertEqual(set(SOLVER_BY_QUANTITY.keys()), set(QUANTITY_KEYS_EXPECTED))
        for stage, spec in self.result["by_stage"].items():
            mapping = spec["solver_by_quantity"]
            self.assertEqual(set(mapping.keys()), set(QUANTITY_KEYS_EXPECTED), stage)
            dc = mapping["dc_resistance_conduction_loss"]
            self.assertEqual(dc["solver"], "Maxwell 3D DC Conduction")
            self.assertEqual(dc["solution_type"], "DC Conduction")
            self.assertTrue(dc["needed"])
            self.assertIs(dc["executed"], False)
            ac = mapping["ac_winding_loss_skin_proximity"]
            self.assertIn("EddyCurrent", ac["solver"])
            self.assertEqual(ac["solution_type"], "EddyCurrent")
            self.assertTrue(ac["needed"])
            self.assertIs(ac["executed"], False)
            ind = mapping["inductance_matrix_coupling"]
            self.assertIn("EddyCurrent", ind["solver"])
            self.assertIn("Magnetostatic", ind["solver"])
            self.assertEqual(ind["alternative_solution_type"], "Magnetostatic")
            self.assertIn("MatrixACMagnetic", " ".join(ind["assumptions"]))
            self.assertIs(ind["executed"], False)
            if stage == "A":
                self.assertFalse(ind["needed"])
                self.assertEqual(ind["readiness"], "NOT_REQUIRED_FOR_STAGE_A")
            else:
                self.assertTrue(ind["needed"])
            core = mapping["core_loss"]
            self.assertIs(core["same_solver_as_copper_loss"], False)
            self.assertIn("Steinmetz", core["solver"])
            self.assertTrue(any("material" in r.lower() for r in core["requires"]))
            self.assertIs(core["executed"], False)
            if stage in ("A", "B"):
                self.assertFalse(core["needed"])
                self.assertEqual(core["readiness"], "NOT_REQUIRED")
            else:
                self.assertTrue(core["needed"])
                self.assertIn(core["readiness"], {"BLOCKED_REQUIRES_MATERIAL_CARD", "DESIGN_ONLY_MISSING_MATERIAL_CARD"})
                self.assertNotIn("SolidLoss", core["solver"])
            thermal = mapping["local_hotspot_thermal"]
            self.assertIs(thermal["maxwell_solver"], False)
            self.assertIn("NOT Maxwell", thermal["solver"])
            self.assertEqual(thermal["readiness"], "OUT_OF_SCOPE_SEPARATE_THERMAL_MODULE")
            self.assertIs(thermal["executed"], False)
            self.assertIs(thermal["needed"], True)

    def test_extraction_targets_never_claim_extracted(self):
        for stage, spec in self.result["by_stage"].items():
            for target in spec["extraction_targets"]:
                self.assertIs(target["executed"], False, (stage, target))
                self.assertIs(target["extracted"], False, (stage, target))
                self.assertNotEqual(target["status"], "EXTRACTED")
            thermal_targets = [t for t in spec["extraction_targets"] if "thermal" in t["solver"].lower()]
            self.assertTrue(thermal_targets, stage)
            for t in thermal_targets:
                self.assertEqual(t["status"], "OUT_OF_SCOPE_SEPARATE_THERMAL_MODULE")
            if stage in ("C", "D", "E", "F"):
                core_targets = [t for t in spec["extraction_targets"] if "core loss" in t["quantity"].lower()]
                self.assertTrue(core_targets, stage)
                self.assertIn(core_targets[0]["status"], {"BLOCKED_REQUIRES_MATERIAL_CARD", "DESIGN_ONLY_MISSING_MATERIAL_CARD"})

    def test_parameters_and_preflight_static(self):
        for stage, spec in self.result["by_stage"].items():
            self.assertEqual(spec["parameters"]["units"], "SI")
            self.assertIn("values", spec["parameters"])
            pf = spec["preflight"]
            self.assertEqual(pf["stage"], stage)
            self.assertEqual(pf["memory_gate_gib"], MEMORY_GATE_GIB[stage])
            self.assertGreaterEqual(pf["memory_gate_gib"], MEMORY_GATE_FLOOR_GIB)
            self.assertEqual(pf["disk_gate_gib"], DISK_GATE_GIB)
            self.assertEqual(pf["monitored_process_names"], list(MONITORED_PROCESS_NAMES))
            self.assertIsInstance(pf["checks"], list)

    def test_json_roundtrip_and_no_nan(self):
        text = json.dumps(self.result, ensure_ascii=False, allow_nan=False)
        loaded = json.loads(text)
        self.assertEqual(loaded, self.result)
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)

    def test_deterministic_specs_without_timestamps(self):
        again = maxwell_stage_specs(self.project)
        self.assertEqual(md.canonical_sha256(self.result), md.canonical_sha256(again))
        self.assertEqual(self.result, again)
        self.assertNotIn("generated_at", json.dumps(self.result))
        self.assertNotIn("timestamp", json.dumps(self.result))


# ---------------------------------------------------------------------------
# 2. SPPS project: B/C specs and validation
# ---------------------------------------------------------------------------


class TestSppsProjectStageBC(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = demo_project()
        cls.result = maxwell_stage_specs(cls.project)
        cls.b = cls.result["by_stage"]["B"]
        cls.c = cls.result["by_stage"]["C"]

    def test_profile(self):
        prof = self.result["project_profile"]
        self.assertEqual(prof["winding_layer_count"], 4)
        self.assertEqual(prof["layer_sequence"], "SPPS")
        self.assertTrue(prof["is_spss_4layer"])
        self.assertEqual(prof["extension_class"], "4L_SPPS")
        self.assertFalse(prof["is_16k5_candidate"])
        self.assertFalse(prof["is_6kw_reference"])

    def test_stage_b_geometry_and_stack(self):
        b = self.b
        self.assertEqual(b["status"], "PLANNED")
        self.assertEqual(b["geometry"]["mode"], "PROJECT_4L_SPPS")
        self.assertEqual(b["geometry"]["model_scope"], "4_LAYER_SPPS_COMPLETE_WINDING_COPPER_VIAS_DIELECTRIC_NO_CORE")
        dims = b["geometry"]["dimensions"]
        self.assertAlmostEqual(dims["outer_x_m"], 0.016)
        self.assertAlmostEqual(dims["outer_y_m"], 0.014)
        self.assertAlmostEqual(dims["bore_x_m"], 0.008)
        self.assertAlmostEqual(dims["bore_y_m"], 0.006)
        self.assertAlmostEqual(dims["foil_m"], 70e-6)
        self.assertAlmostEqual(dims["dielectric_m"], 200e-6)
        self.assertAlmostEqual(dims["dielectric_er"], 4.2)
        self.assertAlmostEqual(dims["stack_height_m"], 880e-6)
        self.assertAlmostEqual(dims["layer_pitch_m"], 270e-6)
        self.assertEqual([layer["name"] for layer in b["geometry"]["layer_stack"]], ["S1", "P1", "P2", "S2"])
        z = [layer["z_center_m"] for layer in b["geometry"]["layer_stack"]]
        for got, want in zip(z, [0.000405, 0.000135, -0.000135, -0.000405]):
            self.assertAlmostEqual(got, want, places=12)
        # Studio stack and through-hole settings take precedence over the SPPS reference.
        self.assertEqual(b["parameters"]["provenance"]["geometry"]["via_bore_m"], "project.vias.finished_diameter_m")
        self.assertEqual(b["parameters"]["provenance"]["geometry"]["foil_m"], "project.winding.foil_thickness_m")
        self.assertEqual(b["parameters"]["provenance"]["geometry"]["outer_x_m"], "baseline:projects/EXPERIMENT-020/winding.json.outer_x_m")
        self.assertIn("outer_x_m", b["provenance"]["baseline_winding"]["used_keys"])
        self.assertNotIn("foil_m", b["provenance"]["baseline_winding"]["used_keys"])
        self.assertNotIn("core", b["geometry"])
        self.assertIsNone(b["materials"]["core"])

    def test_stage_b_terminal_cuts_match_spps(self):
        cuts = {c["port"]: c for c in self.b["geometry"]["terminal_cuts"]}
        self.assertEqual(set(cuts), {"I_P", "I_S"})
        p = cuts["I_P"]
        self.assertEqual(p["cut_name"], "Cut_I_P")
        self.assertEqual(p["plane"], "ZX")
        self.assertAlmostEqual(p["origin_m"][0], 0.25 * 0.016, places=12)
        self.assertAlmostEqual(p["origin_m"][1], -(0.014 / 2 + 0.25 * 0.002), places=12)
        self.assertAlmostEqual(p["origin_m"][2], -0.000135 - 70e-6 / 2, places=12)
        self.assertAlmostEqual(p["size_m"]["x"], 0.5 * 0.016, places=12)
        self.assertAlmostEqual(p["size_m"]["z"], 70e-6, places=12)
        s = cuts["I_S"]
        self.assertEqual(s["cut_name"], "Cut_I_S")
        self.assertAlmostEqual(s["origin_m"][0], 0.0004, places=12)
        self.assertAlmostEqual(s["origin_m"][1], 0.014 / 2 + 0.375 * 0.002, places=12)
        self.assertAlmostEqual(s["origin_m"][2], 0.000405 - 70e-6 / 2, places=12)
        self.assertAlmostEqual(s["size_m"]["x"], 0.016 - 0.0004, places=12)
        self.assertEqual(len(self.b["terminals"]), 2)
        self.assertEqual({t["name"] for t in self.b["terminals"]}, {"I_P", "I_S"})

    def test_stage_b_materials_excitation(self):
        b = self.b
        copper = b["materials"]["copper"]
        self.assertAlmostEqual(copper["sigma_s_m"], 58e6)
        self.assertEqual(copper["source"], "project.winding.sigma_s_m")
        self.assertAlmostEqual(b["materials"]["dielectric"]["epsilon_r"], 4.2)
        self.assertEqual(b["materials"]["dielectric"]["sigma_s_m"], 0.0)
        eddy = [e for e in b["excitations"] if e["solver"] == "EddyCurrent"]
        by_port = {e["port"]: e for e in eddy}
        self.assertEqual(set(by_port), {"I_P", "I_S"})
        for e in eddy:
            self.assertEqual(e["frequency_hz"], 200000.0)
            self.assertIs(e["executed"], False)
        self.assertAlmostEqual(by_port["I_P"]["rms_magnitude_a"], 2.170)
        self.assertAlmostEqual(by_port["I_P"]["phase_deg"], 0.0)
        self.assertAlmostEqual(by_port["I_S"]["rms_magnitude_a"], 8.333)
        self.assertAlmostEqual(by_port["I_S"]["phase_deg"], 180.0)
        self.assertAlmostEqual(by_port["I_P"]["amplitude_peak_a"], 2.170 * math.sqrt(2.0))
        layer_currents = b["parameters"]["values"]["layer_currents_signed_rms_a"]
        self.assertAlmostEqual(layer_currents["P1"], 2.170)
        self.assertAlmostEqual(layer_currents["P2"], 2.170)
        self.assertAlmostEqual(layer_currents["S1"], -4.170)
        self.assertAlmostEqual(layer_currents["S2"], -4.170)
        amp_turn = b["parameters"]["amp_turn"]
        self.assertAlmostEqual(amp_turn["primary_amp_turns"], 8.68)
        self.assertAlmostEqual(amp_turn["secondary_amp_turns"], 8.333)
        self.assertFalse(amp_turn["balanced_within_2pct"])
        self.assertTrue(any("ampere-turn mismatch" in w for w in b["warnings"]))
        self.assertEqual(b["ports"][0]["name"], "I_P")
        self.assertEqual(b["ports"][1]["name"], "I_S")

    def test_stage_b_ports_for_non_interleaved_stack(self):
        # The demo uses SPPS; layer order is S1, P1, P2, S2 (top to bottom).
        names = [l["name"] for l in self.b["geometry"]["layer_stack"]]
        self.assertEqual(names, ["S1", "P1", "P2", "S2"])
        self.assertEqual(self.b["ports"][0]["layers"], ["P1", "P2"])
        self.assertEqual(self.b["ports"][1]["layers"], ["S1", "S2"])

    def test_stage_c_core_envelope_and_materials(self):
        c = self.c
        self.assertEqual(c["status"], "PLANNED")
        self.assertEqual(c["materials"]["core"]["name"], "3C95")
        self.assertAlmostEqual(c["materials"]["core"]["mu_r"], 2300.0)
        self.assertEqual(c["materials"]["core"]["loss_model"]["status"], "REQUIRES_VALIDATED_MATERIAL_CARD")
        self.assertEqual(c["materials"]["core"]["core_loss_readiness"], "BLOCKED_REQUIRES_MATERIAL_CARD")
        self.assertIsNone(c["materials"]["core"]["sigma_s_m"])
        core = c["geometry"]["core"]
        self.assertIn("SPPS_SINGLE_GAPPED_POST", core["shape"])
        self.assertAlmostEqual(core["outer_x_m"], 0.022)
        self.assertAlmostEqual(core["outer_y_m"], 0.020)
        self.assertAlmostEqual(core["center_leg_x_m"], 0.007)
        self.assertAlmostEqual(core["center_leg_y_m"], 0.005)
        self.assertAlmostEqual(core["yoke_m"], 0.002)
        self.assertAlmostEqual(core["window_height_m"], 0.003)
        self.assertAlmostEqual(core["gap_m"], 0.0002)
        self.assertAlmostEqual(core["total_height_m"], 0.010)
        self.assertAlmostEqual(core["centre_post_area_m2"], 35e-6)
        self.assertEqual(core["yoke_z_ranges_m"], [[0.003, 0.005], [-0.005, -0.003]])
        self.assertEqual(core["centre_post_z_ranges_m"], [[0.0001, 0.003], [-0.003, -0.0001]])
        self.assertEqual(core["gap_z_range_m"], [-0.0001, 0.0001])
        self.assertEqual(core["gap_material"], "vacuum")
        self.assertFalse(core["ae_cross_check"]["consistent"])
        self.assertAlmostEqual(core["declared_project_ae_m2"], 130e-6)
        self.assertTrue(any("core scalar mismatch" in w for w in c["warnings"]))
        gap_region = c["regions"]["gap_body"]
        self.assertEqual(gap_region["name"], "Gap")
        self.assertEqual(gap_region["material"], "vacuum")
        self.assertEqual(core["source"], "derived from winding geometry (SPPS baseline physical layout)")

    def test_stage_c_excitation_and_solver_mapping(self):
        c = self.c
        eddy = [e for e in c["excitations"] if e["solver"] == "EddyCurrent" and e.get("port")]
        self.assertEqual({e["port"] for e in eddy}, {"I_P", "I_S"})
        for e in eddy:
            self.assertEqual(e["frequency_hz"], 200000.0)
            self.assertIs(e["executed"], False)
        lf = [e for e in c["excitations"] if e["case"] == "C_LF_EC_100Hz_optional"][0]
        self.assertEqual(lf["frequency_hz"], 100.0)
        self.assertIn("NOT DC Conduction", lf["note"])
        core_case = [e for e in c["excitations"] if e["case"] == "C_CORE_LOSS_conditional"][0]
        self.assertEqual(core_case["readiness"], "BLOCKED_REQUIRES_MATERIAL_CARD")
        self.assertEqual(c["solver_by_quantity"]["core_loss"]["readiness"], "BLOCKED_REQUIRES_MATERIAL_CARD")
        self.assertEqual(c["solver_by_quantity"]["dc_resistance_conduction_loss"]["solution_type"], "DC Conduction")
        self.assertEqual(c["solver_by_quantity"]["ac_winding_loss_skin_proximity"]["solution_type"], "EddyCurrent")
        self.assertEqual(c["solver_by_quantity"]["local_hotspot_thermal"]["maxwell_solver"], False)

    def test_stage_c_explicit_core_geometry_override(self):
        project = demo_project()
        project["maxwell_design"] = {
            "inputs": {
                "C": {
                    "core_geometry": {
                        "outer_x_m": 0.030, "outer_y_m": 0.024,
                        "center_leg_x_m": 0.013, "center_leg_y_m": 0.010,
                        "return_leg_x_m": 0.003, "return_leg_y_m": 0.024,
                        "yoke_m": 0.003, "window_height_m": 0.004, "gap_m": 0.0003,
                    }
                }
            }
        }
        r = maxwell_stage_specs(project)
        c = r["by_stage"]["C"]
        self.assertEqual(c["status"], "PLANNED")
        core = c["geometry"]["core"]
        self.assertEqual(core["shape"], "EXPLICIT_PROJECT_CORE_GEOMETRY_OVERRIDE")
        self.assertAlmostEqual(core["outer_x_m"], 0.030)
        self.assertAlmostEqual(core["center_leg_x_m"], 0.013)
        self.assertAlmostEqual(core["gap_m"], 0.0003)
        self.assertAlmostEqual(core["centre_post_area_m2"], 0.013 * 0.010)
        self.assertTrue(core["ae_cross_check"]["consistent"])
        self.assertFalse(any("core scalar mismatch" in w for w in c["warnings"]))

    def test_stage_c_material_curve_readiness_and_no_silent_mu_fallback(self):
        project = demo_project()
        project["core"]["steinmetz"] = {
            "k": 0.00747061809846, "alpha": 1.955, "beta": 3.07,
            "f_min_hz": 150000.0, "f_max_hz": 300000.0, "k_unit": "W/m^3/Hz^alpha/T^beta",
            "source": "unit-test curve",
        }
        c = maxwell_stage_specs(project)["by_stage"]["C"]
        self.assertEqual(c["materials"]["core"]["loss_model"]["status"], "PROJECT_CURVE_PENDING_REVIEW")
        self.assertEqual(c["materials"]["core"]["core_loss_readiness"], "PLANNED_WITH_PROJECT_CURVE_PENDING_REVIEW")
        self.assertTrue(any("material_card_validated" in w for w in c["warnings"]))
        project["core"]["material_card_validated"] = True
        c2 = maxwell_stage_specs(project)["by_stage"]["C"]
        self.assertEqual(c2["materials"]["core"]["loss_model"]["status"], "PROJECT_CURVE_VALIDATED")
        self.assertEqual(c2["materials"]["core"]["core_loss_readiness"], "PLANNED")
        # Never silently borrow baseline mu_r when core.mu_r is absent.
        project2 = demo_project()
        project2["core"].pop("mu_r")
        c3 = maxwell_stage_specs(project2)["by_stage"]["C"]
        self.assertEqual(c3["status"], "BLOCKED")
        self.assertIn("core.mu_r", c3["missing_inputs"])
        self.assertIsNone(c3["materials"]["core"]["mu_r"])


# ---------------------------------------------------------------------------
# 3. 6 / 8 / 16-layer extensions and 16.5 kW candidate
# ---------------------------------------------------------------------------


class TestLayerExtensions(unittest.TestCase):
    def test_6layer_extension(self):
        project = extension_project(6, "SPPSPS", project_id="EXT-6L-DEMO")
        r = maxwell_stage_specs(project)
        self.assertTrue(r["ok"])
        self.assertEqual(r["project_profile"]["extension_class"], "6L_EXTENSION")
        self.assertEqual(r["project_profile"]["winding_layer_count"], 6)
        b, c = r["by_stage"]["B"], r["by_stage"]["C"]
        self.assertEqual(b["status"], "PLANNED")
        self.assertEqual(b["geometry"]["mode"], "CANONICAL_4L_SPPS_REFERENCE")
        self.assertEqual(b["geometry"]["project_alignment"], "CANONICAL_4L_SPPS_REFERENCE_NOT_PROJECT_STACK")
        self.assertEqual(len(b["geometry"]["layer_stack"]), 4)
        self.assertEqual([l["name"] for l in b["geometry"]["layer_stack"]], ["S1", "P1", "P2", "S2"])
        # canonical reference excitation from EXPERIMENT-020 SPPS baseline
        eddy_b = {e["port"]: e for e in b["excitations"] if e["solver"] == "EddyCurrent"}
        self.assertEqual(eddy_b["I_P"]["frequency_hz"], 100000.0)
        self.assertAlmostEqual(eddy_b["I_S"]["rms_magnitude_a"], 2.0)
        self.assertAlmostEqual(eddy_b["I_S"]["amplitude_peak_a"], 2.0 * math.sqrt(2.0))
        # C adapts the project's 6-layer stack with explicit parameterization warning
        self.assertEqual(c["status"], "PLANNED")
        self.assertEqual(len(c["geometry"]["layer_stack"]), 6)
        self.assertEqual([l["name"] for l in c["geometry"]["layer_stack"]], ["S1", "P1", "P2", "S2", "P3", "S3"])
        self.assertAlmostEqual(c["geometry"]["dimensions"]["stack_height_m"], 6 * 70e-6 + 5 * 200e-6)
        self.assertTrue(any("6-layer extension" in w for w in c["warnings"]))
        self.assertEqual(c["parameters"]["layer_count"], 6)
        lc = c["parameters"]["values"]["layer_currents_signed_rms_a"]
        self.assertAlmostEqual(lc["P1"], 2.170)
        self.assertAlmostEqual(lc["P3"], 2.170)
        self.assertAlmostEqual(lc["S1"], -8.333 / 3)
        d = r["by_stage"]["D"]
        self.assertEqual(d["status"], "DESIGN_ONLY")
        self.assertEqual(d["geometry"]["dimensions"]["target_layer_count"], 8)

    def test_8layer_6kw_reference_placeholder(self):
        project = extension_project(8, "SPPSSPPS", project_id="EXT-8L-6KW-REFERENCE", extra={"maxwell_design": {"scenario": "6kw_8layer"}})
        r = maxwell_stage_specs(project)
        self.assertTrue(r["ok"])
        prof = r["project_profile"]
        self.assertEqual(prof["extension_class"], "8L_6KW_REFERENCE_EXTENSION")
        self.assertTrue(prof["is_6kw_reference"])
        self.assertFalse(prof["is_16k5_candidate"])
        d = r["by_stage"]["D"]
        self.assertEqual(d["status"], "DESIGN_ONLY")
        self.assertTrue(d["design_only"])
        self.assertEqual(d["geometry"]["mode"], "PARAMETERIZED_PLACEHOLDER_DESIGN_ONLY")
        self.assertEqual(d["geometry"]["four_post_core"]["post_count"], 4)
        self.assertEqual(d["geometry"]["four_post_core"]["geometry_status"], "PLACEHOLDER_NOT_DEFINED")
        self.assertIsNone(d["geometry"]["four_post_core"]["post_centers_m"])
        ref = d["geometry"]["reference_facts"]
        self.assertTrue(ref["available"])
        rec = ref["recalculation"]
        self.assertEqual(rec["sequence"], "SPPSSPPS (8-layer, 4P+4S)")
        self.assertAlmostEqual(rec["frequency_hz"], 615000.0)
        self.assertAlmostEqual(rec["lm_4M_uH"][0], 13.061084386771718)
        self.assertAlmostEqual(rec["lm_4M_uH"][1], 13.06168894585477)
        self.assertAlmostEqual(rec["Lsc_nH"][0], 77.70418423271317)
        self.assertAlmostEqual(rec["Lsc_nH"][1], 77.79680005733371)
        self.assertAlmostEqual(rec["Pcu_W"], 46.75099504443411, places=9)
        self.assertEqual(rec["source_class"], "L3_RECALC_FROM_STORED_MATRIX")
        self.assertEqual(ref["sr_615k_application"]["ports"], ["I_T1_P", "I_T1_S", "I_T2_P", "I_T2_S"])
        self.assertAlmostEqual(ref["sr_615k_application"]["Pcu_fundamental_matrix_W"], 46.93694911261079, places=8)
        missing = " ".join(d["missing_inputs"])
        self.assertIn("terminations", missing.lower())
        self.assertIn("material_card", missing.lower())
        self.assertTrue(any("6 kW" in a for a in d["assumptions"]))
        self.assertTrue(d["materials"]["core"]["status"] == "REQUIRES_VALIDATED_MATERIAL_CARD")
        with temp_dir() as td:
            built = build_pyaedt_case_spec("D", project, td)
            self.assertFalse(built["ok"])
            self.assertEqual(built["status"], "BLOCKED")
            self.assertEqual(built["reason"], "MISSING_INPUTS")
            self.assertEqual(built["written_files"], [])
            self.assertEqual(list(td.iterdir()), [])
            self.assertIn("terminations", " ".join(built["missing_inputs"]).lower())

    def test_16layer_generic_extension(self):
        project = extension_project(16, "SPPS" * 4, project_id="EXT-16L-GENERIC")
        r = maxwell_stage_specs(project)
        self.assertTrue(r["ok"])
        self.assertEqual(r["project_profile"]["extension_class"], "16L_EXTENSION")
        self.assertFalse(r["project_profile"]["is_16k5_candidate"])
        c = r["by_stage"]["C"]
        self.assertEqual(c["status"], "PLANNED")
        self.assertEqual(c["parameters"]["layer_count"], 16)
        self.assertAlmostEqual(c["geometry"]["dimensions"]["stack_height_m"], 16 * 70e-6 + 15 * 200e-6)
        self.assertTrue(any("16-layer extension" in w for w in c["warnings"]))
        e = r["by_stage"]["E"]
        self.assertEqual(e["status"], "DESIGN_ONLY")
        self.assertEqual(e["geometry"]["dimensions"]["target_layer_count"], 16)
        self.assertEqual(e["geometry"]["four_post_core"]["post_count"], 4)
        self.assertGreaterEqual(len(e["missing_inputs"]), 5)
        self.assertIsNone(e["geometry"]["reference_facts"])

    def test_16k5_candidate_never_final(self):
        project = extension_project(16, "SPPS" * 4, project_id="EXT-16K5-CANDIDATE", extra={"maxwell_design": {"scenario": "16k5", "candidate": True}})
        r = maxwell_stage_specs(project)
        self.assertTrue(r["ok"])
        prof = r["project_profile"]
        self.assertEqual(prof["extension_class"], "16L_SPPSx4_CANDIDATE_16K5")
        self.assertTrue(prof["is_16k5_candidate"])
        self.assertTrue(prof["candidate_only"])
        c = r["by_stage"]["C"]
        self.assertEqual(c["status"], "DESIGN_ONLY")
        self.assertIn("CANDIDATE_PARAMETERS_UNCONFIRMED", c["blocked_reasons"])
        self.assertTrue(any("candidate.confirmed_netlist" in m for m in c["missing_inputs"]))
        e = r["by_stage"]["E"]
        self.assertEqual(e["status"], "DESIGN_ONLY")
        self.assertTrue(e["design_only"])
        self.assertEqual(e["blocked_reasons"], ["CANDIDATE_PARAMETERS_UNCONFIRMED"])
        ref = e["geometry"]["reference_facts"]
        self.assertTrue(ref["available"])
        self.assertEqual(ref["status"], "BLOCKED")
        self.assertEqual(ref["layers"], 16)
        self.assertEqual(ref["layout_candidate"], "SPPS x 4")
        self.assertEqual(ref["candidate_hz"], 400000)
        self.assertEqual(ref["group_requirement"], "resonance >400 kHz")
        self.assertIsNone(ref["confirmed_netlist"])
        self.assertIsNone(ref["via_roles"])
        self.assertIsNone(ref["excitation"])
        self.assertIs(ref["migration"], False)
        self.assertTrue(ref["candidate_only"])
        missing = " ".join(e["missing_inputs"]).lower()
        self.assertIn("confirmed netlist", missing)
        self.assertIn("via roles", missing)
        self.assertIn("excitation", missing)
        f = r["by_stage"]["F"]
        self.assertEqual(f["status"], "DESIGN_ONLY")
        self.assertTrue(any(">400 kHz" in w for w in f["warnings"]))
        with temp_dir() as td:
            for stage in ("C", "D", "E", "F"):
                built = build_pyaedt_case_spec(stage, project, td)
                self.assertFalse(built["ok"], stage)
                self.assertEqual(built["status"], "BLOCKED")
                self.assertEqual(built["reason"], "MISSING_INPUTS")
                self.assertGreater(len(built["missing_inputs"]), 0)
            self.assertEqual(list(td.iterdir()), [])

    def test_stage_f_placeholder_contract(self):
        f = maxwell_stage_specs(demo_project())["by_stage"]["F"]
        self.assertEqual(f["status"], "DESIGN_ONLY")
        self.assertEqual(f["geometry"]["model_scope"], "MAGNETIC_INTEGRATION_TRANSFORMER_PLUS_RESONANT_INDUCTOR_PLACEHOLDER_DESIGN_ONLY")
        self.assertIsNone(f["geometry"]["dimensions"]["resonant_inductor_target_Lr_H"])
        self.assertEqual(f["geometry"]["resonant_inductor_placeholder"]["status"], "PLACEHOLDER_NOT_DEFINED")
        self.assertTrue(any("target_Lr_H" in m for m in f["missing_inputs"]))
        self.assertTrue(any("coupling_spec" in m for m in f["missing_inputs"]))
        self.assertTrue(any("thermal" in m.lower() for m in f["missing_inputs"]))
        self.assertEqual({p["name"] for p in f["ports"]}, {"PRI_P", "SEC_S", "LR_RESONANT"})


# ---------------------------------------------------------------------------
# 4. Missing inputs and invalid inputs
# ---------------------------------------------------------------------------


class TestMissingAndInvalidInputs(unittest.TestCase):
    def test_missing_core_blocks_c_only(self):
        project = demo_project()
        project.pop("core")
        r = maxwell_stage_specs(project)
        self.assertTrue(r["ok"])
        b, c = r["by_stage"]["B"], r["by_stage"]["C"]
        self.assertEqual(b["status"], "PLANNED")
        self.assertEqual(c["status"], "BLOCKED")
        self.assertEqual(c["input_status"], "MISSING_INPUTS")
        self.assertEqual(c["blocked_reasons"], ["MISSING_INPUTS"])
        for key in ("core.material", "core.mu_r", "core.gap_m", "core.ae_m2", "core.aw_m2"):
            self.assertIn(key, c["missing_inputs"])
        self.assertEqual(c["solver_by_quantity"]["dc_resistance_conduction_loss"]["readiness"], "BLOCKED_INPUTS")

    def test_missing_core_material_gap_dimensions(self):
        cases = [
            ("material", ["core.material"]),
            ("gap_m", ["core.gap_m"]),
            ("ae_m2", ["core.ae_m2"]),
            ("aw_m2", ["core.aw_m2"]),
            ("mu_r", ["core.mu_r"]),
        ]
        for key, expected in cases:
            with self.subTest(key=key):
                project = demo_project()
                project["core"].pop(key)
                c = maxwell_stage_specs(project)["by_stage"]["C"]
                self.assertEqual(c["status"], "BLOCKED")
                for item in expected:
                    self.assertIn(item, c["missing_inputs"])
        project = demo_project()
        project["core"]["material"] = None
        c = maxwell_stage_specs(project)["by_stage"]["C"]
        self.assertIn("core.material", c["missing_inputs"])
        self.assertEqual(c["status"], "BLOCKED")

    def test_missing_excitation_blocks_b_and_c(self):
        project = demo_project()
        for key in ("frequency_hz", "switching_frequency_hz"):
            project.pop(key, None)
        project["winding"].pop("primary_current_rms_a")
        project["winding"].pop("secondary_current_rms_a")
        project["winding"].pop("layer_currents_a")
        r = maxwell_stage_specs(project)
        self.assertTrue(r["ok"])
        for stage in ("B", "C"):
            spec = r["by_stage"][stage]
            self.assertEqual(spec["status"], "BLOCKED", stage)
            self.assertIn("excitation.frequency_hz", spec["missing_inputs"])
            self.assertIn("excitation.primary_current_rms_a", spec["missing_inputs"])
            self.assertIn("excitation.secondary_current_rms_a", spec["missing_inputs"])
            self.assertEqual(spec["input_status"], "MISSING_INPUTS")

    def test_build_case_spec_blocked_when_core_missing_writes_nothing(self):
        project = demo_project()
        project.pop("core")
        with temp_dir() as td:
            out = td / "out"
            built = build_pyaedt_case_spec("C", project, out)
            self.assertFalse(built["ok"])
            self.assertEqual(built["status"], "BLOCKED")
            self.assertEqual(built["reason"], "MISSING_INPUTS")
            self.assertIsNone(built["spec"])
            self.assertEqual(built["written_files"], [])
            self.assertIn("core.material", built["missing_inputs"])
            self.assertIn("core.gap_m", built["missing_inputs"])
            self.assertFalse(out.exists())
            self.assertEqual(list(td.iterdir()), [])

    def test_preflight_missing_inputs_blocked(self):
        project = demo_project()
        project.pop("core")
        with resource_patches():
            pf = preflight_maxwell_design("C", project)
        self.assertTrue(pf["ok"])
        self.assertEqual(pf["status"], "BLOCKED")
        self.assertFalse(pf["ready"])
        self.assertIn("MISSING_INPUTS", pf["blocking_reasons"])
        self.assertIn("core.material", pf["missing_inputs"])
        self.assertIs(pf["executed"], False)
        self.assertIs(pf["solver_launched"], False)

    def test_invalid_projects_rejected(self):
        for bad in (None, [], "project", 123):
            with self.subTest(bad=bad):
                r = maxwell_stage_specs(bad)
                self.assertFalse(r["ok"])
                self.assertEqual(r["status"], "INVALID_INPUT")
                self.assertGreater(len(r["errors"]), 0)
                self.assertEqual(r["stages"], [])
                pf = preflight_maxwell_design("A", bad)
                self.assertFalse(pf["ok"])
                self.assertEqual(pf["status"], "INVALID_INPUT")
                self.assertEqual(pf["executed"], False)
                with temp_dir() as td:
                    built = build_pyaedt_case_spec("A", bad, td)
                    self.assertFalse(built["ok"])
                    self.assertEqual(built["status"], "INVALID_INPUT")
                    self.assertEqual(list(td.iterdir()), [])

    def test_invalid_project_values_rejected(self):
        mutations = [
            ("negative foil", lambda p: p["winding"].__setitem__("foil_thickness_m", -1e-6), "foil_thickness_m"),
            ("zero frequency", lambda p: p.__setitem__("frequency_hz", 0.0), "frequency_hz"),
            ("nan frequency", lambda p: p.__setitem__("frequency_hz", float("nan")), "frequency_hz"),
            ("inf power", lambda p: p.__setitem__("output_power_w", float("inf")), "output_power_w"),
            ("low dielectric_er", lambda p: p["winding"].__setitem__("dielectric_er", 0.5), "dielectric_er"),
            ("layer count zero", lambda p: p["winding"].__setitem__("layer_count", 0), "layer_count"),
            ("layer count bool", lambda p: p["winding"].__setitem__("layer_count", True), "layer_count"),
            ("sequence mismatch", lambda p: p["winding"].__setitem__("layer_sequence", "SPP"), "layer_sequence"),
            ("bad sequence token", lambda p: p["winding"].__setitem__("layer_sequence", "SPPX"), "layer_sequence"),
            ("layer currents not mapping", lambda p: p["winding"].__setitem__("layer_currents_a", [1.0, 2.0]), "layer_currents_a"),
            ("nan layer current", lambda p: p["winding"]["layer_currents_a"].__setitem__("P1", float("nan")), "layer_currents_a"),
            ("bad direction", lambda p: p["winding"]["current_direction"].__setitem__("P1", 2), "current_direction"),
            ("negative gap", lambda p: p["core"].__setitem__("gap_m", -1e-5), "gap_m"),
            ("mu_r one", lambda p: p["core"].__setitem__("mu_r", 1.0), "mu_r"),
            ("nonpositive ae", lambda p: p["core"].__setitem__("ae_m2", 0.0), "ae_m2"),
            ("bad core material", lambda p: p["core"].__setitem__("material", "  "), "material"),
            ("bad steinmetz range", lambda p: p["core"].__setitem__("steinmetz", {"k": 1.0, "alpha": 1.2, "beta": 2.5, "f_min_hz": 300000.0, "f_max_hz": 100000.0}), "steinmetz"),
            ("nan in maxwell_design", lambda p: p.__setitem__("maxwell_design", {"inputs": {"A": {"pad_diameter_m": float("nan")}}}), "maxwell_design"),
            ("negative via plating", lambda p: p["vias"].__setitem__("plating_m", -1e-5), "vias"),
            ("winding not mapping", lambda p: p.__setitem__("winding", "SPPS"), "winding"),
            ("core not mapping", lambda p: p.__setitem__("core", []), "core"),
        ]
        for label, mutate, token in mutations:
            with self.subTest(case=label):
                project = demo_project()
                mutate(project)
                r = maxwell_stage_specs(project)
                self.assertFalse(r["ok"], label)
                self.assertEqual(r["status"], "INVALID_INPUT", label)
                self.assertTrue(any(token in e for e in r["errors"]), (label, r["errors"]))

    def test_invalid_stage_and_out_dir_rejected(self):
        project = demo_project()
        with temp_dir() as td:
            for bad_stage in ("G", "", "AB", 3, None):
                with self.subTest(stage=bad_stage):
                    pf = preflight_maxwell_design(bad_stage, project)
                    self.assertFalse(pf["ok"])
                    self.assertEqual(pf["status"], "INVALID_INPUT")
                    self.assertIs(pf["executed"], False)
                    built = build_pyaedt_case_spec(bad_stage, project, td)
                    self.assertFalse(built["ok"])
                    self.assertEqual(built["status"], "INVALID_INPUT")
                    self.assertEqual(list(td.iterdir()), [])
            for bad_out in ("", "   ", 123):
                built = build_pyaedt_case_spec("B", project, bad_out)
                self.assertFalse(built["ok"])
                self.assertEqual(built["status"], "INVALID_INPUT")
                self.assertTrue(any("out_dir" in e for e in built["errors"]))
            blocker = td / "not_a_dir.txt"
            blocker.write_text("x", encoding="utf-8")
            built = build_pyaedt_case_spec("B", project, blocker)
            self.assertFalse(built["ok"])
            self.assertEqual(built["status"], "INVALID_INPUT")
            self.assertTrue(any("out_dir" in e for e in built["errors"]))

    def test_stage_token_normalised(self):
        project = demo_project()
        with temp_dir() as td:
            built = build_pyaedt_case_spec(" b ", project, td, write_script=False)
            self.assertTrue(built["ok"])
            self.assertEqual(built["stage"], "B")
            self.assertEqual(built["spec"]["stage"], "B")


# ---------------------------------------------------------------------------
# 5. Existing evidence import
# ---------------------------------------------------------------------------


class TestImportExistingEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = import_existing_maxwell_results()

    def test_top_level_contract(self):
        r = self.result
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "PARTIAL_EVIDENCE_PRESENT")
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertIs(r["read_only"], True)
        self.assertIs(r["solver_invoked"], False)
        self.assertIs(r["solver_launched"], False)
        self.assertEqual(r["missing_sources"], [])
        ids = {e["id"] for e in r["evidence"]}
        for expected in ("pm020_spps_4layer", "pm020_terminal_2via", "v016_2via_benchmark", "v017_lowfreq_anchor", "v018_dc_conduction_blocked", "v018_terminal_balance_audit", "matrix6k_reference", "group16k5_interface"):
            self.assertIn(expected, ids)
        for entry in r["evidence"]:
            self.assertTrue(entry["available"], entry["id"])
            self.assertTrue(entry["files"], entry["id"])
            for f in entry["files"]:
                self.assertTrue(f["exists"], (entry["id"], f["relpath"]))
                self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
        self.assertGreaterEqual(len(r["results"]), 20)
        text = json.dumps(r, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(text), r)
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)

    def test_spps_matches_source_artifact(self):
        spps = self.result["spps"]
        self.assertTrue(spps["available"])
        self.assertEqual(spps["status"], "VERIFIED")
        self.assertEqual(spps["evidence_id"], "pm020_spps_4layer")
        self.assertEqual(spps["scope_label"], "PM020_SPPS_4LAYER_LOW_CURRENT_LINEAR_LOSSLESS_CORE_SINGLE_POST_TEACHING_CASE")
        self.assertIn("低电流", spps["scope"])
        self.assertIn("线性无损磁芯", spps["scope"])
        self.assertIn("单柱", spps["scope"])
        self.assertEqual(len(spps["runs"]), 2)
        source = json.loads((ROOT / "artifacts/experiments/PM020-20261229-01a2c024/report/winding.json").read_text(encoding="utf-8"))
        src_by_mesh = {run["case"]["mesh"]: run for run in source["runs"]}
        self.assertEqual([run["mesh"] for run in spps["runs"]], ["coarse", "fine"])
        for run in spps["runs"]:
            src = src_by_mesh[run["mesh"]]
            self.assertEqual(run["state"], "VERIFIED")
            self.assertEqual(run["frequency_hz"], 100000)
            self.assertAlmostEqual(run["Lpp_H"], src["l_h"][0][0], places=18)
            self.assertAlmostEqual(run["Lss_H"], src["l_h"][1][1], places=18)
            self.assertAlmostEqual(run["M_H"], src["l_h"][0][1], places=18)
            self.assertAlmostEqual(run["two_M_H"], 2.0 * src["l_h"][0][1], places=18)
            self.assertAlmostEqual(run["Lm_2M_H"], src["lm_2m_h"], places=18)
            self.assertAlmostEqual(run["Lsc_H"], src["lsc_h"], places=20)
            self.assertAlmostEqual(run["Lsc_ideal_H"], src["lsc_ideal_h"], places=20)
            self.assertAlmostEqual(run["k"], src["k"], places=15)
            self.assertAlmostEqual(run["loss_W"], src["loss_w"], places=12)
            self.assertAlmostEqual(run["post_mean_bz_rms_T"], src["post_mean_bz_rms_t"], places=15)
            self.assertAlmostEqual(run["section_b_rms_max_T"], src["section_b_rms_max_t"], places=15)
            self.assertEqual(run["tetrahedra"], src["tetrahedra"])
            self.assertEqual(run["passes"], src["passes"])
            self.assertIs(run["scope_note"].__class__, str)
            self.assertIn("NOT core-loss", run["scope_note"])
        by_mesh = spps["by_mesh"]
        self.assertAlmostEqual(by_mesh["coarse"]["Lpp_H"] * 1e6, 0.9663586684, places=9)
        self.assertAlmostEqual(by_mesh["coarse"]["Lss_H"] * 1e6, 0.2421665440, places=9)
        self.assertAlmostEqual(by_mesh["coarse"]["M_H"] * 1e6, 0.4788421764, places=9)
        self.assertAlmostEqual(by_mesh["coarse"]["two_M_H"] * 1e6, 0.9576843527, places=9)
        self.assertAlmostEqual(by_mesh["coarse"]["Lm_2M_H"] * 1e6, 0.9576843527, places=9)
        self.assertAlmostEqual(by_mesh["coarse"]["Lsc_H"] * 1e9, 19.7833152551, places=8)
        self.assertAlmostEqual(by_mesh["coarse"]["k"], 0.9898426229, places=9)
        self.assertAlmostEqual(by_mesh["coarse"]["loss_W"] * 1e3, 18.46170261, places=6)
        self.assertAlmostEqual(by_mesh["coarse"]["post_mean_bz_rms_T"] * 1e3, 3.3167421967, places=8)
        self.assertAlmostEqual(by_mesh["fine"]["Lpp_H"] * 1e6, 0.9646947514, places=9)
        self.assertAlmostEqual(by_mesh["fine"]["Lss_H"] * 1e6, 0.2417376392, places=9)
        self.assertAlmostEqual(by_mesh["fine"]["M_H"] * 1e6, 0.4780289323, places=9)
        self.assertAlmostEqual(by_mesh["fine"]["Lm_2M_H"] * 1e6, 0.9560578647, places=9)
        self.assertAlmostEqual(by_mesh["fine"]["Lsc_H"] * 1e9, 19.6576909795, places=8)
        self.assertAlmostEqual(by_mesh["fine"]["k"], 0.9898903411, places=9)
        self.assertAlmostEqual(by_mesh["fine"]["loss_W"] * 1e3, 18.43024585, places=6)
        self.assertAlmostEqual(by_mesh["fine"]["post_mean_bz_rms_T"] * 1e3, 3.3046736708, places=8)

    def test_spps_mesh_delta_and_excitation(self):
        spps = self.result["spps"]
        delta = spps["mesh_delta"]
        self.assertTrue(delta["passed"])
        self.assertAlmostEqual(delta["limit_fraction"], 0.05)
        computed = delta["computed_fraction"]
        self.assertAlmostEqual(computed["lm_2m_h"], 0.0017012443902095775, places=12)
        self.assertAlmostEqual(computed["lsc_h"], 0.006390591636602494, places=12)
        self.assertAlmostEqual(computed["loss_w"], 0.0017068008889311592, places=12)
        self.assertAlmostEqual(computed["post_mean_bz_rms_t"], 0.0036519569308408606, places=12)
        for key in ("lm_2m_h", "lsc_h", "loss_w", "post_mean_bz_rms_t"):
            self.assertAlmostEqual(computed[key], delta["reported_checks_fraction"][key], places=12)
            self.assertLess(computed[key], 0.05)
        self.assertEqual(spps["excitation"]["ports"], ["I_P", "I_S"])
        self.assertAlmostEqual(spps["excitation"]["i_p_rms_phasor_a"]["re"], 1.0)
        self.assertAlmostEqual(spps["excitation"]["i_p_rms_phasor_a"]["im"], -0.25)
        self.assertAlmostEqual(spps["excitation"]["i_s_rms_phasor_a"]["re"], -2.0)
        self.assertAlmostEqual(spps["material"]["sigma_s_m"], 58e6)
        self.assertAlmostEqual(spps["material"]["temperature_c"], 20.0)

    def test_terminal_2via_groups_and_boundaries(self):
        term = self.result["terminal_2via"]
        self.assertTrue(term["available"])
        self.assertEqual(term["status"], "VERIFIED_WITH_UNVERIFIED_BOUNDARY")
        self.assertEqual(len(term["groups"]), 16)
        for g in term["groups"]:
            self.assertEqual(g["state"], "VERIFIED")
            self.assertEqual(g["mesh"], "fine")
            self.assertIsNotNone(g["R_ohm"])
        lookup = {(g["variant"], g["layout"], g["hz"]): g for g in term["groups"]}
        self.assertAlmostEqual(lookup[("bare", "axial", 0)]["R_ohm"], 0.0024946581350353647, places=15)
        self.assertAlmostEqual(lookup[("bare", "axial", 100)]["R_ohm"], 0.002509514356, places=15)
        self.assertAlmostEqual(lookup[("bare", "axial", 100000)]["R_ohm"], 0.002525678406, places=15)
        self.assertAlmostEqual(lookup[("bare", "axial", 400000)]["R_ohm"], 0.002646841876, places=15)
        self.assertAlmostEqual(lookup[("landed", "transverse", 400000)]["R_ohm"], 0.002637733848, places=15)
        self.assertAlmostEqual(lookup[("bare", "axial", 100000)]["loss_W"], 0.001262839203, places=14)
        # PM020 terminal hz=0 groups are real DC Conduction solves; hz>0 are EddyCurrent
        dc_groups = [g for g in term["groups"] if g["hz"] == 0]
        ac_groups = [g for g in term["groups"] if g["hz"] != 0]
        self.assertEqual(len(dc_groups), 4)
        self.assertEqual(len(ac_groups), 12)
        for g in dc_groups:
            self.assertEqual(g["solver_solution_type"], "DC Conduction")
            self.assertEqual(g["solver_phase"], "DC")
            self.assertIn("R_dc", g["loss_formula"])
        for g in ac_groups:
            self.assertEqual(g["solver_solution_type"], "EddyCurrent (AC Magnetic)")
            self.assertEqual(g["solver_phase"], "AC")
        self.assertEqual(term["summary"]["n_dc_conduction_groups"], 4)
        self.assertEqual(term["summary"]["n_eddy_current_groups"], 12)
        self.assertIn("DC Conduction", term["scope"])
        self.assertIn("landed", term["scope"])
        self.assertIn("反焊盘", term["scope"])
        old = term["old_boundary"]
        self.assertEqual(old["state"], "FAILED")
        self.assertEqual(old["reason"], "via_sum_fraction")
        self.assertAlmostEqual(old["via_sum_fraction"], 0.19086673252399414, places=12)
        self.assertGreater(old["via_sum_fraction"], 0.05)
        notes = " ".join(term["boundary_notes"])
        self.assertIn("INSUFFICIENT_TERMINAL_EVIDENCE", notes)
        self.assertIn("UNVERIFIED", notes)
        self.assertIn("4.177", notes.replace(",", "."))
        self.assertEqual(term["summary"]["n_terminal_csv_rows"], 48)
        self.assertEqual(term["summary"]["n_groups"], 16)

    def test_terminal_balance_audit_import(self):
        tb = self.result["terminal_balance_audit"]
        self.assertTrue(tb["available"])
        self.assertEqual(tb["overall_status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertEqual(tb["overall_verdict"], "UNVERIFIED")
        self.assertIs(tb["terminal_balance_verified"], False)
        s = tb["summary"]
        self.assertEqual(s["cases_total"], 15)
        self.assertEqual(s["cases_solved"], 9)
        self.assertEqual(s["solved_cases_with_terminal_currents"], 0)
        self.assertEqual(s["solved_cases_with_terminal_voltages_or_drop"], 0)
        self.assertEqual(s["solved_cases_with_terminal_complex_power"], 0)
        self.assertEqual(s["solved_cases_with_canonical_terminal_block"], 0)
        self.assertEqual(s["solved_terminal_balance_pass"], [])

    def test_v016_benchmark_import(self):
        v16 = self.result["v016_2via_benchmark"]
        self.assertTrue(v16["available"])
        self.assertEqual(v16["status"], "VERIFIED_LIVE_BENCHMARK")
        self.assertIs(v16["verified_live_benchmark"], True)
        self.assertEqual(v16["source_tier"], "L3_MAXWELL_3D_LIVE")
        self.assertTrue(v16["mesh_convergence_all_passed"])
        rows = {c["case_id"]: c for c in v16["cases"]}
        self.assertEqual(set(rows), {"100000Hz_coarse", "100000Hz_fine", "400000Hz_coarse", "400000Hz_fine"})
        self.assertAlmostEqual(rows["100000Hz_coarse"]["r_ac_mohm"], 2.416328138, places=9)
        self.assertAlmostEqual(rows["100000Hz_fine"]["r_ac_mohm"], 2.415683894, places=9)
        self.assertAlmostEqual(rows["400000Hz_coarse"]["r_ac_mohm"], 2.561313438, places=9)
        self.assertAlmostEqual(rows["400000Hz_fine"]["r_ac_mohm"], 2.561306864, places=9)
        self.assertEqual(rows["100000Hz_coarse"]["total_mesh_elements"], 179101)
        self.assertEqual(rows["100000Hz_fine"]["total_mesh_elements"], 303938)
        self.assertEqual(rows["400000Hz_coarse"]["total_mesh_elements"], 179100)
        self.assertEqual(rows["400000Hz_fine"]["total_mesh_elements"], 303941)
        self.assertAlmostEqual(rows["100000Hz_fine"]["raw_solid_loss_w"], 0.001207841947, places=12)
        self.assertAlmostEqual(rows["400000Hz_fine"]["raw_solid_loss_w"], 0.001280653432, places=12)
        self.assertEqual(rows["100000Hz_coarse"]["solve_status"], "REFERENCED_V014")
        self.assertEqual(rows["400000Hz_fine"]["solve_status"], "SOLVED")
        mc = v16["mesh_convergence"]
        self.assertTrue(mc["100k"]["passed"])
        self.assertTrue(mc["400k"]["passed"])
        self.assertAlmostEqual(mc["100k"]["signed_relative_change_pct"], -0.026662107263846203, places=10)
        self.assertAlmostEqual(mc["400k"]["signed_relative_change_pct"], -0.000256665189906853, places=10)
        self.assertAlmostEqual(v16["frequency_trend"]["coarse"]["relative_change_400k_vs_100k_pct"], 6.000232241636039, places=9)
        self.assertAlmostEqual(v16["frequency_trend"]["fine"]["relative_change_400k_vs_100k_pct"], 6.0282295362275695, places=9)
        self.assertIs(v16["reproducibility"]["performed"], False)
        self.assertIn("NOT a transformer", v16["scope"])
        self.assertIn("no capture pads/antipads", v16["scope"])

    def test_v017_lowfreq_anchor_import(self):
        v17 = self.result["v017_lowfreq_anchor"]
        self.assertTrue(v17["available"])
        self.assertEqual(v17["status"], "UNVERIFIED_LIVE")
        self.assertIs(v17["is_certified_rdc"], False)
        self.assertIs(v17["is_dc_conduction_result"], False)
        self.assertIn("NOT_DC_CONDUCTION", v17["status_qualifier"])
        self.assertEqual(v17["anchor"]["kind"], "QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR")
        self.assertAlmostEqual(v17["anchor"]["frequency_hz"], 100.0)
        self.assertAlmostEqual(v17["anchor"]["r_ac_mohm"], 2.386988992, places=9)
        self.assertAlmostEqual(v17["anchor"]["raw_solid_loss_w"], 0.001193494496, places=12)
        cases = {c["case_id"]: c for c in v17["cases"]}
        self.assertEqual(set(cases), {"100hz_coarse", "1khz_coarse_optional"})
        self.assertAlmostEqual(cases["100hz_coarse"]["r_ac_mohm"], 2.386988992, places=9)
        self.assertAlmostEqual(cases["1khz_coarse_optional"]["r_ac_mohm"], 2.386992622, places=9)
        self.assertEqual(cases["100hz_coarse"]["mesh_max_length_mm"], 0.2)
        self.assertTrue(cases["100hz_coarse"]["solved"])
        self.assertTrue(v17["postchecks_not_performed"])
        self.assertTrue(any("NOT a DC Conduction" in lim or "quasi-DC" in lim for lim in v17["limitations"]))

    def test_v018_dc_blocked_import(self):
        dc = self.result["v018_dc_conduction"]
        self.assertTrue(dc["available"])
        self.assertEqual(dc["status"], "BLOCKED")
        self.assertIs(dc["real_dc_conduction_solved"], False)
        self.assertIs(dc["is_certified_rdc"], False)
        self.assertEqual(dc["preflight_summary"]["memory_gate_gb"], 5.0)
        self.assertAlmostEqual(dc["preflight_summary"]["memory_available_gb"], 4.177)
        self.assertIs(dc["preflight_summary"]["memory_gate_passed"], False)
        self.assertIsNone(dc["dc_anchor"]["raw_ohmic_loss_w"])
        self.assertIsNone(dc["dc_anchor"]["raw_ohmic_loss_w"])

    def test_matrix6k_and_16k5_reference_import(self):
        m6 = self.result["matrix6k_reference"]
        self.assertTrue(m6["available"])
        self.assertAlmostEqual(m6["recalculation"]["frequency_hz"], 615000.0)
        self.assertAlmostEqual(m6["recalculation"]["Pcu_W"], 46.75099504443411, places=9)
        self.assertEqual(m6["recalculation"]["source_class"], "L3_RECALC_FROM_STORED_MATRIX")
        c16 = self.result["candidate_16k5_interface"]
        self.assertTrue(c16["available"])
        self.assertEqual(c16["status"], "BLOCKED")
        self.assertEqual(c16["layers"], 16)
        self.assertEqual(c16["layout_candidate"], "SPPS x 4")
        self.assertEqual(c16["candidate_hz"], 400000)
        self.assertIsNone(c16["confirmed_netlist"])
        self.assertIsNone(c16["via_roles"])
        self.assertIsNone(c16["excitation"])
        self.assertIs(c16["migration"], False)

    def test_stage_coverage_and_results(self):
        cov = self.result["stage_coverage"]
        self.assertEqual(set(cov), {"A", "B", "C", "D", "E", "F", "thermal"})
        for stage in ("A", "B", "C"):
            self.assertTrue(cov[stage]["covered"], stage)
            self.assertEqual(cov[stage]["coverage"], "PARTIAL")
            self.assertFalse(cov[stage]["fully_covered"])
            self.assertTrue(cov[stage]["evidence_ids"])
            self.assertTrue(cov[stage]["gaps"])
        for stage in ("D", "E", "F", "thermal"):
            self.assertFalse(cov[stage]["covered"], stage)
            self.assertEqual(cov[stage]["coverage"], "NONE")
            self.assertEqual(cov[stage]["evidence_ids"], [])
        kinds = {row["kind"] for row in self.result["results"]}
        self.assertIn("spps_4layer", kinds)
        self.assertIn("terminal_2via_group", kinds)
        self.assertIn("v016_2via_benchmark", kinds)
        self.assertIn("v017_lowfreq_anchor", kinds)
        self.assertIn("matrix6k_reference", kinds)
        self.assertIn("candidate_16k5_interface", kinds)
        for row in self.result["results"]:
            self.assertNotIn(row["kind"], ("simulated", "fabricated"))
            self.assertIn("scope", row)
            self.assertTrue(row["scope"])

    def test_missing_root_graceful(self):
        with temp_dir() as td:
            r = import_existing_maxwell_results(root=td)
            self.assertTrue(r["ok"])
            self.assertEqual(r["status"], "NO_EVIDENCE_PRESENT")
            self.assertFalse(r["spps"]["available"])
            self.assertEqual(r["spps"]["status"], "MISSING")
            self.assertFalse(r["terminal_2via"]["available"])
            self.assertEqual(r["terminal_2via"]["status"], "MISSING")
            self.assertFalse(r["v016_2via_benchmark"]["available"])
            self.assertFalse(r["v017_lowfreq_anchor"]["available"])
            self.assertEqual(r["results"], [])
            self.assertEqual(r["missing_sources"], list(dict.fromkeys(r["missing_sources"])))
            self.assertGreater(len(r["missing_sources"]), 0)
            self.assertGreater(len(r["warnings"]), 0)
            for entry in r["evidence"]:
                self.assertFalse(entry["available"], entry["id"])
                for f in entry["files"]:
                    self.assertFalse(f["exists"])
                    self.assertIsNone(f["sha256"])
            for stage in ("A", "B", "C", "D", "E", "F", "thermal"):
                self.assertFalse(r["stage_coverage"][stage]["covered"])
            json.dumps(r, ensure_ascii=False, allow_nan=False)

    def test_partial_root_only_spps(self):
        with temp_dir() as td:
            rel = "artifacts/experiments/PM020-20261229-01a2c024/report/winding.json"
            dst = td / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, dst)
            r = import_existing_maxwell_results(root=td)
            self.assertTrue(r["ok"])
            self.assertEqual(r["status"], "PARTIAL_EVIDENCE_PRESENT")
            self.assertTrue(r["spps"]["available"])
            self.assertEqual(r["spps"]["status"], "VERIFIED")
            self.assertEqual(len(r["spps"]["runs"]), 2)
            self.assertFalse(r["terminal_2via"]["available"])
            self.assertIn("artifacts/experiments/PM020-20261229-01a2c024/report/summary.json", r["missing_sources"])
            self.assertTrue(r["stage_coverage"]["B"]["covered"])
            self.assertFalse(r["stage_coverage"]["A"]["covered"])

    def test_specs_and_preflight_with_empty_root(self):
        project = demo_project()
        with temp_dir() as td:
            specs = maxwell_stage_specs(project, root=td)
            self.assertTrue(specs["ok"])
            self.assertEqual(specs["by_stage"]["A"]["status"], "PLANNED")
            for stage in ("B", "C"):
                spec = specs["by_stage"][stage]
                self.assertEqual(spec["status"], "BLOCKED")
                self.assertIn("winding.outer_x_m", spec["missing_inputs"])
            with resource_patches():
                pf = preflight_maxwell_design("B", project, root=td)
            self.assertEqual(pf["status"], "BLOCKED")
            self.assertIn("MISSING_INPUTS", pf["blocking_reasons"])


# ---------------------------------------------------------------------------
# 6. Case spec generation, hashes, dry-run script, preflight gating
# ---------------------------------------------------------------------------


class TestCaseSpecAndPreflight(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = demo_project()

    def test_build_stage_b_spec_files_deterministic_and_json(self):
        with temp_dir() as td1, temp_dir() as td2:
            r1 = build_pyaedt_case_spec("B", self.project, td1)
            r2 = build_pyaedt_case_spec("B", self.project, td2)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["status"], "DRY_RUN")
            self.assertIs(r1["executed"], False)
            self.assertIs(r1["solver_invoked"], False)
            self.assertIs(r1["pyaedt_imported"], False)
            self.assertEqual(r1["hardware"], "NOT_RELEASED")
            self.assertEqual([Path(p).name for p in r1["written_files"]], ["maxwell_B_case_spec.json", "maxwell_B_pyaedt_dry_run.py"])
            self.assertEqual(sorted(p.name for p in td1.iterdir()), ["maxwell_B_case_spec.json", "maxwell_B_pyaedt_dry_run.py"])
            self.assertEqual(r1["spec_sha256"], r2["spec_sha256"])
            self.assertEqual(r1["spec_file_sha256"], r2["spec_file_sha256"])
            self.assertEqual(r1["script"]["sha256"], r2["script"]["sha256"])
            bytes1 = (td1 / "maxwell_B_case_spec.json").read_bytes()
            bytes2 = (td2 / "maxwell_B_case_spec.json").read_bytes()
            self.assertEqual(bytes1, bytes2)
            self.assertEqual(r1["spec_file_sha256"], hashlib.sha256(bytes1).hexdigest())
            self.assertEqual(r1["script"]["sha256"], sha256_file(td1 / "maxwell_B_pyaedt_dry_run.py"))
            file_obj = json.loads(bytes1.decode("utf-8"))
            self.assertEqual(file_obj["spec_sha256"], r1["spec_sha256"])
            body = {k: v for k, v in file_obj.items() if k != "spec_sha256"}
            self.assertEqual(md.canonical_sha256(body), r1["spec_sha256"])
            self.assertEqual(file_obj, r1["spec"])
            text = bytes1.decode("utf-8")
            self.assertNotIn("NaN", text)
            self.assertNotIn("Infinity", text)
            spec = file_obj
            self.assertEqual(spec["schema_version"], "studio_maxwell_case_spec_v1")
            self.assertEqual(spec["stage"], "B")
            self.assertEqual(spec["status"], "DRY_RUN")
            self.assertIs(spec["executed"], False)
            self.assertIs(spec["solver_neutral"], True)
            for key in ("geometry", "materials", "regions", "boundaries", "excitations", "ports", "terminals", "mesh_adaptive", "solver_by_quantity", "solver_settings", "simulation_plan", "outputs", "parameters", "preflight", "provenance"):
                self.assertIn(key, spec)
            self.assertEqual(spec["geometry"]["mode"], "PROJECT_4L_SPPS")
            self.assertIn("eddy_current", spec["solver_settings"])
            self.assertIn("dc_conduction", spec["solver_settings"])
            self.assertIn("core_loss", spec["solver_settings"])
            self.assertIn("thermal", spec["solver_settings"])
            self.assertEqual(spec["solver_settings"]["eddy_current"]["solution_type"], "EddyCurrent")
            self.assertEqual(spec["solver_settings"]["dc_conduction"]["solution_type"], "DC Conduction")
            self.assertEqual(spec["solver_settings"]["dc_conduction"]["setup_props_template"]["MaximumPasses"], 12)
            self.assertEqual(spec["solver_settings"]["eddy_current"]["setup_props_template"]["Frequency"], "200000Hz")
            self.assertIs(spec["solver_settings"]["thermal"]["maxwell_solver"], False)
            self.assertGreaterEqual(len(spec["simulation_plan"]), 2)
            for case in spec["simulation_plan"]:
                self.assertIs(case["executed"], False)
                self.assertTrue(case["status"].startswith("PLANNED") or case["status"].startswith("BLOCKED"), case)

    def test_generated_script_is_inert_preview(self):
        # Isolation: other test modules (e.g. T11 maxwell_audit) may already have imported
        # ansys/ansys.aedt in this process.  Only modules NEWLY added by this test count.
        before_modules = set(sys.modules)
        with temp_dir() as td, forbid_solver_imports():
            r = build_pyaedt_case_spec("B", self.project, td)
            script_path = Path(r["script"]["path"])
            text = script_path.read_text(encoding="utf-8")
            self.assertIn("DRY-RUN PREVIEW ONLY", text)
            self.assertIn("NOT_RELEASED", text)
            self.assertIn("SOLVER_INVOKED = False", text)
            for forbidden_token in ("import ansys", "import pyaedt", "from ansys", "from pyaedt", "subprocess", "socket", "urllib", "requests", ".analyze(", "os.system"):
                self.assertNotIn(forbidden_token, text, forbidden_token)
            tree = ast.parse(text)
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
            self.assertEqual(imported, {"__future__", "json", "pathlib"})
            with no_process_or_network_calls():
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    namespace = runpy.run_path(str(script_path), run_name="dry_run_preview_test")
                    rc = namespace["main"]()
                output = buf.getvalue()
            self.assertEqual(rc, 0)
            self.assertFalse(namespace["SOLVER_INVOKED"])
            self.assertTrue(namespace["DRY_RUN_ONLY"])
            self.assertEqual(namespace["HARDWARE"], "NOT_RELEASED")
            self.assertIn("DRY-RUN PREVIEW ONLY", output)
            self.assertIn(r["spec_sha256"], output)
            # preview loader reads the sibling spec
            preview = namespace["load_spec_preview"]()
            self.assertTrue(preview["ok"])
            self.assertEqual(preview["stage"], "B")
            self.assertEqual(preview["spec_sha256"], r["spec_sha256"])
            # no ansys*/pyaedt* module may be newly added by spec build or by the inert script
            self.assertEqual(new_forbidden_solver_modules(before_modules, set(sys.modules)), set())

    def test_build_stage_c_and_a_specs(self):
        with temp_dir() as td:
            rc = build_pyaedt_case_spec("C", self.project, td)
            self.assertTrue(rc["ok"])
            self.assertEqual(rc["status"], "DRY_RUN")
            self.assertIs(rc["executed"], False)
            spec_c = rc["spec"]
            self.assertEqual(spec_c["stage"], "C")
            self.assertEqual(spec_c["geometry"]["core"]["gap_m"], 0.0002)
            self.assertEqual(spec_c["solver_settings"]["core_loss"]["status"], "BLOCKED_REQUIRES_MATERIAL_CARD")
            core_cases = [c for c in spec_c["simulation_plan"] if c["case_id"] == "C_CORE_LOSS_conditional"]
            self.assertEqual(len(core_cases), 1)
            self.assertEqual(core_cases[0]["status"], "BLOCKED_REQUIRES_MATERIAL_CARD")
            self.assertEqual(core_cases[0]["solver"], "EddyCurrent/CoreLoss or Magnetic Transient")
            for case in spec_c["simulation_plan"]:
                self.assertIs(case["executed"], False)
            self.assertIn("core_loss", spec_c["solver_by_quantity"])
            self.assertFalse(spec_c["solver_by_quantity"]["core_loss"]["same_solver_as_copper_loss"])
            self.assertEqual({p["name"] for p in spec_c["ports"]}, {"I_P", "I_S"})
            # Stage A with script disabled writes only JSON
            ra = build_pyaedt_case_spec("A", self.project, td, write_script=False)
            self.assertTrue(ra["ok"])
            self.assertEqual(ra["status"], "DRY_RUN")
            self.assertIsNone(ra["script"])
            self.assertEqual([Path(p).name for p in ra["written_files"]], ["maxwell_A_case_spec.json"])
            spec_a = ra["spec"]
            self.assertEqual(spec_a["stage"], "A")
            dims = spec_a["geometry"]["dimensions"]
            self.assertAlmostEqual(dims["strip_length_m"], 0.012)
            self.assertAlmostEqual(dims["via_finished_diameter_m"], 0.00030)
            self.assertAlmostEqual(dims["pad_diameter_m"], 0.0008)
            self.assertAlmostEqual(dims["antipad_diameter_m"], 0.0007)
            self.assertTrue(dims["antipad_plane"]["floating_conductor"])
            self.assertFalse(dims["antipad_plane"]["terminated"])
            case_ids = [c["case_id"] for c in spec_a["simulation_plan"]]
            self.assertEqual(case_ids, ["A1_EC_coarse_100k", "A2_EC_fine_100k", "A3_EC_coarse_400k_optional", "A_DC1_coarse_1A"])
            by_id = {c["case_id"]: c for c in spec_a["simulation_plan"]}
            self.assertEqual(by_id["A_DC1_coarse_1A"]["solver"], "DC Conduction")
            self.assertEqual(by_id["A1_EC_coarse_100k"]["solver"], "EddyCurrent")
            self.assertIs(by_id["A_DC1_coarse_1A"]["executed"], False)

    def test_build_design_only_stages_blocked(self):
        with temp_dir() as td:
            for stage in ("D", "E", "F"):
                with self.subTest(stage=stage):
                    built = build_pyaedt_case_spec(stage, self.project, td)
                    self.assertFalse(built["ok"])
                    self.assertEqual(built["status"], "BLOCKED")
                    self.assertEqual(built["reason"], "MISSING_INPUTS")
                    self.assertIs(built["executed"], False)
                    self.assertIs(built["solver_invoked"], False)
                    self.assertEqual(built["written_files"], [])
                    self.assertIsNone(built["spec"])
                    self.assertIsNone(built["script"])
                    self.assertGreater(len(built["missing_inputs"]), 0)
            self.assertEqual(list(td.iterdir()), [])

    def test_build_does_not_call_process_network_or_solver(self):
        # Isolation: compare sys.modules before vs after; pre-existing ansys/ansys.aedt
        # modules from earlier test modules in the same process are not our import.
        before_modules = set(sys.modules)
        with temp_dir() as td, no_process_or_network_calls(), resource_patches(), forbid_solver_imports():
            r = build_pyaedt_case_spec("C", self.project, td)
            self.assertTrue(r["ok"])
            specs = maxwell_stage_specs(self.project)
            self.assertTrue(specs["ok"])
            imported = import_existing_maxwell_results()
            self.assertTrue(imported["ok"])
            self.assertEqual(new_forbidden_solver_modules(before_modules, set(sys.modules)), set())
            for f in r["written_files"]:
                self.assertTrue(Path(f).is_file())

    def test_preflight_ready_with_sufficient_resources(self):
        with resource_patches(available_gib=32.0, free_gib=100.0):
            for stage, gate in (("A", 6.713), ("B", 8.69), ("C", 14.163)):
                pf = preflight_maxwell_design(stage, self.project)
                self.assertTrue(pf["ok"])
                self.assertEqual(pf["status"], "READY", pf["blocking_reasons"])
                self.assertTrue(pf["ready"])
                self.assertIs(pf["executed"], False)
                self.assertIs(pf["solver_launched"], False)
                self.assertIs(pf["solver_invoked"], False)
                self.assertIs(pf["read_only"], True)
                mem = pf["resource_checks"]["memory"]
                self.assertEqual(mem["gate_gib"], gate)
                self.assertEqual(mem["floor_gib"], 5.0)
                self.assertIs(mem["threshold_never_lowered"], True)
                self.assertTrue(mem["passed"])
                self.assertAlmostEqual(mem["available_gib"], 32.0)
                self.assertTrue(pf["resource_checks"]["disk"]["passed"])
                self.assertTrue(pf["resource_checks"]["processes"]["passed"])
                self.assertEqual(pf["resource_checks"]["processes"]["running"], [])
                self.assertEqual(pf["blocking_reasons"], [])
                check_names = {c["name"]: c["status"] for c in pf["checks"]}
                self.assertEqual(check_names["memory_gate"], "PASS")
                self.assertEqual(check_names["disk_gate"], "PASS")
                self.assertEqual(check_names["aedt_process_gate"], "PASS")
                for entry in pf["file_integrity"]:
                    self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")

    def test_preflight_memory_gate_never_lowered(self):
        # Below stage gate even if above 5 GiB floor
        with resource_patches(available_gib=8.68, free_gib=100.0):
            pf = preflight_maxwell_design("B", self.project)
        self.assertEqual(pf["status"], "BLOCKED")
        self.assertFalse(pf["ready"])
        self.assertIn("MEMORY_BELOW_GATE", pf["blocking_reasons"])
        self.assertFalse(pf["resource_checks"]["memory"]["passed"])
        self.assertEqual(pf["resource_checks"]["memory"]["gate_gib"], 8.69)
        # Below 5 GiB floor for A
        with resource_patches(available_gib=4.9, free_gib=100.0):
            pf_a = preflight_maxwell_design("A", self.project)
        self.assertEqual(pf_a["status"], "BLOCKED")
        self.assertIn("MEMORY_BELOW_GATE", pf_a["blocking_reasons"])
        self.assertEqual(pf_a["resource_checks"]["memory"]["gate_gib"], 6.713)
        self.assertEqual(pf_a["resource_checks"]["memory"]["floor_gib"], 5.0)
        # Memory probe unavailable fails closed
        with resource_patches(available_gib=None, free_gib=100.0, mem_error="probe failed"):
            pf_none = preflight_maxwell_design("B", self.project)
        self.assertEqual(pf_none["status"], "BLOCKED")
        self.assertIn("MEMORY_PROBE_UNAVAILABLE", pf_none["blocking_reasons"])
        self.assertEqual(pf_none["resource_checks"]["memory"]["status"], "UNVERIFIED")

    def test_preflight_process_and_disk_gates(self):
        with resource_patches(available_gib=32.0, free_gib=100.0, running=[{"name": "ansysedt.exe", "pid": 20600}]):
            pf = preflight_maxwell_design("A", self.project)
        self.assertEqual(pf["status"], "BLOCKED")
        self.assertFalse(pf["ready"])
        self.assertIn("EXISTING_AEDT_PROCESS_RUNNING", pf["blocking_reasons"])
        procs = pf["resource_checks"]["processes"]
        self.assertTrue(procs["aedt_or_engine_running"])
        self.assertEqual(procs["running"], [{"name": "ansysedt.exe", "pid": 20600}])
        self.assertFalse(procs["passed"])
        self.assertIn("never killed", procs["action"])
        with resource_patches(available_gib=32.0, free_gib=100.0, probe_ok=False):
            pf2 = preflight_maxwell_design("B", self.project)
        self.assertEqual(pf2["status"], "BLOCKED")
        self.assertIn("PROCESS_PROBE_UNAVAILABLE", pf2["blocking_reasons"])
        with resource_patches(available_gib=32.0, free_gib=19.9):
            pf3 = preflight_maxwell_design("C", self.project)
        self.assertEqual(pf3["status"], "BLOCKED")
        self.assertIn("DISK_BELOW_GATE", pf3["blocking_reasons"])
        self.assertEqual(pf3["resource_checks"]["disk"]["gate_gib"], 20.0)

    def test_preflight_design_only_stage(self):
        with resource_patches():
            pf = preflight_maxwell_design("D", self.project)
            self.assertTrue(pf["ok"])
            self.assertEqual(pf["status"], "DESIGN_ONLY")
            self.assertFalse(pf["ready"])
            self.assertIn("DESIGN_ONLY_MISSING_3D_INPUTS", pf["blocking_reasons"])
            self.assertIn("MISSING_INPUTS", pf["blocking_reasons"])
            self.assertIs(pf["executed"], False)
            pf_e = preflight_maxwell_design("E", self.project)
            self.assertEqual(pf_e["status"], "DESIGN_ONLY")
            pf_f = preflight_maxwell_design("F", self.project)
            self.assertEqual(pf_f["status"], "DESIGN_ONLY")
            with temp_dir() as td:
                built = build_pyaedt_case_spec("D", self.project, td)
                self.assertFalse(built["ok"])
                self.assertEqual(built["status"], "BLOCKED")
                self.assertEqual(built["preflight"]["status"], "DESIGN_ONLY")

    def test_preflight_real_host_is_read_only_and_never_launches(self):
        pf = preflight_maxwell_design("A", self.project)
        self.assertTrue(pf["ok"])
        self.assertIn(pf["status"], {"READY", "BLOCKED"})
        self.assertIs(pf["executed"], False)
        self.assertIs(pf["solver_launched"], False)
        self.assertIs(pf["solver_invoked"], False)
        self.assertEqual(pf["resource_checks"]["memory"]["gate_gib"], 6.713)
        self.assertIs(pf["resource_checks"]["memory"]["threshold_never_lowered"], True)
        self.assertEqual(pf["resource_checks"]["disk"]["gate_gib"], 20.0)
        self.assertIn("read-only probe", pf["resource_checks"]["processes"]["action"])
        text = json.dumps(pf, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(text), pf)
        if pf["status"] == "BLOCKED":
            self.assertTrue(pf["blocking_reasons"])


# ---------------------------------------------------------------------------
# 7. Static isolation / no forbidden imports
# ---------------------------------------------------------------------------


class TestIsolationAndSourceAudit(unittest.TestCase):
    def test_module_imports_allow_only_internal_pcb_projection_and_read_only_probes(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "planarmag.studio.maxwell_winding":
                    self.assertEqual([alias.name for alias in node.names], ["project_stage_inputs"])
                    continue
                roots.add(node.module.split(".")[0])
        forbidden = {"subprocess", "socket", "urllib", "http", "requests", "ansys", "pyaedt", "win32com", "multiprocessing", "runpy", "pexpect"}
        self.assertFalse(roots & forbidden, roots & forbidden)
        self.assertTrue(roots.issubset({"__future__", "ctypes", "hashlib", "json", "math", "os", "re", "shutil", "collections", "pathlib", "typing", "psutil"}), roots)
        self.assertIn("import psutil", source)  # optional, wrapped in try/except inside _probe_processes
        for token in ("win32com", "pyfemm", "plecs", "jsonrpc", "https://", "http://"):
            self.assertNotIn(token, source, token)

    def test_module_calls_no_solver_or_subprocess_functions(self):
        tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
        calls = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Attribute):
                    calls.append(func.attr)
                elif isinstance(func, ast.Name):
                    calls.append(func.id)
        for forbidden_call in ("Popen", "check_output", "TerminateProcess", "kill", "system", "urlopen", "create_connection"):
            self.assertNotIn(forbidden_call, calls)
        # Never call an analyze routine (solver launch)
        self.assertNotIn("analyze", calls)
        self.assertNotIn("Maxwell3d", calls)

    def test_public_api_exports(self):
        for name in ("maxwell_stage_specs", "build_stage_plans", "import_existing_maxwell_results", "build_pyaedt_case_spec", "preflight_maxwell_design"):
            self.assertIn(name, md.__all__)
            self.assertTrue(callable(getattr(md, name)))

    def test_isolated_against_preexisting_ansys_modules_in_sys_modules(self):
        """Regression for T11-first runs: pre-existing ansys/ansys.aedt modules must be tolerated."""
        import types

        project = demo_project()
        names = ("ansys", "ansys.aedt", "ansys.aedt.core")
        sentinels = {name: types.ModuleType(name) for name in names}
        sentinels["ansys"].aedt = sentinels["ansys.aedt"]
        sentinels["ansys.aedt"].core = sentinels["ansys.aedt.core"]
        saved = {name: sys.modules.get(name) for name in names}
        saved_extra = {
            name: module for name, module in sys.modules.items()
            if (name == "pyaedt" or name.startswith("pyaedt."))
        }
        sys.modules.update(sentinels)
        try:
            before = set(sys.modules)
            with temp_dir() as td, resource_patches(), forbid_solver_imports():
                r = build_pyaedt_case_spec("B", project, td)
                self.assertTrue(r["ok"])
                with no_process_or_network_calls():
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        namespace = runpy.run_path(str(Path(r["script"]["path"])), run_name="preloaded_ansys_preview")
                        rc = namespace["main"]()
                self.assertEqual(rc, 0)
                self.assertIs(namespace["SOLVER_INVOKED"], False)
                built_c = build_pyaedt_case_spec("C", project, td / "c")
                self.assertTrue(built_c["ok"])
                specs = maxwell_stage_specs(project)
                self.assertTrue(specs["ok"])
                # Pre-existing ansys modules stay untouched; no new solver module is added.
                self.assertIs(sys.modules["ansys"], sentinels["ansys"])
                self.assertIs(sys.modules["ansys.aedt"], sentinels["ansys.aedt"])
                self.assertIs(sys.modules["ansys.aedt.core"], sentinels["ansys.aedt.core"])
                self.assertEqual(new_forbidden_solver_modules(before, set(sys.modules)), set())
        finally:
            for name in [n for n in list(sys.modules) if n == "ansys" or n.startswith("ansys.") or n == "pyaedt" or n.startswith("pyaedt.")]:
                if name not in saved and name not in saved_extra:
                    sys.modules.pop(name, None)
            for name, value in saved.items():
                if value is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = value
            for name, value in saved_extra.items():
                sys.modules[name] = value

    def test_no_external_calls_with_probes_patched(self):
        import psutil  # noqa: F401 - pre-import so socket/subprocess patches cannot affect imports
        project = demo_project()
        with temp_dir() as td, no_process_or_network_calls(), resource_patches():
            specs = maxwell_stage_specs(project)
            self.assertTrue(specs["ok"])
            self.assertEqual(len(specs["stages"]), 6)
            ev = import_existing_maxwell_results()
            self.assertTrue(ev["ok"])
            pf = preflight_maxwell_design("B", project)
            self.assertEqual(pf["status"], "READY")
            built = build_pyaedt_case_spec("B", project, td)
            self.assertTrue(built["ok"])
            self.assertIs(built["executed"], False)
            self.assertIs(built["solver_invoked"], False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
