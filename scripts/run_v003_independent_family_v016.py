#!/usr/bin/env python
"""V0.1.6 independent unseen-family / in-domain-boundary check for frozen v003.

Purpose
-------
Independently check the frozen ``via-coupon-kgeom-dc`` v003 surrogate (GPR
correction model) on geometry it has never seen, WITHOUT reusing the v015
out-of-domain ``r4_staggered`` point.  The main SQLite database and v003 model
artifacts are opened READ-ONLY; nothing is refitted, inserted or updated.

What this script found in the read-only DB / metadata census
------------------------------------------------------------
* v003 training (32 ids) = FIT 28 + VAL 4, families
  ``r1_rect, r2_rect, r2_staggered, r3_rect``.
* TEST (4), VERIFY (5) and VERIFY2 (5) are all ``r3_staggered``.
* ``r2_staggered, r2_rect, r3_rect`` are therefore NOT unseen families; the
  only family label inside the raw/feature boxes that never appears in any
  v003 training/validation/test/verify split is ``r1_staggered`` (n_rows=1).
* ``r1_staggered`` is a legal FemmViaCoupon family but physically degenerate:
  with n_rows=1 no row is shifted, so its hole layout equals ``r1_rect`` for
  the same (n_cols, pitch_x).  Its raw design key and its 8-D feature vector
  still differ (``staggered`` 0 -> 1), so the metadata box domain accepts it
  while the joint feature combination (staggered=1, n_rows=1) was never seen.
  The two r1_staggered points here use (n_cols, pitch_x) pairs that are absent
  from every DB L2 row, so their hole layouts are also new to the database.
* A third 8-via point (r2_rect, 2x4, pitch 1.4 x 1.2 mm) is an unseen
  within-family boundary combination used as a control to separate a general
  boundary/FEMM problem from the degenerate unseen family issue.

Classification criteria (fixed before the FEMM runs; see JSON)
--------------------------------------------------------------
* Domain: metadata 8-D feature box (outside_z <= 1.0) AND 12-param raw box.
* A point is ``IN_DOMAIN_PASS`` when in_domain=True, the real FEMM solve is
  verified (PASSED/converged, current + KCL residuals < 1e-5, mesh counts) and
  the relative K error <= 2.0% (about 1.83x the worst frozen v003 held-out
  relative error, 1.093% on VERIFY2).
* ``IN_DOMAIN_LARGE_DEVIATION`` = in_domain=True but relative error > 2.0%
  (an applicability-gate loophole: the surrogate would be used).
* Overall: FAILED if any FEMM/integrity/cleanup failure or any in-domain large
  deviation; VERIFIED_IN_DOMAIN_CHECK if all points pass in-domain;
  VERIFIED_OOD_REJECTED if all points are rejected OOD; MIXED if FEMM and
  integrity are clean with only a mixture of in-domain passes and OOD rejects.

Boundaries
----------
* Raw FEMM files go to ``D:\\Temp\\19863\\opencode\\femm_independent_family_tmp\\``
  (ASCII), are SHA-256/size listed, then deleted before the script ends.
* FEMM calls go through ``FemmSession`` (built-in cross-process file lock).
* Only ``artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json``
  and ``docs/research/independent_family_check_v016.md`` are written in-repo.
* L2 FEMM 2-D DC fixed-0 V via-electrode coupon only; NOT AC, NOT 3-D, NOT a
  manufacturing/hardware release (``NOT_RELEASED``).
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
from planarmag.experiments.models import load_predictor, predict_with_std  # noqa: E402
from planarmag.solvers.femm.adapter import (  # noqa: E402
    FemmSession,
    FemmViaCoupon,
    femm_environment,
    solve_via_coupon,
)

CHECK_ID = "independent_family_check_v016"
SCHEMA_VERSION = "1.0"
MODEL_ID = "via-coupon-kgeom-dc"
MODEL_VERSION = "v003"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / MODEL_VERSION
OUT_JSON = ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json"
OUT_MD = ROOT / "docs" / "research" / "independent_family_check_v016.md"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
RAW_DIR = Path(r"D:\Temp\19863\opencode\femm_independent_family_tmp")
RAW_DIR_PLACEHOLDER = "<TEMP>/femm_independent_family_tmp/"
MAX_JSON_BYTES = 150 * 1024
KCL_LIMIT = 1e-5
IN_DOMAIN_REL_TOL = 0.02  # 2.0% fixed before running FEMM (see acceptance_criteria)
TOLERANCE_RATIONALE = (
    "2.0% is about 1.83x the worst frozen v003 held-out relative error "
    "(VERIFY2 max 1.093%, VERIFY max 0.866%, TEST max 0.366%) and was fixed "
    "before the FEMM solves of this check were executed."
)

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

# Three unique physical designs (all inside the v003 metadata feature + raw boxes).
POINT_SPECS: list[dict[str, Any]] = [
    {
        "point_id": "P1",
        "role": "unseen_family_in_domain",
        "family": "r1_staggered",
        "coupon_id": "v016-r1c2-staggered-p1.4x1.2",
        "n_rows": 1,
        "n_cols": 2,
        "pattern": "staggered",
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.2,
        "rationale": (
            "r1_staggered is absent from v003 training/test/validation/VERIFY/VERIFY2 "
            "families; (n_cols=2, pitch_x=1.4) is also absent from every DB r1 layout. "
            "n_rows=1 makes staggering a geometric no-op (row 0 is even) while the feature "
            "'staggered' is 1, probing the unobserved joint combination (staggered=1, n_rows=1)."
        ),
    },
    {
        "point_id": "P2",
        "role": "unseen_family_in_domain",
        "family": "r1_staggered",
        "coupon_id": "v016-r1c4-staggered-p1.3x1.1",
        "n_rows": 1,
        "n_cols": 4,
        "pattern": "staggered",
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.1,
        "rationale": (
            "Second r1_staggered point with different n_cols and non-grid pitches inside the "
            "raw bounds (px 1.3 in [1.0,1.4], py 1.1 in [1.0,1.2]); (n_cols=4, pitch_x=1.3) "
            "is absent from all DB r1 layouts, so the 4-via hole layout is also new."
        ),
    },
    {
        "point_id": "P3",
        "role": "within_family_unseen_combination_control",
        "family": "r2_rect",
        "coupon_id": "v016-r2c4-rect-p1.4x1.2",
        "n_rows": 2,
        "n_cols": 4,
        "pattern": "rect",
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.2,
        "rationale": (
            "8-via control: family r2_rect is in v003 training, but the specific combination "
            "(n_rows=2, n_cols=4, rect, px=1.4, py=1.2) is absent from every split and every "
            "DB L2 row. It tests a non-degenerate within-family boundary combination to "
            "separate a general boundary/FEMM problem from the unseen r1_staggered family."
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
    web = min(px, py) - dia
    layout = coupon.layout_mm()
    checks = {
        "pattern_is_rect_or_staggered": coupon.pattern in ("rect", "staggered"),
        "finished_diameter_lt_both_pitches": bool(dia < px and dia < py),
        "hole_to_hole_web_mm": round(web * 1e3, 6),
        "hole_to_hole_web_ge_0p20mm": bool(web >= 0.20e-3),
        "array_span_y_mm": round(span_y * 1e3, 6),
        "array_plus_hole_plus_margin_fits_pad_width": bool(span_y + dia + 0.2e-3 <= coupon.pad_width_m),
        "inlet_long_enough": bool(coupon.inlet_length_m > dia / 2 + 0.2e-3),
        "edge_margin_large_enough": bool(coupon.edge_margin_m > dia / 2 + 0.1e-3),
        "hole_count_equals_n_rows_x_n_cols": len(layout["holes"]) == coupon.n_rows * coupon.n_cols,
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
            {"row": int(h["row"]), "col": int(h["col"]), "x_mm": round(float(h["x_mm"]), 9), "y_mm": round(float(h["y_mm"]), 9)}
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
    """Read L2 rows, all-sample design keys and v003 status from DB read-only."""
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        raw_rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.target_value, s.split, s.group_id, s.tier, s.solver, s.target_name, "
            "r.status AS run_status FROM samples s JOIN runs r ON r.run_id = s.run_id "
            "WHERE s.target_name = 'geometry_factor_total' AND s.tier = 'L2_FEMM_2D' "
            "AND s.solver = 'FEMM_CURRENT_FLOW' AND r.status = 'PASSED' "
            "ORDER BY s.split, s.group_id, s.sample_id"
        ).fetchall()
        all_rows = con.execute(
            "SELECT sample_id, tier, solver, target_name, split, group_id, params_json FROM samples ORDER BY sample_id"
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


def build_family_census(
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
    training_groups_meta = list(meta.get("training_groups") or [])
    test_groups_meta = list(meta.get("test_groups") or [])
    verify_groups = sorted({r["group_id"] for r in l2_rows if r["split"] == "VERIFY"})
    verify2_groups = sorted({r["group_id"] for r in l2_rows if r["split"] == "VERIFY2"})
    val_groups = sorted({r["group_id"] for r in l2_rows if r["split"] == "VAL"})
    families_in_v003_eval_or_train = sorted(
        set(families_by_split.get("FIT", []))
        | set(families_by_split.get("VAL", []))
        | set(families_by_split.get("TEST", []))
        | set(families_by_split.get("VERIFY", []))
        | set(families_by_split.get("VERIFY2", []))
    )
    raw_box = meta.get("raw_param_domain") or {}
    rows_lo = int(raw_box.get("n_rows", {}).get("min", 0))
    rows_hi = int(raw_box.get("n_rows", {}).get("max", -1))
    possible_in_box_families = [
        f"r{n}_{p}" for n in range(rows_lo, rows_hi + 1) for p in ("rect", "staggered")
    ]
    seen_families = set(families_in_v003_eval_or_train)
    unseen_in_box_families = sorted(f for f in possible_in_box_families if f not in seen_families)

    candidate_families_checked: dict[str, Any] = {}
    for name in ("r2_staggered", "r2_rect", "r3_rect", "r3_staggered", "r1_rect", "r1_staggered"):
        candidate_families_checked[name] = {
            "in_training_groups": name in training_groups_meta,
            "in_test_groups": name in test_groups_meta,
            "in_verify_groups": name in verify_groups,
            "in_verify2_groups": name in verify2_groups,
            "in_any_v003_train_or_eval_split": name in seen_families,
            "eligible_as_unseen_in_domain_family": name in unseen_in_box_families,
        }
    layout_split = "LAYOUT_SCAN"
    layout_rows = [r for r in l2_rows if r["split"] == layout_split]
    layout_pads = sorted({r["params"].get("pad_width_mm") for r in layout_rows})
    layout_rows_n = sorted({r["params"].get("n_rows") for r in layout_rows})

    v003_status = next((m.get("status") for m in model_table if m.get("version") == MODEL_VERSION), None)
    return {
        "l2_femm_rows_total": len(l2_rows),
        "by_split": dict(sorted(by_split.items())),
        "by_split_groups": {k: dict(sorted(v.items())) for k, v in sorted(by_split_groups.items())},
        "families_by_split": dict(sorted(families_by_split.items())),
        "families_in_any_v003_train_or_eval_split": families_in_v003_eval_or_train,
        "training_groups_metadata": training_groups_meta,
        "test_groups_metadata": test_groups_meta,
        "validation_groups_from_db": val_groups,
        "verify_groups_from_db": verify_groups,
        "verify2_groups_from_db": verify2_groups,
        "training_sample_ids_count": len(train_ids),
        "training_ids_equal_FIT_plus_VAL": bool(set(train_ids) == set(fit_ids) | set(val_ids) and len(train_ids) == len(fit_ids) + len(val_ids)),
        "test_sample_ids_count": len(test_ids),
        "possible_families_inside_raw_n_rows_box": possible_in_box_families,
        "unseen_families_inside_raw_n_rows_box": unseen_in_box_families,
        "candidate_families_checked": candidate_families_checked,
        "layout_scan_note": (
            f"{layout_split}: {len(layout_rows)} rows, families {families_by_split.get(layout_split, [])}, "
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
    """Pure overall classification returning (status, subtype)."""
    if not integrity_ok or not cleanup_ok:
        return "FAILED", "INTEGRITY_OR_CLEANUP_FAILURE"
    if any(v == "FEMM_FAILED" for v in verdicts):
        return "FAILED", "FEMM_FAILED"
    if any(v == "IN_DOMAIN_LARGE_DEVIATION" for v in verdicts):
        return "FAILED", "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE"
    if verdicts and all(v == "IN_DOMAIN_PASS" for v in verdicts):
        return "VERIFIED_IN_DOMAIN_CHECK", "ALL_IN_DOMAIN_POINTS_WITHIN_TOLERANCE"
    if verdicts and all(v == "OOD_REJECTED" for v in verdicts):
        return "VERIFIED_OOD_REJECTED", "ALL_POINTS_OOD_REJECTED_WITH_FALLBACK"
    return "MIXED", "MIXED_IN_DOMAIN_PASS_AND_OOD_REJECTED"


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
    rel_error = (abs_error / abs(k_target)) if (k_target not in (None, 0) and abs_error is not None) else None
    signed_z = (signed_error / k_std) if (signed_error is not None and k_std > 0) else None
    within_tol = bool(rel_error is not None and rel_error <= IN_DOMAIN_REL_TOL)
    verdict = point_verdict(in_domain, femm_verified, rel_error)
    would_be_used = bool(in_domain)  # frozen decision: in-domain -> surrogate; OOD -> fallback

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
            "abs_z_score_vs_gpr_std": (abs(signed_z) if signed_z is not None else None),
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


def build_rect_twin_observation(
    spec: dict[str, Any],
    params: dict[str, Any],
    *,
    feature_names: list[str],
    model: Any,
    meta: dict[str, Any],
    X_train: np.ndarray,
    train_params: list[dict[str, Any]],
    raw_domain: dict[str, Any],
    raw_tol: float,
    all_samples: list[dict[str, Any]],
) -> dict[str, Any]:
    """Model-only observation for the physically equivalent r1_rect twin."""
    twin_params = dict(params)
    twin_params["pattern"] = "rect"
    fv = [float(x) for x in feature_vector(twin_params, feature_names)]
    Xq = np.array([fv], dtype=float)
    ad = meta.get("applicability_domain") or {}
    domain = evaluate_domain(
        X_train,
        feature_names,
        Xq,
        train_params=train_params,
        query_params=[twin_params],
        raw_param_domain=raw_domain,
        outside_z_limit=float(ad.get("outside_z_limit", 1.0)),
        raw_param_abs_tol=raw_tol,
    )
    mean, std = predict_with_std(model, Xq)
    k_pred = float(np.asarray(mean, dtype=float)[0])
    k_std = float(np.asarray(std, dtype=float)[0])
    twin_hash = physical_design_hash(twin_params)
    twin_layout = layout_for_params(twin_params)
    staggered_layout = layout_for_params(params)
    twin_matches = [r["sample_id"] for r in all_samples if _sample_hash_or_none(r["params"]) == twin_hash]
    return {
        "note": (
            "Model-only rect twin: same n_rows=1, n_cols, pitch_x, pitch_y and material inputs "
            "with pattern='rect'. For n_rows=1 FemmViaCoupon.positions_m applies no stagger "
            "shift, so the FEMM hole layout is identical to the staggered query; only the "
            "8-D feature 'staggered' changes 1 -> 0. No separate FEMM solve is needed."
        ),
        "params": twin_params,
        "physical_design_hash": twin_hash,
        "db_physical_design_matches": twin_matches,
        "hole_layout_identical_to_staggered_query": layout_signature(twin_layout) == layout_signature(staggered_layout),
        "in_domain": bool(domain["in_domain"][0]),
        "k_geom_pred": k_pred,
        "k_geom_std": k_std,
        "delta_k_pred_staggered_minus_rect": float(params_k_pred(params, feature_names, model) - k_pred),
    }


def params_k_pred(params: dict[str, Any], feature_names: list[str], model: Any) -> float:
    fv = [float(x) for x in feature_vector(params, feature_names)]
    mean, _ = predict_with_std(model, np.array([fv], dtype=float))
    return float(np.asarray(mean, dtype=float)[0])


def _sample_hash_or_none(sample_params: dict[str, Any]) -> str | None:
    required = ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")
    if not all(k in sample_params for k in required):
        return None
    try:
        return physical_design_hash(sample_params)
    except Exception:
        return None


def build_markdown(payload: dict[str, Any]) -> str:
    census = payload["db_readonly_census"]
    fs = payload["family_selection"]
    crit = payload["acceptance_criteria"]
    designs = payload["designs"]
    clean = payload["raw_cleanup"]
    integrity = payload["integrity"]
    summary = payload["cross_point_summary"]
    lines = [
        "# V0.1.6 独立未见几何族 / 域边界检查（冻结 v003 代理 + 真实 FEMM 对照）",
        "",
        f"- 检查 ID：`{payload['check_id']}`；状态：**{payload['status']}**（子类 `{payload['status_subtype']}`）；硬件状态：`{payload['hardware_status']}`",
        f"- 运行时间（UTC）：{payload['created_at_utc']}",
        f"- 模型：`{MODEL_ID}` `{MODEL_VERSION}`（{designs[0]['v003_evaluation']['model_type']}，只读加载，refit=false，模型文件哈希前后一致：{integrity['model_files_unchanged']}；主 DB 只读且哈希前后一致：{integrity['db_unchanged']}）",
        f"- 模型 SHA-256：`{integrity['model_files']['model.joblib']['sha256_before']}`；metadata SHA-256：`{integrity['model_files']['metadata.json']['sha256_before']}`",
        f"- 数据 Hash（metadata）：`{designs[0]['v003_evaluation']['data_hash']}`；v003 状态未改动（DB 只读记录：`{census['v003_models_table_readonly_status']}`，本检查不重训/不升降级模型）",
        "",
        "## 1. 结论摘要",
        "",
        f"- **总体判定：`{payload['status']}` / `{payload['status_subtype']}`**。",
    ]
    for reason in payload["status_reasons"]:
        lines.append(f"- {reason}")
    lines += [
        f"- 判据（FEMM 求解前固定）：{crit['in_domain_rule']}；域内点相对误差容限 **{crit['in_domain_relative_error_tolerance']*100:.1f}%**（{crit['tolerance_rationale']}）。",
        "- 点级判定：" + "；".join(f"{d['point_id']} `{d['family']}` = **{d['v003_evaluation']['point_verdict']}**" for d in designs) + "。",
        "",
        "## 2. 数据库只读盘点：为什么选 `r1_staggered`（以及 `r2_staggered/r2_rect/r3_rect` 不可用）",
        "",
        f"- 主 DB `{census['db_path_relative']}` 以 `{census['opened_mode']}` 只读打开；SHA-256 前后一致 `{census['unchanged']}`。",
        f"- L2 FEMM 行共 **{census['l2_femm_rows_total']}** 条：按 split 计数 `{census['by_split']}`。",
        f"- v003 训练 id 数 = **{census['training_sample_ids_count']}**（等于 FIT+VAL：{census['training_ids_equal_FIT_plus_VAL']}）；训练族 `{census['training_groups_metadata']}`（DB FIT/VAL 实际族 `{census['families_by_split'].get('FIT')}` / `{census['families_by_split'].get('VAL')}`）；TEST 族 `{census['test_groups_metadata']}`；VERIFY 族 `{census['verify_groups_from_db']}`；VERIFY2 族 `{census['verify2_groups_from_db']}`。",
        f"- 因此 `r2_staggered`、`r2_rect`、`r3_rect` **已出现在 v003 训练族中**，`r3_staggered` 是留出 TEST/VERIFY/VERIFY2 族，均不能冒充“未见族”。所有 v003 训练/验证/测试族并集：`{census['families_in_any_v003_train_or_eval_split']}`。",
        f"- 只读枚举 raw 盒内 `n_rows ∈ [{crit['raw_box_n_rows'][0]:g}, {crit['raw_box_n_rows'][1]:g}]` × pattern ∈ {{rect, staggered}} 的 6 个族标签，未出现在 v003 任何训练/验证/测试 split 的只有：**`{census['unseen_families_inside_raw_n_rows_box']}`**。",
        f"- {census['layout_scan_note']}",
        "",
        f"- 选族：**`{fs['chosen_family']}`**（不伪造：这是训练/验证/测试族标签意义上唯一域内未见族）。退化性说明：{fs['degeneracy_note']}",
        f"- 新几何组合：{fs['new_layout_rationale']}",
        f"- 对照点说明：{fs['within_family_unseen_combination_control']}",
        "",
        "## 3. 设计、唯一性与几何合法性",
        "",
        "| 点 | 角色 | 族 | n_rows × n_cols / pattern (N) | pitch_x × pitch_y (mm) | 固定参数 | 物理设计哈希 | DB 同物理/同孔位匹配 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        p = d["params"]
        u = d["uniqueness"]
        lines.append(
            f"| {d['point_id']} | {d['role']} | `{d['family']}` | {p['n_rows']} × {p['n_cols']} / `{p['pattern']}` ({p['n_vias']} 孔) | "
            f"{p['pitch_x_mm']} × {p['pitch_y_mm']} | d={p['finished_diameter_mm']} mm, plating={p['plating_um']} µm, barrel={p['barrel_length_mm']} mm, "
            f"inlet={p['inlet_length_mm']}, pad={p['pad_width_mm']}, edge={p['edge_margin_mm']} mm, Cu={p['copper_thickness_um']} µm, T={p['temp_c']} °C | "
            f"`{d['physical_design_hash']}` | 物理 {u['db_physical_design_matches']} / 孔位 {u['db_geometry_layout_matches']} |"
        )
    lines += [
        "",
        "几何合法性与布局：",
        "",
        "| 点 | 几何校验全部通过 | Lx × Wy (mm) | 孔数 | 孔间铜桥 (mm) | y 跨度 (mm) | 位置布局 | 三点互不重复 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        g = d["geometry_validation"]
        c = g["checks"]
        lay = g["layout"]
        lines.append(
            f"| {d['point_id']} | {g['all_geometry_checks_pass']} | {lay['length_x_mm']:.3f} × {lay['width_y_mm']:.3f} | {lay['n_holes']} | "
            f"{c['hole_to_hole_web_mm']} | {c['array_span_y_mm']} | {d['params']['pattern']}, holes={[(round(h['x_mm'],3), round(h['y_mm'],3)) for h in lay['holes']]} | "
            f"{d['uniqueness']['unique_among_v016_points']} |"
        )
    lines += [
        "",
        f"- 唯一性汇总：{payload['uniqueness_summary']['note']}",
        "",
        "## 4. 真实 FEMM 目标（L2 2-D DC current-flow，1 A，默认 mesh 0.15 mm / arc 12°）",
        "",
        "| 点 | 求解状态 | K_geom,total | K_geom,sheet | sharing_factor | p_sheet (W) | R_total_eff (Ω) | R_total_ideal (Ω) | I_in (A) | ΣI_via (A) | 电流残差 | KCL 残差 | nodes / elements | 耗时 (s) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        ft = d["femm"]
        if ft.get("status") != "VERIFIED_LIVE_DC":
            lines.append(f"| {d['point_id']} | {ft.get('status')} ({ft.get('solver_status')}) | — | — | — | — | — | — | — | — | — | — | — | {ft.get('elapsed_s', 0):.3f} |")
            continue
        m = ft["metrics"]
        mesh = ft["mesh"]
        lines.append(
            f"| {d['point_id']} | `{ft['solver_status']}` / converged={ft['converged']} → `{ft['status']}` | **{m['geometry_factor_total']:.9f}** | {m['geometry_factor_sheet']:.9f} | "
            f"{m['sharing_factor']:.9f} | {m['p_sheet_w']:.9e} | {m['r_total_eff_ohm']:.9e} | {m['r_total_ideal_ohm']:.9e} | {m['i_in_a']:.9f} | {m['sum_via_current_a']:.9f} | "
            f"{m['i_in_residual_rel']:.3e} | {m['kcl_via_residual_rel']:.3e} | {mesh['reported_nodes']} / {mesh['reported_elements']} | {ft['elapsed_s']:.3f} |"
        )
    lines += [
        "",
        "详细 FEMM 指标（每点 via 电流、桶阻、电流极值）：",
        "",
    ]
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
        "## 5. v003 冻结模型评估（只读、未 refit）",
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
        "| 点 | K_pred | std | would_be_used | 预测性质 | K_target (FEMM) | abs err | signed err | rel err (%) | z=(pred-target)/std | ≤2% 容限 | 点级判定 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        hp = d["v003_evaluation"]["hard_prediction"]
        if hp["k_geom_target_femm"] is None:
            lines.append(f"| {d['point_id']} | {hp['k_geom_pred']:.9f} | {hp['k_geom_std']:.9f} | {hp['would_be_used']} | {hp['prediction_status']} | — | — | — | — | — | {hp['within_2pct_tolerance']} | `{d['v003_evaluation']['point_verdict']}` |")
            continue
        signed_z = hp["signed_z_score_vs_gpr_std"]
        lines.append(
            f"| {d['point_id']} | **{hp['k_geom_pred']:.9f}** | {hp['k_geom_std']:.9f} | **{hp['would_be_used']}** | `{hp['prediction_status']}` | **{hp['k_geom_target_femm']:.9f}** | {hp['abs_error']:.9f} | {hp['signed_error']:+.9f} | "
            f"**{hp['rel_error_pct']:.4f}%** | {signed_z:+.3f} | {hp['within_2pct_tolerance']} | `{d['v003_evaluation']['point_verdict']}` |"
        )
    lines += [
        "",
        f"- 判据：{crit['in_domain_rule']}；容限 {crit['in_domain_relative_error_tolerance']*100:.1f}%：{crit['tolerance_rationale']}",
        f"- 点级规则：{crit['point_rules']}",
        f"- 总体规则：{crit['overall_rules']}",
        "",
        "r1_staggered 点的物理等价 r1_rect 孪生观测（仅模型预测观测，不是 FEMM 目标）：",
        "",
    ]
    for d in designs:
        twin = d["v003_evaluation"].get("rect_twin_observation")
        if not twin:
            continue
        hp = d["v003_evaluation"]["hard_prediction"]
        lines.append(
            f"- {d['point_id']}：staggered K_pred={hp['k_geom_pred']:.9f} (std={hp['k_geom_std']:.9f}) vs rect 孪生 K_pred={twin['k_geom_pred']:.9f} (std={twin['k_geom_std']:.9f})，"
            f"ΔK_pred={twin['delta_k_pred_staggered_minus_rect']:+.9f}；孪生 in_domain={twin['in_domain']}，孔位与 staggered 查询完全相同={twin['hole_layout_identical_to_staggered_query']}，DB 同物理设计匹配={twin['db_physical_design_matches']}。"
        )
    lines += [
        "",
        "## 6. 模型/DB 完整性与未改动声明",
        "",
        f"- 冻结模型文件哈希前后一致：`{integrity['model_files_unchanged']}`；`model.joblib` `{integrity['model_files']['model.joblib']['sha256_before']}`；`metadata.json` `{integrity['model_files']['metadata.json']['sha256_before']}`。",
        f"- 主 SQLite DB 只读、SHA-256 前后一致：`{integrity['db_unchanged']}`（`{census['sha256_before']}`）；未插入/更新任何行，未写入训练目录。",
        f"- v003 未重训、未修改、未改变模型状态（仍为 DB 中只读记录的 `{integrity['v003_model_status_in_db_readonly']}`；本检查不调用任何模型晋级/回滚）。",
        f"- 跨点汇总：{json.dumps(summary['summary_table'], ensure_ascii=False)}；最大域内相对误差={summary['max_in_domain_rel_error_pct']:.4f}%，最小域内相对误差={summary['min_in_domain_rel_error_pct']:.4f}%。",
        "",
        "## 7. 临时 raw 文件清理清单",
        "",
        f"- `{clean['raw_dir']}`：{clean['total_files']} 个文件，共 **{clean['total_bytes']}** bytes；已删除={clean['deleted']}（{clean['deleted_at_utc']}）。",
        f"- 按点：{clean['by_point']}",
        "",
        "| 相对路径 | 大小 (bytes) | SHA-256 |",
        "|---|---|---|",
    ]
    for f in clean["files"]:
        lines.append(f"| `{f['path']}` | {f['size_bytes']} | `{f['sha256']}` |")
    lines += [
        "",
        "## 8. 限制与未验证项",
        "",
    ]
    for lim in payload["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    created_at = now_utc()
    pre_model_hashes = {
        "model.joblib": sha256_file(MODEL_DIR / "model.joblib"),
        "metadata.json": sha256_file(MODEL_DIR / "metadata.json"),
    }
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
    census = build_family_census(db_rows, meta, db_read["models_table"])
    by_id = {r["sample_id"]: r for r in db_rows}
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

    # Build coupons/params and check geometry + uniqueness before any FEMM run.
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
    all_l2_hashes = {}
    all_l2_layout_sigs = {}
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
    for b in built:
        p = b["params"]
        fam = family_id(p)
        if fam != b["spec"]["family"]:
            raise RuntimeError(f"family mismatch for {b['spec']['point_id']}: {fam} != {b['spec']['family']}")
        b["uniqueness"] = {
            "db_physical_design_matches": sorted(all_l2_hashes.get(b["design_hash"], [])),
            "db_geometry_layout_matches": sorted(all_l2_layout_sigs.get(b["layout_sig"], [])),
            "unique_physical_design_vs_db": not all_l2_hashes.get(b["design_hash"]),
            "unique_hole_layout_vs_db": not all_l2_layout_sigs.get(b["layout_sig"]),
            "unique_among_v016_points": True,  # verified below
            "family_in_training_groups": fam in (meta.get("training_groups") or []),
            "family_in_test_groups": fam in (meta.get("test_groups") or []),
            "family_in_any_v003_train_or_eval_split": fam in census["families_in_any_v003_train_or_eval_split"],
        }
    if len({b["design_hash"] for b in built}) != len(built) or len({b["layout_sig"] for b in built}) != len(built):
        for b in built:
            b["uniqueness"]["unique_among_v016_points"] = False
        raise RuntimeError("v016 point designs are not mutually unique")
    uniqueness_summary = {
        "all_points_unique_physical_hash_vs_db": all(b["uniqueness"]["unique_physical_design_vs_db"] for b in built),
        "all_points_unique_hole_layout_vs_db": all(b["uniqueness"]["unique_hole_layout_vs_db"] for b in built),
        "all_points_mutually_unique": True,
        "note": (
            "Each point was checked against all PASSED L2 FEMM rows in the main DB by (a) canonical "
            "physical_design_hash over RAW_DOMAIN_PARAMS + pattern and (b) hole-layout signature "
            "(Lx, Wy, depth, hole x/y coordinates, pattern-label free). All three points are unique "
            "on both checks and mutually distinct."
        ),
    }

    # Real FEMM solves in one FemmSession (built-in cross-process lock), then cleanup.
    env = femm_environment()
    femm_results: dict[str, dict[str, Any]] = {}
    if RAW_DIR.exists() and any(RAW_DIR.iterdir()):
        raise FileExistsError(f"refusing to run: raw temp dir already exists and is not empty: {RAW_DIR}")
    try:
        with FemmSession() as session:  # built-in cross-process FEMM lock
            for b in built:
                pid = b["spec"]["point_id"]
                femm_results[pid] = run_femm_point(b["coupon"], RAW_DIR, session, env)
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
        if spec["pattern"] == "staggered" and spec["n_rows"] == 1:
            ev["rect_twin_observation"] = build_rect_twin_observation(
                spec,
                p,
                feature_names=feature_names,
                model=model,
                meta=meta,
                X_train=X_train,
                train_params=train_params,
                raw_domain=raw_domain,
                raw_tol=raw_tol,
                all_samples=all_samples,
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
    db_stat_after = DB_PATH.stat()
    db_hash_after = sha256_file(DB_PATH)
    model_files_unchanged = bool(pre_model_hashes == post_model_hashes)
    db_unchanged = bool(
        db_hash_before == db_hash_after
        and db_stat_before.st_size == db_stat_after.st_size
        and db_stat_before.st_mtime_ns == db_stat_after.st_mtime_ns
    )

    verdicts = [d["v003_evaluation"]["point_verdict"] for d in designs_out]
    integrity_ok = bool(model_files_unchanged and db_unchanged and bounds_match)
    cleanup_ok = bool(raw_cleanup["deleted"] and not RAW_DIR.exists())
    status, status_subtype = overall_status(verdicts, integrity_ok=integrity_ok, cleanup_ok=cleanup_ok)

    in_domain_large = [
        d for d in designs_out if d["v003_evaluation"]["point_verdict"] == "IN_DOMAIN_LARGE_DEVIATION"
    ]
    status_reasons: list[str] = []
    if in_domain_large:
        for d in in_domain_large:
            hp = d["v003_evaluation"]["hard_prediction"]
            status_reasons.append(
                f"{d['point_id']}（未见族 `{d['family']}`，{d['params']['n_rows']}×{d['params']['n_cols']} `{d['params']['pattern']}`，pitch {d['params']['pitch_x_mm']}×{d['params']['pitch_y_mm']} mm）"
                f"被特征域与原始参数域同时判为 in_domain=True（outside_z=0，outside=[]），冻结 v003 会给出 would_be_used=True 的硬预测 "
                f"K_pred={hp['k_geom_pred']:.6f}±{hp['k_geom_std']:.6f}，但真实 FEMM 目标 K_femm={hp['k_geom_target_femm']:.6f}，"
                f"相对误差 {hp['rel_error_pct']:.4f}% > {IN_DOMAIN_REL_TOL*100:.1f}% 容限 → 域内大偏差 / 门禁漏洞。"
            )
    passing = [d for d in designs_out if d["v003_evaluation"]["point_verdict"] == "IN_DOMAIN_PASS"]
    if passing:
        for d in passing:
            hp = d["v003_evaluation"]["hard_prediction"]
            status_reasons.append(
                f"{d['point_id']}（对照：族 `{d['family']}` 在训练集中但具体组合 2×4 rect pitch 1.4×1.2 mm / 8 孔未出现）"
                f"in_domain=True，K_pred={hp['k_geom_pred']:.6f}±{hp['k_geom_std']:.6f} vs K_femm={hp['k_geom_target_femm']:.6f}，"
                f"相对误差 {hp['rel_error_pct']:.4f}% ≤ {IN_DOMAIN_REL_TOL*100:.1f}%，通过容限（IN_DOMAIN_PASS）。"
            )
    status_reasons.append(
        "所有真实 FEMM L2 DC 求解均需通过 KCL/电流平衡检查；本次实际结果："
        + "；".join(
            f"{d['point_id']} `{d['femm'].get('status')}` (i_in_res={d['femm'].get('metrics', {}).get('i_in_residual_rel', 'n/a')}, kcl_res={d['femm'].get('metrics', {}).get('kcl_via_residual_rel', 'n/a')})"
            for d in designs_out
        )
        + "。"
    )
    status_reasons.append(
        f"原始临时文件已按 SHA-256/大小清单删除（{raw_cleanup['total_files']} 个文件，{raw_cleanup['total_bytes']} bytes）；"
        f"v003 模型文件哈希前后一致={model_files_unchanged}，主 DB SHA-256 前后一致={db_unchanged}，未 refit、未写主 DB、未改训练目录。"
    )

    in_domain_points = [d for d in designs_out if d["v003_evaluation"]["in_domain"] and d["v003_evaluation"]["hard_prediction"]["rel_error"] is not None]
    summary_table = {}
    for d in designs_out:
        hp = d["v003_evaluation"]["hard_prediction"]
        summary_table[d["point_id"]] = {
            "family": d["family"],
            "in_domain": d["v003_evaluation"]["in_domain"],
            "verdict": d["v003_evaluation"]["point_verdict"],
            "k_target": hp["k_geom_target_femm"],
            "k_pred": hp["k_geom_pred"],
            "k_std": hp["k_geom_std"],
            "rel_error_pct": hp["rel_error_pct"],
        }
    cross_point_summary = {
        "summary_table": summary_table,
        "n_points": len(designs_out),
        "n_femm_verified": sum(1 for d in designs_out if d["femm"].get("status") == "VERIFIED_LIVE_DC"),
        "n_in_domain": sum(1 for d in designs_out if d["v003_evaluation"]["in_domain"]),
        "n_in_domain_pass": len(passing),
        "n_in_domain_large_deviation": len(in_domain_large),
        "max_in_domain_rel_error_pct": max(d["v003_evaluation"]["hard_prediction"]["rel_error_pct"] for d in in_domain_points) if in_domain_points else None,
        "min_in_domain_rel_error_pct": min(d["v003_evaluation"]["hard_prediction"]["rel_error_pct"] for d in in_domain_points) if in_domain_points else None,
        "tolerance_pct": IN_DOMAIN_REL_TOL * 100.0,
        "domain_gate_failure": bool(in_domain_large),
        "gate_loophole_points": [d["point_id"] for d in in_domain_large],
        "control_passed_points": [d["point_id"] for d in passing],
        "in_domain_check_passed": bool(len(passing) == len(designs_out) and not in_domain_large),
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
            "VERIFIED_IN_DOMAIN_CHECK if all points IN_DOMAIN_PASS; VERIFIED_OOD_REJECTED if all points OOD_REJECTED; "
            "MIXED if FEMM/integrity/cleanup are OK and points are a mixture of IN_DOMAIN_PASS and OOD_REJECTED only"
        ),
    }

    limitations = [
        (
            "Only one unseen (n_rows, pattern) family label exists inside v003's raw/feature boxes: r1_staggered "
            "(n_rows=1, pattern=staggered). r2_staggered, r2_rect and r3_rect are already in v003 training_groups, "
            "and r3_staggered is the held-out TEST/VERIFY/VERIFY2 family, so none of them can honestly be called unseen; "
            "LAYOUT_SCAN rows use pad_width=6.5 mm and n_rows=4/5, outside the v003 raw domain."
        ),
        (
            "r1_staggered is physically degenerate: with n_rows=1 only row 0 exists and FemmViaCoupon.positions_m applies "
            "no stagger shift, so its hole positions equal r1_rect for the same (n_cols, pitch_x). The chosen r1_staggered "
            "points use (n_cols, pitch_x) pairs absent from all DB L2 rows, so their hole layouts are new, but the result is "
            "specifically about the unobserved joint feature combination (staggered=1, n_rows=1) accepted by marginal boxes; "
            "it is not a non-degenerate staggered-array check. The P3 8-via r2_rect point is an unseen within-family "
            "combination control, not an unseen family."
        ),
        (
            "Only 3 designs (2 r1_staggered + 1 control) were solved; this is not an exhaustive sweep of the raw/feature "
            "box. OOD behavior on n_rows>3 (r4_staggered) is covered separately by ood_family_check_v015.json; raw-only "
            "OOD axes (plating, barrel length, copper thickness, diameter, inlet, pad, edge margin, temperature >/< "
            "training values) were not re-tested here."
        ),
        (
            "L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only; no AC "
            "skin/proximity/eddy-current, 3-D, thermal or insulation physics; single default mesh (0.15 mm block mesh, "
            "12 deg arc) per point, no multi-level mesh-convergence study for these new points; KCL/current balance pass "
            "does not prove numerical mesh convergence."
        ),
        (
            "Rect-twin K_pred values for r1_staggered points are read-only model observations (identical FEMM hole layout), "
            "not separate FEMM targets; they only quantify the staggered feature uplift. No model refit, no model status "
            "change (v003 remains RELEASED_RESEARCH as read-only DB record), no main DB write, no training-data change."
        ),
        (
            "The 2.0% in-domain tolerance is a pre-registered engineering criterion grounded in frozen v003 held-out "
            "errors, not a manufacturer specification; it does not release hardware."
        ),
        (
            "Research evidence only; all physical designs remain NOT_RELEASED (not fabrication-ready, not insulation- "
            "or thermally qualified, not safe to energize)."
        ),
    ]

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "check_id": CHECK_ID,
        "kind": "independent_unseen_in_domain_family_boundary_check_with_real_femm_targets",
        "created_at_utc": created_at,
        "status": status,
        "status_subtype": status_subtype,
        "status_reasons": status_reasons,
        "hardware_status": "NOT_RELEASED",
        "scope": (
            "Independent read-only check of frozen via-coupon-kgeom-dc v003 on an unseen in-domain family "
            "(r1_staggered, 2 new hole-layout points) plus an 8-via within-family unseen-combination control "
            "(r2_rect 2x4 1.4x1.2 mm), with 3 real L2 FEMM 2-D DC targets; no refit, no main DB write, no training change."
        ),
        "acceptance_criteria": acceptance_criteria,
        "db_readonly_census": {
            "db_path_relative": "databases/simulation_factory.sqlite",
            "opened_mode": "ro&immutable=1 (PRAGMA query_only=ON)",
            "sha256_before": db_hash_before,
            "sha256_after": db_hash_after,
            "size_bytes_before": int(db_stat_before.st_size),
            "size_bytes_after": int(db_stat_after.st_size),
            "mtime_ns_before": int(db_stat_before.st_mtime_ns),
            "mtime_ns_after": int(db_stat_after.st_mtime_ns),
            "unchanged": db_unchanged,
            **census,
        },
        "family_selection": {
            "chosen_family": "r1_staggered",
            "why_unseen": (
                "Absent from v003 training_groups, test_groups, VAL, VERIFY and VERIFY2; it is the only family "
                "label among the 6 possible (n_rows in [1,3] x {rect, staggered}) inside the raw box that never "
                "appears in any v003 train/eval split."
            ),
            "rejected_example_families": (
                "r2_staggered, r2_rect, r3_rect are present in v003 training_groups (and DB FIT/VAL rows); "
                "r3_staggered is the held-out TEST/VERIFY/VERIFY2 family; r1_rect is in training."
            ),
            "degeneracy_note": (
                "n_rows=1 means only row 0 exists; FemmViaCoupon.positions_m shifts odd rows only, so pattern="
                "'staggered' produces exactly the same hole coordinates as 'rect' for the same (n_cols, pitch_x). "
                "The raw design key and feature 'staggered' still differ, so the metadata domain admits the "
                "unobserved joint combination (staggered=1, n_rows=1) via marginal per-feature boxes."
            ),
            "new_layout_rationale": (
                "DB r1 layouts use (n_cols, pitch_x) pairs (2,1.0), (2,1.2), (3,1.0), (3,1.2), (3,1.4), (4,1.0), "
                "(4,1.2); the chosen r1_staggered points use (2,1.4) and (4,1.3) with no physical-hash or "
                "hole-layout match in any DB L2 row."
            ),
            "within_family_unseen_combination_control": (
                "P3 r2_rect 2x4 rect pitch 1.4x1.2 mm (8 vias): family r2_rect is in training, but this exact "
                "(n_rows, n_cols, pattern, pitch_x, pitch_y) combination is absent from every split/DB row; "
                "it is a non-degenerate boundary control at raw max pitch_x/pitch_y and n_cols."
            ),
        },
        "designs": designs_out,
        "uniqueness_summary": uniqueness_summary,
        "raw_cleanup": raw_cleanup,
        "integrity": {
            "model_files": {
                name: {
                    "sha256_before": pre_model_hashes[name],
                    "sha256_after": post_model_hashes[name],
                    "unchanged": pre_model_hashes[name] == post_model_hashes[name],
                }
                for name in pre_model_hashes
            },
            "model_files_unchanged": model_files_unchanged,
            "db_unchanged": db_unchanged,
            "v003_model_status_in_db_readonly": census["v003_models_table_readonly_status"],
            "model_status_changed": False,
            "model_retrained_or_refit": False,
            "main_db_written": False,
            "training_data_changed": False,
            "metadata_bounds_match_training": bounds_match,
            "v003_evaluation_refit": False,
        },
        "cross_point_summary": cross_point_summary,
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
                "points": cross_point_summary["summary_table"],
                "max_in_domain_rel_error_pct": cross_point_summary["max_in_domain_rel_error_pct"],
                "min_in_domain_rel_error_pct": cross_point_summary["min_in_domain_rel_error_pct"],
                "domain_gate_failure": cross_point_summary["domain_gate_failure"],
                "raw_total_files": raw_cleanup["total_files"],
                "raw_total_bytes": raw_cleanup["total_bytes"],
                "raw_deleted": raw_cleanup["deleted"],
                "model_files_unchanged": model_files_unchanged,
                "db_unchanged": db_unchanged,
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
