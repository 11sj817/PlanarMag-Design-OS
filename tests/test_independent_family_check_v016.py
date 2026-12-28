"""Read-only validation of the V0.1.6 independent in-domain family check artifact.

These tests never run FEMM and never modify the main database or the v003
model artifacts.  They validate the compact JSON against pure feature/domain
functions, reproduce the frozen v003 hard predictions in memory, and exercise
the pure classification helpers in the V0.1.6 runner script.
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
import sqlite3
import unittest
from pathlib import Path

import numpy as np

from planarmag.core.io import sha256_file
from planarmag.experiments.domain import check_raw_param_domain
from planarmag.experiments.features import (
    FEATURE_NAMES,
    family_id,
    feature_vector,
    physical_design_hash,
)
from planarmag.experiments.models import load_predictor, predict_with_std
from planarmag.solvers.femm.adapter import FemmViaCoupon

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "via-coupon-kgeom-dc"
ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json"
MD_PATH = ROOT / "docs" / "research" / "independent_family_check_v016.md"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
SCRIPT_PATH = ROOT / "scripts" / "run_v003_independent_family_v016.py"
RAW_TEMP_DIR = Path(r"D:\Temp\19863\opencode\femm_independent_family_tmp")
MAX_JSON_BYTES = 150 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")

EXPECTED_POINTS = {
    "P1": {
        "role": "unseen_family_in_domain",
        "family": "r1_staggered",
        "coupon_id": "v016-r1c2-staggered-p1.4x1.2",
        "n_rows": 1,
        "n_cols": 2,
        "pattern": "staggered",
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.2,
        "verdict": "IN_DOMAIN_LARGE_DEVIATION",
    },
    "P2": {
        "role": "unseen_family_in_domain",
        "family": "r1_staggered",
        "coupon_id": "v016-r1c4-staggered-p1.3x1.1",
        "n_rows": 1,
        "n_cols": 4,
        "pattern": "staggered",
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.1,
        "verdict": "IN_DOMAIN_LARGE_DEVIATION",
    },
    "P3": {
        "role": "within_family_unseen_combination_control",
        "family": "r2_rect",
        "coupon_id": "v016-r2c4-rect-p1.4x1.2",
        "n_rows": 2,
        "n_cols": 4,
        "pattern": "rect",
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.2,
        "verdict": "IN_DOMAIN_PASS",
    },
}

FIXED_RAW = {
    "finished_diameter_mm": 0.30,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 4.0,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
}


def _load_runner_module():
    spec = importlib.util.spec_from_file_location("run_v003_independent_family_v016_under_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _coupon_from_params(params: dict) -> FemmViaCoupon:
    return FemmViaCoupon(
        coupon_id="test-only",
        n_rows=int(params["n_rows"]),
        n_cols=int(params["n_cols"]),
        pitch_x_m=float(params["pitch_x_mm"]) * 1e-3,
        pitch_y_m=float(params["pitch_y_mm"]) * 1e-3,
        finished_diameter_m=float(params["finished_diameter_mm"]) * 1e-3,
        plating_thickness_m=float(params["plating_um"]) * 1e-6,
        barrel_length_m=float(params["barrel_length_mm"]) * 1e-3,
        inlet_length_m=float(params["inlet_length_mm"]) * 1e-3,
        pad_width_m=float(params["pad_width_mm"]) * 1e-3,
        edge_margin_m=float(params["edge_margin_mm"]) * 1e-3,
        copper_thickness_m=float(params["copper_thickness_um"]) * 1e-6,
        pattern=str(params["pattern"]),
        temp_c=float(params["temp_c"]),
        total_current_a=1.0,
        mesh_size_m=0.15e-3,
        arc_max_deg=12.0,
    )


def _hole_layout_signature(coupon: FemmViaCoupon) -> str:
    layout = coupon.layout_mm()
    payload = {
        "length_x_mm": round(float(layout["length_x_mm"]), 9),
        "width_y_mm": round(float(layout["width_y_mm"]), 9),
        "depth_mm": round(float(layout["depth_mm"]), 9),
        "holes": [
            {
                "row": int(h["row"]),
                "col": int(h["col"]),
                "x_mm": round(float(h["x_mm"]), 9),
                "y_mm": round(float(h["y_mm"]), 9),
            }
            for h in layout["holes"]
        ],
    }
    from planarmag.core.io import sha256_text

    return sha256_text(json.dumps(payload, sort_keys=True, separators=(",", ":")))


class V016ArtifactTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = ARTIFACT.read_text(encoding="utf-8")
        cls.data = json.loads(cls.text)
        cls.meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
        cls.designs = {d["point_id"]: d for d in cls.data["designs"]}
        cls.md_text = MD_PATH.read_text(encoding="utf-8") if MD_PATH.exists() else ""


class TestV016Basics(V016ArtifactTestBase):
    def test_artifact_exists_compact_and_sanitized(self):
        self.assertTrue(ARTIFACT.exists())
        self.assertLess(ARTIFACT.stat().st_size, MAX_JSON_BYTES)
        self.assertEqual(self.data["schema_version"], "1.0")
        self.assertEqual(self.data["check_id"], "independent_family_check_v016")
        self.assertEqual(self.data["hardware_status"], "NOT_RELEASED")
        self.assertTrue(MD_PATH.exists())
        self.assertGreater(MD_PATH.stat().st_size, 0)
        self.assertNotIn("D:\\Temp", self.text)
        self.assertNotIn("D:/Temp", self.text)
        self.assertNotIn("D:\\Temp", self.md_text)
        self.assertNotIn("D:/Temp", self.md_text)
        self.assertIn("NOT_RELEASED", self.md_text)
        self.assertIn("FAILED", self.md_text)

    def test_status_and_criteria_are_consistent_with_findings(self):
        d = self.data
        self.assertIn(d["status"], {"VERIFIED_IN_DOMAIN_CHECK", "VERIFIED_OOD_REJECTED", "MIXED", "FAILED"})
        # Observed outcome: 2 in-domain large deviations (gate loophole) + 1 control pass.
        self.assertEqual(d["status"], "FAILED")
        self.assertEqual(d["status_subtype"], "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE")
        crit = d["acceptance_criteria"]
        self.assertAlmostEqual(crit["in_domain_relative_error_tolerance"], 0.02, places=12)
        self.assertEqual(crit["raw_box_n_rows"], [1.0, 3.0])
        self.assertIn("1.093%", crit["tolerance_rationale"])
        self.assertEqual(len(d["status_reasons"]), 5)
        joined = " ".join(d["status_reasons"])
        self.assertIn("门禁漏洞", joined)
        self.assertIn("IN_DOMAIN_PASS", joined)

    def test_integrity_claims_match_files_on_disk(self):
        integrity = self.data["integrity"]
        self.assertTrue(integrity["model_files_unchanged"])
        self.assertTrue(integrity["db_unchanged"])
        self.assertFalse(integrity["model_status_changed"])
        self.assertFalse(integrity["model_retrained_or_refit"])
        self.assertFalse(integrity["main_db_written"])
        self.assertFalse(integrity["training_data_changed"])
        self.assertTrue(integrity["metadata_bounds_match_training"])
        self.assertFalse(integrity["v003_evaluation_refit"])
        model_sha = sha256_file(MODEL_DIR / "model.joblib")
        meta_sha = sha256_file(MODEL_DIR / "metadata.json")
        self.assertEqual(integrity["model_files"]["model.joblib"]["sha256_before"], model_sha)
        self.assertEqual(integrity["model_files"]["model.joblib"]["sha256_after"], model_sha)
        self.assertEqual(integrity["model_files"]["metadata.json"]["sha256_before"], meta_sha)
        self.assertEqual(integrity["model_files"]["metadata.json"]["sha256_after"], meta_sha)
        self.assertEqual(self.designs["P1"]["v003_evaluation"]["model_sha256"], model_sha)
        self.assertEqual(self.designs["P1"]["v003_evaluation"]["metadata_sha256"], meta_sha)
        self.assertEqual(self.designs["P1"]["v003_evaluation"]["data_hash"], self.meta["data_hash"])
        self.assertEqual(integrity["v003_model_status_in_db_readonly"], "RELEASED_RESEARCH")
        census = self.data["db_readonly_census"]
        db_sha = sha256_file(DB_PATH)
        self.assertEqual(census["sha256_before"], db_sha)
        self.assertEqual(census["sha256_after"], db_sha)
        self.assertTrue(census["unchanged"])


class TestV016FamilyCensus(V016ArtifactTestBase):
    def test_census_matches_metadata_and_readonly_db(self):
        census = self.data["db_readonly_census"]
        self.assertEqual(census["opened_mode"], "ro&immutable=1 (PRAGMA query_only=ON)")
        self.assertEqual(census["l2_femm_rows_total"], 58)
        self.assertEqual(
            census["by_split"],
            {"FIT": 28, "LAYOUT_SCAN": 12, "TEST": 4, "VAL": 4, "VERIFY": 5, "VERIFY2": 5},
        )
        self.assertEqual(census["training_groups_metadata"], self.meta["training_groups"])
        self.assertEqual(census["test_groups_metadata"], self.meta["test_groups"])
        self.assertEqual(
            census["families_in_any_v003_train_or_eval_split"],
            ["r1_rect", "r2_rect", "r2_staggered", "r3_rect", "r3_staggered"],
        )
        self.assertEqual(census["unseen_families_inside_raw_n_rows_box"], ["r1_staggered"])
        self.assertEqual(census["verify_groups_from_db"], ["r3_staggered"])
        self.assertEqual(census["verify2_groups_from_db"], ["r3_staggered"])
        self.assertTrue(census["training_ids_equal_FIT_plus_VAL"])
        self.assertEqual(census["training_sample_ids_count"], len(self.meta["training_sample_ids"]))
        self.assertEqual(census["training_sample_ids_count"], 32)
        self.assertEqual(census["v003_models_table_readonly_status"], "RELEASED_RESEARCH")
        self.assertIn("LAYOUT_SCAN", census["layout_scan_note"])
        self.assertIn("pad_width_mm [6.5]", census["layout_scan_note"])

        checks = census["candidate_families_checked"]
        for name in ("r2_staggered", "r2_rect", "r3_rect", "r1_rect"):
            self.assertTrue(checks[name]["in_training_groups"], msg=name)
            self.assertFalse(checks[name]["eligible_as_unseen_in_domain_family"], msg=name)
        self.assertTrue(checks["r3_staggered"]["in_test_groups"])
        self.assertFalse(checks["r3_staggered"]["eligible_as_unseen_in_domain_family"])
        self.assertFalse(checks["r1_staggered"]["in_training_groups"])
        self.assertFalse(checks["r1_staggered"]["in_test_groups"])
        self.assertFalse(checks["r1_staggered"]["in_any_v003_train_or_eval_split"])
        self.assertTrue(checks["r1_staggered"]["eligible_as_unseen_in_domain_family"])

        # Independent read-only DB replay of the census basics.
        con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA query_only = ON")
            rows = con.execute(
                "SELECT s.sample_id, s.params_json, s.split, s.group_id FROM samples s JOIN runs r ON r.run_id=s.run_id "
                "WHERE s.target_name='geometry_factor_total' AND s.tier='L2_FEMM_2D' AND s.solver='FEMM_CURRENT_FLOW' "
                "AND r.status='PASSED'"
            ).fetchall()
            model_status = con.execute(
                "SELECT status FROM models WHERE model_id=? AND version='v003'", (MODEL_ID,)
            ).fetchone()["status"]
        finally:
            con.close()
        self.assertEqual(len(rows), census["l2_femm_rows_total"])
        splits = {}
        for r in rows:
            splits[r["split"]] = splits.get(r["split"], 0) + 1
        self.assertEqual(splits, census["by_split"])
        train_like = {r["sample_id"] for r in rows if r["split"] in ("FIT", "VAL")}
        self.assertEqual(train_like, set(self.meta["training_sample_ids"]))
        self.assertEqual(model_status, "RELEASED_RESEARCH")
        families_db = sorted({family_id(json.loads(r["params_json"])) for r in rows if r["split"] in ("FIT", "VAL", "TEST", "VERIFY", "VERIFY2")})
        self.assertEqual(families_db, census["families_in_any_v003_train_or_eval_split"])

    def test_family_selection_is_honest_about_degeneracy(self):
        fs = self.data["family_selection"]
        self.assertEqual(fs["chosen_family"], "r1_staggered")
        self.assertIn("r2_staggered", fs["rejected_example_families"])
        self.assertIn("r2_rect", fs["rejected_example_families"])
        self.assertIn("r3_rect", fs["rejected_example_families"])
        self.assertIn("n_rows=1", fs["degeneracy_note"])
        self.assertIn("marginal", fs["degeneracy_note"])
        self.assertIn("control", fs["within_family_unseen_combination_control"].lower())


class TestV016Designs(V016ArtifactTestBase):
    def test_three_designs_match_requested_geometry_and_fixed_defaults(self):
        self.assertEqual(len(self.data["designs"]), 3)
        self.assertEqual(list(self.designs.keys()), ["P1", "P2", "P3"])
        for pid, exp in EXPECTED_POINTS.items():
            d = self.designs[pid]
            p = d["params"]
            self.assertEqual(d["role"], exp["role"])
            self.assertEqual(d["family"], exp["family"])
            self.assertEqual(d["coupon_id"], exp["coupon_id"])
            self.assertEqual(family_id(p), exp["family"])
            for key in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm"):
                self.assertEqual(p[key], exp[key], msg=f"{pid}.{key}")
            for key, value in FIXED_RAW.items():
                self.assertEqual(p[key], value, msg=f"{pid}.{key}")
            self.assertEqual(p["n_vias"], exp["n_rows"] * exp["n_cols"])
            self.assertEqual(d["physical_design_hash"], physical_design_hash(p))
            self.assertAlmostEqual(d["geometry_validation"]["layout"]["depth_mm"], 0.035, places=12)
            self.assertEqual(d["geometry_validation"]["layout"]["n_holes"], p["n_vias"])
            self.assertEqual(d["geometry_validation"]["design_echo_matches_requested"]["n_rows"], exp["n_rows"])
            self.assertEqual(d["geometry_validation"]["design_echo_matches_requested"]["pattern"], exp["pattern"])

    def test_geometry_validation_passes_and_layout_is_consistent(self):
        for pid, d in self.designs.items():
            p = d["params"]
            geom = d["geometry_validation"]
            self.assertTrue(geom["coupon_dataclass_constructed"])
            self.assertTrue(geom["all_geometry_checks_pass"], msg=pid)
            checks = geom["checks"]
            for key, value in checks.items():
                if isinstance(value, bool):
                    self.assertTrue(value, msg=f"{pid}.{key}")
            web = round((min(p["pitch_x_mm"], p["pitch_y_mm"]) - p["finished_diameter_mm"]) * 1.0, 6)
            self.assertAlmostEqual(checks["hole_to_hole_web_mm"], web, places=9)
            self.assertGreaterEqual(checks["hole_to_hole_web_mm"], 0.20)
            self.assertAlmostEqual(checks["array_span_y_mm"], (p["n_rows"] - 1) * p["pitch_y_mm"], places=9)
            expected_lx = p["inlet_length_mm"] + (p["n_cols"] - 1) * p["pitch_x_mm"] + p["edge_margin_mm"]
            # For n_rows in {1,2} with staggered only on P1/P2 (n_rows=1 -> no shift) and rect on P3.
            self.assertAlmostEqual(geom["layout"]["length_x_mm"], expected_lx, places=9)
            self.assertAlmostEqual(geom["layout"]["width_y_mm"], p["pad_width_mm"], places=9)
            coupon = _coupon_from_params(p)
            layout = coupon.layout_mm()
            self.assertEqual(len(layout["holes"]), len(geom["layout"]["holes"]))
            for got, exp_h in zip(geom["layout"]["holes"], layout["holes"]):
                self.assertEqual(got["row"], exp_h["row"])
                self.assertEqual(got["col"], exp_h["col"])
                self.assertAlmostEqual(got["x_mm"], exp_h["x_mm"], places=9)
                self.assertAlmostEqual(got["y_mm"], exp_h["y_mm"], places=9)
            self.assertEqual(d["hole_layout_signature"], _hole_layout_signature(coupon))
        self.assertEqual(self.designs["P3"]["geometry_validation"]["layout"]["n_holes"], 8)

    def test_uniqueness_claims_hold_against_db_and_each_other(self):
        hashes = [d["physical_design_hash"] for d in self.designs.values()]
        sigs = [d["hole_layout_signature"] for d in self.designs.values()]
        self.assertEqual(len(set(hashes)), 3)
        self.assertEqual(len(set(sigs)), 3)

        con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                "SELECT s.params_json FROM samples s JOIN runs r ON r.run_id=s.run_id "
                "WHERE s.target_name='geometry_factor_total' AND s.tier='L2_FEMM_2D' "
                "AND s.solver='FEMM_CURRENT_FLOW' AND r.status='PASSED'"
            ).fetchall()
        finally:
            con.close()
        db_params = [json.loads(r["params_json"]) for r in rows]
        db_hashes = {physical_design_hash(p) for p in db_params}
        db_sigs = {_hole_layout_signature(_coupon_from_params(p)) for p in db_params}
        for pid, d in self.designs.items():
            u = d["uniqueness"]
            self.assertEqual(u["db_physical_design_matches"], [])
            self.assertEqual(u["db_geometry_layout_matches"], [])
            self.assertTrue(u["unique_physical_design_vs_db"])
            self.assertTrue(u["unique_hole_layout_vs_db"])
            self.assertTrue(u["unique_among_v016_points"])
            self.assertNotIn(d["physical_design_hash"], db_hashes, msg=pid)
            self.assertNotIn(d["hole_layout_signature"], db_sigs, msg=pid)
        # P1/P2 are the genuinely unseen family; P3 is explicitly a seen-family control.
        for pid in ("P1", "P2"):
            u = self.designs[pid]["uniqueness"]
            self.assertFalse(u["family_in_training_groups"])
            self.assertFalse(u["family_in_test_groups"])
            self.assertFalse(u["family_in_any_v003_train_or_eval_split"])
        u3 = self.designs["P3"]["uniqueness"]
        self.assertTrue(u3["family_in_training_groups"])
        self.assertTrue(u3["family_in_any_v003_train_or_eval_split"])
        self.assertTrue(self.data["uniqueness_summary"]["all_points_unique_physical_hash_vs_db"])
        self.assertTrue(self.data["uniqueness_summary"]["all_points_unique_hole_layout_vs_db"])
        self.assertTrue(self.data["uniqueness_summary"]["all_points_mutually_unique"])

    def test_r1_staggered_is_geometrically_identical_to_rect_twin(self):
        for pid in ("P1", "P2"):
            d = self.designs[pid]
            p = d["params"]
            twin = dict(p)
            twin["pattern"] = "rect"
            staggered_coupon = _coupon_from_params(p)
            rect_coupon = _coupon_from_params(twin)
            self.assertEqual(staggered_coupon.positions_m(), rect_coupon.positions_m())
            self.assertEqual(staggered_coupon.layout_mm(), rect_coupon.layout_mm())
            twin_obs = d["v003_evaluation"]["rect_twin_observation"]
            self.assertTrue(twin_obs["hole_layout_identical_to_staggered_query"])
            self.assertEqual(twin_obs["params"]["pattern"], "rect")
            self.assertEqual(twin_obs["db_physical_design_matches"], [])
            self.assertEqual(twin_obs["physical_design_hash"], physical_design_hash(twin))
            self.assertNotEqual(twin_obs["physical_design_hash"], d["physical_design_hash"])


class TestV016FemmTargets(V016ArtifactTestBase):
    def test_real_femm_solves_passed_with_kcl_and_default_settings(self):
        for pid, d in self.designs.items():
            ft = d["femm"]
            p = d["params"]
            self.assertEqual(ft["status"], "VERIFIED_LIVE_DC", msg=pid)
            self.assertEqual(ft["solver_status"], "PASSED", msg=pid)
            self.assertTrue(ft["converged"], msg=pid)
            self.assertEqual(ft["tier"], "L2_FEMM_2D")
            self.assertTrue(ft["femm_environment"]["available"])
            self.assertEqual(ft["femm_environment"]["pyfemm_version"], "0.1.4")
            s = ft["settings"]
            self.assertEqual(s["frequency_hz"], 0.0)
            self.assertAlmostEqual(s["mesh_size_mm"], 0.15, places=12)
            self.assertAlmostEqual(s["arc_max_deg"], 12.0, places=12)
            self.assertAlmostEqual(s["temp_c"], 20.0, places=12)
            self.assertAlmostEqual(s["rho_effective_ohm_m"], 1.724e-8, places=15)
            self.assertAlmostEqual(s["conductivity_s_per_m"], 1.0 / 1.724e-8, places=6)
            self.assertAlmostEqual(s["depth_mm"], 0.035, places=12)
            self.assertEqual(s["plane"], "2D planar")
            m = ft["metrics"]
            self.assertEqual(m["i_total_a"], 1.0)
            self.assertAlmostEqual(m["i_in_a"], 1.0, places=9)
            self.assertLess(m["i_in_residual_rel"], 1e-5)
            self.assertLess(m["kcl_via_residual_rel"], 1e-5)
            self.assertTrue(ft["kcl"]["current_residual_pass"])
            self.assertTrue(ft["kcl"]["kcl_residual_pass"])
            self.assertGreaterEqual(m["p_sheet_w"], 0.0)
            self.assertAlmostEqual(m["sum_via_current_a"], 1.0, places=9)
            self.assertIsInstance(ft["mesh"]["reported_nodes"], int)
            self.assertIsInstance(ft["mesh"]["reported_elements"], int)
            self.assertGreater(ft["mesh"]["reported_nodes"], 1000)
            self.assertGreater(ft["mesh"]["reported_elements"], 2000)
            expected_raw = [
                f"{d['coupon_id']}.anc",
                f"{d['coupon_id']}.fec",
                f"{d['coupon_id']}.json",
            ]
            self.assertEqual(ft["raw_files_present_after_solve"], expected_raw)
            self.assertEqual(ft["analytical"]["n_vias"], float(p["n_vias"]))
            self.assertGreater(len(ft["via_currents_a"]), 1)

    def test_kgeom_identity_and_via_current_consistency(self):
        for pid, d in self.designs.items():
            ft = d["femm"]
            m = ft["metrics"]
            currents = ft["via_currents_a"]
            n = len(currents)
            self.assertEqual(n, d["params"]["n_vias"], msg=pid)
            self.assertTrue(all(c > 0 for c in currents), msg=pid)
            self.assertAlmostEqual(m["geometry_factor_total"], m["r_total_eff_ohm"] / m["r_total_ideal_ohm"], places=12)
            self.assertAlmostEqual(m["r_total_eff_ohm"], m["r_sheet_eff_ohm"] + m["r_barrel_eff_ohm"], places=12)
            self.assertAlmostEqual(m["r_sheet_eff_ohm"], m["p_sheet_w"] / (m["i_in_a"] ** 2), places=12)
            self.assertAlmostEqual(m["geometry_factor_sheet"], m["r_sheet_eff_ohm"] / m["r_sheet_ideal_ohm"], places=12)
            self.assertAlmostEqual(
                m["geometry_factor_total"], m["r_total_eff_ohm"] / m["r_total_ideal_ohm"], places=12
            )
            self.assertAlmostEqual(
                m["r_total_ideal_ohm"], m["r_sheet_ideal_ohm"] + m["r_barrel_ideal_ohm"], places=12
            )
            single_r = ft["analytical"]["single_via_r_dc_ohm"]
            self.assertAlmostEqual(m["r_barrel_ideal_ohm"], single_r / n, places=12)
            self.assertAlmostEqual(m["r_barrel_eff_ohm"], single_r * m["sharing_factor"] / n, places=12)
            self.assertGreater(m["geometry_factor_total"], 1.0)
            self.assertGreaterEqual(m["sharing_factor"], 1.0 - 1e-12)
            self.assertAlmostEqual(sum(currents), m["sum_via_current_a"], places=12)
            self.assertAlmostEqual(min(currents), m["via_current_min_a"], places=12)
            self.assertAlmostEqual(max(currents), m["via_current_max_a"], places=12)
            mean = sum(currents) / n
            self.assertAlmostEqual(mean, m["via_current_mean_a"], places=12)
            std = math.sqrt(sum((c - mean) ** 2 for c in currents) / n)
            self.assertAlmostEqual(std, m["via_current_std_a"], places=12)
            sharing = n * sum(c * c for c in currents) / (sum(currents) ** 2)
            self.assertAlmostEqual(sharing, m["sharing_factor"], places=12)
            self.assertAlmostEqual(m["via_current_max_over_mean"], max(currents) / mean, places=12)
            self.assertAlmostEqual(m["via_current_min_over_mean"], min(currents) / mean, places=12)


class TestV016DomainAndPrediction(V016ArtifactTestBase):
    def test_query_features_and_domain_are_in_domain(self):
        names = list(self.meta["feature_names"])
        self.assertEqual(names, FEATURE_NAMES)
        self.assertEqual(len(names), 8)
        ad = self.meta["applicability_domain"]
        for pid, d in self.designs.items():
            v = d["v003_evaluation"]
            p = d["params"]
            self.assertEqual(v["feature_names"], names)
            expected_fv = feature_vector(p, names)
            actual_fv = [v["query_features"][n] for n in names]
            for a, b in zip(actual_fv, expected_fv):
                self.assertAlmostEqual(a, b, places=12)
            # Every feature lies inside the stored v003 metadata box -> outside_z=0, no outside features.
            for name, val in v["query_features"].items():
                lo = float(ad["feature_min"][name])
                hi = float(ad["feature_max"][name])
                self.assertGreaterEqual(val, lo - 1e-12, msg=f"{pid}.{name}")
                self.assertLessEqual(val, hi + 1e-12, msg=f"{pid}.{name}")
            fd = v["feature_domain"]
            self.assertTrue(fd["in_domain"])
            self.assertEqual(fd["outside_z"], 0.0)
            self.assertEqual(fd["outside_features"], [])
            self.assertEqual(fd["outside_feature_details"], [])
            self.assertAlmostEqual(fd["outside_z_limit"], 1.0, places=12)
            self.assertTrue(fd["metadata_feature_bounds_match_training"])
            self.assertEqual(fd["n_training_samples_used"], len(self.meta["training_sample_ids"]))
            self.assertEqual(fd["n_training_samples_used"], 32)
            # Raw-parameter box replay with pure function.
            rd = v["raw_param_domain"]
            self.assertTrue(rd["in_domain"])
            self.assertEqual(rd["outside"], [])
            self.assertEqual(rd["n_outside"], 0)
            self.assertEqual(rd["details"], {})
            self.assertEqual(rd["bounds"], self.meta["raw_param_domain"])
            self.assertAlmostEqual(rd["abs_tol"], 1e-9, places=15)
            replay = check_raw_param_domain(rd["bounds"], [p], abs_tol=rd["abs_tol"])
            self.assertEqual(replay["raw_param_in_domain"], [True])
            self.assertEqual(replay["raw_param_outside"], [[]])
            for name, bounds in rd["bounds"].items():
                self.assertGreaterEqual(p[name], bounds["min"] - 1e-9, msg=f"{pid}.{name}")
                self.assertLessEqual(p[name], bounds["max"] + 1e-9, msg=f"{pid}.{name}")
            self.assertTrue(v["in_domain"])
            self.assertEqual(v["decision"], "IN_DOMAIN")
            self.assertFalse(v["fallback_to_real_simulation"])
            self.assertEqual(v["model_id"], MODEL_ID)
            self.assertEqual(v["version"], "v003")
            self.assertEqual(v["model_type"], self.meta["model_type"])
            self.assertTrue(v["loaded_read_only"])
            self.assertFalse(v["refit"])

    def test_hard_prediction_reproducible_from_frozen_model(self):
        model, meta = load_predictor(MODEL_DIR)
        names = list(meta["feature_names"])
        self.assertEqual(meta["feature_names"], FEATURE_NAMES)
        for pid, d in self.designs.items():
            v = d["v003_evaluation"]
            hp = v["hard_prediction"]
            Xq = np.array([feature_vector(d["params"], names)], dtype=float)
            mean, std = predict_with_std(model, Xq)
            k_pred = float(np.asarray(mean, dtype=float)[0])
            k_std = float(np.asarray(std, dtype=float)[0])
            self.assertAlmostEqual(hp["k_geom_pred"], k_pred, places=12)
            self.assertAlmostEqual(hp["k_geom_std"], k_std, places=12)
            self.assertTrue(hp["would_be_used"])  # in_domain=True -> frozen surrogate would respond
            self.assertEqual(hp["prediction_status"], "FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY")
            self.assertFalse(hp["usable_for_design"])

            target = d["femm"]["metrics"]["geometry_factor_total"]
            self.assertAlmostEqual(hp["k_geom_target_femm"], target, places=15)
            self.assertAlmostEqual(hp["abs_error"], abs(k_pred - target), places=12)
            self.assertAlmostEqual(hp["signed_error"], k_pred - target, places=12)
            rel = abs(k_pred - target) / abs(target)
            self.assertAlmostEqual(hp["rel_error"], rel, places=12)
            self.assertAlmostEqual(hp["rel_error_pct"], rel * 100.0, places=10)
            self.assertAlmostEqual(hp["signed_z_score_vs_gpr_std"], (k_pred - target) / k_std, places=10)
            self.assertEqual(hp["within_2pct_tolerance"], rel <= 0.02)
            self.assertEqual(hp["in_domain_large_deviation"], rel > 0.02)
            self.assertEqual(hp["domain_gate_failure"], rel > 0.02)
            self.assertEqual(v["point_verdict"], EXPECTED_POINTS[pid]["verdict"])

    def test_observed_large_deviation_on_unseen_family_and_control_pass(self):
        p1 = self.designs["P1"]["v003_evaluation"]["hard_prediction"]
        p2 = self.designs["P2"]["v003_evaluation"]["hard_prediction"]
        p3 = self.designs["P3"]["v003_evaluation"]["hard_prediction"]
        # Primary unseen-family points are accepted in-domain yet deviate > 2% (gate loophole).
        for hp in (p1, p2):
            self.assertGreater(hp["rel_error_pct"], 2.0)
            self.assertGreater(hp["rel_error_pct"], 1.0930642881429384)  # worst frozen VERIFY2 held-out rel error
            self.assertGreater(hp["signed_error"], 0.0)  # surrogate over-predicts K
            self.assertFalse(hp["within_2pct_tolerance"])
            self.assertTrue(hp["would_be_used"])
        # Within-family 8-via control passes with tiny error.
        self.assertLess(p3["rel_error_pct"], 0.5)
        self.assertTrue(p3["within_2pct_tolerance"])
        self.assertEqual(self.designs["P1"]["v003_evaluation"]["point_verdict"], "IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(self.designs["P2"]["v003_evaluation"]["point_verdict"], "IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(self.designs["P3"]["v003_evaluation"]["point_verdict"], "IN_DOMAIN_PASS")

        cs = self.data["cross_point_summary"]
        self.assertEqual(cs["n_points"], 3)
        self.assertEqual(cs["n_femm_verified"], 3)
        self.assertEqual(cs["n_in_domain"], 3)
        self.assertEqual(cs["n_in_domain_pass"], 1)
        self.assertEqual(cs["n_in_domain_large_deviation"], 2)
        self.assertEqual(cs["gate_loophole_points"], ["P1", "P2"])
        self.assertEqual(cs["control_passed_points"], ["P3"])
        self.assertTrue(cs["domain_gate_failure"])
        self.assertFalse(cs["in_domain_check_passed"])
        self.assertAlmostEqual(cs["tolerance_pct"], 2.0, places=12)
        self.assertAlmostEqual(cs["max_in_domain_rel_error_pct"], max(p1["rel_error_pct"], p2["rel_error_pct"], p3["rel_error_pct"]), places=12)
        self.assertAlmostEqual(cs["min_in_domain_rel_error_pct"], min(p1["rel_error_pct"], p2["rel_error_pct"], p3["rel_error_pct"]), places=12)

    def test_rect_twin_observation_reproducible_and_quantifies_staggered_uplift(self):
        model, meta = load_predictor(MODEL_DIR)
        names = list(meta["feature_names"])
        for pid in ("P1", "P2"):
            d = self.designs[pid]
            v = d["v003_evaluation"]
            twin = v["rect_twin_observation"]
            hp = v["hard_prediction"]
            twin_params = dict(d["params"])
            twin_params["pattern"] = "rect"
            self.assertEqual(twin["params"], twin_params)
            Xq = np.array([feature_vector(twin_params, names)], dtype=float)
            mean, std = predict_with_std(model, Xq)
            twin_pred = float(np.asarray(mean, dtype=float)[0])
            twin_std = float(np.asarray(std, dtype=float)[0])
            self.assertAlmostEqual(twin["k_geom_pred"], twin_pred, places=12)
            self.assertAlmostEqual(twin["k_geom_std"], twin_std, places=12)
            self.assertTrue(twin["in_domain"])
            self.assertTrue(twin["hole_layout_identical_to_staggered_query"])
            self.assertAlmostEqual(twin["delta_k_pred_staggered_minus_rect"], hp["k_geom_pred"] - twin_pred, places=12)
            self.assertGreater(twin["delta_k_pred_staggered_minus_rect"], 0.04)
            self.assertGreater(hp["k_geom_std"], 1.5 * twin["k_geom_std"])
            # The rect twin prediction is much closer to the real FEMM target than the staggered one.
            target = hp["k_geom_target_femm"]
            self.assertLess(abs(twin_pred - target) / target, 0.01)
            self.assertGreater(abs(hp["k_geom_pred"] - target) / target, 0.04)
        self.assertNotIn("rect_twin_observation", self.designs["P3"]["v003_evaluation"])


class TestV016ClassificationAndCleanup(V016ArtifactTestBase):
    def test_point_and_overall_criteria_helpers(self):
        mod = _load_runner_module()
        self.assertAlmostEqual(mod.IN_DOMAIN_REL_TOL, 0.02, places=12)
        pv = mod.point_verdict
        self.assertEqual(pv(True, False, 0.001), "FEMM_FAILED")
        self.assertEqual(pv(False, False, 0.001), "FEMM_FAILED")
        self.assertEqual(pv(False, True, 0.5), "OOD_REJECTED")
        self.assertEqual(pv(True, True, 0.02), "IN_DOMAIN_PASS")
        self.assertEqual(pv(True, True, 0.0200001), "IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(pv(True, True, None), "IN_DOMAIN_LARGE_DEVIATION")

        osf = mod.overall_status
        self.assertEqual(
            osf(["IN_DOMAIN_PASS", "IN_DOMAIN_PASS"]),
            ("VERIFIED_IN_DOMAIN_CHECK", "ALL_IN_DOMAIN_POINTS_WITHIN_TOLERANCE"),
        )
        self.assertEqual(
            osf(["OOD_REJECTED", "OOD_REJECTED"]),
            ("VERIFIED_OOD_REJECTED", "ALL_POINTS_OOD_REJECTED_WITH_FALLBACK"),
        )
        self.assertEqual(
            osf(["IN_DOMAIN_PASS", "OOD_REJECTED"]),
            ("MIXED", "MIXED_IN_DOMAIN_PASS_AND_OOD_REJECTED"),
        )
        self.assertEqual(
            osf(["IN_DOMAIN_PASS", "IN_DOMAIN_LARGE_DEVIATION"]),
            ("FAILED", "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE"),
        )
        self.assertEqual(osf(["FEMM_FAILED"]), ("FAILED", "FEMM_FAILED"))
        self.assertEqual(osf(["IN_DOMAIN_PASS"], integrity_ok=False), ("FAILED", "INTEGRITY_OR_CLEANUP_FAILURE"))
        self.assertEqual(osf(["IN_DOMAIN_PASS"], cleanup_ok=False), ("FAILED", "INTEGRITY_OR_CLEANUP_FAILURE"))

        actual_verdicts = [d["v003_evaluation"]["point_verdict"] for d in self.data["designs"]]
        self.assertEqual(
            osf(actual_verdicts, integrity_ok=True, cleanup_ok=self.data["raw_cleanup"]["deleted"]),
            (self.data["status"], self.data["status_subtype"]),
        )

    def test_raw_cleanup_manifest_and_temp_dir_removed(self):
        cleanup = self.data["raw_cleanup"]
        self.assertEqual(cleanup["raw_dir"], "<TEMP>/femm_independent_family_tmp/")
        self.assertTrue(cleanup["deleted"])
        files = cleanup["files"]
        self.assertEqual(cleanup["total_files"], len(files))
        self.assertEqual(cleanup["total_files"], 9)
        self.assertEqual(cleanup["total_bytes"], sum(f["size_bytes"] for f in files))
        self.assertGreater(cleanup["total_bytes"], 0)
        expected_names = set()
        for d in self.data["designs"]:
            for ext in (".anc", ".fec", ".json"):
                expected_names.add(f"{d['coupon_id']}{ext}")
        self.assertEqual({f["path"] for f in files}, expected_names)
        self.assertEqual(len({f["path"] for f in files}), len(files))
        for f in files:
            self.assertRegex(f["sha256"], HEX64)
            self.assertGreater(f["size_bytes"], 0)
            self.assertNotIn(":", f["path"])
            self.assertNotIn("\\", f["path"])
        by_point = cleanup["by_point"]
        self.assertEqual(set(by_point), {"P1", "P2", "P3"})
        self.assertEqual(sum(v["files"] for v in by_point.values()), cleanup["total_files"])
        self.assertEqual(sum(v["bytes"] for v in by_point.values()), cleanup["total_bytes"])
        for pid, entry in by_point.items():
            self.assertEqual(entry["files"], 3)
            self.assertEqual(set(entry["file_names"]), {f["path"] for f in files if f["path"].startswith(self.designs[pid]["coupon_id"])})
        self.assertFalse(RAW_TEMP_DIR.exists())


if __name__ == "__main__":
    unittest.main()
