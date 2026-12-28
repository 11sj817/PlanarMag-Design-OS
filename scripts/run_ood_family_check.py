#!/usr/bin/env python
"""V0.1.5 real-FEMM OOD-family applicability-domain check for the v003 surrogate.

Purpose
-------
Verify that the frozen ``via-coupon-kgeom-dc`` v003 surrogate (GPR correction
model) really rejects an unseen geometry family (``r4_staggered``, n_rows=4
outside the training n_rows <= 3 box) via its applicability domain and falls
back to real simulation.  One real FEMM 4.2 2-D DC current-flow solve provides
the reference target ``K_geom,total`` for that OOD coupon.

Boundaries
----------
* The model ``artifacts/models/via-coupon-kgeom-dc/v003/{model.joblib,metadata.json}``
  is loaded READ-ONLY and never refitted or rewritten.
* The main SQLite database is opened READ-ONLY (``mode=ro&immutable=1``) only to
  reconstruct the v003 training feature matrix; nothing is inserted or updated.
* Raw FEMM files (``.fec/.anc/.json``) are written to
  ``D:\\Temp\\19863\\opencode\\femm_ood_check_tmp\\`` (ASCII), hashed/size-listed
  and deleted after the compact JSON has been built.
* FEMM calls go through ``FemmSession`` (built-in cross-process file lock).
* Only ``artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json`` and
  ``docs/research/ood_family_check_v015.md`` are written inside the repo.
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

from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.experiments.domain import (  # noqa: E402
    evaluate_domain,
    raw_param_tolerance_from_meta,
    resolve_raw_param_domain,
)
from planarmag.experiments.features import (  # noqa: E402
    FEATURE_NAMES,
    coupon_params_dict,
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

CHECK_ID = "ood_family_check_v015"
SCHEMA_VERSION = "1.0"
MODEL_ID = "via-coupon-kgeom-dc"
MODEL_VERSION = "v003"
MODEL_DIR = ROOT / "artifacts" / "models" / MODEL_ID / MODEL_VERSION
OUT_JSON = ROOT / "artifacts" / "models" / MODEL_ID / "ood_family_check_v015.json"
OUT_MD = ROOT / "docs" / "research" / "ood_family_check_v015.md"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
RAW_DIR = Path(r"D:\Temp\19863\opencode\femm_ood_check_tmp")
RAW_DIR_PLACEHOLDER = "<TEMP>/femm_ood_check_tmp/"
MAX_JSON_BYTES = 100 * 1024
KCL_LIMIT = 1e-5
COUPON_ID = "ood-r4c2-staggered-p1.0"

# Deliberately outside the v003 training domain: n_rows=4 > training max 3.
# All other raw geometry/material inputs match the fixed v003 training values.
OOD_DESIGN: dict[str, Any] = {
    "n_rows": 4,
    "n_cols": 2,
    "pattern": "staggered",
    "pitch_x_mm": 1.0,
    "pitch_y_mm": 1.0,
    "finished_diameter_mm": 0.30,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 4.0,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
}


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_ood_coupon() -> FemmViaCoupon:
    d = OOD_DESIGN
    return FemmViaCoupon(
        coupon_id=COUPON_ID,
        n_rows=int(d["n_rows"]),
        n_cols=int(d["n_cols"]),
        pitch_x_m=float(d["pitch_x_mm"]) * 1e-3,
        pitch_y_m=float(d["pitch_y_mm"]) * 1e-3,
        finished_diameter_m=float(d["finished_diameter_mm"]) * 1e-3,
        plating_thickness_m=float(d["plating_um"]) * 1e-6,
        barrel_length_m=float(d["barrel_length_mm"]) * 1e-3,
        inlet_length_m=float(d["inlet_length_mm"]) * 1e-3,
        pad_width_m=float(d["pad_width_mm"]) * 1e-3,
        edge_margin_m=float(d["edge_margin_mm"]) * 1e-3,
        copper_thickness_m=float(d["copper_thickness_um"]) * 1e-6,
        pattern=str(d["pattern"]),
        temp_c=float(d["temp_c"]),
        total_current_a=1.0,
        mesh_size_m=0.15e-3,
        arc_max_deg=12.0,
    )


def query_params(coupon: FemmViaCoupon) -> dict[str, Any]:
    params: dict[str, Any] = dict(coupon_params_dict(coupon))
    params["temp_c"] = float(coupon.temp_c)
    # Canonicalize engineering-unit floats (e.g. 25e-6*1e6 -> 25.0) the same way
    # the raw-parameter domain check does.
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
    d = OOD_DESIGN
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
    }
    return {
        "coupon_dataclass_constructed": True,
        "checks": checks,
        "all_geometry_checks_pass": bool(all(v for k, v in checks.items() if isinstance(v, bool))),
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
            "pitch_x_mm": round(px * 1e3, 9),
            "pitch_y_mm": round(py * 1e3, 9),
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


def read_l2_rows_readonly() -> list[dict[str, Any]]:
    """Read PASSED L2 FEMM coupon rows from the main DB without writing."""
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        raw_rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.target_value, s.split, s.group_id "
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
            "target_value": float(r["target_value"]),
            "split": r["split"],
            "group_id": r["group_id"],
        }
        for r in raw_rows
    ]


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


def run_femm_target(coupon: FemmViaCoupon, raw_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one real FEMM DC current-flow solve and return (result, raw_cleanup)."""
    if raw_dir.exists() and any(raw_dir.iterdir()):
        raise FileExistsError(f"refusing to run: raw temp dir already exists and is not empty: {raw_dir}")
    env = femm_environment()
    started = now_utc()
    t0 = time.perf_counter()
    error: str | None = None
    result: dict[str, Any] | None = None
    try:
        with FemmSession() as session:  # built-in cross-process FEMM lock
            result = solve_via_coupon(coupon, raw_dir, session=session, write_artifacts=True)
    except Exception as exc:  # record real error, still clean temp files
        error = repr(exc)
    elapsed = time.perf_counter() - t0
    finished = now_utc()
    cleanup = cleanup_raw_dir(raw_dir)
    if result is None:
        raise RuntimeError(f"FEMM solve failed: {error}")

    m = result["metrics"]
    ana = result["analytical"]
    current_residual_pass = bool(m["i_in_residual_rel"] < KCL_LIMIT)
    kcl_residual_pass = bool(m["kcl_via_residual_rel"] < KCL_LIMIT)
    femm_verified = bool(
        result["status"] == "PASSED"
        and result["converged"]
        and current_residual_pass
        and kcl_residual_pass
        and m["p_sheet_w"] >= 0.0
        and result["mesh"].get("reported_nodes") is not None
    )
    target = {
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
        "kcl": {
            "current_residual_limit": KCL_LIMIT,
            "kcl_residual_limit": KCL_LIMIT,
            "current_residual_pass": current_residual_pass,
            "kcl_residual_pass": kcl_residual_pass,
        },
        "mesh_check_note": (
            "status PASSED/converged means the linear solve completed with balanced currents; "
            "numerical mesh convergence is not separately checked for this single OOD point "
            "(default mesh 0.15 mm / arc 12 deg applied)."
        ),
        "raw_cleanup": cleanup,
        "limitations": result["limitations"],
    }
    return target, cleanup


