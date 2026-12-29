"""Offline read-only / synthetic-fixture tests for the V0.1.8 coupled N=20 layout candidate.

No FEMM/AEDT call, no network, no DB write, no v003 change.  Covers:
  * source SHA-256 (canonical LF pinned digest + raw bytes) unchanged and recorded;
  * strict source validation (identities, factorial structure, tamper/missing/invalid cases);
  * design-only transparent features, no target leakage, strict LOOCV/LOFO fold definitions;
  * fold-wise refit equivalence, target-perturbation leakage probe, metric recomputation;
  * delivered artifact consistency, JSON coefficients (no pickle/joblib), OOD fallback probes;
  * status/limitations, no absolute paths, CLI determinism, DB/v003 untouched.
"""

from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import importlib.util
import io
import json
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

_MOD_NAME = "pmdos_train_coupled_layout_candidate_v018"
_SPEC = importlib.util.spec_from_file_location(
    _MOD_NAME, ROOT / "scripts" / "train_coupled_layout_candidate_v018.py"
)
assert _SPEC is not None and _SPEC.loader is not None
v018 = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = v018
_SPEC.loader.exec_module(v018)

SOURCE = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_full" / "n20_coupled_full_summary.json"
TEMP_V017 = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_temperature_v017.json"
ART_DIR = ROOT / "artifacts" / "models" / "coupled-layout-research-v018"
META_PATH = ART_DIR / "metadata.json"
EVAL_PATH = ART_DIR / "evaluation.json"
MODEL_PATH = ART_DIR / "model.json"
CSV_PATH = ART_DIR / "loocv_predictions.csv"
MANIFEST_PATH = ART_DIR / "artifact_manifest.json"
DOC_PATH = ROOT / "docs" / "research" / "coupled_layout_candidate_v018.md"
MAIN_DB = ROOT / "databases" / "simulation_factory.sqlite"
V003_DIR = ROOT / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v003"

N_VIAS = 20
R_SHEET_IDEAL = 1.724e-08 * 3.0e-3 / (6.5e-3 * 35.0e-6)
R_B_SINGLE = 1.724e-08 * 1.6e-3 / (math.pi * 25.0e-6 * (0.3e-3 + 25.0e-6))
R_BARREL_IDEAL = R_B_SINGLE / N_VIAS
R_TOTAL_IDEAL = R_SHEET_IDEAL + R_BARREL_IDEAL

COMMON_FIXED = {
    "finished_diameter_mm": 0.3,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 6.5,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
    "total_current_a": 1.0,
    "n_vias": N_VIAS,
}


# ---------------------------------------------------------------------------
# Synthetic fixture builders (offline; identity-consistent)
# ---------------------------------------------------------------------------


def _synthetic_design(rows: int, cols: int, pattern: str, pitch: float) -> dict:
    design = {
        "n_rows": rows,
        "n_cols": cols,
        "n_vias": rows * cols,
        "pattern": pattern,
        "pitch_x_mm": pitch,
        "pitch_y_mm": pitch,
    }
    design.update(COMMON_FIXED)
    return design


def _synthetic_coupled(index: int, design: dict) -> dict:
    stag = 1.0 if design["pattern"] == "staggered" else 0.0
    ratio = design["n_cols"] / design["n_rows"]
    pitch = design["pitch_x_mm"]
    noise = 0.0015 * math.sin(1.7 * index + 0.4) + 0.0008 * math.cos(2.3 * index)
    k_guess = 1.10 + 0.035 * stag + 0.06 * (ratio - 1.0) + 0.030 * pitch + noise
    s_guess = 1.05 + 0.020 * stag + 0.10 * (ratio - 1.0) + 0.120 * pitch + 0.7 * noise
    b = math.sqrt(max(0.0, 2.0 * (s_guess - 1.0)))
    weights = [(1.0 + b * math.cos(2.0 * math.pi * k / N_VIAS)) / N_VIAS for k in range(N_VIAS)]
    total = sum(weights)
    currents = [w / total for w in weights]
    sum_i2 = sum(x * x for x in currents)
    sharing = N_VIAS * sum_i2
    p_barrel = R_B_SINGLE * sum_i2
    p_sheet = R_SHEET_IDEAL * (1.03 + 0.02 * stag + 0.03 * (ratio - 1.0) + 0.035 * pitch + 0.5 * noise)
    p_total = p_sheet + p_barrel
    mean_i = sum(currents) / N_VIAS
    return {
        "n_vias": float(N_VIAS),
        "i_total_a": 1.0,
        "sum_via_current_a": sum(currents),
        "via_current_mean_a": mean_i,
        "via_current_min_a": min(currents),
        "via_current_max_a": max(currents),
        "via_current_std_a": float(np.std(currents)),
        "via_current_max_over_mean": max(currents) / mean_i,
        "via_current_min_over_mean": min(currents) / mean_i,
        "sharing_factor": sharing,
        "p_sheet_w": p_sheet,
        "p_barrel_w": p_barrel,
        "p_total_w": p_total,
        "r_sheet_eff_ohm": p_sheet,
        "r_barrel_eff_ohm": p_barrel,
        "r_total_eff_ohm": p_total,
        "r_sheet_ideal_ohm": R_SHEET_IDEAL,
        "r_barrel_ideal_ohm": R_BARREL_IDEAL,
        "r_total_ideal_ohm": R_TOTAL_IDEAL,
        "geometry_factor_sheet": p_sheet / R_SHEET_IDEAL,
        "geometry_factor_total": p_total / R_TOTAL_IDEAL,
        "single_via_r_dc_ohm": R_B_SINGLE,
        "via_barrel_area_m2": 2.5525440310417068e-08,
        "via_current_density_max_a_per_m2": 1.0,
        "via_current_density_mean_a_per_m2": 1.0,
        "via_currents_a": currents,
        "via_electrode_potentials_v": [R_B_SINGLE * x for x in currents],
        "v_in_v": p_total,
        "_k_guess": k_guess,
    }


