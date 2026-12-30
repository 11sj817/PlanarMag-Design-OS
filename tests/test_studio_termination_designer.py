"""Offline tests for the Studio V1 termination / copper lead-out designer.

All tests are offline: no FEMM/Maxwell/PLECS/AEDT, no RPC/network, no file
writes.  Existing PM020 evidence files (T16/T15/main report) are only read for
cross-checking the embedded read-only summary.
"""

from __future__ import annotations

import ast
import copy
import json
import math
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from planarmag.analytical.conductor import copper_resistivity, via_barrel_area, via_dc_resistance
from planarmag.core.constants import MU_0_H_PER_M
from planarmag.studio import termination_designer as td
from planarmag.studio.termination_designer import (
    HARDWARE_STATUS,
    TOP_LEVEL_KEYS,
    design_terminations,
    render_termination_svg,
    termination_table,
)

ROOT = Path(__file__).resolve().parents[1]
DEMO_PATH = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
MODULE_PATH = ROOT / "src" / "planarmag" / "studio" / "termination_designer.py"
T16_JSON = ROOT / "artifacts" / "runs" / "PM020-OC20-20261229" / "tasks" / "T16" / "analysis.json"
T15_REPORT = ROOT / "artifacts" / "runs" / "PM020-OC20-20261229" / "tasks" / "T15" / "report.md"
PM020_REPORT = ROOT / "artifacts" / "runs" / "PM020-OC20-20261229" / "最终中文主报告.md"


def demo_project() -> dict:
    return json.loads(DEMO_PATH.read_text(encoding="utf-8"))


def schemes_by_id(result: dict) -> dict[str, dict]:
    return {s["id"]: s for s in result["schemes"]}


def checks_by_name(result: dict) -> dict[str, dict]:
    return {c["name"]: c for c in result["checks"]}


def rel_close(a: float, b: float, rel: float = 1e-9) -> bool:
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-30)


def rho_demo() -> float:
    return 1.0 / 58.0e6


