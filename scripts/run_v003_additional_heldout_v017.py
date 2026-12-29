#!/usr/bin/env python
"""V0.1.7 independent additional held-out validation data for frozen v003.

Purpose
-------
Add five new, unique, non-degenerate physical designs in the held-out
``r3_staggered`` family that do NOT appear in any DB split (FIT/VAL/TEST/
VERIFY/VERIFY2/LAYOUT_SCAN), solve each with a real FEMM 4.2 2-D DC
current-flow coupon, and evaluate the frozen ``via-coupon-kgeom-dc`` v003
surrogate READ-ONLY on them.  This supplements the KI-02 evidence gap that the
official VERIFY2 split has only five points and all v003 held-out splits share
the single ``r3_staggered`` family.

Boundaries
----------
* Frozen model ``artifacts/models/via-coupon-kgeom-dc/v003/{model.joblib,metadata.json}``
  is loaded READ-ONLY and never refitted or rewritten.  Official evaluation
  files (``evaluation.json``, ``evaluation_verify.json``, ``evaluation_verify2.json``)
  are hashed before/after and never modified.
* Main SQLite DB is opened READ-ONLY (``mode=ro&immutable=1``,
  ``PRAGMA query_only=ON``); nothing is inserted or updated.
* Real FEMM files (``.fec/.anc/.json``) are written to the ASCII temp dir
  ``D:\\Temp\\19863\\opencode\\femm_v003_extra_tmp\\``, hashed/size-listed per
  file and deleted after the compact JSON has been built.
* FEMM calls go through ``FemmSession`` (built-in cross-process file lock).
* Only ``artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json``
  and ``docs/research/additional_heldout_check_v017.md`` are written in-repo.
* L2 FEMM 2-D DC fixed-0 V via-electrode coupon only; NOT AC, NOT 3-D, NOT a
  manufacturing/hardware release (``NOT_RELEASED``).  The independent summary
  is observation-only: it does not change v003 official metrics/evaluation or
  DB status and must not be used for unauthorized release.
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

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, sha256_text, write_json, write_text  # noqa: E402
from planarmag.experiments.domain import (  # noqa: E402
    evaluate_domain,
    raw_param_tolerance_from_meta,
    resolve_raw_param_domain,
)
from planarmag.experiments.features import (  # noqa: E402
    FEATURE_NAMES,
    coupon_params_dict,
    family_id,
    feature_vector,
    normalize_raw_param_value,
    physical_design_hash,
)
from planarmag.experiments.models import (  # noqa: E402
    load_predictor,
    predict_with_std,
    regression_metrics,
)
from planarmag.solvers.femm.adapter import (  # noqa: E402
    FemmSession,
    FemmViaCoupon,
    femm_environment,
    solve_via_coupon,
)

CHECK_ID = "additional_heldout_check_v017"
SCHEMA_VERSION = "1.0"
MODEL_ID = "via-coupon-kgeom-dc"
MODEL_VERSION = "v003"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / MODEL_VERSION
ART_MODEL_ROOT = ROOT / "artifacts" / "models" / MODEL_ID
OUT_JSON = ART_MODEL_ROOT / "additional_heldout_check_v017.json"
OUT_MD = ROOT / "docs" / "research" / "additional_heldout_check_v017.md"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
V016_ARTIFACT = ART_MODEL_ROOT / "independent_family_check_v016.json"
V015_ARTIFACT = ART_MODEL_ROOT / "ood_family_check_v015.json"
RAW_DIR = Path(r"D:\Temp\19863\opencode\femm_v003_extra_tmp")
RAW_DIR_PLACEHOLDER = "<TEMP>/femm_v003_extra_tmp/"
MAX_JSON_BYTES = 150 * 1024
KCL_LIMIT = 1e-5
IN_DOMAIN_REL_TOL = 0.02  # 2.0%, pre-registered before the FEMM solves of this check
TOLERANCE_RATIONALE = (
    "2.0% is the in-domain relative-error tolerance already fixed before the "
    "FEMM solves of independent_family_check_v016 (about 1.83x the worst "
    "frozen v003 held-out relative error: VERIFY2 max 1.093%, VERIFY max "
    "0.866%, TEST max 0.366%). It is carried forward unchanged and was fixed "
    "before any FEMM solve of this V0.1.7 check was executed."
)
TIME_BOX_S = 60.0
OFFICIAL_EVAL_FILES = {
    "evaluation.json": MODEL_DIR / "evaluation.json",
    "evaluation_verify.json": MODEL_DIR / "evaluation_verify.json",
    "evaluation_verify2.json": MODEL_DIR / "evaluation_verify2.json",
}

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

# Five new, unique, non-degenerate r3_staggered physical designs.  Every
# (n_cols, pitch_x_mm, pitch_y_mm) combination below is absent from all 58
# PASSED L2 rows in the main DB (checked in-code before any FEMM run), lies in
# the frozen v003 raw + 8-D feature boxes, and has px/py <= 1.2 (feature box).
POINT_SPECS: list[dict[str, Any]] = [
    {
        "point_id": "H1",
        "role": "additional_heldout_r3_staggered",
        "family": "r3_staggered",
        "coupon_id": "v017-r3c2-staggered-p1.1x1.1",
        "n_rows": 3,
        "n_cols": 2,
        "pattern": "staggered",
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.1,
        "rationale": (
            "3x2 staggered (N=6) at off-grid px=py=1.1 mm (px/py=1.0, "
            "d/px=d/py=0.272727); (n_cols=2, 1.1, 1.1) is absent from every "
            "DB L2 row/split. Non-degenerate interior point for the smallest "
            "r3_staggered via count."
        ),
    },
    {
        "point_id": "H2",
        "role": "additional_heldout_r3_staggered",
        "family": "r3_staggered",
        "coupon_id": "v017-r3c3-staggered-p1.3x1.1",
        "n_rows": 3,
        "n_cols": 3,
        "pattern": "staggered",
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.1,
        "rationale": (
            "3x3 staggered (N=9) at off-grid px=1.3 mm, py=1.1 mm with "
            "px/py=1.181818 just below the feature upper bound 1.2; absent "
            "from every DB L2 row/split."
        ),
    },
    {
        "point_id": "H3",
        "role": "additional_heldout_r3_staggered",
        "family": "r3_staggered",
        "coupon_id": "v017-r3c4-staggered-p1.1x1.0",
        "n_rows": 3,
        "n_cols": 4,
        "pattern": "staggered",
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.0,
        "rationale": (
            "3x4 staggered (N=12) at px=1.1 mm, py=1.0 mm (min pitch_y): "
            "d/py=0.3 at the feature upper bound and inv_sqrt_n/log_n at the "
            "N=12 box edge; absent from every DB L2 row/split."
        ),
    },
    {
        "point_id": "H4",
        "role": "additional_heldout_r3_staggered",
        "family": "r3_staggered",
        "coupon_id": "v017-r3c2-staggered-p1.3x1.2",
        "n_rows": 3,
        "n_cols": 2,
        "pattern": "staggered",
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.2,
        "rationale": (
            "3x2 staggered (N=6) at off-grid px=1.3 mm, max py=1.2 mm "
            "(d/py=0.25 at the feature lower bound); absent from every DB L2 "
            "row/split."
        ),
    },
    {
        "point_id": "H5",
        "role": "additional_heldout_r3_staggered",
        "family": "r3_staggered",
        "coupon_id": "v017-r3c3-staggered-p1.4x1.18",
        "n_rows": 3,
        "n_cols": 3,
        "pattern": "staggered",
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.18,
        "rationale": (
            "3x3 staggered (N=9) at max px=1.4 mm with off-grid py=1.18 mm: "
            "d/px=0.214286 at the feature lower bound, px/py=1.186441 within "
            "[0.833333, 1.2]. (3x3, 1.4, 1.2) already exists in VERIFY, so "
            "py=1.18 avoids physical duplication while probing the max-px "
            "boundary; absent from every DB L2 row/split."
        ),
    },
]


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
    span_x_staggered = (coupon.n_cols - 1) * px + (0.5 * px if coupon.pattern == "staggered" and coupon.n_rows >= 2 else 0.0)
    web = min(px, py) - dia
    layout = coupon.layout_mm()
    checks = {
        "pattern_is_rect_or_staggered": coupon.pattern in ("rect", "staggered"),
        "n_rows_ge_2_non_degenerate_staggering": bool(coupon.n_rows >= 2),
        "finished_diameter_lt_both_pitches": bool(dia < px and dia < py),
        "hole_to_hole_web_mm": round(web * 1e3, 6),
        "hole_to_hole_web_ge_0p20mm": bool(web >= 0.20e-3),
        "array_span_y_mm": round(span_y * 1e3, 6),
        "array_span_x_with_stagger_mm": round(span_x_staggered * 1e3, 6),
        "array_plus_hole_plus_margin_fits_pad_width": bool(span_y + dia + 0.2e-3 <= coupon.pad_width_m),
        "inlet_long_enough": bool(coupon.inlet_length_m > dia / 2 + 0.2e-3),
        "edge_margin_large_enough": bool(coupon.edge_margin_m > dia / 2 + 0.1e-3),
        "hole_count_equals_n_rows_x_n_cols": len(layout["holes"]) == coupon.n_rows * coupon.n_cols,
        "layout_length_matches_formula": bool(
            abs(layout["length_x_mm"] - (coupon.inlet_length_m * 1e3 + span_x_staggered * 1e3 + coupon.edge_margin_m * 1e3)) < 1e-9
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
        "design_echo_matches_requested": {
            "n_rows": coupon.n_rows,
            "n_cols": coupon.n_cols,
            "pattern": coupon.pattern,
            "pitch_x_mm": normalize_raw_param_value("pitch_x_mm", round(px * 1e3, 9)),
            "pitch_y_mm": normalize_raw_param_value("pitch_y_mm", round(py * 1e3, 9)),
            "finished_diameter_mm": round(dia * 1e3, 9),
            "plating_um": round(coupon.plating_thickness_m * 1e6, 9),
            "barrel_length_mm": round(coupon.barrel_length_m * 1e3, 9),
            "inlet_length_mm": round(coupon.inlet_length_m * 1e3, 9),
            "pad_width_mm": round(coupon.pad_width_m * 1e3, 9),
            "edge_margin_mm": round(coupon.edge_margin_m * 1e3, 9),
            "copper_thickness_um": round(coupon.copper_thickness_m * 1e6, 9),
            "temp_c": coupon.temp_c,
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
        finished_diameter_m=float(params["finished_diameter_mm"]) * 1e-3,
        plating_thickness_m=float(params["plating_um"]) * 1e-6,
        barrel_length_m=float(params["barrel_length_mm"]) * 1e-3,
        inlet_length_m=float(params["inlet_length_mm"]) * 1e-3,
        pad_width_m=float(params["pad_width_mm"]) * 1e-3,
        edge_margin_m=float(params["edge_margin_mm"]) * 1e-3,
        copper_thickness_m=float(params["copper_thickness_um"]) * 1e-6,
        pattern=str(params["pattern"]),
        temp_c=float(params.get("temp_c", 20.0)),
    )
    return c.layout_mm()


def read_db_readonly() -> dict[str, Any]:
    """Read L2 rows, all-sample design keys and v003 status from the main DB read-only."""
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        raw_rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.target_value, s.split, s.group_id "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id "
            "WHERE s.target_name = 'geometry_factor_total' AND s.tier = 'L2_FEMM_2D' "
            "AND s.solver = 'FEMM_CURRENT_FLOW' AND r.status = 'PASSED' "
            "ORDER BY s.split, s.group_id, s.sample_id"
        ).fetchall()
        all_rows = con.execute(
            "SELECT sample_id, tier, solver, target_name, split, group_id, params_json "
            "FROM samples ORDER BY sample_id"
        ).fetchall()
        model_rows = con.execute(
            "SELECT version, status, model_type, data_hash FROM models WHERE model_id = ? ORDER BY version",
            (MODEL_ID,),
        ).fetchall()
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
        for r in raw_rows
    ]
    all_samples = [
        {
            "sample_id": r["sample_id"],
            "split": r["split"],
            "tier": r["tier"],
            "target_name": r["target_name"],
            "params": json.loads(r["params_json"]),
        }
        for r in all_rows
    ]
    return {
        "l2_rows": l2_rows,
        "all_samples": all_samples,
        "models_table": [dict(r) for r in model_rows],
    }


def build_census(
    l2_rows: list[dict[str, Any]],
    meta: dict[str, Any],
    model_table: list[dict[str, Any]],
) -> dict[str, Any]:
    by_split: dict[str, int] = {}
    by_split_groups: dict[str, dict[str, int]] = {}
    families_by_split: dict[str, list[str]] = {}
    for r in l2_rows:
        split = str(r["split"])
        by_split[split] = by_split.get(split, 0) + 1
        group = str(r["group_id"])
        by_split_groups.setdefault(split, {})
        by_split_groups[split][group] = by_split_groups[split].get(group, 0) + 1
        fam = family_id(r["params"])
        families_by_split.setdefault(split, [])
        if fam not in families_by_split[split]:
            families_by_split[split].append(fam)
    for split in families_by_split:
        families_by_split[split] = sorted(families_by_split[split])

    train_ids = list(meta.get("training_sample_ids") or [])
    val_ids = [r["sample_id"] for r in l2_rows if r["split"] == "VAL"]
    fit_ids = [r["sample_id"] for r in l2_rows if r["split"] == "FIT"]
    test_ids = [r["sample_id"] for r in l2_rows if r["split"] == "TEST"]
    verify_groups = sorted({r["group_id"] for r in l2_rows if r["split"] == "VERIFY"})
    verify2_groups = sorted({r["group_id"] for r in l2_rows if r["split"] == "VERIFY2"})
    verify_ids = [r["sample_id"] for r in l2_rows if r["split"] == "VERIFY"]
    verify2_ids = [r["sample_id"] for r in l2_rows if r["split"] == "VERIFY2"]
    r3_staggered_rows = [
        r for r in l2_rows if family_id(r["params"]) == "r3_staggered"
    ]
    r3_staggered_designs = [
        {
            "sample_id": r["sample_id"],
            "split": r["split"],
            "group_id": r["group_id"],
            "n_cols": int(r["params"]["n_cols"]),
            "pitch_x_mm": float(r["params"]["pitch_x_mm"]),
            "pitch_y_mm": float(r["params"]["pitch_y_mm"]),
        }
        for r in r3_staggered_rows
    ]
    layout_rows = [r for r in l2_rows if r["split"] == "LAYOUT_SCAN"]
    layout_pads = sorted({r["params"].get("pad_width_mm") for r in layout_rows})
    layout_rows_n = sorted({r["params"].get("n_rows") for r in layout_rows})
    v003_status = next((m.get("status") for m in model_table if m.get("version") == MODEL_VERSION), None)
    return {
        "db_path_relative": "databases/simulation_factory.sqlite",
        "opened_mode": "ro&immutable=1 (PRAGMA query_only=ON)",
        "l2_femm_rows_total": len(l2_rows),
        "by_split": dict(sorted(by_split.items())),
        "by_split_groups": {k: dict(sorted(v.items())) for k, v in sorted(by_split_groups.items())},
        "families_by_split": dict(sorted(families_by_split.items())),
        "training_groups_metadata": list(meta.get("training_groups") or []),
        "test_groups_metadata": list(meta.get("test_groups") or []),
        "validation_groups_from_db": sorted({r["group_id"] for r in l2_rows if r["split"] == "VAL"}),
        "verify_groups_from_db": verify_groups,
        "verify2_groups_from_db": verify2_groups,
        "training_sample_ids_count": len(train_ids),
        "training_ids_equal_FIT_plus_VAL": bool(
            set(train_ids) == set(fit_ids) | set(val_ids) and len(train_ids) == len(fit_ids) + len(val_ids)
        ),
        "test_sample_ids_count": len(test_ids),
        "verify_sample_ids_count": len(verify_ids),
        "verify2_sample_ids_count": len(verify2_ids),
        "r3_staggered_rows_in_db": len(r3_staggered_rows),
        "r3_staggered_rows_in_training": sum(
            1 for r in r3_staggered_rows if r["sample_id"] in set(train_ids)
        ),
        "r3_staggered_existing_db_designs": r3_staggered_designs,
        "layout_scan_note": (
            f"LAYOUT_SCAN: {len(layout_rows)} rows, families {families_by_split.get('LAYOUT_SCAN', [])}, "
            f"n_rows {layout_rows_n}, pad_width_mm {layout_pads}; outside the v003 raw domain "
            "(n_rows>3, pad_width 6.5>4.0) and not used in training/evaluation."
            if layout_rows
            else "no LAYOUT_SCAN rows found"
        ),
        "v003_models_table_readonly_status": v003_status,
        "models_table_versions_status": [
            {"version": m.get("version"), "status": m.get("status"), "model_type": m.get("model_type")}
            for m in model_table
        ],
    }


def cleanup_raw_dir(raw_dir: Path) -> dict[str, Any]:
    """Hash/size-list every file under raw_dir, then delete raw_dir."""
    files: list[dict[str, Any]] = []
    if raw_dir.exists():
        for p in sorted(x for x in raw_dir.rglob("*") if x.is_file()):
            files.append(
                {
                    "path": p.relative_to(raw_dir).as_posix(),
                    "size_bytes": int(p.stat().st_size),
                    "sha256": sha256_file(p),
                }
            )
        shutil.rmtree(raw_dir)
    return {
        "raw_dir": RAW_DIR_PLACEHOLDER,
        "files": files,
        "total_files": len(files),
        "total_bytes": int(sum(f["size_bytes"] for f in files)),
        "deleted": not raw_dir.exists(),
        "deleted_at_utc": now_utc(),
        "policy": "raw .fec/.anc/.json written to ASCII temp dir only; SHA-256 + size recorded here, then directory deleted",
    }


def run_femm_point(
    coupon: FemmViaCoupon,
    raw_dir: Path,
    session: FemmSession,
    env: dict[str, Any],
) -> dict[str, Any]:
    """Run one real FEMM DC current-flow solve in an existing FemmSession."""
    started = now_utc()
    t0 = time.perf_counter()
    error: str | None = None
    result: dict[str, Any] | None = None
    try:
        result = solve_via_coupon(coupon, raw_dir, session=session, write_artifacts=True)
    except Exception as exc:  # record real error; cleanup happens at caller
        error = repr(exc)
    elapsed = time.perf_counter() - t0
    finished = now_utc()
    if result is None:
        return {
            "status": "FAILED_OR_UNVERIFIED",
            "solver_status": "FAILED",
            "error": error,
            "converged": False,
            "solver": "FEMM current-flow (csolv) 2-D planar",
            "solver_version": "FEMM 4.2 22Oct2023 / pyfemm 0.1.4",
            "tier": "L2_FEMM_2D",
            "started_at_utc": started,
            "finished_at_utc": finished,
            "elapsed_s": elapsed,
            "raw_files_present_after_solve": [],
        }

    m = result["metrics"]
    ana = result["analytical"]
    current_residual_pass = bool(m["i_in_residual_rel"] < KCL_LIMIT)
    kcl_residual_pass = bool(m["kcl_via_residual_rel"] < KCL_LIMIT)
    raw_files_present = sorted(
        p.name
        for p in (
            raw_dir / f"{coupon.coupon_id}.fec",
            raw_dir / f"{coupon.coupon_id}.anc",
            raw_dir / f"{coupon.coupon_id}.json",
        )
        if p.exists()
    )
    femm_verified = bool(
        result["status"] == "PASSED"
        and result["converged"]
        and current_residual_pass
        and kcl_residual_pass
        and m["p_sheet_w"] >= 0.0
        and result["mesh"].get("reported_nodes") is not None
        and len(raw_files_present) == 3
    )
    return {
        "status": "VERIFIED_LIVE_DC" if femm_verified else "FAILED_OR_UNVERIFIED",
        "solver_status": result["status"],
        "converged": bool(result["converged"]),
        "solver": result["solver"],
        "solver_version": result["solver_version"],
        "tier": result["tier"],
        "physics": result["physics"],
        "femm_environment": {
            "available": bool(env.get("available")),
            "pyfemm_version": env.get("pyfemm_version"),
            "error": env.get("error"),
        },
        "started_at_utc": started,
        "finished_at_utc": finished,
        "elapsed_s": elapsed,
        "settings": result["settings"],
        "mesh": result["mesh"],
        "problem_info": result["problem_info"],
        "analytical": ana,
        "metrics": {
            "geometry_factor_total": m["geometry_factor_total"],
            "geometry_factor_sheet": m["geometry_factor_sheet"],
            "sharing_factor": m["sharing_factor"],
            "p_sheet_w": m["p_sheet_w"],
            "r_sheet_eff_ohm": m["r_sheet_eff_ohm"],
            "r_sheet_ideal_ohm": m["r_sheet_ideal_ohm"],
            "r_barrel_eff_ohm": m["r_barrel_eff_ohm"],
            "r_barrel_ideal_ohm": m["r_barrel_ideal_ohm"],
            "r_total_eff_ohm": m["r_total_eff_ohm"],
            "r_total_ideal_ohm": m["r_total_ideal_ohm"],
            "i_total_a": m["i_total_a"],
            "i_in_a": m["i_in_a"],
            "i_in_residual_rel": m["i_in_residual_rel"],
            "kcl_via_residual_rel": m["kcl_via_residual_rel"],
            "sum_via_current_a": m["sum_via_current_a"],
            "via_current_min_a": m["via_current_min_a"],
            "via_current_max_a": m["via_current_max_a"],
            "via_current_mean_a": m["via_current_mean_a"],
            "via_current_std_a": m["via_current_std_a"],
            "via_current_max_over_mean": m["via_current_max_over_mean"],
            "via_current_min_over_mean": m["via_current_min_over_mean"],
        },
        "via_currents_a": result["via_currents_a"],
        "raw_files_present_after_solve": raw_files_present,
        "kcl": {
            "current_residual_limit": KCL_LIMIT,
            "kcl_residual_limit": KCL_LIMIT,
            "current_residual_pass": current_residual_pass,
            "kcl_residual_pass": kcl_residual_pass,
        },
        "mesh_check_note": (
            "status PASSED/converged means the linear solve completed with balanced currents; "
            "numerical mesh convergence is not separately checked for these single points "
            "(default mesh 0.15 mm / arc 12 deg applied)."
        ),
        "limitations": result["limitations"],
    }


def point_verdict(
    in_domain: bool,
    femm_verified: bool,
    rel_error: float | None,
    *,
    tol: float = IN_DOMAIN_REL_TOL,
) -> str:
    """Pure point-level classification used by the artifact and unit tests."""
    if not femm_verified:
        return "FEMM_FAILED"
    if not in_domain:
        return "OOD_REJECTED"
    if rel_error is not None and rel_error <= tol:
        return "IN_DOMAIN_PASS"
    return "IN_DOMAIN_LARGE_DEVIATION"


def overall_status(
    verdicts: list[str],
    *,
    integrity_ok: bool = True,
    cleanup_ok: bool = True,
) -> tuple[str, str]:
    """Pure overall classification returning (status, subtype).

    ``VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION`` means only that all FEMM/KCL
    checks, integrity checks and the pre-registered tolerance checks passed
    for this observation-only dataset; it is NOT a model/hardware release.
    """
    if not integrity_ok or not cleanup_ok:
        return "FAILED", "INTEGRITY_OR_CLEANUP_FAILURE"
    if any(v == "FEMM_FAILED" for v in verdicts):
        return "FAILED", "FEMM_FAILED"
    if any(v == "IN_DOMAIN_LARGE_DEVIATION" for v in verdicts):
        return "FAILED", "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE"
    if verdicts and all(v == "IN_DOMAIN_PASS" for v in verdicts):
        return "VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION", "ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE"
    if verdicts and all(v == "OOD_REJECTED" for v in verdicts):
        return "VERIFIED_OOD_REJECTED", "ALL_POINTS_OOD_REJECTED_WITH_FALLBACK"
    return "MIXED", "MIXED_VERDICTS"


def evaluate_v003_point(
    params: dict[str, Any],
    *,
    feature_names: list[str],
    model: Any,
    meta: dict[str, Any],
    X_train: np.ndarray,
    train_params: list[dict[str, Any]],
    raw_domain: dict[str, Any],
    raw_tol: float,
    k_target: float | None,
    femm_verified: bool,
    bounds_match: bool,
    model_hashes: dict[str, str],
) -> dict[str, Any]:
    ad = meta.get("applicability_domain") or {}
    outside_z_limit = float(ad.get("outside_z_limit", 1.0))
    fv = [float(x) for x in feature_vector(params, feature_names)]
    Xq = np.array([fv], dtype=float)
    domain = evaluate_domain(
        X_train,
        feature_names,
        Xq,
        train_params=train_params,
        query_params=[params],
        raw_param_domain=raw_domain,
        outside_z_limit=outside_z_limit,
        raw_param_abs_tol=raw_tol,
    )
    query_features = {name: float(val) for name, val in zip(feature_names, fv)}
    outside_names = list(domain["outside_features"][0])
    outside_details = []
    for name in outside_names:
        i = feature_names.index(name)
        val = float(fv[i])
        lo, hi = float(domain["feature_min"][name]), float(domain["feature_max"][name])
        eff = float(domain["feature_scale_effective"][name])
        displacement = max(val - hi, lo - val, 0.0)
        outside_details.append(
            {
                "feature": name,
                "value": val,
                "min": lo,
                "max": hi,
                "effective_std": eff,
                "displacement": float(displacement),
                "z": float(displacement / eff),
            }
        )
    mean, std = predict_with_std(model, Xq)
    k_pred = float(np.asarray(mean, dtype=float)[0])
    k_std = float(np.asarray(std, dtype=float)[0])
    feature_in = bool(domain["feature_in_domain"][0])
    raw_in = bool(domain["raw_param_in_domain"][0])
    in_domain = bool(domain["in_domain"][0])

    abs_error = abs(k_pred - k_target) if k_target is not None else None
    signed_error = (k_pred - k_target) if k_target is not None else None
    rel_error = (
        abs_error / abs(k_target)
        if (k_target not in (None, 0) and abs_error is not None)
        else None
    )
    signed_z = (signed_error / k_std) if (signed_error is not None and k_std > 0) else None
    abs_z = abs(signed_z) if signed_z is not None else None
    within_tol = bool(rel_error is not None and rel_error <= IN_DOMAIN_REL_TOL)
    verdict = point_verdict(in_domain, femm_verified, rel_error)
    would_be_used = bool(in_domain)

    return {
        "model_id": MODEL_ID,
        "version": MODEL_VERSION,
        "model_type": meta.get("model_type"),
        "model_dir": f"artifacts/models/{MODEL_ID}/{MODEL_VERSION}",
        "model_sha256": model_hashes["model.joblib"],
        "metadata_sha256": model_hashes["metadata.json"],
        "data_hash": meta.get("data_hash"),
        "loaded_read_only": True,
        "refit": False,
        "feature_names": feature_names,
        "query_features": query_features,
        "feature_domain": {
            "in_domain": feature_in,
            "outside_z": float(domain["outside_z"][0]),
            "outside_z_limit": outside_z_limit,
            "outside_features": outside_names,
            "outside_feature_details": outside_details,
            "metadata_feature_bounds_match_training": bool(bounds_match),
            "n_training_samples_used": len(train_params),
        },
        "raw_param_domain": {
            "in_domain": raw_in,
            "outside": list(domain["raw_param_outside"][0]),
            "n_outside": len(domain["raw_param_outside"][0]),
            "details": domain["raw_param_details"][0],
            "bounds": domain["raw_param_domain"],
            "abs_tol": raw_tol,
        },
        "in_domain": in_domain,
        "decision": "IN_DOMAIN" if in_domain else "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION",
        "fallback_to_real_simulation": not in_domain,
        "hard_prediction": {
            "k_geom_pred": k_pred,
            "k_geom_std": k_std,
            "would_be_used": would_be_used,
            "prediction_status": (
                "FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY"
                if in_domain
                else "OBSERVATION_ONLY_OOD_NOT_USABLE"
            ),
            "usable_for_design": False,
            "k_geom_target_femm": k_target,
            "abs_error": abs_error,
            "signed_error": signed_error,
            "rel_error": rel_error,
            "rel_error_pct": (rel_error * 100.0 if rel_error is not None else None),
            "signed_z_score_vs_gpr_std": signed_z,
            "abs_z_score_vs_gpr_std": abs_z,
            "std_over_abs_error": (
                k_std / abs_error if (abs_error not in (None, 0) and k_std is not None) else None
            ),
            "abs_error_within_1std": (
                bool(abs_error <= k_std) if (abs_error is not None and k_std > 0) else None
            ),
            "abs_error_within_2std": (
                bool(abs_error <= 2.0 * k_std) if (abs_error is not None and k_std > 0) else None
            ),
            "within_2pct_tolerance": within_tol,
            "in_domain_large_deviation": bool(in_domain and not within_tol),
            "domain_gate_failure": bool(in_domain and not within_tol),
            "note": (
                "Frozen v003 hard prediction returned because in_domain=True; research-only "
                "correction (NOT_RELEASED), not a hardware-design prediction. A large deviation "
                "beyond the 2% tolerance is reported as an in-domain gate loophole, not hidden."
                if in_domain
                else "in_domain=False, so would_be_used=False; this hard value is an observation only."
            ),
        },
        "point_verdict": verdict,
    }


def _metrics_for_pairs(pairs: list[tuple[float, float]]) -> dict[str, Any] | None:
    if not pairs:
        return None
    y_true = np.array([p[0] for p in pairs], dtype=float)
    y_pred = np.array([p[1] for p in pairs], dtype=float)
    m = regression_metrics(y_true, y_pred)
    return {k: (int(v) if k == "n" else float(v)) for k, v in m.items()}


def summarize_observations(designs_out: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure summary helper (R^2/MAPE/max rel error/domain coverage/std relation)."""
    pairs_all: list[tuple[float, float]] = []
    pairs_in: list[tuple[float, float]] = []
    table: dict[str, Any] = {}
    abs_z_list: list[float] = []
    stds: list[float] = []
    abs_errors: list[float] = []
    n_within_1 = 0
    n_within_2 = 0
    n_within_1std = 0
    n_within_2std = 0
    large_deviation_points: list[str] = []
    for d in designs_out:
        pid = d["point_id"]
        v = d["v003_evaluation"]
        hp = v["hard_prediction"]
        kt = hp["k_geom_target_femm"]
        kp = hp["k_geom_pred"]
        ks = hp["k_geom_std"]
        table[pid] = {
            "family": d["family"],
            "in_domain": v["in_domain"],
            "verdict": v["point_verdict"],
            "k_target": kt,
            "k_pred": kp,
            "k_std": ks,
            "abs_error": hp["abs_error"],
            "rel_error_pct": hp["rel_error_pct"],
            "abs_z": hp["abs_z_score_vs_gpr_std"],
        }
        if kt is not None:
            pairs_all.append((kt, kp))
            if v["in_domain"]:
                pairs_in.append((kt, kp))
            if hp["within_2pct_tolerance"]:
                n_within_2 += 1
            if v["in_domain"] and v["point_verdict"] == "IN_DOMAIN_LARGE_DEVIATION":
                large_deviation_points.append(pid)
        if hp["abs_z_score_vs_gpr_std"] is not None:
            abs_z_list.append(float(hp["abs_z_score_vs_gpr_std"]))
            stds.append(float(ks))
            abs_errors.append(float(hp["abs_error"]))
            if hp["abs_error_within_1std"]:
                n_within_1std += 1
            if hp["abs_error_within_2std"]:
                n_within_2std += 1

    metrics_all = _metrics_for_pairs(pairs_all)
    metrics_in = _metrics_for_pairs(pairs_in)
    n_points = len(designs_out)
    n_in_domain = sum(1 for d in designs_out if d["v003_evaluation"]["in_domain"])
    n_ood = n_points - n_in_domain
    n_femm_verified = sum(1 for d in designs_out if d["femm"].get("status") == "VERIFIED_LIVE_DC")
    max_rel_point = None
    max_rel_pct = None
    if metrics_all is not None:
        max_rel_pct = float(metrics_all["max_abs_rel_error_pct"])
        for pid, row in table.items():
            if row["rel_error_pct"] is not None and abs(row["rel_error_pct"] - max_rel_pct) <= 1e-12:
                max_rel_point = pid
                break
    mean_std = float(np.mean(stds)) if stds else None
    mean_abs_error = float(np.mean(abs_errors)) if abs_errors else None
    return {
        "n_points": n_points,
        "n_femm_verified": n_femm_verified,
        "n_in_domain": n_in_domain,
        "n_out_of_domain": n_ood,
        "domain_coverage": (n_in_domain / n_points if n_points else None),
        "metrics_all_femm_verified_points": metrics_all,
        "metrics_in_domain_points": metrics_in,
        "max_rel_error_pct": max_rel_pct,
        "max_rel_error_point": max_rel_point,
        "n_within_2pct_tolerance": n_within_2,
        "n_large_deviation": len(large_deviation_points),
        "large_deviation_points": large_deviation_points,
        "new_gate_loophole_observed": bool(large_deviation_points),
        "std_error_relation": {
            "n_points_with_std": len(abs_z_list),
            "mean_gpr_std": mean_std,
            "mean_abs_error": mean_abs_error,
            "mae_over_mean_std": (
                mean_abs_error / mean_std if (mean_abs_error is not None and mean_std not in (None, 0)) else None
            ),
            "mean_abs_z": (float(np.mean(abs_z_list)) if abs_z_list else None),
            "max_abs_z": (float(np.max(abs_z_list)) if abs_z_list else None),
            "n_abs_error_within_1std": n_within_1std,
            "n_abs_error_within_2std": n_within_2std,
            "per_point_abs_z": {
                pid: row["abs_z"] for pid, row in table.items()
            },
            "per_point_std_over_abs_error": {
                d["point_id"]: d["v003_evaluation"]["hard_prediction"]["std_over_abs_error"]
                for d in designs_out
            },
            "note": (
                "z = (K_pred - K_target)/K_std of the frozen GPR; abs_error <= 1 std or 2 std "
                "counts how often the real FEMM error lies inside the GPR predictive std band."
            ),
        },
        "summary_table": table,
        "observation_only": True,
        "official_v003_metrics_modified": False,
        "note": (
            "Independent observation on five new r3_staggered designs only. It is NOT the official "
            "v003 evaluation, does not modify evaluation.json / evaluation_verify*.json, DB status or "
            "model files, and is not authorized for release."
        ),
    }


