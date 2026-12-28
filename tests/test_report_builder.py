"""Tests for the dynamic acceptance-status logic in scripts/build_report.py.

These tests use temporary directories and synthetic database/evaluation/DRC/log
fixtures only.  They never run scripts/build_report.py main(), so the delivered
report, validation record and manifest are not overwritten.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.experiments.store import SimulationStore  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("pmdos_build_report", ROOT / "scripts" / "build_report.py")
br = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(br)


def _write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


TEST_PREDS = [
    {"sample_id": "sample-test-1-kg", "group_id": "g_test", "actual": 1.0, "predicted": 1.01},
    {"sample_id": "sample-test-2-kg", "group_id": "g_test", "actual": 1.2, "predicted": 1.19},
    {"sample_id": "sample-test-3-kg", "group_id": "g_test", "actual": 1.4, "predicted": 1.41},
]
VERIFY2_PREDS = [
    {"sample_id": "sample-verify2-1-kg", "group_id": "g_test", "actual": 1.0, "predicted": 1.02},
    {"sample_id": "sample-verify2-2-kg", "group_id": "g_test", "actual": 1.2, "predicted": 1.18},
    {"sample_id": "sample-verify2-3-kg", "group_id": "g_test", "actual": 1.4, "predicted": 1.42},
]

_GEOM_PARAMS = {
    "n_rows": 3,
    "n_cols": 2,
    "n_vias": 6,
    "pattern": "staggered",
    "pitch_x_mm": 1.2,
    "pitch_y_mm": 1.2,
    "finished_diameter_mm": 0.3,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 4.0,
    "copper_thickness_um": 35.0,
    "edge_margin_mm": 1.2,
    "temp_c": 20.0,
    "family": "r3_staggered",
}


def _make_model_repo(
    tmp: str,
    *,
    status: str = "CANDIDATE",
    version: str = "v001",
    model_id: str = "m-test",
    test_preds: list[dict] | None = None,
    verify2_preds: list[dict] | None = None,
    test_in_domain: list[bool] | None = None,
    verify2_in_domain: list[bool] | None = None,
    stored_test_override: dict | None = None,
    training_sample_ids: list[str] | None = None,
    training_groups: list[str] | None = None,
) -> tuple[Path, Path]:
    root = Path(tmp)
    db_path = root / "databases" / "simulation_factory.sqlite"
    store = SimulationStore(db_path)
    test_preds = test_preds if test_preds is not None else [dict(p) for p in TEST_PREDS]
    verify2_preds = verify2_preds if verify2_preds is not None else [dict(p) for p in VERIFY2_PREDS]

    samples = [("FIT", "sample-fit-1-kg")]
    samples += [("TEST", p["sample_id"]) for p in test_preds]
    samples += [("VERIFY2", p["sample_id"]) for p in verify2_preds]
    for split, sample_id in samples:
        run_id = f"run-{sample_id}"
        store.upsert_run(
            {
                "run_id": run_id,
                "project_id": "TEST-PROJECT",
                "tier": "L2_FEMM_2D",
                "solver": "FEMM_CURRENT_FLOW",
                "status": "PASSED",
                "converged": True,
                "settings_json": {"metrics": {"kcl_via_residual_rel": 1e-12, "i_in_residual_rel": 1e-12}},
                "mesh_json": {"reported_nodes": 1000, "reported_elements": 2000},
                "artifact_dir": str(root / "runs" / run_id),
            }
        )
        store.add_samples(
            [
                {
                    "sample_id": sample_id,
                    "run_id": run_id,
                    "tier": "L2_FEMM_2D",
                    "solver": "FEMM_CURRENT_FLOW",
                    "target_name": "geometry_factor_total",
                    "target_value": 1.35,
                    "features_json": {"f1": 0.5},
                    "params_json": dict(_GEOM_PARAMS),
                    "group_id": "g_test",
                    "split": split,
                }
            ]
        )

    artifact_dir = root / "artifacts" / "models" / model_id / version
    artifact_dir.mkdir(parents=True, exist_ok=True)
    recomputed_test = br.recompute_regression_metrics(test_preds)
    recomputed_v2 = br.recompute_regression_metrics(verify2_preds)
    stored_test = dict(stored_test_override) if stored_test_override is not None else dict(recomputed_test)
    stored_v2 = dict(recomputed_v2)
    test_dom = test_in_domain if test_in_domain is not None else [True] * len(test_preds)
    v2_dom = verify2_in_domain if verify2_in_domain is not None else [True] * len(verify2_preds)
    n_in_v2 = sum(1 for x in v2_dom if x)
    metadata = {
        "model_id": model_id,
        "version": version,
        "model_type": "gpr",
        "feature_names": ["f1"],
        "training_sample_ids": training_sample_ids if training_sample_ids is not None else ["sample-fit-1-kg"],
        "training_groups": training_groups if training_groups is not None else ["g_train"],
        "test_groups": ["g_test"],
        "test_sample_ids": [p["sample_id"] for p in test_preds],
        "applicability_domain": {"feature_std": {"f1": 0.0}, "outside_z_limit": 1.0},
        "status_scope": "test fixture only",
    }
    _write_json(artifact_dir / "metadata.json", metadata)
    _write_json(
        artifact_dir / "evaluation.json",
        {
            "model_id": model_id,
            "version": version,
            "selected_model_type": "gpr",
            "test_metrics_independent": stored_test,
            "test_predictions": test_preds,
            "test_applicability": {"in_domain": test_dom},
        },
    )
    _write_json(
        artifact_dir / "evaluation_verify2.json",
        {
            "model_id": model_id,
            "version": version,
            "split": "VERIFY2",
            "metrics": stored_v2,
            "domain_coverage": n_in_v2 / len(v2_dom),
            "n_in_domain": n_in_v2,
            "n_out_of_domain": len(v2_dom) - n_in_v2,
            "all_in_domain": n_in_v2 == len(v2_dom),
            "predictions": verify2_preds,
            "applicability": {"in_domain": v2_dom},
        },
    )
    store.upsert_model(
        {
            "model_id": model_id,
            "version": version,
            "target_name": "geometry_factor_total",
            "model_type": "gpr",
            "status": status,
            "metrics_json": {"test": stored_test, "verify2": stored_v2},
            "validation_json": {},
            "data_hash": "test-fixture",
            "artifact_dir": str(artifact_dir),
            "notes": "synthetic test fixture",
        }
    )
    return root, artifact_dir


class TestReportBuilderStatusLogic(unittest.TestCase):
    # ------------------------------------------------------------------ version
    def test_version_parsing_consistent_mismatch_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_text(root / "pyproject.toml", '[project]\nname = "x"\nversion = "9.9.9"\n')
            _write_text(root / "src" / "planarmag" / "__init__.py", '__version__ = "9.9.9"\n')
            res = br.parse_project_version(root)
            self.assertTrue(res["consistent"])
            self.assertEqual(res["version"], "9.9.9")
            self.assertEqual(res["status"], "VERIFIED")

            _write_text(root / "src" / "planarmag" / "__init__.py", '__version__ = "1.0.0"\n')
            res = br.parse_project_version(root)
            self.assertFalse(res["consistent"])
            self.assertEqual(res["status"], "FAILED")

            (root / "pyproject.toml").unlink()
            res = br.parse_project_version(root)
            self.assertEqual(res["status"], "UNVERIFIED")

    # ------------------------------------------------------------------ tests log
    def test_test_log_only_complete_ran_ok_counts_as_pass(self):
        complete = (
            "test_a (test_mod.TestX.test_a) ... ok\n"
            "test_b (test_mod.TestX.test_b) ... ok\n"
            "----------------------------------------------------------------------\n"
            "Ran 2 tests in 0.123s\n\nOK\n"
        )
        res = br.parse_test_log_text(complete, "log")
        self.assertTrue(res["available"])
        self.assertTrue(res["ok"])
        self.assertTrue(res["complete_format"])
        self.assertEqual(res["ran"], 2)
        self.assertEqual(res["status"], "VERIFIED")
        self.assertEqual(res["modules"]["test_mod"]["passed"], 2)

        truncated = "test_a (test_mod.TestX.test_a) ... ok\nRan 2 tests in 0.123s\n\nOK\n"
        res = br.parse_test_log_text(truncated, "log")
        self.assertFalse(res["complete_format"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "UNVERIFIED")

        failed = (
            "test_a (test_mod.TestX.test_a) ... ok\n"
            "test_b (test_mod.TestX.test_b) ... FAIL\n"
            "----------------------------------------------------------------------\n"
            "Ran 2 tests in 0.200s\n\nFAILED (failures=1)\n"
        )
        res = br.parse_test_log_text(failed, "log")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "FAILED")
        self.assertIn("test_b", res["failed_tests"])

        no_ran = "test_a (test_mod.TestX.test_a) ... ok\nOK\n"
        res = br.parse_test_log_text(no_ran, "log")
        self.assertEqual(res["status"], "UNVERIFIED")
        self.assertFalse(res["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            res = br.parse_test_log(Path(tmp) / "missing.txt")
            self.assertFalse(res["available"])
            self.assertEqual(res["status"], "UNVERIFIED")
            self.assertFalse(res["ok"])

    # ------------------------------------------------------------------ metrics
    def test_recompute_metrics_and_tampered_stored_metrics_detected(self):
        preds = [dict(p) for p in TEST_PREDS]
        m = br.recompute_regression_metrics(preds)
        self.assertEqual(m["n"], 3)
        self.assertAlmostEqual(m["mae"], 0.01, places=12)
        self.assertAlmostEqual(m["max_abs_rel_error_pct"], 1.0, places=9)  # 0.01/1.0 * 100
        self.assertAlmostEqual(m["mape_pct"], (1.0 + 0.01 / 1.2 * 100 + 0.01 / 1.4 * 100) / 3, places=9)
        self.assertTrue(m["r2"] > 0.99)

        self.assertEqual(br.compare_metrics(m, dict(m)), [])
        tampered = dict(m)
        tampered["r2"] = 0.5
        mismatches = br.compare_metrics(m, tampered)
        self.assertEqual([x["key"] for x in mismatches], ["r2"])

        payload = {
            "split": "TEST",
            "test_predictions": preds,
            "test_metrics_independent": tampered,
            "test_applicability": {"in_domain": [True, True, True]},
        }
        assessed = br.assess_evaluation_payload(payload, "test")
        self.assertTrue(assessed["available"])
        self.assertFalse(assessed["metrics_consistent"])
        self.assertFalse(assessed["consistent"])
        self.assertEqual(assessed["domain_recomputed"], 1.0)

        # domain mismatch is also detected from predictions/applicability, not trusted from stored field
        payload2 = {
            "split": "VERIFY2",
            "predictions": VERIFY2_PREDS,
            "metrics": br.recompute_regression_metrics(VERIFY2_PREDS),
            "domain_coverage": 1.0,
            "n_in_domain": 3,
            "n_out_of_domain": 0,
            "all_in_domain": True,
            "applicability": {"in_domain": [True, False, False]},
        }
        assessed2 = br.assess_evaluation_payload(payload2, "verify2")
        self.assertAlmostEqual(assessed2["domain_recomputed"], 1 / 3)
        self.assertFalse(assessed2["domain_consistent"])
        self.assertTrue(assessed2["domain_mismatches"])
        self.assertFalse(assessed2["consistent"])

    # ------------------------------------------------------------------ DRC
    def test_kicad_drc_not_clean_is_failed_and_mismatch_detected(self):
        raw_dirty = {
            "violations": [
                {"type": "copper_edge_clearance", "severity": "error"},
                {"type": "via_dangling", "severity": "warning"},
            ],
            "unconnected_items": [{"type": "unconnected_items"}],
            "schematic_parity": [],
            "source": "synthetic.kicad_pcb",
        }
        cap_matching = {"kicad": {"drc_clean": False, "drc": {"violation_count": 2, "unconnected_count": 1, "drc_clean": False}}}
        res = br.assess_kicad_drc(raw_dirty, cap_matching)
        self.assertTrue(res["available"])
        self.assertFalse(res["drc_clean"])
        self.assertEqual(res["violation_count"], 2)
        self.assertEqual(res["unconnected_count"], 1)
        self.assertTrue(res["report_consistent"])
        self.assertEqual(res["status"], "FAILED")
        self.assertEqual(res["severity_counts"], {"error": 1, "warning": 1})

        raw_clean = {"violations": [], "unconnected_items": [], "schematic_parity": []}
        res = br.assess_kicad_drc(raw_clean, cap_matching)
        self.assertTrue(res["drc_clean"])
        self.assertFalse(res["report_consistent"])
        self.assertEqual(res["status"], "FAILED")
        self.assertTrue(res["mismatches"])

        cap_clean = {"kicad": {"drc_clean": True, "drc": {"violation_count": 0, "unconnected_count": 0, "drc_clean": True}}}
        res = br.assess_kicad_drc(raw_clean, cap_clean)
        self.assertTrue(res["drc_clean"])
        self.assertTrue(res["report_consistent"])
        self.assertEqual(res["status"], "VERIFIED")

        res = br.assess_kicad_drc(None, cap_clean)
        self.assertFalse(res["available"])
        self.assertEqual(res["status"], "UNVERIFIED")

    # ------------------------------------------------------------------ manifest
    def test_manifest_verification_detects_hash_mismatch_and_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_text(root / "a.txt", "alpha\n")
            _write_text(root / "b.txt", "beta\n")
            entries = br.build_manifest_entries(root, ["a.txt", "b.txt"])
            self.assertTrue(entries["a.txt"]["exists"])
            self.assertEqual(len(entries["a.txt"]["sha256"]), 64)
            verification = br.verify_manifest_entries(root, entries)
            self.assertEqual(verification["status"], "VERIFIED")
            self.assertEqual(verification["checked"], 2)
            self.assertEqual(verification["missing"], [])
            self.assertEqual(verification["mismatched"], [])

            _write_text(root / "b.txt", "tampered\n")
            verification = br.verify_manifest_entries(root, entries)
            self.assertEqual(verification["status"], "FAILED")
            self.assertEqual(verification["mismatched"], ["b.txt"])
            self.assertEqual(verification["missing"], [])

            (root / "a.txt").unlink()
            verification = br.verify_manifest_entries(root, entries)
            self.assertEqual(verification["status"], "FAILED")
            self.assertEqual(verification["missing"], ["a.txt"])

            missing_entries = br.build_manifest_entries(root, ["a.txt"])
            self.assertFalse(missing_entries["a.txt"]["exists"])
            self.assertIsNone(missing_entries["a.txt"]["sha256"])

    # ------------------------------------------------------------------ duplicates
    def test_duplicate_design_detection_cross_split_and_train_eval(self):
        base = dict(_GEOM_PARAMS)
        samples = [
            {"sample_id": "v-off-5", "split": "VERIFY", "run_id": "r1", "params": dict(base), "target_value": 1.3464583},
            # same physics, different identity/label fields and int/float spelling -> still duplicate
            {"sample_id": "v2-off-2", "split": "VERIFY2", "run_id": "r2", "params": {**base, "n_rows": 3.0, "family": "other-label"}, "target_value": 1.3464583},
            {"sample_id": "fit-1", "split": "FIT", "run_id": "r3", "params": {**base, "pitch_x_mm": 1.0}, "target_value": 1.1},
            {"sample_id": "test-1", "split": "TEST", "run_id": "r4", "params": {**base, "pitch_x_mm": 1.0}, "target_value": 1.1},
            {"sample_id": "fit-2", "split": "FIT", "run_id": "r5", "params": {**base, "n_cols": 4}, "target_value": 1.4},
            {"sample_id": "fit-3", "split": "FIT", "run_id": "r6", "params": {**base, "n_cols": 4}, "target_value": 1.4},
            {"sample_id": "solo", "split": "VAL", "run_id": "r7", "params": {**base, "n_cols": 5}, "target_value": 1.5},
        ]
        res = br.detect_duplicate_designs(samples)
        self.assertEqual(res["duplicate_group_count"], 3)
        self.assertEqual(res["cross_split_group_count"], 2)
        self.assertEqual(res["within_split_group_count"], 1)
        self.assertEqual(res["train_eval_group_count"], 1)
        self.assertEqual(res["verify2_overlap_group_count"], 1)
        self.assertEqual(res["same_target_cross_split_group_count"], 2)
        group_splits = {tuple(g["splits"]) for g in res["groups"]}
        self.assertIn(("VERIFY", "VERIFY2"), group_splits)
        self.assertIn(("FIT", "TEST"), group_splits)
        self.assertEqual(br.detect_duplicate_designs([{"sample_id": "x", "split": "FIT", "params": {}}])["duplicate_group_count"], 0)

    # ------------------------------------------------------------------ models
    def test_model_candidate_status_is_not_reported_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = _make_model_repo(
                tmp,
                status="CANDIDATE",
                verify2_in_domain=[True, False, False],
            )
            models = br.assess_models(root, br.assess_database(root))
            self.assertTrue(models["available"])
            self.assertEqual(models["statuses"], {"v001": "CANDIDATE"})
            self.assertNotEqual(models["status"], "VERIFIED")
            self.assertEqual(models["status"], "UNVERIFIED")
            self.assertEqual(models["released_versions"], [])
            entry = models["models"]["v001"]
            self.assertEqual(entry["status"], "CANDIDATE")
            self.assertFalse(entry["gate"]["pass"])
            self.assertAlmostEqual(entry["evaluations"]["verify2"]["domain_recomputed"], 1 / 3)
            self.assertTrue(any("VERIFY2 domain coverage" in r for r in entry["gate"]["reasons"]))
            self.assertTrue(entry["evaluations"]["test"]["metrics_consistent"])
            self.assertTrue(entry["evaluations"]["verify2"]["metrics_consistent"])

    def test_model_released_with_tampered_metrics_is_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tampered = dict(br.recompute_regression_metrics(TEST_PREDS))
            tampered["r2"] = 0.5  # stored/DB metric no longer matches predictions
            root, _ = _make_model_repo(tmp, status="RELEASED_RESEARCH", stored_test_override=tampered)
            models = br.assess_models(root, br.assess_database(root))
            self.assertEqual(models["status"], "FAILED")
            entry = models["models"]["v001"]
            self.assertFalse(entry["evaluations"]["test"]["metrics_consistent"])
            self.assertEqual([m["key"] for m in entry["evaluations"]["test"]["metric_mismatches"]], ["r2"])
            self.assertTrue(models["consistency_issues"])

    def test_model_released_consistent_passes_and_leakage_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = _make_model_repo(tmp, status="RELEASED_RESEARCH")
            models = br.assess_models(root, br.assess_database(root))
            self.assertEqual(models["status"], "VERIFIED")
            self.assertEqual(models["released_versions"], ["v001"])
            self.assertTrue(models["leakage_ok"])
            entry = models["models"]["v001"]
            self.assertTrue(entry["gate"]["pass"])
            self.assertEqual(entry["evaluations"]["test"]["domain_recomputed"], 1.0)
            self.assertEqual(entry["evaluations"]["verify2"]["domain_recomputed"], 1.0)
            self.assertTrue(entry["evaluations"]["test"]["metrics_consistent"])
            self.assertTrue(entry["evaluations"]["verify2"]["metrics_consistent"])

        with tempfile.TemporaryDirectory() as tmp:
            root, _ = _make_model_repo(
                tmp,
                status="RELEASED_RESEARCH",
                training_sample_ids=["sample-fit-1-kg", "sample-verify2-1-kg"],
            )
            models = br.assess_models(root, br.assess_database(root))
            self.assertEqual(models["status"], "FAILED")
            self.assertFalse(models["leakage_ok"])
            self.assertFalse(models["models"]["v001"]["leakage"]["ok"])
            self.assertTrue(any("data leakage" in i for i in models["consistency_issues"]))

    # ------------------------------------------------------------------ full check builder
    def test_validation_checks_do_not_mark_failed_drc_as_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            drc_raw = {
                "violations": [{"type": "copper_edge_clearance", "severity": "error"}],
                "unconnected_items": [],
                "schematic_parity": [],
                "source": "synthetic.kicad_pcb",
            }
            cap = {
                "host": {"python": "3.13 test"},
                "matlab": {},
                "femm": {},
                "maxwell": {"live_solve_executed": False},
                "plecs": {"live_simulation_executed": False},
                "kicad": {
                    "capability_status": "VERIFIED_TEST",
                    "live_board_build": {"saved": True},
                    "drc": {"violation_count": 1, "unconnected_count": 0, "drc_clean": False},
                    "drc_clean": False,
                },
                "zotero": {},
            }
            log_text = (
                "test_headless (test_kicad_integration.TestKiCad.test_headless) ... ok\n"
                "----------------------------------------------------------------------\n"
                "Ran 1 test in 0.010s\n\nOK\n"
            )
            ctx = {
                "version": {"pyproject_version": "9.9.9", "init_version": "9.9.9", "version": "9.9.9", "consistent": True, "status": "VERIFIED", "errors": []},
                "db": {"available": False, "exists": False, "integrity_ok": False, "tables": [], "counts": {}, "by_tier": {}, "by_split": {}, "l2": {}, "duplicates": {}, "models": [], "active_rounds": [], "geometry_samples": [], "errors": ["missing"]},
                "models": {"status": "UNVERIFIED", "available": False, "target_version": None, "models": {}, "statuses": {}, "released_versions": [], "leakage_ok": None, "consistency_issues": [], "reasons": ["db unavailable"]},
                "kicad_drc": br.assess_kicad_drc(drc_raw, cap),
                "capability": cap,
                "tests": br.parse_test_log_text(log_text, "artifacts/test_log.txt"),
                "benchmark": {"status": "UNVERIFIED"},
                "literature": {"status": "UNVERIFIED"},
                "mesh": {"status": "UNVERIFIED"},
                "layout": {"status": "UNVERIFIED"},
                "active_rounds": {"status": "UNVERIFIED"},
                "factory_consistency": {"available": False},
                "raw": {},
            }
            checks = br.build_validation_checks(root, ctx, key_paths=[])
            self.assertEqual(len(checks), 20)
            by_id = {c["id"]: c for c in checks}
            for c in checks:
                self.assertIn(c["status"], br.VALID_STATUSES)
                self.assertIn("measured", c)
                self.assertIn("evidence", c)
            self.assertEqual(by_id["V01-10"]["status"], "FAILED")
            self.assertIs(by_id["V01-10"]["measured"]["drc_clean"], False)
            self.assertEqual(by_id["V01-10"]["measured"]["violation_count"], 1)
            self.assertEqual(by_id["V01-20"]["status"], "UNVERIFIED")
            self.assertEqual(br.compute_overall_status(checks, []), "FAILED")
            self.assertEqual(br.compute_overall_status([{"id": "X", "status": "FAILED"}], []), "FAILED")
            self.assertNotEqual(br.compute_overall_status([{"id": "X", "status": "FAILED"}], [{"id": "KI", "status": "CLOSED"}]), "VERIFIED")

    def test_known_issues_expose_duplicates_and_verify2_points_open(self):
        # Use synthetic context: duplicate group + VERIFY2 count mismatch -> issues must be OPEN, not CLOSED/hidden
        dups = br.detect_duplicate_designs(
            [
                {"sample_id": "a", "split": "VERIFY", "run_id": "r1", "params": dict(_GEOM_PARAMS), "target_value": 1.0},
                {"sample_id": "b", "split": "VERIFY2", "run_id": "r2", "params": dict(_GEOM_PARAMS), "target_value": 1.0},
            ]
        )
        ctx = {
            "db": {
                "available": True,
                "integrity_ok": True,
                "duplicates": dups,
                "geometry_samples": [
                    {"sample_id": "t1", "split": "TEST", "group_id": "g"},
                    {"sample_id": "t2", "split": "TEST", "group_id": "g"},
                    {"sample_id": "v1", "split": "VERIFY2", "group_id": "g"},
                    {"sample_id": "v2", "split": "VERIFY2", "group_id": "g"},
                ],
            },
            "models": {
                "target_version": "v9",
                "models": {
                    "v9": {
                        "status": "RELEASED_RESEARCH",
                        "evaluations": {
                            "verify2": {"available": True, "n_predictions": 5, "metrics_stored": {"n": 5}, "domain_recomputed": 1.0},
                            "verify": {"domain_recomputed": 1.0},
                            "test": {"available": True},
                        },
                        "metadata": {"constant_features": ["inlet_over_width"], "training_param_values": {"finished_diameter_mm": [0.3], "n_rows": [1.0, 3.0]}},
                    }
                },
            },
            "kicad_drc": {"available": True, "drc_clean": False, "violation_count": 2, "unconnected_count": 1, "report_consistent": True, "severity_counts": {}, "mismatches": []},
            "tests": {"status": "VERIFIED", "available": True},
            "version": {"consistent": True},
            "factory_consistency": {"available": True, "consistent": True},
            "mesh": {"status": "VERIFIED"},
            "layout": {"status": "VERIFIED"},
            "active_rounds": {"status": "VERIFIED", "issues": []},
        }
        issues = {i["id"]: i for i in br.build_known_issues(ctx)}
        self.assertEqual(issues["KI-01"]["status"], "OPEN")
        self.assertEqual(issues["KI-01"]["measured"]["cross_split_group_count"], 1)
        self.assertEqual(issues["KI-02"]["status"], "OPEN")
        self.assertEqual(issues["KI-02"]["measured"]["db_verify2_samples"], 2)
        self.assertEqual(issues["KI-02"]["measured"]["evaluation_predictions"], 5)
        self.assertEqual(issues["KI-02"]["severity"], "HIGH")  # DB/evaluation count mismatch must stay OPEN/HIGH
        self.assertEqual(issues["KI-04"]["status"], "OPEN")
        self.assertEqual(issues["KI-04"]["measured"]["violation_count"], 2)
        self.assertEqual(issues["KI-05"]["status"], "OPEN")
        self.assertEqual(issues["KI-05"]["measured"]["constant_features"], ["inlet_over_width"])

    # ------------------------------------------------------------------ figure captions
    def test_active_round_caption_reflects_candidate_rejection_not_release(self):
        from planarmag.reporting.factory_figures import build_active_round_caption

        summary = {"active_round": {"selected": [{"predicted_k": 1.0, "actual_k_geom": 1.1}]}}
        models = [
            {"version": "v001", "status": "CANDIDATE", "test_r2": -0.35, "gate_pass": False, "gate_reasons": ["TEST accuracy check failed"]},
            {
                "version": "v002",
                "status": "CANDIDATE",
                "test_r2": 0.9983,
                "verify2_r2": 0.9952,
                "verify_domain_coverage": 0.0,
                "verify_n_in_domain": 0,
                "verify_n_total": 5,
                "gate_pass": False,
                "gate_reasons": ["VERIFY2 domain coverage 0.20 < 1.00"],
            },
            {"version": "v003", "status": "RELEASED_RESEARCH", "test_r2": 0.9986, "verify2_r2": 0.9941, "gate_pass": True, "test_domain_coverage": 1.0, "verify2_domain_coverage": 1.0},
        ]
        caption = "\n".join(build_active_round_caption(summary, models, source_model_version="v001"))
        self.assertIn("v002 CANDIDATE", caption)
        self.assertIn("VERIFY-A domain 0/5", caption)
        self.assertNotIn("v002 GPR to pass TEST + untouched VERIFY", caption)
        self.assertIn("RELEASED_RESEARCH: v003", caption)

        no_release = [{"version": "v002", "status": "CANDIDATE", "test_r2": 0.99, "gate_pass": False, "gate_reasons": ["FAILED"]}]
        caption2 = "\n".join(build_active_round_caption(summary, no_release, source_model_version="v001"))
        self.assertIn("No model has status RELEASED_RESEARCH", caption2)
        self.assertNotIn("RELEASED_RESEARCH: v002", caption2)


if __name__ == "__main__":
    unittest.main()