class TestContractAndDemoBaseline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = demo_project()
        cls.result = design_terminations(cls.project)

    def test_top_level_contract_exact_keys_and_hardware(self):
        r = self.result
        self.assertEqual(set(r.keys()), set(TOP_LEVEL_KEYS))
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertEqual(HARDWARE_STATUS, "NOT_RELEASED")
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "PARTIAL")
        self.assertIsInstance(r["schemes"], list)
        self.assertGreaterEqual(len(r["schemes"]), 4)
        self.assertEqual([s["id"] for s in r["schemes"]], ["C1", "C2", "C3", "C3B", "C4"])
        self.assertEqual(r["selected"]["scheme_id"], "C2")
        self.assertEqual(r["selected"]["secondary"], "C2")
        self.assertEqual(r["selected"]["primary"], "C4")
        self.assertEqual(r["selected"]["hardware"], "NOT_RELEASED")
        self.assertEqual(r["selected"]["status"], "PROVISIONAL_RESEARCH_RECOMMENDATION")
        for s in r["schemes"]:
            self.assertEqual(s["hardware"], "NOT_RELEASED")
        self.assertTrue(any("NOT_RELEASED" in a for a in r["assumptions"]))

    def test_json_roundtrip_without_nan(self):
        text = json.dumps(self.result, ensure_ascii=False, allow_nan=False)
        loaded = json.loads(text)
        self.assertEqual(loaded, self.result)
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)

    def test_demo_fixed_basis_and_currents(self):
        r = self.result
        i_out = 100.0 / 12.0
        for sid in ("C1", "C2", "C3", "C3B"):
            s = schemes_by_id(r)[sid]
            fb = s["fixed_basis"]
            self.assertAlmostEqual(fb["current_a"], i_out, places=12)
            self.assertAlmostEqual(fb["copper_thickness_m"], 70e-6, places=12)
            self.assertEqual(fb["secondary_parallel_layers_effective"], 2)
            self.assertAlmostEqual(fb["winding_width_m"], 6e-3, places=12)
            self.assertAlmostEqual(fb["rho_ohm_m"], 1.0 / 58e6, places=18)
            self.assertAlmostEqual(fb["via_finished_diameter_m"], 0.30e-3, places=12)
            self.assertAlmostEqual(fb["via_plating_m"], 25e-6, places=12)
            self.assertAlmostEqual(fb["via_outer_diameter_m"], 0.35e-3, places=12)
            self.assertAlmostEqual(fb["via_pitch_m"], 1.0e-3, places=12)
        c4 = schemes_by_id(r)["C4"]
        self.assertAlmostEqual(c4["current_a"], 2.170, places=12)
        self.assertAlmostEqual(c4["fixed_basis"]["current_a"], 2.170, places=12)

    def test_hand_calculated_geometry_resistance_and_loss(self):
        r = self.result
        by = schemes_by_id(r)
        rho = rho_demo()
        t = 70e-6
        W = 6e-3
        L = 2e-3
        w1 = W / 4.0
        I = 100.0 / 12.0

        # C1: straight single-side, b=1, n_par=2: R_dc = 2*rho*L/(n_par*t*w1) = rho*L/(t*w1)
        c1 = by["C1"]
        exp_r_c1 = rho * L / (t * w1)
        self.assertTrue(rel_close(c1["resistance"]["r_dc_ohm"], exp_r_c1))
        self.assertTrue(rel_close(c1["loss"]["p_dc_w"], I * I * exp_r_c1))
        self.assertTrue(rel_close(c1["current_density"]["j_local_max_a_per_m2"], (I / 2.0) / (w1 * t)))
        self.assertAlmostEqual(c1["current_density"]["j_local_max_a_per_mm2"], 39.6825396825, places=6)
        self.assertAlmostEqual(c1["geometry"]["width_min_m"], 1.5e-3, places=12)
        self.assertAlmostEqual(c1["geometry"]["length_m"], 2e-3, places=12)
        self.assertAlmostEqual(c1["area"]["copper_area_m2"], 12.0e-6, places=12)
        self.assertAlmostEqual(c1["area"]["sr_pads_area_m2"], 2 * (1.5e-3 + 2 * 0.15e-3) * 1.0e-3, places=12)
        self.assertAlmostEqual(c1["geometry"]["loop_area_m2"], 76.0e-6, places=12)
        exp_l_c1 = MU_0_H_PER_M * 76.0e-6 / (2 * w1)
        self.assertTrue(rel_close(c1["inductance"]["loop_inductance_h"], exp_l_c1))
        self.assertAlmostEqual(c1["inductance"]["loop_inductance_nh"], 31.834805556, places=5)

        # C2: 2 parallel branches per terminal on opposite sides -> R_dc = rho*L/(n_par*t*w1) (half of C1)
        c2 = by["C2"]
        exp_r_c2 = rho * L / (2.0 * t * w1)
        self.assertTrue(rel_close(c2["resistance"]["r_dc_ohm"], exp_r_c2))
        self.assertTrue(rel_close(c2["resistance"]["r_dc_ohm"], 0.5 * c1["resistance"]["r_dc_ohm"]))
        self.assertTrue(rel_close(c2["loss"]["p_dc_w"], I * I * exp_r_c2))
        self.assertAlmostEqual(c2["loss"]["p_dc_w"], 0.0114030286444, places=12)
        self.assertAlmostEqual(c2["current_density"]["j_local_max_a_per_mm2"], 19.8412698413, places=6)
        self.assertAlmostEqual(c2["area"]["copper_area_m2"], 24.0e-6, places=12)
        self.assertAlmostEqual(c2["geometry"]["loop_area_m2"], 96.0e-6, places=12)
        exp_l_c2 = MU_0_H_PER_M * 96.0e-6 / (4 * w1)
        self.assertTrue(rel_close(c2["inductance"]["loop_inductance_h"], exp_l_c2))
        self.assertEqual(len(c2["geometry"]["leads"]), 4)
        self.assertEqual(len(c2["geometry"]["sr_pad_placeholder"]["pads"]), 2)

        # C3: linear expand w_start=1.5 mm -> w_end=2.75 mm; R_dc = 2*rho/(2t)*L/(w1-w0)*ln(w1/w0)
        c3 = by["C3"]
        w_end = W / 2.0 - 0.25e-3
        self.assertAlmostEqual(w_end, 2.75e-3, places=12)
        exp_r_c3 = 2.0 * rho / (2.0 * t) * (L / (w_end - w1)) * math.log(w_end / w1)
        self.assertTrue(rel_close(c3["resistance"]["r_dc_ohm"], exp_r_c3))
        self.assertAlmostEqual(c3["resistance"]["r_dc_ohm"] * 1e3, 0.238871252639, places=9)
        self.assertAlmostEqual(c3["area"]["copper_area_m2"], 2 * 2 * L * 0.5 * (w1 + w_end), places=12)
        self.assertAlmostEqual(c3["area"]["copper_area_m2"], 17.0e-6, places=12)
        self.assertAlmostEqual(c3["geometry"]["taper_angle_deg"], math.degrees(math.atan((w_end - w1) / L)), places=9)
        self.assertAlmostEqual(c3["geometry"]["taper_angle_deg"], 32.0053832081, places=6)
        self.assertEqual(c3["geometry"]["corner_style"], "fillet")
        self.assertAlmostEqual(c3["geometry"]["corner_radius_m"], 0.5e-3, places=12)

        # C3B: abrupt step, same area as C3, R = 2*rho/(2t)*((L/2)/w0 + (L/2)/w1)
        c3b = by["C3B"]
        exp_r_c3b = 2.0 * rho / (2.0 * t) * ((L / 2.0) / w1 + (L / 2.0) / w_end)
        self.assertTrue(rel_close(c3b["resistance"]["r_dc_ohm"], exp_r_c3b))
        self.assertGreater(c3b["resistance"]["r_dc_ohm"], c3["resistance"]["r_dc_ohm"])
        self.assertAlmostEqual(c3b["area"]["copper_area_m2"], c3["area"]["copper_area_m2"], places=15)
        self.assertEqual(c3b["geometry"]["taper_style"], "abrupt_step")
        self.assertEqual(c3b["geometry"]["corner_style"], "square_90")
        self.assertAlmostEqual(c3b["geometry"]["taper_angle_deg"], 90.0, places=12)

    def test_geometry_positive_and_coordinates_consistent(self):
        for s in self.result["schemes"]:
            geo = s["geometry"]
            for key in ("length_m", "width_min_m", "width_max_m", "copper_area_m2", "occupied_area_m2"):
                self.assertGreater(geo[key], 0.0, f"{s['id']} {key}")
            self.assertGreater(s["resistance"]["r_dc_ohm"], 0.0)
            self.assertGreater(s["loss"]["p_dc_w"], 0.0)
            self.assertGreater(s["current_density"]["j_local_max_a_per_m2"], 0.0)
            if s["domain"] == "secondary_exit":
                self.assertGreater(geo["loop_area_m2"], 0.0)
                self.assertGreater(s["inductance"]["loop_inductance_h"], 0.0)
                bbox = geo["bounding_box_m"]
                self.assertGreater(bbox["x_max_m"], bbox["x_min_m"])
                self.assertGreater(bbox["y_max_m"], bbox["y_min_m"])
                for ld in geo["leads"]:
                    self.assertGreaterEqual(ld["width_start_m"], geo["width_min_m"])
                    self.assertLessEqual(ld["width_end_m"], geo["width_max_m"])
                    self.assertLess(ld["x_min_m"], ld["x_max_m"])
                    self.assertLess(ld["y_min_m"], ld["y_max_m"])
                    self.assertGreater(ld["length_m"], 0.0)
        # C3 pads must not overlap (inner gap 0.5 mm, margin 0.15 mm each side -> 0.2 mm gap).
        c3_pads = schemes_by_id(self.result)["C3"]["geometry"]["sr_pad_placeholder"]["pads"]
        self.assertGreater(c3_pads[1]["x_min_m"] - c3_pads[0]["x_max_m"], 0.0)
        self.assertAlmostEqual(c3_pads[1]["x_min_m"] - c3_pads[0]["x_max_m"], 0.2e-3, places=12)

    def test_taper_concentrated_and_distributed_differences(self):
        by = schemes_by_id(self.result)
        c1, c2, c3, c3b = by["C1"], by["C2"], by["C3"], by["C3B"]
        self.assertLess(c2["resistance"]["r_dc_ohm"], c3["resistance"]["r_dc_ohm"])
        self.assertLess(c3["resistance"]["r_dc_ohm"], c3b["resistance"]["r_dc_ohm"])
        self.assertLess(c3b["resistance"]["r_dc_ohm"], c1["resistance"]["r_dc_ohm"])
        self.assertLess(c2["current_density"]["j_local_max_a_per_m2"], c1["current_density"]["j_local_max_a_per_m2"])
        self.assertLess(c2["inductance"]["loop_inductance_h"], c3["inductance"]["loop_inductance_h"])
        self.assertLess(c3["inductance"]["loop_inductance_h"], c1["inductance"]["loop_inductance_h"])
        self.assertGreater(c2["area"]["copper_area_m2"], c3["area"]["copper_area_m2"])
        self.assertGreater(c3["area"]["copper_area_m2"], c1["area"]["copper_area_m2"])
        # Loop area of C2 is larger (opposite-side span) but its effective width is larger too.
        self.assertGreater(c2["geometry"]["loop_area_m2"], c1["geometry"]["loop_area_m2"])
        self.assertGreater(c2["geometry"]["effective_loop_width_m"], c1["geometry"]["effective_loop_width_m"])
        # C3 has same narrowest width / J at neck as C1, but lower J at the wide end.
        self.assertAlmostEqual(c1["current_density"]["j_local_max_a_per_mm2"], c3["current_density"]["j_local_max_a_per_mm2"], places=12)
        self.assertLess(c3["current_density"]["j_at_widest_a_per_mm2"], c3["current_density"]["j_at_narrowest_a_per_mm2"])

    def test_j_limit_selection_and_scores(self):
        r = self.result
        by = schemes_by_id(r)
        self.assertTrue(by["C2"]["current_density"]["j_limit_pass"])
        for sid in ("C1", "C3", "C3B", "C4"):
            self.assertFalse(by[sid]["current_density"]["j_limit_pass"])
        self.assertAlmostEqual(by["C1"]["current_density"]["j_limit_ratio"], 39.6825396825 / 20.0, places=6)
        scores = {s["id"]: s["score"]["total"] for s in r["schemes"]}
        self.assertEqual(max((s for s in r["schemes"] if s["domain"] == "secondary_exit"), key=lambda s: s["score"]["total"])["id"], "C2")
        self.assertEqual(max(scores, key=lambda k: scores[k] if k != "C4" else -1.0), "C2")
        self.assertEqual(by["C2"]["score"]["rank"], 1)
        self.assertEqual(by["C1"]["score"]["rank"], 2)
        self.assertEqual(by["C3"]["score"]["rank"], 3)
        self.assertEqual(by["C3B"]["score"]["rank"], 4)
        self.assertEqual(by["C4"]["score"]["rank"], 1)
        weights = by["C2"]["score"]["weights"]
        self.assertAlmostEqual(sum(weights.values()), 1.0, places=12)
        dims = by["C2"]["score"]["dimensions"]
        recomputed = sum(weights[k] * dims[k] for k in weights)
        self.assertAlmostEqual(by["C2"]["score"]["total"], recomputed, places=10)
        self.assertIn("PROVISIONAL_RESEARCH_RECOMMENDATION", r["selected"]["status"])
        rationale = " ".join(r["selected"]["rationale"])
        self.assertIn("C2", rationale)
        self.assertIn("T07", rationale)
        self.assertIn("NOT_RELEASED", rationale)

    def test_comparisons_vs_baseline_and_taper(self):
        r = self.result
        comps = {c["comparison_id"]: c for c in r["comparisons"]}
        c2 = comps["C2_vs_C1"]["deltas"]
        self.assertAlmostEqual(c2["r_dc_pct"], -50.0, places=9)
        self.assertAlmostEqual(c2["p_dc_pct"], -50.0, places=9)
        self.assertAlmostEqual(c2["j_local_max_pct"], -50.0, places=9)
        self.assertAlmostEqual(c2["copper_area_pct"], 100.0, places=9)
        self.assertAlmostEqual(c2["loop_inductance_pct"], -36.8421052632, places=6)
        c3 = comps["C3_vs_C1"]["deltas"]
        self.assertLess(c3["r_dc_pct"], 0.0)
        self.assertGreater(c3["r_dc_pct"], -30.0)
        self.assertAlmostEqual(c3["j_local_max_pct"], 0.0, places=9)
        tv = comps["C3_vs_C3B_taper_vs_abrupt"]["deltas"]
        self.assertTrue(tv["same_mean_width_area"])
        self.assertLess(tv["r_dc_pct"], 0.0)
        self.assertAlmostEqual(tv["r_dc_pct"], -5.8707, places=3)
        self.assertIn("C4_through_antipad_vs_no_antipad", comps)
        self.assertIn("model_vs_existing_evidence", comps)

    def test_project_termination_matches(self):
        by = schemes_by_id(self.result)
        self.assertTrue(by["C2"]["matches_project_termination"])
        self.assertTrue(by["C4"]["matches_project_termination"])
        self.assertFalse(by["C1"]["matches_project_termination"])
        self.assertFalse(by["C3"]["matches_project_termination"])
        self.assertFalse(by["C3B"]["matches_project_termination"])
        # Alternative declared schemes flip the match flags.
        p = demo_project()
        p["terminations"]["secondary"] = "single_side_concentrated"
        p["terminations"]["primary"] = "exterior"
        by2 = schemes_by_id(design_terminations(p))
        self.assertTrue(by2["C1"]["matches_project_termination"])
        self.assertFalse(by2["C2"]["matches_project_termination"])
        self.assertFalse(by2["C4"]["matches_project_termination"])

    def test_checks_and_warnings(self):
        r = self.result
        checks = checks_by_name(r)
        self.assertEqual(checks["inputs.present"]["status"], "PASS")
        self.assertEqual(checks["candidates.generated"]["status"], "PASS")
        self.assertEqual(checks["layer_change.through_without_antipad_short"]["status"], "PASS")
        self.assertIn("0.153938", checks["layer_change.through_without_antipad_short"]["detail"])
        self.assertEqual(checks["layer_change.antipad_clearance"]["status"], "PASS")
        self.assertEqual(checks["layer_change.buried_via"]["status"], "UNVERIFIED")
        self.assertEqual(checks["current_density.limit"]["status"], "WARN")
        self.assertIn("C2", checks["current_density.limit"]["detail"])
        self.assertEqual(checks["scope.hardware_not_released"]["status"], "PASS")
        self.assertEqual(checks["C1.j_limit"]["status"], "FAIL")
        self.assertEqual(checks["C2.j_limit"]["status"], "PASS")
        self.assertEqual(checks["C4.j_limit"]["status"], "FAIL")
        warnings = " ".join(r["warnings"])
        self.assertIn("geometry defaults assumed", warnings)
        self.assertIn("current density over limit", warnings)
        self.assertIn("buried_via_length_m not provided", warnings)
        self.assertIn("output_cap=false", warnings)

    def test_selected_unverified_items_and_limitations(self):
        r = self.result
        ids = {u["id"] for u in r["selected"]["unverified"]}
        for required in ("SR_PAD_LAYOUT", "LOCAL_CORNER_CROWDING", "RETURN_PATH_AND_LOOP_L", "AC_LOSS_AND_3D", "THERMAL_HOTSPOT", "INSULATION", "FAB_RULES", "VIA_OPTIMIZATION_T07"):
            self.assertIn(required, ids)
        for item in r["selected"]["unverified"]:
            self.assertEqual(item["status"], "UNVERIFIED")
            self.assertTrue(item["reason"])
            self.assertTrue(item["required_evidence"])
        for s in r["schemes"]:
            self.assertTrue(s["unverified"])
            for item in s["unverified"]:
                self.assertEqual(item["status"], "UNVERIFIED")
        joined = " ".join(r["assumptions"])
        self.assertIn("3-D", joined)
        self.assertIn("不是板厂规则", joined)
        self.assertIn("UNVERIFIED", joined)
        # loop inductance/stored status must not claim 3-D extraction
        self.assertEqual(schemes_by_id(r)["C1"]["inductance"]["status"], "APPROXIMATE_ORDER_OF_MAGNITUDE_NOT_3D")
        self.assertEqual(schemes_by_id(r)["C4"]["inductance"]["status"], "UNVERIFIED_REQUIRES_3D")
        self.assertIsNone(schemes_by_id(r)["C4"]["inductance"]["loop_inductance_h"])


