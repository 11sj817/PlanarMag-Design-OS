"""Tests for the V0.1.7 LLC FHA -> loss budget -> thermal coupling pipeline.

Covers the new analytical coupling module (``planarmag.analytical.system_budget``),
the CLI/artifact generator script, formula hand checks, exact recomputation
against the unchanged ``llc`` / ``loss_budget`` / ``thermal`` / ``core_materials``
modules, boundary/rejection behaviour and the generated example artifact.

Read-only with respect to main data: these tests never write the artifact,
dataset, structure JSON or old artifacts, and verify their bytes are unchanged.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity  # noqa: E402
from planarmag.analytical.core_materials import (  # noqa: E402
    load_steinmetz_records,
    steinmetz_loss_density,
)
from planarmag.analytical.llc import llc_fha_point, llc_fha_tank_parameters  # noqa: E402
from planarmag.analytical.loss_budget import (  # noqa: E402
    CopperBarSpec,
    FoilLayerSpec,
    ViaGroupSpec,
    compute_loss_budget,
)
from planarmag.analytical.system_budget import (  # noqa: E402
    ALLOWED_CURRENT_SOURCES,
    HARDWARE_STATUS,
    OPERATING_REGION_REJECTION,
    SYSTEM_BUDGET_ASSUMPTIONS,
    SYSTEM_BUDGET_LIMITATIONS,
    SYSTEM_BUDGET_STATUS,
    SYSTEM_BUDGET_TOOL_VERSION,
    build_budget_inputs_from_fha,
    evaluate_llc_fha_budget,
    evaluate_thermal_stack,
)
from planarmag.analytical.thermal import (  # noqa: E402
    plane_wall_thermal_resistance,
    temperature_rise_k,
    thermal_resistance_parallel,
    thermal_resistance_series,
    via_barrel_thermal_resistance,
)

ARTIFACT_JSON = ROOT / "artifacts" / "analytical" / "llc_fha_budget_examples_v017.json"
ARTIFACT_MD = ROOT / "artifacts" / "analytical" / "llc_fha_budget_examples_v017.md"
STRUCTURE_JSON = ROOT / "artifacts" / "plecs_llc16k_structure.json"
PLECS_LONG_V016 = ROOT / "artifacts" / "plecs_live" / "llc_sim_run_long_v016.json"
DATASET_PATH = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"
SCRIPT_PATH = ROOT / "scripts" / "run_llc_fha_budget_v017.py"
OLD_ARTIFACTS = (
    ROOT / "artifacts" / "analytical" / "llc_fha_examples_v016.json",
    ROOT / "artifacts" / "analytical" / "llc_fha_examples_v016.md",
    ROOT / "artifacts" / "analytical" / "loss_budget_examples_v016.json",
    ROOT / "artifacts" / "analytical" / "loss_budget_examples_v016.md",
    ROOT / "artifacts" / "analytical" / "thermal_examples_v016.json",
    ROOT / "artifacts" / "analytical" / "thermal_examples_v016.md",
)

DATASET_SHA256 = "42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553"
DATASET_SIZE_BYTES = 125341
DATASET_RECORD_COUNT = 41
MAX_OUTPUT_BYTES = 150 * 1024

_spec = importlib.util.spec_from_file_location("run_llc_fha_budget_v017_under_test", SCRIPT_PATH)
if _spec is None or _spec.loader is None:  # pragma: no cover - import failure guard
    raise AssertionError(f"cannot load script under test: {SCRIPT_PATH}")
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)

MAIN_DATA_FILES = (
    ARTIFACT_JSON,
    ARTIFACT_MD,
    STRUCTURE_JSON,
    PLECS_LONG_V016,
    DATASET_PATH,
    *OLD_ARTIFACTS,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant not allowed: {token!r}")


def load_strict_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)


def assert_deep_close(testcase: unittest.TestCase, stored: Any, fresh: Any, path: str = "root") -> None:
    if isinstance(stored, bool) or isinstance(fresh, bool):
        testcase.assertIs(stored, fresh, path)
    elif isinstance(stored, (int, float)) and isinstance(fresh, (int, float)):
        testcase.assertTrue(
            math.isfinite(float(stored)) and math.isfinite(float(fresh)),
            f"{path}: non-finite number ({stored!r}, {fresh!r})",
        )
        testcase.assertTrue(
            math.isclose(float(stored), float(fresh), rel_tol=1e-9, abs_tol=1e-12),
            f"{path}: {stored!r} != {fresh!r}",
        )
    elif isinstance(stored, dict) and isinstance(fresh, dict):
        testcase.assertEqual(set(stored), set(fresh), f"{path}: key mismatch")
        for key in stored:
            assert_deep_close(testcase, stored[key], fresh[key], f"{path}.{key}")
    elif isinstance(stored, list) and isinstance(fresh, list):
        testcase.assertEqual(len(stored), len(fresh), f"{path}: length mismatch")
        for index, (left, right) in enumerate(zip(stored, fresh)):
            assert_deep_close(testcase, left, right, f"{path}[{index}]")
    else:
        testcase.assertEqual(stored, fresh, path)


def iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_numbers(item)


def _llc_inputs(**overrides: Any) -> dict[str, Any]:
    llc = {
        "lr_h": 3.443879520879055e-06,
        "lm_h": 1.2238751426830944e-05,
        "cr_f": 3.3e-07,
        "turns_ratio": 2.2472258528184392,
        "vin_v": 48.0,
        "r_load_ohm": 1.425,
        "fsw_hz": 125000.0,
        "bridge_topology": "half_bridge",
        "rectifier_topology": "center_tapped",
    }
    llc.update(overrides)
    return llc


def _core_inputs(**overrides: Any) -> dict[str, Any]:
    core = {
        "material": "PC95",
        "b_pk_t": 0.1,
        "volume_m3": 4e-05,
        "temperature_c": 100.0,
        "record_id": None,
        "manufacturer": None,
        "allow_extrapolation": False,
    }
    core.update(overrides)
    return core


def _winding_inputs() -> dict[str, Any]:
    return {
        "foil_layers": [
            {
                "layer_id": "P1",
                "width_m": 0.01,
                "thickness_m": 7e-05,
                "length_m": 0.10,
                "current_rms_from": "resonant_current_rms_a",
                "current_sign": 1.0,
            },
            {
                "layer_id": "S1",
                "width_m": 0.01,
                "thickness_m": 7e-05,
                "length_m": 0.10,
                "current_rms_from": "resonant_current_rms_a",
                "current_sign": -1.0,
            },
        ],
        "via_groups": [
            {
                "group_id": "vias_p",
                "n_vias": 4,
                "finished_diameter_m": 0.0003,
                "plating_thickness_m": 2.5e-05,
                "barrel_length_m": 0.0016,
                "current_rms_from": "resonant_current_rms_a",
                "current_divisor": 1.0,
                "sharing_factor": 1.0,
            }
        ],
        "copper_bars": [
            {
                "bar_id": "bar_p",
                "n_bars": 2,
                "width_m": 0.01,
                "thickness_m": 0.0005,
                "length_m": 0.03,
                "current_rms_from": "resonant_current_rms_a",
                "current_divisor": 2.0,
            }
        ],
    }


def _thermal_inputs(**overrides: Any) -> dict[str, Any]:
    thermal = {
        "ambient_temperature_c": 25.0,
        "k_copper_w_m_k": 384.0,
        "k_copper_source": "test illustrative value (quoted in Fineline 2021), not a module default",
        "winding_to_ambient_plane_wall": {"length_m": 0.0016, "area_m2": 1.0e-04, "k_w_m_k": 0.30},
        "winding_to_ambient_vias": {
            "n_vias": 4,
            "finished_diameter_m": 0.0003,
            "plating_thickness_m": 2.5e-05,
            "length_m": 0.0016,
        },
        "winding_to_core_plane_wall": {"length_m": 0.0005, "area_m2": 1.0e-04, "k_w_m_k": 0.30},
        "core_to_ambient_plane_wall": {"length_m": 0.001, "area_m2": 2.0e-04, "k_w_m_k": 0.60},
    }
    thermal.update(overrides)
    return thermal


def _make_spec(
    scenario_id: str = "synthetic_nominal",
    *,
    llc: dict[str, Any] | None = None,
    core: dict[str, Any] | None = None,
    winding: dict[str, Any] | None = None,
    thermal: dict[str, Any] | None = None,
    require_inductive: bool = True,
    expected_status: str = "computed_in_domain",
) -> dict[str, Any]:
    return {
        "scenario_id": scenario_id,
        "description": "Synthetic unit-test scenario with explicit illustrative inputs; not LLC16K and not a design.",
        "expected_status": expected_status,
        "require_inductive": require_inductive,
        "llc": llc or _llc_inputs(),
        "core": core or _core_inputs(),
        "winding": winding or _winding_inputs(),
        "thermal": thermal or _thermal_inputs(),
        "source_refs": ["datasets/core_loss/steinmetz_parameters_v013.jsonl"],
    }


# ---------------------------------------------------------------------------
# Mapping tests
# ---------------------------------------------------------------------------


class TestFhaToBudgetMapping(unittest.TestCase):
    def test_mapping_uses_fha_currents_and_closes_window(self) -> None:
        fha = llc_fha_point(**_llc_inputs())
        mapped = build_budget_inputs_from_fha(fha.as_dict(), _winding_inputs())
        self.assertEqual(len(mapped["foil_layers"]), 2)
        self.assertIsInstance(mapped["foil_layers"][0], FoilLayerSpec)
        self.assertIsInstance(mapped["via_groups"][0], ViaGroupSpec)
        self.assertIsInstance(mapped["copper_bars"][0], CopperBarSpec)
        ir = fha.resonant_current_rms_a
        self.assertEqual(mapped["foil_layers"][0].current_rms_a, ir)
        self.assertEqual(mapped["foil_layers"][1].current_rms_a, -ir)
        self.assertEqual(mapped["via_groups"][0].total_current_rms_a, ir)
        self.assertEqual(mapped["copper_bars"][0].current_per_bar_rms_a, ir / 2.0)
        net_k = math.fsum(layer.current_rms_a / layer.width_m for layer in mapped["foil_layers"])
        self.assertEqual(net_k, 0.0)
        resolved = mapped["resolved"]
        self.assertEqual(resolved["foil_layers"][0]["current_rms_from"], "resonant_current_rms_a")
        self.assertEqual(resolved["foil_layers"][1]["current_sign"], -1.0)
        self.assertEqual(resolved["via_groups"][0]["total_current_rms_a"], ir)
        self.assertEqual(resolved["copper_bars"][0]["current_divisor"], 2.0)
        self.assertEqual(resolved["copper_bars"][0]["current_per_bar_rms_a"], ir / 2.0)

    def test_mapping_supports_every_declared_current_source(self) -> None:
        fha_dict = llc_fha_point(**_llc_inputs()).as_dict()
        for key in ALLOWED_CURRENT_SOURCES:
            with self.subTest(current_rms_from=key):
                winding = _winding_inputs()
                for layer in winding["foil_layers"]:
                    layer["current_rms_from"] = key
                winding["via_groups"][0]["current_rms_from"] = key
                winding["via_groups"][0]["current_divisor"] = 1.0
                winding["copper_bars"][0]["current_rms_from"] = key
                winding["copper_bars"][0]["current_divisor"] = 2.0
                mapped = build_budget_inputs_from_fha(fha_dict, winding)
                base = fha_dict[key]
                self.assertGreater(base, 0.0)
                self.assertEqual(mapped["foil_layers"][0].current_rms_a, base)
                self.assertEqual(mapped["foil_layers"][1].current_rms_a, -base)
                self.assertEqual(mapped["via_groups"][0].total_current_rms_a, base)
                self.assertEqual(mapped["copper_bars"][0].current_per_bar_rms_a, base / 2.0)

    def test_mapping_rejects_malformed_templates(self) -> None:
        fha_dict = llc_fha_point(**_llc_inputs()).as_dict()
        bad_variants = []
        winding = _winding_inputs()
        winding["foil_layers"][0]["current_rms_from"] = "not_an_fha_field"
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["foil_layers"][0]["unknown_key"] = 1
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["foil_layers"][0]["current_sign"] = 0.0
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["via_groups"][0]["current_divisor"] = 0.0
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["via_groups"][0]["sharing_factor"] = 0.5
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["via_groups"][0]["n_vias"] = 0
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["foil_layers"] = []
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["copper_bars"][0]["n_bars"] = 0
        bad_variants.append(winding)
        winding = _winding_inputs()
        winding["foil_layers"] = "not-a-list"
        bad_variants.append(winding)
        for variant in bad_variants:
            with self.subTest(variant=variant):
                with self.assertRaises(ValueError):
                    build_budget_inputs_from_fha(fha_dict, variant)


# ---------------------------------------------------------------------------
# End-to-end module consistency and hand formulas
# ---------------------------------------------------------------------------


class TestEndToEndRecomputeAndFormulas(unittest.TestCase):
    def test_independent_module_recompute_matches(self) -> None:
        spec = _make_spec()
        result = evaluate_llc_fha_budget(spec)
        self.assertEqual(result["status"], "computed_in_domain")
        self.assertIsNone(result["rejection_stage"])
        self.assertTrue(result["outcome_matches_expectation"])
        self.assertIsInstance(result["budget"], dict)
        self.assertIsInstance(result["thermal"], dict)
        self.assertTrue(all(bool(v) for k, v in result["checks"].items() if k != "foil_window_net_a_per_m"))

        fha = llc_fha_point(**spec["llc"])
        self.assertEqual(result["fha"], fha.as_dict())
        mapped = build_budget_inputs_from_fha(fha.as_dict(), spec["winding"])
        budget = compute_loss_budget(
            frequency_hz=fha.fsw_hz,
            temperature_c=spec["core"]["temperature_c"],
            core_material=spec["core"]["material"],
            core_b_pk_t=spec["core"]["b_pk_t"],
            core_volume_m3=spec["core"]["volume_m3"],
            foil_layers=mapped["foil_layers"],
            via_groups=mapped["via_groups"],
            copper_bars=mapped["copper_bars"],
            output_power_w=fha.output_power_w,
            core_record_id=spec["core"]["record_id"],
            core_manufacturer=spec["core"]["manufacturer"],
            allow_extrapolation=spec["core"]["allow_extrapolation"],
        )
        assert_deep_close(self, result["budget"], budget.as_dict())
        self.assertEqual(result["budget"]["warnings"], list(budget.warnings))
        self.assertEqual(result["resolved_loss_inputs"]["foil_layers"], mapped["resolved"]["foil_layers"])
        self.assertEqual(result["resolved_loss_inputs"]["via_groups"], mapped["resolved"]["via_groups"])
        self.assertEqual(result["resolved_loss_inputs"]["copper_bars"], mapped["resolved"]["copper_bars"])

        summary = budget.summary
        losses = {
            "copper_foil_w": summary["copper_foil_loss_w"],
            "via_w": summary["via_loss_w"],
            "copper_bar_w": summary["copper_bar_loss_w"],
            "winding_total_w": math.fsum(
                [summary["copper_foil_loss_w"], summary["via_loss_w"], summary["copper_bar_loss_w"]]
            ),
            "core_w": summary["core_loss_w"],
            "total_loss_w": summary["total_loss_w"],
        }
        thermal = evaluate_thermal_stack(
            losses, spec["thermal"], fixed_loss_temperature_c=spec["core"]["temperature_c"]
        )
        assert_deep_close(self, result["thermal"], thermal)
        self.assertEqual(result["inputs"]["llc"], spec["llc"])
        self.assertEqual(result["inputs"]["core"], spec["core"])
        # Budget warnings precede pipeline warnings; key mismatch notes must be present.
        for prefix in ("waveform mismatch:", "Dowell foil stack currents", "post-hoc efficiency:", "one-way thermal check:", "temperature consistency:"):
            self.assertTrue(any(item.startswith(prefix) for item in result["warnings"]), prefix)
        self.assertTrue(any(item.startswith("scope:") for item in result["warnings"]))

        # Spec must not be mutated by evaluation.
        before = copy.deepcopy(spec)
        evaluate_llc_fha_budget(spec)
        self.assertEqual(spec, before)

    def test_hand_formulas_for_loss_components(self) -> None:
        spec = _make_spec()
        result = evaluate_llc_fha_budget(spec)
        fha = result["fha"]
        budget = result["budget"]
        summary = budget["result"]
        rho = copper_resistivity(100.0)
        self.assertAlmostEqual(rho, 1.724e-08 * (1.0 + 3.93e-03 * 80.0), places=20)

        # Foil DC loss per layer: I^2 * rho(T) * L / (w * t); two identical layers.
        current = fha["resonant_current_rms_a"]
        layer_dc = current * current * rho * 0.10 / (0.01 * 7e-05)
        self.assertAlmostEqual(budget["copper_foil"]["p_dc_w"], 2.0 * layer_dc, places=14)
        self.assertGreaterEqual(budget["copper_foil"]["p_loss_w"], budget["copper_foil"]["p_dc_w"])
        self.assertAlmostEqual(
            budget["copper_foil"]["f_r_total"],
            budget["copper_foil"]["p_loss_w"] / budget["copper_foil"]["p_dc_w"],
            places=14,
        )
        # Foil stack loss is the sum of layer losses.
        self.assertAlmostEqual(
            budget["copper_foil"]["p_loss_w"],
            math.fsum(layer["p_total_w"] for layer in budget["copper_foil"]["layers"]),
            places=14,
        )

        # Core loss: explicit PC95 100 C row Steinmetz formula * V_core.
        records = {record["record_id"]: record for record in load_steinmetz_records()}
        row = records["tdk_pc95_100c"]
        pv_hand = row["k_value_SI_per_m3_Hz_T"] * (125000.0 ** row["alpha"]) * (0.1 ** row["beta"])
        self.assertAlmostEqual(budget["core"]["pv_w_m3"], pv_hand, delta=1e-9 * pv_hand)
        self.assertAlmostEqual(summary["core_loss_w"], pv_hand * 4e-05, delta=1e-9 * pv_hand * 4e-05)

        # Via barrel: A = pi*t*(d+t); R = rho*L/A; P = R*I^2/N (sharing_factor=1).
        via_area = math.pi * 2.5e-05 * (0.0003 + 2.5e-05)
        r_via = rho * 0.0016 / via_area
        p_via_hand = r_via * current * current / 4.0
        self.assertAlmostEqual(budget["via_groups"][0]["loss_w"], p_via_hand, delta=1e-12 * max(1.0, p_via_hand))
        self.assertAlmostEqual(budget["via_groups"][0]["single_via_resistance_ohm"], r_via, places=14)

        # Copper bar: R = rho*L/(w*t); P = n_bars * I_bar^2 * R_bar.
        r_bar = rho * 0.03 / (0.01 * 0.0005)
        p_bar_hand = 2.0 * ((current / 2.0) ** 2) * r_bar
        self.assertAlmostEqual(budget["copper_bars"][0]["loss_w"], p_bar_hand, delta=1e-12 * max(1.0, p_bar_hand))

        total_hand = math.fsum(
            [
                budget["copper_foil"]["p_loss_w"],
                summary["core_loss_w"],
                budget["via_groups"][0]["loss_w"],
                budget["copper_bars"][0]["loss_w"],
            ]
        )
        self.assertAlmostEqual(summary["total_loss_w"], total_hand, places=14)
        p_out = fha["output_power_w"]
        self.assertEqual(summary["output_power_w"], p_out)
        self.assertAlmostEqual(summary["efficiency"], p_out / (p_out + total_hand), places=14)
        self.assertAlmostEqual(summary["input_power_w"], p_out + total_hand, places=14)
        self.assertAlmostEqual(math.fsum(summary["loss_shares_of_total"].values()), 1.0, places=12)

    def test_fha_boundaries_scaling_and_core_flux_bounds(self) -> None:
        params = _llc_inputs()
        tank = llc_fha_tank_parameters(params["lr_h"], params["lm_h"], params["cr_f"])
        # At resonance: |H|=1, zero phase, Vo=Vin/(2n) for half bridge; still in PC95 domain.
        fr_spec = _make_spec(llc=_llc_inputs(fsw_hz=tank.fr_hz))
        res_fr = evaluate_llc_fha_budget(fr_spec)
        self.assertEqual(res_fr["status"], "computed_in_domain")
        fha_fr = res_fr["fha"]
        self.assertAlmostEqual(fha_fr["gain_magnitude"], 1.0, places=12)
        self.assertAlmostEqual(fha_fr["gain_phase_deg"], 0.0, places=9)
        self.assertAlmostEqual(
            fha_fr["output_voltage_v"], params["vin_v"] / (2.0 * params["turns_ratio"]), places=12
        )
        self.assertAlmostEqual(
            res_fr["budget"]["result"]["output_power_w"],
            fha_fr["output_voltage_v"] ** 2 / params["r_load_ohm"],
            places=12,
        )
        self.assertTrue(fha_fr["zvs_phase_criterion_satisfied"])
        self.assertGreater(res_fr["thermal"]["temperature_rise_k"]["winding"], 0.0)
        self.assertGreater(res_fr["thermal"]["temperature_rise_k"]["core"], 0.0)

        # Frequency scaling inside the PC95 [100, 300] kHz domain: P_core ~ f^alpha at fixed B/T.
        res_100 = evaluate_llc_fha_budget(_make_spec(llc=_llc_inputs(fsw_hz=100000.0)))
        res_125 = evaluate_llc_fha_budget(_make_spec())
        self.assertEqual(res_100["status"], "computed_in_domain")
        alpha = res_125["budget"]["core"]["alpha"]
        self.assertAlmostEqual(
            res_125["budget"]["result"]["core_loss_w"] / res_100["budget"]["result"]["core_loss_w"],
            1.25 ** alpha,
            places=12,
        )
        # Flux scaling inside [0.05, 0.2] T: P_core ~ B^beta.
        res_b05 = evaluate_llc_fha_budget(_make_spec(core=_core_inputs(b_pk_t=0.05)))
        self.assertEqual(res_b05["status"], "computed_in_domain")
        beta = res_125["budget"]["core"]["beta"]
        self.assertAlmostEqual(
            res_b05["budget"]["result"]["core_loss_w"] / res_125["budget"]["result"]["core_loss_w"],
            0.5 ** beta,
            places=12,
        )
        # Below the declared PC95 lower flux-density bound -> rejected, no budget/thermal.
        res_b04 = evaluate_llc_fha_budget(_make_spec(core=_core_inputs(b_pk_t=0.04), expected_status="rejected"))
        self.assertEqual(res_b04["status"], "rejected")
        self.assertEqual(res_b04["rejection_stage"], "core_domain")
        self.assertIn("below the declared calculation range minimum 0.05 T", res_b04["error_message"])
        self.assertIsNone(res_b04["budget"])
        self.assertIsNone(res_b04["thermal"])

    def test_thermal_power_coupling_identities(self) -> None:
        result = evaluate_llc_fha_budget(_make_spec())
        summary = result["budget"]["result"]
        thermal = result["thermal"]
        winding = math.fsum(
            [summary["copper_foil_loss_w"], summary["via_loss_w"], summary["copper_bar_loss_w"]]
        )
        self.assertAlmostEqual(thermal["power_injection_w"]["winding_node_w"], winding, places=14)
        self.assertEqual(thermal["power_injection_w"]["core_node_w"], summary["core_loss_w"])
        self.assertAlmostEqual(
            thermal["power_injection_w"]["total_w"], summary["total_loss_w"], places=14
        )
        self.assertAlmostEqual(
            thermal["network"]["boundary_heat_out_w"], summary["total_loss_w"], places=12
        )
        self.assertAlmostEqual(
            thermal["equivalent_thermal_resistance_k_per_w"] * summary["total_loss_w"],
            thermal["temperature_rise_k"]["winding"],
            places=12,
        )
        self.assertTrue(all(thermal["checks"].values()))


# ---------------------------------------------------------------------------
# Thermal hand-checks and boundaries
# ---------------------------------------------------------------------------


class TestThermalStack(unittest.TestCase):
    def test_thermal_network_matches_hand_solution(self) -> None:
        spec = _thermal_inputs()
        losses = {
            "copper_foil_w": 1.0,
            "via_w": 0.1,
            "copper_bar_w": 0.1,
            "winding_total_w": 1.2,
            "core_w": 2.4,
            "total_loss_w": 3.6,
        }
        result = evaluate_thermal_stack(losses, spec, fixed_loss_temperature_c=80.0)

        r_wall = 0.0016 / (0.30 * 1.0e-04)
        via_area = math.pi * 2.5e-05 * (0.0003 + 2.5e-05)
        r_via_single = 0.0016 / (384.0 * via_area)
        r_via_array = r_via_single / 4.0
        r_wa = 1.0 / (1.0 / r_wall + 1.0 / r_via_array)
        r_wc = 0.0005 / (0.30 * 1.0e-04)
        r_ca = 0.001 / (0.60 * 2.0e-04)
        r = result["resistances_k_per_w"]
        self.assertAlmostEqual(r["winding_to_ambient_plane_wall"], r_wall, places=12)
        self.assertAlmostEqual(r["via_barrel_single"], r_via_single, places=9)
        self.assertAlmostEqual(r["winding_to_ambient_via_array"], r_via_array, places=9)
        self.assertAlmostEqual(r["winding_to_ambient_parallel"], r_wa, places=10)
        self.assertAlmostEqual(r["winding_to_core"], r_wc, places=12)
        self.assertAlmostEqual(r["core_to_ambient"], r_ca, places=12)
        r_passive = 1.0 / (1.0 / r_wa + 1.0 / (r_wc + r_ca))
        self.assertAlmostEqual(r["winding_to_ambient_passive_equivalent_series_parallel"], r_passive, places=10)

        # Hand-solve the 2x2 linear system at node 0 (winding) and node 1 (core).
        ta = 25.0 + 273.15
        g_wa, g_wc, g_ca = 1.0 / r_wa, 1.0 / r_wc, 1.0 / r_ca
        p_w, p_c = 1.2, 2.4
        a11, a12 = g_wa + g_wc, -g_wc
        a21, a22 = -g_wc, g_wc + g_ca
        b1 = p_w + g_wa * ta
        b2 = p_c + g_ca * ta
        det = a11 * a22 - a12 * a21
        tw = (b1 * a22 - a12 * b2) / det
        tc = (a11 * b2 - b1 * a21) / det
        net = result["network"]
        self.assertAlmostEqual(net["node_temperatures_k"][0], tw, places=9)
        self.assertAlmostEqual(net["node_temperatures_k"][1], tc, places=9)
        self.assertEqual(net["node_temperatures_k"][2], ta)
        self.assertAlmostEqual(result["node_temperatures_c"]["winding"], tw - 273.15, places=9)
        self.assertAlmostEqual(result["temperature_rise_k"]["winding"], tw - ta, places=9)
        self.assertAlmostEqual(result["temperature_rise_k"]["core"], tc - ta, places=9)
        flows = [(tw - tc) / r_wc, (tw - ta) / r_wa, (tc - ta) / r_ca]
        for got, expected in zip(net["branch_heat_flows_w"], flows):
            self.assertAlmostEqual(got, expected, places=9)
        # Heat enters the ambient boundary only through edges 0-2 and 1-2: their sum equals total loss.
        self.assertAlmostEqual(net["branch_heat_flows_w"][1] + net["branch_heat_flows_w"][2], 3.6, places=12)
        self.assertAlmostEqual(net["boundary_heat_out_w"], 3.6, places=10)
        self.assertLess(net["energy_residual_w"], 1e-9)
        self.assertAlmostEqual(result["lumped_single_node_check"]["temperature_rise_k"], 3.6 * r_passive, places=10)
        self.assertAlmostEqual(result["equivalent_thermal_resistance_k_per_w"], (tw - ta) / 3.6, places=10)
        cmp_ = result["fixed_temperature_comparison"]
        self.assertAlmostEqual(cmp_["winding_delta_k"], (tw - 273.15) - 80.0, places=9)
        self.assertAlmostEqual(cmp_["core_delta_k"], (tc - 273.15) - 80.0, places=9)
        self.assertEqual(result["k_copper_source"], spec["k_copper_source"])
        self.assertTrue(all(result["checks"].values()))

    def test_thermal_boundaries_and_validation(self) -> None:
        spec = _thermal_inputs()
        # Zero winding loss, positive core loss: finite monotonic solution.
        core_only = {
            "winding_total_w": 0.0,
            "core_w": 2.0,
            "total_loss_w": 2.0,
        }
        res = evaluate_thermal_stack(core_only, spec, fixed_loss_temperature_c=100.0)
        self.assertIsNotNone(res["equivalent_thermal_resistance_k_per_w"])
        self.assertGreater(res["temperature_rise_k"]["core"], 0.0)
        self.assertAlmostEqual(res["power_injection_w"]["winding_node_w"], 0.0)
        # Zero total loss: all nodes at ambient, no equivalent resistance.
        zero = {"winding_total_w": 0.0, "core_w": 0.0, "total_loss_w": 0.0}
        res_zero = evaluate_thermal_stack(zero, spec, fixed_loss_temperature_c=25.0)
        self.assertIsNone(res_zero["equivalent_thermal_resistance_k_per_w"])
        for value in res_zero["node_temperatures_c"].values():
            self.assertAlmostEqual(value, 25.0, places=12)
        self.assertEqual(res_zero["lumped_single_node_check"]["temperature_rise_k"], 0.0)

        invalid_cases = [
            ({"winding_total_w": 1.0, "core_w": 1.0, "total_loss_w": 3.0}, spec, 100.0),
            ({"winding_total_w": -1.0, "core_w": 1.0, "total_loss_w": 0.0}, spec, 100.0),
            ({"winding_total_w": 1.0, "core_w": 1.0, "total_loss_w": 2.0}, _thermal_inputs(ambient_temperature_c=-300.0), 100.0),
            ({"winding_total_w": 1.0, "core_w": 1.0, "total_loss_w": 2.0}, _thermal_inputs(k_copper_w_m_k=0.0), 100.0),
            ({"winding_total_w": 1.0, "core_w": 1.0, "total_loss_w": 2.0}, _thermal_inputs(k_copper_w_m_k=float("nan")), 100.0),
            ({"winding_total_w": float("inf"), "core_w": 1.0, "total_loss_w": float("inf")}, spec, 100.0),
            ({"winding_total_w": True, "core_w": 1.0, "total_loss_w": 2.0}, spec, 100.0),
        ]
        bad_via = copy.deepcopy(spec)
        bad_via["winding_to_ambient_vias"]["n_vias"] = 0
        invalid_cases.append(({"winding_total_w": 1.0, "core_w": 1.0, "total_loss_w": 2.0}, bad_via, 100.0))
        bad_key = copy.deepcopy(spec)
        bad_key["unexpected"] = 1
        invalid_cases.append(({"winding_total_w": 1.0, "core_w": 1.0, "total_loss_w": 2.0}, bad_key, 100.0))
        missing = copy.deepcopy(spec)
        missing.pop("core_to_ambient_plane_wall")
        invalid_cases.append(({"winding_total_w": 1.0, "core_w": 1.0, "total_loss_w": 2.0}, missing, 100.0))
        for losses, thermal_spec, fixed_t in invalid_cases:
            with self.subTest(losses=losses, thermal_spec=thermal_spec):
                with self.assertRaises(ValueError):
                    evaluate_thermal_stack(losses, thermal_spec, fixed_loss_temperature_c=fixed_t)


# ---------------------------------------------------------------------------
# Rejections and warning paths
# ---------------------------------------------------------------------------


class TestRejectionsAndWarnings(unittest.TestCase):
    def test_out_of_domain_frequency_rejected_without_forced_calculation(self) -> None:
        spec = _make_spec(llc=_llc_inputs(fsw_hz=400000.0), expected_status="rejected")
        result = evaluate_llc_fha_budget(spec)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["rejection_stage"], "core_domain")
        self.assertEqual(result["error_type"], "ValueError")
        self.assertTrue(result["outcome_matches_expectation"])
        self.assertIsNone(result["budget"])
        self.assertIsNone(result["thermal"])
        self.assertEqual(result["fha"]["fsw_hz"], 400000.0)
        self.assertEqual(result["fha"]["operating_region"], "inductive")
        self.assertIn("outside declared frequency range [100000, 300000] Hz", result["error_message"])
        self.assertTrue(result["warnings"][0].startswith("rejected at core_domain: "))
        diag = result["core_domain_diagnostics"]
        self.assertEqual(diag["matched_count"], 0)
        self.assertEqual(diag["matched_record_ids"], [])
        pc95_100 = next(item for item in diag["material_specific_exclusions"] if item["record_id"] == "tdk_pc95_100c")
        self.assertTrue(any("outside declared frequency range [100000, 300000] Hz" in reason for reason in pc95_100["reasons"]))

        # The refusal is the unchanged old module's own ValueError, verbatim.
        fha = llc_fha_point(**spec["llc"])
        mapped = build_budget_inputs_from_fha(fha.as_dict(), spec["winding"])
        with self.assertRaises(ValueError) as ctx:
            compute_loss_budget(
                frequency_hz=fha.fsw_hz,
                temperature_c=100.0,
                core_material="PC95",
                core_b_pk_t=0.1,
                core_volume_m3=4e-05,
                foil_layers=mapped["foil_layers"],
                via_groups=mapped["via_groups"],
                copper_bars=mapped["copper_bars"],
                output_power_w=fha.output_power_w,
                allow_extrapolation=False,
            )
        self.assertEqual(str(ctx.exception), result["error_message"])

    def test_missing_discrete_temperature_rejected(self) -> None:
        spec = _make_spec(core=_core_inputs(temperature_c=90.0), expected_status="rejected")
        result = evaluate_llc_fha_budget(spec)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["rejection_stage"], "core_domain")
        self.assertIsNone(result["budget"])
        self.assertIsNone(result["thermal"])
        self.assertIn("no temperature interpolation rule is declared", result["error_message"])
        self.assertIn("stored discrete temperatures are [25, 60, 80, 100, 120, 140] C", result["error_message"])
        diag = result["core_domain_diagnostics"]
        self.assertEqual(diag["matched_count"], 0)
        self.assertEqual(len(diag["material_specific_exclusions"]), 6)
        self.assertEqual(
            {item["record_id"] for item in diag["material_specific_exclusions"]},
            {"tdk_pc95_25c", "tdk_pc95_60c", "tdk_pc95_80c", "tdk_pc95_100c", "tdk_pc95_120c", "tdk_pc95_140c"},
        )
        # allow_extrapolation=True without record_id still refuses to pick among discrete rows.
        spec_extrap = _make_spec(
            core=_core_inputs(temperature_c=90.0, allow_extrapolation=True),
            expected_status="rejected",
        )
        result_extrap = evaluate_llc_fha_budget(spec_extrap)
        self.assertEqual(result_extrap["status"], "rejected")
        self.assertEqual(result_extrap["rejection_stage"], "core_domain")
        self.assertIn("allow_extrapolation=True without record_id does not choose among records", result_extrap["error_message"])

    def test_capacitive_region_rejected_by_default_and_computed_when_overridden(self) -> None:
        llc_heavy = _llc_inputs(r_load_ohm=0.5)
        spec = _make_spec(llc=llc_heavy, expected_status="rejected")
        result = evaluate_llc_fha_budget(spec)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["rejection_stage"], "fha_operating_region")
        self.assertEqual(result["error_type"], OPERATING_REGION_REJECTION)
        self.assertEqual(result["fha"]["operating_region"], "capacitive")
        self.assertFalse(result["fha"]["zvs_phase_criterion_satisfied"])
        self.assertIsNone(result["budget"])
        self.assertIsNone(result["thermal"])
        self.assertEqual(result["core_domain_diagnostics"]["matched_count"], 1)
        self.assertIn("capacitive", result["error_message"])
        self.assertIn("inductive ZVS phase criterion is not satisfied", result["error_message"])
        self.assertTrue(result["warnings"][0].startswith("rejected at fha_operating_region: "))

        # Explicit override computes, with the still-in-domain core record, and warns.
        override = _make_spec(
            llc=llc_heavy, require_inductive=False, expected_status="computed_in_domain"
        )
        computed = evaluate_llc_fha_budget(override)
        self.assertEqual(computed["status"], "computed_in_domain")
        self.assertIsNotNone(computed["budget"])
        self.assertIsNotNone(computed["thermal"])
        self.assertEqual(computed["budget"]["core"]["record_id"], "tdk_pc95_100c")
        self.assertTrue(any("require_inductive=False" in item and "capacitive" in item for item in computed["warnings"]))
        self.assertTrue(all(bool(v) for k, v in computed["checks"].items() if k != "foil_window_net_a_per_m"))

    def test_extrapolation_flag_produces_flagged_warning_path(self) -> None:
        spec = _make_spec(
            llc=_llc_inputs(fsw_hz=400000.0),
            core=_core_inputs(allow_extrapolation=True),
            thermal=_thermal_inputs(ambient_temperature_c=120.0),
            expected_status="computed_extrapolation",
        )
        result = evaluate_llc_fha_budget(spec)
        self.assertEqual(result["status"], "computed_extrapolation")
        self.assertTrue(result["outcome_matches_expectation"])
        self.assertIsNone(result["rejection_stage"])
        budget = result["budget"]
        self.assertTrue(budget["extrapolation"])
        self.assertTrue(budget["core"]["extrapolation"])
        self.assertTrue(budget["core"]["extrapolation_reasons"])
        self.assertEqual(budget["core"]["record_id"], "tdk_pc95_100c")
        self.assertTrue(any(item.startswith("extrapolation:") for item in budget["warnings"]))
        self.assertTrue(any(item.startswith("extrapolation: budget was computed with allow_extrapolation=True") for item in result["warnings"]))
        self.assertEqual(result["core_domain_diagnostics"]["matched_count"], 0)
        self.assertIsNotNone(result["thermal"])
        # The extrapolated 400 kHz thermal estimate exceeds the 200 C copper bound -> warned.
        self.assertGreater(result["thermal"]["node_temperatures_c"]["core"], 200.0)
        self.assertTrue(
            any("outside the copper implementation temperature bound [-40, 200] C" in item for item in result["warnings"])
        )
        self.assertTrue(all(bool(v) for k, v in result["checks"].items() if k != "foil_window_net_a_per_m"))

    def test_unclosed_foil_window_is_captured_as_loss_budget_validation_rejection(self) -> None:
        winding = _winding_inputs()
        winding["foil_layers"][1]["width_m"] = 0.005  # net I/width no longer closes
        spec = _make_spec(winding=winding, expected_status="rejected")
        result = evaluate_llc_fha_budget(spec)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["rejection_stage"], "loss_budget_validation")
        self.assertEqual(result["error_type"], "ValueError")
        self.assertIn("do not close the 1-D magnetic window", result["error_message"])
        self.assertIsNone(result["budget"])
        self.assertIsNone(result["thermal"])
        # The core record itself matched, so the refusal came from the loss_budget validation.
        self.assertEqual(result["core_domain_diagnostics"]["matched_count"], 1)
        with self.assertRaises(ValueError) as ctx:
            compute_loss_budget(
                frequency_hz=125000.0,
                temperature_c=100.0,
                core_material="PC95",
                core_b_pk_t=0.1,
                core_volume_m3=4e-05,
                foil_layers=[
                    FoilLayerSpec("P1", 0.01, 7e-05, 0.10, 4.804089481299055),
                    FoilLayerSpec("S1", 0.005, 7e-05, 0.10, -4.804089481299055),
                ],
                output_power_w=98.39,
            )
        self.assertIn("do not close the 1-D magnetic window", str(ctx.exception))

    def test_malformed_specs_raise_value_error(self) -> None:
        base = _make_spec()
        mutations: list[dict[str, Any]] = []

        for key in ("scenario_id", "description", "llc", "core", "winding", "thermal"):
            mutated = copy.deepcopy(base)
            mutated.pop(key)
            mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["scenario_id"] = "   "
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["llc"]["lr_h"] = -1e-6
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["llc"]["fsw_hz"] = 0.0
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["llc"]["bogus_key"] = 1.0
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["core"]["b_pk_t"] = -0.1
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["core"]["volume_m3"] = 0.0
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["core"]["allow_extrapolation"] = "yes"
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["require_inductive"] = "yes"
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["source_refs"] = "not-a-list"
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["expected_status"] = 5
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["winding"]["foil_layers"] = []
        mutations.append(mutated)
        mutated = copy.deepcopy(base)
        mutated["thermal"]["ambient_temperature_c"] = "hot"
        mutations.append(mutated)
        for index, mutated in enumerate(mutations):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    evaluate_llc_fha_budget(mutated)


# ---------------------------------------------------------------------------
# Generated artifact tests
# ---------------------------------------------------------------------------


class TestV017Artifact(unittest.TestCase):
    payload: dict[str, Any]
    scenarios: list[dict[str, Any]]
    by_id: dict[str, dict[str, Any]]
    records: list[dict[str, Any]]
    record_by_id: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        for path in (ARTIFACT_JSON, ARTIFACT_MD, STRUCTURE_JSON, PLECS_LONG_V016, DATASET_PATH, *OLD_ARTIFACTS):
            if not path.is_file():
                raise AssertionError(f"required file missing: {path}")
        cls.payload = load_strict_json(ARTIFACT_JSON)
        cls.scenarios = cls.payload["scenarios"]
        cls.by_id = {scenario["scenario_id"]: scenario for scenario in cls.scenarios}
        cls.records = load_steinmetz_records()
        cls.record_by_id = {record["record_id"]: record for record in cls.records}

    def _resolved_spec(self, scenario: dict[str, Any]) -> dict[str, Any]:
        return script.resolve_scenario_spec(scenario["spec"], self.payload["shared_illustrative_setup"])

    def test_structure_metadata_sizes_and_no_absolute_paths(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, MAX_OUTPUT_BYTES)
        self.assertLess(ARTIFACT_MD.stat().st_size, MAX_OUTPUT_BYTES)
        payload = self.payload
        for key in (
            "schema_version",
            "artifact",
            "artifact_markdown",
            "module",
            "tool_version",
            "status",
            "hardware_status",
            "generated_on",
            "disclaimer",
            "plecs_relationship",
            "structure_parameter_relation",
            "dataset",
            "artifact_view",
            "shared_illustrative_setup",
            "formulas",
            "units",
            "assumptions",
            "limitations",
            "summary",
            "scenarios",
            "sources",
            "reproduction",
        ):
            self.assertIn(key, payload)
        self.assertEqual(payload["schema_version"], "llc_fha_budget_examples_v017")
        self.assertEqual(payload["artifact"], "artifacts/analytical/llc_fha_budget_examples_v017.json")
        self.assertEqual(payload["artifact_markdown"], "artifacts/analytical/llc_fha_budget_examples_v017.md")
        self.assertEqual(payload["module"], "planarmag.analytical.system_budget")
        self.assertEqual(payload["tool_version"], "0.1.7")
        self.assertEqual(payload["tool_version"], SYSTEM_BUDGET_TOOL_VERSION)
        self.assertEqual(payload["status"], SYSTEM_BUDGET_STATUS)
        self.assertEqual(payload["status"], "RESEARCH_ONLY_NOT_RELEASED")
        self.assertEqual(payload["hardware_status"], HARDWARE_STATUS)
        self.assertEqual(payload["hardware_status"], "NOT_RELEASED")
        self.assertIn("NOT_RELEASED", payload["disclaimer"])
        self.assertIn("NOT a PLECS waveform reproduction", payload["disclaimer"])
        self.assertRegex(payload["generated_on"], r"^\d{4}-\d{2}-\d{2}$")
        for number in iter_numbers(payload):
            self.assertTrue(math.isfinite(number), f"non-finite number in artifact: {number!r}")
        self.assertGreaterEqual(len(payload["limitations"]), len(SYSTEM_BUDGET_LIMITATIONS))
        self.assertGreaterEqual(len(payload["assumptions"]), len(SYSTEM_BUDGET_ASSUMPTIONS))
        self.assertEqual(payload["limitations"], list(SYSTEM_BUDGET_LIMITATIONS))
        self.assertTrue(any("NOT_RELEASED" in item for item in payload["limitations"]))
        for key in (
            "lr_h",
            "fsw_hz",
            "current_rms_a",
            "b_pk_t",
            "temperature_c",
            "volume_m3",
            "power_w",
            "thermal_resistance_k_per_w",
            "temperature_rise_k",
            "efficiency",
        ):
            self.assertIn(key, payload["units"])

        # Dataset provenance matches the real read-only dataset.
        raw_dataset = DATASET_PATH.read_bytes()
        self.assertEqual(len(raw_dataset), DATASET_SIZE_BYTES)
        self.assertEqual(hashlib.sha256(raw_dataset).hexdigest(), DATASET_SHA256)
        self.assertEqual(len(self.records), DATASET_RECORD_COUNT)
        dataset = payload["dataset"]
        self.assertEqual(dataset["path"], "datasets/core_loss/steinmetz_parameters_v013.jsonl")
        self.assertEqual(dataset["sha256"], DATASET_SHA256)
        self.assertEqual(dataset["size_bytes"], DATASET_SIZE_BYTES)
        self.assertEqual(dataset["record_count"], DATASET_RECORD_COUNT)
        self.assertEqual(dataset["used_record_ids"], ["tdk_pc95_100c"])
        row = self.record_by_id["tdk_pc95_100c"]
        pc = dataset["pc95_used_row"]
        self.assertEqual(pc["record_id"], "tdk_pc95_100c")
        self.assertEqual(pc["material"], "PC95")
        self.assertEqual(pc["temp_c"], row["temp_c"])
        self.assertEqual(pc["f_min_hz"], row["f_min_hz"])
        self.assertEqual(pc["f_max_hz"], row["f_max_hz"])
        self.assertEqual(pc["b_max_t"], row["b_max_t"])
        self.assertEqual(pc["calculation_range_b_t"], row["calculation_range_b_t"])
        self.assertEqual(pc["verification_status"], row["verification_status"])
        self.assertEqual((pc["temp_c"], pc["f_min_hz"], pc["f_max_hz"], pc["calculation_range_b_t"]), (100.0, 100000.0, 300000.0, [0.05, 0.2]))

        # Structure JSON provenance matches the real read-only static parse.
        raw_structure = STRUCTURE_JSON.read_bytes()
        rel = payload["structure_parameter_relation"]
        self.assertEqual(rel["source_artifact"], "artifacts/plecs_llc16k_structure.json")
        self.assertEqual(rel["source_sha256"], hashlib.sha256(raw_structure).hexdigest())
        self.assertEqual(rel["source_schema_version"], "plecs_llc16k_structure_v013")
        self.assertEqual(rel["source_flags"], {"read_only": True, "executed": False, "simulation_executed": False, "model_modified": False})
        structure_doc = json.loads(raw_structure.decode("utf-8"))
        self.assertIs(structure_doc["read_only"], True)
        self.assertIs(structure_doc["executed"], False)
        self.assertIs(structure_doc["simulation_executed"], False)
        resolved = structure_doc["initialization"]["resolved_values"]
        values = rel["extracted_values"]
        self.assertEqual(values["V_DC_v"], 48.0)
        self.assertEqual(values["R_o_ohm"], 1.425)
        self.assertEqual(values["fSeed_hz"], 125000.0)
        self.assertEqual(values["Cr_f"], resolved["C_r"])
        self.assertEqual(values["Lm_h"], resolved["Lmag3"])
        self.assertEqual(values["Lr_h"], resolved["L_ext"] + resolved["Lp3"] + resolved["L_stray"])
        self.assertEqual(values["na3_primary_to_secondary_ratio"], resolved["na3"])
        self.assertTrue(all(rel["cross_checks"].values()))

        # PLECS relationship: static structure input only; the 600 s attempt failed with no waveforms.
        pr = payload["plecs_relationship"]
        self.assertIs(pr["plecs_invoked_by_this_pipeline"], False)
        self.assertIs(pr["simulation_used_for_this_artifact"], False)
        self.assertIs(pr["experimental_data_used"], False)
        self.assertEqual(pr["source_structure_artifact"], "artifacts/plecs_llc16k_structure.json")
        self.assertEqual(pr["v016_long_attempt_reference"], "artifacts/plecs_live/llc_sim_run_long_v016.json")
        obs = pr["v016_long_attempt_observed"]
        long_doc = json.loads(PLECS_LONG_V016.read_text(encoding="utf-8"))
        self.assertEqual(obs["status"], "FAILED")
        self.assertEqual(obs["status"], long_doc["status"])
        self.assertIs(obs["live_simulation_executed"], False)
        self.assertIs(obs["simulation_result_received"], False)
        self.assertIs(obs["waveforms_available"], False)
        self.assertEqual(obs["wall_elapsed_s"], long_doc["execution"]["wall_elapsed_s"])
        self.assertEqual(obs["fault"], long_doc["execution"]["error"].strip())
        self.assertIn("-34000", obs["fault"])
        self.assertIn("600 seconds", obs["fault"])
        self.assertIn("600", pr["relationship"])
        self.assertIn("-34000", pr["relationship"])
        self.assertIn("no waveforms", pr["relationship"])
        self.assertIn("no comparison against, reproduction of, or validation of PLECS results", pr["relationship"])
        self.assertIn("simulation_executed=false", pr["relationship"])

        # No absolute host paths anywhere in JSON or Markdown.
        json_text = ARTIFACT_JSON.read_text(encoding="utf-8")
        md_text = ARTIFACT_MD.read_text(encoding="utf-8")
        markers = ("C:\\", "C:/", "/Users/", "Users\\", str(ROOT), "D:\\", "Desktop", "19863")
        for marker in markers:
            self.assertNotIn(marker, json_text)
            self.assertNotIn(marker, md_text)

    def test_summary_and_scenario_coverage(self) -> None:
        payload = self.payload
        scenarios = self.scenarios
        counts: dict[str, int] = {}
        for scenario in scenarios:
            counts[scenario["status"]] = counts.get(scenario["status"], 0) + 1
        summary = payload["summary"]
        self.assertEqual(summary["total"], len(scenarios))
        self.assertEqual(summary["computed_in_domain"], counts.get("computed_in_domain", 0))
        self.assertEqual(summary["computed_extrapolation"], counts.get("computed_extrapolation", 0))
        self.assertEqual(summary["rejected"], counts.get("rejected", 0))
        self.assertTrue(summary["all_outcomes_match_expectations"])
        self.assertIs(summary["plecs_or_solver_results_used"], False)
        self.assertGreaterEqual(len(scenarios), 2)
        self.assertGreaterEqual(counts.get("computed_in_domain", 0), 1)
        self.assertGreaterEqual(counts.get("computed_extrapolation", 0), 1)
        self.assertGreaterEqual(counts.get("rejected", 0), 2)
        self.assertEqual(len({scenario["scenario_id"] for scenario in scenarios}), len(scenarios))
        for scenario in scenarios:
            self.assertTrue(scenario["outcome_matches_expectation"], scenario["scenario_id"])
            self.assertEqual(scenario["status"], scenario["expected_status"])
            self.assertTrue(scenario["spec"]["description"])
            self.assertTrue(scenario["spec"]["source_refs"])
            self.assertEqual(scenario["spec"]["winding_template_ref"], script.WINDING_TEMPLATE_REF)
            self.assertEqual(scenario["spec"]["thermal_template_ref"], script.THERMAL_TEMPLATE_REF)

        nominal = self.by_id.get("llc16k_125khz_pc95_100c_100mt_illustrative")
        self.assertIsNotNone(nominal)
        self.assertEqual(nominal["status"], "computed_in_domain")
        self.assertEqual(nominal["fha"]["fsw_hz"], 125000.0)
        self.assertIn("400khz", " ".join(self.by_id))
        self.assertTrue(any("out_of_core_frequency_rejected" in key for key in self.by_id))
        self.assertTrue(any("temperature_missing_rejected" in key for key in self.by_id))
        self.assertTrue(any("capacitive_rejected" in key for key in self.by_id))
        self.assertTrue(any("extrapolated_warning" in key for key in self.by_id))
        self.assertEqual(summary["rejection_stages"], {"core_domain": 2, "fha_operating_region": 1})
        self.assertEqual(summary["nominal_scenario_id"], nominal["scenario_id"])
        self.assertEqual(summary["nominal_total_loss_w"], nominal["budget"]["result"]["total_loss_w"])
        self.assertEqual(summary["nominal_winding_temperature_c"], nominal["thermal"]["node_temperatures_c"]["winding"])
        # Each scenario has a non-empty spec for the four input domains + source refs.
        shared = payload["shared_illustrative_setup"]
        self.assertEqual(len(shared["winding_template"]["foil_layers"]), 4)
        self.assertEqual(len(shared["winding_template"]["via_groups"]), 2)
        self.assertEqual(len(shared["winding_template"]["copper_bars"]), 2)
        self.assertIn("thermal_template", shared)
        self.assertTrue(shared["notes"])

    def test_scenarios_recompute_from_stored_spec(self) -> None:
        payload = self.payload
        for scenario in self.scenarios:
            with self.subTest(scenario=scenario["scenario_id"]):
                resolved = self._resolved_spec(scenario)
                fresh = evaluate_llc_fha_budget(resolved)
                fresh_view = script.artifact_result_view(fresh)
                stored_view = {key: value for key, value in scenario.items() if key != "spec"}
                self.assertEqual(set(stored_view), set(fresh_view))
                assert_deep_close(self, stored_view, fresh_view, scenario["scenario_id"])
                if scenario["status"] == "rejected":
                    self.assertEqual(fresh["status"], "rejected")
                    self.assertEqual(fresh["budget"], None)
                    self.assertEqual(fresh["thermal"], None)
                    self.assertTrue(fresh["outcome_matches_expectation"])
                else:
                    self.assertEqual(fresh["status"], scenario["status"])
                    self.assertIsNotNone(fresh["budget"])
                    self.assertIsNotNone(fresh["thermal"])

    def test_stored_budgets_match_direct_old_module_calls(self) -> None:
        payload = self.payload
        omitted = set(script.BUDGET_OMITTED_TOP_KEYS)
        computed = [scenario for scenario in self.scenarios if scenario["status"] != "rejected"]
        self.assertGreaterEqual(len(computed), 2)
        for scenario in computed:
            with self.subTest(scenario=scenario["scenario_id"]):
                spec = self._resolved_spec(scenario)
                fha = llc_fha_point(**spec["llc"])
                assert_deep_close(self, scenario["fha"], fha.as_dict(), f"{scenario['scenario_id']}.fha")
                for key in ("resonant_current_rms_a", "magnetizing_current_rms_a", "ac_load_branch_current_rms_a", "secondary_current_rms_a", "secondary_winding_current_rms_a", "output_voltage_v", "output_power_w", "gain_magnitude"):
                    self.assertAlmostEqual(scenario["fha_summary"][key], fha.as_dict()[key], places=10)

                mapped = build_budget_inputs_from_fha(fha.as_dict(), spec["winding"])
                self.assertEqual(len(mapped["foil_layers"]), 4)
                self.assertEqual(
                    [layer.current_rms_a for layer in mapped["foil_layers"]],
                    [fha.resonant_current_rms_a, -fha.resonant_current_rms_a, -fha.resonant_current_rms_a, fha.resonant_current_rms_a],
                )
                self.assertEqual(mapped["foil_layers"][0].width_m, mapped["foil_layers"][1].width_m)
                self.assertEqual(
                    math.fsum(layer.current_rms_a / layer.width_m for layer in mapped["foil_layers"]),
                    0.0,
                )
                core = spec["core"]
                budget = compute_loss_budget(
                    frequency_hz=fha.fsw_hz,
                    temperature_c=core["temperature_c"],
                    core_material=core["material"],
                    core_b_pk_t=core["b_pk_t"],
                    core_volume_m3=core["volume_m3"],
                    foil_layers=mapped["foil_layers"],
                    via_groups=mapped["via_groups"],
                    copper_bars=mapped["copper_bars"],
                    output_power_w=fha.output_power_w,
                    core_record_id=core["record_id"],
                    core_manufacturer=core["manufacturer"],
                    allow_extrapolation=core["allow_extrapolation"],
                )
                fresh_budget = budget.as_dict()
                stored_budget = scenario["budget"]
                self.assertEqual(set(stored_budget), set(fresh_budget) - omitted)
                for key in script.BUDGET_OMITTED_TOP_KEYS:
                    self.assertNotIn(key, stored_budget)
                for key, value in stored_budget.items():
                    if key == "provenance":
                        self.assertNotIn("core", value)
                        self.assertIn("core_provenance_note", value)
                        stored_prov = {k: v for k, v in value.items() if k != "core_provenance_note"}
                        fresh_prov = {k: v for k, v in fresh_budget["provenance"].items() if k != "core"}
                        assert_deep_close(self, stored_prov, fresh_prov, "provenance")
                        assert_deep_close(self, fresh_budget["provenance"]["core"], fresh_budget["core"]["provenance"], "provenance.core")
                    else:
                        assert_deep_close(self, value, fresh_budget[key], key)
                self.assertEqual(stored_budget["warnings"], list(budget.warnings))
                self.assertEqual(stored_budget["status"], "RESEARCH_ONLY_NOT_RELEASED")
                self.assertEqual(stored_budget["tool_version"], "0.1.6")
                self.assertEqual(stored_budget["extrapolation"], budget.extrapolation)
                self.assertEqual(stored_budget["extrapolation"], scenario["status"] == "computed_extrapolation")
                self.assertTrue(any(item.startswith("scope:") for item in stored_budget["warnings"]))
                self.assertEqual(stored_budget["provenance"]["core_dataset"]["record_id"], stored_budget["core"]["record_id"])
                self.assertEqual(stored_budget["copper_foil"]["rho_ohm_m"], copper_resistivity(spec["core"]["temperature_c"]))

                core_raw = steinmetz_loss_density(
                    core["material"],
                    fha.fsw_hz,
                    core["b_pk_t"],
                    core["temperature_c"],
                    record_id=core["record_id"],
                    manufacturer=core["manufacturer"],
                    allow_extrapolation=core["allow_extrapolation"],
                )
                self.assertEqual(stored_budget["core"]["pv_w_m3"], core_raw["pv_w_m3"])
                self.assertEqual(stored_budget["core"]["warnings"], core_raw["warnings"])
                self.assertEqual(stored_budget["core"]["record_id"], core_raw["record_id"])
                self.assertEqual(stored_budget["core"]["extrapolation"], core_raw["extrapolation"])
                self.assertEqual(stored_budget["core"]["extrapolation_reasons"], core_raw["extrapolation_reasons"])
                self.assertEqual(stored_budget["core"]["p_core_w"], core_raw["pv_w_m3"] * core["volume_m3"])
                self.assertAlmostEqual(stored_budget["result"]["output_power_w"], fha.output_power_w, places=10)

                summary = stored_budget["result"]
                self.assertEqual(
                    summary["total_loss_w"],
                    math.fsum(
                        [
                            summary["copper_foil_loss_w"],
                            summary["core_loss_w"],
                            summary["via_loss_w"],
                            summary["copper_bar_loss_w"],
                        ]
                    ),
                )
                self.assertEqual(summary["input_power_w"], summary["output_power_w"] + summary["total_loss_w"])
                self.assertEqual(summary["efficiency"], summary["output_power_w"] / summary["input_power_w"])
                self.assertAlmostEqual(math.fsum(summary["loss_shares_of_total"].values()), 1.0, places=12)

                # Thermal: directly recompute with explicit losses and the old thermal module.
                losses = {
                    "copper_foil_w": summary["copper_foil_loss_w"],
                    "via_w": summary["via_loss_w"],
                    "copper_bar_w": summary["copper_bar_loss_w"],
                    "winding_total_w": math.fsum(
                        [summary["copper_foil_loss_w"], summary["via_loss_w"], summary["copper_bar_loss_w"]]
                    ),
                    "core_w": summary["core_loss_w"],
                    "total_loss_w": summary["total_loss_w"],
                }
                thermal = evaluate_thermal_stack(
                    losses, spec["thermal"], fixed_loss_temperature_c=core["temperature_c"]
                )
                assert_deep_close(self, scenario["thermal"], thermal, "thermal")
                self.assertAlmostEqual(thermal["network"]["boundary_heat_out_w"], summary["total_loss_w"], places=10)
                self.assertLess(thermal["network"]["energy_residual_w"], 1e-9)
                # Hand thermal resistances from the explicit template values.
                th = spec["thermal"]
                wall = th["winding_to_ambient_plane_wall"]
                r_wall = plane_wall_thermal_resistance(wall["length_m"], wall["area_m2"], wall["k_w_m_k"])
                vias = th["winding_to_ambient_vias"]
                r_via1 = via_barrel_thermal_resistance(
                    vias["finished_diameter_m"], vias["plating_thickness_m"], vias["length_m"], th["k_copper_w_m_k"]
                )
                r_via_array = thermal_resistance_parallel([r_via1] * vias["n_vias"])
                r_wa = thermal_resistance_parallel([r_wall, r_via_array])
                wc = th["winding_to_core_plane_wall"]
                ca = th["core_to_ambient_plane_wall"]
                r_wc = plane_wall_thermal_resistance(wc["length_m"], wc["area_m2"], wc["k_w_m_k"])
                r_ca = plane_wall_thermal_resistance(ca["length_m"], ca["area_m2"], ca["k_w_m_k"])
                r_passive = thermal_resistance_parallel([r_wa, thermal_resistance_series([r_wc, r_ca])])
                r = scenario["thermal"]["resistances_k_per_w"]
                self.assertAlmostEqual(r["winding_to_ambient_plane_wall"], r_wall, places=12)
                self.assertAlmostEqual(r["winding_to_ambient_via_array"], r_via_array, places=9)
                self.assertAlmostEqual(r["winding_to_ambient_parallel"], r_wa, places=10)
                self.assertAlmostEqual(r["winding_to_core"], r_wc, places=12)
                self.assertAlmostEqual(r["core_to_ambient"], r_ca, places=12)
                self.assertAlmostEqual(r["winding_to_ambient_passive_equivalent_series_parallel"], r_passive, places=10)
                self.assertAlmostEqual(
                    scenario["thermal"]["lumped_single_node_check"]["temperature_rise_k"],
                    temperature_rise_k(summary["total_loss_w"], r_passive),
                    places=10,
                )

        # Rejected core-domain scenarios re-raise the recorded old-module ValueError.
        for scenario in self.scenarios:
            if scenario["status"] != "rejected" or scenario["rejection_stage"] != "core_domain":
                continue
            with self.subTest(scenario=scenario["scenario_id"]):
                spec = self._resolved_spec(scenario)
                fha = llc_fha_point(**spec["llc"])
                mapped = build_budget_inputs_from_fha(fha.as_dict(), spec["winding"])
                core = spec["core"]
                with self.assertRaises(ValueError) as ctx:
                    compute_loss_budget(
                        frequency_hz=fha.fsw_hz,
                        temperature_c=core["temperature_c"],
                        core_material=core["material"],
                        core_b_pk_t=core["b_pk_t"],
                        core_volume_m3=core["volume_m3"],
                        foil_layers=mapped["foil_layers"],
                        via_groups=mapped["via_groups"],
                        copper_bars=mapped["copper_bars"],
                        output_power_w=fha.output_power_w,
                        core_record_id=core["record_id"],
                        core_manufacturer=core["manufacturer"],
                        allow_extrapolation=core["allow_extrapolation"],
                    )
                self.assertEqual(str(ctx.exception), scenario["error_message"])
                self.assertEqual(scenario["error_type"], "ValueError")
                self.assertEqual(scenario["budget"], None)
                self.assertEqual(scenario["thermal"], None)
                self.assertTrue(scenario["warnings"][0].startswith("rejected at core_domain: "))

    def test_nominal_locked_values_checks_and_warnings(self) -> None:
        nom = self.by_id["llc16k_125khz_pc95_100c_100mt_illustrative"]
        self.assertEqual(nom["status"], "computed_in_domain")
        self.assertEqual(nom["rejection_stage"], None)
        self.assertEqual(nom["inputs"]["core"]["material"], "PC95")
        self.assertEqual(nom["inputs"]["core"]["b_pk_t"], 0.1)
        self.assertEqual(nom["inputs"]["core"]["temperature_c"], 100.0)
        self.assertEqual(nom["inputs"]["core"]["allow_extrapolation"], False)
        # 125 kHz and 100 mT are inside the declared PC95 domain (100-300 kHz, 50-200 mT).
        self.assertTrue(100000.0 <= nom["fha"]["fsw_hz"] <= 300000.0)
        self.assertTrue(0.05 <= nom["inputs"]["core"]["b_pk_t"] <= 0.2)
        diag = nom["core_domain_diagnostics"]
        self.assertEqual(diag["matched_count"], 1)
        self.assertEqual(diag["matched_record_ids"], ["tdk_pc95_100c"])
        self.assertFalse(diag["overlap"]["has_overlap"])
        self.assertFalse(diag["frequency_gap"]["in_declared_gap"])

        fha = nom["fha"]
        self.assertAlmostEqual(fha["gain_magnitude"], 1.108716473018748, places=12)
        self.assertAlmostEqual(fha["output_voltage_v"], 11.840908344427007, places=10)
        self.assertAlmostEqual(fha["resonant_current_rms_a"], 4.804089481299055, places=10)
        self.assertAlmostEqual(fha["magnetizing_current_rms_a"], 2.4922974156655813, places=10)
        self.assertAlmostEqual(fha["ac_load_branch_current_rms_a"], 4.107034128929889, places=10)
        self.assertAlmostEqual(fha["secondary_current_rms_a"], 9.229433272938905, places=10)
        self.assertAlmostEqual(fha["secondary_winding_current_rms_a"], 6.526194853803851, places=10)
        self.assertAlmostEqual(fha["output_power_w"], 98.3909546814885, places=9)
        self.assertEqual(fha["operating_region"], "inductive")
        self.assertTrue(fha["zvs_phase_criterion_satisfied"])
        self.assertEqual(nom["budget"]["status"], "RESEARCH_ONLY_NOT_RELEASED")
        self.assertFalse(nom["budget"]["extrapolation"])
        self.assertEqual(nom["budget"]["core"]["record_id"], "tdk_pc95_100c")
        self.assertEqual(nom["budget"]["core"]["verification_status"], "PRIMARY_DATASHEET_READ")
        self.assertAlmostEqual(nom["budget"]["core"]["pv_w_m3"], 56934.70639934915, places=6)
        summary = nom["budget"]["result"]
        self.assertAlmostEqual(summary["copper_foil_loss_w"], 0.28045254071125514, places=10)
        self.assertAlmostEqual(summary["core_loss_w"], 2.277388255973966, places=10)
        self.assertAlmostEqual(summary["via_loss_w"], 0.0116598202465477, places=10)
        self.assertAlmostEqual(summary["copper_bar_loss_w"], 0.004464330686001687, places=10)
        self.assertAlmostEqual(summary["total_loss_w"], 2.5739649476177706, places=10)
        self.assertAlmostEqual(summary["efficiency"], 0.9745063438165137, places=11)
        self.assertAlmostEqual(summary["efficiency_percent"], 97.45063438165137, places=9)
        self.assertEqual(summary["loss_shares_of_total"]["core"], 2.277388255973966 / 2.5739649476177706)
        self.assertEqual([layer["current_rms_a"] for layer in nom["budget"]["copper_foil"]["layers"]], [4.804089481299055, -4.804089481299055, -4.804089481299055, 4.804089481299055])
        self.assertEqual(nom["checks"]["foil_window_closed"], True)
        self.assertEqual(nom["checks"]["foil_window_net_a_per_m"], 0.0)
        for key in (
            "budget_total_loss_equals_component_sum",
            "budget_output_power_equals_fha_output_power",
            "budget_efficiency_definition_consistent",
            "thermal_boundary_heat_equals_total_loss",
            "thermal_energy_residual_within_tolerance",
        ):
            self.assertIs(nom["checks"][key], True, key)
        # Checks do not silently flip to True for anything falsy that is not a bool.
        self.assertEqual(
            set(nom["checks"]),
            {
                "foil_window_closed",
                "foil_window_net_a_per_m",
                "budget_total_loss_equals_component_sum",
                "budget_output_power_equals_fha_output_power",
                "budget_efficiency_definition_consistent",
                "thermal_boundary_heat_equals_total_loss",
                "thermal_energy_residual_within_tolerance",
            },
        )

        thermal = nom["thermal"]
        self.assertAlmostEqual(thermal["resistances_k_per_w"]["winding_to_ambient_plane_wall"], 35.55555555555556, places=9)
        self.assertAlmostEqual(thermal["resistances_k_per_w"]["via_barrel_single"], 163.23583906861063, places=7)
        self.assertAlmostEqual(thermal["resistances_k_per_w"]["winding_to_ambient_via_array"], 20.40447988357633, places=7)
        self.assertAlmostEqual(thermal["resistances_k_per_w"]["winding_to_ambient_parallel"], 12.96447745948691, places=8)
        self.assertAlmostEqual(thermal["resistances_k_per_w"]["winding_to_core"], 10.0, places=12)
        self.assertAlmostEqual(thermal["resistances_k_per_w"]["core_to_ambient"], 8.333333333333334, places=10)
        self.assertAlmostEqual(thermal["node_temperatures_c"]["ambient"], 85.0, places=12)
        self.assertAlmostEqual(thermal["node_temperatures_c"]["winding"], 95.11361066032441, places=8)
        self.assertAlmostEqual(thermal["node_temperatures_c"]["core"], 99.9488605545746, places=8)
        self.assertAlmostEqual(thermal["temperature_rise_k"]["winding"], 10.11361066032441, places=8)
        self.assertAlmostEqual(thermal["temperature_rise_k"]["core"], 14.9488605545746, places=8)
        self.assertAlmostEqual(thermal["lumped_single_node_check"]["temperature_rise_k"], 19.547225332775586, places=8)
        self.assertAlmostEqual(thermal["fixed_temperature_comparison"]["winding_delta_k"], 95.11361066032441 - 100.0, places=8)
        self.assertAlmostEqual(thermal["fixed_temperature_comparison"]["core_delta_k"], 99.9488605545746 - 100.0, places=8)
        self.assertTrue(all(thermal["checks"].values()))
        # 100 C is the fixed loss-evaluation temperature, not a solved temperature.
        self.assertEqual(nom["inputs"]["core"]["temperature_c"], 100.0)
        self.assertEqual(nom["budget"]["inputs"]["temperature_c"], 100.0)

        warnings = nom["warnings"]
        for fragment in (
            "TDK PC95 constants are manufacturer reference-fit values",
            "scope: L0/L1 research-only loss budget (NOT_RELEASED)",
            "waveform mismatch: FHA currents are sinusoidal fundamental RMS phasors",
            "actual LLC tank/rectifier currents are non-sinusoidal",
            "center-tapped secondary half-winding FHA RMS current",
            "post-hoc efficiency: eta = P_out/(P_out + P_loss) uses the ideal lossless FHA",
            "explicit illustrative inputs (not derived from geometry)",
            "one-way thermal check",
            "no electrothermal iteration",
            "temperature consistency: fixed loss temperature 100.0 C vs estimated winding",
            "PC95 discrete temperatures are not interpolated",
        ):
            self.assertTrue(any(fragment in item for item in warnings), fragment)
        self.assertEqual(warnings[: len(nom["budget"]["warnings"])], nom["budget"]["warnings"])

        # Extrapolation scenario: flagged arithmetic, large thermal estimate, bound warning.
        extrap = self.by_id["llc16k_400khz_pc95_100c_extrapolated_warning"]
        self.assertEqual(extrap["status"], "computed_extrapolation")
        self.assertTrue(extrap["budget"]["extrapolation"])
        self.assertEqual(extrap["budget"]["core"]["record_id"], "tdk_pc95_100c")
        self.assertTrue(extrap["core_domain_diagnostics"]["matched_count"] == 0)
        self.assertGreater(extrap["budget"]["result"]["total_loss_w"], 5.0 * nom["budget"]["result"]["total_loss_w"])
        self.assertGreater(extrap["thermal"]["node_temperatures_c"]["core"], 200.0)
        self.assertTrue(any("outside the copper implementation temperature bound [-40, 200] C" in item for item in extrap["warnings"]))
        self.assertTrue(any(item.startswith("extrapolation: budget was computed with allow_extrapolation=True") for item in extrap["warnings"]))

    def test_markdown_matches_json_and_states_limits(self) -> None:
        text = ARTIFACT_MD.read_text(encoding="utf-8")
        payload = self.payload
        self.assertTrue(text.strip())
        self.assertLess(len(text.encode("utf-8")), MAX_OUTPUT_BYTES)
        self.assertIn("NOT_RELEASED", text)
        self.assertIn(payload["disclaimer"], text)
        for heading in (
            "## PLECS relationship (no waveform validation)",
            "## Dataset and scope",
            "## Shared illustrative setup",
            "## Formulas",
            "## Scenario overview",
            "## Scenario details",
            "## Sources",
            "## Limitations",
            "## Reproduction",
        ):
            self.assertIn(heading, text)
        for marker in ("600 seconds", "-34000", "no waveforms", "simulation_executed=false", "not a PLECS surrogate"):
            self.assertIn(marker, text)
        for scenario in self.scenarios:
            self.assertIn(scenario["scenario_id"], text)
            for warning in scenario["warnings"]:
                first_line = warning.splitlines()[0]
                self.assertIn(first_line, text, f"warning missing from MD for {scenario['scenario_id']}")
        self.assertIn("tdk_pc95_100c", text)
        for number_text in (
            "2.5739649",
            "97.450634",
            "95.113611",
            "99.948861",
            "1.1087165",
            "11.840908",
            "4.8040895",
            "6.5261949",
        ):
            self.assertIn(number_text, text)
        self.assertIn("outside declared frequency range [100000, 300000] Hz", text)
        self.assertIn("no temperature interpolation rule is declared", text)
        self.assertIn("operating_region='capacitive'", text)
        for source in payload["sources"]:
            self.assertIn(source["ref"], text)

    def test_recompute_does_not_modify_main_data(self) -> None:
        before = {path: path.read_bytes() for path in MAIN_DATA_FILES}
        for scenario in self.scenarios:
            resolved = self._resolved_spec(scenario)
            result = evaluate_llc_fha_budget(resolved)
            script.artifact_result_view(result)
        for path, content in before.items():
            with self.subTest(path=path.name):
                self.assertEqual(path.read_bytes(), content, f"{path} was modified by recomputation")
        self.assertEqual(hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest(), DATASET_SHA256)
        # Artifact stores the exact script module refs and no write-on-read side effects.
        self.assertEqual(ARTIFACT_JSON.read_bytes(), before[ARTIFACT_JSON])
        self.assertEqual(ARTIFACT_MD.read_bytes(), before[ARTIFACT_MD])


if __name__ == "__main__":
    unittest.main()
