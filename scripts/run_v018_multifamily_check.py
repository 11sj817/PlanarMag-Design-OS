#!/usr/bin/env python
"""V0.1.8 multi-family independent real-FEMM validation dataset + frozen v003 check.

Purpose
-------
Construct 10 new, unique physical via-coupon designs spanning four geometry
families / pattern combinations, solve every design with a real FEMM 4.2 2-D
DC current-flow solve (1 A, mesh 0.15 mm, arc 12 deg), and evaluate the
frozen ``via-coupon-kgeom-dc`` v003 surrogate plus the current applicability
gate READ-ONLY on them.

Families covered
----------------
* ``r1_staggered`` (n_rows=1, degenerate staggering; 4 points, inside the
  raw/feature boxes but unsupported joint feature ``staggered=1, n_rows=1``)
* ``r4_staggered`` (n_rows=4, unseen non-degenerate family; 2 points, outside
  the v003 raw/feature boxes -> OOD)
* ``r2_rect`` (2 unseen within-family combinations; 2 points, inside boxes)
* ``r3_rect`` (2 unseen within-family combinations; 2 points, inside boxes)

All 14 raw parameters (``RAW_DOMAIN_PARAMS`` + pattern) are recorded for every
point; fixed inputs follow the L2 DC coupon defaults (d=0.30 mm, plating
25 um, barrel 1.6 mm, inlet 3.0 mm, pad 4.0 mm, edge 1.2 mm, Cu 35 um,
T=20 C).  Physical design hashes and pattern-label-free hole-layout
signatures are checked against all 82 main-DB samples and the 1+3+5 stored
designs of ``ood_family_check_v015.json``, ``independent_family_check_v016.json``
and ``additional_heldout_check_v017.json`` BEFORE any FEMM run.

Gate handling (parallel-agent tolerant)
---------------------------------------
The applicability gate is evaluated from an in-memory read-only snapshot of
``src/planarmag/experiments/domain.py`` (source bytes hashed, compiled and
executed in an isolated module; no file writes).  If a concurrently maintained
``artifacts/models/via-coupon-kgeom-dc/domain_gate_general_support_v018.json``
exists it is read-only referenced and preferred as the recorded v018 gate
metadata; any matching per-point record is attached.  Hash changes of
``domain.py`` during the run are recorded, never hidden.  If the snapshot
cannot be compiled after retries, a local pure fallback implementing the
V0.1.7 degenerate-staggered rule is used and labelled as fallback.

Boundaries
----------
* Frozen v003 files (``model.joblib``, ``metadata.json``, official
  ``evaluation*.json``), the main SQLite DB and all historical check artifacts
  are opened READ-ONLY and hashed before/after; nothing is refitted or written.
* Raw FEMM outputs go only to ``D:\\Temp\\19863\\opencode\\v018_multifamily_tmp``
  (ASCII); every file is SHA-256/size listed then the directory is deleted and
  its absence confirmed.  FEMM calls use ``FemmSession``'s built-in
  cross-process lock; total FEMM solve time is time-boxed to <= 180 s.
* Only ``artifacts/models/via-coupon-kgeom-dc/multifamily_femm_check_v018.json``
  and ``docs/research/multifamily_femm_check_v018.md`` are written in-repo.
* L2 FEMM 2-D DC current-flow fixed-0 V electrodes only; NOT AC, NOT 3-D, NOT a
  manufacturing/hardware release (``NOT_RELEASED``).  This is observation-only:
  it is NOT the official VERIFY2 evaluation, does not modify v003 official
  metrics, does not close KI-14 and does not authorize release.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sqlite3
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, sha256_text, write_json, write_text  # noqa: E402
from planarmag.experiments.features import (  # noqa: E402
    FEATURE_NAMES,
    RAW_DOMAIN_PARAMS,
    coupon_params_dict,
    family_id,
    feature_vector,
    normalize_raw_param_value,
    physical_design_hash,
    raw_param_value,
)
from planarmag.experiments.models import (  # noqa: E402
    applicability_domain,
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

CHECK_ID = "multifamily_femm_check_v018"
SCHEMA_VERSION = "1.0"
MODEL_ID = "via-coupon-kgeom-dc"
MODEL_VERSION = "v003"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / MODEL_VERSION
ART_MODEL_ROOT = ROOT / "artifacts" / "models" / MODEL_ID
OUT_JSON = ART_MODEL_ROOT / "multifamily_femm_check_v018.json"
OUT_MD = ROOT / "docs" / "research" / "multifamily_femm_check_v018.md"
GATE_V018_ARTIFACT = ART_MODEL_ROOT / "domain_gate_general_support_v018.json"
DOMAIN_PY = ROOT / "src" / "planarmag" / "experiments" / "domain.py"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
V015_ARTIFACT = ART_MODEL_ROOT / "ood_family_check_v015.json"
V016_ARTIFACT = ART_MODEL_ROOT / "independent_family_check_v016.json"
V017_ARTIFACT = ART_MODEL_ROOT / "additional_heldout_check_v017.json"
HISTORICAL_ARTIFACTS = {
    "ood_family_check_v015.json": V015_ARTIFACT,
    "independent_family_check_v016.json": V016_ARTIFACT,
    "additional_heldout_check_v017.json": V017_ARTIFACT,
}
OFFICIAL_EVAL_FILES = {
    "evaluation.json": MODEL_DIR / "evaluation.json",
    "evaluation_verify.json": MODEL_DIR / "evaluation_verify.json",
    "evaluation_verify2.json": MODEL_DIR / "evaluation_verify2.json",
}
RAW_DIR = Path(r"D:\Temp\19863\opencode\v018_multifamily_tmp")
RAW_DIR_PLACEHOLDER = "<TEMP>/v018_multifamily_tmp/"
MAX_JSON_BYTES = 150 * 1024
KCL_LIMIT = 1e-5
IN_DOMAIN_REL_TOL = 0.02  # 2.0%, pre-registered before any FEMM solve of this check
TOLERANCE_RATIONALE = (
    "2.0% is the in-domain relative-error tolerance pre-registered before the "
    "FEMM solves of independent_family_check_v016 / additional_heldout_check_v017 "
    "(about 1.83x the worst frozen v003 held-out relative error: VERIFY2 max "
    "1.093%, VERIFY max 0.866%, TEST max 0.366%); it is carried forward "
    "unchanged before any FEMM solve of this V0.1.8 check."
)
TIME_BOX_S = 180.0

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

# 10 new unique physical designs across 4 geometry families.  All combinations
# are checked in-code against all 82 DB samples and the 9 stored v015/v016/v017
# designs (physical hash + hole-layout signature) before any FEMM run.
POINT_SPECS: list[dict[str, Any]] = [
    {
        "point_id": "M1",
        "role": "degenerate_r1_staggered",
        "family": "r1_staggered",
        "coupon_id": "v018-r1c2-staggered-p1.1x1.1",
        "n_rows": 1,
        "n_cols": 2,
        "pattern": "staggered",
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.1,
        "degenerate": True,
        "rationale": (
            "n_rows=1 makes staggered a geometric no-op (row 0 unshifted); "
            "(n_cols=2, px=1.1) is absent from all DB r1 layouts and v016 "
            "(1.3/1.4); interior raw/feature box point probing the unobserved "
            "joint combination (staggered=1, n_rows=1)."
        ),
    },
    {
        "point_id": "M2",
        "role": "degenerate_r1_staggered",
        "family": "r1_staggered",
        "coupon_id": "v018-r1c3-staggered-p1.3x1.2",
        "n_rows": 1,
        "n_cols": 3,
        "pattern": "staggered",
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.2,
        "degenerate": True,
        "rationale": (
            "Second degenerate r1_staggered point with n_cols=3 at off-grid "
            "px=1.3 mm, max py=1.2 mm (d/py=0.25 lower feature bound); "
            "(n_cols=3, px=1.3) is absent from DB r1 layouts and v016."
        ),
    },
    {
        "point_id": "M3",
        "role": "degenerate_r1_staggered",
        "family": "r1_staggered",
        "coupon_id": "v018-r1c4-staggered-p1.1x1.0",
        "n_rows": 1,
        "n_cols": 4,
        "pattern": "staggered",
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.0,
        "degenerate": True,
        "rationale": (
            "Third degenerate r1_staggered point with 4 vias at off-grid "
            "px=1.1 mm and min py=1.0 mm (d/py=0.30 upper feature bound); "
            "(n_cols=4, px=1.1) is absent from DB r1 layouts and v016."
        ),
    },
    {
        "point_id": "M4",
        "role": "degenerate_r1_staggered",
        "family": "r1_staggered",
        "coupon_id": "v018-r1c4-staggered-p1.4x1.2",
        "n_rows": 1,
        "n_cols": 4,
        "pattern": "staggered",
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.2,
        "degenerate": True,
        "rationale": (
            "Fourth degenerate r1_staggered point at max px=1.4 mm and max "
            "py=1.2 mm: d/px=0.214286 lower feature bound, d/py=0.25 lower "
            "bound, px/py=1.166667; layout (n_cols=4, px=1.4) is absent from "
            "DB and v016 (v016 used px=1.3 for n_cols=4)."
        ),
    },
    {
        "point_id": "M5",
        "role": "ood_new_family_r4_staggered",
        "family": "r4_staggered",
        "coupon_id": "v018-r4c2-staggered-p1.2x1.1",
        "n_rows": 4,
        "n_cols": 2,
        "pattern": "staggered",
        "pitch_x_mm": 1.2,
        "pitch_y_mm": 1.1,
        "degenerate": False,
        "rationale": (
            "Non-degenerate unseen family r4_staggered, 4x2 (N=8), off-grid "
            "px=1.2/py=1.1; n_rows=4 exceeds the v003 raw/feature upper bound "
            "3 (expected OOD fallback); layout differs from v015 4x2 1.0x1.0."
        ),
    },
    {
        "point_id": "M6",
        "role": "ood_new_family_r4_staggered",
        "family": "r4_staggered",
        "coupon_id": "v018-r4c3-staggered-p1.2x1.1",
        "n_rows": 4,
        "n_cols": 3,
        "pattern": "staggered",
        "pitch_x_mm": 1.2,
        "pitch_y_mm": 1.1,
        "degenerate": False,
        "rationale": (
            "Non-degenerate unseen family r4_staggered, 4x3 (N=12, log_n at "
            "feature upper bound), px=1.2/py=1.1; n_rows=4 exceeds v003 raw/"
            "feature bounds (expected OOD); new hole layout."
        ),
    },
    {
        "point_id": "M7",
        "role": "in_box_unseen_combo_r2_rect",
        "family": "r2_rect",
        "coupon_id": "v018-r2c3-rect-p1.1x1.1",
        "n_rows": 2,
        "n_cols": 3,
        "pattern": "rect",
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.1,
        "degenerate": False,
        "rationale": (
            "Within-family unseen combination r2_rect 2x3 rect at off-grid "
            "px=py=1.1 mm; inside raw/feature boxes and supported (rect,2) "
            "joint class (expected in-domain control)."
        ),
    },
    {
        "point_id": "M8",
        "role": "in_box_unseen_combo_r2_rect",
        "family": "r2_rect",
        "coupon_id": "v018-r2c2-rect-p1.3x1.1",
        "n_rows": 2,
        "n_cols": 2,
        "pattern": "rect",
        "pitch_x_mm": 1.3,
        "pitch_y_mm": 1.1,
        "degenerate": False,
        "rationale": (
            "Within-family unseen combination r2_rect 2x2 rect at off-grid "
            "px=1.3/py=1.1 (px/py=1.181818 near upper bound 1.2); expected "
            "in-domain control."
        ),
    },
    {
        "point_id": "M9",
        "role": "in_box_unseen_combo_r3_rect",
        "family": "r3_rect",
        "coupon_id": "v018-r3c3-rect-p1.1x1.1",
        "n_rows": 3,
        "n_cols": 3,
        "pattern": "rect",
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.1,
        "degenerate": False,
        "rationale": (
            "Within-family unseen combination r3_rect 3x3 rect at off-grid "
            "px=py=1.1 mm; inside raw/feature boxes and supported (rect,3) "
            "joint class (expected in-domain control)."
        ),
    },
    {
        "point_id": "M10",
        "role": "in_box_unseen_combo_r3_rect",
        "family": "r3_rect",
        "coupon_id": "v018-r3c4-rect-p1.1x1.0",
        "n_rows": 3,
        "n_cols": 4,
        "pattern": "rect",
        "pitch_x_mm": 1.1,
        "pitch_y_mm": 1.0,
        "degenerate": False,
        "rationale": (
            "Within-family unseen combination r3_rect 3x4 rect (N=12: "
            "inv_sqrt_n/log_n at box edge, d/py=0.30 upper bound), px=1.1/"
            "py=1.0; expected in-domain control."
        ),
    },
]


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sanitize_text(value: Any) -> str:
    text = str(value)
    text = text.replace(str(ROOT), "<REPO>").replace(str(RAW_DIR), "<TEMP>/v018_multifamily_tmp")
    text = re.sub(r"[A-Za-z]:\\[^\s\"']+", "<ABS_PATH>", text)
    return text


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


def _sample_hash_or_none(sample_params: dict[str, Any]) -> str | None:
    required = ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")
    if not all(k in sample_params for k in required):
        return None
    try:
        return physical_design_hash(sample_params)
    except Exception:
        return None


def geometry_validation(coupon: FemmViaCoupon) -> dict[str, Any]:
    px, py = coupon.pitch_x_m, coupon.pitch_y_m
    dia = coupon.finished_diameter_m
    span_y = (coupon.n_rows - 1) * py
    span_x_staggered = (coupon.n_cols - 1) * px + (
        0.5 * px if coupon.pattern == "staggered" and coupon.n_rows >= 2 else 0.0
    )
    web = min(px, py) - dia
    layout = coupon.layout_mm()
    holes = layout["holes"]
    origin_y = 0.5 * (coupon.pad_width_m * 1e3 - span_y * 1e3)
    pos_ok = True
    for h in holes:
        r_, c_ = int(h["row"]), int(h["col"])
        exp_x = coupon.inlet_length_m * 1e3 + c_ * px * 1e3 + (
            0.5 * px * 1e3 if coupon.pattern == "staggered" and r_ % 2 == 1 else 0.0
        )
        exp_y = origin_y + r_ * py * 1e3
        if abs(float(h["x_mm"]) - exp_x) > 1e-9 or abs(float(h["y_mm"]) - exp_y) > 1e-9:
            pos_ok = False
    inside = all(
        0.0 < float(h["x_mm"]) < float(layout["length_x_mm"])
        and 0.0 < float(h["y_mm"]) < float(layout["width_y_mm"])
        for h in holes
    )
    checks = {
        "pattern_is_rect_or_staggered": coupon.pattern in ("rect", "staggered"),
        "finished_diameter_lt_both_pitches": bool(dia < px and dia < py),
        "hole_to_hole_web_mm": round(web * 1e3, 6),
        "hole_to_hole_web_ge_0p20mm": bool(web >= 0.20e-3),
        "array_span_y_mm": round(span_y * 1e3, 6),
        "array_span_x_with_stagger_mm": round(span_x_staggered * 1e3, 6),
        "array_plus_hole_plus_margin_fits_pad_width": bool(span_y + dia + 0.2e-3 <= coupon.pad_width_m),
        "inlet_long_enough": bool(coupon.inlet_length_m > dia / 2 + 0.2e-3),
        "edge_margin_large_enough": bool(coupon.edge_margin_m > dia / 2 + 0.1e-3),
        "hole_count_equals_n_rows_x_n_cols": len(holes) == coupon.n_rows * coupon.n_cols,
        "layout_length_matches_formula": bool(
            abs(
                layout["length_x_mm"]
                - (coupon.inlet_length_m * 1e3 + span_x_staggered * 1e3 + coupon.edge_margin_m * 1e3)
            )
            < 1e-9
        ),
        "holes_inside_pad_rectangle": bool(inside),
        "stagger_shift_rule_matches_pattern": bool(pos_ok),
    }
    return {
        "checks": checks,
        "all_geometry_checks_pass": bool(all(v for v in checks.values() if isinstance(v, bool))),
        "layout": {
            "length_x_mm": layout["length_x_mm"],
            "width_y_mm": layout["width_y_mm"],
            "depth_mm": layout["depth_mm"],
            "n_holes": len(holes),
            "holes": holes,
        },
        "geometry_source": "FemmViaCoupon.__post_init__ validation + FemmViaCoupon.layout_mm()",
    }


def normalized_params_echo(coupon: FemmViaCoupon) -> dict[str, Any]:
    e: dict[str, Any] = {
        "n_rows": coupon.n_rows,
        "n_cols": coupon.n_cols,
        "pattern": coupon.pattern,
        "pitch_x_mm": normalize_raw_param_value("pitch_x_mm", round(coupon.pitch_x_m * 1e3, 9)),
        "pitch_y_mm": normalize_raw_param_value("pitch_y_mm", round(coupon.pitch_y_m * 1e3, 9)),
        "finished_diameter_mm": round(coupon.finished_diameter_m * 1e3, 9),
        "plating_um": round(coupon.plating_thickness_m * 1e6, 9),
        "barrel_length_mm": round(coupon.barrel_length_m * 1e3, 9),
        "inlet_length_mm": round(coupon.inlet_length_m * 1e3, 9),
        "pad_width_mm": round(coupon.pad_width_m * 1e3, 9),
        "edge_margin_mm": round(coupon.edge_margin_m * 1e3, 9),
        "copper_thickness_um": round(coupon.copper_thickness_m * 1e6, 9),
        "temp_c": coupon.temp_c,
    }
    return e


# ---------------------------------------------------------------------------
# Classification / summary pure helpers (used by artifact and tests)
# ---------------------------------------------------------------------------


def point_verdict(
    in_domain: bool,
    femm_verified: bool,
    rel_error: float | None,
    *,
    tol: float = IN_DOMAIN_REL_TOL,
) -> str:
    if not femm_verified:
        return "FEMM_FAILED"
    if not in_domain:
        return "OOD_REJECTED"
    if rel_error is not None and rel_error <= tol:
        return "IN_DOMAIN_PASS"
    return "IN_DOMAIN_LARGE_DEVIATION"


def marginal_gate_verdict(
    feature_in: bool,
    raw_in: bool,
    femm_verified: bool,
    rel_error: float | None,
    *,
    tol: float = IN_DOMAIN_REL_TOL,
) -> str:
    """Verdict under the pre-V0.1.7 marginal gate (feature box AND raw box only)."""
    if not femm_verified:
        return "FEMM_FAILED"
    if not (feature_in and raw_in):
        return "MARGINAL_OOD_REJECTED"
    if rel_error is not None and rel_error > tol:
        return "MARGINAL_IN_DOMAIN_LARGE_DEVIATION"
    if rel_error is not None and rel_error <= tol:
        return "MARGINAL_IN_DOMAIN_PASS"
    return "MARGINAL_IN_DOMAIN_NO_TARGET"


def overall_status(
    verdicts: list[str],
    *,
    integrity_ok: bool = True,
    cleanup_ok: bool = True,
) -> tuple[str, str]:
    """Pure overall classification for the multi-family observation dataset."""
    if not integrity_ok or not cleanup_ok:
        return "FAILED", "INTEGRITY_OR_CLEANUP_FAILURE"
    if not verdicts:
        return "FAILED", "NO_POINTS"
    if any(v == "FEMM_FAILED" for v in verdicts):
        return "FAILED", "FEMM_FAILED"
    if any(v == "IN_DOMAIN_LARGE_DEVIATION" for v in verdicts):
        return "FAILED", "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE_CURRENT_GATE"
    if all(v == "OOD_REJECTED" for v in verdicts):
        return "VERIFIED_OOD_REJECTED", "ALL_POINTS_OOD_REJECTED_WITH_FALLBACK"
    if all(v == "IN_DOMAIN_PASS" for v in verdicts):
        return "VERIFIED_IN_DOMAIN_OBSERVATION", "ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE"
    if all(v in ("IN_DOMAIN_PASS", "OOD_REJECTED") for v in verdicts):
        return (
            "VERIFIED_MULTIFAMILY_OBSERVATION",
            "MIXED_IN_DOMAIN_PASS_AND_OOD_REJECTED_NO_CURRENT_GATE_LOOPHOLE",
        )
    return "MIXED", "MIXED_VERDICTS"


def _metrics_for_pairs(pairs: list[tuple[float, float]]) -> dict[str, Any] | None:
    if not pairs:
        return None
    y_true = np.array([p[0] for p in pairs], dtype=float)
    y_pred = np.array([p[1] for p in pairs], dtype=float)
    m = regression_metrics(y_true, y_pred)
    return {k: (int(v) if k == "n" else float(v)) for k, v in m.items()}


def _mean(values: list[float]) -> float | None:
    return float(np.mean(values)) if values else None


def summarize_families(designs_out: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-family error, domain-coverage and large-deviation summary (pure)."""
    families: dict[str, list[dict[str, Any]]] = {}
    for d in designs_out:
        families.setdefault(str(d["family"]), []).append(d)
    out: dict[str, Any] = {}
    for fam, items in families.items():
        verified = [d for d in items if d["femm"].get("status") == "VERIFIED_LIVE_DC"]
        rels = [
            float(d["v003_eval"]["hard_prediction"]["rel_error_pct"])
            for d in verified
            if d["v003_eval"]["hard_prediction"]["rel_error_pct"] is not None
        ]
        in_dom = [d for d in items if d["v003_eval"]["in_domain"]]
        marg_in = [d for d in items if d["v003_eval"]["marginal_feature_raw_in_domain"]]
        pass_pts = [d["point_id"] for d in items if d["v003_eval"]["point_verdict"] == "IN_DOMAIN_PASS"]
        large_pts = [
            d["point_id"] for d in items if d["v003_eval"]["point_verdict"] == "IN_DOMAIN_LARGE_DEVIATION"
        ]
        marg_large_pts = [
            d["point_id"]
            for d in items
            if d["v003_eval"]["marginal_gate_verdict"] == "MARGINAL_IN_DOMAIN_LARGE_DEVIATION"
        ]
        ood_pts = [d["point_id"] for d in items if d["v003_eval"]["point_verdict"] == "OOD_REJECTED"]
        out[fam] = {
            "n_points": len(items),
            "n_rows": sorted({int(d["params"]["n_rows"]) for d in items}),
            "patterns": sorted({str(d["params"]["pattern"]) for d in items}),
            "degenerate_staggering": all(
                bool(d["params"]["pattern"] == "staggered" and int(d["params"]["n_rows"]) == 1) for d in items
            ),
            "n_femm_verified": len(verified),
            "n_feature_in_domain": sum(1 for d in items if d["v003_eval"]["feature_domain"]["in_domain"]),
            "n_raw_param_in_domain": sum(1 for d in items if d["v003_eval"]["raw_param_domain"]["in_domain"]),
            "n_joint_feature_in_domain": sum(
                1 for d in items if d["v003_eval"]["joint_feature_domain"]["in_domain"] is True
            ),
            "n_marginal_feature_raw_in_domain": len(marg_in),
            "n_in_domain_current_gate": len(in_dom),
            "domain_coverage_current_gate": (len(in_dom) / len(items) if items else None),
            "marginal_domain_coverage": (len(marg_in) / len(items) if items else None),
            "mean_rel_error_pct": _mean(rels),
            "max_rel_error_pct": (max(rels) if rels else None),
            "min_rel_error_pct": (min(rels) if rels else None),
            "n_within_2pct_tolerance": sum(
                1 for d in items if d["v003_eval"]["hard_prediction"]["within_2pct_tolerance"] is True
            ),
            "in_domain_pass_points": pass_pts,
            "in_domain_large_deviation_points_current_gate": large_pts,
            "marginal_large_deviation_points_pre_v017_gate": marg_large_pts,
            "ood_rejected_points_current_gate": ood_pts,
            "per_point_rel_error_pct": {d["point_id"]: d["v003_eval"]["hard_prediction"]["rel_error_pct"] for d in items},
            "per_point_signed_error": {d["point_id"]: d["v003_eval"]["hard_prediction"]["signed_error"] for d in items},
            "per_point_verdict": {d["point_id"]: d["v003_eval"]["point_verdict"] for d in items},
            "per_point_marginal_verdict": {d["point_id"]: d["v003_eval"]["marginal_gate_verdict"] for d in items},
        }
    return out


