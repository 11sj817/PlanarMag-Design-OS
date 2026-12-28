#!/usr/bin/env python
"""BENCHMARK-001: coupled via-barrel-resistance FEMM model for all 12 N=20 layouts.

Scope
-----
* Reuses the already VERIFIED best/worst layouts from
  ``artifacts/data_factory/femm_coupled_probe/n20_coupled_probe.json`` after
  re-validating coupon /口径 consistency against the current read-only
  ``layout_n20`` reference artifacts, stored raw FEMM hashes and by
  recomputing the coupled/fixed-0 V results from the stored 21x21 conductance
  matrix.
* Runs the other 10 N=20 layouts (4x5 / 5x4 x rect/staggered x pitch
  1.0/1.2/1.4 mm, pad_width = 6.5 mm) serially, one worker subprocess per
  layout with a hard per-layout timeout.  Each worker opens one
  :class:`FemmSession` (which owns the built-in cross-process FEMM lock) and
  calls ``coupled.run_n20_layout_probe``:
    - N+1 = 21 FEMM current-flow solves to extract the 21x21 port conductance
      matrix G (port 0 = inlet, ports 1..20 = via electrodes, same mesh),
    - exact coupled linear solve with lumped barrel resistance R_b(20 degC),
    - 1 extra direct FEMM check solve holding the vias at the coupled
      potentials.
* Writes a compact checkpoint/summary JSON after every layout.  Raw .fec/.anc
  files, the extracted port admittance matrix and full solve results are
  written to ``D:\\Temp\\19863\\opencode\\femm_n20_full``; their per-layout file
  list / size / SHA-256 is recorded in the summary, then the whole temporary
  directory is deleted.
* DC 0 Hz, 2-D planar, isothermal, lumped barrel resistor only.  Teaching
  coupon; NOT_RELEASED; no AC / 3-D / thermal claim.  Layout scan samples are
  engineering studies only and must never enter model training/evaluation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np  # noqa: E402

from planarmag.solvers.femm.adapter import (  # noqa: E402
    FEMM_LOCK_PATH,
    FemmSession,
    FemmViaCoupon,
    femm_environment,
)
from planarmag.solvers.femm.coupled import (  # noqa: E402
    N20_COMMON_PARAMETERS,
    coupon_resistance_metrics,
    run_n20_layout_probe,
    solve_coupled_network,
    solve_fixed_zero_volt_network,
)

SCHEMA = "femm_n20_coupled_full_summary_v1"
TIER = "L2_FEMM_2D"
BENCHMARK = "BENCHMARK-001"
N_VIAS = 20
N_PORTS = 21
PORT_NAMES = ["IN"] + [f"V{k}" for k in range(1, N_VIAS + 1)]
I_RMS_A = 66.64  # via-group RMS teaching assumption, never DC output current
P_BARREL_BUDGET_W = 0.25
TEMP_C = 20.0

DEFAULT_OUT = (
    ROOT
    / "artifacts"
    / "data_factory"
    / "femm_coupled_probe"
    / "n20_full"
    / "n20_coupled_full_summary.json"
)
DEFAULT_METHOD_MD = DEFAULT_OUT.with_name("n20_coupled_full_method.md")
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_n20_full")
DEFAULT_LAYOUT_N20_ROOT = ROOT / "artifacts" / "data_factory" / "femm_layout_n20"
DEFAULT_EXISTING_PROBE = (
    ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_coupled_probe.json"
)

LEGACY_LABELS = {
    "layout20-r5c4-rect-p1.0": "best_fixed0v",
    "layout20-r4c5-staggered-p1.4": "worst_fixed0v",
}

COUPLED_METRIC_KEYS = (
    "n_vias",
    "i_total_a",
    "sum_via_current_a",
    "via_current_mean_a",
    "via_current_min_a",
    "via_current_max_a",
    "via_current_std_a",
    "via_current_max_over_mean",
    "via_current_min_over_mean",
    "sharing_factor",
    "p_sheet_w",
    "p_barrel_w",
    "p_total_w",
    "r_sheet_eff_ohm",
    "r_sheet_ideal_ohm",
    "geometry_factor_sheet",
    "r_barrel_eff_ohm",
    "r_barrel_ideal_ohm",
    "r_total_eff_ohm",
    "r_total_ideal_ohm",
    "geometry_factor_total",
    "single_via_r_dc_ohm",
    "via_barrel_area_m2",
    "via_current_density_max_a_per_m2",
    "via_current_density_mean_a_per_m2",
)

COMPARISON_KEYS = (
    "sharing_factor",
    "geometry_factor_total",
    "geometry_factor_sheet",
    "r_total_eff_ohm",
    "p_barrel_w",
    "p_total_w",
    "via_current_max_over_mean",
    "via_current_min_over_mean",
)

# BENCHMARK-001 N=20 scan grid: 2 arrangements x 2 patterns x 3 pitches = 12 layouts.
FULL_GRID = tuple(
    {"n_rows": rows, "n_cols": cols, "pattern": pattern, "pitch_mm": pitch}
    for (rows, cols) in ((5, 4), (4, 5))
    for pattern in ("rect", "staggered")
    for pitch in (1.0, 1.2, 1.4)
)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    text = json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False)
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(tmp, target)


def rel_diff(a: float, b: float) -> float:
    return abs(float(a) - float(b)) / max(abs(float(b)), 1e-300)


def resolve_repo_path(p: str | Path) -> Path:
    path = Path(p)
    return path if path.is_absolute() else (ROOT / path)


def label_for(coupon_id: str) -> str:
    return LEGACY_LABELS.get(coupon_id, coupon_id)


def coupon_id_for(rows: int, cols: int, pattern: str, pitch_mm: float) -> str:
    return f"layout20-r{rows}c{cols}-{pattern}-p{pitch_mm:.1f}"


def make_coupon(spec: dict[str, Any]) -> FemmViaCoupon:
    c = N20_COMMON_PARAMETERS
    return FemmViaCoupon(
        coupon_id=str(spec["coupon_id"]),
        n_rows=int(spec["n_rows"]),
        n_cols=int(spec["n_cols"]),
        pitch_x_m=float(spec["pitch_mm"]) * 1e-3,
        pitch_y_m=float(spec["pitch_mm"]) * 1e-3,
        finished_diameter_m=float(c["finished_diameter_mm"]) * 1e-3,
        plating_thickness_m=float(c["plating_um"]) * 1e-6,
        barrel_length_m=float(c["barrel_length_mm"]) * 1e-3,
        inlet_length_m=float(c["inlet_length_mm"]) * 1e-3,
        pad_width_m=float(spec["pad_width_mm"]) * 1e-3,
        edge_margin_m=float(c["edge_margin_mm"]) * 1e-3,
        copper_thickness_m=float(c["copper_thickness_um"]) * 1e-6,
        pattern=str(spec["pattern"]),
        total_current_a=float(c["total_current_a"]),
        temp_c=float(c["temp_c"]),
        mesh_size_m=float(c["mesh_size_mm"]) * 1e-3,
        arc_max_deg=float(c["arc_max_deg"]),
        precision=float(c["precision"]),
        min_angle_deg=float(c["min_angle_deg"]),
    )


def coupon_matches(coupon: FemmViaCoupon, ref_coupon: Any) -> bool:
    """Compare all physical coupon fields (same convention as coupled.py)."""
    if not isinstance(ref_coupon, dict):
        return False
    mine = {
        "n_rows": coupon.n_rows,
        "n_cols": coupon.n_cols,
        "pitch_x_m": coupon.pitch_x_m,
        "pitch_y_m": coupon.pitch_y_m,
        "finished_diameter_m": coupon.finished_diameter_m,
        "plating_thickness_m": coupon.plating_thickness_m,
        "barrel_length_m": coupon.barrel_length_m,
        "inlet_length_m": coupon.inlet_length_m,
        "pad_width_m": coupon.pad_width_m,
        "edge_margin_m": coupon.edge_margin_m,
        "copper_thickness_m": coupon.copper_thickness_m,
        "pattern": coupon.pattern,
        "total_current_a": coupon.total_current_a,
        "rho_ohm_m": coupon.rho_ohm_m,
        "temp_c": coupon.temp_c,
        "mesh_size_m": coupon.mesh_size_m,
        "arc_max_deg": coupon.arc_max_deg,
        "precision": coupon.precision,
        "min_angle_deg": coupon.min_angle_deg,
    }
    for key, a in mine.items():
        if key not in ref_coupon:
            if key == "rho_ohm_m":
                continue
            return False
        b = ref_coupon[key]
        if isinstance(a, str) or isinstance(b, str):
            if a != b:
                return False
        elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if not math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-15):
                return False
        else:
            return False
    return True


# ---------------------------------------------------------------------------
# Layout scan / reference loading
# ---------------------------------------------------------------------------


def load_reference(layout_root: str | Path, coupon_id: str) -> dict[str, Any] | None:
    """Read-only load of one layout_n20 fixed-0 V reference artifact + file hashes."""
    root = Path(layout_root)
    p = root / coupon_id / f"{coupon_id}.json"
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    art = data.get("artifacts") or {}
    hash_checks: dict[str, bool] = {}
    resolved: dict[str, Any] = {}
    for key, ext in (("femm_input", ".fec"), ("femm_solution", ".anc")):
        stored = art.get(key + "_sha256")
        cand: Path | None = None
        if art.get(key):
            tmp = Path(art[key])
            if not tmp.is_absolute():
                tmp = ROOT / tmp
            if tmp.exists():
                cand = tmp
        if cand is None:
            alt = root / coupon_id / f"{coupon_id}{ext}"
            if alt.exists():
                cand = alt
        hash_checks[key + "_sha256_matches_file"] = bool(
            cand is not None and stored is not None and sha256_file(cand) == stored
        )
        resolved[key] = str(cand) if cand is not None else None
        resolved[key + "_sha256"] = stored
    return {
        "path": str(p),
        "relative_path": f"artifacts/data_factory/femm_layout_n20/{coupon_id}/{coupon_id}.json",
        "artifact_sha256": sha256_file(p),
        "data": data,
        "hash_checks": hash_checks,
        "resolved_artifacts": resolved,
    }


def reference_fixed0v_metrics(coupon: FemmViaCoupon, reference: dict[str, Any]) -> dict[str, Any]:
    """Derive the full fixed-0 V metric wrapper from a reference artifact (read-only)."""
    ref = reference["data"]
    if ref.get("status") != "PASSED":
        raise ValueError(f"reference status is {ref.get('status')!r}, expected PASSED")
    if not coupon_matches(coupon, ref.get("coupon")):
        raise ValueError("reference coupon does not match the requested coupon")
    if not all(bool(v) for v in reference["hash_checks"].values()):
        raise ValueError(f"reference FEMM file hashes do not match: {reference['hash_checks']}")
    currents = [float(x) for x in ref["via_currents_a"]]
    if len(currents) != N_VIAS:
        raise ValueError(f"reference has {len(currents)} via currents, expected {N_VIAS}")
    ref_m = ref["metrics"]
    wrapper = coupon_resistance_metrics(coupon, currents, float(ref_m["p_sheet_w"]))
    diffs: dict[str, float] = {}
    for key, val in wrapper.items():
        if key in ref_m and isinstance(ref_m[key], (int, float)) and not isinstance(ref_m[key], bool):
            diffs[key] = rel_diff(float(val), float(ref_m[key]))
    max_diff = max(diffs.values()) if diffs else float("inf")
    return {
        "metrics": wrapper,
        "via_currents_a": currents,
        "max_rel_diff_vs_reference_json": float(max_diff),
        "consistent_with_reference_json": bool(max_diff < 1e-9),
        "mesh": {
            "nodes": int(ref["mesh"]["reported_nodes"]),
            "elements": int(ref["mesh"]["reported_elements"]),
        },
    }


def load_full_specs(layout_root: str | Path) -> list[dict[str, Any]]:
    """Build the 12 layout specs from the read-only N=20 layout scan ranking."""
    root = Path(layout_root)
    scan_path = root / "n20_layout_scan_summary.json"
    if not scan_path.exists():
        raise FileNotFoundError(f"N=20 layout scan summary not found: {scan_path}")
    scan = json.loads(scan_path.read_text(encoding="utf-8"))
    ranking = scan.get("ranking") or []
    if len(ranking) != 12:
        raise ValueError(f"expected 12 ranked N=20 layouts, got {len(ranking)}")
    specs: list[dict[str, Any]] = []
    for row in ranking:
        rows = int(row["rows"])
        cols = int(row["cols"])
        pattern = str(row["pattern"])
        pitch = float(row["pitch_mm"])
        pad = float(row["pad_width_mm"])
        cid = str(row["coupon_id"])
        expected_cid = coupon_id_for(rows, cols, pattern, pitch)
        if cid != expected_cid:
            raise ValueError(f"layout scan coupon id {cid!r} does not match convention {expected_cid!r}")
        spec = {
            "coupon_id": cid,
            "label": label_for(cid),
            "fixed0v_rank": int(row["rank_by_k_geom"]),
            "n_rows": rows,
            "n_cols": cols,
            "pattern": pattern,
            "pitch_mm": pitch,
            "pitch_x_mm": pitch,
            "pitch_y_mm": pitch,
            "pad_width_mm": pad,
        }
        spec["coupon"] = make_coupon(spec)
        spec["reference"] = load_reference(root, cid)
        specs.append(spec)
    specs.sort(key=lambda s: s["fixed0v_rank"])
    ids = [s["coupon_id"] for s in specs]
    expected_ids = {coupon_id_for(g["n_rows"], g["n_cols"], g["pattern"], g["pitch_mm"]) for g in FULL_GRID}
    if len(set(ids)) != 12 or set(ids) != expected_ids:
        raise ValueError("layout scan ranking does not cover the expected 12 BENCHMARK-001 N=20 layouts")
    if sorted(s["fixed0v_rank"] for s in specs) != list(range(1, 13)):
        raise ValueError("layout scan ranks are not 1..12")
    return specs


# ---------------------------------------------------------------------------
# Pure post-processing: 66.64 A RMS budget and summary statistics
# ---------------------------------------------------------------------------


def coupled_budget_at_rms(
    p_barrel_w_1a: float,
    *,
    i_rms_a: float = I_RMS_A,
    budget_w: float = P_BARREL_BUDGET_W,
    n_vias: int = N_VIAS,
) -> dict[str, Any]:
    """Scale a 1 A DC barrel loss to the 66.64 A RMS teaching assumption.

    Convention identical to ``scripts/assess_n20_coupled_loss.py``:
    P(66.64 A, 20 degC) = p_barrel_w(1 A, 20 degC) * 66.64^2, budget <= 0.25 W,
    N_min = ceil(N * P_nonuniform / budget) assuming the sharing factor S is
    fixed when N changes.
    """
    p = float(p_barrel_w_1a) * float(i_rms_a) ** 2
    return {
        "p_barrel_w_at_20c": float(p),
        "pass_0p25w": bool(p <= budget_w),
        "n_min_fixed_S": int(math.ceil(n_vias * p / budget_w)),
    }


def layout_budget_block(coupled: dict[str, Any]) -> dict[str, Any]:
    b = coupled_budget_at_rms(coupled["p_barrel_w"])
    return {
        "i_rms_a": I_RMS_A,
        "temp_c": TEMP_C,
        "budget_w": P_BARREL_BUDGET_W,
        "p_barrel_w_at_20c": b["p_barrel_w_at_20c"],
        "p_sheet_w_at_20c": float(coupled["p_sheet_w"]) * I_RMS_A**2,
        "p_total_w_at_20c": float(coupled["p_total_w"]) * I_RMS_A**2,
        "barrel_budget_0p25w_pass": b["pass_0p25w"],
        "n_min_fixed_S_assumption": b["n_min_fixed_S"],
    }


def _stats_from_pairs(pairs: list[tuple[float, str]]) -> dict[str, Any] | None:
    clean = [(float(v), cid) for v, cid in pairs if v is not None and math.isfinite(float(v))]
    if not clean:
        return None
    vals = [p[0] for p in clean]
    lo = min(clean, key=lambda p: p[0])
    hi = max(clean, key=lambda p: p[0])
    return {
        "min": lo[0],
        "max": hi[0],
        "mean": float(sum(vals) / len(vals)),
        "min_coupon_id": lo[1],
        "max_coupon_id": hi[1],
    }


def summarize_verified_layouts(
    layouts: list[dict[str, Any]],
    *,
    i_rms_a: float = I_RMS_A,
    budget_w: float = P_BARREL_BUDGET_W,
) -> dict[str, Any]:
    """Aggregate compact layout entries; failed layouts are excluded from ranges."""
    verified = [lay for lay in layouts if lay.get("status") == "VERIFIED"]

    def _cstat(getter) -> dict[str, Any] | None:
        pairs: list[tuple[float, str]] = []
        for lay in verified:
            try:
                val = getter(lay)
            except Exception:
                val = None
            if val is not None:
                pairs.append((float(val), str(lay.get("coupon_id"))))
        return _stats_from_pairs(pairs)

    def _fstat(getter) -> dict[str, Any] | None:
        pairs: list[tuple[float, str]] = []
        for lay in verified:
            try:
                val = getter(lay)
            except Exception:
                val = None
            if val is not None:
                pairs.append((float(val), str(lay.get("coupon_id"))))
        return _stats_from_pairs(pairs)

    barrel_pairs: list[tuple[float, str]] = []
    pass_by: dict[str, bool] = {}
    n_min_by: dict[str, int] = {}
    for lay in verified:
        cid = str(lay["coupon_id"])
        p_barrel = float(lay["coupled"]["p_barrel_w"])
        b = coupled_budget_at_rms(p_barrel, i_rms_a=i_rms_a, budget_w=budget_w, n_vias=N_VIAS)
        barrel_pairs.append((b["p_barrel_w_at_20c"], cid))
        pass_by[cid] = b["pass_0p25w"]
        n_min_by[cid] = b["n_min_fixed_S"]
    nmins = list(n_min_by.values())
    p_barrel_stats = _stats_from_pairs(barrel_pairs)
    pass_count = int(sum(1 for v in pass_by.values() if v))

    return {
        "n_layouts_total": len(layouts),
        "n_verified": len(verified),
        "n_failed": len(layouts) - len(verified),
        "n_expected": 12,
        "complete": bool(len(layouts) == 12),
        "coupled_sharing_factor": _cstat(lambda l: l["coupled"]["sharing_factor"]),
        "coupled_geometry_factor_total": _cstat(lambda l: l["coupled"]["geometry_factor_total"]),
        "coupled_geometry_factor_sheet": _cstat(lambda l: l["coupled"]["geometry_factor_sheet"]),
        "coupled_r_sheet_eff_ohm": _cstat(lambda l: l["coupled"]["r_sheet_eff_ohm"]),
        "coupled_r_barrel_eff_ohm": _cstat(lambda l: l["coupled"]["r_barrel_eff_ohm"]),
        "coupled_r_total_eff_ohm": _cstat(lambda l: l["coupled"]["r_total_eff_ohm"]),
        "coupled_via_current_max_over_mean": _cstat(lambda l: l["coupled"]["via_current_max_over_mean"]),
        "coupled_via_current_min_over_mean": _cstat(lambda l: l["coupled"]["via_current_min_over_mean"]),
        "fixed0v_sharing_factor": _fstat(lambda l: l["fixed_zero_volt_reference"]["metrics"]["sharing_factor"]),
        "fixed0v_geometry_factor_total": _fstat(
            lambda l: l["fixed_zero_volt_reference"]["metrics"]["geometry_factor_total"]
        ),
        "loss_budget_20c_66p64a": {
            "i_rms_a": float(i_rms_a),
            "temp_c": TEMP_C,
            "budget_w": float(budget_w),
            "n_vias": N_VIAS,
            "p_barrel_w": p_barrel_stats,
            "pass_count_0p25w": pass_count,
            "pass_count_label": f"{pass_count}/{len(verified)}",
            "pass_by_coupon": pass_by,
            "n_min_fixed_S_range": [int(min(nmins)), int(max(nmins))] if nmins else None,
            "n_min_fixed_S_by_coupon": n_min_by,
            "definition": (
                "P_barrel(66.64 A RMS, 20 degC) = p_barrel_w(1 A, 20 degC) * 66.64^2; "
                "pass if <= 0.25 W; N_min = ceil(20 * P_nonuniform / 0.25) assuming the sharing "
                "factor S stays fixed when N changes (same convention as "
                "scripts/assess_n20_coupled_loss.py). 66.64 A is a via-group RMS teaching "
                "assumption, never DC output current and never a manufacturer parameter."
            ),
        },
    }


def compute_ranking(layouts: list[dict[str, Any]]) -> dict[str, Any]:
    verified = [lay for lay in layouts if lay.get("status") == "VERIFIED"]
    if not verified:
        return {}
    by_coupled = sorted(verified, key=lambda l: float(l["coupled"]["geometry_factor_total"]))
    by_fixed = sorted(
        verified, key=lambda l: float(l["fixed_zero_volt_reference"]["metrics"]["geometry_factor_total"])
    )
    coupled_ids = [str(l["coupon_id"]) for l in by_coupled]
    fixed_ids = [str(l["coupon_id"]) for l in by_fixed]
    return {
        "coupled_K_geom_total_order_best_to_worst": coupled_ids,
        "fixed0v_K_geom_total_order_best_to_worst": fixed_ids,
        "coupled_rank_by_K_geom_total": {cid: i + 1 for i, cid in enumerate(coupled_ids)},
        "coupled_best_coupon_id": coupled_ids[0],
        "coupled_worst_coupon_id": coupled_ids[-1],
        "fixed0v_best_coupon_id": fixed_ids[0],
        "fixed0v_worst_coupon_id": fixed_ids[-1],
        "best_and_worst_preserved": bool(coupled_ids[0] == fixed_ids[0] and coupled_ids[-1] == fixed_ids[-1]),
    }


# ---------------------------------------------------------------------------
# Compact layout entry builders
# ---------------------------------------------------------------------------


def _design_block(coupon: FemmViaCoupon) -> dict[str, Any]:
    return {
        "coupon_id": coupon.coupon_id,
        "n_rows": int(coupon.n_rows),
        "n_cols": int(coupon.n_cols),
        "n_vias": int(coupon.n_rows * coupon.n_cols),
        "pattern": coupon.pattern,
        "n_rows_convention": "n_rows maps to y, n_cols maps to x (same as experiments/layout_optimization.py)",
        "pitch_x_mm": round(coupon.pitch_x_m * 1e3, 9),
        "pitch_y_mm": round(coupon.pitch_y_m * 1e3, 9),
        "finished_diameter_mm": round(coupon.finished_diameter_m * 1e3, 9),
        "plating_um": round(coupon.plating_thickness_m * 1e6, 9),
        "barrel_length_mm": round(coupon.barrel_length_m * 1e3, 9),
        "inlet_length_mm": round(coupon.inlet_length_m * 1e3, 9),
        "pad_width_mm": round(coupon.pad_width_m * 1e3, 9),
        "edge_margin_mm": round(coupon.edge_margin_m * 1e3, 9),
        "copper_thickness_um": round(coupon.copper_thickness_m * 1e6, 9),
        "temp_c": float(coupon.temp_c),
        "total_current_a": float(coupon.total_current_a),
        "mesh_size_mm": round(coupon.mesh_size_m * 1e3, 9),
        "arc_max_deg": float(coupon.arc_max_deg),
        "precision": float(coupon.precision),
        "min_angle_deg": float(coupon.min_angle_deg),
    }


def _failed_entry(
    spec: dict[str, Any],
    *,
    error: str,
    failed_checks: list[str],
    source: str,
    raw_manifest: dict[str, Any] | None = None,
    worker_wall_s: float | None = None,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    coupon: FemmViaCoupon = spec["coupon"]
    return {
        "label": spec["label"],
        "coupon_id": coupon.coupon_id,
        "fixed0v_rank": int(spec["fixed0v_rank"]),
        "fixed0v_role": (
            "best_fixed0v"
            if spec["label"] == "best_fixed0v"
            else ("worst_fixed0v" if spec["label"] == "worst_fixed0v" else "other")
        ),
        "status": "FAILED",
        "verified": False,
        "failed_checks": list(failed_checks),
        "tier": TIER,
        "error": error,
        "design": _design_block(coupon),
        "fixed_zero_volt_reference": None,
        "coupled": None,
        "comparison": None,
        "loss_budget_66p64a_20c": None,
        "mesh": None,
        "checks": {"failed_checks": list(failed_checks), "exception": error},
        "timings_s": {"worker_wall_s": worker_wall_s},
        "provenance": provenance or {"source": source, "worker_wall_s": worker_wall_s},
        "raw_artifacts": raw_manifest or {"file_count": 0, "total_bytes": 0, "files": []},
    }


def build_compact_layout(
    layout_res: dict[str, Any],
    *,
    spec: dict[str, Any],
    reference: dict[str, Any] | None,
    source: str,
    raw_manifest: dict[str, Any] | None = None,
    worker_wall_s: float | None = None,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compress one full ``run_n20_layout_probe`` result into a compact summary entry."""
    coupon: FemmViaCoupon = spec["coupon"]
    cid = coupon.coupon_id
    if layout_res.get("status") != "VERIFIED" or "comparison" not in layout_res or "coupled_model" not in layout_res:
        return _failed_entry(
            spec,
            error=str(layout_res.get("error") or f"layout status {layout_res.get('status')!r}"),
            failed_checks=list(layout_res.get("failed_checks") or ["layout_not_verified"]),
            source=source,
            raw_manifest=raw_manifest,
            worker_wall_s=worker_wall_s,
            provenance=provenance,
        )
    if layout_res.get("coupon_id") != cid or not coupon_matches(coupon, layout_res.get("coupon") or {}):
        return _failed_entry(
            spec,
            error="layout result coupon does not match the requested BENCHMARK-001 design",
            failed_checks=["coupon_mismatch"],
            source=source,
            raw_manifest=raw_manifest,
            worker_wall_s=worker_wall_s,
            provenance=provenance,
        )

    extra_checks: dict[str, bool] = {}
    reference_error: str | None = None
    ref_eval: dict[str, Any] | None = None
    if reference is None:
        reference_error = "layout_n20 reference artifact missing"
    else:
        try:
            ref_eval = reference_fixed0v_metrics(coupon, reference)
        except Exception as exc:  # keep the layout result but flag it
            reference_error = repr(exc)

    # ---- fixed-0 V reference block -------------------------------------
    fixed_block: dict[str, Any]
    if ref_eval is not None and reference is not None:
        ref_m = ref_eval["metrics"]
        fixed_block = {
            "source": (
                "existing artifacts/data_factory/femm_layout_n20/<coupon_id>/<coupon_id>.json "
                "fixed-0 V adapter solve (read-only)"
            ),
            "status": "PASSED",
            "reference_json_path": reference["relative_path"],
            "reference_json_sha256_current": reference["artifact_sha256"],
            "reference_json_sha256_at_probe": (provenance or {}).get("reference_json_sha256_at_probe"),
            "reference_femm_input_sha256": reference["resolved_artifacts"].get("femm_input_sha256"),
            "reference_femm_solution_sha256": reference["resolved_artifacts"].get("femm_solution_sha256"),
            "femm_file_hashes_ok": bool(all(reference["hash_checks"].values())),
            "metrics_consistent_with_reference_json": bool(ref_eval["consistent_with_reference_json"]),
            "metrics_max_rel_diff_vs_reference_json": ref_eval["max_rel_diff_vs_reference_json"],
            "metrics": {k: float(ref_m[k]) for k in COUPLED_METRIC_KEYS},
            "v_in_v": float(ref_m["r_sheet_eff_ohm"]) * float(coupon.total_current_a),
            "via_currents_a": [float(x) for x in ref_eval["via_currents_a"]],
            "mesh": ref_eval["mesh"],
        }
        extra_checks["summary_reference_metrics_ok"] = bool(ref_eval["consistent_with_reference_json"])
    else:
        fixed_block = {"status": "FAILED", "error": reference_error, "metrics": None, "via_currents_a": None}
        extra_checks["summary_reference_metrics_ok"] = False

    # ---- coupled model block -------------------------------------------
    cm = layout_res["comparison"]["coupled"]
    net = layout_res["coupled_model"]["network"]
    nchk = net["checks"]
    coupled = {k: float(cm[k]) for k in COUPLED_METRIC_KEYS}
    coupled["v_in_v"] = float(net["v_in_v"])
    coupled["via_currents_a"] = [float(x) for x in layout_res["coupled_model"]["via_currents_a"]]
    coupled["via_electrode_potentials_v"] = [
        float(x) for x in layout_res["coupled_model"]["via_electrode_potentials_v"]
    ]
    if len(coupled["via_currents_a"]) != N_VIAS or len(coupled["via_electrode_potentials_v"]) != N_VIAS:
        return _failed_entry(
            spec,
            error="coupled solution does not contain 20 via currents/potentials",
            failed_checks=["via_count_mismatch"],
            source=source,
            raw_manifest=raw_manifest,
            worker_wall_s=worker_wall_s,
            provenance=provenance,
        )

    # ---- mesh -----------------------------------------------------------
    ex = layout_res["extraction"]
    ex_mesh = ex.get("mesh") or {}
    ref_mesh = (reference or {}).get("data", {}).get("mesh") or {}
    mesh_block = {
        "nodes": int(ex_mesh.get("reported_nodes") or 0),
        "elements": int(ex_mesh.get("reported_elements") or 0),
        "same_counts_all_ports": bool(ex_mesh.get("same_counts_all_ports")),
        "matches_reference": bool(
            ex_mesh.get("reported_nodes") == ref_mesh.get("reported_nodes")
            and ex_mesh.get("reported_elements") == ref_mesh.get("reported_elements")
        ),
        "reference_nodes": ref_mesh.get("reported_nodes"),
        "reference_elements": ref_mesh.get("reported_elements"),
        "per_port_nodes_unique": sorted({int(x) for x in (ex_mesh.get("per_port_nodes") or []) if x is not None}),
        "per_port_elements_unique": sorted(
            {int(x) for x in (ex_mesh.get("per_port_elements") or []) if x is not None}
        ),
    }

    # ---- checks ---------------------------------------------------------
    layout_checks = {str(k): bool(v) for k, v in (layout_res.get("checks") or {}).items()}
    ec = ex.get("checks") or {}
    extraction_checks = {
        "n_solves": int(ex.get("n_solves") or 0),
        "port_names_ok": bool(ex.get("port_names") == PORT_NAMES),
        "reciprocity_ok": bool(float(ec.get("reciprocity_rel", float("inf"))) < 1e-2),
        "row_sum_ok": bool(float(ec.get("row_sum_sym_rel", float("inf"))) < 1e-4),
        "passivity_ok": bool(ec.get("passivity_ok") and ec.get("vv_positive_definite_ok")),
        "block_power_ok": bool(float(ec.get("max_block_vs_driven_power_rel", float("inf"))) < 1e-2),
        "mesh_consistent": bool(ec.get("same_mesh_counts_all_ports")),
        "reciprocity_rel": float(ec.get("reciprocity_rel", float("nan"))),
        "row_sum_sym_rel": float(ec.get("row_sum_sym_rel", float("nan"))),
        "min_eigenvalue_full_rel": float(ec.get("min_eigenvalue_full_rel", float("nan"))),
        "max_block_vs_driven_power_rel": float(ec.get("max_block_vs_driven_power_rel", float("nan"))),
        "max_voltage_prescription_deviation_v": float(
            ec.get("max_voltage_prescription_deviation_v", float("nan"))
        ),
    }
    network_checks = {
        "kcl_ok": bool(nchk["kcl_ok"]),
        "energy_ok": bool(nchk["energy_ok"]),
        "power_identity_ok": bool(nchk["power_identity_ok"]),
        "barrel_law_ok": bool(nchk["barrel_law_ok"]),
        "non_negativity_ok": bool(nchk["non_negativity_ok"]),
        "kcl_residual_rel": float(nchk["kcl_residual_rel"]),
        "energy_balance_residual_rel": float(nchk["energy_balance_residual_rel"]),
        "sheet_power_identity_residual_rel": float(nchk["sheet_power_identity_residual_rel"]),
        "barrel_law_residual_rel": float(nchk["barrel_law_residual_rel"]),
        "condition_number_B": float(nchk["condition_number_B"]),
        "kcl_tolerance_rel": float(nchk["kcl_tolerance_rel"]),
        "energy_tolerance_rel": float(nchk["energy_tolerance_rel"]),
    }
    direct = layout_res["direct_femm_verification"]
    dfe = direct["femm"]
    dchk = direct["checks"]
    agr = direct["agreement"]
    direct_metrics = dfe["metrics"]
    direct_checks = {
        "status": str(dfe["status"]),
        "femm_kcl_ok": bool(dfe["status"] == "PASSED" and float(direct_metrics["kcl_via_residual_rel"]) < 1e-5),
        "via_currents_agree_ok": bool(dchk["via_currents_agree_ok"]),
        "p_sheet_agree_ok": bool(dchk["p_sheet_agree_ok"]),
        "v_in_agree_ok": bool(dchk["v_in_agree_ok"]),
        "tolerance_rel": float(dchk["tolerance_rel"]),
        "kcl_via_residual_rel": float(direct_metrics["kcl_via_residual_rel"]),
        "max_via_current_diff_rel_i_total": float(agr["max_via_current_diff_rel_i_total"]),
        "p_sheet_rel_diff": float(agr["p_sheet_rel_diff"]),
        "v_in_rel_diff": float(agr["v_in_rel_diff"]),
        "p_sheet_direct_w": float(agr["p_sheet_direct_w"]),
        "via_currents_a": [float(x) for x in dfe["via_currents_a"]] if len(dfe.get("via_currents_a") or []) == 20 else None,
    }

    # ---- self-consistency of the compact numbers -----------------------
    i_arr = np.asarray(coupled["via_currents_a"], dtype=float)
    i_total = float(coupon.total_current_a)
    sum_i = float(np.sum(i_arr))
    sum_i2 = float(np.sum(i_arr * i_arr))
    sharing_from_i = N_VIAS * sum_i2 / (sum_i * sum_i)
    r_b = float(coupon.analytical()["single_via_r_dc_ohm"])
    p_barrel_identity = rel_diff(coupled["p_barrel_w"], r_b * sum_i2)
    p_sheet_identity = rel_diff(coupled["p_sheet_w"], coupled["r_sheet_eff_ohm"] * i_total**2)
    r_total_identity = rel_diff(
        coupled["r_total_eff_ohm"], coupled["r_sheet_eff_ohm"] + coupled["r_barrel_eff_ohm"]
    )
    p_total_identity = rel_diff(coupled["p_total_w"], coupled["p_sheet_w"] + coupled["p_barrel_w"])
    sharing_identity = abs(sharing_from_i - coupled["sharing_factor"]) / max(1.0, abs(coupled["sharing_factor"]))
    v_in_identity = rel_diff(coupled["v_in_v"], coupled["r_total_eff_ohm"] * i_total)
    self_consistency = {
        "sum_current_within_1e_5_A": bool(abs(sum_i - i_total) <= 1e-5),
        "no_negative_via_current": bool(float(np.min(i_arr)) >= -1e-9),
        "sharing_identity_rel_diff": float(sharing_identity),
        "sharing_identity_ok": bool(sharing_identity < 1e-8),
        "p_barrel_identity_rel_diff": float(p_barrel_identity),
        "p_barrel_identity_ok": bool(p_barrel_identity < 1e-8),
        "p_sheet_identity_rel_diff": float(p_sheet_identity),
        "p_sheet_identity_ok": bool(p_sheet_identity < 1e-8),
        "r_total_identity_rel_diff": float(r_total_identity),
        "r_total_identity_ok": bool(r_total_identity < 1e-8),
        "p_total_identity_rel_diff": float(p_total_identity),
        "p_total_identity_ok": bool(p_total_identity < 1e-8),
        "v_in_identity_rel_diff": float(v_in_identity),
        "v_in_identity_ok": bool(v_in_identity < 1e-8),
    }
    self_ok = all(
        bool(self_consistency[k])
        for k in (
            "sum_current_within_1e_5_A",
            "no_negative_via_current",
            "sharing_identity_ok",
            "p_barrel_identity_ok",
            "p_sheet_identity_ok",
            "r_total_identity_ok",
            "p_total_identity_ok",
            "v_in_identity_ok",
        )
    )

    extra_checks.update(
        {
            "summary_extraction_solves_ok": bool(
                extraction_checks["n_solves"] == N_PORTS
                and extraction_checks["port_names_ok"]
                and extraction_checks["reciprocity_ok"]
                and extraction_checks["row_sum_ok"]
                and extraction_checks["passivity_ok"]
                and extraction_checks["block_power_ok"]
                and extraction_checks["mesh_consistent"]
            ),
            "summary_network_kcl_ok": bool(network_checks["kcl_ok"]),
            "summary_network_energy_ok": bool(network_checks["energy_ok"]),
            "summary_network_power_identity_ok": bool(network_checks["power_identity_ok"]),
            "summary_network_barrel_law_ok": bool(network_checks["barrel_law_ok"]),
            "summary_network_non_negativity_ok": bool(network_checks["non_negativity_ok"]),
            "summary_direct_femm_ok": bool(
                direct_checks["status"] == "PASSED"
                and direct_checks["femm_kcl_ok"]
                and direct_checks["via_currents_agree_ok"]
                and direct_checks["p_sheet_agree_ok"]
                and direct_checks["v_in_agree_ok"]
            ),
            "summary_self_consistency_ok": bool(self_ok),
            "summary_mesh_matches_reference": bool(mesh_block["matches_reference"]),
        }
    )
    failed_checks = sorted(
        {k for k, v in layout_checks.items() if not v}
        | {k for k, v in extra_checks.items() if not v}
    )
    status = "VERIFIED" if bool(layout_res.get("status") == "VERIFIED" and not failed_checks) else "FAILED"
    verified = bool(status == "VERIFIED")

    comparison: dict[str, Any] = {}
    if fixed_block.get("metrics"):
        ref_metrics = fixed_block["metrics"]
        for key in COMPARISON_KEYS:
            old = float(ref_metrics[key])
            new = float(coupled[key])
            comparison[key] = {
                "fixed0v": old,
                "coupled": new,
                "delta": new - old,
                "rel_change": (new - old) / old if old != 0.0 else None,
            }

    timings = {
        "extraction_s": float((layout_res.get("timings_s") or {}).get("extraction_s", float("nan"))),
        "direct_femm_s": float((layout_res.get("timings_s") or {}).get("direct_femm_s", float("nan"))),
    }
    if worker_wall_s is not None:
        timings["worker_wall_s"] = float(worker_wall_s)

    entry: dict[str, Any] = {
        "label": spec["label"],
        "coupon_id": cid,
        "fixed0v_rank": int(spec["fixed0v_rank"]),
        "fixed0v_role": (
            "best_fixed0v"
            if spec["label"] == "best_fixed0v"
            else ("worst_fixed0v" if spec["label"] == "worst_fixed0v" else "other")
        ),
        "status": status,
        "verified": verified,
        "failed_checks": failed_checks,
        "tier": TIER,
        "design": _design_block(coupon),
        "barrel_resistance": {
            "formula": "R_b = rho(T) * L_barrel / (pi * t * (d_finished + t))",
            "rho_effective_ohm_m": float(coupon.effective_resistivity()),
            "temp_c": float(coupon.temp_c),
            "single_via_r_dc_ohm": r_b,
            "via_barrel_area_m2": float(coupon.analytical()["via_barrel_area_m2"]),
        },
        "fixed_zero_volt_reference": fixed_block,
        "coupled": coupled,
        "comparison": comparison,
        "loss_budget_66p64a_20c": layout_budget_block(coupled),
        "mesh": mesh_block,
        "checks": {
            "all_layout_checks_ok": bool(layout_checks and all(layout_checks.values())),
            "failed_checks": failed_checks,
            "layout_checks": layout_checks,
            "extra_summary_checks": extra_checks,
            "extraction": extraction_checks,
            "network": network_checks,
            "direct_femm": direct_checks,
            "self_consistency": self_consistency,
        },
        "timings_s": timings,
        "provenance": provenance or {"source": source, "worker_wall_s": worker_wall_s},
        "raw_artifacts": raw_manifest or {"file_count": 0, "total_bytes": 0, "files": []},
    }
    return entry


