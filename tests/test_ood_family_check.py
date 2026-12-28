"""Read-only validation of the V0.1.5 OOD-family check artifact.

These tests never run FEMM and never modify the main database or the v003
model artifacts.  They validate the compact JSON against pure domain/feature
functions and reproduce the frozen v003 hard prediction in memory.
"""

from __future__ import annotations

import json
import math
import re
import unittest
from pathlib import Path

import numpy as np

from planarmag.core.io import sha256_file
from planarmag.experiments.domain import check_raw_param_domain
from planarmag.experiments.features import FEATURE_NAMES, feature_vector, physical_design_hash
from planarmag.experiments.models import load_predictor, predict_with_std

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "via-coupon-kgeom-dc"
ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "ood_family_check_v015.json"
MD_PATH = ROOT / "docs" / "research" / "ood_family_check_v015.md"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
RAW_TEMP_DIR = Path(r"D:\Temp\19863\opencode\femm_ood_check_tmp")
MAX_JSON_BYTES = 100 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")

REQUESTED_DESIGN = {
    "n_rows": 4,
    "n_cols": 2,
    "n_vias": 8,
    "pattern": "staggered",
    "pitch_x_mm": 1.0,
    "pitch_y_mm": 1.0,
    "finished_diameter_mm": 0.30,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 4.0,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
}


class OodArtifactTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = ARTIFACT.read_text(encoding="utf-8")
        cls.data = json.loads(cls.text)
        cls.meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))


class TestOodArtifactBasics(OodArtifactTestBase):
    def test_artifact_exists_compact_and_sanitized(self):
        self.assertTrue(ARTIFACT.exists())
        size = ARTIFACT.stat().st_size
        self.assertLess(size, MAX_JSON_BYTES)
        self.assertEqual(self.data["schema_version"], "1.0")
        self.assertEqual(self.data["check_id"], "ood_family_check_v015")
        self.assertEqual(self.data["hardware_status"], "NOT_RELEASED")
        self.assertTrue(MD_PATH.exists())
        self.assertGreater(MD_PATH.stat().st_size, 0)
        # No absolute host temp paths in the compact manifest.
        self.assertNotIn("D:\\Temp", self.text)
        self.assertNotIn("D:/Temp", self.text)

    def test_ood_design_matches_requested_geometry(self):
        design = self.data["ood_design"]
        self.assertEqual(design["family"], "r4_staggered")
        self.assertEqual(design["params"], REQUESTED_DESIGN)
        geom = design["geometry_validation"]
        self.assertTrue(geom["coupon_dataclass_constructed"])
        self.assertTrue(geom["all_geometry_checks_pass"])
        for key, value in geom["checks"].items():
            if isinstance(value, bool):
                self.assertTrue(value, msg=key)
        self.assertAlmostEqual(geom["checks"]["hole_to_hole_web_mm"], 0.7, places=9)
        self.assertAlmostEqual(geom["checks"]["array_span_y_mm"], 3.0, places=9)
        self.assertEqual(geom["layout"]["n_holes"], 8)
        self.assertAlmostEqual(geom["layout"]["length_x_mm"], 5.7, places=9)
        self.assertAlmostEqual(geom["layout"]["width_y_mm"], 4.0, places=9)
        self.assertEqual(geom["design_echo_matches_requested"]["plating_um"], 25.0)
        self.assertAlmostEqual(geom["design_echo_matches_requested"]["n_rows"], 4)

    def test_design_is_unique_and_unseen_by_v003(self):
        design = self.data["ood_design"]
        self.assertEqual(design["physical_design_hash"], physical_design_hash(design["params"]))
        uniq = design["data_uniqueness"]
        self.assertFalse(uniq["in_db_samples"])
        self.assertTrue(uniq["unique_vs_db"])
        self.assertEqual(uniq["db_matching_sample_ids"], [])
        self.assertFalse(uniq["family_in_v003_training_groups"])
        self.assertFalse(uniq["family_in_v003_test_groups"])
        self.assertNotIn("r4_staggered", self.meta["training_groups"])
        self.assertNotIn("r4_staggered", self.meta["test_groups"])


