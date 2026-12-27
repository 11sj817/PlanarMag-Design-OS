"""Parametric via-array geometry and manufacturing-rule checks."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any, Literal

from planarmag.core.models import Provenance, ViaSpec


@dataclass(frozen=True)
class ViaArraySpec:
    array_id: str
    n_rows: int
    n_cols: int
    pitch_x_m: float
    pitch_y_m: float
    finished_diameter_m: float
    plating_thickness_m: float
    barrel_length_m: float
    pattern: Literal["rect", "staggered"] = "rect"
    pad_diameter_m: float | None = None
    antipad_diameter_m: float | None = None
    connected_layers: tuple[str, ...] = ("L1",)
    origin_x_m: float = 0.0
    origin_y_m: float = 0.0

    def __post_init__(self) -> None:
        if self.n_rows < 1 or self.n_cols < 1:
            raise ValueError("n_rows and n_cols must be >= 1")
        for name in ("pitch_x_m", "pitch_y_m", "finished_diameter_m", "plating_thickness_m", "barrel_length_m"):
            v = getattr(self, name)
            if not (v > 0 and math.isfinite(v)):
                raise ValueError(f"{name} must be positive, got {v!r}")
        if self.pattern not in ("rect", "staggered"):
            raise ValueError("pattern must be 'rect' or 'staggered'")

    @property
    def n_vias(self) -> int:
        return self.n_rows * self.n_cols


def generate_via_array(spec: ViaArraySpec, *, provenance: Provenance | None = None) -> list[ViaSpec]:
    """Generate deterministic ViaSpec objects for a rectangular/staggered array."""
    vias: list[ViaSpec] = []
    for r in range(spec.n_rows):
        for c in range(spec.n_cols):
            x = spec.origin_x_m + c * spec.pitch_x_m + (0.5 * spec.pitch_x_m if (spec.pattern == "staggered" and r % 2 == 1) else 0.0)
            y = spec.origin_y_m + r * spec.pitch_y_m
            vias.append(
                ViaSpec(
                    via_id=f"{spec.array_id}-r{r + 1}c{c + 1}",
                    net="VIA_GROUP",
                    x_m=x,
                    y_m=y,
                    finished_diameter_m=spec.finished_diameter_m,
                    plating_thickness_m=spec.plating_thickness_m,
                    barrel_length_m=spec.barrel_length_m,
                    pad_diameter_m=spec.pad_diameter_m,
                    antipad_diameter_m=spec.antipad_diameter_m,
                    connected_layers=list(spec.connected_layers),
                    row=r,
                    col=c,
                    provenance=provenance,
                )
            )
    return vias


def array_bounding_box(vias: list[ViaSpec], include_diameter: str | None = None) -> dict[str, float]:
    """Bounding box of via centres plus optional diameter ('finished', 'pad', 'antipad')."""
    if not vias:
        return {"x_min_m": 0.0, "x_max_m": 0.0, "y_min_m": 0.0, "y_max_m": 0.0}
    extra = 0.0
    for v in vias:
        if include_diameter == "finished":
            extra = max(extra, v.finished_diameter_m / 2)
        elif include_diameter == "pad" and v.pad_diameter_m:
            extra = max(extra, v.pad_diameter_m / 2)
        elif include_diameter == "antipad" and v.antipad_diameter_m:
            extra = max(extra, v.antipad_diameter_m / 2)
    xs = [v.x_m for v in vias]
    ys = [v.y_m for v in vias]
    return {
        "x_min_m": min(xs) - extra,
        "x_max_m": max(xs) + extra,
        "y_min_m": min(ys) - extra,
        "y_max_m": max(ys) + extra,
    }


def check_via_layout(
    vias: list[ViaSpec],
    *,
    min_hole_to_hole_m: float = 0.25e-3,
    min_pad_to_pad_m: float | None = None,
    min_antipad_web_m: float | None = None,
    board_outline_m: list[tuple[float, float]] | None = None,
    min_board_edge_clearance_m: float | None = None,
) -> list[dict[str, Any]]:
    """Check centre spacing, pad/antipad webs and board-edge clearance.

    These are geometry-level checks only; they are not a DRC sign-off and do not
    cover voltage clearance, creepage, drilling aspect ratio or thermal limits.
    """
    violations: list[dict[str, Any]] = []
    for a, b in itertools.combinations(vias, 2):
        d = math.hypot(a.x_m - b.x_m, a.y_m - b.y_m)
        if d - a.finished_diameter_m / 2 - b.finished_diameter_m / 2 < min_hole_to_hole_m - 1e-15:
            violations.append(
                {
                    "rule": "hole_to_hole",
                    "vias": [a.via_id, b.via_id],
                    "observed_m": d - a.finished_diameter_m / 2 - b.finished_diameter_m / 2,
                    "limit_m": min_hole_to_hole_m,
                }
            )
        if min_pad_to_pad_m is not None and a.pad_diameter_m and b.pad_diameter_m:
            edge = d - a.pad_diameter_m / 2 - b.pad_diameter_m / 2
            if edge < min_pad_to_pad_m - 1e-15:
                violations.append(
                    {"rule": "pad_to_pad", "vias": [a.via_id, b.via_id], "observed_m": edge, "limit_m": min_pad_to_pad_m}
                )
        if min_antipad_web_m is not None and a.antipad_diameter_m and b.antipad_diameter_m:
            edge = d - a.antipad_diameter_m / 2 - b.antipad_diameter_m / 2
            if edge < min_antipad_web_m - 1e-15:
                violations.append(
                    {
                        "rule": "antipad_web",
                        "vias": [a.via_id, b.via_id],
                        "observed_m": edge,
                        "limit_m": min_antipad_web_m,
                    }
                )
    if board_outline_m and min_board_edge_clearance_m is not None:
        xs = [p[0] for p in board_outline_m]
        ys = [p[1] for p in board_outline_m]
        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        for v in vias:
            r = (v.pad_diameter_m or v.finished_diameter_m) / 2
            margin = min(v.x_m - xmin, xmax - v.x_m, v.y_m - ymin, ymax - v.y_m) - r
            if margin < min_board_edge_clearance_m - 1e-15:
                violations.append(
                    {
                        "rule": "board_edge_clearance",
                        "vias": [v.via_id],
                        "observed_m": margin,
                        "limit_m": min_board_edge_clearance_m,
                    }
                )
    return violations


def layout_manufacturability(
    n_rows: int,
    n_cols: int,
    pitch_x_m: float,
    pitch_y_m: float,
    finished_diameter_m: float,
    plating_thickness_m: float,
    barrel_length_m: float,
    *,
    pattern: Literal["rect", "staggered"] = "rect",
    pad_diameter_m: float | None = None,
    antipad_diameter_m: float | None = None,
    min_hole_to_hole_m: float = 0.25e-3,
    min_pad_to_pad_m: float | None = None,
    min_antipad_web_m: float | None = None,
) -> dict[str, Any]:
    """Build an array and return geometry + web spacing (used by optimization)."""
    spec = ViaArraySpec(
        array_id="ARR",
        n_rows=n_rows,
        n_cols=n_cols,
        pitch_x_m=pitch_x_m,
        pitch_y_m=pitch_y_m,
        finished_diameter_m=finished_diameter_m,
        plating_thickness_m=plating_thickness_m,
        barrel_length_m=barrel_length_m,
        pattern=pattern,
        pad_diameter_m=pad_diameter_m,
        antipad_diameter_m=antipad_diameter_m,
    )
    vias = generate_via_array(spec)
    violations = check_via_layout(
        vias,
        min_hole_to_hole_m=min_hole_to_hole_m,
        min_pad_to_pad_m=min_pad_to_pad_m,
        min_antipad_web_m=min_antipad_web_m,
    )
    return {
        "spec": spec,
        "vias": vias,
        "violations": violations,
        "n_vias": len(vias),
        "bbox": array_bounding_box(vias, include_diameter="pad" if pad_diameter_m else "finished"),
    }