def summarize_observations(designs_out: list[dict[str, Any]]) -> dict[str, Any]:
    """Overall + per-family summary and KI-14 / r1_staggered evidence flags (pure)."""
    pairs_all: list[tuple[float, float]] = []
    pairs_in: list[tuple[float, float]] = []
    pairs_marg: list[tuple[float, float]] = []
    large_pts: list[str] = []
    for d in designs_out:
        ev = d["v003_eval"]
        hp = ev["hard_prediction"]
        kt, kp = hp["k_geom_target_femm"], hp["k_geom_pred"]
        if d["femm"].get("status") != "VERIFIED_LIVE_DC" or kt is None:
            continue
        pairs_all.append((float(kt), float(kp)))
        if ev["in_domain"]:
            pairs_in.append((float(kt), float(kp)))
        if ev["marginal_feature_raw_in_domain"]:
            pairs_marg.append((float(kt), float(kp)))
        if ev["point_verdict"] == "IN_DOMAIN_LARGE_DEVIATION":
            large_pts.append(d["point_id"])

    fam = summarize_families(designs_out)
    r1 = fam.get("r1_staggered") or {}
    r4 = fam.get("r4_staggered") or {}
    r1_pts = [
        d
        for d in designs_out
        if d["family"] == "r1_staggered" and int(d["params"]["n_rows"]) == 1 and d["params"]["pattern"] == "staggered"
    ]
    r1_verified = [d for d in r1_pts if d["femm"].get("status") == "VERIFIED_LIVE_DC"]
    r1_signed = [
        float(d["v003_eval"]["hard_prediction"]["signed_error"])
        for d in r1_verified
        if d["v003_eval"]["hard_prediction"]["signed_error"] is not None
    ]
    r1_marg_large = list(r1.get("marginal_large_deviation_points_pre_v017_gate") or [])
    r4_pts = [d for d in designs_out if d["family"] == "r4_staggered"]
    r4_rejected = [
        d["point_id"]
        for d in r4_pts
        if not d["v003_eval"]["feature_domain"]["in_domain"]
        and not d["v003_eval"]["raw_param_domain"]["in_domain"]
    ]

    n_points = len(designs_out)
    n_verified = sum(1 for d in designs_out if d["femm"].get("status") == "VERIFIED_LIVE_DC")
    n_in = sum(1 for d in designs_out if d["v003_eval"]["in_domain"])
    n_marg = sum(1 for d in designs_out if d["v003_eval"]["marginal_feature_raw_in_domain"])
    metrics_all = _metrics_for_pairs(pairs_all)
    max_rel = float(metrics_all["max_abs_rel_error_pct"]) if metrics_all else None
    max_pt = None
    if max_rel is not None:
        for d in designs_out:
            r = d["v003_eval"]["hard_prediction"]["rel_error_pct"]
            if r is not None and abs(float(r) - max_rel) <= 1e-12:
                max_pt = d["point_id"]
                break
    return {
        "n_points": n_points,
        "n_femm_verified": n_verified,
        "n_in_domain_current_gate": n_in,
        "n_out_of_domain_current_gate": n_points - n_in,
        "domain_coverage_current_gate": (n_in / n_points if n_points else None),
        "n_marginal_feature_raw_in_domain": n_marg,
        "marginal_domain_coverage": (n_marg / n_points if n_points else None),
        "metrics_all_femm_verified_points": metrics_all,
        "metrics_in_domain_current_gate": _metrics_for_pairs(pairs_in),
        "metrics_marginal_in_domain_points": _metrics_for_pairs(pairs_marg),
        "max_rel_error_pct": max_rel,
        "max_rel_error_point": max_pt,
        "n_within_2pct_tolerance": sum(
            1 for d in designs_out if d["v003_eval"]["hard_prediction"]["within_2pct_tolerance"] is True
        ),
        "n_large_deviation_current_gate": len(large_pts),
        "large_deviation_points_current_gate": large_pts,
        "new_gate_loophole_observed_current_gate": bool(large_pts),
        "family_summary": fam,
        "r1_staggered_degenerate_analysis": {
            "n_points": len(r1_pts),
            "n_femm_verified": len(r1_verified),
            "marginal_in_domain_count": sum(
                1 for d in r1_pts if d["v003_eval"]["marginal_feature_raw_in_domain"]
            ),
            "current_gate_in_domain_count": sum(1 for d in r1_pts if d["v003_eval"]["in_domain"]),
            "current_gate_ood_rejected_points": [
                d["point_id"] for d in r1_pts if d["v003_eval"]["point_verdict"] == "OOD_REJECTED"
            ],
            "joint_outside_reasons": sorted(
                {
                    str(reason)
                    for d in r1_pts
                    for reason in (d["v003_eval"]["joint_feature_domain"].get("outside") or [])
                }
            ),
            "mean_rel_error_pct": _mean(
                [
                    float(d["v003_eval"]["hard_prediction"]["rel_error_pct"])
                    for d in r1_verified
                    if d["v003_eval"]["hard_prediction"]["rel_error_pct"] is not None
                ]
            ),
            "max_rel_error_pct": (
                max(
                    float(d["v003_eval"]["hard_prediction"]["rel_error_pct"])
                    for d in r1_verified
                    if d["v003_eval"]["hard_prediction"]["rel_error_pct"] is not None
                )
                if r1_verified
                else None
            ),
            "all_signed_errors_positive_pred_minus_target": (
                bool(all(x > 0 for x in r1_signed)) if r1_signed else None
            ),
            "marginal_large_deviation_points_pre_v017_gate": r1_marg_large,
            "current_gate_large_deviation_points": list(
                r1.get("in_domain_large_deviation_points_current_gate") or []
            ),
            "new_large_deviation_evidence_on_degenerate_r1_staggered": bool(r1_marg_large),
            "note": (
                "Hard v003 predictions on new degenerate r1_staggered (n_rows=1) points are "
                "observation-only. Under the current gate these points are expected to be "
                "rejected via joint-feature support (would_be_used=False); the pre-V0.1.7 "
                "marginal feature/raw boxes alone would have admitted them, so any rel_error "
                "> 2% is new large-deviation evidence for KI-14 and does NOT close KI-14."
            ),
        },
        "r4_staggered_ood_analysis": {
            "n_points": len(r4_pts),
            "n_femm_verified": sum(1 for d in r4_pts if d["femm"].get("status") == "VERIFIED_LIVE_DC"),
            "rejected_by_feature_and_raw_points": r4_rejected,
            "all_rejected_by_feature_and_raw": len(r4_pts) > 0 and len(r4_rejected) == len(r4_pts),
            "hard_prediction_rel_error_pct_observation_only": {
                d["point_id"]: d["v003_eval"]["hard_prediction"]["rel_error_pct"] for d in r4_pts
            },
            "note": (
                "r4_staggered n_rows=4 is outside the frozen v003 raw/feature boxes; hard "
                "prediction errors are recorded for gate-behaviour observation only."
            ),
        },
        "observation_only": True,
        "official_verify2": False,
        "closes_ki14": False,
        "note": (
            "Independent observation-only dataset of 10 new physical designs across 4 families. "
            "It is NOT the official v003 VERIFY2/TEST/VERIFY evaluation, does not modify official "
            "metrics or model/DB state, does not close KI-14, and does not authorize release."
        ),
    }


