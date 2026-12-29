"""Offline-first tests for the real-FEMM 2-D AC 1 MHz multi-level copper-mesh convergence study (V0.1.7).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_1mhz_mesh_v017.py`` (config/section
    validation, plan order and required vs supporting runs, run ids shared with V0.1.6,
    mesh scale relative to 1 MHz skin depth, 1-D deviation arithmetic, per-run gating
    checks, complex V/I -> R_ac/X record assembly, failed-run records, copper-mesh
    convergence analysis, air-mesh sensitivity pair analysis, V0.1.6 overlap /
    reproduction comparison, summary aggregation, three-state classification, markdown
    helpers);
  * read-only re-derivation of the delivered ``foil_1mhz_mesh_v017.json`` / ``.md``:
    3 sections (3 copper levels each for the thin foils + 4 for the 0.5 mm foil = 10
    required copper runs) + 2 optional thin-foil 0.25 mm air-mesh sensitivity runs,
    R_ac = Re(V/I), X = Im(V/I), complex V/I residual, block loss = 0.5*Re(V*I*),
    KCL/block-KCL/power/non-negativity/complex-V-I checks, 1-D symmetric-slab and
    Dowell m=1 references, per-section mesh-growth effectiveness and finest-two
    convergence <= 1 %, 0.5 vs 0.25 mm air-mesh sensitivity <= 1 %, exact V0.1.6
    overlap reproduction (6/6 runs: numbers, nodes, elements), raw cleanup manifest
    (size/SHA-256, deleted flags, temp root removed and absent), markdown consistency,
    and untouched V0.1.6/V0.1.3/V0.1.4 artifacts.
Opt-in live run:
  * set PMDOS_RUN_FEMM_AC_1MHZ_MESH=1 to execute the full real FEMM study in a
    dedicated temporary directory with write_artifacts=False (never touches artifacts/).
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.femm.ac_probe import FemmAcFoilSpec, ac_reference_factors  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_1mhz_mesh_v017"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_1mhz_mesh_v017.py")
assert _SPEC is not None and _SPEC.loader is not None
probe = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = probe
_SPEC.loader.exec_module(probe)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
OUT_JSON = ARTIFACT_DIR / "foil_1mhz_mesh_v017.json"
OUT_MD = ARTIFACT_DIR / "foil_1mhz_mesh_v017.md"
V016_JSON = ARTIFACT_DIR / "foil_1mhz_v016.json"
V016_MD = ARTIFACT_DIR / "foil_1mhz_v016.md"
V013_JSON = ARTIFACT_DIR / "ac_magnetics_probe.json"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 250 * 1024

V016_JSON_SHA = "a6820561ba81c6be0e486817b23bde4d996a2ecb1a7685e22d1e58896a541344"
V016_MD_SHA = "d2d4c5895f05876e2b226a2fdb79bc671a3b5617876b4e82c7bd7112a3e5b9bb"
V013_SHA = "17efe17738faa02c324b26a353447baf2c9e4740f8f8828d26f0d10383aa1f34"
V014_SHA = "ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703"


# ---------------------------------------------------------------------------
# Synthetic helpers (pure tests only; never presented as FEMM data)
# ---------------------------------------------------------------------------


def _pair(c: complex) -> dict:
    return {"re": float(c.real), "im": float(c.imag)}


def _synthetic_rec(
    entry: dict,
    spec: FemmAcFoilSpec,
    r_ac_ohm: float,
    *,
    x_ohm: float = 0.2,
    current: complex = 1.0 + 0j,
    block_current: complex | None = None,
    z_recorded: complex | None = None,
    p_block: float | None = None,
    nodes: int = 1234,
    elements: int = 2345,
    mesh_mm: float | None = None,
    air_mm: float | None = None,
    frequency_hz: float | None = None,
) -> dict:
    """Minimal simulate_ac_foil_case() result consumed by build_level_record."""
    freq = float(entry["frequency_hz"] if frequency_hz is None else frequency_hz)
    z = complex(r_ac_ohm, x_ohm)
    voltage = z * current
    p_expected = 0.5 * (voltage * current.conjugate()).real
    z_rec = z if z_recorded is None else z_recorded
    bcur = current if block_current is None else block_current
    p_blk = p_expected if p_block is None else p_block
    return {
        "frequency_hz": freq,
        "mesh_copper_mm": float(entry["mesh_copper_mm"] if mesh_mm is None else mesh_mm),
        "mesh_air_mm": float(entry["mesh_air_mm"] if air_mm is None else air_mm),
        "mesh": {"nodes": nodes, "elements": elements},
        "circuit": {
            "current": _pair(current),
            "voltage": _pair(voltage),
            "flux_linkage": _pair(0.1 * current),
        },
        "impedance": {"re_ohm": z_rec.real, "im_ohm": z_rec.imag, "magnitude_ohm": abs(z_rec), "phase_deg": 0.0},
        "losses": {
            "resistive_loss_block_integral_w": p_blk,
            "total_loss_block_integral_w": p_blk,
            "magnetic_energy_block_integral_j": 0.25,
            "total_current_block_integral": _pair(bcur),
            "copper_area_m2": spec.width_m * spec.thickness_m,
            "aj_block_integral": _pair(0.0j),
        },
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


def _fake_case(
    entry: dict,
    *,
    fr: float | None = None,
    r_ac_ohm: float | None = None,
    nodes: int = 1000,
    elements: int = 2000,
    solved: bool = True,
    passed: bool = True,
) -> dict:
    """Compact level record built through the real pure assembly path."""
    cfg = probe.StudyConfig()
    spec = probe.spec_for_run(cfg, entry)
    if not solved:
        return probe.failed_level_record(entry, "analyze", "simulated failure")
    r_dc = spec.r_dc_analytic_ohm
    if r_ac_ohm is None:
        r_ac_ohm = float((1.5 if fr is None else fr) * r_dc)
    rec = _synthetic_rec(entry, spec, r_ac_ohm, x_ohm=0.1, nodes=nodes, elements=elements)
    out = probe.build_level_record(entry, rec, spec)
    if not passed:
        out["checks"]["passed"] = False
    return out


_FAKE_BASE_FR = {"a_3p6x0p07": 1.52, "c_li2p56x0p08": 1.50, "b_10x0p5": 5.87}


def _all_fake_cases(plan: list[dict]) -> list[dict]:
    """Synthetic converging copper levels + 2 air-sensitivity runs (pure test fixture only)."""
    out = []
    for p in plan:
        base_fr = _FAKE_BASE_FR[p["section_id"]]
        # coarse meshes biased high; finer meshes approach base_fr (finest-two well inside 1 %)
        fr = base_fr * (1.0 + 0.004 * (float(p["mesh_copper_mm"]) / 0.010) ** 2)
        if p["series"] == "air_sensitivity":
            fr *= 0.9995
        spec = probe.spec_for_run(probe.StudyConfig(), p)
        scale = (0.010 / float(p["mesh_copper_mm"])) ** 2
        air_factor = 1.4 if float(p["mesh_air_mm"]) < 0.5 else 1.0
        nodes = int(1000 * scale * air_factor)
        elems = int(2000 * scale * air_factor)
        out.append(_fake_case(p, r_ac_ohm=fr * spec.r_dc_analytic_ohm, nodes=nodes, elements=elems))
    return out


def _meta_from_cases(cfg, cases):
    """Rebuild the per-section analysis metadata from cases exactly like the runner."""
    by_id = {c["run_id"]: c for c in cases}
    metas = []
    for section in cfg.sections:
        levels = [c for c in cases if c.get("section_id") == section.section_id and c.get("series") == "copper"]
        an = probe.analyze_copper_series(
            levels,
            threshold_rel=cfg.convergence_tol_rel,
            min_levels=cfg.min_levels,
            planned_levels=len(section.copper_levels),
        )
        finest = float(section.copper_levels[-1])
        base_id = probe.run_id_for(section.section_id, cfg.frequency_khz, finest, cfg.mesh_air_mm)
        air_items = []
        for air_mm in section.air_sensitivities:
            air_id = probe.run_id_for(section.section_id, cfg.frequency_khz, finest, float(air_mm))
            item = probe.analyze_air_pair(
                by_id.get(base_id),
                by_id.get(air_id),
                threshold_rel=cfg.air_mesh_tol_rel,
                section_id=section.section_id,
                copper_mesh_mm=finest,
            )
            item["baseline_run_id"] = base_id
            item["air_refined_run_id"] = air_id
            item["target_air_mesh_mm"] = float(air_mm)
            air_items.append(item)
        metas.append({"section_id": section.section_id, "copper_analysis": an, "air_sensitivity": air_items})
    return metas


def _extra_checks(summary: dict, overlap: dict) -> dict:
    extra = {
        "all_sections_converged": bool(summary["all_sections_converged"]),
        "all_sections_mesh_refinement_effective": bool(summary["all_sections_mesh_refinement_effective"]),
        "v016_overlap_reproduced": probe.overlap_gating_ok(overlap),
    }
    if summary["air_sensitivity"]["pairs_planned"] > 0 and summary["air_sensitivity"]["all_pairs_available"]:
        extra["air_sensitivity_within_tolerance"] = bool(summary["air_sensitivity"]["all_available_within_tolerance"])
    return extra


_FAKE_V016_OVERLAP_IDS = {
    "a_3p6x0p07_f1000khz_mc0p010mm",
    "a_3p6x0p07_f1000khz_mc0p006mm",
    "c_li2p56x0p08_f1000khz_mc0p010mm",
    "c_li2p56x0p08_f1000khz_mc0p006mm",
    "b_10x0p5_f1000khz_mc0p010mm",
    "b_10x0p5_f1000khz_mc0p008mm",
}


def _write_fake_v016(path: Path, cases: list[dict], *, overrides: dict | None = None, extra_cases: list[dict] | None = None) -> None:
    """Write a 6-case 1 MHz V0.1.6-like overlap fixture (same run-id set as foil_1mhz_v016.json)."""
    rows = []
    for c in cases:
        if c.get("series") != "copper" or c["run_id"] not in _FAKE_V016_OVERLAP_IDS:
            continue
        row = {
            "run_id": c["run_id"],
            "section_id": c["section_id"],
            "mesh_copper_mm": c["mesh_copper_mm"],
            "mesh_air_mm": c["mesh_air_mm"],
            "frequency_khz": 1000.0,
            "solved": True,
            "r_ac_ohm": c["r_ac_ohm"],
            "x_ohm": c["x_ohm"],
            "r_ac_over_r_dc": c["r_ac_over_r_dc"],
            "mesh": dict(c["mesh"]),
            "losses": {"resistive_loss_block_integral_w": c["losses"]["resistive_loss_block_integral_w"]},
        }
        if overrides and c["run_id"] in overrides:
            row.update(overrides[c["run_id"]])
        rows.append(row)
    if extra_cases:
        rows.extend(extra_cases)
    path.write_text(json.dumps({"status": "VERIFIED_LIVE_AC_1MHZ", "cases": rows}), encoding="utf-8")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _table_blocks(md: str) -> list[list[str]]:
    block: list[str] = []
    blocks: list[list[str]] = []
    for line in md.splitlines() + [""]:
        if line.startswith("|"):
            block.append(line)
        elif block:
            blocks.append(block)
            block = []
    return blocks


def _row_cells(row: str) -> list[str]:
    s = row.strip()
    assert s.startswith("|") and s.endswith("|"), row
    # protect escaped pipes before splitting
    return s[1:-1].replace("\\|", "\x00").split("|")


# ---------------------------------------------------------------------------
# Pure tests: config / plan / spec
# ---------------------------------------------------------------------------


class TestPlanAndConfig(unittest.TestCase):
    def test_default_config_sections_and_plan(self):
        cfg = probe.StudyConfig()
        self.assertEqual([s.section_id for s in cfg.sections], ["a_3p6x0p07", "c_li2p56x0p08", "b_10x0p5"])
        by_id = {s.section_id: s for s in cfg.sections}
        self.assertEqual((by_id["a_3p6x0p07"].width_mm, by_id["a_3p6x0p07"].thickness_mm), (3.6, 0.07))
        self.assertEqual((by_id["c_li2p56x0p08"].width_mm, by_id["c_li2p56x0p08"].thickness_mm), (2.56, 0.08))
        self.assertEqual((by_id["b_10x0p5"].width_mm, by_id["b_10x0p5"].thickness_mm), (10.0, 0.5))
        self.assertEqual(by_id["a_3p6x0p07"].copper_levels, (0.010, 0.008, 0.006))
        self.assertEqual(by_id["c_li2p56x0p08"].copper_levels, (0.010, 0.008, 0.006))
        self.assertEqual(by_id["b_10x0p5"].copper_levels, (0.015, 0.010, 0.008, 0.006))
        self.assertEqual(by_id["a_3p6x0p07"].air_sensitivities, (0.25,))
        self.assertEqual(by_id["c_li2p56x0p08"].air_sensitivities, (0.25,))
        self.assertEqual(by_id["b_10x0p5"].air_sensitivities, ())
        self.assertEqual(cfg.frequency_khz, 1000.0)
        self.assertEqual(cfg.mesh_air_mm, 0.5)
        self.assertEqual(cfg.depth_m, 1.0)
        self.assertEqual(cfg.current_peak_a, 1.0)
        self.assertEqual(cfg.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(cfg.temperature_c, 20.0)
        self.assertEqual((cfg.box_half_x_m, cfg.box_half_y_m), (15.0e-3, 10.0e-3))
        self.assertEqual(cfg.convergence_tol_rel, 0.01)
        self.assertEqual(cfg.air_mesh_tol_rel, 0.01)
        self.assertEqual(cfg.min_levels, 3)
        self.assertEqual(cfg.time_budget_s, 240.0)

        plan = probe.plan_runs(cfg)
        self.assertEqual(len(plan), 12)
        self.assertEqual(len({p["run_id"] for p in plan}), 12)
        expected_ids = [
            "a_3p6x0p07_f1000khz_mc0p010mm",
            "a_3p6x0p07_f1000khz_mc0p008mm",
            "a_3p6x0p07_f1000khz_mc0p006mm",
            "c_li2p56x0p08_f1000khz_mc0p010mm",
            "c_li2p56x0p08_f1000khz_mc0p008mm",
            "c_li2p56x0p08_f1000khz_mc0p006mm",
            "b_10x0p5_f1000khz_mc0p015mm",
            "b_10x0p5_f1000khz_mc0p010mm",
            "b_10x0p5_f1000khz_mc0p008mm",
            "b_10x0p5_f1000khz_mc0p006mm",
            "a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm",
            "c_li2p56x0p08_f1000khz_mc0p006mm_ma0p250mm",
        ]
        self.assertEqual([p["run_id"] for p in plan], expected_ids)
        required = [p["run_id"] for p in plan if p["required"]]
        self.assertEqual(required, expected_ids[:10])
        self.assertEqual([p["run_id"] for p in plan if not p["required"]], expected_ids[10:])
        self.assertTrue(all(p["series"] == "copper" for p in plan[:10]))
        self.assertTrue(all(p["series"] == "air_sensitivity" for p in plan[10:]))
        self.assertTrue(all(not p["required"] for p in plan[10:]))
        # air-sensitivity runs sit at the finest copper mesh 0.006 mm and pair with the baseline copper run
        for p in plan[10:]:
            self.assertEqual(p["mesh_copper_mm"], 0.006)
            self.assertEqual(p["mesh_air_mm"], 0.25)
            self.assertEqual(p["level_label"], "fine")
            self.assertTrue(p["is_finest_copper"])
            self.assertEqual(p["paired_baseline_run_id"], p["run_id"].split("_ma")[0])
        for p in plan:
            self.assertEqual(p["frequency_khz"], 1000.0)
            self.assertEqual(p["frequency_hz"], 1_000_000.0)
            self.assertAlmostEqual(p["width_m"], p["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["thickness_m"], p["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["mesh_copper_m"], p["mesh_copper_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["mesh_air_m"], p["mesh_air_mm"] * 1e-3, places=15)
            self.assertEqual(probe._safe_tag(p["run_id"]), p["run_id"])
            self.assertAlmostEqual(p["skin_depth_m"] * 1e6, 66.08, places=2)
            self.assertAlmostEqual(p["elements_across_thickness"], p["thickness_mm"] / p["mesh_copper_mm"], places=12)
            self.assertAlmostEqual(p["mesh_over_skin_depth"], p["mesh_copper_m"] / p["skin_depth_m"], places=12)
            self.assertAlmostEqual(p["penetration_ratio_delta"], p["thickness_m"] / p["skin_depth_m"], places=12)
            self.assertLessEqual(p["mesh_over_skin_depth"], 0.23)
        # mesh growth in the planned order (coarse -> fine)
        for sec in ("a_3p6x0p07", "c_li2p56x0p08", "b_10x0p5"):
            levels = [p["mesh_copper_mm"] for p in plan if p["section_id"] == sec and p["series"] == "copper"]
            self.assertEqual(levels, sorted(levels, reverse=True))

        meta = cfg.to_metadata()
        self.assertEqual(len(meta["sections"]), 3)
        self.assertEqual(meta["frequency_khz"], 1000.0)
        self.assertEqual(meta["frequency_hz"], 1_000_000.0)
        self.assertEqual(meta["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6)
        self.assertEqual(meta["air_box_full_mm"], [30.0, 20.0])
        self.assertEqual(meta["depth_m"], 1.0)
        self.assertEqual(meta["convergence_tolerance_rel"], 0.01)
        self.assertEqual(meta["air_mesh_tolerance_rel"], 0.01)
        self.assertEqual(meta["min_levels"], 3)
        self.assertEqual(meta["time_budget_s"], 240.0)
        self.assertEqual(
            [s["copper_mesh_levels_mm"] for s in meta["sections"]],
            [[0.01, 0.008, 0.006], [0.01, 0.008, 0.006], [0.015, 0.01, 0.008, 0.006]],
        )
        self.assertEqual([s["air_mesh_sensitivity_mm"] for s in meta["sections"]], [[0.25], [0.25], []])

    def test_ids_and_labels(self):
        self.assertEqual(probe._num_tag(3.6), "3p6")
        self.assertEqual(probe._num_tag(0.07), "0p07")
        self.assertEqual(probe._num_tag(1000.0), "1000")
        self.assertEqual(probe.mesh_tag(0.006), "0p006")
        self.assertEqual(probe.mesh_tag(0.010), "0p010")
        self.assertEqual(probe.mesh_tag(0.25), "0p250")
        self.assertEqual(probe.mesh_tag(0.015), "0p015")
        # baseline run ids are byte-identical to the V0.1.6 convention (needed for overlap)
        self.assertEqual(probe.run_id_for("a_3p6x0p07", 1000.0, 0.006), "a_3p6x0p07_f1000khz_mc0p006mm")
        self.assertEqual(probe.run_id_for("b_10x0p5", 1000.0, 0.008, 0.5), "b_10x0p5_f1000khz_mc0p008mm")
        self.assertEqual(
            probe.run_id_for("a_3p6x0p07", 1000.0, 0.006, 0.25),
            "a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm",
        )
        self.assertEqual(probe.level_label(0, 3), "coarse")
        self.assertEqual(probe.level_label(1, 3), "mid")
        self.assertEqual(probe.level_label(2, 3), "fine")
        self.assertEqual(probe.level_label(0, 4), "coarse")
        self.assertEqual(probe.level_label(1, 4), "mid1")
        self.assertEqual(probe.level_label(2, 4), "mid2")
        self.assertEqual(probe.level_label(3, 4), "fine")
        for bad in ((-1, 3), (3, 3), (0, 2), (1.0, 3)):
            with self.assertRaises(ValueError):
                probe.level_label(*bad)

    def test_config_and_section_validation(self):
        good = probe.MeshSection("x_1x2", 1.0, 2.0, "role", (0.05, 0.03, 0.02), (0.25,))
        self.assertEqual(good.copper_levels, (0.05, 0.03, 0.02))
        self.assertEqual(good.air_sensitivities, (0.25,))
        bad_sections = [
            {"section_id": "bad id", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.03, 0.02, 0.01)},
            {"section_id": "x", "width_mm": 0.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.03, 0.02, 0.01)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": -1.0, "role": "", "copper_mesh_levels_mm": (0.03, 0.02, 0.01)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.02, 0.01)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.02, 0.02, 0.01)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.01, 0.02, 0.03)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.05, "role": "", "copper_mesh_levels_mm": (0.06, 0.02, 0.01)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.03, 0.02, 0.0)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.03, 0.02, 0.01), "air_mesh_sensitivity_mm": (0.0,)},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "copper_mesh_levels_mm": (0.03, 0.02, 0.01), "air_mesh_sensitivity_mm": (0.25, 0.25)},
        ]
        for kwargs in bad_sections:
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                probe.MeshSection(**kwargs)

        bad_cfg_kwargs = [
            {"sections": ()},
            {"sections": ("not a section", good)},
            {"sections": (good, good)},
            {"frequency_khz": 400.0},
            {"frequency_khz": 0.0},
            {"mesh_air_mm": 0.25},
            {"mesh_air_mm": 0.0},
            {"box_half_x_m": 0.55e-3},  # < 0.1 mm clearance for w = 1 mm
            {"box_half_y_m": 0.3e-3},  # < 0.1 mm clearance for the thickest default foil t = 0.5 mm
            {"temperature_c": 80.0},
            {"rho_ohm_m": -1.0},
            {"mu_r": 0.0},
            {"convergence_tol_rel": 0.0},
            {"convergence_tol_rel": 1.0},
            {"convergence_tol_rel": float("nan")},
            {"air_mesh_tol_rel": 0.0},
            {"min_levels": 2},
            {"min_levels": 4},  # just 3 copper levels in the two thin-foil sections
            {"time_budget_s": 0.0},
            {"time_budget_s": float("inf")},
            {"min_angle_deg": 40.0},
            {"acsolver": 2},
            {"precision": 1.0},
            {"circuit_name": "bad name"},
            # air sensitivity must be finer than the 0.5 mm baseline
            {"sections": (probe.MeshSection("x", 1.0, 0.1, "", (0.03, 0.02, 0.01), (0.5,)),)},
            {"sections": (probe.MeshSection("x", 1.0, 0.1, "", (0.03, 0.02, 0.01), (0.6,)),)},
        ]
        for kwargs in bad_cfg_kwargs:
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                probe.StudyConfig(**kwargs)
        self.assertIsNone(probe.StudyConfig(time_budget_s=None).time_budget_s)
        ok_custom = probe.StudyConfig(sections=(good,))
        self.assertEqual(len(probe.plan_runs(ok_custom)), 4)  # 3 copper + 1 air sensitivity

    def test_spec_for_run_matches_probe_api(self):
        cfg = probe.StudyConfig()
        for entry in probe.plan_runs(cfg):
            spec = probe.spec_for_run(cfg, entry)
            self.assertIsInstance(spec, FemmAcFoilSpec)
            self.assertAlmostEqual(spec.width_m, entry["width_m"])
            self.assertAlmostEqual(spec.thickness_m, entry["thickness_m"])
            self.assertAlmostEqual(spec.mesh_copper_m, entry["mesh_copper_mm"] * 1e-3)
            self.assertAlmostEqual(spec.mesh_copper_coarse_m, entry["mesh_copper_mm"] * 1e-3)
            self.assertAlmostEqual(spec.mesh_air_m, entry["mesh_air_mm"] * 1e-3)
            self.assertAlmostEqual(spec.depth_m, 1.0)
            self.assertAlmostEqual(spec.box_half_x_m, 15.0e-3)
            self.assertAlmostEqual(spec.box_half_y_m, 10.0e-3)
            self.assertAlmostEqual(spec.rho_ohm_m, 1.724e-8)
            self.assertAlmostEqual(spec.sigma_ms_per_m, 1.0 / 1.724e-8 / 1e6, places=9)
            self.assertEqual(spec.current_peak_a, 1.0)
            self.assertEqual(spec.mu_r, 1.0)
            self.assertEqual(spec.ac_frequencies_hz, (1_000_000.0,))
            self.assertEqual(spec.precision, 1e-9)
            self.assertEqual(spec.min_angle_deg, 30.0)
            self.assertEqual(spec.acsolver, 0)
            self.assertEqual(spec.circuit_name, "foil")
            expected_rdc = 1.724e-8 * 1.0 / (spec.width_m * spec.thickness_m)
            self.assertAlmostEqual(spec.r_dc_analytic_ohm, expected_rdc, places=15)
        plan = probe.plan_runs(cfg)
        spec_a = probe.spec_for_run(cfg, plan[0])
        self.assertAlmostEqual(spec_a.r_dc_analytic_ohm, 1.724e-8 / (3.6e-3 * 0.07e-3), places=12)
        self.assertAlmostEqual(spec_a.r_dc_analytic_ohm, 0.06841269841269841, places=12)
        air_entry = plan[-1]
        spec_air = probe.spec_for_run(cfg, air_entry)
        self.assertAlmostEqual(spec_air.mesh_air_m, 0.25e-3)
        self.assertAlmostEqual(spec_air.mesh_copper_m, 0.006e-3)


# ---------------------------------------------------------------------------
# Pure tests: checks, record assembly, convergence, air, overlap, summary, status
# ---------------------------------------------------------------------------


class TestPureRecordsAndChecks(unittest.TestCase):
    def test_one_d_deviations(self):
        ref = ac_reference_factors(FemmAcFoilSpec(), 1.0e6)
        self.assertAlmostEqual(ref["f_r_symmetric_slab"], 3.7880, places=4)
        dev = probe.one_d_deviations(5.8656, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
        self.assertAlmostEqual(
            dev["rel_diff_vs_symmetric_slab"],
            (5.8656 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"],
            places=12,
        )
        self.assertAlmostEqual(
            dev["rel_diff_vs_dowell_m1"],
            (5.8656 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"],
            places=12,
        )
        self.assertTrue(dev["between_1d_brackets"])
        outside = probe.one_d_deviations(1.5, 1.0070, 1.1068)
        self.assertFalse(outside["between_1d_brackets"])
        self.assertGreater(outside["rel_diff_vs_symmetric_slab"], 0.0)
        self.assertGreater(outside["rel_diff_vs_dowell_m1"], 0.0)
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                probe.one_d_deviations(bad, 1.0, 1.1)
            with self.assertRaises(ValueError):
                probe.one_d_deviations(1.0, bad, 1.1)
            with self.assertRaises(ValueError):
                probe.one_d_deviations(1.0, 1.0, bad)

    def test_evaluate_run_checks_pass_and_fail(self):
        base = dict(
            r_ac_ohm=0.02,
            r_dc_ohm=0.003448,
            x_ohm=1.9,
            kcl_current_residual_rel=0.0,
            kcl_block_current_residual_rel=1e-11,
            power_identity_rel=1e-10,
            vi_consistency_rel=0.0,
            block_resistive_loss_w=0.01,
            expected_power_w=0.01,
        )
        ok = probe.evaluate_run_checks(**base)
        self.assertTrue(ok["passed"])
        for key in (
            "finite_positive",
            "loss_nonnegative",
            "r_ac_ge_r_dc",
            "kcl_current_ok",
            "kcl_block_current_ok",
            "power_identity_ok",
            "complex_vi_consistency_ok",
        ):
            self.assertTrue(ok[key], key)
        fail_cases = [
            ("finite_positive", {"r_ac_ohm": float("nan")}),
            ("finite_positive", {"r_ac_ohm": 0.0}),
            ("finite_positive", {"r_dc_ohm": -1.0}),
            ("loss_nonnegative", {"block_resistive_loss_w": -1e-6}),
            ("loss_nonnegative", {"expected_power_w": -1e-6}),
            ("r_ac_ge_r_dc", {"r_ac_ohm": 0.002}),
            ("kcl_current_ok", {"kcl_current_residual_rel": 1e-4}),
            ("kcl_block_current_ok", {"kcl_block_current_residual_rel": 1e-4}),
            ("power_identity_ok", {"power_identity_rel": 1e-4}),
            ("complex_vi_consistency_ok", {"vi_consistency_rel": 1e-6}),
        ]
        for flag, override in fail_cases:
            out = probe.evaluate_run_checks(**dict(base, **override))
            self.assertFalse(out[flag], (flag, override))
            self.assertFalse(out["passed"], (flag, override))

    def test_build_level_record_from_synthetic_result(self):
        cfg = probe.StudyConfig()
        plan = probe.plan_runs(cfg)
        entry = next(p for p in plan if p["run_id"] == "b_10x0p5_f1000khz_mc0p008mm")
        spec = probe.spec_for_run(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        r_ac = 1.5 * r_dc
        current = 1.0 + 0j
        x = 0.31
        z = complex(r_ac, x)
        rec = _synthetic_rec(entry, spec, r_ac, x_ohm=x, current=current, block_current=current * (1 + 1e-12))
        lv = probe.build_level_record(entry, rec, spec)

        self.assertEqual(lv["run_id"], entry["run_id"])
        self.assertEqual(lv["section_id"], "b_10x0p5")
        self.assertEqual(lv["series"], "copper")
        self.assertTrue(lv["required"])
        self.assertEqual(lv["level_label"], "mid2")
        self.assertEqual(lv["copper_level_index"], 2)
        self.assertEqual(lv["copper_levels_total"], 4)
        self.assertFalse(lv["is_finest_copper"])
        self.assertIsNone(lv["paired_baseline_run_id"])
        self.assertTrue(lv["solved"])
        self.assertEqual(lv["mesh_copper_mm"], 0.008)
        self.assertEqual(lv["mesh_air_mm"], 0.5)
        self.assertEqual(lv["mesh"], {"nodes": 1234, "elements": 2345})
        self.assertAlmostEqual(lv["r_dc_ohm"], r_dc, places=15)
        self.assertAlmostEqual(lv["r_ac_ohm"], r_ac, places=12)
        self.assertAlmostEqual(lv["x_ohm"], x, places=12)
        self.assertAlmostEqual(lv["r_ac_over_r_dc"], 1.5, places=12)
        self.assertAlmostEqual(lv["elements_across_thickness"], 0.5 / 0.008, places=12)
        self.assertAlmostEqual(lv["air_mesh_over_skin_depth"], 0.5e-3 / lv["skin_depth_m"], places=12)
        self.assertAlmostEqual(lv["mesh_over_skin_depth"], 0.008e-3 / lv["skin_depth_m"], places=12)
        self.assertAlmostEqual(lv["circuit"]["current"]["re"], 1.0, places=15)
        self.assertAlmostEqual(lv["circuit"]["current"]["im"], 0.0, places=15)
        v_rec = complex(lv["circuit"]["voltage"]["re"], lv["circuit"]["voltage"]["im"])
        i_rec = complex(lv["circuit"]["current"]["re"], lv["circuit"]["current"]["im"])
        self.assertAlmostEqual((v_rec / i_rec).real, lv["r_ac_ohm"], places=12)
        self.assertAlmostEqual((v_rec / i_rec).imag, lv["x_ohm"], places=12)
        self.assertAlmostEqual(lv["impedance"]["magnitude_ohm"], abs(z), places=12)
        self.assertAlmostEqual(lv["impedance"]["equivalent_inductance_from_X_h"], x / (2 * math.pi * 1.0e6), places=12)
        self.assertAlmostEqual(lv["impedance"]["equivalent_inductance_from_flux_h"], 0.1, places=12)
        self.assertAlmostEqual(lv["losses"]["expected_power_from_circuit_w"], 0.5 * r_ac, places=15)
        self.assertAlmostEqual(lv["losses"]["resistive_loss_block_integral_w"], 0.5 * r_ac, places=15)

        ref = ac_reference_factors(spec, 1.0e6)
        od = lv["one_d"]
        self.assertAlmostEqual(od["skin_depth_m"], ref["skin_depth_m"], places=15)
        self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["f_r_symmetric_slab_layer_solver"], ref["f_r_symmetric_slab_layer_solver"], places=12)
        self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (1.5 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], (1.5 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)

        chk = lv["checks"]
        self.assertTrue(chk["passed"])
        for flag in (
            "finite_positive",
            "loss_nonnegative",
            "r_ac_ge_r_dc",
            "kcl_current_ok",
            "kcl_block_current_ok",
            "power_identity_ok",
            "complex_vi_consistency_ok",
        ):
            self.assertTrue(chk[flag], flag)
        for key in ("setup", "solve", "total"):
            self.assertEqual(lv["timings_s"][key], {"setup": 0.01, "solve": 0.02, "total": 0.03}[key])
        self.assertEqual(lv["raw_files"], [])
        self.assertIsNone(lv["error"])

        # air-sensitivity entry keeps the 0.25 mm air mesh and points to its baseline copper run
        air_entry = next(p for p in plan if p["run_id"] == "a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm")
        air_spec = probe.spec_for_run(cfg, air_entry)
        air_rec = _synthetic_rec(air_entry, air_spec, 1.5 * air_spec.r_dc_analytic_ohm, x_ohm=0.3)
        lv_air = probe.build_level_record(air_entry, air_rec, air_spec)
        self.assertEqual(lv_air["series"], "air_sensitivity")
        self.assertFalse(lv_air["required"])
        self.assertEqual(lv_air["mesh_air_mm"], 0.25)
        self.assertEqual(lv_air["mesh_copper_mm"], 0.006)
        self.assertEqual(lv_air["level_label"], "fine")
        self.assertTrue(lv_air["is_finest_copper"])
        self.assertEqual(lv_air["paired_baseline_run_id"], "a_3p6x0p07_f1000khz_mc0p006mm")

        # non-real current phasor: R_ac still equals Re(V/I), but KCL vs real 1 A peak fails
        current_c = complex(0.6, 0.8)
        lv_c = probe.build_level_record(
            entry, _synthetic_rec(entry, spec, r_ac, x_ohm=x, current=current_c, block_current=current_c), spec
        )
        self.assertAlmostEqual(lv_c["circuit"]["current"]["re"], 0.6, places=15)
        self.assertAlmostEqual(lv_c["circuit"]["current"]["im"], 0.8, places=15)
        self.assertAlmostEqual(lv_c["r_ac_ohm"], r_ac, places=12)
        self.assertAlmostEqual(lv_c["x_ohm"], x, places=12)
        self.assertFalse(lv_c["checks"]["kcl_current_ok"])
        self.assertFalse(lv_c["checks"]["passed"])
        self.assertAlmostEqual(lv_c["checks"]["complex_vi_consistency_rel"], 0.0, places=12)

    def test_build_level_record_failure_modes_and_validation(self):
        cfg = probe.StudyConfig()
        plan = probe.plan_runs(cfg)
        entry = next(p for p in plan if p["run_id"] == "a_3p6x0p07_f1000khz_mc0p006mm")
        spec = probe.spec_for_run(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        r_ac = 1.5 * r_dc
        base = _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, current=0.6 + 0.8j)
        # complex V-I mismatch: V/I gives r_ac+j*3.2, recorded Z differs
        bad_vi = probe.build_level_record(
            entry,
            _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, current=0.6 + 0.8j, z_recorded=complex(r_ac, 3.0)),
            spec,
        )
        self.assertGreater(bad_vi["checks"]["complex_vi_consistency_rel"], 1e-3)
        self.assertFalse(bad_vi["checks"]["complex_vi_consistency_ok"])
        self.assertFalse(bad_vi["checks"]["passed"])
        # block current mismatch
        bad_kcl = probe.build_level_record(
            entry, _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, block_current=1.2 + 0j), spec
        )
        self.assertFalse(bad_kcl["checks"]["kcl_block_current_ok"])
        self.assertFalse(bad_kcl["checks"]["passed"])
        # power identity mismatch
        p_ok = 0.5 * r_ac
        bad_p = probe.build_level_record(entry, _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, p_block=1.5 * p_ok), spec)
        self.assertFalse(bad_p["checks"]["power_identity_ok"])
        self.assertFalse(bad_p["checks"]["passed"])
        # negative loss
        bad_neg = probe.build_level_record(entry, _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, p_block=-p_ok), spec)
        self.assertFalse(bad_neg["checks"]["loss_nonnegative"])
        self.assertFalse(bad_neg["checks"]["passed"])
        # R_ac below R_dc
        low = probe.build_level_record(entry, _synthetic_rec(entry, spec, 0.5 * r_dc, x_ohm=3.2), spec)
        self.assertFalse(low["checks"]["r_ac_ge_r_dc"])
        self.assertFalse(low["checks"]["passed"])
        # mesh (copper and air) and frequency mismatches are rejected, never silently relabelled
        with self.assertRaises(ValueError):
            probe.build_level_record(entry, _synthetic_rec(entry, spec, r_ac, mesh_mm=0.010), spec)
        with self.assertRaises(ValueError):
            probe.build_level_record(entry, _synthetic_rec(entry, spec, r_ac, air_mm=0.25), spec)
        with self.assertRaises(ValueError):
            probe.build_level_record(entry, _synthetic_rec(entry, spec, r_ac, frequency_hz=400e3), spec)
        # zero current rejected
        zero_i = copy.deepcopy(base)
        zero_i["circuit"]["current"] = {"re": 0.0, "im": 0.0}
        with self.assertRaises(ValueError):
            probe.build_level_record(entry, zero_i, spec)
        # failed record keeps nulls and identity/error details
        failed = probe.failed_level_record(entry, "analyze", "simulated crash")
        self.assertFalse(failed["solved"])
        self.assertEqual(failed["series"], "copper")
        self.assertTrue(failed["required"])
        self.assertEqual(failed["level_label"], "fine")
        self.assertEqual(failed["mesh_copper_mm"], 0.006)
        self.assertEqual(failed["mesh_air_mm"], 0.5)
        for key in ("mesh", "circuit", "impedance", "losses", "r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc", "one_d", "checks", "timings_s"):
            self.assertIsNone(failed[key], key)
        self.assertEqual(failed["raw_files"], [])
        self.assertEqual(failed["error"], {"stage": "analyze", "message": "simulated crash"})

    def test_copper_convergence_analysis(self):
        cfg = probe.StudyConfig()
        plan = probe.plan_runs(cfg)
        cases = _all_fake_cases(plan)

        for sid, levels in (("a_3p6x0p07", (0.010, 0.008, 0.006)), ("c_li2p56x0p08", (0.010, 0.008, 0.006)), ("b_10x0p5", (0.015, 0.010, 0.008, 0.006))):
            sec_cases = [c for c in cases if c["section_id"] == sid and c["series"] == "copper"]
            an = probe.analyze_copper_series(sec_cases, threshold_rel=0.01, min_levels=3, planned_levels=len(levels))
            self.assertEqual(an["levels_planned"], len(levels))
            self.assertEqual(an["levels_recorded"], len(levels))
            self.assertEqual(an["levels_solved"], len(levels))
            self.assertEqual(an["levels_valid"], len(levels))
            self.assertTrue(an["all_recorded_levels_valid"])
            self.assertEqual(an["mesh_copper_levels_valid_mm"], list(levels))
            self.assertEqual(len(an["relative_changes"]), len(levels) - 1)
            self.assertEqual(an["mesh_growth"]["pairs_checked"], len(levels) - 1)
            self.assertEqual(an["mesh_growth"]["pairs_grown"], len(levels) - 1)
            self.assertTrue(an["mesh_growth"]["nodes_strictly_increasing"])
            self.assertTrue(an["mesh_growth"]["elements_strictly_increasing"])
            self.assertTrue(an["mesh_growth"]["all_pairs_grown"])
            self.assertTrue(an["mesh_refinement_effective"])
            self.assertTrue(an["converged"])
            self.assertEqual(an["criteria"]["threshold_rel"], 0.01)
            self.assertEqual(an["criteria"]["min_levels"], 3)
            ft = an["finest_two"]
            self.assertIsNotNone(ft)
            self.assertEqual((ft["from_mesh_mm"], ft["to_mesh_mm"]), (levels[-2], levels[-1]))
            self.assertTrue(ft["meets_threshold"])
            # recompute finest-two change from the two finest valid records
            fine = sorted(sec_cases, key=lambda r: -r["mesh_copper_mm"])
            r_from, r_to = fine[-2]["r_ac_ohm"], fine[-1]["r_ac_ohm"]
            self.assertAlmostEqual(ft["abs_rel_change"], abs(r_to - r_from) / abs(r_to), places=15)
            self.assertAlmostEqual(ft["signed_rel_change"], (r_to - r_from) / abs(r_to), places=15)
            self.assertEqual(ft["from_nodes"], fine[-2]["mesh"]["nodes"])
            self.assertEqual(ft["to_nodes"], fine[-1]["mesh"]["nodes"])
            self.assertEqual(ft["from_elements"], fine[-2]["mesh"]["elements"])
            self.assertEqual(ft["to_elements"], fine[-1]["mesh"]["elements"])
            for ch in an["relative_changes"]:
                self.assertTrue(ch["mesh_grown"])
                self.assertAlmostEqual(ch["abs_rel_change"], abs(ch["to_r_ac_ohm"] - ch["from_r_ac_ohm"]) / ch["to_r_ac_ohm"], places=15)
                self.assertAlmostEqual(ch["signed_rel_change"], (ch["to_r_ac_ohm"] - ch["from_r_ac_ohm"]) / ch["to_r_ac_ohm"], places=15)
                self.assertAlmostEqual(ch["nodes_ratio"], ch["to_nodes"] / ch["from_nodes"], places=12)
                self.assertAlmostEqual(ch["elements_ratio"], ch["to_elements"] / ch["from_elements"], places=12)

        # order independence (input order should not matter)
        a_cases = [c for c in cases if c["section_id"] == "a_3p6x0p07" and c["series"] == "copper"]
        an_fwd = probe.analyze_copper_series(a_cases, planned_levels=3)
        an_rev = probe.analyze_copper_series(list(reversed(a_cases)), planned_levels=3)
        self.assertEqual(an_fwd, an_rev)

        # non-monotonic mesh counts -> refinement not effective -> not converged
        flat = copy.deepcopy(a_cases)
        fine = next(c for c in flat if c["mesh_copper_mm"] == 0.006)
        mid = next(c for c in flat if c["mesh_copper_mm"] == 0.008)
        mid["mesh"]["nodes"] = 1  # smaller than coarse
        an_flat = probe.analyze_copper_series(flat, planned_levels=3)
        self.assertEqual(an_flat["mesh_growth"]["pairs_grown"], 1)
        self.assertFalse(an_flat["mesh_growth"]["nodes_strictly_increasing"])
        self.assertFalse(an_flat["mesh_refinement_effective"])
        self.assertFalse(an_flat["converged"])
        self.assertTrue(an_flat["finest_two"]["meets_threshold"])

        # noisy finest level (> 1 %) -> threshold fails -> not converged even though mesh grew
        noisy = copy.deepcopy(a_cases)
        noisy_fine = next(c for c in noisy if c["mesh_copper_mm"] == 0.006)
        noisy_fine["r_ac_ohm"] *= 1.05
        an_noisy = probe.analyze_copper_series(noisy, planned_levels=3)
        self.assertTrue(an_noisy["mesh_refinement_effective"])
        self.assertGreater(an_noisy["finest_two"]["abs_rel_change"], 0.01)
        self.assertFalse(an_noisy["finest_two"]["meets_threshold"])
        self.assertFalse(an_noisy["converged"])

        # failed level record -> missing valid level -> not converged, never silently dropped
        entry = next(p for p in plan if p["run_id"] == "a_3p6x0p07_f1000khz_mc0p008mm")
        failed_case = probe.failed_level_record(entry, "analyze", "boom")
        partial = [c for c in a_cases if c["run_id"] != entry["run_id"]] + [failed_case]
        an_partial = probe.analyze_copper_series(partial, planned_levels=3)
        self.assertEqual(an_partial["levels_recorded"], 3)
        self.assertEqual(an_partial["levels_solved"], 2)
        self.assertEqual(an_partial["levels_valid"], 2)
        self.assertFalse(an_partial["all_recorded_levels_valid"])
        self.assertFalse(an_partial["mesh_refinement_effective"])
        self.assertFalse(an_partial["converged"])

        # failed checks on a solved record also invalidate it
        bad_checks = copy.deepcopy(a_cases)
        bad_checks[1]["checks"]["passed"] = False
        an_bad = probe.analyze_copper_series(bad_checks, planned_levels=3)
        self.assertEqual(an_bad["levels_valid"], 2)
        self.assertFalse(an_bad["converged"])

        # empty input, duplicate mesh rejection, invalid threshold/min_levels
        an_empty = probe.analyze_copper_series([], planned_levels=3)
        self.assertEqual(an_empty["levels_valid"], 0)
        self.assertIsNone(an_empty["finest_two"])
        self.assertFalse(an_empty["converged"])
        self.assertFalse(an_empty["mesh_refinement_effective"])
        dup = copy.deepcopy(a_cases)
        dup[1]["mesh_copper_mm"] = 0.010
        with self.assertRaises(ValueError):
            probe.analyze_copper_series(dup)
        for bad_thr in (0.0, -0.1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                probe.analyze_copper_series(a_cases, threshold_rel=bad_thr)
        for bad_min in (1, 0, 2.5):
            with self.assertRaises(ValueError):
                probe.analyze_copper_series(a_cases, min_levels=bad_min)

    def test_air_pair_analysis(self):
        cfg = probe.StudyConfig()
        plan = probe.plan_runs(cfg)
        cases = _all_fake_cases(plan)
        by_id = {c["run_id"]: c for c in cases}
        base = by_id["a_3p6x0p07_f1000khz_mc0p006mm"]
        air = by_id["a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm"]
        res = probe.analyze_air_pair(base, air, threshold_rel=0.01)
        self.assertTrue(res["available"])
        self.assertEqual(res["section_id"], "a_3p6x0p07")
        self.assertEqual(res["copper_mesh_mm"], 0.006)
        self.assertEqual(res["air_mesh_coarse_mm"], 0.5)
        self.assertEqual(res["air_mesh_fine_mm"], 0.25)
        self.assertEqual(res["baseline_run_id"], base["run_id"])
        self.assertEqual(res["air_refined_run_id"], air["run_id"])
        self.assertEqual(res["baseline_nodes"], base["mesh"]["nodes"])
        self.assertEqual(res["air_refined_nodes"], air["mesh"]["nodes"])
        self.assertEqual(res["baseline_elements"], base["mesh"]["elements"])
        self.assertEqual(res["air_refined_elements"], air["mesh"]["elements"])
        self.assertTrue(res["mesh_grown"])
        self.assertAlmostEqual(res["relative_difference"], abs(air["r_ac_ohm"] - base["r_ac_ohm"]) / air["r_ac_ohm"], places=15)
        self.assertAlmostEqual(res["signed_relative_difference"], (air["r_ac_ohm"] - base["r_ac_ohm"]) / air["r_ac_ohm"], places=15)
        self.assertTrue(res["meets_tolerance"])
        self.assertEqual(res["tolerance"], 0.01)

        # 5 % air-mesh change fails the 1 % tolerance
        air_bad = copy.deepcopy(air)
        air_bad["r_ac_ohm"] *= 1.05
        res_bad = probe.analyze_air_pair(base, air_bad)
        self.assertTrue(res_bad["available"])
        self.assertGreater(res_bad["relative_difference"], 0.01)
        self.assertFalse(res_bad["meets_tolerance"])

        # missing / failed records -> unavailable
        air_entry = next(p for p in plan if p["run_id"] == air["run_id"])
        air_failed = probe.failed_level_record(air_entry, "analyze", "boom")
        for b, f in ((None, air), (base, None), (base, air_failed)):
            out = probe.analyze_air_pair(b, f, section_id="a_3p6x0p07", copper_mesh_mm=0.006)
            self.assertFalse(out["available"])
            self.assertFalse(out["meets_tolerance"])
            self.assertIn("error", out)

        # mismatched section / copper mesh / not-finer air mesh are rejected
        other = copy.deepcopy(air)
        other["section_id"] = "c_li2p56x0p08"
        with self.assertRaises(ValueError):
            probe.analyze_air_pair(base, other)
        other2 = copy.deepcopy(air)
        other2["mesh_copper_mm"] = 0.008
        with self.assertRaises(ValueError):
            probe.analyze_air_pair(base, other2)
        other3 = copy.deepcopy(air)
        other3["mesh_air_mm"] = 0.5
        with self.assertRaises(ValueError):
            probe.analyze_air_pair(base, other3)
        with self.assertRaises(ValueError):
            probe.analyze_air_pair(base, air, threshold_rel=0.0)

    def test_overlap_with_v016_synthetic(self):
        cfg = probe.StudyConfig()
        plan = probe.plan_runs(cfg)
        cases = _all_fake_cases(plan)
        plan_ids = [p["run_id"] for p in plan if p["series"] == "copper"]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fake_v016.json"
            _write_fake_v016(p, cases)
            out = probe.overlap_with_v016(cases, p, plan_ids=plan_ids)
            self.assertTrue(out["available"])
            self.assertEqual(out["v016_status"], "VERIFIED_LIVE_AC_1MHZ")
            self.assertEqual(out["expected_count"], 6)
            self.assertEqual(out["matched_count"], 6)
            self.assertEqual(out["missing_expected_run_ids"], [])
            self.assertEqual(out["v016_1mhz_run_ids_not_in_v017_plan"], [])
            self.assertTrue(out["all_expected_present"])
            self.assertTrue(out["all_mesh_counts_match"])
            self.assertTrue(out["all_reproduced"])
            self.assertEqual(out["max_abs_rel_diff"], 0.0)
            self.assertTrue(probe.overlap_gating_ok(out))
            self.assertEqual(
                out["expected_overlap_run_ids"],
                [
                    "a_3p6x0p07_f1000khz_mc0p006mm",
                    "a_3p6x0p07_f1000khz_mc0p010mm",
                    "b_10x0p5_f1000khz_mc0p008mm",
                    "b_10x0p5_f1000khz_mc0p010mm",
                    "c_li2p56x0p08_f1000khz_mc0p006mm",
                    "c_li2p56x0p08_f1000khz_mc0p010mm",
                ],
            )
            for cp in out["comparisons"]:
                self.assertTrue(cp["reproduced"])
                self.assertTrue(cp["mesh_counts_match"])
                self.assertTrue(cp["exact_numeric_match"])
                self.assertTrue(cp["numeric_match"])
                self.assertEqual(cp["r_ac_rel_diff"], 0.0)
                self.assertEqual(cp["x_rel_diff"], 0.0)

            # tiny numeric drift beyond 1e-9 -> not reproduced (but counts still match)
            p2 = Path(td) / "drift.json"
            rid = "a_3p6x0p07_f1000khz_mc0p006mm"
            _write_fake_v016(p2, cases, overrides={rid: {"r_ac_ohm": next(c["r_ac_ohm"] for c in cases if c["run_id"] == rid) * (1 + 1e-6)}})
            out2 = probe.overlap_with_v016(cases, p2, plan_ids=plan_ids)
            cp2 = next(c for c in out2["comparisons"] if c["run_id"] == rid)
            self.assertFalse(cp2["r_ac_within_tol"])
            self.assertTrue(cp2["mesh_counts_match"])
            self.assertFalse(cp2["reproduced"])
            self.assertFalse(out2["all_reproduced"])
            self.assertFalse(probe.overlap_gating_ok(out2))

            # node-count mismatch -> not reproduced
            p3 = Path(td) / "node_mismatch.json"
            _write_fake_v016(p3, cases, overrides={rid: {"mesh": {"nodes": 1, "elements": 2}}})
            out3 = probe.overlap_with_v016(cases, p3, plan_ids=plan_ids)
            cp3 = next(c for c in out3["comparisons"] if c["run_id"] == rid)
            self.assertTrue(cp3["numeric_match"])
            self.assertFalse(cp3["mesh_counts_match"])
            self.assertFalse(cp3["reproduced"])
            self.assertFalse(out3["all_mesh_counts_match"])
            self.assertFalse(out3["all_reproduced"])

            # one planned overlap run missing from cases -> expected present false
            short_cases = [c for c in cases if c["run_id"] != rid]
            out4 = probe.overlap_with_v016(short_cases, p, plan_ids=plan_ids)
            self.assertEqual(out4["missing_expected_run_ids"], [rid])
            self.assertFalse(out4["all_expected_present"])
            self.assertFalse(out4["all_reproduced"])
            self.assertFalse(probe.overlap_gating_ok(out4))

            # extra 100 kHz V0.1.6 case ignored; extra 1 MHz case not in plan is reported
            p5 = Path(td) / "extra.json"
            extra = [
                {"run_id": "w10mm_t0p5mm_f100khz", "frequency_khz": 100.0, "solved": True, "mesh_copper_mm": 0.02},
                {"run_id": "z_extra_f1000khz_mc0p006mm", "frequency_khz": 1000.0, "solved": True, "mesh_copper_mm": 0.006},
            ]
            _write_fake_v016(p5, cases, extra_cases=extra)
            out5 = probe.overlap_with_v016(cases, p5, plan_ids=plan_ids)
            self.assertEqual(out5["expected_count"], 6)
            self.assertEqual(out5["matched_count"], 6)
            self.assertEqual(out5["v016_1mhz_run_ids_not_in_v017_plan"], ["z_extra_f1000khz_mc0p006mm"])
            self.assertEqual(len(out5["v016_1mhz_run_ids"]), 7)
            self.assertTrue(out5["all_reproduced"])

            # missing file / corrupt JSON -> unavailable, gating false
            out_missing = probe.overlap_with_v016(cases, Path(td) / "nope.json", plan_ids=plan_ids)
            self.assertFalse(out_missing["available"])
            self.assertFalse(probe.overlap_gating_ok(out_missing))
            bad = Path(td) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            out_bad = probe.overlap_with_v016(cases, bad, plan_ids=plan_ids)
            self.assertFalse(out_bad["available"])
            self.assertIn("error", out_bad)

    def test_summarize_and_classify(self):
        cfg = probe.StudyConfig()
        plan = probe.plan_runs(cfg)
        cases = _all_fake_cases(plan)
        metas = _meta_from_cases(cfg, cases)
        plan_copper_ids = [p["run_id"] for p in plan if p["series"] == "copper"]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fake_v016.json"
            _write_fake_v016(p, cases)
            overlap = probe.overlap_with_v016(cases, p, plan_ids=plan_copper_ids)
        raw = {"temp_root": "T", "file_count": 24, "total_bytes": 123, "all_deleted": True}
        summary = probe.summarize_study(
            cases, plan, metas, overlap, config=cfg, skipped_runs=[], raw_cleanup=raw
        )
        self.assertEqual(summary["cases_planned"], 12)
        self.assertEqual(summary["cases_recorded"], 12)
        self.assertEqual(summary["cases_solved"], 12)
        self.assertEqual(summary["cases_passed_checks"], 12)
        self.assertEqual(len(summary["required_case_ids"]), 10)
        self.assertEqual(summary["required_cases_present"], 10)
        self.assertEqual(summary["required_cases_passed"], 10)
        self.assertEqual(summary["missing_required_case_ids"], [])
        self.assertEqual(len(summary["supporting_case_ids"]), 2)
        self.assertEqual(summary["skipped_run_ids"], [])
        self.assertEqual(summary["sections"], 3)
        self.assertEqual(summary["sections_converged"], 3)
        self.assertEqual(summary["sections_mesh_refinement_effective"], 3)
        self.assertTrue(summary["all_sections_converged"])
        self.assertTrue(summary["all_sections_mesh_refinement_effective"])
        self.assertEqual(summary["convergence_threshold_rel"], 0.01)
        self.assertLess(summary["max_finest_two_abs_rel_change"], 0.01)
        self.assertEqual(set(summary["by_section"]), {"a_3p6x0p07", "c_li2p56x0p08", "b_10x0p5"})
        a_sum = summary["by_section"]["a_3p6x0p07"]
        self.assertEqual(a_sum["copper_mesh_levels_mm"], [0.010, 0.008, 0.006])
        self.assertEqual(a_sum["levels_planned"], 3)
        self.assertEqual(a_sum["levels_valid"], 3)
        self.assertEqual(len(a_sum["adjacent_abs_rel_changes"]), 2)
        self.assertEqual((a_sum["finest_two_from_mesh_mm"], a_sum["finest_two_to_mesh_mm"]), (0.008, 0.006))
        self.assertTrue(a_sum["converged"])
        self.assertEqual(len(summary["by_section"]["b_10x0p5"]["copper_mesh_levels_mm"]), 4)
        chk = summary["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertEqual(chk["max_kcl_current_residual_rel"], 0.0)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        self.assertLessEqual(chk["max_complex_vi_consistency_rel"], 1e-9)
        self.assertEqual(
            chk["limits"],
            {"kcl_current_rel": 1e-5, "kcl_block_current_rel": 1e-5, "power_identity_rel": 1e-5, "complex_vi_consistency_rel": 1e-9},
        )
        air = summary["air_sensitivity"]
        self.assertEqual(air["pairs_planned"], 2)
        self.assertEqual(air["pairs_available"], 2)
        self.assertTrue(air["all_pairs_available"])
        self.assertTrue(air["all_available_within_tolerance"])
        self.assertLess(air["max_relative_difference"], 0.01)
        self.assertEqual(summary["overlap_v016"]["matched_count"], 6)
        self.assertEqual(summary["overlap_v016"]["expected_count"], 6)
        self.assertTrue(summary["overlap_v016"]["all_reproduced"])
        self.assertEqual(summary["overlap_v016"]["max_abs_rel_diff"], 0.0)
        self.assertEqual(summary["raw_cleanup"], raw)
        self.assertIn("a_3p6x0p07", summary["timings_s"]["per_section"])
        self.assertGreater(summary["timings_s"]["solve_s_sum"], 0.0)
        self.assertEqual(summary["timings_s"]["cases_solved"], 12)

        analyses = [s["copper_analysis"] for s in metas]
        extra = _extra_checks(summary, overlap)
        self.assertIn("air_sensitivity_within_tolerance", extra)
        self.assertEqual(probe.classify_study_status(cases, plan, analyses, extra_checks=extra), probe.STATUS_VERIFIED)
        # session failure -> UNVERIFIED even with recorded cases
        self.assertEqual(
            probe.classify_study_status(cases, plan, analyses, session_failed=True, extra_checks=extra),
            probe.STATUS_UNVERIFIED,
        )
        # empty cases -> UNVERIFIED
        self.assertEqual(probe.classify_study_status([], plan, analyses, extra_checks=extra), probe.STATUS_UNVERIFIED)
        # any failed/unsolved recorded case -> FAILED
        bad = copy.deepcopy(cases)
        bad[0]["checks"]["passed"] = False
        self.assertEqual(probe.classify_study_status(bad, plan, analyses, extra_checks=extra), probe.STATUS_FAILED)
        unsolved = copy.deepcopy(cases)
        unsolved[1] = probe.failed_level_record(plan[1], "analyze", "boom")
        self.assertEqual(probe.classify_study_status(unsolved, plan, analyses, extra_checks=extra), probe.STATUS_FAILED)
        # missing required copper run -> UNVERIFIED (incomplete, not a contradiction)
        missing_req = [c for c in cases if c["run_id"] != "a_3p6x0p07_f1000khz_mc0p008mm"]
        self.assertEqual(probe.classify_study_status(missing_req, plan, analyses, extra_checks=extra), probe.STATUS_UNVERIFIED)
        # missing optional air-sensitivity run only -> still VERIFIED if extra checks pass
        no_air = [c for c in cases if c["series"] != "air_sensitivity"]
        self.assertEqual(probe.classify_study_status(no_air, plan, analyses, extra_checks=extra), probe.STATUS_VERIFIED)
        # extra check failure -> FAILED
        bad_extra = dict(extra)
        bad_extra["v016_overlap_reproduced"] = False
        self.assertEqual(probe.classify_study_status(cases, plan, analyses, extra_checks=bad_extra), probe.STATUS_FAILED)
        # non-converged section analysis -> FAILED
        bad_analyses = copy.deepcopy(analyses)
        bad_analyses[0]["converged"] = False
        self.assertEqual(probe.classify_study_status(cases, plan, bad_analyses, extra_checks=extra), probe.STATUS_FAILED)
        # no section analyses -> UNVERIFIED
        self.assertEqual(probe.classify_study_status(cases, plan, [], extra_checks=extra), probe.STATUS_UNVERIFIED)

        # noisy air sensitivity flips the gating flag in summary (when available)
        noisy_cases = copy.deepcopy(cases)
        air_run = next(c for c in noisy_cases if c["run_id"] == "a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm")
        air_run["r_ac_ohm"] *= 1.05
        noisy_metas = _meta_from_cases(cfg, noisy_cases)
        summary_air_bad = probe.summarize_study(
            noisy_cases, plan, noisy_metas, {"available": False}, config=cfg
        )
        self.assertFalse(summary_air_bad["air_sensitivity"]["all_available_within_tolerance"])
        self.assertGreater(summary_air_bad["air_sensitivity"]["max_relative_difference"], 0.01)
        self.assertTrue(summary_air_bad["all_sections_converged"])  # copper series unaffected by air sensitivity run

    def test_markdown_helpers(self):
        self.assertEqual(probe._md_cell("a|b\nc"), "a\\|b c")
        self.assertEqual(probe._fmt_opt(None), "-")
        self.assertEqual(probe._fmt_opt(float("nan")), "-")
        self.assertEqual(probe._fmt_opt(1.5e-9, ".2e"), "1.50e-09")
        self.assertEqual(probe._pct(0.00242), "+0.242%")
        self.assertEqual(probe._pct(-0.25, 2), "-25.00%")
        self.assertEqual(probe._pct_abs(-0.004065), "0.407%")
        self.assertEqual(probe._pct_abs(0.01), "1.000%")
        self.assertEqual(probe._complex_cell({"re": 1.0, "im": -2.0}), "1.000000e+00 - j2.000000e+00")
        self.assertEqual(probe._complex_cell({"re": 1.0, "im": 2.0}), "1.000000e+00 + j2.000000e+00")
        self.assertEqual(probe._mesh_list([0.01, 0.008, 0.006]), "0.01 / 0.008 / 0.006")
        self.assertEqual(probe._pair({"re": 0.5, "im": -0.25}), {"re": 0.5, "im": -0.25})
        self.assertEqual(probe._pair(complex(0.5, -0.25)), {"re": 0.5, "im": -0.25})


# ---------------------------------------------------------------------------
# Read-only tests of the delivered artifact
# ---------------------------------------------------------------------------


class TestArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved real-FEMM V0.1.7 mesh-convergence artifact from its own numbers."""

    @classmethod
    def setUpClass(cls):
        if not OUT_JSON.exists():
            raise unittest.SkipTest(f"V0.1.7 mesh artifact not generated yet: {OUT_JSON}")
        if not OUT_MD.exists():
            raise unittest.SkipTest(f"V0.1.7 mesh markdown not generated yet: {OUT_MD}")
        cls.raw_bytes = OUT_JSON.read_bytes()
        cls.data = json.loads(cls.raw_bytes.decode("utf-8"))
        cls.md_text = OUT_MD.read_text(encoding="utf-8")
        cls.cfg = probe.StudyConfig()
        cls.plan = probe.plan_runs(cls.cfg)
        cls.plan_by_id = {p["run_id"]: p for p in cls.plan}
        cls.cases = cls.data["cases"]
        cls.by_id = {c["run_id"]: c for c in cls.cases}
        cls.sections_by_id = {s["section_id"]: s for s in cls.data["sections"]}

    def test_schema_size_and_status(self):
        d = self.data
        self.assertLess(len(self.raw_bytes), MAX_JSON_BYTES)
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["study_id"], "femm_ac_1mhz_mesh_v017")
        self.assertEqual(d["kind"], "single_foil_1mhz_multilevel_copper_mesh_convergence_femm_2d_planar_ac_magnetics")
        self.assertIn(d["status"], probe.ALLOWED_STATUSES)
        self.assertEqual(d["status"], probe.STATUS_VERIFIED)
        self.assertEqual(d["status"], "VERIFIED_LIVE_AC_1MHZ_MESH")
        self.assertEqual(d["errors"], [])
        self.assertEqual(d["metadata"]["plan"]["skipped_runs"], [])
        self.assertEqual(
            set(d),
            {
                "schema_version", "study_id", "kind", "status", "status_meaning", "timestamps_utc",
                "metadata", "cases", "sections", "summary", "raw_cleanup", "errors", "status_rationale",
                "limitations", "artifacts_written", "timings_s",
            },
        )
        self.assertEqual(set(d["status_meaning"]), set(probe.ALLOWED_STATUSES))
        self.assertTrue(d["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(d["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(d["timestamps_utc"]["elapsed_s"], 0.0)
        self.assertGreater(d["timings_s"]["total_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["session_enter_s"], 0.0)
        self.assertGreater(d["timings_s"]["cases_phase_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["total_s"], d["timings_s"]["cases_phase_s"])
        self.assertIn("VERIFIED_LIVE_AC_1MHZ_MESH", d["status_rationale"])
        self.assertIn("not 3-D accuracy", d["status_rationale"])
        self.assertIn("not surrogate training data", d["status_rationale"])
        self.assertIn("6/6", d["status_rationale"])

    def test_metadata_settings_solver_and_plan(self):
        meta = self.data["metadata"]
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_1MHZ_MESH_V017")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        self.assertTrue(solver["femm_environment"]["available"])
        self.assertIn("FemmSession", solver["interface"])

        model = meta["model"]
        self.assertEqual(model["settings"], self.cfg.to_metadata())
        self.assertEqual(model["material"]["rho_ohm_m"], 1.724e-8)
        self.assertEqual(model["material"]["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertAlmostEqual(model["material"]["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertEqual(model["material"]["temperature_c"], 20.0)
        self.assertEqual(model["excitation"]["current_peak_a"], 1.0)
        self.assertEqual(model["excitation"]["turns"], 1)
        self.assertEqual(model["excitation"]["connection"], "series")
        self.assertEqual(model["geometry_mm"]["air_box_full_mm"], [30.0, 20.0])
        self.assertEqual(model["geometry_mm"]["depth_into_page_mm"], 1000.0)
        self.assertEqual(model["solver_settings"]["precision"], 1e-9)
        self.assertEqual(model["solver_settings"]["min_angle_deg"], 30.0)
        self.assertEqual(model["solver_settings"]["acsolver"], 0)
        self.assertEqual(model["solver_settings"]["frequency_hz"], 1_000_000.0)
        self.assertIn("independent of depth", model["depth_invariance_note"])

        mesh = model["mesh"]
        self.assertEqual(mesh["air_mesh_baseline_mm"], 0.5)
        self.assertEqual(
            mesh["copper_mesh_levels_by_section_mm"],
            {
                "a_3p6x0p07": [0.01, 0.008, 0.006],
                "c_li2p56x0p08": [0.01, 0.008, 0.006],
                "b_10x0p5": [0.015, 0.01, 0.008, 0.006],
            },
        )
        self.assertEqual(mesh["air_mesh_sensitivity_by_section_mm"], {"a_3p6x0p07": [0.25], "c_li2p56x0p08": [0.25], "b_10x0p5": []})

        crit = model["convergence_criterion"]
        self.assertEqual(crit["threshold_rel"], 0.01)
        self.assertEqual(crit["air_mesh_threshold_rel"], 0.01)
        self.assertEqual(crit["min_levels"], 3)
        self.assertTrue(crit["pre_registered"])
        self.assertEqual(crit["overlap_rel_tol"], 1e-9)
        self.assertIn("finest", crit["converged_rule"])

        plan = meta["plan"]
        self.assertEqual(plan["planned_run_count"], 12)
        self.assertEqual(plan["planned_run_ids"], [p["run_id"] for p in self.plan])
        self.assertEqual(plan["required_case_ids"], [p["run_id"] for p in self.plan if p["required"]])
        self.assertEqual(len(plan["required_case_ids"]), 10)
        self.assertEqual(plan["supporting_case_ids"], [p["run_id"] for p in self.plan if not p["required"]])
        self.assertEqual(len(plan["supporting_case_ids"]), 2)
        self.assertEqual(len(plan["planned_runs"]), 12)
        self.assertEqual(len(plan["executed_run_ids"]), 12)
        self.assertEqual(plan["executed_run_ids"], [c["run_id"] for c in self.cases])
        self.assertEqual(plan["skipped_runs"], [])
        self.assertFalse(plan["reduced_due_to_time_budget"])
        self.assertIsNone(plan["reduction_note"])
        for pr in plan["planned_runs"]:
            entry = self.plan_by_id[pr["run_id"]]
            for key in (
                "section_id", "series", "required", "level_label", "copper_level_index", "is_finest_copper",
                "paired_baseline_run_id", "width_mm", "thickness_mm", "frequency_khz", "mesh_copper_mm", "mesh_air_mm",
            ):
                self.assertEqual(pr[key], entry[key], (pr["run_id"], key))
            self.assertAlmostEqual(pr["skin_depth_m"], entry["skin_depth_m"], places=15)
            self.assertAlmostEqual(pr["penetration_ratio_delta"], entry["penetration_ratio_delta"], places=12)
            self.assertAlmostEqual(pr["mesh_over_skin_depth"], entry["mesh_over_skin_depth"], places=12)
            self.assertAlmostEqual(pr["elements_across_thickness"], entry["elements_across_thickness"], places=12)

    def test_cases_recompute_complex_vi_losses_checks_and_one_d(self):
        self.assertEqual(len(self.cases), 12)
        self.assertEqual([c["run_id"] for c in self.cases], self.data["metadata"]["plan"]["executed_run_ids"])
        for c in self.cases:
            entry = self.plan_by_id[c["run_id"]]
            self.assertTrue(c["solved"], c["run_id"])
            self.assertIsNone(c["error"])
            for key in (
                "section_id", "series", "required", "level_label", "copper_level_index", "copper_levels_total",
                "is_coarsest", "is_finest_copper", "paired_baseline_run_id", "width_mm", "thickness_mm",
                "frequency_khz", "frequency_hz", "mesh_copper_mm", "mesh_air_mm",
            ):
                self.assertEqual(c[key], entry[key], (c["run_id"], key))
            self.assertEqual(c["frequency_khz"], 1000.0)
            self.assertEqual(c["frequency_hz"], 1_000_000.0)
            self.assertGreater(c["mesh"]["nodes"], 0)
            self.assertGreater(c["mesh"]["elements"], 0)
            self.assertIsInstance(c["mesh"]["nodes"], int)
            self.assertIsInstance(c["mesh"]["elements"], int)

            # R_dc analytic (rho = 1.724e-8 ohm*m, depth = 1 m)
            r_dc = 1.724e-8 * 1.0 / ((c["width_mm"] * 1e-3) * (c["thickness_mm"] * 1e-3))
            self.assertAlmostEqual(c["r_dc_ohm"], r_dc, places=15)

            # complex V/I -> Z, R_ac, X
            i = complex(c["circuit"]["current"]["re"], c["circuit"]["current"]["im"])
            v = complex(c["circuit"]["voltage"]["re"], c["circuit"]["voltage"]["im"])
            flux = complex(c["circuit"]["flux_linkage"]["re"], c["circuit"]["flux_linkage"]["im"])
            self.assertGreater(abs(i), 0.0)
            z = v / i
            self.assertAlmostEqual(c["r_ac_ohm"], z.real, places=12)
            self.assertAlmostEqual(c["x_ohm"], z.imag, places=12)
            self.assertAlmostEqual(c["impedance"]["re_ohm"], z.real, places=12)
            self.assertAlmostEqual(c["impedance"]["im_ohm"], z.imag, places=12)
            self.assertAlmostEqual(c["impedance"]["magnitude_ohm"], abs(z), places=12)
            self.assertAlmostEqual(c["impedance"]["phase_deg"], math.degrees(math.atan2(z.imag, z.real)), places=10)
            self.assertAlmostEqual(c["r_ac_over_r_dc"], z.real / r_dc, places=12)
            self.assertGreater(c["r_ac_ohm"], 0.0)
            self.assertGreaterEqual(c["r_ac_ohm"], c["r_dc_ohm"])
            self.assertAlmostEqual(c["impedance"]["equivalent_inductance_from_X_h"], z.imag / (2 * math.pi * c["frequency_hz"]), places=14)
            self.assertAlmostEqual(c["impedance"]["equivalent_inductance_from_flux_h"], (flux / i).real, places=14)

            # loss and power identity from raw V, I and block integral
            p_block = c["losses"]["resistive_loss_block_integral_w"]
            p_expected = 0.5 * (v * i.conjugate()).real
            self.assertGreater(p_block, 0.0)
            self.assertGreaterEqual(p_expected, 0.0)
            self.assertAlmostEqual(p_block, p_expected, places=10)
            self.assertAlmostEqual(c["losses"]["expected_power_from_circuit_w"], p_expected, places=14)
            self.assertAlmostEqual(c["checks"]["block_resistive_loss_w"], p_block, places=14)
            self.assertAlmostEqual(c["checks"]["expected_power_from_circuit_w"], p_expected, places=14)

            # residuals recomputed independently from stored phasors / impedance
            kcl_cur = abs(i - 1.0) / 1.0
            bcur = complex(c["losses"]["block_total_current"]["re"], c["losses"]["block_total_current"]["im"])
            kcl_block = abs(bcur - i) / abs(i)
            power_rel = abs(p_block - p_expected) / abs(p_expected)
            z_rec = complex(c["impedance"]["re_ohm"], c["impedance"]["im_ohm"])
            vi_rel = abs(z - z_rec) / abs(z)
            chk = c["checks"]
            self.assertAlmostEqual(chk["kcl_current_residual_rel"], kcl_cur, places=14)
            self.assertAlmostEqual(chk["kcl_block_current_residual_rel"], kcl_block, places=12)
            self.assertAlmostEqual(chk["power_identity_rel"], power_rel, places=12)
            self.assertAlmostEqual(chk["complex_vi_consistency_rel"], vi_rel, places=12)
            self.assertLessEqual(chk["kcl_current_residual_rel"], 1e-5)
            self.assertLessEqual(chk["kcl_block_current_residual_rel"], 1e-5)
            self.assertLessEqual(chk["power_identity_rel"], 1e-5)
            self.assertLessEqual(chk["complex_vi_consistency_rel"], 1e-9)
            self.assertEqual(
                chk["limits"],
                {"kcl_current_rel": 1e-5, "kcl_block_current_rel": 1e-5, "power_identity_rel": 1e-5, "complex_vi_consistency_rel": 1e-9},
            )
            for flag in (
                "finite_positive", "loss_nonnegative", "r_ac_ge_r_dc", "kcl_current_ok",
                "kcl_block_current_ok", "power_identity_ok", "complex_vi_consistency_ok", "passed",
            ):
                self.assertTrue(chk[flag], (c["run_id"], flag))

            # 1-D references recomputed from the project functions
            spec = probe.spec_for_run(self.cfg, entry)
            ref = ac_reference_factors(spec, c["frequency_hz"])
            od = c["one_d"]
            self.assertAlmostEqual(c["skin_depth_m"], ref["skin_depth_m"], places=15)
            self.assertAlmostEqual(od["skin_depth_m"], ref["skin_depth_m"], places=15)
            self.assertAlmostEqual(od["penetration_ratio_delta"], ref["penetration_ratio_delta"], places=12)
            self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(od["f_r_symmetric_slab_layer_solver"], ref["f_r_symmetric_slab_layer_solver"], places=12)
            self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
            self.assertAlmostEqual(od["f_r_femm_2d"], z.real / r_dc, places=12)
            self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (z.real / r_dc - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], (z.real / r_dc - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
            self.assertEqual(
                od["between_1d_brackets"],
                bool(min(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]) < z.real / r_dc < max(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])),
            )
            for key in ("setup", "solve", "total"):
                self.assertGreater(c["timings_s"][key], 0.0)

        # expected coverage: 3 copper levels for A/C, 4 for B, plus 2 thin-foil air-sensitivity runs
        for sec, n_levels, mesh_list, n_air in (
            ("a_3p6x0p07", 3, [0.010, 0.008, 0.006], 1),
            ("c_li2p56x0p08", 3, [0.010, 0.008, 0.006], 1),
            ("b_10x0p5", 4, [0.015, 0.010, 0.008, 0.006], 0),
        ):
            sec_cases = [c for c in self.cases if c["section_id"] == sec and c["series"] == "copper"]
            self.assertEqual(len(sec_cases), n_levels)
            self.assertEqual(sorted(c["mesh_copper_mm"] for c in sec_cases), sorted(mesh_list))
            self.assertTrue(all(c["mesh_air_mm"] == 0.5 for c in sec_cases))
            self.assertTrue(all(c["required"] for c in sec_cases))
            air_cases = [c for c in self.cases if c["section_id"] == sec and c["series"] == "air_sensitivity"]
            self.assertEqual(len(air_cases), n_air)
            for ac in air_cases:
                self.assertFalse(ac["required"])
                self.assertEqual(ac["mesh_copper_mm"], 0.006)
                self.assertEqual(ac["mesh_air_mm"], 0.25)
                self.assertEqual(ac["paired_baseline_run_id"], probe.run_id_for(sec, 1000.0, 0.006))
                self.assertEqual(self.plan_by_id[ac["run_id"]]["paired_baseline_run_id"], probe.run_id_for(sec, 1000.0, 0.006))

    def test_sections_convergence_and_air_recomputed(self):
        self.assertEqual(len(self.data["sections"]), 3)
        self.assertEqual([s["section_id"] for s in self.data["sections"]], ["a_3p6x0p07", "c_li2p56x0p08", "b_10x0p5"])
        # observed values of the delivered run (deterministic repeats of V0.1.6 overlap points are exact)
        observed_finest = {
            "a_3p6x0p07": (0.103964816507236, 1.5196713317763035, 0.00035863715416454775),
            "c_li2p56x0p08": (0.1263136767802246, 1.5005244202198376, 0.0018002374436756176),
            "b_10x0p5": (0.0202230433588155, 5.865151786199392, 7.69401577300367e-05),
        }
        for s in self.data["sections"]:
            sid = s["section_id"]
            levels = [c for c in self.cases if c["section_id"] == sid and c["series"] == "copper"]
            an = probe.analyze_copper_series(
                levels,
                threshold_rel=self.cfg.convergence_tol_rel,
                min_levels=self.cfg.min_levels,
                planned_levels=len(s["copper_mesh_levels_planned_mm"]),
            )
            self.assertEqual(s["copper_analysis"], an)
            self.assertTrue(an["all_recorded_levels_valid"])
            self.assertTrue(an["mesh_refinement_effective"])
            self.assertTrue(an["mesh_growth"]["nodes_strictly_increasing"])
            self.assertTrue(an["mesh_growth"]["elements_strictly_increasing"])
            self.assertTrue(an["mesh_growth"]["all_pairs_grown"])
            self.assertTrue(an["converged"])
            self.assertLessEqual(an["finest_two"]["abs_rel_change"], 0.01)
            self.assertTrue(an["finest_two"]["meets_threshold"])
            self.assertGreaterEqual(an["levels_valid"], 3)
            self.assertAlmostEqual(s["r_dc_ohm"], 1.724e-8 / ((s["width_mm"] * 1e-3) * (s["thickness_mm"] * 1e-3)), places=15)
            self.assertAlmostEqual(s["skin_depth_m"] * 1e6, 66.08, places=2)
            ref = ac_reference_factors(probe.spec_for_run(self.cfg, next(p for p in self.plan if p["section_id"] == sid)), 1.0e6)
            self.assertAlmostEqual(s["one_d_reference"]["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(s["one_d_reference"]["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)

            # recompute finest-two relative change directly from stored case R_ac values
            valid = sorted(levels, key=lambda r: -r["mesh_copper_mm"])
            r_prev, r_fine = valid[-2]["r_ac_ohm"], valid[-1]["r_ac_ohm"]
            rel = abs(r_fine - r_prev) / abs(r_fine)
            self.assertAlmostEqual(an["finest_two"]["abs_rel_change"], rel, places=15)
            self.assertLess(rel, 0.01)
            # observed coarse mesh R_ac is above the finest mesh R_ac for every section
            self.assertGreater(valid[0]["r_ac_ohm"], valid[-1]["r_ac_ohm"])
            # regression anchors for the delivered real-FEMM values
            r_anchor, fr_anchor, rel_anchor = observed_finest[sid]
            self.assertAlmostEqual(valid[-1]["r_ac_ohm"], r_anchor, places=12)
            self.assertAlmostEqual(valid[-1]["r_ac_over_r_dc"], fr_anchor, places=12)
            self.assertAlmostEqual(rel, rel_anchor, places=12)

            # air-mesh sensitivity pairs recomputed from cases
            self.assertEqual(len(s["air_sensitivity"]), len(s["air_mesh_sensitivity_mm"]))
            for stored in s["air_sensitivity"]:
                base = self.by_id[stored["baseline_run_id"]]
                air = self.by_id[stored["air_refined_run_id"]]
                rec = probe.analyze_air_pair(base, air, threshold_rel=self.cfg.air_mesh_tol_rel)
                rec["baseline_run_id"] = stored["baseline_run_id"]
                rec["air_refined_run_id"] = stored["air_refined_run_id"]
                rec["target_air_mesh_mm"] = stored["target_air_mesh_mm"]
                self.assertEqual(stored, rec)
                self.assertTrue(stored["available"])
                self.assertTrue(stored["meets_tolerance"])
                self.assertTrue(stored["mesh_grown"])
                self.assertEqual(stored["air_mesh_coarse_mm"], 0.5)
                self.assertEqual(stored["air_mesh_fine_mm"], 0.25)
                self.assertEqual(stored["copper_mesh_mm"], 0.006)
                self.assertLessEqual(stored["relative_difference"], 0.01)
                self.assertGreater(stored["air_refined_nodes"], stored["baseline_nodes"])
                self.assertGreater(stored["air_refined_elements"], stored["baseline_elements"])

        # observed air-sensitivity anchors (A: 0.0243 %, C: 0.0385 %)
        air_a = self.sections_by_id["a_3p6x0p07"]["air_sensitivity"][0]
        air_c = self.sections_by_id["c_li2p56x0p08"]["air_sensitivity"][0]
        self.assertAlmostEqual(air_a["relative_difference"], 0.00024334562512389892, places=12)
        self.assertAlmostEqual(air_c["relative_difference"], 0.00038514345987521756, places=12)
        self.assertEqual(self.sections_by_id["b_10x0p5"]["air_sensitivity"], [])

    def test_summary_overlap_and_status_recomputed(self):
        cfg = self.cfg
        cases = self.cases
        plan = self.plan
        metas = _meta_from_cases(cfg, cases)
        for s in self.data["sections"]:
            got = next(m for m in metas if m["section_id"] == s["section_id"])
            self.assertEqual(s["copper_analysis"], got["copper_analysis"])
            self.assertEqual(s["air_sensitivity"], got["air_sensitivity"])
        plan_copper_ids = [p["run_id"] for p in plan if p["series"] == "copper"]
        overlap = probe.overlap_with_v016(cases, V016_JSON, plan_ids=plan_copper_ids)
        stored_overlap = self.data["metadata"]["reference_artifacts"]["v016_json"]["overlap_check"]
        self.assertEqual(stored_overlap, overlap)
        self.assertTrue(overlap["available"])
        self.assertEqual(overlap["expected_count"], 6)
        self.assertEqual(overlap["matched_count"], 6)
        self.assertEqual(overlap["expected_overlap_run_ids"], [
            "a_3p6x0p07_f1000khz_mc0p006mm",
            "a_3p6x0p07_f1000khz_mc0p010mm",
            "b_10x0p5_f1000khz_mc0p008mm",
            "b_10x0p5_f1000khz_mc0p010mm",
            "c_li2p56x0p08_f1000khz_mc0p006mm",
            "c_li2p56x0p08_f1000khz_mc0p010mm",
        ])
        self.assertEqual(overlap["missing_expected_run_ids"], [])
        self.assertEqual(overlap["v016_1mhz_run_ids_not_in_v017_plan"], [])
        self.assertEqual(overlap["max_abs_rel_diff"], 0.0)
        self.assertTrue(overlap["all_expected_present"])
        self.assertTrue(overlap["all_mesh_counts_match"])
        self.assertTrue(overlap["all_reproduced"])
        self.assertTrue(probe.overlap_gating_ok(overlap))
        for cp in overlap["comparisons"]:
            self.assertTrue(cp["reproduced"])
            self.assertTrue(cp["mesh_counts_match"])
            self.assertTrue(cp["exact_numeric_match"])
            self.assertTrue(cp["r_ac_within_tol"])
            self.assertTrue(cp["x_within_tol"])
            self.assertTrue(cp["r_ac_over_r_dc_within_tol"])
            self.assertEqual(cp["nodes_v017"], cp["nodes_v016"])
            self.assertEqual(cp["elements_v017"], cp["elements_v016"])
            self.assertEqual(cp["r_ac_rel_diff"], 0.0)
            self.assertEqual(cp["x_rel_diff"], 0.0)
            self.assertEqual(cp["r_ac_over_r_dc_rel_diff"], 0.0)

        raw_summary = {k: v for k, v in self.data["raw_cleanup"].items() if k != "files"}
        summary = probe.summarize_study(
            cases, plan, metas, overlap, config=cfg, skipped_runs=[], raw_cleanup=raw_summary
        )
        self.assertEqual(self.data["summary"], summary)
        self.assertEqual(summary["cases_planned"], 12)
        self.assertEqual(summary["cases_solved"], 12)
        self.assertEqual(summary["cases_passed_checks"], 12)
        self.assertEqual(summary["required_cases_present"], 10)
        self.assertEqual(summary["required_cases_passed"], 10)
        self.assertEqual(summary["missing_required_case_ids"], [])
        self.assertEqual(summary["sections"], 3)
        self.assertEqual(summary["sections_converged"], 3)
        self.assertEqual(summary["sections_mesh_refinement_effective"], 3)
        self.assertTrue(summary["all_sections_converged"])
        self.assertTrue(summary["all_sections_mesh_refinement_effective"])
        self.assertEqual(summary["convergence_threshold_rel"], 0.01)
        self.assertAlmostEqual(summary["max_finest_two_abs_rel_change"], 0.0018002374436756176, places=12)
        self.assertLess(summary["max_finest_two_abs_rel_change"], 0.01)
        chk = summary["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertEqual(chk["max_kcl_current_residual_rel"], 0.0)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        self.assertEqual(chk["max_complex_vi_consistency_rel"], 0.0)
        air = summary["air_sensitivity"]
        self.assertEqual(air["pairs_planned"], 2)
        self.assertEqual(air["pairs_available"], 2)
        self.assertTrue(air["all_pairs_available"])
        self.assertTrue(air["all_available_within_tolerance"])
        self.assertAlmostEqual(air["max_relative_difference"], 0.00038514345987521756, places=12)
        self.assertEqual(air["tolerance_rel"], 0.01)

        analyses = [s["copper_analysis"] for s in self.data["sections"]]
        extra = _extra_checks(summary, overlap)
        self.assertEqual(set(extra), {
            "all_sections_converged", "all_sections_mesh_refinement_effective",
            "v016_overlap_reproduced", "air_sensitivity_within_tolerance",
        })
        self.assertEqual(probe.classify_study_status(cases, plan, analyses, extra_checks=extra), probe.STATUS_VERIFIED)
        self.assertEqual(probe.classify_study_status(cases, plan, analyses, session_failed=True, extra_checks=extra), probe.STATUS_UNVERIFIED)
        bad = copy.deepcopy(cases)
        bad[0]["checks"]["passed"] = False
        self.assertEqual(probe.classify_study_status(bad, plan, analyses, extra_checks=extra), probe.STATUS_FAILED)
        missing_req = [c for c in cases if c["run_id"] != "b_10x0p5_f1000khz_mc0p008mm"]
        self.assertEqual(probe.classify_study_status(missing_req, plan, analyses, extra_checks=extra), probe.STATUS_UNVERIFIED)
        bad_extra = dict(extra)
        bad_extra["all_sections_converged"] = False
        self.assertEqual(probe.classify_study_status(cases, plan, analyses, extra_checks=bad_extra), probe.STATUS_FAILED)

    def test_raw_cleanup_manifest_and_no_residue(self):
        raw = self.data["raw_cleanup"]
        self.assertEqual(raw["temp_root"], r"D:\Temp\19863\opencode\femm_ac_1mhz_mesh_tmp")
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        files = raw["files"]
        self.assertEqual(raw["file_count"], len(files))
        self.assertEqual(raw["file_count"], 24)  # 12 solved runs x (.fem + .ans)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertFalse(Path(raw["temp_root"]).exists())
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertEqual(raw["total_bytes"], sum(int(f["bytes"]) for f in files))
        self.assertEqual(raw["total_bytes"], 72_815_015)
        self.assertGreater(raw["total_bytes"], 0)
        names = {f["name"] for f in files}
        expected_names = set()
        for c in self.cases:
            expected_names.add(f"{c['run_id']}.fem")
            expected_names.add(f"{c['run_id']}.ans")
        self.assertEqual(names, expected_names)
        manifest_by_name = {f["name"]: f for f in files}
        for f in files:
            self.assertGreater(f["bytes"], 0)
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX)
            self.assertTrue(f["deleted"])
            self.assertTrue(f["name"].endswith((".fem", ".ans")))
        for c in self.cases:
            self.assertEqual(len(c["raw_files"]), 2)
            self.assertEqual({r["name"] for r in c["raw_files"]}, {f"{c['run_id']}.fem", f"{c['run_id']}.ans"})
            for r in c["raw_files"]:
                self.assertEqual(r, manifest_by_name[r["name"]])
                self.assertTrue(r["deleted"])
        run_dir_norm = raw["run_dir"].replace("\\", "/")
        temp_root_norm = raw["temp_root"].replace("\\", "/").rstrip("/")
        self.assertEqual(run_dir_norm.rsplit("/", 1)[0], temp_root_norm)
        self.assertTrue(run_dir_norm.rsplit("/", 1)[-1].startswith("run_"))

    def test_reference_artifacts_unchanged(self):
        refs = self.data["metadata"]["reference_artifacts"]
        self.assertEqual(set(refs), {"v016_json", "v016_md", "v013_probe_json", "v014_scan_json"})
        actual = {
            "v016_json": (V016_JSON, V016_JSON_SHA),
            "v016_md": (V016_MD, V016_MD_SHA),
            "v013_probe_json": (V013_JSON, V013_SHA),
            "v014_scan_json": (V014_JSON, V014_SHA),
        }
        for key, (path, expected_sha) in actual.items():
            r = refs[key]
            self.assertTrue(r["read_only"])
            self.assertTrue(r["unchanged"])
            self.assertEqual(r["sha256_before"], r["sha256_after"])
            self.assertTrue(path.exists(), path)
            self.assertEqual(r["sha256_after"], _sha256_file(path))
            self.assertEqual(r["sha256_after"], expected_sha)

    def test_markdown_generated_and_consistent(self):
        expected = probe.render_markdown(self.data, json_path=OUT_JSON.name)
        self.assertEqual(self.md_text, expected)
        md = self.md_text
        for needle in (
            "VERIFIED_LIVE_AC_1MHZ_MESH",
            "foil_1mhz_mesh_v017.json",
            "a_3p6x0p07",
            "c_li2p56x0p08",
            "b_10x0p5",
            "预注册收敛判据",
            "铜网格收敛分析",
            "Dowell",
            "对称",
            "空气网格敏感性",
            "与 V0.1.6 的重叠点复现核对",
            "6/6",
            "原始文件与清理",
            "全部删除：`True`",
            "临时根目录仍存在：`False`",
            "局限与边界",
            "not surrogate training data",
            str(self.data["raw_cleanup"]["total_bytes"]),
        ):
            self.assertIn(needle, md, needle)
        self.assertNotIn("Foam/copper", md)
        blocks = _table_blocks(md)
        self.assertGreaterEqual(len(blocks), 10)
        for b in blocks:
            counts = {len(_row_cells(row)) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])
            # no unescaped standalone pipes inside any data cell (escaped pipes were protected)
            for row in b:
                for cell in _row_cells(row):
                    self.assertNotIn("|", cell, row)


# ---------------------------------------------------------------------------
# Opt-in live real-FEMM test (default skipped; never writes artifacts/)
# ---------------------------------------------------------------------------


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_1MHZ_MESH") == "1",
    "set PMDOS_RUN_FEMM_AC_1MHZ_MESH=1 to run the real FEMM 1 MHz mesh-convergence study live",
)
class TestLiveFemm1MHzMeshV017(unittest.TestCase):
    def test_live_study_opt_in(self):
        base = Path(r"D:\Temp\19863\opencode")
        base.mkdir(parents=True, exist_ok=True)
        tmp_root = Path(tempfile.mkdtemp(prefix="femm_ac_1mhz_mesh_test_", dir=str(base)))
        try:
            result = probe.run_study(write_artifacts=False, temp_root=tmp_root)
            self.assertEqual(result["status"], probe.STATUS_VERIFIED, result["status_rationale"])
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["summary"]["cases_planned"], 12)
            self.assertEqual(result["summary"]["cases_solved"], 12)
            self.assertEqual(result["summary"]["required_cases_passed"], 10)
            self.assertEqual(result["summary"]["sections_converged"], 3)
            self.assertTrue(result["summary"]["all_sections_converged"])
            self.assertTrue(result["summary"]["all_sections_mesh_refinement_effective"])
            self.assertTrue(result["summary"]["checks"]["all_solved_cases_passed"])
            self.assertTrue(result["summary"]["air_sensitivity"]["all_available_within_tolerance"])
            self.assertTrue(result["summary"]["overlap_v016"]["all_reproduced"])
            self.assertTrue(result["raw_cleanup"]["all_deleted"])
            self.assertTrue(result["raw_cleanup"]["temp_root_removed"])
            self.assertFalse(tmp_root.exists())
            self.assertEqual(result["artifacts_written"], {"json": None, "md": None})
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
