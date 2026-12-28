"""Offline tests for the Maxwell 3D via/copper coupon runner.

No Ansys Electronics Desktop session is started and no real ``ansys.aedt.core``
import is used: the live path (``execute=True``) is driven only through an in-memory
fake module injected via ``sys.modules``.  The dry-run path must not import
``ansys.aedt.core`` at all and must not create directories.
"""

from __future__ import annotations

import builtins
import json
import math
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from planarmag.solvers.maxwell import via3d_runner as runner
from planarmag.solvers.maxwell.via3d_runner import (
    PLAN_FILENAME,
    RESULT_FILENAME,
    STATUS_DRY_RUN,
    STATUS_DRY_RUN_PLAN,
    STATUS_FAILED,
    STATUS_UNVERIFIED_LIVE,
    Via3DConfig,
    run_via3d_simulation,
)


# ---------------------------------------------------------------------------
# Fake ansys.aedt.core (offline only; records calls; never launches anything)
# ---------------------------------------------------------------------------
def _fake_aedt_modules(core_module):
    ansys = types.ModuleType("ansys")
    ansys.__path__ = []
    aedt = types.ModuleType("ansys.aedt")
    aedt.__path__ = []
    ansys.aedt = aedt
    aedt.core = core_module
    return {"ansys": ansys, "ansys.aedt": aedt, "ansys.aedt.core": core_module}


def make_fake_aedt_core(
    calls,
    *,
    fail_at=None,
    is_solved=True,
    release_mode="ok",
    report_quantities=("SolidLoss", "Ohmic_Loss"),
):
    """Build a fake ``ansys.aedt.core`` module recording ``(target, kwargs)`` calls."""
    next_face_id = [1]

    class FakeFace:
        def __init__(self, face_id, center):
            self.id = face_id
            self.center = list(center)
            self.is_planar = True

    class FakeObject:
        def __init__(self, name, faces=None):
            self.name = name
            self.faces = list(faces or [])

    def _new_face(center):
        face = FakeFace(next_face_id[0], center)
        next_face_id[0] += 1
        return face

    def _box_faces(origin, sizes):
        x0, y0, z0 = [float(v) for v in origin]
        dx, dy, dz = [float(v) for v in sizes]
        centers = [
            [x0, y0 + dy / 2.0, z0 + dz / 2.0],  # x-min face
            [x0 + dx, y0 + dy / 2.0, z0 + dz / 2.0],  # x-max face
            [x0 + dx / 2.0, y0, z0 + dz / 2.0],  # y-min face
            [x0 + dx / 2.0, y0 + dy, z0 + dz / 2.0],  # y-max face
            [x0 + dx / 2.0, y0 + dy / 2.0, z0],  # z-min face
            [x0 + dx / 2.0, y0 + dy / 2.0, z0 + dz],  # z-max face
        ]
        return [_new_face(c) for c in centers]

    class FakeModeler:
        def __init__(self):
            self.model_units = None
            self.objects = {}

        def create_box(self, origin, sizes, name=None, material=None):
            calls.append(
                (
                    "m3d.modeler.create_box",
                    {"origin": list(origin), "sizes": list(sizes), "name": name, "material": material},
                )
            )
            if fail_at == "create_box":
                return False
            obj = FakeObject(name, _box_faces(origin, sizes))
            self.objects[name] = obj
            return obj

        def create_cylinder(
            self, orientation, origin, radius, height, num_sides=0, name=None, material=None
        ):
            calls.append(
                (
                    "m3d.modeler.create_cylinder",
                    {
                        "orientation": orientation,
                        "origin": list(origin),
                        "radius": radius,
                        "height": height,
                        "num_sides": num_sides,
                        "name": name,
                        "material": material,
                    },
                )
            )
            if fail_at == "create_cylinder":
                return False
            z0 = float(origin[2])
            obj = FakeObject(name, [_new_face([origin[0], origin[1], z0 + float(height) / 2.0])])
            self.objects[name] = obj
            return obj

        def subtract(self, blank_list, tool_list, keep_originals=True):
            calls.append(
                (
                    "m3d.modeler.subtract",
                    {
                        "blank_list": list(blank_list),
                        "tool_list": list(tool_list),
                        "keep_originals": keep_originals,
                    },
                )
            )
            if fail_at == "subtract":
                return False
            if not keep_originals:
                for tool in tool_list:
                    self.objects.pop(tool, None)
            return True

        def unite(self, assignment, purge=False, keep_originals=False):
            calls.append(
                (
                    "m3d.modeler.unite",
                    {"assignment": list(assignment), "purge": purge, "keep_originals": keep_originals},
                )
            )
            if fail_at == "unite":
                return False
            first = assignment[0]
            merged_faces = []
            for name in assignment:
                obj = self.objects.get(name)
                if obj is not None:
                    merged_faces.extend(obj.faces)
            self.objects[first] = FakeObject(first, merged_faces)
            if not keep_originals:
                for name in assignment[1:]:
                    self.objects.pop(name, None)
            return first

        def create_region(self, pad_value=300, pad_type="Percentage Offset", name="Region"):
            calls.append(
                (
                    "m3d.modeler.create_region",
                    {"pad_value": pad_value, "pad_type": pad_type, "name": name},
                )
            )
            if fail_at == "create_region":
                return False
            obj = FakeObject(name, [])
            self.objects[name] = obj
            return obj

        def __getitem__(self, name):
            if name not in self.objects:
                raise KeyError(name)
            return self.objects[name]

    class FakeMaterial:
        def __init__(self):
            self._conductivity = None

        @property
        def conductivity(self):
            return self._conductivity

        @conductivity.setter
        def conductivity(self, value):
            calls.append(("material.conductivity", {"value_s_per_m": value}))
            self._conductivity = value

        def update(self):
            calls.append(("material.update", {}))
            if fail_at == "material_update":
                return False
            return True

    class FakeMaterials:
        def __init__(self):
            self.materials = {}

        def add_material(self, name, properties=None):
            calls.append(("m3d.materials.add_material", {"name": name}))
            if fail_at == "add_material":
                return False
            mat = FakeMaterial()
            self.materials[name] = mat
            return mat

    class RecordingProps(dict):
        def __setitem__(self, key, value):
            calls.append(("setup.props.set", {"key": key, "value": value}))
            super().__setitem__(key, value)

    class FakeSetup:
        def __init__(self, name):
            self.name = name
            self.props = RecordingProps(
                {
                    "Frequency": "60Hz",
                    "MaximumPasses": 6,
                    "MinimumPasses": 1,
                    "PercentError": 1.0,
                }
            )
            self.update_count = 0
            self.sweeps = []

        def update(self):
            calls.append(("setup.update", {}))
            self.update_count += 1
            return True

        def add_eddy_current_sweep(self, **kwargs):
            calls.append(("setup.add_eddy_current_sweep", dict(kwargs)))
            if fail_at == "sweep":
                return False
            self.sweeps.append(dict(kwargs))
            return object()

        @property
        def is_solved(self):
            if fail_at == "is_solved_raise":
                calls.append(("setup.is_solved", {"raised": True}))
                raise RuntimeError("is_solved unavailable (fake)")
            calls.append(("setup.is_solved", {}))
            return bool(is_solved)

    class FakeMesh:
        def assign_length_mesh(self, **kwargs):
            calls.append(("m3d.mesh.assign_length_mesh", dict(kwargs)))
            if fail_at == "mesh":
                return False
            return object()

    class FakeSolutionData:
        def get_expression_data(self, expression=None, formula="real", convert_to_SI=False):
            calls.append(
                (
                    "solution_data.get_expression_data",
                    {"expression": expression, "formula": formula, "convert_to_SI": convert_to_SI},
                )
            )
            return [100000.0], [1.25]

    class FakePost:
        def available_report_quantities(self, report_category=None, display_type=None, **kwargs):
            calls.append(
                (
                    "m3d.post.available_report_quantities",
                    {"report_category": report_category, "display_type": display_type},
                )
            )
            if fail_at == "post_quantities":
                raise RuntimeError("report quantities unavailable (fake)")
            if report_category == "AC Magnetic":
                return list(report_quantities)
            raise RuntimeError("EddyCurrent report category not available on this fake AEDT")

        def get_solution_data(self, expressions=None, report_category=None, **kwargs):
            calls.append(
                (
                    "m3d.post.get_solution_data",
                    {"expressions": expressions, "report_category": report_category},
                )
            )
            if expressions in report_quantities:
                return FakeSolutionData()
            return False

    class FakeMaxwell3d:
        def __init__(
            self,
            project=None,
            design=None,
            solution_type=None,
            version=None,
            non_graphical=None,
            new_desktop=None,
            close_on_exit=None,
            **kwargs,
        ):
            calls.append(
                (
                    "ansys.aedt.core.Maxwell3d",
                    {
                        "project": project,
                        "design": design,
                        "solution_type": solution_type,
                        "version": version,
                        "non_graphical": non_graphical,
                        "new_desktop": new_desktop,
                        "close_on_exit": close_on_exit,
                    },
                )
            )
            if fail_at == "construct":
                raise RuntimeError("AEDT license checkout failed (fake)")
            self.project = project
            self.design = design
            self.solution_type = solution_type
            self.modeler = FakeModeler()
            self.materials = FakeMaterials()
            self.mesh = FakeMesh()
            self.post = FakePost()
            self.setup_obj = None

        def eddy_effects_on(self, **kwargs):
            calls.append(("m3d.eddy_effects_on", dict(kwargs)))
            if fail_at == "eddy_effects":
                return False
            return True

        def assign_current(self, **kwargs):
            calls.append(("m3d.assign_current", dict(kwargs)))
            if fail_at == "assign_current":
                return False
            return SimpleNamespace(name=kwargs.get("name"))

        def create_setup(self, **kwargs):
            calls.append(("m3d.create_setup", dict(kwargs)))
            if fail_at == "create_setup":
                return False
            self.setup_obj = FakeSetup(kwargs.get("name"))
            return self.setup_obj

        def save_project(self, **kwargs):
            calls.append(("m3d.save_project", dict(kwargs)))
            if fail_at == "save_project":
                return False
            return True

        def analyze(self, **kwargs):
            calls.append(("m3d.analyze", dict(kwargs)))
            if fail_at == "analyze_raise":
                raise RuntimeError("solver crashed (fake)")
            if fail_at == "analyze_false":
                return False
            return True

        def release_desktop(self, **kwargs):
            calls.append(("m3d.release_desktop", dict(kwargs)))
            if release_mode == "raise":
                raise RuntimeError("close failed (fake)")
            if release_mode == "false":
                return False
            return True

    core = types.ModuleType("ansys.aedt.core")
    core.__path__ = []
    core.__version__ = "0.0-fake"
    core.Maxwell3d = FakeMaxwell3d
    core.Desktop = object  # not used; present for realism
    return core


