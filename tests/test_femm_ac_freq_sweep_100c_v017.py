"""Offline-first tests for the compact real-FEMM 2-D AC single-foil 100 degC frequency sweep (V0.1.7).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_freq_sweep_100c_v017.py`` (config validation,
    reused copper_resistivity(100) + linear rho(T) formula, 16-case grid plan / case ids, per-case
    spec, 1-D/Dowell deviations, gating checks incl. non-negativity, case record assembly,
    frequency-trend aggregation, two-mesh noise summary, v016 100 degC reproduction comparison,
    v014 20 degC trend-shape comparison, study summary/classification, markdown helpers);
  * read-only re-derivation of the delivered ``freq_sweep_100c_v017.json`` / ``.md`` when present:
    16 cases (14 primary + 2 mesh-noise), complex V/I consistency, R_dc(100 degC) from the linear
    rho(T) formula, R_ac/R_dc and 1-D references recomputed with ``ac_reference_factors``,
    frequency trends, v016 100 degC 100/400 kHz + mesh-noise reproduction and read-only hashes,
    v014 read-only hashes and 100 -> 400 kHz trend-shape comparison, cleanup manifest (per-case
    size/SHA-256, deleted flags), and a full pure re-derivation of the stored summary from the
    stored cases.
Opt-in live run:
  * set ``PMDOS_RUN_FEMM_AC_FREQ_SWEEP_100C_V017=1`` to execute two real FEMM cases
    (5 x 0.1 mm at 100 degC, 100 and 400 kHz) in a temporary directory with
    ``write_artifacts=False`` (never touches artifacts/).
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

from planarmag.analytical.conductor import copper_resistivity  # noqa: E402
from planarmag.core.constants import (  # noqa: E402
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
)
from planarmag.solvers.femm.ac_probe import FemmAcFoilSpec, ac_reference_factors  # noqa: E402
from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_freq_sweep_100c_v017"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_freq_sweep_100c_v017.py")
assert _SPEC is not None and _SPEC.loader is not None
freqsweep = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = freqsweep
_SPEC.loader.exec_module(freqsweep)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
STUDY_JSON = ARTIFACT_DIR / "freq_sweep_100c_v017.json"
STUDY_MD = ARTIFACT_DIR / "freq_sweep_100c_v017.md"
V016_JSON = ARTIFACT_DIR / "temperature_sweep_v016.json"
V016_MD = ARTIFACT_DIR / "temperature_sweep_v016.md"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
V014_MD = ARTIFACT_DIR / "foil_scan_v014.md"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 300 * 1024
MAX_MD_BYTES = 64 * 1024

DEFAULT_FREQS = (25.0, 50.0, 100.0, 200.0, 400.0, 800.0, 1000.0)


# ---------------------------------------------------------------------------
# Shared synthetic builders (no FEMM, no file writes)
# ---------------------------------------------------------------------------


def _synthetic_rec(
    r_ac_ohm: float,
    x_ohm: float = 0.2,
    *,
    block_current: complex = 1.0 + 0j,
    i_res: float = 0.0,
    p_res: float = 0.0,
    block_loss: float | None = None,
    expected_p: float | None = None,
    nodes: int = 1234,
    elements: int = 2345,
    mesh_copper_mm: float = 0.02,
    freq_hz: float = 100e3,
) -> dict:
    """Minimal simulate_ac_foil_case() result consumed by build_case_record."""
    volts = complex(r_ac_ohm, x_ohm)
    if block_loss is None:
        block_loss = 0.5 * r_ac_ohm
    if expected_p is None:
        expected_p = 0.5 * r_ac_ohm
    return {
        "impedance": {"re_ohm": r_ac_ohm, "im_ohm": x_ohm},
        "circuit": {
            "current": {"re": 1.0, "im": 0.0},
            "voltage": {"re": volts.real, "im": volts.imag},
            "flux_linkage": {"re": x_ohm / (2.0 * math.pi * freq_hz), "im": 0.0},
        },
        "losses": {
            "total_current_block_integral": {"re": block_current.real, "im": block_current.imag},
            "resistive_loss_block_integral_w": block_loss,
            "expected_power_from_circuit_w": expected_p,
        },
        "checks": {"current_residual_rel": i_res, "power_identity_rel": p_res},
        "mesh": {"nodes": nodes, "elements": elements},
        "mesh_copper_mm": mesh_copper_mm,
        "mesh_air_mm": 0.5,
        "depth_mm": 1000.0,
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


def _synthetic_cases(cfg: "freqsweep.FreqSweepStudyConfig") -> list[dict]:
    """Consistent synthetic study cases: R_ac/R_dc rises with frequency, mesh noise slightly lower."""
    cases = []
    for entry in freqsweep.plan_cases(cfg):
        spec = freqsweep.spec_for_case(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        f_khz = float(entry["frequency_khz"])
        is_thin = abs(float(entry["thickness_mm"]) - 0.1) < 1e-9
        factor = 1.25 + 0.55 * math.log10(f_khz / 25.0) + (0.15 if is_thin else 0.0)
        if entry["group"] == "mesh_noise":
            factor *= 0.999  # finer mesh slightly lower R_ac
        rec = _synthetic_rec(
            r_dc * factor,
            x_ohm=0.2 * factor,
            nodes=2000 if entry["group"] == "grid" else 3000,
            elements=4000 if entry["group"] == "grid" else 6000,
            mesh_copper_mm=float(entry["mesh_copper_mm"]),
            freq_hz=float(entry["frequency_hz"]),
        )
        cases.append(freqsweep.build_case_record(entry, rec, spec))
    return cases


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _range_pairs(cases: list[dict], key_fn) -> dict:
    vals = [(float(key_fn(c)), c["case_id"]) for c in cases if key_fn(c) is not None]
    lo = min(vals, key=lambda t: (t[0], t[1]))
    hi = max(vals, key=lambda t: (t[0], t[1]))
    return {"min": lo[0], "max": hi[0], "min_case": lo[1], "max_case": hi[1]}


def _fake_v016(grid_cases: list[dict], mesh_cases: list[dict] | None = None, *, rho_100: float | None = None, mesh_mm: float = 0.02) -> dict:
    """Compact fake v016 artifact carrying the fields read by build_v016_consistency."""
    if rho_100 is None:
        rho_100 = freqsweep.rho_for_temperature(100.0)
    return {
        "status": "VERIFIED_LIVE_AC",
        "metadata": {
            "model": {
                "settings": {
                    "temperatures_c": [20.0, 60.0, 100.0],
                    "frequencies_khz": [100.0, 400.0],
                    "mesh_copper_mm": mesh_mm,
                    "mesh_air_mm": 0.5,
                    "depth_m": 1.0,
                    "current_peak_a": 1.0,
                    "box_half_x_mm": 15.0,
                    "box_half_y_mm": 10.0,
                },
                "material_temperature_model": {
                    "table": [
                        {"temperature_c": 20.0, "rho_ohm_m": COPPER_RHO_20_OHM_M},
                        {"temperature_c": 100.0, "rho_ohm_m": rho_100},
                    ]
                },
            }
        },
        "cases": list(grid_cases) + list(mesh_cases or []),
    }


def _fake_v016_case(source: dict, *, group: str = "grid", r_ac: float | None = None, ratio: float | None = None) -> dict:
    cid = source["case_id"].replace("v017", "v016") if "case_id" in source else source["case_id"]
    return {
        "case_id": source["case_id"],
        "group": group,
        "solved": True,
        "temperature_c": source["temperature_c"],
        "width_mm": source["width_mm"],
        "thickness_mm": source["thickness_mm"],
        "frequency_khz": source["frequency_khz"],
        "r_ac_ohm": source["r_ac_ohm"] if r_ac is None else r_ac,
        "r_ac_over_r_dc": source["r_ac_over_r_dc"] if ratio is None else ratio,
        "r_dc_ohm": source["r_dc_ohm"],
        "mesh_copper_mm": source["mesh_copper_mm"],
        "mesh": dict(source["mesh"]),
        "_cid": cid,
    }


def _fake_v014_data(cases: list[dict], *, mesh_mm: float = 0.02) -> dict:
    return {
        "status": "VERIFIED_LIVE_AC",
        "metadata": {
            "model": {
                "settings": {
                    "temperature_c": 20.0,
                    "rho_ohm_m": COPPER_RHO_20_OHM_M,
                    "mesh_copper_mm": mesh_mm,
                    "mesh_air_mm": 0.5,
                    "depth_m": 1.0,
                    "current_peak_a": 1.0,
                }
            }
        },
        "cases": list(cases),
    }


def _fake_v014_case(width_mm: float, thickness_mm: float, freq_khz: float, r_dc: float, r_ac: float, ratio: float, f_sym: float, f_dow: float = 1.2) -> dict:
    return {
        "case_id": f"w{width_mm:g}mm_t{thickness_mm:g}mm_f{freq_khz:g}khz",
        "solved": True,
        "width_mm": width_mm,
        "thickness_mm": thickness_mm,
        "frequency_khz": freq_khz,
        "r_dc_ohm": r_dc,
        "r_ac_ohm": r_ac,
        "r_ac_over_r_dc": ratio,
        "one_d": {
            "f_r_symmetric_slab": f_sym,
            "f_r_dowell_m1": f_dow,
            "rel_diff_vs_symmetric_slab": (ratio - f_sym) / f_sym,
            "rel_diff_vs_dowell_m1": (ratio - f_dow) / f_dow,
            "between_1d_brackets": min(f_sym, f_dow) < ratio < max(f_sym, f_dow),
        },
    }


# ---------------------------------------------------------------------------
# Pure tests: config, rho(100), plan, spec
# ---------------------------------------------------------------------------


class TestConfigRhoPlanSpec(unittest.TestCase):
    def test_default_config(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        self.assertEqual(cfg.sections_mm, ((10.0, 0.5), (5.0, 0.1)))
        self.assertEqual(cfg.temperature_c, 100.0)
        self.assertEqual(freqsweep.FIXED_TEMPERATURE_C, 100.0)
        self.assertEqual(cfg.frequencies_khz, DEFAULT_FREQS)
        self.assertEqual(len(cfg.frequencies_khz), 7)
        self.assertIn(100.0, cfg.frequencies_khz)
        self.assertIn(400.0, cfg.frequencies_khz)
        self.assertEqual(cfg.mesh_copper_mm, 0.02)
        self.assertEqual(cfg.mesh_noise_copper_mm, 0.015)
        self.assertEqual(cfg.mesh_noise_frequency_khz, 400.0)
        self.assertTrue(cfg.run_mesh_noise)
        self.assertEqual(cfg.mesh_air_mm, 0.5)
        self.assertAlmostEqual(cfg.box_half_x_m, 15.0e-3)
        self.assertAlmostEqual(cfg.box_half_y_m, 10.0e-3)
        self.assertEqual(cfg.depth_m, 1.0)
        self.assertEqual(cfg.current_peak_a, 1.0)
        self.assertEqual(cfg.rho_20_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(cfg.alpha_20_per_k, COPPER_ALPHA_20_PER_K)
        self.assertEqual(cfg.time_budget_s, 240.0)
        meta = cfg.to_metadata()
        self.assertEqual(meta["box_width_mm"], 30.0)
        self.assertEqual(meta["box_height_mm"], 20.0)
        self.assertEqual(meta["alpha_20_per_k"], 0.00393)
        self.assertEqual(meta["temperature_c"], 100.0)
        self.assertEqual(meta["sections_mm"], [[10.0, 0.5], [5.0, 0.1]])
        self.assertEqual(meta["frequencies_khz"], list(DEFAULT_FREQS))
        with self.assertRaises(ValueError):
            freqsweep.FreqSweepStudyConfig(temperature_c=20.0)

    def test_rho_for_temperature_reuses_repo_copper_resistivity(self):
        self.assertEqual(COPPER_ALPHA_20_PER_K, 0.00393)
        self.assertEqual(COPPER_RHO_20_OHM_M, 1.724e-8)
        self.assertAlmostEqual(freqsweep.rho_for_temperature(20.0), 1.724e-8, places=20)
        self.assertAlmostEqual(freqsweep.rho_for_temperature(100.0), 2.2660256e-8, places=20)
        self.assertAlmostEqual(freqsweep.rho_for_temperature(100.0) / COPPER_RHO_20_OHM_M, 1.3144, places=12)
        self.assertEqual(freqsweep.FIXED_RHO_100C_OHM_M, 2.2660256e-8)
        for t in (0.0, 20.0, 60.0, 100.0, 150.0):
            self.assertEqual(freqsweep.rho_for_temperature(t), copper_resistivity(t))
            self.assertAlmostEqual(
                freqsweep.rho_for_temperature(t) / COPPER_RHO_20_OHM_M,
                1.0 + 0.00393 * (t - 20.0),
                places=12,
            )
        self.assertNotEqual(freqsweep.rho_for_temperature(100.0), COPPER_RHO_20_OHM_M)
        with self.assertRaises(ValueError):
            freqsweep.rho_for_temperature(-273.15)
        with self.assertRaises(ValueError):
            freqsweep.rho_for_temperature(float("nan"))
        with self.assertRaises(ValueError):
            freqsweep.rho_for_temperature(-260.0)  # linear model non-positive there

    def test_config_validation_rejects_bad_inputs(self):
        bad = [
            dict(sections_mm=()),
            dict(sections_mm=((10.0, 0.5), (10.0, 0.5))),
            dict(sections_mm=((10.0, -0.5),)),
            dict(temperature_c=20.0),
            dict(temperature_c=60.0),
            dict(temperature_c=float("nan")),
            dict(temperature_c=-273.15),
            dict(frequencies_khz=()),
            dict(frequencies_khz=(100.0, 100.0)),
            dict(frequencies_khz=(0.0,)),
            dict(frequencies_khz=(float("nan"),)),
            dict(mesh_copper_mm=0.2),  # coarser than the 0.1 mm foil
            dict(mesh_noise_copper_mm=0.2),
            dict(mesh_noise_copper_mm=0.02),  # identical to base mesh while run_mesh_noise=True
            dict(mesh_noise_frequency_khz=0.0),
            dict(box_half_x_m=5.05e-3),  # < 0.1 mm lateral clearance for w=10 mm
            dict(box_half_y_m=0.255e-3),  # < 0.1 mm vertical clearance for t=0.5 mm
            dict(time_budget_s=0.0),
            dict(depth_m=-1.0),
            dict(current_peak_a=0.0),
            dict(rho_20_ohm_m=-1.0),
            dict(alpha_20_per_k=float("inf")),
        ]
        for kwargs in bad:
            with self.assertRaises(ValueError, msg=str(kwargs)):
                freqsweep.FreqSweepStudyConfig(**kwargs)
        ok = freqsweep.FreqSweepStudyConfig(time_budget_s=None, run_mesh_noise=False)
        self.assertIsNone(ok.time_budget_s)
        # equal meshes are allowed when the mesh-noise stage is disabled
        ok2 = freqsweep.FreqSweepStudyConfig(mesh_noise_copper_mm=0.02, run_mesh_noise=False)
        self.assertFalse(ok2.run_mesh_noise)

    def test_case_and_section_ids(self):
        self.assertEqual(freqsweep.section_id_for(10.0, 0.5), "w10mm_t0p5mm")
        self.assertEqual(freqsweep.section_id_for(5.0, 0.1), "w5mm_t0p1mm")
        self.assertEqual(freqsweep.case_id_for(10.0, 0.5, 25.0), "w10mm_t0p5mm_f25khz_T100C")
        self.assertEqual(freqsweep.case_id_for(10.0, 0.5, 100.0), "w10mm_t0p5mm_f100khz_T100C")
        self.assertEqual(freqsweep.case_id_for(5.0, 0.1, 400.0, 100.0), "w5mm_t0p1mm_f400khz_T100C")
        self.assertEqual(freqsweep.case_id_for(5.0, 0.1, 1000.0), "w5mm_t0p1mm_f1000khz_T100C")
        self.assertEqual(
            freqsweep.case_id_for(10.0, 0.5, 400.0, 100.0, mesh_copper_mm=0.015, base_mesh_mm=0.02),
            "w10mm_t0p5mm_f400khz_T100C_mesh0p015mm",
        )
        # same mesh as base: no suffix
        self.assertEqual(
            freqsweep.case_id_for(10.0, 0.5, 400.0, 100.0, mesh_copper_mm=0.02, base_mesh_mm=0.02),
            "w10mm_t0p5mm_f400khz_T100C",
        )
        ids = {
            freqsweep.case_id_for(w, t, f, 100.0)
            for w, t in ((10.0, 0.5), (5.0, 0.1))
            for f in DEFAULT_FREQS
        }
        self.assertEqual(len(ids), 2 * 7)

    def test_plan_cases_order_and_completeness(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        plan = freqsweep.plan_cases(cfg)
        self.assertEqual(len(plan), 16)
        self.assertEqual(len({p["case_id"] for p in plan}), 16)
        primary = plan[:14]
        noise = plan[14:]
        self.assertTrue(all(p["primary"] and p["group"] == "grid" for p in primary))
        self.assertTrue(all((not p["primary"]) and p["group"] == "mesh_noise" for p in noise))
        combos = {(p["width_mm"], p["thickness_mm"], p["frequency_khz"], p["temperature_c"]) for p in primary}
        self.assertEqual(len(combos), 14)
        self.assertEqual(
            combos,
            {(w, t, f, 100.0) for w, t in ((10.0, 0.5), (5.0, 0.1)) for f in DEFAULT_FREQS},
        )
        # section -> ascending frequency order for the primary grid
        self.assertEqual([p["width_mm"] for p in primary[:7]], [10.0] * 7)
        self.assertEqual([p["width_mm"] for p in primary[7:]], [5.0] * 7)
        self.assertEqual([p["frequency_khz"] for p in primary[:7]], list(DEFAULT_FREQS))
        self.assertEqual([p["frequency_khz"] for p in primary[7:]], list(DEFAULT_FREQS))
        for p in primary:
            self.assertEqual(p["mesh_copper_mm"], 0.02)
            self.assertEqual(p["temperature_c"], 100.0)
            self.assertEqual(freqsweep._safe_tag(p["case_id"]), p["case_id"])
            self.assertAlmostEqual(p["width_m"], p["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["thickness_m"], p["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["frequency_hz"], p["frequency_khz"] * 1e3, places=9)
            self.assertEqual(p["rho_20_ohm_m"], COPPER_RHO_20_OHM_M)
            self.assertEqual(p["alpha_20_per_k"], COPPER_ALPHA_20_PER_K)
        for p in noise:
            self.assertEqual(p["mesh_copper_mm"], 0.015)
            self.assertEqual(p["temperature_c"], 100.0)
            self.assertEqual(p["frequency_khz"], 400.0)
            self.assertTrue(p["case_id"].endswith("_mesh0p015mm"))
            self.assertEqual(p["section_id"], freqsweep.section_id_for(p["width_mm"], p["thickness_mm"]))
        self.assertEqual([p["width_mm"] for p in noise], [10.0, 5.0])
        # disabling the mesh-noise stage leaves exactly the 14-case primary grid
        plan14 = freqsweep.plan_cases(freqsweep.FreqSweepStudyConfig(run_mesh_noise=False))
        self.assertEqual(len(plan14), 14)
        self.assertTrue(all(p["primary"] for p in plan14))
        # unsorted input frequencies are planned ascending
        unsorted = freqsweep.plan_cases(
            freqsweep.FreqSweepStudyConfig(
                sections_mm=((5.0, 0.1),), frequencies_khz=(400.0, 25.0, 100.0), run_mesh_noise=False
            )
        )
        self.assertEqual(
            [p["case_id"] for p in unsorted],
            ["w5mm_t0p1mm_f25khz_T100C", "w5mm_t0p1mm_f100khz_T100C", "w5mm_t0p1mm_f400khz_T100C"],
        )
        # custom subset with mesh noise whose frequency is absent from the grid still plans cleanly
        small = freqsweep.plan_cases(
            freqsweep.FreqSweepStudyConfig(
                sections_mm=((5.0, 0.1),), frequencies_khz=(100.0, 400.0), mesh_noise_frequency_khz=800.0, run_mesh_noise=True
            )
        )
        self.assertEqual(len(small), 3)
        self.assertEqual(small[-1]["frequency_khz"], 800.0)
        self.assertEqual(small[-1]["group"], "mesh_noise")

    def test_spec_for_case_uses_rho_100c(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        plan = freqsweep.plan_cases(cfg)
        rho_expected = freqsweep.rho_for_temperature(100.0)
        self.assertEqual(rho_expected, copper_resistivity(100.0))
        self.assertAlmostEqual(rho_expected, 2.2660256e-8, places=20)
        for entry in plan:
            spec = freqsweep.spec_for_case(cfg, entry)
            self.assertIsInstance(spec, FemmAcFoilSpec)
            self.assertAlmostEqual(spec.rho_ohm_m, rho_expected, places=20)
            self.assertAlmostEqual(spec.sigma_s_per_m, 1.0 / rho_expected, delta=1e-6 * spec.sigma_s_per_m)
            self.assertAlmostEqual(spec.sigma_ms_per_m, 1.0 / rho_expected / 1e6, places=10)
            self.assertAlmostEqual(spec.sigma_ms_per_m, 44.130128097405425, places=9)
            self.assertAlmostEqual(
                spec.r_dc_analytic_ohm,
                rho_expected * 1.0 / (spec.width_m * spec.thickness_m),
                delta=1e-18 + 1e-14 * spec.r_dc_analytic_ohm,
            )
            self.assertAlmostEqual(spec.depth_m, 1.0)
            self.assertAlmostEqual(spec.box_half_x_m, 15.0e-3)
            self.assertAlmostEqual(spec.box_half_y_m, 10.0e-3)
            self.assertAlmostEqual(spec.mesh_air_m, 0.5e-3)
            self.assertAlmostEqual(spec.mesh_copper_m, entry["mesh_copper_mm"] * 1e-3, places=15)
            self.assertEqual(spec.current_peak_a, 1.0)
            self.assertEqual(spec.mu_r, 1.0)
            self.assertEqual(spec.ac_frequencies_hz, (entry["frequency_hz"],))
            self.assertEqual(spec.circuit_name, "foil")
            if entry["width_mm"] == 10.0:
                self.assertAlmostEqual(spec.r_dc_analytic_ohm, 0.0045320512, places=15)
            else:
                self.assertAlmostEqual(spec.r_dc_analytic_ohm, 0.045320512, places=15)
        # rho(100) is 1.3144x the 20 degC value used by v014/v016 20 degC cases
        e100 = next(p for p in plan if p["case_id"] == "w10mm_t0p5mm_f100khz_T100C")
        s100 = freqsweep.spec_for_case(cfg, e100)
        self.assertAlmostEqual(s100.rho_ohm_m / COPPER_RHO_20_OHM_M, 1.3144, places=12)
        self.assertAlmostEqual(s100.r_dc_analytic_ohm / (COPPER_RHO_20_OHM_M / (0.01 * 0.0005)), 1.3144, places=12)

    def test_parse_helpers(self):
        self.assertEqual(freqsweep._parse_floats("25, 50,100", "f"), (25.0, 50.0, 100.0))
        with self.assertRaises(ValueError):
            freqsweep._parse_floats("", "f")
        with self.assertRaises(ValueError):
            freqsweep._parse_floats("25,abc", "f")
        self.assertEqual(freqsweep._parse_sections("10x0.5, 5x0.1", "s"), ((10.0, 0.5), (5.0, 0.1)))
        self.assertEqual(freqsweep._parse_sections("3.6×0.07", "s"), ((3.6, 0.07),))
        with self.assertRaises(ValueError):
            freqsweep._parse_sections("", "s")
        with self.assertRaises(ValueError):
            freqsweep._parse_sections("10", "s")
        with self.assertRaises(ValueError):
            freqsweep._parse_sections("10xabc", "s")


# ---------------------------------------------------------------------------
# Pure tests: checks, deviations, case record, trends, comparisons, summary
# ---------------------------------------------------------------------------


class TestPureChecksAndRecords(unittest.TestCase):
    def test_one_d_deviations(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        entry = next(p for p in freqsweep.plan_cases(cfg) if p["case_id"] == "w10mm_t0p5mm_f400khz_T100C")
        spec = freqsweep.spec_for_case(cfg, entry)
        ref = ac_reference_factors(spec, 400e3)
        # same 100 degC 1-D references as the v016 T100 / 400 kHz case
        self.assertAlmostEqual(ref["f_r_symmetric_slab"], 1.9992958414230675, places=9)
        self.assertAlmostEqual(ref["f_r_dowell_m1"], 4.174755138379324, places=9)
        self.assertAlmostEqual(ref["skin_depth_m"], 1.197905453165646e-4, places=15)
        dev = freqsweep.one_d_deviations(3.0, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
        self.assertAlmostEqual(dev["rel_diff_vs_symmetric_slab"], (3.0 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(dev["rel_diff_vs_dowell_m1"], (3.0 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
        self.assertTrue(dev["between_1d_brackets"])
        above = freqsweep.one_d_deviations(1.4592, 1.0047, 1.0723)
        self.assertFalse(above["between_1d_brackets"])
        self.assertGreater(above["rel_diff_vs_symmetric_slab"], 0.0)
        self.assertGreater(above["rel_diff_vs_dowell_m1"], 0.0)
        below = freqsweep.one_d_deviations(0.9, 1.0, 1.2)
        self.assertFalse(below["between_1d_brackets"])
        self.assertAlmostEqual(below["rel_diff_vs_symmetric_slab"], -0.1, places=12)
        self.assertAlmostEqual(below["rel_diff_vs_dowell_m1"], -0.25, places=12)
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                freqsweep.one_d_deviations(bad, 1.0, 1.1)
            with self.assertRaises(ValueError):
                freqsweep.one_d_deviations(1.0, bad, 1.1)
            with self.assertRaises(ValueError):
                freqsweep.one_d_deviations(1.0, 1.0, bad)

    def test_evaluate_case_checks_pass_and_each_failure(self):
        base = dict(
            r_ac_ohm=0.006,
            r_dc_ohm=0.0045320512,
            x_ohm=0.2,
            block_resistive_loss_w=0.003,
            expected_power_from_circuit_w=0.003,
            kcl_current_residual_rel=1e-12,
            kcl_block_current_residual_rel=1e-11,
            power_identity_rel=1e-10,
        )
        ok = freqsweep.evaluate_case_checks(**base)
        self.assertTrue(ok["passed"])
        for key in (
            "finite_positive",
            "r_ac_ge_r_dc",
            "loss_nonnegative",
            "kcl_current_ok",
            "kcl_block_current_ok",
            "power_identity_ok",
        ):
            self.assertTrue(ok[key], key)
        overrides = {
            "r_ac_ge_r_dc": {"r_ac_ohm": 0.004},
            "finite_positive": {"r_ac_ohm": float("nan")},
            "loss_nonnegative": {"block_resistive_loss_w": -1e-6},
            "kcl_current_ok": {"kcl_current_residual_rel": 1e-4},
            "kcl_block_current_ok": {"kcl_block_current_residual_rel": 1e-4},
            "power_identity_ok": {"power_identity_rel": 1e-4},
        }
        for flag, override in overrides.items():
            out = freqsweep.evaluate_case_checks(**dict(base, **override))
            self.assertFalse(out[flag], flag)
            self.assertFalse(out["passed"], flag)
        # negative reactance and negative expected power also break non-negativity
        self.assertFalse(freqsweep.evaluate_case_checks(**dict(base, x_ohm=-0.1))["loss_nonnegative"])
        self.assertFalse(
            freqsweep.evaluate_case_checks(**dict(base, expected_power_from_circuit_w=-0.001))["loss_nonnegative"]
        )
        self.assertFalse(freqsweep.evaluate_case_checks(**dict(base, r_dc_ohm=-1.0))["finite_positive"])
        self.assertFalse(freqsweep.evaluate_case_checks(**dict(base, x_ohm=float("inf")))["passed"])

    def test_build_case_record_from_synthetic_result(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        entry = next(p for p in freqsweep.plan_cases(cfg) if p["case_id"] == "w5mm_t0p1mm_f200khz_T100C")
        spec = freqsweep.spec_for_case(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        r_ac = 1.25 * r_dc
        rec = _synthetic_rec(r_ac, x_ohm=1.1 * r_dc, block_current=1.0 + 1e-12j, freq_hz=entry["frequency_hz"])
        case = freqsweep.build_case_record(entry, rec, spec)
        self.assertEqual(case["case_id"], entry["case_id"])
        self.assertEqual(case["group"], "grid")
        self.assertTrue(case["primary"])
        self.assertEqual(case["section_id"], "w5mm_t0p1mm")
        self.assertEqual(case["temperature_c"], 100.0)
        self.assertEqual(case["frequency_hz"], 200e3)
        self.assertEqual(case["frequency_khz"], 200.0)
        self.assertTrue(case["solved"])
        self.assertIsNone(case["error"])
        self.assertAlmostEqual(case["rho_ohm_m"], copper_resistivity(100.0), places=20)
        self.assertAlmostEqual(case["rho_factor_vs_20c"], 1.3144, places=12)
        self.assertAlmostEqual(case["sigma_ms_per_m"], 1.0 / copper_resistivity(100.0) / 1e6, places=10)
        self.assertAlmostEqual(case["r_dc_ohm"], r_dc, places=15)
        self.assertAlmostEqual(case["r_ac_ohm"], r_ac, places=15)
        self.assertAlmostEqual(case["x_ohm"], 1.1 * r_dc, places=15)
        self.assertAlmostEqual(case["r_ac_over_r_dc"], 1.25, places=12)
        self.assertAlmostEqual(case["impedance"]["re_ohm"], r_ac, places=15)
        self.assertAlmostEqual(case["impedance"]["im_ohm"], 1.1 * r_dc, places=15)
        self.assertAlmostEqual(case["impedance"]["magnitude_ohm"], math.hypot(r_ac, 1.1 * r_dc), places=15)
        self.assertAlmostEqual(case["impedance"]["equivalent_inductance_from_X_h"], 1.1 * r_dc / (2 * math.pi * 200e3), places=15)
        self.assertAlmostEqual(case["circuit"]["current"]["re"], 1.0, places=15)
        self.assertEqual(case["circuit"]["current"]["im"], 0.0)
        self.assertAlmostEqual(case["circuit"]["voltage"]["re"], r_ac, places=15)
        self.assertAlmostEqual(case["circuit"]["voltage"]["im"], 1.1 * r_dc, places=15)
        ref = ac_reference_factors(spec, entry["frequency_hz"])
        self.assertAlmostEqual(case["skin_depth_m"], ref["skin_depth_m"], delta=1e-15)
        self.assertAlmostEqual(case["penetration_ratio_delta"], ref["penetration_ratio_delta"], places=12)
        od = case["one_d"]
        self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(od["f_r_symmetric_slab_layer_solver"], ref["f_r_symmetric_slab_layer_solver"], places=10)
        self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (1.25 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], (1.25 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
        self.assertEqual(od["between_1d_brackets"], min(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]) < 1.25 < max(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]))
        self.assertAlmostEqual(od["r_ac_symmetric_slab_ohm"], r_dc * ref["f_r_symmetric_slab"], places=15)
        self.assertAlmostEqual(od["r_ac_dowell_m1_ohm"], r_dc * ref["f_r_dowell_m1"], places=15)
        chk = case["checks"]
        self.assertTrue(chk["passed"])
        self.assertTrue(chk["loss_nonnegative"])
        self.assertLess(chk["kcl_block_current_residual_rel"], 1e-9)
        self.assertEqual(chk["block_resistive_loss_w"], 0.5 * r_ac)
        self.assertEqual(chk["expected_power_from_circuit_w"], 0.5 * r_ac)
        self.assertEqual(case["mesh"], {"nodes": 1234, "elements": 2345})
        self.assertEqual(case["mesh_copper_mm"], 0.02)
        self.assertEqual(case["mesh_air_mm"], 0.5)
        self.assertEqual(case["depth_mm"], 1000.0)
        # block-integral current divergence fails the block-KCL check
        bad = freqsweep.build_case_record(
            entry, _synthetic_rec(r_ac, block_current=1.2 + 0j, freq_hz=entry["frequency_hz"]), spec
        )
        self.assertAlmostEqual(bad["checks"]["kcl_block_current_residual_rel"], 0.2, places=12)
        self.assertFalse(bad["checks"]["kcl_block_current_ok"])
        self.assertFalse(bad["checks"]["passed"])
        # negative block loss fails non-negativity
        neg = freqsweep.build_case_record(
            entry, _synthetic_rec(r_ac, block_loss=-0.001, freq_hz=entry["frequency_hz"]), spec
        )
        self.assertFalse(neg["checks"]["loss_nonnegative"])
        self.assertFalse(neg["checks"]["passed"])
        # failed case record keeps numeric result fields null and records the error
        failed = freqsweep.failed_case_record(entry, "analyze", "simulated crash")
        self.assertFalse(failed["solved"])
        self.assertEqual(failed["case_id"], entry["case_id"])
        for key in ("mesh", "circuit", "impedance", "r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc", "one_d", "checks", "timings_s"):
            self.assertIsNone(failed[key], key)
        self.assertEqual(failed["error"], {"stage": "analyze", "message": "simulated crash"})

    def test_frequency_trends_synthetic_and_failure_detection(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        cases = _synthetic_cases(cfg)
        trends = freqsweep.compute_frequency_trends(cases, cfg)
        # 2 sections x 6 adjacent frequency pairs
        self.assertEqual(trends["r_ac_monotonic_increase"]["pairs_checked"], 12)
        self.assertEqual(trends["r_ac_monotonic_increase"]["pairs_satisfied"], 12)
        self.assertTrue(trends["r_ac_monotonic_increase"]["all_ok"])
        self.assertTrue(trends["r_ac_monotonic_increase"]["gating"])
        self.assertEqual(trends["r_ac_over_r_dc_monotonic_increase"]["pairs_checked"], 12)
        self.assertEqual(trends["r_ac_over_r_dc_monotonic_increase"]["pairs_satisfied"], 12)
        self.assertTrue(trends["r_ac_over_r_dc_monotonic_increase"]["all_ok"])
        self.assertTrue(trends["r_ac_over_r_dc_monotonic_increase"]["gating"])
        for sid in ("w10mm_t0p5mm", "w5mm_t0p1mm"):
            e = trends["by_section"][sid]
            self.assertTrue(e["complete"])
            self.assertEqual(e["temperature_c"], 100.0)
            self.assertEqual(e["frequencies_solved_khz"], list(DEFAULT_FREQS))
            self.assertEqual(len(e["points"]), 7)
            self.assertEqual(len(e["adjacent_pairs"]), 6)
            self.assertEqual((e["lowest_frequency_khz"], e["highest_frequency_khz"]), (25.0, 1000.0))
            pts = e["points"]
            self.assertAlmostEqual(e["r_ac_ratio_high_over_low"], pts[-1]["r_ac_ohm"] / pts[0]["r_ac_ohm"], places=12)
            self.assertAlmostEqual(
                e["r_ac_over_r_dc_ratio_high_over_low"], pts[-1]["r_ac_over_r_dc"] / pts[0]["r_ac_over_r_dc"], places=12
            )
            self.assertAlmostEqual(e["r_ac_rel_change_low_to_high"], pts[-1]["r_ac_ohm"] / pts[0]["r_ac_ohm"] - 1.0, places=12)
            self.assertAlmostEqual(
                e["r_ac_over_r_dc_rel_change_low_to_high"],
                pts[-1]["r_ac_over_r_dc"] / pts[0]["r_ac_over_r_dc"] - 1.0,
                places=12,
            )
            for pt in pts:
                self.assertIn("case_id", pt)
                self.assertIn(pt["case_id"], {c["case_id"] for c in cases})
                self.assertGreaterEqual(pt["r_ac_over_r_dc"], 1.0)
            for p in e["adjacent_pairs"]:
                self.assertTrue(p["r_ac_ordered"])
                self.assertTrue(p["ratio_ordered"])
                self.assertGreater(p["f_high_khz"], p["f_low_khz"])
        # synthetic log-growth is steeper for the thick foil (1.25 -> 2.131) than the thin foil (1.40 -> 2.281)
        g = trends["r_ac_over_r_dc_change_low_to_high_frequency"]
        self.assertIsNotNone(g)
        self.assertEqual(g["min_key"], "w5mm_t0p1mm@25->1000khz")
        self.assertEqual(g["max_key"], "w10mm_t0p5mm@25->1000khz")

        # lower R_ac at 200 kHz below 100 kHz for the thick foil -> one failing R_ac pair only
        flipped = copy.deepcopy(cases)
        c100 = next(c for c in flipped if c["case_id"] == "w10mm_t0p5mm_f100khz_T100C")
        c200 = next(c for c in flipped if c["case_id"] == "w10mm_t0p5mm_f200khz_T100C")
        c200["r_ac_ohm"] = c100["r_ac_ohm"] * 0.99
        t2 = freqsweep.compute_frequency_trends(flipped, cfg)
        self.assertFalse(t2["r_ac_monotonic_increase"]["all_ok"])
        self.assertEqual(t2["r_ac_monotonic_increase"]["pairs_satisfied"], 11)
        self.assertEqual(len(t2["r_ac_monotonic_increase"]["failing"]), 1)
        fail = t2["r_ac_monotonic_increase"]["failing"][0]
        self.assertEqual((fail["section_id"], fail["f_low_khz"], fail["f_high_khz"]), ("w10mm_t0p5mm", 100.0, 200.0))
        # the 100->200 pair is still "ordered" on ratio? No: ratio only dropped if r_ac dropped; keep ratio untouched
        flipped_ratio = copy.deepcopy(cases)
        lo = next(c for c in flipped_ratio if c["case_id"] == "w5mm_t0p1mm_f100khz_T100C")
        hi = next(c for c in flipped_ratio if c["case_id"] == "w5mm_t0p1mm_f200khz_T100C")
        hi["r_ac_over_r_dc"] = lo["r_ac_over_r_dc"] * 0.999
        t3 = freqsweep.compute_frequency_trends(flipped_ratio, cfg)
        self.assertTrue(t3["r_ac_monotonic_increase"]["all_ok"])
        self.assertFalse(t3["r_ac_over_r_dc_monotonic_increase"]["all_ok"])
        self.assertEqual(t3["r_ac_over_r_dc_monotonic_increase"]["pairs_satisfied"], 11)
        self.assertEqual(len(t3["r_ac_over_r_dc_monotonic_increase"]["failing"]), 1)
        # flat ratio also fails strict monotonicity
        flat = copy.deepcopy(cases)
        f1 = next(c for c in flat if c["case_id"] == "w10mm_t0p5mm_f400khz_T100C")
        f2 = next(c for c in flat if c["case_id"] == "w10mm_t0p5mm_f800khz_T100C")
        f2["r_ac_over_r_dc"] = f1["r_ac_over_r_dc"]
        t4 = freqsweep.compute_frequency_trends(flat, cfg)
        self.assertFalse(t4["r_ac_over_r_dc_monotonic_increase"]["all_ok"])
        # failed/mesh-noise cases are ignored by the primary-grid trend function
        only_grid = [c for c in cases if c["group"] == "grid"]
        bad_entry = dict(freqsweep.plan_cases(cfg)[0], case_id="bad")
        failed = freqsweep.failed_case_record(bad_entry, "analyze", "boom")
        noise = [c for c in cases if c["group"] == "mesh_noise"]
        t5 = freqsweep.compute_frequency_trends(only_grid + noise + [failed], cfg)
        self.assertEqual(t5, trends)
        # empty input is safe
        t_empty = freqsweep.compute_frequency_trends([], cfg)
        self.assertEqual(t_empty["r_ac_monotonic_increase"]["pairs_checked"], 0)
        self.assertTrue(t_empty["r_ac_monotonic_increase"]["all_ok"])
        self.assertEqual(t_empty["r_ac_over_r_dc_monotonic_increase"]["pairs_checked"], 0)
        self.assertIsNone(t_empty["r_ac_change_low_to_high_frequency"])
        self.assertEqual(t_empty["by_section"]["w10mm_t0p5mm"]["points"], [])
        self.assertFalse(t_empty["by_section"]["w10mm_t0p5mm"]["complete"])

    def test_mesh_noise_summary_synthetic(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        cases = _synthetic_cases(cfg)
        mn = freqsweep.mesh_noise_summary(cases, cfg)
        self.assertTrue(mn["available"])
        self.assertFalse(mn["gating"])
        self.assertEqual(mn["pairs_checked"], 2)
        self.assertEqual(mn["temperature_c"], 100.0)
        self.assertEqual(mn["frequency_khz"], 400.0)
        self.assertEqual(mn["tolerance"], 0.01)
        self.assertTrue(mn["all_within_tolerance"])
        for p in mn["pairs"]:
            self.assertTrue(p["available"])
            base = next(c for c in cases if c["case_id"] == p["base_case_id"])
            fine = next(c for c in cases if c["case_id"] == p["fine_case_id"])
            self.assertEqual(base["group"], "grid")
            self.assertEqual(fine["group"], "mesh_noise")
            self.assertEqual(p["temperature_c"], 100.0)
            self.assertEqual(p["frequency_khz"], 400.0)
            self.assertEqual(p["base_mesh_copper_mm"], 0.02)
            self.assertEqual(p["fine_mesh_copper_mm"], 0.015)
            self.assertGreater(p["fine_nodes"], p["base_nodes"])
            self.assertAlmostEqual(p["relative_difference"], abs(base["r_ac_ohm"] - fine["r_ac_ohm"]) / fine["r_ac_ohm"], places=15)
            self.assertTrue(p["within_tolerance"])
        self.assertAlmostEqual(mn["max_abs_rel_diff"], max(p["relative_difference"] for p in mn["pairs"]), places=15)
        off = freqsweep.mesh_noise_summary(cases, freqsweep.FreqSweepStudyConfig(run_mesh_noise=False))
        self.assertFalse(off["available"])
        self.assertEqual(off["pairs"], [])
        self.assertFalse(off["gating"])
        # missing mesh-noise cases -> pair unavailable, summary unavailable
        only_grid = [c for c in cases if c["group"] == "grid"]
        miss = freqsweep.mesh_noise_summary(only_grid, cfg)
        self.assertFalse(miss["available"])
        self.assertEqual(miss["pairs_checked"], 0)
        self.assertIsNone(miss["max_abs_rel_diff"])
        self.assertTrue(all(not p["available"] for p in miss["pairs"]))

    def test_build_v016_consistency_synthetic(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        cases = _synthetic_cases(cfg)
        cases_by_id = {c["case_id"]: c for c in cases}
        overlap_ids = [
            "w10mm_t0p5mm_f100khz_T100C",
            "w10mm_t0p5mm_f400khz_T100C",
            "w5mm_t0p1mm_f100khz_T100C",
            "w5mm_t0p1mm_f400khz_T100C",
        ]
        mesh_ids = [
            "w10mm_t0p5mm_f400khz_T100C_mesh0p015mm",
            "w5mm_t0p1mm_f400khz_T100C_mesh0p015mm",
        ]
        # exact on 3 of 4 primary cases, +1% on one -> fails 0.5% reporting tolerance
        grid16 = []
        for cid in overlap_ids:
            src = cases_by_id[cid]
            delta = 0.01 if cid == "w5mm_t0p1mm_f400khz_T100C" else 0.0
            grid16.append(_fake_v016_case(src, r_ac=src["r_ac_ohm"] * (1.0 + delta), ratio=src["r_ac_over_r_dc"] * (1.0 + delta)))
        mesh16 = []
        for cid in mesh_ids:
            src = cases_by_id[cid]
            mesh16.append(_fake_v016_case(src, group="mesh_noise", r_ac=src["r_ac_ohm"] * 0.999))
        # add unrelated/noise cases that must be ignored
        other_temp = _fake_v016_case(cases_by_id["w10mm_t0p5mm_f100khz_T100C"])
        other_temp["temperature_c"] = 20.0
        other_temp["r_ac_ohm"] = 1.0
        mesh16.append(other_temp)
        out = freqsweep.build_v016_consistency(cases, _fake_v016(grid16, mesh16))
        self.assertTrue(out["available"])
        self.assertEqual(out["v016_status"], "VERIFIED_LIVE_AC")
        self.assertEqual(out["overlap_count"], 4)
        self.assertEqual(out["mesh_noise_overlap_count"], 2)
        exp_rel = 0.01 / 1.01  # r_ac_v016 = r_ac_v017 * 1.01, so (v017 - v016) / v016 = -0.01 / 1.01
        self.assertAlmostEqual(out["max_abs_rel_diff_r_ac"], abs(exp_rel), places=12)
        self.assertAlmostEqual(out["max_abs_rel_diff_ratio"], abs(exp_rel), places=12)
        self.assertAlmostEqual(out["mesh_noise_max_abs_rel_diff_r_ac"], 0.001 / 0.999, places=12)
        self.assertFalse(out["all_within_0p5pct"])
        self.assertTrue(out["mesh_noise_all_within_0p5pct"])
        self.assertEqual(out["tolerance"], 0.005)
        m = next(x for x in out["cases"] if x["frequency_khz"] == 400.0 and x["section_id"] == "w5mm_t0p1mm")
        self.assertEqual(m["case_id_v016"], "w5mm_t0p1mm_f400khz_T100C")
        self.assertAlmostEqual(m["rel_diff_r_ac"], -abs(exp_rel), places=12)
        self.assertAlmostEqual(m["rel_diff_ratio"], -abs(exp_rel), places=12)
        self.assertEqual(m["mesh_copper_mm_v016"], 0.02)
        self.assertEqual(m["mesh_copper_mm_v017"], 0.02)
        self.assertEqual(m["mesh_nodes_v016"], 2000)
        self.assertEqual(m["mesh_nodes_v017"], 2000)
        for k, val in out["v016_settings_check"].items():
            if isinstance(val, bool):
                self.assertTrue(val, k)
        self.assertEqual(out["v016_settings_check"]["v016_rho_at_100c_ohm_m"], 2.2660256e-8)
        self.assertEqual(out["v016_settings_check"]["v017_rho_at_100c_ohm_m"], 2.2660256e-8)
        # exact reproduction passes the 0.5% check
        grid_exact = [_fake_v016_case(cases_by_id[cid]) for cid in overlap_ids]
        mesh_exact = [_fake_v016_case(cases_by_id[cid], group="mesh_noise") for cid in mesh_ids]
        out_exact = freqsweep.build_v016_consistency(cases, _fake_v016(grid_exact, mesh_exact))
        self.assertTrue(out_exact["all_within_0p5pct"])
        self.assertTrue(out_exact["mesh_noise_all_within_0p5pct"])
        self.assertEqual(out_exact["max_abs_rel_diff_r_ac"], 0.0)
        self.assertEqual(out_exact["mesh_noise_max_abs_rel_diff_r_ac"], 0.0)
        # mismatched settings are reported honestly
        out_bad = freqsweep.build_v016_consistency(
            cases, _fake_v016(grid_exact, mesh_exact, rho_100=COPPER_RHO_20_OHM_M, mesh_mm=0.01)
        )
        self.assertFalse(out_bad["v016_settings_check"]["same_mesh_0p02mm"])
        self.assertFalse(out_bad["v016_settings_check"]["same_rho_at_100c"])
        self.assertTrue(out_bad["available"])
        # unavailable / no-overlap sources
        self.assertFalse(freqsweep.build_v016_consistency(cases, None)["available"])
        self.assertFalse(freqsweep.build_v016_consistency(cases, {"cases": []})["available"])
        no100 = [dict(c, temperature_c=60.0) for c in grid_exact]
        out_none = freqsweep.build_v016_consistency(cases, _fake_v016(no100, []))
        self.assertFalse(out_none["available"])
        self.assertEqual(out_none["overlap_count"], 0)

    def test_build_v014_trend_consistency_synthetic(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        cases = _synthetic_cases(cfg)
        by_id = {c["case_id"]: c for c in cases}
        v14_cases = []
        for w, t, sid in ((10.0, 0.5, "w10mm_t0p5mm"), (5.0, 0.1, "w5mm_t0p1mm")):
            # 20 degC: lower R_dc (rho20) and a slightly steeper 100->400 kHz ratio growth than 100 degC
            r_dc14 = COPPER_RHO_20_OHM_M / (w * 1e-3 * t * 1e-3)
            for f, f_sym in ((100.0, 1.10), (400.0, 2.00)):
                ratio = 1.2 if f == 100.0 else 3.0
                v14_cases.append(
                    _fake_v014_case(w, t, f, r_dc14, r_dc14 * ratio, ratio, f_sym, f_sym * 2.0)
                )
        v14 = _fake_v014_data(v14_cases)
        out = freqsweep.build_v014_trend_consistency(cases, v14, cfg)
        self.assertTrue(out["available"])
        self.assertEqual(out["v014_status"], "VERIFIED_LIVE_AC")
        self.assertEqual(out["sections_compared"], 2)
        self.assertTrue(out["sections_all_available"])
        self.assertTrue(out["trend_direction_consistent_all_sections"])
        for k, val in out["v014_settings_check"].items():
            if isinstance(val, bool):
                self.assertTrue(val, k)
        self.assertEqual(len(out["sections"]), 2)
        for sec in out["sections"]:
            self.assertTrue(sec["available"])
            self.assertTrue(sec["both_ratio_increase_with_frequency"])
            self.assertTrue(sec["observed_direction_same"])
            self.assertAlmostEqual(sec["v014_20c"]["r_ac_over_r_dc_ratio_400_over_100"], 2.5, places=12)
            self.assertAlmostEqual(sec["v014_20c"]["r_ac_over_r_dc_rel_change_100_to_400khz"], 1.5, places=12)
            self.assertAlmostEqual(sec["v014_20c"]["f_r_symmetric_slab_ratio_400_over_100"], 2.0 / 1.1, places=12)
            v17_100 = by_id[f"{sec['section_id']}_f100khz_T100C"]
            v17_400 = by_id[f"{sec['section_id']}_f400khz_T100C"]
            exp_ratio = v17_400["r_ac_over_r_dc"] / v17_100["r_ac_over_r_dc"]
            self.assertAlmostEqual(sec["ratio_400_over_100_v017"], exp_ratio, places=12)
            self.assertAlmostEqual(sec["ratio_growth_100_to_400_v017"], exp_ratio - 1.0, places=12)
            self.assertAlmostEqual(
                sec["ratio_growth_difference_v017_minus_v014"], (exp_ratio - 1.0) - 1.5, places=12
            )
            self.assertAlmostEqual(
                sec["ratio_400_over_100_relative_difference_v017_vs_v014"], exp_ratio / 2.5 - 1.0, places=12
            )
        # v014 ratio decreasing with frequency for one section -> direction mismatch flagged
        bad_cases = copy.deepcopy(v14_cases)
        c10_400 = next(c for c in bad_cases if c["width_mm"] == 10.0 and c["frequency_khz"] == 400.0)
        c10_400["r_ac_over_r_dc"] = 1.0  # below the 100 kHz ratio of 1.2
        bad = freqsweep.build_v014_trend_consistency(cases, _fake_v014_data(bad_cases), cfg)
        self.assertTrue(bad["available"])
        self.assertFalse(bad["trend_direction_consistent_all_sections"])
        sec10 = next(s for s in bad["sections"] if s["section_id"] == "w10mm_t0p5mm")
        self.assertFalse(sec10["observed_direction_same"])
        self.assertFalse(sec10["both_ratio_increase_with_frequency"])
        # missing section / missing data
        only_one = freqsweep.build_v014_trend_consistency(cases, _fake_v014_data([c for c in v14_cases if c["width_mm"] == 5.0]), cfg)
        self.assertTrue(only_one["available"])
        self.assertEqual(only_one["sections_compared"], 1)
        self.assertFalse(only_one["sections_all_available"])
        self.assertFalse(only_one["trend_direction_consistent_all_sections"])
        self.assertFalse(freqsweep.build_v014_trend_consistency(cases, None, cfg)["available"])
        self.assertFalse(freqsweep.build_v014_trend_consistency(cases, {"cases": []}, cfg)["available"])
        # mismatched v014 settings
        out_bad_settings = freqsweep.build_v014_trend_consistency(
            cases, _fake_v014_data(v14_cases, mesh_mm=0.025), cfg
        )
        self.assertFalse(out_bad_settings["v014_settings_check"]["same_mesh_0p02mm"])

    def test_summarize_study_synthetic(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        cases = _synthetic_cases(cfg)
        s = freqsweep.summarize_study(
            cases,
            cfg,
            v016_data=None,
            v016_reference={"unchanged": True},
            v014_data=None,
            v014_reference={"unchanged": True},
            raw_cleanup={"file_count": 32},
            limitations=["lim"],
            skipped=[],
        )
        self.assertEqual(s["cases_recorded"], 16)
        self.assertEqual(s["cases_solved"], 16)
        self.assertEqual(s["cases_passed_checks"], 16)
        self.assertEqual(s["primary_cases_solved"], 14)
        self.assertEqual(s["primary_cases_passed_checks"], 14)
        self.assertEqual(s["mesh_noise_cases_solved"], 2)
        self.assertEqual(s["sections"], ["w10mm_t0p5mm", "w5mm_t0p1mm"])
        self.assertEqual(s["temperature_c"], 100.0)
        self.assertEqual(s["frequencies_khz"], list(DEFAULT_FREQS))
        primary = [c for c in cases if c["group"] == "grid"]
        self.assertEqual(s["r_ac_over_r_dc"]["overall"], _range_pairs(primary, lambda c: c["r_ac_over_r_dc"]))
        for fk in [str(int(f)) for f in DEFAULT_FREQS]:
            sub = [c for c in primary if c["frequency_khz"] == float(fk)]
            self.assertEqual(s["r_ac_over_r_dc"]["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["r_ac_over_r_dc"]))
            self.assertEqual(s["r_ac_ohm"]["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["r_ac_ohm"]))
            self.assertEqual(s["r_dc_ohm"]["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["r_dc_ohm"]))
        for sid in ("w10mm_t0p5mm", "w5mm_t0p1mm"):
            sub = [c for c in primary if c["section_id"] == sid]
            self.assertEqual(s["r_ac_over_r_dc"]["by_section_id"][sid], _range_pairs(sub, lambda c: c["r_ac_over_r_dc"]))
            self.assertEqual(s["r_ac_ohm"]["by_section_id"][sid], _range_pairs(sub, lambda c: c["r_ac_ohm"]))
            self.assertEqual(s["r_dc_ohm"]["by_section_id"][sid], _range_pairs(sub, lambda c: c["r_dc_ohm"]))
        self.assertEqual(s["r_dc_ohm"]["overall"], _range_pairs(primary, lambda c: c["r_dc_ohm"]))
        od = s["one_d_deviation"]
        for key, od_key in (("vs_symmetric_slab", "rel_diff_vs_symmetric_slab"), ("vs_dowell_m1", "rel_diff_vs_dowell_m1")):
            self.assertEqual(od[key]["overall"], _range_pairs(primary, lambda c: c["one_d"][od_key]))
            for fk in [str(int(f)) for f in DEFAULT_FREQS]:
                self.assertEqual(
                    od[key]["by_frequency_khz"][fk],
                    _range_pairs([c for c in primary if c["frequency_khz"] == float(fk)], lambda c: c["one_d"][od_key]),
                )
            for sid in ("w10mm_t0p5mm", "w5mm_t0p1mm"):
                self.assertEqual(
                    od[key]["by_section_id"][sid],
                    _range_pairs([c for c in primary if c["section_id"] == sid], lambda c: c["one_d"][od_key]),
                )
        not_between = [c["case_id"] for c in primary if not c["one_d"]["between_1d_brackets"]]
        self.assertEqual(od["between_1d_brackets"]["count"], 14 - len(not_between))
        self.assertEqual(od["between_1d_brackets"]["total"], 14)
        self.assertEqual(od["between_1d_brackets"]["cases_not_between"], not_between)
        # trends
        tr = s["frequency_trends"]
        self.assertEqual(tr, freqsweep.compute_frequency_trends(cases, cfg))
        self.assertEqual(tr["r_ac_monotonic_increase"]["pairs_checked"], 12)
        self.assertTrue(tr["r_ac_monotonic_increase"]["all_ok"])
        self.assertTrue(tr["r_ac_over_r_dc_monotonic_increase"]["all_ok"])
        # mesh + checks
        self.assertEqual(s["mesh"]["cases"], 16)
        self.assertEqual(s["mesh"]["nodes_min"], 2000)
        self.assertEqual(s["mesh"]["nodes_max"], 3000)
        self.assertEqual(s["mesh"]["elements_min"], 4000)
        self.assertEqual(s["mesh"]["elements_max"], 6000)
        chk = s["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertLessEqual(chk["max_r_dc_formula_rel_err"], 1e-12)
        self.assertLessEqual(chk["max_sigma_formula_rel_err"], 1e-12)
        self.assertLessEqual(chk["max_kcl_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        self.assertEqual(chk["max_kcl_current_residual_rel"], max(c["checks"]["kcl_current_residual_rel"] for c in cases))
        self.assertEqual(chk["max_kcl_block_current_residual_rel"], max(c["checks"]["kcl_block_current_residual_rel"] for c in cases))
        self.assertEqual(chk["max_power_identity_rel"], max(c["checks"]["power_identity_rel"] for c in cases))
        # unavailable references still carry the reference block
        self.assertFalse(s["v016_100c_consistency"]["available"])
        self.assertEqual(s["v016_100c_consistency"]["reference"], {"unchanged": True})
        self.assertFalse(s["v014_20c_trend_consistency"]["available"])
        self.assertEqual(s["v014_20c_trend_consistency"]["reference"], {"unchanged": True})
        self.assertTrue(s["mesh_noise_check"]["available"])
        self.assertTrue(s["mesh_noise_check"]["all_within_tolerance"])
        self.assertEqual(s["raw_cleanup"], {"file_count": 32})
        self.assertEqual(s["limitations"], ["lim"])
        self.assertEqual(s["skipped_cases"], [])
        # a failed case is recorded but not solved; empty input is safe
        bad_entry = dict(freqsweep.plan_cases(cfg)[0], case_id="bad")
        s_bad = freqsweep.summarize_study(cases + [freqsweep.failed_case_record(bad_entry, "analyze", "boom")], cfg)
        self.assertEqual(s_bad["cases_recorded"], 17)
        self.assertEqual(s_bad["cases_solved"], 16)
        self.assertEqual(s_bad["cases_passed_checks"], 16)
        self.assertEqual(s_bad["cases_recorded"], s_bad["cases_solved"] + 1)
        s_empty = freqsweep.summarize_study([], cfg)
        self.assertEqual(s_empty["cases_solved"], 0)
        self.assertIsNone(s_empty["r_ac_over_r_dc"]["overall"])
        self.assertIsNone(s_empty["mesh"]["nodes_min"])
        self.assertFalse(s_empty["checks"]["all_solved_cases_passed"])
        self.assertIsNone(s_empty["checks"]["max_kcl_current_residual_rel"])
        s_skip = freqsweep.summarize_study(cases, cfg, skipped=[{"case_id": "x", "reason": "time_budget_exceeded_before_start"}])
        self.assertEqual(s_skip["skipped_cases"], [{"case_id": "x", "reason": "time_budget_exceeded_before_start"}])

    def test_classify_study_status(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        plan = freqsweep.plan_cases(cfg)
        good = _synthetic_cases(cfg)
        ok_extra = {
            "frequency_monotonic_r_ac": True,
            "frequency_monotonic_r_ac_over_r_dc": True,
            "v016_100c_reproduction_within_0p5pct": True,
        }
        self.assertEqual(freqsweep.classify_study_status(good, plan, extra_checks=ok_extra), freqsweep.STATUS_VERIFIED)
        self.assertEqual(freqsweep.classify_study_status(good, plan), freqsweep.STATUS_VERIFIED)
        self.assertEqual(
            freqsweep.classify_study_status(good, plan, extra_checks=dict(ok_extra, frequency_monotonic_r_ac=False)),
            freqsweep.STATUS_FAILED,
        )
        self.assertEqual(
            freqsweep.classify_study_status(good, plan, extra_checks=dict(ok_extra, v016_100c_reproduction_within_0p5pct=False)),
            freqsweep.STATUS_FAILED,
        )
        bad_check = copy.deepcopy(good)
        bad_check[0]["checks"]["passed"] = False
        self.assertEqual(freqsweep.classify_study_status(bad_check, plan), freqsweep.STATUS_FAILED)
        failed_case = copy.deepcopy(good)
        failed_case[3]["solved"] = False
        self.assertEqual(freqsweep.classify_study_status(failed_case, plan), freqsweep.STATUS_FAILED)
        # partial grid (one mesh-noise case skipped, primary complete, all recorded pass) -> PARTIAL
        skipped = [{"case_id": plan[-1]["case_id"], "reason": "time_budget_exceeded_before_start"}]
        partial_cases = [c for c in good if c["case_id"] != plan[-1]["case_id"]]
        self.assertEqual(
            freqsweep.classify_study_status(partial_cases, plan, skipped=skipped, extra_checks=ok_extra),
            freqsweep.STATUS_PARTIAL,
        )
        # primary case skipped -> still PARTIAL (reduced subset) but never VERIFIED
        skipped2 = [{"case_id": plan[0]["case_id"], "reason": "time_budget_exceeded_before_start"}]
        partial2 = [c for c in good if c["case_id"] != plan[0]["case_id"]]
        self.assertEqual(freqsweep.classify_study_status(partial2, plan, skipped=skipped2), freqsweep.STATUS_PARTIAL)
        # nothing solved -> UNVERIFIED
        self.assertEqual(freqsweep.classify_study_status([], plan, skipped=skipped), freqsweep.STATUS_UNVERIFIED)
        self.assertEqual(freqsweep.classify_study_status([], plan), freqsweep.STATUS_UNVERIFIED)
        self.assertEqual(freqsweep.classify_study_status(good, plan, live_error="session died"), freqsweep.STATUS_UNVERIFIED)
        self.assertEqual(freqsweep.classify_study_status(good, plan[:5]), freqsweep.STATUS_UNVERIFIED)  # fewer cases than plan, no skip note
        self.assertEqual(freqsweep.classify_study_status(good, plan, env_available=False), freqsweep.STATUS_UNVERIFIED)
        self.assertIn(freqsweep.STATUS_VERIFIED, freqsweep.ALLOWED_STATUSES)
        self.assertIn(freqsweep.STATUS_PARTIAL, freqsweep.ALLOWED_STATUSES)

    def test_markdown_helpers(self):
        self.assertEqual(freqsweep._md_cell("|a|b|"), "\\|a\\|b\\|")
        self.assertEqual(freqsweep._fmt_range(None), "-")
        self.assertEqual(freqsweep._fmt_range({"min": 1.0, "max": 2.5}), "1.0000 - 2.5000")
        self.assertEqual(freqsweep._fmt_range({"min": 0.1, "max": 0.25}, pct=True), "+10.00% .. +25.00%")
        self.assertEqual(freqsweep._pct(-0.036, 2), "-3.60%")
        self.assertEqual(freqsweep._pct(None), "-")
        self.assertEqual(freqsweep._sci(1.5e-11), "1.50e-11")
        self.assertEqual(freqsweep._sci(None), "-")
        self.assertEqual(freqsweep._num_tag(0.015), "0p015")
        self.assertEqual(freqsweep._num_tag(1000.0), "1000")
        self.assertEqual(freqsweep._num_tag(100.0), "100")
        self.assertEqual(freqsweep._num_label(0.5), "0.5")

    def test_limitations_and_render_synthetic(self):
        cfg = freqsweep.FreqSweepStudyConfig()
        lims = freqsweep._limitations(cfg)
        self.assertGreaterEqual(len(lims), 9)
        self.assertTrue(any("NOT_RELEASED" in x for x in lims))
        self.assertTrue(any("copper_resistivity" in x for x in lims))
        self.assertTrue(any("100 degC" in x and "isothermal" in x for x in lims))
        self.assertTrue(any("0.015 mm" in x and "0.020 mm" in x and "NOT bounded per case" in x for x in lims))
        self.assertTrue(any("2.2660256e-08" in x for x in lims))
        # synthetic result renders to a consistent markdown table structure without crashing
        cfg_small = freqsweep.FreqSweepStudyConfig(sections_mm=((5.0, 0.1),), run_mesh_noise=False)
        cases = _synthetic_cases(cfg_small)
        s = freqsweep.summarize_study(cases, cfg_small, limitations=lims)
        result = {
            "status": freqsweep.STATUS_PARTIAL,
            "status_rationale": "synthetic partial rationale",
            "metadata": {
                "timestamps_utc": {"started": "2026-01-01T00:00:00+00:00", "finished": "2026-01-01T00:00:05+00:00", "elapsed_s": 5.0},
                "solver": {"name": "FEMM 4.2 synthetic", "pyfemm_version": "0.1.4"},
                "model": {
                    "settings": cfg_small.to_metadata(),
                    "geometry": {
                        "sections_mm": [[5.0, 0.1]], "air_box_mm": [30.0, 20.0],
                        "air_box_half_x_mm": 15.0, "air_box_half_y_mm": 10.0, "depth_m": 1.0,
                    },
                    "material_temperature_model": {
                        "formula": freqsweep.RHO_FORMULA, "rho_20_ohm_m": COPPER_RHO_20_OHM_M,
                        "alpha_20_per_k": COPPER_ALPHA_20_PER_K, "mu_r": 1.0,
                        "table": [{"temperature_c": 100.0, "rho_factor_vs_20c": 1.3144, "rho_ohm_m": 2.2660256e-8, "sigma_ms_per_m": 44.130128097405425}],
                    },
                    "excitation": {"current_peak_a": 1.0},
                    "mesh": {"copper_block_mesh_mm": 0.02, "mesh_noise_copper_mm": 0.015, "air_mesh_mm": 0.5},
                    "solver_settings": {"precision": 1e-9, "min_angle_deg": 30.0, "acsolver": 0},
                },
                "grid": {
                    "requested": {"sections_mm": [[5.0, 0.1]], "temperature_c": 100.0, "frequencies_khz": list(DEFAULT_FREQS),
                                  "n_primary_cases": 7, "n_mesh_noise_cases": 0, "n_cases_planned": 7},
                    "selection": "synthetic selection", "reduction_note": None, "skipped_cases": [],
                    "plan_order": "synthetic order",
                },
                "v016_reference": {"unchanged": True},
                "v014_reference": {"unchanged": True},
            },
            "cases": cases,
            "summary": s,
            "raw_cleanup": {
                "temp_root": r"D:\Temp\19863\opencode\femm_ac_freq100c_tmp", "run_dir": r"D:\Temp\19863\opencode\femm_ac_freq100c_tmp\run_x",
                "file_count": 0, "total_bytes": 0, "all_deleted": True, "run_dir_exists_after_cleanup": False,
                "temp_root_removed": True, "temp_dir_exists_after_cleanup": False, "completed": True, "files": [],
            },
            "errors": [],
            "limitations": lims,
            "timings_s": {},
        }
        md = freqsweep.render_markdown(result)
        self.assertIn("freq_sweep_100c_v017，L2", md)
        self.assertIn("PARTIAL_LIVE_AC", md)
        self.assertIn("all_ok=True", md)
        self.assertIn("6/6", md)  # 1 section x 6 adjacent frequency pairs
        self.assertIn("| 100 | 1.314400 |", md)
        blocks: list[list[str]] = []
        block: list[str] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 4)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


# ---------------------------------------------------------------------------
# Read-only artifact tests against the delivered real-FEMM study
# ---------------------------------------------------------------------------


class TestFreqSweepArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved real-FEMM V0.1.7 100 degC frequency sweep from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not STUDY_JSON.exists():
            raise unittest.SkipTest(f"100 degC frequency sweep artifact not generated yet: {STUDY_JSON}")
        cls.data = json.loads(STUDY_JSON.read_text(encoding="utf-8"))
        cls.cases = cls.data["cases"]
        cls.by_id = {c["case_id"]: c for c in cls.cases}
        cls.cfg = freqsweep.FreqSweepStudyConfig()
        cls.plan = freqsweep.plan_cases(cls.cfg)
        cls.plan_by_id = {p["case_id"]: p for p in cls.plan}
        cls.v016 = json.loads(V016_JSON.read_text(encoding="utf-8")) if V016_JSON.exists() else None
        cls.v014 = json.loads(V014_JSON.read_text(encoding="utf-8")) if V014_JSON.exists() else None

    def test_metadata_solver_grid_and_temperature_model(self):
        d = self.data
        cfg = self.cfg
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["study_id"], "femm_ac_freq_sweep_100c_v017")
        self.assertIn(d["status"], freqsweep.ALLOWED_STATUSES)
        self.assertEqual(d["status"], freqsweep.STATUS_VERIFIED)
        self.assertEqual(d["status"], "VERIFIED_LIVE_AC")
        self.assertEqual(d["errors"], [])
        self.assertEqual(
            set(d),
            {
                "schema_version",
                "study_id",
                "kind",
                "status",
                "status_meaning",
                "metadata",
                "cases",
                "summary",
                "raw_cleanup",
                "errors",
                "status_rationale",
                "limitations",
                "artifacts_written",
                "timings_s",
            },
        )
        self.assertEqual(set(d["status_meaning"]), set(freqsweep.ALLOWED_STATUSES))
        meta = d["metadata"]
        self.assertTrue(meta["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(meta["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)
        timings = d["timings_s"]
        self.assertGreater(timings["session_enter_s"], 0.0)  # real FEMM session + lock wait recorded separately
        self.assertGreater(timings["cases_phase_s"], 0.0)
        self.assertLessEqual(timings["cases_phase_s"], cfg.time_budget_s)  # case phase stayed inside the 240 s time box
        self.assertGreaterEqual(timings["total_s"], timings["cases_phase_s"] + timings["session_enter_s"] - 1e-6)
        self.assertEqual(meta["timings_s"], timings)
        self.assertAlmostEqual(meta["timestamps_utc"]["elapsed_s"], timings["total_s"], delta=0.5)
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_FREQ_SWEEP_100C")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        self.assertTrue(solver["femm_environment"]["available"])
        for key in ("FemmAcFoilSpec", "simulate_ac_foil_case", "ac_reference_factors"):
            self.assertIn(key, solver["reused_api"])
        self.assertEqual(solver["reused_api"]["copper_resistivity"], "planarmag.analytical.conductor")
        model = meta["model"]
        self.assertEqual(model["settings"], cfg.to_metadata())
        geo = model["geometry"]
        self.assertEqual(geo["sections_mm"], [[10.0, 0.5], [5.0, 0.1]])
        self.assertAlmostEqual(geo["air_box_half_x_mm"], 15.0)
        self.assertAlmostEqual(geo["air_box_half_y_mm"], 10.0)
        self.assertEqual(geo["air_box_mm"], [30.0, 20.0])
        self.assertEqual(geo["depth_m"], 1.0)
        self.assertEqual(geo["depth_mm"], 1000.0)
        self.assertIn("A = 0", geo["outer_boundary"])
        mat = model["material_temperature_model"]
        self.assertEqual(mat["formula"], "rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))")
        self.assertEqual(mat["rho_20_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(mat["alpha_20_per_k"], COPPER_ALPHA_20_PER_K)
        self.assertEqual(mat["alpha_20_per_k"], 0.00393)
        self.assertEqual(mat["reference_temp_c"], 20.0)
        self.assertEqual(mat["temperature_c"], 100.0)
        self.assertEqual(mat["mu_r"], 1.0)
        self.assertIn("copper_resistivity", mat["implementation"])
        self.assertIn("MS/m", mat["sigma_unit_note"])
        rho_expected = copper_resistivity(100.0)
        self.assertEqual(rho_expected, freqsweep.rho_for_temperature(100.0))
        self.assertAlmostEqual(rho_expected, 2.2660256e-8, places=20)
        self.assertAlmostEqual(mat["rho_ohm_m"], rho_expected, places=20)
        self.assertAlmostEqual(mat["rho_factor_vs_20c"], 1.3144, places=12)
        self.assertAlmostEqual(mat["rho_factor_vs_20c"], 1.0 + 0.00393 * (100.0 - 20.0), places=12)
        self.assertAlmostEqual(mat["sigma_s_per_m"], 1.0 / rho_expected, delta=1e-6 / rho_expected)
        self.assertAlmostEqual(mat["sigma_ms_per_m"], 1.0 / rho_expected / 1e6, places=10)
        self.assertAlmostEqual(mat["sigma_ms_per_m"], 44.130128097405425, places=9)
        table = mat["table"]
        self.assertEqual(len(table), 1)
        row = table[0]
        self.assertEqual(row["temperature_c"], 100.0)
        self.assertEqual(row["rho_ohm_m"], rho_expected)
        self.assertAlmostEqual(row["rho_factor_vs_20c"], 1.3144, places=12)
        self.assertAlmostEqual(row["rho_factor_linear_formula"], 1.3144, places=12)
        self.assertAlmostEqual(row["sigma_ms_per_m"], 1.0 / rho_expected / 1e6, places=10)
        exc = model["excitation"]
        self.assertEqual((exc["circuit_name"], exc["connection"], exc["turns"], exc["current_peak_a"]), ("foil", "series", 1, 1.0))
        mesh = model["mesh"]
        self.assertEqual(mesh["copper_block_mesh_mm"], 0.02)
        self.assertEqual(mesh["mesh_noise_copper_mm"], 0.015)
        self.assertEqual(mesh["air_mesh_mm"], 0.5)
        ss = model["solver_settings"]
        self.assertEqual((ss["precision"], ss["min_angle_deg"], ss["acsolver"], ss["units"], ss["problem_type"]), (1e-9, 30.0, 0, "millimeters", "planar"))
        self.assertIn("rho(T)*depth_m/(width_m*thickness_m)", model["r_dc_basis"])
        grid = meta["grid"]
        req = grid["requested"]
        self.assertEqual(req["sections_mm"], [[10.0, 0.5], [5.0, 0.1]])
        self.assertEqual(req["temperature_c"], 100.0)
        self.assertEqual(req["frequencies_khz"], list(DEFAULT_FREQS))
        self.assertEqual((req["n_primary_cases"], req["n_mesh_noise_cases"], req["n_cases_planned"]), (14, 2, 16))
        self.assertEqual(grid["planned_case_ids"], [p["case_id"] for p in self.plan])
        self.assertEqual(grid["primary_case_ids"], [p["case_id"] for p in self.plan if p["primary"]])
        self.assertEqual(grid["mesh_noise_case_ids"], [p["case_id"] for p in self.plan if not p["primary"]])
        self.assertEqual(len(grid["primary_case_ids"]), 14)
        self.assertEqual(len(grid["mesh_noise_case_ids"]), 2)
        self.assertEqual(grid["executed_case_ids"], grid["planned_case_ids"])
        self.assertEqual(grid["skipped_cases"], [])
        self.assertFalse(grid["reduced_due_to_time_budget"])
        self.assertTrue(grid["primary_grid_complete"])
        self.assertIsNone(grid["reduction_note"])
        self.assertIn("full requested 16-case grid executed", grid["selection"])
        self.assertIn("14 primary 100 degC frequency cases + 2 mesh-noise cases", grid["selection"])

    def test_readonly_reference_provenance(self):
        meta = self.data["metadata"]
        for key, jpath, mpath in (
            ("v016_reference", V016_JSON, V016_MD),
            ("v014_reference", V014_JSON, V014_MD),
        ):
            ref = meta[key]
            self.assertTrue(ref["read_only"], key)
            self.assertTrue(ref["unchanged"], key)
            self.assertTrue(jpath.exists(), key)
            self.assertTrue(mpath.exists(), key)
            self.assertEqual(ref["sha256_before"], ref["sha256_after"], key)
            self.assertEqual(ref["sha256_after"], _sha256_file(jpath), key)
            self.assertEqual(ref["md_sha256_before"], ref["md_sha256_after"], key)
            self.assertEqual(ref["md_sha256_after"], _sha256_file(mpath), key)
            self.assertIsNone(ref["load_error"], key)
            self.assertEqual(ref["path"], f"artifacts/data_factory/femm_ac_probe/{jpath.name}", key)
            self.assertEqual(ref["md_path"], f"artifacts/data_factory/femm_ac_probe/{mpath.name}", key)
        s = self.data["summary"]
        for key, jpath, mpath, ref_key in (
            ("v016_100c_consistency", V016_JSON, V016_MD, "v016_reference"),
            ("v014_20c_trend_consistency", V014_JSON, V014_MD, "v014_reference"),
        ):
            ref = meta[ref_key]
            stored = s[key]["reference"]
            self.assertEqual(
                stored,
                {
                    "path": ref["path"],
                    "read_only": True,
                    "sha256_before": ref["sha256_before"],
                    "sha256_after": ref["sha256_after"],
                    "md_sha256_before": ref["md_sha256_before"],
                    "md_sha256_after": ref["md_sha256_after"],
                    "unchanged": True,
                },
                key,
            )

    def test_cases_fields_complex_vi_and_postchecks(self):
        cfg = self.cfg
        self.assertEqual(len(self.cases), 16)
        self.assertEqual(set(self.by_id), set(self.plan_by_id))
        self.assertEqual(sum(1 for c in self.cases if c["group"] == "grid"), 14)
        self.assertEqual(sum(1 for c in self.cases if c["group"] == "mesh_noise"), 2)
        combos = {
            (c["width_mm"], c["thickness_mm"], c["frequency_khz"], c["temperature_c"])
            for c in self.cases
            if c["group"] == "grid"
        }
        self.assertEqual(len(combos), 14)
        self.assertEqual({c["width_mm"] for c in self.cases}, {10.0, 5.0})
        self.assertEqual({c["thickness_mm"] for c in self.cases}, {0.5, 0.1})
        self.assertEqual({c["temperature_c"] for c in self.cases}, {100.0})
        self.assertEqual({c["frequency_khz"] for c in self.cases if c["group"] == "grid"}, set(DEFAULT_FREQS))
        for c in self.cases:
            cid = c["case_id"]
            p = self.plan_by_id[cid]
            self.assertEqual(cid, p["case_id"])
            self.assertEqual(c["group"], p["group"], cid)
            self.assertEqual(c["primary"], p["primary"], cid)
            self.assertEqual(c["section_id"], p["section_id"], cid)
            self.assertTrue(c["solved"], cid)
            self.assertIsNone(c["error"], cid)
            self.assertAlmostEqual(c["width_m"], c["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["thickness_m"], c["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["frequency_hz"], c["frequency_khz"] * 1e3, places=9)
            self.assertAlmostEqual(c["mesh_copper_mm"], p["mesh_copper_mm"], places=12)
            self.assertEqual(c["mesh_air_mm"], 0.5)
            self.assertEqual(c["depth_mm"], 1000.0)
            for key in (
                "mesh", "rho_ohm_m", "rho_factor_vs_20c", "sigma_ms_per_m", "skin_depth_m",
                "penetration_ratio_delta", "r_dc_ohm", "r_ac_ohm", "x_ohm", "impedance", "circuit",
                "r_ac_over_r_dc", "one_d", "checks", "raw_files", "timings_s",
            ):
                self.assertIn(key, c, f"{cid}:{key}")
            for key in (
                "rho_ohm_m", "rho_factor_vs_20c", "sigma_ms_per_m", "skin_depth_m",
                "penetration_ratio_delta", "r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc",
            ):
                v = c[key]
                self.assertIsInstance(v, (int, float), f"{cid}:{key}")
                self.assertTrue(math.isfinite(v) and v > 0, f"{cid}:{key}={v!r}")
            nodes, elems = c["mesh"]["nodes"], c["mesh"]["elements"]
            self.assertIsInstance(nodes, int)
            self.assertIsInstance(elems, int)
            self.assertGreater(nodes, 1000, cid)
            self.assertGreater(elems, nodes, cid)
            spec = freqsweep.spec_for_case(cfg, p)
            self.assertAlmostEqual(c["rho_ohm_m"], copper_resistivity(100.0), places=20, msg=cid)
            self.assertAlmostEqual(c["rho_ohm_m"], c["rho_ohm_m"], places=20)
            self.assertAlmostEqual(c["rho_factor_vs_20c"], 1.3144, places=12, msg=cid)
            self.assertAlmostEqual(c["sigma_ms_per_m"], 1.0 / c["rho_ohm_m"] / 1e6, places=10, msg=cid)
            self.assertAlmostEqual(c["sigma_ms_per_m"], spec.sigma_ms_per_m, places=10, msg=cid)
            self.assertAlmostEqual(c["r_dc_ohm"], spec.r_dc_analytic_ohm, delta=1e-15 + 1e-12 * c["r_dc_ohm"], msg=cid)
            self.assertAlmostEqual(
                c["r_dc_ohm"],
                c["rho_ohm_m"] * 1.0 / (c["width_m"] * c["thickness_m"]),
                delta=1e-15 + 1e-12 * c["r_dc_ohm"],
                msg=cid,
            )
            self.assertAlmostEqual(c["r_ac_over_r_dc"], c["r_ac_ohm"] / c["r_dc_ohm"], delta=1e-9, msg=cid)
            self.assertGreaterEqual(c["r_ac_ohm"], c["r_dc_ohm"], cid)
            self.assertGreaterEqual(c["r_ac_over_r_dc"], 1.0, cid)

            # complex V/I/flux consistency: Z = V/I; flux/I = Z/(j*omega) => Re = X/omega
            cur = complex(c["circuit"]["current"]["re"], c["circuit"]["current"]["im"])
            vol = complex(c["circuit"]["voltage"]["re"], c["circuit"]["voltage"]["im"])
            flx = complex(c["circuit"]["flux_linkage"]["re"], c["circuit"]["flux_linkage"]["im"])
            self.assertAlmostEqual(abs(cur - 1.0) / 1.0, 0.0, delta=1e-5, msg=cid)
            self.assertLessEqual(c["checks"]["kcl_current_residual_rel"], 1e-5, cid)
            self.assertAlmostEqual(c["checks"]["kcl_current_residual_rel"], abs(cur - 1.0), delta=1e-9, msg=cid)
            z_vi = vol / cur
            z_stored = complex(c["r_ac_ohm"], c["x_ohm"])
            self.assertLess(abs(z_vi - z_stored) / abs(z_vi), 1e-12, cid)
            self.assertEqual(c["impedance"]["re_ohm"], c["r_ac_ohm"], cid)
            self.assertEqual(c["impedance"]["im_ohm"], c["x_ohm"], cid)
            self.assertAlmostEqual(c["impedance"]["magnitude_ohm"], abs(z_stored), delta=1e-15 + 1e-12 * abs(z_stored), msg=cid)
            self.assertAlmostEqual(c["impedance"]["phase_deg"], math.degrees(math.atan2(c["x_ohm"], c["r_ac_ohm"])), places=9, msg=cid)
            omega = 2.0 * math.pi * c["frequency_hz"]
            l_eq = c["x_ohm"] / omega
            self.assertAlmostEqual(c["impedance"]["equivalent_inductance_from_X_h"], l_eq, delta=1e-15 + 1e-12 * l_eq, msg=cid)
            l_flux = (flx / cur).real
            self.assertLess(abs(l_flux - l_eq) / l_eq, 1e-6, cid)
            self.assertTrue(abs(flx.imag) <= 1e-6 * max(abs(flx.real), 1e-30) + 1e-15, cid)

            # 1-D / Dowell references re-derived at rho(100 degC)
            ref = ac_reference_factors(spec, c["frequency_hz"])
            od = c["one_d"]
            self.assertAlmostEqual(c["skin_depth_m"], ref["skin_depth_m"], delta=1e-15, msg=cid)
            self.assertAlmostEqual(c["penetration_ratio_delta"], ref["penetration_ratio_delta"], places=12, msg=cid)
            self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12, msg=cid)
            self.assertAlmostEqual(od["f_r_symmetric_slab_layer_solver"], ref["f_r_symmetric_slab_layer_solver"], places=10, msg=cid)
            self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12, msg=cid)
            dev = freqsweep.one_d_deviations(c["r_ac_over_r_dc"], od["f_r_symmetric_slab"], od["f_r_dowell_m1"])
            self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], dev["rel_diff_vs_symmetric_slab"], places=12, msg=cid)
            self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], dev["rel_diff_vs_dowell_m1"], places=12, msg=cid)
            self.assertEqual(od["between_1d_brackets"], dev["between_1d_brackets"], cid)
            self.assertAlmostEqual(od["r_ac_symmetric_slab_ohm"], c["r_dc_ohm"] * ref["f_r_symmetric_slab"], places=15, msg=cid)
            self.assertAlmostEqual(od["r_ac_dowell_m1_ohm"], c["r_dc_ohm"] * ref["f_r_dowell_m1"], places=15, msg=cid)

            # KCL / block KCL / power identity / non-negativity / gating flags
            chk = c["checks"]
            for flag in (
                "finite_positive", "r_ac_ge_r_dc", "loss_nonnegative",
                "kcl_current_ok", "kcl_block_current_ok", "power_identity_ok", "passed",
            ):
                self.assertTrue(chk[flag], f"{cid}:{flag}")
            for key, lim in (
                ("kcl_current_residual_rel", 1e-5),
                ("kcl_block_current_residual_rel", 1e-5),
                ("power_identity_rel", 1e-5),
            ):
                self.assertGreaterEqual(chk[key], 0.0, f"{cid}:{key}")
                self.assertLessEqual(chk[key], lim, f"{cid}:{key}")
            p_expected = 0.5 * (vol * cur.conjugate()).real
            self.assertGreaterEqual(p_expected, 0.0, cid)
            self.assertAlmostEqual(chk["expected_power_from_circuit_w"], p_expected, delta=1e-15 + 1e-12 * abs(p_expected), msg=cid)
            self.assertGreaterEqual(chk["block_resistive_loss_w"], 0.0, cid)
            self.assertAlmostEqual(chk["block_resistive_loss_w"], p_expected, delta=1e-15 + 1e-6 * p_expected, msg=cid)
            self.assertAlmostEqual(chk["block_resistive_loss_w"], 0.5 * c["r_ac_ohm"], delta=1e-15 + 1e-6 * c["r_ac_ohm"], msg=cid)
            rel_p = abs(chk["block_resistive_loss_w"] - chk["expected_power_from_circuit_w"]) / chk["expected_power_from_circuit_w"]
            self.assertAlmostEqual(chk["power_identity_rel"], rel_p, delta=1e-9 + 1e-6 * rel_p, msg=cid)
            t = c["timings_s"]
            for k in ("setup", "solve", "total"):
                self.assertTrue(math.isfinite(t[k]) and t[k] > 0, f"{cid}:{k}")
            self.assertGreaterEqual(t["total"], t["solve"], cid)
            self.assertEqual(len(c["raw_files"]), 2, cid)
            self.assertEqual({f["name"] for f in c["raw_files"]}, {f"{cid}.fem", f"{cid}.ans"}, cid)

    def test_physical_trends_and_summary_rederived(self):
        cfg = self.cfg
        d = self.data
        s = d["summary"]
        primary = [c for c in self.cases if c["group"] == "grid"]
        self.assertEqual(len(primary), 14)
        # fixed 100 degC rho across every case; R_dc is identical for the two sections across frequency
        self.assertEqual({round(c["rho_ohm_m"], 22) for c in self.cases}, {round(2.2660256e-8, 22)})
        for w, t, r_dc_expected in ((10.0, 0.5, 0.0045320512), (5.0, 0.1, 0.045320512)):
            grp = sorted(
                [c for c in primary if c["width_mm"] == w and c["thickness_mm"] == t],
                key=lambda c: c["frequency_khz"],
            )
            self.assertEqual([c["frequency_khz"] for c in grp], list(DEFAULT_FREQS))
            for c in grp:
                self.assertAlmostEqual(c["r_dc_ohm"], r_dc_expected, places=14, msg=c["case_id"])
                self.assertAlmostEqual(c["rho_factor_vs_20c"], 1.3144, places=12, msg=c["case_id"])
            rac = [c["r_ac_ohm"] for c in grp]
            fr = [c["r_ac_over_r_dc"] for c in grp]
            fsym = [c["one_d"]["f_r_symmetric_slab"] for c in grp]
            fdow = [c["one_d"]["f_r_dowell_m1"] for c in grp]
            delta = [c["skin_depth_m"] for c in grp]
            for a, b in zip(rac, rac[1:]):
                self.assertLess(a, b)
            for a, b in zip(fr, fr[1:]):
                self.assertLess(a, b)
            for a, b in zip(fsym, fsym[1:]):
                self.assertLess(a, b)
            for a, b in zip(fdow, fdow[1:]):
                self.assertLess(a, b)
            for a, b in zip(delta, delta[1:]):
                self.assertGreater(a, b)  # delta ~ 1/sqrt(f)
            for c in grp[1:]:
                self.assertAlmostEqual(
                    c["skin_depth_m"] / grp[0]["skin_depth_m"], math.sqrt(grp[0]["frequency_khz"] / c["frequency_khz"]), places=12
                )
                self.assertAlmostEqual(
                    c["penetration_ratio_delta"] / grp[0]["penetration_ratio_delta"],
                    math.sqrt(c["frequency_khz"] / grp[0]["frequency_khz"]),
                    places=12,
                )
            # both foils show a clear monotonic AC resistance increase across 25 kHz -> 1 MHz;
            # the thick 0.5 mm foil grows much more strongly (> 2x) than the thin 0.1 mm foil (> 1.5x)
            if (w, t) == (10.0, 0.5):
                self.assertGreater(fr[-1] / fr[0], 2.0)
            else:
                self.assertGreater(fr[-1] / fr[0], 1.5)
            # anchor the two trend endpoints of the real 100 degC sweep (25 kHz -> 1 MHz ratio is ~4.00x / ~1.62x)
            expected_ratio_25 = 1.2938768149151907 if (w, t) == (10.0, 0.5) else 1.0151604160377043
            expected_ratio_1m = 5.176086442333079 if (w, t) == (10.0, 0.5) else 1.6480323200285791
            self.assertAlmostEqual(fr[0], expected_ratio_25, places=9)
            self.assertAlmostEqual(fr[-1], expected_ratio_1m, places=9)
            # 100 kHz and 400 kHz 100 degC values equal the v016 T100 cases (checked again in detail below)
            expected_100 = {
                (10.0, 0.5, 100.0): 1.7616115543301083,
                (10.0, 0.5, 400.0): 3.213009554977612,
                (5.0, 0.1, 100.0): 1.1298370454785414,
                (5.0, 0.1, 400.0): 1.3920498842859321,
            }
            for freq in (100.0, 400.0):
                self.assertAlmostEqual(fr[DEFAULT_FREQS.index(freq)], expected_100[(w, t, freq)], places=12)
        # the thick 10x0.5 foil has a larger R_ac/R_dc than the thin 5x0.1 foil at every shared frequency
        for f in DEFAULT_FREQS:
            thick = next(c for c in primary if c["width_mm"] == 10.0 and c["frequency_khz"] == f)
            thin = next(c for c in primary if c["width_mm"] == 5.0 and c["frequency_khz"] == f)
            self.assertGreater(thick["r_ac_over_r_dc"], thin["r_ac_over_r_dc"], f)
        # stored summary trends match an independent re-derivation
        tr = s["frequency_trends"]
        self.assertEqual(tr, freqsweep.compute_frequency_trends(self.cases, cfg))
        self.assertEqual(tr["r_ac_monotonic_increase"]["pairs_checked"], 12)
        self.assertEqual(tr["r_ac_monotonic_increase"]["pairs_satisfied"], 12)
        self.assertTrue(tr["r_ac_monotonic_increase"]["all_ok"])
        self.assertTrue(tr["r_ac_monotonic_increase"]["gating"])
        self.assertEqual(tr["r_ac_over_r_dc_monotonic_increase"]["pairs_checked"], 12)
        self.assertEqual(tr["r_ac_over_r_dc_monotonic_increase"]["pairs_satisfied"], 12)
        self.assertTrue(tr["r_ac_over_r_dc_monotonic_increase"]["all_ok"])
        self.assertTrue(tr["r_ac_over_r_dc_monotonic_increase"]["gating"])
        self.assertEqual(tr["r_ac_monotonic_increase"]["failing"], [])
        self.assertEqual(tr["r_ac_over_r_dc_monotonic_increase"]["failing"], [])
        for sid, w, t in (("w10mm_t0p5mm", 10.0, 0.5), ("w5mm_t0p1mm", 5.0, 0.1)):
            e = tr["by_section"][sid]
            self.assertTrue(e["complete"])
            self.assertEqual(e["temperature_c"], 100.0)
            self.assertEqual(e["frequencies_solved_khz"], list(DEFAULT_FREQS))
            grp = sorted([c for c in primary if c["width_mm"] == w and c["thickness_mm"] == t], key=lambda c: c["frequency_khz"])
            self.assertEqual(len(e["points"]), 7)
            for pt, c in zip(e["points"], grp):
                self.assertEqual(pt["case_id"], c["case_id"])
                self.assertEqual(pt["frequency_khz"], c["frequency_khz"])
                self.assertEqual(pt["r_dc_ohm"], c["r_dc_ohm"])
                self.assertEqual(pt["r_ac_ohm"], c["r_ac_ohm"])
                self.assertEqual(pt["r_ac_over_r_dc"], c["r_ac_over_r_dc"])
                self.assertEqual(pt["f_r_symmetric_slab"], c["one_d"]["f_r_symmetric_slab"])
                self.assertEqual(pt["f_r_dowell_m1"], c["one_d"]["f_r_dowell_m1"])
            self.assertAlmostEqual(e["r_ac_over_r_dc_rel_change_low_to_high"], grp[-1]["r_ac_over_r_dc"] / grp[0]["r_ac_over_r_dc"] - 1.0, places=12)
            self.assertAlmostEqual(e["r_ac_rel_change_low_to_high"], grp[-1]["r_ac_ohm"] / grp[0]["r_ac_ohm"] - 1.0, places=12)
        # ranges
        rr = s["r_ac_over_r_dc"]
        self.assertEqual(rr["overall"], _range_pairs(primary, lambda c: c["r_ac_over_r_dc"]))
        self.assertEqual(rr["overall"]["min_case"], "w5mm_t0p1mm_f25khz_T100C")
        self.assertEqual(rr["overall"]["max_case"], "w10mm_t0p5mm_f1000khz_T100C")
        for fk in [str(int(f)) for f in DEFAULT_FREQS]:
            sub = [c for c in primary if c["frequency_khz"] == float(fk)]
            self.assertEqual(rr["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["r_ac_over_r_dc"]))
            self.assertEqual(s["r_ac_ohm"]["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["r_ac_ohm"]))
            self.assertEqual(s["r_dc_ohm"]["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["r_dc_ohm"]))
        for sid in ("w10mm_t0p5mm", "w5mm_t0p1mm"):
            sub = [c for c in primary if c["section_id"] == sid]
            self.assertEqual(rr["by_section_id"][sid], _range_pairs(sub, lambda c: c["r_ac_over_r_dc"]))
            self.assertEqual(s["r_ac_ohm"]["by_section_id"][sid], _range_pairs(sub, lambda c: c["r_ac_ohm"]))
            self.assertEqual(s["r_dc_ohm"]["by_section_id"][sid], _range_pairs(sub, lambda c: c["r_dc_ohm"]))
            self.assertAlmostEqual(s["r_dc_ohm"]["by_section_id"][sid]["min"], 0.0045320512 if sid == "w10mm_t0p5mm" else 0.045320512, places=14)
        self.assertEqual(s["r_ac_ohm"]["overall"], _range_pairs(primary, lambda c: c["r_ac_ohm"]))
        self.assertEqual(s["r_dc_ohm"]["overall"], _range_pairs(primary, lambda c: c["r_dc_ohm"]))
        # 1-D deviations re-derived
        od = s["one_d_deviation"]
        for key, od_key in (("vs_symmetric_slab", "rel_diff_vs_symmetric_slab"), ("vs_dowell_m1", "rel_diff_vs_dowell_m1")):
            self.assertEqual(od[key]["overall"], _range_pairs(primary, lambda c: c["one_d"][od_key]))
            for fk in [str(int(f)) for f in DEFAULT_FREQS]:
                self.assertEqual(
                    od[key]["by_frequency_khz"][fk],
                    _range_pairs([c for c in primary if c["frequency_khz"] == float(fk)], lambda c: c["one_d"][od_key]),
                )
            for sid in ("w10mm_t0p5mm", "w5mm_t0p1mm"):
                self.assertEqual(
                    od[key]["by_section_id"][sid],
                    _range_pairs([c for c in primary if c["section_id"] == sid], lambda c: c["one_d"][od_key]),
                )
        not_between = [c["case_id"] for c in primary if not c["one_d"]["between_1d_brackets"]]
        self.assertEqual(od["between_1d_brackets"]["count"], 14 - len(not_between))
        self.assertEqual(od["between_1d_brackets"]["total"], 14)
        self.assertEqual(od["between_1d_brackets"]["cases_not_between"], not_between)
        # mesh / checks
        nodes = [c["mesh"]["nodes"] for c in self.cases]
        elems = [c["mesh"]["elements"] for c in self.cases]
        self.assertEqual(s["mesh"], {"cases": 16, "nodes_min": min(nodes), "nodes_max": max(nodes), "elements_min": min(elems), "elements_max": max(elems)})
        self.assertGreaterEqual(s["mesh"]["nodes_min"], 7000)
        self.assertLessEqual(s["mesh"]["nodes_max"], 40000)
        self.assertLess(s["mesh"]["elements_min"], s["mesh"]["elements_max"])
        chk = s["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertEqual(chk["max_kcl_current_residual_rel"], max(c["checks"]["kcl_current_residual_rel"] for c in self.cases))
        self.assertEqual(chk["max_kcl_block_current_residual_rel"], max(c["checks"]["kcl_block_current_residual_rel"] for c in self.cases))
        self.assertEqual(chk["max_power_identity_rel"], max(c["checks"]["power_identity_rel"] for c in self.cases))
        self.assertEqual(chk["limits"], {"kcl_current_rel": 1e-5, "kcl_block_current_rel": 1e-5, "power_identity_rel": 1e-5})
        self.assertLessEqual(chk["max_kcl_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        self.assertLessEqual(chk["max_r_dc_formula_rel_err"], 1e-12)
        self.assertLessEqual(chk["max_sigma_formula_rel_err"], 1e-12)
        self.assertEqual(s["cases_recorded"], 16)
        self.assertEqual(s["cases_solved"], 16)
        self.assertEqual(s["cases_passed_checks"], 16)
        self.assertEqual(s["primary_cases_solved"], 14)
        self.assertEqual(s["primary_cases_passed_checks"], 14)
        self.assertEqual(s["mesh_noise_cases_solved"], 2)
        self.assertEqual(s["temperature_c"], 100.0)
        self.assertEqual(s["sections"], ["w10mm_t0p5mm", "w5mm_t0p1mm"])
        self.assertEqual(s["frequencies_khz"], list(DEFAULT_FREQS))
        self.assertEqual(s["skipped_cases"], [])
        self.assertEqual(s["limitations"], d["limitations"])
        self.assertGreaterEqual(len(d["limitations"]), 10)
        self.assertTrue(any("NOT_RELEASED" in lim for lim in d["limitations"]))
        self.assertTrue(any("copper_resistivity" in lim for lim in d["limitations"]))
        self.assertTrue(any("0.015 mm" in lim and "0.02 mm" in lim for lim in d["limitations"]))
        self.assertTrue(any("100 degC" in lim and "isothermal" in lim for lim in d["limitations"]))
        # the entire stored summary is reproduced by the pure summarizer from the stored cases
        summary_raw = {k: v for k, v in d["raw_cleanup"].items() if k != "files"}
        summary_raw["per_case_manifest"] = (
            "each case.raw_files lists its .fem/.ans bytes, SHA-256 and deleted flag (2 files per solved case)"
        )
        rederived = freqsweep.summarize_study(
            self.cases,
            cfg,
            v016_data=self.v016,
            v016_reference=s["v016_100c_consistency"]["reference"],
            v014_data=self.v014,
            v014_reference=s["v014_20c_trend_consistency"]["reference"],
            raw_cleanup=summary_raw,
            limitations=d["limitations"],
            skipped=[],
        )
        self.assertEqual(rederived, s)
        # and the stored status is reproduced by the pure classifier for this full, passed grid
        extra = {
            "frequency_monotonic_r_ac": bool(tr["r_ac_monotonic_increase"]["all_ok"]),
            "frequency_monotonic_r_ac_over_r_dc": bool(tr["r_ac_over_r_dc_monotonic_increase"]["all_ok"]),
            "v016_100c_reproduction_within_0p5pct": bool(
                s["v016_100c_consistency"]["all_within_0p5pct"]
                and s["v016_100c_consistency"]["mesh_noise_all_within_0p5pct"]
            ),
        }
        self.assertTrue(all(extra.values()))
        self.assertEqual(
            freqsweep.classify_study_status(self.cases, self.plan, skipped=[], live_error=None, env_available=True, extra_checks=extra),
            self.data["status"],
        )

    def test_v016_100c_reproduction_readonly(self):
        d = self.data
        self.assertIsNotNone(self.v016)
        v16 = self.v016
        self.assertEqual(v16["status"], "VERIFIED_LIVE_AC")
        v16_by_id = {c["case_id"]: c for c in v16["cases"] if c.get("solved") is True}
        v = d["summary"]["v016_100c_consistency"]
        self.assertTrue(v["available"])
        self.assertEqual(v["v016_status"], "VERIFIED_LIVE_AC")
        self.assertEqual(v["overlap_count"], 4)
        self.assertTrue(v["all_within_0p5pct"])
        self.assertEqual(v["tolerance"], 0.005)
        self.assertLessEqual(v["max_abs_rel_diff_r_ac"], 1e-9)  # identical same-mesh re-solve
        self.assertLessEqual(v["max_abs_rel_diff_ratio"], 1e-9)
        self.assertEqual(v["max_abs_rel_diff_r_ac"], 0.0)
        self.assertEqual(v["max_abs_rel_diff_ratio"], 0.0)
        self.assertEqual(v["mesh_noise_overlap_count"], 2)
        self.assertTrue(v["mesh_noise_all_within_0p5pct"])
        self.assertLessEqual(v["mesh_noise_max_abs_rel_diff_r_ac"], 1e-9)
        self.assertEqual(v["mesh_noise_max_abs_rel_diff_r_ac"], 0.0)
        sc = v["v016_settings_check"]
        for k, val in sc.items():
            if isinstance(val, bool):
                self.assertTrue(val, k)
        self.assertEqual(sc["v016_primary_temperatures_c"], [20.0, 60.0, 100.0])
        self.assertEqual(sc["v016_frequencies_khz"], [100.0, 400.0])
        self.assertEqual(sc["v016_mesh_copper_mm"], 0.02)
        self.assertEqual(sc["v016_mesh_air_mm"], 0.5)
        self.assertEqual(sc["v016_depth_m"], 1.0)
        self.assertEqual(sc["v016_current_peak_a"], 1.0)
        self.assertEqual(sc["v016_box_half_x_mm"], 15.0)
        self.assertEqual(sc["v016_box_half_y_mm"], 10.0)
        self.assertEqual(sc["v016_rho_at_100c_ohm_m"], 2.2660256e-8)
        self.assertEqual(sc["v017_rho_at_100c_ohm_m"], 2.2660256e-8)
        # v017 primary 100 degC cases at 100/400 kHz are exactly the 4 overlapping points
        c_overlap = [
            c for c in self.cases
            if c["group"] == "grid" and c["frequency_khz"] in (100.0, 400.0)
        ]
        self.assertEqual(len(c_overlap), 4)
        self.assertEqual(len(v["cases"]), 4)
        seen = set()
        for m in v["cases"]:
            key = (m["section_id"], m["frequency_khz"])
            seen.add(key)
            cand = next(c for c in c_overlap if (c["section_id"], c["frequency_khz"]) == key)
            vc = v16_by_id[m["case_id_v016"]]
            self.assertEqual(m["case_id_v017"], cand["case_id"])
            self.assertEqual(m["case_id_v016"], vc["case_id"])
            self.assertEqual(m["temperature_c"], 100.0)
            self.assertEqual(m["r_ac_v017_ohm"], cand["r_ac_ohm"])
            self.assertEqual(m["r_ac_v016_ohm"], vc["r_ac_ohm"])
            self.assertAlmostEqual(m["r_ac_v017_ohm"], m["r_ac_v016_ohm"], delta=1e-15)
            self.assertEqual(m["r_ac_over_r_dc_v017"], cand["r_ac_over_r_dc"])
            self.assertEqual(m["r_ac_over_r_dc_v016"], vc["r_ac_over_r_dc"])
            self.assertEqual(m["r_dc_v017_ohm"], cand["r_dc_ohm"])
            self.assertEqual(m["r_dc_v016_ohm"], vc["r_dc_ohm"])
            self.assertAlmostEqual(m["rel_diff_r_ac"], (m["r_ac_v017_ohm"] - m["r_ac_v016_ohm"]) / m["r_ac_v016_ohm"], places=15)
            self.assertAlmostEqual(m["rel_diff_ratio"], (m["r_ac_over_r_dc_v017"] - m["r_ac_over_r_dc_v016"]) / m["r_ac_over_r_dc_v016"], places=15)
            self.assertEqual(m["rel_diff_r_ac"], 0.0)
            self.assertEqual(m["rel_diff_ratio"], 0.0)
            self.assertEqual(m["mesh_copper_mm_v017"], 0.02)
            self.assertEqual(m["mesh_copper_mm_v016"], 0.02)
            self.assertEqual(m["mesh_nodes_v017"], vc["mesh"]["nodes"])
            self.assertEqual(m["mesh_nodes_v016"], vc["mesh"]["nodes"])
            self.assertEqual(m["mesh_elements_v017"], vc["mesh"]["elements"])
            self.assertEqual(m["mesh_elements_v016"], vc["mesh"]["elements"])
            self.assertAlmostEqual(cand["one_d"]["f_r_symmetric_slab"], vc["one_d"]["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(cand["one_d"]["f_r_dowell_m1"], vc["one_d"]["f_r_dowell_m1"], places=12)
            self.assertAlmostEqual(cand["x_ohm"], vc["x_ohm"], delta=1e-15)
        self.assertEqual(seen, {("w10mm_t0p5mm", 100.0), ("w10mm_t0p5mm", 400.0), ("w5mm_t0p1mm", 100.0), ("w5mm_t0p1mm", 400.0)})
        # mesh-noise 0.015 mm at 100 degC / 400 kHz reproduces the v016 mesh-noise cases too
        noise_cases = [c for c in self.cases if c["group"] == "mesh_noise"]
        self.assertEqual(len(noise_cases), 2)
        self.assertEqual(len(v["mesh_noise_cases"]), 2)
        mesh_seen = set()
        for m in v["mesh_noise_cases"]:
            key = (m["section_id"], m["frequency_khz"])
            mesh_seen.add(key)
            cand = next(c for c in noise_cases if (c["section_id"], c["frequency_khz"]) == key)
            vc = v16_by_id[m["case_id_v016"]]
            self.assertEqual(m["case_id_v017"], cand["case_id"])
            self.assertEqual(m["case_id_v016"], vc["case_id"])
            self.assertEqual(m["r_ac_v017_ohm"], cand["r_ac_ohm"])
            self.assertEqual(m["r_ac_v016_ohm"], vc["r_ac_ohm"])
            self.assertEqual(m["rel_diff_r_ac"], 0.0)
            self.assertEqual(m["rel_diff_ratio"], 0.0)
            self.assertAlmostEqual(m["mesh_copper_mm_v017"], 0.015, places=12)
            self.assertAlmostEqual(m["mesh_copper_mm_v016"], 0.015, places=12)
            self.assertEqual(m["mesh_nodes_v017"], vc["mesh"]["nodes"])
            self.assertEqual(m["mesh_nodes_v016"], vc["mesh"]["nodes"])
            self.assertEqual(m["mesh_elements_v017"], vc["mesh"]["elements"])
            self.assertEqual(m["mesh_elements_v016"], vc["mesh"]["elements"])
            self.assertAlmostEqual(cand["x_ohm"], vc["x_ohm"], delta=1e-15)
        self.assertEqual(mesh_seen, {("w10mm_t0p5mm", 400.0), ("w5mm_t0p1mm", 400.0)})
        # v016 has only 100/400 kHz; no other v017 frequency pretends to match v016
        self.assertEqual({m["frequency_khz"] for m in v["cases"]}, {100.0, 400.0})

    def test_v014_20c_trend_comparison_readonly(self):
        d = self.data
        self.assertIsNotNone(self.v014)
        v14 = self.v014
        self.assertEqual(v14["status"], "VERIFIED_LIVE_AC")
        self.assertEqual(v14["metadata"]["model"]["settings"]["temperature_c"], 20.0)
        self.assertEqual(v14["metadata"]["model"]["settings"]["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        v14_by_key = {
            (c["width_mm"], c["thickness_mm"], c["frequency_khz"]): c
            for c in v14["cases"]
            if c.get("solved") is True
        }
        v = d["summary"]["v014_20c_trend_consistency"]
        self.assertTrue(v["available"])
        self.assertEqual(v["v014_status"], "VERIFIED_LIVE_AC")
        self.assertEqual(v["sections_compared"], 2)
        self.assertTrue(v["sections_all_available"])
        self.assertTrue(v["trend_direction_consistent_all_sections"])
        sc = v["v014_settings_check"]
        for k, val in sc.items():
            if isinstance(val, bool):
                self.assertTrue(val, k)
        self.assertEqual(sc["v014_temperature_c"], 20.0)
        self.assertEqual(sc["v014_rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(sc["v014_mesh_copper_mm"], 0.02)
        self.assertEqual(sc["v014_mesh_air_mm"], 0.5)
        self.assertEqual(sc["v014_depth_m"], 1.0)
        self.assertEqual(sc["v014_current_peak_a"], 1.0)
        self.assertEqual(len(v["sections"]), 2)
        for sec in v["sections"]:
            w, t = sec["width_mm"], sec["thickness_mm"]
            self.assertTrue(sec["available"])
            c14_100 = v14_by_key[(w, t, 100.0)]
            c14_400 = v14_by_key[(w, t, 400.0)]
            c17_100 = next(c for c in self.cases if c["group"] == "grid" and c["width_mm"] == w and c["thickness_mm"] == t and c["frequency_khz"] == 100.0)
            c17_400 = next(c for c in self.cases if c["group"] == "grid" and c["width_mm"] == w and c["thickness_mm"] == t and c["frequency_khz"] == 400.0)
            b14, b17 = sec["v014_20c"], sec["v017_100c"]
            self.assertEqual(b14["temperature_c"], 20.0)
            self.assertEqual(b17["temperature_c"], 100.0)
            self.assertEqual(b14["case_id_100khz"], c14_100["case_id"])
            self.assertEqual(b14["case_id_400khz"], c14_400["case_id"])
            self.assertEqual(b17["case_id_100khz"], c17_100["case_id"])
            self.assertEqual(b17["case_id_400khz"], c17_400["case_id"])
            for b in (b14, b17):
                self.assertAlmostEqual(b["r_ac_ratio_400_over_100"], b["r_ac_400khz_ohm"] / b["r_ac_100khz_ohm"], places=12)
                self.assertAlmostEqual(b["r_ac_over_r_dc_ratio_400_over_100"], b["r_ac_over_r_dc_400khz"] / b["r_ac_over_r_dc_100khz"], places=12)
                self.assertAlmostEqual(b["r_ac_over_r_dc_rel_change_100_to_400khz"], b["r_ac_over_r_dc_ratio_400_over_100"] - 1.0, places=12)
                self.assertAlmostEqual(b["r_ac_rel_change_100_to_400khz"], b["r_ac_ratio_400_over_100"] - 1.0, places=12)
                self.assertAlmostEqual(b["f_r_symmetric_slab_ratio_400_over_100"], b["f_r_symmetric_slab_400khz"] / b["f_r_symmetric_slab_100khz"], places=12)
            self.assertEqual(b14["r_ac_100khz_ohm"], c14_100["r_ac_ohm"])
            self.assertEqual(b14["r_ac_400khz_ohm"], c14_400["r_ac_ohm"])
            self.assertEqual(b14["r_ac_over_r_dc_100khz"], c14_100["r_ac_over_r_dc"])
            self.assertEqual(b14["r_ac_over_r_dc_400khz"], c14_400["r_ac_over_r_dc"])
            self.assertEqual(b14["r_dc_ohm"], c14_100["r_dc_ohm"])
            self.assertEqual(b17["r_ac_100khz_ohm"], c17_100["r_ac_ohm"])
            self.assertEqual(b17["r_ac_400khz_ohm"], c17_400["r_ac_ohm"])
            self.assertEqual(b17["r_ac_over_r_dc_100khz"], c17_100["r_ac_over_r_dc"])
            self.assertEqual(b17["r_ac_over_r_dc_400khz"], c17_400["r_ac_over_r_dc"])
            self.assertEqual(b17["r_dc_ohm"], c17_100["r_dc_ohm"])
            self.assertTrue(sec["both_ratio_increase_with_frequency"])
            self.assertTrue(sec["observed_direction_same"])
            self.assertAlmostEqual(
                sec["ratio_400_over_100_relative_difference_v017_vs_v014"],
                b17["r_ac_over_r_dc_ratio_400_over_100"] / b14["r_ac_over_r_dc_ratio_400_over_100"] - 1.0,
                places=12,
            )
            self.assertAlmostEqual(
                sec["r_ac_400_over_100_relative_difference_v017_vs_v014"],
                b17["r_ac_ratio_400_over_100"] / b14["r_ac_ratio_400_over_100"] - 1.0,
                places=12,
            )
            self.assertAlmostEqual(
                sec["f_r_symmetric_slab_400_over_100_relative_difference_v017_vs_v014"],
                b17["f_r_symmetric_slab_ratio_400_over_100"] / b14["f_r_symmetric_slab_ratio_400_over_100"] - 1.0,
                places=12,
            )
            # at 100 degC the 1-D penetration ratio t/delta is smaller, so the 100 -> 400 kHz growth is weaker
            self.assertLess(b17["f_r_symmetric_slab_ratio_400_over_100"], b14["f_r_symmetric_slab_ratio_400_over_100"])
            self.assertLess(b17["r_ac_over_r_dc_ratio_400_over_100"], b14["r_ac_over_r_dc_ratio_400_over_100"])
            self.assertLess(sec["ratio_growth_difference_v017_minus_v014"], 0.0)
            # 100 degC R_dc is exactly 1.3144x the 20 degC R_dc at the same section
            self.assertAlmostEqual(b17["r_dc_ohm"] / b14["r_dc_ohm"], 1.3144, places=12)
        self.assertEqual(
            v,
            freqsweep.build_v014_trend_consistency(self.cases, v14, self.cfg) | {"reference": v["reference"]},
        )

    def test_mesh_noise_check_rederived(self):
        cfg = self.cfg
        d = self.data
        mn = d["summary"]["mesh_noise_check"]
        self.assertTrue(mn["available"])
        self.assertFalse(mn["gating"])  # information only
        self.assertEqual(mn["temperature_c"], 100.0)
        self.assertEqual(mn["frequency_khz"], 400.0)
        self.assertEqual(mn["base_mesh_copper_mm"], 0.02)
        self.assertEqual(mn["fine_mesh_copper_mm"], 0.015)
        self.assertEqual(mn["tolerance"], 0.01)
        self.assertEqual(mn["pairs_checked"], 2)
        self.assertEqual(len(mn["pairs"]), 2)
        self.assertTrue(mn["all_within_tolerance"])
        noise_cases = [c for c in self.cases if c["group"] == "mesh_noise"]
        self.assertEqual(len(noise_cases), 2)
        self.assertEqual({c["temperature_c"] for c in noise_cases}, {100.0})
        self.assertEqual({c["frequency_khz"] for c in noise_cases}, {400.0})
        self.assertEqual({round(c["mesh_copper_mm"], 12) for c in noise_cases}, {0.015})
        recomputed = freqsweep.mesh_noise_summary(self.cases, cfg)
        self.assertEqual(recomputed, mn)
        by_section = {p["section_id"]: p for p in mn["pairs"]}
        self.assertEqual(set(by_section), {"w10mm_t0p5mm", "w5mm_t0p1mm"})
        for sid, p in by_section.items():
            self.assertTrue(p["available"])
            base = self.by_id[p["base_case_id"]]
            fine = self.by_id[p["fine_case_id"]]
            self.assertEqual(base["group"], "grid")
            self.assertEqual(fine["group"], "mesh_noise")
            self.assertEqual(base["temperature_c"], 100.0)
            self.assertEqual(base["frequency_khz"], 400.0)
            self.assertEqual(base["mesh_copper_mm"], 0.02)
            self.assertAlmostEqual(fine["mesh_copper_mm"], 0.015, places=12)
            self.assertEqual(p["base_nodes"], base["mesh"]["nodes"])
            self.assertEqual(p["base_elements"], base["mesh"]["elements"])
            self.assertEqual(p["fine_nodes"], fine["mesh"]["nodes"])
            self.assertEqual(p["fine_elements"], fine["mesh"]["elements"])
            self.assertGreater(p["fine_nodes"], p["base_nodes"])
            self.assertGreater(p["fine_elements"], p["base_elements"])
            self.assertEqual(p["r_ac_base_ohm"], base["r_ac_ohm"])
            self.assertEqual(p["r_ac_fine_ohm"], fine["r_ac_ohm"])
            self.assertEqual(p["r_ac_over_r_dc_base"], base["r_ac_over_r_dc"])
            self.assertEqual(p["r_ac_over_r_dc_fine"], fine["r_ac_over_r_dc"])
            rel = abs(base["r_ac_ohm"] - fine["r_ac_ohm"]) / fine["r_ac_ohm"]
            self.assertAlmostEqual(p["relative_difference"], rel, places=15)
            self.assertAlmostEqual(p["signed_relative_difference_base_minus_fine"], (base["r_ac_ohm"] - fine["r_ac_ohm"]) / fine["r_ac_ohm"], places=15)
            self.assertGreater(p["relative_difference"], 0.0)
            self.assertLess(p["relative_difference"], 0.01)
            self.assertTrue(p["within_tolerance"])
            self.assertEqual(p["tolerance"], 0.01)
        self.assertAlmostEqual(mn["max_abs_rel_diff"], max(p["relative_difference"] for p in mn["pairs"]), places=15)
        self.assertLess(mn["max_abs_rel_diff"], 0.01)
        self.assertGreater(mn["max_abs_rel_diff"], 0.0)
        self.assertGreater(mn["max_abs_rel_diff"], min(p["relative_difference"] for p in mn["pairs"]))
        self.assertIn("mesh-noise", d["status_rationale"])
        for lim in d["limitations"]:
            if "mesh" in lim.lower() and "0.015" in lim:
                self.assertIn("NOT bounded per case", lim)

    def test_cleanup_manifest_and_temp_dir_removed(self):
        d = self.data
        raw = d["raw_cleanup"]
        self.assertEqual(raw["file_count"], 32)  # 16 solved cases x (.fem + .ans)
        self.assertEqual(len(raw["files"]), 32)
        self.assertEqual(sum(f["bytes"] for f in raw["files"]), raw["total_bytes"])
        self.assertGreater(raw["total_bytes"], 10_000_000)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        self.assertEqual(raw["temp_root"], r"D:\Temp\19863\opencode\femm_ac_freq100c_tmp")
        self.assertEqual(
            raw["run_dir"].replace("\\", "/").rsplit("/", 1)[0],
            raw["temp_root"].replace("\\", "/").rstrip("/"),
        )
        names = [f["name"] for f in raw["files"]]
        self.assertEqual(len(set(names)), 32)
        manifest = {f["name"]: f for f in raw["files"]}
        self.assertEqual({Path(n).suffix for n in names}, {".fem", ".ans"})
        self.assertEqual(sum(1 for n in names if n.endswith(".fem")), 16)
        self.assertEqual(sum(1 for n in names if n.endswith(".ans")), 16)
        for f in raw["files"]:
            self.assertGreater(f["bytes"], 0, f["name"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["name"])
            self.assertTrue(f["deleted"], f["name"])
        for c in self.cases:
            cid = c["case_id"]
            self.assertEqual({f["name"] for f in c["raw_files"]}, {f"{cid}.fem", f"{cid}.ans"})
            for f in c["raw_files"]:
                self.assertEqual(f, manifest[f["name"]])
                self.assertTrue(f["deleted"])
        self.assertEqual(sum(sum(f["bytes"] for f in c["raw_files"]) for c in self.cases), raw["total_bytes"])
        # directory and run dir must be gone now
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertFalse(Path(raw["temp_root"]).exists())
        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        # compact outputs
        self.assertLess(STUDY_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertGreater(STUDY_JSON.stat().st_size, 10_000)
        self.assertLess(STUDY_MD.stat().st_size, MAX_MD_BYTES)
        self.assertGreater(STUDY_MD.stat().st_size, 5_000)
        aw = d["artifacts_written"]
        self.assertEqual(aw["json"].replace("\\", "/").rsplit("/", 1)[-1], "freq_sweep_100c_v017.json")
        self.assertEqual(aw["md"].replace("\\", "/").rsplit("/", 1)[-1], "freq_sweep_100c_v017.md")

    def test_markdown_matches_json(self):
        md = STUDY_MD.read_text(encoding="utf-8")
        d = self.data
        s = d["summary"]
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("freq_sweep_100c_v017.json", md)
        self.assertIn("freq_sweep_100c_v017，L2", md)
        for c in self.cases:
            self.assertIn(c["case_id"], md)
        self.assertIn("rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))", md)
        self.assertIn("| 100 | 1.314400 |", md)
        self.assertIn("2.2660256000e-08", md)
        self.assertIn("44.1301", md)
        self.assertIn("all_ok=True", md)
        self.assertIn("12/12", md)
        self.assertIn("25→50 kHz", md)
        self.assertIn("800→1000 kHz", md)
        raw = d["raw_cleanup"]
        self.assertIn(str(raw["total_bytes"]), md)
        self.assertIn(f"{raw['file_count']} 个 .fem/.ans", md)
        self.assertIn(f"全部删除：`{raw['all_deleted']}`", md)
        self.assertIn(f"临时根目录已删除：`{raw['temp_root_removed']}`", md)
        self.assertIn(f"全部在容差内：{s['mesh_noise_check']['all_within_tolerance']}", md)
        self.assertIn("unchanged=True", md)
        self.assertIn("重叠主网格 case：4 个", md)
        self.assertIn("趋势方向一致：True", md)
        for m in s["v016_100c_consistency"]["cases"]:
            self.assertIn(m["case_id_v016"], md)
        for m in s["v016_100c_consistency"]["mesh_noise_cases"]:
            self.assertIn(m["case_id_v016"], md)
        for sec in s["v014_20c_trend_consistency"]["sections"]:
            self.assertIn(sec["v014_20c"]["case_id_100khz"], md)
            self.assertIn(sec["v014_20c"]["case_id_400khz"], md)
        self.assertIn("未落在区间内的 case", md)
        for lim in d["limitations"]:
            self.assertIn(lim, md)
        # every markdown table block has a consistent column count and a separator row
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


# ---------------------------------------------------------------------------
# Opt-in real FEMM test (skipped by default; never writes artifacts/)
# ---------------------------------------------------------------------------


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_FREQ_SWEEP_100C_V017") == "1",
    "set PMDOS_RUN_FEMM_AC_FREQ_SWEEP_100C_V017=1 to run two real FEMM 100 degC AC frequency cases (100 vs 400 kHz)",
)
class TestFreqSweepLiveOptIn(unittest.TestCase):
    def test_real_femm_two_frequencies_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = freqsweep.DEFAULT_TEMP_ROOT
        base.mkdir(parents=True, exist_ok=True)
        run_tmp = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        before = (
            {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        )
        try:
            cfg = freqsweep.FreqSweepStudyConfig(
                sections_mm=((5.0, 0.1),),
                frequencies_khz=(100.0, 400.0),
                run_mesh_noise=False,
                time_budget_s=None,
            )
            res = freqsweep.run_freq_sweep_study(
                cfg,
                out_path=run_tmp / "unused.json",
                md_path=run_tmp / "unused.md",
                temp_root=run_tmp,
                write_artifacts=False,
            )
            self.assertEqual(res["status"], freqsweep.STATUS_VERIFIED, res.get("errors"))
            self.assertEqual(res["errors"], [])
            self.assertEqual(len(res["cases"]), 2)
            c100, c400 = res["cases"]
            self.assertEqual(c100["case_id"], "w5mm_t0p1mm_f100khz_T100C")
            self.assertEqual(c400["case_id"], "w5mm_t0p1mm_f400khz_T100C")
            self.assertTrue(c100["solved"] and c400["solved"])
            self.assertTrue(c100["checks"]["passed"] and c400["checks"]["passed"])
            self.assertAlmostEqual(c100["rho_ohm_m"], copper_resistivity(100.0), places=20)
            self.assertAlmostEqual(c100["r_dc_ohm"] / (COPPER_RHO_20_OHM_M / (0.005 * 0.0001)), 1.3144, places=12)
            self.assertGreater(c400["r_ac_ohm"], c100["r_ac_ohm"])
            self.assertGreater(c400["r_ac_over_r_dc"], c100["r_ac_over_r_dc"])
            self.assertGreaterEqual(c100["r_ac_over_r_dc"], 1.0)
            self.assertGreater(c100["mesh"]["nodes"], 1000)
            self.assertEqual(res["raw_cleanup"]["file_count"], 4)
            self.assertGreater(res["raw_cleanup"]["total_bytes"], 1000)
            self.assertTrue(res["raw_cleanup"]["all_deleted"])
            self.assertTrue(res["raw_cleanup"]["completed"])
            self.assertFalse(Path(res["raw_cleanup"]["run_dir"]).exists())
            self.assertFalse(run_tmp.exists())
            self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
            after = (
                {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
            )
            self.assertEqual(before, after)  # opt-in live test never touches artifacts/
        finally:
            shutil.rmtree(run_tmp, ignore_errors=True)
            if base.exists() and not any(base.iterdir()):
                base.rmdir()  # do not leave the shared 100 degC temp root behind as an empty directory


if __name__ == "__main__":
    unittest.main()
