"""Tests for the independent read-only delivery audit (scripts/audit_delivery.py).

The tests use small synthetic project roots in temporary directories for all
tamper/duplicate scenarios, so they never modify the real database or model
artifacts.  One additional test copies the real SQLite database to a temporary
file and runs the audit against it strictly read-only to check the output schema
and that the copied database is byte-identical before/after.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_delivery.py"
REAL_DB = ROOT / "databases" / "simulation_factory.sqlite"
REAL_MANIFEST = ROOT / "artifacts" / "DELIVERY_MANIFEST.json"
REAL_REPORT = ROOT / "artifacts" / "V0_1_RUN_REPORT.md"

_spec = importlib.util.spec_from_file_location("audit_delivery_under_test", SCRIPT)
audit = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules[_spec.name] = audit
_spec.loader.exec_module(audit)


# ---------------------------------------------------------------------------
# Synthetic fixture helpers
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
CREATE TABLE runs (
  run_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  solver TEXT NOT NULL,
  solver_version TEXT,
  physics TEXT,
  status TEXT NOT NULL,
  converged INTEGER NOT NULL DEFAULT 0,
  geometry_version TEXT,
  material_version TEXT,
  operating_point_version TEXT,
  geometry_hash TEXT,
  settings_json TEXT,
  mesh_json TEXT,
  source TEXT,
  artifact_dir TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE samples (
  sample_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  solver TEXT NOT NULL,
  target_name TEXT NOT NULL,
  target_value REAL NOT NULL,
  target_unit TEXT,
  features_json TEXT NOT NULL,
  params_json TEXT NOT NULL,
  group_id TEXT,
  split TEXT NOT NULL DEFAULT 'UNASSIGNED',
  source TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES runs(run_id)
);
CREATE TABLE models (
  model_id TEXT NOT NULL,
  version TEXT NOT NULL,
  target_name TEXT NOT NULL,
  model_type TEXT NOT NULL,
  status TEXT NOT NULL,
  metrics_json TEXT,
  validation_json TEXT,
  data_hash TEXT,
  artifact_dir TEXT,
  notes TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(model_id, version)
);
CREATE TABLE active_rounds (
  round_id TEXT PRIMARY KEY,
  target_name TEXT NOT NULL,
  model_id TEXT,
  model_version TEXT,
  acquisition TEXT,
  budget INTEGER,
  selected_json TEXT,
  status TEXT,
  created_at TEXT NOT NULL
);
"""


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _base_params(**overrides):
    params = {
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
        "edge_margin_mm": 1.2,
        "copper_thickness_um": 35.0,
        "temp_c": 20.0,
        "family": "r3_staggered",
    }
    params.update(overrides)
    params["n_vias"] = int(params["n_rows"]) * int(params["n_cols"])
    return params