class TestSensitivityAndPlaceholders(unittest.TestCase):
    def test_wider_copper_reduces_resistance_and_current_density(self):
        p = demo_project()
        base = design_terminations(p)
        p2 = demo_project()
        p2["winding"]["foil_width_m"] = 0.012
        wide = design_terminations(p2)
        b, w = schemes_by_id(base), schemes_by_id(wide)
        for sid in ("C1", "C2", "C3", "C3B"):
            self.assertLess(w[sid]["resistance"]["r_dc_ohm"], b[sid]["resistance"]["r_dc_ohm"])
            self.assertLess(w[sid]["current_density"]["j_local_max_a_per_mm2"], b[sid]["current_density"]["j_local_max_a_per_mm2"])
        # C1 R scales inversely with width (doubling W halves R and J).
        self.assertAlmostEqual(w["C1"]["resistance"]["r_dc_ohm"], 0.5 * b["C1"]["resistance"]["r_dc_ohm"], places=15)
        self.assertAlmostEqual(w["C1"]["current_density"]["j_local_max_a_per_mm2"], 0.5 * b["C1"]["current_density"]["j_local_max_a_per_mm2"], places=12)
        self.assertAlmostEqual(w["C2"]["resistance"]["r_dc_ohm"], 0.5 * b["C2"]["resistance"]["r_dc_ohm"], places=15)
        # geometry override winding_width_m has the same effect.
        w_opt = design_terminations(demo_project(), {"geometry": {"winding_width_m": 0.012}})
        self.assertAlmostEqual(w_opt["schemes"][0]["resistance"]["r_dc_ohm"], w["C1"]["resistance"]["r_dc_ohm"], places=18)

    def test_longer_lead_increases_resistance_linearly(self):
        base = design_terminations(demo_project())
        longer = design_terminations(demo_project(), {"geometry": {"lead_length_m": 0.004}})
        b, l = schemes_by_id(base), schemes_by_id(longer)
        self.assertAlmostEqual(l["C1"]["resistance"]["r_dc_ohm"], 2.0 * b["C1"]["resistance"]["r_dc_ohm"], places=15)
        self.assertAlmostEqual(l["C1"]["loss"]["p_dc_w"], 2.0 * b["C1"]["loss"]["p_dc_w"], places=15)
        self.assertAlmostEqual(l["C1"]["geometry"]["loop_area_m2"], 72e-6 + 2e-3 * 2.0 * 2.0e-3, places=15)
        # C4 via resistance does not depend on secondary lead length.
        self.assertAlmostEqual(l["C4"]["resistance"]["r_dc_ohm"], b["C4"]["resistance"]["r_dc_ohm"], places=18)

    def test_sr_pad_and_output_cap_placeholders(self):
        base = design_terminations(demo_project())
        c1 = schemes_by_id(base)["C1"]
        sr = c1["geometry"]["sr_pad_placeholder"]
        self.assertTrue(sr["present"])
        self.assertEqual(sr["status"], "ASSUMED_PLACEHOLDER")
        self.assertEqual(sr["count"], 2)
        self.assertAlmostEqual(sr["area_m2"], 3.6e-6, places=12)  # 2 * (1.5+0.3) mm * 1.0 mm
        self.assertAlmostEqual(sr["pad_to_pad_gap_m"], 0.2e-3, places=12)
        oc = c1["geometry"]["output_cap_placeholder"]
        self.assertFalse(oc["present"])
        self.assertEqual(oc["status"], "NOT_REQUESTED")
        self.assertEqual(c1["area"]["output_cap_area_m2"], 0.0)
        self.assertAlmostEqual(c1["area"]["occupied_area_m2"], 12e-6 + 3.6e-6, places=12)

        # Disable SR pads -> occupied area drops by pad area.
        p = demo_project()
        p["terminations"]["sr_pads"] = False
        no_pad = schemes_by_id(design_terminations(p))["C1"]
        self.assertFalse(no_pad["geometry"]["sr_pad_placeholder"]["present"])
        self.assertEqual(no_pad["geometry"]["sr_pad_placeholder"]["status"], "NOT_REQUESTED")
        self.assertAlmostEqual(no_pad["area"]["occupied_area_m2"], 12e-6, places=12)

        # Enable output cap -> placeholder 3.2x1.6 mm added, counted in occupied area & bbox.
        p = demo_project()
        p["terminations"]["output_cap"] = True
        cap_on = schemes_by_id(design_terminations(p))["C1"]
        cap = cap_on["geometry"]["output_cap_placeholder"]
        self.assertTrue(cap["present"])
        self.assertEqual(cap["status"], "ASSUMED_PLACEHOLDER")
        self.assertAlmostEqual(cap["area_m2"], 3.2e-3 * 1.6e-3, places=15)
        self.assertAlmostEqual(cap_on["area"]["output_cap_area_m2"], 5.12e-6, places=15)
        self.assertAlmostEqual(cap_on["area"]["occupied_area_m2"], 12e-6 + 3.6e-6 + 5.12e-6, places=12)
        self.assertAlmostEqual(cap_on["geometry"]["bounding_box_m"]["y_max_m"], cap["rect"]["y_max_m"], places=15)
        self.assertGreater(cap_on["geometry"]["bounding_box_m"]["y_max_m"], c1["geometry"]["bounding_box_m"]["y_max_m"])
        # C2 has larger pads (terminal envelope 3.5 mm + 0.3 mm margin = 3.8 mm x 1.0 mm, 2 pads)
        c2 = schemes_by_id(design_terminations(demo_project()))["C2"]
        self.assertAlmostEqual(c2["geometry"]["sr_pad_placeholder"]["area_m2"], 2 * 3.8e-3 * 1.0e-3, places=12)
        self.assertAlmostEqual(c2["area"]["occupied_area_m2"], 24e-6 + 7.6e-6, places=12)

    def test_missing_sr_pads_or_output_cap_flag_is_unverified_not_fabricated(self):
        p = demo_project()
        p["terminations"].pop("sr_pads")
        p["terminations"].pop("output_cap")
        r = design_terminations(p)
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "PARTIAL")
        c1 = schemes_by_id(r)["C1"]
        self.assertEqual(c1["geometry"]["sr_pad_placeholder"]["status"], "UNVERIFIED")
        self.assertFalse(c1["geometry"]["sr_pad_placeholder"]["present"])
        self.assertEqual(c1["geometry"]["sr_pad_placeholder"]["area_m2"], 0.0)
        self.assertEqual(c1["geometry"]["output_cap_placeholder"]["status"], "UNVERIFIED")
        self.assertEqual(c1["area"]["occupied_area_m2"], 12e-6)
        self.assertEqual(c1["geometry"]["occupied_area_status"], "PARTIAL_UNVERIFIED_PLACEHOLDERS")
        ids = {u["id"] for u in r["selected"]["unverified"]}
        self.assertIn("SR_PADS_UNSPECIFIED", ids)
        self.assertIn("OUTPUT_CAP_UNSPECIFIED", ids)
        warnings = " ".join(r["warnings"])
        self.assertIn("sr_pads missing", warnings)
        self.assertIn("output_cap missing", warnings)
        checks = checks_by_name(r)
        self.assertEqual(checks["sr_pads.placeholder"]["status"], "UNVERIFIED")
        self.assertEqual(checks["output_cap.placeholder"]["status"], "UNVERIFIED")

    def test_missing_frequency_marks_ac_context_unverified(self):
        p = demo_project()
        p.pop("frequency_hz")
        p.pop("switching_frequency_hz")
        r = design_terminations(p)
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "PARTIAL")
        self.assertTrue(any("frequency_hz" in w for w in r["warnings"]))
        ids = {u["id"] for u in r["selected"]["unverified"]}
        self.assertIn("FREQUENCY_SKIN_DEPTH", ids)
        # Without frequency the DC R_dc is still computed.
        self.assertAlmostEqual(schemes_by_id(r)["C1"]["resistance"]["r_dc_ohm"] * 1e3, 0.328407224959, places=9)

    def test_missing_sigma_uses_builtin_copper_constants_with_warning(self):
        p = demo_project()
        p["winding"].pop("sigma_s_m")
        p["vias"].pop("sigma_s_m")
        p["winding_temp_c"] = 100.0
        r = design_terminations(p)
        self.assertTrue(r["ok"])
        self.assertTrue(any("rho from built-in annealed copper constants" in w for w in r["warnings"]))
        rho100 = copper_resistivity(100.0)
        exp_r_c1 = rho100 * 2e-3 / (70e-6 * 1.5e-3)
        self.assertTrue(rel_close(schemes_by_id(r)["C1"]["resistance"]["r_dc_ohm"], exp_r_c1))
        self.assertGreater(schemes_by_id(r)["C1"]["resistance"]["r_dc_ohm"], 0.328407224959e-3)

    def test_custom_geometry_override_and_project_geometry(self):
        r = design_terminations(demo_project(), {"geometry": {"lead_length_m": 0.003, "lead_gap_m": 0.0006, "sr_pad_length_m": 0.0015}})
        c1 = schemes_by_id(r)["C1"]
        self.assertAlmostEqual(c1["geometry"]["length_m"], 0.003, places=12)
        self.assertAlmostEqual(c1["geometry"]["lead_gap_m"], 0.0006, places=12)
        self.assertAlmostEqual(c1["resistance"]["r_dc_ohm"], 1.5 * 0.328407224959e-3, places=12)
        self.assertAlmostEqual(c1["area"]["sr_pads_area_m2"], 2 * (1.5e-3 + 2 * 0.15e-3) * 1.5e-3, places=12)
        # project.terminations.geometry is honoured, options.geometry has priority.
        p = demo_project()
        p["terminations"]["geometry"] = {"lead_length_m": 0.0025}
        r2 = design_terminations(p)
        self.assertAlmostEqual(schemes_by_id(r2)["C1"]["geometry"]["length_m"], 0.0025, places=12)
        r3 = design_terminations(p, {"geometry": {"lead_length_m": 0.004}})
        self.assertAlmostEqual(schemes_by_id(r3)["C1"]["geometry"]["length_m"], 0.004, places=12)


