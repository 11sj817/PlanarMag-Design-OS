"""BENCHMARK-001 execution: L0 via calculations, multi-objective scan, copper exits, Dowell context."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import Circle  # noqa: E402

from planarmag.analytical.conductor import (
    copper_resistivity,
    foil_dc_resistance,
    min_vias_for_current_density,
    min_vias_for_loss,
    required_foil_width,
    required_via_diameter,
    skin_depth,
    via_barrel_area,
    via_dc_resistance,
    via_point,
)
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.io import sha256_file, write_json
from planarmag.geometry.plot import plot_copper_exit_variants, plot_via_layout
from planarmag.geometry.trace import copper_exit_variants
from planarmag.geometry.via_array import ViaArraySpec, generate_via_array
from planarmag.optimization.via_optimizer import optimize_via_array
from planarmag.requirements.benchmark import (
    EFFECTIVE_BARREL_LENGTH_M,
    FINISHED_DIAMETER_CANDIDATES_M,
    FREQUENCY_HZ,
    PLATING_THICKNESS_CANDIDATES_M,
    VIA_GROUP_CURRENT_RMS_A,
    VIA_LOSS_BUDGET_W,
    benchmark_operating_point,
    benchmark_project_spec,
)
from planarmag.solvers.dowell.engine import FoilLayer, dowell_foil_factor, foil_layer_sequence_loss

REFERENCE_D = 0.30e-3
REFERENCE_T = 25e-6


def _plot_via_scan(via_table: pd.DataFrame, out_png: Path) -> Path:
    fig, ax = plt.subplots(figsize=(7.2, 4.4), constrained_layout=True)
    colors = {18.0: "#3b7ea1", 25.0: "#d17b2f"}
    for plating, grp in via_table.groupby("plating_um"):
        g = grp.sort_values("finished_diameter_mm")
        ax.plot(g["finished_diameter_mm"], g["loss_at_min_vias_w"], marker="o", color=colors.get(float(plating), None), label=f"plating {plating:.0f} µm")
        for _, r in g.iterrows():
            ax.annotate(f"N={int(r['min_vias'])}", (r["finished_diameter_mm"], r["loss_at_min_vias_w"]), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=7)
    ax.axhline(VIA_LOSS_BUDGET_W, color="#b33a3a", linestyle="--", linewidth=1.2, label=f"budget {VIA_LOSS_BUDGET_W:.2f} W")
    ax.set_xlabel("Finished via diameter (mm)")
    ax.set_ylabel("Via-group DC barrel loss at minimum N (W)")
    ax.set_title("BENCHMARK-001 L0 via screen: minimum via count and loss\nideal equal sharing, 66.64 A RMS via-group current, L_eff = 1.60 mm")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)
    fig.savefig(out_png, dpi=180)
    plt.close(fig)
    return out_png


def _plot_pareto(candidates: pd.DataFrame, objective_keys: list[str], out_png: Path) -> Path:
    feas = candidates[candidates["feasible"]].copy()
    front = feas[feas["is_pareto"]].sort_values("footprint_area_mm2")
    fig, ax = plt.subplots(figsize=(7.4, 4.6), constrained_layout=True)
    diameters = sorted(feas["finished_diameter_mm"].unique())
    cmap = plt.get_cmap("viridis")
    for i, d in enumerate(diameters):
        sub = feas[(feas["finished_diameter_mm"] == d) & (~feas["is_pareto"])]
        ax.scatter(sub["footprint_area_mm2"], sub["total_loss_w"], s=18 + 18 * (sub["plating_um"] == 25), alpha=0.35, color=cmap(i / max(1, len(diameters) - 1)), label=f"d={d:.2f} mm")
    ax.scatter(front["footprint_area_mm2"], front["total_loss_w"], s=70, facecolors="none", edgecolors="black", linewidths=1.5, label="Pareto front", zorder=5)
    for _, r in front.iterrows():
        ax.annotate(f"{r['finished_diameter_mm']:.2f}mm/{int(r['plating_um'])}µm/N{int(r['n_vias'])}", (r["footprint_area_mm2"], r["total_loss_w"]), textcoords="offset points", xytext=(5, 5), fontsize=7)
    ax.axhline(VIA_LOSS_BUDGET_W, color="#b33a3a", linestyle="--", linewidth=1.0)
    ax.set_xlabel("Via-array antipad footprint (mm², teaching geometry rules)")
    ax.set_ylabel("Via-group DC barrel loss (W)")
    ax.set_title("BENCHMARK-001: L0 Pareto screening (loss, footprint, N, copper volume)\nall points satisfy loss budget and teaching geometry rules")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7, ncol=2)
    fig.savefig(out_png, dpi=180)
    plt.close(fig)
    return out_png


def _plot_dowell(out_png: Path) -> Path:
    freqs = np.logspace(4, 6, 60)
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 4.2), constrained_layout=True)
    for ax, (name, signs) in zip(axes, [("Block PPPPSSSS", [1, 1, 1, 1, -1, -1, -1, -1]), ("Interleaved PSPSPSPS", [1, -1, 1, -1, 1, -1, 1, -1])]):
        for t_um, color in [(35, "#3b7ea1"), (70, "#d17b2f"), (105, "#4d8f5a")]:
            vals = []
            for f in freqs:
                layers = [FoilLayer(f"L{i+1}", t_um * 1e-6, 10e-3, s * 10.0) for i, s in enumerate(signs)]
                vals.append(foil_layer_sequence_loss(layers, float(f))["f_r_total"])
            ax.plot(freqs / 1e3, vals, label=f"{t_um} µm", color=color)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlabel("Frequency (kHz)")
        ax.set_ylabel("F_R = P_ac / P_dc (8-layer 1-D foil stack)")
        ax.set_title(name)
        ax.grid(True, which="both", alpha=0.25)
        ax.legend(fontsize=8)
    fig.suptitle("Dowell-type 1-D foil layer screen (10 A RMS/layer, 10 mm width, copper 20°C)\nIllustrative sequence effect only; excludes ends, vias, fringing and 3-D effects", fontsize=9)
    fig.savefig(out_png, dpi=180)
    plt.close(fig)
    return out_png


def run_benchmark_001(root: str | Path) -> dict[str, Any]:
    root = Path(root).resolve()
    art = root / "artifacts" / "benchmark-001"
    proj = root / "projects" / "BENCHMARK-001"
    art.mkdir(parents=True, exist_ok=True)
    proj.mkdir(parents=True, exist_ok=True)
    rho = COPPER_RHO_20_OHM_M
    I = VIA_GROUP_CURRENT_RMS_A
    L = EFFECTIVE_BARREL_LENGTH_M
    budget = VIA_LOSS_BUDGET_W

    # 1) Persist project + operating point protocol objects
    write_json(proj / "project_spec.json", benchmark_project_spec())
    write_json(proj / "operating_point.json", benchmark_operating_point())

    # 2) Reference point (0.30 mm, 25 um, N=20)
    area = via_barrel_area(REFERENCE_D, REFERENCE_T)
    r_single = via_dc_resistance(REFERENCE_D, REFERENCE_T, L, rho)
    n_min = min_vias_for_loss(I, r_single, budget)
    ref20 = via_point(REFERENCE_D, REFERENCE_T, L, I, budget, rho, n_vias_override=20)
    d_required_n20 = required_via_diameter(I, 20, REFERENCE_T, L, budget, rho)
    checks = {
        "barrel_area_mm2": {"expected": 0.02553, "observed": area * 1e6, "rel_error": (area * 1e6 - 0.02553) / 0.02553, "pass": abs(area * 1e6 - 0.02553) / 0.02553 < 0.002},
        "single_via_resistance_mohm": {"expected": 1.081, "observed": r_single * 1e3, "rel_error": (r_single * 1e3 - 1.081) / 1.081, "pass": abs(r_single * 1e3 - 1.081) / 1.081 < 0.002},
        "min_vias_ideal_loss": {"expected": 20, "observed": n_min, "pass": n_min == 20},
    }
    reference = {
        "inputs": {"diameter_mm": 0.30, "plating_um": 25, "length_mm": 1.60, "current_rms_a": I, "loss_budget_w": budget, "rho_ohm_m": rho, "frequency_hz_context": FREQUENCY_HZ},
        "barrel_area_m2": area,
        "barrel_area_mm2": area * 1e6,
        "single_via_resistance_ohm": r_single,
        "single_via_resistance_mohm": r_single * 1e3,
        "min_vias_loss": n_min,
        "loss_at_min_vias_w": ref20.loss_at_min_vias_w,
        "at_20_vias": ref20.as_dict(),
        "required_diameter_for_n20_mm": d_required_n20 * 1e3,
        "required_diameter_for_n20_check": {
            "d_0.25_mm_gives_loss_w": 20 * via_dc_resistance(0.25e-3, 25e-6, L, rho) * (I / 20) ** 2,
            "d_0.30_mm_gives_loss_w": 20 * via_dc_resistance(0.30e-3, 25e-6, L, rho) * (I / 20) ** 2,
        },
        "expectation_checks": checks,
        "skin_depth_mm_at_400khz": skin_depth(FREQUENCY_HZ, rho) * 1e3,
        "notes": [
            "DC via barrel formula only; 400 kHz is context, not used in the DC resistance formula.",
            "Current 66.64 A is the via-group RMS benchmark value, not DC output current.",
            "Ideal equal sharing; real current sharing is evaluated separately with FEMM DC current-flow coupons.",
        ],
    }
    write_json(art / "reference_via_point.json", reference)

    # 3) Via table: diameters x plating -> minimum N and metrics
    rows = []
    for d in FINISHED_DIAMETER_CANDIDATES_M:
        for t in PLATING_THICKNESS_CANDIDATES_M:
            p = via_point(d, t, L, I, budget, rho)
            rows.append(
                {
                    "finished_diameter_mm": d * 1e3,
                    "plating_um": t * 1e6,
                    "barrel_area_mm2": p.barrel_area_m2 * 1e6,
                    "single_via_resistance_mohm": p.single_via_resistance_ohm * 1e3,
                    "min_vias": p.min_vias_loss,
                    "loss_at_min_vias_w": p.loss_at_min_vias_w,
                    "current_per_via_a": p.average_current_per_via_a,
                    "current_density_a_per_mm2": p.average_current_density_a_per_m2 * 1e-6,
                    "copper_volume_mm3": p.copper_volume_m3 * 1e9,
                    "meets_loss_budget": p.loss_at_min_vias_w <= budget + 1e-12,
                }
            )
    via_table = pd.DataFrame(rows)
    via_table.to_csv(art / "via_diameter_plating_table.csv", index=False, encoding="utf-8-sig")
    _plot_via_scan(via_table, art / "via_scan_loss_vs_diameter.png")

    # 4) Foil width initial selection (explicit teaching assumptions, not design release)
    width_rows = []
    for current_a, label in [(I / 2.0, "half_via_group_current_33.32A"), (I, "full_via_group_current_66.64A")]:
        for t_um in (35, 70, 105):
            for j_lim_a_mm2 in (5.0, 10.0, 20.0):
                w = required_foil_width(current_a, t_um * 1e-6, j_lim_a_mm2 * 1e6)
                r_per_m = foil_dc_resistance(1.0, w, t_um * 1e-6, rho)
                width_rows.append(
                    {
                        "assumption": label,
                        "current_a": current_a,
                        "copper_thickness_um": t_um,
                        "j_limit_a_per_mm2": j_lim_a_mm2,
                        "required_width_mm": w * 1e3,
                        "resistance_per_m_mohm": r_per_m * 1e3,
                        "note": "initial width selection only; assumes uniform DC current and chosen J limit",
                    }
                )
    pd.DataFrame(width_rows).to_csv(art / "foil_width_initial_table.csv", index=False, encoding="utf-8-sig")

    # 5) Copper exit variants: equal width, taper, neck, branch
    # Width chosen for clear geometry illustration (5 mm), thickness 35 um; not tied to current rating.
    variants = copper_exit_variants(length_m=6.0e-3, inlet_width_m=5.0e-3, thickness_m=35e-6)
    exits = {name: d.as_dict() for name, d in variants.items()}
    write_json(art / "copper_exit_variants.json", {"assumptions": {"length_mm": 6.0, "inlet_width_mm": 5.0, "thickness_um": 35}, "variants": exits})
    plot_copper_exit_variants(variants, art / "copper_exit_variants.png")

    # 6) Multi-objective via-array optimization (L0) + Pareto
    opt = optimize_via_array(current_rms_a=I, loss_budget_w=budget, barrel_length_m=L)
    write_json(art / "optimization_result.json", opt["optimization_result"])
    cand_df = pd.DataFrame(opt["candidates"])
    # flatten dict/nested columns are not expected here (all scalars) except nothing
    cand_df.to_csv(art / "via_optimization_candidates.csv", index=False, encoding="utf-8-sig")
    front_df = cand_df[cand_df["is_pareto"]].sort_values(["total_loss_w", "footprint_area_mm2"])
    front_df.to_csv(art / "via_pareto_front.csv", index=False, encoding="utf-8-sig")
    _plot_pareto(cand_df, opt["objective_keys"], art / "pareto_via.png")

    rec = opt["optimization_result"]
    rec_row = next(r for r in opt["candidates"] if r["candidate_id"] == rec["recommended_candidate_id"])
    rec_spec = ViaArraySpec(
        array_id="REC-VIA",
        n_rows=int(rec_row["rows"]),
        n_cols=int(rec_row["cols"]),
        pitch_x_m=float(rec_row["pitch_mm"]) * 1e-3,
        pitch_y_m=float(rec_row["pitch_mm"]) * 1e-3,
        finished_diameter_m=float(rec_row["finished_diameter_m"]),
        plating_thickness_m=float(rec_row["plating_thickness_m"]),
        barrel_length_m=L,
        pattern="rect",
        pad_diameter_m=float(rec_row["pad_diameter_mm"]) * 1e-3,
        antipad_diameter_m=float(rec_row["antipad_diameter_mm"]) * 1e-3,
    )
    rec_vias = generate_via_array(rec_spec)
    layout_json = {
        "candidate_id": rec_row["candidate_id"],
        "rows": rec_row["rows"],
        "cols": rec_row["cols"],
        "pitch_mm": rec_row["pitch_mm"],
        "finished_diameter_mm": rec_row["finished_diameter_mm"],
        "plating_um": rec_row["plating_um"],
        "pad_diameter_mm": rec_row["pad_diameter_mm"],
        "antipad_diameter_mm": rec_row["antipad_diameter_mm"],
        "vias": [v.model_dump(mode="json") for v in rec_vias],
        "geometry_rule_note": "Teaching geometry only; NOT a manufacturing release or voltage-clearance qualification.",
    }
    write_json(art / "recommended_via_layout.json", layout_json)
    plot_via_layout(rec_vias, art / "recommended_via_layout.png", title="BENCHMARK-001 L0 recommended via-array teaching layout")

    # 7) Dowell context + sequence comparison
    dowell_rows = []
    for seq_name, signs in [("block_PPPPSSSS", [1, 1, 1, 1, -1, -1, -1, -1]), ("interleaved_PSPSPSPS", [1, -1, 1, -1, 1, -1, 1, -1])]:
        for t_um in (35, 70, 105):
            for f in (100e3, 200e3, 400e3, 1e6):
                layers = [FoilLayer(f"L{i+1}", t_um * 1e-6, 10e-3, s * 10.0) for i, s in enumerate(signs)]
                res = foil_layer_sequence_loss(layers, f)
                dowell_rows.append(
                    {
                        "sequence": seq_name,
                        "copper_thickness_um": t_um,
                        "frequency_khz": f * 1e-3,
                        "delta": (t_um * 1e-6) / skin_depth(f),
                        "f_r_total": res["f_r_total"],
                        "p_ac_w_per_m": res["total_p_ac_w_per_m"],
                        "p_dc_w_per_m": res["total_p_dc_w_per_m"],
                    }
                )
    dowell_df = pd.DataFrame(dowell_rows)
    dowell_df.to_csv(art / "dowell_sequence_screen.csv", index=False, encoding="utf-8-sig")
    _plot_dowell(art / "dowell_fr_scan.png")
    at_400 = dowell_df[dowell_df["frequency_khz"] == 400.0].to_dict(orient="records")

    summary = {
        "project_id": "BENCHMARK-001",
        "status_scope": "L0 analytical / teaching benchmark; NOT_RELEASED",
        "reference": reference,
        "via_table": rows,
        "optimization": {
            "candidate_count": rec["candidate_count"],
            "feasible_count": rec["feasible_count"],
            "pareto_front_count": rec["pareto_front_count"],
            "recommended_candidate_id": rec["recommended_candidate_id"],
            "recommended_candidate": rec_row,
            "top_selected": rec["selected"],
            "pareto_front": front_df[["candidate_id", "finished_diameter_mm", "plating_um", "n_vias", "rows", "cols", "pitch_mm", "total_loss_w", "footprint_area_mm2", "copper_volume_mm3"]].to_dict(orient="records"),
        },
        "copper_exits": {name: {k: v for k, v in exits[name].items() if k != "polygons"} for name in exits},
        "dowell_at_400khz": at_400,
        "checks": {
            "reference_expectations": checks,
            "all_reference_pass": all(c.get("pass", False) for c in checks.values()),
        },
        "artifacts": {},
    }
    for fname in [
        "reference_via_point.json",
        "via_diameter_plating_table.csv",
        "foil_width_initial_table.csv",
        "copper_exit_variants.json",
        "optimization_result.json",
        "recommended_via_layout.json",
        "dowell_sequence_screen.csv",
    ]:
        p = art / fname
        summary["artifacts"][fname] = {"path": str(p.relative_to(root)), "sha256": sha256_file(p)}
    write_json(art / "benchmark_001_summary.json", summary)
    return summary