def _sample_hash_or_none(sample_params: dict[str, Any]) -> str | None:
    required = ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")
    if not all(k in sample_params for k in required):
        return None
    try:
        return physical_design_hash(sample_params)
    except Exception:
        return None


def load_artifact_design_reference() -> dict[str, Any]:
    """Read v015/v016 artifact design hashes/layout signatures (read-only, optional)."""
    hashes: list[dict[str, str]] = []
    layout_sigs: list[dict[str, str]] = []
    if V016_ARTIFACT.exists():
        data = json.loads(V016_ARTIFACT.read_text(encoding="utf-8"))
        for d in data.get("designs", []):
            hashes.append({"source": "independent_family_check_v016", "point_id": str(d.get("point_id")), "hash": str(d.get("physical_design_hash"))})
            if d.get("hole_layout_signature"):
                layout_sigs.append({"source": "independent_family_check_v016", "point_id": str(d.get("point_id")), "sig": str(d.get("hole_layout_signature"))})
    if V015_ARTIFACT.exists():
        data = json.loads(V015_ARTIFACT.read_text(encoding="utf-8"))
        od = data.get("ood_design") or {}
        if od.get("physical_design_hash"):
            hashes.append({"source": "ood_family_check_v015", "point_id": "ood", "hash": str(od.get("physical_design_hash"))})
        layout = (od.get("geometry_validation") or {}).get("layout")
        if layout:
            layout_sigs.append({"source": "ood_family_check_v015", "point_id": "ood", "sig": layout_signature(layout)})
    return {"hashes": hashes, "layout_sigs": layout_sigs}