class TestFemmTarget(OodArtifactTestBase):
    def setUp(self):
        self.ft = self.data["femm_target"]
        self.m = self.ft["metrics"]

    def test_real_femm_solve_passed_with_kcl(self):
        ft = self.ft
        self.assertEqual(ft["solver_status"], "PASSED")
        self.assertTrue(ft["converged"])
        self.assertEqual(ft["status"], "VERIFIED_LIVE_DC")
        self.assertEqual(ft["tier"], "L2_FEMM_2D")
        self.assertTrue(ft["femm_environment"]["available"])
        self.assertEqual(ft["settings"]["frequency_hz"], 0.0)
        self.assertAlmostEqual(ft["settings"]["mesh_size_mm"], 0.15, places=12)
        self.assertAlmostEqual(ft["settings"]["arc_max_deg"], 12.0, places=12)
        self.assertAlmostEqual(ft["settings"]["temp_c"], 20.0, places=12)
        self.assertAlmostEqual(ft["settings"]["rho_effective_ohm_m"], 1.724e-8, places=15)
        self.assertEqual(self.m["i_total_a"], 1.0)
        self.assertLess(self.m["i_in_residual_rel"], 1e-5)
        self.assertLess(self.m["kcl_via_residual_rel"], 1e-5)
        self.assertTrue(ft["kcl"]["current_residual_pass"])
        self.assertTrue(ft["kcl"]["kcl_residual_pass"])
        self.assertIsInstance(ft["mesh"]["reported_nodes"], int)
        self.assertIsInstance(ft["mesh"]["reported_elements"], int)
        self.assertGreater(ft["mesh"]["reported_nodes"], 0)
        self.assertGreater(ft["mesh"]["reported_elements"], 0)
        self.assertGreaterEqual(self.m["p_sheet_w"], 0.0)
        self.assertAlmostEqual(self.m["i_in_a"], 1.0, places=9)
        self.assertAlmostEqual(self.m["sum_via_current_a"], 1.0, places=9)

    def test_kgeom_identity_and_via_current_consistency(self):
        m = self.m
        self.assertGreater(m["geometry_factor_total"], 1.0)
        self.assertAlmostEqual(
            m["geometry_factor_total"], m["r_total_eff_ohm"] / m["r_total_ideal_ohm"], places=12
        )
        self.assertAlmostEqual(
            m["r_total_eff_ohm"], m["r_sheet_eff_ohm"] + m["r_barrel_eff_ohm"], places=12
        )
        self.assertAlmostEqual(m["r_sheet_eff_ohm"], m["p_sheet_w"] / (m["i_in_a"] ** 2), places=12)
        self.assertAlmostEqual(
            m["geometry_factor_sheet"], m["r_sheet_eff_ohm"] / m["r_sheet_ideal_ohm"], places=12
        )
        currents = self.ft["via_currents_a"]
        self.assertEqual(len(currents), 8)
        self.assertTrue(all(c > 0 for c in currents))
        self.assertAlmostEqual(sum(currents), m["sum_via_current_a"], places=12)
        self.assertAlmostEqual(min(currents), m["via_current_min_a"], places=12)
        self.assertAlmostEqual(max(currents), m["via_current_max_a"], places=12)
        n = len(currents)
        sharing = n * sum(c * c for c in currents) / (sum(currents) ** 2)
        self.assertAlmostEqual(sharing, m["sharing_factor"], places=12)
        self.assertAlmostEqual(m["via_current_max_over_mean"], max(currents) / (sum(currents) / n), places=12)
        self.assertAlmostEqual(m["r_total_eff_ohm"], m["r_total_ideal_ohm"] * m["geometry_factor_total"], places=12)

    def test_raw_cleanup_manifest_and_temp_dir_removed(self):
        cleanup = self.data["raw_cleanup"]
        self.assertEqual(cleanup, self.ft["raw_cleanup"])
        self.assertEqual(cleanup["raw_dir"], "<TEMP>/femm_ood_check_tmp/")
        self.assertTrue(cleanup["deleted"])
        files = cleanup["files"]
        self.assertGreaterEqual(len(files), 1)
        self.assertEqual(cleanup["total_files"], len(files))
        self.assertEqual(cleanup["total_bytes"], sum(f["size_bytes"] for f in files))
        self.assertGreater(cleanup["total_bytes"], 0)
        names = {f["path"] for f in files}
        self.assertEqual(
            names,
            {
                "ood-r4c2-staggered-p1.0.anc",
                "ood-r4c2-staggered-p1.0.fec",
                "ood-r4c2-staggered-p1.0.json",
            },
        )
        for f in files:
            self.assertRegex(f["sha256"], HEX64)
            self.assertGreater(f["size_bytes"], 0)
            self.assertNotIn(":", f["path"])
            self.assertNotIn("\\", f["path"])
        self.assertFalse(RAW_TEMP_DIR.exists())