class TestLayerChangeAndCounterexamples(unittest.TestCase):
    def test_c4_hand_calculation_and_via_options(self):
        r = design_terminations(demo_project())
        c4 = schemes_by_id(r)["C4"]
        rho = rho_demo()
        d_fin, plating, L_via = 0.30e-3, 25e-6, 1.6e-3
        area = via_barrel_area(d_fin, plating)
        r_via = via_dc_resistance(d_fin, plating, L_via, rho)
        self.assertAlmostEqual(area, 0.0255254403104e-6, places=18)
        self.assertAlmostEqual(area * 1e6, 0.0255254403104, places=10)
        self.assertTrue(rel_close(c4["resistance"]["r_dc_ohm"], r_via))
        self.assertAlmostEqual(c4["resistance"]["r_dc_ohm"] * 1e3, 1.08073383107, places=9)
        self.assertAlmostEqual(c4["loss"]["p_dc_w"], 2.170**2 * r_via, places=15)
        self.assertAlmostEqual(c4["loss"]["p_dc_two_transitions_w"], 2 * c4["loss"]["p_dc_w"], places=15)
        self.assertAlmostEqual(c4["resistance"]["r_two_transitions_through_ohm"], 2 * r_via, places=15)
        j_barrel = 2.170 / area
        self.assertTrue(rel_close(c4["current_density"]["j_barrel_a_per_m2"], j_barrel))
        self.assertAlmostEqual(c4["current_density"]["j_barrel_a_per_mm2"], 85.0132249869, places=6)
        self.assertFalse(c4["current_density"]["j_limit_pass"])
        self.assertAlmostEqual(c4["geometry"]["width_min_m"], area / 70e-6, places=14)
        self.assertAlmostEqual(c4["geometry"]["width_min_m"] * 1e3, 0.364649147292, places=9)
        self.assertEqual(c4["domain"], "primary_layer_change")
        self.assertTrue(c4["matches_project_termination"])
        vo = c4["via_options"]
        th = vo["through_antipad"]
        self.assertAlmostEqual(th["antipad_clearance_m"], 0.10e-3, places=12)
        self.assertAlmostEqual(th["antipad_diameter_m"], 0.55e-3, places=12)
        self.assertEqual(th["geometry_check"], "PASS_ASSUMED_CLEARANCE")
        self.assertEqual(th["antipad_clearance_source"], "ASSUMED_DEFAULT")
        self.assertAlmostEqual(th["copper_removed_per_outer_layer_m2"] * 1e6, 0.237582944428, places=9)
        self.assertEqual(th["needs_antipad_on_layers"], ["S1", "S2"])
        self.assertIsNone(c4["geometry"]["via_geometry"]["via_xy_m"])
        self.assertEqual(c4["geometry"]["via_geometry"]["via_xy_status"], "UNVERIFIED_NOT_IN_PROJECT")
        self.assertIsNone(c4["geometry"]["loop_area_m2"])
        self.assertEqual(c4["geometry"]["loop_area_status"], "UNVERIFIED_3D_VERTICAL_TRANSITION")

    def test_through_without_antipad_short_counterexample_matches_T15(self):
        r = design_terminations(demo_project())
        c4 = schemes_by_id(r)["C4"]
        ce = c4["via_options"]["no_antipad_counterexample"]
        expected_per_layer = math.pi * 0.35e-3 * 70e-6
        expected_total = 2.0 * expected_per_layer
        self.assertTrue(rel_close(ce["contact_area_per_outer_layer_m2"], expected_per_layer))
        self.assertTrue(rel_close(ce["total_contact_area_m2"], expected_total))
        self.assertAlmostEqual(ce["total_contact_area_m2"] * 1e6, 0.153938040026, places=9)
        self.assertAlmostEqual(ce["total_contact_area_m2"] * 1e6, 0.153938, places=6)
        self.assertEqual(ce["status"], "FAIL_SHORT")
        checks = checks_by_name(r)
        self.assertEqual(checks["layer_change.through_without_antipad_short"]["status"], "PASS")
        ev = {i["id"]: i for i in r["existing_evidence"]["items"]}
        t15 = ev["T15_PRIMARY_THROUGH_VIA_SHORT"]["facts"]
        self.assertAlmostEqual(t15["through_via_no_antipad_short_area_mm2"], ce["total_contact_area_m2"] * 1e6, places=12)
        self.assertAlmostEqual(t15["assumed_radial_gap_mm_example"], 0.10, places=12)
        self.assertAlmostEqual(t15["example_antipad_diameter_mm"], 0.55, places=12)

    def test_zero_clearance_fails_geometry_check(self):
        r = design_terminations(demo_project(), {"geometry": {"antipad_clearance_m": 0.0}})
        c4 = schemes_by_id(r)["C4"]
        th = c4["via_options"]["through_antipad"]
        self.assertAlmostEqual(th["antipad_diameter_m"], 0.35e-3, places=15)
        self.assertEqual(th["geometry_check"], "FAIL_SHORT")
        self.assertEqual(c4["status"], "FAIL_GEOMETRY")
        self.assertIn("ANTIPAD_SHORT", c4["risk"]["flags"])
        checks = checks_by_name(r)
        self.assertEqual(checks["layer_change.antipad_clearance"]["status"], "FAIL")
        # tiny positive clearance is geometrically positive but flagged tight.
        r2 = design_terminations(demo_project(), {"geometry": {"antipad_clearance_m": 0.01e-3}})
        c4b = schemes_by_id(r2)["C4"]
        self.assertEqual(c4b["via_options"]["through_antipad"]["geometry_check"], "PASS_TIGHT_ASSUMED_CLEARANCE")
        self.assertEqual(checks_by_name(r2)["layer_change.antipad_clearance"]["status"], "WARN")

    def test_buried_via_length_missing_unverified_and_provided_computed(self):
        r = design_terminations(demo_project())
        c4 = schemes_by_id(r)["C4"]
        bu = c4["via_options"]["buried"]
        self.assertIsNone(bu["barrel_length_m"])
        self.assertIsNone(bu["r_dc_single_ohm"])
        self.assertEqual(bu["status"], "UNVERIFIED_MISSING_STACKUP_LENGTH")
        self.assertEqual(checks_by_name(r)["layer_change.buried_via"]["status"], "UNVERIFIED")
        self.assertIn("BURIED_VIA_LENGTH", {u["id"] for u in r["selected"]["unverified"]})
        # Provide an explicit buried length (geometry override, not fabricated).
        r2 = design_terminations(demo_project(), {"geometry": {"buried_via_length_m": 0.18e-3}})
        c4b = schemes_by_id(r2)["C4"]
        bu2 = c4b["via_options"]["buried"]
        rho = rho_demo()
        exp = rho * 0.18e-3 / via_barrel_area(0.30e-3, 25e-6)
        self.assertAlmostEqual(bu2["barrel_length_m"], 0.18e-3, places=15)
        self.assertTrue(rel_close(bu2["r_dc_single_ohm"], exp))
        self.assertAlmostEqual(bu2["r_dc_single_ohm"] * 1e3, 0.121582555996, places=9)
        self.assertEqual(bu2["status"], "COMPUTED_LENGTH_FROM_INPUT")
        self.assertEqual(checks_by_name(r2)["layer_change.buried_via"]["status"], "PASS")
        comps = {c["comparison_id"]: c for c in r2["comparisons"]}
        deltas = comps["C4_through_antipad_vs_buried"]["deltas"]
        self.assertAlmostEqual(deltas["r_dc_buried_vs_through_pct"], (0.18 / 1.6 - 1.0) * 100.0, places=9)
        self.assertIn(">=2", bu2["process"])

    def test_c4_uses_primary_layer_currents_not_secondary(self):
        p = demo_project()
        p["winding"]["layer_currents_a"] = {"P1": 3.0, "P2": 3.0, "S1": 4.17, "S2": 4.17}
        r = design_terminations(p)
        c4 = schemes_by_id(r)["C4"]
        self.assertAlmostEqual(c4["current_a"], 3.0, places=12)
        self.assertAlmostEqual(c4["loss"]["p_dc_w"], 3.0**2 * c4["resistance"]["r_dc_ohm"], places=15)
        # C1 still uses P_out/V_out.
        self.assertAlmostEqual(schemes_by_id(r)["C1"]["current_a"], 100.0 / 12.0, places=12)

    def test_primary_current_fallback_and_layer_sequence_alias(self):
        p = demo_project()
        p["winding"].pop("layer_currents_a")
        r = design_terminations(p)
        self.assertTrue(r["ok"])
        # Demo project supplies winding.primary_current_rms_a=2.170 as fallback.
        self.assertAlmostEqual(schemes_by_id(r)["C4"]["current_a"], 2.170, places=12)
        self.assertTrue(any("using winding.primary_current_rms_a" in w for w in r["warnings"]))
        # Remove primary_current_rms_a -> derived from P_out/V_out * N_s/N_p = (100/12)*(1/4)
        p2 = demo_project()
        p2["winding"].pop("layer_currents_a")
        p2["winding"].pop("primary_current_rms_a")
        r2 = design_terminations(p2)
        self.assertTrue(r2["ok"])
        self.assertAlmostEqual(schemes_by_id(r2)["C4"]["current_a"], (100.0 / 12.0) * 1.0 / 4.0, places=12)
        self.assertTrue(any("derived I_pri" in w for w in r2["warnings"]))
        # layer_sequence alias when sequence is absent.
        p3 = demo_project()
        p3["winding"].pop("sequence")
        r3 = design_terminations(p3)
        self.assertTrue(r3["ok"])
        self.assertEqual(len(r3["schemes"]), 5)


