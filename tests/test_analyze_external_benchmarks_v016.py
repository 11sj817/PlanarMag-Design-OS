"""Offline, read-only tests for the V0.1.6 external benchmark usability assessment.

Covers ``scripts/analyze_external_benchmarks_v016.py`` and its delivered artifacts
``artifacts/validation/external_benchmark_usability_v016.{json,md}``.

Default tests never run FEMM/AEDT/FastHenry/HFSS/LitzGen, never touch the network
and never write the repository's main data:
  * pure formula / parser tests (spiral centreline length, error stats, .tab
    parser rejection paths, P55 symmetric-slab identity);
  * manifest loading / SHA-256 pinning / verified local-file access;
  * synthetic end-to-end fixture in temporary directories (all 7 dataset
    analyzers exercised on tiny fixtures with valid hashes) + JSON size cap +
    CLI success/failure + no partial output on error;
  * missing/corrupt file handling on synthetic and copied real inputs
    (missing manifest, bad SHA, invalid JSON/schema, missing/oversized/hash-
    mismatched local files, corrupt .tab, tampered selected row, README lacking
    expected phrases, tampered P55 value, JLC via accounting mismatch);
  * delivered-artifact audit: deterministic re-derivation from the real pinned
    manifest into a temp dir, independent re-parse of the FBW .tab tables,
    independent recomputation of P55 / JLCPCB / P67 numbers with the
    analytical modules, counts / range / status checks, all records remain
    UNVERIFIED_EXTERNAL_REFERENCE, hardware NOT_RELEASED, no absolute host
    paths, inputs unchanged (SHA-256 before/after).

Passing these tests proves only software/data-assessment behaviour and that the
delivered artifact is in sync with the pinned V0.1.5 manifest; it does NOT
validate any external reference, any solver result or any hardware design.
"""

from __future__ import annotations

import cmath
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity, foil_dc_resistance  # noqa: E402
from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.core.constants import COPPER_ALPHA_20_PER_K  # noqa: E402
from planarmag.solvers.dowell.engine import dowell_foil_factor  # noqa: E402

_MOD_NAME = "pmdos_analyze_external_benchmarks_v016"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "analyze_external_benchmarks_v016.py")
assert _SPEC is not None and _SPEC.loader is not None
analyze = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = analyze
_SPEC.loader.exec_module(analyze)

MANIFEST_JSON = ROOT / "datasets" / "external" / "planar3d_benchmarks_v015.json"
ARTIFACT_JSON = ROOT / "artifacts" / "validation" / "external_benchmark_usability_v016.json"
ARTIFACT_MD = ROOT / "artifacts" / "validation" / "external_benchmark_usability_v016.md"
EXT_DIR = ROOT / "datasets" / "external"
VSTATUS = "UNVERIFIED_EXTERNAL_REFERENCE"

FBW_README = (
    "# Data Files\n"
    "| Prefix | Source |\n"
    "| `ansys_` | ANSYS Maxwell / Simplorer FEA simulations |\n"
    "| `ansys_fr_vs_freq_fbw.tab` | FBW winding AC loss vs frequency + copper thickness |\n"
    "| `ansys_fr_vs_freq_int.tab` | INT winding AC loss vs frequency + copper thickness |\n"
)

TAB_HEADER = '"oz []"\t"Freq [kHz]"\t"SolidLoss [W]"\n'
TAB_FBW = TAB_HEADER + "1\t0.2\t6.0\n1\t1.0\t6.1\n2\t0.2\t3.0\n2\t1.0\t3.2\n"
TAB_INT = TAB_HEADER + "1\t0.2\t6.5\n1\t1.0\t7.0\n2\t0.2\t3.25\n2\t1.0\t3.9\n"
FBW_REL = "planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab"
INT_REL = "planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab"
README_REL = "planar3d/sources/FBW-open/data_README.md"
JLC_WRAPPER_REL = "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json"


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def minimal_jlc_fixture() -> tuple[dict, dict[str, bytes]]:
    size_mm, turns, w_mm, s_mm, shape = 10.0, 2, 0.2, 0.2, "rect"
    l_layer = 4.0 * turns * (size_mm * 1e-3 - w_mm * 1e-3 - (w_mm + s_mm) * 1e-3 * (turns - 1))
    rho = copper_resistivity(20.0, rho20_ohm_m=1.7241e-8, alpha20_per_k=COPPER_ALPHA_20_PER_K)
    r_trace = foil_dc_resistance(l_layer * 8, w_mm * 1e-3, 70e-6, rho_ohm_m=rho) * 1e3
    via_r = 1.2090443739536707
    r_pred = r_trace * 1.004
    r_fh = r_pred + via_r
    gaps = [130.0, 260.0, 130.0, 260.0, 130.0, 260.0, 130.0]
    suffix = "L_rect_maxL_10x10mm_N2"
    wrapper = {
        "records": [
            {
                "meta": {"stackup_dielectric_gaps_um": gaps},
                "cases": [{"case": suffix, "n_vias": 9, "via_barrels_in_series": 7}],
                "rows": [{"case": suffix, "R_dc_pred_mohm": r_pred, "R_dc_pred_plus_vias_mohm": r_pred + via_r}],
            }
        ]
    }
    ds = {
        "dataset_id": "kicad_pcb_magnetics_jlcpcb_8l_fasthenry",
        "title": "fixture",
        "source_repo": "fixture",
        "commit": "0" * 40,
        "license": "MIT",
        "evidence_type": "3D_PEEC_SIMULATION_EXTERNAL",
        "case_count": 1,
        "context": {
            "meta": {
                "stackup_cu_um": [70.0] * 8,
                "copper_rho_20_ohm_m": 1.7241e-8,
                "T_cu_C": 20.0,
                "via_plating_um": 25.0,
                "stackup_dielectric_gaps_um": gaps,
            },
            "frequencies_hz": [0, 100000.0, 1000000.0, 5000000.0],
        },
    }
    case = {
        "case_id": f"kicad_jlcpcb8l__{suffix}",
        "dataset_id": "kicad_pcb_magnetics_jlcpcb_8l_fasthenry",
        "evidence_type": "3D_PEEC_SIMULATION_EXTERNAL",
        "verification_status": VSTATUS,
        "shape": shape,
        "size_mm": size_mm,
        "variant": "maxL",
        "turns_per_layer": turns,
        "total_turns": turns * 8,
        "w_mm": w_mm,
        "s_mm": s_mm,
        "R_dc_pred_mohm": r_pred,
        "R_dc_fh_mohm": r_fh,
        "via_barrel_R_mohm": via_r,
        "R_dc_pred_plus_vias_mohm": r_pred + via_r,
        "ac_100k_status": "ok",
        "ac_1M_status": "ok",
        "ac_5M_status": "ok",
    }
    aux = {JLC_WRAPPER_REL: json.dumps(wrapper).encode("utf-8")}
    return {"datasets": [ds], "cases": [case]}, aux


def minimal_p66_fixture() -> dict:
    delta, freq, rho = 1.05, 1.0e6, 1.7241e-8
    z = complex(delta, delta)
    fr_exact = ((z / 2.0) / cmath.tanh(z / 2.0)).real
    fr_dow = (z / cmath.tanh(z)).real
    ds = {
        "dataset_id": "kicad_pcb_magnetics_p66_p70_mhz_validation",
        "title": "fixture",
        "source_repo": "fixture",
        "commit": "0" * 40,
        "license": "MIT",
        "evidence_type": "MIXED",
        "case_count": 3,
        "context": {
            "p55_p64": {
                "p55_analytic": [
                    {
                        "freq_hz": freq,
                        "delta_ratio": delta,
                        "fr_exact_fb": fr_exact,
                        "fr_dowell_m05": fr_exact,
                        "fr_dowell_m10": fr_dow,
                    }
                ]
            }
        },
        "caveats": ["P67 geometry: 1-layer 17-turn square spiral 51 mm OD, 1 mm w, 0.25 mm s, 140 um Cu, 1.3 mm FR-4"],
    }
    cases = [
        {
            "case_id": "fx_p55",
            "dataset_id": ds["dataset_id"],
            "evidence_type": "ANALYTICAL_1D_REFERENCE",
            "verification_status": VSTATUS,
            "paper": "P55",
            "metric": "F_R",
            "frequency_hz": freq,
            "reference_value": fr_exact,
            "repo_analytic_engine_value": fr_exact,
        },
        {
            "case_id": "fx_p67_rdc",
            "dataset_id": ds["dataset_id"],
            "evidence_type": "PAPER_SECONDARY_TRANSCRIPTION",
            "verification_status": VSTATUS,
            "paper": "P67",
            "metric": "R_dc",
            "frequency_hz": 0.0,
            "reference_value": 0.25,
            "fasthenry_or_fem_value": 0.256082,
            "repo_analytic_engine_value": 0.256084,
        },
        {
            "case_id": "fx_p67_l",
            "dataset_id": ds["dataset_id"],
            "evidence_type": "PAPER_SECONDARY_TRANSCRIPTION",
            "verification_status": VSTATUS,
            "paper": "P67",
            "metric": "L_free",
            "frequency_hz": 1.0e6,
            "reference_value": 8.73,
        },
    ]
    return {"datasets": [ds], "cases": cases}