# ---------------------------------------------------------------------------
# Reuse of existing best/worst probe results (validation + raw materialization)
# ---------------------------------------------------------------------------


def probe_raw_file_hashes(probe_layout: dict[str, Any]) -> dict[str, bool]:
    checks: dict[str, bool] = {}
    ex_art = (probe_layout.get("extraction") or {}).get("artifacts") or {}
    for key in ("femm_input", "femm_solution"):
        stored = ex_art.get(key + "_sha256")
        p = ex_art.get(key)
        ok = False
        if stored and p:
            rp = resolve_repo_path(p)
            ok = bool(rp.exists() and sha256_file(rp) == stored)
        checks["extraction_" + key + "_sha256_matches"] = ok
    d_art = (
        ((probe_layout.get("direct_femm_verification") or {}).get("femm") or {}).get("artifacts") or {}
    )
    for key in ("femm_input", "femm_solution"):
        stored = d_art.get(key + "_sha256")
        p = d_art.get(key)
        ok = False
        if stored and p:
            rp = resolve_repo_path(p)
            ok = bool(rp.exists() and sha256_file(rp) == stored)
        checks["direct_" + key + "_sha256_matches"] = ok
    return checks


def validate_reuse(
    probe: dict[str, Any],
    probe_layout: dict[str, Any],
    spec: dict[str, Any],
    reference: dict[str, Any] | None,
) -> dict[str, Any]:
    """Re-validate an existing probe layout before reusing its numbers.

    Checks coupon/口径 agreement, extraction/fixed-0 V/direct raw hashes, mesh
    equality with the current layout_n20 reference, and recomputes both the
    coupled and fixed-0 V solutions from the stored conductance matrix.
    """
    coupon: FemmViaCoupon = spec["coupon"]
    cid = coupon.coupon_id
    checks: dict[str, bool] = {}
    reasons: list[str] = []
    max_recompute_diff = float("nan")

    def _check(name: str, cond: bool, reason: str) -> None:
        checks[name] = bool(cond)
        if not cond:
            reasons.append(f"{name}: {reason}")

    try:
        _check(
            "probe_status_verified",
            bool(probe.get("status") == "VERIFIED" and probe.get("verified") is True),
            f"probe status={probe.get('status')!r}",
        )
        _check(
            "layout_status_verified",
            bool(probe_layout.get("status") == "VERIFIED" and probe_layout.get("verified") is True),
            f"layout status={probe_layout.get('status')!r}",
        )
        _check("layout_failed_checks_empty", not probe_layout.get("failed_checks"), str(probe_layout.get("failed_checks")))
        _check("coupon_id_matches", probe_layout.get("coupon_id") == cid, str(probe_layout.get("coupon_id")))
        _check("probe_coupon_matches", coupon_matches(coupon, probe_layout.get("coupon")), "probe coupon fields differ")
        _check("reference_available", reference is not None, "layout_n20 reference JSON missing")
        if reference is None:
            return {"passed": False, "checks": checks, "reasons": reasons, "max_rel_diff_recomputed_vs_stored": None}
        _check("reference_coupon_matches", coupon_matches(coupon, reference["data"].get("coupon")), "reference coupon fields differ")
        _check("reference_status_passed", reference["data"].get("status") == "PASSED", str(reference["data"].get("status")))
        _check("reference_femm_hashes_ok", all(reference["hash_checks"].values()), str(reference["hash_checks"]))

        ex = probe_layout.get("extraction") or {}
        _check("extraction_n_solves_21", int(ex.get("n_solves") or 0) == N_PORTS, str(ex.get("n_solves")))
        _check("extraction_port_names_ok", ex.get("port_names") == PORT_NAMES, "port names/order differ")
        g_raw = np.asarray(ex.get("conductance_s"), dtype=float)
        _check(
            "extraction_G_shape_finite",
            bool(g_raw.shape == (N_PORTS, N_PORTS) and np.all(np.isfinite(g_raw))),
            f"shape={g_raw.shape}",
        )
        ec = ex.get("checks") or {}
        _check("extraction_reciprocity_ok", float(ec.get("reciprocity_rel", float("inf"))) < 1e-2, str(ec.get("reciprocity_rel")))
        _check("extraction_row_sum_ok", float(ec.get("row_sum_sym_rel", float("inf"))) < 1e-4, str(ec.get("row_sum_sym_rel")))
        _check(
            "extraction_passivity_ok",
            bool(ec.get("passivity_ok") and ec.get("vv_positive_definite_ok")),
            "passivity/vv PD failed",
        )
        _check(
            "extraction_block_power_ok",
            float(ec.get("max_block_vs_driven_power_rel", float("inf"))) < 1e-2,
            str(ec.get("max_block_vs_driven_power_rel")),
        )
        _check("extraction_same_mesh_ok", bool(ec.get("same_mesh_counts_all_ports")), "mesh counts differ across ports")

        ref_mesh = reference["data"].get("mesh") or {}
        ex_mesh = ex.get("mesh") or {}
        _check(
            "extraction_mesh_matches_reference",
            bool(
                ex_mesh.get("reported_nodes") == ref_mesh.get("reported_nodes")
                and ex_mesh.get("reported_elements") == ref_mesh.get("reported_elements")
            ),
            f"extraction {ex_mesh.get('reported_nodes')}/{ex_mesh.get('reported_elements')} vs ref {ref_mesh.get('reported_nodes')}/{ref_mesh.get('reported_elements')}",
        )

        # ---- recompute coupled + fixed-0 V from stored G -----------------
        r_b = float(coupon.analytical()["single_via_r_dc_ohm"])
        net2 = solve_coupled_network(ex.get("conductance_s"), r_b, coupon.total_current_a)
        cm2 = coupon_resistance_metrics(
            coupon, net2["via_currents_a"], net2["p_sheet_w"], p_barrel_w=net2["p_barrel_w"]
        )
        stored_cm = (probe_layout.get("comparison") or {}).get("coupled") or {}
        recompute_diffs = {
            key: rel_diff(float(cm2[key]), float(stored_cm[key]))
            for key in (
                "sharing_factor",
                "geometry_factor_total",
                "geometry_factor_sheet",
                "r_sheet_eff_ohm",
                "r_barrel_eff_ohm",
                "r_total_eff_ohm",
                "p_sheet_w",
                "p_barrel_w",
                "p_total_w",
                "via_current_max_over_mean",
                "via_current_min_over_mean",
            )
            if key in stored_cm
        }
        max_recompute_diff = max(recompute_diffs.values()) if recompute_diffs else float("inf")
        _check(
            "recomputed_coupled_matches_stored",
            bool(len(recompute_diffs) == 11 and max_recompute_diff < 1e-8),
            f"max rel diff {max_recompute_diff:.3e}",
        )
        stored_i = [float(x) for x in (probe_layout.get("coupled_model") or {}).get("via_currents_a") or []]
        i_diff = (
            max(abs(a - b) for a, b in zip(net2["via_currents_a"], stored_i)) / float(coupon.total_current_a)
            if len(stored_i) == N_VIAS
            else float("inf")
        )
        _check("recomputed_via_currents_match_stored", bool(i_diff < 1e-10), f"max |dI|/I_total={i_diff:.3e}")
        _check("recomputed_network_passed", net2["status"] == "PASSED", str(net2["status"]))

        nc = ((probe_layout.get("coupled_model") or {}).get("network") or {}).get("checks") or {}
        _check(
            "stored_network_checks_ok",
            bool(
                nc.get("kcl_ok")
                and nc.get("energy_ok")
                and nc.get("power_identity_ok")
                and nc.get("barrel_law_ok")
                and nc.get("non_negativity_ok")
                and float(nc.get("kcl_residual_rel", 1.0)) < 1e-6
                and float(nc.get("energy_balance_residual_rel", 1.0)) < 1e-6
            ),
            "network KCL/energy/non-negativity checks failed",
        )

        # ---- fixed-0 V reference agreement -------------------------------
        ref_eval = reference_fixed0v_metrics(coupon, reference)
        _check("reference_metrics_wrapper_ok", bool(ref_eval["consistent_with_reference_json"]), str(ref_eval["max_rel_diff_vs_reference_json"]))
        fx2 = solve_fixed_zero_volt_network(ex.get("conductance_s"), coupon.total_current_a)
        ref_i = ref_eval["via_currents_a"]
        fx_cur_diff = max(abs(float(a) - float(b)) for a, b in zip(fx2["via_currents_a"], ref_i)) / float(
            coupon.total_current_a
        )
        fx_p_rel = rel_diff(fx2["p_sheet_w"], ref_eval["metrics"]["p_sheet_w"])
        fx_share_diff = abs(float(fx2["sharing_factor"]) - float(ref_eval["metrics"]["sharing_factor"]))
        _check(
            "recomputed_fixed0v_matches_reference",
            bool(fx_cur_diff < 1e-2 and fx_p_rel < 1e-2 and fx_share_diff < 1e-3),
            f"dI={fx_cur_diff:.3e}, dP={fx_p_rel:.3e}, dS={fx_share_diff:.3e}",
        )
        rec_ref = probe_layout.get("fixed_zero_volt_reference") or {}
        rec_i = [float(x) for x in rec_ref.get("via_currents_a") or []]
        rec_i_diff = (
            max(abs(a - b) for a, b in zip(rec_i, ref_i)) / float(coupon.total_current_a)
            if len(rec_i) == N_VIAS
            else float("inf")
        )
        rec_m = rec_ref.get("metrics") or {}
        rec_p_diff = rel_diff(float(rec_m.get("p_sheet_w", float("nan"))), float(ref_eval["metrics"]["p_sheet_w"]))
        rec_s_diff = rel_diff(float(rec_m.get("sharing_factor", float("nan"))), float(ref_eval["metrics"]["sharing_factor"]))
        rec_kg_diff = rel_diff(
            float(rec_m.get("geometry_factor_total", float("nan"))),
            float(ref_eval["metrics"]["geometry_factor_total"]),
        )
        _check(
            "probe_recorded_reference_equals_current_reference",
            bool(rec_ref.get("status") == "PASSED" and rec_i_diff < 1e-9 and rec_p_diff < 1e-9 and rec_s_diff < 1e-9 and rec_kg_diff < 1e-9),
            f"dI={rec_i_diff:.3e}, dP={rec_p_diff:.3e}, dS={rec_s_diff:.3e}, dKg={rec_kg_diff:.3e}",
        )

        # ---- direct FEMM check -------------------------------------------
        direct = probe_layout.get("direct_femm_verification") or {}
        dfe = direct.get("femm") or {}
        dchk = direct.get("checks") or {}
        agr = direct.get("agreement") or {}
        _check("direct_status_passed", dfe.get("status") == "PASSED", str(dfe.get("status")))
        _check(
            "direct_checks_ok",
            bool(
                dchk.get("via_currents_agree_ok")
                and dchk.get("p_sheet_agree_ok")
                and dchk.get("v_in_agree_ok")
                and dchk.get("femm_kcl_ok")
                and float((dfe.get("metrics") or {}).get("kcl_via_residual_rel", 1.0)) < 1e-5
            ),
            "direct FEMM checks failed",
        )
        _check(
            "direct_agreement_within_tolerance",
            bool(
                float(agr.get("max_via_current_diff_rel_i_total", 1.0)) < 1e-2
                and float(agr.get("p_sheet_rel_diff", 1.0)) < 1e-2
                and float(agr.get("v_in_rel_diff", 1.0)) < 1e-2
            ),
            "direct FEMM agreement exceeds 1% tolerance",
        )
        d_i = [float(x) for x in dfe.get("via_currents_a") or []]
        di_vs_net = (
            max(abs(a - b) for a, b in zip(d_i, net2["via_currents_a"])) / float(coupon.total_current_a)
            if len(d_i) == N_VIAS
            else float("inf")
        )
        _check("direct_via_currents_match_network", bool(di_vs_net < 1e-2), f"max |dI|/I_total={di_vs_net:.3e}")
        _check("direct_via_count_20", bool(len(d_i) == N_VIAS), str(len(d_i)))

        # ---- stored layout checks + raw hashes ---------------------------
        layout_checks = probe_layout.get("checks") or {}
        _check(
            "probe_layout_checks_all_true",
            bool(layout_checks and all(bool(v) for v in layout_checks.values())),
            str([k for k, v in layout_checks.items() if not v]),
        )
        raw_hashes = probe_raw_file_hashes(probe_layout)
        _check("probe_raw_femm_hashes_ok", all(raw_hashes.values()), str(raw_hashes))
        checks.update({k: bool(v) for k, v in raw_hashes.items()})
    except Exception as exc:  # any unexpected inconsistency rejects reuse
        checks["validation_exception"] = False
        reasons.append(f"validation_exception: {exc!r}")

    return {
        "passed": bool(not reasons and checks and all(checks.values())),
        "checks": checks,
        "reasons": reasons,
        "max_rel_diff_recomputed_vs_stored": (None if not math.isfinite(max_recompute_diff) else float(max_recompute_diff)),
    }