class TestValidationAndMissingInputs(unittest.TestCase):
    def assert_invalid(self, project=None, options=None):
        r = design_terminations(demo_project() if project is None else project, options)
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "INVALID_INPUT")
        self.assertEqual(r["schemes"], [])
        self.assertIsNone(r["selected"])
        self.assertEqual(r["comparisons"], [])
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertEqual(set(r.keys()), set(TOP_LEVEL_KEYS))
        self.assertEqual(checks_by_name(r)["inputs.valid"]["status"], "FAIL")
        self.assertTrue(r["warnings"])
        json.dumps(r, allow_nan=False)
        return r

    def test_invalid_project_and_winding_parameters_rejected(self):
        self.assert_invalid(project=[1, 2, 3])  # type: ignore[arg-type]
        for key in ("output_power_w", "output_voltage_v"):
            for bad in (0.0, -1.0, float("nan"), float("inf"), True, "100"):
                p = demo_project()
                p[key] = bad
                self.assert_invalid(p)
        for key, bad in (
            ("foil_thickness_m", -70e-6),
            ("foil_thickness_m", 0.0),
            ("foil_thickness_m", 0.2),
            ("foil_width_m", -0.006),
            ("foil_width_m", 0.0),
            ("sigma_s_m", -58e6),
            ("sigma_s_m", 0.0),
            ("layers", 0),
            ("layers", 1),
            ("layers", 4.5),
            ("layers", True),
        ):
            p = demo_project()
            p["winding"][key] = bad
            self.assert_invalid(p)
        for key, bad in (
            ("finished_diameter_m", -0.0003),
            ("finished_diameter_m", 0.0),
            ("plating_m", -25e-6),
            ("length_m", 0.0),
            ("pitch_m", -1e-3),
        ):
            p = demo_project()
            p["vias"][key] = bad
            self.assert_invalid(p)

    def test_invalid_negative_geometry_overrides_rejected(self):
        for key, bad in (
            ("lead_length_m", -0.002),
            ("lead_length_m", 0.0),
            ("winding_length_m", -0.01),
            ("lead_gap_m", -0.0005),
            ("corner_radius_m", -0.0005),
            ("sr_pad_length_m", -0.001),
            ("sr_pad_margin_m", -0.0001),
            ("output_cap_length_m", -0.0032),
            ("output_cap_width_m", -0.0016),
            ("cap_placement_gap_m", -0.0005),
            ("antipad_clearance_m", -0.0001),
            ("pad_ring_m", -0.0001),
            ("buried_via_length_m", -0.00018),
            ("winding_width_m", -0.006),
            ("lead_length_m", float("nan")),
            ("lead_length_m", True),
            ("lead_length_m", "2mm"),
        ):
            self.assert_invalid(options={"geometry": {key: bad}})
        self.assert_invalid(options="bad-options")
        self.assert_invalid(options={"geometry": "bad"})
        p = demo_project()
        p["terminations"]["geometry"] = {"lead_length_m": -1.0}
        self.assert_invalid(p)
        p = demo_project()
        p["terminations"]["sr_pads"] = "yes"
        self.assert_invalid(p)
        p = demo_project()
        p["constraints"]["j_max_a_mm2"] = -20.0
        self.assert_invalid(p)
        # pitch >= winding width cannot produce positive lead/taper geometry.
        p = demo_project()
        p["vias"]["pitch_m"] = 0.006
        self.assert_invalid(p)

    def test_missing_critical_inputs_return_unverified(self):
        def drop_layer_sequence(p: dict) -> None:
            p["winding"].pop("sequence", None)
            p["winding"].pop("layer_sequence", None)

        def drop_all_primary_current_sources(p: dict) -> None:
            for key in ("layer_currents_a", "primary_current_rms_a", "primary_turns_total", "secondary_turns_total"):
                p["winding"].pop(key, None)

        for mutate in (
            lambda p: p.pop("output_power_w"),
            lambda p: p.pop("output_voltage_v"),
            lambda p: p.pop("winding"),
            lambda p: p.pop("vias"),
            lambda p: p["winding"].pop("foil_thickness_m"),
            lambda p: p["winding"].pop("foil_width_m"),
            lambda p: p["vias"].pop("finished_diameter_m"),
            lambda p: p["vias"].pop("pitch_m"),
            drop_layer_sequence,
            drop_all_primary_current_sources,
        ):
            p = demo_project()
            mutate(p)
            r = design_terminations(p)
            self.assertFalse(r["ok"], r["warnings"])
            self.assertEqual(r["status"], "UNVERIFIED", r["warnings"])
            self.assertEqual(r["schemes"], [])
            self.assertIsNone(r["selected"])
            self.assertEqual(r["hardware"], "NOT_RELEASED")
            self.assertEqual(set(r.keys()), set(TOP_LEVEL_KEYS))
            self.assertEqual(checks_by_name(r)["inputs.present"]["status"], "FAIL")
            self.assertIn("missing critical inputs", " ".join(r["warnings"]))
            json.dumps(r, allow_nan=False)

    def test_project_wrapped_in_project_key_is_accepted(self):
        r = design_terminations({"project": demo_project()})
        self.assertTrue(r["ok"])
        self.assertEqual(r["selected"]["scheme_id"], "C2")

    def test_center_tap_and_unknown_termination_only_warn(self):
        p = demo_project()
        p["winding"]["center_tap"] = True
        p["terminations"]["secondary"] = "exotic_unknown"
        r = design_terminations(p)
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["schemes"]), 5)
        warnings = " ".join(r["warnings"])
        self.assertIn("center_tap=true", warnings)
        self.assertIn("not mapped to a known alias", warnings)
        self.assertFalse(schemes_by_id(r)["C2"]["matches_project_termination"])


