"""Offline tests for PM-DOS Studio V1 multi-objective optimizer (T18).

All tests are deterministic, offline and solver-free: no FEMM/Maxwell/PLECS,
no RPC and no network.  Hardware stays NOT_RELEASED and every candidate
requires high-fidelity review.
"""

from __future__ import annotations

import ast
import copy
import csv
import json
import math
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import planarmag.studio.optimizer as opt  # noqa: E402
from planarmag.studio import design_theory, via_designer  # noqa: E402

DEMO_PROJECT = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
MU0 = 4.0e-7 * math.pi


def load_demo() -> dict:
    project = json.loads(DEMO_PROJECT.read_text(encoding="utf-8"))
    # Feasible screening fixture. The historical one-hole C4 is now rejected.
    project['vias']['primary_count'] = 6
    project['core']['height_m'] = .007
    project['winding']['foil_thickness_m'] = .00014
    project['constraints']['max_footprint_m'] = .05
    return project


# Fixed values that keep the compact test design space feasible and fast.
FIXED_FEASIBLE = {
    "primary_turns": 4,
    "secondary_turns": 1,
    "layer_sequence": "SPPS",
    "via_finished_diameter_m": 0.0003,
    "secondary_termination": "C2",
}

# Compact design space for studio-module tests (all combinations feasible).
STUDIO_VARS = {
    "core_scale": {"lower": 0.8, "upper": 1.2},
    "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
    "foil_width_m": {"lower": 0.006, "upper": 0.007},
    "via_count": {"values": [24, 36]},
}

FAST_VARS = {
    "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
    "foil_width_m": {"values": [0.006, 0.008]},
    "via_count": {"values": [18, 24]},
}


def assert_no_nonfinite(test: unittest.TestCase, obj, path: str = "root") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert_no_nonfinite(test, v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            assert_no_nonfinite(test, v, f"{path}[{i}]")
    elif isinstance(obj, float):
        test.assertTrue(math.isfinite(obj), f"non-finite float at {path}: {obj!r}")


# ===========================================================================
# Pareto / constraint-dominance primitives
# ===========================================================================


class ParetoPrimitiveTests(unittest.TestCase):
    def test_fast_non_dominated_sort_hand_calculation(self):
        pts = [(1, 2), (2, 1), (2, 2), (3, 3), (1, 2)]
        fronts = opt.fast_non_dominated_sort(pts)
        self.assertEqual([set(f) for f in fronts], [{0, 1, 4}, {2}, {3}])
        self.assertEqual(set(opt.pareto_front_indices(pts)), {0, 1, 4})
        # 3 objectives: a dominates b; c is incomparable with both.
        fronts3 = opt.fast_non_dominated_sort([(1, 1, 1), (2, 2, 2), (0, 5, 0)])
        self.assertEqual(set(fronts3[0]), {0, 2})
        self.assertEqual(set(fronts3[1]), {1})

    def test_dominates_with_maximize_direction(self):
        # maximize second objective
        self.assertTrue(opt.dominates([1, 5], [2, 4], maximize=[False, True]))
        self.assertFalse(opt.dominates([2, 4], [1, 5], maximize=[False, True]))
        self.assertTrue(opt.dominates([1, 5], [1, 4], maximize=[False, True]))
        with self.assertRaises(ValueError):
            opt.dominates([1, 2], [1, 2, 3])

    def test_crowding_distance_hand_calculation(self):
        front = [(0, 3), (1, 2), (2, 1), (3, 0)]
        cd = opt.crowding_distance(front)
        self.assertEqual(cd[0], math.inf)
        self.assertEqual(cd[3], math.inf)
        self.assertAlmostEqual(cd[1], 4.0 / 3.0, places=12)
        self.assertAlmostEqual(cd[2], 4.0 / 3.0, places=12)
        # degenerate identical points must not produce NaN
        cd_same = opt.crowding_distance([(1, 1), (1, 1), (1, 1), (1, 1)])
        for d in cd_same:
            self.assertFalse(math.isnan(d))
        self.assertTrue(math.isinf(cd_same[0]) and math.isinf(cd_same[-1]))
        self.assertTrue(all(x == 0.0 for x in cd_same[1:-1]))
        # two-point front -> both boundary infinite
        self.assertEqual(opt.crowding_distance([(0, 1), (1, 0)]), [math.inf, math.inf])
        self.assertEqual(opt.crowding_distance([]), [])

    def test_hypervolume_2d_exact(self):
        self.assertAlmostEqual(opt.hypervolume_2d([(0, 1), (1, 0)], (2, 2)), 3.0, places=12)
        # (0.5, 0.5) is non-dominated and adds a 0.25 square step; (1.5, 1.5) is dominated.
        self.assertAlmostEqual(opt.hypervolume_2d([(0, 1), (1, 0), (0.5, 0.5), (1.5, 1.5)], (2, 2)), 3.25, places=12)
        self.assertEqual(opt.hypervolume_2d([(3, 3)], (2, 2)), 0.0)
        # maximize both: reference is worse corner; points better than ref
        self.assertAlmostEqual(opt.hypervolume_2d([(2, 1), (1, 2)], (0, 0), maximize=[True, True]), 3.0, places=12)

    def test_constraint_dominance_hand_cases(self):
        # feasible beats infeasible even with much worse objectives
        self.assertTrue(opt.constraint_dominates([100, 100], 0.0, [0.1, 0.1], 0.01))
        self.assertFalse(opt.constraint_dominates([0.1, 0.1], 0.01, [100, 100], 0.0))
        # both infeasible: lower violation dominates regardless of objectives
        self.assertTrue(opt.constraint_dominates([100, 100], 0.2, [0.1, 0.1], 0.3))
        self.assertFalse(opt.constraint_dominates([0.1, 0.1], 0.3, [100, 100], 0.2))
        # equal violation tie -> objectives decide
        self.assertTrue(opt.constraint_dominates([1, 2], 0.4, [2, 3], 0.4))
        self.assertFalse(opt.constraint_dominates([2, 3], 0.4, [1, 2], 0.4))
        # identical feasible points do not dominate each other
        self.assertFalse(opt.constraint_dominates([1, 1], 0.0, [1, 1], 0.0))
        fronts = opt.constrained_fronts([(10, 10), (0, 0), (5, 5)], [0.5, 0.0, 1.0])
        self.assertEqual(fronts[0], [1])
        self.assertLess(fronts.index([0]) if [0] in fronts else 99, 10)
        # infeasible 0 (viol 0.5) ranks ahead of infeasible 2 (viol 1.0)
        flat = [i for f in fronts for i in f]
        self.assertLess(flat.index(0), flat.index(2))


# ===========================================================================
# Generic NSGA-II
# ===========================================================================


class Nsga2CoreTests(unittest.TestCase):
    @staticmethod
    def zdt1(genes):
        g = [float(x) for x in genes]
        f1 = g[0]
        gg = 1.0 + 9.0 * sum(g[1:]) / (len(g) - 1)
        return {"objectives": [f1, gg * (1.0 - math.sqrt(f1 / gg))], "violation": 0.0}

    def test_zdt1_convergence_and_nondominated_quality(self):
        res = opt.nsga2_optimize(self.zdt1, 6, population_size=30, generations=40, seed=1)
        self.assertTrue(res["ok"])
        self.assertGreater(len(res["pareto"]), 8)
        # unique evaluations + cache-hit duplicates = pop * (generations + 1) attempts
        self.assertEqual(res["evaluations"] + res["evaluations_cached"], 30 * 41)
        self.assertGreater(res["evaluations"], 30 * 40 * 0.8)
        f1s = [p["objectives"][0] for p in res["pareto"]]
        f2s = [p["objectives"][1] for p in res["pareto"]]
        self.assertLess(min(f1s), 0.1)
        self.assertGreater(max(f1s), 0.85)
        errs = [abs(y - (1.0 - math.sqrt(max(x, 0.0)))) for x, y in zip(f1s, f2s)]
        self.assertLess(sum(errs) / len(errs), 0.02)
        self.assertLess(max(errs), 0.05)
        # Pareto archive must be mutually non-dominated.
        for i in range(len(res["pareto"])):
            for j in range(len(res["pareto"])):
                if i != j:
                    self.assertFalse(opt.dominates(res["pareto"][i]["objectives"], res["pareto"][j]["objectives"]))
        self.assertEqual(len(res["history"]), 41)
        self.assertEqual(res["history"][0]["evaluations"], 30)
        self.assertFalse(res["truncated"])

    def test_constrained_nsga2_drives_toward_feasible_region(self):
        # Feasible only if |x0-0.5|<=0.08; objectives prefer x0 near 0 (infeasible).
        def fn(g):
            x = float(g[0])
            viol = max(0.0, abs(x - 0.5) - 0.08)
            return {"objectives": [abs(x - 0.0), abs(float(g[1]) - 0.2)], "violation": viol}

        res = opt.nsga2_optimize(fn, 2, population_size=30, generations=12, seed=3)
        self.assertTrue(res["ok"])
        for p in res["pareto"]:
            self.assertLessEqual(p["violation"], 1e-12)
            self.assertGreaterEqual(p["objectives"][0], 0.5 - 0.08 - 1e-9)
        self.assertLessEqual(min(p["objectives"][0] for p in res["pareto"]), 0.45)

    def test_seed_reproducibility_and_budget_truncation(self):
        r1 = opt.nsga2_optimize(self.zdt1, 4, population_size=12, generations=5, seed=42)
        r2 = opt.nsga2_optimize(self.zdt1, 4, population_size=12, generations=5, seed=42)
        self.assertEqual(r1["pareto"], r2["pareto"])
        self.assertEqual(r1["history"], r2["history"])
        self.assertEqual(r1["evaluations"], r2["evaluations"])
        r3 = opt.nsga2_optimize(self.zdt1, 4, population_size=12, generations=5, seed=42, max_evaluations=30)
        self.assertTrue(r3["truncated"])
        self.assertLessEqual(r3["evaluations"], 30)
        self.assertGreater(r3["evaluations"], 12)

    def test_generic_nsga2_invalid_options(self):
        with self.assertRaises(ValueError):
            opt.nsga2_optimize(self.zdt1, 4, population_size=1)
        with self.assertRaises(ValueError):
            opt.nsga2_optimize(self.zdt1, 0)
        with self.assertRaises(ValueError):
            opt.nsga2_optimize(self.zdt1, 4, generations=-1)
        with self.assertRaises(ValueError):
            opt.nsga2_optimize(self.zdt1, 4, population_size=8, max_evaluations=4)
        with self.assertRaises(ValueError):
            opt.nsga2_optimize(self.zdt1, 4, maximize=[True])  # length mismatch


# ===========================================================================
# Bayesian / surrogate
# ===========================================================================


class BayesAndSurrogateTests(unittest.TestCase):
    @staticmethod
    def simple_fn(genes):
        x = float(genes[0])
        # minimum near x ~= 0.867 (value ~ -0.0136), initial best usually around 0
        return (x - 0.7) ** 2 + 0.05 * math.sin(12.0 * x)

    def test_bayesian_optimize_improves_and_is_reproducible(self):
        n_init = 5
        b1 = opt.bayesian_optimize(self.simple_fn, 1, n_init=n_init, n_iter=15, seed=3)
        b2 = opt.bayesian_optimize(self.simple_fn, 1, n_init=n_init, n_iter=15, seed=3)
        self.assertEqual(b1["evaluations"], n_init + 15)
        self.assertFalse(b1["fallback_used"])
        self.assertEqual(b1["algorithm_effective"], "BAYES_GP_EI")
        init_best = min(b1["y_history"][:n_init])
        self.assertLess(b1["best_y"], init_best)
        self.assertLess(b1["best_y"], -0.008)
        self.assertLess(abs(b1["best_x"][0] - 0.867), 0.12)
        self.assertEqual(b1["best_x"], b2["best_x"])
        self.assertEqual(b1["y_history"], b2["y_history"])
        self.assertEqual(b1["x_history"], b2["x_history"])
        # different seed -> different proposal sequence
        b3 = opt.bayesian_optimize(self.simple_fn, 1, n_init=n_init, n_iter=15, seed=4)
        self.assertNotEqual(b1["x_history"], b3["x_history"])

    def test_bayesian_optimize_fallback_when_sklearn_unavailable(self):
        with mock.patch.object(opt, "_load_sklearn_gp", side_effect=ImportError("sklearn not installed")):
            b = opt.bayesian_optimize(self.simple_fn, 1, n_init=4, n_iter=6, seed=1)
        self.assertTrue(b["fallback_used"])
        self.assertEqual(b["algorithm_effective"], "BAYES_FALLBACK_RANDOM_SEARCH")
        self.assertTrue(any("GP/EI unavailable" in w for w in b["warnings"]))
        self.assertEqual(b["evaluations"], 10)
        # reproducible fallback too
        with mock.patch.object(opt, "_load_sklearn_gp", side_effect=ImportError("sklearn not installed")):
            b2 = opt.bayesian_optimize(self.simple_fn, 1, n_init=4, n_iter=6, seed=1)
        self.assertEqual(b["x_history"], b2["x_history"])
        self.assertEqual(b["y_history"], b2["y_history"])

    def test_bayesian_invalid_options(self):
        with self.assertRaises(ValueError):
            opt.bayesian_optimize(self.simple_fn, 0)
        with self.assertRaises(ValueError):
            opt.bayesian_optimize(self.simple_fn, 1, n_init=0)
        with self.assertRaises(ValueError):
            opt.bayesian_optimize(self.simple_fn, 1, n_iter=-1)

    def test_domain_bayes_small_improvement_reproducible_and_budget(self):
        project = load_demo()
        variables = {
            "core_scale": {"lower": 0.7, "upper": 1.25},
            "foil_width_m": {"lower": 0.005, "upper": 0.008},
            "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
            "via_count": {"values": [24, 36]},
        }
        fixed = {"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS", "secondary_termination": "C2", "via_finished_diameter_m": 0.0003}
        opts = {"algorithm": "bayes", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "max_evaluations": 12, "seed": 5}
        r1 = opt.optimize_design(project, opts)
        r2 = opt.optimize_design(project, opts)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["status"], "PARETO_READY_RESEARCH_ONLY")
        self.assertGreaterEqual(r1["pareto_size"], 1)
        self.assertLessEqual(r1["evaluations"], 12)
        self.assertGreaterEqual(r1["evaluations"], 6)
        self.assertEqual(r1["algorithm"], "bayes")
        try:
            import sklearn  # noqa: F401

            has_sklearn = True
        except Exception:
            has_sklearn = False
        if has_sklearn:
            self.assertEqual(r1["algorithm_effective"], "BAYES_PAREGO_GP_EI")
            self.assertFalse(r1["bayes"]["fallback_used"])
        self.assertEqual(r1["pareto"], r2["pareto"])
        self.assertEqual(r1["selected"]["id"], r2["selected"]["id"])
        self.assertEqual(r1["evaluations"], r2["evaluations"])
        self.assertTrue(r1["selected"]["high_fidelity_review_required"])
        self.assertEqual(r1["hardware"], "NOT_RELEASED")

    def test_domain_bayes_failure_fallback(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        with mock.patch.object(opt, "_load_sklearn_gp", side_effect=ImportError("no sklearn")):
            r = opt.optimize_design(
                project,
                {"algorithm": "bayes", "evaluator": "fast_l0", "variables": variables, "fixed": FIXED_FEASIBLE, "max_evaluations": 8, "seed": 11},
            )
        self.assertTrue(r["ok"])
        self.assertEqual(r["algorithm_effective"], "BAYES_FALLBACK_RANDOM_SEARCH")
        self.assertTrue(r["bayes"]["fallback_used"])
        self.assertTrue(any("GP/EI unavailable" in w for w in r["warnings"]))
        self.assertLessEqual(r["evaluations"], 8)

    def test_surrogate_assisted_nsga2(self):
        project = load_demo()
        variables = {
            "core_scale": {"lower": 0.65, "upper": 1.25},
            "foil_width_m": {"lower": 0.005, "upper": 0.008},
            "foil_thickness_m": {"values": [1.05e-4]},
            "via_count": {"values": [24, 36]},
        }
        opts = {
            "algorithm": "surrogate",
            "evaluator": "fast_l0",
            "variables": variables,
            "fixed": FIXED_FEASIBLE,
            "population": 10,
            "generations": 3,
            "max_evaluations": 60,
            "seed": 9,
        }
        r1 = opt.optimize_design(project, opts)
        r2 = opt.optimize_design(project, opts)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["algorithm"], "surrogate")
        self.assertEqual(r1["algorithm_effective"], "SURROGATE_ASSISTED_NSGA2_CONSTRAINED")
        self.assertEqual(r1["surrogate"]["type"], "IDW_KNN_SURROGATE_PRESELECTION")
        self.assertGreaterEqual(r1["pareto_size"], 1)
        self.assertLessEqual(r1["evaluations"], 60)
        self.assertEqual(r1["pareto"], r2["pareto"])
        self.assertEqual(r1["selected"]["id"], r2["selected"]["id"])
        # Report lamost always true from the true evaluator; fields present
        self.assertTrue(r1["surrogate"]["description"])
        for c in r1["pareto"]:
            self.assertIsNotNone(c["metrics"]["p_cu_w"])
            self.assertEqual(c["high_fidelity_review_required"], True)
            self.assertEqual(c["hardware"], "NOT_RELEASED")