def _femm_raw_payload(params: dict, currents: list[float]) -> tuple[dict, float]:
    """Build a synthetic FEMM raw JSON consistent with its via currents."""
    n = len(currents)
    sum_via = math.fsum(currents)
    sum_i2 = math.fsum(x * x for x in currents)
    i_total = 1.0
    i_in = sum_via
    sharing = n * sum_i2 / (sum_via * sum_via)
    p_sheet = 0.000451
    r_via = 0.0010806
    r_sheet_ideal = 0.0003694
    r_total_ideal = r_sheet_ideal + r_via / n
    r_sheet_eff = p_sheet / (i_in * i_in)
    r_barrel_eff = r_via * sharing / n
    r_total_eff = r_sheet_eff + r_barrel_eff
    k_geom = r_total_eff / r_total_ideal
    kcl_res = abs(i_in - sum_via) / abs(i_total)
    mean_via = sum_via / n
    std_via = math.sqrt(sum((x - mean_via) ** 2 for x in currents) / n)
    coupon = {
        "coupon_id": "synthetic",
        "n_rows": int(params["n_rows"]),
        "n_cols": int(params["n_cols"]),
        "pitch_x_m": float(params["pitch_x_mm"]) * 1e-3,
        "pitch_y_m": float(params["pitch_y_mm"]) * 1e-3,
        "finished_diameter_m": float(params["finished_diameter_mm"]) * 1e-3,
        "plating_thickness_m": float(params["plating_um"]) * 1e-6,
        "barrel_length_m": float(params["barrel_length_mm"]) * 1e-3,
        "inlet_length_m": float(params["inlet_length_mm"]) * 1e-3,
        "pad_width_m": float(params["pad_width_mm"]) * 1e-3,
        "edge_margin_m": float(params["edge_margin_mm"]) * 1e-3,
        "copper_thickness_m": float(params["copper_thickness_um"]) * 1e-6,
        "pattern": params["pattern"],
        "total_current_a": i_total,
        "rho_ohm_m": 1.724e-8,
        "temp_c": float(params["temp_c"]),
        "mesh_size_m": 0.00015,
        "arc_max_deg": 12.0,
        "precision": 1e-9,
        "min_angle_deg": 25.0,
    }
    raw = {
        "status": "PASSED",
        "converged": True,
        "solver": "FEMM current-flow (synthetic unit test)",
        "solver_version": "synthetic",
        "physics": "synthetic DC conduction",
        "tier": "L2_FEMM_2D",
        "coupon": coupon,
        "geometry": {"length_x_mm": 5.0, "width_y_mm": float(params["pad_width_mm"]), "holes": []},
        "settings": {"frequency_hz": 0.0, "temp_c": float(params["temp_c"])},
        "problem_info": [0, 0, 0.0, 0.0],
        "mesh": {"reported_nodes": 100, "reported_elements": 200},
        "analytical": {
            "n_vias": float(n),
            "via_barrel_area_m2": 2.55e-8,
            "single_via_r_dc_ohm": r_via,
            "r_sheet_ideal_ohm": r_sheet_ideal,
            "r_barrel_ideal_equal_share_ohm": r_via / n,
            "r_total_ideal_equal_share_ohm": r_total_ideal,
        },
        "metrics": {
            "p_sheet_w": p_sheet,
            "i_total_a": i_total,
            "i_in_a": i_in,
            "i_in_residual_rel": abs(i_in - i_total) / i_total,
            "kcl_via_residual_rel": kcl_res,
            "sum_via_current_a": sum_via,
            "via_current_mean_a": mean_via,
            "via_current_min_a": min(currents),
            "via_current_max_a": max(currents),
            "via_current_std_a": std_via,
            "via_current_max_over_mean": max(currents) / mean_via,
            "via_current_min_over_mean": min(currents) / mean_via,
            "sharing_factor": sharing,
            "r_sheet_eff_ohm": r_sheet_eff,
            "r_sheet_ideal_ohm": r_sheet_ideal,
            "geometry_factor_sheet": r_sheet_eff / r_sheet_ideal,
            "r_barrel_eff_ohm": r_barrel_eff,
            "r_barrel_ideal_ohm": r_via / n,
            "r_total_eff_ohm": r_total_eff,
            "r_total_ideal_ohm": r_total_ideal,
            "geometry_factor_total": k_geom,
            "single_via_r_dc_ohm": r_via,
            "via_barrel_area_m2": 2.55e-8,
            "elapsed_s": 0.01,
        },
        "via_currents_a": list(currents),
        "holes": [[0, c, 3.0 + c, 2.0] for c in range(n)],
        "artifacts": {},
        "limitations": ["synthetic unit-test fixture; not a real solver result"],
    }
    return raw, k_geom


def _insert_femm_case(
    con: sqlite3.Connection,
    root: Path,
    *,
    sample_id: str,
    run_id: str,
    split: str,
    params: dict,
    currents: list[float],
) -> float:
    case_name = run_id.removeprefix("femm-")
    art_dir = root / "artifacts" / "data_factory" / "femm_initial" / case_name
    art_dir.mkdir(parents=True, exist_ok=True)
    raw, k_geom = _femm_raw_payload(params, currents)
    fec_path = art_dir / f"{case_name}.fec"
    anc_path = art_dir / f"{case_name}.anc"
    _write_text(fec_path, f"synthetic fec {case_name}\n")
    _write_text(anc_path, f"synthetic anc {case_name}\n")
    raw["artifacts"] = {
        "femm_input": str(fec_path),
        "femm_solution": str(anc_path),
        "femm_input_sha256": _sha(fec_path),
        "femm_solution_sha256": _sha(anc_path),
    }
    _write_json(art_dir / f"{case_name}.json", raw)
    created = "2026-01-01T00:00:00+00:00"
    con.execute(
        "INSERT INTO runs(run_id, project_id, tier, solver, solver_version, physics, status, converged, "
        "geometry_version, material_version, operating_point_version, geometry_hash, settings_json, mesh_json, "
        "source, artifact_dir, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id,
            "SYNTHETIC",
            "L2_FEMM_2D",
            "FEMM_CURRENT_FLOW",
            "synthetic",
            "synthetic DC conduction",
            "PASSED",
            1,
            "synth-geom",
            "synth-mat",
            "synth-op",
            "0" * 64,
            json.dumps({"metrics": raw["metrics"]}),
            json.dumps({"reported_nodes": 100, "reported_elements": 200}),
            "synthetic unit test fixture (not a real solver result)",
            str(art_dir),
            created,
        ),
    )
    features = audit.features_from_params(params)
    con.execute(
        "INSERT INTO samples(sample_id, run_id, tier, solver, target_name, target_value, target_unit, "
        "features_json, params_json, group_id, split, source, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            sample_id,
            run_id,
            "L2_FEMM_2D",
            "FEMM_CURRENT_FLOW",
            "geometry_factor_total",
            k_geom,
            "1",
            json.dumps(features),
            json.dumps(params),
            params["family"],
            split,
            "synthetic unit test fixture",
            created,
        ),
    )
    return k_geom