class TestEvidenceAndHelpers(unittest.TestCase):
    def test_existing_evidence_summary_content_and_boundaries(self):
        r = design_terminations(demo_project())
        ev = r["existing_evidence"]
        self.assertEqual(ev["status"], "READ_ONLY_EVIDENCE_SUMMARY")
        items = {i["id"]: i for i in ev["items"]}
        self.assertEqual(
            set(items),
            {"T16_SECONDARY_C_VS_D", "PM020_2VIA_400K_LANDED", "T15_PRIMARY_THROUGH_VIA_SHORT", "V1_STUDIO_DEMO_TERMINATIONS"},
        )
        t16 = items["T16_SECONDARY_C_VS_D"]["facts"]
        self.assertEqual(t16["candidate_C"]["status"], "OFFLINE_PARAMETERIZED_NOT_SOLVED")
        self.assertFalse(t16["candidate_C"]["field_solved"])
        self.assertAlmostEqual(t16["candidate_C"]["slot_side_copper_web_mm"], 0.175, places=12)
        self.assertAlmostEqual(t16["candidate_C"]["bounding_web_j_a_per_mm2"], 70.18, places=12)
        self.assertAlmostEqual(t16["candidate_D"]["top_edge_copper_web_mm"], 0.325, places=12)
        self.assertAlmostEqual(t16["candidate_D"]["analytic_branch_r_parallel_mohm"], 1.431396833508, places=12)
        self.assertAlmostEqual(t16["candidate_C"]["analytic_branch_r_parallel_mohm"], 1.605078540066, places=12)
        self.assertAlmostEqual(t16["c_analytic_branch_r_higher_than_d_pct"], 12.1337215853, places=6)
        self.assertAlmostEqual(t16["candidate_D"]["field_s1_s2_share_fine"][0], 0.6033050406228799, places=12)
        self.assertAlmostEqual(t16["candidate_D"]["field_s1_s2_share_fine"][1], 0.39669495937712, places=12)
        self.assertAlmostEqual(t16["candidate_D"]["analytic_vs_field_s1_pp"], 2.50492053949, places=6)
        self.assertIn("未求解", items["T16_SECONDARY_C_VS_D"]["boundary"])
        self.assertIn("对侧", items["T16_SECONDARY_C_VS_D"]["boundary"])

        pm = items["PM020_2VIA_400K_LANDED"]["facts"]
        self.assertAlmostEqual(pm["landed_axial_400k"]["r_ac_mohm"], 2.611250, places=12)
        self.assertAlmostEqual(pm["landed_transverse_400k"]["r_ac_mohm"], 2.637734, places=12)
        self.assertAlmostEqual(pm["transverse_vs_axial_400k_r_pct"], (2.637734 / 2.611250 - 1.0) * 100.0, places=12)
        self.assertAlmostEqual(pm["transverse_vs_axial_400k_r_pct"], 1.01422690282, places=6)
        self.assertAlmostEqual(pm["landed_axial_400k"]["unbalance_pct"], 24.1593, places=12)
        self.assertAlmostEqual(pm["landed_transverse_400k"]["unbalance_pct"], 0.0238, places=12)
        self.assertAlmostEqual(pm["unbalance_drop_400k_pct_points"], 0.0238 - 24.1593, places=12)
        self.assertIn("12×3 mm", items["PM020_2VIA_400K_LANDED"]["scope"])
        self.assertIn("不", items["PM020_2VIA_400K_LANDED"]["boundary"])

        t15 = items["T15_PRIMARY_THROUGH_VIA_SHORT"]["facts"]
        self.assertAlmostEqual(t15["through_via_no_antipad_short_area_mm2"], 0.153938040026, places=9)
        self.assertAlmostEqual(t15["contact_area_per_outer_layer_mm2"], 0.076969020013, places=9)
        self.assertAlmostEqual(t15["copper_removed_per_outer_layer_mm2"], 0.237582944428, places=9)
        self.assertEqual(t15["antipad_isolation_requires_diameter_mm"], "> 0.35")
        self.assertEqual(t15["actual_spps_primary_barrel"]["barrel_length_mm"], 0.18)
        self.assertEqual(t15["actual_spps_primary_barrel"]["dielectric2_coredrill_radial_gap_mm"], 0.0)
        self.assertIn("假设", items["T15_PRIMARY_THROUGH_VIA_SHORT"]["boundary"])

        demo = items["V1_STUDIO_DEMO_TERMINATIONS"]["facts"]
        self.assertEqual(demo["terminations"]["secondary"], "dual_side_distributed")
        self.assertEqual(demo["terminations"]["primary"], "interior_series")

    @unittest.skipUnless(T16_JSON.exists(), "PM020 T16 evidence not present")
    def test_evidence_matches_T16_source_file(self):
        src = json.loads(T16_JSON.read_text(encoding="utf-8"))
        r = design_terminations(demo_project())
        ev = {i["id"]: i for i in r["existing_evidence"]["items"]}["T16_SECONDARY_C_VS_D"]["facts"]
        c = src["candidates"]["C"]
        d = src["candidates"]["D"]
        self.assertAlmostEqual(ev["candidate_C"]["slot_side_copper_web_mm"], c["narrowest_local_copper_web_mm"], places=12)
        self.assertAlmostEqual(ev["candidate_C"]["via_x_abs_mm"], c["via_x_abs_mm"], places=12)
        self.assertAlmostEqual(ev["candidate_C"]["analytic_branch_r_parallel_mohm"], c["analytic_branch_R_parallel_mohm"], places=12)
        self.assertAlmostEqual(ev["candidate_D"]["top_edge_copper_web_mm"], d["top_edge_web_mm"], places=12)
        self.assertAlmostEqual(ev["candidate_D"]["slot_side_copper_web_mm"], d["slot_side_web_mm"], places=12)
        self.assertAlmostEqual(ev["candidate_D"]["analytic_branch_r_parallel_mohm"], d["analytic_branch_R_parallel_mohm"], places=12)
        self.assertAlmostEqual(ev["candidate_D"]["field_s1_s2_share_fine"][0], d["actual_field_S1_share_fine"], places=12)
        self.assertAlmostEqual(ev["candidate_D"]["field_s1_s2_share_fine"][1], d["actual_field_S2_share_fine"], places=12)
        self.assertAlmostEqual(ev["candidate_D"]["analytic_vs_field_s1_pp"], d["analytic_vs_actual_S1_share_pp"], places=9)
        self.assertFalse(c["field_solved"])
        self.assertTrue(d["field_solved"])
        ce4 = [x for x in src["counterexamples"] if x["id"] == "CE4"][0]
        self.assertIn("70.18", ce4["after"])

    @unittest.skipUnless(T15_REPORT.exists(), "PM020 T15 report not present")
    def test_evidence_matches_T15_and_PM020_text(self):
        t15_text = T15_REPORT.read_text(encoding="utf-8")
        self.assertIn("0.153938", t15_text)
        self.assertIn("0.175 mm", t15_text)
        r = design_terminations(demo_project())
        ce = schemes_by_id(r)["C4"]["via_options"]["no_antipad_counterexample"]
        self.assertIn(f"{ce['total_contact_area_m2']*1e6:.6f}", t15_text)
        if PM020_REPORT.exists():
            text = PM020_REPORT.read_text(encoding="utf-8")
            # Raw 400 kHz landed R/unbalance values are quoted from the main report;
            # the +1.014% transverse-vs-axial delta is derived here from those two values.
            for token in ("2.611250", "2.637734", "24.1593", "0.0238"):
                self.assertIn(token, text)
            derived = (2.637734 / 2.611250 - 1.0) * 100.0
            self.assertAlmostEqual(round(derived, 3), 1.014, places=6)

    def test_termination_table_matches_schemes(self):
        r = design_terminations(demo_project())
        table = termination_table(r)
        self.assertEqual(len(table["rows"]), len(r["schemes"]))
        for col in ("scheme_id", "r_dc_mohm", "p_dc_mw", "j_local_max_a_per_mm2", "copper_area_mm2", "score_total"):
            self.assertIn(col, table["columns"])
        by_row = {row["scheme_id"]: row for row in table["rows"]}
        for s in r["schemes"]:
            row = by_row[s["id"]]
            self.assertAlmostEqual(row["r_dc_mohm"], s["resistance"]["r_dc_ohm"] * 1e3, places=12)
            self.assertAlmostEqual(row["p_dc_mw"], s["loss"]["p_dc_w"] * 1e3, places=12)
            self.assertAlmostEqual(row["copper_area_mm2"], s["area"]["copper_area_m2"] * 1e6, places=9)
            self.assertAlmostEqual(row["score_total"], s["score"]["total"], places=12)
            if s["domain"] == "secondary_exit":
                self.assertAlmostEqual(row["loop_inductance_nh"], s["inductance"]["loop_inductance_nh"], places=12)
            else:
                self.assertIsNone(row["loop_inductance_nh"])
                self.assertIsNone(row["loop_area_mm2"])
        # empty/invalid result gives empty rows
        bad = design_terminations(demo_project(), {"geometry": {"lead_length_m": -1}})
        self.assertEqual(termination_table(bad)["rows"], [])

    def test_svg_helper_valid_xml_and_labels(self):
        r = design_terminations(demo_project())
        for sid in ("C1", "C2", "C3", "C3B", "C4"):
            svg = render_termination_svg(r, sid)
            root = ET.fromstring(svg)
            self.assertTrue(root.tag.endswith("svg"))
            self.assertEqual(root.attrib.get("data-scheme"), sid)
            self.assertIn("NOT_RELEASED", svg)
            self.assertIn(sid, svg)
        default_svg = render_termination_svg(r)
        self.assertEqual(ET.fromstring(default_svg).attrib.get("data-scheme"), "C2")
        self.assertIn("C2", default_svg)
        bad = design_terminations(demo_project(), {"geometry": {"lead_length_m": -1}})
        bad_svg = render_termination_svg(bad)
        self.assertTrue(ET.fromstring(bad_svg).tag.endswith("svg"))
        self.assertIn("NOT_RELEASED", bad_svg)

    def test_module_is_offline_no_solver_or_network_imports(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        self.assertTrue(roots <= {"__future__", "math", "typing", "xml", "planarmag"}, roots)
        forbidden = {"requests", "urllib", "http", "socket", "subprocess", "pyfemm", "win32com", "ansys", "pyaedt", "planarmag.solvers"}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module, {"planarmag.solvers"})
                self.assertFalse(any(node.module.startswith(f + ".") or node.module == f for f in forbidden if f != "planarmag.solvers"))

    def test_no_socket_subprocess_or_file_io_at_runtime(self):
        with mock.patch("socket.socket", side_effect=AssertionError("network access attempted")), \
             mock.patch("subprocess.Popen", side_effect=AssertionError("subprocess attempted")), \
             mock.patch("subprocess.run", side_effect=AssertionError("subprocess attempted")), \
             mock.patch("builtins.open", side_effect=AssertionError("file I/O attempted")):
            r = design_terminations(demo_project())
            self.assertTrue(r["ok"])
            table = termination_table(r)
            self.assertEqual(len(table["rows"]), 5)
            svg = render_termination_svg(r)
            self.assertIn("<svg", svg)

    def test_result_is_deterministic(self):
        a = design_terminations(demo_project())
        b = design_terminations(demo_project())
        self.assertEqual(json.dumps(a, sort_keys=True, ensure_ascii=False), json.dumps(b, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
