"""Offline-first tests for the V0.1.6 4-layer foil copper-mesh convergence + air-mesh sensitivity study.

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_multilayer_mesh_v016.py``
    (config validation, geometry/circuit reuse from V0.1.5, plan order/case ids,
    synthetic case records, copper-mesh convergence analysis, air-mesh sensitivity,
    summary / Dowell / topology-trend / interpretation aggregation, three-state
    classification, V0.1.5 read-only reproducibility helper, markdown rendering);
  * mocked offline driver tests (fake FEMM session + fake readout in a temp dir;
    never touches FEMM or ``artifacts/``) including time-budget skipping and
    unavailable-environment handling;
  * read-only re-derivation of the delivered ``multilayer_mesh_v016.json`` / ``.md``
    when present: 8 real cases, per-layer KCL / block KCL / power identity,
    F_R / R_ac re-derivation, Dowell re-computation with ``FoilLayer`` /
    ``foil_layer_sequence_loss``, convergence / air-mesh verdicts, V0.1.5
    reproducibility and cleanup manifest.
Opt-in live run:
  * set ``PMDOS_RUN_FEMM_AC_MULTILAYER_MESH=1`` to solve two real copper-mesh
    levels (0.035 and 0.020 mm) of the block topology at 100 kHz in a temporary
    directory (never touches ``artifacts/``).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.dowell.engine import FoilLayer, foil_layer_sequence_loss  # noqa: E402
from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_multilayer_mesh_v016"
_SPEC = importlib.util.spec_from_file_location(
    _MOD_NAME, ROOT / "scripts" / "run_femm_ac_multilayer_mesh_v016.py"
)
assert _SPEC is not None and _SPEC.loader is not None
mesh016 = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = mesh016
_SPEC.loader.exec_module(mesh016)
scan = mesh016._v015  # reused V0.1.5 module (loaded by path inside V0.1.6)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
MESH_JSON = ARTIFACT_DIR / "multilayer_mesh_v016.json"
MESH_MD = ARTIFACT_DIR / "multilayer_mesh_v016.md"
V015_JSON = ARTIFACT_DIR / "multilayer_scan_v015.json"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 300 * 1024

BASE_LAYER_FR = {
    "block": [1.8, 8.2, 8.2, 1.8],
    "interleaved": [1.9, 1.9, 1.9, 1.9],
}
DEFAULT_LEVEL_SCALES = {0: 1.02, 1: 1.005, 2: 1.0}
DEFAULT_NODES = {0: 33000, 1: 76000, 2: 210000}
DEFAULT_ELEMENTS = {0: 66000, 1: 152000, 2: 420000}


# ---------------------------------------------------------------------------
# Synthetic helpers (never touch FEMM or artifacts)
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _synthetic_raw(
    entry: dict,
    cfg_base,
    layer_f_r: list[float],
    *,
    nodes: int = 1234,
    elements: int = 2345,
) -> dict:
    """Synthetic raw FEMM readout that satisfies (or lets the test deliberately violate) the checks."""
    topo = entry["topology"]
    signs = scan.SIGN_PATTERNS[topo]
    i_peak = float(cfg_base.current_per_layer_peak_a)
    r_dc_layer = cfg_base.r_dc_layer_ohm
    p_blocks = [0.5 * i_peak**2 * r_dc_layer * float(fr) for fr in layer_f_r]
    x_layers = [0.05, 0.02, 0.02, 0.05]
    centers = mesh016.layer_centers_mm(cfg_base)
    circuits = []
    layers = []
    for k in range(4):
        i_k = complex(signs[k] * i_peak)
        r_term = p_blocks[k] / (0.5 * abs(i_k) ** 2)
        v_k = i_k * complex(r_term, x_layers[k])
        flux_k = complex(1e-8 * (k + 1), -2e-9 * (k + 1))
        circuits.append(
            {
                "name": mesh016.CIRCUIT_NAMES[k],
                "current": mesh016._complex_pair(i_k),
                "voltage": mesh016._complex_pair(v_k),
                "flux_linkage": mesh016._complex_pair(flux_k),
            }
        )
        layers.append(
            {
                "layer_index": k + 1,
                "y_center_mm": centers[k],
                "block_resistive_loss_w": p_blocks[k],
                "block_resistive_loss_imag": 0.0,
                "block_total_loss_w": p_blocks[k],
                "magnetic_energy_j": 1e-9,
                "copper_area_m2": cfg_base.width_m * cfg_base.thickness_m,
                "block_current": mesh016._complex_pair(i_k),
                "aj_block_integral": {"re": 0.0, "im": 0.0},
            }
        )
    return {
        "femm_problem_info": [0, float(entry["frequency_hz"]), 1, 0.001],
        "mesh": {"nodes": int(nodes), "elements": int(elements)},
        "circuits": circuits,
        "layers": layers,
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


def _build_synthetic_cases(
    cfg,
    *,
    level_scales: dict[int, float] | None = None,
    air_scale: float = 1.003,
    nodes_by_level: dict[int, int] | None = None,
    elements_by_level: dict[int, int] | None = None,
    layer_f_r_fn=None,
    skip_ids: set[str] | None = None,
    fail_ids: set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    plan = mesh016.plan_mesh_cases(cfg)
    scales = DEFAULT_LEVEL_SCALES if level_scales is None else level_scales
    nodes_map = DEFAULT_NODES if nodes_by_level is None else nodes_by_level
    elements_map = DEFAULT_ELEMENTS if elements_by_level is None else elements_by_level
    skip = skip_ids or set()
    fail = fail_ids or set()
    cases: list[dict] = []
    for e in plan:
        cid = e["case_id"]
        if cid in skip:
            continue
        if cid in fail:
            cases.append(mesh016.failed_v016_case_record(e, "analyze", "simulated crash"))
            continue
        topo = e["topology"]
        idx = int(e["copper_level_index"])
        scale = scales[idx] if e["role"] == "copper_mesh_level" else float(air_scale)
        fr = [v * scale for v in BASE_LAYER_FR[topo]]
        if layer_f_r_fn is not None:
            fr = layer_f_r_fn(e, fr)
        nodes = int(nodes_map[idx])
        elements = int(elements_map[idx])
        if topo == "interleaved":
            nodes = int(nodes * 1.01)
            elements = int(elements * 1.01)
        if e["role"] == "air_mesh_check":
            nodes = int(nodes * 0.55)
            elements = int(elements * 0.55)
        raw = _synthetic_raw(e, cfg.base, fr, nodes=nodes, elements=elements)
        cases.append(mesh016.build_v016_case_record(e, raw, cfg))
    return cases, plan


def _entry_for(plan: list[dict], topology: str, frequency_khz: float, copper_mm: float, air_mm: float) -> dict:
    for e in plan:
        if (
            e["topology"] == topology
            and abs(float(e["frequency_khz"]) - float(frequency_khz)) < 1e-9
            and abs(float(e["mesh_copper_mm"]) - float(copper_mm)) < 1e-12
            and abs(float(e["mesh_air_mm"]) - float(air_mm)) < 1e-12
        ):
            return e
    raise KeyError((topology, frequency_khz, copper_mm, air_mm))


def _make_v015_data(cases: list[dict], plan: list[dict], *, limit_copper=(0.035, 0.02)) -> dict:
    """Build a fake V0.1.5 artifact from overlapping synthetic V0.1.6 cases (same numbers)."""
    v015_cases = []
    for e in plan:
        if e["topology"] != "block" and e["topology"] != "interleaved":
            continue
        if abs(float(e["mesh_air_mm"]) - 0.25) > 1e-12:
            continue
        if not any(abs(float(e["mesh_copper_mm"]) - cu) < 1e-12 for cu in limit_copper):
            continue
        cid = e["case_id"]
        case = next((c for c in cases if c["case_id"] == cid), None)
        if case is None or case.get("solved") is not True:
            continue
        v = copy.deepcopy(case)
        v["case_id"] = f"{e['topology']}_t0p5mm_f{int(e['frequency_khz'])}khz_{'coarse' if e['copper_level_index'] == 0 else 'fine'}"
        v015_cases.append(v)
    return {"cases": v015_cases, "status": "VERIFIED_LIVE_AC"}


# ---------------------------------------------------------------------------
# Pure functions: config, geometry reuse, plan
# ---------------------------------------------------------------------------


class TestConfigGeometryAndPlan(unittest.TestCase):
    def test_default_config_and_preregistered_thresholds(self):
        cfg = mesh016.MultilayerMeshConfig()
        base = cfg.base
        self.assertEqual(base.width_mm, 10.0)
        self.assertEqual(base.thickness_mm, 0.5)
        self.assertEqual(base.layer_gap_mm, 0.2)
        self.assertEqual(base.n_layers, 4)
        self.assertEqual((base.box_half_x_mm, base.box_half_y_mm), (15.0, 10.0))
        self.assertEqual(base.depth_m, 1.0)
        self.assertEqual(base.current_per_layer_peak_a, 0.5)
        self.assertEqual(base.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(base.rho_ohm_m, 1.724e-8)
        self.assertEqual(base.temperature_c, 20.0)
        self.assertEqual(cfg.mesh_copper_levels_mm, (0.035, 0.020, 0.012))
        self.assertEqual(cfg.mesh_air_mm, 0.25)
        self.assertEqual(cfg.mesh_air_coarse_mm, 0.50)
        self.assertEqual(cfg.air_check_copper_mm, 0.012)
        self.assertEqual(cfg.frequencies_khz, (100.0,))
        self.assertEqual(cfg.primary_frequency_khz, 100.0)
        self.assertEqual(cfg.convergence_tol_rel, 0.015)
        self.assertEqual(cfg.per_layer_tol_rel, 0.020)
        self.assertEqual(cfg.air_mesh_tol_rel, 0.015)
        self.assertEqual(cfg.air_per_layer_tol_rel, 0.020)
        self.assertGreaterEqual(cfg.convergence_tol_rel, 0.01)  # pre-registered 1-2% band
        self.assertLessEqual(cfg.convergence_tol_rel, 0.02)
        self.assertEqual(cfg.case_time_budget_s, 285.0)
        self.assertLess(cfg.case_time_budget_s, 300.0)
        self.assertFalse(cfg.include_400khz)
        self.assertIn("R_ac_total", mesh016.CONVERGENCE_RULE)
        self.assertIn("air_mesh_tol_rel", mesh016.AIR_MESH_RULE)
        self.assertIn("Z_eq,total", mesh016.COMPLEX_VI_DEFINITION)

    def test_geometry_and_circuits_match_v015_definitions(self):
        cfg = mesh016.MultilayerMeshConfig()
        ref = scan.MultilayerScanConfig()
        for got, want in zip(mesh016.layer_centers_mm(cfg.base), [-1.05, -0.35, 0.35, 1.05]):
            self.assertAlmostEqual(got, want, places=12)
        self.assertEqual(mesh016.layer_centers_mm(cfg.base), scan.layer_centers_mm(ref))
        self.assertEqual(mesh016.layer_currents_peak(cfg.base, "block"), (0.5, 0.5, -0.5, -0.5))
        self.assertEqual(mesh016.layer_currents_peak(cfg.base, "interleaved"), (0.5, -0.5, 0.5, -0.5))
        for topo in mesh016.TOPOLOGIES:
            self.assertEqual(mesh016.layer_currents_peak(cfg.base, topo), scan.layer_currents_peak(ref, topo))
            for f_hz in (100e3, 400e3):
                a = mesh016.dowell_reference(cfg.base, topo, f_hz)
                b = scan.dowell_reference(ref, topo, f_hz)
                self.assertAlmostEqual(a["f_r_total"], b["f_r_total"], places=15)
                self.assertAlmostEqual(a["total_p_ac_w"], b["total_p_ac_w"], places=15)
                self.assertAlmostEqual(a["total_p_dc_w"], b["total_p_dc_w"], places=15)
        self.assertAlmostEqual(mesh016.dowell_reference(cfg.base, "block", 100e3)["f_r_total"], 7.100829831783679, places=9)
        self.assertAlmostEqual(mesh016.dowell_reference(cfg.base, "interleaved", 100e3)["f_r_total"], 2.3553389420275654, places=9)
        self.assertEqual(mesh016.SIGN_PATTERNS, scan.SIGN_PATTERNS)
        self.assertEqual(mesh016.CIRCUIT_NAMES, ("L1", "L2", "L3", "L4"))
        self.assertAlmostEqual(cfg.base.sigma_ms_per_m, 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertAlmostEqual(cfg.base.r_dc_layer_ohm, 1.724e-8 / (0.01 * 0.0005), places=15)
        # two air mesh levels are separate fields; base air mesh is only the standard one
        self.assertEqual(cfg.base.mesh_air_mm, 0.25)

    def test_config_validation_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_copper_levels_mm=(0.035, 0.02))
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_copper_levels_mm=(0.02, 0.02, 0.012))
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_copper_levels_mm=(0.012, 0.02, 0.035))
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_copper_levels_mm=(0.6, 0.035, 0.012))
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_copper_levels_mm=(0.035, 0.0, 0.012))
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_air_mm=0.5, mesh_air_coarse_mm=0.25)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_air_mm=0.5, mesh_air_coarse_mm=0.5)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(mesh_air_mm=-0.25)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(convergence_tol_rel=0.0)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(convergence_tol_rel=1.0)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(per_layer_tol_rel=-0.01)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(air_mesh_tol_rel=1.2)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(case_time_budget_s=0.0)
        with self.assertRaises(ValueError):
            mesh016.MultilayerMeshConfig(include_400khz=1)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            mesh016.MultilayerMeshConfig(base={"width_mm": 10.0})  # type: ignore[arg-type]
        self.assertIsNone(mesh016.MultilayerMeshConfig(case_time_budget_s=None).case_time_budget_s)
        cfg = mesh016.MultilayerMeshConfig(mesh_copper_levels_mm=[0.05, 0.03, 0.015, 0.01])
        self.assertEqual(cfg.mesh_copper_levels_mm, (0.05, 0.03, 0.015, 0.01))
        self.assertEqual([mesh016.level_label(i, 4) for i in range(4)], ["coarse", "mid2", "mid3", "fine"])

    def test_case_ids_and_plan_order(self):
        self.assertEqual(
            mesh016.case_id_for("block", 0.5, 100.0, 0.02, 0.25),
            "block_t0p5mm_f100khz_cu0p02_a0p25",
        )
        self.assertEqual(
            mesh016.case_id_for("interleaved", 0.5, 100.0, 0.012, 0.5),
            "interleaved_t0p5mm_f100khz_cu0p012_a0p5",
        )
        with self.assertRaises(ValueError):
            mesh016.case_id_for("other", 0.5, 100.0, 0.02, 0.25)
        cfg = mesh016.MultilayerMeshConfig()
        plan = mesh016.plan_mesh_cases(cfg)
        self.assertEqual(
            [p["case_id"] for p in plan],
            [
                "block_t0p5mm_f100khz_cu0p035_a0p25",
                "interleaved_t0p5mm_f100khz_cu0p035_a0p25",
                "block_t0p5mm_f100khz_cu0p02_a0p25",
                "interleaved_t0p5mm_f100khz_cu0p02_a0p25",
                "block_t0p5mm_f100khz_cu0p012_a0p25",
                "interleaved_t0p5mm_f100khz_cu0p012_a0p25",
                "block_t0p5mm_f100khz_cu0p012_a0p5",
                "interleaved_t0p5mm_f100khz_cu0p012_a0p5",
            ],
        )
        self.assertEqual([p["copper_level_label"] for p in plan], ["coarse", "coarse", "standard", "standard", "fine", "fine", "fine", "fine"])
        self.assertEqual([p["copper_level_index"] for p in plan], [0, 0, 1, 1, 2, 2, 2, 2])
        self.assertEqual([p["role"] for p in plan], ["copper_mesh_level"] * 6 + ["air_mesh_check"] * 2)
        self.assertTrue(all(p["required"] for p in plan))
        self.assertEqual(len({p["case_id"] for p in plan}), 8)
        for p in plan:
            self.assertAlmostEqual(p["frequency_hz"], p["frequency_khz"] * 1e3)
            self.assertEqual(p["thickness_mm"], 0.5)
            self.assertEqual(scan._safe_tag(p["case_id"]), p["case_id"])
        self.assertEqual(plan[0]["mesh_copper_mm"], 0.035)
        self.assertEqual(plan[2]["mesh_copper_mm"], 0.02)
        self.assertEqual(plan[4]["mesh_copper_mm"], 0.012)
        self.assertEqual(plan[4]["mesh_air_mm"], 0.25)
        self.assertEqual(plan[6]["mesh_copper_mm"], 0.012)
        self.assertEqual(plan[6]["mesh_air_mm"], 0.50)
        # optional 400 kHz block comes last and is marked required=False
        cfg400 = mesh016.MultilayerMeshConfig(include_400khz=True)
        self.assertEqual(cfg400.frequencies_khz, (100.0, 400.0))
        plan400 = mesh016.plan_mesh_cases(cfg400)
        self.assertEqual(len(plan400), 16)
        self.assertTrue(all(p["required"] for p in plan400[:8]))
        self.assertTrue(all((not p["required"]) and p["frequency_khz"] == 400.0 for p in plan400[8:]))
        self.assertEqual(len({p["case_id"] for p in plan400}), 16)
        self.assertEqual([p["case_id"] for p in plan400[:8]], [p["case_id"] for p in plan])

    def test_cfg_for_entry_only_changes_air_mesh(self):
        cfg = mesh016.MultilayerMeshConfig()
        plan = mesh016.plan_mesh_cases(cfg)
        entry = _entry_for(plan, "block", 100.0, 0.012, 0.50)
        c2 = mesh016.cfg_for_entry(cfg.base, entry)
        self.assertEqual(c2.mesh_air_mm, 0.50)
        self.assertEqual(c2.mesh_copper_mm, cfg.base.mesh_copper_mm)
        self.assertEqual(c2.thickness_mm, cfg.base.thickness_mm)
        self.assertEqual(c2.current_per_layer_peak_a, cfg.base.current_per_layer_peak_a)
        self.assertEqual(cfg.base.mesh_air_mm, 0.25)  # base untouched


# ---------------------------------------------------------------------------
# Pure functions: synthetic case records and convergence analysis
# ---------------------------------------------------------------------------


class TestCopperConvergenceAnalysis(unittest.TestCase):
    def test_build_case_record_adds_total_complex_vi_and_matches_plan(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        self.assertEqual(len(cases), 8)
        self.assertEqual([c["case_id"] for c in cases], [p["case_id"] for p in plan])
        for c, p in zip(cases, plan):
            self.assertTrue(c["solved"], c["case_id"])
            self.assertEqual(c["copper_level_index"], p["copper_level_index"])
            self.assertEqual(c["copper_level_label"], p["copper_level_label"])
            self.assertEqual(c["mesh_copper_mm"], p["mesh_copper_mm"])
            self.assertEqual(c["mesh_air_mm"], p["mesh_air_mm"])
            self.assertEqual(c["role"], p["role"])
            t = c["totals"]
            # per-layer complex V/I and Z re-derived
            s_total = 0j
            sum_v = 0j
            for lay in c["layers"]:
                i_k = complex(lay["current_femm"]["re"], lay["current_femm"]["im"])
                v_k = complex(lay["voltage_femm"]["re"], lay["voltage_femm"]["im"])
                self.assertAlmostEqual(lay["z_terminal_ohm"]["re"], (v_k / i_k).real, places=9)
                self.assertAlmostEqual(lay["z_terminal_ohm"]["im"], (v_k / i_k).imag, places=9)
                s_total += 0.5 * v_k * i_k.conjugate()
                sum_v += v_k
            self.assertAlmostEqual(t["sum_complex_voltage_v"]["re"], sum_v.real, places=12)
            self.assertAlmostEqual(t["sum_complex_voltage_v"]["im"], sum_v.imag, places=12)
            self.assertAlmostEqual(t["total_complex_power_va"]["re"], s_total.real, places=12)
            self.assertAlmostEqual(t["total_complex_power_va"]["im"], s_total.imag, places=12)
            z_eq = t["z_equivalent_total_ohm"]
            self.assertAlmostEqual(z_eq["re"], (2.0 * s_total.real / 0.5**2), places=9)
            self.assertAlmostEqual(z_eq["re"], t["r_ac_total_series_equiv_ohm"], places=9)
            self.assertAlmostEqual(z_eq["im"], (2.0 * s_total.imag / 0.5**2), places=9)
            self.assertGreaterEqual(t["f_r_total"], 1.0)

    def test_three_level_converged_analysis(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        level_cases = [c for c in cases if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        an = mesh016.evaluate_copper_convergence(
            "block", 100.0, level_cases,
            levels_planned_mm=cfg.mesh_copper_levels_mm,
            air_mm=cfg.mesh_air_mm,
            threshold_rel=cfg.convergence_tol_rel,
            per_layer_tol_rel=cfg.per_layer_tol_rel,
        )
        self.assertEqual(an["levels_planned"], 3)
        self.assertEqual(an["levels_recorded"], 3)
        self.assertEqual(an["levels_solved"], 3)
        self.assertEqual(an["levels_valid"], 3)
        self.assertEqual(an["copper_mesh_levels_mm"], [0.035, 0.02, 0.012])
        self.assertEqual(an["nodes"], [33000, 76000, 210000])
        self.assertEqual(an["elements"], [66000, 152000, 420000])
        self.assertTrue(an["all_planned_levels_recorded"])
        self.assertTrue(an["all_levels_solved"])
        self.assertTrue(an["all_levels_passed_checks"])
        self.assertEqual(len(an["f_r_total"]), 3)
        self.assertAlmostEqual(an["f_r_total"][0], 5.0 * 1.02, places=12)
        self.assertAlmostEqual(an["f_r_total"][1], 5.0 * 1.005, places=12)
        self.assertAlmostEqual(an["f_r_total"][2], 5.0, places=12)
        for fr, ratio in zip(an["f_r_total"], an["r_ac_over_r_dc_total"]):
            self.assertAlmostEqual(fr, ratio, places=12)
        self.assertLess(an["max_abs_diff_f_r_total_vs_r_ac_over_r_dc"], 1e-10)
        ft = an["finest_two"]
        self.assertEqual(ft["from_mesh_copper_mm"], 0.02)
        self.assertEqual(ft["to_mesh_copper_mm"], 0.012)
        self.assertAlmostEqual(ft["abs_rel_change_f_r_total"], 0.005, places=12)
        self.assertAlmostEqual(ft["signed_rel_change_f_r_total"], -0.005, places=12)
        self.assertAlmostEqual(ft["abs_rel_change_r_ac_total"], 0.005, places=12)
        self.assertAlmostEqual(ft["abs_rel_change_r_ac_over_r_dc_total"], 0.005, places=12)
        self.assertEqual(len(ft["per_layer_signed_rel_change_r_ac"]), 4)
        for v in ft["per_layer_abs_rel_change_r_ac"]:
            self.assertAlmostEqual(v, 0.005, places=12)
        self.assertAlmostEqual(ft["max_abs_per_layer_rel_change_r_ac"], 0.005, places=12)
        self.assertTrue(ft["meets_threshold_total"])
        self.assertTrue(ft["meets_threshold_per_layer"])
        self.assertEqual(ft["thresholds_rel"], {"total_f_r": 0.015, "max_per_layer_r_ac_k": 0.02})
        growth = an["growth"]
        self.assertTrue(growth["mesh_refinement_effective"])
        self.assertTrue(growth["nodes_elements_strictly_increase_every_pair"])
        self.assertEqual(len(growth["adjacent_pairs"]), 2)
        self.assertAlmostEqual(growth["adjacent_pairs"][0]["nodes_ratio"], 76000 / 33000, places=12)
        self.assertAlmostEqual(growth["adjacent_pairs"][0]["elements_ratio"], 152000 / 66000, places=12)
        self.assertAlmostEqual(growth["adjacent_pairs"][1]["nodes_ratio"], 210000 / 76000, places=12)
        self.assertAlmostEqual(growth["adjacent_pairs"][1]["elements_ratio"], 420000 / 152000, places=12)
        self.assertAlmostEqual(growth["min_nodes_ratio"], 76000 / 33000, places=12)
        self.assertAlmostEqual(growth["min_elements_ratio"], 152000 / 66000, places=12)
        self.assertTrue(an["converged"])
        self.assertAlmostEqual(an["max_kcl_current_residual_rel"], 0.0, places=12)
        self.assertAlmostEqual(an["max_power_identity_total_rel"], 0.0, places=12)
        self.assertIn("finest", an["convergence_rule"])
        self.assertEqual(an["air_mesh_mm"], 0.25)
        self.assertEqual(len(an["residuals_by_level"]), 3)

    def test_analysis_is_order_independent(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, _ = _build_synthetic_cases(cfg)
        level_cases = [c for c in cases if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        a = mesh016.evaluate_copper_convergence("block", 100.0, level_cases, levels_planned_mm=cfg.mesh_copper_levels_mm)
        b = mesh016.evaluate_copper_convergence(
            "block", 100.0, list(reversed(level_cases)), levels_planned_mm=cfg.mesh_copper_levels_mm
        )
        self.assertEqual(a, b)

    def test_total_threshold_failure_is_reported_honestly(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, _ = _build_synthetic_cases(cfg, level_scales={0: 1.03, 1: 1.02, 2: 1.0})
        level_cases = [c for c in cases if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        an = mesh016.evaluate_copper_convergence("block", 100.0, level_cases, levels_planned_mm=cfg.mesh_copper_levels_mm)
        ft = an["finest_two"]
        self.assertAlmostEqual(ft["abs_rel_change_f_r_total"], 0.02, places=12)
        self.assertFalse(ft["meets_threshold_total"])
        self.assertTrue(ft["meets_threshold_per_layer"])
        self.assertTrue(an["growth"]["mesh_refinement_effective"])
        self.assertFalse(an["converged"])

    def test_per_layer_threshold_failure_with_total_within_threshold(self):
        cfg = mesh016.MultilayerMeshConfig()
        # standard level (idx1) = base, finest level (idx2) = base except L2 * 1.03
        def fn(entry, fr):
            if entry["topology"] == "block" and entry["role"] == "copper_mesh_level" and entry["copper_level_index"] == 2:
                out = list(fr)
                out[1] *= 1.03
                return out
            return fr

        cases, _ = _build_synthetic_cases(cfg, level_scales={0: 1.02, 1: 1.0, 2: 1.0}, layer_f_r_fn=fn)
        level_cases = [c for c in cases if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        an = mesh016.evaluate_copper_convergence("block", 100.0, level_cases, levels_planned_mm=cfg.mesh_copper_levels_mm)
        ft = an["finest_two"]
        self.assertLess(ft["abs_rel_change_f_r_total"], 0.015)
        self.assertTrue(ft["meets_threshold_total"])
        self.assertAlmostEqual(ft["max_abs_per_layer_rel_change_r_ac"], 0.03 / 1.03, places=12)
        self.assertGreater(ft["max_abs_per_layer_rel_change_r_ac"], 0.02)
        self.assertEqual(ft["max_abs_per_layer_rel_change_layer_index"], 2)
        self.assertEqual(ft["max_abs_per_layer_rel_change_circuit"], "L2")
        self.assertFalse(ft["meets_threshold_per_layer"])
        self.assertFalse(an["converged"])

    def test_mesh_growth_failure_breaks_convergence(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, _ = _build_synthetic_cases(cfg, nodes_by_level={0: 33000, 1: 76000, 2: 76000})
        level_cases = [c for c in cases if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        an = mesh016.evaluate_copper_convergence("block", 100.0, level_cases, levels_planned_mm=cfg.mesh_copper_levels_mm)
        self.assertFalse(an["growth"]["mesh_refinement_effective"])
        self.assertFalse(an["growth"]["nodes_elements_strictly_increase_every_pair"])
        self.assertFalse(an["growth"]["adjacent_pairs"][1]["nodes_strictly_increased"])
        self.assertTrue(an["growth"]["adjacent_pairs"][1]["elements_strictly_increased"])
        self.assertAlmostEqual(an["growth"]["min_nodes_ratio"], 1.0, places=12)
        self.assertTrue(an["finest_two"]["meets_threshold_total"])
        self.assertFalse(an["converged"])
        # elements equal instead of nodes
        cases2, _ = _build_synthetic_cases(cfg, elements_by_level={0: 66000, 1: 152000, 2: 152000})
        level2 = [c for c in cases2 if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        an2 = mesh016.evaluate_copper_convergence("block", 100.0, level2, levels_planned_mm=cfg.mesh_copper_levels_mm)
        self.assertFalse(an2["growth"]["mesh_refinement_effective"])
        self.assertFalse(an2["converged"])

    def test_missing_or_failed_level_blocks_convergence(self):
        cfg = mesh016.MultilayerMeshConfig()
        plan = mesh016.plan_mesh_cases(cfg)
        fine_id = _entry_for(plan, "block", 100.0, 0.012, 0.25)["case_id"]
        cases, _ = _build_synthetic_cases(cfg, skip_ids={fine_id})
        level_cases = [c for c in cases if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        an = mesh016.evaluate_copper_convergence(
            "block", 100.0, level_cases, levels_planned_mm=cfg.mesh_copper_levels_mm
        )
        self.assertEqual(an["levels_planned"], 3)
        self.assertEqual(an["levels_recorded"], 2)
        self.assertEqual(an["levels_valid"], 2)
        self.assertFalse(an["all_planned_levels_recorded"])
        self.assertFalse(an["growth"]["mesh_refinement_effective"])
        self.assertIsNotNone(an["finest_two"])
        self.assertEqual(an["finest_two"]["to_mesh_copper_mm"], 0.02)
        self.assertFalse(an["converged"])
        # failed level record present (planned match true, but one level failed)
        cases_f, _ = _build_synthetic_cases(cfg, fail_ids={fine_id})
        level_f = [c for c in cases_f if c["topology"] == "block" and c["role"] == "copper_mesh_level"]
        an_f = mesh016.evaluate_copper_convergence(
            "block", 100.0, level_f, levels_planned_mm=cfg.mesh_copper_levels_mm
        )
        self.assertEqual(an_f["levels_planned"], 3)
        self.assertEqual(an_f["levels_recorded"], 3)
        self.assertEqual(an_f["levels_solved"], 2)
        self.assertEqual(an_f["levels_valid"], 2)
        self.assertTrue(an_f["all_planned_levels_recorded"])
        self.assertFalse(an_f["all_levels_solved"])
        self.assertFalse(an_f["all_levels_passed_checks"])
        self.assertFalse(an_f["converged"])
        # empty input is safe
        empty = mesh016.evaluate_copper_convergence("block", 100.0, [], levels_planned_mm=cfg.mesh_copper_levels_mm)
        self.assertEqual(empty["levels_recorded"], 0)
        self.assertIsNone(empty["finest_two"])
        self.assertIsNone(empty["growth"]["min_nodes_ratio"])
        self.assertFalse(empty["growth"]["mesh_refinement_effective"])
        self.assertFalse(empty["converged"])

    def test_invalid_inputs_raise(self):
        cfg = mesh016.MultilayerMeshConfig()
        with self.assertRaises(ValueError):
            mesh016.evaluate_copper_convergence("other", 100.0, [])
        with self.assertRaises(ValueError):
            mesh016.evaluate_copper_convergence("block", 0.0, [])
        with self.assertRaises(ValueError):
            mesh016.evaluate_copper_convergence("block", 100.0, [], threshold_rel=0.0)
        with self.assertRaises(ValueError):
            mesh016.evaluate_copper_convergence("block", 100.0, [], per_layer_tol_rel=1.0)
        # custom thresholds recorded
        cases, _ = _build_synthetic_cases(cfg)
        level_cases = [c for c in cases if c["topology"] == "block" and c["role"] == "copper_mesh_level"][:3]
        an = mesh016.evaluate_copper_convergence("block", 100.0, level_cases, threshold_rel=0.001, per_layer_tol_rel=0.001)
        self.assertFalse(an["finest_two"]["meets_threshold_total"])
        self.assertFalse(an["finest_two"]["meets_threshold_per_layer"])
        self.assertFalse(an["converged"])


class TestAirMeshSensitivity(unittest.TestCase):
    def test_air_mesh_within_threshold(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        by_id = {c["case_id"]: c for c in cases}
        std = by_id[_entry_for(plan, "block", 100.0, 0.012, 0.25)["case_id"]]
        coarse = by_id[_entry_for(plan, "block", 100.0, 0.012, 0.50)["case_id"]]
        a = mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, coarse)
        self.assertTrue(a["available"])
        self.assertTrue(a["within_threshold"])
        self.assertEqual(a["copper_mesh_mm"], 0.012)
        self.assertEqual(a["air_mesh_standard_mm"], 0.25)
        self.assertEqual(a["air_mesh_coarse_mm"], 0.50)
        self.assertAlmostEqual(a["signed_rel_change_f_r_total"], 0.003, places=12)
        self.assertAlmostEqual(a["abs_rel_change_f_r_total"], 0.003, places=12)
        self.assertAlmostEqual(a["abs_rel_change_r_ac_total"], 0.003, places=12)
        self.assertAlmostEqual(a["abs_rel_change_r_ac_over_r_dc_total"], 0.003, places=12)
        self.assertEqual(len(a["per_layer_signed_rel_change_r_ac"]), 4)
        for v in a["per_layer_abs_rel_change_r_ac"]:
            self.assertAlmostEqual(v, 0.003, places=12)
        self.assertAlmostEqual(a["max_abs_per_layer_rel_change_r_ac"], 0.003, places=12)
        self.assertTrue(a["meets_threshold_total"])
        self.assertTrue(a["meets_threshold_per_layer"])
        self.assertTrue(a["nodes_decreased_with_coarser_air"])
        self.assertTrue(a["elements_decreased_with_coarser_air"])
        self.assertEqual(a["standard_nodes"], std["mesh"]["nodes"])
        self.assertEqual(a["coarse_nodes"], coarse["mesh"]["nodes"])
        self.assertEqual(a["thresholds_rel"], {"total_f_r": 0.015, "max_per_layer_r_ac_k": 0.02})
        self.assertEqual(a["air_mesh_rule"], mesh016.AIR_MESH_RULE)
        # interleaved pair also available and within threshold
        std_i = by_id[_entry_for(plan, "interleaved", 100.0, 0.012, 0.25)["case_id"]]
        coarse_i = by_id[_entry_for(plan, "interleaved", 100.0, 0.012, 0.50)["case_id"]]
        ai = mesh016.evaluate_air_mesh_sensitivity("interleaved", 100.0, std_i, coarse_i)
        self.assertTrue(ai["within_threshold"])
        self.assertAlmostEqual(ai["signed_rel_change_f_r_total"], 0.003, places=12)

    def test_air_mesh_threshold_violations(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg, air_scale=1.025)
        by_id = {c["case_id"]: c for c in cases}
        std = by_id[_entry_for(plan, "block", 100.0, 0.012, 0.25)["case_id"]]
        coarse = by_id[_entry_for(plan, "block", 100.0, 0.012, 0.50)["case_id"]]
        a = mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, coarse)
        self.assertAlmostEqual(a["abs_rel_change_f_r_total"], 0.025, places=12)
        self.assertFalse(a["meets_threshold_total"])
        self.assertFalse(a["meets_threshold_per_layer"])
        self.assertFalse(a["within_threshold"])
        # a uniform +1.8% air shift fails the total 1.5% gate while each layer stays under 2%
        cases_2, plan_2 = _build_synthetic_cases(cfg, air_scale=1.018)
        by2 = {c["case_id"]: c for c in cases_2}
        a2u = mesh016.evaluate_air_mesh_sensitivity(
            "block",
            100.0,
            by2[_entry_for(plan_2, "block", 100.0, 0.012, 0.25)["case_id"]],
            by2[_entry_for(plan_2, "block", 100.0, 0.012, 0.50)["case_id"]],
        )
        self.assertAlmostEqual(a2u["abs_rel_change_f_r_total"], 0.018, places=12)
        self.assertFalse(a2u["meets_threshold_total"])
        self.assertTrue(a2u["meets_threshold_per_layer"])
        self.assertFalse(a2u["within_threshold"])
        # per-layer violation only: coarse-air case has L2 * 1.025, total change within 1.5%
        def fn(entry, fr):
            if entry["role"] == "air_mesh_check" and entry["topology"] == "block":
                out = list(fr)
                out[1] *= 1.025
                return out
            return fr

        cases2, plan2 = _build_synthetic_cases(cfg, layer_f_r_fn=fn)
        by2 = {c["case_id"]: c for c in cases2}
        std2 = by2[_entry_for(plan2, "block", 100.0, 0.012, 0.25)["case_id"]]
        coarse2 = by2[_entry_for(plan2, "block", 100.0, 0.012, 0.50)["case_id"]]
        a2 = mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std2, coarse2)
        self.assertLess(a2["abs_rel_change_f_r_total"], 0.015)
        self.assertTrue(a2["meets_threshold_total"])
        self.assertAlmostEqual(a2["max_abs_per_layer_rel_change_r_ac"], 1.003 * 1.025 - 1.0, places=12)
        self.assertGreater(a2["max_abs_per_layer_rel_change_r_ac"], 0.02)
        self.assertEqual(a2["max_abs_per_layer_rel_change_layer_index"], 2)
        self.assertFalse(a2["meets_threshold_per_layer"])
        self.assertFalse(a2["within_threshold"])

    def test_invalid_air_mesh_inputs_raise(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        by_id = {c["case_id"]: c for c in cases}
        std = by_id[_entry_for(plan, "block", 100.0, 0.012, 0.25)["case_id"]]
        coarse = by_id[_entry_for(plan, "block", 100.0, 0.012, 0.50)["case_id"]]
        with self.assertRaises(ValueError):
            mesh016.evaluate_air_mesh_sensitivity("other", 100.0, std, coarse)
        with self.assertRaises(ValueError):
            mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, copy.deepcopy(std))  # no coarsening
        bad_cu = copy.deepcopy(coarse)
        bad_cu["mesh_copper_mm"] = 0.02
        with self.assertRaises(ValueError):
            mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, bad_cu)
        bad_topo = copy.deepcopy(coarse)
        bad_topo["topology"] = "interleaved"
        with self.assertRaises(ValueError):
            mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, bad_topo)
        bad_freq = copy.deepcopy(coarse)
        bad_freq["frequency_khz"] = 400.0
        with self.assertRaises(ValueError):
            mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, bad_freq)
        bad_fail = copy.deepcopy(coarse)
        bad_fail["checks"]["passed"] = False
        with self.assertRaises(ValueError):
            mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, bad_fail)
        with self.assertRaises(ValueError):
            mesh016.evaluate_air_mesh_sensitivity("block", 100.0, std, coarse, threshold_rel=0.0)


# ---------------------------------------------------------------------------
# Pure functions: summary, interpretation, reproducibility helper, classification
# ---------------------------------------------------------------------------


class TestSummarizeAndClassify(unittest.TestCase):
    def test_summarize_full_consistent_study(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        s = mesh016.summarize_study(cases, plan, cfg, raw_cleanup={"file_count": 16, "total_bytes": 123}, limitations=["lim-a", "NOT_RELEASED"])
        self.assertEqual(s["cases_recorded"], 8)
        self.assertEqual(s["cases_solved"], 8)
        self.assertEqual(s["cases_passed_checks"], 8)
        self.assertEqual(s["thresholds"]["convergence_tol_rel_total_f_r"], 0.015)
        self.assertEqual(s["thresholds"]["per_layer_tol_rel_r_ac_k"], 0.02)
        self.assertEqual(s["thresholds"]["air_mesh_tol_rel_total_f_r"], 0.015)
        self.assertEqual(s["thresholds"]["air_per_layer_tol_rel_r_ac_k"], 0.02)
        conv = s["copper_mesh_convergence"]
        self.assertEqual(conv["required_keys"], ["block@100khz", "interleaved@100khz"])
        self.assertTrue(conv["all_required_converged"])
        self.assertTrue(conv["all_converged_all_planned_frequencies"])
        self.assertTrue(conv["all_mesh_refinement_effective"])
        self.assertEqual(conv["converged_count"], 2)
        self.assertEqual(conv["keys_analyzed"], 2)
        self.assertAlmostEqual(conv["max_finest_two_abs_rel_change_f_r_total"], 0.005, places=12)
        self.assertAlmostEqual(conv["max_finest_two_abs_per_layer_rel_change"], 0.005, places=12)
        for key in ("block@100khz", "interleaved@100khz"):
            an = conv["by_key"][key]
            self.assertTrue(an["converged"], key)
            self.assertEqual(an["copper_mesh_levels_mm"], [0.035, 0.02, 0.012])
        air = s["air_mesh_sensitivity"]
        self.assertTrue(air["all_required_within_threshold"])
        self.assertTrue(air["all_within_threshold_all_planned_frequencies"])
        self.assertEqual(air["available_count"], 2)
        self.assertEqual(air["air_check_copper_mm"], 0.012)
        self.assertAlmostEqual(air["max_abs_rel_change_f_r_total"], 0.003, places=12)
        self.assertAlmostEqual(air["max_abs_per_layer_rel_change"], 0.003, places=12)
        for key in ("block@100khz", "interleaved@100khz"):
            a = air["by_key"][key]
            self.assertTrue(a["within_threshold"], key)
            self.assertEqual(a["copper_mesh_mm"], 0.012)
        # Dowell comparison at every copper level
        dow = s["dowell_comparison"]["by_key"]
        self.assertEqual(set(dow), {"block@100khz", "interleaved@100khz"})
        for key, expected_fr in (("block@100khz", 7.100829831783679), ("interleaved@100khz", 2.3553389420275654)):
            d = dow[key]
            self.assertAlmostEqual(d["dowell_f_r_total"], expected_fr, places=9)
            self.assertEqual(len(d["femm_levels"]), 3)
            self.assertEqual([lv["mesh_copper_mm"] for lv in d["femm_levels"]], [0.035, 0.02, 0.012])
            self.assertTrue(d["femm_below_dowell_all_valid_levels"])
            self.assertTrue(d["femm_below_dowell_finest"])
            for lv in d["femm_levels"]:
                self.assertAlmostEqual(lv["f_r_total_dowell"], expected_fr, places=9)
                rel = (lv["f_r_total_femm"] - expected_fr) / expected_fr
                self.assertAlmostEqual(lv["rel_diff_femm_vs_dowell"], rel, places=12)
                self.assertTrue(lv["femm_below_dowell"])
                self.assertFalse(lv["femm_below_dowell"] != (rel < 0.0))
            finest_fr = 5.0 if key.startswith("block@") else 1.9
            self.assertAlmostEqual(d["femm_finest"]["rel_diff_femm_vs_dowell"], (finest_fr - expected_fr) / expected_fr, places=9)
        # topology trend
        tr = s["topology_trend"]["by_frequency_khz"]["100"]
        self.assertEqual(tr["frequency_khz"], 100.0)
        self.assertEqual(len(tr["levels"]), 3)
        self.assertTrue(tr["interleaved_lower_all_common_levels"])
        self.assertTrue(tr["dowell"]["interleaved_lower_loss"])
        self.assertAlmostEqual(tr["levels"][-1]["ratio_interleaved_over_block"], 1.9 / 5.0, places=12)
        self.assertAlmostEqual(tr["levels"][-1]["interleaved_reduction_pct"], (1.0 - 1.9 / 5.0) * 100.0, places=9)
        dow_ratio = 2.3553389420275654 / 7.100829831783679
        self.assertAlmostEqual(tr["dowell"]["ratio_interleaved_over_block"], dow_ratio, places=9)
        self.assertAlmostEqual(tr["dowell"]["interleaved_reduction_pct"], (1.0 - dow_ratio) * 100.0, places=9)
        self.assertAlmostEqual(tr["femm_finest_reduction_pct"], (1.0 - 1.9 / 5.0) * 100.0, places=9)
        self.assertTrue(tr["femm_finest_reduction_smaller_than_dowell"])
        obs = s["interpretation"]["observed"]
        self.assertTrue(obs["copper_mesh_converged_required"])
        self.assertTrue(obs["copper_mesh_converged_all_recorded_frequencies"])
        self.assertTrue(obs["air_mesh_within_threshold_required"])
        self.assertTrue(obs["femm_f_r_total_below_dowell_finest_all_keys_recorded"])
        self.assertTrue(obs["femm_f_r_total_below_dowell_all_valid_levels_all_keys"])
        self.assertTrue(obs["interleaved_lower_than_block_all_common_levels_all_frequencies"])
        self.assertTrue(obs["femm_finest_interleaved_reduction_smaller_than_dowell_all_frequencies"])
        self.assertTrue(obs["dowell_interleaved_lower_all_frequencies"])
        self.assertEqual(len(obs["femm_below_dowell_pct_range_finest"]), 2)
        self.assertIn("working hypothesis", s["interpretation"]["hypothesis_not_independently_verified"].lower())
        self.assertIn("not independently verified", s["interpretation"]["hypothesis_not_independently_verified"].lower())
        self.assertIn("not a validation", s["interpretation"]["boundary"].lower())
        chk = s["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertTrue(chk["all_per_layer_loss_positive"])
        self.assertTrue(chk["all_per_layer_f_r_ge_one"])
        self.assertAlmostEqual(chk["max_current_residual_rel"], 0.0, places=12)
        self.assertAlmostEqual(chk["max_power_identity_total_rel"], 0.0, places=12)
        self.assertAlmostEqual(chk["max_abs_rel_diff_re_z_equivalent_vs_r_ac_total_diagnostic"], 0.0, places=10)
        self.assertEqual(chk["limits"]["kcl_current_rel"], scan.KCL_LIMIT)
        self.assertEqual(chk["limits"]["kcl_block_current_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertEqual(chk["limits"]["power_identity_rel"], scan.POWER_LIMIT)
        self.assertEqual(s["mesh"]["cases"], 8)
        self.assertEqual(s["mesh"]["nodes_min"], 33000)
        self.assertEqual(s["mesh"]["elements_max"], int(420000 * 1.01))
        self.assertEqual(s["timings_s"]["cases_solved"], 8)
        self.assertEqual(len(s["timings_s"]["per_case"]), 8)
        self.assertAlmostEqual(s["timings_s"]["solve_s_sum"], 8 * 0.02, places=12)
        self.assertEqual(s["timings_s"]["case_time_budget_s"], 285.0)
        self.assertEqual(s["raw_cleanup"], {"file_count": 16, "total_bytes": 123})
        self.assertEqual(s["limitations"], ["lim-a", "NOT_RELEASED"])

    def test_summarize_reports_reversed_trend_and_above_dowell_honestly(self):
        cfg = mesh016.MultilayerMeshConfig()

        def fn(entry, fr):
            # block mean 1.0 (below Dowell 7.1), interleaved mean 3.0 (above Dowell 2.355) -> reversed order
            return [1.0, 1.0, 1.0, 1.0] if entry["topology"] == "block" else [3.0, 3.0, 3.0, 3.0]

        def level_fn(entry, fr):
            vals = fn(entry, fr)
            if entry["role"] == "copper_mesh_level":
                return [v * DEFAULT_LEVEL_SCALES[entry["copper_level_index"]] for v in vals]
            return [v * 1.003 for v in vals]

        cases, plan = _build_synthetic_cases(cfg, layer_f_r_fn=level_fn)
        s = mesh016.summarize_study(cases, plan, cfg)
        tr = s["topology_trend"]["by_frequency_khz"]["100"]
        self.assertFalse(tr["interleaved_lower_all_common_levels"])
        self.assertFalse(tr["levels"][-1]["interleaved_lower_loss"])
        self.assertTrue(tr["finest_common_level"] is not None)
        self.assertTrue(tr["dowell"]["interleaved_lower_loss"])
        self.assertFalse(tr["femm_finest_reduction_smaller_than_dowell"])
        obs = s["interpretation"]["observed"]
        self.assertFalse(obs["interleaved_lower_than_block_all_common_levels_all_frequencies"])
        self.assertFalse(obs["femm_f_r_total_below_dowell_finest_all_keys_recorded"])
        self.assertFalse(obs["femm_f_r_total_below_dowell_all_valid_levels_all_keys"])
        d = s["dowell_comparison"]["by_key"]
        self.assertTrue(d["block@100khz"]["femm_below_dowell_finest"])
        self.assertFalse(d["interleaved@100khz"]["femm_below_dowell_finest"])
        self.assertFalse(d["interleaved@100khz"]["femm_below_dowell_all_valid_levels"])
        # convergence / air still pass -> honest split: convergence yes, trend observation no
        self.assertTrue(s["copper_mesh_convergence"]["all_required_converged"])
        self.assertTrue(s["air_mesh_sensitivity"]["all_required_within_threshold"])

    def test_summarize_missing_and_failed_cases(self):
        cfg = mesh016.MultilayerMeshConfig()
        plan = mesh016.plan_mesh_cases(cfg)
        air_block_id = _entry_for(plan, "block", 100.0, 0.012, 0.50)["case_id"]
        cases, _ = _build_synthetic_cases(cfg, skip_ids={air_block_id})
        s = mesh016.summarize_study(cases, plan, cfg)
        self.assertEqual(s["cases_recorded"], 7)
        self.assertEqual(s["cases_solved"], 7)
        self.assertTrue(s["copper_mesh_convergence"]["all_required_converged"])
        air_b = s["air_mesh_sensitivity"]["by_key"]["block@100khz"]
        self.assertFalse(air_b["available"])
        self.assertIsNone(air_b["within_threshold"])
        self.assertIn("missing", air_b["reason"])
        self.assertTrue(s["air_mesh_sensitivity"]["by_key"]["interleaved@100khz"]["within_threshold"])
        self.assertFalse(s["air_mesh_sensitivity"]["all_required_within_threshold"])
        self.assertFalse(s["air_mesh_sensitivity"]["all_within_threshold_all_planned_frequencies"])
        self.assertFalse(s["interpretation"]["observed"]["air_mesh_within_threshold_required"])
        # skip a copper level -> block convergence unavailable/false
        std_block_id = _entry_for(plan, "block", 100.0, 0.02, 0.25)["case_id"]
        cases_c, _ = _build_synthetic_cases(cfg, skip_ids={std_block_id})
        s2 = mesh016.summarize_study(cases_c, plan, cfg)
        an_b = s2["copper_mesh_convergence"]["by_key"]["block@100khz"]
        self.assertEqual(an_b["levels_recorded"], 2)
        self.assertFalse(an_b["converged"])
        self.assertFalse(s2["copper_mesh_convergence"]["all_required_converged"])
        self.assertTrue(s2["copper_mesh_convergence"]["by_key"]["interleaved@100khz"]["converged"])
        # failed case record is retained, counted as recorded but not solved
        cases_f, _ = _build_synthetic_cases(cfg, fail_ids={air_block_id})
        s3 = mesh016.summarize_study(cases_f, plan, cfg)
        self.assertEqual(s3["cases_recorded"], 8)
        self.assertEqual(s3["cases_solved"], 7)
        self.assertEqual(s3["cases_passed_checks"], 7)
        self.assertTrue(s3["checks"]["all_solved_cases_passed"])
        self.assertFalse(s3["air_mesh_sensitivity"]["by_key"]["block@100khz"]["available"])
        # empty cases safe
        empty = mesh016.summarize_study([], plan, cfg)
        self.assertEqual(empty["cases_recorded"], 0)
        self.assertEqual(empty["cases_solved"], 0)
        self.assertFalse(empty["copper_mesh_convergence"]["all_required_converged"])
        self.assertFalse(empty["air_mesh_sensitivity"]["all_required_within_threshold"])
        self.assertIsNone(empty["copper_mesh_convergence"]["max_finest_two_abs_rel_change_f_r_total"])
        self.assertIsNone(empty["mesh"]["nodes_min"])
        self.assertIsNone(empty["dowell_comparison"]["by_key"]["block@100khz"]["femm_finest"])
        self.assertFalse(empty["checks"]["all_solved_cases_passed"])

    def test_summarize_400khz_optional_cases(self):
        cfg = mesh016.MultilayerMeshConfig(include_400khz=True)
        cases, plan = _build_synthetic_cases(cfg)
        s = mesh016.summarize_study(cases, plan, cfg)
        self.assertEqual(s["cases_recorded"], 16)
        self.assertEqual(s["cases_solved"], 16)
        self.assertEqual(s["copper_mesh_convergence"]["required_keys"], ["block@100khz", "interleaved@100khz"])
        self.assertEqual(
            sorted(s["copper_mesh_convergence"]["by_key"]),
            ["block@100khz", "block@400khz", "interleaved@100khz", "interleaved@400khz"],
        )
        self.assertTrue(s["copper_mesh_convergence"]["all_required_converged"])
        self.assertTrue(s["copper_mesh_convergence"]["all_converged_all_planned_frequencies"])
        self.assertEqual(sorted(s["topology_trend"]["by_frequency_khz"]), ["100", "400"])
        self.assertEqual(s["dowell_comparison"]["by_key"]["block@400khz"]["dowell_f_r_total"], 14.501471181930093)

    def test_classify_status(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        extra_ok = {
            "copper_mesh_converged_required": True,
            "air_mesh_within_threshold_required": True,
            "v015_overlap_reproduced": True,
            "v015_artifact_unchanged": True,
        }
        self.assertEqual(mesh016.classify_status(cases, plan, extra_checks=extra_ok), mesh016.STATUS_VERIFIED)
        self.assertEqual(mesh016.classify_status(cases, plan), mesh016.STATUS_VERIFIED)
        self.assertEqual(mesh016.classify_status(cases, plan, environment_available=False), mesh016.STATUS_UNVERIFIED)
        self.assertEqual(mesh016.classify_status(cases, plan, live_error="lock timeout"), mesh016.STATUS_UNVERIFIED)
        self.assertEqual(mesh016.classify_status([], plan), mesh016.STATUS_UNVERIFIED)
        # failed gating check -> FAILED
        bad = copy.deepcopy(cases)
        bad[0]["checks"]["passed"] = False
        self.assertEqual(mesh016.classify_status(bad, plan, extra_checks=extra_ok), mesh016.STATUS_FAILED)
        # failed case record mixed with solved -> FAILED; all failed -> UNVERIFIED
        failed = mesh016.failed_v016_case_record(plan[0], "analyze", "boom")
        mixed = [failed] + [c for c in cases if c["case_id"] != failed["case_id"]]
        self.assertEqual(mesh016.classify_status(mixed, plan, extra_checks=extra_ok), mesh016.STATUS_FAILED)
        self.assertEqual(mesh016.classify_status([failed], plan), mesh016.STATUS_UNVERIFIED)
        # missing required case -> UNVERIFIED
        required = {p["case_id"] for p in plan if p["required"]}
        missing = [c for c in cases if c["case_id"] != sorted(required)[0]]
        self.assertEqual(mesh016.classify_status(missing, plan, extra_checks=extra_ok), mesh016.STATUS_UNVERIFIED)
        # extra check failure -> FAILED
        for key in extra_ok:
            bad_extra = dict(extra_ok, **{key: False})
            self.assertEqual(mesh016.classify_status(cases, plan, extra_checks=bad_extra), mesh016.STATUS_FAILED, key)

    def test_v015_reproducibility_helper(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        v015_data = _make_v015_data(cases, plan)
        self.assertEqual(len(v015_data["cases"]), 4)
        before = "a" * 64
        repro = mesh016.build_v015_reproducibility(v015_data, before, before, cases)
        self.assertTrue(repro["available"])
        self.assertTrue(repro["unchanged"])
        self.assertTrue(repro["within_tolerance"])
        self.assertEqual(repro["overlap_count"], 4)
        self.assertEqual(repro["max_abs_rel_diff"], 0.0)
        self.assertTrue(repro["all_nodes_elements_equal"])
        self.assertTrue(repro["all_overlap_matched"])
        for p in repro["overlap_pairs"]:
            self.assertIn(p["v016_case_id"], {c["case_id"] for c in cases})
            self.assertIn(p["v015_case_id"], {c["case_id"] for c in v015_data["cases"]})
            self.assertTrue(p["nodes_equal"] and p["elements_equal"])
            self.assertEqual(p["rel_diff_f_r_total"], 0.0)
            self.assertEqual(len(p["per_layer_rel_diff_r_ac"]), 4)
        # perturb one V0.1.5 F_R by 1% -> outside 0.1% tolerance, hash change detected
        data2 = copy.deepcopy(v015_data)
        data2["cases"][0]["totals"]["f_r_total"] *= 1.01
        repro2 = mesh016.build_v015_reproducibility(data2, before, "b" * 64, cases)
        self.assertFalse(repro2["unchanged"])
        self.assertFalse(repro2["within_tolerance"])
        self.assertAlmostEqual(repro2["max_abs_rel_diff"], 0.01 / 1.01, places=9)
        # mesh count mismatch also breaks reproducibility
        data3 = copy.deepcopy(v015_data)
        data3["cases"][0]["mesh"]["nodes"] += 1
        repro3 = mesh016.build_v015_reproducibility(data3, before, before, cases)
        self.assertFalse(repro3["all_nodes_elements_equal"])
        self.assertFalse(repro3["within_tolerance"])
        # no V0.1.5 data -> unavailable, not matched
        repro4 = mesh016.build_v015_reproducibility(None, None, None, cases)
        self.assertFalse(repro4["available"])
        self.assertFalse(repro4["within_tolerance"])
        self.assertFalse(repro4["unchanged"])
        self.assertEqual(repro4["overlap_count"], 0)
        # V0.1.5 with only 400 kHz cases has no overlap with the 100 kHz-only V0.1.6 cases
        data5 = {"cases": [dict(copy.deepcopy(cases[0]), frequency_khz=400.0)]}
        repro5 = mesh016.build_v015_reproducibility(data5, before, before, cases)
        self.assertFalse(repro5["available"])
        self.assertEqual(repro5["overlap_count"], 0)


# ---------------------------------------------------------------------------
# Mocked driver tests (offline, temp files only)
# ---------------------------------------------------------------------------


class _FakeSession:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def femm(self):
        return None


def _fake_sim_factory(status_by_case: dict[str, str] | None = None):
    status_by_case = status_by_case or {}
    level_nodes = {0: (33000, 66000), 1: (76000, 152000), 2: (210000, 420000)}

    def fake_sim(cfg_entry, entry, run_dir, session=None):
        cid = entry["case_id"]
        if status_by_case.get(cid) == "fail":
            raise mesh016.FemmAcProbeError("analyze", "simulated crash", cid)
        topo = entry["topology"]
        idx = int(entry["copper_level_index"])
        nodes, elems = level_nodes[idx]
        if topo == "interleaved":
            nodes = int(nodes * 1.01)
            elems = int(elems * 1.01)
        if float(entry["mesh_air_mm"]) > 0.25:
            nodes = int(nodes * 0.55)
            elems = int(elems * 0.55)
        scale = DEFAULT_LEVEL_SCALES[idx] if entry["role"] == "copper_mesh_level" else 1.003
        fr = [v * scale for v in BASE_LAYER_FR[topo]]
        raw = _synthetic_raw(entry, cfg_entry, fr, nodes=nodes, elements=elems)
        tag = entry["case_id"]
        (Path(run_dir) / f"{tag}.fem").write_text("fake fem " + tag, encoding="ascii")
        (Path(run_dir) / f"{tag}.ans").write_text("fake ans " + tag * 8, encoding="ascii")
        raw["raw_files"] = {"fem": f"{tag}.fem", "ans": f"{tag}.ans"}
        return raw

    return fake_sim


class TestDriverOfflineMocked(unittest.TestCase):
    def setUp(self):
        # Offline mocked-driver test: use the OS temp directory so it is portable
        # to Linux CI (the hard-coded Windows staging root need not exist there).
        self.tmp = Path(tempfile.mkdtemp(prefix="pmdos_v016_test_"))
        self.temp_root = self.tmp / "fe_tmp"
        self.v015_path = self.tmp / "v015.json"
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg)
        self.v015_path.write_text(json.dumps(_make_v015_data(cases, plan)), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, cfg=None, **kwargs):
        cfg = cfg or mesh016.MultilayerMeshConfig()
        return mesh016.run_mesh_study(
            cfg,
            out_path=self.tmp / "out.json",
            md_path=self.tmp / "out.md",
            temp_root=self.temp_root,
            write_artifacts=True,
            v015_path=self.v015_path,
            **kwargs,
        )

    def _write_prior_manifest(self, *, all_deleted=True, bad_entry=False):
        path = self.tmp / "prior_cleanup.json"
        entry = {"name": "x.fem", "bytes": 10, "sha256": "a" * 64, "deleted": bool(all_deleted)}
        if bad_entry:
            entry = {"name": "x.fem", "bytes": 10}
        data = {
            "attempt": "synthetic prior attempt",
            "reason": "simulated earlier failure",
            "run_dir": "T/run_old",
            "file_count": 1,
            "total_bytes": 10,
            "all_deleted": bool(all_deleted),
            "files": [entry],
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_load_prior_cleanup_manifest_valid_and_invalid(self):
        good = self._write_prior_manifest()
        loaded = mesh016._load_prior_cleanup_manifest(good)
        self.assertEqual(loaded["attempt"], "synthetic prior attempt")
        self.assertEqual(loaded["manifest_source"], good.as_posix())
        self.assertEqual(len(loaded["files"]), 1)
        bad = self._write_prior_manifest(bad_entry=True)
        with self.assertRaises(ValueError):
            mesh016._load_prior_cleanup_manifest(bad)
        bad2 = self.tmp / "prior_bad2.json"
        bad2.write_text(json.dumps({"attempt": "x"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            mesh016._load_prior_cleanup_manifest(bad2)

    def test_prior_failed_attempt_manifest_embedded_and_verified(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        prior_path = self._write_prior_manifest()
        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", _FakeSession), \
             mock.patch.object(mesh016, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = self._run(prior_cleanup_manifests=[prior_path])
        self.assertEqual(res["status"], mesh016.STATUS_VERIFIED, res["status_rationale"])
        prior = res["raw_cleanup"]["prior_failed_attempts"]
        self.assertEqual(len(prior), 1)
        self.assertEqual(prior[0]["attempt"], "synthetic prior attempt")
        self.assertEqual(prior[0]["manifest_source"], prior_path.as_posix())
        self.assertTrue(prior[0]["all_deleted"])
        sraw = res["summary"]["raw_cleanup"]
        self.assertEqual(sraw["prior_failed_attempt_count"], 1)
        self.assertNotIn("prior_failed_attempts", sraw)
        self.assertNotIn("files", sraw)
        data = json.loads((self.tmp / "out.json").read_text(encoding="utf-8"))
        self.assertEqual(data["raw_cleanup"]["prior_failed_attempts"][0]["attempt"], "synthetic prior attempt")
        md = (self.tmp / "out.md").read_text(encoding="utf-8")
        self.assertIn("先前失败尝试的原始文件清理记录", md)
        self.assertIn("synthetic prior attempt", md)
        self.assertIn("全部删除：`True`", md)

    def test_prior_failed_attempt_not_cleaned_fails_study(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        prior_path = self._write_prior_manifest(all_deleted=False)
        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", _FakeSession), \
             mock.patch.object(mesh016, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = self._run(prior_cleanup_manifests=[prior_path])
        self.assertEqual(res["status"], mesh016.STATUS_FAILED)
        self.assertIn("prior failed attempt", res["status_rationale"])

    def test_mocked_full_run_writes_clean_artifacts_and_verified(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", _FakeSession), \
             mock.patch.object(mesh016, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = self._run()
        self.assertEqual(res["status"], mesh016.STATUS_VERIFIED, res["status_rationale"])
        self.assertEqual(res["errors"], [])
        self.assertEqual(len(res["cases"]), 8)
        self.assertTrue(all(c["solved"] and c["checks"]["passed"] for c in res["cases"]))
        self.assertTrue(res["raw_cleanup"]["all_deleted"])
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertEqual(res["raw_cleanup"]["file_count"], 16)
        self.assertEqual(len(res["raw_cleanup"]["files"]), 16)
        self.assertFalse(self.temp_root.exists())
        self.assertEqual(res["metadata"]["grid"]["executed_case_ids"], res["metadata"]["grid"]["planned_case_ids"])
        self.assertFalse(res["metadata"]["grid"]["reduced_due_to_time_budget"])
        self.assertIn("full requested 8-case plan executed", res["metadata"]["grid"]["selection"])
        repro = res["metadata"]["v015_reproducibility"]
        self.assertTrue(repro["unchanged"])
        self.assertTrue(repro["within_tolerance"])
        self.assertEqual(repro["overlap_count"], 4)
        self.assertEqual(res["summary"]["v015_reproducibility"]["within_tolerance"], True)
        self.assertIn("VERIFIED_LIVE_AC", res["status_rationale"])
        # files written and readable
        out_json = self.tmp / "out.json"
        out_md = self.tmp / "out.md"
        self.assertTrue(out_json.exists() and out_md.exists())
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["study_id"], mesh016.STUDY_ID)
        self.assertEqual(data["status"], mesh016.STATUS_VERIFIED)
        self.assertLess(out_json.stat().st_size, MAX_JSON_BYTES)
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("VERIFIED_LIVE_AC", md)
        self.assertIn("out.json", md)
        self.assertIn("NOT_RELEASED", md)
        # tables consistent
        block, blocks = [], []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 8)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])

    def test_mocked_run_records_failed_case_and_reports_failed(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        cfg = mesh016.MultilayerMeshConfig()
        plan = mesh016.plan_mesh_cases(cfg)
        fail_id = _entry_for(plan, "block", 100.0, 0.012, 0.25)["case_id"]
        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", _FakeSession), \
             mock.patch.object(mesh016, "simulate_multilayer_case", side_effect=_fake_sim_factory({fail_id: "fail"})):
            res = self._run()
        self.assertEqual(res["status"], mesh016.STATUS_FAILED)
        self.assertEqual(len(res["cases"]), 8)
        failed = [c for c in res["cases"] if c["case_id"] == fail_id][0]
        self.assertFalse(failed["solved"])
        self.assertEqual(failed["error"]["stage"], "analyze")
        self.assertIsNone(failed["totals"])
        self.assertEqual(len(res["errors"]), 1)
        self.assertIn(fail_id, res["errors"][0]["case_id"])
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertEqual(res["raw_cleanup"]["file_count"], 14)  # 7 solved cases x 2 files
        self.assertIn("failed case", res["status_rationale"])

    def test_time_budget_skips_remaining_required_cases_and_unverified(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        cfg = mesh016.MultilayerMeshConfig(case_time_budget_s=1e-9)
        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", _FakeSession), \
             mock.patch.object(mesh016, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = self._run(cfg)
        self.assertEqual(res["status"], mesh016.STATUS_UNVERIFIED)
        self.assertEqual(len(res["cases"]), 0)
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertTrue(res["metadata"]["grid"]["reduced_due_to_time_budget"])
        skipped = res["metadata"]["grid"]["skipped_cases"]
        self.assertEqual(len(skipped), 8)
        self.assertTrue(all(s["reason"] == "case_time_budget_exceeded_before_start" for s in skipped))
        self.assertTrue(all(s["required"] for s in skipped))
        self.assertIn("skipped", res["status_rationale"].lower())
        self.assertIn("no cases were executed", res["status_rationale"].lower())
        self.assertEqual(len(res["cases"]) + len(skipped), 8)

    def test_environment_unavailable_is_unverified_with_cleanup(self):
        env = {"available": False, "error": "simulated missing FEMM"}
        with mock.patch.object(mesh016, "femm_environment", return_value=env):
            res = self._run()
        self.assertEqual(res["status"], mesh016.STATUS_UNVERIFIED)
        self.assertEqual(res["cases"], [])
        self.assertEqual(len(res["metadata"]["grid"]["skipped_cases"]), 8)
        self.assertTrue(all(s["reason"] == "femm_environment_unavailable" for s in res["metadata"]["grid"]["skipped_cases"]))
        self.assertEqual(res["errors"][0]["stage"], "environment")
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertEqual(res["raw_cleanup"]["file_count"], 0)
        self.assertFalse(self.temp_root.exists())

    def test_session_lock_failure_is_unverified(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}

        class BoomSession:
            def __enter__(self):
                raise TimeoutError("simulated lock timeout")

            def __exit__(self, *exc):
                return False

        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", BoomSession):
            res = self._run()
        self.assertEqual(res["status"], mesh016.STATUS_UNVERIFIED)
        self.assertEqual(res["cases"], [])
        self.assertEqual(res["errors"][0]["stage"], "session")
        self.assertTrue(all(s["reason"] == "femm_session_unavailable" for s in res["metadata"]["grid"]["skipped_cases"]))
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertFalse(self.temp_root.exists())

    def test_changed_v015_artifact_is_detected(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        real_sha = mesh016.sha256_file
        state = {"calls": 0}

        def flaky_sha(path):
            if Path(path) == self.v015_path:
                state["calls"] += 1
                if state["calls"] >= 2:
                    return "c" * 64
            return real_sha(path)

        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", _FakeSession), \
             mock.patch.object(mesh016, "simulate_multilayer_case", side_effect=_fake_sim_factory()), \
             mock.patch.object(mesh016, "sha256_file", side_effect=flaky_sha):
            res = self._run()
        self.assertEqual(res["status"], mesh016.STATUS_FAILED)
        self.assertFalse(res["metadata"]["v015_reproducibility"]["unchanged"])
        self.assertIn("V0.1.5 artifact hash changed", res["status_rationale"])

    def test_no_write_leaves_no_artifact_files(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        with mock.patch.object(mesh016, "femm_environment", return_value=env), \
             mock.patch.object(mesh016, "FemmSession", _FakeSession), \
             mock.patch.object(mesh016, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = mesh016.run_mesh_study(
                mesh016.MultilayerMeshConfig(),
                out_path=self.tmp / "nope.json",
                md_path=self.tmp / "nope.md",
                temp_root=self.temp_root,
                write_artifacts=False,
                v015_path=self.v015_path,
            )
        self.assertEqual(res["status"], mesh016.STATUS_VERIFIED)
        self.assertFalse((self.tmp / "nope.json").exists())
        self.assertFalse((self.tmp / "nope.md").exists())
        self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
        self.assertFalse(self.temp_root.exists())

    def test_markdown_renders_synthetic_result(self):
        cfg = mesh016.MultilayerMeshConfig()
        cases, plan = _build_synthetic_cases(cfg, skip_ids={mesh016.plan_mesh_cases(cfg)[-1]["case_id"]})
        s = mesh016.summarize_study(cases, plan, cfg, raw_cleanup={"file_count": 0, "total_bytes": 0}, limitations=["lim-a", "NOT_RELEASED"])
        result = {
            "status": mesh016.STATUS_UNVERIFIED,
            "status_rationale": "synthetic rationale",
            "metadata": {
                "reused_from": {"v015_script_sha256": "d" * 64},
                "timestamps_utc": {"finished": "2026-01-01T00:00:00+00:00"},
                "solver": {"name": "FEMM test", "pyfemm_version": "0.1.4"},
                "model": {
                    "settings": cfg.to_metadata(),
                    "geometry": {
                        "layer_centers_y_mm_bottom_to_top": mesh016.layer_centers_mm(cfg.base),
                        "air_box_size_mm": [30.0, 20.0],
                        "depth_m": 1.0,
                    },
                    "material": {"copper": {"sigma_ms_per_m": cfg.base.sigma_ms_per_m}},
                    "circuits": {
                        "sign_patterns_bottom_to_top": {k: list(v) for k, v in mesh016.SIGN_PATTERNS.items()},
                        "r_dc_layer_ohm": cfg.base.r_dc_layer_ohm,
                        "r_dc_total_series_equiv_ohm": 4 * cfg.base.r_dc_layer_ohm,
                        "p_dc_total_w": 0.5 * cfg.base.r_dc_layer_ohm,
                        "total_resistance_and_dc_reference": mesh016.TOTAL_RESISTANCE_DEFINITION,
                        "complex_vi_definition": mesh016.COMPLEX_VI_DEFINITION,
                    },
                    "convergence_criteria": {
                        "convergence_tol_rel_total_f_r": cfg.convergence_tol_rel,
                        "per_layer_tol_rel_r_ac_k": cfg.per_layer_tol_rel,
                        "air_mesh_tol_rel_total_f_r": cfg.air_mesh_tol_rel,
                        "air_per_layer_tol_rel_r_ac_k": cfg.air_per_layer_tol_rel,
                        "rel_change_conventions": mesh016.REL_CHANGE_CONVENTIONS,
                    },
                },
                "v015_reproducibility": {"available": False, "reason": "synthetic missing"},
            },
            "cases": cases,
            "summary": s,
            "raw_cleanup": {
                "temp_root": "T",
                "run_dir": "T/run_x",
                "file_count": 0,
                "total_bytes": 0,
                "all_deleted": True,
                "run_dir_exists_after_cleanup": False,
                "temp_root_removed": True,
                "temp_dir_exists_after_cleanup": False,
                "files": [],
            },
            "errors": [],
            "timings_s": {"session_enter_s": 0.0, "cases_phase_s": 1.0, "total_s": 1.0},
        }
        md = mesh016.render_markdown(result, json_path="x/multilayer_mesh_v016.json")
        self.assertIn("`UNVERIFIED`", md)
        self.assertIn("synthetic rationale", md)
        self.assertIn("block_t0p5mm_f100khz_cu0p035_a0p25", md)
        self.assertIn("0.035, 0.02, 0.012", md)
        self.assertIn("1.5%", md)
        self.assertIn("2%", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("multilayer_mesh_v016.json", md)
        self.assertIn("观测", md)
        self.assertIn("推断", md)
        self.assertIn("V0.1.5 重叠复现不可用", md)
        self.assertIn("不可用：missing", md)


# ---------------------------------------------------------------------------
# Read-only artifact verification (real run; skipped if artifact absent)
# ---------------------------------------------------------------------------


class TestArtifactReadOnlyV016(unittest.TestCase):
    """Re-derive the saved real-FEMM V0.1.6 artifact from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not MESH_JSON.exists():
            raise unittest.SkipTest(f"V0.1.6 mesh study artifact not generated yet: {MESH_JSON}")
        if not MESH_MD.exists():
            raise unittest.SkipTest(f"V0.1.6 mesh study markdown not generated yet: {MESH_MD}")
        cls.data = json.loads(MESH_JSON.read_text(encoding="utf-8"))
        cls.cases = cls.data["cases"]
        cls.by_id = {c["case_id"]: c for c in cls.cases}
        cls.cfg = mesh016.MultilayerMeshConfig()
        cls.plan = mesh016.plan_mesh_cases(cls.cfg)
        cls.plan_by_id = {p["case_id"]: p for p in cls.plan}

    def test_file_size_top_level_and_v015_unchanged(self):
        d = self.data
        self.assertLess(MESH_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(MESH_MD.stat().st_size, 64 * 1024)
        self.assertLess(MESH_JSON.stat().st_size, 300 * 1024)
        self.assertEqual(
            set(d),
            {
                "schema_version", "study_id", "kind", "status", "status_meaning", "api_contract",
                "metadata", "cases", "summary", "raw_cleanup", "errors", "status_rationale",
                "artifacts_written", "timings_s",
            },
        )
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["study_id"], "femm_ac_multilayer_mesh_v016")
        self.assertEqual(d["kind"], mesh016.KIND)
        self.assertEqual(d["status"], mesh016.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(set(d["status_meaning"]), set(mesh016.ALLOWED_STATUSES))
        self.assertTrue(d["status_rationale"].startswith("Real FEMM 4.2 planar AC magnetics solved 8/8 planned case"))
        aw = d["artifacts_written"]
        self.assertEqual(str(aw["json"]).replace("\\", "/").rsplit("/", 1)[-1], "multilayer_mesh_v016.json")
        self.assertEqual(str(aw["md"]).replace("\\", "/").rsplit("/", 1)[-1], "multilayer_mesh_v016.md")
        # V0.1.5 artifact read-only: actual file hash matches all recorded hashes and is unchanged
        self.assertTrue(V015_JSON.exists())
        actual_v015 = _sha256_file(V015_JSON)
        meta = d["metadata"]
        repro = meta["v015_reproducibility"]
        self.assertTrue(repro["unchanged"])
        self.assertEqual(repro["sha256_before"], actual_v015)
        self.assertEqual(repro["sha256_after"], actual_v015)
        self.assertEqual(d["summary"]["v015_reproducibility"]["sha256_before"], actual_v015)
        self.assertEqual(d["summary"]["v015_reproducibility"]["sha256_after"], actual_v015)

    def test_metadata_model_criteria_and_plan(self):
        d = self.data
        meta = d["metadata"]
        self.assertTrue(meta["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(meta["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)
        self.assertGreater(d["timings_s"]["cases_phase_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["total_s"], d["timings_s"]["session_enter_s"])
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_MULTILAYER_MESH_PROBE")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        reused = meta["reused_from"]
        self.assertEqual(reused["v015_script"], "scripts/run_femm_ac_multilayer.py")
        self.assertEqual(reused["v016_script"], "scripts/run_femm_ac_multilayer_mesh_v016.py")
        self.assertEqual(reused["v015_script_sha256"], _sha256_file(ROOT / "scripts" / "run_femm_ac_multilayer.py"))
        self.assertEqual(
            reused["v016_script_sha256"], _sha256_file(ROOT / "scripts" / "run_femm_ac_multilayer_mesh_v016.py")
        )
        model = meta["model"]
        settings = model["settings"]
        base = settings["base_v015_settings"]
        self.assertEqual(base["width_mm"], 10.0)
        self.assertEqual(base["thickness_mm"], 0.5)
        self.assertEqual(base["layer_gap_mm"], 0.2)
        self.assertEqual(base["n_layers"], 4)
        self.assertEqual(base["depth_m"], 1.0)
        self.assertEqual(base["current_per_layer_peak_a"], 0.5)
        self.assertEqual(base["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(base["temperature_c"], 20.0)
        self.assertEqual(settings["mesh_copper_levels_mm"], [0.035, 0.02, 0.012])
        self.assertEqual(settings["air_mesh_standard_mm"], 0.25)
        self.assertEqual(settings["air_mesh_coarse_mm"], 0.5)
        self.assertEqual(settings["air_mesh_check_copper_level_mm"], 0.012)
        self.assertEqual(settings["frequencies_khz"], [100.0])
        self.assertEqual(settings["primary_frequency_khz"], 100.0)
        self.assertFalse(settings["include_400khz"])
        self.assertEqual(settings["convergence_tol_rel"], 0.015)
        self.assertEqual(settings["per_layer_tol_rel"], 0.02)
        self.assertEqual(settings["air_mesh_tol_rel"], 0.015)
        self.assertEqual(settings["air_per_layer_tol_rel"], 0.02)
        self.assertLessEqual(settings["case_time_budget_s"], 300.0)
        for got, want in zip(model["geometry"]["layer_centers_y_mm_bottom_to_top"], [-1.05, -0.35, 0.35, 1.05]):
            self.assertAlmostEqual(got, want, places=12)
        self.assertEqual(model["geometry"]["air_box_size_mm"], [30.0, 20.0])
        self.assertEqual(model["geometry"]["depth_m"], 1.0)
        self.assertAlmostEqual(model["material"]["copper"]["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertEqual(model["material"]["gaps_and_air"]["conductivity_s_per_m"], 0.0)
        circuits = model["circuits"]
        self.assertEqual(circuits["names_bottom_to_top"], ["L1", "L2", "L3", "L4"])
        self.assertEqual(circuits["sign_patterns_bottom_to_top"], {"block": [1, 1, -1, -1], "interleaved": [1, -1, 1, -1]})
        self.assertAlmostEqual(circuits["r_dc_layer_ohm"], 0.003448, places=15)
        self.assertAlmostEqual(circuits["r_dc_total_series_equiv_ohm"], 0.013792, places=15)
        self.assertAlmostEqual(circuits["p_dc_total_w"], 0.001724, places=15)
        crit = model["convergence_criteria"]
        self.assertTrue(crit["preregistered"])
        self.assertGreaterEqual(crit["convergence_tol_rel_total_f_r"], 0.01)
        self.assertLessEqual(crit["convergence_tol_rel_total_f_r"], 0.02)
        self.assertIn("R_ac_total", crit["convergence_rule"])
        self.assertIn("Z_eq,total", circuits["complex_vi_definition"])
        grid = meta["grid"]
        plan_ids = [p["case_id"] for p in self.plan]
        self.assertEqual(grid["planned_case_ids"], plan_ids)
        self.assertEqual(grid["required_case_ids"], plan_ids)
        self.assertEqual(grid["copper_mesh_levels_mm"], [0.035, 0.02, 0.012])
        self.assertEqual(grid["mesh_air_standard_mm"], 0.25)
        self.assertEqual(grid["mesh_air_coarse_mm"], 0.5)
        self.assertEqual(grid["air_mesh_check_copper_level_mm"], 0.012)
        self.assertEqual(grid["executed_case_ids"], plan_ids)
        self.assertEqual(grid["skipped_cases"], [])
        self.assertFalse(grid["reduced_due_to_time_budget"])
        self.assertIn("full requested 8-case plan executed", grid["selection"])
        # top-level Dowell references re-derived with the engine directly
        self.assertEqual(set(meta["dowell_1d_reference"]), {"block@100khz", "interleaved@100khz"})
        for key, ref in meta["dowell_1d_reference"].items():
            topo, rest = key.split("@")
            f_khz = float(rest.replace("khz", ""))
            signs = mesh016.SIGN_PATTERNS[topo]
            i_rms = 0.5 / math.sqrt(2.0)
            layers = [FoilLayer(f"L{k + 1}", 0.5e-3, 10e-3, signs[k] * i_rms) for k in range(4)]
            direct = foil_layer_sequence_loss(layers, f_khz * 1e3, rho_ohm_m=COPPER_RHO_20_OHM_M, mu_r=1.0)
            self.assertAlmostEqual(ref["f_r_total"], direct["f_r_total"], places=12, msg=key)
            self.assertAlmostEqual(ref["total_p_dc_w_per_m"], direct["total_p_dc_w_per_m"], places=15, msg=key)
            self.assertAlmostEqual(ref["total_p_ac_w_per_m"], direct["total_p_ac_w_per_m"], places=15, msg=key)
            self.assertEqual(len(ref["layers"]), 4)

    def test_cases_and_per_layer_postchecks_rederived(self):
        self.assertEqual(len(self.cases), 8)
        self.assertEqual(set(self.by_id), set(self.plan_by_id))
        cfg = self.cfg
        for c in self.cases:
            cid = c["case_id"]
            p = self.plan_by_id[cid]
            self.assertTrue(c["solved"], cid)
            self.assertIsNone(c["error"], cid)
            self.assertEqual(c["topology"], p["topology"], cid)
            self.assertEqual(c["role"], p["role"], cid)
            self.assertTrue(c["required"], cid)
            self.assertEqual(c["copper_level_index"], p["copper_level_index"], cid)
            self.assertEqual(c["copper_level_label"], p["copper_level_label"], cid)
            self.assertAlmostEqual(c["frequency_hz"], c["frequency_khz"] * 1e3, places=9)
            self.assertEqual(c["frequency_khz"], 100.0)
            self.assertAlmostEqual(c["mesh_copper_mm"], p["mesh_copper_mm"], places=12)
            self.assertAlmostEqual(c["mesh_air_mm"], p["mesh_air_mm"], places=12)
            for got, want in zip(c["layer_centers_mm"], [-1.05, -0.35, 0.35, 1.05]):
                self.assertAlmostEqual(got, want, places=12)
            nodes, elems = c["mesh"]["nodes"], c["mesh"]["elements"]
            self.assertIsInstance(nodes, int)
            self.assertIsInstance(elems, int)
            self.assertGreater(nodes, 10000, cid)
            self.assertGreater(elems, nodes, cid)
            delta = skin_depth(c["frequency_hz"], cfg.base.rho_ohm_m, cfg.base.mu_r)
            self.assertAlmostEqual(c["skin_depth_m"], delta, places=15, msg=cid)
            self.assertAlmostEqual(c["penetration_ratio_delta"], cfg.base.thickness_m / delta, places=12, msg=cid)
            signs = mesh016.SIGN_PATTERNS[c["topology"]]
            want_currents = [0.5 * s for s in signs]
            self.assertEqual(c["current_distribution_set_peak_a"], want_currents, cid)
            self.assertEqual(len(c["layers"]), 4, cid)
            r_dc_layer = c["r_dc_layer_ohm"]
            self.assertAlmostEqual(r_dc_layer, 1.724e-8 / (0.01 * 0.0005), places=15, msg=cid)
            p_blocks, r_acs, f_rs = [], [], []
            sum_v = 0j
            sum_i = 0j
            sum_s = 0j
            for k, lay in enumerate(c["layers"]):
                self.assertEqual(lay["layer_index"], k + 1, cid)
                self.assertEqual(lay["circuit_name"], f"L{k + 1}", cid)
                self.assertAlmostEqual(lay["y_center_mm"], [-1.05, -0.35, 0.35, 1.05][k], places=12, msg=cid)
                self.assertAlmostEqual(lay["current_set_peak_a"], want_currents[k], places=15, msg=cid)
                cur = complex(lay["current_femm"]["re"], lay["current_femm"]["im"])
                vol = complex(lay["voltage_femm"]["re"], lay["voltage_femm"]["im"])
                flux = complex(lay["flux_linkage"]["re"], lay["flux_linkage"]["im"])
                blk = complex(lay["block_current"]["re"], lay["block_current"]["im"])
                for z in (cur, vol, flux, blk):
                    self.assertTrue(math.isfinite(z.real) and math.isfinite(z.imag), cid)
                rel_cur = abs(cur - want_currents[k]) / abs(want_currents[k])
                self.assertLessEqual(rel_cur, scan.KCL_LIMIT, f"{cid} L{k + 1}")
                rel_blk = abs(blk - cur) / abs(cur)
                self.assertLessEqual(rel_blk, scan.BLOCK_KCL_LIMIT, f"{cid} L{k + 1}")
                z = vol / cur
                self.assertAlmostEqual(lay["z_terminal_ohm"]["re"], z.real, places=12, msg=cid)
                self.assertAlmostEqual(lay["z_terminal_ohm"]["im"], z.imag, places=12, msg=cid)
                s_term = 0.5 * vol * cur.conjugate()
                self.assertAlmostEqual(lay["terminal_real_power_w"], s_term.real, places=12, msg=cid)
                self.assertAlmostEqual(lay["terminal_reactive_power_var"], s_term.imag, places=12, msg=cid)
                sum_v += vol
                sum_i += cur
                sum_s += s_term
                p_block = lay["block_resistive_loss_w"]
                self.assertTrue(math.isfinite(p_block) and p_block > 0.0, cid)
                self.assertAlmostEqual(lay["block_total_loss_w"], p_block, delta=1e-12 + 1e-9 * p_block, msg=cid)
                self.assertAlmostEqual(lay["block_copper_area_m2"], 10e-3 * 0.5e-3, places=15, msg=cid)
                r_ac_k = p_block / (0.5 * want_currents[k] ** 2)
                self.assertAlmostEqual(lay["r_ac_from_loss_ohm"], r_ac_k, places=12, msg=cid)
                f_r_k = r_ac_k / r_dc_layer
                self.assertAlmostEqual(lay["f_r_from_loss"], f_r_k, places=12, msg=cid)
                self.assertGreaterEqual(f_r_k, 1.0 - scan.FR_GE_ONE_TOL, f"{cid} L{k + 1}")
                p_blocks.append(p_block)
                r_acs.append(r_ac_k)
                f_rs.append(f_r_k)
            self.assertLessEqual(abs(sum_i) / 2.0, scan.KCL_LIMIT, cid)
            sum_blk = sum(complex(l["block_current"]["re"], l["block_current"]["im"]) for l in c["layers"])
            self.assertLessEqual(abs(sum_blk) / 2.0, scan.BLOCK_KCL_LIMIT, cid)
            t = c["totals"]
            p_total = sum(p_blocks)
            p_term = sum(l["terminal_real_power_w"] for l in c["layers"])
            q_term = sum(l["terminal_reactive_power_var"] for l in c["layers"])
            self.assertAlmostEqual(t["p_total_block_loss_w"], p_total, places=12, msg=cid)
            self.assertAlmostEqual(t["p_total_terminal_w"], p_term, places=12, msg=cid)
            self.assertAlmostEqual(t["q_total_terminal_var"], q_term, places=12, msg=cid)
            self.assertAlmostEqual(t["p_dc_w"], 0.5 * sum(v * v for v in want_currents) * r_dc_layer, places=15, msg=cid)
            self.assertAlmostEqual(t["r_dc_total_series_equiv_ohm"], 4 * r_dc_layer, places=15, msg=cid)
            self.assertAlmostEqual(t["r_ac_total_series_equiv_ohm"], sum(r_acs), places=12, msg=cid)
            self.assertAlmostEqual(t["f_r_total"], sum(r_acs) / (4 * r_dc_layer), places=12, msg=cid)
            self.assertAlmostEqual(t["f_r_total"], p_total / t["p_dc_w"], places=10, msg=cid)
            self.assertGreaterEqual(t["f_r_total"], 1.0, cid)
            self.assertLessEqual(abs(p_total - p_term) / abs(p_term), scan.POWER_LIMIT, cid)
            # total complex V/I quantities re-derived
            self.assertAlmostEqual(t["sum_complex_voltage_v"]["re"], sum_v.real, places=12, msg=cid)
            self.assertAlmostEqual(t["sum_complex_voltage_v"]["im"], sum_v.imag, places=12, msg=cid)
            self.assertAlmostEqual(t["sum_complex_current_a_check"]["re"], sum_i.real, places=12, msg=cid)
            self.assertAlmostEqual(t["sum_complex_current_a_check"]["im"], sum_i.imag, places=12, msg=cid)
            self.assertAlmostEqual(t["total_complex_power_va"]["re"], sum_s.real, places=12, msg=cid)
            self.assertAlmostEqual(t["total_complex_power_va"]["im"], sum_s.imag, places=12, msg=cid)
            zeq = t["z_equivalent_total_ohm"]
            self.assertAlmostEqual(zeq["re"], 2.0 * sum_s.real / 0.5**2, places=10, msg=cid)
            self.assertAlmostEqual(zeq["im"], 2.0 * sum_s.imag / 0.5**2, places=10, msg=cid)
            self.assertAlmostEqual(zeq["re"], t["r_ac_total_series_equiv_ohm"], delta=1e-4 * t["r_ac_total_series_equiv_ohm"], msg=cid)
            # check block consistency
            chk = c["checks"]
            self.assertAlmostEqual(chk["current_residual_rel"], max(abs(complex(l["current_femm"]["re"], l["current_femm"]["im"]) - want_currents[k]) / 0.5 for k, l in enumerate(c["layers"])), places=12)
            self.assertAlmostEqual(chk["net_ampturn_residual_rel"], abs(sum_i) / 2.0, places=12)
            self.assertAlmostEqual(chk["block_current_residual_rel"], max(abs(complex(l["block_current"]["re"], l["block_current"]["im"]) - complex(l["current_femm"]["re"], l["current_femm"]["im"])) / 0.5 for l in c["layers"]), places=12)
            self.assertAlmostEqual(chk["power_identity_total_rel"], abs(p_total - p_term) / abs(p_term), places=9)
            for flag in (
                "finite", "current_ok", "net_ampturn_ok", "block_current_ok", "net_block_current_ok",
                "power_identity_total_ok", "per_layer_nonnegative_ok", "f_r_ge_one_ok", "passed",
            ):
                self.assertTrue(chk[flag], f"{cid}:{flag}")
            # compact Dowell block re-derived
            dow = c["dowell_1d"]
            direct = mesh016.dowell_reference(cfg.base, c["topology"], c["frequency_hz"])
            self.assertAlmostEqual(dow["f_r_total"], direct["f_r_total"], places=12, msg=cid)
            self.assertAlmostEqual(dow["total_p_dc_w"], t["p_dc_w"], places=15, msg=cid)
            for k in range(4):
                self.assertAlmostEqual(dow["per_layer_f_r"][k], direct["layers"][k]["f_r"], places=12, msg=cid)
            for tt in ("setup", "solve", "total"):
                self.assertTrue(math.isfinite(c["timings_s"][tt]) and c["timings_s"][tt] > 0, cid)
            self.assertEqual(len(c["raw_files"]), 2, cid)

    def test_summary_equals_rederived_summary_and_status(self):
        d = self.data
        stored = d["summary"]
        rebuilt = mesh016.summarize_study(
            self.cases,
            self.plan,
            self.cfg,
            raw_cleanup=stored["raw_cleanup"],
            limitations=stored["limitations"],
            v015_reproducibility=stored["v015_reproducibility"],
        )
        self.assertEqual(rebuilt, stored)
        # counts / checks
        self.assertEqual(stored["cases_recorded"], 8)
        self.assertEqual(stored["cases_solved"], 8)
        self.assertEqual(stored["cases_passed_checks"], 8)
        chk = stored["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertTrue(chk["all_per_layer_loss_positive"])
        self.assertTrue(chk["all_per_layer_f_r_ge_one"])
        self.assertLessEqual(chk["max_current_residual_rel"], scan.KCL_LIMIT)
        self.assertLessEqual(chk["max_net_ampturn_residual_rel"], scan.KCL_LIMIT)
        self.assertLessEqual(chk["max_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertLessEqual(chk["max_net_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertLessEqual(chk["max_power_identity_total_rel"], scan.POWER_LIMIT)
        # copper convergence fully re-derived from cases
        conv = stored["copper_mesh_convergence"]
        self.assertEqual(conv["required_keys"], ["block@100khz", "interleaved@100khz"])
        self.assertEqual(stored["thresholds"]["convergence_tol_rel_total_f_r"], 0.015)
        self.assertTrue(conv["all_required_converged"])
        self.assertTrue(conv["all_mesh_refinement_effective"])
        self.assertEqual(d["status"], mesh016.STATUS_VERIFIED)
        for key in ("block@100khz", "interleaved@100khz"):
            topo = key.split("@")[0]
            an = conv["by_key"][key]
            self.assertEqual(an["levels_planned"], 3)
            self.assertEqual(an["levels_valid"], 3)
            self.assertEqual(an["copper_mesh_levels_mm"], [0.035, 0.02, 0.012])
            self.assertEqual(an["air_mesh_mm"], 0.25)
            cf = self.by_id[f"{topo}_t0p5mm_f100khz_cu0p02_a0p25"]
            cc = self.by_id[f"{topo}_t0p5mm_f100khz_cu0p012_a0p25"]
            c0 = self.by_id[f"{topo}_t0p5mm_f100khz_cu0p035_a0p25"]
            for rec, idx in ((c0, 0), (cf, 1), (cc, 2)):
                self.assertAlmostEqual(an["f_r_total"][idx], rec["totals"]["f_r_total"], places=12)
                self.assertAlmostEqual(an["r_ac_total_ohm"][idx], rec["totals"]["r_ac_total_series_equiv_ohm"], places=12)
                self.assertAlmostEqual(an["r_ac_over_r_dc_total"][idx], rec["totals"]["f_r_total"], places=12)
                self.assertEqual(an["nodes"][idx], rec["mesh"]["nodes"])
                self.assertEqual(an["elements"][idx], rec["mesh"]["elements"])
            rel = (cc["totals"]["f_r_total"] - cf["totals"]["f_r_total"]) / cc["totals"]["f_r_total"]
            ft = an["finest_two"]
            self.assertAlmostEqual(ft["abs_rel_change_f_r_total"], abs(rel), places=12)
            self.assertAlmostEqual(ft["signed_rel_change_f_r_total"], rel, places=12)
            self.assertAlmostEqual(ft["abs_rel_change_r_ac_total"], abs(rel), places=12)
            self.assertEqual(ft["from_mesh_copper_mm"], 0.02)
            self.assertEqual(ft["to_mesh_copper_mm"], 0.012)
            self.assertLessEqual(ft["abs_rel_change_f_r_total"], 0.015)
            self.assertLessEqual(ft["max_abs_per_layer_rel_change_r_ac"], 0.02)
            self.assertTrue(ft["meets_threshold_total"])
            self.assertTrue(ft["meets_threshold_per_layer"])
            self.assertTrue(an["growth"]["mesh_refinement_effective"])
            for pair in an["growth"]["adjacent_pairs"]:
                self.assertTrue(pair["both_increased"])
                self.assertGreater(pair["nodes_ratio"], 1.0)
                self.assertGreater(pair["elements_ratio"], 1.0)
            self.assertTrue(an["converged"])
            # air mesh pair at finest copper level
            ca = self.by_id[f"{topo}_t0p5mm_f100khz_cu0p012_a0p5"]
            a = stored["air_mesh_sensitivity"]["by_key"][key]
            self.assertTrue(a["available"])
            self.assertEqual(a["copper_mesh_mm"], 0.012)
            self.assertEqual(a["air_mesh_standard_mm"], 0.25)
            self.assertEqual(a["air_mesh_coarse_mm"], 0.50)
            rel_air = (ca["totals"]["f_r_total"] - cc["totals"]["f_r_total"]) / cc["totals"]["f_r_total"]
            self.assertAlmostEqual(a["abs_rel_change_f_r_total"], abs(rel_air), places=12)
            self.assertAlmostEqual(a["signed_rel_change_f_r_total"], rel_air, places=12)
            self.assertLessEqual(a["abs_rel_change_f_r_total"], 0.015)
            self.assertLessEqual(a["max_abs_per_layer_rel_change_r_ac"], 0.02)
            self.assertTrue(a["within_threshold"])
            self.assertEqual(a["standard_nodes"], cc["mesh"]["nodes"])
            self.assertEqual(a["coarse_nodes"], ca["mesh"]["nodes"])
            # Dowell comparison at all levels
            dw = stored["dowell_comparison"]["by_key"][key]
            direct = mesh016.dowell_reference(self.cfg.base, topo, 100e3)
            self.assertAlmostEqual(dw["dowell_f_r_total"], direct["f_r_total"], places=12)
            self.assertEqual(len(dw["femm_levels"]), 3)
            for lv, rec in zip(dw["femm_levels"], (c0, cf, cc)):
                self.assertAlmostEqual(lv["f_r_total_femm"], rec["totals"]["f_r_total"], places=12)
                rel_d = (rec["totals"]["f_r_total"] - direct["f_r_total"]) / direct["f_r_total"]
                self.assertAlmostEqual(lv["rel_diff_femm_vs_dowell"], rel_d, places=12)
                self.assertEqual(lv["femm_below_dowell"], bool(rel_d < 0.0))
        self.assertTrue(stored["air_mesh_sensitivity"]["all_required_within_threshold"])
        self.assertIn("observed", stored["interpretation"])
        self.assertIn("hypothesis_not_independently_verified", stored["interpretation"])
        self.assertIn("boundary", stored["interpretation"])
        # classify status re-derived from stored evidence
        repro = d["metadata"]["v015_reproducibility"]
        extra = {
            "required_cases_recorded": {p["case_id"] for p in self.plan if p["required"]} <= set(self.by_id),
            "copper_mesh_converged_required": conv["all_required_converged"],
            "air_mesh_within_threshold_required": stored["air_mesh_sensitivity"]["all_required_within_threshold"],
            "raw_manifest_complete": d["raw_cleanup"]["manifest_complete"],
            "raw_cleanup_completed": d["raw_cleanup"]["completed"],
            "v015_overlap_reproduced": repro["within_tolerance"],
            "v015_artifact_unchanged": repro["unchanged"],
        }
        self.assertTrue(all(extra.values()), extra)
        self.assertEqual(
            mesh016.classify_status(self.cases, self.plan, extra_checks=extra),
            d["status"],
        )
        # V0.1.5 overlap reproduction
        self.assertTrue(repro["available"])
        self.assertTrue(repro["within_tolerance"])
        self.assertTrue(repro["unchanged"])
        self.assertEqual(repro["overlap_count"], 4)
        self.assertLessEqual(repro["max_abs_rel_diff"], mesh016.V015_REPRO_TOL_REL)
        self.assertTrue(repro["all_nodes_elements_equal"])
        v015_data = json.loads(V015_JSON.read_text(encoding="utf-8"))
        v015_by_id = {c["case_id"]: c for c in v015_data["cases"]}
        for pair in repro["overlap_pairs"]:
            v15 = v015_by_id[pair["v015_case_id"]]
            v16 = self.by_id[pair["v016_case_id"]]
            self.assertEqual(pair["nodes_equal"], v16["mesh"]["nodes"] == v15["mesh"]["nodes"])
            self.assertEqual(pair["elements_equal"], v16["mesh"]["elements"] == v15["mesh"]["elements"])
            self.assertAlmostEqual(pair["v016_f_r_total"], v16["totals"]["f_r_total"], places=12)
            self.assertAlmostEqual(pair["v015_f_r_total"], v15["totals"]["f_r_total"], places=12)

    def test_cleanup_manifest(self):
        raw = self.data["raw_cleanup"]
        self.assertEqual(raw["file_count"], 16)
        self.assertEqual(len(raw["files"]), 16)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 10_000_000)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertTrue(raw["manifest_complete"])
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        self.assertEqual(raw["temp_root"], r"D:\Temp\19863\opencode\femm_ac_multilayer_mesh_tmp")
        names = [f["name"] for f in raw["files"]]
        self.assertEqual(len(set(names)), 16)
        manifest = {f["name"]: f for f in raw["files"]}
        self.assertEqual({Path(n).suffix for n in names}, {".fem", ".ans"})
        self.assertEqual(sum(1 for n in names if n.endswith(".fem")), 8)
        self.assertEqual(sum(1 for n in names if n.endswith(".ans")), 8)
        for f in raw["files"]:
            self.assertGreater(f["bytes"], 0, f["name"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["name"])
            self.assertTrue(f["deleted"], f["name"])
            self.assertIn(f["name"].rsplit(".", 1)[0], self.by_id)
        for c in self.cases:
            cid = c["case_id"]
            self.assertEqual({f["name"] for f in c["raw_files"]}, {f"{cid}.fem", f"{cid}.ans"})
            for f in c["raw_files"]:
                self.assertEqual(f, manifest[f["name"]])
                self.assertTrue(f["deleted"])
        self.assertEqual(sum(sum(f["bytes"] for f in c["raw_files"]) for c in self.cases), raw["total_bytes"])
        self.assertFalse(Path(raw["temp_root"]).exists())
        self.assertFalse(Path(raw["run_dir"]).exists())
        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        sraw = self.data["summary"]["raw_cleanup"]
        self.assertEqual(sraw["file_count"], raw["file_count"])
        self.assertEqual(sraw["total_bytes"], raw["total_bytes"])
        self.assertTrue(sraw["all_deleted"])
        self.assertNotIn("files", sraw)
        # prior failed attempt (attempt 2) raw cleanup manifest is preserved, never dropped
        prior = raw.get("prior_failed_attempts")
        self.assertIsInstance(prior, list)
        self.assertEqual(len(prior), 1)
        p0 = prior[0]
        self.assertEqual(p0["attempt"], "attempt_2_after_script_finalization")
        self.assertEqual(p0["source_status"], "FAILED")
        self.assertEqual(p0["file_count"], 16)
        self.assertEqual(len(p0["files"]), 16)
        self.assertEqual(p0["total_bytes"], sum(f["bytes"] for f in p0["files"]))
        self.assertGreater(p0["total_bytes"], 10_000_000)
        self.assertTrue(p0["all_deleted"])
        self.assertFalse(p0["run_dir_exists_after_cleanup"])
        self.assertTrue(p0["temp_root_removed"])
        self.assertFalse(p0["temp_dir_exists_after_cleanup"])
        self.assertTrue(p0.get("manifest_source"))
        pnames = [f["name"] for f in p0["files"]]
        self.assertEqual(len(set(pnames)), 16)
        self.assertEqual(sum(1 for n in pnames if n.endswith(".fem")), 8)
        self.assertEqual(sum(1 for n in pnames if n.endswith(".ans")), 8)
        for f in p0["files"]:
            self.assertGreater(f["bytes"], 0, f["name"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["name"])
            self.assertTrue(f["deleted"], f["name"])
        self.assertEqual(sraw["prior_failed_attempt_count"], 1)
        self.assertNotIn("prior_failed_attempts", sraw)
        self.assertTrue(p0["manifest_source"].endswith("femm_ac_multilayer_mesh_prior_failed_manifest.json"))

    def test_markdown_matches_json(self):
        md = MESH_MD.read_text(encoding="utf-8")
        d = self.data
        s = d["summary"]
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("multilayer_mesh_v016.json", md)
        self.assertIn("NOT_RELEASED", md)
        for c in self.cases:
            self.assertIn(c["case_id"], md)
            self.assertIn(f"{c['totals']['f_r_total']:.4f}", md)
        conv = s["copper_mesh_convergence"]["by_key"]
        for key, an in conv.items():
            ft = an["finest_two"]
            self.assertIn(f"{ft['f_r_total_from']:.6f}", md)
            self.assertIn(f"{ft['f_r_total_to']:.6f}", md)
            self.assertIn(f"{abs(ft['signed_rel_change_f_r_total']) * 100:.4f}%", md)
            self.assertIn(str(an["converged"]), md)
        air = s["air_mesh_sensitivity"]["by_key"]
        for key, a in air.items():
            self.assertIn(f"{a['f_r_total_standard_air']:.6f}", md)
            self.assertIn(f"{a['f_r_total_coarse_air']:.6f}", md)
        self.assertIn(f"{s['thresholds']['convergence_tol_rel_total_f_r'] * 100:g}%", md)
        self.assertIn(f"{s['thresholds']['per_layer_tol_rel_r_ac_k'] * 100:g}%", md)
        for key, dw in s["dowell_comparison"]["by_key"].items():
            self.assertIn(f"{dw['dowell_f_r_total']:.4f}", md)
        raw = d["raw_cleanup"]
        self.assertIn(str(raw["total_bytes"]), md)
        self.assertIn(f"{raw['file_count']} 个文件", md)
        self.assertIn(f"全部删除：`{raw['all_deleted']}`", md)
        self.assertIn(f"临时根目录已删除：`{raw['temp_root_removed']}`", md)
        self.assertIn("观测", md)
        self.assertIn("推断", md)
        for lim in s["limitations"]:
            self.assertIn(lim, md)
        for f in raw["files"]:
            self.assertIn(f["name"], md)
            self.assertIn(f["sha256"], md)
        self.assertIn("先前失败尝试的原始文件清理记录", md)
        self.assertIn("attempt_2_after_script_finalization", md)
        self.assertIn(str(raw["prior_failed_attempts"][0]["total_bytes"]), md)
        # every markdown table has consistent column counts and a separator row
        block: list[str] = []
        blocks: list[list[str]] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 8)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_MULTILAYER_MESH") == "1",
    "set PMDOS_RUN_FEMM_AC_MULTILAYER_MESH=1 to run two real FEMM 4-layer AC copper-mesh levels",
)
class TestMultilayerMeshLiveOptIn(unittest.TestCase):
    def test_real_femm_two_copper_levels_run_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = mesh016.DEFAULT_TEMP_ROOT
        base.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        before = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        created: list[Path] = []
        try:
            cfg = mesh016.MultilayerMeshConfig()
            plan = mesh016.plan_mesh_cases(cfg)
            out = {}
            for cu, entry in (
                (0.035, _entry_for(plan, "block", 100.0, 0.035, 0.25)),
                (0.020, _entry_for(plan, "block", 100.0, 0.020, 0.25)),
            ):
                rec = mesh016.simulate_multilayer_case(mesh016.cfg_for_entry(cfg.base, entry), entry, run_dir)
                created.extend([run_dir / rec["raw_files"]["fem"], run_dir / rec["raw_files"]["ans"]])
                case = mesh016.build_v016_case_record(entry, rec, cfg)
                self.assertTrue(case["solved"])
                self.assertTrue(case["checks"]["passed"], case["checks"])
                self.assertLessEqual(case["checks"]["current_residual_rel"], scan.KCL_LIMIT)
                self.assertLessEqual(case["checks"]["net_ampturn_residual_rel"], scan.KCL_LIMIT)
                self.assertLessEqual(case["checks"]["block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
                self.assertLessEqual(case["checks"]["power_identity_total_rel"], scan.POWER_LIMIT)
                self.assertGreaterEqual(case["totals"]["f_r_total"], 1.0)
                self.assertGreater(case["mesh"]["nodes"], 1000)
                self.assertGreater(case["mesh"]["elements"], case["mesh"]["nodes"])
                self.assertEqual(len(case["layers"]), 4)
                self.assertIn("z_equivalent_total_ohm", case["totals"])
                out[cu] = case
            for p in created:
                self.assertTrue(p.exists() and p.stat().st_size > 1000, str(p))
            self.assertGreater(out[0.020]["mesh"]["nodes"], out[0.035]["mesh"]["nodes"])
            self.assertGreater(out[0.020]["mesh"]["elements"], out[0.035]["mesh"]["elements"])
            self.assertGreaterEqual(out[0.020]["mesh"]["nodes"], out[0.035]["mesh"]["nodes"])
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)
            if base.exists() and not any(base.iterdir()):
                base.rmdir()
        after = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        self.assertEqual(before, after)  # opt-in live test never touches artifacts/
        self.assertFalse(base.exists())


if __name__ == "__main__":
    unittest.main()
