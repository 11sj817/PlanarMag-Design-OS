"""Offline tests for PM-DOS Studio V1 loss analyzer (T09 Dowell + analytical losses).

All tests are deterministic and offline: no FEMM/Maxwell/PLECS call, no RPC and
no network access.  External comparisons only read existing repository
artifacts.
"""

from __future__ import annotations

import ast
import copy
import json
import math
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import planarmag.studio.loss_analyzer as la  # noqa: E402
from planarmag.analytical.conductor import copper_resistivity  # noqa: E402
from planarmag.solvers.dowell.engine import (  # noqa: E402
    FoilLayer,
    dowell_foil_factor,
    dowell_harmonic_loss,
    foil_layer_sequence_loss,
)

RHO_20 = 1.724e-8
MU_0 = 4.0e-7 * math.pi


def make_project(
    sequence: str = "PSPS",
    *,
    frequency_hz: float = 100_000.0,
    thickness_m: float = 5.0e-4,
    width_m: float = 0.01,
    mean_turn_length_m: float = 0.1,
    primary_turns: int = 2,
    secondary_turns: int = 2,
    parallel_primary: int = 1,
    parallel_secondary: int = 1,
    primary_current_rms_a: float = 1.0,
    secondary_current_rms_a: float = 1.0,
) -> dict:
    return {
        "frequency_hz": frequency_hz,
        "winding": {
            "sequence": sequence,
            "primary_turns": primary_turns,
            "secondary_turns": secondary_turns,
            "parallel_primary": parallel_primary,
            "parallel_secondary": parallel_secondary,
            "primary_current_rms_a": primary_current_rms_a,
            "secondary_current_rms_a": secondary_current_rms_a,
            "foil_thickness_m": thickness_m,
            "foil_width_m": width_m,
            "mean_turn_length_m": mean_turn_length_m,
            "copper_resistivity_ohm_m": RHO_20,
        },
    }


def by_source(result: dict, source: str) -> list[dict]:
    return [row for row in result["comparisons"] if row["source"] == source]