def _run_fake_live(
    workdir,
    *,
    fail_at=None,
    is_solved=True,
    release_mode="ok",
    report_quantities=("SolidLoss", "Ohmic_Loss"),
    config_overrides=None,
):
    calls = []
    core = make_fake_aedt_core(
        calls,
        fail_at=fail_at,
        is_solved=is_solved,
        release_mode=release_mode,
        report_quantities=report_quantities,
    )
    cfg = Via3DConfig(**(config_overrides or {}))
    with mock.patch.dict(sys.modules, _fake_aedt_modules(core)):
        result = run_via3d_simulation(cfg, workdir, execute=True)
    return result, calls, cfg


def _targets(calls):
    return [c[0] for c in calls]


# ---------------------------------------------------------------------------
# 1. Configuration validation / derived geometry
# ---------------------------------------------------------------------------
class TestVia3DConfigValidation(unittest.TestCase):
    def test_default_config_is_valid_and_si_derived(self):
        cfg = Via3DConfig()
        self.assertEqual(cfg.solution_type, "EddyCurrent")
        self.assertTrue(cfg.non_graphical)
        # all config units are SI metres
        self.assertAlmostEqual(cfg.top_copper_thickness_m, 35.0e-6, places=15)
        self.assertAlmostEqual(cfg.top_copper_length_m, 12.0e-3, places=15)
        self.assertAlmostEqual(cfg.via_finished_diameter_m, 0.3e-3, places=15)
        self.assertAlmostEqual(cfg.via_plating_thickness_m, 25.0e-6, places=15)
        self.assertAlmostEqual(cfg.via_barrel_length_m, 1.6e-3, places=15)
        # derived annular barrel and stack positions
        self.assertAlmostEqual(cfg.via_inner_radius_m, 0.15e-3, places=15)
        self.assertAlmostEqual(cfg.via_outer_radius_m, 0.175e-3, places=15)
        self.assertAlmostEqual(cfg.via_outer_diameter_m, 0.35e-3, places=15)
        self.assertAlmostEqual(cfg.dielectric_gap_m, 1.6e-3 - 70.0e-6, places=15)
        self.assertAlmostEqual(cfg.top_copper_z_min_m, 1.6e-3 - 35.0e-6, places=15)
        self.assertEqual(cfg.via_layout, "2via")
        self.assertEqual(cfg.via_positions_source, "auto_from_pitch")
        self.assertEqual(len(cfg.via_centers_resolved_m), 2)
        self.assertAlmostEqual(cfg.via_centers_resolved_m[0][0], 5.5e-3, places=12)
        self.assertAlmostEqual(cfg.via_centers_resolved_m[1][0], 6.5e-3, places=12)
        self.assertIsNone(cfg.frequency_step_hz)
        data = cfg.to_dict()
        json.dumps(data, allow_nan=False)
        self.assertEqual(data["frequencies_hz"], [100.0e3])
        self.assertEqual(len(data["via_centers_m"]), 2)
        self.assertAlmostEqual(data["via_centers_m"][0][0], 5.5e-3, places=12)
        self.assertAlmostEqual(data["via_centers_m"][1][0], 6.5e-3, places=12)
        self.assertEqual([p[1] for p in data["via_centers_m"]], [0.0, 0.0])

    def test_valid_variants(self):
        # explicit 2-via centres
        two = Via3DConfig(via_centers_m=((4.0e-3, 0.5e-3), (8.0e-3, -0.5e-3)))
        self.assertEqual(two.via_positions_source, "explicit")
        self.assertEqual(two.via_centers_resolved_m, ((4.0e-3, 0.5e-3), (8.0e-3, -0.5e-3)))

        # 3x3 auto layout: row-major, centred on the top strip centre (6 mm, 0)
        three = Via3DConfig(via_layout="3x3", via_pitch_m=1.0e-3, via_pitch_y_m=0.8e-3)
        self.assertEqual(len(three.via_centers_resolved_m), 9)
        expected = [(6.0e-3 + col * 1.0e-3, row * 0.8e-3) for row in (-1, 0, 1) for col in (-1, 0, 1)]
        for got, exp in zip(three.via_centers_resolved_m, expected):
            self.assertAlmostEqual(got[0], exp[0], places=12)
            self.assertAlmostEqual(got[1], exp[1], places=12)

        # explicit 3x3 centres (widened strip keeps all barrels inside)
        pts = tuple((4.0e-3 + col * 1.0e-3, row * 0.8e-3) for row in (-1, 0, 1) for col in (-1, 0, 1))
        three_explicit = Via3DConfig(
            via_layout="3x3", via_pitch_m=1.0e-3, via_pitch_y_m=0.8e-3, via_centers_m=pts
        )
        self.assertEqual(three_explicit.via_positions_source, "explicit")
        self.assertEqual(len(three_explicit.via_centers_resolved_m), 9)

        # uniformly spaced multi-frequency list + optional mesh/solver fields
        multi = Via3DConfig(
            frequencies_hz=(100.0e3, 200.0e3, 300.0e3),
            mesh_max_length_m=0.1e-3,
            mesh_max_elements=200000,
            cores=4,
            aedt_version="2026.1",
        )
        self.assertEqual(multi.frequencies_hz, (100.0e3, 200.0e3, 300.0e3))
        self.assertAlmostEqual(multi.frequency_step_hz, 100.0e3, places=6)
        # lists are accepted for frequencies and centres
        list_cfg = Via3DConfig(
            frequencies_hz=[100.0e3, 100.3e3],
            via_centers_m=[[5.0e-3, 0.0], [7.0e-3, 0.0]],
        )
        self.assertEqual(list_cfg.frequencies_hz, (100.0e3, 100.3e3))

    def test_invalid_scalar_fields_rejected(self):
        nan = float("nan")
        inf = float("inf")
        bad_cases = [
            # identifiers / options
            {"project_name": ""},
            {"project_name": "bad name"},
            {"project_name": "a/b"},
            {"design_name": "   "},
            {"setup_name": "bad name"},
            {"solution_type": "Magnetostatic"},
            {"solution_type": "AC Magnetic"},
            {"solution_type": "eddycurrent"},
            {"aedt_version": "v261"},
            {"aedt_version": "2026"},
            {"aedt_version": ""},
            {"aedt_version": 2026.1},
            {"non_graphical": False},
            {"non_graphical": 1},
            {"copper_material_name": ""},
            {"copper_material_name": "copper"},
            {"copper_material_name": "Vacuum"},
            {"copper_material_name": "air"},
            {"copper_material_name": "bad name"},
            # copper strip dimensions: non-positive / non-real / bool
            {"top_copper_thickness_m": 0.0},
            {"top_copper_thickness_m": -1.0e-6},
            {"top_copper_thickness_m": nan},
            {"top_copper_thickness_m": inf},
            {"top_copper_thickness_m": True},
            {"top_copper_thickness_m": "35um"},
            {"top_copper_width_m": 0.0},
            {"top_copper_width_m": -3.0e-3},
            {"top_copper_width_m": nan},
            {"top_copper_length_m": 0.0},
            {"top_copper_length_m": inf},
            {"bottom_copper_thickness_m": 0.0},
            {"bottom_copper_thickness_m": -1.0e-6},
            {"bottom_copper_thickness_m": nan},
            {"bottom_copper_width_m": 0.0},
            {"bottom_copper_width_m": inf},
            {"bottom_copper_length_m": -12.0e-3},
            {"bottom_copper_length_m": nan},
            # via dimensions
            {"via_finished_diameter_m": 0.0},
            {"via_finished_diameter_m": -0.3e-3},
            {"via_finished_diameter_m": nan},
            {"via_finished_diameter_m": True},
            {"via_plating_thickness_m": 0.0},
            {"via_plating_thickness_m": -25.0e-6},
            {"via_plating_thickness_m": nan},
            {"via_barrel_length_m": 0.0},
            {"via_barrel_length_m": nan},
            {"via_barrel_length_m": inf},
            # barrel must leave a positive dielectric gap
            {"via_barrel_length_m": 70.0e-6},
            {"via_barrel_length_m": 50.0e-6},
            # material / excitation
            {"copper_conductivity_s_per_m": 0.0},
            {"copper_conductivity_s_per_m": -58.0e6},
            {"copper_conductivity_s_per_m": nan},
            {"copper_conductivity_s_per_m": True},
            {"current_rms_a": 0.0},
            {"current_rms_a": -1.0},
            {"current_rms_a": nan},
            {"current_rms_a": inf},
            {"current_rms_a": True},
            # layout / pitch
            {"via_layout": "4via"},
            {"via_layout": "2x2"},
            {"via_layout": "3x3"},  # via_pitch_y_m missing
            {"via_layout": "3x3", "via_pitch_m": 1.0e-3, "via_pitch_y_m": 0.0},
            {"via_layout": "3x3", "via_pitch_m": 1.0e-3, "via_pitch_y_m": nan},
            {"via_layout": "2via", "via_pitch_y_m": 1.0e-3},
            {"via_pitch_m": 0.0},
            {"via_pitch_m": -1.0e-3},
            {"via_pitch_m": nan},
            # mesh / setup tolerances
            {"maximum_passes": 0},
            {"maximum_passes": 3.5},
            {"maximum_passes": True},
            {"minimum_passes": 0},
            {"minimum_passes": 13, "maximum_passes": 12},
            {"percent_error": 0.0},
            {"percent_error": -1.0},
            {"percent_error": 51.0},
            {"percent_error": nan},
            {"region_padding_percent": 0.0},
            {"region_padding_percent": -10.0},
            {"region_padding_percent": 1001.0},
            {"region_padding_percent": nan},
            {"mesh_max_length_m": 0.0},
            {"mesh_max_length_m": nan},
            {"mesh_max_elements": 0},
            {"mesh_max_elements": 10.5},
            {"mesh_max_elements": True},
            {"cores": 0},
            {"cores": True},
        ]
        for overrides in bad_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    Via3DConfig(**overrides)

    def test_invalid_frequency_lists_rejected(self):
        bad_freqs = [
            (),
            [],
            (0.0,),
            (-100.0,),
            (float("nan"),),
            (float("inf"),),
            (True,),
            "100kHz",
            (200.0e3, 100.0e3),  # decreasing
            (100.0e3, 100.0e3),  # duplicate
            (100.0e3, 200.0e3, 400.0e3),  # non-uniform
            (100.0e3, 200.0e3, 300.0e3, 400.0e3 + 1.0),  # tiny but non-uniform beyond 1e-9
            (100.0e3, float("nan")),
        ]
        for freqs in bad_freqs:
            with self.subTest(freqs=freqs):
                with self.assertRaises(ValueError):
                    Via3DConfig(frequencies_hz=freqs)

    def test_overlapping_or_touching_vias_rejected(self):
        # outer diameter is 0.35 mm for default finished 0.3 mm + 2 x 25 um plating
        with self.assertRaises(ValueError):
            Via3DConfig(via_pitch_m=0.30e-3)
        with self.assertRaises(ValueError):
            Via3DConfig(via_pitch_m=0.35e-3)  # exactly touching
        with self.assertRaises(ValueError):
            Via3DConfig(via_centers_m=((5.5e-3, 0.0), (5.7e-3, 0.0)))
        # 3x3 rows touching vertically
        with self.assertRaises(ValueError):
            Via3DConfig(via_layout="3x3", via_pitch_m=1.0e-3, via_pitch_y_m=0.35e-3)

    def test_vias_outside_copper_rejected(self):
        # centre x = 6.5 mm + r_out 0.175 mm > bottom length 6.6 mm
        with self.assertRaises(ValueError):
            Via3DConfig(top_copper_length_m=12.0e-3, bottom_copper_length_m=6.6e-3)
        # width too narrow for the annulus even at y = 0 (half width 0.15 mm < 0.175 mm)
        with self.assertRaises(ValueError):
            Via3DConfig(top_copper_width_m=0.30e-3)
        with self.assertRaises(ValueError):
            Via3DConfig(bottom_copper_width_m=0.34e-3)
        # explicit positions crossing x-min, x-max or y edges
        for centers in (
            ((0.1e-3, 0.0), (6.0e-3, 0.0)),
            ((5.5e-3, 0.0), (11.9e-3, 0.0)),
            ((5.5e-3, 1.4e-3), (6.5e-3, 0.0)),
            ((5.5e-3, -1.4e-3), (6.5e-3, 0.0)),
        ):
            with self.subTest(centers=centers):
                with self.assertRaises(ValueError):
                    Via3DConfig(via_centers_m=centers)
        # 3x3 auto layout wider than strip
        with self.assertRaises(ValueError):
            Via3DConfig(via_layout="3x3", via_pitch_m=1.0e-3, via_pitch_y_m=1.5e-3)

    def test_malformed_centres_rejected(self):
        bad = [
            ((5.5e-3, 0.0),),  # wrong count for 2via
            ((5.5e-3, 0.0), (6.5e-3, 0.0), (7.5e-3, 0.0)),
            ((float("nan"), 0.0), (6.5e-3, 0.0)),
            ((float("inf"), 0.0), (6.5e-3, 0.0)),
            ((5.5e-3,), (6.5e-3, 0.0)),
            ((5.5e-3, "0"), (6.5e-3, 0.0)),
            ((True, 0.0), (6.5e-3, 0.0)),
            "bad",
            (5.5e-3, 6.5e-3),  # scalars, not pairs
        ]
        for centers in bad:
            with self.subTest(centers=centers):
                with self.assertRaises(ValueError):
                    Via3DConfig(via_centers_m=centers)
        with self.assertRaises(ValueError):
            Via3DConfig(via_layout="3x3", via_pitch_m=1.0e-3, via_pitch_y_m=1.0e-3, via_centers_m=((5.0e-3, 0.0), (7.0e-3, 0.0)))

    def test_unknown_keyword_rejected(self):
        with self.assertRaises(TypeError):
            Via3DConfig(not_a_field=1)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# 2. Geometry / API plan
