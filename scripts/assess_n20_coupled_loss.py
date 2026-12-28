#!/usr/bin/env python
"""Derive 66.64 A RMS loss-budget teaching numbers from the coupled N=20 FEMM probe.

Reads the representative coupled barrel-resistance probe (DC 0 Hz, 2-D planar,
20 degC, 1 A) and writes a clearly scoped sensitivity summary.  This is NOT a
physical design release and does not include AC skin/proximity, 3-D, or thermal
feedback.

Scaling: DC linear network -> P(I) = P(1 A) * I_rms^2; copper resistivity is
linear in temperature (alpha20 = 3.93e-3 /K) and both the sheet and barrel
resistances scale with rho(T) while the R_barrel/R_sheet ratio is unchanged.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.io import write_json

PROBE = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_coupled_probe.json"
OUT = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_loss_summary.json"
I_RMS = 66.64
P_BUDGET_BARREL = 0.25


def main() -> int:
    if not PROBE.is_file():
        print(f"missing coupled probe: {PROBE}")
        return 1
    import json

    probe = json.loads(PROBE.read_text(encoding="utf-8"))
    if probe.get("status") != "VERIFIED" or not probe.get("verified"):
        print("coupled probe is not VERIFIED")
        return 1
    rho_ratio_60 = copper_resistivity(60.0, COPPER_RHO_20_OHM_M) / COPPER_RHO_20_OHM_M
    rows = []
    for layout in probe.get("layouts", []):
        c = layout["comparison"]["coupled"]
        p_barrel_20 = c["p_barrel_w"] * I_RMS**2
        p_sheet_20 = c["p_sheet_w"] * I_RMS**2
        p_total_20 = c["p_total_w"] * I_RMS**2
        p_barrel_60 = p_barrel_20 * rho_ratio_60
        rows.append(
            {
                "label": layout["label"],
                "coupon_id": layout["coupon_id"],
                "design": {k: layout["design"].get(k) for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm", "pad_width_mm", "n_vias")},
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
                    "sharing_factor_S": layout["comparison"]["old_fixed0v"]["sharing_factor"],
                    "geometry_factor_total": layout["comparison"]["old_fixed0v"]["geometry_factor_total"],
                    "p_barrel_w_at_20c": layout["comparison"]["old_fixed0v"]["p_barrel_w"] * I_RMS**2,
                    "p_total_w_at_20c": layout["comparison"]["old_fixed0v"]["p_total_w"] * I_RMS**2,
                },
            }
        )
    payload = {
        "status": "VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE",
        "scope": "BENCHMARK-001 teaching assumption 66.64 A RMS; coupled barrel-resistance FEMM DC 0 Hz 2-D prototype on two representative N=20 layouts; NOT_RELEASED; no AC/3-D/thermal claim",
        "source_probe": str(PROBE.relative_to(ROOT)).replace("\\", "/"),
        "source_probe_status": probe.get("status"),
        "current_rms_a": I_RMS,
        "barrel_loss_budget_w": P_BUDGET_BARREL,
        "rho_ratio_60c_over_20c": rho_ratio_60,
        "layouts": rows,
        "summary": {
            "n_layouts": len(rows),
            "coupled_sharing_factor_range": [min(r["sharing_factor_S"] for r in rows), max(r["sharing_factor_S"] for r in rows)],
            "coupled_geometry_factor_total_range": [min(r["geometry_factor_total"] for r in rows), max(r["geometry_factor_total"] for r in rows)],
            "coupled_barrel_loss_20c_w_range": [min(r["p_barrel_w_at_20c"] for r in rows), max(r["p_barrel_w_at_20c"] for r in rows)],
            "coupled_barrel_loss_60c_w_range": [min(r["p_barrel_w_at_60c_resistivity_scaled"] for r in rows), max(r["p_barrel_w_at_60c_resistivity_scaled"] for r in rows)],
            "coupled_barrel_budget_pass_count_20c": sum(r["barrel_budget_0p25w_pass_at_20c"] for r in rows),
            "coupled_barrel_budget_pass_count_60c": sum(r["barrel_budget_0p25w_pass_at_60c"] for r in rows),
            "n_min_fixed_S_assumption_range_20c": [min(r["n_min_fixed_S_assumption_at_20c"] for r in rows), max(r["n_min_fixed_S_assumption_at_20c"] for r in rows)],
            "n_min_fixed_S_assumption_range_60c": [min(r["n_min_fixed_S_assumption_at_60c"] for r in rows), max(r["n_min_fixed_S_assumption_at_60c"] for r in rows)],
        },
        "caveats": [
            "Two representative layouts only (best/worst by old fixed-0 V K_geom); not all 12 layouts.",
            "Coupled model still assumes each barrel is a lumped constant resistor R_b(T) with common bottom return; no 3-D barrel geometry, pad capacitance, or thermal feedback.",
            "Old fixed-0 V model (adapter default / 12-layout scan / surrogate target K_geom) is a conservative upper bound for total loss and current non-uniformity; do not mix its K_geom with coupled-model predictions.",
            "N_min = ceil(20 * P_nonuniform / budget) assumes the sharing factor S stays constant when N changes; it is an order-of-magnitude teaching estimate, not a final design rule.",
            "60 degC values linearly scale rho(T) and assume the dimensionless current distribution is temperature-invariant for this DC network.",
        ],
    }
    write_json(OUT, payload)
    s = payload["summary"]
    print(f"coupled N=20 representative layouts: {s['n_layouts']}")
    print(f"S range: {s['coupled_sharing_factor_range'][0]:.4f}..{s['coupled_sharing_factor_range'][1]:.4f}")
    print(f"K_geom,total range: {s['coupled_geometry_factor_total_range'][0]:.4f}..{s['coupled_geometry_factor_total_range'][1]:.4f}")
    print(f"barrel loss 20C: {s['coupled_barrel_loss_20c_w_range'][0]:.4f}..{s['coupled_barrel_loss_20c_w_range'][1]:.4f} W; pass 0.25W: {s['coupled_barrel_budget_pass_count_20c']}/{s['n_layouts']}")
    print(f"barrel loss 60C: {s['coupled_barrel_loss_60c_w_range'][0]:.4f}..{s['coupled_barrel_loss_60c_w_range'][1]:.4f} W; pass 0.25W: {s['coupled_barrel_budget_pass_count_60c']}/{s['n_layouts']}")
    print(f"N_min fixed-S: 20C {s['n_min_fixed_S_assumption_range_20c']}, 60C {s['n_min_fixed_S_assumption_range_60c']}")
    print(f"wrote: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