def extraction_matrix_payload(coupon_id: str, extraction: dict[str, Any]) -> dict[str, Any]:
    return {
        "coupon_id": coupon_id,
        "method": extraction.get("method"),
        "port_names": extraction.get("port_names"),
        "n_ports": extraction.get("n_ports"),
        "n_vias": extraction.get("n_vias"),
        "n_solves": extraction.get("n_solves"),
        "conductance_s": extraction.get("conductance_s"),
        "raw_conductance_s": extraction.get("raw_conductance_s"),
        "checks": extraction.get("checks"),
        "mesh": extraction.get("mesh"),
        "settings": extraction.get("settings"),
        "problem_info": extraction.get("problem_info"),
        "solves": extraction.get("solves"),
        "elapsed_s": extraction.get("elapsed_s"),
        "per_solve_elapsed_s": extraction.get("per_solve_elapsed_s"),
        "note": (
            "extracted 21x21 port conductance matrix (port 0 = IN, ports 1..20 = via electrodes); "
            "temporary raw file recorded in the summary manifest and deleted with the temp directory"
        ),
    }


def materialize_reused_raw(
    probe_layout: dict[str, Any], temp_root: Path, coupon_id: str
) -> dict[str, Any]:
    """Copy the pre-existing n20_raw FEMM files of a reused layout into the run temp dir."""
    src_root = None
    ex_art = (probe_layout.get("extraction") or {}).get("artifacts") or {}
    out: dict[str, Any] = {}
    for key in ("femm_input", "femm_solution"):
        src = resolve_repo_path(ex_art[key])
        if src_root is None:
            src_root = src.parent.parent
        stored = ex_art[key + "_sha256"]
        if not (src.exists() and sha256_file(src) == stored):
            raise ValueError(f"existing extraction raw file hash mismatch: {src}")
        dst = temp_root / coupon_id / "extraction" / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if sha256_file(dst) != stored:
            raise ValueError(f"copied extraction raw file hash mismatch: {dst}")
        out["extraction_" + key] = str(dst)
    d_art = (
        ((probe_layout.get("direct_femm_verification") or {}).get("femm") or {}).get("artifacts") or {}
    )
    for key in ("femm_input", "femm_solution"):
        src = resolve_repo_path(d_art[key])
        stored = d_art[key + "_sha256"]
        if not (src.exists() and sha256_file(src) == stored):
            raise ValueError(f"existing direct raw file hash mismatch: {src}")
        dst = temp_root / coupon_id / "coupled_direct" / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if sha256_file(dst) != stored:
            raise ValueError(f"copied direct raw file hash mismatch: {dst}")
        out["direct_" + key] = str(dst)
        if key == "femm_input":
            src_json = src.with_suffix(".json")
            if src_json.exists():
                dst_json = temp_root / coupon_id / "coupled_direct" / src_json.name
                shutil.copy2(src_json, dst_json)
                out["direct_json"] = str(dst_json)
    extraction = probe_layout.get("extraction") or {}
    atomic_write_json(
        temp_root / coupon_id / "extraction" / "extraction_port_matrix.json",
        extraction_matrix_payload(coupon_id, extraction),
    )
    atomic_write_json(temp_root / coupon_id / "layout_result.json", probe_layout)
    if src_root is not None:
        out["copied_from_n20_raw"] = str(src_root)
    return out


