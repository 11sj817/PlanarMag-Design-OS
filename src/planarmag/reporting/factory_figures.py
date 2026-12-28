"""Validation figures for the Simulation Data Factory and correction model.

All captions are derived from the data/model records passed to the plotting
functions; the module never hard-codes a model release verdict.
"""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any, Iterable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from planarmag.experiments.store import SimulationStore  # noqa: E402


# ---------------------------------------------------------------------------
# small formatting helpers
# ---------------------------------------------------------------------------
def _fmt(value: Any, fmt: str = ".4f", default: str = "n/a") -> str:
    try:
        if value is None:
            return default
        return format(float(value), fmt)
    except (TypeError, ValueError):
        return default


def _design_of(point: dict[str, Any]) -> dict[str, Any]:
    design = point.get("design")
    if not isinstance(design, dict):
        design = {}
    return {
        "n_rows": design.get("n_rows", point.get("n_rows")),
        "n_cols": design.get("n_cols", point.get("n_cols")),
        "pattern": design.get("pattern", point.get("pattern")),
        "pitch_x_mm": design.get("pitch_x_mm", point.get("pitch_x_mm")),
        "pitch_y_mm": design.get("pitch_y_mm", point.get("pitch_y_mm")),
    }


def _design_available(design: dict[str, Any]) -> bool:
    return all(design.get(k) is not None for k in ("n_rows", "n_cols", "pitch_x_mm"))


def _design_annotation(design: dict[str, Any]) -> str:
    if not _design_available(design):
        return ""
    return f"r{int(design['n_rows'])}c{int(design['n_cols'])}\npx={float(design['pitch_x_mm']):.1f}"


def _split_label(split: str, *, short: bool = False) -> str:
    s = (split or "").upper()
    if short:
        return {"TEST": "TEST", "VERIFY": "VER", "VERIFY2": "VER2"}.get(s, s[:4] or "SPLIT")
    if s == "TEST":
        return "TEST (initial held-out family)"
    if s == "VERIFY2":
        return "VERIFY2 (untouched, after freeze)"
    if s == "VERIFY":
        return "VERIFY (held-out, after freeze)"
    return f"{s or 'HELD-OUT'} (after freeze)"


def _metric_text(metrics: dict[str, Any] | None) -> str:
    m = metrics or {}
    parts = []
    if m.get("r2") is not None:
        parts.append(f"R²={_fmt(m.get('r2'))}")
    if m.get("mape_pct") is not None:
        parts.append(f"MAPE={_fmt(m.get('mape_pct'), '.2f')}%")
    return ", ".join(parts) if parts else "metrics n/a"


