"""Geometry generation and DRC helper tests."""

from __future__ import annotations

import math
import unittest

from planarmag.geometry.trace import copper_exit_variants, make_copper_exit, polygon_area
from planarmag.geometry.via_array import (
    ViaArraySpec,
    array_bounding_box,
    check_via_layout,
    generate_via_array,
    layout_manufacturability,
)


class TestViaGeometry(unittest.TestCase):
    def test_rect_array_counts_and_positions(self):
        spec = ViaArraySpec("A", 3, 4, 1.2e-3, 1.0e-3, 0.3e-3, 25e-6, 1.6e-3, origin_x_m=3e-3, origin_y_m=0.5e-3)
        vias = generate_via_array(spec)
        self.assertEqual(len(vias), 12)
        self.assertEqual(len({v.via_id for v in vias}), 12)
        self.assertAlmostEqual(vias[0].x_m, 3e-3)
        self.assertAlmostEqual(vias[1].x_m, 4.2e-3)
        self.assertAlmostEqual(vias[-1].y_m, 2.5e-3)

    def test_staggered_rows_shift_half_pitch(self):
        spec = ViaArraySpec("S", 2, 3, 1.2e-3, 1.0e-3, 0.3e-3, 25e-6, 1.6e-3, pattern="staggered")
        vias = generate_via_array(spec)
        row0 = [v.x_m for v in vias if v.row == 0]
        row1 = [v.x_m for v in vias if v.row == 1]
        self.assertAlmostEqual(row1[0] - row0[0], 0.6e-3)

    def test_layout_rule_violations(self):
        # pitch 0.35 mm with 0.30 mm holes leaves 0.05 mm web < 0.25 mm
        bad = layout_manufacturability(2, 2, 0.35e-3, 0.35e-3, 0.30e-3, 25e-6, 1.6e-3, min_hole_to_hole_m=0.25e-3, pad_diameter_m=0.6e-3)
        self.assertGreater(len(bad["violations"]), 0)
        rules = {v["rule"] for v in bad["violations"]}
        self.assertIn("hole_to_hole", rules)
        good = layout_manufacturability(2, 3, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, pad_diameter_m=0.6e-3, antipad_diameter_m=0.8e-3, min_hole_to_hole_m=0.25e-3, min_pad_to_pad_m=0.2e-3, min_antipad_web_m=0.2e-3)
        self.assertEqual(good["violations"], [])
        self.assertEqual(good["n_vias"], 6)

    def test_bounding_box_with_pad(self):
        vias = generate_via_array(ViaArraySpec("B", 2, 2, 1.0e-3, 1.0e-3, 0.3e-3, 25e-6, 1.6e-3, pad_diameter_m=0.6e-3))
        bb = array_bounding_box(vias, include_diameter="pad")
        self.assertAlmostEqual(bb["x_min_m"], -0.3e-3)
        self.assertAlmostEqual(bb["x_max_m"], 1.3e-3)
        self.assertAlmostEqual(bb["y_max_m"] - bb["y_min_m"], 1.6e-3)

    def test_spec_validation(self):
        with self.assertRaises(ValueError):
            ViaArraySpec("X", 0, 2, 1e-3, 1e-3, 0.3e-3, 25e-6, 1.6e-3)
        with self.assertRaises(ValueError):
            ViaArraySpec("X", 2, 2, 1e-3, 1e-3, 0.3e-3, 25e-6, 1.6e-3, pattern="hex")

    def test_pad_antipad_consistency_and_polygon_edge_clearance(self):
        vias = generate_via_array(ViaArraySpec("P", 1, 1, 1.0e-3, 1.0e-3, 0.3e-3, 25e-6, 1.6e-3, pad_diameter_m=0.25e-3, antipad_diameter_m=0.2e-3))
        codes = {v["rule"] for v in check_via_layout(vias)}
        self.assertIn("pad_lt_hole", codes)
        self.assertIn("antipad_lt_pad", codes)
        bad_missing = generate_via_array(ViaArraySpec("Q", 2, 2, 1.0e-3, 1.2e-3, 0.3e-3, 25e-6, 1.6e-3, pad_diameter_m=0.6e-3))
        with self.assertRaises(ValueError):
            check_via_layout(bad_missing, min_pad_to_pad_m=0.2e-3, min_antipad_web_m=0.2e-3)
        # non-rectangular board outline: point near a slanted edge must be checked geometrically
        vias2 = generate_via_array(ViaArraySpec("T", 1, 1, 1.0e-3, 1.0e-3, 0.3e-3, 25e-6, 1.6e-3, pad_diameter_m=0.6e-3, origin_x_m=0.2e-3, origin_y_m=0.2e-3))
        tri = [(0.0, 0.0), (1.0e-3, 0.0), (0.0, 1.0e-3)]
        violations = check_via_layout(vias2, min_hole_to_hole_m=0.25e-3, board_outline_m=tri, min_board_edge_clearance_m=0.25e-3)
        self.assertTrue(any(v["rule"] == "board_edge_clearance" for v in violations))


