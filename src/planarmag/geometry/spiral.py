"""Rectangular / 45-degree chamfered planar spiral winding geometry (pure Python, SI).

The module produces solver-neutral 2-D primitives for one open, single-layer
PCB spiral winding:

* :class:`SpiralSpec` -- validated geometric description (all lengths in ``_m``).
* :func:`generate_spiral_winding` -> :class:`SpiralWinding` with per-turn
  centerline polylines/segments, closed CCW copper polygons, total centerline
  length, copper area (shoelace), bounding box, keep-out window and DC
  resistance helpers.

Geometry definition
-------------------
* Uniform-pitch rectangular spiral: ``pitch = track_width_m + spacing_m``.
  The centerline is an *open* polyline from the inner terminal to the outer
  terminal.  No terminal lead-outs, vias, pads or inter-layer connections are
  generated and notches/etch compensation are not modelled.
* ``inner_width_m`` (x extent) x ``inner_length_m`` (y extent) is a rectangular
  keep-out window centered on the origin (translated by ``origin_x_m`` /
  ``origin_y_m`` in the returned geometry).  The innermost copper edge is kept
  outside this window.
* ``direction='ccw'`` means the path travels counter-clockwise around the
  window while going from the inner terminal to the outer terminal; ``'cw'`` is
  the mirror image.  ``start_edge`` (``'bottom'``, ``'right'``, ``'top'``,
  ``'left'``) selects the window side on which the inner terminal starts.
  Because the inner terminal starts one pitch away from the corner where the
  turn enters, the first centerline leg has length
  ``(window extent along start_edge) - spacing_m (+ 2*shift for chamfer)``.
  The generator raises ``ValueError`` if that leg (or any other leg after
  corner trims) is not strictly positive, which in particular requires
  ``window extent along start_edge > spacing_m``.
* ``corner_style='square'``: 90-degree mitered corners.
  ``corner_style='chamfer'``: every 90-degree centerline corner is replaced by
  a 45-degree straight chamfer with leg length ``chamfer_m`` along both legs.
  This is a straight-line approximation, not an arc.  Because a chamfer on the
  inside of a bend would otherwise protrude into the keep-out window, the whole
  pattern is shifted outward by
  ``d = chamfer_m - (track_width_m / 2) * (2 - sqrt(2)) > 0``; the W x L window
  stays copper-free and the outer bounding box grows by ``d`` on every side.
* Turn copper polygons are the ``track_width_m / 2`` miter-offset ribbons of
  each turn's centerline.  Adjacent turns meet along a shared cut edge at the
  staircase junction (a diagonal through the corner for square corners, a butt
  cut perpendicular to the chamfer at its midpoint for chamfered corners), so
  the per-turn polygons tile the strip: ``sum(shoelace area)`` equals
  ``track_width_m * centerline_length_m`` (up to floating point).
* ``spacing_m = 0`` is accepted by validation: turns then touch edge-to-edge
  instead of overlapping (use ``spacing_m > 0`` for separated copper; for
  ``turns >= 3`` some per-turn polygons become weakly simple with boundary
  point/edge contact).  Configurations that still produce genuine copper
  overlap (for example chamfered corners with zero spacing) are rejected with
  ``ValueError``.
* ``polygon_m`` vertices are always ordered counter-clockwise in the final
  coordinate frame; the polygon is closed implicitly (last vertex connects to
  the first, the first vertex is not repeated).  ``centerline_m`` is open.

Units and assumptions
---------------------
* Stored/returned lengths are metres, areas m^2, resistance ohm.  The
  ``*_mm`` / ``*_mm2`` properties and :meth:`SpiralSpec.from_mm` are
  presentation helpers only.
* Centerline length is the sum of straight polyline segments.  It ignores
  current crowding, corner current-path shortening, etch undercut/taper and
  terminal/lead-out copper.
* ``dc_resistance_ohm`` uses the ideal 1-D formula
  ``R = rho(T) * L / (w * t)`` with uniform current density.  It excludes
  terminal leads, contact resistance, via barrels and all AC/eddy-current
  effects.  :func:`copper_resistivity_ohm_m` is a linear room-temperature
  approximation only.
* Geometric checks (finite/positive inputs, non-overlap of turns, simple
  polygons, copper-free inner window) are construction checks, not a PCB DRC,
  insulation/voltage-clearance check or thermal sign-off.  Hardware remains
  NOT_RELEASED.

Provenance / licensing
----------------------
Original implementation written for PM-DOS using only the Python standard
library (no shapely/GEOS dependency).  The uniform-pitch rectangular spiral is
a standard textbook layout concept (public-domain geometric idea); no
third-party source code (GPL, LGPL, MIT or otherwise) was copied.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, Sequence

from planarmag.core.constants import COPPER_ALPHA_20_PER_K, COPPER_RHO_20_OHM_M
from planarmag.core.models import CopperPolygon, Point2D

Point = tuple[float, float]
CornerStyle = Literal["square", "chamfer"]
Direction = Literal["ccw", "cw"]
StartEdge = Literal["bottom", "right", "top", "left"]

_TOL_M = 1e-12
_SQRT2 = math.sqrt(2.0)
_ROT: dict[str, tuple[float, float]] = {
    "bottom": (1.0, 0.0),
    "right": (0.0, 1.0),
    "top": (-1.0, 0.0),
    "left": (0.0, -1.0),
}
_RESISTANCE_SCOPE = (
    "spiral copper centerline only (R = rho * L / (w * t)); excludes terminal leads, "
    "contacts, vias, layer transitions and AC/eddy-current effects"
)


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return v


def _unit(dx: float, dy: float) -> Point:
    length = math.hypot(dx, dy)
    if length <= 0.0:
        raise ValueError("cannot normalise a zero-length segment")
    return (dx / length, dy / length)


# ---------------------------------------------------------------------------
# Pure-Python planar geometry helpers (SI metres)
# ---------------------------------------------------------------------------


def point_to_segment_distance(point: Point, a: Point, b: Point) -> float:
    """Euclidean distance (m) from ``point`` to the closed segment ``a``-``b``."""
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    l2 = dx * dx + dy * dy
    if l2 <= 0.0:
        return math.hypot(point[0] - a[0], point[1] - a[1])
    t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / l2
    t = max(0.0, min(1.0, t))
    return math.hypot(point[0] - (a[0] + t * dx), point[1] - (a[1] + t * dy))


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: Point, b: Point, p: Point, tol: float) -> bool:
    return (
        min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol
        and min(a[1], b[1]) - tol <= p[1] <= max(a[1], b[1]) + tol
    )


def segments_intersect(
    a: Point, b: Point, c: Point, d: Point, *, tol: float = _TOL_M
) -> bool:
    """True if closed segments ``a-b`` and ``c-d`` intersect or touch.

    ``tol`` is a distance tolerance in metres (default 1e-12 m) used for
    collinear/touching cases.
    """
    len_ab = math.hypot(b[0] - a[0], b[1] - a[1])
    len_cd = math.hypot(d[0] - c[0], d[1] - c[1])
    if len_ab <= tol:
        return point_to_segment_distance(a, c, d) <= tol
    if len_cd <= tol:
        return point_to_segment_distance(c, a, b) <= tol
    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    t1 = tol * len_ab
    t2 = tol * len_cd
    if ((o1 > t1 and o2 < -t1) or (o1 < -t1 and o2 > t1)) and (
        (o3 > t2 and o4 < -t2) or (o3 < -t2 and o4 > t2)
    ):
        return True
    if abs(o1) <= t1 and _on_segment(a, b, c, tol):
        return True
    if abs(o2) <= t1 and _on_segment(a, b, d, tol):
        return True
    if abs(o3) <= t2 and _on_segment(c, d, a, tol):
        return True
    if abs(o4) <= t2 and _on_segment(c, d, b, tol):
        return True
    return False


def segments_cross_properly(
    a: Point, b: Point, c: Point, d: Point, *, tol: float = _TOL_M
) -> bool:
    """True only for a strict interior crossing (touching/collinear gives False)."""
    len_ab = math.hypot(b[0] - a[0], b[1] - a[1])
    len_cd = math.hypot(d[0] - c[0], d[1] - c[1])
    if len_ab <= tol or len_cd <= tol:
        return False
    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    t1 = tol * len_ab
    t2 = tol * len_cd
    return ((o1 > t1 and o2 < -t1) or (o1 < -t1 and o2 > t1)) and (
        (o3 > t2 and o4 < -t2) or (o3 < -t2 and o4 > t2)
    )


def point_in_polygon(
    point: Point, polygon: Sequence[Point], *, include_boundary: bool = False, tol: float = _TOL_M
) -> bool:
    """Even-odd point-in-polygon test for a simple closed polygon.

    A point within ``tol`` metres of any edge is on the boundary: it returns
    ``include_boundary`` in that case and is never counted as strictly inside.
    """
    n = len(polygon)
    if n < 3:
        return False
    for i in range(n):
        if point_to_segment_distance(point, polygon[i], polygon[(i + 1) % n]) <= tol:
            return include_boundary
    x, y = point
    inside = False
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_cross:
                inside = not inside
    return inside


def shoelace_area(polygon: Sequence[Point]) -> float:
    """Signed shoelace area (m^2); positive for counter-clockwise vertex order."""
    n = len(polygon)
    if n < 3:
        raise ValueError("polygon needs at least 3 vertices")
    twice = 0.0
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        twice += x1 * y2 - x2 * y1
    return 0.5 * twice


def polygon_is_simple(
    polygon: Sequence[Point], *, allow_boundary_touching: bool = False, tol: float = _TOL_M
) -> bool:
    """Check that a closed polygon has no zero-length edges and no self-crossing.

    With ``allow_boundary_touching=False`` (default) any intersection between
    non-adjacent edges -- including touching and collinear overlap -- fails.
    With ``allow_boundary_touching=True`` only strict crossings fail, which
    permits zero-width boundary contact between weakly-simple outlines.
    """
    n = len(polygon)
    if n < 3:
        return False
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if math.hypot(x2 - x1, y2 - y1) <= tol:
            return False
    for i in range(n):
        a = polygon[i]
        b = polygon[(i + 1) % n]
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            c = polygon[j]
            d = polygon[(j + 1) % n]
            if allow_boundary_touching:
                if segments_cross_properly(a, b, c, d, tol=tol):
                    return False
            elif segments_intersect(a, b, c, d, tol=tol):
                return False
    return True


# ---------------------------------------------------------------------------
# Electrical helpers (ideal 1-D)
# ---------------------------------------------------------------------------


def copper_resistivity_ohm_m(
    temperature_c: float = 20.0,
    *,
    rho_20_ohm_m: float = COPPER_RHO_20_OHM_M,
    alpha_20_per_k: float = COPPER_ALPHA_20_PER_K,
) -> float:
    """Linear temperature approximation ``rho(T) = rho20 * (1 + alpha20 * (T - 20))``.

    ``temperature_c`` is in degrees Celsius.  Defaults are the conventional
    annealed-copper values used in this project (``1.724e-8 ohm*m`` at 20 C,
    ``3.93e-3 /K``); this is an engineering approximation, not a material
    specification.
    """
    t = _finite(temperature_c, "temperature_c")
    rho20 = _finite(rho_20_ohm_m, "rho_20_ohm_m")
    alpha = _finite(alpha_20_per_k, "alpha_20_per_k")
    if rho20 <= 0.0:
        raise ValueError("rho_20_ohm_m must be positive")
    if t <= -273.15:
        raise ValueError("temperature_c must be above absolute zero")
    factor = 1.0 + alpha * (t - 20.0)
    if factor <= 0.0:
        raise ValueError("linear resistivity model is non-positive at this temperature")
    return rho20 * factor


def dc_resistance_ohm(
    length_m: float,
    track_width_m: float,
    copper_thickness_m: float,
    *,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
) -> float:
    """Ideal 1-D DC resistance ``rho * length / (width * thickness)`` in ohm.

    Excludes terminal leads/contact resistance, vias and AC effects; assumes
    uniform current density and a rectangular cross-section.
    """
    length = _finite(length_m, "length_m")
    width = _finite(track_width_m, "track_width_m")
    thickness = _finite(copper_thickness_m, "copper_thickness_m")
    rho = _finite(rho_ohm_m, "rho_ohm_m")
    if length <= 0.0:
        raise ValueError("length_m must be positive")
    if width <= 0.0:
        raise ValueError("track_width_m must be positive")
    if thickness <= 0.0:
        raise ValueError("copper_thickness_m must be positive")
    if rho <= 0.0:
        raise ValueError("rho_ohm_m must be positive")
    return rho * length / (width * thickness)


# ---------------------------------------------------------------------------
# Specification and results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpiralSpec:
    """Geometric description of one open single-layer rectangular spiral.

    Parameters
    ----------
    turns:
        Positive integer number of turns (>= 1).
    track_width_m:
        Copper trace width (> 0).
    spacing_m:
        Edge-to-edge gap between adjacent turns (>= 0; 0 means touching edges
        and is only checked for non-overlap, not electrical separation).
    inner_width_m, inner_length_m:
        Copper-free rectangular keep-out window along final x and y (> 0).
    layer:
        Copper layer label, e.g. ``"L1"`` (metadata only).
    direction:
        ``"ccw"`` or ``"cw"`` travel sense from inner to outer terminal.
    start_edge:
        Window edge holding the inner terminal: ``"bottom"``, ``"right"``,
        ``"top"`` or ``"left"``.
    corner_style:
        ``"square"`` (90-degree mitred corners) or ``"chamfer"`` (45-degree
        straight chamfers of leg length ``chamfer_m``; not an arc).
    chamfer_m:
        Chamfer leg length (> 0 and > ``track_width_m * (2 - sqrt(2)) / 2``
        for ``"chamfer"``; must be 0 for ``"square"``).
    origin_x_m, origin_y_m:
        Translation applied to all returned coordinates (default 0).
    """

    turns: int
    track_width_m: float
    spacing_m: float
    inner_width_m: float
    inner_length_m: float
    layer: str = "L1"
    direction: Direction = "ccw"
    start_edge: StartEdge = "bottom"
    corner_style: CornerStyle = "square"
    chamfer_m: float = 0.0
    origin_x_m: float = 0.0
    origin_y_m: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.turns, bool) or not isinstance(self.turns, int) or self.turns < 1:
            raise ValueError(f"turns must be a positive integer, got {self.turns!r}")
        width = _finite(self.track_width_m, "track_width_m")
        if width <= 0.0:
            raise ValueError(f"track_width_m must be positive, got {self.track_width_m!r}")
        spacing = _finite(self.spacing_m, "spacing_m")
        if spacing < 0.0:
            raise ValueError(f"spacing_m must be >= 0, got {self.spacing_m!r}")
        inner_w = _finite(self.inner_width_m, "inner_width_m")
        inner_l = _finite(self.inner_length_m, "inner_length_m")
        if inner_w <= 0.0:
            raise ValueError(f"inner_width_m must be positive, got {self.inner_width_m!r}")
        if inner_l <= 0.0:
            raise ValueError(f"inner_length_m must be positive, got {self.inner_length_m!r}")
        _finite(self.origin_x_m, "origin_x_m")
        _finite(self.origin_y_m, "origin_y_m")
        if not isinstance(self.layer, str) or not self.layer.strip():
            raise ValueError("layer must be a non-empty string")
        if self.direction not in ("ccw", "cw"):
            raise ValueError(f"direction must be 'ccw' or 'cw', got {self.direction!r}")
        if self.start_edge not in ("bottom", "right", "top", "left"):
            raise ValueError(
                f"start_edge must be 'bottom', 'right', 'top' or 'left', got {self.start_edge!r}"
            )
        if self.corner_style not in ("square", "chamfer"):
            raise ValueError(
                f"corner_style must be 'square' or 'chamfer', got {self.corner_style!r}"
            )
        chamfer = _finite(self.chamfer_m, "chamfer_m")
        if chamfer < 0.0:
            raise ValueError(f"chamfer_m must be >= 0, got {self.chamfer_m!r}")
        if self.corner_style == "chamfer":
            if chamfer <= 0.0:
                raise ValueError("chamfer_m must be > 0 when corner_style='chamfer'")
            min_chamfer = 0.5 * width * (2.0 - _SQRT2)
            if chamfer <= min_chamfer * (1.0 + 1e-12):
                raise ValueError(
                    "chamfer_m must exceed track_width_m * (2 - sqrt(2)) / 2 = "
                    f"{min_chamfer:.9g} m so the inner offset does not collapse, got {chamfer:.9g} m"
                )
        elif chamfer != 0.0:
            raise ValueError("chamfer_m must be 0 when corner_style='square'")

    @property
    def pitch_m(self) -> float:
        """Centerline pitch ``track_width_m + spacing_m`` in metres."""
        return self.track_width_m + self.spacing_m

    @classmethod
    def from_mm(
        cls,
        *,
        turns: int,
        track_width_mm: float,
        spacing_mm: float,
        inner_width_mm: float,
        inner_length_mm: float,
        layer: str = "L1",
        direction: Direction = "ccw",
        start_edge: StartEdge = "bottom",
        corner_style: CornerStyle = "square",
        chamfer_mm: float = 0.0,
        origin_x_mm: float = 0.0,
        origin_y_mm: float = 0.0,
    ) -> "SpiralSpec":
        """Presentation helper: build a spec from millimetre values."""
        scale = 1e-3
        return cls(
            turns=turns,
            track_width_m=_finite(track_width_mm, "track_width_mm") * scale,
            spacing_m=_finite(spacing_mm, "spacing_mm") * scale,
            inner_width_m=_finite(inner_width_mm, "inner_width_mm") * scale,
            inner_length_m=_finite(inner_length_mm, "inner_length_mm") * scale,
            layer=layer,
            direction=direction,
            start_edge=start_edge,
            corner_style=corner_style,
            chamfer_m=_finite(chamfer_mm, "chamfer_mm") * scale,
            origin_x_m=_finite(origin_x_mm, "origin_x_mm") * scale,
            origin_y_m=_finite(origin_y_mm, "origin_y_mm") * scale,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "turns": self.turns,
            "track_width_m": self.track_width_m,
            "spacing_m": self.spacing_m,
            "pitch_m": self.pitch_m,
            "inner_width_m": self.inner_width_m,
            "inner_length_m": self.inner_length_m,
            "layer": self.layer,
            "direction": self.direction,
            "start_edge": self.start_edge,
            "corner_style": self.corner_style,
            "chamfer_m": self.chamfer_m,
            "origin_x_m": self.origin_x_m,
            "origin_y_m": self.origin_y_m,
        }


@dataclass(frozen=True)
class SpiralTurn:
    """One turn of the spiral: centerline polyline and closed copper polygon."""

    turn_index: int
    centerline_m: tuple[Point, ...]
    polygon_m: tuple[Point, ...]
    centerline_length_m: float
    copper_area_m2: float

    @property
    def segments_m(self) -> tuple[tuple[Point, Point], ...]:
        """Centerline segments ``((x1, y1), (x2, y2))`` of this turn in metres."""
        pts = self.centerline_m
        return tuple((pts[i], pts[i + 1]) for i in range(len(pts) - 1))

    @property
    def centerline_length_mm(self) -> float:
        return self.centerline_length_m * 1e3

    @property
    def copper_area_mm2(self) -> float:
        return self.copper_area_m2 * 1e6

    def as_dict(self) -> dict[str, Any]:
        return {
            "turn_index": self.turn_index,
            "centerline_m": [[p[0], p[1]] for p in self.centerline_m],
            "segments_m": [[[a[0], a[1]], [b[0], b[1]]] for a, b in self.segments_m],
            "polygon_m": [[p[0], p[1]] for p in self.polygon_m],
            "centerline_length_m": self.centerline_length_m,
            "copper_area_m2": self.copper_area_m2,
        }


@dataclass(frozen=True)
class SpiralWinding:
    """Generated single-layer spiral winding (all values in SI units)."""

    spec: SpiralSpec
    turns: tuple[SpiralTurn, ...]
    centerline_m: tuple[Point, ...]
    length_m: float
    copper_area_m2: float
    inner_window_m: tuple[Point, ...]

    @property
    def layer(self) -> str:
        return self.spec.layer

    @property
    def direction(self) -> str:
        return self.spec.direction

    @property
    def start_edge(self) -> str:
        return self.spec.start_edge

    @property
    def pitch_m(self) -> float:
        return self.spec.pitch_m

    @property
    def length_mm(self) -> float:
        return self.length_m * 1e3

    @property
    def copper_area_mm2(self) -> float:
        return self.copper_area_m2 * 1e6

    @property
    def segments_m(self) -> tuple[tuple[Point, Point], ...]:
        """Full open centerline segments from inner to outer terminal (metres)."""
        pts = self.centerline_m
        return tuple((pts[i], pts[i + 1]) for i in range(len(pts) - 1))

    @property
    def polygons_m(self) -> tuple[tuple[Point, ...], ...]:
        """Per-turn CCW copper polygons (closed implicitly, metres)."""
        return tuple(t.polygon_m for t in self.turns)

    @property
    def terminals_m(self) -> tuple[Point, Point]:
        """Centerline endpoints ``(inner_terminal, outer_terminal)`` in metres."""
        return (self.centerline_m[0], self.centerline_m[-1])

    @property
    def bounding_box_m(self) -> dict[str, float]:
        """Copper polygon bounding box (metres), keys like ``array_bounding_box``."""
        polys = self.polygons_m
        xs = [p[0] for poly in polys for p in poly]
        ys = [p[1] for poly in polys for p in poly]
        return {
            "x_min_m": min(xs),
            "x_max_m": max(xs),
            "y_min_m": min(ys),
            "y_max_m": max(ys),
        }

    @property
    def width_m(self) -> float:
        bb = self.bounding_box_m
        return bb["x_max_m"] - bb["x_min_m"]

    @property
    def height_m(self) -> float:
        bb = self.bounding_box_m
        return bb["y_max_m"] - bb["y_min_m"]

    def dc_resistance_ohm(
        self,
        copper_thickness_m: float,
        *,
        rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    ) -> float:
        """Ideal DC resistance of the spiral centerline copper in ohm.

        ``R = rho * length / (track_width * copper_thickness)`` with uniform
        current density.  Excludes terminal lead-outs, contact resistance, via
        barrels/layer transitions and AC effects.  Pass
        ``rho_ohm_m=copper_resistivity_ohm_m(T)`` for a temperature-adjusted
        resistivity.
        """
        return dc_resistance_ohm(
            self.length_m,
            self.spec.track_width_m,
            copper_thickness_m,
            rho_ohm_m=rho_ohm_m,
        )

    def to_copper_polygons(
        self, *, polygon_id_prefix: str | None = None, net: str | None = None
    ) -> list[CopperPolygon]:
        """Convert the per-turn polygons to protocol ``CopperPolygon`` objects."""
        prefix = polygon_id_prefix or f"spiral-{self.spec.layer}"
        return [
            CopperPolygon(
                polygon_id=f"{prefix}-t{t.turn_index + 1}",
                layer_id=self.spec.layer,
                net=net,
                role="winding",
                points_m=[Point2D(x_m=p[0], y_m=p[1]) for p in t.polygon_m],
            )
            for t in self.turns
        ]

    def as_dict(self) -> dict[str, Any]:
        return {
            "units": "SI (m, m^2, ohm)",
            "spec": self.spec.as_dict(),
            "centerline_m": [[p[0], p[1]] for p in self.centerline_m],
            "turns": [t.as_dict() for t in self.turns],
            "terminals_m": [[self.terminals_m[0][0], self.terminals_m[0][1]], [self.terminals_m[1][0], self.terminals_m[1][1]]],
            "length_m": self.length_m,
            "copper_area_m2": self.copper_area_m2,
            "inner_window_m": [[p[0], p[1]] for p in self.inner_window_m],
            "bounding_box_m": self.bounding_box_m,
            "dc_resistance_scope": _RESISTANCE_SCOPE,
        }


# ---------------------------------------------------------------------------
# Internal construction helpers (base frame: CCW, start edge = bottom)
# ---------------------------------------------------------------------------


def _corner_offsets(pt: Point, t_in: Point, t_out: Point, half: float) -> tuple[Point, Point]:
    """Left/right miter points at a corner given incoming/outgoing unit tangents.

    For a pure butt cap use ``t_in == t_out``.  Supports left turns of angle
    strictly below 180 degrees (all spiral corners are 45 or 90 degrees).
    """
    n_in = (-t_in[1], t_in[0])
    n_out = (-t_out[1], t_out[0])
    denom = 1.0 + t_in[0] * t_out[0] + t_in[1] * t_out[1]
    if denom <= 1e-9:
        raise ValueError("cannot offset a 180-degree fold")
    ux = (n_in[0] + n_out[0]) / denom
    uy = (n_in[1] + n_out[1]) / denom
    left = (pt[0] + half * ux, pt[1] + half * uy)
    right = (pt[0] - half * ux, pt[1] - half * uy)
    return left, right


def _offset_turn_polygon(
    pts: Sequence[Point],
    start_tangents: tuple[Point, Point],
    end_tangents: tuple[Point, Point],
    half: float,
) -> tuple[Point, ...]:
    """Miter-offset ribbon polygon (CCW) around a strictly left-turning polyline."""
    seg_t = [
        _unit(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        for i in range(len(pts) - 1)
    ]
    start_l, start_r = _corner_offsets(pts[0], start_tangents[0], start_tangents[1], half)
    end_l, end_r = _corner_offsets(pts[-1], end_tangents[0], end_tangents[1], half)
    left_chain: list[Point] = [start_l]
    right_chain: list[Point] = [start_r]
    for i in range(1, len(pts) - 1):
        left, right = _corner_offsets(pts[i], seg_t[i - 1], seg_t[i], half)
        left_chain.append(left)
        right_chain.append(right)
    left_chain.append(end_l)
    right_chain.append(end_r)
    return tuple(right_chain + list(reversed(left_chain)))


def _append_unique(pts: list[Point], pt: Point) -> None:
    if not pts:
        pts.append(pt)
        return
    if math.hypot(pt[0] - pts[-1][0], pt[1] - pts[-1][1]) > 1e-15:
        pts.append(pt)


def _check_centerline(points: Sequence[Point], tol: float = _TOL_M) -> None:
    """Reject zero-length, collinear-consecutive or self-intersecting centerlines."""
    m = len(points) - 1
    for i in range(m):
        if math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1]) <= tol:
            raise ValueError(f"centerline segment {i} has zero length")
    for i in range(m - 1):
        t1 = _unit(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1])
        t2 = _unit(points[i + 2][0] - points[i + 1][0], points[i + 2][1] - points[i + 1][1])
        if abs(t1[0] * t2[1] - t1[1] * t2[0]) <= 1e-9:
            raise ValueError(f"centerline has collinear consecutive segments at vertex {i + 1}")
    for i in range(m):
        for j in range(i + 2, m):
            if segments_intersect(points[i], points[i + 1], points[j], points[j + 1], tol=tol):
                raise ValueError(
                    f"spiral centerline self-intersects between segments {i} and {j}"
                )


def _segments_collinear_overlap(
    a: Point, b: Point, c: Point, d: Point, *, tol: float = _TOL_M
) -> bool:
    """True if ``c-d`` lies on the same line as ``a-b`` and overlaps it with positive length."""
    len_ab = math.hypot(b[0] - a[0], b[1] - a[1])
    if len_ab <= tol:
        return False
    if abs(_orient(a, b, c)) / len_ab > tol or abs(_orient(a, b, d)) / len_ab > tol:
        return False
    ux = (b[0] - a[0]) / len_ab
    uy = (b[1] - a[1]) / len_ab
    tc = (c[0] - a[0]) * ux + (c[1] - a[1]) * uy
    td = (d[0] - a[0]) * ux + (d[1] - a[1]) * uy
    lo = max(0.0, min(tc, td))
    hi = min(len_ab, max(tc, td))
    return hi - lo > tol


def _turn_overlap_probes(poly: Sequence[Point], edges: Sequence[tuple[Point, Point]]) -> list[Point]:
    """Points that must not lie strictly inside another turn: vertices, edge midpoints and
    inward edge offsets (CCW polygon interior is to the left of each directed edge)."""
    probes: list[Point] = list(poly)
    inward = 1e-9
    for a, b in edges:
        mx = 0.5 * (a[0] + b[0])
        my = 0.5 * (a[1] + b[1])
        probes.append((mx, my))
        dx = b[0] - a[0]
        dy = b[1] - a[1]
        length = math.hypot(dx, dy)
        if length > 0.0:
            probes.append((mx - inward * dy / length, my + inward * dx / length))
    return probes


def _check_turns_non_overlapping(
    polygons: Sequence[Sequence[Point]], spacing_m: float, tol: float = _TOL_M
) -> None:
    """Validate inter-turn clearance.

    Adjacent turns always share their junction cut edge (collinear overlap of the
    shared edge and coincident cut-edge end points).  With ``spacing_m > 0`` no
    other contact is allowed (non-adjacent turns must be strictly disjoint).
    With ``spacing_m == 0`` turns are allowed to touch along edges / at points,
    but strict crossings and interior overlap are still rejected.
    """
    n_turns = len(polygons)
    edges = [
        [(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))]
        for poly in polygons
    ]
    touching_allowed = spacing_m <= 0.0
    for a in range(n_turns):
        for b in range(a + 1, n_turns):
            adjacent = b == a + 1
            for ea in edges[a]:
                for eb in edges[b]:
                    if segments_cross_properly(ea[0], ea[1], eb[0], eb[1], tol=tol):
                        raise ValueError(
                            f"copper polygons of turns {a} and {b} cross; turns overlap"
                        )
                    if segments_intersect(ea[0], ea[1], eb[0], eb[1], tol=tol):
                        shared_endpoint = any(
                            math.hypot(p[0] - q[0], p[1] - q[1]) <= tol
                            for p in (ea[0], ea[1])
                            for q in (eb[0], eb[1])
                        )
                        collinear = _segments_collinear_overlap(
                            ea[0], ea[1], eb[0], eb[1], tol=tol
                        )
                        if not touching_allowed and not (
                            (adjacent and shared_endpoint) or (adjacent and collinear)
                        ):
                            raise ValueError(
                                f"turns {a} and {b} touch or overlap outside their shared "
                                "junction edge (increase spacing_m)"
                            )
            probes_a = _turn_overlap_probes(polygons[a], edges[a])
            probes_b = _turn_overlap_probes(polygons[b], edges[b])
            for pt in probes_b:
                if point_in_polygon(pt, polygons[a], include_boundary=False, tol=tol):
                    raise ValueError(f"turn {b} overlaps the interior of turn {a}")
            for pt in probes_a:
                if point_in_polygon(pt, polygons[b], include_boundary=False, tol=tol):
                    raise ValueError(f"turn {a} overlaps the interior of turn {b}")


def _check_window_clear(
    polygons: Sequence[Sequence[Point]], half_w: float, half_l: float, tol: float = _TOL_M
) -> None:
    """Verify that copper does not enter the open inner keep-out window."""
    rect = [(-half_w, -half_l), (half_w, -half_l), (half_w, half_l), (-half_w, half_l)]
    rect_edges = [(rect[i], rect[(i + 1) % 4]) for i in range(4)]
    for idx, poly in enumerate(polygons):
        for x, y in poly:
            if -half_w + tol < x < half_w - tol and -half_l + tol < y < half_l - tol:
                raise ValueError(f"copper polygon {idx} vertex intrudes into the inner window")
        if point_in_polygon((0.0, 0.0), poly, include_boundary=False, tol=tol):
            raise ValueError(f"copper polygon {idx} covers the inner window centre")
        n = len(poly)
        for i in range(n):
            a = poly[i]
            b = poly[(i + 1) % n]
            mx = 0.5 * (a[0] + b[0])
            my = 0.5 * (a[1] + b[1])
            if -half_w + tol < mx < half_w - tol and -half_l + tol < my < half_l - tol:
                raise ValueError(f"copper polygon {idx} edge intrudes into the inner window")
            for r0, r1 in rect_edges:
                if segments_cross_properly(a, b, r0, r1, tol=tol):
                    raise ValueError(f"copper polygon {idx} crosses the inner window boundary")


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------


def generate_spiral_winding(spec: SpiralSpec) -> SpiralWinding:
    """Generate the spiral centerline, per-turn copper polygons and metrics.

    All returned coordinates are metres.  Raises ``ValueError`` if the inputs
    are invalid or the requested geometry is infeasible (window too small for
    the spacing/chamfer, collapsed offset, self-intersection, turn overlap or
    copper intruding into the inner window).
    """
    if not isinstance(spec, SpiralSpec):
        raise TypeError("spec must be a SpiralSpec instance")

    n_turns = spec.turns
    w = float(spec.track_width_m)
    s = float(spec.spacing_m)
    p = w + s
    half = 0.5 * w
    n_legs = 4 * n_turns

    if spec.corner_style == "chamfer":
        c = float(spec.chamfer_m)
        shift = c - 0.5 * w * (2.0 - _SQRT2)
        if shift <= 0.0:
            raise ValueError("chamfer_m is too small: window compensation is non-positive")
    else:
        c = 0.0
        shift = 0.0

    # Base frame is always CCW starting on the bottom edge; rotation is applied at the end.
    swap = spec.start_edge in ("left", "right")
    w_base, l_base = (
        (spec.inner_length_m, spec.inner_width_m)
        if swap
        else (spec.inner_width_m, spec.inner_length_m)
    )
    a0 = 0.5 * w_base + half + shift
    b0 = 0.5 * l_base + half + shift
    a = [a0 + k * p for k in range(n_turns)]
    b = [b0 + k * p for k in range(n_turns)]

    # Untrimmed base centerline vertices V[0..4N].
    verts: list[Point] = [(-a[0] + p, -b[0])]
    for k in range(n_turns):
        verts.append((a[k], -b[k]))
        verts.append((a[k], b[k]))
        verts.append((-a[k], b[k]))
        verts.append((-a[k], -b[k + 1] if k < n_turns - 1 else -b[k]))
    if len(verts) != n_legs + 1:  # pragma: no cover - internal invariant
        raise AssertionError("internal vertex count mismatch")

    # Base legs must strictly follow the +x, +y, -x, -y pattern and keep a positive
    # straight part after corner trims; otherwise the offset construction is invalid.
    axis_dirs = ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))
    leg_len: list[float] = []
    dirs: list[Point] = []
    for j in range(n_legs):
        dx = verts[j + 1][0] - verts[j][0]
        dy = verts[j + 1][1] - verts[j][1]
        ex, ey = axis_dirs[j % 4]
        signed_len = dx * ex + dy * ey
        if signed_len <= 0.0 or abs(dx * ey - dy * ex) > 1e-9 * max(1e-12, abs(dx) + abs(dy)):
            raise ValueError(
                f"spiral geometry is infeasible: centerline leg {j} is degenerate or reversed "
                f"(signed length {signed_len:.6g} m). The inner window extent along the start "
                "edge must exceed spacing_m (plus chamfer trims); increase "
                "inner_width_m/inner_length_m, reduce spacing_m or check turns"
            )
        leg_len.append(signed_len)
        trim_start = c if j >= 1 else 0.0
        trim_end = c if j <= n_legs - 2 else 0.0
        if leg_len[j] <= trim_start + trim_end + 1e-15:
            raise ValueError(
                f"spiral geometry is infeasible: centerline leg {j} has length "
                f"{leg_len[j]:.6g} m, which must exceed corner trims "
                f"{trim_start + trim_end:.6g} m (increase inner_width_m/inner_length_m, "
                "reduce spacing_m/track_width_m/chamfer_m, or check turns)"
            )
        dirs.append(_unit(dx, dy))

    # Trim points at every interior corner (for square corners c = 0: all coincide with V[j]).
    minus: dict[int, Point] = {}
    plus: dict[int, Point] = {}
    mid: dict[int, Point] = {}
    for j in range(1, n_legs):
        ux, uy = dirs[j - 1]
        vx, vy = dirs[j]
        m = (verts[j][0] - c * ux, verts[j][1] - c * uy)
        pl = (verts[j][0] + c * vx, verts[j][1] + c * vy)
        minus[j] = m
        plus[j] = pl
        mid[j] = (0.5 * (m[0] + pl[0]), 0.5 * (m[1] + pl[1]))

    def chamfer_tangent(j: int) -> Point:
        return _unit(dirs[j - 1][0] + dirs[j][0], dirs[j - 1][1] + dirs[j][1])

    # Per-turn centerline polylines and boundary tangents for the cut edges.
    turn_base: list[list[Point]] = []
    turn_tangents: list[tuple[tuple[Point, Point], tuple[Point, Point]]] = []
    for k in range(n_turns):
        j0 = 4 * k
        j1 = 4 * k + 4
        pts: list[Point] = []
        if k == 0:
            _append_unique(pts, verts[0])
            start_t = (dirs[0], dirs[0])
        else:
            _append_unique(pts, mid[j0])
            _append_unique(pts, plus[j0])
            if c > 0.0:
                t_ch = chamfer_tangent(j0)
                start_t = (t_ch, t_ch)
            else:
                start_t = (dirs[j0 - 1], dirs[j0])
        for j in range(j0 + 1, j1):
            _append_unique(pts, minus[j])
            _append_unique(pts, plus[j])
        if k == n_turns - 1:
            _append_unique(pts, verts[j1])
            end_t = (dirs[j1 - 1], dirs[j1 - 1])
        else:
            _append_unique(pts, minus[j1])
            _append_unique(pts, mid[j1])
            if c > 0.0:
                t_ch = chamfer_tangent(j1)
                end_t = (t_ch, t_ch)
            else:
                end_t = (dirs[j1 - 1], dirs[j1])
        turn_base.append(pts)
        turn_tangents.append((start_t, end_t))

    # Full base centerline (open polyline, inner -> outer terminal).
    full_base: list[Point] = []
    _append_unique(full_base, verts[0])
    for j in range(1, n_legs):
        _append_unique(full_base, minus[j])
        _append_unique(full_base, plus[j])
    _append_unique(full_base, verts[n_legs])

    # Base copper polygons (CCW in the base frame, all left turns).
    polygon_base: list[tuple[Point, ...]] = []
    for k in range(n_turns):
        pts = turn_base[k]
        start_t, end_t = turn_tangents[k]
        polygon_base.append(_offset_turn_polygon(pts, start_t, end_t, half))

    # Rigid transform to final centred frame: optional x mirror (cw), then rotation, then origin.
    cos_phi, sin_phi = _ROT[spec.start_edge]
    mirror = spec.direction == "cw"

    def to_centred(pt: Point) -> Point:
        x, y = pt
        if mirror:
            x = -x
        return (cos_phi * x - sin_phi * y, sin_phi * x + cos_phi * y)

    full_centred = [to_centred(pt) for pt in full_base]
    turns_centred = [[to_centred(pt) for pt in pts] for pts in turn_base]
    polys_centred: list[tuple[Point, ...]] = []
    for poly in polygon_base:
        tp = [to_centred(pt) for pt in poly]
        if shoelace_area(tp) < 0.0:
            tp.reverse()
        polys_centred.append(tuple(tp))

    # Geometric validation in the centred final frame (isometry-invariant checks).
    _check_centerline(full_centred)
    for k, poly in enumerate(polys_centred):
        if not polygon_is_simple(poly, allow_boundary_touching=(s == 0.0)):
            raise ValueError(
                f"turn {k} copper polygon self-intersects; adjust chamfer_m, track_width_m "
                "or the inner window / spacing"
            )
    _check_turns_non_overlapping(polys_centred, s)
    half_w = 0.5 * spec.inner_width_m
    half_l = 0.5 * spec.inner_length_m
    _check_window_clear(polys_centred, half_w, half_l)

    ox = float(spec.origin_x_m)
    oy = float(spec.origin_y_m)

    def shifted(pt: Point) -> Point:
        return (pt[0] + ox, pt[1] + oy)

    full_final = tuple(shifted(pt) for pt in full_centred)
    polys_final = [tuple(shifted(pt) for pt in poly) for poly in polys_centred]
    window_final = tuple(
        shifted(pt) for pt in ((-half_w, -half_l), (half_w, -half_l), (half_w, half_l), (-half_w, half_l))
    )

    turns: list[SpiralTurn] = []
    for k in range(n_turns):
        cl = tuple(shifted(pt) for pt in turns_centred[k])
        length = sum(
            math.hypot(cl[i + 1][0] - cl[i][0], cl[i + 1][1] - cl[i][1])
            for i in range(len(cl) - 1)
        )
        poly = polys_final[k]
        area = shoelace_area(poly)
        if area <= 0.0:  # pragma: no cover - guarded by simplicity check
            raise ValueError(f"turn {k} copper polygon has non-positive area")
        turns.append(
            SpiralTurn(
                turn_index=k,
                centerline_m=cl,
                polygon_m=poly,
                centerline_length_m=length,
                copper_area_m2=area,
            )
        )

    total_length = sum(t.centerline_length_m for t in turns)
    total_area = sum(t.copper_area_m2 for t in turns)
    return SpiralWinding(
        spec=spec,
        turns=tuple(turns),
        centerline_m=full_final,
        length_m=total_length,
        copper_area_m2=total_area,
        inner_window_m=window_final,
    )
