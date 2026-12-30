"""Tests for the Studio V1 via design / screening engine (offline L0/L1).

All tests are offline: no solver (FEMM / Maxwell / PLECS), no RPC, no EDA and
no network are invoked.  Existing evidence files are only read (and their
SHA-256 hashes are checked unchanged).  Temporary directories, when used, live
outside the repository (system temp).  Hardware is always NOT_RELEASED.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from planarmag.analytical.conductor import (
    copper_resistivity,
    parallel_via_loss,
    skin_depth,
    via_barrel_area,
    via_dc_resistance,
)
from planarmag.core.constants import COPPER_RHO_20_OHM_M, MU_0_H_PER_M
from planarmag.geometry.via_array import (
    ViaArraySpec,
    array_bounding_box,
    check_via_layout,
    generate_via_array,
)
from planarmag.optimization.sharing_budget import sharing_factor as currents_sharing_factor
from planarmag.studio import via_designer as vd

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "studio" / "via_designer.py"
DEMO_PROJECT_PATH = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
SIGMA_58 = 58.0e6
D_300 = 0.30e-3
T_25 = 25e-6
L_1600 = 1.6e-3
ALPHA_CU = 0.00393
FORBIDDEN_IMPORT_ROOTS = {
    "requests",
    "urllib",
    "http",
    "socket",
    "pyfemm",
    "win32com",
    "subprocess",
    "ctypes",
    "anthropic",
    "openai",
    "ansys",
    "pyaedt",
    "aedt",
    "plecs",
    "femm",
}
REQUIRED_TOP_LEVEL = {
    "ok",
    "status",
    "candidates",
    "selected",
    "checks",
    "warnings",
    "assumptions",
    "existing_evidence",
    "hardware",
}


def barrel_area(d: float = D_300, t: float = T_25) -> float:
    return math.pi * t * (d + t)


def r_dc_ref(d: float = D_300, t: float = T_25, length: float = L_1600, temp_c: float = 20.0, sigma: float = SIGMA_58, alpha: float = ALPHA_CU) -> float:
    rho20 = 1.0 / sigma
    rho = rho20 * (1.0 + alpha * (temp_c - 20.0))
    return rho * length / barrel_area(d, t)


def rho_ref(temp_c: float = 20.0, sigma: float = SIGMA_58, alpha: float = ALPHA_CU) -> float:
    return (1.0 / sigma) * (1.0 + alpha * (temp_c - 20.0))


def make_project(vias_overrides: dict | None = None, project_overrides: dict | None = None) -> dict:
    project: dict = {
        "id": "TEST-VIA-PROJECT",
        "frequency_hz": 200000.0,
        "max_temp_c": 100.0,
        "constraints": {"j_max_a_mm2": 20.0},
        "winding": {"layers": 4, "foil_thickness_m": 70e-6},
        "vias": {
            "count": 6,
            "type": "through",
            "finished_diameter_m": D_300,
            "plating_m": T_25,
            "length_m": L_1600,
            "sigma_s_m": SIGMA_58,
            "pitch_m": 1.0e-3,
            "arrangement": "rect",
            "layers": "1-4",
            "allow_direct_copper": True,
            "location_preference": "near_core_leg",
        },
    }
    if vias_overrides:
        project["vias"].update(vias_overrides)
    if project_overrides:
        for key, value in project_overrides.items():
            if isinstance(value, dict) and isinstance(project.get(key), dict):
                project[key] = {**project[key], **value}
            else:
                project[key] = value
    return project


def run(project: dict, **options: object) -> dict:
    opts: dict = {"include_evidence": False, "temperature_c": 20.0, "search": False}
    opts.update(options)
    return vd.design_vias(project, opts)


def check_by_id(result: dict, cid: str) -> dict:
    for item in result["checks"]:
        if item["id"] == cid:
            return item
    raise AssertionError(f"check {cid!r} not found")


class ViaDesignerJsonMixin(unittest.TestCase):
    def assert_json_roundtrip(self, obj: object) -> str:
        text = json.dumps(obj, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(text), obj)
        return text


class SingleViaPhysicsTests(ViaDesignerJsonMixin):
    def test_single_via_hand_calculation_and_0432_mohm_note(self) -> None:
        project = make_project()
        result = run(project)
        self.assertTrue(result["ok"])
        b = result["baseline"]
        area = math.pi * T_25 * (D_300 + T_25)
        self.assertAlmostEqual(area, 2.5525440310417068e-8, places=20)
        self.assertAlmostEqual(b["barrel_area_m2"], area, places=20)
        self.assertAlmostEqual(b["barrel_area_mm2"], area * 1e6, places=20)
        rho20 = 1.0 / SIGMA_58
        expected = rho20 * L_1600 / area
        self.assertAlmostEqual(b["r_dc_single_ohm"], expected, places=15)
        # 0.3 mm / 25 um / 1.6 mm / 58 MS/m at 20 C = 1.08073 mOhm
        self.assertAlmostEqual(b["r_dc_single_mohm"], 1.0807338310749393, places=9)
        self.assertEqual(b["r_dc_single_mohm"], r_dc_ref() * 1e3)
        # Matches the analytical conductor module directly.
        self.assertAlmostEqual(
            b["r_dc_single_ohm"],
            via_dc_resistance(D_300, T_25, L_1600, copper_resistivity(20.0, rho20_ohm_m=rho20)),
            places=15,
        )
        # Using rho20 = 1.724e-8 (the repo's FEMM convention) gives the documented 1.080647 mOhm.
        p2 = make_project({"sigma_s_m": None, "rho20_ohm_m": 1.724e-8})
        r2 = run(p2)
        self.assertAlmostEqual(r2["baseline"]["r_dc_single_mohm"], 1.0806473723684532, places=10)

        # The prompt's ~0.432 mOhm magnitude is NOT the 1.6 mm single barrel; it equals a
        # 0.64 mm effective span (or 2.5 parallel 1.6 mm barrels): 1.0807338 * 0.64/1.6.
        p3 = make_project({"type": "blind", "layers": "1-2", "span_length_m": 0.64e-3})
        r3 = run(p3)
        self.assertAlmostEqual(r3["baseline"]["effective_length_m"], 0.64e-3, places=15)
        self.assertAlmostEqual(r3["baseline"]["r_dc_single_mohm"], 0.43229353242997576, places=9)
        self.assertAlmostEqual(r3["baseline"]["r_dc_single_mohm"], b["r_dc_single_mohm"] * 0.64 / 1.6, places=12)
        self.assertAlmostEqual(b["r_dc_single_mohm"] / 2.5, 0.43229353242997576, places=9)

    def test_n_parallel_vs_series_and_primary_secondary_topology(self) -> None:
        p6 = make_project()
        r6 = run(p6)
        r_single = r6["baseline"]["r_dc_single_ohm"]
        self.assertAlmostEqual(r6["baseline"]["r_group_effective_ohm"], r_single / 6.0, places=15)
        self.assertAlmostEqual(r6["baseline"]["r_group_effective_mohm"], r_single * 1e3 / 6.0, places=12)

        p2 = make_project({"count": 2})
        r2 = run(p2)
        self.assertAlmostEqual(r2["baseline"]["r_group_effective_ohm"], r_single / 2.0, places=15)
        self.assertAlmostEqual(
            r2["baseline"]["r_group_effective_ohm"] / r6["baseline"]["r_group_effective_ohm"], 3.0, places=12
        )

        # Vias stacked in electrical series (e.g. stacked blind/buried path) -> N * R_single.
        s6 = run(p6, via_topology="series")
        self.assertAlmostEqual(s6["baseline"]["r_group_effective_ohm"], 6.0 * r_single, places=15)
        self.assertEqual(s6["baseline"]["sharing"]["status"], "NOT_APPLICABLE_SERIES_VIAS")
        s2 = run(p2, via_topology="series")
        self.assertAlmostEqual(s2["baseline"]["r_group_effective_ohm"], 2.0 * r_single, places=15)

        # Primary series layer transitions: 2 transitions in series, full current each.
        current_pri = 2.17
        pri = run(p6, role="primary_layer_transition", series_groups=2, parallel_branches=1, current_rms_a=current_pri)
        b_pri = pri["baseline"]
        self.assertEqual(b_pri["role"], "primary_layer_transition")
        self.assertAlmostEqual(b_pri["r_group_effective_ohm"], 2.0 * r_single / 6.0, places=15)
        self.assertAlmostEqual(b_pri["current_per_via_mean_a"], current_pri / 6.0, places=15)
        self.assertAlmostEqual(b_pri["loss_barrel_dc_w"], current_pri ** 2 * (2.0 * r_single / 6.0), places=15)

        # Secondary parallel busbar: 2 parallel branches share the total current.
        current_sec = 8.33
        sec = run(p6, role="secondary_busbar", series_groups=1, parallel_branches=2, current_rms_a=current_sec)
        b_sec = sec["baseline"]
        self.assertEqual(b_sec["role"], "secondary_busbar")
        self.assertAlmostEqual(b_sec["r_group_effective_ohm"], r_single / 6.0 / 2.0, places=15)
        self.assertAlmostEqual(b_sec["current_per_via_mean_a"], current_sec / (2.0 * 6.0), places=15)
        self.assertAlmostEqual(b_sec["loss_barrel_dc_w"], current_sec ** 2 * (r_single / 6.0 / 2.0), places=15)
        # Same via count/geometry: primary 2-series is 4x the secondary 2-parallel resistance.
        self.assertAlmostEqual(b_pri["r_group_effective_ohm"] / b_sec["r_group_effective_ohm"], 4.0, places=12)
        self.assertAlmostEqual(
            b_sec["loss_barrel_dc_w"],
            parallel_via_loss(current_sec, 12, r_single, 1.0),
            places=15,
        )

        # Explicit sharing factor multiplies the parallel group resistance and loss.
        S = 1.3
        sh = run(p6, sharing_factor=S, current_rms_a=current_sec)
        b_sh = sh["baseline"]
        self.assertAlmostEqual(b_sh["r_group_effective_ohm"], S * r_single / 6.0, places=15)
        self.assertAlmostEqual(b_sh["loss_barrel_dc_w"], S * parallel_via_loss(current_sec, 6, r_single, 1.0), places=15)
        self.assertEqual(b_sh["sharing"]["status"], "EXPLICIT_SHARING_FACTOR_INPUT")

    def test_temperature_diameter_plating_and_drill_derivation(self) -> None:
        p20 = make_project()
        b20 = run(p20)["baseline"]
        b100 = run(p20, temperature_c=100.0)["baseline"]
        self.assertAlmostEqual(b100["r_dc_single_ohm"] / b20["r_dc_single_ohm"], 1.0 + ALPHA_CU * 80.0, places=12)
        self.assertAlmostEqual(b100["r_dc_single_ohm"] / b20["r_dc_single_ohm"], 1.3144, places=12)
        self.assertAlmostEqual(b100["rho_ohm_m"], rho_ref(100.0), places=20)
        self.assertEqual(b100["temperature_source"], "options.temperature_c")
        # explicit alpha override
        b_alpha = run(p20, temperature_c=100.0, alpha_per_k=0.004)["baseline"]
        self.assertAlmostEqual(b_alpha["r_dc_single_ohm"] / b20["r_dc_single_ohm"], 1.0 + 0.004 * 80.0, places=12)

        # Larger finished hole lowers R.
        b400 = run(make_project({"finished_diameter_m": 0.40e-3}))["baseline"]
        self.assertLess(b400["r_dc_single_ohm"], b20["r_dc_single_ohm"])
        self.assertAlmostEqual(b400["barrel_area_m2"], math.pi * T_25 * (0.40e-3 + T_25), places=20)
        self.assertAlmostEqual(b400["r_dc_single_ohm"], r_dc_ref(d=0.40e-3), places=15)

        # Thicker plating lowers R and increases barrel area.
        b50 = run(make_project({"plating_m": 50e-6}))["baseline"]
        self.assertLess(b50["r_dc_single_ohm"], b20["r_dc_single_ohm"])
        self.assertAlmostEqual(b50["barrel_area_m2"], math.pi * 50e-6 * (D_300 + 50e-6), places=20)
        self.assertAlmostEqual(b50["r_dc_single_ohm"], r_dc_ref(t=50e-6), places=15)
        self.assertAlmostEqual(b20["r_dc_single_ohm"] / b50["r_dc_single_ohm"], (50e-6 * 0.35e-3) / (25e-6 * 0.325e-3), places=9)

        # Finished diameter derived from drill - 2*plating, with explicit warning.
        p_drill = make_project({"finished_diameter_m": None, "drill_diameter_m": 0.35e-3})
        r_drill = run(p_drill)
        self.assertTrue(r_drill["ok"])
        self.assertAlmostEqual(r_drill["baseline"]["finished_diameter_m"], 0.30e-3, places=15)
        self.assertIn("derived", r_drill["baseline"]["finished_diameter_source"])
        self.assertTrue(any("钻孔径" in w and "成品孔径" in w for w in r_drill["warnings"]))
        # Both given consistently: accepted.
        p_both = make_project({"finished_diameter_m": D_300, "drill_diameter_m": 0.35e-3})
        r_both = run(p_both)
        self.assertTrue(r_both["ok"])
        self.assertAlmostEqual(r_both["baseline"]["drill_diameter_m"], 0.35e-3, places=15)
        # Drill smaller than finished hole: rejected.
        r_bad = run(make_project({"finished_diameter_m": D_300, "drill_diameter_m": 0.25e-3}))
        self.assertFalse(r_bad["ok"])
        self.assertEqual(r_bad["status"], "INVALID_INPUT")

        # Missing conductivity falls back to the documented repository copper constant (explicit warning).
        p_nosigma = make_project({"sigma_s_m": None})
        r_nosigma = run(p_nosigma)
        self.assertTrue(r_nosigma["ok"])
        self.assertAlmostEqual(r_nosigma["baseline"]["rho20_ohm_m"], COPPER_RHO_20_OHM_M, places=20)
        self.assertTrue(any("sigma" in w or "退火铜" in w for w in r_nosigma["warnings"]))

    def test_blind_buried_effective_lengths_and_manufacturing_flags(self) -> None:
        # Uniform stackup assumption: 4 layers, 1.6 mm board -> adjacent span = 1.6/3 mm.
        p_blind = make_project({"type": "blind", "layers": "1-2"})
        r_blind = run(p_blind)
        b = r_blind["baseline"]
        self.assertTrue(r_blind["ok"])
        self.assertAlmostEqual(b["effective_length_m"], L_1600 / 3.0, places=15)
        self.assertEqual(b["length_source"], "uniform_stackup_assumption")
        self.assertEqual(b["manufacturing_status"], "UNVERIFIED_BLIND_VIA_PROCESS")
        self.assertAlmostEqual(b["r_dc_single_mohm"], r_dc_ref(length=L_1600 / 3.0) * 1e3, places=12)
        self.assertTrue(any("均匀叠层" in w for w in r_blind["warnings"]))
        self.assertTrue(any("盲孔" in w for w in r_blind["warnings"]))
        self.assertEqual(check_by_id(r_blind, "baseline_length")["status"], "UNVERIFIED")
        self.assertEqual(r_blind["status"], "PARTIAL")
        self.assertEqual(check_by_id(r_blind, "manufacturing_process")["status"], "UNVERIFIED")

        p_buried = make_project({"type": "buried", "layers": "2-3"})
        r_buried = run(p_buried)
        self.assertAlmostEqual(r_buried["baseline"]["effective_length_m"], L_1600 / 3.0, places=15)
        self.assertEqual(r_buried["baseline"]["manufacturing_status"], "UNVERIFIED_BURIED_VIA_PROCESS")
        self.assertTrue(any("埋孔" in w for w in r_buried["warnings"]))

        # Explicit stackup z positions govern actual cross-layer length.
        p_stack = make_project({"type": "blind", "layers": "1-2"}, {"stackup": {"layer_z_m": [0.0, 0.4e-3, 0.9e-3, 1.6e-3]}})
        b_stack = run(p_stack)["baseline"]
        self.assertAlmostEqual(b_stack["effective_length_m"], 0.4e-3, places=15)
        self.assertEqual(b_stack["length_source"], "explicit_stackup_z_m")
        self.assertAlmostEqual(b_stack["r_dc_single_mohm"], r_dc_ref(length=0.4e-3) * 1e3, places=12)
        p_stack_b = copy.deepcopy(p_stack)
        p_stack_b["vias"].update({"type": "buried", "layers": "2-3"})
        b_stack_b = run(p_stack_b)["baseline"]
        self.assertAlmostEqual(b_stack_b["effective_length_m"], 0.5e-3, places=15)
        self.assertEqual(b_stack_b["length_source"], "explicit_stackup_z_m")

        # Explicit span_length_m override.
        p_span = make_project({"type": "buried", "layers": "2-3", "span_length_m": 0.64e-3})
        b_span = run(p_span)["baseline"]
        self.assertEqual(b_span["length_source"], "explicit_span_length_m")
        self.assertAlmostEqual(b_span["effective_length_m"], 0.64e-3, places=15)

        # Illegal layer spans never silently become valid candidates.
        for typ, layers, reason_part in (
            ("blind", "1-4", "blind_must_connect_outer_layer_to_inner_layer"),
            ("blind", "2-3", "blind_must_connect_outer_layer_to_inner_layer"),
            ("buried", "1-2", "buried_must_connect_inner_layers_only"),
            ("buried", "3-4", "buried_must_connect_inner_layers_only"),
        ):
            p_bad = make_project({"type": typ, "layers": layers})
            r_bad = run(p_bad)
            self.assertTrue(r_bad["ok"], (typ, layers))
            self.assertFalse(r_bad["baseline"]["span_valid"], (typ, layers))
            self.assertFalse(r_bad["baseline"]["feasible"], (typ, layers))
            self.assertIsNone(r_bad["selected"], (typ, layers))
            self.assertEqual(r_bad["status"], "NO_FEASIBLE_CANDIDATE", (typ, layers))
            joined = " ".join(r_bad["baseline"]["rejection_reasons"])
            self.assertIn(reason_part, joined)

    def test_array_geometries_effective_area_and_drc(self) -> None:
        # Rectangle N=6 -> 2x3 grid, pitch 1.0 mm, teaching pad 0.6 mm / antipad 0.8 mm.
        p = make_project()
        b = run(p)["baseline"]
        self.assertEqual(b["layout"]["rows"], 2)
        self.assertEqual(b["layout"]["cols"], 3)
        self.assertAlmostEqual(b["pad_diameter_m"], 0.6e-3, places=12)
        self.assertAlmostEqual(b["antipad_diameter_m"], 0.8e-3, places=12)
        # bbox: x = 2*1.0 + 0.8 = 2.8 mm, y = 1*1.0 + 0.8 = 1.8 mm -> 5.04 mm^2
        self.assertAlmostEqual(b["width_mm"], 2.8, places=9)
        self.assertAlmostEqual(b["height_mm"], 1.8, places=9)
        self.assertAlmostEqual(b["effective_area_mm2"], 5.04, places=9)
        self.assertAlmostEqual(b["effective_area_m2"], 5.04e-6, places=15)
        self.assertEqual(b["checks"]["drc"]["status"], "PASS")
        # Reused geometry module agrees with the fast layout evaluation.
        ref = b["existing_geometry_check"]
        self.assertEqual(ref["module"], "planarmag.geometry.via_array")
        self.assertEqual(ref["violation_count"], 0)
        self.assertAlmostEqual(ref["area_m2"], b["effective_area_m2"], places=18)
        direct_vias = generate_via_array(
            ViaArraySpec(
                array_id="ARR",
                n_rows=2,
                n_cols=3,
                pitch_x_m=1.0e-3,
                pitch_y_m=1.0e-3,
                finished_diameter_m=D_300,
                plating_thickness_m=T_25,
                barrel_length_m=L_1600,
                pattern="rect",
                pad_diameter_m=0.6e-3,
                antipad_diameter_m=0.8e-3,
            )
        )
        bb = array_bounding_box(direct_vias, include_diameter="antipad")
        self.assertAlmostEqual((bb["x_max_m"] - bb["x_min_m"]) * (bb["y_max_m"] - bb["y_min_m"]), b["effective_area_m2"], places=18)
        self.assertEqual(check_via_layout(direct_vias, min_hole_to_hole_m=0.25e-3, min_pad_to_pad_m=0.20e-3, min_antipad_web_m=0.20e-3), [])

        # N=4 rect 2x2 -> 1.8 x 1.8 = 3.24 mm^2; staggered adds half-pitch row offset.
        b4 = run(make_project({"count": 4}))["baseline"]
        self.assertAlmostEqual(b4["effective_area_mm2"], 3.24, places=9)
        b4s = run(make_project({"count": 4, "arrangement": "staggered"}))["baseline"]
        self.assertAlmostEqual(b4s["effective_area_mm2"], (1.5 + 0.8) * (1.0 + 0.8), places=9)
        self.assertGreater(b4s["effective_area_mm2"], b4["effective_area_mm2"])
        self.assertEqual(b4s["checks"]["drc"]["status"], "PASS")
        # geometry module cross-check for staggered arrangement (existing generator matches fast positions).
        ref_s = b4s["existing_geometry_check"]
        self.assertEqual(ref_s["violation_count"], 0)
        self.assertAlmostEqual(ref_s["area_m2"], b4s["effective_area_m2"], places=18)

        # Arc N=4 pitch 1.0 -> radius 1/(2 sin(pi/4)), bbox = 2R + antipad.
        b_arc = run(make_project({"count": 4, "arrangement": "arc"}))["baseline"]
        radius = 1.0e-3 / (2.0 * math.sin(math.pi / 4.0))
        expected_side_mm = 2.0 * radius * 1e3 + 0.8
        self.assertAlmostEqual(b_arc["effective_area_mm2"], expected_side_mm ** 2, places=9)
        self.assertAlmostEqual(b_arc["layout"]["arc_radius_m"], radius, places=15)

        # concentrated fills compactly (ceil sqrt rows); distributed spreads by 1.5x pitch.
        b_conc = run(make_project({"count": 5, "arrangement": "concentrated"}))["baseline"]
        self.assertAlmostEqual(b_conc["effective_area_mm2"], 1.8 * 2.8, places=9)
        b_dist = run(make_project({"count": 5, "arrangement": "distributed"}))["baseline"]
        self.assertAlmostEqual(b_dist["effective_area_mm2"], (1.5 + 0.8) * (3.0 + 0.8), places=9)
        self.assertGreater(b_dist["effective_area_mm2"], b_conc["effective_area_mm2"])

        # Too-tight pitch triggers DRC failures (hole/pad/antipad webs) and rejection.
        r_tight = run(make_project({"pitch_m": 0.5e-3}))
        b_tight = r_tight["baseline"]
        self.assertEqual(b_tight["checks"]["drc"]["status"], "FAIL")
        rules = set(b_tight["checks"]["drc"]["violation_rules"])
        self.assertEqual(rules, {"hole_to_hole", "pad_to_pad", "antipad_web"})
        self.assertFalse(b_tight["feasible"])
        self.assertFalse(b_tight["existing_geometry_check"]["violation_count"] == 0)
        self.assertIn("drc:hole_to_hole", b_tight["rejection_reasons"])
        self.assertEqual(r_tight["status"], "NO_FEASIBLE_CANDIDATE")


class ViaCurrentSharingAndAcTests(ViaDesignerJsonMixin):
    def test_missing_sharing_data_is_unverified_lower_bound_not_converged(self) -> None:
        result = run(make_project())
        b = result["baseline"]
        sh = b["sharing"]
        self.assertEqual(sh["status"], "IDEAL_EQUAL_SHARING_ASSUMED_UNVERIFIED")
        self.assertEqual(sh["sharing_factor_used_for_resistance"], 1.0)
        self.assertEqual(sh["sharing_factor_range"], [1.0, None])
        self.assertFalse(sh["is_measured"])
        self.assertTrue(sh["is_unverified"])
        self.assertIn("UNVERIFIED", sh["note"])
        # Heuristic risk index: 0.5*rect + 0.3*near_core_leg + 0.2*(antipad/pitch=0.8)
        expected_risk = 0.5 * 0.55 + 0.3 * 0.65 + 0.2 * 0.8
        self.assertAlmostEqual(b["sharing_risk_index"], expected_risk, places=9)
        self.assertAlmostEqual(b["nonuniformity_index"], 1.0 * (1.0 + expected_risk), places=9)
        chk = check_by_id(result, "current_sharing")
        self.assertEqual(chk["status"], "UNVERIFIED")
        self.assertEqual(chk["sharing_factor_range"], [1.0, None])
        self.assertEqual(result["status"], "PARTIAL")
        # No fabricated peak current when sharing is unknown.
        self.assertIsNone(b["current_per_via_max_a"])
        self.assertIsNone(b["j_peak_est_a_mm2"])
        # Ideal parallel resistance still equals R_single / N as a lower bound.
        self.assertAlmostEqual(b["r_group_effective_ohm"], b["r_dc_single_ohm"] / 6.0, places=15)
        text = json.dumps(result, ensure_ascii=False)
        self.assertIn("不是通用标准", result["statement"])
        self.assertIn("每孔允许电流不是通用标准", text)
        self.assertTrue(any("不表示" in a or "均流" in a for a in result["assumptions"]))

    def test_explicit_sharing_factor_and_per_via_currents(self) -> None:
        # Explicit sharing factor S with N=20 keeps J within 20 A/mm^2 for S=1.15.
        p20 = make_project({"count": 20})
        r15 = run(p20, sharing_factor=1.15, current_rms_a=8.33)
        b = r15["baseline"]
        r_single = r_dc_ref()
        self.assertEqual(b["sharing"]["status"], "EXPLICIT_SHARING_FACTOR_INPUT")
        self.assertAlmostEqual(b["r_group_effective_ohm"], 1.15 * r_single / 20.0, places=15)
        self.assertAlmostEqual(b["current_per_via_mean_a"], 8.33 / 20.0, places=15)
        self.assertAlmostEqual(b["current_per_via_max_a"], 1.15 * 8.33 / 20.0, places=15)
        self.assertTrue(b["current_per_via_max_is_estimate"])
        j_mean = (8.33 / 20.0) / (barrel_area() * 1e6)
        self.assertAlmostEqual(b["j_mean_a_mm2"], j_mean, places=12)
        self.assertAlmostEqual(b["j_peak_est_a_mm2"], 1.15 * j_mean, places=12)
        self.assertEqual(b["current_density"]["status"], "PASS_ESTIMATE_FROM_SHARING_FACTOR")
        self.assertTrue(b["feasible"])
        self.assertEqual(check_by_id(r15, "current_sharing")["status"], "PASS")
        self.assertEqual(check_by_id(r15, "current_density_limit")["status"], "WARN")

        # S=1.4 pushes peak J over the project J_max=20 -> FAIL and rejection.
        r14 = run(p20, sharing_factor=1.4, current_rms_a=8.33)
        b14 = r14["baseline"]
        self.assertEqual(b14["current_density"]["status"], "FAIL")
        self.assertGreater(b14["j_peak_est_a_mm2"], 20.0)
        self.assertFalse(b14["feasible"])
        self.assertIn("j_current_density", b14["rejection_reasons"])
        self.assertEqual(r14["status"], "NO_FEASIBLE_CANDIDATE")

        # Explicit per-via currents: S and exact max/mean computed from the list.
        currents = [0.06] * 5 + [0.03] * 15
        expected_S = currents_sharing_factor(currents)
        self.assertAlmostEqual(expected_S, 1.12, places=12)
        r_cur = run(p20, via_currents_a=currents, current_rms_a=8.33)
        bc = r_cur["baseline"]
        self.assertEqual(bc["sharing"]["status"], "EXPLICIT_CURRENTS_INPUT")
        self.assertAlmostEqual(bc["sharing"]["sharing_factor_used_for_resistance"], expected_S, places=12)
        self.assertEqual(bc["sharing"]["sharing_factor_range"], [expected_S, expected_S])
        self.assertAlmostEqual(bc["r_group_effective_ohm"], expected_S * r_single / 20.0, places=15)
        self.assertAlmostEqual(bc["current_per_via_max_a"], (0.06 / (sum(currents) / 20.0)) * 8.33 / 20.0, places=15)
        self.assertFalse(bc["sharing"]["peak_is_estimate"])
        self.assertFalse(bc["sharing"]["is_measured"])
        self.assertIn("not measured", bc["sharing"]["source"])
        # Non-uniform peak J = 0.6664 A / 0.025525 mm^2 = 26.1 A/mm^2 > 20 -> FAIL.
        self.assertEqual(bc["current_density"]["status"], "FAIL")

        # Uniform per-via currents -> S=1 exactly and PASS.
        uniform = [0.05] * 20
        ru = run(p20, via_currents_a=uniform, current_rms_a=8.33)
        bu = ru["baseline"]
        self.assertAlmostEqual(bu["sharing"]["sharing_factor_used_for_resistance"], 1.0, places=12)
        self.assertAlmostEqual(bu["current_per_via_max_a"], 8.33 / 20.0, places=15)
        self.assertEqual(bu["current_density"]["status"], "PASS")

        # Invalid sharing inputs.
        self.assertEqual(run(p20, sharing_factor=0.9)["status"], "INVALID_INPUT")
        self.assertEqual(run(make_project(), via_currents_a=[0.1, 0.2])["status"], "INVALID_INPUT")
        self.assertEqual(run(p20, via_currents_a=[-0.1] * 20)["status"], "INVALID_INPUT")

    def test_j_limit_is_input_only_never_universal_default(self) -> None:
        # N=6 at 8.33 A -> J_mean ~54.4 A/mm^2 > project J_max 20 -> FAIL.
        r_small = run(make_project(), current_rms_a=8.33)
        b = r_small["baseline"]
        self.assertAlmostEqual(b["j_mean_a_mm2"], (8.33 / 6.0) / (barrel_area() * 1e6), places=9)
        self.assertGreater(b["j_mean_a_mm2"], 50.0)
        self.assertEqual(b["current_density"]["status"], "FAIL")
        self.assertFalse(b["feasible"])
        self.assertIn("j_current_density", b["rejection_reasons"])
        self.assertEqual(r_small["status"], "NO_FEASIBLE_CANDIDATE")
        # Mean-per-via current at the limit is reported with the non-universal caveat.
        self.assertAlmostEqual(b["current_density"]["per_via_current_at_limit_mean_a"], 20.0 * barrel_area() * 1e6, places=12)
        self.assertIn("不是通用标准", b["current_density"]["note"])

        # N=20 at 8.33 A without sharing data: mean J <= 20 but peak is unknown -> UNVERIFIED, never PASS.
        p20 = make_project({"count": 20})
        r20 = run(p20, current_rms_a=8.33)
        b20 = r20["baseline"]
        j_mean20 = (8.33 / 20.0) / (barrel_area() * 1e6)
        self.assertLess(j_mean20, 20.0)
        self.assertEqual(b20["current_density"]["status"], "UNVERIFIED_IDEAL_SHARING_PEAK_UNKNOWN")
        self.assertTrue(b20["feasible"])
        self.assertEqual(check_by_id(r20, "current_density_limit")["status"], "UNVERIFIED")
        self.assertIsNone(b20["j_peak_est_a_mm2"])

        # Without a J_max constraint (and no project.constraints), J status is UNVERIFIED_NO_J_LIMIT.
        project = make_project({"count": 20})
        del project["constraints"]
        r_no_limit = run(project, current_rms_a=8.33)
        self.assertEqual(r_no_limit["baseline"]["current_density"]["status"], "UNVERIFIED_NO_J_LIMIT")
        self.assertIsNone(r_no_limit["baseline"]["j_limit_a_mm2"])
        self.assertTrue(any("J_max" in w and "UNVERIFIED" in w for w in r_no_limit["warnings"]))
        self.assertEqual(check_by_id(r_no_limit, "current_density_limit")["status"], "UNVERIFIED")

    def test_primary_ac_model_and_no_dc_as_ac(self) -> None:
        # 20 C, 200 kHz: compute explicit slab wall skin factor by hand.
        result = run(make_project())
        b = result["baseline"]
        rho20 = 1.0 / SIGMA_58
        delta = math.sqrt(rho20 / (math.pi * 200e3 * MU_0_H_PER_M))
        self.assertAlmostEqual(skin_depth(200e3, rho20), delta, places=18)
        u = T_25 / delta
        f_hand = u * (math.sinh(2 * u) + math.sin(2 * u)) / (math.cosh(2 * u) - math.cos(2 * u))
        ac = b["ac"]
        self.assertEqual(ac["status"], "APPROX_L0_WALL_SKIN_ONLY")
        self.assertAlmostEqual(ac["skin_depth_m"], delta, places=15)
        self.assertAlmostEqual(ac["thickness_over_delta"], u, places=12)
        self.assertAlmostEqual(ac["skin_factor"], f_hand, places=9)
        self.assertGreater(ac["skin_factor"], 1.0)
        self.assertLess(ac["skin_factor"], 1.001)
        self.assertAlmostEqual(ac["r_ac_single_ohm"], b["r_dc_single_ohm"] * ac["skin_factor"], places=15)
        self.assertNotEqual(ac["r_ac_single_ohm"], b["r_dc_single_ohm"])
        self.assertAlmostEqual(ac["r_ac_group_effective_ohm"], b["r_group_effective_ohm"] * ac["skin_factor"], places=15)
        self.assertEqual(ac["proximity_source"], "not_modelled_default_1.0")
        self.assertTrue(ac["caveats"])
        self.assertEqual(check_by_id(result, "ac_loss")["status"], "WARN")
        # Loss at 8.33 A uses AC resistance, not DC.
        r_i = run(make_project(), current_rms_a=8.33, sharing_factor=1.1)
        bi = r_i["baseline"]
        self.assertAlmostEqual(bi["loss_barrel_dc_w"], 8.33 ** 2 * bi["r_group_effective_ohm"], places=15)
        self.assertAlmostEqual(bi["ac"]["loss_ac_total_w"], 8.33 ** 2 * bi["ac"]["r_ac_group_effective_ohm"], places=15)
        self.assertGreater(bi["ac"]["extra_loss_vs_dc_w"], 0.0)

        # At 20 MHz with 25 um plating, skin effect becomes significant (u > 1).
        p_hf = make_project({"frequency_hz": 20e6}, {"frequency_hz": 20e6})
        b_hf = run(p_hf)["baseline"]
        self.assertGreater(b_hf["ac"]["thickness_over_delta"], 1.0)
        self.assertGreater(b_hf["ac"]["skin_factor"], 1.3)
        self.assertAlmostEqual(b_hf["ac"]["r_ac_single_ohm"], b_hf["r_dc_single_ohm"] * b_hf["ac"]["skin_factor"], places=15)
        # Explicit proximity factor multiplies the AC factor and is labelled as caller input.
        p_prox = make_project()
        b_prox = run(p_prox, proximity_factor=1.1)["baseline"]
        self.assertEqual(b_prox["ac"]["status"], "APPROX_L0_WALL_SKIN_PLUS_EXPLICIT_PROXIMITY")
        self.assertEqual(b_prox["ac"]["proximity_source"], "explicit_input")
        self.assertAlmostEqual(b_prox["ac"]["skin_factor"], b["ac"]["skin_factor"], places=15)
        self.assertAlmostEqual(b_prox["ac"]["r_ac_single_ohm"], b["ac"]["r_ac_single_ohm"] * 1.1, places=15)
        # Invalid proximity factor < 1.
        self.assertEqual(run(p_prox, proximity_factor=0.9)["status"], "INVALID_INPUT")

        # Missing frequency: AC stays UNVERIFIED with None values (DC never substituted).
        p_nofreq = make_project()
        p_nofreq.pop("frequency_hz")
        r_nofreq = run(p_nofreq)
        b_nf = r_nofreq["baseline"]
        self.assertEqual(b_nf["ac"]["status"], "UNVERIFIED_NO_FREQUENCY")
        for key in (
            "skin_depth_m",
            "skin_factor",
            "r_ac_single_ohm",
            "r_ac_group_effective_ohm",
            "loss_ac_total_w",
            "extra_loss_vs_dc_w",
        ):
            self.assertIsNone(b_nf["ac"][key], key)
        self.assertEqual(check_by_id(r_nofreq, "ac_loss")["status"], "UNVERIFIED")
        self.assertTrue(any("频率" in w and "UNVERIFIED" in w for w in r_nofreq["warnings"]))

    def test_optional_spreading_loss_model(self) -> None:
        # Default: computed from project.winding.foil_thickness_m but NOT included in group R.
        p = make_project()
        r = run(p)
        b = r["baseline"]
        rho20 = 1.0 / SIGMA_58
        expected_single = rho20 / (2.0 * math.pi * 70e-6) * math.log(0.6e-3 / 0.35e-3)
        sp = b["spreading"]
        self.assertEqual(sp["status"], "APPROX_L0_RADIAL_PAD_SPREADING")
        self.assertAlmostEqual(sp["r_spread_single_ohm"], expected_single, places=15)
        self.assertAlmostEqual(sp["r_spread_group_ohm"], expected_single / 6.0, places=15)
        self.assertFalse(sp["included_in_group_resistance"])
        self.assertAlmostEqual(b["r_group_effective_ohm"], b["r_dc_single_ohm"] / 6.0, places=15)
        self.assertEqual(check_by_id(r, "foil_spreading")["status"], "WARN")

        # Explicit include_spreading=True adds it to total group R and total DC loss.
        r_inc = run(p, include_spreading=True, current_rms_a=8.33)
        b_inc = r_inc["baseline"]
        self.assertTrue(b_inc["spreading"]["included_in_group_resistance"])
        self.assertAlmostEqual(
            b_inc["r_group_effective_ohm"],
            b_inc["r_group_barrel_only_ohm"] + expected_single / 6.0,
            places=15,
        )
        self.assertAlmostEqual(b_inc["loss_total_dc_w"], 8.33 ** 2 * b_inc["r_group_effective_ohm"], places=15)
        self.assertAlmostEqual(b_inc["loss_barrel_dc_w"], 8.33 ** 2 * b_inc["r_group_barrel_only_ohm"], places=15)
        self.assertEqual(check_by_id(r_inc, "foil_spreading")["status"], "PASS")

        # Missing foil thickness -> UNVERIFIED and not included.
        p_no_foil = make_project()
        p_no_foil["winding"].pop("foil_thickness_m")
        r_no_foil = run(p_no_foil, include_spreading=True)
        sp_nf = r_no_foil["baseline"]["spreading"]
        self.assertEqual(sp_nf["status"], "UNVERIFIED_NO_FOIL_THICKNESS")
        self.assertIsNone(sp_nf["r_spread_single_ohm"])
        self.assertFalse(sp_nf["included_in_group_resistance"])
        self.assertEqual(check_by_id(r_no_foil, "foil_spreading")["status"], "UNVERIFIED")
        self.assertTrue(any("铜箔厚度" in w for w in r_no_foil["warnings"]))

    def test_dc_harmonic_rms_component_synthesis_and_chinese_role_location(self) -> None:
        p = make_project(
            {
                "role": "副边大电流汇流",
                "location_preference": "内缘",
                "current_dc_a": 2.0,
                "current_harmonics_a": [1.0, 0.5],
                "current_phase_deg": -15.0,
            }
        )
        r = run(p)
        b = r["baseline"]
        self.assertEqual(b["role"], "secondary_busbar")
        self.assertEqual(b["location"]["kind"], "inner_edge")
        expected_rms = math.sqrt(2.0 ** 2 + 1.0 ** 2 + 0.5 ** 2)
        self.assertAlmostEqual(b["current_total_a"], expected_rms, places=12)
        self.assertAlmostEqual(b["current_per_via_mean_a"], expected_rms / 6.0, places=12)
        self.assertEqual(b["current_source"], "computed_from_supplied_dc_and_harmonics")
        meta = r["inputs"]["current_meta"]
        self.assertEqual(meta["harmonics_rms_a"], [1.0, 0.5])
        self.assertEqual(meta["dc_a"], 2.0)
        self.assertEqual(meta["phase_deg"], -15.0)
        self.assertIn("sqrt", meta["rms_derivation"])
        # Coordinate placement is accepted verbatim.
        p2 = make_project({"location": {"x_m": 0.001, "y_m": 0.002}})
        p2["vias"].pop("location_preference")
        b2 = run(p2)["baseline"]
        self.assertEqual(b2["location"]["kind"], "coordinates")
        self.assertEqual(b2["location"]["coords_m"], [0.001, 0.002])

    def test_direct_copper_candidate_rules_and_t08_t19_handoff(self) -> None:
        # Cross-layer via -> layer transition required, direct copper not applicable.
        r_cross = run(make_project())
        dc = r_cross["direct_copper"]
        self.assertEqual(dc["status"], "NOT_APPLICABLE_CROSS_LAYER")
        self.assertFalse(dc["candidate"])
        self.assertTrue(r_cross["layer_transition"]["required"])
        self.assertEqual(r_cross["layer_transition"]["from_layer"], 1)
        self.assertEqual(r_cross["layer_transition"]["to_layer"], 4)
        self.assertEqual(dc["requires_geometry_check"], "T08/T19")

        # Same layer + same net + path allowed + allow_direct_copper -> candidate for T08/T19 check.
        p_same = make_project({"layers": "1-1"})
        r_same = run(p_same, same_net=True, path_allowed=True)
        dc_same = r_same["direct_copper"]
        self.assertEqual(dc_same["status"], "DIRECT_COPPER_CANDIDATE_FOR_T08_T19_GEOMETRY_CHECK")
        self.assertTrue(dc_same["candidate"])
        self.assertEqual(dc_same["requires_geometry_check"], "T08/T19")
        self.assertFalse(dc_same["layer_transition_required"])
        self.assertFalse(r_same["layer_transition"]["required"])
        self.assertEqual(check_by_id(r_same, "direct_copper")["status"], "PASS")
        self.assertTrue(any("T08/T19" in w for w in r_same["warnings"]))
        self.assertIn("不武断", dc_same["note"])

        # Path unknown -> UNVERIFIED_PATH, never auto-candidate.
        r_unknown = run(p_same, same_net=True)
        self.assertEqual(r_unknown["direct_copper"]["status"], "UNVERIFIED_PATH")
        self.assertFalse(r_unknown["direct_copper"]["candidate"])
        self.assertEqual(check_by_id(r_unknown, "direct_copper")["status"], "UNVERIFIED")
        # Path blocked.
        r_blocked = run(p_same, same_net=True, path_allowed=False)
        self.assertEqual(r_blocked["direct_copper"]["status"], "BLOCKED_PATH")
        self.assertFalse(r_blocked["direct_copper"]["candidate"])
        # Different net.
        r_diff = run(p_same, same_net=False, path_allowed=True)
        self.assertEqual(r_diff["direct_copper"]["status"], "DIFFERENT_NET")
        self.assertFalse(r_diff["direct_copper"]["candidate"])
        # Disabled by allow_direct_copper=False.
        r_disabled = run(p_same, same_net=True, path_allowed=True, allow_direct_copper=False)
        self.assertEqual(r_disabled["direct_copper"]["status"], "DISABLED")
        self.assertFalse(r_disabled["direct_copper"]["candidate"])
        # Explicit same_layer_connection override on a cross-layer declared span.
        r_override = run(make_project(), same_layer_connection=True, same_net=True, path_allowed=True)
        self.assertTrue(r_override["direct_copper"]["candidate"])
        self.assertTrue(any("same_layer_connection=True" in w for w in r_override["warnings"]))


class ViaInputValidationTests(ViaDesignerJsonMixin):
    def test_invalid_and_missing_inputs_are_rejected_clearly(self) -> None:
        invalid_cases: list[tuple[str, object, object]] = [
            ("project_not_dict", None, {}),
            ("project_string", "not-a-dict", {}),
            ("vias_not_dict", make_project(), {"vias": [1, 2, 3]}),
            ("count_zero", make_project({"count": 0}), {}),
            ("count_negative", make_project({"count": -2}), {}),
            ("count_float", make_project({"count": 2.5}), {}),
            ("count_bool", make_project({"count": True}), {}),
            ("diameter_negative", make_project({"finished_diameter_m": -0.3e-3}), {}),
            ("diameter_zero", make_project({"finished_diameter_m": 0.0}), {}),
            ("plating_negative", make_project({"plating_m": -25e-6}), {}),
            ("plating_zero", make_project({"plating_m": 0.0}), {}),
            ("plating_ge_diameter", make_project({"plating_m": 0.3e-3}), {}),
            ("drill_le_finished", make_project({"drill_diameter_m": 0.3e-3}), {}),
            ("unknown_type", make_project({"type": "laser_magic"}), {}),
            ("unknown_arrangement", make_project({"arrangement": "spiral"}), {}),
            ("bad_layers", make_project({"layers": "abc"}), {}),
            ("pitch_negative", make_project({"pitch_m": -1e-3}), {}),
            ("sharing_lt_one", make_project(), {"sharing_factor": 0.95}),
            ("series_groups_zero", make_project(), {"series_groups": 0}),
            ("parallel_branches_zero", make_project(), {"parallel_branches": 0}),
            ("jmax_negative", make_project(), {"j_max_a_mm2": -1.0}),
            ("temperature_below_abs_zero", make_project(), {"temperature_c": -300.0}),
            ("current_negative", make_project(), {"current_rms_a": -1.0}),
            ("harmonic_negative", make_project({"current_harmonics_a": [0.1, -0.2]}), {}),
            ("proximity_lt_one", make_project(), {"proximity_factor": 0.9}),
            ("pad_lt_finished", make_project({"pad_diameter_m": 0.2e-3}), {}),
            ("unknown_role", make_project({"role": "mystery"}), {}),
            ("bad_location", make_project({"location_preference": "on_mars"}), {}),
            ("weights_unknown", make_project(), {"search": True, "weights": {"bogus": 1.0}}),
            ("search_counts_bad", make_project(), {"search": True, "search_counts": [0, 4]}),
            ("options_not_dict", make_project(), "bad-options"),
        ]
        for name, project, options in invalid_cases:
            if name == "project_not_dict":
                res = vd.design_vias(None, {"include_evidence": False})
            elif name == "options_not_dict":
                res = vd.design_vias(project, "bad-options")
            else:
                opts = {"include_evidence": False, "temperature_c": 20.0, "search": False}
                if isinstance(options, dict):
                    opts.update(options)
                res = vd.design_vias(project, opts)
            self.assertFalse(res["ok"], name)
            self.assertIn(res["status"], ("INVALID_INPUT", "MISSING_INPUT"), name)
            self.assertEqual(res["candidates"], [], name)
            self.assertIsNone(res["selected"], name)
            self.assertTrue(res["warnings"], name)
            self.assertEqual(res["hardware"], "NOT_RELEASED", name)
            expected_check = "FAIL" if res["status"] == "INVALID_INPUT" else "UNVERIFIED"
            self.assertEqual(check_by_id(res, "input_validation")["status"], expected_check, name)
            self.assert_json_roundtrip(res)

        missing_cases: list[tuple[str, dict]] = []
        p = make_project()
        p.pop("vias")
        missing_cases.append(("no_vias_block", p))
        p = make_project({"type": None})
        missing_cases.append(("missing_type", p))
        p = make_project({"count": None})
        missing_cases.append(("missing_count", p))
        p = make_project({"plating_m": None})
        missing_cases.append(("missing_plating", p))
        p = make_project({"finished_diameter_m": None})
        missing_cases.append(("missing_finished_diameter", p))
        p = make_project({"length_m": None})
        missing_cases.append(("missing_through_length", p))
        p = make_project({"type": "blind", "layers": None}, {"winding": {"layers": 4}})
        missing_cases.append(("missing_blind_layers", p))
        for name, project in missing_cases:
            res = vd.design_vias(project, {"include_evidence": False, "search": False})
            self.assertFalse(res["ok"], name)
            self.assertEqual(res["status"], "MISSING_INPUT", name)
            self.assertEqual(res["candidates"], [], name)
            self.assertIsNone(res["selected"], name)
            self.assertTrue(any("缺少" in w for w in res["warnings"]), name)
            self.assertEqual(check_by_id(res, "input_validation")["status"], "UNVERIFIED", name)
            self.assert_json_roundtrip(res)

    def test_layer_index_out_of_range_is_infeasible_not_crash(self) -> None:
        r = run(make_project({"layers": "1-9"}))
        self.assertTrue(r["ok"])
        self.assertFalse(r["baseline"]["span_valid"])
        self.assertIn("layer_span:layer_index_out_of_range", r["baseline"]["rejection_reasons"])
        self.assertEqual(r["status"], "NO_FEASIBLE_CANDIDATE")


class ViaSearchParetoTests(ViaDesignerJsonMixin):
    def _search_project(self) -> dict:
        p = make_project({"count": 6})
        p["vias"]["role"] = "secondary_busbar"
        p["vias"]["current_rms_a"] = 8.33
        return p

    def test_search_pareto_scoring_and_selection(self) -> None:
        p = self._search_project()
        options = {
            "search": True,
            "include_evidence": False,
            "temperature_c": 20.0,
            "search_types": ["through", "blind", "buried"],
            "search_counts": [4, 6, 12, 20],
            "search_diameters_m": [0.20e-3, 0.30e-3, 0.40e-3],
            "search_arrangements": ["rect", "staggered", "concentrated", "distributed"],
            "search_locations": ["near_core_leg", "outer_edge"],
            "search_pitches_m": [1.0e-3, 1.2e-3],
            "max_candidates_returned": 500,
            "max_pareto_returned": 500,
        }
        r = vd.design_vias(p, options)
        self.assertTrue(r["ok"])
        self.assertNotEqual(r["status"], "INVALID_INPUT")
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        sc = r["search"]
        self.assertTrue(sc["ran"])
        self.assertEqual(sc["evaluated"], 4 * 3 * 4 * 2 * 3 * 2)
        self.assertGreater(sc["rejected"], 0)
        self.assertGreater(sc["feasible"], 0)
        self.assertIn("j_current_density", sc["rejection_reason_counts"])
        self.assertIn("drc", sc["rejection_reason_counts"])
        self.assertFalse(sc["truncated"])
        # Baseline (N=6, 8.33 A) exceeds project J_max=20 -> rejected, listed last.
        base = r["baseline"]
        self.assertFalse(base["feasible"])
        self.assertIn("j_current_density", base["rejection_reasons"])
        self.assertIsNone(base["weighted_score"])
        # Every feasible candidate has a finite score and the selected is a through candidate by default.
        sel = r["selected"]
        self.assertIsNotNone(sel)
        self.assertEqual(sel["type"], "through")
        self.assertTrue(sel["feasible"])
        self.assertIn(sel["candidate_id"], [c["candidate_id"] for c in r["candidates"]])
        self.assertEqual(
            sel["weighted_score"],
            min(c["weighted_score"] for c in r["candidates"] if c["source"] == "search" and c["type"] == "through"),
        )
        # Score breakdown reproduces the weighted score exactly.
        total = sum(v["contribution"] for v in sel["score_breakdown"].values())
        self.assertAlmostEqual(total, sel["weighted_score"], places=12)
        for key in vd.OBJECTIVE_KEYS:
            self.assertIn(key, sel["score_breakdown"])
            self.assertIn(key, sel["objectives"])
            self.assertIsNotNone(sel["objectives"][key])
        self.assertAlmostEqual(sum(sel["score_breakdown"][k]["weight"] for k in vd.OBJECTIVE_KEYS), 1.0, places=12)
        # All feasible search candidates are returned (within caps), sorted by score.
        feas = [c for c in r["candidates"] if c["source"] == "search"]
        self.assertEqual(len(feas), sc["feasible"])
        scores = [c["weighted_score"] for c in feas]
        self.assertEqual(scores, sorted(scores))
        self.assertTrue(all(c["feasible"] for c in feas))
        # Independent Pareto front check over the 4 minimized objectives.
        def dominates(a: dict, b: dict) -> bool:
            oa, ob = a["objectives"], b["objectives"]
            le_all = all(oa[k] <= ob[k] + 1e-15 for k in vd.OBJECTIVE_KEYS)
            lt_any = any(oa[k] < ob[k] - 1e-15 for k in vd.OBJECTIVE_KEYS)
            return le_all and lt_any
        expected_front = {c["candidate_id"] for c in feas if not any(dominates(o, c) for o in feas if o is not c)}
        self.assertEqual(set(r["pareto_front_ids"]), expected_front)
        self.assertGreaterEqual(len(expected_front), 2)
        for c in feas:
            self.assertEqual(c["is_pareto"], c["candidate_id"] in expected_front)
            if c["candidate_id"] in expected_front:
                self.assertFalse(any(dominates(o, c) for o in feas if o is not c))
        # Pareto trade-off exists: a lower-R candidate has a larger area than another front member.
        front = [c for c in feas if c["is_pareto"]]
        self.assertTrue(
            any(
                a["objectives"]["r_group_eff_mohm"] < b["objectives"]["r_group_eff_mohm"] - 1e-12
                and a["objectives"]["effective_area_mm2"] > b["objectives"]["effective_area_mm2"] + 1e-9
                for a in front
                for b in front
            )
        )
        # Blind/buried candidates exist as feasible unverified-process Pareto options but are not selected by default.
        types_in_front = {c["type"] for c in front}
        self.assertTrue({"blind", "buried"} & types_in_front)
        self.assertTrue(any(c["type"] in ("blind", "buried") for c in r["candidates"]))
        for c in r["candidates"]:
            if c["type"] in ("blind", "buried"):
                self.assertTrue(c["manufacturing_status"].startswith("UNVERIFIED_"))
                self.assertIn("blind_buried_process_unknown", c["unverified_checks"])
        self.assert_json_roundtrip(r)

    def test_process_selection_flag_weights_and_truncation(self) -> None:
        p = self._search_project()
        small = {
            "search": True,
            "include_evidence": False,
            "temperature_c": 20.0,
            "search_types": ["through", "blind", "buried"],
            "search_counts": [20],
            "search_diameters_m": [0.3e-3],
            "search_arrangements": ["rect"],
            "search_locations": ["outer_edge"],
            "search_pitches_m": [1.0e-3],
        }
        # Default: through selected even though blind/buried have ~1/3 the barrel resistance.
        r_def = vd.design_vias(p, small)
        self.assertEqual(r_def["search"]["evaluated"], 3)
        self.assertEqual(r_def["selected"]["type"], "through")
        by_type = {c["type"]: c for c in r_def["candidates"] if c["source"] == "search"}
        self.assertLess(by_type["blind"]["objectives"]["r_group_eff_mohm"], by_type["through"]["objectives"]["r_group_eff_mohm"])
        self.assertGreater(by_type["blind"]["manufacturing_complexity"], by_type["through"]["manufacturing_complexity"])
        # allow_unverified_process_selection=True: lower-R unverified blind/buried may be selected.
        r_allow = vd.design_vias(p, {**small, "allow_unverified_process_selection": True})
        self.assertIn(r_allow["selected"]["type"], ("blind", "buried"))
        self.assertEqual(check_by_id(r_allow, "manufacturing_process")["status"], "UNVERIFIED")
        self.assertTrue(any(a for a in r_allow["assumptions"] if "allow_unverified_process_selection" in a or "盲" in a))

        # Weight change alters the selected candidate toward the emphasized objective.
        grid = {
            **small,
            "search_types": ["through"],
            "search_counts": [20],
            "search_diameters_m": [0.3e-3, 0.4e-3],
            "search_arrangements": ["rect", "distributed"],
            "search_locations": ["outer_edge"],
            "search_pitches_m": [1.0e-3, 1.2e-3],
            "max_candidates_returned": 500,
            "max_pareto_returned": 500,
        }
        r_r = vd.design_vias(p, {**grid, "weights": {"r_group_eff_mohm": 1.0, "effective_area_mm2": 1e-6, "nonuniformity_index": 1e-6, "manufacturing_complexity": 1e-6}})
        r_a = vd.design_vias(p, {**grid, "weights": {"r_group_eff_mohm": 1e-6, "effective_area_mm2": 1.0, "nonuniformity_index": 1e-6, "manufacturing_complexity": 1e-6}})
        self.assertLessEqual(
            r_r["selected"]["objectives"]["r_group_eff_mohm"], r_a["selected"]["objectives"]["r_group_eff_mohm"] + 1e-15
        )
        self.assertLessEqual(
            r_a["selected"]["objectives"]["effective_area_mm2"], r_r["selected"]["objectives"]["effective_area_mm2"] + 1e-12
        )
        self.assertAlmostEqual(sum(r_r["inputs"]["weights"].values()), 1.0, places=12)
        self.assertEqual(r_r["selected"]["score_breakdown"]["r_group_eff_mohm"]["weight"], r_r["inputs"]["weights"]["r_group_eff_mohm"])
        # Truncation with small return caps still reports the full Pareto front and selected.
        r_cap = vd.design_vias(p, {**grid, "max_candidates_returned": 1, "max_pareto_returned": 1})
        self.assertTrue(r_cap["search"]["truncated"])
        self.assertLess(len(r_cap["candidates"]), r_cap["search"]["feasible"])
        self.assertIsNotNone(r_cap["selected"])
        self.assertEqual(r_cap["selected"]["candidate_id"], r_r["selected"]["candidate_id"])
        self.assertGreaterEqual(r_cap["pareto_front_count"], 2)
        self.assert_json_roundtrip(r_cap)

    def test_search_constraints_min_diameter_jmax_and_area(self) -> None:
        p = self._search_project()
        options = {
            "search": True,
            "include_evidence": False,
            "temperature_c": 20.0,
            "search_types": ["through"],
            "search_counts": [12, 20],
            "search_diameters_m": [0.20e-3, 0.30e-3, 0.40e-3],
            "search_arrangements": ["rect", "distributed"],
            "search_locations": ["outer_edge"],
            "search_pitches_m": [1.0e-3, 1.2e-3],
            "min_finished_diameter_m": 0.35e-3,
            "max_area_m2": 30.0e-6,
            "max_candidates_returned": 100,
            "max_pareto_returned": 100,
        }
        r = vd.design_vias(p, options)
        self.assertTrue(r["ok"])
        sc = r["search"]
        self.assertEqual(sc["evaluated"], 2 * 3 * 2 * 1 * 2)
        self.assertGreaterEqual(sc["feasible"], 1)
        self.assertIn("min_finished_diameter", sc["rejection_reason_counts"])
        self.assertIn("j_current_density", sc["rejection_reason_counts"])
        self.assertIn("max_area", sc["rejection_reason_counts"])
        self.assertIn("drc", sc["rejection_reason_counts"])
        for c in r["candidates"]:
            if c["source"] != "search":
                continue
            self.assertTrue(c["feasible"])
            self.assertGreaterEqual(c["finished_diameter_m"], 0.35e-3 - 1e-15)
            self.assertLessEqual(c["effective_area_m2"], 30.0e-6 * (1 + 1e-12))
            self.assertLessEqual(c["j_mean_a_mm2"], 20.0 + 1e-9)
        self.assertIsNotNone(r["selected"])
        self.assertGreaterEqual(r["selected"]["finished_diameter_m"], 0.35e-3 - 1e-15)
        # allowed_types restricting to through never returns blind/buried candidates.
        self.assertTrue(all(c["type"] == "through" for c in r["candidates"] if c["source"] == "search"))
        self.assert_json_roundtrip(r)

    def test_search_false_uses_baseline_only(self) -> None:
        p = make_project({"count": 20})
        r = run(p, search=False, current_rms_a=8.33, sharing_factor=1.1)
        self.assertTrue(r["ok"])
        self.assertFalse(r["search"]["ran"])
        self.assertEqual(len(r["candidates"]), 1)
        self.assertEqual(r["candidates"][0]["candidate_id"], r["baseline"]["candidate_id"])
        self.assertEqual(r["selected"]["candidate_id"], r["baseline"]["candidate_id"])
        self.assertTrue(r["baseline"]["feasible"])
        self.assertAlmostEqual(r["baseline"]["weighted_score"], 0.0, places=12)


class ViaEvidenceAndIntegrationTests(ViaDesignerJsonMixin):
    def test_existing_evidence_read_only_and_missing_evidence_skipped(self) -> None:
        evidence_files = [
            ROOT / rel
            for rel in (
                "artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json",
                "artifacts/experiments/PM020-20261229-01a2c024/report/summary.json",
                "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json",
                "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json",
            )
        ]
        hashes_before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in evidence_files if p.is_file()}
        demo = json.loads(DEMO_PROJECT_PATH.read_text(encoding="utf-8"))
        r = vd.design_vias(demo, {"search": False, "include_evidence": True, "temperature_c": 20.0})
        self.assertTrue(r["ok"])
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        ev = r["existing_evidence"]
        self.assertEqual(ev["status"], "AVAILABLE")
        self.assertTrue(ev["read_only"])
        self.assertIn("不可直接通用", ev["scope_note"])
        self.assertEqual(set(ev["available_ids"]), {"n20_coupled_full", "pm020_dual_via", "maxwell_via3d_v016", "maxwell_via3d_lowfreq_v017"})
        for entry in ev["sources"].values():
            self.assertTrue(entry["available"])
            self.assertFalse(entry["direct_use_as_design_model"])
            self.assertTrue(entry["sha256"])
            self.assertTrue(entry["caveats"])
            self.assertTrue(entry["tier"])
        n20 = ev["sources"]["n20_coupled_full"]["summary"]
        self.assertEqual(ev["sources"]["n20_coupled_full"]["tier"], "L2_FEMM_2D")
        self.assertEqual(n20["n_layouts_verified"], 12)
        self.assertAlmostEqual(n20["p_barrel_w_at_66p64a_rms_20c"]["min"], 0.29142865703543636, places=9)
        self.assertAlmostEqual(n20["p_barrel_w_at_66p64a_rms_20c"]["max"], 0.3607985194379917, places=9)
        self.assertEqual(n20["pass_count_0p25w"], 0)
        self.assertEqual(n20["pass_count_0p25w_label"], "0/12")
        self.assertEqual(n20["budget_w"], 0.25)
        self.assertEqual(n20["n_min_fixed_S_range"], [24, 29])
        self.assertAlmostEqual(n20["coupled_sharing_factor"]["min"], 1.2145300707760835, places=10)
        self.assertAlmostEqual(n20["coupled_sharing_factor"]["max"], 1.503629244311481, places=10)
        self.assertEqual(n20["best_coupon_id"], "layout20-r5c4-rect-p1.0")
        self.assertAlmostEqual(n20["single_via_r_dc_mohm_20c"], 1.0806473723684532, places=10)

        pm = ev["sources"]["pm020_dual_via"]["summary"]
        self.assertEqual(ev["sources"]["pm020_dual_via"]["tier"], "L3_AEDT_3D_TWO_VIA_COUPON")
        self.assertEqual(pm["n_fine_verified_groups"], 16)
        r400 = pm["by_frequency"]["400000"]["r_mohm"]
        self.assertAlmostEqual(r400["min"], 2.6112495600000005, places=9)
        self.assertAlmostEqual(r400["max"], 2.673082432, places=9)
        self.assertGreater(r400["min"], 2.60)
        self.assertLess(r400["max"], 2.68)
        self.assertAlmostEqual(pm["by_frequency"]["0"]["r_mohm"]["min"], 2.446524093283813, places=9)
        self.assertAlmostEqual(pm["by_frequency"]["0"]["r_mohm"]["max"], 2.5331453864844648, places=9)
        self.assertAlmostEqual(pm["by_frequency"]["100000"]["r_mohm"]["min"], 2.483856, places=5)
        self.assertAlmostEqual(pm["by_frequency"]["100000"]["r_mohm"]["max"], 2.562048, places=5)
        self.assertEqual(pm["l4_real_count"], 0)
        # Cross-scale context: two parallel barrels ~20% of the 400 kHz loop R.
        ctx = pm["cross_scale_context"]
        self.assertAlmostEqual(ctx["two_parallel_barrels_mohm_at_20c"], 0.5403669155374697, places=9)
        self.assertGreater(ctx["two_barrel_share_of_400k_loop_pct"]["max"], 20.0)
        self.assertLess(ctx["two_barrel_share_of_400k_loop_pct"]["min"], 21.0)

        mw16 = ev["sources"]["maxwell_via3d_v016"]["summary"]
        self.assertEqual(ev["sources"]["maxwell_via3d_v016"]["status"], "VERIFIED_LIVE_BENCHMARK")
        self.assertAlmostEqual(mw16["r_ac_400k_fine_mohm"], 2.561306864, places=9)
        self.assertAlmostEqual(mw16["r_ac_100k_fine_mohm"], 2.415683894, places=9)
        mw17 = ev["sources"]["maxwell_via3d_lowfreq_v017"]["summary"]
        self.assertEqual(ev["sources"]["maxwell_via3d_lowfreq_v017"]["status"], "UNVERIFIED_LIVE")
        self.assertAlmostEqual(mw17["r_ac_100hz_coarse_mohm"], 2.386988992, places=9)
        self.assertFalse(mw17["is_certified_rdc"])
        # Sharing sensitivity is explicitly labelled cross-scale reference only.
        sens = r["sharing_sensitivity"]
        self.assertIsNotNone(sens)
        self.assertIn("不是本布局的预测", sens["basis"])
        self.assertEqual(sens["S_reference_range"], [1.2145300707760835, 1.503629244311481])

        # Evidence files were not modified by the read-only load.
        for p, digest in hashes_before.items():
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), digest, str(p))

        # Missing evidence directory -> all unavailable, warnings added, design still completes.
        with tempfile.TemporaryDirectory() as tmp:
            r_missing = vd.design_vias(
                demo,
                {"search": False, "include_evidence": True, "temperature_c": 20.0, "evidence_root": tmp},
            )
            self.assertTrue(r_missing["ok"])
            evm = r_missing["existing_evidence"]
            self.assertEqual(evm["status"], "UNAVAILABLE")
            self.assertEqual(len(evm["unavailable_ids"]), 4)
            self.assertTrue(any("已跳过" in w for w in r_missing["warnings"]))
            self.assertEqual(check_by_id(r_missing, "existing_evidence")["status"], "UNVERIFIED")
            self.assertIsNone(r_missing["sharing_sensitivity"])
            self.assert_json_roundtrip(r_missing)

        # include_evidence=False -> SKIPPED, no evidence warnings and no cross-scale sensitivity.
        r_skip = run(make_project())
        self.assertEqual(r_skip["existing_evidence"]["status"], "SKIPPED")
        self.assertIsNone(r_skip["sharing_sensitivity"])

    def test_module_imports_and_runtime_have_no_solver_or_network(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        self.assertEqual(roots & FORBIDDEN_IMPORT_ROOTS, set(), "forbidden solver/network imports")
        demo = json.loads(DEMO_PROJECT_PATH.read_text(encoding="utf-8"))
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network forbidden")):
            result = vd.design_vias(demo, {"search": False, "include_evidence": True})
        self.assertTrue(result["ok"])
        self.assertFalse(result["provenance"]["solver_invoked"])
        self.assertFalse(result["provenance"]["network_invoked"])
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        self.assertEqual(result["hardware_status"], "NOT_RELEASED")
        self.assertEqual(vd.HARDWARE_STATUS, "NOT_RELEASED")
        self.assertIs(vd.optimize_vias, vd.design_vias)
        for mod in (
            "planarmag.geometry.via_array",
            "planarmag.optimization.via_optimizer",
            "planarmag.optimization.sharing_budget",
            "planarmag.analytical.conductor",
        ):
            self.assertIn(mod, result["provenance"]["reused_modules"])

    def test_demo_project_defaults_full_search_json_and_alias(self) -> None:
        demo = json.loads(DEMO_PROJECT_PATH.read_text(encoding="utf-8"))
        r = vd.optimize_vias(demo)  # alias, default options (search=True, evidence on)
        self.assertTrue(REQUIRED_TOP_LEVEL.issubset(r.keys()))
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "PARTIAL")  # missing current & sharing data -> honest partial
        inp = r["inputs"]
        # Demo project defaults are read without inventing missing fields.
        self.assertEqual(inp["type"], "through")
        self.assertEqual(inp["count"], 6)
        self.assertAlmostEqual(inp["finished_diameter_m"], 0.30e-3, places=15)
        self.assertAlmostEqual(inp["plating_m"], 25e-6, places=15)
        self.assertAlmostEqual(inp["board_thickness_m"], 1.6e-3, places=15)
        self.assertAlmostEqual(inp["effective_length_m"], 1.6e-3, places=15)
        self.assertEqual(inp["n_layers"], 4)
        self.assertEqual(inp["layer_span"], [1, 4])
        self.assertAlmostEqual(inp["pitch_x_m"], 1.0e-3, places=15)
        self.assertEqual(inp["arrangement"], "rect")
        self.assertEqual(inp["location"]["kind"], "near_core_leg")
        self.assertAlmostEqual(inp["rho20_ohm_m"], 1.0 / 58e6, places=20)
        # No winding/copper temperature in demo -> project.max_temp_c=100 C used with explicit warning.
        self.assertEqual(inp["temperature_c"], 100.0)
        self.assertEqual(inp["temperature_source"], "project.max_temp_c")
        self.assertAlmostEqual(inp["rho_ohm_m"], rho_ref(100.0), places=20)
        self.assertIsNone(inp["current_total_a"])
        self.assertEqual(inp["sharing_mode"], "none")
        self.assertAlmostEqual(inp["j_max_a_mm2"], 20.0, places=12)
        b = r["baseline"]
        self.assertAlmostEqual(b["r_dc_single_mohm"], 1.4205165475649004, places=9)
        self.assertAlmostEqual(b["r_group_effective_mohm"], 1.4205165475649004 / 6.0, places=9)
        self.assertAlmostEqual(b["effective_area_mm2"], 5.04, places=9)
        self.assertEqual(b["checks"]["drc"]["status"], "PASS")
        self.assertEqual(b["sharing"]["status"], "IDEAL_EQUAL_SHARING_ASSUMED_UNVERIFIED")
        self.assertEqual(r["direct_copper"]["status"], "NOT_APPLICABLE_CROSS_LAYER")
        self.assertTrue(r["layer_transition"]["required"])
        self.assertEqual(r["layer_transition"]["location"], "near_core_leg")
        self.assertIsNotNone(r["selected"])
        self.assertEqual(r["selected"]["type"], "through")
        self.assertTrue(r["selected"]["feasible"])
        self.assertEqual(r["existing_evidence"]["status"], "AVAILABLE")
        self.assertTrue(r["search"]["ran"])
        self.assertGreater(r["search"]["feasible"], 0)
        self.assertGreater(len(r["candidates"]), 0)
        self.assertTrue(any("max_temp_c" in a for a in r["assumptions"]))
        self.assertTrue(any("教学规则" in w for w in r["warnings"]))
        self.assertIn("不是通用标准", r["statement"])
        # JSON serializable without NaN/Infinity.
        text = self.assert_json_roundtrip(r)
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)
        # Selected candidate carries explicit layout centers for geometry handoff; candidates stay finite.
        self.assertEqual(len(r["selected"]["centers_m"]), r["selected"]["count"])
        self.assertTrue(all(math.isfinite(v) for xy in r["selected"]["centers_m"] for v in xy))


if __name__ == "__main__":
    unittest.main()
