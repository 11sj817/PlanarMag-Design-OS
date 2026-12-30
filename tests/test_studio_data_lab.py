"""Tests for PM-DOS V1 Data Lab (research database + leakage-safe DC K_geom ML lab).

All tests are offline: no solver, no RPC, no network.  Temporary workspaces live
under D:\\Temp\\19863\\opencode and are removed in tearDown.  The real repository
databases under databases/ and artifacts/experiments/... are only read through
DataLab's read-only import path; their SHA-256 is checked to be unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from planarmag.experiments.features import (  # noqa: E402
    FEATURE_NAMES,
    TARGET_NAME,
    params_to_features,
    physical_design_hash,
)
from planarmag.experiments.store import SimulationStore  # noqa: E402
from planarmag.studio.data_lab import (  # noqa: E402
    ALLOWED_ALGORITHMS,
    ALLOWED_STATUSES,
    HARDWARE_STATUS,
    MODEL_SCOPE,
    SCOPE_FORBIDDEN,
    DataLab,
)

try:
    TMP_ROOT = Path(r"D:\Temp\19863\opencode")
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
except Exception:  # pragma: no cover - fallback for non-Windows hosts
    TMP_ROOT = Path(tempfile.gettempdir())

REAL_MAIN_DB = REPO_ROOT / "databases" / "simulation_factory.sqlite"
REAL_PM020_DB = REPO_ROOT / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "factory.sqlite"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def coupon_params(
    n_rows: int = 2,
    n_cols: int = 3,
    pattern: str = "rect",
    pitch_x_mm: float = 1.2,
    pitch_y_mm: float = 1.2,
    finished_diameter_mm: float = 0.3,
    plating_um: float = 25.0,
    barrel_length_mm: float = 1.6,
    inlet_length_mm: float = 3.0,
    pad_width_mm: float = 4.0,
    edge_margin_mm: float = 1.2,
    copper_thickness_um: float = 35.0,
    temp_c: float = 20.0,
) -> dict:
    return {
        "n_rows": n_rows,
        "n_cols": n_cols,
        "n_vias": n_rows * n_cols,
        "pattern": pattern,
        "family": f"r{n_rows}_{pattern}",
        "pitch_x_mm": pitch_x_mm,
        "pitch_y_mm": pitch_y_mm,
        "finished_diameter_mm": finished_diameter_mm,
        "plating_um": plating_um,
        "barrel_length_mm": barrel_length_mm,
        "inlet_length_mm": inlet_length_mm,
        "pad_width_mm": pad_width_mm,
        "edge_margin_mm": edge_margin_mm,
        "copper_thickness_um": copper_thickness_um,
        "temp_c": temp_c,
    }


def build_fixture_db(db_path: Path, specs: list[dict]) -> None:
    """Create a synthetic legacy-format factory DB (SYNTHETIC_TEST_ONLY)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    store = SimulationStore(db_path)
    seen_runs: dict[str, dict] = {}
    samples: list[dict] = []
    for spec in specs:
        run_id = spec["run_id"]
        if run_id not in seen_runs:
            seen_runs[run_id] = {
                "run_id": run_id,
                "project_id": "SYNTHETIC_TEST_ONLY",
                "tier": spec.get("tier", "L2_FEMM_2D"),
                "solver": spec.get("solver", "FEMM_CURRENT_FLOW"),
                "solver_version": "fixture",
                "physics": "fixture only",
                "status": spec.get("run_status", "PASSED"),
                "converged": spec.get("converged", 1),
                "settings_json": "{}",
                "mesh_json": "{}",
                "source": "SYNTHETIC_TEST_ONLY",
                "created_at": "2026-12-30T00:00:00+00:00",
            }
            store.upsert_run(seen_runs[run_id])
        params = spec["params"]
        features = spec.get("features") or params_to_features(params)
        samples.append(
            {
                "sample_id": spec["sample_id"],
                "run_id": run_id,
                "tier": spec.get("tier", "L2_FEMM_2D"),
                "solver": spec.get("solver", "FEMM_CURRENT_FLOW"),
                "target_name": spec.get("target_name", TARGET_NAME),
                "target_value": float(spec.get("target_value", 1.2)),
                "target_unit": spec.get("target_unit", "1"),
                "features_json": json.dumps(features, sort_keys=True),
                "params_json": json.dumps(params, sort_keys=True),
                "group_id": spec.get("group_id"),
                "split": spec.get("split", "FIT"),
                "source": "SYNTHETIC_TEST_ONLY",
                "created_at": "2026-12-30T00:00:00+00:00",
            }
        )
    store.add_samples(samples)