# ---------------------------------------------------------------------------
class TestGeometryPlan(unittest.TestCase):
    def test_default_plan_objects_in_mm_and_phases(self):
        cfg = Via3DConfig()
        plan = cfg.to_geometry_plan()
        json.dumps(plan, allow_nan=False)
        self.assertEqual(plan["schema_version"], runner.PLAN_SCHEMA_VERSION)
        self.assertIn("NOT_A_TRANSFORMER", plan["model_scope"])
        self.assertEqual(plan["hardware_release_status"], "NOT_RELEASED")
        self.assertIn("mm", plan["units"]["geometry_plan"])
        self.assertIn("SI", plan["units"]["config"])

        stack = plan["stackup_mm"]
        self.assertAlmostEqual(stack["bottom_copper_z_min_mm"], 0.0, places=12)
        self.assertAlmostEqual(stack["bottom_copper_z_max_mm"], 0.035, places=12)
        self.assertAlmostEqual(stack["dielectric_gap_mm"], 1.53, places=12)
        self.assertAlmostEqual(stack["top_copper_z_min_mm"], 1.565, places=12)
        self.assertAlmostEqual(stack["top_copper_z_max_mm"], 1.6, places=12)
        self.assertAlmostEqual(stack["via_barrel_z_max_mm"], 1.6, places=12)

        arr = plan["via_array"]
        self.assertEqual(arr["layout"], "2via")
        self.assertEqual(arr["via_count"], 2)
        self.assertEqual(arr["positions_source"], "auto_from_pitch")
        self.assertAlmostEqual(arr["pitch_x_mm"], 1.0, places=12)
        self.assertIsNone(arr["pitch_y_mm"])
        self.assertAlmostEqual(arr["finished_inner_diameter_mm"], 0.3, places=12)
        self.assertAlmostEqual(arr["plating_thickness_mm"], 0.025, places=12)
        self.assertAlmostEqual(arr["outer_diameter_mm"], 0.35, places=12)
        self.assertAlmostEqual(arr["inner_radius_mm"], 0.15, places=12)
        self.assertAlmostEqual(arr["outer_radius_mm"], 0.175, places=12)
        self.assertAlmostEqual(arr["barrel_length_mm"], 1.6, places=12)
        self.assertEqual(arr["centers_xy_mm"], [[5.5, 0.0], [6.5, 0.0]])
        self.assertFalse(arr["capture_pads_modeled"])
        self.assertFalse(arr["antipads_modeled"])

        objects = plan["objects"]
        # 2 boxes + 2 vias x (3 cylinders + 2 subtract) + unite + region = 14
        self.assertEqual(len(objects), 14)
        self.assertEqual([o["order"] for o in objects], list(range(1, 15)))
        top, bottom = objects[0], objects[1]
        self.assertEqual((top["op"], top["name"], top["material"]), ("box", "top_copper", "copper_via3d"))
        self.assertEqual(top["origin_mm"], [0.0, -1.5, 1.565])
        self.assertEqual(top["size_mm"], [12.0, 3.0, 0.035])
        self.assertEqual((bottom["op"], bottom["name"]), ("box", "bottom_copper"))
        self.assertEqual(bottom["origin_mm"], [0.0, -1.5, 0.0])
        self.assertEqual(bottom["size_mm"], [12.0, 3.0, 0.035])

        via0 = objects[2:7]
        self.assertEqual(via0[0]["op"], "cylinder")
        self.assertEqual(via0[0]["name"], "via_0_barrel_outer")
        self.assertEqual(via0[0]["material"], "copper_via3d")
        self.assertEqual(via0[0]["orientation"], "Z")
        self.assertEqual(via0[0]["base_center_mm"], [5.5, 0.0, 0.0])
        self.assertAlmostEqual(via0[0]["radius_mm"], 0.175, places=12)
        self.assertAlmostEqual(via0[0]["height_mm"], 1.6, places=12)
        self.assertEqual(via0[1]["name"], "via_0_hole")
        self.assertEqual(via0[1]["material"], "vacuum")
        self.assertAlmostEqual(via0[1]["radius_mm"], 0.15, places=12)
        self.assertEqual(via0[2]["op"], "subtract")
        self.assertEqual(via0[2]["blank"], ["via_0_barrel_outer"])
        self.assertEqual(via0[2]["tool"], ["via_0_hole"])
        self.assertFalse(via0[2]["keep_originals"])
        self.assertEqual(via0[3]["name"], "via_0_plate_cutout")
        self.assertAlmostEqual(via0[3]["radius_mm"], 0.175, places=12)
        self.assertEqual(via0[4]["op"], "subtract")
        self.assertEqual(via0[4]["blank"], ["top_copper", "bottom_copper"])
        self.assertEqual(via0[4]["tool"], ["via_0_plate_cutout"])
        via1 = objects[7:12]
        self.assertEqual(via1[0]["name"], "via_1_barrel_outer")
        self.assertEqual(via1[0]["base_center_mm"], [6.5, 0.0, 0.0])
        unite = objects[12]
        self.assertEqual(unite["op"], "unite")
        self.assertEqual(
            unite["assignment"],
            ["top_copper", "bottom_copper", "via_0_barrel_outer", "via_1_barrel_outer"],
        )
        self.assertFalse(unite["keep_originals"])
        region = objects[13]
        self.assertEqual(region["op"], "region")
        self.assertEqual(region["name"], "Region")
        self.assertEqual(region["pad_type"], "Percentage Offset")
        self.assertEqual(region["pad_value"], 100.0)

    def test_plan_material_excitation_boundary_and_setup(self):
        cfg = Via3DConfig(cores=4, mesh_max_length_m=0.1e-3, mesh_max_elements=100000)
        plan = cfg.to_geometry_plan()
        mat = plan["material_plan"]["copper"]
        self.assertEqual(mat["name"], "copper_via3d")
        self.assertAlmostEqual(mat["conductivity_s_per_m"], 58.0e6, places=3)
        self.assertIn("m3d.materials.add_material", [c["target"] for c in mat["api_calls"]])

        exc = plan["excitation_plan"]
        self.assertEqual(exc["type"], "conduction_current_terminal_faces")
        self.assertAlmostEqual(exc["current_rms_a"], 1.0, places=12)
        self.assertEqual(exc["phase"], "0deg")
        self.assertTrue(exc["solid"])
        t_in, t_out = exc["terminals"]
        self.assertEqual((t_in["name"], t_in["swap_direction"]), ("I_in", False))
        self.assertEqual((t_out["name"], t_out["swap_direction"]), ("I_out", True))
        self.assertEqual(t_in["expected_face_center_mm"], [0.0, 0.0, 1.5825])
        self.assertAlmostEqual(t_out["expected_face_center_mm"][2], 0.0175, places=12)
        self.assertIn("RMS", exc["current_convention_note"])
        api_exc = exc["api_calls"]
        self.assertEqual([c["target"] for c in api_exc], ["m3d.assign_current", "m3d.assign_current"])
        self.assertFalse(api_exc[0]["kwargs"]["swap_direction"])
        self.assertTrue(api_exc[1]["kwargs"]["swap_direction"])
        self.assertAlmostEqual(api_exc[0]["kwargs"]["amplitude_a"], 1.0, places=12)

        bnd = plan["boundary_plan"]
        self.assertEqual(
            bnd["eddy_effects"]["kwargs"],
            {"assignment": ["top_copper"], "enable_eddy_effects": True, "enable_displacement_current": False},
        )
        self.assertEqual(bnd["region"]["kwargs"]["name"], "Region")
        self.assertEqual(bnd["region"]["kwargs"]["pad_type"], "Percentage Offset")

        ms = plan["mesh_and_setup_plan"]
        self.assertEqual(ms["model_units"], "mm")
        self.assertIsNone(ms["sweep"])
        self.assertEqual(ms["frequency_points_hz"], [100.0e3])
        self.assertEqual(ms["setup"]["kwargs"], {"name": "Setup_EC_via3d", "setup_type": "EddyCurrent"})
        self.assertEqual(
            ms["setup"]["props_after_create"],
            {"Frequency": "100kHz", "MaximumPasses": 12, "MinimumPasses": 1, "PercentError": 1.0},
        )
        self.assertEqual(ms["cores"], 4)
        self.assertEqual(ms["solve"]["target"], "m3d.analyze")
        self.assertEqual(ms["solve"]["kwargs"], {"setup": "Setup_EC_via3d", "blocking": True, "cores": 4})
        self.assertEqual(ms["solve"]["max_calls"], 1)
        self.assertFalse(ms["solve"]["executed_in_plan"])
        self.assertTrue(ms["solve"]["requires_explicit_execute_true"])
        mesh = ms["length_mesh_op"]
        self.assertIsNotNone(mesh)
        self.assertEqual(mesh["target"], "m3d.mesh.assign_length_mesh")
        self.assertEqual(mesh["kwargs"]["maximum_length"], "0.1mm")
        self.assertEqual(mesh["kwargs"]["maximum_elements"], 100000)
        self.assertEqual(mesh["kwargs"]["assignment"], ["top_copper"])

    def test_plan_sweep_and_report_quantities(self):
        cfg = Via3DConfig(frequencies_hz=(100.0e3, 200.0e3, 300.0e3))
        plan = cfg.to_geometry_plan()
        sweep = plan["mesh_and_setup_plan"]["sweep"]
        self.assertIsNotNone(sweep)
        self.assertEqual(sweep["target"], "setup.add_eddy_current_sweep")
        self.assertEqual(sweep["kwargs"]["sweep_type"], "LinearStep")
        self.assertEqual(sweep["kwargs"]["start_frequency"], 100.0e3)
        self.assertEqual(sweep["kwargs"]["stop_frequency"], 300.0e3)
        self.assertAlmostEqual(sweep["kwargs"]["step_size"], 100.0e3, places=6)
        self.assertEqual(sweep["kwargs"]["units"], "Hz")
        self.assertTrue(sweep["kwargs"]["clear"])
        self.assertFalse(sweep["kwargs"]["save_all_fields"])
        self.assertEqual(sweep["expected_points_hz"], [100.0e3, 200.0e3, 300.0e3])

        rep = plan["report_quantity_plan"]
        self.assertEqual(rep["category_candidates"], ["AC Magnetic", "EddyCurrent"])
        names = [q["name"] for q in rep["primary_candidates"]]
        self.assertIn("solid_loss_total_w", names)
        derived = rep["derived_after_manual_review"][0]
        self.assertEqual(derived["formula"], "P_total_w / I_rms_a**2")
        self.assertFalse(derived["computed_by_runner"])
        self.assertTrue(rep["do_not_assume"])
        self.assertTrue(plan["required_postchecks_before_any_verified_label"])
        self.assertTrue(plan["limitations"])

    def test_3x3_plan_expands_nine_vias(self):
        cfg = Via3DConfig(via_layout="3x3", via_pitch_m=1.0e-3, via_pitch_y_m=0.8e-3)
        plan = cfg.to_geometry_plan()
        json.dumps(plan, allow_nan=False)
        ops = [o["op"] for o in plan["objects"]]
        self.assertEqual(ops.count("box"), 2)
        self.assertEqual(ops.count("cylinder"), 27)
        self.assertEqual(ops.count("subtract"), 18)
        self.assertEqual(ops.count("unite"), 1)
        self.assertEqual(ops.count("region"), 1)
        self.assertEqual(len(plan["objects"]), 49)
        centres = plan["via_array"]["centers_xy_mm"]
        self.assertEqual(len(centres), 9)
        self.assertEqual(centres[0], [5.0, -0.8])
        self.assertEqual(centres[4], [6.0, 0.0])
        self.assertEqual(centres[8], [7.0, 0.8])
        unite = [o for o in plan["objects"] if o["op"] == "unite"][0]
        self.assertEqual(len(unite["assignment"]), 11)
        self.assertEqual(plan["via_array"]["pitch_y_mm"], 0.8)
        self.assertAlmostEqual(plan["via_array"]["outer_diameter_mm"], 0.35, places=12)


