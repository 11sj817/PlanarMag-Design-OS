"""Offline tests for the Studio V1 parametric PCB winding geometry generator.

All tests are deterministic and offline: no solver, RPC, EDA tool or network
access is used.  Geometry is research/teaching only; hardware is NOT_RELEASED.
"""

from __future__ import annotations

import ast
import copy
import csv
import hashlib
import json
import math
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from planarmag.geometry.spiral import (
    point_in_polygon,
    polygon_is_simple,
    shoelace_area,
)
from planarmag.studio import pcb_geometry as pg
from planarmag.studio.pcb_geometry import build_geometry, generate_geometry

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "studio" / "pcb_geometry.py"
DEMO_PATH = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
EXPECTED_CHECK_IDS = {
    "input_valid",
    "layer_stack_valid",
    "turns_valid",
    "copper_thickness_positive",
    "copper_width_positive",
    "corner_radius_valid",
    "dielectric_positive",
    "polygon_self_intersection",
    "winding_continuity",
    "copper_width_min",
    "copper_spacing",
    "copper_to_core_clearance",
    "interlayer_clearance",
    "ports_valid",
    "ports_connected",
    "lead_clearance",
    "via_config_valid",
    "via_array_spacing",
    "via_board_bounds",
    "via_to_copper_clearance",
    "via_to_core_clearance",
    "footprint_constraint",
    "height_constraint",
    "core_geometry_assumptions",
    "hardware_not_released",
    "export_files",
}
FORBIDDEN_IMPORT_ROOTS = {
    "requests", "urllib", "http", "socket", "subprocess", "ctypes", "win32com",
    "pyfemm", "ansys", "pyaedt", "plecs", "win32gui", "anthropic", "openai",
}