# ---------------------------------------------------------------------------
# Read-only gate snapshot + saved v018 gate artifact inspection
# ---------------------------------------------------------------------------


def _fallback_evaluate_domain(
    X_train: np.ndarray,
    feature_names: list[str],
    X_query: np.ndarray,
    *,
    train_params: list[dict[str, Any]],
    query_params_list: list[dict[str, Any]],
    raw_param_domain: dict[str, Any],
    outside_z_limit: float,
    raw_param_abs_tol: float,
) -> dict[str, Any]:
    """Local pure fallback used only if domain.py cannot be snapshotted."""
    fd = applicability_domain(X_train, feature_names, X_query, outside_z_limit=outside_z_limit)
    raw_in: list[bool] = []
    raw_out: list[list[str]] = []
    raw_det: list[dict[str, Any]] = []
    for p in query_params_list:
        outside: list[str] = []
        det: dict[str, Any] = {}
        for name, b in raw_param_domain.items():
            lo, hi = float(b["min"]), float(b["max"])
            try:
                v = raw_param_value(p, name)
            except Exception:
                outside.append(name)
                det[name] = {"value": None, "min": lo, "max": hi, "reason": "missing_or_invalid"}
                continue
            if v < lo - raw_param_abs_tol or v > hi + raw_param_abs_tol:
                outside.append(name)
                det[name] = {"value": v, "min": lo, "max": hi, "reason": "out_of_range"}
        raw_in.append(not outside)
        raw_out.append(outside)
        raw_det.append(det)
    support_count = 0
    for tp in train_params:
        if str(tp.get("pattern", "")).lower() == "staggered" and float(tp.get("n_rows", 99)) <= 1:
            support_count += 1
    supported = support_count > 0
    joint_in: list[bool] = []
    joint_out: list[list[str]] = []
    joint_det: list[dict[str, Any]] = []
    for p, frow in zip(query_params_list, np.atleast_2d(X_query)):
        pattern = str(p.get("pattern", "")).lower()
        n_rows = float(p.get("n_rows", 99))
        is_deg = pattern == "staggered" and n_rows <= 1
        if is_deg and not supported:
            joint_in.append(False)
            joint_out.append(["degenerate_staggered_joint_feature"])
            joint_det.append(
                {
                    "reason_codes": ["degenerate_staggered_joint_feature"],
                    "rule": "degenerate_staggered_n_rows_le_1_requires_joint_training_support",
                }
            )
        else:
            joint_in.append(True)
            joint_out.append([])
            joint_det.append({})
    in_domain = [bool(f and r and j) for f, r, j in zip(fd["in_domain"], raw_in, joint_in)]
    combined = dict(fd)
    combined.update(
        {
            "feature_in_domain": [bool(x) for x in fd["in_domain"]],
            "raw_param_in_domain": raw_in,
            "raw_param_outside": raw_out,
            "raw_param_details": raw_det,
            "raw_param_domain": raw_param_domain,
            "raw_param_abs_tol": raw_param_abs_tol,
            "joint_feature_in_domain": joint_in,
            "joint_feature_outside": joint_out,
            "joint_feature_details": joint_det,
            "joint_feature_support": {
                "rule": "degenerate_staggered_n_rows_le_1_requires_joint_training_support",
                "support_available": True,
                "n_training_rows": len(train_params),
                "n_parsed_rows": len(train_params),
                "observed_pattern_n_rows": [],
                "degenerate_staggered_joint_supported": supported,
                "degenerate_staggered_training_row_count": support_count,
                "source": "fallback_local_pure_recompute",
            },
            "joint_feature_rule": "degenerate_staggered_n_rows_le_1_requires_joint_training_support",
            "in_domain": in_domain,
            "decisions": [
                "IN_DOMAIN" if x else "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION" for x in in_domain
            ],
            "fallback_to_real_simulation": [not x for x in in_domain],
        }
    )
    return combined


def load_domain_gate_snapshot() -> dict[str, Any]:
    """Read-only in-memory snapshot of the current domain.py (no writes)."""
    raw: bytes | None = None
    sha: str | None = None
    size: int | None = None
    errors: list[str] = []
    for _ in range(8):
        try:
            raw = DOMAIN_PY.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            size = len(raw)
            code = compile(raw.decode("utf-8"), str(DOMAIN_PY), "exec")
            mod = types.ModuleType("planarmag.experiments._domain_snapshot_v018")
            mod.__file__ = str(DOMAIN_PY)
            mod.__package__ = "planarmag.experiments"
            exec(code, mod.__dict__)
            for fn in (
                "evaluate_domain",
                "check_raw_param_domain",
                "resolve_raw_param_domain",
                "raw_param_tolerance_from_meta",
            ):
                if not hasattr(mod, fn):
                    raise AttributeError(f"snapshot missing {fn}")
            return {
                "module": mod,
                "sha256_at_import": sha,
                "size_bytes": size,
                "engine": "in_memory_readonly_snapshot_exec_of_domain_py",
                "fallback_reason": None,
                "snapshot_read_errors": errors,
            }
        except Exception as exc:  # transient partial write / syntax error while another agent edits
            errors.append(repr(exc))
            time.sleep(0.5)
    return {
        "module": None,
        "sha256_at_import": sha,
        "size_bytes": size,
        "engine": "fallback_local_pure_v017_degenerate_rule",
        "fallback_reason": "; ".join(_sanitize_text(e) for e in errors[-3:]),
        "snapshot_read_errors": [_sanitize_text(e) for e in errors],
    }


def inspect_saved_gate_v018(snapshot_sha: str | None = None) -> tuple[dict[str, Any], Any]:
    """Read-only inspect artifacts/.../domain_gate_general_support_v018.json if present."""
    p = GATE_V018_ARTIFACT
    out: dict[str, Any] = {
        "path_relative": f"artifacts/models/{MODEL_ID}/domain_gate_general_support_v018.json",
        "exists": p.exists(),
    }
    data: Any = None
    if not p.exists():
        return out, None
    try:
        raw = p.read_bytes()
        out["sha256"] = hashlib.sha256(raw).hexdigest()
        out["size_bytes"] = len(raw)
        data = json.loads(raw.decode("utf-8"))
        out["readable"] = True
        if isinstance(data, dict):
            for k in ("schema_version", "check_id", "kind", "status", "status_subtype", "created_at_utc"):
                if k in data and isinstance(data[k], (str, int, float)):
                    out[k] = str(data[k])[:200]
            out["top_level_keys"] = [str(k) for k in list(data.keys())[:30]]
            if isinstance(data.get("ki14_status"), str):
                out["ki14_status"] = data["ki14_status"][:180]
            rule = data.get("rule")
            if isinstance(rule, dict):
                out["rule"] = {
                    k: str(rule[k])[:300]
                    for k in ("name", "schema_version", "reason_code", "fallback_reason_code", "condition")
                    if k in rule and not isinstance(rule[k], (dict, list))
                }
                impl = rule.get("implementation")
                if isinstance(impl, dict):
                    impl_hash = impl.get("module_sha256_at_generation")
                    if isinstance(impl_hash, str):
                        out["rule_module_sha256_at_generation"] = impl_hash
                        if snapshot_sha is not None:
                            out["rule_module_hash_matches_snapshot"] = bool(impl_hash == snapshot_sha)
            for k in ("joint_feature_rule", "rule_name", "gate_version"):
                if isinstance(data.get(k), (str, int, float)):
                    out[k] = str(data[k])[:300]
    except Exception as exc:
        out["readable"] = False
        out["parse_error"] = _sanitize_text(exc)
    return out, data


def find_saved_gate_matches(data: Any, design_hash: str, coupon_id: str) -> list[dict[str, Any]]:
    """Find records in the saved v018 gate artifact that mention this design."""
    hits: list[dict[str, Any]] = []
    if data is None:
        return hits

    def walk(o: Any, path: str, depth: int) -> None:
        if len(hits) >= 3 or depth > 7:
            return
        if isinstance(o, dict):
            vals = [str(v) for v in o.values() if isinstance(v, (str, int, float))]
            if design_hash in vals or coupon_id in vals:
                hit: dict[str, Any] = {"json_path": path[:200], "keys": sorted(str(k) for k in o.keys())[:24]}
                for k in ("in_domain", "joint_feature_in_domain", "feature_in_domain", "raw_param_in_domain", "decision"):
                    if k in o and isinstance(o[k], (bool, str, int, float)):
                        hit[k] = o[k]
                hits.append(hit)
                return
            for k, v in o.items():
                if isinstance(v, (dict, list)):
                    walk(v, f"{path}.{k}", depth + 1)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                if isinstance(v, (dict, list)):
                    walk(v, f"{path}[{i}]", depth + 1)

    try:
        walk(data, "$", 0)
    except Exception:
        pass
    return hits


