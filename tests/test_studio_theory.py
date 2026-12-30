"""Tests for PM-DOS Studio V1 offline theoretical design engine (T03).

All tests are deterministic, offline and do not call any solver, RPC or network.
They exercise the public facade ``planarmag.studio.design_theory.calculate_all``
(and its alias ``evaluate_design``) with explicit synthetic project inputs;
the synthetic numbers are arithmetic examples, not material data.
"""

from __future__ import annotations

import copy
import json
import math
from unittest import mock
import unittest

from planarmag.analytical.conductor import copper_resistivity, via_barrel_area, via_dc_resistance
from planarmag.analytical.transformer import flux_density_square_rms, turns_ratio
from planarmag.core.constants import MU_0_H_PER_M
from planarmag.solvers.dowell.engine import dowell_foil_factor
from planarmag.studio.design_theory import calculate_all, evaluate_design


def spps_project() -> dict:
    """Typical 4-layer SPPS example (S-P-P-S) with explicit core/winding/Steinmetz."""
    return {
        "name": "SPPS-4L-example",
        "topology": "LLC",
        "input_voltage_v": 24.0,
        "output_voltage_v": 24.0,
        "output_power_w": 50.0,
        "frequency_hz": 100_000.0,
        "efficiency_target": 0.95,
        "ambient_c": 25.0,
        "max_temp_c": 100.0,
        "core": {
            "material": None,
            "ae_m2": 1.6e-4,
            "le_m": 0.08,
            "ve_m3": 1.28e-5,
            "window_area_m2": 2.0e-4,
            "bmax_t": 0.4,
            "gap_m": 5.0e-4,
            "mu_r": 2000.0,
            "steinmetz": {
                "k": 2.5,
                "alpha": 1.3,
                "beta": 2.5,
                "unit_note": "SI: Hz, T, W/m^3",
            },
        },
        "winding": {
            "layers": 4,
            "primary_turns": 2,
            "secondary_turns": 2,
            "foil_thickness_m": 1.0e-4,
            "foil_width_m": 0.02,
            "mean_turn_length_m": 0.06,
            "layer_sequence": ["S", "P", "P", "S"],
            "parallel_primary": 1,
            "parallel_secondary": 1,
        },
        "vias": {
            "count": 8,
            "finished_diameter_m": 3.0e-4,
            "plating_m": 25.0e-6,
            "length_m": 1.6e-3,
        },
    }


def by_id(result: dict, record_id: str) -> dict:
    for record in result["records"]:
        if record["id"] == record_id:
            return record
    raise AssertionError(f"record {record_id!r} not found")


REQUIRED_RECORD_KEYS = {
    "id", "group", "name", "symbol", "value", "unit", "formula", "inputs",
    "input_sources", "assumptions", "source_module", "status", "note",
}