# ---------------------------------------------------------------------------
# parity figure
# ---------------------------------------------------------------------------
def plot_model_parity(
    eval_test: dict[str, Any],
    eval_verify: dict[str, Any],
    out_png: str | Path,
    title: str = "Physics correction K_geom: frozen model predictions",
) -> Path:
    p = Path(out_png)
    p.parent.mkdir(parents=True, exist_ok=True)
    test_split = str(eval_test.get("split") or "TEST")
    verify_split = str(eval_verify.get("split") or "VERIFY")

    series = (
        (_split_label(test_split), eval_test, "#d17b2f", "o"),
        (_split_label(verify_split), eval_verify, "#2f6f9e", "^"),
    )
    fig, axes = plt.subplots(1, 2, figsize=(9.8, 4.3), constrained_layout=True)
    ax = axes[0]
    allv: list[float] = []
    for label, data, color, marker in series:
        preds = data.get("predictions") or []
        act = [float(x["actual"]) for x in preds]
        pred = [float(x["predicted"]) for x in preds]
        allv.extend(act + pred)
        ax.scatter(
            act,
            pred,
            label=f"{label}: {_metric_text(data.get('metrics'))}",
            color=color,
            marker=marker,
            s=55,
            edgecolor="black",
            linewidth=0.5,
        )
        for x in preds:
            annotation = _design_annotation(_design_of(x))
            if annotation:
                ax.annotate(annotation, (float(x["actual"]), float(x["predicted"])), textcoords="offset points", xytext=(5, -10), fontsize=6.5)
            else:
                ax.annotate(str(x.get("sample_id", ""))[-12:], (float(x["actual"]), float(x["predicted"])), textcoords="offset points", xytext=(5, -10), fontsize=6.5)
    if not allv:
        allv = [1.0, 1.0]
    lo, hi = min(allv) * 0.97, max(allv) * 1.03
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        lo, hi = 0.0, 2.0
    ax.plot([lo, hi], [lo, hi], "k--", linewidth=1, label="y = x")
    ax.set_xlim(lo, hi)
    ax.set_ylim(lo, hi)
    ax.set_xlabel("Actual K_geom (FEMM current-flow + analytical barrel)")
    ax.set_ylabel("Predicted K_geom (frozen model)")
    test_groups = sorted({str(x.get("group_id")) for x in (eval_test.get("predictions") or []) if x.get("group_id")})
    family = "/".join(test_groups) if test_groups else "held-out geometry family"
    ax.set_title(f"Parity on held-out geometry family {family}")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7.2, loc="upper left")

    ax = axes[1]
    labels: list[str] = []
    actual: list[float] = []
    pred: list[float] = []
    colors: list[str] = []
    for split, data, color, _marker in series:
        short = _split_label(split, short=True)
        for x in data.get("predictions") or []:
            d = _design_of(x)
            if _design_available(d):
                labels.append(f"{short}-r{int(d['n_rows'])}c{int(d['n_cols'])} px{float(d['pitch_x_mm']):.1f}")
            else:
                labels.append(f"{short}-{str(x.get('sample_id', '?'))[-10:]}")
            actual.append(float(x["actual"]))
            pred.append(float(x["predicted"]))
            colors.append(color)
    idx = np.arange(len(labels))
    if len(labels):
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


