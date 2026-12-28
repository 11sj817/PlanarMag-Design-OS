#!/usr/bin/env python
"""Derive 66.64 A RMS loss-budget teaching numbers from coupled N=20 FEMM probes.

Preference order:
1. ``n20_full/n20_coupled_full_summary.json`` (all 12 N=20 layouts, if VERIFIED)
2. fallback ``n20_coupled_probe.json`` (two representative layouts, if VERIFIED)

Coupled model: multi-port 2-D FEMM conductance extraction + lumped barrel
resistor R_b(T).  1 A / 20 degC probe results scale as P(I) = P(1 A) * I_rms^2;
both sheet and barrel resistances scale linearly with rho(T), so 60 degC values
are 20 degC values times rho(60)/rho(20).  DC 0 Hz, 2-D planar, isothermal only;
NOT a physical design release and not AC/3-D validated.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.io import write_json

PROBE_DIR = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe"
FULL_SUMMARY = PROBE_DIR / "n20_full" / "n20_coupled_full_summary.json"
TWO_LAYOUT_PROBE = PROBE_DIR / "n20_coupled_probe.json"
OUT = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_loss_summary.json"
I_RMS = 66.64
P_BUDGET_BARREL = 0.25


def _coupon_from_old_probe(layout: dict, rho_ratio_60: float) -> dict:
    c = layout["comparison"]["coupled"]
    old = layout["comparison"].get("old_fixed0v", {})
    p_barrel_20 = c["p_barrel_w"] * I_RMS**2
    return {
        "label": layout.get("label"),
        "coupon_id": layout.get("coupon_id"),
        "design": {
            k: layout.get("design", {}).get(k)
            for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm", "pad_width_mm", "n_vias")
        },
        "sharing_factor_S": c["sharing_factor"],
        "geometry_factor_total": c["geometry_factor_total"],
        "r_sheet_eff_mohm_at_1a": c["r_sheet_eff_ohm"] * 1e3,
        "r_barrel_eff_mohm_at_1a": c["r_barrel_eff_ohm"] * 1e3,
        "r_total_eff_mohm_at_1a": c["r_total_eff_ohm"] * 1e3,
        "via_current_max_over_mean": c["via_current_max_over_mean"],
        "i_target_a_rms": I_RMS,
        "p_sheet_w_at_20c": c["p_sheet_w"] * I_RMS**2,
        "p_barrel_w_at_20c": p_barrel_20,
        "p_total_w_at_20c": c["p_total_w"] * I_RMS**2,
        "p_barrel_w_at_60c_resistivity_scaled": p_barrel_20 * rho_ratio_60,
        "barrel_budget_0p25w_pass_at_20c": bool(p_barrel_20 <= P_BUDGET_BARREL),
        "barrel_budget_0p25w_pass_at_60c": bool(p_barrel_20 * rho_ratio_60 <= P_BUDGET_BARREL),
        "n_min_fixed_S_assumption_at_20c": int(math.ceil(20 * p_barrel_20 / P_BUDGET_BARREL)),
        "n_min_fixed_S_assumption_at_60c": int(math.ceil(20 * p_barrel_20 * rho_ratio_60 / P_BUDGET_BARREL)),
        "old_fixed0v_reference": {
            "sharing_factor_S": old.get("sharing_factor"),
            "geometry_factor_total": old.get("geometry_factor_total"),
            "p_barrel_w_at_20c": old.get("p_barrel_w", 0.0) * I_RMS**2,
            "p_total_w_at_20c": old.get("p_total_w", 0.0) * I_RMS**2,
        },
    }


def _coupon_from_full(layout: dict, rho_ratio_60: float) -> dict:
    c = layout["coupled"]
    comp = layout.get("comparison", {})
    old = {k: comp.get(k, {}).get("fixed0v") for k in ("sharing_factor", "geometry_factor_total", "p_barrel_w", "p_total_w")}
    budget = layout.get("loss_budget_66p64a_20c", {})
    p_barrel_20 = c["p_barrel_w"] * I_RMS**2
    p_sheet_20 = c["p_sheet_w"] * I_RMS**2
    p_total_20 = c["p_total_w"] * I_RMS**2
    p_barrel_60 = p_barrel_20 * rho_ratio_60
    return {
        "label": layout.get("label"),
        "coupon_id": layout.get("coupon_id"),
        "design": {
            k: layout.get("design", {}).get(k)
            for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm", "pad_width_mm", "n_vias")
        },
        "sharing_factor_S": c["sharing_factor"],
        "geometry_factor_total": c["geometry_factor_total"],
        "r_sheet_eff_mohm_at_1a": c["r_sheet_eff_ohm"] * 1e3,
        "r_barrel_eff_mohm_at_1a": c["r_barrel_eff_ohm"] * 1e3,
        "r_total_eff_mohm_at_1a": c["r_total_eff_ohm"] * 1e3,
        "via_current_max_over_mean": c["via_current_max_over_mean"],
        "i_target_a_rms": I_RMS,
        "p_sheet_w_at_20c": p_sheet_20,
        "p_barrel_w_at_20c": p_barrel_20,
        "p_total_w_at_20c": p_total_20,
        "p_barrel_w_at_60c_resistivity_scaled": p_barrel_60,
        "barrel_budget_0p25w_pass_at_20c": bool(p_barrel_20 <= P_BUDGET_BARREL),
        "barrel_budget_0p25w_pass_at_60c": bool(p_barrel_60 <= P_BUDGET_BARREL),
        "n_min_fixed_S_assumption_at_20c": int(math.ceil(20 * p_barrel_20 / P_BUDGET_BARREL)),
        "n_min_fixed_S_assumption_at_60c": int(math.ceil(20 * p_barrel_60 / P_BUDGET_BARREL)),
        "old_fixed0v_reference": {
            "sharing_factor_S": old.get("sharing_factor"),
            "geometry_factor_total": old.get("geometry_factor_total"),
            "p_barrel_w_at_20c": (old.get("p_barrel_w") or 0.0) * I_RMS**2,
            "p_total_w_at_20c": (old.get("p_total_w") or 0.0) * I_RMS**2,
        },
        "provider_reported_budget_check": {
            "p_barrel_w_at_20c": budget.get("p_barrel_w_at_20c"),
            "barrel_budget_0p25w_pass": budget.get("barrel_budget_0p25w_pass"),
            "n_min_fixed_S_assumption": budget.get("n_min_fixed_S_assumption"),
            "consistent": (
                budget.get("n_min_fixed_S_assumption") is None
                or budget.get("n_min_fixed_S_assumption") == int(math.ceil(20 * p_barrel_20 / P_BUDGET_BARREL))
            ),
        },
    }


def _ranges(rows: list[dict]) -> dict:
    return {
        "coupled_sharing_factor_range": [min(r["sharing_factor_S"] for r in rows), max(r["sharing_factor_S"] for r in rows)],
        "coupled_geometry_factor_total_range": [
            min(r["geometry_factor_total"] for r in rows),
            max(r["geometry_factor_total"] for r in rows),
        ],
        "coupled_barrel_loss_20c_w_range": [min(r["p_barrel_w_at_20c"] for r in rows), max(r["p_barrel_w_at_20c"] for r in rows)],
        "coupled_barrel_loss_60c_w_range": [
            min(r["p_barrel_w_at_60c_resistivity_scaled"] for r in rows),
            max(r["p_barrel_w_at_60c_resistivity_scaled"] for r in rows),
        ],
        "coupled_barrel_budget_pass_count_20c": sum(r["barrel_budget_0p25w_pass_at_20c"] for r in rows),
        "coupled_barrel_budget_pass_count_60c": sum(r["barrel_budget_0p25w_pass_at_60c"] for r in rows),
        "n_min_fixed_S_assumption_range_20c": [min(r["n_min_fixed_S_assumption_at_20c"] for r in rows), max(r["n_min_fixed_S_assumption_at_20c"] for r in rows)],
        "n_min_fixed_S_assumption_range_60c": [min(r["n_min_fixed_S_assumption_at_60c"] for r in rows), max(r["n_min_fixed_S_assumption_at_60c"] for r in rows)],
    }


def main() -> int:
    rho_ratio_60 = copper_resistivity(60.0, COPPER_RHO_20_OHM_M) / COPPER_RHO_20_OHM_M
    source = None
    source_mode = None
    rows: list[dict] = []
    if FULL_SUMMARY.is_file():
        data = json.loads(FULL_SUMMARY.read_text(encoding="utf-8"))
        if data.get("status") == "VERIFIED" and len(data.get("layouts", [])) == 12:
            source = FULL_SUMMARY
            source_mode = "all_12_layouts_coupled_full_summary"
            rows = [_coupon_from_full(layout, rho_ratio_60) for layout in data["layouts"]]
    if not rows and TWO_LAYOUT_PROBE.is_file():
        data = json.loads(TWO_LAYOUT_PROBE.read_text(encoding="utf-8"))
        if data.get("status") == "VERIFIED" and data.get("verified"):
            source = TWO_LAYOUT_PROBE
            source_mode = "two_representative_layouts_probe_fallback"
            rows = [_coupon_from_old_probe(layout, rho_ratio_60) for layout in data.get("layouts", [])]
    if not rows or source is None:
        print("no VERIFIED coupled probe summary found (or status not VERIFIED)")
        return 1
    summary = {"n_layouts": len(rows), **_ranges(rows)}
    payload = {
        "status": "VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE",
        "scope": "BENCHMARK-001 teaching assumption 66.64 A RMS; coupled barrel-resistance FEMM DC 0 Hz 2-D model; NOT_RELEASED; no AC/3-D/thermal claim",
        "source_probe": str(source.relative_to(ROOT)).replace("\\", "/"),
        "source_mode": source_mode,
        "source_probe_status": "VERIFIED",
        "current_rms_a": I_RMS,
        "barrel_loss_budget_w": P_BUDGET_BARREL,
        "rho_ratio_60c_over_20c": rho_ratio_60,
        "layouts": rows,
        "summary": summary,
        "caveats": [
            "All results are DC 0 Hz, 2-D planar, isothermal, lumped constant barrel resistance R_b(T) coupled to the sheet conductance matrix; no AC skin/proximity/eddy-current, 3-D barrel/pad, or thermal feedback.",
            "Full mode covers all 12 N=20 layout-scan layouts; fallback mode covers only two representative layouts (best/worst fixed-0 V).",
            "The old fixed-0 V model overestimates total K_geom and current non-uniformity; it must not be mixed with these coupled metrics or the fixed-0 V surrogate target.",
            "N_min = ceil(20 * P_nonuniform / budget) assumes the sharing factor S stays constant when N changes; an order-of-magnitude teaching estimate, not a final design rule.",
            "60 degC values linearly scale rho(T) and assume the dimensionless current distribution is temperature-invariant for this DC network.",
            "Geometry is a teaching coupon; hardware status NOT_RELEASED.",
        ],
    }
    write_json(OUT, payload)
    s = payload["summary"]
    print(f"coupled N=20 layouts ({source_mode}): {s['n_layouts']}")
    print(f"S range: {s['coupled_sharing_factor_range'][0]:.4f}..{s['coupled_sharing_factor_range'][1]:.4f}")
    print(f"K_geom,total range: {s['coupled_geometry_factor_total_range'][0]:.4f}..{s['coupled_geometry_factor_total_range'][1]:.4f}")
    print(f"barrel loss 20C: {s['coupled_barrel_loss_20c_w_range'][0]:.4f}..{s['coupled_barrel_loss_20c_w_range'][1]:.4f} W; pass 0.25W: {s['coupled_barrel_budget_pass_count_20c']}/{s['n_layouts']}")
    print(f"barrel loss 60C: {s['coupled_barrel_loss_60c_w_range'][0]:.4f}..{s['coupled_barrel_loss_60c_w_range'][1]:.4f} W; pass 0.25W: {s['coupled_barrel_budget_pass_count_60c']}/{s['n_layouts']}")
    print(f"N_min fixed-S: 20C {s['n_min_fixed_S_assumption_range_20c']}, 60C {s['n_min_fixed_S_assumption_range_60c']}")
    print(f"wrote: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