class TestCopperExits(unittest.TestCase):
    def test_straight_and_taper_geometry(self):
        straight = make_copper_exit("straight", 6e-3, 5e-3, 5e-3, 35e-6)
        self.assertEqual(len(straight.polygons), 1)
        self.assertAlmostEqual(straight.bottleneck_width_m, 5e-3)
        taper = make_copper_exit("taper", 6e-3, 5e-3, 10e-3, 35e-6)
        self.assertLess(taper.r_ideal_ohm, straight.r_ideal_ohm)
        # taper area = average width * length
        pts = taper.polygons[0]["points_m"]
        from planarmag.core.models import Point2D

        area = polygon_area([Point2D(x_m=p["x_m"], y_m=p["y_m"]) for p in pts])
        self.assertAlmostEqual(abs(area), 0.5 * (5e-3 + 10e-3) * 6e-3)

    def test_neck_and_branch(self):
        neck = make_copper_exit("straight_neck", 6e-3, 5e-3, 5e-3, 35e-6, neck_length_m=2e-3, neck_width_m=2.5e-3)
        self.assertAlmostEqual(neck.bottleneck_width_m, 2.5e-3)
        self.assertGreater(neck.r_ideal_ohm, make_copper_exit("straight", 6e-3, 5e-3, 5e-3, 35e-6).r_ideal_ohm)
        branch = make_copper_exit("branch", 6e-3, 5e-3, 3.75e-3, 35e-6)
        self.assertEqual(len(branch.polygons), 3)
        self.assertGreater(branch.r_ideal_ohm, 0)
        variants = copper_exit_variants(6e-3, 5e-3, 35e-6)
        self.assertEqual(set(variants), {"straight", "taper", "straight_neck", "branch"})
        # branch geometry stays inside [0, L] along x
        xs = [p["x_m"] for poly in branch.polygons for p in poly["points_m"]]
        self.assertLessEqual(max(xs), 6e-3 + 1e-12)
        # invalid explicit neck/branch inputs are rejected instead of silently clamped
        with self.assertRaises(ValueError):
            make_copper_exit("straight_neck", 6e-3, 5e-3, 5e-3, 35e-6, neck_length_m=7e-3)
        with self.assertRaises(ValueError):
            make_copper_exit("straight_neck", 6e-3, 5e-3, 5e-3, 35e-6, neck_width_m=6e-3)
        with self.assertRaises(ValueError):
            make_copper_exit("branch", 6e-3, 5e-3, 3.75e-3, 35e-6, branch_angle_deg=2.0)
        with self.assertRaises(ValueError):
            make_copper_exit("unknown", 1e-3, 1e-3, 1e-3, 35e-6)


if __name__ == "__main__":
    unittest.main()