def _synthetic_data() -> dict:
    layouts = []
    for idx, cid in enumerate(sorted(v018.EXPECTED_COUPON_IDS)):
        rows, cols, pattern, pitch = v018.EXPECTED_DESIGN_BY_ID[cid]
        design = _synthetic_design(rows, cols, pattern, pitch)
        coupled = _synthetic_coupled(idx, design)
        coupled.pop("_k_guess", None)
        layouts.append(
            {
                "label": cid,
                "coupon_id": cid,
                "fixed0v_rank": idx + 1,
                "status": "VERIFIED",
                "verified": True,
                "failed_checks": [],
                "tier": "L2_FEMM_2D",
                "design": design,
                "coupled": coupled,
            }
        )
    return {
        "schema": v018.SOURCE_SCHEMA,
        "status": "VERIFIED",
        "verified": True,
        "complete": True,
        "tier": "L2_FEMM_2D",
        "scope": "synthetic test fixture, not solver data",
        "timestamp_utc": "2026-01-01T00:00:00+00:00",
        "benchmark": "BENCHMARK-001",
        "common_parameters": dict(COMMON_FIXED, mesh_size_mm=0.15, arc_max_deg=12.0),
        "layouts": layouts,
    }


def _write_json_text(path: Path, obj: dict, *, crlf: bool = False) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=1)
    if crlf:
        text = text.replace("\n", "\r\n")
    path.write_bytes(text.encode("utf-8"))


def _canonical_sha(data: dict) -> str:
    text = json.dumps(data, ensure_ascii=False, indent=1).replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _expand_local(Z: np.ndarray, kind: str) -> np.ndarray:
    if kind == "linear":
        return Z
    cols = [Z[:, i] for i in range(Z.shape[1])]
    for i in range(Z.shape[1]):
        for j in range(i + 1, Z.shape[1]):
            cols.append(Z[:, i] * Z[:, j])
    if kind == "poly2":
        for i in range(Z.shape[1]):
            cols.append(Z[:, i] ** 2)
    return np.column_stack(cols)


def _assert_metrics_match(tc: unittest.TestCase, stored: dict, y_true, y_pred, places: int = 12, msg: str = "") -> None:
    m = v018.regression_metrics(np.asarray(y_true, dtype=float), np.asarray(y_pred, dtype=float))
    tc.assertEqual(stored["n"], int(m["n"]), msg + " n")
    for key in ("mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct", "mean_error_bias"):
        tc.assertAlmostEqual(stored[key], float(m[key]), places=places, msg=f"{msg} {key}")


# ---------------------------------------------------------------------------
# Source hash / validation
# ---------------------------------------------------------------------------