class TestSppsReferenceExample(unittest.TestCase):
    def setUp(self) -> None:
        self.project = spps_project()
        self.result = calculate_all(copy.deepcopy(self.project))

    def test_contract_shape_and_hardware(self) -> None:
        r = self.result
        self.assertEqual(
            set(r.keys()),
            {"ok", "status", "inputs_normalized", "records", "summary", "warnings", "limitations", "hardware"},
        )
        self.assertTrue(r["ok"])
        self.assertIn(r["status"], ("VALID", "WARN", "PARTIAL"))
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertIsInstance(r["records"], list)
        self.assertTrue(r["records"])
        self.assertIsInstance(r["warnings"], list)
        self.assertIsInstance(r["limitations"], list)
        self.assertIsInstance(r["summary"], dict)
        self.assertIn("NOT_RELEASED", r["limitations"][0])
        # alias is the same public API
        self.assertIs(evaluate_design, calculate_all)
        wrapped = calculate_all({"project": copy.deepcopy(self.project)})
        self.assertTrue(wrapped["ok"])
        self.assertEqual(by_id(wrapped, "magnetic.b_pk")["value"], by_id(r, "magnetic.b_pk")["value"])

    def test_power_current_ratio_and_volt_seconds(self) -> None:
        r = self.result
        eta = 0.95
        pout = 50.0
        vin = 24.0
        vout = 24.0
        iout = pout / vout
        pin = pout / eta
        iin = pin / vin
        self.assertAlmostEqual(by_id(r, "power.output")["value"], pout)
        self.assertAlmostEqual(by_id(r, "power.input")["value"], pin, places=12)
        self.assertAlmostEqual(by_id(r, "current.output")["value"], iout, places=12)
        self.assertAlmostEqual(by_id(r, "current.input")["value"], iin, places=12)
        self.assertAlmostEqual(by_id(r, "power.loss_budget")["value"], pin - pout, places=12)
        self.assertAlmostEqual(by_id(r, "magnetic.turns_ratio")["value"], turns_ratio(2, 2))
        self.assertAlmostEqual(by_id(r, "magnetic.volts_per_turn")["value"], vin / 2.0)
        self.assertAlmostEqual(by_id(r, "magnetic.volt_seconds_per_turn")["value"], vin / (2.0 * 100_000.0 * 2.0))
        self.assertAlmostEqual(r["summary"]["Vout"], vout)
        self.assertAlmostEqual(r["summary"]["Iout"], iout)
        self.assertAlmostEqual(r["summary"]["Pin"], pin)
        self.assertAlmostEqual(r["summary"]["Iin"], iin)
        self.assertAlmostEqual(r["summary"]["turns_ratio"], 1.0)

    def test_flux_density_inductance_and_core_geometry(self) -> None:
        r = self.result
        ae = 1.6e-4
        n_p = 2
        f = 100_000.0
        b_expected = 24.0 / (4.0 * f * n_p * ae)
        self.assertAlmostEqual(b_expected, 0.1875, places=12)
        self.assertAlmostEqual(by_id(r, "magnetic.b_pk")["value"], b_expected, places=12)
        self.assertAlmostEqual(by_id(r, "magnetic.delta_b")["value"], 2.0 * b_expected, places=12)
        self.assertAlmostEqual(r["summary"]["Bmax"], b_expected, places=12)
        self.assertAlmostEqual(r["summary"]["Bpk"], b_expected, places=12)

        # Lm = N^2 / (le/(mu0*mur*Ae) + gap/(mu0*Ae))
        mu0 = MU_0_H_PER_M
        lm_expected = n_p ** 2 / (0.08 / (mu0 * 2000.0 * ae) + 5.0e-4 / (mu0 * ae))
        self.assertAlmostEqual(by_id(r, "magnetic.lm")["value"], lm_expected, delta=lm_expected * 1e-9)
        self.assertAlmostEqual(r["summary"]["Lm"], lm_expected, delta=lm_expected * 1e-9)
        im_expected = 24.0 / (4.0 * f * lm_expected)
        self.assertAlmostEqual(by_id(r, "magnetic.im_pk")["value"], im_expected, delta=im_expected * 1e-9)
        self.assertAlmostEqual(r["summary"]["Im_pk"], im_expected, delta=im_expected * 1e-9)

        # geometry
        self.assertAlmostEqual(by_id(r, "magnetic.core_ae")["value"], ae)
        self.assertAlmostEqual(by_id(r, "magnetic.core_window_area")["value"], 2.0e-4)
        self.assertAlmostEqual(by_id(r, "magnetic.area_product")["value"], ae * 2.0e-4, places=18)
        self.assertAlmostEqual(by_id(r, "magnetic.core_volume")["value"], 1.28e-5)
        # provided gap is echoed; target-Lm gap is UNVERIFIED without target_lm_h
        self.assertAlmostEqual(by_id(r, "magnetic.gap_input")["value"], 5.0e-4)
        self.assertEqual(by_id(r, "magnetic.gap_required")["status"], "UNVERIFIED")
        self.assertIsNone(by_id(r, "magnetic.gap_required")["value"])
        # peak flux check valid (B_pk / bmax = 0.46875)
        chk = by_id(r, "magnetic.b_peak_check")
        self.assertEqual(chk["status"], "VALID")
        self.assertAlmostEqual(chk["value"], b_expected / 0.4)

    def test_gap_from_target_lm_and_saturation_check(self) -> None:
        p = copy.deepcopy(self.project)
        p["core"]["target_lm_h"] = 20.0e-6  # slightly below ungapped Lm (~20.1 uH)
        r = calculate_all(p)
        gap = by_id(r, "magnetic.gap_required")
        self.assertEqual(gap["status"], "VALID")
        expected = MU_0_H_PER_M * 1.6e-4 * 4 / 20.0e-6 - 0.08 / 2000.0
        self.assertAlmostEqual(gap["value"], expected, delta=abs(expected) * 1e-9)
        self.assertAlmostEqual(r["summary"]["gap_m"], expected, delta=abs(expected) * 1e-9)
        # gap-dominant approximation when le/mu_r missing -> WARN
        p2 = copy.deepcopy(p)
        p2["core"].pop("le_m")
        p2["core"].pop("mu_r")
        p2["core"].pop("gap_m")
        r2 = calculate_all(p2)
        gap2 = by_id(r2, "magnetic.gap_required")
        self.assertEqual(gap2["status"], "WARN")
        self.assertAlmostEqual(gap2["value"], MU_0_H_PER_M * 1.6e-4 * 4 / 20.0e-6)
        # impossible target (negative gap) -> UNVERIFIED, no negative value
        p3 = copy.deepcopy(self.project)
        p3["core"]["target_lm_h"] = 1.0
        r3 = calculate_all(p3)
        gap3 = by_id(r3, "magnetic.gap_required")
        self.assertEqual(gap3["status"], "UNVERIFIED")
        self.assertIsNone(gap3["value"])
        self.assertIn("负气隙", gap3["note"])
        # B_peak above bmax_t -> WARN and warning text
        p4 = copy.deepcopy(self.project)
        p4["core"]["bmax_t"] = 0.15
        r4 = calculate_all(p4)
        chk = by_id(r4, "magnetic.b_peak_check")
        self.assertEqual(chk["status"], "WARN")
        self.assertGreater(chk["value"], 1.0)
        self.assertTrue(any("bmax_t" in w or "饱和" in w for w in r4["warnings"] if "b_peak_check" in w))

    def test_skin_depth_resistivity_and_copper(self) -> None:
        r = self.result
        f = 100_000.0
        rho20 = copper_resistivity(20.0)
        rho100 = copper_resistivity(100.0)
        sd20_exp = math.sqrt(rho20 / (math.pi * f * MU_0_H_PER_M))
        sd100_exp = math.sqrt(rho100 / (math.pi * f * MU_0_H_PER_M))
        self.assertAlmostEqual(by_id(r, "conductor.resistivity")["value"], rho100, places=15)
        self.assertAlmostEqual(by_id(r, "conductor.skin_depth_20c")["value"], sd20_exp, places=12)
        self.assertAlmostEqual(by_id(r, "conductor.skin_depth_100c")["value"], sd100_exp, places=12)
        # max_temp_c=100 is used as copper operating temperature when no winding temp is given
        self.assertAlmostEqual(by_id(r, "conductor.skin_depth_operating")["value"], sd100_exp, places=12)
        self.assertAlmostEqual(r["summary"]["skin_depth_m"], sd100_exp, places=12)

        # foil DC resistance: rho * l_turn * N / (w * t * parallel)
        rdc_expected = rho100 * 0.06 * 2 / (0.02 * 1e-4 * 1)
        self.assertAlmostEqual(by_id(r, "conductor.foil_r_dc_primary")["value"], rdc_expected, delta=rdc_expected * 1e-9)
        self.assertAlmostEqual(by_id(r, "conductor.foil_r_dc_secondary")["value"], rdc_expected, delta=rdc_expected * 1e-9)
        self.assertAlmostEqual(r["summary"]["Rdc_primary"], rdc_expected, delta=rdc_expected * 1e-9)
        self.assertAlmostEqual(r["summary"]["Rdc"], 2 * rdc_expected, delta=rdc_expected * 1e-9)
        self.assertAlmostEqual(by_id(r, "conductor.foil_r_dc_per_m")["value"], rho100 / (0.02 * 1e-4), places=12)

        # current density (RMS approximated from DC currents -> WARN)
        jp = by_id(r, "conductor.foil_current_density_primary")
        js = by_id(r, "conductor.foil_current_density_secondary")
        self.assertEqual(jp["status"], "WARN")
        self.assertAlmostEqual(jp["value"], (50.0 / 0.95 / 24.0) / (0.02 * 1e-4))
        self.assertAlmostEqual(js["value"], (50.0 / 24.0) / (0.02 * 1e-4))
        self.assertAlmostEqual(r["summary"]["Jcu"], max(jp["value"], js["value"]))
        # DC copper loss
        iin = 50.0 / 0.95 / 24.0
        iout = 50.0 / 24.0
        pdc_expected = iin ** 2 * rdc_expected + iout ** 2 * rdc_expected
        self.assertAlmostEqual(by_id(r, "conductor.p_cu_dc")["value"], pdc_expected, delta=pdc_expected * 1e-9)

    def test_dowell_layer_sequence_spss(self) -> None:
        r = self.result
        fr = by_id(r, "conductor.dowell_f_r")
        self.assertEqual(fr["status"], "VALID")
        self.assertEqual(fr.get("method"), "layer_sequence")
        self.assertEqual(fr.get("layer_count"), 4)
        self.assertEqual(len(fr.get("layers", [])), 4)
        self.assertEqual(fr.get("layer_sequence"), ["S", "P", "P", "S"])
        self.assertGreaterEqual(fr["value"], 1.0)
        self.assertIn("planarmag.solvers.dowell.engine.foil_layer_sequence_loss", fr["source_module"])
        # SPPS interleaving must be much better than a 2+2 block at high frequency
        p_hi = copy.deepcopy(self.project)
        p_hi["frequency_hz"] = 1.0e6
        r_hi = calculate_all(p_hi)
        fr_spps = by_id(r_hi, "conductor.dowell_f_r")["value"]
        p_block = copy.deepcopy(p_hi)
        p_block["winding"].pop("layer_sequence")
        r_block = calculate_all(p_block)
        fr_block = by_id(r_block, "conductor.dowell_f_r")["value"]
        self.assertLess(fr_spps, fr_block)
        # layer-model AC copper loss = per-metre layer loss * mean turn length
        p_ac = by_id(r, "conductor.dowell_p_ac")
        self.assertIn(p_ac["status"], ("VALID", "WARN"))
        self.assertAlmostEqual(
            p_ac["value"], fr["p_ac_w_per_m"] * 0.06, delta=p_ac["value"] * 1e-9
        )
        self.assertAlmostEqual(r["summary"]["Rac_ratio"], fr["value"])
        self.assertAlmostEqual(r["summary"]["Pcu"], p_ac["value"])

    def test_core_loss_explicit_steinmetz(self) -> None:
        r = self.result
        dens = by_id(r, "core_loss.density")
        tot = by_id(r, "core_loss.total")
        b = 24.0 / (4.0 * 100_000.0 * 2 * 1.6e-4)
        pv_expected = 2.5 * (100_000.0 ** 1.3) * (b ** 2.5)
        pcore_expected = pv_expected * 1.28e-5
        self.assertEqual(dens["status"], "VALID")
        self.assertEqual(tot["status"], "VALID")
        self.assertAlmostEqual(dens["value"], pv_expected, delta=pv_expected * 1e-9)
        self.assertAlmostEqual(tot["value"], pcore_expected, delta=pcore_expected * 1e-9)
        self.assertAlmostEqual(r["summary"]["Pcore"], pcore_expected, delta=pcore_expected * 1e-9)
        self.assertIn("planarmag.analytical.core_loss.volumetric_loss_steinmetz", dens["source_module"])
        self.assertIn("planarmag.analytical.core_loss.core_loss_w", tot["source_module"])
        self.assertTrue(any("Steinmetz" in a for a in dens["assumptions"]))
        # non-SI unit_note is refused instead of silently mis-scaling k
        p = copy.deepcopy(self.project)
        p["core"]["steinmetz"]["unit_note"] = "kHz, mT, kW/m^3"
        r2 = calculate_all(p)
        self.assertEqual(by_id(r2, "core_loss.density")["status"], "UNVERIFIED")
        self.assertIsNone(by_id(r2, "core_loss.density")["value"])
        # volumetric loss still computable without Ve, but total UNVERIFIED
        p3 = copy.deepcopy(self.project)
        p3["core"].pop("ve_m3")
        p3["core"].pop("le_m")
        r3 = calculate_all(p3)
        self.assertEqual(by_id(r3, "core_loss.density")["status"], "VALID")
        self.assertEqual(by_id(r3, "core_loss.total")["status"], "UNVERIFIED")
        self.assertIsNone(r3["summary"]["Pcore"])

    def test_vias_and_efficiency_estimate(self) -> None:
        r = self.result
        rho = copper_resistivity(100.0)
        d, pl, length, n = 3.0e-4, 25.0e-6, 1.6e-3, 8
        area = via_barrel_area(d, pl)
        r_single = via_dc_resistance(d, pl, length, rho)
        self.assertAlmostEqual(by_id(r, "conductor.via_barrel_area")["value"], area, delta=area * 1e-12)
        self.assertAlmostEqual(by_id(r, "conductor.via_r_dc_single")["value"], r_single, delta=r_single * 1e-12)
        self.assertAlmostEqual(by_id(r, "conductor.via_r_dc_parallel")["value"], r_single / n, delta=r_single / n * 1e-12)
        iout = 50.0 / 24.0
        self.assertAlmostEqual(
            by_id(r, "conductor.via_current_density")["value"], (iout / n) / area, delta=(iout / n) / area * 1e-9
        )
        self.assertAlmostEqual(by_id(r, "conductor.via_loss")["value"], iout ** 2 * r_single / n, delta=1e-12)
        self.assertEqual(r["summary"]["r_via_parallel_ohm"], by_id(r, "conductor.via_r_dc_parallel")["value"])

        # efficiency estimate from Pcu + Pcore + Pvia
        pcu = by_id(r, "conductor.dowell_p_ac")["value"]
        pcore = by_id(r, "core_loss.total")["value"]
        pvia = by_id(r, "conductor.via_loss")["value"]
        eta_expected = 50.0 / (50.0 + pcu + pcore + pvia)
        self.assertAlmostEqual(r["summary"]["efficiency_estimate"], eta_expected, places=12)
        self.assertAlmostEqual(r["summary"]["total_loss_w"], pcu + pcore + pvia, places=12)
        self.assertEqual(by_id(r, "power.efficiency_estimate")["status"], "WARN")

    def test_parasitics_and_thermal_unverified_without_inputs(self) -> None:
        r = self.result
        for rid in (
            "parasitic.leakage_inductance",
            "parasitic.parasitic_capacitance",
            "thermal.temperature_rise",
            "thermal.hotspot_temperature",
        ):
            rec = by_id(r, rid)
            self.assertEqual(rec["status"], "UNVERIFIED")
            self.assertIsNone(rec["value"])
            self.assertTrue(rec["note"])
        self.assertIsNone(r["summary"]["leakage_inductance_h"])
        self.assertIn("leakage_inductance_h", r["summary"]["reasons"])
        self.assertIsNone(r["summary"]["parasitic_capacitance_f"])
        self.assertIn("parasitic_capacitance_f", r["summary"]["reasons"])
        self.assertIsNone(r["summary"]["temperature_rise_k"])
        self.assertEqual(r["status"], "PARTIAL")

    def test_thermal_explicit_single_node(self) -> None:
        p = copy.deepcopy(self.project)
        p["thermal"] = {"rth_k_per_w": 4.0, "power_w": 10.0}
        p["max_temp_c"] = 100.0
        r = calculate_all(p)
        dt = by_id(r, "thermal.temperature_rise")
        hot = by_id(r, "thermal.hotspot_temperature")
        self.assertEqual(dt["status"], "VALID")
        self.assertAlmostEqual(dt["value"], 40.0)
        self.assertAlmostEqual(hot["value"], 65.0)
        self.assertEqual(hot["status"], "VALID")
        self.assertIn("planarmag.analytical.thermal.temperature_rise_k", dt["source_module"])
        # exceed max_temp_c -> WARN with explicit note
        p2 = copy.deepcopy(p)
        p2["max_temp_c"] = 60.0
        r2 = calculate_all(p2)
        hot2 = by_id(r2, "thermal.hotspot_temperature")
        self.assertEqual(hot2["status"], "WARN")
        self.assertIn("超过", hot2["note"])
        # thermal resistance from top-level alias + computed total loss (WARN)
        p3 = copy.deepcopy(self.project)
        p3["rth_ja_k_per_w"] = 5.0
        r3 = calculate_all(p3)
        dt3 = by_id(r3, "thermal.temperature_rise")
        self.assertEqual(dt3["status"], "WARN")
        pcu = by_id(r3, "conductor.dowell_p_ac")["value"]
        pcore = by_id(r3, "core_loss.total")["value"]
        pvia = by_id(r3, "conductor.via_loss")["value"]
        self.assertAlmostEqual(dt3["value"], 5.0 * (pcu + pcore + pvia), places=9)
        self.assertAlmostEqual(by_id(r3, "thermal.hotspot_temperature")["value"], 25.0 + dt3["value"], places=9)