def _pred_record(sample_id: str, params: dict, actual: float, predicted: float) -> dict:
    abs_err = abs(predicted - actual)
    rel_pct = abs_err / max(abs(actual), 1e-15) * 100.0
    return {
        "sample_id": sample_id,
        "group_id": params["family"],
        "design": {k: params[k] for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")},
        "actual": actual,
        "predicted": predicted,
        "std": 0.02,
        "abs_error": abs_err,
        "rel_error_pct": rel_pct,
    }


def _write_manifest(root: Path) -> Path:
    files = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel == "artifacts/DELIVERY_MANIFEST.json":
            continue
        files[rel] = {"exists": True, "size_bytes": p.stat().st_size, "sha256": _sha(p)}
    manifest_path = root / "artifacts" / "DELIVERY_MANIFEST.json"
    _write_json(
        manifest_path,
        {
            "generated_at": "2026-01-01T00:00:00+00:00",
            "project": "PlanarMag-Design-OS",
            "version": "test",
            "files": files,
        },
    )
    return manifest_path


def build_fixture(root: Path, *, duplicate_verify2: bool = False) -> dict:
    """Create a small self-consistent synthetic project that passes all audit items."""
    root = Path(root)
    (root / "databases").mkdir(parents=True, exist_ok=True)
    db_path = root / "databases" / "simulation_factory.sqlite"
    con = sqlite3.connect(db_path)
    try:
        con.executescript(SCHEMA_SQL)
        currents = [0.25, 0.20, 0.15, 0.15, 0.15, 0.10]

        fit20_id, fit40_id = "sample-fit-20-kg", "sample-fit-40-kg"
        test_id, verify2_id = "sample-test-1-kg", "sample-verify2-1-kg"
        params_fit20 = _base_params(temp_c=20.0)
        params_fit40 = _base_params(temp_c=40.0)
        params_test = _base_params(temp_c=25.0)
        # A distinct VERIFY2 design uses temp 30 (in raw training domain 20..40,
        # not a duplicate).  duplicate_verify2 reuses temp 25 => same physical key
        # as the TEST sample -> cross-split duplicate.
        params_verify2 = _base_params(temp_c=25.0 if duplicate_verify2 else 30.0)

        k_fit20 = _insert_femm_case(con, root, sample_id=fit20_id, run_id="femm-fit20", split="FIT", params=params_fit20, currents=currents)
        k_fit40 = _insert_femm_case(con, root, sample_id=fit40_id, run_id="femm-fit40", split="FIT", params=params_fit40, currents=currents)
        k_test = _insert_femm_case(con, root, sample_id=test_id, run_id="femm-test1", split="TEST", params=params_test, currents=currents)
        k_v2 = _insert_femm_case(con, root, sample_id=verify2_id, run_id="femm-verify21", split="VERIFY2", params=params_verify2, currents=currents)

        # ---- model metadata + evaluation artifacts ----
        model_dir = root / "artifacts" / "models" / "m-synth" / "v001"
        model_dir.mkdir(parents=True, exist_ok=True)
        feature_names = list(audit.FEMM_FEATURE_NAMES)
        train_params = [params_fit20, params_fit40]
        stats = audit.feature_domain_stats(train_params, feature_names)
        raw_domain = audit.raw_param_domain_from_training(train_params)
        scale_effective = {
            n: (0.05 * max(abs(stats["feature_min"][n]), abs(stats["feature_max"][n]), 1e-6) if stats["feature_std"][n] < 1e-12 else stats["feature_std"][n])
            for n in feature_names
        }
        meta = {
            "model_id": "m-synth",
            "version": "v001",
            "target_name": "geometry_factor_total",
            "model_type": "gpr",
            "feature_names": feature_names,
            "data_hash": "synthetic-data-hash",
            "training_sample_ids": [fit20_id, fit40_id],
            "validation_sample_ids": [],
            "test_sample_ids": [test_id],
            "applicability_domain": {
                "feature_min": stats["feature_min"],
                "feature_max": stats["feature_max"],
                "feature_mean": stats["feature_mean"],
                "feature_std": stats["feature_std"],
                "outside_z_limit": 1.0,
                "raw_param_domain": raw_domain,
                "raw_param_abs_tol": 1e-9,
            },
            "raw_param_domain": raw_domain,
            "raw_param_abs_tol": 1e-9,
        }
        _write_json(model_dir / "metadata.json", meta)

        test_pred = _pred_record(test_id, params_test, k_test, k_test + 0.002)
        v2_pred = _pred_record(verify2_id, params_verify2, k_v2, k_v2 - 0.003)
        test_metrics = audit.metrics_from_predictions([test_pred])
        v2_metrics = audit.metrics_from_predictions([v2_pred])

        def _app(n: int) -> dict:
            return {
                "outside_z": [0.0] * n,
                "in_domain": [True] * n,
                "outside_features": [[] for _ in range(n)],
                "feature_min": stats["feature_min"],
                "feature_max": stats["feature_max"],
                "feature_mean": stats["feature_mean"],
                "feature_std": stats["feature_std"],
                "feature_scale_effective": scale_effective,
                "outside_z_limit": 1.0,
                "feature_in_domain": [True] * n,
                "raw_param_in_domain": [True] * n,
                "raw_param_outside": [[] for _ in range(n)],
                "raw_param_domain": raw_domain,
                "raw_param_abs_tol": 1e-9,
                "raw_param_details": [{} for _ in range(n)],
            }

        evaluation = {
            "model_id": "m-synth",
            "version": "v001",
            "selected_model_type": "gpr",
            "selected_alpha": None,
            "train_metrics": {"n": 2},
            "test_metrics_independent": test_metrics,
            "test_predictions": [test_pred],
            "test_applicability": _app(1),
        }
        eval_v2 = {
            "model_id": "m-synth",
            "version": "v001",
            "split": "VERIFY2",
            "metrics": v2_metrics,
            "domain_coverage": 1.0,
            "n_in_domain": 1,
            "n_out_of_domain": 0,
            "all_in_domain": True,
            "predictions": [v2_pred],
            "applicability": _app(1),
            "note": "synthetic fixture",
        }
        _write_json(model_dir / "evaluation.json", evaluation)
        _write_json(model_dir / "evaluation_verify2.json", eval_v2)

        con.execute(
            "INSERT INTO models(model_id, version, target_name, model_type, status, metrics_json, validation_json, "
            "data_hash, artifact_dir, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "m-synth",
                "v001",
                "geometry_factor_total",
                "gpr",
                "RELEASED_RESEARCH",
                json.dumps({"test": test_metrics, "verify2": v2_metrics}),
                json.dumps({"test_metrics_independent": test_metrics, "verify2_evaluation": {"metrics": v2_metrics}}),
                "synthetic-data-hash",
                str(model_dir),
                "synthetic fixture model",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        con.commit()
    finally:
        con.close()

    # ---- report, figure, capability report and raw DRC JSON ----
    _write_text(
        root / "artifacts" / "benchmark-001" / "fig.png",
        "\x89PNG\r\n\x1a\nsynthetic figure bytes",
    )
    _write_text(
        root / "artifacts" / "V0_1_RUN_REPORT.md",
        "# Synthetic report\n\n![figure](benchmark-001/fig.png)\n\n![remote](https://example.com/not-local.png)\n",
    )
    _write_json(
        root / "artifacts" / "capability" / "kicad_via_coupon_drc.json",
        {
            "source": "synthetic.kicad_pcb",
            "violations": [{"type": "copper_edge_clearance"}, {"type": "track_dangling"}],
            "unconnected_items": [{"type": "unconnected_items"}],
        },
    )
    _write_json(
        root / "artifacts" / "capability" / "capability_report.json",
        {
            "kicad": {
                "drc_clean": False,
                "drc": {
                    "violation_count": 2,
                    "unconnected_count": 1,
                    "drc_clean": False,
                    "report_exists": True,
                },
            }
        },
    )
    manifest_path = _write_manifest(root)
    return {
        "root": root,
        "db_path": db_path,
        "manifest_path": manifest_path,
        "model_dir": model_dir,
        "test_id": test_id,
        "verify2_id": verify2_id,
        "fit_ids": ["sample-fit-20-kg", "sample-fit-40-kg"],
    }


# ---------------------------------------------------------------------------
# Pure-function tests
# ---------------------------------------------------------------------------
class TestPureFunctions(unittest.TestCase):
    def test_shipped_files_exist(self):
        for path in (
            SCRIPT,
            Path(__file__).resolve(),
            REAL_DB,
            REAL_MANIFEST,
            REAL_REPORT,
            ROOT / "artifacts" / "capability" / "kicad_via_coupon_drc.json",
            ROOT / "artifacts" / "capability" / "capability_report.json",
        ):
            self.assertTrue(path.exists(), f"missing required project file: {path}")

    def test_physical_key_ignores_identity_and_keeps_geometry(self):
        p1 = _base_params()
        p2 = dict(p1)
        # identity / derived bookkeeping fields and float noise must not change the key
        p2.update(
            {
                "sample_id": "other-sample",
                "run_id": "other-run",
                "created_at": "2030-01-01T00:00:00+00:00",
                "coupon_id": "other-coupon",
                "family": "different-label",
                "n_vias": 999,
                "pitch_x_mm": 1.2000000000000002,
            }
        )
        self.assertEqual(audit.physical_design_key(p1), audit.physical_design_key(p2))
        clean = audit.canonical_physical_params(p2)
        self.assertNotIn("sample_id", clean)
        self.assertNotIn("family", clean)
        self.assertIn("n_rows", clean)
        self.assertIn("temp_c", clean)
        # every real physical parameter must affect the key
        for change in (
            {"n_rows": 2},
            {"n_cols": 3},
            {"pattern": "rect"},
            {"pitch_y_mm": 1.0},
            {"finished_diameter_mm": 0.4},
            {"plating_um": 18.0},
            {"barrel_length_mm": 2.4},
            {"inlet_length_mm": 4.0},
            {"pad_width_mm": 6.5},
            {"edge_margin_mm": 2.0},
            {"copper_thickness_um": 70.0},
            {"temp_c": 60.0},
        ):
            changed = _base_params(**change)
            self.assertNotEqual(audit.physical_design_key(changed), audit.physical_design_key(p1), msg=str(change))

    def test_duplicate_detection_lists_sample_ids_and_splits(self):
        a = _base_params()
        samples = [
            {"sample_id": "s-fit", "split": "FIT", "params": {**a, "sample_id": "s-fit", "run_id": "r1", "created_at": "t1"}},
            {"sample_id": "s-test", "split": "TEST", "params": {**a, "sample_id": "s-test", "run_id": "r2", "created_at": "t2"}},
            {"sample_id": "s-other-temp", "split": "TEST", "params": _base_params(temp_c=60.0)},
            {"sample_id": "s-fit2", "split": "FIT", "params": {**_base_params(plating_um=18.0)}},
            {"sample_id": "s-fit3", "split": "FIT", "params": {**_base_params(plating_um=18.0)}},
        ]
        res = audit.find_cross_split_duplicates(samples)
        self.assertEqual(res["cross_split_group_count"], 1)
        self.assertEqual(res["involved_sample_count"], 2)
        group = res["duplicate_groups"][0]
        self.assertEqual(group["splits"], ["FIT", "TEST"])
        pairs = {(s["sample_id"], s["split"]) for s in group["samples"]}
        self.assertEqual(pairs, {("s-fit", "FIT"), ("s-test", "TEST")})
        self.assertEqual(res["same_split_duplicate_group_count"], 1)
        flat = {(s["sample_id"], s["split"]) for s in res["duplicate_samples"]}
        self.assertEqual(flat, {("s-fit", "FIT"), ("s-test", "TEST")})

    def test_metrics_recompute_and_tolerances(self):
        preds = [
            {"actual": 1.0, "predicted": 1.1},
            {"actual": 2.0, "predicted": 1.9},
            {"actual": 3.0, "predicted": 3.05},
        ]
        m = audit.metrics_from_predictions(preds)
        self.assertEqual(m["n"], 3)
        self.assertAlmostEqual(m["mae"], (0.1 + 0.1 + 0.05) / 3, places=15)
        self.assertAlmostEqual(m["rmse"], math.sqrt((0.01 + 0.01 + 0.0025) / 3), places=15)
        self.assertAlmostEqual(m["max_abs_error"], 0.1, places=15)
        self.assertAlmostEqual(m["mean_error_bias"], (0.1 - 0.1 + 0.05) / 3, places=15)
        self.assertAlmostEqual(m["mape_pct"], (0.1 / 1.0 + 0.1 / 2.0 + 0.05 / 3.0) / 3 * 100.0, places=12)
        self.assertEqual(audit.compare_metrics(dict(m), m), [])
        # within abs tolerance 1e-9 -> accepted
        ok = dict(m)
        ok["mae"] += 5e-10
        self.assertEqual(audit.compare_metrics(ok, m), [])
        # beyond both tolerances -> flagged
        bad = dict(m)
        bad["r2"] += 1e-4
        mism = audit.compare_metrics(bad, m)
        self.assertEqual([x["metric"] for x in mism], ["r2"])
        # wrong n or missing metric is flagged
        bad_n = dict(m)
        bad_n["n"] = 4
        self.assertTrue(any(x["metric"] == "n" for x in audit.compare_metrics(bad_n, m)))
        missing = dict(m)
        missing.pop("rmse")
        self.assertTrue(any(x["metric"] == "rmse" and x.get("reason") == "missing_in_reported" for x in audit.compare_metrics(missing, m)))

    def test_femm_recompute_kcl_and_tamper_detection(self):
        params = _base_params(n_rows=1, n_cols=2, pattern="rect")
        raw, k_geom = _femm_raw_payload(params, [0.7, 0.3])
        rec = audit.recompute_femm_metrics(raw)
        self.assertLessEqual(rec["kcl_via_residual_rel"], 1e-12)
        self.assertTrue(audit.values_close(rec["geometry_factor_total"], k_geom, abs_tol=1e-12, rel_tol=1e-12))
        self.assertTrue(audit.values_close(rec["geometry_factor_total"], raw["metrics"]["geometry_factor_total"], abs_tol=1e-12, rel_tol=1e-12))
        # tampering a via current breaks KCL and changes the recomputed K_geom
        tampered = json.loads(json.dumps(raw))
        tampered["via_currents_a"][0] += 0.02
        rec_bad = audit.recompute_femm_metrics(tampered)
        self.assertGreater(rec_bad["kcl_via_residual_rel"], 1e-3)
        self.assertFalse(audit.values_close(rec_bad["geometry_factor_total"], raw["metrics"]["geometry_factor_total"]))

    def test_domain_recompute_feature_and_raw(self):
        train = [_base_params(temp_c=20.0), _base_params(temp_c=40.0)]
        stats = audit.feature_domain_stats(train, audit.FEMM_FEATURE_NAMES)
        raw_domain = audit.raw_param_domain_from_training(train)
        self.assertEqual(raw_domain["temp_c"], {"min": 20.0, "max": 40.0})
        meta_domain = {**stats, "outside_z_limit": 1.0}
        query = [_base_params(temp_c=25.0), _base_params(temp_c=90.0)]
        feat = audit.compute_feature_domain(meta_domain, audit.FEMM_FEATURE_NAMES, query)
        self.assertEqual(feat["results"][0]["in_domain"], True)
        self.assertEqual(feat["results"][1]["in_domain"], True)  # features identical (temp not a feature)
        raw = audit.compute_raw_domain_check(raw_domain, query, abs_tol=1e-9)
        self.assertEqual([r["in_domain"] for r in raw], [True, False])
        self.assertEqual(raw[1]["outside"], ["temp_c"])
        # feature box picks up d/px extrapolation
        query_d = _base_params(finished_diameter_mm=0.5)
        feat_d = audit.compute_feature_domain(meta_domain, audit.FEMM_FEATURE_NAMES, [query_d])
        self.assertFalse(feat_d["results"][0]["in_domain"])
        self.assertIn("d_over_px", feat_d["results"][0]["outside_features"])


# ---------------------------------------------------------------------------
# Synthetic end-to-end fixture tests
# ---------------------------------------------------------------------------
class TestAuditFixture(unittest.TestCase):
    def test_clean_fixture_verified_schema_and_readonly(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            db_sha_before = _sha(fx["db_path"])
            model_hashes_before = {p.name: _sha(p) for p in fx["model_dir"].iterdir() if p.is_file()}
            report = audit.run_audit(fx["root"])
            self.assertEqual(report["schema_version"], 1)
            self.assertEqual(report["audit"], "independent_delivery_audit")
            self.assertEqual(report["overall_status"], "VERIFIED")
            self.assertTrue(report["all_required_verified"])
            self.assertEqual(report["problem_count"], 0)
            expected_ids = [
                "db_integrity",
                "cross_split_duplicates",
                "femm_l2_recompute",
                "model_release_evaluation",
                "delivery_manifest",
                "kicad_drc_consistency",
            ]
            self.assertEqual([i["id"] for i in report["items"]], expected_ids)
            for item in report["items"]:
                self.assertEqual(item["status"], "VERIFIED", msg=f"{item['id']}: {item['problems']}")
                for key in ("id", "title", "required", "status", "evidence", "observed", "problems"):
                    self.assertIn(key, item)
                self.assertIsInstance(item["observed"], dict)
                self.assertIsInstance(item["evidence"], str)
                self.assertTrue(item["evidence"])
                self.assertIsInstance(item["problems"], list)
            # read-only guarantee: DB and model artifact files are byte-identical after audit
            self.assertEqual(_sha(fx["db_path"]), db_sha_before)
            self.assertEqual({p.name: _sha(p) for p in fx["model_dir"].iterdir() if p.is_file()}, model_hashes_before)
            # summary is human readable and lists every item id
            summary = audit.format_summary(report)
            self.assertIn("Independent delivery audit: VERIFIED", summary)
            for item_id in expected_ids:
                self.assertIn(item_id, summary)

    def test_cli_writes_custom_output_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fx = build_fixture(tmp_path / "clean")
            out_path = tmp_path / "out" / "audit.json"
            db_sha = _sha(fx["db_path"])
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(fx["root"]), "--output", str(out_path)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            self.assertIn("Independent delivery audit: VERIFIED", proc.stdout)
            self.assertTrue(out_path.exists())
            written = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(written["overall_status"], "VERIFIED")
            self.assertEqual(len(written["items"]), 6)
            # custom output must not create the default artifact under the fixture root
            self.assertFalse((fx["root"] / "artifacts" / "validation" / "independent_audit.json").exists())
            self.assertEqual(_sha(fx["db_path"]), db_sha)

            # duplicate fixture -> FAILED and exit code 1
            fx_dup = build_fixture(tmp_path / "dup", duplicate_verify2=True)
            out_dup = tmp_path / "out" / "audit_dup.json"
            proc2 = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(fx_dup["root"]), "--output", str(out_dup)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc2.returncode, 1, msg=proc2.stdout + "\n" + proc2.stderr)
            written2 = json.loads(out_dup.read_text(encoding="utf-8"))
            self.assertEqual(written2["overall_status"], "FAILED")

    def test_cross_split_duplicate_tamper_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp), duplicate_verify2=True)
            report = audit.run_audit(fx["root"])
            self.assertEqual(report["overall_status"], "FAILED")
            items = {i["id"]: i for i in report["items"]}
            dup = items["cross_split_duplicates"]
            self.assertEqual(dup["status"], "FAILED")
            self.assertEqual(dup["observed"]["cross_split_group_count"], 1)
            self.assertEqual(dup["observed"]["involved_sample_count"], 2)
            listed = {(s["sample_id"], s["split"]) for s in dup["observed"]["duplicate_samples"]}
            self.assertEqual(listed, {(fx["test_id"], "TEST"), (fx["verify2_id"], "VERIFY2")})
            codes = [p["code"] for p in dup["problems"]]
            self.assertEqual(codes, ["cross_split_duplicate_design"])
            # other items should still pass in this controlled duplicate-only fixture
            for item_id, item in items.items():
                if item_id != "cross_split_duplicates":
                    self.assertEqual(item["status"], "VERIFIED", msg=f"{item_id}: {item['problems']}")

    def test_manifest_tamper_missing_file_and_missing_image(self):
        # 1) modifying a manifest-covered file is detected by SHA-256 mismatch
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            self.assertEqual(audit.audit_manifest(fx["root"])["status"], "VERIFIED")
            fig = fx["root"] / "artifacts" / "benchmark-001" / "fig.png"
            fig.write_bytes(fig.read_bytes() + b"tampered")
            item = audit.audit_manifest(fx["root"])
            self.assertEqual(item["status"], "FAILED")
            codes = {p["code"] for p in item["problems"]}
            self.assertIn("manifest_sha256_mismatch", codes)
            self.assertEqual(item["observed"]["manifest_mismatched"][0]["path"], "artifacts/benchmark-001/fig.png")

        # 2) deleting a manifest-covered file -> missing file + missing report image
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            (fx["root"] / "artifacts" / "benchmark-001" / "fig.png").unlink()
            item = audit.audit_manifest(fx["root"])
            self.assertEqual(item["status"], "FAILED")
            codes = {p["code"] for p in item["problems"]}
            self.assertIn("manifest_files_missing", codes)
            self.assertIn("report_image_missing", codes)
            self.assertEqual(item["observed"]["manifest_missing"], ["artifacts/benchmark-001/fig.png"])

        # 3) report references a local image that does not exist (manifest kept valid)
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            report_path = fx["root"] / "artifacts" / "V0_1_RUN_REPORT.md"
            report_path.write_text(
                report_path.read_text(encoding="utf-8") + "\n![gone](benchmark-001/does_not_exist.png)\n",
                encoding="utf-8",
            )
            _write_manifest(fx["root"])
            item = audit.audit_manifest(fx["root"])
            self.assertEqual(item["status"], "FAILED")
            self.assertEqual([p["code"] for p in item["problems"]], ["report_image_missing"])
            missing = item["observed"]["missing_report_images"]
            self.assertEqual(len(missing), 1)
            self.assertEqual(missing[0]["ref"], "benchmark-001/does_not_exist.png")
            # external https reference must be ignored, not treated as a missing local file
            refs = item["observed"]["report_images"][0]["refs"]
            self.assertTrue(any(r.get("external") and r["ref"].startswith("https://") for r in refs))

        # 4) missing manifest is a hard failure
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            fx["manifest_path"].unlink()
            item = audit.audit_manifest(fx["root"])
            self.assertEqual(item["status"], "FAILED")
            self.assertIn("manifest_missing", {p["code"] for p in item["problems"]})

    def test_model_metric_and_domain_tamper_detected(self):
        # metric tamper in TEST evaluation
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            eval_path = fx["model_dir"] / "evaluation.json"
            ev = json.loads(eval_path.read_text(encoding="utf-8"))
            ev["test_metrics_independent"]["mae"] += 1e-4
            _write_json(eval_path, ev)
            report = audit.run_audit(fx["root"])
            items = {i["id"]: i for i in report["items"]}
            model_item = items["model_release_evaluation"]
            self.assertEqual(model_item["status"], "FAILED")
            codes = {p["code"] for p in model_item["problems"]}
            self.assertIn("test_metrics_mismatch", codes)
            self.assertEqual(report["overall_status"], "FAILED")

        # raw-parameter domain tamper in metadata: training max temp 40 -> 26
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            meta_path = fx["model_dir"] / "metadata.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["raw_param_domain"]["temp_c"]["max"] = 26.0
            meta["applicability_domain"]["raw_param_domain"]["temp_c"]["max"] = 26.0
            _write_json(meta_path, meta)
            report = audit.run_audit(fx["root"])
            items = {i["id"]: i for i in report["items"]}
            model_item = items["model_release_evaluation"]
            self.assertEqual(model_item["status"], "FAILED")
            codes = {p["code"] for p in model_item["problems"]}
            self.assertIn("raw_domain_metadata_mismatch", codes)
            self.assertIn("verify2_domain_coverage_incomplete", codes)
            self.assertIn("verify2_raw_domain_recompute_mismatch", codes)

        # missing VERIFY2 evaluation artifact -> UNVERIFIED model item
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            (fx["model_dir"] / "evaluation_verify2.json").unlink()
            _write_manifest(fx["root"])  # isolate the model item from the manifest check
            report = audit.run_audit(fx["root"])
            items = {i["id"]: i for i in report["items"]}
            model_item = items["model_release_evaluation"]
            self.assertEqual(model_item["status"], "UNVERIFIED")
            self.assertIn("verify2_evaluation_missing", {p["code"] for p in model_item["problems"]})
            self.assertEqual(report["overall_status"], "UNVERIFIED")

    def test_femm_artifact_hash_tamper_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            anc_files = sorted((fx["root"] / "artifacts" / "data_factory" / "femm_initial").rglob("*.anc"))
            self.assertTrue(anc_files)
            anc_files[0].write_text("tampered anc content\n", encoding="utf-8")
            report = audit.run_audit(fx["root"])
            items = {i["id"]: i for i in report["items"]}
            femm_item = items["femm_l2_recompute"]
            self.assertEqual(femm_item["status"], "FAILED")
            self.assertIn("artifact_sha256_mismatch", {p["code"] for p in femm_item["problems"]})
            self.assertGreaterEqual(femm_item["observed"]["artifact_hash_mismatches"], 1)

    def test_kicad_drc_consistency(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            cap_path = fx["root"] / "artifacts" / "capability" / "capability_report.json"
            self.assertEqual(audit.audit_kicad_drc(fx["root"])["status"], "VERIFIED")

            # flip only drc_clean -> inconsistent with 2 violations / 1 unconnected
            cap = json.loads(cap_path.read_text(encoding="utf-8"))
            cap["kicad"]["drc_clean"] = True
            _write_json(cap_path, cap)
            item = audit.audit_kicad_drc(fx["root"])
            self.assertEqual(item["status"], "FAILED")
            self.assertIn("drc_clean_mismatch", {p["code"] for p in item["problems"]})

            # count mismatch
            cap["kicad"]["drc_clean"] = False
            cap["kicad"]["drc"]["violation_count"] = 1
            _write_json(cap_path, cap)
            item = audit.audit_kicad_drc(fx["root"])
            self.assertEqual(item["status"], "FAILED")
            codes = {p["code"] for p in item["problems"]}
            self.assertIn("violation_count_mismatch", codes)
            self.assertNotIn("drc_clean_mismatch", codes)

            # raw JSON clean but capability report stale -> mismatch detected
            drc_path = fx["root"] / "artifacts" / "capability" / "kicad_via_coupon_drc.json"
            drc = json.loads(drc_path.read_text(encoding="utf-8"))
            drc["violations"] = []
            drc["unconnected_items"] = []
            _write_json(drc_path, drc)
            item = audit.audit_kicad_drc(fx["root"])
            self.assertEqual(item["status"], "FAILED")
            self.assertEqual(item["observed"]["expected_drc_clean_from_raw_lists"], True)
            self.assertIn("drc_clean_mismatch", {p["code"] for p in item["problems"]})

    def test_missing_db_gives_unverified_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp))
            fx["db_path"].unlink()
            report = audit.run_audit(fx["root"])
            self.assertEqual(report["overall_status"], "FAILED")  # manifest hash mismatch for deleted DB included
            items = {i["id"]: i for i in report["items"]}
            self.assertEqual(items["db_integrity"]["status"], "FAILED")
            self.assertIn("db_missing", {p["code"] for p in items["db_integrity"]["problems"]})
            self.assertEqual(items["cross_split_duplicates"]["status"], "UNVERIFIED")


