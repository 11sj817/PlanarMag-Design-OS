"""Offline tests for the cross-model AC comparison script (v015).

The tests never start FEMM or AEDT.  They cover:
  * pure helpers (relative difference, 1-D reference recomputation from
    ``analytical.eddy`` / Dowell functions, comparability rules, range stats);
  * a synthetic empty/temporary project root (missing required and optional
    files -> ``NOT_AVAILABLE``/``UNVERIFIED`` without raising; present or
    malformed optional files are registered without fabricating matches);
  * read-only use of the real saved inputs (hashes unchanged, 4 matched pairs,
    independent numeric recomputation, explicit ``comparable=False`` marking);
  * synthetic perturbations of in-memory copies of the real documents (numeric
    recomputation follows the inputs, unmatched geometry is excluded from
    matched statistics, zero matches yields ``UNVERIFIED``);
  * the saved ``artifacts/validation/ac_model_comparison_v015.json/.md``
    deliverable (schema, size, internal consistency, Markdown content).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.solvers.dowell.engine import dowell_foil_factor, foil_layer_loss  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("pmdos_compare_ac_models", ROOT / "scripts" / "compare_ac_models.py")
assert _SPEC is not None and _SPEC.loader is not None
cmp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cmp)

ARTIFACT_JSON = cmp.DEFAULT_JSON
ARTIFACT_MD = cmp.DEFAULT_MD
REQUIRED_KEYS = tuple(cmp.REQUIRED_INPUTS)
OPTIONAL_KEYS = tuple(cmp.OPTIONAL_FILES) + tuple(cmp.OPTIONAL_DIRS)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _synthetic_point(femm: bool = True, **overrides) -> dict:
    """Minimal FEMM or Maxwell point shaped like the loader output."""
    p = {
        "source": "synthetic_femm" if femm else "synthetic_maxwell",
        "case_id": "f1" if femm else "m1",
        "source_tier": cmp.TIER_FEMM if femm else cmp.TIER_MAXWELL,
        "foil_count": 1,
        "field_boundary": cmp.FIELD_ISOLATED,
        "topology": "synthetic",
        "width_mm": 5.0,
        "thickness_mm": 0.5,
        "length_mm": 20.0,
        "gap_mm": None,
        "rho_ohm_m": 1.0 / 58.0e6,
        "sigma_s_per_m": 58.0e6,
        "mu_r": 1.0,
        "current_peak_a": 1.0,
        "frequency_hz": 100.0e3,
        "r_dc_ohm": 1.3793103448275863e-4,
        "r_ac_ohm": 2.4e-4 if femm else 2.335608398e-4,
        "r_ac_over_r_dc": (2.4e-4 if femm else 2.335608398e-4) / 1.3793103448275863e-4,
        "mesh_copper_mm": 0.015,
        "record_status": "SYNTHETIC",
    }
    p.update(overrides)
    return p


def _paired_synthetic_docs() -> tuple[dict, dict, object]:
    """Create minimal in-memory docs with one geometry-matched pair (100 kHz).

    FEMM ratio = 2.0, Maxwell ratio = 1.5 at 100 kHz, FEMM 10 x 0.5 x 20 mm
    synthetic two-foil? No: single isolated 5 x 0.5 x 20 mm with sigma 58 MS/m.
    Returns (femm_doc, maxwell_doc, nominal FEMM ratio).
    """
    rho = 1.0 / 58.0e6
    width, thickness, depth = 5.0e-3, 0.5e-3, 0.02
    r_dc = rho * depth / (width * thickness)
    fe = 2.0 * r_dc
    mw_r_dc = r_dc
    mw_ac = 1.5 * mw_r_dc
    fe_doc = {
        "specs": {
            "syn": {
                "width_mm": 5.0,
                "thickness_mm": 0.5,
                "depth_m": depth,
                "rho_ohm_m": rho,
                "mesh_copper_mm": 0.015,
                "current_peak_a": 1.0,
            }
        },
        "femm_cases": [
            {
                "case_id": "syn_ac_100khz_fine",
                "spec_key": "syn",
                "frequency_hz": 100.0e3,
                "geometry_mm": {"width_mm": 5.0, "thickness_mm": 0.5, "depth_mm": 20.0},
                "rho_ohm_m": rho,
                "mesh_copper_mm": 0.015,
                "circuit": {"current": {"re": 1.0, "im": 0.0}, "voltage": {"re": fe, "im": 0.0}},
                "impedance": {"re_ohm": fe, "im_ohm": 0.0},
                "r_dc_analytic_ohm": r_dc,
                "r_ac_over_r_dc": 2.0,
            }
        ],
    }
    mw_doc = {
        "benchmark_id": "synthetic_block",
        "status": "SYNTHETIC",
        "current_a": 1.0,
        "excitation": {"amplitude_convention": "peak"},
        "model": {
            "conductors": [{"name": "cu_block", "origin_mm": [0, 0, 0], "size_mm": [20.0, 5.0, 0.5], "current_direction": "+x"}],
            "sigma_s_per_m": 58.0e6,
        },
        "r_dc_uniform_single_conductor_ohm": mw_r_dc,
        "results": [
            {
                "frequency_hz": 100.0e3,
                "raw_solid_loss_w": 0.5 * mw_ac,  # peak convention: R_ac = 2*P/I^2
                "r_ac_total_ohm": mw_ac,
                "r_ac_over_r_dc_total": 1.5,
            }
        ],
    }
    return fe_doc, mw_doc, r_dc, mw_ac


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


class TestPureHelpers(unittest.TestCase):
    def test_rel_diff(self):
        self.assertAlmostEqual(cmp.rel_diff(1.05, 1.0), 0.05)
        self.assertAlmostEqual(cmp.rel_diff(0.95, 1.0), -0.05)
        self.assertTrue(math.isnan(cmp.rel_diff(1.0, 0.0)))
        self.assertTrue(math.isnan(cmp.rel_diff(None, 1.0)))

    def test_one_d_reference_uses_eddy_and_dowell_functions(self):
        t, f, rho, w = 0.5e-3, 100.0e3, 1.0 / 58.0e6, 5.0e-3
        ref = cmp.one_d_reference(t, f, rho, 1.0, width_m=w, current_peak_a=1.0)
        # Independent calls with the analytical functions (not copied numbers).
        self.assertAlmostEqual(ref["two_sided_symmetric_f_r"], slab_ac_resistance_factor(t / 2.0, f, rho), places=14)
        self.assertAlmostEqual(ref["one_sided_dowell_m1_f_r"], dowell_foil_factor(t, f, 1, rho), places=14)
        self.assertAlmostEqual(ref["one_sided_eddy_slab_f_r"], slab_ac_resistance_factor(t, f, rho), places=14)
        self.assertAlmostEqual(ref["one_sided_eddy_vs_dowell_rel_diff"], 0.0, places=14)
        self.assertAlmostEqual(ref["two_sided_symmetric_dowell_half_thickness_f_r"], dowell_foil_factor(t / 2.0, f, 1, rho), places=14)
        # Symmetric two-sided slab identity Re[(z/2)coth(z/2)] vs eddy(t/2).
        self.assertAlmostEqual(ref["two_sided_symmetric_f_r"], 1.1689411211833662, places=12)
        self.assertAlmostEqual(ref["one_sided_dowell_m1_f_r"], 2.3552294326741863, places=12)
        # Layer-resolved 1-D solver cross-check via foil_layer_loss.
        h_peak = 0.5 / w
        p_layer = foil_layer_loss(t, w, f, -h_peak, +h_peak, rho_ohm_m=rho)
        expected_layer = p_layer * w * t / (1.0**2 * rho)
        self.assertAlmostEqual(ref["two_sided_layer_solver_f_r"], expected_layer, places=12)
        self.assertLess(abs(ref["two_sided_layer_vs_closed_form_rel_diff"]), 1e-10)

    def test_one_d_reference_changes_with_frequency_thickness_and_rho(self):
        a = cmp.one_d_reference(0.5e-3, 100.0e3, 1.724e-8)
        b = cmp.one_d_reference(0.5e-3, 400.0e3, 1.724e-8)
        c = cmp.one_d_reference(0.35e-3, 100.0e3, 1.724e-8)
        d = cmp.one_d_reference(0.5e-3, 100.0e3, 1.0 / 58.0e6)
        self.assertGreater(b["one_sided_dowell_m1_f_r"], a["one_sided_dowell_m1_f_r"])
        self.assertGreater(b["two_sided_symmetric_f_r"], a["two_sided_symmetric_f_r"])
        self.assertNotAlmostEqual(a["penetration_ratio_delta"], c["penetration_ratio_delta"])
        self.assertNotAlmostEqual(a["penetration_ratio_delta"], d["penetration_ratio_delta"])
        self.assertGreater(a["one_sided_dowell_m1_f_r"], a["two_sided_symmetric_f_r"])

    def test_assess_comparability_matched(self):
        v = cmp.assess_comparability(_synthetic_point(True), _synthetic_point(False))
        self.assertTrue(v["comparable"])
        self.assertEqual(v["reasons"], [])
        self.assertEqual(v["relation"], "geometry_matched")

    def test_assess_comparability_mismatches(self):
        # Width mismatch: 10 mm FEMM single foil vs 5 mm Maxwell single block.
        v = cmp.assess_comparability(_synthetic_point(True, width_mm=10.0), _synthetic_point(False))
        self.assertFalse(v["comparable"])
        self.assertEqual(v["reason_codes"], ["width_mismatch"])
        self.assertEqual(v["relation"], "different_cross_section")
        self.assertIn("10 mm vs 5 mm", v["reasons"][0])
        # 10 mm FEMM single foil vs 5 mm Maxwell two coupled foils.
        mw2 = _synthetic_point(
            False,
            foil_count=2,
            field_boundary=cmp.FIELD_COUPLED_PAIR,
            width_mm=5.0,
            gap_mm=0.2,
            frequency_hz=100.0e3,
        )
        v2 = cmp.assess_comparability(_synthetic_point(True, width_mm=10.0), mw2)
        self.assertFalse(v2["comparable"])
        self.assertEqual(v2["relation"], "different_topology_or_field_boundary")
        for code in ("foil_count_mismatch", "field_boundary_mismatch", "width_mismatch", "gap_mismatch"):
            self.assertIn(code, v2["reason_codes"])
        # Thickness, length and conductivity mismatches.
        v3 = cmp.assess_comparability(_synthetic_point(True, thickness_mm=0.35), _synthetic_point(False))
        self.assertIn("thickness_mismatch", v3["reason_codes"])
        v4 = cmp.assess_comparability(_synthetic_point(True, length_mm=1000.0), _synthetic_point(False))
        self.assertEqual(v4["reason_codes"], ["length_mismatch"])
        v5 = cmp.assess_comparability(_synthetic_point(True, sigma_s_per_m=60.0e6), _synthetic_point(False))
        self.assertEqual(v5["reason_codes"], ["conductivity_mismatch"])
        # 0.008% copper conductivity difference (two-foil FEMM rho=1.724e-8 vs Maxwell 58 MS/m) is accepted.
        v6 = cmp.assess_comparability(
            _synthetic_point(True, sigma_s_per_m=1.0 / 1.724e-8),
            _synthetic_point(False, sigma_s_per_m=58.0e6),
        )
        self.assertTrue(v6["comparable"])
        # Frequency mismatch (only relevant if called directly).
        v7 = cmp.assess_comparability(_synthetic_point(True, frequency_hz=200.0e3), _synthetic_point(False))
        self.assertIn("frequency_mismatch", v7["reason_codes"])

    def test_summarize_metric_and_range_stats(self):
        rows = [
            {"case_id": "a", "x": 0.10, "width_mm": 5.0, "between_1d_brackets": True},
            {"case_id": "b", "x": -0.30, "width_mm": 5.0, "between_1d_brackets": False},
            {"case_id": "c", "x": 0.20, "width_mm": 10.0, "between_1d_brackets": False},
        ]
        s = cmp.summarize_metric(rows, lambda r: r["x"], lambda r: r["case_id"])
        self.assertEqual(s["count"], 3)
        self.assertAlmostEqual(s["max_abs_rel_diff"], 0.30)
        self.assertAlmostEqual(s["mean_abs_rel_diff"], (0.10 + 0.30 + 0.20) / 3.0)
        self.assertAlmostEqual(s["min_signed_rel_diff"], -0.30)
        self.assertAlmostEqual(s["max_signed_rel_diff"], 0.20)
        self.assertEqual(s["max_abs_case"], "b")
        empty = cmp.summarize_metric([], lambda r: r["x"], lambda r: r["case_id"])
        self.assertEqual(empty["count"], 0)
        self.assertIsNone(empty["max_abs_rel_diff"])
        rng = cmp._range_stats(rows, "x")
        self.assertEqual(rng["n"], 3)
        self.assertAlmostEqual(rng["min"], -0.30)
        self.assertAlmostEqual(rng["max"], 0.20)
        self.assertEqual(rng["min_case"], "b")
        self.assertEqual(rng["max_case"], "c")
        self.assertEqual(rng["outside_1d_bracket_count"], 2)
        grouped = cmp._grouped_ranges(rows, "width_mm", "x", key_formatter=cmp._key_num)
        self.assertEqual(sorted(grouped), ["10", "5"])
        self.assertEqual(grouped["5"]["n"], 2)
        self.assertAlmostEqual(grouped["10"]["max"], 0.20)

    def test_compact_summary_scalars_skip_paths_and_truncate(self):
        src = {
            "raw_cleanup": {"temp_root": "D:/secret/path"},
            "artifacts_written": {"json": "C:/abs/path.json"},
            "all_ok": True,
            "n": 3,
            "long_text": "x" * 400,
            "nested": {"value": 1.5, "path": "skip"},
        }
        flat = cmp._flatten_summary_scalars(src)
        self.assertNotIn("raw_cleanup", flat)
        self.assertNotIn("artifacts_written", flat)
        self.assertNotIn("nested.path", flat)
        self.assertEqual(flat["all_ok"], True)
        self.assertEqual(flat["n"], 3.0)
        self.assertEqual(flat["nested.value"], 1.5)
        self.assertLessEqual(len(flat["long_text"]), 181)


# ---------------------------------------------------------------------------
# Synthetic / temporary project roots and in-memory perturbations
# ---------------------------------------------------------------------------


class TestSyntheticRootsAndPerturbations(unittest.TestCase):
    def test_empty_root_missing_everything_is_unverified_and_never_raises(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_cmp_empty_") as tmp:
            root = Path(tmp)
            rep = cmp.run_comparison(root, write_outputs=False)
            self.assertEqual(rep["status"], "UNVERIFIED")
            self.assertEqual(rep["matched_summary"]["count"], 0)
            self.assertEqual(rep["matched_comparisons"], [])
            self.assertIsNone(rep["matched_summary"]["max_relative_difference"])
            self.assertIsNone(rep["matched_summary"]["mean_absolute_relative_difference"])
            self.assertEqual(rep["one_d_applicability"]["foil_scan_18"]["n_points"], 0)
            for key in REQUIRED_KEYS:
                self.assertEqual(rep["inputs"]["required"][key]["status"], "NOT_AVAILABLE")
            for key in OPTIONAL_KEYS:
                self.assertEqual(rep["inputs"]["optional"]["entries"][key]["status"], "NOT_AVAILABLE")
                self.assertEqual(rep["optional_studies"][key]["status"], "NOT_AVAILABLE")
            self.assertEqual(set(rep["inputs"]["optional"]["missing"]), set(OPTIONAL_KEYS))
            checks = {c["name"]: c for c in rep["checks"]}
            self.assertFalse(checks["matched_comparisons_available"]["passed"])

    def test_optional_present_and_malformed_files_are_handled_without_fabricating_matches(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_cmp_optional_") as tmp:
            root = Path(tmp)
            opt_path = root / cmp.OPTIONAL_FILES["two_foil_proximity_v015"]
            opt_path.parent.mkdir(parents=True, exist_ok=True)
            # Unknown/minimal optional schema: registered as AVAILABLE but contributes zero points.
            opt_path.write_text(json.dumps({"status": "SYNTHETIC_OPTIONAL", "note": "demo"}), encoding="utf-8")
            rep = cmp.run_comparison(root, write_outputs=False)
            entries = rep["inputs"]["optional"]["entries"]
            self.assertEqual(entries["two_foil_proximity_v015"]["status"], "AVAILABLE")
            self.assertNotIn("two_foil_proximity_v015", rep["inputs"]["optional"]["missing"])
            self.assertEqual(entries["mesh_convergence_v015"]["status"], "NOT_AVAILABLE")
            self.assertEqual(rep["optional_studies"]["two_foil_proximity_v015"]["status"], "SYNTHETIC_OPTIONAL")
            self.assertEqual(rep["optional_studies"]["two_foil_proximity_v015"]["n_canonical_fine_cases_integrated"], 0)
            self.assertEqual(rep["models"]["two_foil_proximity_v015"]["available"], False)
            self.assertEqual(rep["matched_summary"]["count"], 0)
            self.assertEqual(rep["status"], "UNVERIFIED")

            # Malformed optional JSON -> PARSE_ERROR, still no exception and still UNVERIFIED.
            bad = root / cmp.OPTIONAL_FILES["mesh_convergence_v015"]
            bad.write_text("{not-json", encoding="utf-8")
            rep_bad = cmp.run_comparison(root, write_outputs=False)
            self.assertEqual(rep_bad["inputs"]["optional"]["entries"]["mesh_convergence_v015"]["status"], "PARSE_ERROR")
            self.assertEqual(rep_bad["status"], "UNVERIFIED")

            # Writing outputs for an UNVERIFIED report works and still stays under 300 KB.
            out_json = root / "out.json"
            out_md = root / "out.md"
            rep_written = cmp.run_comparison(root, json_path=out_json, md_path=out_md, write_outputs=True)
            self.assertTrue(out_json.exists())
            self.assertTrue(out_md.exists())
            self.assertLess(out_json.stat().st_size, cmp.MAX_JSON_BYTES)
            self.assertEqual(rep_written["status"], "UNVERIFIED")
            md = out_md.read_text(encoding="utf-8")
            self.assertIn("UNVERIFIED", md)
            self.assertIn("无几何匹配对照点", md)

    def test_synthetic_pair_report_computes_metrics_from_inputs(self):
        fe_doc, mw_doc, r_dc, mw_ac = _paired_synthetic_docs()
        docs = {
            "ac_crosscheck_femm2d": fe_doc,
            "maxwell_block_3d": mw_doc,
            "femm_ac_probe": None,
            "foil_scan_v014": None,
            "maxwell_two_foils_3d": None,
        }
        rep = cmp.build_report(docs, optional_docs={})
        self.assertEqual(rep["matched_summary"]["count"], 1)
        self.assertEqual(rep["status"], "VERIFIED")
        row = rep["matched_comparisons"][0]
        self.assertTrue(row["comparable"])
        self.assertEqual(row["pair_family"], "single_foil_vs_maxwell_single_block")
        self.assertAlmostEqual(row["femm"]["r_ac_over_r_dc"], 2.0, places=12)
        self.assertAlmostEqual(row["maxwell"]["r_ac_over_r_dc"], 1.5, places=12)
        self.assertAlmostEqual(row["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"], (2.0 - 1.5) / 1.5, places=12)
        self.assertAlmostEqual(row["femm_vs_maxwell"]["r_ac_ohm_rel_diff"], (2.0 * r_dc - mw_ac) / mw_ac, places=12)
        # Independent 1-D recomputation from rho/t/f.
        rho = 1.0 / 58.0e6
        sym = slab_ac_resistance_factor(0.5e-3 / 2.0, 100.0e3, rho)
        dow = dowell_foil_factor(0.5e-3, 100.0e3, 1, rho)
        o = row["one_d"]
        self.assertAlmostEqual(o["two_sided_symmetric_f_r"], sym, places=12)
        self.assertAlmostEqual(o["one_sided_dowell_m1_f_r"], dow, places=12)
        self.assertAlmostEqual(o["femm_vs_two_sided_symmetric_1d_rel_diff"], (2.0 - sym) / sym, places=12)
        self.assertAlmostEqual(o["maxwell_vs_two_sided_symmetric_1d_rel_diff"], (1.5 - sym) / sym, places=12)
        self.assertAlmostEqual(o["femm_vs_one_sided_dowell_m1_rel_diff"], (2.0 - dow) / dow, places=12)
        self.assertAlmostEqual(o["maxwell_vs_one_sided_dowell_m1_rel_diff"], (1.5 - dow) / dow, places=12)
        ms = rep["matched_summary"]
        self.assertAlmostEqual(ms["max_relative_difference"]["abs_value"], 1.0 / 3.0, places=12)
        self.assertAlmostEqual(ms["mean_absolute_relative_difference"]["value"], 1.0 / 3.0, places=12)
        self.assertEqual(ms["metrics"]["femm_vs_maxwell_r_ac_over_r_dc"]["count"], 1)
        # Without optional docs, every other comparison is absent (only two models present).
        self.assertEqual(rep["unmatched_summary"]["count"], 0)

    def test_changed_input_moves_numbers_and_bad_geometry_drops_match(self):
        docs, _ = cmp.load_required_documents(ROOT)
        if not docs.get("ac_crosscheck_femm2d") or not docs.get("maxwell_block_3d"):
            self.skipTest("real required inputs unavailable")
        # Isolate the single-block family by passing no optional docs.
        base = cmp.build_report(copy.deepcopy(docs), optional_docs={})
        base_match = [r for r in base["matched_comparisons"] if r["pair_family"] == "single_foil_vs_maxwell_single_block"]
        self.assertEqual(len(base_match), 2)

        # Perturb the 100 kHz FEMM cross-check R_ac by +10% relative to Maxwell (from equality-ish).
        docs2 = copy.deepcopy(docs)
        case = next(c for c in docs2["ac_crosscheck_femm2d"]["femm_cases"] if c["case_id"] == "w5_d20_ac_100khz_fine")
        rho = float(case["rho_ohm_m"])
        r_dc = rho * 0.02 / (0.005 * 0.0005)
        new_ratio = 1.10 * base_match[0]["maxwell"]["r_ac_over_r_dc"]
        new_r_ac = new_ratio * r_dc
        case["impedance"]["re_ohm"] = new_r_ac
        case["circuit"]["voltage"]["re"] = new_r_ac
        rep = cmp.build_report(docs2, optional_docs={})
        self.assertEqual(rep["status"], "VERIFIED")
        row100 = next(r for r in rep["matched_comparisons"] if r["frequency_hz"] == 100.0e3)
        self.assertAlmostEqual(row100["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"], 0.10, places=10)
        self.assertAlmostEqual(rep["matched_summary"]["max_relative_difference"]["abs_value"], 0.10, places=10)
        self.assertAlmostEqual(
            rep["matched_summary"]["mean_absolute_relative_difference"]["value"],
            (0.10 + abs(base_match[1]["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"])) / 2.0,
            places=10,
        )

        # Change the 100 kHz FEMM cross-check width to 10 mm -> not comparable, excluded from stats.
        docs3 = copy.deepcopy(docs)
        case3 = next(c for c in docs3["ac_crosscheck_femm2d"]["femm_cases"] if c["case_id"] == "w5_d20_ac_100khz_fine")
        case3["geometry_mm"]["width_mm"] = 10.0
        case3["r_dc_analytic_ohm"] = rho * 0.02 / (0.010 * 0.0005)
        docs3["ac_crosscheck_femm2d"]["specs"]["w5_d20"]["width_mm"] = 10.0
        rep3 = cmp.build_report(docs3, optional_docs={})
        self.assertEqual(rep3["status"], "VERIFIED")
        self.assertEqual(rep3["matched_summary"]["count"], 1)
        self.assertEqual(len(rep3["matched_comparisons"]), 1)
        self.assertEqual(rep3["matched_comparisons"][0]["frequency_hz"], 400.0e3)
        bad = [
            u
            for u in rep3["unmatched_comparisons"]
            if u["femm"]["source"] == "ac_crosscheck_femm2d"
            and u["femm"]["case_id"] == "w5_d20_ac_100khz_fine"
            and u["maxwell"]["source"] == "maxwell_block_3d"
        ]
        self.assertEqual(len(bad), 1)
        self.assertFalse(bad[0]["comparable"])
        self.assertIn("width_mismatch", bad[0]["reason_codes"])
        self.assertIn("10 mm vs 5 mm", " ".join(bad[0]["reasons"]))
        self.assertTrue(bad[0]["excluded_from_matched_statistics"])

        # Change both 100 and 400 kHz cross-check widths -> zero matches -> UNVERIFIED, no fabricated stats.
        docs4 = copy.deepcopy(docs)
        for c in docs4["ac_crosscheck_femm2d"]["femm_cases"]:
            if c["case_id"] in ("w5_d20_ac_100khz_fine", "w5_d20_ac_400khz_fine"):
                c["geometry_mm"]["width_mm"] = 10.0
                c["r_dc_analytic_ohm"] = rho * 0.02 / (0.010 * 0.0005)
        docs4["ac_crosscheck_femm2d"]["specs"]["w5_d20"]["width_mm"] = 10.0
        rep4 = cmp.build_report(docs4, optional_docs={})
        self.assertEqual(rep4["matched_summary"]["count"], 0)
        self.assertEqual(rep4["matched_comparisons"], [])
        self.assertEqual(rep4["status"], "UNVERIFIED")
        self.assertIsNone(rep4["matched_summary"]["max_relative_difference"])
        self.assertIsNone(rep4["matched_summary"]["mean_absolute_relative_difference"])
        self.assertGreater(rep4["unmatched_summary"]["count"], 0)
        self.assertTrue(all(u["comparable"] is False for u in rep4["unmatched_comparisons"]))


# ---------------------------------------------------------------------------
# Real saved inputs (read-only)
# ---------------------------------------------------------------------------


class TestRealDataReadOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        docs, _ = cmp.load_required_documents(ROOT)
        if any(docs.get(k) is None for k in REQUIRED_KEYS):
            raise unittest.SkipTest("required AC comparison inputs are not all available")
        cls.docs = docs
        cls.optional_docs = cmp.load_optional_documents(ROOT)
        cls.paths_to_hash = []
        for key, candidates in cmp.REQUIRED_INPUTS.items():
            rel, path, exists = cmp._resolve_required_path(ROOT, candidates)
            if exists:
                cls.paths_to_hash.append(path)
        for rel in list(cmp.OPTIONAL_FILES.values()):
            p = ROOT / rel
            if p.exists():
                cls.paths_to_hash.append(p)
        cls.before_hashes = {str(p): _sha256(p) for p in cls.paths_to_hash}
        cls.report = cmp.run_comparison(ROOT, write_outputs=False)
        cls.after_hashes = {str(p): _sha256(p) for p in cls.paths_to_hash}

    def test_inputs_unchanged(self):
        self.assertEqual(self.before_hashes, self.after_hashes)
        checks = {c["name"]: c for c in self.report["checks"]}
        self.assertTrue(checks["required_inputs_unchanged"]["passed"])
        for key, entry in self.report["inputs"]["required"].items():
            self.assertEqual(entry["status"], "AVAILABLE", msg=key)
            self.assertEqual(entry["sha256_before"], entry["sha256_after"], msg=key)
            self.assertTrue(entry["unchanged"], msg=key)

    def test_all_gating_checks_pass(self):
        gating = [c for c in self.report["checks"] if c["gating"]]
        self.assertTrue(gating)
        self.assertTrue(all(c["passed"] for c in gating), msg=[c for c in gating if not c["passed"]])
        self.assertEqual(self.report["status"], "VERIFIED")
        checks = {c["name"]: c for c in self.report["checks"]}
        for name in (
            "matched_comparisons_available",
            "matched_values_finite",
            "femm_r_ac_recomputed_from_circuit_v_over_i",
            "maxwell_r_ac_recomputed_from_raw_solid_loss",
            "femm_r_dc_recomputed_matches_reported",
            "one_d_recompute_matches_foil_scan_reported",
            "one_d_recompute_matches_foil_scan_saved_summary",
            "one_d_symmetric_closed_form_vs_layer_solver",
            "one_d_dowell_vs_eddy_slab_consistent",
            "required_inputs_unchanged",
        ):
            self.assertIn(name, checks)
            self.assertTrue(checks[name]["passed"], msg=name)

    def test_matched_points_and_independent_recomputation(self):
        rep = self.report
        matched = rep["matched_comparisons"]
        has_two_foil_optional = self.report["models"]["two_foil_proximity_v015"].get("available") is True
        self.assertEqual(len(matched), 4 if has_two_foil_optional else 2)
        self.assertEqual(rep["matched_summary"]["count"], len(matched))
        self.assertTrue(all(r["comparable"] is True for r in matched))
        by_family: dict[str, list[dict]] = {}
        for r in matched:
            by_family.setdefault(r["pair_family"], []).append(r)
        single = {r["frequency_hz"]: r for r in by_family["single_foil_vs_maxwell_single_block"]}
        self.assertEqual(set(single), {100.0e3, 400.0e3})
        expected_single = {100.0e3: 0.04105213530136084, 400.0e3: 0.0036684309981381336}
        for f, row in single.items():
            f_ratio = row["femm"]["r_ac_over_r_dc"]
            m_ratio = row["maxwell"]["r_ac_over_r_dc"]
            self.assertAlmostEqual(f_ratio, 1.7628303297251258 if f == 100.0e3 else 3.3494057384879534, places=11)
            self.assertAlmostEqual(m_ratio, 1.69331608855 if f == 100.0e3 else 3.33716358415, places=11)
            rel = (f_ratio - m_ratio) / m_ratio
            self.assertAlmostEqual(row["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"], rel, places=13)
            self.assertAlmostEqual(rel, expected_single[f], places=12)
            # R_dc identical for the single-block pair.
            self.assertAlmostEqual(row["femm_vs_maxwell"]["r_dc_ohm_rel_diff"], 0.0, places=12)
            # Independent 1-D values from the analytical functions using row geometry/rho.
            t = row["geometry_mm"]["thickness_mm"] * 1e-3
            w = row["geometry_mm"]["width_mm"] * 1e-3
            rho = row["one_d"]["rho_ohm_m_used"]
            sym = slab_ac_resistance_factor(t / 2.0, f, rho)
            dow = dowell_foil_factor(t, f, 1, rho)
            o = row["one_d"]
            self.assertAlmostEqual(o["two_sided_symmetric_f_r"], sym, places=12)
            self.assertAlmostEqual(o["one_sided_dowell_m1_f_r"], dow, places=12)
            self.assertAlmostEqual(o["one_sided_eddy_slab_f_r"], slab_ac_resistance_factor(t, f, rho), places=12)
            # Layer solver cross-check.
            h_peak = 0.5 / w
            layer_fr = foil_layer_loss(t, w, f, -h_peak, +h_peak, rho_ohm_m=rho) * w * t / rho
            self.assertAlmostEqual(o["two_sided_layer_solver_f_r"], layer_fr, places=11)
            self.assertAlmostEqual(o["femm_vs_two_sided_symmetric_1d_rel_diff"], (f_ratio - sym) / sym, places=12)
            self.assertAlmostEqual(o["femm_vs_one_sided_dowell_m1_rel_diff"], (f_ratio - dow) / dow, places=12)
            self.assertAlmostEqual(o["maxwell_vs_two_sided_symmetric_1d_rel_diff"], (m_ratio - sym) / sym, places=12)
            self.assertAlmostEqual(o["maxwell_vs_one_sided_dowell_m1_rel_diff"], (m_ratio - dow) / dow, places=12)
        self.assertAlmostEqual(
            rep["matched_summary"]["by_pair_family"]["single_foil_vs_maxwell_single_block"]["metrics"]["femm_vs_maxwell_r_ac_over_r_dc"]["max_abs_rel_diff"],
            expected_single[100.0e3],
            places=12,
        )
        if has_two_foil_optional:
            two = {r["frequency_hz"]: r for r in by_family["two_coupled_foils_vs_maxwell_two_foils"]}
            self.assertEqual(set(two), {100.0e3, 400.0e3})
            expected_two = {
                100.0e3: (1.9250285743759141, 1.8968865207249999, 0.014835918408107105),
                400.0e3: (4.015811488882456, 4.182913294775, -0.03994866594564037),
            }
            for f, row in two.items():
                fr, mr, rel_expected = expected_two[f]
                self.assertAlmostEqual(row["femm"]["r_ac_over_r_dc"], fr, places=11)
                self.assertAlmostEqual(row["maxwell"]["r_ac_over_r_dc"], mr, places=11)
                self.assertAlmostEqual(row["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"], rel_expected, places=12)
                # Conductivity differs by 0.008%: R_dc rel diff reported, not hidden.
                self.assertAlmostEqual(row["femm_vs_maxwell"]["r_dc_ohm_rel_diff"], (0.00013792 - 1.0 / 58.0e6 * 0.02 / (0.005 * 0.0005)) / (1.0 / 58.0e6 * 0.02 / (0.005 * 0.0005)), places=9)
                self.assertAlmostEqual(row["maxwell"]["gap_mm"], 0.2, places=12)
                self.assertEqual(row["geometry_mm"]["foil_count"], 2)
                # 1-D recomputation from the FEMM rho used for that row.
                t = row["geometry_mm"]["thickness_mm"] * 1e-3
                rho = row["one_d"]["rho_ohm_m_used"]
                sym = slab_ac_resistance_factor(t / 2.0, f, rho)
                dow = dowell_foil_factor(t, f, 1, rho)
                o = row["one_d"]
                self.assertAlmostEqual(o["two_sided_symmetric_f_r"], sym, places=12)
                self.assertAlmostEqual(o["one_sided_dowell_m1_f_r"], dow, places=12)
                self.assertAlmostEqual(o["femm_vs_two_sided_symmetric_1d_rel_diff"], (fr - sym) / sym, places=11)
                self.assertAlmostEqual(o["femm_vs_one_sided_dowell_m1_rel_diff"], (fr - dow) / dow, places=11)
                self.assertAlmostEqual(o["maxwell_vs_two_sided_symmetric_1d_rel_diff"], (mr - sym) / sym, places=11)
                self.assertAlmostEqual(o["maxwell_vs_one_sided_dowell_m1_rel_diff"], (mr - dow) / dow, places=11)
        # Overall summary count/max/mean recomputed directly from matched rows.
        primary = [r["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"] for r in matched]
        ms = rep["matched_summary"]
        self.assertEqual(ms["metrics"]["femm_vs_maxwell_r_ac_over_r_dc"]["count"], len(matched))
        self.assertAlmostEqual(ms["metrics"]["femm_vs_maxwell_r_ac_over_r_dc"]["max_abs_rel_diff"], max(abs(v) for v in primary), places=13)
        self.assertAlmostEqual(ms["metrics"]["femm_vs_maxwell_r_ac_over_r_dc"]["mean_abs_rel_diff"], sum(abs(v) for v in primary) / len(primary), places=13)
        self.assertAlmostEqual(ms["max_relative_difference"]["abs_value"], max(abs(v) for v in primary), places=13)
        self.assertAlmostEqual(ms["mean_absolute_relative_difference"]["value"], sum(abs(v) for v in primary) / len(primary), places=13)

    def test_foil_scan_one_d_recompute_and_ranges(self):
        app = self.report["one_d_applicability"]["foil_scan_18"]
        self.assertEqual(app["n_points"], 18)
        self.assertEqual(len(app["points"]), 18)
        self.assertAlmostEqual(app["rho_ohm_m"], 1.724e-8, places=20)
        scan_doc = self.docs["foil_scan_v014"]
        cases_by_id = {c["case_id"]: c for c in scan_doc["cases"]}
        self.assertEqual(set(cases_by_id), {p["case_id"] for p in app["points"]})
        for p in app["points"]:
            case = cases_by_id[p["case_id"]]
            t = p["thickness_mm"] * 1e-3
            f = p["frequency_hz"]
            rho = app["rho_ohm_m"]
            # FEMM ratio recomputed from saved R_ac / analytic R_dc.
            r_dc = rho * 1.0 / ((p["width_mm"] * 1e-3) * t)
            ratio = case["r_ac_ohm"] / r_dc
            self.assertAlmostEqual(p["femm_r_ac_over_r_dc"], ratio, places=12)
            self.assertAlmostEqual(p["femm_r_ac_over_r_dc"], case["r_ac_ohm"] / case["r_dc_ohm"], places=12)
            # 1-D recomputed using eddy/Dowell functions.
            sym = slab_ac_resistance_factor(t / 2.0, f, rho)
            dow = dowell_foil_factor(t, f, 1, rho)
            self.assertAlmostEqual(p["two_sided_symmetric_f_r"], sym, places=12)
            self.assertAlmostEqual(p["one_sided_dowell_m1_f_r"], dow, places=12)
            self.assertAlmostEqual(p["rel_diff_vs_two_sided_symmetric"], (ratio - sym) / sym, places=12)
            self.assertAlmostEqual(p["rel_diff_vs_one_sided_dowell_m1"], (ratio - dow) / dow, places=12)
            self.assertAlmostEqual(p["outside_bracket_side"] is None, p["between_1d_brackets"])
            lo, hi = min(sym, dow), max(sym, dow)
            self.assertEqual(p["between_1d_brackets"], lo - 1e-12 <= ratio <= hi + 1e-12)
            self.assertTrue(p["two_sided_layer_solver_f_r"] is not None)
            self.assertAlmostEqual(p["two_sided_layer_solver_f_r"], sym, places=9)
            # Saved artifact side values remain consistent with independent recomputation.
            one_d_saved = case["one_d"]
            self.assertAlmostEqual(p["two_sided_symmetric_f_r"], one_d_saved["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(p["one_sided_dowell_m1_f_r"], one_d_saved["f_r_dowell_m1"], places=12)
        # Overall ranges match saved foil_scan summary and expected values.
        sym_o = app["vs_two_sided_symmetric"]["overall"]
        dow_o = app["vs_one_sided_dowell_m1"]["overall"]
        self.assertEqual(sym_o["n"], 18)
        self.assertEqual(dow_o["n"], 18)
        saved_one_d = scan_doc["summary"]["one_d_deviation"]
        self.assertAlmostEqual(sym_o["min"], saved_one_d["vs_symmetric_slab"]["overall"]["min"], places=12)
        self.assertAlmostEqual(sym_o["max"], saved_one_d["vs_symmetric_slab"]["overall"]["max"], places=12)
        self.assertEqual(sym_o["min_case"], saved_one_d["vs_symmetric_slab"]["overall"]["min_case"])
        self.assertEqual(sym_o["max_case"], saved_one_d["vs_symmetric_slab"]["overall"]["max_case"])
        self.assertAlmostEqual(dow_o["min"], saved_one_d["vs_dowell_m1"]["overall"]["min"], places=12)
        self.assertAlmostEqual(dow_o["max"], saved_one_d["vs_dowell_m1"]["overall"]["max"], places=12)
        self.assertEqual(dow_o["min_case"], saved_one_d["vs_dowell_m1"]["overall"]["min_case"])
        self.assertEqual(dow_o["max_case"], saved_one_d["vs_dowell_m1"]["overall"]["max_case"])
        self.assertAlmostEqual(sym_o["min"], 0.1716963599112143, places=12)
        self.assertAlmostEqual(sym_o["max"], 0.9157969810069928, places=12)
        self.assertAlmostEqual(dow_o["min"], -0.2982964257541095, places=12)
        self.assertAlmostEqual(dow_o["max"], 0.5836360292872255, places=12)
        bracket = app["bracket"]
        self.assertEqual(bracket["total"], 18)
        self.assertEqual(bracket["between_count"], 10)
        self.assertEqual(bracket["outside_count"], 8)
        self.assertEqual(len(bracket["outside_cases"]), 8)
        self.assertEqual(set(bracket["outside_cases"]), set(saved_one_d["between_1d_brackets"]["cases_not_between"]))
        af = app["applicability_failure"]
        self.assertEqual(af["outside_count"], 8)
        self.assertEqual(af["outside_cases"], bracket["outside_cases"])
        outside_pts = [p for p in app["points"] if not p["between_1d_brackets"]]
        af_sym = af["deviation_range_vs_two_sided_symmetric_on_outside_cases"]
        af_dow = af["deviation_range_vs_one_sided_dowell_m1_on_outside_cases"]
        self.assertAlmostEqual(af_sym["min"], min(p["rel_diff_vs_two_sided_symmetric"] for p in outside_pts), places=14)
        self.assertAlmostEqual(af_sym["max"], max(p["rel_diff_vs_two_sided_symmetric"] for p in outside_pts), places=14)
        self.assertAlmostEqual(af_dow["min"], min(p["rel_diff_vs_one_sided_dowell_m1"] for p in outside_pts), places=14)
        self.assertAlmostEqual(af_dow["max"], max(p["rel_diff_vs_one_sided_dowell_m1"] for p in outside_pts), places=14)
        self.assertAlmostEqual(af_sym["min"], 0.1716963599112143, places=12)
        self.assertAlmostEqual(af_dow["min"], 0.06936634141962389, places=12)
        self.assertAlmostEqual(af_dow["max"], 0.5836360292872255, places=12)
        # Grouped ranges by width / thickness / frequency.
        expected_points = app["points"]
        for dim_key, field, expected_keys, expected_n in (
            ("by_width_mm", "width_mm", {"5", "10", "20"}, 6),
            ("by_thickness_mm", "thickness_mm", {"0.1", "0.35", "0.5"}, 6),
            ("by_frequency_khz", "frequency_khz", {"100", "400"}, 9),
        ):
            for metric_key, val_key in (
                ("vs_two_sided_symmetric", "rel_diff_vs_two_sided_symmetric"),
                ("vs_one_sided_dowell_m1", "rel_diff_vs_one_sided_dowell_m1"),
            ):
                groups = app[metric_key][dim_key]
                self.assertEqual(set(groups), expected_keys, msg=(metric_key, dim_key))
                for gval, stats in groups.items():
                    members = [p for p in expected_points if cmp._key_num(p[field]) == gval]
                    self.assertEqual(stats["n"], expected_n, msg=(metric_key, dim_key, gval))
                    self.assertEqual(stats["n"], len(members))
                    vals = [p[val_key] for p in members]
                    self.assertAlmostEqual(stats["min"], min(vals), places=14)
                    self.assertAlmostEqual(stats["max"], max(vals), places=14)
                    self.assertAlmostEqual(stats["mean_abs"], sum(abs(v) for v in vals) / len(vals), places=14)
                    self.assertEqual(stats["outside_1d_bracket_count"], sum(1 for p in members if not p["between_1d_brackets"]))
        # Recompute consistency against saved values.
        rc = app["recompute_consistency"]["max_abs_diff_vs_reported_values"]
        for key in (
            "r_ac_over_r_dc",
            "two_sided_symmetric_f_r",
            "one_sided_dowell_m1_f_r",
            "rel_diff_vs_two_sided_symmetric",
            "rel_diff_vs_one_sided_dowell_m1",
        ):
            self.assertIsNotNone(rc[key])
            self.assertLess(rc[key], 1e-12, msg=key)
        self.assertLess(rc["layer_solver_two_sided_f_r"], 1e-9)
        saved_cmp = app["recompute_consistency"]["saved_summary_comparison"]
        self.assertTrue(saved_cmp["vs_symmetric_slab"]["cases_match"])
        self.assertTrue(saved_cmp["vs_dowell_m1"]["cases_match"])
        self.assertTrue(saved_cmp["between_1d_brackets_count"]["cases_match"])
        self.assertLess(saved_cmp["vs_symmetric_slab"]["max_abs_diff"], 1e-12)
        self.assertLess(saved_cmp["vs_dowell_m1"]["max_abs_diff"], 1e-12)

    def test_unmatched_comparisons_are_marked_and_excluded(self):
        rep = self.report
        matched_ids = {r["pair_id"] for r in rep["matched_comparisons"]}
        unmatched = rep["unmatched_comparisons"]
        self.assertTrue(unmatched)
        self.assertEqual(rep["unmatched_summary"]["count"], len(unmatched))
        self.assertEqual(rep["unmatched_summary"]["comparable_false_count"], len(unmatched))
        self.assertTrue(rep["unmatched_summary"]["excluded_from_matched_statistics"])
        self.assertEqual(sum(rep["unmatched_summary"]["by_maxwell_model"].values()), len(unmatched))
        for u in unmatched:
            self.assertIs(u["comparable"], False)
            self.assertIs(u["excluded_from_matched_statistics"], True)
            self.assertTrue(u["reasons"])
            self.assertEqual(len(u["reasons"]), len(u["reason_codes"]))
            self.assertNotIn(u["pair_id"], matched_ids)
            for reason, code in zip(u["reasons"], u["reason_codes"]):
                self.assertTrue(reason.startswith(code + ":"))
            self.assertNotIn("femm_vs_maxwell", u)
        # Required example: 10 mm FEMM single foil vs 5 mm Maxwell two foils.
        ex = next(
            u
            for u in unmatched
            if u["femm"]["source"] == "femm_ac_probe"
            and u["femm"]["case_id"] == "ac_100khz_fine"
            and u["maxwell"]["source"] == "maxwell_two_foils_3d"
            and u["maxwell"]["case_id"] == "maxwell_two_foils_f100khz"
        )
        self.assertFalse(ex["comparable"])
        self.assertEqual(ex["relation"], "different_topology_or_field_boundary")
        for code in (
            "foil_count_mismatch",
            "field_boundary_mismatch",
            "width_mismatch",
            "length_mismatch",
            "gap_mismatch",
        ):
            self.assertIn(code, ex["reason_codes"])
        self.assertTrue(any("width 10 mm vs 5 mm" in r for r in ex["reasons"]))
        # Foil-scan 5 x 0.5 mm (1 m deep) vs Maxwell 5 x 0.5 x 20 mm block: only length mismatches under the rule.
        scan_u = next(
            u
            for u in unmatched
            if u["femm"]["source"] == "foil_scan_v014"
            and u["femm"]["case_id"] == "w5mm_t0p5mm_f100khz"
            and u["maxwell"]["source"] == "maxwell_block_3d"
        )
        self.assertFalse(scan_u["comparable"])
        self.assertEqual(scan_u["relation"], "same_cross_section_different_length")
        self.assertEqual(scan_u["reason_codes"], ["length_mismatch"])
        # FEMM single 10 x 0.5 mm probe vs 5 mm Maxwell single block: width + length mismatch.
        probe_u = next(
            u
            for u in unmatched
            if u["femm"]["source"] == "femm_ac_probe"
            and u["femm"]["case_id"] == "ac_100khz_fine"
            and u["maxwell"]["source"] == "maxwell_block_3d"
        )
        self.assertEqual(probe_u["reason_codes"], ["width_mismatch", "length_mismatch"])
        # Maxwell two-foil unmatched entries must never be counted in matched stats.
        self.assertEqual(rep["matched_summary"]["count"], len(rep["matched_comparisons"]))

    def test_optional_files_are_registered_according_to_disk(self):
        rep = self.report
        entries = rep["inputs"]["optional"]["entries"]
        for key in OPTIONAL_KEYS:
            self.assertIn(key, entries)
            self.assertIn(key, rep["optional_studies"])
            if key in cmp.OPTIONAL_FILES:
                exists = (ROOT / cmp.OPTIONAL_FILES[key]).exists()
            else:
                exists = (ROOT / cmp.OPTIONAL_DIRS[key]).exists()
            if exists:
                self.assertNotEqual(entries[key]["status"], "NOT_AVAILABLE", msg=key)
                self.assertNotEqual(rep["optional_studies"][key]["status"], "NOT_AVAILABLE", msg=key)
                self.assertNotIn(key, rep["inputs"]["optional"]["missing"])
            else:
                self.assertEqual(entries[key]["status"], "NOT_AVAILABLE", msg=key)
                self.assertEqual(rep["optional_studies"][key]["status"], "NOT_AVAILABLE", msg=key)
                self.assertIn(key, rep["inputs"]["optional"]["missing"])
        # If the two-foil proximity study is present, its canonical fine AC cases are integrated.
        two_opt_available = entries["two_foil_proximity_v015"]["status"] == "AVAILABLE"
        self.assertEqual(rep["models"]["two_foil_proximity_v015"].get("available"), two_opt_available)
        if two_opt_available:
            self.assertEqual(rep["models"]["two_foil_proximity_v015"]["n_canonical_ac_points"], 2)
            self.assertEqual(
                sorted(p["femm"]["case_id"] for p in rep["matched_comparisons"] if p["pair_family"] == "two_coupled_foils_vs_maxwell_two_foils"),
                ["ac_100khz_fine", "ac_400khz_fine"],
            )
            excluded = {e["case_id"]: e["reason"] for e in rep["models"]["two_foil_proximity_v015"]["excluded_case_details"]}
            self.assertEqual(excluded.get("dc_0hz_fine"), "dc_anchor_case")
            self.assertEqual(excluded.get("ac_400khz_coarse"), "coarse_mesh_variant")
            self.assertEqual(excluded.get("ac_400khz_depth1m_fine"), "depth_check_variant")
            self.assertEqual(excluded.get("ac_400khz_widebox_fine"), "wide_box_variant")


# ---------------------------------------------------------------------------
# Saved deliverable
# ---------------------------------------------------------------------------


class TestSavedArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ARTIFACT_JSON.exists() or not ARTIFACT_MD.exists():
            raise unittest.SkipTest("ac_model_comparison_v015 artifacts not generated yet")
        cls.data = json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"))
        cls.md = ARTIFACT_MD.read_text(encoding="utf-8")
        cls.size = ARTIFACT_JSON.stat().st_size

    def test_schema_size_and_status(self):
        d = self.data
        self.assertEqual(d["schema"], cmp.SCHEMA)
        self.assertEqual(d["schema_version"], cmp.SCHEMA_VERSION)
        self.assertEqual(d["kind"], cmp.KIND)
        self.assertEqual(d["record_type"], cmp.RECORD_TYPE)
        self.assertEqual(d["hardware_release_status"], "NOT_RELEASED")
        self.assertLess(self.size, cmp.MAX_JSON_BYTES)
        self.assertIn(d["status"], ("VERIFIED", "UNVERIFIED", "FAILED"))
        self.assertEqual(d["generated_at_utc"][:2], "20")
        for key in (
            "inputs",
            "optional_studies",
            "matched_comparisons",
            "matched_summary",
            "unmatched_summary",
            "unmatched_comparisons",
            "one_d_applicability",
            "checks",
            "limitations",
            "definitions",
        ):
            self.assertIn(key, d)
        # Reprojection: JSON must be strict (no NaN/Infinity tokens).
        json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"), parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
        if d["matched_summary"]["count"] > 0:
            self.assertEqual(d["status"], "VERIFIED")
            self.assertEqual(d["matched_summary"]["count"], len(d["matched_comparisons"]))
        else:
            self.assertEqual(d["status"], "UNVERIFIED")

    def test_internal_consistency_of_saved_matched_and_unmatched(self):
        d = self.data
        matched = d["matched_comparisons"]
        ms = d["matched_summary"]
        self.assertEqual(ms["count"], len(matched))
        self.assertEqual(len(matched), 4)
        self.assertEqual(sorted(ms["by_pair_family"]), ["single_foil_vs_maxwell_single_block", "two_coupled_foils_vs_maxwell_two_foils"])
        for r in matched:
            self.assertIs(r["comparable"], True)
            f_ratio = r["femm"]["r_ac_over_r_dc"]
            m_ratio = r["maxwell"]["r_ac_over_r_dc"]
            d_mw = r["femm_vs_maxwell"]
            self.assertAlmostEqual(d_mw["r_ac_over_r_dc_rel_diff"], (f_ratio - m_ratio) / m_ratio, places=12)
            self.assertAlmostEqual(d_mw["r_ac_ohm_rel_diff"], (r["femm"]["r_ac_ohm"] - r["maxwell"]["r_ac_ohm"]) / r["maxwell"]["r_ac_ohm"], places=12)
            self.assertAlmostEqual(d_mw["r_dc_ohm_rel_diff"], (r["femm"]["r_dc_ohm"] - r["maxwell"]["r_dc_ohm"]) / r["maxwell"]["r_dc_ohm"], places=12)
            t = r["geometry_mm"]["thickness_mm"] * 1e-3
            f = r["frequency_hz"]
            rho = r["one_d"]["rho_ohm_m_used"]
            sym = slab_ac_resistance_factor(t / 2.0, f, rho)
            dow = dowell_foil_factor(t, f, 1, rho)
            o = r["one_d"]
            self.assertAlmostEqual(o["two_sided_symmetric_f_r"], sym, places=12)
            self.assertAlmostEqual(o["one_sided_dowell_m1_f_r"], dow, places=12)
            self.assertAlmostEqual(o["femm_vs_two_sided_symmetric_1d_rel_diff"], (f_ratio - sym) / sym, places=12)
            self.assertAlmostEqual(o["maxwell_vs_two_sided_symmetric_1d_rel_diff"], (m_ratio - sym) / sym, places=12)
            self.assertAlmostEqual(o["femm_vs_one_sided_dowell_m1_rel_diff"], (f_ratio - dow) / dow, places=12)
            self.assertAlmostEqual(o["maxwell_vs_one_sided_dowell_m1_rel_diff"], (m_ratio - dow) / dow, places=12)
        primary = [r["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"] for r in matched]
        m = ms["metrics"]["femm_vs_maxwell_r_ac_over_r_dc"]
        self.assertEqual(m["count"], 4)
        self.assertAlmostEqual(m["max_abs_rel_diff"], max(abs(v) for v in primary), places=12)
        self.assertAlmostEqual(m["mean_abs_rel_diff"], sum(abs(v) for v in primary) / len(primary), places=12)
        self.assertAlmostEqual(ms["max_relative_difference"]["abs_value"], max(abs(v) for v in primary), places=12)
        self.assertAlmostEqual(ms["mean_absolute_relative_difference"]["value"], sum(abs(v) for v in primary) / len(primary), places=12)
        # Every unmatched row is explicitly comparable=False and excluded; counts agree.
        unmatched = d["unmatched_comparisons"]
        self.assertEqual(d["unmatched_summary"]["count"], len(unmatched))
        self.assertEqual(d["unmatched_summary"]["comparable_false_count"], len(unmatched))
        matched_ids = {r["pair_id"] for r in matched}
        for u in unmatched:
            self.assertIs(u["comparable"], False)
            self.assertIs(u["excluded_from_matched_statistics"], True)
            self.assertTrue(u["reasons"])
            self.assertTrue(u["reason_codes"])
            self.assertNotIn(u["pair_id"], matched_ids)
        # 1-D applicability block consistency.
        app = d["one_d_applicability"]["foil_scan_18"]
        self.assertEqual(app["n_points"], 18)
        self.assertEqual(len(app["points"]), 18)
        self.assertEqual(app["bracket"]["between_count"] + app["bracket"]["outside_count"], 18)
        self.assertEqual(app["bracket"]["outside_count"], len(app["bracket"]["outside_cases"]))
        self.assertEqual(app["applicability_failure"]["outside_count"], app["bracket"]["outside_count"])
        self.assertEqual(app["applicability_failure"]["outside_cases"], app["bracket"]["outside_cases"])
        for dim_key in ("by_width_mm", "by_thickness_mm", "by_frequency_khz"):
            for metric_key in ("vs_two_sided_symmetric", "vs_one_sided_dowell_m1"):
                groups = app[metric_key][dim_key]
                self.assertEqual(sum(g["n"] for g in groups.values()), 18)
        checks = {c["name"]: c for c in d["checks"]}
        gating = [c for c in d["checks"] if c["gating"]]
        self.assertTrue(all(c["passed"] for c in gating), msg=[c["name"] for c in gating if not c["passed"]])
        self.assertTrue(checks["required_inputs_unchanged"]["passed"])
        for key, entry in d["inputs"]["required"].items():
            self.assertEqual(entry["status"], "AVAILABLE", msg=key)
            self.assertTrue(entry["unchanged"], msg=key)
            self.assertEqual(entry["sha256_before"], entry["sha256_after"], msg=key)
            # The recorded hash still matches the current file on disk (read-only guarantee).
            # The artifact was produced on Windows where git checks text files out with
            # CRLF; GitHub's Linux checkout has LF, so accept the equivalent line-ending
            # canonical forms for tracked JSON inputs (content unchanged).
            raw = (ROOT / entry["path"]).read_bytes()
            lf = raw.replace(b"\r\n", b"\n")
            crlf = lf.replace(b"\n", b"\r\n")
            variants = {hashlib.sha256(b).hexdigest() for b in (raw, lf, crlf)}
            self.assertIn(entry["sha256_before"], variants, msg=key)

    def test_saved_artifact_matches_fresh_required_derived_results(self):
        fresh = cmp.run_comparison(ROOT, write_outputs=False)
        saved = self.data
        # Single-block family (required inputs only) must match a fresh recomputation exactly.
        saved_single = {
            r["frequency_hz"]: r for r in saved["matched_comparisons"] if r["pair_family"] == "single_foil_vs_maxwell_single_block"
        }
        fresh_single = {
            r["frequency_hz"]: r for r in fresh["matched_comparisons"] if r["pair_family"] == "single_foil_vs_maxwell_single_block"
        }
        self.assertEqual(set(saved_single), set(fresh_single))
        self.assertEqual(set(saved_single), {100.0e3, 400.0e3})
        for f in saved_single:
            a, b = saved_single[f], fresh_single[f]
            self.assertEqual(a["femm"]["case_id"], b["femm"]["case_id"])
            self.assertEqual(a["maxwell"]["case_id"], b["maxwell"]["case_id"])
            for key in ("r_ac_over_r_dc_rel_diff", "r_ac_ohm_rel_diff", "r_dc_ohm_rel_diff"):
                self.assertAlmostEqual(a["femm_vs_maxwell"][key], b["femm_vs_maxwell"][key], places=12)
            for key in (
                "two_sided_symmetric_f_r",
                "one_sided_dowell_m1_f_r",
                "femm_vs_two_sided_symmetric_1d_rel_diff",
                "maxwell_vs_two_sided_symmetric_1d_rel_diff",
                "femm_vs_one_sided_dowell_m1_rel_diff",
                "maxwell_vs_one_sided_dowell_m1_rel_diff",
            ):
                self.assertAlmostEqual(a["one_d"][key], b["one_d"][key], places=12, msg=key)
        # 1-D applicability for the 18-point foil scan (required input) must match fresh recomputation.
        sa = saved["one_d_applicability"]["foil_scan_18"]
        fa = fresh["one_d_applicability"]["foil_scan_18"]
        self.assertEqual(sa["n_points"], fa["n_points"])
        self.assertEqual(sa["bracket"]["between_count"], fa["bracket"]["between_count"])
        self.assertEqual(set(sa["bracket"]["outside_cases"]), set(fa["bracket"]["outside_cases"]))
        for key in ("vs_two_sided_symmetric", "vs_one_sided_dowell_m1"):
            for gkey in ("overall", "by_width_mm", "by_thickness_mm", "by_frequency_khz"):
                if gkey == "overall":
                    self.assertAlmostEqual(sa[key][gkey]["min"], fa[key][gkey]["min"], places=12)
                    self.assertAlmostEqual(sa[key][gkey]["max"], fa[key][gkey]["max"], places=12)
                else:
                    self.assertEqual(set(sa[key][gkey]), set(fa[key][gkey]))
                    for bucket in sa[key][gkey]:
                        self.assertAlmostEqual(sa[key][gkey][bucket]["min"], fa[key][gkey][bucket]["min"], places=12)
                        self.assertAlmostEqual(sa[key][gkey][bucket]["max"], fa[key][gkey][bucket]["max"], places=12)
        # Unmatched required single-foil pairs vs Maxwell block must match fresh count/status.
        saved_unmatched_ids = {u["pair_id"] for u in saved["unmatched_comparisons"]}
        fresh_unmatched_ids = {u["pair_id"] for u in fresh["unmatched_comparisons"]}
        # Every fresh pair_id that does not depend on optional docs must be present in the saved artifact.
        optional_sources = {"two_foil_proximity_v015"}
        for u in fresh["unmatched_comparisons"]:
            if u["femm"]["source"] not in optional_sources and u["maxwell"]["source"] != "maxwell_two_foils_3d":
                self.assertIn(u["pair_id"], saved_unmatched_ids)
        # Optional-derived counts: compare only when optional input hashes still match the saved artifact.
        opt_saved = saved["inputs"]["optional"]["entries"].get("two_foil_proximity_v015", {})
        opt_path = ROOT / cmp.OPTIONAL_FILES["two_foil_proximity_v015"]
        if opt_saved.get("status") == "AVAILABLE" and opt_path.exists() and _sha256(opt_path) == opt_saved.get("sha256"):
            self.assertEqual(saved["matched_summary"]["count"], fresh["matched_summary"]["count"])
            self.assertEqual(saved_unmatched_ids, fresh_unmatched_ids)

    def test_markdown_matches_json(self):
        d = self.data
        md = self.md
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("同几何可比较", md)
        self.assertIn("不可直接比较", md)
        self.assertIn("`comparable=False`", md)
        self.assertIn("匹配统计", md)
        for r in d["matched_comparisons"]:
            self.assertIn(r["femm"]["case_id"], md)
            self.assertIn(r["maxwell"]["case_id"], md)
            self.assertIn(cmp._pct(r["femm_vs_maxwell"]["r_ac_over_r_dc_rel_diff"]), md)
        for p in d["one_d_applicability"]["foil_scan_18"]["points"]:
            self.assertIn(p["case_id"], md)
        for key, entry in d["inputs"]["required"].items():
            self.assertIn(entry["path"], md)
        for key, entry in d["inputs"]["optional"]["entries"].items():
            self.assertIn(entry["path"], md)
        # Key overall 1-D ranges and status lines.
        app = d["one_d_applicability"]["foil_scan_18"]
        self.assertIn(cmp._pct(app["vs_two_sided_symmetric"]["overall"]["min"]), md)
        self.assertIn(cmp._pct(app["vs_two_sided_symmetric"]["overall"]["max"]), md)
        self.assertIn(cmp._pct(app["vs_one_sided_dowell_m1"]["overall"]["min"]), md)
        self.assertIn(cmp._pct(app["vs_one_sided_dowell_m1"]["overall"]["max"]), md)
        self.assertIn(f"{app['bracket']['between_count']}/{app['bracket']['total']}", md)
        self.assertIn(f"{app['bracket']['outside_count']}/{app['bracket']['total']}", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertLess(ARTIFACT_MD.stat().st_size, 64 * 1024)

    def test_cli_writes_temp_outputs_without_touching_inputs(self):
        if not ARTIFACT_JSON.exists():
            self.skipTest("artifact missing")
        before = {
            str(ROOT / p): _sha256(ROOT / p)
            for p in list(cmp.OPTIONAL_FILES.values())
            if (ROOT / p).exists()
        }
        art_before = _sha256(ARTIFACT_JSON)
        with tempfile.TemporaryDirectory(prefix="pmdos_cmp_cli_") as tmp:
            out_json = Path(tmp) / "cmp.json"
            out_md = Path(tmp) / "cmp.md"
            rc = cmp.main(["--root", str(ROOT), "--json", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_json.exists() and out_md.exists())
            self.assertLess(out_json.stat().st_size, cmp.MAX_JSON_BYTES)
            doc = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertIn(doc["status"], ("VERIFIED", "UNVERIFIED"))
            self.assertEqual(doc["schema"], cmp.SCHEMA)
            me = cmp.render_markdown(doc)
            self.assertEqual(me, out_md.read_text(encoding="utf-8"))
        after = {
            str(ROOT / p): _sha256(ROOT / p)
            for p in list(cmp.OPTIONAL_FILES.values())
            if (ROOT / p).exists()
        }
        self.assertEqual(before, after)
        self.assertEqual(_sha256(ARTIFACT_JSON), art_before)


if __name__ == "__main__":
    unittest.main()