def minimal_published_fixture() -> dict:
    ds = {
        "dataset_id": "kicad_pcb_magnetics_published_benchmarks",
        "title": "fixture",
        "source_repo": "fixture",
        "commit": "0" * 40,
        "license": "MIT",
        "evidence_type": "MIXED",
        "case_count": 2,
    }
    cases = [
        {
            "case_id": "fx_spiral2l",
            "dataset_id": ds["dataset_id"],
            "evidence_type": "3D_PEEC_SIMULATION_SECONDARY",
            "verification_status": VSTATUS,
            "benchmark_id": "spiral2l_20mm_5mhz",
            "outer_diameter_m": 0.02,
            "turns_per_layer": 5,
            "trace_width_m": 0.0006,
            "trace_spacing_m": 0.0003,
            "num_layers": 2,
            "copper_oz": 2.0,
            "temp_c": 25.0,
            "ref_rdc_ohm": 0.264,
        },
        {
            "case_id": "fx_ouyang",
            "dataset_id": ds["dataset_id"],
            "evidence_type": "PAPER_EXPERIMENT_SECONDARY",
            "verification_status": VSTATUS,
            "benchmark_id": "ouyang2012_psps",
            "ref_rdc_ohm": 0.00614,
            "ref_rac_ohm": 0.00914,
            "freq_hz": 50000.0,
        },
    ]
    return {"datasets": [ds], "cases": cases}


def fbw_cases(did: str, suffix: str) -> list[dict]:
    base = "fbw_open_fbw" if did.endswith("_fbw") else "fbw_open_int"
    return [
        {
            "case_id": f"{base}_oz1_0p2khz",
            "dataset_id": did,
            "evidence_type": "FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION",
            "verification_status": VSTATUS,
            "winding": "FBW" if did.endswith("_fbw") else "INT",
            "copper_thickness_oz": 1.0,
            "frequency_khz": 0.2,
            "solid_loss_w": 6.0 if did.endswith("_fbw") else 6.5,
            "tab_line": 2,
            "tab_header": ["oz []", "Freq [kHz]", "SolidLoss [W]"],
        },
        {
            "case_id": f"{base}_oz1_1mhz",
            "dataset_id": did,
            "evidence_type": "FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION",
            "verification_status": VSTATUS,
            "winding": "FBW" if did.endswith("_fbw") else "INT",
            "copper_thickness_oz": 1.0,
            "frequency_khz": 1.0,
            "solid_loss_w": 6.1 if did.endswith("_fbw") else 7.0,
            "tab_line": 3,
            "tab_header": ["oz []", "Freq [kHz]", "SolidLoss [W]"],
        },
    ]


def minimal_fbw_fixture() -> tuple[dict, dict[str, bytes]]:
    datasets = []
    cases = []
    for did, first, last in (
        ("fbw_open_ansys_fr_vs_freq_fbw", {"1": 6.0, "2": 3.0}, {"1": 6.1, "2": 3.2}),
        ("fbw_open_ansys_fr_vs_freq_int", {"1": 6.5, "2": 3.25}, {"1": 7.0, "2": 3.9}),
    ):
        datasets.append(
            {
                "dataset_id": did,
                "title": "fixture",
                "source_repo": "fixture",
                "commit": "0" * 40,
                "license": "MIT",
                "evidence_type": "FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION",
                "case_count": 2,
                "context": {
                    "header": ["oz []", "Freq [kHz]", "SolidLoss [W]"],
                    "numeric_rows": 4,
                    "oz_values": [1.0, 2.0],
                    "points_per_oz": 2,
                    "frequency_khz_min": 0.2,
                    "frequency_khz_max": 1.0,
                    "first_row_loss_w_by_oz": first,
                    "last_row_loss_w_by_oz": last,
                },
            }
        )
        cases.extend(fbw_cases(did, "fixture"))
    aux = {
        FBW_REL: TAB_FBW.encode("utf-8"),
        INT_REL: TAB_INT.encode("utf-8"),
        README_REL: FBW_README.encode("utf-8"),
    }
    return {"datasets": datasets, "cases": cases}, aux


def minimal_litzgen_fixture() -> dict:
    ds = {
        "dataset_id": "litzgen_paper_coil_validation",
        "title": "fixture",
        "source_repo": "fixture",
        "commit": "0" * 40,
        "license": "MIT",
        "evidence_type": "MIXED",
        "case_count": 5,
        "context": {
            "paper_coil_parameters": {
                "d_out": 160.0,
                "d_in": 69.0,
                "n_turns": 5.0,
                "n_cols": 4,
                "strand_width": 0.8,
                "strand_gap": 0.2,
                "stackup": {"n_layers": 4, "copper_thickness": 0.07, "dielectric": [0.4, 0.5, 0.4]},
                "via": {"drill": 0.2, "pad": 0.45, "plating": 0.02},
                "turn_gap": None,
            }
        },
    }
    base = {"dataset_id": ds["dataset_id"], "evidence_type": "MIXED", "verification_status": VSTATUS}
    f = 6.78e6
    cases = [
        dict(base, case_id="fx_l", quantity="inductance", frequency_hz=f, paper_calculated_uh=3.25,
             paper_hfss_uh=3.33, paper_measured_uh=3.44, litzgen_predicted_uh=3.475),
        dict(base, case_id="fx_esr", quantity="esr", frequency_hz=f, paper_hfss_mohm=383.0,
             paper_measured_mohm=425.0, litzgen_predicted_mohm=345.0),
        dict(base, case_id="fx_q", quantity="Q", frequency_hz=f, paper_hfss_q=369.0,
             paper_measured_q=344.5, litzgen_predicted_q=429.0),
        dict(base, case_id="fx_band", quantity="esr_frequency_band", frequency_start_hz=6.4e6, frequency_end_hz=7.2e6,
             paper_measured_esr_start_mohm=347.0, paper_measured_esr_end_mohm=552.0, paper_measured_change_pct=59.0,
             litzgen_predicted_esr_start_mohm=335.0, litzgen_predicted_esr_end_mohm=356.0, litzgen_predicted_change_pct=6.0),
        dict(base, case_id="fx_via", record_type="via_barrel_model_parameter", evidence_type="THIRD_PARTY_MODEL_VALUE",
             resistance_per_via_mohm=0.83, source_row_text="0.83 mOhm per via"),
    ]
    return {"datasets": [ds], "cases": cases}


def minimal_pyetk_fixture() -> dict:
    ds = {
        "dataset_id": "ansys_pyetk_planar_configs",
        "title": "fixture",
        "source_repo": "fixture",
        "commit": "0" * 40,
        "license": "Apache-2.0",
        "evidence_type": "SIMULATION_INPUT_CONFIG",
        "case_count": 2,
    }
    cases = [
        {
            "case_id": "fx_pyetk_config",
            "dataset_id": ds["dataset_id"],
            "evidence_type": "SIMULATION_INPUT_CONFIG",
            "verification_status": VSTATUS,
            "record_type": "solver_input_config_reference",
            "core": {"model": "EP20", "material": "3F3"},
            "layer_summary": [
                {"turns": 2, "width_mm": 0.5, "height_mm": 0.07, "turns_distance_mm": 0.3},
                {"turns": 3, "width_mm": 0.5, "height_mm": 0.07, "turns_distance_mm": 0.3},
            ],
            "analysis_setup": {
                "adaptive_frequency": 5.0e5,
                "frequency_sweep": {"start_frequency": 1000.0, "stop_frequency": 1.0e6, "samples": 3},
                "number_passes": 5,
                "percentage_error": 1.0,
            },
            "circuit": {"excitation": {"type": "voltage", "value": 1.0}},
            "copper_conductivity_s_per_m": 58000000.0,
        },
        {
            "case_id": "fx_pyetk_volume",
            "dataset_id": ds["dataset_id"],
            "evidence_type": "UNIT_TEST_ASSERTION",
            "verification_status": VSTATUS,
            "record_type": "unit_test_expected_geometry_value",
            "related_config": "EI_planar_rectangular.json",
            "expected_winding_volume": 28.413999191615822,
            "tolerance_expression": "round(abs(winding.volume - expected), 4) < 1e-5",
            "unit_note": "unit not stated in test - UNVERIFIED",
        },
    ]
    return {"datasets": [ds], "cases": cases}


def full_synthetic_parts() -> tuple[dict, dict[str, bytes]]:
    parts: list[tuple[dict, dict[str, bytes]]] = []
    jlc_m, jlc_aux = minimal_jlc_fixture()
    parts.append((jlc_m, jlc_aux))
    parts.append((minimal_p66_fixture(), {}))
    parts.append((minimal_published_fixture(), {}))
    fbw_m, fbw_aux = minimal_fbw_fixture()
    parts.append((fbw_m, fbw_aux))
    parts.append((minimal_litzgen_fixture(), {}))
    parts.append((minimal_pyetk_fixture(), {}))
    datasets: list[dict] = []
    cases: list[dict] = []
    aux: dict[str, bytes] = {}
    for m, a in parts:
        datasets.extend(m["datasets"])
        cases.extend(m["cases"])
        aux.update(a)
    manifest = {
        "schema_version": "planar3d-benchmarks-v015",
        "manifest_id": "synthetic_fixture_v016",
        "generated_at": "2026-12-28T00:00:00Z",
        "retrieved_at": "2026-12-28T00:00:00Z",
        "datasets": datasets,
        "cases": cases,
    }
    return manifest, aux


def write_fixture(tmp: str | Path, manifest: dict, aux: dict[str, bytes], *, manifest_name: str = "planar3d_benchmarks_v015.json") -> tuple[Path, str]:
    root = Path(tmp)
    root.mkdir(parents=True, exist_ok=True)
    for rel, raw in aux.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    manifest = copy.deepcopy(manifest)
    manifest.setdefault("schema_version", "planar3d-benchmarks-v015")
    manifest.setdefault("manifest_id", "synthetic_fixture_v016")
    manifest.setdefault("generated_at", "2026-12-28T00:00:00Z")
    manifest["local_files"] = [{"path": rel, "bytes": len(raw), "sha256": sha256_bytes(raw)} for rel, raw in aux.items()]
    manifest_path = root / manifest_name
    raw_manifest = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    manifest_path.write_bytes(raw_manifest)
    return manifest_path, sha256_bytes(raw_manifest)


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------