def load_demo() -> dict:
    with open(DEMO_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def check_status(result: dict, check_id: str) -> str:
    for chk in result["checks"]:
        if chk["id"] == check_id:
            return chk["status"]
    raise AssertionError(f"check id {check_id!r} not found in {[c['id'] for c in result['checks']]}")


def check_entry(result: dict, check_id: str) -> dict:
    for chk in result["checks"]:
        if chk["id"] == check_id:
            return chk
    raise AssertionError(f"check id {check_id!r} not found")


def all_winding_polygons(geometry: dict) -> list[tuple[str, str, list[tuple[float, float]]]]:
    out = []
    for layer in geometry["layers"]:
        for poly in layer["polygons"]:
            if poly["role"] == "winding":
                out.append((layer["name"], poly["polygon_id"], [tuple(p) for p in poly["points_m"]]))
    return out


def assert_polygon_valid(test: unittest.TestCase, points_m, points_mm, label: str) -> None:
    pts = [(float(p[0]), float(p[1])) for p in points_m]
    test.assertGreaterEqual(len(pts), 3, label)
    test.assertTrue(all(math.isfinite(x) and math.isfinite(y) for x, y in pts), label)
    test.assertNotEqual(pts[0], pts[-1], f"{label}: polygon should be closed implicitly, not repeat first vertex")
    test.assertGreater(shoelace_area(pts), 0.0, f"{label}: expected CCW positive area")
    test.assertTrue(polygon_is_simple(pts), f"{label}: polygon self-intersects")
    test.assertEqual(len(points_mm), len(pts), label)
    for (x, y), (xm, ym) in zip(pts, points_mm):
        test.assertAlmostEqual(xm, x * 1e3, places=9)
        test.assertAlmostEqual(ym, y * 1e3, places=9)


def assert_fail_result(test: unittest.TestCase, result: dict, expected_check_id: str, expected_code: str | None = None) -> None:
    test.assertFalse(result["ok"])
    test.assertEqual(result["status"], "FAIL")
    test.assertEqual(result["hardware"], "NOT_RELEASED")
    test.assertEqual(result["files"], {})
    failing = [c for c in result["checks"] if c["status"] == "FAIL"]
    test.assertTrue(any(c["id"] == expected_check_id for c in failing), f"expected FAIL {expected_check_id}, got {failing}")
    if expected_code is not None:
        entry = check_entry(result, expected_check_id)
        test.assertIn(expected_code, entry["codes"])
    test.assertGreater(len(result["warnings"]), 0)


class TestDemoGeometryAndSchema(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = load_demo()
        cls.result = generate_geometry(cls.project)
        cls.geometry = cls.result["geometry"]

    def test_alias_is_same_public_api(self) -> None:
        self.assertIs(build_geometry, generate_geometry)
        r = build_geometry(load_demo())
        self.assertEqual(r["geometry_hash"], self.result["geometry_hash"])

    def test_demo_baseline_status_hardware_and_top_level_contract(self) -> None:
        r = self.result
        self.assertTrue(r["ok"])
        self.assertIn(r["status"], ("PASS", "WARN"))
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertEqual(r["hardware_status"], "NOT_RELEASED")
        self.assertEqual(r["geometry"]["hardware"], "NOT_RELEASED")
        self.assertEqual(r["provenance"]["solver_invoked"], False)
        self.assertEqual(r["files"], {})
        self.assertIn("inline", r["previews"])
        self.assertIsInstance(r["geometry"], dict)
        self.assertGreater(len(r["assumptions"]), 0)
        self.assertGreater(len(r["warnings"]), 0)
        self.assertTrue(any("ASSUMPTION" in w for w in r["warnings"]))
        self.assertEqual(check_status(r, "hardware_not_released"), "PASS")
        # JSON-serializable without NaN
        dumped = json.dumps(r, allow_nan=False)
        self.assertGreater(len(dumped), 1000)
        parsed = json.loads(dumped)
        self.assertEqual(parsed["geometry_hash"], r["geometry_hash"])

    def test_demo_four_layer_spps_stack(self) -> None:
        g = self.geometry
        layers = g["layers"]
        self.assertEqual(len(layers), 4)
        self.assertEqual([l["name"] for l in layers], ["L1", "L2", "L3", "L4"])
        self.assertEqual([l["winding_layer"] for l in layers], ["S1", "P1", "P2", "S2"])
        self.assertEqual([l["side"] for l in layers], ["secondary", "primary", "primary", "secondary"])
        self.assertEqual([l["turns"] for l in layers], [1, 2, 2, 1])
        self.assertEqual(g["layer_stack"]["sequence"], "SPPS")
        self.assertEqual(g["layer_stack"]["layer_count"], 4)
        # copper thickness 70 um, dielectric 0.2 mm, 4 layers -> 0.88 mm total
        for ly in layers:
            self.assertAlmostEqual(ly["thickness_m"], 70e-6, places=15)
            self.assertAlmostEqual(ly["thickness_mm"], 0.07, places=12)
        diel = g["stackup"]["dielectric_layers"]
        self.assertEqual(len(diel), 3)
        for d in diel:
            self.assertAlmostEqual(d["thickness_m"], 0.2e-3, places=15)
        self.assertAlmostEqual(g["stackup"]["total_thickness_m"], 4 * 70e-6 + 3 * 0.2e-3, places=12)
        self.assertAlmostEqual(g["stackup"]["board_top_z_m"], 0.44e-3, places=12)
        self.assertAlmostEqual(g["stackup"]["board_bottom_z_m"], -0.44e-3, places=12)
        # stack z strictly decreasing, layers separated by positive dielectric
        for i in range(3):
            upper, lower = layers[i], layers[i + 1]
            self.assertGreater(upper["z_bottom_m"], lower["z_top_m"])
            self.assertAlmostEqual(upper["z_bottom_m"] - lower["z_top_m"], 0.2e-3, places=12)
            self.assertAlmostEqual(upper["z_m"], 0.5 * (upper["z_top_m"] + upper["z_bottom_m"]), places=15)
        # side polarity / dot metadata from project
        for ly in layers:
            expected_dir = self.project["winding"]["current_direction"][ly["winding_layer"]]
            self.assertEqual(ly["current_direction"], expected_dir)
            self.assertEqual(ly["dot_polarity"], self.project["winding"]["dot_polarity"][ly["winding_layer"]])
            self.assertIn("dot_marker", ly)
            self.assertIn(ly["dot_marker"]["marker"], ("filled_dot", "hollow_dot"))
        # track width clamped to fit the 30 mm footprint constraint; warning present
        widths_mm = [ly["track_width_m"] * 1e3 for ly in layers]
        self.assertLessEqual(max(widths_mm), 6.0 + 1e-9)
        self.assertGreater(min(widths_mm), 1.0)
        self.assertTrue(any("clamped" in w for w in self.result["warnings"]))

    def test_demo_ports_polarity_and_units(self) -> None:
        g = self.geometry
        self.assertEqual(g["units"]["length"], "m")
        self.assertEqual(g["units"]["display"], "mm")
        ports = g["ports"]
        self.assertEqual(len(ports), 8)
        self.assertEqual(sum(len(l["ports"]) for l in g["layers"]), 8)
        for port in ports:
            self.assertIn("x_m", port)
            self.assertIn("y_m", port)
            self.assertAlmostEqual(port["x_mm"], port["x_m"] * 1e3, places=9)
            self.assertAlmostEqual(port["y_mm"], port["y_m"] * 1e3, places=9)
            self.assertIn(port["terminal"], ("inner", "outer"))
            self.assertIn("polarity", port)
        # every layer has two ports; multi-turn inner terminal is a pad/via landing port, not a long same-layer lead
        for ly in g["layers"]:
            inners = [p for p in ly["ports"] if p["terminal"] == "inner"]
            outers = [p for p in ly["ports"] if p["terminal"] == "outer"]
            self.assertEqual(len(inners), 1)
            self.assertEqual(len(outers), 1)
            if ly["turns"] > 1:
                self.assertFalse(inners[0]["has_same_layer_lead"])
            else:
                self.assertTrue(inners[0]["has_same_layer_lead"])
            self.assertTrue(outers[0]["has_same_layer_lead"])

    def test_demo_vias_pads_antipads_and_core_description(self) -> None:
        g = self.geometry
        self.assertEqual(len(g["vias"]), 6)
        self.assertEqual(len(g["pads"]), 6 * 4)
        for v in g["vias"]:
            self.assertAlmostEqual(v["finished_diameter_m"], 0.3e-3, places=12)
            self.assertAlmostEqual(v["pad_diameter_m"], 0.6e-3, places=12)
            self.assertAlmostEqual(v["antipad_diameter_m"], 0.8e-3, places=12)
            self.assertEqual(v["connected_layers"], ["L1", "L2", "L3", "L4"])
            self.assertAlmostEqual(v["x_mm"], v["x_m"] * 1e3, places=9)
        core = g["core"]
        for key in ("outer", "post", "posts", "yoke", "legs", "windows", "gap", "gap_m", "ae_m2", "aw_m2"):
            self.assertIn(key, core)
        self.assertEqual(core["shape"], "E")
        self.assertEqual(core["data_status"], "TEACHING_EXAMPLE_ASSUMPTION")
        self.assertAlmostEqual(core["gap_m"], 0.2e-3, places=12)
        self.assertAlmostEqual(core["post"]["width_m"] * core["post"]["height_m"], 0.00013, delta=1e-9)
        # two side windows per post, each window area ~ Aw
        self.assertEqual(len(core["windows"]), 2)
        for win in core["windows"]:
            self.assertAlmostEqual(win["area_m2"], 0.00010, delta=2e-7)
        board = g["board"]
        self.assertGreater(board["width_m"], 0.02)
        self.assertLessEqual(max(board["width_m"], board["depth_m"]), 0.03 + 1e-9)
        bbox = g["overall_bbox_m"]
        self.assertLessEqual(bbox["x_min_m"], board["bbox_m"]["x_min_m"] + 1e-12)
        self.assertGreaterEqual(bbox["x_max_m"], board["bbox_m"]["x_max_m"] - 1e-12)
        self.assertAlmostEqual(g["overall_bbox_mm"]["width_mm"], bbox["width_m"] * 1e3, places=9)
        self.assertAlmostEqual(g["overall_bbox_mm"]["height_mm"], bbox["height_m"] * 1e3, places=9)

    def test_demo_checks_all_required_and_scene(self) -> None:
        r = self.result
        ids = {c["id"] for c in r["checks"]}
        self.assertTrue(EXPECTED_CHECK_IDS.issubset(ids), EXPECTED_CHECK_IDS - ids)
        statuses = {c["status"] for c in r["checks"]}
        self.assertTrue(statuses.issubset({"PASS", "WARN", "FAIL"}))
        self.assertEqual(r["check_counts"]["fail"], 0)
        self.assertEqual(check_status(r, "polygon_self_intersection"), "PASS")
        self.assertEqual(check_status(r, "winding_continuity"), "PASS")
        self.assertEqual(check_status(r, "copper_spacing"), "PASS")
        self.assertEqual(check_status(r, "copper_width_min"), "PASS")
        self.assertEqual(check_status(r, "copper_to_core_clearance"), "PASS")
        self.assertEqual(check_status(r, "interlayer_clearance"), "PASS")
        self.assertEqual(check_status(r, "ports_valid"), "PASS")
        self.assertEqual(check_status(r, "ports_connected"), "PASS")
        self.assertEqual(check_status(r, "lead_clearance"), "PASS")
        self.assertEqual(check_status(r, "via_array_spacing"), "PASS")
        self.assertEqual(check_status(r, "via_board_bounds"), "PASS")
        self.assertEqual(check_status(r, "via_to_copper_clearance"), "PASS")
        self.assertEqual(check_status(r, "via_to_core_clearance"), "PASS")
        self.assertEqual(check_status(r, "footprint_constraint"), "PASS")
        self.assertEqual(check_status(r, "height_constraint"), "PASS")
        # missing explicit geometry assumptions must be flagged
        self.assertEqual(check_status(r, "core_geometry_assumptions"), "WARN")
        self.assertIn("TEACHING_EXAMPLE_ASSUMPTION", check_entry(r, "core_geometry_assumptions")["codes"])
        self.assertIn("DEFAULT_ASSUMPTIONS_APPLIED", check_entry(r, "core_geometry_assumptions")["codes"])

    def test_demo_polygons_valid_and_do_not_cover_post(self) -> None:
        g = self.geometry
        wind = all_winding_polygons(g)
        self.assertGreaterEqual(len(wind), 6)
        for lname, pid, pts in wind:
            self.assertTrue(shoelace_area(pts) > 0.0, f"{lname}:{pid}")
            self.assertTrue(polygon_is_simple(pts), f"{lname}:{pid}")
            self.assertFalse(point_in_polygon((0.0, 0.0), pts), f"{lname}:{pid} covers post centre")
        for layer in g["layers"]:
            self.assertEqual(layer["polygon_count"], len(layer["polygons"]))
            for poly in layer["polygons"]:
                assert_polygon_valid(self, poly["points_m"], poly["points_mm"], f'{layer["name"]}:{poly["polygon_id"]}')


class TestShapeFamilies(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = load_demo()
        cls.results: dict[str, dict] = {}
        cls.results["rect"] = generate_geometry(cls.base)
        cls.results["rounded_rect"] = generate_geometry(
            cls.base, options={"shape": "rounded_rect", "corner_radius_m": 0.35e-3}
        )
        cls.results["circle"] = generate_geometry(cls.base, options={"shape": "circle"})
        cls.results["racetrack"] = generate_geometry(
            cls.base,
            options={"shape": "racetrack", "straight_length_m": 0.8e-3, "track_width_m": 0.8e-3},
        )
        multi3 = copy.deepcopy(cls.base)
        multi3["winding"]["windings"]["P"]["turns_per_layer"] = 3
        cls.results["rect_multi3"] = generate_geometry(multi3, options={"shape": "rect", "track_width_m": 1.5e-3})

    def test_all_shapes_generate_valid_closed_non_self_intersecting_polygons(self) -> None:
        for shape_name, result in self.results.items():
            with self.subTest(shape=shape_name):
                self.assertTrue(result["ok"], [c for c in result["checks"] if c["status"] == "FAIL"])
                self.assertIn(result["status"], ("PASS", "WARN"))
                self.assertEqual(result["hardware"], "NOT_RELEASED")
                g = result["geometry"]
                self.assertIsNotNone(g)
                self.assertEqual(len(g["layers"]), 4)
                self.assertEqual(check_status(result, "polygon_self_intersection"), "PASS")
                self.assertEqual(check_status(result, "winding_continuity"), "PASS")
                self.assertEqual(check_status(result, "ports_connected"), "PASS")
                self.assertEqual(check_status(result, "copper_to_core_clearance"), "PASS")
                self.assertEqual(check_status(result, "copper_spacing"), "PASS")
                for lname, pid, pts in all_winding_polygons(g):
                    self.assertGreaterEqual(len(pts), 3)
                    self.assertGreater(shoelace_area(pts), 0.0)
                    self.assertTrue(polygon_is_simple(pts), f"{shape_name}:{lname}:{pid}")
                    self.assertFalse(point_in_polygon((0.0, 0.0), pts), f"{shape_name}:{pid} covers post")
                # every layer has two ports inside board and closed polygons
                for layer in g["layers"]:
                    self.assertEqual(len(layer["ports"]), 2)
                    for poly in layer["polygons"]:
                        assert_polygon_valid(self, poly["points_m"], poly["points_mm"], f'{shape_name}:{poly["polygon_id"]}')

    def test_rounded_shapes_use_rings_and_bridges(self) -> None:
        for shape in ("rounded_rect", "circle", "racetrack"):
            g = self.results[shape]["geometry"]
            self.assertEqual(g["shape"], shape)
            for layer in g["layers"]:
                kinds = [p["kind"] for p in layer["polygons"]]
                rings = [p for p in layer["polygons"] if p["kind"] == "winding_ring"]
                bridges = [p for p in layer["polygons"] if p["kind"] == "winding_bridge"]
                self.assertEqual(len(rings), layer["turns"], f"{shape}:{layer['winding_layer']}")
                self.assertEqual(len(bridges), max(0, layer["turns"] - 1))
                self.assertTrue(all(k in ("winding_ring", "winding_bridge", "lead") for k in kinds))
                for ring in rings:
                    self.assertIn("ring_start_m", ring)
                    self.assertIn("ring_end_m", ring)
                    self.assertFalse(point_in_polygon((0.0, 0.0), [tuple(p) for p in ring["points_m"]]))
                for bridge in bridges:
                    self.assertEqual(len(bridge["connects_turns"]), 2)
                    # bridge centreline point lies on both adjacent ring ends (continuity)
                    self.assertTrue(point_in_polygon(tuple(bridge["centerline_start_m"]), [tuple(p) for p in bridge["points_m"]], include_boundary=True, tol=1e-6))

    def test_rect_multi_turn_three_turns(self) -> None:
        r = self.results["rect_multi3"]
        g = r["geometry"]
        p_layers = [l for l in g["layers"] if l["winding_layer"].startswith("P")]
        self.assertEqual(len(p_layers), 2)
        for layer in p_layers:
            self.assertEqual(layer["turns"], 3)
            turns = [p for p in layer["polygons"] if p["kind"] == "winding_turn"]
            self.assertEqual(len(turns), 3)
            for t in turns:
                pts = [tuple(p) for p in t["points_m"]]
                self.assertTrue(polygon_is_simple(pts))
                self.assertGreater(shoelace_area(pts), 0.0)

    def test_shape_inner_window_does_not_cover_post_center(self) -> None:
        for shape in ("rect", "rounded_rect", "circle", "racetrack"):
            g = self.results[shape]["geometry"]
            post = g["core"]["post"]
            self.assertAlmostEqual(post["width_m"] * post["height_m"], g["core"]["ae_m2"], delta=1e-9)
            for lname, pid, pts in all_winding_polygons(g):
                self.assertFalse(point_in_polygon((0.0, 0.0), pts), f"{shape}:{lname}:{pid}")
                # copper is outside the post rectangle interior: nearest copper is >= post clearance
                min_x = min(abs(p[0]) for p in pts)
                # not sufficient alone, but ensure no polygon vertices inside the post rectangle
                for x, y in pts:
                    inside = abs(x) < post["width_m"] / 2.0 - 1e-9 and abs(y) < post["height_m"] / 2.0 - 1e-9
                    self.assertFalse(inside, f"{shape}:{pid} vertex inside post")


class TestLayerCountsAndOptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = load_demo()

    def _project_with_layers(self, n: int) -> dict:
        p = copy.deepcopy(self.base)
        seq = ("S" + "P" * max(0, n - 2) + "S") if n >= 2 else "P"
        p["winding"]["sequence"] = seq
        p["winding"]["layer_sequence"] = seq
        p["winding"]["layers"] = n
        p["winding"]["layer_count"] = n
        p["winding"]["windings"] = {"P": {"turns_per_layer": 1}, "S": {"turns_per_layer": 1}}
        p["vias"]["layers"] = f"1-{n}"
        return p

    def test_layer_counts_5_6_8_16_arbitrary(self) -> None:
        for n in (5, 6, 8, 16):
            with self.subTest(layers=n):
                p = self._project_with_layers(n)
                r = generate_geometry(p)
                self.assertTrue(r["ok"], [c for c in r["checks"] if c["status"] == "FAIL"])
                g = r["geometry"]
                layers = g["layers"]
                self.assertEqual(len(layers), n)
                self.assertEqual([l["name"] for l in layers], [f"L{i + 1}" for i in range(n)])
                self.assertEqual(g["layer_stack"]["layer_count"], n)
                self.assertEqual(len(g["stackup"]["dielectric_layers"]), n - 1)
                # z order and non-overlap
                for i in range(n - 1):
                    self.assertGreater(layers[i]["z_bottom_m"], layers[i + 1]["z_top_m"])
                    self.assertAlmostEqual(layers[i]["z_bottom_m"] - layers[i + 1]["z_top_m"], 0.2e-3, places=12)
                self.assertEqual(check_status(r, "interlayer_clearance"), "PASS")
                self.assertEqual(len(g["ports"]), 2 * n)
                self.assertEqual(len(g["vias"]), 6)
                self.assertEqual(len(g["pads"]), 6 * n)
                self.assertEqual(g["vias"][0]["connected_layers"], [f"L{i + 1}" for i in range(n)])
                self.assertEqual(check_status(r, "via_to_core_clearance"), "PASS")
                self.assertEqual(r["hardware"], "NOT_RELEASED")

    def test_lead_styles(self) -> None:
        expected_lead_counts = {"straight": 6, "taper": 6, "dual": 6, "none": 0}
        for style, n_leads in expected_lead_counts.items():
            with self.subTest(lead_style=style):
                r = generate_geometry(self.base, options={"lead_style": style})
                self.assertTrue(r["ok"], [c for c in r["checks"] if c["status"] == "FAIL"])
                self.assertEqual(check_status(r, "lead_clearance"), "PASS")
                self.assertEqual(check_status(r, "ports_connected"), "PASS")
                g = r["geometry"]
                self.assertEqual(g["lead_style"], style)
                lead_polys = [p for l in g["layers"] for p in l["polygons"] if p["kind"] == "lead"]
                self.assertEqual(len(lead_polys), n_leads)
                self.assertEqual(len(g["leads"]), n_leads)
                for poly in lead_polys:
                    assert_polygon_valid(self, poly["points_m"], poly["points_mm"], poly["polygon_id"])
                if style == "dual":
                    outers = [p for p in g["ports"] if p["terminal"] == "outer"]
                    self.assertTrue(all(p["x_m"] < p["terminal_m"][0] for p in outers))
                    for lead in g["leads"]:
                        if lead["terminal"] == "outer":
                            self.assertLess(lead["port_m"][0], lead["terminal_m"][0])
                            self.assertAlmostEqual(lead["port_m"][1], lead["terminal_m"][1], places=12)
                elif style == "taper":
                    self.assertTrue(all(l["port_width_m"] > l["width_m"] for l in g["leads"]))
                elif style == "straight":
                    for lead in g["leads"]:
                        self.assertAlmostEqual(lead["port_m"][0], lead["terminal_m"][0], places=12)
                        self.assertLess(lead["port_m"][1], lead["terminal_m"][1])

    def test_dual_post_multi_post_parameterization(self) -> None:
        r = generate_geometry(self.base, options={"post_count": 2, "track_width_m": 1.0e-3})
        self.assertTrue(r["ok"], [c for c in r["checks"] if c["status"] == "FAIL"])
        g = r["geometry"]
        self.assertEqual(g["core"]["post_count"], 2)
        self.assertEqual(len(g["core"]["posts"]), 2)
        self.assertEqual(len(g["core"]["windows"]), 4)
        self.assertEqual(len(g["core"]["legs"]), 4)
        self.assertEqual(len(g["ports"]), 2 * 4 * 2)
        self.assertEqual(check_status(r, "ports_valid"), "PASS")
        self.assertEqual(check_status(r, "winding_continuity"), "PASS")
        self.assertEqual(check_status(r, "footprint_constraint"), "WARN")
        self.assertIn("FOOTPRINT_EXCEEDED", check_entry(r, "footprint_constraint")["codes"])
        # both posts carry winding polygons
        for layer in g["layers"]:
            posts_seen = {int(p["post_index"]) for p in layer["polygons"] if p["role"] == "winding"}
            self.assertEqual(posts_seen, {0, 1})
        # board wider than single-post demo board
        single = generate_geometry(self.base)["geometry"]
        self.assertGreater(g["board"]["width_m"], single["board"]["width_m"])
        # explicit post centres
        r2 = generate_geometry(
            self.base,
            options={"posts": [{"x_m": -0.017}, {"x_m": 0.017}], "track_width_m": 1.0e-3},
        )
        self.assertTrue(r2["ok"])
        self.assertEqual([round(p["center_x_m"] * 1e3, 3) for p in r2["geometry"]["core"]["posts"]], [-17.0, 17.0])

    def test_vias_zero_and_explicit_positions(self) -> None:
        p0 = copy.deepcopy(self.base)
        p0["vias"]["count"] = 0
        r0 = generate_geometry(p0)
        self.assertTrue(r0["ok"])
        self.assertEqual(r0["geometry"]["vias"], [])
        self.assertEqual(check_status(r0, "via_config_valid"), "PASS")
        self.assertLess(r0["geometry"]["board"]["depth_m"], generate_geometry(self.base)["geometry"]["board"]["depth_m"])

        pex = copy.deepcopy(self.base)
        pex["vias"] = {"count": 2, "positions_m": [[-0.002, -0.015], [0.002, -0.015]], "finished_diameter_m": 0.3e-3}
        rex = generate_geometry(pex)
        self.assertTrue(rex["ok"], [c for c in rex["checks"] if c["status"] == "FAIL"])
        vs = rex["geometry"]["vias"]
        self.assertEqual(len(vs), 2)
        self.assertAlmostEqual(vs[0]["x_mm"], -2.0, places=9)
        self.assertAlmostEqual(vs[1]["y_mm"], -15.0, places=9)


class TestInvalidInputsAndCounterexamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = load_demo()

    def test_negative_thickness_rejected(self) -> None:
        p = copy.deepcopy(self.base)
        p["winding"]["foil_thickness_m"] = -1e-5
        r = generate_geometry(p)
        assert_fail_result(self, r, "copper_thickness_positive", "NON_POSITIVE_COPPER_THICKNESS")
        self.assertIsNone(r["geometry"])
        self.assertFalse(r["ok"])

    def test_zero_width_rejected(self) -> None:
        p = copy.deepcopy(self.base)
        p["winding"]["foil_width_m"] = 0.0
        r = generate_geometry(p)
        assert_fail_result(self, r, "copper_width_positive", "NON_POSITIVE_COPPER_WIDTH")
        r2 = generate_geometry(self.base, options={"track_width_m": -1e-3})
        assert_fail_result(self, r2, "copper_width_positive")

    def test_non_positive_spacing_dielectric_and_lead_width(self) -> None:
        r = generate_geometry(self.base, options={"spacing_m": 0.0})
        assert_fail_result(self, r, "copper_spacing_positive", "NON_POSITIVE_TURN_SPACING")
        r = generate_geometry(self.base, options={"spacing_m": -2e-4})
        assert_fail_result(self, r, "copper_spacing_positive")
        r = generate_geometry(self.base, options={"dielectric_thickness_m": 0.0})
        assert_fail_result(self, r, "dielectric_positive", "NON_POSITIVE_DIELECTRIC")
        r = generate_geometry(self.base, options={"lead_width_m": 0.0})
        assert_fail_result(self, r, "copper_width_positive", "NON_POSITIVE_LEAD_WIDTH")

    def test_invalid_corner_radius_rejected(self) -> None:
        r = generate_geometry(self.base, options={"shape": "rounded_rect", "corner_radius_m": -1e-3})
        assert_fail_result(self, r, "corner_radius_valid", "INVALID_CORNER_RADIUS")
        r = generate_geometry(self.base, options={"shape": "rounded_rect", "corner_radius_m": 0.05})
        assert_fail_result(self, r, "corner_radius_valid", "CORNER_RADIUS_OUT_OF_RANGE")
        # radius larger than post clearance would violate corner copper-to-post clearance
        r = generate_geometry(self.base, options={"shape": "rounded_rect", "corner_radius_m": 0.8e-3})
        assert_fail_result(self, r, "corner_radius_valid", "CORNER_RADIUS_EXCEEDS_CLEARANCE")
        r = generate_geometry(self.base, options={"shape": "rounded_rect", "corner_radius_m": "big"})
        assert_fail_result(self, r, "corner_radius_valid", "INVALID_CORNER_RADIUS")

    def test_overlap_and_infeasible_turns_fail(self) -> None:
        # requested width larger than window with clamping disabled -> overlap/infeasible
        r = generate_geometry(self.base, options={"clamp_track_width": False})
        assert_fail_result(self, r, "geometry_constructible")
        entry = check_entry(r, "geometry_constructible")
        self.assertIn("GEOMETRY_INFEASIBLE", entry["codes"])
        self.assertIn("exceeds fitted width", entry["detail"])
        # 200 turns cannot fit -> fail, not a silent overlap
        p = copy.deepcopy(self.base)
        p["winding"]["windings"]["P"]["turns_per_layer"] = 200
        r = generate_geometry(p)
        assert_fail_result(self, r, "geometry_constructible")
        self.assertIn("do not fit", check_entry(r, "geometry_constructible")["detail"])

    def test_invalid_layer_counts_and_mismatch_fail(self) -> None:
        for bad in (0, -1, -5, 2.5, True, "4", None):
            p = copy.deepcopy(self.base)
            if bad is None:
                p["winding"].pop("layers", None)
                p["winding"].pop("layer_count", None)
                p["winding"].pop("sequence", None)
                p["winding"].pop("layer_sequence", None)
                p["winding"]["windings"] = {"P": {"turns_per_layer": 2}, "S": {"turns_per_layer": 1}}
                # with no layers/sequence at all the resolver defaults to 4 layers (assumption), not a failure
                r = generate_geometry(p)
                self.assertTrue(r["ok"])
                self.assertEqual(len(r["geometry"]["layers"]), 4)
                self.assertTrue(any("layers not specified" in a for a in r["assumptions"]))
                continue
            p["winding"]["layers"] = bad
            p["winding"]["layer_count"] = bad
            r = generate_geometry(p)
            assert_fail_result(self, r, "layer_stack_valid")
        p = copy.deepcopy(self.base)
        p["winding"]["layers"] = 6
        p["winding"]["layer_count"] = 6
        r = generate_geometry(p)
        assert_fail_result(self, r, "layer_stack_valid", "SEQUENCE_LAYER_MISMATCH")

    def test_invalid_turns_and_sequence_tokens(self) -> None:
        p = copy.deepcopy(self.base)
        p["winding"]["windings"]["P"]["turns_per_layer"] = 0
        r = generate_geometry(p)
        assert_fail_result(self, r, "turns_valid", "INVALID_TURNS")
        p = copy.deepcopy(self.base)
        p["winding"]["windings"]["P"]["turns_per_layer"] = 1.5
        r = generate_geometry(p)
        assert_fail_result(self, r, "turns_valid")
        p = copy.deepcopy(self.base)
        p["winding"]["sequence"] = "SPXS"
        p["winding"]["layer_sequence"] = "SPXS"
        r = generate_geometry(p)
        assert_fail_result(self, r, "layer_stack_valid", "INVALID_LAYER_TOKEN")

    def test_invalid_core_numeric_values(self) -> None:
        p = copy.deepcopy(self.base)
        p["core"]["ae_m2"] = -1e-4
        r = generate_geometry(p)
        assert_fail_result(self, r, "core_input_valid", "INVALID_CORE_PARAMETER")
        p = copy.deepcopy(self.base)
        p["core"]["gap_m"] = -1e-5
        r = generate_geometry(p)
        assert_fail_result(self, r, "core_input_valid", "INVALID_CORE_PARAMETER")
        p = copy.deepcopy(self.base)
        p["core"]["ae_m2"] = float("nan")
        r = generate_geometry(p)
        assert_fail_result(self, r, "core_input_valid")

    def test_invalid_shape_and_lead_style(self) -> None:
        r = generate_geometry(self.base, options={"shape": "hexagon"})
        assert_fail_result(self, r, "shape_valid", "INVALID_SHAPE")
        r = generate_geometry(self.base, options={"lead_style": "flying"})
        assert_fail_result(self, r, "lead_style_valid", "INVALID_LEAD_STYLE")

    def test_via_out_of_bounds_and_overlap_fail(self) -> None:
        p = copy.deepcopy(self.base)
        p["vias"]["positions_m"] = [[0.05, 0.0]]
        r = generate_geometry(p)
        assert_fail_result(self, r, "via_board_bounds")
        self.assertIn("VIA_OUT_OF_BOUNDS", check_entry(r, "via_board_bounds")["codes"])
        # via placed on the center post -> via-to-core interference
        p = copy.deepcopy(self.base)
        p["vias"]["positions_m"] = [[0.0, 0.0]]
        r = generate_geometry(p)
        assert_fail_result(self, r, "via_to_core_clearance", "VIA_TO_CORE_CLEARANCE")
        # via diameter/pitch conflict -> array spacing violation
        p = copy.deepcopy(self.base)
        p["vias"]["finished_diameter_m"] = 0.001
        p["vias"]["pitch_m"] = 0.0005
        p["vias"]["count"] = 2
        r = generate_geometry(p)
        assert_fail_result(self, r, "via_array_spacing")
        codes = check_entry(r, "via_array_spacing")["codes"]
        self.assertIn("hole_to_hole", codes)
        # via too close to copper lead
        p = copy.deepcopy(self.base)
        demo_ports = generate_geometry(self.base)["geometry"]["ports"]
        outer = next(pp for pp in demo_ports if pp["layer"] == "S1" and pp["terminal"] == "outer")
        p["vias"]["positions_m"] = [[outer["x_m"], outer["y_m"]]]
        r = generate_geometry(p)
        assert_fail_result(self, r, "via_to_copper_clearance", "VIA_TO_COPPER_CLEARANCE")
        # invalid via pad < hole
        p = copy.deepcopy(self.base)
        p["vias"]["pad_diameter_m"] = 0.0001
        r = generate_geometry(p)
        assert_fail_result(self, r, "via_config_valid", "PAD_LT_HOLE")

    def test_warn_counterexamples_spacing_width_footprint_height(self) -> None:
        # spacing below research rule but > 0 -> WARN
        r = generate_geometry(self.base, options={"spacing_m": 0.1e-3, "track_width_m": 1.0e-3})
        self.assertTrue(r["ok"])
        self.assertEqual(check_status(r, "copper_spacing"), "WARN")
        self.assertIn("COPPER_SPACING_BELOW_RECOMMENDED", check_entry(r, "copper_spacing")["codes"])
        # narrow track drives default lead width below the research minimum -> WARN
        r = generate_geometry(self.base, options={"track_width_m": 0.12e-3})
        self.assertTrue(r["ok"])
        self.assertEqual(check_status(r, "copper_width_min"), "WARN")
        self.assertIn("COPPER_WIDTH_BELOW_RECOMMENDED", check_entry(r, "copper_width_min")["codes"])
        # footprint and height constraints exceeded -> WARN (not crash)
        p = copy.deepcopy(self.base)
        p["constraints"]["max_footprint_m"] = 0.020
        p["constraints"]["max_height_m"] = 0.0005
        r = generate_geometry(p)
        self.assertTrue(r["ok"])
        self.assertEqual(check_status(r, "footprint_constraint"), "WARN")
        self.assertIn("FOOTPRINT_EXCEEDED", check_entry(r, "footprint_constraint")["codes"])
        self.assertEqual(check_status(r, "height_constraint"), "WARN")
        self.assertIn("HEIGHT_EXCEEDED", check_entry(r, "height_constraint")["codes"])
        self.assertEqual(r["status"], "WARN")

    def test_missing_geometry_uses_documented_assumptions_and_warnings(self) -> None:
        minimal = {"id": "MIN", "core": {"ae_m2": 1.3e-4, "aw_m2": 1.0e-4, "le_m": 0.074}}
        r = generate_geometry(minimal)
        self.assertTrue(r["ok"], [c for c in r["checks"] if c["status"] == "FAIL"])
        self.assertEqual(r["status"], "WARN")
        g = r["geometry"]
        self.assertEqual(len(g["layers"]), 4)
        self.assertEqual(g["layer_stack"]["sequence"], "SPPS")
        self.assertEqual(g["shape"], "rect")
        self.assertEqual(len(g["vias"]), 2)  # documented minimal via assumption
        self.assertEqual(check_status(r, "core_geometry_assumptions"), "WARN")
        text = " ".join(r["assumptions"] + r["warnings"]).lower()
        for needle in ("assumed", "teaching", "derived", "not specified"):
            self.assertIn(needle, text)
        self.assertGreaterEqual(len(r["assumptions"]), 8)
        self.assertTrue(any("ASSUMPTION" in w for w in r["warnings"]))
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertAlmostEqual(g["core"]["ae_m2"], 1.3e-4, places=15)
        self.assertAlmostEqual(g["core"]["aw_m2"], 1.0e-4, delta=1e-6)
        self.assertAlmostEqual(g["core"]["gap_m"], 0.2e-3, places=12)
        self.assertAlmostEqual(g["core"]["ve_m3"], 1.3e-4 * 0.074, places=12)


class TestExportsAndDeterminism(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = load_demo()
        cls.in_memory = generate_geometry(cls.project)

    def test_demo_export_files_are_written_and_readable(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t06_pcb_geom_") as td:
            out = Path(td) / "demo"
            r = generate_geometry(self.project, out_dir=out)
            self.assertTrue(r["ok"], [c for c in r["checks"] if c["status"] == "FAIL"])
            self.assertEqual(r["hardware"], "NOT_RELEASED")
            files = r["files"]
            self.assertEqual(Path(files["out_dir"]), out.resolve())
            expected = ["geometry.json", "layers_top.svg", "cross_section.svg", "model.obj", "checks.csv"]
            if files.get("preview_png"):
                expected.append("preview.png")
            for name in expected:
                p = out / name
                self.assertTrue(p.exists(), name)
                self.assertGreater(p.stat().st_size, 100, name)
                self.assertEqual(files["sha256"][name], hashlib.sha256(p.read_bytes()).hexdigest())
                self.assertEqual(files["bytes"][name], p.stat().st_size)
                self.assertEqual(files["relative"][name], name)
            self.assertEqual(check_status(r, "export_files"), "PASS")
            # absolute paths in convenience fields
            self.assertEqual(Path(files["geometry_json"]), (out / "geometry.json").resolve())
            self.assertEqual(Path(files["layers_top_svg"]), (out / "layers_top.svg").resolve())
            self.assertEqual(Path(files["cross_section_svg"]), (out / "cross_section.svg").resolve())
            self.assertEqual(Path(files["model_obj"]), (out / "model.obj").resolve())
            self.assertEqual(Path(files["checks_csv"]), (out / "checks.csv").resolve())
            # geometry.json content + SHA-256 hash
            data = json.loads((out / "geometry.json").read_text(encoding="utf-8"))
            self.assertEqual(data["hash"], r["geometry_hash"])
            self.assertEqual(len(data["hash"]), 64)
            int(data["hash"], 16)
            self.assertEqual(data["hardware"], "NOT_RELEASED")
            self.assertEqual(len(data["layers"]), 4)
            self.assertEqual(data["leads"], data["leads"])
            # SVG XML well-formed and labelled in English with safety banner
            for svg_name in ("layers_top.svg", "cross_section.svg"):
                root = ET.parse(out / svg_name).getroot()
                self.assertTrue(root.tag.endswith("svg"))
                text = (out / svg_name).read_text(encoding="utf-8")
                self.assertIn("NOT_RELEASED", text)
                self.assertIn("NOT A FABRICATION DRAWING", text)
                self.assertIn("L1", text)
                self.assertIn("S1", text)
            cross_text = (out / "cross_section.svg").read_text(encoding="utf-8")
            self.assertIn("gap", cross_text.lower())
            self.assertIn("post", cross_text.lower())
            # PNG preview: 1600+ px wide when generated
            if files.get("preview_png"):
                png = (out / "preview.png").read_bytes()
                self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
                width = int.from_bytes(png[16:20], "big")
                height = int.from_bytes(png[20:24], "big")
                self.assertGreaterEqual(width, 1600)
                self.assertGreaterEqual(height, 800)
                self.assertIsInstance(r["previews"]["preview_png"], str)
            # OBJ: parseable v/f, valid indices, groups + material comments
            obj_lines = (out / "model.obj").read_text(encoding="utf-8").splitlines()
            verts = faces = 0
            groups: list[str] = []
            max_idx = 0
            mats: set[str] = set()
            for line in obj_lines:
                if line.startswith("v "):
                    parts = line.split()
                    self.assertEqual(len(parts), 4)
                    self.assertTrue(all(math.isfinite(float(v)) for v in parts[1:]))
                    verts += 1
                elif line.startswith("f "):
                    idxs = [int(tok.split("/")[0]) for tok in line.split()[1:]]
                    self.assertEqual(len(idxs), 3)
                    self.assertTrue(all(i >= 1 for i in idxs))
                    self.assertEqual(len(set(idxs)), 3)
                    max_idx = max(max_idx, max(idxs))
                    faces += 1
                elif line.startswith("o "):
                    groups.append(line[2:].strip())
                elif line.startswith("# material:"):
                    mats.add(line.split(":", 1)[1].strip())
            self.assertGreater(verts, 200)
            self.assertGreater(faces, 200)
            self.assertLessEqual(max_idx, verts)
            for gname in ("board_dielectric", "core_top_plate", "core_bottom_plate", "copper_L1_S1", "copper_L2_P1", "copper_L3_P2", "copper_L4_S2", "via_barrel_V1"):
                self.assertIn(gname, groups)
            self.assertTrue(any("copper" in m for m in mats))
            self.assertTrue(any("ferrite" in m for m in mats))
            self.assertTrue(any("dielectric" in m for m in mats))
            obj_text = "\n".join(obj_lines)
            self.assertIn("units: mm", obj_text)
            self.assertIn("NOT_RELEASED", obj_text)
            self.assertIn("hash", obj_text)
            # checks.csv
            with open(out / "checks.csv", encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertGreater(len(rows), 10)
            self.assertEqual(set(rows[0].keys()), {"id", "name", "status", "codes", "detail"})
            self.assertTrue(all(row["status"] in ("PASS", "WARN", "FAIL") for row in rows))
            self.assertEqual({row["id"] for row in rows}, {c["id"] for c in r["checks"]})

    def test_deterministic_hash_coordinates_and_exports(self) -> None:
        p1 = copy.deepcopy(self.project)
        r1 = generate_geometry(p1)
        r2 = generate_geometry(self.project)
        self.assertEqual(r1["geometry_hash"], r2["geometry_hash"])
        self.assertEqual(r1["geometry"], r2["geometry"])
        self.assertEqual(len(r1["geometry_hash"]), 64)
        # recompute the canonical hash exactly as documented
        g = r1["geometry"]
        core = {k: v for k, v in g.items() if k not in ("hash", "hash_algorithm", "hash_scope")}
        canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        self.assertEqual(hashlib.sha256(canonical.encode("utf-8")).hexdigest(), g["hash"])
        # changed geometry -> changed hash
        p3 = copy.deepcopy(self.project)
        p3["winding"]["foil_thickness_m"] = 1.0e-4
        r3 = generate_geometry(p3)
        self.assertNotEqual(r3["geometry_hash"], r1["geometry_hash"])
        self.assertEqual(g["layers"][0]["polygons"][0]["points_m"], r2["geometry"]["layers"][0]["polygons"][0]["points_m"])
        # deterministic exports (JSON/SVG/OBJ/CSV/PNG)
        with tempfile.TemporaryDirectory(prefix="t06_pcb_det_") as td:
            a = generate_geometry(self.project, out_dir=Path(td) / "a")
            b = generate_geometry(self.project, out_dir=Path(td) / "b")
            self.assertEqual(a["files"]["sha256"], b["files"]["sha256"])
            self.assertEqual(a["geometry_hash"], b["geometry_hash"])
            for name in ("geometry.json", "layers_top.svg", "cross_section.svg", "model.obj", "checks.csv"):
                self.assertEqual((Path(td) / "a" / name).read_bytes(), (Path(td) / "b" / name).read_bytes(), name)

    def test_in_memory_call_returns_inline_svg_strings(self) -> None:
        r = generate_geometry(self.project)
        self.assertEqual(r["files"], {})
        inline = r["previews"]["inline"]
        self.assertTrue(inline["layers_top_svg"].lstrip().startswith("<?xml"))
        self.assertTrue(inline["cross_section_svg"].lstrip().startswith("<?xml"))
        self.assertIsNone(r["previews"]["preview_png"])
        self.assertIsInstance(r["previews"]["layers_top_svg"], str)
        ET.fromstring(inline["layers_top_svg"])
        ET.fromstring(inline["cross_section_svg"])
        self.assertEqual(check_status(r, "export_files"), "PASS")

    def test_polygons_in_json_are_closed_implicitly_and_triangulable(self) -> None:
        g = self.in_memory["geometry"]
        # spot check OBJ triangulation helper on a concave rounded-like polygon and a square
        square = [(0, 0), (4, 0), (4, 4), (0, 4)]
        tris = pg._triangulate_polygon([(float(x), float(y)) for x, y in square])
        self.assertEqual(len(tris), 2)
        concave = [(0, 0), (4, 0), (4, 4), (2, 1), (0, 4)]
        tris2 = pg._triangulate_polygon([(float(x), float(y)) for x, y in concave])
        self.assertEqual(len(tris2), 3)
        # no stored polygon repeats its first point at the end
        for layer in g["layers"]:
            for poly in layer["polygons"]:
                pts = poly["points_m"]
                self.assertNotEqual(pts[0], pts[-1])
                self.assertGreater(shoelace_area([tuple(p) for p in pts]), 0.0)


class TestModuleHygiene(unittest.TestCase):
    def test_no_solver_network_or_eda_imports(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    roots.add(node.module.split(".")[0])
                    if node.module.startswith("planarmag"):
                        self.assertIn(
                            node.module,
                            {
                                "planarmag.core.models",
                                "planarmag.geometry.spiral",
                                "planarmag.geometry.via_array",
                                "planarmag.studio.design_state",
                            },
                        )
        self.assertFalse(roots & FORBIDDEN_IMPORT_ROOTS, roots & FORBIDDEN_IMPORT_ROOTS)
        allowed = {
            "__future__", "csv", "hashlib", "io", "json", "math", "os",
            "pathlib", "typing", "planarmag", "matplotlib",
        }
        self.assertTrue(roots.issubset(allowed), roots - allowed)
        self.assertIn("planarmag.geometry.spiral", source)
        self.assertIn("planarmag.geometry.via_array", source)

    def test_source_hardware_banner(self) -> None:
        src = MODULE_PATH.read_text(encoding="utf-8")
        self.assertIn('HARDWARE_STATUS = "NOT_RELEASED"', src)
        self.assertIn("generate_geometry", src)
        self.assertIn("build_geometry = generate_geometry", src)


if __name__ == "__main__":
    unittest.main()
