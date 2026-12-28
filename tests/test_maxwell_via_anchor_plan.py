"""Offline tests for the V0.1.6 Maxwell 3D 2via anchor / power-balance PLAN.

Pure offline: no AEDT session, no ``ansys`` / ``pyaedt`` import, no solver call,
no fabricated results.  Tests cover strict configuration validation, geometry
reuse from ``Via3DConfig``, all-``executed=False`` plan JSON, L0 analytical
references, read-only evidence quoting, pure dry-run behaviour (creates no file
or directory) and the compact on-disk artifact.
"""

from __future__ import annotations

import builtins
import inspect
import json
import math
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from planarmag.solvers.maxwell import via_anchor_plan as anchor
from planarmag.solvers.maxwell.via3d_runner import Via3DConfig
from planarmag.solvers.maxwell.via_anchor_plan import (
    ARTIFACT_FILENAME,
    ARTIFACT_SCHEMA_VERSION,
    ARTIFACT_SIZE_LIMIT_BYTES,
    DEFAULT_BALANCE_FREQUENCY_HZ,
    DEFAULT_LOWFREQ_FREQUENCIES_HZ,
    HARDWARE_RELEASE_STATUS,
    PLAN_SCHEMA_VERSION,
    PROPOSED_ACCEPTANCE_THRESHOLDS,
    STATUS_DRY_RUN,
    STATUS_PLAN,
    ViaAnchorPlanConfig,
    build_anchor_artifact,
    build_anchor_plan,
    build_analytical_l0_references,
    ladder_dc_references,
    load_existing_evidence,
    naive_dc_reference,
    run_anchor_plan_dry_run,
    serialize_json,
    write_anchor_artifact,
)

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "solvers" / "maxwell" / "via_anchor_plan.py"
ARTIFACT_PATH = ROOT / "artifacts" / ARTIFACT_FILENAME
V014_PATH = ROOT / "artifacts" / "maxwell_via3d" / "via3d_live_summary.json"
V015_PATH = ROOT / "artifacts" / "maxwell_via3d_validation" / "via3d_validation_summary.json"
REVIEW_PATH = ROOT / "docs" / "research" / "via_3d_result_review_v015.md"
NAN = float("nan")
INF = float("inf")