# ---------------------------------------------------------------------------
# Worker: one layout in its own process (real FEMM via FemmSession)
# ---------------------------------------------------------------------------


def worker_main(coupon_id: str, layout_root: str | Path, temp_root: str | Path) -> int:
    """Run one N=20 layout with real FEMM; write full result + raw files to temp_root."""
    temp_base = Path(temp_root)
    result_path = temp_base / coupon_id / "layout_result.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        specs = load_full_specs(layout_root)
        spec = next((s for s in specs if s["coupon_id"] == coupon_id), None)
        if spec is None:
            raise ValueError(f"unknown N=20 layout coupon_id {coupon_id!r}")
        coupon: FemmViaCoupon = spec["coupon"]
        # FemmSession.__enter__ acquires the shared cross-process FEMM lock and
        # __exit__ releases it; no manual lock handling is done here.
        with FemmSession() as session:
            layout_res = run_n20_layout_probe(
                coupon,
                label=spec["coupon_id"],
                session=session,
                layout_n20_root=layout_root,
                raw_artifact_dir=temp_base / coupon_id,
                write_raw_artifacts=True,
            )
        extraction = layout_res.get("extraction") or {}
        atomic_write_json(
            temp_base / coupon_id / "extraction" / "extraction_port_matrix.json",
            extraction_matrix_payload(coupon_id, extraction),
        )
        atomic_write_json(result_path, layout_res)
        return 0
    except BaseException as exc:  # record the real error, release session in context manager
        payload = {
            "coupon_id": coupon_id,
            "status": "FAILED",
            "error": repr(exc),
            "traceback_tail": traceback.format_exc()[-4000:],
            "timestamp_utc": utc_now(),
        }
        try:
            atomic_write_json(result_path, payload)
        except Exception:
            pass
        print(f"worker failed for {coupon_id}: {exc!r}", file=sys.stderr)
        return 1


