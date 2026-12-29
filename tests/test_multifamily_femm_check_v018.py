"""Read-only validation of the V0.1.8 multi-family FEMM check artifact.

These tests never run FEMM and never modify the main database, the frozen
v003 model artifacts, the historical v015/v016/v017 artifacts or the saved
V0.1.8 gate artifact.  They validate the compact JSON against pure
feature/layout/domain functions, reproduce frozen v003 predictions in memory
(read-only model load), replay uniqueness checks read-only against the DB and
historical artifacts, verify FEMM KCL/formula identities, cleanup manifest and
integrity hashes, and exercise the pure classification/summary helpers in the
V0.1.8 runner script.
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
    RAW_DOMAIN_PARAMS,
    family_id,
    feature_vector,
    physical_design_hash,
)
from planarmag.experiments.models import (
    applicability_domain,
    load_predictor,
    predict_with_std,
    regression_metrics,
)
from planarmag.solvers.femm.adapter import FemmViaCoupon

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "via-coupon-kgeom-dc"
ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "multifamily_femm_check_v018.json"
MD_PATH = ROOT / "docs" / "research" / "multifamily_femm_check_v018.md"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
SCRIPT_PATH = ROOT / "scripts" / "run_v018_multifamily_check.py"
DOMAIN_PY = ROOT / "src" / "planarmag" / "experiments" / "domain.py"
V015_ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "ood_family_check_v015.json"
V016_ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json"
V017_ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "additional_heldout_check_v017.json"
RAW_TEMP_DIR = Path(r"D:\Temp\19863\opencode\v018_multifamily_tmp")
MAX_JSON_BYTES = 150 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ABS_PATH_RE = re.compile(r"[A-Za-z]:[\\/]")

EXPECTED_MODEL_SHA = "ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593"
EXPECTED_METADATA_SHA = "97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d"
EXPECTED_DATA_HASH = "123b3f45187ef88582e0dddfc2560246d90966d478909687db777bf464c2e36b"
EXPECTED_OFFICIAL_HASHES = {
    "evaluation.json": "f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999",
    "evaluation_verify.json": "9b9a4040ee79ff77ef92b1fafa6c4fd5718c38e9ab5f4b11b96078761703eaf1",
    "evaluation_verify2.json": "7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e",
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
# point_id -> (family, n_rows, n_cols, pattern, pitch_x_mm, pitch_y_mm)
EXPECTED_POINTS = {
    "M1": ("r1_staggered", 1, 2, "staggered", 1.1, 1.1),
    "M2": ("r1_staggered", 1, 3, "staggered", 1.3, 1.2),
    "M3": ("r1_staggered", 1, 4, "staggered", 1.1, 1.0),
    "M4": ("r1_staggered", 1, 4, "staggered", 1.4, 1.2),
    "M5": ("r4_staggered", 4, 2, "staggered", 1.2, 1.1),
    "M6": ("r4_staggered", 4, 3, "staggered", 1.2, 1.1),
    "M7": ("r2_rect", 2, 3, "rect", 1.1, 1.1),
    "M8": ("r2_rect", 2, 2, "rect", 1.3, 1.1),
    "M9": ("r3_rect", 3, 3, "rect", 1.1, 1.1),
    "M10": ("r3_rect", 3, 4, "rect", 1.1, 1.0),
}
FAMILY_EXPECTED_COUNTS = {"r1_staggered": 4, "r4_staggered": 2, "r2_rect": 2, "r3_rect": 2}


def _load_runner_module():
    spec = importlib.util.spec_from_file_location("run_v018_multifamily_check_under_test", SCRIPT_PATH)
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


def _layout_signature(layout: dict) -> str:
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


def _read_db_l2_passed_rows() -> list[dict]:
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.target_value, s.split, s.group_id "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id "
            "WHERE s.target_name = 'geometry_factor_total' AND s.tier = 'L2_FEMM_2D' "
            "AND s.solver = 'FEMM_CURRENT_FLOW' AND r.status = 'PASSED' "
            "ORDER BY s.split, s.group_id, s.sample_id"
        ).fetchall()
    finally:
        con.close()
    return [
        {
            "sample_id": r["sample_id"],
            "params": json.loads(r["params_json"]),
            "target_value": float(r["target_value"]),
            "split": r["split"],
            "group_id": r["group_id"],
        }
        for r in rows
    ]


def _read_db_all_sample_hashes() -> tuple[dict[str, list[str]], int]:
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        rows = con.execute("SELECT sample_id, params_json FROM samples ORDER BY sample_id").fetchall()
    finally:
        con.close()
    out: dict[str, list[str]] = {}
    for r in rows:
        p = json.loads(r["params_json"])
        if not all(k in p for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")):
            continue
        try:
            h = physical_design_hash(p)
        except Exception:
            continue
        out.setdefault(h, []).append(r["sample_id"])
    return out, len(rows)


class V018ArtifactTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = _load_runner_module()
        cls.text = ARTIFACT.read_text(encoding="utf-8")
        cls.data = json.loads(cls.text)
        cls.md_text = MD_PATH.read_text(encoding="utf-8")
        cls.meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
        cls.designs = cls.data["designs"]
        cls.by_id = {d["point_id"]: d for d in cls.designs}


class TestV018Basics(V018ArtifactTestBase):
    def test_artifact_exists_compact_and_sanitized(self):
        self.assertTrue(ARTIFACT.exists())
        size = ARTIFACT.stat().st_size
        self.assertLess(size, MAX_JSON_BYTES)
        self.assertTrue(MD_PATH.exists())
        self.assertGreater(MD_PATH.stat().st_size, 0)
        self.assertEqual(self.data["schema_version"], "1.0")
        self.assertEqual(self.data["check_id"], "multifamily_femm_check_v018")
        self.assertEqual(self.data["hardware_status"], "NOT_RELEASED")
        self.assertTrue(self.data["observation_only"])
        self.assertFalse(self.data["official_verify2"])
        self.assertFalse(self.data["closes_ki14"])
        self.assertFalse(self.data["official_v003_metrics_modified"])
        self.assertFalse(self.data["model_status_changed"])
        self.assertTrue(self.data["not_for_release"])
        # No absolute host paths in the JSON or MD (use <TEMP>/... placeholders).
        self.assertIsNone(ABS_PATH_RE.search(self.text))
        self.assertIsNone(ABS_PATH_RE.search(self.md_text))
        self.assertNotIn("D:\\Temp", self.text)
        self.assertNotIn("C:\\Users", self.text)
        self.assertNotIn("D:\\Temp", self.md_text)
        self.assertNotIn("C:\\Users", self.md_text)

    def test_status_and_criteria_consistent_with_findings(self):
        d = self.data
        verdicts = [x["v003_eval"]["point_verdict"] for x in self.designs]
        expected = self.runner.overall_status(verdicts, integrity_ok=True, cleanup_ok=True)
        self.assertEqual((d["status"], d["status_subtype"]), expected)
        self.assertEqual(d["status"], "VERIFIED_MULTIFAMILY_OBSERVATION")
        self.assertEqual(
            d["status_subtype"], "MIXED_IN_DOMAIN_PASS_AND_OOD_REJECTED_NO_CURRENT_GATE_LOOPHOLE"
        )
        crit = d["pre_registered_criteria"]
        self.assertAlmostEqual(crit["in_domain_relative_error_tolerance"], 0.02, places=12)
        self.assertAlmostEqual(crit["time_box_s"], 180.0, places=12)
        self.assertEqual(crit["mesh_settings"]["mesh_size_mm"], 0.15)
        self.assertEqual(crit["mesh_settings"]["arc_max_deg"], 12.0)
        self.assertEqual(crit["mesh_settings"]["total_current_a"], 1.0)
        self.assertTrue(any("VERIFY2" in r for r in d["status_reasons"]))
        self.assertTrue(any("KI-14" in r for r in d["status_reasons"]))
        self.assertTrue(any("observation-only" in r for r in d["status_reasons"]))

    def test_pure_classification_helpers(self):
        r = self.runner
        self.assertEqual(r.point_verdict(True, True, 0.01), "IN_DOMAIN_PASS")
        self.assertEqual(r.point_verdict(True, True, 0.0200001), "IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(r.point_verdict(False, True, 0.05), "OOD_REJECTED")
        self.assertEqual(r.point_verdict(True, False, 0.01), "FEMM_FAILED")
        self.assertEqual(r.point_verdict(True, True, None), "IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(r.marginal_gate_verdict(True, True, True, 0.05), "MARGINAL_IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(r.marginal_gate_verdict(True, True, True, 0.01), "MARGINAL_IN_DOMAIN_PASS")
        self.assertEqual(r.marginal_gate_verdict(False, True, True, 0.01), "MARGINAL_OOD_REJECTED")
        self.assertEqual(r.marginal_gate_verdict(True, True, False, None), "FEMM_FAILED")
        self.assertEqual(
            r.overall_status(["IN_DOMAIN_PASS", "OOD_REJECTED"]),
            ("VERIFIED_MULTIFAMILY_OBSERVATION", "MIXED_IN_DOMAIN_PASS_AND_OOD_REJECTED_NO_CURRENT_GATE_LOOPHOLE"),
        )
        self.assertEqual(
            r.overall_status(["OOD_REJECTED", "OOD_REJECTED"]),
            ("VERIFIED_OOD_REJECTED", "ALL_POINTS_OOD_REJECTED_WITH_FALLBACK"),
        )
        self.assertEqual(
            r.overall_status(["IN_DOMAIN_PASS", "IN_DOMAIN_PASS"]),
            ("VERIFIED_IN_DOMAIN_OBSERVATION", "ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE"),
        )
        self.assertEqual(
            r.overall_status(["IN_DOMAIN_PASS", "IN_DOMAIN_LARGE_DEVIATION"]),
            ("FAILED", "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE_CURRENT_GATE"),
        )
        self.assertEqual(
            r.overall_status(["IN_DOMAIN_PASS", "FEMM_FAILED"]),
            ("FAILED", "FEMM_FAILED"),
        )
        self.assertEqual(
            r.overall_status(["IN_DOMAIN_PASS"], integrity_ok=False)[0],
            "FAILED",
        )
        self.assertEqual(
            r.overall_status(["IN_DOMAIN_PASS"], cleanup_ok=False)[0],
            "FAILED",
        )
        self.assertEqual(r.overall_status([])[0], "FAILED")

    def test_integrity_claims_match_files_on_disk(self):
        integ = self.data["integrity"]
        self.assertTrue(integ["model_files_unchanged"])
        self.assertTrue(integ["official_evaluation_files_unchanged"])
        self.assertTrue(integ["historical_artifacts_unchanged"])
        self.assertTrue(integ["db_unchanged"])
        self.assertFalse(integ["main_db_written"])
        self.assertFalse(integ["training_data_changed"])
        self.assertFalse(integ["model_retrained_or_refit"])
        self.assertFalse(integ["model_status_changed"])
        self.assertFalse(integ["official_metrics_modified"])
        # Frozen v003 files: recorded == known frozen hash == current on disk.
        self.assertEqual(integ["model_files"]["model.joblib"]["sha256_before"], EXPECTED_MODEL_SHA)
        self.assertEqual(integ["model_files"]["model.joblib"]["sha256_after"], EXPECTED_MODEL_SHA)
        self.assertEqual(integ["model_files"]["metadata.json"]["sha256_before"], EXPECTED_METADATA_SHA)
        self.assertEqual(sha256_file(MODEL_DIR / "model.joblib"), EXPECTED_MODEL_SHA)
        self.assertEqual(sha256_file(MODEL_DIR / "metadata.json"), EXPECTED_METADATA_SHA)
        self.assertEqual(self.meta["data_hash"], EXPECTED_DATA_HASH)
        # Official evaluation files: recorded == known == current.
        for name, expected_hash in EXPECTED_OFFICIAL_HASHES.items():
            self.assertEqual(integ["official_evaluation_files"][name]["sha256_before"], expected_hash)
            self.assertEqual(integ["official_evaluation_files"][name]["sha256_after"], expected_hash)
            self.assertEqual(sha256_file(MODEL_DIR / name), expected_hash)
        # Historical v015/v016/v017 artifacts unchanged since the run.
        for name, path in (
            ("ood_family_check_v015.json", V015_ARTIFACT),
            ("independent_family_check_v016.json", V016_ARTIFACT),
            ("additional_heldout_check_v017.json", V017_ARTIFACT),
        ):
            rec = integ["historical_artifacts"][name]
            self.assertRegex(rec["sha256_before"], HEX64)
            self.assertEqual(rec["sha256_before"], rec["sha256_after"])
            self.assertEqual(sha256_file(path), rec["sha256_before"])
        # Main DB: recorded == current and unchanged.
        db_now = sha256_file(DB_PATH)
        self.assertEqual(db_now, integ["db"]["sha256_before"])
        self.assertEqual(db_now, integ["db"]["sha256_after"])
        self.assertEqual(db_now, self.data["db_readonly_census"]["sha256_before"])
        self.assertEqual(db_now, self.data["db_readonly_census"]["sha256_after"])
        self.assertTrue(self.data["db_readonly_census"]["unchanged"])
        self.assertEqual(integ["v003_model_status_in_db_readonly"], "RELEASED_RESEARCH")


class TestV018CensusAndSelection(V018ArtifactTestBase):
    def test_census_matches_metadata_and_readonly_db(self):
        census = self.data["db_readonly_census"]
        self.assertEqual(census["opened_mode"], "ro&immutable=1 (PRAGMA query_only=ON)")
        self.assertEqual(census["all_samples_total"], 82)
        self.assertEqual(census["l2_passed_femm_rows_total"], 58)
        self.assertEqual(census["non_l2_samples_total"], 24)
        self.assertEqual(
            census["l2_by_split"],
            {"FIT": 28, "LAYOUT_SCAN": 12, "TEST": 4, "VAL": 4, "VERIFY": 5, "VERIFY2": 5},
        )
        self.assertEqual(
            census["l2_family_counts"],
            {
                "r1_rect": 7,
                "r2_rect": 8,
                "r2_staggered": 9,
                "r3_rect": 8,
                "r3_staggered": 14,
                "r4_rect": 3,
                "r4_staggered": 3,
                "r5_rect": 3,
                "r5_staggered": 3,
            },
        )
        self.assertEqual(census["training_sample_ids_count"], 32)
        self.assertTrue(census["training_ids_equal_FIT_plus_VAL"])
        self.assertEqual(census["test_sample_ids_count"], 4)
        self.assertEqual(census["verify_sample_ids_count"], 5)
        self.assertEqual(census["verify2_sample_ids_count"], 5)
        self.assertEqual(census["training_groups_metadata"], self.meta["training_groups"])
        self.assertEqual(census["test_groups_metadata"], self.meta["test_groups"])
        self.assertEqual(census["verify_groups_from_db"], ["r3_staggered"])
        self.assertEqual(census["verify2_groups_from_db"], ["r3_staggered"])
        self.assertEqual(census["v003_models_table_readonly_status"], "RELEASED_RESEARCH")
        # DB read-only check.
        rows = _read_db_l2_passed_rows()
        self.assertEqual(len(rows), 58)
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["group_id"]] = counts.get(r["group_id"], 0) + 1
        fam = {}
        for r in rows:
            f = family_id(r["params"])
            fam[f] = fam.get(f, 0) + 1
        self.assertEqual(fam, census["l2_family_counts"])
        self.assertEqual(
            set(self.meta["training_sample_ids"]),
            {r["sample_id"] for r in rows if r["split"] in ("FIT", "VAL")},
        )

    def test_family_distribution_and_params(self):
        families: dict[str, int] = {}
        for d in self.designs:
            pid = d["point_id"]
            self.assertIn(pid, EXPECTED_POINTS)
            fam, n_rows, n_cols, pattern, px, py = EXPECTED_POINTS[pid]
            p = d["params"]
            self.assertEqual(d["family"], fam)
            self.assertEqual(family_id(p), fam)
            self.assertEqual(p["n_rows"], n_rows)
            self.assertEqual(p["n_cols"], n_cols)
            self.assertEqual(p["pattern"], pattern)
            self.assertAlmostEqual(p["pitch_x_mm"], px, places=12)
            self.assertAlmostEqual(p["pitch_y_mm"], py, places=12)
            self.assertEqual(p["n_vias"], n_rows * n_cols)
            for k in RAW_DOMAIN_PARAMS:
                self.assertIn(k, p, msg=f"{pid} missing raw param {k}")
            for k, v in FIXED_RAW.items():
                self.assertAlmostEqual(float(p[k]), float(v), places=12, msg=f"{pid} {k}")
            families[fam] = families.get(fam, 0) + 1
        self.assertEqual(set(EXPECTED_POINTS), set(self.by_id))
        self.assertEqual(families, FAMILY_EXPECTED_COUNTS)
        self.assertGreaterEqual(len(families), 3)
        self.assertGreaterEqual(families.get("r1_staggered", 0), 2)
        self.assertTrue(
            all(self.by_id[f"M{i}"]["params"]["n_rows"] == 1 for i in (1, 2, 3, 4))
        )
        self.assertTrue(all(self.by_id[f"M{i}"]["degenerate_staggering"] for i in (1, 2, 3, 4)))
        self.assertFalse(any(self.by_id[f"M{i}"]["degenerate_staggering"] for i in (5, 6, 7, 8, 9, 10)))
        hist = self.data["historical_reference"]
        self.assertEqual(hist["design_counts"], {"v015": 1, "v016": 3, "v017": 5})
        self.assertEqual(hist["total_designs"], 9)
        self.assertEqual(hist["stored_layout_signature_mismatches"], [])


class TestV018DesignsAndUniqueness(V018ArtifactTestBase):
    def test_geometry_validation_passes_layout_and_signature(self):
        for d in self.designs:
            pid = d["point_id"]
            p = d["params"]
            geom = d["geometry_validation"]
            checks = geom["checks"]
            self.assertTrue(geom["all_geometry_checks_pass"], msg=pid)
            for k, v in checks.items():
                if isinstance(v, bool):
                    self.assertTrue(v, msg=f"{pid} {k}")
            self.assertTrue(checks["hole_to_hole_web_ge_0p20mm"])
            self.assertGreaterEqual(float(checks["hole_to_hole_web_mm"]), 0.20 - 1e-9)
            self.assertLessEqual(float(checks["array_span_y_mm"]) + 0.30 + 0.20, 4.0 + 1e-9)
            coupon = _coupon_from_params(p)
            layout = coupon.layout_mm()
            self.assertEqual(geom["layout"]["n_holes"], p["n_rows"] * p["n_cols"])
            self.assertEqual(len(geom["layout"]["holes"]), p["n_rows"] * p["n_cols"])
            self.assertAlmostEqual(geom["layout"]["length_x_mm"], layout["length_x_mm"], places=9)
            self.assertAlmostEqual(geom["layout"]["width_y_mm"], layout["width_y_mm"], places=9)
            self.assertAlmostEqual(geom["layout"]["depth_mm"], layout["depth_mm"], places=9)
            for h_stored, h_calc in zip(geom["layout"]["holes"], layout["holes"]):
                self.assertEqual(h_stored["row"], h_calc["row"])
                self.assertEqual(h_stored["col"], h_calc["col"])
                self.assertAlmostEqual(h_stored["x_mm"], h_calc["x_mm"], places=9)
                self.assertAlmostEqual(h_stored["y_mm"], h_calc["y_mm"], places=9)
            self.assertEqual(d["hole_layout_signature"], _layout_signature(layout))
            # Stagger rule: n_rows=1 staggered has no shift; non-degenerate staggered shifts odd rows by px/2.
            holes = geom["layout"]["holes"]
            for h in holes:
                shift = 0.5 * p["pitch_x_mm"] if (p["pattern"] == "staggered" and h["row"] % 2 == 1) else 0.0
                self.assertAlmostEqual(
                    h["x_mm"],
                    p["inlet_length_mm"] + h["col"] * p["pitch_x_mm"] + shift,
                    places=9,
                )
            if p["n_rows"] == 1 and p["pattern"] == "staggered":
                row0_x = sorted(h["x_mm"] for h in holes)
                rect_twin = dict(p)
                rect_twin["pattern"] = "rect"
                rect_x = sorted(h["x_mm"] for h in _coupon_from_params(rect_twin).layout_mm()["holes"])
                self.assertEqual(row0_x, rect_x)

    def test_uniqueness_claims_hold_against_db_artifacts_and_each_other(self):
        all_hashes, n_db_samples_total = _read_db_all_sample_hashes()
        self.assertEqual(n_db_samples_total, 82)
        # 58 L2_FEMM_2D coupon rows carry geometry; 24 L1_DOWELL rows have no coupon key.
        self.assertEqual(sum(len(v) for v in all_hashes.values()), 58)
        l2_rows = _read_db_l2_passed_rows()
        l2_layout_sigs: dict[str, list[str]] = {}
        for r in l2_rows:
            layout = _coupon_from_params(r["params"]).layout_mm()
            l2_layout_sigs.setdefault(_layout_signature(layout), []).append(r["sample_id"])
        art_hashes: dict[str, list[str]] = {}
        art_sigs: dict[str, list[str]] = {}
        d15 = json.loads(V015_ARTIFACT.read_text(encoding="utf-8"))
        od = d15["ood_design"]
        art_hashes.setdefault(od["physical_design_hash"], []).append("v015:ood")
        art_sigs.setdefault(_layout_signature(od["geometry_validation"]["layout"]), []).append("v015:ood")
        for tag, path in (("v016", V016_ARTIFACT), ("v017", V017_ARTIFACT)):
            data = json.loads(path.read_text(encoding="utf-8"))
            for x in data["designs"]:
                art_hashes.setdefault(x["physical_design_hash"], []).append(f"{tag}:{x['point_id']}")
                art_sigs.setdefault(
                    _layout_signature(x["geometry_validation"]["layout"]), []
                ).append(f"{tag}:{x['point_id']}")
        seen_hashes: set[str] = set()
        seen_sigs: set[str] = set()
        for d in self.designs:
            pid = d["point_id"]
            p = d["params"]
            h = physical_design_hash(p)
            sig = _layout_signature(_coupon_from_params(p).layout_mm())
            self.assertEqual(d["physical_design_hash"], h)
            self.assertEqual(d["hole_layout_signature"], sig)
            self.assertNotIn(h, all_hashes, msg=f"{pid} duplicates DB sample")
            self.assertNotIn(h, l2_layout_sigs, msg=f"{pid} hash collides with layout key")
            self.assertNotIn(sig, l2_layout_sigs, msg=f"{pid} duplicates DB hole layout")
            self.assertNotIn(h, art_hashes, msg=f"{pid} duplicates historical artifact hash")
            self.assertNotIn(sig, art_sigs, msg=f"{pid} duplicates historical artifact layout")
            self.assertNotIn(h, seen_hashes)
            self.assertNotIn(sig, seen_sigs)
            seen_hashes.add(h)
            seen_sigs.add(sig)
            u = d["uniqueness"]
            for key in (
                "db_physical_design_matches",
                "db_geometry_layout_matches",
                "db_all_sample_physical_design_matches",
                "matches_v015_v016_v017",
            ):
                self.assertEqual(u[key], [], msg=f"{pid} {key}")
            for key in (
                "unique_physical_design_vs_db",
                "unique_hole_layout_vs_db",
                "unique_vs_all_db_samples",
                "unique_vs_v015_v016_v017",
                "unique_among_v018_points",
            ):
                self.assertTrue(u[key], msg=f"{pid} {key}")
            fam = d["family"]
            self.assertEqual(u["family_in_training_groups"], fam in self.meta["training_groups"])
            self.assertEqual(u["family_in_test_groups"], fam in self.meta["test_groups"])
        self.assertEqual(len(seen_hashes), 10)
        self.assertEqual(len(seen_sigs), 10)
        us = self.data["uniqueness_summary"]
        self.assertTrue(us["all_points_unique_physical_hash_vs_db"])
        self.assertTrue(us["all_points_unique_hole_layout_vs_db"])
        self.assertTrue(us["all_points_unique_vs_all_82_db_samples_by_hash"])
        self.assertTrue(us["all_points_unique_vs_v015_v016_v017_hashes_and_layouts"])
        self.assertTrue(us["all_points_mutually_unique_hash_and_layout"])


class TestV018FemmTargets(V018ArtifactTestBase):
    def test_all_femm_solves_verified_with_default_settings_and_kcl(self):
        elapsed_sum = 0.0
        for d in self.designs:
            pid = d["point_id"]
            ft = d["femm"]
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
            self.assertAlmostEqual(s["depth_mm"], 0.035, places=12)
            self.assertAlmostEqual(s["precision"], 1e-9, places=15)
            self.assertAlmostEqual(s["min_angle_deg"], 25.0, places=12)
            self.assertAlmostEqual(s["rho_effective_ohm_m"], 1.724e-8, places=17)
            self.assertAlmostEqual(s["conductivity_s_per_m"] * s["rho_effective_ohm_m"], 1.0, places=12)
            m = ft["metrics"]
            self.assertEqual(m["i_total_a"], 1.0)
            self.assertAlmostEqual(m["i_in_a"], 1.0, places=9)
            self.assertAlmostEqual(m["sum_via_current_a"], 1.0, places=9)
            self.assertLess(m["i_in_residual_rel"], 1e-5)
            self.assertLess(m["kcl_via_residual_rel"], 1e-5)
            self.assertTrue(ft["kcl"]["current_residual_pass"])
            self.assertTrue(ft["kcl"]["kcl_residual_pass"])
            self.assertAlmostEqual(ft["kcl"]["current_residual_limit"], 1e-5, places=15)
            self.assertAlmostEqual(ft["kcl"]["kcl_residual_limit"], 1e-5, places=15)
            self.assertGreaterEqual(m["p_sheet_w"], 0.0)
            self.assertIsInstance(ft["mesh"]["reported_nodes"], int)
            self.assertIsInstance(ft["mesh"]["reported_elements"], int)
            self.assertGreater(ft["mesh"]["reported_nodes"], 1000)
            self.assertGreater(ft["mesh"]["reported_elements"], ft["mesh"]["reported_nodes"])
            self.assertGreater(ft["elapsed_s"], 0.0)
            elapsed_sum += float(ft["elapsed_s"])
            self.assertEqual(len(ft["raw_files_present_after_solve"]), 3)
        timing = self.data["run_timing"]
        self.assertTrue(timing["within_time_box"])
        self.assertLessEqual(timing["time_box_s"], 180.0)
        self.assertLessEqual(timing["total_femm_elapsed_s"], 180.0)
        self.assertAlmostEqual(timing["total_femm_elapsed_s"], elapsed_sum, places=6)
        self.assertGreaterEqual(timing["lock_wait_s"], 0.0)
        self.assertIsNone(timing["session_error"])

    def test_kgeom_identity_and_via_current_consistency(self):
        for d in self.designs:
            pid = d["point_id"]
            p = d["params"]
            ft = d["femm"]
            m = ft["metrics"]
            ana = ft["analytical"]
            n = p["n_rows"] * p["n_cols"]
            self.assertEqual(int(ana["n_vias"]), n)
            self.assertAlmostEqual(ana["r_total_ideal_equal_share_ohm"], ana["r_sheet_ideal_ohm"] + ana["r_barrel_ideal_equal_share_ohm"], places=15)
            self.assertAlmostEqual(ana["r_barrel_ideal_equal_share_ohm"], ana["single_via_r_dc_ohm"] / n, places=15)
            self.assertAlmostEqual(ana["r_sheet_ideal_ohm"], m["r_sheet_ideal_ohm"], places=15)
            self.assertAlmostEqual(ana["r_total_ideal_equal_share_ohm"], m["r_total_ideal_ohm"], places=15)
            self.assertGreater(m["geometry_factor_total"], 1.0)
            self.assertAlmostEqual(m["geometry_factor_total"], m["r_total_eff_ohm"] / m["r_total_ideal_ohm"], places=12)
            self.assertAlmostEqual(m["r_total_eff_ohm"], m["r_sheet_eff_ohm"] + m["r_barrel_eff_ohm"], places=12)
            self.assertAlmostEqual(m["r_sheet_eff_ohm"], m["p_sheet_w"] / (m["i_in_a"] ** 2), places=12)
            self.assertAlmostEqual(m["geometry_factor_sheet"], m["r_sheet_eff_ohm"] / m["r_sheet_ideal_ohm"], places=12)
            self.assertAlmostEqual(m["r_barrel_eff_ohm"], ana["single_via_r_dc_ohm"] * m["sharing_factor"] / n, places=12)
            self.assertAlmostEqual(m["r_total_eff_ohm"], m["r_total_ideal_ohm"] * m["geometry_factor_total"], places=12)
            currents = ft["via_currents_a"]
            self.assertEqual(len(currents), n)
            self.assertTrue(all(c > 0 for c in currents), msg=pid)
            self.assertAlmostEqual(sum(currents), m["sum_via_current_a"], places=10)
            self.assertAlmostEqual(min(currents), m["via_current_min_a"], places=12)
            self.assertAlmostEqual(max(currents), m["via_current_max_a"], places=12)
            self.assertAlmostEqual(sum(currents) / n, m["via_current_mean_a"], places=12)
            sharing = n * sum(c * c for c in currents) / (sum(currents) ** 2)
            self.assertAlmostEqual(sharing, m["sharing_factor"], places=12)
            self.assertAlmostEqual(m["via_current_max_over_mean"], max(currents) / (sum(currents) / n), places=12)


class TestV018DomainPredictionAndSummary(V018ArtifactTestBase):
    def _training(self):
        rows = _read_db_l2_passed_rows()
        by_id = {r["sample_id"]: r for r in rows}
        train_params = [by_id[i]["params"] for i in self.meta["training_sample_ids"]]
        names = list(self.meta["feature_names"])
        X_train = np.array([[float(x) for x in feature_vector(p, names)] for p in train_params], dtype=float)
        return names, train_params, X_train

    def test_feature_and_raw_domain_replay(self):
        names, train_params, X_train = self._training()
        self.assertEqual(names, FEATURE_NAMES)
        gate = self.data["gate_versions"]
        vm = gate["v003_model"]
        self.assertEqual(vm["feature_names"], names)
        self.assertEqual(vm["model_sha256"], EXPECTED_MODEL_SHA)
        self.assertEqual(vm["metadata_sha256"], EXPECTED_METADATA_SHA)
        self.assertEqual(vm["data_hash"], EXPECTED_DATA_HASH)
        self.assertEqual(vm["n_training_rows"], len(train_params))
        self.assertTrue(vm["metadata_feature_bounds_match_training"])
        self.assertFalse(vm["refit"])
        self.assertTrue(vm["loaded_read_only"])
        raw_domain = vm["raw_param_domain"]
        raw_tol = float(vm["raw_param_abs_tol"])
        outside_z_limit = float(vm["outside_z_limit"])
        self.assertEqual(set(raw_domain.keys()), set(RAW_DOMAIN_PARAMS))
        self.assertEqual(raw_domain, self.meta["raw_param_domain"])
        self.assertAlmostEqual(raw_tol, 1e-9, places=15)
        for d in self.designs:
            pid = d["point_id"]
            p = d["params"]
            ev = d["v003_eval"]
            self.assertEqual(ev["feature_names"], names)
            fv = [float(x) for x in feature_vector(p, names)]
            stored_fv = [ev["query_features"][n] for n in names]
            self.assertEqual(len(fv), len(names))
            for a, b in zip(stored_fv, fv):
                self.assertAlmostEqual(a, b, places=12)
            Xq = np.array([fv], dtype=float)
            fd = applicability_domain(X_train, names, Xq, outside_z_limit=outside_z_limit)
            stored_fd = ev["feature_domain"]
            self.assertEqual(stored_fd["in_domain"], bool(fd["in_domain"][0]), msg=pid)
            self.assertAlmostEqual(stored_fd["outside_z"], float(fd["outside_z"][0]), places=9)
            self.assertEqual(stored_fd["outside_features"], list(fd["outside_features"][0]))
            self.assertAlmostEqual(stored_fd["outside_z_limit"], outside_z_limit, places=12)
            self.assertEqual(stored_fd["n_training_samples_used"], len(train_params))
            self.assertTrue(stored_fd["metadata_bounds_match_training"])
            raw = check_raw_param_domain(raw_domain, [p], abs_tol=raw_tol)
            rd = ev["raw_param_domain"]
            self.assertEqual(rd["in_domain"], bool(raw["raw_param_in_domain"][0]), msg=pid)
            self.assertEqual(rd["outside"], list(raw["raw_param_outside"][0]), msg=pid)
            self.assertEqual(rd["details"], raw["raw_param_details"][0], msg=pid)
            self.assertAlmostEqual(rd["abs_tol"], raw_tol, places=15)

    def test_joint_and_combined_domain_consistency(self):
        J = "joint_feature_domain"
        for d in self.designs:
            pid = d["point_id"]
            ev = d["v003_eval"]
            fd, rd, jd = ev["feature_domain"], ev["raw_param_domain"], ev[J]
            self.assertIsInstance(jd["in_domain"], bool, msg=pid)
            self.assertEqual(
                ev["in_domain"],
                bool(fd["in_domain"] and rd["in_domain"] and jd["in_domain"]),
                msg=pid,
            )
            self.assertTrue(ev["combined_equals_and_of_feature_raw_joint"], msg=pid)
            self.assertEqual(ev["marginal_feature_raw_in_domain"], bool(fd["in_domain"] and rd["in_domain"]))
            self.assertEqual(ev["decision"], "IN_DOMAIN" if ev["in_domain"] else "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
            self.assertEqual(ev["fallback_to_real_simulation"], not ev["in_domain"])
            self.assertEqual(ev["hard_prediction"]["would_be_used"], ev["in_domain"])
            self.assertFalse(ev["hard_prediction"]["usable_for_design"])
        # Family-specific gate expectations under the current snapshot.
        for i in (1, 2, 3, 4):
            ev = self.by_id[f"M{i}"]["v003_eval"]
            self.assertTrue(ev["feature_domain"]["in_domain"])
            self.assertTrue(ev["raw_param_domain"]["in_domain"])
            self.assertTrue(ev["marginal_feature_raw_in_domain"])
            self.assertEqual(ev["feature_domain"]["outside_z"], 0.0)
            self.assertFalse(ev["joint_feature_domain"]["in_domain"])
            self.assertIn("degenerate_staggered_joint_feature", ev["joint_feature_domain"]["outside"])
            self.assertFalse(ev["in_domain"])
            self.assertEqual(ev["point_verdict"], "OOD_REJECTED")
            self.assertEqual(ev["marginal_gate_verdict"], "MARGINAL_IN_DOMAIN_LARGE_DEVIATION")
        for i in (5, 6):
            ev = self.by_id[f"M{i}"]["v003_eval"]
            self.assertFalse(ev["feature_domain"]["in_domain"])
            self.assertIn("n_rows", ev["feature_domain"]["outside_features"])
            self.assertFalse(ev["raw_param_domain"]["in_domain"])
            self.assertEqual(ev["raw_param_domain"]["outside"], ["n_rows"])
            self.assertGreater(ev["feature_domain"]["outside_z"], 1.0)
            self.assertFalse(ev["marginal_feature_raw_in_domain"])
            self.assertFalse(ev["in_domain"])
            self.assertEqual(ev["point_verdict"], "OOD_REJECTED")
            self.assertEqual(ev["marginal_gate_verdict"], "MARGINAL_OOD_REJECTED")
            det = ev["feature_domain"]["outside_feature_details"]
            self.assertEqual(len(det), 1)
            self.assertEqual(det[0]["feature"], "n_rows")
            self.assertAlmostEqual(det[0]["z"], ev["feature_domain"]["outside_z"], places=9)
        for i in (7, 8, 9, 10):
            ev = self.by_id[f"M{i}"]["v003_eval"]
            self.assertTrue(ev["feature_domain"]["in_domain"])
            self.assertTrue(ev["raw_param_domain"]["in_domain"])
            self.assertTrue(ev["joint_feature_domain"]["in_domain"])
            self.assertTrue(ev["in_domain"])
            self.assertEqual(ev["point_verdict"], "IN_DOMAIN_PASS")
            self.assertEqual(ev["marginal_gate_verdict"], "MARGINAL_IN_DOMAIN_PASS")

    def test_gate_version_and_joint_support_recorded(self):
        gate = self.data["gate_versions"]
        code = gate["domain_gate_code"]
        self.assertEqual(code["path_relative"], "src/planarmag/experiments/domain.py")
        self.assertRegex(code["sha256_at_import"], HEX64)
        self.assertRegex(code["sha256_at_end"], HEX64)
        self.assertIn(
            code["engine_used"],
            ("in_memory_readonly_snapshot_exec_of_domain_py", "fallback_local_pure_v017_degenerate_rule"),
        )
        support = gate["v003_model"]["joint_feature_support"]
        self.assertFalse(support["degenerate_staggered_joint_supported"])
        self.assertEqual(support["degenerate_staggered_training_row_count"], 0)
        self.assertEqual(support["n_training_rows"], 32)
        self.assertEqual(support["n_parsed_rows"], 32)
        self.assertTrue(support["rule"])
        saved = gate["saved_gate_artifact_v018_at_start"]
        self.assertEqual(saved["path_relative"], f"artifacts/models/{MODEL_ID}/domain_gate_general_support_v018.json")
        self.assertIsInstance(saved["exists"], bool)
        if saved["exists"]:
            self.assertRegex(saved["sha256"], HEX64)
            self.assertGreater(saved["size_bytes"], 0)
            self.assertTrue(saved.get("readable", False))
            self.assertEqual(saved.get("check_id"), "domain_gate_general_support_v018")
            if "rule_module_hash_matches_snapshot" in saved:
                self.assertEqual(
                    saved["rule_module_hash_matches_snapshot"],
                    saved.get("rule_module_sha256_at_generation") == code["sha256_at_import"],
                )
            # Reference-only: a later concurrent regeneration of the saved gate artifact is allowed.

    def test_joint_gate_replay_when_domain_py_unchanged(self):
        """Replay the joint/combined gate only if domain.py equals the recorded snapshot hash."""
        from planarmag.experiments import domain as domain_mod

        stored_sha = self.data["gate_versions"]["domain_gate_code"]["sha256_at_import"]
        current_sha = sha256_file(DOMAIN_PY)
        names, train_params, X_train = self._training()
        vm = self.data["gate_versions"]["v003_model"]
        Xq = np.array(
            [[float(x) for x in feature_vector(d["params"], names)] for d in self.designs],
            dtype=float,
        )
        if current_sha == stored_sha:
            raw_domain = domain_mod.resolve_raw_param_domain(self.meta, train_params)
            raw_tol = domain_mod.raw_param_tolerance_from_meta(self.meta)
            dom = domain_mod.evaluate_domain(
                X_train,
                names,
                Xq,
                train_params=train_params,
                query_params=[d["params"] for d in self.designs],
                raw_param_domain=raw_domain,
                outside_z_limit=float(vm["outside_z_limit"]),
                raw_param_abs_tol=raw_tol,
                meta=self.meta,
            )
            for i, d in enumerate(self.designs):
                ev = d["v003_eval"]
                self.assertEqual(bool(dom["in_domain"][i]), ev["in_domain"], msg=d["point_id"])
                self.assertEqual(
                    bool(dom["joint_feature_in_domain"][i]),
                    ev["joint_feature_domain"]["in_domain"],
                    msg=d["point_id"],
                )
                self.assertEqual(
                    list(dom["joint_feature_outside"][i]),
                    ev["joint_feature_domain"]["outside"],
                    msg=d["point_id"],
                )
        else:
            # Another agent updated domain.py after this artifact was generated; stored snapshot
            # hashes remain authoritative and the artifact must record both hashes.
            self.assertRegex(stored_sha, HEX64)
            self.assertRegex(self.data["gate_versions"]["domain_gate_code"]["sha256_at_end"], HEX64)
            self.assertTrue(
                self.data["gate_versions"]["domain_gate_code"]["sha256_at_end"]
                == self.data["gate_versions"]["domain_gate_code"]["sha256_at_import"]
                or self.data["gate_versions"]["domain_gate_code"]["changed_during_run"]
            )

    def test_hard_prediction_reproducible_from_frozen_model(self):
        model, meta = load_predictor(MODEL_DIR)
        names = list(meta["feature_names"])
        for d in self.designs:
            pid = d["point_id"]
            ev = d["v003_eval"]
            hp = ev["hard_prediction"]
            Xq = np.array([feature_vector(d["params"], names)], dtype=float)
            mean, std = predict_with_std(model, Xq)
            k_pred = float(np.asarray(mean, dtype=float)[0])
            k_std = float(np.asarray(std, dtype=float)[0])
            self.assertAlmostEqual(hp["k_geom_pred"], k_pred, places=11, msg=pid)
            self.assertAlmostEqual(hp["k_geom_std"], k_std, places=11, msg=pid)
            target = d["femm"]["metrics"]["geometry_factor_total"]
            self.assertEqual(hp["k_geom_target_femm"], target, msg=pid)
            self.assertAlmostEqual(hp["abs_error"], abs(k_pred - target), places=12)
            self.assertAlmostEqual(hp["signed_error"], k_pred - target, places=12)
            self.assertAlmostEqual(hp["rel_error"], abs(k_pred - target) / abs(target), places=12)
            self.assertAlmostEqual(hp["rel_error_pct"], hp["rel_error"] * 100.0, places=10)
            self.assertAlmostEqual(hp["signed_z_score_vs_gpr_std"], (k_pred - target) / k_std, places=10)
            self.assertAlmostEqual(hp["abs_z_score_vs_gpr_std"], abs((k_pred - target) / k_std), places=10)
            self.assertEqual(hp["within_2pct_tolerance"], bool(hp["rel_error"] <= 0.02))
            self.assertEqual(
                hp["in_domain_large_deviation_current_gate"],
                bool(ev["in_domain"] and not hp["within_2pct_tolerance"]),
            )
            self.assertEqual(
                ev["point_verdict"], self.runner.point_verdict(ev["in_domain"], True, hp["rel_error"])
            )
            self.assertEqual(
                ev["marginal_gate_verdict"],
                self.runner.marginal_gate_verdict(
                    ev["feature_domain"]["in_domain"],
                    ev["raw_param_domain"]["in_domain"],
                    True,
                    hp["rel_error"],
                ),
            )
            self.assertEqual(hp["k_geom_target_femm"], d["femm"]["metrics"]["geometry_factor_total"])
            self.assertEqual(ev["data_hash"], EXPECTED_DATA_HASH)

    def test_summary_and_family_statistics_reproducible(self):
        summary = self.data["summary"]
        expected = self.runner.summarize_observations(self.designs)
        # Compare key scalar fields and per-family aggregates.
        for k in (
            "n_points",
            "n_femm_verified",
            "n_in_domain_current_gate",
            "n_out_of_domain_current_gate",
            "n_marginal_feature_raw_in_domain",
            "n_within_2pct_tolerance",
            "n_large_deviation_current_gate",
            "large_deviation_points_current_gate",
            "new_gate_loophole_observed_current_gate",
            "max_rel_error_pct",
            "max_rel_error_point",
        ):
            self.assertEqual(summary[k], expected[k], msg=k)
        self.assertAlmostEqual(summary["domain_coverage_current_gate"], 0.4, places=12)
        self.assertAlmostEqual(summary["marginal_domain_coverage"], 0.8, places=12)
        for k in ("metrics_all_femm_verified_points", "metrics_in_domain_current_gate", "metrics_marginal_in_domain_points"):
            self.assertEqual(set(summary[k].keys()), set(expected[k].keys()))
            for mk, mv in expected[k].items():
                self.assertAlmostEqual(summary[k][mk], mv, places=10, msg=f"{k}.{mk}")
        self.assertEqual(set(summary["family_summary"].keys()), set(FAMILY_EXPECTED_COUNTS.keys()))
        for fam, row in summary["family_summary"].items():
            exp_row = expected["family_summary"][fam]
            for k in (
                "n_points",
                "n_femm_verified",
                "n_feature_in_domain",
                "n_raw_param_in_domain",
                "n_joint_feature_in_domain",
                "n_marginal_feature_raw_in_domain",
                "n_in_domain_current_gate",
                "n_within_2pct_tolerance",
                "in_domain_pass_points",
                "in_domain_large_deviation_points_current_gate",
                "marginal_large_deviation_points_pre_v017_gate",
                "ood_rejected_points_current_gate",
            ):
                self.assertEqual(row[k], exp_row[k], msg=f"{fam}.{k}")
            self.assertAlmostEqual(row["mean_rel_error_pct"], exp_row["mean_rel_error_pct"], places=10)
            self.assertAlmostEqual(row["max_rel_error_pct"], exp_row["max_rel_error_pct"], places=10)
            self.assertEqual(row["per_point_rel_error_pct"], exp_row["per_point_rel_error_pct"])
        # Independent numeric summary checks from the artifact values.
        self.assertEqual(summary["n_points"], 10)
        self.assertEqual(summary["n_femm_verified"], 10)
        self.assertEqual(summary["n_in_domain_current_gate"], 4)
        self.assertEqual(summary["n_out_of_domain_current_gate"], 6)
        self.assertEqual(summary["large_deviation_points_current_gate"], [])
        self.assertFalse(summary["new_gate_loophole_observed_current_gate"])
        self.assertEqual(summary["metrics_in_domain_current_gate"]["n"], 4)
        self.assertEqual(summary["metrics_all_femm_verified_points"]["n"], 10)
        self.assertAlmostEqual(
            summary["metrics_in_domain_current_gate"]["max_abs_rel_error_pct"],
            max(
                d["v003_eval"]["hard_prediction"]["rel_error_pct"]
                for d in self.designs
                if d["v003_eval"]["in_domain"]
            ),
            places=12,
        )
        self.assertEqual(self.by_id["M8"]["v003_eval"]["point_verdict"], "IN_DOMAIN_PASS")
        self.assertAlmostEqual(self.by_id["M8"]["v003_eval"]["hard_prediction"]["rel_error_pct"], 0.2604881041925042, places=10)

    def test_degenerate_r1_large_deviation_evidence_and_flags(self):
        summary = self.data["summary"]
        r1 = summary["r1_staggered_degenerate_analysis"]
        self.assertEqual(r1["n_points"], 4)
        self.assertEqual(r1["n_femm_verified"], 4)
        self.assertEqual(r1["marginal_in_domain_count"], 4)
        self.assertEqual(r1["current_gate_in_domain_count"], 0)
        self.assertEqual(r1["current_gate_ood_rejected_points"], ["M1", "M2", "M3", "M4"])
        self.assertIn("degenerate_staggered_joint_feature", r1["joint_outside_reasons"])
        self.assertEqual(r1["marginal_large_deviation_points_pre_v017_gate"], ["M1", "M2", "M3", "M4"])
        self.assertEqual(r1["current_gate_large_deviation_points"], [])
        self.assertTrue(r1["new_large_deviation_evidence_on_degenerate_r1_staggered"])
        self.assertTrue(r1["all_signed_errors_positive_pred_minus_target"])
        self.assertGreater(r1["mean_rel_error_pct"], 2.0)
        self.assertGreater(r1["max_rel_error_pct"], 4.0)
        for i in (1, 2, 3, 4):
            hp = self.by_id[f"M{i}"]["v003_eval"]["hard_prediction"]
            self.assertGreater(hp["rel_error_pct"], 2.0)
            self.assertGreater(hp["signed_error"], 0.0)
            self.assertFalse(hp["within_2pct_tolerance"])
            self.assertTrue(hp["marginal_gate_large_deviation"])
            self.assertFalse(hp["in_domain_large_deviation_current_gate"])
        r4 = summary["r4_staggered_ood_analysis"]
        self.assertEqual(r4["n_points"], 2)
        self.assertEqual(r4["n_femm_verified"], 2)
        self.assertTrue(r4["all_rejected_by_feature_and_raw"])
        self.assertEqual(r4["rejected_by_feature_and_raw_points"], ["M5", "M6"])
        self.assertEqual(set(r4["hard_prediction_rel_error_pct_observation_only"].keys()), {"M5", "M6"})
        self.assertTrue(summary["observation_only"])
        self.assertFalse(summary["official_verify2"])
        self.assertFalse(summary["closes_ki14"])
        # Explicit "new issue" nuance: r1 evidence is detected and reported, not hidden.
        self.assertTrue(any("新大偏差证据" in reason for reason in self.data["status_reasons"]))


class TestV018Cleanup(V018ArtifactTestBase):
    def test_raw_cleanup_manifest_and_temp_dir_removed(self):
        clean = self.data["raw_cleanup"]
        self.assertEqual(clean["raw_dir"], "<TEMP>/v018_multifamily_tmp/")
        self.assertTrue(clean["deleted"])
        self.assertFalse(clean["directory_exists_after_cleanup"])
        self.assertFalse(RAW_TEMP_DIR.exists())
        files = clean["files"]
        self.assertEqual(clean["total_files"], len(files))
        self.assertEqual(clean["total_files"], 3 * len(self.designs))
        self.assertEqual(clean["total_bytes"], sum(f["size_bytes"] for f in files))
        self.assertGreater(clean["total_bytes"], 0)
        names = {f["path"] for f in files}
        self.assertEqual(len(names), len(files))
        by_point = clean["by_point"]
        self.assertEqual(set(by_point.keys()), set(self.by_id.keys()))
        total_by_point = 0
        for pid, info in by_point.items():
            cid = self.by_id[pid]["coupon_id"]
            expected_names = {f"{cid}.anc", f"{cid}.fec", f"{cid}.json"}
            self.assertEqual(set(info["file_names"]), expected_names)
            self.assertEqual(info["files"], 3)
            self.assertEqual(info["bytes"], sum(f["size_bytes"] for f in files if f["path"] in expected_names))
            total_by_point += info["bytes"]
        self.assertEqual(total_by_point, clean["total_bytes"])
        for f in files:
            self.assertRegex(f["sha256"], HEX64)
            self.assertGreater(f["size_bytes"], 0)
            self.assertNotIn(":", f["path"])
            self.assertNotIn("\\", f["path"])
            self.assertFalse(f["path"].startswith("/"))
            suffix = f["path"].rsplit(".", 1)[-1]
            self.assertIn(suffix, ("anc", "fec", "json"))


if __name__ == "__main__":
    unittest.main()