class TestScalingAndTrends(unittest.TestCase):
    def test_power_current_scaling_and_efficiency(self) -> None:
        base = spps_project()
        r1 = calculate_all(copy.deepcopy(base))
        p2 = copy.deepcopy(base)
        p2["output_power_w"] = 100.0
        r2 = calculate_all(p2)
        self.assertAlmostEqual(by_id(r2, "current.output")["value"], 2.0 * by_id(r1, "current.output")["value"])
        self.assertAlmostEqual(by_id(r2, "current.input")["value"], 2.0 * by_id(r1, "current.input")["value"])
        self.assertAlmostEqual(by_id(r2, "power.input")["value"], 2.0 * by_id(r1, "power.input")["value"])
        self.assertEqual(by_id(r2, "magnetic.turns_ratio")["value"], by_id(r1, "magnetic.turns_ratio")["value"])

        # efficiency scaling: lower eta -> higher Pin and Iin
        p3 = copy.deepcopy(base)
        p3["efficiency_target"] = 0.90
        r3 = calculate_all(p3)
        self.assertAlmostEqual(by_id(r3, "power.input")["value"], 50.0 / 0.90)
        self.assertGreater(by_id(r3, "power.input")["value"], by_id(r1, "power.input")["value"])
        self.assertGreater(by_id(r3, "current.input")["value"], by_id(r1, "current.input")["value"])
        # percent form is accepted with warning
        p4 = copy.deepcopy(base)
        p4["efficiency_target"] = 90.0
        r4 = calculate_all(p4)
        self.assertAlmostEqual(r4["inputs_normalized"]["efficiency_target"], 0.90)
        self.assertAlmostEqual(by_id(r4, "power.input")["value"], 50.0 / 0.90)
        self.assertTrue(any("百分数" in w for w in r4["warnings"]))
        # missing efficiency -> Pin/Iin UNVERIFIED with reasons, no invented default
        p5 = copy.deepcopy(base)
        p5.pop("efficiency_target")
        r5 = calculate_all(p5)
        self.assertTrue(r5["ok"])
        self.assertEqual(by_id(r5, "power.input")["status"], "UNVERIFIED")
        self.assertIsNone(r5["summary"]["Pin"])
        self.assertIn("efficiency_target", r5["summary"]["reasons"]["Pin"])
        self.assertEqual(by_id(r5, "current.input")["status"], "UNVERIFIED")

    def test_turns_ratio_and_alias_keys(self) -> None:
        p = spps_project()
        # aliases + non-SPPS turns ratio (fallback classical Dowell with WARN)
        alt = {
            "name": "alias-check",
            "topology": "generic",
            "vin_v": 400.0,
            "vout_v": 50.0,
            "pout_w": 500.0,
            "f_hz": 150_000.0,
            "eta": 0.96,
            "ambient_temp_c": 30.0,
            "max_temperature_c": 110.0,
            "core": {"ae_mm2": 200.0, "le_mm": 70.0, "window_area_mm2": 150.0, "gap_mm": 0.2, "mu_r": 1800.0},
            "winding": {
                "layers": 6,
                "primary_turns": 16,
                "secondary_turns": 2,
                "foil_thickness_mm": 0.1,
                "foil_width_mm": 15.0,
                "mean_turn_length_mm": 55.0,
            },
            "vias": {"n_vias": 12, "finished_diameter_mm": 0.3, "plating_um": 25.0, "length_mm": 1.6},
            "rth_k_per_w": 3.0,
            "thermal_power_w": 4.0,
        }
        r = calculate_all(alt)
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(by_id(r, "magnetic.turns_ratio")["value"], 8.0)
        self.assertAlmostEqual(by_id(r, "current.output")["value"], 10.0)
        self.assertAlmostEqual(by_id(r, "power.input")["value"], 500.0 / 0.96)
        self.assertAlmostEqual(by_id(r, "magnetic.core_ae")["value"], 200.0e-6)
        self.assertAlmostEqual(by_id(r, "magnetic.b_pk")["value"], 400.0 / (4.0 * 150_000.0 * 16 * 200.0e-6))
        fr = by_id(r, "conductor.dowell_f_r")
        self.assertEqual(fr["status"], "WARN")
        self.assertEqual(fr.get("method"), "classical_foil_factor")
        rho = copper_resistivity(110.0)
        self.assertAlmostEqual(fr["value"], dowell_foil_factor(0.1e-3, 150_000.0, 6, rho_ohm_m=rho))
        dt = by_id(r, "thermal.temperature_rise")
        self.assertEqual(dt["status"], "VALID")
        self.assertAlmostEqual(dt["value"], 12.0)
        self.assertAlmostEqual(by_id(r, "thermal.hotspot_temperature")["value"], 42.0)
        self.assertAlmostEqual(by_id(r, "conductor.via_r_dc_parallel")["value"], by_id(r, "conductor.via_r_dc_single")["value"] / 12.0)
        json.dumps(r, allow_nan=False)

    def test_flux_density_inverse_scaling_with_ae_turns_frequency(self) -> None:
        base = spps_project()
        r0 = calculate_all(copy.deepcopy(base))
        b0 = by_id(r0, "magnetic.b_pk")["value"]
        self.assertAlmostEqual(b0, flux_density_square_rms(24.0, 100_000.0, 2, 1.6e-4), places=12)

        p = copy.deepcopy(base)
        p["winding"]["primary_turns"] = 4
        p["winding"].pop("layer_sequence")  # avoid layer-count mismatch; only B tested
        rb = calculate_all(p)
        self.assertAlmostEqual(by_id(rb, "magnetic.b_pk")["value"], b0 / 2.0, places=12)

        p = copy.deepcopy(base)
        p["core"]["ae_m2"] = 3.2e-4
        ra = calculate_all(p)
        self.assertAlmostEqual(by_id(ra, "magnetic.b_pk")["value"], b0 / 2.0, places=12)

        p = copy.deepcopy(base)
        p["frequency_hz"] = 200_000.0
        rf = calculate_all(p)
        self.assertAlmostEqual(by_id(rf, "magnetic.b_pk")["value"], b0 / 2.0, places=12)

        # LLC half-bridge convention halves the primary square-wave amplitude
        p = copy.deepcopy(base)
        p["llc_bridge"] = "half"
        rhalf = calculate_all(p)
        self.assertTrue(rhalf["ok"])
        self.assertAlmostEqual(by_id(rhalf, "magnetic.b_pk")["value"], b0 / 2.0, places=12)
        # explicit primary voltage amplitude override wins
        p = copy.deepcopy(base)
        p["primary_voltage_amplitude_v"] = 12.0
        rov = calculate_all(p)
        self.assertAlmostEqual(by_id(rov, "magnetic.b_pk")["value"], b0 / 2.0, places=12)

    def test_dowell_trends_frequency_and_foil_thickness(self) -> None:
        base = spps_project()
        freqs = (50_000.0, 100_000.0, 400_000.0, 1_000_000.0)
        frs, pacs = [], []
        for f in freqs:
            p = copy.deepcopy(base)
            p["frequency_hz"] = f
            r = calculate_all(p)
            fr = by_id(r, "conductor.dowell_f_r")
            self.assertEqual(fr.get("method"), "layer_sequence")
            frs.append(fr["value"])
            pacs.append(by_id(r, "conductor.dowell_p_ac")["value"])
        self.assertTrue(all(b > a for a, b in zip(frs, frs[1:])), f"F_R not increasing with f: {frs}")
        self.assertTrue(all(b > a for a, b in zip(pacs, pacs[1:])), f"P_cu,ac not increasing with f: {pacs}")

        thicknesses = (3.5e-5, 7.0e-5, 1.4e-4, 2.8e-4)
        fr_t = []
        for t in thicknesses:
            p = copy.deepcopy(base)
            p["winding"]["foil_thickness_m"] = t
            r = calculate_all(p)
            fr_t.append(by_id(r, "conductor.dowell_f_r")["value"])
        self.assertTrue(all(b > a for a, b in zip(fr_t, fr_t[1:])), f"F_R not increasing with foil thickness: {fr_t}")

        # Classical fallback F_R also increases with frequency and thickness
        p0 = copy.deepcopy(base)
        p0["winding"].pop("layer_sequence")
        r0 = calculate_all(p0)
        rec0 = by_id(r0, "conductor.dowell_f_r")
        self.assertEqual(rec0["status"], "WARN")
        self.assertEqual(rec0.get("method"), "classical_foil_factor")
        self.assertEqual(rec0.get("m_layers"), 4)
        p1 = copy.deepcopy(p0)
        p1["frequency_hz"] = 400_000.0
        self.assertGreater(by_id(calculate_all(p1), "conductor.dowell_f_r")["value"], rec0["value"])
        p2 = copy.deepcopy(p0)
        p2["winding"]["foil_thickness_m"] = 2.0e-4
        self.assertGreater(by_id(calculate_all(p2), "conductor.dowell_f_r")["value"], rec0["value"])

    def test_six_eight_sixteen_layer_sequences_use_layer_solver(self) -> None:
        base = spps_project()
        cases = (
            (6, 3, "S-P-S-P-S-P"),
            (8, 4, ["S", "P", "P", "S", "S", "P", "P", "S"]),
            (16, 8, "SPPSSPPS" + "SPPSSPPS"),
            (6, 3, "次-初-次-初-次-初"),
        )
        for layers, turns, seq in cases:
            p = copy.deepcopy(base)
            p["winding"].update(
                {"layers": layers, "primary_turns": turns, "secondary_turns": turns, "layer_sequence": seq}
            )
            r = calculate_all(p)
            self.assertTrue(r["ok"], msg=f"layers={layers} errors={[x['note'] for x in r['records']]}")
            rec = by_id(r, "conductor.dowell_f_r")
            self.assertEqual(rec["status"], "VALID")
            self.assertEqual(rec.get("method"), "layer_sequence")
            self.assertEqual(rec.get("layer_count"), layers)
            self.assertEqual(len(rec.get("layers", [])), layers)
        # mismatched sequence (turns*parallel != layer count) -> classical fallback with WARN
        p = copy.deepcopy(base)
        p["winding"]["primary_turns"] = 4
        r = calculate_all(p)
        rec = by_id(r, "conductor.dowell_f_r")
        self.assertEqual(rec["status"], "WARN")
        self.assertEqual(rec.get("method"), "classical_foil_factor")
        self.assertIn("层序列", rec["note"])

    def test_parallel_vias_and_current_override(self) -> None:
        base = spps_project()
        results = {}
        for n in (1, 4, 8, 16):
            p = copy.deepcopy(base)
            p["vias"]["count"] = n
            results[n] = calculate_all(p)
        single = by_id(results[8], "conductor.via_r_dc_single")["value"]
        for n, r in results.items():
            self.assertAlmostEqual(by_id(r, "conductor.via_r_dc_single")["value"], single, delta=single * 1e-12)
            self.assertAlmostEqual(by_id(r, "conductor.via_r_dc_parallel")["value"], single / n, delta=single / n * 1e-12)
        self.assertAlmostEqual(
            by_id(results[8], "conductor.via_r_dc_parallel")["value"],
            2.0 * by_id(results[16], "conductor.via_r_dc_parallel")["value"],
            delta=1e-12,
        )
        j8 = by_id(results[8], "conductor.via_current_density")["value"]
        j16 = by_id(results[16], "conductor.via_current_density")["value"]
        self.assertAlmostEqual(j8, 2.0 * j16, delta=j8 * 1e-12)
        # explicit via current overrides default I_out and removes approximation WARN
        p = copy.deepcopy(base)
        p["vias"]["current_a"] = 10.0
        r = calculate_all(p)
        jrec = by_id(r, "conductor.via_current_density")
        loss = by_id(r, "conductor.via_loss")
        self.assertEqual(jrec["status"], "VALID")
        self.assertEqual(loss["status"], "VALID")
        self.assertAlmostEqual(jrec["value"], (10.0 / 8) / via_barrel_area(3.0e-4, 25.0e-6))
        self.assertAlmostEqual(loss["value"], 10.0 ** 2 * single / 8, delta=1e-12)
        # explicit conductivity is used directly (rho = 1/sigma, no temperature correction)
        p2 = copy.deepcopy(base)
        p2["vias"]["sigma_s_m"] = 58.0e6
        r2 = calculate_all(p2)
        expected_single = via_dc_resistance(3.0e-4, 25.0e-6, 1.6e-3, 1.0 / 58.0e6)
        self.assertAlmostEqual(by_id(r2, "conductor.via_r_dc_single")["value"], expected_single, delta=expected_single * 1e-12)


