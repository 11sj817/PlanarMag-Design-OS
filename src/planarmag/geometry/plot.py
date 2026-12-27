"""2-D engineering drawings for copper exits and via arrays."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Circle, Polygon  # noqa: E402

from planarmag.core.models import ViaSpec  # noqa: E402
from planarmag.geometry.trace import CopperExitDesign  # noqa: E402


def _poly_xy(points: list[dict[str, float]]) -> list[tuple[float, float]]:
    return [(p["x_m"] * 1e3, p["y_m"] * 1e3) for p in points]


def plot_copper_exit_variants(variants: dict[str, CopperExitDesign], path: str | Path, title: str = "BENCHMARK-001 copper exit variants") -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    n = len(variants)
    fig, axes = plt.subplots(1, n, figsize=(4.2 * n, 4.2), constrained_layout=True)
    if n == 1:
        axes = [axes]
    for ax, (name, d) in zip(axes, variants.items()):
        polygons = d["polygons"] if isinstance(d, dict) else d.polygons
        r_ideal = d["r_ideal_ohm"] if isinstance(d, dict) else d.r_ideal_ohm
        w_min = d["bottleneck_width_m"] if isinstance(d, dict) else d.bottleneck_width_m
        for poly in polygons:
            pts = _poly_xy(poly["points_m"])
            ax.add_patch(Polygon(pts, closed=True, facecolor="#c87533", edgecolor="#5a3414", alpha=0.85, linewidth=1.2))
        ax.autoscale_view()
        ax.set_aspect("equal")
        ax.grid(True, alpha=0.25)
        ax.set_title(f"{name}\nR_ideal = {r_ideal*1e3:.3f} mΩ, w_min = {w_min*1e3:.2f} mm", fontsize=9)
        ax.set_xlabel("x (mm)")
        ax.set_ylabel("y (mm)")
    fig.suptitle(title + "  (not for manufacturing; teaching geometry)", fontsize=10)
    fig.savefig(p, dpi=180)
    plt.close(fig)
    return p


def plot_via_layout(
    vias: list[ViaSpec],
    path: str | Path,
    *,
    title: str = "Via array layout",
    board_outline_m: list[tuple[float, float]] | None = None,
    annotate: bool = True,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(6.4, 4.8), constrained_layout=True)
    if board_outline_m:
        pts = [(x * 1e3, y * 1e3) for x, y in board_outline_m]
        ax.add_patch(Polygon(pts, closed=True, facecolor="#f4efe4", edgecolor="#333333", linewidth=1.2))
    for v in vias:
        if v.antipad_diameter_m:
            ax.add_patch(Circle((v.x_m * 1e3, v.y_m * 1e3), v.antipad_diameter_m * 0.5e3, facecolor="#d9e6f2", edgecolor="#7a9cbd", linewidth=0.6, alpha=0.9))
        if v.pad_diameter_m:
            ax.add_patch(Circle((v.x_m * 1e3, v.y_m * 1e3), v.pad_diameter_m * 0.5e3, facecolor="#e2b06f", edgecolor="#6b4b1e", linewidth=0.8))
        ax.add_patch(Circle((v.x_m * 1e3, v.y_m * 1e3), v.finished_diameter_m * 0.5e3, facecolor="white", edgecolor="#2b2b2b", linewidth=0.9))
    if vias:
        xs = [v.x_m * 1e3 for v in vias]
        ys = [v.y_m * 1e3 for v in vias]
        pad = max([v.pad_diameter_m or v.finished_diameter_m for v in vias]) * 0.7e3
        ax.set_xlim(min(xs) - pad, max(xs) + pad)
        ax.set_ylim(min(ys) - pad, max(ys) + pad)
        # pitch annotation
        if vias[0].pad_diameter_m:
            if len(vias) > 1 and vias[0].y_m == vias[1].y_m:
                ax.annotate("", xy=(vias[0].x_m * 1e3, vias[0].y_m * 1e3), xytext=(vias[1].x_m * 1e3, vias[1].y_m * 1e3),
                            arrowprops=dict(arrowstyle="<->", color="#333333", lw=0.9))
                ax.text((vias[0].x_m + vias[1].x_m) * 0.5e3, vias[0].y_m * 1e3 + pad * 0.15, f"px={abs(vias[1].x_m-vias[0].x_m)*1e3:.2f} mm", ha="center", fontsize=8)
    ax.set_aspect("equal")
    ax.set_xlabel("x (mm)")
    ax.set_ylabel("y (mm)")
    ax.grid(True, alpha=0.25)
    ax.set_title(f"{title}\nN={len(vias)}; finished Ø={vias[0].finished_diameter_m*1e3:.2f} mm, plating={vias[0].plating_thickness_m*1e6:.0f} µm" if vias else title, fontsize=10)
    fig.savefig(p, dpi=180)
    plt.close(fig)
    return p
