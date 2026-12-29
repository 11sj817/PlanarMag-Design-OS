"""Tests for the L0 insulation-field / clearance-margin / EMC-proxy prototype (V0.1.8)
and its illustrative example artifacts.

Covers:
* hand-calculation recomputation of all six public functions (uniform field and
  explicit safety factor, clearance/creepage margin, parallel-plate capacitance,
  two-wire loop inductance, wide-sheet loop inductance, common-mode displacement
  current), including limits, scaling and negative-margin / sub-unity-SF behavior;
* SI units, formula/formula_source metadata, L0 research tags and the ``None``
  compliance/design-release conclusion;
* strict validation: NaN/Inf/bool/str/None/zero/negative inputs, relative
  permittivity below the vacuum bound, touching round conductors, overflow and
  underflow derived results, and missing mandatory arguments;
* module contract: all public function parameters are mandatory (no standard,
  material, geometry or safety-limit defaults), no standards/material constants
  or file/DB I/O in module source, frozen result dataclasses;
* artifact contract of ``artifacts/analytical/insulation_emc_examples_v018.json`` /
  ``.md``: strict JSON, compact size, synthetic-parameter labels, independent
  recomputation of every computed example, verbatim replay of every rejected
  call, Markdown mirror numbers, no absolute host paths;
* research document ``docs/research/insulation_emc_prototype_v018.md`` content;
* read-only behavior: recomputation leaves the main SQLite database, v003 model
  files, existing artifacts, this module and its artifacts byte-identical.

All tests are read-only with respect to datasets, databases, models and artifacts.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import math
import re
import unittest
from pathlib import Path
from typing import Any

from planarmag.analytical import insulation_emc as ie
from planarmag.analytical.insulation_emc import (
    EVIDENCE_TIER,
    HARDWARE_STATUS,
    LIMITATIONS,
    RESEARCH_STATUS,
    ClearanceCreepageMarginResult,
    CommonModeCurrentResult,
    ParallelPlateCapacitanceResult,
    ParallelWireLoopInductanceResult,
    UniformFieldResult,
    WideSheetLoopInductanceResult,
    clearance_creepage_margin,
    common_mode_displacement_current,
    parallel_plate_capacitance,
    parallel_plate_uniform_field,
    parallel_wire_loop_partial_inductance,
    wide_sheet_return_loop_inductance,
)

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "analytical" / "insulation_emc.py"
ARTIFACT_JSON = ROOT / "artifacts" / "analytical" / "insulation_emc_examples_v018.json"
ARTIFACT_MD = ROOT / "artifacts" / "analytical" / "insulation_emc_examples_v018.md"
DOC_RESEARCH = ROOT / "docs" / "research" / "insulation_emc_prototype_v018.md"
DATABASES_DIR = ROOT / "databases"
V003_DIR = ROOT / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v003"
OLD_ARTIFACTS = (
    ROOT / "artifacts" / "analytical" / "thermal_examples_v016.json",
    ROOT / "artifacts" / "analytical" / "thermal_dynamic_examples_v017.json",
    ROOT / "artifacts" / "analytical" / "llc_fha_budget_examples_v017.json",
)
MAX_JSON_BYTES = 100 * 1024

EPS0 = 8.8541878128e-12
MU0 = 4.0e-7 * math.pi
PARAMETER_CLASS = "ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY"

FUNCTIONS = {
    "parallel_plate_uniform_field": parallel_plate_uniform_field,
    "clearance_creepage_margin": clearance_creepage_margin,
    "parallel_plate_capacitance": parallel_plate_capacitance,
    "parallel_wire_loop_partial_inductance": parallel_wire_loop_partial_inductance,
    "wide_sheet_return_loop_inductance": wide_sheet_return_loop_inductance,
    "common_mode_displacement_current": common_mode_displacement_current,
}

BAD_POSITIVE_VALUES = (
    0.0,
    -1.0,
    -1e-12,
    float("nan"),
    float("inf"),
    float("-inf"),
    True,
    False,
    "1.0",
    None,
)

EXPECTED_COMPUTED_IDS = {
    "illustrative_uniform_field_safety_factor",
    "illustrative_parallel_plate_capacitance",
    "illustrative_clearance_creepage_positive_margin",
    "illustrative_clearance_creepage_negative_margin",
    "illustrative_parallel_wire_loop_inductance",
    "illustrative_wide_sheet_return_loop_inductance",
    "illustrative_common_mode_displacement_current",
}
EXPECTED_REJECTED_IDS = {
    "rejected_zero_thickness",
    "rejected_nan_voltage",
    "rejected_infinite_allowable_field",
    "rejected_negative_voltage",
    "rejected_overflow_electric_field",
    "rejected_bool_relative_permittivity",
    "rejected_relative_permittivity_below_vacuum",
    "rejected_negative_required_distance",
    "rejected_touching_wire_spacing",
    "rejected_zero_frequency_common_mode",
    "rejected_missing_allowable_field",
}


def _rel_close(observed: float, expected: float, rel: float = 1e-12, abs_tol: float = 0.0) -> bool:
    return abs(observed - expected) <= max(rel * max(abs(observed), abs(expected)), abs_tol)


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def _load_strict_json(path: Path) -> Any:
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


def _literal_value(literal: str) -> Any:
    mapping = {
        "float('nan')": float("nan"),
        "float('inf')": float("inf"),
        "float('-inf')": float("-inf"),
        "True": True,
        "False": False,
        "None": None,
    }
    if literal in mapping:
        return mapping[literal]
    return float(literal)


def _call_example(function_name: str, base_inputs: dict[str, float], overrides: dict[str, str], omit: list[str]):
    kwargs = dict(base_inputs)
    for name, literal in overrides.items():
        kwargs[name] = _literal_value(literal)
    for name in omit:
        kwargs.pop(name, None)
    return FUNCTIONS[function_name](**kwargs)


def _fmt(value: Any) -> str:
    return f"{value:.9g}"


def _compare_structures(test: unittest.TestCase, observed: Any, expected: Any, path: str = "root") -> None:
    if isinstance(expected, float):
        test.assertIsInstance(observed, float, path)
        test.assertTrue(
            _rel_close(observed, expected) or observed == expected,
            f"{path}: observed {observed!r} != expected {expected!r}",
        )
    elif isinstance(expected, dict):
        test.assertIsInstance(observed, dict, path)
        test.assertEqual(set(observed.keys()), set(expected.keys()), f"{path}: key mismatch")
        for key in expected:
            _compare_structures(test, observed[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        test.assertIsInstance(observed, list, path)
        test.assertEqual(len(observed), len(expected), f"{path}: length mismatch")
        for index, (obs_item, exp_item) in enumerate(zip(observed, expected)):
            _compare_structures(test, obs_item, exp_item, f"{path}[{index}]")
    else:
        test.assertEqual(observed, expected, path)


# ---------------------------------------------------------------------------
# Hand-calculation: uniform field + explicit safety factor
# ---------------------------------------------------------------------------


class TestUniformField(unittest.TestCase):
    def test_hand_calculation_and_metadata(self) -> None:
        r = parallel_plate_uniform_field(800.0, 2e-4, 3.0, 20e6)
        self.assertIsInstance(r, UniformFieldResult)
        self.assertEqual(r.voltage_v, 800.0)
        self.assertEqual(r.thickness_m, 2e-4)
        self.assertEqual(r.relative_permittivity, 3.0)
        self.assertEqual(r.allowable_field_v_per_m, 20e6)
        # E = V / d = 800 / 2e-4 = 4e6 V/m
        self.assertTrue(_rel_close(r.electric_field_v_per_m, 4e6))
        self.assertEqual(r.electric_field_v_per_m, 4e6)
        # D = eps0 * eps_r * E
        self.assertTrue(_rel_close(r.electric_displacement_c_per_m2, EPS0 * 3.0 * 4e6))
        self.assertAlmostEqual(r.electric_displacement_c_per_m2, 1.062502537536e-4, places=16)
        # C'' = eps0 * eps_r / d
        self.assertTrue(_rel_close(r.capacitance_per_area_f_per_m2, EPS0 * 3.0 / 2e-4))
        self.assertAlmostEqual(r.capacitance_per_area_f_per_m2, 1.32812817192e-7, places=19)
        # SF = E_allow / E = 20e6 / 4e6 = 5
        self.assertEqual(r.safety_factor, 5.0)
        # margin = E_allow - E = 16e6 V/m
        self.assertEqual(r.field_margin_v_per_m, 16e6)
        # metadata
        self.assertIn("E = V / d", r.formula)
        self.assertIn("safety_factor = E_allow / E", r.formula)
        self.assertIn("field_margin = E_allow - E", r.formula)
        self.assertIn("Classical electrostatics", r.formula_source)
        self.assertIn("textbook", r.formula_source.lower())
        self.assertEqual(
            r.inputs,
            {
                "voltage_v": 800.0,
                "thickness_m": 2e-4,
                "relative_permittivity": 3.0,
                "allowable_field_v_per_m": 20e6,
            },
        )
        for key in (
            "voltage_v",
            "thickness_m",
            "relative_permittivity",
            "allowable_field_v_per_m",
            "electric_field_v_per_m",
            "electric_displacement_c_per_m2",
            "capacitance_per_area_f_per_m2",
            "field_margin_v_per_m",
            "safety_factor",
        ):
            self.assertIn(key, r.units)
            self.assertIsInstance(r.units[key], str)
            self.assertTrue(r.units[key].strip())
        self.assertEqual(r.units["voltage_v"], "V")
        self.assertEqual(r.units["thickness_m"], "m")
        self.assertEqual(r.units["electric_field_v_per_m"], "V/m")
        self.assertEqual(r.units["safety_factor"], "1 (dimensionless)")
        self.assertEqual(r.research_status, RESEARCH_STATUS)
        self.assertEqual(r.research_status, "L0_RESEARCH_PROTOTYPE_ONLY")
        self.assertEqual(r.evidence_tier, "L0")
        self.assertEqual(r.hardware_status, "NOT_RELEASED")
        self.assertIsNone(r.compliance_or_design_release_conclusion)
        self.assertGreaterEqual(len(r.warnings), 3)
        self.assertTrue(all(isinstance(w, str) and w.strip() for w in r.warnings))
        joined = " ".join(r.warnings)
        self.assertIn("L0 research prototype only", joined)
        self.assertIn("NOT_RELEASED", joined)
        self.assertIn("not a built-in standard or material", joined)
        self.assertIn("no pass/fail", joined)
        payload = r.as_dict()
        self.assertEqual(payload["electric_field_v_per_m"], r.electric_field_v_per_m)
        self.assertEqual(payload["inputs"], r.inputs)
        self.assertEqual(payload["units"], r.units)
        self.assertEqual(payload["warnings"], list(r.warnings))
        self.assertIsNone(payload["compliance_or_design_release_conclusion"])
        # JSON-safe and dict copies do not alias internal state
        json.dumps(payload, allow_nan=False)
        payload["inputs"]["voltage_v"] = -1.0
        payload["warnings"].append("mutated")
        self.assertEqual(r.inputs["voltage_v"], 800.0)
        self.assertNotIn("mutated", r.warnings)

    def test_field_is_independent_of_permittivity_and_scales(self) -> None:
        base = parallel_plate_uniform_field(800.0, 2e-4, 1.0, 20e6)
        for eps_r in (1.0, 2.25, 3.0, 10.0, 100.0):
            with self.subTest(eps_r=eps_r):
                r = parallel_plate_uniform_field(800.0, 2e-4, eps_r, 20e6)
                self.assertEqual(r.electric_field_v_per_m, base.electric_field_v_per_m)
                self.assertEqual(r.safety_factor, base.safety_factor)
                self.assertEqual(r.field_margin_v_per_m, base.field_margin_v_per_m)
                self.assertTrue(_rel_close(r.electric_displacement_c_per_m2, base.electric_displacement_c_per_m2 * eps_r))
                self.assertTrue(
                    _rel_close(r.capacitance_per_area_f_per_m2, base.capacitance_per_area_f_per_m2 * eps_r)
                )
                # D = eps0 * eps_r * E and C'' = eps0 * eps_r / d identities
                self.assertTrue(_rel_close(r.electric_displacement_c_per_m2, EPS0 * eps_r * r.electric_field_v_per_m))
                self.assertTrue(_rel_close(r.capacitance_per_area_f_per_m2, EPS0 * eps_r / 2e-4))

        doubled_v = parallel_plate_uniform_field(1600.0, 2e-4, 3.0, 20e6)
        base3 = parallel_plate_uniform_field(800.0, 2e-4, 3.0, 20e6)
        self.assertEqual(doubled_v.electric_field_v_per_m, 2.0 * base3.electric_field_v_per_m)
        self.assertTrue(_rel_close(doubled_v.electric_displacement_c_per_m2, 2.0 * base3.electric_displacement_c_per_m2))
        self.assertEqual(doubled_v.capacitance_per_area_f_per_m2, base3.capacitance_per_area_f_per_m2)
        self.assertEqual(doubled_v.safety_factor, base3.safety_factor / 2.0)

        doubled_d = parallel_plate_uniform_field(800.0, 4e-4, 3.0, 20e6)
        self.assertTrue(_rel_close(doubled_d.electric_field_v_per_m, base3.electric_field_v_per_m / 2.0))
        self.assertTrue(
            _rel_close(doubled_d.capacitance_per_area_f_per_m2, base3.capacitance_per_area_f_per_m2 / 2.0)
        )
        self.assertEqual(doubled_d.safety_factor, 2.0 * base3.safety_factor)

        doubled_allow = parallel_plate_uniform_field(800.0, 2e-4, 3.0, 40e6)
        self.assertEqual(doubled_allow.electric_field_v_per_m, base3.electric_field_v_per_m)
        self.assertEqual(doubled_allow.safety_factor, 2.0 * base3.safety_factor)
        self.assertEqual(doubled_allow.field_margin_v_per_m, 36e6)

    def test_safety_factor_below_one_and_negative_margin_are_returned(self) -> None:
        r = parallel_plate_uniform_field(1000.0, 1e-4, 2.25, 5e6)
        self.assertEqual(r.electric_field_v_per_m, 1e7)
        self.assertEqual(r.safety_factor, 0.5)
        self.assertEqual(r.field_margin_v_per_m, -5e6)
        self.assertIsNone(r.compliance_or_design_release_conclusion)
        self.assertNotIn("PASS", r.as_dict())
        equal = parallel_plate_uniform_field(800.0, 2e-4, 3.0, 4e6)
        self.assertEqual(equal.safety_factor, 1.0)
        self.assertEqual(equal.field_margin_v_per_m, 0.0)

    def test_keyword_call_and_validation(self) -> None:
        r = parallel_plate_uniform_field(
            voltage_v=800.0,
            thickness_m=2e-4,
            relative_permittivity=3.0,
            allowable_field_v_per_m=20e6,
        )
        self.assertEqual(r.electric_field_v_per_m, 4e6)
        good = dict(voltage_v=800.0, thickness_m=2e-4, relative_permittivity=3.0, allowable_field_v_per_m=20e6)
        for name in ("voltage_v", "thickness_m", "allowable_field_v_per_m"):
            for bad in BAD_POSITIVE_VALUES:
                with self.subTest(name=name, bad=bad):
                    kwargs = dict(good)
                    kwargs[name] = bad
                    with self.assertRaises(ValueError):
                        FUNCTIONS["parallel_plate_uniform_field"](**kwargs)
        for bad in BAD_POSITIVE_VALUES + (0.5, 0.999999, -3.0):
            with self.subTest(relative_permittivity=bad):
                kwargs = dict(good)
                kwargs["relative_permittivity"] = bad
                with self.assertRaises(ValueError):
                    FUNCTIONS["parallel_plate_uniform_field"](**kwargs)
        # relative_permittivity == 1.0 (vacuum) is valid
        self.assertTrue(math.isfinite(parallel_plate_uniform_field(800.0, 2e-4, 1.0, 20e6).electric_field_v_per_m))

    def test_overflow_and_missing_argument_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parallel_plate_uniform_field(1e308, 1e-308, 3.0, 20e6)
        with self.assertRaises(ValueError):
            parallel_plate_uniform_field(800.0, 1e-10, 1e308, 20e6)
        with self.assertRaises(ValueError):
            parallel_plate_uniform_field(800.0, 1e-300, 1e308, 20e6)
        with self.assertRaises(TypeError):
            parallel_plate_uniform_field(800.0, 2e-4, 3.0)  # type: ignore[call-arg]
        with self.assertRaises(ValueError):
            parallel_plate_uniform_field(800.0, 2e-4, 3.0, float("nan"))


# ---------------------------------------------------------------------------
# Hand-calculation: clearance / creepage margin
# ---------------------------------------------------------------------------


class TestClearanceCreepageMargin(unittest.TestCase):
    def test_positive_zero_and_negative_margins(self) -> None:
        pos = clearance_creepage_margin(2e-3, 1.5e-3)
        self.assertIsInstance(pos, ClearanceCreepageMarginResult)
        self.assertTrue(_rel_close(pos.margin_m, 5e-4))
        self.assertTrue(_rel_close(pos.relative_margin, 1.0 / 3.0))
        self.assertTrue(_rel_close(pos.distance_ratio, 4.0 / 3.0))
        self.assertEqual(pos.inputs, {"actual_distance_m": 2e-3, "required_distance_m": 1.5e-3})
        self.assertIn("margin = actual_distance - required_distance", pos.formula)
        self.assertIn("Plain arithmetic margin", pos.formula_source)
        self.assertIn("no standards", " ".join(pos.warnings).lower())
        self.assertIn("no pass/fail, compliance or design-release verdict", " ".join(pos.warnings).lower())
        self.assertEqual(pos.units["margin_m"], "m")
        self.assertEqual(pos.units["relative_margin"], "1 (dimensionless)")
        self.assertEqual(pos.research_status, "L0_RESEARCH_PROTOTYPE_ONLY")
        self.assertIsNone(pos.compliance_or_design_release_conclusion)

        equal = clearance_creepage_margin(1.5e-3, 1.5e-3)
        self.assertEqual(equal.margin_m, 0.0)
        self.assertEqual(equal.relative_margin, 0.0)
        self.assertEqual(equal.distance_ratio, 1.0)

        neg = clearance_creepage_margin(1.2e-3, 1.5e-3)
        self.assertTrue(_rel_close(neg.margin_m, -3e-4))
        self.assertTrue(_rel_close(neg.relative_margin, -0.2))
        self.assertTrue(_rel_close(neg.distance_ratio, 0.8))
        self.assertIsNone(neg.compliance_or_design_release_conclusion)
        self.assertNotIn("PASS", neg.as_dict())

    def test_scaling_and_validation(self) -> None:
        base = clearance_creepage_margin(2e-3, 1.5e-3)
        doubled = clearance_creepage_margin(4e-3, 3e-3)
        self.assertTrue(_rel_close(doubled.margin_m, 2.0 * base.margin_m))
        self.assertTrue(_rel_close(doubled.relative_margin, base.relative_margin))
        self.assertTrue(_rel_close(doubled.distance_ratio, base.distance_ratio))
        for name in ("actual_distance_m", "required_distance_m"):
            for bad in BAD_POSITIVE_VALUES:
                with self.subTest(name=name, bad=bad):
                    kwargs = {"actual_distance_m": 2e-3, "required_distance_m": 1.5e-3}
                    kwargs[name] = bad
                    with self.assertRaises(ValueError):
                        clearance_creepage_margin(**kwargs)
        with self.assertRaises(ValueError):
            clearance_creepage_margin(1e308, 1e-308)
        with self.assertRaises(ValueError):
            clearance_creepage_margin(1e-308, 1e308)
        self.assertIsInstance(base.as_dict(), dict)
        json.dumps(base.as_dict(), allow_nan=False)


# ---------------------------------------------------------------------------
# Hand-calculation: parallel-plate capacitance
# ---------------------------------------------------------------------------


class TestParallelPlateCapacitance(unittest.TestCase):
    def test_hand_calculation_and_metadata(self) -> None:
        r = parallel_plate_capacitance(1e-4, 2e-4, 3.0)
        self.assertIsInstance(r, ParallelPlateCapacitanceResult)
        expected_c = EPS0 * 3.0 * 1e-4 / 2e-4
        self.assertTrue(_rel_close(r.capacitance_f, expected_c))
        self.assertAlmostEqual(r.capacitance_f, 1.32812817192e-11, places=23)
        self.assertTrue(_rel_close(r.capacitance_per_area_f_per_m2, EPS0 * 3.0 / 2e-4))
        self.assertTrue(
            _rel_close(r.capacitance_f, r.capacitance_per_area_f_per_m2 * 1e-4)
        )
        self.assertIn("C = eps0 * eps_r * A / d", r.formula)
        self.assertIn("Classical electrostatics", r.formula_source)
        self.assertEqual(
            r.inputs,
            {"area_m2": 1e-4, "thickness_m": 2e-4, "relative_permittivity": 3.0},
        )
        self.assertEqual(r.units["area_m2"], "m^2")
        self.assertEqual(r.units["capacitance_f"], "F")
        self.assertEqual(r.units["capacitance_per_area_f_per_m2"], "F/m^2")
        self.assertEqual(r.hardware_status, "NOT_RELEASED")
        self.assertIsNone(r.compliance_or_design_release_conclusion)
        joined = " ".join(r.warnings)
        self.assertIn("L0 research prototype only", joined)
        self.assertIn("relative_permittivity is an explicit caller-supplied value", joined)
        json.dumps(r.as_dict(), allow_nan=False)

    def test_scaling_identities(self) -> None:
        base = parallel_plate_capacitance(1e-4, 2e-4, 3.0)
        vacuum = parallel_plate_capacitance(1e-4, 2e-4, 1.0)
        self.assertTrue(_rel_close(base.capacitance_f, 3.0 * vacuum.capacitance_f))
        self.assertTrue(
            _rel_close(vacuum.capacitance_f, EPS0 * 1e-4 / 2e-4)
        )
        double_area = parallel_plate_capacitance(2e-4, 2e-4, 3.0)
        self.assertTrue(_rel_close(double_area.capacitance_f, 2.0 * base.capacitance_f))
        self.assertEqual(double_area.capacitance_per_area_f_per_m2, base.capacitance_per_area_f_per_m2)
        double_gap = parallel_plate_capacitance(1e-4, 4e-4, 3.0)
        self.assertTrue(_rel_close(double_gap.capacitance_f, base.capacitance_f / 2.0))
        self.assertTrue(
            _rel_close(double_gap.capacitance_per_area_f_per_m2, base.capacitance_per_area_f_per_m2 / 2.0)
        )
        for area, gap, eps_r in ((3.7e-5, 7.3e-5, 2.2), (1.0, 1.0, 1.0), (2.5e-3, 1.5e-4, 4.5)):
            r = parallel_plate_capacitance(area, gap, eps_r)
            self.assertTrue(_rel_close(r.capacitance_f, EPS0 * eps_r * area / gap))
            self.assertTrue(_rel_close(r.capacitance_f, r.capacitance_per_area_f_per_m2 * area))

    def test_validation_and_overflow(self) -> None:
        good = {"area_m2": 1e-4, "thickness_m": 2e-4, "relative_permittivity": 3.0}
        for name in ("area_m2", "thickness_m"):
            for bad in BAD_POSITIVE_VALUES:
                with self.subTest(name=name, bad=bad):
                    kwargs = dict(good)
                    kwargs[name] = bad
                    with self.assertRaises(ValueError):
                        FUNCTIONS["parallel_plate_capacitance"](**kwargs)
        for bad in BAD_POSITIVE_VALUES + (0.5, 0.999, -1.0):
            with self.subTest(relative_permittivity=bad):
                kwargs = dict(good)
                kwargs["relative_permittivity"] = bad
                with self.assertRaises(ValueError):
                    FUNCTIONS["parallel_plate_capacitance"](**kwargs)
        with self.assertRaises(ValueError):
            parallel_plate_capacitance(1e308, 1e-300, 3.0)
        with self.assertRaises(ValueError):
            parallel_plate_capacitance(1e-4, 1e-300, 1e308)
        with self.assertRaises(TypeError):
            parallel_plate_capacitance(1e-4, 2e-4)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Hand-calculation: loop partial inductance proxies
# ---------------------------------------------------------------------------


class TestLoopInductanceProxies(unittest.TestCase):
    def test_wire_loop_hand_calculation_and_metadata(self) -> None:
        r = parallel_wire_loop_partial_inductance(0.05, 0.002, 0.00025)
        self.assertIsInstance(r, ParallelWireLoopInductanceResult)
        expected_per_length = (MU0 / math.pi) * (math.log(0.002 / 0.00025) + 0.25)
        self.assertTrue(_rel_close(expected_per_length, 4e-7 * (math.log(8.0) + 0.25)))
        self.assertTrue(_rel_close(r.inductance_per_length_h_per_m, expected_per_length))
        self.assertTrue(_rel_close(r.inductance_h, expected_per_length * 0.05))
        self.assertAlmostEqual(r.inductance_per_length_h_per_m, 9.317766166719344e-7, places=21)
        self.assertAlmostEqual(r.inductance_h, 4.658883083359672e-8, places=22)
        self.assertIn("ln(d / a) + 1/4", r.formula)
        self.assertIn("approximation", r.formula_source.lower())
        self.assertIn("Classical magnetostatics", r.formula_source)
        self.assertIn("approximate", " ".join(r.warnings).lower())
        self.assertIn("order-of-magnitude", " ".join(r.warnings))
        self.assertIn("skin/proximity", " ".join(r.warnings))
        self.assertEqual(r.units["inductance_h"], "H")
        self.assertEqual(r.units["inductance_per_length_h_per_m"], "H/m")
        self.assertEqual(
            r.inputs,
            {"length_m": 0.05, "center_spacing_m": 0.002, "conductor_radius_m": 0.00025},
        )
        self.assertEqual(r.research_status, "L0_RESEARCH_PROTOTYPE_ONLY")
        self.assertIsNone(r.compliance_or_design_release_conclusion)
        json.dumps(r.as_dict(), allow_nan=False)

    def test_wire_loop_scaling_and_monotonicity(self) -> None:
        base = parallel_wire_loop_partial_inductance(0.05, 0.002, 0.00025)
        double_length = parallel_wire_loop_partial_inductance(0.1, 0.002, 0.00025)
        self.assertTrue(_rel_close(double_length.inductance_h, 2.0 * base.inductance_h))
        self.assertEqual(double_length.inductance_per_length_h_per_m, base.inductance_per_length_h_per_m)

        double_spacing = parallel_wire_loop_partial_inductance(0.05, 0.004, 0.00025)
        self.assertTrue(
            _rel_close(
                double_spacing.inductance_per_length_h_per_m - base.inductance_per_length_h_per_m,
                4e-7 * math.log(2.0),
            )
        )
        self.assertGreater(double_spacing.inductance_h, base.inductance_h)

        double_radius = parallel_wire_loop_partial_inductance(0.05, 0.002, 0.0005)
        self.assertTrue(
            _rel_close(
                base.inductance_per_length_h_per_m - double_radius.inductance_per_length_h_per_m,
                4e-7 * math.log(2.0),
            )
        )
        self.assertLess(double_radius.inductance_h, base.inductance_h)
        # close spacing just above the non-overlap limit is valid; equal or below is rejected
        tight = parallel_wire_loop_partial_inductance(0.05, 0.0005000001, 0.00025)
        self.assertGreater(tight.inductance_h, 0.0)
        for spacing in (0.0005, 0.0004999, 0.0001):
            with self.subTest(spacing=spacing):
                with self.assertRaises(ValueError):
                    parallel_wire_loop_partial_inductance(0.05, spacing, 0.00025)

    def test_sheet_loop_hand_calculation_and_scaling(self) -> None:
        r = wide_sheet_return_loop_inductance(0.05, 2e-4, 0.01)
        self.assertIsInstance(r, WideSheetLoopInductanceResult)
        expected_per_length = MU0 * 2e-4 / 0.01
        self.assertTrue(_rel_close(r.inductance_per_length_h_per_m, expected_per_length))
        self.assertTrue(_rel_close(r.inductance_h, expected_per_length * 0.05))
        self.assertAlmostEqual(r.inductance_per_length_h_per_m, 2.513274122871835e-8, places=22)
        self.assertAlmostEqual(r.inductance_h, 1.2566370614359176e-9, places=23)
        self.assertIn("mu0 * h * l / w", r.formula)
        self.assertIn("Classical parallel-plate current-sheet", r.formula_source)
        self.assertIn("approximate", " ".join(r.warnings).lower())
        self.assertIn("fringing", " ".join(r.warnings).lower())
        self.assertEqual(r.units["sheet_spacing_m"], "m")
        self.assertIsNone(r.compliance_or_design_release_conclusion)

        double_l = wide_sheet_return_loop_inductance(0.1, 2e-4, 0.01)
        self.assertTrue(_rel_close(double_l.inductance_h, 2.0 * r.inductance_h))
        self.assertEqual(double_l.inductance_per_length_h_per_m, r.inductance_per_length_h_per_m)
        double_h = wide_sheet_return_loop_inductance(0.05, 4e-4, 0.01)
        self.assertTrue(_rel_close(double_h.inductance_h, 2.0 * r.inductance_h))
        double_w = wide_sheet_return_loop_inductance(0.05, 2e-4, 0.02)
        self.assertTrue(_rel_close(double_w.inductance_h, r.inductance_h / 2.0))
        self.assertTrue(_rel_close(double_w.inductance_h, double_w.inductance_per_length_h_per_m * 0.05))

    def test_loop_validation_and_overflow(self) -> None:
        wire_good = {"length_m": 0.05, "center_spacing_m": 0.002, "conductor_radius_m": 0.00025}
        for name in ("length_m", "center_spacing_m", "conductor_radius_m"):
            for bad in BAD_POSITIVE_VALUES:
                with self.subTest(function="wire", name=name, bad=bad):
                    kwargs = dict(wire_good)
                    kwargs[name] = bad
                    with self.assertRaises(ValueError):
                        parallel_wire_loop_partial_inductance(**kwargs)
        sheet_good = {"length_m": 0.05, "sheet_spacing_m": 2e-4, "sheet_width_m": 0.01}
        for name in ("length_m", "sheet_spacing_m", "sheet_width_m"):
            for bad in BAD_POSITIVE_VALUES:
                with self.subTest(function="sheet", name=name, bad=bad):
                    kwargs = dict(sheet_good)
                    kwargs[name] = bad
                    with self.assertRaises(ValueError):
                        wide_sheet_return_loop_inductance(**kwargs)
        # non-finite derived inductance quantities and spacing/radius ratio overflow
        with self.assertRaises(ValueError):
            parallel_wire_loop_partial_inductance(0.05, 1e308, 1e-308)
        with self.assertRaises(ValueError):
            parallel_wire_loop_partial_inductance(1e-320, 0.002, 0.00025)  # L underflows to 0.0
        with self.assertRaises(ValueError):
            wide_sheet_return_loop_inductance(1e308, 1e308, 1e-300)
        with self.assertRaises(ValueError):
            wide_sheet_return_loop_inductance(1e308, 1e-200, 1e-300)
        with self.assertRaises(TypeError):
            parallel_wire_loop_partial_inductance(0.05, 0.002)  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            wide_sheet_return_loop_inductance(0.05, 2e-4)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Hand-calculation: common-mode displacement current proxy
# ---------------------------------------------------------------------------


class TestCommonModeCurrent(unittest.TestCase):
    def test_hand_calculation_and_metadata(self) -> None:
        r = common_mode_displacement_current(1e5, 100.0, 1e-11)
        self.assertIsInstance(r, CommonModeCurrentResult)
        omega = 2.0 * math.pi * 1e5
        self.assertTrue(_rel_close(r.angular_frequency_rad_per_s, omega))
        self.assertEqual(r.angular_frequency_rad_per_s, 628318.5307179586)
        self.assertTrue(_rel_close(r.current_a, omega * 1e-11 * 100.0))
        self.assertAlmostEqual(r.current_a, 6.283185307179586e-4, places=16)
        self.assertIn("2 * pi * f * C * V", r.formula)
        self.assertIn("Classical capacitor constitutive relation", r.formula_source)
        self.assertEqual(r.inputs, {"frequency_hz": 1e5, "voltage_v": 100.0, "capacitance_f": 1e-11})
        self.assertEqual(r.units["angular_frequency_rad_per_s"], "rad/s")
        self.assertEqual(r.units["current_a"], "A")
        joined = " ".join(r.warnings)
        self.assertIn("Ideal capacitive common-mode displacement current", joined)
        self.assertIn("amplitude convention", joined)
        self.assertIn("no pass/fail, EMC compliance or design-release verdict", joined)
        self.assertEqual(r.research_status, "L0_RESEARCH_PROTOTYPE_ONLY")
        self.assertEqual(r.evidence_tier, "L0")
        self.assertEqual(r.hardware_status, "NOT_RELEASED")
        self.assertIsNone(r.compliance_or_design_release_conclusion)
        json.dumps(r.as_dict(), allow_nan=False)

    def test_linear_scaling(self) -> None:
        base = common_mode_displacement_current(1e5, 100.0, 1e-11)
        double_f = common_mode_displacement_current(2e5, 100.0, 1e-11)
        self.assertTrue(_rel_close(double_f.current_a, 2.0 * base.current_a))
        self.assertTrue(_rel_close(double_f.angular_frequency_rad_per_s, 2.0 * base.angular_frequency_rad_per_s))
        double_v = common_mode_displacement_current(1e5, 200.0, 1e-11)
        self.assertTrue(_rel_close(double_v.current_a, 2.0 * base.current_a))
        self.assertEqual(double_v.angular_frequency_rad_per_s, base.angular_frequency_rad_per_s)
        double_c = common_mode_displacement_current(1e5, 100.0, 2e-11)
        self.assertTrue(_rel_close(double_c.current_a, 2.0 * base.current_a))
        self.assertEqual(double_c.angular_frequency_rad_per_s, base.angular_frequency_rad_per_s)

    def test_validation_and_overflow(self) -> None:
        good = {"frequency_hz": 1e5, "voltage_v": 100.0, "capacitance_f": 1e-11}
        for name in ("frequency_hz", "voltage_v", "capacitance_f"):
            for bad in BAD_POSITIVE_VALUES:
                with self.subTest(name=name, bad=bad):
                    kwargs = dict(good)
                    kwargs[name] = bad
                    with self.assertRaises(ValueError):
                        common_mode_displacement_current(**kwargs)
        with self.assertRaises(ValueError):
            common_mode_displacement_current(1e308, 100.0, 1e-11)
        with self.assertRaises(ValueError):
            common_mode_displacement_current(1e5, 1e308, 1e308)
        with self.assertRaises(TypeError):
            common_mode_displacement_current(1e5, 100.0)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Module contract: no defaults / no constants / metadata
# ---------------------------------------------------------------------------


class TestModuleContract(unittest.TestCase):
    def test_public_api_all_and_signatures_have_no_defaults(self) -> None:
        expected_all = {
            "RESEARCH_STATUS",
            "EVIDENCE_TIER",
            "HARDWARE_STATUS",
            "LIMITATIONS",
            "UniformFieldResult",
            "ParallelPlateCapacitanceResult",
            "ClearanceCreepageMarginResult",
            "ParallelWireLoopInductanceResult",
            "WideSheetLoopInductanceResult",
            "CommonModeCurrentResult",
            "parallel_plate_uniform_field",
            "clearance_creepage_margin",
            "parallel_plate_capacitance",
            "parallel_wire_loop_partial_inductance",
            "wide_sheet_return_loop_inductance",
            "common_mode_displacement_current",
        }
        self.assertEqual(set(ie.__all__), expected_all)
        self.assertEqual(len(ie.__all__), len(set(ie.__all__)))
        for name in ie.__all__:
            self.assertTrue(hasattr(ie, name), name)
        self.assertEqual(RESEARCH_STATUS, "L0_RESEARCH_PROTOTYPE_ONLY")
        self.assertEqual(EVIDENCE_TIER, "L0")
        self.assertEqual(HARDWARE_STATUS, "NOT_RELEASED")
        self.assertTrue(set(FUNCTIONS).issubset(expected_all))
        for name, func in FUNCTIONS.items():
            self.assertTrue(callable(func), name)
            self.assertTrue((func.__doc__ or "").strip(), f"{name} needs a docstring")
            signature = inspect.signature(func)
            self.assertGreaterEqual(len(signature.parameters), 2, name)
            for param_name, param in signature.parameters.items():
                self.assertIs(
                    param.default,
                    inspect.Parameter.empty,
                    f"{name}.{param_name} must not have a built-in default",
                )
            self.assertIn("formula", (func.__doc__ or "").lower())
        dataclasses_expected = {
            UniformFieldResult,
            ParallelPlateCapacitanceResult,
            ClearanceCreepageMarginResult,
            ParallelWireLoopInductanceResult,
            WideSheetLoopInductanceResult,
            CommonModeCurrentResult,
        }
        self.assertEqual(len(dataclasses_expected), 6)
        for cls in dataclasses_expected:
            self.assertTrue(dataclasses.is_dataclass(cls))
            self.assertTrue((cls.__doc__ or "").strip())
            self.assertTrue(hasattr(cls, "as_dict"))

    def test_source_has_no_standard_material_constants_or_io(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        for forbidden in (
            "IEC",
            "60950",
            "62368",
            "61010",
            "IPC-",
            "2221",
            "FR4",
            "Kapton",
            "KAPTON",
            "polyimide",
            "POLYIMIDE",
            "PTFE",
            "Mylar",
            "MYLAR",
            "N87",
            "3C90",
            "PEEK",
            "epoxy",
            "silicone",
            "Alumina",
            "AL2O3",
            "import json",
            "import os",
            "import sqlite3",
            "import subprocess",
            "import requests",
            "import socket",
            "import pathlib",
            "open(",
            "Path(",
            "write_text",
            "read_text",
            "sqlite",
            "subprocess",
            "socket",
            ".write(",
        ):
            self.assertNotIn(forbidden, source, f"module source contains forbidden token {forbidden!r}")
        # universal constants are imported, not hard-coded as numeric literals
        self.assertNotIn("8.854", source)
        self.assertNotIn("4e-7", source)
        self.assertNotIn("4.0e-7", source)
        self.assertIn("from planarmag.core.constants import EPS_0_F_PER_M, MU_0_H_PER_M", source)
        # no example/limit/geometry literals baked into the module
        for literal in ("20e6", "20000000", "3.0", "0.0002", "2e-4", "0.012", "100000.0", "1e-11"):
            self.assertNotIn(literal, source, f"module source contains example literal {literal!r}")

    def test_limitations_are_explicit(self) -> None:
        self.assertIsInstance(LIMITATIONS, tuple)
        self.assertGreaterEqual(len(LIMITATIONS), 8)
        self.assertTrue(all(isinstance(item, str) and item.strip() for item in LIMITATIONS))
        joined = " ".join(LIMITATIONS).lower()
        for keyword in (
            "l0 research prototype",
            "not_released",
            "insulation coordination",
            "partial-discharge",
            "no standards",
            "uniform-field",
            "fringing",
            "parallel-plate",
            "skin",
            "common-mode",
            "l4",
        ):
            self.assertIn(keyword, joined, f"LIMITATIONS missing keyword {keyword!r}")

    def test_all_results_share_research_metadata_and_units(self) -> None:
        results = [
            parallel_plate_uniform_field(800.0, 2e-4, 3.0, 20e6),
            parallel_plate_capacitance(1e-4, 2e-4, 3.0),
            clearance_creepage_margin(2e-3, 1.5e-3),
            parallel_wire_loop_partial_inductance(0.05, 0.002, 0.00025),
            wide_sheet_return_loop_inductance(0.05, 2e-4, 0.01),
            common_mode_displacement_current(1e5, 100.0, 1e-11),
        ]
        self.assertEqual(len(results), 6)
        for result in results:
            with self.subTest(result=type(result).__name__):
                payload = result.as_dict()
                for key in (
                    "formula",
                    "formula_source",
                    "inputs",
                    "units",
                    "warnings",
                    "research_status",
                    "evidence_tier",
                    "hardware_status",
                    "compliance_or_design_release_conclusion",
                ):
                    self.assertIn(key, payload)
                self.assertEqual(payload["research_status"], "L0_RESEARCH_PROTOTYPE_ONLY")
                self.assertEqual(payload["evidence_tier"], "L0")
                self.assertEqual(payload["hardware_status"], "NOT_RELEASED")
                self.assertIsNone(payload["compliance_or_design_release_conclusion"])
                self.assertTrue(payload["formula"].strip())
                self.assertTrue(payload["formula_source"].strip())
                self.assertGreaterEqual(len(payload["warnings"]), 2)
                joined = " ".join(payload["warnings"])
                self.assertIn("L0 research prototype only", joined)
                self.assertIn("NOT_RELEASED", joined)
                self.assertIn("explicit caller-supplied", joined)
                self.assertIn("no pass/fail", joined)
                # every numeric output/input scalar has a unit entry and all values are finite
                for key, value in payload.items():
                    if isinstance(value, float):
                        self.assertTrue(math.isfinite(value), f"{key} is not finite")
                for key in payload["inputs"]:
                    self.assertIn(key, payload["units"])
                for key, value in payload.items():
                    if isinstance(value, float):
                        self.assertIn(key, payload["units"], f"missing unit for {key}")
                self.assertEqual(payload["inputs"], result.inputs)
                json.dumps(payload, allow_nan=False)
                # frozen dataclass
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(result, "formula", "mutated")  # type: ignore[misc]
                # returned copies are not aliased
                payload["inputs"]["mutated"] = 1.0
                self.assertNotIn("mutated", result.inputs)


# ---------------------------------------------------------------------------
# Artifact validation
# ---------------------------------------------------------------------------


class TestInsulationEmcArtifacts(unittest.TestCase):
    payload: dict[str, Any]
    markdown: str
    computed: dict[str, dict[str, Any]]
    rejected: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        if not ARTIFACT_JSON.is_file():
            raise AssertionError(f"artifact JSON missing: {ARTIFACT_JSON}")
        if not ARTIFACT_MD.is_file():
            raise AssertionError(f"artifact Markdown missing: {ARTIFACT_MD}")
        payload = _load_strict_json(ARTIFACT_JSON)
        if not isinstance(payload, dict):
            raise AssertionError("artifact must be a JSON object")
        cls.payload = payload
        cls.markdown = ARTIFACT_MD.read_text(encoding="utf-8")
        cls.computed = {entry["example_id"]: entry for entry in payload["computed_examples"]}
        cls.rejected = {entry["example_id"]: entry for entry in payload["rejected_examples"]}

    # -- structure ---------------------------------------------------------
    def test_top_level_structure_size_and_finite_numbers(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertGreater(ARTIFACT_JSON.stat().st_size, 20000)
        self.assertGreater(ARTIFACT_MD.stat().st_size, 10000)
        for key in (
            "schema_version",
            "artifact",
            "artifact_markdown",
            "module",
            "module_version",
            "generated_by",
            "generated_on",
            "research_status",
            "evidence_tier",
            "hardware_status",
            "parameter_class",
            "disclaimer",
            "datasets",
            "units",
            "formulas",
            "assumptions",
            "summary",
            "computed_examples",
            "rejected_examples",
            "limitations",
            "reproduction",
        ):
            self.assertIn(key, self.payload)
        self.assertEqual(self.payload["schema_version"], "1.0")
        self.assertEqual(self.payload["artifact"], "artifacts/analytical/insulation_emc_examples_v018.json")
        self.assertEqual(self.payload["artifact_markdown"], "artifacts/analytical/insulation_emc_examples_v018.md")
        self.assertEqual(self.payload["module"], "planarmag.analytical.insulation_emc")
        self.assertEqual(self.payload["module_version"], "0.1.8")
        self.assertEqual(self.payload["generated_on"], "2026-12-29")
        self.assertEqual(self.payload["research_status"], RESEARCH_STATUS)
        self.assertEqual(self.payload["evidence_tier"], "L0")
        self.assertEqual(self.payload["hardware_status"], "NOT_RELEASED")
        self.assertEqual(self.payload["parameter_class"], PARAMETER_CLASS)
        disclaimer = self.payload["disclaimer"]
        self.assertIn("ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY", disclaimer)
        self.assertIn("NOT insulation coordination", disclaimer)
        self.assertIn("NOT a compliance or design-release conclusion", disclaimer)
        self.assertIn("NOT_RELEASED", disclaimer)
        self.assertIn("l4", " ".join(self.payload["limitations"]).lower())
        for number in _iter_numbers(self.payload):
            self.assertTrue(math.isfinite(number), f"non-finite number in artifact: {number!r}")
        json.dumps(self.payload, allow_nan=False)

        summary = self.payload["summary"]
        self.assertEqual(summary["computed_examples"], len(self.payload["computed_examples"]))
        self.assertEqual(summary["rejected_examples"], len(self.payload["rejected_examples"]))
        self.assertEqual(summary["computed_examples"], 7)
        self.assertEqual(summary["rejected_examples"], 11)
        self.assertEqual(summary["built_in_material_defaults"], 0)
        self.assertEqual(summary["built_in_standard_or_safety_limit_defaults"], 0)
        self.assertEqual(summary["compliance_or_design_release_conclusions"], 0)
        self.assertEqual(summary["l4_measurements_used"], 0)
        self.assertEqual(summary["external_datasets_used"], 0)
        self.assertEqual(self.payload["datasets"]["external_datasets_used"], 0)
        self.assertEqual(self.payload["datasets"]["l4_measurements_used"], 0)
        self.assertEqual(len(self.payload["limitations"]), len(LIMITATIONS))
        self.assertEqual(self.payload["limitations"], list(LIMITATIONS))
        self.assertGreaterEqual(len(self.payload["assumptions"]), 6)
        self.assertTrue(all(isinstance(item, str) and item.strip() for item in self.payload["assumptions"]))
        self.assertEqual(
            set(self.payload["formulas"]),
            {
                "parallel_plate_uniform_field",
                "clearance_creepage_margin",
                "parallel_plate_capacitance",
                "parallel_wire_loop_partial_inductance",
                "wide_sheet_return_loop_inductance",
                "common_mode_displacement_current",
            },
        )
        for key in (
            "voltage_v",
            "thickness_m",
            "area_m2",
            "relative_permittivity",
            "allowable_field_v_per_m",
            "electric_field_v_per_m",
            "electric_displacement_c_per_m2",
            "capacitance_per_area_f_per_m2",
            "capacitance_f",
            "safety_factor",
            "field_margin_v_per_m",
            "actual_distance_m",
            "required_distance_m",
            "margin_m",
            "relative_margin",
            "distance_ratio",
            "length_m",
            "center_spacing_m",
            "conductor_radius_m",
            "sheet_spacing_m",
            "sheet_width_m",
            "inductance_h",
            "inductance_per_length_h_per_m",
            "frequency_hz",
            "angular_frequency_rad_per_s",
            "current_a",
        ):
            self.assertIn(key, self.payload["units"])
            self.assertTrue(str(self.payload["units"][key]).strip())
        self.assertEqual(self.payload["reproduction"]["validation_command"], "python -m unittest tests.test_insulation_emc_v018 -v")

    def test_no_absolute_host_paths(self) -> None:
        json_text = ARTIFACT_JSON.read_text(encoding="utf-8")
        for label, text in (("json", json_text), ("md", self.markdown)):
            self.assertIsNone(re.search(r"[A-Za-z]:\\", text), f"{label} contains a Windows drive path")
            self.assertIsNone(re.search(r"[A-Za-z]:/(?!/)", text), f"{label} contains a drive-relative path")
            for token in ("/Users/", "/home/", "19863", "C:/", "D:/", "AppData", "Desktop", "v018_insemc_tmp"):
                self.assertNotIn(token, text, f"{label} contains host-path token {token!r}")

    # -- computed examples ---------------------------------------------------
    def test_computed_examples_recompute_through_module(self) -> None:
        self.assertEqual(set(self.computed), EXPECTED_COMPUTED_IDS)
        self.assertTrue(set(self.computed).isdisjoint(self.rejected))
        for example_id, entry in self.computed.items():
            with self.subTest(example_id=example_id):
                self.assertTrue(entry["is_illustrative"])
                self.assertTrue(entry["synthetic_parameters"])
                self.assertFalse(entry["is_real_material_or_standard_data"])
                self.assertIsNone(entry["source_dataset"])
                self.assertEqual(entry["parameter_class"], PARAMETER_CLASS)
                self.assertTrue(entry["category"].startswith("illustrative_"))
                self.assertTrue(entry["purpose"].strip())
                function_name = entry["function"]
                self.assertIn(function_name, FUNCTIONS)
                func = FUNCTIONS[function_name]
                self.assertEqual(
                    set(entry["inputs_si"]),
                    set(inspect.signature(func).parameters),
                    f"{example_id}: inputs must match function signature",
                )
                result = func(**entry["inputs_si"])
                self.assertIsInstance(result.as_dict(), dict)
                _compare_structures(self, entry["result"], result.as_dict(), example_id)
                self.assertEqual(entry["result"]["research_status"], "L0_RESEARCH_PROTOTYPE_ONLY")
                self.assertEqual(entry["result"]["evidence_tier"], "L0")
                self.assertEqual(entry["result"]["hardware_status"], "NOT_RELEASED")
                self.assertIsNone(entry["result"]["compliance_or_design_release_conclusion"])
                self.assertEqual(entry["result"]["inputs"], entry["inputs_si"])
                self.assertGreaterEqual(len(entry["result"]["warnings"]), 2)
                self.assertEqual(len(entry["example_warnings"]), 2)
                self.assertTrue(entry["example_warnings"][0].startswith("ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY"))
                self.assertTrue(all(isinstance(w, str) and w.strip() for w in entry["example_warnings"]))
                # every numeric result is finite and every number has a unit
                for key, value in entry["result"].items():
                    if isinstance(value, float):
                        self.assertTrue(math.isfinite(value), f"{example_id}.{key}")
                        self.assertIn(key, entry["result"]["units"])

    def test_rejected_examples_replay_verbatim(self) -> None:
        self.assertEqual(set(self.rejected), EXPECTED_REJECTED_IDS)
        for example_id, entry in self.rejected.items():
            with self.subTest(example_id=example_id):
                self.assertEqual(entry["status"], "rejected")
                self.assertEqual(entry["category"], "input_validation_rejection")
                self.assertEqual(entry["parameter_class"], PARAMETER_CLASS)
                self.assertIsNone(entry["result"])
                self.assertTrue(entry["no_numeric_outputs_recorded"])
                self.assertIn(entry["base_example_id"], self.computed)
                self.assertIn(entry["function"], FUNCTIONS)
                self.assertTrue(entry["reason"].strip())
                self.assertTrue(entry["override_arguments"] or entry["omit_arguments"])
                base = self.computed[entry["base_example_id"]]
                # the valid base call itself must succeed
                base_result = FUNCTIONS[entry["function"]](**base["inputs_si"])
                self.assertIsNotNone(base_result)
                with self.assertRaises(Exception) as ctx:
                    _call_example(
                        entry["function"],
                        base["inputs_si"],
                        entry["override_arguments"],
                        entry["omit_arguments"],
                    )
                self.assertEqual(type(ctx.exception).__name__, entry["error_type"], example_id)
                if entry["error_type"] == "TypeError":
                    for omitted in entry["omit_arguments"]:
                        self.assertIn(omitted, str(ctx.exception))
                else:
                    self.assertEqual(str(ctx.exception), entry["error_message"], example_id)
                self.assertTrue(entry["error_message"].strip())
                self.assertGreaterEqual(len(entry["warnings"]), 2)
                self.assertTrue(any("Deliberate invalid-input example" in w for w in entry["warnings"]))
                self.assertTrue(any("ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY" in w for w in entry["warnings"]))
                json.dumps(entry, allow_nan=False)

    def test_hand_picked_expected_values(self) -> None:
        uniform = self.computed["illustrative_uniform_field_safety_factor"]
        self.assertEqual(
            uniform["inputs_si"],
            {"voltage_v": 800.0, "thickness_m": 0.0002, "relative_permittivity": 3.0, "allowable_field_v_per_m": 20000000.0},
        )
        res = uniform["result"]
        self.assertEqual(res["electric_field_v_per_m"], 4e6)
        self.assertTrue(_rel_close(res["electric_displacement_c_per_m2"], EPS0 * 3.0 * 4e6))
        self.assertTrue(_rel_close(res["capacitance_per_area_f_per_m2"], EPS0 * 3.0 / 2e-4))
        self.assertEqual(res["safety_factor"], 5.0)
        self.assertEqual(res["field_margin_v_per_m"], 16e6)

        cap = self.computed["illustrative_parallel_plate_capacitance"]
        self.assertEqual(cap["inputs_si"], {"area_m2": 1e-4, "thickness_m": 0.0002, "relative_permittivity": 3.0})
        self.assertTrue(_rel_close(cap["result"]["capacitance_f"], EPS0 * 3.0 * 1e-4 / 2e-4))
        self.assertTrue(_rel_close(cap["result"]["capacitance_per_area_f_per_m2"], EPS0 * 3.0 / 2e-4))

        pos = self.computed["illustrative_clearance_creepage_positive_margin"]["result"]
        self.assertTrue(_rel_close(pos["margin_m"], 5e-4))
        self.assertTrue(_rel_close(pos["relative_margin"], 1.0 / 3.0))
        self.assertTrue(_rel_close(pos["distance_ratio"], 4.0 / 3.0))
        neg = self.computed["illustrative_clearance_creepage_negative_margin"]["result"]
        self.assertTrue(_rel_close(neg["margin_m"], -3e-4))
        self.assertTrue(_rel_close(neg["relative_margin"], -0.2))
        self.assertTrue(_rel_close(neg["distance_ratio"], 0.8))

        wire = self.computed["illustrative_parallel_wire_loop_inductance"]["result"]
        wire_lp = 4e-7 * (math.log(8.0) + 0.25)
        self.assertTrue(_rel_close(wire["inductance_per_length_h_per_m"], wire_lp))
        self.assertTrue(_rel_close(wire["inductance_h"], wire_lp * 0.05))

        sheet = self.computed["illustrative_wide_sheet_return_loop_inductance"]["result"]
        sheet_lp = MU0 * 2e-4 / 0.01
        self.assertTrue(_rel_close(sheet["inductance_per_length_h_per_m"], sheet_lp))
        self.assertTrue(_rel_close(sheet["inductance_h"], sheet_lp * 0.05))

        cm = self.computed["illustrative_common_mode_displacement_current"]["result"]
        omega = 2.0 * math.pi * 1e5
        self.assertTrue(_rel_close(cm["angular_frequency_rad_per_s"], omega))
        self.assertTrue(_rel_close(cm["current_a"], omega * 1e-11 * 100.0))

    # -- markdown ------------------------------------------------------------
    def test_markdown_mirrors_numbers_and_disclaimers(self) -> None:
        md = self.markdown
        for token in (
            "NOT_RELEASED",
            "L0_RESEARCH_PROTOTYPE_ONLY",
            "ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY",
            "src/planarmag/analytical/insulation_emc.py",
            "artifacts/analytical/insulation_emc_examples_v018.json",
            "artifacts/analytical/insulation_emc_examples_v018.md",
            "NOT insulation coordination",
            "partial-discharge",
            "EMC",
            "clearance/creepage",
            "no IEC/UL/IPC",
            "compliance_or_design_release_conclusion=null",
            "python -m unittest tests.test_insulation_emc_v018 -v",
            "NOT a pass/fail or design-release conclusion",
        ):
            self.assertIn(token, md, f"markdown missing {token!r}")
        for example_id in EXPECTED_COMPUTED_IDS | EXPECTED_REJECTED_IDS:
            self.assertIn(example_id, md, f"markdown missing example id {example_id!r}")
        # every scalar numeric result in the JSON appears in the Markdown using the same .9g format
        skip = {
            "formula",
            "formula_source",
            "inputs",
            "units",
            "warnings",
            "research_status",
            "evidence_tier",
            "hardware_status",
            "compliance_or_design_release_conclusion",
        }
        for example_id, entry in self.computed.items():
            for key, value in entry["result"].items():
                if key in skip:
                    continue
                self.assertIn(f"| `{key}` | {_fmt(value)} |", md, f"markdown missing {example_id}.{key}")
        # formulas and verbatim error messages appear
        for formula in self.payload["formulas"].values():
            self.assertIn(formula, md)
        for entry in self.rejected.values():
            self.assertIn(entry["error_message"].replace("|", "\\|"), md)
        self.assertNotIn("fabrication-ready", md.lower())
        self.assertNotIn("safe to energize", md.lower())
        json_limitations = " ".join(self.payload["limitations"])
        self.assertIn("NOT_RELEASED", json_limitations)


# ---------------------------------------------------------------------------
# Research document and read-only behavior
# ---------------------------------------------------------------------------


class TestResearchDocument(unittest.TestCase):
    def test_document_exists_and_covers_required_sections(self) -> None:
        self.assertTrue(DOC_RESEARCH.is_file(), f"missing research document: {DOC_RESEARCH}")
        text = DOC_RESEARCH.read_text(encoding="utf-8")
        self.assertGreater(len(text), 2000)
        for token in (
            "L0_RESEARCH_PROTOTYPE_ONLY",
            "ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY",
            "NOT_RELEASED",
            "E = V / d",
            "C = ε0 εr A / d",
            "L_loop ≈",
            "I_cm = ω C V",
            "clearance",
            "creepage",
            "EMC",
            "局部放电",
            "L4",
            "适用域",
            "限制",
            "合规/设计放行结论",
            "不输出",
            "python -m unittest tests.test_insulation_emc_v018 -v",
            "insulation_emc.py",
            "insulation_emc_examples_v018.json",
        ):
            self.assertIn(token, text, f"research document missing {token!r}")
        self.assertIsNone(re.search(r"[A-Za-z]:\\", text))
        self.assertIsNone(re.search(r"[A-Za-z]:/(?!/)", text))
        for host_token in ("/Users/", "/home/", "19863", "AppData", "Desktop", "v018_insemc_tmp"):
            self.assertNotIn(host_token, text)
        lowered = text.lower()
        self.assertNotIn("fabrication-ready", lowered)
        self.assertNotIn("safe to energize", lowered)
        # textbook source framing, no fabricated literature citation markers
        self.assertIn("教科书", text)
        self.assertNotIn("doi:", lowered)


class TestNoSideEffects(unittest.TestCase):
    @staticmethod
    def _snapshot_paths() -> list[Path]:
        paths: list[Path] = [
            MODULE_PATH,
            ARTIFACT_JSON,
            ARTIFACT_MD,
            DOC_RESEARCH,
            Path(ie.__file__),
            *OLD_ARTIFACTS,
        ]
        if DATABASES_DIR.is_dir():
            paths.extend(sorted(p for p in DATABASES_DIR.rglob("*") if p.is_file()))
        if V003_DIR.is_dir():
            paths.extend(sorted(p for p in V003_DIR.rglob("*") if p.is_file()))
        # unique and existing only
        unique: list[Path] = []
        seen: set[Path] = set()
        for path in paths:
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            if path.is_file():
                unique.append(path)
        return unique

    @staticmethod
    def _db_listing() -> list[str]:
        if not DATABASES_DIR.is_dir():
            return []
        return sorted(p.relative_to(DATABASES_DIR).as_posix() for p in DATABASES_DIR.rglob("*") if p.is_file())

    def test_recomputation_does_not_modify_main_data_or_artifacts(self) -> None:
        paths = self._snapshot_paths()
        self.assertGreaterEqual(len(paths), 8)
        before = {path: path.read_bytes() for path in paths}
        db_before = self._db_listing()
        self.assertIn("simulation_factory.sqlite", db_before)
        self.assertTrue(any("v003" in path.as_posix() or path.parent == V003_DIR for path in paths))

        payload = _load_strict_json(ARTIFACT_JSON)
        computed = {entry["example_id"]: entry for entry in payload["computed_examples"]}
        for entry in payload["computed_examples"]:
            FUNCTIONS[entry["function"]](**entry["inputs_si"])
        for entry in payload["rejected_examples"]:
            base = computed[entry["base_example_id"]]
            with self.assertRaises(Exception):
                _call_example(
                    entry["function"],
                    base["inputs_si"],
                    entry["override_arguments"],
                    entry["omit_arguments"],
                )

        self.assertEqual(self._db_listing(), db_before, "a file was added to or removed from databases/")
        for path, content in before.items():
            with self.subTest(path=path.name):
                self.assertEqual(path.read_bytes(), content, f"{path} was modified by recomputation")
        self.assertEqual(
            hashlib.sha256(ARTIFACT_JSON.read_bytes()).hexdigest(),
            hashlib.sha256(before[ARTIFACT_JSON]).hexdigest(),
        )
        self.assertEqual(
            hashlib.sha256(ARTIFACT_MD.read_bytes()).hexdigest(),
            hashlib.sha256(before[ARTIFACT_MD]).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
