"""Offline-first tests for the real-FEMM 2-D AC two-foil convergence + air-mesh study (V0.1.6).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_two_foil_convergence_v016.py``:
    config validation, plan order / run ids / air-box & air-mesh placement, V0.1.5-compatible
    spec derivation, per-foil gating arithmetic from complex V/I (including non-real current
    phasors and block-current / power / R_ac/R_dc / symmetry failures), run record assembly
    and plan-vs-solver identity mismatch rejection, failed-run records, copper-series
    convergence analysis (4 levels at 400 kHz, 3 levels at 100 kHz, order independence,
    threshold flip, mesh-growth gate, insufficient/failed levels), air-mesh and wide-box
    sensitivity, V0.1.5 reproducibility check (including exclusion of the 1.0 m depth case
    that shares mesh/box with the fine level), Maxwell read-only comparison, 1-D reference
    helper, validation checks, VERIFIED/PARTIAL/FAILED/UNVERIFIED classification, markdown
    rendering (table layout + pipe escaping);
  * read-only re-derivation of ``two_foil_convergence_v016.json`` / ``.md`` when present:
    9 real runs, complex V/I -> R_ac/X, per-run checks, totals, copper level nodes/elements,
    finest-two changes / mesh-growth / convergence verdicts, air-mesh + wide-box sensitivity,
    V0.1.5 overlap reproducibility (artifact untouched), Maxwell 3-D comparison values,
    1-D references, raw cleanup manifest (18 files hashed and deleted, dirs absent),
    compact size limits and markdown/JSON consistency.
Opt-in live run:
  * set ``PMDOS_RUN_FEMM_TWO_FOIL_CONV=1`` to execute the real 9-run study in a temporary
    directory with write_artifacts=False (never touches artifacts/).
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

from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_two_foil_convergence_v016"
_SPEC = importlib.util.spec_from_file_location(
    _MOD_NAME, ROOT / "scripts" / "run_femm_ac_two_foil_convergence_v016.py"
)
assert _SPEC is not None and _SPEC.loader is not None
v016 = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = v016
_SPEC.loader.exec_module(v016)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
ART_JSON = ARTIFACT_DIR / "two_foil_convergence_v016.json"
ART_MD = ARTIFACT_DIR / "two_foil_convergence_v016.md"
V015_JSON = ARTIFACT_DIR / "two_foil_proximity_v015.json"
V015_MD = ARTIFACT_DIR / "two_foil_proximity_v015.md"
MAXWELL_SRC = ROOT / "artifacts" / "maxwell_v012" / "maxwell_3d_two_foils.json"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 250 * 1024
MAX_MD_BYTES = 64 * 1024

SPEC = v016.two_foil.TwoFoilSpec()
R_DC = SPEC.r_dc_per_foil_ohm  # 1.3792e-4 ohm
CFG = v016.TwoFoilConvergenceConfig()


# ---------------------------------------------------------------------------
# Synthetic helpers (pure logic only; never presented as FEMM data)
# ---------------------------------------------------------------------------

R_400K = {0.035: 0.558050e-3, 0.025: 0.555399e-3, 0.015: 0.553861e-3, 0.010: 0.553461e-3}
R_100K = {0.025: 0.265658e-3, 0.015: 0.265500e-3, 0.010: 0.265477e-3}
NODES_400K = {0.035: 10219, 0.025: 15442, 0.015: 32600, 0.010: 66314}
ELEMS_400K = {0.035: 20182, 0.025: 30628, 0.015: 64944, 0.010: 132375}
R_AIR025 = 0.553655e-3
R_WIDE = 0.555757e-3


def _plan_by_key(*, copper=0.010, air=0.50, box=(30.0, 20.0)):
    for e in v016.build_plan(CFG):
        if (
            abs(e["mesh_copper_mm"] - copper) < 1e-12
            and abs(e["mesh_air_mm"] - air) < 1e-12
            and abs(e["air_box_mm"][0] - box[0]) < 1e-9
            and abs(e["air_box_mm"][1] - box[1]) < 1e-9
        ):
            return e
    raise KeyError((copper, air, box))


def _synthetic_rec(
    entry: dict,
    r_mean: float,
    *,
    x_ohm: float = 0.0017,
    nodes: int = 1000,
    elements: int = 2000,
    p_rel: float = 0.0,
    block_res: float = 0.0,
    r2_factor: float = 1.0,
    current: complex | None = None,
    r_dc_case: float | None = None,
) -> dict:
    """V0.1.5-format simulate_two_foil_case()-like record with complex V/I and block integrals."""
    depth = float(entry["depth_m"])
    r_dc = SPEC.rho_ohm_m * depth / (SPEC.width_m * SPEC.thickness_m) if r_dc_case is None else r_dc_case
    r1 = float(r_mean)
    r2 = float(r_mean) * float(r2_factor)
    i1 = 1.0 + 0.0j if current is None else complex(current)
    i2 = -i1
    z1 = complex(r1, x_ohm)
    z2 = complex(r2, x_ohm)
    v1 = z1 * i1
    v2 = z2 * i2
    p1 = abs(0.5 * (v1 * i1.conjugate()).real) * (1.0 + p_rel)
    p2 = abs(0.5 * (v2 * i2.conjugate()).real) * (1.0 + p_rel)

    def foil(i_pres: float, cur: complex, volts: complex, p_block: float) -> dict:
        return {
            "prescribed_current_peak_a": float(i_pres),
            "current": {"re": cur.real, "im": cur.imag},
            "voltage": {"re": volts.real, "im": volts.imag},
            "flux_linkage": {"re": 1e-9 * cur.real, "im": 1e-9 * cur.imag},
            "impedance": {"re_ohm": (volts / cur).real, "im_ohm": (volts / cur).imag},
            "losses": {
                "resistive_loss_block_integral_w": float(p_block),
                "expected_power_from_circuit_w": float(0.5 * (volts * cur.conjugate()).real),
                "total_current_block_integral": {
                    "re": float(i_pres) * (1.0 - block_res),
                    "im": 0.0,
                },
            },
        }

    return {
        "case_id": entry["run_id"],
        "frequency_hz": float(entry["frequency_hz"]),
        "depth_m": depth,
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
        "mesh_air_mm": float(entry["mesh_air_mm"]),
        "air_box_mm": [float(entry["air_box_mm"][0]), float(entry["air_box_mm"][1])],
        "mesh": {"nodes": int(nodes), "elements": int(elements)},
        "circuits": {
            "foil_1": foil(+1.0, i1, v1, p1),
            "foil_2": foil(-1.0, i2, v2, p2),
        },
        "timings_s": {"setup": 0.1, "solve": 1.0, "total": 1.2},
        "_r_dc_for_test": r_dc,
    }


def _make_run(entry: dict, r_mean: float, *, nodes: int, elements: int, **kwargs) -> dict:
    rec = _synthetic_rec(entry, r_mean, nodes=nodes, elements=elements, **kwargs)
    spec = v016.spec_for_entry(CFG, entry)
    return v016.build_run_record(entry, rec, spec)


def _synthetic_full_runs() -> list[dict]:
    runs: list[dict] = []
    for cu in CFG.copper_levels_400khz_mm:
        e = _plan_by_key(copper=cu, air=0.50, box=(30.0, 20.0))
        runs.append(_make_run(e, R_400K[cu], nodes=NODES_400K[cu], elements=ELEMS_400K[cu], x_ohm=0.0017))
    e_air = _plan_by_key(copper=0.010, air=0.25, box=(30.0, 20.0))
    runs.append(_make_run(e_air, R_AIR025, nodes=72564, elements=144733, x_ohm=0.001703))
    for cu in CFG.copper_levels_100khz_mm:
        e = next(
            p
            for p in v016.build_plan(CFG)
            if p["group"] == "copper_100khz" and abs(p["mesh_copper_mm"] - cu) < 1e-12
        )
        nodes = {0.025: 15442, 0.015: 32600, 0.010: 66314}[cu]
        elems = {0.025: 30628, 0.015: 64944, 0.010: 132375}[cu]
        runs.append(_make_run(e, R_100K[cu], nodes=nodes, elements=elems, x_ohm=0.000556))
    e_wide = _plan_by_key(copper=0.010, air=0.50, box=(60.0, 40.0))
    runs.append(_make_run(e_wide, R_WIDE, nodes=72827, elements=145260, x_ohm=0.0017067))
    return runs


def _v015_case(cid, freq_hz, cu_mm, depth_m, r_mean, x_ohm, nodes, elements, *, air_mm=0.5, box=(30.0, 20.0)):
    return {
        "case_id": cid,
        "frequency_hz": freq_hz,
        "depth_m": depth_m,
        "mesh_copper_mm": cu_mm,
        "mesh_air_mm": air_mm,
        "air_box_mm": [float(box[0]), float(box[1])],
        "mesh": {"nodes": nodes, "elements": elements},
        "circuits": {
            "foil_1": {"impedance": {"re_ohm": float(r_mean), "im_ohm": float(x_ohm)}},
            "foil_2": {"impedance": {"re_ohm": float(r_mean), "im_ohm": float(x_ohm)}},
        },
    }


def _synthetic_v015_doc(runs: list[dict] | None = None) -> dict:
    """Fixed synthetic V0.1.5-format reference document (independent of which V0.1.6 runs exist)."""
    del runs  # the reference baseline is fixed so perturbation tests keep the same comparison values
    wide = 0.556193e-3
    cases = [
        _v015_case("ac_400khz_coarse", 400e3, 0.025, 0.02, R_400K[0.025], 0.0017, 15442, 30628),
        _v015_case("ac_400khz_fine", 400e3, 0.015, 0.02, R_400K[0.015], 0.0017, 32600, 64944),
        _v015_case("ac_100khz_fine", 100e3, 0.015, 0.02, R_100K[0.015], 0.000556, 32600, 64944),
        # V0.1.5 wide box at 0.015 mm (for extract_v015_reference; not part of the V0.1.6 plan)
        _v015_case("ac_400khz_widebox_fine", 400e3, 0.015, 0.02, wide, 0.0017, 39319, 78244, box=(60.0, 40.0)),
        # decoy: the 1.0 m depth check shares (400 kHz, 0.015 mm, air 0.5, 30x20 box) with the fine case
        _v015_case("ac_400khz_depth1m_fine", 400e3, 0.015, 1.0, 50.0 * R_400K[0.015], 50.0 * 0.0017, 32600, 64944),
    ]
    return {"record_id": "femm_ac_two_foil_proximity_v015", "status": "VERIFIED_LIVE_AC_2D_TWO_FOIL", "cases": cases}


def _synthetic_maxwell_extract() -> dict:
    return {
        "benchmark_id": "model_B_two_parallel_foils",
        "status": "VERIFIED_LIVE",
        "by_frequency": {
            100e3: {
                "r_ac_per_foil_ohm": 0.0002616395201,
                "r_dc_per_foil_ohm": 0.00013793103448275863,
                "r_ac_over_r_dc_per_foil": 1.8968865207249999,
            },
            400e3: {
                "r_ac_per_foil_ohm": 0.0005769535579,
                "r_dc_per_foil_ohm": 0.00013793103448275863,
                "r_ac_over_r_dc_per_foil": 4.182913294775,
            },
        },
    }


def _checks_and_status(runs, *, skipped=(), copper_series=None, air=None, wide=None, repro=None, cleanup=True, env=True, session_error=None, cfg=CFG):
    plan = v016.build_plan(cfg)
    if copper_series is None:
        copper_series = {
            "400_khz": v016.analyze_copper_series(
                runs, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=cfg.copper_levels_400khz_mm
            )
        }
        if cfg.run_100khz_series:
            copper_series["100_khz"] = v016.analyze_copper_series(
                runs, frequency_hz=100e3, group="copper_100khz", planned_levels_mm=cfg.copper_levels_100khz_mm
            )
    if air is None:
        air = v016.analyze_air_mesh_sensitivity(runs, cfg)
    if wide is None:
        wide = v016.analyze_wide_box_sensitivity(runs, cfg)
    if repro is None:
        repro = v016.analyze_reproducibility(runs, _synthetic_v015_doc(runs))
    checks = v016.build_validation_checks(
        cfg=cfg,
        plan=plan,
        runs=runs,
        skipped_runs=skipped,
        copper_series=copper_series,
        air_mesh=air,
        wide_box=wide,
        reproducibility=repro,
        cleanup_complete=cleanup,
        env_available=env,
    )
    status = v016.classify_study_status(
        env_available=env,
        session_error=session_error,
        runs=runs,
        skipped_runs=skipped,
        required_run_ids=[e["run_id"] for e in plan if e["required"]],
        optional_run_ids=[e["run_id"] for e in plan if not e["required"]],
        copper_series=copper_series,
        air_mesh_sensitivity=air,
        wide_box_sensitivity=wide,
        reproducibility=repro,
        cleanup_complete=cleanup,
    )
    return checks, status, copper_series, air, wide, repro


def _synthetic_result():
    """Complete inline result dict (not FEMM data) to exercise validation checks + markdown rendering."""
    runs = _synthetic_full_runs()
    checks, status, copper_series, air, wide, repro = _checks_and_status(runs)
    cfg = CFG
    base = v016.two_foil.TwoFoilSpec()
    files = []
    for r in runs:
        for ext in (".fem", ".ans"):
            files.append(
                {
                    "relative_path": f"{r['run_id']}{ext}",
                    "bytes": 1000 + len(r["run_id"]),
                    "sha256": hashlib.sha256(f"{r['run_id']}{ext}".encode()).hexdigest(),
                    "deleted": True,
                }
            )
    total = sum(f["bytes"] for f in files)
    result = {
        "schema_version": "1.0",
        "record_id": v016.RECORD_ID,
        "kind": v016.KIND,
        "tier_tags": list(v016.TIER_TAGS),
        "hardware_release_status": "NOT_RELEASED",
        "status": status,
        "status_meaning": {v016.STATUS_VERIFIED: "unit-test", v016.STATUS_PARTIAL: "unit-test", v016.STATUS_FAILED: "unit-test", v016.STATUS_UNVERIFIED: "unit-test"},
        "status_rationale": "UNIT-TEST rationale with pipe | detail",
        "timestamps_utc": {"started": "2026-01-01T00:00:00+00:00", "finished": "2026-01-01T00:00:10+00:00", "elapsed_s": 10.0},
        "solver": {"name": "fake solver", "pyfemm_version": None, "femm_environment": {"available": True}},
        "source_artifacts_read_only": {
            "v015_two_foil_json": {
                "path": "artifacts/x.json",
                "exists": True,
                "sha256_before": "a" * 64,
                "sha256_after": "a" * 64,
                "unchanged": True,
            }
        },
        "model": {
            "spec": v016.asdict(base),
            "derived": {
                "sigma_s_per_m": base.sigma_s_per_m,
                "sigma_ms_per_m": base.sigma_ms_per_m,
                "r_dc_per_foil_ohm": base.r_dc_per_foil_ohm,
                "r_dc_total_two_foils_ohm": base.r_dc_total_ohm,
                "foil_center_y_mm": base.foil_center_y_m * 1e3,
                "center_to_center_mm": base.center_to_center_m * 1e3,
            },
            "study_settings": cfg.to_metadata(),
            "convergence_criterion": {
                "threshold_rel": cfg.convergence_tol_rel,
                "min_levels": cfg.min_levels,
                "air_mesh_tolerance_rel": cfg.air_mesh_tol_rel,
                "box_sensitivity_tolerance_rel": cfg.box_tol_rel,
                "reproducibility_tolerance_rel": cfg.repro_tol_rel,
            },
        },
        "plan": {
            "planned_run_count": len(v016.build_plan(cfg)),
            "planned_runs": v016.build_plan(cfg),
            "time_budget_s": cfg.time_budget_s,
        },
        "runs": runs,
        "skipped_runs": [],
        "errors": [{"stage": "analyze", "run_id": None, "exception_type": "RuntimeError", "message": "fake error | detail"}],
        "copper_mesh_convergence": copper_series,
        "air_mesh_sensitivity": air,
        "wide_box_sensitivity": wide,
        "reproducibility_vs_v015": repro,
        "v015_reference": v016.extract_v015_reference(_synthetic_v015_doc(runs)),
        "maxwell_3d_comparison": {
            **v016.compare_femm_finest_to_maxwell(runs, _synthetic_maxwell_extract()),
            "source_sha256": "b" * 64,
            "source_path": "artifacts/maxwell_v012/maxwell_3d_two_foils.json",
        },
        "one_d_references": v016.one_d_reference_block(convergence_400=copper_series["400_khz"], convergence_100=copper_series.get("100_khz")),
        "validation_checks": checks,
        "limitations": ["limit | one"],
        "raw_cleanup": {
            "policy": "fake",
            "temp_root": "T",
            "run_dir": "R",
            "preexisting_entries_before_run": [],
            "files": files,
            "file_count": len(files),
            "total_bytes": total,
            "all_deleted": True,
            "run_dir_exists_after_cleanup": False,
            "tmp_root_removed": True,
            "tmp_root_exists_after_cleanup": False,
            "status": "deleted_after_hash_manifest",
            "completed": True,
        },
        "artifacts_written": {"json": None, "md": None},
        "timings_s": {"lock_wait_including_session_open_s": 0.0, "cases_phase_s": 1.0, "live_phase_s": 1.0, "total_s": 1.0},
    }
    return result


# ---------------------------------------------------------------------------
# Pure tests: config, plan, spec
# ---------------------------------------------------------------------------


class TestConfigAndPlan(unittest.TestCase):
    def test_default_config_and_plan(self):
        cfg = v016.TwoFoilConvergenceConfig()
        self.assertEqual(cfg.copper_levels_400khz_mm, (0.035, 0.025, 0.015, 0.010))
        self.assertEqual(cfg.copper_levels_100khz_mm, (0.025, 0.015, 0.010))
        self.assertEqual(cfg.air_mesh_baseline_mm, 0.50)
        self.assertEqual(cfg.air_mesh_fine_mm, 0.25)
        self.assertEqual(cfg.wide_box_full_mm, (60.0, 40.0))
        self.assertEqual(cfg.depth_m, 0.02)
        self.assertEqual(cfg.convergence_tol_rel, 0.01)
        self.assertEqual(cfg.min_levels, 3)
        self.assertEqual(cfg.time_budget_s, 240.0)
        self.assertAlmostEqual(cfg.resolved_air_mesh_check_copper_mm, 0.010, places=12)
        plan = v016.build_plan(cfg)
        self.assertEqual(len(plan), 9)
        self.assertEqual(
            [p["group"] for p in plan],
            ["copper_400khz"] * 4 + ["air_mesh_400khz"] + ["copper_100khz"] * 3 + ["wide_box_400khz"],
        )
        self.assertEqual([p["required"] for p in plan], [True] * 5 + [False] * 4)
        self.assertEqual([p["mesh_copper_mm"] for p in plan[:4]], [0.035, 0.025, 0.015, 0.010])
        self.assertEqual([p["mesh_air_mm"] for p in plan[:4]], [0.50] * 4)
        self.assertEqual([p["air_box_mm"] for p in plan[:4]], [[30.0, 20.0]] * 4)
        air = plan[4]
        self.assertEqual((air["group"], air["role"], air["mesh_copper_mm"], air["mesh_air_mm"]), ("air_mesh_400khz", "air_mesh_check", 0.010, 0.25))
        self.assertEqual(air["air_box_mm"], [30.0, 20.0])
        k100 = plan[5:8]
        self.assertEqual([p["frequency_hz"] for p in k100], [100e3] * 3)
        self.assertEqual([p["mesh_copper_mm"] for p in k100], [0.025, 0.015, 0.010])
        wide = plan[8]
        self.assertEqual((wide["group"], wide["role"], wide["frequency_hz"], wide["mesh_copper_mm"], wide["mesh_air_mm"]), ("wide_box_400khz", "wide_box_check", 400e3, 0.010, 0.50))
        self.assertEqual(wide["air_box_mm"], [60.0, 40.0])
        self.assertAlmostEqual(wide["box_half_x_m"], 30e-3, places=15)
        self.assertAlmostEqual(wide["box_half_y_m"], 20e-3, places=15)
        ids = [p["run_id"] for p in plan]
        self.assertEqual(len(set(ids)), 9)
        for rid in ids:
            self.assertEqual(v016._safe_tag(rid), rid)
            self.assertTrue(rid.isascii())
        self.assertEqual(ids[3], "f400khz_cu0p010mm_air0p500mm_box30x20mm")
        self.assertEqual(ids[4], "f400khz_cu0p010mm_air0p250mm_box30x20mm")
        self.assertEqual(ids[8], "f400khz_cu0p010mm_air0p500mm_box60x40mm")
        self.assertEqual(v016.mesh_tag(0.010), "0p010")
        self.assertEqual(len(cfg.to_metadata()["copper_levels_400khz_mm"]), 4)

    def test_optional_switches(self):
        no100 = v016.TwoFoilConvergenceConfig(run_100khz_series=False)
        plan = v016.build_plan(no100)
        self.assertEqual(len(plan), 6)
        self.assertFalse(any(p["group"] == "copper_100khz" for p in plan))
        nowide = v016.TwoFoilConvergenceConfig(run_wide_box_check=False)
        plan2 = v016.build_plan(nowide)
        self.assertEqual(len(plan2), 8)
        self.assertFalse(any(p["group"] == "wide_box_400khz" for p in plan2))
        minimal = v016.build_plan(v016.TwoFoilConvergenceConfig(run_100khz_series=False, run_wide_box_check=False))
        self.assertEqual(len(minimal), 5)
        self.assertTrue(all(p["required"] for p in minimal))
        self.assertIsNone(v016.TwoFoilConvergenceConfig(time_budget_s=None).time_budget_s)
        self.assertEqual(v016.build_plan(v016.TwoFoilConvergenceConfig(air_mesh_check_copper_mm=0.015))[4]["mesh_copper_mm"], 0.015)

    def test_config_validation_rejects_bad_inputs(self):
        bad_kwargs = [
            {"copper_levels_400khz_mm": (0.025, 0.015)},
            {"copper_levels_400khz_mm": (0.015, 0.025, 0.010)},
            {"copper_levels_400khz_mm": (0.035, 0.035, 0.010)},
            {"copper_levels_400khz_mm": (0.6, 0.025, 0.010)},
            {"copper_levels_400khz_mm": (0.035, 0.0, 0.010)},
            {"copper_levels_100khz_mm": (0.025, 0.015)},
            {"air_mesh_baseline_mm": 0.25, "air_mesh_fine_mm": 0.50},
            {"air_mesh_fine_mm": 0.0},
            {"air_mesh_check_copper_mm": 0.020},
            {"wide_box_full_mm": (20.0, 40.0)},
            {"wide_box_full_mm": (60.0,)},
            {"depth_m": 1.0},
            {"frequency_400khz_hz": 300e3},
            {"frequency_100khz_hz": 50e3},
            {"convergence_tol_rel": 0.0},
            {"convergence_tol_rel": 1.0},
            {"air_mesh_tol_rel": -0.1},
            {"box_tol_rel": 1.5},
            {"repro_tol_rel": 0.0},
            {"min_levels": 2},
            {"min_levels": 5},
            {"time_budget_s": 0.0},
            {"time_budget_s": float("inf")},
            {"run_100khz_series": 1},
            {"air_mesh_baseline_mm": 20.0},
        ]
        for kw in bad_kwargs:
            with self.subTest(kw=kw):
                with self.assertRaises(ValueError):
                    v016.TwoFoilConvergenceConfig(**kw)

    def test_spec_for_entry_matches_v015_geometry_and_material(self):
        for entry in v016.build_plan(CFG):
            spec = v016.spec_for_entry(CFG, entry)
            self.assertAlmostEqual(spec.width_m, SPEC.width_m, places=15)
            self.assertAlmostEqual(spec.thickness_m, SPEC.thickness_m, places=15)
            self.assertAlmostEqual(spec.gap_m, SPEC.gap_m, places=15)
            self.assertAlmostEqual(spec.depth_m, 0.02, places=15)
            self.assertAlmostEqual(spec.rho_ohm_m, 1.724e-8, places=18)
            self.assertAlmostEqual(spec.current_peak_a, 1.0, places=15)
            self.assertAlmostEqual(spec.mu_r, 1.0, places=15)
            self.assertAlmostEqual(spec.mesh_air_m, entry["mesh_air_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(spec.sigma_ms_per_m, 1.0 / 1.724e-8 / 1e6, places=9)
            self.assertAlmostEqual(spec.r_dc_per_foil_ohm, R_DC, places=15)
            self.assertEqual(spec.foil_1_circuit, "foil_1")
            self.assertEqual(spec.foil_2_circuit, "foil_2")
            self.assertEqual(spec.rho_ohm_m, 1.724e-8)


# ---------------------------------------------------------------------------
# Pure tests: gating, run record, failures
# ---------------------------------------------------------------------------


class TestGatingAndRunRecord(unittest.TestCase):
    def test_build_run_record_from_synthetic_v015_format(self):
        entry = _plan_by_key(copper=0.015, air=0.50, box=(30.0, 20.0))
        spec = v016.spec_for_entry(CFG, entry)
        rec = _synthetic_rec(entry, R_400K[0.015], nodes=32600, elements=64944)
        run = v016.build_run_record(entry, rec, spec)
        self.assertTrue(run["solved"])
        self.assertTrue(run["checks"]["passed"])
        self.assertIsNone(run["error"])
        self.assertEqual(run["mesh"], {"nodes": 32600, "elements": 64944})
        self.assertEqual(run["air_box_mm"], [30.0, 20.0])
        self.assertEqual(run["mesh_copper_mm"], 0.015)
        self.assertEqual(run["mesh_air_mm"], 0.5)
        f1, f2 = run["foils"]["foil_1"], run["foils"]["foil_2"]
        self.assertAlmostEqual(f1["prescribed_current_peak_a"], 1.0)
        self.assertAlmostEqual(f2["prescribed_current_peak_a"], -1.0)
        self.assertAlmostEqual(f1["r_ac_ohm"], R_400K[0.015], places=15)
        self.assertAlmostEqual(f2["r_ac_ohm"], R_400K[0.015], places=15)
        self.assertAlmostEqual(f1["x_ohm"], 0.0017, places=15)
        self.assertAlmostEqual(f1["r_ac_over_r_dc"], R_400K[0.015] / R_DC, places=12)
        for cname in ("foil_1", "foil_2"):
            foil = run["foils"][cname]
            self.assertTrue(all(foil["flags"].values()), cname)
            self.assertLess(foil["current_residual_rel"], 1e-12)
            self.assertLess(foil["block_current_residual_rel"], 1e-12)
            self.assertLess(foil["power_identity_rel"], 1e-12)
        tot = run["totals"]
        self.assertAlmostEqual(tot["r_dc_per_foil_ohm"], R_DC, places=15)
        self.assertAlmostEqual(tot["r_ac_mean_per_foil_ohm"], R_400K[0.015], places=15)
        self.assertAlmostEqual(tot["r_ac_total_series_ohm"], 2 * R_400K[0.015], places=15)
        self.assertAlmostEqual(tot["r_ac_over_r_dc_mean_per_foil"], R_400K[0.015] / R_DC, places=12)
        self.assertAlmostEqual(tot["x_mean_per_foil_ohm"], 0.0017, places=15)
        self.assertAlmostEqual(tot["p_block_total_w"], R_400K[0.015], places=15)
        self.assertAlmostEqual(tot["p_circuit_total_w"], R_400K[0.015], places=15)
        self.assertLess(tot["power_identity_total_rel"], 1e-12)
        self.assertLess(tot["foil_resistance_asymmetry_rel"], 1e-12)
        self.assertAlmostEqual(tot["net_circuit_current_sum"]["re"], 0.0, places=12)
        self.assertEqual(run["timings_s"], {"setup": 0.1, "solve": 1.0, "total": 1.2})
        self.assertTrue(v016.is_valid_run(run))
        self.assertTrue(v016.is_valid_run(run))  # pure / idempotent

    def test_non_real_current_phasor_uses_complex_v_over_i(self):
        entry = _plan_by_key(copper=0.025, air=0.50, box=(30.0, 20.0))
        spec = v016.spec_for_entry(CFG, entry)
        r_true, x_true = 0.5e-3, 0.3e-3
        cur = complex(0.6, 0.8)  # |I| = 1 but not aligned with Re axis
        rec = _synthetic_rec(entry, r_true, x_ohm=x_true, current=cur, p_rel=0.0)
        run = v016.build_run_record(entry, rec, spec)
        # voltage is not aligned with current; Re(V) alone would be wrong
        self.assertNotAlmostEqual(run["foils"]["foil_1"]["voltage"]["re"], r_true, places=6)
        self.assertAlmostEqual(run["foils"]["foil_1"]["r_ac_ohm"], r_true, places=15)
        self.assertAlmostEqual(run["foils"]["foil_1"]["x_ohm"], x_true, places=15)
        self.assertAlmostEqual(run["foils"]["foil_2"]["r_ac_ohm"], r_true, places=15)
        # a non-real circuit-current readback is nonphysical for the real prescribed +1 A / -1 A excitation
        self.assertFalse(run["foils"]["foil_1"]["flags"]["current_residual_ok"])
        self.assertFalse(run["checks"]["passed"])
        direct = v016.evaluate_foil_gating(
            current=cur,
            prescribed_current=1.0,
            block_current=1.0 + 0.0j,
            voltage=complex(r_true, x_true) * cur,
            p_block_w=0.5 * r_true,
            r_dc_ohm=R_DC,
            frequency_hz=400e3,
        )
        self.assertAlmostEqual(direct["r_ac_ohm"], r_true, places=15)
        self.assertAlmostEqual(direct["x_ohm"], x_true, places=15)
        self.assertFalse(direct["flags"]["current_residual_ok"])
        self.assertTrue(direct["flags"]["block_current_residual_ok"])
        self.assertTrue(direct["flags"]["power_identity_ok"])

    def test_plan_vs_solver_identity_mismatch_rejected(self):
        entry = _plan_by_key(copper=0.010, air=0.25, box=(30.0, 20.0))
        spec = v016.spec_for_entry(CFG, entry)
        base = _synthetic_rec(entry, R_AIR025, nodes=100, elements=200)
        for field, bad in (
            ("mesh_copper_mm", 0.015),
            ("mesh_air_mm", 0.50),
            ("frequency_hz", 100e3),
            ("depth_m", 0.04),
            ("air_box_mm", [60.0, 40.0]),
        ):
            rec = copy.deepcopy(base)
            rec[field] = bad
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    v016.build_run_record(entry, rec, spec)

    def test_evaluate_foil_gating_flags(self):
        z = complex(4e-4, 1e-3)
        base = dict(
            current=-1.0 + 0.0j,
            prescribed_current=-1.0,
            block_current=-1.0 + 0.0j,
            voltage=z * (-1.0),
            p_block_w=0.5 * 4e-4,
            r_dc_ohm=R_DC,
            frequency_hz=400e3,
        )
        ok = v016.evaluate_foil_gating(**base)
        self.assertTrue(all(ok["flags"].values()))
        self.assertAlmostEqual(ok["r_ac_ohm"], 4e-4, places=15)
        # KCL residual (circuit current readback)
        bad = dict(base, current=-1.0 * (1 + 2e-5))
        self.assertFalse(v016.evaluate_foil_gating(**bad)["flags"]["current_residual_ok"])
        # block-current KCL
        bad = dict(base, block_current=-1.0 * (1 - 2e-5))
        self.assertFalse(v016.evaluate_foil_gating(**bad)["flags"]["block_current_residual_ok"])
        # per-foil power identity (limit 5e-4)
        bad = dict(base, p_block_w=0.5 * 4e-4 * (1 + 1e-3))
        self.assertFalse(v016.evaluate_foil_gating(**bad)["flags"]["power_identity_ok"])
        # R_ac below R_dc fails the AC ratio gate
        bad = dict(base, voltage=complex(0.9 * R_DC, 1e-4) * (-1.0), p_block_w=0.5 * 0.9 * R_DC)
        out = v016.evaluate_foil_gating(**bad)
        self.assertFalse(out["flags"]["r_ac_above_dc"])
        self.assertTrue(out["flags"]["power_identity_ok"])
        self.assertTrue(out["flags"]["finite_positive"])
        # negative block loss
        bad = dict(base, p_block_w=-1e-6)
        out = v016.evaluate_foil_gating(**bad)
        self.assertFalse(out["flags"]["losses_non_negative"])
        self.assertTrue(out["flags"]["finite_positive"])
        self.assertFalse(out["flags"]["power_identity_ok"])
        # zero current / non-finite voltage -> all flags False, null numerics
        for bad in (dict(base, current=0j), dict(base, voltage=complex(float("nan"), 0.0))):
            out = v016.evaluate_foil_gating(**bad)
            self.assertFalse(any(out["flags"].values()))
            self.assertIsNone(out["r_ac_ohm"])
        with self.assertRaises(ValueError):
            v016.evaluate_foil_gating(**dict(base, prescribed_current=0.0))

    def test_failing_run_flags_and_is_valid_run(self):
        entry = _plan_by_key(copper=0.010, air=0.50, box=(30.0, 20.0))
        bad_power = _make_run(entry, R_400K[0.010], nodes=1000, elements=2000, p_rel=2e-3)
        self.assertTrue(bad_power["solved"])
        self.assertFalse(bad_power["checks"]["passed"])
        self.assertGreater(bad_power["checks"]["max_per_foil_power_identity_rel"], v016.POWER_PER_FOIL_TOL)
        self.assertFalse(v016.is_valid_run(bad_power))
        bad_block = _make_run(entry, R_400K[0.010], nodes=1000, elements=2000, block_res=1e-3)
        self.assertFalse(bad_block["checks"]["passed"])
        self.assertFalse(bad_block["checks"]["foil_1_flags"]["block_current_residual_ok"])
        asym = _make_run(entry, R_400K[0.010], nodes=1000, elements=2000, r2_factor=1.01)
        self.assertGreater(asym["totals"]["foil_resistance_asymmetry_rel"], v016.SYMMETRY_TOL)
        self.assertFalse(asym["checks"]["mirror_symmetry_ok"])
        self.assertFalse(asym["checks"]["passed"])
        # below R_dc mean -> per-foil r_ac_above_dc flags fail
        low = _make_run(entry, 0.9 * R_DC, nodes=1000, elements=2000)
        self.assertFalse(low["checks"]["foil_1_flags"]["r_ac_above_dc"])
        self.assertFalse(low["checks"]["passed"])

    def test_failed_run_record_preserves_error_and_nulls(self):
        entry = _plan_by_key(copper=0.010, air=0.50, box=(60.0, 40.0))  # optional wide-box entry
        rec = v016.failed_run_record(entry, "analyze", "MemoryError: simulated out of memory", exception_type="MemoryError")
        self.assertFalse(rec["solved"])
        for key in ("mesh", "foils", "totals", "checks", "timings_s"):
            self.assertIsNone(rec[key], key)
        self.assertEqual(rec["raw_files"], [])
        self.assertEqual(rec["error"]["stage"], "analyze")
        self.assertEqual(rec["error"]["exception_type"], "MemoryError")
        self.assertIn("simulated out of memory", rec["error"]["message"])
        self.assertEqual(rec["run_id"], entry["run_id"])
        self.assertFalse(rec["required"])
        self.assertEqual(rec["mesh_copper_mm"], 0.010)
        self.assertEqual(rec["mesh_air_mm"], 0.50)
        self.assertEqual(rec["air_box_mm"], [60.0, 40.0])
        self.assertFalse(v016.is_valid_run(rec))
        self.assertFalse(v016.is_valid_run(None))


# ---------------------------------------------------------------------------
# Pure tests: convergence, sensitivities, reproducibility, Maxwell, 1-D
# ---------------------------------------------------------------------------


class TestConvergenceAndSensitivities(unittest.TestCase):
    def test_four_level_400khz_converges_and_is_order_independent(self):
        runs = [r for r in _synthetic_full_runs() if r["group"] == "copper_400khz"]
        an = v016.analyze_copper_series(
            runs,
            frequency_hz=400e3,
            group="copper_400khz",
            planned_levels_mm=CFG.copper_levels_400khz_mm,
            threshold_rel=0.01,
            min_levels=3,
        )
        self.assertEqual(an["levels_planned"], 4)
        self.assertEqual(an["levels_recorded"], 4)
        self.assertEqual(an["levels_solved"], 4)
        self.assertEqual(an["levels_valid"], 4)
        self.assertTrue(an["all_planned_levels_valid"])
        self.assertEqual(an["mesh_copper_levels_valid_mm"], [0.035, 0.025, 0.015, 0.010])
        self.assertTrue(an["mesh_refinement_effective"])
        self.assertTrue(an["converged"])
        self.assertEqual(len(an["relative_changes"]), 3)
        expected_pairs = [
            (0.035, 0.025, 10219, 15442, 20182, 30628, R_400K[0.035], R_400K[0.025]),
            (0.025, 0.015, 15442, 32600, 30628, 64944, R_400K[0.025], R_400K[0.015]),
            (0.015, 0.010, 32600, 66314, 64944, 132375, R_400K[0.015], R_400K[0.010]),
        ]
        for rc, (mc, mf, nc, nf, ec, ef, rco, rfi) in zip(an["relative_changes"], expected_pairs):
            self.assertEqual((rc["from_mesh_mm"], rc["to_mesh_mm"]), (mc, mf))
            self.assertEqual((rc["from_nodes"], rc["to_nodes"], rc["from_elements"], rc["to_elements"]), (nc, nf, ec, ef))
            self.assertAlmostEqual(rc["nodes_ratio"], nf / nc, places=15)
            self.assertAlmostEqual(rc["elements_ratio"], ef / ec, places=15)
            self.assertAlmostEqual(rc["abs_rel_change"], abs(rfi - rco) / rfi, places=15)
            self.assertAlmostEqual(rc["signed_rel_change"], (rfi - rco) / rfi, places=15)
            self.assertLess(rc["signed_rel_change"], 0.0)
            self.assertTrue(rc["mesh_grown"])
        ft = an["finest_two"]
        self.assertEqual((ft["from_mesh_mm"], ft["to_mesh_mm"]), (0.015, 0.010))
        self.assertEqual((ft["from_nodes"], ft["to_nodes"]), (32600, 66314))
        self.assertAlmostEqual(ft["abs_rel_change"], abs(R_400K[0.010] - R_400K[0.015]) / R_400K[0.010], places=15)
        self.assertTrue(ft["meets_threshold"])
        self.assertEqual(ft["threshold_rel"], 0.01)
        # order independence
        shuffled = [runs[2], runs[0], runs[3], runs[1]]
        self.assertEqual(
            v016.analyze_copper_series(shuffled, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm),
            an,
        )
        # tighter pre-registered threshold flips the verdict
        tight = v016.analyze_copper_series(
            runs, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm, threshold_rel=0.0005
        )
        self.assertTrue(tight["mesh_refinement_effective"])
        self.assertFalse(tight["finest_two"]["meets_threshold"])
        self.assertFalse(tight["converged"])
        with self.assertRaises(ValueError):
            v016.analyze_copper_series(runs, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm, threshold_rel=0.0)
        with self.assertRaises(ValueError):
            v016.analyze_copper_series(runs, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm, min_levels=1)

    def test_three_level_100khz_series(self):
        runs = [r for r in _synthetic_full_runs() if r["group"] == "copper_100khz"]
        an = v016.analyze_copper_series(
            runs, frequency_hz=100e3, group="copper_100khz", planned_levels_mm=CFG.copper_levels_100khz_mm
        )
        self.assertEqual(an["levels_valid"], 3)
        self.assertTrue(an["all_planned_levels_valid"])
        self.assertEqual(an["mesh_copper_levels_valid_mm"], [0.025, 0.015, 0.010])
        self.assertEqual(len(an["relative_changes"]), 2)
        self.assertTrue(an["converged"])
        self.assertAlmostEqual(an["finest_two"]["abs_rel_change"], abs(R_100K[0.010] - R_100K[0.015]) / R_100K[0.010], places=15)
        # wrong planned list -> not all planned levels valid
        wrong = v016.analyze_copper_series(
            runs, frequency_hz=100e3, group="copper_100khz", planned_levels_mm=(0.030, 0.020, 0.010)
        )
        self.assertFalse(wrong["all_planned_levels_valid"])
        self.assertFalse(wrong["converged"])

    def test_finest_two_failure_and_mesh_growth_gate(self):
        entries = [p for p in v016.build_plan(CFG) if p["group"] == "copper_400khz"]
        base_r = [R_400K[t["mesh_copper_mm"]] for t in entries]
        # finest level jumps by 2% -> meets_threshold False, converged False
        runs = [
            _make_run(e, r * (1.02 if i == 3 else 1.0), nodes=NODES_400K[e["mesh_copper_mm"]], elements=ELEMS_400K[e["mesh_copper_mm"]])
            for i, (e, r) in enumerate(zip(entries, base_r))
        ]
        an = v016.analyze_copper_series(runs, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm)
        self.assertTrue(an["mesh_refinement_effective"])
        self.assertFalse(an["finest_two"]["meets_threshold"])
        self.assertFalse(an["converged"])
        # nodes/elements stall on one pair -> mesh_refinement_effective False even though finest-two passes
        nodes = [10219, 10219, 32600, 66314]
        elems = [20182, 30628, 30628, 132375]
        runs2 = [
            _make_run(e, R_400K[e["mesh_copper_mm"]], nodes=n, elements=el)
            for e, n, el in zip(entries, nodes, elems)
        ]
        an2 = v016.analyze_copper_series(runs2, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm)
        mg = an2["mesh_growth"]
        self.assertEqual((mg["pairs_checked"], mg["pairs_grown"]), (3, 1))
        self.assertFalse(mg["nodes_strictly_increasing"])
        self.assertFalse(mg["elements_strictly_increasing"])
        self.assertFalse(an2["mesh_refinement_effective"])
        self.assertTrue(an2["finest_two"]["meets_threshold"])
        self.assertFalse(an2["converged"])
        self.assertEqual([rc["mesh_grown"] for rc in an2["relative_changes"]], [False, False, True])

    def test_missing_or_failed_levels_keep_partial_evidence(self):
        entries = [p for p in v016.build_plan(CFG) if p["group"] == "copper_400khz"]
        runs = [
            _make_run(e, R_400K[e["mesh_copper_mm"]], nodes=NODES_400K[e["mesh_copper_mm"]], elements=ELEMS_400K[e["mesh_copper_mm"]])
            for e in entries[:2]
        ]
        runs.append(
            v016.failed_run_record(entries[3], "analyze", "MemoryError: simulated OOM", exception_type="MemoryError")
        )
        an = v016.analyze_copper_series(runs, frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm)
        self.assertEqual(an["levels_recorded"], 3)
        self.assertEqual(an["levels_solved"], 2)
        self.assertEqual(an["levels_valid"], 2)
        self.assertFalse(an["all_recorded_levels_valid"])
        self.assertFalse(an["all_planned_levels_valid"])
        self.assertFalse(an["mesh_refinement_effective"])  # fewer than 3 valid levels
        self.assertFalse(an["converged"])
        self.assertIsNotNone(an["finest_two"])
        self.assertEqual((an["finest_two"]["from_mesh_mm"], an["finest_two"]["to_mesh_mm"]), (0.035, 0.025))
        failed = [lv for lv in an["levels"] if lv["valid"] is False]
        self.assertEqual(len(failed), 1)
        self.assertIsNone(failed[0]["r_ac_mean_ohm"])
        self.assertIsNone(failed[0]["nodes"])
        self.assertIn("simulated OOM", failed[0]["error"]["message"])
        # two valid runs only -> < min_levels even if both grew
        an2 = v016.analyze_copper_series(runs[:2], frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm)
        self.assertFalse(an2["mesh_refinement_effective"])
        self.assertFalse(an2["converged"])
        # single run -> no finest_two
        an1 = v016.analyze_copper_series(runs[:1], frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm)
        self.assertIsNone(an1["finest_two"])
        self.assertFalse(an1["converged"])
        # failed per-run gating excludes level from valid set
        good3 = [
            _make_run(e, R_400K[e["mesh_copper_mm"]], nodes=NODES_400K[e["mesh_copper_mm"]], elements=ELEMS_400K[e["mesh_copper_mm"]])
            for e in entries[:3]
        ]
        bad = _make_run(entries[3], R_400K[0.010], nodes=66314, elements=132375, p_rel=2e-3)
        an3 = v016.analyze_copper_series(good3 + [bad], frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm)
        self.assertEqual(an3["levels_recorded"], 4)
        self.assertEqual(an3["levels_solved"], 4)
        self.assertEqual(an3["levels_valid"], 3)
        self.assertFalse(an3["all_recorded_levels_valid"])
        self.assertFalse(an3["all_planned_levels_valid"])
        self.assertTrue(an3["mesh_refinement_effective"])  # 3 valid levels with 2 grown pairs
        self.assertFalse(an3["converged"])  # but the planned finest level was recorded and invalid

    def test_air_mesh_sensitivity(self):
        runs = _synthetic_full_runs()
        air = v016.analyze_air_mesh_sensitivity(runs, CFG)
        self.assertTrue(air["available"])
        self.assertTrue(air["passed"])
        rb, rc = R_400K[0.010], R_AIR025
        self.assertAlmostEqual(air["rel_change"], (rc - rb) / rb, places=15)
        self.assertAlmostEqual(air["abs_rel_change"], abs((rc - rb) / rb), places=15)
        self.assertEqual((air["baseline_nodes"], air["check_nodes"]), (66314, 72564))
        self.assertEqual((air["baseline_elements"], air["check_elements"]), (132375, 144733))
        self.assertTrue(air["nodes_grown"])
        self.assertTrue(air["elements_grown"])
        self.assertEqual(air["threshold_rel"], 0.01)
        # 2% change fails the 1% air-mesh tolerance
        bad = copy.deepcopy(runs)
        for r in bad:
            if r["group"] == "air_mesh_400khz":
                for cname in ("foil_1", "foil_2"):
                    r["foils"][cname]["r_ac_ohm"] *= 1.02
                r["totals"]["r_ac_mean_per_foil_ohm"] *= 1.02
        air_bad = v016.analyze_air_mesh_sensitivity(bad, CFG)
        self.assertTrue(air_bad["available"])
        self.assertFalse(air_bad["passed"])
        self.assertGreater(air_bad["abs_rel_change"], 0.01)
        # missing check run
        no_air = [r for r in runs if r["group"] != "air_mesh_400khz"]
        air_missing = v016.analyze_air_mesh_sensitivity(no_air, CFG)
        self.assertFalse(air_missing["available"])
        self.assertFalse(air_missing["passed"])
        self.assertIn("missing", air_missing["reason"])
        # failed gating on the check run also marks unavailable
        failed_air = [v016.failed_run_record(_plan_by_key(copper=0.010, air=0.25, box=(30.0, 20.0)), "analyze", "boom") if r["group"] == "air_mesh_400khz" else r for r in runs]
        air_failed = v016.analyze_air_mesh_sensitivity(failed_air, CFG)
        self.assertFalse(air_failed["available"])
        self.assertFalse(air_failed["passed"])

    def test_wide_box_sensitivity(self):
        runs = _synthetic_full_runs()
        wide = v016.analyze_wide_box_sensitivity(runs, CFG)
        self.assertTrue(wide["available"])
        self.assertTrue(wide["executed"])
        self.assertFalse(wide["skipped"])
        self.assertTrue(wide["passed"])
        self.assertAlmostEqual(wide["rel_change"], (R_WIDE - R_400K[0.010]) / R_400K[0.010], places=15)
        self.assertEqual(wide["baseline_box_mm"], [30.0, 20.0])
        self.assertEqual(wide["wide_box_mm"], [60.0, 40.0])
        self.assertEqual(wide["threshold_rel"], 0.02)
        # 3% change fails the 2% box tolerance
        bad = copy.deepcopy(runs)
        for r in bad:
            if r["group"] == "wide_box_400khz":
                for cname in ("foil_1", "foil_2"):
                    r["foils"][cname]["r_ac_ohm"] *= 1.03
                r["totals"]["r_ac_mean_per_foil_ohm"] *= 1.03
        self.assertFalse(v016.analyze_wide_box_sensitivity(bad, CFG)["passed"])
        # wide-box run missing (skipped)
        no_wide = [r for r in runs if r["group"] != "wide_box_400khz"]
        w_missing = v016.analyze_wide_box_sensitivity(no_wide, CFG)
        self.assertFalse(w_missing["available"])
        self.assertTrue(w_missing["skipped"])
        self.assertFalse(w_missing["passed"])
        # disabled by config
        cfg_off = v016.TwoFoilConvergenceConfig(run_wide_box_check=False)
        w_off = v016.analyze_wide_box_sensitivity(runs, cfg_off)
        self.assertFalse(w_off["planned"])
        self.assertIsNone(w_off["passed"])


class TestReproMaxwellOneD(unittest.TestCase):
    def test_reproducibility_excludes_depth_decoy(self):
        runs = _synthetic_full_runs()
        v015 = _synthetic_v015_doc(runs)  # includes decoy ac_400khz_depth1m_fine with 50x R_ac
        repro = v016.analyze_reproducibility(runs, v015)
        self.assertTrue(repro["available"])
        self.assertTrue(repro["passed"])
        self.assertEqual(len(repro["pairs"]), 3)
        self.assertEqual(
            {p["v015_case_id"] for p in repro["pairs"]},
            {"ac_400khz_coarse", "ac_400khz_fine", "ac_100khz_fine"},
        )
        self.assertNotIn("ac_400khz_depth1m_fine", {p["v015_case_id"] for p in repro["pairs"]})
        self.assertEqual(repro["max_abs_rel_diff_r_ac_mean"], 0.0)
        self.assertEqual(repro["max_abs_rel_diff_r_ac_foil"], 0.0)
        self.assertEqual(repro["max_abs_rel_diff_x_mean"], 0.0)
        self.assertTrue(repro["all_mesh_counts_match"])
        for p in repro["pairs"]:
            self.assertTrue(p["mesh_counts_match"])
            self.assertAlmostEqual(p["rel_diff_r_ac_mean"], 0.0, places=15)
        # slightly different R_ac -> fails tolerance
        bad_runs = copy.deepcopy(runs)
        for r in bad_runs:
            if r["run_id"] == "f400khz_cu0p015mm_air0p500mm_box30x20mm":
                for cname in ("foil_1", "foil_2"):
                    r["foils"][cname]["r_ac_ohm"] *= 1.0001
                r["totals"]["r_ac_mean_per_foil_ohm"] *= 1.0001
        repro_bad = v016.analyze_reproducibility(bad_runs, v015)
        self.assertFalse(repro_bad["passed"])
        self.assertGreater(repro_bad["max_abs_rel_diff_r_ac_mean"], 1e-6)
        # mesh count mismatch -> fails even when R_ac matches
        bad_mesh = copy.deepcopy(runs)
        for r in bad_mesh:
            if r["run_id"] == "f400khz_cu0p025mm_air0p500mm_box30x20mm":
                r["mesh"]["nodes"] += 1
        repro_mesh = v016.analyze_reproducibility(bad_mesh, v015)
        self.assertTrue(repro_mesh["available"])
        self.assertFalse(repro_mesh["all_mesh_counts_match"])
        self.assertFalse(repro_mesh["passed"])
        # missing v015 doc
        none = v016.analyze_reproducibility(runs, None)
        self.assertFalse(none["available"])
        self.assertFalse(none["passed"])
        self.assertEqual(none["pairs"], [])

    def test_extract_v015_reference(self):
        runs = _synthetic_full_runs()
        ref = v016.extract_v015_reference(_synthetic_v015_doc(runs))
        self.assertTrue(ref["available"])
        self.assertEqual(ref["record_id"], "femm_ac_two_foil_proximity_v015")
        mn = ref["mesh_noise_400khz_0p025_vs_0p015"]
        self.assertAlmostEqual(mn["abs_rel_change"], abs(R_400K[0.025] - R_400K[0.015]) / R_400K[0.015], places=12)
        wb = ref["wide_box_400khz_0p015"]
        self.assertAlmostEqual(wb["rel_change"], (0.556193e-3 - R_400K[0.015]) / R_400K[0.015], places=12)
        self.assertEqual(wb["baseline_box_mm"], [30.0, 20.0])
        self.assertEqual(wb["wide_box_mm"], [60.0, 40.0])
        self.assertAlmostEqual(ref["fine_100khz"]["r_ac_mean_ohm"], R_100K[0.015], places=15)
        self.assertFalse(v016.extract_v015_reference(None)["available"])
        self.assertFalse(v016.extract_v015_reference({"cases": [{"bad": 1}]})["available"])

    def test_maxwell_read_only_comparison_uses_finest_level(self):
        runs = _synthetic_full_runs()
        mw = _synthetic_maxwell_extract()
        cmp_ = v016.compare_femm_finest_to_maxwell(runs, mw)
        self.assertTrue(cmp_["available"])
        self.assertEqual([r["frequency_hz"] for r in cmp_["rows"]], [400e3, 100e3])
        r400, r100 = cmp_["rows"]
        self.assertEqual(r400["femm_v016_run_id"], "f400khz_cu0p010mm_air0p500mm_box30x20mm")
        self.assertEqual(r400["femm_mesh_copper_mm"], 0.010)
        fr = R_400K[0.010] / R_DC
        self.assertAlmostEqual(r400["femm_r_ac_over_r_dc"], fr, places=12)
        mw_ratio = 4.182913294775
        self.assertAlmostEqual(r400["rel_diff_r_ac_over_r_dc"], (fr - mw_ratio) / mw_ratio, places=12)
        self.assertAlmostEqual(r400["rel_diff_r_ac_ohm"], (R_400K[0.010] - 0.0005769535579) / 0.0005769535579, places=12)
        self.assertTrue(r400["within_10pct"])
        self.assertTrue(r100["within_10pct"])
        self.assertAlmostEqual(cmp_["max_abs_rel_diff_r_ac_over_r_dc"], max(abs(r400["rel_diff_r_ac_over_r_dc"]), abs(r100["rel_diff_r_ac_over_r_dc"])), places=15)
        # string-keyed extract (as after JSON round trip) also works
        mw_str = {"by_frequency": {str(k): v for k, v in mw["by_frequency"].items()}}
        cmp_str = v016.compare_femm_finest_to_maxwell(runs, mw_str)
        self.assertAlmostEqual(cmp_str["rows"][0]["rel_diff_r_ac_over_r_dc"], r400["rel_diff_r_ac_over_r_dc"], places=15)
        # outside 10% -> within_10pct False
        mw_bad = copy.deepcopy(mw)
        mw_bad["by_frequency"][400e3]["r_ac_over_r_dc_per_foil"] = 3.5
        cmp_bad = v016.compare_femm_finest_to_maxwell(runs, mw_bad)
        self.assertFalse(cmp_bad["rows"][0]["within_10pct"])
        self.assertFalse(cmp_bad["all_within_10pct"])
        # missing maxwell
        none = v016.compare_femm_finest_to_maxwell(runs, None)
        self.assertFalse(none["available"])
        self.assertEqual(none["rows"], [])
        # only 100 kHz runs -> only 100 kHz row
        only100 = [r for r in runs if r["group"] != "copper_400khz"]
        cmp100 = v016.compare_femm_finest_to_maxwell(only100, mw)
        self.assertEqual([r["frequency_hz"] for r in cmp100["rows"]], [100e3])

    def test_one_d_reference_block(self):
        runs = _synthetic_full_runs()
        an400 = v016.analyze_copper_series([r for r in runs if r["group"] == "copper_400khz"], frequency_hz=400e3, group="copper_400khz", planned_levels_mm=CFG.copper_levels_400khz_mm)
        an100 = v016.analyze_copper_series([r for r in runs if r["group"] == "copper_100khz"], frequency_hz=100e3, group="copper_100khz", planned_levels_mm=CFG.copper_levels_100khz_mm)
        block = v016.one_d_reference_block(convergence_400=an400, convergence_100=an100)
        self.assertEqual(set(block), {"400_khz", "100_khz"})
        r4, r1 = block["400_khz"], block["100_khz"]
        self.assertAlmostEqual(r4["f_r_dowell_m1"], 4.784565390008015, places=9)
        self.assertAlmostEqual(r4["f_r_symmetric_slab"], 2.3553389420275503, places=9)
        self.assertAlmostEqual(r4["f_r_symmetric_slab_layer_solver"], r4["f_r_symmetric_slab"], places=9)
        self.assertLess(r4["l1_layer_solver_vs_closed_form_rel"], 1e-9)
        self.assertAlmostEqual(r1["f_r_dowell_m1"], 2.3553389420275503, places=9)
        self.assertAlmostEqual(r1["f_r_symmetric_slab"], 1.1689662195885322, places=9)
        self.assertEqual(r4["finest_mesh_copper_mm"], 0.010)
        fr4 = R_400K[0.010] / R_DC
        self.assertAlmostEqual(r4["f_r_femm_2d"], fr4, places=12)
        self.assertAlmostEqual(r4["rel_diff_femm_vs_dowell_m1"], (fr4 - r4["f_r_dowell_m1"]) / r4["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(r4["rel_diff_femm_vs_symmetric_slab"], (fr4 - r4["f_r_symmetric_slab"]) / r4["f_r_symmetric_slab"], places=12)
        self.assertTrue(r4["femm_between_1d_brackets"])
        self.assertAlmostEqual(r4["skin_depth_m"], 0.00010448615954977911, places=12)
        self.assertEqual(v016.one_d_reference_block(convergence_400=an400, convergence_100=None)["400_khz"]["frequency_hz"], 400e3)
        self.assertNotIn("100_khz", v016.one_d_reference_block(convergence_400={"finest_two": None}, convergence_100=None))


# ---------------------------------------------------------------------------
# Pure tests: validation checks, status classification, markdown
# ---------------------------------------------------------------------------


class TestStatusAndChecks(unittest.TestCase):
    def test_full_synthetic_study_is_verified(self):
        runs = _synthetic_full_runs()
        checks, status, *_ = _checks_and_status(runs)
        self.assertEqual(status, v016.STATUS_VERIFIED)
        self.assertEqual(len(checks), 20)
        self.assertTrue(all(c["passed"] for c in checks))
        self.assertTrue(all(c["gating"] for c in checks))
        names = {c["name"] for c in checks}
        for required in (
            "femm_environment_available",
            "copper_400khz_levels_valid",
            "copper_400khz_mesh_refinement_effective",
            "copper_400khz_finest_two_within_threshold",
            "copper_100khz_finest_two_within_threshold",
            "air_mesh_sensitivity_within_threshold",
            "wide_box_sensitivity_within_threshold",
            "reproducibility_vs_v015_passed",
            "raw_cleanup_complete",
        ):
            self.assertIn(required, names)

    def test_partial_when_optional_runs_skipped(self):
        runs = [r for r in _synthetic_full_runs() if r["required"]]
        plan = v016.build_plan(CFG)
        skipped = [
            {
                "run_id": p["run_id"],
                "group": p["group"],
                "required": False,
                "mesh_copper_mm": p["mesh_copper_mm"],
                "reason": "time_budget_exceeded_before_start",
                "elapsed_cases_s": 241.0,
            }
            for p in plan
            if not p["required"]
        ]
        checks, status, *_ = _checks_and_status(runs, skipped=skipped)
        self.assertEqual(status, v016.STATUS_PARTIAL)
        gating = [c for c in checks if c["gating"]]
        non_gating = [c for c in checks if not c["gating"]]
        self.assertTrue(all(c["passed"] for c in gating))
        self.assertTrue(non_gating)
        self.assertTrue(all(c["passed"] is False for c in non_gating))
        self.assertTrue(any("skipped" in c["note"] for c in non_gating))
        # optional wide box skipped only
        runs_no_wide = [r for r in _synthetic_full_runs() if r["group"] != "wide_box_400khz"]
        skipped_wide = [s for s in skipped if s["group"] == "wide_box_400khz"]
        checks2, status2, *_ = _checks_and_status(runs_no_wide, skipped=skipped_wide)
        self.assertEqual(status2, v016.STATUS_PARTIAL)
        self.assertTrue(all(c["passed"] for c in checks2 if c["gating"]))
        # disabled optional blocks are not planned -> VERIFIED with 5 required runs
        cfg_min = v016.TwoFoilConvergenceConfig(run_100khz_series=False, run_wide_box_check=False)
        runs_min = [r for r in _synthetic_full_runs() if r["required"]]
        checks3, status3, *_ = _checks_and_status(runs_min, cfg=cfg_min)
        self.assertEqual(status3, v016.STATUS_VERIFIED)
        self.assertTrue(all(c["passed"] for c in checks3))

    def test_failed_states(self):
        runs = _synthetic_full_runs()
        # required 400 kHz run failed (OOM)
        bad = copy.deepcopy(runs)
        idx = next(i for i, r in enumerate(bad) if r["run_id"] == "f400khz_cu0p010mm_air0p500mm_box30x20mm")
        bad[idx] = v016.failed_run_record(
            _plan_by_key(copper=0.010, air=0.50, box=(30.0, 20.0)), "analyze", "MemoryError: OOM", exception_type="MemoryError"
        )
        checks, status, *_ = _checks_and_status(bad)
        self.assertEqual(status, v016.STATUS_FAILED)
        self.assertTrue(any(not c["passed"] for c in checks if c["gating"]))
        self.assertTrue(any("MemoryError: OOM" in c["note"] for c in checks if not c["passed"] and c["gating"]))
        # 400 kHz not converged (2% jump at finest)
        bad2 = copy.deepcopy(runs)
        idx = next(i for i, r in enumerate(bad2) if r["run_id"] == "f400khz_cu0p010mm_air0p500mm_box30x20mm")
        for cname in ("foil_1", "foil_2"):
            bad2[idx]["foils"][cname]["r_ac_ohm"] *= 1.02
        bad2[idx]["totals"]["r_ac_mean_per_foil_ohm"] *= 1.02
        _, status2, *_ = _checks_and_status(bad2)
        self.assertEqual(status2, v016.STATUS_FAILED)
        # air-mesh sensitivity fails
        bad3 = copy.deepcopy(runs)
        idx = next(i for i, r in enumerate(bad3) if r["group"] == "air_mesh_400khz")
        for cname in ("foil_1", "foil_2"):
            bad3[idx]["foils"][cname]["r_ac_ohm"] *= 1.02
        bad3[idx]["totals"]["r_ac_mean_per_foil_ohm"] *= 1.02
        _, status3, *_ = _checks_and_status(bad3)
        self.assertEqual(status3, v016.STATUS_FAILED)
        # wide-box fails
        bad4 = copy.deepcopy(runs)
        idx = next(i for i, r in enumerate(bad4) if r["group"] == "wide_box_400khz")
        for cname in ("foil_1", "foil_2"):
            bad4[idx]["foils"][cname]["r_ac_ohm"] *= 1.03
        bad4[idx]["totals"]["r_ac_mean_per_foil_ohm"] *= 1.03
        _, status4, *_ = _checks_and_status(bad4)
        self.assertEqual(status4, v016.STATUS_FAILED)
        # reproducibility fails
        bad_repro = copy.deepcopy(v016.analyze_reproducibility(runs, _synthetic_v015_doc(runs)))
        bad_repro["passed"] = False
        _, status5, *_ = _checks_and_status(runs, repro=bad_repro)
        self.assertEqual(status5, v016.STATUS_FAILED)
        # cleanup incomplete
        _, status6, *_ = _checks_and_status(runs, cleanup=False)
        self.assertEqual(status6, v016.STATUS_FAILED)
        # optional 100 kHz executed but not converged -> FAILED
        bad7 = copy.deepcopy(runs)
        idx = next(i for i, r in enumerate(bad7) if r["run_id"] == "f100khz_cu0p010mm_air0p500mm_box30x20mm")
        for cname in ("foil_1", "foil_2"):
            bad7[idx]["foils"][cname]["r_ac_ohm"] *= 1.02
        bad7[idx]["totals"]["r_ac_mean_per_foil_ohm"] *= 1.02
        _, status7, *_ = _checks_and_status(bad7)
        self.assertEqual(status7, v016.STATUS_FAILED)
        # required run skipped under time budget -> FAILED
        skipped_req = [
            {
                "run_id": "f400khz_cu0p010mm_air0p250mm_box30x20mm",
                "group": "air_mesh_400khz",
                "required": True,
                "mesh_copper_mm": 0.010,
                "reason": "time_budget_exceeded_before_start",
            }
        ]
        runs_no_air = [r for r in runs if r["group"] != "air_mesh_400khz"]
        _, status8, *_ = _checks_and_status(runs_no_air, skipped=skipped_req)
        self.assertEqual(status8, v016.STATUS_FAILED)

    def test_unverified_states(self):
        runs = _synthetic_full_runs()
        # environment unavailable -> all skipped, UNVERIFIED
        plan = v016.build_plan(CFG)
        skipped_all = [
            {"run_id": p["run_id"], "group": p["group"], "required": p["required"], "mesh_copper_mm": p["mesh_copper_mm"], "reason": "femm_environment_unavailable"}
            for p in plan
        ]
        _, status, *_ = _checks_and_status([], skipped=skipped_all, env=False)
        self.assertEqual(status, v016.STATUS_UNVERIFIED)
        # session failure before any run
        _, status2, *_ = _checks_and_status([], skipped=skipped_all, env=True, session_error="FemmSession failure: TimeoutError")
        self.assertEqual(status2, v016.STATUS_UNVERIFIED)
        # helper sanity: statuses allowed
        for s in (v016.STATUS_VERIFIED, v016.STATUS_PARTIAL, v016.STATUS_FAILED, v016.STATUS_UNVERIFIED):
            self.assertIn(s, v016.ALLOWED_STATUSES)


class TestMarkdownRendering(unittest.TestCase):
    def test_render_markdown_escaping_and_tables(self):
        result = _synthetic_result()
        md = v016.render_markdown(result, json_path=ART_JSON)
        self.assertIn(v016.STATUS_VERIFIED, md)
        self.assertIn("UNIT-TEST", md)
        self.assertIn("two_foil_convergence_v016.json", md)
        self.assertIn("fake error | detail", md)
        self.assertIn("limit | one", md)
        self.assertIn("unit-test", md.lower())
        self.assertIn("全部删除：`True`", md)
        self.assertIn(result["raw_cleanup"]["files"][0]["sha256"], md)
        self.assertIn("a" * 64, md)
        self.assertIn("b" * 64, md)
        for r in result["runs"]:
            self.assertIn(r["run_id"], md)
        # every contiguous markdown table has a consistent number of cells per row
        table_rows: list[list[str]] = []

        def check_table(rows: list[str]) -> None:
            if not rows:
                return
            widths = []
            for row in rows:
                self.assertTrue(row.startswith("|") and row.endswith("|"), row)
                cells = row.replace("\\|", "\x00").split("|")
                self.assertEqual(cells[0].strip(), "", row)
                self.assertEqual(cells[-1].strip(), "", row)
                widths.append(len(cells) - 2)
            self.assertEqual(len(set(widths)), 1, msg=f"inconsistent table widths {widths} at {rows[0][:80]}")
            self.assertGreaterEqual(widths[0], 4)
            # separator row
            sep_cells = [c.strip() for c in rows[1].replace("\\|", "\x00").split("|")[1:-1]]
            self.assertTrue(all(set(c) <= set("-:") and "-" in c for c in sep_cells), msg=rows[1])

        for line in md.splitlines():
            if line.startswith("|"):
                table_rows.append(line)
            else:
                check_table(table_rows)
                table_rows = []
        check_table(table_rows)

    def test_render_markdown_with_skipped_and_failed_runs(self):
        result = _synthetic_result()
        result["status"] = v016.STATUS_PARTIAL
        # drop wide box + 100 kHz runs and record as skipped
        skipped = [
            {"run_id": r["run_id"], "group": r["group"], "required": False, "mesh_copper_mm": r["mesh_copper_mm"], "reason": "time_budget_exceeded_before_start", "elapsed_cases_s": 250.0}
            for r in result["runs"]
            if not r["required"]
        ]
        result["runs"] = [r for r in result["runs"] if r["required"]]
        # mark one required run as failed (null numerics) to exercise the failed-row branch
        failed_entry = _plan_by_key(copper=0.010, air=0.25, box=(30.0, 20.0))
        result["runs"][-1] = v016.failed_run_record(failed_entry, "analyze", "MemoryError: boom | OOM", exception_type="MemoryError")
        result["skipped_runs"] = skipped
        md = v016.render_markdown(result, json_path="x.json")
        self.assertIn(v016.STATUS_PARTIAL, md)
        self.assertIn("跳过 / 未执行的计划算例", md)
        self.assertIn("time_budget_exceeded_before_start", md)
        self.assertIn("失败：analyze/MemoryError", md)
        self.assertIn("MemoryError", md)
        table_rows: list[str] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                table_rows.append(line)
            else:
                if table_rows:
                    widths = {len(row.replace("\\|", "\x00").split("|")) - 2 for row in table_rows}
                    self.assertEqual(len(widths), 1, msg=table_rows[0][:100])
                table_rows = []


# ---------------------------------------------------------------------------
# Read-only re-derivation of the delivered artifact
# ---------------------------------------------------------------------------


class TestArtifactReadOnly(unittest.TestCase):
    def setUp(self):
        if not ART_JSON.exists() or not ART_MD.exists():
            self.skipTest(f"V0.1.6 convergence artifact not generated yet: {ART_JSON}")
        self.data = json.loads(ART_JSON.read_text(encoding="utf-8"))
        self.md = ART_MD.read_text(encoding="utf-8")
        self.runs = {r["run_id"]: r for r in self.data["runs"]}
        self.cfg = v016.TwoFoilConvergenceConfig()

    def _recompute_run_checks(self, run: dict) -> None:
        """Re-derive R_ac, X, power, KCL, symmetry and ratio from stored complex V/I (read-only)."""
        self.assertTrue(run["solved"], run["run_id"])
        self.assertTrue(run["checks"]["passed"], run["run_id"])
        self.assertIsNone(run["error"], run["run_id"])
        self.assertAlmostEqual(run["rho_ohm_m"], 1.724e-8, places=18)
        self.assertEqual(len(run["raw_files"]), 2, run["run_id"])
        self.assertEqual({Path(f["name"]).suffix for f in run["raw_files"]}, {".fem", ".ans"})
        depth = float(run["depth_m"])
        r_dc = 1.724e-8 * depth / (5e-3 * 0.5e-3)
        freq = float(run["frequency_hz"])
        self.assertIn(freq, (100e3, 400e3))
        f1, f2 = run["foils"]["foil_1"], run["foils"]["foil_2"]
        self.assertAlmostEqual(f1["prescribed_current_peak_a"], +1.0, places=15)
        self.assertAlmostEqual(f2["prescribed_current_peak_a"], -1.0, places=15)
        r_vals = []
        p_blocks = []
        p_exps = []
        for cname, foil in (("foil_1", f1), ("foil_2", f2)):
            cur = complex(foil["current"]["re"], foil["current"]["im"])
            volts = complex(foil["voltage"]["re"], foil["voltage"]["im"])
            self.assertAlmostEqual(abs(cur), 1.0, places=9)
            self.assertAlmostEqual(cur.real, foil["prescribed_current_peak_a"], places=9)
            z = volts / cur
            self.assertAlmostEqual(z.real, foil["r_ac_ohm"], delta=1e-15, msg=cname)
            self.assertAlmostEqual(z.imag, foil["x_ohm"], delta=1e-15, msg=cname)
            self.assertGreater(z.real, 0.0)
            self.assertAlmostEqual(foil["r_dc_ohm"], r_dc, places=15)
            self.assertAlmostEqual(foil["r_ac_over_r_dc"], z.real / r_dc, delta=1e-12, msg=cname)
            self.assertGreater(foil["r_ac_over_r_dc"], 1.001)
            p_exp = 0.5 * (volts * cur.conjugate()).real
            self.assertAlmostEqual(p_exp, foil["p_expected_w"], delta=1e-15)
            self.assertGreater(foil["p_block_w"], 0.0)
            self.assertGreaterEqual(foil["p_expected_w"], 0.0)
            p_rel = abs(foil["p_block_w"] - p_exp) / max(abs(p_exp), 1e-30)
            self.assertLess(p_rel, v016.POWER_PER_FOIL_TOL)
            self.assertAlmostEqual(p_rel, foil["power_identity_rel"], delta=1e-9)
            self.assertLess(foil["current_residual_rel"], v016.CURRENT_TOL)
            self.assertAlmostEqual(foil["current_residual_rel"], abs(cur - foil["prescribed_current_peak_a"]), delta=1e-12)
            blk = complex(foil["block_current"]["re"], foil["block_current"]["im"])
            self.assertAlmostEqual(abs(blk - foil["prescribed_current_peak_a"]), foil["block_current_residual_rel"], delta=1e-12)
            self.assertLess(foil["block_current_residual_rel"], v016.BLOCK_CURRENT_TOL)
            self.assertTrue(all(foil["flags"].values()), cname)
            r_vals.append(z.real)
            p_blocks.append(foil["p_block_w"])
            p_exps.append(foil["p_expected_w"])
        r1, r2 = r_vals
        tot = run["totals"]
        self.assertAlmostEqual(tot["r_dc_per_foil_ohm"], r_dc, places=15)
        self.assertAlmostEqual(tot["r_dc_total_two_foils_ohm"], 2 * r_dc, places=15)
        self.assertAlmostEqual(tot["r_ac_mean_per_foil_ohm"], 0.5 * (r1 + r2), places=15)
        self.assertAlmostEqual(tot["r_ac_total_series_ohm"], r1 + r2, places=15)
        self.assertAlmostEqual(tot["r_ac_over_r_dc_mean_per_foil"], 0.5 * (r1 + r2) / r_dc, places=12)
        self.assertAlmostEqual(tot["r_ac_over_r_dc_total"], (r1 + r2) / (2 * r_dc), places=12)
        self.assertAlmostEqual(tot["p_block_total_w"], sum(p_blocks), places=15)
        self.assertAlmostEqual(tot["p_circuit_total_w"], sum(p_exps), places=15)
        p_tot = abs(sum(p_blocks) - sum(p_exps)) / abs(sum(p_exps))
        self.assertLess(p_tot, v016.POWER_TOTAL_TOL)
        self.assertAlmostEqual(tot["power_identity_total_rel"], p_tot, delta=1e-12)
        sym = abs(r1 - r2) / (0.5 * (abs(r1) + abs(r2)))
        self.assertLess(sym, v016.SYMMETRY_TOL)
        self.assertAlmostEqual(tot["foil_resistance_asymmetry_rel"], sym, delta=1e-12)
        net_i = complex(f1["current"]["re"] + f2["current"]["re"], f1["current"]["im"] + f2["current"]["im"])
        self.assertLess(abs(net_i), 1e-9)
        chk = run["checks"]
        self.assertAlmostEqual(chk["max_current_residual_rel"], max(f1["current_residual_rel"], f2["current_residual_rel"]), places=12)
        self.assertAlmostEqual(chk["max_block_current_residual_rel"], max(f1["block_current_residual_rel"], f2["block_current_residual_rel"]), places=12)
        self.assertAlmostEqual(chk["max_per_foil_power_identity_rel"], max(f1["power_identity_rel"], f2["power_identity_rel"]), places=12)
        self.assertTrue(chk["power_identity_total_ok"])
        self.assertTrue(chk["mirror_symmetry_ok"])
        self.assertEqual(chk["thresholds"]["power_identity_per_foil_rel"], v016.POWER_PER_FOIL_TOL)
        self.assertGreater(run["mesh"]["nodes"], 1000)
        self.assertGreater(run["mesh"]["elements"], 1000)
        self.assertGreater(run["timings_s"]["solve"], 0.0)

    def test_saved_structure_model_and_plan(self):
        d = self.data
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["record_id"], "femm_ac_two_foil_convergence_v016")
        self.assertEqual(d["kind"], v016.KIND)
        self.assertEqual(d["hardware_release_status"], "NOT_RELEASED")
        self.assertIn(d["status"], v016.ALLOWED_STATUSES)
        self.assertEqual(d["status"], v016.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(d["skipped_runs"], [])
        self.assertEqual(set(d["tier_tags"]), set(v016.TIER_TAGS))

        spec = d["model"]["spec"]
        self.assertEqual(spec["width_m"], 5.0e-3)
        self.assertEqual(spec["thickness_m"], 0.5e-3)
        self.assertEqual(spec["gap_m"], 0.2e-3)
        self.assertEqual(spec["depth_m"], 0.02)
        self.assertEqual(spec["rho_ohm_m"], 1.724e-8)
        self.assertEqual(spec["current_peak_a"], 1.0)
        self.assertEqual(spec["mu_r"], 1.0)
        self.assertEqual(spec["foil_1_circuit"], "foil_1")
        self.assertEqual(spec["foil_2_circuit"], "foil_2")
        self.assertEqual(spec["box_half_x_m"], 15.0e-3)
        self.assertEqual(spec["box_half_y_m"], 10.0e-3)
        derived = d["model"]["derived"]
        self.assertAlmostEqual(derived["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertAlmostEqual(derived["r_dc_per_foil_ohm"], R_DC, places=15)
        self.assertAlmostEqual(derived["foil_center_y_mm"], 0.35, places=12)
        self.assertAlmostEqual(derived["center_to_center_mm"], 0.7, places=12)
        settings = d["model"]["study_settings"]
        self.assertEqual(settings["copper_levels_400khz_mm"], [0.035, 0.025, 0.015, 0.010])
        self.assertEqual(settings["copper_levels_100khz_mm"], [0.025, 0.015, 0.010])
        self.assertEqual(settings["air_mesh_baseline_mm"], 0.5)
        self.assertEqual(settings["air_mesh_fine_mm"], 0.25)
        self.assertEqual(settings["air_mesh_check_copper_mm"], 0.010)
        self.assertEqual(settings["baseline_box_full_mm"], [30.0, 20.0])
        self.assertEqual(settings["wide_box_full_mm"], [60.0, 40.0])
        self.assertEqual(settings["depth_m"], 0.02)
        self.assertEqual(settings["min_levels"], 3)
        self.assertEqual(settings["time_budget_s"], 240.0)
        crit = d["model"]["convergence_criterion"]
        self.assertEqual(crit["threshold_rel"], 0.01)
        self.assertEqual(crit["air_mesh_tolerance_rel"], 0.01)
        self.assertEqual(crit["box_sensitivity_tolerance_rel"], 0.02)
        self.assertEqual(crit["min_levels"], 3)
        self.assertTrue(crit["pre_registered"])
        self.assertIn("depth_note", d["model"])
        self.assertEqual(d["model"]["per_run_gating_thresholds"]["power_identity_per_foil_rel"], 5e-4)

        plan = d["plan"]["planned_runs"]
        self.assertEqual(len(plan), 9)
        self.assertEqual(d["plan"]["planned_run_count"], 9)
        self.assertEqual([p["run_id"] for p in plan], [r["run_id"] for r in d["runs"]])
        self.assertEqual(sorted(self.runs), sorted(p["run_id"] for p in plan))
        self.assertEqual(sum(1 for p in plan if p["required"]), 5)
        self.assertEqual(sum(1 for p in plan if not p["required"]), 4)
        self.assertEqual([p["mesh_copper_mm"] for p in plan[:4]], [0.035, 0.025, 0.015, 0.010])
        self.assertEqual([p["mesh_copper_mm"] for p in plan[5:8]], [0.025, 0.015, 0.010])
        self.assertEqual((plan[4]["mesh_air_mm"], plan[4]["air_box_mm"]), (0.25, [30.0, 20.0]))
        self.assertEqual(plan[8]["air_box_mm"], [60.0, 40.0])
        self.assertEqual(plan[8]["mesh_copper_mm"], 0.010)
        # planned values match the actual run records
        for p in plan:
            r = self.runs[p["run_id"]]
            for key in ("frequency_hz", "mesh_copper_mm", "mesh_air_mm", "air_box_mm", "depth_m", "group", "role", "required"):
                self.assertEqual(r[key], p[key], msg=f"{p['run_id']}:{key}")
        self.assertEqual(settings["time_budget_s"], d["plan"]["time_budget_s"])
        self.assertLessEqual(d["timings_s"]["cases_phase_s"], settings["time_budget_s"])

    def test_saved_runs_recomputed(self):
        self.assertEqual(len(self.data["runs"]), 9)
        for cid, run in self.runs.items():
            with self.subTest(run_id=cid):
                self._recompute_run_checks(run)
                self.assertIn(run["group"], ("copper_400khz", "air_mesh_400khz", "copper_100khz", "wide_box_400khz"))
        # 400 kHz copper levels: strictly increasing nodes/elements, specific real values present
        cu400 = sorted(
            [r for r in self.data["runs"] if r["group"] == "copper_400khz"], key=lambda r: -r["mesh_copper_mm"]
        )
        self.assertEqual([r["mesh_copper_mm"] for r in cu400], [0.035, 0.025, 0.015, 0.010])
        self.assertEqual([r["mesh"]["nodes"] for r in cu400], [10219, 15442, 32600, 66314])
        self.assertEqual([r["mesh"]["elements"] for r in cu400], [20182, 30628, 64944, 132375])
        for a, b in zip(cu400, cu400[1:]):
            self.assertGreater(b["mesh"]["nodes"], a["mesh"]["nodes"])
            self.assertGreater(b["mesh"]["elements"], a["mesh"]["elements"])
            self.assertLess(b["totals"]["r_ac_mean_per_foil_ohm"], a["totals"]["r_ac_mean_per_foil_ohm"])
        cu100 = sorted(
            [r for r in self.data["runs"] if r["group"] == "copper_100khz"], key=lambda r: -r["mesh_copper_mm"]
        )
        self.assertEqual([r["mesh_copper_mm"] for r in cu100], [0.025, 0.015, 0.010])
        for a, b in zip(cu100, cu100[1:]):
            self.assertGreater(b["mesh"]["nodes"], a["mesh"]["nodes"])
            self.assertGreater(b["mesh"]["elements"], a["mesh"]["elements"])
        self.assertAlmostEqual(cu400[3]["totals"]["r_ac_mean_per_foil_ohm"] * 1e3, 0.553461, places=5)
        self.assertAlmostEqual(cu400[3]["totals"]["r_ac_over_r_dc_mean_per_foil"], 4.012913, places=5)

    def test_saved_convergence_recomputed(self):
        d = self.data
        for key, freq, group, planned in (
            ("400_khz", 400e3, "copper_400khz", [0.035, 0.025, 0.015, 0.010]),
            ("100_khz", 100e3, "copper_100khz", [0.025, 0.015, 0.010]),
        ):
            with self.subTest(series=key):
                stored = d["copper_mesh_convergence"][key]
                runs = [r for r in d["runs"] if r["group"] == group]
                re_an = v016.analyze_copper_series(
                    runs, frequency_hz=freq, group=group, planned_levels_mm=planned, threshold_rel=0.01, min_levels=3
                )
                self.assertEqual(stored["levels_planned"], re_an["levels_planned"])
                self.assertEqual(stored["levels_recorded"], re_an["levels_recorded"])
                self.assertEqual(stored["levels_valid"], re_an["levels_valid"])
                self.assertEqual(stored["mesh_copper_levels_valid_mm"], re_an["mesh_copper_levels_valid_mm"])
                self.assertEqual(stored["mesh_growth"], re_an["mesh_growth"])
                self.assertEqual(stored["mesh_refinement_effective"], re_an["mesh_refinement_effective"])
                self.assertEqual(stored["converged"], re_an["converged"])
                self.assertEqual(len(stored["relative_changes"]), len(re_an["relative_changes"]))
                for a, b in zip(stored["relative_changes"], re_an["relative_changes"]):
                    for k in ("from_mesh_mm", "to_mesh_mm", "from_nodes", "to_nodes", "from_elements", "to_elements", "mesh_grown"):
                        self.assertEqual(a[k], b[k], k)
                    for k in ("abs_rel_change", "signed_rel_change", "from_r_ac_mean_ohm", "to_r_ac_mean_ohm"):
                        self.assertAlmostEqual(a[k], b[k], places=15, msg=k)
                self.assertEqual(stored["finest_two"]["from_mesh_mm"], 0.015)
                self.assertEqual(stored["finest_two"]["to_mesh_mm"], 0.010)
                for k in ("abs_rel_change", "signed_rel_change", "from_r_ac_mean_ohm", "to_r_ac_mean_ohm"):
                    self.assertAlmostEqual(stored["finest_two"][k], re_an["finest_two"][k], places=15, msg=k)
                self.assertEqual(stored["finest_two"]["meets_threshold"], re_an["finest_two"]["meets_threshold"])
                self.assertTrue(stored["converged"])
                self.assertTrue(stored["mesh_refinement_effective"])
                self.assertTrue(stored["finest_two"]["meets_threshold"])
                self.assertLessEqual(stored["finest_two"]["abs_rel_change"], 0.01)
                self.assertEqual(stored["finest_two"]["threshold_rel"], 0.01)
                # expected real finest-two changes
        self.assertAlmostEqual(d["copper_mesh_convergence"]["400_khz"]["finest_two"]["abs_rel_change"], 0.000722336637, places=9)
        self.assertAlmostEqual(d["copper_mesh_convergence"]["100_khz"]["finest_two"]["abs_rel_change"], 0.000085421128, places=9)
        # adjacent 0.025 -> 0.015 change reproduces the V0.1.5 0.2778% result
        ch = d["copper_mesh_convergence"]["400_khz"]["relative_changes"][1]
        self.assertAlmostEqual(ch["abs_rel_change"], 0.002778264469, places=8)

    def test_saved_sensitivities_recomputed(self):
        d = self.data
        cfg = v016.TwoFoilConvergenceConfig()
        air = v016.analyze_air_mesh_sensitivity(d["runs"], cfg)
        stored_air = d["air_mesh_sensitivity"]
        self.assertTrue(air["available"] and air["passed"])
        self.assertTrue(stored_air["available"] and stored_air["passed"])
        for k in ("rel_change", "abs_rel_change", "baseline_r_ac_mean_ohm", "check_r_ac_mean_ohm", "baseline_nodes", "check_nodes", "baseline_elements", "check_elements", "nodes_grown", "elements_grown", "passed"):
            self.assertEqual(stored_air[k], air[k], k)
        self.assertLessEqual(stored_air["abs_rel_change"], 0.01)
        self.assertAlmostEqual(stored_air["abs_rel_change"], 0.000350500635, places=9)
        self.assertEqual(stored_air["check_run_id"], "f400khz_cu0p010mm_air0p250mm_box30x20mm")
        self.assertGreater(stored_air["check_nodes"], stored_air["baseline_nodes"])
        self.assertGreater(stored_air["check_elements"], stored_air["baseline_elements"])
        wide = v016.analyze_wide_box_sensitivity(d["runs"], cfg)
        stored_wide = d["wide_box_sensitivity"]
        self.assertTrue(wide["available"] and wide["passed"])
        self.assertTrue(stored_wide["executed"] and stored_wide["passed"])
        for k in ("rel_change", "abs_rel_change", "baseline_r_ac_mean_ohm", "wide_r_ac_mean_ohm", "baseline_nodes", "wide_nodes", "baseline_elements", "wide_elements", "passed"):
            self.assertEqual(stored_wide[k], wide[k], k)
        self.assertLessEqual(stored_wide["abs_rel_change"], 0.02)
        self.assertAlmostEqual(stored_wide["abs_rel_change"], 0.004148076253, places=9)
        self.assertEqual(stored_wide["wide_box_mm"], [60.0, 40.0])

    def test_saved_reproducibility_and_v015_untouched(self):
        d = self.data
        self.assertTrue(V015_JSON.exists() and V015_MD.exists())
        v015 = json.loads(V015_JSON.read_text(encoding="utf-8"))
        stored = d["reproducibility_vs_v015"]
        re_repro = v016.analyze_reproducibility(d["runs"], v015)
        self.assertTrue(re_repro["passed"])
        self.assertTrue(stored["passed"])
        self.assertTrue(stored["all_mesh_counts_match"])
        self.assertEqual(len(stored["pairs"]), 3)
        self.assertEqual(len(re_repro["pairs"]), 3)
        self.assertEqual(
            {p["v015_case_id"] for p in stored["pairs"]},
            {"ac_400khz_coarse", "ac_400khz_fine", "ac_100khz_fine"},
        )
        for a, b in zip(stored["pairs"], re_repro["pairs"]):
            self.assertEqual(a["v015_case_id"], b["v015_case_id"])
            self.assertEqual(a["v016_run_id"], b["v016_run_id"])
            self.assertEqual(a["mesh_counts_match"], b["mesh_counts_match"])
            self.assertTrue(a["mesh_counts_match"])
            self.assertEqual((a["nodes_v016"], a["elements_v016"]), (a["nodes_v015"], a["elements_v015"]))
            for k in ("r_ac_mean_v016_ohm", "r_ac_mean_v015_ohm", "rel_diff_r_ac_mean", "rel_diff_x_mean"):
                self.assertAlmostEqual(a[k], b[k], places=15, msg=k)
            for cname in ("foil_1", "foil_2"):
                self.assertAlmostEqual(a["foil_r_ac_rel_diff"][cname], b["foil_r_ac_rel_diff"][cname], places=15)
            self.assertLessEqual(abs(a["rel_diff_r_ac_mean"]), 1e-6)
            self.assertLessEqual(max(abs(v) for v in a["foil_r_ac_rel_diff"].values()), 1e-6)
        self.assertLessEqual(stored["max_abs_rel_diff_r_ac_mean"], 1e-6)
        self.assertLessEqual(stored["max_abs_rel_diff_r_ac_foil"], 1e-6)
        # V0.1.5 reference quotes recomputed from the read-only V0.1.5 artifact
        ref = v016.extract_v015_reference(v015)
        stored_ref = d["v015_reference"]
        self.assertTrue(ref["available"])
        self.assertEqual(ref["v015_status"], "VERIFIED_LIVE_AC_2D_TWO_FOIL")
        self.assertAlmostEqual(stored_ref["mesh_noise_400khz_0p025_vs_0p015"]["abs_rel_change"], 0.002778264468573672, places=12)
        self.assertAlmostEqual(stored_ref["wide_box_400khz_0p015"]["rel_change"], 0.004212010150068365, places=12)
        self.assertEqual(stored_ref["mesh_noise_400khz_0p025_vs_0p015"]["abs_rel_change"], ref["mesh_noise_400khz_0p025_vs_0p015"]["abs_rel_change"])
        self.assertEqual(stored_ref["wide_box_400khz_0p015"]["rel_change"], ref["wide_box_400khz_0p015"]["rel_change"])
        # V0.1.5 artifact was not modified: recorded before/after hashes equal the actual file hashes
        for key, path in (
            ("v015_two_foil_json", V015_JSON),
            ("v015_two_foil_md", V015_MD),
            ("maxwell_two_foils_json", MAXWELL_SRC),
        ):
            meta = d["source_artifacts_read_only"][key]
            self.assertTrue(meta["exists"], key)
            self.assertTrue(meta["unchanged"], key)
            self.assertEqual(meta["sha256_before"], meta["sha256_after"], key)
            raw = path.read_bytes()
            lf = raw.replace(b"\r\n", b"\n")
            crlf = lf.replace(b"\n", b"\r\n")
            variants = {hashlib.sha256(b).hexdigest() for b in (raw, lf, crlf)}
            self.assertIn(meta["sha256_after"], variants, key)
        # v015 own status/case count sanity (read-only)
        self.assertEqual(v015["status"], "VERIFIED_LIVE_AC_2D_TWO_FOIL")
        self.assertEqual(len(v015["cases"]), 6)

    def test_saved_maxwell_and_one_d_recomputed(self):
        d = self.data
        mw_doc = json.loads(MAXWELL_SRC.read_text(encoding="utf-8"))
        extract = v016.two_foil.extract_maxwell_two_foils(mw_doc)
        stored = d["maxwell_3d_comparison"]
        re_cmp = v016.compare_femm_finest_to_maxwell(d["runs"], extract)
        self.assertTrue(re_cmp["available"])
        self.assertTrue(stored["available"])
        self.assertEqual(len(stored["rows"]), 2)
        self.assertEqual([r["frequency_hz"] for r in stored["rows"]], [400e3, 100e3])
        by_f = {r["frequency_hz"]: r for r in stored["rows"]}
        re_by_f = {r["frequency_hz"]: r for r in re_cmp["rows"]}
        for f in (400e3, 100e3):
            a, b = by_f[f], re_by_f[f]
            self.assertEqual(a["femm_v016_run_id"], b["femm_v016_run_id"])
            self.assertEqual(a["femm_mesh_copper_mm"], 0.010)
            for k in ("femm_r_ac_mean_ohm", "femm_r_ac_over_r_dc", "maxwell_r_ac_per_foil_ohm", "maxwell_r_ac_over_r_dc", "rel_diff_r_ac_over_r_dc", "rel_diff_r_ac_ohm"):
                self.assertAlmostEqual(a[k], b[k], places=12, msg=f"{f}:{k}")
            self.assertTrue(a["within_10pct"])
            self.assertLessEqual(abs(a["rel_diff_r_ac_over_r_dc"]), 0.10)
        # direct check against Maxwell source numbers
        mw_rows = {float(r["frequency_hz"]): r for r in mw_doc["results"]}
        for f in (400e3, 100e3):
            self.assertAlmostEqual(by_f[f]["maxwell_r_ac_over_r_dc"], float(mw_rows[f]["r_ac_over_r_dc_per_foil"]), places=12)
            self.assertAlmostEqual(by_f[f]["maxwell_r_ac_per_foil_ohm"], float(mw_rows[f]["r_ac_per_foil_ohm"]), places=15)
            self.assertAlmostEqual(by_f[f]["rel_diff_r_ac_over_r_dc"], (by_f[f]["femm_r_ac_over_r_dc"] - float(mw_rows[f]["r_ac_over_r_dc_per_foil"])) / float(mw_rows[f]["r_ac_over_r_dc_per_foil"]), places=12)
        self.assertAlmostEqual(by_f[400e3]["rel_diff_r_ac_over_r_dc"], -0.040641645633, places=8)
        self.assertAlmostEqual(by_f[100e3]["rel_diff_r_ac_over_r_dc"], 0.014749237383, places=8)
        self.assertIn("read-only", stored["source_note"].lower())
        self.assertEqual(stored["source_sha256"], d["source_artifacts_read_only"]["maxwell_two_foils_json"]["sha256_before"])
        # 1-D references recomputed
        for key, freq in (("400_khz", 400e3), ("100_khz", 100e3)):
            ref = v016.two_foil.two_foil_1d_references(SPEC, freq)
            stored_ref = d["one_d_references"][key]
            for k in ("f_r_dowell_m1", "f_r_symmetric_slab", "f_r_symmetric_slab_layer_solver", "skin_depth_m", "penetration_ratio_delta"):
                self.assertAlmostEqual(stored_ref[k], ref[k], places=10, msg=f"{key}:{k}")
            self.assertLess(stored_ref["l1_layer_solver_vs_closed_form_rel"], 1e-9)
            finest_r = by_f[freq]["femm_r_ac_mean_ohm"] / R_DC
            self.assertAlmostEqual(stored_ref["f_r_femm_2d"], finest_r, places=10)
            self.assertAlmostEqual(stored_ref["rel_diff_femm_vs_dowell_m1"], (finest_r - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=10)
            self.assertAlmostEqual(stored_ref["rel_diff_femm_vs_symmetric_slab"], (finest_r - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=10)
            self.assertTrue(stored_ref["femm_between_1d_brackets"])

    def test_saved_validation_cleanup_sizes_and_markdown(self):
        d = self.data
        checks = d["validation_checks"]
        self.assertEqual(len(checks), 20)
        self.assertEqual(len({c["name"] for c in checks}), 20)
        self.assertTrue(all(c["gating"] for c in checks))
        self.assertEqual([c["name"] for c in checks if not c["passed"]], [])
        names = {c["name"] for c in checks}
        self.assertIn("reproducibility_vs_v015_passed", names)
        self.assertIn("air_mesh_sensitivity_within_threshold", names)
        self.assertIn("copper_400khz_finest_two_within_threshold", names)
        # raw cleanup manifest
        raw = d["raw_cleanup"]
        self.assertTrue(raw["all_deleted"])
        self.assertTrue(raw["completed"])
        self.assertTrue(raw["tmp_root_removed"])
        self.assertFalse(raw["tmp_root_exists_after_cleanup"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertEqual(raw["status"], "deleted_after_hash_manifest")
        self.assertEqual(raw["file_count"], 18)
        self.assertEqual(len(raw["files"]), 18)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 10_000_000)
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        self.assertEqual(
            {f["relative_path"] for f in raw["files"]},
            {f"{rid}{ext}" for rid in self.runs for ext in (".fem", ".ans")},
        )
        self.assertEqual({Path(f["relative_path"]).suffix for f in raw["files"]}, {".fem", ".ans"})
        for f in raw["files"]:
            self.assertEqual(Path(f["relative_path"]).name, f["relative_path"])
            self.assertTrue(f["deleted"])
            self.assertGreater(f["bytes"], 0)
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX)
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertFalse(Path(raw["temp_root"]).exists())
        self.assertEqual(Path(raw["temp_root"]), v016.DEFAULT_TEMP_ROOT)
        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        # repository compactness
        self.assertLess(ART_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(ART_MD.stat().st_size, MAX_MD_BYTES)
        self.assertGreater(ART_JSON.stat().st_size, 10_000)
        self.assertEqual(d["artifacts_written"]["json"], "artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json")
        self.assertEqual(d["artifacts_written"]["md"], "artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.md")
        # markdown matches JSON numbers
        md = self.md
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("two_foil_convergence_v016.json", md)
        self.assertIn("全部删除：`True`", md)
        self.assertIn(str(raw["total_bytes"]), md)
        for r in d["runs"]:
            self.assertIn(r["run_id"], md)
        for f in raw["files"]:
            self.assertIn(f["sha256"], md)
        for meta in d["source_artifacts_read_only"].values():
            self.assertIn(meta["sha256_before"], md)
        for key in ("400_khz", "100_khz"):
            ft = d["copper_mesh_convergence"][key]["finest_two"]
            self.assertIn(f"{ft['abs_rel_change'] * 100:.4f}%", md)
            self.assertIn(f"{ft['to_r_ac_mean_ohm'] * 1e3:.6f}", md)
        self.assertIn(f"{d['air_mesh_sensitivity']['rel_change'] * 100:+.4f}%", md)
        self.assertIn(f"{d['wide_box_sensitivity']['rel_change'] * 100:+.4f}%", md)
        for row in d["maxwell_3d_comparison"]["rows"]:
            self.assertIn(f"{row['rel_diff_r_ac_over_r_dc'] * 100:+.2f}%", md)
        for p in d["reproducibility_vs_v015"]["pairs"]:
            self.assertIn(p["v015_case_id"], md)
            self.assertIn(p["v016_run_id"], md)
        # table layout: every contiguous table has uniform cell count and a proper separator row
        table: list[str] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                table.append(line)
            else:
                if table:
                    widths = {len(row.replace("\\|", "\x00").split("|")) - 2 for row in table}
                    self.assertEqual(len(widths), 1, msg=f"inconsistent widths {widths}: {table[0][:100]}")
                    self.assertGreaterEqual(widths.pop(), 4)
                    sep = [c.strip() for c in table[1].replace("\\|", "\x00").split("|")[1:-1]]
                    self.assertTrue(all(set(c) <= set("-:") and "-" in c for c in sep), msg=table[1])
                table = []


# ---------------------------------------------------------------------------
# Opt-in real FEMM run (never writes artifacts/, temp only)
# ---------------------------------------------------------------------------


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_TWO_FOIL_CONV") == "1",
    "set PMDOS_RUN_FEMM_TWO_FOIL_CONV=1 to run the real FEMM two-foil convergence study",
)
class TestFemmTwoFoilConvergenceLiveOptIn(unittest.TestCase):
    def test_real_femm_two_foil_convergence_runs_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = v016.DEFAULT_TEMP_ROOT.parent
        base.mkdir(parents=True, exist_ok=True)
        run_tmp = Path(tempfile.mkdtemp(prefix="optin_two_foil_conv_", dir=str(base)))
        try:
            before = sorted(p.name for p in ARTIFACT_DIR.iterdir()) if ARTIFACT_DIR.exists() else []
            res = v016.run_two_foil_convergence(temp_root=run_tmp, write_artifacts=False)
            self.assertEqual(res["status"], v016.STATUS_VERIFIED, res.get("status_rationale"))
            self.assertEqual(res["errors"], [])
            self.assertEqual(res["skipped_runs"], [])
            self.assertEqual(len(res["runs"]), 9)
            self.assertTrue(all(r["solved"] and r["checks"]["passed"] for r in res["runs"]))
            self.assertTrue(res["copper_mesh_convergence"]["400_khz"]["converged"])
            self.assertTrue(res["copper_mesh_convergence"]["100_khz"]["converged"])
            self.assertTrue(res["air_mesh_sensitivity"]["passed"])
            self.assertTrue(res["wide_box_sensitivity"]["passed"])
            self.assertTrue(res["reproducibility_vs_v015"]["passed"])
            self.assertTrue(all(c["passed"] for c in res["validation_checks"]))
            self.assertTrue(res["raw_cleanup"]["all_deleted"])
            self.assertEqual(res["raw_cleanup"]["file_count"], 18)
            self.assertFalse(res["raw_cleanup"]["tmp_root_exists_after_cleanup"])
            self.assertFalse(Path(res["raw_cleanup"]["run_dir"]).exists())
            self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
            for meta in res["source_artifacts_read_only"].values():
                self.assertTrue(meta["unchanged"])
            after = sorted(p.name for p in ARTIFACT_DIR.iterdir()) if ARTIFACT_DIR.exists() else []
            self.assertEqual(before, after)  # live test never writes into artifacts/
        finally:
            shutil.rmtree(run_tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
