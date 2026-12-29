"""Offline-first tests for the V0.1.7 4-layer foil inter-layer gap sweep (d_gap).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_multilayer_gap_v017.py``
    (config validation, geometry/plan order/case ids, synthetic case records,
    gap-trend analysis, Dowell 1-D closed-window gap independence + engine
    geometry inspection, read-only V0.1.5/V0.1.6 0.2 mm overlap reproducibility
    helper, summary / interpretation aggregation, three-state classification,
    markdown rendering);
  * mocked offline driver tests (fake FEMM session + fake readout in a temp dir;
    never touches FEMM or ``artifacts/``) including failed case, unavailable
    environment, lock failure, time box and reference-hash-change detection;
  * read-only re-derivation of the delivered ``multilayer_gap_sweep_v017.json``
    / ``.md`` when present: 8 real cases, per-layer KCL / block KCL / power
    identity, F_R / R_ac re-derivation, gap trends, topology comparison, Dowell
    re-computation with ``FoilLayer`` / ``foil_layer_sequence_loss`` and 1-D
    gap independence, 0.2 mm overlap reproduction against both V0.1.5 and V0.1.6
    (artifact hashes unchanged), cleanup manifest and Markdown consistency.
Opt-in live run:
  * set ``PMDOS_RUN_FEMM_AC_MULTILAYER_GAP=1`` to solve one real block case at
    d_gap = 0.2 mm and one at d_gap = 0.5 mm in a temporary directory (never
    touches ``artifacts/``).
"""

from __future__ import annotations

import copy
import dataclasses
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

_MOD_NAME = "pmdos_run_femm_ac_multilayer_gap_v017"
_SPEC = importlib.util.spec_from_file_location(
    _MOD_NAME, ROOT / "scripts" / "run_femm_ac_multilayer_gap_v017.py"
)
assert _SPEC is not None and _SPEC.loader is not None
gap017 = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = gap017
_SPEC.loader.exec_module(gap017)
scan = gap017._v015  # reused V0.1.5 module (loaded by path inside V0.1.7)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
GAP_JSON = ARTIFACT_DIR / "multilayer_gap_sweep_v017.json"
GAP_MD = ARTIFACT_DIR / "multilayer_gap_sweep_v017.md"
V015_JSON = ARTIFACT_DIR / "multilayer_scan_v015.json"
V016_JSON = ARTIFACT_DIR / "multilayer_mesh_v016.json"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 250 * 1024

BASE_LAYER_FR = {
    "block": [1.8, 8.2, 8.2, 1.8],
    "interleaved": [1.9, 1.9, 1.9, 1.9],
}
GAP_NODES = {
    0.1: (74079, 147760),
    0.2: (76344, 152289),
    0.5: (77915, 155435),
    0.8: (78297, 156194),
}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _synthetic_raw(
    entry: dict,
    cfg_case,
    layer_f_r: list[float],
    *,
    nodes: int = 1234,
    elements: int = 2345,
) -> dict:
    """Synthetic raw FEMM readout satisfying (or letting a test deliberately violate) the checks."""
    topo = entry["topology"]
    signs = scan.SIGN_PATTERNS[topo]
    i_peak = float(cfg_case.current_per_layer_peak_a)
    r_dc_layer = cfg_case.r_dc_layer_ohm
    p_blocks = [0.5 * i_peak**2 * r_dc_layer * float(fr) for fr in layer_f_r]
    x_layers = [0.05, 0.02, 0.02, 0.05]
    centers = gap017.layer_centers_mm(cfg_case)
    circuits = []
    layers = []
    for k in range(4):
        i_k = complex(signs[k] * i_peak)
        r_term = p_blocks[k] / (0.5 * abs(i_k) ** 2)
        v_k = i_k * complex(r_term, x_layers[k])
        flux_k = complex(1e-8 * (k + 1), -2e-9 * (k + 1))
        circuits.append(
            {
                "name": gap017.CIRCUIT_NAMES[k],
                "current": gap017._complex_pair(i_k),
                "voltage": gap017._complex_pair(v_k),
                "flux_linkage": gap017._complex_pair(flux_k),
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
                "copper_area_m2": cfg_case.width_m * cfg_case.thickness_m,
                "block_current": gap017._complex_pair(i_k),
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
    cfg: gap017.GapSweepConfig,
    *,
    gap_scale_fn=None,
    skip_ids: set[str] | None = None,
    fail_ids: set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    plan = gap017.plan_gap_cases(cfg)
    if gap_scale_fn is None:
        gap_scale_fn = lambda gap: 1.0  # noqa: E731
    skip = skip_ids or set()
    fail = fail_ids or set()
    cases: list[dict] = []
    for e in plan:
        cid = e["case_id"]
        if cid in skip:
            continue
        if cid in fail:
            cases.append(gap017.failed_v017_case_record(e, "analyze", "simulated crash"))
            continue
        cfg_case = gap017.cfg_for_entry(cfg, e)
        scale = float(gap_scale_fn(float(e["gap_mm"])))
        fr = [v * scale for v in BASE_LAYER_FR[e["topology"]]]
        nodes, elems = GAP_NODES[round(float(e["gap_mm"]), 3)]
        raw = _synthetic_raw(e, cfg_case, fr, nodes=nodes, elements=elems)
        cases.append(gap017.build_v017_case_record(e, raw, cfg))
    return cases, plan


def _make_ref_artifacts(cases: list[dict], plan: list[dict]) -> tuple[dict, dict]:
    """Build fake V0.1.5 and V0.1.6 artifacts from the synthetic 0.2 mm anchor cases (exact match)."""
    v015_cases, v016_cases = [], []
    for e in plan:
        if abs(float(e["gap_mm"]) - 0.2) > 1e-12:
            continue
        c = next(x for x in cases if x["case_id"] == e["case_id"])
        v15 = copy.deepcopy(c)
        v15["case_id"] = f"{e['topology']}_t0p5mm_f100khz_fine"
        v16 = copy.deepcopy(c)
        v16["case_id"] = f"{e['topology']}_t0p5mm_f100khz_cu0p02_a0p25"
        v015_cases.append(v15)
        v016_cases.append(v16)
    v015 = {
        "status": "VERIFIED_LIVE_AC",
        "cases": v015_cases,
        "metadata": {"model": {"settings": {"layer_gap_mm": 0.2}}},
    }
    v016 = {
        "status": "VERIFIED_LIVE_AC",
        "cases": v016_cases,
        "metadata": {"model": {"settings": {"base_v015_settings": {"layer_gap_mm": 0.2}}}},
    }
    return v015, v016


# ---------------------------------------------------------------------------
# Pure functions: config, geometry, plan
# ---------------------------------------------------------------------------


class TestConfigGeometryAndPlan(unittest.TestCase):
    def test_default_config_fixes_all_parameters_except_gap(self):
        cfg = gap017.GapSweepConfig()
        b = cfg.base
        self.assertEqual(b.width_mm, 10.0)
        self.assertEqual(b.thickness_mm, 0.5)
        self.assertEqual(b.layer_gap_mm, 0.2)
        self.assertEqual(b.n_layers, 4)
        self.assertEqual((b.box_half_x_mm, b.box_half_y_mm), (15.0, 10.0))
        self.assertEqual(b.depth_m, 1.0)
        self.assertEqual(b.current_per_layer_peak_a, 0.5)
        self.assertEqual(b.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(b.rho_ohm_m, 1.724e-8)
        self.assertEqual(b.temperature_c, 20.0)
        self.assertEqual(b.mu_r, 1.0)
        self.assertEqual(b.mesh_copper_mm, 0.02)
        self.assertEqual(b.frequencies_khz, (100.0, 400.0))  # base default; plan uses primary only
        self.assertEqual(b.primary_frequency_khz, 100.0)
        self.assertEqual(b.precision, 1e-9)
        self.assertEqual(b.min_angle_deg, 30.0)
        self.assertEqual(b.acsolver, 0)
        self.assertEqual(cfg.required_gaps_mm, (0.1, 0.2, 0.5))
        self.assertEqual(cfg.optional_gaps_mm, (0.8,))
        self.assertEqual(cfg.all_gaps_mm, (0.1, 0.2, 0.5, 0.8))
        self.assertEqual(cfg.mesh_copper_mm, 0.02)
        self.assertEqual(cfg.mesh_air_mm, 0.25)
        self.assertEqual(cfg.primary_frequency_khz, 100.0)
        self.assertEqual(cfg.case_time_budget_s, 200.0)
        self.assertEqual(gap017.MESH_COPPER_MM, 0.02)
        self.assertEqual(gap017.MESH_AIR_MM, 0.25)
        self.assertEqual(gap017.OVERLAP_GAP_MM, 0.2)
        self.assertEqual(gap017.OVERLAP_REPRO_TOL_REL, 1e-3)
        self.assertLessEqual(gap017.MAX_JSON_BYTES, 250 * 1024)
        self.assertEqual(gap017.MAX_JSON_BYTES, 250 * 1024)

    def test_gap_geometry_centers_and_stack_heights(self):
        cfg = gap017.GapSweepConfig()
        want = {
            0.1: ([-0.9, -0.3, 0.3, 0.9], 2.3, 0.6),
            0.2: ([-1.05, -0.35, 0.35, 1.05], 2.6, 0.7),
            0.5: ([-1.5, -0.5, 0.5, 1.5], 3.5, 1.0),
            0.8: ([-1.95, -0.65, 0.65, 1.95], 4.4, 1.3),
        }
        for gap, (centers, height, pitch) in want.items():
            c = gap017.cfg_for_gap(cfg.base, gap, cfg.mesh_air_mm)
            self.assertEqual(c.layer_gap_mm, gap)
            self.assertAlmostEqual(c.stack_height_mm, height, places=12)
            self.assertAlmostEqual(c.layer_pitch_mm, pitch, places=12)
            for got, exp in zip(gap017.layer_centers_mm(c), centers):
                self.assertAlmostEqual(got, exp, places=12)
            self.assertEqual(c.width_mm, 10.0)
            self.assertEqual(c.thickness_mm, 0.5)
            self.assertEqual((c.box_half_x_mm, c.box_half_y_mm), (15.0, 10.0))
            self.assertEqual(c.mesh_air_mm, 0.25)
            self.assertEqual(c.mesh_copper_mm, 0.02)
        md = cfg.to_metadata()
        self.assertEqual([v["gap_mm"] for v in md["gap_variants"]], [0.1, 0.2, 0.5, 0.8])
        self.assertEqual([v["required"] for v in md["gap_variants"]], [True, True, True, False])
        self.assertEqual(md["gap_variants"][0]["vertical_clearance_to_box_each_side_mm"], 8.85)
        self.assertEqual(md["gap_variants"][3]["vertical_clearance_to_box_each_side_mm"], 7.8)
        self.assertEqual(md["mesh_copper_mm_fixed"], 0.02)
        self.assertEqual(md["frequency_khz_fixed"], 100.0)
        self.assertEqual(md["overlap_anchor_gap_mm"], 0.2)
        # base config is not mutated by cfg_for_gap
        self.assertEqual(cfg.base.layer_gap_mm, 0.2)

    def test_config_validation_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=())
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=(0.1, 0.5))  # missing 0.2 anchor
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=(0.1, 0.2, 0.2))
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=(0.1, 0.2, 0.5), optional_gaps_mm=(0.5, 0.8))
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=(0.1, 0.2, -0.5))
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=(0.1, 0.2, 0.5), optional_gaps_mm=(0.0,))
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=(0.1, 0.2, 0.5), mesh_air_mm=0.0)
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(case_time_budget_s=0.0)
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(required_gaps_mm=(0.1, 0.2, 12.0))  # violates 30x20 box clearance
        with self.assertRaises(TypeError):
            gap017.GapSweepConfig(base={"width_mm": 10.0})  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            gap017.GapSweepConfig(base=gap017.MultilayerScanConfig(layer_gap_mm=0.3))
        self.assertIsNone(gap017.GapSweepConfig(case_time_budget_s=None).case_time_budget_s)
        cfg2 = gap017.GapSweepConfig(required_gaps_mm=[0.5, 0.2, 0.1], optional_gaps_mm=[])
        self.assertEqual(cfg2.required_gaps_mm, (0.1, 0.2, 0.5))
        self.assertEqual(cfg2.optional_gaps_mm, ())

    def test_case_ids_and_plan_order(self):
        self.assertEqual(
            gap017.case_id_for("block", 0.1, 0.5, 100.0, 0.02),
            "block_g0p1mm_t0p5mm_f100khz_cu0p02",
        )
        self.assertEqual(
            gap017.case_id_for("interleaved", 0.8, 0.5, 100.0, 0.02),
            "interleaved_g0p8mm_t0p5mm_f100khz_cu0p02",
        )
        with self.assertRaises(ValueError):
            gap017.case_id_for("other", 0.2, 0.5, 100.0, 0.02)
        with self.assertRaises(ValueError):
            gap017.case_id_for("block", 0.0, 0.5, 100.0, 0.02)
        cfg = gap017.GapSweepConfig()
        plan = gap017.plan_gap_cases(cfg)
        self.assertEqual(
            [p["case_id"] for p in plan],
            [
                "block_g0p2mm_t0p5mm_f100khz_cu0p02",
                "interleaved_g0p2mm_t0p5mm_f100khz_cu0p02",
                "block_g0p1mm_t0p5mm_f100khz_cu0p02",
                "interleaved_g0p1mm_t0p5mm_f100khz_cu0p02",
                "block_g0p5mm_t0p5mm_f100khz_cu0p02",
                "interleaved_g0p5mm_t0p5mm_f100khz_cu0p02",
                "block_g0p8mm_t0p5mm_f100khz_cu0p02",
                "interleaved_g0p8mm_t0p5mm_f100khz_cu0p02",
            ],
        )
        self.assertEqual([p["gap_mm"] for p in plan], [0.2, 0.2, 0.1, 0.1, 0.5, 0.5, 0.8, 0.8])
        self.assertEqual([p["required"] for p in plan], [True] * 6 + [False] * 2)
        self.assertEqual([p["role"] for p in plan], ["required_gap"] * 6 + ["optional_gap"] * 2)
        self.assertEqual([p["is_overlap_anchor"] for p in plan], [True, True, False, False, False, False, False, False])
        self.assertEqual([p["topology"] for p in plan], ["block", "interleaved"] * 4)
        self.assertEqual(len({p["case_id"] for p in plan}), 8)
        for p in plan:
            self.assertEqual(p["thickness_mm"], 0.5)
            self.assertEqual(p["frequency_khz"], 100.0)
            self.assertAlmostEqual(p["frequency_hz"], 100e3, places=9)
            self.assertEqual(p["mesh_copper_mm"], 0.02)
            self.assertEqual(p["mesh_air_mm"], 0.25)
            self.assertEqual(scan._safe_tag(p["case_id"]), p["case_id"])
        # optional gaps empty -> only required 6
        plan6 = gap017.plan_gap_cases(gap017.GapSweepConfig(optional_gaps_mm=()))
        self.assertEqual(len(plan6), 6)
        self.assertTrue(all(p["required"] for p in plan6))

    def test_cfg_for_entry_changes_only_gap_and_air_mesh(self):
        cfg = gap017.GapSweepConfig()
        plan = gap017.plan_gap_cases(cfg)
        entry = next(p for p in plan if p["gap_mm"] == 0.8 and p["topology"] == "interleaved")
        c2 = gap017.cfg_for_entry(cfg, entry)
        self.assertEqual(c2.layer_gap_mm, 0.8)
        self.assertEqual(c2.mesh_air_mm, 0.25)
        self.assertEqual(c2.mesh_copper_mm, 0.02)
        self.assertEqual(c2.thickness_mm, 0.5)
        self.assertEqual(c2.width_mm, 10.0)
        self.assertEqual(c2.current_per_layer_peak_a, 0.5)
        self.assertEqual(c2.base if hasattr(c2, "base") else cfg.base.layer_gap_mm, 0.2)


