"""Offline tests for the live Maxwell 3D benchmark helper (NO AEDT launch, NO solve).

A fake PyAEDT-like module drives ``run_live_model`` end-to-end so config, geometry,
raw-.sd parsing, status/post-check logic, JSON schema and failure paths are exercised
without starting Ansys Electronics Desktop.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from planarmag.solvers.maxwell import live_benchmark as lb

ROOT = Path(__file__).resolve().parents[1]
TOL = 1e-6


# ---------------------------------------------------------------------------
# Fake PyAEDT module (offline only)
# ---------------------------------------------------------------------------
class _FakeMatProperty:
    def __init__(self, value):
        self.value = value


class _FakeMaterial:
    def __init__(self):
        self.conductivity = _FakeMatProperty(None)

    def update(self):
        return True


class _FakeMaterials:
    def add_material(self, name):
        self.last = _FakeMaterial()
        return self.last


class _FakeBox:
    def __init__(self, name):
        self.name = name


class _FakeRegion(_FakeBox):
    bounding_box = [0.0, -6.0, -6.0, 20.0, 11.0, 6.5]


class _FakeModeler:
    def __init__(self):
        self.model_units = "mm"
        self.object_names = []
        self._centres = {
            "cu_block": {7: [10.0, 2.5, 0.5], 9: [10.0, 0.0, 0.25], 10: [0.0, 2.5, 0.25], 11: [10.0, 5.0, 0.25], 8: [10.0, 2.5, 0.0], 12: [20.0, 2.5, 0.25]},
            "cu_foil_1": {1: [0.0, 2.5, 0.25], 2: [20.0, 2.5, 0.25], 3: [10.0, 2.5, 0.0]},
            "cu_foil_2": {1: [0.0, 2.5, 0.95], 2: [20.0, 2.5, 0.95], 3: [10.0, 2.5, 0.7]},
        }
        self.fail_create_box = False

    def create_box(self, origin, sizes, name, material):
        if self.fail_create_box:
            return None
        self.object_names.append(name)
        return _FakeBox(name)

    def create_region(self, pad_value, pad_type, name):
        self.object_names.append(name)
        return _FakeRegion(name)

    def get_object_faces(self, name):
        return list(self._centres[name].keys())

    def get_face_center(self, fid):
        for centres in self._centres.values():
            if fid in centres:
                return centres[fid]
        raise KeyError(fid)


class _FakeBoundary:
    def __init__(self, name, props):
        self.name = name
        self.props = props


class _FakeSkinOp:
    name = "skin_depth_mesh"


class _FakeMesh:
    def __init__(self):
        self.meshoperation_names = []
        self.assign_calls = []

    def assign_skin_depth(self, assignment, skin_depth, triangulation_max_length, layers_number, name):
        self.assign_calls.append(
            {"assignment": list(assignment), "skin_depth": skin_depth, "triangulation_max_length": triangulation_max_length, "layers_number": layers_number, "name": name}
        )
        self.meshoperation_names.append(name)
        return _FakeSkinOp()


class _FakeSweep:
    def __init__(self, freq):
        self.name = "Sweep"
        self.props = {"RangeType": "SinglePoints", "RangeStart": f"{freq}Hz", "RangeEnd": f"{freq}Hz"}


class _FakeSetup:
    def __init__(self, name):
        self.name = name
        self.props = {"Frequency": "60Hz", "MaximumPasses": 6, "MinimumPasses": 1, "PercentError": 1, "PercentRefinement": 30, "HasSweepSetup": False, "UseHighOrderShapeFunc": False}
        self.sweeps = []
        self.is_solved = False
        self.update_count = 0

    def update(self):
        self.update_count += 1
        return True

    def add_eddy_current_sweep(self, sweep_type, start_frequency, stop_frequency, step_size, units, clear, save_all_fields):
        if clear:
            self.sweeps = []
        sweep = _FakeSweep(start_frequency)
        self.sweeps.append(sweep)
        self.props["HasSweepSetup"] = True
        return sweep


class _FakeSolutionData:
    def __init__(self, freqs_mhz, values):
        self.primary_sweep_values = freqs_mhz
        self._values = values

    def get_expression_data(self, formula="real"):
        return [[float(v) for v in self.primary_sweep_values], [float(v) for v in self._values]]


class _FakePost:
    def __init__(self, app):
        self._app = app

    def available_report_quantities(self, report_category=None, display_type=None):
        return ["CoreLoss", "SolidLoss", "StrandedLoss", "StrandedLossAC", "StrandedLossR"]

    def get_solution_data(self, expressions=None, setup_sweep_name=None, report_category=None, context=None):
        if expressions == "CoreLoss":
            return _FakeSolutionData(self._app._freqs_mhz, [0.0] * len(self._app._freqs_hz))
        if expressions != "SolidLoss":
            return False
        app = self._app
        raw = app.raw_points()
        if "Sweep" in str(setup_sweep_name):
            freqs = [f for f in raw]
            vals_mw = [raw[f] * 1e3 for f in freqs]  # AEDT display unit mW
            return _FakeSolutionData([f / 1e6 for f in freqs], vals_mw)
        adaptive_f = app.setup.props_freq_hz()
        return _FakeSolutionData([adaptive_f / 1e6], [raw[adaptive_f] * 1e3])


class _FakeOdesktop:
    def __init__(self, app):
        self._app = app

    def GetMessages(self, project, design, level):
        return list(self._app.messages)


class _FakeDesktopClass:
    def __init__(self, pid):
        self.aedt_version_id = "2026.1"
        self.aedt_process_id = pid


class _FakeMaxwell3d:
    """Minimal PyAEDT Maxwell3d stand-in; records calls and optionally fails."""

    shared_pids: list[int] = []

    def __init__(self, project=None, design=None, solution_type=None, version=None, non_graphical=None, new_desktop=None, close_on_exit=None):
        self.project_name = Path(project).stem
        self.design_name = design
        self.solution_type = "AC Magnetic"  # AEDT 2026 R1 runtime alias
        self.design_type = "Maxwell 3D"
        self.project_file = Path(project)
        self.solution_type_arg = solution_type
        self.version = version
        self.non_graphical = non_graphical
        self.new_desktop = new_desktop
        self.close_on_exit = close_on_exit
        self.aedt_process_id = 4321
        self.desktop_class = _FakeDesktopClass(self.aedt_process_id)
        self.modeler = _FakeModeler()
        self.materials = _FakeMaterials()
        self.mesh = _FakeMesh()
        self.setups = []
        self.boundaries = []
        self.messages = []
        self.released = False
        self.odesktop = _FakeOdesktop(self)
        self.post = _FakePost(self)
        self._freqs_hz = []
        self._freqs_mhz = []
        self._losses_w = []
        self._adaptive_freq = None
        self._fake_loss_scale = 1.0
        self._skip_warning = False
        self.analyze_returns = True

        # instance-local proxy setup wrapper so props_freq_hz can access the app
        app = self

        class _SetupProxy(_FakeSetup):
            def props_freq_hz(self):
                return app._adaptive_freq

        self._setup_cls = _SetupProxy

    # -- model building ------------------------------------------------
    def assign_current(self, assignment, amplitude, phase, solid, swap_direction, name):
        b = _FakeBoundary(name, {"Faces": list(assignment), "Current": amplitude, "Phase": phase, "IsSolid": solid, "Point out of terminal": swap_direction})
        self.boundaries.append(b)
        return b

    def eddy_effects_on(self, assignment, enable_eddy_effects=True, enable_displacement_current=True):
        return True

    def create_setup(self, name, setup_type=None):
        setup = self._setup_cls(name)
        self.setups.append(setup)
        return setup

    def save_project(self):
        self.project_file.write_text("fake aedt", encoding="utf-8")
        return True

    # -- solve ---------------------------------------------------------
    def raw_points(self):
        out = {}
        for i, f in enumerate(self._freqs_hz):
            if self._losses_w[i] is None:
                continue
            out[f] = self._losses_w[i] * self._fake_loss_scale
        return out

    def analyze(self, setup, cores=4, use_auto_settings=False, blocking=True):
        st = self.setups[0]
        st.is_solved = bool(self.analyze_returns)
        self.messages = [
            f"Project: {self.project_name}, Design: {self.design_name} (AC Magnetic), [info]  Verify conduction path: Conduction path validate success.",
        ]
        if not st.is_solved:
            self.messages = [
                f"Project: {self.project_name}, Design: {self.design_name} (AC Magnetic), [error]  Illegal external terminal 'I_in': bad terminal.",
                "Project: X, [error]  Simulation completed with execution error on server: Local Machine.",
            ]
            return False
        if not self._skip_warning:
            self.messages.append("Project: X, [warning]  Adaptive Passes did not converge based on specified criteria.")
        self.messages.append("Project: X, [info]  Normal completion of simulation on server: Local Machine.")
        # write raw .sd results like AEDT does
        res_dir = self.project_file.with_suffix(".aedtresults") / f"{self.design_name}.results"
        res_dir.mkdir(parents=True, exist_ok=True)
        lines = []
        for f, p in self.raw_points().items():
            lines.append(f"{f:.14e} DL(0.00000000000000e+00)DL_R(0.00000000000000e+00)DL_AC(0.00000000000000e+00)SL({p:.14e})CL(0.00000000000000e+00)")
        (res_dir / "DV45_SOL8_PD0_V0.sd").write_text("\n".join(lines) + "\n", encoding="utf-8")
        # second .sd with an NSI line only (no losses) and an indexed pass/solution table
        adaptive_f = self._freqs_hz[-1]
        (res_dir / "DV45_SOL8_NFSP10_V9.sd").write_text(f"\n{adaptive_f:.14e} NSI({adaptive_f:.14e})\n", encoding="utf-8")
        idx_losses = [1.1 * p for p in self.raw_points().values()] + [0.9 * p for p in self.raw_points().values()]
        idx_lines = [
            f"{i + 1}.00000000000000e+00 DL(0.0)SL({p:.14e})CL(0.0)" for i, p in enumerate(idx_losses[:4])
        ]
        (res_dir / "DV45_SOL7_PD0_V0.sd").write_text("\n".join(idx_lines) + "\n", encoding="utf-8")
        # adaptive pass profile in the real AEDT 2026 R1 escaped-quote format
        prof = ["$begin 'Profile'", "Name='Adaptive Meshing'"]
        n = 65
        for i in range(1, 4):
            prof += [
                f"Name='Pass {i}'",
                "ProfileItem('adapt', 4, 0, 7, 0, 300268, 'I(1, 2, \\'Tetrahedra\\', %d, false)', true, true)" % n,
            ]
            n += 21
        prof += ["ProfileFootnote('I(1, 0, \\'Adaptive Passes converged\\')', 0)", "$end 'Profile'"]
        (res_dir / "DV45_S6_V0.profile").write_text("\n".join(prof), encoding="utf-8")
        return True

    def export_mesh_stats(self, setup, variations="", output_file=None):
        rows = []
        for name in (self.modeler.object_names or ["cu_block", "Region"]):
            tets = 262 if name == "Region" else 44
            rows.append(
                f"{name:>8} | {tets:>11}  |         2.83945  |         5.61249  |         5.16104  |"
                "        0.520833  |        2.08333  |         1.13636  |         0.54188  |"
            )
        text = (
            "Maxwell 3D Mesh Statistics\n"
            "  Project:           fake\n"
            "  Design:            EC_Block\n"
            "  Solution setup:    Setup_EC\n\n"
            "Total number of mesh elements: 306\n"
            "         |     Num Tets  | Min edge length  | Max edge length  | RMS edge length  |     Min tet vol  |     Max tet vol  |    Mean tet vol  |  Std Devn (vol)  |\n"
            + "\n".join(rows)
            + "\n"
        )
        Path(output_file).write_text(text, encoding="utf-8")
        return output_file

    @property
    def setup_sweeps_names(self):
        names = [self.setups[0].name]
        names.append(f"{self.setups[0].name} : LastAdaptive")
        if self.setups[0].sweeps:
            names.append(f"{self.setups[0].name} : Sweep")
        return names

    def release_desktop(self, close_projects=True, close_desktop=True):
        self.released = True
        return True


class _FakeProps(dict):
    def __init__(self, inst, initial):
        super().__init__(initial)
        self._inst = inst

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if key == "Frequency":
            m = math.nan
            s = str(value)
            for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz")):
                if s.endswith(unit):
                    m = float(s[: -len(unit)]) * scale
                    break
            inst = self._inst
            inst._freqs_hz = [m] if inst._adaptive_freq is None else sorted(set(inst._freqs_hz + [m]))
            if inst._adaptive_freq is None:
                inst._adaptive_freq = m
            inst._freqs_mhz = [f / 1e6 for f in inst._freqs_hz]
            # default placeholder losses until the test hook fills real values
            if not inst._losses_w:
                inst._losses_w = [1e-4] * len(inst._freqs_hz)


class _ConfiguredFake:
    """Fake that knows the requested loss curve (peak convention: P = 0.5*R_dc*F*I^2)."""

    losses: dict[float, float] = {}
    analyze_returns = True
    skip_warning = False
    loss_scale = 1.0

    @classmethod
    def Maxwell3d(cls, **kwargs):
        if cls.raise_on_init:
            raise RuntimeError(cls.raise_on_init)
        inst = _FakeMaxwell3d(**kwargs)
        inst._fake_loss_scale = cls.loss_scale
        inst._skip_warning = cls.skip_warning
        inst.analyze_returns = cls.analyze_returns
        inst.modeler.fail_create_box = cls.fail_create_box
        instances = cls._instances = getattr(cls, "_instances", [])
        instances.append(inst)
        original_create = inst.create_setup

        def create_setup(name, setup_type=None):
            st = original_create(name, setup_type)
            st.props = _FakeProps(inst, st.props)
            orig_add = st.add_eddy_current_sweep

            def add_sweep(sweep_type, start_frequency, stop_frequency, step_size, units, clear, save_all_fields):
                sw = orig_add(sweep_type, start_frequency, stop_frequency, step_size, units, clear, save_all_fields)
                if start_frequency not in inst._freqs_hz:
                    inst._freqs_hz = sorted(set(inst._freqs_hz + [float(start_frequency)]))
                    inst._freqs_mhz = [f / 1e6 for f in inst._freqs_hz]
                inst._losses_w = [cls.losses.get(float(f)) for f in inst._freqs_hz]
                return sw

            st.add_eddy_current_sweep = add_sweep  # type: ignore[method-assign]
            return st

        inst.create_setup = create_setup  # type: ignore[method-assign]
        return inst

    @classmethod
    def reset(cls):
        cls._instances = []
        cls.raise_on_init = None
        cls.fail_create_box = False
        cls.analyze_returns = True
        cls.skip_warning = False
        cls.loss_scale = 1.0


def _analytic_losses(model, freqs):
    out = {}
    for f in freqs:
        total = 0.0
        for c in model.conductors:
            ref = lb.analytic_point(
                f,
                length_m=c.size_mm[0] * 1e-3,
                width_m=c.size_mm[1] * 1e-3,
                thickness_m=c.size_mm[2] * 1e-3,
                sigma_s_per_m=model.sigma_s_per_m,
                condition=model.matching_reference,
                current_a=c.current_a,
            )
            total += ref["predicted_loss_w_peak_1a"]
        out[float(f)] = total
    return out


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------
class TestAnalytic(unittest.TestCase):
    def test_dc_resistance(self):
        r_dc = lb.dc_resistance_ohm(0.02, 0.005, 0.0005, 58e6)
        self.assertAlmostEqual(r_dc, 0.02 / (58e6 * 0.005 * 0.0005), places=15)
        self.assertAlmostEqual(r_dc * 1e3, 0.13793103448, places=8)  # mOhm
        with self.assertRaises(ValueError):
            lb.dc_resistance_ohm(0.02, 0.0, 0.0005, 58e6)
        with self.assertRaises(ValueError):
            lb.dc_resistance_ohm(0.02, 0.005, 0.0005, float("nan"))

    def test_skin_depth(self):
        self.assertAlmostEqual(lb.skin_depth_m(1e5, 58e6) * 1e3, 0.208981, places=5)
        self.assertAlmostEqual(lb.skin_depth_m(4e5, 58e6) * 1e3, 0.104490, places=5)
        # delta scales as 1/sqrt(f)
        self.assertAlmostEqual(lb.skin_depth_m(4e5, 58e6) / lb.skin_depth_m(1e5, 58e6), 0.5, places=9)

    def test_slab_field_factors_two_boundary_conditions(self):
        t, sig = 0.5e-3, 58e6
        iso_100k = lb.slab_field_factor(1e5, t, sig, condition="isolated_two_sided")
        single_100k = lb.slab_field_factor(1e5, t, sig, condition="single_sided_dowell_m1")
        self.assertAlmostEqual(iso_100k, 1.1689411, places=6)
        self.assertAlmostEqual(single_100k, 2.3552286, places=5)
        iso_400k = lb.slab_field_factor(4e5, t, sig, condition="isolated_two_sided")
        self.assertAlmostEqual(iso_400k, single_100k, places=6)  # t/delta doubles -> iso(400k)=single(100k)
        self.assertAlmostEqual(lb.slab_field_factor(1e3, t, sig, condition="isolated_two_sided"), 1.0000182, places=6)
        self.assertAlmostEqual(lb.slab_field_factor(1e3, t, sig, condition="single_sided_dowell_m1"), 1.000287, places=5)
        # high-frequency limits: t/(2*delta) isolated, t/delta single-sided
        for f in (1e6, 4e6):
            delta = lb.skin_depth_m(f, sig)
            self.assertAlmostEqual(lb.slab_field_factor(f, t, sig, condition="isolated_two_sided") / (t / (2 * delta)), 1.0, places=2)
            self.assertAlmostEqual(lb.slab_field_factor(f, t, sig, condition="single_sided_dowell_m1") / (t / delta), 1.0, places=2)
        with self.assertRaises(ValueError):
            lb.slab_field_factor(1e5, t, sig, condition="unknown")

    def test_loss_to_resistance_conventions(self):
        p, i = 8.0e-5, 1.0
        self.assertAlmostEqual(lb.loss_to_resistance_ohm(p, i, convention="peak"), 1.6e-4)
        self.assertAlmostEqual(lb.loss_to_resistance_ohm(p, i, convention="rms"), 8.0e-5)
        self.assertAlmostEqual(lb.loss_to_resistance_ohm(p, 2.0, convention="peak"), 4.0e-5)
        with self.assertRaises(ValueError):
            lb.loss_to_resistance_ohm(p, i, convention="bogus")
        with self.assertRaises(ValueError):
            lb.loss_to_resistance_ohm(-1.0, i)

    def test_relative_error(self):
        self.assertAlmostEqual(lb.relative_error_pct(1.1, 1.0), 10.0)
        self.assertAlmostEqual(lb.relative_error_pct(0.9, 1.0), -10.0)

    def test_analytic_point(self):
        pt = lb.analytic_point(1e5, length_m=0.02, width_m=0.005, thickness_m=0.0005, sigma_s_per_m=58e6, condition="isolated_two_sided")
        self.assertAlmostEqual(pt["r_dc_ohm"], 1.3793103448e-4, places=12)
        self.assertAlmostEqual(pt["r_ac_ohm"], 1.3793103448e-4 * 1.1689411, places=10)
        self.assertAlmostEqual(pt["predicted_loss_w_peak_1a"], 0.5 * pt["r_ac_ohm"], places=12)
        self.assertAlmostEqual(pt["thickness_over_skin_depth"], 2.3925657, places=5)


class TestSpecs(unittest.TestCase):
    def test_single_block_model(self):
        m = lb.single_block_model()
        self.assertEqual(m.benchmark_id, lb.MODEL_A_ID)
        self.assertEqual(len(m.conductors), 1)
        c = m.conductors[0]
        self.assertEqual(c.name, "cu_block")
        self.assertEqual(c.size_mm, (20.0, 5.0, 0.5))
        self.assertEqual(c.current_direction, "+x")
        self.assertEqual(c.current_a, 1.0)
        self.assertEqual(m.sigma_s_per_m, 58e6)
        self.assertEqual(m.matching_reference, "isolated_two_sided")
        self.assertEqual(m.trailing_reference, "single_sided_dowell_m1")
        d = m.to_dict()
        json.dumps(d)
        self.assertEqual(d["conductors"][0]["size_mm"], [20.0, 5.0, 0.5])

    def test_two_foil_model(self):
        m = lb.two_foil_model(gap_mm=0.2, foil_thickness_mm=0.5)
        self.assertEqual(m.benchmark_id, lb.MODEL_B_ID)
        self.assertEqual(len(m.conductors), 2)
        f1, f2 = m.conductors
        self.assertEqual(f1.origin_mm, (0.0, 0.0, 0.0))
        self.assertAlmostEqual(f2.origin_mm[2], 0.7)
        self.assertEqual((f1.current_direction, f2.current_direction), ("+x", "-x"))
        self.assertEqual(f1.current_a, f2.current_a)
        self.assertEqual(m.matching_reference, "single_sided_dowell_m1")
        with self.assertRaises(ValueError):
            lb.two_foil_model(gap_mm=0.0)

    def test_conductor_validation(self):
        with self.assertRaises(ValueError):
            lb.ConductorSpec(name="Region", origin_mm=(0, 0, 0), size_mm=(1, 1, 1))
        with self.assertRaises(ValueError):
            lb.ConductorSpec(name="a", origin_mm=(0, 0, 0), size_mm=(1, 0, 1))
        with self.assertRaises(ValueError):
            lb.ConductorSpec(name="a", origin_mm=(0, 0, 0), size_mm=(1, 1, 1), current_direction="+z")
        with self.assertRaises(ValueError):
            lb.ConductorSpec(name="a", origin_mm=(0, 0, 0), size_mm=(1, 1, 1), current_a=-1.0)

    def test_setup_validation_and_sweep_points(self):
        s = lb.SetupSpec()
        self.assertEqual(s.frequencies_hz, (1e3, 1e4, 1e5, 4e5))
        self.assertEqual(s.adaptive_frequency_hz, 4e5)
        self.assertEqual(s.sweep_frequencies_hz(), (1e3, 1e4, 1e5))
        self.assertEqual(s.setup_name, "Setup_EC")
        for bad in (
            {"frequencies_hz": (1e3, 1e3)},
            {"frequencies_hz": (1e3, 1e5), "adaptive_frequency_hz": 4e5},
            {"frequencies_hz": (0.0, 1e5), "adaptive_frequency_hz": 1e5},
            {"maximum_passes": 0},
            {"maximum_passes": 4, "minimum_passes": 5},
            {"percent_error": 0.0},
            {"percent_error": 51.0},
            {"percent_refinement": 101.0},
            {"solution_type": "Magnetostatic"},
            {"aedt_version": "2026"},
            {"cores": 0},
            {"skin_layers": 0},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    lb.SetupSpec(**bad)

    def test_single_point_setup_has_no_sweep(self):
        s = lb.SetupSpec(frequencies_hz=(1e5,), adaptive_frequency_hz=1e5)
        self.assertEqual(s.sweep_frequencies_hz(), ())


class TestParsers(unittest.TestCase):
    def test_parse_sd_solid_loss(self):
        text = (
            "\n1.00000000000000e+05 DL(0.00000000000000e+00)DL_R(0.00000000000000e+00)DL_AC(0.00000000000000e+00)"
            "SL(7.72620116100000e-05)CL(0.00000000000000e+00)\n"
            "\n1.00000000000000e+05 NSI(1.00000000000000e+05)\n"
        )
        entries = lb.parse_sd_solid_loss(text)
        self.assertEqual(len(entries), 1)
        self.assertAlmostEqual(entries[0]["frequency_hz"], 1e5)
        self.assertAlmostEqual(entries[0]["solid_loss_w"], 7.726201161e-5, places=15)
        self.assertEqual(entries[0]["dielectric_loss_w"], 0.0)
        self.assertEqual(entries[0]["core_loss_w"], 0.0)
        self.assertEqual(lb.parse_sd_solid_loss("garbage\n1.0 NSI(1.0)\n"), [])
        self.assertEqual(lb.parse_sd_solid_loss("1.0 SL(notanumber)\n"), [])

    def test_parse_mesh_stats(self):
        text = (
            "Maxwell 3D Mesh Statistics\n  Project: probe_a4\n\nTotal number of mesh elements: 306\n"
            "         |     Num Tets  | Min edge length  | Max edge length  | RMS edge length  |     Min tet vol  |     Max tet vol  |    Mean tet vol  |  Std Devn (vol)  |\n"
            "cu_block |           44  |         2.83945  |         5.61249  |         5.16104  |        0.520833  |        2.08333  |         1.13636  |         0.54188  |\n"
            "  Region |          262  |         3.94724  |         13.1244  |         7.68968  |            1.25  |        75.8032  |         16.0305  |         12.9879  |\n\n |\n"
        )
        stats = lb.parse_mesh_stats(text)
        self.assertEqual(stats["total_mesh_elements"], 306)
        self.assertEqual(stats["objects"]["cu_block"]["num_tets"], 44)
        self.assertEqual(stats["objects"]["Region"]["num_tets"], 262)
        self.assertAlmostEqual(stats["objects"]["cu_block"]["min_edge_length"], 2.83945)
        self.assertEqual(lb.parse_mesh_stats("")["total_mesh_elements"], None)

    def test_parse_adaptive_passes(self):
        # Single-quote form is what AEDT 2026 R1 writes in *.profile; doubled quotes also parse.
        prof = (
            "Name='Adaptive Meshing'\nName='Pass 1'\n"
            "ProfileItem('Matrix Solve', 0, 0, 0, 0, 156, \"I(4, 1, 'Type', 'DCS', 2, 'Cores', 4, false)\", true, true)\n"
            "ProfileItem('adapt', 0, 0, 0, 0, 172572, \"I(1, 2, 'Tetrahedra', 65, false)\", true, true)\n"
            "Name='Pass 2'\n"
            "ProfileItem('Adaptive Refine', 0, 0, 0, 0, 19244, \"I(1, 2, 'Tetrahedra', 83, false)\", true, true)\n"
            "Name='Pass 3'\n"
            "ProfileItem('Adaptive Refine', 0, 0, 0, 0, 18924, \"I(1, 2, 'Tetrahedra', 106, false)\", true, true)\n"
        )
        self.assertEqual(lb.parse_adaptive_passes(prof), [{"pass": 1, "tetrahedra": 65}, {"pass": 2, "tetrahedra": 83}, {"pass": 3, "tetrahedra": 106}])
        self.assertEqual(lb.parse_adaptive_passes("nothing"), [])

    def test_extract_raw_loss_points_dedup_and_filter(self):
        entries = [
            {"frequency_hz": 1e5, "solid_loss_w": 7.7e-5, "source_file": "a.sd"},
            {"frequency_hz": 1e5, "solid_loss_w": 7.7e-5, "source_file": "b.sd"},
            {"frequency_hz": 4e5, "solid_loss_w": 1.6e-4, "source_file": "a.sd"},
            {"frequency_hz": 12345.0, "solid_loss_w": 9.0e-5, "source_file": "a.sd"},
        ]
        pts, notes = lb.extract_raw_loss_points(entries, (1e5, 4e5))
        self.assertEqual([p["frequency_hz"] for p in pts], [1e5, 4e5])
        self.assertEqual(pts[0]["duplicate_count"], 2)
        self.assertTrue(pts[0]["consistent"])
        self.assertEqual(pts[0]["sources"], ["a.sd", "b.sd"])
        self.assertTrue(any("unrequested" in n for n in notes))
        bad, bad_notes = lb.extract_raw_loss_points(
            [{"frequency_hz": 1e5, "solid_loss_w": 1.0, "source_file": "a"}, {"frequency_hz": 1e5, "solid_loss_w": 2.0, "source_file": "b"}], (1e5,)
        )
        self.assertFalse(bad[0]["consistent"])
        self.assertTrue(any("inconsistent" in n for n in bad_notes))
        self.assertEqual(lb.extract_raw_loss_points([], (1e5,)), ([], []))


class TestCleanup(unittest.TestCase):
    def test_safe_cleanup_records_manifest_and_deletes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = root / "maxwell_live_20260101_000000"
            (wd / "proj.aedtresults" / "sub").mkdir(parents=True)
            (wd / "proj.aedt").write_bytes(b"aedt-bytes")
            (wd / "proj.aedtresults" / "sub" / "res.sd").write_bytes(b"12345")
            manifest = lb.safe_cleanup_workdir(wd, allowed_root=root)
            self.assertTrue(manifest["removed"])
            self.assertFalse(wd.exists())
            self.assertEqual(manifest["deleted_file_count"], 2)
            self.assertEqual(manifest["total_bytes_deleted"], len(b"aedt-bytes") + 5)
            by_rel = {f["relative_path"]: f for f in manifest["deleted_files"]}
            self.assertEqual(by_rel["proj.aedt"]["sha256"], hashlib.sha256(b"aedt-bytes").hexdigest())
            self.assertEqual(by_rel["proj.aedtresults/sub/res.sd"]["size_bytes"], 5)
            self.assertIn("proj.aedtresults/sub", manifest["deleted_dirs"])

    def test_safe_cleanup_refuses_unsafe_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                lb.safe_cleanup_workdir(root, allowed_root=root)
            other = root / "not_maxwell_live_x"
            other.mkdir()
            with self.assertRaises(ValueError):
                lb.safe_cleanup_workdir(other, allowed_root=root)
            nested = root / "maxwell_live_parent" / "child"
            nested.mkdir(parents=True)
            with self.assertRaises(ValueError):
                lb.safe_cleanup_workdir(nested, allowed_root=root)
            self.assertTrue(other.exists())
            self.assertTrue(nested.exists())

    def test_safe_cleanup_missing_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "maxwell_live_missing"
            manifest = lb.safe_cleanup_workdir(missing, allowed_root=root)
            self.assertTrue(manifest["removed"])
            self.assertEqual(manifest["deleted_file_count"], 0)
            self.assertFalse(manifest["existed_before_cleanup"])


class TestLiveGlueWithFakeModule(unittest.TestCase):
    def setUp(self):
        _ConfiguredFake.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workdir = self.root / "maxwell_live_offline"
        self.workdir.mkdir()
        self.model_a = lb.single_block_model()
        self.setup_a = lb.SetupSpec()
        self.losses_a = _analytic_losses(self.model_a, self.setup_a.frequencies_hz)
        _ConfiguredFake.losses = dict(self.losses_a)
        _ConfiguredFake.skip_warning = True  # converged run by default in the fake

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, model, setup, fake=None):
        fake = fake or _ConfiguredFake
        project = self.workdir / f"{model.benchmark_id}.aedt"
        with mock.patch.object(lb, "ansysedt_pids", return_value=[]):
            live = lb.run_live_model(model, setup, project, aedt_module=fake, echo=False, wait_after_release_s=0.0)
        return live

    def test_model_a_success_is_verified_live(self):
        live = self._run(self.model_a, self.setup_a)
        self.assertEqual(live["status"], lb.STATUS_VERIFIED_LIVE)
        self.assertEqual(live["launch"]["solution_type_runtime"], "AC Magnetic")
        self.assertTrue(live["solve"]["is_solved"])
        self.assertTrue(live["launch"]["ok"])
        self.assertEqual(live["eddy_effects"]["enable_eddy_effects"], True)
        self.assertEqual(live["eddy_effects"]["enable_displacement_current"], False)
        # boundary directions: inlet at x=0 swap False, outlet at x=20 swap True
        b = live["boundaries"][0]
        self.assertEqual(b["inlet_face"]["swap_direction"], False)
        self.assertEqual(b["outlet_face"]["swap_direction"], True)
        self.assertEqual(b["inlet_face"]["props"]["Faces"], [10])
        self.assertEqual(b["outlet_face"]["props"]["Faces"], [12])
        self.assertEqual(b["inlet_face"]["props"]["Current"], "1A")
        # region zero padding along +/-X
        self.assertEqual(live["geometry"]["air_region"]["pad_mm_plus_minus_x"], 0.0)
        # mesh op recorded
        self.assertEqual(live["mesh_operations"]["skin_depth_mesh"]["requested"]["skin_depth_mm"], 0.105)
        # 3 discrete sweep points + adaptive 400 kHz
        self.assertEqual([s["frequency_hz"] for s in live["setup"]["sweep_subranges_added"]], [1e3, 1e4, 1e5])
        self.assertEqual(live["setup"]["props"]["Frequency"], "400kHz")
        self.assertTrue(live["release"]["returned"])
        self.assertTrue(live["launch"]["ok"])

        rec = lb.build_compact_record(self.model_a, self.setup_a, live)
        self.assertEqual(rec["status"], lb.STATUS_VERIFIED_LIVE)
        self.assertTrue(rec["verified_live"])
        self.assertEqual(rec["failed_postchecks"], [])
        self.assertEqual(lb.validate_result_record(rec), [])
        self.assertEqual(rec["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(rec["source_tier"], "L3_MAXWELL_3D_LIVE")
        self.assertEqual(len(rec["results"]), 4)
        for r in rec["results"]:
            self.assertAlmostEqual(r["error_vs_matching_analytic_pct"], 0.0, places=6)
            self.assertAlmostEqual(r["r_ac_total_ohm"], 2 * r["raw_solid_loss_w"], places=15)
        self.assertGreater(rec["results"][-1]["r_ac_over_r_dc_total"], rec["results"][0]["r_ac_over_r_dc_total"])
        # PyAEDT mW vs raw W cross-check
        cc = rec["raw_extraction"]["pyaedt_vs_raw_unit_crosscheck"]
        self.assertTrue(cc["available"])
        self.assertTrue(cc["consistent"])
        self.assertAlmostEqual(cc["inferred_display_unit_scale_to_watt"], 1e-3, places=12)
        self.assertEqual(cc["inferred_pyaedt_display_unit"], "mW")
        # JSON serializable
        json.dumps(rec)
        # mesh / convergence recorded
        self.assertEqual(rec["mesh_and_convergence"]["statistics"]["total_mesh_elements"], 306)
        self.assertEqual(rec["mesh_and_convergence"]["statistics"]["objects"]["cu_block"]["num_tets"], 44)
        self.assertEqual(len(rec["mesh_and_convergence"]["adaptive_passes"]), 3)
        self.assertEqual(rec["mesh_and_convergence"]["adaptive_passes"][-1]["tetrahedra"], 107)
        self.assertTrue(rec["mesh_and_convergence"]["profile_converged_footnote"])
        self.assertEqual(rec["raw_extraction"]["raw_points"][0]["sources"], ["EC_Block.results/DV45_SOL8_PD0_V0.sd"])
        # indexed (pass/solution-indexed) .sd table is kept verbatim but excluded from R_ac points
        self.assertEqual(rec["raw_extraction"]["notes"], [])
        self.assertEqual(len(rec["raw_extraction"]["indexed_loss_table_entries"]), 4)
        self.assertEqual({e["source_file"] for e in rec["raw_extraction"]["indexed_loss_table_entries"]}, {"EC_Block.results/DV45_SOL7_PD0_V0.sd"})
        self.assertEqual(rec["postchecks"]["adaptive_mesh_converged"]["profile_converged_footnote"], True)

    def test_model_b_two_foils_offsets_and_opposite_currents(self):
        model_b = lb.two_foil_model()
        setup_b = lb.SetupSpec(frequencies_hz=(1e5, 4e5), adaptive_frequency_hz=4e5)
        _ConfiguredFake.losses = _analytic_losses(model_b, setup_b.frequencies_hz)
        live = self._run(model_b, setup_b)
        self.assertEqual(len(live["boundaries"]), 2)
        b1, b2 = live["boundaries"]
        # foil 1 (+x): inlet x=0, outlet x=20 ; foil 2 (-x): inlet x=20, outlet x=0
        self.assertEqual(b1["current_direction"], "+x")
        self.assertEqual(b1["inlet_face"]["props"]["Faces"], [1])
        self.assertEqual(b1["outlet_face"]["props"]["Faces"], [2])
        self.assertEqual(b2["current_direction"], "-x")
        self.assertEqual(b2["inlet_face"]["props"]["Faces"], [2])
        self.assertEqual(b2["outlet_face"]["props"]["Faces"], [1])
        self.assertEqual(live["design_name"], "EC_TwoFoil")
        rec = lb.build_compact_record(model_b, setup_b, live)
        self.assertEqual(rec["status"], lb.STATUS_VERIFIED_LIVE, rec["failed_postchecks"])
        self.assertEqual(lb.validate_result_record(rec), [])
        for r in rec["results"]:
            self.assertAlmostEqual(r["r_ac_total_ohm"], 2 * r["raw_solid_loss_w"], places=15)
            self.assertAlmostEqual(r["r_ac_per_foil_ohm"], r["r_ac_total_ohm"] / 2, places=15)
            self.assertAlmostEqual(r["error_vs_matching_analytic_pct"], 0.0, places=6)
            self.assertGreater(r["analytic_matching"]["field_factor_r_ac_over_r_dc"], r["analytic_alternative_other_field_boundary"]["field_factor_r_ac_over_r_dc"])

    def test_nonconverged_adaptive_warning_is_unverified_live(self):
        _ConfiguredFake.skip_warning = False  # fake AEDT emits the real non-convergence warning
        live = self._run(self.model_a, self.setup_a)
        self.assertTrue(live["solve"]["is_solved"])  # a non-converged adaptive run is still "solved"
        self.assertTrue(any("Adaptive Passes did not converge" in m for m in live["aedt_messages"]))
        rec = lb.build_compact_record(self.model_a, self.setup_a, live)
        self.assertEqual(rec["status"], lb.STATUS_UNVERIFIED_LIVE)
        self.assertFalse(rec["verified_live"])
        self.assertIn("adaptive_mesh_converged", rec["failed_postchecks"])
        self.assertTrue(rec["mesh_and_convergence"]["adaptive_converged_warning_present"])
        self.assertEqual(lb.validate_result_record(rec), [])

    def test_rms_double_counting_fails_low_frequency_check(self):
        # Wrongly treating the raw loss as RMS-scaled halves R_ac -> low-frequency check fails.
        _ConfiguredFake.losses = {f: 0.5 * p for f, p in self.losses_a.items()}
        live = self._run(self.model_a, self.setup_a)
        rec = lb.build_compact_record(self.model_a, self.setup_a, live)
        self.assertEqual(rec["status"], lb.STATUS_UNVERIFIED_LIVE)
        self.assertIn("low_frequency_dc_scale_consistency", rec["failed_postchecks"])
        self.assertFalse(rec["verified_live"])

    def test_missing_frequency_is_unverified_not_verified(self):
        _ConfiguredFake.losses = {f: p for f, p in self.losses_a.items() if f != 1e4}
        live = self._run(self.model_a, self.setup_a)
        rec = lb.build_compact_record(self.model_a, self.setup_a, live)
        self.assertEqual(rec["status"], lb.STATUS_UNVERIFIED_LIVE)
        self.assertIn("raw_loss_points_complete", rec["failed_postchecks"])
        self.assertEqual([r["frequency_hz"] for r in rec["results"]], [1e3, 1e5, 4e5])

    def test_launch_exception_records_failed_and_no_desktop(self):
        class _Raising:
            __version__ = "1.9.0-fake"

            @staticmethod
            def Maxwell3d(**kwargs):
                raise RuntimeError("license checkout failed: no Maxwell license")

        live = self._run(self.model_a, self.setup_a, fake=_Raising)
        self.assertEqual(live["status"], lb.STATUS_FAILED)
        self.assertIn("license checkout failed", live["error"])
        self.assertFalse(live["launch"].get("ok", False))
        rec = lb.build_compact_record(self.model_a, self.setup_a, live)
        self.assertEqual(rec["status"], lb.STATUS_FAILED)
        self.assertFalse(rec["verified_live"])
        self.assertEqual(lb.validate_result_record(rec), [])
        self.assertTrue(rec["status_reason"].startswith("No completed solve"))
        self.assertEqual(rec["results"], [])
        self.assertIn("solve_completed", rec["failed_postchecks"])
        self.assertEqual(rec["solve"]["error"], live["error"])

    def test_build_failure_releases_desktop_in_finally(self):
        _ConfiguredFake.fail_create_box = True
        live = self._run(self.model_a, self.setup_a)
        self.assertIn("create_box returned a falsy result", live["error"])
        self.assertEqual(live["status"], lb.STATUS_FAILED)
        inst = _ConfiguredFake._instances[-1]
        self.assertTrue(inst.released)
        self.assertTrue(live["release"]["returned"])
        self.assertTrue(live["release"]["owned_pid_gone"])
        rec = lb.build_compact_record(self.model_a, self.setup_a, live)
        self.assertEqual(rec["status"], lb.STATUS_FAILED)
        self.assertFalse(rec["verified_live"])
        self.assertEqual(lb.validate_result_record(rec), [])

    def test_solver_error_terminal_message_fails_postcheck(self):
        # Reproduces the real AEDT error seen for terminals not on the region boundary.
        _ConfiguredFake.analyze_returns = False
        live = self._run(self.model_a, self.setup_a)
        self.assertEqual(live["status"], lb.STATUS_FAILED)
        self.assertFalse(live["solve"]["is_solved"])
        self.assertTrue(any("Illegal external terminal" in m for m in live["aedt_messages"]))
        rec = lb.build_compact_record(self.model_a, self.setup_a, live)
        self.assertEqual(rec["status"], lb.STATUS_FAILED)
        self.assertFalse(rec["verified_live"])
        self.assertIn("solve_completed", rec["failed_postchecks"])
        self.assertEqual(lb.validate_result_record(rec), [])

    def test_project_overwrite_guard_via_cli_parser(self):
        parser = lb.build_parser()
        args = parser.parse_args(["--model", "A", "--freqs", "1000,10000,100000,400000", "--adaptive-freq", "400000", "--cleanup"])
        self.assertEqual(args.model, "A")
        self.assertEqual(args.freqs, (1000.0, 10000.0, 100000.0, 400000.0))
        self.assertTrue(args.cleanup)
        with self.assertRaises(SystemExit):
            parser.parse_args(["--model", "C"])


class TestSchemaValidation(unittest.TestCase):
    def _minimal_valid(self):
        model = lb.single_block_model()
        setup = lb.SetupSpec(frequencies_hz=(1e5,), adaptive_frequency_hz=1e5)
        loss = _analytic_losses(model, (1e5,))[1e5]
        live = {
            "benchmark_id": model.benchmark_id,
            "launch": {"aedt_version_id": "2026.1", "solution_type_runtime": "AC Magnetic", "design_type": "Maxwell 3D", "project_name": "p", "design_name": "EC_Block", "aedt_process_id": 1},
            "material": {},
            "geometry": {},
            "boundaries": [],
            "eddy_effects": {},
            "mesh_operations": {},
            "setup": {"props": {"Frequency": "100kHz"}, "sweep_subranges_added": [], "sweeps_readback": []},
            "solve": {"attempted": True, "analyze_returned": True, "is_solved": True, "solve_s": 1.0, "cores": 4},
            "aedt_messages": ["[info] Normal completion of simulation on server: Local Machine."],
            "mesh": {"statistics": {"total_mesh_elements": 100, "objects": {"cu_block": {"num_tets": 10}}}, "statistics_text": "x", "adaptive_passes": [{"pass": 1, "tetrahedra": 65}]},
            "report_quantities": {},
            "pyaedt_solution_data": [{"available": True, "expression": "SolidLoss", "setup_sweep_name": "Setup_EC : LastAdaptive", "values": [[0.1], [loss * 1e3]]}],
            "sd_entries": [{"frequency_hz": 1e5, "solid_loss_w": loss, "source_file": "x.sd"}],
            "sd_files": [],
            "status": lb.STATUS_VERIFIED_LIVE,
        }
        rec = lb.build_compact_record(model, setup, live)
        rec["raw_cleanup"] = {"status": "pending"}
        return rec

    def test_minimal_valid_record(self):
        rec = self._minimal_valid()
        self.assertEqual(lb.validate_result_record(rec), [])
        # Single point at 100 kHz: the <=10 kHz DC-scale check is recorded as not applicable.
        check = rec["postchecks"]["low_frequency_dc_scale_consistency"]
        self.assertFalse(check["applicable"])
        self.assertTrue(check["passed"])
        self.assertEqual(rec["failed_postchecks"], [])
        self.assertEqual(rec["status"], lb.STATUS_VERIFIED_LIVE)
        self.assertEqual(len(rec["results"]), 1)
        self.assertAlmostEqual(rec["results"][0]["error_vs_matching_analytic_pct"], 0.0, places=6)

    def test_validate_detects_violations(self):
        rec = self._minimal_valid()
        bad = json.loads(json.dumps(rec))
        bad["status"] = lb.STATUS_VERIFIED_LIVE
        bad["verified_live"] = True
        bad["postchecks"]["solve_completed"]["passed"] = False
        self.assertTrue(any("VERIFIED_LIVE" in p for p in lb.validate_result_record(bad)))
        bad2 = json.loads(json.dumps(rec))
        del bad2["results"]
        self.assertTrue(any("results" in p for p in lb.validate_result_record(bad2)))
        bad3 = json.loads(json.dumps(rec))
        bad3["hardware_release_status"] = "RELEASED"
        self.assertTrue(any("hardware_release_status" in p for p in lb.validate_result_record(bad3)))
        bad4 = json.loads(json.dumps(rec))
        bad4["status"] = lb.STATUS_UNVERIFIED_LIVE  # verified_live still True -> inconsistent
        self.assertTrue(any("verified_live" in p for p in lb.validate_result_record(bad4)))
        bad5 = json.loads(json.dumps(rec))
        bad5["status"] = "SOLVED"
        self.assertTrue(any("status" in p for p in lb.validate_result_record(bad5)))
        bad6 = json.loads(json.dumps(rec))
        bad6["results"][0]["r_ac_total_ohm"] = -1.0
        self.assertTrue(any("positive" in p for p in lb.validate_result_record(bad6)))
        # inconsistent postcheck failing while VERIFIED
        bad7 = json.loads(json.dumps(rec))
        bad7["results"] = []
        bad7["solve"]["is_solved"] = False
        bad7["status"] = lb.STATUS_VERIFIED_LIVE
        bad7["verified_live"] = True
        self.assertTrue(any("is_solved" in p for p in lb.validate_result_record(bad7)))


class TestImportHygiene(unittest.TestCase):
    def test_import_does_not_import_pyaedt_or_start_aedt(self):
        code = (
            "import sys; import planarmag.solvers.maxwell.live_benchmark as lb; "
            "assert 'ansys.aedt.core' not in sys.modules, 'live_benchmark import pulled in ansys.aedt.core'; "
            "assert 'Maxwell3d' not in vars(lb), 'Maxwell3d must not be a module global'; print('ok')"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
        self.assertIn("ok", proc.stdout)

    def test_default_artifacts_root_is_repo_relative(self):
        self.assertEqual(lb.DEFAULT_ARTIFACT_REL.as_posix(), "artifacts/maxwell_v012")
        self.assertTrue((ROOT / "src" / "planarmag").is_dir())


if __name__ == "__main__":
    unittest.main()
