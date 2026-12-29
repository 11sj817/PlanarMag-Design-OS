"""Read-only tests for V0.1.7 domain-gate hardening against the KI-14 loophole.

These tests are purely offline/read-only: they never run FEMM, never refit, and
never write the main SQLite DB or the v003 model artifacts.  They verify:

* the new joint-feature support check rejects the unsupported degenerate
  ``staggered=1, n_rows<=1`` combination (``r1_staggered``) with explicit
  reason/fallback fields and warnings;
* ``r1_rect`` and ``r3_staggered`` remain in-domain, and raw-parameter OOD
  rejection is unchanged;
* legacy v003 metadata without a ``joint_feature_support`` field is inferred
  from training params/features, while stored metadata support is honored;
* the compact ``domain_gate_hardening_v017.json`` artifact and MD are
  consistent with the frozen v003 model, stored real FEMM v016 evidence,
  existing TEST/VERIFY2 evaluation files, and unchanged model/DB hashes.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np

from planarmag.core.io import sha256_file
from planarmag.experiments.domain import (
    DEGENERATE_STAGGERED_REASON,
    DOMAIN_FALLBACK_DECISION,
    DOMAIN_IN_DECISION,
    JOINT_SUPPORT_UNAVAILABLE_REASON,
    build_joint_feature_support,
    build_raw_param_domain,
    check_joint_feature_support,
    check_raw_param_domain,
    combine_domains,
    evaluate_domain,
    normalize_joint_feature_support,
    resolve_joint_feature_support,
)
from planarmag.experiments.features import FEATURE_NAMES, feature_vector
from planarmag.experiments.models import applicability_domain, load_predictor, predict_with_std

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "via-coupon-kgeom-dc"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "domain_gate_hardening_v017.json"
ART16 = ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json"
MD_PATH = ROOT / "docs" / "research" / "domain_gate_hardening_v017.md"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
MAX_JSON_BYTES = 100 * 1024

BASE_PARAMS = {
    "n_rows": 2,
    "n_cols": 4,
    "n_vias": 8,
    "pattern": "rect",
    "pitch_x_mm": 1.4,
    "pitch_y_mm": 1.2,
    "finished_diameter_mm": 0.3,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 4.0,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
}


def _params(**overrides):
    p = dict(BASE_PARAMS)
    p.update(overrides)
    p["n_vias"] = int(p["n_rows"]) * int(p["n_cols"])
    return p


def _read_l2_rows_readonly() -> list[dict]:
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.features_json, s.target_value, s.split, s.group_id "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id "
            "WHERE s.target_name='geometry_factor_total' AND s.tier='L2_FEMM_2D' "
            "AND s.solver='FEMM_CURRENT_FLOW' AND r.status='PASSED' "
            "ORDER BY s.split, s.sample_id"
        ).fetchall()
    finally:
        con.close()
    return [
        {
            "sample_id": r["sample_id"],
            "params": json.loads(r["params_json"]),
            "features": json.loads(r["features_json"]),
            "target_value": float(r["target_value"]),
            "split": r["split"],
            "group_id": r["group_id"],
        }
        for r in rows
    ]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _V003ContextMixin:
    @classmethod
    def _ensure_context(cls):
        if getattr(cls, "_ctx_ready", False):
            return
        cls.meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
        cls.art16 = json.loads(ART16.read_text(encoding="utf-8"))
        cls.designs16 = {d["point_id"]: d for d in cls.art16["designs"]}
        cls.all_rows = _read_l2_rows_readonly()
        train_ids = set(cls.meta["training_sample_ids"])
        cls.train_rows = [r for r in cls.all_rows if r["sample_id"] in train_ids]
        cls.train_params = [r["params"] for r in cls.train_rows]
        cls.X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in cls.train_params], dtype=float)
        cls._ctx_ready = True

    def _evaluate(self, params_list, *, meta=None, use_meta=True, train_params=None, raw_domain=None):
        self._ensure_context()
        rows = [params_list] if isinstance(params_list, dict) else list(params_list)
        Xq = np.array([feature_vector(p, FEATURE_NAMES) for p in rows], dtype=float)
        meta_arg = meta if meta is not None else self.meta
        kwargs = dict(
            train_params=self.train_params if train_params is None else train_params,
            query_params=rows,
            raw_param_domain=self.meta["raw_param_domain"] if raw_domain is None else raw_domain,
            outside_z_limit=float(self.meta["applicability_domain"].get("outside_z_limit", 1.0)),
            raw_param_abs_tol=float(self.meta.get("raw_param_abs_tol", 1e-9)),
        )
        if use_meta:
            kwargs["meta"] = meta_arg
        return evaluate_domain(self.X_train, FEATURE_NAMES, Xq, **kwargs)


class TestJointFeatureSupportPure(unittest.TestCase):
    def setUp(self):
        self.train = [
            _params(n_rows=1, n_cols=2, pattern="rect", pitch_x_mm=1.2, pitch_y_mm=1.2),
            _params(n_rows=2, n_cols=3, pattern="staggered", pitch_x_mm=1.2, pitch_y_mm=1.2),
            _params(n_rows=3, n_cols=2, pattern="rect", pitch_x_mm=1.0, pitch_y_mm=1.0),
        ]
        self.X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in self.train], dtype=float)

    def test_synthetic_r1_staggered_rejected_and_r1_rect_accepted(self):
        support = build_joint_feature_support(self.train)
        self.assertTrue(support["support_available"])
        self.assertFalse(support["degenerate_staggered_joint_supported"])
        self.assertEqual(support["n_parsed_rows"], 3)
        self.assertEqual(support["degenerate_staggered_training_row_count"], 0)

        staggered = _params(n_rows=1, n_cols=2, pattern="staggered", pitch_x_mm=1.2, pitch_y_mm=1.2)
        rect = dict(staggered, pattern="rect")
        r3_staggered = _params(n_rows=3, n_cols=2, pattern="staggered", pitch_x_mm=1.0, pitch_y_mm=1.0)
        queries = [staggered, rect, r3_staggered]
        Xq = np.array([feature_vector(p, FEATURE_NAMES) for p in queries], dtype=float)
        raw_domain = build_raw_param_domain(self.train + queries)
        res = evaluate_domain(
            self.X_train,
            FEATURE_NAMES,
            Xq,
            train_params=self.train,
            query_params=queries,
            raw_param_domain=raw_domain,
        )
        self.assertEqual(res["feature_in_domain"], [True, True, True])
        self.assertEqual(res["raw_param_in_domain"], [True, True, True])
        self.assertEqual(res["joint_feature_in_domain"], [False, True, True])
        self.assertEqual(res["joint_feature_outside"], [[DEGENERATE_STAGGERED_REASON], [], []])
        self.assertEqual(res["in_domain"], [False, True, True])
        self.assertEqual(
            res["decisions"],
            [DOMAIN_FALLBACK_DECISION, DOMAIN_IN_DECISION, DOMAIN_IN_DECISION],
        )
        self.assertEqual(res["fallback_to_real_simulation"], [True, False, False])
        self.assertTrue(res["any_fallback_to_real_simulation"])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn(DEGENERATE_STAGGERED_REASON, res["warnings"][0])
        self.assertIn("fallback_to_real_simulation=True", res["warnings"][0])
        self.assertEqual(res["joint_feature_warnings"][0], [res["warnings"][0]])
        detail = res["joint_feature_details"][0][DEGENERATE_STAGGERED_REASON]
        self.assertEqual(detail["pattern"], "staggered")
        self.assertEqual(detail["n_rows"], 1.0)
        self.assertFalse(detail["joint_supported_in_training"])
        self.assertTrue(detail["support_available"])
        self.assertEqual(res["joint_feature_details"][1], {})
        self.assertEqual(res["joint_feature_details"][2], {})
        self.assertEqual(res["joint_feature_support"]["degenerate_staggered_joint_supported"], False)
        self.assertEqual(res["joint_feature_support"]["source"], "inferred_from_training_rows")

    def test_supported_degenerate_combination_is_not_rejected(self):
        train = list(self.train) + [
            _params(n_rows=1, n_cols=2, pattern="staggered", pitch_x_mm=1.2, pitch_y_mm=1.2)
        ]
        support = build_joint_feature_support(train)
        self.assertTrue(support["degenerate_staggered_joint_supported"])
        self.assertEqual(support["degenerate_staggered_training_row_count"], 1)
        query = _params(n_rows=1, n_cols=2, pattern="staggered", pitch_x_mm=1.2, pitch_y_mm=1.2)
        res = check_joint_feature_support(support, [query])
        self.assertEqual(res["joint_feature_in_domain"], [True])
        self.assertEqual(res["joint_feature_outside"], [[]])
        self.assertEqual(res["joint_feature_details"], [{}])

    def test_missing_support_is_conservative_and_explicit_fields_present(self):
        query = _params(n_rows=1, n_cols=2, pattern="staggered", pitch_x_mm=1.2, pitch_y_mm=1.2)
        res = check_joint_feature_support(None, [query])
        self.assertEqual(res["joint_feature_in_domain"], [False])
        self.assertEqual(
            res["joint_feature_outside"][0],
            [JOINT_SUPPORT_UNAVAILABLE_REASON, DEGENERATE_STAGGERED_REASON],
        )
        self.assertFalse(res["joint_feature_support"]["support_available"])
        self.assertEqual(res["joint_feature_support"]["source"], "unavailable")
        # Non-degenerate query is unaffected even when support data is missing.
        ok = check_joint_feature_support(None, [_params(n_rows=3, n_cols=2, pattern="staggered", pitch_x_mm=1.0, pitch_y_mm=1.0)])
        self.assertEqual(ok["joint_feature_in_domain"], [True])
        self.assertEqual(ok["joint_feature_outside"], [[]])

    def test_old_two_argument_combine_domains_still_works(self):
        X = np.array([feature_vector(p, FEATURE_NAMES) for p in self.train], dtype=float)
        feature_res = applicability_domain(X, FEATURE_NAMES, X[1:2])
        raw_res = check_raw_param_domain(build_raw_param_domain(self.train), [self.train[1]])
        combined = combine_domains(feature_res, raw_res)
        self.assertEqual(combined["in_domain"], [True])
        self.assertEqual(combined["decisions"], [DOMAIN_IN_DECISION])
        self.assertEqual(combined["fallback_to_real_simulation"], [False])
        self.assertEqual(combined["joint_feature_support"]["source"], "not_checked")
        self.assertIn("warnings", combined)
        self.assertEqual(combined["warnings"], [])


class TestRealV003JointSupport(_V003ContextMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._ensure_context()

    def test_old_v003_metadata_has_no_joint_field_and_is_inferred(self):
        self.assertNotIn("joint_feature_support", self.meta)
        self.assertNotIn("joint_feature_support", self.meta.get("applicability_domain") or {})
        support = resolve_joint_feature_support(
            self.meta, self.train_params, train_features=self.X_train, feature_names=FEATURE_NAMES
        )
        self.assertEqual(support["source"], "inferred_from_training_rows")
        self.assertTrue(support["support_available"])
        self.assertEqual(support["n_training_rows"], 32)
        self.assertEqual(support["n_parsed_rows"], 32)
        self.assertFalse(support["degenerate_staggered_joint_supported"])
        self.assertEqual(support["degenerate_staggered_training_row_count"], 0)
        observed = {(row["pattern"], row["n_rows"]) for row in support["observed_pattern_n_rows"]}
        self.assertIn(("rect", 1), observed)
        self.assertIn(("staggered", 2), observed)
        self.assertNotIn(("staggered", 1), observed)
        self.assertFalse(any(p == "staggered" and r <= 1 for p, r in observed))

        params_only = build_joint_feature_support(self.train_params)
        features_only = build_joint_feature_support([], train_features=self.X_train, feature_names=FEATURE_NAMES)
        for alt in (params_only, features_only):
            self.assertTrue(alt["support_available"])
            self.assertEqual(alt["n_parsed_rows"], 32)
            self.assertFalse(alt["degenerate_staggered_joint_supported"])
            self.assertEqual(
                {(r["pattern"], r["n_rows"], r["count"]) for r in alt["observed_pattern_n_rows"]},
                {(r["pattern"], r["n_rows"], r["count"]) for r in support["observed_pattern_n_rows"]},
            )

    def test_stored_metadata_and_explicit_support_are_honored(self):
        stored_meta = {
            "applicability_domain": {
                "joint_feature_support": {
                    "degenerate_staggered_joint_supported": True,
                    "support_available": True,
                    "n_training_rows": 33,
                    "n_parsed_rows": 33,
                    "observed_pattern_n_rows": [{"pattern": "staggered", "n_rows": 1, "count": 1}],
                }
            }
        }
        resolved = resolve_joint_feature_support(stored_meta, self.train_params)
        self.assertEqual(resolved["source"], "metadata")
        self.assertTrue(resolved["degenerate_staggered_joint_supported"])
        normalized = normalize_joint_feature_support({"degenerate_staggered_joint_supported": False})
        self.assertIsNotNone(normalized)
        self.assertFalse(normalized["degenerate_staggered_joint_supported"])
        self.assertEqual(normalized["source"], "metadata")
        self.assertIsNone(normalize_joint_feature_support({"unrelated": 1}))

        p1 = self.designs16["P1"]["params"]
        with_support_false = self._evaluate(
            p1,
            meta=None,
            use_meta=False,
        )
        self.assertFalse(with_support_false["in_domain"][0])
        # Explicitly passing inferred support produces the same rejection.
        support = resolve_joint_feature_support(self.meta, self.train_params)
        Xq = np.array([feature_vector(p1, FEATURE_NAMES)], dtype=float)
        explicit = evaluate_domain(
            self.X_train,
            FEATURE_NAMES,
            Xq,
            query_params=[p1],
            train_params=self.train_params,
            raw_param_domain=self.meta["raw_param_domain"],
            joint_feature_support=support,
        )
        self.assertFalse(explicit["in_domain"][0])
        self.assertEqual(explicit["joint_feature_outside"], [[DEGENERATE_STAGGERED_REASON]])
        self.assertEqual(explicit["joint_feature_support"]["source"], "inferred_from_training_rows")

    def test_p1_p2_r1_staggered_rejected_with_explicit_fields(self):
        p1 = self.designs16["P1"]["params"]
        p2 = self.designs16["P2"]["params"]
        res = self._evaluate([p1, p2])
        for key in (
            "outside_z",
            "in_domain",
            "outside_features",
            "feature_in_domain",
            "raw_param_in_domain",
            "raw_param_outside",
            "joint_feature_in_domain",
            "joint_feature_outside",
            "joint_feature_details",
            "joint_feature_warnings",
            "joint_feature_support",
            "joint_feature_rule",
            "decisions",
            "fallback_to_real_simulation",
            "any_fallback_to_real_simulation",
            "warnings",
        ):
            self.assertIn(key, res)
        self.assertEqual(res["feature_in_domain"], [True, True])
        self.assertEqual(res["raw_param_in_domain"], [True, True])
        self.assertEqual(res["joint_feature_in_domain"], [False, False])
        self.assertEqual(res["joint_feature_outside"], [[DEGENERATE_STAGGERED_REASON], [DEGENERATE_STAGGERED_REASON]])
        self.assertEqual(res["in_domain"], [False, False])
        self.assertEqual(res["decisions"], [DOMAIN_FALLBACK_DECISION, DOMAIN_FALLBACK_DECISION])
        self.assertEqual(res["fallback_to_real_simulation"], [True, True])
        self.assertTrue(res["any_fallback_to_real_simulation"])
        self.assertEqual(len(res["warnings"]), 2)
        for w in res["warnings"]:
            self.assertIn(DEGENERATE_STAGGERED_REASON, w)
            self.assertIn("fallback_to_real_simulation=True", w)
        for i in (0, 1):
            detail = res["joint_feature_details"][i][DEGENERATE_STAGGERED_REASON]
            self.assertEqual(detail["n_rows"], 1.0)
            self.assertEqual(detail["pattern"], "staggered")
            self.assertFalse(detail["joint_supported_in_training"])
        self.assertEqual(res["raw_param_outside"], [[], []])
        # Pure raw box check is unchanged: P1/P2 raw params are inside the box.
        raw_replay = check_raw_param_domain(self.meta["raw_param_domain"], [p1, p2])
        self.assertEqual(raw_replay["raw_param_in_domain"], [True, True])

    def test_r1_rect_still_accepted(self):
        p1 = self.designs16["P1"]["params"]
        p2 = self.designs16["P2"]["params"]
        r1_rect_2 = dict(p1, pattern="rect")
        r1_rect_4 = dict(p2, pattern="rect")
        res = self._evaluate([r1_rect_2, r1_rect_4])
        self.assertEqual(res["feature_in_domain"], [True, True])
        self.assertEqual(res["raw_param_in_domain"], [True, True])
        self.assertEqual(res["joint_feature_in_domain"], [True, True])
        self.assertEqual(res["joint_feature_outside"], [[], []])
        self.assertEqual(res["joint_feature_details"], [{}, {}])
        self.assertEqual(res["in_domain"], [True, True])
        self.assertEqual(res["decisions"], [DOMAIN_IN_DECISION, DOMAIN_IN_DECISION])
        self.assertEqual(res["fallback_to_real_simulation"], [False, False])
        self.assertFalse(res["any_fallback_to_real_simulation"])
        self.assertEqual(res["warnings"], [])

    def test_r3_staggered_still_accepted(self):
        verify2 = [r for r in self.all_rows if r["split"] == "VERIFY2"]
        self.assertEqual(len(verify2), 5)
        self.assertTrue(all(r["group_id"] == "r3_staggered" and int(r["params"]["n_rows"]) == 3 for r in verify2))
        res = self._evaluate([r["params"] for r in verify2])
        self.assertEqual(res["feature_in_domain"], [True] * 5)
        self.assertEqual(res["raw_param_in_domain"], [True] * 5)
        self.assertEqual(res["joint_feature_in_domain"], [True] * 5)
        self.assertEqual(res["joint_feature_outside"], [[]] * 5)
        self.assertEqual(res["in_domain"], [True] * 5)
        self.assertEqual(res["decisions"], [DOMAIN_IN_DECISION] * 5)
        self.assertEqual(res["fallback_to_real_simulation"], [False] * 5)
        self.assertEqual(res["warnings"], [])

    def test_raw_ood_still_rejected_without_joint_blame(self):
        p3 = self.designs16["P3"]["params"]
        plating_ood = dict(p3, plating_um=18.0)
        r4_staggered_ood = _params(n_rows=4, n_cols=2, pattern="staggered", pitch_x_mm=1.0, pitch_y_mm=1.0)
        res = self._evaluate([plating_ood, r4_staggered_ood])
        # plating mutation: feature box passes, raw box rejects, joint support passes (n_rows=2 rect).
        self.assertTrue(res["feature_in_domain"][0])
        self.assertFalse(res["raw_param_in_domain"][0])
        self.assertEqual(res["raw_param_outside"][0], ["plating_um"])
        self.assertTrue(res["joint_feature_in_domain"][0])
        self.assertFalse(res["in_domain"][0])
        self.assertEqual(res["decisions"][0], DOMAIN_FALLBACK_DECISION)
        self.assertTrue(res["fallback_to_real_simulation"][0])
        # n_rows=4 staggered: feature and raw reject (n_rows > 3), joint rule not the cause.
        self.assertFalse(res["feature_in_domain"][1])
        self.assertFalse(res["raw_param_in_domain"][1])
        self.assertIn("n_rows", res["raw_param_outside"][1])
        self.assertTrue(res["joint_feature_in_domain"][1])
        self.assertEqual(res["joint_feature_outside"][1], [])
        self.assertFalse(res["in_domain"][1])
        self.assertTrue(res["fallback_to_real_simulation"][1])


class TestV017ArtifactConsistency(_V003ContextMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._ensure_context()
        cls.text = ARTIFACT.read_text(encoding="utf-8")
        cls.data = json.loads(cls.text)
        cls.md_text = MD_PATH.read_text(encoding="utf-8")
        cls.model, cls.loaded_meta = load_predictor(MODEL_DIR)

    def test_artifact_exists_compact_and_sanitized(self):
        self.assertTrue(ARTIFACT.exists())
        self.assertLess(ARTIFACT.stat().st_size, MAX_JSON_BYTES)
        self.assertEqual(self.data["schema_version"], "1.0")
        self.assertEqual(self.data["check_id"], "domain_gate_hardening_v017")
        self.assertEqual(self.data["hardware_status"], "NOT_RELEASED")
        self.assertIn("VERIFIED", self.data["status"])
        self.assertTrue(self.data["not_a_model_accuracy_improvement"])
        self.assertTrue(MD_PATH.exists())
        self.assertGreater(MD_PATH.stat().st_size, 0)
        self.assertIn("NOT_RELEASED", self.md_text)
        self.assertIn("不声称模型物理精度提升", self.md_text)
        for text in (self.text, self.md_text):
            for marker in ("D:\\Temp", "D:/Temp", "C:\\Users", "C:/Users", "\\\\Users\\\\"):
                self.assertNotIn(marker, text)
        limitations = " ".join(self.data["limitations"])
        self.assertIn("Not a model accuracy improvement", limitations)
        self.assertIn("fallback to real simulation", limitations)
        self.assertEqual(self.data["rule"]["implementation"]["module"], "src/planarmag/experiments/domain.py")

    def test_before_after_table_matches_v016_and_recomputed_gate(self):
        ba = self.data["before_after_table"]
        self.assertEqual(list(ba.keys()), ["P1", "P2", "P3"])
        for pid in ("P1", "P2", "P3"):
            d16 = self.designs16[pid]
            v16 = d16["v003_evaluation"]
            hp16 = v16["hard_prediction"]
            entry = ba[pid]
            self.assertEqual(entry["family"], d16["family"])
            self.assertEqual(entry["params"], d16["params"])
            self.assertEqual(entry["physical_design_hash"], d16["physical_design_hash"])
            before = entry["before"]
            self.assertEqual(before["feature_in_domain"], v16["feature_domain"]["in_domain"])
            self.assertEqual(before["raw_param_in_domain"], v16["raw_param_domain"]["in_domain"])
            self.assertEqual(before["in_domain"], v16["in_domain"])
            self.assertEqual(before["decision"], v16["decision"])
            self.assertEqual(before["fallback_to_real_simulation"], v16["fallback_to_real_simulation"])
            self.assertEqual(before["would_be_used"], hp16["would_be_used"])
            self.assertEqual(before["point_verdict"], v16["point_verdict"])
            self.assertAlmostEqual(before["k_geom_pred"], hp16["k_geom_pred"], places=12)
            self.assertAlmostEqual(before["k_geom_std"], hp16["k_geom_std"], places=12)

            # Independent replay through the hardened evaluate_domain.
            dom = self._evaluate(d16["params"])
            after = entry["after"]
            self.assertEqual(after["feature_in_domain"], dom["feature_in_domain"][0])
            self.assertEqual(after["raw_param_in_domain"], dom["raw_param_in_domain"][0])
            self.assertEqual(after["joint_feature_in_domain"], dom["joint_feature_in_domain"][0])
            self.assertEqual(after["joint_feature_outside"], dom["joint_feature_outside"][0])
            self.assertEqual(after["in_domain"], dom["in_domain"][0])
            self.assertEqual(after["decision"], dom["decisions"][0])
            self.assertEqual(after["fallback_to_real_simulation"], dom["fallback_to_real_simulation"][0])
            self.assertEqual(after["warnings"], dom["warnings"])
            self.assertEqual(after["joint_feature_details"], dom["joint_feature_details"][0])

            # Frozen v003 prediction is unchanged (in-memory only).
            Xq = np.array([feature_vector(d16["params"], FEATURE_NAMES)], dtype=float)
            mean, std = predict_with_std(self.model, Xq)
            k_pred = float(np.asarray(mean, dtype=float)[0])
            k_std = float(np.asarray(std, dtype=float)[0])
            self.assertAlmostEqual(after["k_geom_pred"], k_pred, places=12)
            self.assertAlmostEqual(after["k_geom_std"], k_std, places=12)
            self.assertAlmostEqual(after["k_geom_pred"], hp16["k_geom_pred"], places=12)
            self.assertAlmostEqual(after["k_geom_std"], hp16["k_geom_std"], places=12)
            self.assertTrue(after["hard_prediction_numeric_unchanged"])
            self.assertEqual(after["k_geom_pred_delta_vs_before"], 0.0)
            self.assertEqual(after["k_geom_std_delta_vs_before"], 0.0)
            target = d16["femm"]["metrics"]["geometry_factor_total"]
            self.assertAlmostEqual(after["k_geom_target_femm"], target, places=12)
            self.assertAlmostEqual(after["rel_error_pct"], float(hp16["rel_error_pct"]), places=10)
            self.assertAlmostEqual(after["abs_error"], abs(k_pred - target), places=12)
            self.assertAlmostEqual(after["signed_error"], k_pred - target, places=12)

        # P1/P2 must now be out-of-domain fallback; P3 remains in-domain unchanged.
        for pid in ("P1", "P2"):
            after = ba[pid]["after"]
            self.assertFalse(after["in_domain"], msg=pid)
            self.assertFalse(after["would_be_used"], msg=pid)
            self.assertTrue(after["fallback_to_real_simulation"], msg=pid)
            self.assertEqual(after["decision"], DOMAIN_FALLBACK_DECISION, msg=pid)
            self.assertEqual(after["point_verdict"], "OOD_REJECTED", msg=pid)
            self.assertFalse(after["joint_feature_in_domain"], msg=pid)
            self.assertIn(DEGENERATE_STAGGERED_REASON, after["joint_feature_outside"], msg=pid)
            self.assertTrue(after["warnings"], msg=pid)
            self.assertTrue(after["feature_in_domain"] and after["raw_param_in_domain"], msg=pid)
            self.assertTrue(ba[pid]["change"]["in_domain_changed"])
            self.assertTrue(ba[pid]["change"]["would_be_used_changed"])
            self.assertGreater(after["rel_error_pct"], 2.0)
        p3a = ba["P3"]["after"]
        self.assertTrue(p3a["in_domain"])
        self.assertTrue(p3a["would_be_used"])
        self.assertFalse(p3a["fallback_to_real_simulation"])
        self.assertEqual(p3a["decision"], DOMAIN_IN_DECISION)
        self.assertEqual(p3a["point_verdict"], "IN_DOMAIN_PASS")
        self.assertTrue(p3a["joint_feature_in_domain"])
        self.assertEqual(p3a["joint_feature_outside"], [])
        self.assertEqual(p3a["warnings"], [])
        self.assertLess(p3a["rel_error_pct"], 0.5)
        self.assertFalse(ba["P3"]["change"]["in_domain_changed"])

        summary = self.data["summary"]
        self.assertEqual(summary["n_points"], 3)
        self.assertEqual(summary["n_out_of_domain_after"], 2)
        self.assertEqual(summary["n_in_domain_after"], 1)
        self.assertEqual(summary["ood_fallback_points_after"], ["P1", "P2"])
        self.assertEqual(summary["unchanged_in_domain_control_points"], ["P3"])
        self.assertTrue(summary["all_hard_predictions_numerically_unchanged"])

    def test_real_femm_error_reference_matches_v016(self):
        ref = self.data["femm_evidence_readonly_reference"]
        self.assertEqual(ref["source_json"], "artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json")
        self.assertEqual(ref["source_sha256"], sha256_file(ART16))
        self.assertEqual(ref["source_status"], "FAILED")
        self.assertAlmostEqual(ref["tolerance_pct"], 2.0, places=12)
        for pid in ("P1", "P2", "P3"):
            d16 = self.designs16[pid]
            hp16 = d16["v003_evaluation"]["hard_prediction"]
            pt = ref["points"][pid]
            self.assertEqual(pt["femm_status"], "VERIFIED_LIVE_DC")
            self.assertEqual(pt["solver_status"], "PASSED")
            self.assertAlmostEqual(pt["k_geom_target_femm"], d16["femm"]["metrics"]["geometry_factor_total"], places=12)
            self.assertAlmostEqual(pt["k_geom_pred_frozen"], hp16["k_geom_pred"], places=12)
            self.assertAlmostEqual(pt["k_geom_std_frozen"], hp16["k_geom_std"], places=12)
            self.assertAlmostEqual(pt["rel_error_pct"], hp16["rel_error_pct"], places=10)
            self.assertAlmostEqual(pt["abs_error"], hp16["abs_error"], places=12)
            self.assertAlmostEqual(pt["signed_error"], hp16["signed_error"], places=12)
            self.assertEqual(pt["v016_verdict"], d16["v003_evaluation"]["point_verdict"])

    def test_test_and_verify2_coverage_preserved_and_evaluations_unchanged(self):
        ev_test = json.loads((MODEL_DIR / "evaluation.json").read_text(encoding="utf-8"))
        ev_verify = json.loads((MODEL_DIR / "evaluation_verify.json").read_text(encoding="utf-8"))
        ev_verify2 = json.loads((MODEL_DIR / "evaluation_verify2.json").read_text(encoding="utf-8"))
        coverage = self.data["test_verify2_coverage"]
        expected = {
            "TEST": (
                ev_test["test_applicability"]["in_domain"],
                ev_test["test_metrics_independent"],
                "evaluation.json",
                4,
            ),
            "VERIFY2": (
                ev_verify2["applicability"]["in_domain"],
                ev_verify2["metrics"],
                "evaluation_verify2.json",
                5,
            ),
        }
        for split, (recorded_in, metrics_obj, filename, n_expected) in expected.items():
            entry = coverage[split]
            self.assertEqual(entry["n_samples"], n_expected)
            self.assertEqual(entry["families"], ["r3_staggered"])
            self.assertEqual(entry["recorded_in_domain"], [bool(x) for x in recorded_in])
            self.assertAlmostEqual(entry["recorded_domain_coverage"], 1.0, places=12)
            self.assertAlmostEqual(entry["recomputed_domain_coverage"], 1.0, places=12)
            self.assertTrue(entry["coverage_preserved"])
            self.assertEqual(entry["recomputed_in_domain"], [True] * n_expected)
            self.assertEqual(entry["recomputed_joint_feature_in_domain"], [True] * n_expected)
            self.assertEqual(entry["recomputed_raw_param_in_domain"], [True] * n_expected)
            self.assertEqual(entry["evaluation_file"], f"artifacts/models/{MODEL_ID}/v003/{filename}")
            self.assertEqual(entry["evaluation_file_sha256"], sha256_file(MODEL_DIR / filename))
            self.assertTrue(entry["recorded_metrics_unchanged"])
            for k in ("n", "mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct", "mean_error_bias"):
                self.assertEqual(entry["recorded_metrics_readonly_reference"][k], metrics_obj[k])

            # Independent recomputation from DB rows read-only.
            srows = [r for r in self.all_rows if r["split"] == split]
            self.assertEqual(len(srows), n_expected)
            dom = self._evaluate([r["params"] for r in srows])
            self.assertEqual(dom["in_domain"], [bool(x) for x in recorded_in])
            self.assertEqual(dom["joint_feature_in_domain"], [True] * n_expected)
            self.assertEqual(dom["fallback_to_real_simulation"], [False] * n_expected)

        # VERIFY evaluation also exists and is untouched (hash recorded in v003 integrity).
        self.assertTrue((MODEL_DIR / "evaluation_verify.json").exists())
        self.assertEqual(
            self.data["v003_integrity"]["v003_files"]["evaluation_verify.json"]["sha256_after"],
            sha256_file(MODEL_DIR / "evaluation_verify.json"),
        )
        self.assertEqual(ev_verify["domain_coverage"], 1.0)
        self.assertEqual(ev_test["test_metrics_independent"]["n"], 4)
        self.assertEqual(ev_verify2["domain_coverage"], 1.0)

    def test_model_and_db_hashes_unchanged_and_match_v016(self):
        integrity = self.data["v003_integrity"]
        v003_files = integrity["v003_files"]
        on_disk_names = sorted(p.name for p in MODEL_DIR.iterdir() if p.is_file())
        self.assertEqual(sorted(v003_files.keys()), on_disk_names)
        for name, entry in v003_files.items():
            actual = sha256_file(MODEL_DIR / name)
            self.assertEqual(entry["sha256_before"], actual, msg=name)
            self.assertEqual(entry["sha256_after"], actual, msg=name)
            self.assertTrue(entry["unchanged"], msg=name)
            self.assertEqual(entry["size_bytes"], (MODEL_DIR / name).stat().st_size, msg=name)
        self.assertTrue(integrity["model_files_unchanged"])
        self.assertTrue(integrity["existing_evaluation_files_unchanged"])
        self.assertTrue(integrity["existing_evaluation_metrics_unchanged"])
        self.assertFalse(integrity["model_retrained_or_refit"])
        self.assertFalse(integrity["model_status_changed"])
        self.assertEqual(integrity["model_sha256"], sha256_file(MODEL_DIR / "model.joblib"))
        self.assertEqual(integrity["metadata_sha256"], sha256_file(MODEL_DIR / "metadata.json"))
        self.assertEqual(integrity["data_hash"], self.meta["data_hash"])
        self.assertEqual(integrity["model_type"], self.meta["model_type"])
        self.assertFalse(integrity["metadata_has_joint_feature_support_field"])
        # Hashes equal historical v016 integrity entries.
        self.assertEqual(
            integrity["model_sha256"],
            self.art16["integrity"]["model_files"]["model.joblib"]["sha256_after"],
        )
        self.assertEqual(
            integrity["metadata_sha256"],
            self.art16["integrity"]["model_files"]["metadata.json"]["sha256_after"],
        )
        self.assertTrue(v003_files["model.joblib"]["matches_v016_integrity"])
        self.assertTrue(v003_files["metadata.json"]["matches_v016_integrity"])

        db = self.data["database_integrity"]
        actual_db = sha256_file(DB_PATH)
        self.assertEqual(db["sha256_before"], actual_db)
        self.assertEqual(db["sha256_after"], actual_db)
        self.assertTrue(db["unchanged"])
        self.assertFalse(db["main_db_written"])
        self.assertEqual(db["size_bytes_before"], DB_PATH.stat().st_size)
        self.assertEqual(db["size_bytes_after"], DB_PATH.stat().st_size)
        self.assertEqual(db["mtime_ns_before"], db["mtime_ns_after"])
        self.assertEqual(db["mtime_ns_after"], DB_PATH.stat().st_mtime_ns)
        self.assertTrue(db["matches_v016_census_sha256"])
        self.assertEqual(actual_db, self.art16["db_readonly_census"]["sha256_after"])
        self.assertIn("ro&immutable=1", db["opened_mode"])

        hist = self.data["historical_v016_artifact_integrity"]
        self.assertEqual(hist["sha256_before"], sha256_file(ART16))
        self.assertEqual(hist["sha256_after"], sha256_file(ART16))
        self.assertTrue(hist["unchanged"])
        self.assertEqual(hist["status_preserved"], "FAILED")

    def test_offline_training_support_evidence_matches_recomputation(self):
        ev = self.data["training_support_evidence"]
        self.assertFalse(ev["metadata_has_joint_feature_support_field"])
        self.assertEqual(ev["training_sample_ids_count"], len(self.meta["training_sample_ids"]))
        self.assertEqual(ev["training_rows_loaded"], 32)
        support = resolve_joint_feature_support(self.meta, self.train_params)
        resolved = ev["support_resolved_from_old_metadata"]
        self.assertEqual(resolved["degenerate_staggered_joint_supported"], support["degenerate_staggered_joint_supported"])
        self.assertEqual(resolved["observed_pattern_n_rows"], support["observed_pattern_n_rows"])
        self.assertEqual(resolved["n_parsed_rows"], support["n_parsed_rows"])
        self.assertEqual(resolved["source"], "inferred_from_training_rows")
        self.assertTrue(resolved["inferred_from_params_only_matches_features_fallback"])

    def test_read_only_artifact_access_does_not_modify_files(self):
        before = {p.name: sha256_file(p) for p in MODEL_DIR.iterdir() if p.is_file()}
        db_before = sha256_file(DB_PATH)
        art_before = sha256_file(ARTIFACT)
        # A fresh in-memory replay in a temporary copy is not needed; evaluate_domain is pure.
        a = self.designs16["P1"]["params"]
        b = self.designs16["P3"]["params"]
        res = self._evaluate([a, b])
        self.assertEqual(res["in_domain"], [False, True])
        self.assertEqual({p.name: sha256_file(p) for p in MODEL_DIR.iterdir() if p.is_file()}, before)
        self.assertEqual(sha256_file(DB_PATH), db_before)
        self.assertEqual(sha256_file(ARTIFACT), art_before)

    def test_temp_copy_evaluation_writes_new_fields_without_touching_v003(self):
        # Mirror test_domain_raw's temp-copy approach to confirm legacy metadata still
        # evaluates VERIFY2 at coverage 1.0 and records the new joint fields.
        import shutil

        from planarmag.experiments.fitting import MODEL_ID as FITTING_MODEL_ID, evaluate_frozen_model
        from planarmag.experiments.store import SimulationStore

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        db_copy = tmp_path / "factory_copy.sqlite"
        shutil.copy2(DB_PATH, db_copy)
        model_copy = tmp_path / "models" / MODEL_ID / "v003"
        shutil.copytree(MODEL_DIR, model_copy)
        store = SimulationStore(db_copy)
        with store.transaction() as con:
            con.execute(
                "UPDATE models SET artifact_dir=? WHERE model_id=? AND version='v003'",
                (str(model_copy), FITTING_MODEL_ID),
            )
        payload = evaluate_frozen_model(store, FITTING_MODEL_ID, "v003", split="VERIFY2")
        self.assertTrue(payload["all_in_domain"])
        self.assertEqual(payload["domain_coverage"], 1.0)
        app = payload["applicability"]
        for key in (
            "joint_feature_in_domain",
            "joint_feature_outside",
            "joint_feature_support",
            "decisions",
            "fallback_to_real_simulation",
            "warnings",
        ):
            self.assertIn(key, app)
        self.assertEqual(app["joint_feature_in_domain"], [True] * 5)
        self.assertEqual(app["joint_feature_outside"], [[]] * 5)
        self.assertEqual(app["fallback_to_real_simulation"], [False] * 5)
        self.assertFalse(app["joint_feature_support"]["degenerate_staggered_joint_supported"])
        written = json.loads((model_copy / "evaluation_verify2.json").read_text(encoding="utf-8"))
        self.assertEqual(written["n_in_domain"], 5)
        self.assertIn("joint_feature_support", written["applicability"])
        # Real v003 files were not touched by the temp-copy evaluation.
        self.assertEqual(sha256_file(MODEL_DIR / "evaluation_verify2.json"), self.data["v003_integrity"]["v003_files"]["evaluation_verify2.json"]["sha256_after"])


if __name__ == "__main__":
    unittest.main()
