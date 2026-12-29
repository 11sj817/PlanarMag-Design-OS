"""Read-only validation of the V0.1.7 additional held-out check artifact.

These tests never run FEMM and never modify the main database, the frozen v003
model artifacts or the official v003 evaluation files.  They validate the
compact JSON against pure feature/domain/layout functions, reproduce the frozen
v003 predictions in memory (read-only model load), replay DB uniqueness checks
read-only, and exercise the pure classification/summary helpers in the V0.1.7
runner script.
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

from planarmag.core.io import sha256_file, sha256_text
from planarmag.experiments.domain import check_raw_param_domain
from planarmag.experiments.features import (
    FEATURE_NAMES,
    family_id,
    feature_vector,
    physical_design_hash,
)
from planarmag.experiments.models import load_predictor, predict_with_std, regression_metrics
from planarmag.solvers.femm.adapter import FemmViaCoupon

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "via-coupon-kgeom-dc"
ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "additional_heldout_check_v017.json"
MD_PATH = ROOT / "docs" / "research" / "additional_heldout_check_v017.md"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
SCRIPT_PATH = ROOT / "scripts" / "run_v003_additional_heldout_v017.py"
V016_ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json"
V015_ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "ood_family_check_v015.json"
RAW_TEMP_DIR = Path(r"D:\Temp\19863\opencode\femm_v003_extra_tmp")
MAX_JSON_BYTES = 150 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")
OFFICIAL_EVAL_NAMES = ("evaluation.json", "evaluation_verify.json", "evaluation_verify2.json")
EXPECTED_OFFICIAL_HASHES = {
    "evaluation.json": "f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999",
    "evaluation_verify.json": "9b9a4040ee79ff77ef92b1fafa6c4fd5718c38e9ab5f4b11b96078761703eaf1",
    "evaluation_verify2.json": "7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e",
}

EXPECTED_POINTS = {
    "H1": {
        "coupon_id": "v017-r3c2-staggered-p1.1x1.1",
        "n_cols": 2,
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.1,
        "k_target": 1.3224232039170798,
        "k_pred": 1.3205208222612193,
        "k_std": 0.04114249281760814,
        "rel_error_pct": 0.14385573772644014,
        "verdict": "IN_DOMAIN_PASS",
    },
    "H2": {
        "coupon_id": "v017-r3c3-staggered-p1.3x1.1",
        "n_cols": 3,
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.1,
        "k_target": 1.5181326112286124,
        "k_pred": 1.5156373055467809,
        "k_std": 0.03941026487571421,
        "rel_error_pct": 0.16436677951421572,
        "verdict": "IN_DOMAIN_PASS",
    },
    "H3": {
        "coupon_id": "v017-r3c4-staggered-p1.1x1.0",
        "n_cols": 4,
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.0,
        "k_target": 1.5879645070376072,
        "k_pred": 1.572608238196804,
        "k_std": 0.04316567230667908,
        "rel_error_pct": 0.9670410624889001,
        "verdict": "IN_DOMAIN_PASS",
    },
    "H4": {
        "coupon_id": "v017-r3c2-staggered-p1.3x1.2",
        "n_cols": 2,
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.2,
        "k_target": 1.3444025741126808,
        "k_pred": 1.3498416847088068,
        "k_std": 0.03870593668798724,
        "rel_error_pct": 0.4045745449212543,
        "verdict": "IN_DOMAIN_PASS",
    },
    "H5": {
        "coupon_id": "v017-r3c3-staggered-p1.4x1.18",
        "n_cols": 3,
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.18,
        "k_target": 1.526207385088966,
        "k_pred": 1.528207213365305,
        "k_std": 0.038828638571985125,
        "rel_error_pct": 0.13103253829574285,
        "verdict": "IN_DOMAIN_PASS",
    },
}

EXPECTED_OBSERVED_METRICS = {
    "n": 5,
    "r2": 0.9950513005412046,
    "mape_pct": 0.36217413258931064,
    "max_abs_rel_error_pct": 0.9670410624889001,
    "mae": 0.005438579010192068,
    "rmse": 0.007473203280161614,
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
    spec = importlib.util.spec_from_file_location("run_v003_additional_heldout_v017_under_test", SCRIPT_PATH)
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
    return sha256_text(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def _read_db_l2_rows_readonly() -> list[dict]:
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.split, s.group_id FROM samples s "
            "JOIN runs r ON r.run_id=s.run_id WHERE s.target_name='geometry_factor_total' "
            "AND s.tier='L2_FEMM_2D' AND s.solver='FEMM_CURRENT_FLOW' AND r.status='PASSED'"
        ).fetchall()
    finally:
        con.close()
    return [
        {
            "sample_id": r["sample_id"],
            "params": json.loads(r["params_json"]),
            "split": r["split"],
            "group_id": r["group_id"],
        }
        for r in rows
    ]


def _read_all_samples_readonly() -> list[dict]:
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        rows = con.execute("SELECT sample_id, params_json FROM samples").fetchall()
    finally:
        con.close()
    return [{"sample_id": r["sample_id"], "params": json.loads(r["params_json"])} for r in rows]


class V017ArtifactTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = ARTIFACT.read_text(encoding="utf-8")
        cls.data = json.loads(cls.text)
        cls.meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
        cls.designs = {d["point_id"]: d for d in cls.data["designs"]}
        cls.md_text = MD_PATH.read_text(encoding="utf-8") if MD_PATH.exists() else ""


class TestV017Basics(V017ArtifactTestBase):
    def test_artifact_exists_compact_and_sanitized(self):
        self.assertTrue(ARTIFACT.exists())
        self.assertLess(ARTIFACT.stat().st_size, MAX_JSON_BYTES)
        self.assertEqual(self.data["schema_version"], "1.0")
        self.assertEqual(self.data["check_id"], "additional_heldout_check_v017")
        self.assertEqual(self.data["kind"], "independent_additional_heldout_validation_data_with_real_femm_targets")
        self.assertEqual(self.data["hardware_status"], "NOT_RELEASED")
        self.assertTrue(self.data["observation_only"])
        self.assertFalse(self.data["official_v003_metrics_modified"])
        self.assertFalse(self.data["model_status_changed"])
        self.assertTrue(self.data["not_for_release"])
        self.assertTrue(MD_PATH.exists())
        self.assertGreater(MD_PATH.stat().st_size, 0)
        self.assertNotIn("D:\\Temp", self.text)
        self.assertNotIn("D:/Temp", self.text)
        self.assertNotIn("D:\\Temp", self.md_text)
        self.assertNotIn("D:/Temp", self.md_text)
        self.assertIn("NOT_RELEASED", self.md_text)
        self.assertIn("observation-only", self.md_text)
        self.assertIn("不用于任何发布授权", self.md_text)

    def test_status_and_criteria_are_consistent_with_findings(self):
        d = self.data
        self.assertIn(
            d["status"],
            {"VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION", "VERIFIED_OOD_REJECTED", "MIXED", "FAILED"},
        )
        # Observed outcome: all five new points FEMM-verified, in-domain and within 2.0%.
        self.assertEqual(d["status"], "VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION")
        self.assertEqual(d["status_subtype"], "ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE")
        crit = d["pre_registered_criteria"]
        self.assertAlmostEqual(crit["in_domain_relative_error_tolerance"], 0.02, places=12)
        self.assertEqual(crit["raw_box_n_rows"], [1.0, 3.0])
        self.assertIn("1.093%", crit["tolerance_rationale"])
        self.assertIn("before any FEMM solve", crit["tolerance_rationale"])
        self.assertAlmostEqual(crit["time_box_s"], 60.0, places=12)
        self.assertEqual(crit["mesh_settings"]["mesh_size_mm"], 0.15)
        self.assertEqual(crit["mesh_settings"]["arc_max_deg"], 12.0)
        self.assertGreaterEqual(len(d["status_reasons"]), 8)
        joined = " ".join(d["status_reasons"])
        self.assertIn("IN_DOMAIN_PASS", joined)
        self.assertIn("独立汇总观察", joined)
        self.assertNotIn("域内大偏差（新 held-out", joined)
        self.assertEqual(len(d["limitations"]), 7)
        lim = " ".join(d["limitations"])
        self.assertIn("KI-14", lim)
        self.assertIn("same held-out family r3_staggered", lim)
        self.assertIn("NOT inserted into the main DB", lim)

    def test_integrity_claims_match_files_on_disk(self):
        integrity = self.data["integrity"]
        self.assertTrue(integrity["model_files_unchanged"])
        self.assertTrue(integrity["official_evaluation_files_unchanged"])
        self.assertTrue(integrity["db_unchanged"])
        self.assertFalse(integrity["model_status_changed"])
        self.assertFalse(integrity["model_retrained_or_refit"])
        self.assertFalse(integrity["main_db_written"])
        self.assertFalse(integrity["training_data_changed"])
        self.assertFalse(integrity["official_metrics_modified"])
        self.assertTrue(integrity["metadata_bounds_match_training"])
        self.assertFalse(integrity["v003_evaluation_refit"])
        model_sha = sha256_file(MODEL_DIR / "model.joblib")
        meta_sha = sha256_file(MODEL_DIR / "metadata.json")
        self.assertEqual(model_sha, "ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593")
        self.assertEqual(meta_sha, "97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d")
        self.assertEqual(set(integrity["model_files"]), {"model.joblib", "metadata.json"})
        self.assertEqual(integrity["model_files"]["model.joblib"]["sha256_before"], model_sha)
        self.assertEqual(integrity["model_files"]["model.joblib"]["sha256_after"], model_sha)
        self.assertEqual(integrity["model_files"]["metadata.json"]["sha256_before"], meta_sha)
        self.assertEqual(integrity["model_files"]["metadata.json"]["sha256_after"], meta_sha)
        for info in integrity["model_files"].values():
            self.assertTrue(info["unchanged"])
        self.assertEqual(set(integrity["official_evaluation_files"]), set(OFFICIAL_EVAL_NAMES))
        for name in OFFICIAL_EVAL_NAMES:
            info = integrity["official_evaluation_files"][name]
            sha = sha256_file(MODEL_DIR / name)
            self.assertEqual(info["sha256_before"], sha, msg=name)
            self.assertEqual(info["sha256_after"], sha, msg=name)
            self.assertEqual(sha, EXPECTED_OFFICIAL_HASHES[name], msg=name)
            self.assertEqual(info["path"], f"artifacts/models/{MODEL_ID}/v003/{name}")
            self.assertTrue(info["unchanged"], msg=name)
        self.assertEqual(integrity["v003_model_status_in_db_readonly"], "RELEASED_RESEARCH")
        db_sha = sha256_file(DB_PATH)
        census = self.data["db_readonly_census"]
        self.assertEqual(census["sha256_before"], db_sha)
        self.assertEqual(census["sha256_after"], db_sha)
        self.assertEqual(census["size_bytes_before"], DB_PATH.stat().st_size)
        self.assertEqual(census["size_bytes_after"], DB_PATH.stat().st_size)
        self.assertEqual(census["mtime_ns_before"], census["mtime_ns_after"])
        self.assertTrue(census["unchanged"])
        for pid, d in self.designs.items():
            self.assertEqual(d["v003_evaluation"]["model_sha256"], model_sha, msg=pid)
            self.assertEqual(d["v003_evaluation"]["metadata_sha256"], meta_sha, msg=pid)
            self.assertEqual(d["v003_evaluation"]["data_hash"], self.meta["data_hash"], msg=pid)


class TestV017CensusAndSelection(V017ArtifactTestBase):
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
        self.assertEqual(census["training_sample_ids_count"], 32)
        self.assertTrue(census["training_ids_equal_FIT_plus_VAL"])
        self.assertEqual(census["test_sample_ids_count"], 4)
        self.assertEqual(census["verify_sample_ids_count"], 5)
        self.assertEqual(census["verify2_sample_ids_count"], 5)
        self.assertEqual(census["verify_groups_from_db"], ["r3_staggered"])
        self.assertEqual(census["verify2_groups_from_db"], ["r3_staggered"])
        self.assertEqual(census["validation_groups_from_db"], ["r1_rect", "r2_rect", "r2_staggered", "r3_rect"])
        self.assertEqual(census["v003_models_table_readonly_status"], "RELEASED_RESEARCH")
        self.assertIn("LAYOUT_SCAN", census["layout_scan_note"])
        self.assertIn("pad_width_mm [6.5]", census["layout_scan_note"])
        self.assertEqual(census["r3_staggered_rows_in_db"], 14)
        self.assertEqual(census["r3_staggered_rows_in_training"], 0)
        existing = census["r3_staggered_existing_db_designs"]
        self.assertEqual(len(existing), 14)
        self.assertEqual(sum(1 for r in existing if r["split"] == "TEST"), 4)
        self.assertEqual(sum(1 for r in existing if r["split"] == "VERIFY"), 5)
        self.assertEqual(sum(1 for r in existing if r["split"] == "VERIFY2"), 5)
        self.assertEqual({r["group_id"] for r in existing}, {"r3_staggered"})

        # Independent read-only DB replay.
        rows = _read_db_l2_rows_readonly()
        self.assertEqual(len(rows), census["l2_femm_rows_total"])
        splits: dict[str, int] = {}
        for r in rows:
            splits[r["split"]] = splits.get(r["split"], 0) + 1
        self.assertEqual(splits, census["by_split"])
        train_ids = {r["sample_id"] for r in rows if r["split"] in ("FIT", "VAL")}
        self.assertEqual(train_ids, set(self.meta["training_sample_ids"]))
        db_r3 = [
            {
                "sample_id": r["sample_id"],
                "split": r["split"],
                "group_id": r["group_id"],
                "n_cols": int(r["params"]["n_cols"]),
                "pitch_x_mm": float(r["params"]["pitch_x_mm"]),
                "pitch_y_mm": float(r["params"]["pitch_y_mm"]),
            }
            for r in rows
            if family_id(r["params"]) == "r3_staggered"
        ]
        key = lambda x: (x["split"], x["group_id"], x["sample_id"])
        self.assertEqual(sorted(db_r3, key=key), sorted(existing, key=key))
        existing_combos = {(r["n_cols"], r["pitch_x_mm"], r["pitch_y_mm"]) for r in db_r3}
        self.assertEqual(len(existing_combos), 14)
        for pid, exp in EXPECTED_POINTS.items():
            combo = (exp["n_cols"], exp["pitch_x_mm"], exp["pitch_y_mm"])
            self.assertNotIn(combo, existing_combos, msg=pid)

        con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA query_only = ON")
            model_status = con.execute(
                "SELECT status FROM models WHERE model_id=? AND version='v003'", (MODEL_ID,)
            ).fetchone()["status"]
            all_versions = [
                (r["version"], r["status"], r["model_type"])
                for r in con.execute("SELECT version, status, model_type FROM models WHERE model_id=? ORDER BY version", (MODEL_ID,))
            ]
        finally:
            con.close()
        self.assertEqual(model_status, "RELEASED_RESEARCH")
        self.assertEqual(
            all_versions,
            [("v001", "CANDIDATE", "bootstrap_ridge_poly2"), ("v002", "CANDIDATE", "gpr"), ("v003", "RELEASED_RESEARCH", "gpr")],
        )
        self.assertEqual(
            census["models_table_versions_status"],
            [{"version": v, "status": s, "model_type": t} for v, s, t in all_versions],
        )

    def test_selection_claims_are_honest_about_same_family_and_domain(self):
        sel = self.data["design_selection"]
        self.assertEqual(sel["family"], "r3_staggered")
        self.assertTrue(sel["all_points_in_domain_pre_femm"])
        self.assertEqual(set(sel["pre_femm_domain_outside_z"]), set(EXPECTED_POINTS))
        self.assertTrue(all(v == 0.0 for v in sel["pre_femm_domain_outside_z"].values()))
        self.assertTrue(all(v == [] for v in sel["pre_femm_raw_outside"].values()))
        self.assertEqual(sel["n_new_designs"], 5)
        self.assertEqual(sel["n_existing_r3_staggered_in_db"], 14)
        self.assertEqual(sel["raw_box_ranges"]["n_rows"], [1, 3])
        self.assertEqual(sel["raw_box_ranges"]["n_cols"], [2, 4])
        self.assertEqual(sel["raw_box_ranges"]["pitch_x_mm"], [1.0, 1.4])
        self.assertEqual(sel["raw_box_ranges"]["pitch_y_mm"], [1.0, 1.2])
        self.assertIn("VERIFY2", sel["ki02_evidence_gap_note"])
        self.assertIn("同族", sel["ki02_evidence_gap_note"])
        self.assertIn("KI-14", sel["ki02_evidence_gap_note"])
        self.assertIn("n_rows=3", sel["non_degenerate_note"])
        self.assertIn("held-out", sel["not_unseen_family_note"])
        self.assertIn("不是 '未见几何族'", sel["not_unseen_family_note"])
        self.assertIn("rather than a grid enumeration", sel["feature_box_extra_constraint"])


class TestV017Designs(V017ArtifactTestBase):
    def test_five_designs_match_requested_geometry_and_fixed_defaults(self):
        self.assertEqual(len(self.data["designs"]), 5)
        self.assertEqual(list(self.designs.keys()), ["H1", "H2", "H3", "H4", "H5"])
        for pid, exp in EXPECTED_POINTS.items():
            d = self.designs[pid]
            p = d["params"]
            self.assertEqual(d["role"], "additional_heldout_r3_staggered")
            self.assertEqual(d["family"], "r3_staggered")
            self.assertEqual(d["coupon_id"], exp["coupon_id"])
            self.assertEqual(p["n_rows"], 3)
            self.assertEqual(p["n_cols"], exp["n_cols"])
            self.assertEqual(p["pattern"], "staggered")
            self.assertEqual(p["pitch_x_mm"], exp["pitch_x_mm"])
            self.assertEqual(p["pitch_y_mm"], exp["pitch_y_mm"])
            self.assertEqual(family_id(p), "r3_staggered")
            for key, value in FIXED_RAW.items():
                self.assertEqual(p[key], value, msg=f"{pid}.{key}")
            self.assertEqual(p["n_vias"], 3 * exp["n_cols"])
            self.assertEqual(d["physical_design_hash"], physical_design_hash(p))
            self.assertAlmostEqual(d["geometry_validation"]["layout"]["depth_mm"], 0.035, places=12)
            self.assertEqual(d["geometry_validation"]["layout"]["n_holes"], p["n_vias"])
            echo = d["geometry_validation"]["design_echo_matches_requested"]
            self.assertEqual(echo["n_rows"], 3)
            self.assertEqual(echo["n_cols"], exp["n_cols"])
            self.assertEqual(echo["pattern"], "staggered")
            self.assertEqual(echo["pitch_x_mm"], exp["pitch_x_mm"])
            self.assertEqual(echo["pitch_y_mm"], exp["pitch_y_mm"])
            for key, value in FIXED_RAW.items():
                self.assertEqual(echo[key], value, msg=f"{pid}.echo.{key}")
            self.assertIn("staggered", d["rationale"])
            self.assertTrue(d["rationale"])
            self.assertGreater(len(d["rationale"]), 80)

    def test_geometry_validation_passes_layout_non_degenerate_and_signature(self):
        for pid, d in self.designs.items():
            p = d["params"]
            geom = d["geometry_validation"]
            self.assertTrue(geom["coupon_dataclass_constructed"])
            self.assertTrue(geom["all_geometry_checks_pass"], msg=pid)
            checks = geom["checks"]
            for key, value in checks.items():
                if isinstance(value, bool):
                    self.assertTrue(value, msg=f"{pid}.{key}")
            web = round(min(p["pitch_x_mm"], p["pitch_y_mm"]) - p["finished_diameter_mm"], 6)
            self.assertAlmostEqual(checks["hole_to_hole_web_mm"], web, places=9)
            self.assertGreaterEqual(checks["hole_to_hole_web_mm"], 0.20)
            self.assertAlmostEqual(checks["array_span_y_mm"], 2 * p["pitch_y_mm"], places=9)
            self.assertAlmostEqual(checks["array_span_x_with_stagger_mm"], (p["n_cols"] - 1) * p["pitch_x_mm"] + 0.5 * p["pitch_x_mm"], places=9)
            expected_lx = p["inlet_length_mm"] + (p["n_cols"] - 1) * p["pitch_x_mm"] + 0.5 * p["pitch_x_mm"] + p["edge_margin_mm"]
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
            # Non-degenerate staggered array: row 1 is shifted by +px/2 relative to rows 0 and 2.
            holes = layout["holes"]
            for col in range(p["n_cols"]):
                h0 = next(h for h in holes if h["row"] == 0 and h["col"] == col)
                h1 = next(h for h in holes if h["row"] == 1 and h["col"] == col)
                h2 = next(h for h in holes if h["row"] == 2 and h["col"] == col)
                self.assertAlmostEqual(h1["x_mm"] - h0["x_mm"], 0.5 * p["pitch_x_mm"], places=9)
                self.assertAlmostEqual(h2["x_mm"], h0["x_mm"], places=9)
                self.assertAlmostEqual(h1["y_mm"] - h0["y_mm"], p["pitch_y_mm"], places=9)
                self.assertAlmostEqual(h2["y_mm"] - h1["y_mm"], p["pitch_y_mm"], places=9)
        self.assertEqual(self.designs["H1"]["geometry_validation"]["layout"]["n_holes"], 6)
        self.assertEqual(self.designs["H2"]["geometry_validation"]["layout"]["n_holes"], 9)
        self.assertEqual(self.designs["H3"]["geometry_validation"]["layout"]["n_holes"], 12)
        self.assertEqual(self.designs["H4"]["geometry_validation"]["layout"]["n_holes"], 6)
        self.assertEqual(self.designs["H5"]["geometry_validation"]["layout"]["n_holes"], 9)

    def test_uniqueness_claims_hold_against_db_artifacts_and_each_other(self):
        hashes = [d["physical_design_hash"] for d in self.designs.values()]
        sigs = [d["hole_layout_signature"] for d in self.designs.values()]
        self.assertEqual(len(set(hashes)), 5)
        self.assertEqual(len(set(sigs)), 5)

        db_rows = _read_db_l2_rows_readonly()
        db_params = [r["params"] for r in db_rows]
        db_hashes = {physical_design_hash(p) for p in db_params}
        db_sigs = {_hole_layout_signature(_coupon_from_params(p)) for p in db_params}

        all_samples = _read_all_samples_readonly()
        self.assertEqual(len(all_samples), 82)
        all_sample_hashes = set()
        for s in all_samples:
            p = s["params"]
            if all(k in p for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")):
                try:
                    all_sample_hashes.add(physical_design_hash(p))
                except Exception:
                    pass
        self.assertEqual(len(all_sample_hashes), 58)  # 58 L2 rows; 24 L1_DOWELL rows have no coupon geometry

        art_hashes = set()
        art_sigs = set()
        if V016_ARTIFACT.exists():
            for d in json.loads(V016_ARTIFACT.read_text(encoding="utf-8")).get("designs", []):
                art_hashes.add(d["physical_design_hash"])
                art_sigs.add(d["hole_layout_signature"])
        if V015_ARTIFACT.exists():
            od = json.loads(V015_ARTIFACT.read_text(encoding="utf-8")).get("ood_design", {})
            art_hashes.add(od["physical_design_hash"])
            art_sigs.add(_hole_layout_signature(_coupon_from_params(od["params"])))

        for pid, d in self.designs.items():
            u = d["uniqueness"]
            self.assertEqual(u["db_physical_design_matches"], [], msg=pid)
            self.assertEqual(u["db_geometry_layout_matches"], [], msg=pid)
            self.assertEqual(u["all_sample_physical_design_matches"], [], msg=pid)
            self.assertEqual(u["matches_v015_v016_artifact_designs"], [], msg=pid)
            self.assertEqual(u["matches_v015_v016_artifact_hole_layouts"], [], msg=pid)
            self.assertTrue(u["unique_physical_design_vs_db"], msg=pid)
            self.assertTrue(u["unique_hole_layout_vs_db"], msg=pid)
            self.assertTrue(u["unique_vs_all_db_samples"], msg=pid)
            self.assertTrue(u["unique_vs_v015_v016_artifacts"], msg=pid)
            self.assertTrue(u["unique_among_v017_points"], msg=pid)
            self.assertFalse(u["in_any_db_split"], msg=pid)
            self.assertNotIn(d["physical_design_hash"], db_hashes, msg=pid)
            self.assertNotIn(d["hole_layout_signature"], db_sigs, msg=pid)
            self.assertNotIn(d["physical_design_hash"], all_sample_hashes, msg=pid)
            self.assertNotIn(d["physical_design_hash"], art_hashes, msg=pid)
            self.assertNotIn(d["hole_layout_signature"], art_sigs, msg=pid)
            # r3_staggered is a held-out family label in TEST/VERIFY/VERIFY2, never in training.
            self.assertFalse(u["family_in_training_groups"], msg=pid)
            self.assertTrue(u["family_in_test_groups"], msg=pid)
            self.assertTrue(u["family_in_verify_groups"], msg=pid)
            self.assertTrue(u["family_in_verify2_groups"], msg=pid)
            self.assertTrue(u["family_in_any_v003_train_or_eval_split"], msg=pid)
        us = self.data["uniqueness_summary"]
        self.assertTrue(us["all_points_unique_physical_hash_vs_db"])
        self.assertTrue(us["all_points_unique_hole_layout_vs_db"])
        self.assertTrue(us["all_points_unique_vs_all_db_samples"])
        self.assertTrue(us["all_points_unique_vs_v015_v016_artifacts"])
        self.assertTrue(us["all_points_mutually_unique"])
        self.assertIn("BEFORE any FEMM run", us["note"])


class TestV017FemmTargets(V017ArtifactTestBase):
    def test_real_femm_solves_passed_with_kcl_and_default_settings(self):
        total_elapsed = 0.0
        for pid, d in self.designs.items():
            ft = d["femm"]
            p = d["params"]
            exp = EXPECTED_POINTS[pid]
            self.assertEqual(ft["status"], "VERIFIED_LIVE_DC", msg=pid)
            self.assertEqual(ft["solver_status"], "PASSED", msg=pid)
            self.assertTrue(ft["converged"], msg=pid)
            self.assertEqual(ft["tier"], "L2_FEMM_2D", msg=pid)
            self.assertEqual(ft["solver"], "FEMM current-flow (csolv) 2-D planar")
            self.assertEqual(ft["solver_version"], "FEMM 4.2 22Oct2023 / pyfemm 0.1.4")
            self.assertIn("DC conduction", ft["physics"])
            self.assertTrue(ft["femm_environment"]["available"])
            self.assertEqual(ft["femm_environment"]["pyfemm_version"], "0.1.4")
            self.assertIsNone(ft["femm_environment"]["error"])
            s = ft["settings"]
            self.assertEqual(s["frequency_hz"], 0.0)
            self.assertAlmostEqual(s["mesh_size_mm"], 0.15, places=12)
            self.assertAlmostEqual(s["arc_max_deg"], 12.0, places=12)
            self.assertAlmostEqual(s["temp_c"], 20.0, places=12)
            self.assertAlmostEqual(s["rho_effective_ohm_m"], 1.724e-8, places=15)
            self.assertAlmostEqual(s["conductivity_s_per_m"], 1.0 / 1.724e-8, places=6)
            self.assertGreater(s["conductivity_s_per_m"], 5.0e7)  # S/m, not 58
            self.assertAlmostEqual(s["depth_mm"], 0.035, places=12)
            self.assertEqual(s["plane"], "2D planar")
            self.assertIn("fixed 0 V", s["via_conductor"])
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
            expected_raw = [f"{d['coupon_id']}.anc", f"{d['coupon_id']}.fec", f"{d['coupon_id']}.json"]
            self.assertEqual(ft["raw_files_present_after_solve"], expected_raw)
            self.assertEqual(ft["analytical"]["n_vias"], float(p["n_vias"]))
            self.assertGreater(len(ft["via_currents_a"]), 1)
            self.assertAlmostEqual(m["geometry_factor_total"], exp["k_target"], places=9)
            self.assertAlmostEqual(m["sharing_factor"], self.designs[pid]["femm"]["metrics"]["sharing_factor"], places=12)
            self.assertIsInstance(ft["elapsed_s"], float)
            self.assertGreater(ft["elapsed_s"], 0.0)
            self.assertTrue(ft["started_at_utc"])
            self.assertTrue(ft["finished_at_utc"])
            total_elapsed += ft["elapsed_s"]
        rt = self.data["run_timing"]
        self.assertAlmostEqual(rt["total_femm_elapsed_s"], total_elapsed, places=9)
        self.assertLessEqual(rt["total_femm_elapsed_s"], 60.0)
        self.assertTrue(rt["within_time_box"])
        self.assertGreaterEqual(rt["total_femm_elapsed_s"], 0.0)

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
            self.assertGreater(m["geometry_factor_total"], 1.1)
            self.assertLess(m["geometry_factor_total"], 1.8)


class TestV017DomainPredictionAndSummary(V017ArtifactTestBase):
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
            # Feature box boundary points specifically.
            if pid == "H3":
                self.assertAlmostEqual(v["query_features"]["d_over_py"], 0.3, places=12)
                self.assertAlmostEqual(v["query_features"]["inv_sqrt_n"], 1.0 / math.sqrt(12), places=12)
            if pid == "H4":
                self.assertAlmostEqual(v["query_features"]["d_over_py"], 0.25, places=12)
            if pid == "H5":
                self.assertAlmostEqual(v["query_features"]["d_over_px"], 0.3 / 1.4, places=12)
                self.assertAlmostEqual(v["query_features"]["px_over_py"], 1.4 / 1.18, places=12)

    def test_hard_prediction_reproducible_from_frozen_model(self):
        model, meta = load_predictor(MODEL_DIR)
        names = list(meta["feature_names"])
        self.assertEqual(meta["feature_names"], FEATURE_NAMES)
        for pid, d in self.designs.items():
            exp = EXPECTED_POINTS[pid]
            v = d["v003_evaluation"]
            hp = v["hard_prediction"]
            Xq = np.array([feature_vector(d["params"], names)], dtype=float)
            mean, std = predict_with_std(model, Xq)
            k_pred = float(np.asarray(mean, dtype=float)[0])
            k_std = float(np.asarray(std, dtype=float)[0])
            self.assertAlmostEqual(hp["k_geom_pred"], k_pred, places=12)
            self.assertAlmostEqual(hp["k_geom_std"], k_std, places=12)
            self.assertAlmostEqual(hp["k_geom_pred"], exp["k_pred"], places=10)
            self.assertAlmostEqual(hp["k_geom_std"], exp["k_std"], places=12)
            self.assertTrue(hp["would_be_used"])
            self.assertEqual(hp["prediction_status"], "FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY")
            self.assertFalse(hp["usable_for_design"])

            target = d["femm"]["metrics"]["geometry_factor_total"]
            self.assertAlmostEqual(hp["k_geom_target_femm"], target, places=15)
            self.assertAlmostEqual(hp["k_geom_target_femm"], exp["k_target"], places=9)
            self.assertAlmostEqual(hp["abs_error"], abs(k_pred - target), places=12)
            self.assertAlmostEqual(hp["signed_error"], k_pred - target, places=12)
            rel = abs(k_pred - target) / abs(target)
            self.assertAlmostEqual(hp["rel_error"], rel, places=12)
            self.assertAlmostEqual(hp["rel_error_pct"], rel * 100.0, places=10)
            self.assertAlmostEqual(hp["rel_error_pct"], exp["rel_error_pct"], places=8)
            self.assertAlmostEqual(hp["signed_z_score_vs_gpr_std"], (k_pred - target) / k_std, places=10)
            self.assertAlmostEqual(hp["abs_z_score_vs_gpr_std"], abs((k_pred - target) / k_std), places=10)
            self.assertAlmostEqual(hp["std_over_abs_error"], k_std / abs(k_pred - target), places=9)
            self.assertEqual(hp["abs_error_within_1std"], abs(k_pred - target) <= k_std)
            self.assertEqual(hp["abs_error_within_2std"], abs(k_pred - target) <= 2.0 * k_std)
            self.assertTrue(hp["abs_error_within_1std"])
            self.assertTrue(hp["within_2pct_tolerance"])
            self.assertFalse(hp["in_domain_large_deviation"])
            self.assertFalse(hp["domain_gate_failure"])
            self.assertEqual(v["point_verdict"], exp["verdict"])
            self.assertLess(hp["rel_error_pct"], 2.0)
        # Observed worst point is H3 (N=12 boundary), the only point above 0.5%.
        self.assertLess(self.designs["H3"]["v003_evaluation"]["hard_prediction"]["rel_error_pct"], 1.0)
        self.assertGreater(self.designs["H3"]["v003_evaluation"]["hard_prediction"]["rel_error_pct"], 0.5)
        for pid in ("H1", "H2", "H4", "H5"):
            self.assertLess(self.designs[pid]["v003_evaluation"]["hard_prediction"]["rel_error_pct"], 0.5, msg=pid)

    def test_independent_summary_metrics_and_std_relation(self):
        summary = self.data["independent_observation_summary"]
        self.assertTrue(summary["observation_only"])
        self.assertFalse(summary["official_v003_metrics_modified"])
        self.assertEqual(summary["n_points"], 5)
        self.assertEqual(summary["n_femm_verified"], 5)
        self.assertEqual(summary["n_in_domain"], 5)
        self.assertEqual(summary["n_out_of_domain"], 0)
        self.assertEqual(summary["domain_coverage"], 1.0)
        self.assertEqual(summary["n_within_2pct_tolerance"], 5)
        self.assertEqual(summary["n_large_deviation"], 0)
        self.assertEqual(summary["large_deviation_points"], [])
        self.assertFalse(summary["new_gate_loophole_observed"])
        self.assertEqual(summary["max_rel_error_point"], "H3")
        self.assertEqual(set(summary["summary_table"]), set(EXPECTED_POINTS))

        # Recompute metrics directly with the pure library metric function.
        k_true = [self.designs[p]["femm"]["metrics"]["geometry_factor_total"] for p in EXPECTED_POINTS]
        k_pred = [self.designs[p]["v003_evaluation"]["hard_prediction"]["k_geom_pred"] for p in EXPECTED_POINTS]
        recomputed = regression_metrics(np.array(k_true, dtype=float), np.array(k_pred, dtype=float))
        m = summary["metrics_all_femm_verified_points"]
        self.assertEqual(m["n"], 5)
        for key in ("mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct", "mean_error_bias"):
            self.assertAlmostEqual(m[key], float(recomputed[key]), places=12, msg=key)
        for key, value in EXPECTED_OBSERVED_METRICS.items():
            self.assertAlmostEqual(m[key], value, places=9, msg=key)
        self.assertAlmostEqual(summary["metrics_in_domain_points"]["r2"], m["r2"], places=12)
        self.assertAlmostEqual(summary["max_rel_error_pct"], m["max_abs_rel_error_pct"], places=12)
        self.assertAlmostEqual(summary["max_rel_error_pct"], EXPECTED_OBSERVED_METRICS["max_abs_rel_error_pct"], places=9)

        # std vs error relation.
        sr = summary["std_error_relation"]
        stds = [self.designs[p]["v003_evaluation"]["hard_prediction"]["k_geom_std"] for p in EXPECTED_POINTS]
        abs_errs = [self.designs[p]["v003_evaluation"]["hard_prediction"]["abs_error"] for p in EXPECTED_POINTS]
        abs_zs = [abs(e) / s for e, s in zip(abs_errs, stds)]
        self.assertEqual(sr["n_points_with_std"], 5)
        self.assertAlmostEqual(sr["mean_gpr_std"], float(np.mean(stds)), places=12)
        self.assertAlmostEqual(sr["mean_abs_error"], float(np.mean(abs_errs)), places=12)
        self.assertAlmostEqual(sr["mae_over_mean_std"], float(np.mean(abs_errs)) / float(np.mean(stds)), places=12)
        self.assertAlmostEqual(sr["mean_abs_z"], float(np.mean(abs_zs)), places=12)
        self.assertAlmostEqual(sr["max_abs_z"], float(np.max(abs_zs)), places=12)
        self.assertEqual(sr["n_abs_error_within_1std"], 5)
        self.assertEqual(sr["n_abs_error_within_2std"], 5)
        for pid in EXPECTED_POINTS:
            hp = self.designs[pid]["v003_evaluation"]["hard_prediction"]
            self.assertAlmostEqual(sr["per_point_abs_z"][pid], hp["abs_z_score_vs_gpr_std"], places=12)
            self.assertAlmostEqual(sr["per_point_std_over_abs_error"][pid], hp["std_over_abs_error"], places=12)
            self.assertTrue(hp["abs_error_within_1std"])
        self.assertLess(sr["mean_abs_error"], sr["mean_gpr_std"])

    def test_summary_helper_reproduces_artifact_summary(self):
        mod = _load_runner_module()
        designs_out = list(self.data["designs"])
        replay = mod.summarize_observations(designs_out)
        summary = self.data["independent_observation_summary"]
        self.assertEqual(replay["n_points"], summary["n_points"])
        self.assertEqual(replay["n_femm_verified"], summary["n_femm_verified"])
        self.assertEqual(replay["n_in_domain"], summary["n_in_domain"])
        self.assertEqual(replay["domain_coverage"], summary["domain_coverage"])
        self.assertEqual(replay["max_rel_error_point"], summary["max_rel_error_point"])
        self.assertEqual(replay["large_deviation_points"], summary["large_deviation_points"])
        self.assertEqual(replay["new_gate_loophole_observed"], summary["new_gate_loophole_observed"])
        self.assertEqual(set(replay["summary_table"]), set(summary["summary_table"]))
        for key in ("mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct", "mean_error_bias"):
            self.assertAlmostEqual(
                replay["metrics_all_femm_verified_points"][key],
                summary["metrics_all_femm_verified_points"][key],
                places=12,
                msg=key,
            )
        for pid, row in replay["summary_table"].items():
            for key, val in row.items():
                if isinstance(val, float):
                    self.assertAlmostEqual(val, summary["summary_table"][pid][key], places=12, msg=f"{pid}.{key}")
                else:
                    self.assertEqual(val, summary["summary_table"][pid][key], msg=f"{pid}.{key}")
        # Synthetic summary edge cases: empty, OOD, and large-deviation classification.
        self.assertEqual(replay["n_large_deviation"], 0)
        synthetic = json.loads(json.dumps(designs_out))
        synthetic[0]["v003_evaluation"]["hard_prediction"]["k_geom_pred"] = 2.0
        synthetic[0]["v003_evaluation"]["hard_prediction"]["k_geom_target_femm"] = 1.0
        synthetic[0]["v003_evaluation"]["point_verdict"] = "IN_DOMAIN_LARGE_DEVIATION"
        replay2 = mod.summarize_observations(synthetic)
        self.assertEqual(replay2["n_large_deviation"], 1)
        self.assertEqual(replay2["large_deviation_points"], [synthetic[0]["point_id"]])
        self.assertTrue(replay2["new_gate_loophole_observed"])
        self.assertEqual(mod.summarize_observations([])["domain_coverage"], None)
        self.assertEqual(mod.point_verdict(True, False, 0.001), "FEMM_FAILED")
        self.assertEqual(mod.point_verdict(False, True, 0.5), "OOD_REJECTED")
        self.assertEqual(mod.point_verdict(True, True, 0.02), "IN_DOMAIN_PASS")
        self.assertEqual(mod.point_verdict(True, True, 0.0200001), "IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(mod.point_verdict(True, True, None), "IN_DOMAIN_LARGE_DEVIATION")


class TestV017ClassificationCleanupAndOfficial(V017ArtifactTestBase):
    def test_overall_status_helper_and_artifact_status(self):
        mod = _load_runner_module()
        osf = mod.overall_status
        self.assertEqual(
            osf(["IN_DOMAIN_PASS"] * 5),
            ("VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION", "ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE"),
        )
        self.assertEqual(
            osf(["OOD_REJECTED", "OOD_REJECTED"]),
            ("VERIFIED_OOD_REJECTED", "ALL_POINTS_OOD_REJECTED_WITH_FALLBACK"),
        )
        self.assertEqual(
            osf(["IN_DOMAIN_PASS", "OOD_REJECTED"]),
            ("MIXED", "MIXED_VERDICTS"),
        )
        self.assertEqual(
            osf(["IN_DOMAIN_PASS", "IN_DOMAIN_LARGE_DEVIATION"]),
            ("FAILED", "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE"),
        )
        self.assertEqual(osf(["FEMM_FAILED"]), ("FAILED", "FEMM_FAILED"))
        self.assertEqual(osf(["IN_DOMAIN_PASS"], integrity_ok=False), ("FAILED", "INTEGRITY_OR_CLEANUP_FAILURE"))
        self.assertEqual(osf(["IN_DOMAIN_PASS"], cleanup_ok=False), ("FAILED", "INTEGRITY_OR_CLEANUP_FAILURE"))
        actual_verdicts = [d["v003_evaluation"]["point_verdict"] for d in self.data["designs"]]
        self.assertEqual(actual_verdicts, ["IN_DOMAIN_PASS"] * 5)
        self.assertEqual(
            osf(actual_verdicts, integrity_ok=True, cleanup_ok=self.data["raw_cleanup"]["deleted"]),
            (self.data["status"], self.data["status_subtype"]),
        )

    def test_raw_cleanup_manifest_and_temp_dir_removed(self):
        cleanup = self.data["raw_cleanup"]
        self.assertEqual(cleanup["raw_dir"], "<TEMP>/femm_v003_extra_tmp/")
        self.assertTrue(cleanup["deleted"])
        self.assertFalse(cleanup["directory_exists_after_cleanup"])
        files = cleanup["files"]
        self.assertEqual(cleanup["total_files"], len(files))
        self.assertEqual(cleanup["total_files"], 15)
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
        self.assertEqual(set(by_point), set(EXPECTED_POINTS))
        self.assertEqual(sum(v["files"] for v in by_point.values()), cleanup["total_files"])
        self.assertEqual(sum(v["bytes"] for v in by_point.values()), cleanup["total_bytes"])
        for pid, entry in by_point.items():
            self.assertEqual(entry["files"], 3)
            self.assertEqual(entry["bytes"], sum(f["size_bytes"] for f in files if f["path"] in entry["file_names"]))
            self.assertEqual(
                set(entry["file_names"]),
                {f["path"] for f in files if f["path"].startswith(self.designs[pid]["coupon_id"])},
            )
        self.assertFalse(RAW_TEMP_DIR.exists())

    def test_official_reference_is_readonly_and_not_modified(self):
        ref = self.data["official_reference_comparison"]
        ev2 = json.loads((MODEL_DIR / "evaluation_verify2.json").read_text(encoding="utf-8"))
        evv = json.loads((MODEL_DIR / "evaluation_verify.json").read_text(encoding="utf-8"))
        ev0 = json.loads((MODEL_DIR / "evaluation.json").read_text(encoding="utf-8"))
        self.assertEqual(ref["official_verify2"]["n"], 5)
        self.assertEqual(ref["official_verify2"]["n"], ev2["metrics"]["n"])
        self.assertAlmostEqual(ref["official_verify2"]["domain_coverage"], 1.0, places=12)
        self.assertEqual(ref["official_verify2"]["metrics"], ev2["metrics"])
        self.assertEqual(ref["official_verify"]["metrics"], evv["metrics"])
        self.assertEqual(ref["official_verify"]["n"], 5)
        self.assertEqual(ref["official_test"]["n"], 4)
        self.assertEqual(ref["official_test"]["metrics"], ev0["test_metrics_independent"])
        self.assertAlmostEqual(ref["official_test"]["domain_coverage"], 1.0, places=12)
        # Official VERIFY2 reference values are only quoted, never overwritten.
        ov2 = ref["official_verify2"]["metrics"]
        self.assertAlmostEqual(ov2["r2"], 0.989194041805209, places=12)
        self.assertAlmostEqual(ov2["mape_pct"], 0.5953622904900072, places=12)
        self.assertAlmostEqual(ov2["max_abs_rel_error_pct"], 1.0930642881429384, places=12)
        # This independent check's metrics match its own summary, not official files.
        this = ref["this_independent_check"]
        self.assertEqual(this["n"], 5)
        self.assertAlmostEqual(this["domain_coverage"], 1.0, places=12)
        self.assertEqual(this["metrics"], self.data["independent_observation_summary"]["metrics_all_femm_verified_points"])
        for name in OFFICIAL_EVAL_NAMES:
            self.assertEqual(ref["official_files"][name], f"artifacts/models/{MODEL_ID}/v003/{name}")
            self.assertEqual(sha256_file(MODEL_DIR / name), EXPECTED_OFFICIAL_HASHES[name], msg=name)
        self.assertIn("Read-only reference", ref["note"])
        self.assertIn("must not replace official", ref["note"])
        self.assertIn("Independent read-only", self.data["scope"])
        self.assertIn("without changing DB, model", self.data["scope"])
        self.assertIn("KI-14", self.md_text)
        self.assertIn("新漏洞观察", self.md_text)


if __name__ == "__main__":
    unittest.main()
