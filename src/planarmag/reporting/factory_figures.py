"""Validation figures for the Simulation Data Factory and correction model."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from planarmag.experiments.store import SimulationStore  # noqa: E402


def plot_model_parity(eval_test: dict[str, Any], eval_verify: dict[str, Any], out_png: str | Path, title: str = "Physics correction K_geom: frozen model predictions") -> Path:
    p = Path(out_png)
    p.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(1, 2, figsize=(9.8, 4.3), constrained_layout=True)
    ax = axes[0]
    for split, data, color, marker in (("TEST (initial held-out family)", eval_test, "#d17b2f", "o"), ("VERIFY (untouched, after freeze)", eval_verify, "#2f6f9e", "^")):
        act = [x["actual"] for x in data["predictions"]]
        pred = [x["predicted"] for x in data["predictions"]]
        ax.scatter(act, pred, label=f"{split}: R²={data['metrics']['r2']:.4f}, MAPE={data['metrics']['mape_pct']:.2f}%", color=color, marker=marker, s=55, edgecolor="black", linewidth=0.5)
        for x in data["predictions"]:
            ax.annotate(f"r{int(x['design']['n_rows'])}c{int(x['design']['n_cols'])}\npx={x['design']['pitch_x_mm']:.1f}", (x["actual"], x["predicted"]), textcoords="offset points", xytext=(5, -10), fontsize=6.5)
    allv = [x["actual"] for x in eval_test["predictions"]] + [x["predicted"] for x in eval_test["predictions"]] + [x["actual"] for x in eval_verify["predictions"]] + [x["predicted"] for x in eval_verify["predictions"]]
    lo, hi = min(allv) * 0.97, max(allv) * 1.03
    ax.plot([lo, hi], [lo, hi], "k--", linewidth=1, label="y = x")
    ax.set_xlim(lo, hi)
    ax.set_ylim(lo, hi)
    ax.set_xlabel("Actual K_geom (FEMM current-flow + analytical barrel)")
    ax.set_ylabel("Predicted K_geom (frozen model)")
    ax.set_title("Parity on held-out geometry family r3_staggered")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7.2, loc="upper left")

    ax = axes[1]
    labels = []
    actual = []
    pred = []
    colors = []
    for split, data, color in (("TEST", eval_test, "#d17b2f"), ("VERIFY", eval_verify, "#2f6f9e")):
        for x in data["predictions"]:
            labels.append(f"{split[:3]}-r{int(x['design']['n_rows'])}c{int(x['design']['n_cols'])} px{x['design']['pitch_x_mm']:.1f}")
            actual.append(x["actual"])
            pred.append(x["predicted"])
            colors.append(color)
    idx = np.arange(len(labels))
    ax.bar(idx, actual, color="#d9d9d9", edgecolor="#666666", label="actual")
    ax.plot(idx, pred, "o", color="#b23a48", label="predicted")
    ax.set_xticks(idx)
    ax.set_xticklabels(labels, rotation=55, ha="right", fontsize=6.5)
    ax.set_ylabel("K_geom")
    ax.set_title("Individual held-out points")
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend(fontsize=7.5)
    fig.suptitle(title + "\nDC L2 FEMM 2-D coupon; research surrogate only, not AC loss / not manufacturing release", fontsize=9.5)
    fig.savefig(p, dpi=180)
    plt.close(fig)
    return p


def plot_kgeom_dataset(store: SimulationStore, out_png: str | Path, target_name: str = "geometry_factor_total") -> Path:
    p = Path(out_png)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = store.get_samples(target_name=target_name, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW")
    fig, ax = plt.subplots(figsize=(7.6, 4.6), constrained_layout=True)
    markers = {"FIT": "o", "VAL": "s", "TEST": "D", "VERIFY": "^", "VERIFY2": "v"}
    colors = {"r1_rect": "#4c72b0", "r2_rect": "#dd8452", "r2_staggered": "#55a868", "r3_rect": "#8172b3", "r3_staggered": "#c44e52"}
    for split in ["FIT", "VAL", "TEST", "VERIFY", "VERIFY2"]:
        for group in sorted({r["group_id"] for r in rows if r["split"] == split}):
            sub = [r for r in rows if r["split"] == split and r["group_id"] == group]
            sub.sort(key=lambda r: r["params"]["n_vias"])
            ax.scatter([r["params"]["n_vias"] for r in sub], [r["target_value"] for r in sub], marker=markers[split], color=colors.get(group, "#555555"), s=52, edgecolor="black", linewidth=0.4, label=f"{group} / {split}")
    # connect by group for readability
    for group in sorted({r["group_id"] for r in rows if r["split"] in ("FIT", "VAL", "TEST", "VERIFY", "VERIFY2")}):
        sub = [r for r in rows if r["group_id"] == group and r["split"] in ("FIT", "VAL", "TEST", "VERIFY", "VERIFY2")]
        # only connect within same split (avoid mixing active px variants arbitrarily)
        for split in ("FIT", "VAL", "TEST", "VERIFY", "VERIFY2"):
            ss = sorted([r for r in sub if r["split"] == split], key=lambda r: r["params"]["n_vias"])
            if len(ss) >= 2:
                ax.plot([r["params"]["n_vias"] for r in ss], [r["target_value"] for r in ss], color=colors.get(group, "#555555"), alpha=0.35, linewidth=1)
    ax.set_xlabel("Number of vias N")
    ax.set_ylabel("K_geom = R_eff / R_ideal (DC)")
    ax.set_title("FEMM current-flow dataset: geometry / current-sharing correction K_geom\nFIT/VAL/TEST/VERIFY/VERIFY2 model data (layout scan omitted); fixed d=0.30 mm, plating 25 µm, copper 35 µm")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=6.5, ncol=2, loc="upper left")
    fig.savefig(p, dpi=180)
    plt.close(fig)
    return p


def plot_active_round(summary: dict[str, Any], out_png: str | Path) -> Path:
    p = Path(out_png)
    p.parent.mkdir(parents=True, exist_ok=True)
    items = summary["active_round"]["selected"]
    fig, ax = plt.subplots(figsize=(7.6, 4.2), constrained_layout=True)
    x = np.arange(len(items))
    pred = [i["predicted_k"] for i in items]
    actual = [i["actual_k_geom"] for i in items]
    std = [i["uncertainty_std"] for i in items]
    ax.errorbar(x - 0.08, pred, yerr=std, fmt="o", color="#3b6ea5", capsize=3, label="model v001 prediction ± std")
    ax.plot(x + 0.08, actual, "s", color="#b23a48", label="actual K_geom from real FEMM")
    for i, it in enumerate(items):
        ax.annotate(it["selection_reason"].split("_BETA")[0].replace("_", "\n"), (i, max(pred[i], actual[i]) + 0.025), ha="center", fontsize=6.5)
    ax.set_xticks(x)
    ax.set_xticklabels([f"AL-{i+1}\n{it['design']['family']}, {it['design']['n_cols']} cols, px={it['design']['pitch_x_mm']:.1f}" for i, it in enumerate(items)], fontsize=7)
    ax.set_ylabel("K_geom")
    ax.set_title("Active-learning batch (model v001 -> 6 real FEMM coupons): prediction discrepancy drives refit\nv001 failed the original TEST gate; adding these real FEMM points enabled v002 GPR to pass TEST + untouched VERIFY")
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend(fontsize=8)
    fig.savefig(p, dpi=180)
    plt.close(fig)
    return p