# ---------------------------------------------------------------------------
# Parent: orchestration, timeout, checkpoints, raw manifest, deletion
# ---------------------------------------------------------------------------


def scan_dir_manifest(directory: Path, temp_root: Path) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    if directory.exists():
        for f in sorted(p for p in directory.rglob("*") if p.is_file()):
            files.append(
                {
                    "path": f.relative_to(temp_root).as_posix(),
                    "size_bytes": int(f.stat().st_size),
                    "sha256": sha256_file(f),
                }
            )
    return {
        "file_count": len(files),
        "total_bytes": int(sum(f["size_bytes"] for f in files)),
        "files": files,
    }


def scan_all_raw_manifests(temp_root: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    per_layout: dict[str, dict[str, Any]] = {}
    if temp_root.exists():
        for cid_dir in sorted(p for p in temp_root.iterdir() if p.is_dir()):
            per_layout[cid_dir.name] = scan_dir_manifest(cid_dir, temp_root)
    total_files = sum(m["file_count"] for m in per_layout.values())
    total_bytes = sum(m["total_bytes"] for m in per_layout.values())
    return per_layout, {"total_files": int(total_files), "total_bytes": int(total_bytes)}


def cleanup_stale_lock_from_killed_worker(child_pid: int) -> bool:
    """Remove the FEMM lock file only if it was created by the killed worker PID."""
    try:
        lock = Path(FEMM_LOCK_PATH)
        if lock.exists():
            txt = lock.read_text(encoding="ascii", errors="replace")
            if f"pid={child_pid}" in txt:
                lock.unlink()
                return True
    except Exception:
        pass
    return False


def run_worker_layout(
    coupon_id: str,
    *,
    temp_root: Path,
    layout_root: Path,
    timeout_s: float,
) -> dict[str, Any]:
    """Run one layout worker subprocess with a hard timeout; never raises for layout errors."""
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--coupon-id",
        coupon_id,
        "--temp-root",
        str(temp_root),
        "--layout-n20-root",
        str(layout_root),
    ]
    result_path = temp_root / coupon_id / "layout_result.json"
    t0 = time.perf_counter()
    info: dict[str, Any] = {
        "ok": False,
        "timed_out": False,
        "returncode": None,
        "wall_s": None,
        "error": None,
        "stderr_tail": "",
        "stale_lock_removed": False,
    }
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out_b, err_b = proc.communicate(timeout=max(1.0, float(timeout_s)))
        info["returncode"] = proc.returncode
        info["stderr_tail"] = err_b.decode("utf-8", errors="replace")[-1500:]
    except subprocess.TimeoutExpired:
        info["timed_out"] = True
        info["error"] = f"worker timed out after {timeout_s:g} s"
        proc.kill()
        try:
            out_b, err_b = proc.communicate(timeout=30)
            info["stderr_tail"] = err_b.decode("utf-8", errors="replace")[-1500:]
        except Exception:
            pass
        info["stale_lock_removed"] = cleanup_stale_lock_from_killed_worker(proc.pid)
        info["wall_s"] = float(time.perf_counter() - t0)
        return info
    info["wall_s"] = float(time.perf_counter() - t0)
    if info["timed_out"]:
        return info
    if not result_path.exists():
        info["error"] = (
            f"worker exited with code {info['returncode']} and wrote no result JSON; "
            f"stderr tail: {info['stderr_tail'][-400:]}"
        )
        return info
    try:
        res = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:
        info["error"] = f"cannot parse worker result JSON: {exc!r}"
        return info
    if res.get("status") == "FAILED" and "error" in res and "comparison" not in res:
        info["error"] = f"worker error: {res.get('error')}"
        info["worker_traceback_tail"] = res.get("traceback_tail")
        return info
    if res.get("coupon_id") != coupon_id:
        info["error"] = f"worker result coupon_id {res.get('coupon_id')!r} != {coupon_id!r}"
        return info
    info["ok"] = True
    info["result"] = res
    return info