# ---------------------------------------------------------------------------
# Pure functions: synthetic case records, trends, Dowell closed window
# ---------------------------------------------------------------------------


class TestCaseRecordsAndGapTrend(unittest.TestCase):
    def test_build_case_record_adds_gap_fields_and_total_complex_vi(self):
        cfg = gap017.GapSweepConfig()
        cases, plan = _build_synthetic_cases(cfg)
        self.assertEqual(len(cases), 8)
        self.assertEqual([c["case_id"] for c in cases], [p["case_id"] for p in plan])
        for c, p in zip(cases, plan):
            self.assertTrue(c["solved"], c["case_id"])
            self.assertEqual(c["layer_gap_mm"], p["gap_mm"])
            self.assertEqual(c["is_overlap_anchor"], p["is_overlap_anchor"])
            self.assertEqual(c["role"], p["role"])
            self.assertEqual(c["required"], p["required"])
            self.assertEqual(c["mesh_copper_mm"], 0.02)
            self.assertEqual(c["mesh_air_mm"], 0.25)
            self.assertAlmostEqual(c["stack_height_mm"], 4 * 0.5 + 3 * p["gap_mm"], places=12)
            self.assertAlmostEqual(c["layer_pitch_mm"], 0.5 + p["gap_mm"], places=12)
            cfg_case = gap017.cfg_for_entry(cfg, p)
            for got, want in zip(c["layer_centers_mm"], gap017.layer_centers_mm(cfg_case)):
                self.assertAlmostEqual(got, want, places=12)
            t = c["totals"]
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
            zeq = t["z_equivalent_total_ohm"]
            self.assertAlmostEqual(zeq["re"], 2.0 * s_total.real / 0.5**2, places=9)
            self.assertAlmostEqual(zeq["im"], 2.0 * s_total.imag / 0.5**2, places=9)
            self.assertAlmostEqual(zeq["re"], t["r_ac_total_series_equiv_ohm"], places=9)
            # Dowell embedded block is gap independent and equals the direct engine value
            dow = c["dowell_1d"]
            direct = gap017.dowell_reference(cfg.base, c["topology"], c["frequency_hz"])
            self.assertAlmostEqual(dow["f_r_total"], direct["f_r_total"], places=12)
            self.assertGreaterEqual(t["f_r_total"], 1.0)

    def test_gap_trend_decreasing_monotonic_per_layer(self):
        cfg = gap017.GapSweepConfig()
        cases, plan = _build_synthetic_cases(cfg, gap_scale_fn=lambda g: 1.0 - 0.05 * (g - 0.2))
        s = gap017.summarize_gap_sweep(cases, plan, cfg)
        for topo in ("block", "interleaved"):
            base_fr = sum(BASE_LAYER_FR[topo]) / 4.0  # block 5.0, interleaved 1.9
            tr = s["by_topology"][topo]["gap_trend"]
            self.assertTrue(tr["available"])
            self.assertEqual(tr["gaps_mm"], [0.1, 0.2, 0.5, 0.8])
            self.assertEqual(tr["anchor_gap_mm"], 0.2)
            self.assertAlmostEqual(tr["anchor_f_r_total"], base_fr, places=12)
            self.assertEqual(tr["direction"], "decreases_with_larger_gap")
            self.assertTrue(tr["monotonic_nonincreasing"])
            self.assertFalse(tr["monotonic_nondecreasing"])
            self.assertAlmostEqual(tr["f_r_total_min_gap"], base_fr * 1.005, places=12)
            self.assertAlmostEqual(tr["f_r_total_max_gap"], base_fr * 0.97, places=12)
            self.assertAlmostEqual(
                tr["signed_rel_change_max_vs_min"], (base_fr * 0.97 - base_fr * 1.005) / (base_fr * 1.005), places=12
            )
            self.assertEqual(len(tr["adjacent_steps"]), 3)
            for a, b in zip(tr["adjacent_steps"], tr["adjacent_steps"][1:]):
                self.assertEqual(a["to_gap_mm"], b["from_gap_mm"])
            for st in tr["adjacent_steps"]:
                self.assertLess(st["signed_rel_change_f_r"], 0.0)
                self.assertEqual(len(st["per_layer_signed_rel_change_f_r"]), 4)
            # relative to 0.2 mm anchor
            rel = {r["gap_mm"]: r["signed_rel_change_vs_anchor"] for r in tr["relative_to_anchor"]}
            self.assertAlmostEqual(rel[0.2], 0.0, places=12)
            self.assertAlmostEqual(rel[0.1], (1.005 - 1.0) / 1.0, places=12)
            self.assertAlmostEqual(rel[0.5], (1.0 - 0.05 * 0.3 - 1.0), places=12)
            # uniform scaling across layers -> all four layers tie; the first (L1) is reported
            self.assertEqual(len(set(round(v, 12) for v in tr["per_layer_signed_rel_change_max_vs_min"])), 1)
            self.assertEqual(tr["max_abs_per_layer_rel_change_circuit"], "L1")
            self.assertEqual(tr["max_abs_per_layer_rel_layer_index"], 1)
            self.assertAlmostEqual(
                tr["max_abs_per_layer_rel_change"],
                abs((1.0 - 0.05 * 0.6 - 1.005) / 1.005),
                places=12,
            )

    def test_gap_trend_increasing_and_flat_are_reported_honestly(self):
        cfg = gap017.GapSweepConfig()
        cases_up, plan = _build_synthetic_cases(cfg, gap_scale_fn=lambda g: 1.0 + 0.03 * (g - 0.2))
        s_up = gap017.summarize_gap_sweep(cases_up, plan, cfg)
        for topo in ("block", "interleaved"):
            tr = s_up["by_topology"][topo]["gap_trend"]
            self.assertEqual(tr["direction"], "increases_with_larger_gap")
            self.assertTrue(tr["monotonic_nondecreasing"])
            self.assertFalse(tr["monotonic_nonincreasing"])
            self.assertGreater(tr["signed_rel_change_max_vs_min"], 0.0)
            self.assertLess(tr["signed_rel_change_max_vs_min"], 0.03)
        cases_flat, plan = _build_synthetic_cases(cfg, gap_scale_fn=lambda g: 1.0)
        s_flat = gap017.summarize_gap_sweep(cases_flat, plan, cfg)
        for topo in ("block", "interleaved"):
            tr = s_flat["by_topology"][topo]["gap_trend"]
            self.assertEqual(tr["direction"], "flat_within_tolerance")
            self.assertTrue(tr["monotonic_nonincreasing"])
            self.assertTrue(tr["monotonic_nondecreasing"])
            self.assertEqual(tr["signed_rel_change_max_vs_min"], 0.0)

    def test_gap_trend_helper_non_monotonic_and_single_row(self):
        rows = [
            {"gap_mm": 0.1, "f_r_total": 5.0, "per_layer_f_r": [1.8, 8.2, 8.2, 1.8]},
            {"gap_mm": 0.2, "f_r_total": 5.1, "per_layer_f_r": [1.8, 8.3, 8.3, 1.8]},
            {"gap_mm": 0.5, "f_r_total": 4.9, "per_layer_f_r": [1.7, 8.1, 8.1, 1.7]},
        ]
        tr = gap017._gap_trend_for_topology(rows)
        self.assertTrue(tr["available"])
        self.assertEqual(tr["direction"], "decreases_with_larger_gap")
        self.assertFalse(tr["monotonic_nonincreasing"])
        self.assertFalse(tr["monotonic_nondecreasing"])
        self.assertEqual([s["signed_rel_change_f_r"] > 0 for s in tr["adjacent_steps"]], [True, False])
        single = gap017._gap_trend_for_topology(rows[:1])
        self.assertFalse(single["available"])
        self.assertIsNone(single["direction"])
        self.assertEqual(single["gaps_mm"], [0.1])
        empty = gap017._gap_trend_for_topology([])
        self.assertFalse(empty["available"])
        self.assertEqual(empty["gaps_mm"], [])

    def test_topology_comparison_and_reduction_trend(self):
        cfg = gap017.GapSweepConfig()
        plan = gap017.plan_gap_cases(cfg)
        # block drops faster than interleaved with larger gap -> interleaved reduction shrinks with gap
        cases = []
        for e in plan:
            cfg_case = gap017.cfg_for_entry(cfg, e)
            k = (1.0 - 0.2 * (float(e["gap_mm"]) - 0.2)) if e["topology"] == "block" else (1.0 - 0.05 * (float(e["gap_mm"]) - 0.2))
            fr = [v * k for v in BASE_LAYER_FR[e["topology"]]]
            nodes, elems = GAP_NODES[round(float(e["gap_mm"]), 3)]
            raw = _synthetic_raw(e, cfg_case, fr, nodes=nodes, elements=elems)
            cases.append(gap017.build_v017_case_record(e, raw, cfg))
        s = gap017.summarize_gap_sweep(cases, plan, cfg)
        rows = s["topology_comparison_by_gap"]
        self.assertEqual([r["gap_mm"] for r in rows], [0.1, 0.2, 0.5, 0.8])
        for r in rows:
            self.assertTrue(r["interleaved_lower_loss"])
            self.assertAlmostEqual(r["ratio_interleaved_over_block"], r["f_r_total_interleaved"] / r["f_r_total_block"], places=12)
            self.assertAlmostEqual(r["interleaved_reduction_pct"], (1.0 - r["ratio_interleaved_over_block"]) * 100.0, places=12)
            self.assertAlmostEqual(r["dowell_f_r_total_block"], 7.100829831783679, places=9)
            self.assertAlmostEqual(r["dowell_f_r_total_interleaved"], 2.3553389420275654, places=9)
            self.assertAlmostEqual(r["dowell_reduction_pct"], (1.0 - 2.3553389420275654 / 7.100829831783679) * 100.0, places=9)
        tc = s["topology_gap_trend"]
        self.assertTrue(tc["available"])
        self.assertTrue(tc["femm_interleaved_lower_all_gaps"])
        self.assertEqual(tc["femm_reduction_direction"], "reduction_decreases_with_larger_gap")
        self.assertLess(tc["femm_reduction_pct_max_gap"], tc["femm_reduction_pct_min_gap"])
        self.assertTrue(tc["femm_reduction_smaller_than_dowell_all_gaps"])

    def test_dowell_engine_has_no_gap_parameter_and_gap_independent(self):
        fields = {f.name for f in dataclasses.fields(FoilLayer)}
        self.assertEqual(fields, {"layer_id", "thickness_m", "width_m", "current_rms_a"})
        cfg = gap017.GapSweepConfig()
        cases, _ = _build_synthetic_cases(cfg)
        dw = gap017.evaluate_dowell_closed_window(cfg, cases)
        self.assertTrue(dw["gap_independent"])
        self.assertEqual(dw["dowell_callable_fields"]["has_gap_or_pitch_parameter"], False)
        self.assertEqual(dw["dowell_callable_fields"]["FoilLayer"], ["layer_id", "thickness_m", "width_m", "current_rms_a"])
        self.assertEqual(dw["max_abs_diff_across_configured_gaps"], {"block": 0.0, "interleaved": 0.0})
        self.assertAlmostEqual(dw["by_topology"]["block"]["dowell_f_r_total"], 7.100829831783679, places=9)
        self.assertAlmostEqual(dw["by_topology"]["interleaved"]["dowell_f_r_total"], 2.3553389420275654, places=9)
        for topo in ("block", "interleaved"):
            self.assertEqual(set(dw["by_topology"][topo]["dowell_gap_values_f_r_total"]), {"0.1", "0.2", "0.5", "0.8"})
            for v in dw["by_topology"][topo]["dowell_gap_values_f_r_total"].values():
                self.assertAlmostEqual(v, dw["by_topology"][topo]["dowell_f_r_total"], places=15)
            vs = dw["femm_vs_dowell_by_topology"][topo]
            self.assertEqual([r["gap_mm"] for r in vs], [0.1, 0.2, 0.5, 0.8])
            for r in vs:
                self.assertAlmostEqual(r["rel_diff_femm_vs_dowell"], (r["femm_f_r_total"] - r["dowell_f_r_total"]) / r["dowell_f_r_total"], places=12)
                self.assertEqual(r["femm_below_dowell"], bool(r["rel_diff_femm_vs_dowell"] < 0))
        # direct engine calls: identical inputs give identical results; open window is rejected
        i_rms = 0.5 / math.sqrt(2.0)
        layers = [FoilLayer(f"L{k + 1}", 0.5e-3, 10e-3, scan.SIGN_PATTERNS["block"][k] * i_rms) for k in range(4)]
        r1 = foil_layer_sequence_loss(layers, 100e3, rho_ohm_m=COPPER_RHO_20_OHM_M, mu_r=1.0)
        r2 = foil_layer_sequence_loss(layers, 100e3, rho_ohm_m=COPPER_RHO_20_OHM_M, mu_r=1.0)
        self.assertEqual(r1["f_r_total"], r2["f_r_total"])
        self.assertAlmostEqual(r1["f_r_total"], 7.100829831783679, places=9)
        open_layers = [FoilLayer("L1", 0.5e-3, 10e-3, i_rms)]
        with self.assertRaises(ValueError):
            foil_layer_sequence_loss(open_layers, 100e3)
        # metadata text documents the zero-thickness closure assumption
        self.assertIn("zero-thickness", gap017.DOWELL_CLOSED_WINDOW_NOTE)
        self.assertIn("sum(I_layer/width) = 0", gap017.DOWELL_CLOSED_WINDOW_NOTE)