class TestPureFunctions(unittest.TestCase):
    def test_spiral_layer_length_rect_and_circle(self) -> None:
        # Rect: 4*N*(S - w - (w+s)*(N-1)) = 4*11*(0.0125 - 0.0002 - 0.0004*10) = 0.3652 m
        rect = analyze._spiral_layer_length_m("rect", 12.5e-3, 11, 0.2e-3, 0.2e-3)
        self.assertAlmostEqual(rect, 4 * 11 * (12.5e-3 - 0.2e-3 - 0.4e-3 * 10), places=15)
        self.assertAlmostEqual(rect, 0.3652, places=12)
        circle = analyze._spiral_layer_length_m("circle", 12.5e-3, 10, 0.2e-3, 0.24e-3)
        self.assertAlmostEqual(circle, math.pi * 10 * (12.5e-3 - 0.2e-3 - 0.44e-3 * 9), places=15)
        self.assertAlmostEqual(circle, math.pi * 10 * (12.3e-3 - 3.96e-3), places=15)

    def test_spiral_layer_length_rejects_bad_shape_and_nonpositive(self) -> None:
        with self.assertRaises(analyze.ExternalBenchmarkDataError):
            analyze._spiral_layer_length_m("hexagon", 10e-3, 2, 0.2e-3, 0.2e-3)
        with self.assertRaises(analyze.ExternalBenchmarkDataError):
            # 100 turns * 0.4 mm pitch cannot fit in a 10 mm footprint.
            analyze._spiral_layer_length_m("rect", 10e-3, 100, 0.2e-3, 0.2e-3)

    def test_error_stats(self) -> None:
        stats = analyze._error_stats([1.0, -3.0, 2.0], ["a", "b", "c"])
        self.assertEqual(stats["n"], 3)
        self.assertAlmostEqual(stats["mean_signed_pct"], 0.0)
        self.assertAlmostEqual(stats["mean_abs_pct"], 2.0)
        self.assertAlmostEqual(stats["median_abs_pct"], 2.0)
        self.assertAlmostEqual(stats["max_abs_pct"], 3.0)
        self.assertEqual(stats["max_abs_case_id"], "b")
        self.assertEqual(stats["min_signed_pct"], -3.0)
        self.assertEqual(stats["max_signed_pct"], 2.0)
        self.assertEqual(analyze._error_stats([], []), {"n": 0})

    def test_p55_symmetric_slab_identity_independent(self) -> None:
        # Recompute a synthetic P55 row against the direct complex formula.
        delta, freq, rho = 1.5, 2.0e6, 1.7241e-8
        z = complex(delta, delta)
        fr_exact = ((z / 2.0) / cmath.tanh(z / 2.0)).real
        fr_dow = (z / cmath.tanh(z)).real
        row = {
            "freq_hz": freq,
            "delta_ratio": delta,
            "fr_exact_fb": fr_exact,
            "fr_dowell_m05": fr_exact,
            "fr_dowell_m10": fr_dow,
        }
        rec = analyze._recompute_p55_row(row, rho)
        self.assertLess(abs(rec["rel_diff_symmetric_l0_vs_exact_fb"]), 1e-12)
        self.assertLess(abs(rec["rel_diff_dowell_m1_l0_vs_stored"]), 1e-12)
        self.assertAlmostEqual(rec["fr_symmetric_slab_l0"], fr_exact, places=12)
        self.assertAlmostEqual(rec["fr_dowell_m1_l0"], fr_dow, places=12)
        # The L0 eddy slab at half thickness must equal the symmetric formula for any rho.
        h = rec["thickness_for_delta_m"]
        self.assertAlmostEqual(slab_ac_resistance_factor(h / 2.0, freq, rho), fr_exact, places=12)
        self.assertAlmostEqual(dowell_foil_factor(h, freq, 1, rho), fr_dow, places=12)

    def test_p55_r_compute_rejects_nonpositive(self) -> None:
        with self.assertRaises(analyze.ExternalBenchmarkDataError):
            analyze._recompute_p55_row({"freq_hz": 0.0, "delta_ratio": 1.0, "fr_exact_fb": 1.0, "fr_dowell_m10": 1.0}, 1.7e-8)

    def test_fbw_tab_parser_valid_and_rejections(self) -> None:
        parsed = analyze.parse_fbw_tab(TAB_FBW.encode("utf-8"), "fixture.tab")
        self.assertEqual(parsed["header"], ["oz []", "Freq [kHz]", "SolidLoss [W]"])
        self.assertEqual(parsed["oz_values"], [1, 2])
        self.assertEqual(parsed["points_per_oz"], 2)
        self.assertEqual(parsed["frequency_khz_grid"], [0.2, 1.0])
        self.assertEqual(len(parsed["rows"]), 4)
        self.assertEqual(parsed["by_oz"][2][1]["solid_loss_w"], 3.2)
        bad_inputs = [
            b"",  # empty
            b"a\tb\tc\n1\t0.2\t1.0\n1\t1.0\t1.1\n",  # bad header
            (TAB_HEADER + "1\t0.2\n").encode(),  # missing column
            (TAB_HEADER + "x\t0.2\t1.0\n1\t1.0\t1.1\n").encode(),  # non-numeric
            (TAB_HEADER + "1\t0.2\tnan\n1\t1.0\t1.1\n").encode(),  # non-finite
            (TAB_HEADER + "1\t0.2\t-1.0\n1\t1.0\t1.1\n").encode(),  # non-positive loss
            (TAB_HEADER + "1.5\t0.2\t1.0\n").encode(),  # non-integer oz
            (TAB_HEADER + "1\t0.2\t1.0\n1\t0.1\t1.1\n").encode(),  # non-increasing grid
            (TAB_HEADER + "1\t0.2\t1.0\n1\t1.0\t1.1\n2\t0.2\t2.0\n").encode(),  # unequal grid
            (TAB_HEADER + "1\t0.2\t1.0\n").encode(),  # only one point
        ]
        for raw in bad_inputs:
            with self.assertRaises(analyze.ExternalBenchmarkDataError, msg=raw[:80]):
                analyze.parse_fbw_tab(raw, "bad.tab")

    def test_validators(self) -> None:
        self.assertEqual(analyze._num(1, "x"), 1.0)
        self.assertEqual(analyze._pos(1.5, "x"), 1.5)
        self.assertEqual(analyze._nonneg(0.0, "x"), 0.0)
        self.assertEqual(analyze._int_ge(3, "x", 1), 3)
        for fn, args in (
            (analyze._num, (float("nan"), "x")),
            (analyze._num, (True, "x")),
            (analyze._pos, (0.0, "x")),
            (analyze._nonneg, (-1.0, "x")),
            (analyze._int_ge, (0, "x", 1)),
            (analyze._int_ge, (True, "x", 1)),
        ):
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                fn(*args)


# ---------------------------------------------------------------------------
# Manifest loading, SHA-256 pinning, verified local files
# ---------------------------------------------------------------------------


class TestManifestAndLocalFiles(unittest.TestCase):
    def test_real_manifest_pinned_sha_and_structure(self) -> None:
        manifest, digest = analyze.load_manifest(MANIFEST_JSON)
        self.assertEqual(digest, analyze.PINNED_MANIFEST_SHA256)
        self.assertEqual(digest, sha256_file(MANIFEST_JSON))
        self.assertEqual(manifest["schema_version"], "planar3d-benchmarks-v015")
        self.assertEqual(len(manifest["datasets"]), 7)
        self.assertEqual(len(manifest["cases"]), 114)

    def test_missing_manifest_raises_file_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                analyze.load_manifest(Path(td) / "absent.json")

    def test_sha_mismatch_and_bad_json_and_schema(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "m.json"
            p.write_text("{}", encoding="utf-8")
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.load_manifest(p, expected_sha256="0" * 64)
            (Path(td) / "bad.json").write_bytes(b"{not json")
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.load_manifest(Path(td) / "bad.json", expected_sha256=None)
            (Path(td) / "arr.json").write_text("[]", encoding="utf-8")
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.load_manifest(Path(td) / "arr.json", expected_sha256=None)
            (Path(td) / "schema.json").write_text(
                json.dumps({"schema_version": "other", "datasets": [], "cases": []}), encoding="utf-8"
            )
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.load_manifest(Path(td) / "schema.json", expected_sha256=None)
            raw = json.dumps({"schema_version": "planar3d-benchmarks-v015", "datasets": [], "cases": []}).encode()
            (Path(td) / "ok.json").write_bytes(raw)
            manifest, digest = analyze.load_manifest(Path(td) / "ok.json", expected_sha256=sha256_bytes(raw).upper())
            self.assertEqual(digest, sha256_bytes(raw))
            self.assertEqual(manifest["cases"], [])

    def test_verify_local_file_checks_path_bytes_sha(self) -> None:
        raw = b"abc"
        manifest = {"local_files": [{"path": "d/x.txt", "bytes": 3, "sha256": sha256_bytes(raw)}]}
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "d").mkdir()
            (Path(td) / "d" / "x.txt").write_bytes(raw)
            self.assertEqual(analyze.verify_local_file(manifest, td, "d/x.txt"), raw)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.verify_local_file(manifest, td, "d/other.txt")  # not listed
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.verify_local_file(manifest, td, "../x.txt")  # traversal
            with self.assertRaises(FileNotFoundError):
                (Path(td) / "d" / "x.txt").unlink()
                analyze.verify_local_file(manifest, td, "d/x.txt")
            (Path(td) / "d" / "x.txt").write_bytes(b"abd")  # wrong bytes & sha
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.verify_local_file(manifest, td, "d/x.txt")
            wrong_size = {"local_files": [{"path": "d/x.txt", "bytes": 99, "sha256": sha256_bytes(raw)}]}
            (Path(td) / "d" / "x.txt").write_bytes(raw)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.verify_local_file(wrong_size, td, "d/x.txt")
            wrong_sha = {"local_files": [{"path": "d/x.txt", "bytes": 3, "sha256": "f" * 64}]}
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.verify_local_file(wrong_sha, td, "d/x.txt")

    def test_local_file_store_caches_and_lists_verified_entries(self) -> None:
        raw = b"hello"
        manifest = {"local_files": [{"path": "a/b.txt", "bytes": 5, "sha256": sha256_bytes(raw)}]}
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "a").mkdir()
            (Path(td) / "a" / "b.txt").write_bytes(raw)
            store = analyze.LocalFileStore(manifest, td)
            self.assertEqual(store.read_text("a/b.txt"), "hello")
            self.assertEqual(store.read_bytes("a/b.txt"), raw)
            self.assertEqual(store.verified_entries(), [{"path": "a/b.txt", "bytes": 5, "sha256": sha256_bytes(raw)}])


