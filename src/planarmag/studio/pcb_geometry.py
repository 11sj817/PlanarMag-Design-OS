"""Studio V1 parametric PCB winding geometry generator and exporter (offline).

Public API
----------
``generate_geometry(project, out_dir=None, options=None) -> dict``
    Build a deterministic, solver-neutral 2-D/stackup PCB winding geometry from
    a project dictionary and optional overrides.  When ``out_dir`` is given the
    geometry is exported to ``geometry.json`` (with SHA-256), ``layers_top.svg``,
    ``cross_section.svg``, ``preview.png`` (matplotlib when available),
    ``model.obj`` and ``checks.csv``.
``build_geometry`` is an alias of ``generate_geometry``.

Return value
------------
``{ok, status, geometry, files, previews, checks, warnings, assumptions,
hardware: "NOT_RELEASED", ...}``.  ``status`` is ``PASS``/``WARN``/``FAIL`` and
``ok`` is ``status != "FAIL"``.  Invalid inputs or geometric failures return a
structured ``FAIL`` result (never an exception for bad user data).

All stored coordinates are SI (metres); presentation fields (``*_mm``) are
provided alongside.  The geometry is a research/teaching layout source shared
by the Studio service and downstream KiCad/Maxwell/FEMM adapters; it is **not**
a fabrication drawing, not DRC-signed-off, and hardware is ``NOT_RELEASED``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from planarmag.core.models import ViaSpec
from planarmag.geometry.spiral import (
    SpiralSpec,
    generate_spiral_winding,
    point_in_polygon,
    point_to_segment_distance,
    polygon_is_simple,
    segments_cross_properly,
    segments_intersect,
    shoelace_area,
)
from planarmag.geometry.via_array import (
    ViaArraySpec,
    check_via_layout,
    generate_via_array,
)

SCHEMA_VERSION = "1.0.0"
MODEL_VERSION = "1.0.0"
GEOMETRY_KIND = "pcb_winding_geometry"
HARDWARE_STATUS = "NOT_RELEASED"

_TOL = 1e-12
_ARC_STEP_DEG = 2.0

# Default assumptions (all lengths in metres).  Every default that is actually
# used is recorded in the return value's ``assumptions`` / ``warnings`` lists.
_DEFAULT_LAYERS = 4
_DEFAULT_SEQUENCE = "SPPS"
_DEFAULT_COPPER_T = 70e-6
_DEFAULT_COPPER_W = 2.0e-3
_DEFAULT_SPACING = 0.25e-3
_DEFAULT_DIELECTRIC = 0.20e-3
_DEFAULT_INNER_CLEARANCE = 0.5e-3
_DEFAULT_EDGE_CLEARANCE = 0.4e-3
_DEFAULT_LEAD_PROTRUSION = 0.5e-3
_DEFAULT_BOARD_MARGIN = 0.3e-3
_DEFAULT_FRAME_M = 1.0e-3
_DEFAULT_POST_ASPECT = 0.8  # post_w / post_h
_DEFAULT_CORNER_RADIUS = 0.4e-3
_DEFAULT_MIN_SPACING = 0.15e-3
_DEFAULT_MIN_WIDTH = 0.15e-3
_DEFAULT_AE = 1.0e-4
_DEFAULT_AW = 1.0e-4
_DEFAULT_LE = 0.06
_DEFAULT_GAP = 0.2e-3
_DEFAULT_VIA_COUNT = 2
_DEFAULT_VIA_D = 0.3e-3
_DEFAULT_VIA_PLATING = 25e-6
_DEFAULT_VIA_PITCH = 1.0e-3
_DEFAULT_ANNULAR_RING = 0.15e-3
_DEFAULT_ANTIPAD_GAP = 0.10e-3
_DEFAULT_VIA_EDGE_MARGIN = 0.35e-3
_DEFAULT_VIA_CORE_GAP = 0.35e-3
_DEFAULT_VIA_TO_COPPER = 0.20e-3
_DEFAULT_VIA_TO_CORE = 0.20e-3
_DEFAULT_MIN_BOARD_EDGE = 0.20e-3
_DEFAULT_FOOTPRINT_SLACK = 0.2e-3
_DEFAULT_CORE_PLATE_T = 2.0e-3

_SIDE_CODE_TO_NAME = {"P": "primary", "S": "secondary", "A": "auxiliary"}
_SIDE_ALIASES = {
    "p": "P", "pri": "P", "prim": "P", "primary": "P", "原边": "P", "一次": "P",
    "s": "S", "sec": "S", "second": "S", "secondary": "S", "副边": "S", "二次": "S",
    "a": "A", "aux": "A", "auxiliary": "A", "辅助": "A",
}
_SHAPE_ALIASES = {
    "rect": "rect", "square": "rect", "rectangular": "rect", "rectangle": "rect",
    "rounded_rect": "rounded_rect", "rounded-rectangle": "rounded_rect",
    "rounded_rectangle": "rounded_rect", "rounded-rect": "rounded_rect",
    "rounded": "rounded_rect", "roundrect": "rounded_rect",
    "racetrack": "racetrack", "stadium": "racetrack", "obround": "racetrack",
    "oval": "racetrack", "race_track": "racetrack",
    "circle": "circle", "circular": "circle", "round": "circle", "disk": "circle",
}
_LEAD_ALIASES = {
    "straight": "straight", "equal": "straight", "rect": "straight", "straight_out": "straight",
    "taper": "taper", "tapered": "taper", "expanding": "taper", "taper_out": "taper",
    "dual": "dual", "double_sided": "dual", "double-sided": "dual",
    "both_sides": "dual", "two_sided": "dual", "two-sided": "dual",
    "none": "none", "open": "none", "no_lead": "none", "no-lead": "none",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _num(value: Any) -> float | None:
    if _is_num(value):
        return float(value)
    return None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _pick(mapping: Any, *keys: str) -> Any:
    if not isinstance(mapping, Mapping):
        return None
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _norm_key(value: Any) -> str:
    return str(value).strip().upper().replace("-", "").replace("_", "").replace(" ", "")


def _side_from_token(token: Any) -> str | None:
    if not isinstance(token, str):
        return None
    t = token.strip()
    low = t.lower()
    if low in _SIDE_ALIASES:
        return _SIDE_ALIASES[low]
    up = _norm_key(t)
    if up in ("P", "S", "A"):
        return up
    if up.startswith("PRI"):
        return "P"
    if up.startswith("SEC"):
        return "S"
    if up.startswith("AUX"):
        return "A"
    if up and up[0] in ("P", "S", "A"):
        return up[0]
    return None


def _as_list_points(points: Sequence[Sequence[float]]) -> list[list[float]]:
    return [[float(p[0]), float(p[1])] for p in points]


def _dedupe_consecutive(points: Iterable[Sequence[float]], tol: float = 1e-12) -> tuple[tuple[float, float], ...]:
    out: list[tuple[float, float]] = []
    for p in points:
        x, y = float(p[0]), float(p[1])
        if not out or math.hypot(x - out[-1][0], y - out[-1][1]) > tol:
            out.append((x, y))
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return tuple(out)


def _poly_bbox(points: Sequence[Sequence[float]]) -> dict[str, float]:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return {"x_min_m": min(xs), "x_max_m": max(xs), "y_min_m": min(ys), "y_max_m": max(ys)}


def _rect_edges(rect: Mapping[str, float]) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    x0, x1, y0, y1 = rect["x_min_m"], rect["x_max_m"], rect["y_min_m"], rect["y_max_m"]
    return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]


def _poly_edges(poly: Sequence[Sequence[float]]) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    pts = [(float(p[0]), float(p[1])) for p in poly]
    n = len(pts)
    return [(pts[i], pts[(i + 1) % n]) for i in range(n)]


def _segment_distance(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> float:
    if segments_intersect(a, b, c, d, tol=1e-15):
        return 0.0
    return min(
        point_to_segment_distance(a, c, d),
        point_to_segment_distance(b, c, d),
        point_to_segment_distance(c, a, b),
        point_to_segment_distance(d, a, b),
    )


def _min_dist_point_poly(pt: tuple[float, float], poly: Sequence[Sequence[float]]) -> float:
    edges = _poly_edges(poly)
    return min(point_to_segment_distance(pt, a, b) for a, b in edges)


def _min_dist_point_rect(pt: tuple[float, float], rect: Mapping[str, float]) -> float:
    if rect["x_min_m"] <= pt[0] <= rect["x_max_m"] and rect["y_min_m"] <= pt[1] <= rect["y_max_m"]:
        return 0.0
    return min(point_to_segment_distance(pt, a, b) for a, b in _rect_edges(rect))


def _min_dist_poly_rect(poly: Sequence[Sequence[float]], rect: Mapping[str, float]) -> float:
    # Inside check for any vertex
    for p in poly:
        if rect["x_min_m"] <= p[0] <= rect["x_max_m"] and rect["y_min_m"] <= p[1] <= rect["y_max_m"]:
            return 0.0
    edges_r = _rect_edges(rect)
    edges_p = _poly_edges(poly)
    best = math.inf
    for a, b in edges_p:
        for c, d in edges_r:
            dist = _segment_distance(a, b, c, d)
            if dist < best:
                best = dist
                if best == 0.0:
                    return 0.0
    return best


def _min_dist_poly_poly(poly_a: Sequence[Sequence[float]], poly_b: Sequence[Sequence[float]]) -> float:
    pa = [(float(p[0]), float(p[1])) for p in poly_a]
    pb = [(float(p[0]), float(p[1])) for p in poly_b]
    # containment probes (first / quarter / middle vertices and edge midpoints of first edge)
    for pts, other in ((pa, pb), (pb, pa)):
        n = len(pts)
        probes = [pts[0], pts[n // 4], pts[n // 2], (pts[3 * n // 4])]
        a0, b0 = pts[0], pts[1 % n]
        probes.append((0.5 * (a0[0] + b0[0]), 0.5 * (a0[1] + b0[1])))
        for p in probes:
            if point_in_polygon(p, other, include_boundary=True, tol=1e-12):
                return 0.0
    edges_a = _poly_edges(pa)
    edges_b = _poly_edges(pb)
    boxes_a = [(min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])) for a, b in edges_a]
    boxes_b = [(min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])) for a, b in edges_b]
    best = math.inf
    for i, (a, b) in enumerate(edges_a):
        ax0, ax1, ay0, ay1 = boxes_a[i]
        for j, (c, d) in enumerate(edges_b):
            bx0, bx1, by0, by1 = boxes_b[j]
            dx = ax0 - bx1 if ax0 > bx1 else (bx0 - ax1 if bx0 > ax1 else 0.0)
            dy = ay0 - by1 if ay0 > by1 else (by0 - ay1 if by0 > ay1 else 0.0)
            if dx * dx + dy * dy >= best * best:
                continue
            dist = _segment_distance(a, b, c, d)
            if dist < best:
                best = dist
                if best <= 1e-15:
                    return 0.0
    return best


def _self_nonadjacent_spacing(poly: Sequence[Sequence[float]]) -> float:
    """Minimum edge-to-edge distance excluding adjacent polygon edges."""
    edges = _poly_edges(poly)
    n = len(edges)
    if n < 4:
        return math.inf
    # bbox cache for quick rejection
    boxes = []
    for a, b in edges:
        boxes.append((min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])))
    best = math.inf
    for i in range(n):
        ai, bi = edges[i]
        bxi = boxes[i]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            bxj = boxes[j]
            # bbox gap lower bound
            dx = max(0.0, bxi[0] - bxj[1], bxj[0] - bxi[1])
            dy = max(0.0, bxi[2] - bxj[3], bxj[2] - bxi[3])
            if dx * dx + dy * dy >= best * best:
                continue
            aj, bj = edges[j]
            d = _segment_distance(ai, bi, aj, bj)
            if d < best:
                best = d
    return best


def _poly_overlap_interior(poly_a: Sequence[Sequence[float]], poly_b: Sequence[Sequence[float]], *, skip_touch: bool = False) -> bool:
    """True if two polygons have a strict interior crossing/containment."""
    pa = [(float(p[0]), float(p[1])) for p in poly_a]
    pb = [(float(p[0]), float(p[1])) for p in poly_b]
    for a, b in _poly_edges(pa):
        for c, d in _poly_edges(pb):
            if skip_touch:
                if segments_cross_properly(a, b, c, d, tol=1e-12):
                    return True
            elif segments_intersect(a, b, c, d, tol=1e-12):
                return True
    # strict interior containment
    for p in pa[:: max(1, len(pa) // 8)]:
        if point_in_polygon(p, pb, include_boundary=False, tol=1e-12):
            return True
    for p in pb[:: max(1, len(pb) // 8)]:
        if point_in_polygon(p, pa, include_boundary=False, tol=1e-12):
            return True
    # edge midpoints catch containment when vertices lie outside
    for poly, other in ((pa, pb), (pb, pa)):
        for a, b in _poly_edges(poly):
            mid = (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
            if point_in_polygon(mid, other, include_boundary=False, tol=1e-12):
                return True
    return False


def _point_in_or_on_poly(pt: tuple[float, float], poly: Sequence[Sequence[float]], tol: float = 1e-9) -> bool:
    pp = [(float(p[0]), float(p[1])) for p in poly]
    if point_in_polygon(pt, pp, include_boundary=True, tol=tol):
        return True
    return _min_dist_point_poly(pt, pp) <= tol


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fmt_mm(value_m: float, digits: int = 3) -> str:
    return f"{value_m * 1e3:.{digits}f}"


# ---------------------------------------------------------------------------
# Rounded / racetrack / circular spiral ribbon generator
# ---------------------------------------------------------------------------


def _rounded_rect_primitives(half_w: float, half_h: float, radius: float, arc_step_deg: float):
    A, B = float(half_w), float(half_h)
    R = max(0.0, min(float(radius), A, B))
    Lx = A - R
    Ly = B - R
    prims: list[tuple[Any, ...]] = []

    def add_line(p0: tuple[float, float], p1: tuple[float, float]) -> None:
        length = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        if length > 1e-15:
            prims.append(("line", p0, p1, length))

    def add_arc(cx: float, cy: float, a0: float, a1: float) -> None:
        length = R * (a1 - a0)
        if length > 1e-15 and R > 0.0:
            prims.append(("arc", (cx, cy), R, a0, a1, length))

    add_line((-(A - R), -B), ((A - R), -B))
    add_arc(A - R, -(B - R), -math.pi / 2.0, 0.0)
    add_line((A, -(B - R)), (A, (B - R)))
    add_arc(A - R, B - R, 0.0, math.pi / 2.0)
    add_line((A - R, B), (-(A - R), B))
    add_arc(-(A - R), B - R, math.pi / 2.0, math.pi)
    add_line((-A, B - R), (-A, -(B - R)))
    add_arc(-(A - R), -(B - R), math.pi, 3.0 * math.pi / 2.0)
    total = sum(pr[-1] for pr in prims)
    return prims, total, R


def _prim_point(prim: tuple[Any, ...], u: float) -> tuple[float, float]:
    if prim[0] == "line":
        p0, p1, length = prim[1], prim[2], prim[3]
        t = max(0.0, min(1.0, u / length))
        return (p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1]))
    _, center, R, a0, a1, length = prim
    ang = a0 + (a1 - a0) * max(0.0, min(1.0, u / length))
    return (center[0] + R * math.cos(ang), center[1] + R * math.sin(ang))


def _walk_primitives(
    prims: Sequence[tuple[Any, ...]],
    s0: float,
    s1: float,
    arc_step_deg: float,
    out: list[tuple[float, float]],
) -> None:
    acc = 0.0
    for prim in prims:
        length = prim[-1]
        p_start, p_end = acc, acc + length
        acc = p_end
        if p_end <= s0 + 1e-15:
            continue
        if p_start >= s1 - 1e-15:
            break
        u0 = max(0.0, s0 - p_start)
        u1 = min(length, s1 - p_start)
        if u1 <= u0 + 1e-15:
            continue
        if prim[0] == "line":
            if not out or math.hypot(*(a - b for a, b in zip(_prim_point(prim, u0), out[-1]))) > 1e-15:
                out.append(_prim_point(prim, u0))
            out.append(_prim_point(prim, u1))
        else:
            _, center, R, a0, a1, plen = prim
            ang0 = a0 + (a1 - a0) * (u0 / plen)
            ang1 = a0 + (a1 - a0) * (u1 / plen)
            step = math.radians(max(1.0, arc_step_deg))
            nseg = max(1, int(math.ceil(abs(ang1 - ang0) / step - 1e-9)))
            for j in range(0, nseg + 1):
                ang = ang0 + (ang1 - ang0) * (j / nseg)
                pt = (center[0] + R * math.cos(ang), center[1] + R * math.sin(ang))
                if not out or math.hypot(pt[0] - out[-1][0], pt[1] - out[-1][1]) > 1e-15:
                    out.append(pt)


def _sample_closed_rounded_rect(a: float, b: float, r: float, arc_step_deg: float) -> tuple[tuple[float, float], ...]:
    prims, total, _ = _rounded_rect_primitives(a, b, r, arc_step_deg)
    pts: list[tuple[float, float]] = []
    _walk_primitives(prims, 0.0, total, arc_step_deg, pts)
    return _dedupe_consecutive(pts)


def _unit_vec(dx: float, dy: float) -> tuple[float, float]:
    length = math.hypot(dx, dy)
    if length <= 0.0:
        raise ValueError("zero-length path segment in spiral centerline")
    return dx / length, dy / length


def _offset_polyline_ribbon(points: Sequence[tuple[float, float]], half: float) -> tuple[tuple[float, float], ...]:
    pts = list(points)
    if len(pts) < 2:
        raise ValueError("centerline needs at least two points")
    dirs = [_unit_vec(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1)]
    left: list[tuple[float, float]] = []
    right: list[tuple[float, float]] = []

    def normal(d: tuple[float, float]) -> tuple[float, float]:
        return (-d[1], d[0])

    n0 = normal(dirs[0])
    left.append((pts[0][0] + half * n0[0], pts[0][1] + half * n0[1]))
    right.append((pts[0][0] - half * n0[0], pts[0][1] - half * n0[1]))
    for i in range(1, len(pts) - 1):
        u = dirs[i - 1]
        v = dirs[i]
        denom = 1.0 + u[0] * v[0] + u[1] * v[1]
        if denom <= 1e-9:
            raise ValueError("spiral centerline folds back 180 degrees")
        nu = normal(u)
        nv = normal(v)
        mx = (nu[0] + nv[0]) / denom
        my = (nu[1] + nv[1]) / denom
        left.append((pts[i][0] + half * mx, pts[i][1] + half * my))
        right.append((pts[i][0] - half * mx, pts[i][1] - half * my))
    nl = normal(dirs[-1])
    left.append((pts[-1][0] + half * nl[0], pts[-1][1] + half * nl[1]))
    right.append((pts[-1][0] - half * nl[0], pts[-1][1] - half * nl[1]))
    poly = left + list(reversed(right))
    if shoelace_area(poly) < 0.0:
        poly.reverse()
    return tuple(poly)


def _generate_rounded_spiral(
    *,
    turns: int,
    track_width_m: float,
    spacing_m: float,
    a_in: float,
    b_in: float,
    r_in: float,
    origin_x_m: float = 0.0,
    arc_step_deg: float = _ARC_STEP_DEG,
) -> dict[str, Any]:
    """Generate one open continuous spiral ribbon around a rounded-rect window.

    ``a_in``/``b_in`` are the half extents of the copper-free inner window and
    ``r_in`` its corner radius (circle: ``a_in == b_in == r_in``; racetrack:
    ``b_in == r_in`` with straight half length ``a_in - r_in``).
    """
    w = float(track_width_m)
    s = float(spacing_m)
    p = w + s
    half = 0.5 * w
    if turns < 1:
        raise ValueError("turns must be >= 1")
    if w <= 0.0 or s <= 0.0:
        raise ValueError("track_width_m and spacing_m must be positive")
    if a_in <= 0.0 or b_in <= 0.0:
        raise ValueError("inner window half extents must be positive")
    if r_in < 0.0 or r_in > min(a_in, b_in) + 1e-15:
        raise ValueError("inner window corner radius is out of range")

    def _point_at_arc_length(prims: Sequence[tuple[Any, ...]], arc_len: float) -> tuple[float, float]:
        acc = 0.0
        for prim in prims:
            length = prim[-1]
            if arc_len <= acc + length + 1e-15:
                return _prim_point(prim, max(0.0, min(length, arc_len - acc)))
            acc += length
        return _prim_point(prims[-1], prims[-1][-1])

    ring_data: list[dict[str, Any]] = []
    for k in range(turns):
        off = half + k * p
        A = a_in + off
        B = b_in + off
        raw_r = r_in + off
        R = min(raw_r, A, B)
        prims, total, R = _rounded_rect_primitives(A, B, R, arc_step_deg)
        if p >= total - 1e-12:
            raise ValueError(
                "inner window perimeter is too small for the turn opening / pitch "
                f"(pitch={p:.6g} m, perimeter={total:.6g} m)"
            )
        start_pt = _point_at_arc_length(prims, p)
        path: list[tuple[float, float]] = [start_pt]
        _walk_primitives(prims, p, total, arc_step_deg, path)
        path = list(_dedupe_consecutive(path))
        poly = _dedupe_consecutive(_offset_polyline_ribbon(path, half))
        if len(poly) < 3:
            raise ValueError("generated rounded spiral ring polygon is degenerate")
        if not polygon_is_simple(poly, tol=1e-12):
            raise ValueError(
                f"generated rounded spiral ring {k} polygon self-intersects "
                "(reduce track width, turns or increase window size)"
            )
        area = shoelace_area(poly)
        if area <= 0.0:
            raise ValueError("generated rounded spiral ring polygon has non-positive area")
        ring_len = sum(
            math.hypot(path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1])
            for i in range(len(path) - 1)
        )
        ring_data.append(
            {
                "index": k,
                "polygon": poly,
                "path": path,
                "start": path[0],
                "end": path[-1],
                "length_m": ring_len,
                "area_m2": area,
                "half_extents": (A, B, R),
            }
        )

    # A C-shaped ring per turn keeps the inter-turn copper gap exact (s) and every
    # polygon simple.  Consecutive rings are joined by a short straight bridge
    # polygon that overlaps the end of ring k and the start of ring k+1 (same net).
    bridge_data: list[dict[str, Any]] = []
    for k in range(turns - 1):
        pa = ring_data[k]["end"]
        pb = ring_data[k + 1]["start"]
        dx, dy = pb[0] - pa[0], pb[1] - pa[1]
        seg_len = math.hypot(dx, dy)
        if seg_len <= 1e-12:
            raise ValueError("degenerate turn-to-turn bridge between rings")
        ux, uy = dx / seg_len, dy / seg_len
        nx, ny = -uy, ux
        bw = min(w, 0.5 * p)
        hb = 0.5 * bw
        ov = 0.15 * w
        ax_, ay_ = pa[0] - ux * ov, pa[1] - uy * ov
        bx_, by_ = pb[0] + ux * ov, pb[1] + uy * ov
        poly_b = [
            (ax_ + nx * hb, ay_ + ny * hb),
            (bx_ + nx * hb, by_ + ny * hb),
            (bx_ - nx * hb, by_ - ny * hb),
            (ax_ - nx * hb, ay_ - ny * hb),
        ]
        if shoelace_area(poly_b) < 0.0:
            poly_b.reverse()
        poly_b_t = _dedupe_consecutive(poly_b)
        if len(poly_b_t) < 3 or shoelace_area(poly_b_t) <= 0.0 or not polygon_is_simple(poly_b_t, tol=1e-12):
            raise ValueError(f"generated turn-to-turn bridge {k} is degenerate or self-intersecting")
        bridge_data.append(
            {
                "index": k,
                "connects": [k, k + 1],
                "polygon": poly_b_t,
                "area_m2": shoelace_area(poly_b_t),
                "width_m": bw,
                "overlap_m": ov,
                "centerline_start": pa,
                "centerline_end": pb,
                "length_m": seg_len,
            }
        )

    # translate to post centre
    def _tx(pts: Sequence[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
        if not origin_x_m:
            return tuple(pts)
        return tuple((x + origin_x_m, y) for x, y in pts)

    polygons: list[tuple[tuple[float, float], ...]] = []
    polygon_meta: list[dict[str, Any]] = []
    full_path: list[tuple[float, float]] = []
    total_area = 0.0
    total_length = 0.0
    for rd in ring_data:
        tp = _tx(rd["polygon"])
        polygons.append(tp)
        polygon_meta.append(
            {
                "kind": "winding_ring",
                "ring_index": rd["index"],
                "turn_index": rd["index"] + 1,
                "area_m2": rd["area_m2"],
                "length_m": rd["length_m"],
                "start_m": (rd["start"][0] + origin_x_m, rd["start"][1]),
                "end_m": (rd["end"][0] + origin_x_m, rd["end"][1]),
            }
        )
        total_area += rd["area_m2"]
        total_length += rd["length_m"]
        full_path.extend(_tx(rd["path"]))
    for bd in bridge_data:
        tp = _tx(bd["polygon"])
        polygons.append(tp)
        polygon_meta.append(
            {
                "kind": "winding_bridge",
                "bridge_index": bd["index"],
                "connects": bd["connects"],
                "area_m2": bd["area_m2"],
                "length_m": bd["length_m"],
                "width_m": bd["width_m"],
                "overlap_m": bd["overlap_m"],
                "centerline_start_m": (bd["centerline_start"][0] + origin_x_m, bd["centerline_start"][1]),
                "centerline_end_m": (bd["centerline_end"][0] + origin_x_m, bd["centerline_end"][1]),
            }
        )
        total_area += bd["area_m2"]
        total_length += bd["length_m"]

    inner = _sample_closed_rounded_rect(a_in, b_in, r_in, arc_step_deg)
    inner = _tx(inner)
    inner_start = polygon_meta[0]["start_m"]
    inner_end = polygon_meta[-1]["end_m"] if turns == 1 else polygon_meta[turns - 1]["end_m"]
    last_half = ring_data[-1]["half_extents"]
    return {
        "polygons": polygons,
        "polygon_meta": polygon_meta,
        "rings": [
            {
                "ring_index": rd["index"],
                "start_m": [polygon_meta[rd["index"]]["start_m"][0], polygon_meta[rd["index"]]["start_m"][1]],
                "end_m": [polygon_meta[rd["index"]]["end_m"][0], polygon_meta[rd["index"]]["end_m"][1]],
                "length_m": rd["length_m"],
                "area_m2": rd["area_m2"],
            }
            for rd in ring_data
        ],
        "ring_polygon_count": turns,
        "bridge_polygon_count": len(bridge_data),
        "centerline": tuple(full_path),
        "terminals": (inner_start, inner_end),
        "inner_window": inner,
        "length_m": total_length,
        "area_m2": total_area,
        "a_in_m": a_in,
        "b_in_m": b_in,
        "r_in_m": r_in,
        "a_out_m": last_half[0] + half,
        "b_out_m": last_half[1] + half,
    }


# ---------------------------------------------------------------------------
# Input resolution
# ---------------------------------------------------------------------------


class _IssueLog:
    """Collects input/geometric errors keyed by check id (insertion ordered)."""

    def __init__(self) -> None:
        self._items: dict[str, dict[str, Any]] = {}

    def fail(self, check_id: str, name: str, code: str, detail: str) -> None:
        entry = self._items.setdefault(
            check_id, {"id": check_id, "name": name, "codes": [], "details": []}
        )
        if code not in entry["codes"]:
            entry["codes"].append(code)
        if detail not in entry["details"]:
            entry["details"].append(detail)

    def any(self) -> bool:
        return bool(self._items)

    def checks(self) -> list[dict[str, Any]]:
        out = []
        for entry in self._items.values():
            out.append(
                {
                    "id": entry["id"],
                    "name": entry["name"],
                    "status": "FAIL",
                    "codes": sorted(entry["codes"]),
                    "detail": "; ".join(entry["details"]),
                }
            )
        return out

    def all_details(self) -> list[str]:
        out: list[str] = []
        for entry in self._items.values():
            out.extend(entry["details"])
        return out


def _merge_geometry_sources(project: Mapping[str, Any], options: Mapping[str, Any]) -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    for source in (project.get("geometry"), project.get("pcb_geometry"), options.get("geometry")):
        if isinstance(source, Mapping):
            cfg.update(source)
    # selected top-level option keys override geometry sub-dict
    passthrough = (
        "shape", "winding_shape", "lead_style", "spacing_m", "turn_spacing_m",
        "copper_spacing_m", "dielectric_thickness_m", "layer_spacing_m",
        "post_clearance_m", "inner_clearance_m", "edge_clearance_m",
        "lead_protrusion_m", "lead_space_m", "lead_width_m", "port_width_m",
        "track_width_m", "copper_width_m", "corner_radius_m", "board_margin_m",
        "terminal_tab_m", "min_copper_spacing_m", "min_copper_width_m",
        "via_to_copper_clearance_m", "via_to_core_clearance_m",
        "min_board_edge_clearance_m", "clamp_track_width", "post_count",
        "posts", "post_pitch_m", "post_aspect_ratio", "frame_m", "leg_m",
        "post_width_m", "post_w_m", "post_height_m", "post_h_m",
        "core_width_m", "core_w_m", "core_depth_m", "core_d_m",
        "window_width_m", "win_w_m", "straight_length_m", "racetrack_straight_m",
        "project_id",
    )
    for key in passthrough:
        if key in options and options[key] is not None:
            cfg[key] = options[key]
    return cfg


def _resolve_shape(geom: Mapping[str, Any], issues: _IssueLog, assumptions: list[str]) -> str:
    raw = _pick(geom, "shape", "winding_shape")
    if raw is None:
        assumptions.append("winding shape not specified; assumed 'rect' (rectangular spiral)")
        return "rect"
    key = str(raw).strip().lower().replace(" ", "_")
    key = _SHAPE_ALIASES.get(key, _SHAPE_ALIASES.get(key.replace("-", "_"), None))
    if key is None:
        issues.fail(
            "shape_valid",
            "winding_shape_valid",
            "INVALID_SHAPE",
            f"unsupported winding shape {raw!r}; expected rect/rounded_rect/racetrack/circle",
        )
        return "rect"
    return key


def _resolve_lead_style(geom: Mapping[str, Any], project: Mapping[str, Any], issues: _IssueLog, assumptions: list[str]) -> str:
    raw = _pick(geom, "lead_style")
    if raw is None:
        term = project.get("terminations")
        if isinstance(term, Mapping) and term.get("lead_style") is not None:
            raw = term.get("lead_style")
    if raw is None:
        assumptions.append("lead_style not specified; assumed 'straight' rectangular lead-outs")
        return "straight"
    key = str(raw).strip().lower().replace(" ", "_")
    key = _LEAD_ALIASES.get(key, _LEAD_ALIASES.get(key.replace("-", "_"), None))
    if key is None:
        issues.fail(
            "lead_style_valid",
            "lead_style_valid",
            "INVALID_LEAD_STYLE",
            f"unsupported lead_style {raw!r}; expected straight/taper/dual/none",
        )
        return "straight"
    return key


def _resolve_winding(
    project: Mapping[str, Any],
    options: Mapping[str, Any],
    geom: Mapping[str, Any],
    issues: _IssueLog,
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    wsrc: dict[str, Any] = {}
    if isinstance(project.get("winding"), Mapping):
        wsrc.update(project["winding"])
    if isinstance(options.get("winding"), Mapping):
        wsrc.update(options["winding"])

    # --- layer sequence and count ---
    seq_raw = _pick(wsrc, "sequence", "layer_sequence")
    if seq_raw is None:
        seq_raw = _pick(geom, "sequence", "layer_sequence")
    seq_tokens: list[str] | None = None
    if isinstance(seq_raw, str):
        text = seq_raw.strip()
        tokens = [ch for ch in text if ch.isalpha()]
        seq_tokens = [t.upper() for t in tokens]
    elif isinstance(seq_raw, (list, tuple)):
        parsed: list[str] = []
        ok = True
        for item in seq_raw:
            code = _side_from_token(item)
            if code is None:
                ok = False
                break
            parsed.append(code)
        if ok:
            seq_tokens = parsed
        else:
            issues.fail(
                "layer_stack_valid",
                "layer_stack_valid",
                "INVALID_LAYER_TOKEN",
                f"invalid layer token in sequence {seq_raw!r}",
            )
            seq_tokens = None
    elif seq_raw is not None:
        issues.fail(
            "layer_stack_valid",
            "layer_stack_valid",
            "INVALID_SEQUENCE",
            f"sequence must be a string like 'SPPS' or a list of side tokens, got {seq_raw!r}",
        )

    layers_raw = _pick(wsrc, "layers", "layer_count", "n_layers")
    if layers_raw is None:
        layers_raw = _pick(geom, "layers", "layer_count")
    layer_count: int | None = None
    if layers_raw is None:
        if seq_tokens is not None:
            layer_count = len(seq_tokens)
        else:
            layer_count = _DEFAULT_LAYERS
            assumptions.append(f"winding layers not specified; assumed {_DEFAULT_LAYERS} layers with '{_DEFAULT_SEQUENCE}' sequence")
    else:
        if not _is_int(layers_raw) or layers_raw < 1:
            issues.fail(
                "layer_stack_valid",
                "layer_stack_valid",
                "INVALID_LAYER_COUNT",
                f"winding layers must be a positive integer, got {layers_raw!r}",
            )
            layer_count = None
        else:
            layer_count = int(layers_raw)

    if seq_tokens is None and layer_count is not None:
        if layer_count == 4:
            seq_tokens = list("SPPS")
        elif layer_count == 1:
            seq_tokens = ["P"]
        else:
            seq_tokens = ["S"] + ["P"] * max(0, layer_count - 2) + ["S"]
        assumptions.append(f"winding sequence not specified; assumed '{''.join(seq_tokens)}' for {layer_count} layers")

    if seq_tokens is not None:
        bad = [t for t in seq_tokens if t not in ("P", "S", "A")]
        if bad:
            issues.fail(
                "layer_stack_valid",
                "layer_stack_valid",
                "INVALID_LAYER_TOKEN",
                f"unsupported side token(s) {bad!r}; use P (primary), S (secondary) or A (auxiliary)",
            )
            seq_tokens = [t if t in ("P", "S", "A") else "P" for t in seq_tokens]
        if layer_count is not None and len(seq_tokens) != layer_count:
            issues.fail(
                "layer_stack_valid",
                "layer_stack_valid",
                "SEQUENCE_LAYER_MISMATCH",
                f"sequence '{''.join(seq_tokens)}' has {len(seq_tokens)} layers but layers={layer_count}",
            )

    if layer_count is None or seq_tokens is None or issues.any() and any(
        c["id"] == "layer_stack_valid" for c in issues.checks()
    ):
        # cannot reliably build layer list; provide placeholder for downstream parsing
        layer_count = max(1, layer_count or 1) if isinstance(layer_count, int) and layer_count >= 1 else 1
        seq_tokens = seq_tokens or ["P"] * layer_count

    # names: S1, P1, P2, S2 per side occurrence
    counts = {"P": 0, "S": 0, "A": 0}
    layer_names: list[str] = []
    for tok in seq_tokens:
        counts[tok] += 1
        layer_names.append(f"{tok}{counts[tok]}")
    n = len(layer_names) if layer_count is None else min(len(layer_names), layer_count) if False else len(layer_names)

    # --- turns per layer ---
    turns_raw = _pick(wsrc, "turns_per_layer", "turns")
    turns_map: dict[str, Any] = {}
    if isinstance(turns_raw, Mapping):
        for k, v in turns_raw.items():
            turns_map[_norm_key(k)] = v
    elif isinstance(turns_raw, (list, tuple)):
        for i, v in enumerate(turns_raw):
            turns_map[_norm_key(layer_names[i]) if i < len(layer_names) else f"L{i + 1}"] = v
            turns_map[_norm_key(f"L{i + 1}")] = v
    elif turns_raw is not None:
        issues.fail(
            "turns_valid",
            "turns_valid",
            "INVALID_TURNS",
            f"turns_per_layer must be a mapping or list, got {turns_raw!r}",
        )
    total_turns: dict[str, Any] = {}
    if isinstance(project.get("winding"), Mapping):
        total_turns["P"] = project["winding"].get("primary_turns_total")
        total_turns["S"] = project["winding"].get("secondary_turns_total")
        total_turns["A"] = project["winding"].get("auxiliary_turns_total")
    # side-level turns (e.g. winding.windings.P.turns_per_layer or primary_turns_per_layer)
    side_turns: dict[str, Any] = {}
    windings_decl = wsrc.get("windings")
    if isinstance(windings_decl, Mapping):
        for skey, entry in windings_decl.items():
            code = _side_from_token(skey)
            if code is None:
                continue
            if isinstance(entry, Mapping):
                tv = _pick(entry, "turns_per_layer", "turns")
                if tv is not None:
                    side_turns[code] = tv
            elif _is_num(entry):
                side_turns[code] = entry
    for code, key in (("P", "primary_turns_per_layer"), ("S", "secondary_turns_per_layer"), ("A", "auxiliary_turns_per_layer")):
        tv = _pick(wsrc, key)
        if tv is not None:
            side_turns[code] = tv

    default_turns = _pick(geom, "turns_per_layer_default", "turns_default")
    turns: dict[str, int] = {}
    turns_assumed = False
    for name in layer_names:
        val = turns_map.get(_norm_key(name))
        if val is None:
            # try by physical layer index L1..Ln
            idx = layer_names.index(name) + 1
            val = turns_map.get(_norm_key(f"L{idx}"))
        if val is None:
            side = name[0]
            tv = side_turns.get(side)
            if isinstance(tv, Mapping):
                val = tv.get(_norm_key(name), tv.get(name))
            elif tv is not None:
                val = tv
        if val is None:
            side = name[0]
            tot = total_turns.get(side)
            side_layers = [ln for ln in layer_names if ln.startswith(side)]
            if tot is not None and _is_int(tot) and tot > 0 and side == "P" and tot % len(side_layers) == 0:
                val = tot // len(side_layers)
                assumptions.append(
                    f"turns for layer {name} not given; derived {val} from primary_turns_total={tot} split over {len(side_layers)} primary layers"
                )
            else:
                val = default_turns if default_turns is not None else 1
                turns_assumed = True
        if not _is_int(val) or val < 1:
            if _is_num(val) and float(val).is_integer() and int(val) >= 1:
                val = int(val)
            else:
                issues.fail(
                    "turns_valid",
                    "turns_valid",
                    "INVALID_TURNS",
                    f"layer {name}: turns must be a positive integer, got {val!r}",
                )
                val = 1
        turns[name] = int(val)
    if turns_assumed:
        assumptions.append("one or more layers lacked explicit turns; assumed 1 turn per unspecified layer")

    # --- copper thickness ---
    thick_raw = _pick(wsrc, "copper_thickness_m", "foil_thickness_m")
    if thick_raw is None:
        thick_raw = _pick(geom, "copper_thickness_m", "foil_thickness_m")
    thick_map: dict[str, Any] = {}
    thick_global: Any = _DEFAULT_COPPER_T
    thick_assumed = False
    if isinstance(thick_raw, Mapping):
        for k, v in thick_raw.items():
            thick_map[_norm_key(k)] = v
    elif thick_raw is not None:
        thick_global = thick_raw
    else:
        thick_assumed = True
    thickness: dict[str, float] = {}
    for name in layer_names:
        val = thick_map.get(_norm_key(name), thick_global)
        v = _num(val)
        if v is None or v <= 0.0:
            issues.fail(
                "copper_thickness_positive",
                "copper_thickness_positive",
                "NON_POSITIVE_COPPER_THICKNESS",
                f"layer {name}: copper thickness must be a positive finite number, got {val!r}",
            )
            v = _DEFAULT_COPPER_T
        thickness[name] = float(v)
    if thick_assumed:
        assumptions.append(f"copper thickness not specified; assumed {_DEFAULT_COPPER_T * 1e6:.0f} um per layer")

    # --- desired copper track width ---
    width_raw = _pick(geom, "track_width_m", "copper_width_m")
    if width_raw is None:
        width_raw = _pick(wsrc, "copper_width_m", "track_width_m", "foil_width_m")
    width_map: dict[str, Any] = {}
    width_global: Any = _DEFAULT_COPPER_W
    width_assumed = False
    if isinstance(width_raw, Mapping):
        for k, v in width_raw.items():
            width_map[_norm_key(k)] = v
    elif width_raw is not None:
        width_global = width_raw
    else:
        width_assumed = True
    desired_width: dict[str, float] = {}
    for name in layer_names:
        val = width_map.get(_norm_key(name), width_global)
        v = _num(val)
        if v is None or v <= 0.0:
            issues.fail(
                "copper_width_positive",
                "copper_width_positive",
                "NON_POSITIVE_COPPER_WIDTH",
                f"layer {name}: copper width must be a positive finite number, got {val!r}",
            )
            v = _DEFAULT_COPPER_W
        desired_width[name] = float(v)
    if width_assumed:
        assumptions.append(f"copper track width not specified; assumed {_DEFAULT_COPPER_W * 1e3:.2f} mm")

    # --- spacing / dielectric / clearances ---
    def _geom_len(keys: tuple[str, ...], default: float, *, allow_zero: bool = False, label: str, check_id: str, code: str) -> float:
        raw = _pick(geom, *keys)
        if raw is None:
            src = _pick(wsrc, *keys)
            raw = src
        if raw is None:
            assumptions.append(f"{label} not specified; assumed {default * 1e3:.3g} mm")
            return float(default)
        v = _num(raw)
        if v is None or (v < 0.0 if allow_zero else v <= 0.0):
            issue_name = f"{label}_valid"
            issues.fail(
                check_id,
                issue_name,
                code,
                f"{label} must be a {'non-negative' if allow_zero else 'positive'} finite number, got {raw!r}",
            )
            return float(default)
        return float(v)

    spacing = _geom_len(
        ("spacing_m", "turn_spacing_m", "copper_spacing_m"),
        _DEFAULT_SPACING,
        label="turn spacing",
        check_id="copper_spacing_positive",
        code="NON_POSITIVE_TURN_SPACING",
    )
    dielectric = _geom_len(
        ("dielectric_thickness_m", "layer_spacing_m", "interlayer_dielectric_m", "insulation_to_next_m"),
        _DEFAULT_DIELECTRIC,
        label="interlayer dielectric thickness",
        check_id="dielectric_positive",
        code="NON_POSITIVE_DIELECTRIC",
    )
    inner_clearance = _geom_len(
        ("post_clearance_m", "inner_clearance_m", "inner_window_clearance_m"),
        _DEFAULT_INNER_CLEARANCE,
        allow_zero=True,
        label="post/inner copper clearance",
        check_id="edge_clearance_valid",
        code="NEGATIVE_INNER_CLEARANCE",
    )
    edge_clearance = _geom_len(
        ("edge_clearance_m", "core_clearance_m", "outer_clearance_m"),
        _DEFAULT_EDGE_CLEARANCE,
        allow_zero=True,
        label="copper edge clearance",
        check_id="edge_clearance_valid",
        code="NEGATIVE_EDGE_CLEARANCE",
    )
    lead_protrusion = _geom_len(
        ("lead_protrusion_m", "lead_space_m"),
        _DEFAULT_LEAD_PROTRUSION,
        allow_zero=True,
        label="lead-out protrusion",
        check_id="lead_valid",
        code="NEGATIVE_LEAD_PROTRUSION",
    )
    lead_width_opt = _pick(geom, "lead_width_m")
    lead_width_global: float | None = None
    if lead_width_opt is not None:
        v = _num(lead_width_opt)
        if v is None or v <= 0.0:
            issues.fail(
                "copper_width_positive",
                "copper_width_positive",
                "NON_POSITIVE_LEAD_WIDTH",
                f"lead_width_m must be positive, got {lead_width_opt!r}",
            )
        else:
            lead_width_global = float(v)
    port_width_opt = _pick(geom, "port_width_m")
    port_width_global: float | None = None
    if port_width_opt is not None:
        v = _num(port_width_opt)
        if v is None or v <= 0.0:
            issues.fail(
                "copper_width_positive",
                "copper_width_positive",
                "NON_POSITIVE_PORT_WIDTH",
                f"port_width_m must be positive, got {port_width_opt!r}",
            )
        else:
            port_width_global = float(v)
    min_spacing = _geom_len(
        ("min_copper_spacing_m",),
        _DEFAULT_MIN_SPACING,
        allow_zero=True,
        label="minimum copper spacing rule",
        check_id="copper_spacing_positive",
        code="NEGATIVE_MIN_SPACING",
    )
    min_width = _geom_len(
        ("min_copper_width_m",),
        _DEFAULT_MIN_WIDTH,
        allow_zero=True,
        label="minimum copper width rule",
        check_id="copper_width_positive",
        code="NEGATIVE_MIN_WIDTH",
    )

    # --- polarity / current direction ---
    def _sign_map(raw: Any, default: int) -> dict[str, int]:
        out: dict[str, int] = {}
        src = raw if isinstance(raw, Mapping) else {}
        for k, v in src.items():
            val = _num(v)
            if val is not None and val != 0.0:
                out[_norm_key(k)] = 1 if val > 0 else -1
        return {name: out.get(_norm_key(name), default) for name in layer_names}

    current_dir = _sign_map(wsrc.get("current_direction"), 1)
    dot_pol = _sign_map(wsrc.get("dot_polarity"), 1)

    shape = _resolve_shape(geom, issues, assumptions)
    lead_style = _resolve_lead_style(geom, project, issues, assumptions)

    return {
        "layers": layer_names,
        "sequence": "".join(tok[0] for tok in layer_names),
        "side_codes": [name[0] for name in layer_names],
        "sides": [_SIDE_CODE_TO_NAME[name[0]] for name in layer_names],
        "turns": turns,
        "thickness": thickness,
        "desired_width": desired_width,
        "current_direction": current_dir,
        "dot_polarity": dot_pol,
        "spacing_m": spacing,
        "dielectric_m": dielectric,
        "inner_clearance_m": inner_clearance,
        "edge_clearance_m": edge_clearance,
        "lead_protrusion_m": lead_protrusion,
        "lead_width_m": lead_width_global,
        "port_width_m": port_width_global,
        "min_copper_spacing_m": min_spacing,
        "min_copper_width_m": min_width,
        "shape": shape,
        "lead_style": lead_style,
    }


def _resolve_core(
    project: Mapping[str, Any],
    geom: Mapping[str, Any],
    issues: _IssueLog,
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    csrc = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    cfg: dict[str, Any] = {}
    for key, default in (
        ("ae_m2", _DEFAULT_AE), ("aw_m2", _DEFAULT_AW), ("le_m", _DEFAULT_LE),
        ("ve_m3", None), ("gap_m", _DEFAULT_GAP),
    ):
        raw = csrc.get(key)
        if raw is None:
            if key == "ve_m3":
                cfg[key] = None
            else:
                assumptions.append(f"core.{key} missing; assumed teaching value {default!r} (TEACHING_EXAMPLE_ASSUMPTION)")
                cfg[key] = default
        else:
            v = _num(raw)
            if v is None or (v < 0.0 if key == "gap_m" else v <= 0.0):
                issues.fail(
                    "core_input_valid",
                    "core_geometry_valid",
                    "INVALID_CORE_PARAMETER",
                    f"core.{key} must be a {'non-negative' if key == 'gap_m' else 'positive'} finite number, got {raw!r}",
                )
                cfg[key] = default if default is not None else 1.0
            else:
                cfg[key] = float(v)
    if cfg["ve_m3"] is None:
        cfg["ve_m3"] = cfg["ae_m2"] * cfg["le_m"]
        assumptions.append(
            f"core.ve_m3 missing; derived as Ae*le = {cfg['ve_m3']:.6g} m^3 (teaching assumption)"
        )

    # explicit dimension overrides (all optional)
    dims: dict[str, float | None] = {}

    def opt_dim(keys: tuple[str, ...]) -> float | None:
        raw = _pick(geom, *keys)
        if raw is None:
            raw = _pick(csrc, *keys)
        if raw is None:
            return None
        v = _num(raw)
        if v is None or v <= 0.0:
            issues.fail(
                "core_input_valid",
                "core_geometry_valid",
                "INVALID_CORE_DIMENSION",
                f"{keys[0]} must be a positive finite number, got {raw!r}",
            )
            return None
        return float(v)

    dims["post_w"] = opt_dim(("post_width_m", "post_w_m"))
    dims["post_h"] = opt_dim(("post_height_m", "post_h_m"))
    dims["core_w"] = opt_dim(("core_width_m", "core_w_m"))
    dims["core_d"] = opt_dim(("core_depth_m", "core_d_m"))
    dims["win_w"] = opt_dim(("window_width_m", "win_w_m"))
    dims["frame_m"] = opt_dim(("frame_m", "leg_m", "frame_thickness_m"))
    dims["post_pitch"] = opt_dim(("post_pitch_m",))
    aspect_raw = _pick(geom, "post_aspect_ratio")
    if aspect_raw is None:
        aspect_raw = _pick(csrc, "post_aspect_ratio")
    aspect = _DEFAULT_POST_ASPECT
    if aspect_raw is not None:
        v = _num(aspect_raw)
        if v is None or v <= 0.0:
            issues.fail(
                "core_input_valid",
                "core_geometry_valid",
                "INVALID_POST_ASPECT",
                f"post_aspect_ratio must be positive, got {aspect_raw!r}",
            )
        else:
            aspect = float(v)

    # multi-post specification
    posts_raw = _pick(geom, "posts")
    post_count_raw = _pick(geom, "post_count")
    post_count = 1
    explicit_centers: list[float] | None = None
    if posts_raw is not None:
        if not isinstance(posts_raw, (list, tuple)) or len(posts_raw) == 0:
            issues.fail(
                "core_input_valid",
                "core_geometry_valid",
                "INVALID_POSTS",
                "geometry.posts must be a non-empty list",
            )
        else:
            post_count = len(posts_raw)
            centers: list[float] = []
            ok = True
            for idx, item in enumerate(posts_raw):
                if isinstance(item, Mapping):
                    cx = _pick(item, "center_x_m", "x_m", "cx_m")
                    if cx is None:
                        ok = False
                        break
                    v = _num(cx)
                    if v is None:
                        ok = False
                        break
                    centers.append(float(v))
                elif _is_num(item):
                    centers.append(float(item))
                else:
                    ok = False
                    break
            if ok:
                explicit_centers = centers
    elif post_count_raw is not None:
        if not _is_int(post_count_raw) or post_count_raw < 1:
            issues.fail(
                "core_input_valid",
                "core_geometry_valid",
                "INVALID_POST_COUNT",
                f"post_count must be a positive integer, got {post_count_raw!r}",
            )
        else:
            post_count = int(post_count_raw)

    shape = str(csrc.get("shape", "E") or "E")
    gap = cfg["gap_m"]
    data_status = str(csrc.get("data_status") or "TEACHING_EXAMPLE_ASSUMPTION")
    source = str(csrc.get("source") or "parametric teaching example (derived from Ae/Aw/le); not a vendor datasheet")
    if csrc.get("ae_m2") is None or csrc.get("aw_m2") is None or csrc.get("le_m") is None:
        warnings.append(
            "core geometry missing explicit dimensions/energy parameters; parametric teaching E-core assumption used"
        )
    return {
        "ae_m2": cfg["ae_m2"],
        "aw_m2": cfg["aw_m2"],
        "le_m": cfg["le_m"],
        "ve_m3": cfg["ve_m3"],
        "gap_m": gap,
        "dims": dims,
        "aspect": aspect,
        "post_count": post_count,
        "explicit_centers": explicit_centers,
        "shape": shape,
        "data_status": data_status,
        "source": source,
        "core_id": csrc.get("core_id"),
        "material": csrc.get("material"),
    }


def _resolve_vias(
    project: Mapping[str, Any],
    options: Mapping[str, Any],
    geom: Mapping[str, Any],
    issues: _IssueLog,
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    vsrc: dict[str, Any] = {}
    if isinstance(project.get("vias"), Mapping):
        vsrc.update(project["vias"])
    if isinstance(options.get("vias"), Mapping):
        vsrc.update(options["vias"])
    if isinstance(project.get("vias"), list):
        vsrc["positions_m"] = project["vias"]
    if isinstance(options.get("vias"), list):
        vsrc["positions_m"] = options["vias"]

    positions_raw = _pick(vsrc, "positions_m", "positions")
    positions: list[tuple[float, float]] | None = None
    if positions_raw is not None:
        if not isinstance(positions_raw, (list, tuple)) or len(positions_raw) == 0:
            issues.fail(
                "via_config_valid",
                "via_config_valid",
                "INVALID_VIA_POSITIONS",
                "vias.positions_m must be a non-empty list of [x_m, y_m] pairs",
            )
        else:
            parsed: list[tuple[float, float]] = []
            ok = True
            for item in positions_raw:
                if isinstance(item, Mapping):
                    x, y = _pick(item, "x_m", "x"), _pick(item, "y_m", "y")
                elif isinstance(item, (list, tuple)) and len(item) == 2:
                    x, y = item[0], item[1]
                else:
                    ok = False
                    break
                xv, yv = _num(x), _num(y)
                if xv is None or yv is None:
                    ok = False
                    break
                parsed.append((float(xv), float(yv)))
            if not ok:
                issues.fail(
                    "via_config_valid",
                    "via_config_valid",
                    "INVALID_VIA_POSITIONS",
                    f"vias.positions_m contains non-finite/invalid entries: {positions_raw!r}",
                )
            else:
                positions = parsed

    configured = bool(vsrc)
    count_assumed = False
    if positions is not None:
        count_raw = _pick(vsrc, "count", "n_vias")
        if count_raw is not None and count_raw != len(positions):
            warnings.append(
                f"vias.count={count_raw!r} differs from explicit positions_m length {len(positions)}; explicit positions used"
            )
        count = len(positions)
    else:
        count_raw = _pick(vsrc, "count", "n_vias")
        if count_raw is None:
            count = 0 if vsrc.get("enabled") is False else _DEFAULT_VIA_COUNT
            count_assumed = True
        else:
            if not _is_int(count_raw) or count_raw < 0:
                issues.fail(
                    "via_config_valid",
                    "via_config_valid",
                    "INVALID_VIA_COUNT",
                    f"vias.count must be a non-negative integer, got {count_raw!r}",
                )
                count = 0
            else:
                count = int(count_raw)

    def vnum(keys: tuple[str, ...], default: float, *, positive: bool = True, allow_zero: bool = False) -> float:
        raw = _pick(vsrc, *keys)
        if raw is None:
            return float(default)
        v = _num(raw)
        if v is None or (v < 0.0 if allow_zero else (v <= 0.0 if positive else False)):
            issues.fail(
                "via_config_valid",
                "via_config_valid",
                "INVALID_VIA_PARAMETER",
                f"{keys[0]} must be a finite {'non-negative' if allow_zero else 'positive'} number, got {raw!r}",
            )
            return float(default)
        return float(v)

    finished = vnum(("finished_diameter_m", "diameter_m", "hole_diameter_m"), _DEFAULT_VIA_D)
    plating = vnum(("plating_m", "plating_thickness_m"), _DEFAULT_VIA_PLATING, allow_zero=True)
    pitch = vnum(("pitch_m",), _DEFAULT_VIA_PITCH)
    pitch_x = vnum(("pitch_x_m",), pitch)
    pitch_y = vnum(("pitch_y_m",), pitch)
    pad_opt = _pick(vsrc, "pad_diameter_m")
    if pad_opt is None:
        annular = _pick(vsrc, "annular_ring_m")
        annular_v = _DEFAULT_ANNULAR_RING
        if annular is not None:
            av = _num(annular)
            if av is None or av < 0.0:
                issues.fail(
                    "via_config_valid",
                    "via_config_valid",
                    "INVALID_VIA_PARAMETER",
                    f"vias.annular_ring_m must be non-negative, got {annular!r}",
                )
            else:
                annular_v = float(av)
        pad = finished + 2.0 * annular_v
    else:
        pv = _num(pad_opt)
        if pv is None or pv <= 0.0:
            issues.fail(
                "via_config_valid",
                "via_config_valid",
                "INVALID_VIA_PARAMETER",
                f"vias.pad_diameter_m must be positive, got {pad_opt!r}",
            )
            pad = finished + 2.0 * _DEFAULT_ANNULAR_RING
        else:
            pad = float(pv)
    antipad_opt = _pick(vsrc, "antipad_diameter_m")
    if antipad_opt is None:
        gap_opt = _pick(vsrc, "antipad_clearance_m")
        ap_clear = _DEFAULT_ANTIPAD_GAP
        if gap_opt is not None:
            gv = _num(gap_opt)
            if gv is None or gv < 0.0:
                issues.fail(
                    "via_config_valid",
                    "via_config_valid",
                    "INVALID_VIA_PARAMETER",
                    f"vias.antipad_clearance_m must be non-negative, got {gap_opt!r}",
                )
            else:
                ap_clear = float(gv)
        antipad = pad + 2.0 * ap_clear
    else:
        av = _num(antipad_opt)
        if av is None or av <= 0.0:
            issues.fail(
                "via_config_valid",
                "via_config_valid",
                "INVALID_VIA_PARAMETER",
                f"vias.antipad_diameter_m must be positive, got {antipad_opt!r}",
            )
            antipad = pad + 2.0 * _DEFAULT_ANTIPAD_GAP
        else:
            antipad = float(av)

    if pad < finished - 1e-15:
        issues.fail(
            "via_config_valid",
            "via_config_valid",
            "PAD_LT_HOLE",
            f"via pad diameter {pad:.6g} m is smaller than finished hole {finished:.6g} m",
        )
    if antipad < pad - 1e-15:
        issues.fail(
            "via_config_valid",
            "via_config_valid",
            "ANTIPAD_LT_PAD",
            f"via antipad diameter {antipad:.6g} m is smaller than pad {pad:.6g} m",
        )

    arrangement_raw = _pick(vsrc, "arrangement", "pattern") or "rectangular"
    arr_key = str(arrangement_raw).strip().lower()
    if arr_key in ("rect", "rectangular", "grid", "matrix"):
        arrangement = "rect"
    elif arr_key in ("staggered", "stagger", "hex"):
        arrangement = "staggered"
    else:
        issues.fail(
            "via_config_valid",
            "via_config_valid",
            "INVALID_VIA_ARRANGEMENT",
            f"unsupported via arrangement {arrangement_raw!r}; expected rectangular or staggered",
        )
        arrangement = "rect"

    layers_raw = _pick(vsrc, "layers", "connected_layers")
    layer_span: list[int] | None = None
    if layers_raw is not None:
        if isinstance(layers_raw, str):
            txt = layers_raw.strip().lower()
            if txt in ("all", "1-n", "through"):
                layer_span = None
            elif "-" in txt:
                a, b = txt.split("-", 1)
                try:
                    ia, ib = int(a), int(b)
                    layer_span = list(range(min(ia, ib), max(ia, ib) + 1))
                except ValueError:
                    issues.fail(
                        "via_config_valid",
                        "via_config_valid",
                        "INVALID_VIA_LAYER_SPAN",
                        f"invalid vias.layers span {layers_raw!r}",
                    )
            else:
                try:
                    layer_span = [int(txt)]
                except ValueError:
                    issues.fail(
                        "via_config_valid",
                        "via_config_valid",
                        "INVALID_VIA_LAYER_SPAN",
                        f"invalid vias.layers value {layers_raw!r}",
                    )
        elif isinstance(layers_raw, (list, tuple)):
            try:
                layer_span = [int(v) for v in layers_raw]
            except (TypeError, ValueError):
                issues.fail(
                    "via_config_valid",
                    "via_config_valid",
                    "INVALID_VIA_LAYER_SPAN",
                    f"invalid vias.layers list {layers_raw!r}",
                )

    length_raw = _pick(vsrc, "length_m", "barrel_length_m")
    barrel_length_cfg: float | None = None
    if length_raw is not None:
        lv = _num(length_raw)
        if lv is None or lv <= 0.0:
            issues.fail(
                "via_config_valid",
                "via_config_valid",
                "INVALID_VIA_PARAMETER",
                f"vias.length_m must be positive, got {length_raw!r}",
            )
        else:
            barrel_length_cfg = float(lv)

    if count > 0:
        cols = max(1, int(math.ceil(math.sqrt(count))))
        # choose factor pair closest to square if one exists
        for c in range(int(math.floor(math.sqrt(count))), 0, -1):
            if count % c == 0:
                rows, cols = c, count // c
                break
        else:
            rows = max(1, int(math.ceil(count / cols)))
    else:
        rows, cols = 0, 0

    if count_assumed:
        assumptions.append(
            f"vias not specified; assumed {count} through vias ({rows}x{cols}) in a bottom terminal tab"
        )
    if count == 0 and configured:
        assumptions.append("vias.count=0; no via geometry generated")
    if _pick(vsrc, "pad_diameter_m") is None and count > 0:
        assumptions.append(
            f"via pad diameter not specified; assumed finished + 2*{_DEFAULT_ANNULAR_RING * 1e3:.2f} mm annular ring = {pad * 1e3:.3f} mm"
        )
    if _pick(vsrc, "antipad_diameter_m") is None and count > 0:
        assumptions.append(
            f"via antipad diameter not specified; assumed pad + 2*{_DEFAULT_ANTIPAD_GAP * 1e3:.2f} mm = {antipad * 1e3:.3f} mm"
        )

    return {
        "count": count,
        "rows": rows,
        "cols": cols,
        "positions_m": positions,
        "finished_diameter_m": finished,
        "plating_m": plating,
        "pad_diameter_m": pad,
        "antipad_diameter_m": antipad,
        "pitch_x_m": pitch_x,
        "pitch_y_m": pitch_y,
        "arrangement": arrangement,
        "layer_span": layer_span,
        "barrel_length_cfg_m": barrel_length_cfg,
        "types": str(vsrc.get("type") or "plated_through_hole"),
        "configured": configured,
        "location_preference": vsrc.get("location_preference"),
    }


# ---------------------------------------------------------------------------
# Geometry checks
# ---------------------------------------------------------------------------


def _check_result(cid: str, name: str, status: str, detail: str, codes: Iterable[str] = (), **extra: Any) -> dict[str, Any]:
    entry = {
        "id": cid,
        "name": name,
        "status": status,
        "codes": sorted(set(codes)),
        "detail": detail,
    }
    entry.update(extra)
    return entry


def _summarize_checks(checks: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts = {"pass": 0, "warn": 0, "fail": 0, "total": len(checks)}
    for chk in checks:
        st = str(chk.get("status", "")).upper()
        if st == "PASS":
            counts["pass"] += 1
        elif st == "WARN":
            counts["warn"] += 1
        elif st == "FAIL":
            counts["fail"] += 1
    return counts


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def generate_geometry(
    project: dict,
    out_dir: str | Path | None = None,
    options: dict | None = None,
) -> dict:
    """Generate deterministic parametric PCB winding geometry from a project.

    See module docstring and ``docs/v1/pcb_geometry.md`` for the full input
    schema.  Never calls a solver, RPC or network.  Hardware is
    ``NOT_RELEASED``.
    """
    project_in = project if isinstance(project, Mapping) else {}
    if project_in.get('design_schema') == 'PM-V1-R2':
        from planarmag.studio.design_state import normalize_project
        project_in = normalize_project(project_in)
    options_in = options if isinstance(options, Mapping) else {}
    issues = _IssueLog()
    warnings: list[str] = []
    assumptions: list[str] = []

    geom_cfg = _merge_geometry_sources(project_in, options_in)
    winding = _resolve_winding(project_in, options_in, geom_cfg, issues, warnings, assumptions)
    core_in = _resolve_core(project_in, geom_cfg, issues, warnings, assumptions)
    via_cfg = _resolve_vias(project_in, options_in, geom_cfg, issues, warnings, assumptions)

    # --- corner radius / shape parameter validation (needs post dims) ---
    def _fail_result() -> dict[str, Any]:
        chk = issues.checks()
        wlist = list(dict.fromkeys(warnings + issues.all_details()))
        return {
            "schema_version": SCHEMA_VERSION,
            "kind": GEOMETRY_KIND,
            "model_version": MODEL_VERSION,
            "ok": False,
            "status": "FAIL",
            "hardware": HARDWARE_STATUS,
            "hardware_status": HARDWARE_STATUS,
            "geometry": None,
            "files": {},
            "previews": {},
            "checks": chk,
            "check_counts": _summarize_checks(chk),
            "warnings": wlist,
            "assumptions": list(dict.fromkeys(assumptions)),
            "provenance": {
                "source_kind": "GENERATED_GEOMETRY",
                "source_ref": "planarmag.studio.pcb_geometry.generate_geometry",
                "version": MODEL_VERSION,
                "solver_invoked": False,
                "validation_status": "UNVALIDATED",
                "note": "Research geometry only; hardware NOT_RELEASED.",
            },
        }

    if issues.any():
        return _fail_result()

    # --- constraints ---
    constraints = project_in.get("constraints") if isinstance(project_in.get("constraints"), Mapping) else {}
    max_footprint = _pick(constraints, "max_footprint_m")
    max_height = _pick(constraints, "max_height_m")
    max_footprint_v: float | None = None
    max_height_v: float | None = None
    if max_footprint is not None:
        v = _num(max_footprint)
        if v is None or v <= 0.0:
            issues.fail(
                "constraint_input_valid",
                "constraint_input_valid",
                "INVALID_MAX_FOOTPRINT",
                f"constraints.max_footprint_m must be positive, got {max_footprint!r}",
            )
        else:
            max_footprint_v = float(v)
    if max_height is not None:
        v = _num(max_height)
        if v is None or v <= 0.0:
            issues.fail(
                "constraint_input_valid",
                "constraint_input_valid",
                "INVALID_MAX_HEIGHT",
                f"constraints.max_height_m must be positive, got {max_height!r}",
            )
        else:
            max_height_v = float(v)
    if issues.any():
        return _fail_result()

    # --- geometric derivation ---
    try:
        geometry, geom_meta = _build_geometry_core(
            project_in,
            geom_cfg,
            winding,
            core_in,
            via_cfg,
            max_footprint_v,
            max_height_v,
            issues,
            warnings,
            assumptions,
        )
    except ValueError as exc:
        issues.fail("geometry_constructible", "geometry_constructible", "GEOMETRY_INFEASIBLE", str(exc))
        return _fail_result()
    if issues.any():
        return _fail_result()

    # --- checks ---
    checks: list[dict[str, Any]] = []
    checks.append(
        _check_result(
            "input_valid", "input_valid", "PASS",
            "core/winding/via/constraint inputs are finite and positive",
        )
    )
    checks.append(
        _check_result(
            "layer_stack_valid", "layer_stack_valid", "PASS",
            f"{len(winding['layers'])} copper layer(s) sequence={winding['sequence']} names={winding['layers']}",
        )
    )
    turns_detail = ", ".join(f"{n}={winding['turns'][n]}" for n in winding["layers"])
    checks.append(_check_result("turns_valid", "turns_valid", "PASS", f"turns per layer: {turns_detail}"))
    checks.append(
        _check_result(
            "copper_thickness_positive", "copper_thickness_positive", "PASS",
            "copper thickness " + ", ".join(f"{n}={winding['thickness'][n] * 1e6:.1f}um" for n in winding["layers"]),
        )
    )
    checks.append(
        _check_result(
            "copper_width_positive", "copper_width_positive", "PASS",
            "resolved track widths " + ", ".join(f"{n}={l['track_width_m'] * 1e3:.3f}mm" for n, l in zip(winding["layers"], geometry["layers"])),
        )
    )
    checks.append(
        _check_result(
            "corner_radius_valid", "corner_radius_valid", "PASS",
            geom_meta["corner_radius_detail"],
        )
    )
    checks.append(
        _check_result(
            "dielectric_positive", "dielectric_positive", "PASS",
            f"interlayer dielectric {winding['dielectric_m'] * 1e3:.3f} mm; stack thickness {geometry['stackup']['total_thickness_m'] * 1e3:.3f} mm",
        )
    )

    checks.extend(
        _run_geometry_checks(
            geometry,
            winding,
            core_in,
            via_cfg,
            geom_meta,
            max_footprint_v,
            max_height_v,
            warnings,
        )
    )
    checks.append(
        _check_result(
            "hardware_not_released", "hardware_not_released", "PASS",
            "Research/teaching geometry only; not a fabrication drawing, not DRC/insulation/thermal signed off; hardware NOT_RELEASED",
        )
    )

    # --- finalize hash ---
    geom_for_hash = {k: v for k, v in geometry.items() if k not in ("hash", "hash_algorithm", "hash_scope")}
    digest = _sha256_text(_canonical_json(geom_for_hash))
    geometry["hash"] = digest
    geometry["hash_algorithm"] = "sha256"
    geometry["hash_scope"] = "canonical JSON (sorted keys, compact separators) of geometry excluding hash fields"

    fail_count = sum(1 for c in checks if c["status"] == "FAIL")
    warn_count = sum(1 for c in checks if c["status"] == "WARN")
    status = "FAIL" if fail_count else ("WARN" if warn_count or warnings else "PASS")
    ok = status != "FAIL"

    # --- exports ---
    files: dict[str, Any] = {}
    previews: dict[str, Any] = {}
    svg_top = _render_layers_top_svg(geometry)
    svg_cross = _render_cross_section_svg(geometry)
    previews["layers_top_svg"] = None
    previews["cross_section_svg"] = None
    previews["preview_png"] = None
    previews["inline"] = {"layers_top_svg": svg_top, "cross_section_svg": svg_cross}
    if out_dir is not None:
        try:
            files = _export_files(geometry, checks, out_dir, svg_top, svg_cross, previews, warnings)
        except OSError as exc:
            issues.fail("export_files", "export_files", "EXPORT_FAILED", f"failed to export geometry files: {exc}")
            return _fail_result()
        # register checks.csv after the export check is appended so the CSV lists every check
        exported_names = sorted(list(files.get("sha256", {}).keys()) + ["checks.csv"])
        checks.append(
            _check_result(
                "export_files", "export_files", "PASS",
                "exported " + str(len(exported_names)) + " file(s): " + ", ".join(exported_names),
                files=exported_names,
                out_dir=files.get("out_dir"),
            )
        )
        out_abs = Path(files["out_dir"])
        checks_path = out_abs / "checks.csv"
        checks_text = _render_checks_csv(checks)
        try:
            with open(checks_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(checks_text)
        except OSError as exc:
            issues.fail("export_files", "export_files", "EXPORT_FAILED", f"failed to write checks.csv: {exc}")
            return _fail_result()
        cdata = checks_text.encode("utf-8")
        files["checks_csv"] = str(checks_path)
        files["relative"]["checks.csv"] = "checks.csv"
        files["sha256"]["checks.csv"] = _sha256_bytes(cdata)
        files["bytes"]["checks.csv"] = len(cdata)
        files["paths_abs"]["checks_csv"] = str(checks_path)
        try:
            files["paths_rel_cwd"]["checks_csv"] = os.path.relpath(str(checks_path), Path.cwd())
        except ValueError:
            files["paths_rel_cwd"]["checks_csv"] = str(checks_path)
    else:
        checks.append(
            _check_result(
                "export_files", "export_files", "PASS",
                "out_dir not given; geometry returned in memory with inline SVG strings only",
            )
        )
        previews["layers_top_svg"] = svg_top
        previews["cross_section_svg"] = svg_cross

    check_counts = _summarize_checks(checks)
    warn_texts: list[str] = []
    for c in checks:
        if c["status"] in ("WARN", "FAIL"):
            warn_texts.append(f"{c['id']}: {c['detail']}")
    warn_texts.extend(warnings)
    warn_texts.extend(f"ASSUMPTION: {a}" for a in assumptions)
    result = {
        "schema_version": SCHEMA_VERSION,
        "kind": GEOMETRY_KIND,
        "model_version": MODEL_VERSION,
        "ok": ok,
        "status": status,
        "hardware": HARDWARE_STATUS,
        "hardware_status": HARDWARE_STATUS,
        "geometry": geometry,
        "geometry_hash": digest,
        "files": files,
        "previews": previews,
        "checks": checks,
        "check_counts": check_counts,
        "warnings": list(dict.fromkeys(warn_texts)),
        "assumptions": list(dict.fromkeys(assumptions)),
        "options_resolved": geom_meta["options_resolved"],
        "provenance": {
            "source_kind": "GENERATED_GEOMETRY",
            "source_ref": "planarmag.studio.pcb_geometry.generate_geometry",
            "version": MODEL_VERSION,
            "solver_invoked": False,
            "validation_status": "UNVALIDATED",
            "note": "Deterministic offline geometry generation; research only; hardware NOT_RELEASED.",
        },
    }
    return result


build_geometry = generate_geometry


# ---------------------------------------------------------------------------
# Core geometry builder (called after input validation)
# ---------------------------------------------------------------------------


def _build_geometry_core(
    project: Mapping[str, Any],
    geom: Mapping[str, Any],
    winding: dict[str, Any],
    core_in: dict[str, Any],
    via_cfg: dict[str, Any],
    max_footprint_v: float | None,
    max_height_v: float | None,
    issues: _IssueLog,
    warnings: list[str],
    assumptions: list[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    layers_names: list[str] = winding["layers"]
    n_layers = len(layers_names)
    shape: str = winding["shape"]
    lead_style: str = winding["lead_style"]
    spacing = winding["spacing_m"]
    inner_clear = winding["inner_clearance_m"]
    edge_clear = winding["edge_clearance_m"]
    lead_protrusion = winding["lead_protrusion_m"]

    ae = core_in["ae_m2"]
    aw = core_in["aw_m2"]
    le = core_in["le_m"]
    ve = core_in["ve_m3"]
    gap = core_in["gap_m"]
    dims = core_in["dims"]
    aspect = core_in["aspect"]
    post_count = core_in["post_count"]

    # --- post dimensions ---
    post_w = dims.get("post_w")
    post_h = dims.get("post_h")
    explicit_post = post_w is not None and post_h is not None
    if post_w is None and post_h is None:
        post_w = math.sqrt(ae * aspect)
        post_h = math.sqrt(ae / aspect)
        assumptions.append(
            f"post dimensions derived from Ae={ae:.6g} m^2 with post_w/post_h={aspect:.3g} teaching aspect "
            f"(post {post_w * 1e3:.3f} x {post_h * 1e3:.3f} mm; TEACHING_EXAMPLE_ASSUMPTION)"
        )
    elif post_w is None:
        post_w = ae / post_h
        assumptions.append("post width derived from Ae / explicit post height")
    elif post_h is None:
        post_h = ae / post_w
        assumptions.append("post height derived from Ae / explicit post width")
    post_area = post_w * post_h
    if abs(post_area - ae) > 1e-6 * max(ae, 1e-18):
        warnings.append(
            f"explicit post dimensions give Ae={post_area:.6g} m^2 vs project core.ae_m2={ae:.6g} m^2; geometry uses explicit dimensions"
        )

    # --- window / core width ---
    win_w = dims.get("win_w")
    if win_w is None:
        win_w = aw / post_h
        assumptions.append(
            f"window width derived from Aw={aw:.6g} m^2 / post_h={post_h:.6g} m -> {win_w * 1e3:.3f} mm per side "
            "(TEACHING_EXAMPLE_ASSUMPTION)"
        )
    else:
        aw_geom = win_w * post_h
        if abs(aw_geom - aw) > 1e-6 * max(aw, 1e-18):
            warnings.append(
                f"explicit window_width_m gives window area {aw_geom:.6g} m^2 vs core.aw_m2={aw:.6g} m^2"
            )
    frame_m = dims.get("frame_m") if dims.get("frame_m") is not None else _DEFAULT_FRAME_M
    if dims.get("frame_m") is None:
        assumptions.append(f"core outer-leg/frame thickness not specified; assumed {frame_m * 1e3:.2f} mm")
    core_w_local = post_w + 2.0 * win_w + 2.0 * frame_m

    # --- inner window shape parameters ---
    ax = post_w / 2.0 + inner_clear
    ay = post_h / 2.0 + inner_clear
    corner_radius = _num(_pick(geom, "corner_radius_m"))
    if _pick(geom, "corner_radius_m") is not None and corner_radius is None:
        issues.fail(
            "corner_radius_valid",
            "corner_radius_valid",
            "INVALID_CORNER_RADIUS",
            f"corner_radius_m must be a finite number, got {_pick(geom, 'corner_radius_m')!r}",
        )
        return {}, {}
    straight_half: float | None = None
    straights_raw = _pick(geom, "straight_length_m", "racetrack_straight_m")
    if straights_raw is not None:
        sv = _num(straights_raw)
        if sv is None or sv < 0.0:
            issues.fail(
                "corner_radius_valid",
                "corner_radius_valid",
                "INVALID_RACETRACK_STRAIGHT",
                f"straight_length_m must be non-negative, got {straights_raw!r}",
            )
            return {}, {}
        straight_half = float(sv) / 2.0

    if shape == "rect":
        if corner_radius is not None and corner_radius > 0.0:
            warnings.append("corner_radius_m ignored for shape='rect'")
        a_in, b_in, r_in = ax, ay, 0.0
        corner_detail = "rect shape: square inner window (corner radius not used)"
    elif shape == "rounded_rect":
        if corner_radius is None:
            corner_radius = min(_DEFAULT_CORNER_RADIUS, 0.5 * min(ax, ay))
            assumptions.append(
                f"corner_radius_m not specified for rounded_rect; assumed {corner_radius * 1e3:.3f} mm"
            )
        if corner_radius < 0.0:
            issues.fail(
                "corner_radius_valid",
                "corner_radius_valid",
                "INVALID_CORNER_RADIUS",
                f"corner_radius_m must be >= 0, got {corner_radius!r}",
            )
            return {}, {}
        if corner_radius > min(ax, ay) + 1e-12:
            issues.fail(
                "corner_radius_valid",
                "corner_radius_valid",
                "CORNER_RADIUS_OUT_OF_RANGE",
                f"corner_radius_m={corner_radius:.6g} m exceeds inner window half extent min({ax:.6g}, {ay:.6g}) m",
            )
            return {}, {}
        if corner_radius > inner_clear + 1e-12:
            issues.fail(
                "corner_radius_valid",
                "corner_radius_valid",
                "CORNER_RADIUS_EXCEEDS_CLEARANCE",
                f"corner_radius_m={corner_radius:.6g} m exceeds post/inner clearance {inner_clear:.6g} m; "
                "corner clearance to the post would fall below the required inner clearance",
            )
            return {}, {}
        a_in, b_in, r_in = ax, ay, float(corner_radius)
        corner_detail = (
            f"rounded_rect corner radius {r_in * 1e3:.3f} mm <= min(inner window half extent "
            f"{min(ax, ay) * 1e3:.3f} mm, post clearance {inner_clear * 1e3:.3f} mm)"
        )
    elif shape == "circle":
        if corner_radius is not None and corner_radius < 0.0:
            issues.fail(
                "corner_radius_valid",
                "corner_radius_valid",
                "INVALID_CORNER_RADIUS",
                f"corner_radius_m must be >= 0, got {corner_radius!r}",
            )
            return {}, {}
        r_in = math.hypot(ax, ay)
        a_in = b_in = r_in
        corner_detail = f"circle inner window radius {r_in * 1e3:.3f} mm encloses post + clearance"
    else:  # racetrack
        if corner_radius is not None and corner_radius < 0.0:
            issues.fail(
                "corner_radius_valid",
                "corner_radius_valid",
                "INVALID_CORNER_RADIUS",
                f"corner_radius_m must be >= 0, got {corner_radius!r}",
            )
            return {}, {}
        t = straight_half if straight_half is not None else 0.5 * post_w
        t = max(0.0, float(t))
        if t < ax:
            r_in = math.hypot(ax - t, ay)
        else:
            r_in = ay
        a_in = t + r_in
        b_in = r_in
        corner_detail = (
            f"racetrack inner stadium: straight half-length {t * 1e3:.3f} mm, end radius {r_in * 1e3:.3f} mm encloses post + clearance"
        )

    # --- lead width default ---
    min_track = min(winding["desired_width"][n] for n in layers_names)

    # --- multi-post x centres ---
    explicit_centers = core_in["explicit_centers"]
    if explicit_centers is not None:
        if len(explicit_centers) != post_count:
            issues.fail(
                "core_input_valid",
                "core_geometry_valid",
                "INVALID_POSTS",
                "geometry.posts length mismatch",
            )
            return {}, {}
        post_centers = sorted(explicit_centers)
    elif post_count > 1:
        pitch_cfg = dims.get("post_pitch")
        pitch = pitch_cfg if pitch_cfg is not None else core_w_local + 2.0e-3
        post_centers = [(k - (post_count - 1) / 2.0) * pitch for k in range(post_count)]
        assumptions.append(
            f"{post_count}-post core: identical winding region per post, post centres spaced {pitch * 1e3:.3f} mm (simple parametric multi-post assumption)"
        )
    else:
        post_centers = [0.0]
    if post_count > 1:
        assumptions.append("each post carries an identical winding layout (same turns/width per layer)")

    # --- board margins / via tab ---
    board_margin_raw = _pick(geom, "board_margin_m")
    board_margin = _DEFAULT_BOARD_MARGIN
    if board_margin_raw is not None:
        bv = _num(board_margin_raw)
        if bv is None or bv < 0.0:
            issues.fail(
                "board_input_valid",
                "board_input_valid",
                "INVALID_BOARD_MARGIN",
                f"board_margin_m must be non-negative, got {board_margin_raw!r}",
            )
            return {}, {}
        board_margin = float(bv)
    else:
        assumptions.append(f"board margin not specified; assumed {board_margin * 1e3:.2f} mm around core (plus terminal tab)")

    via_count = via_cfg["count"]
    via_ap_r = via_cfg["antipad_diameter_m"] / 2.0
    block_h = (via_cfg["rows"] - 1) * via_cfg["pitch_y_m"] + via_cfg["antipad_diameter_m"] if via_count > 0 else 0.0
    tab_auto = block_h + _DEFAULT_VIA_EDGE_MARGIN + _DEFAULT_VIA_CORE_GAP if via_count > 0 else 0.0
    tab_raw = _pick(geom, "terminal_tab_m")
    if tab_raw is not None:
        tv = _num(tab_raw)
        if tv is None or tv < 0.0:
            issues.fail(
                "board_input_valid",
                "board_input_valid",
                "INVALID_TERMINAL_TAB",
                f"terminal_tab_m must be non-negative, got {tab_raw!r}",
            )
            return {}, {}
        terminal_tab = float(tv)
        if via_count > 0 and terminal_tab > tab_auto + 1e-12:
            pass
    else:
        terminal_tab = tab_auto
        if via_count > 0:
            assumptions.append(
                f"terminal/via tab height derived from {via_cfg['rows']} via row(s): {terminal_tab * 1e3:.3f} mm below the core (TEACHING_EXAMPLE_ASSUMPTION)"
            )

    # --- extent budgets & track width resolution ---
    clamp_track = geom.get("clamp_track_width", True)
    if not isinstance(clamp_track, bool):
        clamp_track = True

    # board limit gives max core depth if footprint constraint present
    footprint_slack = _DEFAULT_FOOTPRINT_SLACK
    max_core_d_constraint: float | None = None
    if max_footprint_v is not None:
        # board width = core_w_global + 2*margin; board depth = core_d + margin + tab
        max_core_d_constraint = max_footprint_v - board_margin - terminal_tab - footprint_slack
    x_outer_limit = core_w_local / 2.0 - frame_m - edge_clear  # local x half-limit for copper
    x_budget_for_shape = x_outer_limit - a_in  # allowable radial growth beyond inner window half extent
    if lead_style == "dual":
        x_budget_for_shape -= lead_protrusion
    y_budget_for_shape: float | None = None
    if max_core_d_constraint is not None:
        # core_d/2 = b_in + growth + lead_allow + edge_clear
        y_budget_for_shape = max_core_d_constraint / 2.0 - b_in - lead_protrusion - edge_clear
    extent_budget = x_budget_for_shape
    if y_budget_for_shape is not None:
        extent_budget = min(extent_budget, y_budget_for_shape)

    if extent_budget <= 1e-9:
        raise ValueError(
            f"winding shape '{shape}' does not fit in the derived core window "
            f"(available radial growth {extent_budget:.6g} m <= 0); reduce turns/width, "
            "choose a smaller post aspect or provide explicit core/window dimensions"
        )

    track_widths: dict[str, float] = {}
    clamped_layers: list[str] = []
    for name in layers_names:
        N = winding["turns"][name]
        desired = winding["desired_width"][name]
        fit = (extent_budget - (N - 1) * spacing) / N
        if fit <= 1e-9:
            raise ValueError(
                f"layer {name}: {N} turn(s) with spacing {spacing:.6g} m do not fit into available radial extent "
                f"{extent_budget:.6g} m (turn overlap / infeasible)"
            )
        if desired > fit + 1e-15:
            if clamp_track:
                track_widths[name] = fit
                clamped_layers.append(f"{name}:{desired * 1e3:.3f}->{fit * 1e3:.3f}mm")
            else:
                raise ValueError(
                    f"layer {name}: requested track width {desired:.6g} m exceeds fitted width "
                    f"{fit:.6g} m in the available window (set clamp_track_width=True or reduce width/turns)"
                )
        else:
            track_widths[name] = float(desired)
    if clamped_layers:
        warnings.append(
            "requested copper width clamped to fit the core window (" + ", ".join(clamped_layers) + "); "
            "set track_width_m / post_aspect_ratio / core dimensions to control this explicitly"
        )

    max_extent = max(
        winding["turns"][name] * track_widths[name] + (winding["turns"][name] - 1) * spacing
        for name in layers_names
    )
    # core depth local
    natural_core_d = 2.0 * (b_in + max_extent + lead_protrusion + edge_clear)
    if dims.get("core_d") is not None:
        core_d = float(dims["core_d"])
        avail_y = core_d / 2.0 - b_in - lead_protrusion - edge_clear
        if max_extent > avail_y + 1e-9:
            raise ValueError(
                f"winding radial extent {max_extent:.6g} m exceeds explicit core_depth_m={core_d:.6g} m "
                f"(available {avail_y:.6g} m); turns would overlap or touch core"
            )
    else:
        core_d = natural_core_d
    core_w = float(dims["core_w"]) if dims.get("core_w") is not None else core_w_local
    if dims.get("core_w") is not None and core_w < core_w_local - 1e-9:
        raise ValueError(
            f"explicit core_width_m={core_w:.6g} m is smaller than post + 2*window + 2*frame = {core_w_local:.6g} m"
        )

    # global core / board bbox (multi-post)
    core_x_min = post_centers[0] - core_w / 2.0
    core_x_max = post_centers[-1] + core_w / 2.0
    core_y_min = -core_d / 2.0
    core_y_max = core_d / 2.0
    global_core_w = core_x_max - core_x_min
    board_x_min = core_x_min - board_margin
    board_x_max = core_x_max + board_margin
    board_y_max = core_y_max + board_margin
    board_y_min = core_y_min - terminal_tab
    board_w = board_x_max - board_x_min
    board_d = board_y_max - board_y_min
    board_outline = [
        [board_x_min, board_y_min],
        [board_x_max, board_y_min],
        [board_x_max, board_y_max],
        [board_x_min, board_y_max],
    ]

    # --- stackup z ---
    thickness = winding["thickness"]
    diel = winding["dielectric_m"]
    total_cu = sum(thickness[n] for n in layers_names)
    total_diel = diel * (n_layers - 1)
    total_thickness = total_cu + total_diel
    z_cursor = total_thickness / 2.0
    layer_z: dict[str, dict[str, float]] = {}
    dielectric_layers: list[dict[str, Any]] = []
    for i, name in enumerate(layers_names):
        t_cu = thickness[name]
        z_top = z_cursor
        z_bottom = z_cursor - t_cu
        layer_z[name] = {"z_top": z_top, "z_bottom": z_bottom, "z": 0.5 * (z_top + z_bottom), "t": t_cu}
        z_cursor = z_bottom
        if i < n_layers - 1:
            dz_top = z_cursor
            dz_bottom = z_cursor - diel
            dielectric_layers.append(
                {
                    "name": f"D{i + 1}",
                    "between": [name, layers_names[i + 1]],
                    "z_m": 0.5 * (dz_top + dz_bottom),
                    "z_top_m": dz_top,
                    "z_bottom_m": dz_bottom,
                    "thickness_m": diel,
                    "material": "unknown dielectric (teaching assumption)",
                }
            )
            z_cursor = dz_bottom
    board_top_z = total_thickness / 2.0
    board_bottom_z = -total_thickness / 2.0

    # --- generate winding polygons per layer/post ---
    layers_out: list[dict[str, Any]] = []
    all_ports: list[dict[str, Any]] = []
    all_leads: list[dict[str, Any]] = []
    all_terminals: list[dict[str, Any]] = []
    for li, name in enumerate(layers_names):
        side_code = winding["side_codes"][li]
        side = winding["sides"][li]
        N = winding["turns"][name]
        w = track_widths[name]
        polygons: list[dict[str, Any]] = []
        leads: list[dict[str, Any]] = []
        ports: list[dict[str, Any]] = []
        layer_terminals: list[dict[str, Any]] = []
        spiral_infos: list[dict[str, Any]] = []
        dot_pol = winding["dot_polarity"][name]
        cur_dir = winding["current_direction"][name]
        lead_w = winding["lead_width_m"]
        if lead_w is None:
            lead_w = min(0.5e-3, 0.35 * w)
        lead_w = float(lead_w)
        port_w = winding["port_width_m"]
        if port_w is None:
            port_w = min(2.0 * lead_w, max(lead_w, 0.8 * w))
        port_w = float(port_w)

        for pidx, cx in enumerate(post_centers):
            post_tag = f"P{pidx + 1}"
            if shape == "rect" or (shape == "rounded_rect" and r_in <= 1e-12):
                spec = SpiralSpec(
                    turns=N,
                    track_width_m=w,
                    spacing_m=spacing,
                    inner_width_m=2.0 * a_in,
                    inner_length_m=2.0 * b_in,
                    layer=name,
                    direction="ccw",
                    start_edge="bottom",
                    corner_style="square",
                    chamfer_m=0.0,
                    origin_x_m=cx,
                    origin_y_m=0.0,
                )
                wd = generate_spiral_winding(spec)
                turn_polys = [tuple(p) for p in wd.polygons_m]
                inner_window = tuple((x, y) for x, y in wd.inner_window_m)
                centerline = tuple((x, y) for x, y in wd.centerline_m)
                term_inner, term_outer = wd.terminals_m[0], wd.terminals_m[1]
                length_m = wd.length_m
                wind_area = wd.copper_area_m2
                a_out_m = a_in + N * w + (N - 1) * spacing
                b_out_m = b_in + N * w + (N - 1) * spacing
                spiral_shape = "rect"
                for ti, poly in enumerate(turn_polys):
                    polygons.append(
                        {
                            "polygon_id": f"{name}-{post_tag}-T{ti + 1}",
                            "kind": "winding_turn",
                            "role": "winding",
                            "net": name,
                            "post_index": pidx,
                            "turn_index": ti + 1,
                            "points_m": _as_list_points(poly),
                            "points_mm": [[x * 1e3, y * 1e3] for x, y in poly],
                            "area_m2": shoelace_area(poly),
                        }
                    )
            else:
                wd = _generate_rounded_spiral(
                    turns=N,
                    track_width_m=w,
                    spacing_m=spacing,
                    a_in=a_in,
                    b_in=b_in,
                    r_in=r_in,
                    origin_x_m=cx,
                )
                turn_polys = list(wd["polygons"])
                inner_window = wd["inner_window"]
                centerline = wd["centerline"]
                term_inner, term_outer = wd["terminals"]
                length_m = wd["length_m"]
                wind_area = wd["area_m2"]
                a_out_m = wd["a_out_m"]
                b_out_m = wd["b_out_m"]
                spiral_shape = shape
                for pmeta, poly in zip(wd["polygon_meta"], turn_polys):
                    if pmeta["kind"] == "winding_ring":
                        pid = f"{name}-{post_tag}-T{pmeta['ring_index'] + 1}"
                        entry = {
                            "polygon_id": pid,
                            "kind": "winding_ring",
                            "role": "winding",
                            "net": name,
                            "post_index": pidx,
                            "turn_index": pmeta["ring_index"] + 1,
                            "ring_start_m": [pmeta["start_m"][0], pmeta["start_m"][1]],
                            "ring_end_m": [pmeta["end_m"][0], pmeta["end_m"][1]],
                            "points_m": _as_list_points(poly),
                            "points_mm": [[x * 1e3, y * 1e3] for x, y in poly],
                            "area_m2": shoelace_area(poly),
                        }
                    else:
                        pid = f"{name}-{post_tag}-B{pmeta['bridge_index'] + 1}"
                        entry = {
                            "polygon_id": pid,
                            "kind": "winding_bridge",
                            "role": "winding",
                            "net": name,
                            "post_index": pidx,
                            "turn_index": None,
                            "bridge_index": pmeta["bridge_index"] + 1,
                            "connects_turns": [pmeta["connects"][0] + 1, pmeta["connects"][1] + 1],
                            "centerline_start_m": [pmeta["centerline_start_m"][0], pmeta["centerline_start_m"][1]],
                            "centerline_end_m": [pmeta["centerline_end_m"][0], pmeta["centerline_end_m"][1]],
                            "points_m": _as_list_points(poly),
                            "points_mm": [[x * 1e3, y * 1e3] for x, y in poly],
                            "area_m2": shoelace_area(poly),
                        }
                    polygons.append(entry)
            spiral_infos.append(
                {
                    "post_index": pidx,
                    "post_center_x_m": cx,
                    "shape": spiral_shape,
                    "turns": N,
                    "track_width_m": w,
                    "spacing_m": spacing,
                    "pitch_m": w + spacing,
                    "inner_window_m": _as_list_points(inner_window),
                    "inner_window_mm": [[x * 1e3, y * 1e3] for x, y in inner_window],
                    "inner_window_half_extents_m": [a_in, b_in],
                    "inner_window_corner_radius_m": r_in,
                    "ring_polygon_count": N if spiral_shape == "rect" or (shape == "rounded_rect" and r_in <= 1e-12) else wd.get("ring_polygon_count", 1),
                    "bridge_polygon_count": 0 if spiral_shape == "rect" or (shape == "rounded_rect" and r_in <= 1e-12) else wd.get("bridge_polygon_count", 0),
                    "outer_half_extents_m": [a_out_m, b_out_m],
                    "centerline_m": _as_list_points(centerline),
                    "centerline_length_m": length_m,
                    "winding_copper_area_m2": wind_area,
                    "terminals_m": {
                        "inner": [term_inner[0], term_inner[1]],
                        "outer": [term_outer[0], term_outer[1]],
                    },
                    "terminals_mm": {
                        "inner": [term_inner[0] * 1e3, term_inner[1] * 1e3],
                        "outer": [term_outer[0] * 1e3, term_outer[1] * 1e3],
                    },
                }
            )
            layer_terminals.append(
                {
                    "post_index": pidx,
                    "inner_m": [term_inner[0], term_inner[1]],
                    "outer_m": [term_outer[0], term_outer[1]],
                    "inner_mm": [term_inner[0] * 1e3, term_inner[1] * 1e3],
                    "outer_mm": [term_outer[0] * 1e3, term_outer[1] * 1e3],
                }
            )
            # --- leads & ports ---
            # inner terminal: same-layer escape only when turns==1 (no outer turns block the opening)
            def add_lead(terminal_kind: str, tx: float, ty: float) -> tuple[list[tuple[float, float]] | None, tuple[float, float]]:
                if lead_style == "none" or lead_protrusion <= 0.0:
                    return None, (tx, ty)
                if lead_style == "dual" and terminal_kind == "outer":
                    # exit sideways to the left (-x)
                    x_port = tx - (w / 2.0 + lead_protrusion)
                    if port_w != lead_w:
                        poly_l = [
                            (tx, ty - lead_w / 2.0),
                            (tx, ty + lead_w / 2.0),
                            (x_port, ty + port_w / 2.0),
                            (x_port, ty - port_w / 2.0),
                        ]
                    else:
                        poly_l = [
                            (tx, ty - lead_w / 2.0),
                            (tx, ty + lead_w / 2.0),
                            (x_port, ty + lead_w / 2.0),
                            (x_port, ty - lead_w / 2.0),
                        ]
                    return poly_l, (x_port, ty)
                # downward (-y)
                y_port = ty - (w / 2.0 + lead_protrusion)
                if lead_style == "taper":
                    poly_l = [
                        (tx - lead_w / 2.0, ty),
                        (tx + lead_w / 2.0, ty),
                        (tx + port_w / 2.0, y_port),
                        (tx - port_w / 2.0, y_port),
                    ]
                elif lead_style == "dual" and port_w != lead_w:
                    poly_l = [
                        (tx - lead_w / 2.0, ty),
                        (tx + lead_w / 2.0, ty),
                        (tx + port_w / 2.0, y_port),
                        (tx - port_w / 2.0, y_port),
                    ]
                else:
                    poly_l = [
                        (tx - lead_w / 2.0, ty),
                        (tx + lead_w / 2.0, ty),
                        (tx + lead_w / 2.0, y_port),
                        (tx - lead_w / 2.0, y_port),
                    ]
                return poly_l, (tx, y_port)

            # inner port/lead: only single-turn layers can escape through the spiral opening
            if lead_style == "none" or N > 1 or lead_protrusion <= 0.0:
                inner_port_pt = (term_inner[0], term_inner[1])
                inner_lead_poly = None
            else:
                inner_lead_poly, inner_port_pt = add_lead("inner", term_inner[0], term_inner[1])
            # outer port/lead (always escapable)
            if lead_style == "none" or lead_protrusion <= 0.0:
                outer_lead_poly, outer_port_pt = None, (term_outer[0], term_outer[1])
            else:
                outer_lead_poly, outer_port_pt = add_lead("outer", term_outer[0], term_outer[1])

            for tkind, lead_poly, port_pt, term_pt in (
                ("inner", inner_lead_poly, inner_port_pt, term_inner),
                ("outer", outer_lead_poly, outer_port_pt, term_outer),
            ):
                if lead_poly is not None:
                    pts = _dedupe_consecutive(lead_poly)
                    if shoelace_area(pts) < 0.0:
                        pts = tuple(reversed(pts))
                    if shoelace_area(pts) <= 0.0:
                        raise ValueError(f"layer {name}: degenerate lead polygon at {tkind} terminal")
                    lead_id = f"{name}-{post_tag}-lead-{tkind}"
                    polygons.append(
                        {
                            "polygon_id": lead_id,
                            "kind": "lead",
                            "role": "lead",
                            "net": name,
                            "post_index": pidx,
                            "turn_index": None,
                            "terminal": tkind,
                            "lead_style": lead_style,
                            "points_m": _as_list_points(pts),
                            "points_mm": [[x * 1e3, y * 1e3] for x, y in pts],
                            "area_m2": shoelace_area(pts),
                        }
                    )
                    lead_entry = {
                        "lead_id": lead_id,
                        "polygon_id": lead_id,
                        "layer": name,
                        "post_index": pidx,
                        "terminal": tkind,
                        "style": lead_style,
                        "width_m": lead_w,
                        "port_width_m": port_w if lead_style == "taper" else lead_w,
                        "protrusion_m": lead_protrusion,
                        "terminal_m": [term_pt[0], term_pt[1]],
                        "port_m": [port_pt[0], port_pt[1]],
                    }
                    leads.append(lead_entry)
                    all_leads.append(lead_entry)
                port_id = f"{name}-{post_tag}-{tkind}"
                port_entry = {
                    "port_id": port_id,
                    "layer": name,
                    "layer_index": li + 1,
                    "side": side,
                    "side_code": side_code,
                    "winding_layer": name,
                    "post_index": pidx,
                    "terminal": tkind,
                    "x_m": port_pt[0],
                    "y_m": port_pt[1],
                    "x_mm": port_pt[0] * 1e3,
                    "y_mm": port_pt[1] * 1e3,
                    "polarity": dot_pol if tkind == "inner" else -dot_pol,
                    "dot": bool(dot_pol > 0 and tkind == "inner"),
                    "current_direction": cur_dir,
                    "lead_style": lead_style if lead_poly is not None else "none",
                    "has_lead": lead_poly is not None,
                    "has_same_layer_lead": lead_poly is not None,
                    "terminal_m": [term_pt[0], term_pt[1]],
                }
                ports.append(port_entry)
                all_ports.append(port_entry)
            all_terminals.append(
                {
                    "layer": name,
                    "post_index": pidx,
                    "inner_m": [term_inner[0], term_inner[1]],
                    "outer_m": [term_outer[0], term_outer[1]],
                }
            )

        # layer bbox from all polygons
        xs = [p[0] for poly in polygons for p in poly["points_m"]]
        ys = [p[1] for poly in polygons for p in poly["points_m"]]
        layer_bbox = {
            "x_min_m": min(xs), "x_max_m": max(xs),
            "y_min_m": min(ys), "y_max_m": max(ys),
            "width_m": max(xs) - min(xs), "depth_m": max(ys) - min(ys),
        }
        layer_bbox["x_min_mm"] = layer_bbox["x_min_m"] * 1e3
        layer_bbox["x_max_mm"] = layer_bbox["x_max_m"] * 1e3
        layer_bbox["y_min_mm"] = layer_bbox["y_min_m"] * 1e3
        layer_bbox["y_max_mm"] = layer_bbox["y_max_m"] * 1e3
        layer_bbox["width_mm"] = layer_bbox["width_m"] * 1e3
        layer_bbox["depth_mm"] = layer_bbox["depth_m"] * 1e3
        lz = layer_z[name]
        total_area = sum(poly["area_m2"] for poly in polygons)
        layers_out.append(
            {
                "name": f"L{li + 1}",
                "order": li + 1,
                "order_from_top": li + 1,
                "winding_layer": name,
                "label": name,
                "side": side,
                "side_code": side_code,
                "net": name,
                "z_m": lz["z"],
                "z_top_m": lz["z_top"],
                "z_bottom_m": lz["z_bottom"],
                "z_mm": lz["z"] * 1e3,
                "thickness_m": lz["t"],
                "thickness_mm": lz["t"] * 1e3,
                "copper_thickness_m": lz["t"],
                "track_width_m": w,
                "track_width_mm": w * 1e3,
                "spacing_m": spacing,
                "spacing_mm": spacing * 1e3,
                "turns": N,
                "shape": shape,
                "lead_style": lead_style,
                "lead_width_m": lead_w,
                "lead_width_mm": lead_w * 1e3,
                "port_width_m": port_w,
                "current_direction": cur_dir,
                "dot_polarity": dot_pol,
                "dot_marker": {
                    "x_m": ports[0]["terminal_m"][0] if ports else 0.0,
                    "y_m": ports[0]["terminal_m"][1] if ports else 0.0,
                    "x_mm": ports[0]["terminal_m"][0] * 1e3 if ports else 0.0,
                    "y_mm": ports[0]["terminal_m"][1] * 1e3 if ports else 0.0,
                    "polarity": dot_pol,
                    "marker": "filled_dot" if dot_pol > 0 else "hollow_dot",
                    "terminal": "inner",
                },
                "polygons": polygons,
                "ports": ports,
                "terminals": layer_terminals,
                "spiral": spiral_infos[0] if len(spiral_infos) == 1 else {"units": "SI", "per_post": spiral_infos},
                "leads": leads,
                "winding_copper_area_m2": wind_area if len(spiral_infos) == 1 else sum(s["winding_copper_area_m2"] for s in spiral_infos),
                "polygon_count": len(polygons),
                "bbox_m": layer_bbox,
                "units": "m",
            }
        )

    # --- core description (global bbox + per-post local elements) ---
    post_entries: list[dict[str, Any]] = []
    window_entries: list[dict[str, Any]] = []
    leg_entries: list[dict[str, Any]] = []
    for pidx, cx in enumerate(post_centers):
        escale = 1e3
        post_rect = {
            "x_min_m": cx - post_w / 2.0, "x_max_m": cx + post_w / 2.0,
            "y_min_m": -post_h / 2.0, "y_max_m": post_h / 2.0,
            "width_m": post_w, "height_m": post_h, "center_x_m": cx, "center_y_m": 0.0,
            "x_min_mm": (cx - post_w / 2.0) * escale, "x_max_mm": (cx + post_w / 2.0) * escale,
            "y_min_mm": -post_h / 2.0 * escale, "y_max_mm": post_h / 2.0 * escale,
            "width_mm": post_w * escale, "height_mm": post_h * escale,
            "area_m2": post_area if pidx == 0 else post_area,
            "index": pidx,
        }
        post_entries.append(post_rect)
        for wside, wx0, wx1 in (
            ("left", cx - post_w / 2.0 - win_w, cx - post_w / 2.0),
            ("right", cx + post_w / 2.0, cx + post_w / 2.0 + win_w),
        ):
            window_entries.append(
                {
                    "window_id": f"W{pidx + 1}{wside[0].upper()}",
                    "post_index": pidx,
                    "side": wside,
                    "x_min_m": wx0, "x_max_m": wx1,
                    "y_min_m": -post_h / 2.0, "y_max_m": post_h / 2.0,
                    "width_m": win_w, "height_m": post_h,
                    "area_m2": win_w * post_h,
                    "x_min_mm": wx0 * escale, "x_max_mm": wx1 * escale,
                }
            )
        for lside, lx0, lx1 in (
            ("left", cx - core_w / 2.0, cx - core_w / 2.0 + frame_m),
            ("right", cx + core_w / 2.0 - frame_m, cx + core_w / 2.0),
        ):
            leg_entries.append(
                {
                    "leg_id": f"L{pidx + 1}{lside[0].upper()}",
                    "post_index": pidx,
                    "side": lside,
                    "x_min_m": lx0, "x_max_m": lx1,
                    "y_min_m": -core_d / 2.0, "y_max_m": core_d / 2.0,
                    "width_m": lx1 - lx0, "height_m": core_d,
                }
            )
    outer_rect = {
        "x_min_m": core_x_min, "x_max_m": core_x_max,
        "y_min_m": core_y_min, "y_max_m": core_y_max,
        "width_m": global_core_w, "height_m": core_d,
        "x_min_mm": core_x_min * 1e3, "x_max_mm": core_x_max * 1e3,
        "y_min_mm": core_y_min * 1e3, "y_max_mm": core_y_max * 1e3,
        "width_mm": global_core_w * 1e3, "height_mm": core_d * 1e3,
    }
    yoke = {
        "side": "left",
        "thickness_m": frame_m,
        "rects_m": [
            {
                "x_min_m": cx - core_w / 2.0, "x_max_m": cx - core_w / 2.0 + frame_m,
                "y_min_m": -core_d / 2.0, "y_max_m": core_d / 2.0,
            }
            for cx in post_centers
        ],
        "note": "simplified teaching E-core representation: outer frame strips represent outer legs / yoke in the PCB plane",
    }
    core_entry = {
        "shape": core_in["shape"],
        "core_id": core_in["core_id"],
        "material": core_in["material"],
        "data_status": core_in["data_status"],
        "source": core_in["source"],
        "ae_m2": post_area if post_count == 1 else post_area,
        "ae_input_m2": ae,
        "aw_m2": win_w * post_h,
        "aw_input_m2": aw,
        "le_m": le,
        "ve_m3": ve,
        "gap_m": gap,
        "gap": {
            "length_m": gap,
            "length_mm": gap * 1e3,
            "location": "center_post",
            "z_center_m": 0.0,
            "between": ["post_top", "post_bottom"],
            "note": "teaching lumped center-post gap; not a mechanical tolerance or grinding spec",
        },
        "outer": outer_rect,
        "post": post_entries[0],
        "posts": post_entries,
        "post_count": post_count,
        "yoke": yoke,
        "legs": leg_entries,
        "windows": window_entries,
        "frame_thickness_m": frame_m,
        "winding_region_local": {
            "x_limit_m": core_w / 2.0 - frame_m - edge_clear,
            "y_limit_m": core_d / 2.0 - edge_clear,
            "inner_window_half_extents_m": [a_in, b_in],
            "inner_window_corner_radius_m": r_in,
            "copper_edge_clearance_m": edge_clear,
            "post_clearance_m": inner_clear,
        },
        "plate_thickness_schematic_m": _DEFAULT_CORE_PLATE_T,
        "core_height_m": None,
        "units": "m",
    }

    # --- vias & pads ---
    vias_list: list[dict[str, Any]] = []
    pads_list: list[dict[str, Any]] = []
    via_specs: list[ViaSpec] = []
    connected_layers = [f"L{i + 1}" for i in range(n_layers)]
    if via_cfg["layer_span"] is not None:
        span = [i for i in via_cfg["layer_span"] if 1 <= i <= n_layers]
        if len(span) != len(via_cfg["layer_span"]):
            warnings.append(
                f"vias.layers={via_cfg['layer_span']} exceeds stack layer count {n_layers}; clamped to valid layers"
            )
        if span:
            connected_layers = [f"L{i}" for i in sorted(set(span))]
        else:
            warnings.append("vias.layers did not select any valid layer; assumed all layers")
    via_barrel_len = via_cfg["barrel_length_cfg_m"] if via_cfg["barrel_length_cfg_m"] is not None else total_thickness
    if via_cfg["barrel_length_cfg_m"] is not None and via_cfg["barrel_length_cfg_m"] < total_thickness - 1e-9 and via_cfg["count"] > 0:
        warnings.append(
            f"vias.length_m={via_cfg['barrel_length_cfg_m'] * 1e3:.3f} mm is shorter than board stack {total_thickness * 1e3:.3f} mm"
        )

    if via_cfg["count"] > 0:
        fin = via_cfg["finished_diameter_m"]
        pad_d = via_cfg["pad_diameter_m"]
        ap_d = via_cfg["antipad_diameter_m"]
        if via_cfg["positions_m"] is not None:
            positions = list(via_cfg["positions_m"])
            via_source = "explicit_positions"
        else:
            rows, cols = via_cfg["rows"], via_cfg["cols"]
            px, py = via_cfg["pitch_x_m"], via_cfg["pitch_y_m"]
            origin_x = -(cols - 1) * px / 2.0
            origin_y = board_y_min + _DEFAULT_VIA_EDGE_MARGIN + ap_d / 2.0
            pattern = "staggered" if via_cfg["arrangement"] == "staggered" else "rect"
            spec = ViaArraySpec(
                array_id="VIA",
                n_rows=rows,
                n_cols=cols,
                pitch_x_m=px,
                pitch_y_m=py,
                finished_diameter_m=fin,
                plating_thickness_m=max(via_cfg["plating_m"], 1e-9),
                barrel_length_m=max(via_barrel_len, 1e-9),
                pattern=pattern,
                pad_diameter_m=pad_d,
                antipad_diameter_m=ap_d,
                connected_layers=tuple(connected_layers),
                origin_x_m=origin_x,
                origin_y_m=origin_y,
            )
            raw_vias = generate_via_array(spec)
            # trim if rows*cols > count (factor pair selection avoids this for integer count, but keep safe)
            raw_vias = raw_vias[: via_cfg["count"]]
            positions = [(v.x_m, v.y_m) for v in raw_vias]
            via_source = "auto_terminal_tab"
        for idx, (vx, vy) in enumerate(positions):
            vid = f"V{idx + 1}"
            vs = ViaSpec(
                via_id=vid,
                net="VIA_ARRAY" if via_cfg["positions_m"] is None else "VIA_EXPLICIT",
                x_m=vx,
                y_m=vy,
                finished_diameter_m=fin,
                plating_thickness_m=max(via_cfg["plating_m"], 1e-9),
                barrel_length_m=max(via_barrel_len, 1e-9),
                pad_diameter_m=pad_d,
                antipad_diameter_m=ap_d,
                connected_layers=list(connected_layers),
                row=idx // max(1, via_cfg["cols"]) if via_cfg["positions_m"] is None else 0,
                col=idx % max(1, via_cfg["cols"]) if via_cfg["positions_m"] is None else 0,
            )
            via_specs.append(vs)
            ventry = {
                "via_id": vid,
                "net": vs.net,
                "x_m": vx, "y_m": vy,
                "x_mm": vx * 1e3, "y_mm": vy * 1e3,
                "finished_diameter_m": fin,
                "finished_diameter_mm": fin * 1e3,
                "plating_thickness_m": via_cfg["plating_m"],
                "plating_m": via_cfg["plating_m"],
                "pad_diameter_m": pad_d,
                "pad_diameter_mm": pad_d * 1e3,
                "antipad_diameter_m": ap_d,
                "antipad_diameter_mm": ap_d * 1e3,
                "barrel_length_m": total_thickness,
                "configured_barrel_length_m": via_cfg["barrel_length_cfg_m"],
                "z_top_m": board_top_z,
                "z_bottom_m": board_bottom_z,
                "connected_layers": list(connected_layers),
                "row": vs.row,
                "col": vs.col,
                "type": via_cfg["types"],
                "placement": via_source,
            }
            vias_list.append(ventry)
            for lname in connected_layers:
                li_idx = int(lname[1:]) - 1 if lname.startswith("L") and lname[1:].isdigit() else 0
                winding_name = layers_names[li_idx]
                lz = layer_z[winding_name]
                pads_list.append(
                    {
                        "pad_id": f"{vid}-{lname}",
                        "via_id": vid,
                        "layer": lname,
                        "winding_layer": winding_name,
                        "x_m": vx, "y_m": vy,
                        "x_mm": vx * 1e3, "y_mm": vy * 1e3,
                        "diameter_m": pad_d,
                        "diameter_mm": pad_d * 1e3,
                        "antipad_diameter_m": ap_d,
                        "antipad_diameter_mm": ap_d * 1e3,
                        "z_m": lz["z"],
                        "thickness_m": lz["t"],
                        "net": vs.net,
                        "kind": "via_pad",
                    }
                )

    # --- stackup list ---
    stackup_layers = []
    for ly in layers_out:
        stackup_layers.append(
            {
                "name": ly["name"],
                "winding_layer": ly["winding_layer"],
                "side": ly["side"],
                "z_m": ly["z_m"],
                "z_top_m": ly["z_top_m"],
                "z_bottom_m": ly["z_bottom_m"],
                "thickness_m": ly["thickness_m"],
                "z_mm": ly["z_m"] * 1e3,
                "thickness_mm": ly["thickness_m"] * 1e3,
            }
        )

    # overall bbox
    all_x: list[float] = []
    all_y: list[float] = []
    for ly in layers_out:
        for poly in ly["polygons"]:
            for p in poly["points_m"]:
                all_x.append(p[0]); all_y.append(p[1])
    all_x.extend([board_x_min, board_x_max])
    all_y.extend([board_y_min, board_y_max])
    all_x.extend([core_x_min, core_x_max])
    all_y.extend([core_y_min, core_y_max])
    cu_z_min = min(lz["z_bottom"] for lz in layer_z.values())
    cu_z_max = max(lz["z_top"] for lz in layer_z.values())
    overall_bbox = {
        "x_min_m": min(all_x), "x_max_m": max(all_x),
        "y_min_m": min(all_y), "y_max_m": max(all_y),
        "z_min_m": board_bottom_z, "z_max_m": board_top_z,
        "width_m": max(all_x) - min(all_x),
        "depth_m": max(all_y) - min(all_y),
        "height_m": board_top_z - board_bottom_z,
    }
    overall_bbox_mm = {
        (k[:-2] + "_mm" if k.endswith("_m") else k + "_mm"): v * 1e3
        for k, v in overall_bbox.items()
    }

    board_entry = {
        "outline_m": board_outline,
        "outline_mm": [[x * 1e3, y * 1e3] for x, y in board_outline],
        "bbox_m": {
            "x_min_m": board_x_min, "x_max_m": board_x_max,
            "y_min_m": board_y_min, "y_max_m": board_y_max,
            "width_m": board_w, "depth_m": board_d,
        },
        "width_m": board_w, "depth_m": board_d,
        "width_mm": board_w * 1e3, "depth_mm": board_d * 1e3,
        "margin_m": board_margin,
        "terminal_tab_m": terminal_tab,
        "terminal_tab_mm": terminal_tab * 1e3,
        "area_m2": board_w * board_d,
        "shape": "rect",
    }

    result_meta = {
        "options_resolved": {
            "shape": shape,
            "lead_style": lead_style,
            "layers": n_layers,
            "sequence": winding["sequence"],
            "post_count": post_count,
            "post_aspect_ratio": aspect,
            "frame_m": frame_m,
            "spacing_m": spacing,
            "dielectric_thickness_m": diel,
            "inner_clearance_m": inner_clear,
            "edge_clearance_m": edge_clear,
            "lead_protrusion_m": lead_protrusion,
            "board_margin_m": board_margin,
            "terminal_tab_m": terminal_tab,
            "track_width_m": track_widths,
            "corner_radius_m": r_in if shape in ("rounded_rect", "circle", "racetrack") else 0.0,
            "clamp_track_width": clamp_track,
        },
        "corner_radius_detail": corner_detail,
        "assumptions_used": bool(assumptions),
        "via_specs": via_specs,
        "core_local": {
            "post_w": post_w, "post_h": post_h, "win_w": win_w, "frame_m": frame_m,
            "core_w": core_w, "core_d": core_d, "a_in": a_in, "b_in": b_in, "r_in": r_in,
            "post_area": post_area, "post_centers": post_centers, "core_w_local": core_w_local,
        },
        "computed": {
            "total_thickness_m": total_thickness,
            "board_top_z": board_top_z,
            "board_bottom_z": board_bottom_z,
            "track_widths": track_widths,
            "max_extent_m": max_extent,
            "clamped": clamped_layers,
        },
    }

    geometry = {
        "schema_version": SCHEMA_VERSION,
        "kind": GEOMETRY_KIND,
        "model_version": MODEL_VERSION,
        "hardware": HARDWARE_STATUS,
        "project_id": project.get("id") if isinstance(project, Mapping) else None,
        "project_name": project.get("name") if isinstance(project, Mapping) else None,
        "units": {
            "length": "m",
            "area": "m^2",
            "angle": "rad",
            "display": "mm",
            "note": "all primary coordinates SI metres; *_mm fields are presentation-only millimetres",
        },
        "coordinate_system": {
            "x": "board width direction (+x right)",
            "y": "board depth direction (+y up; lead-outs exit toward -y)",
            "z": "stackup direction (+z up; z=0 at board midplane)",
            "origin": "center post / core center at (0, 0); board z centered at 0",
        },
        "shape": shape,
        "layer_stack": {
            "layer_count": n_layers,
            "sequence": winding["sequence"],
            "winding_layers": list(layers_names),
            "layers_top_to_bottom": [ly["name"] for ly in layers_out],
            "copper_layers": stackup_layers,
            "dielectric_layers": dielectric_layers,
            "total_copper_thickness_m": total_cu,
            "total_dielectric_thickness_m": total_diel,
            "total_thickness_m": total_thickness,
            "total_thickness_mm": total_thickness * 1e3,
            "board_top_z_m": board_top_z,
            "board_bottom_z_m": board_bottom_z,
            "min_copper_spacing_m": winding["min_copper_spacing_m"],
            "min_copper_width_m": winding["min_copper_width_m"],
            "spacing_m": spacing,
            "dielectric_thickness_m": diel,
        },
        "stackup": {
            "layer_count": n_layers,
            "copper_layers": stackup_layers,
            "dielectric_layers": dielectric_layers,
            "total_thickness_m": total_thickness,
            "total_thickness_mm": total_thickness * 1e3,
            "board_top_z_m": board_top_z,
            "board_bottom_z_m": board_bottom_z,
        },
        "layers": layers_out,
        "vias": vias_list,
        "pads": pads_list,
        "ports": all_ports,
        "leads": all_leads,
        "terminals": all_terminals,
        "core": core_entry,
        "board": board_entry,
        "overall_bbox_m": overall_bbox,
        "overall_bbox_mm": overall_bbox_mm,
        "lead_style": lead_style,
        "assumptions": list(dict.fromkeys(assumptions)),
        "warnings": list(dict.fromkeys(warnings)),
    }
    return geometry, result_meta


# ---------------------------------------------------------------------------
# Post-build checks
# ---------------------------------------------------------------------------


def _run_geometry_checks(
    geometry: dict[str, Any],
    winding: dict[str, Any],
    core_in: dict[str, Any],
    via_cfg: dict[str, Any],
    meta: dict[str, Any],
    max_footprint_v: float | None,
    max_height_v: float | None,
    warnings: list[str],
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    layers = geometry["layers"]
    core = geometry["core"]
    board = geometry["board"]
    local = meta["core_local"]
    spacing = winding["spacing_m"]
    edge_clear = winding["edge_clearance_m"]
    inner_clear = winding["inner_clearance_m"]

    # 1. polygon self-intersection / simplicity
    bad_polys: list[str] = []
    n_polys = 0
    for ly in layers:
        for poly in ly["polygons"]:
            n_polys += 1
            pts = [(float(p[0]), float(p[1])) for p in poly["points_m"]]
            if len(pts) < 3:
                bad_polys.append(f"{poly['polygon_id']}: <3 vertices")
                continue
            if not all(math.isfinite(x) and math.isfinite(y) for x, y in pts):
                bad_polys.append(f"{poly['polygon_id']}: non-finite")
                continue
            area = shoelace_area(pts)
            if area <= 0.0:
                bad_polys.append(f"{poly['polygon_id']}: non-positive area")
                continue
            if not polygon_is_simple(pts, tol=1e-12):
                bad_polys.append(f"{poly['polygon_id']}: self-intersection")
    if bad_polys:
        checks.append(
            _check_result(
                "polygon_self_intersection", "polygon_self_intersection", "FAIL",
                "; ".join(bad_polys[:8]), ["SELF_INTERSECTION"], polygon_count=n_polys,
            )
        )
    else:
        checks.append(
            _check_result(
                "polygon_self_intersection", "polygon_self_intersection", "PASS",
                f"{n_polys} closed copper polygon(s) simple with positive area; no self-intersection",
                polygon_count=n_polys,
            )
        )

    # 1b. winding continuity: custom rounded spirals join rings with overlapping bridges
    continuity_issues: list[str] = []
    bridges_checked = 0
    for ly in layers:
        lname = ly["winding_layer"]
        by_post_rings: dict[int, list[dict[str, Any]]] = {}
        by_post_bridges: dict[int, list[dict[str, Any]]] = {}
        for poly in ly["polygons"]:
            if poly.get("kind") == "winding_ring":
                by_post_rings.setdefault(int(poly.get("post_index", 0)), []).append(poly)
            elif poly.get("kind") == "winding_bridge":
                by_post_bridges.setdefault(int(poly.get("post_index", 0)), []).append(poly)
        for pidx, rings in by_post_rings.items():
            rings = sorted(rings, key=lambda p: int(p["turn_index"]))
            bridges = sorted(by_post_bridges.get(pidx, []), key=lambda p: int(p.get("bridge_index", 0)))
            if len(rings) == 1:
                if bridges:
                    continuity_issues.append(f"{lname}-P{pidx + 1}: unexpected bridge on single-turn spiral")
                continue
            if len(bridges) != len(rings) - 1:
                continuity_issues.append(
                    f"{lname}-P{pidx + 1}: expected {len(rings) - 1} turn bridges, found {len(bridges)}"
                )
                continue
            for b in bridges:
                bridges_checked += 1
                conn = b.get("connects_turns") or [1, 2]
                k = int(conn[0]) - 1
                if k < 0 or k + 1 >= len(rings):
                    continuity_issues.append(f"{b['polygon_id']}: invalid connects_turns {conn}")
                    continue
                ra, rb = rings[k], rings[k + 1]
                pa = tuple(b["centerline_start_m"])
                pb = tuple(b["centerline_end_m"])
                if not _point_in_or_on_poly(pa, b["points_m"], tol=1e-9):
                    continuity_issues.append(f"{b['polygon_id']}: bridge does not reach ring {k + 1} end")
                if not _point_in_or_on_poly(pb, b["points_m"], tol=1e-9):
                    continuity_issues.append(f"{b['polygon_id']}: bridge does not reach ring {k + 2} start")
                if not _point_in_or_on_poly(pa, ra["points_m"], tol=1e-9):
                    continuity_issues.append(f"{b['polygon_id']}: start point not on ring {k + 1}")
                if not _point_in_or_on_poly(pb, rb["points_m"], tol=1e-9):
                    continuity_issues.append(f"{b['polygon_id']}: end point not on ring {k + 2}")
    if continuity_issues:
        checks.append(
            _check_result(
                "winding_continuity", "winding_continuity", "FAIL",
                "; ".join(continuity_issues[:8]), ["OPEN_WINDING_TURN"],
            )
        )
    else:
        checks.append(
            _check_result(
                "winding_continuity", "winding_continuity", "PASS",
                f"turn-to-turn continuity verified: {bridges_checked} bridge polygon(s) overlap adjacent ring ends; "
                "rectangular SpiralSpec turn polygons share validated junction seams",
                bridge_count=bridges_checked,
            )
        )

    # 2. copper width minimum
    widths = [ly["track_width_m"] for ly in layers]
    lead_widths = [ly["lead_width_m"] for ly in layers]
    min_width_obs = min(widths + lead_widths)
    min_width_rule = winding["min_copper_width_m"]
    if min_width_obs <= 0.0:
        checks.append(
            _check_result(
                "copper_width_min", "copper_width_min", "FAIL",
                f"non-positive copper width observed ({min_width_obs:.6g} m)", ["COPPER_WIDTH_NON_POSITIVE"],
                observed_m=min_width_obs, limit_m=min_width_rule,
            )
        )
    elif min_width_obs < min_width_rule - 1e-15:
        checks.append(
            _check_result(
                "copper_width_min", "copper_width_min", "WARN",
                f"minimum copper width {min_width_obs * 1e3:.3f} mm < research rule {min_width_rule * 1e3:.3f} mm",
                ["COPPER_WIDTH_BELOW_RECOMMENDED"], observed_m=min_width_obs, limit_m=min_width_rule,
            )
        )
    else:
        checks.append(
            _check_result(
                "copper_width_min", "copper_width_min", "PASS",
                f"minimum copper width {min_width_obs * 1e3:.3f} mm >= research rule {min_width_rule * 1e3:.3f} mm "
                f"(track widths {[round(w * 1e3, 3) for w in widths]} mm)",
                observed_m=min_width_obs, limit_m=min_width_rule,
            )
        )

    # 3. copper spacing (design + geometric verification)
    geom_spacings: list[float] = []
    spacing_issues: list[str] = []
    per_layer_spacing: dict[str, float] = {}
    for ly in layers:
        lname = ly["winding_layer"]
        posts_spacing: list[float] = []
        by_post: dict[int, list[dict[str, Any]]] = {}
        for poly in ly["polygons"]:
            if poly["kind"] in ("winding_turn", "winding_ring"):
                by_post.setdefault(int(poly.get("post_index", 0)), []).append(poly)
        for pidx, wp in by_post.items():
            if ly["shape"] in ("rect",) or (ly["shape"] == "rounded_rect" and local["r_in"] <= 1e-12):
                # SpiralSpec per-turn polygons share cut seams at adjacent turn junctions;
                # adjacent-turn spacing is enforced by SpiralSpec's non-overlap
                # construction.  Verify that non-adjacent turns (if any) do not approach
                # closer than expected; single-turn ribbon self-width is not a spacing.
                best = math.inf
                for i, pa in enumerate(wp):
                    for j in range(i + 2, len(wp)):
                        pb = wp[j]
                        best = min(best, _min_dist_poly_poly(pa["points_m"], pb["points_m"]))
                if math.isfinite(best):
                    posts_spacing.append(best)
            else:
                # Custom rounded/racetrack/circle spiral: one C-ring polygon per turn;
                # the geometrically exact inter-turn gap is the ring-to-ring distance.
                if len(wp) >= 2:
                    best = math.inf
                    for i in range(len(wp)):
                        for j in range(i + 1, len(wp)):
                            d = _min_dist_poly_poly(wp[i]["points_m"], wp[j]["points_m"])
                            best = min(best, d)
                    if math.isfinite(best):
                        posts_spacing.append(best)
        if posts_spacing:
            layer_geom = min(posts_spacing)
            per_layer_spacing[lname] = layer_geom
            geom_spacings.append(layer_geom)

    min_geom_spacing = min(geom_spacings) if geom_spacings else None
    # tolerance for arc chord discretization / miter joins
    geom_tol = max(3.0e-6, 0.03 * spacing)
    for lname, gs in per_layer_spacing.items():
        if gs < spacing - geom_tol:
            spacing_issues.append(
                f"layer {lname}: geometric spacing {gs * 1e3:.4f} mm < design spacing {spacing * 1e3:.4f} mm"
            )
    rule_sp = winding["min_copper_spacing_m"]
    if spacing_issues:
        checks.append(
            _check_result(
                "copper_spacing", "copper_spacing", "FAIL",
                "; ".join(spacing_issues), ["COPPER_SPACING_VIOLATION"],
                design_spacing_m=spacing, geometric_min_spacing_m=min_geom_spacing,
            )
        )
    elif spacing < rule_sp - 1e-15:
        geo_txt = f"; geometric min {min_geom_spacing * 1e3:.3f} mm" if min_geom_spacing is not None else ""
        checks.append(
            _check_result(
                "copper_spacing", "copper_spacing", "WARN",
                f"design turn spacing {spacing * 1e3:.3f} mm < research rule {rule_sp * 1e3:.3f} mm{geo_txt}",
                ["COPPER_SPACING_BELOW_RECOMMENDED"],
                design_spacing_m=spacing, geometric_min_spacing_m=min_geom_spacing,
            )
        )
    else:
        if min_geom_spacing is not None:
            if geometry["shape"] == "rect":
                geo_txt = (
                    f"; verified non-seam geometric min {min_geom_spacing * 1e3:.3f} mm "
                    "(shared turn-junction seams excluded, validated by SpiralSpec non-overlap construction)"
                )
            else:
                geo_txt = f"; verified ring-to-ring geometric min {min_geom_spacing * 1e3:.3f} mm"
        else:
            geo_txt = (
                "; no separable non-adjacent turn pair to measure for this layer count "
                "(single-turn custom ring or 1-2 turn SpiralSpec; adjacent-turn spacing enforced by construction)"
            )
        checks.append(
            _check_result(
                "copper_spacing", "copper_spacing", "PASS",
                f"design turn spacing {spacing * 1e3:.3f} mm >= research rule {rule_sp * 1e3:.3f} mm{geo_txt}",
                design_spacing_m=spacing, geometric_min_spacing_m=min_geom_spacing,
            )
        )

    # 4. copper-to-core / post / board clearance
    min_post_clear = math.inf
    min_outer_clear = math.inf
    outer_violations: list[str] = []
    clear_tol = max(2.5e-5, 0.05 * max(inner_clear, edge_clear))
    for ly in layers:
        lname = ly["winding_layer"]
        by_post: dict[int, list[dict[str, Any]]] = {}
        for poly in ly["polygons"]:
            by_post.setdefault(int(poly.get("post_index", 0)), []).append(poly)
        for pidx, polys in by_post.items():
            cx = local["post_centers"][pidx]
            post_rect = {
                "x_min_m": cx - local["post_w"] / 2.0, "x_max_m": cx + local["post_w"] / 2.0,
                "y_min_m": -local["post_h"] / 2.0, "y_max_m": local["post_h"] / 2.0,
            }
            x_lim = local["core_w"] / 2.0 - local["frame_m"] - edge_clear
            y_lim = local["core_d"] / 2.0 - edge_clear
            for poly in polys:
                pts = poly["points_m"]
                d_post = _min_dist_poly_rect(pts, post_rect)
                min_post_clear = min(min_post_clear, d_post)
                # copper edge limit is the core inner frame/window edge; margin to that edge must be >= edge_clear
                x_core_edge = local["core_w"] / 2.0 - local["frame_m"]
                y_core_edge = local["core_d"] / 2.0
                for x, y in pts:
                    dx = x_core_edge - abs(x - cx)
                    dy = y_core_edge - abs(y)
                    d_out = min(dx, dy)
                    min_outer_clear = min(min_outer_clear, d_out)
                    if d_out < edge_clear - clear_tol and d_out >= -clear_tol:
                        outer_violations.append(
                            f"{poly['polygon_id']} copper-to-core-window clearance {d_out * 1e3:.3f} mm < required {edge_clear * 1e3:.3f} mm"
                        )
                    elif d_out < -clear_tol:
                        outer_violations.append(
                            f"{poly['polygon_id']} point ({x * 1e3:.3f}, {y * 1e3:.3f}) mm crosses core window/frame edge by {-d_out * 1e3:.3f} mm"
                        )
    if min_post_clear < inner_clear - clear_tol:
        checks.append(
            _check_result(
                "copper_to_core_clearance", "copper_to_core_clearance", "FAIL",
                f"copper-to-post minimum clearance {min_post_clear * 1e3:.3f} mm < required {inner_clear * 1e3:.3f} mm",
                ["COPPER_POST_CLEARANCE"], observed_m=min_post_clear, limit_m=inner_clear,
            )
        )
    elif outer_violations:
        checks.append(
            _check_result(
                "copper_to_core_clearance", "copper_to_core_clearance", "FAIL",
                "; ".join(outer_violations[:6]), ["COPPER_OUTSIDE_CORE_WINDOW"],
                observed_m=min_outer_clear, limit_m=edge_clear,
            )
        )
    elif min_outer_clear < edge_clear - clear_tol or min_post_clear < inner_clear - clear_tol:
        checks.append(
            _check_result(
                "copper_to_core_clearance", "copper_to_core_clearance", "FAIL",
                f"copper clearance below requirement: post {min_post_clear * 1e3:.3f}/{inner_clear * 1e3:.3f} mm, "
                f"outer {min_outer_clear * 1e3:.3f}/{edge_clear * 1e3:.3f} mm",
                ["COPPER_TO_CORE_CLEARANCE"], observed_m=min(min_post_clear, min_outer_clear),
                limit_m=min(inner_clear, edge_clear),
            )
        )
    else:
        checks.append(
            _check_result(
                "copper_to_core_clearance", "copper_to_core_clearance", "PASS",
                f"min copper-to-post clearance {min_post_clear * 1e3:.3f} mm (req {inner_clear * 1e3:.3f} mm); "
                f"min copper-to-core-window clearance {min_outer_clear * 1e3:.3f} mm (req {edge_clear * 1e3:.3f} mm); "
                "no copper-core interference",
                observed_post_m=min_post_clear, observed_outer_m=min_outer_clear,
            )
        )

    # 5. interlayer dielectric / stackup integrity
    diel_layers = geometry["stackup"]["dielectric_layers"]
    stack_ok = True
    stack_issues: list[str] = []
    ordered = sorted(layers, key=lambda l: l["z_m"], reverse=True)
    for i, ly in enumerate(ordered):
        if ly["thickness_m"] <= 0.0:
            stack_ok = False
            stack_issues.append(f"layer {ly['name']} non-positive thickness")
        if i < len(ordered) - 1:
            nxt = ordered[i + 1]
            gap_z = ly["z_bottom_m"] - nxt["z_top_m"]
            if gap_z <= 0.0:
                stack_ok = False
                stack_issues.append(f"layer {ly['name']} overlaps or touches {nxt['name']}")
            else:
                filled = any(
                    abs(d["z_top_m"] - ly["z_bottom_m"]) <= 1e-12
                    and abs(d["z_bottom_m"] - nxt["z_top_m"]) <= 1e-12
                    and d["thickness_m"] > 0.0
                    for d in diel_layers
                )
                if not filled:
                    stack_ok = False
                    stack_issues.append(f"gap between {ly['name']} and {nxt['name']} not filled by dielectric")
    for d in diel_layers:
        if d["thickness_m"] <= 0.0:
            stack_ok = False
            stack_issues.append(f"dielectric {d['name']} non-positive thickness")
    if stack_ok:
        checks.append(
            _check_result(
                "interlayer_clearance", "interlayer_clearance", "PASS",
                f"{len(layers)} copper layers separated by {len(diel_layers)} dielectric layer(s) of "
                f"{winding['dielectric_m'] * 1e3:.3f} mm; no z overlap; stack height {geometry['stackup']['total_thickness_m'] * 1e3:.3f} mm",
            )
        )
    else:
        checks.append(
            _check_result(
                "interlayer_clearance", "interlayer_clearance", "FAIL",
                "; ".join(stack_issues), ["INTERLAYER_INTERFERENCE"],
            )
        )

    # 6. ports validity & connectivity
    ports = geometry["ports"]
    expected_ports = 2 * len(layers) * int(core["post_count"])
    port_issues: list[str] = []
    bx0, bx1 = board["bbox_m"]["x_min_m"], board["bbox_m"]["x_max_m"]
    by0, by1 = board["bbox_m"]["y_min_m"], board["bbox_m"]["y_max_m"]
    if len(ports) != expected_ports:
        port_issues.append(f"expected {expected_ports} ports, found {len(ports)}")
    for port in ports:
        x, y = port["x_m"], port["y_m"]
        if not (math.isfinite(x) and math.isfinite(y)):
            port_issues.append(f"{port['port_id']}: non-finite coordinates")
        elif not (bx0 - 1e-12 <= x <= bx1 + 1e-12 and by0 - 1e-12 <= y <= by1 + 1e-12):
            port_issues.append(f"{port['port_id']}: outside board outline")
    if port_issues:
        checks.append(
            _check_result("ports_valid", "ports_valid", "FAIL", "; ".join(port_issues[:8]), ["OPEN_PORT"])
        )
    else:
        checks.append(
            _check_result(
                "ports_valid", "ports_valid", "PASS",
                f"{len(ports)} ports ({2 * int(core['post_count'])} per layer) finite and inside board outline",
                port_count=len(ports),
            )
        )
    # connectivity
    conn_issues: list[str] = []
    for ly in layers:
        lname = ly["winding_layer"]
        wpolys = [poly for poly in ly["polygons"] if poly["role"] == "winding"]
        lpolys = [poly for poly in ly["polygons"] if poly["role"] == "lead"]
        for t in ly["terminals"]:
            pidx = int(t["post_index"])
            own = [poly for poly in wpolys if int(poly.get("post_index", 0)) == pidx]
            for tkind in ("inner", "outer"):
                tx, ty = t[f"{tkind}_m"]
                if not any(_point_in_or_on_poly((tx, ty), poly["points_m"]) for poly in own):
                    conn_issues.append(f"{lname}-P{pidx + 1}-{tkind}: terminal not on winding copper (open)")
        for port in ly["ports"]:
            pidx = int(port["post_index"])
            tx, ty = port["terminal_m"]
            px, py = port["x_m"], port["y_m"]
            if port.get("has_same_layer_lead"):
                own_leads = [
                    poly for poly in lpolys
                    if int(poly.get("post_index", 0)) == pidx and poly.get("terminal") == port["terminal"]
                ]
                if not own_leads:
                    conn_issues.append(f"{port['port_id']}: lead polygon missing")
                    continue
                lead_pts = own_leads[0]["points_m"]
                if not _point_in_or_on_poly((tx, ty), lead_pts):
                    conn_issues.append(f"{port['port_id']}: lead not connected to terminal")
                if not _point_in_or_on_poly((px, py), lead_pts):
                    conn_issues.append(f"{port['port_id']}: port not on lead polygon")
            else:
                if math.hypot(px - tx, py - ty) > 1e-9:
                    conn_issues.append(f"{port['port_id']}: port displaced from terminal without lead")
    if conn_issues:
        checks.append(
            _check_result("ports_connected", "ports_connected", "FAIL", "; ".join(conn_issues[:8]), ["PORT_OPEN"])
        )
    else:
        detail = (
            "every layer/post has inner+outer ports; outer terminals have connected lead-outs; "
            "single-turn inner terminals exit through the spiral opening; multi-turn inner terminals are pad/via landing ports "
            "(same-layer escape blocked by outer turns)"
        )
        checks.append(_check_result("ports_connected", "ports_connected", "PASS", detail))

    # 7. lead clearance: lead polygons vs unrelated-post copper and other leads on the same layer.
    # A lead intentionally overlaps its own terminal copper (same post/net); adjacent turn seams are
    # validated by the spiral generator and copper_spacing check.
    lead_issues: list[str] = []
    lead_min_clear = math.inf
    for ly in layers:
        wp = [poly for poly in ly["polygons"] if poly["role"] == "winding"]
        lp = [poly for poly in ly["polygons"] if poly["role"] == "lead"]
        for lead in lp:
            pts = lead["points_m"]
            pidx = int(lead.get("post_index", 0))
            for poly in wp:
                if int(poly.get("post_index", 0)) == pidx:
                    continue
                d = _min_dist_poly_poly(pts, poly["points_m"])
                lead_min_clear = min(lead_min_clear, d)
                if d < spacing - 1e-9 or _poly_overlap_interior(pts, poly["points_m"]):
                    lead_issues.append(
                        f"{lead['polygon_id']} too close to/overlaps {poly['polygon_id']} ({d * 1e3:.3f} mm < {spacing * 1e3:.3f} mm)"
                    )
            for other in lp:
                if other is lead:
                    continue
                d = _min_dist_poly_poly(pts, other["points_m"])
                lead_min_clear = min(lead_min_clear, d)
                if d < spacing - 1e-9 or _poly_overlap_interior(pts, other["points_m"], skip_touch=False):
                    lead_issues.append(
                        f"{lead['polygon_id']} too close to/overlaps {other['polygon_id']} ({d * 1e3:.3f} mm < {spacing * 1e3:.3f} mm)"
                    )
    n_leads_total = sum(1 for ly in layers for poly in ly["polygons"] if poly["role"] == "lead")
    if lead_issues:
        checks.append(
            _check_result("lead_clearance", "lead_clearance", "FAIL", "; ".join(lead_issues[:8]), ["LEAD_CLEARANCE"])
        )
    else:
        if math.isfinite(lead_min_clear):
            detail = (
                f"{n_leads_total} lead polygon(s) clear of unrelated-post copper and other leads; "
                f"min unrelated clearance {lead_min_clear * 1e3:.3f} mm >= turn spacing {spacing * 1e3:.3f} mm"
            )
        else:
            detail = (
                f"{n_leads_total} lead polygon(s) attached to own terminal copper; no unrelated copper/leads on same layer"
            )
        checks.append(
            _check_result(
                "lead_clearance", "lead_clearance", "PASS", detail,
                observed_m=None if not math.isfinite(lead_min_clear) else lead_min_clear,
            )
        )

    # 8. via checks
    vias = geometry["vias"]
    via_specs: list[ViaSpec] = meta.get("via_specs", [])
    if not vias:
        checks.append(_check_result("via_config_valid", "via_config_valid", "PASS", "no vias configured"))
        checks.append(_check_result("via_array_spacing", "via_array_spacing", "PASS", "no vias configured"))
        checks.append(_check_result("via_board_bounds", "via_board_bounds", "PASS", "no vias configured"))
        checks.append(_check_result("via_to_copper_clearance", "via_to_copper_clearance", "PASS", "no vias configured"))
        checks.append(_check_result("via_to_core_clearance", "via_to_core_clearance", "PASS", "no vias configured"))
    else:
        checks.append(
            _check_result(
                "via_config_valid", "via_config_valid", "PASS",
                f"{len(vias)} via(s): finished {via_cfg['finished_diameter_m'] * 1e3:.3f} mm, pad {via_cfg['pad_diameter_m'] * 1e3:.3f} mm, "
                f"antipad {via_cfg['antipad_diameter_m'] * 1e3:.3f} mm, " + ", ".join(f"({v['x_mm']:.3f},{v['y_mm']:.3f}) mm" for v in vias[:8]),
            )
        )
        min_board_edge = _DEFAULT_MIN_BOARD_EDGE
        violations = check_via_layout(
            via_specs,
            min_hole_to_hole_m=0.25e-3,
            min_pad_to_pad_m=0.20e-3,
            min_antipad_web_m=0.15e-3,
            board_outline_m=[(p[0], p[1]) for p in board["outline_m"]],
            min_board_edge_clearance_m=min_board_edge,
        )
        spacing_viol = [v for v in violations if v["rule"] in ("hole_to_hole", "pad_to_pad", "antipad_web", "pad_lt_hole", "antipad_lt_pad")]
        edge_viol = [v for v in violations if v["rule"] == "board_edge_clearance"]
        if spacing_viol:
            checks.append(
                _check_result(
                    "via_array_spacing", "via_array_spacing", "FAIL",
                    "; ".join(f"{v['rule']} {v['vias']}: {v['observed_m'] * 1e3:.3f} mm < {v['limit_m'] * 1e3:.3f} mm" for v in spacing_viol[:6]),
                    sorted({v["rule"] for v in spacing_viol}),
                )
            )
        else:
            checks.append(
                _check_result(
                    "via_array_spacing", "via_array_spacing", "PASS",
                    "via hole-to-hole, pad-to-pad and antipad webs meet research rules",
                )
            )
        # explicit bounds check
        bound_issues: list[str] = []
        for v in vias:
            r = v["antipad_diameter_m"] / 2.0
            if not (bx0 - 1e-12 <= v["x_m"] and v["x_m"] <= bx1 + 1e-12 and by0 - 1e-12 <= v["y_m"] and v["y_m"] <= by1 + 1e-12):
                bound_issues.append(f"{v['via_id']} centre ({v['x_mm']:.3f}, {v['y_mm']:.3f}) mm is outside the board outline")
            elif v["x_m"] - r < bx0 - 1e-12 or v["x_m"] + r > bx1 + 1e-12 or v["y_m"] - r < by0 - 1e-12 or v["y_m"] + r > by1 + 1e-12:
                bound_issues.append(f"{v['via_id']} antipad extends outside the board outline")
        for v in edge_viol:
            bound_issues.append(f"board_edge_clearance {v['vias']}: {v['observed_m'] * 1e3:.3f} mm < {v['limit_m'] * 1e3:.3f} mm")
        if bound_issues:
            checks.append(
                _check_result("via_board_bounds", "via_board_bounds", "FAIL", "; ".join(bound_issues[:8]), ["VIA_OUT_OF_BOUNDS", "VIA_BOARD_EDGE_CLEARANCE"])
            )
        else:
            checks.append(
                _check_result("via_board_bounds", "via_board_bounds", "PASS", "all vias and antipads inside board; board-edge clearance met")
            )
        # via-to-copper clearance (antipad edge to all copper polygons on all layers)
        via_clear_req = _DEFAULT_VIA_TO_COPPER
        min_via_cu = math.inf
        worst_via_cu = ""
        for v in vias:
            r = v["antipad_diameter_m"] / 2.0
            vpt = (v["x_m"], v["y_m"])
            for ly in layers:
                for poly in ly["polygons"]:
                    pp = [(float(p[0]), float(p[1])) for p in poly["points_m"]]
                    if point_in_polygon(vpt, pp, include_boundary=True, tol=1e-12):
                        d = -r
                    else:
                        d = _min_dist_point_poly(vpt, poly["points_m"]) - r
                    if d < min_via_cu:
                        min_via_cu = d
                        worst_via_cu = f"{v['via_id']}-{poly['polygon_id']}"
        if min_via_cu < via_clear_req - 1e-9:
            checks.append(
                _check_result(
                    "via_to_copper_clearance", "via_to_copper_clearance", "FAIL",
                    f"via-to-copper clearance {min_via_cu * 1e3:.3f} mm < required {via_clear_req * 1e3:.3f} mm ({worst_via_cu})",
                    ["VIA_TO_COPPER_CLEARANCE"], observed_m=min_via_cu, limit_m=via_clear_req,
                )
            )
        else:
            checks.append(
                _check_result(
                    "via_to_copper_clearance", "via_to_copper_clearance", "PASS",
                    f"min via antipad-to-copper clearance {min_via_cu * 1e3:.3f} mm >= required {via_clear_req * 1e3:.3f} mm ({worst_via_cu})",
                    observed_m=min_via_cu, limit_m=via_clear_req,
                )
            )
        # via-to-core clearance: distance to post rects and frame/leg strips; if outside core outer rect, distance to outer rect
        via_core_req = _DEFAULT_VIA_TO_CORE
        min_via_core = math.inf
        worst_via_core = ""
        outer_rect = {
            "x_min_m": core["outer"]["x_min_m"], "x_max_m": core["outer"]["x_max_m"],
            "y_min_m": core["outer"]["y_min_m"], "y_max_m": core["outer"]["y_max_m"],
        }
        solid_rects: list[dict[str, float]] = []
        for entry in core["posts"]:
            solid_rects.append({"x_min_m": entry["x_min_m"], "x_max_m": entry["x_max_m"], "y_min_m": entry["y_min_m"], "y_max_m": entry["y_max_m"]})
        for entry in core["legs"]:
            solid_rects.append({"x_min_m": entry["x_min_m"], "x_max_m": entry["x_max_m"], "y_min_m": entry["y_min_m"], "y_max_m": entry["y_max_m"]})
        for v in vias:
            r = v["antipad_diameter_m"] / 2.0
            pt = (v["x_m"], v["y_m"])
            inside_outer = outer_rect["x_min_m"] <= pt[0] <= outer_rect["x_max_m"] and outer_rect["y_min_m"] <= pt[1] <= outer_rect["y_max_m"]
            d_solid = math.inf
            for rect in solid_rects:
                if rect["x_min_m"] <= pt[0] <= rect["x_max_m"] and rect["y_min_m"] <= pt[1] <= rect["y_max_m"]:
                    d_solid = min(d_solid, -(min(pt[0] - rect["x_min_m"], rect["x_max_m"] - pt[0], pt[1] - rect["y_min_m"], rect["y_max_m"] - pt[1])))
                else:
                    d_solid = min(d_solid, _min_dist_point_rect(pt, rect))
            if not inside_outer:
                d_outer = _min_dist_point_rect(pt, outer_rect)
                d = min(d_solid, d_outer) - r
            else:
                d = d_solid - r
            if d < min_via_core:
                min_via_core = d
                worst_via_core = v["via_id"]
        if min_via_core < via_core_req - 1e-9:
            checks.append(
                _check_result(
                    "via_to_core_clearance", "via_to_core_clearance", "FAIL",
                    f"via-to-core clearance {min_via_core * 1e3:.3f} mm < required {via_core_req * 1e3:.3f} mm ({worst_via_core})",
                    ["VIA_TO_CORE_CLEARANCE"], observed_m=min_via_core, limit_m=via_core_req,
                )
            )
        else:
            checks.append(
                _check_result(
                    "via_to_core_clearance", "via_to_core_clearance", "PASS",
                    f"min via antipad-to-core clearance {min_via_core * 1e3:.3f} mm >= required {via_core_req * 1e3:.3f} mm ({worst_via_core})",
                    observed_m=min_via_core, limit_m=via_core_req,
                )
            )

    # 9. footprint / height constraints
    board_w = board["width_m"]
    board_d = board["depth_m"]
    footprint_max = max(board_w, board_d)
    if max_footprint_v is not None:
        if footprint_max > max_footprint_v + 1e-9:
            checks.append(
                _check_result(
                    "footprint_constraint", "footprint_constraint", "WARN",
                    f"board footprint {board_w * 1e3:.3f} x {board_d * 1e3:.3f} mm exceeds max_footprint_m={max_footprint_v * 1e3:.3f} mm",
                    ["FOOTPRINT_EXCEEDED"], observed_m=footprint_max, limit_m=max_footprint_v,
                )
            )
        else:
            checks.append(
                _check_result(
                    "footprint_constraint", "footprint_constraint", "PASS",
                    f"board footprint {board_w * 1e3:.3f} x {board_d * 1e3:.3f} mm <= max_footprint_m={max_footprint_v * 1e3:.3f} mm",
                    observed_m=footprint_max, limit_m=max_footprint_v,
                )
            )
    else:
        checks.append(
            _check_result(
                "footprint_constraint", "footprint_constraint", "PASS",
                f"no max_footprint_m constraint provided; board footprint {board_w * 1e3:.3f} x {board_d * 1e3:.3f} mm",
                observed_m=footprint_max,
            )
        )
    height_total = geometry["stackup"]["total_thickness_m"]
    if max_height_v is not None:
        if height_total > max_height_v + 1e-9:
            checks.append(
                _check_result(
                    "height_constraint", "height_constraint", "WARN",
                    f"PCB stack height {height_total * 1e3:.3f} mm exceeds max_height_m={max_height_v * 1e3:.3f} mm",
                    ["HEIGHT_EXCEEDED"], observed_m=height_total, limit_m=max_height_v,
                )
            )
        else:
            checks.append(
                _check_result(
                    "height_constraint", "height_constraint", "PASS",
                    f"PCB stack height {height_total * 1e3:.3f} mm <= max_height_m={max_height_v * 1e3:.3f} mm "
                    "(core half-height not modelled; stack only)",
                    observed_m=height_total, limit_m=max_height_v,
                )
            )
    else:
        checks.append(
            _check_result(
                "height_constraint", "height_constraint", "PASS",
                f"no max_height_m constraint provided; PCB stack height {height_total * 1e3:.3f} mm",
                observed_m=height_total,
            )
        )

    # 10. assumptions / clamping warnings (WARN checks so status reflects them)
    assumptions_used = bool(meta.get("assumptions_used"))
    teaching_core = core.get("data_status") == "TEACHING_EXAMPLE_ASSUMPTION"
    if assumptions_used or teaching_core:
        codes = []
        if teaching_core:
            codes.append("TEACHING_EXAMPLE_ASSUMPTION")
        if assumptions_used:
            codes.append("DEFAULT_ASSUMPTIONS_APPLIED")
        checks.append(
            _check_result(
                "core_geometry_assumptions", "core_geometry_assumptions", "WARN",
                "geometry derived with explicit defaults/teaching assumptions (core dimensions from Ae/Aw, track-width fit, "
                "lead/via defaults, etc.); see result.assumptions and result.warnings; NOT vendor datasheet geometry",
                codes,
            )
        )
    else:
        checks.append(
            _check_result(
                "core_geometry_assumptions", "core_geometry_assumptions", "PASS",
                "explicit core/winding dimensions used without default assumptions",
            )
        )
    return checks


# ---------------------------------------------------------------------------
# Export helpers: files, SVG, PNG, OBJ, CSV
# ---------------------------------------------------------------------------


def _export_files(
    geometry: dict[str, Any],
    checks: list[dict[str, Any]],
    out_dir: str | Path,
    svg_top: str,
    svg_cross: str,
    previews: dict[str, Any],
    warnings: list[str],
) -> dict[str, Any]:
    out = Path(out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    out_abs = out.resolve()
    files: dict[str, Any] = {"out_dir": str(out_abs), "relative": {}, "sha256": {}, "bytes": {}}

    def write_text(name: str, text: str) -> str:
        p = out_abs / name
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        data = text.encode("utf-8")
        files["relative"][name] = name
        files["sha256"][name] = _sha256_bytes(data)
        files["bytes"][name] = len(data)
        return str(p)

    geometry_text = json.dumps(geometry, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    files["geometry_json"] = write_text("geometry.json", geometry_text)
    files["layers_top_svg"] = write_text("layers_top.svg", svg_top)
    files["cross_section_svg"] = write_text("cross_section.svg", svg_cross)
    files["model_obj"] = write_text("model.obj", _render_obj(geometry))

    png_path = out_abs / "preview.png"
    rendered = _render_preview_png(geometry, png_path)
    if rendered is not None:
        data = png_path.read_bytes()
        files["preview_png"] = str(png_path)
        files["relative"]["preview.png"] = "preview.png"
        files["sha256"]["preview.png"] = _sha256_bytes(data)
        files["bytes"]["preview.png"] = len(data)
        previews["preview_png"] = str(png_path)
    else:
        files["preview_png"] = None
        previews["preview_png"] = None
        warnings.append("matplotlib unavailable or preview render failed; preview.png not generated (SVG exports are complete)")
    previews["layers_top_svg"] = files["layers_top_svg"]
    previews["cross_section_svg"] = files["cross_section_svg"]
    # relative paths from cwd (best effort) for convenience
    rel_cwd: dict[str, str] = {}
    cwd = Path.cwd()
    for key, val in files.items():
        if isinstance(val, str) and key not in ("out_dir", "relative", "sha256", "bytes"):
            try:
                rel_cwd[key] = os.path.relpath(val, cwd)
            except ValueError:
                rel_cwd[key] = val
    files["paths_abs"] = {k: v for k, v in files.items() if isinstance(v, str) and k != "out_dir"}
    files["paths_rel_cwd"] = rel_cwd
    return files


def _render_checks_csv(checks: Sequence[Mapping[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["id", "name", "status", "codes", "detail"])
    for c in checks:
        writer.writerow([c.get("id", ""), c.get("name", ""), c.get("status", ""), "|".join(c.get("codes", [])), c.get("detail", "")])
    return buf.getvalue()


def _esc(text: Any) -> str:
    s = str(text)
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _svg_panel_transform(bbox: Mapping[str, float], panel_w: float, panel_h: float, pad: float = 22.0):
    xmin, xmax = bbox["x_min_mm"], bbox["x_max_mm"]
    ymin, ymax = bbox["y_min_mm"], bbox["y_max_mm"]
    bw = max(xmax - xmin, 1e-6)
    bh = max(ymax - ymin, 1e-6)
    scale = min((panel_w - 2 * pad) / bw, (panel_h - 2 * pad) / bh)
    ox = pad + 0.5 * ((panel_w - 2 * pad) - bw * scale)
    oy = pad + 0.5 * ((panel_h - 2 * pad) - bh * scale)
    return xmin, ymax, scale, ox, oy


def _svg_poly_points(points_mm: Sequence[Sequence[float]], tf) -> str:
    xmin, ymax, scale, ox, oy = tf
    return " ".join(f"{ox + (x - xmin) * scale:.2f},{oy + (ymax - y) * scale:.2f}" for x, y in points_mm)


def _svg_rect_coords(rect_m: Mapping[str, float], tf) -> tuple[float, float, float, float]:
    xmin, ymax, scale, ox, oy = tf
    x0 = ox + (rect_m["x_min_m"] * 1e3 - xmin) * scale
    x1 = ox + (rect_m["x_max_m"] * 1e3 - xmin) * scale
    y0 = oy + (ymax - rect_m["y_max_m"] * 1e3) * scale
    y1 = oy + (ymax - rect_m["y_min_m"] * 1e3) * scale
    return x0, y0, x1 - x0, y1 - y0


def _side_color(side: str) -> str:
    if side == "primary":
        return "#d97706"
    if side == "secondary":
        return "#2563eb"
    if side == "auxiliary":
        return "#059669"
    return "#6b7280"


def _layer_palette(idx: int) -> str:
    colors = ["#d97706", "#2563eb", "#059669", "#dc2626", "#7c3aed", "#0891b2", "#ca8a04", "#be185d"]
    return colors[idx % len(colors)]


def _dim_line(x1: float, y1: float, x2: float, y2: float, label: str, *, vertical: bool = False, color: str = "#111827") -> str:
    out = [
        f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="1.1"/>'
    ]
    # end ticks
    if vertical:
        out.append(f'<line x1="{x1 - 4:.2f}" y1="{y1:.2f}" x2="{x1 + 4:.2f}" y2="{y1:.2f}" stroke="{color}" stroke-width="1.1"/>')
        out.append(f'<line x1="{x2 - 4:.2f}" y1="{y2:.2f}" x2="{x2 + 4:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="1.1"/>')
        out.append(
            f'<text x="{(x1 + x2) / 2 + 6:.2f}" y="{(y1 + y2) / 2:.2f}" font-family="Arial, Helvetica, sans-serif" '
            f'font-size="11" fill="{color}" transform="rotate(-90 {(x1 + x2) / 2 + 6:.2f} {(y1 + y2) / 2:.2f})" text-anchor="middle">{_esc(label)}</text>'
        )
    else:
        out.append(f'<line x1="{x1:.2f}" y1="{y1 - 4:.2f}" x2="{x1:.2f}" y2="{y1 + 4:.2f}" stroke="{color}" stroke-width="1.1"/>')
        out.append(f'<line x1="{x2:.2f}" y1="{y2 - 4:.2f}" x2="{x2:.2f}" y2="{y2 + 4:.2f}" stroke="{color}" stroke-width="1.1"/>')
        out.append(
            f'<text x="{(x1 + x2) / 2:.2f}" y="{(y1 + y2) / 2 - 5:.2f}" font-family="Arial, Helvetica, sans-serif" '
            f'font-size="11" fill="{color}" text-anchor="middle">{_esc(label)}</text>'
        )
    return "\n".join(out)


def _render_layers_top_svg(geometry: dict[str, Any]) -> str:
    layers = geometry["layers"]
    core = geometry["core"]
    board = geometry["board"]
    vias = geometry["vias"]
    n = len(layers)
    cols = 2 if n <= 4 else (3 if n <= 9 else 4)
    rows = int(math.ceil(n / cols))
    panel_w, panel_h = 520.0, 470.0
    margin = 26.0
    header_h = 86.0
    grid_h = rows * panel_h
    overlay_h = 520.0
    width = margin * 2 + cols * panel_w
    height = header_h + grid_h + overlay_h + margin * 2 + 34.0

    b = board["bbox_m"]
    pad_m = 1.2e-3
    view_bbox_mm = {
        "x_min_mm": b["x_min_m"] * 1e3 - pad_m * 1e3,
        "x_max_mm": b["x_max_m"] * 1e3 + pad_m * 1e3,
        "y_min_mm": b["y_min_m"] * 1e3 - pad_m * 1e3,
        "y_max_mm": b["y_max_m"] * 1e3 + pad_m * 1e3,
    }
    out: list[str] = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>')
    out.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" viewBox="0 0 {width:.0f} {height:.0f}" '
        f'font-family="Arial, Helvetica, sans-serif">'
    )
    out.append(
        '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
        '<line x1="0" y1="0" x2="0" y2="6" stroke="#9ca3af" stroke-width="2"/></pattern></defs>'
    )
    out.append(f'<rect x="0" y="0" width="{width:.0f}" height="{height:.0f}" fill="#ffffff"/>')
    out.append(f'<rect x="0" y="0" width="{width:.0f}" height="{header_h:.0f}" fill="#0f172a"/>')
    out.append(f'<text x="{margin:.0f}" y="28" font-size="20" font-weight="bold" fill="#f8fafc">PCB Winding Geometry - Top View (layers)</text>')
    out.append(
        f'<text x="{margin:.0f}" y="50" font-size="12" fill="#cbd5e1">Project: {_esc(geometry.get("project_id") or "-")} | '
        f'shape={_esc(geometry["shape"])} | {n} layer(s) {_esc(geometry["layer_stack"]["sequence"])} | '
        f'board {board["width_m"] * 1e3:.2f} x {board["depth_m"] * 1e3:.2f} mm | stack {geometry["stackup"]["total_thickness_m"] * 1e3:.3f} mm</text>'
    )
    out.append(
        f'<text x="{margin:.0f}" y="70" font-size="12" font-weight="bold" fill="#fca5a5">RESEARCH / TEACHING ONLY - NOT A FABRICATION DRAWING - HARDWARE NOT_RELEASED</text>'
    )

    def draw_common(tf, *, show_ports: bool, layer: dict[str, Any] | None, overlay: bool) -> list[str]:
        parts: list[str] = []
        # board outline
        x0, y0, rw, rh = _svg_rect_coords(
            {
                "x_min_m": b["x_min_m"], "x_max_m": b["x_max_m"],
                "y_min_m": b["y_min_m"], "y_max_m": b["y_max_m"],
            },
            tf,
        )
        parts.append(f'<rect x="{x0:.2f}" y="{y0:.2f}" width="{rw:.2f}" height="{rh:.2f}" fill="#fffdf7" stroke="#111827" stroke-width="2"/>')
        # core outer
        cx0, cy0, cw, ch = _svg_rect_coords(core["outer"], tf)
        parts.append(f'<rect x="{cx0:.2f}" y="{cy0:.2f}" width="{cw:.2f}" height="{ch:.2f}" fill="none" stroke="#6b7280" stroke-width="1.6" stroke-dasharray="7 4"/>')
        # post(s)
        for post in core["posts"]:
            px, py, pw, ph = _svg_rect_coords(post, tf)
            parts.append(f'<rect x="{px:.2f}" y="{py:.2f}" width="{pw:.2f}" height="{ph:.2f}" fill="#e5e7eb" fill-opacity="0.75" stroke="#374151" stroke-width="1.4"/>')
        # windows
        for win in core["windows"]:
            wx, wy, ww, wh = _svg_rect_coords(win, tf)
            parts.append(f'<rect x="{wx:.2f}" y="{wy:.2f}" width="{ww:.2f}" height="{wh:.2f}" fill="none" stroke="#9ca3af" stroke-width="0.9" stroke-dasharray="3 3"/>')
        # legs/frame
        for leg in core["legs"]:
            lx, ly, lw, lh = _svg_rect_coords(leg, tf)
            parts.append(f'<rect x="{lx:.2f}" y="{ly:.2f}" width="{lw:.2f}" height="{lh:.2f}" fill="url(#hatch)" stroke="#4b5563" stroke-width="0.8"/>')
        # vias
        xmin, ymax, scale, ox, oy = tf
        for v in vias:
            vxp = ox + (v["x_mm"] - xmin) * scale
            vyp = oy + (ymax - v["y_mm"]) * scale
            rap = v["antipad_diameter_m"] * 0.5e3 * scale
            rpad = v["pad_diameter_m"] * 0.5e3 * scale
            rfin = v["finished_diameter_m"] * 0.5e3 * scale
            parts.append(f'<circle cx="{vxp:.2f}" cy="{vyp:.2f}" r="{rap:.2f}" fill="#dbeafe" stroke="#93c5fd" stroke-width="0.8"/>')
            parts.append(f'<circle cx="{vxp:.2f}" cy="{vyp:.2f}" r="{rpad:.2f}" fill="#f59e0b" stroke="#92400e" stroke-width="0.7"/>')
            parts.append(f'<circle cx="{vxp:.2f}" cy="{vyp:.2f}" r="{rfin:.2f}" fill="#ffffff" stroke="#111827" stroke-width="0.8"/>')
        if overlay:
            # draw all layers in stack colours with some transparency
            for idx, ly in enumerate(layers):
                col = _layer_palette(idx)
                for poly in ly["polygons"]:
                    pts = _svg_poly_points(poly["points_mm"], tf)
                    parts.append(f'<polygon points="{pts}" fill="{col}" fill-opacity="0.34" stroke="{col}" stroke-width="0.8"/>')
        elif layer is not None:
            col = _side_color(layer["side"])
            for poly in layer["polygons"]:
                pts = _svg_poly_points(poly["points_mm"], tf)
                parts.append(f'<polygon points="{pts}" fill="{col}" fill-opacity="0.68" stroke="#1f2937" stroke-width="0.7"/>')
            # dot marker
            dm = layer["dot_marker"]
            dxp = ox + (dm["x_mm"] - xmin) * scale
            dyp = oy + (ymax - dm["y_mm"]) * scale
            if dm["polarity"] > 0:
                parts.append(f'<circle cx="{dxp:.2f}" cy="{dyp - 10:.2f}" r="5" fill="#111827"/>')
                parts.append(f'<text x="{dxp + 8:.2f}" y="{dyp - 7:.2f}" font-size="11" fill="#111827">dot +</text>')
            else:
                parts.append(f'<circle cx="{dxp:.2f}" cy="{dyp - 10:.2f}" r="5" fill="#ffffff" stroke="#111827" stroke-width="1.4"/>')
                parts.append(f'<text x="{dxp + 8:.2f}" y="{dyp - 7:.2f}" font-size="11" fill="#111827">dot -</text>')
            # ports
            for port in layer["ports"]:
                pxp = ox + (port["x_mm"] - xmin) * scale
                pyp = oy + (ymax - port["y_mm"]) * scale
                marker = "#111827" if port["terminal"] == "inner" else "#7c2d12"
                parts.append(f'<rect x="{pxp - 3.5:.2f}" y="{pyp - 3.5:.2f}" width="7" height="7" fill="{marker}"/>')
                parts.append(
                    f'<text x="{pxp + 6:.2f}" y="{pyp + 4:.2f}" font-size="10" fill="#111827">{_esc(port["terminal"])}</text>'
                )
        return parts

    # per-layer panels
    for idx, ly in enumerate(layers):
        r = idx // cols
        c = idx % cols
        px0 = margin + c * panel_w
        py0 = header_h + r * panel_h
        panel_bbox = {
            "x_min_mm": view_bbox_mm["x_min_mm"], "x_max_mm": view_bbox_mm["x_max_mm"],
            "y_min_mm": view_bbox_mm["y_min_mm"], "y_max_mm": view_bbox_mm["y_max_mm"],
        }
        tf_local = _svg_panel_transform(panel_bbox, panel_w, panel_h - 34.0, pad=20.0)
        xmin, ymax, scale, ox, oy = tf_local
        # shift local panel origin
        tf = (xmin, ymax, scale, ox + px0, oy + py0 + 34.0)
        out.append(f'<rect x="{px0 + 4:.1f}" y="{py0 + 4:.1f}" width="{panel_w - 8:.1f}" height="{panel_h - 8:.1f}" rx="6" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1"/>')
        out.append(
            f'<text x="{px0 + 12:.1f}" y="{py0 + 23:.1f}" font-size="12" font-weight="bold" fill="#0f172a">'
            f'{_esc(ly["name"])}/{_esc(ly["winding_layer"])} {_esc(ly["side"])} | {ly["turns"]}T | '
            f'w={ly["track_width_m"] * 1e3:.3f}mm | {ly["thickness_m"] * 1e6:.0f}um | z={ly["z_m"] * 1e3:+.3f}mm</text>'
        )
        out.extend(draw_common(tf, show_ports=True, layer=ly, overlay=False))
        # scale bar 2 mm
        sb = 2.0 * scale
        sbx = px0 + panel_w - 26.0 - sb
        sby = py0 + panel_h - 24.0
        out.append(f'<line x1="{sbx:.2f}" y1="{sby:.2f}" x2="{sbx + sb:.2f}" y2="{sby:.2f}" stroke="#111827" stroke-width="2"/>')
        out.append(f'<text x="{sbx + sb / 2:.2f}" y="{sby - 5:.2f}" font-size="10" text-anchor="middle" fill="#111827">2 mm</text>')
        out.append(f'<text x="{px0 + 16:.1f}" y="{py0 + panel_h - 14:.1f}" font-size="10" fill="#475569">copper: {_esc(ly["side"])} | dot polarity {ly["dot_polarity"]:+d} | current dir {ly["current_direction"]:+d}</text>')

    # overlay panel
    oy0 = header_h + grid_h + 10.0
    out.append(f'<rect x="{margin + 4:.1f}" y="{oy0:.1f}" width="{width - 2 * margin - 8:.1f}" height="{overlay_h - 10:.1f}" rx="6" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1"/>')
    out.append(f'<text x="{margin + 16:.1f}" y="{oy0 + 24:.1f}" font-size="15" font-weight="bold" fill="#0f172a">Overlay - all copper layers, ports, vias, core outline and dimensions (top view, mm)</text>')
    ov_w = width - 2 * margin - 32.0
    tf_ov_local = _svg_panel_transform(view_bbox_mm, ov_w * 0.72, overlay_h - 56.0, pad=34.0)
    xmin, ymax, scale, ox, oy = tf_ov_local
    tf_ov = (xmin, ymax, scale, ox + margin + 16.0, oy + oy0 + 38.0)
    out.extend(draw_common(tf_ov, show_ports=True, layer=None, overlay=True))
    # port markers on overlay
    xmin, ymax, scale, ox, oy = tf_ov
    for ly in layers:
        for port in ly["ports"]:
            pxp = ox + (port["x_mm"] - xmin) * scale
            pyp = oy + (ymax - port["y_mm"]) * scale
            out.append(f'<circle cx="{pxp:.2f}" cy="{pyp:.2f}" r="2.6" fill="#111827"/>')
    # dimensions on overlay
    bx0 = ox + (board["bbox_m"]["x_min_m"] * 1e3 - xmin) * scale
    bx1 = ox + (board["bbox_m"]["x_max_m"] * 1e3 - xmin) * scale
    by0 = oy + (ymax - board["bbox_m"]["y_min_m"] * 1e3) * scale
    by1 = oy + (ymax - board["bbox_m"]["y_max_m"] * 1e3) * scale
    out.append(_dim_line(bx0, by1 - 18, bx1, by1 - 18, f'Board W = {board["width_m"] * 1e3:.2f} mm'))
    out.append(_dim_line(bx1 + 20, by0, bx1 + 20, by1, f'Board D = {board["depth_m"] * 1e3:.2f} mm', vertical=True))
    cx0 = ox + (core["outer"]["x_min_m"] * 1e3 - xmin) * scale
    cx1 = ox + (core["outer"]["x_max_m"] * 1e3 - xmin) * scale
    cy1 = oy + (ymax - core["outer"]["y_max_m"] * 1e3) * scale
    out.append(_dim_line(cx0, cy1 - 10, cx1, cy1 - 10, f'Core W = {core["outer"]["width_m"] * 1e3:.2f} mm', color="#4b5563"))
    # post dim label
    post = core["post"]
    pxp = ox + ((post["x_min_m"] + post["x_max_m"]) * 0.5e3 - xmin) * scale
    pyp = oy + (ymax - (post["y_max_m"] * 1e3)) * scale
    out.append(f'<text x="{pxp + 4:.2f}" y="{pyp + 14:.2f}" font-size="10" fill="#111827">post {post["width_m"] * 1e3:.2f} x {post["height_m"] * 1e3:.2f} mm</text>')
    # legend
    lx = margin + 16 + ov_w * 0.74
    ly_ = oy0 + 64.0
    out.append(f'<text x="{lx:.1f}" y="{ly_:.1f}" font-size="12" font-weight="bold" fill="#0f172a">Legend</text>')
    ly_ += 20
    for idx, ly in enumerate(layers):
        col = _layer_palette(idx)
        out.append(f'<rect x="{lx:.1f}" y="{ly_ - 10:.1f}" width="14" height="10" fill="{col}" fill-opacity="0.6" stroke="{col}"/>')
        out.append(
            f'<text x="{lx + 22:.1f}" y="{ly_:.1f}" font-size="11" fill="#0f172a">{_esc(ly["name"])} / {_esc(ly["winding_layer"])} ({_esc(ly["side"])}, {ly["turns"]} turn)</text>'
        )
        ly_ += 18
    ly_ += 6
    out.append(f'<rect x="{lx:.1f}" y="{ly_ - 10:.1f}" width="14" height="10" fill="#e5e7eb" stroke="#374151"/>')
    out.append(f'<text x="{lx + 22:.1f}" y="{ly_:.1f}" font-size="11" fill="#0f172a">center post / core hole</text>')
    ly_ += 18
    out.append(f'<rect x="{lx:.1f}" y="{ly_ - 10:.1f}" width="14" height="10" fill="#fffdf7" stroke="#111827" stroke-width="1.5"/>')
    out.append(f'<text x="{lx + 22:.1f}" y="{ly_:.1f}" font-size="11" fill="#0f172a">board outline (with terminal/via tab)</text>')
    ly_ += 18
    out.append(f'<circle cx="{lx + 7:.1f}" cy="{ly_ - 4:.1f}" r="5" fill="#dbeafe" stroke="#93c5fd"/><circle cx="{lx + 7:.1f}" cy="{ly_ - 4:.1f}" r="2.5" fill="#f59e0b"/><circle cx="{lx + 7:.1f}" cy="{ly_ - 4:.1f}" r="1.2" fill="#ffffff"/>')
    out.append(f'<text x="{lx + 22:.1f}" y="{ly_:.1f}" font-size="11" fill="#0f172a">via antipad / pad / hole</text>')
    ly_ += 18
    out.append(f'<rect x="{lx + 3:.1f}" y="{ly_ - 8:.1f}" width="7" height="7" fill="#111827"/>')
    out.append(f'<text x="{lx + 22:.1f}" y="{ly_:.1f}" font-size="11" fill="#0f172a">port (inner / outer terminal)</text>')
    ly_ += 22
    out.append(
        f'<text x="{lx:.1f}" y="{ly_:.1f}" font-size="11" fill="#334155">Post {local_dims_txt(geometry)}</text>'
    )
    ly_ += 16
    out.append(f'<text x="{lx:.1f}" y="{ly_:.1f}" font-size="11" fill="#334155">Frame {core["frame_thickness_m"] * 1e3:.2f} mm | clearance {core["winding_region_local"]["copper_edge_clearance_m"] * 1e3:.2f} mm</text>')
    ly_ += 16
    out.append(f'<text x="{lx:.1f}" y="{ly_:.1f}" font-size="11" fill="#334155">Gap {core["gap_m"] * 1e3:.3f} mm (center post, z)</text>')
    ly_ += 16
    out.append(f'<text x="{lx:.1f}" y="{ly_:.1f}" font-size="11" fill="#334155">Vias: {len(vias)} x D={geometry["vias"][0]["finished_diameter_m"] * 1e3:.2f} mm</text>' if vias else f'<text x="{lx:.1f}" y="{ly_:.1f}" font-size="11" fill="#334155">Vias: none</text>')
    ly_ += 22
    out.append(f'<text x="{lx:.1f}" y="{ly_:.1f}" font-size="10" fill="#64748b">Geometry hash: {_esc(geometry.get("hash", "")[:16])}...</text>')

    out.append("</svg>")
    return "\n".join(out) + "\n"


def local_dims_txt(geometry: dict[str, Any]) -> str:
    post = geometry["core"]["post"]
    return f'{post["width_m"] * 1e3:.2f} x {post["height_m"] * 1e3:.2f} mm (Ae={geometry["core"]["ae_m2"] * 1e6:.1f} mm2)'


def _render_cross_section_svg(geometry: dict[str, Any]) -> str:
    layers = geometry["layers"]
    stack = geometry["stackup"]
    core = geometry["core"]
    board = geometry["board"]
    vias = geometry["vias"]
    W, H = 1280.0, 760.0
    out: list[str] = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>')
    out.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" viewBox="0 0 {W:.0f} {H:.0f}" font-family="Arial, Helvetica, sans-serif">')
    out.append(f'<rect width="{W:.0f}" height="{H:.0f}" fill="#ffffff"/>')
    out.append(f'<rect x="0" y="0" width="{W:.0f}" height="72" fill="#0f172a"/>')
    out.append('<text x="24" y="30" font-size="20" font-weight="bold" fill="#f8fafc">Cross-section - stackup, core, gap, via holes (schematic, not to scale)</text>')
    out.append(f'<text x="24" y="52" font-size="12" fill="#cbd5e1">Project: {_esc(geometry.get("project_id") or "-")} | {len(layers)} Cu layers | board {board["width_m"] * 1e3:.2f} x {board["depth_m"] * 1e3:.2f} mm | stack {stack["total_thickness_m"] * 1e3:.3f} mm</text>')
    out.append('<text x="24" y="67" font-size="11" font-weight="bold" fill="#fca5a5">RESEARCH / TEACHING ONLY - NOT TO SCALE - NOT A FABRICATION DRAWING - HARDWARE NOT_RELEASED</text>')

    # Left: board cross-section. x axis = board x (mm), z axis exaggerated.
    plot_x0, plot_x1 = 60.0, 820.0
    z_center_y = 400.0
    bx_min = board["bbox_m"]["x_min_m"]
    bx_max = board["bbox_m"]["x_max_m"]
    bw = bx_max - bx_min
    scale_x = (plot_x1 - plot_x0) / bw
    # vertical exaggeration factor computed to make total stack ~ 150 px
    z_exag = 150.0 / max(stack["total_thickness_m"], 1e-9)
    def mx(x_m: float) -> float:
        return plot_x0 + (x_m - bx_min) * scale_x
    def mz(z_m: float) -> float:
        return z_center_y - z_m * z_exag
    z_top_board = stack["board_top_z_m"]
    z_bot_board = stack["board_bottom_z_m"]
    # dielectric background of board
    out.append(f'<rect x="{mx(bx_min):.2f}" y="{mz(z_top_board):.2f}" width="{mx(bx_max) - mx(bx_min):.2f}" height="{mz(z_bot_board) - mz(z_top_board):.2f}" fill="#eef2f7" stroke="#111827" stroke-width="1.6"/>')
    # copper layers as coloured strips
    for idx, ly in enumerate(layers):
        col = _side_color(ly["side"])
        y_top = mz(ly["z_top_m"])
        h = max(2.0, mz(ly["z_bottom_m"]) - mz(ly["z_top_m"]))
        out.append(f'<rect x="{mx(bx_min):.2f}" y="{y_top:.2f}" width="{mx(bx_max) - mx(bx_min):.2f}" height="{h:.2f}" fill="{col}" fill-opacity="0.8" stroke="#111827" stroke-width="0.7"/>')
        out.append(f'<text x="{mx(bx_min) + 8:.2f}" y="{y_top + h / 2 + 4:.2f}" font-size="11" fill="#ffffff" font-weight="bold">{_esc(ly["name"])} {_esc(ly["winding_layer"])} - {_esc(ly["side"])}</text>')
    # dielectric labels between layers
    for d in stack["dielectric_layers"]:
        yc = 0.5 * (mz(d["z_top_m"]) + mz(d["z_bottom_m"]))
        out.append(f'<text x="{mx(bx_max) - 8:.2f}" y="{yc + 4:.2f}" font-size="10" text-anchor="end" fill="#334155">{_esc(d["name"])}: {d["thickness_m"] * 1e3:.3f} mm</text>')
    # core post through center (for each post); z plates schematic
    plate_t = min(core["plate_thickness_schematic_m"], 0.6e-3)  # 0.6 mm schematic plate fits the SVG scale
    gap = core["gap_m"]
    top_plate_z0 = z_top_board
    top_plate_z1 = z_top_board + plate_t
    bot_plate_z0 = z_bot_board - plate_t
    bot_plate_z1 = z_bot_board
    # plates span core outer in x
    cx_min = core["outer"]["x_min_m"]
    cx_max = core["outer"]["x_max_m"]
    out.append(f'<rect x="{mx(cx_min):.2f}" y="{mz(top_plate_z1):.2f}" width="{(cx_max - cx_min) * scale_x:.2f}" height="{(top_plate_z1 - top_plate_z0) * z_exag:.2f}" fill="#9ca3af" stroke="#374151" stroke-width="1.2"/>')
    out.append(f'<text x="{mx(cx_min) + 6:.2f}" y="{mz(top_plate_z1) + 16:.2f}" font-size="11" fill="#111827">core top plate (schematic)</text>')
    out.append(f'<rect x="{mx(cx_min):.2f}" y="{mz(bot_plate_z1):.2f}" width="{(cx_max - cx_min) * scale_x:.2f}" height="{(bot_plate_z1 - bot_plate_z0) * z_exag:.2f}" fill="#9ca3af" stroke="#374151" stroke-width="1.2"/>')
    out.append(f'<text x="{mx(cx_min) + 6:.2f}" y="{mz(bot_plate_z0) - 6:.2f}" font-size="11" fill="#111827">core bottom plate (schematic)</text>')
    for post in core["posts"]:
        px0, px1 = post["x_min_m"], post["x_max_m"]
        out.append(f'<rect x="{mx(px0):.2f}" y="{mz(top_plate_z1):.2f}" width="{(px1 - px0) * scale_x:.2f}" height="{(top_plate_z1 - gap / 2.0) * z_exag:.2f}" fill="#6b7280" fill-opacity="0.9" stroke="#111827" stroke-width="1.1"/>')
        out.append(f'<rect x="{mx(px0):.2f}" y="{mz(-gap / 2.0):.2f}" width="{(px1 - px0) * scale_x:.2f}" height="{(-gap / 2.0 - bot_plate_z0) * z_exag:.2f}" fill="#6b7280" fill-opacity="0.9" stroke="#111827" stroke-width="1.1"/>')
        # gap band
        out.append(f'<rect x="{mx(px0):.2f}" y="{mz(gap / 2.0):.2f}" width="{(px1 - px0) * scale_x:.2f}" height="{max(2.0, gap * z_exag):.2f}" fill="#fef3c7" stroke="#b45309" stroke-width="1"/>')
        out.append(f'<text x="{mx(px1) + 8:.2f}" y="{mz(0.0) + 4:.2f}" font-size="11" fill="#92400e">gap {gap * 1e3:.3f} mm (post, z=0)</text>')
        out.append(f'<text x="{mx((px0 + px1) / 2):.2f}" y="{mz(top_plate_z1) + 16:.2f}" font-size="11" text-anchor="middle" fill="#ffffff">post {post["width_m"] * 1e3:.2f} mm</text>')
    # via hole projection on right side of board (schematic)
    if vias:
        v = vias[0]
        vx = mx(bx_max) - 34.0
        r_fin = max(3.0, v["finished_diameter_m"] * 0.5e3 * scale_x)
        r_pad = max(r_fin + 2.0, v["pad_diameter_m"] * 0.5e3 * scale_x)
        out.append(f'<rect x="{vx - r_pad:.2f}" y="{mz(z_top_board):.2f}" width="{2 * r_pad:.2f}" height="{mz(z_bot_board) - mz(z_top_board):.2f}" fill="#f59e0b" fill-opacity="0.8" stroke="#92400e"/>')
        out.append(f'<rect x="{vx - r_fin:.2f}" y="{mz(z_top_board):.2f}" width="{2 * r_fin:.2f}" height="{mz(z_bot_board) - mz(z_top_board):.2f}" fill="#ffffff" stroke="#111827"/>')
        out.append(f'<text x="{vx:.2f}" y="{mz(bot_plate_z0) + 28:.2f}" font-size="10" text-anchor="middle" fill="#334155">via hole (projected)</text>')
    # z dimension lines on left
    out.append(_dim_line(plot_x0 - 26, mz(z_top_board), plot_x0 - 26, mz(z_bot_board), f'PCB stack {stack["total_thickness_m"] * 1e3:.3f} mm (z exaggerated)', vertical=True))
    # board width dim bottom
    y_dim = mz(bot_plate_z0) + 64.0
    out.append(_dim_line(mx(bx_min), y_dim, mx(bx_max), y_dim, f'Board W = {board["width_m"] * 1e3:.2f} mm (x, schematic)'))
    # layer labels right of plot
    tx = 860.0
    ty = 100.0
    out.append(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="14" font-weight="bold" fill="#0f172a">Stackup (top to bottom)</text>')
    ty += 20
    for ly in layers:
        col = _side_color(ly["side"])
        out.append(f'<rect x="{tx:.1f}" y="{ty - 10:.1f}" width="12" height="10" fill="{col}"/>')
        out.append(
            f'<text x="{tx + 18:.1f}" y="{ty:.1f}" font-size="11" fill="#0f172a">{_esc(ly["name"])} / {_esc(ly["winding_layer"])} ({_esc(ly["side"])}) '
            f't={ly["thickness_m"] * 1e6:.0f} um z={ly["z_m"] * 1e3:+.3f} mm</text>'
        )
        ty += 16
        if ly["order"] < len(layers):
            out.append(f'<text x="{tx + 18:.1f}" y="{ty:.1f}" font-size="10" fill="#64748b">dielectric {stack["dielectric_layers"][ly["order"] - 1]["name"]}: {stack["dielectric_layers"][ly["order"] - 1]["thickness_m"] * 1e3:.3f} mm</text>')
            ty += 15
    ty += 10
    out.append(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="14" font-weight="bold" fill="#0f172a">Core / holes</text>')
    ty += 20
    info_lines = [
        f'core: {_esc(core["shape"])} teaching model, material {_esc(core["material"] or "-")}',
        f'outer: {core["outer"]["width_m"] * 1e3:.2f} x {core["outer"]["height_m"] * 1e3:.2f} mm',
        f'post (1 of {core["post_count"]}): {core["post"]["width_m"] * 1e3:.2f} x {core["post"]["height_m"] * 1e3:.2f} mm',
        f'Ae={core["ae_m2"] * 1e6:.1f} mm2, Aw(window)={core["aw_m2"] * 1e6:.1f} mm2',
        f'gap: {gap * 1e3:.3f} mm at center post (teaching lumped)',
        f'vias: {len(vias)} x finished D={vias[0]["finished_diameter_m"] * 1e3:.2f} mm' if vias else 'vias: none',
    ]
    if vias:
        info_lines.append(f'via pad D={vias[0]["pad_diameter_m"] * 1e3:.2f} mm, antipad D={vias[0]["antipad_diameter_m"] * 1e3:.2f} mm')
        info_lines.append(f'via barrel spans board z=[{stack["board_bottom_z_m"] * 1e3:+.3f}, {stack["board_top_z_m"] * 1e3:+.3f}] mm')
    info_lines.append('core plate thickness above/below board is schematic only')
    info_lines.append('copper strips drawn continuous across section (schematic)')
    for line in info_lines:
        out.append(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="11" fill="#334155">{_esc(line)}</text>')
        ty += 17
    ty += 10
    out.append(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="10" fill="#64748b">Geometry hash: {_esc(geometry.get("hash", "")[:20])}...</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _render_preview_png(geometry: dict[str, Any], path: Path) -> Path | None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Circle, Polygon as MplPolygon, Rectangle
    except Exception:
        return None
    try:
        from matplotlib.lines import Line2D
        layers = geometry["layers"]
        core = geometry["core"]
        board = geometry["board"]
        vias = geometry["vias"]
        stack = geometry["stackup"]
        fig, (ax, ax2) = plt.subplots(
            1, 2, figsize=(14.6, 8.2), dpi=150,
            gridspec_kw={"width_ratios": [1.42, 1.0]},
        )
        fig.subplots_adjust(left=0.055, right=0.985, top=0.86, bottom=0.085, wspace=0.14)
        # ---------------- left: top view overlay ----------------
        b = board["bbox_m"]
        ax.add_patch(Rectangle((b["x_min_m"] * 1e3, b["y_min_m"] * 1e3), board["width_m"] * 1e3, board["depth_m"] * 1e3,
                               facecolor="#fffdf7", edgecolor="#111827", linewidth=1.6, zorder=0))
        o = core["outer"]
        ax.add_patch(Rectangle((o["x_min_m"] * 1e3, o["y_min_m"] * 1e3), o["width_m"] * 1e3, o["height_m"] * 1e3,
                               facecolor="none", edgecolor="#6b7280", linewidth=1.3, linestyle="--", zorder=2))
        for post in core["posts"]:
            ax.add_patch(Rectangle((post["x_min_m"] * 1e3, post["y_min_m"] * 1e3), post["width_m"] * 1e3, post["height_m"] * 1e3,
                                   facecolor="#e5e7eb", edgecolor="#374151", linewidth=1.1, alpha=0.85, zorder=1))
        for leg in core["legs"]:
            ax.add_patch(Rectangle((leg["x_min_m"] * 1e3, leg["y_min_m"] * 1e3), leg["width_m"] * 1e3, leg["height_m"] * 1e3,
                                   facecolor="#d1d5db", edgecolor="#4b5563", linewidth=0.8, hatch="///", alpha=0.8, zorder=1))
        colors = ["#d97706", "#2563eb", "#059669", "#dc2626", "#7c3aed", "#0891b2", "#ca8a04", "#be185d"]
        handles = []
        alpha_layer = 0.42 if len(layers) > 1 else 0.6
        for idx, ly in enumerate(layers):
            col = colors[idx % len(colors)]
            for poly in ly["polygons"]:
                pts = [(p[0] * 1e3, p[1] * 1e3) for p in poly["points_m"]]
                ax.add_patch(MplPolygon(pts, closed=True, facecolor=col, edgecolor=col, alpha=alpha_layer, linewidth=0.4, zorder=3))
            handles.append(
                MplPolygon([(0, 0), (1, 0), (1, 1), (0, 1)], closed=True, facecolor=col, edgecolor="#374151", alpha=0.65,
                           label=f'{ly["name"]}/{ly["winding_layer"]} {ly["side"]} {ly["turns"]}T w={ly["track_width_m"] * 1e3:.2f}mm')
            )
        for v in vias:
            ax.add_patch(Circle((v["x_m"] * 1e3, v["y_m"] * 1e3), v["antipad_diameter_m"] * 0.5e3, facecolor="#dbeafe", edgecolor="#93c5fd", linewidth=0.6, zorder=6))
            ax.add_patch(Circle((v["x_m"] * 1e3, v["y_m"] * 1e3), v["pad_diameter_m"] * 0.5e3, facecolor="#f59e0b", edgecolor="#92400e", linewidth=0.5, zorder=7))
            ax.add_patch(Circle((v["x_m"] * 1e3, v["y_m"] * 1e3), v["finished_diameter_m"] * 0.5e3, facecolor="white", edgecolor="#111827", linewidth=0.5, zorder=8))
        for port in geometry["ports"]:
            ax.plot(port["x_m"] * 1e3, port["y_m"] * 1e3, marker="s", markersize=3.2, color="#111827", zorder=9)
        handles.append(Line2D([0], [0], marker="s", color="none", markerfacecolor="#111827", markersize=4, label="port (inner/outer terminal)"))
        handles.append(Line2D([0], [0], marker="o", color="none", markerfacecolor="#f59e0b", markeredgecolor="#92400e", markersize=5, label="via antipad/pad/hole"))
        ax.set_aspect("equal", adjustable="box")
        pad = 1.2
        ax.set_xlim(b["x_min_m"] * 1e3 - pad, b["x_max_m"] * 1e3 + pad)
        ax.set_ylim(b["y_min_m"] * 1e3 - pad, b["y_max_m"] * 1e3 + pad)
        ax.set_xlabel("x (mm)")
        ax.set_ylabel("y (mm)")
        ax.set_title(
            f'Top view overlay - {len(layers)} layer(s) ({geometry["layer_stack"]["sequence"]}), shape={geometry["shape"]}\n'
            f'board {board["width_m"] * 1e3:.2f} x {board["depth_m"] * 1e3:.2f} mm, stack {stack["total_thickness_m"] * 1e3:.3f} mm, {len(vias)} vias',
            fontsize=10,
        )
        ax.grid(True, alpha=0.2)
        ax.legend(handles=handles, loc="upper left", fontsize=6.8, framealpha=0.92, borderpad=0.4, labelspacing=0.3)
        # ---------------- right: cross-section schematic ----------------
        bx0 = b["x_min_m"] * 1e3
        bx1 = b["x_max_m"] * 1e3
        z_exag = 80.0  # display units per mm of z
        def mz(z_m: float) -> float:
            return z_m * 1e3 * z_exag
        topz, botz = stack["board_top_z_m"], stack["board_bottom_z_m"]
        gap_m = core["gap_m"]
        plate_h = 12.0  # display units, schematic
        ax2.add_patch(Rectangle((bx0, mz(botz)), bx1 - bx0, mz(topz) - mz(botz), facecolor="#eef2f7", edgecolor="#111827", linewidth=1.0, zorder=1))
        for idx, ly in enumerate(layers):
            col = _side_color(ly["side"])
            h_strip = max(0.6, mz(ly["z_top_m"]) - mz(ly["z_bottom_m"]))
            ax2.add_patch(Rectangle((bx0, mz(ly["z_bottom_m"])), bx1 - bx0, h_strip,
                                    facecolor=col, edgecolor="#111827", linewidth=0.3, alpha=0.9, zorder=3))
            ax2.text(bx1 + 0.5, mz(ly["z_m"]), f'{ly["name"]} {ly["winding_layer"]} {ly["side"][:3]}  {ly["thickness_m"] * 1e6:.0f}um',
                     fontsize=6.8 if len(layers) <= 8 else 5.2, va="center", ha="left", color="#111827", zorder=6)
        post = core["post"]
        px0, px1 = post["x_min_m"] * 1e3, post["x_max_m"] * 1e3
        ox0, ox1 = core["outer"]["x_min_m"] * 1e3, core["outer"]["x_max_m"] * 1e3
        # core top/bottom plates (schematic thickness)
        ax2.add_patch(Rectangle((ox0, mz(topz)), ox1 - ox0, plate_h, facecolor="#9ca3af", edgecolor="#374151", linewidth=1.0, zorder=2))
        ax2.add_patch(Rectangle((ox0, mz(botz) - plate_h), ox1 - ox0, plate_h, facecolor="#9ca3af", edgecolor="#374151", linewidth=1.0, zorder=2))
        # center post passing through board hole, split by gap
        ax2.add_patch(Rectangle((px0, mz(gap_m / 2.0)), px1 - px0, (mz(topz) + plate_h) - mz(gap_m / 2.0),
                                facecolor="#6b7280", edgecolor="#111827", linewidth=0.8, zorder=4))
        ax2.add_patch(Rectangle((px0, mz(botz) - plate_h), px1 - px0, mz(-gap_m / 2.0) - (mz(botz) - plate_h),
                                facecolor="#6b7280", edgecolor="#111827", linewidth=0.8, zorder=4))
        ax2.add_patch(Rectangle((px0, mz(-gap_m / 2.0)), px1 - px0, max(1.0, mz(gap_m / 2.0) - mz(-gap_m / 2.0)),
                                facecolor="#fde68a", edgecolor="#b45309", linewidth=0.8, zorder=5))
        ax2.text(px1 + 0.4, 0.0, f"gap {gap_m * 1e3:.3f} mm", fontsize=6.8, va="center", color="#92400e", zorder=7)
        ax2.text(px0 + 0.4, mz(topz) + plate_h - 4.0, "core plate (schematic)", fontsize=6.5, va="center", color="#111827", zorder=7)
        if vias:
            v = vias[0]
            vx = bx1 - 2.4
            rf = max(0.18, v["finished_diameter_m"] * 0.5e3)
            rp = max(rf + 0.18, v["pad_diameter_m"] * 0.5e3)
            ax2.add_patch(Rectangle((vx - rp, mz(botz)), 2 * rp, mz(topz) - mz(botz), facecolor="#f59e0b", edgecolor="#92400e", linewidth=0.6, zorder=5))
            ax2.add_patch(Rectangle((vx - rf, mz(botz)), 2 * rf, mz(topz) - mz(botz), facecolor="white", edgecolor="#111827", linewidth=0.5, zorder=6))
        y_low = mz(botz) - plate_h
        y_high = mz(topz) + plate_h
        y_span = max(y_high - y_low, 1e-6)
        ax2.set_xlim(bx0 - 1.5, bx1 + 8.5)
        ax2.set_ylim(y_low - 0.12 * y_span, y_high + 0.12 * y_span)
        ax2.set_xlabel("x (mm)  |  z exaggerated (schematic, not to scale)")
        ax2.set_yticks([])
        ax2.set_title(
            f'Cross-section schematic - stack {stack["total_thickness_m"] * 1e3:.3f} mm, gap {gap_m * 1e3:.3f} mm\n'
            f'copper layers coloured by side (orange=primary, blue=secondary)',
            fontsize=9.5,
        )
        ax2.grid(True, axis="x", alpha=0.2)
        fig.suptitle(
            f'PlanarMag Studio V1 - PCB winding geometry preview (research only, hardware NOT_RELEASED) | hash {geometry.get("hash", "")[:12]}',
            fontsize=11, y=0.965,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(path, dpi=150)
        plt.close(fig)
        return path
    except Exception:
        try:
            plt.close("all")
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------------
# OBJ export (simplified 3D extrusion, mm units, groups + material comments)
# ---------------------------------------------------------------------------


def _point_in_triangle(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], eps: float = 1e-12) -> bool:
    def cross(o, x, y):
        return (x[0] - o[0]) * (y[1] - o[1]) - (x[1] - o[1]) * (y[0] - o[0])
    d1 = cross(a, b, p)
    d2 = cross(b, c, p)
    d3 = cross(c, a, p)
    has_neg = (d1 < -eps) or (d2 < -eps) or (d3 < -eps)
    has_pos = (d1 > eps) or (d2 > eps) or (d3 > eps)
    return not (has_neg and has_pos)


def _clean_polygon(points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
    pts = [(float(p[0]), float(p[1])) for p in points]
    out: list[tuple[float, float]] = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1e-12:
            out.append(p)
    if len(out) >= 3 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= 1e-12:
        out.pop()
    if len(out) < 3:
        return out
    if shoelace_area(out) < 0.0:
        out.reverse()
    changed = True
    while changed and len(out) > 3:
        changed = False
        n = len(out)
        for i in range(n):
            a, b, c = out[(i - 1) % n], out[i], out[(i + 1) % n]
            cr = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
            if abs(cr) <= 1e-18 and dot >= -1e-18:
                out.pop(i)
                changed = True
                break
    return out


def _strictly_in_triangle(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
    def cross(o, x, y):
        return (x[0] - o[0]) * (y[1] - o[1]) - (x[1] - o[1]) * (y[0] - o[0])
    d1 = cross(a, b, p)
    d2 = cross(b, c, p)
    d3 = cross(c, a, p)
    eps = 1e-15
    return (d1 > eps and d2 > eps and d3 > eps) or (d1 < -eps and d2 < -eps and d3 < -eps)


def _triangulate_polygon(pts: Sequence[tuple[float, float]]) -> list[tuple[int, int, int]]:
    """Ear-clipping triangulation of a cleaned CCW simple polygon.

    Returns index triples into ``pts`` without mutating or reordering ``pts``.
    """
    n = len(pts)
    if n < 3:
        return []
    idx = list(range(n))
    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(idx) > 3 and guard < n * n * 4 + 100:
        guard += 1
        m = len(idx)
        ear = False
        for inclusive in (False, True):
            for k in range(m):
                i0, i1, i2 = idx[(k - 1) % m], idx[k], idx[(k + 1) % m]
                a, b, c = pts[i0], pts[i1], pts[i2]
                cr = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
                if cr <= 1e-18:
                    continue
                blocked = False
                for j in idx:
                    if j in (i0, i1, i2):
                        continue
                    p = pts[j]
                    if inclusive:
                        inside = _point_in_triangle(p, a, b, c)
                    else:
                        inside = _strictly_in_triangle(p, a, b, c)
                    if inside:
                        blocked = True
                        break
                if not blocked:
                    tris.append((i0, i1, i2))
                    idx.pop(k)
                    ear = True
                    break
            if ear:
                break
        if not ear:
            break
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


def _render_obj(geometry: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# PlanarMag Design OS - Studio V1 - PCB winding geometry (simplified 3D extrusion)")
    lines.append("# units: mm (1 OBJ unit = 1 mm); SI coordinates are in geometry.json")
    lines.append(f"# geometry hash: {geometry.get('hash', '')}")
    lines.append("# hardware: NOT_RELEASED - research/teaching visualization only, not for fabrication")
    lines.append("# materials: copper (layers/vias/pads, assumed 58 MS/m), ferrite (core, project material), dielectric (unspecified)")
    lines.append("# groups: board_dielectric, copper_L*, core_top_plate, core_bottom_plate, post_top_*, post_bottom_*, via_barrel_*, via_pad_*")
    lines.append("")

    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []

    def add_vert(x: float, y: float, z: float) -> int:
        verts.append((x, y, z))
        return len(verts)

    def add_face(i: int, j: int, k: int) -> None:
        faces.append((i, j, k))

    def add_obj(name: str, material: str, face_start: int, vert_start: int) -> None:
        lines.append(f"o {name}")
        lines.append(f"# material: {material}")
        for idx in range(vert_start, len(verts)):
            x, y, z = verts[idx]
            lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
        for idx in range(face_start, len(faces)):
            a, b, c = faces[idx]
            lines.append(f"f {a} {b} {c}")
        lines.append("")

    def add_extruded_polygon(points_m: Sequence[Sequence[float]], z_bottom_m: float, z_top_m: float) -> tuple[int, int]:
        pts = _clean_polygon([(float(p[0]) * 1e3, float(p[1]) * 1e3) for p in points_m])
        zb, zt = z_bottom_m * 1e3, z_top_m * 1e3
        v_start = len(verts)
        f_start = len(faces)
        if len(pts) < 3:
            return v_start, f_start
        tris = _triangulate_polygon(pts)
        n = len(pts)
        b_idx = [add_vert(x, y, zb) for x, y in pts]
        t_idx = [add_vert(x, y, zt) for x, y in pts]
        for (i0, i1, i2) in tris:
            add_face(t_idx[i0], t_idx[i1], t_idx[i2])
            add_face(b_idx[i0], b_idx[i2], b_idx[i1])
        for i in range(n):
            j = (i + 1) % n
            add_face(b_idx[i], b_idx[j], t_idx[j])
            add_face(b_idx[i], t_idx[j], t_idx[i])
        return v_start, f_start

    def add_box(x0_m: float, x1_m: float, y0_m: float, y1_m: float, z0_m: float, z1_m: float) -> tuple[int, int]:
        pts = [(x0_m, y0_m), (x1_m, y0_m), (x1_m, y1_m), (x0_m, y1_m)]
        return add_extruded_polygon(pts, z0_m, z1_m)

    def emit(name: str, material: str, builder) -> None:
        vs = len(verts)
        fs = len(faces)
        builder()
        add_obj(name, material, fs, vs)

    board = geometry["board"]
    b = board["bbox_m"]
    core = geometry["core"]
    stack = geometry["stackup"]
    layers = geometry["layers"]
    board_bottom_z = stack["board_bottom_z_m"]
    board_top_z = stack["board_top_z_m"]

    # --- dielectric slabs with post holes ---
    def build_dielectric() -> None:
        for d in stack["dielectric_layers"]:
            z0, z1 = d["z_bottom_m"], d["z_top_m"]
            posts = sorted(core["posts"], key=lambda p: p["center_x_m"])
            cursor = b["x_min_m"]
            for p in posts:
                px0, px1 = p["x_min_m"], p["x_max_m"]
                if px0 > cursor + 1e-12:
                    add_box(cursor, px0, b["y_min_m"], b["y_max_m"], z0, z1)
                if p["y_max_m"] < b["y_max_m"] - 1e-12:
                    add_box(px0, px1, p["y_max_m"], b["y_max_m"], z0, z1)
                if p["y_min_m"] > b["y_min_m"] + 1e-12:
                    add_box(px0, px1, b["y_min_m"], p["y_min_m"], z0, z1)
                cursor = max(cursor, px1)
            if cursor < b["x_max_m"] - 1e-12:
                add_box(cursor, b["x_max_m"], b["y_min_m"], b["y_max_m"], z0, z1)
    emit("board_dielectric", "dielectric (unspecified, teaching)", build_dielectric)

    # --- copper layers ---
    for ly in layers:
        def build_layer(ly=ly) -> None:
            for poly in ly["polygons"]:
                add_extruded_polygon(poly["points_m"], ly["z_bottom_m"], ly["z_top_m"])
        emit(f"copper_{ly['name']}_{ly['winding_layer']}", "copper", build_layer)

    # --- core plates + posts ---
    plate_t = core["plate_thickness_schematic_m"]
    gap = core["gap_m"]
    outer = core["outer"]
    def build_top_plate() -> None:
        add_box(outer["x_min_m"], outer["x_max_m"], outer["y_min_m"], outer["y_max_m"], board_top_z, board_top_z + plate_t)
    def build_bottom_plate() -> None:
        add_box(outer["x_min_m"], outer["x_max_m"], outer["y_min_m"], outer["y_max_m"], board_bottom_z - plate_t, board_bottom_z)
    emit("core_top_plate", "ferrite", build_top_plate)
    emit("core_bottom_plate", "ferrite", build_bottom_plate)
    for idx, post in enumerate(core["posts"]):
        px0, px1 = post["x_min_m"], post["x_max_m"]
        py0, py1 = post["y_min_m"], post["y_max_m"]
        def build_post_top(px0=px0, px1=px1, py0=py0, py1=py1) -> None:
            add_box(px0, px1, py0, py1, gap / 2.0, board_top_z + plate_t)
        def build_post_bottom(px0=px0, px1=px1, py0=py0, py1=py1) -> None:
            add_box(px0, px1, py0, py1, board_bottom_z - plate_t, -gap / 2.0)
        emit(f"post_top_P{idx + 1}", "ferrite", build_post_top)
        emit(f"post_bottom_P{idx + 1}", "ferrite", build_post_bottom)

    # --- vias: barrels + pads ---
    for v in geometry["vias"]:
        vx, vy = v["x_m"] * 1e3, v["y_m"] * 1e3
        r_fin = v["finished_diameter_m"] * 0.5e3
        nseg = 12
        def build_barrel(vx=vx, vy=vy, r_fin=r_fin) -> None:
            bot = [add_vert(vx + r_fin * math.cos(2 * math.pi * k / nseg), vy + r_fin * math.sin(2 * math.pi * k / nseg), board_bottom_z * 1e3) for k in range(nseg)]
            top = [add_vert(vx + r_fin * math.cos(2 * math.pi * k / nseg), vy + r_fin * math.sin(2 * math.pi * k / nseg), board_top_z * 1e3) for k in range(nseg)]
            for k in range(nseg):
                k2 = (k + 1) % nseg
                add_face(bot[k], bot[k2], top[k2])
                add_face(bot[k], top[k2], top[k])
        emit(f"via_barrel_{v['via_id']}", "copper (via barrel)", build_barrel)
        for lname in v["connected_layers"]:
            ly = next((l for l in layers if l["name"] == lname), None)
            if ly is None:
                continue
            pad_r_m = v["pad_diameter_m"] * 0.5
            cx_m, cy_m = v["x_m"], v["y_m"]
            def build_pad(cx_m=cx_m, cy_m=cy_m, pad_r_m=pad_r_m, z0=ly["z_bottom_m"], z1=ly["z_top_m"]) -> None:
                pts = [
                    (cx_m + pad_r_m * math.cos(2 * math.pi * k / nseg), cy_m + pad_r_m * math.sin(2 * math.pi * k / nseg))
                    for k in range(nseg)
                ]
                add_extruded_polygon(pts, z0, z1)
            emit(f"via_pad_{v['via_id']}_{lname}", "copper", build_pad)

    lines.append("# end of model")
    return "\n".join(lines) + "\n"