def evaluate_gate_point(
    gate: dict[str, Any],
    meta: dict[str, Any],
    X_train: np.ndarray,
    feature_names: list[str],
    train_params: list[dict[str, Any]],
    raw_domain: dict[str, Any],
    raw_tol: float,
    outside_z_limit: float,
    query_params_list: list[dict[str, Any]],
    X_query: np.ndarray,
) -> dict[str, Any]:
    mod = gate.get("module")
    if mod is None:
        return _fallback_evaluate_domain(
            X_train,
            feature_names,
            X_query,
            train_params=train_params,
            query_params_list=query_params_list,
            raw_param_domain=raw_domain,
            outside_z_limit=outside_z_limit,
            raw_param_abs_tol=raw_tol,
        )
    kwargs = dict(
        train_params=train_params,
        query_params=query_params_list,
        raw_param_domain=raw_domain,
        outside_z_limit=outside_z_limit,
        raw_param_abs_tol=raw_tol,
    )
    try:
        return mod.evaluate_domain(X_train, feature_names, X_query, meta=meta, **kwargs)
    except TypeError:
        pass
    try:
        return mod.evaluate_domain(X_train, feature_names, X_query, **kwargs)
    except TypeError:
        # Older/newer signature without raw_param_abs_tol or meta
        kwargs.pop("raw_param_abs_tol", None)
        return mod.evaluate_domain(X_train, feature_names, X_query, **kwargs)


# ---------------------------------------------------------------------------
# Read-only DB census / historical artifact references / cleanup
# ---------------------------------------------------------------------------


def read_db_readonly() -> dict[str, Any]:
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
            "solver": r["solver"],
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
    all_samples: list[dict[str, Any]],
    meta: dict[str, Any],
    model_table: list[dict[str, Any]],
) -> dict[str, Any]:
    by_split: dict[str, int] = {}
    families_by_split: dict[str, list[str]] = {}
    family_counts: dict[str, int] = {}
    for r in l2_rows:
        split = str(r["split"])
        by_split[split] = by_split.get(split, 0) + 1
        fam = family_id(r["params"])
        family_counts[fam] = family_counts.get(fam, 0) + 1
        families_by_split.setdefault(split, [])
        if fam not in families_by_split[split]:
            families_by_split[split].append(fam)
    for split in families_by_split:
        families_by_split[split] = sorted(families_by_split[split])
    train_ids = list(meta.get("training_sample_ids") or [])
    fit_ids = [r["sample_id"] for r in l2_rows if r["split"] == "FIT"]
    val_ids = [r["sample_id"] for r in l2_rows if r["split"] == "VAL"]
    test_ids = [r["sample_id"] for r in l2_rows if r["split"] == "TEST"]
    verify_ids = [r["sample_id"] for r in l2_rows if r["split"] == "VERIFY"]
    verify2_ids = [r["sample_id"] for r in l2_rows if r["split"] == "VERIFY2"]
    all_l2_families = sorted(
        {
            family_id(r["params"])
            for r in l2_rows
            if r["split"] in ("FIT", "VAL", "TEST", "VERIFY", "VERIFY2")
        }
    )
    v003_status = next((m.get("status") for m in model_table if m.get("version") == MODEL_VERSION), None)
    non_l2 = [s for s in all_samples if s["tier"] != "L2_FEMM_2D"]
    return {
        "db_path_relative": "databases/simulation_factory.sqlite",
        "opened_mode": "ro&immutable=1 (PRAGMA query_only=ON)",
        "all_samples_total": len(all_samples),
        "l2_passed_femm_rows_total": len(l2_rows),
        "non_l2_samples_total": len(non_l2),
        "l2_by_split": dict(sorted(by_split.items())),
        "l2_family_counts": dict(sorted(family_counts.items())),
        "l2_families_by_split": dict(sorted(families_by_split.items())),
        "families_in_any_v003_train_or_eval_split": all_l2_families,
        "training_groups_metadata": list(meta.get("training_groups") or []),
        "test_groups_metadata": list(meta.get("test_groups") or []),
        "verify_groups_from_db": sorted({r["group_id"] for r in l2_rows if r["split"] == "VERIFY"}),
        "verify2_groups_from_db": sorted({r["group_id"] for r in l2_rows if r["split"] == "VERIFY2"}),
        "training_sample_ids_count": len(train_ids),
        "training_ids_equal_FIT_plus_VAL": bool(
            set(train_ids) == set(fit_ids) | set(val_ids) and len(train_ids) == len(fit_ids) + len(val_ids)
        ),
        "test_sample_ids_count": len(test_ids),
        "verify_sample_ids_count": len(verify_ids),
        "verify2_sample_ids_count": len(verify2_ids),
        "v003_models_table_readonly_status": v003_status,
        "models_table_versions_status": [
            {"version": m.get("version"), "status": m.get("status"), "model_type": m.get("model_type")}
            for m in model_table
        ],
    }


def load_artifact_design_reference() -> dict[str, Any]:
    """Read stored v015/v016/v017 design hashes and layout signatures (read-only)."""
    hashes: list[dict[str, str]] = []
    layout_sigs: list[dict[str, str]] = []
    counts: dict[str, int] = {"v015": 0, "v016": 0, "v017": 0}
    stored_sig_mismatches: list[str] = []
    if V015_ARTIFACT.exists():
        data = json.loads(V015_ARTIFACT.read_text(encoding="utf-8"))
        od = data.get("ood_design") or {}
        if od.get("physical_design_hash"):
            hashes.append({"source": "v015", "point_id": "ood", "hash": str(od["physical_design_hash"])})
            counts["v015"] += 1
        layout = (od.get("geometry_validation") or {}).get("layout")
        if layout:
            layout_sigs.append({"source": "v015", "point_id": "ood", "sig": layout_signature(layout)})
    for tag, path in (("v016", V016_ARTIFACT), ("v017", V017_ARTIFACT)):
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for d in data.get("designs", []):
            pid = str(d.get("point_id"))
            h = str(d.get("physical_design_hash"))
            hashes.append({"source": tag, "point_id": pid, "hash": h})
            counts[tag] += 1
            stored_sig = d.get("hole_layout_signature")
            layout = (d.get("geometry_validation") or {}).get("layout")
            if layout:
                sig = layout_signature(layout)
                layout_sigs.append({"source": tag, "point_id": pid, "sig": sig})
                if stored_sig and str(stored_sig) != sig:
                    stored_sig_mismatches.append(f"{tag}:{pid}")
    return {
        "hashes": hashes,
        "layout_sigs": layout_sigs,
        "design_counts": counts,
        "total_designs": int(sum(counts.values())),
        "stored_layout_signature_mismatches": stored_sig_mismatches,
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
        "directory_exists_after_cleanup": bool(raw_dir.exists()),
        "deleted_at_utc": now_utc(),
        "policy": (
            "raw .fec/.anc/.json written to ASCII temp dir only; per-file size + SHA-256 "
            "recorded here, then directory deleted and absence confirmed"
        ),
    }


# ---------------------------------------------------------------------------
# Real FEMM solve
# ---------------------------------------------------------------------------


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
        error = _sanitize_text(repr(exc))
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
    s = result["settings"]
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
            "error": _sanitize_text(env.get("error")) if env.get("error") else None,
        },
        "started_at_utc": started,
        "finished_at_utc": finished,
        "elapsed_s": elapsed,
        "settings": {
            "frequency_hz": s["frequency_hz"],
            "depth_mm": s["depth_mm"],
            "precision": s["precision"],
            "min_angle_deg": s["min_angle_deg"],
            "mesh_size_mm": s["mesh_size_mm"],
            "arc_max_deg": s["arc_max_deg"],
            "conductivity_s_per_m": s["conductivity_s_per_m"],
            "rho_effective_ohm_m": s["rho_effective_ohm_m"],
            "temp_c": s["temp_c"],
        },
        "mesh": {
            "reported_nodes": result["mesh"].get("reported_nodes"),
            "reported_elements": result["mesh"].get("reported_elements"),
        },
        "problem_info": result["problem_info"],
        "analytical": {
            "n_vias": ana["n_vias"],
            "via_barrel_area_m2": ana["via_barrel_area_m2"],
            "single_via_r_dc_ohm": ana["single_via_r_dc_ohm"],
            "r_sheet_ideal_ohm": ana["r_sheet_ideal_ohm"],
            "r_barrel_ideal_equal_share_ohm": ana["r_barrel_ideal_equal_share_ohm"],
            "r_total_ideal_equal_share_ohm": ana["r_total_ideal_equal_share_ohm"],
        },
        "metrics": {
            "geometry_factor_total": m["geometry_factor_total"],
            "geometry_factor_sheet": m["geometry_factor_sheet"],
            "sharing_factor": m["sharing_factor"],
            "p_sheet_w": m["p_sheet_w"],
            "r_sheet_eff_ohm": m["r_sheet_eff_ohm"],
            "r_sheet_ideal_ohm": m["r_sheet_ideal_ohm"],
            "r_barrel_eff_ohm": m["r_barrel_eff_ohm"],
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
            "via_current_max_over_mean": m["via_current_max_over_mean"],
        },
        "via_currents_a": result["via_currents_a"],
        "raw_files_present_after_solve": raw_files_present,
        "kcl": {
            "current_residual_limit": KCL_LIMIT,
            "kcl_residual_limit": KCL_LIMIT,
            "current_residual_pass": current_residual_pass,
            "kcl_residual_pass": kcl_residual_pass,
        },
    }


def failed_femm_record(reason: str) -> dict[str, Any]:
    now = now_utc()
    return {
        "status": "FAILED_OR_UNVERIFIED",
        "solver_status": "FAILED",
        "error": _sanitize_text(reason),
        "converged": False,
        "solver": "FEMM current-flow (csolv) 2-D planar",
        "solver_version": "FEMM 4.2 22Oct2023 / pyfemm 0.1.4",
        "tier": "L2_FEMM_2D",
        "started_at_utc": now,
        "finished_at_utc": now,
        "elapsed_s": 0.0,
        "raw_files_present_after_solve": [],
    }


# ---------------------------------------------------------------------------
# v003 evaluation on one point
# ---------------------------------------------------------------------------