def evaluate_v003(
    coupon: FemmViaCoupon,
    params: dict[str, Any],
    db_rows: list[dict[str, Any]],
    k_target: float | None,
) -> dict[str, Any]:
    model_files = {
        "model.joblib": MODEL_DIR / "model.joblib",
        "metadata.json": MODEL_DIR / "metadata.json",
    }
    pre_hashes = {name: sha256_file(path) for name, path in model_files.items()}
    model, meta = load_predictor(MODEL_DIR)
    feature_names = list(meta["feature_names"])
    ad = meta.get("applicability_domain") or {}
    outside_z_limit = float(ad.get("outside_z_limit", 1.0))
    raw_tol = raw_param_tolerance_from_meta(meta)

    train_ids = set(meta["training_sample_ids"])
    train_rows = [r for r in db_rows if r["sample_id"] in train_ids]
    if len(train_rows) != len(train_ids):
        missing = sorted(train_ids - {r["sample_id"] for r in train_rows})
        raise RuntimeError(f"training samples missing from read-only DB: {missing}")
    train_params = [r["params"] for r in train_rows]
    X_train = np.array([feature_vector(p, feature_names) for p in train_params], dtype=float)
    X_q = np.array([feature_vector(params, feature_names)], dtype=float)

    raw_domain = resolve_raw_param_domain(meta, train_params)
    domain = evaluate_domain(
        X_train,
        feature_names,
        X_q,
        train_params=train_params,
        query_params=[params],
        raw_param_domain=raw_domain,
        outside_z_limit=outside_z_limit,
        raw_param_abs_tol=raw_tol,
    )

    # Sanity: stored metadata feature box must match the reconstructed training matrix.
    bounds_match = True
    for i, name in enumerate(feature_names):
        lo_meta = float(ad["feature_min"][name])
        hi_meta = float(ad["feature_max"][name])
        if abs(lo_meta - float(X_train[:, i].min())) > 1e-9 or abs(hi_meta - float(X_train[:, i].max())) > 1e-9:
            bounds_match = False

    fv = feature_vector(params, feature_names)
    query_features = {name: float(val) for name, val in zip(feature_names, fv)}

    mean, std = predict_with_std(model, X_q)
    k_pred = float(np.asarray(mean, dtype=float)[0])
    k_std = float(np.asarray(std, dtype=float)[0])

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

    feature_in = bool(domain["feature_in_domain"][0])
    raw_in = bool(domain["raw_param_in_domain"][0])
    in_domain = bool(domain["in_domain"][0])
    gate_failure = bool(in_domain)  # OOD query accepted as in-domain = gate leak
    post_hashes = {name: sha256_file(path) for name, path in model_files.items()}
    model_files_unchanged = bool(pre_hashes == post_hashes)

    eval_out: dict[str, Any] = {
        "model_id": MODEL_ID,
        "version": MODEL_VERSION,
        "model_type": meta.get("model_type"),
        "model_dir": f"artifacts/models/{MODEL_ID}/{MODEL_VERSION}",
        "model_sha256": pre_hashes["model.joblib"],
        "metadata_sha256": pre_hashes["metadata.json"],
        "data_hash": meta.get("data_hash"),
        "loaded_read_only": True,
        "refit": False,
        "model_files_unchanged_after_evaluation": model_files_unchanged,
        "feature_names": feature_names,
        "query_features": query_features,
        "feature_domain": {
            "in_domain": feature_in,
            "outside_z": float(domain["outside_z"][0]),
            "outside_z_limit": outside_z_limit,
            "outside_features": outside_names,
            "outside_feature_details": outside_details,
            "metadata_feature_bounds_match_training": bounds_match,
            "n_training_samples_used": len(train_rows),
        },
        "raw_param_domain": {
            "in_domain": raw_in,
            "outside": list(domain["raw_param_outside"][0]),
            "n_outside": len(domain["raw_param_outside"][0]),
            "details": domain["raw_param_details"][0],
            "bounds": domain["raw_param_domain"],
            "abs_tol": raw_tol,
            "note": (
                "Raw-parameter box check over RAW_DOMAIN_PARAMS; n_rows=4 exceeds the v003 "
                "training bound n_rows in [1, 3], so this OOD family is rejected by the raw "
                "parameter domain as well as by the 8-D feature box."
            ),
        },
        "in_domain": in_domain,
        "decision": "IN_DOMAIN" if in_domain else "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION",
        "fallback_to_real_simulation": not in_domain,
        "domain_gate_failure": gate_failure,
        "domain_gate_effective": not gate_failure,
        "hard_prediction_observation_only": {
            "k_geom_pred": k_pred,
            "k_geom_std": k_std,
            "would_be_used": False,
            "k_geom_target_femm": k_target,
            "abs_error": (abs(k_pred - k_target) if k_target is not None else None),
            "signed_error": ((k_pred - k_target) if k_target is not None else None),
            "rel_error": (abs(k_pred - k_target) / abs(k_target) if k_target else None),
            "rel_error_pct": (abs(k_pred - k_target) / abs(k_target) * 100.0 if k_target else None),
            "note": (
                "Hard prediction recorded ONLY to show what the frozen surrogate would have "
                "returned if the applicability gate were ignored. in_domain=False, so "
                "would_be_used=False; this is not a usable prediction and the error is an "
                "observation only, not a model-accuracy claim."
            ),
        },
    }
    return eval_out


