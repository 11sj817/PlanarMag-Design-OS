"""Tests for BENCHMARK-001 sharing-factor and N=20 loss-budget teaching sensitivity."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from planarmag.analytical.conductor import (
    copper_resistivity,
    min_vias_for_loss,
    parallel_via_loss,
    via_dc_resistance,
)
from planarmag.core.io import sha256_file
from planarmag.optimization.sharing_budget import (
    DEFAULT_SCAN_CSV,
    LOSS_BUDGET_W,
    N0_REFERENCE,
    TARGET_CURRENT_RMS_A,
    assess_layout_loss,
    assess_n20_loss_budget,
    load_layout_solution,
    load_scan_rows,
    max_scaled_via_current_a,
    min_vias_fixed_sharing_factor,
    sharing_factor,
    via_group_loss_w,
)

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "benchmark-001"
RHO_60_OVER_20 = 1.0 + 3.93e-3 * (60.0 - 20.0)  # 1.1572 linear copper model


class TestSharingFactorMath(unittest.TestCase):
    def test_equal_two_vias_sharing_factor_is_one(self):
        self.assertAlmostEqual(sharing_factor([0.5, 0.5], 1.0), 1.0, places=12)
        self.assertAlmostEqual(sharing_factor([0.5, 0.5]), 1.0, places=12)
        r = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3)
        p = via_group_loss_w([0.5, 0.5], r, target_current_rms_a=TARGET_CURRENT_RMS_A)
        self.assertAlmostEqual(p, parallel_via_loss(TARGET_CURRENT_RMS_A, 2, r, 1.0), places=12)

    def test_unequal_two_vias_sharing_factor_is_1p25(self):
        self.assertAlmostEqual(sharing_factor([1.5, 0.5], 2.0), 1.25, places=12)
        self.assertAlmostEqual(sharing_factor([1.5, 0.5]), 1.25, places=12)
        r = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3)
        p = via_group_loss_w([1.5, 0.5], r, target_current_rms_a=TARGET_CURRENT_RMS_A)
        expected = r * (1.5**2 + 0.5**2) * (TARGET_CURRENT_RMS_A / 2.0) ** 2
        self.assertAlmostEqual(p, expected, places=12)
        # Equivalent S form: P = S * R_single * I_target^2 / N
        self.assertAlmostEqual(p, 1.25 * r * TARGET_CURRENT_RMS_A**2 / 2.0, places=12)
        # Linear scaling of the largest single-via current: 1.5 A of 2 A total -> 49.98 A of 66.64 A
        self.assertAlmostEqual(
            max_scaled_via_current_a([1.5, 0.5], target_current_rms_a=TARGET_CURRENT_RMS_A),
            1.5 * TARGET_CURRENT_RMS_A / 2.0,
            places=12,
        )

    def test_loss_formula_explicit_scaling_factor(self):
        r = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3)
        currents = [0.6, 0.4]  # 1.0 A total solve
        p = via_group_loss_w(currents, r, target_current_rms_a=66.64, solve_total_current_a=1.0)
        expected = r * (0.6**2 + 0.4**2) * (66.64 / 1.0) ** 2
        self.assertAlmostEqual(p, expected, places=12)
        self.assertAlmostEqual((66.64 / 1.0) ** 2, 4440.8896, places=10)

    def test_temperature_scaling_60c_uses_linear_copper_model(self):
        rho20 = copper_resistivity(20.0)
        rho60 = copper_resistivity(60.0)
        self.assertAlmostEqual(rho60 / rho20, RHO_60_OVER_20, places=12)
        self.assertAlmostEqual(rho60 / rho20, 1.1572, places=12)
        r20 = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3, rho20)
        r60 = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3, rho60)
        currents = [1.5, 0.5]
        p20 = via_group_loss_w(currents, r20, target_current_rms_a=66.64)
        p60 = via_group_loss_w(currents, r60, target_current_rms_a=66.64)
        self.assertAlmostEqual(p60 / p20, RHO_60_OVER_20, places=12)

        assessment = assess_layout_loss(
            currents,
            layout_meta={"coupon_id": "synthetic-two-via", "n_vias": 2},
            target_current_rms_a=66.64,
        )
        self.assertAlmostEqual(assessment["r_single_20c_ohm"], r20, places=15)
        self.assertAlmostEqual(assessment["r_single_60c_ohm"], r60, places=15)
        self.assertAlmostEqual(assessment["p_loss_20c_w"], p20, places=12)
        self.assertAlmostEqual(assessment["p_loss_60c_w"], p60, places=12)
        self.assertAlmostEqual(assessment["p_loss_60c_w"] / assessment["p_loss_20c_w"], RHO_60_OVER_20, places=12)
        self.assertAlmostEqual(assessment["sharing_factor_S"], 1.25, places=12)
        self.assertFalse(assessment["budget_ok_20c"])
        self.assertFalse(assessment["budget_ok_60c"])
        self.assertEqual(assessment["n_min_fixed_S_assumption_20c"], 24)
        self.assertEqual(assessment["n_min_fixed_S_assumption_60c"], 28)

    def test_n_min_fixed_s_rounds_up_and_matches_conductor_formula(self):
        self.assertEqual(min_vias_fixed_sharing_factor(20, 0.25, 0.25), 20)  # exact boundary, no spurious +1
        self.assertEqual(min_vias_fixed_sharing_factor(20, 0.7930997332956662, 0.25), 64)  # 63.448 -> 64
        self.assertEqual(min_vias_fixed_sharing_factor(20, 1.0862135653669855, 0.25), 87)  # 86.897 -> 87
        self.assertEqual(min_vias_fixed_sharing_factor(4, 0.3601, 0.25), 6)  # 5.7616 -> 6
        self.assertEqual(min_vias_fixed_sharing_factor(2, 0.0, 0.25), 1)

        r = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3)
        p = r * (1.5**2 + 0.5**2) * (66.64 / 2.0) ** 2
        n_min = min_vias_fixed_sharing_factor(2, p, 0.25)
        self.assertEqual(n_min, 24)
        self.assertEqual(n_min, min_vias_for_loss(66.64, r, 0.25, 1.25))
        # Under fixed S, N_min meets the budget and N_min-1 does not.
        self.assertLessEqual(p * 2 / n_min, 0.25)
        self.assertGreater(p * 2 / (n_min - 1), 0.25)

        with self.assertRaises(ValueError):
            min_vias_fixed_sharing_factor(0, 0.3, 0.25)
        with self.assertRaises(ValueError):
            min_vias_fixed_sharing_factor(2, 0.3, 0.0)
        with self.assertRaises(ValueError):
            min_vias_fixed_sharing_factor(2, -0.1, 0.25)

    def test_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):
            sharing_factor([])
        with self.assertRaises(ValueError):
            sharing_factor([0.5, 0.5], total_current_a=0.0)
        with self.assertRaises(ValueError):
            sharing_factor([0.5, 0.5], total_current_a=2.0)  # implies S=0.25 < 1
        with self.assertRaises(ValueError):
            sharing_factor([1.0, float("nan")])
        with self.assertRaises(ValueError):
            assess_layout_loss([0.5, 0.25], solve_total_current_a=1.0)  # sum does not match solve total
        with self.assertRaises(ValueError):
            assess_layout_loss([0.5, 0.5], layout_meta={"n_vias": 3})


class TestDataLoadingAndErrors(unittest.TestCase):
    def test_missing_scan_csv_raises_file_not_found(self):
        missing = ROOT / "artifacts" / "__does_not_exist__" / "n20_layout_scan.csv"
        with self.assertRaises(FileNotFoundError):
            assess_n20_loss_budget(missing)
        with self.assertRaises(FileNotFoundError):
            load_scan_rows(missing)

    def test_missing_solution_json_raises_file_not_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            scan_csv = tmp_path / "n20_layout_scan.csv"
            row = {"coupon_id": "layout-missing", "artifact_dir": str(tmp_path), "n_vias": "2"}
            with self.assertRaises(FileNotFoundError):
                load_layout_solution(scan_csv, row)

    def test_invalid_solution_json_and_empty_csv_raise_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            coupon = "layout-bad"
            scan_csv = tmp_path / "n20_layout_scan.csv"
            row = {"coupon_id": coupon, "artifact_dir": str(tmp_path), "n_vias": "2"}
            (tmp_path / f"{coupon}.json").write_text(
                json.dumps({"status": "PASSED", "coupon": {}, "via_currents_a": []}), encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                load_layout_solution(scan_csv, row)
            # A failed FEMM run is rejected, not silently treated as valid data.
            (tmp_path / f"{coupon}.json").write_text(
                json.dumps({"status": "FAILED", "via_currents_a": [0.5, 0.5]}), encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                load_layout_solution(scan_csv, row)
            # A header-only CSV contains no layouts.
            empty_csv = tmp_path / "empty_scan.csv"
            empty_csv.write_text("status,coupon_id,artifact_dir,n_vias\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_scan_rows(empty_csv)


class TestRealN20LayoutScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.csv_path, cls.rows = load_scan_rows(DEFAULT_SCAN_CSV)
        cls.csv_sha_before = sha256_file(DEFAULT_SCAN_CSV)
        cls.assessment = assess_n20_loss_budget()
        cls.csv_sha_after = sha256_file(DEFAULT_SCAN_CSV)

    def test_real_csv_has_12_rows_and_is_read_only(self):
        self.assertEqual(len(self.rows), 12)
        self.assertEqual(self.csv_path.resolve(), DEFAULT_SCAN_CSV.resolve())
        self.assertEqual(self.csv_sha_before, self.csv_sha_after)
        self.assertEqual(len(self.assessment["layouts"]), 12)

    def test_all_layouts_20c_exceed_0p25w_budget(self):
        layouts = self.assessment["layouts"]
        self.assertEqual(len(layouts), 12)
        for layout, row in zip(layouts, self.rows):
            self.assertEqual(layout["layout_id"], row["coupon_id"])
            self.assertEqual(layout["n_vias"], 20)
            self.assertEqual(len(layout["via_currents_a"]), 20)
            # Recomputed S matches the persisted per-layout sharing factor and the 3.30..4.53 range.
            self.assertAlmostEqual(layout["sharing_factor_S"], float(row["sharing_factor"]), places=9)
            self.assertGreaterEqual(layout["sharing_factor_S"], 3.30)
            self.assertLessEqual(layout["sharing_factor_S"], 4.53)
            # Existing approximation: every N=20 layout exceeds 0.25 W at 20 C (and at 60 C).
            self.assertGreater(layout["p_loss_20c_w"], LOSS_BUDGET_W)
            self.assertFalse(layout["budget_ok_20c"])
            self.assertGreater(layout["p_loss_60c_w"], layout["p_loss_20c_w"])
            self.assertAlmostEqual(layout["p_loss_60c_w"] / layout["p_loss_20c_w"], RHO_60_OVER_20, places=12)
            self.assertFalse(layout["budget_ok_60c"])
            self.assertAlmostEqual(
                layout["p_loss_20c_w"],
                layout["sharing_factor_S"] * parallel_via_loss(TARGET_CURRENT_RMS_A, 20, layout["r_single_20c_ohm"], 1.0),
                places=10,
            )
            self.assertGreaterEqual(layout["n_min_fixed_S_assumption_20c"], N0_REFERENCE)
            # Fixed-S N_min is self-consistent with the budget: N_min passes, N_min-1 does not.
            n_min = layout["n_min_fixed_S_assumption_20c"]
            self.assertLessEqual(layout["p_loss_20c_w"] * layout["n_vias"] / n_min, LOSS_BUDGET_W + 1e-12)
            self.assertGreater(layout["p_loss_20c_w"] * layout["n_vias"] / (n_min - 1), LOSS_BUDGET_W)

        summary = self.assessment["summary"]
        self.assertEqual(summary["n_layouts"], 12)
        self.assertEqual(summary["n_budget_ok_20c"], 0)
        self.assertEqual(summary["n_budget_ok_60c"], 0)
        self.assertTrue(summary["none_pass_0p25W_with_current_approx"])
        self.assertTrue(summary["none_pass_0p25W_at_20c"])
        self.assertTrue(summary["none_pass_0p25W_at_60c"])
        self.assertLess(summary["p_loss_20c_w_min"], summary["p_loss_20c_w_max"])
        self.assertAlmostEqual(summary["p_loss_20c_w_min"], min(l["p_loss_20c_w"] for l in layouts), places=12)
        self.assertAlmostEqual(summary["p_loss_20c_w_max"], max(l["p_loss_20c_w"] for l in layouts), places=12)
        self.assertEqual(summary["n_min_fixed_S_assumption_20c_min"], 64)
        self.assertEqual(summary["n_min_fixed_S_assumption_20c_max"], 87)
        self.assertEqual(summary["n_min_fixed_S_assumption_60c_min"], 74)
        self.assertEqual(summary["n_min_fixed_S_assumption_60c_max"], 101)
        ideal = summary["ideal_equal_sharing_reference"]
        self.assertEqual(ideal["n_vias"], 20)
        self.assertEqual(ideal["n_min_ideal_20c"], 20)
        self.assertTrue(ideal["budget_ok_20c"])
        self.assertAlmostEqual(ideal["p_loss_20c_w"], 0.2399517838609196, places=12)
        self.assertAlmostEqual(
            ideal["p_loss_20c_w"],
            layouts[0]["p_loss_20c_w"] / layouts[0]["sharing_factor_S"],
            places=12,
        )

    def test_persisted_artifact_matches_analysis_and_marks_scope(self):
        artifact_path = ART / "n20_loss_budget_assessment.json"
        self.assertTrue(artifact_path.is_file(), f"missing artifact: {artifact_path}")
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        self.assertEqual(artifact["benchmark"], "BENCHMARK-001")
        self.assertEqual(artifact["schema_version"], "1.0")
        self.assertEqual(len(artifact["layouts"]), 12)
        self.assertEqual(artifact["summary"], self.assessment["summary"])
        self.assertEqual(artifact["layouts"], self.assessment["layouts"])
        self.assertEqual(artifact["inputs"]["scan_csv_sha256"], self.csv_sha_after)
        self.assertIn("NOT a physical/hardware result", artifact["scope"])
        self.assertIn("NOT_RELEASED", artifact["scope"])
        self.assertIn("assumes S", artifact["formula"]["n_min_fixed_S_assumption"])
        self.assertTrue(artifact["summary"]["none_pass_0p25W_with_current_approx"])


if __name__ == "__main__":
    unittest.main()