# ---------------------------------------------------------------------------
# dataset figure
# ---------------------------------------------------------------------------
def plot_kgeom_dataset(store: SimulationStore, out_png: str | Path, target_name: str = "geometry_factor_total") -> Path:
    p = Path(out_png)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = store.get_samples(target_name=target_name, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW")
    fig, ax = plt.subplots(figsize=(7.6, 4.6), constrained_layout=True)
    markers = {"FIT": "o", "VAL": "s", "TEST": "D", "VERIFY": "^", "VERIFY2": "v", "LAYOUT_SCAN": "X"}
    colors = {
        "r1_rect": "#4c72b0",
        "r2_rect": "#dd8452",
        "r2_staggered": "#55a868",
        "r3_rect": "#8172b3",
        "r3_staggered": "#c44e52",
    }
    split_order = ["FIT", "VAL", "TEST", "VERIFY", "VERIFY2"]
    present_splits = [s for s in split_order if any(r.get("split") == s for r in rows)]
    for split in present_splits:
        for group in sorted({r.get("group_id") for r in rows if r.get("split") == split}):
            sub = [r for r in rows if r.get("split") == split and r.get("group_id") == group]
            sub.sort(key=lambda r: r["params"]["n_vias"])
            ax.scatter(
                [r["params"]["n_vias"] for r in sub],
                [r["target_value"] for r in sub],
                marker=markers.get(split, "o"),
                color=colors.get(group, "#555555"),
                s=52,
                edgecolor="black",
                linewidth=0.4,
                label=f"{group} / {split}",
            )
    for group in sorted({r.get("group_id") for r in rows if r.get("split") in split_order}):
        for split in present_splits:
            ss = sorted(
                [r for r in rows if r.get("group_id") == group and r.get("split") == split],
                key=lambda r: r["params"]["n_vias"],
            )
            if len(ss) >= 2:
                ax.plot(
                    [r["params"]["n_vias"] for r in ss],
                    [r["target_value"] for r in ss],
                    color=colors.get(group, "#555555"),
                    alpha=0.35,
                    linewidth=1,
                )
    ax.set_xlabel("Number of vias N")
    ax.set_ylabel("K_geom = R_eff / R_ideal (DC)")
    ax.set_title(
        "FEMM current-flow dataset: geometry / current-sharing correction K_geom\n"
        "FIT/VAL/TEST/VERIFY/VERIFY2 model data (layout scan omitted); fixed d=0.30 mm, plating 25 µm, copper 35 µm"
    )
    ax.grid(True, alpha=0.3)
    if present_splits:
        ax.legend(fontsize=6.5, ncol=2, loc="upper left")
    fig.savefig(p, dpi=180)
    plt.close(fig)
    return p


# ---------------------------------------------------------------------------
# active-learning figure
# ---------------------------------------------------------------------------
def _model_rows_from_summary(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """Best-effort fallback when the caller does not pass DB model records."""
    rows: list[dict[str, Any]] = []
    raw_models = summary.get("models") if isinstance(summary, dict) else None
    if not isinstance(raw_models, list):
        return rows
    for m in raw_models:
        if not isinstance(m, dict):
            continue
        metrics = m.get("metrics") if isinstance(m.get("metrics"), dict) else {}
        test_m = metrics.get("test") if isinstance(metrics.get("test"), dict) else {}
        v2_m = metrics.get("verify2") if isinstance(metrics.get("verify2"), dict) else {}
        rows.append(
            {
                "version": m.get("version", "?"),
                "status": m.get("status", "UNKNOWN"),
                "model_type": m.get("model_type"),
                "test_r2": test_m.get("r2"),
                "verify2_r2": v2_m.get("r2"),
            }
        )
    return rows


def build_active_round_caption(
    summary: dict[str, Any],
    models: Iterable[dict[str, Any]] | None = None,
    *,
    source_model_version: str | None = None,
) -> list[str]:
    """Build figure caption lines from real model status/metrics.

    Never asserts a release that is not present in the supplied model records.
    """
    summary = summary if isinstance(summary, dict) else {}
    items = ((summary.get("active_round") or {}).get("selected") or []) if isinstance(summary.get("active_round"), dict) else []
    n_items = len(items)
    src = source_model_version or ((summary.get("model_v1") or {}).get("version") if isinstance(summary.get("model_v1"), dict) else None) or "candidate model"

    if models is None:
        rows = _model_rows_from_summary(summary)
    else:
        rows = []
        for m in models:
            if not isinstance(m, dict):
                continue
            rows.append(
                {
                    "version": m.get("version", "?"),
                    "status": m.get("status", "UNKNOWN"),
                    "model_type": m.get("model_type"),
                    "test_r2": m.get("test_r2"),
                    "verify2_r2": m.get("verify2_r2"),
                    "verify_domain_coverage": m.get("verify_domain_coverage"),
                    "verify_n_in_domain": m.get("verify_n_in_domain"),
                    "verify_n_total": m.get("verify_n_total"),
                    "verify2_domain_coverage": m.get("verify2_domain_coverage"),
                    "test_domain_coverage": m.get("test_domain_coverage"),
                    "gate_pass": m.get("gate_pass"),
                    "gate_reasons": m.get("gate_reasons") or [],
                }
            )
    # sort model rows by version when possible
    def _ver_key(row: dict[str, Any]) -> tuple[int, str]:
        v = str(row.get("version", ""))
        digits = "".join(ch for ch in v if ch.isdigit())
        return (int(digits) if digits else 10**9, v)

    rows.sort(key=_ver_key)

    lines = [f"Active-learning batch ({src} -> {n_items} real FEMM coupons): prediction discrepancy drives refit"]
    if not rows:
        lines.append("Model release status not supplied to this figure; see database models table (no release claim).")
        return lines

    parts: list[str] = []
    released: list[str] = []
    for row in rows:
        ver = row.get("version", "?")
        status = str(row.get("status", "UNKNOWN"))
        detail: list[str] = []
        if row.get("test_r2") is not None:
            detail.append(f"TEST R²={_fmt(row['test_r2'])}")
        if row.get("verify2_r2") is not None:
            detail.append(f"VERIFY2 R²={_fmt(row['verify2_r2'])}")
        if row.get("gate_pass") is False:
            reasons = [str(r) for r in (row.get("gate_reasons") or [])]
            cov = row.get("verify_domain_coverage")
            n_in = row.get("verify_n_in_domain")
            n_tot = row.get("verify_n_total")
            if cov is not None and float(cov) < 1.0 - 1e-12 and n_in is not None and n_tot is not None:
                detail.append(f"release gate FAILED: VERIFY-A domain {int(n_in)}/{int(n_tot)}")
            elif reasons:
                detail.append("release gate FAILED: " + "; ".join(reasons[:2]))
            else:
                detail.append("release gate FAILED")
        elif row.get("gate_pass") is True:
            covs = []
            if row.get("test_domain_coverage") is not None:
                covs.append(f"TEST {_fmt(row['test_domain_coverage'], '.2f')}")
            if row.get("verify2_domain_coverage") is not None:
                covs.append(f"VERIFY2 {_fmt(row['verify2_domain_coverage'], '.2f')}")
            detail.append("gate PASS" + (f" ({', '.join(covs)} domain)" if covs else ""))
        if status == "RELEASED_RESEARCH":
            released.append(str(ver))
            detail.append("research surrogate only")
        parts.append(f"{ver} {status}" + (f" ({'; '.join(detail)})" if detail else ""))
    lines.append("Model chain from records: " + " -> ".join(parts))
    if released:
        lines.append("RELEASED_RESEARCH: " + ", ".join(released) + " (research surrogate only; not manufacturing release)")
    else:
        lines.append("No model has status RELEASED_RESEARCH in supplied records; no release is claimed.")
    return lines


def plot_active_round(
    summary: dict[str, Any],
    out_png: str | Path,
    *,
    models: Iterable[dict[str, Any]] | None = None,
    source_model_version: str | None = None,
) -> Path:
    p = Path(out_png)
    p.parent.mkdir(parents=True, exist_ok=True)
    summary = summary if isinstance(summary, dict) else {}
    items = ((summary.get("active_round") or {}).get("selected") or []) if isinstance(summary.get("active_round"), dict) else []
    src = source_model_version or ((summary.get("model_v1") or {}).get("version") if isinstance(summary.get("model_v1"), dict) else None) or "candidate model"

    fig, ax = plt.subplots(figsize=(8.4, 4.8), constrained_layout=True)
    x = np.arange(len(items))
    pred = [float(i.get("predicted_k", np.nan)) for i in items]
    actual = [float(i.get("actual_k_geom", np.nan)) for i in items]
    std = [float(i.get("uncertainty_std", 0.0) or 0.0) for i in items]
    if items:
        ax.errorbar(x - 0.08, pred, yerr=std, fmt="o", color="#3b6ea5", capsize=3, label=f"{src} prediction ± std")
        ax.plot(x + 0.08, actual, "s", color="#b23a48", label="actual K_geom from real FEMM")
        for i, it in enumerate(items):
            reason = str(it.get("selection_reason") or "").split("_BETA")[0].replace("_", "\n")
            top = np.nanmax([pred[i], actual[i]]) if np.isfinite(pred[i]) or np.isfinite(actual[i]) else 0.0
            if reason:
                ax.annotate(reason, (i, top + 0.025), ha="center", fontsize=6.5)
        tick_labels = []
        for i, it in enumerate(items):
            d = _design_of(it)
            family = d.get("pattern") or "?"
            # the selected design stores family explicitly; prefer it when present
            if isinstance(it.get("design"), dict) and it["design"].get("family"):
                family = it["design"]["family"]
            if d.get("n_cols") is not None and d.get("pitch_x_mm") is not None:
                tick_labels.append(f"AL-{i + 1}\n{family}, {d['n_cols']} cols, px={float(d['pitch_x_mm']):.1f}")
            else:
                tick_labels.append(f"AL-{i + 1}")
        ax.set_xticks(x)
        ax.set_xticklabels(tick_labels, fontsize=7)
    ax.set_ylabel("K_geom")
    ax.grid(True, axis="y", alpha=0.3)
    if items:
        ax.legend(fontsize=8)
    caption = build_active_round_caption(summary, models, source_model_version=source_model_version)
    wrapped: list[str] = []
    for line in caption:
        wrapped.extend(textwrap.wrap(line, width=118) or [""])
    fig.suptitle("\n".join(wrapped), fontsize=8.4)
    fig.savefig(p, dpi=180)
    plt.close(fig)
    return p