class TestSourceHashAndValidation(unittest.TestCase):
    def test_source_hash_and_reference_digest_unchanged(self):
        raw = SOURCE.read_bytes()
        canonical = v018._canonical_text_bytes(raw)
        sha = hashlib.sha256(canonical).hexdigest()
        self.assertEqual(sha, v018.EXPECTED_SOURCE_SHA256_CANONICAL_LF)
        self.assertEqual(sha, "88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc")
        meta = _load_json(META_PATH)
        evaluation = _load_json(EVAL_PATH)
        self.assertEqual(meta["source"]["sha256_canonical_lf"], sha)
        self.assertEqual(evaluation["source"]["sha256_canonical_lf"], sha)
        self.assertEqual(meta["source"]["sha256_raw_bytes"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(meta["source"]["bytes_raw"], len(raw))
        self.assertEqual(meta["source"]["bytes_canonical_lf"], len(canonical))
        self.assertTrue(meta["source"]["sha256_matches_expected"])
        self.assertTrue(meta["source"]["matches_pinned_default"])
        self.assertEqual(meta["source"]["path"], v018.SOURCE_REL_PATH)
        if TEMP_V017.exists():
            temp = _load_json(TEMP_V017)
            self.assertEqual(temp["source"]["sha256"], sha)
            self.assertEqual(temp["source"]["bytes"], len(canonical))

    def test_real_source_loads_and_all_checks_pass(self):
        data, smeta = v018.load_source_summary(SOURCE)
        self.assertEqual(smeta["sha256_canonical_lf"], v018.EXPECTED_SOURCE_SHA256_CANONICAL_LF)
        self.assertTrue(smeta["sha256_matches_expected"])
        self.assertTrue(smeta["matches_pinned_default"])
        self.assertTrue(smeta["read_only"])
        validation = smeta["source_validation"]
        self.assertTrue(validation["all_checks_passed"])
        self.assertTrue(all(validation["checks"].values()))
        self.assertEqual(validation["n_layouts"], 12)
        self.assertEqual(validation["n_families"], 4)
        self.assertEqual(validation["family_counts"], {"r4_rect": 3, "r4_staggered": 3, "r5_rect": 3, "r5_staggered": 3})
        self.assertLess(validation["max_rel_residuals"]["sharing_factor_vs_currents"], 1e-9)
        rows = v018.extract_layout_rows(data)
        self.assertEqual(len(rows), 12)
        self.assertEqual([r["coupon_id"] for r in rows], sorted(v018.EXPECTED_COUPON_IDS))
        self.assertEqual(
            sorted({r["family"] for r in rows}),
            ["r4_rect", "r4_staggered", "r5_rect", "r5_staggered"],
        )

    def test_synthetic_fixture_validates_and_canonicalizes_crlf(self):
        data = _synthetic_data()
        report = v018.validate_source_summary(data)
        self.assertTrue(report["all_checks_passed"])
        self.assertLess(report["max_rel_residuals"]["sharing_factor_vs_currents"], 1e-12)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lf = root / "lf.json"
            crlf = root / "crlf.json"
            _write_json_text(lf, data, crlf=False)
            _write_json_text(crlf, data, crlf=True)
            self.assertNotEqual(lf.read_bytes(), crlf.read_bytes())
            lf_sha = hashlib.sha256(lf.read_bytes()).hexdigest()
            crlf_canonical_sha = hashlib.sha256(v018._canonical_text_bytes(crlf.read_bytes())).hexdigest()
            self.assertEqual(lf_sha, crlf_canonical_sha)
            loaded_lf, meta_lf = v018.load_source_summary(lf, lf_sha)
            loaded_crlf, meta_crlf = v018.load_source_summary(crlf, lf_sha)
            self.assertEqual(meta_lf["sha256_canonical_lf"], meta_crlf["sha256_canonical_lf"])
            self.assertNotEqual(meta_lf["sha256_raw_bytes"], meta_crlf["sha256_raw_bytes"])
            self.assertEqual(len(loaded_lf["layouts"]), len(loaded_crlf["layouts"]))
            self.assertEqual(meta_lf["path"], "lf.json")

    def test_source_tamper_missing_and_invalid_cases_raise(self):
        with self.assertRaises(v018.SourceDataError) as cm:
            v018.load_source_summary(SOURCE, "0" * 64)
        self.assertIn("SHA-256 mismatch", str(cm.exception))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with self.assertRaises(v018.SourceDataError) as cm:
                v018.load_source_summary(root / "missing.json", None)
            self.assertIn("not found", str(cm.exception))
            with self.assertRaises(v018.SourceDataError) as cm:
                v018.load_source_summary(root, None)
            self.assertIn("not a file", str(cm.exception))
            bad_json = root / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(v018.SourceDataError) as cm:
                v018.load_source_summary(bad_json, None)
            self.assertIn("invalid JSON", str(cm.exception))
            nan_json = root / "nan.json"
            nan_json.write_text('{"x": NaN}', encoding="utf-8")
            with self.assertRaises(v018.SourceDataError) as cm:
                v018.load_source_summary(nan_json, None)
            self.assertIn("invalid JSON", str(cm.exception))
            # non-UTF8
            bin_file = root / "bin.json"
            bin_file.write_bytes(b"\xff\xfe\x00")
            with self.assertRaises(v018.SourceDataError) as cm:
                v018.load_source_summary(bin_file, None)
            self.assertIn("UTF-8", str(cm.exception))

    def test_structural_validation_rejects_tampering(self):
        base = _synthetic_data()
        modes = {}

        def mutate(name, fn):
            data = copy.deepcopy(base)
            fn(data)
            modes[name] = data

        mutate("status", lambda d: d.__setitem__("status", "UNVERIFIED"))
        mutate("complete", lambda d: d.__setitem__("complete", False))
        mutate("schema", lambda d: d.__setitem__("schema", "other"))
        mutate("layout_count", lambda d: d["layouts"].pop())
        mutate("layout_unverified", lambda d: d["layouts"][0].__setitem__("verified", False))
        mutate("missing_coupled", lambda d: d["layouts"][0]["coupled"].pop("p_barrel_w"))
        mutate("missing_design", lambda d: d["layouts"][0]["design"].pop("pitch_x_mm"))
        mutate("nan_value", lambda d: d["layouts"][0]["coupled"].__setitem__("p_total_w", float("nan")))
        mutate("negative_current", lambda d: d["layouts"][0]["coupled"].__setitem__("via_currents_a", [-0.1] + d["layouts"][0]["coupled"]["via_currents_a"][1:]))
        mutate("wrong_current_len", lambda d: d["layouts"][0]["coupled"].__setitem__("via_currents_a", [0.05] * 19))
        mutate("identity_break", lambda d: d["layouts"][0]["coupled"].__setitem__("sharing_factor", 1.9))
        mutate("non_square_pitch", lambda d: d["layouts"][0]["design"].__setitem__("pitch_y_mm", 1.3))
        mutate("varying_barrel", lambda d: d["layouts"][0]["design"].__setitem__("barrel_length_mm", 2.0))
        mutate("wrong_coupon_design", lambda d: d["layouts"][0].__setitem__("coupon_id", sorted(v018.EXPECTED_COUPON_IDS)[1]))
        mutate("duplicate_coupon", lambda d: d["layouts"][1].__setitem__("coupon_id", d["layouts"][0]["coupon_id"]))
        mutate("n_vias_25", lambda d: (d["layouts"][0]["design"].__setitem__("n_vias", 25), d["common_parameters"].__setitem__("n_vias", 25)))
        mutate("varying_ideal", lambda d: d["layouts"][0]["coupled"].__setitem__("r_total_ideal_ohm", 0.0003))

        for name, data in modes.items():
            with self.subTest(name=name):
                with self.assertRaises(v018.SourceDataError):
                    v018.validate_source_summary(data)


# ---------------------------------------------------------------------------
# Features, folds, refit and leakage
# ---------------------------------------------------------------------------


class TestFeaturesFoldsAndLeakage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.smeta = v018.load_source_summary(SOURCE)
        cls.rows = v018.extract_layout_rows(cls.data)
        cls.syn_rows = v018.extract_layout_rows(_synthetic_data())

    def test_features_are_design_only_and_documented(self):
        meta = _load_json(META_PATH)
        self.assertEqual(meta["features"]["model_feature_names"], v018.FEATURE_NAMES)
        self.assertEqual(v018.FEATURE_NAMES, ["pattern_staggered", "col_row_ratio", "pitch_mm"])
        for target in v018.TARGETS:
            self.assertNotIn(target, v018.FEATURE_NAMES)
        for name in v018.FEATURE_NAMES:
            self.assertIn(name, meta["features"]["definitions"])
        excluded = " ".join(meta["features"]["descriptive_only_not_in_model"])
        for token in ("sharing_factor", "K_geom", "via currents", "p_sheet"):
            self.assertIn(token, excluded)
        # Feature extraction depends only on design fields; target values are irrelevant.
        design = dict(self.rows[0]["design"])
        f1 = v018.design_feature_vector(design)
        design2 = dict(design)
        f2 = v018.design_feature_vector(design2)
        self.assertEqual(f1, f2)
        changed_targets = copy.deepcopy(self.rows[0])
        for t in changed_targets["targets"]:
            changed_targets["targets"][t] *= 5.0
        self.assertEqual(v018.design_feature_vector(changed_targets["design"]), f1)
        with self.assertRaises(ValueError):
            v018.design_feature_vector({**design, "pattern": "hex"})
        with self.assertRaises(ValueError):
            v018.design_feature_vector({k: v for k, v in design.items() if k != "pitch_x_mm"})
        with self.assertRaises(ValueError):
            v018.design_feature_vector({**design, "n_rows": 0})

    def test_known_feature_values(self):
        d1 = self.rows[0]["design"]
        self.assertEqual(d1["n_rows"], 4)
        self.assertEqual(v018.design_feature_vector(d1)[1], 1.25)
        lookup = {r["coupon_id"]: r for r in self.rows}
        self.assertEqual(
            v018.design_feature_vector(lookup["layout20-r5c4-rect-p1.2"]["design"]),
            [0.0, 0.8, 1.2],
        )
        self.assertEqual(
            v018.design_feature_vector(lookup["layout20-r4c5-staggered-p1.4"]["design"]),
            [1.0, 1.25, 1.4],
        )
        X = np.array([r["features"] for r in self.rows])
        self.assertEqual(X.shape, (12, 3))
        for j in range(3):
            self.assertGreater(len(set(X[:, j].tolist())), 1)

    def test_loocv_fold_definitions_strict(self):
        folds = v018.fold_definitions(self.rows, "loocv")
        self.assertEqual(len(folds), 12)
        all_ids = {r["coupon_id"] for r in self.rows}
        seen = []
        for k, fold in enumerate(folds, start=1):
            self.assertEqual(fold["fold"], k)
            self.assertEqual(fold["scheme"], "loocv")
            self.assertEqual(len(fold["held_out_ids"]), 1)
            self.assertEqual(len(fold["train_ids"]), 11)
            self.assertFalse(set(fold["held_out_ids"]) & set(fold["train_ids"]))
            self.assertEqual(set(fold["train_ids"]) | set(fold["held_out_ids"]), all_ids)
            self.assertEqual(fold["held_out_group"], fold["held_out_ids"][0])
            seen.extend(fold["held_out_ids"])
        self.assertEqual(sorted(seen), sorted(all_ids))
        self.assertEqual(len(set(seen)), 12)

    def test_lofo_fold_definitions_strict(self):
        folds = v018.fold_definitions(self.rows, "lofo")
        self.assertEqual(len(folds), 4)
        all_ids = {r["coupon_id"] for r in self.rows}
        rows_by_id = {r["coupon_id"]: r for r in self.rows}
        held_families = []
        for k, fold in enumerate(folds, start=1):
            self.assertEqual(fold["fold"], k)
            self.assertEqual(fold["scheme"], "lofo")
            fam = fold["held_out_group"]
            held_families.append(fam)
            held = fold["held_out_ids"]
            self.assertEqual(len(held), 3)
            self.assertTrue(all(rows_by_id[cid]["family"] == fam for cid in held))
            self.assertEqual(len(fold["train_ids"]), 9)
            self.assertFalse(set(held) & set(fold["train_ids"]))
            self.assertTrue(all(rows_by_id[cid]["family"] != fam for cid in fold["train_ids"]))
            self.assertEqual(set(held) | set(fold["train_ids"]), all_ids)
        self.assertEqual(sorted(held_families), ["r4_rect", "r4_staggered", "r5_rect", "r5_staggered"])
        with self.assertRaises(ValueError):
            v018.fold_definitions(self.rows, "bad-scheme")

    def test_fold_predictions_match_independent_refit(self):
        rows = self.syn_rows
        by_id = {r["coupon_id"]: r for r in rows}
        specs = {s["name"]: s for s in v018.MODEL_SPECS}
        for scheme in ("loocv", "lofo"):
            for spec_name in ("ols_linear_3factor", "ridge_linear_3factor_alpha1", "ridge_interactions_alpha1", "ridge_poly2_alpha1"):
                spec = specs[spec_name]
                target = "geometry_factor_total"
                preds = v018.run_scheme(rows, target, spec, scheme)
                fold = v018.fold_definitions(rows, scheme)[0]
                train = [by_id[cid] for cid in fold["train_ids"]]
                test_ids = fold["held_out_ids"]
                Xtr = np.array([r["features"] for r in train], dtype=float)
                ytr = np.array([r["targets"][target] for r in train], dtype=float)
                Xte = np.array([by_id[cid]["features"] for cid in test_ids], dtype=float)
                mean = Xtr.mean(axis=0)
                scale = Xtr.std(axis=0)
                Ztr = (Xtr - mean) / scale
                Zte = (Xte - mean) / scale
                kind = spec["kind"]
                Ptr = _expand_local(Ztr, kind)
                Pte = _expand_local(Zte, kind)
                if kind != "linear":
                    pmean = Ptr.mean(axis=0)
                    pscale = Ptr.std(axis=0)
                    Ptr = (Ptr - pmean) / pscale
                    Pte = (Pte - pmean) / pscale
                ymean = ytr.mean()
                if spec["alpha"] and spec["alpha"] > 0:
                    w = np.linalg.solve(Ptr.T @ Ptr + spec["alpha"] * np.eye(Ptr.shape[1]), Ptr.T @ (ytr - ymean))
                else:
                    w, *_ = np.linalg.lstsq(Ptr, ytr - ymean, rcond=None)
                expected = ymean + Pte @ w
                for cid, exp in zip(test_ids, expected):
                    self.assertAlmostEqual(preds[[r["coupon_id"] for r in rows].index(cid)], float(exp), places=12)

    def test_target_perturbation_does_not_change_held_out_predictions(self):
        base_rows = copy.deepcopy(self.syn_rows)
        specs = v018.MODEL_SPECS
        # LOOCV: mutate every target of one held-out layout only.
        i_mut = 3
        mut_rows = copy.deepcopy(base_rows)
        for t in v018.TARGETS:
            mut_rows[i_mut]["targets"][t] *= 1.7
        for scheme in ("loocv", "lofo"):
            if scheme == "loocv":
                target_idx = [i_mut]
                rows_b, rows_m = base_rows, mut_rows
            else:
                fam = "r5_staggered"
                target_idx = [i for i, r in enumerate(base_rows) if r["family"] == fam]
                rows_m = copy.deepcopy(base_rows)
                for i in target_idx:
                    for t in v018.TARGETS:
                        rows_m[i]["targets"][t] *= 1.7
                rows_b = base_rows
            self.assertGreaterEqual(len(target_idx), 1)
            for spec in specs:
                for target in v018.TARGETS:
                    p_base = v018.run_scheme(rows_b, target, spec, scheme)
                    p_mut = v018.run_scheme(rows_m, target, spec, scheme)
                    for idx in target_idx:
                        self.assertAlmostEqual(
                            p_base[idx],
                            p_mut[idx],
                            places=12,
                            msg=f"leakage risk: {scheme}/{spec['name']}/{target}/idx{idx}",
                        )


# ---------------------------------------------------------------------------
# Evaluation / metrics
# ---------------------------------------------------------------------------


class TestEvaluationMetrics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.smeta = v018.load_source_summary(SOURCE)
        cls.rows = v018.extract_layout_rows(cls.data)
        cls.eval = _load_json(EVAL_PATH)
        cls.meta = _load_json(META_PATH)

    def _assert_eval_recomputes(self, evaluation: dict) -> None:
        order = evaluation["sample_order"]
        families = evaluation["families_by_sample"]
        self.assertEqual(len(order), 12)
        self.assertEqual(len(v018.TARGETS), 4)
        for scheme in ("loocv", "lofo"):
            block = evaluation["results"][scheme]
            self.assertEqual(len(block["fold_definitions"]), 12 if scheme == "loocv" else 4)
            for target in v018.TARGETS:
                tb = block["targets"][target]
                actual = np.asarray(tb["actual"], dtype=float)
                self.assertEqual(len(actual), 12)
                self.assertEqual(set(tb["models"]), set(v018.MODEL_NAMES))
                for model_name, entry in tb["models"].items():
                    ho = entry["held_out"]
                    pred = np.asarray(ho["predicted"], dtype=float)
                    self.assertEqual(len(pred), 12)
                    _assert_metrics_match(self, entry["metrics"], actual, pred, msg=f"{scheme}/{target}/{model_name}")
                    err = pred - actual
                    np.testing.assert_allclose(ho["abs_error"], np.abs(err), rtol=0, atol=1e-14)
                    np.testing.assert_allclose(ho["signed_error"], err, rtol=0, atol=1e-14)
                    np.testing.assert_allclose(ho["rel_error_pct"], np.abs(err) / np.abs(actual) * 100.0, rtol=1e-12, atol=1e-12)
                    if scheme == "lofo":
                        self.assertEqual(set(entry["per_family"]), {"r4_rect", "r4_staggered", "r5_rect", "r5_staggered"})
                        for fam, fam_block in entry["per_family"].items():
                            idx = [i for i, f in enumerate(families) if f == fam]
                            self.assertEqual(fam_block["n"], 3)
                            _assert_metrics_match(
                                self,
                                fam_block["metrics"],
                                actual[idx],
                                pred[idx],
                                msg=f"lofo/{target}/{model_name}/{fam}",
                            )
                    else:
                        self.assertNotIn("per_family", entry)
                    physics_mape = tb["models"]["physics_ideal_baseline"]["metrics"]["mape_pct"]
                    self.assertEqual(entry["vs_physics_baseline"]["beats_physics_mape"], entry["metrics"]["mape_pct"] < physics_mape)
                # comparisons consistency
                comp = evaluation["comparisons"][target][scheme]
                rec = tb["models"][evaluation["recommended_model"]]["metrics"]
                phys = tb["models"]["physics_ideal_baseline"]["metrics"]
                mean_m = tb["models"]["training_mean_baseline"]["metrics"]
                self.assertAlmostEqual(comp["recommended_mape_pct"], rec["mape_pct"], places=12)
                self.assertAlmostEqual(comp["physics_baseline_mape_pct"], phys["mape_pct"], places=12)
                self.assertAlmostEqual(comp["mean_baseline_mape_pct"], mean_m["mape_pct"], places=12)
                self.assertAlmostEqual(
                    comp["mape_reduction_pct_vs_physics"],
                    (phys["mape_pct"] - rec["mape_pct"]) / phys["mape_pct"] * 100.0,
                    places=10,
                )
                self.assertAlmostEqual(
                    comp["mape_reduction_pct_vs_mean"],
                    (mean_m["mape_pct"] - rec["mape_pct"]) / mean_m["mape_pct"] * 100.0,
                    places=10,
                )

    def test_synthetic_metrics_recompute(self):
        syn_data = _synthetic_data()
        syn_meta = {
            "path": "synthetic_fixture.json",
            "sha256_canonical_lf": _canonical_sha(syn_data),
            "expected_sha256_canonical_lf": _canonical_sha(syn_data),
            "sha256_matches_expected": True,
            "bytes_canonical_lf": len(json.dumps(syn_data, indent=1).encode("utf-8")),
            "read_only": True,
        }
        syn_rows = v018.extract_layout_rows(syn_data)
        evaluation = v018.build_evaluation(syn_rows, syn_meta)
        self.assertEqual(evaluation["schema"], v018.SCHEMA + "_evaluation")
        self.assertEqual(evaluation["status"], v018.STATUS)
        self.assertEqual(evaluation["hardware_status"], "NOT_RELEASED")
        self._assert_eval_recomputes(evaluation)
        self.assertEqual(len(evaluation["model_definitions"]), 7)
        self.assertEqual(evaluation["recommended_model"], v018.RECOMMENDED_MODEL_NAME)
        self.assertLess(evaluation["comparisons"]["geometry_factor_total"]["loocv"]["recommended_mape_pct"], evaluation["comparisons"]["geometry_factor_total"]["loocv"]["mean_baseline_mape_pct"])

    def test_delivered_metrics_recompute(self):
        self._assert_eval_recomputes(self.eval)

    def test_delivered_evaluation_matches_fresh_rebuild(self):
        fresh = v018.build_evaluation(self.rows, self.smeta)
        self.assertEqual(fresh, self.eval)

    def test_delivered_performance_characteristics(self):
        ev = self.eval
        comp = ev["comparisons"]
        for target in ("geometry_factor_total", "sharing_factor"):
            for scheme in ("loocv", "lofo"):
                c = comp[target][scheme]
                self.assertLess(c["recommended_mape_pct"], c["physics_baseline_mape_pct"])
                self.assertLess(c["recommended_mape_pct"], c["mean_baseline_mape_pct"])
                self.assertGreater(c["recommended_r2"], 0.8)
                self.assertGreater(c["mape_reduction_pct_vs_physics"], 80.0)
        self.assertLess(comp["geometry_factor_total"]["loocv"]["recommended_mape_pct"], 1.0)
        self.assertLess(comp["geometry_factor_total"]["lofo"]["recommended_mape_pct"], 2.0)
        # Higher-capacity models degrade out-of-family and are not the recommended model.
        k_lofo = ev["results"]["lofo"]["targets"]["geometry_factor_total"]["models"]
        self.assertLess(k_lofo["ridge_poly2_alpha1"]["metrics"]["r2"], 0.0)
        self.assertLess(k_lofo["ridge_interactions_alpha1"]["metrics"]["r2"], 0.0)
        self.assertGreater(k_lofo["ridge_poly2_alpha1"]["metrics"]["mape_pct"], comp["geometry_factor_total"]["lofo"]["recommended_mape_pct"])
        # Power targets share relative metrics with K/S by exact scaling.
        for scheme in ("loocv", "lofo"):
            for base, power in (("geometry_factor_total", "p_total_w_at_1a_20c"), ("sharing_factor", "p_barrel_w_at_1a_20c")):
                for model_name in v018.MODEL_NAMES:
                    mb = ev["results"][scheme]["targets"][base]["models"][model_name]["metrics"]
                    mp = ev["results"][scheme]["targets"][power]["models"][model_name]["metrics"]
                    self.assertAlmostEqual(mb["mape_pct"], mp["mape_pct"], places=9)
                    self.assertAlmostEqual(mb["max_abs_rel_error_pct"], mp["max_abs_rel_error_pct"], places=9)
                    self.assertAlmostEqual(mb["r2"], mp["r2"], places=9)
        ident = ev["target_identities"]
        self.assertLess(ident["observations"]["p_total_w_at_1a_20c_equals_K_times_r_total_ideal"]["max_rel_residual"], 1e-9)
        self.assertLess(ident["observations"]["p_barrel_w_at_1a_20c_equals_S_times_r_barrel_ideal"]["max_rel_residual"], 1e-9)
        self.assertLess(ident["predicted_models_max_rel_residual"], 1e-9)


# ---------------------------------------------------------------------------
# Model artifact / domain / status
# ---------------------------------------------------------------------------


class TestModelDomainAndStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.smeta = v018.load_source_summary(SOURCE)
        cls.rows = v018.extract_layout_rows(cls.data)
        cls.meta = _load_json(META_PATH)
        cls.eval = _load_json(EVAL_PATH)
        cls.model = _load_json(MODEL_PATH)
        cls.doc = DOC_PATH.read_text(encoding="utf-8")

    def test_model_artifact_json_no_pickle(self):
        self.assertEqual(self.model["model_format"], "json_linear_coefficients_no_pickle")
        self.assertFalse(self.model["pickle_or_joblib_used"])
        self.assertFalse(self.meta["pickle_or_joblib_used"])
        self.assertEqual(self.model["feature_names"], v018.FEATURE_NAMES)
        self.assertEqual(self.model["target_names"], v018.TARGETS)
        self.assertEqual(self.model["alpha"], 1.0)
        self.assertEqual(self.model["status"], v018.STATUS)
        self.assertEqual(self.model["hardware_status"], "NOT_RELEASED")
        self.assertFalse(self.model["promotion_eligible"])
        self.assertFalse(self.model["db_registered"])
        self.assertEqual(self.model["scaler"]["mean"], self.meta["recommended_model"]["fitted_parameters_on_all_12"]["scaler_mean"])
        self.assertEqual(self.model["coefficients_scaled"], self.meta["recommended_model"]["fitted_parameters_on_all_12"]["coefficients_scaled"])
        manifest = _load_json(MANIFEST_PATH)
        self.assertTrue(all(not name.endswith((".pkl", ".joblib", ".pickle")) for name in manifest["files"]))
        for path in ART_DIR.iterdir():
            self.assertNotIn(path.suffix, {".pkl", ".joblib", ".pickle"})

    def test_model_predictions_match_full_fit_and_identities(self):
        X = np.array([r["features"] for r in self.rows], dtype=float)
        for target in v018.TARGETS:
            y = np.array([r["targets"][target] for r in self.rows], dtype=float)
            fit = v018.fit_linear_model(X, y, kind="linear", alpha=1.0)
            for row in self.rows:
                pred = v018.predict_with_model_artifact(self.model, row["design"])
                expected = float(v018.predict_linear_model(fit, np.array([row["features"]]))[0])
                self.assertAlmostEqual(pred[target], expected, places=12)
                self.assertAlmostEqual(
                    pred[target],
                    self.model["intercept"][target]
                    + float(np.dot(self.model["coefficients_scaled"][target], (np.array(row["features"]) - np.array(self.model["scaler"]["mean"])) / np.array(self.model["scaler"]["scale"]))),
                    places=12,
                )
        ideal = self.model["ideal_resistances_ohm"]
        for row in self.rows:
            pred = v018.predict_with_model_artifact(self.model, row["design"])
            self.assertAlmostEqual(pred["p_total_w_at_1a_20c"], pred["geometry_factor_total"] * ideal["r_total_ideal_ohm"], places=14)
            self.assertAlmostEqual(pred["p_barrel_w_at_1a_20c"], pred["sharing_factor"] * ideal["r_barrel_ideal_ohm"], places=14)

    def test_applicability_domain_rules_and_ood_probes(self):
        domain = self.model["applicability_domain"]
        self.assertEqual(domain, self.eval["applicability_domain"])
        self.assertEqual(domain, self.meta["applicability_domain"])
        self.assertEqual(domain["observed_pitch_levels_mm"], [1.0, 1.2, 1.4])
        self.assertEqual(domain["observed_patterns"], ["rect", "staggered"])
        self.assertEqual(domain["observed_shapes_n_rows_n_cols"], [[4, 5], [5, 4]])
        for row in self.rows:
            res = v018.check_applicability(row["design"], domain)
            self.assertTrue(res["in_domain"], msg=row["coupon_id"])
            self.assertEqual(res["decision"], "IN_DOMAIN")
            self.assertFalse(res["fallback_to_real_simulation"])
            self.assertEqual(res["outside_reasons"], [])
        by_id = {r["coupon_id"]: r["design"] for r in self.rows}
        base = dict(by_id["layout20-r5c4-rect-p1.2"])
        ood_cases = {
            "pitch_1.1": {**base, "pitch_x_mm": 1.1, "pitch_y_mm": 1.1},
            "barrel_2.0": {**base, "barrel_length_mm": 2.0},
            "temp_60": {**base, "temp_c": 60.0},
            "shape_r2c10": {**base, "n_rows": 2, "n_cols": 10, "n_vias": 20},
            "vias_25": {**base, "n_rows": 5, "n_cols": 5, "n_vias": 25},
            "pitch_anisotropic": {**base, "pitch_x_mm": 1.2, "pitch_y_mm": 1.4},
            "pattern_hex": {**base, "pattern": "hex"},
            "missing_temp": {k: v for k, v in base.items() if k != "temp_c"},
        }
        for name, design in ood_cases.items():
            with self.subTest(case=name):
                res = v018.check_applicability(design, domain)
                self.assertFalse(res["in_domain"])
                self.assertEqual(res["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
                self.assertTrue(res["fallback_to_real_simulation"])
                self.assertFalse(res["surrogate_prediction_allowed"])
                self.assertTrue(res["outside_reasons"])
        # Intermediate pitch is numerically inside the box but conservatively rejected as an unobserved level.
        mid = v018.check_applicability(ood_cases["pitch_1.1"], domain)
        self.assertTrue(mid["inside_feature_bounds"])
        self.assertIn("unobserved_pitch_level_mm:1.1", mid["outside_reasons"])
        # Delivered probes agree and withhold predictions for OOD.
        probes = self.eval["applicability_probes"]
        self.assertGreaterEqual(len(probes), 7)
        ood_probes = [p for p in probes if not p["in_domain"]]
        in_probes = [p for p in probes if p["in_domain"]]
        self.assertGreaterEqual(len(ood_probes), 6)
        self.assertGreaterEqual(len(in_probes), 2)
        for p in ood_probes:
            self.assertEqual(p["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
            self.assertFalse(p["surrogate_prediction_used"])
            self.assertIsNone(p["prediction"])
            self.assertTrue(p["prediction_withheld"])
            self.assertTrue(p["outside_reasons"])
        for p in in_probes:
            self.assertTrue(p["surrogate_prediction_used"])
            self.assertIsInstance(p["prediction"], dict)
            self.assertIn("geometry_factor_total", p["prediction"])
            self.assertIn("sharing_factor", p["prediction"])
            self.assertFalse(p["fallback_to_real_simulation"])

    def test_status_limitations_and_isolation(self):
        for obj in (self.meta, self.eval, self.model):
            self.assertEqual(obj["status"], "UNVERIFIED_RESEARCH_ONLY")
            self.assertEqual(obj["hardware_status"], "NOT_RELEASED")
        rs = self.eval["research_status"]
        self.assertEqual(self.meta["research_status"], rs)
        self.assertEqual(rs["status"], "UNVERIFIED_RESEARCH_ONLY")
        self.assertEqual(rs["verdict"], "EXPLORATORY_ONLY_INSUFFICIENT_FOR_RELEASE")
        self.assertFalse(rs["promotion_eligible"])
        self.assertFalse(rs["release_gate_pass"])
        self.assertFalse(rs["db_registered"])
        self.assertFalse(rs["main_db_modified"])
        self.assertFalse(rs["v003_modified"])
        self.assertFalse(rs["design_release_allowed"])
        self.assertFalse(rs["manufacturing_use_allowed"])
        self.assertEqual(rs["sample_size"], 12)
        self.assertEqual(rs["n_families"], 4)
        self.assertEqual(rs["replicates"], 0)
        self.assertTrue(all(item["pass"] is False for item in rs["release_gate_checks"].values()))
        iso = self.meta["isolation"]
        self.assertTrue(iso["isolated_research_candidate"])
        self.assertFalse(iso["registered_in_main_db"])
        self.assertFalse(iso["v003_model_touched"])
        self.assertFalse(iso["mixed_with_fixed0v_v003_training_data"])
        self.assertFalse(iso["promotion_or_release_performed"])
        self.assertFalse(iso["design_release_allowed"])
        self.assertEqual(iso["hardware_status"], "NOT_RELEASED")
        lim = " ".join(self.eval["limitations"]).lower()
        for token in ("12", "no replicate", "leave-one-family-out", "v003", "not_released", "design release", "ac", "3-d"):
            self.assertIn(token, lim)
        self.assertEqual(self.eval["limitations"], self.meta["limitations"])
        usage = " ".join(self.model["usage_restrictions"]).lower()
        self.assertIn("unverified_research_only", usage)
        self.assertIn("not_released", usage)
        self.assertIn("v003", usage)
        # Doc carries the status and isolation boundaries.
        for token in (
            "UNVERIFIED_RESEARCH_ONLY",
            "NOT_RELEASED",
            "v003",
            "simulation_factory.sqlite",
            "12",
            "LOOCV",
            "LOFO",
            "不进入主数据库",
        ):
            self.assertIn(token, self.doc)


# ---------------------------------------------------------------------------
# Artifacts, CSV, no absolute paths, CLI determinism
# ---------------------------------------------------------------------------


class TestArtifactsCliAndIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.smeta = v018.load_source_summary(SOURCE)
        cls.rows = v018.extract_layout_rows(cls.data)
        cls.meta = _load_json(META_PATH)
        cls.eval = _load_json(EVAL_PATH)
        cls.model = _load_json(MODEL_PATH)
        cls.manifest = _load_json(MANIFEST_PATH)

    def test_delivered_artifacts_manifest_and_doc_hash(self):
        expected = {"metadata.json", "evaluation.json", "model.json", "loocv_predictions.csv"}
        self.assertEqual(set(self.manifest["files"]), expected)
        self.assertTrue(self.manifest["manifest_excludes_self"])
        self.assertEqual(self.manifest["candidate_id"], v018.CANDIDATE_ID)
        self.assertEqual(self.manifest["status"], v018.STATUS)
        for name, info in self.manifest["files"].items():
            raw = (ART_DIR / name).read_bytes()
            self.assertEqual(info["bytes"], len(raw), msg=name)
            self.assertEqual(info["sha256"], hashlib.sha256(raw).hexdigest(), msg=name)
        self.assertNotIn("artifact_manifest.json", self.manifest["files"])
        # Metadata documentation block matches the delivered markdown and manifest.
        doc_raw = DOC_PATH.read_bytes()
        self.assertEqual(self.meta["documentation"]["bytes"], len(doc_raw))
        self.assertEqual(self.meta["documentation"]["sha256"], hashlib.sha256(doc_raw).hexdigest())
        self.assertEqual(self.meta["documentation"]["path"], "docs/research/coupled_layout_candidate_v018.md")
        self.assertEqual(self.manifest["documentation"], self.meta["documentation"])
        self.assertEqual(self.meta["artifacts"]["documentation_md"], self.meta["documentation"]["path"])
        # Compact artifact sizes (no solver raw data, no giant blobs).
        self.assertLess(EVAL_PATH.stat().st_size, 250_000)
        self.assertLess(META_PATH.stat().st_size, 80_000)
        self.assertLess(MODEL_PATH.stat().st_size, 20_000)

    def test_csv_predictions_match_evaluation(self):
        with CSV_PATH.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 2 * len(v018.MODEL_NAMES) * 12)
        self.assertEqual(
            list(rows[0].keys()),
            ["scheme", "target", "model", "coupon_id", "family", "actual", "predicted", "abs_error", "rel_error_pct", "signed_error"],
        )
        order = self.eval["sample_order"]
        families = self.eval["families_by_sample"]
        idx = {cid: i for i, cid in enumerate(order)}
        for row in rows:
            scheme, target, model, cid = row["scheme"], row["target"], row["model"], row["coupon_id"]
            self.assertEqual(target, v018.PRIMARY_TARGET)
            self.assertEqual(row["family"], families[idx[cid]])
            block = self.eval["results"][scheme]["targets"][target]
            entry = block["models"][model]["held_out"]
            i = idx[cid]
            self.assertAlmostEqual(float(row["actual"]), block["actual"][i], places=12)
            self.assertAlmostEqual(float(row["predicted"]), entry["predicted"][i], places=12)
            self.assertAlmostEqual(float(row["abs_error"]), entry["abs_error"][i], places=12)
            self.assertAlmostEqual(float(row["rel_error_pct"]), entry["rel_error_pct"][i], places=9)
            self.assertAlmostEqual(float(row["signed_error"]), entry["signed_error"][i], places=12)

    def test_no_absolute_paths_in_artifacts_and_doc(self):
        pattern = re.compile(r"[A-Za-z]:[\\/]")
        files = list(ART_DIR.iterdir()) + [DOC_PATH]
        self.assertGreaterEqual(len(files), 6)
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(pattern.search(text), msg=f"absolute drive path found in {path.name}")
            self.assertNotIn(str(ROOT).replace("\\", "/"), text, msg=f"repo root path found in {path.name}")
            self.assertNotIn(str(ROOT), text, msg=f"repo root path found in {path.name}")
            self.assertNotIn("D:\\Temp", text, msg=f"temp path found in {path.name}")
        self.assertEqual(self.meta["source"]["path"], v018.SOURCE_REL_PATH)
        self.assertEqual(self.eval["source"]["path"], v018.SOURCE_REL_PATH)
        self.assertEqual(self.meta["artifacts"]["directory"], "artifacts/models/coupled-layout-research-v018")

    def _file_hashes(self) -> dict[str, str]:
        targets = [MAIN_DB] + sorted(p for p in V003_DIR.rglob("*") if p.is_file())
        return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in targets}

    def test_cli_synthetic_end_to_end_and_hash_mismatch(self):
        syn = _synthetic_data()
        sha = _canonical_sha(syn)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fixture = tmp / "synthetic_coupled.json"
            _write_json_text(fixture, syn)
            out_dir = tmp / "art"
            doc = tmp / "doc.md"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                rc = v018.main(
                    [
                        "--source",
                        str(fixture),
                        "--out-dir",
                        str(out_dir),
                        "--doc",
                        str(doc),
                        "--expected-sha256",
                        sha,
                        "--created-at",
                        "2026-01-01T00:00:00+00:00",
                    ]
                )
            self.assertEqual(rc, 0, msg=err.getvalue())
            for name in ("metadata.json", "evaluation.json", "model.json", "loocv_predictions.csv", "artifact_manifest.json"):
                self.assertTrue((out_dir / name).exists(), msg=name)
            self.assertTrue(doc.exists())
            meta = _load_json(out_dir / "metadata.json")
            ev = _load_json(out_dir / "evaluation.json")
            self.assertEqual(meta["status"], "UNVERIFIED_RESEARCH_ONLY")
            self.assertEqual(meta["hardware_status"], "NOT_RELEASED")
            self.assertEqual(meta["created_at"], "2026-01-01T00:00:00+00:00")
            self.assertEqual(meta["source"]["path"], "synthetic_coupled.json")
            self.assertTrue(meta["source"]["sha256_matches_expected"])
            self.assertFalse(meta["source"]["matches_pinned_default"])
            self.assertEqual(ev["status"], "UNVERIFIED_RESEARCH_ONLY")
            self.assertEqual(meta["documentation"]["path"], "doc.md")
            # Deliverable texts contain no absolute temp path.
            for p in list(out_dir.iterdir()) + [doc]:
                self.assertIsNone(re.search(r"[A-Za-z]:[\\/]", p.read_text(encoding="utf-8")), msg=p.name)
            # Wrong hash -> fail, no output written / existing outputs untouched.
            before = (out_dir / "evaluation.json").read_bytes()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                rc_bad = v018.main(
                    [
                        "--source",
                        str(fixture),
                        "--out-dir",
                        str(tmp / "bad_art"),
                        "--doc",
                        str(tmp / "bad_doc.md"),
                        "--expected-sha256",
                        "0" * 64,
                    ]
                )
            self.assertEqual(rc_bad, 2)
            self.assertIn("SHA-256 mismatch", err.getvalue())
            self.assertFalse((tmp / "bad_art").exists())
            self.assertFalse((tmp / "bad_doc.md").exists())
            # Default pinned digest rejects synthetic fixture.
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_pin = v018.main(["--source", str(fixture), "--out-dir", str(tmp / "pin_art"), "--doc", str(tmp / "pin_doc.md")])
            self.assertEqual(rc_pin, 2)
            self.assertFalse((tmp / "pin_art").exists())
            self.assertEqual((out_dir / "evaluation.json").read_bytes(), before)

    def test_cli_real_source_reproduces_delivered_and_leaves_db_v003_untouched(self):
        before = self._file_hashes()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            out_dir = tmp / "art"
            doc = tmp / "doc.md"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                rc = v018.main(
                    [
                        "--out-dir",
                        str(out_dir),
                        "--doc",
                        str(doc),
                        "--created-at",
                        self.meta["created_at"],
                    ]
                )
            self.assertEqual(rc, 0, msg=err.getvalue())
            # Evaluation and model are deterministic and byte-identical to the delivered files.
            self.assertEqual((out_dir / "evaluation.json").read_bytes(), EVAL_PATH.read_bytes())
            self.assertEqual((out_dir / "model.json").read_bytes(), MODEL_PATH.read_bytes())
            self.assertEqual((out_dir / "loocv_predictions.csv").read_bytes(), CSV_PATH.read_bytes())
            regen_meta = _load_json(out_dir / "metadata.json")
            self.assertEqual(regen_meta["status"], self.meta["status"])
            self.assertEqual(regen_meta["source"], self.meta["source"])
            self.assertEqual(regen_meta["research_status"], self.meta["research_status"])
            self.assertEqual(regen_meta["recommended_model"], self.meta["recommended_model"])
            regen_doc = doc.read_text(encoding="utf-8")
            self.assertIn("UNVERIFIED_RESEARCH_ONLY", regen_doc)
            self.assertEqual(
                [ln for ln in regen_doc.splitlines() if ln.startswith("- 生成时间")],
                [ln for ln in DOC_PATH.read_text(encoding="utf-8").splitlines() if ln.startswith("- 生成时间")],
            )
        after = self._file_hashes()
        self.assertEqual(before, after)
        self.assertTrue(any("simulation_factory.sqlite" in k for k in before))
        self.assertTrue(any("v003" in k for k in before))


if __name__ == "__main__":
    unittest.main()
