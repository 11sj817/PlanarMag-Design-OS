"""Offline tests for PM-DOS Studio V1 thermal network and electro-thermal coupling (T14).

All tests are deterministic and offline: no FEMM/Maxwell/AEDT/PLECS solver, no
RPC, no socket and no subprocess is used.  Test numbers are illustrative
arithmetic only, never material or boundary data for real hardware.
Hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import ast
import copy
import json
import math
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import planarmag.studio.thermal_coupled as tc  # noqa: E402
from planarmag.analytical.thermal import via_barrel_thermal_resistance  # noqa: E402
from planarmag.analytical.thermal_dynamic import (  # noqa: E402
    pulse_temperature_rise_k,
    step_response_temperature_rise_k,
    via_array_thermal_resistance,
)
from planarmag.core.constants import (  # noqa: E402
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
)
from planarmag.studio.loss_analyzer import analyze_losses  # noqa: E402

ALPHA = COPPER_ALPHA_20_PER_K
RHO20 = COPPER_RHO_20_OHM_M
AMBIENT = 40.0


def single_node_project(
    rth: float = 5.0,
    p_cu: float = 10.0,
    p_core: float | None = 0.0,
    *,
    ambient: float = AMBIENT,
    extra_thermal: dict | None = None,
) -> dict:
    losses: dict = {"p_cu_w": p_cu}
    if p_core is not None:
        losses["p_core_w"] = p_core
    thermal = {
        "edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": rth}],
        "losses": losses,
    }
    if extra_thermal:
        thermal.update(extra_thermal)
    return {"ambient_c": ambient, "thermal": thermal}


def complete_loss_project() -> dict:
    """Project with complete layer-resolved copper loss and explicit Steinmetz core loss."""
    return {
        "ambient_c": 40.0,
        "frequency_hz": 100000.0,
        "winding": {
            "sequence": "PSPS",
            "primary_turns": 2,
            "secondary_turns": 2,
            "parallel_primary": 1,
            "parallel_secondary": 1,
            "foil_thickness_m": 5.0e-4,
            "foil_width_m": 0.01,
            "mean_turn_length_m": 0.1,
            "primary_current_rms_a": 1.0,
            "secondary_current_rms_a": 1.0,
            "copper_temperature_c": 20.0,
        },
        "core": {
            "b_pk_t": 0.1,
            "ve_m3": 1.0e-5,
            "temperature_c": 80.0,
            "steinmetz": {"k": 10.0, "alpha": 1.3, "beta": 2.5},
        },
        "thermal": {
            "edges": [
                {"node_a": "winding", "node_b": "core", "rth_k_per_w": 1.0},
                {"node_a": "core", "node_b": "ambient", "rth_k_per_w": 4.0},
            ],
            "c_th_j_per_k": {"winding": 1.5},
        },
    }


class TestNetworkAndContract(unittest.TestCase):
    def test_contract_shape_json_no_solver_no_mutation(self) -> None:
        project = single_node_project(rth=5.0, p_cu=10.0)
        original = copy.deepcopy(project)
        with mock.patch.object(socket, "socket", side_effect=AssertionError("socket must not be used")), mock.patch.object(
            subprocess, "Popen", side_effect=AssertionError("subprocess must not be used")
        ):
            result = tc.analyze_thermal(project)
        self.assertEqual(project, original, "analyze_thermal must not mutate its input")
        required = {
            "ok",
            "status",
            "nodes",
            "network",
            "boundary",
            "sources",
            "iterations",
            "result",
            "hotspot",
            "checks",
            "warnings",
            "limitations",
            "hardware",
        }
        self.assertTrue(required.issubset(result.keys()))
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "VALID")
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        self.assertIs(result["provenance"]["solver_invoked"], False)
        self.assertIs(result["provenance"]["rpc_or_network_invoked"], False)
        self.assertTrue(any("NOT_RELEASED" in x for x in result["limitations"]))
        self.assertTrue(any("3-D CFD/FEA" in x or "CFD" in x for x in result["limitations"]))
        # Strict JSON round trip (no NaN/Infinity, plain Python types).
        encoded = json.dumps(result, allow_nan=False)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["hardware"], "NOT_RELEASED")
        self.assertEqual(tc.thermal_to_json(result), encoded)
        self.assertEqual(set(result["nodes"]), {"winding", "ambient"})
        self.assertEqual(result["nodes"]["ambient"]["status"], "FIXED")
        self.assertAlmostEqual(result["nodes"]["ambient"]["temperature_c"], AMBIENT, places=12)

    def test_module_imports_no_solver_rpc_or_network(self) -> None:
        source_path = Path(tc.__file__)
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        forbidden_roots = {"socket", "subprocess", "requests", "urllib", "http", "ftplib", "smtplib", "aiohttp"}
        for name in imported:
            root = name.split(".")[0]
            self.assertNotIn(root, forbidden_roots, f"forbidden import {name}")
            self.assertFalse(name.startswith("planarmag.solvers"), f"solver import forbidden: {name}")
        # Only the standard library, numpy and allow-listed planarmag analytical/studio modules.
        allowed_roots = {"__future__", "collections", "copy", "json", "math", "re", "numbers", "typing", "numpy", "planarmag"}
        for name in imported:
            self.assertIn(name.split(".")[0], allowed_roots, f"unexpected import {name}")
        for name in imported:
            if name.startswith("planarmag."):
                self.assertTrue(
                    name.startswith("planarmag.analytical.")
                    or name == "planarmag.core.constants"
                    or name == "planarmag.studio"
                    or name.startswith("planarmag.studio."),
                    f"unexpected planarmag import {name}",
                )

    def test_repository_demo_project_missing_explicit_thermal_unverified(self) -> None:
        project_path = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
        project = json.loads(project_path.read_text(encoding="utf-8"))
        original = copy.deepcopy(project)
        result = tc.analyze_thermal(project)
        self.assertEqual(project, original)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertTrue(result["ok"])
        self.assertIsNone(result["result"])
        self.assertIsNone(result["hotspot"])
        self.assertEqual(result["iterations"], [])
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        missing = " | ".join(result["missing"])
        self.assertIn("project.thermal.rth_core_ambient_k_per_w", result["missing"])
        self.assertIn("project.thermal.rth_winding_ambient_k_per_w", result["missing"])
        self.assertIn("p_core_w", result["missing"])
        self.assertIn("thermal network resistance", missing)
        self.assertEqual(result["boundary"]["cooling_label"], "natural")
        self.assertFalse(result["boundary"]["numeric_boundary_supplied"])
        self.assertTrue(result["boundary"]["entries"] == [])
        self.assertTrue(
            any("metadata only" in w and "natural" in w and "fabricated" in w for w in result["warnings"]),
            result["warnings"],
        )
        self.assertEqual(set(result["nodes"]), {"winding", "core", "pcb", "ambient"})
        self.assertEqual(result["nodes"]["winding"]["status"], "UNSOLVED")
        self.assertIsNone(result["nodes"]["winding"]["temperature_c"])
        sources = {s["name"]: s for s in result["sources"]}
        # Auto read-only loss_analyzer gives classical-fallback copper loss and no core loss.
        self.assertAlmostEqual(sources["p_cu_w"]["power_w"], 0.13172704106404573, places=9)
        self.assertTrue(sources["p_cu_w"]["origin"].startswith("analyze_losses.summary."), sources["p_cu_w"]["origin"])
        self.assertEqual(sources["p_cu_w"]["node"], "winding")
        self.assertIsNone(sources["p_core_w"]["power_w"])
        self.assertEqual(sources["p_core_w"]["status"], "MISSING")
        self.assertEqual(result["loss_source"]["kind"], "auto.analyze_losses")
        self.assertEqual(result["loss_source"]["status"], "UNVERIFIED")
        self.assertTrue(any("UNVERIFIED" in w for w in result["warnings"]))

    def test_single_node_hand_calc_delta_t_equals_r_times_p(self) -> None:
        project = single_node_project(rth=5.0, p_cu=10.0, ambient=40.0)
        result = tc.analyze_thermal(project)
        self.assertEqual(result["status"], "VALID")
        self.assertAlmostEqual(result["nodes"]["winding"]["temperature_rise_k"], 50.0, places=9)
        self.assertAlmostEqual(result["nodes"]["winding"]["temperature_c"], 90.0, places=9)
        self.assertAlmostEqual(result["nodes"]["winding"]["temperature_k"], 363.15, places=9)
        self.assertAlmostEqual(result["result"]["max_temp_c"], 90.0, places=9)
        self.assertAlmostEqual(result["result"]["max_rise_k"], 50.0, places=9)
        self.assertEqual(result["hotspot"]["node"], "winding")
        self.assertAlmostEqual(result["hotspot"]["temperature_c"], 90.0, places=9)
        self.assertAlmostEqual(result["result"]["boundary_heat_out_w"], 10.0, places=9)
        self.assertLess(result["result"]["energy_residual_w"], 1e-9)
        self.assertEqual(result["network"]["topology"], "single_node")
        self.assertEqual(result["network"]["solver"], "planarmag.analytical.thermal.solve_thermal_network_1d")
        self.assertEqual(len(result["iterations"]), 1)
        self.assertEqual(result["iterations"][0]["mode"], "steady_state_direct")
        self.assertTrue(result["iterations"][0]["converged"])
        self.assertAlmostEqual(result["iterations"][0]["t_winding_c"], 90.0, places=9)
        self.assertAlmostEqual(result["iterations"][0]["p_total_w"], 10.0, places=9)
        checks = {c["id"]: c["status"] for c in result["checks"]}
        for check_id in (
            "inputs_valid",
            "thermal_network_defined",
            "resistances_positive",
            "network_connected_to_ambient",
            "loss_sources_present",
            "power_nonnegative",
            "matrix_conditioning",
            "power_balance",
            "energy_balance_residual",
            "edge_flow_consistency",
            "temperatures_finite_above_0k",
            "temperatures_not_below_ambient",
        ):
            self.assertEqual(checks[check_id], "PASS", check_id)
        self.assertEqual(checks["transient_available"], "UNVERIFIED")
        self.assertEqual(checks["max_temperature_limit"], "UNVERIFIED")
        # Zero-loss case stays at ambient and remains VALID.
        zero = tc.analyze_thermal(single_node_project(rth=5.0, p_cu=0.0, p_core=0.0, ambient=25.0))
        self.assertEqual(zero["status"], "VALID")
        self.assertAlmostEqual(zero["nodes"]["winding"]["temperature_c"], 25.0, places=9)
        self.assertAlmostEqual(zero["hotspot"]["temperature_rise_k"], 0.0, places=12)

    def test_two_node_series_divider_star_and_parallel_hand_calc(self) -> None:
        # Series divider: winding --R1=2--> core --R2=3--> ambient, 10 W at winding.
        series = {
            "ambient_c": 25.0,
            "thermal": {
                "edges": [
                    {"node_a": "winding", "node_b": "core", "rth_k_per_w": 2.0},
                    {"node_a": "core", "node_b": "ambient", "rth_k_per_w": 3.0},
                ],
                "losses": {"p_cu_w": 10.0, "p_core_w": 0.0},
            },
        }
        r = tc.analyze_thermal(series)
        self.assertEqual(r["status"], "VALID")
        self.assertEqual(r["network"]["topology"], "series_chain")
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 25.0 + 10.0 * (2.0 + 3.0), places=9)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 25.0 + 10.0 * 3.0, places=9)
        self.assertAlmostEqual(r["result"]["hotspot_to_ambient_rth_k_per_w"], 5.0, places=9)
        self.assertEqual(r["hotspot"]["node"], "winding")

        # Star network: independent branches to ambient.
        star = {
            "ambient_c": 20.0,
            "thermal": {
                "topology": "star",
                "star_rth_k_per_w": {"winding": 4.0, "core": 5.0},
                "losses": {"p_cu_w": 2.0, "p_core_w": 1.0},
            },
        }
        r = tc.analyze_thermal(star)
        self.assertEqual(r["status"], "VALID")
        self.assertEqual(r["network"]["topology"], "star")
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 20.0 + 2.0 * 4.0, places=9)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 20.0 + 1.0 * 5.0, places=9)

        # Two identical parallel edges (10 K/W each -> 5 K/W equivalent).
        parallel = {
            "ambient_c": 20.0,
            "thermal": {
                "edges": [
                    {"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 10.0},
                    {"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 10.0},
                ],
                "losses": {"p_cu_w": 4.0, "p_core_w": 0.0},
            },
        }
        r = tc.analyze_thermal(parallel)
        self.assertEqual(r["status"], "VALID")
        self.assertEqual(r["network"]["topology"], "single_node_parallel")
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 20.0 + 4.0 * 5.0, places=9)

        # Series preset: winding-core-pcb-ambient with R=[1,2,3], loads 2/1/0.5 W (via -> pcb).
        preset = {
            "ambient_c": 20.0,
            "thermal": {
                "topology": "series",
                "series_order": ["winding", "core", "pcb", "ambient"],
                "series_rth_k_per_w": [1.0, 2.0, 3.0],
                "losses": {"p_cu_w": 2.0, "p_core_w": 1.0, "p_via_w": 0.5},
            },
        }
        r = tc.analyze_thermal(preset)
        self.assertEqual(r["status"], "VALID")
        self.assertEqual(r["network"]["topology"], "series_chain")
        self.assertEqual(len(r["network"]["edges"]), 3)
        self.assertAlmostEqual(r["nodes"]["pcb"]["temperature_c"], 20.0 + 3.5 * 3.0, places=9)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 30.5 + 3.0 * 2.0, places=9)
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 36.5 + 2.0 * 1.0, places=9)
        sources = {s["name"]: s for s in r["sources"]}
        self.assertEqual(sources["p_via_w"]["node"], "pcb")
        self.assertAlmostEqual(r["nodes"]["pcb"]["power_w"], 0.5, places=12)

    def test_named_rth_keys_mapping_and_node_alias_board(self) -> None:
        project = {
            "ambient_c": 30.0,
            "thermal": {
                "rth_k_per_w": {"winding->core": 1.0, "board:ambient": 4.0},
                "rth_core_to_board_k_per_w": 2.0,
                "rth_ja_k_per_w": 99.0,  # unrecognized key must be ignored with warning, not used
                "losses": {"p_cu_w": 2.0, "p_core_w": 1.0},
            },
        }
        r = tc.analyze_thermal(project)
        self.assertEqual(r["status"], "WARN")
        self.assertIn("pcb", r["nodes"])
        self.assertNotIn("board", r["nodes"])
        self.assertEqual(r["network"]["topology"], "series_chain")
        # Total 3 W flows pcb->ambient: T_pcb = 30 + 3*4 = 42 C.
        # core->pcb carries core 1 W + winding 2 W = 3 W: T_core = 42 + 3*2 = 48 C.
        # winding->core carries 2 W: T_winding = 48 + 2*1 = 50 C.
        self.assertAlmostEqual(r["nodes"]["pcb"]["temperature_c"], 42.0, places=9)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 48.0, places=9)
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 50.0, places=9)
        self.assertTrue(any("rth_ja_k_per_w" in w for w in r["warnings"]))
        # build_thermal_network validates only ambient + network (losses are not required for topology).
        built = tc.build_thermal_network(project)
        self.assertEqual(built["status"], "VALID")
        self.assertEqual(len(built["edges"]), 3)
        self.assertEqual(built["network"]["topology"], "series_chain")
        self.assertEqual([n["name"] for n in built["nodes"]], ["winding", "core", "pcb", "ambient"])
        self.assertAlmostEqual(built["ambient_temp_c"], 30.0, places=12)
        json.dumps(built, allow_nan=False)

    def test_boundary_convection_interface_and_cooling_label_only(self) -> None:
        # Explicit h, area and interface resistance: R = 1/(25*0.02) + 1.0 = 3.0 K/W.
        project = {
            "ambient_c": 30.0,
            "thermal": {
                "boundary": {
                    "node": "core",
                    "h_conv_w_m2_k": 25.0,
                    "area_m2": 0.02,
                    "rth_interface_k_per_w": 1.0,
                    "cooling": "forced_air",
                },
                "losses": {"p_cu_w": 0.0, "p_core_w": 4.0},
            },
        }
        r = tc.analyze_thermal(project)
        self.assertEqual(r["status"], "VALID")
        self.assertAlmostEqual(r["network"]["edges"][0]["rth_k_per_w"], 3.0, places=12)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 30.0 + 4.0 * 3.0, places=9)
        entry = r["boundary"]["entries"][0]
        self.assertEqual(entry["boundary_kind"], "convection_h_area")
        self.assertAlmostEqual(entry["rth_ext_k_per_w"], 2.0, places=12)
        self.assertAlmostEqual(entry["rth_interface_k_per_w"], 1.0, places=12)
        self.assertAlmostEqual(entry["rth_total_k_per_w"], 3.0, places=12)
        self.assertEqual(entry["cooling"], "forced_air")
        self.assertEqual(r["boundary"]["cooling_label"], None)
        self.assertTrue(r["boundary"]["numeric_boundary_supplied"])

        # Top-level shorthand: boundary_node + rth_ext + interface, cooling label = liquid (label only).
        shorthand = {
            "ambient_c": 30.0,
            "thermal": {
                "cooling": "liquid",
                "boundary_node": "core",
                "rth_ext_k_per_w": 2.0,
                "rth_interface_k_per_w": 0.5,
                "losses": {"p_cu_w": 0.0, "p_core_w": 2.0},
            },
        }
        r = tc.analyze_thermal(shorthand)
        self.assertEqual(r["status"], "VALID")
        self.assertAlmostEqual(r["network"]["edges"][0]["rth_k_per_w"], 2.5, places=12)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 30.0 + 2.0 * 2.5, places=9)
        self.assertEqual(r["boundary"]["cooling_label"], "liquid")

        # Cooling label alone never fabricates h or Rth, for any label.
        for cooling in ("natural", "forced_air", "liquid", "custom_liquid_loop"):
            bad = {"ambient_c": 30.0, "thermal": {"cooling": cooling}}
            r = tc.analyze_thermal(bad)
            self.assertEqual(r["status"], "UNVERIFIED")
            self.assertIsNone(r["result"])
            self.assertFalse(r["boundary"]["numeric_boundary_supplied"])
            self.assertEqual(r["network"]["edges"], [])
            self.assertEqual(r["boundary"]["cooling_label"], cooling)
            self.assertTrue(
                any("metadata only" in w and cooling in w and "fabricated" in w for w in r["warnings"]),
                r["warnings"],
            )
            self.assertTrue(any("thermal network resistance" in m for m in r["missing"]))
            built = tc.build_thermal_network(bad)
            self.assertEqual(built["status"], "UNVERIFIED")
            self.assertEqual(built["edges"], [])

        # Conflicting boundary inputs (Rth and h simultaneously) are rejected.
        conflict = {"ambient_c": 30.0, "thermal": {"boundary": {"node": "core", "rth_ext_k_per_w": 2.0, "h_conv_w_m2_k": 10.0, "area_m2": 0.01}}}
        with self.assertRaises(ValueError):
            tc.analyze_thermal(conflict)
        # Missing area with h supplied -> UNVERIFIED naming area_m2, no fabricated area.
        missing_area = {
            "ambient_c": 30.0,
            "thermal": {
                "boundary_node": "core",
                "h_conv_w_m2_k": 20.0,
                "losses": {"p_cu_w": 0.0, "p_core_w": 1.0},
            },
        }
        r = tc.analyze_thermal(missing_area)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertTrue(any("area_m2" in m for m in r["missing"]))

    def test_via_array_thermal_resistance_parallel_matches_analytical(self) -> None:
        diameter = 3.0e-4
        plating = 2.5e-5
        length = 1.6e-3
        k_cu = 400.0
        count = 6
        single = via_barrel_thermal_resistance(diameter, plating, length, k_cu)
        area = math.pi * plating * (diameter + plating)
        self.assertAlmostEqual(single, length / (k_cu * area), places=10)
        array_only = via_array_thermal_resistance(count, single)
        array_with_extra = via_array_thermal_resistance(count, single, [100.0])
        self.assertAlmostEqual(array_only, single / count, places=10)
        self.assertAlmostEqual(array_with_extra, 1.0 / (count / single + 0.01), places=10)

        project = {
            "ambient_c": 40.0,
            "thermal": {
                "via_array": {
                    "node_a": "winding",
                    "node_b": "pcb",
                    "count": count,
                    "finished_diameter_m": diameter,
                    "plating_thickness_m": plating,
                    "length_m": length,
                    "k_w_m_k": k_cu,
                    "parallel_extra_paths_k_per_w": [100.0],
                },
                "edges": [{"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 10.0}],
                "losses": {"p_cu_w": 5.0, "p_core_w": 0.0},
            },
        }
        r = tc.analyze_thermal(project)
        self.assertEqual(r["status"], "VALID")
        via_edge = next(e for e in r["network"]["edges"] if e["method"].startswith("via_barrel"))
        self.assertAlmostEqual(via_edge["rth_k_per_w"], array_with_extra, places=10)
        via_meta = r["network"]["via_array"][0]
        self.assertAlmostEqual(via_meta["single_via_r_th_k_per_w"], single, places=10)
        self.assertAlmostEqual(via_meta["r_eq_k_per_w"], array_with_extra, places=10)
        self.assertEqual(via_meta["count"], count)
        self.assertEqual(via_meta["sources"]["k_w_m_k"], "project.thermal.via_array.k_w_m_k")
        self.assertAlmostEqual(r["nodes"]["pcb"]["temperature_c"], 40.0 + 5.0 * 10.0, places=9)
        self.assertAlmostEqual(
            r["nodes"]["winding"]["temperature_c"], 40.0 + 5.0 * (array_with_extra + 10.0), places=9
        )

        # Geometry may come from project.vias explicitly; k_w_m_k still must be supplied by the via spec.
        project_vias = copy.deepcopy(project)
        spec = project_vias["thermal"]["via_array"]
        for key in ("count", "finished_diameter_m", "plating_thickness_m", "length_m", "parallel_extra_paths_k_per_w"):
            spec.pop(key)
        project_vias["vias"] = {
            "count": count,
            "finished_diameter_m": diameter,
            "plating_m": plating,
            "length_m": length,
        }
        r2 = tc.analyze_thermal(project_vias)
        self.assertEqual(r2["status"], "VALID")
        self.assertAlmostEqual(r2["network"]["via_array"][0]["r_eq_k_per_w"], array_only, places=10)

        # Missing k_w_m_k is never defaulted -> UNVERIFIED with explicit missing path.
        project_missing_k = copy.deepcopy(project)
        project_missing_k["thermal"]["via_array"].pop("k_w_m_k")
        r3 = tc.analyze_thermal(project_missing_k)
        self.assertEqual(r3["status"], "UNVERIFIED")
        self.assertIsNone(r3["result"])
        self.assertIn("project.thermal.via_array.k_w_m_k", r3["missing"])
        self.assertEqual(r3["network"]["via_array"][0]["status"], "UNVERIFIED")

    def test_pcb_anisotropic_kz_kxy_optional_and_metadata(self) -> None:
        # z-direction: R = t / (k_z * A) = 0.001 / (0.3 * 0.0004) = 8.3333... K/W.
        project_z = {
            "ambient_c": 40.0,
            "thermal": {
                "pcb_conduction": {
                    "node_a": "winding",
                    "node_b": "pcb",
                    "thickness_m": 0.001,
                    "area_m2": 0.0004,
                    "k_z_w_m_k": 0.3,
                },
                "edges": [{"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 10.0}],
                "losses": {"p_cu_w": 2.0, "p_core_w": 0.0},
            },
        }
        r = tc.analyze_thermal(project_z)
        self.assertEqual(r["status"], "VALID")
        expected_r = 0.001 / (0.3 * 0.0004)
        pcb_edge = next(e for e in r["network"]["edges"] if e["method"] == "plane_wall_thermal_resistance(z)")
        self.assertAlmostEqual(pcb_edge["rth_k_per_w"], expected_r, places=10)
        self.assertAlmostEqual(r["nodes"]["pcb"]["temperature_c"], 40.0 + 2.0 * 10.0, places=9)
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 60.0 + 2.0 * expected_r, places=9)

        # xy-direction: R = L / (k_xy * A) = 0.02 / (20 * 0.001) = 1 K/W.
        project_xy = {
            "ambient_c": 40.0,
            "thermal": {
                "pcb": {
                    "node_a": "winding",
                    "node_b": "pcb",
                    "length_m": 0.02,
                    "area_m2": 0.001,
                    "k_xy_w_m_k": 20.0,
                },
                "edges": [{"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 10.0}],
                "losses": {"p_cu_w": 2.0, "p_core_w": 0.0},
            },
        }
        r = tc.analyze_thermal(project_xy)
        self.assertEqual(r["status"], "VALID")
        self.assertEqual(r["network"]["pcb_effective_k"]["direction"], "xy")
        self.assertAlmostEqual(r["network"]["pcb_effective_k"]["rth_k_per_w"], 1.0, places=12)
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 60.0 + 2.0 * 1.0, places=9)

        # k_z/k_xy only as metadata -> recorded with warning, no fabricated edge.
        meta = {
            "ambient_c": 40.0,
            "thermal": {
                "pcb": {"k_z_w_m_k": 0.3, "k_xy_w_m_k": 20.0},
                "edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}],
                "losses": {"p_cu_w": 1.0, "p_core_w": 0.0},
            },
        }
        r = tc.analyze_thermal(meta)
        self.assertEqual(r["status"], "WARN")
        self.assertEqual(r["network"]["pcb_effective_k"]["status"], "METADATA_ONLY")
        self.assertEqual(len(r["network"]["edges"]), 1)
        self.assertTrue(any("metadata only" in w for w in r["warnings"]))


class TestLossSourcesAndAllocation(unittest.TestCase):
    def test_source_allocation_core_winding_via_pcb_other_and_overrides(self) -> None:
        project = {
            "ambient_c": 20.0,
            "thermal": {
                "nodes": ["winding", "core", "via", "pcb", "hotspot", "ambient"],
                "edges": [
                    {"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 10.0},
                    {"node_a": "core", "node_b": "ambient", "rth_k_per_w": 10.0},
                    {"node_a": "via", "node_b": "pcb", "rth_k_per_w": 2.0},
                    {"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 8.0},
                    {"node_a": "hotspot", "node_b": "winding", "rth_k_per_w": 1.0},
                ],
                "losses": {"p_cu_w": 2.0, "p_core_w": 3.0, "p_via_w": 1.0, "p_other_w": 0.5},
                "loss_nodes": {"p_other_w": "hotspot"},
            },
        }
        r = tc.analyze_thermal(project)
        self.assertEqual(r["status"], "VALID")
        pb = r["result"]["power_by_node_w"]
        self.assertAlmostEqual(pb["winding"], 2.0, places=12)
        self.assertAlmostEqual(pb["core"], 3.0, places=12)
        self.assertAlmostEqual(pb["via"], 1.0, places=12)
        self.assertAlmostEqual(pb["pcb"], 0.0, places=12)  # pcb receives via heat only by conduction, no local source
        self.assertAlmostEqual(pb["hotspot"], 0.5, places=12)
        # Temperatures: hotspot 0.5 W flows through R=1 into winding, so winding->ambient carries 2.5 W:
        # winding = 20 + 2.5*10 = 45 C; hotspot = 45 + 0.5*1 = 45.5 C.
        # core = 20 + 3*10 = 50 C; via source 1 W -> pcb -> ambient (R=8): pcb 28 C, via 28 + 1*2 = 30 C.
        self.assertAlmostEqual(r["nodes"]["pcb"]["temperature_c"], 28.0, places=9)
        self.assertAlmostEqual(r["nodes"]["via"]["temperature_c"], 30.0, places=9)
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 45.0, places=9)
        self.assertAlmostEqual(r["nodes"]["hotspot"]["temperature_c"], 45.5, places=9)
        self.assertEqual(r["hotspot"]["node"], "core")
        sources = {s["name"]: s for s in r["sources"]}
        self.assertEqual(sources["p_cu_w"]["node"], "winding")
        self.assertEqual(sources["p_core_w"]["node"], "core")
        self.assertEqual(sources["p_via_w"]["node"], "via")
        self.assertEqual(sources["p_other_w"]["node"], "hotspot")
        self.assertEqual(sources["p_other_w"]["status"], "USED")
        for s in r["sources"]:
            self.assertEqual(s["origin"].split(".")[0], "project")

        # Without a via node p_via goes to pcb; p_other default pcb.
        fallback = {
            "ambient_c": 20.0,
            "thermal": {
                "edges": [
                    {"node_a": "winding", "node_b": "pcb", "rth_k_per_w": 1.0},
                    {"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 3.0},
                ],
                "losses": {"p_cu_w": 1.0, "p_core_w": 0.0, "p_via_w": 2.0},
            },
        }
        r = tc.analyze_thermal(fallback)
        self.assertEqual(r["status"], "VALID")
        self.assertAlmostEqual(r["result"]["power_by_node_w"]["pcb"], 2.0, places=12)
        sources = {s["name"]: s for s in r["sources"]}
        self.assertEqual(sources["p_via_w"]["node"], "pcb")

        # loss_nodes referencing an unknown node raises ValueError.
        bad = copy.deepcopy(fallback)
        bad["thermal"]["loss_nodes"] = {"p_cu_w": "nonexistent"}
        with self.assertRaises(ValueError):
            tc.analyze_thermal(bad)
        bad_key = copy.deepcopy(fallback)
        bad_key["thermal"]["loss_nodes"] = {"not_a_loss": "winding"}
        with self.assertRaises(ValueError):
            tc.analyze_thermal(bad_key)
        bad_ambient = copy.deepcopy(fallback)
        bad_ambient["thermal"]["loss_nodes"] = {"p_cu_w": "ambient"}
        with self.assertRaises(ValueError):
            tc.analyze_thermal(bad_ambient)

    def test_loss_result_priority_shapes_and_auto_fallback(self) -> None:
        project = {
            "ambient_c": 25.0,
            "thermal": {
                "edges": [
                    {"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 4.0},
                    {"node_a": "core", "node_b": "ambient", "rth_k_per_w": 3.0},
                    {"node_a": "via", "node_b": "ambient", "rth_k_per_w": 5.0},
                ],
                "losses": {"p_cu_w": 99.0, "p_core_w": 99.0},
            },
        }
        # analyze_losses-shaped result; harmonic-weighted copper total preferred when present.
        loss_result = {
            "status": "VALID",
            "summary": {
                "p_cu_total_w": 2.0,
                "p_cu_harmonic_total_w": 2.5,
                "core_loss_w": 1.5,
                "copper_temperature_c": 60.0,
            },
        }
        r = tc.analyze_thermal(project, loss_result=loss_result)
        self.assertEqual(r["status"], "WARN")  # both loss_result and explicit losses supplied
        self.assertTrue(any("loss_result takes precedence" in w for w in r["warnings"]))
        self.assertAlmostEqual(r["result"]["p_cu_w"], 2.5, places=12)
        self.assertAlmostEqual(r["result"]["p_core_w"], 1.5, places=12)
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 25.0 + 2.5 * 4.0, places=9)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 25.0 + 1.5 * 3.0, places=9)
        sources = {s["name"]: s for s in r["sources"]}
        self.assertEqual(sources["p_cu_w"]["origin"], "loss_result.summary.p_cu_harmonic_total_w")
        self.assertEqual(sources["p_core_w"]["origin"], "loss_result.summary.core_loss_w")
        self.assertEqual(r["loss_source"]["ref_temp_c"], 60.0)
        self.assertEqual(len(r["iterations"]), 1)

        # design_theory-shaped summary.
        dt_project = copy.deepcopy(project)
        dt_project["thermal"].pop("losses")
        dt_result = {
            "ok": True,
            "status": "PARTIAL",
            "summary": {"p_cu_w": 3.0, "p_core_w": 2.0, "p_via_w": 1.0},
        }
        r = tc.analyze_thermal(dt_project, loss_result=dt_result)
        self.assertEqual(r["status"], "WARN")
        self.assertAlmostEqual(r["result"]["p_cu_w"], 3.0, places=12)
        self.assertAlmostEqual(r["result"]["p_core_w"], 2.0, places=12)
        self.assertAlmostEqual(r["result"]["p_via_w"], 1.0, places=12)
        self.assertAlmostEqual(r["nodes"]["via"]["temperature_c"], 25.0 + 1.0 * 5.0, places=9)
        self.assertTrue(any("PARTIAL" in w for w in r["warnings"]))
        self.assertEqual(r["loss_source"]["kind"], "loss_result")
        self.assertEqual(r["loss_source"]["status"], "PARTIAL")

        # Unrecognized loss_result is a structural error.
        with self.assertRaises(ValueError):
            tc.analyze_thermal(dt_project, loss_result={"foo": 1.0})
        with self.assertRaises(ValueError):
            tc.analyze_thermal(dt_project, loss_result="not-a-dict")

        # options.losses explicit overrides project.thermal.losses.
        override = copy.deepcopy(project)
        r = tc.analyze_thermal(override, options={"losses": {"p_cu_w": 1.0, "p_core_w": 1.0}})
        self.assertEqual(r["status"], "VALID")
        self.assertAlmostEqual(r["result"]["p_cu_w"], 1.0, places=12)
        self.assertEqual(r["sources"][0]["origin"].split(".")[0], "options")

    def test_missing_losses_and_partial_losses_are_unverified(self) -> None:
        no_loss = {"ambient_c": 40.0, "thermal": {"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}]}}
        r = tc.analyze_thermal(no_loss)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertTrue(r["ok"])
        self.assertIsNone(r["result"])
        self.assertIsNone(r["hotspot"])
        self.assertEqual(r["iterations"], [])
        self.assertIn("p_cu_w", r["missing"])
        self.assertIn("p_core_w", r["missing"])
        self.assertTrue(all(s["power_w"] is None and s["status"] == "MISSING" for s in r["sources"]))
        self.assertTrue(any("analyze_losses" in w for w in r["warnings"]))
        self.assertTrue(any("design_theory" in w for w in r["warnings"]))

        # Partial: copper loss supplied, core loss missing -> solves with known Pcu, stays UNVERIFIED.
        partial = single_node_project(rth=5.0, p_cu=10.0, p_core=None, ambient=40.0)
        partial["output_power_w"] = 100.0
        r = tc.analyze_thermal(partial)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertTrue(r["ok"])
        self.assertIsNotNone(r["result"])
        self.assertIn("p_core_w", r["missing"])
        self.assertNotIn("p_cu_w", r["missing"])
        self.assertAlmostEqual(r["result"]["max_temp_c"], 90.0, places=9)
        self.assertAlmostEqual(r["result"]["total_loss_w"], 10.0, places=9)
        self.assertFalse(r["result"]["losses_complete"])
        self.assertFalse(r["result"]["efficiency_hint"]["status"] == "VALID")
        self.assertEqual(r["result"]["efficiency_hint"]["status"], "UNVERIFIED_PARTIAL")
        self.assertAlmostEqual(r["result"]["efficiency_hint"]["efficiency_estimate"], 100.0 / 110.0, places=12)
        sources = {s["name"]: s for s in r["sources"]}
        self.assertEqual(sources["p_core_w"]["status"], "MISSING")
        self.assertEqual(sources["p_cu_w"]["status"], "USED")
        checks = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(checks["loss_sources_present"], "UNVERIFIED")
        self.assertEqual(checks["max_temperature_limit"], "UNVERIFIED")

        # Explicit nonnegative zero core loss is valid and yields a complete VALID result.
        complete = single_node_project(rth=5.0, p_cu=10.0, p_core=0.0, ambient=40.0)
        complete["output_power_w"] = 100.0
        r = tc.analyze_thermal(complete)
        self.assertEqual(r["status"], "VALID")
        self.assertTrue(r["result"]["losses_complete"])
        self.assertEqual(r["result"]["efficiency_hint"]["status"], "VALID")
        self.assertAlmostEqual(r["result"]["efficiency_hint"]["efficiency_estimate"], 100.0 / 110.0, places=12)

        # No output power -> efficiency hint is None (not fabricated).
        no_pout = tc.analyze_thermal(single_node_project())
        self.assertIsNone(no_pout["result"]["efficiency_hint"])

    def test_design_theory_fallback_when_loss_analyzer_unavailable(self) -> None:
        project_path = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
        project = json.loads(project_path.read_text(encoding="utf-8"))
        with mock.patch(
            "planarmag.studio.loss_analyzer.analyze_losses", side_effect=RuntimeError("forced offline fallback test")
        ):
            r = tc.analyze_thermal(project)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertEqual(r["loss_source"]["kind"], "auto.design_theory")
        self.assertEqual(r["loss_source"]["status"], "PARTIAL")
        self.assertTrue(any("analyze_losses unavailable/failed" in w and "forced offline fallback test" in w for w in r["warnings"]))
        self.assertTrue(any("auto.design_theory" in w and "PARTIAL" in w for w in r["warnings"]))
        sources = {s["name"]: s for s in r["sources"]}
        self.assertAlmostEqual(sources["p_cu_w"]["power_w"], 0.13158366277904956, places=9)
        self.assertEqual(sources["p_cu_w"]["origin"], "design_theory.summary.p_cu_w")
        self.assertAlmostEqual(sources["p_via_w"]["power_w"], 0.012508493415219207, places=9)
        self.assertIsNone(sources["p_core_w"]["power_w"])
        self.assertIsNone(r["result"])
        self.assertIn("p_core_w", r["missing"])
        json.dumps(r, allow_nan=False)


class TestElectroThermalCoupling(unittest.TestCase):
    def test_copper_loss_temperature_iteration_converges_to_hand_fixed_point(self) -> None:
        project = single_node_project(
            rth=5.0,
            p_cu=10.0,
            p_core=None,
            ambient=40.0,
            extra_thermal={"losses": {"p_cu_w": 10.0, "p_core_w": 0.0, "copper_loss_ref_temp_c": 20.0}},
        )
        original = copy.deepcopy(project)
        result = tc.iterate_electrothermal(project, {"max_iter": 80, "tol_temp_k": 1e-7, "tol_loss_w": 1e-9})
        self.assertEqual(project, original)
        self.assertEqual(result["status"], "VALID")
        self.assertTrue(result["ok"])
        self.assertTrue(result["result"]["coupled"])
        self.assertTrue(result["result"]["converged"])
        self.assertEqual(result["result"]["termination_reason"], "converged")
        self.assertEqual(result["result"]["coupling_method"], "scale_copper")
        t_fixed = (AMBIENT + 5.0 * 10.0 * (1.0 - 20.0 * ALPHA)) / (1.0 - 5.0 * 10.0 * ALPHA)
        self.assertAlmostEqual(result["result"]["max_temp_c"], t_fixed, places=6)
        self.assertAlmostEqual(result["result"]["p_cu_w"], 10.0 * (1.0 + ALPHA * (t_fixed - 20.0)), places=6)
        self.assertAlmostEqual(result["result"]["max_rise_k"], t_fixed - AMBIENT, places=6)
        self.assertEqual(result["result"]["converged_iteration"], len(result["iterations"]))
        self.assertGreater(len(result["iterations"]), 3)
        # Iterates are recorded with T and P and increase monotonically from ambient.
        prev_t = AMBIENT
        prev_p = 10.0 * (1.0 + ALPHA * (AMBIENT - 20.0))
        for rec in result["iterations"]:
            for key in (
                "iteration",
                "t_winding_c",
                "p_cu_w",
                "p_core_w",
                "p_total_w",
                "node_temperatures_input_c",
                "node_temperatures_c",
                "max_map_change_k",
                "converged",
            ):
                self.assertIn(key, rec)
            self.assertGreaterEqual(rec["t_winding_c"], prev_t - 1e-9)
            self.assertGreaterEqual(rec["p_cu_w"], prev_p - 1e-12)
            self.assertAlmostEqual(rec["p_total_w"], rec["p_cu_w"] + rec["p_core_w"], places=12)
            prev_t = rec["t_winding_c"]
            prev_p = rec["p_cu_w"]
        self.assertTrue(result["iterations"][0]["converged"] is False)
        self.assertTrue(result["iterations"][-1]["converged"] is True)
        self.assertAlmostEqual(result["iterations"][0]["t_winding_c"], AMBIENT + 10.0 * 5.0 * (1.0 + ALPHA * 20.0), places=9)
        copper_model = result["result"]["copper_resistivity_model"]
        self.assertEqual(copper_model["rho20_ohm_m"], RHO20)
        self.assertEqual(copper_model["alpha_per_k"], ALPHA)
        self.assertEqual(copper_model["loss_reference_temp_c"], 20.0)
        self.assertEqual(result["result"]["core_loss_treated_as"], "temperature_independent_fixed")
        # Sources reflect the final coupled copper loss.
        sources = {s["name"]: s for s in result["sources"]}
        self.assertAlmostEqual(sources["p_cu_w"]["power_w"], result["result"]["p_cu_w"], places=12)
        self.assertTrue(sources["p_cu_w"]["coupling_adjusted"])
        self.assertAlmostEqual(sources["p_cu_w"]["base_power_w"], 10.0, places=12)
        self.assertEqual(sources["p_core_w"]["power_w"], 0.0)

        # Damping converges to the same fixed point (more iterations).
        damped = tc.iterate_electrothermal(
            project, {"max_iter": 200, "tol_temp_k": 1e-6, "tol_loss_w": 1e-8, "damping": 0.5}
        )
        self.assertEqual(damped["status"], "VALID")
        self.assertTrue(damped["result"]["converged"])
        self.assertAlmostEqual(damped["result"]["max_temp_c"], t_fixed, places=5)
        self.assertGreater(len(damped["iterations"]), len(result["iterations"]))

        # Starting above the fixed point converges downward.
        above = tc.iterate_electrothermal(
            project, {"max_iter": 100, "tol_temp_k": 1e-7, "tol_loss_w": 1e-9, "initial_winding_temp_c": 150.0}
        )
        self.assertEqual(above["status"], "VALID")
        self.assertTrue(above["result"]["converged"])
        self.assertAlmostEqual(above["result"]["max_temp_c"], t_fixed, places=6)
        self.assertGreater(above["iterations"][0]["t_winding_c"], t_fixed)

    def test_copper_scaling_reference_temperature_and_explicit_rho_alpha(self) -> None:
        # First iteration evaluates copper loss at the ambient initial temperature (40 degC)
        # scaled from an explicit reference temperature of 100 degC.
        project = single_node_project(
            rth=5.0,
            p_cu=10.0,
            p_core=None,
            ambient=40.0,
            extra_thermal={"losses": {"p_cu_w": 10.0, "p_core_w": 0.0, "copper_loss_ref_temp_c": 100.0}},
        )
        r = tc.iterate_electrothermal(project, {"max_iter": 1, "tol_temp_k": 1e-12, "tol_loss_w": 1e-12})
        self.assertEqual(r["status"], "WARN")
        self.assertFalse(r["result"]["converged"])
        self.assertEqual(r["result"]["termination_reason"], "max_iter_reached")
        first = r["iterations"][0]
        expected_p = 10.0 * (1.0 + ALPHA * (40.0 - 20.0)) / (1.0 + ALPHA * (100.0 - 20.0))
        self.assertAlmostEqual(first["p_cu_w"], expected_p, places=12)
        self.assertAlmostEqual(first["t_winding_c"], AMBIENT + 5.0 * expected_p, places=9)
        self.assertAlmostEqual(r["result"]["copper_loss_reference_temp_c"], 100.0, places=12)

        # Missing reference temperature -> explicit warning + default 20 degC (not silent).
        no_ref = single_node_project(
            rth=1.0,
            p_cu=0.1,
            p_core=0.0,
            ambient=40.0,
        )
        r = tc.iterate_electrothermal(no_ref, {"max_iter": 40, "tol_temp_k": 1e-7, "tol_loss_w": 1e-9})
        self.assertEqual(r["status"], "WARN")
        self.assertTrue(any("reference temperature not supplied" in w and "20.0" in w for w in r["warnings"]))
        self.assertAlmostEqual(r["result"]["copper_loss_reference_temp_c"], 20.0, places=12)
        self.assertTrue(r["result"]["converged"])

        # Explicit rho20 and alpha overrides via thermal/options are used in the model.
        custom = single_node_project(
            rth=5.0,
            p_cu=10.0,
            p_core=None,
            ambient=40.0,
            extra_thermal={
                "losses": {"p_cu_w": 10.0, "p_core_w": 0.0, "copper_loss_ref_temp_c": 20.0},
                "copper_rho20_ohm_m": 2.0e-8,
                "copper_alpha_per_k": 0.001,
            },
        )
        r = tc.iterate_electrothermal(custom, {"max_iter": 100, "tol_temp_k": 1e-8, "tol_loss_w": 1e-10})
        t_fixed = (40.0 + 50.0 * (1.0 - 0.001 * 20.0)) / (1.0 - 50.0 * 0.001)
        self.assertAlmostEqual(r["result"]["max_temp_c"], t_fixed, places=6)
        self.assertEqual(r["result"]["copper_resistivity_model"]["rho20_ohm_m"], 2.0e-8)
        self.assertEqual(r["result"]["copper_resistivity_model"]["alpha_per_k"], 0.001)
        self.assertEqual(r["result"]["copper_resistivity_model"]["rho20_source"], "project.thermal.copper_rho20_ohm_m")
        # Options override project values.
        r_opt = tc.iterate_electrothermal(
            custom,
            {
                "max_iter": 100,
                "tol_temp_k": 1e-8,
                "tol_loss_w": 1e-10,
                "alpha_per_k": 0.002,
                "rho20_ohm_m": 1.9e-8,
            },
        )
        self.assertEqual(r_opt["result"]["copper_resistivity_model"]["alpha_per_k"], 0.002)
        self.assertEqual(r_opt["result"]["copper_resistivity_model"]["alpha_source"], "options.alpha_per_k")

    def test_reanalyze_losses_method_with_complete_project(self) -> None:
        project = complete_loss_project()
        original = copy.deepcopy(project)
        base = analyze_losses(project)
        self.assertAlmostEqual(base["summary"]["core_loss_w"], 1.0, places=9)
        base_p_cu_20 = base["summary"]["p_cu_total_w"]
        expected_at_ambient = analyze_losses(project, {"copper_temperature_c": AMBIENT})
        result = tc.iterate_electrothermal(
            project,
            {"method": "reanalyze_losses", "max_iter": 40, "tol_temp_k": 0.01, "tol_loss_w": 1e-4},
        )
        self.assertEqual(project, original)
        self.assertEqual(result["result"]["coupling_method"], "reanalyze_losses")
        self.assertTrue(result["result"]["converged"])
        self.assertIn(result["status"], ("VALID", "WARN"))
        iterations = result["iterations"]
        self.assertGreaterEqual(len(iterations), 2)
        self.assertAlmostEqual(
            iterations[0]["p_cu_w"], expected_at_ambient["summary"]["p_cu_total_w"], places=12
        )
        self.assertGreater(iterations[-1]["p_cu_w"], iterations[0]["p_cu_w"])
        self.assertGreater(iterations[-1]["t_winding_c"], iterations[0]["t_winding_c"])
        self.assertAlmostEqual(result["result"]["p_core_w"], 1.0, places=9)
        self.assertAlmostEqual(result["result"]["max_temp_c"], iterations[-1]["t_winding_c"], places=12)
        self.assertEqual(result["result"]["core_loss_treated_as"], "temperature_independent_fixed")
        # Re-analysis copper loss at final winding temperature matches loss_analyzer directly.
        final_expected = analyze_losses(project, {"copper_temperature_c": iterations[-2]["t_winding_c"]})
        self.assertAlmostEqual(iterations[-1]["p_cu_w"], final_expected["summary"]["p_cu_total_w"], places=12)
        # No fabricated convergence: status WARN from sinusoidal assumption caveat / core fixed warning.
        self.assertIn("WARN", result["status"])
        self.assertGreater(base_p_cu_20, 0.0)

        # Non-coupled steady solve uses supplied losses as-is (no temperature scaling applied).
        steady = tc.analyze_thermal(project)
        self.assertTrue(steady["result"]["steady_state"])
        self.assertFalse(steady["result"]["coupled"])
        self.assertEqual(steady["result"]["coupling_method"], None)

    def test_thermal_runaway_and_divergence_return_fail_no_fake_convergence(self) -> None:
        # R*P0*alpha = 30*10*0.00393 = 1.179 > 1 -> no stable fixed point above ambient.
        runaway = single_node_project(
            rth=30.0,
            p_cu=10.0,
            p_core=None,
            ambient=40.0,
            extra_thermal={"losses": {"p_cu_w": 10.0, "p_core_w": 0.0, "copper_loss_ref_temp_c": 20.0}},
        )
        r = tc.iterate_electrothermal(runaway, {"max_iter": 60})
        self.assertEqual(r["status"], "FAIL")
        self.assertFalse(r["ok"])
        self.assertFalse(r["result"]["converged"])
        self.assertEqual(r["result"]["termination_reason"], "thermal_runaway_temperature_cap_exceeded")
        self.assertGreater(len(r["iterations"]), 2)
        self.assertTrue(all(rec["converged"] is False for rec in r["iterations"]))
        self.assertEqual(r["iterations"][-1]["status"], "FAIL")
        self.assertIn("error", r["iterations"][-1])
        self.assertGreater(r["iterations"][-1]["max_temp_c"], r["iterations"][0]["max_temp_c"])
        self.assertGreater(r["iterations"][-1]["p_cu_w"], r["iterations"][0]["p_cu_w"])
        self.assertTrue(any("FAILED" in w and "NOT converged" in w for w in r["warnings"]))
        checks = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(checks["electrothermal_convergence"], "FAIL")
        self.assertFalse(r["hotspot"]["converged"])
        self.assertFalse(r["hotspot"]["from_converged_iteration"])
        # Every iterate is still recorded (no silent clamp / fabricated convergence).
        self.assertEqual(len(r["iterations"]), r["iterations_count"])
        # No NaN/Infinity in the diverged result payload.
        json.dumps(r, allow_nan=False)

        # With a very high temperature cap, monotone residual growth is classified as divergence.
        r2 = tc.iterate_electrothermal(runaway, {"max_iter": 30, "runaway_temp_c": 1.0e12})
        self.assertEqual(r2["status"], "FAIL")
        self.assertEqual(r2["result"]["termination_reason"], "diverging_iteration")
        self.assertFalse(r2["result"]["converged"])
        self.assertTrue(all(rec["converged"] is False for rec in r2["iterations"]))

    def test_non_convergence_returns_warn_and_never_fake_convergence(self) -> None:
        project = single_node_project(
            rth=5.0,
            p_cu=10.0,
            p_core=None,
            ambient=40.0,
            extra_thermal={"losses": {"p_cu_w": 10.0, "p_core_w": 0.0, "copper_loss_ref_temp_c": 20.0}},
        )
        r = tc.iterate_electrothermal(project, {"max_iter": 2, "tol_temp_k": 1e-9, "tol_loss_w": 1e-12})
        self.assertEqual(r["status"], "WARN")
        self.assertTrue(r["ok"])
        self.assertFalse(r["result"]["converged"])
        self.assertEqual(r["result"]["termination_reason"], "max_iter_reached")
        self.assertEqual(len(r["iterations"]), 2)
        self.assertEqual(r["iterations"][-1]["status"], "WARN")
        self.assertTrue(all(rec["converged"] is False for rec in r["iterations"]))
        self.assertTrue(any("did not converge" in w for w in r["warnings"]))
        checks = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(checks["electrothermal_convergence"], "WARN")
        self.assertTrue(r["hotspot"]["temperature_c"] < 107.12)

        # Oscillating fixed-point map (simulated via a mocked read-only re-analysis)
        # is reported as oscillation WARN, never as converged.
        project_no_core = single_node_project(rth=5.0, p_cu=1.0, p_core=0.0, ambient=40.0)
        alternating = iter([1.0, 8.0] * 6)
        with mock.patch(
            "planarmag.studio.loss_analyzer.analyze_losses",
            side_effect=lambda *_args, **_kwargs: {
                "status": "VALID",
                "summary": {"p_cu_total_w": next(alternating, 8.0)},
            },
        ):
            osc = tc.iterate_electrothermal(
                project_no_core,
                {"method": "reanalyze_losses", "max_iter": 10, "tol_temp_k": 1e-6, "tol_loss_w": 1e-9},
            )
        self.assertEqual(osc["status"], "WARN")
        self.assertFalse(osc["result"]["converged"])
        self.assertEqual(osc["result"]["termination_reason"], "oscillation_detected")
        self.assertTrue(all(rec["converged"] is False for rec in osc["iterations"]))
        self.assertTrue(any("did not converge" in w and "oscillation_detected" in w for w in osc["warnings"]))
        temps = [rec["t_winding_c"] for rec in osc["iterations"]]
        self.assertTrue(any(abs(temps[i + 1] - temps[i]) > 1.0 for i in range(len(temps) - 1)))

    def test_core_loss_temperature_model_explicit_and_failure(self) -> None:
        project = {
            "ambient_c": 30.0,
            "thermal": {
                "edges": [
                    {"node_a": "winding", "node_b": "core", "rth_k_per_w": 1.0},
                    {"node_a": "core", "node_b": "ambient", "rth_k_per_w": 2.0},
                ],
                "losses": {"p_cu_w": 1.0, "p_core_w": 2.0, "copper_loss_ref_temp_c": 30.0},
                "core_loss_temperature_model": {
                    "type": "linear",
                    "t_ref_c": 30.0,
                    "slope_per_k": 0.01,
                    "source": "illustrative test factor, not material data",
                },
            },
        }
        original = copy.deepcopy(project)
        r = tc.iterate_electrothermal(project, {"max_iter": 100, "tol_temp_k": 1e-8, "tol_loss_w": 1e-10})
        self.assertEqual(project, original)
        self.assertEqual(r["status"], "VALID")
        self.assertTrue(r["result"]["converged"])
        self.assertEqual(r["result"]["core_loss_treated_as"], "temperature_factor_applied")
        self.assertTrue(r["result"]["core_loss_temperature_model_applied"])
        t_core = r["result"]["node_temperatures_c"]["core"]
        self.assertAlmostEqual(
            r["result"]["p_core_w"], 2.0 * (1.0 + 0.01 * (t_core - 30.0)), places=8
        )
        self.assertGreater(r["result"]["p_core_w"], 2.0)
        self.assertGreater(r["result"]["p_cu_w"], 1.0)
        model = r["result"]["core_loss_temperature_model"]
        self.assertEqual(model["type"], "linear")
        self.assertEqual(model["source"], "illustrative test factor, not material data")

        # Exponential factor model also works (positive slope -> increasing core loss).
        exp_project = copy.deepcopy(project)
        exp_project["thermal"]["core_loss_temperature_model"] = {
            "type": "exponential",
            "t_ref_c": 30.0,
            "slope_per_k": 0.005,
            "source": "illustrative test factor, not material data",
        }
        r_exp = tc.iterate_electrothermal(exp_project, {"max_iter": 100, "tol_temp_k": 1e-8, "tol_loss_w": 1e-10})
        self.assertEqual(r_exp["status"], "VALID")
        t_core_exp = r_exp["result"]["node_temperatures_c"]["core"]
        self.assertAlmostEqual(
            r_exp["result"]["p_core_w"], 2.0 * math.exp(0.005 * (t_core_exp - 30.0)), places=8
        )

        # Without an explicit model, core loss is held fixed and a warning is emitted.
        no_model = copy.deepcopy(project)
        no_model["thermal"].pop("core_loss_temperature_model")
        r_fixed = tc.iterate_electrothermal(no_model, {"max_iter": 100, "tol_temp_k": 1e-8, "tol_loss_w": 1e-10})
        self.assertEqual(r_fixed["status"], "WARN")
        self.assertEqual(r_fixed["result"]["core_loss_treated_as"], "temperature_independent_fixed")
        self.assertAlmostEqual(r_fixed["result"]["p_core_w"], 2.0, places=12)
        self.assertTrue(any("temperature-independent" in w for w in r_fixed["warnings"]))
        checks = {c["id"]: c["status"] for c in r_fixed["checks"]}
        self.assertEqual(checks["core_loss_temperature_dependence"], "WARN")

        # Model without provenance string -> warning (but still VALID if converged).
        no_source = copy.deepcopy(project)
        no_source["thermal"]["core_loss_temperature_model"].pop("source")
        r_ns = tc.iterate_electrothermal(no_source, {"max_iter": 100, "tol_temp_k": 1e-8, "tol_loss_w": 1e-10})
        self.assertEqual(r_ns["status"], "WARN")
        self.assertTrue(any("no 'source' provenance" in w for w in r_ns["warnings"]))

        # Factor becoming non-positive is reported as FAIL (evaluation failure), never hidden.
        bad_factor = copy.deepcopy(project)
        bad_factor["thermal"]["core_loss_temperature_model"] = {
            "type": "linear",
            "t_ref_c": 30.0,
            "slope_per_k": -1.0,
            "source": "deliberately nonphysical test model",
        }
        r_bad = tc.iterate_electrothermal(bad_factor, {"max_iter": 10})
        self.assertEqual(r_bad["status"], "FAIL")
        self.assertFalse(r_bad["ok"])
        self.assertFalse(r_bad["result"]["converged"])
        self.assertTrue(r_bad["result"]["termination_reason"].startswith("evaluation_failed"))
        checks = {c["id"]: c["status"] for c in r_bad["checks"]}
        self.assertEqual(checks["electrothermal_convergence"], "FAIL")

    def test_coupling_options_and_wrapper_validation(self) -> None:
        project = single_node_project(
            rth=5.0,
            p_cu=10.0,
            p_core=None,
            ambient=40.0,
            extra_thermal={"losses": {"p_cu_w": 10.0, "p_core_w": 0.0, "copper_loss_ref_temp_c": 20.0}},
        )
        steady = tc.analyze_thermal(project)
        self.assertFalse(steady["result"]["coupled"])
        coupled = tc.analyze_thermal(project, options={"electrothermal": True, "max_iter": 80, "tol_temp_k": 1e-7, "tol_loss_w": 1e-9})
        self.assertTrue(coupled["result"]["coupled"])
        self.assertTrue(coupled["result"]["converged"])
        self.assertGreater(coupled["result"]["max_temp_c"], steady["result"]["max_temp_c"])
        by_coupling = tc.analyze_thermal(
            project, options={"coupling": {"enabled": True, "method": "scale_copper", "max_iter": 80, "tol_temp_k": 1e-7, "tol_loss_w": 1e-9}}
        )
        self.assertAlmostEqual(by_coupling["result"]["max_temp_c"], coupled["result"]["max_temp_c"], places=9)
        by_mode = tc.analyze_thermal(
            project, options={"mode": "electrothermal", "max_iter": 80, "tol_temp_k": 1e-7, "tol_loss_w": 1e-9}
        )
        self.assertTrue(by_mode["result"]["coupled"])
        disabled = tc.analyze_thermal(project, options={"coupling": {"enabled": False}, "max_iter": 80})
        self.assertFalse(disabled["result"]["coupled"])
        iter_wrapper = tc.iterate_electrothermal(project, {"coupling": {"enabled": False}, "max_iter": 80, "tol_temp_k": 1e-7, "tol_loss_w": 1e-9})
        self.assertTrue(iter_wrapper["result"]["coupled"])

        for bad_options in (
            {"electrothermal": "yes"},
            {"mode": "not_a_mode"},
            {"coupling": {"method": "magic"}},
            {"max_iter": 0},
            {"max_iter": 2.5},
            {"tol_temp_k": 0.0},
            {"tol_loss_w": -1.0},
            {"damping": 0.0},
            {"damping": 1.5},
            {"damping": float("nan")},
            {"runaway_temp_c": 30.0},  # below ambient 40
            {"initial_winding_temp_c": -300.0},
            {"copper_loss_ref_temp_c": -300.0},
            {"core_loss_temperature_model": {"type": "cubic", "t_ref_c": 20.0, "slope_per_k": 0.0}},
            {"core_loss_temperature_model": {"type": "linear", "t_ref_c": 20.0}},
            {"core_loss_temperature_model": "linear"},
            {"core_loss_temperature_model": {"type": "linear", "t_ref_c": 20.0, "slope_per_k": float("inf")}},
        ):
            with self.subTest(options=bad_options):
                with self.assertRaises(ValueError):
                    tc.analyze_thermal(project, options=bad_options)
        with self.assertRaises(ValueError):
            tc.analyze_thermal(project, options="not-a-dict")
        with self.assertRaises(ValueError):
            tc.iterate_electrothermal("not-a-project")
        with self.assertRaises(ValueError):
            tc.iterate_electrothermal(project, options=["not", "a", "dict"])


class TestTransient(unittest.TestCase):
    def test_single_node_step_and_pulse_match_thermal_dynamic(self) -> None:
        project = single_node_project(
            rth=5.0,
            p_cu=10.0,
            p_core=0.0,
            ambient=40.0,
            extra_thermal={"c_th_j_per_k": {"winding": 2.0}},
        )
        # tau = R*C = 10 s; steady rise 50 K; at t=10 s: 50*(1-exp(-1)).
        expected_rise = 50.0 * (1.0 - math.exp(-1.0))
        expected_td = step_response_temperature_rise_k(10.0, 10.0, 5.0, 2.0)
        self.assertAlmostEqual(expected_rise, expected_td, places=12)

        with mock.patch.object(socket, "socket", side_effect=AssertionError("socket must not be used")):
            step = tc.transient_step_response(project, {"t_s": 10.0})
        self.assertEqual(step["status"], "VALID")
        self.assertEqual(step["method"], "single_node_first_order_thermal_dynamic")
        self.assertEqual(step["node"], "winding")
        self.assertAlmostEqual(step["tau_s"], 10.0, places=10)
        self.assertAlmostEqual(step["r_eq_k_per_w"], 5.0, places=10)
        self.assertEqual(step["c_th_j_per_k"], 2.0)
        self.assertAlmostEqual(step["rise_k"], expected_td, places=12)
        self.assertAlmostEqual(step["temperature_c"], 40.0 + expected_td, places=12)
        self.assertAlmostEqual(step["steady_rise_k"], 50.0, places=9)
        self.assertAlmostEqual(step["steady_temperature_c"], 90.0, places=9)
        self.assertAlmostEqual(step["node_rises_k"]["winding"], expected_td, places=12)
        self.assertEqual(step["pulse_duration_s"], None)
        self.assertEqual(step["hardware"], "NOT_RELEASED")
        self.assertEqual(step["steady_status"], "VALID")

        # t = 0 has zero rise; t -> large approaches steady state.
        self.assertAlmostEqual(tc.transient_step_response(project, {"t_s": 0.0})["rise_k"], 0.0, places=12)
        self.assertAlmostEqual(tc.transient_step_response(project, {"t_s": 1.0e6})["rise_k"], 50.0, places=9)

        # Rectangular pulse: 10 s on, evaluate at 15 s -> matches thermal_dynamic.pulse_temperature_rise_k.
        expected_pulse = pulse_temperature_rise_k(15.0, 10.0, 10.0, 5.0, 2.0)
        pulse = tc.transient_step_response(project, {"t_s": 15.0, "pulse_duration_s": 10.0})
        self.assertEqual(pulse["status"], "VALID")
        self.assertAlmostEqual(pulse["rise_k"], expected_pulse, places=12)
        self.assertAlmostEqual(pulse["temperature_c"], 40.0 + expected_pulse, places=12)
        self.assertAlmostEqual(pulse["pulse_duration_s"], 10.0, places=12)
        # During the pulse the pulse response equals the step response at the same time.
        during = tc.transient_step_response(project, {"t_s": 10.0, "pulse_duration_s": 10.0})
        self.assertAlmostEqual(during["rise_k"], expected_rise, places=12)

        # Embedded transient block in analyze_thermal matches and keeps steady values.
        embedded = tc.analyze_thermal(project, options={"transient": {"t_s": 10.0}})
        self.assertEqual(embedded["status"], "VALID")
        self.assertEqual(embedded["transient"]["status"], "VALID")
        self.assertTrue(embedded["transient"]["evaluated"])
        self.assertAlmostEqual(embedded["transient"]["rise_k"], expected_td, places=12)
        self.assertAlmostEqual(embedded["result"]["max_temp_c"], 90.0, places=9)
        embedded_short = tc.analyze_thermal(project, options={"t_s": 10.0})
        self.assertAlmostEqual(embedded_short["transient"]["rise_k"], expected_td, places=12)
        # Cth present but no transient requested -> capability/tau only, steady status unaffected.
        capability = tc.analyze_thermal(project)
        self.assertEqual(capability["status"], "VALID")
        self.assertEqual(capability["transient"]["status"], "VALID")
        self.assertFalse(capability["transient"]["evaluated"])
        self.assertIsNone(capability["transient"]["rise_k"])
        self.assertAlmostEqual(capability["transient"]["tau_s"], 10.0, places=10)
        checks = {c["id"]: c["status"] for c in capability["checks"]}
        self.assertEqual(checks["transient_available"], "PASS")

    def test_transient_multi_node_matrix_exponential_and_partial_cth_reduction(self) -> None:
        project = {
            "ambient_c": 25.0,
            "thermal": {
                "edges": [
                    {"node_a": "winding", "node_b": "core", "rth_k_per_w": 2.0},
                    {"node_a": "core", "node_b": "ambient", "rth_k_per_w": 3.0},
                ],
                "losses": {"p_cu_w": 10.0, "p_core_w": 0.0},
                "c_th_j_per_k": {"winding": 1.0, "core": 4.0},
            },
        }
        # t=0 -> zero rise; t->inf -> steady winding 25+50, core 25+30.
        r0 = tc.transient_step_response(project, {"t_s": 0.0})
        self.assertEqual(r0["status"], "VALID")
        self.assertEqual(r0["method"], "multinode_linear_matrix_exponential_eigh")
        self.assertAlmostEqual(r0["node_rises_k"]["winding"], 0.0, places=12)
        self.assertAlmostEqual(r0["node_rises_k"]["core"], 0.0, places=12)
        r_long = tc.transient_step_response(project, {"t_s": 1.0e6})
        self.assertAlmostEqual(r_long["node_rises_k"]["winding"], 50.0, places=8)
        self.assertAlmostEqual(r_long["node_rises_k"]["core"], 30.0, places=8)
        self.assertAlmostEqual(r_long["node_rises_k"]["winding"], r_long["steady_rise_k"], places=8)
        self.assertEqual(len(r_long["time_constants_s"]), 2)
        self.assertTrue(r_long["time_constants_s"][0] < r_long["time_constants_s"][1])
        self.assertAlmostEqual(r_long["tau_s"], r_long["time_constants_s"][-1], places=12)
        self.assertEqual(set(r_long["node_temperatures_c"]), {"winding", "core"})
        # Initial slope at t->0: C_w dT_w/dt = P_w -> rise ~ P_w/C_w * t = 10 * 1e-6 = 1e-5 K.
        r_small = tc.transient_step_response(project, {"t_s": 1.0e-6})
        self.assertAlmostEqual(r_small["node_rises_k"]["winding"], 1.0e-5, places=9)
        # Pulse superposition at t > t_on: positive step minus delayed step.
        t_on = 5.0
        t_eval = 8.0
        pulse = tc.transient_step_response(project, {"t_s": t_eval, "pulse_duration_s": t_on})
        s1 = tc.transient_step_response(project, {"t_s": t_eval})
        s2 = tc.transient_step_response(project, {"t_s": t_eval - t_on})
        self.assertAlmostEqual(
            pulse["node_rises_k"]["winding"],
            s1["node_rises_k"]["winding"] - s2["node_rises_k"]["winding"],
            places=12,
        )

        # Partial Cth: only winding has Cth; core is quasi-static -> Thevenin R_eq = 2 + 3 = 5 K/W.
        partial = copy.deepcopy(project)
        partial["thermal"]["c_th_j_per_k"] = {"winding": 1.0}
        r = tc.transient_step_response(partial, {"t_s": 5.0})
        expected = 50.0 * (1.0 - math.exp(-1.0))
        self.assertEqual(r["method"], "quasi_static_reduction_first_order_thermal_dynamic")
        self.assertAlmostEqual(r["r_eq_k_per_w"], 5.0, places=10)
        self.assertAlmostEqual(r["tau_s"], 5.0, places=10)
        self.assertAlmostEqual(r["rise_k"], expected, places=10)
        self.assertEqual(r["quasi_static_nodes"], ["core"])
        self.assertTrue(any("quasi-static" in w for w in r["warnings"]))
        self.assertEqual(r["status"], "WARN")  # requested transient with quasi-static assumption warning
        self.assertEqual(r["steady_status"], "WARN")
        # Explicit transient node without Cth -> UNVERIFIED missing c_th_j_per_k[node].
        r_none = tc.transient_step_response(partial, {"t_s": 5.0, "transient_node": "core"})
        self.assertEqual(r_none["status"], "UNVERIFIED")
        self.assertIn("c_th_j_per_k[core]", r_none["missing"])
        self.assertIsNone(r_none["rise_k"])
        # Invalid transient node / missing t_s / pulse without t_s / non-positive pulse -> ValueError.
        with self.assertRaises(ValueError):
            tc.transient_step_response(partial, {"t_s": 5.0, "transient_node": "nonexistent"})
        with self.assertRaises(ValueError):
            tc.transient_step_response(partial, {"t_s": 5.0, "transient_node": "ambient"})
        with self.assertRaises(ValueError):
            tc.transient_step_response(partial, {})
        with self.assertRaises(ValueError):
            tc.transient_step_response(partial, {"pulse_duration_s": 1.0})
        with self.assertRaises(ValueError):
            tc.transient_step_response(partial, {"t_s": 5.0, "pulse_duration_s": 0.0})
        with self.assertRaises(ValueError):
            tc.transient_step_response(partial, {"t_s": float("nan")})
        with self.assertRaises(ValueError):
            tc.transient_step_response(partial, {"t_s": -1.0})

    def test_transient_without_cth_unverified(self) -> None:
        project = single_node_project(rth=5.0, p_cu=10.0, p_core=0.0, ambient=40.0)
        steady = tc.analyze_thermal(project)
        self.assertEqual(steady["status"], "VALID")
        self.assertEqual(steady["transient"]["status"], "UNVERIFIED")
        self.assertFalse(steady["transient"]["evaluated"])
        self.assertIn("c_th_j_per_k", steady["transient"]["missing"])
        self.assertIsNone(steady["transient"]["rise_k"])
        self.assertIsNone(steady["transient"]["tau_s"])
        checks = {c["id"]: c["status"] for c in steady["checks"]}
        self.assertEqual(checks["transient_available"], "UNVERIFIED")

        requested = tc.analyze_thermal(project, options={"t_s": 5.0})
        self.assertEqual(requested["status"], "UNVERIFIED")
        self.assertIn("c_th_j_per_k", requested["missing"])
        self.assertEqual(requested["transient"]["status"], "UNVERIFIED")
        self.assertIsNone(requested["transient"]["rise_k"])
        checks = {c["id"]: c["status"] for c in requested["checks"]}
        self.assertEqual(checks["transient_response"], "UNVERIFIED")

        with_socket_guard = tc.transient_step_response(project, {"t_s": 5.0})
        self.assertEqual(with_socket_guard["status"], "UNVERIFIED")
        self.assertTrue(with_socket_guard["ok"])
        self.assertIn("c_th_j_per_k", with_socket_guard["missing"])
        self.assertIsNone(with_socket_guard["rise_k"])
        self.assertIsNone(with_socket_guard["temperature_c"])
        self.assertEqual(with_socket_guard["hardware"], "NOT_RELEASED")
        json.dumps(with_socket_guard, allow_nan=False)
        # Cth on an unknown node or on ambient is rejected.
        bad = single_node_project(extra_thermal={"c_th_j_per_k": {"core": 1.0}})
        with self.assertRaises(ValueError):
            tc.analyze_thermal(bad)
        bad_amb = single_node_project(extra_thermal={"c_th_j_per_k": {"ambient": 1.0}})
        with self.assertRaises(ValueError):
            tc.analyze_thermal(bad_amb)


class TestValidationAndLimits(unittest.TestCase):
    def test_illegal_inputs_rejected_with_value_error(self) -> None:
        def p(thermal: dict, **extra) -> dict:
            out = {"ambient_c": 40.0, "thermal": thermal}
            out.update(extra)
            return out

        cases = {
            "negative_rth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": -1.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "zero_rth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 0.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "nan_rth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": float("nan")}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "inf_rth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": float("inf")}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "bool_rth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": True}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "string_rth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": "5"}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "negative_power": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": -1.0, "p_core_w": 0.0}}),
            "nan_power": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": float("nan"), "p_core_w": 0.0}}),
            "inf_power": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": float("inf"), "p_core_w": 0.0}}),
            "bool_power": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": True, "p_core_w": 0.0}}),
            "negative_h": p({"boundary": {"node": "core", "h_conv_w_m2_k": -5.0, "area_m2": 0.01}, "losses": {"p_cu_w": 0.0, "p_core_w": 1.0}}),
            "zero_area": p({"boundary": {"node": "core", "h_conv_w_m2_k": 5.0, "area_m2": 0.0}, "losses": {"p_cu_w": 0.0, "p_core_w": 1.0}}),
            "nan_area": p({"boundary": {"node": "core", "h_conv_w_m2_k": 5.0, "area_m2": float("nan")}, "losses": {"p_cu_w": 0.0, "p_core_w": 1.0}}),
            "negative_interface": p({"boundary": {"node": "core", "rth_ext_k_per_w": 1.0, "rth_interface_k_per_w": -0.1}, "losses": {"p_cu_w": 0.0, "p_core_w": 1.0}}),
            "self_loop": p({"edges": [{"node_a": "winding", "node_b": "winding", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "missing_edge_nodes": p({"edges": [{"node_a": "winding", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "disconnected_singular": p({"edges": [{"node_a": "winding", "node_b": "core", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "declared_isolated_node": p({"nodes": ["winding", "pcb", "ambient"], "edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "series_not_ending_ambient": p({"topology": "series", "series_order": ["winding", "core"], "series_rth_k_per_w": [1.0], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "series_wrong_length": p({"topology": "series", "series_order": ["winding", "core", "ambient"], "series_rth_k_per_w": [1.0], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "unknown_topology": p({"topology": "mesh", "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "boundary_to_ambient": p({"boundary": {"node": "ambient", "rth_ext_k_per_w": 1.0}, "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "conflicting_boundary": p({"boundary": {"node": "core", "rth_ext_k_per_w": 1.0, "h_conv_w_m2_k": 10.0, "area_m2": 0.01}, "losses": {"p_cu_w": 0.0, "p_core_w": 1.0}}),
            "negative_cth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}, "c_th_j_per_k": {"winding": -1.0}}),
            "zero_cth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}, "c_th_j_per_k": {"winding": 0.0}}),
            "nan_cth": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}, "c_th_j_per_k": {"winding": float("nan")}}),
            "cth_ambient": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}, "c_th_j_per_k": {"ambient": 1.0}}),
            "cth_unknown_node": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}, "c_th_j_per_k": {"core": 1.0}}),
            "thermal_not_dict": {"ambient_c": 40.0, "thermal": [1, 2]},
            "via_negative_count": p({"via_array": {"node_a": "winding", "node_b": "pcb", "count": -2, "finished_diameter_m": 3e-4, "plating_thickness_m": 2.5e-5, "length_m": 1.6e-3, "k_w_m_k": 400.0}, "edges": [{"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 1.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "via_float_count": p({"via_array": {"node_a": "winding", "node_b": "pcb", "count": 6.5, "finished_diameter_m": 3e-4, "plating_thickness_m": 2.5e-5, "length_m": 1.6e-3, "k_w_m_k": 400.0}, "edges": [{"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 1.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "via_self_loop": p({"via_array": {"node_a": "pcb", "node_b": "pcb", "count": 2, "finished_diameter_m": 3e-4, "plating_thickness_m": 2.5e-5, "length_m": 1.6e-3, "k_w_m_k": 400.0}, "edges": [{"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 1.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "pcb_both_k_no_direction": p({"pcb": {"node_a": "winding", "node_b": "ambient", "thickness_m": 0.001, "length_m": 0.01, "area_m2": 0.0004, "k_z_w_m_k": 0.3, "k_xy_w_m_k": 20.0}, "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "pcb_bad_direction": p({"pcb": {"node_a": "winding", "node_b": "ambient", "direction": "y", "thickness_m": 0.001, "area_m2": 0.0004, "k_z_w_m_k": 0.3}, "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}),
            "ambient_abs_zero": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}, ambient_c=-273.15),
            "ambient_nan": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}, ambient_c=float("nan")),
            "ambient_missing_k_nan": {"ambient_temperature_k": float("nan"), "thermal": {"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}]}},
            "negative_output_power": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}, output_power_w=-5.0),
            "max_temp_nan": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}, max_temp_c=float("nan")),
            "max_temp_below_abs_zero": p({"edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}], "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}, max_temp_c=-300.0),
        }
        for name, project in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    tc.analyze_thermal(project)
        with self.assertRaises(ValueError):
            tc.analyze_thermal("not-a-project")
        with self.assertRaises(ValueError):
            tc.analyze_thermal({}, operating="bad")
        with self.assertRaises(ValueError):
            tc.build_thermal_network("not-a-project")
        with self.assertRaises(ValueError):
            tc.build_thermal_network({}, options="bad")
        # rth mapping with malformed pair / negative value.
        with self.assertRaises(ValueError):
            tc.analyze_thermal({"ambient_c": 40.0, "thermal": {"rth_k_per_w": {"winding": 1.0}, "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}})
        with self.assertRaises(ValueError):
            tc.analyze_thermal({"ambient_c": 40.0, "thermal": {"rth_k_per_w": {"winding-ambient": -1.0}, "losses": {"p_cu_w": 1.0, "p_core_w": 0.0}}})
        # Non-finite input in via array rejected.
        with self.assertRaises(ValueError):
            tc.analyze_thermal(
                p(
                    {
                        "via_array": {
                            "node_a": "winding",
                            "node_b": "pcb",
                            "count": 4,
                            "finished_diameter_m": 3.0e-4,
                            "plating_thickness_m": 2.5e-5,
                            "length_m": float("nan"),
                            "k_w_m_k": 400.0,
                        },
                        "edges": [{"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 1.0}],
                        "losses": {"p_cu_w": 1.0, "p_core_w": 0.0},
                    }
                )
            )

    def test_max_temperature_limit_check_and_margin(self) -> None:
        base = {
            "ambient_c": 40.0,
            "thermal": {
                "edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 5.0}],
                "losses": {"p_cu_w": 10.0, "p_core_w": 0.0},
            },
        }
        ok_limit = copy.deepcopy(base)
        ok_limit["max_temp_c"] = 100.0
        r = tc.analyze_thermal(ok_limit)
        self.assertEqual(r["status"], "VALID")
        self.assertAlmostEqual(r["hotspot"]["temperature_c"], 90.0, places=9)
        self.assertAlmostEqual(r["hotspot"]["margin_k"], 10.0, places=9)
        checks = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(checks["max_temperature_limit"], "PASS")
        self.assertEqual(r["result"]["max_temp_c_limit"], 100.0)
        self.assertAlmostEqual(r["result"]["max_temp_margin_k"], 10.0, places=9)

        # Exceeding an explicit limit -> FAIL with a clear warning and failing check.
        exceed = copy.deepcopy(base)
        exceed["max_temp_c"] = 80.0
        r = tc.analyze_thermal(exceed)
        self.assertEqual(r["status"], "FAIL")
        self.assertFalse(r["ok"])
        self.assertAlmostEqual(r["hotspot"]["margin_k"], -10.0, places=9)
        checks = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(checks["max_temperature_limit"], "FAIL")
        self.assertTrue(any("exceeds max_temp_c" in w and "10" in w for w in r["warnings"]))
        # operating override of max_temp_c takes priority over project.
        exceed["thermal"]["max_temp_c"] = 80.0
        r = tc.analyze_thermal(exceed, operating={"max_temp_c": 100.0})
        self.assertEqual(r["status"], "VALID")
        self.assertAlmostEqual(r["hotspot"]["max_temp_c_limit"], 100.0, places=9)

    def test_physical_temperature_below_ambient_impossible_and_checks_consistent(self) -> None:
        # Only non-negative powers are accepted, so every connected node must be >= ambient.
        project = {
            "ambient_c": -10.0,
            "thermal": {
                "edges": [
                    {"node_a": "winding", "node_b": "core", "rth_k_per_w": 0.5},
                    {"node_a": "core", "node_b": "pcb", "rth_k_per_w": 1.5},
                    {"node_a": "pcb", "node_b": "ambient", "rth_k_per_w": 2.0},
                ],
                "losses": {"p_cu_w": 3.0, "p_core_w": 2.0},
            },
        }
        r = tc.analyze_thermal(project)
        self.assertEqual(r["status"], "VALID")
        for name in ("winding", "core", "pcb"):
            self.assertGreaterEqual(r["nodes"][name]["temperature_c"], -10.0)
            self.assertGreater(r["nodes"][name]["temperature_k"], 0.0)
        self.assertEqual(r["hotspot"]["node"], "winding")
        # Hand calc: total 5 W flows pcb->ambient -> T_pcb = -10 + 5*2 = 0 C.
        # core->pcb flow is 5 W -> T_core = 0 + 5*1.5 = 7.5 C.
        # winding->core flow is 3 W -> T_winding = 7.5 + 3*0.5 = 9.0 C.
        self.assertAlmostEqual(r["nodes"]["pcb"]["temperature_c"], 0.0, places=9)
        self.assertAlmostEqual(r["nodes"]["core"]["temperature_c"], 7.5, places=9)
        self.assertAlmostEqual(r["nodes"]["winding"]["temperature_c"], 9.0, places=9)
        # Independent hand re-check of energy balance and edge flows from reported temperatures.
        self.assertAlmostEqual(r["result"]["boundary_heat_out_w"], 5.0, places=9)
        self.assertAlmostEqual(sum(r["result"]["power_by_node_w"].values()), 5.0, places=12)
        self.assertLess(r["result"]["energy_residual_w"], 1e-9)
        self.assertLess(r["result"]["max_edge_flow_residual_w"], 1e-9)
        checks = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(checks["temperatures_not_below_ambient"], "PASS")
        self.assertEqual(checks["energy_balance_residual"], "PASS")
        self.assertEqual(checks["edge_flow_consistency"], "PASS")
        # Also works below 0 degC ambient with a very cold explicit ambient (-200 C).
        cold = copy.deepcopy(project)
        cold["ambient_c"] = -200.0
        r_cold = tc.analyze_thermal(cold)
        self.assertEqual(r_cold["status"], "VALID")
        self.assertAlmostEqual(r_cold["nodes"]["winding"]["temperature_c"], -200.0 + 19.0, places=9)
        self.assertGreater(r_cold["nodes"]["winding"]["temperature_k"], 0.0)


if __name__ == "__main__":
    unittest.main()