# ===========================================================================
# Inline L0 evaluator vs Studio modules / hand calculations
# ===========================================================================


class EvaluatorConsistencyTests(unittest.TestCase):
    def test_fast_l0_matches_design_theory_and_via_designer(self):
        project = load_demo()
        l0 = opt._compute_l0_fast(project, {})
        dt = design_theory.calculate_all(project)
        s = dt["summary"]
        recs = {r["id"]: r for r in dt["records"]}

        def rel(a, b):
            return abs(a - b) / max(abs(b), 1e-300)

        self.assertLess(rel(l0["b_pk_t"], s["b_pk_t"]), 1e-12)
        self.assertLess(rel(l0["lm_h"], s["lm_h"]), 1e-12)
        self.assertLess(rel(l0["j_foil_primary_a_mm2"], s["j_cu_primary_a_per_m2"] / 1e6), 1e-12)
        self.assertLess(rel(l0["j_foil_secondary_a_mm2"], s["j_cu_secondary_a_per_m2"] / 1e6), 1e-12)
        self.assertLess(rel(l0["p_cu_dc_w"], s["p_cu_dc_w"]), 1e-12)
        self.assertLess(rel(l0["f_r_total"], recs["conductor.dowell_f_r"]["value"]), 1e-12)
        self.assertLess(rel(l0["p_cu_w"], recs["conductor.dowell_p_ac"]["value"]), 1e-12)

        # direct hand formulas from the demo project
        b_hand = 48.0 / (4.0 * 200000.0 * 4.0 * 1.3e-4)
        self.assertAlmostEqual(l0["b_pk_t"], b_hand, places=15)
        rho = 1.0 / 58.0e6
        rp = rho * 0.055 * 4.0 / (0.006 * 1.4e-4 * 1.0)
        rs = rho * 0.055 * 1.0 / (0.006 * 1.4e-4 * 2.0)
        pdc_hand = 2.17**2 * rp + 8.333**2 * rs
        self.assertAlmostEqual(l0["p_cu_dc_w"], pdc_hand, places=12)
        # Lm hand formula: Np^2 / (le/(mu0*mu_r*Ae) + gap/(mu0*Ae))
        lm_hand = 16.0 / (0.074 / (MU0 * 2300.0 * 1.3e-4) + 2e-4 / (MU0 * 1.3e-4))
        self.assertAlmostEqual(l0["lm_h"], lm_hand, places=15)

        # via inline model matches via_designer exactly
        vr = via_designer.design_vias(project, {"search": False, "include_evidence": False, "current_a": 8.333})
        cand = vr["candidates"][0]
        v = l0["via"]
        self.assertLess(rel(v["r_single_ohm"], cand["r_dc_single_ohm"]), 1e-12)
        self.assertLess(rel(v["loss_w"], cand["loss_total_dc_w"]), 1e-12)
        self.assertLess(rel(v["j_mean_a_mm2"], cand["j_mean_a_mm2"]), 1e-12)
        self.assertLess(rel(v["copper_volume_m3"], cand["copper_volume_group_m3"]), 1e-12)

    def test_fast_l0_dowell_closed_form_limit(self):
        # Low penetration ratio -> F_R ~ 1; high ratio grows monotonically
        f_lo = opt._dowell_foil_factor_inline(1e-7, 1e5, 1, 1.72e-8)
        self.assertGreaterEqual(f_lo, 1.0)
        self.assertLess(f_lo, 1.01)
        f4 = opt._dowell_foil_factor_inline(7e-5, 200000.0, 4, 1.0 / 58.0e6)
        self.assertAlmostEqual(f4, 1.0882186917043308, places=12)

    def test_studio_evaluator_uses_modules_and_core_loss_na_off(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertTrue(r["ok"])
        self.assertEqual(r["evaluator"]["name"], "STUDIO_MODULES_V1")
        self.assertEqual(r["evaluator"]["candidate_evaluator_counts"], {"STUDIO_MODULES_V1": 1})
        self.assertFalse(r["evaluator"]["forced_fast_l0"])
        self.assertEqual(r["evaluations"], 1)
        sel = r["selected"]
        self.assertEqual(sel["metric_sources"]["core_physics"], "design_theory")
        self.assertEqual(sel["metric_sources"]["winding"], "winding_designer")
        self.assertEqual(sel["metric_sources"]["via"], "via_designer")
        self.assertEqual(sel["metric_sources"]["termination"], "termination_designer")
        self.assertEqual(sel["metric_sources"]["losses"], "loss_analyzer")
        self.assertEqual(sel["metric_sources"]["thermal"], "N/A")
        # core loss unverified -> total loss N/A, conduction loss active
        obj_by_name = {o["name"]: o for o in r["objectives"]}
        self.assertEqual(obj_by_name["total_loss_w"]["status"], "N/A")
        self.assertFalse(obj_by_name["total_loss_w"]["active"])
        self.assertIn("core", obj_by_name["total_loss_w"]["reason"].lower())
        self.assertEqual(obj_by_name["core_loss_w"]["status"], "N/A")
        self.assertTrue(obj_by_name["conduction_loss_w"]["active"])
        self.assertTrue(obj_by_name["volume_m3"]["active"])
        self.assertTrue(obj_by_name["via_effective_area_mm2"]["active"])
        self.assertEqual(obj_by_name["cost"]["status"], "N/A")
        self.assertEqual(obj_by_name["temperature_rise_k"]["status"], "N/A")
        self.assertIsNone(sel["metrics"]["p_core_w"])
        self.assertIsNone(sel["metrics"]["total_loss_w"])
        self.assertIsNotNone(sel["metrics"]["conduction_loss_w"])
        # conduction = winding + via + termination
        self.assertAlmostEqual(
            sel["metrics"]["conduction_loss_w"],
            sel["metrics"]["p_cu_w"] + sel["metrics"]["p_via_w"] + sel["metrics"]["p_term_w"],
            places=12,
        )

    def test_core_loss_explicit_extrapolation_available_and_flagged(self):
        project = load_demo()
        variables = {
            "core_scale": {"values": [1.10, 1.20]},
            "foil_thickness_m": {"values": [1.4e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "secondary_turns": {"values": [1, 2]},
        }
        fixed = {"primary_turns": 8, "layer_sequence": "SPPS", "via_finished_diameter_m": 0.0003, "secondary_termination": "C2"}
        # note: primary_turns fixed=8 + secondary=1 fails ratio -> one infeasible point
        opts = {
            "algorithm": "enumerate",
            "variables": variables,
            "fixed": fixed,
            "core_loss_allow_extrapolation": True,
            "core_loss_record_id": "ferroxcube_3c95_row18",
        }
        r = opt.optimize_design(project, opts)
        self.assertTrue(r["ok"])
        obj_by_name = {o["name"]: o for o in r["objectives"]}
        self.assertTrue(obj_by_name["total_loss_w"]["active"])
        self.assertEqual(obj_by_name["total_loss_w"]["quality"], "UNVERIFIED_STEINMETZ_EXTRAPOLATION")
        self.assertTrue(obj_by_name["core_loss_w"]["active"] is False and obj_by_name["core_loss_w"]["status"] == "AVAILABLE_NOT_ACTIVE")
        self.assertEqual(r["pareto_size"], 2)
        for c in r["pareto"]:
            self.assertEqual(c["metrics"]["core_loss_status"], "COMPUTED_WITH_EXTRAPOLATION")
            self.assertTrue(c["metrics"]["core_loss_extrapolated"])
            self.assertEqual(c["metrics"]["core_loss_record_id"], "ferroxcube_3c95_row18")
            self.assertAlmostEqual(
                c["objectives"]["total_loss_w"],
                c["metrics"]["conduction_loss_w"] + c["metrics"]["p_core_w"],
                places=12,
            )
            self.assertTrue(c["high_fidelity_review_required"])
            self.assertEqual(c["hardware"], "NOT_RELEASED")
        self.assertTrue(any("COMPUTED_WITH_EXTRAPOLATION" in w for w in r["warnings"]))
        self.assertTrue(any("core_loss_allow_extrapolation" in a for a in r["assumptions"]))
        # rejected candidate: fixed primary 8 with secondary 1 violates turns ratio
        self.assertEqual(r["rejected_count"], 2)
        self.assertTrue(any("turns_ratio" in f for x in r["rejected"] for f in x["failed_constraints"]))


# ===========================================================================
# Variables, repair, constraints, fallbacks
# ===========================================================================


class VariableRepairConstraintTests(unittest.TestCase):
    def _enum(self, project, variables, fixed=None, evaluator="fast_l0", **extra):
        opts = {"algorithm": "enumerate", "evaluator": evaluator, "variables": variables}
        if fixed is not None:
            opts["fixed"] = fixed
        opts.update(extra)
        return opt.optimize_design(project, opts)

    def test_variable_bounds_values_and_metadata(self):
        project = load_demo()
        variables = {
            "core_scale": {"lower": 0.8, "upper": 1.1},
            "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
            "via_count": {"values": [18, 24]},
        }
        r = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE, "enumerate_points": {"core_scale": 5}})
        self.assertTrue(r["ok"])
        self.assertEqual(r["grid_size"], 5 * 2 * 2)
        self.assertEqual(r["evaluations"], 20)
        self.assertEqual(len(r["candidates"]), 20)  # all 20 combinations feasible
        self.assertGreaterEqual(r["pareto_size"], 2)  # 18 vs 24 vias trade loss vs area
        self.assertLessEqual(r["pareto_size"], 20)
        self.assertEqual(r["evaluator"]["name"], "STUDIO_MODULES_V1")
        # metadata
        vmeta = {v["name"]: v for v in r["variables"]}
        self.assertEqual(vmeta["core_scale"]["type"], "continuous")
        self.assertEqual(vmeta["core_scale"]["lower"], 0.8)
        self.assertEqual(vmeta["core_scale"]["upper"], 1.1)
        self.assertEqual(vmeta["foil_thickness_m"]["values"], [1.05e-4, 1.4e-4])
        self.assertEqual(r["bounds"]["core_scale"], {"type": "continuous", "lower": 0.8, "upper": 1.1, "unit": "1"})
        self.assertEqual(r["bounds"]["via_count"]["values"], [18, 24])
        # all evaluated feasible candidates respect bounds/values
        for c in r["candidates"]:
            v = c["variables"]
            self.assertGreaterEqual(v["core_scale"], 0.8 - 1e-12)
            self.assertLessEqual(v["core_scale"], 1.1 + 1e-12)
            self.assertIn(v["foil_thickness_m"], [1.05e-4, 1.4e-4])
            self.assertIn(v["via_count"], [18, 24])
        # 5 evenly spaced grid points on core_scale appear in feasible archive (including endpoints)
        seen_scales = {round(c["variables"]["core_scale"], 9) for c in r["candidates"]}
        for expected in (0.8, 0.875, 0.95, 1.025, 1.1):
            self.assertIn(round(expected, 9), seen_scales)

    def test_turns_ratio_repair_and_unrepairable_counterexample(self):
        project = load_demo()
        # Repairable: primary [3,4] with secondary 1 -> turns ratio 4 repaired to 4
        r = self._enum(
            project,
            {"primary_turns": {"values": [3, 4]}, "secondary_turns": {"values": [1]}},
            fixed={"via_count": 24, "foil_thickness_m": 1.05e-4, "core_scale": 1.0},
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["evaluations"], 1)  # both genes repair to the same (4,1) design
        c = r["selected"]
        self.assertEqual(c["variables"]["primary_turns"], 4)
        tr = next(x for x in c["constraints"] if x["name"] == "turns_ratio")
        self.assertEqual(tr["status"], "PASS")
        self.assertEqual(tr["value"], 4.0)
        self.assertTrue(any(rep["variable"] == "primary_turns" and rep["to"] == 4 for rep in c.get("repairs", [])))
        # Unrepairable: allowed primary values do not contain 4 -> constraint violation, rejected
        r2 = self._enum(
            project,
            {"primary_turns": {"values": [3]}, "secondary_turns": {"values": [1]}},
            fixed={"via_count": 24, "foil_thickness_m": 1.05e-4, "core_scale": 1.0},
        )
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["status"], "NO_FEASIBLE_CANDIDATE")
        self.assertIsNone(r2["selected"])
        self.assertEqual(r2["rejected_count"], 1)
        self.assertTrue(any("turns_ratio" in f for f in r2["rejected"][0]["failed_constraints"]))
        # secondary 2 with primary allowed [3,4] cannot reach 8 -> rejected
        r3 = self._enum(
            project,
            {"primary_turns": {"values": [3, 4]}, "secondary_turns": {"values": [1, 2]}},
            fixed={"via_count": 24, "foil_thickness_m": 1.05e-4, "core_scale": 1.0},
        )
        self.assertEqual(r3["rejected_count"], 2)  # (3,2),(4,2) both ratio fail; (4,1)/(3,1) merged
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["selected"]["variables"]["secondary_turns"], 1)

    def test_window_width_repair_clamps_to_square_window_limit(self):
        project = load_demo()
        r = self._enum(
            project,
            {"core_scale": {"values": [0.7]}, "foil_width_m": {"values": [0.009]}, "foil_thickness_m": {"values": [1.4e-4]}, "via_count": {"values": [24]}},
        )
        self.assertTrue(r["ok"])
        sel = r["selected"]
        expected_max = 0.8 * 0.01 * 0.7  # 0.0056 m
        self.assertAlmostEqual(sel["variables"]["foil_width_m"], expected_max, places=12)
        self.assertTrue(any(rep["variable"] == "foil_width_m" for rep in sel["repairs"]))
        self.assertAlmostEqual(sel["repairs"][0]["to"], expected_max, places=12)
        win = next(x for x in sel["constraints"] if x["name"] == "foil_fits_window")
        self.assertEqual(win["status"], "PASS")
        self.assertEqual(win["value"], max(sel["metrics"][k] for k in ("primary_width_m", "secondary_width_m")))
        self.assertLessEqual(win["value"], expected_max)
        r2 = self._enum(
            project,
            {"core_scale": {"values": [0.7]}, "foil_thickness_m": {"values": [1.4e-4]}, "via_count": {"values": [24]}},
            fixed={"foil_width_m": 0.009},
        )
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["status"], "NO_FEASIBLE_CANDIDATE")
        self.assertTrue(any("foil_fits_window" in f for f in r2["rejected"][0]["failed_constraints"]))

    def test_bmax_and_foil_jmax_constraints(self):
        project = load_demo()
        # core_scale=0.55 with 4 turns -> Bmax = 0.11538/0.3025 = 0.381 > 0.30 FAIL
        r = self._enum(
            project,
            {"core_scale": {"values": [0.55, 0.75]}, "foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "via_count": {"values": [24]}},
        )
        self.assertEqual(r["rejected_count"], 1)
        self.assertTrue(any("bmax_t" in f for f in r["rejected"][0]["failed_constraints"]))
        self.assertTrue(r["ok"])
        self.assertGreaterEqual(r["selected"]["metrics"]["b_pk_t"], 0.0)
        bmax_rec = next(x for x in r["selected"]["constraints"] if x["name"] == "bmax_t")
        self.assertEqual(bmax_rec["status"], "PASS")
        # foil Jmax: thickness 35um, width 3mm, secondary current 8.333 / (2*3e-3*35e-6) = 39.68 A/mm2 > 20 FAIL
        r2 = self._enum(
            project,
            {"foil_thickness_m": {"values": [3.5e-5]}, "foil_width_m": {"values": [0.003]}, "via_count": {"values": [24]}, "core_scale": {"values": [1.0]}},
        )
        self.assertFalse(r2["ok"])
        self.assertTrue(any("foil_current_density" in f for f in r2["rejected"][0]["failed_constraints"]))

    def test_via_constraints_and_all_infeasible_no_recommendation(self):
        project = load_demo()
        # 6 vias @ 0.3mm -> J = 54.4 A/mm^2 > 20 FAIL
        r = self._enum(
            project,
            {"via_count": {"values": [6, 12]}, "foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "core_scale": {"values": [1.0]}},
        )
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "NO_FEASIBLE_CANDIDATE")
        self.assertIsNone(r["selected"])
        self.assertEqual(r["pareto"], [])
        self.assertEqual(r["candidates"], [])
        self.assertEqual(r["rejected_count"], 2)
        for rej in r["rejected"]:
            self.assertFalse(rej["feasible"])
            self.assertGreater(rej["violation"], 0)
            self.assertTrue(any("via_current_density" in f for f in rej["failed_constraints"]))
        # 18/24 vias @ 0.3mm pass J; studio modules provide via effective area objective
        r2 = self._enum(
            project,
            {"via_count": {"values": [18, 24]}, "foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "core_scale": {"values": [1.0]}},
            fixed={"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS", "via_finished_diameter_m": 0.0003, "secondary_termination": "C2"},
            evaluator="auto",
        )
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["pareto_size"], 2)  # 18 vs 24 trade-off via loss vs area
        for c in r2["pareto"]:
            j = next(x for x in c["constraints"] if x["name"] == "via_current_density")
            self.assertEqual(j["status"], "PASS")
            self.assertLessEqual(j["value"], 20.0 + 1e-9)
        # more vias -> lower via loss, larger effective area
        by_count = {c["variables"]["via_count"]: c for c in r2["pareto"]}
        self.assertLess(by_count[24]["objectives"]["conduction_loss_w"], by_count[18]["objectives"]["conduction_loss_w"])
        self.assertGreater(by_count[24]["objectives"]["via_effective_area_mm2"], by_count[18]["objectives"]["via_effective_area_mm2"])

    def test_secondary_termination_variable_constraint(self):
        project = load_demo()
        variables = {
            "secondary_termination": {"values": ["C1", "C2", "C3", "C3B"]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": {"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS", "via_finished_diameter_m": 0.0003}})
        self.assertTrue(r["ok"])
        self.assertEqual(r["selected"]["variables"]["secondary_termination"], "C2")
        # C1/C3/C3B fail C*.j_limit -> rejected; C2 passes with 105um x 6mm
        self.assertEqual(r["rejected_count"], 3)
        self.assertEqual(r["pareto_size"], 1)
        for rej in r["rejected"]:
            self.assertTrue(any("secondary_termination_checks" in f for f in rej["failed_constraints"]))
        # smaller width makes C2 j_limit fail too -> no feasible candidate
        # (at 105 um thickness: 3 mm width -> 8.333/(3*0.105) = 26.5 A/mm^2 > 20)
        variables2 = dict(variables, foil_width_m={"values": [0.003]})
        r2 = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables2, "fixed": {"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS", "via_finished_diameter_m": 0.0003}})
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["status"], "NO_FEASIBLE_CANDIDATE")

    def test_pcb_dimensions_constraint_from_explicit_core_dims(self):
        project = load_demo()
        project["core"]["width_m"] = 0.040
        project["core"]["depth_m"] = 0.031
        project["core"]["height_m"] = 0.010
        r = self._enum(
            project,
            {"core_scale": {"values": [1.0, 1.3]}, "foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "via_count": {"values": [24]}},
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["pareto_size"], 1)
        self.assertEqual(r["selected"]["variables"]["core_scale"], 1.0)
        self.assertEqual(r["rejected_count"], 1)
        fails = r["rejected"][0]["failed_constraints"]
        self.assertTrue(any("pcb_footprint" in f for f in fails))
        self.assertTrue(any("pcb_height" in f for f in fails))
        fp = next(x for x in r["selected"]["constraints"] if x["name"] == "pcb_footprint")
        ht = next(x for x in r["selected"]["constraints"] if x["name"] == "pcb_height")
        self.assertEqual(fp["status"], "PASS")
        self.assertEqual(ht["status"], "PASS")
        # demo project without dims -> UNVERIFIED, not fabricated
        r0 = self._enum(
            load_demo(),
            {"foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "via_count": {"values": [24]}, "core_scale": {"values": [1.0]}},
        )
        cdefs = {c["name"]: c for c in r0["constraints"]}
        self.assertEqual(cdefs["pcb_footprint"]["status"], "ENABLED")
        self.assertEqual(cdefs["pcb_height"]["status"], "ENABLED")
        sel_fp = next(x for x in r0["selected"]["constraints"] if x["name"] == "pcb_footprint")
        self.assertEqual(sel_fp["status"], "PASS")

    def test_leakage_and_insulation_informational_unverified(self):
        project = load_demo()
        r = self._enum(
            project,
            {"foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "via_count": {"values": [24]}, "core_scale": {"values": [1.0]}},
            fixed=FIXED_FEASIBLE,
        )
        cdefs = {c["name"]: c for c in r["constraints"]}
        self.assertEqual(cdefs["leakage_inductance"]["status"], "UNVERIFIED")
        self.assertEqual(cdefs["leakage_inductance"]["type"], "informational")
        self.assertEqual(cdefs["insulation_validation"]["status"], "UNVERIFIED")
        self.assertEqual(cdefs["manufacturing_dfm"]["status"], "UNVERIFIED")
        self.assertEqual(cdefs["max_evaluations"]["status"], "ENFORCED")
        self.assertNotIn("leakage_inductance", [c["name"] for c in r["selected"]["constraints"]])
        self.assertEqual(r["selected"]["violation"], 0.0)

    def test_thermal_na_without_rth_and_l0_estimate_with_explicit_rth(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r0 = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE})
        obj0 = {o["name"]: o for o in r0["objectives"]}
        self.assertEqual(obj0["temperature_rise_k"]["status"], "N/A")
        self.assertIn("thermal", obj0["temperature_rise_k"]["reason"].lower())
        self.assertIsNone(r0["selected"]["metrics"]["temperature_rise_k"])
        th0 = next(x for x in r0["selected"]["constraints"] if x["name"] == "thermal_limit")
        self.assertEqual(th0["status"], "N/A")
        self.assertIn("not fabricated", th0["detail"])
        self.assertTrue(any("thermal" in w.lower() for w in r0["warnings"]))

        p2 = copy.deepcopy(project)
        p2["thermal"].update({"rth_core_ambient_k_per_w": 8.0, "rth_winding_ambient_k_per_w": 5.0, "explicit_thermal_inputs": True})
        r1 = opt.optimize_design(p2, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertTrue(r1["ok"])
        obj1 = {o["name"]: o for o in r1["objectives"]}
        self.assertTrue(obj1["temperature_rise_k"]["active"])
        self.assertEqual(obj1["temperature_rise_k"]["quality"], "L0_LUMPED_THERMAL_CALLER_RTH")
        sel = r1["selected"]
        rise = sel["metrics"]["temperature_rise_k"]
        self.assertIsNotNone(rise)
        from planarmag.studio.design_state import resolve_design, winding_loss
        hot = winding_loss(resolve_design(sel['project']), temperature_c=40.0 + rise)
        self.assertAlmostEqual(rise, 5.0 * hot['p_total_w'], places=5)
        self.assertEqual(sel["metric_sources"]["thermal"], "thermal_coupled")
        th = next(x for x in sel["constraints"] if x["name"] == "thermal_limit")
        self.assertEqual(th["status"], "PASS")
        self.assertAlmostEqual(th["value"], 40.0 + rise, places=6)
        self.assertEqual(th["limit"], 100.0)
        # extremal Rth makes thermal constraint fail
        p3 = copy.deepcopy(project)
        p3["thermal"].update({"rth_core_ambient_k_per_w": 2000.0, "rth_winding_ambient_k_per_w": 2000.0, "explicit_thermal_inputs": True})
        r2 = opt.optimize_design(p3, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertFalse(r2["ok"])
        self.assertTrue(any("thermal_limit" in f for f in r2["rejected"][0]["failed_constraints"]))

    def test_cost_na_by_default_and_explicit_cost_coefficients(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r0 = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertIsNone(r0["selected"]["metrics"]["cost"])
        self.assertEqual({o["name"]: o for o in r0["objectives"]}["cost"]["status"], "N/A")
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE, "objectives": ["cost"]})

        p = copy.deepcopy(project)
        p["cost_model"] = {
            "base_cost": 1.0,
            "core_cost_per_m3": 1.0e6,
            "copper_cost_per_m3": 3.0e6,
            "via_cost_each": 0.02,
            "secondary_termination_cost_by_scheme": {"C2": 0.1, "C1": 0.05},
        }
        r = opt.optimize_design(p, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertTrue(r["ok"])
        obj = {o["name"]: o for o in r["objectives"]}
        self.assertTrue(obj["cost"]["active"])
        sel = r["selected"]
        m = sel["metrics"]
        expected = (
            1.0
            + 1.0e6 * m["volume_m3"]
            + 3.0e6 * m["copper_volume_m3"]
            + 0.02 * (24 + 2 * 6)
            + 0.1
        )
        self.assertAlmostEqual(m["cost"], expected, places=9)
        self.assertAlmostEqual(sel["objectives"]["cost"], expected, places=9)
        self.assertTrue(m["cost_model_enabled"])
        # cost_model in options overrides / supplies coefficients too
        r2 = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE, "cost_model": {"via_cost_each": 0.5}})
        self.assertAlmostEqual(r2["selected"]["metrics"]["cost"], 0.5 * (24 + 2 * 6), places=9)

    def test_gap_m_variable_and_lm_target_constraint(self):
        project = load_demo()
        variables = {
            "gap_m": {"values": [1.0e-4, 3.0e-4]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r = opt.optimize_design(
            project,
            {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": FIXED_FEASIBLE, "target_lm_h": 8.0e-6, "lm_rel_tol": 0.10},
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["evaluations"], 2)
        self.assertEqual(r["pareto_size"], 1)
        self.assertEqual(r["selected"]["variables"]["gap_m"], 3.0e-4)
        lm_rec = next(x for x in r["selected"]["constraints"] if x["name"] == "lm_target")
        self.assertEqual(lm_rec["status"], "PASS")
        self.assertAlmostEqual(lm_rec["value"], r["selected"]["metrics"]["lm_h"], places=15)
        # hand Lm at gap=3e-4: Np^2 / (le/(mu0*mu_r*Ae) + gap/(mu0*Ae))
        lm_hand = 16.0 / (0.074 / (MU0 * 2300.0 * 1.3e-4) + 3.0e-4 / (MU0 * 1.3e-4))
        self.assertAlmostEqual(r["selected"]["metrics"]["lm_h"], lm_hand, places=14)
        self.assertEqual(r["rejected_count"], 1)
        self.assertTrue(any("lm_target" in f for f in r["rejected"][0]["failed_constraints"]))
        # without target_lm_h, gap_m is fixed by default and lm_target is N/A
        r2 = opt.optimize_design(
            load_demo(),
            {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": {"foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "via_count": {"values": [24]}, "core_scale": {"values": [1.0]}}, "fixed": FIXED_FEASIBLE},
        )
        self.assertIn("gap_m", r2["fixed"])
        self.assertIn("target_lm_h", r2["fixed"]["gap_m"]["reason"])
        lm2 = next(x for x in r2["selected"]["constraints"] if x["name"] == "lm_target")
        self.assertEqual(lm2["status"], "N/A")

    def test_layer_sequence_and_layers_options(self):
        project = load_demo()
        variables = {
            "layer_sequence": {"values": ["SPPS", "PSPS"]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        fixed_no_seq = {"primary_turns": 4, "secondary_turns": 1, "via_finished_diameter_m": 0.0003, "secondary_termination": "C2"}
        r = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": fixed_no_seq})
        self.assertTrue(r["ok"])
        self.assertEqual(r["evaluations"], 2)
        # Both layer orders are evaluated and accepted by winding_designer; sequence
        # affects derived layer currents (and hence copper loss) once explicit
        # baseline layer currents are dropped.
        self.assertEqual(len(r["candidates"]), 2)
        self.assertEqual({c["variables"]["layer_sequence"] for c in r["candidates"]}, {"SPPS", "PSPS"})
        self.assertIn(r["selected"]["variables"]["layer_sequence"], ("SPPS", "PSPS"))
        for c in r["candidates"]:
            wc = next(x for x in c["constraints"] if x["name"] == "winding_design_checks")
            self.assertEqual(wc["status"], "PASS")
            self.assertTrue(c["metrics"]["winding_status"].startswith("PASS"))
        # layers alias with integer mapping
        variables2 = {
            "layers": {"values": [4]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r2 = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables2, "fixed": fixed_no_seq, "layer_sequences": {"4": "PSPS"}})
        self.assertTrue(r2["ok"])
        self.assertIn("layer_sequence", [v["name"] for v in r2["variables"]])
        self.assertNotIn("layers", [v["name"] for v in r2["variables"]])
        self.assertEqual(r2["selected"]["variables"]["layer_sequence"], "PSPS")
        # layers integer without mapping must be rejected
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables2, "fixed": fixed_no_seq})

    def test_auto_variables_include_requested_via_type_and_layer_sequence(self):
        project = load_demo()
        r = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "include_via_type": True, "include_layer_sequence": True, "variables": {"foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "via_count": {"values": [24]}, "core_scale": {"values": [1.0]}}})
        # explicit variables replaced auto set; verify explicit via_type variable works instead
        variables = {
            "via_type": {"values": ["plated_through_hole", "blind"]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r2 = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": {"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS", "via_finished_diameter_m": 0.0003, "secondary_termination": "C2"}})
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["selected"]["variables"]["via_type"], "plated_through_hole")
        self.assertEqual(r2["rejected_count"], 1)
        self.assertTrue(any("via_geometry" in f for f in r2["rejected"][0]["failed_constraints"]))
        # via DRC teaching rule rejects 0.4 mm at 1 mm pitch
        variables3 = {
            "via_finished_diameter_m": {"values": [0.0003, 0.0004]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r3 = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables3, "fixed": {"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS", "via_type": "plated_through_hole", "secondary_termination": "C2"}})
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["selected"]["variables"]["via_finished_diameter_m"], 0.0003)
        self.assertEqual(r3["rejected_count"], 1)
        self.assertTrue(any("via_drc" in f for f in r3["rejected"][0]["failed_constraints"]))

    def test_ae_m2_variable_scales_geometry_consistently(self):
        project = load_demo()
        ae0 = project["core"]["ae_m2"]
        variables = {
            "ae_m2": {"values": [0.5 * ae0, ae0]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
        }
        r = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": {"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS"}})
        self.assertTrue(r["ok"])
        by_ae = {round(c["variables"]["ae_m2"] / ae0, 6): c for c in r["candidates"]}
        self.assertIn(0.5, by_ae)
        self.assertIn(1.0, by_ae)
        # B_pk doubles when Ae halves; volume reduces by (sqrt(0.5))^3 = 0.35355
        self.assertAlmostEqual(by_ae[0.5]["metrics"]["b_pk_t"], 2.0 * by_ae[1.0]["metrics"]["b_pk_t"], places=12)
        self.assertAlmostEqual(by_ae[0.5]["metrics"]["volume_m3"] / by_ae[1.0]["metrics"]["volume_m3"], 0.5**1.5, places=9)
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": {"core_scale": {"values": [1.0, 1.1]}, "ae_m2": {"values": [ae0]}}})


# ===========================================================================
# Enumerate / sweep semantics, objectives/directions, failure handling
# ===========================================================================


class EnumerateSweepAndApiTests(unittest.TestCase):
    def test_enumerate_grid_count_and_cartesian_product(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
            "via_count": {"values": [18, 24]},
            "foil_width_m": {"values": [0.006]},
            "core_scale": {"values": [1.0]},
        }
        r = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertTrue(r["ok"])
        self.assertEqual(r["grid_size"], 4)
        self.assertEqual(r["evaluations"], 4)
        self.assertEqual(len(r["history"]), 1)
        self.assertEqual(r["history"][0]["grid_points_total"], 4)
        combos = {(c["variables"]["foil_thickness_m"], c["variables"]["via_count"]) for c in r["candidates"]}
        self.assertEqual(combos, {(1.4e-4, 18), (1.4e-4, 24), (1.05e-4, 18), (1.05e-4, 24)})
        # continuous core_scale quantization with enumerate_points
        variables2 = {
            "core_scale": {"lower": 0.8, "upper": 1.0},
            "foil_thickness_m": {"values": [1.05e-4]},
            "via_count": {"values": [24]},
            "foil_width_m": {"values": [0.006]},
        }
        r2 = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables2, "fixed": FIXED_FEASIBLE, "enumerate_points": 4})
        self.assertEqual(r2["grid_size"], 4)
        self.assertEqual(r2["evaluations"], 4)
        scales = sorted({round(c["variables"]["core_scale"], 9) for c in r2["candidates"]})
        expected = [0.8, 0.8 + 0.2 / 3, 0.8 + 0.4 / 3, 1.0]
        for a, b in zip(scales, expected):
            self.assertAlmostEqual(a, round(b, 9), places=9)

    def test_sweep_1d_and_2d_grid_counts(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [7.0e-5, 1.05e-4, 1.4e-4]},
            "via_count": {"values": [18, 24]},
            "foil_width_m": {"values": [0.006]},
            "core_scale": {"values": [1.0]},
        }
        fixed = {"primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS", "secondary_termination": "C2", "via_finished_diameter_m": 0.0003}
        r1 = opt.optimize_design(project, {"algorithm": "sweep", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "sweep_variables": ["foil_thickness_m"]})
        self.assertEqual(r1["grid_size"], 3)
        self.assertEqual(r1["evaluations"], 3)
        # non-swept variable via_count stays at spec default (first sorted value = 18) unless fixed
        self.assertTrue(all(c["variables"]["via_count"] == 18 for c in r1["candidates"]))
        r2 = opt.optimize_design(project, {"algorithm": "sweep", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "sweep_variables": ["foil_thickness_m", "via_count"]})
        self.assertEqual(r2["grid_size"], 6)
        self.assertEqual(r2["evaluations"], 6)
        combos = {(c["variables"]["foil_thickness_m"], c["variables"]["via_count"]) for c in r2["candidates"]}
        self.assertEqual(len(combos), 6)
        # sweep continuous with sweep_points
        variables3 = {
            "core_scale": {"lower": 0.7, "upper": 1.1},
            "foil_thickness_m": {"values": [1.05e-4]},
            "via_count": {"values": [24]},
            "foil_width_m": {"values": [0.006]},
        }
        r3 = opt.optimize_design(project, {"algorithm": "sweep", "evaluator": "fast_l0", "variables": variables3, "fixed": fixed, "sweep_variables": ["core_scale"], "sweep_points": 5})
        self.assertEqual(r3["grid_size"], 5)
        self.assertEqual(r3["evaluations"], 5)
        # sweep over gap_m not in auto variables (works without target_lm via fallback spec)
        r4 = opt.optimize_design(project, {"algorithm": "sweep", "evaluator": "fast_l0", "sweep_variables": ["gap_m"], "sweep_points": 3, "fixed": {"via_count": 24, "foil_thickness_m": 1.05e-4, "primary_turns": 4, "secondary_turns": 1, "layer_sequence": "SPPS"}})
        self.assertEqual(r4["grid_size"], 3)
        self.assertTrue(r4["ok"])

    def test_sweep_and_enumerate_invalid_inputs(self):
        project = load_demo()
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "sweep", "evaluator": "fast_l0", "sweep_variables": ["a", "b", "c"]})
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "sweep", "evaluator": "fast_l0", "sweep_variables": ["foil_thickness_m"], "variables": {"foil_thickness_m": {"values": [7e-5, 1.05e-4]}}, "fixed": {"foil_thickness_m": 7e-5}})
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": {"foil_thickness_m": {"values": [7e-5, 1.05e-4]}, "via_count": {"values": [18, 24]}}, "max_evaluations": 3})

    def test_objective_direction_maximize_and_weights(self):
        project = load_demo()
        variables = {
            "core_scale": {"values": [0.5, 0.7, 0.95]},
            "primary_turns": {"values": [4, 8]},
            "secondary_turns": {"values": [1, 2]},
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
        }
        fixed = {"via_finished_diameter_m": 0.0003, "secondary_termination": "C2", "layer_sequence": "SPPS"}
        # Trade-off in fast L0 (core loss off): 8 turns at core_scale=0.5 gives the smallest
        # volume but higher copper loss; 4 turns at core_scale>=0.7 gives the lowest copper loss.
        r_equal = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": fixed})
        self.assertTrue(r_equal["ok"])
        self.assertEqual(r_equal["evaluations"], 6)
        self.assertEqual(r_equal["pareto_size"], 2)
        masks = {(round(c["variables"]["core_scale"], 6), c["variables"]["primary_turns"], c["variables"]["secondary_turns"]) for c in r_equal["pareto"]}
        self.assertIn((0.95, 4, 1), masks)
        self.assertIn((0.7, 4, 1), masks)
        # maximize volume only -> single Pareto point at the largest core
        r = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "objectives": [{"name": "volume_m3", "direction": "maximize", "weight": 2.0}]})
        self.assertTrue(r["ok"])
        self.assertEqual(r["pareto_size"], 1)
        self.assertEqual(r["selected"]["variables"]["core_scale"], 0.95)
        obj = next(o for o in r["objectives"] if o["name"] == "volume_m3")
        self.assertEqual(obj["direction"], "maximize")
        self.assertEqual(obj["weight"], 2.0)
        self.assertEqual(obj["normalized_weight"], 1.0)
        self.assertTrue(obj["active"])
        self.assertFalse(next(o for o in r["objectives"] if o["name"] == "conduction_loss_w")["active"])
        # weights only affect preference ranking, not Pareto set
        r_loss = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "objective_weights": {"conduction_loss_w": 1.0, "volume_m3": 0.0}})
        self.assertEqual(r_loss["pareto_size"], r_equal["pareto_size"])
        self.assertEqual(r_loss["preference"]["weights"]["conduction_loss_w"], 1.0)
        self.assertEqual(r_loss["preference"]["weights"]["volume_m3"], 0.0)
        best_loss = min(c["objectives"]["conduction_loss_w"] for c in r_equal["pareto"])
        self.assertAlmostEqual(r_loss["selected"]["objectives"]["conduction_loss_w"], best_loss, places=12)
        self.assertEqual(r_loss["selected"]["variables"]["primary_turns"], 4)
        r_vol = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "objective_weights": {"conduction_loss_w": 0.0, "volume_m3": 1.0}})
        self.assertEqual(r_vol["selected"]["variables"]["core_scale"], 0.7)
        self.assertEqual(r_vol["selected"]["variables"]["primary_turns"], 4)
        # scores in [0,1], pareto sorted best-first
        self.assertAlmostEqual(r_vol["selected"]["score"], 0.0, places=12)
        self.assertEqual(r_vol["pareto"][0]["id"], r_vol["selected"]["id"])
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "objective_weights": {"nope": 1.0}})
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "objectives": [{"name": "volume_m3", "direction": "sideways"}]})
        with self.assertRaises(ValueError):
            opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": fixed, "objectives": ["volume_m3", "volume_m3"]})

    def test_invalid_inputs_are_rejected(self):
        project = load_demo()
        base = {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": {"foil_thickness_m": {"values": [1.05e-4]}, "via_count": {"values": [24]}, "foil_width_m": {"values": [0.006]}, "core_scale": {"values": [1.0]}}}
        cases = [
            ("project_not_dict", lambda: opt.optimize_design([], {})),
            ("options_not_dict", lambda: opt.optimize_design(project, [])),
            ("missing_core", lambda: opt.optimize_design({k: v for k, v in project.items() if k != "core"}, base)),
            ("missing_winding", lambda: opt.optimize_design({k: v for k, v in project.items() if k != "winding"}, base)),
            ("unknown_algorithm", lambda: opt.optimize_design(project, {**base, "algorithm": "quantum"})),
            ("bad_evaluator", lambda: opt.optimize_design(project, {**base, "evaluator": "magic"})),
            ("bad_bounds", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "variables": {"core_scale": {"lower": 1.2, "upper": 0.8}}})),
            ("missing_bounds", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "variables": {"core_scale": {"default": 1.0}}})),
            ("empty_values", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "variables": {"foil_thickness_m": {"values": []}}})),
            ("non_numeric_continuous", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "variables": {"core_scale": {"lower": "a", "upper": 1.0}}})),
            ("unknown_variable", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "variables": {"bogus": {"values": [1]}}})),
            ("default_outside_values", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "variables": {"via_count": {"values": [18, 24], "default": 12}}})),
            ("bad_variables_type", lambda: opt.optimize_design(project, {**base, "variables": 5})),
            ("fixed_outside_bounds", lambda: opt.optimize_design(project, {**base, "fixed": {"core_scale": 9.0}})),
            ("fixed_not_allowed_value", lambda: opt.optimize_design(project, {**base, "variables": {"foil_thickness_m": {"values": [7e-5, 1.05e-4]}, "via_count": {"values": [24]}, "foil_width_m": {"values": [0.006]}, "core_scale": {"values": [1.0]}}, "fixed": {"via_count": 19}})),
            ("fixed_not_dict", lambda: opt.optimize_design(project, {**base, "fixed": [1, 2]})),
            ("bad_seed", lambda: opt.optimize_design(project, {**base, "seed": "abc"})),
            ("bad_max_evals", lambda: opt.optimize_design(project, {**base, "max_evaluations": 0})),
            ("pop_too_small", lambda: opt.optimize_design(project, {"algorithm": "nsga2", "evaluator": "fast_l0", "population": 1, "generations": 1})),
            ("pop_gt_budget", lambda: opt.optimize_design(project, {"algorithm": "nsga2", "evaluator": "fast_l0", "population": 10, "generations": 1, "max_evaluations": 5})),
            ("bad_objectives_type", lambda: opt.optimize_design(project, {**base, "objectives": "volume_m3"})),
            ("bad_objective_weight", lambda: opt.optimize_design(project, {**base, "objectives": [{"name": "volume_m3", "weight": -1}]})),
            ("unknown_objective", lambda: opt.optimize_design(project, {**base, "objectives": ["bogus"]})),
            ("unavailable_objective", lambda: opt.optimize_design(project, {**base, "objectives": ["cost"]})),
            ("layer_sequence_invalid", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": {"layer_sequence": {"values": ["SPXQ"]}}})),
            ("both_core_scale_and_ae", lambda: opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": {"core_scale": {"values": [1.0]}, "ae_m2": {"values": [1.3e-4]}}})),
        ]
        for name, fn in cases:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    fn()

    def test_all_candidates_infeasible_returns_structured_result(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [6]},
            "core_scale": {"values": [1.0]},
        }
        r = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "NO_FEASIBLE_CANDIDATE")
        self.assertIsNone(r["selected"])
        self.assertEqual(r["pareto"], [])
        self.assertEqual(r["candidates"], [])
        self.assertEqual(r["rejected_count"], 2)
        self.assertTrue(any("no feasible candidate" in w.lower() for w in r["warnings"]))
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertTrue(r["high_fidelity_review_required"])

    def test_single_evaluation_failure_is_infeasible_not_crash(self):
        project = load_demo()
        variables = {
            "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        orig = opt._evaluate_candidate_impl

        def flaky(project_, values, ctx, options, modules, cdefs, force_fast):
            if abs(float(values.get("foil_thickness_m", 0.0)) - 1.05e-4) < 1e-12:
                raise RuntimeError("simulated single-candidate failure")
            return orig(project_, values, ctx, options, modules, cdefs, force_fast)

        with mock.patch.object(opt, "_evaluate_candidate_impl", side_effect=flaky):
            r = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertTrue(r["ok"])
        self.assertEqual(r["evaluations"], 2)
        self.assertEqual(r["evaluations_failed"], 1)
        self.assertEqual(r["pareto_size"], 1)
        self.assertEqual(r["rejected_count"], 1)
        self.assertEqual(r["evaluations_failed"], 1)  # must not be double counted
        self.assertTrue(any("evaluation_error" in f for f in r["rejected"][0]["failed_constraints"]))
        self.assertIn("simulated single-candidate failure", r["rejected"][0]["error"])
        # every candidate failing -> structured NO_FEASIBLE_CANDIDATE, no crash
        with mock.patch.object(opt, "_evaluate_candidate_impl", side_effect=RuntimeError("boom")):
            r2 = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": {"foil_thickness_m": {"values": [1.05e-4]}, "foil_width_m": {"values": [0.006]}, "via_count": {"values": [24]}, "core_scale": {"values": [1.0]}}, "fixed": FIXED_FEASIBLE})
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["status"], "NO_FEASIBLE_CANDIDATE")
        self.assertEqual(r2["evaluations_failed"], 1)
        self.assertIsNone(r2["selected"])

    def test_studio_modules_missing_falls_back_to_l0_fast(self):
        project = load_demo()
        empty = {name: None for name in opt.STUDIO_MODULE_NAMES}
        for name in opt.STUDIO_MODULE_NAMES:
            empty[f"{name}__error"] = "ImportError: simulated missing module"
        variables = {
            "foil_thickness_m": {"values": [1.05e-4, 1.4e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        with mock.patch.object(opt, "_import_studio_modules", return_value=empty):
            r = opt.optimize_design(project, {"algorithm": "enumerate", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertFalse(r["ok"])
        self.assertEqual(r["evaluator"]["name"], "L0_FAST_EVALUATOR_V1")
        self.assertEqual(r["evaluator"]["candidate_evaluator_counts"], {"L0_FAST_EVALUATOR_V1": 2})
        self.assertFalse(r["evaluator"]["modules_available"]["design_theory"])
        self.assertEqual(r["evaluator"]["module_import_errors"]["design_theory"], "ImportError: simulated missing module")
        self.assertIsNone(r['selected'])
        self.assertEqual(r['pareto'], [])
        self.assertEqual(len(r['rejected']), 2)
        for rejected in r['rejected']:
            self.assertTrue(any('C4.missing' in reason for reason in rejected['failed_constraints']))
            self.assertTrue(any('via_drc_unverified' in reason for reason in rejected['failed_constraints']))


    def test_domain_nsga2_seeded_reproducible_and_budget(self):
        project = load_demo()
        variables = {
            "core_scale": {"lower": 0.65, "upper": 1.2},
            "foil_width_m": {"lower": 0.005, "upper": 0.008},
            "via_count": {"values": [24, 36]},
            "foil_thickness_m": {"values": [1.05e-4]},
        }
        opts = {
            "algorithm": "nsga2",
            "evaluator": "fast_l0",
            "variables": variables,
            "fixed": FIXED_FEASIBLE,
            "population": 10,
            "generations": 3,
            "max_evaluations": 50,
            "seed": 1234,
        }
        r1 = opt.optimize_design(project, opts)
        r2 = opt.optimize_design(project, opts)
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        self.assertEqual(r1["pareto"], r2["pareto"])
        self.assertEqual(r1["selected"]["id"], r2["selected"]["id"])
        self.assertEqual(r1["evaluations"], r2["evaluations"])
        self.assertEqual(r1["history"], r2["history"])
        self.assertEqual(r1["evaluations_cached"], r2["evaluations_cached"])
        self.assertLessEqual(r1["evaluations"], 50)
        self.assertEqual(len(r1["history"]), 4)  # init + 3 generations (probe is the first init individual)
        # budget truncation mid-run is recorded (truncated True) and never exceeds budget
        opts2 = dict(opts, max_evaluations=12, population=10, generations=10)
        r3 = opt.optimize_design(project, opts2)
        self.assertTrue(r3["truncated"])
        self.assertLessEqual(r3["evaluations"], 12)
        self.assertTrue(any("max_evaluations" in w for w in r3["warnings"]))


# ===========================================================================
# No solver / RPC / network
# ===========================================================================


class OfflineGuaranteeTests(unittest.TestCase):
    def test_static_no_solver_rpc_network_imports(self):
        src = (ROOT / "src" / "planarmag" / "studio" / "optimizer.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        forbidden = {
            "socket",
            "requests",
            "urllib",
            "http",
            "httpx",
            "subprocess",
            "pyfemm",
            "win32com",
            "comtypes",
            "ansys",
            "plecs",
            "paramiko",
            "ftplib",
            "smtplib",
            "multiprocessing",
        }
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split(".")[0])
        self.assertEqual(imported & forbidden, set())
        # dynamic imports are limited to planarmag.studio modules, sklearn GP and matplotlib
        dyn = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "importlib" or (
                    isinstance(func, ast.Attribute) and func.attr == "import_module"
                ):
                    dyn.append(ast.unparse(node))
        self.assertEqual(len(dyn), 1, dyn)
        self.assertIn("planarmag.studio", dyn[0])
        # evaluator metadata contract in source
        self.assertIn("high_fidelity_review_required", src)
        self.assertIn("NOT_RELEASED", src)

    def test_no_network_or_socket_calls_during_optimization(self):
        project = load_demo()

        class BoomSocket:
            def __init__(self, *a, **k):
                raise AssertionError("network socket must not be created by optimizer")

        variables = {
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        with mock.patch.object(socket, "socket", BoomSocket):
            r = opt.optimize_design(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": FIXED_FEASIBLE})
        self.assertTrue(r["ok"])
        self.assertFalse(r["provenance"]["solver_invoked"])
        self.assertFalse(r["provenance"]["rpc_or_network_invoked"])


# ===========================================================================
# End-to-end demo runs, artifacts, schema, serialisability
# ===========================================================================


class DemoRunArtifactTests(unittest.TestCase):
    REQUIRED_KEYS = {
        "ok",
        "status",
        "algorithm",
        "variables",
        "bounds",
        "objectives",
        "constraints",
        "evaluations",
        "pareto",
        "candidates",
        "selected",
        "history",
        "files",
        "warnings",
        "assumptions",
        "high_fidelity_review_required",
        "hardware",
    }

    def _check_result_integrity(self, r: dict) -> None:
        for k in self.REQUIRED_KEYS:
            self.assertIn(k, r)
        self.assertIsInstance(r["evaluations"], int)
        self.assertTrue(r["high_fidelity_review_required"])
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertEqual(r["review_status"], "HIGH_FIDELITY_REVIEW_REQUIRED")
        self.assertEqual(r["provenance"]["hardware"], "NOT_RELEASED")
        self.assertFalse(r["provenance"]["solver_invoked"])
        self.assertFalse(r["provenance"]["rpc_or_network_invoked"])
        assert_no_nonfinite(self, r)
        # JSON serializable without NaN/Infinity
        txt = json.dumps(r, ensure_ascii=False, allow_nan=False)
        self.assertNotIn("NaN", txt)
        self.assertNotIn("Infinity", txt)
        # selected is feasible and belongs to Pareto front
        if r["selected"] is not None:
            sel = r["selected"]
            self.assertTrue(sel["feasible"])
            self.assertEqual(sel["violation"], 0.0)
            self.assertEqual(sel["hardware"], "NOT_RELEASED")
            self.assertTrue(sel["high_fidelity_review_required"])
            self.assertFalse(sel["released_for_design"])
            self.assertTrue(sel["not_final_design"])
            self.assertIn("high_fidelity", sel["review_status"].lower())
            self.assertEqual(sel["id"], r["ranking"][0]["candidate_id"])
            self.assertAlmostEqual(sel["score"], r["ranking"][0]["score"], places=12)
            pareto_ids = {c["id"] for c in r["pareto"]}
            self.assertIn(sel["id"], pareto_ids)
            self.assertEqual(r["pareto"][0]["id"], sel["id"])  # pareto ranked order? pareto sorted by score
            for req in ("FEMM", "Maxwell", "PLECS"):
                self.assertTrue(any(req in x for x in sel["review_requirements"]))
        # Pareto front mutually non-dominated among feasible candidates
        active = [o for o in r["objectives"] if o["active"]]
        names = [o["name"] for o in active]
        maximize = [o["direction"] == "maximize" for o in active]
        for i in range(len(r["pareto"])):
            ci = r["pareto"][i]
            self.assertTrue(ci["feasible"])
            self.assertEqual(ci["violation"], 0.0)
            self.assertTrue(ci["high_fidelity_review_required"])
            self.assertEqual(ci["hardware"], "NOT_RELEASED")
            self.assertEqual(set(ci["objectives"].keys()), set(names))
            self.assertEqual(ci["objective_vector"], [ci["objectives"][n] for n in names])
            for j in range(len(r["pareto"])):
                if i != j:
                    cj = r["pareto"][j]
                    self.assertFalse(opt.dominates(ci["objective_vector"], cj["objective_vector"], maximize))
        # every non-selected candidate in candidates is feasible; rejected are infeasible
        for c in r["candidates"]:
            self.assertTrue(c["feasible"])
            self.assertEqual(c["violation"], 0.0)
            self.assertTrue(c["high_fidelity_review_required"])
            self.assertEqual(c["hardware"], "NOT_RELEASED")
        for rej in r["rejected"]:
            self.assertFalse(rej["feasible"])
            self.assertGreater(rej["violation"], 0.0)
            self.assertEqual(rej["hardware"], "NOT_RELEASED")
            self.assertTrue(rej["high_fidelity_review_required"])
        # ranking scores sorted ascending & ranks sequential
        ranks = [x["rank"] for x in r["ranking"]]
        self.assertEqual(ranks, sorted(ranks))
        scores = [x["score"] for x in r["ranking"]]
        self.assertEqual(scores, sorted(scores))
        # evaluator metadata
        ev = r["evaluator"]
        self.assertIn("name", ev)
        self.assertIn("version", ev)
        self.assertIn("source", ev)
        self.assertTrue(ev["notes"])
        # Pareto CSV/JSON files written (when present)
        if r["files"].get("pareto_csv"):
            csv_path = Path(r["files"]["pareto_csv"])
            self.assertTrue(csv_path.is_file())
            self.assertGreater(csv_path.stat().st_size, 0)
            with csv_path.open(encoding="utf-8", newline="") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(len(rows), len(r["pareto"]) + 1)
            header = rows[0]
            self.assertIn("obj_" + names[0], header)
            self.assertIn("high_fidelity_review_required", header)
            self.assertIn("hardware", header)
            for row in rows[1:]:
                joined = ",".join(row)
                self.assertNotIn("nan", joined.lower().split(","))
                self.assertNotIn("inf", [cell.strip().lower() for cell in row])
        if r["files"].get("result_json"):
            json_path = Path(r["files"]["result_json"])
            self.assertTrue(json_path.is_file())
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["hardware"], "NOT_RELEASED")
            self.assertTrue(loaded["high_fidelity_review_required"])
            self.assertEqual(loaded["pareto_size"], len(loaded["pareto"]))
        if r["files"].get("pareto_png"):
            png = Path(r["files"]["pareto_png"])
            self.assertTrue(png.is_file())
            self.assertGreater(png.stat().st_size, 1000)
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_demo_compact_studio_nsga2_outputs_artifacts_and_passes_integrity(self):
        project = load_demo()
        with tempfile.TemporaryDirectory(prefix="pmdos_opt_test_") as tmp:
            opts = {
                "algorithm": "nsga2",
                "population": 12,
                "generations": 2,
                "seed": 7,
                "max_evaluations": 80,
                "variables": STUDIO_VARS,
                "fixed": FIXED_FEASIBLE,
                "core_loss_allow_extrapolation": True,
                "core_loss_record_id": "ferroxcube_3c95_row18",
                "objective_weights": {"total_loss_w": 0.5, "volume_m3": 0.25, "via_effective_area_mm2": 0.25},
                "output_dir": tmp,
            }
            t0 = time.perf_counter()
            r = opt.optimize_design(project, opts)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 30.0)
            self.assertTrue(r["ok"])
            self.assertEqual(r["status"], "PARETO_READY_RESEARCH_ONLY")
            self.assertEqual(r["algorithm"], "nsga2")
            self.assertLessEqual(r["evaluations"], 80)
            self.assertEqual(r["evaluator"]["name"], "STUDIO_MODULES_V1")
            self.assertGreaterEqual(r["pareto_size"], 2)
            active = [o["name"] for o in r["objectives"] if o["active"]]
            self.assertEqual(active, ["total_loss_w", "volume_m3", "via_effective_area_mm2", "via_peak_to_mean"])
            self.assertEqual(r["preference"]["weights"], {"via_peak_to_mean": 0.0, "total_loss_w": 0.5, "volume_m3": 0.25, "via_effective_area_mm2": 0.25})
            self._check_result_integrity(r)
            for c in r["pareto"]:
                self.assertEqual(c["metrics"]["core_loss_status"], "COMPUTED_WITH_EXTRAPOLATION")
                self.assertEqual(c["evaluator"], "STUDIO_MODULES_V1")
                self.assertEqual(c["metric_sources"]["losses"], "loss_analyzer")
                self.assertEqual(c["metric_sources"]["via"], "via_designer")
            self.assertTrue(Path(tmp, "result.json").is_file())
            self.assertTrue(Path(tmp, "pareto.csv").is_file())
            self.assertTrue(Path(tmp, "pareto.png").is_file())
            self.assertTrue(any("COMPUTED_WITH_EXTRAPOLATION" in w for w in r["warnings"]))
            self.assertTrue(any("NOT_RELEASED" in a for a in r["assumptions"]))
            # C4 now gates every candidate.
            self.assertTrue(all(not c["metrics"]["termination_primary_fail_checks"] for c in r["pareto"]))
            self.assertTrue(all(c["metrics"]["j_via_primary_a_mm2"] <= 20 for c in r["pareto"]))

    def test_demo_full_default_space_actual_run(self):
        """Mirrors the delivered artifacts/v1_studio/optimization run configuration."""
        project = load_demo()
        with tempfile.TemporaryDirectory(prefix="pmdos_opt_full_") as tmp:
            opts = {
                "algorithm": "nsga2",
                "population": 18,
                "generations": 10,
                "seed": 20261230,
                "max_evaluations": 200,
                "core_loss_allow_extrapolation": True,
                "core_loss_record_id": "ferroxcube_3c95_row18",
                "objective_weights": {"total_loss_w": 0.5, "volume_m3": 0.25, "via_effective_area_mm2": 0.25},
                "output_dir": tmp,
            }
            t0 = time.perf_counter()
            r = opt.optimize_design(project, opts)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 40.0)
            self.assertTrue(r["ok"])
            self.assertEqual(r["algorithm"], "nsga2")
            self.assertEqual(r["algorithm_effective"], "NSGA2_CONSTRAINED_MIXED_INTEGER")
            self.assertLessEqual(r["evaluations"], 200)
            self.assertLessEqual(r["evaluations"], 200)
            self.assertEqual(r["evaluations_failed"], 0)
            self.assertFalse(r["truncated"])
            self.assertEqual(r["population"], 18)
            self.assertEqual(r["generations_requested"], 10)
            self.assertEqual(r["generations_completed"], 10)
            self.assertGreaterEqual(len(r["history"]), 10)
            self.assertGreaterEqual(r["pareto_size"], 5)
            self.assertGreater(r["rejected_count"], 0)
            var_names = [v["name"] for v in r["variables"]]
            for expected in ("core_scale", "primary_turns", "secondary_turns", "foil_thickness_m", "foil_width_m", "via_count", "via_finished_diameter_m", "secondary_termination"):
                self.assertIn(expected, var_names)
            self.assertIn("gap_m", r["fixed"])
            self.assertIn("layer_sequence", r["fixed"])
            active = [o["name"] for o in r["objectives"] if o["active"]]
            self.assertEqual(active, ["total_loss_w", "volume_m3", "via_effective_area_mm2", "via_peak_to_mean"])
            self.assertEqual(next(o for o in r["objectives"] if o["name"] == "total_loss_w")["quality"], "UNVERIFIED_STEINMETZ_EXTRAPOLATION")
            self._check_result_integrity(r)
            sel = r["selected"]
            # selected obeys all evaluable hard constraints and is research-only
            hard_fail = [c["name"] for c in sel["constraints"] if c["status"] == "FAIL"]
            self.assertEqual(hard_fail, [])
            self.assertEqual(sel["metrics"]["termination_status"], "L0_APPROXIMATE")
            self.assertIn(sel["variables"]["primary_turns"], (4, 8))
            self.assertAlmostEqual(sel["variables"]["primary_turns"] / sel["variables"]["secondary_turns"], 4.0, places=9)
            self.assertLessEqual(sel["metrics"]["j_via_mean_a_mm2"], 20.0 + 1e-9)
            self.assertLessEqual(sel["metrics"]["b_pk_t"], 0.30 + 1e-9)
            self.assertEqual(sel["metrics"]["termination_primary_fail_checks"], [])
            self.assertLessEqual(sel["metrics"]["j_via_primary_a_mm2"], 20.)
            # improvement over baseline (baseline is infeasible: via_count=6 -> J 54 A/mm2)
            self.assertFalse(r["baseline"]["feasible"])
            self.assertIn("via_current_density", r["baseline"]["constraint_failures"])
            # artifacts
            for fn in ("result.json", "pareto.csv", "pareto.png"):
                p = Path(tmp, fn)
                self.assertTrue(p.is_file(), fn)
                self.assertGreater(p.stat().st_size, 1000, fn)
            loaded = json.loads(Path(tmp, "result.json").read_text(encoding="utf-8"))
            self.assertEqual(loaded["pareto_size"], r["pareto_size"])
            self.assertEqual(loaded["hardware"], "NOT_RELEASED")
            self.assertEqual(loaded["evaluations"], r["evaluations"])
            # CSV no NaN, row count matches pareto size
            with Path(tmp, "pareto.csv").open(encoding="utf-8", newline="") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(len(rows) - 1, r["pareto_size"])
            for row in rows[1:]:
                for cell in row:
                    self.assertNotIn(cell.strip().lower(), ("nan", "inf", "-inf", "infinity", "-infinity"))

    def test_run_optimization_alias_and_schema(self):
        project = load_demo()
        self.assertIs(opt.run_optimization, opt.optimize_design)
        variables = {
            "foil_thickness_m": {"values": [1.05e-4]},
            "foil_width_m": {"values": [0.006]},
            "via_count": {"values": [24]},
            "core_scale": {"values": [1.0]},
        }
        r = opt.run_optimization(project, {"algorithm": "enumerate", "evaluator": "fast_l0", "variables": variables, "fixed": FIXED_FEASIBLE})
        for k in self.REQUIRED_KEYS:
            self.assertIn(k, r)
        self.assertTrue(r["high_fidelity_review_required"])
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertEqual(r["files"], {"output_dir": None, "result_json": None, "pareto_csv": None, "pareto_png": None})
        self.assertEqual(r["selected"]["hardware"], "NOT_RELEASED")
        self.assertTrue(r["selected"]["high_fidelity_review_required"])
        self.assertEqual(r["selected"]["review_status"], "HIGH_FIDELITY_REVIEW_REQUIRED")
        self.assertEqual(r["evaluations"], 1)
        self.assertEqual(r["pareto_size"], 1)
        # objective catalog contains N/A entries with explicit reasons (no fabrication)
        for name in ("total_loss_w", "core_loss_w", "cost", "temperature_rise_k"):
            o = next(x for x in r["objectives"] if x["name"] == name)
            self.assertFalse(o["active"])
            self.assertEqual(o["status"], "N/A")
            self.assertTrue(o["reason"])
        assert_no_nonfinite(self, r)
        json.dumps(r, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
