"""Simulation Data Factory, SQLite search, model registry and active-learning interface tests.

Uses a temporary copy of the project-owned database so tests never mutate the
delivered research record.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from planarmag.experiments.active_learning import _coupon_from_design, _design_key, select_active_batch
from planarmag.experiments.factory import design_to_params, verification_designs
from planarmag.experiments.features import FEATURE_NAMES, feature_vector, ideal_total_dc_resistance_ohm, params_to_features
from planarmag.experiments.fitting import MODEL_ID, acceptance_gate, evaluate_frozen_model, rollback_model
from planarmag.experiments.models import applicability_domain, load_predictor, predict_with_std, regression_metrics
from planarmag.experiments.store import SimulationStore

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "databases" / "simulation_factory.sqlite"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v002"


def _copy_db(tmp: str) -> SimulationStore:
    dst = Path(tmp) / "factory_copy.sqlite"
    shutil.copy2(DB, dst)
    return SimulationStore(dst)


class TestStoreAndFactory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = _copy_db(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_counts_and_tiers(self):
        self.assertTrue(DB.exists())
        s = self.store.summary()
        self.assertEqual(s["by_tier"].get("L1_DOWELL"), 24)
        self.assertGreaterEqual(s["by_tier"].get("L2_FEMM_2D", 0), 31)
        self.assertEqual(s["by_split"].get("TEST"), 4)
        self.assertGreaterEqual(s["by_split"].get("VERIFY", 0), 5)
        self.assertGreaterEqual(s["by_split"].get("FIT", 0), 18)

    def test_structured_search_filters(self):
        rows = self.store.search_samples(
            target_name="geometry_factor_total",
            tier="L2_FEMM_2D",
            solver="FEMM_CURRENT_FLOW",
            param_filters={"n_rows": 3, "pitch_x_mm": [1.3, 1.5]},
        )
        self.assertGreaterEqual(len(rows), 3)
        for r in rows:
            self.assertEqual(r["params"]["n_rows"], 3)
            self.assertGreaterEqual(r["params"]["pitch_x_mm"], 1.3)
            self.assertLessEqual(r["params"]["pitch_x_mm"], 1.5)
            self.assertEqual(r["tier"], "L2_FEMM_2D")
        with self.assertRaises(ValueError):
            self.store.search_samples(param_filters={"bad key; drop": 1})

    def test_feature_engineering_and_physics_baseline(self):
        params = design_to_params(verification_designs()[0])
        f = params_to_features(params)
        self.assertEqual(set(f), set(FEATURE_NAMES))
        self.assertAlmostEqual(f["inv_sqrt_n"], 1 / np.sqrt(6))
        self.assertEqual(f["n_rows"], 3.0)
        r = ideal_total_dc_resistance_ohm(params)
        self.assertGreater(r, 0)

    def test_every_femm_run_converged_with_kcl_conservation(self):
        rows = self.store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D")
        self.assertGreaterEqual(len(rows), 31)
        for r in rows:
            run = self.store.get_run(r["run_id"])
            self.assertEqual(run["status"], "PASSED")
            self.assertEqual(int(run["converged"]), 1)
            m = run["settings"]["metrics"]
            self.assertLess(m["kcl_via_residual_rel"], 1e-6)
            self.assertLess(m["i_in_residual_rel"], 1e-6)
            self.assertGreaterEqual(m["geometry_factor_total"], 1.0)
            self.assertGreaterEqual(m["sharing_factor"], 1.0)

    def test_models_and_no_data_leakage(self):
        models = {m["version"]: m for m in self.store.list_models(model_id=MODEL_ID)}
        self.assertEqual(set(models), {"v001", "v002"})
        self.assertEqual(models["v001"]["status"], "CANDIDATE")
        self.assertEqual(models["v002"]["status"], "RELEASED_RESEARCH")
        self.assertGreaterEqual(models["v002"]["metrics"]["test"]["r2"], 0.75)
        self.assertGreaterEqual(models["v002"]["metrics"]["verify"]["r2"], 0.75)
        _, meta = load_predictor(MODEL_DIR)
        self.assertNotIn("r3_staggered", meta.get("training_groups", []))
        self.assertIn("r3_staggered", meta.get("test_groups", []))
        self.assertTrue(all(g in {"r1_rect", "r2_rect", "r2_staggered", "r3_rect"} for g in meta["training_groups"]))
        train_ids = set(meta["training_sample_ids"])
        verify_ids = {r["sample_id"] for r in self.store.get_samples(target_name="geometry_factor_total", split="VERIFY")}
        test_ids = set(meta["test_sample_ids"])
        self.assertFalse(train_ids & verify_ids)
        self.assertFalse(train_ids & test_ids)

    def test_saved_model_predicts_and_detects_out_of_domain(self):
        model, meta = load_predictor(MODEL_DIR)
        self.assertEqual(meta["feature_names"], FEATURE_NAMES)
        X = np.array([feature_vector(design_to_params(verification_designs()[0]))])
        mean, std = predict_with_std(model, X)
        self.assertTrue(0.5 < float(mean[0]) < 2.0)
        self.assertGreaterEqual(float(std[0]), 0.0)
        # Far outside the training box -> applicability domain must reject
        far = dict(design_to_params(verification_designs()[0]))
        far.update({"n_rows": 8, "n_cols": 12, "n_vias": 96, "pitch_x_mm": 4.0, "pitch_y_mm": 4.0, "inlet_length_mm": 20.0})
        Xfar = np.array([feature_vector(far)])
        train = self.store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D")
        train = [r for r in train if r["sample_id"] in set(meta["training_sample_ids"])]
        Xtr = np.array([feature_vector(r["params"]) for r in train])
        dom = applicability_domain(Xtr, FEATURE_NAMES, Xfar)
        self.assertFalse(dom["in_domain"][0])
        self.assertGreater(dom["outside_z"][0], 1.0)

    def test_frozen_verification_reevaluation_matches(self):
        payload = evaluate_frozen_model(self.store, MODEL_ID, "v002", split="VERIFY")
        fresh = self.store.get_model(MODEL_ID, "v002")
        self.assertAlmostEqual(payload["metrics"]["r2"], fresh["metrics"]["verify"]["r2"], places=12)
        self.assertAlmostEqual(payload["metrics"]["mape_pct"], fresh["metrics"]["verify"]["mape_pct"], places=12)
        self.assertEqual(payload["metrics"]["n"], 5)

    def test_active_learning_interface_excludes_test_family_and_existing(self):
        sel = select_active_batch(self.store, MODEL_ID, "v002", budget=4)
        self.assertEqual(len(sel["selected"]), 4)
        existing = {_design_key(r["params"]) for r in self.store.get_samples(target_name="geometry_factor_total")}
        for item in sel["selected"]:
            self.assertNotEqual(item["design"]["family"], "r3_staggered")
            self.assertNotIn(_design_key(item["design"]), existing)
            self.assertTrue(item["in_domain"])
            self.assertIn(item["selection_reason"], {"HIGH_UNCERTAINTY", "LOW_PREDICTED_LOSS", "BALANCED_LCB_BETA_1.0", "FALLBACK_LCB_RELAXED_DIVERSITY"})
        # Each selected design must construct a valid coupon
        for item in sel["selected"]:
            c = _coupon_from_design(item["design"], "check")
            self.assertGreater(c.layout_mm()["length_x_mm"], 0)

    def test_gate_logic_and_rollback(self):
        good = {"n": 5, "r2": 0.9, "mape_pct": 1.0, "max_abs_rel_error_pct": 3.0}
        bad = {"n": 5, "r2": 0.2, "mape_pct": 9.0, "max_abs_rel_error_pct": 20.0}
        self.assertTrue(acceptance_gate(good, 5)["pass"])
        self.assertFalse(acceptance_gate(bad, 5)["pass"])
        # Roll back the research surrogate to v001 on the temporary copy only.
        self.store.set_model_status(MODEL_ID, "v001", "SUPERSEDED", note="test setup")
        out = rollback_model(self.store, MODEL_ID, "v001", reason="unit test rollback")
        self.assertEqual(out["active_version"], "v001")
        self.assertEqual(self.store.get_model(MODEL_ID, "v001")["status"], "RELEASED_RESEARCH")
        self.assertEqual(self.store.get_model(MODEL_ID, "v002")["status"], "SUPERSEDED")

    def test_metric_functions(self):
        m = regression_metrics(np.array([1.0, 2.0, 3.0]), np.array([1.1, 1.9, 3.1]))
        self.assertAlmostEqual(m["mae"], 0.1, places=10)
        self.assertGreater(m["r2"], 0.98)


if __name__ == "__main__":
    unittest.main()