def build_v003_eval(
    params: dict[str, Any],
    *,
    feature_names: list[str],
    model: Any,
    meta: dict[str, Any],
    domain_row: dict[str, Any],
    k_target: float | None,
    femm_verified: bool,
    model_hashes: dict[str, str],
    bounds_match: bool,
    saved_gate_matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    fv = [float(x) for x in feature_vector(params, feature_names)]
    Xq = np.array([fv], dtype=float)
    mean, std = predict_with_std(model, Xq)
    k_pred = float(np.asarray(mean, dtype=float)[0])
    k_std = float(np.asarray(std, dtype=float)[0])

    feature_in = bool(domain_row["feature_in_domain"])
    raw_in = bool(domain_row["raw_param_in_domain"])
    joint_in = domain_row.get("joint_feature_in_domain")
    joint_in_b = None if joint_in is None else bool(joint_in)
    in_domain = bool(domain_row["in_domain"])
    marginal_in = bool(feature_in and raw_in)
    expected_combined = bool(feature_in and raw_in and (joint_in_b is not False))

    abs_error = abs(k_pred - k_target) if k_target is not None else None
    signed_error = (k_pred - k_target) if k_target is not None else None
    rel_error = (abs_error / abs(k_target)) if (k_target not in (None, 0) and abs_error is not None) else None
    rel_error_pct = (rel_error * 100.0) if rel_error is not None else None
    signed_z = (signed_error / k_std) if (signed_error is not None and k_std > 0) else None
    within_tol = bool(rel_error is not None and rel_error <= IN_DOMAIN_REL_TOL)
    verdict = point_verdict(in_domain, femm_verified, rel_error)
    marginal_verdict = marginal_gate_verdict(feature_in, raw_in, femm_verified, rel_error)

    return {
        "feature_names": feature_names,
        "query_features": {name: float(val) for name, val in zip(feature_names, fv)},
        "feature_domain": {
            "in_domain": feature_in,
            "outside_z": float(domain_row["outside_z"]),
            "outside_z_limit": float(domain_row.get("outside_z_limit", 1.0)),
            "outside_features": list(domain_row["outside_features"]),
            "outside_feature_details": list(domain_row.get("outside_feature_details") or []),
            "n_training_samples_used": int(domain_row.get("n_training_samples_used", 0)),
            "metadata_bounds_match_training": bool(bounds_match),
        },
        "raw_param_domain": {
            "in_domain": raw_in,
            "outside": list(domain_row["raw_param_outside"]),
            "details": dict(domain_row.get("raw_param_details") or {}),
            "abs_tol": float(domain_row.get("raw_param_abs_tol", 1e-9)),
        },
        "joint_feature_domain": {
            "in_domain": joint_in_b,
            "outside": list(domain_row.get("joint_feature_outside") or []),
            "details": dict(domain_row.get("joint_feature_details") or {}),
        },
        "marginal_feature_raw_in_domain": marginal_in,
        "in_domain": in_domain,
        "combined_equals_and_of_feature_raw_joint": bool(in_domain == expected_combined),
        "decision": "IN_DOMAIN" if in_domain else "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION",
        "fallback_to_real_simulation": not in_domain,
        "hard_prediction": {
            "k_geom_pred": k_pred,
            "k_geom_std": k_std,
            "would_be_used": in_domain,
            "prediction_status": (
                "FROZEN_V003_IN_DOMAIN_HARD_PREDICTION_OBSERVATION_ONLY"
                if in_domain
                else "OBSERVATION_ONLY_OOD_NOT_USABLE"
            ),
            "usable_for_design": False,
            "k_geom_target_femm": k_target,
            "abs_error": abs_error,
            "signed_error": signed_error,
            "rel_error": rel_error,
            "rel_error_pct": rel_error_pct,
            "signed_z_score_vs_gpr_std": signed_z,
            "abs_z_score_vs_gpr_std": (abs(signed_z) if signed_z is not None else None),
            "within_2pct_tolerance": within_tol,
            "in_domain_large_deviation_current_gate": bool(in_domain and not within_tol),
            "marginal_gate_large_deviation": bool(marginal_in and femm_verified and not within_tol),
        },
        "point_verdict": verdict,
        "marginal_gate_verdict": marginal_verdict,
        "saved_gate_v018_artifact_matches": saved_gate_matches or [],
        "model_sha256": model_hashes["model.joblib"],
        "metadata_sha256": model_hashes["metadata.json"],
        "data_hash": meta.get("data_hash"),
        "loaded_read_only": True,
        "refit": False,
    }


def _trim_support(support: Any) -> dict[str, Any]:
    if not isinstance(support, dict):
        return {}
    keys = (
        "schema_version",
        "rule",
        "max_n_rows_degenerate",
        "support_available",
        "n_training_rows",
        "n_parsed_rows",
        "n_unparsed_rows",
        "degenerate_staggered_joint_supported",
        "degenerate_staggered_training_row_count",
        "source",
        "observed_pattern_n_rows",
        "observed_patterns",
        "pattern_support",
        "constraints",
        "active_rules",
    )
    return {k: support[k] for k in keys if k in support}


# ---------------------------------------------------------------------------
# Markdown report
# ---------------------------------------------------------------------------


def build_markdown(payload: dict[str, Any]) -> str:
    census = payload["db_readonly_census"]
    gate = payload["gate_versions"]
    crit = payload["pre_registered_criteria"]
    designs = payload["designs"]
    summary = payload["summary"]
    clean = payload["raw_cleanup"]
    integ = payload["integrity"]
    fs = summary["family_summary"]
    r1a = summary["r1_staggered_degenerate_analysis"]
    r4a = summary["r4_staggered_ood_analysis"]
    lines = [
        "# V0.1.8 多族独立 FEMM 验证数据与冻结 v003 观察检查",
        "",
        f"- 检查 ID：`{payload['check_id']}`；状态：**{payload['status']}**（子类 `{payload['status_subtype']}`）；硬件状态：`{payload['hardware_status']}`",
        f"- 运行时间（UTC）：{payload['created_at_utc']} → {payload['finished_at_utc']}",
        "- 性质：**仅观察（observation-only）**；**不是官方 VERIFY2**；**不关闭 KI-14**；不修改 v003 official evaluation/metrics、不重训/refit、不写主 DB、不授权任何发布/制造。",
        f"- 模型：`{MODEL_ID}` `{MODEL_VERSION}`（只读加载；`model.joblib` SHA-256 `{gate['v003_model']['model_sha256']}`，`metadata.json` SHA-256 `{gate['v003_model']['metadata_sha256']}`，data_hash `{gate['v003_model']['data_hash']}`；前后一致={integ['model_files_unchanged']}）。",
        f"- 适用域门禁版本：`domain.py` 快照 SHA-256 `{gate['domain_gate_code']['sha256_at_import']}`（engine `{gate['domain_gate_code']['engine_used']}`，运行期间文件变化={gate['domain_gate_code']['changed_during_run']}）；保存的 `domain_gate_general_support_v018.json` 存在={gate['saved_gate_artifact_v018_at_start']['exists']}（只读优先引用其门禁元数据"
        + (
            f"，SHA-256 `{gate['saved_gate_artifact_v018_at_start'].get('sha256')}`，状态 `{gate['saved_gate_artifact_v018_at_start'].get('status')}`，其 `module_sha256_at_generation` 与本次快照一致={gate['saved_gate_artifact_v018_at_start'].get('rule_module_hash_matches_snapshot')}"
            if gate["saved_gate_artifact_v018_at_start"].get("exists")
            else ""
        )
        + "；逐点域判定由上述代码快照计算）。",
        "",
        "## 1. 结论摘要",
        "",
        f"- **总体判定：`{payload['status']}` / `{payload['status_subtype']}`**（仅描述本次 10 个新物理设计上的真实 FEMM 求解、完整性、清理与冻结 v003 在当前门禁下的行为；不是模型/硬件发布）。",
    ]
    for reason in payload["status_reasons"]:
        lines.append(f"- {reason}")
    lines += [
        f"- 判据（FEMM 求解前固定）：{crit['in_domain_rule']}；域内相对误差容限 **{crit['in_domain_relative_error_tolerance']*100:.1f}%**（{crit['tolerance_rationale']}）。",
        "",
        "## 2. 数据库只读 census 与设计唯一性",
        "",
        f"- 主 DB `{census['db_path_relative']}` 以 `{census['opened_mode']}` 只读打开；全部 {census['all_samples_total']} 条样本（其中 L2 PASSED FEMM {census['l2_passed_femm_rows_total']} 条、非 L2 {census['non_l2_samples_total']} 条）；SHA-256 前后一致={census['unchanged']}（`{census['sha256_before']}`）。",
        f"- L2 按 split：`{census['l2_by_split']}`；按族：`{census['l2_family_counts']}`；训练 id 数={census['training_sample_ids_count']}（=FIT+VAL：{census['training_ids_equal_FIT_plus_VAL']}）；训练族 `{census['training_groups_metadata']}`，TEST 族 `{census['test_groups_metadata']}`，VERIFY/VERIFY2 族 `{census['verify_groups_from_db']}`/`{census['verify2_groups_from_db']}`。",
        f"- 另与 v015/v016/v017 已存检查的 {payload['historical_reference']['total_designs']} 个设计（v015=1, v016=3, v017=5）按物理设计哈希与孔位布局签名逐一比对；库内已有 r1_rect 的 (n_cols,px) 组合、r2_rect/r3_rect 网格点、r3_staggered 14 个点以及 v015 的 4x2 1.0x1.0 均被避开。",
        "",
        "| 点 | 族 | pattern / n_rows×n_cols (N) | pitch_x × pitch_y (mm) | 角色 | 物理设计哈希 | 孔位签名 | DB 物理/孔位匹配 | 历史检查匹配 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        p = d["params"]
        u = d["uniqueness"]
        lines.append(
            f"| {d['point_id']} | `{d['family']}` | `{p['pattern']}` {p['n_rows']}×{p['n_cols']} ({p['n_vias']}) | "
            f"{p['pitch_x_mm']} × {p['pitch_y_mm']} | {d['role']} | `{d['physical_design_hash']}` | `{d['hole_layout_signature']}` | "
            f"{u['db_physical_design_matches']} / {u['db_geometry_layout_matches']} | {u['matches_v015_v016_v017']} |"
        )
    lines += [
        "",
        f"- 唯一性：{payload['uniqueness_summary']['note']}",
        f"- 固定原始参数（`RAW_DOMAIN_PARAMS` 其余 8 项固定，均与 v003 训练固定值一致）：`{payload['fixed_raw_params']}`；每点皆记录完整 13 个原始参数（含 pattern）+ n_vias。几何合法性全部通过（孔间铜桥 >= 0.20 mm、阵列+孔径+0.2 mm 余量 <= pad_width、inlet/edge 余量、孔数=N、layout 公式与错位规则；详见 JSON `geometry_validation.checks`）。",
        "",
        "## 3. 真实 FEMM 目标（L2 2-D DC current-flow，1 A，mesh 0.15 mm，arc 12°）",
        "",
        f"- 计时：总 FEMM 求解耗时 {payload['run_timing']['total_femm_elapsed_s']:.3f} s（时间盒 {TIME_BOX_S:g} s，within_time_box={payload['run_timing']['within_time_box']}）；`FemmSession` 内置跨进程锁等待 {payload['run_timing']['lock_wait_s']:.3f} s；单次 session 完成全部点。",
        "",
        "| 点 | 族 | 求解状态 | K_geom,total | K_geom,sheet | sharing | p_sheet (W) | R_total_eff (Ω) | I_in (A) | ΣI_via (A) | 电流残差 | KCL 残差 | nodes / elements | 耗时 (s) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        ft = d["femm"]
        if ft.get("status") != "VERIFIED_LIVE_DC":
            lines.append(
                f"| {d['point_id']} | `{d['family']}` | `{ft.get('status')}` / `{ft.get('solver_status')}` | — | — | — | — | — | — | — | — | — | — | {ft.get('elapsed_s', 0):.3f} |"
            )
            continue
        m = ft["metrics"]
        mesh = ft["mesh"]
        lines.append(
            f"| {d['point_id']} | `{d['family']}` | `{ft['solver_status']}`/conv={ft['converged']} → `{ft['status']}` | **{m['geometry_factor_total']:.9f}** | {m['geometry_factor_sheet']:.9f} | "
            f"{m['sharing_factor']:.6f} | {m['p_sheet_w']:.6e} | {m['r_total_eff_ohm']:.6e} | {m['i_in_a']:.9f} | {m['sum_via_current_a']:.9f} | "
            f"{m['i_in_residual_rel']:.2e} | {m['kcl_via_residual_rel']:.2e} | {mesh['reported_nodes']} / {mesh['reported_elements']} | {ft['elapsed_s']:.3f} |"
        )
    lines += [
        "",
        "详细 FEMM 设置：f=0 Hz，depth=0.035 mm，σ=58004640.37 S/m（ρ_eff=1.724e-8 Ω·m，T=20 °C），via 壁固定 0 V，inlet 规定总电流 1 A；`status=PASSED/converged` 表示线性求解完成且电流平衡/KCL<1e-5；此检查每点仅用默认单网格，不做多级网格收敛验证（历史 v003 训练数据由同一适配器同设置生成）。",
        "",
        "## 4. 冻结 v003 逐点评估（只读、未 refit）与门禁判定",
        "",
        "| 点 | 族 | feature in / outside_z / outside_features | raw in / outside | joint in / outside | 综合 in_domain / 决策 | 前 V0.1.7 边际域 (feature∧raw) |",
        "|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        ev = d["v003_eval"]
        fd = ev["feature_domain"]
        rd = ev["raw_param_domain"]
        jd = ev["joint_feature_domain"]
        lines.append(
            f"| {d['point_id']} | `{d['family']}` | `{fd['in_domain']}` / {fd['outside_z']:.4f} / `{fd['outside_features']}` | "
            f"`{rd['in_domain']}` / `{rd['outside']}` | `{jd['in_domain']}` / `{jd['outside']}` | `{ev['in_domain']}` / `{ev['decision']}` | `{ev['marginal_feature_raw_in_domain']}` |"
        )
    lines += [
        "",
        "| 点 | K_pred | std | would_be_used | K_target (FEMM) | 误差 (pred−target) | abs err | rel err (%) | z | ≤2% 容限 | 当前门禁判定 | 前 V0.1.7 边际门禁判定（仅观察） |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in designs:
        ev = d["v003_eval"]
        hp = ev["hard_prediction"]
        if hp["k_geom_target_femm"] is None:
            lines.append(
                f"| {d['point_id']} | {hp['k_geom_pred']:.9f} | {hp['k_geom_std']:.9f} | {hp['would_be_used']} | — | — | — | — | — | {hp['within_2pct_tolerance']} | `{ev['point_verdict']}` | `{ev['marginal_gate_verdict']}` |"
            )
            continue
        lines.append(
            f"| {d['point_id']} | {hp['k_geom_pred']:.9f} | {hp['k_geom_std']:.9f} | **{hp['would_be_used']}** | {hp['k_geom_target_femm']:.9f} | "
            f"{hp['signed_error']:+.9f} | {hp['abs_error']:.9f} | **{hp['rel_error_pct']:.4f}%** | {hp['signed_z_score_vs_gpr_std']:+.3f} | "
            f"{hp['within_2pct_tolerance']} | `{ev['point_verdict']}` | `{ev['marginal_gate_verdict']}` |"
        )
    lines += [
        "",
        f"- `joint_feature_support`（从 v003 训练行推断，v003 metadata 无该字段）：`{json.dumps(gate['v003_model']['joint_feature_support'], ensure_ascii=False)}`。",
        f"- 规则：{crit['joint_feature_rule']}。前 V0.1.7 边际门禁判定仅把 feature 盒 ∧ raw 盒的结果列出，用来显示退化 `r1_staggered` 在旧门禁下会被误接纳；当前门禁判定才是 v003 实际 fallback 决策依据。",
        "",
        "## 5. 按族汇总（观测统计，非官方指标）",
        "",
        "| 族 | 点数 | FEM 成功 | feature/raw/joint in | 当前门禁 in_domain (覆盖率) | 边际域 in (覆盖率) | 平均 rel err (%) | 最大 rel err (%) | ≤2% 点数 | 当前门禁大偏差点 | 边际门禁大偏差点 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for fam, row in fs.items():
        lines.append(
            f"| `{fam}` | {row['n_points']} | {row['n_femm_verified']} | {row['n_feature_in_domain']}/{row['n_raw_param_in_domain']}/{row['n_joint_feature_in_domain']} | "
            f"{row['n_in_domain_current_gate']} ({row['domain_coverage_current_gate']*100:.0f}%) | {row['n_marginal_feature_raw_in_domain']} ({row['marginal_domain_coverage']*100:.0f}%) | "
            f"{row['mean_rel_error_pct']:.4f} | {row['max_rel_error_pct']:.4f} | {row['n_within_2pct_tolerance']}/{row['n_points']} | `{row['in_domain_large_deviation_points_current_gate']}` | `{row['marginal_large_deviation_points_pre_v017_gate']}` |"
        )
    m_all = summary["metrics_all_femm_verified_points"] or {}
    m_in = summary["metrics_in_domain_current_gate"] or {}
    m_marg = summary["metrics_marginal_in_domain_points"] or {}
    lines += [
        "",
        f"- 全部 FEM 成功点（n={m_all.get('n', 0)}，含 OOD 硬预测仅作观察）：R²={m_all.get('r2', float('nan')):.6f}，MAPE={m_all.get('mape_pct', float('nan')):.4f}%，MAE={m_all.get('mae', float('nan')):.6f}，max rel err={summary['max_rel_error_pct']:.4f}%（{summary['max_rel_error_point']}）。",
        f"- 当前门禁 in-domain 点（n={m_in.get('n', 0)}）：R²={m_in.get('r2', float('nan')):.6f}，MAPE={m_in.get('mape_pct', float('nan')):.4f}%，max rel err={m_in.get('max_abs_rel_error_pct', float('nan')):.4f}%；域覆盖率={summary['domain_coverage_current_gate']*100:.1f}%。",
        f"- 前 V0.1.7 边际域 in-domain 点（n={m_marg.get('n', 0)}）：R²={m_marg.get('r2', float('nan')):.6f}，MAPE={m_marg.get('mape_pct', float('nan')):.4f}%，max rel err={m_marg.get('max_abs_rel_error_pct', float('nan')):.4f}%（仅用于 KI-14 观察）。",
        "",
        "### 5.1 退化 `r1_staggered`（n_rows=1）新大偏差证据",
        "",
        f"- 点数={r1a['n_points']}，FEM 成功={r1a['n_femm_verified']}；位于 raw∧feature 边际域内={r1a['marginal_in_domain_count']}/{r1a['n_points']}（outside_z=0）；当前门禁联合特征拒识={r1a['current_gate_in_domain_count']==0}（outside 原因 `{r1a['joint_outside_reasons']}`，点 `{r1a['current_gate_ood_rejected_points']}`）。",
        f"- 硬预测相对误差：平均 {r1a['mean_rel_error_pct']:.4f}%，最大 {r1a['max_rel_error_pct']:.4f}%；全部 signed error > 0（K_pred 高估 K_target）={r1a['all_signed_errors_positive_pred_minus_target']}。",
        f"- **是否发现新大偏差证据（>2% 容限）**：**{r1a['new_large_deviation_evidence_on_degenerate_r1_staggered']}**；点 `{r1a['marginal_large_deviation_points_pre_v017_gate']}` 在旧边际门禁下会被判 in-domain 并触发大偏差；当前门禁下它们为 `OOD_REJECTED`（would_be_used=False），当前门禁大偏差点={r1a['current_gate_large_deviation_points']}。",
        f"- 结论：v003 在退化 `r1_staggered` 上的精度问题得到**新的独立真实 FEMM 证据**（与 v016 P1/P2 同向）；当前门禁（`{gate['v003_model']['joint_feature_support'].get('rule', crit['joint_feature_rule'])}`）在本次新点上按预期将其拒识并 fallback 到真实仿真。KI-14 仍 **OPEN**，本检查不关闭 KI-14，也不修改 v003 或重训。",
        "",
        "### 5.2 未见非退化族 `r4_staggered`（n_rows=4）OOD 拒识",
        "",
        f"- 点数={r4a['n_points']}，FEM 成功={r4a['n_femm_verified']}；同时被 feature 盒（outside_features=n_rows）与 raw 盒（outside=n_rows）拒识的点：`{r4a['rejected_by_feature_and_raw_points']}`（全部={r4a['all_rejected_by_feature_and_raw']}）。",
        f"- 硬预测相对误差（仅观察，would_be_used=False）：`{r4a['hard_prediction_rel_error_pct_observation_only']}`。",
        "",
        "### 5.3 域内对照族 `r2_rect` / `r3_rect`（盒内未见组合）",
        "",
        "- 见上表与逐点表：feature/raw/joint 均为 in-domain 的点按冻结 v003 给出 would_be_used=True 的硬预测；若其相对误差超过 2% 容限，则会在状态中如实记为当前门禁 `IN_DOMAIN_LARGE_DEVIATION` 并判 FAILED。",
        "",
        "## 6. 模型 / DB / 历史 artifact 完整性与未改动声明",
        "",
        f"- 冻结 v003 文件（只读加载，未 refit）：`model.joblib` `{integ['model_files']['model.joblib']['sha256_before']}`，`metadata.json` `{integ['model_files']['metadata.json']['sha256_before']}`；前后一致={integ['model_files_unchanged']}。",
        f"- 官方评估文件（只读引用，未修改）：前后一致={integ['official_evaluation_files_unchanged']}；`official_metrics_modified={integ['official_metrics_modified']}`。",
        f"- 历史检查 artifact（v015/v016/v017 JSON）：前后一致={integ['historical_artifacts_unchanged']}。",
        f"- 主 DB：`ro&immutable=1` 只读，SHA-256 前后一致={integ['db_unchanged']}（`{integ['db']['sha256_before']}`，size={integ['db']['size_after']}）；`main_db_written={integ['main_db_written']}`、`training_data_changed={integ['training_data_changed']}`、`model_retrained_or_refit={integ['model_retrained_or_refit']}`、`model_status_changed={integ['model_status_changed']}`。DB 只读记录的 v003 状态仍为 `{integ['v003_model_status_in_db_readonly']}`（本检查不做晋级/回滚）。",
        "",
        "## 7. 临时 raw 文件清理清单",
        "",
        f"- `{clean['raw_dir']}`：{clean['total_files']} 个文件，共 **{clean['total_bytes']}** bytes；已删除={clean['deleted']}；清理后目录仍存在={clean['directory_exists_after_cleanup']}（{clean['deleted_at_utc']}）。",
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


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    created_at = now_utc()
    t_wall0 = time.perf_counter()
    pre_model_hashes = {
        "model.joblib": sha256_file(MODEL_DIR / "model.joblib"),
        "metadata.json": sha256_file(MODEL_DIR / "metadata.json"),
    }
    pre_official_hashes = {name: sha256_file(path) for name, path in OFFICIAL_EVAL_FILES.items()}
    pre_hist_hashes = {name: sha256_file(path) for name, path in HISTORICAL_ARTIFACTS.items()}
    db_stat_before = DB_PATH.stat()
    db_hash_before = sha256_file(DB_PATH)

    gate = load_domain_gate_snapshot()
    saved_gate_start, saved_gate_data = inspect_saved_gate_v018(gate["sha256_at_import"])

    model, meta = load_predictor(MODEL_DIR)
    feature_names = list(meta["feature_names"])
    if feature_names != FEATURE_NAMES:
        raise RuntimeError(f"unexpected feature order in v003 metadata: {feature_names}")
    ad = meta.get("applicability_domain") or {}
    outside_z_limit = float(ad.get("outside_z_limit", 1.0))
    raw_tol = float(meta.get("raw_param_abs_tol", ad.get("raw_param_abs_tol", 1e-9)))
    if gate["module"] is not None:
        raw_tol = float(gate["module"].raw_param_tolerance_from_meta(meta))

    db_read = read_db_readonly()
    db_rows = db_read["l2_rows"]
    all_samples = db_read["all_samples"]
    census_base = build_census(db_rows, all_samples, meta, db_read["models_table"])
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
    raw_domain = (
        gate["module"].resolve_raw_param_domain(meta, train_params)
        if gate["module"] is not None
        else {
            name: {"min": float(meta["raw_param_domain"][name]["min"]), "max": float(meta["raw_param_domain"][name]["max"])}
            for name in meta["raw_param_domain"]
        }
    )
    bounds_match = True
    for i, name in enumerate(feature_names):
        lo_meta = float(ad["feature_min"][name])
        hi_meta = float(ad["feature_max"][name])
        if abs(lo_meta - float(X_train[:, i].min())) > 1e-9 or abs(hi_meta - float(X_train[:, i].max())) > 1e-9:
            bounds_match = False
    if not bounds_match:
        raise RuntimeError("v003 metadata feature bounds do not match reconstructed training matrix")

    # Build all coupons/params, validate geometry, and check uniqueness BEFORE FEMM.
    built: list[dict[str, Any]] = []
    for spec in POINT_SPECS:
        coupon = build_coupon(spec)
        params = query_params(coupon)
        geom = geometry_validation(coupon)
        if not geom["all_geometry_checks_pass"]:
            raise RuntimeError(f"{spec['point_id']} geometry validation failed: {geom['checks']}")
        if family_id(params) != spec["family"]:
            raise RuntimeError(f"family mismatch for {spec['point_id']}: {family_id(params)} != {spec['family']}")
        echo = normalized_params_echo(coupon)
        for k, v in echo.items():
            if k not in params:
                raise RuntimeError(f"param echo key {k} missing from query params")
            if isinstance(v, float):
                if abs(float(params[k]) - float(v)) > 1e-9:
                    raise RuntimeError(f"param echo mismatch {spec['point_id']} {k}: {params[k]} vs {v}")
            elif params[k] != v:
                raise RuntimeError(f"param echo mismatch {spec['point_id']} {k}: {params[k]} vs {v}")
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

    all_sample_hashes: dict[str, list[str]] = {}
    for s in all_samples:
        h = _sample_hash_or_none(s["params"])
        if h:
            all_sample_hashes.setdefault(h, []).append(s["sample_id"])
    l2_hashes: dict[str, list[str]] = {}
    l2_layout_sigs: dict[str, list[str]] = {}
    for r in db_rows:
        try:
            h = physical_design_hash(r["params"])
        except Exception:
            continue
        l2_hashes.setdefault(h, []).append(r["sample_id"])
        try:
            l2_layout_sigs.setdefault(layout_signature(layout_for_params(r["params"])), []).append(r["sample_id"])
        except Exception:
            pass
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
        b["uniqueness"] = {
            "db_physical_design_matches": sorted(l2_hashes.get(b["design_hash"], [])),
            "db_geometry_layout_matches": sorted(l2_layout_sigs.get(b["layout_sig"], [])),
            "db_all_sample_physical_design_matches": sorted(all_sample_hashes.get(b["design_hash"], [])),
            "matches_v015_v016_v017": sorted(
                art_hash_map.get(b["design_hash"], []) + art_sig_map.get(b["layout_sig"], [])
            ),
            "unique_physical_design_vs_db": not l2_hashes.get(b["design_hash"]),
            "unique_hole_layout_vs_db": not l2_layout_sigs.get(b["layout_sig"]),
            "unique_vs_all_db_samples": not all_sample_hashes.get(b["design_hash"]),
            "unique_vs_v015_v016_v017": (
                not art_hash_map.get(b["design_hash"]) and not art_sig_map.get(b["layout_sig"])
            ),
            "unique_among_v018_points": True,
            "family_in_training_groups": fam in (meta.get("training_groups") or []),
            "family_in_test_groups": fam in (meta.get("test_groups") or []),
            "family_in_any_v003_train_or_eval_split": fam in census_base["families_in_any_v003_train_or_eval_split"],
        }
    if len({b["design_hash"] for b in built}) != len(built) or len({b["layout_sig"] for b in built}) != len(built):
        raise RuntimeError("v018 point designs are not mutually unique")
    if not all(
        b["uniqueness"]["unique_physical_design_vs_db"]
        and b["uniqueness"]["unique_hole_layout_vs_db"]
        and b["uniqueness"]["unique_vs_all_db_samples"]
        and b["uniqueness"]["unique_vs_v015_v016_v017"]
        for b in built
    ):
        raise RuntimeError("v018 designs overlap existing DB/artifact designs")
    uniqueness_summary = {
        "all_points_unique_physical_hash_vs_db": all(b["uniqueness"]["unique_physical_design_vs_db"] for b in built),
        "all_points_unique_hole_layout_vs_db": all(b["uniqueness"]["unique_hole_layout_vs_db"] for b in built),
        "all_points_unique_vs_all_82_db_samples_by_hash": all(b["uniqueness"]["unique_vs_all_db_samples"] for b in built),
        "all_points_unique_vs_v015_v016_v017_hashes_and_layouts": all(
            b["uniqueness"]["unique_vs_v015_v016_v017"] for b in built
        ),
        "all_points_mutually_unique_hash_and_layout": True,
        "note": (
            "Each of the 10 points was checked BEFORE any FEMM run against (a) all 58 PASSED L2 FEMM rows in "
            "the main DB by physical_design_hash and 2-D hole-layout signature (Lx, Wy, depth, hole x/y, "
            "pattern-label free), (b) all 82 DB samples by physical_design_hash (24 non-L2 L1_DOWELL rows "
            "carry no coupon geometry), and (c) the 9 stored v015/v016/v017 designs by both hash and hole-layout "
            "signature. All 10 are unique on every check and mutually distinct."
        ),
    }

    # Gate evaluation for all points (read-only model + read-only gate snapshot).
    X_q_all = np.array(
        [[float(x) for x in feature_vector(b["params"], feature_names)] for b in built],
        dtype=float,
    )
    domain_full = evaluate_gate_point(
        gate,
        meta,
        X_train,
        feature_names,
        train_params,
        raw_domain,
        raw_tol,
        outside_z_limit,
        [b["params"] for b in built],
        X_q_all,
    )
    joint_support_full = domain_full.get("joint_feature_support") or {}
    joint_rule = str(domain_full.get("joint_feature_rule", joint_support_full.get("rule", "")))

    # Real FEMM solves in ONE FemmSession (built-in cross-process lock), time-boxed.
    env = femm_environment()
    if RAW_DIR.exists() and any(RAW_DIR.iterdir()):
        raise FileExistsError("refusing to run: v018 raw temp dir already exists and is not empty")
    femm_results: dict[str, dict[str, Any]] = {}
    total_femm_elapsed = 0.0
    lock_wait_s = 0.0
    session_error: str | None = None
    try:
        t_lock0 = time.perf_counter()
        with FemmSession() as session:
            lock_wait_s = time.perf_counter() - t_lock0
            for b in built:
                pid = b["spec"]["point_id"]
                if total_femm_elapsed >= TIME_BOX_S:
                    femm_results[pid] = failed_femm_record(
                        f"TIME_BOX_SKIPPED: cumulative FEMM time {total_femm_elapsed:.3f}s >= {TIME_BOX_S:g}s"
                    )
                    femm_results[pid]["status"] = "SKIPPED_TIME_BOX"
                    continue
                ft = run_femm_point(b["coupon"], RAW_DIR, session, env)
                total_femm_elapsed += float(ft.get("elapsed_s", 0.0))
                femm_results[pid] = ft
    except Exception as exc:
        session_error = _sanitize_text(repr(exc))
        for b in built:
            pid = b["spec"]["point_id"]
            if pid not in femm_results:
                femm_results[pid] = failed_femm_record(f"FEMM_SESSION_ERROR: {session_error}")
    finally:
        raw_cleanup = cleanup_raw_dir(RAW_DIR)

    by_point_cleanup: dict[str, dict[str, Any]] = {}
    for b in built:
        cid = b["spec"]["coupon_id"]
        fs = [f for f in raw_cleanup["files"] if f["path"].startswith(cid + ".")]
        by_point_cleanup[b["spec"]["point_id"]] = {
            "files": len(fs),
            "bytes": int(sum(f["size_bytes"] for f in fs)),
            "file_names": [f["path"] for f in fs],
        }
    raw_cleanup["by_point"] = by_point_cleanup

    # Build per-point artifacts and evaluate v003 read-only.
    designs_out: list[dict[str, Any]] = []
    for idx, b in enumerate(built):
        spec = b["spec"]
        p = b["params"]
        ft = femm_results[spec["point_id"]]
        k_target = (
            float(ft["metrics"]["geometry_factor_total"])
            if ft.get("status") == "VERIFIED_LIVE_DC" and "metrics" in ft
            else None
        )
        femm_verified = bool(ft.get("status") == "VERIFIED_LIVE_DC")
        domain_row = {
            "feature_in_domain": bool(domain_full["feature_in_domain"][idx]),
            "outside_z": float(domain_full["outside_z"][idx]),
            "outside_z_limit": float(domain_full.get("outside_z_limit", outside_z_limit)),
            "outside_features": list(domain_full["outside_features"][idx]),
            "outside_feature_details": _outside_feature_details(
                domain_full, feature_names, idx, X_q_all[idx]
            ),
            "n_training_samples_used": len(train_params),
            "raw_param_in_domain": bool(domain_full["raw_param_in_domain"][idx]),
            "raw_param_outside": list(domain_full["raw_param_outside"][idx]),
            "raw_param_details": dict(
                (domain_full.get("raw_param_details") or [{} for _ in built])[idx]
            ),
            "raw_param_abs_tol": float(domain_full.get("raw_param_abs_tol", raw_tol)),
            "joint_feature_in_domain": (
                bool(domain_full["joint_feature_in_domain"][idx])
                if "joint_feature_in_domain" in domain_full
                else None
            ),
            "joint_feature_outside": list(
                (domain_full.get("joint_feature_outside") or [[] for _ in built])[idx]
            ),
            "joint_feature_details": dict(
                (domain_full.get("joint_feature_details") or [{} for _ in built])[idx]
            ),
            "in_domain": bool(domain_full["in_domain"][idx]),
        }
        saved_matches = find_saved_gate_matches(saved_gate_data, b["design_hash"], spec["coupon_id"])
        ev = build_v003_eval(
            p,
            feature_names=feature_names,
            model=model,
            meta=meta,
            domain_row=domain_row,
            k_target=k_target,
            femm_verified=femm_verified,
            model_hashes=pre_model_hashes,
            bounds_match=bounds_match,
            saved_gate_matches=saved_matches,
        )
        designs_out.append(
            {
                "point_id": spec["point_id"],
                "role": spec["role"],
                "family": spec["family"],
                "degenerate_staggering": bool(spec["degenerate"]),
                "coupon_id": spec["coupon_id"],
                "params": p,
                "rationale": spec["rationale"],
                "physical_design_hash": b["design_hash"],
                "hole_layout_signature": b["layout_sig"],
                "uniqueness": b["uniqueness"],
                "geometry_validation": b["geom"],
                "femm": ft,
                "v003_eval": ev,
            }
        )

    post_model_hashes = {
        "model.joblib": sha256_file(MODEL_DIR / "model.joblib"),
        "metadata.json": sha256_file(MODEL_DIR / "metadata.json"),
    }
    post_official_hashes = {name: sha256_file(path) for name, path in OFFICIAL_EVAL_FILES.items()}
    post_hist_hashes = {name: sha256_file(path) for name, path in HISTORICAL_ARTIFACTS.items()}
    db_stat_after = DB_PATH.stat()
    db_hash_after = sha256_file(DB_PATH)
    domain_sha_end = sha256_file(DOMAIN_PY) if DOMAIN_PY.exists() else None
    saved_gate_end, _ = inspect_saved_gate_v018(gate["sha256_at_import"])

    model_files_unchanged = bool(pre_model_hashes == post_model_hashes)
    official_evaluation_files_unchanged = bool(pre_official_hashes == post_official_hashes)
    historical_artifacts_unchanged = bool(pre_hist_hashes == post_hist_hashes)
    db_unchanged = bool(
        db_hash_before == db_hash_after
        and db_stat_before.st_size == db_stat_after.st_size
        and db_stat_before.st_mtime_ns == db_stat_after.st_mtime_ns
    )
    within_time_box = bool(total_femm_elapsed <= TIME_BOX_S)
    total_wall_elapsed = time.perf_counter() - t_wall0

    census = dict(census_base)
    census.update(
        {
            "sha256_before": db_hash_before,
            "sha256_after": db_hash_after,
            "size_bytes_before": int(db_stat_before.st_size),
            "size_bytes_after": int(db_stat_after.st_size),
            "mtime_ns_before": int(db_stat_before.st_mtime_ns),
            "mtime_ns_after": int(db_stat_after.st_mtime_ns),
            "unchanged": db_unchanged,
        }
    )

    verdicts = [d["v003_eval"]["point_verdict"] for d in designs_out]
    integrity_ok = bool(
        model_files_unchanged
        and official_evaluation_files_unchanged
        and historical_artifacts_unchanged
        and db_unchanged
        and bounds_match
    )
    cleanup_ok = bool(raw_cleanup["deleted"] and not RAW_DIR.exists())
    status, status_subtype = overall_status(verdicts, integrity_ok=integrity_ok, cleanup_ok=cleanup_ok)
    summary = summarize_observations(designs_out)
    fs = summary["family_summary"]
    r1a = summary["r1_staggered_degenerate_analysis"]
    r4a = summary["r4_staggered_ood_analysis"]

    status_reasons: list[str] = []
    for d in designs_out:
        ev = d["v003_eval"]
        hp = ev["hard_prediction"]
        p = d["params"]
        tag = f"{d['point_id']}（`{d['family']}`，{p['n_rows']}×{p['n_cols']} `{p['pattern']}`，pitch {p['pitch_x_mm']}×{p['pitch_y_mm']} mm）"
        if ev["point_verdict"] == "FEMM_FAILED":
            status_reasons.append(f"{tag} 真实 FEMM 求解失败/未验证：{d['femm'].get('error')}")
        elif ev["point_verdict"] == "IN_DOMAIN_LARGE_DEVIATION":
            status_reasons.append(
                f"{tag} 在当前门禁下 in_domain=True（would_be_used=True），K_pred={hp['k_geom_pred']:.6f}±{hp['k_geom_std']:.6f} vs "
                f"K_femm={hp['k_geom_target_femm']:.6f}，相对误差 {hp['rel_error_pct']:.4f}% > 2.0% → 当前门禁域内大偏差（门禁漏洞/FAILED）。"
            )
        elif ev["point_verdict"] == "IN_DOMAIN_PASS":
            status_reasons.append(
                f"{tag} 在当前门禁下 in_domain=True，K_pred={hp['k_geom_pred']:.6f}±{hp['k_geom_std']:.6f} vs K_femm={hp['k_geom_target_femm']:.6f}，"
                f"相对误差 {hp['rel_error_pct']:.4f}% ≤ 2.0% → IN_DOMAIN_PASS。"
            )
        elif ev["point_verdict"] == "OOD_REJECTED":
            why = []
            if not ev["feature_domain"]["in_domain"]:
                why.append(f"feature out {ev['feature_domain']['outside_features']}")
            if not ev["raw_param_domain"]["in_domain"]:
                why.append(f"raw out {ev['raw_param_domain']['outside']}")
            if ev["joint_feature_domain"]["in_domain"] is False:
                why.append(f"joint out {ev['joint_feature_domain']['outside']}")
            status_reasons.append(
                f"{tag} 当前门禁 OOD 拒识（{'；'.join(why)}）→ fallback_to_real_simulation=True，would_be_used=False；"
                f"硬预测仅观察：K_pred={hp['k_geom_pred']:.6f}±{hp['k_geom_std']:.6f} vs K_femm={hp['k_geom_target_femm']}，"
                f"相对误差 {hp['rel_error_pct'] if hp['rel_error_pct'] is None else round(hp['rel_error_pct'], 4)}%。"
            )
    if r1a["new_large_deviation_evidence_on_degenerate_r1_staggered"]:
        status_reasons.append(
            f"退化 `r1_staggered`（n_rows=1）新大偏差证据：{len(r1a['marginal_large_deviation_points_pre_v017_gate'])}/{r1a['n_points']} 点 "
            f"（{r1a['marginal_large_deviation_points_pre_v017_gate']}）在旧边际门禁（feature∧raw 盒）下会被接纳，硬预测相对误差平均 {r1a['mean_rel_error_pct']:.4f}%、"
            f"最大 {r1a['max_rel_error_pct']:.4f}%（全部高估 K_target={r1a['all_signed_errors_positive_pred_minus_target']}），超过 2.0% 容限；"
            f"当前门禁（联合特征支持）已将其全部拒识为 OOD_REJECTED，因此当前门禁下无新门禁漏洞（no new gate loophole），但 KI-14 仍 OPEN、v003 在该联合特征上的精度缺陷被新数据再次确认。"
        )
    else:
        status_reasons.append(
            "退化 `r1_staggered`（n_rows=1）点上本次未观察到硬预测相对误差 > 2.0% 的新大偏差证据（不等于 KI-14 关闭）。"
        )
    if r4a["all_rejected_by_feature_and_raw"]:
        status_reasons.append(
            f"未见非退化族 `r4_staggered`（n_rows=4，n={r4a['n_points']}）均同时被 feature 盒与 raw 盒拒识（OOD_REJECTED，fallback）；"
            f"硬预测相对误差仅观察：{ {k: round(v, 4) if v is not None else None for k, v in r4a['hard_prediction_rel_error_pct_observation_only'].items()} }%。"
        )
    status_reasons.append(
        "真实 FEMM 求解汇总：" + "；".join(
            f"{d['point_id']} `{d['femm'].get('status')}`"
            + (
                f" (i_in_res={d['femm']['metrics']['i_in_residual_rel']:.3g}, kcl_res={d['femm']['metrics']['kcl_via_residual_rel']:.3g}, "
                f"nodes={d['femm']['mesh']['reported_nodes']})"
                if d["femm"].get("status") == "VERIFIED_LIVE_DC"
                else f" ({d['femm'].get('error')})"
            )
            for d in designs_out
        ) + "。"
    )
    status_reasons.append(
        f"观测汇总（非官方 VERIFY2）：n={summary['n_points']}，FEM 成功={summary['n_femm_verified']}，"
        f"当前门禁域覆盖率={summary['domain_coverage_current_gate']*100:.1f}%（{summary['n_in_domain_current_gate']}/{summary['n_points']}），"
        f"当前门禁 in-domain max rel err="
        + (
            f"{summary['metrics_in_domain_current_gate']['max_abs_rel_error_pct']:.4f}%"
            if summary["metrics_in_domain_current_gate"]
            else "n/a (0 in-domain)"
        )
        + f"；大偏差点（当前门禁）={summary['large_deviation_points_current_gate']}；"
        f"新大偏差证据（退化 r1_staggered，旧边际门禁观察）={r1a['new_large_deviation_evidence_on_degenerate_r1_staggered']}；"
        "本检查为 observation-only，不是官方 VERIFY2，不修改官方指标/模型/DB，不关闭 KI-14，不授权发布。"
    )
    status_reasons.append(
        f"原始临时文件已逐文件 SHA-256/大小登记并删除（{raw_cleanup['total_files']} 个文件，{raw_cleanup['total_bytes']} bytes；"
        f"删除后目录仍存在={raw_cleanup['directory_exists_after_cleanup']}）；v003 模型/官方 evaluation 文件/历史 v015-v017 artifact 哈希前后一致="
        f"{model_files_unchanged}/{official_evaluation_files_unchanged}/{historical_artifacts_unchanged}；主 DB 只读哈希前后一致={db_unchanged}。"
    )
    if not integrity_ok:
        status_reasons.append("完整性检查失败（模型/DB/历史 artifact/训练边界匹配存在变化），状态标为 FAILED。")
    if not cleanup_ok:
        status_reasons.append("临时 raw 清理未确认干净，状态标为 FAILED。")
    if not within_time_box:
        status_reasons.append(
            f"总 FEMM 求解耗时 {total_femm_elapsed:.3f}s 超过时间盒 {TIME_BOX_S:g}s（如实记录，within_time_box=False）。"
        )
    if session_error:
        status_reasons.append(f"FemmSession 异常：{session_error}")

    gate_versions = {
        "domain_gate_code": {
            "path_relative": "src/planarmag/experiments/domain.py",
            "sha256_at_import": gate["sha256_at_import"],
            "size_bytes_at_import": gate["size_bytes"],
            "sha256_at_end": domain_sha_end,
            "changed_during_run": bool(domain_sha_end != gate["sha256_at_import"]),
            "engine_used": gate["engine"],
            "fallback_reason": gate["fallback_reason"],
            "snapshot_read_errors": gate["snapshot_read_errors"],
            "joint_feature_rule": joint_rule,
            "joint_feature_active_rules": list(domain_full.get("joint_feature_active_rules") or []),
            "joint_feature_constraints": dict(domain_full.get("joint_feature_constraints") or {}),
            "note": (
                "domain.py was read once as bytes, hashed, compiled and executed in an isolated in-memory "
                "module (read-only; no repo file written). If another agent edited domain.py during this run, "
                "the import-time snapshot was used and changed_during_run/sha256_at_end record the difference. "
                "Any matching per-point record in the saved v018 gate artifact is attached per design."
            ),
        },
        "saved_gate_artifact_v018_at_start": saved_gate_start,
        "saved_gate_artifact_v018_at_end": saved_gate_end,
        "v003_model": {
            "model_id": MODEL_ID,
            "version": MODEL_VERSION,
            "model_type": meta.get("model_type"),
            "model_sha256": pre_model_hashes["model.joblib"],
            "metadata_sha256": pre_model_hashes["metadata.json"],
            "data_hash": meta.get("data_hash"),
            "feature_names": feature_names,
            "n_training_rows": len(train_params),
            "metadata_feature_bounds_match_training": bool(bounds_match),
            "outside_z_limit": outside_z_limit,
            "raw_param_abs_tol": raw_tol,
            "raw_param_domain": raw_domain,
            "joint_feature_support": _trim_support(joint_support_full),
            "loaded_read_only": True,
            "refit": False,
        },
    }

    integrity = {
        "model_files": {
            name: {
                "sha256_before": pre_model_hashes[name],
                "sha256_after": post_model_hashes[name],
                "unchanged": bool(pre_model_hashes[name] == post_model_hashes[name]),
            }
            for name in pre_model_hashes
        },
        "model_files_unchanged": model_files_unchanged,
        "official_evaluation_files": {
            name: {
                "sha256_before": pre_official_hashes[name],
                "sha256_after": post_official_hashes[name],
                "unchanged": bool(pre_official_hashes[name] == post_official_hashes[name]),
            }
            for name in pre_official_hashes
        },
        "official_evaluation_files_unchanged": official_evaluation_files_unchanged,
        "official_metrics_modified": False,
        "historical_artifacts": {
            name: {
                "sha256_before": pre_hist_hashes[name],
                "sha256_after": post_hist_hashes[name],
                "unchanged": bool(pre_hist_hashes[name] == post_hist_hashes[name]),
            }
            for name in pre_hist_hashes
        },
        "historical_artifacts_unchanged": historical_artifacts_unchanged,
        "db": {
            "path_relative": "databases/simulation_factory.sqlite",
            "sha256_before": db_hash_before,
            "sha256_after": db_hash_after,
            "size_before": int(db_stat_before.st_size),
            "size_after": int(db_stat_after.st_size),
            "mtime_ns_before": int(db_stat_before.st_mtime_ns),
            "mtime_ns_after": int(db_stat_after.st_mtime_ns),
            "unchanged": db_unchanged,
        },
        "db_unchanged": db_unchanged,
        "main_db_written": False,
        "training_data_changed": False,
        "model_retrained_or_refit": False,
        "model_status_changed": False,
        "v003_model_status_in_db_readonly": census["v003_models_table_readonly_status"],
    }

    historical_reference = {
        "source_artifacts": {
            "v015": "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json",
            "v016": "artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json",
            "v017": "artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json",
        },
        "design_counts": art_ref["design_counts"],
        "total_designs": art_ref["total_designs"],
        "total_hashes_checked": len(art_ref["hashes"]),
        "total_layout_signatures_checked": len(art_ref["layout_sigs"]),
        "stored_layout_signature_mismatches": art_ref["stored_layout_signature_mismatches"],
        "note": "Historical artifacts opened read-only for uniqueness reference; hashes before/after unchanged.",
    }

    pre_registered_criteria = {
        "femm_verified": (
            "solver_status PASSED, converged True, i_in_residual_rel < 1e-5, kcl_via_residual_rel < 1e-5, "
            "p_sheet_w >= 0, reported_nodes present, 3 raw files present; f=0 Hz, 1 A, temp 20 C, "
            "mesh 0.15 mm, arc 12 deg"
        ),
        "in_domain_rule_current_gate": (
            "feature 8-D box (outside_z <= 1.0) AND 12-parameter raw box (abs_tol 1e-9) AND joint-feature "
            "support from the snapshotted domain.py (current gate); in_domain = the AND of all three"
        ),
        "in_domain_rule": (
            "feature 8-D box (outside_z <= 1.0) AND 12-parameter raw box (abs_tol 1e-9) AND joint-feature "
            "support (current domain.py snapshot)"
        ),
        "joint_feature_rule": joint_rule,
        "marginal_gate_definition": "pre-V0.1.7 marginal gate = feature 8-D box AND raw box only (shown for KI-14 evidence only, not the active decision)",
        "in_domain_relative_error_tolerance": IN_DOMAIN_REL_TOL,
        "tolerance_rationale": TOLERANCE_RATIONALE,
        "point_rules": (
            "FEMM_FAILED if FEMM not verified; OOD_REJECTED if current in_domain=False (fallback, "
            "would_be_used=False, prediction observation-only); IN_DOMAIN_PASS if in_domain=True, FEMM verified "
            "and rel_error <= 2.0%; IN_DOMAIN_LARGE_DEVIATION (domain_gate_failure) if in_domain=True, FEMM "
            "verified and rel_error > 2.0%"
        ),
        "overall_rules": (
            "FAILED if any FEMM failure, integrity/cleanup failure or any current-gate IN_DOMAIN_LARGE_DEVIATION; "
            "VERIFIED_MULTIFAMILY_OBSERVATION if FEMM/integrity/cleanup pass and points are only IN_DOMAIN_PASS + "
            "OOD_REJECTED; VERIFIED_IN_DOMAIN_OBSERVATION if all IN_DOMAIN_PASS; VERIFIED_OOD_REJECTED if all "
            "OOD_REJECTED. Any VERIFIED here is an observation-only status for this dataset, never a model/hardware release."
        ),
        "time_box_s": TIME_BOX_S,
        "mesh_settings": {"mesh_size_mm": 0.15, "arc_max_deg": 12.0, "total_current_a": 1.0, "temp_c": 20.0},
    }

    run_timing = {
        "total_femm_elapsed_s": float(total_femm_elapsed),
        "time_box_s": TIME_BOX_S,
        "within_time_box": within_time_box,
        "lock_wait_s": float(lock_wait_s),
        "total_wall_elapsed_s": float(total_wall_elapsed),
        "session_error": session_error,
        "note": "FemmSession built-in cross-process lock held for the whole batch; lock wait is tracked separately from solve time.",
    }

    limitations = [
        "Observation-only, NOT official VERIFY2: the 10 new physical designs are not in any DB split, are not used for retraining/refit and do not modify v003 official evaluation/metrics or model/DB status. KI-14 remains OPEN and is not closed by this check.",
        "Only 10 new designs across 4 families (r1_staggered 4 degenerate points, r4_staggered 2 OOD points, r2_rect 2 points, r3_rect 2 points); this is a representative non-exhaustive subset of the continuous pitch space, not a full grid enumeration or proof of gate behaviour on every possible design.",
        "L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only: no AC skin/proximity/eddy-current, no 3-D barrel/pad/antipad, no thermal or insulation physics; all designs remain NOT_RELEASED (not fabrication/insulation/thermal qualified).",
        "One default mesh per point (0.15 mm block mesh, 12 deg arc); KCL/current balance pass does not prove numerical mesh convergence (no multi-level mesh study for these 10 points).",
        "The 2.0% in-domain tolerance is the pre-registered engineering criterion carried from v016/v017 (grounded in frozen v003 held-out errors); it is not a manufacturer specification.",
        "Hard predictions for OOD-rejected points are recorded for observation only (would_be_used=False); they are not usable design predictions and their errors are not model-accuracy claims for in-domain use.",
        "Gate verdicts are computed from an in-memory read-only snapshot of src/planarmag/experiments/domain.py at run start; if another agent updates domain.py concurrently, this artifact records import-time and end-of-run SHA-256, and any saved domain_gate_general_support_v018.json is referenced read-only rather than modified.",
        "Raw .fec/.anc/.json files were SHA-256/size listed and deleted from <TEMP>/v018_multifamily_tmp/ (ASCII temp dir; manifest uses the <TEMP> placeholder); only the compact JSON and MD survive in-repo.",
    ]

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "check_id": CHECK_ID,
        "kind": "multifamily_independent_real_femm_dataset_with_frozen_v003_and_domain_gate_observation",
        "created_at_utc": created_at,
        "finished_at_utc": now_utc(),
        "status": status,
        "status_subtype": status_subtype,
        "status_reasons": status_reasons,
        "hardware_status": "NOT_RELEASED",
        "observation_only": True,
        "official_verify2": False,
        "closes_ki14": False,
        "official_v003_metrics_modified": False,
        "model_status_changed": False,
        "not_for_release": True,
        "scope": (
            "10 new unique real-FEMM L2 DC via-coupon designs across 4 families (r1_staggered degenerate, "
            "r4_staggered OOD, r2_rect and r3_rect in-box unseen combinations), evaluated read-only with "
            "frozen v003 and the current applicability gate; observation-only, not official VERIFY2, KI-14 open."
        ),
        "pre_registered_criteria": pre_registered_criteria,
        "fixed_raw_params": FIXED_RAW_MM_UM,
        "db_readonly_census": census,
        "historical_reference": historical_reference,
        "gate_versions": gate_versions,
        "uniqueness_summary": uniqueness_summary,
        "designs": designs_out,
        "summary": summary,
        "run_timing": run_timing,
        "raw_cleanup": raw_cleanup,
        "integrity": integrity,
        "limitations": limitations,
    }

    json_text = json.dumps(payload, ensure_ascii=False, indent=2)
    if len(json_text.encode("utf-8")) >= MAX_JSON_BYTES:
        raise RuntimeError(f"compact JSON too large: {len(json_text.encode('utf-8'))} bytes >= {MAX_JSON_BYTES}")
    write_json(OUT_JSON, payload)
    write_text(OUT_MD, build_markdown(payload))
    size = OUT_JSON.stat().st_size
    print(
        json.dumps(
            {
                "status": status,
                "status_subtype": status_subtype,
                "n_points": summary["n_points"],
                "n_femm_verified": summary["n_femm_verified"],
                "n_in_domain_current_gate": summary["n_in_domain_current_gate"],
                "domain_coverage_current_gate": summary["domain_coverage_current_gate"],
                "large_deviation_points_current_gate": summary["large_deviation_points_current_gate"],
                "r1_new_large_deviation_evidence": r1a["new_large_deviation_evidence_on_degenerate_r1_staggered"],
                "r1_point_rel_error_pct": fs.get("r1_staggered", {}).get("per_point_rel_error_pct"),
                "family_max_rel_error_pct": {k: v["max_rel_error_pct"] for k, v in fs.items()},
                "total_femm_elapsed_s": total_femm_elapsed,
                "lock_wait_s": lock_wait_s,
                "within_time_box": within_time_box,
                "raw_total_files": raw_cleanup["total_files"],
                "raw_total_bytes": raw_cleanup["total_bytes"],
                "raw_deleted": raw_cleanup["deleted"],
                "json_bytes": size,
                "out_json": str(OUT_JSON.relative_to(ROOT)),
                "out_md": str(OUT_MD.relative_to(ROOT)),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _outside_feature_details(
    domain_full: dict[str, Any], feature_names: list[str], idx: int, fv: np.ndarray
) -> list[dict[str, Any]]:
    names = list((domain_full.get("outside_features") or [[] for _ in range(idx + 1)])[idx])
    fmin = domain_full.get("feature_min") or {}
    fmax = domain_full.get("feature_max") or {}
    fscale = domain_full.get("feature_scale_effective") or {}
    details: list[dict[str, Any]] = []
    for name in names:
        if name not in feature_names or name not in fmin or name not in fmax:
            continue
        i = feature_names.index(name)
        val = float(fv[i])
        lo, hi = float(fmin[name]), float(fmax[name])
        eff = float(fscale.get(name, 0.0))
        disp = max(val - hi, lo - val, 0.0)
        details.append(
            {
                "feature": name,
                "value": val,
                "min": lo,
                "max": hi,
                "effective_std": eff,
                "displacement": float(disp),
                "z": float(disp / eff) if eff > 0 else None,
            }
        )
    return details


if __name__ == "__main__":
    raise SystemExit(main())