class TestLayerResolvedDowell(unittest.TestCase):
    def test_contract_shape_alias_json_and_no_solver(self) -> None:
        project = make_project("PSPS")
        project["harmonics"] = {
            "components": {1: 1.0, 3: 0.3},
            "i_rms_total_a": math.sqrt(1.09),
        }
        original = copy.deepcopy(project)
        with mock.patch.object(socket, "socket", side_effect=AssertionError("socket must not be used")), mock.patch.object(
            subprocess, "Popen", side_effect=AssertionError("subprocess must not be used")
        ):
            result = la.analyze_losses(project)
        self.assertEqual(project, original, "analyze_losses must not mutate its input")
        required = {
            "ok",
            "status",
            "summary",
            "layers",
            "layer_table",
            "harmonics",
            "comparisons",
            "comparison_table",
            "limitations",
            "warnings",
            "hardware",
        }
        self.assertTrue(required.issubset(result.keys()))
        self.assertTrue(result["ok"])
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        self.assertEqual(result["summary"]["hardware"], "NOT_RELEASED")
        self.assertEqual(result["status"], "VALID")
        self.assertIs(la.compare_loss_models, la.analyze_losses)
        self.assertEqual(len(result["layers"]), 4)
        self.assertEqual(len(result["layer_table"]), 4)
        self.assertEqual(result["layers"], result["layer_table"])
        self.assertEqual(result["summary"]["copper_model_method"], "layer_resolved")
        self.assertTrue(result["summary"]["layer_resolved_used"])
        self.assertGreater(result["summary"]["f_r_total"], 1.0)
        self.assertGreater(result["summary"]["p_cu_total_w"], 0.0)
        self.assertTrue(any("Dowell 1-D" in x for x in result["limitations"]))
        self.assertTrue(any("gap" in x.lower() for x in result["limitations"]))
        self.assertTrue(any("NOT_RELEASED" in x for x in result["limitations"]))
        # Strict JSON serialization (no NaN/Inf).
        encoded = json.dumps(result, allow_nan=False)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["hardware"], "NOT_RELEASED")
        self.assertEqual(decoded["comparison_summary"]["solver_invoked"], False)

    def test_module_imports_only_stdlib_and_allowed_planarmag_engines(self) -> None:
        source = Path(la.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        forbidden = {
            "femm",
            "pyfemm",
            "win32com",
            "requests",
            "urllib",
            "socket",
            "subprocess",
            "planarmag.solvers.femm",
            "planarmag.solvers.maxwell",
            "planarmag.solvers.plecs",
        }
        self.assertTrue(imported.isdisjoint(forbidden), f"forbidden imports: {imported & forbidden}")
        allowed = {
            "__future__",
            "csv",
            "hashlib",
            "json",
            "math",
            "re",
            "pathlib",
            "typing",
            "planarmag",
        }
        self.assertTrue(imported.issubset(allowed), f"unexpected imports: {imported - allowed}")

    def test_four_layer_sequences_direction_and_engine_equivalence(self) -> None:
        results = {}
        for seq in ("PPSS", "SPPS", "PSSP", "PSPS"):
            result = la.analyze_losses(make_project(seq))
            self.assertEqual(result["summary"]["copper_model_method"], "layer_resolved")
            self.assertEqual(result["summary"]["layer_count"], 4)
            results[seq] = result
        self.assertEqual(results["PPSS"]["summary"]["topology"], "block")
        self.assertEqual(results["SPPS"]["summary"]["topology"], "partial")
        self.assertEqual(results["PSSP"]["summary"]["topology"], "partial")
        self.assertEqual(results["PSPS"]["summary"]["topology"], "interleaved")
        fr = {seq: r["summary"]["f_r_total"] for seq, r in results.items()}
        pcu = {seq: r["summary"]["p_cu_total_w"] for seq, r in results.items()}
        self.assertGreater(fr["PPSS"], fr["SPPS"])
        self.assertGreater(fr["PPSS"], fr["PSPS"])
        self.assertLessEqual(fr["PSPS"], fr["SPPS"])
        self.assertLess(pcu["PSPS"], pcu["PPSS"])
        # Exact agreement with the existing layer-resolved engine for one sequence.
        layers = [FoilLayer(f"L{i+1}", 5e-4, 0.01, s) for i, s in enumerate([1, -1, 1, -1])]
        engine = foil_layer_sequence_loss(layers, 100_000.0, rho_ohm_m=RHO_20)
        self.assertAlmostEqual(fr["PSPS"], engine["f_r_total"], places=12)
        self.assertAlmostEqual(pcu["PSPS"], engine["total_p_ac_w_per_m"] * 0.1, places=12)
        self.assertEqual(
            [row["layer_id"] for row in results["PSPS"]["layers"]],
            ["P1", "S1", "P2", "S2"],
        )
        shares = [row["loss_share"] for row in results["PSPS"]["layers"]]
        self.assertAlmostEqual(sum(shares), 1.0, places=12)
        self.assertTrue(all(row["f_r"] >= 1.0 - 1e-12 for row in results["PPSS"]["layers"]))

    def test_multilayer_6_8_16_sequences_and_repeat_syntax(self) -> None:
        cases = [
            ("PPPSSS", 3, 3),
            ("PSPSPS", 3, 3),
            ("PPPPSSSS", 4, 4),
            ("PSPSPSPS", 4, 4),
            ("SPPS×2", 4, 4),
            ("SPPSx2", 4, 4),
            ("PPPPPPPPSSSSSSSS", 8, 8),
            ("PSPSPSPSPSPSPSPS", 8, 8),
            ("SPPS×4", 8, 8),
        ]
        for seq, np_, ns_ in cases:
            with self.subTest(seq=seq):
                result = la.analyze_losses(
                    make_project(
                        seq,
                        primary_turns=np_,
                        secondary_turns=ns_,
                        primary_current_rms_a=1.0,
                        secondary_current_rms_a=1.0,
                    )
                )
                n_layers = 6 if len(seq) == 6 and "×" not in seq and "x" not in seq else (
                    8 if seq in ("PPPPSSSS", "PSPSPSPS", "SPPS×2", "SPPSx2") else 16
                )
                self.assertEqual(result["summary"]["layer_count"], n_layers)
                self.assertEqual(len(result["layers"]), n_layers)
                self.assertNotEqual(result["status"], "UNVERIFIED")
                self.assertEqual(result["summary"]["copper_model_method"], "layer_resolved")
                self.assertGreater(result["summary"]["f_r_total"], 1.0)
                self.assertTrue(math.isfinite(result["summary"]["p_cu_total_w"]))
        block8 = la.analyze_losses(make_project("PPPPSSSS", primary_turns=4, secondary_turns=4))
        inter8 = la.analyze_losses(make_project("PSPSPSPS", primary_turns=4, secondary_turns=4))
        self.assertEqual(block8["summary"]["topology"], "block")
        self.assertEqual(inter8["summary"]["topology"], "interleaved")
        self.assertGreater(block8["summary"]["f_r_total"], inter8["summary"]["f_r_total"])

    def test_frequency_and_thickness_monotonicity_and_high_delta_stability(self) -> None:
        low_f = la.analyze_losses(make_project("PSPS", frequency_hz=50_000.0))
        high_f = la.analyze_losses(make_project("PSPS", frequency_hz=200_000.0))
        self.assertGreater(high_f["summary"]["f_r_total"], low_f["summary"]["f_r_total"])
        self.assertGreater(high_f["summary"]["p_cu_total_w"], low_f["summary"]["p_cu_total_w"])
        thin = la.analyze_losses(make_project("PSPS", frequency_hz=200_000.0, thickness_m=50e-6))
        thick = la.analyze_losses(make_project("PSPS", frequency_hz=200_000.0, thickness_m=150e-6))
        self.assertGreater(thick["summary"]["f_r_total"], thin["summary"]["f_r_total"])
        # High penetration ratio: engine uses scaled basis; result must stay finite and physical.
        extreme = la.analyze_losses(make_project("PSPS", frequency_hz=1_000_000.0, thickness_m=1.0e-3))
        self.assertEqual(extreme["summary"]["copper_model_method"], "layer_resolved")
        self.assertGreater(extreme["summary"]["f_r_total"], 1.0)
        self.assertTrue(math.isfinite(extreme["summary"]["p_cu_total_w"]))
        self.assertGreater(extreme["summary"]["penetration_ratio_delta"], 10.0)
        json.dumps(extreme, allow_nan=False)

    def test_temperature_and_conductivity_resolution(self) -> None:
        p100 = make_project("PSPS")
        p100["winding"].pop("copper_resistivity_ohm_m")
        p100["winding"]["copper_temperature_c"] = 100.0
        r100 = la.analyze_losses(p100)
        self.assertAlmostEqual(r100["summary"]["rho_ohm_m"], copper_resistivity(100.0), places=15)
        self.assertEqual(r100["summary"]["copper_temperature_c"], 100.0)
        self.assertIn("copper_resistivity(T)", r100["summary"]["rho_source"])
        p_sigma = make_project("PSPS")
        p_sigma["winding"].pop("copper_resistivity_ohm_m")
        p_sigma["winding"]["sigma_s_m"] = 58.0e6
        r_sigma = la.analyze_losses(p_sigma)
        self.assertAlmostEqual(r_sigma["summary"]["rho_ohm_m"], 1.0 / 58.0e6, places=18)
        self.assertAlmostEqual(r_sigma["summary"]["conductivity_s_m"], 58.0e6, places=6)
        p_default = make_project("PSPS")
        p_default["winding"].pop("copper_resistivity_ohm_m")
        r_default = la.analyze_losses(p_default)
        self.assertAlmostEqual(r_default["summary"]["rho_ohm_m"], RHO_20, places=18)
        self.assertTrue(any("assumed copper rho at 20 degC" in w for w in r_default["warnings"]))
        self.assertGreater(r100["summary"]["p_cu_total_w"], 0.0)

    def test_explicit_layer_specs_and_per_layer_currents(self) -> None:
        project = {
            "frequency_hz": 100_000.0,
            "winding": {
                "foil_thickness_m": 5e-4,
                "foil_width_m": 0.01,
                "mean_turn_length_m": 0.1,
                "copper_resistivity_ohm_m": RHO_20,
                "layers": [
                    {"id": "P1", "side": "P", "turns": 1, "current_rms_a": 1.0, "direction": 1},
                    {"id": "S1", "side": "S", "turns": 1, "current_rms_a": 1.0, "direction": -1},
                    {"id": "P2", "side": "P", "turns": 1, "current_rms_a": 1.0, "direction": 1},
                    {"id": "S2", "side": "S", "turns": 1, "current_rms_a": 1.0, "direction": -1},
                ],
            },
        }
        result = la.analyze_losses(project)
        self.assertEqual(result["summary"]["copper_model_method"], "layer_resolved")
        self.assertEqual(result["summary"]["layer_count"], 4)
        self.assertEqual([row["layer_id"] for row in result["layers"]], ["P1", "S1", "P2", "S2"])
        self.assertAlmostEqual(result["summary"]["f_r_total"], 2.3553389420275654, places=10)
        self.assertEqual(result["summary"]["layer_resolved_used"], True)


class TestHarmonics(unittest.TestCase):
    def test_explicit_harmonics_superposition_parseval_dc_and_layer_totals(self) -> None:
        project = make_project("PSPS")
        components = {1: 1.0, 3: 0.3, 5: 0.1}
        project["harmonics"] = {
            "components": components,
            "dc_current_a": 0.2,
            "i_rms_total_a": math.sqrt(sum(v * v for v in components.values()) + 0.2**2),
        }
        result = la.analyze_losses(project)
        harmonics = result["harmonics"]
        self.assertEqual(harmonics["source"], "explicit_harmonic_spectrum")
        self.assertFalse(harmonics["assumed_sinusoidal"])
        self.assertEqual(harmonics["parseval"]["checked"], True)
        self.assertEqual(harmonics["parseval"]["consistent"], True)
        self.assertAlmostEqual(harmonics["parseval"]["relative_error"], 0.0, places=12)
        self.assertAlmostEqual(harmonics["thd_percent"], 100.0 * math.sqrt(0.3**2 + 0.1**2), places=10)
        rows = {row["h"]: row for row in harmonics["components"]}
        self.assertEqual(sorted(rows), [1, 3, 5])
        # Recompute each harmonic from the existing engine (superposition / Dowell F_R weighting).
        rho, t, w, mlt, f = RHO_20, 5e-4, 0.01, 0.1, 100_000.0
        base_f_r = foil_layer_sequence_loss(
            [FoilLayer(f"L{i}", t, w, s) for i, s in enumerate([1, -1, 1, -1])], f, rho_ohm_m=rho
        )
        base_pdc = base_f_r["total_p_dc_w_per_m"] * mlt
        base_total = base_f_r["total_p_ac_w_per_m"] * mlt
        expected_loss = {1: base_total}
        for h in (3, 5):
            res = foil_layer_sequence_loss(
                [FoilLayer(f"L{i}", t, w, s) for i, s in enumerate([1, -1, 1, -1])], h * f, rho_ohm_m=rho
            )
            expected_loss[h] = res["total_p_ac_w_per_m"] * mlt * (components[h] / components[1]) ** 2
        for h in (1, 3, 5):
            self.assertAlmostEqual(rows[h]["loss_w"], expected_loss[h], places=14)
            self.assertAlmostEqual(rows[h]["f_r_effective"], foil_layer_sequence_loss(
                [FoilLayer(f"L{i}", t, w, s) for i, s in enumerate([1, -1, 1, -1])], h * f, rho_ohm_m=rho
            )["f_r_total"], places=12)
        self.assertAlmostEqual(harmonics["dc"]["loss_w"], base_pdc * 0.2**2, places=14)
        total = sum(expected_loss.values()) + base_pdc * 0.2**2
        self.assertAlmostEqual(harmonics["total_copper_loss_w"], total, places=14)
        self.assertAlmostEqual(sum(row["loss_share"] for row in harmonics["components"]) + harmonics["dc"]["loss_share"], 1.0, places=12)
        self.assertEqual(harmonics["per_layer_applied"], True)
        layer_total = sum(row["p_harmonic_total_w"] for row in result["layers"])
        self.assertAlmostEqual(layer_total, total, places=12)
        for row in result["layers"]:
            self.assertAlmostEqual(row["p_harmonic_total_w"], total / 4.0, places=13)
            self.assertAlmostEqual(row["f_r_harmonic_effective"], row["p_harmonic_total_w"] / row["p_dc_w"], places=12)
        self.assertAlmostEqual(result["summary"]["p_cu_harmonic_total_w"], total, places=14)
        # Fundamental summary stays the fundamental-frequency result.
        self.assertAlmostEqual(result["summary"]["p_cu_total_w"], base_total, places=14)

    def test_parseval_mismatch_and_malformed_spectra_rejected(self) -> None:
        base = make_project("PSPS")
        cases = [
            {"1": 1.0, "3": 0.3, "i_rms_total_a": 1.0},  # inconsistent declared RMS
            {0: 0.2, 3: 0.3},  # missing required fundamental h=1
            {1: 1.0, 3: -0.1},  # negative harmonic
            {1: 1.0, 2.5: 0.1},  # non-integer harmonic order
            {1: 1.0, "foo": 0.1},  # unknown key
            {1: 1.0, 3: 0.2, "dc_a": 0.1, 0: 0.2},  # conflicting DC
        ]
        for spec in cases:
            with self.subTest(spec=spec):
                p = copy.deepcopy(base)
                p["harmonics"] = spec
                with self.assertRaises(ValueError):
                    la.analyze_losses(p)

    def test_missing_harmonics_defaults_to_sinusoidal_assumption(self) -> None:
        result = la.analyze_losses(make_project("PSPS"))
        h = result["harmonics"]
        self.assertEqual(h["source"], "assumed_sinusoidal_fundamental")
        self.assertTrue(h["assumed_sinusoidal"])
        self.assertEqual([row["h"] for row in h["components"]], [1])
        self.assertEqual(h["dc"]["i_dc_a"], 0.0)
        self.assertEqual(h["thd_percent"], 0.0)
        self.assertAlmostEqual(h["total_copper_loss_w"], result["summary"]["p_cu_total_w"], places=14)
        self.assertTrue(any("Harmonic input missing" in w for w in result["warnings"]))
        self.assertEqual(result["status"], "WARN")

    def test_rectangular_and_trapezoidal_waveforms_fourier_and_parseval(self) -> None:
        rect = make_project("PSPS")
        rect["waveform"] = {
            "type": "rectangular",
            "i_amplitude_a": 10.0,
            "duty": 0.4,
            "max_harmonic": 100,
        }
        r_rect = la.analyze_losses(rect)
        h = r_rect["harmonics"]
        self.assertEqual(h["source"], "generated_rectangular_waveform")
        self.assertAlmostEqual(h["dc"]["i_dc_a"], 4.0, places=12)
        self.assertEqual(h["parseval"]["checked"], True)
        self.assertEqual(h["parseval"]["consistent"], True)
        self.assertLess(h["parseval"]["relative_error"], 0.02)
        self.assertEqual(len(h["components"]), 80)  # h=5,10,... are zero for duty=0.4
        first = h["components"][0]
        self.assertEqual(first["h"], 1)
        self.assertAlmostEqual(first["i_rms_a"], math.sqrt(2.0) * 10.0 * math.sin(0.4 * math.pi) / math.pi, places=12)
        self.assertAlmostEqual(h["parseval"]["dc_rms_a"], 4.0, places=12)
        self.assertAlmostEqual(
            h["parseval"]["spectrum_total_rms_a"],
            math.sqrt(sum(row["i_rms_a"] ** 2 for row in h["components"]) + 4.0**2),
            places=12,
        )
        self.assertAlmostEqual(h["parseval"]["declared_total_rms_a"], 10.0 * math.sqrt(0.4), places=12)
        self.assertGreater(h["parseval"]["tail_energy_fraction"], 0.0)
        self.assertGreater(h["total_copper_loss_w"], r_rect["summary"]["p_cu_total_w"])
        json.dumps(r_rect, allow_nan=False)

        trap = make_project("PSPS")
        trap["waveform"] = {
            "type": "trapezoidal",
            "i_amplitude_a": 10.0,
            "duty": 0.5,
            "rise_time_s": 1.0e-6,  # 0.1 of period at 100 kHz
            "max_harmonic": 100,
        }
        r_trap = la.analyze_losses(trap)
        h_trap = r_trap["harmonics"]
        self.assertEqual(h_trap["source"], "generated_trapezoidal_waveform")
        self.assertAlmostEqual(h_trap["waveform"]["rise_time_fraction"], 0.1, places=12)
        self.assertAlmostEqual(h_trap["dc"]["i_dc_a"], 10.0 * (0.5 - 0.1), places=12)
        h1 = h_trap["components"][0]
        expected_h1 = (
            math.sqrt(2.0) * 10.0 * abs(math.sin(math.pi * 0.1) * math.sin(math.pi * (0.5 - 0.1)))
            / (math.pi**2 * 1**2 * 0.1)
        )
        self.assertAlmostEqual(h1["i_rms_a"], expected_h1, places=12)
        self.assertEqual(h_trap["parseval"]["consistent"], True)
        self.assertLess(h_trap["parseval"]["relative_error"], 0.01)
        self.assertAlmostEqual(h_trap["parseval"]["declared_total_rms_a"], 10.0 * math.sqrt(0.5 - 4.0 * 0.1 / 3.0), places=12)
        self.assertGreater(h_trap["total_copper_loss_w"], 0.0)

        # Invalid explicit waveform parameters are rejected, never defaulted.
        for wf in (
            {"type": "rectangular", "i_amplitude_a": 10.0, "duty": 0.0},
            {"type": "rectangular", "i_amplitude_a": 10.0, "duty": 1.2},
            {"type": "rectangular", "i_amplitude_a": 10.0, "duty": 0.4, "rise_time_s": 1e-6},
            {"type": "trapezoidal", "i_amplitude_a": 10.0, "duty": 0.5},
            {"type": "trapezoidal", "i_amplitude_a": 10.0, "duty": 0.2, "rise_fraction": 0.15},
            {"type": "triangular", "i_amplitude_a": 10.0, "duty": 0.5},
        ):
            with self.subTest(wf=wf):
                p = make_project("PSPS")
                p["waveform"] = wf
                with self.assertRaises(ValueError):
                    la.analyze_losses(p)
        p = make_project("PSPS")
        p["waveform"] = {"type": "rectangular", "i_amplitude_a": 10.0, "duty": 0.4}
        p["harmonics"] = {1: 1.0}
        with self.assertRaises(ValueError):
            la.analyze_losses(p)

    def test_classical_fallback_harmonic_uses_dowell_harmonic_engine(self) -> None:
        # Multi-turn fallback project with explicit spectrum.
        project = {
            "frequency_hz": 100_000.0,
            "winding": {
                "sequence": "SPPS",
                "primary_turns": 4,
                "secondary_turns": 1,
                "parallel_primary": 1,
                "parallel_secondary": 2,
                "windings": {
                    "P": {"turns_per_layer": 2, "expected_turns": 4, "connection": "series"},
                    "S": {"turns_per_layer": 1, "expected_turns": 1, "connection": "parallel"},
                },
                "layer_currents_a": {"P1": 2.17, "P2": 2.17, "S1": 4.17, "S2": 4.17},
                "current_direction": {"P1": 1, "P2": 1, "S1": -1, "S2": -1},
                "foil_thickness_m": 70e-6,
                "foil_width_m": 0.006,
                "mean_turn_length_m": 0.055,
                "sigma_s_m": 58e6,
            },
            "harmonics": {"1": 1.0, "3": 0.25, "i_rms_total_a": math.sqrt(1.0 + 0.0625)},
        }
        result = la.analyze_losses(project)
        self.assertEqual(result["summary"]["copper_model_method"], "classical_fallback")
        self.assertEqual(result["status"], "UNVERIFIED" if result["summary"]["core_loss_status"] == "NOT_PROVIDED" else result["status"])
        self.assertNotEqual(result["status"], "VALID")
        rows = result["harmonics"]["components"]
        self.assertEqual([r["h"] for r in rows], [1, 3])
        rho = 1.0 / 58e6
        base_pdc = result["summary"]["p_dc_total_w"]
        expected = dowell_harmonic_loss(
            r_dc_ohm=base_pdc,
            thickness_m=70e-6,
            harmonics=[(1, 1.0), (3, 0.25)],
            fundamental_hz=100_000.0,
            m_layers=4,
            rho_ohm_m=rho,
            mu_r=1.0,
        )
        for expected_row, actual_row in zip(expected["harmonics"], rows):
            self.assertAlmostEqual(actual_row["loss_w"], expected_row["p_ac_w"], places=13)
            self.assertAlmostEqual(actual_row["f_r_effective"], expected_row["f_r"], places=12)
            self.assertEqual(actual_row["method"], "classical_dowell_harmonic")
        self.assertAlmostEqual(result["harmonics"]["total_copper_loss_w"], expected["total_p_ac_w"], places=13)


class TestFallbackAndMissingInputs(unittest.TestCase):
    def test_multi_turn_demo_like_project_falls_back_with_warning(self) -> None:
        project = {
            "frequency_hz": 200_000.0,
            "core": {"material": "3C95", "temperature_c": 100.0, "ve_m3": 9.6e-6, "gap_m": 0.0002},
            "winding": {
                "sequence": "SPPS",
                "layer_sequence": "SPPS",
                "layer_count": 4,
                "primary_turns": 4,
                "secondary_turns": 1,
                "parallel_primary": 1,
                "parallel_secondary": 2,
                "mean_turn_length_m": 0.055,
                "primary_current_rms_a": 2.170,
                "secondary_current_rms_a": 8.333,
                "windings": {
                    "P": {"connection": "series", "turns_per_layer": 2, "expected_turns": 4},
                    "S": {"connection": "parallel", "turns_per_layer": 1, "expected_turns": 1},
                },
                "foil_thickness_m": 70e-6,
                "foil_width_m": 0.006,
                "sigma_s_m": 58e6,
                "layer_currents_a": {"P1": 2.17, "P2": 2.17, "S1": 4.17, "S2": 4.17},
                "current_direction": {"P1": 1, "P2": 1, "S1": -1, "S2": -1},
            },
        }
        result = la.analyze_losses(project)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertEqual(result["summary"]["copper_model_method"], "classical_fallback")
        self.assertFalse(result["summary"]["layer_resolved_used"])
        self.assertEqual(result["summary"]["layer_count"], 4)
        rho = 1.0 / 58e6
        expected_fr = dowell_foil_factor(70e-6, 200_000.0, m_layers=4, rho_ohm_m=rho, mu_r=1.0)
        self.assertAlmostEqual(result["summary"]["f_r_total"], expected_fr, places=12)
        r_turn = rho * 0.055 / (0.006 * 70e-6)
        expected_pdc = sum(
            tpl * i**2 * r_turn
            for tpl, i in zip([2, 2, 1, 1], [2.17, 2.17, 4.17, 4.17])
        )
        self.assertAlmostEqual(result["summary"]["p_dc_total_w"], expected_pdc, places=12)
        self.assertAlmostEqual(result["summary"]["p_cu_total_w"], expected_fr * expected_pdc, places=12)
        self.assertTrue(any("turns_per_layer != 1" in w for w in result["warnings"]))
        self.assertTrue(any("Classical Dowell fallback (UNVERIFIED)" in w for w in result["warnings"]))
        self.assertTrue(all(row["method"] == "classical_block_fallback_not_layer_resolved" for row in result["layers"]))
        self.assertTrue(all(row["f_r"] is None for row in result["layers"]))
        # Core/gap remain separate / unverified.
        self.assertEqual(result["core"]["status"], "UNVERIFIED")
        self.assertEqual(result["gap"]["status"], "NOT_APPLIED_NO_VALIDATED_MODEL")
        self.assertIsNone(result["gap"]["f_r_gap_adjusted"])
        json.dumps(result, allow_nan=False)

    def test_repository_demo_project_loads_and_falls_back_honestly(self) -> None:
        demo = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
        if not demo.is_file():
            self.skipTest("demo project not present")
        project = json.loads(demo.read_text(encoding="utf-8"))
        result = la.analyze_losses(project)
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        self.assertIn(result["status"], ("UNVERIFIED", "WARN"))
        # Current demo has multi-turn primary layers (2 turns/layer), so layer-resolved cannot apply.
        if result["summary"]["copper_model_method"] == "classical_fallback":
            self.assertEqual(result["status"], "UNVERIFIED")
            self.assertTrue(any("Classical Dowell fallback (UNVERIFIED)" in w for w in result["warnings"]))
        self.assertTrue(math.isfinite(result["summary"]["f_r_total"]))
        self.assertTrue(math.isfinite(result["summary"]["p_cu_total_w"]))
        json.dumps(result, allow_nan=False)

    def test_missing_inputs_return_unverified_without_fabrication(self) -> None:
        no_freq = make_project("PSPS")
        no_freq.pop("frequency_hz")
        r = la.analyze_losses(no_freq)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertIsNone(r["summary"]["f_r_total"])
        self.assertIsNone(r["summary"]["p_cu_total_w"])
        self.assertEqual(r["summary"]["copper_model_method"], "unavailable")
        self.assertEqual(len(r["layers"]), 4)
        self.assertTrue(any("Copper Dowell F_R unavailable" in w for w in r["warnings"]))

        no_current = make_project("PSPS")
        del no_current["winding"]["primary_current_rms_a"]
        del no_current["winding"]["secondary_current_rms_a"]
        r = la.analyze_losses(no_current)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertEqual(r["summary"]["copper_model_method"], "classical_fallback")
        expected_fr = dowell_foil_factor(5e-4, 100_000.0, m_layers=4, rho_ohm_m=RHO_20)
        self.assertAlmostEqual(r["summary"]["f_r_total"], expected_fr, places=12)
        self.assertIsNone(r["summary"]["p_cu_total_w"])
        self.assertIsNone(r["harmonics"]["total_copper_loss_w"])
        self.assertEqual(r["harmonics"]["complete"], False)
        self.assertTrue(any("current" in w.lower() for w in r["warnings"]))

        no_mlt = make_project("PSPS")
        del no_mlt["winding"]["mean_turn_length_m"]
        r = la.analyze_losses(no_mlt)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertEqual(r["summary"]["copper_model_method"], "layer_resolved")
        self.assertGreater(r["summary"]["f_r_total"], 1.0)
        self.assertIsNone(r["summary"]["p_cu_total_w"])
        self.assertGreater(r["summary"]["p_cu_per_m_w"], 0.0)
        self.assertTrue(any("mean_turn_length_m missing" in w for w in r["warnings"]))

        no_sequence = make_project("PSPS")
        no_sequence["winding"].pop("sequence")
        no_sequence["winding"]["layer_count"] = 4
        r = la.analyze_losses(no_sequence)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertNotEqual(r["summary"]["copper_model_method"], "layer_resolved")
        self.assertTrue(any("No layer sequence" in w for w in r["warnings"]))

    def test_unbalanced_currents_fall_back_instead_of_silently_resolving(self) -> None:
        project = make_project("PSPS", primary_current_rms_a=1.0, secondary_current_rms_a=1.3)
        result = la.analyze_losses(project)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertEqual(result["summary"]["copper_model_method"], "classical_fallback")
        self.assertFalse(result["summary"]["layer_resolved_used"])
        self.assertTrue(any("close" in w.lower() or "closure" in w.lower() for w in result["warnings"]))
        # Classical fallback still computes a finite conservative block F_R and DC loss.
        self.assertGreater(result["summary"]["f_r_total"], 1.0)
        self.assertGreater(result["summary"]["p_cu_total_w"], 0.0)

    def test_one_terminal_current_is_derived_from_turns_ratio_with_assumption(self) -> None:
        project = make_project("PSPS", primary_turns=2, secondary_turns=1, parallel_primary=1, parallel_secondary=2)
        project["winding"].pop("secondary_current_rms_a")
        result = la.analyze_losses(project)
        # Is is derived as Ip*Np/Ns = 2 A; P layers carry Ip/1, S layers carry Is/2 = Ip -> closure holds.
        self.assertAlmostEqual(result["summary"]["secondary_current_rms_a"], 2.0, places=12)
        self.assertEqual(result["summary"]["copper_model_method"], "layer_resolved")
        self.assertTrue(any("derived" in w.lower() for w in result["warnings"]))
        self.assertEqual(result["status"], "WARN")

    def test_gap_warning_and_optional_sensitivity(self) -> None:
        baseline = la.analyze_losses(make_project("PSPS"))
        with_gap = make_project("PSPS")
        with_gap["core"] = {"gap_m": 0.0002}
        r_gap = la.analyze_losses(with_gap)
        self.assertEqual(r_gap["gap"]["status"], "NOT_APPLIED_NO_VALIDATED_MODEL")
        self.assertFalse(r_gap["gap"]["applied"])
        self.assertIsNone(r_gap["summary"]["f_r_gap_adjusted"])
        self.assertEqual(r_gap["summary"]["f_r_total"], baseline["summary"]["f_r_total"])
        self.assertEqual(r_gap["summary"]["p_cu_total_w"], baseline["summary"]["p_cu_total_w"])
        self.assertTrue(any("no gap parameter" in w for w in r_gap["warnings"]))
        self.assertFalse(r_gap["gap"]["classical_dowell_has_gap_parameter"])
        self.assertTrue(r_gap["gap"]["unverified_items"])

        with_model = make_project("PSPS")
        with_model["gap_m"] = 0.0002
        with_model["gap_correction"] = {
            "model": "explicit_linear_sensitivity",
            "source": "synthetic unit-test reference only",
            "coefficient_per_m": 10.0,
            "reference_gap_m": 0.0,
        }
        r_model = la.analyze_losses(with_model)
        self.assertEqual(r_model["gap"]["status"], "UNVERIFIED_SENSITIVITY_ONLY")
        self.assertTrue(r_model["gap"]["applied"])
        self.assertAlmostEqual(r_model["gap"]["factor"], 1.0 + 10.0 * 0.0002, places=14)
        self.assertAlmostEqual(r_model["summary"]["f_r_total"], baseline["summary"]["f_r_total"], places=12)
        self.assertAlmostEqual(
            r_model["summary"]["f_r_gap_adjusted"],
            baseline["summary"]["f_r_total"] * (1.0 + 10.0 * 0.0002),
            places=12,
        )
        self.assertAlmostEqual(
            r_model["summary"]["p_cu_gap_adjusted_w"],
            baseline["summary"]["p_cu_total_w"] * (1.0 + 10.0 * 0.0002),
            places=13,
        )
        self.assertTrue(any("UNVERIFIED sensitivity" in w for w in r_model["warnings"]))

        no_source = copy.deepcopy(with_model)
        no_source["gap_correction"].pop("source")
        r_ns = la.analyze_losses(no_source)
        self.assertFalse(r_ns["gap"]["applied"])
        self.assertEqual(r_ns["gap"]["status"], "NOT_APPLIED_NO_VALIDATED_MODEL")
        self.assertTrue(any("source/citation missing" in w for w in r_ns["warnings"]))


class TestCoreAndComparisons(unittest.TestCase):
    def test_core_loss_explicit_and_material_are_separate_from_copper(self) -> None:
        base = make_project("PSPS")
        base["harmonics"] = {"1": 1.0, "i_rms_total_a": 1.0}
        r0 = la.analyze_losses(base)
        p = copy.deepcopy(base)
        p["core"] = {
            "steinmetz": {"k": 2.5, "alpha": 1.3, "beta": 2.5, "unit_note": "SI: Hz, T, W/m^3"},
            "b_pk_t": 0.1,
            "ve_m3": 1.0e-5,
        }
        r1 = la.analyze_losses(p)
        self.assertEqual(r1["core"]["status"], "COMPUTED_ANALYTICAL")
        self.assertAlmostEqual(r1["core"]["pv_w_m3"], 25_000.0, places=9)
        self.assertAlmostEqual(r1["core"]["p_core_w"], 0.25, places=12)
        self.assertEqual(r1["summary"]["p_cu_total_w"], r0["summary"]["p_cu_total_w"])
        self.assertEqual(r1["summary"]["f_r_total"], r0["summary"]["f_r_total"])
        self.assertAlmostEqual(r1["summary"]["total_copper_plus_core_w"], r0["summary"]["p_cu_total_w"] + 0.25, places=12)
        self.assertEqual(r1["core"]["method"], "explicit_steinmetz")

        p2 = copy.deepcopy(base)
        p2["core"] = {"material": "PC95", "temperature_c": 100.0, "b_pk_t": 0.1, "ve_m3": 1.0e-5}
        r2 = la.analyze_losses(p2)
        self.assertEqual(r2["core"]["status"], "COMPUTED_MATERIAL_RECORD")
        self.assertEqual(r2["core"]["method"], "core_materials.steinmetz_loss_density")
        self.assertAlmostEqual(r2["core"]["pv_w_m3"], 37235.51206544377, places=8)
        self.assertAlmostEqual(r2["core"]["p_core_w"], 0.3723551206544377, places=12)
        self.assertIsNotNone(r2["core"]["lookup"]["record_id"])

        p3 = copy.deepcopy(base)
        p3["core"] = {"material": "3C95", "temperature_c": 100.0, "ve_m3": 9.6e-6}
        r3 = la.analyze_losses(p3)
        self.assertEqual(r3["core"]["status"], "UNVERIFIED")
        self.assertIsNone(r3["core"]["p_core_w"])
        self.assertIn("b_pk_t", r3["core"]["missing"])
        self.assertTrue(any("Core loss UNVERIFIED" in w for w in r3["warnings"]))

    def test_existing_femm_pm020_comparisons_and_known_v016_conclusion(self) -> None:
        # Match the existing 4-layer 10 x 0.5 mm, 100 kHz interleaved coupon conditions.
        project = make_project("PSPS", frequency_hz=100_000.0, thickness_m=5e-4, width_m=0.01)
        result = la.analyze_losses(project)
        self.assertEqual(result["comparison_summary"]["solver_invoked"], False)
        self.assertEqual(result["comparison_summary"]["disclaimer"], la._COMPARISON_DISCLAIMER)
        rows = result["comparisons"]
        self.assertGreaterEqual(len(rows), 10)
        for row in rows:
            self.assertFalse(row["solver_invoked"])
            self.assertEqual(row["hardware"], "NOT_RELEASED")
            self.assertTrue(str(row.get("external_data_tier", "")).startswith("L"))
            self.assertTrue(str(row.get("reference_data_tier", "")).startswith("L1_DOWELL"))

        # v015 fine 100/400 kHz + v017 finest 400 kHz rows; recomputed L1 Dowell matches stored engine values.
        v015 = by_source(result, "FEMM_AC_MULTILAYER_V015")
        self.assertEqual({r["case_id"] for r in v015}, {
            "block_t0p5mm_f100khz_fine",
            "interleaved_t0p5mm_f100khz_fine",
            "block_t0p5mm_f400khz_fine",
            "interleaved_t0p5mm_f400khz_fine",
        })
        lookup = {(r["topology"], r["frequency_hz"]): r for r in v015}
        expected = {
            ("block", 100_000.0): (7.100829831783679, 4.978352440603433, -0.298905542233941),
            ("interleaved", 100_000.0): (2.3553389420275654, 1.881176406325006, -0.201313928641787),
            ("block", 400_000.0): (14.501471181930093, 11.187665268255067, -0.2285151535386474),
            ("interleaved", 400_000.0): (4.784565390008089, 4.016251529764788, -0.16058174517748658),
        }
        for key, (dow, femm, err) in expected.items():
            row = lookup[key]
            self.assertAlmostEqual(row["dowell_f_r"], dow, places=9)
            self.assertAlmostEqual(row["external_f_r"], femm, places=9)
            self.assertAlmostEqual(row["signed_rel_error"], err, places=9)
            self.assertLess(abs(row["dowell_recompute_rel_diff"]), 1e-9)
            self.assertEqual(row["consistency"], "CONSISTENT_RECOMPUTED_DOWELL")
            self.assertEqual(row["reference_data_tier"], "L1_DOWELL_1D_LAYER_RESOLVED")
            self.assertEqual(row["external_data_tier"], "L2_FEMM_2D_AC_EXISTING")
            self.assertLess(row["external_f_r"], row["dowell_f_r"])
        self.assertTrue(lookup[("interleaved", 100_000.0)]["project_condition_match"])
        self.assertFalse(lookup[("block", 100_000.0)]["project_condition_match"])
        self.assertIn("topology", lookup[("block", 100_000.0)]["project_mismatch_reason"])

        v017 = by_source(result, "FEMM_AC_MULTILAYER_400K_V017")
        self.assertEqual({r["case_id"] for r in v017}, {
            "block_t0p5mm_f400khz_cu0p012_a0p25",
            "interleaved_t0p5mm_f400khz_cu0p012_a0p25",
        })
        for row in v017:
            self.assertEqual(row["frequency_hz"], 400_000.0)
            self.assertEqual(row["mesh"]["copper_mm"], 0.012)
            self.assertLess(row["external_f_r"], row["dowell_f_r"])
            self.assertAlmostEqual(row["signed_rel_error"], row["p_total_signed_rel_error"], places=10)
        self.assertAlmostEqual(v017[0]["signed_rel_error"], -0.2303062625039377, places=9)
        self.assertAlmostEqual(v017[1]["signed_rel_error"], -0.1625274847554852, places=9)

        # PM020 single-foil 20 x 5 x 0.5 mm comparison at 100/400 kHz (FEMM L2 and stored Maxwell L3).
        pm = by_source(result, "PM020_FOIL")
        self.assertEqual(len(pm), 4)
        self.assertEqual({r["frequency_hz"] for r in pm}, {100_000.0, 400_000.0})
        self.assertEqual({r["external_model"] for r in pm}, {"FEMM_2D_EXISTING", "MAXWELL_3D_EXISTING"})
        pm_lookup = {(r["frequency_hz"], r["external_model"]): r for r in pm}
        for row in pm:
            self.assertEqual(row["reference_data_tier"], "L1_DOWELL_SYMMETRIC_SINGLE_FOIL_STORED")
            self.assertAlmostEqual(row["engine_one_sided_rel_diff"], 0.0, places=12)
            self.assertEqual(row["consistency"], "CONSISTENT_RECOMPUTED_DOWELL_ONE_SIDED")
            self.assertEqual(row["geometry_verification"]["dc_reference_consistent"], True)
        fm100 = pm_lookup[(100_000.0, "FEMM_2D_EXISTING")]
        mw100 = pm_lookup[(100_000.0, "MAXWELL_3D_EXISTING")]
        fm400 = pm_lookup[(400_000.0, "FEMM_2D_EXISTING")]
        mw400 = pm_lookup[(400_000.0, "MAXWELL_3D_EXISTING")]
        self.assertAlmostEqual(fm100["external_f_r"], 1.7628303297251258, places=10)
        self.assertAlmostEqual(mw100["external_f_r"], 1.69331608855, places=10)
        self.assertAlmostEqual(fm400["external_f_r"], 3.3494057384879534, places=10)
        self.assertAlmostEqual(mw400["external_f_r"], 3.33716358415, places=10)
        self.assertAlmostEqual(fm100["signed_rel_error"], 0.5081, places=3)
        self.assertEqual(mw100["external_status"], "UNVERIFIED_LIVE")
        self.assertEqual(mw100["external_data_tier"], "L3_MAXWELL_3D_EXISTING")
        self.assertEqual(fm100["external_data_tier"], "L2_FEMM_2D_EXISTING")
        # Project is 4-layer and must not be treated as matching the single-foil PM020 coupon.
        self.assertTrue(all(not r["project_condition_match"] for r in pm))
        self.assertTrue(any(s["kind"] == "project_mismatch" and s["source"] == "PM020_FOIL" for s in result["comparison_skips"]))

        # Known V0.1.6 conclusion is preserved as a read-only comparison/limitation.
        known = result["comparison_summary"]["known_validation_v016"]
        self.assertTrue(known["available"])
        self.assertEqual(known["n_cases"], 6)
        self.assertEqual(known["femm_below_dowell_count"], 6)
        self.assertAlmostEqual(known["signed_rel_error_min"], -0.298905542233941, places=9)
        self.assertAlmostEqual(known["signed_rel_error_max"], -0.16058174517748658, places=9)
        self.assertAlmostEqual(known["mean_signed_rel_error"], -0.23115108595357928, places=9)
        self.assertEqual(known["block_interleaved_same_direction_pairs"], 3)
        self.assertEqual(known["block_interleaved_pairs_checked"], 3)
        self.assertIn("16.", known["known_conclusion"])
        self.assertIn("not field validation", known["known_conclusion"])
        self.assertFalse(known["field_validated_explanation"])
        self.assertTrue(any("FEMM" in x and "Dowell" in x for x in result["limitations"]))

    def test_missing_and_malformed_comparison_files_are_skipped_explicitly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(la, "REFERENCE_ROOT", root):
                result = la.analyze_losses(make_project("PSPS"))
            self.assertEqual(result["comparisons"], [])
            self.assertEqual(result["comparison_table"], [])
            skipped_sources = {s["source"] for s in result["comparison_skips"] if s["kind"] == "file_missing"}
            self.assertEqual(
                skipped_sources,
                {"FEMM_AC_MULTILAYER_V015", "FEMM_AC_MULTILAYER_400K_V017", "PM020_FOIL", "DOWELL_VS_FEMM_V016"},
            )
            self.assertEqual(result["comparison_summary"]["known_validation_v016"]["available"], False)
            self.assertTrue(result["comparison_summary"]["known_validation_v016"]["source_missing"])
            self.assertIn("FEMM", result["comparison_summary"]["known_validation_v016"]["known_conclusion"])
            self.assertIn(result["status"], ("WARN", "VALID"))
            json.dumps(result, allow_nan=False)

            # Malformed JSON + readable JSON with missing fields -> skip entries, no exception, no fake row.
            bad_v015 = root / la._FEMM_V015_REL
            bad_v015.parent.mkdir(parents=True, exist_ok=True)
            bad_v015.write_text("{not valid json", encoding="utf-8")
            pm_json = root / la._PM020_FOIL_REL / "comparison.json"
            pm_json.parent.mkdir(parents=True, exist_ok=True)
            pm_json.write_text(json.dumps({"rows": [{"hz": 100000.0, "dowell_symmetric": 1.2}]}), encoding="utf-8")
            with mock.patch.object(la, "REFERENCE_ROOT", root):
                result2 = la.analyze_losses(make_project("PSPS"))
            kinds = {(s["kind"], s["source"]) for s in result2["comparison_skips"]}
            self.assertIn(("file_unreadable", "FEMM_AC_MULTILAYER_V015"), kinds)
            self.assertTrue(
                ("missing_fields", "PM020_FOIL") in kinds or ("no_comparable_cases", "PM020_FOIL") in kinds
            )
            self.assertEqual(result2["comparisons"], [])
            json.dumps(result2, allow_nan=False)


class TestValidationAndOverrides(unittest.TestCase):
    def test_illegal_inputs_are_rejected_with_value_error(self) -> None:
        base = make_project("PSPS")
        bad_cases: list[tuple[str, object]] = []
        bad_cases.append(("non-dict project", ["not", "a", "dict"]))
        bad_cases.append(("bad operating", (base, ["not", "a", "dict"])))
        for label, value in (
            ("negative frequency", -100_000.0),
            ("zero frequency", 0.0),
            ("string frequency", "100000"),
            ("bool frequency", True),
            ("nan frequency", float("nan")),
            ("inf frequency", float("inf")),
        ):
            p = copy.deepcopy(base)
            p["frequency_hz"] = value
            bad_cases.append((label, p))
        for label, path, value in (
            ("zero thickness", ("winding", "foil_thickness_m"), 0.0),
            ("negative thickness", ("winding", "foil_thickness_m"), -1e-4),
            ("bool width", ("winding", "foil_width_m"), True),
            ("nan mlt", ("winding", "mean_turn_length_m"), float("nan")),
            ("bogus sequence", ("winding", "sequence"), "PPXSS"),
            ("empty sequence", ("winding", "sequence"), ""),
            ("repeat zero", ("winding", "sequence"), "SPPS×0"),
            ("turns zero", ("winding", "primary_turns"), 0),
            ("fractional turns", ("winding", "primary_turns"), 2.5),
            ("parallel zero", ("winding", "parallel_secondary"), 0),
            ("negative primary current", ("winding", "primary_current_rms_a"), -1.0),
            ("bool secondary current", ("winding", "secondary_current_rms_a"), True),
        ):
            p = copy.deepcopy(base)
            p[path[0]][path[1]] = value
            bad_cases.append((label, p))
        # Layer count mismatch with sequence.
        p = copy.deepcopy(base)
        p["winding"]["layers"] = 3
        bad_cases.append(("layer count mismatch", p))
        # Incomplete per-layer current mapping.
        p = copy.deepcopy(base)
        p["winding"]["layer_currents_a"] = {"P1": 1.0, "P2": 1.0}
        bad_cases.append(("incomplete layer currents", p))
        # Zero per-layer current.
        p = copy.deepcopy(base)
        p["winding"]["layer_currents_a"] = {"P1": 0.0, "S1": 1.0, "P2": 0.0, "S2": 1.0}
        bad_cases.append(("zero layer current", p))
        # Negative gap.
        p = copy.deepcopy(base)
        p["gap_m"] = -1e-4
        bad_cases.append(("negative gap", p))
        # Negative coefficient and extreme gap sensitivity producing non-positive factor.
        p = copy.deepcopy(base)
        p["gap_m"] = 0.001
        p["gap_correction"] = {"model": "explicit_linear_sensitivity", "source": "src", "coefficient_per_m": -1000.0}
        bad_cases.append(("non-positive gap factor", p))
        # Non-SI Steinmetz unit_note is rejected rather than mis-scaled.
        p = copy.deepcopy(base)
        p["core"] = {"steinmetz": {"k": 1.0, "alpha": 1.0, "beta": 2.0, "unit_note": "kHz/mT/kW/m^3"}, "b_pk_t": 0.1, "ve_m3": 1e-5}
        bad_cases.append(("non-SI steinmetz unit_note", p))
        # Bad allow_extrapolation type.
        p = copy.deepcopy(base)
        p["core"] = {"allow_extrapolation": "yes"}
        bad_cases.append(("non-bool allow_extrapolation", p))

        for label, case in bad_cases:
            with self.subTest(label=label):
                if label == "bad operating":
                    with self.assertRaises(ValueError):
                        la.analyze_losses(case[0], case[1])  # type: ignore[arg-type]
                elif label == "non-dict project":
                    with self.assertRaises(ValueError):
                        la.analyze_losses(case)  # type: ignore[arg-type]
                else:
                    with self.assertRaises(ValueError):
                        la.analyze_losses(case)  # type: ignore[arg-type]

    def test_operating_overrides_frequency_and_harmonics_without_mutation(self) -> None:
        project = make_project("PSPS", frequency_hz=100_000.0)
        original = copy.deepcopy(project)
        operating = {
            "frequency_hz": 400_000.0,
            "harmonics": {"components": {1: 1.0, 3: 0.2}, "i_rms_total_a": math.sqrt(1.04)},
            "copper_temperature_c": 80.0,
        }
        op_original = copy.deepcopy(operating)
        result = la.analyze_losses(project, operating)
        self.assertEqual(project, original)
        self.assertEqual(operating, op_original)
        self.assertEqual(result["summary"]["frequency_hz"], 400_000.0)
        self.assertEqual(result["summary"]["copper_temperature_c"], 80.0)
        self.assertAlmostEqual(result["summary"]["rho_ohm_m"], copper_resistivity(80.0), places=15)
        self.assertEqual([r["h"] for r in result["harmonics"]["components"]], [1, 3])
        self.assertGreater(result["summary"]["f_r_total"], 2.3553389420275654)


if __name__ == "__main__":
    unittest.main(verbosity=2)