def base_payload(
    specs: list[dict[str, Any]],
    *,
    existing_probe_path: Path,
    temp_root: Path,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "status": "PARTIAL",
        "verified": False,
        "complete": False,
        "tier": TIER,
        "scope": (
            "BENCHMARK-001 all 12 N=20 layouts (r5c4/r4c5 x rect/staggered x pitch 1.0/1.2/1.4 mm, "
            "pad_width 6.5 mm): coupled via-barrel-resistance model on a DC 0 Hz 2-D planar FEMM "
            "current-flow sheet with lumped barrel resistors R_b(20 degC); fixed-0 V reference "
            "metrics read-only from layout_n20 artifacts; teaching coupon; NOT_RELEASED; no AC / "
            "3-D / thermal claim; LAYOUT_SCAN samples are not for surrogate training/evaluation"
        ),
        "timestamp_utc": utc_now(),
        "benchmark": BENCHMARK,
        "method": {
            "name": "multi-port sheet conductance extraction + series barrel-resistance coupling (all 12 N=20 layouts)",
            "extraction_solves_per_layout": "N+1 = 21 (port 0 = inlet, ports 1..20 = via electrodes)",
            "solves_per_layout_total": "22 FEMM current-flow solves: 21 extraction (port p = 1 V, others 0 V; same mesh reused) + 1 direct check with inlet = 1 A and via electrodes at the coupled potentials",
            "linear_system": "(I_N + G_vv diag(R_b)) I = -G_vi V_in ; I_total = G_ii V_in + G_iv diag(R_b) I",
            "sign_convention": "G maps port voltages to currents injected into the sheet; I_k = -J_via,k leaves the sheet into barrel k; v_k = R_b I_k; common return 0 V",
            "fixed0v_reference": "existing artifacts/data_factory/femm_layout_n20/<coupon_id>/<coupon_id>.json loaded read-only",
            "best_worst_reuse": "two legacy best/worst layouts reused from artifacts/data_factory/femm_coupled_probe/n20_coupled_probe.json after re-validation; the other 10 layouts run with real FEMM",
            "direct_check": "one extra FEMM solve per layout with inlet prescribed 1 A and each via electrode held at the coupled potential v_k",
            "femm_lock_path": str(FEMM_LOCK_PATH),
            "femm_lock_owner": "adapter.FemmSession.__enter__/__exit__ (built-in cross-process lock; one session per layout worker, not acquired manually)",
            "timeout_and_checkpoint": "each new layout runs in its own worker subprocess with a hard timeout; the compact summary JSON is checkpointed atomically after every completed layout",
            "raw_artifact_handling": "raw .fec/.anc, extraction_port_matrix.json (21x21 G / raw G / solve log) and layout_result.json are written under the temp root, hashed into the summary manifest, then deleted",
            "loss_budget_convention": "P_barrel(66.64 A RMS, 20 degC) = p_barrel_w(1 A, 20 degC) * 66.64^2; pass if <= 0.25 W; N_min = ceil(20 * P / 0.25) assuming S fixed with N (same convention as scripts/assess_n20_coupled_loss.py)",
        },
        "common_parameters": {
            **N20_COMMON_PARAMETERS,
            "pad_width_mm": 6.5,
            "n_vias": N_VIAS,
            "benchmark": BENCHMARK,
            "layout_scan_convention": "n_rows maps to y, n_cols maps to x; pitch_x = pitch_y = pitch_mm",
        },
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "femm": femm_environment(),
            "solver": "FEMM 4.2 22Oct2023 / pyfemm 0.1.4",
        },
        "port_order": list(PORT_NAMES),
        "layout_scan_reference": "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json (read-only)",
        "existing_probe_source": str(existing_probe_path),
        "temp_root": str(temp_root),
        "layouts": [],
        "summary": {},
        "ranking": {},
        "checks": {},
        "reuse": {},
        "limitations": [
            "DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.",
            "2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss, magnetic/core effects.",
            "Barrel resistance is a lumped constant R_b(20 degC) per via (d_finished=0.30 mm, plating 25 um, L=1.60 mm); no barrel current crowding, no temperature rise/thermal feedback.",
            "The 2-D sheet still models each via hole as an insulating circle with an equipotential wall boundary; G is exact for the extracted FEMM discretisation, not for continuum physics beyond it.",
            "Mesh-size / arc-segment convergence of the coupled N=20 K_geom was not re-run here; the mesh matches the existing layout_n20 fixed-0 V solves (0.15 mm block mesh, 12 deg arc segments).",
            "Layout_scan samples are engineering studies only and must not enter model training/evaluation splits (LAYOUT_SCAN).",
            "The 66.64 A RMS via-group value is a teaching assumption, never DC output current and never a manufacturer parameter; N_min with fixed S is an order-of-magnitude teaching estimate, not a design rule.",
            "Teaching geometry; NOT_RELEASED, not fabrication-ready, not insulation or thermal qualified.",
        ],
        "raw_artifacts": {
            "temp_root": str(temp_root),
            "note": "run in progress or not finalized; per-layout file lists are attached to layouts[*].raw_artifacts",
        },
    }