class TestMissingInputsAndMaterialLookup(unittest.TestCase):
    def test_minimal_project_marks_missing_geometry_unverified(self) -> None:
        minimal = {
            "input_voltage_v": 400.0,
            "output_voltage_v": 12.0,
            "output_power_w": 120.0,
            "frequency_hz": 100_000.0,
        }
        r = calculate_all(minimal)
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "PARTIAL")
        expected_unverified = [
            "power.input", "current.input", "magnetic.turns_ratio", "magnetic.b_pk", "magnetic.core_ae",
            "magnetic.core_window_area", "magnetic.area_product", "magnetic.lm", "magnetic.im_pk",
            "magnetic.gap_required", "magnetic.b_peak_check", "conductor.foil_current_density_primary",
            "conductor.foil_r_dc_primary", "conductor.dowell_f_r", "conductor.dowell_p_ac",
            "conductor.via_r_dc_single", "conductor.via_r_dc_parallel", "conductor.via_current_density",
            "core_loss.density", "core_loss.total", "parasitic.leakage_inductance",
            "parasitic.parasitic_capacitance", "thermal.temperature_rise", "thermal.hotspot_temperature",
            "power.efficiency_estimate",
        ]
        for rid in expected_unverified:
            rec = by_id(r, rid)
            self.assertEqual(rec["status"], "UNVERIFIED", msg=rid)
            self.assertIsNone(rec["value"], msg=rid)
            self.assertTrue(rec["note"], msg=rid)
        # outputs computable from the required inputs are still valid
        self.assertAlmostEqual(by_id(r, "current.output")["value"], 10.0)
        self.assertEqual(by_id(r, "conductor.skin_depth_20c")["status"], "VALID")
        self.assertEqual(by_id(r, "conductor.skin_depth_100c")["status"], "VALID")
        # summary null + reasons
        for key in ("Pin", "Iin", "Bmax", "Lm", "Jcu", "Rdc", "Rac_ratio", "Pcu", "Pcore",
                    "efficiency_estimate", "leakage_inductance_h", "parasitic_capacitance_f"):
            self.assertIsNone(r["summary"][key], msg=key)
            self.assertIn(key, r["summary"]["reasons"])
            self.assertTrue(r["summary"]["reasons"][key])
        json.dumps(r, allow_nan=False)

    def test_missing_material_and_unknown_material_unverified(self) -> None:
        base = spps_project()
        p = copy.deepcopy(base)
        p["core"].pop("steinmetz")
        p["core"].pop("material", None)
        r = calculate_all(p)
        dens = by_id(r, "core_loss.density")
        self.assertEqual(dens["status"], "UNVERIFIED")
        self.assertIsNone(dens["value"])
        self.assertIn("material", dens["note"])
        self.assertIsNone(r["summary"]["Pcore"])
        self.assertIn("Pcore", r["summary"]["reasons"])

        # material present but no explicit temperature -> UNVERIFIED (only ambient is not enough)
        p2 = copy.deepcopy(p)
        p2["core"]["material"] = "PC95"
        p2.pop("max_temp_c")
        r2 = calculate_all(p2)
        dens2 = by_id(r2, "core_loss.density")
        self.assertEqual(dens2["status"], "UNVERIFIED")
        self.assertIn("温度", dens2["note"])

        # unknown material -> UNVERIFIED, not fabricated
        p3 = copy.deepcopy(p)
        p3["core"]["material"] = "UNOBTAINIUM-X"
        p3["core"]["temp_c"] = 100.0
        r3 = calculate_all(p3)
        dens3 = by_id(r3, "core_loss.density")
        self.assertEqual(dens3["status"], "UNVERIFIED")
        self.assertIn("UNOBTAINIUM-X", dens3["note"])

    def test_material_dataset_lookup_pc95_read_only(self) -> None:
        base = spps_project()
        p = copy.deepcopy(base)
        p["core"].pop("steinmetz")
        p["core"]["material"] = "PC95"
        p["core"]["temp_c"] = 100.0
        r = calculate_all(p)
        self.assertTrue(r["ok"])
        dens = by_id(r, "core_loss.density")
        tot = by_id(r, "core_loss.total")
        self.assertEqual(dens["status"], "WARN")
        self.assertEqual(tot["status"], "WARN")
        self.assertGreater(dens["value"], 0.0)
        self.assertEqual(dens.get("record_id"), "tdk_pc95_100c")
        self.assertEqual(dens.get("method"), "material_dataset_lookup")
        self.assertEqual(tot["value"], dens["value"] * 1.28e-5)
        self.assertAlmostEqual(r["summary"]["Pcore"], tot["value"])
        self.assertIn("planarmag.analytical.core_materials.steinmetz_loss_density", dens["source_module"])
        self.assertTrue(any("core_materials" in w for w in r["warnings"]))
        # out-of-declared-range condition (B_pk=0.375 T > 0.2 T for PC95) is refused
        p2 = copy.deepcopy(p)
        p2["core"]["temp_c"] = 100.0
        p2["core"]["ae_m2"] = 0.8e-4  # doubles B_pk to 0.375 T
        r2 = calculate_all(p2)
        self.assertEqual(by_id(r2, "core_loss.density")["status"], "UNVERIFIED")

    def test_missing_vias_core_turns_and_field_unverified(self) -> None:
        base = spps_project()
        p = copy.deepcopy(base)
        p.pop("vias")
        p["core"].pop("ae_m2")
        p["winding"].pop("layer_sequence")
        p["winding"].pop("primary_turns")
        r = calculate_all(p)
        self.assertTrue(r["ok"])
        for rid in (
            "magnetic.core_ae", "magnetic.b_pk", "magnetic.turns_ratio",
            "conductor.via_barrel_area", "conductor.via_r_dc_single", "conductor.via_r_dc_parallel",
            "conductor.via_current_density", "conductor.dowell_p_ac", "core_loss.density",
        ):
            self.assertEqual(by_id(r, rid)["status"], "UNVERIFIED", msg=rid)
            self.assertIsNone(by_id(r, rid)["value"], msg=rid)
        # classical block factor still computable from layers/foil thickness/frequency, but WARN
        self.assertEqual(by_id(r, "conductor.dowell_f_r")["status"], "WARN")
        self.assertEqual(by_id(r, "conductor.dowell_f_r").get("method"), "classical_foil_factor")
        # plus/minus: electrical outputs remain
        self.assertAlmostEqual(by_id(r, "current.output")["value"], 50.0 / 24.0)
        json.dumps(r, allow_nan=False)

    def test_invalid_inputs_rejected_without_nan(self) -> None:
        base = spps_project()
        cases: list[tuple[str, dict]] = []

        p = copy.deepcopy(base); p.pop("input_voltage_v"); cases.append(("missing_vin", p))
        p = copy.deepcopy(base); p["input_voltage_v"] = -1.0; cases.append(("negative_vin", p))
        p = copy.deepcopy(base); p["output_voltage_v"] = 0.0; cases.append(("zero_vout", p))
        p = copy.deepcopy(base); p["output_power_w"] = -5.0; cases.append(("negative_pout", p))
        p = copy.deepcopy(base); p["frequency_hz"] = 0.0; cases.append(("zero_freq", p))
        p = copy.deepcopy(base); p["frequency_hz"] = float("nan"); cases.append(("nan_freq", p))
        p = copy.deepcopy(base); p["input_voltage_v"] = float("inf"); cases.append(("inf_vin", p))
        p = copy.deepcopy(base); p["input_voltage_v"] = "400"; cases.append(("string_vin", p))
        p = copy.deepcopy(base); p["efficiency_target"] = 0.0; cases.append(("zero_eta", p))
        p = copy.deepcopy(base); p["efficiency_target"] = 150.0; cases.append(("eta_too_large", p))
        p = copy.deepcopy(base); p["topology"] = "flyback"; cases.append(("unknown_topology", p))
        p = copy.deepcopy(base); p["winding"]["layers"] = 0; cases.append(("layers_zero", p))
        p = copy.deepcopy(base); p["winding"]["layers"] = 33; cases.append(("layers_33", p))
        p = copy.deepcopy(base); p["winding"]["layers"] = 4.5; cases.append(("layers_float", p))
        p = copy.deepcopy(base); p["winding"]["layers"] = True; cases.append(("layers_bool", p))
        p = copy.deepcopy(base); p["winding"]["foil_thickness_m"] = 0.0; cases.append(("foil_zero", p))
        p = copy.deepcopy(base); p["winding"]["foil_width_m"] = -0.02; cases.append(("foil_neg", p))
        p = copy.deepcopy(base); p["winding"]["primary_turns"] = 0; cases.append(("turns_zero", p))
        p = copy.deepcopy(base); p["winding"]["parallel_primary"] = 0; cases.append(("parallel_zero", p))
        p = copy.deepcopy(base); p["winding"]["fill_factor"] = 1.5; cases.append(("fill_gt_1", p))
        p = copy.deepcopy(base); p["winding"]["sigma_s_m"] = -1.0; cases.append(("sigma_neg", p))
        p = copy.deepcopy(base); p["winding"]["layer_sequence"] = ["S", "P", "S"]; cases.append(("seq_len", p))
        p = copy.deepcopy(base); p["winding"]["layer_sequence"] = ["S", "P", "X", "S"]; cases.append(("seq_bad", p))
        p = copy.deepcopy(base); p["vias"]["count"] = 0; cases.append(("via_count_zero", p))
        p = copy.deepcopy(base); p["vias"]["plating_m"] = 0.0; cases.append(("via_plating_zero", p))
        p = copy.deepcopy(base); p["core"]["ae_m2"] = -1e-4; cases.append(("ae_neg", p))
        p = copy.deepcopy(base); p["core"]["gap_m"] = -1e-4; cases.append(("gap_neg", p))
        p = copy.deepcopy(base); p["core"]["steinmetz"] = {"k": 2.5, "alpha": 1.3}; cases.append(("steinmetz_incomplete", p))
        p = copy.deepcopy(base); p["core"] = ["not", "a", "dict"]; cases.append(("core_not_dict", p))
        p = copy.deepcopy(base); p["thermal"] = {"rth_k_per_w": -1.0}; cases.append(("rth_neg", p))
        p = copy.deepcopy(base); p["ambient_c"] = 120.0; p["max_temp_c"] = 100.0; cases.append(("max_le_ambient", p))

        for name, project in cases:
            with self.subTest(case=name):
                r = calculate_all(project)
                self.assertFalse(r["ok"], msg=name)
                self.assertEqual(r["status"], "INVALID_INPUT", msg=name)
                self.assertEqual(r["hardware"], "NOT_RELEASED")
                self.assertEqual(
                    set(r.keys()),
                    {"ok", "status", "inputs_normalized", "records", "summary", "warnings", "limitations", "hardware"},
                )
                self.assertTrue(r["records"], msg=name)
                for rec in r["records"]:
                    self.assertEqual(rec["group"], "validation")
                    self.assertEqual(rec["status"], "UNVERIFIED")
                    self.assertIsNone(rec["value"])
                    self.assertTrue(rec["note"])
                self.assertIsNone(r["summary"]["Pin"])
                self.assertTrue(r["summary"]["reasons"]["Pin"])
                json.dumps(r, allow_nan=False)

        # non-dict project is rejected gracefully (no exception)
        r = calculate_all(["not", "a", "dict"])  # type: ignore[arg-type]
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "INVALID_INPUT")
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        json.dumps(r, allow_nan=False)


