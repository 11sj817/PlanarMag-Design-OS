"""Real-FEMM L2 optimization of via-array arrangement for BENCHMARK-001 (N=20, 0.30 mm).

This complements the L0 Pareto screen: it keeps the via count and barrel geometry
fixed (N=20, finished hole 0.30 mm, plating 25 um, barrel length 1.60 mm) and varies
only the 2-D array arrangement / pitch using real FEMM current-flow solves.  It is
still DC 2-D: no skin/proximity/3-D/thermal claim.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from planarmag.core.io import write_json
from planarmag.experiments.factory import run_femm_job
from planarmag.experiments.store import SimulationStore
from planarmag.solvers.femm.adapter import FemmSession

N_VIAS_REFERENCE = 20
D_REFERENCE_MM = 0.30
PLATING_UM_REFERENCE = 25.0
BARREL_LENGTH_MM_REFERENCE = 1.6


def n20_layout_designs() -> list[dict[str, Any]]:
    designs = []
    for rows, cols in ((4, 5), (5, 4)):
        for pattern in ("rect", "staggered"):
            for pitch in (1.0, 1.2, 1.4):
                # Hold pad width fixed at 6.5 mm for a fair comparison of the
                # electrical layout effect (largest 5x1.4 array fits with margin).
                # Footprint minimization is handled separately by the L0 geometry model.
                pad_width = 6.5
                family = f"layout20_r{rows}c{cols}_{pattern}"
                designs.append(
                    {
                        "coupon_id": f"layout20-r{rows}c{cols}-{pattern}-p{pitch:.1f}",
                        "family": family,
                        "split": "LAYOUT_SCAN",
                        "n_rows": rows,
                        "n_cols": cols,
                        "pattern": pattern,
                        "pitch_x_mm": pitch,
                        "pitch_y_mm": pitch,
                        "pad_width_mm": pad_width,
                        "finished_diameter_mm": D_REFERENCE_MM,
                        "plating_um": PLATING_UM_REFERENCE,
                        "barrel_length_mm": BARREL_LENGTH_MM_REFERENCE,
                    }
                )
    return designs


def run_n20_layout_scan(
    store: SimulationStore,
    out_dir: str | Path = "artifacts/data_factory/femm_layout_n20",
    *,
    designs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    designs = designs or n20_layout_designs()
    results = []
    with FemmSession() as session:
        for d in designs:
            res = run_femm_job(store, d, out_dir=out, split="LAYOUT_SCAN", session=session, write_artifacts=True)
            results.append(res)
    rows = []
    for r in results:
        if r["status"] != "PASSED":
            rows.append({"coupon_id": r["run_id"], "status": r["status"], "error": r.get("error")})
            continue
        m = r["metrics"]
        d = r["design"]
        run_rec = store.get_run(r["run_id"])
        mesh_rec = (run_rec or {}).get("mesh") or {}
        rows.append(
            {
                "status": r["status"],
                "run_id": r["run_id"],
                "coupon_id": d["coupon_id"],
                "rows": d["n_rows"],
                "cols": d["n_cols"],
                "pattern": d["pattern"],
                "pitch_mm": d["pitch_x_mm"],
                "pad_width_mm": d["pad_width_mm"],
                "n_vias": int(d["n_rows"]) * int(d["n_cols"]),
                "geometry_factor_total": m["geometry_factor_total"],
                "geometry_factor_sheet": m["geometry_factor_sheet"],
                "sharing_factor": m["sharing_factor"],
                "via_current_max_over_mean": m["via_current_max_over_mean"],
                "via_current_min_over_mean": m["via_current_min_over_mean"],
                "r_total_eff_ohm": m["r_total_eff_ohm"],
                "r_total_ideal_ohm": m["r_total_ideal_ohm"],
                "p_sheet_w": m["p_sheet_w"],
                "kcl_via_residual_rel": m["kcl_via_residual_rel"],
                "mesh_nodes": mesh_rec.get("reported_nodes"),
                "mesh_elements": mesh_rec.get("reported_elements"),
                "artifact_dir": r["artifact_dir"],
                # Geometry check: hole-to-hole web along x/y for the teaching coupon
                "hole_web_x_mm": d["pitch_x_mm"] - D_REFERENCE_MM,
                "hole_web_y_mm": d["pitch_y_mm"] - D_REFERENCE_MM,
                "geometry_rule_ok": bool((d["pitch_x_mm"] - D_REFERENCE_MM) >= 0.25 and (d["pitch_y_mm"] - D_REFERENCE_MM) >= 0.25),
            }
        )
    valid = [r for r in rows if r.get("status") == "PASSED" and r.get("geometry_rule_ok")]
    valid.sort(key=lambda r: (r["geometry_factor_total"], r["sharing_factor"], r["coupon_id"]))
    for i, r in enumerate(valid, start=1):
        r["rank_by_k_geom"] = i
    best = valid[0] if valid else None
    # Matplotlib bar chart: K_geom per candidate (sorted), annotate best
    df = pd.DataFrame([r for r in rows if r.get("status") == "PASSED"]).sort_values("geometry_factor_total")
    if len(df):
        fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.4), constrained_layout=True, sharey=False)
        labels = [f"{int(r.rows)}x{int(r.cols)} {r.pattern[:1].upper()} p{r.pitch_mm:.1f}" for r in df.itertuples()]
        colors = ["#2f6f9e" if (r.pattern == "rect" and r.pitch_mm == 1.2 and r.rows == 4) else "#9fb8cf" for r in df.itertuples()]
        axes[0].barh(labels, df["geometry_factor_total"], color=colors)
        axes[0].axvline(1.0, color="#555555", linestyle="--", linewidth=1)
        axes[0].set_xlabel("K_geom,total = R_DC,eff / R_DC,ideal (-)")
        axes[0].set_title("Real FEMM 2-D DC: K_geom by layout")
        axes[0].grid(True, axis="x", alpha=0.3)
        axes[1].barh(labels, df["sharing_factor"], color="#d6a15a", alpha=0.9)
        axes[1].axvline(1.0, color="#555555", linestyle="--", linewidth=1)
        axes[1].set_xlabel("Sharing factor N*sum(I_k^2)/I_total^2 (-)")
        axes[1].set_title("DC via current non-uniformity")
        axes[1].grid(True, axis="x", alpha=0.3)
        for ax in axes:
            ax.tick_params(axis="y", labelsize=7.5)
        fig.suptitle("BENCHMARK-001 N=20 layout scan: real FEMM 2-D DC only (d=0.30 mm, 25 um plating, L=1.60 mm)\nTeaching geometry; NOT AC/3-D qualified; NOT_RELEASED", fontsize=9.5)
        fig.savefig(out / "n20_layout_scan.png", dpi=180)
        plt.close(fig)
    df.to_csv(out / "n20_layout_scan.csv", index=False, encoding="utf-8-sig")
    summary = {
        "benchmark": "BENCHMARK-001",
        "objective": "minimize K_geom,total = R_DC,eff / R_DC,ideal (real FEMM 2-D current-flow + analytical barrel R)",
        "fixed": {"N": N_VIAS_REFERENCE, "diameter_mm": D_REFERENCE_MM, "plating_um": PLATING_UM_REFERENCE, "barrel_length_mm": BARREL_LENGTH_MM_REFERENCE, "inlet_length_mm": 3.0, "pad_width_mm": 6.5, "copper_thickness_um": 35.0},
        "scope": "L2_FEMM_2D DC current-flow coupon only; fixed pad_width=6.5 mm isolates array arrangement/pitch effects; footprint and thermal/AC not included; NOT_RELEASED",
        "n_candidates": len(designs),
        "n_passed": len(valid),
        "best": best,
        "ranking": valid,
        "all_rows": rows,
        "note": "Pad/antipad copper webs and thermal/via-plugging rules are not part of this FEMM coupon and must be checked separately before layout selection.",
    }
    write_json(out / "n20_layout_scan_summary.json", summary)
    return summary