def clean_fixture_specs() -> list[dict]:
    """13 usable samples + 1 layout scan + 1 duplicate design + 1 failed run."""
    specs: list[dict] = []
    val = 1.10

    def add(sample_id, split, group, params, run_status="PASSED", converged=1, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW", target=TARGET_NAME, unit="1", value=None):
        nonlocal val
        val += 0.013
        specs.append(
            {
                "sample_id": sample_id,
                "run_id": f"run-{sample_id}",
                "split": split,
                "group_id": group,
                "params": params,
                "run_status": run_status,
                "converged": converged,
                "tier": tier,
                "solver": solver,
                "target_name": target,
                "target_unit": unit,
                "target_value": val if value is None else value,
            }
        )

    # group gA: FIT 4 + VAL 2 (rect, n_rows=2)
    for i, (n_cols, px) in enumerate([(2, 1.0), (2, 1.2), (3, 1.2), (4, 1.4)]):
        add(f"ga-fit-{i}", "FIT", "gA_rect", coupon_params(2, n_cols, "rect", px, 1.2))
    add("ga-val-0", "VAL", "gA_rect", coupon_params(2, 2, "rect", 1.4, 1.0))
    add("ga-val-1", "VAL", "gA_rect", coupon_params(2, 4, "rect", 1.0, 1.0))
    # group gB: FIT 2 + VAL 1 (rect, n_rows=3)
    add("gb-fit-0", "FIT", "gB_rect", coupon_params(3, 2, "rect", 1.2, 1.2))
    add("gb-fit-1", "FIT", "gB_rect", coupon_params(3, 3, "rect", 1.4, 1.0))
    add("gb-val-0", "VAL", "gB_rect", coupon_params(3, 4, "rect", 1.2, 1.0))
    # TEST family gC (staggered n_rows=3), 2 valid + 1 duplicate of a FIT design
    test_p0 = coupon_params(3, 2, "staggered", 1.2, 1.2)
    test_p1 = coupon_params(3, 3, "staggered", 1.4, 1.2)
    add("gc-test-0", "TEST", "gC_staggered", test_p0)
    add("gc-test-1", "TEST", "gC_staggered", test_p1)
    dup_fit_params = specs[0]["params"]  # identical physical design to ga-fit-0 (already in FIT)
    add("gc-test-dup", "TEST", "gC_staggered", dict(dup_fit_params), value=9.9)
    # HOLDOUT: VERIFY in gC family + VERIFY2 in separate gD family
    add("gc-verify-0", "VERIFY", "gC_staggered", coupon_params(3, 4, "staggered", 1.0, 1.2))
    add("gd-verify2-0", "VERIFY2", "gD_rect", coupon_params(1, 2, "rect", 1.2, 1.2))
    # LAYOUT_SCAN sample (verified run but engineering study only -> must be excluded)
    add("layout-scan-0", "LAYOUT_SCAN", "layout20_r4c5_rect", coupon_params(4, 5, "rect", 1.2, 1.2))
    # Failed run sample (must be imported as verified=0 and never used)
    add("failed-0", "FIT", "gA_rect", coupon_params(2, 3, "rect", 1.0, 1.0), run_status="FAILED", converged=0)
    return specs


class DataLabTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dl_test_", dir=str(TMP_ROOT)))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def make_fixture_project(self, specs: list[dict], name: str = "proj") -> Path:
        root = self.tmp / name
        build_fixture_db(root / "databases" / "simulation_factory.sqlite", specs)
        return root

    def assertStrictJson(self, obj):
        try:
            text = json.dumps(obj, allow_nan=False, ensure_ascii=False)
        except (TypeError, ValueError) as exc:  # pragma: no cover
            self.fail(f"result is not strict JSON serialisable: {exc!r}")
        self.assertIsInstance(text, str)


class TestImportAndStats(DataLabTestBase):
    def test_import_idempotent_real_sources_readonly(self):
        self.assertTrue(REAL_MAIN_DB.exists(), "repository simulation_factory.sqlite missing")
        main_before = _sha256_file(REAL_MAIN_DB)
        pm_before = _sha256_file(REAL_PM020_DB) if REAL_PM020_DB.exists() else None
        ws = self.tmp / "ws"
        lab = DataLab(ws, project_root=REPO_ROOT)
        self.assertTrue((ws / "research.sqlite").exists())

        first = lab.import_existing_sources()
        self.assertStrictJson(first)
        self.assertEqual(first["status"], "OK")
        self.assertEqual(first["imported"]["samples"], 426)
        self.assertEqual(first["imported"]["runs"], 150)
        self.assertEqual(first["imported"]["models"], 3)
        self.assertEqual(first["totals"]["samples"], 426)
        self.assertEqual(first["totals"]["verified_samples"], 404)
        self.assertEqual(first["by_tier"]["L2_FEMM_2D"], {"samples": 58, "verified": 58})
        self.assertEqual(first["by_tier"]["L1_DOWELL"], {"samples": 28, "verified": 24})
        self.assertEqual(first["by_source"]["simulation_factory"]["samples"], 82)
        self.assertEqual(first["by_source"]["pm020_factory"]["samples"], 344)
        self.assertEqual(first["by_source"]["pm020_factory"]["verified"], 322)
        self.assertEqual(first["source_hashes"]["simulation_factory"], main_before)
        if pm_before is not None:
            self.assertEqual(first["source_hashes"]["pm020_factory"], pm_before)
        # Source hashes recorded before/after identical
        self.assertEqual(_sha256_file(REAL_MAIN_DB), main_before)
        if pm_before is not None:
            self.assertEqual(_sha256_file(REAL_PM020_DB), pm_before)

        # Idempotent second import
        second = lab.import_existing_sources()
        self.assertEqual(second["imported"], {"runs": 0, "samples": 0, "models": 0})
        self.assertEqual(second["skipped_existing"], {"runs": 150, "samples": 426, "models": 3})
        self.assertEqual(second["data_hash"], first["data_hash"])
        self.assertEqual(second["totals"]["samples"], 426)
        self.assertEqual(_sha256_file(REAL_MAIN_DB), main_before)

        # Query APIs
        l2 = lab.list_samples("L2_FEMM_2D", verified_only=True)
        self.assertEqual(len(l2), 58)
        self.assertTrue(all(s["verified"] for s in l2))
        self.assertTrue(all(s["tier"] == "L2_FEMM_2D" for s in l2))
        self.assertEqual(len(lab.list_samples("L1_DOWELL", verified_only=True)), 24)
        all_pm = lab.list_samples("L2_FEMM_2D_AC", verified_only=False)
        self.assertEqual(len(all_pm), 4)
        self.assertTrue(all(not s["verified"] for s in all_pm))
        r = lab.list_runs({"tier": "L2_FEMM_2D"})
        self.assertEqual(len(r), 58)
        self.assertTrue(all(x["tier"] == "L2_FEMM_2D" for x in r))
        self.assertEqual(len(lab.list_runs(tier="L3_MAXWELL_3D", source_id="pm020_factory")), 48)
        # PM020 acceptance summary carried on runs
        verified_runs = lab.list_runs(tier="L3_MAXWELL_3D")
        self.assertTrue(any((x.get("acceptance") or {}).get("state") == "VERIFIED" for x in verified_runs))
        with self.assertRaises(ValueError):
            lab.list_runs({"bogus_column": 1})

        st = lab.stats()
        self.assertStrictJson(st)
        self.assertEqual(st["journal_mode"], "wal")
        self.assertEqual(st["samples"], 426)
        self.assertEqual(st["verified_samples"], 404)
        self.assertEqual(st["models"]["legacy"], 3)
        self.assertEqual(st["models"]["data_lab"], 0)
        self.assertEqual(st["datasets"], 0)
        for table in ("sources", "runs", "samples", "datasets", "models", "model_metrics", "predictions"):
            self.assertIn(table, st["tables"])
        models = lab.list_models()
        self.assertEqual(len(models), 3)
        self.assertTrue(all(m["legacy"] for m in models))
        legacy_v003 = lab.get_model("legacy:via-coupon-kgeom-dc:v003")
        self.assertIsNotNone(legacy_v003)
        self.assertEqual(legacy_v003["kind"], "legacy_imported")
        self.assertEqual(legacy_v003["algorithm"], "gpr")

    def test_unverified_failed_and_missing_sources(self):
        specs = [
            {"sample_id": "ok-l2", "run_id": "r-ok", "split": "FIT", "group_id": "gA", "params": coupon_params(), "run_status": "PASSED", "converged": 1},
            {"sample_id": "fail-l2", "run_id": "r-fail", "split": "FIT", "group_id": "gA", "params": coupon_params(2, 4), "run_status": "FAILED", "converged": 0},
            {"sample_id": "l1-ok", "run_id": "r-l1", "split": "FIT", "group_id": "dowell", "params": coupon_params(), "tier": "L1_DOWELL", "solver": "DOWELL_1D_ANALYTIC", "target_name": "f_r_total", "run_status": "PASSED", "converged": 1},
        ]
        root = self.make_fixture_project(specs)
        lab = DataLab(self.tmp / "ws", project_root=root)
        s = lab.import_existing_sources()
        self.assertEqual(s["imported"]["samples"], 3)
        self.assertEqual(s["totals"]["verified_samples"], 2)
        self.assertEqual(s["totals"]["unverified_samples"], 1)
        srcs = {x["source_id"]: x for x in s["sources"]}
        self.assertTrue(srcs["simulation_factory"]["exists"])
        self.assertFalse(srcs["pm020_factory"]["exists"])
        self.assertEqual(srcs["pm020_factory"]["status"], "MISSING")
        # Default verified_only excludes failed sample; explicit False shows it flagged verified=False
        self.assertEqual([x["sample_id"] for x in lab.list_samples("L2_FEMM_2D", verified_only=True)], ["ok-l2"])
        all_s = lab.list_samples("L2_FEMM_2D", verified_only=False)
        by_id = {x["sample_id"]: x for x in all_s}
        self.assertFalse(by_id["fail-l2"]["verified"])
        self.assertEqual(by_id["fail-l2"]["state"], "FAILED")
        self.assertTrue(by_id["ok-l2"]["verified"])
        # Not enough verified samples -> INSUFFICIENT_DATA, never silently trains
        ds = lab.build_via_dataset()
        self.assertEqual(ds["status"], "INSUFFICIENT_DATA")
        self.assertTrue(ds["reasons"])
        self.assertEqual(ds["excluded"].get("unverified_run"), 1)
        res = lab.train_model("ridge", quick=True)
        self.assertEqual(res["status"], "INSUFFICIENT_DATA")
        self.assertEqual(lab.stats()["models"]["data_lab"], 0)


class TestDatasetBuild(DataLabTestBase):
    def test_group_split_dedup_and_exclusions(self):
        specs = clean_fixture_specs()
        root = self.make_fixture_project(specs, "clean")
        lab = DataLab(self.tmp / "ws_clean", project_root=root)
        lab.import_existing_sources()
        ds = lab.build_via_dataset()
        self.assertStrictJson(ds)
        self.assertEqual(ds["status"], "READY", ds.get("reasons"))
        self.assertEqual(ds["split_counts"], {"FIT": 6, "VAL": 3, "TEST": 2, "HOLDOUT": 2})
        self.assertEqual(ds["n_source_candidates"], 16)
        self.assertEqual(ds["n_usable"], 13)
        # Exclusions: layout scan + duplicate physical design + failed/unverified run
        self.assertEqual(ds["excluded"].get("layout_scan_excluded"), 1)
        self.assertEqual(ds["excluded"].get("duplicate_physical_design"), 1)
        self.assertEqual(ds["excluded"].get("unverified_run"), 1)
        dup = [e for e in ds["excluded_details"] if e["reason"] == "duplicate_physical_design"][0]
        self.assertEqual(dup["sample_id"], "gc-test-dup")
        self.assertEqual(dup["duplicate_of"], "ga-fit-0")
        # Group split: train families disjoint from TEST and HOLDOUT families
        train_groups = set(ds["leakage"]["train_groups"])
        eval_groups = set(ds["leakage"]["test_groups"]) | set(ds["leakage"]["holdout_groups"])
        self.assertFalse(train_groups & eval_groups)
        self.assertEqual(train_groups, {"gA_rect", "gB_rect"})
        self.assertEqual(set(ds["test_groups"]), {"gC_staggered"})
        self.assertEqual(set(ds["holdout_groups"]), {"gC_staggered", "gD_rect"})
        # No duplicate physical design inside the usable dataset
        hashes = [s["physical_design_hash"] for s in ds["samples"]]
        self.assertEqual(len(hashes), len(set(hashes)))
        self.assertEqual(len(ds["data_hash"]), 64)
        self.assertEqual(ds["tier"], "L2_FEMM_2D")
        self.assertEqual(ds["feature_names"], list(FEATURE_NAMES))
        self.assertFalse(ds["synthetic"])
        # Every usable sample is verified, L2, geometry_factor_total, and carries ids/hash/tier
        for s in ds["samples"]:
            self.assertTrue(s["verified"])
            self.assertEqual(s["tier"], "L2_FEMM_2D")
            self.assertEqual(s["target_name"], TARGET_NAME)
            self.assertIn(s["split"], ("FIT", "VAL", "TEST", "HOLDOUT"))
            self.assertEqual(len(s["physical_design_hash"]), 64)
        # Stored in datasets table, deterministic re-build
        st = lab.stats()
        self.assertEqual(st["datasets"], 1)
        ds2 = lab.build_via_dataset()
        self.assertEqual(ds2["dataset_id"], ds["dataset_id"])
        self.assertEqual(ds2["data_hash"], ds["data_hash"])
        self.assertEqual(lab.stats()["datasets"], 1)

    def test_group_leakage_is_blocked(self):
        specs = clean_fixture_specs()
        # Leak the TEST family gC_staggered into FIT via a different physical design
        leaked = coupon_params(3, 2, "staggered", 1.0, 1.0)
        specs.append(
            {
                "sample_id": "leak-fit-gC",
                "run_id": "run-leak-fit-gC",
                "split": "FIT",
                "group_id": "gC_staggered",
                "params": leaked,
                "run_status": "PASSED",
                "converged": 1,
                "target_value": 1.5,
            }
        )
        root = self.make_fixture_project(specs, "leaky")
        lab = DataLab(self.tmp / "ws_leaky", project_root=root)
        lab.import_existing_sources()
        ds = lab.build_via_dataset()
        self.assertEqual(ds["status"], "INSUFFICIENT_DATA")
        self.assertGreaterEqual(ds["leakage"]["group_leakage_removed"], 2)
        self.assertEqual(ds["excluded"].get("group_leakage_with_train"), 3)  # 2 TEST + 1 VERIFY in gC
        self.assertTrue(any(r.startswith("insufficient_TEST_samples") for r in ds["reasons"]))
        self.assertEqual(ds["data_hash"], None)
        self.assertEqual(lab.stats()["datasets"], 0)
        res = lab.train_model("ridge", quick=True)
        self.assertEqual(res["status"], "INSUFFICIENT_DATA")

    def test_insufficient_data_when_no_sources(self):
        empty_root = self.tmp / "empty_project"
        empty_root.mkdir()
        lab = DataLab(self.tmp / "ws_empty", project_root=empty_root)
        s = lab.import_existing_sources()
        self.assertStrictJson(s)
        self.assertEqual(s["imported"], {"runs": 0, "samples": 0, "models": 0})
        self.assertTrue(all(not x["exists"] for x in s["sources"]))
        ds = lab.build_via_dataset()
        self.assertEqual(ds["status"], "INSUFFICIENT_DATA")
        self.assertTrue(ds["reasons"])
        self.assertEqual(ds["n_usable"], 0)
        for algo in ("gpr", "rf"):
            r = lab.train_model(algo, quick=True)
            self.assertEqual(r["status"], "INSUFFICIENT_DATA")
        self.assertEqual(lab.list_models(kind="data_lab"), [])
        self.assertEqual(lab.stats()["samples"], 0)


class TestTrainingAndPrediction(DataLabTestBase):
    @classmethod
    def setUpClass(cls):
        cls.shared_tmp = Path(tempfile.mkdtemp(prefix="dl_real_", dir=str(TMP_ROOT)))
        cls.main_hash_before = _sha256_file(REAL_MAIN_DB)
        cls.lab = DataLab(cls.shared_tmp / "ws", project_root=REPO_ROOT)
        cls.import_summary = cls.lab.import_existing_sources()
        cls.dataset = cls.lab.build_via_dataset()
        cls.gpr = cls.lab.train_model("gpr", seed=42, quick=True, notes="unit-test gpr quick")
        cls.gpr_v001_manifest_hash = None
        if cls.gpr["status"] == "OK":
            cls.gpr_v001_manifest_hash = _sha256_file(Path(cls.gpr["artifact_dir"]) / "artifact_manifest.json")
        cls.rf = cls.lab.train_model("rf", seed=42, quick=True, notes="unit-test rf quick")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shared_tmp, ignore_errors=True)

    def _test_sample(self) -> dict:
        return [s for s in self.dataset["samples"] if s["split"] == "TEST"][0]

    def test_dataset_real_counts(self):
        self.assertEqual(self.dataset["status"], "READY")
        self.assertEqual(self.dataset["split_counts"], {"FIT": 28, "VAL": 4, "TEST": 4, "HOLDOUT": 10})
        self.assertEqual(self.dataset["excluded"].get("layout_scan_excluded"), 12)
        self.assertEqual(self.dataset["n_usable"], 46)
        self.assertFalse(set(self.dataset["train_groups"]) & (set(self.dataset["test_groups"]) | set(self.dataset["holdout_groups"])))
        hashes = [s["physical_design_hash"] for s in self.dataset["samples"]]
        self.assertEqual(len(hashes), len(set(hashes)))

    def test_gpr_and_rf_trained_with_artifacts_and_gate(self):
        self.assertEqual(self.gpr["status"], "OK", self.gpr)
        self.assertEqual(self.gpr["version"], "v001")
        self.assertEqual(self.rf["status"], "OK", self.rf)
        self.assertEqual(self.rf["version"], "v002")
        self.assertEqual(self.gpr["model_status"], "CANDIDATE_RESEARCH_ONLY")
        self.assertIn(self.rf["model_status"], ALLOWED_STATUSES)
        self.assertNotIn("RELEASED", self.rf["model_status"].replace("CANDIDATE_RESEARCH_ONLY", ""))
        for res in (self.gpr, self.rf):
            adir = Path(res["artifact_dir"])
            for fname in ("model.joblib", "metadata.json", "evaluation.json", "artifact_manifest.json"):
                self.assertTrue((adir / fname).exists(), f"missing {fname} for {res['version']}")
            meta = json.loads((adir / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["feature_names"], list(FEATURE_NAMES))
            self.assertTrue(meta["training_sample_ids"])
            self.assertTrue(meta["test_sample_ids"])
            self.assertTrue(meta["holdout_sample_ids"])
            self.assertEqual(meta["data_hash"], self.dataset["data_hash"])
            self.assertEqual(len(meta["code_sha256"]), 64)
            self.assertEqual(meta["status"], res["model_status"])
            self.assertEqual(meta["scope"], MODEL_SCOPE)
            self.assertEqual(meta["hardware"], HARDWARE_STATUS)
            self.assertIn("raw_param_domain", meta)
            self.assertIn("joint_feature_support", meta)
            self.assertFalse(set(meta["training_sample_ids"]) & set(meta["test_sample_ids"]))
            self.assertFalse(set(meta["training_sample_ids"]) & set(meta["holdout_sample_ids"]))
            ev = json.loads((adir / "evaluation.json").read_text(encoding="utf-8"))
            self.assertIn("legacy_v003_reference", ev)
            self.assertStrictJson(meta)
            self.assertStrictJson(ev)
        # GPR passes accuracy + domain gates on real TEST and HOLDOUT
        self.assertEqual(self.gpr["domain"]["test_coverage"], 1.0)
        self.assertEqual(self.gpr["domain"]["holdout_coverage"], 1.0)
        self.assertGreaterEqual(self.gpr["test_metrics"]["r2"], 0.75)
        self.assertLessEqual(self.gpr["test_metrics"]["mape_pct"], 5.0)
        self.assertLessEqual(self.gpr["test_metrics"]["max_abs_rel_error_pct"], 10.0)
        self.assertTrue(self.gpr["gate"]["passed"])
        # RF (quick) is retained even though it does not pass the accuracy gate
        self.assertIn("r3_staggered", self.rf["per_family"]["test"]["model"])
        self.assertIn("r3_staggered", self.rf["per_family"]["test"]["physics_baseline"])
        self.assertGreater(self.gpr["test_metrics"]["r2"], self.rf["test_metrics"]["r2"])
        # Physics baseline (K=1) is much worse than the fitted GPR
        self.assertGreater(self.gpr["physics_baseline"]["test"]["mape_pct"], self.gpr["test_metrics"]["mape_pct"])
        # v003 read-only comparison on same TEST/HOLDOUT samples
        self.assertTrue(self.gpr["legacy_v003"]["available"])
        self.assertIn("test_metrics_same_samples", self.gpr["legacy_v003"])
        self.assertAlmostEqual(
            self.gpr["legacy_v003"]["test_metrics_same_samples"]["r2"],
            self.gpr["test_metrics"]["r2"],
            places=4,
        )
        self.assertStrictJson(self.gpr)
        self.assertStrictJson(self.rf)

    def test_version_not_overwritten_and_registry_queries(self):
        self.assertEqual(self.gpr["status"], "OK")
        collision = self.lab.train_model("gpr", seed=7, version="v001", quick=True)
        self.assertEqual(collision["status"], "VERSION_EXISTS")
        self.assertIn("v001", collision["reason"])
        # Old artifact untouched
        self.assertEqual(_sha256_file(Path(self.gpr["artifact_dir"]) / "artifact_manifest.json"), self.gpr_v001_manifest_hash)
        model_v1 = self.lab.get_model("v001")
        self.assertEqual(model_v1["algorithm"], "gpr")
        self.assertEqual(model_v1["metadata"]["seed"], 42)
        self.assertEqual(self.lab.get_model("gpr")["version"], "v001")
        self.assertEqual(self.lab.get_model(self.gpr["name"])["version"], "v001")
        self.assertIsNone(self.lab.get_model("no-such-model"))
        # Invalid version strings and algorithms are rejected gracefully
        self.assertEqual(self.lab.train_model("gpr", version="../escape").get("status"), "INVALID_VERSION")
        bad = self.lab.train_model("bogus", quick=True)
        self.assertEqual(bad["status"], "INVALID_ALGORITHM")
        self.assertEqual(bad["allowed"], list(ALLOWED_ALGORITHMS))
        self.assertStrictJson(bad)
        # Registry, compare, report
        lab_models = self.lab.list_models(kind="data_lab")
        self.assertGreaterEqual(len(lab_models), 2)
        self.assertEqual([m["version"] for m in lab_models[:2]], ["v001", "v002"])
        metrics_rows = model_v1["metrics_by_split"]
        for split in ("fit", "val", "train", "test", "holdout"):
            self.assertIn(split, metrics_rows)
        self.assertEqual(metrics_rows["test"]["domain_coverage"], 1.0)
        self.assertEqual(metrics_rows["test"]["n"], 4)
        compare = self.lab.compare_models()
        self.assertStrictJson(compare)
        self.assertGreaterEqual(compare["count"], 2)
        row = [r for r in compare["models"] if r["version"] == "v001"][0]
        self.assertEqual(row["status"], "CANDIDATE_RESEARCH_ONLY")
        self.assertEqual(row["algorithm"], "gpr")
        self.assertTrue(row["created_at"])
        self.assertEqual(row["domain_coverage"]["test"], 1.0)
        self.assertEqual(compare["best_model"]["version"], "v001")
        self.assertTrue(compare["legacy_reference"])
        report = self.lab.model_report()
        self.assertStrictJson(report)
        self.assertGreaterEqual(report["model_count"], 2)
        self.assertEqual(report["status_counts"].get("CANDIDATE_RESEARCH_ONLY", 0), 1)
        self.assertEqual(report["hardware"], "NOT_RELEASED")
        # Source DB untouched by training
        self.assertEqual(_sha256_file(REAL_MAIN_DB), self.main_hash_before)

    def test_predict_in_domain_and_physical_baseline(self):
        sample = self._test_sample()
        res = self.lab.predict("v001", features=sample["params"])
        self.assertStrictJson(res)
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["decision"], "IN_DOMAIN")
        self.assertTrue(res["in_domain"])
        self.assertTrue(res["use_model"])
        self.assertIsInstance(res["prediction"], float)
        self.assertEqual(res["predicted_K"], res["prediction"])
        self.assertGreaterEqual(res["std"], 0.0)
        self.assertEqual(res["uncertainty"]["type"], "gpr_native_posterior")
        self.assertEqual(res["version"], "v001")
        self.assertEqual(res["model_uid"], "data_lab:v001")
        self.assertEqual(res["scope"], MODEL_SCOPE)
        self.assertEqual(res["hardware"], "NOT_RELEASED")
        self.assertEqual(res["model_status"], "CANDIDATE_RESEARCH_ONLY")
        self.assertTrue(res["domain"]["in_domain"])
        self.assertIsNotNone(res["prediction_id"])
        pb = res["physical_baseline"]
        self.assertGreater(pb["R_dc_ideal_ohm"], 0)
        self.assertAlmostEqual(pb["R_dc_eff_pred_ohm"], pb["R_dc_ideal_ohm"] * res["prediction"], places=12)
        # Feature vector computed from raw must equal stored DB features
        for name in FEATURE_NAMES:
            self.assertAlmostEqual(res["features_used"][name], sample["features"][name], places=9)
        # Explicit features dict + raw_params also accepted
        res2 = self.lab.predict(self.gpr["name"], features=sample["features"], raw_params=sample["params"])
        self.assertTrue(res2["use_model"])
        self.assertAlmostEqual(res2["prediction"], res["prediction"], places=10)
        # 8-value sequence accepted when raw_params is supplied
        seq = [sample["features"][k] for k in FEATURE_NAMES]
        res3 = self.lab.predict("gpr", features=seq, raw_params=sample["params"])
        self.assertTrue(res3["use_model"])
        # RF in-domain prediction uses tree-spread uncertainty
        res_rf = self.lab.predict("v002", raw_params=sample["params"])
        self.assertTrue(res_rf["use_model"])
        self.assertGreaterEqual(res_rf["std"], 0.0)
        self.assertIn(res_rf["uncertainty"]["type"], ("rf_tree_ensemble_std", "residual_std_heuristic"))
        # Logged in predictions table
        self.assertGreaterEqual(self.lab.stats()["predictions_logged"], 3)

    def test_predict_ood_scope_missing_and_unknown(self):
        sample = self._test_sample()
        params = dict(sample["params"])

        # (a) Raw parameter out of domain (plating far outside training range)
        bad_raw = dict(params)
        bad_raw["plating_um"] = 250.0
        r = self.lab.predict("v001", raw_params=bad_raw)
        self.assertStrictJson(r)
        self.assertEqual(r["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
        self.assertFalse(r["use_model"])
        self.assertFalse(r["in_domain"])
        self.assertIsNone(r["prediction"])
        self.assertIn("plating_um", r["domain"]["raw_param_outside"])
        self.assertTrue(any("raw_param_out_of_domain" in x for x in r["reasons"]))
        self.assertEqual(r["fallback"], "REAL_SIMULATION_REQUIRED")
        self.assertEqual(r["hardware"], "NOT_RELEASED")

        # (b) Feature out of domain while raw params remain nominal
        bad_feat = dict(sample["features"])
        bad_feat["d_over_px"] = 0.95
        r = self.lab.predict("v001", features=bad_feat, raw_params=params)
        self.assertFalse(r["use_model"])
        self.assertEqual(r["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
        self.assertIn("d_over_px", r["domain"]["outside_features"])

        # (c) Joint-feature support rejection: degenerate r1 staggered within marginal boxes
        degenerate = coupon_params(1, 3, "staggered", 1.2, 1.2)
        r = self.lab.predict("v001", raw_params=degenerate)
        self.assertFalse(r["use_model"])
        self.assertEqual(r["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
        self.assertTrue(r["domain"]["feature_in_domain"])
        self.assertTrue(r["domain"]["raw_param_in_domain"])
        self.assertFalse(r["domain"]["joint_feature_in_domain"])
        self.assertTrue(any("joint_feature_out_of_domain" in x for x in r["reasons"]))
        self.assertTrue(r["domain"]["joint_feature_outside"])

        # (d) Missing raw params while features are valid -> raw parameter domain rejects
        r = self.lab.predict("v001", features=sample["features"])
        self.assertFalse(r["use_model"])
        self.assertEqual(r["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
        self.assertFalse(r["domain"]["raw_param_in_domain"])
        self.assertIn("plating_um", r["domain"]["raw_param_outside"])
        self.assertTrue(any("raw_param_out_of_domain" in x for x in r["reasons"]))

        # (e) Missing / partial features
        for feats in (None, {"n_rows": 2}, [1.0, 2.0]):
            r = self.lab.predict("v001", features=feats)
            self.assertFalse(r["use_model"])
            self.assertEqual(r["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
            self.assertEqual(r["fallback_reason"], "MISSING_OR_INVALID_FEATURES")
            self.assertIsNone(r["prediction"])
            self.assertFalse(r["uncertainty"]["available"])
            self.assertStrictJson(r)

        # (f) DC-only scope: AC frequency / thermal / manufacturing applications are rejected
        r = self.lab.predict("v001", features=sample["features"], raw_params=params, frequency_hz=100000.0)
        self.assertFalse(r["use_model"])
        self.assertEqual(r["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
        self.assertTrue(r.get("scope_violation"))
        self.assertIn("model_scope_is_dc_l2_coupon_only", r["reasons"])
        r = self.lab.predict("v001", features=sample["features"], raw_params=params, application="thermal")
        self.assertFalse(r["use_model"])
        self.assertTrue(r.get("scope_violation"))
        r = self.lab.predict("v001", features=sample["features"], raw_params=params, application="manufacturing")
        self.assertFalse(r["use_model"])
        self.assertTrue(r.get("scope_violation"))
        # Allowed DC scope token does not by itself bypass domain checks
        r = self.lab.predict("v001", features=sample["features"], raw_params=params, application="dc_coupon")
        self.assertTrue(r["use_model"])

        # (g) Unknown model / legacy imported model are not predicted
        r = self.lab.predict("does-not-exist")
        self.assertEqual(r["status"], "MODEL_NOT_FOUND")
        self.assertFalse(r["use_model"])
        self.assertStrictJson(r)
        r = self.lab.predict("legacy:via-coupon-kgeom-dc:v003", raw_params=params)
        self.assertEqual(r["status"], "MODEL_NOT_PREDICTABLE_LEGACY_IMPORT")
        self.assertFalse(r["use_model"])
        self.assertStrictJson(r)

    def test_dc_only_scope_declaration_and_no_solver_network_imports(self):
        self.assertEqual(MODEL_SCOPE, "DC_L2_COUPON_KGEOM_ONLY")
        for token in ("AC_LOSS", "THERMAL", "COUPLED_BARREL", "MANUFACTURING"):
            self.assertIn(token, SCOPE_FORBIDDEN)
        src = (REPO_ROOT / "src" / "planarmag" / "studio" / "data_lab.py").read_text(encoding="utf-8")
        for forbidden in (
            "import pyfemm",
            "from pyfemm",
            "import requests",
            "import urllib",
            "import socket",
            "import subprocess",
            "import win32com",
            "femm.",
            "http://",
            "https://",
        ):
            self.assertNotIn(forbidden, src, f"forbidden solver/network token found: {forbidden}")
        meta = json.loads((Path(self.gpr["artifact_dir"]) / "metadata.json").read_text(encoding="utf-8"))
        self.assertIn("not_for_production", meta)
        self.assertTrue(meta["never_released"])
        self.assertEqual(meta["hardware"], "NOT_RELEASED")
        for token in ("AC_LOSS", "THERMAL", "COUPLED_BARREL", "MANUFACTURING"):
            self.assertIn(token, meta["scope_forbidden"])


class TestSyntheticIsolatedPipeline(DataLabTestBase):
    """Isolated synthetic fixture (SYNTHETIC_TEST_ONLY) exercising other algorithms quickly."""

    def test_ridge_gbdt_and_optional_boosters_on_synthetic_fixture(self):
        root = self.make_fixture_project(clean_fixture_specs(), "synth")
        lab = DataLab(self.tmp / "ws_synth", project_root=root)
        lab.import_existing_sources()
        ds = lab.build_via_dataset()
        self.assertEqual(ds["status"], "READY")
        results = {}
        for algo in ("ridge", "gbdt", "xgboost", "lightgbm"):
            res = lab.train_model(algo, seed=3, quick=True, notes="SYNTHETIC_TEST_ONLY fixture unit test")
            results[algo] = res
            self.assertStrictJson(res)
            if res["status"] == "ALGORITHM_UNAVAILABLE":
                continue
            self.assertEqual(res["status"], "OK", res)
            self.assertIn(res["model_status"], ALLOWED_STATUSES)
            self.assertTrue((Path(res["artifact_dir"]) / "model.joblib").exists())
            # Prediction stays domain-gated even on synthetic-trained model
            sample = [s for s in ds["samples"] if s["split"] == "TEST"][0]
            pred = lab.predict(res["version"], raw_params=sample["params"])
            self.assertStrictJson(pred)
            self.assertIn("use_model", pred)
            if pred.get("use_model"):
                self.assertIsInstance(pred["prediction"], float)
        self.assertEqual(lab.stats()["models"]["data_lab"], len([r for r in results.values() if r["status"] == "OK"]))
        # Production workspace untouched by test fixtures
        prod_db = REPO_ROOT / "artifacts" / "v1_studio" / "data_lab" / "research.sqlite"
        self.assertFalse(prod_db.exists() and str(self.tmp) in str(prod_db))


if __name__ == "__main__":
    unittest.main()
