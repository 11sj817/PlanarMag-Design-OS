"""Offline tests for the 1-D (eddy / Dowell) vs FEMM 2-D AC scan comparison.

Default tests never run FEMM/AEDT and never write the repository's main data:
  * pure formula tests (symmetric double-sided slab Re[(z/2)coth(z/2)] via
    ``analytical.eddy`` at half thickness, Dowell m=1 vs one-sided eddy slab,
    low-/high-Delta limits);
  * synthetic scan fixtures in temporary directories: validation, signed/abs
    errors, 1-D bracket classification, aggregates, trends/correlations,
    missing-file handling, malformed/inconsistent input rejection, output-path
    safety, JSON size cap, CLI success/failure paths, markdown caveats;
  * read-only re-derivation of the delivered
    ``artifacts/validation/dowell_vs_femm_ac_scan_v015.json`` / ``.md`` from the
    real ``foil_scan_v014.json`` (skipped if the artifacts were not generated):
    whole-record recomputation consistency, numeric ranges, group counts,
    18 case rows, source SHA-256, no absolute host paths, source data untouched.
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
import statistics
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.dowell.engine import dowell_foil_factor  # noqa: E402

_MOD_NAME = "pmdos_compare_dowell_femm_scan"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "compare_dowell_femm_scan.py")
assert _SPEC is not None and _SPEC.loader is not None
compare = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = compare
_SPEC.loader.exec_module(compare)

SCAN_JSON = ROOT / "artifacts" / "data_factory" / "femm_ac_probe" / "foil_scan_v014.json"
COMPARISON_JSON = ROOT / "artifacts" / "validation" / "dowell_vs_femm_ac_scan_v015.json"
COMPARISON_MD = ROOT / "artifacts" / "validation" / "dowell_vs_femm_ac_scan_v015.md"

RHO = COPPER_RHO_20_OHM_M
MU_R = 1.0
DEPTH_M = 1.0


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _synthetic_case(
    case_id: str,
    width_mm: float,
    thickness_mm: float,
    frequency_khz: float,
    ratio: float,
    *,
    with_one_d: bool = True,
    nodes: int = 1000,
    elements: int = 2000,
    kcl: float = 1e-12,
    block_kcl: float = 2e-12,
    power: float = 3e-11,
) -> dict:
    w = width_mm * 1e-3
    t = thickness_mm * 1e-3
    f = frequency_khz * 1e3
    r_dc = RHO * DEPTH_M / (w * t)
    r_ac = ratio * r_dc
    raw = {
        "case_id": case_id,
        "width_mm": width_mm,
        "thickness_mm": thickness_mm,
        "frequency_khz": frequency_khz,
        "width_m": w,
        "thickness_m": t,
        "frequency_hz": f,
        "solved": True,
        "mesh": {"nodes": nodes, "elements": elements},
        "r_dc_ohm": r_dc,
        "r_ac_ohm": r_ac,
        "r_ac_over_r_dc": ratio,
        "checks": {
            "kcl_current_residual_rel": kcl,
            "kcl_block_current_residual_rel": block_kcl,
            "power_identity_rel": power,
            "passed": True,
        },
    }
    if with_one_d:
        refs = compare.recompute_reference_factors(t, f, RHO, MU_R)
        sym = refs["f_r_symmetric_1d"]
        dow = refs["f_r_dowell_m1"]
        raw["penetration_ratio_delta"] = refs["penetration_ratio_delta"]
        raw["skin_depth_m"] = refs["skin_depth_m"]
        raw["one_d"] = {
            "f_r_symmetric_slab": sym,
            "f_r_dowell_m1": dow,
            "rel_diff_vs_symmetric_slab": (ratio - sym) / sym,
            "rel_diff_vs_dowell_m1": (ratio - dow) / dow,
            "between_1d_brackets": min(sym, dow) < ratio < max(sym, dow),
        }
    return raw


def _synthetic_scan(*, with_one_d: bool = True) -> dict:
    """8-case synthetic scan (w 5/10 mm x t 0.1/0.5 mm x f 100/400 kHz)."""
    alpha_by_tf = {
        (0.1, 100.0): 1.5,   # above both 1-D references
        (0.1, 400.0): 0.5,   # between references
        (0.5, 100.0): -0.1,  # below both references (still > 1)
        (0.5, 400.0): 0.5,   # between references
    }
    cases = []
    for t_mm in (0.1, 0.5):
        for f_khz in (100.0, 400.0):
            for w_mm in (5.0, 10.0):
                refs = compare.recompute_reference_factors(t_mm * 1e-3, f_khz * 1e3, RHO, MU_R)
                sym = refs["f_r_symmetric_1d"]
                dow = refs["f_r_dowell_m1"]
                alpha = alpha_by_tf[(t_mm, f_khz)] + 0.05 * (w_mm - 5.0) / 5.0
                ratio = sym + alpha * (dow - sym)
                cid = f"syn_w{w_mm:g}mm_t{t_mm:g}mm_f{f_khz:g}khz"
                cases.append(_synthetic_case(cid, w_mm, t_mm, f_khz, ratio, with_one_d=with_one_d))
    return {
        "schema_version": "1.0",
        "scan_id": "synthetic_test_scan",
        "status": "SYNTHETIC_TEST_FIXTURE",
        "metadata": {
            "model": {
                "material": {"rho_ohm_m": RHO, "mu_r": MU_R},
                "settings": {"depth_m": DEPTH_M, "temperature_c": 20.0},
            }
        },
        "cases": cases,
    }


def _normalized_boundary_case(fr: float) -> dict:
    w_mm, t_mm, f_khz = 10.0, 0.5, 400.0
    w, t, f = w_mm * 1e-3, t_mm * 1e-3, f_khz * 1e3
    r_dc = RHO * DEPTH_M / (w * t)
    return {
        "case_id": "synthetic_boundary",
        "width_mm": w_mm,
        "thickness_mm": t_mm,
        "frequency_khz": f_khz,
        "width_m": w,
        "thickness_m": t,
        "frequency_hz": f,
        "mesh": {"nodes": 1, "elements": 2},
        "checks": {
            "passed": True,
            "kcl_current_residual_rel": 0.0,
            "kcl_block_current_residual_rel": 0.0,
            "power_identity_rel": 0.0,
        },
        "r_dc_ohm": r_dc,
        "r_ac_ohm": fr * r_dc,
        "f_r_femm_2d": fr,
        "stored": {},
    }


class TestReferenceFormulas(unittest.TestCase):
    def test_symmetric_slab_matches_direct_cmath_formula(self):
        for t_mm in (0.1, 0.35, 0.5):
            for f_khz in (100.0,400.0):
                t = t_mm * 1e-3
                f = f_khz * 1e3
                delta = t / skin_depth(f, RHO, MU_R)
                z = complex(1.0, 1.0) * delta
                direct = (0.5 * z / cmath.tanh(0.5 * z)).real
                got = compare.symmetric_slab_factor(t, f, RHO, MU_R)
                self.assertAlmostEqual(got, direct, places=12)
                # Same quantity as full-thickness eddy slab at half penetration ratio.
                self.assertAlmostEqual(got, slab_ac_resistance_factor(0.5 * t, f, RHO, MU_R), places=12)
                self.assertAlmostEqual(
                    got, dowell_foil_factor(0.5 * t, f, 1, RHO, MU_R), places=12
                )

    def test_dowell_m1_matches_eddy_one_sided(self):
        for t_mm in (0.1, 0.35, 0.5):
            for f_khz in (100.0, 400.0):
                t = t_mm * 1e-3
                f = f_khz * 1e3
                dow, eddy = compare.dowell_m1_factor(t, f, RHO, MU_R)
                self.assertAlmostEqual(dow, eddy, places=12)
                self.assertAlmostEqual(dow, dowell_foil_factor(t, f, m_layers=1, rho_ohm_m=RHO, mu_r=MU_R), places=12)
                refs = compare.recompute_reference_factors(t, f, RHO, MU_R)
                self.assertEqual(
                    set(refs),
                    {
                        "skin_depth_m",
                        "penetration_ratio_delta",
                        "f_r_symmetric_1d",
                        "f_r_dowell_m1",
                        "f_r_eddy_one_sided_m1",
                        "abs_diff_dowell_vs_eddy_one_sided",
                    },
                )
                self.assertLess(refs["abs_diff_dowell_vs_eddy_one_sided"], 1e-12)
                self.assertLess(refs["f_r_symmetric_1d"], refs["f_r_dowell_m1"])
                self.assertAlmostEqual(
                    refs["penetration_ratio_delta"], t / skin_depth(f, RHO, MU_R), places=12
                )

    def test_multilayer_m1_equals_single_layer_and_m2_is_larger(self):
        t, f = 0.5e-3, 400e3
        m1 = dowell_foil_factor(t, f, m_layers=1, rho_ohm_m=RHO, mu_r=MU_R)
        self.assertAlmostEqual(m1, slab_ac_resistance_factor(t, f, RHO, MU_R), places=12)
        self.assertEqual(m1, dowell_foil_factor(t, f, m_layers=1, rho_ohm_m=RHO, mu_r=MU_R))
        self.assertGreater(dowell_foil_factor(t, f, m_layers=2, rho_ohm_m=RHO, mu_r=MU_R), m1)

    def test_high_and_low_delta_limits(self):
        # Low Delta: both factors -> 1 from above.
        refs_low = compare.recompute_reference_factors(1e-6, 100e3, RHO, MU_R)
        self.assertLess(refs_low["penetration_ratio_delta"], 0.01)
        self.assertGreaterEqual(refs_low["f_r_dowell_m1"], 1.0)
        self.assertGreaterEqual(refs_low["f_r_symmetric_1d"], 1.0)
        self.assertAlmostEqual(refs_low["f_r_dowell_m1"], 1.0, places=5)
        self.assertAlmostEqual(refs_low["f_r_symmetric_1d"], 1.0, places=5)
        # High Delta: Dowell m=1 -> Delta, symmetric -> Delta/2.
        refs_high = compare.recompute_reference_factors(5e-3, 400e3, RHO, MU_R)
        delta = refs_high["penetration_ratio_delta"]
        self.assertGreater(delta, 40.0)
        self.assertAlmostEqual(refs_high["f_r_dowell_m1"] / delta, 1.0, places=6)
        self.assertAlmostEqual(refs_high["f_r_symmetric_1d"] / delta, 0.5, places=6)
        self.assertLess(refs_high["f_r_symmetric_1d"], refs_high["f_r_dowell_m1"])


class TestCaseComparisonLogic(unittest.TestCase):
    def test_bracket_positions_and_error_signs(self):
        refs = compare.recompute_reference_factors(0.5e-3, 400e3, RHO, MU_R)
        sym, dow = refs["f_r_symmetric_1d"], refs["f_r_dowell_m1"]
        self.assertLess(sym, dow)
        scenarios = [
            ("above_both", dow * 1.10, "above_both", False, 1.0, 1.0),
            ("between", 0.5 * (sym + dow), "between", True, 1.0, -1.0),
            ("below_both", sym * 0.95, "below_both", False, -1.0, -1.0),
            ("on_boundary", sym, "on_boundary", False, 0.0, -1.0),
        ]
        for label, fr, pos, between, sign_sym, sign_dow in scenarios:
            with self.subTest(label=label):
                rec, cons = compare.compare_case(_normalized_boundary_case(fr), RHO, MU_R)
                self.assertEqual(rec["bracket_position"], pos)
                self.assertIs(rec["between_1d_refs"], between)
                self.assertAlmostEqual(rec["f_r_symmetric_1d"], sym, places=12)
                self.assertAlmostEqual(rec["f_r_dowell_m1"], dow, places=12)
                self.assertAlmostEqual(
                    rec[compare.SIGNED_KEY_SYM], (fr - sym) / sym, places=12
                )
                self.assertAlmostEqual(
                    rec[compare.SIGNED_KEY_DOW], (fr - dow) / dow, places=12
                )
                self.assertAlmostEqual(rec[compare.ABS_KEY_SYM], abs(rec[compare.SIGNED_KEY_SYM]), places=15)
                self.assertAlmostEqual(rec[compare.ABS_KEY_DOW], abs(rec[compare.SIGNED_KEY_DOW]), places=15)
                if sign_sym > 0:
                    self.assertGreater(rec[compare.SIGNED_KEY_SYM], 0.0)
                elif sign_sym < 0:
                    self.assertLess(rec[compare.SIGNED_KEY_SYM], 0.0)
                else:
                    self.assertEqual(rec[compare.SIGNED_KEY_SYM], 0.0)
                if sign_dow > 0:
                    self.assertGreater(rec[compare.SIGNED_KEY_DOW], 0.0)
                else:
                    self.assertLess(rec[compare.SIGNED_KEY_DOW], 0.0)
                self.assertLess(cons["abs_diff_dowell_vs_eddy_one_sided"], 1e-12)
                self.assertAlmostEqual(rec["w_over_t"], 20.0, places=12)

    def test_helpers_average_ranks_and_correlations(self):
        self.assertEqual(compare._average_ranks([10.0, 10.0, 20.0]), [1.5, 1.5, 3.0])
        self.assertEqual(compare._average_ranks([3.0, 1.0, 2.0]), [3.0, 1.0, 2.0])
        self.assertAlmostEqual(compare._pearson([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]), 1.0, places=12)
        self.assertAlmostEqual(compare._pearson([1.0, 2.0, 3.0], [6.0, 4.0, 2.0]), -1.0, places=12)
        self.assertIsNone(compare._pearson([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]))
        self.assertAlmostEqual(compare._spearman([1.0, 2.0, 3.0], [10.0, 20.0, 30.0]), 1.0, places=12)
        self.assertAlmostEqual(compare._spearman([1.0, 2.0, 3.0], [30.0, 20.0, 10.0]), -1.0, places=12)
        self.assertEqual(compare._increases_decreases([1.0, 2.0, 3.0]), (2, 0))
        self.assertEqual(compare._increases_decreases([3.0, 2.0, 1.0]), (0, 2))
        # Ties are not counted as strict increase/decrease.
        self.assertEqual(compare._increases_decreases([1.0, 1.0, 3.0]), (1, 0))
        self.assertEqual(compare._num_key(5.0), "5")
        self.assertEqual(compare._num_key(0.35), "0.35")


class TestSyntheticComparisonAndIO(unittest.TestCase):
    def test_synthetic_build_comparison_aggregates_and_trends(self):
        scan = _synthetic_scan()
        result = compare.build_comparison(scan, source_sha256="0" * 64, source_rel_path="synthetic.json")
        self.assertEqual(result["comparison_id"], compare.COMPARISON_ID)
        self.assertEqual(result["schema_version"], "1.0")
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["hardware_status"], "NOT_RELEASED")
        self.assertEqual(result["provenance"]["source_scan_json"], "synthetic.json")
        cases = result["cases"]
        self.assertEqual(len(cases), 8)
        self.assertEqual(len({c["case_id"] for c in cases}), 8)

        for c in cases:
            t, f = c["thickness_m"], c["frequency_hz"]
            sym = compare.symmetric_slab_factor(t, f, RHO, MU_R)
            dow = compare.dowell_m1_factor(t, f, RHO, MU_R)[0]
            self.assertAlmostEqual(c["f_r_symmetric_1d"], sym, places=12)
            self.assertAlmostEqual(c["f_r_dowell_m1"], dow, places=12)
            self.assertAlmostEqual(c[compare.SIGNED_KEY_SYM], (c["f_r_femm_2d"] - sym) / sym, places=12)
            self.assertAlmostEqual(c[compare.SIGNED_KEY_DOW], (c["f_r_femm_2d"] - dow) / dow, places=12)
            low, high = min(sym, dow), max(sym, dow)
            if c["f_r_femm_2d"] > high:
                self.assertEqual(c["bracket_position"], "above_both")
            elif c["f_r_femm_2d"] < low:
                self.assertEqual(c["bracket_position"], "below_both")
            elif low < c["f_r_femm_2d"] < high:
                self.assertEqual(c["bracket_position"], "between")
            else:
                self.assertEqual(c["bracket_position"], "on_boundary")
            self.assertEqual(c["between_1d_refs"], c["bracket_position"] == "between")

        overall = result["aggregates"]["overall"]
        self.assertEqual(overall["n"], 8)
        self.assertEqual(
            overall["between_1d_refs_count"] + overall["above_both_count"] + overall["below_both_count"],
            8,
        )
        self.assertGreaterEqual(overall["between_1d_refs_count"], 1)
        self.assertGreaterEqual(overall["above_both_count"], 1)
        self.assertGreaterEqual(overall["below_both_count"], 1)
        for key in ("mean_signed_rel_err", "mean_abs_rel_err", "max_abs_rel_err", "min_signed_rel_err", "max_signed_rel_err"):
            self.assertIn(key, overall["vs_symmetric_1d"])
            self.assertIn(key, overall["vs_dowell_m1"])
        sym_vals = [c[compare.SIGNED_KEY_SYM] for c in cases]
        dow_abs = [c[compare.ABS_KEY_DOW] for c in cases]
        self.assertAlmostEqual(overall["vs_symmetric_1d"]["mean_signed_rel_err"], statistics.fmean(sym_vals), places=12)
        self.assertAlmostEqual(overall["vs_symmetric_1d"]["mean_abs_rel_err"], statistics.fmean(abs(v) for v in sym_vals), places=12)
        self.assertAlmostEqual(overall["vs_dowell_m1"]["max_abs_rel_err"], max(dow_abs), places=12)

        agg = result["aggregates"]
        self.assertEqual(set(agg["by_thickness_mm"]), {"0.1", "0.5"})
        self.assertEqual(set(agg["by_width_mm"]), {"5", "10"})
        self.assertEqual(set(agg["by_frequency_khz"]), {"100", "400"})
        self.assertEqual(len(agg["by_thickness_frequency"]), 4)
        self.assertEqual(sum(g["n"] for g in agg["by_thickness_frequency"].values()), 8)
        for group in agg["by_thickness_frequency"].values():
            self.assertEqual(group["n"], 2)
            self.assertIn("penetration_ratio_delta", group)
            self.assertIn("widths_mm", group)
        self.assertEqual(agg["by_thickness_mm"]["0.1"]["n"], 4)
        self.assertEqual(agg["by_width_mm"]["5"]["n"], 4)
        self.assertEqual(agg["by_frequency_khz"]["100"]["n"], 4)

        trends = result["trends"]
        wt = trends["width_at_fixed_thickness_frequency"]
        self.assertEqual(wt["pairs_checked"], 4)
        self.assertEqual(wt["pairs_increasing_f_r_femm_2d"], 4)
        self.assertEqual(wt["pairs_increasing_vs_symmetric_1d"], 4)
        self.assertEqual(wt["pairs_increasing_vs_dowell_m1"], 4)
        self.assertEqual(len(wt["groups"]), 4)
        self.assertEqual(trends["thickness_at_fixed_width_frequency"]["pairs_checked"], 4)
        self.assertEqual(trends["frequency_at_fixed_width_thickness"]["pairs_checked"], 4)
        self.assertEqual(len(trends["delta_levels_vs_dowell_m1"]), 4)
        self.assertEqual(trends["correlations"]["n_cases"], 8)
        corr_sym = trends["correlations"]["vs_symmetric_1d"]["width_mm"]
        self.assertIsInstance(corr_sym["spearman"], float)
        self.assertTrue(math.isfinite(corr_sym["spearman"]))
        self.assertIsInstance(corr_sym["pearson"], float)

        self.assertIsInstance(result["observations"], list)
        self.assertGreaterEqual(len(result["observations"]), 5)
        self.assertTrue(all({"id", "text"} == set(o) for o in result["observations"]))
        self.assertEqual(len(result["considered_not_applied"]), 2)
        self.assertTrue(all(item["applied"] is False for item in result["considered_not_applied"]))
        self.assertGreaterEqual(len(result["limitations"]), 5)
        json_text = json.dumps(compare.to_jsonable(result), ensure_ascii=False, allow_nan=False)
        self.assertGreater(len(json_text), 0)
        # JSON round-trip preserves the record.
        self.assertEqual(json.loads(json_text), compare.to_jsonable(result))

    def test_build_comparison_without_optional_stored_one_d(self):
        scan = _synthetic_scan(with_one_d=False)
        result = compare.build_comparison(scan)
        val = result["source_validation"]
        self.assertEqual(val["cases_validated"], 8)
        self.assertEqual(val["cases_with_stored_one_d_or_delta"], 0)
        self.assertIsNone(val["max_rel_diff_stored_f_r_symmetric_slab"])
        self.assertIsNone(val["max_rel_diff_stored_f_r_dowell_m1"])
        self.assertEqual(val["stored_between_1d_brackets_checked"], 0)
        self.assertEqual(len(result["cases"]), 8)
        md = compare.build_markdown(result)
        self.assertIn("dowell_vs_femm_ac_scan_v015", md)

    def test_markdown_contains_tables_observations_and_caveats(self):
        result = compare.build_comparison(_synthetic_scan())
        md = compare.build_markdown(result)
        self.assertIn("# 1-D 交流损耗模型 vs FEMM 2-D 单箔 AC 扫描", md)
        self.assertIn("`COMPLETED`", md)
        self.assertIn("`NOT_RELEASED`", md)
        self.assertIn("不包含有限宽边缘效应", md)
        self.assertIn("不是通用设计规则", md)
        self.assertIn("| 分组 | Δ | n |", md)
        self.assertIn("| case | w(mm) | t(mm) | f(kHz) |", md)
        for c in result["cases"]:
            self.assertIn(c["case_id"], md)
        for ob in result["observations"]:
            self.assertIn(ob["text"], md)
        self.assertIn("Dowell 多层 m>1", md)
        self.assertIn("斜入射", md)
        self.assertEqual(md.count("| syn_"), 8)

    def test_output_path_safety(self):
        scan = _synthetic_scan()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inp = tmp / "scan.json"
            inp.write_text(json.dumps(scan), encoding="utf-8")
            before = _sha256_file(inp)
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, inp, out_md)
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, out_json, inp)
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, out_json, out_json)
            self.assertEqual(_sha256_file(inp), before)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())
            self.assertEqual(_sha256_file(inp), before)

    def test_missing_input_file_handling(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            missing = tmp / "does_not_exist.json"
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"
            with self.assertRaises(FileNotFoundError):
                compare.run_comparison(missing, out_json, out_md)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = compare.main(["--input", str(missing), "--out", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 2)
            self.assertIn("source scan JSON not found", err.getvalue())
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())

    def test_malformed_json_handling(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bad = tmp / "bad.json"
            bad.write_text("{not valid json", encoding="utf-8")
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"
            with self.assertRaises(json.JSONDecodeError):
                compare.run_comparison(bad, out_json, out_md)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = compare.main(["--input", str(bad), "--out", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 2)
            self.assertIn("error:", err.getvalue())
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())
            # Non-UTF-8 bytes are rejected with a clear ScanDataError.
            binary = tmp / "binary.json"
            binary.write_bytes(b"\xff\xfe\x00")
            with self.assertRaises(compare.ScanDataError):
                compare.run_comparison(binary, out_json, out_md)

    def test_malformed_and_inconsistent_inputs_rejected(self):
        base = _synthetic_scan()

        def mutated(fn):
            scan = copy.deepcopy(base)
            fn(scan)
            return scan

        mutations = {
            "empty_cases": lambda s: s.__setitem__("cases", []),
            "cases_not_list": lambda s: s.__setitem__("cases", "nope"),
            "missing_metadata": lambda s: s.pop("metadata"),
            "missing_rho": lambda s: s["metadata"]["model"]["material"].pop("rho_ohm_m"),
            "negative_rho": lambda s: s["metadata"]["model"]["material"].__setitem__("rho_ohm_m", -1.0),
            "unsolved": lambda s: s["cases"][0].__setitem__("solved", False),
            "failed_checks": lambda s: s["cases"][0]["checks"].__setitem__("passed", False),
            "missing_checks": lambda s: s["cases"][0].pop("checks"),
            "negative_residual": lambda s: s["cases"][0]["checks"].__setitem__("power_identity_rel", -1.0),
            "missing_mesh": lambda s: s["cases"][0].pop("mesh"),
            "zero_nodes": lambda s: s["cases"][0]["mesh"].__setitem__("nodes", 0),
            "bool_nodes": lambda s: s["cases"][0]["mesh"].__setitem__("nodes", True),
            "missing_case_id": lambda s: s["cases"][0].pop("case_id"),
            "duplicate_case_id": lambda s: s["cases"][1].__setitem__("case_id", s["cases"][0]["case_id"]),
            "wide_width_m_mismatch": lambda s: s["cases"][0].__setitem__("width_m", s["cases"][0]["width_m"] * 1.1),
            "r_dc_mismatch": lambda s: s["cases"][0].__setitem__("r_dc_ohm", s["cases"][0]["r_dc_ohm"] * 1.01),
            "r_ratio_mismatch": lambda s: s["cases"][0].__setitem__("r_ac_over_r_dc", s["cases"][0]["r_ac_over_r_dc"] * 1.01),
            "r_ac_below_r_dc": lambda s: s["cases"][0].__setitem__("r_ac_ohm", s["cases"][0]["r_dc_ohm"] * 0.5),
            "nan_r_ac": lambda s: s["cases"][0].__setitem__("r_ac_ohm", float("nan")),
            "stored_sym_mismatch": lambda s: s["cases"][0]["one_d"].__setitem__(
                "f_r_symmetric_slab", s["cases"][0]["one_d"]["f_r_symmetric_slab"] * 1.001
            ),
            "stored_dowell_mismatch": lambda s: s["cases"][0]["one_d"].__setitem__(
                "f_r_dowell_m1", s["cases"][0]["one_d"]["f_r_dowell_m1"] * 1.001
            ),
            "stored_reldiff_mismatch": lambda s: s["cases"][0]["one_d"].__setitem__(
                "rel_diff_vs_symmetric_slab", s["cases"][0]["one_d"]["rel_diff_vs_symmetric_slab"] + 1e-3
            ),
            "stored_between_flipped": lambda s: s["cases"][0]["one_d"].__setitem__(
                "between_1d_brackets", not s["cases"][0]["one_d"]["between_1d_brackets"]
            ),
            "stored_delta_mismatch": lambda s: s["cases"][0].__setitem__(
                "penetration_ratio_delta", s["cases"][0]["penetration_ratio_delta"] * 1.001
            ),
            "stored_skin_depth_mismatch": lambda s: s["cases"][0].__setitem__(
                "skin_depth_m", s["cases"][0]["skin_depth_m"] * 1.001
            ),
        }
        for name, fn in mutations.items():
            with self.subTest(mutation=name):
                with self.assertRaises(compare.ScanDataError):
                    compare.build_comparison(mutated(fn))

        # The untouched synthetic fixture is valid.
        result = compare.build_comparison(copy.deepcopy(base))
        self.assertEqual(len(result["cases"]), 8)

    def test_write_outputs_size_cap_prevents_writing(self):
        result = compare.build_comparison(_synthetic_scan())
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"
            with self.assertRaises(ValueError):
                compare.write_outputs(result, "# md", out_json, out_md, max_json_bytes=64)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())
            inp = tmp / "scan.json"
            inp.write_text(json.dumps(_synthetic_scan()), encoding="utf-8")
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, out_json, out_md, max_json_bytes=64)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())

    def test_run_comparison_and_cli_write_only_requested_temp_outputs(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inp = tmp / "scan.json"
            inp.write_text(json.dumps(_synthetic_scan()), encoding="utf-8")
            inp_sha = _sha256_file(inp)
            out_json = tmp / "nested" / "comparison.json"
            out_md = tmp / "nested" / "comparison.md"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = compare.main(["--input", str(inp), "--out", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 0)
            self.assertIn("compared 8 cases", stdout.getvalue())
            self.assertTrue(out_json.exists())
            self.assertTrue(out_md.exists())
            self.assertLessEqual(out_json.stat().st_size, compare.MAX_JSON_BYTES)
            self.assertEqual(_sha256_file(inp), inp_sha)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["provenance"]["source_scan_sha256"], inp_sha)
            self.assertEqual(data["provenance"]["source_scan_json"], "scan.json")
            self.assertEqual(data["aggregates"]["overall"]["n"], 8)
            self.assertEqual(len(data["cases"]), 8)
            md = out_md.read_text(encoding="utf-8")
            self.assertIn("## 限制", md)
            self.assertIn("## 复现", md)

            # Fixed timestamp through the library API gives byte-stable JSON apart from paths.
            result_a = compare.build_comparison(_synthetic_scan(), source_sha256=inp_sha, generated_utc="2026-01-01T00:00:00+00:00")
            result_b = compare.build_comparison(_synthetic_scan(), source_sha256=inp_sha, generated_utc="2026-01-01T00:00:00+00:00")
            self.assertEqual(result_a, result_b)


class TestDeliveredArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved comparison from the real scan JSON (no FEMM, no repo writes)."""

    @classmethod
    def setUpClass(cls):
        if not COMPARISON_JSON.exists() or not COMPARISON_MD.exists():
            raise unittest.SkipTest(
                f"comparison artifacts not generated yet: {COMPARISON_JSON} / {COMPARISON_MD}"
            )
        if not SCAN_JSON.exists():
            raise unittest.SkipTest(f"source foil scan artifact not found: {SCAN_JSON}")
        cls.artifact = json.loads(COMPARISON_JSON.read_text(encoding="utf-8"))
        cls.md = COMPARISON_MD.read_text(encoding="utf-8")
        cls.scan = json.loads(SCAN_JSON.read_text(encoding="utf-8"))
        cls.source_sha = _sha256_file(SCAN_JSON)

    def test_artifact_shape_compact_and_no_absolute_host_paths(self):
        self.assertLessEqual(COMPARISON_JSON.stat().st_size, 200 * 1024)
        self.assertGreater(COMPARISON_JSON.stat().st_size, 1000)
        self.assertGreater(COMPARISON_MD.stat().st_size, 1000)
        d = self.artifact
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["comparison_id"], "dowell_vs_femm_ac_scan_v015")
        self.assertEqual(d["status"], "COMPLETED")
        self.assertEqual(d["hardware_status"], "NOT_RELEASED")
        self.assertTrue(d["generated_utc"].endswith("+00:00"))
        self.assertEqual(
            set(d),
            {
                "schema_version",
                "comparison_id",
                "kind",
                "status",
                "status_meaning",
                "hardware_status",
                "generated_utc",
                "provenance",
                "definitions",
                "source_validation",
                "cases",
                "aggregates",
                "trends",
                "considered_not_applied",
                "limitations",
                "observations",
            },
        )
        raw = COMPARISON_JSON.read_text(encoding="utf-8")
        self.assertNotIn(str(ROOT), raw)
        self.assertNotIn("C:\\\\", raw)
        self.assertNotIn("D:\\\\", raw)
        self.assertNotIn("19863", raw)
        self.assertNotIn(str(ROOT), self.md)
        self.assertNotIn("C:\\Users", self.md)
        self.assertNotIn("D:\\Temp", self.md)
        # No NaN / Infinity tokens.
        json.loads(raw, parse_constant=lambda token: self.fail(f"non-finite JSON constant {token}"))

    def test_provenance_matches_source_scan(self):
        prov = self.artifact["provenance"]
        self.assertEqual(prov["source_scan_json"], "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json")
        self.assertEqual(prov["source_scan_sha256"], self.source_sha)
        self.assertEqual(prov["source_scan_status"], "VERIFIED_LIVE_AC")
        self.assertEqual(prov["source_cases_used"], 18)
        self.assertEqual(prov["script"], "scripts/compare_dowell_femm_scan.py")
        self.assertEqual(prov["constants"]["rho_ohm_m"], RHO)
        self.assertEqual(prov["constants"]["mu_r"], MU_R)
        self.assertEqual(prov["constants"]["depth_m"], DEPTH_M)
        self.assertIn("none", prov["solver_invocation"])
        defs = self.artifact["definitions"]
        self.assertIn("infinite-width", defs["scope_warning"])
        self.assertIn("do NOT include finite-width edge", defs["scope_warning"])
        self.assertIn("Re[(z/2)*coth(z/2)]", defs["symmetric_double_sided_1d"])
        self.assertIn("Re[z*coth(z)]", defs["dowell_m1_one_sided_1d"])

    def test_whole_record_matches_independent_recomputation(self):
        fresh = compare.build_comparison(
            self.scan,
            source_sha256=self.source_sha,
            source_rel_path="artifacts/data_factory/femm_ac_probe/foil_scan_v014.json",
            generated_utc=self.artifact["generated_utc"],
        )

        # Floating-point residuals (e.g. ~1e-16 provenance differences between
        # Windows/Linux libm) may differ in the last ulp across platforms; all
        # non-float fields must match exactly and all floats within 1e-9 rel.
        def _assert_close(a, b, path="root"):
            if isinstance(a, float) and isinstance(b, float):
                self.assertTrue(
                    math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12),
                    f"{path}: {a!r} != {b!r}",
                )
            elif isinstance(a, dict) and isinstance(b, dict):
                self.assertEqual(set(a), set(b), f"{path}: key mismatch")
                for key in a:
                    _assert_close(a[key], b[key], f"{path}.{key}")
            elif isinstance(a, list) and isinstance(b, list):
                self.assertEqual(len(a), len(b), f"{path}: length mismatch")
                for i, (x, y) in enumerate(zip(a, b)):
                    _assert_close(x, y, f"{path}[{i}]")
            else:
                self.assertEqual(a, b, path)

        _assert_close(fresh, self.artifact)

    def test_cases_match_source_scan_and_direct_module_formulas(self):
        cases = self.artifact["cases"]
        self.assertEqual(len(cases), 18)
        self.assertEqual([c["case_id"] for c in cases], [c["case_id"] for c in self.scan["cases"]])
        source_by_id = {c["case_id"]: c for c in self.scan["cases"]}
        for rec in cases:
            src = source_by_id[rec["case_id"]]
            self.assertEqual(rec["width_mm"], src["width_mm"])
            self.assertEqual(rec["thickness_mm"], src["thickness_mm"])
            self.assertEqual(rec["frequency_khz"], src["frequency_khz"])
            self.assertEqual(rec["mesh"], src["mesh"])
            self.assertEqual(rec["r_dc_ohm"], src["r_dc_ohm"])
            self.assertEqual(rec["r_ac_ohm"], src["r_ac_ohm"])
            self.assertEqual(rec["checks"]["passed"], True)
            fr = src["r_ac_ohm"] / src["r_dc_ohm"]
            self.assertAlmostEqual(rec["f_r_femm_2d"], fr, places=14)
            t, f = src["thickness_m"], src["frequency_hz"]
            sym = compare.symmetric_slab_factor(t, f, RHO, MU_R)
            dow = compare.dowell_m1_factor(t, f, RHO, MU_R)[0]
            self.assertAlmostEqual(rec["f_r_symmetric_1d"], sym, places=12)
            self.assertAlmostEqual(rec["f_r_dowell_m1"], dow, places=12)
            self.assertAlmostEqual(rec["f_r_symmetric_1d"], slab_ac_resistance_factor(t / 2.0, f, RHO, MU_R), places=12)
            self.assertAlmostEqual(rec["f_r_dowell_m1"], dowell_foil_factor(t, f, 1, RHO, MU_R), places=12)
            self.assertAlmostEqual(rec[compare.SIGNED_KEY_SYM], (fr - sym) / sym, places=12)
            self.assertAlmostEqual(rec[compare.SIGNED_KEY_DOW], (fr - dow) / dow, places=12)
            self.assertAlmostEqual(rec[compare.ABS_KEY_SYM], abs((fr - sym) / sym), places=12)
            self.assertAlmostEqual(rec[compare.ABS_KEY_DOW], abs((fr - dow) / dow), places=12)
            self.assertAlmostEqual(rec["penetration_ratio_delta"], t / skin_depth(f, RHO, MU_R), places=12)
            low, high = min(sym, dow), max(sym, dow)
            expected_pos = (
                "above_both" if fr > high else "below_both" if fr < low else "between" if low < fr < high else "on_boundary"
            )
            self.assertEqual(rec["bracket_position"], expected_pos)
            self.assertEqual(rec["between_1d_refs"], expected_pos == "between")
            self.assertAlmostEqual(rec["w_over_t"], src["width_m"] / src["thickness_m"], places=12)
            self.assertLess(rec["f_r_symmetric_1d"], rec["f_r_dowell_m1"])

    def test_numeric_ranges_and_aggregates(self):
        cases = self.artifact["cases"]
        by_id = {c["case_id"]: c for c in cases}
        overall = self.artifact["aggregates"]["overall"]
        sym = overall["vs_symmetric_1d"]
        dow = overall["vs_dowell_m1"]
        # Overall ranges (independently recomputed from the 18 case records above).
        sym_errors = [c[compare.SIGNED_KEY_SYM] for c in cases]
        dow_errors = [c[compare.SIGNED_KEY_DOW] for c in cases]
        self.assertAlmostEqual(sym["mean_signed_rel_err"], statistics.fmean(sym_errors), places=12)
        self.assertAlmostEqual(sym["mean_abs_rel_err"], statistics.fmean(abs(v) for v in sym_errors), places=12)
        self.assertAlmostEqual(sym["max_abs_rel_err"], max(abs(v) for v in sym_errors), places=12)
        self.assertAlmostEqual(sym["min_signed_rel_err"], min(sym_errors), places=12)
        self.assertAlmostEqual(sym["max_signed_rel_err"], max(sym_errors), places=12)
        self.assertAlmostEqual(dow["mean_signed_rel_err"], statistics.fmean(dow_errors), places=12)
        self.assertAlmostEqual(dow["mean_abs_rel_err"], statistics.fmean(abs(v) for v in dow_errors), places=12)
        self.assertAlmostEqual(dow["max_abs_rel_err"], max(abs(v) for v in dow_errors), places=12)
        self.assertAlmostEqual(dow["min_signed_rel_err"], min(dow_errors), places=12)
        self.assertAlmostEqual(dow["max_signed_rel_err"], max(dow_errors), places=12)

        # Expected ranges / extreme cases for this 18-case grid.
        self.assertAlmostEqual(sym["min_signed_rel_err"], 0.17169635991121376, places=12)
        self.assertAlmostEqual(sym["max_signed_rel_err"], 0.9157969810069928, places=12)
        self.assertEqual(sym["max_abs_case_id"], "w20mm_t0p35mm_f400khz")
        self.assertAlmostEqual(sym["mean_signed_rel_err"], 0.5721020824035631, places=12)
        self.assertAlmostEqual(dow["min_signed_rel_err"], -0.2982964257541095, places=12)
        self.assertEqual(dow["min_signed_case_id"], "w5mm_t0p5mm_f400khz")
        self.assertAlmostEqual(dow["max_abs_rel_err"], 0.5836360292872255, places=12)
        self.assertEqual(dow["max_abs_case_id"], "w20mm_t0p1mm_f400khz")
        self.assertAlmostEqual(dow["mean_abs_rel_err"], 0.23490358864213118, places=12)
        self.assertGreater(min(sym_errors), 0.0)
        self.assertLess(min(dow_errors), 0.0)
        self.assertGreater(max(dow_errors), 0.0)

        self.assertEqual(overall["n"], 18)
        self.assertEqual(overall["between_1d_refs_count"], 10)
        self.assertEqual(overall["above_both_count"], 8)
        self.assertEqual(overall["below_both_count"], 0)
        self.assertEqual(overall["on_boundary_count"], 0)
        self.assertEqual(overall["f_r_femm_2d_range"]["min_case_id"], "w5mm_t0p1mm_f100khz")
        self.assertEqual(overall["f_r_femm_2d_range"]["max_case_id"], "w20mm_t0p5mm_f400khz")
        self.assertAlmostEqual(overall["f_r_femm_2d_range"]["min"], 1.172037657568625, places=12)
        self.assertAlmostEqual(overall["f_r_femm_2d_range"]["max"], 4.137948922564783, places=12)
        for c in cases:
            self.assertGreaterEqual(c["f_r_femm_2d"], 1.0)
            self.assertGreater(c["f_r_femm_2d"], c["f_r_symmetric_1d"])

        # Group cardinalities and sums.
        agg = self.artifact["aggregates"]
        expected_partitions = {
            "by_thickness_mm": ({"0.1", "0.35", "0.5"}, 6),
            "by_width_mm": ({"5", "10", "20"}, 6),
            "by_frequency_khz": ({"100", "400"}, 9),
        }
        for key, (expected_keys, expected_n) in expected_partitions.items():
            self.assertEqual(set(agg[key]), expected_keys)
            self.assertEqual(sum(g["n"] for g in agg[key].values()), 18)
            for grp in agg[key].values():
                self.assertEqual(grp["n"], expected_n)
        tf = agg["by_thickness_frequency"]
        self.assertEqual(len(tf), 6)
        self.assertEqual(sum(g["n"] for g in tf.values()), 18)
        self.assertEqual({g["n"] for g in tf.values()}, {3})
        self.assertEqual(
            sorted(round(g["penetration_ratio_delta"], 6) for g in tf.values()),
            [0.478532, 0.957065, 1.674863, 2.392661, 3.349726, 4.785323],
        )
        # By-thickness summaries reported in the final comparison.
        self.assertAlmostEqual(agg["by_thickness_mm"]["0.1"]["vs_dowell_m1"]["mean_abs_rel_err"], 0.36803560137761754, places=12)
        self.assertEqual(agg["by_thickness_mm"]["0.1"]["vs_dowell_m1"]["max_abs_case_id"], "w20mm_t0p1mm_f400khz")
        self.assertAlmostEqual(agg["by_thickness_mm"]["0.35"]["vs_dowell_m1"]["mean_abs_rel_err"], 0.13803074174700816, places=12)
        self.assertEqual(agg["by_thickness_mm"]["0.35"]["vs_dowell_m1"]["max_abs_case_id"], "w5mm_t0p35mm_f400khz")
        self.assertAlmostEqual(agg["by_thickness_mm"]["0.5"]["vs_dowell_m1"]["mean_abs_rel_err"], 0.19864442280176786, places=12)
        self.assertEqual(agg["by_thickness_mm"]["0.5"]["vs_dowell_m1"]["max_abs_case_id"], "w5mm_t0p5mm_f400khz")
        self.assertAlmostEqual(agg["by_thickness_mm"]["0.1"]["vs_symmetric_1d"]["mean_abs_rel_err"], 0.4202155685030091, places=12)
        self.assertAlmostEqual(agg["by_thickness_mm"]["0.35"]["vs_symmetric_1d"]["mean_abs_rel_err"], 0.6750077184272056, places=12)
        self.assertEqual(agg["by_thickness_mm"]["0.35"]["vs_symmetric_1d"]["max_abs_case_id"], "w20mm_t0p35mm_f400khz")
        self.assertAlmostEqual(agg["by_thickness_mm"]["0.5"]["vs_symmetric_1d"]["mean_abs_rel_err"], 0.6210829602804746, places=12)
        self.assertEqual(agg["by_thickness_mm"]["0.5"]["vs_symmetric_1d"]["max_abs_case_id"], "w20mm_t0p5mm_f100khz")

    def test_trends_and_observations_consistent_with_cases(self):
        trends = self.artifact["trends"]
        wt = trends["width_at_fixed_thickness_frequency"]
        self.assertEqual(wt["pairs_checked"], 12)
        self.assertEqual(wt["pairs_increasing_f_r_femm_2d"], 12)
        self.assertEqual(wt["pairs_increasing_vs_symmetric_1d"], 12)
        self.assertEqual(wt["pairs_increasing_vs_dowell_m1"], 12)
        tt = trends["thickness_at_fixed_width_frequency"]
        self.assertEqual(tt["pairs_checked"], 12)
        self.assertEqual(tt["pairs_decreasing_vs_dowell_m1"], 12)
        self.assertEqual(tt["pairs_increasing_vs_dowell_m1"], 0)
        self.assertEqual(tt["pairs_increasing_vs_symmetric_1d"], 9)
        self.assertEqual(tt["pairs_decreasing_vs_symmetric_1d"], 3)
        ft = trends["frequency_at_fixed_width_thickness"]
        self.assertEqual(ft["pairs_checked"], 9)
        self.assertEqual(ft["pairs_increasing_vs_dowell_m1"], 3)
        self.assertEqual(ft["pairs_decreasing_vs_dowell_m1"], 6)
        self.assertEqual(ft["increasing_vs_dowell_m1_thicknesses_mm"], [0.1])
        self.assertEqual(ft["decreasing_vs_dowell_m1_thicknesses_mm"], [0.35, 0.5])
        levels = trends["delta_levels_vs_dowell_m1"]
        self.assertEqual(len(levels), 6)
        self.assertEqual([(lv["positive_count"], lv["negative_count"]) for lv in levels], [(3, 0), (3, 0), (2, 1), (0, 3), (0, 3), (0, 3)])
        corr = trends["correlations"]
        self.assertEqual(corr["n_cases"], 18)
        # Spot-check the sign of the descriptive correlations.
        self.assertGreater(corr["vs_symmetric_1d"]["width_mm"]["spearman"], 0.5)
        self.assertLess(corr["vs_dowell_m1"]["penetration_ratio_delta"]["spearman"], -0.7)
        self.assertGreater(corr["vs_dowell_m1"]["w_over_t"]["pearson"], 0.7)
        self.assertLess(abs(corr["vs_symmetric_1d"]["w_over_t"]["spearman"]), 0.2)

        obs = self.artifact["observations"]
        ids = [o["id"] for o in obs]
        self.assertIn("symmetric_1d_always_below_femm", ids)
        self.assertIn("delta_levels_and_sign_switch", ids)
        self.assertIn("empirical_only_not_design_rule", ids)
        self.assertEqual(len(ids), len(set(ids)))
        for o in obs:
            self.assertIn(o["text"], self.md)
            self.assertNotIn("nan", o["text"].lower())

        considered = self.artifact["considered_not_applied"]
        self.assertEqual(len(considered), 2)
        self.assertTrue(all(c["applied"] is False for c in considered))
        self.assertIn("m > 1", considered[0]["model"])
        self.assertIn("Oblique", considered[1]["model"])
        self.assertGreaterEqual(len(self.artifact["limitations"]), 6)
        joined_lim = " ".join(self.artifact["limitations"]).lower()
        self.assertIn("infinite-width", joined_lim)
        self.assertIn("not_released", joined_lim)
        self.assertIn("not universal design rules", joined_lim)

    def test_markdown_has_18_case_rows_and_key_caveats(self):
        md = self.md
        self.assertIn("dowell_vs_femm_ac_scan_v015", md)
        self.assertIn("`COMPLETED`", md)
        self.assertIn("`NOT_RELEASED`", md)
        self.assertIn("不包含有限宽边缘效应", md)
        self.assertIn("不是通用设计规则", md)
        self.assertIn("Dowell 多层 m>1", md)
        self.assertIn("斜入射", md)
        self.assertIn(self.source_sha, md)
        for rec in self.artifact["cases"]:
            self.assertIn(rec["case_id"], md)
            self.assertEqual(md.count(f"| {rec['case_id']} |"), 1)
        self.assertIn("+57.21%", md)
        self.assertIn("91.58%", md)
        self.assertIn("58.36%", md)
        self.assertIn("10/18", md)

    def test_source_scan_and_default_artifacts_untouched_by_temp_run(self):
        default_paths = [p for p in (COMPARISON_JSON, COMPARISON_MD) if p.exists()]
        before = {p: _sha256_file(p) for p in [SCAN_JSON, *default_paths]}
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            out_json = tmp / "cmp.json"
            out_md = tmp / "cmp.md"
            result = compare.run_comparison(SCAN_JSON, out_json, out_md)
            self.assertEqual(len(result["cases"]), 18)
            self.assertTrue(out_json.exists() and out_md.exists())
            self.assertLessEqual(out_json.stat().st_size, compare.MAX_JSON_BYTES)
            self.assertEqual(json.loads(out_json.read_text(encoding="utf-8"))["provenance"]["source_scan_sha256"], self.source_sha)
        after = {p: _sha256_file(p) for p in [SCAN_JSON, *default_paths]}
        self.assertEqual(before, after)
        self.assertEqual(_sha256_file(SCAN_JSON), self.source_sha)


if __name__ == "__main__":
    unittest.main()