def refresh_payload(
    payload: dict[str, Any],
    layouts: list[dict[str, Any]],
    specs: list[dict[str, Any]],
    *,
    reuse_state: dict[str, Any],
    raw_global: dict[str, Any] | None = None,
    finalize: bool = False,
) -> None:
    expected_ids = {s["coupon_id"] for s in specs}
    payload["layouts"] = sorted(layouts, key=lambda l: int(l["fixed0v_rank"]))
    payload["summary"] = summarize_verified_layouts(payload["layouts"])
    payload["ranking"] = compute_ranking(payload["layouts"])
    payload["reuse"] = reuse_state
    n = len(payload["layouts"])
    nver = sum(1 for l in payload["layouts"] if l.get("status") == "VERIFIED")
    complete = bool(n == 12)
    checks = {
        "all_12_layouts_attempted": complete,
        "unique_coupon_ids": bool(len({l["coupon_id"] for l in payload["layouts"]}) == n),
        "expected_12_coupon_ids_match_scan": bool({l["coupon_id"] for l in payload["layouts"]} == expected_ids),
        "all_layouts_verified": bool(complete and nver == 12),
    }
    reuse_state["best_worst_both_reused"] = bool(
        all(cid in reuse_state.get("reused_coupon_ids", []) for cid in LEGACY_LABELS)
    )
    payload["checks"] = checks
    payload["complete"] = complete
    payload["verified"] = bool(complete and nver == 12 and all(checks.values()) and finalize)
    if payload["verified"]:
        payload["status"] = "VERIFIED"
    elif nver > 0:
        payload["status"] = "PARTIAL"
    elif complete:
        payload["status"] = "FAILED"
    else:
        payload["status"] = "PARTIAL"
    if raw_global is not None:
        payload["raw_artifacts"] = {**payload.get("raw_artifacts", {}), **raw_global}
    payload["timestamp_utc"] = utc_now()


