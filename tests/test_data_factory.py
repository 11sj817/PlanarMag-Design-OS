"""Simulation Data Factory, SQLite search, model registry and active-learning interface tests.

Uses a temporary copy of the project-owned database so tests never mutate the
delivered research record.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from planarmag.experiments.active_learning import _coupon_from_design, _design_key, select_active_batch
from planarmag.experiments.factory import design_to_params, verification2_designs
from planarmag.experiments.features import FEATURE_NAMES, feature_vector, ideal_total_dc_resistance_ohm, params_to_features
from planarmag.experiments.fitting import MODEL_ID, acceptance_gate, evaluate_frozen_model, rollback_model
from planarmag.experiments.models import applicability_domain, load_predictor, predict_with_std, regression_metrics
from planarmag.experiments.store import SimulationStore

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "databases" / "simulation_factory.sqlite"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"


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
        self.assertGreaterEqual(s["by_tier"].get("L2_FEMM_2D", 0), 58)
        self.assertEqual(s["by_split"].get("TEST"), 4)
        self.assertGreaterEqual(s["by_split"].get("VERIFY", 0), 5)
        self.assertGreaterEqual(s["by_split"].get("VERIFY2", 0), 5)
        self.assertGreaterEqual(s["by_split"].get("FIT", 0), 28)
        self.assertGreaterEqual(s["by_split"].get("LAYOUT_SCAN", 0), 12)
        # L1 runs are not assigned to model splits; only L2 FEMM fitting/eval samples are split.
        self.assertEqual(s["by_split"].get("UNASSIGNED"), 24)

    def test_structured_search_filters(self):
        rows = self.store.search_samples(
            target_name="geometry_factor_total",
            tier="L2_FEMM_2D",
            solver="FEMM_CURRENT_FLOW",
            param_filters={"n_rows": 3, "pitch_x_mm": [1.3, 1.5]},
        )
        self.assertGreaterEqual(len(rows), 5)
        for r in rows:
            self.assertEqual(r["params"]["n_rows"], 3)
            self.assertGreaterEqual(r["params"]["pitch_x_mm"], 1.3)
            self.assertLessEqual(r["params"]["pitch_x_mm"], 1.5)
            self.assertEqual(r["tier"], "L2_FEMM_2D")
        with self.assertRaises(ValueError):
            self.store.search_samples(param_filters={"bad key; drop": 1})

    def test_feature_engineering_and_physics_baseline(self):
        params = design_to_params(verification2_designs()[0])
        f = params_to_features(params)
        self.assertEqual(set(f), set(FEATURE_NAMES))
        self.assertAlmostEqual(f["inv_sqrt_n"], 1 / np.sqrt(6))
        self.assertEqual(f["n_rows"], 3.0)
        r = ideal_total_dc_resistance_ohm(params)
        self.assertGreater(r, 0)

    def test_every_femm_run_converged_with_kcl_conservation(self):
        rows = self.store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D")
        self.assertGreaterEqual(len(rows), 58)
        for r in rows:
            run = self.store.get_run(r["run_id"])
            self.assertEqual(run["status"], "PASSED")
            self.assertEqual(int(run["converged"]), 1)
            m = run["settings"]["metrics"]
            self.assertLess(m["kcl_via_residual_rel"], 1e-6)
            self.assertLess(m["i_in_residual_rel"], 1e-6)
            self.assertGreaterEqual(m["geometry_factor_total"], 1.0)
            self.assertGreaterEqual(m["sharing_factor"], 1.0)
            mesh = run["mesh"]
            self.assertGreater(int(mesh["reported_nodes"]), 100)
            self.assertGreater(int(mesh["reported_elements"]), 100)

    def test_models_statuses_and_no_data_leakage(self):
        models = {m["version"]: m for m in self.store.list_models(model_id=MODEL_ID)}
        self.assertEqual(set(models), {"v001", "v002", "v003"})
        self.assertEqual(models["v001"]["status"], "CANDIDATE")
        self.assertEqual(models["v002"]["status"], "CANDIDATE")  # failed strict domain-coverage gate
        self.assertEqual(models["v003"]["status"], "RELEASED_RESEARCH")
        self.assertGreaterEqual(models["v003"]["metrics"]["test"]["r2"], 0.75)
        self.assertGreaterEqual(models["v003"]["metrics"]["verify2"]["r2"], 0.75)
        _, meta = load_predictor(MODEL_DIR)
        self.assertNotIn("r3_staggered", meta.get("training_groups", []))
        self.assertIn("r3_staggered", meta.get("test_groups", []))
        self.assertTrue(all(g in {"r1_rect", "r2_rect", "r2_staggered", "r3_rect"} for g in meta["training_groups"]))
        train_ids = set(meta["training_sample_ids"])
        verify2_ids = {r["sample_id"] for r in self.store.get_samples(target_name="geometry_factor_total", split="VERIFY2")}
        test_ids = set(meta["test_sample_ids"])
        layout_ids = {r["sample_id"] for r in self.store.get_samples(target_name="geometry_factor_total", split="LAYOUT_SCAN")}
        self.assertFalse(train_ids & verify2_ids)
        self.assertFalse(train_ids & test_ids)
        self.assertFalse(train_ids & layout_ids)

    def test_v002_failed_domain_gate_but_v003_passed(self):
        v2 = self.store.get_model(MODEL_ID, "v002")
        self.assertLess(v2["validation"]["verify_evaluation"]["domain_coverage"], 1.0)
        self.assertFalse(v2["validation"]["verify_evaluation"]["all_in_domain"])
        # v2 was never released; its note should reflect the failed release gate.
        self.assertEqual(v2["status"], "CANDIDATE")
        v3_verify2 = json.loads((MODEL_DIR / "evaluation_verify2.json").read_text(encoding="utf-8"))
        self.assertTrue(v3_verify2["all_in_domain"])
        self.assertEqual(v3_verify2["domain_coverage"], 1.0)
        v3_test_eval = json.loads((MODEL_DIR / "evaluation.json").read_text(encoding="utf-8"))
        self.assertTrue(all(v3_test_eval["test_applicability"]["in_domain"]))
        self.assertEqual((MODEL_DIR / "evaluation_verify2.json").exists(), True)

    def test_saved_model_predicts_and_detects_out_of_domain(self):
        model, meta = load_predictor(MODEL_DIR)
        self.assertEqual(meta["feature_names"], FEATURE_NAMES)
        X = np.array([feature_vector(design_to_params(verification2_designs()[0]))])
        mean, std = predict_with_std(model, X)
        self.assertTrue(0.5 < float(mean[0]) < 2.0)
        self.assertGreaterEqual(float(std[0]), 0.0)
        train = self.store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D")
        train = [r for r in train if r["sample_id"] in set(meta["training_sample_ids"])]
        Xtr = np.array([feature_vector(r["params"]) for r in train])
        # Far outside the training box -> must be rejected.
        far = dict(design_to_params(verification2_designs()[0]))
        far.update({"n_rows": 8, "n_cols": 12, "n_vias": 96, "pitch_x_mm": 4.0, "pitch_y_mm": 4.0, "inlet_length_mm": 20.0})
        dom = applicability_domain(Xtr, FEATURE_NAMES, np.array([feature_vector(far)]))
        self.assertFalse(dom["in_domain"][0])
        self.assertGreater(dom["outside_z"][0], 1.0)
        # Regression test for the former std=0 fallback bug: use the v002 model whose
        # training had pitch_y constant at 1.2; a pitch_y=1.4 query must be out of domain.
        v2_model_dir = ROOT / "artifacts" / "models" / MODEL_ID / "v002"
        _, meta2 = load_predictor(v2_model_dir)
        train2 = self.store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D")
        train2 = [r for r in train2 if r["sample_id"] in set(meta2["training_sample_ids"])]
        Xtr2 = np.array([feature_vector(r["params"], meta2["feature_names"]) for r in train2])
        py14 = dict(train2[0]["params"])
        py14.update({"pitch_y_mm": 1.4, "pattern": "rect"})
        dom2 = applicability_domain(Xtr2, meta2["feature_names"], np.array([feature_vector(py14, meta2["feature_names"])]), outside_z_limit=0.5)
        self.assertFalse(dom2["in_domain"][0])

    def test_frozen_verification_reevaluation_matches(self):
        # Evaluate from a temporary model copy so the delivered v003 evaluation
        # record (hashed by V0.1.7 integrity tests) is never rewritten by tests.
        model_copy = Path(self.tmp.name) / "models" / MODEL_ID / "v003"
        shutil.copytree(MODEL_DIR, model_copy)
        with self.store.transaction() as con:
            con.execute(
                "UPDATE models SET artifact_dir=? WHERE model_id=? AND version='v003'",
                (str(model_copy), MODEL_ID),
            )
        payload = evaluate_frozen_model(self.store, MODEL_ID, "v003", split="VERIFY2")
        fresh = self.store.get_model(MODEL_ID, "v003")
        self.assertAlmostEqual(payload["metrics"]["r2"], fresh["metrics"]["verify2"]["r2"], places=12)
        self.assertAlmostEqual(payload["metrics"]["mape_pct"], fresh["metrics"]["verify2"]["mape_pct"], places=12)
        self.assertEqual(payload["metrics"]["n"], 5)
        self.assertTrue(payload["all_in_domain"])
        self.assertTrue((model_copy / "evaluation_verify2.json").exists())

    def test_active_learning_interface_excludes_test_family_and_existing(self):
        sel = select_active_batch(self.store, MODEL_ID, "v003", budget=4)
        self.assertGreaterEqual(len(sel["selected"]), 1)
        existing = {_design_key(r["params"]) for r in self.store.get_samples(target_name="geometry_factor_total")}
        for item in sel["selected"]:
            self.assertNotEqual(item["design"]["family"], "r3_staggered")
            self.assertNotIn(_design_key(item["design"]), existing)
            self.assertTrue(item["in_domain"])
        for item in sel["selected"]:
            c = _coupon_from_design(item["design"], "check")
            self.assertGreater(c.layout_mm()["length_x_mm"], 0)

    def test_gate_logic_and_rollback(self):
        good = {"n": 5, "r2": 0.9, "mape_pct": 1.0, "max_abs_rel_error_pct": 3.0}
        bad = {"n": 5, "r2": 0.2, "mape_pct": 9.0, "max_abs_rel_error_pct": 20.0}
        self.assertTrue(acceptance_gate(good, 5)["pass"])
        self.assertFalse(acceptance_gate(bad, 5)["pass"])
        # Roll back the research surrogate to v002 on the temporary copy only.
        self.store.set_model_status(MODEL_ID, "v002", "SUPERSEDED", note="unit test setup")
        out = rollback_model(self.store, MODEL_ID, "v002", reason="unit test rollback")
        self.assertEqual(out["active_version"], "v002")
        self.assertEqual(self.store.get_model(MODEL_ID, "v002")["status"], "RELEASED_RESEARCH")
        self.assertEqual(self.store.get_model(MODEL_ID, "v003")["status"], "SUPERSEDED")

    def test_metric_functions(self):
        m = regression_metrics(np.array([1.0, 2.0, 3.0]), np.array([1.1, 1.9, 3.1]))
        self.assertAlmostEqual(m["mae"], 0.1, places=10)
        self.assertGreater(m["r2"], 0.98)


if __name__ == "__main__":
    unittest.main()
