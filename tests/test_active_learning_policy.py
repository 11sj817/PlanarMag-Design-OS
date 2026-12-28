"""Active-learning policy tests: held-out exclusion, zero-variance scaling, diversity, budget.

All samples and model artifacts are synthetic and live in temporary directories.
No real FEMM run is invoked and the delivered simulation database is untouched.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import numpy as np

from planarmag.experiments.active_learning import (
    BASE_COUPON,
    CANDIDATE_FAMILIES,
    _design_key,
    candidate_pool,
    collect_heldout_families,
    effective_feature_scale,
    filter_candidate_pool_by_heldout,
    select_active_batch,
    standardize_features,
)
from planarmag.experiments.features import FEATURE_NAMES, feature_vector, params_to_features
from planarmag.experiments.models import (
    _ConstantPredictor,
    applicability_domain,
    fit_predictor,
    save_predictor,
)
from planarmag.experiments.store import SimulationStore

TARGET = "geometry_factor_total"
MODEL_ID = "synthetic-al-policy-model"
VERSION = "v001"

# Feature-spanning synthetic training set: covers n_rows 1..3, staggered 0/1,
# n_vias 2..12, pitch_x/pitch_y 1.0..1.4 and px/py ratios 0.714..1.4, while
# inlet_length/pad_width stay constant (zero-variance inlet_over_width=0.75).
TRAINING_SPECS = [
    (1, 2, "rect", 1.0, 1.2, "FIT"),
    (1, 4, "rect", 1.4, 1.2, "FIT"),
    (1, 3, "rect", 1.2, 1.2, "VAL"),
    (2, 2, "rect", 1.0, 1.4, "FIT"),
    (2, 4, "rect", 1.4, 1.0, "FIT"),
    (2, 3, "rect", 1.2, 1.2, "FIT"),
    (3, 2, "rect", 1.2, 1.2, "FIT"),
    (3, 4, "rect", 1.4, 1.4, "FIT"),
    (3, 3, "rect", 1.0, 1.0, "VAL"),
    (2, 3, "staggered", 1.0, 1.0, "FIT"),
    (2, 4, "staggered", 1.4, 1.0, "FIT"),
    (2, 2, "staggered", 1.0, 1.4, "FIT"),
    (3, 2, "staggered", 1.0, 1.4, "TEST"),
    (3, 4, "staggered", 1.4, 1.4, "TEST"),
]


def _make_params(
    n_rows: int, n_cols: int, pattern: str, pitch_x_mm: float, pitch_y_mm: float
) -> dict[str, object]:
    return {
        "n_rows": n_rows,
        "n_cols": n_cols,
        "n_vias": n_rows * n_cols,
        "pattern": pattern,
        "pitch_x_mm": float(pitch_x_mm),
        "pitch_y_mm": float(pitch_y_mm),
        "finished_diameter_mm": BASE_COUPON["finished_diameter_m"] * 1e3,
        "plating_um": BASE_COUPON["plating_thickness_m"] * 1e6,
        "barrel_length_mm": BASE_COUPON["barrel_length_m"] * 1e3,
        "inlet_length_mm": BASE_COUPON["inlet_length_m"] * 1e3,
        "pad_width_mm": BASE_COUPON["pad_width_m"] * 1e3,
        "edge_margin_mm": BASE_COUPON["edge_margin_m"] * 1e3,
        "copper_thickness_um": BASE_COUPON["copper_thickness_m"] * 1e6,
        "family": f"r{n_rows}_{pattern}",
    }


def _synthetic_target(params: dict[str, object]) -> float:
    return (
        1.0
        + 0.02 * int(params["n_vias"])
        + 0.10 * (float(params["pitch_x_mm"]) - 1.0)
        + 0.05 * (float(params["pitch_y_mm"]) - 1.0)
        + (0.15 if params["pattern"] == "staggered" else 0.0)
        + 0.03 * (int(params["n_cols"]) - 2)
    )


class _SyntheticFixture:
    """Temporary store + saved synthetic model; not real FEMM data."""

    def __init__(
        self,
        tmp: str | Path,
        *,
        specs: list[tuple[int, int, str, float, float, str]] | None = None,
        constant_model: bool = False,
    ):
        self.tmp = Path(tmp)
        self.db = self.tmp / "synthetic_factory.sqlite"
        self.store = SimulationStore(self.db)
        self.model_dir = self.tmp / "artifacts" / "synthetic_model"
        self.store.upsert_run(
            {
                "run_id": "run-synthetic",
                "project_id": "synthetic-policy-test",
                "tier": "L2_FEMM_2D",
                "solver": "FEMM_CURRENT_FLOW",
                "solver_version": "synthetic",
                "physics": "synthetic test fixture, not a solver run",
                "status": "PASSED",
                "converged": 1,
                "source": "synthetic unit-test fixture; not a real FEMM run",
            }
        )
        specs = TRAINING_SPECS if specs is None else specs
        samples = []
        for i, (n_rows, n_cols, pattern, px, py, split) in enumerate(specs, start=1):
            params = _make_params(n_rows, n_cols, pattern, px, py)
            samples.append(
                {
                    "sample_id": f"synthetic-{i:03d}",
                    "run_id": "run-synthetic",
                    "tier": "L2_FEMM_2D",
                    "solver": "FEMM_CURRENT_FLOW",
                    "target_name": TARGET,
                    "target_value": _synthetic_target(params),
                    "target_unit": "1",
                    "features_json": params_to_features(params),
                    "params_json": params,
                    "group_id": params["family"],
                    "split": split,
                    "source": "synthetic unit-test fixture; not a real FEMM run",
                }
            )
        self.store.add_samples(samples)
        train_samples = [s for s in samples if s["split"] in ("FIT", "VAL")]
        if constant_model:
            model = _ConstantPredictor(1.0)
            hp = {"baseline": "synthetic constant predictor"}
        else:
            X = np.array([feature_vector(s["params_json"], FEATURE_NAMES) for s in train_samples], dtype=float)
            y = np.array([s["target_value"] for s in train_samples], dtype=float)
            model, hp = fit_predictor("bootstrap_ridge_poly2", X, y, alpha=1.0, n_bootstrap=8, seed=42)
        meta = {
            "native_std": True,
            "feature_names": FEATURE_NAMES,
            "hyperparameters": hp,
            "note": "synthetic policy-test model; not a real FEMM-trained artifact",
        }
        save_predictor(model, meta, self.model_dir)
        self.store.upsert_model(
            {
                "model_id": MODEL_ID,
                "version": VERSION,
                "target_name": TARGET,
                "model_type": "bootstrap_ridge_poly2" if not constant_model else "constant_synthetic",
                "status": "CANDIDATE",
                "metrics_json": {"note": "synthetic policy-test fixture"},
                "validation_json": {"note": "synthetic policy-test fixture"},
                "data_hash": "synthetic-policy-test",
                "artifact_dir": str(self.model_dir),
                "notes": "synthetic policy-test model; not for release",
            }
        )


class TestActiveLearningPolicy(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fx = _SyntheticFixture(self.tmp.name)
        self.raw_pool = candidate_pool(False)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _copied_store(self, name: str) -> SimulationStore:
        dst = Path(self.tmp.name) / name
        shutil.copy2(self.fx.db, dst)
        return SimulationStore(dst)

    def test_a_heldout_test_verify_verify2_families_are_excluded(self) -> None:
        info = collect_heldout_families(self.fx.store)
        self.assertIn("r3_staggered", info["families"])
        self.assertEqual(info["by_split"].get("TEST"), ["r3_staggered"])
        self.assertEqual(self.raw_pool, candidate_pool(False, store=self.fx.store))
        self.assertTrue({d["family"] for d in self.raw_pool} <= {f for f, _, _ in CANDIDATE_FAMILIES})

        # Pure filter check: r2_rect is a candidate family that is not yet held out.
        kept, counts = filter_candidate_pool_by_heldout(self.raw_pool, ["r2_rect"])
        raw_r2 = sum(1 for d in self.raw_pool if d["family"] == "r2_rect")
        self.assertGreater(raw_r2, 0)
        self.assertEqual(counts, {"r2_rect": raw_r2})
        self.assertEqual(len(kept), len(self.raw_pool) - raw_r2)
        self.assertNotIn("r2_rect", {d["family"] for d in kept})

        # Dynamic DB exclusion: assigning a candidate family to TEST / VERIFY / VERIFY2
        # must remove it from candidate_pool(store=...) and from select_active_batch.
        for split in ("TEST", "VERIFY", "VERIFY2"):
            store = self._copied_store(f"copy-{split}.sqlite")
            rows = store.get_samples(group_id="r2_rect")
            self.assertTrue(rows)
            store.update_split([r["sample_id"] for r in rows], split)

            info = collect_heldout_families(store)
            self.assertIn("r2_rect", info["families"])
            self.assertIn(split, info["by_split"])
            self.assertIn("r2_rect", info["by_split"][split])

            pool_with_store = candidate_pool(True, store=store)
            self.assertNotIn("r2_rect", {d["family"] for d in pool_with_store})
            self.assertEqual(candidate_pool(False, store=store), self.raw_pool)

            sel = select_active_batch(store, MODEL_ID, VERSION, budget=6)
            self.assertEqual(sel["status"], "OK")
            self.assertIn("r2_rect", sel["excluded_heldout_families"])
            self.assertIn("r3_staggered", sel["excluded_heldout_families"])
            self.assertEqual(sel["excluded_heldout_counts"]["r2_rect"], raw_r2)
            self.assertEqual(sel["excluded_heldout_counts"]["r3_staggered"], 0)
            self.assertEqual(sel["excluded_heldout_count"], raw_r2)
            self.assertEqual(len(sel["selected"]), 6)
            for item in sel["selected"]:
                self.assertNotEqual(item["design"]["family"], "r2_rect")
                self.assertNotIn(item["design"]["family"], sel["excluded_heldout_families"])
                self.assertTrue(item["in_domain"])

    def test_a_custom_heldout_markers_are_detected(self) -> None:
        # Custom split label containing HOLD is treated as held out.
        store = self._copied_store("copy-custom-split.sqlite")
        rows = store.get_samples(group_id="r2_rect")
        store.update_split([r["sample_id"] for r in rows], "CUSTOM_HOLDOUT")
        info = collect_heldout_families(store)
        self.assertIn("r2_rect", info["families"])
        sel = select_active_batch(store, MODEL_ID, VERSION, budget=4)
        self.assertIn("r2_rect", sel["excluded_heldout_families"])
        self.assertFalse(any(s["design"]["family"] == "r2_rect" for s in sel["selected"]))

        # Parameter flag markers and explicit extra held-out splits/families.
        with tempfile.TemporaryDirectory() as td:
            flag_store = SimulationStore(Path(td) / "flag_markers.sqlite")
            flag_store.upsert_run(
                {
                    "run_id": "run-markers",
                    "project_id": "synthetic-marker-test",
                    "tier": "L2_FEMM_2D",
                    "solver": "FEMM_CURRENT_FLOW",
                    "status": "PASSED",
                    "converged": 1,
                }
            )
            base = _make_params(2, 3, "rect", 1.2, 1.2)
            variants = [
                ("m1", "TEST", "fam_test_split", base, {}),
                ("m2", "VERIFY", "fam_verify_split", base, {}),
                ("m3", "VERIFY2", "fam_verify2_split", base, {}),
                ("m4", "CUSTOM_HOLDOUT", "fam_custom_split", base, {}),
                ("m5", "FIT", "fam_param_flag", {**base, "held_out": True}, {}),
                ("m6", "MY_EVAL", "fam_custom_exact_split", {**base, "family": "fam_custom_exact_split"}, {}),
                ("m7", "FIT", "fam_row_flag", {**base, "family": "fam_row_flag"}, {}),
                ("m8", "FIT", "fam_normal_training", {**base, "family": "fam_normal_training"}, {}),
            ]
            flag_store.add_samples(
                [
                    {
                        "sample_id": sid,
                        "run_id": "run-markers",
                        "tier": "L2_FEMM_2D",
                        "solver": "FEMM_CURRENT_FLOW",
                        "target_name": TARGET,
                        "target_value": 1.0,
                        "target_unit": "1",
                        "features_json": params_to_features(params),
                        "params_json": params,
                        "group_id": gid,
                        "split": split,
                        "source": "synthetic marker fixture; not real FEMM",
                    }
                    for sid, split, gid, params, _ in variants
                ]
            )
            # Optional row-level held-out column (future schema) is honoured when present.
            with flag_store.transaction() as con:
                con.execute("ALTER TABLE samples ADD COLUMN held_out INTEGER DEFAULT 0")
                con.execute("UPDATE samples SET held_out=1 WHERE sample_id='m7'")
            info = collect_heldout_families(flag_store)
            for fam in (
                "fam_test_split",
                "fam_verify_split",
                "fam_verify2_split",
                "fam_custom_split",
                "fam_param_flag",
                "fam_row_flag",
            ):
                self.assertIn(fam, info["families"])
            self.assertNotIn("fam_normal_training", info["families"])
            self.assertIn("PARAM_HELD_OUT_FLAG", info["by_split"])
            # Non-default exact split is only honoured when explicitly configured.
            self.assertNotIn("MY_EVAL", info["by_split"])
            info_exact = collect_heldout_families(flag_store, heldout_splits=("TEST", "VERIFY", "VERIFY2", "MY_EVAL"))
            self.assertIn("MY_EVAL", info_exact["by_split"])
            self.assertIn("fam_custom_exact_split", info_exact["families"])
            # Explicit extra held-out family is merged.
            info_extra = collect_heldout_families(flag_store, extra_heldout_families=["manual_holdout_family"])
            self.assertIn("manual_holdout_family", info_extra["families"])
            self.assertIn("manual_holdout_family", info_extra["by_split"].get("EXPLICIT", []))

    def test_b_zero_variance_feature_uses_magnitude_floor_not_one(self) -> None:
        X = np.array(
            [
                [1.0, 0.75, 0.0, 2.0],
                [2.0, 0.75, 0.0, 4.0],
                [3.0, 0.75, 0.0, 8.0],
            ],
            dtype=float,
        )
        scale = effective_feature_scale(X)
        self.assertAlmostEqual(scale[0], float(np.std(X[:, 0])), places=15)
        self.assertAlmostEqual(scale[1], 0.0375, places=15)  # 0.05 * |0.75|, not 1.0
        self.assertNotAlmostEqual(scale[1], 1.0)
        self.assertAlmostEqual(scale[2], 0.05 * 1e-6, places=15)  # zero constant feature floor
        self.assertNotAlmostEqual(scale[2], 1.0)

        names = ["varying", "const_075", "const_zero", "varying2"]
        domain = applicability_domain(X, names, X)
        for i, name in enumerate(names):
            self.assertAlmostEqual(scale[i], float(domain["feature_scale_effective"][name]), places=15)

        Xq = np.array([[2.0, 0.80, 1.0e-3, 6.0]], dtype=float)
        Xz, train_z, eff = standardize_features(X, Xq)
        self.assertEqual(eff.shape, (4,))
        self.assertAlmostEqual(float(Xz[0, 1]), 0.05 / 0.0375, places=12)
        self.assertGreater(float(Xz[0, 1]), 1.0)  # would have been 0.05 with the old std=1.0 fallback
        self.assertAlmostEqual(float(Xz[0, 2]), 1.0e-3 / (0.05 * 1e-6), places=6)
        self.assertEqual(train_z.shape, X.shape)

        # Integration: inlet_over_width is constant 0.75 in the synthetic training set.
        sel = select_active_batch(self.fx.store, MODEL_ID, VERSION, budget=4)
        self.assertEqual(sel["standardization"]["method"], "training_std_with_magnitude_floor")
        self.assertEqual(sel["standardization"]["relative_floor"], 0.05)
        eff_map = sel["standardization"]["effective_scale"]
        self.assertAlmostEqual(eff_map["inlet_over_width"], 0.0375, places=12)
        self.assertNotAlmostEqual(eff_map["inlet_over_width"], 1.0)

    def test_c_selected_points_in_domain_unique_not_heldout_and_diverse(self) -> None:
        sel = select_active_batch(self.fx.store, MODEL_ID, VERSION, budget=6)
        self.assertEqual(sel["status"], "OK")
        self.assertEqual(len(sel["selected"]), 6)
        self.assertIn("r3_staggered", sel["excluded_heldout_families"])
        existing = {
            _design_key(r["params"])
            for r in self.fx.store.get_samples(target_name=TARGET, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW")
        }
        keys = []
        for item in sel["selected"]:
            self.assertTrue(item["in_domain"])
            self.assertLessEqual(item["outside_z"], 0.5 + 1e-12)
            self.assertNotIn(item["design"]["family"], sel["excluded_heldout_families"])
            self.assertNotEqual(item["design"]["family"], "r3_staggered")
            key = _design_key(item["design"])
            self.assertNotIn(key, existing)
            keys.append(key)
        self.assertEqual(len(keys), len(set(keys)))

        families = {s["design"]["family"] for s in sel["selected"]}
        pitches_x = {round(float(s["design"]["pitch_x_mm"]), 4) for s in sel["selected"]}
        self.assertGreaterEqual(len(families), 2)
        self.assertGreaterEqual(len(pitches_x), 2)
        strata = [
            (s["design"]["family"], round(float(s["design"]["pitch_x_mm"]), 4)) for s in sel["selected"]
        ]
        self.assertEqual(len(strata), len(set(strata)))  # 6 <= 4 families * 3 pitch_x strata
        self.assertGreaterEqual(sel["family_coverage"]["unique_pitch_xy_count"], 2)
        self.assertGreaterEqual(sel["family_coverage"]["selected_family_count"], 2)
        self.assertEqual(sel["family_coverage"]["n_selected"], 6)
        self.assertEqual(sel["selected_by_family"], sel["family_coverage"]["selected_by_family"])
        self.assertEqual(sum(sel["selected_by_pitch_x_mm"].values()), 6)
        self.assertEqual(
            sel["selection_reasons"],
            dict(Counter(s["selection_reason"] for s in sel["selected"])),
        )
        allowed_reasons = {
            "HIGH_UNCERTAINTY",
            "LOW_PREDICTED_LOSS",
            f"BALANCED_LCB_BETA_{sel['beta']}",
        }
        for reason in sel["selection_reasons"]:
            self.assertTrue(reason in allowed_reasons or reason.startswith("FALLBACK"))
        # Preserve the three acquisition reasons for a budget of 6.
        self.assertIn("HIGH_UNCERTAINTY", sel["selection_reasons"])
        self.assertIn("LOW_PREDICTED_LOSS", sel["selection_reasons"])
        self.assertIn(f"BALANCED_LCB_BETA_{sel['beta']}", sel["selection_reasons"])

        # Even after holding out r2_rect, picks stay in-domain, exclude r2_rect and
        # spread across the remaining families and pitches.
        store2 = self._copied_store("copy-diversity-heldout.sqlite")
        rows = store2.get_samples(group_id="r2_rect")
        store2.update_split([r["sample_id"] for r in rows], "VERIFY")
        sel2 = select_active_batch(store2, MODEL_ID, VERSION, budget=6)
        self.assertEqual(len(sel2["selected"]), 6)
        fams2 = {s["design"]["family"] for s in sel2["selected"]}
        self.assertNotIn("r2_rect", fams2)
        self.assertGreaterEqual(len(fams2), 2)
        self.assertGreaterEqual(
            len({round(float(s["design"]["pitch_x_mm"]), 4) for s in sel2["selected"]}), 2
        )
        self.assertTrue(all(s["in_domain"] for s in sel2["selected"]))

    def test_d_budget_smaller_and_larger_than_candidate_count(self) -> None:
        sel0 = select_active_batch(self.fx.store, MODEL_ID, VERSION, budget=0)
        self.assertEqual(sel0["selected"], [])
        self.assertEqual(sel0["selected_count"], 0)
        self.assertEqual(sel0["selection_reasons"], {})
        self.assertEqual(sel0["status"], "ZERO_BUDGET")

        for b in (1, 2, 3, 4, 6):
            sel = select_active_batch(self.fx.store, MODEL_ID, VERSION, budget=b)
            self.assertEqual(sel["status"], "OK")
            self.assertEqual(len(sel["selected"]), b)
            self.assertEqual(sel["shortfall"], 0)
            self.assertFalse(sel["budget_truncated"])
            keys = [_design_key(s["design"]) for s in sel["selected"]]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertTrue(all(s["in_domain"] for s in sel["selected"]))

        base = select_active_batch(self.fx.store, MODEL_ID, VERSION, budget=1)
        eligible = base["eligible_in_domain"]
        self.assertGreater(eligible, 6)
        huge_budget = eligible + 50
        sel_big = select_active_batch(self.fx.store, MODEL_ID, VERSION, budget=huge_budget)
        self.assertEqual(sel_big["eligible_in_domain"], eligible)
        self.assertEqual(len(sel_big["selected"]), eligible)
        self.assertEqual(sel_big["shortfall"], huge_budget - eligible)
        self.assertTrue(sel_big["budget_truncated"])
        huge_keys = [_design_key(s["design"]) for s in sel_big["selected"]]
        self.assertEqual(len(huge_keys), len(set(huge_keys)))
        self.assertTrue(all(s["in_domain"] for s in sel_big["selected"]))

        with self.assertRaises(ValueError):
            select_active_batch(self.fx.store, MODEL_ID, VERSION, budget=-1)

    def test_no_in_domain_candidates_and_empty_pool_are_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx = _SyntheticFixture(
                td,
                specs=[(2, 3, "rect", 1.2, 1.2, "FIT")],
                constant_model=True,
            )
            sel = select_active_batch(fx.store, MODEL_ID, VERSION, budget=6)
            self.assertEqual(sel["selected"], [])
            self.assertEqual(sel["status"], "NO_IN_DOMAIN_CANDIDATES")
            self.assertEqual(sel["eligible_in_domain"], 0)
            self.assertGreater(sel["excluded_out_of_domain"], 0)
            self.assertEqual(sel["selected_count"], 0)
            self.assertEqual(sel["selection_reasons"], {})
            self.assertIn("warning", sel)
            # No out-of-domain fallback selection happened.
            self.assertFalse(any(s.get("in_domain") for s in sel["selected"]))

        # Excluding every candidate family leaves an empty pool, not an exception or fallback.
        sel_empty = select_active_batch(
            self.fx.store,
            MODEL_ID,
            VERSION,
            budget=3,
            extra_heldout_families=[fam for fam, _, _ in CANDIDATE_FAMILIES],
        )
        self.assertEqual(sel_empty["selected"], [])
        self.assertEqual(sel_empty["status"], "NO_CANDIDATES")
        self.assertEqual(sel_empty["pool_size"], 0)
        self.assertEqual(sel_empty["eligible_in_domain"], 0)
        self.assertGreater(sel_empty["excluded_heldout_count"], 0)


if __name__ == "__main__":
    unittest.main()