def render_method_markdown(payload: dict[str, Any]) -> str:
    summary = payload.get("summary") or {}
    budget = summary.get("loss_budget_20c_66p64a") or {}
    sS = summary.get("coupled_sharing_factor") or {}
    sKt = summary.get("coupled_geometry_factor_total") or {}
    sKs = summary.get("coupled_geometry_factor_sheet") or {}
    pB = budget.get("p_barrel_w") or {}
    rank = payload.get("ranking") or {}
    raw = payload.get("raw_artifacts") or {}
    reuse = payload.get("reuse") or {}
    lines: list[str] = []
    lines.append("# BENCHMARK-001 N=20 coupled via-barrel-resistance run — all 12 layouts (method + compact summary)")
    lines.append("")
    lines.append(f"- Status: **{payload.get('status')}** (`{payload.get('tier')}`; DC 0 Hz 2-D planar research model only; **NOT_RELEASED**)")
    lines.append(f"- Generated (UTC): {payload.get('timestamp_utc')}")
    lines.append(f"- Layouts: {summary.get('n_verified', 0)}/{summary.get('n_expected', 12)} VERIFIED (attempted {summary.get('n_layouts_total', 0)})")
    lines.append("- Scope: BENCHMARK-001 N=20 (r5c4/r4c5 x rect/staggered x pitch 1.0/1.2/1.4 mm, pad_width 6.5 mm); "
                 "DC 0 Hz, 2-D planar, isothermal, lumped via-barrel resistors; no AC skin/proximity/eddy loss, no 3-D barrel, no thermal feedback; teaching coupon, not fabrication-ready.")
    lines.append("")
    lines.append("## Method")
    lines.append("")
    lines.append("1. Each layout extracts the 21x21 sheet conductance matrix G with N+1 = 21 FEMM current-flow solves "
                 "(port 0 = inlet, ports 1..20 = via electrodes, row-major hole order). Solve p sets port p = 1 V and all other ports = 0 V; "
                 "port currents injected into the sheet form column p of G; the mesh is built once and reused across all 21 excitations.")
    lines.append("2. Each via electrode k is connected to the common 0 V return through its lumped barrel resistor "
                 "R_b = rho(T) * L_barrel / (pi * t * (d_finished + t)) at 20 degC (0.30 mm finished hole, 25 um plating, 1.60 mm barrel, "
                 "rho(20 degC) = 1.724e-8 Ohm*m -> 1.080647 mOhm per via, 20 vias). The coupled network "
                 "(I_N + G_vv diag(R_b)) I = -G_vi V_in with I_total = G_ii V_in + G_iv diag(R_b) I is solved exactly in one linear solve.")
    lines.append("3. One extra direct FEMM solve per layout fixes the inlet current at 1 A and holds each via electrode at the coupled potential v_k to verify the sheet solution.")
    lines.append("4. Fixed-0 V reference metrics are read-only from `artifacts/data_factory/femm_layout_n20/<coupon_id>/<coupon_id>.json` (existing L2 DC adapter results).")
    reused = reuse.get("reused_coupon_ids") or []
    computed = reuse.get("computed_coupon_ids") or []
    lines.append(f"5. Reuse: {len(reused)} layouts reused from `n20_coupled_probe.json` after coupon/口径 re-validation and recomputation from stored G "
                 f"({', '.join(reused) if reused else 'none'}); {len(computed)} layouts run with real FEMM in this run ({', '.join(computed) if computed else 'none'}).")
    lines.append("6. New layouts run serially, one worker subprocess per layout with a hard timeout; each worker uses `FemmSession` (built-in cross-process lock). "
                 "The compact JSON summary is checkpointed atomically after every layout; failures are recorded without discarding completed layouts.")
    lines.append("")
    lines.append("## Raw artifacts")
    lines.append("")
    lines.append(f"- Temporary root: `{raw.get('temp_root')}`")
    lines.append(f"- Recorded raw files: {raw.get('total_files')} files, {raw.get('total_bytes')} bytes; per-layout file list/size/SHA-256 is in `layouts[*].raw_artifacts`.")
    lines.append(f"- Deleted after summary: {raw.get('deleted_after_summary')} (temp root exists after delete: {raw.get('temp_root_exists_after_delete')}). "
                 "Reused best/worst raw files were copied from the pre-existing `artifacts/data_factory/femm_coupled_probe/n20_raw` (originals retained untouched); the temp copies were deleted.")
    lines.append("")
    lines.append("## Key results (compact, from summary JSON)")
    lines.append("")
    if sS:
        lines.append(f"- Coupled sharing factor S: {sS['min']:.4f} ({sS['min_coupon_id']}) .. {sS['max']:.4f} ({sS['max_coupon_id']}), mean {sS['mean']:.4f}")
    if sKt:
        lines.append(f"- Coupled K_geom,total: {sKt['min']:.4f} ({sKt['min_coupon_id']}) .. {sKt['max']:.4f} ({sKt['max_coupon_id']}), mean {sKt['mean']:.4f}")
    if sKs:
        lines.append(f"- Coupled K_geom,sheet: {sKs['min']:.4f} .. {sKs['max']:.4f}, mean {sKs['mean']:.4f}")
    if pB:
        lines.append(f"- Barrel loss at 66.64 A RMS, 20 degC: {pB['min']:.4f} W .. {pB['max']:.4f} W, mean {pB['mean']:.4f} W")
    if budget:
        lines.append(f"- 0.25 W barrel-budget passes at 20 degC: {budget.get('pass_count_0p25w')}/{summary.get('n_verified')} layouts; "
                     f"fixed-S N_min range: {budget.get('n_min_fixed_S_range')} (same convention as scripts/assess_n20_coupled_loss.py)")
    if rank:
        lines.append(f"- Best/worst by coupled K_geom,total: {rank.get('coupled_best_coupon_id')} / {rank.get('coupled_worst_coupon_id')}; "
                     f"best/worst preserved vs fixed-0 V ranking: {rank.get('best_and_worst_preserved')}")
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    for item in payload.get("limitations", []):
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def finalize_and_delete_temp(
    payload: dict[str, Any],
    layouts: list[dict[str, Any]],
    specs: list[dict[str, Any]],
    *,
    temp_root: Path,
    out_path: Path,
    method_md_path: Path,
    reuse_state: dict[str, Any],
    keep_temp: bool,
) -> dict[str, Any]:
    # Refresh per-layout raw manifests from the actual temp directory contents.
    per_layout, raw_global = scan_all_raw_manifests(temp_root)
    for lay in layouts:
        lay["raw_artifacts"] = per_layout.get(
            lay["coupon_id"], {"file_count": 0, "total_bytes": 0, "files": []}
        )
    source_note = (
        "per-layout file list / size_bytes / sha256 under temp_root; reused best/worst raw files "
        "were copied from pre-existing n20_raw (originals untouched) and the temp copies were deleted"
    )
    raw_block = {
        "temp_root": str(temp_root),
        "manifest_scope": source_note,
        "total_files": raw_global["total_files"],
        "total_bytes": raw_global["total_bytes"],
        "total_bytes_mib": round(raw_global["total_bytes"] / (1024 * 1024), 4),
        "deleted_after_summary": False,
        "deleted_bytes": 0,
        "temp_root_exists_after_delete": temp_root.exists(),
        "kept_by_request": bool(keep_temp),
    }
    refresh_payload(payload, layouts, specs, reuse_state=reuse_state, raw_global=raw_block, finalize=True)
    atomic_write_json(out_path, payload)

    deleted = False
    delete_error: str | None = None
    if not keep_temp:
        try:
            if temp_root.exists():
                shutil.rmtree(temp_root)
            deleted = not temp_root.exists()
        except Exception as exc:
            delete_error = repr(exc)
    raw_block["deleted_after_summary"] = bool(deleted)
    raw_block["deleted_bytes"] = int(raw_global["total_bytes"] if deleted else 0)
    raw_block["temp_root_exists_after_delete"] = bool(temp_root.exists())
    raw_block["deleted_at_utc"] = utc_now() if deleted else None
    if delete_error:
        raw_block["delete_error"] = delete_error
    payload["raw_artifacts"] = raw_block
    payload["checks"]["raw_temp_dir_deleted"] = bool(deleted) if not keep_temp else False
    payload["checks"]["raw_temp_dir_not_required"] = bool(keep_temp)
    payload["verified"] = bool(
        payload.get("complete")
        and payload.get("summary", {}).get("n_verified") == 12
        and all(
            v
            for k, v in payload["checks"].items()
            if k not in ("raw_temp_dir_deleted", "raw_temp_dir_not_required")
        )
        and (deleted or keep_temp)
    )
    payload["status"] = (
        "VERIFIED"
        if payload["verified"]
        else ("PARTIAL" if payload.get("summary", {}).get("n_verified", 0) > 0 else "FAILED")
    )
    atomic_write_json(out_path, payload)
    method_md_path.parent.mkdir(parents=True, exist_ok=True)
    method_md_path.write_text(render_method_markdown(payload), encoding="utf-8")
    return payload


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    out_path = Path(args.out)
    method_md_path = Path(args.method_md) if args.method_md else out_path.with_name("n20_coupled_full_method.md")
    temp_root = Path(args.temp_root)
    layout_root = Path(args.layout_n20_root)
    existing_probe_path = Path(args.existing_probe)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if temp_root.exists():
        if args.overwrite_temp:
            shutil.rmtree(temp_root)
        elif any(temp_root.iterdir()):
            raise RuntimeError(
                f"temp root {temp_root} already exists and is not empty; pass --overwrite-temp to clear it"
            )
    temp_root.mkdir(parents=True, exist_ok=True)

    specs = load_full_specs(layout_root)
    spec_by_id = {s["coupon_id"]: s for s in specs}
    t_start = time.perf_counter()

    payload = base_payload(specs, existing_probe_path=existing_probe_path, temp_root=temp_root)
    reuse_state: dict[str, Any] = {
        "existing_probe_path": str(existing_probe_path),
        "reuse_requested": bool(args.reuse_existing),
        "existing_probe_available": False,
        "existing_probe_status": None,
        "existing_probe_timestamp_utc": None,
        "reused_coupon_ids": [],
        "computed_coupon_ids": [],
        "reuse_validation": {},
        "note": (
            "best_fixed0v (layout20-r5c4-rect-p1.0) and worst_fixed0v (layout20-r4c5-staggered-p1.4) "
            "are reused from n20_coupled_probe.json only if every re-validation check passes; "
            "otherwise they are recomputed with real FEMM"
        ),
    }
    probe_layouts_by_cid: dict[str, dict[str, Any]] = {}
    probe_obj: dict[str, Any] = {}
    if args.reuse_existing and existing_probe_path.exists():
        try:
            probe_obj = json.loads(existing_probe_path.read_text(encoding="utf-8"))
            if probe_obj.get("status") == "VERIFIED" and probe_obj.get("verified") is True:
                reuse_state["existing_probe_available"] = True
                reuse_state["existing_probe_status"] = probe_obj.get("status")
                reuse_state["existing_probe_timestamp_utc"] = probe_obj.get("timestamp_utc")
                for lay in probe_obj.get("layouts") or []:
                    cid = lay.get("coupon_id")
                    if cid in spec_by_id:
                        probe_layouts_by_cid[cid] = lay
            else:
                reuse_state["existing_probe_status"] = probe_obj.get("status")
        except Exception as exc:
            reuse_state["existing_probe_error"] = repr(exc)

    reuse_state["existing_probe_available"] = bool(
        reuse_state["existing_probe_available"] and probe_layouts_by_cid
    )

    layouts: list[dict[str, Any]] = []
    atomic_write_json(out_path, payload)  # initial checkpoint
    total_deadline = t_start + float(args.total_timeout_s)
    env_ok = bool((payload.get("environment", {}).get("femm") or {}).get("available"))
    fe_available_error = (payload.get("environment", {}).get("femm") or {}).get("error")

    for idx, spec in enumerate(specs, start=1):
        cid = spec["coupon_id"]
        label = spec["label"]
        t_layout = time.perf_counter()
        entry: dict[str, Any] | None = None
        source_used = ""

        # ---- (1) try reuse of existing best/worst probe layout ----------
        if cid in probe_layouts_by_cid:
            validation = validate_reuse(probe_obj, probe_layouts_by_cid[cid], spec, spec["reference"])
            reuse_state["reuse_validation"][cid] = validation
            if validation["passed"]:
                try:
                    materialize_reused_raw(probe_layouts_by_cid[cid], temp_root, cid)
                    manifest = scan_dir_manifest(temp_root / cid, temp_root)
                    prov = {
                        "source": "reused_existing_probe_json",
                        "reused_from": str(existing_probe_path),
                        "probe_timestamp_utc": probe_obj.get("timestamp_utc"),
                        "reuse_validation_passed": True,
                        "worker_wall_s": None,
                        "reference_json_sha256_at_probe": (
                            probe_layouts_by_cid[cid].get("fixed_zero_volt_reference") or {}
                        ).get("artifact_sha256"),
                    }
                    entry = build_compact_layout(
                        probe_layouts_by_cid[cid],
                        spec=spec,
                        reference=spec["reference"],
                        source="reused_existing_probe_json",
                        raw_manifest=manifest,
                        worker_wall_s=None,
                        provenance=prov,
                    )
                    source_used = "reused_existing_probe_json"
                    reuse_state["reused_coupon_ids"].append(cid)
                    if entry["status"] != "VERIFIED":
                        # A reused layout that fails its compact self-checks must not
                        # be silently accepted; recompute it with real FEMM.
                        reuse_state["reused_coupon_ids"].remove(cid)
                        validation.setdefault("reasons", []).append("compact entry failed self-checks; recomputing")
                        validation["passed"] = False
                        reuse_state["reuse_validation"][cid] = validation
                        entry = None
                        source_used = ""
                except Exception as exc:
                    validation["passed"] = False
                    validation.setdefault("reasons", []).append(f"materialize/build exception: {exc!r}")
                    reuse_state["reuse_validation"][cid] = validation
                    entry = None
                    source_used = ""

        # ---- (2) otherwise run real FEMM in a worker subprocess ----------
        if entry is None:
            remaining = total_deadline - time.perf_counter()
            if not env_ok:
                err = f"FEMM/pyfemm unavailable: {fe_available_error}"
                entry = _failed_entry(
                    spec,
                    error=err,
                    failed_checks=["femm_unavailable"],
                    source="computed_real_femm_worker",
                    worker_wall_s=None,
                )
                source_used = "failed_femm_unavailable"
            elif remaining <= 5.0:
                entry = _failed_entry(
                    spec,
                    error=f"total timeout budget exhausted ({args.total_timeout_s:g} s) before layout start",
                    failed_checks=["timeout"],
                    source="computed_real_femm_worker",
                    worker_wall_s=None,
                )
                source_used = "failed_total_timeout"
            else:
                timeout_s = min(float(args.layout_timeout_s), remaining)
                info = run_worker_layout(
                    cid, temp_root=temp_root, layout_root=layout_root, timeout_s=timeout_s
                )
                if info["ok"]:
                    try:
                        entry = build_compact_layout(
                            info["result"],
                            spec=spec,
                            reference=spec["reference"],
                            source="computed_real_femm_worker",
                            raw_manifest=None,
                            worker_wall_s=info["wall_s"],
                            provenance={
                                "source": "computed_real_femm_worker",
                                "reused_from": None,
                                "worker_wall_s": info["wall_s"],
                                "worker_returncode": info["returncode"],
                                "femm_lock_path": str(FEMM_LOCK_PATH),
                            },
                        )
                    except Exception as exc:
                        entry = _failed_entry(
                            spec,
                            error=f"exception while compacting worker result: {exc!r}",
                            failed_checks=["exception"],
                            source="computed_real_femm_worker",
                            worker_wall_s=info["wall_s"],
                        )
                else:
                    failed = ["timeout"] if info["timed_out"] else ["exception"]
                    err = info.get("error") or f"worker failed (returncode={info.get('returncode')})"
                    if info.get("stale_lock_removed"):
                        err += " [stale lock from killed worker removed]"
                    if info.get("stderr_tail"):
                        err += f" [stderr tail: {info['stderr_tail'][-300:]}]"
                    entry = _failed_entry(
                        spec,
                        error=err,
                        failed_checks=failed,
                        source="computed_real_femm_worker",
                        worker_wall_s=info["wall_s"],
                    )
                source_used = "computed_real_femm_worker"
                reuse_state["computed_coupon_ids"].append(cid)

        # ---- (3) attach raw manifest + checkpoint ------------------------
        if entry is None:
            entry = _failed_entry(
                spec,
                error="internal error: no entry produced",
                failed_checks=["exception"],
                source="unknown",
            )
        if source_used in ("failed_femm_unavailable", "failed_total_timeout"):
            reuse_state["computed_coupon_ids"].append(cid)
        entry["raw_artifacts"] = scan_dir_manifest(temp_root / cid, temp_root)
        entry.setdefault("timings_s", {})["layout_wall_s"] = float(time.perf_counter() - t_layout)
        layouts.append(entry)
        refresh_payload(payload, layouts, specs, reuse_state=reuse_state)
        payload["timestamp_utc"] = utc_now()
        atomic_write_json(out_path, payload)  # checkpoint after each layout
        c = entry.get("coupled") or {}
        if entry["status"] == "VERIFIED":
            print(
                f"[{idx:02d}/12] {cid}: VERIFIED ({entry['provenance'].get('source')}) "
                f"S={c['sharing_factor']:.4f} K_total={c['geometry_factor_total']:.4f} "
                f"K_sheet={c['geometry_factor_sheet']:.4f} R_total={c['r_total_eff_ohm']*1e3:.5f} mOhm "
                f"p_barrel_66.64A={entry['loss_budget_66p64a_20c']['p_barrel_w_at_20c']:.4f} W "
                f"wall={entry['timings_s'].get('layout_wall_s', 0.0):.1f}s",
                flush=True,
            )
        else:
            print(
                f"[{idx:02d}/12] {cid}: FAILED failed_checks={entry.get('failed_checks')} "
                f"error={str(entry.get('error'))[:300]} wall={entry['timings_s'].get('layout_wall_s', 0.0):.1f}s",
                flush=True,
            )

    # ---- finalize + raw manifest + delete temp dir ----------------------
    payload["timings_s"] = {"total_s": float(time.perf_counter() - t_start)}
    payload = finalize_and_delete_temp(
        payload,
        layouts,
        specs,
        temp_root=temp_root,
        out_path=out_path,
        method_md_path=method_md_path,
        reuse_state=reuse_state,
        keep_temp=bool(args.keep_temp),
    )
    return payload


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="BENCHMARK-001 all-12 N=20 coupled via-barrel-resistance FEMM run (DC 0 Hz 2-D, NOT_RELEASED)"
    )
    p.add_argument("--out", default=str(DEFAULT_OUT), help="compact summary JSON (also the checkpoint file)")
    p.add_argument("--method-md", default=None, help="short method note markdown path (default: next to --out)")
    p.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT), help="temporary raw artifact root (deleted after summary)")
    p.add_argument("--layout-n20-root", default=str(DEFAULT_LAYOUT_N20_ROOT), help="read-only layout_n20 reference dir")
    p.add_argument("--existing-probe", default=str(DEFAULT_EXISTING_PROBE), help="existing best/worst probe JSON for reuse")
    p.add_argument("--no-reuse-existing", dest="reuse_existing", action="store_false", help="recompute best/worst too")
    p.set_defaults(reuse_existing=True)
    p.add_argument("--layout-timeout-s", type=float, default=300.0, help="hard wall-clock timeout per new layout worker")
    p.add_argument("--total-timeout-s", type=float, default=1800.0, help="total wall-clock budget for the whole run")
    p.add_argument("--overwrite-temp", action="store_true", help="clear an existing non-empty --temp-root before starting")
    p.add_argument("--keep-temp", action="store_true", help="keep the temporary raw directory (default: delete after manifest)")
    # internal worker mode
    p.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--coupon-id", default=None, help=argparse.SUPPRESS)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.worker:
        if not args.coupon_id:
            raise SystemExit("--worker requires --coupon-id")
        return worker_main(args.coupon_id, args.layout_n20_root, args.temp_root)
    payload = run_full(args)
    s = payload.get("summary", {})
    print("")
    print(f"status={payload['status']} verified={payload['verified']} complete={payload['complete']} "
          f"layouts={s.get('n_verified')}/{s.get('n_expected')} failed={s.get('n_failed')}")
    b = s.get("loss_budget_20c_66p64a") or {}
    if b.get("p_barrel_w"):
        print(f"coupled S range: {s['coupled_sharing_factor']['min']:.4f}..{s['coupled_sharing_factor']['max']:.4f}")
        print(f"coupled K_geom,total range: {s['coupled_geometry_factor_total']['min']:.4f}..{s['coupled_geometry_factor_total']['max']:.4f}")
        print(f"p_barrel @66.64A, 20C: {b['p_barrel_w']['min']:.4f}..{b['p_barrel_w']['max']:.4f} W (mean {b['p_barrel_w']['mean']:.4f} W); "
              f"pass 0.25W: {b['pass_count_0p25w']}/{s.get('n_verified')}; N_min fixed-S range: {b['n_min_fixed_S_range']}")
    raw = payload.get("raw_artifacts", {})
    print(f"raw temp dir: files={raw.get('total_files')} bytes={raw.get('total_bytes')} "
          f"deleted={raw.get('deleted_after_summary')} temp_exists={raw.get('temp_root_exists_after_delete')}")
    print(f"summary: {args.out}")
    print(f"method: {args.method_md or Path(args.out).with_name('n20_coupled_full_method.md')}")
    return 0 if payload.get("verified") else (2 if payload.get("status") == "PARTIAL" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