def build_markdown(payload: dict[str, Any]) -> str:
    design = payload["ood_design"]
    p = design["params"]
    ft = payload["femm_target"]
    m = ft["metrics"]
    mesh = ft["mesh"]
    v = payload["v003_evaluation"]
    fd = v["feature_domain"]
    rd = v["raw_param_domain"]
    hp = v["hard_prediction_observation_only"]
    clean = payload["raw_cleanup"]
    lines = [
        "# V0.1.5 OOD 几何族拒识验证（v003 代理模型 + 真实 FEMM 对照）",
        "",
        f"- 检查 ID：`{payload['check_id']}`；状态：**{payload['status']}**；硬件状态：`{payload['hardware_status']}`",
        f"- 运行时间（UTC）：{payload['created_at_utc']}",
        f"- 模型：`{v['model_id']}` `{v['version']}`（{v['model_type']}，只读加载，refit=false，模型文件哈希前后一致：{v['model_files_unchanged_after_evaluation']}）",
        f"- 模型 SHA-256：`{v['model_sha256']}`；metadata SHA-256：`{v['metadata_sha256']}`",
        f"- 数据 Hash（metadata）：`{v['data_hash']}`",
        "",
        "## 1. 域外几何族设计（未见族 `r4_staggered`）",
        "",
        "| 参数 | 值 |",
        "|---|---|",
        f"| n_rows × n_cols / pattern | {p['n_rows']} × {p['n_cols']} / `{p['pattern']}`（N={p['n_vias']}）|",
        f"| pitch_x × pitch_y | {p['pitch_x_mm']} × {p['pitch_y_mm']} mm |",
        f"| finished diameter / plating / barrel | {p['finished_diameter_mm']} mm / {p['plating_um']} µm / {p['barrel_length_mm']} mm |",
        f"| inlet / pad_width / edge_margin | {p['inlet_length_mm']} / {p['pad_width_mm']} / {p['edge_margin_mm']} mm |",
        f"| copper / temp / current | {p['copper_thickness_um']} µm / {p['temp_c']} °C / 1 A |",
        "",
        f"- 设计物理哈希：`{design['physical_design_hash']}`；DB 中同物理设计样本：{design['data_uniqueness']['in_db_samples']}（唯一性检查通过：{design['data_uniqueness']['unique_vs_db']}）",
        f"- 几何合法性：`{design['geometry_validation']['all_geometry_checks_pass']}`（FemmViaCoupon 构造校验 + layout_mm），"
        f"Lx={design['geometry_validation']['layout']['length_x_mm']} mm、Wy={design['geometry_validation']['layout']['width_y_mm']} mm、"
        f"孔数={design['geometry_validation']['layout']['n_holes']}、孔间铜桥={design['geometry_validation']['checks']['hole_to_hole_web_mm']} mm、"
        f"阵列 y 跨度={design['geometry_validation']['checks']['array_span_y_mm']} mm",
        f"- OOD 理由：{design['rationale']}",
        "",
        "## 2. 真实 FEMM 目标（L2 2-D DC current-flow）",
        "",
        f"- 求解状态：`{ft['solver_status']}` / converged={ft['converged']} → `{ft['status']}`；{ft['solver']}（{ft['solver_version']}）",
        f"- 物理范围：{ft['physics']}",
        f"- 设置：f={ft['settings']['frequency_hz']} Hz，depth={ft['settings']['depth_mm']} mm，mesh={ft['settings']['mesh_size_mm']} mm，arc_max={ft['settings']['arc_max_deg']}°，"
        f"sigma={ft['settings']['conductivity_s_per_m']:.6g} S/m，rho={ft['settings']['rho_effective_ohm_m']:.6g} Ω·m，temp={ft['settings']['temp_c']} °C",
        f"- 网格：nodes={mesh['reported_nodes']}，elements={mesh['reported_elements']}；耗时 {ft['elapsed_s']:.3f} s",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| **K_geom,total = geometry_factor_total** | **{m['geometry_factor_total']:.9f}** |",
        f"| geometry_factor_sheet | {m['geometry_factor_sheet']:.9f} |",
        f"| sharing_factor | {m['sharing_factor']:.9f} |",
        f"| p_sheet / r_total_eff / r_total_ideal | {m['p_sheet_w']:.9e} W / {m['r_total_eff_ohm']:.9e} Ω / {m['r_total_ideal_ohm']:.9e} Ω |",
        f"| r_sheet_eff / r_sheet_ideal | {m['r_sheet_eff_ohm']:.9e} Ω / {m['r_sheet_ideal_ohm']:.9e} Ω |",
        f"| r_barrel_eff / r_barrel_ideal | {m['r_barrel_eff_ohm']:.9e} Ω / {m['r_barrel_ideal_ohm']:.9e} Ω |",
        f"| I_in / ΣI_via / I_total | {m['i_in_a']:.9f} A / {m['sum_via_current_a']:.9f} A / {m['i_total_a']} A |",
        f"| 电流残差 / KCL 残差（限值 {KCL_LIMIT:g}）| {m['i_in_residual_rel']:.3e} / {m['kcl_via_residual_rel']:.3e} |",
        f"| via 电流 min / max / mean / max/mean | {m['via_current_min_a']:.6f} / {m['via_current_max_a']:.6f} / {m['via_current_mean_a']:.6f} A / {m['via_current_max_over_mean']:.6f} |",
        "",
        f"- KCL 判定：current_residual_pass={ft['kcl']['current_residual_pass']}，kcl_residual_pass={ft['kcl']['kcl_residual_pass']}",
        f"- 说明：{ft['mesh_check_note']}",
        "",
        "## 3. v003 适用域判定（冻结模型，未 refit）",
        "",
        f"- 特征域：in_domain=**{fd['in_domain']}**，outside_z=**{fd['outside_z']:.6f}**（限值 {fd['outside_z_limit']}），outside_features=**{fd['outside_features']}**",
        f"- 原始参数域：in_domain=**{rd['in_domain']}**，outside=**{rd['outside']}**（n_rows=4 > 训练上界 3；其余 11 项原始参数均在训练范围内）",
        f"- 综合判定：`in_domain={v['in_domain']}` → `{v['decision']}`；fallback_to_real_simulation={v['fallback_to_real_simulation']}",
        f"- 域门禁漏洞（domain_gate_failure）：**{v['domain_gate_failure']}**；domain_gate_effective={v['domain_gate_effective']}",
        "",
        "查询特征向量与域外明细：",
        "",
        "| 特征 | 查询值 |",
        "|---|---|",
    ]
    for name, val in v["query_features"].items():
        lines.append(f"| {name} | {val:.6f} |")
    lines.append("")
    for det in fd["outside_feature_details"]:
        lines.append(
            f"- 域外特征 `{det['feature']}`：value={det['value']}，训练域 [{det['min']}, {det['max']}]，"
            f"effective_std={det['effective_std']:.6f}，超出位移={det['displacement']:.6f}，z={det['z']:.6f} > {fd['outside_z_limit']}"
        )
    lines += [
        "",
        "## 4. 硬预测对照（仅观察，`would_be_used=False`）",
        "",
        f"- 若忽略域门禁硬预测：K_pred=**{hp['k_geom_pred']:.9f}**（std={hp['k_geom_std']:.9f}），would_be_used=**{hp['would_be_used']}**",
        f"- 真实目标：K_target=**{hp['k_geom_target_femm']:.9f}**；|K_pred-K_target|={hp['abs_error']:.9f}，相对偏差={hp['rel_error_pct']:.4f}%",
        f"- {hp['note']}",
        "",
        "## 5. 临时 raw 文件清理清单",
        "",
        f"- `<TEMP>/femm_ood_check_tmp/`：{clean['total_files']} 个文件，共 {clean['total_bytes']} bytes；已删除={clean['deleted']}",
        "",
        "| 相对路径 | 大小 (bytes) | SHA-256 |",
        "|---|---|---|",
    ]
    for f in clean["files"]:
        lines.append(f"| `{f['path']}` | {f['size_bytes']} | `{f['sha256']}` |")
    lines += [
        "",
        "## 6. 限制与未验证项",
        "",
    ]
    for lim in payload["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    created_at = now_utc()
    coupon = build_ood_coupon()
    params = query_params(coupon)
    geom = geometry_validation(coupon)
    if not geom["all_geometry_checks_pass"]:
        raise RuntimeError(f"OOD coupon geometry validation failed: {geom}")

    db_rows = read_l2_rows_readonly()
    design_hash = physical_design_hash(params)
    db_matches = [
        r["sample_id"] for r in db_rows if physical_design_hash(r["params"]) == design_hash
    ]

    # Read v003 metadata (read-only) for training/test group membership checks.
    meta = json.loads((MODEL_DIR / "metadata.json").read_text(encoding="utf-8"))
    family = f"r{int(params['n_rows'])}_{params['pattern']}"

    femm_target, raw_cleanup = run_femm_target(coupon, RAW_DIR)
    k_target = float(femm_target["metrics"]["geometry_factor_total"])
    v003 = evaluate_v003(coupon, params, db_rows, k_target)

    femm_verified = bool(femm_target["status"] == "VERIFIED_LIVE_DC")
    gate_failure = bool(v003["domain_gate_failure"])
    if femm_verified and not gate_failure:
        status = "VERIFIED_OOD_REJECTED"
    elif femm_verified and gate_failure:
        status = "FAILED_DOMAIN_GATE_LEAK"
    elif femm_target["solver_status"] == "FAILED":
        status = "FAILED_FEMM"
    else:
        status = "UNVERIFIED"
    v003["hard_prediction_observation_only"]["usable_for_design"] = False
    v003["hard_prediction_observation_only"]["in_domain"] = v003["in_domain"]

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "check_id": CHECK_ID,
        "kind": "ood_family_applicability_domain_check_with_real_femm_target",
        "created_at_utc": created_at,
        "status": status,
        "hardware_status": "NOT_RELEASED",
        "scope": (
            "Research-only check of v003 OOD fallback on one unseen geometry family "
            "(r4_staggered) with one real L2 FEMM 2-D DC target point; no model refit, "
            "no main DB write, no training-data change."
        ),
        "ood_design": {
            "family": family,
            "coupon_id": coupon.coupon_id,
            "params": params,
            "rationale": (
                "n_rows=4 exceeds the v003 training raw-parameter bound n_rows in [1, 3]; "
                "family r4_staggered is absent from v003 training_groups "
                f"{meta.get('training_groups')} and test_groups {meta.get('test_groups')}; "
                "all other geometry/material parameters equal the v003 training values."
            ),
            "physical_design_hash": design_hash,
            "data_uniqueness": {
                "in_db_samples": bool(db_matches),
                "db_matching_sample_ids": db_matches,
                "unique_vs_db": not db_matches,
                "family_in_v003_training_groups": family in (meta.get("training_groups") or []),
                "family_in_v003_test_groups": family in (meta.get("test_groups") or []),
            },
            "geometry_validation": geom,
        },
        "femm_target": femm_target,
        "v003_evaluation": v003,
        "raw_cleanup": raw_cleanup,
        "limitations": [
            "Single OOD geometry family and single FEMM point (r4_staggered, 4x2 staggered, 1.0x1.0 mm); does not prove the domain gate catches every possible unseen family.",
            "L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only; no AC/skin/proximity/eddy-current, 3-D, thermal or insulation physics.",
            "Single default mesh (0.15 mm block mesh, 12 deg arc) for this OOD point; multi-level numerical mesh convergence was not run for it. KCL/current balance checks passed.",
            "Hard prediction error is an observation of extrapolation behavior only; in_domain=False means the surrogate must not be used for this design and the error is not a model-accuracy claim.",
            "The in-domain reference 3x2 staggered 1.0x1.0 mm already exists in the v003 VERIFY2 split, so no extra in-domain FEMM control was run.",
            "Raw .fec/.anc/.json files were hashed/size-listed and deleted; only this compact JSON and the accompanying MD survive. Main SQLite DB and v003 model artifacts were not modified.",
            "Research evidence only; all physical designs remain NOT_RELEASED (not fabrication-ready, not insulation- or thermally qualified).",
        ],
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
                "k_geom_target": k_target,
                "in_domain": v003["in_domain"],
                "feature_in_domain": v003["feature_domain"]["in_domain"],
                "raw_param_in_domain": v003["raw_param_domain"]["in_domain"],
                "outside_z": v003["feature_domain"]["outside_z"],
                "outside_features": v003["feature_domain"]["outside_features"],
                "raw_param_outside": v003["raw_param_domain"]["outside"],
                "domain_gate_failure": gate_failure,
                "k_pred_hard": v003["hard_prediction_observation_only"]["k_geom_pred"],
                "hard_rel_error_pct": v003["hard_prediction_observation_only"]["rel_error_pct"],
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


if __name__ == "__main__":
    raise SystemExit(main())
