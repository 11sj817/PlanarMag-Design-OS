"""Offline-first tests for the real-FEMM 2-D AC single-foil 1 MHz probe (V0.1.6).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_1mhz_probe_v016.py`` (config/plan
    order, required vs supporting runs, run ids, mesh scale relative to skin depth,
    1-D deviation arithmetic, per-run gating checks, complex V/I -> R_ac record
    assembly, failed-run records, two-mesh noise comparison, frequency monotonicity,
    summary aggregation, three-state classification, Li 2026 scope relationship,
    markdown helpers);
  * read-only re-derivation of the delivered ``foil_1mhz_v016.json`` / ``.md``:
    3 sections x (100/400/1000 kHz fine + 1000 kHz coarse) = 12 real FEMM runs,
    R_ac = Re(V/I), X = Im(V/I), complex V/I residual, block loss = 0.5*Re(V*I*),
    KCL/block-KCL/power/non-negativity checks, 1-D reference factors, 1 MHz mesh
    noise <= 1 %, frequency monotonicity, raw cleanup manifest (size/SHA-256,
    deleted flags, temp root removed), Li 2026 relationship wording, and untouched
    V0.1.3/V0.1.4 artifacts + curated literature JSONL.
Opt-in live run:
  * set PMDOS_RUN_FEMM_AC_1MHZ_PROBE=1 to execute the full real FEMM probe in a
    dedicated temporary directory with write_artifacts=False (never touches artifacts/).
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

from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.femm.ac_probe import FemmAcFoilSpec, ac_reference_factors  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_1mhz_probe_v016"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_1mhz_probe_v016.py")
assert _SPEC is not None and _SPEC.loader is not None
probe = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = probe
_SPEC.loader.exec_module(probe)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
OUT_JSON = ARTIFACT_DIR / "foil_1mhz_v016.json"
OUT_MD = ARTIFACT_DIR / "foil_1mhz_v016.md"
V013_JSON = ARTIFACT_DIR / "ac_magnetics_probe.json"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
LI2026_JSONL = ROOT / "datasets" / "literature" / "curated_benchmark_points_v015.jsonl"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 250 * 1024


# ---------------------------------------------------------------------------
# Synthetic helpers (pure tests only; never presented as FEMM data)
# ---------------------------------------------------------------------------


def _pair(c: complex) -> dict:
    return {"re": float(c.real), "im": float(c.imag)}


def _synthetic_rec(
    entry: dict,
    spec: FemmAcFoilSpec,
    r_ac_ohm: float,
    *,
    x_ohm: float = 0.2,
    current: complex = 1.0 + 0j,
    block_current: complex | None = None,
    z_recorded: complex | None = None,
    p_block: float | None = None,
    nodes: int = 1234,
    elements: int = 2345,
    mesh_mm: float | None = None,
    frequency_hz: float | None = None,
) -> dict:
    """Minimal simulate_ac_foil_case() result consumed by build_run_record."""
    freq = float(entry["frequency_hz"] if frequency_hz is None else frequency_hz)
    z = complex(r_ac_ohm, x_ohm)
    voltage = z * current
    p_expected = 0.5 * (voltage * current.conjugate()).real
    z_rec = z if z_recorded is None else z_recorded
    bcur = current if block_current is None else block_current
    p_blk = p_expected if p_block is None else p_block
    return {
        "frequency_hz": freq,
        "mesh_copper_mm": float(entry["mesh_copper_mm"] if mesh_mm is None else mesh_mm),
        "mesh_air_mm": 0.5,
        "mesh": {"nodes": nodes, "elements": elements},
        "circuit": {
            "current": _pair(current),
            "voltage": _pair(voltage),
            "flux_linkage": _pair(0.1 * current),
        },
        "impedance": {"re_ohm": z_rec.real, "im_ohm": z_rec.imag, "magnitude_ohm": abs(z_rec), "phase_deg": 0.0},
        "losses": {
            "resistive_loss_block_integral_w": p_blk,
            "total_loss_block_integral_w": p_blk,
            "magnetic_energy_block_integral_j": 0.25,
            "total_current_block_integral": _pair(bcur),
            "copper_area_m2": spec.width_m * spec.thickness_m,
            "aj_block_integral": _pair(0.0j),
        },
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


def _fake_case(
    entry: dict,
    *,
    fr: float | None = None,
    r_ac_ohm: float | None = None,
    nodes: int = 1000,
    elements: int = 2000,
    solved: bool = True,
    passed: bool = True,
) -> dict:
    """Compact case record with just the keys consumed by summarize/noise/monotonic helpers."""
    r_dc = probe.spec_for_run(probe.ProbeConfig(), entry).r_dc_analytic_ohm
    r_ac = float(fr * r_dc if r_ac_ohm is None else r_ac_ohm)
    f_r = r_ac / r_dc
    if not solved:
        return probe.failed_run_record(entry, "analyze", "simulated failure")
    return {
        "run_id": entry["run_id"],
        "section_id": entry["section_id"],
        "required": entry["required"],
        "level": entry["level"],
        "width_mm": entry["width_mm"],
        "thickness_mm": entry["thickness_mm"],
        "frequency_khz": entry["frequency_khz"],
        "frequency_hz": entry["frequency_hz"],
        "solved": True,
        "mesh_copper_mm": entry["mesh_copper_mm"],
        "mesh": {"nodes": nodes, "elements": elements},
        "mesh_over_skin_depth": entry["mesh_over_skin_depth"],
        "r_dc_ohm": r_dc,
        "r_ac_ohm": r_ac,
        "x_ohm": 0.1,
        "r_ac_over_r_dc": f_r,
        "one_d": {"f_r_symmetric_slab": 1.0 + 0.01 * f_r, "f_r_dowell_m1": 1.1 + 0.02 * f_r},
        "checks": {
            "kcl_current_residual_rel": 1e-12,
            "kcl_block_current_residual_rel": 1e-12,
            "power_identity_rel": 1e-10,
            "complex_vi_consistency_rel": 0.0,
            "passed": bool(passed),
        },
    }


def _all_fake_cases(plan: list[dict], *, base_fr: dict[str, dict[str, float]] | None = None) -> list[dict]:
    """Monotonic fine-mesh fake cases for all planned runs; coarse 1 MHz about 0.3% away."""
    freqs = {"a_3p6x0p07": {100.0: 1.08, 400.0: 1.30, 1000.0: 1.52},
             "b_10x0p5": {100.0: 1.92, 400.0: 3.70, 1000.0: 5.87},
             "c_li2p56x0p08": {100.0: 1.06, 400.0: 1.27, 1000.0: 1.50}}
    out = []
    for p in plan:
        fr = (base_fr or freqs)[p["section_id"]][float(p["frequency_khz"])]
        if p["level"] == "coarse":
            fr = fr * 1.003
        out.append(_fake_case(p, fr=fr, nodes=100 + int(p["frequency_khz"]), elements=200 + int(p["frequency_khz"])))
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _table_blocks(md: str) -> list[list[str]]:
    block: list[str] = []
    blocks: list[list[str]] = []
    for line in md.splitlines() + [""]:
        if line.startswith("|"):
            block.append(line)
        elif block:
            blocks.append(block)
            block = []
    return blocks


# ---------------------------------------------------------------------------
# Pure tests: config / plan / spec
# ---------------------------------------------------------------------------


class TestPlanAndConfig(unittest.TestCase):
    def test_default_config_sections_and_plan(self):
        cfg = probe.ProbeConfig()
        self.assertEqual([s.section_id for s in cfg.sections], ["a_3p6x0p07", "b_10x0p5", "c_li2p56x0p08"])
        by_id = {s.section_id: s for s in cfg.sections}
        self.assertEqual((by_id["a_3p6x0p07"].width_mm, by_id["a_3p6x0p07"].thickness_mm), (3.6, 0.07))
        self.assertEqual((by_id["b_10x0p5"].width_mm, by_id["b_10x0p5"].thickness_mm), (10.0, 0.5))
        self.assertEqual((by_id["c_li2p56x0p08"].width_mm, by_id["c_li2p56x0p08"].thickness_mm), (2.56, 0.08))
        self.assertEqual(by_id["a_3p6x0p07"].mesh_fine_mm, 0.006)
        self.assertEqual(by_id["b_10x0p5"].mesh_fine_mm, 0.008)
        self.assertEqual(by_id["c_li2p56x0p08"].mesh_fine_mm, 0.006)
        self.assertTrue(all(s.mesh_coarse_mm == 0.010 for s in cfg.sections))
        self.assertEqual(cfg.frequencies_khz, (100.0, 400.0, 1000.0))
        self.assertEqual(cfg.noise_frequency_khz, 1000.0)
        self.assertEqual(cfg.depth_m, 1.0)
        self.assertEqual(cfg.current_peak_a, 1.0)
        self.assertEqual(cfg.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(cfg.temperature_c, 20.0)
        self.assertEqual((cfg.box_half_x_m, cfg.box_half_y_m), (15.0e-3, 10.0e-3))
        self.assertEqual(cfg.mesh_air_mm, 0.5)
        self.assertEqual(cfg.mesh_noise_tol_rel, 0.01)
        self.assertEqual(cfg.time_budget_s, 240.0)

        plan = probe.plan_runs(cfg)
        self.assertEqual(len(plan), 12)
        self.assertEqual(len({p["run_id"] for p in plan}), 12)
        ids = [p["run_id"] for p in plan]
        required = [p["run_id"] for p in plan if p["required"]]
        self.assertEqual(
            required,
            [
                "a_3p6x0p07_f100khz_mc0p006mm",
                "a_3p6x0p07_f1000khz_mc0p006mm",
                "a_3p6x0p07_f1000khz_mc0p010mm",
                "b_10x0p5_f100khz_mc0p008mm",
                "b_10x0p5_f1000khz_mc0p008mm",
                "b_10x0p5_f1000khz_mc0p010mm",
            ],
        )
        self.assertEqual(ids[:6], required)  # required runs scheduled first
        self.assertEqual(len(probe.REQUIRED_SECTIONS), 2)
        for p in plan:
            self.assertAlmostEqual(p["width_m"], p["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["thickness_m"], p["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["mesh_copper_m"], p["mesh_copper_mm"] * 1e-3, places=15)
            self.assertEqual(probe._safe_tag(p["run_id"]), p["run_id"])
            self.assertAlmostEqual(p["elements_across_thickness"], p["thickness_mm"] / p["mesh_copper_mm"], places=12)
            # 999-ish check: delta(1 MHz, 20 C) ~= 66.08 um, delta(100 kHz) ~= 208.97 um
            if p["frequency_khz"] == 1000.0:
                self.assertAlmostEqual(p["skin_depth_m"] * 1e6, 66.08, places=2)
            if p["frequency_khz"] == 100.0:
                self.assertAlmostEqual(p["skin_depth_m"] * 1e6, 208.97, places=2)
            self.assertAlmostEqual(p["mesh_over_skin_depth"], p["mesh_copper_m"] / p["skin_depth_m"], places=12)
            self.assertLessEqual(p["mesh_over_skin_depth"], 0.152)
            if p["frequency_khz"] != 1000.0:
                self.assertEqual(p["level"], "fine")
        # only 1 MHz has coarse runs (one per section)
        coarse = [p for p in plan if p["level"] == "coarse"]
        self.assertEqual(len(coarse), 3)
        self.assertTrue(all(p["frequency_khz"] == 1000.0 for p in coarse))
        self.assertTrue(all(not p["required"] for p in coarse if p["section_id"] == "c_li2p56x0p08"))
        # supporting runs: 400 kHz fine for A/B and all section C runs
        supporting = [p["run_id"] for p in plan if not p["required"]]
        self.assertEqual(
            supporting,
            [
                "a_3p6x0p07_f400khz_mc0p006mm",
                "b_10x0p5_f400khz_mc0p008mm",
                "c_li2p56x0p08_f100khz_mc0p006mm",
                "c_li2p56x0p08_f400khz_mc0p006mm",
                "c_li2p56x0p08_f1000khz_mc0p006mm",
                "c_li2p56x0p08_f1000khz_mc0p010mm",
            ],
        )

        meta = cfg.to_metadata()
        self.assertEqual(len(meta["sections"]), 3)
        self.assertEqual(meta["frequencies_khz"], [100.0, 400.0, 1000.0])
        self.assertEqual(meta["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6)
        self.assertEqual(meta["air_box_full_mm"], [30.0, 20.0])
        self.assertEqual(meta["depth_m"], 1.0)
        self.assertEqual(meta["time_budget_s"], 240.0)

    def test_ids_and_tags(self):
        self.assertEqual(probe._num_tag(3.6), "3p6")
        self.assertEqual(probe._num_tag(0.07), "0p07")
        self.assertEqual(probe._num_tag(1000.0), "1000")
        self.assertEqual(probe.mesh_tag(0.006), "0p006")
        self.assertEqual(probe.mesh_tag(0.010), "0p010")
        self.assertEqual(probe.run_id_for("a_3p6x0p07", 1000.0, 0.006), "a_3p6x0p07_f1000khz_mc0p006mm")
        self.assertTrue(probe.is_required_run("a_3p6x0p07", 100.0, "fine"))
        self.assertTrue(probe.is_required_run("b_10x0p5", 1000.0, "fine"))
        self.assertTrue(probe.is_required_run("b_10x0p5", 1000.0, "coarse"))
        self.assertFalse(probe.is_required_run("c_li2p56x0p08", 1000.0, "fine"))
        self.assertFalse(probe.is_required_run("a_3p6x0p07", 400.0, "fine"))
        self.assertFalse(probe.is_required_run("a_3p6x0p07", 100.0, "coarse"))

    def test_config_and_section_validation(self):
        good = probe.FoilSection("x_1x2", 1.0, 2.0, "role", 0.1, 0.2)
        self.assertEqual(good.section_id, "x_1x2")
        bad_sections = [
            {"section_id": "bad id", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "mesh_fine_mm": 0.01, "mesh_coarse_mm": 0.02},
            {"section_id": "x", "width_mm": 0.0, "thickness_mm": 0.1, "role": "", "mesh_fine_mm": 0.01, "mesh_coarse_mm": 0.02},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "mesh_fine_mm": 0.03, "mesh_coarse_mm": 0.02},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.1, "role": "", "mesh_fine_mm": 0.02, "mesh_coarse_mm": 0.02},
            {"section_id": "x", "width_mm": 1.0, "thickness_mm": 0.05, "role": "", "mesh_fine_mm": 0.02, "mesh_coarse_mm": 0.06},
        ]
        for kwargs in bad_sections:
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                probe.FoilSection(**kwargs)

        bad_cfg_kwargs = [
            {"sections": (good,)},
            {"sections": (good, good)},
            {"sections": ("not a section", good)},
            {"frequencies_khz": (100.0,)},
            {"frequencies_khz": (100.0, 400.0)},  # missing 1000
            {"frequencies_khz": (400.0, 1000.0)},  # missing 100
            {"frequencies_khz": (100.0, 1000.0, 1000.0)},
            {"frequencies_khz": (100.0, 1000.0), "noise_frequency_khz": 400.0},
            {"mesh_air_mm": 0.0},
            {"mesh_air_mm": 20.0},
            {"box_half_x_m": 5.05e-3},  # < 0.1 mm clearance for w = 10 mm
            {"box_half_y_m": 0.25005e-3},  # < 0.1 mm clearance for t = 0.5 mm
            {"temperature_c": 80.0},
            {"rho_ohm_m": -1.0},
            {"mu_r": 0.0},
            {"mesh_noise_tol_rel": 0.0},
            {"mesh_noise_tol_rel": 1.0},
            {"mesh_noise_tol_rel": float("nan")},
            {"time_budget_s": 0.0},
            {"time_budget_s": float("inf")},
            {"min_angle_deg": 40.0},
            {"acsolver": 2},
            {"precision": 1.0},
            {"circuit_name": "bad name"},
            {"sections": (probe.FoilSection("x", 1.0, 0.05, "", 0.02, 0.04),)},  # < 2 sections
        ]
        for kwargs in bad_cfg_kwargs:
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                probe.ProbeConfig(**kwargs)
        self.assertIsNone(probe.ProbeConfig(time_budget_s=None).time_budget_s)
        with self.assertRaises(KeyError):
            probe.ProbeConfig().section_by_id("missing")

    def test_spec_for_run_matches_probe_api(self):
        cfg = probe.ProbeConfig()
        for entry in probe.plan_runs(cfg):
            spec = probe.spec_for_run(cfg, entry)
            self.assertIsInstance(spec, FemmAcFoilSpec)
            self.assertAlmostEqual(spec.width_m, entry["width_m"])
            self.assertAlmostEqual(spec.thickness_m, entry["thickness_m"])
            self.assertAlmostEqual(spec.mesh_copper_m, entry["mesh_copper_m"])
            self.assertAlmostEqual(spec.mesh_copper_coarse_m, entry["mesh_copper_m"])
            self.assertAlmostEqual(spec.mesh_air_m, 0.5e-3)
            self.assertAlmostEqual(spec.depth_m, 1.0)
            self.assertAlmostEqual(spec.rho_ohm_m, 1.724e-8)
            self.assertAlmostEqual(spec.sigma_ms_per_m, 1.0 / 1.724e-8 / 1e6, places=9)
            self.assertEqual(spec.current_peak_a, 1.0)
            self.assertEqual(spec.mu_r, 1.0)
            self.assertEqual(spec.ac_frequencies_hz, (entry["frequency_hz"],))
            self.assertEqual(spec.precision, 1e-9)
            self.assertEqual(spec.min_angle_deg, 30.0)
            self.assertEqual(spec.acsolver, 0)
            self.assertEqual(spec.circuit_name, "foil")
            expected_rdc = 1.724e-8 * 1.0 / (spec.width_m * spec.thickness_m)
            self.assertAlmostEqual(spec.r_dc_analytic_ohm, expected_rdc, places=15)
        a = probe.plan_runs(cfg)[0]
        spec_a = probe.spec_for_run(cfg, a)
        self.assertAlmostEqual(spec_a.r_dc_analytic_ohm, 1.724e-8 / (3.6e-3 * 0.07e-3), places=12)
        self.assertAlmostEqual(spec_a.r_dc_analytic_ohm, 0.06841269841269841, places=12)


# ---------------------------------------------------------------------------
# Pure tests: checks, record assembly, noise, monotonicity, summary, status
# ---------------------------------------------------------------------------


class TestPureRecordsAndChecks(unittest.TestCase):
    def test_one_d_deviations(self):
        ref = ac_reference_factors(FemmAcFoilSpec(), 1.0e6)
        self.assertAlmostEqual(ref["f_r_symmetric_slab"], 3.7880, places=4)
        dev = probe.one_d_deviations(5.8656, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
        self.assertAlmostEqual(dev["rel_diff_vs_symmetric_slab"], (5.8656 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(dev["rel_diff_vs_dowell_m1"], (5.8656 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
        self.assertTrue(dev["between_1d_brackets"])
        outside = probe.one_d_deviations(1.5, 1.0070, 1.1068)
        self.assertFalse(outside["between_1d_brackets"])
        self.assertGreater(outside["rel_diff_vs_symmetric_slab"], 0.0)
        self.assertGreater(outside["rel_diff_vs_dowell_m1"], 0.0)
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                probe.one_d_deviations(bad, 1.0, 1.1)
            with self.assertRaises(ValueError):
                probe.one_d_deviations(1.0, bad, 1.1)
            with self.assertRaises(ValueError):
                probe.one_d_deviations(1.0, 1.0, bad)

    def test_evaluate_run_checks_pass_and_fail(self):
        base = dict(
            r_ac_ohm=0.02,
            r_dc_ohm=0.003448,
            x_ohm=1.9,
            kcl_current_residual_rel=0.0,
            kcl_block_current_residual_rel=1e-11,
            power_identity_rel=1e-10,
            vi_consistency_rel=0.0,
            block_resistive_loss_w=0.01,
            expected_power_w=0.01,
        )
        ok = probe.evaluate_run_checks(**base)
        self.assertTrue(ok["passed"])
        for key in (
            "finite_positive",
            "loss_nonnegative",
            "r_ac_ge_r_dc",
            "kcl_current_ok",
            "kcl_block_current_ok",
            "power_identity_ok",
            "complex_vi_consistency_ok",
        ):
            self.assertTrue(ok[key], key)
        fail_cases = [
            ("finite_positive", {"r_ac_ohm": float("nan")}),
            ("finite_positive", {"r_ac_ohm": 0.0}),
            ("finite_positive", {"r_dc_ohm": -1.0}),
            ("loss_nonnegative", {"block_resistive_loss_w": -1e-6}),
            ("loss_nonnegative", {"expected_power_w": -1e-6}),
            ("r_ac_ge_r_dc", {"r_ac_ohm": 0.002}),
            ("kcl_current_ok", {"kcl_current_residual_rel": 1e-4}),
            ("kcl_block_current_ok", {"kcl_block_current_residual_rel": 1e-4}),
            ("power_identity_ok", {"power_identity_rel": 1e-4}),
            ("complex_vi_consistency_ok", {"vi_consistency_rel": 1e-6}),
        ]
        for flag, override in fail_cases:
            out = probe.evaluate_run_checks(**dict(base, **override))
            self.assertFalse(out[flag], (flag, override))
            self.assertFalse(out["passed"], (flag, override))

    def test_build_run_record_from_synthetic_result(self):
        cfg = probe.ProbeConfig()
        entry = next(p for p in probe.plan_runs(cfg) if p["run_id"] == "b_10x0p5_f400khz_mc0p008mm")
        spec = probe.spec_for_run(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        r_ac = 1.5 * r_dc
        current = 1.0 + 0j
        x = 0.31
        z = complex(r_ac, x)
        rec = _synthetic_rec(entry, spec, r_ac, x_ohm=x, current=current, block_current=current * (1 + 1e-12))
        lv = probe.build_run_record(entry, rec, spec)

        self.assertEqual(lv["run_id"], entry["run_id"])
        self.assertEqual(lv["section_id"], "b_10x0p5")
        self.assertEqual(lv["level"], "fine")
        self.assertFalse(lv["required"])  # 400 kHz is supporting evidence, not a required run
        self.assertTrue(lv["solved"])
        self.assertEqual(lv["mesh"], {"nodes": 1234, "elements": 2345})
        self.assertAlmostEqual(lv["r_dc_ohm"], r_dc, places=15)
        self.assertAlmostEqual(lv["r_ac_ohm"], r_ac, places=12)
        self.assertAlmostEqual(lv["x_ohm"], x, places=12)
        self.assertAlmostEqual(lv["r_ac_over_r_dc"], 1.5, places=12)
        self.assertAlmostEqual(lv["circuit"]["current"]["re"], 1.0, places=15)
        self.assertAlmostEqual(lv["circuit"]["current"]["im"], 0.0, places=15)
        v_rec = complex(lv["circuit"]["voltage"]["re"], lv["circuit"]["voltage"]["im"])
        i_rec = complex(lv["circuit"]["current"]["re"], lv["circuit"]["current"]["im"])
        self.assertAlmostEqual((v_rec / i_rec).real, lv["r_ac_ohm"], places=12)
        self.assertAlmostEqual((v_rec / i_rec).imag, lv["x_ohm"], places=12)
        self.assertAlmostEqual(lv["impedance"]["magnitude_ohm"], abs(z), places=12)
        self.assertAlmostEqual(lv["impedance"]["equivalent_inductance_from_X_h"], x / (2 * math.pi * 400e3), places=12)
        self.assertAlmostEqual(lv["impedance"]["equivalent_inductance_from_flux_h"], 0.1, places=12)
        self.assertAlmostEqual(lv["losses"]["expected_power_from_circuit_w"], 0.5 * r_ac, places=15)
        self.assertAlmostEqual(lv["losses"]["resistive_loss_block_integral_w"], 0.5 * r_ac, places=15)

        ref = ac_reference_factors(spec, entry["frequency_hz"])
        od = lv["one_d"]
        self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["f_r_symmetric_slab_layer_solver"], ref["f_r_symmetric_slab_layer_solver"], places=12)
        self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (1.5 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], (1.5 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
        self.assertFalse(od["between_1d_brackets"])
        mid = probe.build_run_record(entry, _synthetic_rec(entry, spec, 3.0 * r_dc, x_ohm=x), spec)
        self.assertTrue(mid["one_d"]["between_1d_brackets"])

        chk = lv["checks"]
        self.assertTrue(chk["passed"])
        for flag in (
            "finite_positive",
            "loss_nonnegative",
            "r_ac_ge_r_dc",
            "kcl_current_ok",
            "kcl_block_current_ok",
            "power_identity_ok",
            "complex_vi_consistency_ok",
        ):
            self.assertTrue(chk[flag], flag)
        self.assertLess(chk["kcl_block_current_residual_rel"], 1e-10)
        self.assertLess(chk["complex_vi_consistency_rel"], 1e-12)
        self.assertAlmostEqual(chk["complex_vi_consistency_rel"], 0.0, places=12)
        self.assertEqual(lv["raw_files"], [])
        self.assertIsNone(lv["error"])

        # non-real current phasor: R_ac still equals Re(V/I), but KCL vs real 1 A peak must fail
        current_c = complex(0.6, 0.8)
        lv_c = probe.build_run_record(
            entry, _synthetic_rec(entry, spec, r_ac, x_ohm=x, current=current_c, block_current=current_c), spec
        )
        self.assertAlmostEqual(lv_c["circuit"]["current"]["re"], 0.6, places=15)
        self.assertAlmostEqual(lv_c["circuit"]["current"]["im"], 0.8, places=15)
        self.assertAlmostEqual(lv_c["r_ac_ohm"], r_ac, places=12)
        self.assertAlmostEqual(lv_c["x_ohm"], x, places=12)
        v_c = complex(lv_c["circuit"]["voltage"]["re"], lv_c["circuit"]["voltage"]["im"])
        i_c = complex(lv_c["circuit"]["current"]["re"], lv_c["circuit"]["current"]["im"])
        self.assertAlmostEqual((v_c / i_c).real, r_ac, places=12)
        self.assertAlmostEqual(lv_c["losses"]["expected_power_from_circuit_w"], 0.5 * r_ac, places=15)
        self.assertFalse(lv_c["checks"]["kcl_current_ok"])
        self.assertFalse(lv_c["checks"]["passed"])
        self.assertAlmostEqual(lv_c["checks"]["complex_vi_consistency_rel"], 0.0, places=12)

    def test_build_run_record_failure_modes_and_validation(self):
        cfg = probe.ProbeConfig()
        entry = next(p for p in probe.plan_runs(cfg) if p["run_id"] == "a_3p6x0p07_f1000khz_mc0p006mm")
        spec = probe.spec_for_run(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        r_ac = 1.5 * r_dc
        base = _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, current=0.6 + 0.8j)
        # complex V-I mismatch: V/I gives r_ac+j*3.2, recorded Z differs
        bad_vi = probe.build_run_record(
            entry,
            _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, current=0.6 + 0.8j, z_recorded=complex(r_ac, 3.0)),
            spec,
        )
        self.assertGreater(bad_vi["checks"]["complex_vi_consistency_rel"], 1e-3)
        self.assertFalse(bad_vi["checks"]["complex_vi_consistency_ok"])
        self.assertFalse(bad_vi["checks"]["passed"])
        # block current mismatch
        bad_kcl = probe.build_run_record(
            entry, _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, block_current=1.2 + 0j), spec
        )
        self.assertFalse(bad_kcl["checks"]["kcl_block_current_ok"])
        self.assertFalse(bad_kcl["checks"]["passed"])
        # power identity mismatch
        p_ok = 0.5 * r_ac
        bad_p = probe.build_run_record(entry, _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, p_block=1.5 * p_ok), spec)
        self.assertFalse(bad_p["checks"]["power_identity_ok"])
        self.assertFalse(bad_p["checks"]["passed"])
        # negative loss
        bad_neg = probe.build_run_record(entry, _synthetic_rec(entry, spec, r_ac, x_ohm=3.2, p_block=-p_ok), spec)
        self.assertFalse(bad_neg["checks"]["loss_nonnegative"])
        self.assertFalse(bad_neg["checks"]["passed"])
        # R_ac below R_dc
        low = probe.build_run_record(entry, _synthetic_rec(entry, spec, 0.5 * r_dc, x_ohm=3.2), spec)
        self.assertFalse(low["checks"]["r_ac_ge_r_dc"])
        self.assertFalse(low["checks"]["passed"])
        # mesh and frequency mismatch are rejected, never silently relabelled
        with self.assertRaises(ValueError):
            probe.build_run_record(entry, _synthetic_rec(entry, spec, r_ac, mesh_mm=0.010), spec)
        with self.assertRaises(ValueError):
            probe.build_run_record(entry, _synthetic_rec(entry, spec, r_ac, frequency_hz=400e3), spec)
        # zero current rejected
        zero_i = copy.deepcopy(base)
        zero_i["circuit"]["current"] = {"re": 0.0, "im": 0.0}
        with self.assertRaises(ValueError):
            probe.build_run_record(entry, zero_i, spec)
        # failed record keeps nulls and error details
        failed = probe.failed_run_record(entry, "analyze", "simulated crash")
        self.assertFalse(failed["solved"])
        for key in ("mesh", "circuit", "impedance", "losses", "r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc", "one_d", "checks", "timings_s"):
            self.assertIsNone(failed[key], key)
        self.assertEqual(failed["raw_files"], [])
        self.assertEqual(failed["error"], {"stage": "analyze", "message": "simulated crash"})

    def test_mesh_noise_and_availability(self):
        cfg = probe.ProbeConfig()
        plan = probe.plan_runs(cfg)
        cases = _all_fake_cases(plan)
        noise = probe.evaluate_mesh_noise(cases, cfg)
        self.assertEqual(len(noise), 3)
        self.assertTrue(all(m["available"] for m in noise))
        self.assertTrue(all(m["meets_tolerance"] for m in noise))
        by_sec = {m["section_id"]: m for m in noise}
        for m in noise:
            fine = next(c for c in cases if c["run_id"] == m["fine_run_id"])
            coarse = next(c for c in cases if c["run_id"] == m["coarse_run_id"])
            self.assertAlmostEqual(
                m["relative_difference"], abs(fine["r_ac_ohm"] - coarse["r_ac_ohm"]) / fine["r_ac_ohm"], places=15
            )
            self.assertLess(m["relative_difference"], 0.01)
            self.assertEqual((m["fine_nodes"], m["fine_elements"]), (fine["mesh"]["nodes"], fine["mesh"]["elements"]))
            self.assertEqual((m["coarse_nodes"], m["coarse_elements"]), (coarse["mesh"]["nodes"], coarse["mesh"]["elements"]))
        self.assertAlmostEqual(by_sec["a_3p6x0p07"]["fine_mesh_over_skin_depth"], 0.006 / 66.08e-3, places=3)
        self.assertAlmostEqual(by_sec["b_10x0p5"]["fine_mesh_over_skin_depth"], 0.008 / 66.08e-3, places=2)
        # noisy coarse mesh fails tolerance
        noisy = copy.deepcopy(cases)
        for c in noisy:
            if c["run_id"] == "b_10x0p5_f1000khz_mc0p010mm":
                c["r_ac_ohm"] *= 1.05
        noise_bad = {m["section_id"]: m for m in probe.evaluate_mesh_noise(noisy, cfg)}
        self.assertFalse(noise_bad["b_10x0p5"]["meets_tolerance"])
        self.assertGreater(noise_bad["b_10x0p5"]["relative_difference"], 0.01)
        self.assertTrue(noise_bad["a_3p6x0p07"]["meets_tolerance"])
        # missing coarse record -> unavailable
        missing = [c for c in cases if c["run_id"] != "c_li2p56x0p08_f1000khz_mc0p010mm"]
        noise_missing = {m["section_id"]: m for m in probe.evaluate_mesh_noise(missing, cfg)}
        self.assertFalse(noise_missing["c_li2p56x0p08"]["available"])
        self.assertFalse(noise_missing["c_li2p56x0p08"]["meets_tolerance"])
        with self.assertRaises(ValueError):
            probe.mesh_noise_for_pair({"r_ac_ohm": 0.0, "section_id": "x", "frequency_khz": 1000.0, "run_id": "f", "mesh_copper_mm": 0.006, "mesh_over_skin_depth": 0.1, "mesh": {"nodes": 1, "elements": 2}}, {"r_ac_ohm": 0.1, "section_id": "x", "frequency_khz": 1000.0, "run_id": "c", "mesh_copper_mm": 0.01, "mesh_over_skin_depth": 0.2, "mesh": {"nodes": 1, "elements": 2}})

    def test_frequency_monotonic(self):
        cfg = probe.ProbeConfig()
        cases = _all_fake_cases(probe.plan_runs(cfg))
        fm = probe.evaluate_frequency_monotonic(cases, cfg)
        self.assertEqual(fm["pairs_checked"], 6)
        self.assertEqual(fm["pairs_ordered"], 6)
        self.assertTrue(fm["all_ok"])
        self.assertEqual(fm["failing"], [])
        bad = copy.deepcopy(cases)
        for c in bad:
            if c["run_id"] == "a_3p6x0p07_f1000khz_mc0p006mm":
                c["r_ac_over_r_dc"] = 1.05  # lower than 400 kHz
        fm_bad = probe.evaluate_frequency_monotonic(bad, cfg)
        self.assertFalse(fm_bad["all_ok"])
        self.assertEqual(fm_bad["pairs_ordered"], 5)
        self.assertEqual(len(fm_bad["failing"]), 1)
        self.assertEqual(fm_bad["failing"][0]["section_id"], "a_3p6x0p07")
        self.assertFalse(probe.evaluate_frequency_monotonic([], cfg)["all_ok"])

    def test_summarize_probe_and_status(self):
        cfg = probe.ProbeConfig()
        plan = probe.plan_runs(cfg)
        cases = _all_fake_cases(plan)
        noise = probe.evaluate_mesh_noise(cases, cfg)
        fm = probe.evaluate_frequency_monotonic(cases, cfg)
        raw = {"temp_root": "T", "file_count": 24, "total_bytes": 123, "all_deleted": True}
        lims = ["lim1", "lim2"]
        s = probe.summarize_probe(
            cases, plan, config=cfg, mesh_noise=noise, frequency_monotonic=fm, skipped_runs=[], raw_cleanup=raw, limitations=lims
        )
        self.assertEqual(s["runs_planned"], 12)
        self.assertEqual(s["runs_recorded"], 12)
        self.assertEqual(s["runs_solved"], 12)
        self.assertEqual(s["runs_passed_checks"], 12)
        self.assertEqual(len(s["required_run_ids"]), 6)
        self.assertEqual(s["required_runs_present"], 6)
        self.assertEqual(s["required_runs_passed"], 6)
        self.assertEqual(s["missing_required_run_ids"], [])
        self.assertEqual(s["skipped_run_ids"], [])
        cchk = s["checks"]
        self.assertTrue(cchk["all_solved_cases_passed"])
        self.assertEqual(cchk["max_kcl_current_residual_rel"], 1e-12)
        self.assertEqual(cchk["max_kcl_block_current_residual_rel"], 1e-12)
        self.assertEqual(cchk["max_power_identity_rel"], 1e-10)
        self.assertEqual(cchk["max_complex_vi_consistency_rel"], 0.0)
        self.assertEqual(cchk["limits"], {"kcl_current_rel": 1e-5, "kcl_block_current_rel": 1e-5, "power_identity_rel": 1e-5, "complex_vi_consistency_rel": 1e-9})
        self.assertEqual(s["mesh_noise_summary"]["required_sections"], ["a_3p6x0p07", "b_10x0p5"])
        self.assertTrue(s["mesh_noise_summary"]["required_pairs_available"])
        self.assertTrue(s["mesh_noise_summary"]["mesh_noise_gating_ok"])
        self.assertEqual(s["mesh_noise_summary"]["tolerance_rel"], 0.01)
        self.assertEqual(s["frequency_monotonic"], fm)
        self.assertEqual(s["raw_cleanup"], raw)
        self.assertEqual(s["limitations"], lims)
        self.assertEqual(s["mesh"]["nodes_min"], 200)
        self.assertEqual(s["mesh"]["elements_max"], 1200)

        extra_ok = {"mesh_noise_gating_ok": True, "frequency_monotonic_all": True}
        self.assertEqual(probe.classify_probe_status(cases, plan, extra_checks=extra_ok), probe.STATUS_VERIFIED)
        self.assertEqual(probe.classify_probe_status([], plan, extra_checks=extra_ok), probe.STATUS_UNVERIFIED)
        # failed check on one case -> FAILED
        bad = copy.deepcopy(cases)
        bad[0]["checks"]["passed"] = False
        self.assertEqual(probe.classify_probe_status(bad, plan, extra_checks=extra_ok), probe.STATUS_FAILED)
        # unsolved case record -> FAILED
        unsolved = copy.deepcopy(cases)
        unsolved[1] = probe.failed_run_record(plan[1], "analyze", "boom")
        self.assertEqual(probe.classify_probe_status(unsolved, plan, extra_checks=extra_ok), probe.STATUS_FAILED)
        # missing required with no failed record -> UNVERIFIED
        missing_required = [c for c in cases if c["run_id"] != "a_3p6x0p07_f1000khz_mc0p006mm"]
        self.assertEqual(probe.classify_probe_status(missing_required, plan, extra_checks=extra_ok), probe.STATUS_UNVERIFIED)
        # missing supporting only + extra ok -> VERIFIED
        required_only = [c for c in cases if c["required"]]
        self.assertEqual(probe.classify_probe_status(required_only, plan, extra_checks=extra_ok), probe.STATUS_VERIFIED)
        # extra check failure -> FAILED
        self.assertEqual(
            probe.classify_probe_status(cases, plan, extra_checks={"mesh_noise_gating_ok": False, "frequency_monotonic_all": True}),
            probe.STATUS_FAILED,
        )
        # session error with some cases present but all cases complete is still classifiable from records;
        # with no cases it is UNVERIFIED (covered above)
        self.assertEqual(
            probe.classify_probe_status(cases, plan, session_error="lock timeout", extra_checks=extra_ok),
            probe.STATUS_VERIFIED,
        )
        self.assertIn(probe.STATUS_VERIFIED, probe.ALLOWED_STATUSES)

        # noisy mesh flips mesh_noise_gating_ok in summary
        noisy_cases = copy.deepcopy(cases)
        for c in noisy_cases:
            if c["run_id"] == "b_10x0p5_f1000khz_mc0p010mm":
                c["r_ac_ohm"] *= 1.05
        s_noisy = probe.summarize_probe(
            noisy_cases, plan, config=cfg, mesh_noise=probe.evaluate_mesh_noise(noisy_cases, cfg),
            frequency_monotonic=fm, skipped_runs=[], raw_cleanup=raw, limitations=lims,
        )
        self.assertFalse(s_noisy["mesh_noise_summary"]["mesh_noise_gating_ok"])
        self.assertEqual(
            probe.classify_probe_status(
                noisy_cases, plan,
                extra_checks={"mesh_noise_gating_ok": s_noisy["mesh_noise_summary"]["mesh_noise_gating_ok"], "frequency_monotonic_all": True},
            ),
            probe.STATUS_FAILED,
        )
        # required coarse missing -> mesh noise gating false even if all cases pass checks
        no_coarse = [c for c in cases if c["run_id"] != "b_10x0p5_f1000khz_mc0p010mm"]
        s_missing = probe.summarize_probe(
            no_coarse, plan, config=cfg, mesh_noise=probe.evaluate_mesh_noise(no_coarse, cfg),
            frequency_monotonic=probe.evaluate_frequency_monotonic(no_coarse, cfg), skipped_runs=[],
        )
        self.assertFalse(s_missing["mesh_noise_summary"]["mesh_noise_gating_ok"])
        self.assertEqual(len(s_missing["missing_required_run_ids"]), 1)


class TestLi2026ReferenceAndHelpers(unittest.TestCase):
    def test_load_li2026_reference_and_relationship(self):
        ref = probe.load_li2026_reference()
        self.assertTrue(ref["available"])
        self.assertEqual(ref["case_id"], "li2026_planar_rac_3dfem_1mhz")
        self.assertEqual(ref["value_mohm"], 54.3)
        self.assertAlmostEqual(ref["value_si_ohm"], 0.0543, places=12)
        self.assertEqual(ref["status"], "CURATED_NOT_REPRODUCED")
        self.assertEqual(ref["source_kind"], "PAPER_SIMULATION")
        self.assertEqual(ref["doi"], "10.24295/cpsstpea.2026.00017")
        self.assertEqual(ref["conditions"]["winding_width_mm"], 2.56)
        self.assertEqual(ref["conditions"]["copper_thickness_mm"], 0.08)
        self.assertEqual(ref["conditions"]["simulation_2d_rac_mohm"], 52.3)
        self.assertEqual(ref["conditions"]["frequency_hz"], 1_000_000.0)
        self.assertTrue(ref["source_jsonl_sha256"])

        rel_empty = probe.build_li2026_relationship([], ref)
        self.assertIsNone(rel_empty["same_width_thickness_single_foil_reference"])
        self.assertEqual(rel_empty["benchmark"]["value_mohm"], 54.3)
        self.assertEqual(rel_empty["benchmark"]["value_si_ohm"], 0.0543)
        self.assertIn("cannot validate", rel_empty["relationship"].lower())
        self.assertIn("CURATED_NOT_REPRODUCED", rel_empty["relationship"])
        self.assertIn("2.56", rel_empty["section_a_note"])
        self.assertIn("0.08", rel_empty["section_a_note"])
        self.assertTrue(rel_empty["what_cannot_be_claimed"])
        # missing file & missing row
        with tempfile.TemporaryDirectory() as td:
            self.assertFalse(probe.load_li2026_reference(Path(td) / "none.jsonl")["available"])
            other = Path(td) / "other.jsonl"
            other.write_text('{"case_id": "not_li2026"}\n', encoding="utf-8")
            self.assertFalse(probe.load_li2026_reference(other)["available"])
        rel_noref = probe.build_li2026_relationship([], {"available": False})
        self.assertIsNone(rel_noref["benchmark"])

        cfg = probe.ProbeConfig()
        entries = probe.plan_runs(cfg)
        cases = _all_fake_cases(entries)
        rel = probe.build_li2026_relationship(cases, ref)
        same = rel["same_width_thickness_single_foil_reference"]
        self.assertEqual(same["run_id"], "c_li2p56x0p08_f1000khz_mc0p006mm")
        self.assertEqual((same["width_mm"], same["thickness_mm"]), (2.56, 0.08))
        self.assertEqual(same["frequency_khz"], 1000.0)
        self.assertIn("not a transformer winding resistance", same["interpretation"])
        self.assertEqual(rel["benchmark"]["value_mohm"], 54.3)

    def test_markdown_helpers(self):
        self.assertEqual(probe._md_cell("a|b\nc"), "a\\|b c")
        self.assertEqual(probe._fmt_opt(None), "-")
        self.assertEqual(probe._fmt_opt(float("nan")), "-")
        self.assertEqual(probe._fmt_opt(1.5e-9, ".2e"), "1.50e-09")
        self.assertEqual(probe._pct(0.00242), "+0.242%")
        self.assertEqual(probe._pct(-0.25, 2), "-25.00%")
        self.assertEqual(probe._pct_abs(-0.004065), "0.407%")
        self.assertEqual(probe._pct_abs(0.01), "1.000%")
        self.assertEqual(probe._complex_cell({"re": 1.0, "im": -2.0}), "1.000000e+00 - j2.000000e+00")
        self.assertEqual(probe._complex_cell({"re": 1.0, "im": 2.0}), "1.000000e+00 + j2.000000e+00")
        self.assertEqual(probe._pair({"re": 0.5, "im": -0.25}), {"re": 0.5, "im": -0.25})
        self.assertEqual(probe._pair(complex(0.5, -0.25)), {"re": 0.5, "im": -0.25})


# ---------------------------------------------------------------------------
# Read-only tests of the delivered artifact
# ---------------------------------------------------------------------------


class TestArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved real-FEMM 1 MHz artifact from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not OUT_JSON.exists():
            raise unittest.SkipTest(f"1 MHz probe artifact not generated yet: {OUT_JSON}")
        if not OUT_MD.exists():
            raise unittest.SkipTest(f"1 MHz probe markdown not generated yet: {OUT_MD}")
        cls.raw_bytes = OUT_JSON.read_bytes()
        cls.data = json.loads(cls.raw_bytes.decode("utf-8"))
        cls.md_text = OUT_MD.read_text(encoding="utf-8")
        cls.cfg = probe.ProbeConfig()
        cls.plan = probe.plan_runs(cls.cfg)
        cls.plan_by_id = {p["run_id"]: p for p in cls.plan}
        cls.cases = cls.data["cases"]
        cls.by_id = {c["run_id"]: c for c in cls.cases}

    def test_schema_size_and_status(self):
        d = self.data
        self.assertLess(len(self.raw_bytes), MAX_JSON_BYTES)
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["probe_id"], "femm_ac_1mhz_probe_v016")
        self.assertEqual(d["kind"], "single_foil_1mhz_extension_femm_2d_planar_ac_magnetics")
        self.assertIn(d["status"], probe.ALLOWED_STATUSES)
        self.assertEqual(d["status"], probe.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(d["metadata"]["plan"]["skipped_runs"], [])
        self.assertEqual(
            set(d),
            {
                "schema_version", "probe_id", "kind", "status", "status_meaning", "timestamps_utc",
                "metadata", "cases", "summary", "raw_cleanup", "errors", "status_rationale",
                "limitations", "artifacts_written", "timings_s",
            },
        )
        self.assertEqual(set(d["status_meaning"]), set(probe.ALLOWED_STATUSES))
        self.assertTrue(d["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(d["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(d["timestamps_utc"]["elapsed_s"], 0.0)
        self.assertGreater(d["timings_s"]["total_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["cases_phase_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["session_enter_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["total_s"], d["timings_s"]["cases_phase_s"])
        self.assertIn("VERIFIED_LIVE_AC_1MHZ", d["status_rationale"])
        self.assertIn("not Li 2026", d["status_rationale"])

    def test_metadata_settings_solver_and_plan(self):
        meta = self.data["metadata"]
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_1MHZ_PROBE")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        self.assertTrue(solver["femm_environment"]["available"])
        self.assertIn("FemmSession", solver["interface"])

        model = meta["model"]
        self.assertEqual(model["settings"], self.cfg.to_metadata())
        self.assertEqual(model["material"]["rho_ohm_m"], 1.724e-8)
        self.assertEqual(model["material"]["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertAlmostEqual(model["material"]["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertEqual(model["material"]["temperature_c"], 20.0)
        self.assertEqual(model["excitation"]["current_peak_a"], 1.0)
        self.assertEqual(model["excitation"]["turns"], 1)
        self.assertEqual(model["excitation"]["connection"], "series")
        self.assertEqual(model["geometry_mm"]["air_box_full_mm"], [30.0, 20.0])
        self.assertEqual(model["geometry_mm"]["depth_into_page_mm"], 1000.0)
        self.assertEqual(model["solver_settings"]["precision"], 1e-9)
        self.assertEqual(model["solver_settings"]["min_angle_deg"], 30.0)
        self.assertEqual(model["solver_settings"]["acsolver"], 0)
        self.assertIn("independent of depth", model["depth_invariance_note"])

        plan = meta["plan"]
        self.assertEqual(plan["planned_run_ids"], [p["run_id"] for p in self.plan])
        self.assertEqual(plan["required_run_ids"], [p["run_id"] for p in self.plan if p["required"]])
        self.assertEqual(len(plan["planned_runs"]), 12)
        self.assertEqual(len(plan["executed_run_ids"]), 12)
        self.assertEqual(plan["executed_run_ids"], [c["run_id"] for c in self.cases])
        self.assertEqual(len(plan["supporting_run_ids"]), 6)
        for pr in plan["planned_runs"]:
            entry = self.plan_by_id[pr["run_id"]]
            self.assertEqual(pr["section_id"], entry["section_id"])
            self.assertEqual(pr["width_mm"], entry["width_mm"])
            self.assertEqual(pr["thickness_mm"], entry["thickness_mm"])
            self.assertEqual(pr["frequency_khz"], entry["frequency_khz"])
            self.assertEqual(pr["mesh_copper_mm"], entry["mesh_copper_mm"])
            self.assertEqual(pr["required"], entry["required"])
            self.assertAlmostEqual(pr["skin_depth_m"], entry["skin_depth_m"], places=15)
            self.assertAlmostEqual(pr["penetration_ratio_delta"], entry["penetration_ratio_delta"], places=12)
            self.assertAlmostEqual(pr["mesh_over_skin_depth"], entry["mesh_over_skin_depth"], places=12)
            self.assertAlmostEqual(pr["elements_across_thickness"], entry["elements_across_thickness"], places=12)

    def test_cases_recompute_complex_vi_losses_and_one_d(self):
        self.assertEqual(len(self.cases), 12)
        self.assertEqual([c["run_id"] for c in self.cases], self.data["metadata"]["plan"]["executed_run_ids"])
        for c in self.cases:
            entry = self.plan_by_id[c["run_id"]]
            self.assertTrue(c["solved"], c["run_id"])
            self.assertIsNone(c["error"])
            self.assertEqual(c["section_id"], entry["section_id"])
            self.assertEqual(c["level"], entry["level"])
            self.assertEqual(c["required"], entry["required"])
            self.assertEqual(c["width_mm"], entry["width_mm"])
            self.assertEqual(c["thickness_mm"], entry["thickness_mm"])
            self.assertEqual(c["frequency_khz"], entry["frequency_khz"])
            self.assertEqual(c["frequency_hz"], entry["frequency_hz"])
            self.assertEqual(c["mesh_copper_mm"], entry["mesh_copper_mm"])
            self.assertGreater(c["mesh"]["nodes"], 0)
            self.assertGreater(c["mesh"]["elements"], 0)
            self.assertIsInstance(c["mesh"]["nodes"], int)
            self.assertIsInstance(c["mesh"]["elements"], int)

            # R_dc analytic
            r_dc = 1.724e-8 * 1.0 / ((c["width_mm"] * 1e-3) * (c["thickness_mm"] * 1e-3))
            self.assertAlmostEqual(c["r_dc_ohm"], r_dc, places=15)

            # complex V/I -> Z, R_ac, X
            i = complex(c["circuit"]["current"]["re"], c["circuit"]["current"]["im"])
            v = complex(c["circuit"]["voltage"]["re"], c["circuit"]["voltage"]["im"])
            flux = complex(c["circuit"]["flux_linkage"]["re"], c["circuit"]["flux_linkage"]["im"])
            self.assertGreater(abs(i), 0.0)
            z = v / i
            self.assertAlmostEqual(c["r_ac_ohm"], z.real, places=12)
            self.assertAlmostEqual(c["x_ohm"], z.imag, places=12)
            self.assertAlmostEqual(c["impedance"]["re_ohm"], z.real, places=12)
            self.assertAlmostEqual(c["impedance"]["im_ohm"], z.imag, places=12)
            self.assertAlmostEqual(c["impedance"]["magnitude_ohm"], abs(z), places=12)
            self.assertAlmostEqual(c["impedance"]["phase_deg"], math.degrees(math.atan2(z.imag, z.real)), places=10)
            self.assertAlmostEqual(c["r_ac_over_r_dc"], z.real / r_dc, places=12)
            self.assertGreater(c["r_ac_ohm"], 0.0)
            self.assertGreaterEqual(c["r_ac_ohm"], c["r_dc_ohm"])
            self.assertAlmostEqual(c["impedance"]["equivalent_inductance_from_X_h"], z.imag / (2 * math.pi * c["frequency_hz"]), places=14)
            self.assertAlmostEqual(c["impedance"]["equivalent_inductance_from_flux_h"], (flux / i).real, places=14)

            # loss and power identity from raw V, I and block integral
            p_block = c["losses"]["resistive_loss_block_integral_w"]
            p_expected = 0.5 * (v * i.conjugate()).real
            self.assertGreater(p_block, 0.0)
            self.assertGreaterEqual(p_expected, 0.0)
            self.assertAlmostEqual(p_block, p_expected, places=10)
            self.assertAlmostEqual(c["losses"]["expected_power_from_circuit_w"], p_expected, places=14)
            self.assertAlmostEqual(c["checks"]["expected_power_from_circuit_w"], p_expected, places=14)
            self.assertAlmostEqual(c["checks"]["block_resistive_loss_w"], p_block, places=14)

            # residuals recomputed independently from stored phasors / impedance
            kcl_cur = abs(i - 1.0) / 1.0
            bcur = complex(c["losses"]["block_total_current"]["re"], c["losses"]["block_total_current"]["im"])
            kcl_block = abs(bcur - i) / abs(i)
            power_rel = abs(p_block - p_expected) / abs(p_expected)
            z_rec = complex(c["impedance"]["re_ohm"], c["impedance"]["im_ohm"])
            vi_rel = abs(z - z_rec) / abs(z)
            chk = c["checks"]
            self.assertAlmostEqual(chk["kcl_current_residual_rel"], kcl_cur, places=14)
            self.assertAlmostEqual(chk["kcl_block_current_residual_rel"], kcl_block, places=12)
            self.assertAlmostEqual(chk["power_identity_rel"], power_rel, places=12)
            self.assertAlmostEqual(chk["complex_vi_consistency_rel"], vi_rel, places=12)
            self.assertLessEqual(chk["kcl_current_residual_rel"], 1e-5)
            self.assertLessEqual(chk["kcl_block_current_residual_rel"], 1e-5)
            self.assertLessEqual(chk["power_identity_rel"], 1e-5)
            self.assertLessEqual(chk["complex_vi_consistency_rel"], 1e-9)
            for flag in (
                "finite_positive", "loss_nonnegative", "r_ac_ge_r_dc", "kcl_current_ok",
                "kcl_block_current_ok", "power_identity_ok", "complex_vi_consistency_ok", "passed",
            ):
                self.assertTrue(chk[flag], (c["run_id"], flag))

            # 1-D references recomputed from the project functions
            spec = probe.spec_for_run(self.cfg, entry)
            ref = ac_reference_factors(spec, c["frequency_hz"])
            od = c["one_d"]
            self.assertAlmostEqual(c["skin_depth_m"], ref["skin_depth_m"], places=15)
            self.assertAlmostEqual(od["skin_depth_m"], ref["skin_depth_m"], places=15)
            self.assertAlmostEqual(od["penetration_ratio_delta"], ref["penetration_ratio_delta"], places=12)
            self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(od["f_r_symmetric_slab_layer_solver"], ref["f_r_symmetric_slab_layer_solver"], places=12)
            self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
            self.assertAlmostEqual(od["f_r_femm_2d"], z.real / r_dc, places=12)
            self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (z.real / r_dc - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], (z.real / r_dc - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
            self.assertEqual(
                od["between_1d_brackets"],
                bool(min(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]) < z.real / r_dc < max(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])),
            )
            for key in ("setup", "solve", "total"):
                self.assertGreater(c["timings_s"][key], 0.0)

        # expected coverage: every section has 100/400/1000 kHz fine + 1000 kHz coarse
        for sec in ("a_3p6x0p07", "b_10x0p5", "c_li2p56x0p08"):
            sec_cases = [c for c in self.cases if c["section_id"] == sec]
            fine_freqs = sorted(c["frequency_khz"] for c in sec_cases if c["level"] == "fine")
            self.assertEqual(fine_freqs, [100.0, 400.0, 1000.0])
            coarse = [c for c in sec_cases if c["level"] == "coarse"]
            self.assertEqual(len(coarse), 1)
            self.assertEqual(coarse[0]["frequency_khz"], 1000.0)

    def test_mesh_noise_recomputed(self):
        computed = probe.evaluate_mesh_noise(self.cases, self.cfg)
        self.assertEqual(self.data["summary"]["mesh_noise"], computed)
        self.assertEqual(len(computed), 3)
        for m in computed:
            self.assertTrue(m["available"], m["section_id"])
            self.assertTrue(m["meets_tolerance"], m["section_id"])
            self.assertEqual(m["frequency_khz"], 1000.0)
            self.assertEqual(m["tolerance"], 0.01)
            self.assertLessEqual(m["relative_difference"], 0.01)
            fine = self.by_id[m["fine_run_id"]]
            coarse = self.by_id[m["coarse_run_id"]]
            rel = abs(fine["r_ac_ohm"] - coarse["r_ac_ohm"]) / fine["r_ac_ohm"]
            self.assertAlmostEqual(m["relative_difference"], rel, places=15)
            self.assertEqual(m["fine_nodes"], fine["mesh"]["nodes"])
            self.assertEqual(m["fine_elements"], fine["mesh"]["elements"])
            self.assertEqual(m["coarse_nodes"], coarse["mesh"]["nodes"])
            self.assertEqual(m["coarse_elements"], coarse["mesh"]["elements"])
            self.assertGreater(m["fine_nodes"], m["coarse_nodes"])
            self.assertGreater(m["fine_elements"], m["coarse_elements"])
        ms = self.data["summary"]["mesh_noise_summary"]
        self.assertEqual(ms["required_sections"], ["a_3p6x0p07", "b_10x0p5"])
        self.assertTrue(ms["required_pairs_available"])
        self.assertTrue(ms["all_available_within_tolerance"])
        self.assertTrue(ms["mesh_noise_gating_ok"])
        self.assertEqual(ms["available_pairs"], 3)
        self.assertAlmostEqual(ms["max_relative_difference"], max(m["relative_difference"] for m in computed), places=15)
        self.assertLess(ms["max_relative_difference"], 0.01)

    def test_summary_monotonic_and_status_recomputed(self):
        cases = self.cases
        plan = self.plan
        noise = probe.evaluate_mesh_noise(cases, self.cfg)
        fm = probe.evaluate_frequency_monotonic(cases, self.cfg)
        raw_summary = {k: v for k, v in self.data["raw_cleanup"].items() if k != "files"}
        summary = probe.summarize_probe(
            cases, plan, config=self.cfg, mesh_noise=noise, frequency_monotonic=fm, skipped_runs=[],
            raw_cleanup=raw_summary, limitations=self.data["limitations"],
        )
        self.assertEqual(self.data["summary"], summary)
        self.assertEqual(summary["runs_planned"], 12)
        self.assertEqual(summary["runs_solved"], 12)
        self.assertEqual(summary["runs_passed_checks"], 12)
        self.assertEqual(summary["required_runs_present"], 6)
        self.assertEqual(summary["required_runs_passed"], 6)
        self.assertEqual(summary["missing_required_run_ids"], [])
        chk = summary["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertEqual(chk["max_kcl_current_residual_rel"], 0.0)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        self.assertEqual(chk["max_complex_vi_consistency_rel"], 0.0)
        self.assertEqual(fm["pairs_checked"], 6)
        self.assertEqual(fm["pairs_ordered"], 6)
        self.assertTrue(fm["all_ok"])
        extra = {
            "mesh_noise_gating_ok": summary["mesh_noise_summary"]["mesh_noise_gating_ok"],
            "frequency_monotonic_all": fm["all_ok"],
        }
        self.assertEqual(probe.classify_probe_status(cases, plan, extra_checks=extra), probe.STATUS_VERIFIED)
        # coarse 1 MHz R_ac is slightly higher than fine in the delivered real data; verify observed direction
        for sec in ("a_3p6x0p07", "b_10x0p5", "c_li2p56x0p08"):
            m = next(m for m in noise if m["section_id"] == sec)
            self.assertGreater(m["r_ac_coarse_ohm"], m["r_ac_fine_ohm"])

    def test_li2026_scope_relationship(self):
        meta = self.data["metadata"]
        ref = meta["li2026_reference"]
        self.assertTrue(ref["available"])
        self.assertEqual(ref["case_id"], "li2026_planar_rac_3dfem_1mhz")
        self.assertEqual(ref["value_mohm"], 54.3)
        self.assertEqual(ref["status"], "CURATED_NOT_REPRODUCED")
        rel = meta["li2026_relationship"]
        self.assertEqual(rel["benchmark"]["case_id"], "li2026_planar_rac_3dfem_1mhz")
        self.assertEqual(rel["benchmark"]["value_mohm"], 54.3)
        self.assertEqual(rel["benchmark"]["value_si_ohm"], 0.0543)
        self.assertEqual(rel["benchmark"]["simulation_2d_rac_mohm"], 52.3)
        self.assertEqual(rel["benchmark"]["winding_width_mm"], 2.56)
        self.assertEqual(rel["benchmark"]["copper_thickness_mm"], 0.08)
        self.assertEqual(rel["benchmark"]["status"], "CURATED_NOT_REPRODUCED")
        self.assertEqual(rel["benchmark"]["source_kind"], "PAPER_SIMULATION")
        same = rel["same_width_thickness_single_foil_reference"]
        self.assertEqual(same["section_id"], "c_li2p56x0p08")
        self.assertEqual(same["run_id"], "c_li2p56x0p08_f1000khz_mc0p006mm")
        self.assertEqual((same["width_mm"], same["thickness_mm"]), (2.56, 0.08))
        c_case = self.by_id[same["run_id"]]
        self.assertAlmostEqual(same["r_ac_ohm"], c_case["r_ac_ohm"], places=15)
        self.assertAlmostEqual(same["r_dc_ohm"], c_case["r_dc_ohm"], places=15)
        self.assertAlmostEqual(same["r_ac_over_r_dc"], c_case["r_ac_over_r_dc"], places=12)
        self.assertIn("cannot validate", rel["relationship"].lower())
        self.assertIn("54.3", rel["relationship"])
        self.assertIn("CURATED_NOT_REPRODUCED", rel["relationship"])
        self.assertTrue(rel["what_cannot_be_claimed"])
        joined = " ".join(rel["what_cannot_be_claimed"]).lower()
        self.assertIn("cannot reproduce or validate li 2026", joined)
        self.assertIn("curated_not_reproduced", joined)
        # relationship must equal recomputation from artifact cases/reference
        self.assertEqual(probe.build_li2026_relationship(self.cases, ref), rel)

    def test_raw_cleanup_manifest_and_no_residue(self):
        raw = self.data["raw_cleanup"]
        self.assertEqual(raw["temp_root"], r"D:\Temp\19863\opencode\femm_ac_1mhz_tmp")
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        files = raw["files"]
        self.assertEqual(raw["file_count"], len(files))
        self.assertEqual(raw["file_count"], 24)  # 12 solved runs x (.fem + .ans)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertFalse(Path(raw["temp_root"]).exists())
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertEqual(raw["total_bytes"], sum(int(f["bytes"]) for f in files))
        self.assertGreater(raw["total_bytes"], 0)
        names = {f["name"] for f in files}
        expected_names = set()
        for c in self.cases:
            expected_names.add(f"{c['run_id']}.fem")
            expected_names.add(f"{c['run_id']}.ans")
        self.assertEqual(names, expected_names)
        manifest_by_name = {f["name"]: f for f in files}
        for f in files:
            self.assertGreater(f["bytes"], 0)
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX)
            self.assertTrue(f["deleted"])
            self.assertTrue(f["name"].endswith((".fem", ".ans")))
        for c in self.cases:
            self.assertEqual(len(c["raw_files"]), 2)
            self.assertEqual({r["name"] for r in c["raw_files"]}, {f"{c['run_id']}.fem", f"{c['run_id']}.ans"})
            for r in c["raw_files"]:
                self.assertEqual(r, manifest_by_name[r["name"]])
                self.assertTrue(r["deleted"])
        run_dir_norm = raw["run_dir"].replace("\\", "/")
        temp_root_norm = raw["temp_root"].replace("\\", "/").rstrip("/")
        self.assertEqual(run_dir_norm.rsplit("/", 1)[0], temp_root_norm)
        self.assertTrue(run_dir_norm.rsplit("/", 1)[-1].startswith("run_"))

    def test_reference_artifacts_unchanged(self):
        refs = self.data["metadata"]["reference_artifacts"]
        self.assertEqual(set(refs), {"v013_probe_json", "v014_scan_json", "li2026_curated_jsonl"})
        actual = {"v013_probe_json": V013_JSON, "v014_scan_json": V014_JSON, "li2026_curated_jsonl": LI2026_JSONL}
        for key, path in actual.items():
            r = refs[key]
            self.assertTrue(r["read_only"])
            self.assertTrue(r["unchanged"])
            self.assertEqual(r["sha256_before"], r["sha256_after"])
            self.assertTrue(path.exists(), path)
            self.assertEqual(r["sha256_after"], _sha256_file(path))
        self.assertEqual(refs["v014_scan_json"]["sha256_after"], "ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703")
        self.assertEqual(refs["v013_probe_json"]["sha256_after"], "17efe17738faa02c324b26a353447baf2c9e4740f8f8828d26f0d10383aa1f34")

    def test_markdown_generated_and_consistent(self):
        expected = probe.render_markdown(self.data, json_path=OUT_JSON.name)
        self.assertEqual(self.md_text, expected)
        md = self.md_text
        self.assertIn("VERIFIED_LIVE_AC_1MHZ", md)
        self.assertIn("foil_1mhz_v016.json", md)
        self.assertIn("a_3p6x0p07", md)
        self.assertIn("b_10x0p5", md)
        self.assertIn("c_li2p56x0p08", md)
        self.assertIn("1 MHz 两档铜网格噪声", md)
        self.assertIn("与 Li 2026 基准的口径关系", md)
        self.assertIn("不能声称", md)
        self.assertIn("54.3", md)
        self.assertIn("CURATED_NOT_REPRODUCED", md)
        self.assertIn("30 mm × 20 mm", md)
        self.assertIn("与深度无关", md)
        self.assertIn(str(self.data["raw_cleanup"]["total_bytes"]), md)
        self.assertIn("全部删除：`True`", md)
        self.assertIn("临时根目录仍存在：`False`", md)
        self.assertNotIn("Foam/copper", md)
        blocks = _table_blocks(md)
        self.assertGreaterEqual(len(blocks), 7)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


# ---------------------------------------------------------------------------
# Opt-in live real-FEMM test (default skipped; never writes artifacts/)
# ---------------------------------------------------------------------------


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_1MHZ_PROBE") == "1",
    "set PMDOS_RUN_FEMM_AC_1MHZ_PROBE=1 to run the real FEMM 1 MHz probe live",
)
class TestLiveFemm1MHzProbe(unittest.TestCase):
    def test_live_probe_opt_in(self):
        base = Path(r"D:\Temp\19863\opencode")
        base.mkdir(parents=True, exist_ok=True)
        tmp_root = Path(tempfile.mkdtemp(prefix="femm_ac_1mhz_test_", dir=str(base)))
        try:
            result = probe.run_probe(write_artifacts=False, temp_root=tmp_root)
            self.assertEqual(result["status"], probe.STATUS_VERIFIED, result["status_rationale"])
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["summary"]["runs_planned"], 12)
            self.assertEqual(result["summary"]["runs_solved"], 12)
            self.assertEqual(result["summary"]["required_runs_passed"], 6)
            self.assertTrue(result["summary"]["checks"]["all_solved_cases_passed"])
            self.assertTrue(result["summary"]["mesh_noise_summary"]["mesh_noise_gating_ok"])
            self.assertTrue(result["summary"]["frequency_monotonic"]["all_ok"])
            self.assertTrue(result["raw_cleanup"]["all_deleted"])
            self.assertTrue(result["raw_cleanup"]["temp_root_removed"])
            self.assertFalse(tmp_root.exists())
            self.assertEqual(result["artifacts_written"], {"json": None, "md": None})
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
