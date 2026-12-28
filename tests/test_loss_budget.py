"""Tests for the V0.1.6 traceable L0/L1 loss-budget aggregator and example artifact.

The tests are read-only: they never write the main artifact files or the v013
Steinmetz dataset.  They verify strict validation, SI-unit arithmetic,
recomputation against the existing Dowell engine / core_materials / conductor
formulas, extrapolation pass-through, and the compact example artifacts.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import math
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

from planarmag.analytical import (
    COPPER_TEMPERATURE_BOUNDS_C,
    CopperBarSpec,
    FoilLayerSpec,
    LossBudgetResult,
    ViaGroupSpec,
    compute_copper_bar_loss,
    compute_foil_layer_loss,
    compute_loss_budget,
    compute_via_group_loss,
)
from planarmag.analytical.conductor import (
    copper_resistivity,
    foil_dc_resistance,
    parallel_via_loss,
    via_barrel_area,
    via_dc_resistance,
)
from planarmag.analytical.core_materials import (
    ALLOWED_VERIFICATION_STATUSES,
    find_steinmetz_records,
    load_steinmetz_records,
    steinmetz_loss_density,
)
from planarmag.analytical.loss_budget import (
    LOSS_BUDGET_SCHEMA_VERSION,
    LOSS_BUDGET_STATUS,
    LOSS_BUDGET_TOOL_VERSION,
)
from planarmag.solvers.dowell.engine import (
    FoilLayer,
    dowell_foil_factor,
    foil_layer_sequence_loss,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"
ARTIFACT_JSON = ROOT / "artifacts" / "analytical" / "loss_budget_examples_v016.json"
ARTIFACT_MD = ROOT / "artifacts" / "analytical" / "loss_budget_examples_v016.md"
DATASET_SHA256 = "42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553"
DATASET_SIZE_BYTES = 125341
DATASET_RECORD_COUNT = 41
MAX_JSON_BYTES = 100 * 1024

BUDGET_KEYS_IN_ARTIFACT = (
    "schema_version",
    "tool",
    "tool_version",
    "status",
    "extrapolation",
    "warnings",
    "result",
    "copper_foil",
    "core",
    "via_groups",
    "copper_bars",
    "source_tiers",
    "source_tier_notes",
    "provenance",
)
SPEC_KEYS = (
    "frequency_hz",
    "temperature_c",
    "core_material",
    "core_b_pk_t",
    "core_volume_m3",
    "core_record_id",
    "core_manufacturer",
    "allow_extrapolation",
    "foil_layers",
    "via_groups",
    "copper_bars",
    "output_power_w",
    "output_voltage_v",
    "output_current_a",
)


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


def make_vias(
    group_id: str = "via_group_1",
    n_vias: int = 8,
    finished_diameter_m: float = 0.3e-3,
    plating_thickness_m: float = 25e-6,
    barrel_length_m: float = 1.6e-3,
    total_current_rms_a: float = 20.0,
    sharing_factor: float = 1.0,
) -> list[ViaGroupSpec]:
    return [
        ViaGroupSpec(
            group_id=group_id,
            n_vias=n_vias,
            finished_diameter_m=finished_diameter_m,
            plating_thickness_m=plating_thickness_m,
            barrel_length_m=barrel_length_m,
            total_current_rms_a=total_current_rms_a,
            sharing_factor=sharing_factor,
        )
    ]


def make_bars(
    bar_id: str = "bar_1",
    n_bars: int = 2,
    width_m: float = 0.01,
    thickness_m: float = 0.5e-3,
    length_m: float = 0.03,
    current_per_bar_rms_a: float = 10.0,
) -> list[CopperBarSpec]:
    return [
        CopperBarSpec(
            bar_id=bar_id,
            n_bars=n_bars,
            width_m=width_m,
            thickness_m=thickness_m,
            length_m=length_m,
            current_per_bar_rms_a=current_per_bar_rms_a,
        )
    ]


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


def layers_with(index: int = 0, **changes: Any) -> list[FoilLayerSpec]:
    layers = make_layers()
    layers[index] = replace(layers[index], **changes)
    return layers


def vias_with(**changes: Any) -> list[ViaGroupSpec]:
    vias = make_vias()
    vias[0] = replace(vias[0], **changes)
    return vias


def bars_with(**changes: Any) -> list[CopperBarSpec]:
    bars = make_bars()
    bars[0] = replace(bars[0], **changes)
    return bars


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def load_strict_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)


def _iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_numbers(item)


def spec_to_kwargs(spec: dict[str, Any]) -> dict[str, Any]:
    kwargs = {
        key: copy.deepcopy(value)
        for key, value in spec.items()
        if key not in ("foil_layers", "via_groups", "copper_bars")
    }
    kwargs["foil_layers"] = [FoilLayerSpec(**layer) for layer in spec["foil_layers"]]
    kwargs["via_groups"] = [ViaGroupSpec(**group) for group in spec["via_groups"]]
    kwargs["copper_bars"] = [CopperBarSpec(**bar) for bar in spec["copper_bars"]]
    return kwargs


class TestLossBudgetAggregation(unittest.TestCase):
    def test_reference_example_values_and_conservation(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        self.assertIsInstance(res, LossBudgetResult)
        # Values recomputed independently from the component modules in this file;
        # hard-coded here only to lock the documented illustrative example.
        self.assertAlmostEqual(res.copper_foil_loss_w, 3.24713722789003, places=11)
        self.assertAlmostEqual(res.core_loss_w, 1.4894204826177508, places=12)
        self.assertAlmostEqual(res.via_loss_w, 0.07102014531205475, places=13)
        self.assertAlmostEqual(res.copper_bar_loss_w, 0.0271923072, places=13)
        self.assertAlmostEqual(res.total_loss_w, 4.834770163019836, places=11)
        self.assertAlmostEqual(res.output_power_w, 200.0, places=12)
        self.assertAlmostEqual(res.input_power_w, 204.83477016301984, places=11)
        self.assertAlmostEqual(res.efficiency, 0.9763967310863676, places=12)
        self.assertAlmostEqual(res.efficiency_percent, 97.63967310863676, places=10)

        self.assertEqual(
            res.total_loss_w,
            math.fsum(
                [
                    res.copper_foil_loss_w,
                    res.core_loss_w,
                    res.via_loss_w,
                    res.copper_bar_loss_w,
                ]
            ),
        )
        self.assertEqual(res.input_power_w, res.output_power_w + res.total_loss_w)
        self.assertEqual(res.efficiency, res.output_power_w / res.input_power_w)
        self.assertEqual(res.efficiency_percent, res.efficiency * 100.0)
        shares = res.loss_shares_of_total
        self.assertEqual(set(shares), {"copper_foil", "core", "via", "copper_bar"})
        self.assertAlmostEqual(shares["copper_foil"], 0.6716218389711088, places=12)
        self.assertAlmostEqual(shares["core"], 0.3080643820486075, places=12)
        self.assertAlmostEqual(shares["via"], 0.014689456358292533, places=12)
        self.assertAlmostEqual(shares["copper_bar"], 0.005624322621991088, places=12)
        self.assertAlmostEqual(sum(shares.values()), 1.0, places=12)
        for key, value in (
            ("copper_foil", res.copper_foil_loss_w),
            ("core", res.core_loss_w),
            ("via", res.via_loss_w),
            ("copper_bar", res.copper_bar_loss_w),
        ):
            self.assertAlmostEqual(shares[key], value / res.total_loss_w, places=15)
        self.assertAlmostEqual(
            res.summary["loss_fraction_of_input"], 1.0 - res.efficiency, places=15
        )
        self.assertFalse(res.extrapolation)
        self.assertEqual(res.summary["output_mode"], "output_power_w")

    def test_units_metadata_and_accessors(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        self.assertEqual(res.frequency_hz, 100e3)
        self.assertEqual(res.temperature_c, 100.0)
        self.assertEqual(res.copper_foil["provenance"]["mu_r"], 1.0)
        self.assertEqual(res.copper_foil["layers"][0]["current_rms_a"], 10.0)
        payload = res.as_dict()
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["tool"], "planarmag.analytical.loss_budget")
        self.assertEqual(payload["inputs"]["frequency_hz"], 100e3)
        self.assertEqual(payload["inputs"]["temperature_c"], 100.0)
        self.assertEqual(payload["inputs"]["core"]["volume_m3"], 4.0e-5)
        self.assertEqual(payload["via_groups"][0]["loss_w"], res.via_loss_w)
        units = payload["units"]
        self.assertEqual(units["frequency_hz"], "Hz")
        self.assertEqual(units["temperature_c"], "degC")
        self.assertEqual(units["volume_m3"], "m^3")
        self.assertEqual(units["power_w"], "W")
        self.assertEqual(units["rho_ohm_m"], "ohm*m")
        self.assertEqual(units["efficiency"], "dimensionless (0..1)")
        self.assertIn("P_core[W] = P_v[W/m^3] * V_core[m^3]", units["formula_core"])
        self.assertIn("P_via_group = S * R_via * I_total^2 / N", units["formula_via"])
        self.assertIn("eta = P_out / (P_out + P_total_loss)", units["formula_efficiency"])
        self.assertEqual(len(payload["assumptions"]), len(res.assumptions))
        self.assertIn("SI", payload["assumptions"][0])

    def test_voltage_times_current_output_matches_direct_output_power(self) -> None:
        direct = compute_loss_budget(**base_kwargs(output_power_w=200.0))
        vi = compute_loss_budget(
            **base_kwargs(output_power_w=None, output_voltage_v=20.0, output_current_a=10.0)
        )
        self.assertEqual(vi.total_loss_w, direct.total_loss_w)
        self.assertEqual(vi.output_power_w, 200.0)
        self.assertEqual(vi.input_power_w, direct.input_power_w)
        self.assertEqual(vi.efficiency, direct.efficiency)
        self.assertEqual(vi.summary["output_mode"], "voltage_times_current")
        self.assertEqual(vi.inputs["output"]["mode"], "voltage_times_current")
        self.assertEqual(vi.inputs["output"]["output_power_w_derived"], 200.0)
        self.assertEqual(direct.summary["output_mode"], "output_power_w")
        self.assertEqual(vi.warnings, direct.warnings)

    def test_zero_core_flux_inside_explicit_extrapolation_yields_zero_core_loss(self) -> None:
        # PC95 declared lower bound is 0.05 T; B=0 is only reachable with the flag.
        with self.assertRaises(ValueError):
            compute_loss_budget(**base_kwargs(core_b_pk_t=0.0))
        res = compute_loss_budget(**base_kwargs(core_b_pk_t=0.0, allow_extrapolation=True))
        self.assertTrue(res.extrapolation)
        self.assertEqual(res.core_loss_w, 0.0)
        self.assertEqual(res.loss_shares_of_total["core"], 0.0)
        self.assertAlmostEqual(
            res.total_loss_w,
            res.copper_foil_loss_w + res.via_loss_w + res.copper_bar_loss_w,
            places=13,
        )
        self.assertTrue(any("extrapolation: b_pk_t" in w for w in res.warnings))

    def test_optional_via_and_bar_groups_default_to_zero_components(self) -> None:
        res = compute_loss_budget(
            **base_kwargs(via_groups=(), copper_bars=())
        )
        self.assertEqual(res.via_loss_w, 0.0)
        self.assertEqual(res.copper_bar_loss_w, 0.0)
        self.assertEqual(res.via_groups, ())
        self.assertEqual(res.copper_bars, ())
        self.assertEqual(res.loss_shares_of_total["via"], 0.0)
        self.assertEqual(res.loss_shares_of_total["copper_bar"], 0.0)
        self.assertAlmostEqual(sum(res.loss_shares_of_total.values()), 1.0, places=12)
        self.assertEqual(
            res.total_loss_w, res.copper_foil_loss_w + res.core_loss_w
        )

    def test_core_volume_scales_core_loss_without_changing_loss_density(self) -> None:
        small = compute_loss_budget(**base_kwargs(core_volume_m3=4.0e-5))
        large = compute_loss_budget(**base_kwargs(core_volume_m3=8.0e-5))
        self.assertEqual(small.core["pv_w_m3"], large.core["pv_w_m3"])
        self.assertEqual(small.core_loss_w * 2.0, large.core_loss_w)
        self.assertEqual(small.core["pv_w_m3"] * 4.0e-5, small.core_loss_w)
        self.assertEqual(small.summary["core_loss_density_w_m3"], small.core["pv_w_m3"])
        self.assertLess(large.efficiency, small.efficiency)

    def test_thick_foil_variant_relations(self) -> None:
        thin = compute_loss_budget(**base_kwargs(foil_layers=make_layers(thickness_m=70e-6)))
        thick = compute_loss_budget(**base_kwargs(foil_layers=make_layers(thickness_m=0.5e-3)))
        self.assertGreater(thick.copper_foil["f_r_total"], thin.copper_foil["f_r_total"])
        self.assertGreater(thick.copper_foil["p_dc_w"], 0.0)
        self.assertLess(thick.copper_foil["p_dc_w"], thin.copper_foil["p_dc_w"])
        # At 10 A RMS/layer and 100 kHz / 100 C the 0.5 mm variant has lower total
        # 1-D copper loss than 70 um (lower DC term dominates its higher F_R).
        self.assertLess(thick.copper_foil_loss_w, thin.copper_foil_loss_w)
        self.assertEqual(thick.core_loss_w, thin.core_loss_w)
        self.assertGreater(thick.loss_shares_of_total["core"], thin.loss_shares_of_total["core"])

    def test_result_metadata_provenance_tiers_warnings_and_scope(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        self.assertEqual(res.schema_version, LOSS_BUDGET_SCHEMA_VERSION)
        self.assertEqual(res.tool_version, LOSS_BUDGET_TOOL_VERSION)
        self.assertEqual(LOSS_BUDGET_TOOL_VERSION, "0.1.6")
        self.assertEqual(res.status, LOSS_BUDGET_STATUS)
        self.assertEqual(res.status, "RESEARCH_ONLY_NOT_RELEASED")
        self.assertIn("NOT_RELEASED", res.disclaimer)
        self.assertIn("NOT_RELEASED", " ".join(res.limitations))
        self.assertEqual(
            res.source_tiers,
            {
                "copper_foil": "L1",
                "core": "L0",
                "via": "L0",
                "copper_bar": "L0",
                "aggregate": "L0+L1_research_budget_not_design_release",
            },
        )
        self.assertEqual(set(res.source_tier_notes), set(res.source_tiers))
        self.assertEqual(res.copper_foil["source_tier"], "L1")
        self.assertEqual(res.core["source_tier"], "L0")
        self.assertEqual(res.via_groups[0]["source_tier"], "L0")
        self.assertEqual(res.copper_bars[0]["source_tier"], "L0")
        self.assertEqual(res.copper_foil["provenance"]["module"], "planarmag.solvers.dowell.engine")
        self.assertEqual(res.copper_foil["provenance"]["function"], "foil_layer_sequence_loss")
        self.assertEqual(res.via_groups[0]["provenance"]["module"], "planarmag.analytical.conductor")
        self.assertEqual(res.via_groups[0]["provenance"]["functions"][0], "via_barrel_area")
        self.assertEqual(res.copper_bars[0]["provenance"]["module"], "planarmag.analytical.conductor")
        self.assertEqual(res.copper_bars[0]["provenance"]["functions"], ["foil_dc_resistance"])
        self.assertEqual(res.provenance["generator"], "planarmag.analytical.loss_budget.compute_loss_budget")
        self.assertEqual(res.provenance["core_dataset"]["record_id"], "tdk_pc95_100c")
        self.assertEqual(res.provenance["core_dataset"]["verification_status"], "PRIMARY_DATASHEET_READ")
        self.assertIn("datasets/core_loss/steinmetz_parameters_v013.jsonl", res.provenance["core_dataset"]["dataset_note"])
        self.assertEqual(res.provenance["via_groups"][0]["group_id"], "via_group_1")
        self.assertEqual(res.provenance["copper_bars"][0]["bar_id"], "bar_1")
        self.assertEqual(
            res.provenance["temperature_bound"]["copper_implementation_bound_c"],
            list(COPPER_TEMPERATURE_BOUNDS_C),
        )

        # Warnings: core warnings verbatim + scope; all non-empty strings.
        raw_core = steinmetz_loss_density("PC95", 100e3, 0.1, 100.0)
        self.assertEqual(res.core["warnings"], raw_core["warnings"])
        self.assertEqual(res.core["extrapolation_reasons"], raw_core["extrapolation_reasons"])
        self.assertEqual(res.core["conditions"], raw_core["conditions"])
        self.assertEqual(res.core["provenance"], raw_core["provenance"])
        for warning in raw_core["warnings"]:
            self.assertIn(warning, res.warnings)
        self.assertTrue(any(w.startswith("scope:") for w in res.warnings))
        for warning in res.warnings:
            self.assertIsInstance(warning, str)
            self.assertTrue(warning.strip())
        self.assertEqual(len(res.warnings), len(set(res.warnings)))

        # Scope text must name the explicit exclusions.
        scope_text = " ".join(res.exclusions).lower()
        for keyword in (
            "thermal",
            "leakage",
            "termination",
            "proximity",
            "fringing",
            "non-sinusoidal",
            "steinmetz",
        ):
            self.assertIn(keyword, scope_text)
        limitations_text = " ".join(res.limitations).lower()
        self.assertIn("not a hardware design release", limitations_text)
        self.assertIn("proximity", limitations_text)
        self.assertIn("no thermal model", limitations_text)
        self.assertIn("1-d", limitations_text)

    def test_as_dict_is_fresh_json_safe_and_has_no_absolute_paths(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        payload = res.as_dict()
        text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        for number in _iter_numbers(payload):
            self.assertTrue(math.isfinite(number))
        for marker in ("C:\\", "C:/", "/Users/", "Users\\", str(ROOT)):
            self.assertNotIn(marker, text)
        self.assertEqual(payload["status"], LOSS_BUDGET_STATUS)
        self.assertEqual(payload["result"]["total_loss_w"], res.total_loss_w)
        self.assertEqual(payload["core"]["record_id"], "tdk_pc95_100c")
        self.assertEqual(payload["inputs"]["core"]["material"], "PC95")
        self.assertEqual(payload["inputs"]["core"]["volume_m3"], 4.0e-5)
        self.assertEqual(payload["inputs"]["copper_foil"]["rho_ohm_m_derived"], res.copper_foil["rho_ohm_m"])
        self.assertEqual(payload["via_groups"], [res.via_groups[0]])
        self.assertEqual(payload["copper_bars"], [res.copper_bars[0]])
        for key in (
            "units",
            "assumptions",
            "exclusions",
            "limitations",
            "provenance",
            "source_tiers",
            "source_tier_notes",
        ):
            self.assertIn(key, payload)
        # Mutating the returned dict must not mutate the frozen result.
        payload["result"]["total_loss_w"] = -1.0
        payload["core"]["record_id"] = "tampered"
        self.assertEqual(res.as_dict()["result"]["total_loss_w"], res.total_loss_w)
        self.assertEqual(res.as_dict()["core"]["record_id"], "tdk_pc95_100c")


class TestRecomputeAgainstExistingModules(unittest.TestCase):
    def test_copper_foil_matches_dowell_engine(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        rho = copper_resistivity(100.0)
        self.assertEqual(res.copper_foil["rho_ohm_m"], rho)
        layers = make_layers()
        engine_layers = [
            FoilLayer(layer.layer_id, layer.thickness_m, layer.width_m, layer.current_rms_a)
            for layer in layers
        ]
        engine = foil_layer_sequence_loss(engine_layers, 100e3, rho_ohm_m=rho, mu_r=1.0)
        self.assertEqual(res.copper_foil["layer_count"], len(layers))
        self.assertEqual(len(res.copper_foil["layers"]), len(layers))
        for spec, row, eng in zip(layers, res.copper_foil["layers"], engine["layers"]):
            with self.subTest(layer=spec.layer_id):
                self.assertEqual(row["layer_id"], spec.layer_id)
                self.assertEqual(row["width_m"], spec.width_m)
                self.assertEqual(row["thickness_m"], spec.thickness_m)
                self.assertEqual(row["length_m"], spec.length_m)
                self.assertEqual(row["current_rms_a"], spec.current_rms_a)
                self.assertEqual(row["h_bottom_a_per_m"], eng["h_bottom_a_per_m"])
                self.assertEqual(row["h_top_a_per_m"], eng["h_top_a_per_m"])
                self.assertEqual(row["p_dc_w_per_m"], eng["p_dc_w_per_m"])
                self.assertEqual(row["p_total_w_per_m"], eng["p_ac_w_per_m"])
                self.assertEqual(row["p_dc_w"], eng["p_dc_w_per_m"] * spec.length_m)
                self.assertEqual(row["p_total_w"], eng["p_ac_w_per_m"] * spec.length_m)
                self.assertEqual(row["f_r"], eng["f_r"])
        self.assertEqual(
            res.copper_foil["p_dc_w"],
            math.fsum(row["p_dc_w_per_m"] * layer.length_m for layer, row in zip(layers, engine["layers"])),
        )
        self.assertEqual(
            res.copper_foil["p_loss_w"],
            math.fsum(row["p_ac_w_per_m"] * layer.length_m for layer, row in zip(layers, engine["layers"])),
        )
        self.assertEqual(res.copper_foil["f_r_total"], engine["f_r_total"])
        self.assertEqual(res.copper_foil["model"], engine["model"])
        self.assertEqual(res.copper_foil["provenance"]["engine_model"], engine["model"])
        self.assertEqual(res.copper_foil["provenance"]["engine_limitations"], engine["limitations"])
        self.assertEqual(res.copper_foil["p_ac_excess_w"], res.copper_foil["p_loss_w"] - res.copper_foil["p_dc_w"])
        self.assertGreaterEqual(res.copper_foil["p_ac_excess_w"], 0.0)

        standalone = compute_foil_layer_loss(layers, 100e3, 100.0)
        self.assertEqual(standalone, res.copper_foil)

    def test_layer_model_reproduces_classical_one_sided_dowell_block(self) -> None:
        # 4 forward layers (+10 A each) followed by one -40 A return sheet:
        # the layer-loss sum over the 4 forward layers equals classical Dowell m=4.
        layers = [FoilLayerSpec(f"F{i + 1}", 0.01, 70e-6, 0.25, 10.0) for i in range(4)]
        layers.append(FoilLayerSpec("RET", 0.01, 70e-6, 0.25, -40.0))
        res = compute_loss_budget(**base_kwargs(foil_layers=layers))
        rho = copper_resistivity(100.0)
        forward_total = math.fsum(row["p_total_w"] for row in res.copper_foil["layers"][:4])
        r_dc = rho * 0.25 / (0.01 * 70e-6)
        f_r_block = forward_total / (4 * 10.0**2 * r_dc)
        classical = dowell_foil_factor(70e-6, 100e3, 4, rho)
        self.assertAlmostEqual(f_r_block, classical, places=12)
        self.assertEqual(
            res.copper_foil["p_loss_w"],
            math.fsum(row["p_total_w"] for row in res.copper_foil["layers"]),
        )
        self.assertGreater(res.copper_foil["layers"][4]["p_total_w"], 0.0)

        # Non-uniform layer lengths: each layer's loss is scaled by its own length.
        varied = [
            FoilLayerSpec("L1", 0.01, 70e-6, 0.10, 10.0),
            FoilLayerSpec("L2", 0.01, 70e-6, 0.20, 10.0),
            FoilLayerSpec("L3", 0.01, 70e-6, 0.30, -10.0),
            FoilLayerSpec("L4", 0.01, 70e-6, 0.40, -10.0),
        ]
        vres = compute_loss_budget(**base_kwargs(foil_layers=varied))
        for row in vres.copper_foil["layers"]:
            self.assertEqual(row["p_total_w"], row["p_total_w_per_m"] * row["length_m"])
            self.assertEqual(row["p_dc_w"], row["p_dc_w_per_m"] * row["length_m"])

    def test_copper_foil_uses_temperature_dependent_resistivity(self) -> None:
        cold = compute_loss_budget(**base_kwargs(temperature_c=25.0, core_record_id="tdk_pc95_25c"))
        res_60 = compute_loss_budget(**base_kwargs(temperature_c=60.0))
        res_100 = compute_loss_budget(**base_kwargs(temperature_c=100.0))
        rho_25 = copper_resistivity(25.0)
        rho_60 = copper_resistivity(60.0)
        rho_100 = copper_resistivity(100.0)
        self.assertEqual(cold.copper_foil["rho_ohm_m"], rho_25)
        self.assertEqual(res_60.copper_foil["rho_ohm_m"], rho_60)
        self.assertEqual(res_100.copper_foil["rho_ohm_m"], rho_100)
        self.assertLess(rho_25, rho_60)
        self.assertLess(rho_60, rho_100)
        self.assertEqual(
            res_100.copper_foil["p_dc_w"],
            math.fsum(
                row["current_rms_a"] ** 2 * rho_100 * row["length_m"] / (row["width_m"] * row["thickness_m"])
                for row in res_100.copper_foil["layers"]
            ),
        )
        # f_r is dimensionless and frequency/thickness/rho dependent; 25 C vs 100 C changes rho(T).
        self.assertNotEqual(res_100.copper_foil["f_r_total"], res_60.copper_foil["f_r_total"])
        self.assertEqual(cold.core["record_id"], "tdk_pc95_25c")

    def test_core_matches_core_materials_loss_density(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        raw = steinmetz_loss_density("PC95", 100e3, 0.1, 100.0, allow_extrapolation=False)
        self.assertEqual(res.core["record_id"], raw["record_id"])
        self.assertEqual(res.core["material"], "PC95")
        self.assertEqual(res.core["manufacturer"], raw["manufacturer"])
        self.assertEqual(res.core["pv_w_m3"], raw["pv_w_m3"])
        self.assertEqual(res.core["pv_w_m3"], 37235.51206544377)
        self.assertEqual(res.core["p_core_w"], raw["pv_w_m3"] * 4.0e-5)
        self.assertEqual(res.core_loss_w, raw["pv_w_m3"] * 4.0e-5)
        self.assertEqual(res.core_loss_w, res.summary["core_loss_w"])
        for key in ("k_si", "alpha", "beta", "k_source", "verification_status", "conditions", "provenance"):
            self.assertEqual(res.core[key], raw[key], key)
        self.assertEqual(res.core["record_id"], "tdk_pc95_100c")
        self.assertEqual(res.core["k_source"], "vendor_reported_k_converted_to_SI")
        self.assertEqual(res.core["verification_status"], "PRIMARY_DATASHEET_READ")
        self.assertFalse(res.core["extrapolation"])
        self.assertEqual(res.core["volume_m3"], 4.0e-5)
        self.assertEqual(res.core["source_url"], raw["source_url"])
        self.assertIn("V_core is an explicit caller input", res.core["volume_note"])
        # Independent hand check: P_v * V_core from SI k_SI, f, B.
        pv_hand = raw["k_si"] * (100e3 ** raw["alpha"]) * (0.1 ** raw["beta"])
        self.assertAlmostEqual(pv_hand / raw["pv_w_m3"], 1.0, places=12)

    def test_via_matches_conductor_formulas_and_sharing_factor(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        group = make_vias()[0]
        rho = copper_resistivity(100.0)
        area = via_barrel_area(group.finished_diameter_m, group.plating_thickness_m)
        r_single = via_dc_resistance(
            group.finished_diameter_m, group.plating_thickness_m, group.barrel_length_m, rho_ohm_m=rho
        )
        loss = parallel_via_loss(group.total_current_rms_a, group.n_vias, r_single, sharing_factor=1.0)
        via = res.via_groups[0]
        self.assertEqual(via["barrel_area_m2"], area)
        self.assertEqual(via["single_via_resistance_ohm"], r_single)
        self.assertEqual(via["loss_w"], loss)
        self.assertEqual(via["loss_per_via_w"], loss / group.n_vias)
        self.assertEqual(via["current_per_via_average_a"], group.total_current_rms_a / group.n_vias)
        self.assertEqual(via["average_current_density_a_per_m2"], (group.total_current_rms_a / group.n_vias) / area)
        self.assertEqual(via["sharing_adjusted_peak_current_density_a_per_m2"], (group.total_current_rms_a / group.n_vias) / area)
        self.assertEqual(via["sharing_factor"], 1.0)
        self.assertEqual(res.via_loss_w, loss)
        self.assertEqual(compute_via_group_loss(group, 100.0), via)
        self.assertFalse(any("sharing_factor=" in w for w in res.warnings))

        # Non-uniform sharing (S > 1) scales loss linearly and emits a warning.
        shared_kwargs = base_kwargs(via_groups=make_vias(sharing_factor=1.5))
        shared = compute_loss_budget(**shared_kwargs)
        via_shared = shared.via_groups[0]
        self.assertEqual(via_shared["loss_w"], loss * 1.5)
        self.assertEqual(via_shared["average_current_density_a_per_m2"], via["average_current_density_a_per_m2"])
        self.assertEqual(
            via_shared["sharing_adjusted_peak_current_density_a_per_m2"],
            1.5 * via["average_current_density_a_per_m2"],
        )
        self.assertTrue(
            any("sharing_factor=1.5" in w and "user-supplied scalar" in w for w in via_shared["warnings"])
        )
        self.assertTrue(any("sharing_factor=1.5" in w for w in shared.warnings))
        self.assertAlmostEqual(shared.total_loss_w, res.total_loss_w + 0.5 * loss, places=12)

        # Two via groups are summed; counts and diameters enter the formula.
        two_groups = make_vias() + [
            ViaGroupSpec("via_group_2", 4, 0.25e-3, 25e-6, 1.6e-3, 10.0, 1.0)
        ]
        res_two = compute_loss_budget(**base_kwargs(via_groups=two_groups))
        expected_second = parallel_via_loss(
            10.0,
            4,
            via_dc_resistance(0.25e-3, 25e-6, 1.6e-3, rho_ohm_m=rho),
            sharing_factor=1.0,
        )
        self.assertEqual(res_two.via_groups[1]["loss_w"], expected_second)
        self.assertEqual(res_two.via_loss_w, loss + expected_second)

        # Zero current is structurally rejected for a via group (omit the group instead).
        with self.assertRaises(ValueError):
            compute_via_group_loss(make_vias(total_current_rms_a=0.0)[0], 100.0)

    def test_copper_bar_matches_conductor_formula(self) -> None:
        res = compute_loss_budget(**base_kwargs())
        bar = make_bars()[0]
        rho = copper_resistivity(100.0)
        r_single = foil_dc_resistance(bar.length_m, bar.width_m, bar.thickness_m, rho_ohm_m=rho)
        loss = bar.n_bars * bar.current_per_bar_rms_a**2 * r_single
        out = res.copper_bars[0]
        self.assertEqual(out["single_bar_resistance_ohm"], r_single)
        self.assertEqual(out["loss_per_bar_w"], bar.current_per_bar_rms_a**2 * r_single)
        self.assertEqual(out["loss_w"], loss)
        self.assertEqual(out["total_current_rms_a"], bar.n_bars * bar.current_per_bar_rms_a)
        self.assertEqual(out["current_density_a_per_m2"], bar.current_per_bar_rms_a / (bar.width_m * bar.thickness_m))
        self.assertEqual(res.copper_bar_loss_w, loss)
        self.assertEqual(compute_copper_bar_loss(bar, 100.0), out)

        two_bars = make_bars() + [
            CopperBarSpec("bar_2", 1, 0.02, 0.5e-3, 0.05, 5.0)
        ]
        res_two = compute_loss_budget(**base_kwargs(copper_bars=two_bars))
        expected_second = 5.0**2 * foil_dc_resistance(0.05, 0.02, 0.5e-3, rho_ohm_m=rho)
        self.assertEqual(res_two.copper_bars[1]["loss_w"], expected_second)
        self.assertEqual(res_two.copper_bar_loss_w, loss + expected_second)


class TestStrictValidation(unittest.TestCase):
    def assertRejects(self, kwargs: dict[str, Any], message_part: str | None = None) -> None:
        with self.assertRaises(ValueError) as ctx:
            compute_loss_budget(**kwargs)
        if message_part is not None:
            self.assertIn(message_part, str(ctx.exception))

    def test_signature_has_no_default_material_or_core_volume(self) -> None:
        signature = inspect.signature(compute_loss_budget)
        for name in (
            "frequency_hz",
            "temperature_c",
            "core_material",
            "core_b_pk_t",
            "core_volume_m3",
            "foil_layers",
        ):
            parameter = signature.parameters[name]
            self.assertEqual(parameter.kind, inspect.Parameter.KEYWORD_ONLY, name)
            self.assertIs(parameter.default, inspect.Parameter.empty, name)
        self.assertIsNone(signature.parameters["core_record_id"].default)
        self.assertIs(signature.parameters["allow_extrapolation"].default, False)
        self.assertEqual(signature.parameters["via_groups"].default, ())
        self.assertEqual(signature.parameters["copper_bars"].default, ())
        # Omitting required arguments must fail at the language level, not silently default.
        with self.assertRaises(TypeError):
            compute_loss_budget(
                frequency_hz=100e3,
                temperature_c=100.0,
                core_b_pk_t=0.1,
                core_volume_m3=4e-5,
                foil_layers=make_layers(),
                output_power_w=200.0,
            )
        with self.assertRaises(TypeError):
            compute_loss_budget(
                frequency_hz=100e3,
                temperature_c=100.0,
                core_material="PC95",
                core_b_pk_t=0.1,
                foil_layers=make_layers(),
                output_power_w=200.0,
            )

    def test_rejects_missing_or_invalid_material_and_flag(self) -> None:
        for value in ("", "   ", None, 123, ["PC95"]):
            with self.subTest(material=value):
                self.assertRejects(base_kwargs(core_material=value), "core_material")
        for value in (1, 0, "yes", None, [True]):
            with self.subTest(flag=value):
                self.assertRejects(base_kwargs(allow_extrapolation=value), "allow_extrapolation")
        self.assertRejects(base_kwargs(core_material="NOT_A_MATERIAL"), "no Steinmetz records found")
        for value in ("", " ", 5):
            with self.subTest(record_id=value):
                self.assertRejects(base_kwargs(core_record_id=value), "core_record_id")
        for value in ("", 5):
            with self.subTest(manufacturer=value):
                self.assertRejects(base_kwargs(core_manufacturer=value), "core_manufacturer")

    def test_rejects_nonfinite_negative_wrong_type_scalar_inputs(self) -> None:
        bad_positive = (0.0, -1.0, -1e-6, float("nan"), float("inf"), float("-inf"), True, "1", None)
        for field_name in (
            "frequency_hz",
            "core_volume_m3",
        ):
            for value in bad_positive:
                with self.subTest(field=field_name, value=value):
                    self.assertRejects(base_kwargs(**{field_name: value}), field_name)

        for value in (
            float("nan"),
            float("inf"),
            float("-inf"),
            -273.15,
            -300.0,
            True,
            "100",
            None,
        ):
            with self.subTest(field="temperature_c", value=value):
                self.assertRejects(base_kwargs(temperature_c=value), "temperature_c")

        for value in (-1e-6, -0.1, float("nan"), float("inf"), float("-inf"), True, "0.1", None):
            with self.subTest(field="core_b_pk_t", value=value):
                self.assertRejects(base_kwargs(core_b_pk_t=value), "core_b_pk_t")

        for field_name in ("width_m", "thickness_m", "length_m"):
            for value in bad_positive:
                with self.subTest(field=f"foil.{field_name}", value=value):
                    self.assertRejects(
                        base_kwargs(foil_layers=layers_with(**{field_name: value})),
                        field_name,
                    )
        for value in (0.0, float("nan"), float("inf"), float("-inf"), True, "10", None):
            with self.subTest(field="foil.current_rms_a", value=value):
                self.assertRejects(
                    base_kwargs(foil_layers=layers_with(current_rms_a=value)),
                    "current_rms_a",
                )
        with self.subTest(field="foil.current_rms_a negative allowed if balanced"):
            # Negative sign is part of the signed-RMS convention, not an error.
            balanced = make_layers(currents=(10.0, -10.0))
            compute_loss_budget(**base_kwargs(foil_layers=balanced))

        for value in (0, -1, 2.0, True, "8", None):
            with self.subTest(field="via.n_vias", value=value):
                self.assertRejects(
                    base_kwargs(via_groups=vias_with(n_vias=value)), "n_vias"
                )
        for field_name in ("finished_diameter_m", "plating_thickness_m", "barrel_length_m", "total_current_rms_a"):
            for value in bad_positive:
                with self.subTest(field=f"via.{field_name}", value=value):
                    self.assertRejects(
                        base_kwargs(via_groups=vias_with(**{field_name: value})),
                        field_name,
                    )
        for value in (0.0, 0.5, 0.999, -1.0, float("nan"), float("inf"), True, "1", None):
            with self.subTest(field="via.sharing_factor", value=value):
                self.assertRejects(
                    base_kwargs(via_groups=vias_with(sharing_factor=value)),
                    "sharing_factor",
                )

        for value in (0, -1, 2.0, True, "2", None):
            with self.subTest(field="bar.n_bars", value=value):
                self.assertRejects(
                    base_kwargs(copper_bars=bars_with(n_bars=value)), "n_bars"
                )
        for field_name in ("width_m", "thickness_m", "length_m", "current_per_bar_rms_a"):
            for value in bad_positive:
                with self.subTest(field=f"bar.{field_name}", value=value):
                    self.assertRejects(
                        base_kwargs(copper_bars=bars_with(**{field_name: value})),
                        field_name,
                    )

    def test_rejects_malformed_component_lists_and_duplicates(self) -> None:
        for bad in ([], None, "L1", b"L1", [{"layer_id": "L1"}], 42):
            with self.subTest(foil_layers=bad):
                self.assertRejects(base_kwargs(foil_layers=bad), "foil_layers")
        dup_layers = make_layers()
        dup_layers[1] = replace(dup_layers[1], layer_id="L1")
        self.assertRejects(base_kwargs(foil_layers=dup_layers), "duplicate foil layer_id")

        for bad in (None, "via", b"via", [{"group_id": "x"}], 42):
            with self.subTest(via_groups=bad):
                self.assertRejects(base_kwargs(via_groups=bad), "via_groups")
        self.assertRejects(
            base_kwargs(via_groups=make_vias() + make_vias()), "duplicate via group_id"
        )
        self.assertRejects(
            base_kwargs(via_groups=vias_with(group_id="")), "group_id"
        )

        for bad in (None, "bar", b"bar", [{"bar_id": "x"}], 42):
            with self.subTest(copper_bars=bad):
                self.assertRejects(base_kwargs(copper_bars=bad), "copper_bars")
        self.assertRejects(
            base_kwargs(copper_bars=make_bars() + make_bars()), "duplicate copper bar_id"
        )
        self.assertRejects(
            base_kwargs(copper_bars=bars_with(bar_id="  ")), "bar_id"
        )

    def test_rejects_unclosed_symmetric_or_single_foil_stacks(self) -> None:
        # All forward layers: sum(I/w) = 4000 A/m != 0.
        unbalanced = make_layers(currents=(10.0, 10.0, 10.0, 10.0))
        for allow in (False, True):
            with self.subTest(allow_extrapolation=allow):
                with self.assertRaises(ValueError) as ctx:
                    compute_loss_budget(**base_kwargs(foil_layers=unbalanced, allow_extrapolation=allow))
                self.assertIn("do not close the 1-D magnetic window", str(ctx.exception))
        # Single layer cannot close the window.
        self.assertRejects(base_kwargs(foil_layers=make_layers(currents=(10.0,))), "magnetic window")
        # Different widths with equal magnitudes do not close the window (1000 - 500 A/m).
        unequal_width = [
            FoilLayerSpec("L1", 0.01, 70e-6, 0.25, 10.0),
            FoilLayerSpec("L2", 0.02, 70e-6, 0.25, -10.0),
        ]
        self.assertRejects(base_kwargs(foil_layers=unequal_width), "magnetic window")
        # Equal magnitudes and widths but opposite signs do close it.
        balanced = make_layers(currents=(10.0, -10.0))
        res = compute_loss_budget(**base_kwargs(foil_layers=balanced))
        self.assertEqual(res.copper_foil["layer_count"], 2)
        # Closure tolerance is relative to |I/w| scale.
        nearly_balanced = make_layers(currents=(10.0, -10.0, 0.0))
        with self.assertRaises(ValueError):
            compute_loss_budget(**base_kwargs(foil_layers=nearly_balanced))

    def test_rejects_invalid_output_power_specifications(self) -> None:
        self.assertRejects(
            base_kwargs(output_power_w=None), "output power is required"
        )
        self.assertRejects(
            base_kwargs(output_power_w=200.0, output_voltage_v=20.0), "not both"
        )
        self.assertRejects(
            base_kwargs(output_power_w=200.0, output_current_a=10.0), "not both"
        )
        self.assertRejects(
            base_kwargs(output_power_w=None, output_voltage_v=20.0), "provided together"
        )
        self.assertRejects(
            base_kwargs(output_power_w=None, output_current_a=10.0), "provided together"
        )
        for value in (0.0, -200.0, float("nan"), float("inf"), float("-inf"), True, "200", None):
            with self.subTest(output_power_w=value):
                if value is None:
                    # None alone is the "no output spec" case covered above.
                    continue
                self.assertRejects(base_kwargs(output_power_w=value), "output_power_w")
        for field_name, other in (("output_voltage_v", {"output_current_a": 10.0}), ("output_current_a", {"output_voltage_v": 20.0})):
            for value in (0.0, -20.0, float("nan"), float("inf"), float("-inf"), True, "20", None):
                with self.subTest(field=field_name, value=value):
                    kwargs = base_kwargs(output_power_w=None, **other)
                    kwargs[field_name] = value
                    if value is None:
                        self.assertRejects(kwargs, "provided together")
                    else:
                        self.assertRejects(kwargs, field_name)
        self.assertRejects(
            base_kwargs(output_power_w=None, output_voltage_v=1e308, output_current_a=1e308),
            "positive finite power",
        )

    def test_structural_validation_cannot_be_overridden_by_extrapolation_flag(self) -> None:
        cases = [
            base_kwargs(via_groups=vias_with(n_vias=0), allow_extrapolation=True),
            base_kwargs(foil_layers=make_layers(currents=(10.0, 10.0, 10.0, 10.0)), allow_extrapolation=True),
            base_kwargs(core_volume_m3=-1e-5, allow_extrapolation=True),
            base_kwargs(frequency_hz=float("nan"), allow_extrapolation=True),
            base_kwargs(core_b_pk_t=-0.1, allow_extrapolation=True),
            base_kwargs(copper_bars=bars_with(width_m=0.0), allow_extrapolation=True),
            base_kwargs(output_power_w=-200.0, allow_extrapolation=True),
            base_kwargs(core_material="", allow_extrapolation=True),
        ]
        for index, kwargs in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(ValueError):
                    compute_loss_budget(**kwargs)

    def test_pc95_off_grid_temperature_rejected_then_explicit_override(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            compute_loss_budget(**base_kwargs(temperature_c=90.0))
        message = str(ctx.exception)
        self.assertIn("no record for material 'PC95' at temperature_c=90 C", message)
        self.assertIn("stored discrete temperatures are [25, 60, 80, 100, 120, 140] C", message)
        self.assertIn("no temperature interpolation rule is declared", message)
        self.assertEqual(
            find_steinmetz_records(material="PC95", temperature_c=90.0, frequency_hz=100e3, b_pk_t=0.1)["matches"],
            [],
        )
        # allow_extrapolation=True without record_id still never chooses/interpolates.
        with self.assertRaises(ValueError) as ctx2:
            compute_loss_budget(**base_kwargs(temperature_c=90.0, allow_extrapolation=True))
        self.assertIn("allow_extrapolation=True without record_id does not choose among records", str(ctx2.exception))
        # Explicit record + flag computes, keeps the stored 100 C k_SI (no interpolation) and flags it.
        res = compute_loss_budget(
            **base_kwargs(
                temperature_c=90.0,
                allow_extrapolation=True,
                core_record_id="tdk_pc95_100c",
            )
        )
        self.assertTrue(res.extrapolation)
        self.assertTrue(res.core["extrapolation"])
        self.assertEqual(res.core["record_id"], "tdk_pc95_100c")
        self.assertEqual(res.core["k_si"], 0.005247559005733246)
        self.assertEqual(res.core["conditions"]["temperature_c"], 90.0)
        self.assertEqual(res.core["conditions"]["record_temp_c"], 100.0)
        self.assertTrue(any("temperature_c=90 does not match the record's discrete temp_c=100" in r for r in res.core["extrapolation_reasons"]))
        self.assertTrue(
            any(w.startswith("extrapolation:") and "temperature_c=90" in w for w in res.warnings)
        )
        self.assertEqual(res.core["pv_w_m3"], res.core["k_si"] * (100e3 ** res.core["alpha"]) * (0.1 ** res.core["beta"]))
        # Mismatched record material is rejected by core_materials.
        with self.assertRaises(ValueError) as ctx3:
            compute_loss_budget(
                **base_kwargs(
                    allow_extrapolation=True,
                    core_record_id="ferroxcube_3f4_row29",
                )
            )
        self.assertIn("belongs to material '3F4'", str(ctx3.exception))

    def test_pc95_out_of_range_frequency_and_flux_domain(self) -> None:
        for field, value, fragment in (
            ("frequency_hz", 400e3, "outside declared frequency range [100000, 300000] Hz"),
            ("frequency_hz", 50e3, "outside declared frequency range [100000, 300000] Hz"),
            ("core_b_pk_t", 0.3, "exceeds declared b_max_t=0.2 T"),
            ("core_b_pk_t", 0.03, "below the declared calculation range minimum 0.05 T"),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(ValueError) as ctx:
                    compute_loss_budget(**base_kwargs(**{field: value}))
                self.assertIn(fragment, str(ctx.exception))
                # Explicit flag permits the same query and records extrapolation.
                res = compute_loss_budget(**base_kwargs(**{field: value, "allow_extrapolation": True}))
                self.assertTrue(res.extrapolation)
                self.assertTrue(res.core["extrapolation"])
                self.assertEqual(res.core["record_id"], "tdk_pc95_100c")
                self.assertTrue(res.core["extrapolation_reasons"])
                self.assertTrue(any(w.startswith("extrapolation:") for w in res.warnings))
                raw = steinmetz_loss_density("PC95", res.frequency_hz, res.core["conditions"]["b_pk_t"], 100.0, allow_extrapolation=True)
                self.assertEqual(res.core["pv_w_m3"], raw["pv_w_m3"])
                self.assertEqual(res.core_loss_w, raw["pv_w_m3"] * 4.0e-5)
                self.assertEqual(res.core["warnings"], raw["warnings"])

    def test_copper_temperature_implementation_bound_and_explicit_extrapolation(self) -> None:
        # 3F4 at 1 MHz / 40 mT is inside all declared material bounds at 200 C and -40 C.
        def ferro_kwargs(temperature_c: float, allow: bool = False) -> dict[str, Any]:
            return base_kwargs(
                frequency_hz=1e6,
                temperature_c=temperature_c,
                core_material="3F4",
                core_b_pk_t=0.04,
                allow_extrapolation=allow,
            )

        for temperature in (-40.0, 200.0):
            with self.subTest(boundary=temperature):
                res = compute_loss_budget(**ferro_kwargs(temperature))
                self.assertFalse(res.extrapolation)
                self.assertFalse(any(w.startswith("extrapolation:") for w in res.warnings))
                self.assertEqual(res.temperature_c, temperature)

        for temperature in (-40.1, 200.1, 250.0):
            with self.subTest(outside=temperature):
                with self.assertRaises(ValueError) as ctx:
                    compute_loss_budget(**ferro_kwargs(temperature))
                self.assertIn("outside the implementation copper temperature bound", str(ctx.exception))
                self.assertIn("allow_extrapolation=True", str(ctx.exception))
                res = compute_loss_budget(**ferro_kwargs(temperature, allow=True))
                self.assertTrue(res.extrapolation)
                self.assertTrue(res.core["extrapolation"])
                self.assertTrue(
                    any(
                        w.startswith("extrapolation: temperature_c=")
                        and "implementation copper temperature bound" in w
                        for w in res.warnings
                    )
                )
                self.assertTrue(any(w.startswith("extrapolation: temperature_c:") for w in res.warnings))
                self.assertEqual(res.copper_foil["rho_ohm_m"], copper_resistivity(temperature))
                self.assertEqual(
                    res.core["pv_w_m3"],
                    steinmetz_loss_density(
                        "3F4", 1e6, 0.04, temperature, allow_extrapolation=True
                    )["pv_w_m3"],
                )

        # Absolute zero is never allowed, even with the flag.
        for temperature in (-273.15, -300.0):
            with self.assertRaises(ValueError):
                compute_loss_budget(**ferro_kwargs(temperature, allow=True))
        # Above absolute zero but with non-positive linear rho(T) still fails via conductor.
        with self.assertRaises(ValueError) as ctx:
            compute_loss_budget(**ferro_kwargs(-250.0, allow=True))
        self.assertIn("linear copper resistivity model is non-positive", str(ctx.exception))

        # Standalone helpers apply the same temperature bound.
        with self.assertRaises(ValueError):
            compute_via_group_loss(make_vias()[0], 250.0)
        via_out = compute_via_group_loss(make_vias()[0], 250.0, allow_extrapolation=True)
        self.assertTrue(via_out["extrapolation"])
        self.assertTrue(any(w.startswith("extrapolation: temperature_c=") for w in via_out["warnings"]))
        with self.assertRaises(ValueError):
            compute_copper_bar_loss(make_bars()[0], 250.0)
        with self.assertRaises(ValueError):
            compute_foil_layer_loss(make_layers(), 100e3, 250.0)

    def test_standalone_helpers_validate_structure(self) -> None:
        with self.assertRaises(ValueError):
            compute_foil_layer_loss([], 100e3, 100.0)
        with self.assertRaises(ValueError):
            compute_foil_layer_loss(make_layers(currents=(10.0, 10.0, 10.0, 10.0)), 100e3, 100.0)
        with self.assertRaises(ValueError):
            compute_foil_layer_loss(make_layers(), 0.0, 100.0)
        with self.assertRaises(ValueError):
            compute_via_group_loss(make_vias(n_vias=0)[0], 100.0)
        with self.assertRaises(ValueError):
            compute_via_group_loss(make_vias(sharing_factor=0.5)[0], 100.0)
        with self.assertRaises(ValueError):
            compute_copper_bar_loss(make_bars(width_m=-0.01)[0], 100.0)
        with self.assertRaises(ValueError):
            compute_foil_layer_loss(make_layers(), 100e3, 100.0, allow_extrapolation="yes")


class TestLossBudgetExamplesArtifact(unittest.TestCase):
    payload: dict[str, Any]
    examples: list[dict[str, Any]]
    records: list[dict[str, Any]]
    by_id: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        if not DATASET_PATH.is_file():
            raise AssertionError(f"v013 Steinmetz dataset missing: {DATASET_PATH}")
        raw = DATASET_PATH.read_bytes()
        if len(raw) != DATASET_SIZE_BYTES or hashlib.sha256(raw).hexdigest() != DATASET_SHA256:
            raise AssertionError("v013 dataset size/SHA-256 differs from documented values")
        if not ARTIFACT_JSON.is_file():
            raise AssertionError(
                f"loss-budget example artifact missing: {ARTIFACT_JSON}; it must be generated "
                "explicitly (tests never fabricate examples)"
            )
        if not ARTIFACT_MD.is_file():
            raise AssertionError(f"loss-budget example markdown missing: {ARTIFACT_MD}")
        payload = load_strict_json(ARTIFACT_JSON)
        if not isinstance(payload, dict) or not isinstance(payload.get("examples"), list):
            raise AssertionError("artifact must be a JSON object with an examples list")
        if not payload["examples"]:
            raise unittest.SkipTest(
                "loss_budget_examples_v016.json has 0 examples; status remains UNVERIFIED"
            )
        cls.payload = payload
        cls.examples = payload["examples"]
        cls.records = load_steinmetz_records()
        cls.by_id = {record["record_id"]: record for record in cls.records}

    def test_structure_size_metadata_and_no_absolute_paths(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(ARTIFACT_MD.stat().st_size, MAX_JSON_BYTES)
        payload = self.payload
        for key in (
            "schema_version",
            "artifact",
            "tool",
            "tool_version",
            "status",
            "disclaimer",
            "dataset",
            "summary",
            "units",
            "assumptions",
            "exclusions",
            "limitations",
            "examples",
        ):
            self.assertIn(key, payload)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["artifact"], "artifacts/analytical/loss_budget_examples_v016.json")
        self.assertEqual(payload["tool"], "planarmag.analytical.loss_budget")
        self.assertEqual(payload["tool_version"], "0.1.6")
        self.assertEqual(payload["status"], "RESEARCH_ONLY_NOT_RELEASED")
        self.assertIn("NOT_RELEASED", payload["disclaimer"])
        for number in _iter_numbers(payload):
            self.assertTrue(math.isfinite(number), f"non-finite number in artifact: {number!r}")

        dataset = payload["dataset"]
        self.assertEqual(dataset["path"], "datasets/core_loss/steinmetz_parameters_v013.jsonl")
        self.assertEqual(dataset["sha256"], DATASET_SHA256)
        self.assertEqual(dataset["size_bytes"], DATASET_SIZE_BYTES)
        self.assertEqual(dataset["record_count"], DATASET_RECORD_COUNT)
        self.assertEqual(len(self.records), DATASET_RECORD_COUNT)
        self.assertEqual(dataset["used_record_ids"], ["tdk_pc95_100c"])
        row = self.by_id["tdk_pc95_100c"]
        pc = dataset["pc95_used_row"]
        self.assertEqual(pc["record_id"], "tdk_pc95_100c")
        self.assertEqual(pc["material"], "PC95")
        self.assertEqual(pc["temp_c"], row["temp_c"])
        self.assertEqual(pc["f_min_hz"], row["f_min_hz"])
        self.assertEqual(pc["f_max_hz"], row["f_max_hz"])
        self.assertEqual(pc["calculation_range_b_t"], row["calculation_range_b_t"])
        self.assertEqual(pc["verification_status"], row["verification_status"])
        self.assertEqual(pc["verification_status"], "PRIMARY_DATASHEET_READ")
        self.assertEqual((pc["temp_c"], pc["f_min_hz"], pc["f_max_hz"], pc["calculation_range_b_t"]), (100.0, 100000.0, 300000.0, [0.05, 0.2]))
        self.assertIn(row["verification_status"], ALLOWED_VERIFICATION_STATUSES)
        self.assertGreaterEqual(len(self.examples), 2)
        ids = [example["example_id"] for example in self.examples]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(payload["summary"]["total"], len(self.examples))
        self.assertTrue(payload["summary"]["all_outcomes_match_expectations"])
        self.assertTrue(all(example["outcome_matches_expectation"] for example in self.examples))
        self.assertGreaterEqual(len(payload["limitations"]), 5)
        self.assertTrue(any("NOT_RELEASED" in item for item in payload["limitations"]))
        for key in ("frequency_hz", "temperature_c", "current_rms_a", "pv_w_m3", "efficiency", "formula_efficiency"):
            self.assertIn(key, payload["units"])

        json_text = ARTIFACT_JSON.read_text(encoding="utf-8")
        md_text = ARTIFACT_MD.read_text(encoding="utf-8")
        for marker in ("C:\\", "C:/", "/Users/", "Users\\", str(ROOT)):
            self.assertNotIn(marker, json_text)
            self.assertNotIn(marker, md_text)

    def test_summary_counts_match_examples(self) -> None:
        counts: dict[str, int] = {}
        for example in self.examples:
            counts[example["status"]] = counts.get(example["status"], 0) + 1
        summary = self.payload["summary"]
        self.assertEqual(summary["computed"], counts.get("computed_in_domain", 0) + counts.get("computed_extrapolation", 0))
        self.assertEqual(summary["computed_in_domain"], counts.get("computed_in_domain", 0))
        self.assertEqual(summary["computed_extrapolation"], counts.get("computed_extrapolation", 0))
        self.assertEqual(summary["rejected"], counts.get("rejected", 0))
        self.assertEqual(summary["total"], sum(counts.values()))

    def test_computed_examples_recompute_exactly_without_touching_main_files(self) -> None:
        before_json = ARTIFACT_JSON.read_bytes()
        before_md = ARTIFACT_MD.read_bytes()
        before_dataset = DATASET_PATH.read_bytes()
        shared = self.payload
        computed = [example for example in self.examples if example["status"] != "rejected"]
        self.assertTrue(computed)
        for example in computed:
            with self.subTest(example=example["example_id"]):
                self.assertEqual(example["error_type"], None)
                self.assertEqual(example["error_message"], None)
                self.assertIsInstance(example["budget"], dict)
                self.assertEqual(set(example["spec"]), set(SPEC_KEYS))
                kwargs = spec_to_kwargs(example["spec"])
                fresh_result = compute_loss_budget(**kwargs)
                fresh = fresh_result.as_dict()
                stored = example["budget"]
                self.assertEqual(tuple(stored.keys()), BUDGET_KEYS_IN_ARTIFACT)

                # Dowell/Steinmetz float sums may differ in the last ulp between
                # OS/libm/Python builds; compare non-floats exactly and floats
                # within 1e-9 relative (or 1e-12 absolute near zero).
                def _assert_close(a, b, path="root"):
                    if isinstance(a, float) and isinstance(b, float):
                        self.assertTrue(
                            math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12),
                            f"{path}: {a!r} != {b!r}",
                        )
                    elif isinstance(a, dict) and isinstance(b, dict):
                        self.assertEqual(set(a), set(b), f"{path}: key mismatch")
                        for k in a:
                            _assert_close(a[k], b[k], f"{path}.{k}")
                    elif isinstance(a, list) and isinstance(b, list):
                        self.assertEqual(len(a), len(b), f"{path}: length mismatch")
                        for i, (x, y) in enumerate(zip(a, b)):
                            _assert_close(x, y, f"{path}[{i}]")
                    else:
                        self.assertEqual(a, b, path)

                for key in BUDGET_KEYS_IN_ARTIFACT:
                    _assert_close(stored[key], fresh[key], key)
                self.assertEqual(stored["warnings"], list(fresh_result.warnings))
                _assert_close(stored["result"], fresh_result.summary, "result")
                self.assertEqual(example["warnings"], list(fresh_result.warnings))
                self.assertEqual(stored["status"], "RESEARCH_ONLY_NOT_RELEASED")
                self.assertEqual(stored["tool_version"], "0.1.6")
                expected_status = (
                    "computed_extrapolation" if fresh_result.extrapolation else "computed_in_domain"
                )
                self.assertEqual(example["status"], expected_status)
                self.assertEqual(example["expected_status"], expected_status)
                self.assertTrue(example["outcome_matches_expectation"])
                # Shared top-level sections must match the freshly recomputed payload.
                self.assertEqual(shared["disclaimer"], fresh["disclaimer"])
                self.assertEqual(shared["units"], fresh["units"])
                self.assertEqual(shared["assumptions"], fresh["assumptions"])
                self.assertEqual(shared["exclusions"], fresh["exclusions"])
                self.assertEqual(shared["limitations"], fresh["limitations"])
                # Every computed example must carry at least one warning and the scope notice.
                self.assertTrue(stored["warnings"])
                self.assertTrue(any(w.startswith("scope:") for w in stored["warnings"]))
                core = stored["core"]
                self.assertIn(core["verification_status"], ALLOWED_VERIFICATION_STATUSES)
                self.assertTrue(core["source_url"].startswith("https://"))
                self.assertEqual(core["record_id"], "tdk_pc95_100c")
                self.assertEqual(stored["provenance"]["core"], core["provenance"])
                self.assertEqual(stored["provenance"]["core_dataset"]["record_id"], core["record_id"])
                self.assertEqual(stored["provenance"]["copper_foil"]["module"], "planarmag.solvers.dowell.engine")
                self.assertEqual(stored["source_tiers"]["copper_foil"], "L1")
                self.assertEqual(stored["source_tiers"]["core"], "L0")
                self.assertEqual(stored["copper_foil"]["rho_ohm_m"], copper_resistivity(example["spec"]["temperature_c"]))
                # Core statistic must equal the current core_materials call.
                core_raw = steinmetz_loss_density(
                    example["spec"]["core_material"],
                    example["spec"]["frequency_hz"],
                    example["spec"]["core_b_pk_t"],
                    example["spec"]["temperature_c"],
                    record_id=example["spec"]["core_record_id"],
                    manufacturer=example["spec"]["core_manufacturer"],
                    allow_extrapolation=example["spec"]["allow_extrapolation"],
                )
                self.assertEqual(core["pv_w_m3"], core_raw["pv_w_m3"])
                self.assertEqual(core["warnings"], core_raw["warnings"])
                self.assertEqual(core["extrapolation"], core_raw["extrapolation"])
                self.assertEqual(core["extrapolation_reasons"], core_raw["extrapolation_reasons"])
        self.assertEqual(ARTIFACT_JSON.read_bytes(), before_json)
        self.assertEqual(ARTIFACT_MD.read_bytes(), before_md)
        self.assertEqual(DATASET_PATH.read_bytes(), before_dataset)

    def test_rejected_examples_raise_the_recorded_value_error(self) -> None:
        rejected = [example for example in self.examples if example["status"] == "rejected"]
        self.assertGreaterEqual(len(rejected), 2)
        for example in rejected:
            with self.subTest(example=example["example_id"]):
                self.assertEqual(example["expected_status"], "rejected")
                self.assertEqual(example["budget"], None)
                self.assertEqual(example["error_type"], "ValueError")
                self.assertIsInstance(example["error_message"], str)
                self.assertTrue(example["error_message"].strip())
                self.assertIn(example["error_message"], example["warnings"][0])
                self.assertEqual(set(example["spec"]), set(SPEC_KEYS))
                kwargs = spec_to_kwargs(example["spec"])
                with self.assertRaises(ValueError) as ctx:
                    compute_loss_budget(**kwargs)
                self.assertEqual(str(ctx.exception), example["error_message"])
                self.assertEqual(type(ctx.exception).__name__, example["error_type"])
                if example["spec"]["temperature_c"] == 90.0:
                    self.assertIn("no temperature interpolation rule is declared", str(ctx.exception))
                if example["spec"]["frequency_hz"] == 400000.0:
                    self.assertIn("outside declared frequency range [100000, 300000] Hz", str(ctx.exception))
                if example["example_id"] == "invalid_via_count_rejected":
                    self.assertIn("n_vias must be an integer >= 1", str(ctx.exception))
                    # Even the explicit extrapolation flag cannot rescue a structural error.
                    kwargs["allow_extrapolation"] = True
                    with self.assertRaises(ValueError) as ctx2:
                        compute_loss_budget(**kwargs)
                    self.assertIn("n_vias must be an integer >= 1", str(ctx2.exception))

    def test_required_example_coverage(self) -> None:
        computed = [example for example in self.examples if example["status"] != "rejected"]
        rejected = [example for example in self.examples if example["status"] == "rejected"]
        in_domain = [example for example in computed if example["status"] == "computed_in_domain"]
        extrapolated = [example for example in computed if example["status"] == "computed_extrapolation"]
        self.assertGreaterEqual(len(in_domain), 2)
        self.assertGreaterEqual(len(extrapolated), 1)
        for example in in_domain:
            budget = example["budget"]
            self.assertFalse(budget["extrapolation"])
            self.assertFalse(budget["core"]["extrapolation"])
            self.assertEqual(budget["core"]["record_id"], "tdk_pc95_100c")
            self.assertEqual(example["spec"]["core_material"], "PC95")
            self.assertEqual(example["spec"]["core_b_pk_t"], 0.1)
            self.assertEqual(example["spec"]["frequency_hz"], 100000.0)
            self.assertEqual(example["spec"]["temperature_c"], 100.0)
            self.assertEqual(budget["core"]["pv_w_m3"], 37235.51206544377)
            self.assertTrue(any("TDK PC95 constants are manufacturer reference-fit values" in w for w in budget["warnings"]))
            self.assertEqual(budget["copper_foil"]["layer_count"], 4)
            self.assertEqual([layer["current_rms_a"] for layer in budget["copper_foil"]["layers"]], [10.0, 10.0, -10.0, -10.0])
            self.assertEqual(len(budget["via_groups"]), 1)
            self.assertEqual(budget["via_groups"][0]["n_vias"], 8)
            self.assertEqual(len(budget["copper_bars"]), 1)
            self.assertEqual(budget["copper_bars"][0]["n_bars"], 2)
            res = budget["result"]
            self.assertEqual(res["total_loss_w"], math.fsum([
                res["copper_foil_loss_w"], res["core_loss_w"], res["via_loss_w"], res["copper_bar_loss_w"]
            ]))
            self.assertEqual(res["input_power_w"], res["output_power_w"] + res["total_loss_w"])
            self.assertEqual(res["efficiency"], res["output_power_w"] / res["input_power_w"])
            self.assertAlmostEqual(sum(res["loss_shares_of_total"].values()), 1.0, places=12)

        thicknesses = {example["spec"]["foil_layers"][0]["thickness_m"] for example in in_domain}
        self.assertIn(70e-6, thicknesses)
        self.assertIn(0.5e-3, thicknesses)
        self.assertTrue(all(len({layer["thickness_m"] for layer in example["spec"]["foil_layers"]}) == 1 for example in in_domain))
        modes = {example["budget"]["result"]["output_mode"] for example in in_domain}
        self.assertEqual(modes, {"output_power_w", "voltage_times_current"})
        vi_example = next(example for example in in_domain if example["budget"]["result"]["output_mode"] == "voltage_times_current")
        self.assertEqual(vi_example["spec"]["output_voltage_v"] * vi_example["spec"]["output_current_a"], 200.0)

        # 70 um reference numbers in the artifact match the locked illustrative values.
        thin = next(example for example in in_domain if example["spec"]["foil_layers"][0]["thickness_m"] == 70e-6)
        self.assertAlmostEqual(thin["budget"]["result"]["total_loss_w"], 4.834770163019836, places=11)
        self.assertAlmostEqual(thin["budget"]["result"]["efficiency"], 0.9763967310863676, places=12)
        self.assertEqual(thin["budget"]["result"]["core_volume_m3"], 4.0e-5)

        # Rejection coverage: PC95 90 C, PC95 400 kHz without flag, and structural n_vias=0.
        self.assertTrue(any(example["spec"]["temperature_c"] == 90.0 for example in rejected))
        self.assertTrue(
            any(
                example["spec"]["frequency_hz"] == 400000.0
                and example["spec"]["allow_extrapolation"] is False
                for example in rejected
            )
        )
        self.assertTrue(
            any(example["example_id"] == "invalid_via_count_rejected" for example in rejected)
        )

        # Extrapolation coverage: 400 kHz with explicit flag, warnings & reasons preserved.
        self.assertTrue(
            any(
                example["spec"]["frequency_hz"] == 400000.0
                and example["spec"]["allow_extrapolation"] is True
                for example in extrapolated
            )
        )
        for example in extrapolated:
            budget = example["budget"]
            self.assertTrue(budget["extrapolation"])
            self.assertTrue(budget["core"]["extrapolation"])
            self.assertTrue(budget["core"]["extrapolation_reasons"])
            self.assertTrue(any(w.startswith("extrapolation:") for w in budget["warnings"]))
            self.assertEqual(example["spec"]["core_material"], "PC95")
            self.assertEqual(budget["core"]["record_id"], "tdk_pc95_100c")

    def test_markdown_artifact_matches_json_and_limitations(self) -> None:
        text = ARTIFACT_MD.read_text(encoding="utf-8")
        self.assertTrue(text.strip())
        self.assertLess(len(text.encode("utf-8")), MAX_JSON_BYTES)
        self.assertIn("NOT_RELEASED", text)
        self.assertIn(self.payload["disclaimer"], text)
        for heading in ("## Dataset and scope", "## Examples", "## Example details", "## Sources", "## Limitations", "## Reproduction"):
            self.assertIn(heading, text)
        for example in self.examples:
            self.assertIn(example["example_id"], text)
            if example["budget"] is not None:
                core = example["budget"]["core"]
                self.assertIn(core["record_id"], text)
                self.assertIn(core["source_url"], text)
                self.assertIn(core["verification_status"], text)
                self.assertIn(core["k_source"], text)
            else:
                self.assertIn(example["error_message"], text)
        for phrase in (
            "Illustrative assumptions only",
            "TDK PC95 constants are manufacturer reference-fit values",
            "extrapolation: frequency_hz",
            "no temperature interpolation rule is declared",
            "outside declared frequency range [100000, 300000] Hz",
            "n_vias must be an integer >= 1",
            "70 um = 7e-05 m",
            "100 kHz = 1e5 Hz",
            "PRIMARY_DATASHEET_READ",
        ):
            self.assertIn(phrase, text)
        for limitation in self.payload["limitations"]:
            self.assertIn(limitation, text)
        for example in self.examples:
            if example["budget"] is not None:
                result = example["budget"]["result"]
                self.assertIn(format(result["total_loss_w"], ".8g"), text)
        self.assertNotIn("C:\\Users\\", text)
        self.assertNotIn("C:/Users/", text)


if __name__ == "__main__":
    unittest.main()
