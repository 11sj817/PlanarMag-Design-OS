"""Read-only tests for the V0.1.8 generalized joint-feature support gate.

Purely offline/read-only: never runs FEMM, never refits, never writes the main
SQLite DB, v003 model artifacts or historical v015/v016/v017 artifacts.

Coverage:
* generic discrete/structured joint-support extraction (pattern x n_rows,
  pattern/regime summaries, configurable constraints, legacy schema 1.0 blocks);
* default rejection rules: degenerate staggered cell, unobserved discrete
  pattern, unobserved active interaction regime; optional strict exact-cell
  constraint rejection;
* preserved outcomes on real v003 points: P1/P2 rejected, P3 and r1_rect twins
  in-domain, v015 r4_staggered still OOD (joint check passes), H1-H5 in-domain,
  TEST 4/4 and VERIFY2 5/5 domain coverage = 1.0, numeric predictions unchanged;
* artifact/doc consistency, integrity hashes and sanitization (no absolute
  host paths).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unittest
from pathlib import Path

import numpy as np

from planarmag.core.io import sha256_file
from planarmag.experiments.domain import (
    ACTIVE_JOINT_SUPPORT_RULES,
    DEFAULT_JOINT_SUPPORT_CONSTRAINTS,
    DEGENERATE_STAGGERED_MAX_N_ROWS,
    DEGENERATE_STAGGERED_REASON,
    DOMAIN_FALLBACK_DECISION,
    DOMAIN_IN_DECISION,
    JOINT_FEATURE_SUPPORT_RULE,
    JOINT_FEATURE_SUPPORT_SCHEMA_VERSION,
    JOINT_SUPPORT_UNAVAILABLE_REASON,
    LEGACY_DEGENERATE_STAGGERED_RULE,
    UNOBSERVED_INTERACTION_REGIME_REASON,
    UNOBSERVED_PATTERN_N_ROWS_REASON,
    UNOBSERVED_PATTERN_REASON,
    build_joint_feature_support,
    build_raw_param_domain,
    check_joint_feature_support,
    check_raw_param_domain,
    combine_domains,
    evaluate_domain,
    normalize_joint_feature_support,
    normalize_joint_support_constraints,
    resolve_joint_feature_support,
)
from planarmag.experiments.features import FEATURE_NAMES, feature_vector, physical_design_hash
from planarmag.experiments.models import applicability_domain, load_predictor, predict_with_std

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "via-coupon-kgeom-dc"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
MODEL_REL = f"artifacts/models/{MODEL_ID}/v003"
ART15 = ROOT / "artifacts" / "models" / MODEL_ID / "ood_family_check_v015.json"
ART16 = ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json"
ART17 = ROOT / "artifacts" / "models" / MODEL_ID / "domain_gate_hardening_v017.json"
ARTH = ROOT / "artifacts" / "models" / MODEL_ID / "additional_heldout_check_v017.json"
ARTIFACT = ROOT / "artifacts" / "models" / MODEL_ID / "domain_gate_general_support_v018.json"
MD_PATH = ROOT / "docs" / "research" / "domain_gate_general_support_v018.md"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
DOMAIN_PY = ROOT / "src" / "planarmag" / "experiments" / "domain.py"
MAX_JSON_BYTES = 150 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HOST_MARKERS = ("D:\\Temp", "D:/Temp", "C:\\Users", "C:/Users", "\\\\Users\\\\")
EXPECTED_POINT_ORDER = ["P1", "P2", "P3", "V015_R4", "H1", "H2", "H3", "H4", "H5"]

BASE_PARAMS = {
    "n_rows": 2,
    "n_cols": 3,
    "n_vias": 6,
    "pattern": "rect",
    "pitch_x_mm": 1.2,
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
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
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


class TestGeneralJointSupportPure(unittest.TestCase):
    def setUp(self):
        self.train = [
            _params(n_rows=1, n_cols=2, pattern="rect"),
            _params(n_rows=2, n_cols=3, pattern="staggered"),
            _params(n_rows=3, n_cols=3, pattern="rect"),
        ]
        self.X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in self.train], dtype=float)

    def _eval(self, train, query, *, constraints=None):
        X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in train], dtype=float)
        rows = [query] if isinstance(query, dict) else list(query)
        Xq = np.array([feature_vector(p, FEATURE_NAMES) for p in rows], dtype=float)
        raw_domain = build_raw_param_domain(list(train) + rows)
        kwargs = dict(train_params=train, query_params=rows, raw_param_domain=raw_domain)
        if constraints is not None:
            kwargs["joint_support_constraints"] = constraints
        return evaluate_domain(X_train, FEATURE_NAMES, Xq, **kwargs)

    def test_support_summary_extracts_discrete_and_regime_structure(self):
        s = build_joint_feature_support(self.train)
        self.assertEqual(s["schema_version"], JOINT_FEATURE_SUPPORT_SCHEMA_VERSION)
        self.assertEqual(s["schema_version"], "2.0")
        self.assertEqual(s["rule"], JOINT_FEATURE_SUPPORT_RULE)
        self.assertEqual(s["constraints"], normalize_joint_support_constraints())
        self.assertEqual(s["active_rules"], ACTIVE_JOINT_SUPPORT_RULES)
        self.assertTrue(s["support_available"])
        self.assertTrue(s["discrete_support_available"])
        self.assertFalse(s["degenerate_staggered_joint_supported"])
        self.assertEqual(s["degenerate_staggered_training_row_count"], 0)
        self.assertEqual(s["n_parsed_rows"], 3)
        self.assertEqual(s["observed_patterns"], ["rect", "staggered"])
        self.assertEqual(
            s["observed_pattern_n_rows"],
            [
                {"pattern": "rect", "n_rows": 1, "n_rows_le_1": True, "count": 1},
                {"pattern": "rect", "n_rows": 3, "n_rows_le_1": False, "count": 1},
                {"pattern": "staggered", "n_rows": 2, "n_rows_le_1": False, "count": 1},
            ],
        )
        rect = s["pattern_support"]["rect"]
        self.assertEqual(rect["count"], 2)
        self.assertEqual(rect["observed_n_rows"], [1, 3])
        self.assertFalse(rect["interaction_sensitive"])
        self.assertEqual(rect["active_region_n_rows"], [1, 3])
        self.assertEqual(rect["inactive_region_n_rows"], [])
        stag = s["pattern_support"]["staggered"]
        self.assertEqual(stag["count"], 1)
        self.assertEqual(stag["observed_n_rows"], [2])
        self.assertTrue(stag["interaction_sensitive"])
        self.assertEqual(stag["active_region_n_rows"], [2])
        self.assertEqual(stag["inactive_region_n_rows"], [])
        # Features-only fallback extracts the same discrete structure.
        alt = build_joint_feature_support([], train_features=self.X_train, feature_names=FEATURE_NAMES)
        self.assertEqual(alt["observed_pattern_n_rows"], s["observed_pattern_n_rows"])
        self.assertEqual(alt["pattern_support"], s["pattern_support"])
        self.assertEqual(alt["observed_patterns"], s["observed_patterns"])
        # Normalization round-trip preserves the structure.
        norm = normalize_joint_feature_support(s)
        self.assertEqual(norm["observed_pattern_n_rows"], s["observed_pattern_n_rows"])
        self.assertEqual(norm["pattern_support"], s["pattern_support"])
        self.assertEqual(norm["constraints"], s["constraints"])

    def test_generic_unobserved_pattern_rejected_with_explicit_fields(self):
        train = [_params(n_rows=2, n_cols=3, pattern="rect"), _params(n_rows=2, n_cols=3, pattern="staggered")]
        q = _params(n_rows=2, n_cols=3, pattern="hex")
        res = self._eval(train, q)
        self.assertEqual(res["feature_in_domain"], [True])
        self.assertEqual(res["raw_param_in_domain"], [True])
        self.assertEqual(res["raw_param_outside"], [[]])
        self.assertEqual(res["joint_feature_in_domain"], [False])
        self.assertEqual(res["joint_feature_outside"], [[UNOBSERVED_PATTERN_REASON]])
        self.assertEqual(res["in_domain"], [False])
        self.assertEqual(res["decisions"], [DOMAIN_FALLBACK_DECISION])
        self.assertEqual(res["fallback_to_real_simulation"], [True])
        self.assertTrue(res["any_fallback_to_real_simulation"])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn(UNOBSERVED_PATTERN_REASON, res["warnings"][0])
        self.assertIn("fallback_to_real_simulation=True", res["warnings"][0])
        self.assertEqual(res["joint_feature_warnings"][0], [res["warnings"][0]])
        detail = res["joint_feature_details"][0][UNOBSERVED_PATTERN_REASON]
        self.assertEqual(detail["pattern"], "hex")
        self.assertEqual(detail["constraint"], "require_observed_pattern")
        self.assertEqual(detail["observed_patterns"], ["rect", "staggered"])
        self.assertFalse(detail["joint_supported_in_training"])
        self.assertEqual(detail["reason_codes"], [UNOBSERVED_PATTERN_REASON])
        self.assertIn("joint_feature_constraints", res)
        self.assertEqual(res["joint_feature_constraints"], normalize_joint_support_constraints())
        self.assertEqual(res["joint_feature_active_rules"], ACTIVE_JOINT_SUPPORT_RULES)
        # The raw-parameter box does not include pattern, so the joint layer is the rejecting layer.
        raw_only = check_raw_param_domain(build_raw_param_domain(train + [q]), [q])
        self.assertEqual(raw_only["raw_param_in_domain"], [True])
        # Direct joint check agrees.
        direct = check_joint_feature_support(build_joint_feature_support(train), [q])
        self.assertEqual(direct["joint_feature_in_domain"], [False])
        self.assertEqual(direct["joint_feature_outside"], [[UNOBSERVED_PATTERN_REASON]])

    def test_degenerate_staggered_rejected_by_default_and_supported_when_observed(self):
        q = _params(n_rows=1, n_cols=2, pattern="staggered")
        res = self._eval(self.train, q)
        self.assertEqual(res["feature_in_domain"], [True])
        self.assertEqual(res["raw_param_in_domain"], [True])
        self.assertEqual(res["joint_feature_in_domain"], [False])
        self.assertEqual(res["joint_feature_outside"], [[DEGENERATE_STAGGERED_REASON]])
        self.assertEqual(res["in_domain"], [False])
        self.assertEqual(res["decisions"], [DOMAIN_FALLBACK_DECISION])
        self.assertEqual(res["fallback_to_real_simulation"], [True])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("unsupported degenerate staggered joint feature", res["warnings"][0])
        detail = res["joint_feature_details"][0][DEGENERATE_STAGGERED_REASON]
        self.assertEqual(detail["rule"], LEGACY_DEGENERATE_STAGGERED_RULE)
        self.assertEqual(detail["max_n_rows_degenerate"], float(DEGENERATE_STAGGERED_MAX_N_ROWS))
        self.assertEqual(detail["reason_codes"], [DEGENERATE_STAGGERED_REASON])
        self.assertFalse(detail["joint_supported_in_training"])
        # r1_rect twin stays in-domain.
        rect_twin = dict(q, pattern="rect")
        res_rect = self._eval(self.train, rect_twin)
        self.assertEqual(res_rect["joint_feature_in_domain"], [True])
        self.assertEqual(res_rect["joint_feature_outside"], [[]])
        self.assertEqual(res_rect["joint_feature_details"], [{}])
        self.assertEqual(res_rect["in_domain"], [True])
        self.assertEqual(res_rect["warnings"], [])
        # With an observed degenerate staggered cell the query is accepted.
        train_supported = list(self.train) + [q]
        s = build_joint_feature_support(train_supported)
        self.assertTrue(s["degenerate_staggered_joint_supported"])
        self.assertEqual(s["degenerate_staggered_training_row_count"], 1)
        self.assertEqual(s["pattern_support"]["staggered"]["inactive_region_n_rows"], [1])
        direct = check_joint_feature_support(s, [q])
        self.assertEqual(direct["joint_feature_in_domain"], [True])
        self.assertEqual(direct["joint_feature_outside"], [[]])
        self.assertEqual(direct["joint_feature_details"], [{}])
        res_ok = self._eval(train_supported, q)
        self.assertEqual(res_ok["in_domain"], [True])
        self.assertEqual(res_ok["warnings"], [])

    def test_active_interaction_regime_support_and_unobserved_regime_rejection(self):
        # (staggered, n_rows=3) is unobserved and accepted through the observed active regime (staggered, 2).
        q3 = _params(n_rows=3, n_cols=3, pattern="staggered")
        s = build_joint_feature_support(self.train)
        cells = {(r["pattern"], r["n_rows"]) for r in s["observed_pattern_n_rows"]}
        self.assertNotIn(("staggered", 3), cells)
        self.assertEqual(s["pattern_support"]["staggered"]["active_region_n_rows"], [2])
        res = self._eval(self.train, q3)
        self.assertEqual(res["feature_in_domain"], [True])
        self.assertEqual(res["raw_param_in_domain"], [True])
        self.assertEqual(res["joint_feature_in_domain"], [True])
        self.assertEqual(res["joint_feature_outside"], [[]])
        self.assertEqual(res["joint_feature_details"], [{}])
        self.assertEqual(res["in_domain"], [True])
        self.assertEqual(res["decisions"], [DOMAIN_IN_DECISION])
        self.assertEqual(res["warnings"], [])

        # Training saw staggered only in the degenerate n_rows=1 regime -> active staggered query rejected.
        train2 = [_params(n_rows=1, n_cols=2, pattern="staggered"), _params(n_rows=3, n_cols=3, pattern="rect")]
        s2 = build_joint_feature_support(train2)
        self.assertTrue(s2["degenerate_staggered_joint_supported"])
        self.assertEqual(s2["pattern_support"]["staggered"]["active_region_n_rows"], [])
        res2 = self._eval(train2, q3)
        self.assertEqual(res2["feature_in_domain"], [True])
        self.assertEqual(res2["raw_param_in_domain"], [True])
        self.assertEqual(res2["joint_feature_in_domain"], [False])
        self.assertEqual(res2["joint_feature_outside"], [[UNOBSERVED_INTERACTION_REGIME_REASON]])
        self.assertEqual(res2["in_domain"], [False])
        self.assertEqual(res2["decisions"], [DOMAIN_FALLBACK_DECISION])
        self.assertEqual(res2["fallback_to_real_simulation"], [True])
        self.assertTrue(res2["any_fallback_to_real_simulation"])
        self.assertEqual(len(res2["warnings"]), 1)
        self.assertIn(UNOBSERVED_INTERACTION_REGIME_REASON, res2["warnings"][0])
        detail = res2["joint_feature_details"][0][UNOBSERVED_INTERACTION_REGIME_REASON]
        self.assertEqual(detail["pattern"], "staggered")
        self.assertEqual(detail["n_rows"], 3.0)
        self.assertEqual(detail["observed_n_rows"], [1])
        self.assertEqual(detail["constraint"], "require_active_interaction_regime")
        self.assertEqual(detail["reason_codes"], [UNOBSERVED_INTERACTION_REGIME_REASON])

    def test_configurable_strict_exact_cell_constraint(self):
        q3 = _params(n_rows=3, n_cols=3, pattern="staggered")
        default = self._eval(self.train, q3)
        self.assertEqual(default["joint_feature_in_domain"], [True])
        self.assertEqual(default["in_domain"], [True])
        strict = self._eval(self.train, q3, constraints={"require_exact_pattern_n_rows": True})
        self.assertEqual(strict["feature_in_domain"], [True])
        self.assertEqual(strict["raw_param_in_domain"], [True])
        self.assertEqual(strict["joint_feature_in_domain"], [False])
        self.assertEqual(strict["joint_feature_outside"], [[UNOBSERVED_PATTERN_N_ROWS_REASON]])
        self.assertEqual(strict["in_domain"], [False])
        self.assertEqual(strict["decisions"], [DOMAIN_FALLBACK_DECISION])
        self.assertEqual(strict["fallback_to_real_simulation"], [True])
        self.assertTrue(strict["joint_feature_constraints"]["require_exact_pattern_n_rows"])
        self.assertEqual(len(strict["warnings"]), 1)
        self.assertIn(UNOBSERVED_PATTERN_N_ROWS_REASON, strict["warnings"][0])
        detail = strict["joint_feature_details"][0][UNOBSERVED_PATTERN_N_ROWS_REASON]
        self.assertEqual(detail["pattern"], "staggered")
        self.assertEqual(detail["n_rows"], 3.0)
        self.assertEqual(detail["observed_n_rows"], [2])
        self.assertEqual(detail["constraint"], "require_exact_pattern_n_rows")
        self.assertEqual(strict["joint_feature_support"]["constraints"]["require_exact_pattern_n_rows"], True)
        # Observed exact cell passes even under the strict constraint.
        q2 = _params(n_rows=2, n_cols=3, pattern="staggered")
        strict_ok = self._eval(self.train, q2, constraints={"require_exact_pattern_n_rows": True})
        self.assertEqual(strict_ok["joint_feature_in_domain"], [True])
        self.assertEqual(strict_ok["in_domain"], [True])
        # Constraint can also be baked into the built support summary.
        s_strict = build_joint_feature_support(self.train, constraints={"require_exact_pattern_n_rows": True})
        self.assertTrue(s_strict["constraints"]["require_exact_pattern_n_rows"])
        direct = check_joint_feature_support(s_strict, [q3])
        self.assertEqual(direct["joint_feature_in_domain"], [False])
        self.assertEqual(direct["joint_feature_outside"], [[UNOBSERVED_PATTERN_N_ROWS_REASON]])
        # require_active_interaction_regime=False disables the unobserved-regime rejection.
        train2 = [_params(n_rows=1, n_cols=2, pattern="staggered"), _params(n_rows=3, n_cols=3, pattern="rect")]
        relaxed = self._eval(train2, q3, constraints={"require_active_interaction_regime": False})
        self.assertEqual(relaxed["joint_feature_in_domain"], [True])
        self.assertEqual(relaxed["in_domain"], [True])

    def test_support_unavailable_and_old_two_arg_combine_domains(self):
        q_deg = _params(n_rows=1, n_cols=2, pattern="staggered")
        res = check_joint_feature_support(None, [q_deg])
        self.assertEqual(res["joint_feature_in_domain"], [False])
        self.assertEqual(
            res["joint_feature_outside"][0],
            [JOINT_SUPPORT_UNAVAILABLE_REASON, DEGENERATE_STAGGERED_REASON],
        )
        sup = res["joint_feature_support"]
        self.assertEqual(sup["schema_version"], "2.0")
        self.assertEqual(sup["source"], "unavailable")
        self.assertFalse(sup["support_available"])
        self.assertFalse(sup["discrete_support_available"])
        self.assertEqual(sup["constraints"], normalize_joint_support_constraints())
        # Non-degenerate queries are not rejected by this layer when support is unavailable.
        ok = check_joint_feature_support(None, [_params(n_rows=3, n_cols=3, pattern="staggered")])
        self.assertEqual(ok["joint_feature_in_domain"], [True])
        self.assertEqual(ok["joint_feature_outside"], [[]])
        # Old two-argument combine_domains call still works and records new fields.
        X = np.array([feature_vector(p, FEATURE_NAMES) for p in self.train], dtype=float)
        feature_res = applicability_domain(X, FEATURE_NAMES, X[1:2])
        raw_res = check_raw_param_domain(build_raw_param_domain(self.train), [self.train[1]])
        combined = combine_domains(feature_res, raw_res)
        self.assertEqual(combined["in_domain"], [True])
        self.assertEqual(combined["decisions"], [DOMAIN_IN_DECISION])
        self.assertEqual(combined["fallback_to_real_simulation"], [False])
        self.assertEqual(combined["joint_feature_support"]["source"], "not_checked")
        self.assertEqual(combined["joint_feature_active_rules"], ACTIVE_JOINT_SUPPORT_RULES)
        self.assertEqual(combined["joint_feature_constraints"], DEFAULT_JOINT_SUPPORT_CONSTRAINTS)
        self.assertEqual(combined["warnings"], [])

    def test_old_schema_1_0_support_block_normalized_and_inferred(self):
        legacy_block = {
            "degenerate_staggered_joint_supported": True,
            "support_available": True,
            "n_training_rows": 33,
            "n_parsed_rows": 33,
            "observed_pattern_n_rows": [{"pattern": "staggered", "n_rows": 1, "count": 1}],
        }
        norm = normalize_joint_feature_support(legacy_block)
        self.assertIsNotNone(norm)
        self.assertEqual(norm["schema_version"], "1.0")
        self.assertEqual(norm["observed_patterns"], ["staggered"])
        self.assertEqual(norm["constraints"], normalize_joint_support_constraints())
        self.assertTrue(norm["discrete_support_available"])
        self.assertEqual(norm["pattern_support"]["staggered"]["observed_n_rows"], [1])
        self.assertEqual(norm["pattern_support"]["staggered"]["active_region_n_rows"], [])
        self.assertEqual(norm["pattern_support"]["staggered"]["inactive_region_n_rows"], [1])
        self.assertEqual(norm["source"], "metadata")
        self.assertIsNotNone(normalize_joint_feature_support({"degenerate_staggered_joint_supported": False}))
        self.assertIsNone(normalize_joint_feature_support({"unrelated": 1}))
        # Stored legacy metadata block is honored by resolve; degenerate query passes because supported.
        meta = {"applicability_domain": {"joint_feature_support": legacy_block}}
        resolved = resolve_joint_feature_support(meta, self.train)
        self.assertEqual(resolved["source"], "metadata")
        self.assertTrue(resolved["degenerate_staggered_joint_supported"])
        q_deg = _params(n_rows=1, n_cols=2, pattern="staggered")
        res = check_joint_feature_support(resolved, [q_deg])
        self.assertEqual(res["joint_feature_in_domain"], [True])
        # A non-degenerate staggered query is rejected when only the degenerate staggered regime was observed.
        res_active = check_joint_feature_support(resolved, [_params(n_rows=3, n_cols=3, pattern="staggered")])
        self.assertEqual(res_active["joint_feature_in_domain"], [False])
        self.assertEqual(res_active["joint_feature_outside"], [[UNOBSERVED_INTERACTION_REGIME_REASON]])
        # Metadata without any joint field is inferred from training rows (old metadata compatibility).
        inferred = resolve_joint_feature_support({"training_sample_ids": []}, self.train)
        self.assertEqual(inferred["source"], "inferred_from_training_rows")
        self.assertEqual(inferred["schema_version"], "2.0")
        self.assertEqual(inferred["observed_patterns"], ["rect", "staggered"])


class _V003ContextMixin:
    @classmethod
    def _ensure_context(cls):
        if getattr(cls, "_ctx_ready", False):
            return
        cls.meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
        cls.art15 = json.loads(ART15.read_text(encoding="utf-8"))
        cls.art16 = json.loads(ART16.read_text(encoding="utf-8"))
        cls.art17 = json.loads(ART17.read_text(encoding="utf-8"))
        cls.artH = json.loads(ARTH.read_text(encoding="utf-8"))
        cls.art18_text = ARTIFACT.read_text(encoding="utf-8")
        cls.art18 = json.loads(cls.art18_text)
        cls.md_text = MD_PATH.read_text(encoding="utf-8")
        cls.designs16 = {d["point_id"]: d for d in cls.art16["designs"]}
        cls.designsH = {d["point_id"]: d for d in cls.artH["designs"]}
        cls.all_rows = _read_l2_rows_readonly()
        train_ids = set(cls.meta["training_sample_ids"])
        cls.train_rows = [r for r in cls.all_rows if r["sample_id"] in train_ids]
        cls.train_params = [r["params"] for r in cls.train_rows]
        cls.X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in cls.train_params], dtype=float)
        cls.model, cls.loaded_meta = load_predictor(MODEL_DIR)
        cls._ctx_ready = True

    def _evaluate(self, params_list, *, constraints=None):
        self._ensure_context()
        rows = [params_list] if isinstance(params_list, dict) else list(params_list)
        Xq = np.array([feature_vector(p, FEATURE_NAMES) for p in rows], dtype=float)
        kwargs = dict(
            train_params=self.train_params,
            query_params=rows,
            raw_param_domain=self.meta["raw_param_domain"],
            outside_z_limit=float(self.meta["applicability_domain"].get("outside_z_limit", 1.0)),
            raw_param_abs_tol=float(self.meta.get("raw_param_abs_tol", 1e-9)),
            meta=self.meta,
        )
        if constraints is not None:
            kwargs["joint_support_constraints"] = constraints
        return evaluate_domain(self.X_train, FEATURE_NAMES, Xq, **kwargs)


class TestRealV003GeneralSupport(_V003ContextMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._ensure_context()

    def test_old_v003_metadata_compat_and_support_structure(self):
        self.assertNotIn("joint_feature_support", self.meta)
        self.assertNotIn("joint_feature_support", self.meta.get("applicability_domain") or {})
        support = resolve_joint_feature_support(
            self.meta, self.train_params, train_features=self.X_train, feature_names=FEATURE_NAMES
        )
        self.assertEqual(support["source"], "inferred_from_training_rows")
        self.assertEqual(support["schema_version"], "2.0")
        self.assertEqual(support["rule"], JOINT_FEATURE_SUPPORT_RULE)
        self.assertTrue(support["support_available"])
        self.assertTrue(support["discrete_support_available"])
        self.assertEqual(support["n_training_rows"], 32)
        self.assertEqual(support["n_parsed_rows"], 32)
        self.assertEqual(support["observed_patterns"], ["rect", "staggered"])
        self.assertFalse(support["degenerate_staggered_joint_supported"])
        self.assertEqual(support["degenerate_staggered_training_row_count"], 0)
        self.assertEqual(
            [(r["pattern"], r["n_rows"], r["count"]) for r in support["observed_pattern_n_rows"]],
            [("rect", 1, 7), ("rect", 2, 8), ("rect", 3, 8), ("staggered", 2, 9)],
        )
        self.assertEqual(support["pattern_support"]["rect"]["observed_n_rows"], [1, 2, 3])
        self.assertEqual(support["pattern_support"]["staggered"]["observed_n_rows"], [2])
        self.assertEqual(support["pattern_support"]["staggered"]["active_region_n_rows"], [2])
        self.assertEqual(support["pattern_support"]["staggered"]["inactive_region_n_rows"], [])
        params_only = build_joint_feature_support(self.train_params)
        features_only = build_joint_feature_support([], train_features=self.X_train, feature_names=FEATURE_NAMES)
        for alt in (params_only, features_only):
            self.assertEqual(alt["observed_pattern_n_rows"], support["observed_pattern_n_rows"])
            self.assertEqual(alt["pattern_support"], support["pattern_support"])
            self.assertFalse(alt["degenerate_staggered_joint_supported"])
        self.assertEqual(self.art18["training_support_evidence"]["support_resolved_from_old_metadata"]["schema_version"], "2.0")
        self.assertFalse(self.art18["training_support_evidence"]["metadata_has_joint_feature_support_field"])

    def test_p1_p2_rejected_and_p3_r1_rect_in_domain(self):
        p1 = self.designs16["P1"]["params"]
        p2 = self.designs16["P2"]["params"]
        p3 = self.designs16["P3"]["params"]
        res = self._evaluate([p1, p2, p3])
        self.assertEqual(res["feature_in_domain"], [True, True, True])
        self.assertEqual(res["raw_param_in_domain"], [True, True, True])
        self.assertEqual(res["joint_feature_in_domain"], [False, False, True])
        self.assertEqual(
            res["joint_feature_outside"],
            [[DEGENERATE_STAGGERED_REASON], [DEGENERATE_STAGGERED_REASON], []],
        )
        self.assertEqual(res["in_domain"], [False, False, True])
        self.assertEqual(
            res["decisions"],
            [DOMAIN_FALLBACK_DECISION, DOMAIN_FALLBACK_DECISION, DOMAIN_IN_DECISION],
        )
        self.assertEqual(res["fallback_to_real_simulation"], [True, True, False])
        self.assertEqual(len(res["warnings"]), 2)
        for i in (0, 1):
            self.assertIn(DEGENERATE_STAGGERED_REASON, res["warnings"][i])
            self.assertIn("fallback_to_real_simulation=True", res["warnings"][i])
            detail = res["joint_feature_details"][i][DEGENERATE_STAGGERED_REASON]
            self.assertEqual(detail["rule"], LEGACY_DEGENERATE_STAGGERED_RULE)
            self.assertEqual(detail["pattern"], "staggered")
            self.assertEqual(detail["n_rows"], 1.0)
            self.assertFalse(detail["joint_supported_in_training"])
            self.assertTrue(detail["support_available"])
        self.assertEqual(res["joint_feature_details"][2], {})
        self.assertEqual(res["decisions"][2], DOMAIN_IN_DECISION)
        # r1_rect twins remain in-domain.
        res_rect = self._evaluate([dict(p1, pattern="rect"), dict(p2, pattern="rect")])
        self.assertEqual(res_rect["joint_feature_in_domain"], [True, True])
        self.assertEqual(res_rect["in_domain"], [True, True])
        self.assertEqual(res_rect["warnings"], [])
        self.assertEqual(res_rect["joint_feature_details"], [{}, {}])

    def test_v015_r4_still_ood_but_joint_support_passes(self):
        r4 = self.art15["ood_design"]["params"]
        res = self._evaluate(r4)
        self.assertEqual(res["feature_in_domain"], [False])
        self.assertEqual(res["raw_param_in_domain"], [False])
        self.assertEqual(res["raw_param_outside"], [["n_rows"]])
        self.assertEqual(res["joint_feature_in_domain"], [True])
        self.assertEqual(res["joint_feature_outside"], [[]])
        self.assertEqual(res["joint_feature_details"], [{}])
        self.assertEqual(res["in_domain"], [False])
        self.assertEqual(res["decisions"], [DOMAIN_FALLBACK_DECISION])
        self.assertEqual(res["fallback_to_real_simulation"], [True])
        self.assertEqual(res["warnings"], [])

    def test_h1_h5_in_domain_and_predictions_unchanged(self):
        ids = ["H1", "H2", "H3", "H4", "H5"]
        rows = [self.designsH[i]["params"] for i in ids]
        res = self._evaluate(rows)
        self.assertEqual(res["feature_in_domain"], [True] * 5)
        self.assertEqual(res["raw_param_in_domain"], [True] * 5)
        self.assertEqual(res["joint_feature_in_domain"], [True] * 5)
        self.assertEqual(res["joint_feature_outside"], [[]] * 5)
        self.assertEqual(res["in_domain"], [True] * 5)
        self.assertEqual(res["decisions"], [DOMAIN_IN_DECISION] * 5)
        self.assertEqual(res["fallback_to_real_simulation"], [False] * 5)
        self.assertEqual(res["warnings"], [])
        Xq = np.array([feature_vector(p, FEATURE_NAMES) for p in rows], dtype=float)
        mean, std = predict_with_std(self.model, Xq)
        for i, pid in enumerate(ids):
            hp = self.designsH[pid]["v003_evaluation"]["hard_prediction"]
            self.assertAlmostEqual(float(np.asarray(mean)[i]), hp["k_geom_pred"], places=12)
            self.assertAlmostEqual(float(np.asarray(std)[i]), hp["k_geom_std"], places=12)
            k_target = float(hp["k_geom_target_femm"])
            rel_pct = abs(float(hp["k_geom_pred"]) - k_target) / abs(k_target) * 100.0
            self.assertAlmostEqual(hp["rel_error_pct"], rel_pct, places=10)
            self.assertLess(hp["rel_error_pct"], 2.0)
            self.assertTrue(hp["within_2pct_tolerance"])

    def test_test_verify2_coverage_1_0_and_strict_lens_rejects_them(self):
        for split, ev_name, n_expected in (
            ("TEST", "evaluation.json", 4),
            ("VERIFY2", "evaluation_verify2.json", 5),
        ):
            rows = [r for r in self.all_rows if r["split"] == split]
            self.assertEqual(len(rows), n_expected)
            self.assertEqual(sorted({r["group_id"] for r in rows}), ["r3_staggered"])
            res = self._evaluate([r["params"] for r in rows])
            self.assertEqual(res["joint_feature_in_domain"], [True] * n_expected)
            self.assertEqual(res["joint_feature_outside"], [[]] * n_expected)
            self.assertEqual(res["raw_param_in_domain"], [True] * n_expected)
            self.assertEqual(res["feature_in_domain"], [True] * n_expected)
            self.assertEqual(res["in_domain"], [True] * n_expected)
            self.assertEqual(res["decisions"], [DOMAIN_IN_DECISION] * n_expected)
            self.assertEqual(res["fallback_to_real_simulation"], [False] * n_expected)
            self.assertEqual(res["warnings"], [])
            # Recorded evaluation files keep coverage 1.0 and match recomputation.
            ev_path = MODEL_DIR / ev_name
            ev = json.loads(ev_path.read_text(encoding="utf-8"))
            recorded_in = ev["test_applicability"]["in_domain"] if split == "TEST" else ev["applicability"]["in_domain"]
            self.assertEqual(recorded_in, [True] * n_expected)
            self.assertEqual(sum(1 for x in recorded_in if x) / len(recorded_in), 1.0)
            entry = self.art18["test_verify2_coverage"][split]
            self.assertEqual(entry["evaluation_file"], f"{MODEL_REL}/{ev_name}")
            self.assertEqual(entry["evaluation_file_sha256"], sha256_file(ev_path))
            self.assertEqual(entry["n_samples"], n_expected)
            self.assertEqual(entry["families"], ["r3_staggered"])
            self.assertEqual(entry["recorded_in_domain"], [True] * n_expected)
            self.assertEqual(entry["recomputed_in_domain"], [True] * n_expected)
            self.assertEqual(entry["recomputed_joint_feature_in_domain"], [True] * n_expected)
            self.assertEqual(entry["recomputed_raw_param_in_domain"], [True] * n_expected)
            self.assertEqual(entry["recomputed_decisions"], [DOMAIN_IN_DECISION] * n_expected)
            self.assertEqual(entry["recomputed_fallback_to_real_simulation"], [False] * n_expected)
            self.assertAlmostEqual(entry["recorded_domain_coverage"], 1.0, places=12)
            self.assertAlmostEqual(entry["recomputed_domain_coverage"], 1.0, places=12)
            self.assertTrue(entry["coverage_preserved"])
            metrics_obj = ev["test_metrics_independent"] if split == "TEST" else ev["metrics"]
            for k in ("n", "mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct", "mean_error_bias"):
                self.assertEqual(entry["recorded_metrics_readonly_reference"][k], metrics_obj[k])
        # Official VERIFY (n=5) remains untouched and in-domain too.
        self.assertTrue((MODEL_DIR / "evaluation_verify.json").exists())
        self.assertEqual(self.art18["v003_integrity"]["v003_files"]["evaluation_verify.json"]["sha256_after"], sha256_file(MODEL_DIR / "evaluation_verify.json"))
        # Boundary demonstration: strict exact-cell mode would reject r3_staggered (why it is off by default).
        verify2_rows = [r for r in self.all_rows if r["split"] == "VERIFY2"]
        strict = self._evaluate([r["params"] for r in verify2_rows], constraints={"require_exact_pattern_n_rows": True})
        self.assertEqual(strict["joint_feature_in_domain"], [False] * 5)
        self.assertTrue(all(x == [UNOBSERVED_PATTERN_N_ROWS_REASON] for x in strict["joint_feature_outside"]))
        self.assertEqual(strict["in_domain"], [False] * 5)

    def test_artifact_and_doc_consistency_with_replay(self):
        d = self.art18
        self.assertTrue(ARTIFACT.exists())
        self.assertLess(ARTIFACT.stat().st_size, MAX_JSON_BYTES)
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["check_id"], "domain_gate_general_support_v018")
        self.assertEqual(d["status"], "VERIFIED_OFFLINE_GATE_GENERALIZATION")
        self.assertEqual(
            d["status_subtype"],
            "P1_P2_V015_R4_OOD_REJECTED_P3_H1_H5_IN_DOMAIN_TEST_VERIFY2_COVERAGE_1_0",
        )
        self.assertEqual(d["hardware_status"], "NOT_RELEASED")
        self.assertTrue(d["not_a_model_accuracy_improvement"])
        self.assertFalse(d["model_retrained_or_refit"])
        self.assertIn("OPEN", d["ki14_status"])
        self.assertTrue(MD_PATH.exists())
        self.assertGreater(MD_PATH.stat().st_size, 0)
        self.assertIn("NOT_RELEASED", self.md_text)
        self.assertIn("KI-14", self.md_text)
        self.assertIn("OPEN", self.md_text)
        self.assertIn("不提升模型物理精度", self.md_text)
        self.assertIn("不关闭 KI-14", self.md_text)
        for text in (self.art18_text, self.md_text):
            for marker in HOST_MARKERS:
                self.assertNotIn(marker, text)
        limits = " ".join(d["limitations"])
        self.assertIn("Not a model accuracy improvement", limits)
        self.assertIn("Does not close KI-14", limits)
        self.assertIn("NOT_RELEASED", limits)
        rule = d["rule"]
        self.assertEqual(rule["name"], "joint_feature_support_general_v018")
        self.assertEqual(rule["implementation"]["module"], "src/planarmag/experiments/domain.py")
        self.assertEqual(rule["implementation"]["module_sha256_at_generation"], sha256_file(DOMAIN_PY))
        self.assertTrue(d["summary"]["all_hard_predictions_numerically_unchanged"])
        self.assertTrue(d["summary"]["v017_p1_p2_p3_outcome_preserved"])
        self.assertTrue(d["summary"]["not_a_model_accuracy_improvement"])
        self.assertTrue(d["v017_gate_comparison"]["all_equal"])
        # Synthetic probes recorded in artifact.
        probes = d["training_support_evidence"]["synthetic_generalization_probes"]
        self.assertFalse(probes["unobserved_discrete_pattern"]["in_domain"])
        self.assertEqual(probes["unobserved_discrete_pattern"]["reason_codes"], [UNOBSERVED_PATTERN_REASON])
        self.assertFalse(probes["degenerate_only_training_active_interaction_query"]["in_domain"])
        self.assertEqual(
            probes["degenerate_only_training_active_interaction_query"]["reason_codes"],
            [UNOBSERVED_INTERACTION_REGIME_REASON],
        )
        self.assertTrue(probes["active_interaction_regime_vs_strict_exact_cell"]["default"]["in_domain"])
        self.assertFalse(
            probes["active_interaction_regime_vs_strict_exact_cell"]["strict_require_exact_pattern_n_rows"]["in_domain"]
        )
        self.assertFalse(probes["degenerate_staggered_rejected_on_synthetic_training"]["in_domain"])
        # Replay every point independently through evaluate_domain and the frozen model.
        table = d["before_after_table"]
        self.assertEqual(list(table.keys()), EXPECTED_POINT_ORDER)
        for pid in EXPECTED_POINT_ORDER:
            entry = table[pid]
            p = entry["params"]
            self.assertEqual(entry["physical_design_hash"], physical_design_hash(p))
            dom = self._evaluate(p)
            after = entry["after"]
            self.assertEqual(after["feature_in_domain"], dom["feature_in_domain"][0], msg=pid)
            self.assertEqual(after["raw_param_in_domain"], dom["raw_param_in_domain"][0], msg=pid)
            self.assertEqual(after["raw_param_outside"], dom["raw_param_outside"][0], msg=pid)
            self.assertEqual(after["joint_feature_in_domain"], dom["joint_feature_in_domain"][0], msg=pid)
            self.assertEqual(after["joint_feature_outside"], dom["joint_feature_outside"][0], msg=pid)
            self.assertEqual(after["joint_feature_details"], dom["joint_feature_details"][0], msg=pid)
            self.assertEqual(after["in_domain"], dom["in_domain"][0], msg=pid)
            self.assertEqual(after["decision"], dom["decisions"][0], msg=pid)
            self.assertEqual(after["fallback_to_real_simulation"], dom["fallback_to_real_simulation"][0], msg=pid)
            self.assertEqual(after["would_be_used"], after["in_domain"], msg=pid)
            self.assertEqual(after["warnings"], dom["warnings"], msg=pid)
            Xq = np.array([feature_vector(p, FEATURE_NAMES)], dtype=float)
            mean, std = predict_with_std(self.model, Xq)
            k_pred = float(np.asarray(mean, dtype=float)[0])
            k_std = float(np.asarray(std, dtype=float)[0])
            self.assertAlmostEqual(after["k_geom_pred"], k_pred, places=12, msg=pid)
            self.assertAlmostEqual(after["k_geom_std"], k_std, places=12, msg=pid)
            self.assertAlmostEqual(after["k_geom_pred"], entry["before"]["k_geom_pred"], places=12, msg=pid)
            self.assertAlmostEqual(after["k_geom_std"], entry["before"]["k_geom_std"], places=12, msg=pid)
            self.assertEqual(after["k_geom_pred_delta_vs_before"], 0.0, msg=pid)
            self.assertEqual(after["k_geom_std_delta_vs_before"], 0.0, msg=pid)
            self.assertTrue(after["hard_prediction_numeric_unchanged"], msg=pid)
            target = entry["femm_evidence"]["k_geom_target_femm"]
            self.assertAlmostEqual(after["abs_error"], abs(k_pred - target), places=12, msg=pid)
            self.assertAlmostEqual(after["signed_error"], k_pred - target, places=12, msg=pid)
            self.assertAlmostEqual(after["rel_error_pct"], abs(k_pred - target) / abs(target) * 100.0, places=10, msg=pid)
            self.assertAlmostEqual(after["rel_error_pct"], entry["before"]["rel_error_pct"], places=9, msg=pid)
            self.assertEqual(
                after["decision"],
                DOMAIN_IN_DECISION if after["in_domain"] else DOMAIN_FALLBACK_DECISION,
                msg=pid,
            )
        # Specific expected statuses.
        for pid in ("P1", "P2"):
            a = table[pid]["after"]
            self.assertFalse(a["in_domain"])
            self.assertFalse(a["would_be_used"])
            self.assertTrue(a["fallback_to_real_simulation"])
            self.assertFalse(a["joint_feature_in_domain"])
            self.assertEqual(a["joint_feature_outside"], [DEGENERATE_STAGGERED_REASON])
            self.assertEqual(a["point_verdict"], "OOD_REJECTED")
            self.assertGreater(a["rel_error_pct"], 2.0)
            self.assertTrue(table[pid]["change"]["in_domain_changed"])
        for pid in ("P3", "H1", "H2", "H3", "H4", "H5"):
            a = table[pid]["after"]
            self.assertTrue(a["in_domain"], msg=pid)
            self.assertTrue(a["would_be_used"], msg=pid)
            self.assertFalse(a["fallback_to_real_simulation"], msg=pid)
            self.assertEqual(a["decision"], DOMAIN_IN_DECISION, msg=pid)
            self.assertEqual(a["point_verdict"], "IN_DOMAIN_PASS", msg=pid)
            self.assertEqual(a["joint_feature_outside"], [], msg=pid)
            self.assertEqual(a["warnings"], [], msg=pid)
            self.assertLess(a["rel_error_pct"], 2.0, msg=pid)
        r4 = table["V015_R4"]["after"]
        self.assertFalse(r4["feature_in_domain"])
        self.assertFalse(r4["raw_param_in_domain"])
        self.assertEqual(r4["raw_param_outside"], ["n_rows"])
        self.assertTrue(r4["joint_feature_in_domain"])
        self.assertEqual(r4["joint_feature_outside"], [])
        self.assertFalse(r4["in_domain"])
        self.assertTrue(r4["fallback_to_real_simulation"])
        self.assertEqual(r4["point_verdict"], "OOD_REJECTED")
        self.assertFalse(table["V015_R4"]["change"]["in_domain_changed"])
        # Summary matches the table.
        s = d["summary"]
        self.assertEqual(s["n_points"], 9)
        self.assertEqual(s["n_out_of_domain_before"], 1)
        self.assertEqual(s["n_out_of_domain_after"], 3)
        self.assertEqual(s["n_in_domain_after"], 6)
        self.assertEqual(s["ood_fallback_points_before"], ["V015_R4"])
        self.assertEqual(s["ood_fallback_points_after"], ["P1", "P2", "V015_R4"])
        self.assertEqual(s["newly_rejected_points"], ["P1", "P2"])
        self.assertEqual(s["unchanged_in_domain_points"], ["P3", "H1", "H2", "H3", "H4", "H5"])
        self.assertEqual(s["unchanged_ood_points"], ["V015_R4"])
        self.assertTrue(s["all_in_domain_observation_points_within_2pct"])
        # Before values match the historical source artifacts (read-only reference).
        for pid in ("P1", "P2", "P3"):
            v16 = self.designs16[pid]["v003_evaluation"]
            hp = v16["hard_prediction"]
            before = table[pid]["before"]
            self.assertEqual(before["in_domain"], v16["in_domain"])
            self.assertEqual(before["decision"], v16["decision"])
            self.assertEqual(before["would_be_used"], hp["would_be_used"])
            self.assertEqual(before["point_verdict"], v16["point_verdict"])
            self.assertAlmostEqual(before["k_geom_pred"], hp["k_geom_pred"], places=12)
            self.assertAlmostEqual(before["rel_error_pct"], hp["rel_error_pct"], places=10)
            old17 = self.art17["before_after_table"][pid]["after"]
            new = table[pid]["after"]
            for key in ("in_domain", "decision", "joint_feature_in_domain", "joint_feature_outside", "joint_feature_details", "warnings", "point_verdict"):
                self.assertEqual(new[key], old17[key], msg=f"{pid}.{key}")
        v15_eval = self.art15["v003_evaluation"]
        v15_hp = v15_eval["hard_prediction_observation_only"]
        before4 = table["V015_R4"]["before"]
        self.assertEqual(before4["in_domain"], v15_eval["in_domain"])
        self.assertEqual(before4["decision"], v15_eval["decision"])
        self.assertEqual(before4["would_be_used"], v15_hp["would_be_used"])
        self.assertEqual(before4["point_verdict"], "OOD_REJECTED")
        self.assertAlmostEqual(before4["k_geom_pred"], v15_hp["k_geom_pred"], places=12)
        for pid in ("H1", "H2", "H3", "H4", "H5"):
            v17 = self.designsH[pid]["v003_evaluation"]
            hp = v17["hard_prediction"]
            before = table[pid]["before"]
            self.assertEqual(before["in_domain"], v17["in_domain"])
            self.assertEqual(before["decision"], v17["decision"])
            self.assertEqual(before["point_verdict"], v17["point_verdict"])
            self.assertAlmostEqual(before["k_geom_pred"], hp["k_geom_pred"], places=12)
            self.assertAlmostEqual(before["rel_error_pct"], hp["rel_error_pct"], places=10)

    def test_artifact_integrity_hashes_and_temp_cleanup_manifest(self):
        d = self.art18
        v = d["v003_integrity"]
        on_disk_names = sorted(p.name for p in MODEL_DIR.iterdir() if p.is_file())
        self.assertEqual(sorted(v["v003_files"].keys()), on_disk_names)
        for name, entry in v["v003_files"].items():
            actual = sha256_file(MODEL_DIR / name)
            self.assertEqual(entry["sha256_before"], actual, msg=name)
            self.assertEqual(entry["sha256_after"], actual, msg=name)
            self.assertTrue(entry["unchanged"], msg=name)
            self.assertEqual(entry["size_bytes"], (MODEL_DIR / name).stat().st_size, msg=name)
        self.assertTrue(v["model_files_unchanged"])
        self.assertTrue(v["existing_evaluation_files_unchanged"])
        self.assertTrue(v["existing_evaluation_metrics_unchanged"])
        self.assertFalse(v["model_retrained_or_refit"])
        self.assertFalse(v["model_status_changed"])
        self.assertFalse(v["official_metrics_modified"])
        self.assertFalse(v["metadata_has_joint_feature_support_field"])
        self.assertEqual(v["model_sha256"], sha256_file(MODEL_DIR / "model.joblib"))
        self.assertEqual(v["metadata_sha256"], sha256_file(MODEL_DIR / "metadata.json"))
        self.assertEqual(v["data_hash"], self.meta["data_hash"])
        self.assertEqual(v["model_type"], self.meta["model_type"])
        self.assertEqual(
            v["model_sha256"], self.art16["integrity"]["model_files"]["model.joblib"]["sha256_after"]
        )
        self.assertEqual(
            v["metadata_sha256"], self.art16["integrity"]["model_files"]["metadata.json"]["sha256_after"]
        )
        self.assertTrue(v["v003_files"]["model.joblib"]["matches_v016_integrity"])
        self.assertTrue(v["v003_files"]["metadata.json"]["matches_v016_integrity"])
        db = d["database_integrity"]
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
        hist = d["historical_artifacts_integrity"]
        expected_hist = {
            "v015_ood_family_check": (ART15, "VERIFIED_OOD_REJECTED"),
            "v016_independent_family_check": (ART16, "FAILED"),
            "v017_domain_gate_hardening": (ART17, "VERIFIED_OFFLINE_GATE_HARDENING"),
            "v017_additional_heldout_check": (ARTH, "VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION"),
        }
        self.assertEqual(set(hist.keys()), set(expected_hist.keys()))
        for key, (path, status) in expected_hist.items():
            entry = hist[key]
            actual = sha256_file(path)
            self.assertEqual(entry["path"], str(path.relative_to(ROOT)).replace("\\", "/"))
            self.assertEqual(entry["sha256_before"], actual, msg=key)
            self.assertEqual(entry["sha256_after"], actual, msg=key)
            self.assertTrue(entry["unchanged"], msg=key)
            self.assertEqual(entry["size_bytes"], path.stat().st_size, msg=key)
            self.assertEqual(entry["status_preserved"], status, msg=key)
        self.assertEqual(d["v017_gate_comparison"]["historical_artifact_sha256"], sha256_file(ART17))
        ev = d["real_femm_evidence_readonly_reference"]
        self.assertAlmostEqual(ev["tolerance_pct"], 2.0, places=12)
        for key, src in ev["sources"].items():
            self.assertEqual(src["sha256"], sha256_file(ROOT / src["path"]), msg=key)
            self.assertEqual(src["size_bytes"], (ROOT / src["path"]).stat().st_size, msg=key)
        self.assertEqual(d["v003_integrity"]["metadata_has_joint_feature_support_field"], False)
        # Temp cleanup manifest is compact, sanitized and self-consistent.
        tc = d["temp_cleanup"]
        self.assertEqual(tc["directory"], "<TEMP>/v018_gate_tmp/")
        self.assertTrue(tc["deleted"])
        self.assertGreaterEqual(len(tc["files"]), 1)
        self.assertEqual(tc["total_files"], len(tc["files"]))
        self.assertEqual(tc["total_bytes"], sum(f["size_bytes"] for f in tc["files"]))
        self.assertGreater(tc["total_bytes"], 0)
        for f in tc["files"]:
            self.assertRegex(f["sha256"], HEX64)
            self.assertGreater(f["size_bytes"], 0)
            self.assertNotIn(":", f["path"])
            self.assertNotIn("\\", f["path"])
        self.assertEqual({f["path"] for f in tc["files"]}, {"gen_domain_gate_v018.py"})

    def test_read_only_replay_does_not_modify_files(self):
        before_model = {p.name: sha256_file(p) for p in MODEL_DIR.iterdir() if p.is_file()}
        db_before = sha256_file(DB_PATH)
        art_before = sha256_file(ARTIFACT)
        hist_before = {p.name: sha256_file(p) for p in (ART15, ART16, ART17, ARTH)}
        p1 = self.designs16["P1"]["params"]
        p3 = self.designs16["P3"]["params"]
        res = self._evaluate([p1, p3])
        self.assertEqual(res["in_domain"], [False, True])
        self.assertEqual({p.name: sha256_file(p) for p in MODEL_DIR.iterdir() if p.is_file()}, before_model)
        self.assertEqual(sha256_file(DB_PATH), db_before)
        self.assertEqual(sha256_file(ARTIFACT), art_before)
        self.assertEqual({p.name: sha256_file(p) for p in (ART15, ART16, ART17, ARTH)}, hist_before)


if __name__ == "__main__":
    unittest.main()