class AnchorAssertMixin:
    def assertAllExecutedFalse(self, value, path="$"):  # noqa: N802 - unittest style
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "executed":
                    self.assertIs(item, False, f"{path}.{key} must be False")
                self.assertAllExecutedFalse(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                self.assertAllExecutedFalse(item, f"{path}[{index}]")

    def assertNoAnalyzeToken(self, payload):  # noqa: N802 - unittest style
        text = json.dumps(payload, ensure_ascii=False, allow_nan=False).lower()
        self.assertNotIn("analyze", text)

    def assertJsonRoundTrip(self, value, msg=""):  # noqa: N802 - unittest style
        text = json.dumps(value, allow_nan=False)
        self.assertEqual(json.loads(text), value, msg)
        return text

    def assertInvalid(self, **kwargs):  # noqa: N802 - unittest style
        with self.assertRaises(ValueError, msg=f"expected ValueError for {kwargs!r}"):
            ViaAnchorPlanConfig(**kwargs)


def _normalize_generated_at(artifact: dict) -> dict:
    copied = dict(artifact)
    copied["generated_at_utc"] = "<generated_at_utc>"
    return copied


# ---------------------------------------------------------------------------
# 1. Configuration defaults, derived quantities, geometry reuse
# ---------------------------------------------------------------------------
class TestConfigDefaultsAndDerived(AnchorAssertMixin, unittest.TestCase):
    def test_default_config_is_valid_and_matches_via3d_geometry(self):
        cfg = ViaAnchorPlanConfig()
        base = Via3DConfig()

        self.assertEqual(cfg.project_name, "pmdos_via_anchor_v016")
        self.assertEqual(cfg.dc_design_name, "via3d_dc_anchor")
        self.assertEqual(cfg.lowfreq_design_name, "via3d_lowfreq_anchor")
        self.assertEqual(cfg.balance_design_name, "via3d_balance_100k")
        self.assertTrue(cfg.non_graphical)
        self.assertIsNone(cfg.aedt_version)

        # Coupon geometry reused from Via3DConfig defaults (12 x 3 x 0.035 mm, 2 vias).
        for name in (
            "top_copper_thickness_m",
            "top_copper_width_m",
            "top_copper_length_m",
            "bottom_copper_thickness_m",
            "bottom_copper_width_m",
            "bottom_copper_length_m",
            "via_finished_diameter_m",
            "via_plating_thickness_m",
            "via_barrel_length_m",
            "via_layout",
            "via_pitch_m",
            "via_pitch_y_m",
            "copper_material_name",
            "copper_conductivity_s_per_m",
            "maximum_passes",
            "minimum_passes",
            "percent_error",
            "region_padding_percent",
        ):
            self.assertEqual(getattr(cfg, name), getattr(base, name), name)
        self.assertEqual(cfg.current_a, base.current_rms_a)
        # Via3DConfig leaves mesh/cores unset by default; the anchor plan defaults to the
        # exact V0.1.4 coarse-run settings instead.
        self.assertIsNone(base.mesh_max_length_m)
        self.assertIsNone(base.mesh_max_elements)
        self.assertIsNone(base.cores)
        self.assertAlmostEqual(cfg.mesh_max_length_m, 0.2e-3, places=15)
        self.assertEqual(cfg.mesh_max_elements, 150000)
        self.assertEqual(cfg.cores, 4)

        self.assertAlmostEqual(cfg.top_copper_length_m, 12.0e-3, places=15)
        self.assertAlmostEqual(cfg.top_copper_width_m, 3.0e-3, places=15)
        self.assertAlmostEqual(cfg.top_copper_thickness_m, 35.0e-6, places=15)
        self.assertAlmostEqual(cfg.bottom_copper_length_m, 12.0e-3, places=15)
        self.assertAlmostEqual(cfg.bottom_copper_width_m, 3.0e-3, places=15)
        self.assertAlmostEqual(cfg.bottom_copper_thickness_m, 35.0e-6, places=15)
        self.assertAlmostEqual(cfg.via_finished_diameter_m, 0.3e-3, places=15)
        self.assertAlmostEqual(cfg.via_plating_thickness_m, 25.0e-6, places=15)
        self.assertAlmostEqual(cfg.via_barrel_length_m, 1.6e-3, places=15)
        self.assertAlmostEqual(cfg.via_pitch_m, 1.0e-3, places=15)
        self.assertEqual(cfg.via_layout, "2via")
        self.assertIsNone(cfg.via_pitch_y_m)
        self.assertIsNone(cfg.via_centers_m)
        self.assertEqual(cfg.copper_material_name, "copper_via3d")
        self.assertAlmostEqual(cfg.copper_conductivity_s_per_m, 58.0e6, places=6)
        self.assertEqual(cfg.current_a, 1.0)
        self.assertAlmostEqual(cfg.mesh_max_length_m, 0.2e-3, places=15)
        self.assertEqual(cfg.mesh_max_elements, 150000)
        self.assertEqual(cfg.cores, 4)

        # Anchor frequencies.
        self.assertEqual(cfg.lowfreq_frequencies_hz, DEFAULT_LOWFREQ_FREQUENCIES_HZ)
        self.assertEqual(cfg.lowfreq_frequencies_hz, (100.0, 1000.0))
        self.assertEqual(cfg.balance_frequency_hz, DEFAULT_BALANCE_FREQUENCY_HZ)
        self.assertEqual(cfg.balance_frequency_hz, 100000.0)
        self.assertAlmostEqual(cfg.balance_frequency_khz, 100.0, places=12)

        # Shared Via3DConfig resolved the 2via centres as in V0.1.4.
        sub = cfg.base_via3d_config
        self.assertIsInstance(sub, Via3DConfig)
        self.assertEqual(sub.via_layout, "2via")
        self.assertEqual(sub.via_positions_source, "auto_from_pitch")
        self.assertEqual(len(sub.via_centers_resolved_m), 2)
        for got, expected in zip(sub.via_centers_resolved_m, ((0.0055, 0.0), (0.0065, 0.0))):
            self.assertTrue(math.isclose(got[0], expected[0], rel_tol=1e-12, abs_tol=1e-15))
            self.assertTrue(math.isclose(got[1], expected[1], rel_tol=1e-12, abs_tol=1e-15))
        self.assertAlmostEqual(sub.via_inner_radius_m, 0.15e-3, places=15)
        self.assertAlmostEqual(sub.via_outer_radius_m, 0.175e-3, places=15)
        self.assertAlmostEqual(sub.dielectric_gap_m, 1.53e-3, places=15)
        self.assertEqual(sub.frequencies_hz, (100000.0,))

    def test_lowfreq_step_and_skin_depth_checks(self):
        cfg = ViaAnchorPlanConfig()
        self.assertAlmostEqual(cfg.lowfreq_step_hz, 900.0, places=12)
        rows = cfg.skin_depth_checks()
        self.assertEqual(len(rows), 3)
        by_freq = {row["frequency_hz"]: row for row in rows}
        self.assertAlmostEqual(by_freq[100.0]["skin_depth_mm"], 6.60854931, places=5)
        self.assertAlmostEqual(by_freq[1000.0]["skin_depth_mm"], 2.08980678, places=5)
        self.assertAlmostEqual(by_freq[100000.0]["skin_depth_mm"], 0.208980678, places=6)
        self.assertAlmostEqual(by_freq[100.0]["thickness_over_skin_depth"], 0.00529617, places=5)
        self.assertAlmostEqual(by_freq[1000.0]["thickness_over_skin_depth"], 0.01674796, places=5)
        self.assertAlmostEqual(by_freq[100000.0]["thickness_over_skin_depth"], 0.16747960, places=5)
        for row in rows:
            if row["role"] == "lowfreq_anchor":
                self.assertLessEqual(row["thickness_over_skin_depth"], 0.1)

    def test_to_dict_is_json_ready_and_excludes_derived_field(self):
        cfg = ViaAnchorPlanConfig()
        data = cfg.to_dict()
        self.assertNotIn("_via3d", data)
        self.assertNotIn("base_via3d_config", data)
        self.assertIsInstance(data["lowfreq_frequencies_hz"], list)
        self.assertEqual(data["lowfreq_frequencies_hz"], [100.0, 1000.0])
        self.assertIsNone(data["via_centers_m"])
        self.assertJsonRoundTrip(data)
        # A second call is unaffected by caller mutations.
        data["lowfreq_frequencies_hz"].append(9999.0)
        self.assertEqual(cfg.to_dict()["lowfreq_frequencies_hz"], [100.0, 1000.0])

        cfg_explicit = ViaAnchorPlanConfig(via_centers_m=((0.0055, 0.0), (0.0065, 0.0)))
        data_explicit = cfg_explicit.to_dict()
        self.assertEqual(data_explicit["via_centers_m"], [[0.0055, 0.0], [0.0065, 0.0]])
        self.assertEqual(
            cfg_explicit.base_via3d_config.via_positions_source,
            "explicit",
        )
        self.assertJsonRoundTrip(data_explicit)

    def test_from_via3d_config_reuses_geometry_and_honours_overrides(self):
        base = Via3DConfig(
            top_copper_width_m=4.0e-3,
            via_pitch_m=1.2e-3,
            copper_conductivity_s_per_m=5.0e7,
            current_rms_a=2.0,
            mesh_max_length_m=0.15e-3,
            mesh_max_elements=300000,
            cores=2,
            aedt_version="2026.1",
        )
        cfg = ViaAnchorPlanConfig.from_via3d_config(
            base, lowfreq_frequencies_hz=(50.0, 500.0)
        )
        self.assertIsInstance(cfg, ViaAnchorPlanConfig)
        self.assertAlmostEqual(cfg.top_copper_width_m, 4.0e-3, places=15)
        self.assertAlmostEqual(cfg.via_pitch_m, 1.2e-3, places=15)
        self.assertAlmostEqual(cfg.copper_conductivity_s_per_m, 5.0e7, places=3)
        self.assertEqual(cfg.current_a, 2.0)
        self.assertAlmostEqual(cfg.mesh_max_length_m, 0.15e-3, places=15)
        self.assertEqual(cfg.mesh_max_elements, 300000)
        self.assertEqual(cfg.cores, 2)
        self.assertEqual(cfg.aedt_version, "2026.1")
        self.assertEqual(cfg.lowfreq_frequencies_hz, (50.0, 500.0))
        self.assertEqual(len(cfg.base_via3d_config.via_centers_resolved_m), 2)

        with self.assertRaises(TypeError):
            ViaAnchorPlanConfig.from_via3d_config({"top_copper_width_m": 3.0e-3})  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            ViaAnchorPlanConfig.from_via3d_config(None)  # type: ignore[arg-type]

    def test_single_lowfrequency_point_has_no_step(self):
        cfg = ViaAnchorPlanConfig(lowfreq_frequencies_hz=(100.0,))
        self.assertIsNone(cfg.lowfreq_step_hz)
        plan = build_anchor_plan(cfg)
        self.assertIsNone(plan["lowfreq_anchor_plan"]["setup"]["sweep"])
        targets = [op.get("target") for op in plan["lowfreq_anchor_plan"]["operations"]]
        self.assertNotIn("setup.add_eddy_current_sweep", targets)
        self.assertEqual(plan["lowfreq_anchor_plan"]["setup"]["props_after_create"]["Frequency"], "100Hz")
        self.assertEqual(plan["plan_summary"]["lowfreq_frequencies_hz"], [100.0])

    def test_custom_anchor_points(self):
        cfg = ViaAnchorPlanConfig(
            lowfreq_frequencies_hz=(50.0, 500.0), balance_frequency_hz=200000.0
        )
        self.assertAlmostEqual(cfg.lowfreq_step_hz, 450.0, places=12)
        self.assertAlmostEqual(cfg.balance_frequency_khz, 200.0, places=12)
        plan = build_anchor_plan(cfg)
        self.assertEqual(plan["lowfreq_anchor_plan"]["setup"]["props_after_create"]["Frequency"], "50Hz")
        sweep = plan["lowfreq_anchor_plan"]["setup"]["sweep"]
        self.assertEqual(sweep["kwargs"]["start_frequency"], 50.0)
        self.assertEqual(sweep["kwargs"]["stop_frequency"], 500.0)
        self.assertEqual(sweep["kwargs"]["step_size"], 450.0)
        self.assertEqual(plan["balance_100k_postprocess_plan"]["setup"]["props_after_create"]["Frequency"], "200kHz")
        self.assertEqual(plan["balance_100k_postprocess_plan"]["operating_point"]["frequency_hz"], 200000.0)


# ---------------------------------------------------------------------------
# 2. L0 analytical references
# ---------------------------------------------------------------------------
class TestAnalyticalL0References(unittest.TestCase):
    def test_naive_reference_reproduces_v014_definition(self):
        cfg = ViaAnchorPlanConfig()
        ref = naive_dc_reference(cfg)
        self.assertIn("not_a_solver_result", ref["kind"])
        self.assertAlmostEqual(ref["mean_via_x_m"], 0.006, places=12)
        self.assertAlmostEqual(ref["strip_top_ohm"], 0.0009852216748768474, places=12)
        self.assertAlmostEqual(ref["strips_two_way_ohm"], 0.001970443349753695, places=12)
        self.assertAlmostEqual(ref["barrel_single_ohm"], 0.001080733831074939, places=12)
        self.assertAlmostEqual(ref["barrels_parallel_ohm"], 0.0005403669155374695, places=12)
        self.assertAlmostEqual(ref["r_dc_naive_total_ohm"], 0.0025108102652911645, places=12)
        self.assertAlmostEqual(ref["r_dc_naive_total_mohm"], 2.51081026529, places=9)
        self.assertTrue(ref["matches_v014_naive_definition"])

    def test_ladder_1d_references_match_v015_review(self):
        cfg = ViaAnchorPlanConfig()
        ref = ladder_dc_references(cfg)
        self.assertIn("not_a_solver_result", ref["kind"])
        self.assertTrue(ref["applicable"])
        self.assertAlmostEqual(ref["via0_share_opt"], 0.56594853955, places=8)
        self.assertAlmostEqual(ref["via1_share_opt"], 0.43405146045, places=8)
        self.assertAlmostEqual(ref["via0_share_opt"] + ref["via1_share_opt"], 1.0, places=12)
        self.assertEqual(set(ref["via_shares_by_index_opt"]), {"via_0", "via_1"})
        self.assertAlmostEqual(ref["via_shares_by_index_opt"]["via_0"], ref["via0_share_opt"], places=12)
        self.assertEqual(ref["via_x_sorted_mm"], [5.5, 6.5])
        self.assertAlmostEqual(ref["r_dc_ladder_opt_mohm"], 2.41787947062, places=8)
        self.assertAlmostEqual(ref["forced_equal_split_mohm"], 2.42870845905, places=8)
        self.assertAlmostEqual(ref["optimistic_lower_bound_mohm"], 2.28913538844, places=8)
        # Ordering given by the review: optimistic < ladder < 50/50 < naive.
        naive = naive_dc_reference(cfg)["r_dc_naive_total_mohm"]
        self.assertLess(ref["optimistic_lower_bound_mohm"], ref["r_dc_ladder_opt_mohm"])
        self.assertLess(ref["r_dc_ladder_opt_mohm"], ref["forced_equal_split_mohm"])
        self.assertLess(ref["forced_equal_split_mohm"], naive)

    def test_ladder_inapplicable_for_off_axis_vias(self):
        cfg = ViaAnchorPlanConfig(via_centers_m=((0.0055, 0.5e-3), (0.0065, 0.5e-3)))
        ref = ladder_dc_references(cfg)
        self.assertFalse(ref["applicable"])
        self.assertIn("centreline", ref["reason"])
        self.assertIsNone(ref["r_dc_ladder_opt_ohm"])
        self.assertIsNone(ref["optimistic_lower_bound_ohm"])
        self.assertIsNotNone(naive_dc_reference(cfg)["r_dc_naive_total_ohm"])

    def test_ladder_shares_follow_via_index_not_sorted_order(self):
        # Explicit reversed centre order: index 0 is the +x via, so it gets the smaller share.
        cfg = ViaAnchorPlanConfig(via_centers_m=((0.0065, 0.0), (0.0055, 0.0)))
        ref = ladder_dc_references(cfg)
        self.assertTrue(ref["applicable"])
        self.assertLess(ref["via_shares_by_index_opt"]["via_0"], 0.5)
        self.assertGreater(ref["via_shares_by_index_opt"]["via_1"], 0.5)
        self.assertAlmostEqual(
            ref["via_shares_by_index_opt"]["via_0"], 0.4340514604450093, places=10
        )

    def test_bundle_labels_and_skin_depth_rows(self):
        cfg = ViaAnchorPlanConfig()
        bundle = build_analytical_l0_references(cfg)
        self.assertIn("not_solver_results", bundle["kind"])
        self.assertEqual(len(bundle["skin_depth_checks"]), 3)
        self.assertEqual(bundle["review_screening_band_mohm"]["band"], [2.3, 2.9])
        self.assertIn("not_acceptance_gate", bundle["review_screening_band_mohm"]["status"])
        self.assertIn("no value in this section is a measured or solved R_dc", bundle["usage_note"])


# ---------------------------------------------------------------------------
# 3. Strict configuration validation
# ---------------------------------------------------------------------------
class TestConfigValidation(AnchorAssertMixin, unittest.TestCase):
    def test_invalid_geometry_rejected(self):
        for bad in (0.0, -1.0e-3, NAN, INF, "3mm", True, None):
            self.assertInvalid(top_copper_width_m=bad)
            self.assertInvalid(top_copper_length_m=bad)
            self.assertInvalid(top_copper_thickness_m=bad)
            self.assertInvalid(bottom_copper_width_m=bad)
            self.assertInvalid(bottom_copper_length_m=bad)
            self.assertInvalid(bottom_copper_thickness_m=bad)
        self.assertInvalid(via_finished_diameter_m=0.0)
        self.assertInvalid(via_finished_diameter_m=-0.3e-3)
        self.assertInvalid(via_finished_diameter_m=NAN)
        self.assertInvalid(via_plating_thickness_m=0.0)
        self.assertInvalid(via_plating_thickness_m=NAN)
        self.assertInvalid(via_barrel_length_m=0.0)
        self.assertInvalid(via_barrel_length_m=60.0e-6)  # no positive dielectric gap
        self.assertInvalid(via_barrel_length_m=70.0e-6)  # zero gap
        self.assertInvalid(via_pitch_m=0.0)
        self.assertInvalid(via_pitch_m=NAN)
        self.assertInvalid(copper_conductivity_s_per_m=0.0)
        self.assertInvalid(copper_conductivity_s_per_m=NAN)

    def test_invalid_via_layout_and_centres_rejected(self):
        for layout in ("3x3", "4via", "", None, 2):
            self.assertInvalid(via_layout=layout)
        self.assertInvalid(via_pitch_y_m=1.0e-3)  # must be None for 2via
        self.assertInvalid(via_finished_diameter_m=6.0e-3)  # barrel does not fit the strip
        self.assertInvalid(via_pitch_m=0.2e-3)  # vias overlap (outer d = 0.35 mm)
        self.assertInvalid(via_pitch_m=0.35e-3)  # touching is rejected
        self.assertInvalid(bottom_copper_length_m=5.0e-3)  # via 1 outside bottom strip
        # With explicit centres at 5.5/6.5 mm, a 5.5 mm top strip cannot contain via 1.
        self.assertInvalid(
            top_copper_length_m=5.5e-3,
            via_centers_m=((0.0055, 0.0), (0.0065, 0.0)),
        )
        self.assertInvalid(via_centers_m=((0.0055, 0.0),))  # wrong count
        self.assertInvalid(via_centers_m=((0.0055, 0.0), (0.0065, 0.0), (0.0075, 0.0)))
        self.assertInvalid(via_centers_m="not-a-sequence")
        self.assertInvalid(via_centers_m=((0.0055, "x"), (0.0065, 0.0)))
        self.assertInvalid(via_centers_m=((0.0055,), (0.0065, 0.0)))
        self.assertInvalid(via_centers_m=((0.0065, 0.0), (0.0065, 0.0)))  # overlapping
        self.assertInvalid(via_centers_m=((0.0001, 0.0), (0.0065, 0.0)))  # outside strip
        self.assertInvalid(via_centers_m=((0.0055, NAN), (0.0065, 0.0)))
        self.assertInvalid(via_centers_m=[[0.0055, 0.0], [0.0065, 0.0, 0.0]])
        self.assertInvalid(via_centers_m=[[0.0055, 0.0], "x"])

    def test_invalid_frequencies_rejected(self):
        for bad in ((), [], None, "100Hz", 100.0, (0.0, 1000.0), (-100.0, 1000.0), (100.0, NAN), (100.0, INF)):
            self.assertInvalid(lowfreq_frequencies_hz=bad)
        self.assertInvalid(lowfreq_frequencies_hz=(0.5,))  # below LOWFREQ_MIN_HZ
        self.assertInvalid(lowfreq_frequencies_hz=(100.0, 10000.0))  # beyond low-frequency band
        self.assertInvalid(lowfreq_frequencies_hz=(100000.0,))  # 100 kHz is not a low-frequency anchor
        self.assertInvalid(lowfreq_frequencies_hz=(100.0, 1000.0, 5000.0))  # non-uniform
        self.assertInvalid(lowfreq_frequencies_hz=(1000.0, 100.0))  # not increasing
        self.assertInvalid(lowfreq_frequencies_hz=(100.0, 100.0))  # duplicate
        self.assertInvalid(lowfreq_frequencies_hz=(True, 1000.0))
        self.assertInvalid(lowfreq_frequencies_hz=(100.0, "1k"))

        for bad in (0.0, -1000.0, NAN, INF, True, "100kHz"):
            self.assertInvalid(balance_frequency_hz=bad)
        self.assertInvalid(balance_frequency_hz=50.0)  # below lowfreq anchor
        self.assertInvalid(balance_frequency_hz=1000.0)  # must exceed highest lowfreq point
        self.assertInvalid(balance_frequency_hz=100.1e6)  # above upper bound
        # Valid list input is normalized to a tuple.
        cfg = ViaAnchorPlanConfig(lowfreq_frequencies_hz=[100.0, 1000.0])
        self.assertEqual(cfg.lowfreq_frequencies_hz, (100.0, 1000.0))

    def test_lowfreq_skin_depth_band_rejected_for_thick_copper(self):
        # t = 0.4 mm, 1 kHz: t/delta = 0.191 > 0.1 -> rejected; 100 Hz only is accepted.
        self.assertInvalid(top_copper_thickness_m=0.4e-3)
        cfg = ViaAnchorPlanConfig(top_copper_thickness_m=0.4e-3, lowfreq_frequencies_hz=(100.0,))
        self.assertEqual(cfg.lowfreq_frequencies_hz, (100.0,))

    def test_invalid_names_solver_options_and_duplicates_rejected(self):
        for bad in ("", "   ", "bad name", "-lead", "a/b", "via:3d", 123, None):
            self.assertInvalid(project_name=bad)
            self.assertInvalid(dc_design_name=bad)
            self.assertInvalid(lowfreq_setup_name=bad)
            self.assertInvalid(copper_material_name=bad)
        for reserved in ("vacuum", "Vacuum", "AIR", "Copper", "copper"):
            self.assertInvalid(copper_material_name=reserved)
        self.assertInvalid(dc_design_name="same", lowfreq_design_name="same")
        self.assertInvalid(lowfreq_design_name="same", balance_design_name="same")
        self.assertInvalid(dc_setup_name="same", lowfreq_setup_name="same")
        self.assertInvalid(dc_setup_name="same", balance_setup_name="same")
        for bad in ("2026", "26.1", "2026.10", "2026.1.0", "2026a", 2026.1, ""):
            self.assertInvalid(aedt_version=bad)
        for bad in (False, 0, "True", None):
            self.assertInvalid(non_graphical=bad)
        self.assertEqual(ViaAnchorPlanConfig(aedt_version="2026.1").aedt_version, "2026.1")

    def test_invalid_mesh_setup_and_current_rejected(self):
        for bad in (0, -1, 1.5, True, "12"):
            self.assertInvalid(maximum_passes=bad)
            self.assertInvalid(minimum_passes=bad)
        self.assertInvalid(minimum_passes=13)  # > maximum_passes
        for bad in (0.0, -1.0, 50.1, 100.0, NAN, INF):
            self.assertInvalid(percent_error=bad)
        for bad in (0.0, -10.0, 1001.0, NAN, INF):
            self.assertInvalid(region_padding_percent=bad)
        for bad in (0.0, -0.1e-3, NAN, INF, True, "0.2mm"):
            self.assertInvalid(mesh_max_length_m=bad)
        for bad in (0, -5, 1.5, True, "150k"):
            self.assertInvalid(mesh_max_elements=bad)
        for bad in (0, -1, True, 2.5):
            self.assertInvalid(cores=bad)
        for bad in (0.0, -1.0, NAN, INF, True, "1A"):
            self.assertInvalid(current_a=bad)
        # None is valid for optional mesh/cores fields.
        cfg = ViaAnchorPlanConfig(mesh_max_length_m=None, mesh_max_elements=None, cores=None)
        self.assertIsNone(cfg.mesh_max_length_m)
        self.assertIsNone(cfg.cores)

    def test_public_api_type_checks(self):
        cfg = ViaAnchorPlanConfig()
        with self.assertRaises(TypeError):
            build_anchor_plan({"via_layout": "2via"})  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            build_anchor_artifact("not-a-config")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            run_anchor_plan_dry_run(None)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            build_anchor_plan(cfg, existing_evidence="not-a-dict")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 4. Plan content: flags, geometry reuse, three sub-plans, acceptance
# ---------------------------------------------------------------------------
class TestPlanContent(AnchorAssertMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = ViaAnchorPlanConfig()
        cls.plan = build_anchor_plan(cls.cfg)
        cls.gp = Via3DConfig().to_geometry_plan()

    def test_top_level_flags_and_json_roundtrip(self):
        plan = self.plan
        self.assertEqual(plan["schema_version"], PLAN_SCHEMA_VERSION)
        self.assertEqual(plan["status"], STATUS_PLAN)
        self.assertEqual(plan["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertIs(plan["plan_only"], True)
        for key in (
            "executed",
            "solve_included_in_plan",
            "solve_executed",
            "verified_live",
            "is_solver_result",
            "is_rdc_result",
            "is_validation_result",
        ):
            self.assertIs(plan[key], False, key)
        self.assertEqual(plan["hardware_release_status"], HARDWARE_RELEASE_STATUS)
        self.assertEqual(plan["hardware_release_status"], "NOT_RELEASED")
        # Timestamp is a real ISO-8601 UTC timestamp (not a result).
        parsed = datetime.fromisoformat(plan["generated_at_utc"])
        self.assertIsNotNone(parsed.tzinfo)
        self.assertJsonRoundTrip(plan)
        self.assertAllExecutedFalse(plan)
        self.assertNoAnalyzeToken(plan)
        self.assertEqual(plan["config"], self.cfg.to_dict())
        self.assertTrue(plan["limitations"])
        joined = " ".join(plan["limitations"]).lower()
        self.assertIn("plan only", joined)
        self.assertIn("not an r_dc", joined)
        self.assertIn("not a solver output", joined)
        self.assertIn("unverified_live", joined)
        self.assertIn("failed", joined)

    def test_geometry_summary_and_operations_match_via3d_config(self):
        geom = self.plan["geometry_summary"]
        self.assertEqual(geom["stackup_mm"], self.gp["stackup_mm"])
        self.assertEqual(geom["via_array"], self.gp["via_array"])
        self.assertEqual(geom["terminals"], self.gp["excitation_plan"]["terminals"])
        self.assertEqual(geom["material"]["name"], "copper_via3d")
        self.assertAlmostEqual(geom["material"]["conductivity_s_per_m"], 58.0e6, places=6)
        self.assertEqual(geom["region"]["live_pad_type"], "Absolute Offset")
        self.assertEqual(geom["region"]["live_pad_value_mm"], [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])
        self.assertEqual(geom["united_copper_object"], "top_copper")
        self.assertFalse(geom["capture_pads_modeled"])
        self.assertFalse(geom["antipads_modeled"])
        self.assertEqual(
            geom["object_operation_counts"],
            {"box": 2, "cylinder": 6, "subtract": 4, "unite": 1, "region": 1},
        )

        ops = self.plan["geometry_operations"]
        source_objects = [item for item in self.gp["objects"] if item["op"] != "region"]
        self.assertEqual(len(ops), len(source_objects))
        self.assertEqual(len(ops), geom["geometry_operation_count_excluding_region"])
        self.assertEqual(len(ops), 13)
        for entry, source in zip(ops, source_objects):
            self.assertIs(entry["executed"], False)
            self.assertEqual(entry["op"], source["op"])
            self.assertEqual(entry["order"], source["order"])
            for key in ("name", "origin_mm", "size_mm", "base_center_mm", "radius_mm", "height_mm", "blank", "tool", "assignment"):
                if key in source:
                    self.assertEqual(entry[key], source[key], f"{key} changed for order {source['order']}")
        self.assertTrue(all("region" != entry["op"] for entry in ops))
        # Terminal expectations used by all plans (from Via3DConfig geometry plan).
        centers = [t["expected_face_center_mm"] for t in self.gp["excitation_plan"]["terminals"]]
        self.assertEqual(centers, [[0.0, 0.0, 1.5825], [0.0, 0.0, 0.0175]])

    def test_dc_anchor_plan(self):
        plan = self.plan["dc_anchor_plan"]
        self.assertEqual(plan["plan_id"], "dc_conduction_anchor")
        self.assertEqual(plan["plan_kind"], "dc_conduction_anchor")
        self.assertEqual(plan["status"], STATUS_PLAN)
        self.assertIs(plan["executed"], False)
        self.assertEqual(plan["solver_context"]["solution_type"], "DCConduction")
        self.assertEqual(plan["solver_context"]["solution_type_candidates"], ["DCConduction", "DC Conduction"])
        self.assertIn("candidate", plan["solver_context"]["solution_type_status"])
        op = plan["operating_point"]
        self.assertEqual(op["mode"], "DC")
        self.assertEqual(op["frequency_hz"], 0.0)
        self.assertEqual(op["current_a"], 1.0)
        self.assertIn("NO peak-phasor factor 2", op["loss_law"])
        self.assertFalse(plan["boundary"]["eddy_effects"]["applicable"])
        self.assertEqual(plan["boundary"]["region"]["live_pad_mm"], [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])
        self.assertEqual(len(plan["excitation"]["terminals"]), 2)
        self.assertEqual([t["name"] for t in plan["excitation"]["terminals"]], ["I_in", "I_out"])
        self.assertEqual(plan["excitation"]["current_a"], 1.0)
        self.assertTrue(plan["mesh"]["matches_v014_coarse_settings"])
        self.assertEqual(plan["mesh"]["mesh_max_length_mm"], 0.2)
        self.assertEqual(plan["mesh"]["mesh_max_elements"], 150000)
        self.assertEqual(len(plan["setup"]["create_setup_kwargs_candidates"]), 2)
        self.assertIsNone(plan["setup"]["sweep"])
        report_names = [item["name"] for item in plan["report_quantity_candidates"]]
        self.assertIn("ohmic_loss_total_w", report_names)
        self.assertIn("terminal_voltage_drop_v", report_names)
        ohmic = plan["report_quantity_candidates"][0]
        self.assertIn("OhmicLoss", ohmic["expression_candidates"])
        self.assertIn("not_verified", ohmic["status"])
        derived = {item["name"]: item for item in plan["derived_quantities"]}
        self.assertEqual(derived["R_dc_from_loss_ohm"]["formula"], "P_dc_w / current_a**2")
        self.assertIs(derived["R_dc_from_loss_ohm"]["computed_by_this_plan"], False)
        self.assertEqual(plan["acceptance_criterion_ids"], ["KCL-01", "DC-01", "CONV-01", "PROV-01"])
        self.assertIn("100 Hz", plan["fallback_if_dc_api_unavailable"])
        self.assertTrue(plan["api_uncertainty_notes"])
        targets = [entry.get("target") for entry in plan["operations"]]
        self.assertNotIn("m3d.eddy_effects_on", targets)
        self.assertEqual(targets.count("m3d.assign_current"), 2)
        self.assertIn("m3d.create_setup", targets)
        self.assertIn("m3d.save_project", targets)
        self.assertIn("m3d.release_desktop", targets)
        self.assertTrue(all(entry["executed"] is False for entry in plan["operations"]))
        for entry in plan["operations"]:
            self.assertNotIn("analyze", json.dumps(entry).lower())

    def test_lowfreq_anchor_plan(self):
        plan = self.plan["lowfreq_anchor_plan"]
        self.assertEqual(plan["plan_id"], "lowfreq_eddy_current_anchor")
        self.assertEqual(plan["solver_context"]["solution_type"], "EddyCurrent")
        op = plan["operating_point"]
        self.assertEqual(op["frequencies_hz"], [100.0, 1000.0])
        self.assertEqual(op["frequencies_khz"], [0.1, 1.0])
        self.assertEqual(op["current_a"], 1.0)
        self.assertEqual(op["r_ac_formula"], "R_ac(f) = 2 * P_solid(f) / I_peak**2")
        self.assertIn("peak phasor", op["current_meaning"])
        self.assertEqual(plan["setup"]["props_after_create"]["Frequency"], "100Hz")
        self.assertEqual(plan["setup"]["props_after_create"]["MaximumPasses"], 12)
        self.assertEqual(plan["setup"]["props_after_create"]["MinimumPasses"], 1)
        self.assertEqual(plan["setup"]["props_after_create"]["PercentError"], 1.0)
        sweep = plan["setup"]["sweep"]
        self.assertEqual(sweep["target"], "setup.add_eddy_current_sweep")
        self.assertEqual(sweep["kwargs"]["sweep_type"], "LinearStep")
        self.assertEqual(sweep["kwargs"]["start_frequency"], 100.0)
        self.assertEqual(sweep["kwargs"]["stop_frequency"], 1000.0)
        self.assertEqual(sweep["kwargs"]["step_size"], 900.0)
        self.assertEqual(sweep["kwargs"]["units"], "Hz")
        self.assertEqual(sweep["expected_points_hz"], [100.0, 1000.0])
        self.assertIs(sweep["executed"], False)
        self.assertIn("not_live_exercised", sweep["api_baseline_status"])
        self.assertEqual(plan["setup"]["fallback_single_frequency_setups"], ["Setup_EC_100Hz", "Setup_EC_1kHz"])
        eddy = plan["boundary"]["eddy_effects"]
        self.assertTrue(eddy["applicable"])
        self.assertEqual(eddy["target"], "m3d.eddy_effects_on")
        self.assertEqual(eddy["kwargs"]["assignment"], ["top_copper"])
        self.assertIs(eddy["kwargs"]["enable_eddy_effects"], True)
        self.assertIs(eddy["kwargs"]["enable_displacement_current"], False)
        band = plan["lowfreq_band_checks"]
        self.assertEqual(len(band["skin_depth_rows"]), 2)
        for row in band["skin_depth_rows"]:
            self.assertLessEqual(row["thickness_over_skin_depth"], 0.1)
        report_names = [item["name"] for item in plan["report_quantity_candidates"]]
        self.assertIn("solid_loss_total_w", report_names)
        solid = plan["report_quantity_candidates"][0]
        self.assertEqual(solid["expression_candidates"], ["SolidLoss"])
        derived = {item["name"]: item for item in plan["derived_quantities"]}
        self.assertEqual(derived["R_ac_lowfreq_ohm"]["formula"], "2 * P_solid_w(f) / current_a**2")
        self.assertEqual(derived["R_ac_lowfreq_ohm"]["per_frequency_hz"], [100.0, 1000.0])
        self.assertEqual(
            plan["acceptance_criterion_ids"], ["KCL-01", "LF-01", "PHYS-01", "PHYS-02", "CONV-01", "PROV-01"]
        )
        targets = [entry.get("target") for entry in plan["operations"]]
        self.assertIn("m3d.eddy_effects_on", targets)
        self.assertIn("setup.add_eddy_current_sweep", targets)
        self.assertEqual(targets.count("m3d.assign_current"), 2)
        self.assertTrue(all(entry["executed"] is False for entry in plan["operations"]))

    def test_balance_100k_plan_and_postprocess_steps(self):
        plan = self.plan["balance_100k_postprocess_plan"]
        self.assertEqual(plan["plan_id"], "balance_100k_postprocess")
        op = plan["operating_point"]
        self.assertEqual(op["mode"], "EddyCurrent")
        self.assertEqual(op["frequency_hz"], 100000.0)
        self.assertEqual(op["frequency_khz"], 100.0)
        self.assertEqual(op["r_ac_formula"], "R_ac(100 kHz) = 2 * P_solid / I_peak**2")
        self.assertEqual(plan["setup"]["props_after_create"]["Frequency"], "100kHz")
        self.assertIsNone(plan["setup"]["sweep"])
        self.assertEqual(plan["setup"]["frequency_points_hz"], [100000.0])
        self.assertTrue(plan["mesh"]["matches_v014_coarse_settings"])
        self.assertTrue(plan["postprocess_prerequisites"])
        self.assertIn("deleted", " ".join(plan["postprocess_prerequisites"]).lower())
        self.assertTrue(plan["boundary"]["eddy_effects"]["applicable"])

        steps = plan["postprocess_steps"]
        expected_ids = [
            "P0_enumerate_report_quantities",
            "P1_extract_total_solid_loss",
            "P2_current_surface_integral_kcl",
            "P3_via_current_split",
            "P4_voltage_drop",
            "P5_terminal_and_poynting_power_balance",
            "P6_loss_decomposition_optional",
            "P7_energy_error_and_convergence",
        ]
        self.assertEqual([step["step_id"] for step in steps], expected_ids)
        self.assertTrue(all(step["executed"] is False for step in steps))
        self.assertNoAnalyzeToken(steps)
        by_id = {step["step_id"]: step for step in steps}
        self.assertIn("SolidLoss", by_id["P1_extract_total_solid_loss"]["kwargs"]["expressions"])
        self.assertEqual(by_id["P1_extract_total_solid_loss"]["unit"], "W")
        self.assertEqual(len(by_id["P2_current_surface_integral_kcl"]["integration_surfaces"]), 5)
        self.assertIn("candidate", by_id["P2_current_surface_integral_kcl"]["expression_status"])
        self.assertEqual(len(by_id["P3_via_current_split"]["via_midplane_sections"]), 2)
        self.assertIn("path-dependent", by_id["P4_voltage_drop"]["caveat"])
        self.assertIn("P_terminal_w", by_id["P5_terminal_and_poynting_power_balance"]["outputs"])
        self.assertIn("closed-surface", by_id["P5_terminal_and_poynting_power_balance"]["optional_independent_check"])
        self.assertEqual(by_id["P7_energy_error_and_convergence"]["criterion_ids"], ["CONV-01"])

        surfaces = {s["surface_id"]: s for s in plan["integration_surfaces"]["surfaces"]}
        self.assertAlmostEqual(surfaces["terminal_top_xmin"]["x_mm"], 0.0, places=12)
        self.assertEqual(surfaces["terminal_top_xmin"]["expected_outward_normal_current_a"], -1.0)
        self.assertEqual(surfaces["terminal_bottom_xmin"]["expected_outward_normal_current_a"], 1.0)
        self.assertAlmostEqual(surfaces["cut_top_before_via"]["x_mm"], 2.75, places=12)
        self.assertAlmostEqual(surfaces["cut_bottom_before_via"]["x_mm"], 2.75, places=12)
        self.assertEqual(surfaces["cut_top_before_via"]["expected_outward_normal_current_a"], 1.0)
        self.assertEqual(surfaces["cut_bottom_before_via"]["expected_outward_normal_current_a"], -1.0)
        self.assertAlmostEqual(surfaces["cut_dead_end_stub"]["x_mm"], 9.3375, places=12)
        self.assertEqual(surfaces["cut_dead_end_stub"]["expected_outward_normal_current_a"], 0.0)

        via_sections = plan["integration_surfaces"]["via_midplane_sections"]
        self.assertEqual([v["via_index"] for v in via_sections], [0, 1])
        for section in via_sections:
            self.assertAlmostEqual(section["z_mm"], 0.8, places=12)
            self.assertAlmostEqual(section["annulus_inner_radius_mm"], 0.15, places=12)
            self.assertAlmostEqual(section["annulus_outer_radius_mm"], 0.175, places=12)
        self.assertEqual(via_sections[0]["center_xy_mm"], [5.5, 0.0])
        self.assertEqual(via_sections[1]["center_xy_mm"], [6.5, 0.0])
        self.assertAlmostEqual(
            via_sections[0]["expected_abs_current_a_1d_ladder_reference"], 0.56594853955, places=8
        )
        self.assertAlmostEqual(
            via_sections[1]["expected_abs_current_a_1d_ladder_reference"], 0.43405146045, places=8
        )
        self.assertTrue(all(section["reference_only"] for section in via_sections))

        report_names = [item["name"] for item in plan["report_quantity_candidates"]]
        self.assertIn("solid_loss_total_w", report_names)
        self.assertIn("terminal_current_surface_integrals_a", report_names)
        self.assertIn("voltage_drop_complex_v", report_names)
        self.assertIn("poynting_flux_power_w", report_names)
        self.assertEqual(
            plan["acceptance_criterion_ids"],
            ["KCL-01", "KCL-02", "KCL-03", "PWR-01", "PWR-02", "PHYS-01", "CONV-01", "MESH-01", "PROV-01"],
        )
        targets = [entry.get("target") for entry in plan["operations"]]
        self.assertIn("m3d.eddy_effects_on", targets)
        self.assertNotIn("setup.add_eddy_current_sweep", targets)
        self.assertTrue(all(entry["executed"] is False for entry in plan["operations"]))

    def test_terminal_power_balance_acceptance_block(self):
        block = self.plan["terminal_power_balance_acceptance"]
        self.assertEqual(block["status"], "PROPOSED_PLAN_CRITERIA_NOT_YET_EVALUATED")
        self.assertIs(block["evaluated"], False)
        self.assertIs(block["evaluated_by_this_plan"], False)
        self.assertEqual(block["thresholds"], PROPOSED_ACCEPTANCE_THRESHOLDS)
        self.assertAlmostEqual(PROPOSED_ACCEPTANCE_THRESHOLDS["kcl_relative_imbalance_max"], 0.01)
        self.assertAlmostEqual(PROPOSED_ACCEPTANCE_THRESHOLDS["terminal_power_vs_solid_loss_relative_diff_max"], 0.02)
        self.assertAlmostEqual(PROPOSED_ACCEPTANCE_THRESHOLDS["mesh_convergence_rel_change_max"], 0.03)
        ids = [criterion["id"] for criterion in block["criteria"]]
        self.assertEqual(
            ids,
            [
                "KCL-01",
                "KCL-02",
                "KCL-03",
                "PWR-01",
                "PWR-02",
                "DC-01",
                "LF-01",
                "PHYS-01",
                "PHYS-02",
                "CONV-01",
                "MESH-01",
                "PROV-01",
            ],
        )
        for criterion in block["criteria"]:
            self.assertEqual(criterion["status"], "not_evaluated_plan_only")
            self.assertTrue(criterion["rule"])
            self.assertTrue(criterion["applies_to"])
            for value in criterion["thresholds"].values():
                self.assertIsInstance(value, (int, float))
                self.assertGreaterEqual(value, 0.0)
        self.assertEqual(self.plan["plan_summary"]["evaluated_acceptance_criteria"], 0)
        self.assertEqual(self.plan["plan_summary"]["proposed_acceptance_criteria"], 12)
        self.assertIn("NOT been applied", block["note"])
        self.assertNoAnalyzeToken(block)

    def test_mesh_refinement_and_report_quantity_candidates(self):
        mesh = self.plan["mesh_refinement_plan"]
        self.assertEqual(mesh["status"], "proposed_candidates_not_executed")
        self.assertIs(mesh["executed"], False)
        self.assertEqual([lvl["mesh_max_length_mm"] for lvl in mesh["levels"]], [0.2, 0.15, 0.1])
        self.assertEqual([lvl["mesh_max_elements"] for lvl in mesh["levels"]], [150000, 300000, 600000])
        self.assertEqual(mesh["levels"][0]["status"], "reference_baseline_matching_v014")
        self.assertIn("0.253156", mesh["open_issue"])
        self.assertIn("failed", mesh["levels"][1]["risk_note"])

        reports = self.plan["report_quantity_candidates"]
        self.assertIs(reports["enumeration_call"]["executed"], False)
        self.assertIs(reports["extraction_call"]["executed"], False)
        self.assertEqual(reports["enumeration_call"]["target"], "m3d.post.available_report_quantities")
        self.assertEqual(reports["extraction_call"]["target"], "m3d.post.get_solution_data")
        self.assertTrue(reports["do_not_assume"])
        self.assertEqual(len(reports["field_calculator_candidates_100k"]), 5)
        field_names = [item["name"] for item in reports["field_calculator_candidates_100k"]]
        self.assertEqual(
            field_names,
            [
                "terminal_and_cutplane_currents_a",
                "via_current_split_a",
                "voltage_drop_100k_v",
                "poynting_flux_power_w",
                "loss_decomposition_w",
            ],
        )
        self.assertTrue(all(item["status"].endswith("not_verified") for item in reports["field_calculator_candidates_100k"]))

    def test_relation_section_quotes_v014_and_v015_read_only(self):
        if not V014_PATH.is_file():
            self.skipTest("V0.1.4 summary artifact not present")
        if not V015_PATH.is_file():
            self.skipTest("V0.1.5 summary artifact not present")
        relation = self.plan["relation_to_existing_v014_v015"]
        v014 = relation["v014_100k_live"]
        self.assertTrue(v014["available"])
        self.assertEqual(v014["relpath"], "artifacts/maxwell_via3d/via3d_live_summary.json")
        self.assertEqual(v014["status"], "UNVERIFIED_LIVE")
        self.assertIs(v014["verified_live"], False)
        self.assertAlmostEqual(v014["frequency_hz"], 100000.0, places=6)
        self.assertAlmostEqual(v014["r_ac_equivalent_ohm"], 0.002416328138, places=12)
        self.assertAlmostEqual(v014["r_ac_mohm"], 2.416328138, places=9)
        self.assertAlmostEqual(v014["raw_solid_loss_w"], 0.001208164069, places=12)
        self.assertEqual(v014["amplitude_convention"], "peak_phasor_AEDT_assign_current_numeric")
        self.assertAlmostEqual(v014["naive_r_dc_reference_ohm"], 0.0025108102652911645, places=12)
        self.assertAlmostEqual(v014["r_ac_over_r_dc_naive"], 0.9623698657770909, places=12)
        self.assertEqual(v014["observed_terminal_face_ids"], {"top_in": 10, "bottom_out": 38})
        self.assertEqual(v014["mesh"]["mesh_max_length_mm"], 0.2)
        self.assertEqual(v014["mesh"]["mesh_max_elements"], 150000)
        self.assertEqual(v014["mesh"]["total_mesh_elements"], 179101)
        self.assertEqual(v014["mesh"]["top_copper_tets"], 31085)
        self.assertEqual(
            v014["mesh"]["adaptive_passes"],
            [{"pass": 1, "tetrahedra": 137227}, {"pass": 2, "tetrahedra": 179101}],
        )
        self.assertIs(v014["mesh"]["mesh_convergence_study_performed"], False)
        self.assertTrue(v014["postchecks_not_performed"])
        self.assertTrue(v014["geometry_match"]["matches"])
        self.assertEqual(v014["geometry_match"]["mismatches"], [])
        self.assertTrue(v014["geometry_match"]["stackup_mm_matches_plan"])
        self.assertTrue(v014["geometry_match"]["via_array_matches_plan"])
        self.assertTrue(v014["operating_point_match"]["matches"])

        v015 = relation["v015_validation_campaign"]
        self.assertTrue(v015["available"])
        self.assertEqual(v015["relpath"], "artifacts/maxwell_via3d_validation/via3d_validation_summary.json")
        self.assertEqual(v015["status"], "FAILED")
        self.assertEqual(v015["solved_case_ids"], ["100k_coarse_repro"])
        self.assertEqual(v015["failed_case_ids"], ["400k_coarse", "100k_fine", "400k_fine"])
        self.assertTrue(v015["reproducibility"]["performed"])
        self.assertTrue(v015["reproducibility"]["passed"])
        self.assertEqual(v015["reproducibility"]["relative_difference"], 0.0)
        self.assertAlmostEqual(v015["reproducibility"]["reference_r_ac_mohm"], 2.416328138, places=9)
        self.assertAlmostEqual(v015["reproducibility"]["repro_r_ac_mohm"], 2.416328138, places=9)
        self.assertFalse(v015["frequency_trend"]["passed"])
        self.assertIs(v015["mesh_convergence_passed"], False)
        self.assertIs(v015["criteria_all_passed"], False)
        self.assertTrue(v015["failed_criteria"])
        self.assertEqual(v015["campaign"]["executed_case_count"], 4)
        self.assertEqual(v015["campaign"]["solved_case_count"], 1)
        self.assertEqual(v015["campaign"]["failed_case_count"], 3)

        review = relation["v015_review_document"]
        if REVIEW_PATH.is_file():
            self.assertTrue(review["available"])
            self.assertEqual(review["relpath"], "docs/research/via_3d_result_review_v015.md")
            self.assertRegex(review["sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(relation["gaps_addressed_by_this_plan"])
        self.assertTrue(relation["gaps_not_closed_by_this_plan"])
        self.assertEqual(relation["status_unchanged"]["v014_100k_live"], "UNVERIFIED_LIVE (quoted; not re-judged)")
        self.assertEqual(relation["status_unchanged"]["v015_validation_campaign"], "FAILED (quoted; not re-judged)")
        self.assertEqual(relation["status_unchanged"]["hardware_release_status"], "NOT_RELEASED")

    def test_analytical_references_embedded_in_plan(self):
        l0 = self.plan["analytical_l0_references"]
        cfg = self.cfg
        self.assertEqual(l0, build_analytical_l0_references(cfg))
        self.assertAlmostEqual(
            l0["ladder_1d_series_parallel"]["r_dc_ladder_opt_mohm"],
            ladder_dc_references(cfg)["r_dc_ladder_opt_mohm"],
            places=12,
        )
        self.assertAlmostEqual(
            l0["naive_v014_style"]["r_dc_naive_total_mohm"],
            naive_dc_reference(cfg)["r_dc_naive_total_mohm"],
            places=12,
        )
        self.assertEqual(len(l0["skin_depth_checks"]), 3)

    def test_non_default_config_marks_v014_geometry_mismatch_and_recomputes_surfaces(self):
        if not V014_PATH.is_file():
            self.skipTest("V0.1.4 summary artifact not present")
        cfg = ViaAnchorPlanConfig(via_pitch_m=1.2e-3)
        plan = build_anchor_plan(cfg)
        geom_match = plan["relation_to_existing_v014_v015"]["v014_100k_live"]["geometry_match"]
        self.assertFalse(geom_match["matches"])
        fields = {item["field"] for item in geom_match["mismatches"]}
        self.assertEqual(fields, {"via_pitch_m", "via_centers_m"})
        # Stackup is unchanged, only via positions/pitch differ from V0.1.4.
        self.assertTrue(geom_match["stackup_mm_matches_plan"])
        self.assertFalse(geom_match["via_array_matches_plan"])
        # Frequency/current/mesh operating point is still the V0.1.4 coarse point.
        self.assertTrue(
            plan["relation_to_existing_v014_v015"]["v014_100k_live"]["operating_point_match"]["matches"]
        )
        # Changing current_a changes only the operating point, not the geometry match.
        plan_other_current = build_anchor_plan(ViaAnchorPlanConfig(current_a=2.0))
        rel_other = plan_other_current["relation_to_existing_v014_v015"]["v014_100k_live"]
        self.assertTrue(rel_other["geometry_match"]["matches"])
        self.assertFalse(rel_other["operating_point_match"]["matches"])
        self.assertIn("current_a", {m["field"] for m in rel_other["operating_point_match"]["mismatches"]})
        surfaces = {
            s["surface_id"]: s
            for s in plan["balance_100k_postprocess_plan"]["integration_surfaces"]["surfaces"]
        }
        # Via centres move to 5.4 / 6.6 mm: x_cut = 2.7 mm, x_stub = 9.3875 mm.
        self.assertAlmostEqual(surfaces["cut_top_before_via"]["x_mm"], 2.7, places=12)
        self.assertAlmostEqual(surfaces["cut_dead_end_stub"]["x_mm"], 9.3875, places=12)
        via_sections = plan["balance_100k_postprocess_plan"]["integration_surfaces"]["via_midplane_sections"]
        self.assertEqual(via_sections[0]["center_xy_mm"], [5.4, 0.0])
        self.assertEqual(via_sections[1]["center_xy_mm"], [6.6, 0.0])
        self.assertNoAnalyzeToken(plan)


# ---------------------------------------------------------------------------
# 5. Existing evidence loading (tolerant / non-fabricating)
# ---------------------------------------------------------------------------
class TestEvidenceLoading(AnchorAssertMixin, unittest.TestCase):
    def test_load_existing_evidence_from_repo(self):
        if not V014_PATH.is_file() or not V015_PATH.is_file():
            self.skipTest("V0.1.4/V0.1.5 summary artifacts not present")
        evidence = load_existing_evidence()
        self.assertIn("read-only", evidence["policy"])
        for key in ("v014", "v015"):
            entry = evidence[key]
            self.assertTrue(entry["available"], key)
            self.assertTrue(entry["relpath"].startswith("artifacts/"))
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(entry["size_bytes"], 0)
            self.assertIsInstance(entry["data"], dict)
        self.assertTrue(evidence["v015_review_doc"]["available"])
        self.assertEqual(evidence["v015_review_doc"]["relpath"], "docs/research/via_3d_result_review_v015.md")
        self.assertNotIn("data", evidence["v015_review_doc"])

    def test_missing_evidence_root_is_tolerated(self):
        cfg = ViaAnchorPlanConfig()
        with tempfile.TemporaryDirectory() as tmp:
            evidence = load_existing_evidence(tmp)
            for key in ("v014", "v015", "v015_review_doc"):
                self.assertFalse(evidence[key]["available"], key)
                self.assertIn("file not found", evidence[key]["error"])
            plan = build_anchor_plan(cfg, root=tmp)
        relation = plan["relation_to_existing_v014_v015"]
        self.assertFalse(relation["v014_100k_live"]["available"])
        self.assertIsNone(relation["v014_100k_live"]["quoted_values"])
        self.assertFalse(relation["v015_validation_campaign"]["available"])
        self.assertFalse(relation["v015_review_document"]["available"])
        self.assertEqual(relation["status_unchanged"]["hardware_release_status"], "NOT_RELEASED")
        # The plan itself is still complete and unexecuted; no values were invented.
        self.assertEqual(plan["status"], STATUS_PLAN)
        self.assertAllExecutedFalse(plan)
        self.assertEqual(plan["geometry_summary"]["via_array"]["via_count"], 2)
        self.assertJsonRoundTrip(plan)

    def test_corrupt_or_non_object_evidence_is_reported(self):
        cfg = ViaAnchorPlanConfig()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "artifacts" / "maxwell_via3d").mkdir(parents=True)
            (root / "artifacts" / "maxwell_via3d_validation").mkdir(parents=True)
            (root / "artifacts" / "maxwell_via3d" / "via3d_live_summary.json").write_text(
                "{not valid json", encoding="utf-8"
            )
            (root / "artifacts" / "maxwell_via3d_validation" / "via3d_validation_summary.json").write_text(
                "[]", encoding="utf-8"
            )
            evidence = load_existing_evidence(root)
            self.assertFalse(evidence["v014"]["available"])
            self.assertIn("JSON parse failed", evidence["v014"]["error"])
            self.assertFalse(evidence["v015"]["available"])
            self.assertIn("not an object", evidence["v015"]["error"])
            plan = build_anchor_plan(cfg, root=root)
        relation = plan["relation_to_existing_v014_v015"]
        self.assertFalse(relation["v014_100k_live"]["available"])
        self.assertIn("JSON parse failed", relation["v014_100k_live"]["error"])
        self.assertFalse(relation["v015_validation_campaign"]["available"])
        self.assertJsonRoundTrip(plan)


# ---------------------------------------------------------------------------
# 6. No ansys/pyaedt import and no solver call
# ---------------------------------------------------------------------------
class TestNoAnsysImport(AnchorAssertMixin, unittest.TestCase):
    def test_module_source_has_no_ansys_import_or_solve_call(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        lowered = source.lower()
        for forbidden in (
            "import ansys",
            "from ansys",
            "import pyaedt",
            "from pyaedt",
            "import pyaedt.core",
            ".analyze(",
            "m3d.analyze",
            "analyze(",
            "analyze",
        ):
            self.assertNotIn(forbidden, lowered, forbidden)

    def test_build_plan_and_dry_run_work_with_import_guard(self):
        cfg = ViaAnchorPlanConfig()
        real_import = builtins.__import__
        seen_imports: list[str] = []

        def guarded_import(name, *args, **kwargs):
            if name.split(".")[0] in ("ansys", "pyaedt"):
                seen_imports.append(name)
                raise AssertionError(f"offline plan must not import {name}")
            return real_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "existing"
            existing.mkdir()
            missing = Path(tmp) / "missing" / "nested"
            with mock.patch.object(builtins, "__import__", side_effect=guarded_import):
                plan = build_anchor_plan(cfg)
                artifact = build_anchor_artifact(cfg)
                result = run_anchor_plan_dry_run(cfg, existing)
                result_missing = run_anchor_plan_dry_run(cfg, missing)
            self.assertEqual(seen_imports, [])
            self.assertEqual(list(existing.iterdir()), [])
            self.assertFalse(missing.exists())
            self.assertFalse(missing.parent.exists())
        self.assertEqual(plan["status"], STATUS_PLAN)
        self.assertEqual(artifact["status"], STATUS_PLAN)
        self.assertEqual(result["status"], STATUS_DRY_RUN)
        self.assertEqual(result_missing["status"], STATUS_DRY_RUN)
        self.assertAllExecutedFalse(result)
        self.assertJsonRoundTrip(result)

    def test_subprocess_with_meta_path_guard(self):
        code = textwrap.dedent(
            f"""
            import importlib.abc
            import json
            import sys
            import tempfile
            from pathlib import Path

            sys.path.insert(0, {str(ROOT / "src")!r})

            class BlockAnsys(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname.split(".")[0] in ("ansys", "pyaedt"):
                        raise ImportError("blocked for test: " + fullname)
                    return None

            sys.meta_path.insert(0, BlockAnsys())

            from planarmag.solvers.maxwell import via_anchor_plan as anchor

            cfg = anchor.ViaAnchorPlanConfig()
            plan = anchor.build_anchor_plan(cfg)
            artifact = anchor.build_anchor_artifact(cfg)
            json.dumps(plan, allow_nan=False)
            json.dumps(artifact, allow_nan=False)
            assert plan["status"] == "UNVERIFIED_DRY_RUN_NOT_EXECUTED"
            assert plan["executed"] is False
            assert artifact["executed"] is False

            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                existing = tmp_path / "existing"
                existing.mkdir()
                missing = tmp_path / "not_created" / "nested"
                res_existing = anchor.run_anchor_plan_dry_run(cfg, existing)
                res_missing = anchor.run_anchor_plan_dry_run(cfg, missing)
                assert res_existing["status"] == "UNVERIFIED_DRY_RUN"
                assert res_existing["plan_written"] is False
                assert res_existing["workdir_created"] is False
                assert res_missing["status"] == "UNVERIFIED_DRY_RUN"
                assert list(existing.iterdir()) == []
                assert not missing.exists() and not missing.parent.exists()

                out = tmp_path / "artifact.json"
                anchor.write_anchor_artifact(out, artifact)
                assert out.is_file()
                on_disk = json.loads(out.read_text(encoding="utf-8"))
                assert on_disk["status"] == "UNVERIFIED_DRY_RUN_NOT_EXECUTED"
                assert on_disk["executed"] is False

            leaked = sorted(m for m in sys.modules if m.split(".")[0] in ("ansys", "pyaedt"))
            assert not leaked, leaked
            print("VIA_ANCHOR_PLAN_NO_ANSYS_OK")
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
        self.assertIn("VIA_ANCHOR_PLAN_NO_ANSYS_OK", proc.stdout)


# ---------------------------------------------------------------------------
# 7. Pure dry-run behaviour
# ---------------------------------------------------------------------------
class TestDryRun(AnchorAssertMixin, unittest.TestCase):
    def test_dry_run_status_and_it_creates_no_file_or_directory(self):
        cfg = ViaAnchorPlanConfig()
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "existing"
            existing.mkdir()
            missing = Path(tmp) / "missing" / "nested"

            res_existing = run_anchor_plan_dry_run(cfg, existing)
            res_missing = run_anchor_plan_dry_run(cfg, missing)
            res_no_workdir = run_anchor_plan_dry_run(cfg)

            self.assertEqual(list(existing.iterdir()), [])
            self.assertFalse(missing.exists())
            self.assertFalse(missing.parent.exists())

        for result, expected_exists in ((res_existing, True), (res_missing, False)):
            self.assertEqual(result["status"], STATUS_DRY_RUN)
            self.assertEqual(result["status"], "UNVERIFIED_DRY_RUN")
            self.assertEqual(result["plan_status"], STATUS_PLAN)
            self.assertEqual(result["plan"]["status"], STATUS_PLAN)
            self.assertIs(result["executed"], False)
            self.assertIs(result["solve_executed"], False)
            self.assertIs(result["solve_completed"], False)
            self.assertEqual(result["solve_calls"], 0)
            self.assertIs(result["verified_live"], False)
            self.assertIs(result["is_solver_result"], False)
            self.assertIs(result["is_rdc_result"], False)
            self.assertIs(result["is_validation_result"], False)
            self.assertEqual(result["hardware_release_status"], "NOT_RELEASED")
            self.assertIs(result["workdir_exists"], expected_exists)
            self.assertIs(result["workdir_created"], False)
            self.assertIs(result["plan_written"], False)
            self.assertIsNone(result["plan_file"])
            self.assertEqual(result["files_written"], [])
            self.assertEqual(result["directories_created"], [])
            self.assertIsNone(result["error"])
            self.assertIn("no file or directory", result["note"].lower())
            self.assertJsonRoundTrip(result)
            self.assertAllExecutedFalse(result)
            self.assertNoAnalyzeToken(result)

        self.assertIsNone(res_no_workdir["workdir"])
        self.assertIsNone(res_no_workdir["workdir_exists"])
        self.assertEqual(res_no_workdir["status"], STATUS_DRY_RUN)
        self.assertEqual(res_no_workdir["files_written"], [])
        self.assertIn("no file or directory", res_no_workdir["note"].lower())

    def test_dry_run_rejects_file_as_workdir(self):
        cfg = ViaAnchorPlanConfig()
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / "a_file.txt"
            file_path.write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                run_anchor_plan_dry_run(cfg, file_path)
            self.assertEqual(file_path.read_text(encoding="utf-8"), "x")
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["a_file.txt"])

    def test_dry_run_has_no_execute_parameter_and_is_not_a_solver_entrypoint(self):
        params = inspect.signature(run_anchor_plan_dry_run).parameters
        self.assertNotIn("execute", params)
        self.assertEqual(list(params), ["config", "workdir", "root"])
        self.assertNotIn("execute", inspect.signature(build_anchor_plan).parameters)
        self.assertNotIn("execute", inspect.signature(build_anchor_artifact).parameters)

    def test_dry_run_does_not_touch_fake_ansys_modules(self):
        cfg = ViaAnchorPlanConfig()
        calls: list[tuple] = []
        fake_core = mock.MagicMock()
        fake_core.Maxwell3d.side_effect = lambda *args, **kwargs: calls.append((args, kwargs))
        fake_ansys = mock.MagicMock()
        fake_aedt = mock.MagicMock()
        fake_pyaedt = mock.MagicMock()
        with mock.patch.dict(
            sys.modules,
            {
                "ansys": fake_ansys,
                "ansys.aedt": fake_aedt,
                "ansys.aedt.core": fake_core,
                "pyaedt": fake_pyaedt,
            },
        ):
            result = run_anchor_plan_dry_run(cfg)
        self.assertEqual(calls, [])
        self.assertEqual(fake_core.mock_calls, [])
        self.assertEqual(fake_ansys.mock_calls, [])
        self.assertEqual(fake_aedt.mock_calls, [])
        self.assertEqual(fake_pyaedt.mock_calls, [])
        self.assertEqual(result["status"], STATUS_DRY_RUN)
        self.assertEqual(result["solve_calls"], 0)


# ---------------------------------------------------------------------------
# 8. Artifact build / write / on-disk consistency
# ---------------------------------------------------------------------------
class TestArtifactFile(AnchorAssertMixin, unittest.TestCase):
    REQUIRED_KEYS = {
        "schema_version",
        "plan_schema_version",
        "artifact_kind",
        "status",
        "executed",
        "solve_executed",
        "verified_live",
        "is_solver_result",
        "is_rdc_result",
        "is_validation_result",
        "hardware_release_status",
        "config",
        "geometry_summary",
        "geometry_operations",
        "dc_anchor_plan",
        "lowfreq_anchor_plan",
        "balance_100k_postprocess_plan",
        "mesh_refinement_plan",
        "report_quantity_candidates",
        "terminal_power_balance_acceptance",
        "analytical_l0_references",
        "relation_to_existing_v014_v015",
        "limitations",
    }

    def test_build_anchor_artifact_schema_and_flags(self):
        cfg = ViaAnchorPlanConfig()
        artifact = build_anchor_artifact(cfg)
        default_artifact = build_anchor_artifact()
        self.assertEqual(artifact["schema_version"], ARTIFACT_SCHEMA_VERSION)
        self.assertEqual(artifact["plan_schema_version"], PLAN_SCHEMA_VERSION)
        self.assertEqual(artifact["artifact_kind"], "offline_dry_run_plan_only")
        self.assertEqual(artifact["artifact_filename"], ARTIFACT_FILENAME)
        self.assertEqual(artifact["artifact_size_limit_bytes"], 150 * 1024)
        self.assertEqual(artifact["status"], STATUS_PLAN)
        self.assertIs(artifact["executed"], False)
        self.assertEqual(artifact["hardware_release_status"], "NOT_RELEASED")
        self.assertTrue(self.REQUIRED_KEYS.issubset(artifact.keys()))
        self.assertEqual(
            _normalize_generated_at(artifact), _normalize_generated_at(default_artifact)
        )
        self.assertJsonRoundTrip(artifact)
        self.assertAllExecutedFalse(artifact)
        self.assertNoAnalyzeToken(artifact)
        # Build result is below the artifact size limit in serialized form.
        self.assertLess(len(serialize_json(artifact).encode("utf-8")), ARTIFACT_SIZE_LIMIT_BYTES)

    def test_on_disk_artifact_is_current_compact_and_unexecuted(self):
        if not ARTIFACT_PATH.is_file():
            self.skipTest("artifact not generated yet")
        raw = ARTIFACT_PATH.read_bytes()
        self.assertLess(len(raw), 150 * 1024)
        self.assertLess(len(raw), ARTIFACT_SIZE_LIMIT_BYTES)
        on_disk = json.loads(raw.decode("utf-8"))
        self.assertEqual(on_disk["schema_version"], ARTIFACT_SCHEMA_VERSION)
        self.assertEqual(on_disk["plan_schema_version"], PLAN_SCHEMA_VERSION)
        self.assertEqual(on_disk["status"], STATUS_PLAN)
        self.assertIs(on_disk["plan_only"], True)
        for key in (
            "executed",
            "solve_included_in_plan",
            "solve_executed",
            "verified_live",
            "is_solver_result",
            "is_rdc_result",
            "is_validation_result",
        ):
            self.assertIs(on_disk[key], False, key)
        self.assertEqual(on_disk["hardware_release_status"], "NOT_RELEASED")
        self.assertTrue(self.REQUIRED_KEYS.issubset(on_disk.keys()))
        self.assertAllExecutedFalse(on_disk)
        self.assertNoAnalyzeToken(on_disk)
        # The on-disk artifact must match what the current code/evidence produces.
        fresh = build_anchor_artifact(ViaAnchorPlanConfig())
        self.assertEqual(_normalize_generated_at(on_disk), _normalize_generated_at(fresh))
        # No raw solver files and no absolute host paths.
        raw_text = raw.decode("utf-8")
        self.assertIsNone(re.search(r"[A-Za-z]:\\\\", raw_text))
        self.assertNotIn("/Users/", raw_text)
        self.assertNotIn("/home/", raw_text)

    def test_write_anchor_artifact_atomic_and_size_limit(self):
        artifact = build_anchor_artifact(ViaAnchorPlanConfig())
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "artifact.json"
            written = write_anchor_artifact(out, artifact)
            self.assertEqual(written, out)
            self.assertTrue(out.is_file())
            self.assertEqual([p.name for p in tmp_path.iterdir()], ["artifact.json"])
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded, artifact)
            self.assertEqual(out.stat().st_size, len(serialize_json(artifact).encode("utf-8")))

            # Exact size boundary: size passes, size - 1 fails without writing.
            exact = out.stat().st_size
            out_ok = tmp_path / "exact.json"
            write_anchor_artifact(out_ok, artifact, size_limit_bytes=exact)
            self.assertEqual(out_ok.stat().st_size, exact)
            out_too_big = tmp_path / "too_big.json"
            with self.assertRaises(ValueError):
                write_anchor_artifact(out_too_big, artifact, size_limit_bytes=exact - 1)
            self.assertFalse(out_too_big.exists())
            self.assertFalse(out_too_big.with_name(out_too_big.name + ".tmp").exists())

            # Parent directory is never created.
            missing_parent = tmp_path / "missing" / "nested" / "artifact.json"
            with self.assertRaises(FileNotFoundError):
                write_anchor_artifact(missing_parent, artifact)
            self.assertFalse((tmp_path / "missing").exists())

            # Parent path that is a file is rejected.
            a_file = tmp_path / "plain.txt"
            a_file.write_text("x", encoding="utf-8")
            with self.assertRaises(NotADirectoryError):
                write_anchor_artifact(a_file / "artifact.json", artifact)

            # Target that is a directory is rejected.
            a_dir = tmp_path / "dir_target"
            a_dir.mkdir()
            with self.assertRaises(IsADirectoryError):
                write_anchor_artifact(a_dir, artifact)

    def test_write_anchor_artifact_refuses_executed_or_non_plan_payloads(self):
        artifact = build_anchor_artifact(ViaAnchorPlanConfig())
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "artifact.json"
            for key, value in (("executed", True), ("status", "VERIFIED_LIVE"), ("status", "UNVERIFIED_LIVE")):
                bad = dict(artifact)
                bad[key] = value
                with self.assertRaises(ValueError, msg=f"{key}={value!r} must be rejected"):
                    write_anchor_artifact(out, bad)
                self.assertFalse(out.exists())
            with self.assertRaises(TypeError):
                write_anchor_artifact(out, ["not", "a", "dict"])  # type: ignore[arg-type]

    def test_cli_main_writes_plan_artifact_without_creating_directories(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "cli_artifact.json"
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                rc = anchor.main(["--output", str(out), "--root", str(tmp_path / "empty_root")])
            self.assertEqual(rc, 0)
            self.assertTrue(out.is_file())
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema_version"], ARTIFACT_SCHEMA_VERSION)
            self.assertEqual(loaded["status"], STATUS_PLAN)
            self.assertIs(loaded["executed"], False)
            # Evidence root is empty: quoted evidence is marked unavailable, nothing invented.
            self.assertFalse(loaded["relation_to_existing_v014_v015"]["v014_100k_live"]["available"])
            self.assertFalse((tmp_path / "empty_root").exists())
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["status"], STATUS_PLAN)
            self.assertIs(summary["executed"], False)
            self.assertEqual(
                summary["plans"],
                ["dc_conduction_anchor", "lowfreq_eddy_current_anchor", "balance_100k_postprocess"],
            )

            # Missing parent directory is never created by the CLI write path.
            missing_out = tmp_path / "missing" / "nested" / "cli_artifact.json"
            with self.assertRaises(FileNotFoundError):
                anchor.main(["--output", str(missing_out), "--root", str(tmp_path)])
            self.assertFalse((tmp_path / "missing").exists())


if __name__ == "__main__":
    unittest.main()