# ---------------------------------------------------------------------------
# Synthetic end-to-end + error paths
# ---------------------------------------------------------------------------


class TestSyntheticEndToEnd(unittest.TestCase):
    def test_full_synthetic_manifest_end_to_end(self) -> None:
        manifest, aux = full_synthetic_parts()
        with tempfile.TemporaryDirectory() as td:
            rule = Path(td) / "inputs"
            rule.mkdir()
            mp, digest = write_fixture(rule, manifest, aux)
            out_json = Path(td) / "out.json"
            out_md = Path(td) / "out.md"
            before = {str(p.relative_to(rule)): sha256_file(p) for p in rule.rglob("*") if p.is_file()}
            result = analyze.run_analysis(mp, out_json, out_md, expected_sha256=digest)
            after = {str(p.relative_to(rule)): sha256_file(p) for p in rule.rglob("*") if p.is_file()}
            self.assertEqual(before, after)  # inputs unchanged
            self.assertEqual(result["source_manifest"]["sha256"], digest)
            self.assertTrue(result["source_manifest"]["sha256_matches_expected"])
            self.assertTrue(out_json.is_file() and out_md.is_file())
            self.assertLessEqual(out_json.stat().st_size, analyze.MAX_JSON_BYTES)
            self.assertEqual(json.loads(out_json.read_text(encoding="utf-8")), result)

            s = result["summary"]
            self.assertEqual(s["dataset_count"], 7)
            self.assertEqual(
                s["classification_counts"],
                {
                    analyze.CLASS_EXACT: 1,
                    analyze.CLASS_APPROX: 2,
                    analyze.CLASS_NOT_COMPUTABLE: 13,
                    analyze.CLASS_INPUT_ONLY: 1,
                },
            )
            self.assertEqual(s["case_count"], 17)
            self.assertEqual(s["l0_recomputed_case_count"], 3)
            self.assertTrue(s["all_external_records_unverified_reference"])
            self.assertEqual(s["hardware_status"], "NOT_RELEASED")
            self.assertTrue(all(c["verification_status"] == VSTATUS for c in result["cases"]))

            by_id = {c["case_id"]: c for c in result["cases"]}
            # P55 exact
            self.assertEqual(by_id["fx_p55"]["classification"], analyze.CLASS_EXACT)
            self.assertLess(abs(by_id["fx_p55"]["recompute"]["rel_diff_vs_reference"]), 1e-9)
            self.assertFalse(by_id["fx_p55"]["recompute"]["validation"])
            # P67 approx
            self.assertEqual(by_id["fx_p67_rdc"]["classification"], analyze.CLASS_APPROX)
            self.assertAlmostEqual(by_id["fx_p67_rdc"]["recompute"]["r_dc_l0_ohm"], 0.2561625909, places=8)
            self.assertTrue(by_id["fx_p67_rdc"]["recompute"]["approximate"])
            self.assertFalse(by_id["fx_p67_rdc"]["recompute"]["validation"])
            self.assertEqual(by_id["fx_p67_l"]["classification"], analyze.CLASS_NOT_COMPUTABLE)
            # JLC approx transport recomputation vs hand formula
            jlc = by_id["kicad_jlcpcb8l__L_rect_maxL_10x10mm_N2"]
            self.assertEqual(jlc["classification"], analyze.CLASS_APPROX)
            self.assertAlmostEqual(jlc["recompute"]["length_per_layer_m"], 4 * 2 * (0.010 - 0.0002 - 0.0004), places=14)
            rho = copper_resistivity(20.0, rho20_ohm_m=1.7241e-8, alpha20_per_k=COPPER_ALPHA_20_PER_K)
            expected_r = foil_dc_resistance(jlc["recompute"]["total_trace_length_m"], 0.2e-3, 70e-6, rho_ohm_m=rho) * 1e3
            self.assertAlmostEqual(jlc["recompute"]["r_dc_trace_l0_mohm"], expected_r, places=9)
            self.assertEqual(jlc["recompute"]["via_barrel"]["status"], analyze.CLASS_NOT_COMPUTABLE)
            self.assertEqual(jlc["recompute"]["via_barrel"]["missing_inputs"], ["via_finished_diameter_m", "via_effective_barrel_length_m", "via_count_on_dc_path"])
            # FBW synthetic trend-only
            fbw_sum = next(d for d in result["datasets"] if d["dataset_id"] == "fbw_open_ansys_fr_vs_freq_fbw")
            self.assertTrue(fbw_sum["ansys_maxwell_solidloss_sweep_confirmed"])
            self.assertFalse(fbw_sum["conclusions"]["reproducible_as_l3_validation"])
            self.assertFalse(fbw_sum["conclusions"]["directly_comparable_to_pm_dos_3d"])
            self.assertEqual(fbw_sum["tab_scan"]["numeric_rows"], 4)
            self.assertEqual(fbw_sum["tab_scan"]["selected_cases_verified_against_tab"], 2)
            cross = result["fbw_open_cross_winding"]
            self.assertIsNotNone(cross)
            self.assertAlmostEqual(cross["low_frequency_int_over_fbw_ratio_min"], 6.5 / 6.0, places=12)
            self.assertAlmostEqual(cross["low_frequency_int_over_fbw_ratio_max"], 3.25 / 3.0, places=12)
            # Litzgen Q consistency populated
            lz = next(d for d in result["datasets"] if d["dataset_id"] == "litzgen_paper_coil_validation")
            self.assertIn("paper_measured", lz["reference_values"])
            self.assertGreater(len(lz["q_internal_consistency"]), 0)
            self.assertAlmostEqual(lz["esr_frequency_band"]["paper_measured_change_pct_recomputed"], (552 - 347) / 347 * 100, places=9)
            # PyETK
            py = next(d for d in result["datasets"] if d["dataset_id"] == "ansys_pyetk_planar_configs")
            self.assertEqual(len(py["configs"]), 1)
            self.assertEqual(py["configs"][0]["total_turns"], 5)
            self.assertFalse(py["conclusions"]["usable_as_validation_data"])
            # Markdown is populated
            md = out_md.read_text(encoding="utf-8")
            for token in (VSTATUS, "NOT_RELEASED", "FBW-open", "litzgen", "PyETK", "NOT_COMPUTABLE_WITH_CURRENT_L0"):
                self.assertIn(token, md)
            self.assertNotIn(str(Path(td).resolve()), md)
            self.assertNotIn(str(Path(td).resolve()), out_json.read_text(encoding="utf-8"))

    def test_json_size_cap_enforced_without_writing(self) -> None:
        manifest, aux = full_synthetic_parts()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            out_json = Path(td) / "out.json"
            out_md = Path(td) / "out.md"
            with self.assertRaises(ValueError):
                analyze.run_analysis(mp, out_json, out_md, expected_sha256=digest, max_json_bytes=100)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())

    def test_cli_success_and_failure_no_partial_outputs(self) -> None:
        manifest, aux = full_synthetic_parts()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            out_json = Path(td) / "cli.json"
            out_md = Path(td) / "cli.md"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = analyze.main(["--manifest", str(mp), "--out", str(out_json), "--md", str(out_md), "--expected-sha256", digest])
            self.assertEqual(rc, 0)
            self.assertTrue(out_json.is_file() and out_md.is_file())
            self.assertIn("classified 17 cases", buf.getvalue())

            out_json2 = Path(td) / "bad.json"
            out_md2 = Path(td) / "bad.md"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = analyze.main(["--manifest", str(mp), "--out", str(out_json2), "--md", str(out_md2), "--expected-sha256", "0" * 64])
            self.assertEqual(rc, 2)
            self.assertIn("SHA-256 mismatch", err.getvalue())
            self.assertFalse(out_json2.exists())
            self.assertFalse(out_md2.exists())

            missing = Path(td) / "nope.json"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = analyze.main(["--manifest", str(missing), "--out", str(out_json2), "--md", str(out_md2)])
            self.assertEqual(rc, 2)
            self.assertFalse(out_json2.exists())

    def test_output_path_safety(self) -> None:
        manifest, aux = full_synthetic_parts()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(ValueError):
                analyze.run_analysis(mp, mp, Path(td) / "x.md", expected_sha256=digest)
            with self.assertRaises(ValueError):
                analyze.run_analysis(mp, Path(td) / "same.out", Path(td) / "same.out", expected_sha256=digest)

    def test_manifest_case_count_mismatch_and_unknown_dataset(self) -> None:
        manifest, aux = full_synthetic_parts()
        with tempfile.TemporaryDirectory() as td:
            m2 = copy.deepcopy(manifest)
            m2["datasets"][0]["case_count"] = 5
            mp, digest = write_fixture(Path(td) / "a", m2, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            m3 = copy.deepcopy(manifest)
            m3["datasets"][0]["dataset_id"] = "unknown_dataset"
            mp, digest = write_fixture(Path(td) / "b", m3, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)

    def test_tampered_verification_status_rejected(self) -> None:
        manifest, aux = full_synthetic_parts()
        manifest["cases"][0]["verification_status"] = "VERIFIED"
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertFalse((Path(td) / "o.json").exists())


class TestMissingAndCorruptInputs(unittest.TestCase):
    def test_fbw_missing_tab_file(self) -> None:
        manifest, aux = minimal_fbw_fixture()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            (Path(td) / "in" / FBW_REL).unlink()
            with self.assertRaises(FileNotFoundError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertFalse((Path(td) / "o.json").exists())

    def test_fbw_hash_mismatch_and_unlisted_file(self) -> None:
        manifest, aux = minimal_fbw_fixture()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            (Path(td) / "in" / FBW_REL).write_bytes(TAB_FBW.replace("6.1", "9.9").encode("utf-8"))
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            # remove the entry from local_files but recompute manifest hash
            m2 = json.loads(mp.read_text(encoding="utf-8"))
            m2["local_files"] = [e for e in m2["local_files"] if e["path"] != FBW_REL]
            mp2 = Path(td) / "in" / "m2.json"
            raw2 = json.dumps(m2).encode("utf-8")
            mp2.write_bytes(raw2)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp2, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=sha256_bytes(raw2))

    def test_fbw_corrupt_tab_with_updated_hash_raises_parse_error(self) -> None:
        manifest, aux = minimal_fbw_fixture()
        bad_tab = b"wrong\theader\n1\t0.2\t6.0\n"
        aux[FBW_REL] = bad_tab
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError) as ctx:
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertIn("header", str(ctx.exception))

    def test_fbw_non_numeric_tab_and_readme_missing_phrases(self) -> None:
        manifest, aux = minimal_fbw_fixture()
        aux[FBW_REL] = (TAB_HEADER + "1\t0.2\toops\n1\t1.0\t6.1\n2\t0.2\t3.0\n2\t1.0\t3.2\n").encode()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
        manifest, aux = minimal_fbw_fixture()
        aux[README_REL] = b"# no relevant text\n"
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError) as ctx:
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertIn("phrases", str(ctx.exception))

    def test_fbw_tampered_selected_case_value_detected(self) -> None:
        manifest, aux = minimal_fbw_fixture()
        manifest["cases"][0]["solid_loss_w"] = 6.0000001
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError) as ctx:
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertIn("solid_loss_w", str(ctx.exception))

    def test_fbw_context_mismatch_detected(self) -> None:
        manifest, aux = minimal_fbw_fixture()
        manifest["datasets"][0]["context"]["numeric_rows"] = 999
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)

    def test_jlc_missing_wrapper_and_malformed_wrapper(self) -> None:
        manifest, aux = minimal_jlc_fixture()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            (Path(td) / "in" / JLC_WRAPPER_REL).unlink()
            with self.assertRaises(FileNotFoundError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
        bad = {"records": [{"meta": {}, "cases": []}]}  # missing rows
        aux[JLC_WRAPPER_REL] = json.dumps(bad).encode()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
        # case not present in wrapper
        wrapper = json.loads(minimal_jlc_fixture()[1][JLC_WRAPPER_REL])
        wrapper["records"][0]["cases"][0]["case"] = "different_case"
        aux[JLC_WRAPPER_REL] = json.dumps(wrapper).encode()
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)

    def test_jlc_via_accounting_inconsistency_and_missing_context(self) -> None:
        manifest, aux = minimal_jlc_fixture()
        manifest["cases"][0]["R_dc_pred_plus_vias_mohm"] = manifest["cases"][0]["R_dc_pred_mohm"] + 2 * manifest["cases"][0]["via_barrel_R_mohm"]
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError) as ctx:
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertIn("via_barrel_R", str(ctx.exception))
        manifest, aux = minimal_jlc_fixture()
        del manifest["datasets"][0]["context"]["meta"]
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)

    def test_jlc_turns_or_total_turns_mismatch_raises(self) -> None:
        manifest, aux = minimal_jlc_fixture()
        manifest["cases"][0]["total_turns"] = 99
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, aux)
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)

    def test_p55_tampered_value_and_missing_context(self) -> None:
        manifest = minimal_p66_fixture()
        manifest["cases"][0]["reference_value"] = 1.234  # inconsistent with exact formula
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, {})
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
        manifest = minimal_p66_fixture()
        manifest["cases"][0]["reference_value"] = next(
            c for c in manifest["cases"] if c["case_id"] == "fx_p55"
        )["repo_analytic_engine_value"]
        manifest["datasets"][0]["context"] = {}
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, {})
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)

    def test_p55_stored_rows_inconsistent_raises(self) -> None:
        manifest = minimal_p66_fixture()
        manifest["datasets"][0]["context"]["p55_p64"]["p55_analytic"][0]["fr_exact_fb"] = 1.000001
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, {})
            with self.assertRaises(analyze.ExternalBenchmarkDataError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)

    def test_p67_missing_geometry_caveat_raises(self) -> None:
        manifest = minimal_p66_fixture()
        manifest["datasets"][0]["caveats"] = ["no geometry here"]
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", manifest, {})
            with self.assertRaises(analyze.ExternalBenchmarkDataError) as ctx:
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertIn("P67", str(ctx.exception))

    def test_copied_real_manifest_missing_aux_file(self) -> None:
        real = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
        needed = [FBW_REL, INT_REL, README_REL, JLC_WRAPPER_REL]
        aux = {rel: (EXT_DIR / rel).read_bytes() for rel in needed}
        with tempfile.TemporaryDirectory() as td:
            mp, digest = write_fixture(Path(td) / "in", real, aux)
            (Path(td) / "in" / INT_REL).unlink()
            with self.assertRaises(FileNotFoundError):
                analyze.run_analysis(mp, Path(td) / "o.json", Path(td) / "o.md", expected_sha256=digest)
            self.assertFalse((Path(td) / "o.json").exists())