class TestV003DomainGate(OodArtifactTestBase):
    def setUp(self):
        self.v = self.data["v003_evaluation"]
        self.fd = self.v["feature_domain"]
        self.rd = self.v["raw_param_domain"]
        self.hp = self.v["hard_prediction_observation_only"]

    def test_query_features_match_feature_vector(self):
        params = self.data["ood_design"]["params"]
        expected_names = list(self.meta["feature_names"])
        self.assertEqual(expected_names, FEATURE_NAMES)
        self.assertEqual(self.v["feature_names"], expected_names)
        expected = feature_vector(params, expected_names)
        actual = [self.v["query_features"][n] for n in expected_names]
        self.assertEqual(len(actual), len(expected))
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=12)
        fv = self.v["query_features"]
        self.assertAlmostEqual(fv["inv_sqrt_n"], 1.0 / math.sqrt(8.0), places=12)
        self.assertAlmostEqual(fv["log_n"], math.log(8.0), places=12)
        self.assertEqual(fv["staggered"], 1.0)
        self.assertEqual(fv["n_rows"], 4.0)
        self.assertAlmostEqual(fv["d_over_px"], 0.3, places=12)
        self.assertAlmostEqual(fv["d_over_py"], 0.3, places=12)
        self.assertAlmostEqual(fv["px_over_py"], 1.0, places=12)
        self.assertAlmostEqual(fv["inlet_over_width"], 0.75, places=12)

    def test_feature_domain_rejects_n_rows_outlier(self):
        fd = self.fd
        self.assertFalse(fd["in_domain"])
        self.assertEqual(fd["outside_features"], ["n_rows"])
        self.assertAlmostEqual(fd["outside_z_limit"], 1.0, places=12)
        self.assertGreater(fd["outside_z"], fd["outside_z_limit"])
        # Recompute the z score from stored v003 training feature statistics.
        std = float(self.meta["applicability_domain"]["feature_std"]["n_rows"])
        hi = float(self.meta["applicability_domain"]["feature_max"]["n_rows"])
        lo = float(self.meta["applicability_domain"]["feature_min"]["n_rows"])
        self.assertEqual((lo, hi), (1.0, 3.0))
        self.assertAlmostEqual(fd["outside_z"], (4.0 - hi) / std, places=12)
        self.assertTrue(fd["metadata_feature_bounds_match_training"])
        self.assertEqual(fd["n_training_samples_used"], len(self.meta["training_sample_ids"]))
        self.assertEqual(len(fd["outside_feature_details"]), 1)
        det = fd["outside_feature_details"][0]
        self.assertEqual(det["feature"], "n_rows")
        self.assertEqual(det["value"], 4.0)
        self.assertEqual(det["min"], 1.0)
        self.assertEqual(det["max"], 3.0)
        self.assertAlmostEqual(det["z"], fd["outside_z"], places=12)

    def test_raw_param_domain_also_rejects_n_rows(self):
        rd = self.rd
        params = self.data["ood_design"]["params"]
        self.assertFalse(rd["in_domain"])
        self.assertEqual(rd["outside"], ["n_rows"])
        self.assertEqual(rd["n_outside"], 1)
        self.assertEqual(rd["details"]["n_rows"], {"value": 4.0, "min": 1.0, "max": 3.0, "reason": "out_of_range"})
        self.assertEqual(rd["bounds"], self.meta["raw_param_domain"])
        self.assertEqual(len(rd["bounds"]), 12)
        self.assertAlmostEqual(rd["abs_tol"], 1e-9, places=15)
        # Independent pure-function replay against the stored bounds.
        replay = check_raw_param_domain(rd["bounds"], [params], abs_tol=rd["abs_tol"])
        self.assertEqual(replay["raw_param_in_domain"], [False])
        self.assertEqual(replay["raw_param_outside"], [["n_rows"]])
        for name, bounds in rd["bounds"].items():
            if name == "n_rows":
                continue
            value = params[name]
            self.assertGreaterEqual(value, bounds["min"] - 1e-9, msg=name)
            self.assertLessEqual(value, bounds["max"] + 1e-9, msg=name)

    def test_combined_decision_blocks_surrogate_use(self):
        v = self.v
        self.assertFalse(v["in_domain"])
        self.assertEqual(v["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
        self.assertTrue(v["fallback_to_real_simulation"])
        self.assertFalse(v["domain_gate_failure"])
        self.assertTrue(v["domain_gate_effective"])
        self.assertFalse(self.hp["would_be_used"])
        self.assertFalse(self.hp["usable_for_design"])
        self.assertFalse(self.hp["in_domain"])
        # FEMM success + no gate leak -> verified OOD rejection.
        self.assertEqual(self.data["status"], "VERIFIED_OOD_REJECTED")

    def test_hard_prediction_reproducible_but_marked_unusable(self):
        v = self.v
        hp = self.hp
        self.assertFalse(hp["would_be_used"])
        self.assertIn("not a usable prediction", hp["note"])
        self.assertEqual(v["model_id"], MODEL_ID)
        self.assertEqual(v["version"], "v003")
        self.assertTrue(v["loaded_read_only"])
        self.assertFalse(v["refit"])
        self.assertTrue(v["model_files_unchanged_after_evaluation"])
        self.assertEqual(v["model_sha256"], sha256_file(MODEL_DIR / "model.joblib"))
        self.assertEqual(v["metadata_sha256"], sha256_file(MODEL_DIR / "metadata.json"))
        self.assertEqual(v["data_hash"], self.meta["data_hash"])
        self.assertEqual(v["model_type"], self.meta["model_type"])

        model, meta = load_predictor(MODEL_DIR)
        names = list(meta["feature_names"])
        Xq = np.array([feature_vector(self.data["ood_design"]["params"], names)], dtype=float)
        mean, std = predict_with_std(model, Xq)
        self.assertAlmostEqual(float(np.asarray(mean)[0]), hp["k_geom_pred"], places=12)
        self.assertAlmostEqual(float(np.asarray(std)[0]), hp["k_geom_std"], places=12)

        target = self.data["femm_target"]["metrics"]["geometry_factor_total"]
        self.assertEqual(hp["k_geom_target_femm"], target)
        self.assertAlmostEqual(hp["abs_error"], abs(hp["k_geom_pred"] - target), places=12)
        self.assertAlmostEqual(hp["signed_error"], hp["k_geom_pred"] - target, places=12)
        self.assertAlmostEqual(hp["rel_error"], abs(hp["k_geom_pred"] - target) / abs(target), places=12)
        self.assertAlmostEqual(hp["rel_error_pct"], hp["rel_error"] * 100.0, places=10)
        self.assertGreater(hp["rel_error_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