class TestTraceabilityAndOffline(unittest.TestCase):
    def test_every_record_has_unit_formula_source_assumptions_and_status(self) -> None:
        project = spps_project()
        project["thermal"] = {"rth_k_per_w": 4.0, "power_w": 10.0}
        r = calculate_all(project)
        self.assertTrue(r["ok"])
        self.assertTrue(r["records"])
        statuses = {"VALID", "WARN", "UNVERIFIED"}
        for rec in r["records"]:
            with self.subTest(record=rec.get("id")):
                self.assertTrue(REQUIRED_RECORD_KEYS.issubset(rec.keys()))
                self.assertIsInstance(rec["id"], str)
                self.assertTrue(rec["id"])
                self.assertIsInstance(rec["name"], str)
                self.assertTrue(rec["name"])
                self.assertIsInstance(rec["symbol"], str)
                self.assertTrue(rec["symbol"])
                self.assertIn(rec["status"], statuses)
                self.assertIsInstance(rec["unit"], str)
                self.assertTrue(rec["unit"])
                self.assertIsInstance(rec["formula"], str)
                self.assertTrue(rec["formula"])
                self.assertIsInstance(rec["source_module"], str)
                self.assertTrue(rec["source_module"])
                self.assertIsInstance(rec["assumptions"], list)
                self.assertIsInstance(rec["inputs"], list)
                self.assertTrue(rec["inputs"])
                self.assertEqual(rec["inputs"], rec["input_sources"])
                for item in rec["inputs"]:
                    self.assertIn("symbol", item)
                    self.assertIn("source", item)
                    self.assertIn("value", item)
                if rec["status"] == "UNVERIFIED":
                    self.assertIsNone(rec["value"])
                    self.assertTrue(rec["note"])
                else:
                    self.assertIsInstance(rec["value"], (int, float))
                    self.assertFalse(isinstance(rec["value"], bool))
                    self.assertTrue(math.isfinite(float(rec["value"])))
                if "display_value" in rec:
                    self.assertIn("display_unit", rec)
                    self.assertTrue(rec["display_unit"])
                if "display_value" in rec:
                    self.assertTrue(math.isfinite(float(rec["display_value"])))
        ids = [rec["id"] for rec in r["records"]]
        self.assertEqual(len(ids), len(set(ids)), "record ids must be unique")
        # expected reused source modules are visible in provenance
        sources = {rec["source_module"] for rec in r["records"]}
        for module in (
            "planarmag.analytical.transformer.flux_density_square_rms",
            "planarmag.analytical.transformer.turns_ratio",
            "planarmag.analytical.conductor.skin_depth",
            "planarmag.analytical.core_loss.core_loss_w",
            "planarmag.solvers.dowell.engine.foil_layer_sequence_loss",
            "planarmag.analytical.thermal.temperature_rise_k",
        ):
            self.assertIn(module, sources)
        # summary reasons exist for every None numeric field
        summary = r["summary"]
        for canonical, _aliases in (
            ("input_power_w", None), ("input_current_a", None), ("b_pk_t", None), ("lm_h", None),
            ("p_cu_w", None), ("p_core_w", None), ("efficiency_estimate", None),
            ("temperature_rise_k", None), ("hotspot_c", None),
        ):
            if summary.get(canonical) is None:
                self.assertIn(canonical, summary["reasons"])
        self.assertEqual(summary["hardware"], "NOT_RELEASED")
        self.assertEqual(summary["record_counts"]["total"], len(r["records"]))

    def test_result_is_json_serializable_without_nan(self) -> None:
        r = calculate_all(spps_project())
        text = json.dumps(r, allow_nan=False)
        loaded = json.loads(text)
        self.assertEqual(loaded["hardware"], "NOT_RELEASED")
        self.assertTrue(loaded["ok"])
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)
        # also with missing optional inputs / material lookup variants
        p = spps_project()
        p["core"].pop("steinmetz")
        p["core"]["material"] = "PC95"
        p["core"]["temp_c"] = 100.0
        json.dumps(calculate_all(p), allow_nan=False)

    def test_offline_no_network_or_subprocess_calls(self) -> None:
        with mock.patch("socket.socket", side_effect=AssertionError("network access attempted")), \
             mock.patch("subprocess.Popen", side_effect=AssertionError("subprocess attempted")):
            r = calculate_all(spps_project())
        self.assertTrue(r["ok"])
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertTrue(any("未调用" in x or "未调用" in x for x in r["limitations"]))
        # no solver-result claims
        for rec in r["records"]:
            src = rec["source_module"].lower()
            self.assertNotIn("femm", src)
            self.assertNotIn("maxwell", src)
            self.assertNotIn("plecs", src)


if __name__ == "__main__":
    unittest.main()