# ---------------------------------------------------------------------------
# 3. Dry-run isolation
# ---------------------------------------------------------------------------
class TestDryRun(unittest.TestCase):
    def test_dry_run_writes_compact_plan_without_importing_ansys(self):
        cfg = Via3DConfig()
        real_import = builtins.__import__
        seen_imports = []

        def guarded_import(name, *args, **kwargs):
            if name == "ansys" or name.startswith("ansys."):
                seen_imports.append(name)
                raise AssertionError(f"dry run must not import {name}")
            return real_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / PLAN_FILENAME
            with mock.patch.object(builtins, "__import__", side_effect=guarded_import):
                result = run_via3d_simulation(cfg, tmp)  # execute defaults to False
            self.assertEqual(seen_imports, [])
            self.assertTrue(plan_path.is_file())
            self.assertLess(plan_path.stat().st_size, 50 * 1024)
            on_disk = json.loads(plan_path.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], STATUS_DRY_RUN)
            self.assertEqual(result["plan_status"], STATUS_DRY_RUN_PLAN)
            self.assertEqual(result["plan"]["status"], STATUS_DRY_RUN_PLAN)
            self.assertEqual(on_disk["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertEqual(result["plan_file"], str(plan_path))
            self.assertTrue(result["plan_written"])
            self.assertEqual(on_disk["config"], cfg.to_dict())
            self.assertEqual(on_disk["geometry_plan"], cfg.to_geometry_plan())
            for key in ("executed", "solve_executed", "verified_live", "is_solver_result"):
                self.assertFalse(on_disk[key], key)
                self.assertFalse(result[key], "result." + key)
            self.assertFalse(result["workdir_created"])
            self.assertEqual(result["analyze_calls"], 0)
            self.assertEqual(on_disk["hardware_release_status"], "NOT_RELEASED")
            self.assertEqual(on_disk["schema_version"], runner.PLAN_SCHEMA_VERSION)
            json.dumps(on_disk, allow_nan=False)

    def test_dry_run_with_fake_core_present_still_never_touches_it(self):
        calls = []
        core = make_fake_aedt_core(calls)
        cfg = Via3DConfig()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(sys.modules, _fake_aedt_modules(core)):
                result = run_via3d_simulation(cfg, tmp)
            self.assertEqual(calls, [])
        self.assertEqual(result["status"], STATUS_DRY_RUN)
        self.assertFalse(result["solve_executed"])
        self.assertNotEqual(result["status"], "VERIFIED_LIVE")
        self.assertNotEqual(result["status"], "UNVERIFIED_LIVE")
        self.assertNotIn("LIVE", result["status"])

    def test_dry_run_does_not_create_missing_workdir(self):
        cfg = Via3DConfig()
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist" / "nested"
            result = run_via3d_simulation(cfg, missing, execute=False)
            self.assertFalse(missing.exists())
            self.assertFalse((Path(tmp) / "does_not_exist").exists())
        self.assertEqual(result["status"], STATUS_DRY_RUN)
        self.assertFalse(result["plan_written"])
        self.assertIsNone(result["plan_file"])
        self.assertIn("does not exist", result["plan_write_note"])
        self.assertEqual(result["plan"]["status"], STATUS_DRY_RUN_PLAN)
        self.assertEqual(result["plan"]["geometry_plan"], cfg.to_geometry_plan())

    def test_dry_run_rejects_file_as_workdir_and_bad_arguments(self):
        cfg = Via3DConfig()
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / "a_file.txt"
            file_path.write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                run_via3d_simulation(cfg, file_path, execute=False)
            with self.assertRaises(TypeError):
                run_via3d_simulation({"frequencies_hz": [1.0]}, tmp)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                run_via3d_simulation(cfg, tmp, execute="yes")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                run_via3d_simulation(cfg, tmp, execute=1)  # type: ignore[arg-type]

    def test_dry_run_plan_size_limit_for_3x3_also_holds(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_via3d_simulation(
                Via3DConfig(via_layout="3x3", via_pitch_m=1.0e-3, via_pitch_y_m=0.8e-3), tmp
            )
            self.assertEqual(result["status"], STATUS_DRY_RUN)
            size = (Path(tmp) / PLAN_FILENAME).stat().st_size
            self.assertLess(size, 50 * 1024)


# ---------------------------------------------------------------------------
# 4. execute=True driven only by a fake ansys.aedt.core
# ---------------------------------------------------------------------------
class TestLiveWithFakeAedt(unittest.TestCase):
    def test_success_call_sequence_is_unverified_live_never_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, cfg = _run_fake_live(tmp)
            self.assertTrue((Path(tmp) / PLAN_FILENAME).is_file())
            self.assertTrue((Path(tmp) / RESULT_FILENAME).is_file())
            on_disk_result = json.loads((Path(tmp) / RESULT_FILENAME).read_text(encoding="utf-8"))

        self.assertEqual(result["status"], STATUS_UNVERIFIED_LIVE)
        self.assertEqual(result["status"], "UNVERIFIED_LIVE")
        self.assertNotEqual(result["status"], "VERIFIED_LIVE")
        self.assertFalse(result["verified_live"])
        self.assertFalse(result["is_solver_result"])
        self.assertTrue(result["execute_requested"])
        self.assertTrue(result["executed"])
        self.assertTrue(result["session_opened"])
        self.assertTrue(result["model_built"])
        self.assertTrue(result["project_saved"])
        self.assertTrue(result["project_saved_after_solve"])
        self.assertTrue(result["solve_executed"])
        self.assertTrue(result["solve_completed"])
        self.assertTrue(result["analyze_called"])
        self.assertEqual(result["analyze_calls"], 1)
        self.assertTrue(result["analyze_returned"])
        self.assertTrue(result["is_solved"])
        self.assertTrue(result["desktop_released"])
        self.assertIsNone(result["error"])
        self.assertIsNone(result["error_stage"])
        self.assertEqual(result["runtime_solution_type"], "EddyCurrent")
        self.assertEqual(result["model_units_readback"], "mm")
        self.assertAlmostEqual(result["material_conductivity_readback_s_per_m"], 58.0e6, places=3)
        self.assertEqual(result["united_copper_object"], "top_copper")
        top_id = result["terminal_face_ids"]["top_in"]
        bottom_id = result["terminal_face_ids"]["bottom_out"]
        self.assertIsInstance(top_id, int)
        self.assertIsInstance(bottom_id, int)
        self.assertNotEqual(top_id, bottom_id)
        self.assertEqual(result["hardware_release_status"], "NOT_RELEASED")
        self.assertIn("UNVERIFIED_LIVE", result["note"])
        self.assertIn("never VERIFIED_LIVE", result["note"])
        self.assertEqual(result["setup_props_readback"]["Frequency"], "100kHz")
        self.assertEqual(result["setup_props_readback"]["MaximumPasses"], 12)
        self.assertEqual(result["setup_props_readback"]["MinimumPasses"], 1)
        self.assertAlmostEqual(result["setup_props_readback"]["PercentError"], 1.0, places=12)
        self.assertEqual(result["result_file"], str(Path(tmp) / RESULT_FILENAME))
        self.assertTrue(result["result_file_written"])
        self.assertEqual(result["workdir_created"], False)  # temp dir already existed
        # on-disk result mirrors the returned status and is valid JSON
        self.assertEqual(on_disk_result["status"], "UNVERIFIED_LIVE")
        self.assertFalse(on_disk_result["verified_live"])
        self.assertEqual(on_disk_result["settings"], cfg.to_dict())
        json.dumps(result, allow_nan=False)

        # ---- call sequence ----
        targets = _targets(calls)
        self.assertEqual(targets.count("ansys.aedt.core.Maxwell3d"), 1)
        init = calls[targets.index("ansys.aedt.core.Maxwell3d")][1]
        self.assertEqual(init["solution_type"], "EddyCurrent")
        self.assertTrue(init["non_graphical"])
        self.assertTrue(init["new_desktop"])
        self.assertTrue(init["close_on_exit"])
        self.assertEqual(init["design"], "via3d_coupon_EC")
        self.assertEqual(init["version"], None)
        self.assertEqual(init["project"], str(Path(tmp) / "pmdos_via3d_coupon.aedt"))

        self.assertEqual(targets.count("m3d.modeler.create_box"), 2)
        self.assertEqual(targets.count("m3d.modeler.create_cylinder"), 6)  # per via: outer, hole, cutout
        self.assertEqual(targets.count("m3d.modeler.subtract"), 4)  # per via: hole, plate cutout
        self.assertEqual(targets.count("m3d.modeler.unite"), 1)
        self.assertEqual(targets.count("m3d.modeler.create_region"), 1)
        self.assertEqual(targets.count("m3d.eddy_effects_on"), 1)
        self.assertEqual(targets.count("m3d.assign_current"), 2)
        self.assertEqual(targets.count("m3d.create_setup"), 1)
        self.assertEqual(targets.count("setup.update"), 1)
        self.assertEqual(targets.count("m3d.save_project"), 2)
        self.assertEqual(targets.count("m3d.analyze"), 1)
        self.assertEqual(targets.count("setup.is_solved"), 1)
        self.assertEqual(targets.count("m3d.release_desktop"), 1)
        self.assertEqual(targets[-1], "m3d.release_desktop")

        boxes = [c[1] for c in calls if c[0] == "m3d.modeler.create_box"]
        self.assertEqual(boxes[0]["name"], "top_copper")
        self.assertEqual(boxes[0]["origin"], [0.0, -1.5, 1.565])
        self.assertEqual(boxes[0]["sizes"], [12.0, 3.0, 0.035])
        self.assertEqual(boxes[1]["name"], "bottom_copper")
        self.assertEqual(boxes[1]["origin"], [0.0, -1.5, 0.0])
        self.assertEqual(boxes[1]["sizes"], [12.0, 3.0, 0.035])

        cyls = [c[1] for c in calls if c[0] == "m3d.modeler.create_cylinder"]
        self.assertEqual(cyls[0]["name"], "via_0_barrel_outer")
        self.assertEqual(cyls[0]["orientation"], "Z")
        self.assertEqual(cyls[0]["origin"], [5.5, 0.0, 0.0])
        self.assertAlmostEqual(cyls[0]["radius"], 0.175, places=12)
        self.assertAlmostEqual(cyls[0]["height"], 1.6, places=12)
        self.assertEqual(cyls[0]["material"], "copper_via3d")
        self.assertEqual(cyls[1]["name"], "via_0_hole")
        self.assertEqual(cyls[1]["material"], "vacuum")
        self.assertAlmostEqual(cyls[1]["radius"], 0.15, places=12)
        self.assertEqual(cyls[2]["name"], "via_0_plate_cutout")
        self.assertAlmostEqual(cyls[2]["radius"], 0.175, places=12)

        sub0 = [c[1] for c in calls if c[0] == "m3d.modeler.subtract"][0]
        self.assertEqual(sub0["blank_list"], ["via_0_barrel_outer"])
        self.assertEqual(sub0["tool_list"], ["via_0_hole"])
        self.assertFalse(sub0["keep_originals"])
        sub1 = [c[1] for c in calls if c[0] == "m3d.modeler.subtract"][1]
        self.assertEqual(sub1["blank_list"], ["top_copper", "bottom_copper"])
        self.assertEqual(sub1["tool_list"], ["via_0_plate_cutout"])

        unite = [c[1] for c in calls if c[0] == "m3d.modeler.unite"][0]
        self.assertEqual(
            unite["assignment"], ["top_copper", "bottom_copper", "via_0_barrel_outer", "via_1_barrel_outer"]
        )

        eddy = [c[1] for c in calls if c[0] == "m3d.eddy_effects_on"][0]
        self.assertEqual(eddy["assignment"], ["top_copper"])
        self.assertTrue(eddy["enable_eddy_effects"])
        self.assertFalse(eddy["enable_displacement_current"])

        currents = [c[1] for c in calls if c[0] == "m3d.assign_current"]
        self.assertEqual(currents[0]["assignment"], [top_id])
        self.assertEqual(currents[0]["name"], "I_in")
        self.assertFalse(currents[0]["swap_direction"])
        self.assertTrue(currents[0]["solid"])
        self.assertEqual(currents[0]["phase"], "0deg")
        self.assertAlmostEqual(currents[0]["amplitude"], 1.0, places=12)
        self.assertEqual(currents[1]["assignment"], [bottom_id])
        self.assertEqual(currents[1]["name"], "I_out")
        self.assertTrue(currents[1]["swap_direction"])
        self.assertAlmostEqual(currents[1]["amplitude"], 1.0, places=12)

        setup_call = [c[1] for c in calls if c[0] == "m3d.create_setup"][0]
        self.assertEqual(setup_call, {"name": "Setup_EC_via3d", "setup_type": "EddyCurrent"})
        prop_sets = {c[1]["key"]: c[1]["value"] for c in calls if c[0] == "setup.props.set"}
        self.assertEqual(
            prop_sets,
            {"Frequency": "100kHz", "MaximumPasses": 12, "MinimumPasses": 1, "PercentError": 1.0},
        )
        self.assertNotIn("setup.add_eddy_current_sweep", targets)
        self.assertNotIn("m3d.mesh.assign_length_mesh", targets)

        save_kwargs = [c[1] for c in calls if c[0] == "m3d.save_project"]
        self.assertEqual(save_kwargs[0], {"file_name": str(Path(tmp) / "pmdos_via3d_coupon.aedt"), "overwrite": True})
        analyze_kwargs = [c[1] for c in calls if c[0] == "m3d.analyze"][0]
        self.assertEqual(analyze_kwargs, {"setup": "Setup_EC_via3d", "blocking": True, "cores": None})

        # ordering: setup -> props -> update -> save -> analyze -> is_solved -> save -> post -> release
        i_setup = targets.index("m3d.create_setup")
        i_update = targets.index("setup.update")
        i_save1 = targets.index("m3d.save_project")
        i_analyze = targets.index("m3d.analyze")
        i_solved = targets.index("setup.is_solved")
        i_save2 = len(targets) - 1 - targets[::-1].index("m3d.save_project")
        i_release = targets.index("m3d.release_desktop")
        self.assertLess(i_setup, i_update)
        self.assertLess(i_update, i_save1)
        self.assertLess(i_save1, i_analyze)
        self.assertLess(i_analyze, i_solved)
        self.assertLess(i_solved, i_save2)
        self.assertLess(i_save2, i_release)
        self.assertEqual(
            calls[i_release][1], {"close_projects": True, "close_desktop": True}
        )

        # postprocess is best-effort: AC Magnetic category works, EddyCurrent category error is recorded
        post = result["postprocess"]
        self.assertTrue(post["attempted"])
        self.assertTrue(post["ok"])
        self.assertEqual(post["active_category"], "AC Magnetic")
        self.assertIn("error", post["categories"]["EddyCurrent"])
        self.assertIn("SolidLoss", post["available_quantities"])
        self.assertEqual(post["loss_expression_candidates"], ["SolidLoss", "Ohmic_Loss"])
        self.assertEqual(post["extracted"]["SolidLoss"]["value_as_returned"], [1.25])
        self.assertEqual(post["extracted"]["SolidLoss"]["x_as_returned"], [100000.0])

    def test_resources_are_left_untouched_when_2via_and_unite_keeps_single_conductor(self):
        # inspect fake modeler state at end of a live run: only united conductor + Region exist
        state = {}

        calls = []
        core = make_fake_aedt_core(calls)
        original_cls = core.Maxwell3d

        class CapturingMaxwell3d(original_cls):
            def release_desktop(self, **kwargs):
                state["objects"] = dict(self.modeler.objects)
                return super().release_desktop(**kwargs)

        core.Maxwell3d = CapturingMaxwell3d
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(sys.modules, _fake_aedt_modules(core)):
                result = run_via3d_simulation(Via3DConfig(), tmp, execute=True)
        self.assertEqual(result["status"], STATUS_UNVERIFIED_LIVE)
        self.assertEqual(sorted(state["objects"].keys()), ["Region", "top_copper"])

    def test_3x3_and_mesh_and_sweep_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(
                tmp,
                config_overrides={
                    "via_layout": "3x3",
                    "via_pitch_m": 1.0e-3,
                    "via_pitch_y_m": 0.8e-3,
                    "frequencies_hz": (100.0e3, 200.0e3, 300.0e3),
                    "mesh_max_length_m": 0.1e-3,
                    "mesh_max_elements": 50000,
                    "cores": 2,
                },
            )
        self.assertEqual(result["status"], STATUS_UNVERIFIED_LIVE)
        self.assertTrue(result["desktop_released"])
        targets = _targets(calls)
        self.assertEqual(targets.count("m3d.modeler.create_box"), 2)
        self.assertEqual(targets.count("m3d.modeler.create_cylinder"), 27)  # 9 vias x 3
        self.assertEqual(targets.count("m3d.modeler.subtract"), 18)  # 9 vias x 2
        self.assertEqual(targets.count("m3d.modeler.unite"), 1)
        self.assertEqual(targets.count("m3d.mesh.assign_length_mesh"), 1)
        self.assertEqual(targets.count("setup.add_eddy_current_sweep"), 1)
        self.assertEqual(targets.count("m3d.analyze"), 1)
        mesh_kwargs = [c[1] for c in calls if c[0] == "m3d.mesh.assign_length_mesh"][0]
        self.assertEqual(
            mesh_kwargs,
            {
                "assignment": ["top_copper"],
                "inside_selection": True,
                "maximum_length": "0.1mm",
                "maximum_elements": 50000,
                "name": "Length_Copper",
            },
        )
        sweep_kwargs = [c[1] for c in calls if c[0] == "setup.add_eddy_current_sweep"][0]
        self.assertEqual(sweep_kwargs["sweep_type"], "LinearStep")
        self.assertEqual(sweep_kwargs["start_frequency"], 100.0e3)
        self.assertEqual(sweep_kwargs["stop_frequency"], 300.0e3)
        self.assertAlmostEqual(sweep_kwargs["step_size"], 100.0e3, places=6)
        self.assertEqual(sweep_kwargs["units"], "Hz")
        self.assertTrue(sweep_kwargs["clear"])
        self.assertFalse(sweep_kwargs["save_all_fields"])
        analyze_kwargs = [c[1] for c in calls if c[0] == "m3d.analyze"][0]
        self.assertEqual(analyze_kwargs, {"setup": "Setup_EC_via3d", "blocking": True, "cores": 2})
        # sweep and mesh must be configured before the save/analyze pair
        self.assertLess(targets.index("m3d.mesh.assign_length_mesh"), targets.index("m3d.analyze"))
        self.assertLess(targets.index("setup.add_eddy_current_sweep"), targets.index("m3d.analyze"))

    def test_execute_true_creates_missing_workdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "new" / "nested"
            self.assertFalse(target.exists())
            result, _, _ = _run_fake_live(
                target, config_overrides={}, fail_at="construct"
            )
            self.assertTrue(target.is_dir())
        self.assertTrue(result["workdir_created"])
        self.assertEqual(result["status"], STATUS_FAILED)

    # ---- failure paths ---------------------------------------------------
    def _assert_failed_with_release(self, result, calls, *, stage):
        self.assertEqual(result["status"], STATUS_FAILED)
        self.assertFalse(result["verified_live"])
        self.assertFalse(result["is_solver_result"])
        self.assertEqual(result["error_stage"], stage, result["error"])
        self.assertIsNotNone(result["error"])
        self.assertTrue(result["desktop_released"])
        targets = _targets(calls)
        self.assertEqual(targets.count("m3d.release_desktop"), 1)
        self.assertEqual(targets[-1], "m3d.release_desktop")
        self.assertIsNotNone(result["result_file"])
        self.assertTrue(result["result_file_written"])

    def test_create_box_failure_returns_failed_and_releases_desktop(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="create_box")
            on_disk = json.loads((Path(tmp) / RESULT_FILENAME).read_text(encoding="utf-8"))
        self._assert_failed_with_release(result, calls, stage="geometry:top_copper")
        self.assertIn("create_box", result["error"])
        self.assertEqual(result["analyze_calls"], 0)
        self.assertFalse(result["solve_executed"])
        self.assertNotIn("m3d.analyze", _targets(calls))
        self.assertFalse(result["model_built"])
        self.assertEqual(on_disk["status"], "FAILED")
        self.assertEqual(on_disk["error_stage"], "geometry:top_copper")

    def test_subtract_failure_returns_failed_and_releases_desktop(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="subtract")
        self._assert_failed_with_release(result, calls, stage="geometry:via_0_subtract_hole")
        self.assertIn("subtract", result["error"])
        self.assertEqual(result["analyze_calls"], 0)

    def test_unite_failure_returns_failed_and_releases_desktop(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="unite")
        self._assert_failed_with_release(result, calls, stage="geometry:unite")
        self.assertIn("unite", result["error"])
        self.assertEqual(result["analyze_calls"], 0)

    def test_assign_current_failure_returns_failed_and_releases_desktop(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="assign_current")
        self._assert_failed_with_release(result, calls, stage="terminals")
        self.assertIn("assign_current", result["error"])
        self.assertEqual(result["analyze_calls"], 0)

    def test_material_update_failure_returns_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="material_update")
        self._assert_failed_with_release(result, calls, stage="material")
        self.assertEqual(result["analyze_calls"], 0)

    def test_construct_failure_has_no_desktop_handle_to_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="construct")
            self.assertTrue((Path(tmp) / RESULT_FILENAME).is_file())
        self.assertEqual(result["status"], STATUS_FAILED)
        self.assertEqual(result["error_stage"], "construct")
        self.assertIn("license checkout failed", result["error"])
        self.assertFalse(result["session_opened"])
        self.assertFalse(result["solve_executed"])
        self.assertEqual(result["analyze_calls"], 0)
        self.assertIsNone(result["desktop_released"])
        self.assertNotIn("m3d.release_desktop", _targets(calls))
        self.assertTrue(result["result_file_written"])

    def test_analyze_raise_returns_failed_once_and_releases_desktop(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="analyze_raise")
        self._assert_failed_with_release(result, calls, stage="analyze")
        self.assertTrue(result["analyze_called"])
        self.assertEqual(result["analyze_calls"], 1)
        self.assertTrue(result["solve_executed"])
        self.assertFalse(result["solve_completed"])
        self.assertIsNone(result["analyze_returned"])
        self.assertIsNone(result["is_solved"])
        self.assertIn("solver crashed", result["error"])
        targets = _targets(calls)
        self.assertEqual(targets.count("m3d.analyze"), 1)
        self.assertLess(targets.index("m3d.analyze"), targets.index("m3d.release_desktop"))
        self.assertNotIn("setup.is_solved", targets)

    def test_analyze_returning_false_returns_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="analyze_false")
        self._assert_failed_with_release(result, calls, stage="analyze")
        self.assertEqual(result["analyze_calls"], 1)
        self.assertFalse(result["analyze_returned"])
        self.assertTrue(result["solve_executed"])
        self.assertFalse(result["solve_completed"])
        self.assertIn("falsy", result["error"])

    def test_is_solved_false_returns_failed_without_postprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, is_solved=False)
        self._assert_failed_with_release(result, calls, stage="post_solve_check")
        self.assertEqual(result["analyze_calls"], 1)
        self.assertTrue(result["analyze_returned"])
        self.assertFalse(result["is_solved"])
        self.assertFalse(result["solve_completed"])
        self.assertIn("is_solved is False", result["error"])
        targets = _targets(calls)
        self.assertNotIn("m3d.post.available_report_quantities", targets)
        self.assertNotIn("m3d.post.get_solution_data", targets)
        self.assertIsNone(result["postprocess"])

    def test_is_solved_property_error_returns_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, fail_at="is_solved_raise")
        self._assert_failed_with_release(result, calls, stage="post_solve_check")
        self.assertEqual(result["analyze_calls"], 1)
        self.assertFalse(result["solve_completed"])
        self.assertIn("is_solved unavailable", result["error"])

    def test_release_desktop_raise_marks_failed_and_records_release_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, release_mode="raise")
        self.assertEqual(result["status"], STATUS_FAILED)
        self.assertEqual(result["error_stage"], "release_desktop")
        self.assertFalse(result["verified_live"])
        self.assertFalse(result["desktop_released"])
        self.assertIn("close failed", result["release_error"])
        self.assertTrue(result["solve_completed"])
        self.assertEqual(result["analyze_calls"], 1)
        self.assertEqual(_targets(calls)[-1], "m3d.release_desktop")
        self.assertTrue(result["result_file_written"])

    def test_release_desktop_falsy_marks_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, release_mode="false")
        self.assertEqual(result["status"], STATUS_FAILED)
        self.assertEqual(result["error_stage"], "release_desktop")
        self.assertFalse(result["desktop_released"])
        self.assertEqual(result["analyze_calls"], 1)

    def test_import_failure_is_structured_failed_without_desktop(self):
        cfg = Via3DConfig()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                sys.modules, {"ansys": None, "ansys.aedt": None, "ansys.aedt.core": None}
            ):
                result = run_via3d_simulation(cfg, tmp, execute=True)
            self.assertTrue((Path(tmp) / PLAN_FILENAME).is_file())
            self.assertTrue((Path(tmp) / RESULT_FILENAME).is_file())
        self.assertEqual(result["status"], STATUS_FAILED)
        self.assertEqual(result["error_stage"], "import")
        self.assertIn("ansys.aedt.core", result["error"])
        self.assertIn("ModuleNotFoundError", result["error"])
        self.assertFalse(result["session_opened"])
        self.assertFalse(result["solve_executed"])
        self.assertEqual(result["analyze_calls"], 0)
        self.assertIsNone(result["desktop_released"])
        self.assertEqual(result["calls"], [])
        self.assertTrue(result["result_file_written"])

    def test_postprocess_failure_is_nonfatal_and_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, calls, _ = _run_fake_live(tmp, report_quantities=())
        self.assertEqual(result["status"], STATUS_UNVERIFIED_LIVE)
        self.assertTrue(result["solve_completed"])
        self.assertTrue(result["desktop_released"])
        self.assertEqual(result["analyze_calls"], 1)
        post = result["postprocess"]
        self.assertTrue(post["attempted"])
        self.assertFalse(post["ok"])
        self.assertEqual(post["extracted"], {})
        self.assertTrue(post["errors"])
        self.assertEqual(_targets(calls)[-1], "m3d.release_desktop")

    def test_postprocess_exception_is_nonfatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, _, _ = _run_fake_live(tmp, fail_at="post_quantities")
        self.assertEqual(result["status"], STATUS_UNVERIFIED_LIVE)
        self.assertTrue(result["solve_completed"])
        post = result["postprocess"]
        self.assertFalse(post["ok"])
        self.assertIn("error", post["categories"]["AC Magnetic"])
        self.assertIn("error", post["categories"]["EddyCurrent"])


if __name__ == "__main__":
    unittest.main()