class TestRealDataReadOnlyCopy(unittest.TestCase):
    def test_real_data_copy_audit_schema_without_mutating_copy_or_main(self):
        if not REAL_DB.exists():
            self.skipTest("real simulation_factory.sqlite not present")
        with tempfile.TemporaryDirectory() as tmp:
            db_copy = Path(tmp) / "factory_copy.sqlite"
            shutil.copy2(REAL_DB, db_copy)
            before = _sha(db_copy)
            real_db_before = (REAL_DB.stat().st_size, REAL_DB.stat().st_mtime_ns, _sha(REAL_DB))
            report = audit.run_audit(ROOT, db_path=db_copy)
            self.assertEqual(_sha(db_copy), before)
            after = (REAL_DB.stat().st_size, REAL_DB.stat().st_mtime_ns, _sha(REAL_DB))
            self.assertEqual(after, real_db_before)
            self.assertEqual(report["schema_version"], 1)
            self.assertEqual(report["audit"], "independent_delivery_audit")
            self.assertIn(report["overall_status"], {"VERIFIED", "FAILED", "UNVERIFIED"})
            self.assertEqual(
                [i["id"] for i in report["items"]],
                [
                    "db_integrity",
                    "cross_split_duplicates",
                    "femm_l2_recompute",
                    "model_release_evaluation",
                    "delivery_manifest",
                    "kicad_drc_consistency",
                ],
            )
            for item in report["items"]:
                self.assertIn(item["status"], {"VERIFIED", "FAILED", "UNVERIFIED"})
                self.assertIn("evidence", item)
                self.assertIn("observed", item)
                self.assertEqual(item["status"], audit.status_from_problems(item["problems"]))
            # the real DB must still exist and be readable read-only
            self.assertTrue(REAL_DB.exists())


if __name__ == "__main__":
    unittest.main()
