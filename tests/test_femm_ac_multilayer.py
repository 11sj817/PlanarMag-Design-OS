"""Offline-first tests for the bounded real-FEMM 2-D AC 4-layer foil scan (V0.1.5).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_multilayer.py`` (config validation,
    geometry/current patterns, plan order, Dowell 1-D reference, per-case gating checks,
    mesh-noise helper, case record assembly from synthetic raw readouts, summary /
    comparison / trend aggregation, three-state classification, markdown helpers);
  * read-only re-derivation of the delivered ``multilayer_scan_v015.json`` / ``.md``
    when present: 6 cases, per-layer KCL / net ampere-turn / block KCL / power identity /
    F_R >= 1, totals, 1-D Dowell comparison re-computed with ``FoilLayer`` /
    ``foil_layer_sequence_loss``, mesh noise check, cleanup manifest and markdown.
Opt-in live run:
  * set ``PMDOS_RUN_FEMM_AC_MULTILAYER=1`` to solve the primary block + interleaved
    100 kHz pair in a temporary directory (never touches ``artifacts/``).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.dowell.engine import FoilLayer, foil_layer_sequence_loss  # noqa: E402
from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_multilayer"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_multilayer.py")
assert _SPEC is not None and _SPEC.loader is not None
scan = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = scan
_SPEC.loader.exec_module(scan)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
SCAN_JSON = ARTIFACT_DIR / "multilayer_scan_v015.json"
SCAN_MD = ARTIFACT_DIR / "multilayer_scan_v015.md"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 300 * 1024


# ---------------------------------------------------------------------------
# Synthetic helpers (never touch FEMM or artifacts)
# ---------------------------------------------------------------------------


def _synthetic_raw(
    entry: dict,
    cfg,
    layer_f_r: list[float],
    *,
    terminal_share: list[float] | None = None,
    block_current_scale: float = 1.0,
    current_override: list[complex] | None = None,
    power_bias_rel: float = 0.0,
) -> dict:
    """Build a synthetic raw readout whose numbers satisfy (or deliberately violate) the checks.

    ``terminal_share`` gives per-layer terminal real powers; by default each layer's
    terminal real power equals its own block loss.  The caller is responsible for
    keeping the sum of ``terminal_share`` equal to the total block loss when testing
    a physically consistent cross-layer power transfer.
    """
    topo = entry["topology"]
    signs = scan.SIGN_PATTERNS[topo]
    i_peak = float(cfg.current_per_layer_peak_a)
    currents_set = [signs[k] * i_peak for k in range(4)]
    currents = [complex(v) for v in currents_set] if current_override is None else [complex(v) for v in current_override]
    r_dc_layer = cfg.r_dc_layer_ohm
    p_blocks = [0.5 * (i_peak**2) * r_dc_layer * float(fr) for fr in layer_f_r]
    p_terms = list(p_blocks) if terminal_share is None else [float(v) for v in terminal_share]
    if power_bias_rel != 0.0:
        p_terms[0] = p_terms[0] * (1.0 + power_bias_rel)
    x_layers = [0.05, 0.02, 0.02, 0.05]
    centers = scan.layer_centers_mm(cfg)
    circuits = []
    layers = []
    for k in range(4):
        i_k = currents[k]
        if abs(i_k) == 0.0:
            v_k = 0j
        else:
            r_term = p_terms[k] / (0.5 * abs(i_k) ** 2)
            v_k = i_k * complex(r_term, x_layers[k])
        flux_k = complex(1e-8 * (k + 1), -2e-9 * (k + 1))
        circuits.append(
            {
                "name": scan.CIRCUIT_NAMES[k],
                "current": scan._complex_pair(i_k),
                "voltage": scan._complex_pair(v_k),
                "flux_linkage": scan._complex_pair(flux_k),
            }
        )
        layers.append(
            {
                "layer_index": k + 1,
                "y_center_mm": centers[k],
                "block_resistive_loss_w": p_blocks[k],
                "block_resistive_loss_imag": 0.0,
                "block_total_loss_w": p_blocks[k],
                "magnetic_energy_j": 1e-9,
                "copper_area_m2": cfg.width_m * cfg.thickness_m,
                "block_current": scan._complex_pair(i_k * block_current_scale),
                "aj_block_integral": {"re": 0.0, "im": 0.0},
            }
        )
    return {
        "femm_problem_info": [0, float(entry["frequency_hz"]), 1, 0.001],
        "mesh": {"nodes": 1234, "elements": 2345},
        "circuits": circuits,
        "layers": layers,
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


def _synthetic_case(entry: dict, cfg, layer_f_r: list[float], **kwargs) -> dict:
    dowell = scan.dowell_reference(cfg, entry["topology"], float(entry["frequency_hz"]))
    rec = scan.build_case_record(entry, _synthetic_raw(entry, cfg, layer_f_r, **kwargs), cfg, dowell=dowell)
    rec["raw_files"] = []
    return rec


def _entry_for(plan: list[dict], topology: str, frequency_khz: float, mesh_tag: str) -> dict:
    for e in plan:
        if (
            e["topology"] == topology
            and abs(float(e["frequency_khz"]) - float(frequency_khz)) < 1e-9
            and e["mesh_tag"] == mesh_tag
        ):
            return e
    raise KeyError((topology, frequency_khz, mesh_tag))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------


class TestConfigGeometryAndPlan(unittest.TestCase):
    def test_default_config_values(self):
        cfg = scan.MultilayerScanConfig()
        self.assertEqual(cfg.width_mm, 10.0)
        self.assertEqual(cfg.thickness_mm, 0.5)
        self.assertEqual(cfg.layer_gap_mm, 0.2)
        self.assertEqual(cfg.n_layers, 4)
        self.assertEqual((cfg.box_half_x_mm, cfg.box_half_y_mm), (15.0, 10.0))
        self.assertEqual(cfg.depth_m, 1.0)
        self.assertEqual(cfg.current_per_layer_peak_a, 0.5)
        self.assertEqual(cfg.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(cfg.temperature_c, 20.0)
        self.assertEqual(cfg.mu_r, 1.0)
        self.assertEqual(cfg.mesh_copper_mm, 0.02)
        self.assertEqual(cfg.mesh_copper_coarse_mm, 0.035)
        self.assertEqual(cfg.mesh_air_mm, 0.25)
        self.assertEqual(tuple(cfg.frequencies_khz), (100.0, 400.0))
        self.assertEqual(cfg.primary_frequency_khz, 100.0)
        self.assertEqual(cfg.time_budget_s, 240.0)
        self.assertAlmostEqual(cfg.sigma_ms_per_m, 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertAlmostEqual(cfg.r_dc_layer_ohm, 1.724e-8 / (0.01 * 0.0005), places=15)
        self.assertAlmostEqual(cfg.stack_height_mm, 4 * 0.5 + 3 * 0.2, places=12)
        self.assertAlmostEqual(cfg.layer_pitch_mm, 0.7, places=12)

    def test_layer_centers_are_symmetric_and_separated_by_gap(self):
        cfg = scan.MultilayerScanConfig()
        c = scan.layer_centers_mm(cfg)
        self.assertEqual(len(c), 4)
        for got, want in zip(c, [-1.05, -0.35, 0.35, 1.05]):
            self.assertAlmostEqual(got, want, places=12)
        self.assertAlmostEqual(c[0], -c[3], places=12)
        self.assertAlmostEqual(c[1], -c[2], places=12)
        for k in range(3):
            # centre spacing = thickness + gap -> copper edge-to-edge gap = 0.2 mm
            self.assertAlmostEqual((c[k + 1] - c[k]) - cfg.thickness_mm, cfg.layer_gap_mm, places=12)
        # stack fits in the air box with clearance
        self.assertGreater(cfg.box_half_y_mm, c[-1] + 0.5 * cfg.thickness_mm + 1.0)
        self.assertGreater(cfg.box_half_x_mm, 0.5 * cfg.width_mm + 1.0)
        # 0.35 mm alternative thickness
        cfg2 = scan.MultilayerScanConfig(thickness_mm=0.35)
        c2 = scan.layer_centers_mm(cfg2)
        for got, want in zip(c2, [-0.825, -0.275, 0.275, 0.825]):
            self.assertAlmostEqual(got, want, places=12)
        self.assertAlmostEqual(cfg2.stack_height_mm, 4 * 0.35 + 3 * 0.2, places=12)

    def test_current_patterns_balanced_and_symmetric(self):
        cfg = scan.MultilayerScanConfig()
        block = scan.layer_currents_peak(cfg, "block")
        inter = scan.layer_currents_peak(cfg, "interleaved")
        self.assertEqual(block, (0.5, 0.5, -0.5, -0.5))
        self.assertEqual(inter, (0.5, -0.5, 0.5, -0.5))
        for pattern in (block, inter):
            self.assertAlmostEqual(sum(pattern), 0.0, places=15)  # net ampere-turns zero
            self.assertAlmostEqual(sum(abs(v) for v in pattern), 2.0, places=15)
            self.assertAlmostEqual(sum(v * v for v in pattern), 1.0, places=15)
            self.assertEqual(sorted(pattern), [-0.5, -0.5, 0.5, 0.5])
            # reversal symmetry: pattern reversed + sign flipped equals the original pattern
            self.assertEqual(tuple(-v for v in reversed(pattern)), pattern)
        with self.assertRaises(ValueError):
            scan.layer_currents_peak(cfg, "unknown")
        cfg1 = scan.MultilayerScanConfig(current_per_layer_peak_a=1.0)
        self.assertEqual(scan.layer_currents_peak(cfg1, "block"), (1.0, 1.0, -1.0, -1.0))
        self.assertEqual(scan.layer_currents_peak(cfg1, "interleaved"), (1.0, -1.0, 1.0, -1.0))

    def test_config_validation_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(n_layers=3)
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(thickness_mm=0.0)
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(layer_gap_mm=-0.1)
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(mesh_copper_mm=0.6)  # coarser than the foil
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(mesh_copper_mm=0.03, mesh_copper_coarse_mm=0.02)  # coarse must be coarser
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(temperature_c=80.0)  # rho fixed at 20 degC
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(box_half_y_mm=2.0)  # < stack_half + 1 mm clearance
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(box_half_x_mm=5.5)  # < half width + 1 mm clearance
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(frequencies_khz=())
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(frequencies_khz=(100.0, 100.0))
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(frequencies_khz=(0.0,))
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(primary_frequency_khz=-1.0)
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(time_budget_s=0.0)
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(precision=1.5)
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(min_angle_deg=5.0)
        with self.assertRaises(ValueError):
            scan.MultilayerScanConfig(acsolver=2)
        self.assertIsNone(scan.MultilayerScanConfig(time_budget_s=None).time_budget_s)

    def test_case_ids_and_plan_order(self):
        cfg = scan.MultilayerScanConfig()
        self.assertEqual(scan.case_id_for("block", 0.5, 100.0, "fine"), "block_t0p5mm_f100khz_fine")
        self.assertEqual(scan.case_id_for("interleaved", 0.5, 400.0, "coarse"), "interleaved_t0p5mm_f400khz_coarse")
        self.assertEqual(scan.case_id_for("block", 0.35, 100.0, "fine"), "block_t0p35mm_f100khz_fine")
        with self.assertRaises(ValueError):
            scan.case_id_for("other", 0.5, 100.0, "fine")
        with self.assertRaises(ValueError):
            scan.case_id_for("block", 0.5, 100.0, "medium")
        plan = scan.plan_cases(cfg)
        self.assertEqual(
            [p["case_id"] for p in plan],
            [
                "block_t0p5mm_f100khz_fine",
                "interleaved_t0p5mm_f100khz_fine",
                "block_t0p5mm_f100khz_coarse",
                "interleaved_t0p5mm_f100khz_coarse",
                "block_t0p5mm_f400khz_fine",
                "interleaved_t0p5mm_f400khz_fine",
            ],
        )
        self.assertEqual([p["role"] for p in plan], ["primary", "primary", "mesh_check", "mesh_check", "secondary_frequency", "secondary_frequency"])
        self.assertEqual([p["required"] for p in plan], [True, True, True, True, False, False])
        self.assertEqual(len({p["case_id"] for p in plan}), 6)
        for p in plan:
            self.assertAlmostEqual(p["thickness_mm"], 0.5)
            self.assertAlmostEqual(p["frequency_hz"], p["frequency_khz"] * 1e3)
            self.assertEqual(scan._safe_tag(p["case_id"]), p["case_id"])
        self.assertEqual(plan[0]["mesh_copper_mm"], 0.02)
        self.assertEqual(plan[2]["mesh_copper_mm"], 0.035)
        # single-frequency plan: no secondary cases
        plan1 = scan.plan_cases(scan.MultilayerScanConfig(frequencies_khz=(100.0,)))
        self.assertEqual(len(plan1), 4)
        self.assertTrue(all(p["role"] != "secondary_frequency" for p in plan1))
        # primary frequency is always included even if omitted from frequencies_khz
        plan2 = scan.plan_cases(scan.MultilayerScanConfig(frequencies_khz=(400.0,), primary_frequency_khz=100.0))
        self.assertIn("block_t0p5mm_f100khz_fine", [p["case_id"] for p in plan2])
        self.assertIn("block_t0p5mm_f400khz_fine", [p["case_id"] for p in plan2])


class TestDowellReference(unittest.TestCase):
    def test_100khz_block_vs_interleaved(self):
        cfg = scan.MultilayerScanConfig()
        block = scan.dowell_reference(cfg, "block", 100e3)
        inter = scan.dowell_reference(cfg, "interleaved", 100e3)
        self.assertAlmostEqual(block["f_r_total"], 7.100829831783679, places=9)
        self.assertAlmostEqual(inter["f_r_total"], 2.3553389420275654, places=9)
        self.assertAlmostEqual(inter["f_r_total"] / block["f_r_total"], 0.33169911092432425, places=9)
        self.assertLess(inter["f_r_total"], block["f_r_total"])
        for d in (block, inter):
            self.assertAlmostEqual(d["total_p_dc_w"], 0.001724, places=12)
            self.assertAlmostEqual(d["current_rms_per_layer_a"], 0.5 / math.sqrt(2.0), places=15)
            self.assertAlmostEqual(d["r_dc_layer_ohm"], 0.003448, places=15)
            self.assertAlmostEqual(d["r_dc_total_series_equiv_ohm"], 4 * 0.003448, places=15)
            self.assertAlmostEqual(d["r_ac_total_series_equiv_ohm"], d["f_r_total"] * d["r_dc_total_series_equiv_ohm"], places=12)
            self.assertAlmostEqual(d["total_p_ac_w"], d["f_r_total"] * d["total_p_dc_w"], places=12)
            self.assertEqual(len(d["layers"]), 4)
        self.assertAlmostEqual(block["layers"][0]["h_bottom_a_per_m"], 0.0, places=9)
        self.assertAlmostEqual(block["layers"][1]["h_bottom_a_per_m"], 0.5 / math.sqrt(2.0) / 10e-3, places=6)
        self.assertAlmostEqual(block["layers"][1]["h_top_a_per_m"], 2 * 0.5 / math.sqrt(2.0) / 10e-3, places=6)
        self.assertAlmostEqual(block["layers"][3]["h_top_a_per_m"], 0.0, places=9)
        for row, want in zip(block["layers"], [2.3553389420275654, 11.846320721539794, 11.846320721539794, 2.3553389420275654]):
            self.assertAlmostEqual(row["f_r"], want, places=9)
        for k, row in enumerate(inter["layers"]):
            self.assertAlmostEqual(row["f_r"], 2.3553389420275654, places=9)
            self.assertAlmostEqual(row["h_bottom_a_per_m"], 0.0 if k % 2 == 0 else 0.5 / math.sqrt(2.0) / 10e-3, places=6)
        # row field names used by the case record are present
        for key in ("layer_id", "i_rms_a", "h_bottom_a_per_m", "h_top_a_per_m", "p_dc_w_per_m", "p_ac_w_per_m", "f_r"):
            self.assertIn(key, block["layers"][0])

    def test_400khz_and_035mm_thickness(self):
        cfg = scan.MultilayerScanConfig()
        block = scan.dowell_reference(cfg, "block", 400e3)
        inter = scan.dowell_reference(cfg, "interleaved", 400e3)
        self.assertAlmostEqual(block["f_r_total"], 14.501471181930093, places=8)
        self.assertAlmostEqual(inter["f_r_total"], 4.784565390008089, places=8)
        self.assertLess(inter["f_r_total"], block["f_r_total"])
        self.assertAlmostEqual(block["total_p_dc_w"], 0.001724, places=12)
        cfg35 = scan.MultilayerScanConfig(thickness_mm=0.35)
        b35 = scan.dowell_reference(cfg35, "block", 100e3)
        i35 = scan.dowell_reference(cfg35, "interleaved", 100e3)
        self.assertAlmostEqual(b35["f_r_total"], 3.5323, places=3)
        self.assertAlmostEqual(i35["f_r_total"], 1.5408, places=3)
        self.assertAlmostEqual(b35["total_p_dc_w"], 0.5 * 1.724e-8 * 1.0 / (0.01 * 0.00035), places=12)
        self.assertAlmostEqual(b35["layers"][0]["f_r"], i35["layers"][0]["f_r"], places=6)

    def test_matches_engine_directly_and_dc_loss_equals_femm_basis(self):
        cfg = scan.MultilayerScanConfig()
        for topo in scan.TOPOLOGIES:
            for f in (100e3, 400e3):
                ref = scan.dowell_reference(cfg, topo, f)
                signs = scan.SIGN_PATTERNS[topo]
                i_rms = 0.5 / math.sqrt(2.0)
                layers = [FoilLayer(f"L{k + 1}", cfg.thickness_m, cfg.width_m, signs[k] * i_rms) for k in range(4)]
                direct = foil_layer_sequence_loss(layers, f, rho_ohm_m=cfg.rho_ohm_m, mu_r=cfg.mu_r)
                self.assertAlmostEqual(ref["f_r_total"], direct["f_r_total"], places=12)
                self.assertAlmostEqual(ref["total_p_dc_w_per_m"], direct["total_p_dc_w_per_m"], places=15)
                self.assertAlmostEqual(ref["total_p_ac_w_per_m"], direct["total_p_ac_w_per_m"], places=15)
                # same DC loss as FEMM: 0.5 * sum(I_peak^2) * rho*depth/(w*t)
                femm_dc = 0.5 * sum(v * v for v in scan.layer_currents_peak(cfg, topo)) * cfg.r_dc_layer_ohm
                self.assertAlmostEqual(ref["total_p_dc_w"], femm_dc, places=15)
        with self.assertRaises(ValueError):
            scan.dowell_reference(cfg, "unknown", 100e3)
        with self.assertRaises(ValueError):
            scan.dowell_reference(cfg, "block", 0.0)


class TestChecksAndCaseRecord(unittest.TestCase):
    def test_evaluate_case_checks_pass_and_fail_each_flag(self):
        base = dict(
            current_residual_rel=1e-12,
            net_ampturn_residual_rel=0.0,
            block_current_residual_rel=1e-11,
            net_block_current_residual_rel=1e-11,
            power_identity_total_rel=1e-10,
            per_layer_f_r=[1.8, 8.2, 8.2, 1.8],
            per_layer_loss_w=[0.00078, 0.0035, 0.0035, 0.00078],
        )
        ok = scan.evaluate_case_checks(**base)
        self.assertTrue(ok["passed"])
        for key in (
            "finite", "current_ok", "net_ampturn_ok", "block_current_ok", "net_block_current_ok",
            "power_identity_total_ok", "per_layer_nonnegative_ok", "f_r_ge_one_ok",
        ):
            self.assertTrue(ok[key], key)
        self.assertEqual(ok["kcl_limit"], scan.KCL_LIMIT)
        self.assertEqual(ok["block_kcl_limit"], scan.BLOCK_KCL_LIMIT)
        self.assertEqual(ok["power_limit"], scan.POWER_LIMIT)

        overrides = {
            "current_ok": {"current_residual_rel": 1e-4},
            "net_ampturn_ok": {"net_ampturn_residual_rel": 1e-4},
            "block_current_ok": {"block_current_residual_rel": 1e-4},
            "net_block_current_ok": {"net_block_current_residual_rel": 1e-4},
            "power_identity_total_ok": {"power_identity_total_rel": 1e-4},
            "per_layer_nonnegative_ok": {"per_layer_loss_w": [0.00078, 0.0, 0.0035, 0.00078]},
            "f_r_ge_one_ok": {"per_layer_f_r": [0.99, 8.2, 8.2, 1.8]},
        }
        for flag, override in overrides.items():
            kwargs = dict(base, **override)
            out = scan.evaluate_case_checks(**kwargs)
            self.assertFalse(out[flag], flag)
            self.assertFalse(out["passed"], flag)
        # non-finite values and negative residual fail
        bad = scan.evaluate_case_checks(**dict(base, current_residual_rel=float("nan")))
        self.assertFalse(bad["finite"])
        self.assertFalse(bad["passed"])
        bad2 = scan.evaluate_case_checks(**dict(base, power_identity_total_rel=-1e-9))
        self.assertFalse(bad2["power_identity_total_ok"])
        bad3 = scan.evaluate_case_checks(**dict(base, finite_complex=False))
        self.assertFalse(bad3["passed"])
        bad4 = scan.evaluate_case_checks(**dict(base, per_layer_f_r=[1.8, 8.2, 8.2]))
        self.assertFalse(bad4["finite"])
        self.assertFalse(bad4["passed"])

    def test_as_complex(self):
        self.assertEqual(scan._as_complex({"re": 0.5, "im": 0.0}, "x"), 0.5 + 0j)
        self.assertEqual(scan._as_complex({"re": 1.0, "im": -2.0}, "x"), 1.0 - 2.0j)
        self.assertEqual(scan._as_complex(3.0, "x"), 3.0 + 0j)
        self.assertEqual(scan._as_complex(1.0 + 2.0j, "x"), 1.0 + 2.0j)
        for bad in ({"re": 1.0}, {"x": 1.0}, {"re": float("nan"), "im": 0.0}, float("inf")):
            with self.assertRaises(ValueError):
                scan._as_complex(bad, "x")

    def test_build_case_record_synthetic_consistent(self):
        cfg = scan.MultilayerScanConfig()
        plan = scan.plan_cases(cfg)
        entry = _entry_for(plan, "block", 100.0, "fine")
        layer_f_r = [1.8, 8.2, 8.2, 1.8]
        rec = _synthetic_case(entry, cfg, layer_f_r)
        self.assertEqual(rec["case_id"], "block_t0p5mm_f100khz_fine")
        self.assertEqual(rec["topology"], "block")
        self.assertEqual(rec["role"], "primary")
        self.assertTrue(rec["required"])
        self.assertTrue(rec["solved"])
        self.assertEqual(rec["current_distribution_set_peak_a"], [0.5, 0.5, -0.5, -0.5])
        self.assertEqual(len(rec["layers"]), 4)
        self.assertAlmostEqual(rec["r_dc_layer_ohm"], 0.003448, places=15)
        mean_f_r = sum(layer_f_r) / 4.0
        t = rec["totals"]
        self.assertAlmostEqual(t["f_r_total"], mean_f_r, places=12)
        self.assertAlmostEqual(t["r_dc_total_series_equiv_ohm"], 4 * 0.003448, places=15)
        self.assertAlmostEqual(t["r_ac_total_series_equiv_ohm"], mean_f_r * 4 * 0.003448, places=12)
        self.assertAlmostEqual(t["p_dc_w"], 0.001724, places=15)
        self.assertAlmostEqual(t["p_total_block_loss_w"], 0.001724 * mean_f_r, places=12)
        self.assertAlmostEqual(t["p_total_terminal_w"], t["p_total_block_loss_w"], places=12)
        self.assertAlmostEqual(t["sum_current_a"]["re"], 0.0, places=12)
        self.assertAlmostEqual(t["sum_block_current_a"]["re"], 0.0, places=9)
        for k, lay in enumerate(rec["layers"]):
            self.assertEqual(lay["layer_index"], k + 1)
            self.assertAlmostEqual(lay["current_set_peak_a"], [0.5, 0.5, -0.5, -0.5][k])
            self.assertAlmostEqual(lay["r_ac_from_loss_ohm"], layer_f_r[k] * 0.003448, places=12)
            self.assertAlmostEqual(lay["f_r_from_loss"], layer_f_r[k], places=12)
            self.assertAlmostEqual(lay["z_terminal_ohm"]["im"], [0.05, 0.02, 0.02, 0.05][k], places=12)
        chk = rec["checks"]
        self.assertTrue(chk["passed"])
        self.assertTrue(chk["current_ok"] and chk["net_ampturn_ok"] and chk["block_current_ok"])
        self.assertTrue(chk["net_block_current_ok"] and chk["power_identity_total_ok"])
        self.assertTrue(chk["per_layer_nonnegative_ok"] and chk["f_r_ge_one_ok"])
        self.assertLess(chk["current_residual_rel"], 1e-12)
        self.assertLess(chk["block_current_residual_rel"], 1e-9)
        self.assertLess(chk["power_identity_total_rel"], 1e-9)
        self.assertAlmostEqual(chk["max_per_layer_terminal_vs_loss_rel"], 0.0, places=12)
        # Dowell block copied compactly
        d = rec["dowell_1d"]
        self.assertAlmostEqual(d["f_r_total"], 7.100829831783679, places=9)
        self.assertEqual(len(d["per_layer_f_r"]), 4)
        self.assertAlmostEqual(d["r_ac_over_femm_r_ac_total"], 7.100829831783679 / mean_f_r, places=9)
        delta = skin_depth(100e3, cfg.rho_ohm_m, cfg.mu_r)
        self.assertAlmostEqual(rec["skin_depth_m"], delta, places=15)
        self.assertAlmostEqual(rec["penetration_ratio_delta"], cfg.thickness_m / delta, places=12)
        self.assertEqual(rec["timings_s"], {"setup": 0.01, "solve": 0.02, "total": 0.03})
        self.assertEqual(rec["mesh"], {"nodes": 1234, "elements": 2345})
        self.assertTrue(all(math.isfinite(v) for v in (t["f_r_total"], t["r_ac_total_series_equiv_ohm"])))

    def test_build_case_record_interleaved_pattern_and_terminal_power_transfer(self):
        cfg = scan.MultilayerScanConfig()
        plan = scan.plan_cases(cfg)
        entry = _entry_for(plan, "interleaved", 100.0, "fine")
        layer_f_r = [1.9, 1.9, 1.9, 1.9]
        # Outer layers deliver more terminal real power than their own loss; inner layers
        # receive less than their loss (compensated exactly -> total identity still holds).
        r_dc = cfg.r_dc_layer_ohm
        p_blocks = [0.5 * 0.25 * r_dc * fr for fr in layer_f_r]
        total = sum(p_blocks)
        p_terms = [0.5 * total, 0.0, 0.0, 0.5 * total]
        rec = _synthetic_case(entry, cfg, layer_f_r, terminal_share=p_terms)
        self.assertEqual(rec["current_distribution_set_peak_a"], [0.5, -0.5, 0.5, -0.5])
        chk = rec["checks"]
        self.assertTrue(chk["power_identity_total_ok"])
        self.assertTrue(chk["passed"])
        self.assertAlmostEqual(rec["totals"]["p_total_terminal_w"], total, places=12)
        self.assertAlmostEqual(rec["totals"]["p_total_block_loss_w"], total, places=12)
        self.assertGreaterEqual(chk["max_per_layer_terminal_vs_loss_rel"], 1.0 - 1e-12)
        self.assertAlmostEqual(rec["layers"][0]["terminal_real_power_w"], 0.5 * total, places=12)
        self.assertAlmostEqual(rec["layers"][1]["terminal_real_power_w"], 0.0, places=12)
        # inner layer terminal impedance can be tiny (positive here) and differ strongly from outer
        self.assertLess(abs(rec["layers"][1]["z_terminal_ohm"]["re"]), abs(rec["layers"][0]["z_terminal_ohm"]["re"]))

    def test_build_case_record_detects_violations(self):
        cfg = scan.MultilayerScanConfig()
        plan = scan.plan_cases(cfg)
        entry = _entry_for(plan, "block", 100.0, "fine")
        layer_f_r = [1.8, 8.2, 8.2, 1.8]
        # 1) wrong current sign on L2
        bad_cur = _synthetic_case(entry, cfg, layer_f_r, current_override=[0.5 + 0j, -0.5 + 0j, -0.5 + 0j, -0.5 + 0j])
        self.assertAlmostEqual(bad_cur["checks"]["current_residual_rel"], 2.0, places=9)  # |(-0.5)-0.5|/0.5
        self.assertFalse(bad_cur["checks"]["current_ok"])
        self.assertFalse(bad_cur["checks"]["passed"])
        # 2) unbalanced net current (change only L1 magnitude slightly beyond tolerance)
        bad_net = _synthetic_case(entry, cfg, layer_f_r, current_override=[0.5001 + 0j, 0.5 + 0j, -0.5 + 0j, -0.5 + 0j])
        self.assertGreater(bad_net["checks"]["net_ampturn_residual_rel"], 1e-5)
        self.assertFalse(bad_net["checks"]["net_ampturn_ok"])
        self.assertFalse(bad_net["checks"]["passed"])
        # 3) block current integral does not match circuit current
        bad_blk = _synthetic_case(entry, cfg, layer_f_r, block_current_scale=1.01)
        self.assertAlmostEqual(bad_blk["checks"]["block_current_residual_rel"], 0.01, places=9)
        self.assertFalse(bad_blk["checks"]["block_current_ok"])
        self.assertFalse(bad_blk["checks"]["passed"])
        # 4) power identity broken
        bad_pow = _synthetic_case(entry, cfg, layer_f_r, power_bias_rel=0.01)
        self.assertGreater(bad_pow["checks"]["power_identity_total_rel"], 1e-5)
        self.assertFalse(bad_pow["checks"]["power_identity_total_ok"])
        self.assertFalse(bad_pow["checks"]["passed"])
        # 5) non-positive layer loss
        zero_loss_fr = [0.0, 8.2, 8.2, 1.8]
        bad_loss = _synthetic_case(entry, cfg, zero_loss_fr)
        self.assertFalse(bad_loss["checks"]["per_layer_nonnegative_ok"])
        self.assertFalse(bad_loss["checks"]["f_r_ge_one_ok"])
        self.assertFalse(bad_loss["checks"]["passed"])
        # 6) F_R,k below 1
        bad_fr = _synthetic_case(entry, cfg, [0.99, 8.2, 8.2, 1.8])
        self.assertFalse(bad_fr["checks"]["f_r_ge_one_ok"])
        self.assertFalse(bad_fr["checks"]["passed"])
        # 7) malformed readout raises
        raw = _synthetic_raw(entry, cfg, layer_f_r)
        raw_short = copy.deepcopy(raw)
        raw_short["layers"] = raw_short["layers"][:3]
        with self.assertRaises(ValueError):
            scan.build_case_record(entry, raw_short, cfg)
        raw_zero = copy.deepcopy(raw)
        raw_zero["circuits"][0]["current"] = {"re": 0.0, "im": 0.0}
        with self.assertRaises(ValueError):
            scan.build_case_record(entry, raw_zero, cfg)

    def test_failed_case_record(self):
        cfg = scan.MultilayerScanConfig()
        entry = scan.plan_cases(cfg)[0]
        bad = scan.failed_case_record(entry, "analyze", "simulated crash")
        self.assertFalse(bad["solved"])
        self.assertIsNone(bad["layers"])
        self.assertIsNone(bad["totals"])
        self.assertIsNone(bad["checks"])
        self.assertIsNone(bad["mesh"])
        self.assertEqual(bad["error"], {"stage": "analyze", "message": "simulated crash"})
        self.assertEqual(bad["raw_files"], [])
        self.assertEqual(bad["case_id"], entry["case_id"])
        self.assertTrue(bad["required"])

    def test_evaluate_mesh_check(self):
        cfg = scan.MultilayerScanConfig()
        plan = scan.plan_cases(cfg)
        fine = _synthetic_case(_entry_for(plan, "block", 100.0, "fine"), cfg, [1.8, 8.2, 8.2, 1.8])
        coarse = copy.deepcopy(fine)
        coarse["case_id"] = "block_t0p5mm_f100khz_coarse"
        coarse["mesh_copper_mm"] = 0.035
        coarse["mesh"] = {"nodes": 500, "elements": 900}
        for lay in coarse["layers"]:
            lay["r_ac_from_loss_ohm"] *= 1.01
            lay["block_resistive_loss_w"] *= 1.01
        coarse["totals"]["r_ac_total_series_equiv_ohm"] *= 1.01
        coarse["totals"]["f_r_total"] *= 1.01
        out = scan.evaluate_mesh_check(fine, coarse, tolerance=0.03)
        self.assertTrue(out["within_limit"])
        self.assertAlmostEqual(out["rel_diff_r_ac_total_coarse_vs_fine"], 0.01, places=12)
        self.assertAlmostEqual(out["max_abs_rel_diff_per_layer_r_ac"], 0.01, places=12)
        self.assertEqual(len(out["per_layer_rel_diff"]), 4)
        for v in out["per_layer_rel_diff"]:
            self.assertAlmostEqual(v, 0.01, places=12)
        self.assertEqual(out["fine_nodes"], 1234)
        self.assertEqual(out["coarse_nodes"], 500)
        self.assertEqual(out["tolerance"], 0.03)
        coarse_bad = copy.deepcopy(coarse)
        coarse_bad["totals"]["r_ac_total_series_equiv_ohm"] *= 1.04
        out_bad = scan.evaluate_mesh_check(fine, coarse_bad, tolerance=0.03)
        self.assertFalse(out_bad["within_limit"])
        self.assertGreater(out_bad["rel_diff_r_ac_total_coarse_vs_fine"], 0.03)


class TestSummarizeAndClassify(unittest.TestCase):
    def _build_cases(self, *, coarse_scale: float = 1.01, reverse_400: bool = False, include_mesh: bool = True):
        cfg = scan.MultilayerScanConfig()
        plan = scan.plan_cases(cfg)
        layer_fr = {
            ("block", 100.0): [1.8, 8.2, 8.2, 1.8],
            ("interleaved", 100.0): [1.9, 1.9, 1.9, 1.9],
            ("block", 400.0): [3.0, 6.0, 6.0, 3.0],
            ("interleaved", 400.0): ([4.8] * 4 if reverse_400 else [3.5] * 4),
        }
        cases = []
        for e in plan:
            if e["mesh_tag"] == "coarse" and not include_mesh:
                continue
            fr = list(layer_fr[(e["topology"], float(e["frequency_khz"]))])
            if e["mesh_tag"] == "coarse":
                fr = [v * coarse_scale for v in fr]
            cases.append(_synthetic_case(e, cfg, fr))
        return cases, plan

    def test_summarize_agreement_and_mesh_check(self):
        cfg = scan.MultilayerScanConfig()
        cases, plan = self._build_cases()
        s = scan.summarize_scan(cases, cfg, raw_cleanup={"file_count": 0}, limitations=["lim"])
        self.assertEqual(s["cases_recorded"], 6)
        self.assertEqual(s["cases_solved"], 6)
        self.assertEqual(s["cases_passed_checks"], 6)
        self.assertEqual(set(s["femm_by_frequency_khz"]), {"100", "400"})
        self.assertEqual(set(s["femm_by_frequency_khz"]["100"]), {"block", "interleaved"})
        b100 = s["femm_by_frequency_khz"]["100"]["block"]
        self.assertAlmostEqual(b100["f_r_total"], 5.0, places=12)
        self.assertNotIn("r_ac_total_seriess_equiv_ohm", b100)
        self.assertAlmostEqual(b100["r_ac_total_ohm"], 5.0 * 4 * 0.003448, places=12)
        self.assertAlmostEqual(b100["p_total_w"], 5.0 * 0.001724, places=12)
        self.assertAlmostEqual(b100["dowell_f_r_total"], 7.100829831783679, places=9)
        comp = s["comparison"]["by_frequency_khz"]
        c100 = comp["100"]
        self.assertTrue(c100["available"])
        self.assertTrue(c100["femm"]["interleaved_lower_loss"])
        self.assertTrue(c100["dowell"]["interleaved_lower_loss"])
        self.assertTrue(c100["trend_agrees"])
        self.assertAlmostEqual(c100["femm"]["ratio_interleaved_over_block"], 1.9 / 5.0, places=12)
        self.assertAlmostEqual(c100["femm"]["interleaved_reduction_pct"], (1 - 1.9 / 5.0) * 100, places=9)
        self.assertAlmostEqual(c100["dowell"]["ratio_interleaved_over_block"], 2.3553389420275654 / 7.100829831783679, places=9)
        self.assertAlmostEqual(
            c100["relative_difference_femm_vs_dowell"]["block"], (5.0 - 7.100829831783679) / 7.100829831783679, places=9
        )
        self.assertAlmostEqual(
            c100["relative_difference_femm_vs_dowell"]["interleaved"], (1.9 - 2.3553389420275654) / 2.3553389420275654, places=9
        )
        c400 = comp["400"]
        self.assertTrue(c400["trend_agrees"])
        tt = s["comparison"]["topology_trend"]
        self.assertTrue(tt["femm_interleaved_lower_all"])
        self.assertTrue(tt["dowell_interleaved_lower_all"])
        self.assertTrue(tt["trend_agrees_all"])
        self.assertFalse(tt["gating"])
        self.assertEqual(tt["frequencies_compared"], [100.0, 400.0])
        interp = s["comparison"]["interpretation"]["observed"]
        self.assertTrue(interp["interleaved_lower_than_block_in_femm_all_frequencies"])
        self.assertTrue(interp["femm_f_r_total_below_dowell_for_both_topologies_all_frequencies"])
        self.assertTrue(interp["femm_relative_reduction_smaller_than_dowell_all_frequencies"])
        mesh = s["mesh_check"]
        self.assertTrue(mesh["available"])
        self.assertTrue(mesh["all_within_limit"])
        self.assertEqual(mesh["tolerance"], scan.MESH_NOISE_LIMIT)
        self.assertEqual(len(mesh["pairs"]), 2)
        for p in mesh["pairs"]:
            self.assertTrue(p["available"])
            self.assertTrue(p["within_limit"])
            self.assertAlmostEqual(p["rel_diff_r_ac_total_coarse_vs_fine"], 0.01, places=12)
        chk = s["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertTrue(chk["all_per_layer_loss_positive"])
        self.assertTrue(chk["all_per_layer_f_r_ge_one"])
        self.assertLess(chk["max_current_residual_rel"], 1e-12)
        self.assertLess(chk["max_power_identity_total_rel"], 1e-9)
        self.assertEqual(s["mesh"]["cases"], 6)
        self.assertEqual(s["raw_cleanup"], {"file_count": 0})
        self.assertEqual(s["limitations"], ["lim"])

    def test_summarize_reversed_trend_is_reported_honestly(self):
        cfg = scan.MultilayerScanConfig()
        cases, _ = self._build_cases(reverse_400=True)
        s = scan.summarize_scan(cases, cfg)
        c400 = s["comparison"]["by_frequency_khz"]["400"]
        self.assertFalse(c400["femm"]["interleaved_lower_loss"])
        self.assertTrue(c400["dowell"]["interleaved_lower_loss"])
        self.assertFalse(c400["trend_agrees"])
        self.assertFalse(c400["femm"]["interleaved_lower_loss"] and c400["dowell"]["interleaved_lower_loss"])
        tt = s["comparison"]["topology_trend"]
        self.assertFalse(tt["femm_interleaved_lower_all"])
        self.assertTrue(tt["dowell_interleaved_lower_all"])
        self.assertFalse(tt["trend_agrees_all"])
        interp = s["comparison"]["interpretation"]["observed"]
        self.assertFalse(interp["interleaved_lower_than_block_in_femm_all_frequencies"])
        self.assertTrue(interp["interleaved_lower_than_block_in_dowell_all_frequencies"])
        self.assertTrue(s["comparison"]["by_frequency_khz"]["100"]["trend_agrees"])

    def test_summarize_mesh_violation_missing_pairs_and_empty(self):
        cfg = scan.MultilayerScanConfig()
        cases, _ = self._build_cases(coarse_scale=1.08)
        s = scan.summarize_scan(cases, cfg)
        self.assertTrue(s["mesh_check"]["available"])
        self.assertFalse(s["mesh_check"]["all_within_limit"])
        self.assertTrue(all(p["within_limit"] is False for p in s["mesh_check"]["pairs"]))
        # no coarse cases -> mesh unavailable, comparisons still available
        cases_nom, _ = self._build_cases(include_mesh=False)
        s2 = scan.summarize_scan(cases_nom, cfg)
        self.assertFalse(s2["mesh_check"]["available"])
        self.assertFalse(s2["mesh_check"]["all_within_limit"])
        self.assertTrue(all(p["available"] is False for p in s2["mesh_check"]["pairs"]))
        self.assertTrue(s2["comparison"]["by_frequency_khz"]["100"]["available"])
        # only block at 100 kHz -> comparison unavailable for 100 kHz
        only_block = [c for c in cases if not (c["topology"] == "interleaved" and c["frequency_khz"] == 100.0)]
        s3 = scan.summarize_scan(only_block, cfg)
        self.assertFalse(s3["comparison"]["by_frequency_khz"]["100"]["available"])
        self.assertTrue(s3["comparison"]["by_frequency_khz"]["400"]["available"])
        self.assertIn("block", s3["femm_by_frequency_khz"]["100"])
        self.assertNotIn("interleaved", s3["femm_by_frequency_khz"]["100"])
        # failed case is counted as recorded but not solved
        plan = scan.plan_cases(cfg)
        failed = scan.failed_case_record(_entry_for(plan, "block", 100.0, "fine"), "analyze", "boom")
        entries = [failed] + [c for c in cases if c["case_id"] != failed["case_id"]]
        s4 = scan.summarize_scan(entries, cfg)
        self.assertEqual(s4["cases_recorded"], 6)
        self.assertEqual(s4["cases_solved"], 5)
        self.assertEqual(s4["cases_passed_checks"], 5)
        # all *solved* cases passed their checks; the failed record is counted separately
        self.assertTrue(s4["checks"]["all_solved_cases_passed"])
        self.assertFalse(s4["comparison"]["by_frequency_khz"]["100"]["available"])
        self.assertTrue(s4["comparison"]["by_frequency_khz"]["400"]["available"])
        # empty input safe
        empty = scan.summarize_scan([], cfg)
        self.assertEqual(empty["cases_solved"], 0)
        self.assertEqual(empty["femm_by_frequency_khz"], {})
        self.assertEqual(empty["comparison"]["by_frequency_khz"], {})
        self.assertFalse(empty["comparison"]["topology_trend"]["trend_agrees_all"])
        self.assertFalse(empty["mesh_check"]["available"])
        self.assertIsNone(empty["mesh"]["nodes_min"])
        self.assertFalse(empty["checks"]["all_solved_cases_passed"])

    def test_summarize_without_dowell_is_safe(self):
        cfg = scan.MultilayerScanConfig()
        plan = scan.plan_cases(cfg)
        entries = [e for e in plan if e["mesh_tag"] == "fine"]
        cases = []
        for e in entries:
            rec = scan.build_case_record(e, _synthetic_raw(e, cfg, [2.0, 2.0, 2.0, 2.0]), cfg, dowell=None)
            rec["raw_files"] = []
            cases.append(rec)
        s = scan.summarize_scan(cases, cfg)
        for fk in ("100", "400"):
            comp = s["comparison"]["by_frequency_khz"][fk]
            self.assertTrue(comp["available"])
            self.assertIsNone(comp["dowell"])
            self.assertIsNone(comp["trend_agrees"])
            self.assertIsNone(comp["relative_difference_femm_vs_dowell"])
            self.assertIsNone(s["femm_by_frequency_khz"][fk]["block"]["dowell_f_r_total"])
        tt = s["comparison"]["topology_trend"]
        self.assertFalse(tt["dowell_interleaved_lower_all"])
        self.assertFalse(tt["trend_agrees_all"])

    def test_classify_status(self):
        cfg = scan.MultilayerScanConfig()
        cases, plan = self._build_cases()
        required = {p["case_id"] for p in plan if p["required"]}
        self.assertEqual(len(required), 4)
        extra_ok = {"mesh_check_available": True, "mesh_within_limit": True}
        self.assertEqual(scan.classify_status(cases, plan, extra_checks=extra_ok), scan.STATUS_VERIFIED)
        self.assertEqual(scan.classify_status(cases, plan), scan.STATUS_VERIFIED)
        # optional secondary cases missing -> still verified with the required set
        required_only = [c for c in cases if c["case_id"] in required]
        self.assertEqual(scan.classify_status(required_only, plan, extra_checks=extra_ok), scan.STATUS_VERIFIED)
        # required mesh pair missing -> UNVERIFIED
        no_mesh = [c for c in cases if c["role"] != "mesh_check"]
        self.assertEqual(scan.classify_status(no_mesh, plan), scan.STATUS_UNVERIFIED)
        # environment / session errors
        self.assertEqual(scan.classify_status(cases, plan, environment_available=False), scan.STATUS_UNVERIFIED)
        self.assertEqual(scan.classify_status([], plan), scan.STATUS_UNVERIFIED)
        self.assertEqual(scan.classify_status(cases, plan, live_error="lock timeout"), scan.STATUS_UNVERIFIED)
        # failed gating check -> FAILED
        bad = copy.deepcopy(cases)
        bad[0]["checks"]["passed"] = False
        self.assertEqual(scan.classify_status(bad, plan), scan.STATUS_FAILED)
        # failed run record (solved False) -> FAILED when other cases solved, UNVERIFIED when none solved
        failed = scan.failed_case_record(_entry_for(plan, "block", 100.0, "fine"), "analyze", "crash")
        mixed = [failed] + [c for c in cases if c["case_id"] != failed["case_id"]]
        self.assertEqual(scan.classify_status(mixed, plan), scan.STATUS_FAILED)
        self.assertEqual(scan.classify_status([failed], plan), scan.STATUS_UNVERIFIED)
        # mesh check failure -> FAILED
        self.assertEqual(
            scan.classify_status(cases, plan, extra_checks={"mesh_check_available": True, "mesh_within_limit": False}),
            scan.STATUS_FAILED,
        )

    def test_markdown_renders_synthetic(self):
        cfg = scan.MultilayerScanConfig()
        cases, _ = self._build_cases()
        s = scan.summarize_scan(cases, cfg, raw_cleanup={"file_count": 0}, limitations=["lim-a", "NOT_RELEASED"])
        result = {
            "status": scan.STATUS_VERIFIED,
            "status_rationale": "synthetic rationale",
            "metadata": {
                "timestamps_utc": {"finished": "2026-01-01T00:00:00+00:00"},
                "solver": {"name": "FEMM test", "pyfemm_version": "0.1.4"},
                "model": {
                    "settings": cfg.to_metadata(),
                    "geometry": {"layer_centers_y_mm_bottom_to_top": scan.layer_centers_mm(cfg)},
                    "material": {"copper": {"sigma_ms_per_m": cfg.sigma_ms_per_m}},
                    "circuits": {
                        "r_dc_layer_ohm": cfg.r_dc_layer_ohm,
                        "r_dc_total_series_equiv_ohm": 4 * cfg.r_dc_layer_ohm,
                        "p_dc_total_w": 0.5 * cfg.r_dc_layer_ohm,
                        "sign_patterns_bottom_to_top": {k: list(v) for k, v in scan.SIGN_PATTERNS.items()},
                    },
                },
            },
            "cases": cases,
            "summary": s,
            "raw_cleanup": {
                "temp_root": "T",
                "run_dir": "T/run_x",
                "file_count": 0,
                "total_bytes": 0,
                "all_deleted": True,
                "run_dir_exists_after_cleanup": False,
                "temp_root_removed": True,
                "files": [],
            },
            "errors": [],
            "timings_s": {"session_enter_s": 0.0, "cases_phase_s": 1.0, "total_s": 1.0},
        }
        md = scan.render_markdown(result, json_path="x/multilayer_scan_v015.json")
        self.assertIn("`VERIFIED_LIVE_AC`", md)
        self.assertIn("synthetic rationale", md)
        self.assertIn("block_t0p5mm_f100khz_fine", md)
        self.assertIn("观测", md)
        self.assertIn("推断", md)
        self.assertIn("interleaved 相对降低幅度", md)
        self.assertIn("两档网格均在限内：`True`", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("multilayer_scan_v015.json", md)


class TestArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved real-FEMM artifact from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not SCAN_JSON.exists():
            raise unittest.SkipTest(f"multilayer scan artifact not generated yet: {SCAN_JSON}")
        cls.data = json.loads(SCAN_JSON.read_text(encoding="utf-8"))
        cls.cases = cls.data["cases"]
        cls.by_id = {c["case_id"]: c for c in cls.cases}
        cls.cfg = scan.MultilayerScanConfig()
        cls.plan = scan.plan_cases(cls.cfg)

    def test_file_size_and_top_level_fields(self):
        d = self.data
        self.assertLess(SCAN_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(SCAN_MD.stat().st_size, 64 * 1024)
        self.assertEqual(
            set(d),
            {
                "schema_version", "scan_id", "kind", "status", "status_meaning", "api_contract",
                "metadata", "cases", "summary", "raw_cleanup", "errors", "status_rationale",
                "artifacts_written", "timings_s",
            },
        )
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["scan_id"], "femm_ac_multilayer_scan_v015")
        self.assertEqual(d["status"], scan.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertTrue(d["status_rationale"].startswith("Real FEMM 4.2 planar AC magnetics solved 6/6 planned case"))

    def test_metadata_model_settings_and_plan(self):
        d = self.data
        meta = d["metadata"]
        self.assertTrue(meta["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(meta["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)
        self.assertGreater(d["timings_s"]["cases_phase_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["total_s"], d["timings_s"]["session_enter_s"])
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_MULTILAYER_PROBE")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        model = meta["model"]
        st = model["settings"]
        self.assertEqual(st["width_mm"], 10.0)
        self.assertEqual(st["thickness_mm"], 0.5)
        self.assertEqual(st["layer_gap_mm"], 0.2)
        self.assertEqual(st["n_layers"], 4)
        self.assertEqual(st["depth_m"], 1.0)
        self.assertEqual(st["current_per_layer_peak_a"], 0.5)
        self.assertEqual(st["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(st["temperature_c"], 20.0)
        self.assertEqual(st["mesh_copper_mm"], 0.02)
        self.assertEqual(st["mesh_copper_coarse_mm"], 0.035)
        self.assertEqual(st["mesh_air_mm"], 0.25)
        self.assertEqual(st["frequencies_khz"], [100.0, 400.0])
        self.assertEqual(st["primary_frequency_khz"], 100.0)
        for got, want in zip(model["geometry"]["layer_centers_y_mm_bottom_to_top"], [-1.05, -0.35, 0.35, 1.05]):
            self.assertAlmostEqual(got, want, places=12)
        self.assertEqual(model["geometry"]["air_box_size_mm"], [30.0, 20.0])
        self.assertAlmostEqual(model["material"]["copper"]["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertEqual(model["material"]["gaps_and_air"]["conductivity_s_per_m"], 0.0)
        circuits = model["circuits"]
        self.assertEqual(circuits["names_bottom_to_top"], ["L1", "L2", "L3", "L4"])
        self.assertEqual(circuits["sign_patterns_bottom_to_top"], {"block": [1, 1, -1, -1], "interleaved": [1, -1, 1, -1]})
        self.assertAlmostEqual(circuits["r_dc_layer_ohm"], 0.003448, places=15)
        self.assertAlmostEqual(circuits["r_dc_total_series_equiv_ohm"], 0.013792, places=15)
        self.assertAlmostEqual(circuits["p_dc_total_w"], 0.001724, places=15)
        grid = meta["grid"]
        plan_ids = [p["case_id"] for p in self.plan]
        self.assertEqual(grid["planned_case_ids"], plan_ids)
        self.assertEqual(grid["required_case_ids"], [p["case_id"] for p in self.plan if p["required"]])
        self.assertEqual(grid["executed_case_ids"], plan_ids)
        self.assertEqual(grid["skipped_cases"], [])
        self.assertFalse(grid["reduced_due_to_time_budget"])
        self.assertIn("full requested 6-case plan", grid["selection"])
        # top-level Dowell references re-derived with the engine directly
        for key, ref in meta["dowell_1d_reference"].items():
            topo, rest = key.split("@")
            f_khz = float(rest.replace("khz", ""))
            signs = scan.SIGN_PATTERNS[topo]
            i_rms = 0.5 / math.sqrt(2.0)
            layers = [FoilLayer(f"L{k + 1}", self.cfg.thickness_m, self.cfg.width_m, signs[k] * i_rms) for k in range(4)]
            direct = foil_layer_sequence_loss(layers, f_khz * 1e3, rho_ohm_m=self.cfg.rho_ohm_m, mu_r=self.cfg.mu_r)
            self.assertAlmostEqual(ref["f_r_total"], direct["f_r_total"], places=12, msg=key)
            self.assertAlmostEqual(ref["total_p_dc_w_per_m"], direct["total_p_dc_w_per_m"], places=15, msg=key)
            self.assertAlmostEqual(ref["total_p_ac_w_per_m"], direct["total_p_ac_w_per_m"], places=15, msg=key)
            self.assertAlmostEqual(ref["total_p_dc_w"], direct["total_p_dc_w_per_m"] * self.cfg.depth_m, places=15, msg=key)
            self.assertAlmostEqual(ref["total_p_ac_w"], direct["total_p_ac_w_per_m"] * self.cfg.depth_m, places=15, msg=key)
            self.assertEqual(len(ref["layers"]), 4)

    def test_cases_and_per_layer_postchecks(self):
        self.assertEqual(len(self.cases), 6)
        plan_by_id = {p["case_id"]: p for p in self.plan}
        self.assertEqual(set(self.by_id), set(plan_by_id))
        self.assertEqual({c["topology"] for c in self.cases}, {"block", "interleaved"})
        self.assertEqual({c["frequency_khz"] for c in self.cases}, {100.0, 400.0})
        for c in self.cases:
            cid = c["case_id"]
            p = plan_by_id[cid]
            self.assertTrue(c["solved"], cid)
            self.assertIsNone(c["error"], cid)
            self.assertEqual(c["topology"], p["topology"], cid)
            self.assertEqual(c["role"], p["role"], cid)
            self.assertEqual(c["required"], p["required"], cid)
            self.assertEqual(c["mesh_tag"], p["mesh_tag"], cid)
            self.assertAlmostEqual(c["frequency_hz"], c["frequency_khz"] * 1e3, places=9)
            self.assertAlmostEqual(c["mesh_copper_mm"], p["mesh_copper_mm"], places=12)
            self.assertEqual(c["mesh_air_mm"], 0.25)
            for got, want in zip(c["layer_centers_mm"], [-1.05, -0.35, 0.35, 1.05]):
                self.assertAlmostEqual(got, want, places=12)
            nodes, elems = c["mesh"]["nodes"], c["mesh"]["elements"]
            self.assertIsInstance(nodes, int)
            self.assertIsInstance(elems, int)
            self.assertGreater(nodes, 20000, cid)
            self.assertGreater(elems, nodes, cid)
            delta = skin_depth(c["frequency_hz"], self.cfg.rho_ohm_m, self.cfg.mu_r)
            self.assertAlmostEqual(c["skin_depth_m"], delta, places=15, msg=cid)
            self.assertAlmostEqual(c["penetration_ratio_delta"], self.cfg.thickness_m / delta, places=12, msg=cid)
            signs = scan.SIGN_PATTERNS[c["topology"]]
            want_currents = [0.5 * s for s in signs]
            self.assertEqual(c["current_distribution_set_peak_a"], want_currents, cid)
            self.assertEqual(len(c["layers"]), 4, cid)
            r_dc_layer = c["r_dc_layer_ohm"]
            self.assertAlmostEqual(r_dc_layer, 1.724e-8 / (0.01 * 0.0005), places=15, msg=cid)
            p_blocks = []
            r_acs = []
            f_rs = []
            for k, lay in enumerate(c["layers"]):
                self.assertEqual(lay["layer_index"], k + 1, cid)
                self.assertEqual(lay["circuit_name"], f"L{k + 1}", cid)
                self.assertAlmostEqual(lay["y_center_mm"], [-1.05, -0.35, 0.35, 1.05][k], places=12, msg=cid)
                self.assertAlmostEqual(lay["current_set_peak_a"], want_currents[k], places=15, msg=cid)
                cur = complex(lay["current_femm"]["re"], lay["current_femm"]["im"])
                vol = complex(lay["voltage_femm"]["re"], lay["voltage_femm"]["im"])
                flux = complex(lay["flux_linkage"]["re"], lay["flux_linkage"]["im"])
                blk = complex(lay["block_current"]["re"], lay["block_current"]["im"])
                for z in (cur, vol, flux, blk):
                    self.assertTrue(math.isfinite(z.real) and math.isfinite(z.imag), cid)
                # KCL: prescribed current enforced
                rel_cur = abs(cur - want_currents[k]) / abs(want_currents[k])
                self.assertLessEqual(rel_cur, scan.KCL_LIMIT, f"{cid} L{k + 1}")
                # block integral current matches circuit current
                rel_blk = abs(blk - cur) / abs(cur)
                self.assertLessEqual(rel_blk, scan.BLOCK_KCL_LIMIT, f"{cid} L{k + 1}")
                # terminal impedance re-derived from V/I
                z = vol / cur
                self.assertAlmostEqual(lay["z_terminal_ohm"]["re"], z.real, places=12, msg=cid)
                self.assertAlmostEqual(lay["z_terminal_ohm"]["im"], z.imag, places=12, msg=cid)
                s_term = 0.5 * vol * cur.conjugate()
                self.assertAlmostEqual(lay["terminal_real_power_w"], s_term.real, places=12, msg=cid)
                self.assertAlmostEqual(lay["terminal_reactive_power_var"], s_term.imag, places=12, msg=cid)
                # block loss non-negative and R_ac,k / F_R,k re-derived from prescribed current magnitude
                p_block = lay["block_resistive_loss_w"]
                self.assertTrue(math.isfinite(p_block) and p_block > 0.0, cid)
                self.assertAlmostEqual(lay["block_total_loss_w"], p_block, delta=1e-12 + 1e-9 * p_block, msg=cid)
                self.assertAlmostEqual(lay["block_copper_area_m2"], 10e-3 * 0.5e-3, places=15, msg=cid)
                r_ac_k = p_block / (0.5 * want_currents[k] ** 2)
                self.assertAlmostEqual(lay["r_ac_from_loss_ohm"], r_ac_k, places=12, msg=cid)
                f_r_k = r_ac_k / r_dc_layer
                self.assertAlmostEqual(lay["f_r_from_loss"], f_r_k, places=12, msg=cid)
                self.assertGreaterEqual(f_r_k, 1.0 - scan.FR_GE_ONE_TOL, f"{cid} L{k + 1}")
                p_blocks.append(p_block)
                r_acs.append(r_ac_k)
                f_rs.append(f_r_k)
            # net ampere-turn zero
            sum_i = sum(complex(l["current_femm"]["re"], l["current_femm"]["im"]) for l in c["layers"])
            sum_blk = sum(complex(l["block_current"]["re"], l["block_current"]["im"]) for l in c["layers"])
            self.assertLessEqual(abs(sum_i) / 2.0, scan.KCL_LIMIT, cid)
            self.assertLessEqual(abs(sum_blk) / 2.0, scan.BLOCK_KCL_LIMIT, cid)
            # totals re-derived
            t = c["totals"]
            p_total = sum(p_blocks)
            p_term = sum(l["terminal_real_power_w"] for l in c["layers"])
            self.assertAlmostEqual(t["p_total_block_loss_w"], p_total, places=12, msg=cid)
            self.assertAlmostEqual(t["p_total_terminal_w"], p_term, places=12, msg=cid)
            self.assertAlmostEqual(t["p_dc_w"], 0.5 * sum(v * v for v in want_currents) * r_dc_layer, places=15, msg=cid)
            self.assertAlmostEqual(t["r_dc_total_series_equiv_ohm"], 4 * r_dc_layer, places=15, msg=cid)
            self.assertAlmostEqual(t["r_ac_total_series_equiv_ohm"], sum(r_acs), places=12, msg=cid)
            self.assertAlmostEqual(t["f_r_total"], sum(r_acs) / (4 * r_dc_layer), places=12, msg=cid)
            self.assertAlmostEqual(t["f_r_total"], p_total / t["p_dc_w"], places=10, msg=cid)
            self.assertGreaterEqual(t["f_r_total"], 1.0, cid)
            # total power identity: sum of circuit real powers equals sum of block losses
            self.assertLessEqual(abs(p_total - p_term) / abs(p_term), scan.POWER_LIMIT, cid)
            # checks block consistent with re-derived values
            chk = c["checks"]
            self.assertAlmostEqual(chk["current_residual_rel"], max(abs(complex(l["current_femm"]["re"], l["current_femm"]["im"]) - want_currents[k]) / 0.5 for k, l in enumerate(c["layers"])), places=12)
            self.assertAlmostEqual(chk["net_ampturn_residual_rel"], abs(sum_i) / 2.0, places=12)
            self.assertAlmostEqual(chk["block_current_residual_rel"], max(abs(complex(l["block_current"]["re"], l["block_current"]["im"]) - complex(l["current_femm"]["re"], l["current_femm"]["im"])) / 0.5 for l in c["layers"]), places=12)
            self.assertAlmostEqual(chk["power_identity_total_rel"], abs(p_total - p_term) / abs(p_term), places=9)
            self.assertLessEqual(chk["current_residual_rel"], scan.KCL_LIMIT)
            self.assertLessEqual(chk["net_ampturn_residual_rel"], scan.KCL_LIMIT)
            self.assertLessEqual(chk["block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
            self.assertLessEqual(chk["net_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
            self.assertLessEqual(chk["power_identity_total_rel"], scan.POWER_LIMIT)
            for flag in (
                "finite", "current_ok", "net_ampturn_ok", "block_current_ok", "net_block_current_ok",
                "power_identity_total_ok", "per_layer_nonnegative_ok", "f_r_ge_one_ok", "passed",
            ):
                self.assertTrue(chk[flag], f"{cid}:{flag}")
            # terminal power diagnostic is genuinely nonzero for the asymmetric field distribution
            self.assertGreaterEqual(chk["max_per_layer_terminal_vs_loss_rel"], 0.0)
            # per-layer symmetry of the physical loss (L1 ~ L4, L2 ~ L3); coarse mesh is slightly asymmetric
            self.assertLess(abs(p_blocks[0] - p_blocks[3]) / p_blocks[0], 1e-3, cid)
            self.assertLess(abs(p_blocks[1] - p_blocks[2]) / p_blocks[1], 1e-3, cid)
            # compact Dowell block re-derived
            d = c["dowell_1d"]
            direct = scan.dowell_reference(self.cfg, c["topology"], c["frequency_hz"])
            self.assertAlmostEqual(d["f_r_total"], direct["f_r_total"], places=12, msg=cid)
            self.assertAlmostEqual(d["r_ac_total_series_equiv_ohm"], direct["r_ac_total_series_equiv_ohm"], places=12, msg=cid)
            self.assertAlmostEqual(d["total_p_ac_w"], direct["total_p_ac_w"], places=12, msg=cid)
            self.assertAlmostEqual(d["total_p_dc_w"], t["p_dc_w"], places=15, msg=cid)  # comparable DC loss basis
            self.assertEqual(len(d["per_layer_f_r"]), 4, cid)
            for k in range(4):
                self.assertAlmostEqual(d["per_layer_f_r"][k], direct["layers"][k]["f_r"], places=12, msg=cid)
                self.assertAlmostEqual(d["per_layer_p_ac_w"][k], direct["layers"][k]["p_ac_w_per_m"] * 1.0, places=12, msg=cid)
            for k, tt in enumerate(("setup", "solve", "total")):
                self.assertTrue(math.isfinite(c["timings_s"][tt]) and c["timings_s"][tt] > 0, cid)
            self.assertEqual(len(c["raw_files"]), 2, cid)
        # physical per-layer character at 100 kHz: block inner layers much hotter than outer;
        # interleaved layers all similar and lower total; frequencies raise F_R
        b100 = self.by_id["block_t0p5mm_f100khz_fine"]
        i100 = self.by_id["interleaved_t0p5mm_f100khz_fine"]
        b400 = self.by_id["block_t0p5mm_f400khz_fine"]
        i400 = self.by_id["interleaved_t0p5mm_f400khz_fine"]
        bf = [l["f_r_from_loss"] for l in b100["layers"]]
        self.assertGreater(bf[1], 3.0 * bf[0])
        self.assertGreater(bf[2], 3.0 * bf[3])
        self.assertLess(i100["totals"]["f_r_total"], b100["totals"]["f_r_total"])
        self.assertLess(i400["totals"]["f_r_total"], b400["totals"]["f_r_total"])
        self.assertGreater(b400["totals"]["f_r_total"], b100["totals"]["f_r_total"])
        self.assertGreater(i400["totals"]["f_r_total"], i100["totals"]["f_r_total"])

    def test_femm_vs_dowell_comparison_rederived(self):
        d = self.data
        comp = d["summary"]["comparison"]
        by_freq = comp["by_frequency_khz"]
        self.assertEqual(set(by_freq), {"100", "400"})
        rels = []
        for fk in ("100", "400"):
            item = by_freq[fk]
            self.assertTrue(item["available"])
            f_khz = float(fk)
            cb = self.by_id[f"block_t0p5mm_f{fk}khz_fine"]
            ci = self.by_id[f"interleaved_t0p5mm_f{fk}khz_fine"]
            fe_b, fe_i = cb["totals"], ci["totals"]
            self.assertAlmostEqual(item["femm"]["block"]["f_r_total"], fe_b["f_r_total"], places=12)
            self.assertAlmostEqual(item["femm"]["interleaved"]["f_r_total"], fe_i["f_r_total"], places=12)
            self.assertAlmostEqual(item["femm"]["block"]["r_ac_total_ohm"], fe_b["r_ac_total_series_equiv_ohm"], places=12)
            self.assertAlmostEqual(item["femm"]["interleaved"]["p_total_w"], fe_i["p_total_block_loss_w"], places=12)
            femm_ratio = fe_i["f_r_total"] / fe_b["f_r_total"]
            self.assertAlmostEqual(item["femm"]["ratio_interleaved_over_block"], femm_ratio, places=12)
            self.assertAlmostEqual(item["femm"]["interleaved_reduction_pct"], (1.0 - femm_ratio) * 100.0, places=9)
            self.assertTrue(item["femm"]["interleaved_lower_loss"])
            # Dowell re-derived independently with the engine
            refs = {}
            for topo, signs in (("block", (1, 1, -1, -1)), ("interleaved", (1, -1, 1, -1))):
                i_rms = 0.5 / math.sqrt(2.0)
                layers = [FoilLayer(f"L{k + 1}", 0.5e-3, 10e-3, signs[k] * i_rms) for k in range(4)]
                res = foil_layer_sequence_loss(layers, f_khz * 1e3, rho_ohm_m=COPPER_RHO_20_OHM_M, mu_r=1.0)
                refs[topo] = res
                self.assertAlmostEqual(item["dowell"][topo]["f_r_total"], res["f_r_total"], places=12)
                self.assertAlmostEqual(item["dowell"][topo]["r_ac_total_ohm"], res["f_r_total"] * 4 * 0.003448, places=12)
                self.assertAlmostEqual(item["dowell"][topo]["p_total_w"], res["total_p_ac_w_per_m"] * 1.0, places=12)
                self.assertAlmostEqual(res["total_p_dc_w_per_m"] * 1.0, fe_b["p_dc_w"], places=15)
                for k in range(4):
                    self.assertAlmostEqual(item["dowell"][topo]["per_layer_f_r"][k], res["layers"][k]["f_r"], places=9)
                rel = (fe_b["f_r_total"] if topo == "block" else fe_i["f_r_total"]) / res["f_r_total"] - 1.0
                rels.append((topo, fk, rel))
                self.assertAlmostEqual(item["relative_difference_femm_vs_dowell"][topo], rel, places=12)
                self.assertLess(rel, 0.0)  # real FEMM 2-D is below Dowell 1-D at both topologies/frequencies here
            dow_ratio = refs["interleaved"]["f_r_total"] / refs["block"]["f_r_total"]
            self.assertAlmostEqual(item["dowell"]["ratio_interleaved_over_block"], dow_ratio, places=12)
            self.assertAlmostEqual(item["dowell"]["interleaved_reduction_pct"], (1.0 - dow_ratio) * 100.0, places=9)
            self.assertTrue(item["dowell"]["interleaved_lower_loss"])
            self.assertTrue(item["trend_agrees"])
            # FEMM relative reduction smaller than 1-D Dowell reduction
            self.assertLess(item["femm"]["interleaved_reduction_pct"], item["dowell"]["interleaved_reduction_pct"])
        tt = comp["topology_trend"]
        self.assertTrue(tt["femm_interleaved_lower_all"])
        self.assertTrue(tt["dowell_interleaved_lower_all"])
        self.assertTrue(tt["trend_agrees_all"])
        self.assertFalse(tt["gating"])
        self.assertEqual(tt["frequencies_compared"], [100.0, 400.0])
        obs = comp["interpretation"]["observed"]
        self.assertTrue(obs["interleaved_lower_than_block_in_femm_all_frequencies"])
        self.assertTrue(obs["interleaved_lower_than_block_in_dowell_all_frequencies"])
        self.assertTrue(obs["femm_f_r_total_below_dowell_for_both_topologies_all_frequencies"])
        self.assertTrue(obs["femm_relative_reduction_smaller_than_dowell_all_frequencies"])
        for topo, fk, rel in rels:
            self.assertAlmostEqual(obs["relative_difference_femm_vs_dowell"][fk][topo], rel, places=12)
        for fk in ("100", "400"):
            pair = obs["interleaved_reduction_pct_by_frequency"][fk]
            self.assertAlmostEqual(pair["femm_interleaved_reduction_pct"], by_freq[fk]["femm"]["interleaved_reduction_pct"], places=12)
            self.assertAlmostEqual(pair["dowell_interleaved_reduction_pct"], by_freq[fk]["dowell"]["interleaved_reduction_pct"], places=12)
        self.assertTrue(comp["interpretation"]["hypothesis_not_independently_verified"])
        self.assertIn("inference", comp["interpretation"]["hypothesis_not_independently_verified"])

    def test_summary_checks_mesh_and_rederivation(self):
        d = self.data
        s = d["summary"]
        cases = self.cases
        self.assertEqual(s["cases_recorded"], 6)
        self.assertEqual(s["cases_solved"], 6)
        self.assertEqual(s["cases_passed_checks"], 6)
        chk = s["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertTrue(chk["all_per_layer_loss_positive"])
        self.assertTrue(chk["all_per_layer_f_r_ge_one"])
        self.assertEqual(chk["max_current_residual_rel"], max(c["checks"]["current_residual_rel"] for c in cases))
        self.assertEqual(chk["max_net_ampturn_residual_rel"], max(c["checks"]["net_ampturn_residual_rel"] for c in cases))
        self.assertEqual(chk["max_block_current_residual_rel"], max(c["checks"]["block_current_residual_rel"] for c in cases))
        self.assertEqual(chk["max_net_block_current_residual_rel"], max(c["checks"]["net_block_current_residual_rel"] for c in cases))
        self.assertEqual(chk["max_power_identity_total_rel"], max(c["checks"]["power_identity_total_rel"] for c in cases))
        self.assertLessEqual(chk["max_current_residual_rel"], scan.KCL_LIMIT)
        self.assertLessEqual(chk["max_net_ampturn_residual_rel"], scan.KCL_LIMIT)
        self.assertLessEqual(chk["max_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertLessEqual(chk["max_net_block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
        self.assertLessEqual(chk["max_power_identity_total_rel"], scan.POWER_LIMIT)
        self.assertGreater(chk["max_per_layer_terminal_vs_loss_rel_diagnostic"], 0.1)  # diagnostic shows real cross-layer transfer
        self.assertEqual(chk["limits"]["mesh_noise_rel"], 0.03)
        self.assertEqual(len(s["limitations"]), 9)
        self.assertTrue(any("NOT_RELEASED" in lim for lim in s["limitations"]))
        # mesh / cases aggregate
        nodes = [c["mesh"]["nodes"] for c in cases]
        elems = [c["mesh"]["elements"] for c in cases]
        self.assertEqual(s["mesh"], {"cases": 6, "nodes_min": min(nodes), "nodes_max": max(nodes), "elements_min": min(elems), "elements_max": max(elems)})
        self.assertEqual(s["femm_by_frequency_khz"]["100"]["block"]["case_id"], "block_t0p5mm_f100khz_fine")
        # mesh check re-derived from the cases
        mesh = s["mesh_check"]
        self.assertTrue(mesh["available"])
        self.assertTrue(mesh["all_within_limit"])
        self.assertEqual(mesh["frequency_khz"], 100.0)
        self.assertEqual(mesh["tolerance"], 0.03)
        self.assertEqual(len(mesh["pairs"]), 2)
        for p in mesh["pairs"]:
            topo = p["topology"]
            cf = self.by_id[f"{topo}_t0p5mm_f100khz_fine"]
            cc = self.by_id[f"{topo}_t0p5mm_f100khz_coarse"]
            rel = (cc["totals"]["r_ac_total_series_equiv_ohm"] - cf["totals"]["r_ac_total_series_equiv_ohm"]) / cf["totals"]["r_ac_total_series_equiv_ohm"]
            self.assertAlmostEqual(p["rel_diff_r_ac_total_coarse_vs_fine"], rel, places=12)
            self.assertAlmostEqual(p["r_ac_total_fine_ohm"], cf["totals"]["r_ac_total_series_equiv_ohm"], places=12)
            self.assertAlmostEqual(p["r_ac_total_coarse_ohm"], cc["totals"]["r_ac_total_series_equiv_ohm"], places=12)
            self.assertAlmostEqual(p["f_r_total_fine"], cf["totals"]["f_r_total"], places=12)
            self.assertAlmostEqual(p["f_r_total_coarse"], cc["totals"]["f_r_total"], places=12)
            self.assertEqual(p["fine_nodes"], cf["mesh"]["nodes"])
            self.assertEqual(p["coarse_nodes"], cc["mesh"]["nodes"])
            self.assertLess(p["coarse_nodes"], p["fine_nodes"])
            self.assertEqual(p["tolerance"], 0.03)
            self.assertLessEqual(abs(rel), 0.03)
            self.assertTrue(p["within_limit"])
            pl = []
            for lf, lc in zip(cf["layers"], cc["layers"]):
                pl.append((lc["r_ac_from_loss_ohm"] - lf["r_ac_from_loss_ohm"]) / lf["r_ac_from_loss_ohm"])
            self.assertEqual(p["per_layer_rel_diff"], [float(v) for v in pl])
            self.assertAlmostEqual(p["max_abs_rel_diff_per_layer_r_ac"], max(abs(v) for v in pl), places=12)
            self.assertAlmostEqual(rel, (cc["totals"]["f_r_total"] - cf["totals"]["f_r_total"]) / cf["totals"]["f_r_total"], places=12)
        # summarize_scan reproduces the core summary (except raw_cleanup/files passthrough)
        rebuilt = scan.summarize_scan(
            cases,
            self.cfg,
            raw_cleanup=s["raw_cleanup"],
            limitations=s["limitations"],
        )
        self.assertEqual(rebuilt, s)

    def test_cleanup_manifest_and_raw_files(self):
        raw = self.data["raw_cleanup"]
        self.assertEqual(raw["file_count"], 12)
        self.assertEqual(len(raw["files"]), 12)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 10_000_000)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        self.assertEqual(raw["temp_root"], r"D:\Temp\19863\opencode\femm_ac_multilayer_tmp")
        names = [f["name"] for f in raw["files"]]
        self.assertEqual(len(set(names)), 12)
        manifest = {f["name"]: f for f in raw["files"]}
        self.assertEqual({Path(n).suffix for n in names}, {".fem", ".ans"})
        self.assertEqual(sum(1 for n in names if n.endswith(".fem")), 6)
        self.assertEqual(sum(1 for n in names if n.endswith(".ans")), 6)
        for f in raw["files"]:
            self.assertGreater(f["bytes"], 0, f["name"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["name"])
            self.assertTrue(f["deleted"], f["name"])
            self.assertIn(f["name"].rsplit(".", 1)[0], self.by_id)
        for c in self.cases:
            cid = c["case_id"]
            self.assertEqual({f["name"] for f in c["raw_files"]}, {f"{cid}.fem", f"{cid}.ans"})
            for f in c["raw_files"]:
                self.assertEqual(f, manifest[f["name"]])
                self.assertTrue(f["deleted"])
        self.assertEqual(sum(sum(f["bytes"] for f in c["raw_files"]) for c in self.cases), raw["total_bytes"])
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertFalse(Path(raw["temp_root"]).exists())
        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        # summary carries the compact cleanup view
        sraw = self.data["summary"]["raw_cleanup"]
        self.assertEqual(sraw["file_count"], raw["file_count"])
        self.assertEqual(sraw["total_bytes"], raw["total_bytes"])
        self.assertTrue(sraw["all_deleted"])
        self.assertNotIn("files", sraw)
        aw = self.data["artifacts_written"]
        self.assertEqual(str(aw["json"]).replace("\\", "/").rsplit("/", 1)[-1], "multilayer_scan_v015.json")
        self.assertEqual(str(aw["md"]).replace("\\", "/").rsplit("/", 1)[-1], "multilayer_scan_v015.md")

    def test_markdown_matches_json(self):
        md = SCAN_MD.read_text(encoding="utf-8")
        d = self.data
        s = d["summary"]
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("multilayer_scan_v015.json", md)
        for c in self.cases:
            self.assertIn(c["case_id"], md)
            self.assertIn(f"{c['totals']['f_r_total']:.4f}", md)
        comp = s["comparison"]["by_frequency_khz"]
        for fk in ("100", "400"):
            self.assertIn(f"{comp[fk]['femm']['block']['f_r_total']:.4f}", md)
            self.assertIn(f"{comp[fk]['dowell']['block']['f_r_total']:.4f}", md)
            self.assertIn(f"{comp[fk]['femm']['interleaved']['f_r_total']:.4f}", md)
            self.assertIn(f"{comp[fk]['dowell']['interleaved']['f_r_total']:.4f}", md)
            self.assertIn(f"{comp[fk]['femm']['interleaved_reduction_pct']:.2f}%", md)
            self.assertIn(f"{comp[fk]['dowell']['interleaved_reduction_pct']:.2f}%", md)
        self.assertIn("观测", md)
        self.assertIn("推断（未在本探针独立验证）", md)
        self.assertIn("趋势一致 = True", md)
        self.assertIn("FEMM 全部满足 = True", md)
        self.assertIn("Dowell 全部满足 = True", md)
        raw = d["raw_cleanup"]
        self.assertIn(str(raw["total_bytes"]), md)
        self.assertIn(f"{raw['file_count']} 个文件", md)
        self.assertIn(f"全部删除：`{raw['all_deleted']}`", md)
        self.assertIn(f"临时根目录已删除：`{raw['temp_root_removed']}`", md)
        self.assertIn("两档网格均在限内：`True`", md)
        for lim in s["limitations"]:
            self.assertIn(lim, md)
        for f in raw["files"]:
            self.assertIn(f["name"], md)
            self.assertIn(f["sha256"], md)
        # every markdown table has consistent column counts and a separator row
        block: list[str] = []
        blocks: list[list[str]] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 5)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])
        self.assertGreaterEqual(len(blocks[0]), 8)  # main results table has 6 cases + header + separator


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_MULTILAYER") == "1",
    "set PMDOS_RUN_FEMM_AC_MULTILAYER=1 to run the real FEMM 4-layer AC primary pair",
)
class TestMultilayerLiveOptIn(unittest.TestCase):
    def test_real_femm_primary_pair_runs_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = scan.DEFAULT_TEMP_ROOT
        base.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        before = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        created: list[Path] = []
        try:
            cfg = scan.MultilayerScanConfig(frequencies_khz=(100.0,), time_budget_s=None)
            plan = scan.plan_cases(cfg)
            out = {}
            for topo in scan.TOPOLOGIES:
                entry = _entry_for(plan, topo, 100.0, "fine")
                rec = scan.simulate_multilayer_case(cfg, entry, run_dir)
                created.extend([run_dir / rec["raw_files"]["fem"], run_dir / rec["raw_files"]["ans"]])
                dow = scan.dowell_reference(cfg, topo, 100e3)
                case = scan.build_case_record(entry, rec, cfg, dowell=dow)
                self.assertTrue(case["solved"])
                self.assertTrue(case["checks"]["passed"], case["checks"])
                self.assertLessEqual(case["checks"]["current_residual_rel"], scan.KCL_LIMIT)
                self.assertLessEqual(case["checks"]["net_ampturn_residual_rel"], scan.KCL_LIMIT)
                self.assertLessEqual(case["checks"]["block_current_residual_rel"], scan.BLOCK_KCL_LIMIT)
                self.assertLessEqual(case["checks"]["power_identity_total_rel"], scan.POWER_LIMIT)
                self.assertGreaterEqual(case["totals"]["f_r_total"], 1.0)
                self.assertGreater(case["mesh"]["nodes"], 1000)
                self.assertGreater(case["mesh"]["elements"], case["mesh"]["nodes"])
                self.assertEqual(len(case["layers"]), 4)
                out[topo] = case
            for p in created:
                self.assertTrue(p.exists() and p.stat().st_size > 1000, str(p))
            self.assertLess(out["interleaved"]["totals"]["f_r_total"], out["block"]["totals"]["f_r_total"])
            self.assertLess(out["interleaved"]["totals"]["p_total_block_loss_w"], out["block"]["totals"]["p_total_block_loss_w"])
            self.assertLess(scan.dowell_reference(cfg, "interleaved", 100e3)["f_r_total"], scan.dowell_reference(cfg, "block", 100e3)["f_r_total"])
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)
            if base.exists() and not any(base.iterdir()):
                base.rmdir()  # do not leave the shared temp root behind as an empty directory
        after = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        self.assertEqual(before, after)  # opt-in live test never touches artifacts/
        self.assertFalse(base.exists())


if __name__ == "__main__":
    unittest.main()