# ---------------------------------------------------------------------------
# Read-only 0.2 mm overlap reproduction helper
# ---------------------------------------------------------------------------


class TestOverlapReproducibility(unittest.TestCase):
    def setUp(self):
        self.cfg = gap017.GapSweepConfig()
        self.cases, self.plan = _build_synthetic_cases(self.cfg)
        self.v015, self.v016 = _make_ref_artifacts(self.cases, self.plan)

    def test_artifact_layer_gap_mm_v015_v016_and_missing(self):
        self.assertEqual(gap017.artifact_layer_gap_mm(self.v015), 0.2)
        self.assertEqual(gap017.artifact_layer_gap_mm(self.v016), 0.2)
        self.assertIsNone(gap017.artifact_layer_gap_mm(None))
        self.assertIsNone(gap017.artifact_layer_gap_mm({}))
        self.assertIsNone(gap017.artifact_layer_gap_mm({"metadata": {"model": {"settings": {}}}}))

    def test_exact_overlap_matches_both_references(self):
        a = "a" * 64
        b = "b" * 64
        ov = gap017.build_overlap_reproducibility(
            self.v015,
            self.v016,
            self.cases,
            v015_sha_before=a,
            v015_sha_after=a,
            v016_sha_before=b,
            v016_sha_after=b,
        )
        self.assertTrue(ov["available"])
        self.assertTrue(ov["all_within_tolerance"])
        self.assertTrue(ov["all_unchanged"])
        self.assertTrue(ov["all_nodes_elements_equal"])
        self.assertEqual(ov["max_abs_rel_diff"], 0.0)
        for key in ("v015", "v016"):
            r = ov[key]
            self.assertEqual(r["reference_gap_mm"], 0.2)
            self.assertTrue(r["gap_matches_0p2"])
            self.assertEqual(r["overlap_count"], 2)
            self.assertEqual(r["max_abs_rel_diff"], 0.0)
            self.assertTrue(r["within_tolerance"])
            self.assertTrue(r["unchanged"])
            for p in r["overlap_pairs"]:
                self.assertTrue(p["nodes_equal"] and p["elements_equal"])
                self.assertEqual(p["v017_f_r_total"], p["reference_f_r_total"])
        self.assertEqual({p["reference_case_id"] for p in ov["v015"]["overlap_pairs"]}, {"block_t0p5mm_f100khz_fine", "interleaved_t0p5mm_f100khz_fine"})
        self.assertEqual({p["reference_case_id"] for p in ov["v016"]["overlap_pairs"]}, {"block_t0p5mm_f100khz_cu0p02_a0p25", "interleaved_t0p5mm_f100khz_cu0p02_a0p25"})

    def test_overlap_detects_number_node_gap_and_hash_mismatch(self):
        before = "a" * 64
        # 1) F_R mismatch
        v015_bad = copy.deepcopy(self.v015)
        v015_bad["cases"][0]["totals"]["f_r_total"] *= 1.01
        ov = gap017.build_overlap_reproducibility(
            v015_bad, self.v016, self.cases,
            v015_sha_before=before, v015_sha_after=before,
            v016_sha_before=before, v016_sha_after=before,
        )
        self.assertFalse(ov["v015"]["within_tolerance"])
        self.assertFalse(ov["all_within_tolerance"])
        self.assertAlmostEqual(ov["v015"]["max_abs_rel_diff"], 0.01 / 1.01, places=9)
        # 2) node mismatch
        v016_bad = copy.deepcopy(self.v016)
        v016_bad["cases"][0]["mesh"]["nodes"] += 1
        ov2 = gap017.build_overlap_reproducibility(
            self.v015, v016_bad, self.cases,
            v015_sha_before=before, v015_sha_after=before,
            v016_sha_before=before, v016_sha_after=before,
        )
        self.assertFalse(ov2["v016"]["all_nodes_elements_equal"])
        self.assertFalse(ov2["v016"]["within_tolerance"])
        # 3) reference gap mismatch
        v015_gap = copy.deepcopy(self.v015)
        v015_gap["metadata"]["model"]["settings"]["layer_gap_mm"] = 0.1
        ov3 = gap017.build_overlap_reproducibility(
            v015_gap, self.v016, self.cases,
            v015_sha_before=before, v015_sha_after=before,
            v016_sha_before=before, v016_sha_after=before,
        )
        self.assertFalse(ov3["v015"]["gap_matches_0p2"])
        self.assertFalse(ov3["v015"]["within_tolerance"])
        # 4) changed artifact hash
        ov4 = gap017.build_overlap_reproducibility(
            self.v015, self.v016, self.cases,
            v015_sha_before=before, v015_sha_after="c" * 64,
            v016_sha_before=before, v016_sha_after=before,
        )
        self.assertFalse(ov4["v015"]["unchanged"])
        self.assertFalse(ov4["all_unchanged"])
        # 5) missing reference
        ov5 = gap017.build_overlap_reproducibility(None, self.v016, self.cases)
        self.assertFalse(ov5["v015"]["available"])
        self.assertEqual(ov5["v015"]["overlap_count"], 0)
        self.assertFalse(ov5["v015"]["within_tolerance"])
        self.assertFalse(ov5["available"])
        self.assertIn("reason", ov5["v015"])
        # 6) V0.1.7 cases with no 0.2 anchor -> unavailable
        no_anchor = [c for c in self.cases if abs(float(c["layer_gap_mm"]) - 0.2) > 1e-12]
        ov6 = gap017.build_overlap_reproducibility(self.v015, self.v016, no_anchor)
        self.assertFalse(ov6["available"])
        self.assertEqual(ov6["v015"]["overlap_count"], 0)
        self.assertEqual(ov6["v016"]["overlap_count"], 0)


