"""Parametric copper-exit shapes: equal-width, tapered, branch and local neck."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.models import Point2D


def polygon_area(points: list[Point2D]) -> float:
    """Signed shoelace area (m^2)."""
    s = 0.0
    n = len(points)
    for i in range(n):
        a = points[i]
        b = points[(i + 1) % n]
        s += a.x_m * b.y_m - b.x_m * a.y_m
    return 0.5 * s


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[Point2D]:
    return [Point2D(x_m=x0, y_m=y0), Point2D(x_m=x1, y_m=y0), Point2D(x_m=x1, y_m=y1), Point2D(x_m=x0, y_m=y1)]


def _rotate_rect(x0: float, y0: float, length: float, width: float, angle_rad: float, side: int) -> list[Point2D]:
    """Rectangle starting at (x0,y0), extending along angle, centred on its local axis."""
    dx, dy = math.cos(angle_rad) * length, math.sin(angle_rad) * length
    nx, ny = -math.sin(angle_rad) * width / 2, math.cos(angle_rad) * width / 2
    # small sign flip moves the branch from the trunk centreline side
    pts = [
        (x0 + nx * side, y0 + ny * side),
        (x0 + dx + nx * side, y0 + dy + ny * side),
        (x0 + dx - nx * side, y0 + dy - ny * side),
        (x0 - nx * side, y0 - ny * side),
    ]
    return [Point2D(x_m=x, y_m=y) for x, y in pts]


@dataclass(frozen=True)
class CopperExitDesign:
    style: str
    polygons: list[dict[str, Any]]
    r_ideal_ohm: float
    bottleneck_width_m: float
    total_area_m2: float
    notes: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "style": self.style,
            "polygons": self.polygons,
            "r_ideal_ohm": self.r_ideal_ohm,
            "bottleneck_width_m": self.bottleneck_width_m,
            "total_area_m2": self.total_area_m2,
            "notes": self.notes,
        }


def _taper_polygon(x0: float, y0: float, length: float, w_in: float, w_out: float) -> list[Point2D]:
    return [
        Point2D(x_m=x0, y_m=y0 - w_in / 2),
        Point2D(x_m=x0 + length, y_m=y0 - w_out / 2),
        Point2D(x_m=x0 + length, y_m=y0 + w_out / 2),
        Point2D(x_m=x0, y_m=y0 + w_in / 2),
    ]


def make_copper_exit(
    style: str,
    length_m: float,
    inlet_width_m: float,
    outlet_width_m: float,
    thickness_m: float,
    *,
    neck_length_m: float | None = None,
    neck_width_m: float | None = None,
    branch_angle_deg: float = 35.0,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
) -> CopperExitDesign:
    """Create a 2-D copper exit shape and its ideal 1-D DC resistance.

    Styles:
      * ``straight``: constant width = inlet_width (outlet_width ignored).
      * ``taper``: linear width transition inlet -> outlet over length.
      * ``straight_neck``: local narrowed section of ``neck_length_m`` and
        ``neck_width_m`` inside a straight trace, then widening back.
      * ``branch``: a trunk splits into two symmetric branches, each carrying
        half of the current; branch ends have width ``outlet_width`` each.
    """
    if length_m <= 0 or inlet_width_m <= 0 or outlet_width_m <= 0 or thickness_m <= 0:
        raise ValueError("length, widths and thickness must be positive")
    if style not in ("straight", "taper", "straight_neck", "branch"):
        raise ValueError(f"unknown copper exit style: {style!r}")
    if not (5.0 <= branch_angle_deg <= 80.0):
        raise ValueError("branch_angle_deg must be within [5, 80] degrees")
    L, t = length_m, thickness_m

    polys: list[dict[str, Any]] = []
    def add(poly_id: str, role: str, pts: list[Point2D]) -> None:
        polys.append(
            {
                "polygon_id": poly_id,
                "role": role,
                "points_m": [{"x_m": p.x_m, "y_m": p.y_m} for p in pts],
            }
        )

    if style == "straight":
        add("trunk", "equal_width", _rect(0, -inlet_width_m / 2, L, inlet_width_m / 2))
        r = rho_ohm_m * L / (inlet_width_m * t)
        return CopperExitDesign(style, polys, r, min(inlet_width_m, (rho_ohm_m * L / (t * r))), inlet_width_m * L,
                                "equal-width straight strip, uniform current density assumed")

    if style == "taper":
        add("taper", "linear_taper", _taper_polygon(0, 0, L, inlet_width_m, outlet_width_m))
        if abs(outlet_width_m - inlet_width_m) < 1e-18:
            r = rho_ohm_m * L / (inlet_width_m * t)
        else:
            r = rho_ohm_m * L / (t * (outlet_width_m - inlet_width_m)) * math.log(outlet_width_m / inlet_width_m)
        area = 0.5 * (inlet_width_m + outlet_width_m) * L
        return CopperExitDesign(style, polys, r, min(inlet_width_m, outlet_width_m), area,
                                "linear taper; R = rho*L/(t*(w_out-w_in))*ln(w_out/w_in)")

    if style == "straight_neck":
        max_neck_w = min(inlet_width_m, outlet_width_m)
        nw = neck_width_m if neck_width_m is not None else max_neck_w * 0.5
        nl = neck_length_m if neck_length_m is not None else L / 3
        if nl <= 0 or nl > L:
            raise ValueError(f"neck_length_m must be in (0, L], got {nl!r} with L={L!r}")
        if nw <= 0 or nw > max_neck_w:
            raise ValueError(f"neck_width_m must be in (0, min(inlet,outlet)={max_neck_w!r}], got {nw!r}")
        lead = (L - nl) / 2
        # three abutted trapezoids/rectangles along x; drawing only, resistance uses 1-D series integral
        add("lead_a", "lead", _rect(0, -inlet_width_m / 2, lead, inlet_width_m / 2))
        add("neck", "local_copper_neck", _rect(lead, -nw / 2, lead + nl, nw / 2))
        add("lead_b", "lead", _rect(lead + nl, -inlet_width_m / 2, L, inlet_width_m / 2))
        r_lead = lead / (inlet_width_m * t)
        r_neck = nl / (nw * t)
        r = rho_ohm_m * (2 * r_lead + r_neck)
        area = inlet_width_m * 2 * lead + nw * nl
        return CopperExitDesign(style, polys, r, nw, area, "local copper neck; ideal 1-D series segments")

    if style == "branch":
        half = L / 2
        trunk_w = inlet_width_m
        br_w = min(outlet_width_m, trunk_w)
        theta = math.radians(branch_angle_deg)
        # trunk from x=0 to x=half, then two branch polygons from split point
        add("trunk", "trunk", _rect(0, -trunk_w / 2, half, trunk_w / 2))
        # Achieve as much branch separation as fits inside total length L.
        # Branch rectangles are rotated, so their far corner extends by
        # (br_w/2)*sin(theta) beyond bl*cos(theta).  Keep every polygon point inside
        # x <= L while achieving as much separation as fits.
        sep_target = max(outlet_width_m * 2.0, trunk_w)
        x_margin = 0.5 * br_w * math.sin(theta)
        max_branch_len = (L - half - x_margin) / math.cos(theta)
        if max_branch_len <= 0:
            raise ValueError("branch style geometry does not fit inside length L; increase L or reduce angle/width")
        bl = min(max_branch_len, 0.5 * sep_target / max(math.tan(theta), 1e-6))
        if bl <= 0:
            raise ValueError("computed branch length is non-positive; adjust lengths/angle")
        # start branches at split centre; overlap at trunk end ensures electrical continuity
        add("branch_a", "branch", _rotate_rect(half, 0.0, bl, br_w, -theta, 1))
        add("branch_b", "branch", _rotate_rect(half, 0.0, bl, br_w, theta, -1))
        r_trunk = half / (trunk_w * t)
        r_branch = bl / (br_w * t)
        r = rho_ohm_m * (r_trunk + r_branch / 2.0)
        area = 2 * br_w * bl + trunk_w * half
        return CopperExitDesign(
            style,
            polys,
            r,
            min(trunk_w, br_w),
            area,
            "one trunk splitting into two symmetric branches of equal width, both wholly inside x in [0,L]; simple parallel 1-D resistance; overlap region area not subtracted",
        )

    raise ValueError(f"unknown copper exit style: {style!r}")


def copper_exit_variants(length_m: float, inlet_width_m: float, thickness_m: float) -> dict[str, CopperExitDesign]:
    """Standard comparison set used by BENCHMARK-001."""
    return {
        "straight": make_copper_exit("straight", length_m, inlet_width_m, inlet_width_m, thickness_m),
        "taper": make_copper_exit("taper", length_m, inlet_width_m, inlet_width_m * 2.0, thickness_m),
        "straight_neck": make_copper_exit(
            "straight_neck", length_m, inlet_width_m, inlet_width_m, thickness_m,
            neck_length_m=length_m / 3.0, neck_width_m=inlet_width_m * 0.5,
        ),
        "branch": make_copper_exit(
            "branch", length_m, inlet_width_m, inlet_width_m * 0.75, thickness_m, branch_angle_deg=35.0
        ),
    }
