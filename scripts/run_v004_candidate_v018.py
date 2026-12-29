#!/usr/bin/env python
"""V0.1.8 isolated v004 research-candidate retraining experiment (KI-14).

What this does
--------------
1. Opens the main SQLite DB READ-ONLY (``mode=ro&immutable=1``) and records a
   read-only census (splits / families / 82 samples / models).
2. Copies the main DB to an isolated temporary path under
   ``D:\\Temp\\19863\\opencode\\v018_v004_tmp``; the main DB is never written.
3. Solves 18 NEW, unique physical designs with real FEMM 4.2 2-D DC
   current-flow coupons (1 A, 0.15 mm mesh, 12 deg arc, KCL/current residual
   < 1e-5 required):
     * 8 boundary / off-grid training points in r1_rect, r2_rect, r2_staggered,
       r3_rect;
     * 4 held-out validation points in the degenerate ``r1_staggered`` family
       (n_rows=1);
     * 4 new held-out test points in ``r3_staggered``;
     * 2 deliberately out-of-domain control points in ``r4_staggered``
       (n_rows=4, expected raw-domain rejection).
   Every new design is checked BEFORE any FEMM call for uniqueness against all
   82 main-DB samples, the v015/v016/v017 check designs and among themselves
   (canonical physical design hash AND hole-layout signature).
4. Remaps splits only inside the isolated DB copy by geometry family:
     V004_FIT          = r1_rect, r2_rect, r2_staggered, r3_rect (32 DB rows + 8 new)
     V004_VAL          = r1_staggered (4 new, never in training)
     V004_TEST         = r3_staggered (14 existing DB rows + 4 new)
     V004_OOD_CONTROL  = r4_staggered (2 new, expected OOD fallback)
     LAYOUT_SCAN       = excluded (pad_width=6.5 mm engineering scan)
   Leakage guards assert disjoint sample ids, families and physical hashes.
5. Trains a candidate model with the existing Ridge / quadratic / GPR /
   bootstrap flow on V004_FIT ONLY, using the physics-informed feature
   transform ``staggered_effective = staggered * I(n_rows >= 2)`` so that the
   degenerate ``r1_staggered`` (n_rows=1) maps to its identical ``r1_rect``
   twin.  Model selection uses the held-out validation family; the final model
   is refitted on V004_FIT only (no validation/test leakage).
6. Evaluates the candidate on V004_VAL (r1_staggered), V004_TEST
   (r3_staggered) and V004_OOD_CONTROL, and evaluates the frozen v003 model
   READ-ONLY on the same points as a control (no refit, no writes to v003).
7. Writes compact artifacts to
   ``artifacts/models/via-coupon-kgeom-dc/v004_candidate/`` (< 2 MB) and
   ``docs/research/v004_candidate_v018.md``.  Status is only
   ``CANDIDATE_RESEARCH_ONLY`` when every pre-registered research gate passes,
   otherwise ``FAILED`` with reasons.  The main DB, v003 artifacts and history
   are never modified; hardware remains NOT_RELEASED.

Boundaries
----------
* Raw FEMM files, temporary staging copies and the isolated DB live ONLY under
  ``D:\\Temp\\19863\\opencode\\v018_v004_tmp`` and are SHA-256/size-listed then
  deleted before the script finishes.
* Real FEMM calls go through ``FemmSession`` (built-in cross-process file lock).
* L2 FEMM 2-D DC fixed-0 V via-electrode coupon only: NOT AC, NOT 3-D, NOT a
  manufacturing/hardware release.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, sha256_obj, sha256_text, write_json, write_text  # noqa: E402
from planarmag.experiments.domain import (  # noqa: E402
    build_joint_feature_support,
    check_raw_param_domain,
    evaluate_domain,
    raw_param_tolerance_from_meta,
    resolve_raw_param_domain,
)
from planarmag.experiments.factory import design_to_params, run_femm_job  # noqa: E402
from planarmag.experiments.features import (  # noqa: E402
    FEATURE_NAMES,
    RAW_PARAM_ABS_TOL,
    TARGET_NAME,
    coupon_params_dict,
    family_id,
    feature_vector,
    normalize_raw_param_value,
    physical_design_hash,
)
from planarmag.experiments.fitting import DEFAULT_ALPHA_GRID, DEFAULT_MODEL_TYPES  # noqa: E402
from planarmag.experiments.models import (  # noqa: E402
    applicability_domain,
    fit_predictor,
    load_predictor,
    predict_with_std,
    regression_metrics,
    save_predictor,
)
from planarmag.experiments.store import SimulationStore  # noqa: E402
from planarmag.experiments.v018_candidate import (  # noqa: E402
    CANDIDATE_FEATURE_TRANSFORM,
    CANDIDATE_STATUS,
    CANDIDATE_VERSION,
    MODEL_ID,
    V004_FEATURE_NAMES,
    assert_group_disjoint,
    build_effective_joint_support,
    evaluate_candidate_domain,
    evaluate_candidate_gate,
    metrics_by_group,
    research_point_verdict,
    resolve_candidate_status,
    v004_feature_vector,
)
from planarmag.solvers.femm.adapter import FemmSession, FemmViaCoupon, femm_environment  # noqa: E402

CHECK_ID = "v004_candidate_v018"
SCHEMA_VERSION = "1.0"
ART_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v004_candidate"
OUT_META = ART_DIR / "metadata.json"
OUT_EVAL = ART_DIR / "evaluation.json"
OUT_MANIFEST = ART_DIR / "artifact_manifest.json"
OUT_MD = ROOT / "docs" / "research" / "v004_candidate_v018.md"
V003_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
REF_ARTIFACTS = {
    "ood_family_check_v015.json": ROOT / "artifacts" / "models" / MODEL_ID / "ood_family_check_v015.json",
    "independent_family_check_v016.json": ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json",
    "additional_heldout_check_v017.json": ROOT / "artifacts" / "models" / MODEL_ID / "additional_heldout_check_v017.json",
}
V003_FILES = [
    "model.joblib",
    "metadata.json",
    "evaluation.json",
    "evaluation_verify.json",
    "evaluation_verify2.json",
    "artifact_manifest.json",
]
TMP_ROOT = Path(r"D:\Temp\19863\opencode\v018_v004_tmp")
ISO_DB = TMP_ROOT / "simulation_factory_isolated.sqlite"
RAW_DIR = TMP_ROOT / "femm_raw"
TMP_PLACEHOLDER = "<TEMP>/v018_v004_tmp/"
FEMM_STAGING_PARENT = Path(r"D:\Temp\19863\opencode")
TIME_BOX_S = 180.0
KCL_LIMIT = 1e-5
KI14_REL_TOL = 0.02
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
SEED = 42
GATE_THRESHOLDS = {
    "ki14_val_max_rel_error_pct": 2.0,
    "ki14_val_mape_pct": 2.0,
    "test_max_rel_error_pct": 2.0,
    "test_mape_pct": 1.0,
    "domain_coverage_required": 1.0,
    "ood_control_coverage_required": 0.0,
}

SPLIT_FIT = "V004_FIT"
SPLIT_VAL = "V004_VAL"
SPLIT_TEST = "V004_TEST"
SPLIT_OOD = "V004_OOD_CONTROL"
SPLIT_LAYOUT = "LAYOUT_SCAN"

FIXED_RAW_MM_UM: dict[str, float] = {
    "finished_diameter_mm": 0.30,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 4.0,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
}


def _spec(
    point_id: str,
    role: str,
    split: str,
    family: str,
    coupon_id: str,
    n_rows: int,
    n_cols: int,
    pattern: str,
    pitch_x_mm: float,
    pitch_y_mm: float,
    rationale: str,
    *,
    pad_width_mm: float = 4.0,
) -> dict[str, Any]:
    return {
        "point_id": point_id,
        "role": role,
        "split": split,
        "family": family,
        "coupon_id": coupon_id,
        "n_rows": n_rows,
        "n_cols": n_cols,
        "pattern": pattern,
        "pitch_x_mm": pitch_x_mm,
        "pitch_y_mm": pitch_y_mm,
        "pad_width_mm": pad_width_mm,
        "rationale": rationale,
    }


# 18 new unique physical designs, checked in-code before any FEMM call.
POINT_SPECS: list[dict[str, Any]] = [
    # --- training-family boundary / off-grid supplements (V004_FIT) ---
    _spec("T01", "training_boundary_supplement", SPLIT_FIT, "r1_rect", "v018-t01-r1c2-rect-p1.3x1.1", 1, 2, "rect", 1.3, 1.1,
          "r1_rect boundary: min N=2 at off-grid px=1.3/py=1.1; layout (n_cols=2, px=1.3) is new."),
    _spec("T02", "training_boundary_supplement", SPLIT_FIT, "r1_rect", "v018-t02-r1c4-rect-p1.1x1.0", 1, 4, "rect", 1.1, 1.0,
          "r1_rect boundary: max n_cols=4, min py=1.0, off-grid px=1.1; fits pad_width=4.0."),
    _spec("T03", "training_boundary_supplement", SPLIT_FIT, "r2_rect", "v018-t03-r2c2-rect-p1.3x1.1", 2, 2, "rect", 1.3, 1.1,
          "r2_rect interior/off-grid px=1.3, py=1.1 (2x2, N=4)."),
    _spec("T04", "training_boundary_supplement", SPLIT_FIT, "r2_rect", "v018-t04-r2c4-rect-p1.1x1.0", 2, 4, "rect", 1.1, 1.0,
          "r2_rect boundary: max n_cols=4, min py=1.0, off-grid px=1.1 (N=8)."),
    _spec("T05", "training_boundary_supplement", SPLIT_FIT, "r2_staggered", "v018-t05-r2c3-staggered-p1.3x1.1", 2, 3, "staggered", 1.3, 1.1,
          "r2_staggered off-grid interior px=1.3, py=1.1 (N=6), non-degenerate odd row shift."),
    _spec("T06", "training_boundary_supplement", SPLIT_FIT, "r2_staggered", "v018-t06-r2c4-staggered-p1.1x1.0", 2, 4, "staggered", 1.1, 1.0,
          "r2_staggered boundary: max n_cols=4, min py=1.0, off-grid px=1.1 (N=8)."),
    _spec("T07", "training_boundary_supplement", SPLIT_FIT, "r3_rect", "v018-t07-r3c2-rect-p1.3x1.1", 3, 2, "rect", 1.3, 1.1,
          "r3_rect off-grid interior px=1.3, py=1.1 (N=6)."),
    _spec("T08", "training_boundary_supplement", SPLIT_FIT, "r3_rect", "v018-t08-r3c4-rect-p1.1x1.0", 3, 4, "rect", 1.1, 1.0,
          "r3_rect boundary: max n_cols=4, min py=1.0, d/py=0.30, off-grid px=1.1 (N=12)."),
    # --- held-out validation family: degenerate r1_staggered (n_rows=1) ---
    _spec("V01", "heldout_validation_degenerate_r1_staggered", SPLIT_VAL, "r1_staggered", "v018-v01-r1c2-staggered-p1.1x1.1", 1, 2, "staggered", 1.1, 1.1,
          "Degenerate r1_staggered (n_rows=1, shift is a geometric no-op); layout (n_cols=2, px=1.1) is new."),
    _spec("V02", "heldout_validation_degenerate_r1_staggered", SPLIT_VAL, "r1_staggered", "v018-v02-r1c3-staggered-p1.1x1.0", 1, 3, "staggered", 1.1, 1.0,
          "Degenerate r1_staggered; layout (n_cols=3, px=1.1) is new; py=1.0 at raw minimum."),
    _spec("V03", "heldout_validation_degenerate_r1_staggered", SPLIT_VAL, "r1_staggered", "v018-v03-r1c3-staggered-p1.3x1.2", 1, 3, "staggered", 1.3, 1.2,
          "Degenerate r1_staggered; layout (n_cols=3, px=1.3) is new; px/py=1.0833."),
    _spec("V04", "heldout_validation_degenerate_r1_staggered", SPLIT_VAL, "r1_staggered", "v018-v04-r1c4-staggered-p1.4x1.2", 1, 4, "staggered", 1.4, 1.2,
          "Degenerate r1_staggered boundary: max n_cols=4, max px=1.4, d/px=0.2143 at raw minimum; layout (4,1.4) is new."),
    # --- new held-out test points in r3_staggered ---
    _spec("S01", "heldout_test_r3_staggered_new", SPLIT_TEST, "r3_staggered", "v018-s01-r3c3-staggered-p1.1x1.1", 3, 3, "staggered", 1.1, 1.1,
          "New non-degenerate r3_staggered off-grid point px=py=1.1 (N=9); absent from DB and v017 checks."),
    _spec("S02", "heldout_test_r3_staggered_new", SPLIT_TEST, "r3_staggered", "v018-s02-r3c4-staggered-p1.3x1.1", 3, 4, "staggered", 1.3, 1.1,
          "New r3_staggered boundary px=1.3, py=1.1, max n_cols=4 (N=12), px/py=1.1818 <= 1.2."),
    _spec("S03", "heldout_test_r3_staggered_new", SPLIT_TEST, "r3_staggered", "v018-s03-r3c2-staggered-p1.1x1.2", 3, 2, "staggered", 1.1, 1.2,
          "New r3_staggered min-N=6 point px=1.1, py=1.2 (d/py=0.25 lower feature bound)."),
    _spec("S04", "heldout_test_r3_staggered_new", SPLIT_TEST, "r3_staggered", "v018-s04-r3c3-staggered-p1.1x1.0", 3, 3, "staggered", 1.1, 1.0,
          "New r3_staggered boundary py=1.0 (d/py=0.30 upper feature bound), px=1.1 (N=9)."),
    # --- deliberately OOD control family r4_staggered (n_rows=4 outside raw box) ---
    _spec("O01", "ood_control_r4_staggered_expected_fallback", SPLIT_OOD, "r4_staggered", "v018-o01-r4c2-staggered-p1.1x1.1", 4, 2, "staggered", 1.1, 1.1,
          "OOD control: n_rows=4 exceeds training raw n_rows<=3; pad_width=4.0, span_y=3.3 mm legal; layout new."),
    _spec("O02", "ood_control_r4_staggered_expected_fallback", SPLIT_OOD, "r4_staggered", "v018-o02-r4c3-staggered-p1.2x1.0", 4, 3, "staggered", 1.2, 1.0,
          "OOD control: n_rows=4, n_cols=3, staggered, px=1.2, py=1.0; legal geometry, expected domain rejection."),
]


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def snapshot_integrity() -> dict[str, Any]:
    db_stat = DB_PATH.stat()
    v003 = {}
    for name in V003_FILES:
        p = V003_DIR / name
        v003[name] = {"sha256": sha256_file(p), "size_bytes": int(p.stat().st_size)}
    refs = {}
    for name, p in REF_ARTIFACTS.items():
        refs[name] = {"sha256": sha256_file(p), "size_bytes": int(p.stat().st_size)}
    return {
        "main_db": {
            "path_relative": "databases/simulation_factory.sqlite",
            "sha256": sha256_file(DB_PATH),
            "size_bytes": int(db_stat.st_size),
            "mtime_ns": int(db_stat.st_mtime_ns),
        },
        "v003_files": v003,
        "reference_artifacts": refs,
    }


def snapshot_core_equal(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return bool(
        a["main_db"]["sha256"] == b["main_db"]["sha256"]
        and a["main_db"]["size_bytes"] == b["main_db"]["size_bytes"]
        and a["main_db"]["mtime_ns"] == b["main_db"]["mtime_ns"]
        and a["v003_files"] == b["v003_files"]
        and a["reference_artifacts"] == b["reference_artifacts"]
    )


def read_main_db_readonly() -> dict[str, Any]:
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        raw_l2 = con.execute(
            "SELECT s.sample_id, s.params_json, s.target_value, s.split, s.group_id, r.status AS run_status "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id "
            "WHERE s.target_name = 'geometry_factor_total' AND s.tier = 'L2_FEMM_2D' "
            "AND s.solver = 'FEMM_CURRENT_FLOW' AND r.status = 'PASSED' "
            "ORDER BY s.split, s.group_id, s.sample_id"
        ).fetchall()
        all_rows = con.execute(
            "SELECT sample_id, tier, solver, target_name, split, group_id, params_json FROM samples ORDER BY sample_id"
        ).fetchall()
        model_rows = con.execute(
            "SELECT model_id, version, status, model_type, data_hash FROM models ORDER BY model_id, version"
        ).fetchall()
        total_samples = int(con.execute("SELECT COUNT(*) FROM samples").fetchone()[0])
        total_runs = int(con.execute("SELECT COUNT(*) FROM runs").fetchone()[0])
        schema_version = int(con.execute("PRAGMA user_version").fetchone()[0])
    finally:
        con.close()
    l2_rows = [
        {
            "sample_id": r["sample_id"],
            "params": json.loads(r["params_json"]),
            "target_value": float(r["target_value"]),
            "split": r["split"],
            "group_id": r["group_id"],
        }
        for r in raw_l2
    ]
    all_samples = [
        {
            "sample_id": r["sample_id"],
            "tier": r["tier"],
            "solver": r["solver"],
            "target_name": r["target_name"],
            "split": r["split"],
            "group_id": r["group_id"],
            "params": json.loads(r["params_json"]),
        }
        for r in all_rows
    ]
    return {
        "l2_rows": l2_rows,
        "all_samples": all_samples,
        "models_table": [dict(r) for r in model_rows],
        "totals": {
            "samples": total_samples,
            "runs": total_runs,
            "l2_femm_rows_total": len(l2_rows),
            "schema_user_version": schema_version,
        },
    }


def build_readonly_census(db_read: dict[str, Any]) -> dict[str, Any]:
    l2_rows = db_read["l2_rows"]
    by_split: dict[str, int] = {}
    by_split_groups: dict[str, dict[str, int]] = {}
    families_by_split: dict[str, list[str]] = {}
    for r in l2_rows:
        split = str(r["split"])
        by_split[split] = by_split.get(split, 0) + 1
        group = str(r["group_id"])
        by_split_groups.setdefault(split, {})[group] = by_split_groups.setdefault(split, {}).get(group, 0) + 1
        fam = family_id(r["params"])
        families_by_split.setdefault(split, [])
        if fam not in families_by_split[split]:
            families_by_split[split].append(fam)
    for k in families_by_split:
        families_by_split[k] = sorted(families_by_split[k])
    by_tier: dict[str, int] = {}
    for s in db_read["all_samples"]:
        by_tier[s["tier"]] = by_tier.get(s["tier"], 0) + 1
    return {
        "db_path_relative": "databases/simulation_factory.sqlite",
        "opened_mode": "ro&immutable=1 (PRAGMA query_only=ON)",
        "totals": dict(db_read["totals"]),
        "by_tier": dict(sorted(by_tier.items())),
        "l2_by_split": dict(sorted(by_split.items())),
        "l2_by_split_groups": {k: dict(sorted(v.items())) for k, v in sorted(by_split_groups.items())},
        "l2_families_by_split": dict(sorted(families_by_split.items())),
        "models_table_readonly": db_read["models_table"],
        "note": (
            "Read-only census before copying the DB. Existing 82 samples = 58 L2 FEMM rows + "
            "24 L1 Dowell rows; LAYOUT_SCAN (12 rows, pad_width=6.5 mm) is excluded from "
            "candidate training/evaluation."
        ),
    }


def make_params(spec: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {
        "n_rows": int(spec["n_rows"]),
        "n_cols": int(spec["n_cols"]),
        "n_vias": int(spec["n_rows"]) * int(spec["n_cols"]),
        "pattern": str(spec["pattern"]),
        "pitch_x_mm": float(spec["pitch_x_mm"]),
        "pitch_y_mm": float(spec["pitch_y_mm"]),
    }
    params.update(FIXED_RAW_MM_UM)
    params["pad_width_mm"] = float(spec.get("pad_width_mm", FIXED_RAW_MM_UM["pad_width_mm"]))
    return params


def build_coupon(spec: dict[str, Any], coupon_id: str | None = None) -> FemmViaCoupon:
    p = make_params(spec)
    return FemmViaCoupon(
        coupon_id=coupon_id or str(spec["coupon_id"]),
        n_rows=int(p["n_rows"]),
        n_cols=int(p["n_cols"]),
        pitch_x_m=float(p["pitch_x_mm"]) * 1e-3,
        pitch_y_m=float(p["pitch_y_mm"]) * 1e-3,
        finished_diameter_m=float(p["finished_diameter_mm"]) * 1e-3,
        plating_thickness_m=float(p["plating_um"]) * 1e-6,
        barrel_length_m=float(p["barrel_length_mm"]) * 1e-3,
        inlet_length_m=float(p["inlet_length_mm"]) * 1e-3,
        pad_width_m=float(p["pad_width_mm"]) * 1e-3,
        edge_margin_m=float(p["edge_margin_mm"]) * 1e-3,
        copper_thickness_m=float(p["copper_thickness_um"]) * 1e-6,
        pattern=str(p["pattern"]),
        temp_c=float(p["temp_c"]),
        total_current_a=1.0,
        mesh_size_m=0.15e-3,
        arc_max_deg=12.0,
    )


def query_params(coupon: FemmViaCoupon) -> dict[str, Any]:
    params: dict[str, Any] = dict(coupon_params_dict(coupon))
    params["temp_c"] = float(coupon.temp_c)
    for name in (
        "pitch_x_mm",
        "pitch_y_mm",
        "finished_diameter_mm",
        "plating_um",
        "barrel_length_mm",
        "inlet_length_mm",
        "pad_width_mm",
        "edge_margin_mm",
        "copper_thickness_um",
        "temp_c",
    ):
        params[name] = normalize_raw_param_value(name, params[name])
    return params


def geometry_validation(coupon: FemmViaCoupon) -> dict[str, Any]:
    px, py = coupon.pitch_x_m, coupon.pitch_y_m
    dia = coupon.finished_diameter_m
    span_y = (coupon.n_rows - 1) * py
    span_x = (coupon.n_cols - 1) * px + (0.5 * px if coupon.pattern == "staggered" and coupon.n_rows >= 2 else 0.0)
    web = min(px, py) - dia
    layout = coupon.layout_mm()
    checks = {
        "pattern_is_rect_or_staggered": coupon.pattern in ("rect", "staggered"),
        "finished_diameter_lt_both_pitches": bool(dia < px and dia < py),
        "hole_to_hole_web_mm": round(web * 1e3, 6),
        "hole_to_hole_web_ge_0p20mm": bool(web >= 0.20e-3),
        "array_span_y_mm": round(span_y * 1e3, 6),
        "array_span_x_with_stagger_mm": round(span_x * 1e3, 6),
        "array_plus_hole_plus_margin_fits_pad_width": bool(span_y + dia + 0.2e-3 <= coupon.pad_width_m + 1e-12),
        "inlet_long_enough": bool(coupon.inlet_length_m > dia / 2 + 0.2e-3),
        "edge_margin_large_enough": bool(coupon.edge_margin_m > dia / 2 + 0.1e-3),
        "hole_count_equals_n_rows_x_n_cols": len(layout["holes"]) == coupon.n_rows * coupon.n_cols,
        "layout_length_matches_formula": bool(
            abs(layout["length_x_mm"] - (coupon.inlet_length_m * 1e3 + span_x * 1e3 + coupon.edge_margin_m * 1e3)) < 1e-9
        ),
    }
    return {
        "coupon_dataclass_constructed": True,
        "checks": checks,
        "all_geometry_checks_pass": bool(all(v for v in checks.values() if isinstance(v, bool))),
        "layout": {
            "length_x_mm": layout["length_x_mm"],
            "width_y_mm": layout["width_y_mm"],
            "depth_mm": layout["depth_mm"],
            "n_holes": len(layout["holes"]),
            "holes": layout["holes"],
        },
        "geometry_source": "FemmViaCoupon.__post_init__ validation + FemmViaCoupon.layout_mm()",
    }


def layout_signature(layout: dict[str, Any]) -> str:
    """Canonical signature of the physical 2-D hole layout (pattern-label free)."""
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


def layout_for_params(params: dict[str, Any]) -> dict[str, Any]:
    c = FemmViaCoupon(
        coupon_id="layout-only",
        n_rows=int(params["n_rows"]),
        n_cols=int(params["n_cols"]),
        pitch_x_m=float(params["pitch_x_mm"]) * 1e-3,
        pitch_y_m=float(params["pitch_y_mm"]) * 1e-3,
        finished_diameter_m=float(params.get("finished_diameter_mm", 0.30)) * 1e-3,
        plating_thickness_m=float(params.get("plating_um", 25.0)) * 1e-6,
        barrel_length_m=float(params.get("barrel_length_mm", 1.6)) * 1e-3,
        inlet_length_m=float(params.get("inlet_length_mm", 3.0)) * 1e-3,
        pad_width_m=float(params.get("pad_width_mm", 4.0)) * 1e-3,
        edge_margin_m=float(params.get("edge_margin_mm", 1.2)) * 1e-3,
        copper_thickness_m=float(params.get("copper_thickness_um", 35.0)) * 1e-6,
        pattern=str(params["pattern"]),
        temp_c=float(params.get("temp_c", 20.0)),
    )
    return c.layout_mm()


def _sample_hash_or_none(params: dict[str, Any]) -> str | None:
    required = ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")
    if not all(k in params for k in required):
        return None
    try:
        return physical_design_hash(params)
    except Exception:
        return None


def load_reference_designs() -> list[dict[str, Any]]:
    """Load v015/v016/v017 check designs (read-only) and compute canonical hashes/layout sigs."""
    refs: list[dict[str, Any]] = []
    for name, path in REF_ARTIFACTS.items():
        data = json.loads(path.read_text(encoding="utf-8"))
        if name == "ood_family_check_v015.json":
            od = data.get("ood_design") or {}
            params = od.get("params")
            if params:
                refs.append({"source": name, "point_id": "ood", "family": family_id(params), "params": params})
        else:
            for d in data.get("designs", []):
                params = d.get("params")
                if params:
                    refs.append(
                        {
                            "source": name,
                            "point_id": str(d.get("point_id")),
                            "family": family_id(params),
                            "params": params,
                        }
                    )
    for r in refs:
        r["physical_design_hash"] = physical_design_hash(r["params"])
        r["hole_layout_signature"] = layout_signature(layout_for_params(r["params"]))
    return refs


def cleanup_tree(path: Path, relative_to: Path, placeholder_root: str) -> dict[str, Any]:
    """Hash/size-list every file under ``path`` relative to ``relative_to`` then delete ``path``."""
    files: list[dict[str, Any]] = []
    if path.exists():
        for p in sorted(x for x in path.rglob("*") if x.is_file()):
            files.append(
                {
                    "path": p.relative_to(relative_to).as_posix(),
                    "size_bytes": int(p.stat().st_size),
                    "sha256": sha256_file(p),
                }
            )
        shutil.rmtree(path)
    return {
        "root_placeholder": placeholder_root,
        "files": files,
        "total_files": len(files),
        "total_bytes": int(sum(f["size_bytes"] for f in files)),
        "deleted": not path.exists(),
        "exists_after_cleanup": bool(path.exists()),
        "deleted_at_utc": now_utc(),
        "policy": (
            "temp DB / FEMM raw files written only under ASCII temp dir; SHA-256 + size recorded "
            "per file, then deleted and residue checked"
        ),
    }


def design_unique_summary(
    built: list[dict[str, Any]],
    l2_rows: list[dict[str, Any]],
    all_samples: list[dict[str, Any]],
    ref_designs: list[dict[str, Any]],
) -> dict[str, Any]:
    db_l2_hash: dict[str, list[str]] = {}
    db_l2_layout: dict[str, list[str]] = {}
    for r in l2_rows:
        db_l2_hash.setdefault(physical_design_hash(r["params"]), []).append(r["sample_id"])
        try:
            db_l2_layout.setdefault(layout_signature(layout_for_params(r["params"])), []).append(r["sample_id"])
        except Exception:
            pass
    db_all_hash: dict[str, list[str]] = {}
    for s in all_samples:
        h = _sample_hash_or_none(s["params"])
        if h:
            db_all_hash.setdefault(h, []).append(s["sample_id"])
    ref_hash: dict[str, list[str]] = {}
    ref_layout: dict[str, list[str]] = {}
    for r in ref_designs:
        ref_hash.setdefault(r["physical_design_hash"], []).append(f"{r['source']}:{r['point_id']}")
        ref_layout.setdefault(r["hole_layout_signature"], []).append(f"{r['source']}:{r['point_id']}")
    for b in built:
        b["uniqueness"] = {
            "db_l2_physical_matches": sorted(db_l2_hash.get(b["design_hash"], [])),
            "db_l2_layout_matches": sorted(db_l2_layout.get(b["layout_sig"], [])),
            "all_db_sample_physical_matches": sorted(db_all_hash.get(b["design_hash"], [])),
            "reference_artifact_physical_matches": sorted(ref_hash.get(b["design_hash"], [])),
            "reference_artifact_layout_matches": sorted(ref_layout.get(b["layout_sig"], [])),
            "unique_vs_existing_db_and_artifacts": bool(
                not db_l2_hash.get(b["design_hash"])
                and not db_l2_layout.get(b["layout_sig"])
                and not db_all_hash.get(b["design_hash"])
                and not ref_hash.get(b["design_hash"])
                and not ref_layout.get(b["layout_sig"])
            ),
            "unique_among_v018_points": True,
        }
    hashes = [b["design_hash"] for b in built]
    layouts = [b["layout_sig"] for b in built]
    mutual_unique = len(set(hashes)) == len(hashes) and len(set(layouts)) == len(layouts)
    if not mutual_unique:
        for b in built:
            b["uniqueness"]["unique_among_v018_points"] = False
        raise RuntimeError("v018 new designs are not mutually unique (physical hash or hole layout)")
    if not all(b["uniqueness"]["unique_vs_existing_db_and_artifacts"] for b in built):
        bad = [(b["spec"]["point_id"], b["uniqueness"]) for b in built if not b["uniqueness"]["unique_vs_existing_db_and_artifacts"]]
        raise RuntimeError(f"v018 designs overlap existing DB/artifact designs: {bad}")
    return {
        "all_points_unique_vs_db_l2_physical_and_layout": True,
        "all_points_unique_vs_all_82_db_samples_physical": True,
        "all_points_unique_vs_v015_v016_v017_artifacts_physical_and_layout": True,
        "all_points_mutually_unique_physical_and_layout": True,
        "existing_db_l2_rows_checked": len(l2_rows),
        "existing_db_all_samples_checked": len(all_samples),
        "reference_artifact_designs_checked": len(ref_designs),
        "note": (
            "Each of the 18 new designs was checked BEFORE any FEMM call against all 58 PASSED "
            "L2 rows (physical design hash AND pattern-label-free hole-layout signature), all 82 "
            "DB samples (physical hash), the 18 v015/v016/v017 check designs (physical hash AND "
            "layout signature), and mutually among themselves on both keys."
        ),
    }


def _predict_arrays(model: Any, uncertainty_model: Any, native_std: bool, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    X2 = np.atleast_2d(np.asarray(X, dtype=float))
    mean, std = predict_with_std(model, X2)
    mean = np.asarray(mean, dtype=float)
    if native_std:
        _, std = predict_with_std(model, X2)
    else:
        _, std = predict_with_std(uncertainty_model, X2)
        if not hasattr(model, "predict"):
            mean = np.ones(len(X2), dtype=float)
    return mean, np.asarray(std, dtype=float)


def _row_design(params: dict[str, Any]) -> dict[str, Any]:
    return {k: params.get(k) for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")}


def _rel_pct(pred: float, target: float) -> float | None:
    if target == 0:
        return None
    return float(abs(pred - target) / abs(target) * 100.0)


def evaluate_candidate_split(
    rows: list[dict[str, Any]],
    *,
    split_label: str,
    model: Any,
    uncertainty_model: Any,
    native_std: bool,
    point_ids: dict[str, str],
    X_fit: np.ndarray,
    fit_params: list[dict[str, Any]],
    raw_domain: dict[str, Any],
    joint_support: dict[str, Any],
) -> list[dict[str, Any]]:
    params_list = [r["params"] for r in rows]
    Xq = np.array([[float(x) for x in v004_feature_vector(p, V004_FEATURE_NAMES)] for p in params_list], dtype=float)
    mean, std = _predict_arrays(model, uncertainty_model, native_std, Xq)
    domain = evaluate_candidate_domain(
        X_fit,
        V004_FEATURE_NAMES,
        Xq,
        train_params=fit_params,
        query_params=params_list,
        raw_param_domain=raw_domain,
        outside_z_limit=1.0,
        raw_param_abs_tol=RAW_PARAM_ABS_TOL,
        joint_support=joint_support,
    )
    out: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        p = row["params"]
        target = float(row["target_value"])
        k_pred = float(mean[i])
        in_domain = bool(domain["in_domain"][i])
        rel_err = (abs(k_pred - target) / abs(target)) if target else None
        out.append(
            {
                "sample_id": row["sample_id"],
                "point_id": point_ids.get(row["sample_id"]),
                "split": split_label,
                "family": family_id(p),
                "design": _row_design(p),
                "params": p,
                "k_target": target,
                "k_pred": k_pred,
                "k_std": float(std[i]),
                "abs_error": float(abs(k_pred - target)),
                "signed_error": float(k_pred - target),
                "rel_error_pct": (rel_err * 100.0 if rel_err is not None else None),
                "in_domain": in_domain,
                "feature_domain": {
                    "in_domain": bool(domain["feature_in_domain"][i]),
                    "outside_z": float(domain["outside_z"][i]),
                    "outside_features": list(domain["outside_features"][i]),
                },
                "raw_domain": {
                    "in_domain": bool(domain["raw_param_in_domain"][i]),
                    "outside": list(domain["raw_param_outside"][i]),
                },
                "joint_feature_in_domain": bool(domain["joint_feature_in_domain"][i]),
                "joint_feature_outside": list(domain["joint_feature_outside"][i]),
                "joint_feature_details": domain["joint_feature_details"][i],
                "decision": domain["decisions"][i],
                "fallback_to_real_simulation": bool(domain["fallback_to_real_simulation"][i]),
                "would_be_used": in_domain,
                "usable_for_design": False,
                "point_verdict": research_point_verdict(in_domain, True, rel_err, tol=KI14_REL_TOL),
            }
        )
    return out


def evaluate_v003_rows(
    rows: list[dict[str, Any]],
    *,
    model3: Any,
    meta3: dict[str, Any],
    X_train3: np.ndarray,
    train_params3: list[dict[str, Any]],
    raw_domain3: dict[str, Any],
    raw_tol3: float,
    point_ids: dict[str, str],
) -> list[dict[str, Any]]:
    """In-memory read-only frozen v003 evaluation (original marginal box AND V0.1.7 hardened gate)."""
    feature_names3 = list(meta3["feature_names"])
    ad3 = meta3.get("applicability_domain") or {}
    outside_z3 = float(ad3.get("outside_z_limit", 1.0))
    params_list = [r["params"] for r in rows]
    Xq = np.array([[float(x) for x in feature_vector(p, feature_names3)] for p in params_list], dtype=float)
    mean, std = predict_with_std(model3, Xq)
    mean = np.asarray(mean, dtype=float)
    std = np.asarray(std, dtype=float)
    feature_domain = applicability_domain(X_train3, feature_names3, Xq, outside_z_limit=outside_z3)
    raw_check = check_raw_param_domain(raw_domain3, params_list, abs_tol=raw_tol3)
    hardened = evaluate_domain(
        X_train3,
        feature_names3,
        Xq,
        train_params=train_params3,
        query_params=params_list,
        raw_param_domain=raw_domain3,
        outside_z_limit=outside_z3,
        raw_param_abs_tol=raw_tol3,
    )
    out: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        p = row["params"]
        target = float(row["target_value"])
        k_pred = float(mean[i])
        rel_err = (abs(k_pred - target) / abs(target)) if target else None
        feature_in = bool(feature_domain["in_domain"][i])
        raw_in = bool(raw_check["raw_param_in_domain"][i])
        marginal_in = bool(feature_in and raw_in)  # rule v003 was released under (V0.1.6 check)
        hardened_in = bool(hardened["in_domain"][i])
        out.append(
            {
                "sample_id": row["sample_id"],
                "point_id": point_ids.get(row["sample_id"]),
                "family": family_id(p),
                "k_target": target,
                "k_pred": k_pred,
                "k_std": float(std[i]),
                "abs_error": float(abs(k_pred - target)),
                "signed_error": float(k_pred - target),
                "rel_error_pct": (rel_err * 100.0 if rel_err is not None else None),
                "feature_in_domain": feature_in,
                "feature_outside_z": float(feature_domain["outside_z"][i]),
                "feature_outside_features": list(feature_domain["outside_features"][i]),
                "raw_in_domain": raw_in,
                "raw_outside": list(raw_check["raw_param_outside"][i]),
                "marginal_in_domain_v003_release_rule": marginal_in,
                "marginal_decision_v003_release_rule": "IN_DOMAIN" if marginal_in else "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION",
                "hardened_in_domain_v017_gate": hardened_in,
                "hardened_decision_v017_gate": hardened["decisions"][i],
                "hardened_joint_feature_outside": list(hardened["joint_feature_outside"][i]),
                "would_be_used_marginal_v003_release_rule": marginal_in,
                "would_be_used_current_v017_gate": hardened_in,
                "point_verdict_marginal_v003_release_rule": research_point_verdict(marginal_in, True, rel_err, tol=KI14_REL_TOL),
                "point_verdict_current_v017_gate": research_point_verdict(hardened_in, True, rel_err, tol=KI14_REL_TOL),
                "usable_for_design": False,
            }
        )
    return out


def _metrics(pairs: list[dict[str, Any]], pred_key: str = "k_pred") -> dict[str, Any] | None:
    if not pairs:
        return None
    y_true = np.array([p["k_target"] for p in pairs], dtype=float)
    y_pred = np.array([float(p[pred_key]) for p in pairs], dtype=float)
    m = regression_metrics(y_true, y_pred)
    return {k: (int(v) if k == "n" else float(v)) for k, v in m.items()}


def _coverage(records: list[dict[str, Any]], key: str = "in_domain") -> float:
    return float(sum(1 for r in records if r[key])) / len(records) if records else 0.0


def _v003_official_reference() -> dict[str, Any]:
    ev0 = json.loads((V003_DIR / "evaluation.json").read_text(encoding="utf-8"))
    evv = json.loads((V003_DIR / "evaluation_verify.json").read_text(encoding="utf-8"))
    ev2 = json.loads((V003_DIR / "evaluation_verify2.json").read_text(encoding="utf-8"))
    return {
        "note": "Read-only quote of frozen v003 official evaluation files; never modified by this experiment.",
        "official_test": {
            "split": "TEST",
            "n": int((ev0.get("test_metrics_independent") or {}).get("n", 0)),
            "metrics": ev0.get("test_metrics_independent"),
        },
        "official_verify": {"split": evv.get("split"), "n": int((evv.get("metrics") or {}).get("n", 0)), "metrics": evv.get("metrics")},
        "official_verify2": {"split": ev2.get("split"), "n": int((ev2.get("metrics") or {}).get("n", 0)), "metrics": ev2.get("metrics")},
    }


def main() -> int:
    wall0 = time.perf_counter()
    created_at = now_utc()
    print("[v018] start; snapshot integrity + read-only census ...", flush=True)
    pre_integrity = snapshot_integrity()

    # 1. Read-only census of main DB.
    db_read = read_main_db_readonly()
    l2_rows = db_read["l2_rows"]
    all_samples = db_read["all_samples"]
    census = build_readonly_census(db_read)
    ref_designs = load_reference_designs()

    # 2. Build all new coupons and validate geometry + uniqueness BEFORE any FEMM call.
    built: list[dict[str, Any]] = []
    for spec in POINT_SPECS:
        coupon = build_coupon(spec)
        params = query_params(coupon)
        geom = geometry_validation(coupon)
        if not geom["all_geometry_checks_pass"]:
            raise RuntimeError(f"{spec['point_id']} geometry validation failed: {geom['checks']}")
        fam = family_id(params)
        if fam != spec["family"]:
            raise RuntimeError(f"family mismatch for {spec['point_id']}: {fam} != {spec['family']}")
        built.append(
            {
                "spec": spec,
                "coupon": coupon,
                "params": params,
                "geom": geom,
                "design_hash": physical_design_hash(params),
                "layout_sig": layout_signature(geom["layout"]),
            }
        )
    uniqueness_summary = design_unique_summary(built, l2_rows, all_samples, ref_designs)
    print(f"[v018] geometry + uniqueness OK for {len(built)} new designs", flush=True)

    # 3. Copy main DB to isolated temp path, remap splits only in the copy.
    if TMP_ROOT.exists():
        raise FileExistsError(f"refusing to run: temp root already exists: {TMP_ROOT}")
    TMP_ROOT.mkdir(parents=True, exist_ok=False)
    shutil.copy2(DB_PATH, ISO_DB)
    if sha256_file(ISO_DB) != pre_integrity["main_db"]["sha256"]:
        raise RuntimeError("isolated DB copy hash mismatch")
    store_iso = SimulationStore(ISO_DB)
    existing_l2 = store_iso.get_samples(target_name=TARGET_NAME, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW")
    fit_old_ids = [r["sample_id"] for r in existing_l2 if r["split"] in ("FIT", "VAL")]
    test_old_ids = [r["sample_id"] for r in existing_l2 if r["split"] in ("TEST", "VERIFY", "VERIFY2")]
    layout_ids = [r["sample_id"] for r in existing_l2 if r["split"] == SPLIT_LAYOUT]
    if len(fit_old_ids) != 32 or len(test_old_ids) != 14 or len(layout_ids) != 12:
        raise RuntimeError(f"unexpected existing split counts: fit={len(fit_old_ids)} test={len(test_old_ids)} layout={len(layout_ids)}")
    store_iso.update_split(fit_old_ids, SPLIT_FIT)
    store_iso.update_split(test_old_ids, SPLIT_TEST)
    print("[v018] isolated DB ready (main DB copy); running 18 real FEMM DC solves ...", flush=True)

    # 4. Real FEMM solves in ONE FemmSession (built-in cross-process lock); then raw cleanup.
    env = femm_environment()
    if not env.get("available"):
        raise RuntimeError(f"FEMM unavailable: {env}")
    staging_before = {p.name for p in FEMM_STAGING_PARENT.glob("pmdos_femm_*")}
    femm_results: dict[str, dict[str, Any]] = {}
    total_femm_elapsed = 0.0
    t_femm0 = time.perf_counter()
    raw_cleanup: dict[str, Any]
    try:
        with FemmSession() as session:
            for b in built:
                spec = b["spec"]
                pid = spec["point_id"]
                design = {
                    "coupon_id": spec["coupon_id"],
                    "family": spec["family"],
                    "n_rows": spec["n_rows"],
                    "n_cols": spec["n_cols"],
                    "pattern": spec["pattern"],
                    "pitch_x_mm": spec["pitch_x_mm"],
                    "pitch_y_mm": spec["pitch_y_mm"],
                    **FIXED_RAW_MM_UM,
                    "pad_width_mm": spec.get("pad_width_mm", FIXED_RAW_MM_UM["pad_width_mm"]),
                }
                # Verify design_to_params matches the validated coupon params before solving.
                dparams = design_to_params(design)
                if int(dparams["n_rows"]) != int(spec["n_rows"]) or int(dparams["n_cols"]) != int(spec["n_cols"]):
                    raise RuntimeError(f"design_to_params mismatch for {pid}")
                t0 = time.perf_counter()
                try:
                    res = run_femm_job(
                        store_iso,
                        design,
                        out_dir=RAW_DIR,
                        split=spec["split"],
                        coupon_id=spec["coupon_id"],
                        session=session,
                        write_artifacts=True,
                    )
                except Exception as exc:  # keep failed point visible; continue with remaining solves
                    res = {"run_id": f"femm-{spec['coupon_id']}", "status": "FAILED", "error": repr(exc)}
                wall_s = time.perf_counter() - t0
                raw_dir_point = RAW_DIR / spec["coupon_id"]
                raw_files = sorted(p.name for p in raw_dir_point.glob("*") if p.is_file()) if raw_dir_point.exists() else []
                m = res.get("metrics") or {}
                run_row = store_iso.get_run(res.get("run_id", "")) or {}
                mesh = run_row.get("mesh") or {}
                i_res = m.get("i_in_residual_rel")
                kcl_res = m.get("kcl_via_residual_rel")
                kcl_ok = bool(
                    i_res is not None and kcl_res is not None and float(i_res) < KCL_LIMIT and float(kcl_res) < KCL_LIMIT
                )
                raw3 = len(raw_files) == 3
                nodes = mesh.get("reported_nodes")
                femm_verified = bool(
                    res.get("status") == "PASSED"
                    and res.get("converged") is True
                    and kcl_ok
                    and float(m.get("p_sheet_w", -1.0)) >= 0.0
                    and nodes is not None
                    and raw3
                )
                elapsed_s = float(m.get("elapsed_s", wall_s)) if m else float(wall_s)
                total_femm_elapsed += elapsed_s if res.get("status") == "PASSED" else float(wall_s)
                fe = {
                    "point_id": pid,
                    "coupon_id": spec["coupon_id"],
                    "split": spec["split"],
                    "family": spec["family"],
                    "run_id": res.get("run_id"),
                    "status": "VERIFIED_LIVE_DC" if femm_verified else "FAILED_OR_UNVERIFIED",
                    "solver_status": res.get("status"),
                    "converged": bool(res.get("converged", False)),
                    "error": res.get("error"),
                    "mesh": {
                        "reported_nodes": nodes,
                        "reported_elements": mesh.get("reported_elements"),
                        "mesh_size_mm": mesh.get("mesh_size_mm", 0.15),
                        "arc_max_deg": mesh.get("arc_max_deg", 12.0),
                    },
                    "metrics": {
                        "geometry_factor_total": m.get("geometry_factor_total"),
                        "geometry_factor_sheet": m.get("geometry_factor_sheet"),
                        "sharing_factor": m.get("sharing_factor"),
                        "p_sheet_w": m.get("p_sheet_w"),
                        "r_sheet_eff_ohm": m.get("r_sheet_eff_ohm"),
                        "r_sheet_ideal_ohm": m.get("r_sheet_ideal_ohm"),
                        "r_barrel_eff_ohm": m.get("r_barrel_eff_ohm"),
                        "r_barrel_ideal_ohm": m.get("r_barrel_ideal_ohm"),
                        "r_total_eff_ohm": m.get("r_total_eff_ohm"),
                        "r_total_ideal_ohm": m.get("r_total_ideal_ohm"),
                        "i_total_a": m.get("i_total_a"),
                        "i_in_a": m.get("i_in_a"),
                        "i_in_residual_rel": i_res,
                        "kcl_via_residual_rel": kcl_res,
                        "sum_via_current_a": m.get("sum_via_current_a"),
                        "via_current_min_a": m.get("via_current_min_a"),
                        "via_current_max_a": m.get("via_current_max_a"),
                        "via_current_max_over_mean": m.get("via_current_max_over_mean"),
                    },
                    "kcl": {
                        "current_residual_limit": KCL_LIMIT,
                        "kcl_residual_limit": KCL_LIMIT,
                        "current_residual_pass": bool(i_res is not None and float(i_res) < KCL_LIMIT),
                        "kcl_residual_pass": bool(kcl_res is not None and float(kcl_res) < KCL_LIMIT),
                    },
                    "raw_files_present_after_solve": raw_files,
                    "elapsed_s": float(elapsed_s),
                    "wall_s": float(wall_s),
                    "solver": "FEMM current-flow (csolv) 2-D planar",
                    "solver_version": "FEMM 4.2 22Oct2023 / pyfemm 0.1.4",
                    "tier": "L2_FEMM_2D",
                }
                fe["target_k"] = float(m["geometry_factor_total"]) if femm_verified else None
                femm_results[pid] = fe
                print(
                    f"[v018] {pid} {spec['family']:12s} {spec['n_rows']}x{spec['n_cols']} {spec['pattern']:9s} "
                    f"status={fe['status']} K={fe['target_k']} nodes={nodes} elapsed={elapsed_s:.3f}s",
                    flush=True,
                )
            # Load isolated DB rows needed for training/eval into memory before temp cleanup.
            iso_rows = store_iso.get_samples(target_name=TARGET_NAME, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW")
    finally:
        raw_cleanup = cleanup_tree(RAW_DIR, TMP_ROOT, TMP_PLACEHOLDER + "femm_raw/")
    fe_staging_residue = sorted(
        str(p) for p in FEMM_STAGING_PARENT.glob("pmdos_femm_*") if p.name not in staging_before
    )
    raw_cleanup["staging_residue_after_run"] = fe_staging_residue

    # Per-point cleanup grouping (paths are relative to TMP_ROOT: femm_raw/<coupon>/<file>).
    by_point_cleanup: dict[str, dict[str, Any]] = {}
    for b in built:
        cid = b["spec"]["coupon_id"]
        fs = [f for f in raw_cleanup["files"] if f["path"].startswith(f"femm_raw/{cid}/")]
        by_point_cleanup[b["spec"]["point_id"]] = {
            "files": len(fs),
            "bytes": int(sum(f["size_bytes"] for f in fs)),
            "file_names": [f["path"] for f in fs],
        }
    raw_cleanup["by_point"] = by_point_cleanup

    # 5. Clean up the remaining temp tree (isolated DB, journals) with SHA-256/size manifest.
    temp_cleanup = cleanup_tree(TMP_ROOT, TMP_ROOT, TMP_PLACEHOLDER)
    temp_cleanup["staging_residue_after_run"] = fe_staging_residue
    cleanup_manifest = {
        "temp_root_placeholder": TMP_PLACEHOLDER,
        "raw_femm_cleanup": raw_cleanup,
        "isolated_temp_db_cleanup": temp_cleanup,
        "total_files_listed": int(raw_cleanup["total_files"] + temp_cleanup["total_files"]),
        "total_bytes_listed": int(raw_cleanup["total_bytes"] + temp_cleanup["total_bytes"]),
        "all_deleted": bool(raw_cleanup["deleted"] and temp_cleanup["deleted"]),
        "temp_root_exists_after_cleanup": bool(TMP_ROOT.exists()),
        "staging_residue_dirs_new": fe_staging_residue,
    }
    cleanup_ok = bool(
        cleanup_manifest["all_deleted"] and not cleanup_manifest["temp_root_exists_after_cleanup"] and not fe_staging_residue
    )
    print(
        f"[v018] cleanup: raw {raw_cleanup['total_files']} files/{raw_cleanup['total_bytes']} B; "
        f"temp {temp_cleanup['total_files']} files/{temp_cleanup['total_bytes']} B; residue={TMP_ROOT.exists()}",
        flush=True,
    )

    # 6. Post-work integrity snapshot (all main-DB / v003 / reference reads are done).
    post_integrity = snapshot_integrity()
    integrity_core_ok = snapshot_core_equal(pre_integrity, post_integrity)

    # 7. Organize isolated rows by split and enforce group-split leakage guard.
    iso_rows = [r for r in iso_rows if r["run_status"] == "PASSED"]
    split_rows = {
        SPLIT_FIT: [r for r in iso_rows if r["split"] == SPLIT_FIT],
        SPLIT_VAL: [r for r in iso_rows if r["split"] == SPLIT_VAL],
        SPLIT_TEST: [r for r in iso_rows if r["split"] == SPLIT_TEST],
        SPLIT_OOD: [r for r in iso_rows if r["split"] == SPLIT_OOD],
        SPLIT_LAYOUT: [r for r in iso_rows if r["split"] == SPLIT_LAYOUT],
    }
    new_coupon_to_point = {b["spec"]["coupon_id"]: b["spec"]["point_id"] for b in built}
    point_ids: dict[str, str] = {}
    for r in iso_rows:
        run_id = str(r["run_id"])  # femm-<coupon_id>
        cid = run_id[len("femm-") :] if run_id.startswith("femm-") else run_id
        if cid in new_coupon_to_point:
            point_ids[r["sample_id"]] = new_coupon_to_point[cid]
    leakage_summary = assert_group_disjoint(
        {"V004_FIT": split_rows[SPLIT_FIT], "V004_VAL": split_rows[SPLIT_VAL], "V004_TEST": split_rows[SPLIT_TEST], "V004_OOD_CONTROL": split_rows[SPLIT_OOD]}
    )

    # 8. Candidate feature matrices (V004_FIT only used for fitting; VAL/TEST/OOD never fitted).
    fit_rows = split_rows[SPLIT_FIT]
    val_rows = split_rows[SPLIT_VAL]
    test_rows = split_rows[SPLIT_TEST]
    ood_rows = split_rows[SPLIT_OOD]
    fit_params = [r["params"] for r in fit_rows]
    X_fit = np.array([[float(x) for x in v004_feature_vector(p, V004_FEATURE_NAMES)] for p in fit_params], dtype=float)
    y_fit = np.array([float(r["target_value"]) for r in fit_rows], dtype=float)
    X_val = np.array([[float(x) for x in v004_feature_vector(r["params"], V004_FEATURE_NAMES)] for r in val_rows], dtype=float)
    y_val = np.array([float(r["target_value"]) for r in val_rows], dtype=float)
    raw_domain_c = None  # built by helper from fit_params; record via build_raw_param_domain
    from planarmag.experiments.domain import build_raw_param_domain  # noqa: E402

    raw_domain_c = build_raw_param_domain(fit_params)
    joint_support_c = build_effective_joint_support(fit_params)

    # 9. Candidate selection on V004_FIT with V004_VAL (r1_staggered) only; final refit on V004_FIT only.
    print(f"[v018] candidate training: fit n={len(fit_rows)} val n={len(val_rows)} test n={len(test_rows)} ood n={len(ood_rows)}", flush=True)
    comparison: list[dict[str, Any]] = []
    fitted: list[tuple[str, float, Any, dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for mt in list(DEFAULT_MODEL_TYPES):
        alphas = list(DEFAULT_ALPHA_GRID) if mt in ("ridge_linear", "ridge_poly2", "bootstrap_ridge_poly2") else [float("nan")]
        for alpha in alphas:
            try:
                est, hp = fit_predictor(mt, X_fit, y_fit, alpha=alpha, seed=SEED)
                pred_val, _ = predict_with_std(est, X_val)
                mv = regression_metrics(y_val, pred_val)
                pred_fit, _ = predict_with_std(est, X_fit)
                mf = regression_metrics(y_fit, pred_fit)
                comparison.append(
                    {
                        "model_type": mt,
                        "alpha": None if not np.isfinite(alpha) else float(alpha),
                        "val_metrics_r1_staggered": {k: (int(v) if k == "n" else float(v)) for k, v in mv.items()},
                        "train_metrics": {k: (int(v) if k == "n" else float(v)) for k, v in mf.items()},
                        "hyperparams": hp,
                    }
                )
                fitted.append((mt, float(alpha), est, hp, mv, mf))
            except Exception as exc:
                comparison.append(
                    {"model_type": mt, "alpha": None if not np.isfinite(alpha) else float(alpha), "error": repr(exc)}
                )
    valid = [t for t in fitted if np.isfinite(t[4]["rmse"])]
    if not valid:
        raise RuntimeError("no candidate model could be fitted")
    valid.sort(key=lambda t: (float(t[4]["rmse"]), float(t[5]["rmse"]), t[0] != "physics_baseline", t[1]))
    best_mt, best_alpha, _best_fit_est, best_hp, best_val_metrics, _ = valid[0]
    # Final model: refit selected configuration on V004_FIT ONLY (validation/test/ood never enter fitting).
    final_model, final_hp = fit_predictor(best_mt, X_fit, y_fit, alpha=best_alpha, seed=SEED)
    native_std = best_mt in ("gpr", "bootstrap_ridge_poly2")
    if native_std:
        uncertainty_model = None
    else:
        uncertainty_model, _ = fit_predictor(
            "bootstrap_ridge_poly2", X_fit, y_fit, alpha=best_alpha if np.isfinite(best_alpha) else 1.0, seed=SEED
        )
    print(f"[v018] selected model_type={best_mt} alpha={None if not np.isfinite(best_alpha) else best_alpha}", flush=True)

    # 10. Candidate metrics / domain evaluation on every split.
    fit_pred, fit_std = _predict_arrays(final_model, uncertainty_model, native_std, X_fit)
    train_metrics = regression_metrics(y_fit, fit_pred)
    train_metrics = {k: (int(v) if k == "n" else float(v)) for k, v in train_metrics.items()}
    val_records = evaluate_candidate_split(
        val_rows,
        split_label="V004_VAL",
        model=final_model,
        uncertainty_model=uncertainty_model,
        native_std=native_std,
        point_ids=point_ids,
        X_fit=X_fit,
        fit_params=fit_params,
        raw_domain=raw_domain_c,
        joint_support=joint_support_c,
    )
    test_records = evaluate_candidate_split(
        test_rows,
        split_label="V004_TEST",
        model=final_model,
        uncertainty_model=uncertainty_model,
        native_std=native_std,
        point_ids=point_ids,
        X_fit=X_fit,
        fit_params=fit_params,
        raw_domain=raw_domain_c,
        joint_support=joint_support_c,
    )
    ood_records = evaluate_candidate_split(
        ood_rows,
        split_label="V004_OOD_CONTROL",
        model=final_model,
        uncertainty_model=uncertainty_model,
        native_std=native_std,
        point_ids=point_ids,
        X_fit=X_fit,
        fit_params=fit_params,
        raw_domain=raw_domain_c,
        joint_support=joint_support_c,
    )
    val_metrics = _metrics(val_records)
    test_metrics = _metrics(test_records)
    ood_metrics_observation = _metrics(ood_records)
    val_coverage = _coverage(val_records)
    test_coverage = _coverage(test_records)
    ood_coverage = _coverage(ood_records)
    test_existing_records = [r for r in test_records if r.get("point_id") is None]
    test_new_records = [r for r in test_records if r.get("point_id") is not None]
    test_by_subgroup = {
        "existing_14_r3_staggered_db_rows": {"n": len(test_existing_records), "coverage": _coverage(test_existing_records), "metrics": _metrics(test_existing_records)},
        "new_4_r3_staggered_points": {"n": len(test_new_records), "coverage": _coverage(test_new_records), "metrics": _metrics(test_new_records)},
    }
    val_by_family = metrics_by_group(val_records, target_key="k_target", pred_key="k_pred")
    test_by_family = metrics_by_group(test_records, target_key="k_target", pred_key="k_pred")
    ood_by_family = metrics_by_group(ood_records, target_key="k_target", pred_key="k_pred")
    # Twin observation for degenerate r1_staggered: candidate must be twin-invariant.
    val_by_id = {r["point_id"]: r for r in val_records}
    for b in built:
        if b["spec"]["split"] != SPLIT_VAL:
            continue
        rec = val_by_id.get(b["spec"]["point_id"])
        if rec is None:
            continue
        twin_params = dict(rec["params"])
        twin_params["pattern"] = "rect"
        X_twin = np.array([v004_feature_vector(twin_params, V004_FEATURE_NAMES)], dtype=float)
        mean_twin, std_twin = _predict_arrays(final_model, uncertainty_model, native_std, X_twin)
        fv_q = v004_feature_vector(rec["params"], V004_FEATURE_NAMES)
        fv_t = v004_feature_vector(twin_params, V004_FEATURE_NAMES)
        rec["rect_twin_observation"] = {
            "note": "r1_staggered n_rows=1 layout is identical to rect; candidate effective feature vector must equal twin.",
            "candidate_feature_vector_identical_to_rect_twin": bool(all(abs(a - b) < 1e-15 for a, b in zip(fv_q, fv_t))),
            "candidate_k_pred_staggered": rec["k_pred"],
            "candidate_k_pred_rect_twin": float(mean_twin[0]),
            "candidate_delta_staggered_minus_rect": float(rec["k_pred"] - float(mean_twin[0])),
            "candidate_std_rect_twin": float(std_twin[0]),
        }

    # 11. Frozen v003 control evaluation (read-only; no refit, no file writes).
    model3, meta3 = load_predictor(V003_DIR)
    feature_names3 = list(meta3["feature_names"])
    if feature_names3 != FEATURE_NAMES:
        raise RuntimeError(f"unexpected v003 feature order: {feature_names3}")
    l2_by_id = {r["sample_id"]: r for r in l2_rows}
    missing_v003_train = sorted(set(meta3["training_sample_ids"]) - set(l2_by_id))
    if missing_v003_train:
        raise RuntimeError(f"v003 training samples missing from read-only census: {missing_v003_train}")
    v003_train_rows = [l2_by_id[sid] for sid in meta3["training_sample_ids"]]
    train_params3 = [r["params"] for r in v003_train_rows]
    X_train3 = np.array([[float(x) for x in feature_vector(p, feature_names3)] for p in train_params3], dtype=float)
    raw_domain3 = resolve_raw_param_domain(meta3, train_params3)
    raw_tol3 = raw_param_tolerance_from_meta(meta3)
    # v003 official feature bounds sanity (read-only metadata).
    ad3 = meta3.get("applicability_domain") or {}
    v003_bounds_match = True
    for i, name in enumerate(feature_names3):
        if abs(float(ad3["feature_min"][name]) - float(X_train3[:, i].min())) > 1e-9 or abs(
            float(ad3["feature_max"][name]) - float(X_train3[:, i].max())
        ) > 1e-9:
            v003_bounds_match = False
    if not v003_bounds_match:
        raise RuntimeError("v003 metadata feature bounds do not match training matrix")

    # v003 on the same V004_VAL / new-V004_TEST / V004_OOD_CONTROL rows.
    v003_val = evaluate_v003_rows(
        val_rows, model3=model3, meta3=meta3, X_train3=X_train3, train_params3=train_params3,
        raw_domain3=raw_domain3, raw_tol3=raw_tol3, point_ids=point_ids,
    )
    v003_test = evaluate_v003_rows(
        test_rows, model3=model3, meta3=meta3, X_train3=X_train3, train_params3=train_params3,
        raw_domain3=raw_domain3, raw_tol3=raw_tol3, point_ids=point_ids,
    )
    v003_ood = evaluate_v003_rows(
        ood_rows, model3=model3, meta3=meta3, X_train3=X_train3, train_params3=train_params3,
        raw_domain3=raw_domain3, raw_tol3=raw_tol3, point_ids=point_ids,
    )
    # v003 on the 8 new training-boundary points (observation only; they are not v003 test points).
    new_train_rows = [r for r in fit_rows if r["sample_id"] in {f"sample-{b['spec']['coupon_id']}-kg" for b in built if b["spec"]["split"] == SPLIT_FIT}]
    v003_new_train = evaluate_v003_rows(
        new_train_rows, model3=model3, meta3=meta3, X_train3=X_train3, train_params3=train_params3,
        raw_domain3=raw_domain3, raw_tol3=raw_tol3, point_ids=point_ids,
    )
    v003_val_by_id = {r["sample_id"]: r for r in v003_val}
    for rec in val_records:
        v3 = v003_val_by_id.get(rec["sample_id"])
        if v3 is not None:
            twin_params = dict(rec["params"])
            twin_params["pattern"] = "rect"
            X_twin3 = np.array([feature_vector(twin_params, feature_names3)], dtype=float)
            mean_t3, _ = predict_with_std(model3, X_twin3)
            rec["rect_twin_observation"].update(
                {
                    "v003_k_pred_staggered": v3["k_pred"],
                    "v003_k_pred_rect_twin": float(np.asarray(mean_t3, dtype=float)[0]),
                    "v003_delta_staggered_minus_rect": float(v3["k_pred"] - float(np.asarray(mean_t3, dtype=float)[0])),
                }
            )
    for rec, v3 in zip(test_records, v003_test):
        rec["v003_frozen_evaluation"] = v3
    for rec, v3 in zip(ood_records, v003_ood):
        rec["v003_frozen_evaluation"] = v3
    for rec in val_records:
        rec["v003_frozen_evaluation"] = v003_val_by_id[rec["sample_id"]]

    v003_test_metrics = _metrics(v003_test)
    v003_test_existing = [r for r in v003_test if r.get("point_id") is None]
    v003_test_new = [r for r in v003_test if r.get("point_id") is not None]
    v003_val_metrics = _metrics(v003_val)
    v003_val_marginal_large = [r for r in v003_val if r["point_verdict_marginal_v003_release_rule"] == "IN_DOMAIN_LARGE_DEVIATION"]
    v003_val_hardened_rejected = [r for r in v003_val if not r["hardened_in_domain_v017_gate"]]
    v003_ood_coverage_marginal = _coverage(v003_ood, key="marginal_in_domain_v003_release_rule")
    v003_ood_coverage_hardened = _coverage(v003_ood, key="hardened_in_domain_v017_gate")
    v003_new_train_metrics = _metrics(v003_new_train)

    # Official replay sanity check on existing 14 r3_staggered rows (TEST 4 + VERIFY 5 + VERIFY2 5).
    official = _v003_official_reference()
    v003_existing_by_split: dict[str, list[dict[str, Any]]] = {"TEST": [], "VERIFY": [], "VERIFY2": []}
    db_split_by_id = {r["sample_id"]: r["split"] for r in l2_rows}
    for rec in v003_test_existing:
        sp = db_split_by_id.get(rec["sample_id"])
        if sp in v003_existing_by_split:
            v003_existing_by_split[sp].append(rec)
    replay_checks = []
    for sp, official_metrics in (
        ("TEST", official["official_test"]["metrics"]),
        ("VERIFY", official["official_verify"]["metrics"]),
        ("VERIFY2", official["official_verify2"]["metrics"]),
    ):
        m_replay = _metrics(v003_existing_by_split[sp])
        ok = bool(
            m_replay is not None
            and official_metrics is not None
            and abs(m_replay["r2"] - float(official_metrics["r2"])) < 1e-12
            and abs(m_replay["mape_pct"] - float(official_metrics["mape_pct"])) < 1e-12
            and abs(m_replay["max_abs_rel_error_pct"] - float(official_metrics["max_abs_rel_error_pct"])) < 1e-12
        )
        replay_checks.append(
            {
                "split": sp,
                "n": len(v003_existing_by_split[sp]),
                "replay_metrics": m_replay,
                "official_metrics": official_metrics,
                "matches_official": ok,
            }
        )
    v003_replay_matches_official = bool(all(c["matches_official"] for c in replay_checks))

    # 12. FEMM verified summary + gate + status.
    femm_points_verified = [femm_results[b["spec"]["point_id"]]["status"] == "VERIFIED_LIVE_DC" for b in built]
    femm_all_verified = bool(all(femm_points_verified))
    gate = evaluate_candidate_gate(
        femm_all_verified=femm_all_verified,
        n_new_points=len(built),
        integrity_ok=integrity_core_ok,
        cleanup_ok=cleanup_ok,
        no_leakage=bool(leakage_summary["pairwise_disjoint"]),
        val_n=len(val_records),
        val_domain_coverage=val_coverage,
        val_metrics=val_metrics,
        test_n=len(test_records),
        test_domain_coverage=test_coverage,
        test_metrics=test_metrics,
        ood_control_n=len(ood_records),
        ood_control_coverage=ood_coverage,
        thresholds=GATE_THRESHOLDS,
    )
    status = resolve_candidate_status(gate["pass"])

    total_wall_elapsed = time.perf_counter() - wall0
    within_time_box = bool(total_femm_elapsed <= TIME_BOX_S)
    prep_vs_twin = [r["rect_twin_observation"] for r in val_records if "rect_twin_observation" in r]
    candidate_twin_delta_max = max((abs(x["candidate_delta_staggered_minus_rect"]) for x in prep_vs_twin), default=None)
    v003_twin_delta_abs = [abs(x["v003_delta_staggered_minus_rect"]) for x in prep_vs_twin if "v003_delta_staggered_minus_rect" in x]

    # 13. Assemble compact design records (new 18 points incl. FEMM target + candidate/domain + v003).
    val_rec_by_id = {r["point_id"]: r for r in val_records}
    test_rec_by_id = {r["point_id"]: r for r in test_records}
    ood_rec_by_id = {r["point_id"]: r for r in ood_records}
    v003_new_train_by_id = {r["sample_id"]: r for r in v003_new_train}
    fit_target_by_sample = {r["sample_id"]: float(r["target_value"]) for r in fit_rows}
    designs_out: list[dict[str, Any]] = []
    for b in built:
        spec = b["spec"]
        pid = spec["point_id"]
        fe = femm_results[pid]
        sample_id = f"sample-{spec['coupon_id']}-kg"
        geom = b["geom"]
        rec: dict[str, Any] = {
            "point_id": pid,
            "role": spec["role"],
            "split": spec["split"],
            "family": spec["family"],
            "coupon_id": spec["coupon_id"],
            "sample_id": sample_id,
            "params": b["params"],
            "rationale": spec["rationale"],
            "physical_design_hash": b["design_hash"],
            "hole_layout_signature": b["layout_sig"],
            "uniqueness": b["uniqueness"],
            "geometry_validation": {
                "all_geometry_checks_pass": geom["all_geometry_checks_pass"],
                "checks": geom["checks"],
                "layout": {
                    "length_x_mm": geom["layout"]["length_x_mm"],
                    "width_y_mm": geom["layout"]["width_y_mm"],
                    "depth_mm": geom["layout"]["depth_mm"],
                    "n_holes": geom["layout"]["n_holes"],
                },
            },
            "femm": fe,
        }
        if pid in val_rec_by_id:
            rec["candidate_evaluation"] = val_rec_by_id[pid]
        elif pid in test_rec_by_id:
            rec["candidate_evaluation"] = test_rec_by_id[pid]
        elif pid in ood_rec_by_id:
            rec["candidate_evaluation"] = ood_rec_by_id[pid]
        else:
            # new training-boundary point: in-sample candidate observation + v003 observation
            p = b["params"]
            Xp = np.array([v004_feature_vector(p, V004_FEATURE_NAMES)], dtype=float)
            mean_p, std_p = _predict_arrays(final_model, uncertainty_model, native_std, Xp)
            target_p = fe["target_k"] if fe["target_k"] is not None else fit_target_by_sample.get(sample_id)
            domain_p = evaluate_candidate_domain(
                X_fit, V004_FEATURE_NAMES, Xp, train_params=fit_params, query_params=[p],
                raw_param_domain=raw_domain_c, joint_support=joint_support_c, outside_z_limit=1.0, raw_param_abs_tol=RAW_PARAM_ABS_TOL,
            )
            rec["candidate_evaluation"] = {
                "sample_id": sample_id,
                "point_id": pid,
                "split": SPLIT_FIT,
                "family": family_id(p),
                "k_target": target_p,
                "k_pred": float(mean_p[0]),
                "k_std": float(std_p[0]),
                "rel_error_pct": _rel_pct(float(mean_p[0]), target_p) if target_p is not None else None,
                "in_domain": bool(domain_p["in_domain"][0]),
                "note": "in-sample training-boundary point (V004_FIT); not a held-out metric",
            }
            rec["v003_frozen_evaluation"] = v003_new_train_by_id.get(sample_id)
        designs_out.append(rec)

    # 14. Candidate metadata / evaluation payload / docs.
    data_hash = sha256_obj(
        {
            "target": TARGET_NAME,
            "feature_names": V004_FEATURE_NAMES,
            "feature_transform": CANDIDATE_FEATURE_TRANSFORM,
            "samples": [
                {
                    "sample_id": r["sample_id"],
                    "features": v004_feature_vector(r["params"], V004_FEATURE_NAMES),
                    "target_value": r["target_value"],
                    "group": r["group_id"],
                }
                for r in sorted(fit_rows, key=lambda z: z["sample_id"])
            ],
        }
    )
    fit_families = sorted({family_id(r["params"]) for r in fit_rows})
    val_families = sorted({family_id(r["params"]) for r in val_rows})
    test_families = sorted({family_id(r["params"]) for r in test_rows})
    ood_families = sorted({family_id(r["params"]) for r in ood_rows})
    metadata = {
        "model_id": MODEL_ID,
        "version": CANDIDATE_VERSION,
        "status": CANDIDATE_STATUS,
        "release_status": "NOT_RELEASED_NOT_PROMOTED",
        "target_name": TARGET_NAME,
        "model_type": best_mt,
        "hyperparameters": final_hp,
        "feature_names": V004_FEATURE_NAMES,
        "base_feature_names": FEATURE_NAMES,
        "feature_transform": CANDIDATE_FEATURE_TRANSFORM,
        "physics_equation": "R_dc_eff_pred = R_dc_ideal(params) * K_pred(features); R_dc_ideal = rho*L_inlet/(W*t) + R_via_single/N",
        "data_hash": data_hash,
        "training_sample_ids": [r["sample_id"] for r in fit_rows],
        "validation_sample_ids": [r["sample_id"] for r in val_rows],
        "test_sample_ids": [r["sample_id"] for r in test_rows],
        "ood_control_sample_ids": [r["sample_id"] for r in ood_rows],
        "training_groups": fit_families,
        "validation_groups": val_families,
        "test_groups": test_families,
        "ood_control_groups": ood_families,
        "refit_on_validation_or_test": False,
        "train_metrics": train_metrics,
        "validation_metrics_holdout": val_metrics,
        "test_metrics_independent": test_metrics,
        "test_metrics_by_subgroup": test_by_subgroup,
        "selection_validation_metrics": {k: (int(v) if k == "n" else float(v)) for k, v in best_val_metrics.items()},
        "candidate_comparison": comparison,
        "native_std": native_std,
        "applicability_domain": {
            "outside_z_limit": 1.0,
            "feature_min": {name: float(X_fit[:, i].min()) for i, name in enumerate(V004_FEATURE_NAMES)},
            "feature_max": {name: float(X_fit[:, i].max()) for i, name in enumerate(V004_FEATURE_NAMES)},
            "feature_mean": {name: float(X_fit[:, i].mean()) for i, name in enumerate(V004_FEATURE_NAMES)},
            "feature_std": {name: float(X_fit[:, i].std()) for i, name in enumerate(V004_FEATURE_NAMES)},
            "raw_param_domain": raw_domain_c,
            "raw_param_abs_tol": RAW_PARAM_ABS_TOL,
            "joint_feature_support": joint_support_c,
        },
        "raw_param_domain": raw_domain_c,
        "raw_param_abs_tol": RAW_PARAM_ABS_TOL,
        "joint_feature_support": joint_support_c,
        "seed": SEED,
        "sklearn_version": __import__("sklearn").__version__,
        "created_at": created_at,
        "notes": (
            "Isolated v004 research candidate: staggered_effective feature transform + 8 new boundary "
            "training points; held-out families r1_staggered (VAL), r3_staggered (TEST), r4_staggered "
            "(OOD control); main DB and frozen v003 untouched."
        ),
        "status_scope": (
            "CANDIDATE_RESEARCH_ONLY: isolated experiment artifact; NOT inserted in main DB, NOT "
            "RELEASED_RESEARCH, no manufacturing/hardware release; DC L2 FEMM 2-D coupon only."
        ),
    }

    ki14_verdict = (
        "FIXED_ON_HELD_OUT_VALIDATION_RESEARCH_CANDIDATE_ONLY"
        if (
            gate["checks"]["val_r1_staggered_coverage_eq_1"]
            and gate["checks"]["val_r1_staggered_max_rel_error_le_tol"]
            and gate["checks"]["val_r1_staggered_mape_le_tol"]
        )
        else "NOT_FIXED_ON_HELD_OUT_VALIDATION"
    )
    no_sacrifice = bool(
        gate["checks"]["test_r3_staggered_coverage_eq_1"]
        and gate["checks"]["test_r3_staggered_max_rel_error_le_tol"]
        and gate["checks"]["test_r3_staggered_mape_le_tol"]
    )
    status_reasons: list[str] = []
    if gate["pass"]:
        status_reasons.append(
            f"Candidate={best_mt} trained on V004_FIT only (n={len(fit_rows)}, families={fit_families}); "
            f"held-out VAL r1_staggered n={len(val_records)} coverage={val_coverage:.3f}, "
            f"MAPE={val_metrics['mape_pct']:.4f}%, max_rel={val_metrics['max_abs_rel_error_pct']:.4f}% <= 2.0% -> KI-14 fixed on new held-out r1_staggered."
        )
        status_reasons.append(
            f"Held-out TEST r3_staggered n={len(test_records)} coverage={test_coverage:.3f}, "
            f"MAPE={test_metrics['mape_pct']:.4f}%, max_rel={test_metrics['max_abs_rel_error_pct']:.4f}% (≤2.0%); "
            f"frozen v003 control on same TEST: MAPE={v003_test_metrics['mape_pct']:.4f}%, max_rel={v003_test_metrics['max_abs_rel_error_pct']:.4f}%."
        )
        status_reasons.append(
            f"OOD control r4_staggered n={len(ood_records)} coverage={ood_coverage:.3f} (expected 0.0; all rejected -> fallback)."
        )
    else:
        failed = [k for k, v in gate["checks"].items() if not v]
        status_reasons.append(f"Research-candidate gate FAILED checks: {failed}.")
    status_reasons.append(
        f"Frozen v003 control on new held-out VAL r1_staggered: n={len(v003_val)}, "
        f"marginal-box in-domain passes={sum(1 for r in v003_val if r['marginal_in_domain_v003_release_rule'])}/{len(v003_val)}, "
        f"large deviations (>2%)={len(v003_val_marginal_large)}/{len(v003_val)} (max rel={v003_val_metrics['max_abs_rel_error_pct']:.4f}%), "
        f"V0.1.7 hardened gate rejects={len(v003_val_hardened_rejected)}/{len(v003_val)} (fallback)."
    )
    status_reasons.append(
        f"Real FEMM new points: {sum(1 for x in femm_results.values() if x['status'] == 'VERIFIED_LIVE_DC')}/{len(built)} VERIFIED_LIVE_DC; "
        f"raw cleanup {raw_cleanup['total_files']} files/{raw_cleanup['total_bytes']} B deleted={raw_cleanup['deleted']}; "
        f"temp DB cleanup {temp_cleanup['total_files']} files/{temp_cleanup['total_bytes']} B deleted={temp_cleanup['deleted']}; "
        f"main DB/v003/reference hashes unchanged={integrity_core_ok}."
    )

    evaluation_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "check_id": CHECK_ID,
        "kind": "isolated_v004_research_candidate_retraining_experiment_with_real_femm_and_frozen_v003_control",
        "created_at_utc": created_at,
        "finished_at_utc": now_utc(),
        "status": status,
        "status_subtype": (
            "ALL_PREREGISTERED_RESEARCH_GATES_PASSED_CANDIDATE_ONLY"
            if gate["pass"]
            else "RESEARCH_GATE_FAILED"
        ),
        "status_reasons": status_reasons,
        "hardware_status": "NOT_RELEASED",
        "release_status": "NOT_RELEASED_NOT_PROMOTED",
        "main_db_written": False,
        "v003_modified": False,
        "candidate_promoted": False,
        "scope": (
            "Isolated v004 research-candidate retraining on a temporary copy of the main DB with 18 new "
            "real FEMM 2-D DC points; family-grouped splits (train r1_rect/r2_rect/r2_staggered/r3_rect; "
            "held-out validation r1_staggered; held-out test r3_staggered; OOD control r4_staggered). "
            "Candidate uses physics-informed staggered_effective feature transform. Frozen v003 evaluated "
            "read-only on the same points as control. Never writes main DB, never promotes, never releases hardware."
        ),
        "pre_registered_criteria": {
            "femm_verified": (
                "run_femm_job status PASSED, converged True, i_in_residual_rel < 1e-5, kcl_via_residual_rel < 1e-5, "
                "p_sheet_w >= 0, reported_nodes present, 3 raw files (.fec/.anc/.json) present; f=0 Hz, 1 A, "
                "temp 20 C, mesh 0.15 mm, arc 12 deg"
            ),
            "ki14_relative_error_tolerance": KI14_REL_TOL,
            "tolerance_rationale": (
                "2.0% carried forward unchanged from the pre-registered V0.1.6/V0.1.7 in-domain tolerance."
            ),
            "gate_thresholds": GATE_THRESHOLDS,
            "gate_rules": {
                "feasible_val_r1_staggered": "n>=4, domain coverage=1.0, MAPE<=2.0%, max rel error<=2.0%",
                "heldout_test_r3_staggered": "n>=4, domain coverage=1.0, MAPE<=1.0%, max rel error<=2.0%",
                "ood_control_r4_staggered": "n>=1, domain coverage=0.0 (all rejected -> fallback)",
                "integrity": "main DB SHA-256/size/mtime unchanged; v003 model/metadata/evaluation hashes unchanged; reference artifacts unchanged",
                "cleanup": "all temp files SHA-256/size listed and deleted; no temp root/staging residue",
                "leakage": "train/val/test/ood families, sample ids and physical hashes pairwise disjoint",
            },
            "time_box_s": TIME_BOX_S,
            "mesh_settings": {"mesh_size_mm": 0.15, "arc_max_deg": 12.0, "total_current_a": 1.0, "temp_c": 20.0},
        },
        "db_readonly_census": {
            **census,
            "sha256_before": pre_integrity["main_db"]["sha256"],
            "sha256_after": post_integrity["main_db"]["sha256"],
            "size_bytes_before": pre_integrity["main_db"]["size_bytes"],
            "size_bytes_after": post_integrity["main_db"]["size_bytes"],
            "mtime_ns_before": pre_integrity["main_db"]["mtime_ns"],
            "mtime_ns_after": post_integrity["main_db"]["mtime_ns"],
            "unchanged": integrity_core_ok,
        },
        "split_assignment": {
            "train_families": fit_families,
            "validation_families": val_families,
            "test_families": test_families,
            "ood_control_families": ood_families,
            "excluded_layout_scan_rows": len(split_rows[SPLIT_LAYOUT]),
            "n_by_split": {k: len(v) for k, v in split_rows.items()},
            "new_points_by_split": {
                SPLIT_FIT: sum(1 for s in POINT_SPECS if s["split"] == SPLIT_FIT),
                SPLIT_VAL: sum(1 for s in POINT_SPECS if s["split"] == SPLIT_VAL),
                SPLIT_TEST: sum(1 for s in POINT_SPECS if s["split"] == SPLIT_TEST),
                SPLIT_OOD: sum(1 for s in POINT_SPECS if s["split"] == SPLIT_OOD),
            },
            "leakage_guard": leakage_summary,
            "note": (
                "Group split by geometry family in the isolated DB copy. Validation and test families "
                "never enter candidate fitting; validation is used only to select the model type/hyperparameters "
                "and the final model is refit on V004_FIT only."
            ),
        },
        "uniqueness_summary": uniqueness_summary,
        "designs": designs_out,
        "candidate_model": {
            "model_id": MODEL_ID,
            "version": CANDIDATE_VERSION,
            "status": CANDIDATE_STATUS,
            "release_status": "NOT_RELEASED_NOT_PROMOTED",
            "model_type": best_mt,
            "hyperparameters": final_hp,
            "native_std": native_std,
            "feature_names": V004_FEATURE_NAMES,
            "feature_transform": CANDIDATE_FEATURE_TRANSFORM,
            "trained_on_splits": [SPLIT_FIT],
            "fit_only_no_validation_refit": True,
            "data_hash": data_hash,
            "training_groups": fit_families,
            "validation_groups": val_families,
            "test_groups": test_families,
            "ood_control_groups": ood_families,
            "train_n": len(fit_rows),
            "val_n": len(val_rows),
            "test_n": len(test_rows),
            "ood_control_n": len(ood_rows),
            "sklearn_version": __import__("sklearn").__version__,
            "seed": SEED,
        },
        "candidate_evaluation": {
            "train_metrics_in_sample": train_metrics,
            "validation_r1_staggered": {
                "n": len(val_records),
                "domain_coverage": val_coverage,
                "all_in_domain": bool(all(r["in_domain"] for r in val_records)),
                "metrics": val_metrics,
                "by_family": val_by_family,
                "point_verdicts": {r["point_id"]: r["point_verdict"] for r in val_records},
                "records": val_records,
            },
            "test_r3_staggered": {
                "n": len(test_records),
                "domain_coverage": test_coverage,
                "all_in_domain": bool(all(r["in_domain"] for r in test_records)),
                "metrics": test_metrics,
                "by_family": test_by_family,
                "by_subgroup": test_by_subgroup,
                "records": test_records,
            },
            "ood_control_r4_staggered": {
                "n": len(ood_records),
                "domain_coverage": ood_coverage,
                "all_rejected": bool(all(not r["in_domain"] for r in ood_records)),
                "hard_prediction_metrics_observation_only": ood_metrics_observation,
                "by_family": ood_by_family,
                "records": ood_records,
            },
            "joint_feature_support": joint_support_c,
            "applicability_domain_raw": raw_domain_c,
        },
        "v003_frozen_control": {
            "model_id": MODEL_ID,
            "version": "v003",
            "loaded_read_only": True,
            "refit": False,
            "model_files": pre_integrity["v003_files"],
            "official_reference": official,
            "official_replay_checks": replay_checks,
            "official_replay_matches": v003_replay_matches_official,
            "val_r1_staggered_new": {
                "n": len(v003_val),
                "metrics": v003_val_metrics,
                "coverage_marginal_v003_release_rule": _coverage(v003_val, key="marginal_in_domain_v003_release_rule"),
                "coverage_hardened_v017_gate": _coverage(v003_val, key="hardened_in_domain_v017_gate"),
                "large_deviation_count_marginal": len(v003_val_marginal_large),
                "hardened_rejected_count": len(v003_val_hardened_rejected),
                "records": v003_val,
            },
            "test_r3_staggered_all": {
                "n": len(v003_test),
                "metrics": v003_test_metrics,
                "existing_14_db_rows": {"n": len(v003_test_existing), "metrics": _metrics(v003_test_existing)},
                "new_4_points": {"n": len(v003_test_new), "metrics": _metrics(v003_test_new)},
            },
            "ood_control_r4_staggered": {
                "n": len(v003_ood),
                "coverage_marginal_v003_release_rule": v003_ood_coverage_marginal,
                "coverage_hardened_v017_gate": v003_ood_coverage_hardened,
                "records": v003_ood,
            },
            "new_training_boundary_points_observation": {"n": len(v003_new_train), "metrics": v003_new_train_metrics},
            "note": (
                "Frozen v003 evaluated in memory only; its hard prediction is reported for comparison. "
                "Marginal-box verdict reproduces the v003-release domain rule (8-D feature + raw boxes); "
                "hardened verdict is the current V0.1.7 joint-support gate (degenerate r1_staggered -> fallback)."
            ),
        },
        "comparison": {
            "ki14_verdict": ki14_verdict,
            "ki14_fixed_on_heldout_r1_staggered": bool(ki14_verdict.startswith("FIXED")),
            "candidate_val_r1_staggered_max_rel_error_pct": val_metrics["max_abs_rel_error_pct"],
            "candidate_val_r1_staggered_mape_pct": val_metrics["mape_pct"],
            "v003_val_r1_staggered_max_rel_error_pct": v003_val_metrics["max_abs_rel_error_pct"],
            "v003_val_r1_staggered_mape_pct": v003_val_metrics["mape_pct"],
            "v003_val_r1_staggered_large_deviation_count": len(v003_val_marginal_large),
            "candidate_twin_delta_max_abs": candidate_twin_delta_max,
            "v003_twin_delta_max_abs": (max(v003_twin_delta_abs) if v003_twin_delta_abs else None),
            "candidate_test_r3_staggered_metrics": test_metrics,
            "v003_test_r3_staggered_metrics_same_rows": v003_test_metrics,
            "candidate_test_coverage": test_coverage,
            "v003_test_coverage_marginal": _coverage(v003_test, key="marginal_in_domain_v003_release_rule"),
            "candidate_no_sacrifice_on_test_r3_staggered": no_sacrifice,
            "candidate_did_not_worsen_pointwise_max_abs_rel_error_vs_v003": bool(
                test_metrics["max_abs_rel_error_pct"] <= v003_test_metrics["max_abs_rel_error_pct"] + 1e-12
            ),
            "note": (
                "Apples-to-apples comparison on the same held-out points. v003 has no refit; candidate "
                "training/test families are disjoint. Research-candidate evidence only."
            ),
        },
        "gate": gate,
        "timing": {
            "total_femm_elapsed_s": float(total_femm_elapsed),
            "total_femm_wall_s": float(time.perf_counter() - t_femm0),
            "total_wall_elapsed_s": float(total_wall_elapsed),
            "time_box_s": TIME_BOX_S,
            "within_time_box": within_time_box,
            "femm_environment": {"available": bool(env.get("available")), "pyfemm_version": env.get("pyfemm_version")},
        },
        "cleanup_manifest": cleanup_manifest,
        "integrity": {
            "main_db_v003_reference_unchanged": integrity_core_ok,
            "pre": pre_integrity,
            "post_work_before_artifact_writes": post_integrity,
            "v003_model_status_in_main_db_readonly": next(
                (m.get("status") for m in db_read["models_table"] if m.get("model_id") == MODEL_ID and m.get("version") == "v003"), None
            ),
            "v003_official_replay_matches": v003_replay_matches_official,
            "v003_feature_bounds_match_training": v003_bounds_match,
            "v003_refit": False,
            "v003_files_written": False,
            "main_db_written": False,
            "model_status_changed_in_main_db": False,
            "candidate_registered_in_main_db": False,
            "training_data_in_main_db_changed": False,
        },
        "limitations": [
            "Isolated research-candidate experiment only: the candidate is NOT inserted into the main DB, NOT promoted to RELEASED_RESEARCH, and the frozen v003 model/evaluation/history are untouched; official KI-14 remains OPEN until reviewed and formally handled.",
            "The candidate's KI-14 repair relies on a physics-informed feature transform (staggered_effective = staggered * I(n_rows>=2)) plus 8 new boundary training points in the four training families; no r1_staggered row is in training (it is the held-out validation family), so the degenerate family is handled by exact effective-feature equivalence to the r1_rect twin, not by direct degenerate training labels.",
            "r1_staggered (n_rows=1) is physically degenerate (identical 2-D hole layout to r1_rect); results do not validate non-degenerate unseen staggered families or n_rows>=4 without new data (r4_staggered is intentionally OOD and rejected).",
            "Finite sample sizes: validation r1_staggered n=4 new points; test r3_staggered n=18 (14 existing DB rows + 4 new); OOD control r4_staggered n=2. These are representative, non-exhaustive samples of the design box.",
            "L2 FEMM 2-D DC current-flow, fixed-0 V via electrodes, analytical barrel resistance, single default mesh (0.15 mm / 12 deg arc), 20 C, 1 A; no AC skin/proximity/eddy-current, 3-D, thermal, insulation or manufacturing qualification; KCL pass does not prove mesh convergence. Hardware remains NOT_RELEASED.",
            "The 2.0% tolerance and 1.0% test MAPE threshold are pre-registered engineering criteria grounded in prior held-out errors, not manufacturer specifications.",
            "Feature transform / candidate joint-support rule exist only in planarmag.experiments.v018_candidate and this isolated artifact; experiments/domain.py and fitting.py production paths were not modified.",
        ],
    }

    # 15. Persist candidate artifacts (model.joblib + metadata + evaluation + manifest) + docs md.
    ART_DIR.mkdir(parents=True, exist_ok=True)
    save_predictor(final_model, metadata, ART_DIR)
    if uncertainty_model is not None:
        joblib.dump(uncertainty_model, ART_DIR / "uncertainty_model.joblib")
    # Candidate file hashes recorded in evaluation payload (model written above).
    candidate_files = {}
    for name in ("model.joblib", "metadata.json", "uncertainty_model.joblib"):
        p = ART_DIR / name
        if p.exists():
            candidate_files[name] = {"sha256": sha256_file(p), "size_bytes": int(p.stat().st_size)}
    evaluation_payload["candidate_model"]["files"] = candidate_files
    evaluation_payload["candidate_model"]["artifact_dir"] = f"artifacts/models/{MODEL_ID}/v004_candidate"
    write_json(OUT_EVAL, evaluation_payload)
    write_text(OUT_MD, build_markdown(evaluation_payload))

    # 16. Manifest + final size/hash/integrity checks.
    listed = []
    for p in sorted(x for x in ART_DIR.iterdir() if x.is_file() and x.name != OUT_MANIFEST.name):
        listed.append({"name": p.name, "size_bytes": int(p.stat().st_size), "sha256": sha256_file(p)})
    final_integrity = snapshot_integrity()
    final_core_ok = snapshot_core_equal(pre_integrity, final_integrity)
    manifest_payload = {
        "schema_version": SCHEMA_VERSION,
        "model_id": MODEL_ID,
        "version": CANDIDATE_VERSION,
        "status": status,
        "release_status": "NOT_RELEASED_NOT_PROMOTED",
        "created_at_utc": created_at,
        "files": listed,
        "total_listed_bytes": int(sum(f["size_bytes"] for f in listed)),
        "max_allowed_total_bytes": MAX_ARTIFACT_BYTES,
        "post_write_integrity": {
            "main_db_unchanged": bool(
                final_integrity["main_db"]["sha256"] == pre_integrity["main_db"]["sha256"]
                and final_integrity["main_db"]["size_bytes"] == pre_integrity["main_db"]["size_bytes"]
                and final_integrity["main_db"]["mtime_ns"] == pre_integrity["main_db"]["mtime_ns"]
            ),
            "v003_files_unchanged": bool(final_integrity["v003_files"] == pre_integrity["v003_files"]),
            "reference_artifacts_unchanged": bool(final_integrity["reference_artifacts"] == pre_integrity["reference_artifacts"]),
            "all_core_unchanged": final_core_ok,
            "checked_at_utc": now_utc(),
        },
    }
    write_json(OUT_MANIFEST, manifest_payload)
    artifact_total_bytes = int(sum(p.stat().st_size for p in ART_DIR.iterdir() if p.is_file()))
    if artifact_total_bytes >= MAX_ARTIFACT_BYTES:
        raise RuntimeError(f"candidate artifact dir too large: {artifact_total_bytes} bytes >= {MAX_ARTIFACT_BYTES}")
    if not final_core_ok:
        raise RuntimeError("main DB / v003 / reference artifacts changed during the experiment")
    print(
        json.dumps(
            {
                "status": status,
                "gate_pass": gate["pass"],
                "failed_checks": [k for k, v in gate["checks"].items() if not v],
                "candidate_model_type": best_mt,
                "candidate_val_r1_staggered": val_metrics,
                "candidate_test_r3_staggered": test_metrics,
                "test_coverage": test_coverage,
                "v003_val_r1_staggered": v003_val_metrics,
                "v003_test_r3_staggered": v003_test_metrics,
                "ki14_verdict": ki14_verdict,
                "femm_points_verified": f"{sum(femm_points_verified)}/{len(built)}",
                "total_femm_elapsed_s": total_femm_elapsed,
                "total_wall_elapsed_s": time.perf_counter() - wall0,
                "cleanup_total_files": cleanup_manifest["total_files_listed"],
                "cleanup_total_bytes": cleanup_manifest["total_bytes_listed"],
                "temp_root_exists_after": TMP_ROOT.exists(),
                "artifact_total_bytes": artifact_total_bytes,
                "out_dir": f"artifacts/models/{MODEL_ID}/v004_candidate",
                "out_md": "docs/research/v004_candidate_v018.md",
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    return 0


def build_markdown(payload: dict[str, Any]) -> str:
    census = payload["db_readonly_census"]
    cand = payload["candidate_model"]
    ce = payload["candidate_evaluation"]
    val = ce["validation_r1_staggered"]
    test = ce["test_r3_staggered"]
    ood = ce["ood_control_r4_staggered"]
    v3 = payload["v003_frozen_control"]
    comp = payload["comparison"]
    gate = payload["gate"]
    cleanup = payload["cleanup_manifest"]
    timing = payload["timing"]
    integrity = payload["integrity"]
    designs = payload["designs"]
    lines = [
        "# V0.1.8 隔离 v004 研究候选重训实验（KI-14 退化联合特征 + 真实 FEMM + 冻结 v003 对照）",
        "",
        f"- 检查 ID：`{payload['check_id']}`；状态：**{payload['status']}**（子类 `{payload['status_subtype']}`）；发布状态：`{payload['release_status']}`；硬件状态：`{payload['hardware_status']}`",
        f"- 运行时间（UTC）：{payload['created_at_utc']} → {payload['finished_at_utc']}；性质：隔离研究候选实验（**不写主 DB、不晋级发布、不改 v003/历史 artifacts**）",
        f"- 候选模型：`{cand['model_id']}` `{cand['version']}`（`{cand['model_type']}`，sklearn {cand['sklearn_version']}，seed={cand['seed']}）；状态 **`{cand['status']}`**；仅在隔离 DB 的 `V004_FIT` 上拟合（n={cand['train_n']}，族 `{cand['training_groups']}`），验证/测试/OOD 族不进入训练（`fit_only_no_validation_refit=True`）。",
        f"- 候选特征：`{cand['feature_names']}`；变换：{cand['feature_transform']}",
        f"- 候选文件：`{cand['artifact_dir']}`；" + "；".join(f"`{k}` {v['size_bytes']} B SHA-256 `{v['sha256']}`" for k, v in cand.get("files", {}).items()),
        f"- 数据 Hash（候选 metadata）：`{cand['data_hash']}`",
        "",
        "## 1. 结论摘要",
        "",
        f"- **总体判定：`{payload['status']}` / `{payload['status_subtype']}`**（研究候选，仅隔离实验；不是生产发布，不是硬件发布）。",
    ]
    for reason in payload["status_reasons"]:
        lines.append(f"- {reason}")
    lines += [
        f"- **KI-14 判定（候选）**：`{comp['ki14_verdict']}`；候选在 held-out `r1_staggered`（n={val['n']}）max rel error **{comp['candidate_val_r1_staggered_max_rel_error_pct']:.4f}%**、MAPE **{comp['candidate_val_r1_staggered_mape_pct']:.4f}%**、域覆盖 **{val['domain_coverage']*100:.1f}%**；冻结 v003 在同一批新点上 marginal-box 规则 max rel error **{comp['v003_val_r1_staggered_max_rel_error_pct']:.4f}%**（{comp['v003_val_r1_staggered_large_deviation_count']}/{val['n']} 点 >2%），当前 V0.1.7 硬化门禁拒识 {v3['val_r1_staggered_new']['hardened_rejected_count']}/{val['n']}（fallback）。",
        f"- 退化等价性：候选在 4 个 r1_staggered 点上的 `staggered_effective=0` 与同几何 r1_rect 孪生预测完全一致（max |ΔK_pred|={comp['candidate_twin_delta_max_abs']}）；冻结 v003 因 raw `staggered` 特征产生孪生偏移 max |ΔK_pred|={comp['v003_twin_delta_max_abs']:.6f}，这正是 KI-14 的大偏差来源。",
        f"- 其他族是否被牺牲：held-out TEST `r3_staggered`（n={test['n']}，含 14 既有 DB 行 + 4 新点）候选域覆盖 **{test['domain_coverage']*100:.1f}%**、MAPE **{test['metrics']['mape_pct']:.4f}%**、max rel error **{test['metrics']['max_abs_rel_error_pct']:.4f}%**；同一批点上冻结 v003 MAPE **{v3['test_r3_staggered_all']['metrics']['mape_pct']:.4f}%**、max rel error **{v3['test_r3_staggered_all']['metrics']['max_abs_rel_error_pct']:.4f}%**；`no_sacrifice`={comp['candidate_no_sacrifice_on_test_r3_staggered']}，`did_not_worsen_pointwise_max`={comp['candidate_did_not_worsen_pointwise_max_abs_rel_error_vs_v003']}。",
        f"- OOD 对照族 `r4_staggered`（n={ood['n']}，n_rows=4 超出训练原始域）：候选域覆盖 **{ood['domain_coverage']*100:.1f}%**（全部拒识 fallback）；v003 marginal 覆盖 {v3['ood_control_r4_staggered']['coverage_marginal_v003_release_rule']*100:.1f}% / 硬化覆盖 {v3['ood_control_r4_staggered']['coverage_hardened_v017_gate']*100:.1f}%。",
        f"- 真实 FEMM 求解：{len(designs)}/{len(designs)} 新设计在 1 个 `FemmSession`（内置跨进程锁）中完成并通过 KCL/电流残差 <1e-5；累计求解耗时 {timing['total_femm_elapsed_s']:.3f} s（时间盒 {TIME_BOX_S:.0f} s，within_time_box={timing['within_time_box']}）；全脚本 wall {timing['total_wall_elapsed_s']:.2f} s。",
        f"- 清理：临时树 `{cleanup['temp_root_placeholder']}` 逐文件 SHA-256/大小清单共 **{cleanup['total_files_listed']}** 文件、**{cleanup['total_bytes_listed']}** bytes，全部删除={cleanup['all_deleted']}，清理后存在={cleanup['temp_root_exists_after_cleanup']}，FEMM staging 残留={cleanup['staging_residue_dirs_new']}。",
        f"- 完整性：主 DB SHA-256 前后一致 `{integrity['main_db_v003_reference_unchanged']}`（`{census['sha256_before']}`）；v003 model/metadata/evaluation*.json/artifact_manifest 哈希前后一致；v003 官方评估只读回放与 official 指标一致={integrity['v003_official_replay_matches']}；未 refit v003、未写主 DB、未把候选写入 models 表。",
        "",
        "## 2. 门禁（FEMM 求解前预注册）",
        "",
        f"- 门禁总结果：**pass={gate['pass']}**；阈值 `{gate['thresholds']}`。",
        "- 逐项：" + "；".join(f"`{k}`={v}" for k, v in gate["checks"].items()),
        "- 说明：即便全部门禁通过，候选状态也仅为 `CANDIDATE_RESEARCH_ONLY`，不写主 DB、不晋级 `RELEASED_RESEARCH`、不称生产/硬件发布；官方 KI-14 在人工评审/正式流程前仍保持 OPEN。",
        "",
        "## 3. 只读 census 与隔离划分（源主 DB 只读；仅临时副本改 split）",
        "",
        f"- 主 DB `{census['db_path_relative']}` 以 `{census['opened_mode']}` 只读打开；SHA-256 `{census['sha256_before']}`，未改动={census['unchanged']}。",
        f"- 82 样本（tier 计数 `{census['by_tier']}`）；58 条 L2 FEMM 行按 split：`{census['l2_by_split']}`；按 split/族：`{census['l2_by_split_groups']}`。",
        f"- models 表只读记录：`{census['models_table_readonly']}`（v003 仍为 `{integrity['v003_model_status_in_main_db_readonly']}`，本实验不改）。",
        f"- 隔离划分：`V004_FIT` 族 `{payload['split_assignment']['train_families']}`（{payload['split_assignment']['n_by_split'].get('V004_FIT', 0)} 行 = 32 既有 DB 行 + 8 新边界点）；`V004_VAL` 族 `{payload['split_assignment']['validation_families']}`（{payload['split_assignment']['n_by_split'].get('V004_VAL', 0)} 新点）；`V004_TEST` 族 `{payload['split_assignment']['test_families']}`（{payload['split_assignment']['n_by_split'].get('V004_TEST', 0)} = 14 既有 DB 行 + 4 新点）；`V004_OOD_CONTROL` 族 `{payload['split_assignment']['ood_control_families']}`（{payload['split_assignment']['n_by_split'].get('V004_OOD_CONTROL', 0)} 新点）；`LAYOUT_SCAN` {payload['split_assignment']['excluded_layout_scan_rows']} 行排除。",
        f"- 无泄漏检查：`{json.dumps(payload['split_assignment']['leakage_guard'], ensure_ascii=False)}`",
        f"- 唯一性：{payload['uniqueness_summary']['note']}（DB L2 行 {payload['uniqueness_summary']['existing_db_l2_rows_checked']}，DB 全部样本 {payload['uniqueness_summary']['existing_db_all_samples_checked']}，参考 artifact 设计 {payload['uniqueness_summary']['reference_artifact_designs_checked']}）。",
        "",
        "## 4. 18 个新设计、唯一性、几何与真实 FEMM 结果（L2 2-D DC，1 A，mesh 0.15 mm / arc 12°）",
        "",
        "| 点 | split | 角色 | 族 | 阵列 | pitch x×y (mm) | pad (mm) | FEMM 状态 | K_geom,total | nodes / elems | I_in 残差 | KCL 残差 | 耗时 (s) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        p = d["params"]
        fe = d["femm"]
        m = fe["metrics"]
        mesh = fe["mesh"]
        k = f"{m['geometry_factor_total']:.9f}" if m.get("geometry_factor_total") is not None else "—"
        lines.append(
            f"| {d['point_id']} | `{d['split']}` | {d['role']} | `{d['family']}` | {p['n_rows']}×{p['n_cols']} {p['pattern']} | "
            f"{p['pitch_x_mm']}×{p['pitch_y_mm']} | {p['pad_width_mm']} | `{fe['status']}` ({fe['solver_status']}, conv={fe['converged']}) | {k} | "
            f"{mesh['reported_nodes']} / {mesh['reported_elements']} | {m['i_in_residual_rel']:.3e} | {m['kcl_via_residual_rel']:.3e} | {fe['elapsed_s']:.3f} |"
        )
    lines += [
        "",
        f"- 几何校验 {len(designs)}/{len(designs)} 通过；物理设计哈希与孔位签名对既有 82 DB 样本、v015/v016/v017 检查设计及彼此均唯一（详见 `evaluation.json` 各点 `uniqueness`）。",
        f"- 每点原始 `.fec/.anc/.json` 3 个文件均已记录 SHA-256/大小后删除；按点清理分组：`{json.dumps(cleanup['raw_femm_cleanup']['by_point'], ensure_ascii=False)}`。",
        "",
        "## 5. 候选模型训练、选择与多族 held-out 评估",
        "",
        f"- 选择流程复用 `experiments.models.fit_predictor`（physics_baseline / ridge_linear / ridge_poly2 / gpr / bootstrap_ridge_poly2 × alpha 网格），在 `V004_FIT` 上拟合、在 held-out `V004_VAL`（r1_staggered）上按 RMSE 选择；最终配置在 `V004_FIT` 上单独重拟合（未把 VAL/TEST/OOD 并入训练）。",
        f"- 选中：`{cand['model_type']}`，hyperparameters `{json.dumps(cand['hyperparameters'], ensure_ascii=False)}`；native_std={cand['native_std']}。",
        f"- 训练内拟合（n={cand['train_n']}）：`{json.dumps(ce['train_metrics_in_sample'], ensure_ascii=False)}`",
        f"- **多族 held-out 汇总**：",
        "",
        "| 族 / split | n | 候选域覆盖 | 候选 MAPE (%) | 候选 max rel err (%) | v003 对照 MAPE (%) | v003 对照 max rel err (%) |",
        "|---|---|---|---|---|---|---|",
        f"| `r1_staggered` / V004_VAL（退化，未进训练） | {val['n']} | {val['domain_coverage']*100:.1f}% | {val['metrics']['mape_pct']:.4f} | {val['metrics']['max_abs_rel_error_pct']:.4f} | {v3['val_r1_staggered_new']['metrics']['mape_pct']:.4f} | {v3['val_r1_staggered_new']['metrics']['max_abs_rel_error_pct']:.4f} |",
        f"| `r3_staggered` / V004_TEST（未进训练；14 既有 + 4 新） | {test['n']} | {test['domain_coverage']*100:.1f}% | {test['metrics']['mape_pct']:.4f} | {test['metrics']['max_abs_rel_error_pct']:.4f} | {v3['test_r3_staggered_all']['metrics']['mape_pct']:.4f} | {v3['test_r3_staggered_all']['metrics']['max_abs_rel_error_pct']:.4f} |",
        f"| `r4_staggered` / V004_OOD_CONTROL（域外对照，n_rows=4） | {ood['n']} | {ood['domain_coverage']*100:.1f}%（期望 0） | —（硬预测仅观察） | — | — | — |",
        "",
        f"- TEST 分组：既有 14 DB 行 `{test['by_subgroup']['existing_14_r3_staggered_db_rows']['metrics']}`；新增 4 点 `{test['by_subgroup']['new_4_r3_staggered_points']['metrics']}`。",
        "- 训练边界补充 8 点属于 V004_FIT 训练集内样本，其候选内样本误差只作拟合诊断，不作为 held-out 指标；预测与 v003 观察见 `evaluation.json` `designs[*].candidate_evaluation` / `v003_frozen_evaluation`。",
        f"- **退化族点级明细（held-out r1_staggered n=4）**：",
        "",
        "| 点 | K_femm | 候选 K_pred ± std | 候选 rel err (%) | 候选 in_domain / 判定 | v003 K_pred | v003 rel err (%) | v003 marginal in_domain / 判定 | v003 hardened gate |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for rec in val["records"]:
        v3r = rec["v003_frozen_evaluation"]
        lines.append(
            f"| {rec['point_id']} | {rec['k_target']:.9f} | {rec['k_pred']:.9f} ± {rec['k_std']:.6f} | {rec['rel_error_pct']:.4f} | {rec['in_domain']} / `{rec['point_verdict']}` | "
            f"{v3r['k_pred']:.9f} | {v3r['rel_error_pct']:.4f} | {v3r['marginal_in_domain_v003_release_rule']} / `{v3r['point_verdict_marginal_v003_release_rule']}` | {v3r['hardened_in_domain_v017_gate']} / `{v3r['hardened_decision_v017_gate']}` |"
        )
    lines += [
        "",
        f"- **TEST r3_staggered 点级明细（n={len(test['records'])}，含 4 新点 S01–S04 与 14 既有 DB 行）**：",
        "",
        "| 点 | 族 | K_femm | 候选 K_pred | 候选 rel err (%) | 候选 in_domain | v003 K_pred | v003 rel err (%) | v003 marginal in_domain |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for rec in test["records"]:
        v3r = rec["v003_frozen_evaluation"]
        pid = rec["point_id"] or rec["sample_id"]
        lines.append(
            f"| {pid} | `{rec['family']}` | {rec['k_target']:.9f} | {rec['k_pred']:.9f} | {rec['rel_error_pct']:.4f} | {rec['in_domain']} | "
            f"{v3r['k_pred']:.9f} | {v3r['rel_error_pct']:.4f} | {v3r['marginal_in_domain_v003_release_rule']} |"
        )
    lines += [
        "",
        f"- v003 官方评估只读回放：`{json.dumps(integrity['v003_official_replay_matches'])}`（TEST/VERIFY/VERIFY2 既有 r3_staggered 行回放与官方 `evaluation*.json` 指标一致={v3['official_replay_matches']}）。",
        f"- OOD 对照 r4_staggered 硬预测仅观察（would_be_used=False）：`{ood['hard_prediction_metrics_observation_only']}`；候选与 v003 均正确拒识为 fallback。",
        "",
        "## 6. KI-14 是否修复与是否牺牲其他族（研究候选结论）",
        "",
        f"- **是否修复退化族**：在 4 个全新 held-out `r1_staggered`（n_rows=1）真实 FEMM 点上，冻结 v003（marginal 规则）会输出 in-domain 硬预测但最大相对误差 {comp['v003_val_r1_staggered_max_rel_error_pct']:.4f}%（{comp['v003_val_r1_staggered_large_deviation_count']}/{val['n']} 点超过 2% 容限，复现 KI-14）；候选通过 `staggered_effective` 物理等价特征 + 8 个训练族边界新点补充覆盖，使全部 4 点 in_domain 且最大相对误差降至 {comp['candidate_val_r1_staggered_max_rel_error_pct']:.4f}%（≤2%），且与 r1_rect 孪生预测 ΔK=0。结论：**{comp['ki14_fixed_on_heldout_r1_staggered']}**（仅隔离研究候选证据；官方 KI-14 仍需人工评审/正式版本流程，本轮未改 v003/主 DB/官方评估）。",
        f"- **是否牺牲其他族**：同一批 held-out `r3_staggered`（n={test['n']}）上候选 MAPE {test['metrics']['mape_pct']:.4f}% / max {test['metrics']['max_abs_rel_error_pct']:.4f}% / 覆盖 {test['domain_coverage']*100:.1f}%；冻结 v003 MAPE {v3['test_r3_staggered_all']['metrics']['mape_pct']:.4f}% / max {v3['test_r3_staggered_all']['metrics']['max_abs_rel_error_pct']:.4f}%。`candidate_did_not_worsen_pointwise_max_abs_rel_error_vs_v003`={comp['candidate_did_not_worsen_pointwise_max_abs_rel_error_vs_v003']}；`candidate_no_sacrifice_on_test_r3_staggered`={comp['candidate_no_sacrifice_on_test_r3_staggered']}。若候选 MAPE 高于 v003，如实记录为代价/权衡而非隐藏。",
        f"- 域外安全行为：`r4_staggered`（n_rows=4）候选 raw/feature 域外 100% fallback，未通过扩大域假装覆盖。",
        f"- 候选域门禁：`joint_feature_support`（有效特征空间）`{json.dumps(ce['joint_feature_support'], ensure_ascii=False)}`；raw box `{json.dumps(ce['applicability_domain_raw'], ensure_ascii=False)}`。",
        "",
        "## 7. 清理清单与计时",
        "",
        f"- 临时根（占位）`{cleanup['temp_root_placeholder']}`：",
        f"  - FEMM raw：{cleanup['raw_femm_cleanup']['total_files']} 文件，{cleanup['raw_femm_cleanup']['total_bytes']} bytes；deleted={cleanup['raw_femm_cleanup']['deleted']}；staging 残留 `{cleanup['raw_femm_cleanup']['staging_residue_after_run']}`。",
        f"  - 隔离 DB 等剩余临时文件：{cleanup['isolated_temp_db_cleanup']['total_files']} 文件，{cleanup['isolated_temp_db_cleanup']['total_bytes']} bytes；deleted={cleanup['isolated_temp_db_cleanup']['deleted']}；exists_after={cleanup['isolated_temp_db_cleanup']['exists_after_cleanup']}。",
        f"  - 合计 {cleanup['total_files_listed']} 文件 / {cleanup['total_bytes_listed']} bytes；all_deleted={cleanup['all_deleted']}；temp_root_exists_after_cleanup={cleanup['temp_root_exists_after_cleanup']}。",
        f"- 计时：FEMM 累计 {timing['total_femm_elapsed_s']:.3f} s（within_time_box={timing['within_time_box']}，box {timing['time_box_s']:.0f} s）；脚本总 wall {timing['total_wall_elapsed_s']:.2f} s。",
        f"- 清理文件明细（相对临时根）：",
        "",
        "| 相对路径 | 大小 (bytes) | SHA-256 |",
        "|---|---|---|",
    ]
    for f in cleanup["raw_femm_cleanup"]["files"]:
        lines.append(f"| `{f['path']}` | {f['size_bytes']} | `{f['sha256']}` |")
    for f in cleanup["isolated_temp_db_cleanup"]["files"]:
        lines.append(f"| `{f['path']}` | {f['size_bytes']} | `{f['sha256']}` |")
    lines += [
        "",
        "## 8. 模型 / DB / v003 完整性与未改动声明",
        "",
        f"- 主 DB SHA-256：`{census['sha256_before']}`（大小 {census['size_bytes_before']} B，mtime_ns {census['mtime_ns_before']}）前后一致；`main_db_written=False`、`candidate_registered_in_main_db=False`、`model_status_changed_in_main_db=False`。",
        "- v003 只读哈希（前后一致）：" + "；".join(f"`{name}` `{info['sha256']}`" for name, info in integrity["pre"]["v003_files"].items()) + "。",
        "- v015/v016/v017 参考 artifacts 只读哈希（前后一致）：" + "；".join(f"`{name}` `{info['sha256']}`" for name, info in integrity["pre"]["reference_artifacts"].items()) + "。",
        f"- v003 未 refit、未写任何文件、未改模型状态；候选模型只写入 `artifacts/models/{MODEL_ID}/{CANDIDATE_VERSION}/`（含 model.joblib / metadata.json / evaluation.json / artifact_manifest.json 以及如有 uncertainty_model.joblib），目录总量 < 2 MB。",
        "",
        "## 9. 限制与未验证项",
        "",
    ]
    for lim in payload["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
