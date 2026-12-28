"""Tests for the pure-Python rectangular / 45-degree chamfered planar spiral geometry.

All hand calculations below use millimetres at the boundary and metres internally;
expected values are derived analytically in the comments next to each assertion.
"""

from __future__ import annotations

import math
import unittest

from planarmag.geometry.spiral import (
    SpiralSpec,
    copper_resistivity_ohm_m,
    dc_resistance_ohm,
    generate_spiral_winding,
    point_in_polygon,
    point_to_segment_distance,
    polygon_is_simple,
    segments_cross_properly,
    segments_intersect,
    shoelace_area,
)

MM = 1e-3
SQRT2 = math.sqrt(2.0)


def _to_mm(points):
    return [(x / MM, y / MM) for x, y in points]


class TestPlanarGeometryHelpers(unittest.TestCase):
    def test_shoelace_area_sign_and_value(self):
        square = [(0.0, 0.0), (2.0, 0.0), (2.0, 1.0), (0.0, 1.0)]
        self.assertAlmostEqual(shoelace_area(square), 2.0, places=12)
        self.assertAlmostEqual(shoelace_area(list(reversed(square))), -2.0, places=12)
        triangle = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]
        self.assertAlmostEqual(shoelace_area(triangle), 0.5, places=12)
        with self.assertRaises(ValueError):
            shoelace_area([(0.0, 0.0), (1.0, 0.0)])

    def test_segment_intersection_and_proper_crossing(self):
        # crossing diagonals
        a, b = (0.0, 0.0), (2.0, 2.0)
        c, d = (0.0, 2.0), (2.0, 0.0)
        self.assertTrue(segments_intersect(a, b, c, d))
        self.assertTrue(segments_cross_properly(a, b, c, d))
        # parallel disjoint segments
        self.assertFalse(segments_intersect((0.0, 0.0), (2.0, 0.0), (0.0, 1.0), (2.0, 1.0)))
        self.assertFalse(segments_cross_properly((0.0, 0.0), (2.0, 0.0), (0.0, 1.0), (2.0, 1.0)))
        # T-junction: touching, not a proper crossing
        self.assertTrue(segments_intersect((0.0, 0.0), (2.0, 0.0), (1.0, 0.0), (1.0, 1.0)))
        self.assertFalse(segments_cross_properly((0.0, 0.0), (2.0, 0.0), (1.0, 0.0), (1.0, 1.0)))
        # collinear overlap
        self.assertTrue(segments_intersect((0.0, 0.0), (2.0, 0.0), (1.0, 0.0), (3.0, 0.0)))
        self.assertFalse(segments_cross_properly((0.0, 0.0), (2.0, 0.0), (1.0, 0.0), (3.0, 0.0)))
        # shared endpoint only
        self.assertTrue(segments_intersect((0.0, 0.0), (1.0, 0.0), (1.0, 0.0), (1.0, 1.0)))
        self.assertFalse(segments_cross_properly((0.0, 0.0), (1.0, 0.0), (1.0, 0.0), (1.0, 1.0)))
        # collinear but disjoint
        self.assertFalse(segments_intersect((0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0)))

    def test_polygon_is_simple_and_point_in_polygon(self):
        square = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)]
        bowtie = [(0.0, 0.0), (2.0, 2.0), (2.0, 0.0), (0.0, 2.0)]
        self.assertTrue(polygon_is_simple(square))
        self.assertFalse(polygon_is_simple(bowtie))
        self.assertFalse(polygon_is_simple(bowtie, allow_boundary_touching=True))
        # zero-length edge
        degenerate = [(0.0, 0.0), (1.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        self.assertFalse(polygon_is_simple(degenerate))
        self.assertTrue(point_in_polygon((1.0, 1.0), square))
        self.assertFalse(point_in_polygon((3.0, 1.0), square))
        self.assertFalse(point_in_polygon((0.0, 1.0), square))
        self.assertTrue(point_in_polygon((0.0, 1.0), square, include_boundary=True))
        self.assertAlmostEqual(
            point_to_segment_distance((0.0, 1.0), (0.0, 0.0), (2.0, 0.0)), 1.0, places=12
        )
        # nearest point is an endpoint when the projection falls outside the segment
        self.assertAlmostEqual(
            point_to_segment_distance((3.0, 4.0), (0.0, 0.0), (1.0, 0.0)), math.hypot(2.0, 4.0), places=12
        )


class TestSpiralTwoTurns(unittest.TestCase):
    """Hand-calculated 2-turn case: W=4mm, L=6mm, w=0.5mm, s=0.5mm -> p=1mm.

    a0 = W/2 + w/2 = 2.25mm, b0 = L/2 + w/2 = 3.25mm, a1 = 3.25mm, b1 = 4.25mm.
    """

    def setUp(self):
        self.spec = SpiralSpec(
            turns=2,
            track_width_m=0.5e-3,
            spacing_m=0.5e-3,
            inner_width_m=4.0e-3,
            inner_length_m=6.0e-3,
            layer="L1",
            direction="ccw",
            start_edge="bottom",
        )
        self.winding = generate_spiral_winding(self.spec)

    def _assert_points_mm(self, actual, expected_mm):
        self.assertEqual(len(actual), len(expected_mm))
        for (x, y), (ex, ey) in zip(actual, expected_mm):
            self.assertAlmostEqual(x / MM, ex, places=9)
            self.assertAlmostEqual(y / MM, ey, places=9)

    def test_hand_calculated_centerline_length(self):
        # L = 4*N*(a0 + b0 + (N-1)*p) - p = 8*(2.25 + 3.25 + 1) - 1 = 51 mm
        self.assertAlmostEqual(self.winding.length_m, 51.0e-3, places=12)
        self.assertAlmostEqual(self.winding.length_mm, 51.0, places=9)
        self.assertEqual(len(self.winding.turns), 2)
        # turn 0: 3.5 + 6.5 + 4.5 + 7.5 = 22 mm
        self.assertAlmostEqual(self.winding.turns[0].centerline_length_m, 22.0e-3, places=12)
        self.assertAlmostEqual(self.winding.turns[0].centerline_length_mm, 22.0, places=9)
        # turn 1: 5.5 + 8.5 + 6.5 + 8.5 = 29 mm
        self.assertAlmostEqual(self.winding.turns[1].centerline_length_m, 29.0e-3, places=12)
        self.assertAlmostEqual(self.winding.turns[1].centerline_length_mm, 29.0, places=9)
        self.assertEqual(len(self.winding.turns[0].segments_m), 4)
        self.assertEqual(len(self.winding.turns[1].segments_m), 4)
        self.assertEqual(len(self.winding.segments_m), 8)
        self.assertAlmostEqual(self.winding.pitch_m, 1.0e-3, places=15)

    def test_hand_calculated_centerline_vertices(self):
        expected_mm = [
            (-1.25, -3.25),
            (2.25, -3.25),
            (2.25, 3.25),
            (-2.25, 3.25),
            (-2.25, -4.25),
            (3.25, -4.25),
            (3.25, 4.25),
            (-3.25, 4.25),
            (-3.25, -4.25),
        ]
        self._assert_points_mm(self.winding.centerline_m, expected_mm)
        self._assert_points_mm(self.winding.turns[0].centerline_m, expected_mm[:5])
        self._assert_points_mm(self.winding.turns[1].centerline_m, expected_mm[4:])

    def test_hand_calculated_polygon_vertices_and_shoelace_area(self):
        expected_turn0_mm = [
            (-1.25, -3.5),
            (2.5, -3.5),
            (2.5, 3.5),
            (-2.5, 3.5),
            (-2.5, -4.5),
            (-2.0, -4.0),
            (-2.0, 3.0),
            (2.0, 3.0),
            (2.0, -3.0),
            (-1.25, -3.0),
        ]
        expected_turn1_mm = [
            (-2.5, -4.5),
            (3.5, -4.5),
            (3.5, 4.5),
            (-3.5, 4.5),
            (-3.5, -4.25),
            (-3.0, -4.25),
            (-3.0, 4.0),
            (3.0, 4.0),
            (3.0, -4.0),
            (-2.0, -4.0),
        ]
        self._assert_points_mm(self.winding.turns[0].polygon_m, expected_turn0_mm)
        self._assert_points_mm(self.winding.turns[1].polygon_m, expected_turn1_mm)

        t0, t1 = self.winding.turns
        self.assertGreater(shoelace_area(t0.polygon_m), 0.0)
        self.assertGreater(shoelace_area(t1.polygon_m), 0.0)
        # strip area = width * centerline length: 0.5mm * 22mm = 11mm^2; 0.5mm * 29mm = 14.5mm^2
        self.assertAlmostEqual(t0.copper_area_m2, 11.0e-6, places=12)
        self.assertAlmostEqual(t1.copper_area_m2, 14.5e-6, places=12)
        self.assertAlmostEqual(t0.copper_area_mm2, 11.0, places=9)
        self.assertAlmostEqual(t1.copper_area_mm2, 14.5, places=9)
        self.assertAlmostEqual(self.winding.copper_area_m2, 25.5e-6, places=12)
        self.assertAlmostEqual(
            self.winding.copper_area_m2,
            self.spec.track_width_m * self.winding.length_m,
            places=15,
        )
        for turn in self.winding.turns:
            self.assertAlmostEqual(
                turn.copper_area_m2, self.spec.track_width_m * turn.centerline_length_m, places=15
            )

    def test_bounding_box_inner_window_and_copper_free_window(self):
        bbox = self.winding.bounding_box_m
        self.assertAlmostEqual(bbox["x_min_m"], -3.5e-3, places=12)
        self.assertAlmostEqual(bbox["x_max_m"], 3.5e-3, places=12)
        self.assertAlmostEqual(bbox["y_min_m"], -4.5e-3, places=12)
        self.assertAlmostEqual(bbox["y_max_m"], 4.5e-3, places=12)
        self.assertAlmostEqual(self.winding.width_m, 7.0e-3, places=12)
        self.assertAlmostEqual(self.winding.height_m, 9.0e-3, places=12)
        self._assert_points_mm(
            self.winding.inner_window_m, [(-2.0, -3.0), (2.0, -3.0), (2.0, 3.0), (-2.0, 3.0)]
        )
        for polygon in self.winding.polygons_m:
            self.assertFalse(point_in_polygon((0.0, 0.0), polygon))
            for x, y in polygon:
                self.assertFalse(-2.0e-3 < x < 2.0e-3 and -3.0e-3 < y < 3.0e-3)

    def test_open_terminals_and_no_self_intersection(self):
        inner, outer = self.winding.terminals_m
        self._assert_points_mm([inner, outer], [(-1.25, -3.25), (-3.25, -4.25)])
        self.assertEqual(inner, self.winding.centerline_m[0])
        self.assertEqual(outer, self.winding.centerline_m[-1])
        # open path: distinct terminals, open polyline not closed
        self.assertNotEqual(self.winding.centerline_m[0], self.winding.centerline_m[-1])
        # terminal separation: dx = 2.0mm, dy = 1.0mm -> sqrt(5) mm
        self.assertAlmostEqual(
            math.hypot(outer[0] - inner[0], outer[1] - inner[1]), math.sqrt(5.0) * MM, places=12
        )
        # complete centerline self-intersection check on non-adjacent segments
        cl = self.winding.centerline_m
        for i in range(len(cl) - 1):
            for j in range(i + 2, len(cl) - 1):
                self.assertFalse(
                    segments_intersect(cl[i], cl[i + 1], cl[j], cl[j + 1]),
                    msg=f"centerline segments {i} and {j} intersect",
                )
        for turn in self.winding.turns:
            poly = turn.polygon_m
            self.assertTrue(polygon_is_simple(poly, allow_boundary_touching=False))
            self.assertNotEqual(poly[0], poly[-1])  # closed implicitly, first vertex not repeated
            # non-adjacent polygon edges do not touch or cross; adjacent edges share only a vertex
            n = len(poly)
            for i in range(n):
                a, b = poly[i], poly[(i + 1) % n]
                for j in range(i + 1, n):
                    if j == i + 1 or (i == 0 and j == n - 1):
                        continue
                    self.assertFalse(segments_intersect(a, b, poly[j], poly[(j + 1) % n]))
        # the two turns share their junction cut edge in opposite directions
        t0, t1 = self.winding.turns
        self._assert_points_mm(
            [t0.polygon_m[4], t0.polygon_m[5], t1.polygon_m[0], t1.polygon_m[-1]],
            [(-2.5, -4.5), (-2.0, -4.0), (-2.5, -4.5), (-2.0, -4.0)],
        )

    def test_dc_resistance_matches_hand_calculation(self):
        # R = rho * L / (w * t) = 1.724e-8 * 0.051 / (0.5e-3 * 35e-6)
        expected = 1.724e-8 * 0.051 / (0.5e-3 * 35e-6)
        self.assertAlmostEqual(expected, 0.0502422857142857, places=14)
        r_method = self.winding.dc_resistance_ohm(35e-6, rho_ohm_m=1.724e-8)
        r_free = dc_resistance_ohm(0.051, 0.5e-3, 35e-6, rho_ohm_m=1.724e-8)
        self.assertAlmostEqual(r_method, expected, places=12)
        self.assertAlmostEqual(r_free, expected, places=12)
        # convenient exact case: rho = 2e-8, w = 0.5e-3, t = 40e-6 -> w*t = rho -> R = L
        self.assertAlmostEqual(
            self.winding.dc_resistance_ohm(40e-6, rho_ohm_m=2.0e-8), 0.051, places=12
        )
        with self.assertRaises(ValueError):
            self.winding.dc_resistance_ohm(0.0)
        with self.assertRaises(ValueError):
            self.winding.dc_resistance_ohm(-35e-6)
        with self.assertRaises(ValueError):
            self.winding.dc_resistance_ohm(35e-6, rho_ohm_m=0.0)
        with self.assertRaises(ValueError):
            dc_resistance_ohm(0.0, 0.5e-3, 35e-6)
        with self.assertRaises(ValueError):
            dc_resistance_ohm(0.051, -0.5e-3, 35e-6)
        with self.assertRaises(ValueError):
            dc_resistance_ohm(0.051, 0.5e-3, float("nan"))

    def test_temperature_resistivity_model(self):
        self.assertAlmostEqual(copper_resistivity_ohm_m(20.0), 1.724e-8, places=20)
        expected_60 = 1.724e-8 * (1.0 + 3.93e-3 * 40.0)
        self.assertAlmostEqual(copper_resistivity_ohm_m(60.0), expected_60, places=20)
        r20 = self.winding.dc_resistance_ohm(35e-6, rho_ohm_m=copper_resistivity_ohm_m(20.0))
        r60 = self.winding.dc_resistance_ohm(35e-6, rho_ohm_m=copper_resistivity_ohm_m(60.0))
        self.assertAlmostEqual(r60 / r20, 1.0 + 3.93e-3 * 40.0, places=12)
        with self.assertRaises(ValueError):
            copper_resistivity_ohm_m(-300.0)
        with self.assertRaises(ValueError):
            copper_resistivity_ohm_m(20.0, rho_20_ohm_m=0.0)


class TestSpiralDirectionAndEdges(unittest.TestCase):
    @staticmethod
    def _spec(**overrides):
        params = dict(
            turns=2,
            track_width_m=0.5e-3,
            spacing_m=0.5e-3,
            inner_width_m=4.0e-3,
            inner_length_m=6.0e-3,
        )
        params.update(overrides)
        return SpiralSpec(**params)

    @staticmethod
    def _turn_sense(centerline):
        """Signed cross product of the first two leg directions (positive = CCW)."""
        p0, p1, p2 = centerline[0], centerline[1], centerline[2]
        a = (p1[0] - p0[0], p1[1] - p0[1])
        b = (p2[0] - p1[0], p2[1] - p1[1])
        na = math.hypot(*a)
        nb = math.hypot(*b)
        return (a[0] * b[1] - a[1] * b[0]) / (na * nb)

    def test_cw_is_mirror_image_of_ccw(self):
        ccw = generate_spiral_winding(self._spec(direction="ccw"))
        cw = generate_spiral_winding(self._spec(direction="cw"))
        self.assertAlmostEqual(ccw.length_m, cw.length_m, places=12)
        self.assertAlmostEqual(ccw.copper_area_m2, cw.copper_area_m2, places=15)
        self.assertEqual(ccw.bounding_box_m, cw.bounding_box_m)
        # CCW travels +x along the bottom edge first; CW starts at bottom-right and travels -x
        self.assertGreater(self._turn_sense(ccw.centerline_m), 0.99)
        self.assertLess(self._turn_sense(cw.centerline_m), -0.99)
        x0, y0 = cw.centerline_m[0]
        self.assertAlmostEqual(x0 / MM, 1.25, places=9)
        self.assertAlmostEqual(y0 / MM, -3.25, places=9)
        self.assertAlmostEqual(cw.centerline_m[1][0] - cw.centerline_m[0][0], -3.5e-3, places=12)
        self.assertAlmostEqual(cw.centerline_m[1][1], cw.centerline_m[0][1], places=12)
        inner, outer = cw.terminals_m
        self.assertAlmostEqual(inner[0] / MM, 1.25, places=9)
        self.assertAlmostEqual(inner[1] / MM, -3.25, places=9)
        self.assertAlmostEqual(outer[0] / MM, 3.25, places=9)
        self.assertAlmostEqual(outer[1] / MM, -4.25, places=9)
        # polygons are mirror images and still CCW (positive shoelace area)
        for t_ccw, t_cw in zip(ccw.turns, cw.turns):
            self.assertGreater(shoelace_area(t_cw.polygon_m), 0.0)
            mirrored = {(-round(x, 12), round(y, 12)) for x, y in t_ccw.polygon_m}
            actual = {(round(x, 12), round(y, 12)) for x, y in t_cw.polygon_m}
            self.assertEqual(mirrored, actual)
            self.assertTrue(polygon_is_simple(t_cw.polygon_m, allow_boundary_touching=False))

    def test_all_start_edges_and_directions(self):
        ccw_dirs = {"bottom": (1.0, 0.0), "right": (0.0, 1.0), "top": (-1.0, 0.0), "left": (0.0, -1.0)}
        edge_line = {
            "bottom": ("y", -3.25),
            "right": ("x", 2.25),
            "top": ("y", 3.25),
            "left": ("x", -2.25),
        }
        for direction in ("ccw", "cw"):
            sign = 1.0 if direction == "ccw" else -1.0
            for edge, (ex, ey) in ccw_dirs.items():
                with self.subTest(direction=direction, start_edge=edge):
                    w = generate_spiral_winding(self._spec(direction=direction, start_edge=edge))
                    self.assertAlmostEqual(w.length_m, 51.0e-3, places=12)
                    self.assertAlmostEqual(w.copper_area_m2, 25.5e-6, places=12)
                    bbox = w.bounding_box_m
                    self.assertAlmostEqual(bbox["x_min_m"], -3.5e-3, places=11)
                    self.assertAlmostEqual(bbox["x_max_m"], 3.5e-3, places=11)
                    self.assertAlmostEqual(bbox["y_min_m"], -4.5e-3, places=11)
                    self.assertAlmostEqual(bbox["y_max_m"], 4.5e-3, places=11)
                    p0, p1, p2 = w.centerline_m[0], w.centerline_m[1], w.centerline_m[2]
                    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
                    length = math.hypot(dx, dy)
                    self.assertAlmostEqual(dx / length, sign * ex, places=12)
                    self.assertAlmostEqual(dy / length, sign * ey, places=12)
                    self.assertAlmostEqual(self._turn_sense(w.centerline_m) * sign, 1.0, places=12)
                    axis, value = edge_line[edge]
                    self.assertAlmostEqual((p0[0] if axis == "x" else p0[1]) / MM, value, places=9)
                    for turn in w.turns:
                        self.assertTrue(polygon_is_simple(turn.polygon_m, allow_boundary_touching=False))
                        self.assertGreater(shoelace_area(turn.polygon_m), 0.0)
                    self.assertFalse(point_in_polygon((0.0, 0.0), w.turns[0].polygon_m))

    def test_origin_translation_shifts_geometry_only(self):
        base = generate_spiral_winding(self._spec())
        ox, oy = 1.0e-3, -2.0e-3
        moved = generate_spiral_winding(self._spec(origin_x_m=ox, origin_y_m=oy))
        self.assertAlmostEqual(moved.length_m, base.length_m, places=15)
        self.assertAlmostEqual(moved.copper_area_m2, base.copper_area_m2, places=18)
        self.assertAlmostEqual(
            moved.dc_resistance_ohm(35e-6, rho_ohm_m=1.724e-8),
            base.dc_resistance_ohm(35e-6, rho_ohm_m=1.724e-8),
            places=15,
        )
        for (mx, my), (bx, by) in zip(moved.centerline_m, base.centerline_m):
            self.assertAlmostEqual(mx - bx, ox, places=15)
            self.assertAlmostEqual(my - by, oy, places=15)
        for (mx, my), (bx, by) in zip(moved.inner_window_m, base.inner_window_m):
            self.assertAlmostEqual(mx - bx, ox, places=15)
            self.assertAlmostEqual(my - by, oy, places=15)
        for mt, bt in zip(moved.turns, base.turns):
            for (mx, my), (bx, by) in zip(mt.polygon_m, bt.polygon_m):
                self.assertAlmostEqual(mx - bx, ox, places=15)
                self.assertAlmostEqual(my - by, oy, places=15)
        for key, delta in (("x_min_m", ox), ("x_max_m", ox), ("y_min_m", oy), ("y_max_m", oy)):
            self.assertAlmostEqual(moved.bounding_box_m[key], base.bounding_box_m[key] + delta, places=15)

    def test_from_mm_helpers_and_protocol_adapter(self):
        spec_mm = SpiralSpec.from_mm(
            turns=2, track_width_mm=0.5, spacing_mm=0.5, inner_width_mm=4.0, inner_length_mm=6.0
        )
        w = generate_spiral_winding(spec_mm)
        self.assertAlmostEqual(w.length_mm, 51.0, places=9)
        self.assertAlmostEqual(w.copper_area_mm2, 25.5, places=9)
        self.assertEqual(w.layer, "L1")
        self.assertEqual(w.turns[0].as_dict()["turn_index"], 0)
        self.assertEqual(len(w.turns[0].as_dict()["segments_m"]), 4)

        polygons = w.to_copper_polygons(net="W1")
        self.assertEqual(len(polygons), 2)
        self.assertEqual([p.polygon_id for p in polygons], ["spiral-L1-t1", "spiral-L1-t2"])
        self.assertEqual([p.net for p in polygons], ["W1", "W1"])
        self.assertEqual([p.layer_id for p in polygons], ["L1", "L1"])
        self.assertTrue(all(p.role == "winding" for p in polygons))
        self.assertEqual(len(polygons[0].points_m), 10)
        self.assertAlmostEqual(polygons[0].points_m[0].x_m, -1.25e-3, places=12)
        self.assertAlmostEqual(polygons[0].points_m[0].y_m, -3.5e-3, places=12)

        payload = w.as_dict()
        self.assertIn("SI", payload["units"])
        self.assertAlmostEqual(payload["length_m"], 51.0e-3, places=12)
        self.assertEqual(len(payload["turns"]), 2)
        self.assertIn("excludes", payload["dc_resistance_scope"])
        self.assertIn("vias", payload["dc_resistance_scope"])

    def test_package_level_exports(self):
        from planarmag.geometry import (
            SpiralSpec as PackageSpec,
            generate_spiral_winding as package_generate,
            polygon_area as legacy_polygon_area,
            shoelace_area as package_shoelace,
        )

        self.assertIs(PackageSpec, SpiralSpec)
        self.assertIs(package_generate, generate_spiral_winding)
        self.assertIs(package_shoelace, shoelace_area)
        self.assertTrue(callable(legacy_polygon_area))


class TestSpiralSingleTurnAndSpacing(unittest.TestCase):
    def test_single_turn_is_open_c_shape(self):
        spec = SpiralSpec(
            turns=1,
            track_width_m=0.5e-3,
            spacing_m=0.5e-3,
            inner_width_m=4.0e-3,
            inner_length_m=6.0e-3,
        )
        w = generate_spiral_winding(spec)
        # L = 4*(a0 + b0) - p = 4*(2.25 + 3.25) - 1 = 21 mm
        self.assertAlmostEqual(w.length_m, 21.0e-3, places=12)
        self.assertAlmostEqual(w.copper_area_m2, 10.5e-6, places=12)
        self.assertEqual(len(w.turns), 1)
        expected_cl_mm = [(-1.25, -3.25), (2.25, -3.25), (2.25, 3.25), (-2.25, 3.25), (-2.25, -3.25)]
        expected_poly_mm = [
            (-1.25, -3.5),
            (2.5, -3.5),
            (2.5, 3.5),
            (-2.5, 3.5),
            (-2.5, -3.25),
            (-2.0, -3.25),
            (-2.0, 3.0),
            (2.0, 3.0),
            (2.0, -3.0),
            (-1.25, -3.0),
        ]
        for (x, y), (ex, ey) in zip(w.centerline_m, expected_cl_mm):
            self.assertAlmostEqual(x / MM, ex, places=9)
            self.assertAlmostEqual(y / MM, ey, places=9)
        for (x, y), (ex, ey) in zip(w.turns[0].polygon_m, expected_poly_mm):
            self.assertAlmostEqual(x / MM, ex, places=9)
            self.assertAlmostEqual(y / MM, ey, places=9)
        self.assertTrue(polygon_is_simple(w.turns[0].polygon_m))
        self.assertAlmostEqual(shoelace_area(w.turns[0].polygon_m), 10.5e-6, places=12)
        bbox = w.bounding_box_m
        self.assertAlmostEqual(bbox["x_min_m"], -2.5e-3, places=12)
        self.assertAlmostEqual(bbox["x_max_m"], 2.5e-3, places=12)
        self.assertAlmostEqual(bbox["y_min_m"], -3.5e-3, places=12)
        self.assertAlmostEqual(bbox["y_max_m"], 3.5e-3, places=12)
        # both terminals sit on the inner bottom centerline y=-b0, separated by one pitch
        inner, outer = w.terminals_m
        self.assertAlmostEqual(inner[1], outer[1], places=12)
        self.assertAlmostEqual(inner[1], -3.25e-3, places=12)
        self.assertAlmostEqual(abs(inner[0] - outer[0]), 1.0e-3, places=12)
        self.assertNotEqual(inner, outer)
        # copper-free window still holds
        for x, y in w.turns[0].polygon_m:
            self.assertFalse(-2.0e-3 < x < 2.0e-3 and -3.0e-3 < y < 3.0e-3)
        self.assertFalse(point_in_polygon((0.0, 0.0), w.turns[0].polygon_m))
        # opposite direction mirrors the shape
        wcw = generate_spiral_winding(
            SpiralSpec(
                turns=1,
                track_width_m=0.5e-3,
                spacing_m=0.5e-3,
                inner_width_m=4.0e-3,
                inner_length_m=6.0e-3,
                direction="cw",
            )
        )
        self.assertAlmostEqual(wcw.length_m, 21.0e-3, places=12)
        self.assertAlmostEqual(wcw.terminals_m[0][0] / MM, 1.25, places=9)

    def test_zero_spacing_gives_touching_non_overlapping_turns(self):
        # W=4mm, L=6mm, w=0.5mm, s=0 -> p=0.5mm; a0=2.25, b0=3.25, a1=2.75, b1=3.75 mm
        spec = SpiralSpec(
            turns=2,
            track_width_m=0.5e-3,
            spacing_m=0.0,
            inner_width_m=4.0e-3,
            inner_length_m=6.0e-3,
        )
        w = generate_spiral_winding(spec)
        # L = 4*2*(a0 + b0 + p) - p = 8*(2.25 + 3.25 + 0.5) - 0.5 = 47.5 mm
        self.assertAlmostEqual(w.length_m, 47.5e-3, places=12)
        self.assertAlmostEqual(w.copper_area_m2, 23.75e-6, places=12)
        bbox = w.bounding_box_m
        self.assertAlmostEqual(bbox["x_min_m"], -3.0e-3, places=12)
        self.assertAlmostEqual(bbox["x_max_m"], 3.0e-3, places=12)
        self.assertAlmostEqual(bbox["y_min_m"], -4.0e-3, places=12)
        self.assertAlmostEqual(bbox["y_max_m"], 4.0e-3, places=12)
        for turn in w.turns:
            self.assertTrue(polygon_is_simple(turn.polygon_m, allow_boundary_touching=False))
            self.assertAlmostEqual(
                turn.copper_area_m2, spec.track_width_m * turn.centerline_length_m, places=15
            )
        # adjacent turns touch along a shared straight edge (turn0 outer / turn1 inner at y=-3.5mm)
        probe = (0.0, -3.5e-3)
        for turn in w.turns:
            poly = turn.polygon_m
            dmin = min(
                point_to_segment_distance(probe, poly[i], poly[(i + 1) % len(poly)])
                for i in range(len(poly))
            )
            self.assertAlmostEqual(dmin, 0.0, places=12)

        # N=3 with zero spacing still succeeds (weakly simple per-turn polygons, point contact allowed)
        spec3 = SpiralSpec(
            turns=3,
            track_width_m=0.5e-3,
            spacing_m=0.0,
            inner_width_m=4.0e-3,
            inner_length_m=6.0e-3,
        )
        w3 = generate_spiral_winding(spec3)
        # L = 4*3*(a0 + b0 + 2p) - p = 12*(2.25 + 3.25 + 1.0) - 0.5 = 77.5 mm
        self.assertAlmostEqual(w3.length_m, 77.5e-3, places=12)
        self.assertAlmostEqual(w3.copper_area_m2, 38.75e-6, places=12)
        for turn in w3.turns:
            self.assertTrue(polygon_is_simple(turn.polygon_m, allow_boundary_touching=True))
            self.assertAlmostEqual(
                turn.copper_area_m2, spec3.track_width_m * turn.centerline_length_m, places=14
            )

    def test_invalid_spec_parameters_are_rejected(self):
        base = dict(
            turns=2,
            track_width_m=0.5e-3,
            spacing_m=0.5e-3,
            inner_width_m=4.0e-3,
            inner_length_m=6.0e-3,
        )
        bad_overrides = [
            {"turns": 0},
            {"turns": -1},
            {"turns": 1.5},
            {"turns": True},
            {"track_width_m": 0.0},
            {"track_width_m": -0.5e-3},
            {"track_width_m": float("inf")},
            {"track_width_m": float("nan")},
            {"spacing_m": -1e-6},
            {"spacing_m": float("inf")},
            {"spacing_m": float("nan")},
            {"inner_width_m": 0.0},
            {"inner_width_m": -4.0e-3},
            {"inner_width_m": float("inf")},
            {"inner_length_m": 0.0},
            {"inner_length_m": float("nan")},
            {"direction": "up"},
            {"start_edge": "middle"},
            {"corner_style": "round"},
            {"layer": ""},
            {"layer": "   "},
            {"chamfer_m": -1e-9},
            {"corner_style": "chamfer", "chamfer_m": 0.0},
            {"corner_style": "chamfer", "chamfer_m": -0.5e-3},
            # equals the minimum c = w*(2-sqrt(2))/2 = 0.1464466 mm -> degenerate inner offset
            {"corner_style": "chamfer", "chamfer_m": 0.5e-3 * (2.0 - SQRT2) / 2.0},
            {"corner_style": "chamfer", "chamfer_m": 0.1e-3},
            # nonzero chamfer with square style is ambiguous and rejected
            {"corner_style": "square", "chamfer_m": 0.2e-3},
            {"origin_x_m": float("nan")},
        ]
        for override in bad_overrides:
            with self.subTest(override=override):
                params = dict(base)
                params.update(override)
                with self.assertRaises(ValueError):
                    SpiralSpec(**params)
        with self.assertRaises(TypeError):
            generate_spiral_winding(base)  # not a SpiralSpec

    def test_infeasible_geometry_is_rejected(self):
        # inner width must exceed spacing: leg 0 length = W - s (+ 2*shift)
        with self.assertRaises(ValueError):
            generate_spiral_winding(
                SpiralSpec(
                    turns=2,
                    track_width_m=0.5e-3,
                    spacing_m=0.5e-3,
                    inner_width_m=0.4e-3,
                    inner_length_m=6.0e-3,
                )
            )
        with self.assertRaises(ValueError):
            generate_spiral_winding(
                SpiralSpec(
                    turns=2,
                    track_width_m=0.5e-3,
                    spacing_m=0.5e-3,
                    inner_width_m=0.5e-3,
                    inner_length_m=6.0e-3,
                )
            )
        # chamfer trim larger than leg 0 straight length: leg0 = W - s + 2*shift
        # W=0.52mm, s=0.5mm, w=0.5mm, c=0.15mm -> shift=0.003553mm, leg0=0.027107mm < c
        with self.assertRaises(ValueError):
            generate_spiral_winding(
                SpiralSpec(
                    turns=1,
                    track_width_m=0.5e-3,
                    spacing_m=0.5e-3,
                    inner_width_m=0.52e-3,
                    inner_length_m=6.0e-3,
                    corner_style="chamfer",
                    chamfer_m=0.15e-3,
                )
            )
        # chamfered corner with zero spacing overlaps the neighbouring turn copper
        with self.assertRaises(ValueError):
            generate_spiral_winding(
                SpiralSpec(
                    turns=2,
                    track_width_m=0.5e-3,
                    spacing_m=0.0,
                    inner_width_m=4.0e-3,
                    inner_length_m=6.0e-3,
                    corner_style="chamfer",
                    chamfer_m=0.5e-3,
                )
            )


class TestSpiralChamfer(unittest.TestCase):
    """Chamfered 2-turn case: W=4mm, L=6mm, w=0.5mm, s=0.5mm, c=0.5mm.

    Window compensation d = c - (w/2)*(2 - sqrt(2)) = 0.3535533906 mm.
    a0' = W/2 + w/2 + d = 2.6035533906 mm, b0' = L/2 + w/2 + d = 3.6035533906 mm.
    """

    def setUp(self):
        self.w = 0.5e-3
        self.s = 0.5e-3
        self.c = 0.5e-3
        self.d = self.c - 0.25e-3 * (2.0 - SQRT2)
        self.spec = SpiralSpec(
            turns=2,
            track_width_m=self.w,
            spacing_m=self.s,
            inner_width_m=4.0e-3,
            inner_length_m=6.0e-3,
            corner_style="chamfer",
            chamfer_m=self.c,
        )
        self.geom = generate_spiral_winding(self.spec)

    def test_closed_form_length_area_and_bbox(self):
        a0p = 2.0e-3 + 0.25e-3 + self.d
        b0p = 3.0e-3 + 0.25e-3 + self.d
        p = self.w + self.s
        expected_length = 4.0 * 2.0 * (a0p + b0p + p) - p - (4.0 * 2.0 - 1.0) * (2.0 - SQRT2) * self.c
        self.assertAlmostEqual(self.d, 0.3535533905932738e-3, places=15)
        self.assertAlmostEqual(self.geom.length_m, expected_length, places=12)
        self.assertAlmostEqual(self.geom.length_m, 54.60660171779821e-3, places=12)
        self.assertAlmostEqual(self.geom.copper_area_m2, self.w * expected_length, places=15)
        self.assertAlmostEqual(self.geom.copper_area_mm2, 27.3033008588991, places=9)
        for turn in self.geom.turns:
            self.assertTrue(polygon_is_simple(turn.polygon_m, allow_boundary_touching=False))
            self.assertGreater(shoelace_area(turn.polygon_m), 0.0)
            self.assertAlmostEqual(
                turn.copper_area_m2, self.w * turn.centerline_length_m, places=15
            )
        # outer bbox grows by d on every side compared with the sharp-corner pattern
        bbox = self.geom.bounding_box_m
        self.assertAlmostEqual(bbox["x_min_m"], -(3.5e-3 + self.d), places=11)
        self.assertAlmostEqual(bbox["x_max_m"], 3.5e-3 + self.d, places=11)
        self.assertAlmostEqual(bbox["y_min_m"], -(4.5e-3 + self.d), places=11)
        self.assertAlmostEqual(bbox["y_max_m"], 4.5e-3 + self.d, places=11)

    def test_all_centerline_corners_are_45_degree_chamfers(self):
        cl = self.geom.centerline_m
        # first segment: leg0 - c = (W - s + 2d) - c = 3.5 + 0.70710678 - 0.5 = 3.70710678 mm
        first_len = math.hypot(cl[1][0] - cl[0][0], cl[1][1] - cl[0][1])
        self.assertAlmostEqual(first_len, (3.5e-3 + 2.0 * self.d) - self.c, places=12)
        for i in range(len(cl) - 2):
            a = (cl[i + 1][0] - cl[i][0], cl[i + 1][1] - cl[i][1])
            b = (cl[i + 2][0] - cl[i + 1][0], cl[i + 2][1] - cl[i + 1][1])
            na = math.hypot(*a)
            nb = math.hypot(*b)
            dot = (a[0] * b[0] + a[1] * b[1]) / (na * nb)
            self.assertAlmostEqual(dot, SQRT2 / 2.0, places=11)
        # per-turn polygons have more vertices than the 10-vertex square-corner ribbon
        self.assertEqual(len(self.geom.turns[0].polygon_m), 18)
        self.assertEqual(len(self.geom.turns[1].polygon_m), 18)

    def test_chamfer_does_not_break_inner_window(self):
        window = self.geom.inner_window_m
        expected_window_mm = [(-2.0, -3.0), (2.0, -3.0), (2.0, 3.0), (-2.0, 3.0)]
        for (x, y), (ex, ey) in zip(window, expected_window_mm):
            self.assertAlmostEqual(x / MM, ex, places=9)
            self.assertAlmostEqual(y / MM, ey, places=9)
        window_edges = [(window[i], window[(i + 1) % 4]) for i in range(4)]
        min_corner_clearance = float("inf")
        for polygon in self.geom.polygons_m:
            self.assertFalse(point_in_polygon((0.0, 0.0), polygon))
            for x, y in polygon:
                self.assertFalse(-2.0e-3 < x < 2.0e-3 and -3.0e-3 < y < 3.0e-3)
            n = len(polygon)
            for i in range(n):
                a, b = polygon[i], polygon[(i + 1) % n]
                mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
                self.assertFalse(-2.0e-3 < mx < 2.0e-3 and -3.0e-3 < my < 3.0e-3)
                for r0, r1 in window_edges:
                    self.assertFalse(segments_cross_properly(a, b, r0, r1))
                for corner in window:
                    min_corner_clearance = min(
                        min_corner_clearance, point_to_segment_distance(corner, a, b)
                    )
        # innermost chamfered inner edge runs outside the window at distance d/sqrt(2) = 0.25 mm
        self.assertAlmostEqual(min_corner_clearance, self.d / SQRT2, places=12)
        self.assertAlmostEqual(min_corner_clearance, 0.25e-3, places=12)
        self.assertGreater(min_corner_clearance, 0.0)

    def test_single_turn_chamfer_closed_form(self):
        w1 = generate_spiral_winding(
            SpiralSpec(
                turns=1,
                track_width_m=self.w,
                spacing_m=self.s,
                inner_width_m=4.0e-3,
                inner_length_m=6.0e-3,
                corner_style="chamfer",
                chamfer_m=self.c,
            )
        )
        a0p = 2.0e-3 + 0.25e-3 + self.d
        b0p = 3.0e-3 + 0.25e-3 + self.d
        p = self.w + self.s
        expected = 4.0 * (a0p + b0p) - p - 3.0 * (2.0 - SQRT2) * self.c
        self.assertAlmostEqual(w1.length_m, expected, places=12)
        self.assertAlmostEqual(w1.copper_area_m2, self.w * expected, places=15)
        bbox = w1.bounding_box_m
        self.assertAlmostEqual(bbox["x_min_m"], -(2.5e-3 + self.d), places=11)
        self.assertAlmostEqual(bbox["x_max_m"], 2.5e-3 + self.d, places=11)
        self.assertAlmostEqual(bbox["y_min_m"], -(3.5e-3 + self.d), places=11)
        self.assertAlmostEqual(bbox["y_max_m"], 3.5e-3 + self.d, places=11)
        self.assertFalse(point_in_polygon((0.0, 0.0), w1.turns[0].polygon_m))
        self.assertTrue(polygon_is_simple(w1.turns[0].polygon_m))
        # from_mm helper produces the same chamfer geometry
        w_mm = generate_spiral_winding(
            SpiralSpec.from_mm(
                turns=1,
                track_width_mm=0.5,
                spacing_mm=0.5,
                inner_width_mm=4.0,
                inner_length_mm=6.0,
                corner_style="chamfer",
                chamfer_mm=0.5,
            )
        )
        self.assertAlmostEqual(w_mm.length_m, w1.length_m, places=15)

    def test_chamfer_direction_and_rotation_invariance(self):
        base = self.geom
        for overrides in (
            {"direction": "cw"},
            {"direction": "cw", "start_edge": "right"},
            {"start_edge": "left"},
            {"direction": "cw", "start_edge": "top"},
        ):
            with self.subTest(overrides=overrides):
                g = generate_spiral_winding(
                    SpiralSpec(
                        turns=2,
                        track_width_m=self.w,
                        spacing_m=self.s,
                        inner_width_m=4.0e-3,
                        inner_length_m=6.0e-3,
                        corner_style="chamfer",
                        chamfer_m=self.c,
                        direction=overrides.get("direction", "ccw"),
                        start_edge=overrides.get("start_edge", "bottom"),
                    )
                )
                self.assertAlmostEqual(g.length_m, base.length_m, places=12)
                self.assertAlmostEqual(g.copper_area_m2, base.copper_area_m2, places=15)
                for key in ("x_min_m", "x_max_m", "y_min_m", "y_max_m"):
                    self.assertAlmostEqual(g.bounding_box_m[key], base.bounding_box_m[key], places=11)
                for turn in g.turns:
                    self.assertTrue(polygon_is_simple(turn.polygon_m))
                    self.assertGreater(shoelace_area(turn.polygon_m), 0.0)


if __name__ == "__main__":
    unittest.main()
