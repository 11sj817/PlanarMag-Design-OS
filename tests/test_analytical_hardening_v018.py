"""Boundary-hardening tests for analytical loss_budget and llc (V0.1.8).

Covers the P2/P3 findings of
``docs/reviews/analytical_modules_audit_v017.md`` for these two modules:

* ``loss_budget``: extreme via/bar/foil currents, extreme ``sharing_factor``,
  extreme geometry/counts and huge integers raise ``ValueError`` instead of
  ``OverflowError``/non-finite results; ``as_dict()`` is strictly finite;
  foil ampere-turn closure uses a relative-only tolerance (no 1e-6 A/m floor);
  the default ``sharing_factor=1.0`` still emits no warning (existing API and
  artifact semantics preserved); output V*I remains the explicit unity-PF
  equivalent mode.
* ``llc``: extreme tank parameters and operating points raise ``ValueError``
  instead of ``ZeroDivisionError``/non-finite fields/0j gain; valid-domain
  numerical results are unchanged and every ``as_dict()`` field is finite.

All tests are offline, deterministic and read-only with respect to data,
artifacts and databases.  They verify software boundaries only (L0/L1
analytical), not hardware, solver accuracy or a design release.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import math
import unittest
from pathlib import Path
from typing import Any

from planarmag.analytical.llc import (
    LlcFhaResult,
    LlcTankParameters,
    llc_fha_ac_load_resistance_ohm,
    llc_fha_gain_complex,
    llc_fha_input_fundamental_peak_v,
    llc_fha_point,
    llc_fha_sweep,
    llc_fha_tank_parameters,
)
from planarmag.analytical.loss_budget import (
    CopperBarSpec,
    FoilLayerSpec,
    LossBudgetResult,
    ViaGroupSpec,
    compute_copper_bar_loss,
    compute_foil_layer_loss,
    compute_loss_budget,
    compute_via_group_loss,
)

ROOT = Path(__file__).resolve().parents[1]

SYN: dict[str, Any] = {
    "lr_h": 100e-6,
    "lm_h": 500e-6,
    "cr_f": 100e-9,
    "turns_ratio": 4.0,
    "vin_v": 400.0,
    "r_load_ohm": 12.5,
}


def make_layers(
    thickness_m: float = 70e-6,
    width_m: float = 0.01,
    length_m: float = 0.25,
    currents: tuple[float, ...] = (10.0, 10.0, -10.0, -10.0),
) -> list[FoilLayerSpec]:
    return [
        FoilLayerSpec(
            layer_id=f"L{index + 1}",
            width_m=width_m,
            thickness_m=thickness_m,
            length_m=length_m,
            current_rms_a=current,
        )
        for index, current in enumerate(currents)
    ]


def make_vias(**overrides: Any) -> list[ViaGroupSpec]:
    values: dict[str, Any] = {
        "group_id": "via_group_1",
        "n_vias": 8,
        "finished_diameter_m": 0.3e-3,
        "plating_thickness_m": 25e-6,
        "barrel_length_m": 1.6e-3,
        "total_current_rms_a": 20.0,
        "sharing_factor": 1.0,
    }
    values.update(overrides)
    return [ViaGroupSpec(**values)]


def make_bars(**overrides: Any) -> list[CopperBarSpec]:
    values: dict[str, Any] = {
        "bar_id": "bar_1",
        "n_bars": 2,
        "width_m": 0.01,
        "thickness_m": 0.5e-3,
        "length_m": 0.03,
        "current_per_bar_rms_a": 10.0,
    }
    values.update(overrides)
    return [CopperBarSpec(**values)]


def base_kwargs(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "frequency_hz": 100e3,
        "temperature_c": 100.0,
        "core_material": "PC95",
        "core_b_pk_t": 0.1,
        "core_volume_m3": 4.0e-5,
        "foil_layers": make_layers(),
        "via_groups": make_vias(),
        "copper_bars": make_bars(),
        "output_power_w": 200.0,
    }
    kwargs.update(overrides)
    return kwargs


def _iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_numbers(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_numbers(item)


class TestLossBudgetFiniteHardening(unittest.TestCase):
    def test_extreme_via_and_bar_currents_raise_value_error(self) -> None:
        # Audit P2-1: I**2 used to raise OverflowError for |I| >= ~1e154.
        for current in (1e200, 1e308, -1e200, 1e-200):
            with self.subTest(kind="via", current=current):
                group = make_vias(total_current_rms_a=current)[0]
                with self.assertRaises(ValueError):
                    compute_via_group_loss(group, 100.0)
                # Aggregator path must also reject with ValueError, not OverflowError.
                spec = make_vias(total_current_rms_a=abs(current))[0]
                with self.assertRaises(ValueError):
                    compute_loss_budget(**base_kwargs(via_groups=[spec]))
            with self.subTest(kind="bar", current=current):
                bar = make_bars(current_per_bar_rms_a=current)[0]
                with self.assertRaises(ValueError):
                    compute_copper_bar_loss(bar, 100.0)
                if current > 0:
                    with self.assertRaises(ValueError):
                        compute_loss_budget(**base_kwargs(copper_bars=[bar]))

    def test_extreme_foil_currents_and_huge_integers_raise_value_error(self) -> None:
        for current in (1e200, 1e308, 1e-200):
            with self.subTest(current=current):
                layers = make_layers(currents=(current, -current))
                with self.assertRaises(ValueError):
                    compute_foil_layer_loss(layers, 100e3, 100.0)
                with self.assertRaises(ValueError):
                    compute_loss_budget(
                        **base_kwargs(foil_layers=layers, via_groups=(), copper_bars=())
                    )
        # Python ints beyond float range must become ValueError, not OverflowError.
        huge = 10**400
        with self.assertRaises(ValueError):
            compute_foil_layer_loss(make_layers(currents=(huge, -huge)), 100e3, 100.0)
        with self.assertRaises(ValueError):
            compute_loss_budget(**base_kwargs(core_volume_m3=huge))
        with self.assertRaises(ValueError):
            compute_loss_budget(**base_kwargs(output_power_w=huge))

    def test_extreme_sharing_factor_rejected_not_nonfinite(self) -> None:
        # Audit P2-1: sharing_factor=1e308 produced an inf peak current density.
        for sharing in (1e308, 1e305):
            with self.subTest(sharing_factor=sharing):
                group = make_vias(sharing_factor=sharing)[0]
                with self.assertRaises(ValueError):
                    compute_via_group_loss(group, 100.0)
                with self.assertRaises(ValueError):
                    compute_loss_budget(**base_kwargs(via_groups=[group]))
        # Large but representable sharing stays finite and warns.
        for sharing in (1e6, 1e200):
            with self.subTest(representable_sharing_factor=sharing):
                res = compute_loss_budget(
                    **base_kwargs(via_groups=make_vias(sharing_factor=sharing))
                )
                via = res.via_groups[0]
                self.assertTrue(
                    math.isfinite(via["sharing_adjusted_peak_current_density_a_per_m2"])
                )
                self.assertGreater(via["loss_w"], 0.0)
                self.assertTrue(any("sharing_factor=" in w for w in res.warnings))
                json.dumps(res.as_dict(), allow_nan=False)

    def test_extreme_geometry_and_counts_raise_value_error(self) -> None:
        huge_count = 10**400
        for group in (
            ViaGroupSpec("v", 1, 1e-300, 1e-300, 1e-300, 10.0),
            ViaGroupSpec("v", 1, 1e308, 1e308, 1e308, 10.0),
            ViaGroupSpec("v", huge_count, 0.3e-3, 25e-6, 1.6e-3, 10.0),
        ):
            with self.subTest(via=group):
                with self.assertRaises(ValueError):
                    compute_via_group_loss(group, 100.0)
        for bar in (
            CopperBarSpec("b", 1, 1e-300, 1e-300, 1e-300, 10.0),
            CopperBarSpec("b", 1, 1e308, 1e308, 1e308, 10.0),
            CopperBarSpec("b", huge_count, 0.01, 0.5e-3, 0.03, 10.0),
        ):
            with self.subTest(bar=bar):
                with self.assertRaises(ValueError):
                    compute_copper_bar_loss(bar, 100.0)

    def test_as_dict_rejects_nonfinite_internal_numbers(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        payload = res.as_dict()
        for number in _iter_numbers(payload):
            self.assertTrue(math.isfinite(number))
        self.assertEqual(
            json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False)),
            payload,
        )
        self.assertIsInstance(res, LossBudgetResult)

        res.summary["total_loss_w"] = float("inf")
        with self.assertRaises(ValueError):
            res.as_dict()

        res2 = compute_loss_budget(**base_kwargs())
        res2.via_groups[0]["loss_w"] = float("nan")
        with self.assertRaises(ValueError):
            res2.as_dict()

        res3 = compute_loss_budget(**base_kwargs())
        res3.core["pv_w_m3"] = float("-inf")
        with self.assertRaises(ValueError):
            res3.as_dict()

    def test_normal_domain_values_and_metadata_unchanged(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        self.assertEqual(res.total_loss_w, 4.834770163019836)
        self.assertEqual(res.efficiency, 0.9763967310863676)
        self.assertEqual(res.core_loss_w, 1.4894204826177508)
        self.assertEqual(res.via_loss_w, 0.07102014531205475)
        self.assertEqual(res.copper_bar_loss_w, 0.0271923072)
        self.assertEqual(
            res.copper_foil["provenance"]["closed_window_tolerance_a_per_m"],
            1e-9
            * math.fsum(
                abs(layer.current_rms_a) / layer.width_m
                for layer in make_layers()
            ),
        )
        self.assertAlmostEqual(
            res.copper_foil["provenance"]["closed_window_tolerance_a_per_m"],
            4.000000000000001e-06,
            places=20,
        )
        # Voltage*current mode remains the explicit unity-PF equivalent path.
        vi = compute_loss_budget(
            **base_kwargs(output_power_w=None, output_voltage_v=20.0, output_current_a=10.0)
        )
        self.assertEqual(vi.summary["output_mode"], "voltage_times_current")
        self.assertEqual(vi.inputs["output"]["mode"], "voltage_times_current")
        self.assertEqual(vi.output_power_w, 200.0)
        self.assertEqual(vi.efficiency, res.efficiency)
        doc = inspect.getdoc(compute_loss_budget) or ""
        self.assertIn("unity power factor", doc)
        self.assertIn("overestimated", doc)

    def test_foil_closure_has_no_absolute_tiny_current_floor(self) -> None:
        # Audit P3-2: a single 1 m wide foil with 1 nA..1 uA used to pass.
        for current in (1e-9, 1e-6, 1e-5):
            with self.subTest(current=current):
                single = [FoilLayerSpec("L1", 1.0, 70e-6, 0.25, current)]
                with self.assertRaises(ValueError) as ctx:
                    compute_foil_layer_loss(single, 100e3, 100.0)
                self.assertIn("do not close the 1-D magnetic window", str(ctx.exception))
                with self.assertRaises(ValueError):
                    compute_loss_budget(
                        **base_kwargs(foil_layers=single, via_groups=(), copper_bars=())
                    )
        # Relative residual above 1e-9 of the scale is rejected at any magnitude.
        nearly = [
            FoilLayerSpec("L1", 1.0, 70e-6, 0.25, 1.0),
            FoilLayerSpec("L2", 1.0, 70e-6, 0.25, -1.0 + 1e-8),
        ]
        with self.assertRaises(ValueError):
            compute_foil_layer_loss(nearly, 100e3, 100.0)
        # Exactly balanced tiny pair remains valid and reports a relative-only tolerance.
        tiny_balanced = make_layers(width_m=1.0, currents=(1e-9, -1e-9))
        out = compute_foil_layer_loss(tiny_balanced, 100e3, 100.0)
        self.assertEqual(
            out["provenance"]["closed_window_tolerance_a_per_m"],
            1e-9 * math.fsum([1e-9, 1e-9]),
        )
        self.assertLess(out["provenance"]["closed_window_tolerance_a_per_m"], 1e-6)
        self.assertGreater(out["p_loss_w"], 0.0)
        for number in _iter_numbers(out):
            self.assertTrue(math.isfinite(number))

    def test_default_sharing_factor_warning_semantics_preserved(self) -> None:
        # Audit P3-2: default 1.0 is an ideal assumption documented in limitations/provenance.
        res = compute_loss_budget(**base_kwargs())
        self.assertFalse(any("sharing_factor=" in w for w in res.warnings))
        via = res.via_groups[0]
        self.assertEqual(via["sharing_factor"], 1.0)
        self.assertIn(
            "sharing_factor=1.0 is an ideal equal-sharing assumption",
            via["limitations"],
        )
        self.assertEqual(
            via["provenance"]["sharing_factor_note"],
            "sharing_factor = N * sum(I_k^2) / I_total^2 >= 1; 1.0 = ideal equal sharing",
        )
        shared = compute_via_group_loss(make_vias(sharing_factor=1.5)[0], 100.0)
        self.assertEqual(shared["loss_w"], via["loss_w"] * 1.5)
        self.assertEqual(
            shared["sharing_adjusted_peak_current_density_a_per_m2"],
            1.5 * via["average_current_density_a_per_m2"],
        )
        self.assertTrue(any("sharing_factor=1.5" in w for w in shared["warnings"]))


class TestLlcFiniteHardening(unittest.TestCase):
    def test_tank_parameters_reject_extremes_with_value_error(self) -> None:
        cases = (
            (1e-200, 1e-200, 1e-200),  # lr*cr underflow -> used ZeroDivisionError
            (1e-300, 1e-300, 1e-300),
            (1e308, 1e308, 1e-308),  # fp -> 0.0, zr -> inf
            (1e-308, 1e308, 1.0),  # k -> inf
            (1e308, 1e308, 1e308),  # lr+lm overflow
            (5e-324, 1e308, 1e308),  # k -> inf / products underflow
            (10**400, 500e-6, 100e-9),  # huge int used OverflowError in float()
        )
        for lr, lm, cr in cases:
            with self.subTest(lr=lr, lm=lm, cr=cr):
                with self.assertRaises(ValueError):
                    llc_fha_tank_parameters(lr, lm, cr)
                with self.assertRaises(ValueError):
                    llc_fha_point(
                        lr_h=lr,
                        lm_h=lm,
                        cr_f=cr,
                        turns_ratio=4.0,
                        vin_v=400.0,
                        r_load_ohm=12.5,
                        fsw_hz=50e3,
                    )

    def test_tank_parameters_normal_and_as_dict_guard(self) -> None:
        tank = llc_fha_tank_parameters(SYN["lr_h"], SYN["lm_h"], SYN["cr_f"])
        self.assertEqual(tank.fr_hz, 50329.212104487044)
        self.assertEqual(tank.k_ratio, 5.0)
        self.assertAlmostEqual(tank.zr_ohm, math.sqrt(1000.0), places=12)
        payload = tank.as_dict()
        for number in _iter_numbers(payload):
            self.assertTrue(math.isfinite(number))
        json.dumps(payload, allow_nan=False)
        bad = dataclasses.replace(tank, fr_hz=float("inf"))
        with self.assertRaises(ValueError):
            bad.as_dict()
        bad_zr = LlcTankParameters(tank.lr_h, tank.lm_h, tank.cr_f, tank.fr_hz, tank.fp_hz, tank.k_ratio, float("nan"))
        with self.assertRaises(ValueError):
            bad_zr.as_dict()

    def test_gain_complex_rejects_zero_gain_and_nonfinite_impedance(self) -> None:
        # Audit P3-1: tiny fsw used to return (-0+0j) instead of rejecting.
        for fsw in (1e-300, 1e-308):
            with self.subTest(fsw=fsw):
                with self.assertRaises(ValueError):
                    llc_fha_gain_complex(
                        SYN["lr_h"], SYN["lm_h"], SYN["cr_f"],
                        SYN["turns_ratio"], SYN["r_load_ohm"], fsw,
                    )
        # Extreme fsw / reactances / r_ac must raise ValueError, never return inf/nan.
        extreme_calls = (
            dict(fsw=1e308),
            dict(lr=1e308, lm=1e308, cr=1e-308, fsw=50e3),
            dict(lr=1e-308, lm=1e308, cr=1.0, fsw=50e3),
            dict(n=1e200, r_load=1e200, fsw=50e3),
            dict(n=1e-200, r_load=1e-200, fsw=50e3),
            dict(lr=10**400, fsw=50e3),
        )
        for kwargs in extreme_calls:
            params = {
                "lr": SYN["lr_h"],
                "lm": SYN["lm_h"],
                "cr": SYN["cr_f"],
                "n": SYN["turns_ratio"],
                "r_load": SYN["r_load_ohm"],
                "fsw": 50e3,
                **kwargs,
            }
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    llc_fha_gain_complex(
                        params["lr"], params["lm"], params["cr"],
                        params["n"], params["r_load"], params["fsw"],
                    )
        # Normal domain: at resonance H = 1 within numerical tolerance.
        fr = llc_fha_tank_parameters(SYN["lr_h"], SYN["lm_h"], SYN["cr_f"]).fr_hz
        h = llc_fha_gain_complex(
            SYN["lr_h"], SYN["lm_h"], SYN["cr_f"],
            SYN["turns_ratio"], SYN["r_load_ohm"], fr,
        )
        self.assertLessEqual(abs(h - 1.0), 1e-12)
        for component in (h.real, h.imag):
            self.assertTrue(math.isfinite(component))

    def test_point_rejects_underflow_overflow_without_zero_division(self) -> None:
        base = {**SYN, "fsw_hz": 50e3}
        cases = (
            # Used ZeroDivisionError in _complex_gain (omega*cr underflow):
            dict(lr_h=1e150, lm_h=1e150, cr_f=1e-150, turns_ratio=4.0,
                 vin_v=400.0, r_load_ohm=12.5, fsw_hz=1e-300),
            dict(cr_f=1e-300, fsw_hz=1e-300),
            dict(fsw_hz=1e-308),
            dict(fsw_hz=1e-300),
            dict(fsw_hz=1e308),
            dict(fsw_hz=10**400),
            dict(lm_h=1e308),
            dict(lr_h=1e308, lm_h=1e308, cr_f=1e-308),
            dict(turns_ratio=1e200, r_load_ohm=1e200),
            dict(lr_h=1e-200, lm_h=1e-200, cr_f=1e-200, turns_ratio=1e-200,
                 vin_v=1e-200, r_load_ohm=1e-200, fsw_hz=1e200),
            dict(vin_v=5e-324, turns_ratio=1e308, r_load_ohm=12.5, fsw_hz=50e3),
        )
        for overrides in cases:
            params = {**base, **overrides}
            with self.subTest(params=overrides):
                with self.assertRaises(ValueError):
                    llc_fha_point(**params)
        # A sweep with one extreme frequency rejects the whole call with ValueError.
        with self.assertRaises(ValueError):
            llc_fha_sweep(**SYN, fsw_hz_values=[50e3, 1e308])

    def test_ac_load_and_input_fundamental_boundaries(self) -> None:
        expected = 8.0 / (math.pi ** 2) * 4.0 ** 2 * 12.5
        self.assertEqual(llc_fha_ac_load_resistance_ohm(4.0, 12.5), expected)
        for n, r_load in ((1e200, 1e200), (1e-200, 1e-200), (10**400, 12.5), (4.0, 10**400)):
            with self.subTest(n=n, r_load=r_load):
                with self.assertRaises(ValueError):
                    llc_fha_ac_load_resistance_ohm(n, r_load)
        self.assertAlmostEqual(
            llc_fha_input_fundamental_peak_v(400.0, "full_bridge"),
            4.0 * 400.0 / math.pi,
            places=12,
        )
        with self.assertRaises(ValueError):
            llc_fha_input_fundamental_peak_v(10**400)

    def test_normal_domain_result_and_as_dict_finiteness(self) -> None:
        fr = llc_fha_tank_parameters(SYN["lr_h"], SYN["lm_h"], SYN["cr_f"]).fr_hz
        res = llc_fha_point(**SYN, fsw_hz=fr)
        self.assertIsInstance(res, LlcFhaResult)
        self.assertEqual(res.fr_hz, 50329.212104487044)
        self.assertLessEqual(abs(res.gain_magnitude - 1.0), 1e-12)
        self.assertAlmostEqual(res.output_voltage_v, 100.0, places=10)
        self.assertAlmostEqual(res.output_power_w, 800.0, places=9)
        self.assertEqual(res.operating_region, "inductive")
        self.assertEqual(res.zvs_phase_criterion_satisfied, True)
        payload = res.as_dict()
        for key, value in payload.items():
            if isinstance(value, float):
                self.assertTrue(math.isfinite(value), key)
        strict = json.dumps(payload, allow_nan=False)
        self.assertEqual(json.loads(strict), payload)
        boost = llc_fha_point(**SYN, fsw_hz=0.8 * fr)
        self.assertAlmostEqual(boost.gain_magnitude, 1.1212894297698426, places=12)
        # Manually corrupted result objects cannot emit non-finite as_dict payloads.
        bad = dataclasses.replace(res, gain_magnitude=float("inf"))
        with self.assertRaises(ValueError):
            bad.as_dict()
        bad_impedance = dataclasses.replace(res, input_impedance_imag_ohm=float("nan"))
        with self.assertRaises(ValueError):
            bad_impedance.as_dict()


if __name__ == "__main__":
    unittest.main()