def build_markdown(payload: dict[str, Any]) -> str:
    census = payload["db_readonly_census"]
    sel = payload["design_selection"]
    crit = payload["pre_registered_criteria"]
    designs = payload["designs"]
    clean = payload["raw_cleanup"]
    integrity = payload["integrity"]
    summary = payload["independent_observation_summary"]
    stdrel = summary["std_error_relation"]
    ref = payload["official_reference_comparison"]
    m_all = summary["metrics_all_femm_verified_points"] or {}
    v2 = ref["official_verify2"]
    lines = [
        "# V0.1.7 独立补充 held-out 验证数据检查（冻结 v003 代理 + 真实 FEMM 对照）",
        "",
        f"- 检查 ID：`{payload['check_id']}`；状态：**{payload['status']}**（子类 `{payload['status_subtype']}`）；硬件状态：`{payload['hardware_status']}`",
        f"- 运行时间（UTC）：{payload['created_at_utc']}；性质：**独立观察（observation-only）**，不改变 v003 official evaluation/metrics、不改变 DB 状态、不用于任何发布授权",
        f"- 模型：`{MODEL_ID}` `{MODEL_VERSION}`（{designs[0]['v003_evaluation']['model_type']}，只读加载，refit=false；模型文件哈希前后一致：{integrity['model_files_unchanged']}；官方 evaluation*.json 哈希前后一致：{integrity['official_evaluation_files_unchanged']}；主 DB 只读且哈希前后一致：{integrity['db_unchanged']}）",
        f"- 模型 SHA-256：`{integrity['model_files']['model.joblib']['sha256_before']}`；metadata SHA-256：`{integrity['model_files']['metadata.json']['sha256_before']}`",
        f"- 数据 Hash（metadata）：`{designs[0]['v003_evaluation']['data_hash']}`；v003 状态未改动（DB 只读记录：`{census['v003_models_table_readonly_status']}`）",
        "",
        "## 1. 结论摘要",
        "",
        f"- **总体判定：`{payload['status']}` / `{payload['status_subtype']}`**（仅针对本次 5 个新 `r3_staggered` 物理设计的独立观察，不是官方 VERIFY2，不是模型/硬件发布）。",
    ]
    for reason in payload["status_reasons"]:
        lines.append(f"- {reason}")
    lines += [
        f"- std 与误差关系：平均 GPR std={stdrel['mean_gpr_std']:.6f}，平均 |误差|={stdrel['mean_abs_error']:.6f}（|误差|/std 均值比例 {stdrel['mae_over_mean_std']:.3f}）；平均 |z|={stdrel['mean_abs_z']:.3f}，max |z|={stdrel['max_abs_z']:.3f}；|误差|≤1σ 的点 {stdrel['n_abs_error_within_1std']}/{stdrel['n_points_with_std']}，≤2σ 的点 {stdrel['n_abs_error_within_2std']}/{stdrel['n_points_with_std']}。",
        f"- 新漏洞观察：**{'发现域内大偏差（超过预注册 2% 容限），见下文明细' if summary['new_gate_loophole_observed'] else '未发现超过预注册 2% 容限的域内大偏差；但 KI-14（r1_staggered 退化族域门禁漏洞）仍未关闭，本轮不覆盖该族'}**。",
        f"- 判据（FEMM 求解前固定）：{crit['in_domain_rule']}；容限 **{crit['in_domain_relative_error_tolerance']*100:.1f}%**（{crit['tolerance_rationale']}）。",
        "- 点级判定：" + "；".join(
            f"{d['point_id']} `{d['family']}` {d['params']['n_cols']}列 pitch {d['params']['pitch_x_mm']}×{d['params']['pitch_y_mm']} = **{d['v003_evaluation']['point_verdict']}**"
            for d in designs
        ) + "。",
        "",
        "## 2. 设计选择、唯一性与几何合法性",
        "",
        f"- 主 DB `{census['db_path_relative']}` 以 `{census['opened_mode']}` 只读打开；SHA-256 前后一致 `{census['unchanged']}`（`{census['sha256_before']}`）。",
        f"- L2 FEMM 行共 **{census['l2_femm_rows_total']}** 条：按 split 计数 `{census['by_split']}`；其中 `r3_staggered` 共 {census['r3_staggered_rows_in_db']} 条（训练集中 {census['r3_staggered_rows_in_training']} 条）。",
        f"- v003 训练 id 数 = {census['training_sample_ids_count']}（等于 FIT+VAL：{census['training_ids_equal_FIT_plus_VAL']}）；训练族 `{census['training_groups_metadata']}`；TEST 族 `{census['test_groups_metadata']}`（n={census['test_sample_ids_count']}）；VERIFY 族 `{census['verify_groups_from_db']}`（n={census['verify_sample_ids_count']}）；VERIFY2 族 `{census['verify2_groups_from_db']}`（n={census['verify2_sample_ids_count']}）。",
        f"- 证据缺口说明：{sel['ki02_evidence_gap_note']}",
        f"- 选择原则：{sel['why_these_points']}",
        f"- 非退化说明：{sel['non_degenerate_note']}",
        f"- 同族限制（如实声明）：{sel['not_unseen_family_note']}",
        f"- FEMM 求解前域预检全部通过：`{sel['all_points_in_domain_pre_femm']}`（outside_z={sel['pre_femm_domain_outside_z']}，原始参数域 outside={sel['pre_femm_raw_outside']}）；原始参数盒范围 `{sel['raw_box_ranges']}`；8-D 特征盒附加约束：{sel['feature_box_extra_constraint']}；{sel['existing_db_r3_staggered_note']}。",
        f"- {census['layout_scan_note']}",
        "",
        "DB 中已有的 r3_staggered 设计（只读 census）：" + "；".join(
            f"{x['sample_id']} ({x['split']}, {x['n_cols']}列 {x['pitch_x_mm']}×{x['pitch_y_mm']})"
            for x in census["r3_staggered_existing_db_designs"]
        ) + "。",
        "",
        "| 点 | 族 | n_rows × n_cols / pattern (N) | pitch_x × pitch_y (mm) | 固定参数 | 物理设计哈希 | 孔位签名 | DB 同物理/同孔位匹配 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        p = d["params"]
        u = d["uniqueness"]
        lines.append(
            f"| {d['point_id']} | `{d['family']}` | {p['n_rows']} × {p['n_cols']} / `{p['pattern']}` ({p['n_vias']} 孔) | "
            f"{p['pitch_x_mm']} × {p['pitch_y_mm']} | d={p['finished_diameter_mm']} mm, plating={p['plating_um']} µm, barrel={p['barrel_length_mm']} mm, "
            f"inlet={p['inlet_length_mm']}, pad={p['pad_width_mm']}, edge={p['edge_margin_mm']} mm, Cu={p['copper_thickness_um']} µm, T={p['temp_c']} °C | "
            f"`{d['physical_design_hash']}` | `{d['hole_layout_signature']}` | 物理 {u['db_physical_design_matches']} / 孔位 {u['db_geometry_layout_matches']} |"
        )
    lines += [
        "",
        "几何合法性与布局：",
        "",
        "| 点 | 几何校验全部通过 | Lx × Wy (mm) | 孔数 | 孔间铜桥 (mm) | y 跨度 (mm) | x 错位跨度 (mm) | 孔位布局 (mm) | 五点互不重复 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        g = d["geometry_validation"]
        c = g["checks"]
        lay = g["layout"]
        lines.append(
            f"| {d['point_id']} | {g['all_geometry_checks_pass']} | {lay['length_x_mm']:.3f} × {lay['width_y_mm']:.3f} | {lay['n_holes']} | "
            f"{c['hole_to_hole_web_mm']} | {c['array_span_y_mm']} | {c['array_span_x_with_stagger_mm']} | "
            f"{d['params']['pattern']}, holes={[(round(h['x_mm'],3), round(h['y_mm'],3)) for h in lay['holes']]} | "
            f"{d['uniqueness']['unique_among_v017_points']} |"
        )
    lines += [
        "",
        f"- 唯一性汇总：{payload['uniqueness_summary']['note']}",
        "",
        "## 3. 真实 FEMM 目标（L2 2-D DC current-flow，1 A，默认 mesh 0.15 mm / arc 12°）",
        "",
        f"- 运行计时：总 FEMM 耗时 {payload['run_timing']['total_femm_elapsed_s']:.3f} s（时间盒 {TIME_BOX_S:g} s，within_time_box={payload['run_timing']['within_time_box']}）；单次 FemmSession 内置锁。",
        "",
        "| 点 | 求解状态 | K_geom,total | K_geom,sheet | sharing_factor | p_sheet (W) | R_total_eff (Ω) | R_total_ideal (Ω) | I_in (A) | ΣI_via (A) | 电流残差 | KCL 残差 | nodes / elements | 耗时 (s) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        ft = d["femm"]
        if ft.get("status") != "VERIFIED_LIVE_DC":
            lines.append(
                f"| {d['point_id']} | {ft.get('status')} ({ft.get('solver_status')}) | — | — | — | — | — | — | — | — | — | — | — | {ft.get('elapsed_s', 0):.3f} |"
            )
            continue
        m = ft["metrics"]
        mesh = ft["mesh"]
        lines.append(
            f"| {d['point_id']} | `{ft['solver_status']}` / converged={ft['converged']} → `{ft['status']}` | **{m['geometry_factor_total']:.9f}** | {m['geometry_factor_sheet']:.9f} | "
            f"{m['sharing_factor']:.9f} | {m['p_sheet_w']:.9e} | {m['r_total_eff_ohm']:.9e} | {m['r_total_ideal_ohm']:.9e} | {m['i_in_a']:.9f} | {m['sum_via_current_a']:.9f} | "
            f"{m['i_in_residual_rel']:.3e} | {m['kcl_via_residual_rel']:.3e} | {mesh['reported_nodes']} / {mesh['reported_elements']} | {ft['elapsed_s']:.3f} |"
        )
    lines += ["", "详细 FEMM 指标（每点 via 电流、桶阻、电流极值）：", ""]
    for d in designs:
        ft = d["femm"]
        if ft.get("status") != "VERIFIED_LIVE_DC":
            lines.append(f"- {d['point_id']}：FEMM 失败/未验证：{ft.get('error')}")
            continue
        m = ft["metrics"]
        s = ft["settings"]
        lines.append(
            f"- {d['point_id']} `{d['coupon_id']}`：{ft['solver']}（{ft['solver_version']}），{ft['physics']}；f={s['frequency_hz']} Hz，depth={s['depth_mm']:.6g} mm，mesh={s['mesh_size_mm']} mm，arc={s['arc_max_deg']}°，"
            f"σ={s['conductivity_s_per_m']:.6g} S/m，ρ={s['rho_effective_ohm_m']:.6g} Ω·m，T={s['temp_c']} °C；"
            f"R_sheet_eff={m['r_sheet_eff_ohm']:.9e} Ω，R_sheet_ideal={m['r_sheet_ideal_ohm']:.9e} Ω，R_barrel_eff={m['r_barrel_eff_ohm']:.9e} Ω，R_barrel_ideal={m['r_barrel_ideal_ohm']:.9e} Ω；"
            f"via 电流 min/max/mean/max_over_mean={m['via_current_min_a']:.6f}/{m['via_current_max_a']:.6f}/{m['via_current_mean_a']:.6f} A/{m['via_current_max_over_mean']:.6f}；"
            f"via_currents_a={[round(x, 9) for x in ft['via_currents_a']]}；KCL pass={ft['kcl']['current_residual_pass']}/{ft['kcl']['kcl_residual_pass']}。"
        )
    lines += [
        f"- 网格说明：{designs[0]['femm'].get('mesh_check_note', 'n/a')}",
        "",
        "## 4. v003 冻结模型评估（只读、未 refit）",
        "",
        "| 点 | 查询特征 (inv_sqrt_n, log_n, staggered, n_rows, d/px, d/py, px/py, inlet/W) | 特征域 in_domain / outside_z / outside_features | 原始参数域 in_domain / outside | 综合 in_domain / 决策 |",
        "|---|---|---|---|---|",
    ]
    for d in designs:
        v = d["v003_evaluation"]
        fd = v["feature_domain"]
        rd = v["raw_param_domain"]
        qf = v["query_features"]
        fv = [qf[n] for n in v["feature_names"]]
        lines.append(
            f"| {d['point_id']} | {[round(x, 6) for x in fv]} | `{fd['in_domain']}` / {fd['outside_z']:.6f} / `{fd['outside_features']}` | "
            f"`{rd['in_domain']}` / `{rd['outside']}` | `{v['in_domain']}` / `{v['decision']}` |"
        )
    lines += [
        "",
        "| 点 | K_pred | std | would_be_used | 预测性质 | K_target (FEMM) | abs err | signed err | rel err (%) | z=(pred-target)/std | std/|err| | |err|≤1σ | ≤2% 容限 | 点级判定 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        hp = d["v003_evaluation"]["hard_prediction"]
        if hp["k_geom_target_femm"] is None:
            lines.append(
                f"| {d['point_id']} | {hp['k_geom_pred']:.9f} | {hp['k_geom_std']:.9f} | {hp['would_be_used']} | {hp['prediction_status']} | — | — | — | — | — | — | — | {hp['within_2pct_tolerance']} | `{d['v003_evaluation']['point_verdict']}` |"
            )
            continue
        lines.append(
            f"| {d['point_id']} | **{hp['k_geom_pred']:.9f}** | {hp['k_geom_std']:.9f} | **{hp['would_be_used']}** | `{hp['prediction_status']}` | **{hp['k_geom_target_femm']:.9f}** | {hp['abs_error']:.9f} | {hp['signed_error']:+.9f} | "
            f"**{hp['rel_error_pct']:.4f}%** | {hp['signed_z_score_vs_gpr_std']:+.3f} | {hp['std_over_abs_error']:.3f} | {hp['abs_error_within_1std']} | {hp['within_2pct_tolerance']} | `{d['v003_evaluation']['point_verdict']}` |"
        )
    lines += [
        "",
        f"- 判据：{crit['in_domain_rule']}；容限 {crit['in_domain_relative_error_tolerance']*100:.1f}%：{crit['tolerance_rationale']}",
        f"- 点级规则：{crit['point_rules']}",
        f"- 总体规则：{crit['overall_rules']}",
        "",
        "## 5. 独立观察汇总与官方指标对照（仅参考，不修改官方评估）",
        "",
        f"- {summary['note']}",
        "",
        "| 数据集 | n | 域覆盖率 | R² | MAPE (%) | max rel err (%) | 说明 |",
        "|---|---|---|---|---|---|---|",
        f"| **本次 V0.1.7 独立观察（新 r3_staggered）** | {summary['n_points']} | {summary['domain_coverage']*100:.1f}% | **{m_all.get('r2', float('nan')):.6f}** | **{m_all.get('mape_pct', float('nan')):.4f}** | **{summary['max_rel_error_pct']:.4f}** | 独立观察，不进入官方评估/DB |",
        f"| 官方 VERIFY2（仅只读引用） | {v2['n']} | {v2['domain_coverage']*100:.1f}% | {v2['metrics']['r2']:.6f} | {v2['metrics']['mape_pct']:.4f} | {v2['metrics']['max_abs_rel_error_pct']:.4f} | v003 官方 evaluation_verify2.json，未改动 |",
        f"| 官方 VERIFY（仅只读引用） | {ref['official_verify']['n']} | {ref['official_verify']['domain_coverage']*100:.1f}% | {ref['official_verify']['metrics']['r2']:.6f} | {ref['official_verify']['metrics']['mape_pct']:.4f} | {ref['official_verify']['metrics']['max_abs_rel_error_pct']:.4f} | v003 官方 evaluation_verify.json，未改动 |",
        f"| 官方 TEST（仅只读引用） | {ref['official_test']['n']} | {ref['official_test']['domain_coverage']*100:.1f}% | {ref['official_test']['metrics']['r2']:.6f} | {ref['official_test']['metrics']['mape_pct']:.4f} | {ref['official_test']['metrics']['max_abs_rel_error_pct']:.4f} | v003 官方 evaluation.json test_metrics_independent，未改动 |",
        "",
        f"- 官方评估文件 SHA-256 前后一致：`{integrity['official_evaluation_files_unchanged']}`；`official_v003_metrics_modified={payload['official_v003_metrics_modified']}`。",
        f"- 本次独立观察与官方 VERIFY2 的差异仅用于展示 v003 在额外新物理设计上的泛化表现；**不能**替换或覆盖 official VERIFY2/TEST/VERIFY 指标，**不能**用于模型晋级/回滚、DB 写入或发布授权（KI-02/KI-14 不因本检查自动关闭）。",
        "",
        "## 6. 模型 / DB / 官方评估文件完整性与未改动声明",
        "",
        f"- 冻结模型文件哈希前后一致：`{integrity['model_files_unchanged']}`；`model.joblib` `{integrity['model_files']['model.joblib']['sha256_before']}`；`metadata.json` `{integrity['model_files']['metadata.json']['sha256_before']}`。",
        f"- 官方评估文件哈希前后一致：`{integrity['official_evaluation_files_unchanged']}`：" + "；".join(
            f"`{name}` `{info['sha256_before']}`" for name, info in integrity["official_evaluation_files"].items()
        ) + "。",
        f"- 主 SQLite DB 只读、SHA-256 前后一致：`{integrity['db_unchanged']}`（`{census['sha256_before']}`）；未插入/更新任何行，未写入训练目录。",
        f"- v003 未重训、未修改、未改变模型状态（DB 中只读记录仍为 `{integrity['v003_model_status_in_db_readonly']}`；本检查不调用任何模型晋级/回滚，未 refit）。",
        f"- 官方指标未修改：`{integrity['official_metrics_modified']}`；主 DB 写入：`{integrity['main_db_written']}`；训练数据修改：`{integrity['training_data_changed']}`。",
        "",
        "## 7. 临时 raw 文件清理清单",
        "",
        f"- `{clean['raw_dir']}`：{clean['total_files']} 个文件，共 **{clean['total_bytes']}** bytes；已删除={clean['deleted']}（{clean['deleted_at_utc']}）；清理后目录存在={clean['directory_exists_after_cleanup']}。",
        f"- 按点：{json.dumps(clean['by_point'], ensure_ascii=False)}",
        "",
        "| 相对路径 | 大小 (bytes) | SHA-256 |",
        "|---|---|---|",
    ]
    for f in clean["files"]:
        lines.append(f"| `{f['path']}` | {f['size_bytes']} | `{f['sha256']}` |")
    lines += ["", "## 8. 限制与未验证项", ""]
    for lim in payload["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    created_at = now_utc()
    t_main0 = time.perf_counter()
    pre_model_hashes = {
        "model.joblib": sha256_file(MODEL_DIR / "model.joblib"),
        "metadata.json": sha256_file(MODEL_DIR / "metadata.json"),
    }
    pre_official_hashes = {name: sha256_file(path) for name, path in OFFICIAL_EVAL_FILES.items()}
    db_stat_before = DB_PATH.stat()
    db_hash_before = sha256_file(DB_PATH)

    model, meta = load_predictor(MODEL_DIR)
    feature_names = list(meta["feature_names"])
    if feature_names != FEATURE_NAMES:
        raise RuntimeError(f"unexpected feature order in v003 metadata: {feature_names}")
    ad = meta.get("applicability_domain") or {}
    outside_z_limit = float(ad.get("outside_z_limit", 1.0))
    raw_tol = raw_param_tolerance_from_meta(meta)

    db_read = read_db_readonly()
    db_rows = db_read["l2_rows"]
    all_samples = db_read["all_samples"]
    census = build_census(db_rows, meta, db_read["models_table"])
    by_id = {r["sample_id"]: r for r in db_rows}
    missing_train = sorted(set(meta["training_sample_ids"]) - set(by_id))
    if missing_train:
        raise RuntimeError(f"training samples missing from read-only DB: {missing_train}")
    train_rows = [by_id[i] for i in meta["training_sample_ids"]]
    train_params = [r["params"] for r in train_rows]
    X_train = np.array(
        [[float(x) for x in feature_vector(p, feature_names)] for p in train_params],
        dtype=float,
    )
    raw_domain = resolve_raw_param_domain(meta, train_params)
    bounds_match = True
    for i, name in enumerate(feature_names):
        lo_meta = float(ad["feature_min"][name])
        hi_meta = float(ad["feature_max"][name])
        if abs(lo_meta - float(X_train[:, i].min())) > 1e-9 or abs(hi_meta - float(X_train[:, i].max())) > 1e-9:
            bounds_match = False
    if not bounds_match:
        raise RuntimeError("v003 metadata feature bounds do not match reconstructed training matrix")

    # Build coupons/params and check geometry + uniqueness BEFORE any FEMM run.
    built: list[dict[str, Any]] = []
    for spec in POINT_SPECS:
        coupon = build_coupon(spec)
        params = query_params(coupon)
        geom = geometry_validation(coupon)
        if not geom["all_geometry_checks_pass"]:
            raise RuntimeError(f"{spec['point_id']} geometry validation failed: {geom}")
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

    # Pre-FEMM domain check for all 5 designs (must all be in-domain per task).
    X_q_all = np.array(
        [[float(x) for x in feature_vector(b["params"], feature_names)] for b in built],
        dtype=float,
    )
    pre_domain = evaluate_domain(
        X_train,
        feature_names,
        X_q_all,
        train_params=train_params,
        query_params=[b["params"] for b in built],
        raw_param_domain=raw_domain,
        outside_z_limit=outside_z_limit,
        raw_param_abs_tol=raw_tol,
    )
    pre_in_domain = [bool(x) for x in pre_domain["in_domain"]]
    if not all(pre_in_domain):
        raise RuntimeError(f"pre-FEMM domain check failed for v017 designs: {pre_in_domain}")
    pre_femm_domain_outside_z = {
        b["spec"]["point_id"]: float(pre_domain["outside_z"][i]) for i, b in enumerate(built)
    }
    pre_femm_raw_outside = {
        b["spec"]["point_id"]: list(pre_domain["raw_param_outside"][i]) for i, b in enumerate(built)
    }

    all_l2_hashes: dict[str, list[str]] = {}
    all_l2_layout_sigs: dict[str, list[str]] = {}
    for r in db_rows:
        try:
            h = physical_design_hash(r["params"])
        except Exception:
            continue
        all_l2_hashes.setdefault(h, []).append(r["sample_id"])
        try:
            all_l2_layout_sigs.setdefault(layout_signature(layout_for_params(r["params"])), []).append(r["sample_id"])
        except Exception:
            pass
    all_sample_hashes: dict[str, list[str]] = {}
    for s in all_samples:
        h = _sample_hash_or_none(s["params"])
        if h:
            all_sample_hashes.setdefault(h, []).append(s["sample_id"])
    art_ref = load_artifact_design_reference()
    art_hash_map: dict[str, list[str]] = {}
    for item in art_ref["hashes"]:
        art_hash_map.setdefault(item["hash"], []).append(f"{item['source']}:{item['point_id']}")
    art_sig_map: dict[str, list[str]] = {}
    for item in art_ref["layout_sigs"]:
        art_sig_map.setdefault(item["sig"], []).append(f"{item['source']}:{item['point_id']}")

    for b in built:
        p = b["params"]
        fam = family_id(p)
        if fam != b["spec"]["family"]:
            raise RuntimeError(f"family mismatch for {b['spec']['point_id']}: {fam} != {b['spec']['family']}")
        b["uniqueness"] = {
            "db_physical_design_matches": sorted(all_l2_hashes.get(b["design_hash"], [])),
            "db_geometry_layout_matches": sorted(all_l2_layout_sigs.get(b["layout_sig"], [])),
            "all_sample_physical_design_matches": sorted(all_sample_hashes.get(b["design_hash"], [])),
            "matches_v015_v016_artifact_designs": sorted(art_hash_map.get(b["design_hash"], [])),
            "matches_v015_v016_artifact_hole_layouts": sorted(art_sig_map.get(b["layout_sig"], [])),
            "unique_physical_design_vs_db": not all_l2_hashes.get(b["design_hash"]),
            "unique_hole_layout_vs_db": not all_l2_layout_sigs.get(b["layout_sig"]),
            "unique_vs_all_db_samples": not all_sample_hashes.get(b["design_hash"]),
            "unique_vs_v015_v016_artifacts": (
                not art_hash_map.get(b["design_hash"]) and not art_sig_map.get(b["layout_sig"])
            ),
            "unique_among_v017_points": True,  # verified below
            "in_any_db_split": bool(all_l2_hashes.get(b["design_hash"]) or all_l2_layout_sigs.get(b["layout_sig"])),
            "family_in_training_groups": fam in (meta.get("training_groups") or []),
            "family_in_test_groups": fam in (meta.get("test_groups") or []),
            "family_in_verify_groups": fam in census["verify_groups_from_db"],
            "family_in_verify2_groups": fam in census["verify2_groups_from_db"],
            "family_in_any_v003_train_or_eval_split": fam in census["families_by_split"].get("FIT", []) + census["families_by_split"].get("VAL", []) + census["families_by_split"].get("TEST", []) + census["families_by_split"].get("VERIFY", []) + census["families_by_split"].get("VERIFY2", []),
        }
    if (
        len({b["design_hash"] for b in built}) != len(built)
        or len({b["layout_sig"] for b in built}) != len(built)
    ):
        for b in built:
            b["uniqueness"]["unique_among_v017_points"] = False
        raise RuntimeError("v017 point designs are not mutually unique")
    if not all(
        b["uniqueness"]["unique_physical_design_vs_db"]
        and b["uniqueness"]["unique_hole_layout_vs_db"]
        and b["uniqueness"]["unique_vs_all_db_samples"]
        and b["uniqueness"]["unique_vs_v015_v016_artifacts"]
        for b in built
    ):
        raise RuntimeError(f"v017 designs overlap existing DB/artifact designs: {[b['uniqueness'] for b in built]}")
    uniqueness_summary = {
        "all_points_unique_physical_hash_vs_db": all(b["uniqueness"]["unique_physical_design_vs_db"] for b in built),
        "all_points_unique_hole_layout_vs_db": all(b["uniqueness"]["unique_hole_layout_vs_db"] for b in built),
        "all_points_unique_vs_all_db_samples": all(b["uniqueness"]["unique_vs_all_db_samples"] for b in built),
        "all_points_unique_vs_v015_v016_artifacts": all(b["uniqueness"]["unique_vs_v015_v016_artifacts"] for b in built),
        "all_points_mutually_unique": True,
        "note": (
            "Each of the five points was checked BEFORE any FEMM run against all 58 PASSED L2 FEMM rows "
            "in the main DB by (a) canonical physical_design_hash over RAW_DOMAIN_PARAMS + pattern, and "
            "(b) its 2-D hole-layout signature (Lx, Wy, depth, hole x/y coordinates, pattern-label free). "
            "All five are unique on both checks, unique against all 82 DB samples (physical hash; the 24 "
            "L1_DOWELL rows carry no coupon geometry), unique against the v015 OOD and v016 artifact designs, "
            "and mutually distinct."
        ),
    }

    # Real FEMM solves in one FemmSession (built-in cross-process lock), then cleanup.
    env = femm_environment()
    femm_results: dict[str, dict[str, Any]] = {}
    if RAW_DIR.exists() and any(RAW_DIR.iterdir()):
        raise FileExistsError(f"refusing to run: raw temp dir already exists and is not empty: {RAW_DIR}")
    total_femm_elapsed = 0.0
    try:
        with FemmSession() as session:  # built-in cross-process FEMM lock
            for b in built:
                pid = b["spec"]["point_id"]
                ft = run_femm_point(b["coupon"], RAW_DIR, session, env)
                total_femm_elapsed += float(ft.get("elapsed_s", 0.0))
                femm_results[pid] = ft
    finally:
        raw_cleanup = cleanup_raw_dir(RAW_DIR)

    by_point_cleanup: dict[str, dict[str, Any]] = {}
    for b in built:
        cid = b["spec"]["coupon_id"]
        fs = [f for f in raw_cleanup["files"] if f["path"].startswith(cid)]
        by_point_cleanup[b["spec"]["point_id"]] = {
            "files": len(fs),
            "bytes": int(sum(f["size_bytes"] for f in fs)),
            "file_names": [f["path"] for f in fs],
        }
    raw_cleanup["by_point"] = by_point_cleanup
    raw_cleanup["directory_exists_after_cleanup"] = bool(RAW_DIR.exists())

    # Evaluate frozen v003 (read-only) for each point.
    designs_out: list[dict[str, Any]] = []
    for b in built:
        spec = b["spec"]
        p = b["params"]
        ft = femm_results[spec["point_id"]]
        k_target = (
            float(ft["metrics"]["geometry_factor_total"])
            if ft.get("status") == "VERIFIED_LIVE_DC" and "metrics" in ft
            else None
        )
        femm_verified = bool(ft.get("status") == "VERIFIED_LIVE_DC")
        ev = evaluate_v003_point(
            p,
            feature_names=feature_names,
            model=model,
            meta=meta,
            X_train=X_train,
            train_params=train_params,
            raw_domain=raw_domain,
            raw_tol=raw_tol,
            k_target=k_target,
            femm_verified=femm_verified,
            bounds_match=bounds_match,
            model_hashes=pre_model_hashes,
        )
        designs_out.append(
            {
                "point_id": spec["point_id"],
                "role": spec["role"],
                "family": spec["family"],
                "coupon_id": spec["coupon_id"],
                "params": p,
                "rationale": spec["rationale"],
                "physical_design_hash": b["design_hash"],
                "hole_layout_signature": b["layout_sig"],
                "uniqueness": b["uniqueness"],
                "geometry_validation": b["geom"],
                "femm": ft,
                "v003_evaluation": ev,
            }
        )

    post_model_hashes = {
        "model.joblib": sha256_file(MODEL_DIR / "model.joblib"),
        "metadata.json": sha256_file(MODEL_DIR / "metadata.json"),
    }
    post_official_hashes = {name: sha256_file(path) for name, path in OFFICIAL_EVAL_FILES.items()}
    db_stat_after = DB_PATH.stat()
    db_hash_after = sha256_file(DB_PATH)
    model_files_unchanged = bool(pre_model_hashes == post_model_hashes)
    official_evaluation_files_unchanged = bool(pre_official_hashes == post_official_hashes)
    db_unchanged = bool(
        db_hash_before == db_hash_after
        and db_stat_before.st_size == db_stat_after.st_size
        and db_stat_before.st_mtime_ns == db_stat_after.st_mtime_ns
    )
    within_time_box = bool(total_femm_elapsed <= TIME_BOX_S)

    verdicts = [d["v003_evaluation"]["point_verdict"] for d in designs_out]
    integrity_ok = bool(
        model_files_unchanged
        and official_evaluation_files_unchanged
        and db_unchanged
        and bounds_match
    )
    cleanup_ok = bool(raw_cleanup["deleted"] and not RAW_DIR.exists())
    status, status_subtype = overall_status(verdicts, integrity_ok=integrity_ok, cleanup_ok=cleanup_ok)

    summary = summarize_observations(designs_out)
    in_domain_large = [
        d for d in designs_out if d["v003_evaluation"]["point_verdict"] == "IN_DOMAIN_LARGE_DEVIATION"
    ]
    passing = [
        d for d in designs_out if d["v003_evaluation"]["point_verdict"] == "IN_DOMAIN_PASS"
    ]
    ood = [d for d in designs_out if d["v003_evaluation"]["point_verdict"] == "OOD_REJECTED"]

    status_reasons: list[str] = []
    for d in in_domain_large:
        hp = d["v003_evaluation"]["hard_prediction"]
        status_reasons.append(
            f"{d['point_id']}（`r3_staggered`，{d['params']['n_rows']}×{d['params']['n_cols']} staggered，pitch {d['params']['pitch_x_mm']}×{d['params']['pitch_y_mm']} mm）"
            f"被特征域与原始参数域同时判为 in_domain=True（outside_z={d['v003_evaluation']['feature_domain']['outside_z']}，outside=[]），冻结 v003 会给出 would_be_used=True 的硬预测 "
            f"K_pred={hp['k_geom_pred']:.6f}±{hp['k_geom_std']:.6f}，但真实 FEMM 目标 K_femm={hp['k_geom_target_femm']:.6f}，"
            f"相对误差 {hp['rel_error_pct']:.4f}% > {IN_DOMAIN_REL_TOL*100:.1f}% 容限 → 域内大偏差（新 held-out 数据上的门禁漏洞证据，如实记录）。"
        )
    for d in passing:
        hp = d["v003_evaluation"]["hard_prediction"]
        status_reasons.append(
            f"{d['point_id']}（`r3_staggered`，{d['params']['n_rows']}×{d['params']['n_cols']} staggered，pitch {d['params']['pitch_x_mm']}×{d['params']['pitch_y_mm']} mm）"
            f"in_domain=True，K_pred={hp['k_geom_pred']:.6f}±{hp['k_geom_std']:.6f} vs K_femm={hp['k_geom_target_femm']:.6f}，"
            f"相对误差 {hp['rel_error_pct']:.4f}% ≤ {IN_DOMAIN_REL_TOL*100:.1f}%，通过预注册容限（IN_DOMAIN_PASS）。"
        )
    for d in ood:
        hp = d["v003_evaluation"]["hard_prediction"]
        status_reasons.append(
            f"{d['point_id']}（`r3_staggered`）被适用域拒识（fallback_to_real_simulation=True）；"
            f"硬预测仅观察（would_be_used=False），相对误差 {hp['rel_error_pct']:.4f}%。"
        )
    status_reasons.append(
        "所有真实 FEMM L2 DC 求解均需通过 KCL/电流平衡检查；本次实际结果："
        + "；".join(
            f"{d['point_id']} `{d['femm'].get('status')}` (i_in_res={d['femm'].get('metrics', {}).get('i_in_residual_rel', 'n/a')}, "
            f"kcl_res={d['femm'].get('metrics', {}).get('kcl_via_residual_rel', 'n/a')})"
            for d in designs_out
        )
        + "。"
    )
    status_reasons.append(
        f"独立汇总观察（非官方 VERIFY2）：n={summary['n_points']}，域覆盖率={summary['domain_coverage']*100:.1f}%，"
        f"R²={summary['metrics_all_femm_verified_points']['r2']:.6f}，MAPE={summary['metrics_all_femm_verified_points']['mape_pct']:.4f}%，"
        f"max rel error={summary['max_rel_error_pct']:.4f}%（{summary['max_rel_error_point']}）。"
        if summary["metrics_all_femm_verified_points"] is not None
        else "无可用 FEMM 目标，未计算汇总指标。"
    )
    status_reasons.append(
        f"原始临时文件已按 SHA-256/大小清单删除（{raw_cleanup['total_files']} 个文件，{raw_cleanup['total_bytes']} bytes）；"
        f"v003 模型文件哈希前后一致={model_files_unchanged}，官方 evaluation*.json 哈希前后一致={official_evaluation_files_unchanged}，"
        f"主 DB SHA-256 前后一致={db_unchanged}；未 refit、未写主 DB、未改训练目录、未改官方指标/模型状态。"
    )

    # Read-only official reference metrics (purely for comparison; files never modified).
    ev2 = json.loads(OFFICIAL_EVAL_FILES["evaluation_verify2.json"].read_text(encoding="utf-8"))
    evv = json.loads(OFFICIAL_EVAL_FILES["evaluation_verify.json"].read_text(encoding="utf-8"))
    ev0 = json.loads(OFFICIAL_EVAL_FILES["evaluation.json"].read_text(encoding="utf-8"))
    test_app = ev0.get("test_applicability") or {}
    test_in = test_app.get("in_domain") or []
    official_reference_comparison = {
        "note": (
            "Read-only reference values from the frozen v003 official evaluation files. They are shown "
            "ONLY for context; this V0.1.7 check does not modify them and its independent summary must "
            "not replace official VERIFY2/TEST/VERIFY metrics or authorize model/DB release actions."
        ),
        "official_files": {
            name: f"artifacts/models/{MODEL_ID}/{MODEL_VERSION}/{name}" for name in OFFICIAL_EVAL_FILES
        },
        "official_verify2": {
            "split": ev2.get("split"),
            "n": int((ev2.get("metrics") or {}).get("n", 0)),
            "domain_coverage": float(ev2.get("domain_coverage", 0.0)),
            "metrics": ev2.get("metrics"),
            "note": ev2.get("note"),
        },
        "official_verify": {
            "split": evv.get("split"),
            "n": int((evv.get("metrics") or {}).get("n", 0)),
            "domain_coverage": float(evv.get("domain_coverage", 0.0)),
            "metrics": evv.get("metrics"),
            "note": evv.get("note"),
        },
        "official_test": {
            "split": "TEST",
            "n": int((ev0.get("test_metrics_independent") or {}).get("n", 0)),
            "domain_coverage": (sum(1 for x in test_in if x) / len(test_in)) if test_in else 0.0,
            "metrics": ev0.get("test_metrics_independent"),
            "note": "metrics from evaluation.json test_metrics_independent; domain coverage from test_applicability.in_domain",
        },
        "this_independent_check": {
            "n": summary["n_points"],
            "domain_coverage": summary["domain_coverage"],
            "metrics": summary["metrics_all_femm_verified_points"],
            "note": "independent observation only; new r3_staggered physical designs not in DB",
        },
    }

    acceptance_criteria = {
        "femm_verified": (
            "solver_status PASSED, converged True, i_in_residual_rel < 1e-5, kcl_via_residual_rel < 1e-5, "
            "p_sheet_w >= 0, reported_nodes present, 3 raw files present; f=0 Hz, 1 A, temp 20 C, "
            "mesh 0.15 mm, arc 12 deg"
        ),
        "in_domain_rule": (
            "frozen v003 metadata applicability_domain: 8-D feature box (outside_z <= 1.0) AND "
            "12-parameter raw box (abs_tol 1e-9); in_domain = feature_in_domain AND raw_param_in_domain"
        ),
        "in_domain_relative_error_tolerance": IN_DOMAIN_REL_TOL,
        "tolerance_rationale": TOLERANCE_RATIONALE,
        "raw_box_n_rows": [float(meta["raw_param_domain"]["n_rows"]["min"]), float(meta["raw_param_domain"]["n_rows"]["max"])],
        "point_rules": (
            "FEMM_FAILED if FEMM not verified; OOD_REJECTED if in_domain=False (fallback, would_be_used=False, "
            "prediction observation-only); IN_DOMAIN_PASS if in_domain=True, FEMM verified and rel_error <= 2.0%; "
            "IN_DOMAIN_LARGE_DEVIATION (domain_gate_failure) if in_domain=True, FEMM verified and rel_error > 2.0%"
        ),
        "overall_rules": (
            "FAILED if any FEMM failure, integrity/cleanup failure or any IN_DOMAIN_LARGE_DEVIATION (gate loophole); "
            "VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION if all points IN_DOMAIN_PASS (observation-only status, not a "
            "model/hardware release); VERIFIED_OOD_REJECTED if all points OOD_REJECTED; MIXED if FEMM/integrity/"
            "cleanup are OK and points are a mixture of IN_DOMAIN_PASS and OOD_REJECTED only"
        ),
        "time_box_s": TIME_BOX_S,
        "mesh_settings": {"mesh_size_mm": 0.15, "arc_max_deg": 12.0, "total_current_a": 1.0, "temp_c": 20.0},
    }

    selection = {
        "family": "r3_staggered",
        "ki02_evidence_gap_note": (
            "v003 官方 held-out splits 全部只有 r3_staggered 一个家族：TEST n=4、VERIFY n=5、VERIFY2 n=5；"
            "因此 KI-02 的 'VERIFY2 仅 5 点且同族' 证据缺口包含两层：点数少（n=5）与同族（全部 r3_staggered）。"
            "本检查在同一 held-out 家族内新增 5 个未进入任何 DB 行的全新物理设计，补充点数证据；"
            "但由于仍是同一 r3_staggered 族，不解决跨族覆盖问题，也不能替代未见族检查（KI-14 仍未关闭）。"
        ),
        "why_these_points": (
            "选择非退化（n_rows=3，奇数行真实错位 px/2）、有代表性的 r3_staggered 新组合：覆盖 n_cols=2/3/4（N=6/9/12）、"
            "px∈{1.1,1.3,1.4 max}、py∈{1.0 min,1.1,1.18,1.2 max}，包含内部 off-grid 点（H1 1.1×1.1、H2 1.3×1.1）"
            "与域边界点（H3 py=1.0 且 N=12 边界、H4 py=1.2/d_py 下界、H5 px=1.4/d_px 下界且 px/py=1.1864 接近特征上界 1.2）。"
            "五个组合均不在 DB 任一 split（含 LAYOUT_SCAN）中，且满足 v003 原始参数盒与 8-D 特征盒。"
        ),
        "non_degenerate_note": (
            "所有点 n_rows=3>=2，staggered 奇数行沿 x 平移 px/2，孔位不与同参数 rect 布局重合，"
            "避免 v016 r1_staggered (n_rows=1) 的退化布局问题；物理设计哈希与孔位布局签名均唯一。"
        ),
        "not_unseen_family_note": (
            "r3_staggered 已在 v003 训练 metadata 的 test_groups 中，并用于官方 TEST/VERIFY/VERIFY2 评估；"
            "本检查的设计没有进入 v003 训练/验证/拟合数据（DB 中无对应行），对拟合模型是真正 held-out，"
            "但不是 '未见几何族'，不能用来证明域门禁对未见族有效。"
        ),
        "all_points_in_domain_pre_femm": True,
        "pre_femm_domain_outside_z": pre_femm_domain_outside_z,
        "pre_femm_raw_outside": pre_femm_raw_outside,
        "raw_box_ranges": {
            "n_rows": [1, 3],
            "n_cols": [2, 4],
            "pitch_x_mm": [1.0, 1.4],
            "pitch_y_mm": [1.0, 1.2],
            "other_raw_params_fixed_at_training_values": True,
        },
        "feature_box_extra_constraint": (
            "px/py <= 1.2 (feature upper bound; lower bound 1.0/1.2=0.8333 is automatic for raw px>=1.0, py<=1.2); "
            "the pitch box is continuous, so the five points are a representative non-exhaustive subset rather than a grid enumeration"
        ),
        "existing_db_r3_staggered_note": (
            "All 14 existing DB r3_staggered rows use discrete grid pitches px in {1.0,1.2,1.4} and py in {1.0,1.2}; "
            "DB already has 14 distinct (n_cols, px, py) combinations of r3_staggered and the 5 new designs are all "
            "absent off-grid combinations (px=1.1/1.3/1.4, py=1.0/1.1/1.18/1.2)"
        ),
        "n_existing_r3_staggered_in_db": census["r3_staggered_rows_in_db"],
        "n_new_designs": len(designs_out),
    }

    limitations = [
        (
            "All five new designs belong to the same held-out family r3_staggered (n_rows=3 staggered); this "
            "supplements the small-n VERIFY2 evidence gap (5 new unique points) but does NOT provide a new geometry "
            "family, does NOT close KI-02's 'same family' limitation, and does NOT close KI-14 (v016 r1_staggered "
            "degenerate-family domain-gate loophole remains OPEN; v003 should not be used for that joint feature/"
            "class until the gate is fixed and revalidated)."
        ),
        (
            "Five designs are a representative, non-exhaustive subset of the continuous in-box r3_staggered pitch "
            "region; not all remaining combinations were solved."
        ),
        (
            "L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only; "
            "no AC skin/proximity/eddy-current, 3-D, thermal or insulation physics; single default mesh (0.15 mm "
            "block mesh, 12 deg arc) per point, no multi-level mesh-convergence study for these new points; "
            "KCL/current balance pass does not prove numerical mesh convergence."
        ),
        (
            "The 2.0% in-domain tolerance is the pre-registered engineering criterion carried from v016 (grounded in "
            "frozen v003 held-out errors), not a manufacturer specification; it does not release hardware."
        ),
        (
            "Independent observation only: the five points were NOT inserted into the main DB, were NOT used to "
            "refit/select/tune v003, and do NOT modify official evaluation.json / evaluation_verify*.json / model "
            "status. The summary R^2/MAPE/max relative error/domain coverage is not the official VERIFY2 result and "
            "must not be used for model promotion, rollback or any release authorization."
        ),
        (
            "Physics model scope unchanged: DC L2 FEMM 2-D coupon, fixed-0 V via electrodes, research-only "
            "correction (NOT_RELEASED); not fabrication-ready, not insulation- or thermally qualified, not safe to energize."
        ),
        (
            "Raw .fec/.anc/.json files were hash/size-listed and deleted; only this compact JSON and the accompanying "
            "MD survive. Main SQLite DB, v003 model artifacts and official evaluation files were not modified."
        ),
    ]

    finished_at = now_utc()
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "check_id": CHECK_ID,
        "kind": "independent_additional_heldout_validation_data_with_real_femm_targets",
        "created_at_utc": created_at,
        "finished_at_utc": finished_at,
        "status": status,
        "status_subtype": status_subtype,
        "status_reasons": status_reasons,
        "hardware_status": "NOT_RELEASED",
        "observation_only": True,
        "official_v003_metrics_modified": False,
        "model_status_changed": False,
        "not_for_release": True,
        "scope": (
            "Independent read-only V0.1.7 held-out observation of frozen via-coupon-kgeom-dc v003 on five new, "
            "unique, non-degenerate r3_staggered physical designs (not present in any DB split) with five real "
            "L2 FEMM 2-D DC targets; supplements KI-02 small-n VERIFY2 evidence without changing DB, model, "
            "official evaluation/metrics or model status."
        ),
        "pre_registered_criteria": acceptance_criteria,
        "db_readonly_census": {
            "sha256_before": db_hash_before,
            "sha256_after": db_hash_after,
            "size_bytes_before": int(db_stat_before.st_size),
            "size_bytes_after": int(db_stat_after.st_size),
            "mtime_ns_before": int(db_stat_before.st_mtime_ns),
            "mtime_ns_after": int(db_stat_after.st_mtime_ns),
            "unchanged": db_unchanged,
            **census,
        },
        "design_selection": selection,
        "designs": designs_out,
        "uniqueness_summary": uniqueness_summary,
        "raw_cleanup": raw_cleanup,
        "run_timing": {
            "total_femm_elapsed_s": total_femm_elapsed,
            "time_box_s": TIME_BOX_S,
            "within_time_box": within_time_box,
            "total_script_elapsed_s": time.perf_counter() - t_main0,
        },
        "integrity": {
            "model_files": {
                name: {
                    "sha256_before": pre_model_hashes[name],
                    "sha256_after": post_model_hashes[name],
                    "unchanged": pre_model_hashes[name] == post_model_hashes[name],
                }
                for name in pre_model_hashes
            },
            "official_evaluation_files": {
                name: {
                    "path": f"artifacts/models/{MODEL_ID}/{MODEL_VERSION}/{name}",
                    "sha256_before": pre_official_hashes[name],
                    "sha256_after": post_official_hashes[name],
                    "unchanged": pre_official_hashes[name] == post_official_hashes[name],
                }
                for name in pre_official_hashes
            },
            "model_files_unchanged": model_files_unchanged,
            "official_evaluation_files_unchanged": official_evaluation_files_unchanged,
            "db_unchanged": db_unchanged,
            "v003_model_status_in_db_readonly": census["v003_models_table_readonly_status"],
            "model_status_changed": False,
            "model_retrained_or_refit": False,
            "main_db_written": False,
            "training_data_changed": False,
            "official_metrics_modified": False,
            "metadata_bounds_match_training": bounds_match,
            "v003_evaluation_refit": False,
        },
        "independent_observation_summary": summary,
        "official_reference_comparison": official_reference_comparison,
        "limitations": limitations,
    }

    write_json(OUT_JSON, payload)
    write_text(OUT_MD, build_markdown(payload))
    size = OUT_JSON.stat().st_size
    if size >= MAX_JSON_BYTES:
        raise RuntimeError(f"compact JSON too large: {size} bytes >= {MAX_JSON_BYTES}")
    print(
        json.dumps(
            {
                "status": status,
                "status_subtype": status_subtype,
                "points": summary["summary_table"],
                "observation_metrics": summary["metrics_all_femm_verified_points"],
                "domain_coverage": summary["domain_coverage"],
                "n_large_deviation": summary["n_large_deviation"],
                "large_deviation_points": summary["large_deviation_points"],
                "raw_total_files": raw_cleanup["total_files"],
                "raw_total_bytes": raw_cleanup["total_bytes"],
                "raw_deleted": raw_cleanup["deleted"],
                "model_files_unchanged": model_files_unchanged,
                "official_evaluation_files_unchanged": official_evaluation_files_unchanged,
                "db_unchanged": db_unchanged,
                "total_femm_elapsed_s": total_femm_elapsed,
                "json_bytes": size,
                "out_json": str(OUT_JSON.relative_to(ROOT)),
                "out_md": str(OUT_MD.relative_to(ROOT)),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
