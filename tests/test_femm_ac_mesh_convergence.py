"""Offline-first tests for the real-FEMM 2-D AC single-foil copper-mesh convergence study (V0.1.5).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_mesh_convergence.py`` (config/plan
    order, run ids, 1-D deviation arithmetic, per-level gating checks, level record
    assembly including complex V/I -> R_ac, mesh-convergence analysis: relative
    changes, mesh_refinement_effective, finest-two threshold, converged, summary
    aggregation, three-state classification, markdown helpers/table integrity);
  * read-only re-derivation of the delivered ``mesh_convergence_v015.json`` / ``.md``
    when present: 2 cases x 4 copper-mesh levels, finite positive values, R_ac = Re(V/I),
    complex V/I and prescribed peak current, one_d vs ac_reference_factors, KCL/power
    post-checks, recomputed analysis/summary, raw cleanup manifest (size/SHA-256,
    deleted flags), and untouched V0.1.4 reference artifact + 0.020 mm overlap check.
Opt-in live run:
  * set PMDOS_RUN_FEMM_AC_MESH_CONVERGENCE=1 to execute the real 8-run convergence
    study in a temporary directory with write_artifacts=False (never touches artifacts/).
"""

from __future__ import annotations

import copy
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
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    FemmAcFoilSpec,
    ac_reference_factors,
)
from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_mesh_convergence"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_mesh_convergence.py")
assert _SPEC is not None and _SPEC.loader is not None
meshconv = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = meshconv
_SPEC.loader.exec_module(meshconv)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
CONV_JSON = ARTIFACT_DIR / "mesh_convergence_v015.json"
CONV_MD = ARTIFACT_DIR / "mesh_convergence_v015.md"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 200 * 1024


# ---------------------------------------------------------------------------
# Synthetic helpers (pure tests only; never presented as FEMM data)
# ---------------------------------------------------------------------------


def _synthetic_level(
    mesh_mm: float,
    r_ac_ohm: float = 1.001,
    *,
    nodes: int = 1000,
    elements: int = 2000,
    width_mm: float = 10.0,
    thickness_mm: float = 0.5,
    frequency_khz: float = 400.0,
    solved: bool = True,
    passed: bool = True,
) -> dict:
    """Minimal level record with the keys consumed by analyze_mesh_case / summarize / render."""
    cid = meshconv.case_id_for(width_mm, thickness_mm, frequency_khz)
    rid = meshconv.run_id_for(cid, mesh_mm)
    entry = {"run_id": rid, "mesh_copper_mm": mesh_mm}
    if not solved:
        return meshconv.failed_level_record(entry, "analyze", "simulated crash")
    r_dc = 0.003448
    ratio = r_ac_ohm / r_dc
    sym, dow = 2.355339, 4.784565
    return {
        "run_id": rid,
        "mesh_copper_mm": mesh_mm,
        "mesh_air_mm": 0.5,
        "solved": True,
        "mesh": {"nodes": nodes, "elements": elements},
        "circuit": {
            "current": {"re": 1.0, "im": 0.0},
            "voltage": {"re": r_ac_ohm, "im": 0.2},
            "flux_linkage": {"re": 0.1, "im": 0.0},
        },
        "impedance": {"re_ohm": r_ac_ohm, "im_ohm": 0.2, "magnitude_ohm": math.hypot(r_ac_ohm, 0.2), "phase_deg": 0.0},
        "r_dc_ohm": r_dc,
        "r_ac_ohm": r_ac_ohm,
        "x_ohm": 0.2,
        "r_ac_over_r_dc": ratio,
        "one_d": {
            "f_r_symmetric_slab": sym,
            "f_r_dowell_m1": dow,
            "rel_diff_vs_symmetric_slab": (ratio - sym) / sym,
            "rel_diff_vs_dowell_m1": (ratio - dow) / dow,
            "between_1d_brackets": min(sym, dow) < ratio < max(sym, dow),
        },
        "checks": {
            "kcl_current_residual_rel": 1e-12,
            "kcl_block_current_residual_rel": 1e-12,
            "power_identity_rel": 1e-10,
            "vi_consistency_rel": 0.0,
            "block_resistive_loss_w": 0.5 * r_ac_ohm,
            "expected_power_from_circuit_w": 0.5 * r_ac_ohm,
            "finite_positive": bool(passed),
            "r_ac_ge_r_dc": bool(passed),
            "kcl_current_ok": bool(passed),
            "kcl_block_current_ok": bool(passed),
            "power_identity_ok": bool(passed),
            "passed": bool(passed),
        },
        "raw_files": [],
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
        "error": None,
    }


def _synthetic_case(case_id: str, levels: list[dict], *, threshold_rel: float = 0.01, min_levels: int = 3) -> dict:
    analysis = meshconv.analyze_mesh_case(
        levels, threshold_rel=threshold_rel, min_levels=min_levels, planned_levels=len(levels)
    )
    return {"case_id": case_id, "levels": levels, "analysis": analysis}


def _converging_levels() -> list[dict]:
    """Four coarse->fine levels with decreasing R_ac and strictly growing mesh counts."""
    meshes = [0.030, 0.020, 0.012, 0.008]
    nodes = [1200, 2300, 5200, 10500]
    elems = [2400, 4600, 10400, 21000]
    r_acs = [1.0040, 1.0025, 1.0012, 1.0005]
    return [
        _synthetic_level(m, r, nodes=n, elements=e)
        for m, r, n, e in zip(meshes, r_acs, nodes, elems)
    ]