# ---------------------------------------------------------------------------
# Delivered artifact audit (real data, read-only)
# ---------------------------------------------------------------------------


@unittest.skipUnless(ARTIFACT_JSON.is_file() and ARTIFACT_MD.is_file(), "delivered v016 usability artifacts not generated")
class TestDeliveredArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest_raw_before = sha256_file(MANIFEST_JSON)
        cls.manifest = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
        cls.artifact = json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"))
        cls.md = ARTIFACT_MD.read_text(encoding="utf-8")
        cls.cases_by_id = {c["case_id"]: c for c in cls.artifact["cases"]}
        cls.ds_by_id = {d["dataset_id"]: d for d in cls.artifact["datasets"]}

    @classmethod
    def tearDownClass(cls) -> None:
        # The test class itself must not modify the pinned manifest.
        assert sha256_file(MANIFEST_JSON) == cls.manifest_raw_before

    def test_size_and_schema_and_source_manifest_hash(self) -> None:
        self.assertLessEqual(ARTIFACT_JSON.stat().st_size, analyze.MAX_JSON_BYTES)
        self.assertLess(ARTIFACT_JSON.stat().st_size, 200 * 1024)
        a = self.artifact
        self.assertEqual(a["schema_version"], "external-benchmark-usability-v016")
        self.assertEqual(a["assessment_id"], "external_benchmark_usability_v016")
        self.assertEqual(a["source_manifest"]["sha256"], analyze.PINNED_MANIFEST_SHA256)
        self.assertEqual(a["source_manifest"]["sha256"], self.manifest_raw_before)
        self.assertTrue(a["source_manifest"]["sha256_matches_expected"])
        self.assertEqual(a["source_manifest"]["case_count"], 114)
        self.assertEqual(a["source_manifest"]["dataset_count"], 7)
        verified = a["source_manifest"]["verified_local_files"]
        self.assertEqual(len(verified), 4)
        for entry in verified:
            raw = (EXT_DIR / entry["path"]).read_bytes()
            self.assertEqual(len(raw), entry["bytes"])
            self.assertEqual(sha256_bytes(raw), entry["sha256"])
            listed = next(e for e in self.manifest["local_files"] if e["path"] == entry["path"])
            self.assertEqual(listed["sha256"], entry["sha256"])

    def test_counts_and_case_coverage(self) -> None:
        a = self.artifact
        s = a["summary"]
        self.assertEqual(s["dataset_count"], 7)
        self.assertEqual(s["case_count"], 114)
        self.assertEqual(
            s["classification_counts"],
            {
                analyze.CLASS_EXACT: 3,
                analyze.CLASS_APPROX: 17,
                analyze.CLASS_NOT_COMPUTABLE: 91,
                analyze.CLASS_INPUT_ONLY: 3,
            },
        )
        self.assertEqual(s["l0_recomputed_case_count"], 20)
        self.assertEqual(s["exact_factor_case_count"], 3)
        self.assertEqual(s["approx_rdc_case_count"], 17)
        self.assertEqual(sum(s["classification_counts"].values()), 114)
        manifest_ids = [c["case_id"] for c in self.manifest["cases"]]
        artifact_ids = [c["case_id"] for c in a["cases"]]
        self.assertEqual(artifact_ids, manifest_ids)
        self.assertEqual(len(set(artifact_ids)), 114)

        expected = {
            "kicad_pcb_magnetics_jlcpcb_8l_fasthenry": {analyze.CLASS_APPROX: 16},
            "kicad_pcb_magnetics_p66_p70_mhz_validation": {analyze.CLASS_EXACT: 3, analyze.CLASS_APPROX: 1, analyze.CLASS_NOT_COMPUTABLE: 31},
            "kicad_pcb_magnetics_published_benchmarks": {analyze.CLASS_NOT_COMPUTABLE: 6},
            "fbw_open_ansys_fr_vs_freq_fbw": {analyze.CLASS_NOT_COMPUTABLE: 24},
            "fbw_open_ansys_fr_vs_freq_int": {analyze.CLASS_NOT_COMPUTABLE: 24},
            "litzgen_paper_coil_validation": {analyze.CLASS_NOT_COMPUTABLE: 5},
            "ansys_pyetk_planar_configs": {analyze.CLASS_NOT_COMPUTABLE: 1, analyze.CLASS_INPUT_ONLY: 3},
        }
        for did, counts in expected.items():
            self.assertEqual(self.ds_by_id[did]["classification_counts"], counts, did)
            self.assertEqual(self.ds_by_id[did]["case_count"], sum(counts.values()), did)

    def test_execution_and_release_flags(self) -> None:
        es = self.artifact["evidence_status"]
        self.assertEqual(es["external_reference_status"], VSTATUS)
        self.assertTrue(es["all_source_cases_unverified_external_reference"])
        self.assertEqual(es["source_case_count"], 114)
        self.assertEqual(es["hardware_status"], "NOT_RELEASED")
        self.assertFalse(es["pm_dos_solver_run"])
        self.assertFalse(es["network_used"])
        self.assertFalse(es["source_files_modified"])
        self.assertTrue(self.artifact["summary"]["all_external_records_unverified_reference"])
        self.assertEqual(self.artifact["summary"]["hardware_status"], "NOT_RELEASED")
        for c in self.artifact["cases"]:
            self.assertEqual(c["verification_status"], VSTATUS)
            self.assertIn(c["classification"], analyze.CLASSIFICATIONS)
        for d in self.artifact["datasets"]:
            self.assertEqual(d["verification_status"], VSTATUS)
            self.assertIn("HARDWARE_FABRICATION_OR_RELEASE", d["not_usable_for"])
        self.assertTrue(all("hardware" not in str(x).lower() or "NOT_RELEASED" in str(x) or "hardware release" in str(x).lower() for x in self.artifact["not_claimed"]))

    def test_input_completeness_vocabulary(self) -> None:
        allowed = set(analyze.INPUT_VOCAB)
        reason_codes = {
            analyze.R_GEOM, analyze.R_LEN, analyze.R_VIA, analyze.R_MAT, analyze.R_CUR, analyze.R_SOLVER,
            analyze.R_RESULT, analyze.R_UNIT, analyze.R_AMBIG, analyze.R_NOL0, analyze.R_3DAC, analyze.R_LITZ,
            analyze.R_SEC, analyze.R_L1MISS,
        }
        for c in self.artifact["cases"]:
            inp = c["inputs"]
            self.assertEqual(set(inp), set(analyze.INPUT_FIELDS), c["case_id"])
            for k, v in inp.items():
                self.assertIn(v, allowed, f"{c['case_id']}:{k}")
            self.assertTrue(c["usable_for"], c["case_id"])
            if c["classification"] == analyze.CLASS_NOT_COMPUTABLE:
                self.assertTrue(c.get("not_computable_reasons"), c["case_id"])
                for r in c["not_computable_reasons"]:
                    self.assertIn(r, reason_codes, c["case_id"])
                self.assertNotIn("recompute", c)
            elif c["classification"] == analyze.CLASS_INPUT_ONLY:
                self.assertNotIn("recompute", c)
                self.assertTrue(c.get("not_computable_reasons"), c["case_id"])
                for r in c["not_computable_reasons"]:
                    self.assertIn(r, reason_codes, c["case_id"])
            else:
                self.assertIn("recompute", c)
                self.assertIs(c["recompute"]["validation"], False, c["case_id"])

    def test_p55_exact_recompute_values(self) -> None:
        p66 = self.ds_by_id["kicad_pcb_magnetics_p66_p70_mhz_validation"]
        p55 = p66["p55_exact_recompute"]
        self.assertEqual(p55["n_rows"], 4)
        self.assertEqual(len(p55["rows"]), 4)
        self.assertLess(p55["max_abs_rel_diff_symmetric_l0_vs_exact_fb"], 1e-12)
        self.assertLess(p55["max_abs_rel_diff_dowell_m1_l0_vs_stored"], 1e-12)
        self.assertEqual([int(r["freq_hz"]) for r in p55["rows"]], [500000, 1000000, 2000000, 5000000])
        for row in p55["rows"]:
            self.assertGreater(row["fr_symmetric_slab_l0"], 1.0)
            self.assertLess(row["fr_symmetric_slab_l0"], row["fr_dowell_m1_l0"])
            # independent check through the analytical module at half thickness
            self.assertAlmostEqual(
                slab_ac_resistance_factor(row["thickness_for_delta_m"] / 2.0, row["freq_hz"], p55["rho_used_to_reconstruct_h_ohm_m"]),
                row["fr_symmetric_slab_l0"], places=12,
            )
            self.assertAlmostEqual(
                dowell_foil_factor(row["thickness_for_delta_m"], row["freq_hz"], 1, p55["rho_used_to_reconstruct_h_ohm_m"]),
                row["fr_dowell_m1_l0"], places=12,
            )
        exact_cases = [c for c in self.artifact["cases"] if c["classification"] == analyze.CLASS_EXACT]
        self.assertEqual(len(exact_cases), 3)
        for c in exact_cases:
            self.assertEqual(c["dataset_id"], "kicad_pcb_magnetics_p66_p70_mhz_validation")
            r = c["recompute"]
            self.assertLess(abs(r["rel_diff_vs_reference"]), 1e-9)
            self.assertEqual(r["dimensionless_factor_only"], True)

    def test_jlc_approx_recompute_against_independent_formula_and_ranges(self) -> None:
        jlc_cases = [c for c in self.artifact["cases"] if c["dataset_id"] == "kicad_pcb_magnetics_jlcpcb_8l_fasthenry"]
        self.assertEqual(len(jlc_cases), 16)
        manifest_jlc = {c["case_id"]: c for c in self.manifest["cases"] if c["dataset_id"] == "kicad_pcb_magnetics_jlcpcb_8l_fasthenry"}
        rho = copper_resistivity(20.0, rho20_ohm_m=1.7241e-8, alpha20_per_k=COPPER_ALPHA_20_PER_K)
        max_via_share = 0.0
        for c in jlc_cases:
            self.assertEqual(c["classification"], analyze.CLASS_APPROX)
            r = c["recompute"]
            src = manifest_jlc[c["case_id"]]
            shape, size_mm, n, w_mm, s_mm = src["shape"], src["size_mm"], src["turns_per_layer"], src["w_mm"], src["s_mm"]
            pitch = (w_mm + s_mm) * 1e-3
            l_layer = (4.0 if shape == "rect" else math.pi) * n * (size_mm * 1e-3 - w_mm * 1e-3 - pitch * (n - 1))
            self.assertAlmostEqual(r["length_per_layer_m"], l_layer, places=12, msg=c["case_id"])
            self.assertAlmostEqual(r["total_trace_length_m"], l_layer * 8, places=12)
            r_mohm = foil_dc_resistance(l_layer * 8, w_mm * 1e-3, 70e-6, rho_ohm_m=rho) * 1e3
            self.assertAlmostEqual(r["r_dc_trace_l0_mohm"], r_mohm, places=8, msg=c["case_id"])
            self.assertAlmostEqual(r["rho_ohm_m"], 1.7241e-8, places=15)
            self.assertAlmostEqual(r["copper_thickness_m"], 70e-6, places=12)
            self.assertAlmostEqual(r["rel_err_vs_jlc_analytic_pred_pct"], (r_mohm - src["R_dc_pred_mohm"]) / src["R_dc_pred_mohm"] * 100.0, places=8)
            self.assertAlmostEqual(r["rel_err_vs_fasthenry_rdc_pct"], (r_mohm - src["R_dc_fh_mohm"]) / src["R_dc_fh_mohm"] * 100.0, places=8)
            self.assertLess(abs(r["rel_err_vs_jlc_analytic_pred_pct"]), 10.0)
            self.assertLess(abs(r["rel_err_vs_fasthenry_rdc_pct"]), 10.0)
            self.assertTrue(r["approximate"])
            self.assertIs(r["validation"], False)
            self.assertEqual(r["via_barrel"]["status"], analyze.CLASS_NOT_COMPUTABLE)
            self.assertEqual(c["via_barrel_recompute_status"], analyze.CLASS_NOT_COMPUTABLE)
            self.assertEqual(c["recomputed_quantity"], "trace_dc_resistance_mohm_approximate_only")
            self.assertEqual(c["not_computed_quantities"], ["L", "R_ac", "via_barrel_R"])
            max_via_share = max(max_via_share, r["via_barrel_share_of_fasthenry_rdc_pct"])
        self.assertLess(max_via_share, 0.5)
        self.assertEqual(sum(1 for c in jlc_cases if c["ac_reference_absent"]), 3)

        block = self.ds_by_id["kicad_pcb_magnetics_jlcpcb_8l_fasthenry"]["l0_approx_trace_rdc"]
        sp, sf = block["vs_jlc_analytic_pred"], block["vs_fasthenry_rdc"]
        self.assertEqual(sp["n"], 16)
        self.assertEqual(sf["n"], 16)
        self.assertAlmostEqual(sp["mean_abs_pct"], 1.6853538556538383, places=6)
        self.assertAlmostEqual(sp["max_abs_pct"], 5.35571464413053, places=6)
        self.assertAlmostEqual(sf["mean_abs_pct"], 1.7844588240734949, places=6)
        self.assertAlmostEqual(sf["max_abs_pct"], 8.616186921664914, places=6)
        self.assertEqual(block["by_shape"]["rect"]["n"], 8)
        self.assertEqual(block["by_shape"]["circle"]["n"], 8)
        via = self.ds_by_id["kicad_pcb_magnetics_jlcpcb_8l_fasthenry"]["via_accounting"]
        self.assertEqual(via["upstream_n_vias_values"], [9])
        self.assertEqual(via["upstream_via_barrels_in_series_values"], [7])
        lo, hi = via["stored_total_minus_trace_over_via_barrel_R_min_max"]
        self.assertAlmostEqual(lo, 1.0, places=9)
        self.assertAlmostEqual(hi, 1.0, places=9)

    def test_p67_and_spiral2l_values(self) -> None:
        p66 = self.ds_by_id["kicad_pcb_magnetics_p66_p70_mhz_validation"]
        p67 = p66["p67_rdc_approx"]
        self.assertAlmostEqual(p67["centerline_length_m"], 2.04, places=12)
        self.assertAlmostEqual(p67["r_dc_l0_ohm"], 0.2561625909, places=9)
        self.assertAlmostEqual(p67["rel_err_vs_reference_measured_pct"], 2.46503636, places=6)
        self.assertAlmostEqual(p67["rel_err_vs_fasthenry_pct"], 0.0314707398, places=6)
        self.assertTrue(p67["approximate"])
        self.assertIs(p67["validation"], False)
        p67_case = self.cases_by_id["kicad_mhz__P67_Rdc"]
        self.assertEqual(p67_case["classification"], analyze.CLASS_APPROX)
        self.assertAlmostEqual(p67_case["recompute"]["r_dc_l0_ohm"], 0.2561625909, places=9)

        pub = self.ds_by_id["kicad_pcb_magnetics_published_benchmarks"]
        sens = pub["spiral2l_geometry_ambiguity_sensitivity"]
        self.assertEqual(sens["status"], analyze.CLASS_NOT_COMPUTABLE)
        self.assertAlmostEqual(sens["square_convention_rdc_ohm"], 0.2645339174, places=9)
        self.assertAlmostEqual(sens["circle_convention_rdc_ohm"], 0.2077644528822923, places=9)
        self.assertAlmostEqual(sens["square_convention_rel_err_pct"], 0.2022414394, places=6)
        self.assertAlmostEqual(sens["circle_convention_rel_err_pct"], -21.3013436052, places=6)
        self.assertEqual(self.cases_by_id["kicad_published__spiral2l_20mm_5mhz"]["classification"], analyze.CLASS_NOT_COMPUTABLE)
        ratios = pub["ouyang2012_sequence_ratios"]
        self.assertAlmostEqual(ratios["ouyang2012_non_interleaved"]["rac_over_rdc"], 0.0322 / 0.00655, places=10)
        self.assertAlmostEqual(ratios["ouyang2012_psps"]["rac_over_rdc"], 0.00914 / 0.00614, places=10)
        self.assertAlmostEqual(ratios["ouyang2012_pssp"]["rac_over_rdc"], 0.0101 / 0.00621, places=10)

    def test_p66_p70_secondary_and_evidence_counts(self) -> None:
        p66 = self.ds_by_id["kicad_pcb_magnetics_p66_p70_mhz_validation"]
        self.assertEqual(
            p66["evidence_type_counts"],
            {
                "PAPER_SECONDARY_TRANSCRIPTION": 19,
                "3D_PEEC_SIMULATION_EXTERNAL": 12,
                "ANALYTICAL_1D_REFERENCE": 3,
                "EXTERNAL_REFERENCE_ROW": 1,
            },
        )
        non = [c for c in self.artifact["cases"] if c["dataset_id"] == "kicad_pcb_magnetics_p66_p70_mhz_validation" and c["classification"] == analyze.CLASS_NOT_COMPUTABLE]
        self.assertEqual(len(non), 31)
        for c in non:
            self.assertIn("EXTERNAL_TREND_REFERENCE_ONLY", c["usable_for"])
            self.assertTrue(c["not_computable_reasons"])

    def test_fbw_independent_tab_reparse_and_conclusions(self) -> None:
        for did, rel in (
            ("fbw_open_ansys_fr_vs_freq_fbw", "planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab"),
            ("fbw_open_ansys_fr_vs_freq_int", "planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab"),
        ):
            d = self.ds_by_id[did]
            self.assertTrue(d["ansys_maxwell_solidloss_sweep_confirmed"])
            self.assertTrue(d["readme_evidence"]["sha256_verified"])
            self.assertFalse(d["conclusions"]["reproducible_as_l3_validation"])
            self.assertFalse(d["conclusions"]["directly_comparable_to_pm_dos_3d"])
            self.assertTrue(d["conclusions"]["usable_only_as_external_trend_reference"])
            self.assertEqual(d["usable_for"], ["EXTERNAL_TREND_REFERENCE_ONLY"])
            self.assertEqual(d["case_count"], 24)
            self.assertEqual(d["classification_counts"], {analyze.CLASS_NOT_COMPUTABLE: 24})
            # independent parse of raw .tab
            lines = (EXT_DIR / rel).read_text(encoding="utf-8").splitlines()
            self.assertEqual([c.strip().strip('"') for c in lines[0].split("\t")], ["oz []", "Freq [kHz]", "SolidLoss [W]"])
            data = [tuple(float(x) for x in ln.split("\t")) for ln in lines[1:] if ln.strip()]
            self.assertEqual(len(data), 858)
            self.assertEqual(sorted({int(r[0]) for r in data}), [1, 2, 3, 4, 5, 6])
            from collections import defaultdict

            grp = defaultdict(list)
            for oz, fq, loss in data:
                grp[int(oz)].append((fq, loss))
            t = d["tab_scan"]
            self.assertEqual(t["numeric_rows"], 858)
            self.assertEqual(t["oz_values"], [1, 2, 3, 4, 5, 6])
            self.assertEqual(t["points_per_oz"], 143)
            self.assertEqual(t["frequency_khz_min"], 0.2)
            self.assertEqual(t["frequency_khz_max"], 10000.0)
            self.assertEqual(t["selected_cases_verified_against_tab"], 24)
            self.assertEqual(len(t["by_oz"]), 6)
            for row in t["by_oz"]:
                pts = grp[row["oz"]]
                self.assertEqual(row["n_points"], 143)
                self.assertAlmostEqual(row["first_loss_w"], pts[0][1], places=10)
                self.assertAlmostEqual(row["last_loss_w"], pts[-1][1], places=10)
                self.assertAlmostEqual(row["min_loss_w"], min(p[1] for p in pts), places=10)
                self.assertAlmostEqual(row["max_loss_w"], max(p[1] for p in pts), places=10)
                self.assertEqual(row["min_loss_w"] > 0, True)
                self.assertEqual(row["max_loss_freq_khz"], 10000.0)
            # every FBW manifest case must be a real .tab row
            for c in self.manifest["cases"]:
                if c["dataset_id"] == did:
                    self.assertEqual(self.cases_by_id[c["case_id"]]["classification"], analyze.CLASS_NOT_COMPUTABLE)
                    self.assertEqual(self.cases_by_id[c["case_id"]]["recompute"] if "recompute" in self.cases_by_id[c["case_id"]] else None, None)
                    self.assertIn("reference_point", self.cases_by_id[c["case_id"]])
        cross = self.artifact["fbw_open_cross_winding"]
        self.assertIsNotNone(cross)
        self.assertEqual(len(cross["by_oz"]), 6)
        self.assertGreaterEqual(cross["low_frequency_int_over_fbw_ratio_min"], 1.0915)
        self.assertLessEqual(cross["low_frequency_int_over_fbw_ratio_max"], 1.0923)
        self.assertIn("not like-for-like", cross["observation"])

    def test_litzgen_and_pyetk_conclusions(self) -> None:
        lz = self.ds_by_id["litzgen_paper_coil_validation"]
        self.assertEqual(lz["classification_counts"], {analyze.CLASS_NOT_COMPUTABLE: 5})
        self.assertEqual(set(lz["reference_values"]), {"paper_measured", "paper_hfss", "litzgen_predicted"})
        self.assertAlmostEqual(lz["reference_values"]["paper_measured"]["esr_mohm"], 425.0)
        self.assertAlmostEqual(lz["reference_values"]["paper_hfss"]["L_uh"], 3.33)
        self.assertAlmostEqual(lz["reference_values"]["litzgen_predicted"]["q_reported"], 429.0)
        for label, q in lz["q_internal_consistency"].items():
            self.assertLess(abs(q["rel_diff_vs_reported_pct"]), 0.5, label)
        self.assertAlmostEqual(lz["esr_frequency_band"]["paper_measured_change_pct_recomputed"], 59.0778097982709, places=6)
        self.assertAlmostEqual(lz["esr_frequency_band"]["litzgen_predicted_change_pct_recomputed"], 6.26865671641791, places=6)
        self.assertEqual(lz["via_barrel_model"]["resistance_per_via_mohm"], 0.83)
        self.assertEqual(lz["via_barrel_model"]["l0_recompute_status"], analyze.CLASS_NOT_COMPUTABLE)
        self.assertEqual(lz["paper_coil_parameters"]["litzgen_generated_vias"], 944)
        self.assertEqual(lz["paper_coil_parameters"]["paper_reports_vias"], 1140)
        for c in self.artifact["cases"]:
            if c["dataset_id"] == "litzgen_paper_coil_validation":
                self.assertEqual(c["classification"], analyze.CLASS_NOT_COMPUTABLE)
                self.assertIn("BEYOND_L0_SCOPE_MULTISTRAND_MICROVIAS", c["not_computable_reasons"])
                self.assertIn("EXTERNAL_SECONDARY_REFERENCE_ONLY", c["usable_for"])

        py = self.ds_by_id["ansys_pyetk_planar_configs"]
        self.assertEqual(py["classification_counts"], {analyze.CLASS_INPUT_ONLY: 3, analyze.CLASS_NOT_COMPUTABLE: 1})
        cfgs = {c["case_id"]: c for c in py["configs"]}
        self.assertEqual(len(cfgs), 3)
        self.assertEqual(cfgs["pyetk_ep_planar_rectangular_config"]["num_layers"], 8)
        self.assertEqual(cfgs["pyetk_ep_planar_rectangular_config"]["total_turns"], 38)
        self.assertEqual(cfgs["pyetk_ei_planar_rectangular_config"]["total_turns"], 38)
        self.assertEqual(cfgs["pyetk_rm_planar_rectangular_config"]["num_layers"], 15)
        self.assertEqual(cfgs["pyetk_rm_planar_rectangular_config"]["total_turns"], 15)
        for cfg in cfgs.values():
            self.assertFalse(cfg["solved_results_in_manifest"])
            self.assertEqual(cfg["copper_conductivity_s_per_m"], 58000000.0)
            self.assertEqual(cfg["number_passes"], 5)
            self.assertEqual(cfg["percentage_error"], 1.0)
        self.assertEqual(py["unit_test_assertion"]["expected_winding_volume"], 28.413999191615822)
        self.assertFalse(py["conclusions"]["usable_as_validation_data"])
        self.assertTrue(py["conclusions"]["usable_as_maxwell3d_input_template"])
        for c in self.artifact["cases"]:
            if c["dataset_id"] == "ansys_pyetk_planar_configs":
                if c["case_id"] == "pyetk_ei_planar_winding_volume_expected":
                    self.assertEqual(c["classification"], analyze.CLASS_NOT_COMPUTABLE)
                    self.assertIn("MISSING_UNIT_OR_DEFINITION", c["not_computable_reasons"])
                else:
                    self.assertEqual(c["classification"], analyze.CLASS_INPUT_ONLY)
                    self.assertIn("MISSING_REFERENCE_RESULT", c["not_computable_reasons"])

    def test_reason_counts_and_validation_alignment(self) -> None:
        s = self.artifact["summary"]
        rc = s["not_computable_reason_counts"]
        self.assertEqual(rc["MISSING_SOLVER_DIMENSION_SETUP_MESH"], 48)
        self.assertEqual(rc["MISSING_MATERIAL_TEMPERATURE"], 80)
        self.assertEqual(rc["MISSING_GEOMETRY"], 62)
        self.assertEqual(rc["BEYOND_L0_SCOPE_MULTISTRAND_MICROVIAS"], 5)
        self.assertEqual(rc["MISSING_UNIT_OR_DEFINITION"], 1)
        self.assertEqual(rc["MISSING_LAYER_SEQUENCE_INPUTS_FOR_L1"], 1)
        self.assertEqual(sum(rc.values()), 377)
        self.assertEqual(
            s["input_only_reason_counts"],
            {"MISSING_REFERENCE_RESULT": 3, "MISSING_MATERIAL_TEMPERATURE": 3, "MISSING_UNIT_OR_DEFINITION": 3},
        )
        self.assertEqual(s["not_computable_reason_counts_by_dataset"]["fbw_open_ansys_fr_vs_freq_fbw"]["MISSING_GEOMETRY"], 24)
        self.assertNotIn("ansys_pyetk_planar_configs", {k for k in s["not_computable_reason_counts_by_dataset"] if s["not_computable_reason_counts_by_dataset"][k].get("MISSING_REFERENCE_RESULT")})
        self.assertEqual(sum(s["usable_for_counts"].values()), 145)

        va = {v["pm_dos_capability"]: v for v in self.artifact["validation_alignment"]}
        self.assertEqual(len(va), 9)
        self.assertEqual(va["L0_conductor_R_dc (foil + spiral-length approximation)"]["usable_external_cases"], 17)
        self.assertEqual(va["L0_symmetric_slab_F_R and L1_Dowell_m1_factor"]["usable_external_cases"], 3)
        for key in (
            "L1_Dowell multi-layer / arbitrary layer sequence",
            "L2_FEMM_2D_DC_current_flow_and_via_crowding",
            "L2_FEMM_2D_AC_single_foil_probe",
            "L3_Maxwell_3D_eddy_current/3D_winding",
            "L4_experiment",
        ):
            self.assertEqual(va[key]["usable_external_cases"], 0, key)
        self.assertEqual(va["Future_FastHenry_3D_PEEC_crosscheck"]["usable_external_cases"], 16)
        self.assertEqual(va["Future_Maxwell_3D_input_template"]["usable_external_cases"], 3)
        self.assertIn("不声称", self.md)
        self.assertIn("不能直接对比 PM-DOS 3-D 或复现为 L3 验证", self.md)
        self.assertIn("仅可作**外部趋势参考**", self.md)
        self.assertIn("不能当箔片/L0/L1/FEMM 2-D coupon 验证", self.md)
        self.assertIn("不能作任何验证数值", self.md)

    def test_no_absolute_host_paths_and_markdown_sections(self) -> None:
        json_text = ARTIFACT_JSON.read_text(encoding="utf-8")
        for text in (json_text, self.md):
            self.assertNotIn(str(ROOT), text)
            self.assertNotIn("19863", text)
            self.assertNotRegex(text, r"[A-Za-z]:[\\/]")
            self.assertNotIn(str(Path.home()), text)
        for heading in ("## 0. 结论速览", "## 2. 分类总表", "## 3. 可复算 case 与误差", "## 4. FBW-open 专项结论", "## 5. litzgen 专项结论", "## 6. PyETK 专项结论", "## 7. 与 PM-DOS L0–L4 能力对齐", "## 9. 限制与不声称", "## 10. 复现"):
            self.assertIn(heading, self.md)
        for token in (VSTATUS, "NOT_RELEASED", "L0_APPROX_RECOMPUTED_RDC", "NOT_COMPUTABLE_WITH_CURRENT_L0", "exact", "approx"):
            self.assertIn(token, self.md)

    def _assert_numeric_close(self, a, b, path="root"):
        # Deterministic artifact regeneration can differ in the last float ulp
        # across OS/libm (e.g. residuals ~2e-16 vs ~4e-16); non-floats must match.
        if isinstance(a, float) and isinstance(b, float):
            self.assertTrue(
                math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12),
                f"{path}: {a!r} != {b!r}",
            )
        elif isinstance(a, dict) and isinstance(b, dict):
            self.assertEqual(set(a), set(b), f"{path}: key mismatch")
            for key in a:
                self._assert_numeric_close(a[key], b[key], f"{path}.{key}")
        elif isinstance(a, list) and isinstance(b, list):
            self.assertEqual(len(a), len(b), f"{path}: length mismatch")
            for i, (x, y) in enumerate(zip(a, b)):
                self._assert_numeric_close(x, y, f"{path}[{i}]")
        else:
            self.assertEqual(a, b, path)

    @staticmethod
    def _normalize_md_residuals(text: str) -> str:
        # Only the printed ~1e-16 floating residual tokens in markdown differ
        # across OS/libm; normalise scientific-notation residual tokens before
        # comparing the deterministic markdown output.
        import re

        return re.sub(r"[-+]?\d+(?:\.\d+)?e[+-]\d+", "<SCI_RESIDUAL>", text)

    def test_artifact_is_deterministic_regeneration_of_pinned_manifest(self) -> None:
        inputs = [MANIFEST_JSON] + sorted(
            EXT_DIR / e["path"] for e in self.artifact["source_manifest"]["verified_local_files"]
        )
        before = {str(p): sha256_file(p) for p in inputs}
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "regen.json"
            out_md = Path(td) / "regen.md"
            result = analyze.run_analysis(MANIFEST_JSON, out_json, out_md, expected_sha256=analyze.PINNED_MANIFEST_SHA256)
            self._assert_numeric_close(json.loads(out_json.read_text(encoding="utf-8")), self.artifact)
            self.assertEqual(
                self._normalize_md_residuals(out_md.read_text(encoding="utf-8")),
                self._normalize_md_residuals(self.md),
            )
            self.assertEqual(result["source_manifest"]["sha256"], analyze.PINNED_MANIFEST_SHA256)
        after = {str(p): sha256_file(p) for p in inputs}
        self.assertEqual(before, after)

    def test_cli_real_manifest_to_temp_succeeds_and_wrong_sha_fails(self) -> None:
        before = sha256_file(MANIFEST_JSON)
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "o.json"
            out_md = Path(td) / "o.md"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = analyze.main(["--manifest", str(MANIFEST_JSON), "--out", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 0)
            self._assert_numeric_close(json.loads(out_json.read_text(encoding="utf-8")), self.artifact)
            self.assertEqual(
                self._normalize_md_residuals(out_md.read_text(encoding="utf-8")),
                self._normalize_md_residuals(self.md),
            )
            bad_json = Path(td) / "bad.json"
            bad_md = Path(td) / "bad.md"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = analyze.main([
                    "--manifest", str(MANIFEST_JSON), "--out", str(bad_json), "--md", str(bad_md), "--expected-sha256", "1" * 64
                ])
            self.assertEqual(rc, 2)
            self.assertIn("SHA-256 mismatch", err.getvalue())
            self.assertFalse(bad_json.exists() and bad_md.exists())
        self.assertEqual(sha256_file(MANIFEST_JSON), before)


if __name__ == "__main__":
    unittest.main()
