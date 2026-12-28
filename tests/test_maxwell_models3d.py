"""Offline unit tests for Maxwell 3D geometry/config primitives (NO AEDT/PyAEDT use).

These tests exercise pure-Python configuration models and config-only PyAEDT geometry
plans.  No Ansys process is started, no PyAEDT module is imported by the module under
test and no solver result is produced.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from planarmag.analytical.conductor import (
    foil_dc_resistance,
    skin_depth,
    via_barrel_area,
    via_dc_resistance,
)
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.solvers.maxwell import models3d
from planarmag.solvers.maxwell.models3d import (
    PLAN_SCHEMA_VERSION,
    CopperSlab3D,
    MeshSettings3D,
    ParallelFoilStack3D,
    ViaArray3D,
    pyaedt_geometry_plan,
)

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "solvers" / "maxwell" / "models3d.py"


class VecAssertMixin:
    def assertVecAlmost(self, actual, expected, places: int = 12):  # noqa: N802 - unittest style
        self.assertEqual(len(actual), len(expected), f"{actual!r} vs {expected!r}")
        for index, (a, e) in enumerate(zip(actual, expected)):
            self.assertAlmostEqual(a, e, places=places, msg=f"index {index}: {actual!r} vs {expected!r}")


class TestMeshSettings3D(unittest.TestCase):
    def test_defaults_and_json_serializable(self):
        mesh = MeshSettings3D()
        self.assertEqual(mesh.max_element_length_m, 1.0e-3)
        self.assertIsNone(mesh.min_element_length_m)
        self.assertEqual(mesh.skin_depth_elements, 2)
        self.assertAlmostEqual(mesh.max_element_length_mm, 1.0)
        data = mesh.to_dict()
        self.assertEqual(data["model_type"], "MeshSettings3D")
        self.assertEqual(data["schema_version"], models3d.SCHEMA_VERSION)
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertIn("configuration intent only", data["note"])

    def test_custom_mesh_and_unit_conversion(self):
        mesh = MeshSettings3D(max_element_length_m=0.5e-3, min_element_length_m=5.0e-6, skin_depth_elements=3)
        self.assertAlmostEqual(mesh.max_element_length_mm, 0.5)
        self.assertAlmostEqual(mesh.min_element_length_mm, 0.005)
        self.assertEqual(mesh.skin_depth_elements, 3)

    def test_validation_rejects_bad_values(self):
        bad_cases = [
            {"max_element_length_m": 0.0},
            {"max_element_length_m": -1.0e-3},
            {"max_element_length_m": float("nan")},
            {"max_element_length_m": float("inf")},
            {"max_element_length_m": True},
            {"max_element_length_m": "1mm"},
            {"min_element_length_m": 0.0},
            {"min_element_length_m": -1.0e-6},
            {"min_element_length_m": float("nan")},
            {"min_element_length_m": 2.0e-3, "max_element_length_m": 1.0e-3},
            {"skin_depth_elements": 0},
            {"skin_depth_elements": -1},
            {"skin_depth_elements": 2.5},
            {"skin_depth_elements": True},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    MeshSettings3D(**kwargs)


class TestCopperSlab3D(VecAssertMixin, unittest.TestCase):
    def test_defaults_are_valid_and_serializable(self):
        cfg = CopperSlab3D()
        self.assertEqual(cfg.name, "copper_slab")
        self.assertEqual(cfg.current_direction, "+x")
        self.assertEqual(cfg.current_sign, 1)
        self.assertEqual(cfg.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertAlmostEqual(cfg.conductivity_s_per_m * cfg.rho_ohm_m, 1.0, places=15)
        data = cfg.to_dict()
        self.assertEqual(data["model_type"], "CopperSlab3D")
        self.assertEqual(data["schema_version"], models3d.SCHEMA_VERSION)
        self.assertFalse(data["is_solver_result"])
        self.assertEqual(data["hardware_release_status"], "NOT_RELEASED")
        self.assertIn("config_only", data["geometry_scope"])
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_hand_calculated_dc_resistance_and_volume_with_conductivity(self):
        # L = 0.1 m, w = 0.01 m, t = 1e-4 m, sigma = 5.8e7 S/m
        # R_dc = L / (sigma * w * t) = 0.1 / (5.8e7 * 1e-6) = 0.1 / 58 = 1/580 ohm
        cfg = CopperSlab3D(
            name="coupon",
            length_m=0.1,
            width_m=0.01,
            thickness_m=1.0e-4,
            conductivity_s_per_m=5.8e7,
            frequency_hz=50.0e3,
            current_rms_a=2.0,
        )
        self.assertAlmostEqual(cfg.cross_section_area_m2, 1.0e-6, places=18)
        self.assertAlmostEqual(cfg.volume_m3, 1.0e-7, places=18)
        self.assertAlmostEqual(cfg.volume_mm3, 100.0, places=9)
        self.assertAlmostEqual(cfg.dc_resistance_ohm, 1.0 / 580.0, places=15)
        self.assertAlmostEqual(cfg.dc_resistance_ohm, 0.1 / (5.8e7 * 0.01 * 1.0e-4), places=15)
        self.assertAlmostEqual(cfg.dc_resistance_mohm, 1000.0 / 580.0, places=12)
        self.assertAlmostEqual(cfg.rho_ohm_m, 1.0 / 5.8e7, places=18)
        self.assertAlmostEqual(cfg.dc_reference_voltage_v, 2.0 / 580.0, places=15)
        self.assertAlmostEqual(cfg.dc_reference_loss_w, 4.0 / 580.0, places=15)
        self.assertAlmostEqual(cfg.current_density_magnitude_a_per_m2, 2.0e6, places=3)
        self.assertAlmostEqual(cfg.skin_depth_m, skin_depth(50.0e3, 1.0 / 5.8e7), places=15)
        self.assertAlmostEqual(cfg.thickness_over_skin_depth, 1.0e-4 / cfg.skin_depth_m, places=12)
        dims = cfg.to_dict()["dimensions"]
        self.assertAlmostEqual(dims["length_mm"], 100.0)
        self.assertAlmostEqual(dims["width_mm"], 10.0)
        self.assertAlmostEqual(dims["thickness_mm"], 0.1)
        dc = cfg.to_dict()["derived"]
        self.assertAlmostEqual(dc["dc_resistance_ohm"], 1.0 / 580.0, places=15)
        self.assertIn("not AC/eddy-current loss", cfg.to_dict()["limitations"][2])

    def test_rho_input_matches_analytical_foil_reference(self):
        length, width, thickness = 10.0e-3, 3.0e-3, 35.0e-6
        rho = 1.724e-8
        cfg = CopperSlab3D(
            length_m=length,
            width_m=width,
            thickness_m=thickness,
            rho_ohm_m=rho,
            frequency_hz=100.0e3,
            current_rms_a=1.0,
        )
        expected = rho * length / (width * thickness)
        self.assertAlmostEqual(cfg.dc_resistance_ohm, expected, places=15)
        self.assertAlmostEqual(cfg.dc_resistance_ohm, foil_dc_resistance(length, width, thickness, rho), places=15)
        self.assertAlmostEqual(cfg.conductivity_s_per_m, 1.0 / rho, places=6)
        self.assertAlmostEqual(
            cfg.dc_resistance_ohm,
            length / (cfg.conductivity_s_per_m * width * thickness),
            places=15,
        )

    def test_conductivity_and_rho_may_both_be_given_only_if_consistent(self):
        cfg = CopperSlab3D(conductivity_s_per_m=5.8e7, rho_ohm_m=1.0 / 5.8e7)
        self.assertAlmostEqual(cfg.conductivity_s_per_m, 5.8e7, places=3)
        with self.assertRaises(ValueError) as ctx:
            CopperSlab3D(conductivity_s_per_m=5.8e7, rho_ohm_m=2.0e-8)
        self.assertIn("inconsistent", str(ctx.exception))

    def test_geometry_corners_bounding_box_and_units(self):
        cfg = CopperSlab3D(
            name="slab",
            length_m=10.0e-3,
            width_m=3.0e-3,
            thickness_m=35.0e-6,
            origin_m=(1.0e-3, 2.0e-3, 3.0e-3),
        )
        corners_m = cfg.corners_m()
        corners_mm = cfg.corners_mm()
        self.assertEqual(len(corners_m), 8)
        self.assertEqual(len(corners_mm), 8)
        self.assertVecAlmost(corners_m[0], [0.001, 0.002, 0.003])
        self.assertVecAlmost(corners_m[1], [0.011, 0.002, 0.003])
        self.assertVecAlmost(corners_m[2], [0.001, 0.005, 0.003])
        self.assertVecAlmost(corners_m[4], [0.001, 0.002, 0.003035])
        self.assertVecAlmost(corners_m[7], [0.011, 0.005, 0.003035])
        self.assertVecAlmost(corners_mm[7], [11.0, 5.0, 3.035])
        for corner_m, corner_mm in zip(corners_m, corners_mm):
            self.assertVecAlmost(corner_mm, [c * 1.0e3 for c in corner_m])
        box_m = cfg.bounding_box_m()
        box_mm = cfg.bounding_box_mm()
        self.assertVecAlmost(box_m["min_m"], [0.001, 0.002, 0.003])
        self.assertVecAlmost(box_m["max_m"], [0.011, 0.005, 0.003035])
        self.assertVecAlmost(box_m["size_m"], [0.01, 0.003, 35.0e-6])
        self.assertVecAlmost(box_mm["min_mm"], [1.0, 2.0, 3.0])
        self.assertVecAlmost(box_mm["max_mm"], [11.0, 5.0, 3.035])
        self.assertVecAlmost(box_mm["size_mm"], [10.0, 3.0, 0.035])
        data = cfg.to_dict()
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(data["geometry"]["corners_mm"], corners_mm)
        self.assertEqual(data["geometry"]["bounding_box_mm"], box_mm)

    def test_current_direction_and_terminal_face_descriptors(self):
        cfg = CopperSlab3D(
            name="slab", length_m=10.0e-3, width_m=3.0e-3, thickness_m=35.0e-6, origin_m=(1.0e-3, 0.0, 0.0)
        )
        self.assertEqual(cfg.current_direction_vector, (1.0, 0.0, 0.0))
        faces = cfg.terminal_faces()
        self.assertEqual([f["terminal"] for f in faces], ["terminal_in", "terminal_out"])
        in_face, out_face = faces
        self.assertEqual(in_face["role"], "current_in")
        self.assertEqual(in_face["plane"], "x_min")
        self.assertAlmostEqual(in_face["coordinate_m"], 1.0e-3)
        self.assertAlmostEqual(in_face["coordinate_mm"], 1.0)
        self.assertEqual(in_face["normal_outward"], [-1, 0, 0])
        self.assertEqual(out_face["plane"], "x_max")
        self.assertAlmostEqual(out_face["coordinate_m"], 11.0e-3)
        self.assertEqual(out_face["normal_outward"], [1, 0, 0])
        for face in faces:
            self.assertEqual(face["object_name"], "slab")
            self.assertEqual(face["selector"], f"slab:{face['plane']}")
            self.assertFalse(face["face_id_resolved"])
            self.assertAlmostEqual(face["expected_area_m2"], 3.0e-3 * 35.0e-6, places=15)
            self.assertIn("Resolve the actual AEDT face id", face["selection_note"])

        reverse = CopperSlab3D(
            name="slab",
            length_m=10.0e-3,
            width_m=3.0e-3,
            thickness_m=35.0e-6,
            origin_m=(1.0e-3, 0.0, 0.0),
            current_direction="-x",
        )
        self.assertEqual(reverse.current_sign, -1)
        self.assertEqual(reverse.current_direction_vector, (-1.0, 0.0, 0.0))
        in_face, out_face = reverse.terminal_faces()
        self.assertEqual(in_face["plane"], "x_max")
        self.assertAlmostEqual(in_face["coordinate_m"], 11.0e-3)
        self.assertEqual(in_face["normal_outward"], [1, 0, 0])
        self.assertEqual(out_face["plane"], "x_min")
        self.assertAlmostEqual(out_face["coordinate_m"], 1.0e-3)
        self.assertEqual(out_face["normal_outward"], [-1, 0, 0])
        self.assertEqual(reverse.to_dict()["operating_point"]["current_sign"], -1)
        self.assertEqual(reverse.to_dict()["operating_point"]["current_direction_vector"], [-1.0, 0.0, 0.0])

    def test_mesh_derived_ratios(self):
        mesh = MeshSettings3D(max_element_length_m=35.0e-6, min_element_length_m=5.0e-6, skin_depth_elements=2)
        cfg = CopperSlab3D(thickness_m=70.0e-6, mesh=mesh)
        derived = cfg.to_dict()["derived"]
        self.assertAlmostEqual(derived["thickness_over_mesh_max_element_length"], 2.0)
        self.assertAlmostEqual(
            derived["skin_depth_over_mesh_max_element_length"], cfg.skin_depth_m / 35.0e-6, places=12
        )
        self.assertEqual(cfg.to_dict()["mesh"]["skin_depth_elements"], 2)

    def test_validation_rejects_bad_parameters(self):
        bad_cases = [
            {"length_m": 0.0},
            {"length_m": -1.0e-3},
            {"length_m": float("nan")},
            {"length_m": float("inf")},
            {"length_m": True},
            {"length_m": "10mm"},
            {"width_m": 0.0},
            {"width_m": -1.0e-3},
            {"width_m": float("nan")},
            {"thickness_m": 0.0},
            {"thickness_m": -35.0e-6},
            {"thickness_m": float("inf")},
            {"conductivity_s_per_m": 0.0},
            {"conductivity_s_per_m": -5.8e7},
            {"conductivity_s_per_m": float("nan")},
            {"rho_ohm_m": 0.0},
            {"rho_ohm_m": -1.724e-8},
            {"rho_ohm_m": float("nan")},
            {"conductivity_s_per_m": 5.8e7, "rho_ohm_m": 1.0e-7},
            {"frequency_hz": 0.0},
            {"frequency_hz": -100.0e3},
            {"frequency_hz": float("nan")},
            {"frequency_hz": "100kHz"},
            {"current_rms_a": 0.0},
            {"current_rms_a": -1.0},
            {"current_rms_a": float("nan")},
            {"current_rms_a": True},
            {"origin_m": (0.0, 0.0)},
            {"origin_m": (0.0, 0.0, float("nan"))},
            {"origin_m": (0.0, 0.0, 0.0, 0.0)},
            {"origin_m": "000"},
            {"current_direction": "+y"},
            {"current_direction": "x"},
            {"current_direction": 1},
            {"mesh": "fine"},
            {"mesh": None},
            {"name": ""},
            {"name": "   "},
            {"name": "Region"},
            {"name": 123},
            {"material_name": ""},
            {"material_name": "Region"},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    CopperSlab3D(**kwargs)


class TestParallelFoilStack3D(VecAssertMixin, unittest.TestCase):
    def test_defaults_two_layer_opposite(self):
        stack = ParallelFoilStack3D()
        self.assertEqual(stack.n_layers, 2)
        self.assertEqual(stack.layer_ids, ("foil_stack_L1", "foil_stack_L2"))
        self.assertEqual(stack.current_pattern, "opposite")
        self.assertEqual(stack.current_signs, (1, -1))
        self.assertEqual(stack.signed_currents_rms_a, (1.0, -1.0))
        self.assertTrue(stack.magnetic_window_closed)
        self.assertAlmostEqual(stack.net_sheet_current_a_per_m, 0.0, places=12)
        self.assertEqual(stack.thicknesses_m, (70.0e-6, 70.0e-6))
        self.assertEqual(stack.insulation_thickness_m, 70.0e-6)
        self.assertAlmostEqual(stack.stack_height_m, 2.0 * 70.0e-6 + 70.0e-6, places=15)
        self.assertAlmostEqual(stack.stack_height_mm, 0.21, places=12)
        layers = stack.box_layers()
        self.assertEqual(len(layers), 2)
        self.assertEqual(len(stack.corners_m()), 2)
        self.assertEqual(len(stack.corners_mm()), 2)
        for record in layers:
            self.assertEqual(len(record["corners_m"]), 8)
            self.assertEqual(len(record["corners_mm"]), 8)
        # Layer 2 bottom sits above layer 1 top by the insulation thickness.
        record1, record2 = layers
        self.assertAlmostEqual(record1["z_bottom_m"], 0.0)
        self.assertAlmostEqual(record1["z_top_m"], 70.0e-6)
        self.assertAlmostEqual(record2["z_bottom_m"], 140.0e-6)
        self.assertAlmostEqual(record2["z_top_m"], 210.0e-6)
        self.assertAlmostEqual(record2["z_bottom_m"] - record1["z_top_m"], 70.0e-6)
        self.assertAlmostEqual(record1["gap_to_next_m"], 70.0e-6)
        self.assertIsNone(record2["gap_to_next_m"])
        self.assertFalse(record1["current_sign"] == record2["current_sign"])
        check = stack.non_overlap_check()
        self.assertTrue(check["ok"])
        self.assertEqual(check["checked_pairs"], 1)
        self.assertEqual(check["overlaps"], [])
        self.assertAlmostEqual(check["minimum_adjacent_gap_m"], 70.0e-6)
        data = stack.to_dict()
        self.assertEqual(data["model_type"], "ParallelFoilStack3D")
        self.assertFalse(data["includes_termination"])
        self.assertFalse(data["includes_3d_edge_correction"])
        self.assertFalse(data["is_solver_result"])
        self.assertEqual(data["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_four_layer_per_layer_dimensions_corners_and_units(self):
        thicknesses = [35.0e-6, 70.0e-6, 70.0e-6, 35.0e-6]
        widths = [3.0e-3, 3.2e-3, 3.2e-3, 3.0e-3]
        lengths = [10.0e-3, 12.0e-3, 12.0e-3, 10.0e-3]
        gap = 100.0e-6
        stack = ParallelFoilStack3D(
            name="stack4",
            n_layers=4,
            thickness_m=thicknesses,
            width_m=widths,
            length_m=lengths,
            insulation_thickness_m=gap,
            current_pattern="opposite",
            current_rms_a=1.0,
            frequencies_hz=(100.0e3, 200.0e3, 400.0e3),
            origin_m=(1.0e-3, 2.0e-3, 1.0e-3),
        )
        self.assertEqual(stack.n_layers, 4)
        self.assertEqual(stack.layer_ids, ("stack4_L1", "stack4_L2", "stack4_L3", "stack4_L4"))
        self.assertEqual(stack.thicknesses_m, tuple(thicknesses))
        self.assertEqual(stack.widths_m, tuple(widths))
        self.assertEqual(stack.lengths_m, tuple(lengths))
        self.assertEqual(stack.current_signs, (1, -1, 1, -1))
        self.assertTrue(stack.magnetic_window_closed)

        layers = stack.box_layers()
        corners_m = stack.corners_m()
        corners_mm = stack.corners_mm()
        self.assertEqual(len(layers), 4)
        self.assertEqual(len(layers), stack.n_layers)
        self.assertEqual(len(corners_m), stack.n_layers)
        self.assertEqual(len(corners_mm), stack.n_layers)

        expected_z = [
            (0.001000, 0.001035),
            (0.001135, 0.001205),
            (0.001305, 0.001375),
            (0.001475, 0.001510),
        ]
        for index, record in enumerate(layers):
            z_bottom, z_top = expected_z[index]
            self.assertEqual(record["layer_index"], index + 1)
            self.assertEqual(record["layer_id"], stack.layer_ids[index])
            self.assertEqual(record["name"], stack.layer_ids[index])
            self.assertAlmostEqual(record["z_bottom_m"], z_bottom, places=12)
            self.assertAlmostEqual(record["z_top_m"], z_top, places=12)
            self.assertAlmostEqual(record["thickness_m"], thicknesses[index], places=15)
            self.assertAlmostEqual(record["width_m"], widths[index], places=15)
            self.assertAlmostEqual(record["length_m"], lengths[index], places=15)

            origin_m = [1.0e-3, 2.0e-3, z_bottom]
            sizes_m = [lengths[index], widths[index], thicknesses[index]]
            self.assertVecAlmost(record["origin_m"], origin_m)
            self.assertVecAlmost(record["origin_mm"], [1.0, 2.0, z_bottom * 1.0e3])
            self.assertVecAlmost(record["sizes_m"], sizes_m)
            self.assertVecAlmost(record["sizes_mm"], [lengths[index] * 1e3, widths[index] * 1e3, thicknesses[index] * 1e3])
            self.assertVecAlmost(record["max_m"], [origin_m[0] + sizes_m[0], origin_m[1] + sizes_m[1], z_top])
            self.assertVecAlmost(record["max_mm"], [c * 1.0e3 for c in record["max_m"]])

            self.assertEqual(len(record["corners_m"]), 8)
            self.assertEqual(len(record["corners_mm"]), 8)
            self.assertEqual(corners_m[index], record["corners_m"])
            self.assertEqual(corners_mm[index], record["corners_mm"])
            self.assertVecAlmost(record["corners_mm"][0], [1.0, 2.0, z_bottom * 1.0e3])
            self.assertVecAlmost(record["corners_mm"][7], [1.0 + lengths[index] * 1e3, 2.0 + widths[index] * 1e3, z_top * 1e3])
            for corner_m, corner_mm in zip(record["corners_m"], record["corners_mm"]):
                self.assertVecAlmost(corner_mm, [component * 1.0e3 for component in corner_m])
            # x/y extents of all corners stay within the layer box.
            xs = [corner[0] for corner in record["corners_m"]]
            ys = [corner[1] for corner in record["corners_m"]]
            zs = [corner[2] for corner in record["corners_m"]]
            self.assertAlmostEqual(min(xs), 1.0e-3, places=15)
            self.assertAlmostEqual(max(xs), 1.0e-3 + lengths[index], places=15)
            self.assertAlmostEqual(min(ys), 2.0e-3, places=15)
            self.assertAlmostEqual(max(ys), 2.0e-3 + widths[index], places=15)
            self.assertAlmostEqual(min(zs), z_bottom, places=12)
            self.assertAlmostEqual(max(zs), z_top, places=12)
            self.assertEqual(record["current_sign"], 1 if index % 2 == 0 else -1)
            self.assertEqual(record["current_rms_signed_a"], record["current_sign"] * 1.0)
            self.assertAlmostEqual(
                record["dc_resistance_ohm"],
                foil_dc_resistance(lengths[index], widths[index], thicknesses[index], COPPER_RHO_20_OHM_M),
                places=15,
            )
            if index < 3:
                self.assertAlmostEqual(record["gap_to_next_m"], gap, places=15)
            else:
                self.assertIsNone(record["gap_to_next_m"])

        check = stack.non_overlap_check()
        self.assertTrue(check["ok"])
        self.assertEqual(check["checked_pairs"], 6)
        self.assertEqual(check["overlaps"], [])
        self.assertEqual(len(check["adjacent_gaps_m"]), 3)
        for adjacent_gap in check["adjacent_gaps_m"]:
            self.assertAlmostEqual(adjacent_gap, gap, places=12)
        self.assertAlmostEqual(stack.stack_height_m, sum(thicknesses) + 3 * gap, places=15)
        self.assertAlmostEqual(stack.stack_height_mm, 0.51, places=12)

        box = stack.bounding_box_m()
        self.assertVecAlmost(box["min_m"], [1.0e-3, 2.0e-3, 1.0e-3])
        self.assertVecAlmost(box["max_m"], [13.0e-3, 5.2e-3, 1.51e-3])
        self.assertVecAlmost(box["size_m"], [12.0e-3, 3.2e-3, 0.51e-3])
        self.assertVecAlmost(stack.bounding_box_mm()["max_mm"], [13.0, 5.2, 1.51])

        data = stack.to_dict()
        self.assertEqual(data["n_layers"], 4)
        self.assertEqual(len(data["layers"]), 4)
        self.assertEqual(data["layers"][1]["corners_mm"], corners_mm[1])
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_same_direction_pattern(self):
        stack = ParallelFoilStack3D(n_layers=4, current_pattern="same", current_rms_a=2.0)
        self.assertEqual(stack.current_signs, (1, 1, 1, 1))
        self.assertEqual(stack.signed_currents_rms_a, (2.0, 2.0, 2.0, 2.0))
        self.assertFalse(stack.magnetic_window_closed)
        expected_net = 4 * 2.0 / 3.0e-3
        self.assertAlmostEqual(stack.net_sheet_current_a_per_m, expected_net, places=9)
        data = stack.to_dict()
        self.assertEqual(data["electrical"]["current_pattern"], "same")
        self.assertFalse(data["electrical"]["magnetic_window_closed"])
        self.assertFalse(data["reference_interface"]["magnetic_window_closed"])
        self.assertEqual(data["layers"][0]["gap_to_next_m"], 70.0e-6)

    def test_scalar_dimensions_broadcast_and_sequences_preserved(self):
        scalar = ParallelFoilStack3D(n_layers=2, thickness_m=50.0e-6, width_m=2.0e-3, length_m=8.0e-3, current_rms_a=3.0)
        self.assertEqual(scalar.thicknesses_m, (50.0e-6, 50.0e-6))
        self.assertEqual(scalar.widths_m, (2.0e-3, 2.0e-3))
        self.assertEqual(scalar.lengths_m, (8.0e-3, 8.0e-3))
        self.assertEqual(scalar.currents_rms_a, (3.0, 3.0))
        self.assertEqual(scalar.signed_currents_rms_a, (3.0, -3.0))
        per_layer = ParallelFoilStack3D(
            n_layers=2,
            thickness_m=[35.0e-6, 70.0e-6],
            width_m=[2.0e-3, 4.0e-3],
            length_m=(8.0e-3, 9.0e-3),
            current_rms_a=[1.0, 2.0],
        )
        self.assertEqual(per_layer.thicknesses_m, (35.0e-6, 70.0e-6))
        self.assertEqual(per_layer.widths_m, (2.0e-3, 4.0e-3))
        self.assertEqual(per_layer.lengths_m, (8.0e-3, 9.0e-3))
        self.assertEqual(per_layer.currents_rms_a, (1.0, 2.0))
        self.assertEqual(per_layer.signed_currents_rms_a, (1.0, -2.0))
        # Different widths can still close the 1-D window when the sheet currents balance:
        # +1 A / 2 mm - 2 A / 4 mm = 0.  With equal magnitudes the same widths do not close.
        self.assertAlmostEqual(per_layer.net_sheet_current_a_per_m, 1.0 / 2.0e-3 - 2.0 / 4.0e-3, places=9)
        self.assertTrue(per_layer.magnetic_window_closed)
        other = ParallelFoilStack3D(n_layers=2, width_m=[2.0e-3, 4.0e-3], current_rms_a=1.0)
        self.assertFalse(other.magnetic_window_closed)
        self.assertAlmostEqual(other.net_sheet_current_a_per_m, 1.0 / 2.0e-3 - 1.0 / 4.0e-3, places=9)

    def test_frequency_list_and_skin_depths(self):
        stack = ParallelFoilStack3D(frequencies_hz=(100.0e3, 250.0e3, 1.0e6))
        self.assertEqual(stack.frequencies_hz, (100.0e3, 250.0e3, 1.0e6))
        self.assertEqual(stack.frequencies_khz, [100.0, 250.0, 1000.0])
        depths = stack.skin_depths_m()
        self.assertEqual(len(depths), 3)
        for depth, frequency in zip(depths, stack.frequencies_hz):
            self.assertAlmostEqual(depth, skin_depth(frequency, COPPER_RHO_20_OHM_M), places=15)
        # Higher frequency -> smaller skin depth.
        self.assertGreater(depths[0], depths[1])
        self.assertGreater(depths[1], depths[2])
        self.assertEqual(len(stack.to_dict()["electrical"]["skin_depths_mm"]), 3)

    def test_dowell_reference_interface(self):
        from planarmag.solvers.dowell.engine import FoilLayer, foil_layer_sequence_loss

        stack = ParallelFoilStack3D(
            n_layers=2,
            thickness_m=70.0e-6,
            width_m=3.0e-3,
            length_m=10.0e-3,
            insulation_thickness_m=70.0e-6,
            current_pattern="opposite",
            current_rms_a=1.0,
            frequencies_hz=(100.0e3,),
        )
        reference = stack.reference_stack()
        self.assertEqual(reference["units"], "SI")
        self.assertEqual(reference["stack_order"], "bottom_to_top_z_ascending")
        self.assertEqual(reference["layer_ids"], ["foil_stack_L1", "foil_stack_L2"])
        self.assertFalse(reference["includes_termination"])
        self.assertFalse(reference["includes_3d_edge_correction"])
        self.assertTrue(reference["magnetic_window_closed"])
        rows = stack.to_dowell_foil_layers()
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(set(row), {"layer_id", "thickness_m", "width_m", "current_rms_a"})
        self.assertEqual([row["layer_id"] for row in rows], ["foil_stack_L1", "foil_stack_L2"])
        self.assertEqual([row["current_rms_a"] for row in rows], [1.0, -1.0])
        self.assertEqual([row["thickness_m"] for row in rows], [70.0e-6, 70.0e-6])
        self.assertEqual([row["width_m"] for row in rows], [3.0e-3, 3.0e-3])

        # The analytical 1-D reference accepts the opposite stack as a closed window.
        foil_layers = [FoilLayer(**row) for row in rows]
        result = foil_layer_sequence_loss(foil_layers, 100.0e3, rho_ohm_m=stack.rho_ohm_m)
        self.assertEqual([entry["layer_id"] for entry in result["layers"]], ["foil_stack_L1", "foil_stack_L2"])
        self.assertGreater(result["f_r_total"], 1.0)
        self.assertAlmostEqual(result["rho_ohm_m"], stack.rho_ohm_m, places=15)

        # A same-direction stack without a return layer does not close the window and is rejected.
        same = ParallelFoilStack3D(
            n_layers=2,
            thickness_m=70.0e-6,
            width_m=3.0e-3,
            length_m=10.0e-3,
            current_pattern="same",
            current_rms_a=1.0,
            frequencies_hz=(100.0e3,),
        )
        self.assertFalse(same.magnetic_window_closed)
        same_layers = [FoilLayer(**row) for row in same.to_dowell_foil_layers()]
        with self.assertRaises(ValueError) as ctx:
            foil_layer_sequence_loss(same_layers, 100.0e3, rho_ohm_m=same.rho_ohm_m)
        self.assertIn("close the magnetic window", str(ctx.exception))

    def test_terminal_faces_follow_layer_current_sign(self):
        stack = ParallelFoilStack3D(
            name="st",
            n_layers=4,
            current_pattern="opposite",
            length_m=10.0e-3,
            width_m=3.0e-3,
            thickness_m=70.0e-6,
            origin_m=(1.0e-3, 0.0, 0.0),
        )
        faces = stack.terminal_faces()
        self.assertEqual(len(faces), 8)
        for layer_index in range(1, 5):
            layer_faces = [face for face in faces if face["layer_index"] == layer_index]
            self.assertEqual([face["terminal"] for face in layer_faces], ["terminal_in", "terminal_out"])
            sign = stack.current_signs[layer_index - 1]
            in_face, out_face = layer_faces
            self.assertFalse(in_face["face_id_resolved"])
            self.assertEqual(in_face["layer_id"], f"st_L{layer_index}")
            if sign > 0:
                self.assertEqual(in_face["plane"], "x_min")
                self.assertAlmostEqual(in_face["coordinate_m"], 1.0e-3)
                self.assertEqual(out_face["plane"], "x_max")
                self.assertAlmostEqual(out_face["coordinate_m"], 11.0e-3)
            else:
                self.assertEqual(in_face["plane"], "x_max")
                self.assertAlmostEqual(in_face["coordinate_m"], 11.0e-3)
                self.assertEqual(out_face["plane"], "x_min")
                self.assertAlmostEqual(out_face["coordinate_m"], 1.0e-3)
            self.assertAlmostEqual(in_face["expected_area_m2"], 3.0e-3 * 70.0e-6, places=15)

    def test_validation_rejects_bad_parameters(self):
        bad_cases = [
            {"n_layers": 0},
            {"n_layers": 1},
            {"n_layers": 3},
            {"n_layers": 5},
            {"n_layers": 2.0},
            {"n_layers": True},
            {"n_layers": "2"},
            {"thickness_m": 0.0},
            {"thickness_m": -70.0e-6},
            {"thickness_m": float("nan")},
            {"thickness_m": float("inf")},
            {"thickness_m": True},
            {"thickness_m": None},
            {"thickness_m": "70um"},
            {"thickness_m": [70.0e-6]},
            {"thickness_m": [70.0e-6, 70.0e-6, 70.0e-6]},
            {"thickness_m": [70.0e-6, 0.0]},
            {"thickness_m": [70.0e-6, float("nan")]},
            {"width_m": 0.0},
            {"width_m": -3.0e-3},
            {"width_m": float("nan")},
            {"width_m": [3.0e-3]},
            {"width_m": [3.0e-3, 0.0]},
            {"length_m": 0.0},
            {"length_m": -10.0e-3},
            {"length_m": float("inf")},
            {"length_m": [10.0e-3, 10.0e-3, 10.0e-3]},
            {"insulation_thickness_m": 0.0},
            {"insulation_thickness_m": -1.0e-6},
            {"insulation_thickness_m": float("nan")},
            {"insulation_thickness_m": float("inf")},
            {"current_pattern": "alternating"},
            {"current_pattern": 1},
            {"current_pattern": ""},
            {"current_pattern": None},
            {"current_rms_a": 0.0},
            {"current_rms_a": -1.0},
            {"current_rms_a": float("nan")},
            {"current_rms_a": True},
            {"current_rms_a": [1.0]},
            {"current_rms_a": [1.0, 0.0]},
            {"frequencies_hz": ()},
            {"frequencies_hz": []},
            {"frequencies_hz": (0.0,)},
            {"frequencies_hz": (-1.0e3,)},
            {"frequencies_hz": (float("nan"),)},
            {"frequencies_hz": (float("inf"),)},
            {"frequencies_hz": (True,)},
            {"frequencies_hz": "100kHz"},
            {"frequencies_hz": None},
            {"origin_m": (0.0, 0.0)},
            {"origin_m": (0.0, 0.0, float("nan"))},
            {"name": ""},
            {"name": "   "},
            {"name": "Region"},
            {"material_name": ""},
            {"material_name": "Region"},
            {"conductivity_s_per_m": 0.0},
            {"rho_ohm_m": -1.0},
            {"conductivity_s_per_m": 5.8e7, "rho_ohm_m": 1.0e-7},
            {"mesh": "fine"},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    ParallelFoilStack3D(**kwargs)

    def test_error_messages_name_the_failure(self):
        with self.assertRaises(ValueError) as ctx:
            ParallelFoilStack3D(n_layers=3)
        self.assertIn("2 or 4", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            ParallelFoilStack3D(insulation_thickness_m=0.0)
        self.assertIn("insulation_thickness_m", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            ParallelFoilStack3D(frequencies_hz=[])
        self.assertIn("must not be empty", str(ctx.exception))


class TestViaArray3D(VecAssertMixin, unittest.TestCase):
    def test_draft_defaults_flags_and_derived_quantities(self):
        cfg = ViaArray3D()
        self.assertEqual(cfg.n_vias, 2)
        self.assertEqual(cfg.barrel_inner_diameter_m, 0.3e-3)
        self.assertAlmostEqual(cfg.barrel_outer_diameter_m, 0.3e-3 + 2 * 35.0e-6, places=15)
        self.assertAlmostEqual(cfg.barrel_outer_diameter_mm, 0.37, places=12)
        self.assertAlmostEqual(cfg.pad_diameter_m, cfg.barrel_outer_diameter_m, places=15)
        self.assertAlmostEqual(cfg.pad_radius_m, cfg.barrel_outer_radius_m, places=15)
        self.assertAlmostEqual(cfg.barrel_copper_area_m2, via_barrel_area(0.3e-3, 35.0e-6), places=18)
        self.assertAlmostEqual(
            cfg.dc_barrel_resistance_ohm,
            via_dc_resistance(0.3e-3, 35.0e-6, 1.6e-3, COPPER_RHO_20_OHM_M),
            places=15,
        )
        data = cfg.to_dict()
        self.assertEqual(data["model_type"], "ViaArray3D")
        self.assertEqual(data["config_status"], "CONFIG_DRAFT_NOT_A_REAL_PCB")
        self.assertFalse(data["is_real_pcb"])
        self.assertFalse(data["drc_checked"])
        self.assertFalse(data["fabrication_ready"])
        self.assertFalse(data["is_solver_result"])
        self.assertEqual(data["hardware_release_status"], "NOT_RELEASED")
        self.assertIn("NOT_A_REAL_PCB", data["geometry_scope"])
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(len(data["vias"]), 2)

    def test_grid_positions_pads_and_units(self):
        cfg = ViaArray3D(
            name="via_grid",
            n_rows=2,
            n_cols=2,
            pitch_x_m=2.5e-3,
            pitch_y_m=3.0e-3,
            finished_diameter_m=0.3e-3,
            plating_thickness_m=35.0e-6,
            pad_diameter_m=0.6e-3,
            pad_thickness_m=35.0e-6,
            barrel_length_m=1.6e-3,
            origin_m=(1.0e-3, 2.0e-3, 0.5e-3),
        )
        self.assertEqual(cfg.n_vias, 4)
        self.assertAlmostEqual(cfg.pad_diameter_mm, 0.6, places=12)
        self.assertAlmostEqual(cfg.pad_radius_m, 0.3e-3, places=15)
        entries = cfg.via_entries()
        self.assertEqual(len(entries), 4)
        self.assertEqual([e["via_id"] for e in entries], ["via_grid_r1c1", "via_grid_r1c2", "via_grid_r2c1", "via_grid_r2c2"])
        expected_centers_m = [
            [0.001, 0.002],
            [0.0035, 0.002],
            [0.001, 0.005],
            [0.0035, 0.005],
        ]
        expected_centers_mm = [
            [1.0, 2.0],
            [3.5, 2.0],
            [1.0, 5.0],
            [3.5, 5.0],
        ]
        for entry, center_m, center_mm in zip(entries, expected_centers_m, expected_centers_mm):
            self.assertVecAlmost(entry["center_xy_m"], center_m)
            self.assertVecAlmost(entry["center_xy_mm"], center_mm)
            self.assertVecAlmost(entry["barrel_origin_m"], [center_m[0], center_m[1], 0.0005])
            self.assertAlmostEqual(entry["barrel_outer_radius_m"], 0.185e-3, places=15)
            self.assertAlmostEqual(entry["barrel_outer_radius_mm"], 0.185, places=12)
            self.assertAlmostEqual(entry["barrel_inner_radius_m"], 0.15e-3, places=15)
            self.assertAlmostEqual(entry["barrel_inner_radius_mm"], 0.15, places=12)
            self.assertAlmostEqual(entry["barrel_height_m"], 1.6e-3, places=15)
            self.assertAlmostEqual(entry["barrel_height_mm"], 1.6, places=12)
            self.assertAlmostEqual(entry["pad_radius_m"], 0.3e-3, places=15)
            self.assertAlmostEqual(entry["pad_radius_mm"], 0.3, places=12)
            self.assertAlmostEqual(entry["pad_thickness_m"], 35.0e-6, places=15)
            self.assertVecAlmost(entry["z_range_m"], [0.0005, 0.0021])
            self.assertVecAlmost(entry["z_range_mm"], [0.5, 2.1])
            self.assertVecAlmost(entry["bottom_pad_z_range_m"], [0.0005, 0.0005 + 35.0e-6])
            self.assertVecAlmost(entry["top_pad_z_range_m"], [0.0021 - 35.0e-6, 0.0021])
            self.assertVecAlmost(entry["bottom_pad_origin_mm"], [center_mm[0], center_mm[1], 0.5])
            self.assertAlmostEqual(entry["top_pad_origin_mm"][2], 2.1 - 0.035, places=12)
            # Top and bottom pad z-ranges do not overlap.
            self.assertLess(entry["bottom_pad_z_range_m"][1], entry["top_pad_z_range_m"][0])
            self.assertAlmostEqual(
                entry["barrel_copper_area_m2"], via_barrel_area(0.3e-3, 35.0e-6), places=18
            )
            self.assertAlmostEqual(
                entry["dc_barrel_resistance_ohm"],
                via_dc_resistance(0.3e-3, 35.0e-6, 1.6e-3, COPPER_RHO_20_OHM_M),
                places=15,
            )
        data = cfg.to_dict()
        self.assertEqual(data["array"]["n_vias"], 4)
        self.assertEqual(len(data["vias"]), 4)
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_tangent_pads_allowed_with_zero_clearance_and_single_row_ignores_x_pitch(self):
        tangent = ViaArray3D(n_cols=2, pad_diameter_m=0.6e-3, pitch_x_m=0.6e-3, min_pad_clearance_m=0.0)
        self.assertEqual(tangent.n_vias, 2)
        with self.assertRaises(ValueError):
            ViaArray3D(n_cols=2, pad_diameter_m=0.6e-3, pitch_x_m=0.6e-3, min_pad_clearance_m=0.1e-3)
        exact_clearance = ViaArray3D(n_cols=2, pad_diameter_m=0.6e-3, pitch_x_m=0.7e-3, min_pad_clearance_m=0.1e-3)
        self.assertEqual(exact_clearance.n_vias, 2)
        single = ViaArray3D(n_rows=1, n_cols=1, pitch_x_m=1.0e-6, pitch_y_m=1.0e-6, pad_diameter_m=0.6e-3)
        self.assertEqual(single.n_vias, 1)
        with self.assertRaises(ValueError):
            ViaArray3D(n_rows=1, n_cols=2, pad_diameter_m=0.6e-3, pitch_x_m=0.59e-3)
        with self.assertRaises(ValueError):
            ViaArray3D(n_rows=2, n_cols=1, pad_diameter_m=0.6e-3, pitch_y_m=0.59e-3)

    def test_validation_rejects_bad_parameters(self):
        bad_cases = [
            {"n_rows": 0},
            {"n_rows": -1},
            {"n_rows": True},
            {"n_rows": 1.5},
            {"n_cols": 0},
            {"n_cols": 2.0},
            {"pitch_x_m": 0.0},
            {"pitch_x_m": -1.0e-3},
            {"pitch_x_m": float("nan")},
            {"pitch_y_m": 0.0},
            {"pitch_y_m": -1.0e-3},
            {"pitch_y_m": float("inf")},
            {"finished_diameter_m": 0.0},
            {"finished_diameter_m": -0.3e-3},
            {"finished_diameter_m": float("nan")},
            {"plating_thickness_m": 0.0},
            {"plating_thickness_m": -35.0e-6},
            {"plating_thickness_m": float("nan")},
            {"pad_diameter_m": 0.0},
            {"pad_diameter_m": -0.6e-3},
            {"pad_diameter_m": float("nan")},
            # Default barrel outer diameter is 0.3 mm + 2*0.035 mm = 0.37 mm.
            {"pad_diameter_m": 0.36e-3},
            {"pad_thickness_m": 0.0},
            {"pad_thickness_m": -35.0e-6},
            {"pad_thickness_m": float("nan")},
            # Default barrel length is 1.6 mm: 2*0.8 mm == 1.6 mm -> pads touch/overlap.
            {"pad_thickness_m": 0.8e-3},
            {"pad_thickness_m": 0.9e-3},
            {"barrel_length_m": 0.0},
            {"barrel_length_m": -1.6e-3},
            {"barrel_length_m": float("nan")},
            {"min_pad_clearance_m": -1.0e-6},
            {"min_pad_clearance_m": float("nan")},
            {"origin_m": (0.0, 0.0)},
            {"origin_m": (0.0, 0.0, float("inf"))},
            {"origin_m": "000"},
            {"name": ""},
            {"name": "   "},
            {"name": "Region"},
            {"material_name": ""},
            {"material_name": "Region"},
            {"conductivity_s_per_m": 0.0},
            {"conductivity_s_per_m": float("nan")},
            {"rho_ohm_m": 0.0},
            {"rho_ohm_m": -1.0e-8},
            {"conductivity_s_per_m": 5.8e7, "rho_ohm_m": 1.0e-7},
            {"mesh": "fine"},
            # Insufficient spacing between adjacent pads.
            {"n_cols": 2, "pad_diameter_m": 0.6e-3, "pitch_x_m": 0.5e-3},
            {"n_rows": 2, "pad_diameter_m": 0.6e-3, "pitch_y_m": 0.5e-3},
            {"n_cols": 2, "pad_diameter_m": 0.6e-3, "pitch_x_m": 0.7e-3, "min_pad_clearance_m": 0.2e-3},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    ViaArray3D(**kwargs)


class TestPyaedtGeometryPlan(VecAssertMixin, unittest.TestCase):
    def _assert_all_ops_not_executed(self, plan):
        self.assertIs(plan["executed"], False)
        self.assertIs(plan["is_solver_result"], False)
        self.assertIs(plan["solve_executed"], False)
        self.assertIsNone(plan["solve_call"])
        self.assertEqual(plan["status"], "PLAN_ONLY_NOT_EXECUTED")
        self.assertEqual(plan["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(plan["schema_version"], PLAN_SCHEMA_VERSION)
        self.assertEqual(plan["plan_type"], "pyaedt_geometry_plan")
        operations = plan["operations"]
        self.assertTrue(operations)
        self.assertEqual([op["order"] for op in operations], list(range(1, len(operations) + 1)))
        for op in operations:
            self.assertIs(op["executed"], False)
        targets = [op["target"] for op in operations]
        for target in targets:
            self.assertNotIn("analyze", target)
        self.assertEqual(sum(plan["operation_counts"].values()), len(operations))
        # Must be JSON-serializable and round-trip identically.
        self.assertEqual(json.loads(json.dumps(plan)), plan)
        return targets

    def test_copper_slab_plan_is_config_only_with_mm_create_box(self):
        cfg = CopperSlab3D(
            name="slab1",
            length_m=10.0e-3,
            width_m=3.0e-3,
            thickness_m=35.0e-6,
            origin_m=(1.0e-3, 2.0e-3, 0.0),
            current_direction="-x",
        )
        plan = pyaedt_geometry_plan(
            cfg, project_name="proj_x", design_name="des_x", aedt_version="2026.1"
        )
        targets = self._assert_all_ops_not_executed(plan)
        self.assertEqual(
            targets,
            [
                "ansys.aedt.core.Maxwell3d",
                "m3d.modeler.model_units",
                "m3d.modeler.create_box",
                "m3d.modeler.create_region",
            ],
        )
        self.assertIs(plan["draft"], False)
        self.assertEqual(plan["model_type"], "CopperSlab3D")
        self.assertEqual(plan["model_name"], "slab1")
        self.assertEqual(plan["project_name"], "proj_x")
        self.assertEqual(plan["design_name"], "des_x")
        self.assertEqual(plan["aedt_version"], "2026.1")
        self.assertEqual(plan["solution_type"], "EddyCurrent")
        self.assertEqual(plan["model_units"], "mm")
        self.assertIs(plan["mesh_applied"], False)
        self.assertIs(plan["lifecycle_ops_included"], False)
        self.assertEqual(plan["operation_counts"]["m3d.modeler.create_box"], 1)

        construct, units_op, box_op, region_op = plan["operations"]
        construct_kwargs = construct["kwargs"]
        self.assertEqual(construct_kwargs["project"], "proj_x")
        self.assertEqual(construct_kwargs["design"], "des_x")
        self.assertEqual(construct_kwargs["solution_type"], "EddyCurrent")
        self.assertEqual(construct_kwargs["version"], "2026.1")
        for flag in ("non_graphical", "new_desktop", "close_on_exit"):
            self.assertIs(construct_kwargs[flag], True)
        self.assertIs(construct["api_signature_in_adapter_baseline"], True)
        self.assertEqual(units_op["op"], "set_attribute")
        self.assertEqual(units_op["value"], "mm")

        box_kwargs = box_op["kwargs"]
        self.assertVecAlmost(box_kwargs["origin"], [1.0, 2.0, 0.0])
        self.assertVecAlmost(box_kwargs["sizes"], [10.0, 3.0, 0.035])
        self.assertEqual(box_kwargs["name"], "slab1")
        self.assertEqual(box_kwargs["material"], "copper")
        self.assertEqual(box_op["length_unit"], "mm")
        self.assertVecAlmost(box_op["si_geometry"]["origin_m"], [0.001, 0.002, 0.0])
        self.assertVecAlmost(box_op["si_geometry"]["sizes_m"], [0.01, 0.003, 35.0e-6])
        self.assertIs(box_op["api_signature_in_adapter_baseline"], True)
        self.assertEqual(
            region_op["kwargs"], {"pad_value": 50.0, "pad_type": "Percentage Offset", "name": "Region"}
        )

        self.assertEqual(plan["materials"][0]["name"], "copper")
        self.assertEqual(plan["materials"][0]["conductivity_s_per_m"], cfg.conductivity_s_per_m)
        self.assertIs(plan["materials"][0]["created_or_updated_in_aedt"], False)
        self.assertEqual(plan["config"], cfg.to_dict())
        self.assertEqual(plan["mesh_settings"], cfg.mesh.to_dict())
        face_plan = plan["terminal_face_plan"]
        self.assertEqual(face_plan["status"], "descriptor_only_face_ids_unresolved")
        self.assertEqual(len(face_plan["faces"]), 2)
        self.assertEqual(face_plan["faces"], cfg.terminal_faces())
        self.assertEqual(plan["region"]["name"], "Region")
        self.assertIn("no solver result", plan["note"].lower())
        self.assertNotIn("m3d.analyze", targets)

    def test_slab_plan_options_and_validation(self):
        cfg = CopperSlab3D(name="s")
        default_plan = cfg.pyaedt_geometry_plan()
        self.assertEqual(default_plan["design_name"], "s_EC")
        self.assertEqual(default_plan["project_name"], "pmdos_maxwell_3d_models")
        self.assertIsNone(default_plan["aedt_version"])

        no_region = pyaedt_geometry_plan(cfg, include_region=False)
        self.assertIsNone(no_region["region"])
        self.assertNotIn("m3d.modeler.create_region", [op["target"] for op in no_region["operations"]])
        custom_region = pyaedt_geometry_plan(cfg, region_padding_percent=125.0)
        self.assertEqual(custom_region["operations"][-1]["kwargs"]["pad_value"], 125.0)

        bad_calls = [
            lambda: pyaedt_geometry_plan("not a model"),  # type: ignore[arg-type]
            lambda: pyaedt_geometry_plan(cfg, project_name=""),
            lambda: pyaedt_geometry_plan(cfg, project_name="   "),
            lambda: pyaedt_geometry_plan(cfg, design_name=""),
            lambda: pyaedt_geometry_plan(cfg, aedt_version="v261"),
            lambda: pyaedt_geometry_plan(cfg, aedt_version="2026.1.0"),
            lambda: pyaedt_geometry_plan(cfg, aedt_version=2026.1),  # type: ignore[arg-type]
            lambda: pyaedt_geometry_plan(cfg, include_region="yes"),  # type: ignore[arg-type]
            lambda: pyaedt_geometry_plan(cfg, region_padding_percent=0.0),
            lambda: pyaedt_geometry_plan(cfg, region_padding_percent=-5.0),
            lambda: pyaedt_geometry_plan(cfg, region_padding_percent=1001.0),
            lambda: pyaedt_geometry_plan(cfg, region_padding_percent=float("nan")),
        ]
        with self.assertRaises(TypeError):
            bad_calls[0]()
        for call in bad_calls[1:]:
            with self.subTest(call=call):
                with self.assertRaises(ValueError):
                    call()

    def test_parallel_stack_plan_has_one_create_box_per_layer(self):
        for n_layers, origin_z_mm in ((2, 1.0), (4, 1.0)):
            with self.subTest(n_layers=n_layers):
                stack = ParallelFoilStack3D(
                    name="st",
                    n_layers=n_layers,
                    thickness_m=70.0e-6,
                    width_m=3.0e-3,
                    length_m=10.0e-3,
                    insulation_thickness_m=70.0e-6,
                    current_pattern="opposite",
                    frequencies_hz=(100.0e3, 200.0e3),
                    origin_m=(0.0, 0.0, origin_z_mm * 1.0e-3),
                )
                plan = stack.pyaedt_geometry_plan(project_name="p_stack", include_region=False)
                targets = self._assert_all_ops_not_executed(plan)
                box_ops = [op for op in plan["operations"] if op["target"] == "m3d.modeler.create_box"]
                self.assertEqual(len(box_ops), n_layers)
                self.assertEqual(plan["operation_counts"]["m3d.modeler.create_box"], n_layers)
                self.assertEqual([op["object_name"] for op in box_ops], list(stack.layer_ids))
                self.assertEqual([op["kwargs"]["name"] for op in box_ops], list(stack.layer_ids))
                self.assertNotIn("m3d.modeler.create_region", targets)
                self.assertIsNone(plan["region"])
                self.assertIs(plan["draft"], False)
                self.assertEqual(plan["model_type"], "ParallelFoilStack3D")
                records = stack.box_layers()
                for index, (op, record) in enumerate(zip(box_ops, records)):
                    self.assertEqual(op["length_unit"], "mm")
                    self.assertVecAlmost(op["kwargs"]["origin"], record["origin_mm"])
                    self.assertVecAlmost(op["kwargs"]["sizes"], record["sizes_mm"])
                    self.assertEqual(op["kwargs"]["material"], stack.material_name)
                    self.assertVecAlmost(op["si_geometry"]["origin_m"], record["origin_m"])
                    self.assertVecAlmost(op["si_geometry"]["sizes_m"], record["sizes_m"])
                    self.assertEqual(op["layer_index"], index + 1)
                    self.assertEqual(op["current_rms_signed_a"], record["current_rms_signed_a"])
                    # 70 um copper + 70 um gap = 0.14 mm pitch along z.
                    self.assertAlmostEqual(op["kwargs"]["origin"][2], origin_z_mm + index * 0.14, places=12)
                    self.assertAlmostEqual(op["kwargs"]["sizes"][2], 0.07, places=12)
                self.assertVecAlmost(box_ops[0]["kwargs"]["origin"], [0.0, 0.0, 1.0])
                self.assertVecAlmost(box_ops[0]["kwargs"]["sizes"], [10.0, 3.0, 0.07])
                self.assertEqual(plan["config"], stack.to_dict())
                self.assertEqual(len(plan["terminal_face_plan"]["faces"]), 2 * n_layers)
                self.assertEqual(plan["operation_counts"]["m3d.modeler.create_box"], n_layers)

    def test_via_plan_is_marked_draft_with_unresolved_subtract(self):
        cfg = ViaArray3D(name="via_draft", n_rows=1, n_cols=2, pad_diameter_m=0.6e-3)
        plan = pyaedt_geometry_plan(cfg)
        targets = self._assert_all_ops_not_executed(plan)
        self.assertIs(plan["draft"], True)
        self.assertEqual(plan["model_type"], "ViaArray3D")
        self.assertEqual(plan["config"]["config_status"], "CONFIG_DRAFT_NOT_A_REAL_PCB")
        self.assertEqual(plan["operation_counts"]["m3d.modeler.create_cylinder"], 4 * 2)
        self.assertEqual(plan["operation_counts"]["m3d.modeler.subtract"], 2)
        self.assertEqual(plan["operation_counts"]["m3d.modeler.create_region"], 1)
        self.assertNotIn("m3d.modeler.create_box", targets)
        self.assertEqual(plan["terminal_face_plan"]["status"], "not_defined_in_via_draft")
        self.assertEqual(plan["terminal_face_plan"]["faces"], [])

        cylinder_ops = [op for op in plan["operations"] if op["target"] == "m3d.modeler.create_cylinder"]
        self.assertTrue(all(op["draft"] is True for op in cylinder_ops))
        self.assertTrue(all(op["api_signature_in_adapter_baseline"] is False for op in cylinder_ops))
        self.assertEqual(len(cylinder_ops), 8)
        roles = [op["role"] for op in cylinder_ops[:4]]
        self.assertEqual(roles, ["barrel_outer_copper", "barrel_bore_subtract_tool", "bottom_pad", "top_pad"])
        outer = cylinder_ops[0]
        self.assertEqual(outer["kwargs"]["orientation"], "Z")
        self.assertEqual(outer["kwargs"]["num_sides"], 0)
        self.assertVecAlmost(outer["kwargs"]["origin"], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(outer["kwargs"]["radius"], 0.185, places=12)
        self.assertAlmostEqual(outer["kwargs"]["height"], 1.6, places=12)
        self.assertEqual(outer["kwargs"]["material"], "copper")
        bore = cylinder_ops[1]
        self.assertAlmostEqual(bore["kwargs"]["radius"], 0.15, places=12)
        self.assertIsNone(bore["kwargs"]["material"])
        self.assertEqual(bore["role"], "barrel_bore_subtract_tool")
        bottom_pad, top_pad = cylinder_ops[2], cylinder_ops[3]
        self.assertAlmostEqual(bottom_pad["kwargs"]["radius"], 0.3, places=12)
        self.assertAlmostEqual(bottom_pad["kwargs"]["height"], 0.035, places=12)
        self.assertVecAlmost(bottom_pad["kwargs"]["origin"], [0.0, 0.0, 0.0])
        self.assertVecAlmost(top_pad["kwargs"]["origin"], [0.0, 0.0, 1.6 - 0.035])
        # Second via sits at x = pitch_x = 2.0 mm.
        second_outer = cylinder_ops[4]
        self.assertVecAlmost(second_outer["kwargs"]["origin"], [2.0, 0.0, 0.0])
        self.assertEqual(second_outer["via_id"], "via_draft_r1c2")

        subtract_ops = [op for op in plan["operations"] if op["target"] == "m3d.modeler.subtract"]
        for op in subtract_ops:
            self.assertEqual(op["op"], "call_with_unresolved_kwargs")
            self.assertIsNone(op["kwargs"])
            self.assertEqual(set(op["operand_names"]), {"assignment", "tool"})
            self.assertIn("not verified", op["kwargs_unresolved_reason"])
            self.assertIs(op["executed"], False)
            self.assertIs(op["draft"], True)
            self.assertIs(op["api_signature_in_adapter_baseline"], False)
        self.assertEqual(subtract_ops[0]["operand_names"]["assignment"], "via_draft_r1c1_barrel_outer")
        self.assertEqual(subtract_ops[0]["operand_names"]["tool"], "via_draft_r1c1_barrel_bore_tool")

        self.assertEqual(plan["region"]["name"], "Region")
        no_region = pyaedt_geometry_plan(cfg, include_region=False)
        self.assertNotIn("m3d.modeler.create_region", [op["target"] for op in no_region["operations"]])

    def test_plan_signature_basis_does_not_overclaim(self):
        basis = pyaedt_geometry_plan(CopperSlab3D())["api_signature_basis"]
        self.assertIn("adapter._SUPPORT_SIGNATURE_CHECKS", basis["m3d.modeler.create_box"])
        self.assertIn("adapter._SIGNATURE_CHECKS", basis["ansys.aedt.core.Maxwell3d"])
        self.assertIn("NOT checked", basis["m3d.modeler.create_cylinder"])
        self.assertIn("NOT signature-verified", basis["m3d.modeler.subtract"])


class TestNoAnsysDependency(unittest.TestCase):
    def test_source_has_no_ansys_or_pyaedt_import_statement(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                lowered = stripped.lower()
                self.assertNotIn("ansys", lowered, stripped)
                self.assertNotIn("pyaedt", lowered, stripped)
        self.assertNotIn(".analyze(", source)
        self.assertNotIn("import ansys", source)
        self.assertNotIn("import pyaedt", source)

    def test_import_and_plan_generation_work_with_ansys_imports_blocked(self):
        code = textwrap.dedent(
            f"""
            import importlib.abc
            import json
            import sys

            sys.path.insert(0, {str(ROOT / "src")!r})

            class BlockAnsys(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname.split(".")[0] in ("ansys", "pyaedt"):
                        raise ImportError("blocked for test: " + fullname)
                    return None

            sys.meta_path.insert(0, BlockAnsys())

            from planarmag.solvers.maxwell import models3d

            slab = models3d.CopperSlab3D(name="s")
            stack = models3d.ParallelFoilStack3D(
                n_layers=4, current_pattern="opposite", frequencies_hz=(100e3, 200e3)
            )
            via = models3d.ViaArray3D(n_rows=2, n_cols=2, pad_diameter_m=0.6e-3)
            for obj in (slab, stack, via):
                json.dumps(obj.to_dict())
                plan = models3d.pyaedt_geometry_plan(obj)
                assert plan["executed"] is False
                assert all(op["executed"] is False for op in plan["operations"])
                json.dumps(plan)
                json.dumps(obj.pyaedt_geometry_plan())
            leaked = sorted(m for m in sys.modules if m.split(".")[0] in ("ansys", "pyaedt"))
            assert not leaked, leaked
            print("NO_ANSYS_IMPORT_OK")
            """
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("NO_ANSYS_IMPORT_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