# ---------------------------------------------------------------------------
# Summary and status classification
# ---------------------------------------------------------------------------


class TestSummarizeAndClassify(unittest.TestCase):
    def test_full_consistent_summary(self):
        cfg = gap017.GapSweepConfig()
        cases, plan = _build_synthetic_cases(cfg, gap_scale_fn=lambda g: 1.0 - 0.05 * (g - 0.2))
        v015, v016 = _make_ref_artifacts(cases, plan)
        a, b = "a" * 64, "b" * 64
        ov = gap017.build_overlap_reproducibility(
            v015, v016, cases,
            v015_sha_before=a, v015_sha_after=a,
            v016_sha_before=b, v016_sha_after=b,
        )
        s = gap017.summarize_gap_sweep(
            cases, plan, cfg,
            raw_cleanup={"file_count": 16, "total_bytes": 100},
            limitations=["lim-a", "NOT_RELEASED"],
            overlap_reproducibility=ov,
        )
        self.assertEqual(s["cases_recorded"], 8)
        self.assertEqual(s["cases_solved"], 8)
        self.assertEqual(s["cases_passed_checks"], 8)
        self.assertEqual(s["required_gaps_mm"], [0.1, 0.2, 0.5])
        self.assertEqual(s["optional_gaps_mm"], [0.8])
        self.assertEqual(s["gaps_recorded_mm"], [0.1, 0.2, 0.5, 0.8])
        self.assertEqual(s["required_gaps_solved_mm"], [0.1, 0.2, 0.5])
        self.assertTrue(s["required_gaps_complete"])
        self.assertEqual(s["required_cases_missing"], [])
        self.assertEqual(len(s["optional_cases_solved"]), 2)
        self.assertEqual(s["optional_cases_not_solved"], [])
        self.assertTrue(s["checks"]["all_solved_cases_passed"])
        self.assertTrue(s["checks"]["all_per_layer_loss_positive"])
        self.assertTrue(s["checks"]["all_per_layer_f_r_ge_one"])
        self.assertLessEqual(s["checks"]["max_current_residual_rel"], scan.KCL_LIMIT)
        self.assertLessEqual(s["checks"]["max_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertLessEqual(s["checks"]["max_power_identity_total_rel"], scan.POWER_LIMIT)
        self.assertLessEqual(s["checks"]["max_abs_rel_diff_re_z_equivalent_vs_r_ac_total_diagnostic"], 1e-9)
        obs = s["interpretation"]["observed"]
        self.assertTrue(obs["gap_direction_agrees_between_topologies"])
        self.assertEqual(obs["gap_direction_by_topology"]["block"]["direction"], "decreases_with_larger_gap")
        self.assertEqual(obs["gap_direction_by_topology"]["interleaved"]["direction"], "decreases_with_larger_gap")
        self.assertTrue(obs["dowell_gap_independent"])
        self.assertTrue(obs["femm_interleaved_lower_all_gaps"])
        self.assertTrue(obs["femm_below_dowell_all_recorded"])
        self.assertEqual(obs["required_gap_trends"]["block"]["0.2"], 5.0)
        self.assertEqual(s["mesh"]["nodes_min"], 74079)
        self.assertEqual(s["mesh"]["nodes_max"], 78297)
        self.assertEqual(s["mesh"]["elements_min"], 147760)
        self.assertEqual(s["mesh"]["elements_max"], 156194)
        self.assertEqual(s["mesh"]["copper_mesh_mm_fixed"], 0.02)
        self.assertEqual(s["mesh"]["air_mesh_mm_fixed"], 0.25)
        self.assertEqual(s["raw_cleanup"], {"file_count": 16, "total_bytes": 100})
        self.assertEqual(s["overlap_reproducibility"]["all_within_tolerance"], True)
        # deterministic
        s2 = gap017.summarize_gap_sweep(
            cases, plan, cfg,
            raw_cleanup={"file_count": 16, "total_bytes": 100},
            limitations=["lim-a", "NOT_RELEASED"],
            overlap_reproducibility=ov,
        )
        self.assertEqual(s, s2)

    def test_optional_skipped_keeps_required_complete_and_verified(self):
        cfg = gap017.GapSweepConfig()
        plan = gap017.plan_gap_cases(cfg)
        skip = {p["case_id"] for p in plan if not p["required"]}
        cases, _ = _build_synthetic_cases(cfg, skip_ids=skip)
        s = gap017.summarize_gap_sweep(cases, plan, cfg)
        self.assertEqual(s["cases_recorded"], 6)
        self.assertTrue(s["required_gaps_complete"])
        self.assertEqual(s["optional_cases_solved"], [])
        self.assertEqual(len(s["optional_cases_not_solved"]), 2)
        self.assertEqual(s["gaps_recorded_mm"], [0.1, 0.2, 0.5])
        self.assertEqual(
            gap017.classify_status(cases, plan, extra_checks={"required_gaps_complete": True}),
            gap017.STATUS_VERIFIED,
        )

    def test_missing_required_gap_is_not_complete_and_unverified(self):
        cfg = gap017.GapSweepConfig()
        plan = gap017.plan_gap_cases(cfg)
        skip = {p["case_id"] for p in plan if abs(p["gap_mm"] - 0.5) < 1e-12}
        cases, _ = _build_synthetic_cases(cfg, skip_ids=skip)
        s = gap017.summarize_gap_sweep(cases, plan, cfg)
        self.assertFalse(s["required_gaps_complete"])
        self.assertEqual(len(s["required_cases_missing"]), 2)
        self.assertEqual(s["required_gaps_solved_mm"], [0.1, 0.2])
        self.assertEqual(
            gap017.classify_status(cases, plan, extra_checks={"required_gaps_complete": False}),
            gap017.STATUS_UNVERIFIED,
        )

    def test_classify_status_states(self):
        cfg = gap017.GapSweepConfig()
        cases, plan = _build_synthetic_cases(cfg)
        self.assertEqual(gap017.classify_status(cases, plan), gap017.STATUS_VERIFIED)
        self.assertEqual(gap017.classify_status(cases, plan, environment_available=False), gap017.STATUS_UNVERIFIED)
        self.assertEqual(gap017.classify_status(cases, plan, live_error="boom"), gap017.STATUS_UNVERIFIED)
        self.assertEqual(gap017.classify_status([], plan), gap017.STATUS_UNVERIFIED)
        failed = [gap017.failed_v017_case_record(plan[0], "analyze", "simulated")] + cases[1:]
        self.assertEqual(gap017.classify_status(failed, plan), gap017.STATUS_FAILED)
        self.assertEqual(gap017.classify_status(cases, plan, extra_checks={"x": False}), gap017.STATUS_FAILED)
        self.assertEqual(gap017.classify_status(cases, plan, extra_checks={"x": True}), gap017.STATUS_VERIFIED)
        all_failed = [gap017.failed_v017_case_record(p, "analyze", "simulated") for p in plan]
        self.assertEqual(gap017.classify_status(all_failed, plan), gap017.STATUS_UNVERIFIED)

    def test_valid_case_record_rejects_incomplete(self):
        cfg = gap017.GapSweepConfig()
        cases, _ = _build_synthetic_cases(cfg)
        good = cases[0]
        self.assertTrue(gap017._valid_case_record(good))
        for mutate in (
            lambda c: c.__setitem__("solved", False),
            lambda c: c["checks"].__setitem__("passed", False),
            lambda c: c.__setitem__("layers", c["layers"][:3]),
            lambda c: c.__setitem__("mesh", {"nodes": 0, "elements": 0}),
            lambda c: c["totals"].pop("f_r_total"),
        ):
            bad = copy.deepcopy(good)
            mutate(bad)
            self.assertFalse(gap017._valid_case_record(bad))
        self.assertFalse(gap017._valid_case_record(None))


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


def _fake_sim_factory(status_by_case: dict[str, str] | None = None, gap_scale_fn=None):
    status_by_case = status_by_case or {}
    if gap_scale_fn is None:
        gap_scale_fn = lambda gap: 1.0 - 0.05 * (gap - 0.2)  # noqa: E731

    def fake_sim(cfg_case, entry, run_dir, session=None):
        cid = entry["case_id"]
        if status_by_case.get(cid) == "fail":
            raise gap017.FemmAcProbeError("analyze", "simulated crash", cid)
        gap = float(entry["gap_mm"])
        scale = float(gap_scale_fn(gap))
        fr = [v * scale for v in BASE_LAYER_FR[entry["topology"]]]
        nodes, elems = GAP_NODES[round(gap, 3)]
        raw = _synthetic_raw(entry, cfg_case, fr, nodes=nodes, elements=elems)
        tag = entry["case_id"]
        (Path(run_dir) / f"{tag}.fem").write_text("fake fem " + tag, encoding="ascii")
        (Path(run_dir) / f"{tag}.ans").write_text("fake ans " + tag * 8, encoding="ascii")
        raw["raw_files"] = {"fem": f"{tag}.fem", "ans": f"{tag}.ans"}
        return raw

    return fake_sim


class TestDriverOfflineMocked(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pmdos_v017_test_"))
        self.temp_root = self.tmp / "fe_tmp"
        self.v015_path = self.tmp / "v015.json"
        self.v016_path = self.tmp / "v016.json"
        cfg = gap017.GapSweepConfig()
        cases, plan = _build_synthetic_cases(cfg, gap_scale_fn=lambda g: 1.0 - 0.05 * (g - 0.2))
        v015, v016 = _make_ref_artifacts(cases, plan)
        self.v015_path.write_text(json.dumps(v015), encoding="utf-8")
        self.v016_path.write_text(json.dumps(v016), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, cfg=None, **kwargs):
        cfg = cfg or gap017.GapSweepConfig()
        return gap017.run_gap_sweep(
            cfg,
            out_path=self.tmp / "out.json",
            md_path=self.tmp / "out.md",
            temp_root=self.temp_root,
            write_artifacts=True,
            v015_path=self.v015_path,
            v016_path=self.v016_path,
            **kwargs,
        )

    def test_mocked_full_run_writes_clean_artifacts_and_verified(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        with mock.patch.object(gap017, "femm_environment", return_value=env), \
             mock.patch.object(gap017, "FemmSession", _FakeSession), \
             mock.patch.object(gap017, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = self._run()
        self.assertEqual(res["status"], gap017.STATUS_VERIFIED, res["status_rationale"])
        self.assertEqual(res["errors"], [])
        self.assertEqual(len(res["cases"]), 8)
        self.assertTrue(all(c["solved"] and c["checks"]["passed"] for c in res["cases"]))
        self.assertTrue(res["raw_cleanup"]["all_deleted"])
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertEqual(res["raw_cleanup"]["file_count"], 16)
        self.assertEqual(len(res["raw_cleanup"]["files"]), 16)
        self.assertFalse(self.temp_root.exists())
        self.assertTrue(res["raw_cleanup"]["temp_root_removed"])
        self.assertFalse(res["raw_cleanup"]["temp_dir_exists_after_cleanup"])
        self.assertEqual(res["metadata"]["grid"]["executed_case_ids"], res["metadata"]["grid"]["planned_case_ids"])
        self.assertFalse(res["metadata"]["grid"]["reduced_due_to_time_budget"])
        self.assertIn("full requested 8-case plan executed", res["metadata"]["grid"]["selection"])
        ov = res["metadata"]["overlap_reproducibility"]
        self.assertTrue(ov["available"])
        self.assertTrue(ov["all_within_tolerance"])
        self.assertTrue(ov["all_unchanged"])
        self.assertEqual(ov["v015"]["overlap_count"], 2)
        self.assertEqual(ov["v016"]["overlap_count"], 2)
        self.assertEqual(ov["max_abs_rel_diff"], 0.0)
        self.assertTrue(res["summary"]["required_gaps_complete"])
        self.assertTrue(res["summary"]["dowell_closed_window"]["gap_independent"])
        self.assertIn("VERIFIED_LIVE_AC", res["status_rationale"])
        out_json = self.tmp / "out.json"
        out_md = self.tmp / "out.md"
        self.assertTrue(out_json.exists() and out_md.exists())
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["study_id"], gap017.STUDY_ID)
        self.assertEqual(data["status"], gap017.STATUS_VERIFIED)
        self.assertLess(out_json.stat().st_size, MAX_JSON_BYTES)
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("VERIFIED_LIVE_AC", md)
        self.assertIn("out.json", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("gap_independent", md)
        block, blocks = [], []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 10)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])

    def test_mocked_run_records_failed_case_and_reports_failed(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        cfg = gap017.GapSweepConfig()
        plan = gap017.plan_gap_cases(cfg)
        fail_id = next(p["case_id"] for p in plan if p["gap_mm"] == 0.5 and p["topology"] == "block")
        with mock.patch.object(gap017, "femm_environment", return_value=env), \
             mock.patch.object(gap017, "FemmSession", _FakeSession), \
             mock.patch.object(gap017, "simulate_multilayer_case", side_effect=_fake_sim_factory({fail_id: "fail"})):
            res = self._run()
        self.assertEqual(res["status"], gap017.STATUS_FAILED)
        self.assertEqual(len(res["cases"]), 8)
        failed = next(c for c in res["cases"] if c["case_id"] == fail_id)
        self.assertFalse(failed["solved"])
        self.assertEqual(failed["error"]["stage"], "analyze")
        self.assertIsNone(failed["totals"])
        self.assertEqual(failed["layer_gap_mm"], 0.5)
        self.assertEqual(len(res["errors"]), 1)
        self.assertIn(fail_id, res["errors"][0]["case_id"])
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertEqual(res["raw_cleanup"]["file_count"], 14)  # 7 solved cases x 2 files
        self.assertIn("failed case", res["status_rationale"])

    def test_time_budget_skips_all_cases_and_is_unverified(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        cfg = gap017.GapSweepConfig(case_time_budget_s=1e-9)
        with mock.patch.object(gap017, "femm_environment", return_value=env), \
             mock.patch.object(gap017, "FemmSession", _FakeSession), \
             mock.patch.object(gap017, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = self._run(cfg)
        self.assertEqual(res["status"], gap017.STATUS_UNVERIFIED)
        self.assertEqual(len(res["cases"]), 0)
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertTrue(res["metadata"]["grid"]["reduced_due_to_time_budget"])
        skipped = res["metadata"]["grid"]["skipped_cases"]
        self.assertEqual(len(skipped), 8)
        self.assertTrue(all(s["reason"] == "case_time_budget_exceeded_before_start" for s in skipped))
        self.assertEqual(sum(1 for s in skipped if s["required"]), 6)
        self.assertEqual(sum(1 for s in skipped if not s["required"]), 2)
        self.assertIn("no cases were executed", res["status_rationale"].lower())
        self.assertEqual(len(res["cases"]) + len(skipped), 8)

    def test_environment_unavailable_is_unverified_with_cleanup(self):
        env = {"available": False, "error": "simulated missing FEMM"}
        with mock.patch.object(gap017, "femm_environment", return_value=env):
            res = self._run()
        self.assertEqual(res["status"], gap017.STATUS_UNVERIFIED)
        self.assertEqual(res["cases"], [])
        self.assertEqual(len(res["metadata"]["grid"]["skipped_cases"]), 8)
        self.assertTrue(all(s["reason"] == "femm_environment_unavailable" for s in res["metadata"]["grid"]["skipped_cases"]))
        self.assertEqual(res["errors"][0]["stage"], "environment")
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertEqual(res["raw_cleanup"]["file_count"], 0)
        self.assertFalse(self.temp_root.exists())
        self.assertFalse(res["raw_cleanup"]["temp_dir_exists_after_cleanup"])

    def test_session_lock_failure_is_unverified(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}

        class BoomSession:
            def __enter__(self):
                raise TimeoutError("simulated lock timeout")

            def __exit__(self, *exc):
                return False

        with mock.patch.object(gap017, "femm_environment", return_value=env), \
             mock.patch.object(gap017, "FemmSession", BoomSession):
            res = self._run()
        self.assertEqual(res["status"], gap017.STATUS_UNVERIFIED)
        self.assertEqual(res["cases"], [])
        self.assertEqual(res["errors"][0]["stage"], "session")
        self.assertTrue(all(s["reason"] == "femm_session_unavailable" for s in res["metadata"]["grid"]["skipped_cases"]))
        self.assertTrue(res["raw_cleanup"]["completed"])
        self.assertFalse(self.temp_root.exists())

    def test_changed_reference_artifact_is_detected(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        real_sha = gap017.sha256_file
        state = {"calls": 0}

        def flaky_sha(path):
            if Path(path) == self.v015_path:
                state["calls"] += 1
                if state["calls"] >= 2:
                    return "c" * 64
            return real_sha(path)

        with mock.patch.object(gap017, "femm_environment", return_value=env), \
             mock.patch.object(gap017, "FemmSession", _FakeSession), \
             mock.patch.object(gap017, "simulate_multilayer_case", side_effect=_fake_sim_factory()), \
             mock.patch.object(gap017, "sha256_file", side_effect=flaky_sha):
            res = self._run()
        self.assertEqual(res["status"], gap017.STATUS_FAILED)
        self.assertFalse(res["metadata"]["overlap_reproducibility"]["v015"]["unchanged"])
        self.assertIn("V0.1.5 artifact hash changed", res["status_rationale"])

    def test_missing_reference_artifact_fails_overlap_check(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        self.v016_path.unlink()
        with mock.patch.object(gap017, "femm_environment", return_value=env), \
             mock.patch.object(gap017, "FemmSession", _FakeSession), \
             mock.patch.object(gap017, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = self._run()
        self.assertEqual(res["status"], gap017.STATUS_FAILED)
        ov = res["metadata"]["overlap_reproducibility"]
        self.assertFalse(ov["v016"]["within_tolerance"])
        self.assertFalse(ov["all_within_tolerance"])
        self.assertIn("V0.1.6 0.2 mm overlap not reproduced", res["status_rationale"])

    def test_no_write_leaves_no_artifact_files(self):
        env = {"available": True, "python_module": "fake_femm", "pyfemm_version": "0.1.4"}
        with mock.patch.object(gap017, "femm_environment", return_value=env), \
             mock.patch.object(gap017, "FemmSession", _FakeSession), \
             mock.patch.object(gap017, "simulate_multilayer_case", side_effect=_fake_sim_factory()):
            res = gap017.run_gap_sweep(
                gap017.GapSweepConfig(),
                out_path=self.tmp / "nope.json",
                md_path=self.tmp / "nope.md",
                temp_root=self.temp_root,
                write_artifacts=False,
                v015_path=self.v015_path,
                v016_path=self.v016_path,
            )
        self.assertEqual(res["status"], gap017.STATUS_VERIFIED)
        self.assertFalse((self.tmp / "nope.json").exists())
        self.assertFalse((self.tmp / "nope.md").exists())
        self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
        self.assertFalse(self.temp_root.exists())

    def test_markdown_renders_synthetic_result(self):
        cfg = gap017.GapSweepConfig()
        cases, plan = _build_synthetic_cases(cfg, skip_ids={gap017.plan_gap_cases(cfg)[-1]["case_id"]})
        s = gap017.summarize_gap_sweep(
            cases, plan, cfg,
            raw_cleanup={"file_count": 0, "total_bytes": 0},
            limitations=["lim-a", "NOT_RELEASED"],
            overlap_reproducibility={"available": False, "v015": {"path": "p", "reason": "missing"}, "v016": {"path": "q", "reason": "missing"}},
        )
        meta = {
            "reused_from": {"v015_script_sha256": "d" * 64},
            "timestamps_utc": {"finished": "2026-01-01T00:00:00+00:00"},
            "solver": {"name": "FEMM test", "pyfemm_version": "0.1.4"},
            "model": {
                "settings": cfg.to_metadata(),
                "geometry": {"gap_variants": cfg.to_metadata()["gap_variants"], "air_box_size_mm": [30.0, 20.0], "depth_m": 1.0},
                "material": {"copper": {"sigma_ms_per_m": cfg.base.sigma_ms_per_m}},
                "circuits": {
                    "sign_patterns_bottom_to_top": {k: list(v) for k, v in gap017.SIGN_PATTERNS.items()},
                    "r_dc_layer_ohm": cfg.base.r_dc_layer_ohm,
                    "r_dc_total_series_equiv_ohm": 4 * cfg.base.r_dc_layer_ohm,
                    "p_dc_total_w": 0.5 * cfg.base.r_dc_layer_ohm,
                    "total_resistance_and_dc_reference": gap017.TOTAL_RESISTANCE_DEFINITION,
                    "complex_vi_definition": gap017.COMPLEX_VI_DEFINITION,
                },
            },
            "overlap_reproducibility": s["overlap_reproducibility"],
        }
        result = {
            "status": gap017.STATUS_UNVERIFIED,
            "status_rationale": "synthetic rationale",
            "metadata": meta,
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
        md = gap017.render_markdown(result, json_path="x/multilayer_gap_sweep_v017.json")
        self.assertIn("`UNVERIFIED`", md)
        self.assertIn("synthetic rationale", md)
        self.assertIn("block_g0p2mm_t0p5mm_f100khz_cu0p02", md)
        self.assertIn("0.1, 0.2, 0.5", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("multilayer_gap_sweep_v017.json", md)
        self.assertIn("观测", md)
        self.assertIn("推断", md)
        self.assertIn("gap_independent", md)
        self.assertIn("1-D 参考", md)
        self.assertIn("均可用 = `False`", md)
        self.assertIn("原因：missing", md)


# ---------------------------------------------------------------------------
# Read-only artifact verification (real run; skipped if artifact absent)
# ---------------------------------------------------------------------------


class TestArtifactReadOnlyV017(unittest.TestCase):
    """Re-derive the saved real-FEMM V0.1.7 artifact from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not GAP_JSON.exists():
            raise unittest.SkipTest(f"V0.1.7 gap-sweep artifact not generated yet: {GAP_JSON}")
        if not GAP_MD.exists():
            raise unittest.SkipTest(f"V0.1.7 gap-sweep markdown not generated yet: {GAP_MD}")
        cls.data = json.loads(GAP_JSON.read_text(encoding="utf-8"))
        cls.cases = cls.data["cases"]
        cls.by_id = {c["case_id"]: c for c in cls.cases}
        cls.cfg = gap017.GapSweepConfig()
        cls.plan = gap017.plan_gap_cases(cls.cfg)
        cls.plan_by_id = {p["case_id"]: p for p in cls.plan}

    def test_file_size_top_level_and_reference_artifacts_unchanged(self):
        d = self.data
        self.assertLess(GAP_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(GAP_MD.stat().st_size, 64 * 1024)
        self.assertEqual(
            set(d),
            {
                "schema_version", "study_id", "kind", "status", "status_meaning", "api_contract",
                "metadata", "cases", "summary", "raw_cleanup", "errors", "status_rationale",
                "artifacts_written", "timings_s",
            },
        )
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["study_id"], gap017.STUDY_ID)
        self.assertEqual(d["kind"], gap017.KIND)
        self.assertEqual(d["status"], gap017.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(set(d["status_meaning"]), set(gap017.ALLOWED_STATUSES))
        self.assertTrue(d["status_rationale"].startswith("Real FEMM 4.2 planar AC magnetics solved 8/8 planned case"))
        aw = d["artifacts_written"]
        self.assertEqual(str(aw["json"]).replace("\\", "/").rsplit("/", 1)[-1], "multilayer_gap_sweep_v017.json")
        self.assertEqual(str(aw["md"]).replace("\\", "/").rsplit("/", 1)[-1], "multilayer_gap_sweep_v017.md")
        # both reference artifacts are read-only: actual file hash matches recorded before/after and unchanged
        self.assertTrue(V015_JSON.exists() and V016_JSON.exists())
        ov = d["metadata"]["overlap_reproducibility"]
        for key, path in (("v015", V015_JSON), ("v016", V016_JSON)):
            actual = _sha256_file(path)
            self.assertEqual(ov[key]["sha256_before"], actual)
            self.assertEqual(ov[key]["sha256_after"], actual)
            self.assertTrue(ov[key]["unchanged"])
            self.assertEqual(d["summary"]["overlap_reproducibility"][key]["sha256_before"], actual)
            self.assertEqual(d["summary"]["overlap_reproducibility"][key]["sha256_after"], actual)

    def test_metadata_model_and_plan(self):
        d = self.data
        meta = d["metadata"]
        self.assertTrue(meta["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(meta["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)
        self.assertGreater(d["timings_s"]["cases_phase_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["total_s"], d["timings_s"]["session_enter_s"])
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_MULTILAYER_GAP_SWEEP_PROBE")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        reused = meta["reused_from"]
        self.assertEqual(reused["v015_script"], "scripts/run_femm_ac_multilayer.py")
        self.assertEqual(reused["v017_script"], "scripts/run_femm_ac_multilayer_gap_v017.py")
        self.assertEqual(reused["v015_script_sha256"], _sha256_file(ROOT / "scripts" / "run_femm_ac_multilayer.py"))
        self.assertEqual(
            reused["v017_script_sha256"], _sha256_file(ROOT / "scripts" / "run_femm_ac_multilayer_gap_v017.py")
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
        self.assertEqual(settings["required_gaps_mm"], [0.1, 0.2, 0.5])
        self.assertEqual(settings["optional_gaps_mm"], [0.8])
        self.assertEqual(settings["all_gaps_mm"], [0.1, 0.2, 0.5, 0.8])
        self.assertEqual(settings["overlap_anchor_gap_mm"], 0.2)
        self.assertEqual(settings["mesh_copper_mm_fixed"], 0.02)
        self.assertEqual(settings["mesh_air_mm_fixed"], 0.25)
        self.assertEqual(settings["frequency_khz_fixed"], 100.0)
        self.assertLessEqual(settings["case_time_budget_s"], 240.0)
        geom = model["geometry"]
        self.assertEqual(geom["air_box_size_mm"], [30.0, 20.0])
        self.assertEqual(geom["depth_m"], 1.0)
        self.assertEqual(geom["iterated_variable"], "layer_gap_y_mm (d_gap)")
        variants = {v["gap_mm"]: v for v in geom["gap_variants"]}
        self.assertEqual(sorted(variants), [0.1, 0.2, 0.5, 0.8])
        self.assertEqual([variants[g]["required"] for g in (0.1, 0.2, 0.5, 0.8)], [True, True, True, False])
        self.assertAlmostEqual(variants[0.1]["stack_height_mm"], 2.3, places=12)
        self.assertAlmostEqual(variants[0.2]["stack_height_mm"], 2.6, places=12)
        self.assertAlmostEqual(variants[0.5]["stack_height_mm"], 3.5, places=12)
        self.assertAlmostEqual(variants[0.8]["stack_height_mm"], 4.4, places=12)
        for got, want in zip(variants[0.2]["layer_centers_y_mm_bottom_to_top"], [-1.05, -0.35, 0.35, 1.05]):
            self.assertAlmostEqual(got, want, places=12)
        for got, want in zip(variants[0.5]["layer_centers_y_mm_bottom_to_top"], [-1.5, -0.5, 0.5, 1.5]):
            self.assertAlmostEqual(got, want, places=12)
        self.assertAlmostEqual(model["material"]["copper"]["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertEqual(model["material"]["gaps_and_air"]["conductivity_s_per_m"], 0.0)
        self.assertEqual(model["material"]["gaps_and_air"]["relative_permeability"], 1.0)
        circuits = model["circuits"]
        self.assertEqual(circuits["names_bottom_to_top"], ["L1", "L2", "L3", "L4"])
        self.assertEqual(circuits["sign_patterns_bottom_to_top"], {"block": [1, 1, -1, -1], "interleaved": [1, -1, 1, -1]})
        self.assertAlmostEqual(circuits["r_dc_layer_ohm"], 0.003448, places=15)
        self.assertAlmostEqual(circuits["r_dc_total_series_equiv_ohm"], 0.013792, places=15)
        self.assertAlmostEqual(circuits["p_dc_total_w"], 0.001724, places=15)
        self.assertIn("Z_eq,total", circuits["complex_vi_definition"])
        ss = model["solver_settings"]
        self.assertEqual((ss["precision"], ss["min_angle_deg"], ss["acsolver"]), (1e-9, 30.0, 0))
        self.assertEqual(ss["frequency_khz"], 100.0)
        grid = meta["grid"]
        plan_ids = [p["case_id"] for p in self.plan]
        self.assertEqual(grid["planned_case_ids"], plan_ids)
        self.assertEqual(grid["required_case_ids"], plan_ids[:6])
        self.assertEqual(grid["optional_case_ids"], plan_ids[6:])
        self.assertEqual(grid["required_gaps_mm"], [0.1, 0.2, 0.5])
        self.assertEqual(grid["optional_gaps_mm"], [0.8])
        self.assertEqual(grid["mesh_copper_mm_fixed"], 0.02)
        self.assertEqual(grid["mesh_air_mm_fixed"], 0.25)
        self.assertEqual(grid["executed_case_ids"], plan_ids)
        self.assertEqual(grid["skipped_cases"], [])
        self.assertFalse(grid["reduced_due_to_time_budget"])
        self.assertIn("full requested 8-case plan executed", grid["selection"])
        # top-level Dowell references re-derived directly with the engine (gap-independent)
        self.assertEqual(set(meta["dowell_1d_reference"]), {"block@100khz", "interleaved@100khz"})
        self.assertIn("no d_gap dependence", meta["dowell_gap_independence_note"])
        self.assertIn("zero-thickness", meta["dowell_gap_independence_note"])
        for key, ref in meta["dowell_1d_reference"].items():
            topo, rest = key.split("@")
            f_khz = float(rest.replace("khz", ""))
            signs = gap017.SIGN_PATTERNS[topo]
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
        base = self.cfg.base
        for c in self.cases:
            cid = c["case_id"]
            p = self.plan_by_id[cid]
            self.assertTrue(c["solved"], cid)
            self.assertIsNone(c["error"], cid)
            self.assertEqual(c["topology"], p["topology"], cid)
            self.assertEqual(c["role"], p["role"], cid)
            self.assertEqual(c["required"], p["required"], cid)
            self.assertEqual(c["layer_gap_mm"], p["gap_mm"], cid)
            self.assertEqual(c["is_overlap_anchor"], p["is_overlap_anchor"], cid)
            self.assertAlmostEqual(c["frequency_hz"], c["frequency_khz"] * 1e3, places=9)
            self.assertEqual(c["frequency_khz"], 100.0)
            self.assertAlmostEqual(c["mesh_copper_mm"], 0.02, places=12)
            self.assertAlmostEqual(c["mesh_air_mm"], 0.25, places=12)
            cfg_case = gap017.cfg_for_entry(self.cfg, p)
            self.assertAlmostEqual(c["stack_height_mm"], 4 * 0.5 + 3 * float(c["layer_gap_mm"]), places=12)
            centers = gap017.layer_centers_mm(cfg_case)
            for got, want in zip(c["layer_centers_mm"], centers):
                self.assertAlmostEqual(got, want, places=12)
            nodes, elems = c["mesh"]["nodes"], c["mesh"]["elements"]
            self.assertIsInstance(nodes, int)
            self.assertIsInstance(elems, int)
            self.assertGreater(nodes, 10000, cid)
            self.assertGreater(elems, nodes, cid)
            delta = skin_depth(c["frequency_hz"], base.rho_ohm_m, base.mu_r)
            self.assertAlmostEqual(c["skin_depth_m"], delta, places=15, msg=cid)
            self.assertAlmostEqual(c["penetration_ratio_delta"], base.thickness_m / delta, places=12, msg=cid)
            signs = gap017.SIGN_PATTERNS[c["topology"]]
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
                self.assertAlmostEqual(lay["y_center_mm"], centers[k], places=12, msg=cid)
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
            # per-case check block re-derived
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
            # compact Dowell block re-derived (gap-independent base reference)
            dow = c["dowell_1d"]
            direct = gap017.dowell_reference(base, c["topology"], c["frequency_hz"])
            self.assertAlmostEqual(dow["f_r_total"], direct["f_r_total"], places=12, msg=cid)
            self.assertAlmostEqual(dow["total_p_dc_w"], t["p_dc_w"], places=15, msg=cid)
            for k in range(4):
                self.assertAlmostEqual(dow["per_layer_f_r"][k], direct["layers"][k]["f_r"], places=12, msg=cid)
            for tt in ("setup", "solve", "total"):
                self.assertTrue(math.isfinite(c["timings_s"][tt]) and c["timings_s"][tt] > 0, cid)
            self.assertEqual(len(c["raw_files"]), 2, cid)

    def test_summary_equals_rederived_summary_and_gap_trends(self):
        d = self.data
        stored = d["summary"]
        rebuilt = gap017.summarize_gap_sweep(
            self.cases,
            self.plan,
            self.cfg,
            raw_cleanup=stored["raw_cleanup"],
            limitations=stored["limitations"],
            overlap_reproducibility=stored["overlap_reproducibility"],
        )
        self.assertEqual(rebuilt, stored)
        # counts / checks
        self.assertEqual(stored["cases_recorded"], 8)
        self.assertEqual(stored["cases_solved"], 8)
        self.assertEqual(stored["cases_passed_checks"], 8)
        self.assertEqual(stored["required_gaps_mm"], [0.1, 0.2, 0.5])
        self.assertEqual(stored["optional_gaps_mm"], [0.8])
        self.assertEqual(stored["gaps_recorded_mm"], [0.1, 0.2, 0.5, 0.8])
        self.assertEqual(stored["required_gaps_solved_mm"], [0.1, 0.2, 0.5])
        self.assertTrue(stored["required_gaps_complete"])
        self.assertEqual(stored["required_cases_missing"], [])
        self.assertEqual(len(stored["optional_cases_solved"]), 2)
        self.assertEqual(stored["optional_cases_not_solved"], [])
        chk = stored["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertTrue(chk["all_per_layer_loss_positive"])
        self.assertTrue(chk["all_per_layer_f_r_ge_one"])
        self.assertLessEqual(chk["max_current_residual_rel"], scan.KCL_LIMIT)
        self.assertLessEqual(chk["max_net_ampturn_residual_rel"], scan.KCL_LIMIT)
        self.assertLessEqual(chk["max_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertLessEqual(chk["max_net_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertLessEqual(chk["max_power_identity_total_rel"], scan.POWER_LIMIT)
        # per-gap rows and trends re-derived from case records
        for topo in ("block", "interleaved"):
            info = stored["by_topology"][topo]
            rows = info["rows"]
            self.assertEqual([r["gap_mm"] for r in rows], [0.1, 0.2, 0.5, 0.8])
            for r in rows:
                c = self.by_id[r["case_id"]]
                self.assertEqual(c["topology"], topo)
                self.assertEqual(r["gap_mm"], c["layer_gap_mm"])
                self.assertEqual(r["nodes"], c["mesh"]["nodes"])
                self.assertEqual(r["elements"], c["mesh"]["elements"])
                self.assertAlmostEqual(r["f_r_total"], c["totals"]["f_r_total"], places=12)
                self.assertAlmostEqual(r["r_ac_total_ohm"], c["totals"]["r_ac_total_series_equiv_ohm"], places=12)
                self.assertAlmostEqual(r["p_total_w"], c["totals"]["p_total_block_loss_w"], places=12)
                self.assertEqual(r["per_layer_f_r"], [l["f_r_from_loss"] for l in c["layers"]])
                self.assertEqual(r["dowell_f_r_total"], 7.100829831783679 if topo == "block" else 2.3553389420275654)
                self.assertTrue(r["femm_below_dowell"])
                self.assertTrue(r["checks_passed"])
            tr = info["gap_trend"]
            self.assertEqual(tr["direction"], "decreases_with_larger_gap")
            self.assertTrue(tr["monotonic_nonincreasing"])
            self.assertFalse(tr["monotonic_nondecreasing"])
            f_first, f_last = rows[0]["f_r_total"], rows[-1]["f_r_total"]
            self.assertAlmostEqual(tr["signed_rel_change_max_vs_min"], (f_last - f_first) / f_first, places=12)
            self.assertLess(tr["signed_rel_change_max_vs_min"], 0.0)
            self.assertEqual(len(tr["adjacent_steps"]), 3)
            for st, a, b in zip(tr["adjacent_steps"], rows, rows[1:]):
                self.assertEqual((st["from_gap_mm"], st["to_gap_mm"]), (a["gap_mm"], b["gap_mm"]))
                self.assertAlmostEqual(st["signed_rel_change_f_r"], (b["f_r_total"] - a["f_r_total"]) / a["f_r_total"], places=12)
            rel = {x["gap_mm"]: x["signed_rel_change_vs_anchor"] for x in tr["relative_to_anchor"]}
            anchor_fr = rows[1]["f_r_total"]
            self.assertEqual(rel[0.2], 0.0)
            self.assertAlmostEqual(rel[0.1], (rows[0]["f_r_total"] - anchor_fr) / anchor_fr, places=12)
            self.assertAlmostEqual(rel[0.5], (rows[2]["f_r_total"] - anchor_fr) / anchor_fr, places=12)
            self.assertAlmostEqual(rel[0.8], (rows[3]["f_r_total"] - anchor_fr) / anchor_fr, places=12)
            self.assertEqual(len(tr["per_layer_signed_rel_change_max_vs_min"]), 4)
            # block loses more than interleaved between min and max gap
            if topo == "block":
                block_delta = tr["signed_rel_change_max_vs_min"]
            else:
                inter_delta = tr["signed_rel_change_max_vs_min"]
        self.assertLess(block_delta, inter_delta)  # block decreases more (more negative) than interleaved
        # topology comparison rows
        rows = stored["topology_comparison_by_gap"]
        self.assertEqual([r["gap_mm"] for r in rows], [0.1, 0.2, 0.5, 0.8])
        for r in rows:
            b = next(x for x in stored["by_topology"]["block"]["rows"] if x["gap_mm"] == r["gap_mm"])
            i = next(x for x in stored["by_topology"]["interleaved"]["rows"] if x["gap_mm"] == r["gap_mm"])
            self.assertAlmostEqual(r["ratio_interleaved_over_block"], i["f_r_total"] / b["f_r_total"], places=12)
            self.assertAlmostEqual(r["interleaved_reduction_pct"], (1.0 - i["f_r_total"] / b["f_r_total"]) * 100.0, places=12)
            self.assertTrue(r["interleaved_lower_loss"])
            self.assertAlmostEqual(r["dowell_reduction_pct"], (1.0 - 2.3553389420275654 / 7.100829831783679) * 100.0, places=9)
        tc = stored["topology_gap_trend"]
        self.assertTrue(tc["available"])
        self.assertTrue(tc["femm_interleaved_lower_all_gaps"])
        self.assertEqual(tc["femm_reduction_direction"], "reduction_decreases_with_larger_gap")
        self.assertTrue(tc["femm_reduction_smaller_than_dowell_all_gaps"])
        self.assertGreater(tc["femm_reduction_pct_max_gap"], 0.0)
        self.assertLess(tc["femm_reduction_pct_max_gap"], tc["femm_reduction_pct_min_gap"])
        # Dowell closed window
        dw = stored["dowell_closed_window"]
        self.assertTrue(dw["gap_independent"])
        self.assertEqual(dw["max_abs_diff_across_configured_gaps"], {"block": 0.0, "interleaved": 0.0})
        self.assertEqual(dw["dowell_callable_fields"]["has_gap_or_pitch_parameter"], False)
        self.assertAlmostEqual(dw["by_topology"]["block"]["dowell_f_r_total"], 7.100829831783679, places=9)
        self.assertAlmostEqual(dw["by_topology"]["interleaved"]["dowell_f_r_total"], 2.3553389420275654, places=9)
        self.assertTrue(dw["femm_below_dowell_all_recorded"])
        for topo in ("block", "interleaved"):
            self.assertEqual([r["gap_mm"] for r in dw["femm_vs_dowell_by_topology"][topo]], [0.1, 0.2, 0.5, 0.8])
        obs = stored["interpretation"]["observed"]
        self.assertTrue(obs["gap_direction_agrees_between_topologies"])
        self.assertTrue(obs["dowell_gap_independent"])
        self.assertTrue(obs["femm_interleaved_lower_all_gaps"])
        self.assertEqual(obs["optional_cases_solved"], [p["case_id"] for p in self.plan if not p["required"]])
        self.assertIn("hypothesis_not_independently_verified", stored["interpretation"])
        self.assertIn("boundary", stored["interpretation"])
        # classification re-derived from stored evidence
        ov = d["metadata"]["overlap_reproducibility"]
        extra = {
            "required_cases_recorded": {p["case_id"] for p in self.plan if p["required"]} <= set(self.by_id),
            "required_gaps_complete": stored["required_gaps_complete"],
            "raw_manifest_complete": d["raw_cleanup"]["manifest_complete"],
            "raw_cleanup_completed": d["raw_cleanup"]["completed"],
            "dowell_gap_independent": dw["gap_independent"],
            "v015_overlap_reproduced": ov["v015"]["within_tolerance"],
            "v016_overlap_reproduced": ov["v016"]["within_tolerance"],
            "v015_artifact_unchanged": ov["v015"]["unchanged"],
            "v016_artifact_unchanged": ov["v016"]["unchanged"],
        }
        self.assertTrue(all(extra.values()), extra)
        self.assertEqual(gap017.classify_status(self.cases, self.plan, extra_checks=extra), d["status"])

    def test_overlap_reproduction_rebuilt_from_reference_artifacts(self):
        d = self.data
        ov = d["metadata"]["overlap_reproducibility"]
        v015_data = json.loads(V015_JSON.read_text(encoding="utf-8"))
        v016_data = json.loads(V016_JSON.read_text(encoding="utf-8"))
        rebuilt = gap017.build_overlap_reproducibility(
            v015_data,
            v016_data,
            self.cases,
            v015_sha_before=ov["v015"]["sha256_before"],
            v015_sha_after=ov["v015"]["sha256_after"],
            v016_sha_before=ov["v016"]["sha256_before"],
            v016_sha_after=ov["v016"]["sha256_after"],
            tolerance_rel=ov["tolerance_rel"],
        )
        self.assertEqual(rebuilt, ov)
        self.assertEqual(d["summary"]["overlap_reproducibility"], ov)
        self.assertTrue(ov["available"])
        self.assertTrue(ov["all_within_tolerance"])
        self.assertTrue(ov["all_unchanged"])
        self.assertTrue(ov["all_nodes_elements_equal"])
        self.assertEqual(ov["max_abs_rel_diff"], 0.0)
        self.assertEqual(ov["tolerance_rel"], 1e-3)
        self.assertEqual(ov["v015"]["reference_gap_mm"], 0.2)
        self.assertEqual(ov["v016"]["reference_gap_mm"], 0.2)
        self.assertTrue(ov["v015"]["gap_matches_0p2"] and ov["v016"]["gap_matches_0p2"])
        self.assertEqual(ov["v015"]["overlap_count"], 2)
        self.assertEqual(ov["v016"]["overlap_count"], 2)
        v015_by_id = {c["case_id"]: c for c in v015_data["cases"]}
        v016_by_id = {c["case_id"]: c for c in v016_data["cases"]}
        for key, ref_by_id in (("v015", v015_by_id), ("v016", v016_by_id)):
            for p in ov[key]["overlap_pairs"]:
                ref = ref_by_id[p["reference_case_id"]]
                c17 = self.by_id[p["v017_case_id"]]
                self.assertEqual(c17["layer_gap_mm"], 0.2)
                self.assertEqual(p["nodes_equal"], c17["mesh"]["nodes"] == ref["mesh"]["nodes"])
                self.assertEqual(p["elements_equal"], c17["mesh"]["elements"] == ref["mesh"]["elements"])
                self.assertAlmostEqual(p["v017_f_r_total"], c17["totals"]["f_r_total"], places=12)
                self.assertAlmostEqual(p["reference_f_r_total"], ref["totals"]["f_r_total"], places=12)
                self.assertEqual(p["rel_diff_f_r_total"], 0.0)
                self.assertEqual(p["rel_diff_r_ac_total"], 0.0)
                self.assertEqual(p["rel_diff_p_total"], 0.0)
                self.assertEqual(p["max_abs_per_layer_rel_diff_r_ac"], 0.0)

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
        self.assertEqual(raw["temp_root"], r"D:\Temp\19863\opencode\femm_ac_multilayer_gap_tmp")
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
        self.assertEqual(sraw["temp_dir_exists_after_cleanup"], False)
        self.assertNotIn("files", sraw)

    def test_markdown_matches_json(self):
        md = GAP_MD.read_text(encoding="utf-8")
        d = self.data
        s = d["summary"]
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("multilayer_gap_sweep_v017.json", md)
        self.assertIn("NOT_RELEASED", md)
        for c in self.cases:
            self.assertIn(c["case_id"], md)
            self.assertIn(f"{c['totals']['f_r_total']:.4f}", md)
        for topo in ("block", "interleaved"):
            tr = s["by_topology"][topo]["gap_trend"]
            self.assertIn(f"{tr['f_r_total_min_gap']:.6f}", md)
            self.assertIn(f"{tr['f_r_total_max_gap']:.6f}", md)
            self.assertIn(tr["direction"], md)
            self.assertIn(f"{tr['signed_rel_change_max_vs_min'] * 100:+.3f}%", md)
        for row in s["topology_comparison_by_gap"]:
            self.assertIn(f"{row['f_r_total_block']:.6f}", md)
            self.assertIn(f"{row['f_r_total_interleaved']:.6f}", md)
            self.assertIn(f"{row['interleaved_reduction_pct']:.2f}", md)
        dow = s["dowell_closed_window"]
        self.assertIn("gap_independent=True", md)
        self.assertIn("1-D 参考", md)
        self.assertIn(f"{dow['by_topology']['block']['dowell_f_r_total']:.6f}", md)
        self.assertIn(f"{dow['by_topology']['interleaved']['dowell_f_r_total']:.6f}", md)
        ov = d["metadata"]["overlap_reproducibility"]
        self.assertIn("V0.1.5", md)
        self.assertIn("V0.1.6", md)
        self.assertIn(ov["v015"]["sha256_before"], md)
        self.assertIn(ov["v016"]["sha256_before"], md)
        raw = d["raw_cleanup"]
        self.assertIn(str(raw["total_bytes"]), md)
        self.assertIn(f"{raw['file_count']} 个文件", md)
        self.assertIn(f"全部删除：`{raw['all_deleted']}`", md)
        self.assertIn(f"临时根目录已删除：`{raw['temp_root_removed']}`", md)
        self.assertIn(f"目录已不存在：`{not raw['temp_dir_exists_after_cleanup']}`", md)
        self.assertIn("观测", md)
        self.assertIn("推断", md)
        for lim in s["limitations"]:
            self.assertIn(lim, md)
        for f in raw["files"]:
            self.assertIn(f["name"], md)
            self.assertIn(f["sha256"], md)
        # every markdown table has consistent column counts and a separator row
        block: list[str] = []
        blocks: list[list[str]] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 10)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


# ---------------------------------------------------------------------------
# Opt-in live FEMM test (default skip)
# ---------------------------------------------------------------------------


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_MULTILAYER_GAP") == "1",
    "set PMDOS_RUN_FEMM_AC_MULTILAYER_GAP=1 to run two real FEMM 4-layer AC gap cases",
)
class TestMultilayerGapLiveOptIn(unittest.TestCase):
    def test_real_femm_two_gap_cases_run_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = gap017.DEFAULT_TEMP_ROOT
        base.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        before = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        created: list[Path] = []
        try:
            cfg = gap017.GapSweepConfig()
            plan = gap017.plan_gap_cases(cfg)
            out = {}
            for gap in (0.2, 0.5):
                entry = next(p for p in plan if p["topology"] == "block" and abs(p["gap_mm"] - gap) < 1e-12)
                cfg_case = gap017.cfg_for_entry(cfg, entry)
                self.assertEqual(cfg_case.layer_gap_mm, gap)
                rec = gap017.simulate_multilayer_case(cfg_case, entry, run_dir)
                created.extend([run_dir / rec["raw_files"]["fem"], run_dir / rec["raw_files"]["ans"]])
                case = gap017.build_v017_case_record(entry, rec, cfg)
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
                self.assertEqual(case["layer_gap_mm"], gap)
                self.assertIn("z_equivalent_total_ohm", case["totals"])
                want_centers = {
                    0.2: [-1.05, -0.35, 0.35, 1.05],
                    0.5: [-1.5, -0.5, 0.5, 1.5],
                }[gap]
                for got, want in zip(case["layer_centers_mm"], want_centers):
                    self.assertAlmostEqual(got, want, places=12)
                out[gap] = case
            for p in created:
                self.assertTrue(p.exists() and p.stat().st_size > 1000, str(p))
            self.assertEqual(len(out), 2)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)
            if base.exists() and not any(base.iterdir()):
                base.rmdir()
        after = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        self.assertEqual(before, after)  # opt-in live test never touches artifacts/
        self.assertFalse(base.exists())


if __name__ == "__main__":
    unittest.main()
