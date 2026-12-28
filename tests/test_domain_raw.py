"""Regression tests for raw-parameter applicability domain (V0.1.2).

The original 8-D feature box ignored ``plating_um``, ``barrel_length_mm``,
``copper_thickness_um`` and other raw geometry/material inputs, so e.g.
plating 25 -> 18 um still passed as in-domain.  These tests cover:

* pure-function raw domain/combination logic (plating/barrel/copper mutations);
* canonical physical design keys for cross-dataset dedup;
* read-only real-database samples (never writing the main SQLite file);
* frozen evaluation with legacy metadata (no ``raw_param_domain``), rebuilt
  from ``training_sample_ids`` on a temporary database/artifact copy;
* metadata written by training includes the raw parameter domain.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np

from planarmag.experiments.domain import (
    build_raw_param_domain,
    check_raw_param_domain,
    evaluate_domain,
    resolve_raw_param_domain,
)
from planarmag.experiments.features import (
    FEATURE_NAMES,
    RAW_DOMAIN_PARAMS,
    RAW_PARAM_ABS_TOL,
    feature_vector,
    physical_design_hash,
    physical_design_key,
    physical_design_key_json,
    raw_param_vector,
)
from planarmag.experiments.fitting import MODEL_ID, TARGET_NAME, evaluate_frozen_model, train_model_version
from planarmag.experiments.store import SimulationStore

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "databases" / "simulation_factory.sqlite"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"

REQUIRED_RAW_PARAMS = [
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "inlet_length_mm",
    "pad_width_mm",
    "edge_margin_mm",
    "copper_thickness_um",
    "temp_c",
]


def _base_params(**overrides):
    params = {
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
    params.update(overrides)
    return params


def _read_l2_rows_readonly() -> list[dict]:
    """Read L2 FEMM coupon rows from the project DB in immutable read-only mode."""
    uri = DB.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        raw_rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.features_json, s.target_value, s.split, s.group_id "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id "
            "WHERE s.target_name = 'geometry_factor_total' AND s.tier = 'L2_FEMM_2D' "
            "AND s.solver = 'FEMM_CURRENT_FLOW' AND r.status = 'PASSED' "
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
        for r in raw_rows
    ]


class TestPhysicalDesignKey(unittest.TestCase):
    def test_key_is_canonical_json_serializable_and_ignores_derived_fields(self):
        p1 = _base_params()
        # Different insertion order, extra derived bookkeeping fields and a
        # float-noise pitch must map to the exact same canonical key.
        p2 = {
            "family": "r2_rect",
            "n_vias": 6,  # n_cols-derived field: must not define the key
            "temp_c": 20.0,
            "copper_thickness_um": 35.0,
            "edge_margin_mm": 1.2,
            "pad_width_mm": 4.0,
            "inlet_length_mm": 3.0,
            "barrel_length_mm": 1.6,
            "plating_um": 25.0,
            "finished_diameter_mm": 0.3,
            "pitch_y_mm": 1.2,
            "pitch_x_mm": 1.2000000000000002,
            "pattern": "rect",
            "n_cols": 3,
            "n_rows": 2,
        }
        k1 = physical_design_key(p1)
        k2 = physical_design_key(p2)
        self.assertEqual(k1, k2)
        self.assertEqual(physical_design_key_json(p1), physical_design_key_json(p2))
        self.assertEqual(physical_design_hash(p1), physical_design_hash(p2))
        self.assertEqual(len(physical_design_hash(p1)), 64)
        json.dumps(k1)  # must be JSON serializable
        for name in RAW_DOMAIN_PARAMS:
            self.assertIn(name, k1)
        self.assertIn("pattern", k1)
        self.assertNotIn("n_vias", k1)
        self.assertNotIn("family", k1)

    def test_key_changes_with_plating_barrel_copper_and_columns(self):
        base = _base_params()
        base_key = physical_design_key(base)
        base_hash = physical_design_hash(base)
        for change in (
            {"plating_um": 18.0},
            {"barrel_length_mm": 2.4},
            {"copper_thickness_um": 70.0},
            {"n_cols": 4, "n_vias": 8},
            {"pattern": "staggered"},
            {"temp_c": 60.0},
        ):
            changed = _base_params(**change)
            self.assertNotEqual(physical_design_key(changed), base_key, msg=str(change))
            self.assertNotEqual(physical_design_hash(changed), base_hash, msg=str(change))

    def test_raw_param_vector_normalized_and_aligned(self):
        base = _base_params()
        vec = raw_param_vector(base)
        self.assertEqual(len(vec), len(RAW_DOMAIN_PARAMS))
        self.assertTrue(all(isinstance(v, float) for v in vec))
        plating_idx = RAW_DOMAIN_PARAMS.index("plating_um")
        self.assertEqual(vec[plating_idx], 25.0)
        thin = raw_param_vector(_base_params(plating_um=18.0))
        self.assertEqual(thin[plating_idx], 18.0)
        self.assertEqual([i for i, (a, b) in enumerate(zip(vec, thin)) if a != b], [plating_idx])


class TestRawParamDomainPure(unittest.TestCase):
    def test_build_and_check_raw_param_domain(self):
        train = [_base_params(), _base_params(n_rows=3, n_cols=4, n_vias=12)]
        raw_domain = build_raw_param_domain(train)
        for name in REQUIRED_RAW_PARAMS + ["n_rows", "n_cols", "pitch_x_mm", "pitch_y_mm"]:
            self.assertIn(name, raw_domain)
        self.assertEqual(raw_domain["plating_um"], {"min": 25.0, "max": 25.0})
        self.assertEqual(raw_domain["barrel_length_mm"], {"min": 1.6, "max": 1.6})
        self.assertEqual(raw_domain["copper_thickness_um"], {"min": 35.0, "max": 35.0})
        self.assertEqual(raw_domain["finished_diameter_mm"], {"min": 0.3, "max": 0.3})
        self.assertEqual(raw_domain["temp_c"], {"min": 20.0, "max": 20.0})
        self.assertEqual(raw_domain["n_rows"], {"min": 2.0, "max": 3.0})
        self.assertEqual(raw_domain["n_cols"], {"min": 3.0, "max": 4.0})
        self.assertNotIn("n_vias", raw_domain)

        queries = [
            _base_params(),
            _base_params(plating_um=18.0),
            _base_params(barrel_length_mm=2.4),
            _base_params(copper_thickness_um=70.0),
            _base_params(plating_um=25.0 + RAW_PARAM_ABS_TOL * 0.5),  # inside tolerance
            _base_params(plating_um=25.0 + RAW_PARAM_ABS_TOL * 10.0),  # outside tolerance
            _base_params(plating_um=18.0, barrel_length_mm=2.4, copper_thickness_um=70.0),
        ]
        res = check_raw_param_domain(raw_domain, queries)
        self.assertEqual(
            res["raw_param_in_domain"],
            [True, False, False, False, True, False, False],
        )
        self.assertEqual(
            res["raw_param_outside"],
            [
                [],
                ["plating_um"],
                ["barrel_length_mm"],
                ["copper_thickness_um"],
                [],
                ["plating_um"],
                ["plating_um", "barrel_length_mm", "copper_thickness_um"],
            ],
        )
        self.assertEqual(res["raw_param_domain"], raw_domain)

    def test_feature_box_alone_misses_raw_changes_but_combined_domain_rejects(self):
        train = [_base_params(), _base_params(n_rows=3, n_cols=4, n_vias=12)]
        raw_domain = build_raw_param_domain(train)
        queries = [
            _base_params(),
            _base_params(plating_um=18.0),
            _base_params(barrel_length_mm=2.4),
            _base_params(copper_thickness_um=70.0),
        ]
        X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in train], dtype=float)
        X_q = np.array([feature_vector(p, FEATURE_NAMES) for p in queries], dtype=float)
        domain = evaluate_domain(
            X_train,
            FEATURE_NAMES,
            X_q,
            train_params=train,
            query_params=queries,
            raw_param_domain=raw_domain,
        )
        # The 8-D feature domain cannot see plating/barrel/copper changes.
        self.assertTrue(all(domain["feature_in_domain"]))
        self.assertEqual(domain["in_domain"], [True, False, False, False])
        self.assertEqual(domain["raw_param_in_domain"], [True, False, False, False])
        self.assertEqual(domain["raw_param_outside"][1], ["plating_um"])
        self.assertEqual(domain["raw_param_outside"][2], ["barrel_length_mm"])
        self.assertEqual(domain["raw_param_outside"][3], ["copper_thickness_um"])
        # Old applicability_domain keys stay available.
        for key in (
            "outside_z",
            "in_domain",
            "outside_features",
            "feature_min",
            "feature_max",
            "feature_mean",
            "feature_std",
            "feature_scale_effective",
            "outside_z_limit",
        ):
            self.assertIn(key, domain)
        self.assertEqual(domain["raw_param_domain"], raw_domain)

    def test_legacy_metadata_resolution(self):
        train = [_base_params(), _base_params(n_rows=3, n_cols=4, n_vias=12)]
        legacy_meta = {"training_sample_ids": ["a", "b"], "applicability_domain": {"outside_z_limit": 1.0}}
        resolved = resolve_raw_param_domain(legacy_meta, train)
        self.assertEqual(resolved["plating_um"], {"min": 25.0, "max": 25.0})
        self.assertEqual(resolved["barrel_length_mm"], {"min": 1.6, "max": 1.6})
        self.assertEqual(resolved["copper_thickness_um"], {"min": 35.0, "max": 35.0})
        self.assertEqual(resolved["n_cols"], {"min": 3.0, "max": 4.0})
        # Metadata-provided domain takes precedence over recomputation.
        explicit_meta = {"raw_param_domain": {"plating_um": {"min": 24.0, "max": 24.0}}}
        explicit = resolve_raw_param_domain(explicit_meta, train)
        self.assertEqual(explicit, {"plating_um": {"min": 24.0, "max": 24.0}})

    def test_missing_raw_domain_is_conservative(self):
        res = check_raw_param_domain({}, [_base_params()])
        self.assertFalse(res["raw_param_in_domain"][0])
        self.assertEqual(res["raw_param_outside"][0], ["raw_param_domain_unavailable"])


class TestRealDatabaseReadOnlyDomain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = _read_l2_rows_readonly()
        meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
        # Pre-existing v003 metadata on disk predates raw_param_domain.
        cls.v003_meta_has_raw_domain = "raw_param_domain" in meta
        train_ids = set(meta["training_sample_ids"])
        cls.train_rows = [r for r in cls.rows if r["sample_id"] in train_ids]
        cls.verify2_rows = [r for r in cls.rows if r["split"] == "VERIFY2"]
        assert len(cls.train_rows) >= 30 and len(cls.verify2_rows) == 5

    def test_real_training_domain_rejects_mutated_raw_inputs(self):
        train_params = [r["params"] for r in self.train_rows]
        raw_domain = build_raw_param_domain(train_params)
        self.assertEqual(raw_domain["plating_um"], {"min": 25.0, "max": 25.0})
        self.assertEqual(raw_domain["barrel_length_mm"], {"min": 1.6, "max": 1.6})
        self.assertEqual(raw_domain["copper_thickness_um"], {"min": 35.0, "max": 35.0})
        self.assertEqual(raw_domain["finished_diameter_mm"], {"min": 0.3, "max": 0.3})
        self.assertEqual(raw_domain["temp_c"], {"min": 20.0, "max": 20.0})

        base = dict(self.verify2_rows[0]["params"])
        queries = [
            base,
            {**base, "plating_um": 18.0},
            {**base, "barrel_length_mm": 2.4},
            {**base, "copper_thickness_um": 70.0},
        ]
        X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in train_params], dtype=float)
        X_q = np.array([feature_vector(p, FEATURE_NAMES) for p in queries], dtype=float)
        domain = evaluate_domain(
            X_train,
            FEATURE_NAMES,
            X_q,
            train_params=train_params,
            query_params=queries,
            raw_param_domain=raw_domain,
        )
        self.assertTrue(domain["raw_param_in_domain"][0])
        self.assertTrue(domain["in_domain"][0])
        self.assertTrue(all(domain["feature_in_domain"]))
        self.assertEqual(domain["raw_param_outside"][1], ["plating_um"])
        self.assertEqual(domain["raw_param_outside"][2], ["barrel_length_mm"])
        self.assertEqual(domain["raw_param_outside"][3], ["copper_thickness_um"])
        self.assertEqual(domain["in_domain"], [True, False, False, False])
        self.assertEqual(domain["raw_param_in_domain"], [True, False, False, False])

    def test_original_verification_samples_are_in_domain(self):
        train_params = [r["params"] for r in self.train_rows]
        query_params = [r["params"] for r in self.verify2_rows]
        X_train = np.array([feature_vector(p, FEATURE_NAMES) for p in train_params], dtype=float)
        X_q = np.array([feature_vector(p, FEATURE_NAMES) for p in query_params], dtype=float)
        domain = evaluate_domain(
            X_train,
            FEATURE_NAMES,
            X_q,
            train_params=train_params,
            query_params=query_params,
        )
        self.assertTrue(all(domain["in_domain"]))
        self.assertTrue(all(domain["raw_param_in_domain"]))
        self.assertEqual(domain["raw_param_outside"], [[] for _ in query_params])


class TestFrozenEvaluationTempCopy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.db_path = self.tmp_path / "factory_copy.sqlite"
        shutil.copy2(DB, self.db_path)
        self.model_copy = self.tmp_path / "models" / MODEL_ID / "v003"
        shutil.copytree(MODEL_DIR, self.model_copy)
        self.store = SimulationStore(self.db_path)
        with self.store.transaction() as con:
            con.execute(
                "UPDATE models SET artifact_dir=? WHERE model_id=? AND version='v003'",
                (str(self.model_copy), MODEL_ID),
            )

    def _mutate_sample_param(self, sample_id: str, field: str, value: float) -> None:
        with self.store.transaction() as con:
            row = con.execute("SELECT params_json FROM samples WHERE sample_id=?", (sample_id,)).fetchone()
            params = json.loads(row["params_json"])
            params[field] = value
            con.execute(
                "UPDATE samples SET params_json=? WHERE sample_id=?",
                (json.dumps(params, ensure_ascii=False, sort_keys=True), sample_id),
            )

    def test_legacy_metadata_recomputed_and_raw_mutations_rejected(self):
        meta = json.loads((self.model_copy / "metadata.json").read_text(encoding="utf-8"))
        # Simulate a legacy (pre-V0.1.2) artifact even if the freshly trained
        # model metadata now already contains raw_param_domain.
        meta.pop("raw_param_domain", None)
        if isinstance(meta.get("applicability_domain"), dict):
            meta["applicability_domain"].pop("raw_param_domain", None)
            meta["applicability_domain"].pop("raw_param_abs_tol", None)
        (self.model_copy / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self.assertNotIn("raw_param_domain", meta)  # legacy artifact path

        baseline = evaluate_frozen_model(self.store, MODEL_ID, "v003", split="VERIFY2")
        self.assertTrue(baseline["all_in_domain"])
        self.assertEqual(baseline["domain_coverage"], 1.0)
        app = baseline["applicability"]
        for key in ("raw_param_in_domain", "raw_param_outside", "raw_param_domain", "in_domain", "outside_z", "outside_features"):
            self.assertIn(key, app)
        self.assertTrue(all(app["raw_param_in_domain"]))
        self.assertEqual(app["raw_param_outside"], [[] for _ in baseline["predictions"]])
        # Recomputed from training_sample_ids because metadata lacked it.
        self.assertEqual(app["raw_param_domain"]["plating_um"], {"min": 25.0, "max": 25.0})
        self.assertEqual(app["raw_param_domain"]["barrel_length_mm"], {"min": 1.6, "max": 1.6})
        self.assertEqual(app["raw_param_domain"]["copper_thickness_um"], {"min": 35.0, "max": 35.0})
        self.assertEqual(app["raw_param_domain"]["finished_diameter_mm"], {"min": 0.3, "max": 0.3})
        self.assertEqual(app["raw_param_domain"]["temp_c"], {"min": 20.0, "max": 20.0})
        self.assertTrue((self.model_copy / "evaluation_verify2.json").exists())

        verify2_ids = [p["sample_id"] for p in baseline["predictions"]]
        self.assertEqual(len(verify2_ids), 5)
        mutations = [
            (verify2_ids[0], "plating_um", 18.0),
            (verify2_ids[1], "barrel_length_mm", 2.4),
            (verify2_ids[2], "copper_thickness_um", 70.0),
        ]
        for sid, field, value in mutations:
            self._mutate_sample_param(sid, field, value)

        mutated = evaluate_frozen_model(self.store, MODEL_ID, "v003", split="VERIFY2")
        self.assertFalse(mutated["all_in_domain"])
        self.assertEqual(mutated["n_out_of_domain"], 3)
        self.assertEqual(mutated["n_in_domain"], 2)
        self.assertAlmostEqual(mutated["domain_coverage"], 2.0 / 5.0)
        expected = {sid: field for sid, field, _ in mutations}
        for i, pred in enumerate(mutated["predictions"]):
            sid = pred["sample_id"]
            if sid in expected:
                self.assertFalse(mutated["applicability"]["in_domain"][i], msg=sid)
                self.assertTrue(mutated["applicability"]["feature_in_domain"][i], msg=sid)
                self.assertFalse(mutated["applicability"]["raw_param_in_domain"][i], msg=sid)
                self.assertEqual(mutated["applicability"]["raw_param_outside"][i], [expected[sid]], msg=sid)
            else:
                self.assertTrue(mutated["applicability"]["in_domain"][i], msg=sid)
                self.assertTrue(mutated["applicability"]["raw_param_in_domain"][i], msg=sid)
                self.assertEqual(mutated["applicability"]["raw_param_outside"][i], [], msg=sid)
        written = json.loads((self.model_copy / "evaluation_verify2.json").read_text(encoding="utf-8"))
        self.assertEqual(written["n_out_of_domain"], 3)
        self.assertIn("raw_param_outside", written["applicability"])

    def test_training_writes_raw_param_domain_and_new_models_enforce_it(self):
        artifact_root = self.tmp_path / "trained_models"
        res = train_model_version(
            self.store,
            model_id="domain-raw-test",
            version="v001",
            artifact_root=artifact_root,
            model_types=["physics_baseline"],
            notes="raw domain test",
        )
        self.assertEqual(res["version"], "v001")
        artifact_dir = Path(res["artifact_dir"])
        meta = json.loads((artifact_dir / "metadata.json").read_text(encoding="utf-8"))
        self.assertIn("raw_param_domain", meta)
        raw_domain = meta["raw_param_domain"]
        for key in ("finished_diameter_mm", "plating_um", "barrel_length_mm", "inlet_length_mm", "pad_width_mm", "edge_margin_mm", "copper_thickness_um", "temp_c", "n_rows", "n_cols", "pitch_x_mm", "pitch_y_mm"):
            self.assertIn(key, raw_domain)
        self.assertEqual(raw_domain["plating_um"], {"min": 25.0, "max": 25.0})
        self.assertEqual(raw_domain["barrel_length_mm"], {"min": 1.6, "max": 1.6})
        self.assertEqual(raw_domain["copper_thickness_um"], {"min": 35.0, "max": 35.0})
        self.assertEqual(raw_domain["n_rows"], {"min": 1.0, "max": 3.0})
        self.assertEqual(raw_domain["n_cols"], {"min": 2.0, "max": 4.0})
        self.assertEqual(meta["applicability_domain"]["raw_param_domain"], raw_domain)
        self.assertEqual(meta["applicability_domain"]["raw_param_abs_tol"], RAW_PARAM_ABS_TOL)
        eval_test = json.loads((artifact_dir / "evaluation.json").read_text(encoding="utf-8"))
        self.assertIn("raw_param_in_domain", eval_test["test_applicability"])
        self.assertIn("raw_param_outside", eval_test["test_applicability"])
        self.assertEqual(eval_test["test_applicability"]["raw_param_domain"], raw_domain)

        # New metadata (with raw_param_domain) must reject a plating mutation.
        verify2 = self.store.get_samples(target_name=TARGET_NAME, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW", split="VERIFY2")
        self.assertEqual(len(verify2), 5)
        mutated_id = verify2[0]["sample_id"]
        self._mutate_sample_param(mutated_id, "plating_um", 18.0)
        payload = evaluate_frozen_model(self.store, "domain-raw-test", "v001", split="VERIFY2")
        self.assertFalse(payload["all_in_domain"])
        self.assertEqual(payload["n_out_of_domain"], 1)
        idx = [i for i, p in enumerate(payload["predictions"]) if p["sample_id"] == mutated_id][0]
        self.assertFalse(payload["applicability"]["in_domain"][idx])
        self.assertTrue(payload["applicability"]["feature_in_domain"][idx])
        self.assertFalse(payload["applicability"]["raw_param_in_domain"][idx])
        self.assertEqual(payload["applicability"]["raw_param_outside"][idx], ["plating_um"])
        self.assertEqual(payload["applicability"]["raw_param_domain"], raw_domain)


if __name__ == "__main__":
    unittest.main()