def _synthetic_rec(
    spec: FemmAcFoilSpec,
    r_ac_ohm: float,
    *,
    block_current: complex = 1.0 + 0j,
    current: complex = 1.0 + 0j,
    x_ohm: float = 0.2,
    mesh_mm: float | None = None,
    nodes: int = 1234,
    elements: int = 2345,
    i_res: float = 0.0,
    p_res: float = 1e-10,
) -> dict:
    """Minimal simulate_ac_foil_case() result consumed by build_level_record."""
    z = complex(r_ac_ohm, x_ohm)
    voltage = z * current
    expected_p = 0.5 * (voltage * current.conjugate()).real
    return {
        "mesh_copper_mm": float(mesh_mm if mesh_mm is not None else spec.mesh_copper_m * 1e3),
        "mesh": {"nodes": nodes, "elements": elements},
        "circuit": {
            "current": {"re": current.real, "im": current.imag},
            "voltage": {"re": voltage.real, "im": voltage.imag},
            "flux_linkage": {"re": 0.1 * current.real, "im": 0.1 * current.imag},
        },
        "impedance": {"re_ohm": r_ac_ohm, "im_ohm": x_ohm, "magnitude_ohm": abs(z), "phase_deg": 0.0},
        "losses": {
            "total_current_block_integral": {"re": block_current.real, "im": block_current.imag},
            "resistive_loss_block_integral_w": expected_p,
            "expected_power_from_circuit_w": expected_p,
        },
        "checks": {"current_residual_rel": i_res, "power_identity_rel": p_res},
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


def _minimal_result() -> dict:
    """Small but structurally complete result dict for exercising render_markdown offline."""
    cfg = meshconv.MeshConvergenceConfig()
    plan = meshconv.plan_mesh_runs(cfg)
    levels = _converging_levels()
    case_id = meshconv.case_id_for(10.0, 0.5, 400.0)
    case = {
        "case_id": case_id,
        "case_index": 0,
        "representative": True,
        "width_mm": 10.0,
        "thickness_mm": 0.5,
        "frequency_khz": 400.0,
        "width_m": 10.0e-3,
        "thickness_m": 0.5e-3,
        "frequency_hz": 400.0e3,
        "r_dc_ohm": 0.003448,
        "r_dc_basis": "analytic rho*depth/(w*t) at 0 Hz (rho fixed at 20 degC copper value)",
        "skin_depth_m": 104.4862e-6,
        "penetration_ratio_delta": 4.785322,
        "one_d_reference": {"f_r_symmetric_slab": 2.355339, "f_r_dowell_m1": 4.784565},
        "levels": levels,
        "analysis": meshconv.analyze_mesh_case(
            levels, threshold_rel=cfg.convergence_tol_rel, min_levels=cfg.min_levels,
            planned_levels=len(cfg.mesh_copper_levels_mm),
        ),
    }
    raw_cleanup = {
        "policy": "unit-test only",
        "temp_root": "T",
        "run_dir": "T/run_unit",
        "preexisting_entries_before_run": [],
        "files": [],
        "file_count": 0,
        "total_bytes": 0,
        "all_deleted": True,
        "run_dir_exists_after_cleanup": False,
        "temp_root_removed": True,
        "temp_dir_exists_after_cleanup": False,
        "completed": True,
    }
    summary_raw = {k: v for k, v in raw_cleanup.items() if k != "files"}
    limitations = ["unit-test limitation NOT_RELEASED"]
    summary = meshconv.summarize_convergence(
        [case], threshold_rel=cfg.convergence_tol_rel, min_levels=cfg.min_levels,
        skipped_runs=[], raw_cleanup=summary_raw, limitations=limitations,
    )
    settings = cfg.to_metadata()
    return {
        "schema_version": meshconv.SCHEMA_VERSION,
        "study_id": meshconv.STUDY_ID,
        "kind": meshconv.KIND,
        "status": meshconv.STATUS_VERIFIED,
        "status_meaning": {},
        "metadata": {
            "timestamps_utc": {"started": "2026-01-01T00:00:00+00:00", "finished": "2026-01-01T00:00:10+00:00", "elapsed_s": 10.0},
            "solver": {"name": "FEMM 4.2 unit-test", "pyfemm_version": "0.1.4"},
            "model": {
                "settings": settings,
                "geometry": {"air_box_half_x_mm": 15.0, "air_box_half_y_mm": 10.0, "depth_m": 1.0, "depth_mm": 1000.0},
                "material": {"rho_ohm_m": 1.724e-8, "sigma_ms_per_m": 58.00464037122969, "temperature_c": 20.0, "mu_r": 1.0},
                "excitation": {"current_peak_a": 1.0},
                "solver_settings": {"min_angle_deg": 30.0, "precision": 1e-9},
            },
            "plan": {
                "planned_run_count": len(plan),
                "planned_runs": [],
                "run_order": "case-major, copper mesh coarse->fine within each case",
                "executed_run_ids": [lv["run_id"] for lv in levels],
                "skipped_runs": [],
                "reduced_due_to_time_budget": False,
                "reduction_note": None,
            },
            "reference_artifacts": {
                "foil_scan_v014": {
                    "path": "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json",
                    "read_only": True,
                    "sha256_before": None,
                    "sha256_after": None,
                    "unchanged": False,
                    "overlap_check": {
                        "available": True,
                        "v014_status": "VERIFIED_LIVE_AC",
                        "note": "unit-test overlap only",
                        "cases": [
                            {
                                "case_id": case_id,
                                "run_id": levels[1]["run_id"],
                                "mesh_copper_mm": 0.020,
                                "r_ac_v015_ohm": levels[1]["r_ac_ohm"],
                                "r_ac_v014_ohm": levels[1]["r_ac_ohm"],
                                "rel_diff": 0.0,
                                "nodes_v015": levels[1]["mesh"]["nodes"],
                                "nodes_v014": levels[1]["mesh"]["nodes"],
                                "elements_v015": levels[1]["mesh"]["elements"],
                                "elements_v014": levels[1]["mesh"]["elements"],
                                "mesh_counts_match": True,
                            }
                        ],
                        "max_abs_rel_diff": 0.0,
                        "all_mesh_counts_match": True,
                    },
                }
            },
        },
        "cases": [case],
        "summary": summary,
        "raw_cleanup": raw_cleanup,
        "errors": [],
        "status_rationale": "unit-test rationale",
        "limitations": limitations,
        "artifacts_written": {"json": None, "md": None},
        "timings_s": {"session_enter_s": 0.1, "cases_phase_s": 9.0, "total_s": 10.0},
    }


def _sha256_file(path: Path) -> str:
    import hashlib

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


# ---------------------------------------------------------------------------
# Pure tests: config / plan / spec
# ---------------------------------------------------------------------------


class TestMeshConvergencePlanAndConfig(unittest.TestCase):
    def test_default_config_and_plan_order(self):
        cfg = meshconv.MeshConvergenceConfig()
        self.assertEqual(cfg.cases, ((10.0, 0.5, 400.0), (5.0, 0.5, 400.0)))
        self.assertEqual(cfg.mesh_copper_levels_mm, (0.030, 0.020, 0.012, 0.008))
        self.assertGreaterEqual(len(cfg.mesh_copper_levels_mm), 3)
        self.assertEqual(cfg.mesh_air_mm, 0.5)
        self.assertEqual(cfg.depth_m, 1.0)
        self.assertEqual(cfg.current_peak_a, 1.0)
        self.assertEqual(cfg.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(cfg.temperature_c, 20.0)
        self.assertEqual(cfg.convergence_tol_rel, 0.01)
        self.assertEqual(cfg.min_levels, 3)
        self.assertEqual(cfg.time_budget_s, 210.0)
        self.assertEqual(cfg.case_ids(), ["w10mm_t0p5mm_f400khz", "w5mm_t0p5mm_f400khz"])

        plan = meshconv.plan_mesh_runs(cfg)
        self.assertEqual(len(plan), 8)
        self.assertEqual(len({p["run_id"] for p in plan}), 8)
        self.assertTrue(all(p["frequency_khz"] == 400.0 for p in plan))
        self.assertTrue(all(p["frequency_hz"] == 400000.0 for p in plan))
        # case-major: primary case's four levels first (coarse->fine), then second case
        self.assertEqual([p["case_id"] for p in plan], ["w10mm_t0p5mm_f400khz"] * 4 + ["w5mm_t0p5mm_f400khz"] * 4)
        for base in (0, 4):
            self.assertEqual([p["mesh_copper_mm"] for p in plan[base:base + 4]], [0.030, 0.020, 0.012, 0.008])
            self.assertEqual([p["mesh_index"] for p in plan[base:base + 4]], [0, 1, 2, 3])
        for p in plan:
            self.assertAlmostEqual(p["width_m"], p["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["thickness_m"], p["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["mesh_copper_m"], p["mesh_copper_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["elements_across_thickness"], p["thickness_mm"] / p["mesh_copper_mm"], places=12)
            self.assertEqual(meshconv._safe_tag(p["run_id"]), p["run_id"])
        self.assertEqual(plan[0]["run_id"], "w10mm_t0p5mm_f400khz_mc0p030mm")
        self.assertEqual(plan[7]["run_id"], "w5mm_t0p5mm_f400khz_mc0p008mm")

        meta = cfg.to_metadata()
        self.assertEqual(meta["cases"][0]["case_id"], "w10mm_t0p5mm_f400khz")
        self.assertEqual(meta["cases"][0]["width_mm"], 10.0)
        self.assertEqual(meta["cases"][0]["thickness_mm"], 0.5)
        self.assertEqual(meta["cases"][0]["frequency_khz"], 400.0)
        self.assertEqual(meta["mesh_copper_levels_mm"], [0.030, 0.020, 0.012, 0.008])
        self.assertEqual(meta["mesh_air_mm"], 0.5)
        self.assertEqual(meta["depth_m"], 1.0)
        self.assertEqual(meta["current_peak_a"], 1.0)
        self.assertEqual(meta["convergence_tolerance_rel"], 0.01)

    def test_ids_and_tags(self):
        self.assertEqual(meshconv.case_id_for(10.0, 0.5, 400.0), "w10mm_t0p5mm_f400khz")
        self.assertEqual(meshconv.case_id_for(5.0, 0.5, 400.0), "w5mm_t0p5mm_f400khz")
        self.assertEqual(meshconv.mesh_tag(0.030), "0p030")
        self.assertEqual(meshconv.mesh_tag(0.020), "0p020")
        self.assertEqual(meshconv.mesh_tag(0.012), "0p012")
        self.assertEqual(meshconv.mesh_tag(0.008), "0p008")
        self.assertEqual(meshconv.run_id_for("w10mm_t0p5mm_f400khz", 0.008), "w10mm_t0p5mm_f400khz_mc0p008mm")

    def test_config_validation_rejects_bad_inputs(self):
        bad_kwargs_list = [
            {"cases": ()},
            {"cases": ((10.0, 0.5, 400.0), (5.0, 0.5, 400.0), (20.0, 0.5, 400.0))},  # > 2 cases
            {"cases": ((10.0, 0.5, 400.0), (10.0, 0.5, 400.0))},  # duplicate case
            {"cases": ((10.0, 0.5),)},  # wrong arity
            {"cases": ((-10.0, 0.5, 400.0),)},
            {"cases": ((10.0, 0.5, 0.0),)},
            {"mesh_copper_levels_mm": (0.030, 0.020)},  # fewer than 3 levels
            {"mesh_copper_levels_mm": (0.030, 0.030, 0.012)},  # duplicate level
            {"mesh_copper_levels_mm": (0.008, 0.012, 0.020, 0.030)},  # fine->coarse, must be coarse->fine
            {"mesh_copper_levels_mm": (0.030, 0.020, 0.020, 0.012)},  # not strictly decreasing
            {"mesh_copper_levels_mm": (-0.030, 0.020, 0.012)},
            {"mesh_copper_levels_mm": (0.6, 0.3, 0.1)},  # coarser than the foil thickness
            {"temperature_c": 80.0},  # rho is fixed at 20 degC
            {"convergence_tol_rel": 0.0},
            {"convergence_tol_rel": 1.0},
            {"convergence_tol_rel": float("nan")},
            {"min_levels": 2},
            {"min_levels": 5},  # more than the number of levels
            {"time_budget_s": 0.0},
            {"time_budget_s": float("inf")},
            {"box_half_x_m": 5.05e-3},  # < 0.1 mm clearance for w = 10 mm
            {"box_half_y_m": 0.25005e-3},  # < 0.1 mm clearance for t = 0.5 mm
            {"mesh_air_mm": 20.0},  # larger than the box half-height
        ]
        for kwargs in bad_kwargs_list:
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                meshconv.MeshConvergenceConfig(**kwargs)
        self.assertIsNone(meshconv.MeshConvergenceConfig(time_budget_s=None).time_budget_s)
        one = meshconv.MeshConvergenceConfig(cases=((10.0, 0.5, 400.0),), mesh_copper_levels_mm=(0.04, 0.025, 0.015))
        self.assertEqual(len(meshconv.plan_mesh_runs(one)), 3)
        self.assertEqual(one.min_levels, 3)

    def test_spec_for_run_matches_shared_settings(self):
        cfg = meshconv.MeshConvergenceConfig()
        for entry in meshconv.plan_mesh_runs(cfg):
            spec = meshconv.spec_for_run(cfg, entry)
            self.assertIsInstance(spec, FemmAcFoilSpec)
            self.assertAlmostEqual(spec.width_m, entry["width_m"])
            self.assertAlmostEqual(spec.thickness_m, entry["thickness_m"])
            self.assertAlmostEqual(spec.mesh_copper_m, entry["mesh_copper_m"])
            self.assertAlmostEqual(spec.mesh_copper_coarse_m, entry["mesh_copper_m"])
            self.assertAlmostEqual(spec.mesh_air_m, 0.5e-3)
            self.assertAlmostEqual(spec.depth_m, 1.0)
            self.assertAlmostEqual(spec.rho_ohm_m, 1.724e-8)
            self.assertAlmostEqual(spec.sigma_ms_per_m, 1.0 / 1.724e-8 / 1e6, places=9)
            self.assertEqual(spec.current_peak_a, 1.0)
            self.assertEqual(spec.mu_r, 1.0)
            self.assertEqual(spec.ac_frequencies_hz, (entry["frequency_hz"],))
            self.assertEqual(spec.precision, 1e-9)
            self.assertEqual(spec.min_angle_deg, 30.0)
            self.assertEqual(spec.acsolver, 0)
            self.assertEqual(spec.circuit_name, "foil")
            expected_rdc = 1.724e-8 * 1.0 / (spec.width_m * spec.thickness_m)
            self.assertAlmostEqual(spec.r_dc_analytic_ohm, expected_rdc, places=15)

    def test_cli_parsers(self):
        self.assertEqual(meshconv._parse_cases("10x0.5x400,5x0.5x400"), ((10.0, 0.5, 400.0), (5.0, 0.5, 400.0)))
        self.assertEqual(meshconv._parse_cases("10X0.5X400"), ((10.0, 0.5, 400.0),))
        for bad in ("", "10x400", "ax0.5x400", "10x0.5x400x1"):
            with self.assertRaises(ValueError, msg=bad):
                meshconv._parse_cases(bad)
        self.assertEqual(meshconv._parse_floats("0.030, 0.020,0.012", "x"), (0.03, 0.02, 0.012))
        with self.assertRaises(ValueError):
            meshconv._parse_floats("", "x")
        with self.assertRaises(ValueError):
            meshconv._parse_floats("0.03,abc", "x")


# ---------------------------------------------------------------------------
# Pure tests: deviation arithmetic, per-level checks and record assembly
# ---------------------------------------------------------------------------


class TestPureLevelRecordAndChecks(unittest.TestCase):
    def test_one_d_deviations_match_probe_reference(self):
        ref = ac_reference_factors(FemmAcFoilSpec(), 400e3)
        self.assertAlmostEqual(ref["f_r_symmetric_slab"], 2.355339, places=5)
        self.assertAlmostEqual(ref["f_r_dowell_m1"], 4.784565, places=5)
        dev = meshconv.one_d_deviations(3.698491559424049, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
        self.assertAlmostEqual(dev["rel_diff_vs_symmetric_slab"], (3.698491559424049 - 2.3553389420275503) / 2.3553389420275503, places=12)
        self.assertAlmostEqual(dev["rel_diff_vs_dowell_m1"], (3.698491559424049 - 4.784565390008015) / 4.784565390008015, places=12)
        self.assertTrue(dev["between_1d_brackets"])
        dev2 = meshconv.one_d_deviations(1.4592, 1.0047, 1.0723)  # above both 1-D references
        self.assertFalse(dev2["between_1d_brackets"])
        self.assertGreater(dev2["rel_diff_vs_symmetric_slab"], 0.0)
        self.assertGreater(dev2["rel_diff_vs_dowell_m1"], 0.0)
        dev3 = meshconv.one_d_deviations(0.9, 1.0, 1.2)  # below both
        self.assertFalse(dev3["between_1d_brackets"])
        self.assertAlmostEqual(dev3["rel_diff_vs_symmetric_slab"], -0.1, places=12)
        self.assertAlmostEqual(dev3["rel_diff_vs_dowell_m1"], -0.25, places=12)

    def test_one_d_deviations_rejects_bad_inputs(self):
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                meshconv.one_d_deviations(bad, 1.0, 1.1)
            with self.assertRaises(ValueError):
                meshconv.one_d_deviations(1.0, bad, 1.1)
            with self.assertRaises(ValueError):
                meshconv.one_d_deviations(1.0, 1.0, bad)

    def test_evaluate_level_checks_pass_and_fail(self):
        ok = meshconv.evaluate_level_checks(
            r_ac_ohm=0.006, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=1e-12, kcl_block_current_residual_rel=1e-11, power_identity_rel=1e-10,
        )
        self.assertTrue(ok["passed"])
        for key in ("finite_positive", "r_ac_ge_r_dc", "kcl_current_ok", "kcl_block_current_ok", "power_identity_ok"):
            self.assertTrue(ok[key], key)
        low = meshconv.evaluate_level_checks(
            r_ac_ohm=0.003, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=0.0, kcl_block_current_residual_rel=0.0, power_identity_rel=0.0,
        )
        self.assertFalse(low["r_ac_ge_r_dc"])
        self.assertFalse(low["passed"])
        base = dict(
            r_ac_ohm=0.006, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=0.0, kcl_block_current_residual_rel=0.0, power_identity_rel=0.0,
        )
        cases = {
            "kcl_current_ok": {"kcl_current_residual_rel": 1e-4},
            "kcl_block_current_ok": {"kcl_block_current_residual_rel": 1e-4},
            "power_identity_ok": {"power_identity_rel": 1e-4},
            "finite_positive": {"r_ac_ohm": float("nan")},
        }
        for flag, override in cases.items():
            out = meshconv.evaluate_level_checks(**dict(base, **override))
            self.assertFalse(out[flag], flag)
            self.assertFalse(out["passed"], flag)

    def test_build_level_record_from_synthetic_result(self):
        cfg = meshconv.MeshConvergenceConfig()
        entry = meshconv.plan_mesh_runs(cfg)[1]  # 10 x 0.5 mm, 0.020 mm, 400 kHz
        spec = meshconv.spec_for_run(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        r_ac = 1.5 * r_dc
        # non-trivial complex current phasor: R_ac must come from Re(V/I), not from Re(V)
        current = complex(0.6, 0.8)
        z = complex(r_ac, 0.31)
        rec = _synthetic_rec(spec, r_ac, x_ohm=0.31, current=current, block_current=current * (1.0 + 1e-12))
        lv = meshconv.build_level_record(entry, rec, spec)

        self.assertEqual(lv["run_id"], entry["run_id"])
        self.assertEqual(lv["mesh_copper_mm"], 0.020)
        self.assertEqual(lv["mesh_air_mm"], 0.5)
        self.assertTrue(lv["solved"])
        self.assertAlmostEqual(lv["r_dc_ohm"], r_dc, places=15)
        self.assertAlmostEqual(lv["r_ac_ohm"], r_ac, places=15)
        self.assertAlmostEqual(lv["x_ohm"], 0.31, places=12)
        self.assertAlmostEqual(lv["r_ac_over_r_dc"], 1.5, places=12)
        self.assertAlmostEqual(lv["circuit"]["current"]["re"], 0.6, places=15)
        self.assertAlmostEqual(lv["circuit"]["current"]["im"], 0.8, places=15)
        v = complex(lv["circuit"]["voltage"]["re"], lv["circuit"]["voltage"]["im"])
        i = complex(lv["circuit"]["current"]["re"], lv["circuit"]["current"]["im"])
        self.assertAlmostEqual((v / i).real, lv["r_ac_ohm"], places=12)
        self.assertAlmostEqual((v / i).imag, lv["x_ohm"], places=12)
        self.assertAlmostEqual(abs(v / i), lv["impedance"]["magnitude_ohm"], places=12)
        self.assertAlmostEqual(lv["impedance"]["re_ohm"], lv["r_ac_ohm"], places=15)

        ref = ac_reference_factors(spec, entry["frequency_hz"])
        od = lv["one_d"]
        self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (1.5 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], (1.5 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
        self.assertFalse(od["between_1d_brackets"])  # 1.5 is below both 1-D slab factors (2.355, 4.785)
        mid = meshconv.build_level_record(entry, _synthetic_rec(spec, 3.0 * r_dc, x_ohm=0.31), spec)
        self.assertAlmostEqual(mid["r_ac_over_r_dc"], 3.0, places=12)
        self.assertTrue(mid["one_d"]["between_1d_brackets"])  # 2.355 < 3.0 < 4.785

        chk = lv["checks"]
        self.assertTrue(chk["passed"])
        for flag in ("finite_positive", "r_ac_ge_r_dc", "kcl_current_ok", "kcl_block_current_ok", "power_identity_ok"):
            self.assertTrue(chk[flag], flag)
        self.assertLess(chk["kcl_block_current_residual_rel"], 1e-9)
        self.assertLess(chk["vi_consistency_rel"], 1e-12)
        self.assertAlmostEqual(chk["expected_power_from_circuit_w"], 0.5 * r_ac, places=15)
        self.assertAlmostEqual(chk["block_resistive_loss_w"], 0.5 * r_ac, places=15)
        self.assertEqual(lv["mesh"], {"nodes": 1234, "elements": 2345})
        self.assertEqual(lv["raw_files"], [])
        self.assertIsNone(lv["error"])

        # block-integral current divergence must fail the block-KCL check and the level
        bad = meshconv.build_level_record(entry, _synthetic_rec(spec, r_ac, x_ohm=0.31, current=current, block_current=1.2 * current), spec)
        self.assertAlmostEqual(bad["checks"]["kcl_block_current_residual_rel"], 0.2, places=12)
        self.assertFalse(bad["checks"]["kcl_block_current_ok"])
        self.assertFalse(bad["checks"]["passed"])
        # R_ac below R_dc fails gating
        low = meshconv.build_level_record(entry, _synthetic_rec(spec, 0.5 * r_dc), spec)
        self.assertFalse(low["checks"]["r_ac_ge_r_dc"])
        self.assertFalse(low["checks"]["passed"])
        # solver mesh mismatch is rejected, never silently relabelled
        with self.assertRaises(ValueError):
            meshconv.build_level_record(entry, _synthetic_rec(spec, r_ac, mesh_mm=0.025), spec)
        # failed-level record keeps numeric fields null and records the real error
        failed = meshconv.failed_level_record(entry, "analyze", "simulated crash")
        self.assertFalse(failed["solved"])
        for key in ("mesh", "circuit", "impedance", "r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc", "one_d", "checks", "timings_s"):
            self.assertIsNone(failed[key], key)
        self.assertEqual(failed["raw_files"], [])
        self.assertEqual(failed["error"], {"stage": "analyze", "message": "simulated crash"})


# ---------------------------------------------------------------------------
# Pure tests: multi-level convergence analysis, summary, classification, markdown
# ---------------------------------------------------------------------------


class TestPureMeshConvergenceAnalysis(unittest.TestCase):
    def test_converging_four_levels(self):
        levels = _converging_levels()
        an = meshconv.analyze_mesh_case(levels, threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertEqual(an["levels_planned"], 4)
        self.assertEqual(an["levels_recorded"], 4)
        self.assertEqual(an["levels_solved"], 4)
        self.assertEqual(an["levels_valid"], 4)
        self.assertTrue(an["all_recorded_levels_valid"])
        self.assertEqual(an["mesh_copper_levels_valid_mm"], [0.030, 0.020, 0.012, 0.008])
        self.assertTrue(an["mesh_refinement_effective"])
        self.assertTrue(an["converged"])
        self.assertEqual(an["criteria"]["threshold_rel"], 0.01)
        self.assertEqual(an["criteria"]["min_levels"], 3)

        mg = an["mesh_growth"]
        self.assertEqual(mg, {
            "pairs_checked": 3, "pairs_grown": 3, "nodes_strictly_increasing": True,
            "elements_strictly_increasing": True, "all_pairs_grown": True,
        })

        expected_pairs = [
            (0.030, 0.020, 1200, 2300, 2400, 4600, 1.0040, 1.0025),
            (0.020, 0.012, 2300, 5200, 4600, 10400, 1.0025, 1.0012),
            (0.012, 0.008, 5200, 10500, 10400, 21000, 1.0012, 1.0005),
        ]
        self.assertEqual(len(an["relative_changes"]), 3)
        for rc, (mc, mf, nc, nf, ec, ef, rco, rfi) in zip(an["relative_changes"], expected_pairs):
            self.assertEqual(rc["from_mesh_mm"], mc)
            self.assertEqual(rc["to_mesh_mm"], mf)
            self.assertEqual((rc["from_nodes"], rc["to_nodes"]), (nc, nf))
            self.assertEqual((rc["from_elements"], rc["to_elements"]), (ec, ef))
            self.assertAlmostEqual(rc["nodes_ratio"], nf / nc, places=15)
            self.assertAlmostEqual(rc["elements_ratio"], ef / ec, places=15)
            self.assertAlmostEqual(rc["abs_rel_change"], abs(rfi - rco) / rfi, places=15)
            self.assertAlmostEqual(rc["signed_rel_change"], (rfi - rco) / rfi, places=15)
            self.assertLess(rc["signed_rel_change"], 0.0)  # R_ac decreases as mesh refines here
            self.assertTrue(rc["mesh_grown"])

        ft = an["finest_two"]
        self.assertEqual((ft["from_mesh_mm"], ft["to_mesh_mm"]), (0.012, 0.008))
        self.assertEqual((ft["from_nodes"], ft["to_nodes"]), (5200, 10500))
        self.assertEqual((ft["from_elements"], ft["to_elements"]), (10400, 21000))
        self.assertAlmostEqual(ft["from_r_ac_ohm"], 1.0012, places=15)
        self.assertAlmostEqual(ft["to_r_ac_ohm"], 1.0005, places=15)
        self.assertAlmostEqual(ft["abs_rel_change"], abs(1.0005 - 1.0012) / 1.0005, places=15)
        self.assertAlmostEqual(ft["signed_rel_change"], (1.0005 - 1.0012) / 1.0005, places=15)
        self.assertEqual(ft["threshold_rel"], 0.01)
        self.assertTrue(ft["meets_threshold"])

    def test_order_independent_and_custom_threshold(self):
        levels = _converging_levels()
        base = meshconv.analyze_mesh_case(levels, threshold_rel=0.01, min_levels=3, planned_levels=4)
        shuffled = [levels[2], levels[0], levels[3], levels[1]]
        self.assertEqual(meshconv.analyze_mesh_case(shuffled, threshold_rel=0.01, min_levels=3, planned_levels=4), base)
        # finest-two change is 0.00069965...; a tighter pre-registered threshold must flip the verdict
        tight = meshconv.analyze_mesh_case(levels, threshold_rel=0.0005, min_levels=3, planned_levels=4)
        self.assertTrue(tight["mesh_refinement_effective"])
        self.assertFalse(tight["finest_two"]["meets_threshold"])
        self.assertFalse(tight["converged"])
        self.assertEqual(tight["finest_two"]["threshold_rel"], 0.0005)

    def test_finest_two_above_threshold_is_not_converged(self):
        meshes = [0.030, 0.020, 0.012, 0.008]
        nodes = [1200, 2300, 5200, 10500]
        elems = [2400, 4600, 10400, 21000]
        r_acs = [1.0040, 1.0025, 1.0012, 1.0200]  # jump at the finest level
        levels = [_synthetic_level(m, r, nodes=n, elements=e) for m, r, n, e in zip(meshes, r_acs, nodes, elems)]
        an = meshconv.analyze_mesh_case(levels, threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertTrue(an["mesh_refinement_effective"])
        self.assertFalse(an["finest_two"]["meets_threshold"])
        self.assertFalse(an["converged"])
        self.assertAlmostEqual(an["finest_two"]["abs_rel_change"], abs(1.0200 - 1.0012) / 1.0200, places=15)
        self.assertGreater(an["finest_two"]["abs_rel_change"], 0.01)

    def test_ineffective_mesh_growth_blocks_convergence(self):
        meshes = [0.030, 0.020, 0.012, 0.008]
        nodes = [1200, 1200, 5200, 10500]  # first step: nodes do not grow
        elems = [2400, 4600, 4600, 21000]  # second step: elements do not grow
        r_acs = [1.0040, 1.0025, 1.0012, 1.0005]
        levels = [_synthetic_level(m, r, nodes=n, elements=e) for m, r, n, e in zip(meshes, r_acs, nodes, elems)]
        an = meshconv.analyze_mesh_case(levels, threshold_rel=0.01, min_levels=3, planned_levels=4)
        mg = an["mesh_growth"]
        self.assertEqual(mg["pairs_checked"], 3)
        self.assertEqual(mg["pairs_grown"], 1)
        self.assertFalse(mg["nodes_strictly_increasing"])
        self.assertFalse(mg["elements_strictly_increasing"])
        self.assertFalse(mg["all_pairs_grown"])
        self.assertFalse(an["mesh_refinement_effective"])
        self.assertFalse(an["converged"])
        self.assertEqual([rc["mesh_grown"] for rc in an["relative_changes"]], [False, False, True])
        # finest-two R_ac itself is fine, so this isolates the mesh-growth gate
        self.assertTrue(an["finest_two"]["meets_threshold"])

    def test_too_few_or_invalid_levels(self):
        four = _converging_levels()
        two = [four[1], four[3]]
        an2 = meshconv.analyze_mesh_case(two, threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertEqual(an2["levels_valid"], 2)
        self.assertEqual(an2["mesh_growth"]["pairs_checked"], 1)
        self.assertTrue(an2["mesh_growth"]["all_pairs_grown"])
        self.assertFalse(an2["mesh_refinement_effective"])  # fewer than min_levels valid levels
        self.assertIsNotNone(an2["finest_two"])
        self.assertEqual((an2["finest_two"]["from_mesh_mm"], an2["finest_two"]["to_mesh_mm"]), (0.020, 0.008))
        self.assertFalse(an2["converged"])

        an1 = meshconv.analyze_mesh_case([four[0]], threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertIsNone(an1["finest_two"])
        self.assertEqual(an1["relative_changes"], [])
        self.assertEqual(an1["mesh_growth"]["pairs_checked"], 0)
        self.assertFalse(an1["mesh_growth"]["all_pairs_grown"])
        self.assertFalse(an1["mesh_growth"]["nodes_strictly_increasing"])
        self.assertFalse(an1["mesh_refinement_effective"])
        self.assertFalse(an1["converged"])

        an0 = meshconv.analyze_mesh_case([], threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertEqual(an0["levels_valid"], 0)
        self.assertEqual(an0["mesh_copper_levels_valid_mm"], [])
        self.assertIsNone(an0["finest_two"])
        self.assertFalse(an0["converged"])

        # one failed run among four: still reported, excluded from valid levels, converged=False
        failed = meshconv.failed_level_record({"run_id": four[2]["run_id"], "mesh_copper_mm": 0.012}, "analyze", "simulated crash")
        mixed = [four[0], four[1], failed, four[3]]
        an3 = meshconv.analyze_mesh_case(mixed, threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertEqual(an3["levels_recorded"], 4)
        self.assertEqual(an3["levels_solved"], 3)
        self.assertEqual(an3["levels_valid"], 3)
        self.assertFalse(an3["all_recorded_levels_valid"])
        self.assertTrue(an3["mesh_refinement_effective"])
        self.assertEqual((an3["finest_two"]["from_mesh_mm"], an3["finest_two"]["to_mesh_mm"]), (0.020, 0.008))
        self.assertFalse(an3["converged"])

        # a solved level with failed gating checks is excluded the same way
        bad_pass = copy.deepcopy(four)
        bad_pass[1]["checks"]["passed"] = False
        an4 = meshconv.analyze_mesh_case(bad_pass, threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertEqual(an4["levels_valid"], 3)
        self.assertEqual(an4["levels_solved"], 4)
        self.assertFalse(an4["all_recorded_levels_valid"])
        self.assertFalse(an4["converged"])

    def test_analysis_rejects_bad_inputs(self):
        four = _converging_levels()
        for bad in (0.0, -0.1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                meshconv.analyze_mesh_case(four, threshold_rel=bad)
        with self.assertRaises(ValueError):
            meshconv.analyze_mesh_case(four, min_levels=1)
        dup = [four[1], copy.deepcopy(four[1])]
        with self.assertRaises(ValueError):
            meshconv.analyze_mesh_case(dup)

    def test_summarize_convergence(self):
        lv_a = _converging_levels()
        case_a = _synthetic_case("case_a", lv_a, threshold_rel=0.01, min_levels=3)
        meshes_b = [0.030, 0.020, 0.012]
        nodes_b = [800, 1500, 3100]
        elems_b = [1600, 3000, 6200]
        r_acs_b = [1.50, 1.49, 1.51]  # finest two differ by 1.3245% > 1%
        lv_b = [_synthetic_level(m, r, nodes=n, elements=e, width_mm=5.0) for m, r, n, e in zip(meshes_b, r_acs_b, nodes_b, elems_b)]
        case_b = _synthetic_case("case_b", lv_b, threshold_rel=0.01, min_levels=3)

        skipped = [{"run_id": "x", "case_id": "case_b", "mesh_copper_mm": 0.008, "reason": "time_budget_exceeded_before_start"}]
        raw = {"temp_root": "T", "file_count": 14, "total_bytes": 123, "all_deleted": True}
        lims = ["lim1", "lim2"]
        s = meshconv.summarize_convergence([case_a, case_b], threshold_rel=0.01, min_levels=3, skipped_runs=skipped, raw_cleanup=raw, limitations=lims)
        self.assertEqual(s["cases"], 2)
        self.assertEqual(s["cases_converged"], 1)
        self.assertEqual(s["cases_mesh_refinement_effective"], 2)
        self.assertFalse(s["all_cases_converged"])
        self.assertTrue(s["all_cases_mesh_refinement_effective"])
        self.assertEqual(s["convergence_threshold_rel"], 0.01)
        self.assertAlmostEqual(
            s["max_finest_two_abs_rel_change"],
            max(case_a["analysis"]["finest_two"]["abs_rel_change"], case_b["analysis"]["finest_two"]["abs_rel_change"]),
            places=15,
        )
        a = s["by_case"]["case_a"]
        self.assertEqual(a["mesh_copper_levels_mm"], [0.030, 0.020, 0.012, 0.008])
        self.assertEqual(a["nodes"], [1200, 2300, 5200, 10500])
        self.assertEqual(a["elements"], [2400, 4600, 10400, 21000])
        self.assertEqual(a["r_ac_ohm"], [1.0040, 1.0025, 1.0012, 1.0005])
        self.assertEqual(a["levels_planned"], 4)
        self.assertEqual(a["levels_valid"], 4)
        self.assertEqual((a["finest_two_from_mesh_mm"], a["finest_two_to_mesh_mm"]), (0.012, 0.008))
        self.assertAlmostEqual(a["finest_two_abs_rel_change"], abs(1.0005 - 1.0012) / 1.0005, places=15)
        self.assertTrue(a["meets_threshold"])
        self.assertTrue(a["mesh_refinement_effective"])
        self.assertTrue(a["converged"])
        b = s["by_case"]["case_b"]
        self.assertEqual(b["mesh_copper_levels_mm"], [0.030, 0.020, 0.012])
        self.assertFalse(b["meets_threshold"])
        self.assertTrue(b["mesh_refinement_effective"])
        self.assertFalse(b["converged"])
        self.assertAlmostEqual(b["finest_two_abs_rel_change"], abs(1.51 - 1.49) / 1.51, places=15)

        chk = s["checks"]
        self.assertTrue(chk["all_solved_levels_passed"])
        self.assertEqual(chk["max_kcl_current_residual_rel"], 1e-12)
        self.assertEqual(chk["max_kcl_block_current_residual_rel"], 1e-12)
        self.assertEqual(chk["max_power_identity_rel"], 1e-10)
        self.assertEqual(chk["limits"], {"kcl_current_rel": 1e-5, "kcl_block_current_rel": 1e-5, "power_identity_rel": 1e-5})
        ts = s["timings_s"]
        self.assertEqual(ts["levels_solved"], 7)
        self.assertAlmostEqual(ts["solve_s_sum"], 7 * 0.02, places=12)
        self.assertAlmostEqual(ts["run_total_s_sum"], 7 * 0.03, places=12)
        self.assertAlmostEqual(ts["max_run_total_s"], 0.03, places=12)
        self.assertAlmostEqual(ts["per_case"]["case_a"]["solve_s_sum"], 4 * 0.02, places=12)
        self.assertAlmostEqual(ts["per_case"]["case_b"]["run_total_s_sum"], 3 * 0.03, places=12)
        self.assertEqual(s["skipped_runs"], skipped)
        self.assertEqual(s["raw_cleanup"], raw)
        self.assertEqual(s["limitations"], lims)

        # a case dict without a precomputed analysis is analysed internally
        stripped = [{"case_id": c["case_id"], "levels": c["levels"]} for c in (case_a, case_b)]
        self.assertEqual(meshconv.summarize_convergence(stripped, threshold_rel=0.01, min_levels=3, skipped_runs=skipped, raw_cleanup=raw, limitations=lims), s)

        empty = meshconv.summarize_convergence([])
        self.assertEqual(empty["cases"], 0)
        self.assertFalse(empty["all_cases_converged"])
        self.assertFalse(empty["all_cases_mesh_refinement_effective"])
        self.assertIsNone(empty["max_finest_two_abs_rel_change"])
        self.assertIsNone(empty["checks"]["max_kcl_current_residual_rel"])
        self.assertTrue(empty["checks"]["all_solved_levels_passed"] is False)
        self.assertIsNone(empty["timings_s"]["max_run_total_s"])
        self.assertEqual(empty["by_case"], {})

    def test_classify_convergence_status(self):
        levels = _converging_levels()
        good_an = meshconv.analyze_mesh_case(levels, threshold_rel=0.01, min_levels=3, planned_levels=4)
        self.assertEqual(
            meshconv.classify_convergence_status(levels, [good_an]),
            meshconv.STATUS_VERIFIED,
        )
        self.assertEqual(
            meshconv.classify_convergence_status(levels, [good_an], extra_checks={"all_ok": True}),
            meshconv.STATUS_VERIFIED,
        )
        self.assertEqual(
            meshconv.classify_convergence_status(levels, [good_an], extra_checks={"all_ok": False}),
            meshconv.STATUS_FAILED,
        )
        # a failed level -> FAILED
        bad_levels = copy.deepcopy(levels)
        bad_levels[0]["checks"]["passed"] = False
        self.assertEqual(meshconv.classify_convergence_status(bad_levels, [good_an]), meshconv.STATUS_FAILED)
        failed = meshconv.failed_level_record({"run_id": "r", "mesh_copper_mm": 0.03}, "analyze", "boom")
        self.assertEqual(meshconv.classify_convergence_status(levels + [failed], [good_an]), meshconv.STATUS_FAILED)
        # a converged=False analysis -> FAILED
        not_conv = dict(good_an, converged=False)
        self.assertEqual(meshconv.classify_convergence_status(levels, [not_conv]), meshconv.STATUS_FAILED)
        # missing data / session failure -> UNVERIFIED
        self.assertEqual(meshconv.classify_convergence_status([], [good_an]), meshconv.STATUS_UNVERIFIED)
        self.assertEqual(meshconv.classify_convergence_status(levels, []), meshconv.STATUS_UNVERIFIED)
        self.assertEqual(meshconv.classify_convergence_status(levels, [good_an], session_failed=True), meshconv.STATUS_UNVERIFIED)
        self.assertEqual(meshconv.classify_convergence_status([failed], [good_an], session_failed=True), meshconv.STATUS_UNVERIFIED)
        self.assertIn(meshconv.STATUS_VERIFIED, meshconv.ALLOWED_STATUSES)

    def test_markdown_helpers_and_table_integrity(self):
        self.assertEqual(meshconv._md_cell("|a|b|"), "\\|a\\|b\\|")
        self.assertEqual(meshconv._pct(None), "-")
        self.assertEqual(meshconv._pct(0.00260088), "+0.260%")
        self.assertEqual(meshconv._pct(-0.00260088, 4), "-0.2601%")
        self.assertEqual(meshconv._pct_abs(None), "-")
        self.assertEqual(meshconv._pct_abs(-0.00260088), "0.260%")
        self.assertEqual(meshconv._pct_abs(0.012), "1.200%")
        self.assertEqual(meshconv._sci(None), "-")
        self.assertEqual(meshconv._sci(1.5e-9), "1.50e-09")
        self.assertEqual(meshconv._opt_g(None), "-")
        self.assertEqual(meshconv._opt_g(210.0), "210")
        self.assertEqual(meshconv._finite_opt(None), "-")
        self.assertEqual(meshconv._finite_opt(9.548, ".2f"), "9.55")

        result = _minimal_result()
        md = meshconv.render_markdown(result, json_path="mesh_convergence_v015.json")
        self.assertIn("`VERIFIED_LIVE_AC`", md)
        self.assertIn("unit-test rationale", md)
        self.assertIn("mesh_convergence_v015.json", md)
        self.assertIn("w10mm_t0p5mm_f400khz", md)
        self.assertIn("1%", md)
        self.assertIn("unit-test limitation NOT_RELEASED", md)
        self.assertIn("mesh_refinement_effective=True", md)
        self.assertIn("converged=True", md)
        self.assertIn("全部删除：`True`", md)
        self.assertIn("abs(ΔR_ac)/R_ac(细)", md)
        blocks = _table_blocks(md)
        self.assertGreaterEqual(len(blocks), 4)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


# ---------------------------------------------------------------------------
# Read-only tests of the delivered artifact
# ---------------------------------------------------------------------------


class TestMeshConvergenceArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved real-FEMM convergence artifact from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not CONV_JSON.exists():
            raise unittest.SkipTest(f"mesh convergence artifact not generated yet: {CONV_JSON}")
        cls.data = json.loads(CONV_JSON.read_text(encoding="utf-8"))
        cls.cases = cls.data["cases"]
        cls.by_id = {c["case_id"]: c for c in cls.cases}
        cls.cfg = meshconv.MeshConvergenceConfig()
        cls.plan = meshconv.plan_mesh_runs(cls.cfg)
        cls.plan_by_id = {p["run_id"]: p for p in cls.plan}
        cls.tol = cls.cfg.convergence_tol_rel

    def test_metadata_settings_solver_and_plan(self):
        d = self.data
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["study_id"], "femm_ac_mesh_convergence_v015")
        self.assertEqual(d["kind"], "multi_level_copper_mesh_convergence_femm_2d_planar_ac_magnetics_single_foil")
        self.assertIn(d["status"], meshconv.ALLOWED_STATUSES)
        self.assertEqual(d["status"], meshconv.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(
            set(d),
            {
                "schema_version", "study_id", "kind", "status", "status_meaning", "metadata", "cases",
                "summary", "raw_cleanup", "errors", "status_rationale", "limitations", "artifacts_written", "timings_s",
            },
        )
        self.assertEqual(set(d["status_meaning"]), set(meshconv.ALLOWED_STATUSES))
        meta = d["metadata"]
        self.assertTrue(meta["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(meta["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)
        self.assertGreater(d["timings_s"]["cases_phase_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["total_s"], d["timings_s"]["cases_phase_s"])
        self.assertGreaterEqual(d["timings_s"]["session_enter_s"], 0.0)
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)

        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_MESH_CONVERGENCE")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        self.assertTrue(solver["femm_environment"]["available"])

        model = meta["model"]
        settings = model["settings"]
        # delivered artifact was produced with the script's default configuration
        self.assertEqual(settings, self.cfg.to_metadata())
        self.assertEqual(len(settings["mesh_copper_levels_mm"]), 4)
        self.assertGreaterEqual(len(settings["mesh_copper_levels_mm"]), 3)
        self.assertEqual(settings["mesh_copper_levels_mm"], [0.030, 0.020, 0.012, 0.008])
        self.assertEqual(settings["mesh_air_mm"], 0.5)
        self.assertEqual(settings["depth_m"], 1.0)
        self.assertEqual(settings["current_peak_a"], 1.0)
        self.assertEqual(settings["rho_ohm_m"], 1.724e-8)
        self.assertEqual(settings["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(settings["temperature_c"], 20.0)
        self.assertEqual(settings["convergence_tolerance_rel"], 0.01)
        self.assertEqual(settings["min_levels"], 3)
        self.assertEqual(settings["time_budget_s"], 210.0)
        case_settings = settings["cases"]
        self.assertEqual(len(case_settings), 2)
        self.assertEqual(case_settings[0], {"case_id": "w10mm_t0p5mm_f400khz", "width_mm": 10.0, "thickness_mm": 0.5, "frequency_khz": 400.0})
        self.assertIn(
            {"case_id": "w10mm_t0p5mm_f400khz", "width_mm": 10.0, "thickness_mm": 0.5, "frequency_khz": 400.0},
            case_settings,
        )
        self.assertTrue(all(c["frequency_khz"] == 400.0 for c in case_settings))

        self.assertEqual(model["material"]["rho_ohm_m"], 1.724e-8)
        self.assertAlmostEqual(model["material"]["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertEqual(model["material"]["mu_r"], 1.0)
        self.assertEqual(model["excitation"]["current_peak_a"], 1.0)
        self.assertEqual(model["excitation"]["turns"], 1)
        self.assertAlmostEqual(model["geometry"]["air_box_half_x_mm"], 15.0)
        self.assertAlmostEqual(model["geometry"]["air_box_half_y_mm"], 10.0)
        self.assertEqual(model["geometry"]["depth_m"], 1.0)
        self.assertEqual(model["solver_settings"]["precision"], 1e-9)
        self.assertEqual(model["solver_settings"]["min_angle_deg"], 30.0)
        self.assertEqual(model["solver_settings"]["acsolver"], 0)
        self.assertEqual(model["convergence_criterion"]["threshold_rel"], 0.01)
        self.assertEqual(model["convergence_criterion"]["min_levels"], 3)

        plan = meta["plan"]
        planned_ids = [p["run_id"] for p in self.plan]
        self.assertEqual(plan["planned_run_count"], len(self.plan))
        self.assertEqual([p["run_id"] for p in plan["planned_runs"]], planned_ids)
        self.assertEqual(len(planned_ids), 2 * len(settings["mesh_copper_levels_mm"]))
        self.assertEqual(plan["executed_run_ids"], planned_ids)
        self.assertEqual(plan["skipped_runs"], [])
        self.assertFalse(plan["reduced_due_to_time_budget"])
        self.assertIsNone(plan["reduction_note"])

    def test_cases_levels_complex_vi_and_postchecks(self):
        self.assertEqual(len(self.cases), 2)
        self.assertEqual([c["case_id"] for c in self.cases], ["w10mm_t0p5mm_f400khz", "w5mm_t0p5mm_f400khz"])
        self.assertTrue(self.cases[0]["representative"])
        for idx, c in enumerate(self.cases):
            cid = c["case_id"]
            self.assertEqual(c["case_index"], idx)
            self.assertAlmostEqual(c["width_m"], c["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["thickness_m"], c["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["frequency_hz"], c["frequency_khz"] * 1e3, places=9)
            self.assertEqual(c["frequency_khz"], 400.0)
            self.assertEqual(cid, meshconv.case_id_for(c["width_mm"], c["thickness_mm"], c["frequency_khz"]))

            entry0 = next(p for p in self.plan if p["case_id"] == cid)
            spec = meshconv.spec_for_run(self.cfg, entry0)
            ref = ac_reference_factors(spec, c["frequency_hz"])
            self.assertAlmostEqual(c["r_dc_ohm"], spec.r_dc_analytic_ohm, places=15)
            self.assertAlmostEqual(c["r_dc_ohm"], 1.724e-8 * 1.0 / (c["width_m"] * c["thickness_m"]), places=15)
            self.assertAlmostEqual(c["skin_depth_m"], ref["skin_depth_m"], delta=1e-15)
            self.assertAlmostEqual(c["penetration_ratio_delta"], ref["penetration_ratio_delta"], places=12)
            self.assertAlmostEqual(c["one_d_reference"]["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(c["one_d_reference"]["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)

            levels = c["levels"]
            self.assertEqual(len(levels), len(self.cfg.mesh_copper_levels_mm), cid)
            self.assertEqual([lv["mesh_copper_mm"] for lv in levels], [0.030, 0.020, 0.012, 0.008], cid)
            prev_nodes = prev_elems = 0
            for lv in levels:
                rid = lv["run_id"]
                self.assertEqual(rid, meshconv.run_id_for(cid, lv["mesh_copper_mm"]), rid)
                self.assertIn(rid, self.plan_by_id)
                self.assertEqual(lv["mesh_air_mm"], 0.5, rid)
                self.assertTrue(lv["solved"], rid)
                self.assertIsNone(lv["error"], rid)
                nodes, elems = lv["mesh"]["nodes"], lv["mesh"]["elements"]
                self.assertIsInstance(nodes, int, rid)
                self.assertIsInstance(elems, int, rid)
                self.assertGreater(nodes, 1000, rid)
                self.assertGreater(elems, nodes, rid)
                self.assertGreater(nodes, prev_nodes, rid)  # strictly growing within the case
                self.assertGreater(elems, prev_elems, rid)
                prev_nodes, prev_elems = nodes, elems

                # complex V/I read-back: R_ac = Re(V/I) with |I| = 1 A peak
                cur = complex(lv["circuit"]["current"]["re"], lv["circuit"]["current"]["im"])
                volts = complex(lv["circuit"]["voltage"]["re"], lv["circuit"]["voltage"]["im"])
                flux = complex(lv["circuit"]["flux_linkage"]["re"], lv["circuit"]["flux_linkage"]["im"])
                self.assertTrue(all(math.isfinite(x) for x in (cur.real, cur.imag, volts.real, volts.imag, flux.real, flux.imag)), rid)
                self.assertAlmostEqual(abs(cur), 1.0, places=9, msg=rid)
                z = volts / cur
                self.assertAlmostEqual(lv["impedance"]["re_ohm"], z.real, delta=1e-12 + 1e-9 * abs(z.real), msg=rid)
                self.assertAlmostEqual(lv["impedance"]["im_ohm"], z.imag, delta=1e-12 + 1e-9 * abs(z.imag), msg=rid)
                self.assertAlmostEqual(lv["r_ac_ohm"], z.real, delta=1e-12 + 1e-9 * abs(z.real), msg=rid)
                self.assertAlmostEqual(lv["x_ohm"], z.imag, delta=1e-12 + 1e-9 * abs(z.imag), msg=rid)
                self.assertAlmostEqual(lv["impedance"]["magnitude_ohm"], abs(z), delta=1e-12 + 1e-9 * abs(z), msg=rid)
                self.assertAlmostEqual(lv["impedance"]["phase_deg"], math.degrees(math.atan2(z.imag, z.real)), places=9, msg=rid)
                for key in ("r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc"):
                    v = lv[key]
                    self.assertIsInstance(v, (int, float), f"{rid}:{key}")
                    self.assertTrue(math.isfinite(v) and v > 0, f"{rid}:{key}={v!r}")
                self.assertAlmostEqual(lv["r_dc_ohm"], c["r_dc_ohm"], places=15, msg=rid)
                self.assertAlmostEqual(lv["r_ac_over_r_dc"], lv["r_ac_ohm"] / lv["r_dc_ohm"], delta=1e-9, msg=rid)
                self.assertGreaterEqual(lv["r_ac_ohm"], lv["r_dc_ohm"], rid)
                self.assertGreater(lv["r_ac_over_r_dc"], 1.001, rid)

                # 1-D references and signed deviations re-derived independently
                od = lv["one_d"]
                self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12, msg=rid)
                self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12, msg=rid)
                dev = meshconv.one_d_deviations(lv["r_ac_over_r_dc"], od["f_r_symmetric_slab"], od["f_r_dowell_m1"])
                self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], dev["rel_diff_vs_symmetric_slab"], places=12, msg=rid)
                self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], dev["rel_diff_vs_dowell_m1"], places=12, msg=rid)
                self.assertEqual(od["between_1d_brackets"], dev["between_1d_brackets"], rid)
                self.assertAlmostEqual(
                    od["rel_diff_vs_symmetric_slab"],
                    (lv["r_ac_over_r_dc"] - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"],
                    places=12, msg=rid,
                )

                # gating post-checks
                chk = lv["checks"]
                self.assertTrue(chk["finite_positive"], rid)
                self.assertTrue(chk["r_ac_ge_r_dc"], rid)
                self.assertTrue(chk["kcl_current_ok"], rid)
                self.assertTrue(chk["kcl_block_current_ok"], rid)
                self.assertTrue(chk["power_identity_ok"], rid)
                self.assertTrue(chk["passed"], rid)
                self.assertGreaterEqual(chk["kcl_current_residual_rel"], 0.0)
                self.assertGreaterEqual(chk["kcl_block_current_residual_rel"], 0.0)
                self.assertGreaterEqual(chk["power_identity_rel"], 0.0)
                self.assertLessEqual(chk["kcl_current_residual_rel"], 1e-5, rid)
                self.assertLessEqual(chk["kcl_block_current_residual_rel"], 1e-5, rid)
                self.assertLessEqual(chk["power_identity_rel"], 1e-5, rid)
                self.assertAlmostEqual(chk["kcl_current_residual_rel"], abs(cur - 1.0) / 1.0, places=12, msg=rid)
                block_cur = complex(lv["circuit"]["current"]["re"], lv["circuit"]["current"]["im"])
                self.assertAlmostEqual(chk["kcl_block_current_residual_rel"], abs(block_cur - cur) / abs(cur), places=9, msg=rid)
                self.assertLessEqual(chk["vi_consistency_rel"], 1e-12, rid)
                expected_p = 0.5 * (volts * cur.conjugate()).real  # time-average for peak-current excitation
                self.assertAlmostEqual(chk["expected_power_from_circuit_w"], expected_p, delta=1e-15 + 1e-9 * abs(expected_p), msg=rid)
                self.assertAlmostEqual(chk["block_resistive_loss_w"], expected_p, delta=1e-15 + 1e-5 * abs(expected_p), msg=rid)
                self.assertAlmostEqual(chk["expected_power_from_circuit_w"], 0.5 * lv["r_ac_ohm"], delta=1e-12 + 1e-9 * lv["r_ac_ohm"], msg=rid)
                rel_p = abs(chk["block_resistive_loss_w"] - chk["expected_power_from_circuit_w"]) / chk["expected_power_from_circuit_w"]
                self.assertAlmostEqual(chk["power_identity_rel"], rel_p, delta=1e-9 + 1e-6 * rel_p, msg=rid)

                t = lv["timings_s"]
                for k in ("setup", "solve", "total"):
                    self.assertTrue(math.isfinite(t[k]) and t[k] > 0, f"{rid}:{k}")
                self.assertGreaterEqual(t["total"], t["solve"], rid)
                self.assertEqual(len(lv["raw_files"]), 2, rid)

    def test_analysis_recomputed_and_convergence(self):
        tol = self.tol
        for c in self.cases:
            cid = c["case_id"]
            levels = c["levels"]
            recomputed = meshconv.analyze_mesh_case(
                levels, threshold_rel=tol, min_levels=self.cfg.min_levels, planned_levels=len(self.cfg.mesh_copper_levels_mm)
            )
            self.assertEqual(recomputed, c["analysis"], cid)
            an = c["analysis"]
            self.assertEqual(an["levels_planned"], 4, cid)
            self.assertEqual(an["levels_recorded"], 4, cid)
            self.assertEqual(an["levels_solved"], 4, cid)
            self.assertEqual(an["levels_valid"], 4, cid)
            self.assertTrue(an["all_recorded_levels_valid"], cid)
            self.assertTrue(an["mesh_refinement_effective"], cid)
            self.assertTrue(an["converged"], cid)
            self.assertEqual(an["mesh_growth"]["pairs_checked"], 3, cid)
            self.assertEqual(an["mesh_growth"]["pairs_grown"], 3, cid)
            self.assertTrue(an["mesh_growth"]["nodes_strictly_increasing"], cid)
            self.assertTrue(an["mesh_growth"]["elements_strictly_increasing"], cid)

            # independent re-derivation of every adjacent relative change
            self.assertEqual(len(an["relative_changes"]), 3, cid)
            for rc, coarse, fine in zip(an["relative_changes"], levels, levels[1:]):
                self.assertEqual(rc["from_mesh_mm"], coarse["mesh_copper_mm"], cid)
                self.assertEqual(rc["to_mesh_mm"], fine["mesh_copper_mm"], cid)
                self.assertEqual(rc["from_nodes"], coarse["mesh"]["nodes"], cid)
                self.assertEqual(rc["to_nodes"], fine["mesh"]["nodes"], cid)
                self.assertEqual(rc["from_elements"], coarse["mesh"]["elements"], cid)
                self.assertEqual(rc["to_elements"], fine["mesh"]["elements"], cid)
                self.assertAlmostEqual(rc["nodes_ratio"], fine["mesh"]["nodes"] / coarse["mesh"]["nodes"], places=12, msg=cid)
                self.assertAlmostEqual(rc["elements_ratio"], fine["mesh"]["elements"] / coarse["mesh"]["elements"], places=12, msg=cid)
                self.assertAlmostEqual(rc["abs_rel_change"], abs(fine["r_ac_ohm"] - coarse["r_ac_ohm"]) / fine["r_ac_ohm"], places=15, msg=cid)
                self.assertAlmostEqual(rc["signed_rel_change"], (fine["r_ac_ohm"] - coarse["r_ac_ohm"]) / fine["r_ac_ohm"], places=15, msg=cid)
                self.assertTrue(rc["mesh_grown"], cid)
            ft = an["finest_two"]
            self.assertEqual((ft["from_mesh_mm"], ft["to_mesh_mm"]), (0.012, 0.008), cid)
            self.assertEqual(ft["from_r_ac_ohm"], levels[2]["r_ac_ohm"], cid)
            self.assertEqual(ft["to_r_ac_ohm"], levels[3]["r_ac_ohm"], cid)
            self.assertAlmostEqual(ft["abs_rel_change"], abs(levels[3]["r_ac_ohm"] - levels[2]["r_ac_ohm"]) / levels[3]["r_ac_ohm"], places=15, msg=cid)
            self.assertEqual(ft["threshold_rel"], 0.01, cid)
            self.assertLessEqual(ft["abs_rel_change"], 0.01, cid)  # pre-registered <= 1% threshold
            self.assertTrue(ft["meets_threshold"], cid)

    def test_summary_recomputed(self):
        d = self.data
        cases_re = []
        for c in self.cases:
            c2 = dict(c)
            c2["analysis"] = meshconv.analyze_mesh_case(
                c["levels"], threshold_rel=self.tol, min_levels=self.cfg.min_levels,
                planned_levels=len(self.cfg.mesh_copper_levels_mm),
            )
            cases_re.append(c2)
        summary_raw = {k: v for k, v in d["raw_cleanup"].items() if k != "files"}
        recomputed = meshconv.summarize_convergence(
            cases_re, threshold_rel=self.tol, min_levels=self.cfg.min_levels,
            skipped_runs=d["metadata"]["plan"]["skipped_runs"], raw_cleanup=summary_raw, limitations=d["limitations"],
        )
        self.assertEqual(recomputed, d["summary"])

        s = d["summary"]
        self.assertEqual(s["cases"], 2)
        self.assertEqual(s["cases_converged"], 2)
        self.assertEqual(s["cases_mesh_refinement_effective"], 2)
        self.assertTrue(s["all_cases_converged"])
        self.assertTrue(s["all_cases_mesh_refinement_effective"])
        self.assertEqual(s["convergence_threshold_rel"], 0.01)
        per_case_ft = [c["analysis"]["finest_two"]["abs_rel_change"] for c in self.cases]
        self.assertAlmostEqual(s["max_finest_two_abs_rel_change"], max(per_case_ft), places=15)
        self.assertLessEqual(s["max_finest_two_abs_rel_change"], 0.01)
        self.assertTrue(all(v <= 0.01 for v in per_case_ft))
        for c in self.cases:
            entry = s["by_case"][c["case_id"]]
            self.assertEqual(entry["levels_planned"], 4)
            self.assertEqual(entry["levels_recorded"], 4)
            self.assertEqual(entry["levels_solved"], 4)
            self.assertEqual(entry["levels_valid"], 4)
            self.assertEqual(entry["mesh_copper_levels_mm"], [0.030, 0.020, 0.012, 0.008])
            self.assertEqual(entry["nodes"], [lv["mesh"]["nodes"] for lv in c["levels"]])
            self.assertEqual(entry["elements"], [lv["mesh"]["elements"] for lv in c["levels"]])
            self.assertEqual(entry["r_ac_ohm"], [lv["r_ac_ohm"] for lv in c["levels"]])
            self.assertEqual(entry["r_ac_over_r_dc"], [lv["r_ac_over_r_dc"] for lv in c["levels"]])
            self.assertEqual(entry["finest_two_from_mesh_mm"], 0.012)
            self.assertEqual(entry["finest_two_to_mesh_mm"], 0.008)
            self.assertAlmostEqual(entry["finest_two_abs_rel_change"], c["analysis"]["finest_two"]["abs_rel_change"], places=15)
            self.assertTrue(entry["meets_threshold"])
            self.assertTrue(entry["mesh_refinement_effective"])
            self.assertTrue(entry["converged"])
        self.assertEqual(s["skipped_runs"], [])
        self.assertEqual(s["raw_cleanup"], summary_raw)
        self.assertEqual(s["limitations"], d["limitations"])
        self.assertGreaterEqual(len(d["limitations"]), 6)
        self.assertTrue(any("NOT_RELEASED" in lim for lim in d["limitations"]))
        self.assertTrue(any("NOT part of this convergence study" in lim for lim in d["limitations"]))

        all_levels = [lv for c in self.cases for lv in c["levels"]]
        chk = s["checks"]
        self.assertTrue(chk["all_solved_levels_passed"])
        self.assertEqual(chk["max_kcl_current_residual_rel"], max(lv["checks"]["kcl_current_residual_rel"] for lv in all_levels))
        self.assertEqual(chk["max_kcl_block_current_residual_rel"], max(lv["checks"]["kcl_block_current_residual_rel"] for lv in all_levels))
        self.assertEqual(chk["max_power_identity_rel"], max(lv["checks"]["power_identity_rel"] for lv in all_levels))
        self.assertEqual(chk["max_vi_consistency_rel"], max(lv["checks"]["vi_consistency_rel"] for lv in all_levels))
        self.assertEqual(chk["limits"], {"kcl_current_rel": 1e-5, "kcl_block_current_rel": 1e-5, "power_identity_rel": 1e-5})
        self.assertLessEqual(chk["max_kcl_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        ts = s["timings_s"]
        self.assertEqual(ts["levels_solved"], 8)
        self.assertAlmostEqual(ts["solve_s_sum"], sum(lv["timings_s"]["solve"] for lv in all_levels), places=9)
        self.assertAlmostEqual(ts["run_total_s_sum"], sum(lv["timings_s"]["total"] for lv in all_levels), places=9)
        self.assertAlmostEqual(ts["max_run_total_s"], max(lv["timings_s"]["total"] for lv in all_levels), places=12)
        self.assertLess(ts["run_total_s_sum"], 180.0)  # case-phase stays well inside the 3 min time box
        for c in self.cases:
            self.assertAlmostEqual(ts["per_case"][c["case_id"]]["solve_s_sum"], sum(lv["timings_s"]["solve"] for lv in c["levels"]), places=9)
            self.assertAlmostEqual(ts["per_case"][c["case_id"]]["run_total_s_sum"], sum(lv["timings_s"]["total"] for lv in c["levels"]), places=9)

    def test_raw_cleanup_and_artifacts(self):
        raw = self.data["raw_cleanup"]
        n_levels = sum(len(c["levels"]) for c in self.cases)
        self.assertEqual(n_levels, 8)
        self.assertEqual(raw["file_count"], 2 * n_levels)
        self.assertEqual(len(raw["files"]), 2 * n_levels)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 1_000_000)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        self.assertTrue(str(raw["temp_root"]).startswith(r"D:\Temp\19863\opencode\femm_ac_mesh_conv_tmp"))

        names = [f["name"] for f in raw["files"]]
        self.assertEqual(len(set(names)), 2 * n_levels)
        manifest = {f["name"]: f for f in raw["files"]}
        self.assertEqual({Path(n).suffix for n in names}, {".fem", ".ans"})
        self.assertEqual(sum(1 for n in names if n.endswith(".fem")), n_levels)
        self.assertEqual(sum(1 for n in names if n.endswith(".ans")), n_levels)
        for f in raw["files"]:
            self.assertGreater(f["bytes"], 0, f["name"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["name"])
            self.assertTrue(f["deleted"], f["name"])

        total_from_levels = 0
        for c in self.cases:
            for lv in c["levels"]:
                rid = lv["run_id"]
                self.assertEqual({f["name"] for f in lv["raw_files"]}, {f"{rid}.fem", f"{rid}.ans"})
                for f in lv["raw_files"]:
                    self.assertEqual(f, manifest[f["name"]])
                    self.assertTrue(f["deleted"])
                    total_from_levels += int(f["bytes"])
        self.assertEqual(total_from_levels, raw["total_bytes"])
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertFalse(Path(raw["temp_root"]).exists())

        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        self.assertLess(CONV_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(CONV_MD.stat().st_size, 64 * 1024)

        aw = self.data["artifacts_written"]
        self.assertEqual(str(aw["json"]).replace("\\", "/").rsplit("/", 1)[-1], "mesh_convergence_v015.json")
        self.assertEqual(str(aw["md"]).replace("\\", "/").rsplit("/", 1)[-1], "mesh_convergence_v015.md")

    def test_v014_reference_unchanged_and_overlap(self):
        vref = self.data["metadata"]["reference_artifacts"]["foil_scan_v014"]
        self.assertTrue(vref["read_only"])
        self.assertTrue(vref["unchanged"])
        self.assertEqual(vref["sha256_before"], vref["sha256_after"])
        if V014_JSON.exists():
            self.assertEqual(vref["sha256_after"], _sha256_file(V014_JSON))
            v014 = json.loads(V014_JSON.read_text(encoding="utf-8"))
        else:
            self.skipTest(f"V0.1.4 reference artifact missing: {V014_JSON}")
        v014_by_id = {c["case_id"]: c for c in v014["cases"] if c.get("solved") is True}
        ov = vref["overlap_check"]
        self.assertTrue(ov["available"])
        self.assertEqual(ov["v014_status"], v014["status"])
        self.assertEqual(len(ov["cases"]), 2)
        executed = set(self.data["metadata"]["plan"]["executed_run_ids"])
        max_rel = 0.0
        for item in ov["cases"]:
            cid = item["case_id"]
            self.assertIn(item["run_id"], executed)
            c = self.by_id[cid]
            lv = next(l for l in c["levels"] if l["run_id"] == item["run_id"])
            v = v014_by_id[cid]
            self.assertEqual(item["mesh_copper_mm"], 0.02)
            self.assertAlmostEqual(item["mesh_copper_mm"], v["mesh_copper_mm"], places=12)
            self.assertAlmostEqual(item["r_ac_v015_ohm"], lv["r_ac_ohm"], places=15)
            self.assertAlmostEqual(item["r_ac_v014_ohm"], v["r_ac_ohm"], places=15)
            rel = (lv["r_ac_ohm"] - v["r_ac_ohm"]) / v["r_ac_ohm"]
            self.assertAlmostEqual(item["rel_diff"], rel, places=12)
            self.assertAlmostEqual(item["rel_diff"], 0.0, places=9)  # same model + mesh reproduces v014
            self.assertEqual(item["nodes_v015"], lv["mesh"]["nodes"])
            self.assertEqual(item["elements_v015"], lv["mesh"]["elements"])
            self.assertEqual(item["nodes_v014"], v["mesh"]["nodes"])
            self.assertEqual(item["elements_v014"], v["mesh"]["elements"])
            self.assertTrue(item["mesh_counts_match"])
            self.assertEqual(lv["mesh"]["nodes"], v["mesh"]["nodes"])
            self.assertEqual(lv["mesh"]["elements"], v["mesh"]["elements"])
            max_rel = max(max_rel, abs(rel))
        self.assertAlmostEqual(ov["max_abs_rel_diff"], max_rel, places=12)
        self.assertLess(ov["max_abs_rel_diff"], 1e-9)
        self.assertTrue(ov["all_mesh_counts_match"])

    def test_markdown_matches_json(self):
        md = CONV_MD.read_text(encoding="utf-8")
        d = self.data
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("mesh_convergence_v015.json", md)
        for c in self.cases:
            self.assertIn(c["case_id"], md)
            for lv in c["levels"]:
                self.assertIn(f"| {lv['mesh_copper_mm']:g} |", md)
        raw = d["raw_cleanup"]
        self.assertIn(str(raw["total_bytes"]), md)
        self.assertIn(f"{raw['file_count']} 个 .fem/.ans", md)
        self.assertIn(f"全部删除：`{raw['all_deleted']}`", md)
        self.assertIn(f"临时根目录已删除：`{raw['temp_root_removed']}`", md)
        self.assertIn("all_cases_converged=True", md)
        self.assertIn("网格增长有效", md)
        self.assertIn("1%", md)
        self.assertIn("abs(ΔR_ac)/R_ac(细)", md)
        self.assertIn("foil_scan_v014", md)
        for lim in d["limitations"]:
            self.assertIn(lim, md)
        blocks = _table_blocks(md)
        self.assertGreaterEqual(len(blocks), 4)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


# ---------------------------------------------------------------------------
# Opt-in live run (never writes into artifacts/)
# ---------------------------------------------------------------------------


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_MESH_CONVERGENCE") == "1",
    "set PMDOS_RUN_FEMM_AC_MESH_CONVERGENCE=1 to run the real FEMM copper-mesh convergence study",
)
class TestMeshConvergenceLiveOptIn(unittest.TestCase):
    def test_real_femm_mesh_convergence_runs_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = meshconv.DEFAULT_TEMP_ROOT
        base_existed = base.exists()
        base.mkdir(parents=True, exist_ok=True)
        run_tmp = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        try:
            before = sorted(p.name for p in ARTIFACT_DIR.iterdir()) if ARTIFACT_DIR.exists() else []
            res = meshconv.run_mesh_convergence(temp_root=run_tmp, write_artifacts=False)
            self.assertEqual(res["status"], meshconv.STATUS_VERIFIED, res.get("errors"))
            self.assertEqual(res["errors"], [])
            self.assertEqual(res["summary"]["cases"], 2)
            self.assertEqual(res["summary"]["cases_converged"], 2)
            self.assertTrue(res["summary"]["all_cases_converged"])
            self.assertEqual(len(res["metadata"]["plan"]["executed_run_ids"]), 8)
            self.assertTrue(res["raw_cleanup"]["all_deleted"])
            self.assertEqual(res["raw_cleanup"]["file_count"], 16)
            self.assertTrue(res["raw_cleanup"]["completed"])
            self.assertFalse(Path(res["raw_cleanup"]["run_dir"]).exists())
            self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
            for c in res["cases"]:
                self.assertTrue(c["analysis"]["mesh_refinement_effective"])
                self.assertTrue(c["analysis"]["converged"])
                self.assertLessEqual(c["analysis"]["finest_two"]["abs_rel_change"], 0.01)
            after = sorted(p.name for p in ARTIFACT_DIR.iterdir()) if ARTIFACT_DIR.exists() else []
            self.assertEqual(before, after)  # live test never writes into artifacts/
        finally:
            shutil.rmtree(run_tmp, ignore_errors=True)
            if not base_existed and base.exists() and not any(base.iterdir()):
                try:
                    base.rmdir()  # leave no empty temp root behind
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()
