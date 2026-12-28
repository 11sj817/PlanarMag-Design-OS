#!/usr/bin/env python
"""Assess N=20 layout per-via currents against the BENCHMARK-001 0.25 W barrel budget.

Reads the existing FEMM layout-scan artifacts read-only and writes
``artifacts/benchmark-001/n20_loss_budget_assessment.json``.
Teaching sensitivity under the existing 1 A L2 DC approximation; NOT_RELEASED.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import write_json
from planarmag.optimization.sharing_budget import DEFAULT_SCAN_CSV, assess_n20_loss_budget

OUT_PATH = ROOT / "artifacts" / "benchmark-001" / "n20_loss_budget_assessment.json"


def main() -> int:
    result = assess_n20_loss_budget(DEFAULT_SCAN_CSV)
    write_json(OUT_PATH, result)
    summary = result["summary"]
    print("BENCHMARK-001 N=20 via loss-budget teaching sensitivity (existing L2 DC 1 A approx; NOT a physical result; NOT_RELEASED)")
    print(f"layouts: {summary['n_layouts']}")
    print(
        f"S range: {summary['sharing_factor_S_min']:.6f} ({summary['sharing_factor_S_min_layout']}) .. "
        f"{summary['sharing_factor_S_max']:.6f} ({summary['sharing_factor_S_max_layout']})"
    )
    print(
        f"20 C loss: min {summary['p_loss_20c_w_min']:.6f} W ({summary['p_loss_20c_w_min_layout']}) .. "
        f"max {summary['p_loss_20c_w_max']:.6f} W ({summary['p_loss_20c_w_max_layout']}); "
        f"budget_ok {summary['n_budget_ok_20c']}/{summary['n_layouts']}"
    )
    print(
        f"60 C loss: min {summary['p_loss_60c_w_min']:.6f} W ({summary['p_loss_60c_w_min_layout']}) .. "
        f"max {summary['p_loss_60c_w_max']:.6f} W ({summary['p_loss_60c_w_max_layout']}); "
        f"budget_ok {summary['n_budget_ok_60c']}/{summary['n_layouts']}"
    )
    print(
        f"N_min fixed-S assumption: 20 C {summary['n_min_fixed_S_assumption_20c_min']}.."
        f"{summary['n_min_fixed_S_assumption_20c_max']}, 60 C {summary['n_min_fixed_S_assumption_60c_min']}.."
        f"{summary['n_min_fixed_S_assumption_60c_max']}"
    )
    print(
        "max single-via current estimate: "
        f"{summary['max_via_current_scaled_a_min']:.3f}..{summary['max_via_current_scaled_a_max']:.3f} A"
    )
    print(f"none_pass_0p25W_with_current_approx: {summary['none_pass_0p25W_with_current_approx']}")
    print(f"wrote: {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
