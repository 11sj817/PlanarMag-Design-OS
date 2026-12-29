"""Offline, read-only tests for the V0.1.7 FBW-open external trend analysis.

Covers ``scripts/analyze_fbw_trends_v017.py`` and the delivered artifacts
``artifacts/validation/fbw_external_trends_v017.{json,md}``.

No test starts a solver, touches the network or writes the repository's source
data.  Temporary copies are made only under ``tempfile.TemporaryDirectory`` to
exercise missing/corrupt-file handling.  Passing tests prove software/parser
behaviour and artifact-input consistency only; they do NOT validate the
third-party ANSYS Maxwell data, any Maxwell/FEMM model or any hardware design.
"""

from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import importlib.util
import io
import json
import math
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

_MOD_NAME = "pmdos_analyze_fbw_trends_v017"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "analyze_fbw_trends_v017.py")
assert _SPEC is not None and _SPEC.loader is not None
analyze = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = analyze
_SPEC.loader.exec_module(analyze)

MANIFEST_JSON = ROOT / "datasets" / "external" / "planar3d_benchmarks_v015.json"
EXT_DIR = ROOT / "datasets" / "external"
FBW_TAB = EXT_DIR / "planar3d" / "sources" / "FBW-open" / "ansys_fr_vs_freq_fbw.tab"
INT_TAB = EXT_DIR / "planar3d" / "sources" / "FBW-open" / "ansys_fr_vs_freq_int.tab"
README = EXT_DIR / "planar3d" / "sources" / "FBW-open" / "data_README.md"
ARTIFACT_JSON = ROOT / "artifacts" / "validation" / "fbw_external_trends_v017.json"
ARTIFACT_MD = ROOT / "artifacts" / "validation" / "fbw_external_trends_v017.md"
VSTATUS = "UNVERIFIED_EXTERNAL_REFERENCE"
FBW_REL = "planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab"
INT_REL = "planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab"
README_REL = "planar3d/sources/FBW-open/data_README.md"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _input_hashes() -> dict[str, str]:
    return {str(p): sha256_file(p) for p in (MANIFEST_JSON, FBW_TAB, INT_TAB, README)}


def independent_parse_tab(path: Path) -> dict[int, list[tuple[float, float]]]:
    """Test-local parser (csv module) independent of the script's parser."""
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh, delimiter="\t"))
    assert rows[0] == ["oz []", "Freq [kHz]", "SolidLoss [W]"]
    curves: dict[int, list[tuple[float, float]]] = {}
    for lineno, row in enumerate(rows[1:], start=2):
        assert len(row) == 3, f"line {lineno}: {row!r}"
        oz, freq, loss = int(row[0]), float(row[1]), float(row[2])
        curves.setdefault(oz, []).append((freq, loss))
    return curves


def collect_keys(obj: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            keys.add(str(key))
            keys |= collect_keys(value)
    elif isinstance(obj, list):
        for value in obj:
            keys |= collect_keys(value)
    return keys


def _assert_json_close(test: unittest.TestCase, observed, expected, path: str = "$") -> None:
    """Compare JSON-like structures with tiny float tolerance for cross-OS libm/libm differences."""
    if isinstance(expected, dict):
        test.assertIsInstance(observed, dict, path)
        test.assertEqual(set(observed), set(expected), path)
        for key in expected:
            _assert_json_close(test, observed[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        test.assertIsInstance(observed, list, path)
        test.assertEqual(len(observed), len(expected), path)
        for idx, (a, b) in enumerate(zip(observed, expected)):
            _assert_json_close(test, a, b, f"{path}[{idx}]")
    elif isinstance(expected, bool) or expected is None or isinstance(expected, str):
        test.assertEqual(observed, expected, path)
    elif isinstance(expected, int):
        test.assertEqual(observed, expected, path)
    elif isinstance(expected, float):
        test.assertIsInstance(observed, (int, float), path)
        test.assertTrue(math.isclose(float(observed), expected, rel_tol=1e-12, abs_tol=1e-15), f"{path}: {observed!r} != {expected!r}")
    else:
        test.assertEqual(observed, expected, path)


def _temp_external_copy(tmp: str) -> tuple[Path, Path]:
    """Copy only the tiny pinned external tree + manifest into a temp directory."""
    base = Path(tmp)
    shutil.copytree(EXT_DIR / "planar3d", base / "planar3d")
    temp_manifest = base / "planar3d_benchmarks_v015.json"
    shutil.copy2(MANIFEST_JSON, temp_manifest)
    return temp_manifest, base


class TestParsingAndStructure(unittest.TestCase):
    def test_real_tables_parse_counts_values_and_lines(self) -> None:
        fbw = analyze.parse_tab_bytes(FBW_TAB.read_bytes(), "FBW")
        intl = analyze.parse_tab_bytes(INT_TAB.read_bytes(), "INT")
        for key, table in (("FBW", fbw), ("INT", intl)):
            self.assertEqual(table["header"], analyze.TAB_HEADER)
            self.assertEqual(len(table["rows"]), 858)
            self.assertEqual(table["oz_values"], [1, 2, 3, 4, 5, 6])
            self.assertEqual(len(table["by_oz"]), 6)
            self.assertEqual(table["blank_lines_skipped"], 0)
            for oz in range(1, 7):
                self.assertEqual(len(table["by_oz"][oz]["frequencies_khz"]), 143)
                self.assertEqual(len(table["by_oz"][oz]["solid_loss_w"]), 143)
                self.assertEqual(table["by_oz"][oz]["source_lines"][0], 2 + (oz - 1) * 143)
                self.assertEqual(table["by_oz"][oz]["source_lines"][-1], 144 + (oz - 1) * 143)
            summary = analyze.validate_table_structure(table, key)
            self.assertEqual(summary["numeric_rows"], 858)
            self.assertEqual(summary["points_per_oz"], 143)
            self.assertEqual(summary["oz_values"], [1, 2, 3, 4, 5, 6])
            self.assertAlmostEqual(summary["frequency_khz_min"], 0.2, places=15)
            self.assertAlmostEqual(summary["frequency_khz_max"], 10000.0, places=12)
            self.assertTrue(summary["frequency_grid_identical_across_oz"])
            self.assertTrue(summary["frequency_grid_strictly_increasing"])
        self.assertEqual(fbw["by_oz"][1]["solid_loss_w"][0], 6.37035753132554)
        self.assertEqual(fbw["by_oz"][1]["solid_loss_w"][-1], 6.7212318436813)
        self.assertEqual(fbw["by_oz"][6]["solid_loss_w"][0], 1.06870351073321)
        self.assertEqual(set(fbw["by_oz"][1]["frequencies_khz"]), set(intl["by_oz"][1]["frequencies_khz"]))
        self.assertEqual(intl["by_oz"][1]["solid_loss_w"][0], 6.95352162782942)
        self.assertEqual(intl["by_oz"][6]["solid_loss_w"][-1], 10.0108377081861)

    def test_frequency_grid_regularity_and_near_duplicate_1mhz(self) -> None:
        table = analyze.parse_tab_bytes(FBW_TAB.read_bytes(), "FBW")
        grid = table["by_oz"][1]["frequencies_khz"]
        info = analyze.frequency_grid_regularity(grid)
        self.assertEqual(info["n_points"], 143)
        self.assertEqual(info["n_intervals"], 142)
        self.assertEqual(info["n_regular_intervals"], 139)
        self.assertEqual(len(info["irregular_intervals"]), 3)
        self.assertAlmostEqual(info["median_log10_step"], 1.0 / 30.0, places=12)
        self.assertAlmostEqual(info["approx_points_per_decade"], 30.0, places=10)
        step = info["min_log10_step"]
        self.assertAlmostEqual(step["from_khz"], 1000.0, places=12)
        self.assertAlmostEqual(step["to_khz"], 1002.37446725455, places=9)
        self.assertAlmostEqual(step["freq_gap_pct"], 0.237446725455, places=8)
        self.assertTrue(step["near_duplicate"])
        self.assertLess(step["log10_step"], 0.002)

    def test_missing_row_or_point_is_rejected(self) -> None:
        table = analyze.parse_tab_bytes(FBW_TAB.read_bytes(), "FBW")
        broken = copy.deepcopy(table)
        broken["rows"].pop()
        broken["by_oz"][6]["frequencies_khz"].pop()
        broken["by_oz"][6]["solid_loss_w"].pop()
        with self.assertRaises(analyze.FbwTrendDataError) as ctx:
            analyze.validate_table_structure(broken, "FBW")
        self.assertIn("857", str(ctx.exception))
        self.assertIn("858", str(ctx.exception))

        broken2 = copy.deepcopy(table)
        broken2["by_oz"].pop(6)
        broken2["oz_values"].remove(6)
        with self.assertRaises(analyze.FbwTrendDataError) as ctx2:
            analyze.validate_table_structure(broken2, "FBW")
        self.assertIn("oz values", str(ctx2.exception))

    def test_mismatched_grid_between_oz_is_rejected(self) -> None:
        table = analyze.parse_tab_bytes(FBW_TAB.read_bytes(), "FBW")
        broken = copy.deepcopy(table)
        broken["by_oz"][2]["frequencies_khz"][-1] += 1.0  # still strictly increasing, differs from oz=1 grid
        with self.assertRaises(analyze.FbwTrendDataError) as ctx:
            analyze.validate_table_structure(broken, "FBW")
        self.assertIn("frequency grid differs", str(ctx.exception))

    def test_parse_rejects_bad_content(self) -> None:
        header = '"oz []"\t"Freq [kHz]"\t"SolidLoss [W]"\n'
        bad_inputs: list[tuple[str, bytes]] = [
            ("empty", b""),
            ("bad_utf8", b"\xff\xfe\x00"),
            ("bad_header", b'"oz"\t"f"\t"loss"\n1\t0.2\t1.0\n'),
            ("no_rows", header.encode()),
            ("two_columns", (header + "1\t0.2\n").encode()),
            ("non_numeric", (header + "1\t0.2\tabc\n").encode()),
            ("nan", (header + "1\t0.2\tnan\n").encode()),
            ("inf", (header + "1\t0.2\tinf\n").encode()),
            ("zero_freq", (header + "1\t0\t1.0\n").encode()),
            ("negative_loss", (header + "1\t0.2\t-1.0\n").encode()),
            ("zero_loss", (header + "1\t0.2\t0\n").encode()),
            ("fractional_oz", (header + "1.5\t0.2\t1.0\n").encode()),
            ("zero_oz", (header + "0\t0.2\t1.0\n").encode()),
            ("duplicate_pair", (header + "1\t0.2\t1.0\n1\t0.2\t1.1\n").encode()),
            ("duplicate_freq_oz", (header + "1\t0.2\t1.0\n1\t0.200000\t1.1\n").encode()),
        ]
        for name, raw in bad_inputs:
            with self.subTest(name=name):
                with self.assertRaises(analyze.FbwTrendDataError):
                    analyze.parse_tab_bytes(raw, name)

    def test_parser_accepts_small_valid_table_and_blank_lines(self) -> None:
        raw = b'"oz []"\t"Freq [kHz]"\t"SolidLoss [W]"\n\n2\t1.0\t3.0\n1\t0.2\t6.0\n1\t1.0\t6.1\n'
        table = analyze.parse_tab_bytes(raw, "tiny")
        self.assertEqual(table["blank_lines_skipped"], 1)
        self.assertEqual(table["oz_values"], [1, 2])
        self.assertEqual(table["by_oz"][1]["solid_loss_w"], [6.0, 6.1])
        self.assertEqual(table["rows"][0]["line"], 3)


class TestPureCalculations(unittest.TestCase):
    def test_loglog_fit_recovers_power_law(self) -> None:
        x = [1.0, 2.0, 4.0, 8.0]
        y = [3.0 * v**2 for v in x]
        fit = analyze.loglog_fit(x, y)
        self.assertAlmostEqual(fit["slope"], 2.0, places=12)
        self.assertAlmostEqual(fit["prefactor"], 3.0, places=11)
        self.assertAlmostEqual(fit["r2"], 1.0, places=12)
        self.assertEqual(fit["n"], 4)
        self.assertEqual(fit["x_min"], 1.0)
        self.assertEqual(fit["x_max"], 8.0)
        for bad_x, bad_y in (([1.0], [1.0]), ([1.0, 2.0], [1.0]), ([0.0, 1.0], [1.0, 2.0]), ([1.0, 1.0], [2.0, 3.0]), ([1.0, 2.0], [1.0, -2.0])):
            with self.assertRaises(ValueError):
                analyze.loglog_fit(bad_x, bad_y)

    def test_curve_shape_summary_detects_single_dip_and_monotonic_run(self) -> None:
        freqs = [0.2, 1.0, 2.0, 3.0, 4.0, 10.0]
        losses = [10.0, 9.9, 9.8, 9.9, 10.5, 12.0]
        summary = analyze.curve_shape_summary(freqs, losses)
        self.assertEqual(summary["min_freq_khz"], 2.0)
        self.assertEqual(len(summary["turning_points"]), 1)
        self.assertEqual(summary["turning_points"][0]["kind"], "local_min")
        self.assertAlmostEqual(summary["dip_below_first_pct"], 2.0, places=12)
        self.assertFalse(summary["strictly_increasing"])
        self.assertTrue(summary["strictly_decreasing_before_min"])
        self.assertTrue(summary["strictly_increasing_after_min"])
        self.assertEqual(summary["min_loss_w"], 9.8)
        self.assertEqual(summary["max_loss_w"], 12.0)
        inc = analyze.curve_shape_summary([1.0, 2.0, 3.0, 4.0], [1.0, 2.0, 3.0, 4.0])
        self.assertTrue(inc["strictly_increasing"])
        self.assertEqual(inc["turning_points"], [])
        self.assertEqual(inc["dip_below_first_pct"], 0.0)
        for bad_f in ([2.0, 1.0, 3.0], [1.0, 1.0, 2.0]):
            with self.assertRaises(ValueError):
                analyze.curve_shape_summary(bad_f, [1.0, 2.0, 3.0])
        with self.assertRaises(ValueError):
            analyze.curve_shape_summary([1.0, 2.0], [1.0, 2.0])

    def test_band_power_law_fits(self) -> None:
        freqs = [0.2, 1.0, 2.0, 5.0, 10.0, 20.0, 100.0]
        losses = [2.0 * f**0.5 for f in freqs]
        fits = analyze.band_power_law_fits(freqs, losses, bands=(("a", 1.0, 10.0), ("b", 10.0, 100.0)))
        self.assertEqual(set(fits), {"a", "b"})
        self.assertAlmostEqual(fits["a"]["slope"], 0.5, places=12)
        self.assertAlmostEqual(fits["b"]["slope"], 0.5, places=12)
        self.assertEqual(fits["a"]["n"], 4)  # 1, 2, 5, 10 inclusive
        self.assertEqual(fits["b"]["n"], 3)  # 10, 20, 100 inclusive
        with self.assertRaises(ValueError):
            analyze.band_power_law_fits(freqs, losses, bands=(("empty", 200.0, 300.0),))

    def test_thickness_transitions(self) -> None:
        freqs = [0.2, 1.0, 2.0, 10.0]
        curves = {1: [9.0, 8.0, 1.0, 1.0], 2: [8.0, 1.0, 1.0, 1.0], 3: [1.0, 2.0, 2.0, 2.0]}
        transitions = analyze.thickness_transitions(freqs, curves, [1, 2, 3])
        self.assertEqual(
            transitions,
            [
                {"since_freq_khz": 0.2, "best_oz": 3},
                {"since_freq_khz": 1.0, "best_oz": 2},
                {"since_freq_khz": 2.0, "best_oz": 1},
            ],
        )

    def test_cross_winding_ratio_analysis_and_spearman(self) -> None:
        self.assertAlmostEqual(analyze.spearman_rank_correlation([1, 2, 3, 4], [10, 20, 30, 40]), 1.0, places=12)
        self.assertAlmostEqual(analyze.spearman_rank_correlation([1, 2, 3, 4], [4, 3, 2, 1]), -1.0, places=12)
        with self.assertRaises(ValueError):
            analyze.spearman_rank_correlation([1, 1, 1], [1, 2, 3])

        freqs = [0.2, 1.0, 10.0]
        ozs = [1, 2, 3]
        fbw = {1: [1.0, 1.0, 1.0], 2: [2.0, 2.0, 2.0], 3: [3.0, 3.0, 3.0]}
        intl = {
            1: [1.1, 1.2, 1.4],  # R: 1.100, 1.200, 1.400
            2: [2.204, 2.5, 5.0],  # R: 1.102, 1.250, 2.500
            3: [3.309, 3.6, 9.0],  # R: 1.103, 1.200, 3.000
        }
        res = analyze.cross_winding_ratio_analysis(fbw, intl, freqs, ozs, [0.2, 1.0, 10.0])
        at0 = res["at_0p2khz"]
        self.assertAlmostEqual(at0["min"], 1.1, places=12)
        self.assertAlmostEqual(at0["max"], 1.103, places=12)
        self.assertAlmostEqual(at0["range"], 0.003, places=12)
        self.assertTrue(at0["numerically_nonconstant"])
        self.assertTrue(at0["strictly_increasing_with_oz"])
        self.assertFalse(at0["v016_observation_check"]["matches_v016_rounded_range"])
        self.assertEqual(at0["v016_observation_check"]["observed_rounded_4dp_range"], [1.1, 1.103])
        self.assertAlmostEqual(res["global"]["max_ratio"], 3.0, places=12)
        self.assertEqual(res["global"]["max_oz"], 3)
        self.assertEqual(res["global"]["max_freq_khz"], 10.0)
        self.assertEqual(len(res["selected_freqs"]), 3)
        self.assertEqual(res["selected_freqs"][2]["by_oz"], {"1": 1.4, "2": 2.5, "3": 3.0})
        self.assertAlmostEqual(res["ratios_by_oz"]["2"][1], 1.25, places=12)
        self.assertTrue(res["frequency_dependence"]["varies_with_frequency_for_every_oz"])
        self.assertTrue(res["frequency_dependence"]["all_oz_min_ratio_at_first_frequency"])

    def test_one_d_shape_reference_properties_and_no_mapping(self) -> None:
        ref = analyze.one_d_shape_reference()
        self.assertEqual(ref["status"], "DIMENSIONLESS_QUALITATIVE_REFERENCE_ONLY")
        self.assertFalse(ref["mapping_performed"])
        self.assertFalse(ref["absolute_validation_performed"])
        self.assertFalse(ref["maxwell_or_femm_reproduction_claimed"])
        self.assertEqual(ref["definitions"]["reference_constants"]["reference_frequency_hz"], 1.0)
        rows = ref["table"]
        self.assertEqual([r["delta_h_over_skin_depth"] for r in rows], [0.1, 0.3, 1.0, 3.0, 10.0, 30.0])
        last = rows[-1]
        self.assertAlmostEqual(last["dowell_m1_fr"], 30.0, places=10)
        self.assertAlmostEqual(last["dowell_m2_fr"], 90.0, places=10)
        self.assertAlmostEqual(last["dowell_m4_fr"], 330.0, places=10)
        self.assertAlmostEqual(last["symmetric_slab_fr"], 15.0, places=10)
        props = ref["asymptotic_properties"]
        self.assertTrue(all(props["fr_strictly_increasing_with_delta_on_reference_table"].values()))
        self.assertEqual(props["high_frequency_fr_log10_slope_in_strong_skin_limit"], 0.5)
        minima = props["raw_loss_shape_FR_over_delta_minimum"]
        self.assertEqual(set(minima), {"dowell_m1", "dowell_m2", "dowell_m4", "symmetric_slab"})
        for key, value in minima.items():
            self.assertGreater(value["delta_at_minimum"], 0.0)
            self.assertGreater(value["raw_shape_min"], 0.0)
        self.assertLess(minima["dowell_m2"]["delta_at_minimum"], minima["dowell_m1"]["delta_at_minimum"])
        self.assertLess(minima["dowell_m4"]["delta_at_minimum"], minima["dowell_m2"]["delta_at_minimum"])
        for row in rows:
            self.assertEqual(
                set(row),
                {
                    "delta_h_over_skin_depth",
                    "dowell_m1_fr",
                    "dowell_m1_raw_shape_fr_over_delta",
                    "dowell_m2_fr",
                    "dowell_m2_raw_shape_fr_over_delta",
                    "dowell_m4_fr",
                    "dowell_m4_raw_shape_fr_over_delta",
                    "symmetric_slab_fr",
                    "symmetric_slab_raw_shape_fr_over_delta",
                },
            )


class TestManifestAndIntegrity(unittest.TestCase):
    def test_real_manifest_pinned_hash_and_local_file_verification(self) -> None:
        before = _input_hashes()
        manifest, digest = analyze.load_manifest(MANIFEST_JSON)
        self.assertEqual(digest, analyze.PINNED_MANIFEST_SHA256)
        self.assertEqual(digest, sha256_file(MANIFEST_JSON))
        self.assertEqual(manifest["schema_version"], "planar3d-benchmarks-v015")
        self.assertEqual(len(manifest["datasets"]), 7)
        self.assertEqual(len(manifest["cases"]), 114)
        for key, rel, pin in (
            ("FBW", FBW_REL, analyze.PINNED_TAB_SHA256["FBW"]),
            ("INT", INT_REL, analyze.PINNED_TAB_SHA256["INT"]),
        ):
            rec = analyze.verify_local_file(manifest, EXT_DIR, rel, expected_sha256=pin, label=key)
            self.assertEqual(rec["sha256"], pin)
            self.assertEqual(rec["manifest_sha256"], pin)
            self.assertEqual(rec["bytes"], len(rec["raw"]))
            self.assertEqual(rec["sha256"], sha256_bytes(rec["raw"]))
        readme_rec = analyze.verify_local_file(
            manifest, EXT_DIR, README_REL, expected_sha256=analyze.PINNED_README_SHA256, label="README"
        )
        self.assertEqual(readme_rec["sha256"], analyze.PINNED_README_SHA256)
        evidence = analyze.extract_readme_evidence(readme_rec["raw"].decode("utf-8"))
        self.assertEqual(evidence["ansys_prefix"]["line"], 11)
        self.assertEqual(evidence["fbw_table_description"]["line"], 21)
        self.assertEqual(evidence["int_table_description"]["line"], 22)
        self.assertIn("ANSYS Maxwell / Simplorer FEA", evidence["ansys_prefix"]["text"])
        self.assertEqual(before, _input_hashes())

    def test_manifest_consistency_checks_all_48_selected_cases(self) -> None:
        manifest, _ = analyze.load_manifest(MANIFEST_JSON)
        parsed = {
            "FBW": analyze.parse_tab_bytes(FBW_TAB.read_bytes(), "FBW"),
            "INT": analyze.parse_tab_bytes(INT_TAB.read_bytes(), "INT"),
        }
        res = analyze.check_manifest_consistency(manifest, parsed)
        self.assertEqual(res["selected_cases_checked"], 48)
        self.assertEqual(res["selected_case_mismatches"], 0)
        self.assertEqual(res["case_counts_by_dataset"], {"fbw_open_ansys_fr_vs_freq_fbw": 24, "fbw_open_ansys_fr_vs_freq_int": 24})
        self.assertEqual(res["selected_frequencies_khz"], [0.2, 100.237446725454, 1000.0, 10000.0])
        self.assertEqual(res["provenance"]["source_repo"], "woutershans/FBW-open")
        self.assertEqual(res["provenance"]["license"], "MIT")
        self.assertEqual(len(res["provenance"]["commit"]), 40)
        self.assertEqual(res["provenance"]["evidence_type"], "FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION")
        self.assertTrue(res["manifest_context_and_48_selected_cases_consistent"])

    def test_manifest_consistency_rejects_tampered_case_or_context(self) -> None:
        manifest, _ = analyze.load_manifest(MANIFEST_JSON)
        parsed = {
            "FBW": analyze.parse_tab_bytes(FBW_TAB.read_bytes(), "FBW"),
            "INT": analyze.parse_tab_bytes(INT_TAB.read_bytes(), "INT"),
        }
        bad_case = copy.deepcopy(manifest)
        target = next(c for c in bad_case["cases"] if c["dataset_id"] == "fbw_open_ansys_fr_vs_freq_fbw")
        target["solid_loss_w"] = float(target["solid_loss_w"]) * 1.0001
        with self.assertRaises(analyze.FbwTrendDataError) as ctx:
            analyze.check_manifest_consistency(bad_case, parsed)
        self.assertIn("solid_loss_w disagrees", str(ctx.exception))

        bad_status = copy.deepcopy(manifest)
        target2 = next(c for c in bad_status["cases"] if c["dataset_id"] == "fbw_open_ansys_fr_vs_freq_int")
        target2["verification_status"] = "VERIFIED"
        with self.assertRaises(analyze.FbwTrendDataError) as ctx2:
            analyze.check_manifest_consistency(bad_status, parsed)
        self.assertIn("verification_status", str(ctx2.exception))

        bad_ctx = copy.deepcopy(manifest)
        ds = next(d for d in bad_ctx["datasets"] if d["dataset_id"] == "fbw_open_ansys_fr_vs_freq_fbw")
        ds["context"]["first_row_loss_w_by_oz"]["1"] += 0.01
        with self.assertRaises(analyze.FbwTrendDataError) as ctx3:
            analyze.check_manifest_consistency(bad_ctx, parsed)
        self.assertIn("first_row_loss_w_by_oz[1]", str(ctx3.exception))

        missing_case = copy.deepcopy(manifest)
        missing_case["cases"] = [c for c in missing_case["cases"] if c["dataset_id"] != "fbw_open_ansys_fr_vs_freq_int" or c["copper_thickness_oz"] != 6.0]
        with self.assertRaises(analyze.FbwTrendDataError) as ctx4:
            analyze.check_manifest_consistency(missing_case, parsed)
        self.assertIn("selected cases", str(ctx4.exception).lower())

    def test_load_manifest_error_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            missing = tmp_path / "missing.json"
            with self.assertRaises(FileNotFoundError):
                analyze.load_manifest(missing, expected_sha256=None)

            with self.assertRaises(analyze.FbwTrendDataError) as ctx:
                analyze.load_manifest(MANIFEST_JSON, expected_sha256="0" * 64)
            self.assertIn("SHA-256 mismatch", str(ctx.exception))

            bad_json = tmp_path / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            with self.assertRaises(analyze.FbwTrendDataError):
                analyze.load_manifest(bad_json, expected_sha256=None)

            wrong_schema = tmp_path / "schema.json"
            payload = json.dumps({"schema_version": "wrong", "datasets": [], "cases": [], "local_files": []}).encode()
            wrong_schema.write_bytes(payload)
            with self.assertRaises(analyze.FbwTrendDataError) as ctx2:
                analyze.load_manifest(wrong_schema, expected_sha256=sha256_bytes(payload))
            self.assertIn("schema_version", str(ctx2.exception))

            no_lists = tmp_path / "nolists.json"
            payload2 = json.dumps({"schema_version": "planar3d-benchmarks-v015", "datasets": [], "cases": []}).encode()
            no_lists.write_bytes(payload2)
            with self.assertRaises(analyze.FbwTrendDataError) as ctx3:
                analyze.load_manifest(no_lists, expected_sha256=sha256_bytes(payload2))
            self.assertIn("local_files", str(ctx3.exception))

    def test_verify_local_file_rejects_unsafe_unlisted_and_hash_mismatch(self) -> None:
        manifest, _ = analyze.load_manifest(MANIFEST_JSON)
        with self.assertRaises(analyze.FbwTrendDataError) as ctx:
            analyze.verify_local_file(manifest, EXT_DIR, "../manifest.json", expected_sha256=None, label="unsafe")
        self.assertIn("unsafe", str(ctx.exception).lower())
        with self.assertRaises(analyze.FbwTrendDataError) as ctx2:
            analyze.verify_local_file(manifest, EXT_DIR, "planar3d/sources/FBW-open/not_listed.tab", expected_sha256=None, label="unlisted")
        self.assertIn("not listed", str(ctx2.exception))
        with self.assertRaises(analyze.FbwTrendDataError) as ctx3:
            analyze.verify_local_file(manifest, EXT_DIR, FBW_REL, expected_sha256="0" * 64, label="badpin")
        self.assertIn("pinned", str(ctx3.exception))
        tampered = copy.deepcopy(manifest)
        entry = next(e for e in tampered["local_files"] if e["path"] == FBW_REL)
        entry["bytes"] = int(entry["bytes"]) + 1
        with self.assertRaises(analyze.FbwTrendDataError) as ctx4:
            analyze.verify_local_file(tampered, EXT_DIR, FBW_REL, expected_sha256=None, label="badbytes")
        self.assertIn("byte size mismatch", str(ctx4.exception))
        entry["bytes"] = int(entry["bytes"]) - 1
        entry["sha256"] = "0" * 64
        with self.assertRaises(analyze.FbwTrendDataError) as ctx5:
            analyze.verify_local_file(tampered, EXT_DIR, FBW_REL, expected_sha256=None, label="badsha")
        self.assertIn("SHA-256 mismatch", str(ctx5.exception))

    def test_readme_evidence_rejects_missing_origin_statements(self) -> None:
        with self.assertRaises(analyze.FbwTrendDataError):
            analyze.extract_readme_evidence("")
        with self.assertRaises(analyze.FbwTrendDataError):
            analyze.extract_readme_evidence("`ansys_` | ANSYS Maxwell / Simplorer FEA simulations\n")
        text = README.read_text(encoding="utf-8")
        self.assertEqual(len(analyze.extract_readme_evidence(text)), 3)


class TestDeliveredArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_json = ARTIFACT_JSON.read_text(encoding="utf-8")
        cls.raw_md = ARTIFACT_MD.read_text(encoding="utf-8")
        cls.report = json.loads(cls.raw_json)
        cls.indep_fbw = independent_parse_tab(FBW_TAB)
        cls.indep_int = independent_parse_tab(INT_TAB)

    def test_artifact_size_and_deterministic_regeneration(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, 200 * 1024)
        self.assertGreater(ARTIFACT_JSON.stat().st_size, 1000)
        before = _input_hashes()
        report, markdown = analyze.build_report(MANIFEST_JSON)
        after = _input_hashes()
        self.assertEqual(before, after)
        _assert_json_close(self, report, self.report)
        self.assertEqual(markdown, self.raw_md)
        self.assertEqual(list(self.report), list(report))

    def test_statuses_scope_and_prohibitions(self) -> None:
        r = self.report
        self.assertEqual(r["schema_version"], "fbw-external-trends-v017")
        self.assertEqual(r["analysis_id"], "fbw_external_trends_v017")
        self.assertEqual(r["status"], VSTATUS)
        self.assertEqual(r["verification_status"], VSTATUS)
        self.assertEqual(r["analysis_status"], "EXTERNAL_TREND_ANALYSIS_ONLY_NOT_VALIDATION")
        self.assertEqual(r["hardware_status"], "NOT_RELEASED")
        self.assertFalse(r["pm_dos_validation"])
        self.assertEqual(r["source"]["verification_status"], VSTATUS)
        self.assertEqual(r["source"]["files"]["FBW_tab"]["verification_status"], VSTATUS)
        self.assertEqual(r["source"]["files"]["INT_tab"]["verification_status"], VSTATUS)
        self.assertEqual(r["source"]["files"]["data_readme"]["verification_status"], VSTATUS)
        self.assertTrue(r["source"]["manifest"]["sha256_ok"])
        self.assertEqual(r["integrity"]["status"], "PASS_WITH_NOTES")
        self.assertTrue(all(c["passed"] is True for c in r["integrity"]["checks"]))
        self.assertTrue(r["integrity"]["input_files_unchanged_after_analysis"])
        self.assertIn("DO_NOT_TREAT_AS_PM_DOS_VALIDATION_OR_ACCEPTANCE_EVIDENCE", r["prohibited_inferences"])
        self.assertIn("DO_NOT_REPRODUCE_OR_CALIBRATE_MAXWELL_L3_OR_FEMM_2D_FROM_THESE_TRENDS", r["prohibited_inferences"])
        self.assertNotRegex(self.raw_json, r"[A-Za-z]:[\\/]")
        self.assertNotRegex(self.raw_md, r"[A-Za-z]:[\\/]")
        self.assertNotRegex(self.raw_json, r"\bVERIFIED\b")

    def test_independent_reparse_counts_values_and_hashes(self) -> None:
        self.assertEqual(len(self.indep_fbw), 6)
        self.assertEqual(len(self.indep_int), 6)
        for curves in (self.indep_fbw, self.indep_int):
            self.assertEqual(set(curves), {1, 2, 3, 4, 5, 6})
            for oz in range(1, 7):
                self.assertEqual(len(curves[oz]), 143)
                freqs = [f for f, _ in curves[oz]]
                self.assertTrue(all(b > a for a, b in zip(freqs, freqs[1:])))
                self.assertAlmostEqual(freqs[0], 0.2, places=15)
                self.assertAlmostEqual(freqs[-1], 10000.0, places=12)
            grids = [[f for f, _ in curves[oz]] for oz in range(1, 7)]
            self.assertTrue(all(g == grids[0] for g in grids))
        self.assertEqual([f for f, _ in self.indep_fbw[1]], [f for f, _ in self.indep_int[1]])
        for key, path, pins in (
            ("FBW", FBW_TAB, analyze.PINNED_TAB_SHA256["FBW"]),
            ("INT", INT_TAB, analyze.PINNED_TAB_SHA256["INT"]),
        ):
            rec = self.report["source"]["files"][f"{key}_tab"]
            self.assertEqual(rec["sha256"], sha256_file(path))
            self.assertEqual(rec["sha256"], pins)
            self.assertEqual(rec["bytes"], path.stat().st_size)
            self.assertEqual(self.report["data_summary"]["tables"][key]["numeric_rows"], 858)
            self.assertEqual(self.report["data_summary"]["tables"][key]["points_per_oz"], 143)
            self.assertEqual(self.report["data_summary"]["tables"][key]["oz_values"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(self.report["source"]["manifest"]["sha256"], sha256_file(MANIFEST_JSON))
        self.assertEqual(self.report["source"]["files"]["data_readme"]["sha256"], sha256_file(README))
        self.assertEqual(self.report["data_summary"]["manifest_consistency"]["selected_cases_checked"], 48)

    def test_independent_trends_and_ratio_values(self) -> None:
        r = self.report
        # Independent 0.2 kHz / 10 MHz endpoint values and INT/FBW ratio.
        ratios0: dict[str, float] = {}
        for oz in range(1, 7):
            p_f = self.indep_fbw[oz][0][1]
            p_i = self.indep_int[oz][0][1]
            self.assertTrue(r["data_summary"]["tables"]["FBW"]["solid_loss_w_min"] <= p_f <= r["data_summary"]["tables"]["FBW"]["solid_loss_w_max"])
            ratios0[str(oz)] = p_i / p_f
            self.assertAlmostEqual(r["cross_winding_ratio_int_over_fbw"]["at_0p2khz"]["by_oz"][str(oz)], ratios0[str(oz)], places=14)
            self.assertAlmostEqual(r["cross_winding_ratio_int_over_fbw"]["ratios_by_oz"][str(oz)][-1], self.indep_int[oz][-1][1] / self.indep_fbw[oz][-1][1], places=14)
            self.assertAlmostEqual(r["copper_thickness_trends"]["ten_mhz_endpoint"]["FBW"]["by_oz"][str(oz)], self.indep_fbw[oz][-1][1], places=14)
            self.assertAlmostEqual(r["copper_thickness_trends"]["ten_mhz_endpoint"]["INT"]["by_oz"][str(oz)], self.indep_int[oz][-1][1], places=14)
        at0 = r["cross_winding_ratio_int_over_fbw"]["at_0p2khz"]
        self.assertAlmostEqual(at0["min"], min(ratios0.values()), places=14)
        self.assertAlmostEqual(at0["max"], max(ratios0.values()), places=14)
        self.assertEqual(at0["min"], ratios0["1"])
        self.assertEqual(at0["max"], ratios0["6"])
        self.assertGreater(at0["range"], 0.0)
        self.assertAlmostEqual(at0["range"], ratios0["6"] - ratios0["1"], places=14)
        self.assertAlmostEqual(at0["range_pct_of_mean"], 0.0578, places=3)
        self.assertTrue(at0["strictly_increasing_with_oz"])
        self.assertTrue(at0["numerically_nonconstant"])
        self.assertEqual(at0["v016_observation_check"]["observed_rounded_4dp_range"], [1.0915, 1.0922])
        self.assertTrue(at0["v016_observation_check"]["matches_v016_rounded_range"])
        self.assertAlmostEqual(at0["min"], 1.0915433856947956, places=14)
        self.assertAlmostEqual(at0["max"], 1.0921744675977407, places=14)

        # Frequency shape: one shallow local minimum per curve, not full-band monotone.
        ft = r["frequency_trends"]
        self.assertTrue(ft["all_12_curves_have_one_local_minimum_then_strict_rise"])
        for key in ("FBW", "INT"):
            self.assertTrue(ft["by_table"][key]["all_curves_have_single_local_minimum"])
            self.assertTrue(ft["by_table"][key]["all_curves_strictly_increasing_after_minimum"])
            self.assertFalse(all(c["strictly_increasing"] for c in ft["by_table"][key]["by_oz"].values()))
            for oz in range(1, 7):
                c = ft["by_table"][key]["by_oz"][str(oz)]
                self.assertEqual(len(c["turning_points"]), 1)
                self.assertEqual(c["turning_points"][0]["kind"], "local_min")
                self.assertLess(c["dip_below_first_pct"], 0.08)
                self.assertGreater(c["dip_below_first_pct"], 0.05)
        self.assertEqual(ft["grid"]["n_points"], 143)
        self.assertEqual(ft["grid"]["n_regular_intervals"], 139)
        self.assertEqual(len(ft["grid"]["irregular_intervals"]), 3)
        self.assertAlmostEqual(ft["grid"]["min_log10_step"]["from_khz"], 1000.0, places=12)
        self.assertTrue(ft["grid"]["min_log10_step"]["near_duplicate"])

        # Copper-thickness trends.
        ct = r["copper_thickness_trends"]
        for key in ("FBW", "INT"):
            best = [e["best_oz"] for e in ct["best_oz_transitions"][key]]
            self.assertEqual(best[0], 6)
            self.assertEqual(best[-1], 2 if key == "FBW" else 1)
            self.assertTrue(all(best[i] > best[i + 1] for i in range(len(best) - 1)))
            self.assertTrue(ct["normalized_rise_vs_first_frequency"][key]["10000.0"]["strictly_increasing_with_oz"])
        self.assertAlmostEqual(ct["p_times_oz_at_first_frequency"]["FBW"]["drift_first_to_last_pct"], 0.6572, places=3)
        self.assertAlmostEqual(ct["p_times_oz_at_first_frequency"]["INT"]["drift_first_to_last_pct"], 0.7154, places=3)
        fit0_fbw = next(f for f in ct["selected_frequency_thickness_fits"] if f["table"] == "FBW" and f["freq_khz"] == 0.2)
        fit0_int = next(f for f in ct["selected_frequency_thickness_fits"] if f["table"] == "INT" and f["freq_khz"] == 0.2)
        self.assertAlmostEqual(fit0_fbw["exponent"], -0.9963961091772119, places=10)
        self.assertAlmostEqual(fit0_int["exponent"], -0.9960779488782524, places=10)

        # High-frequency band slopes relevant to the 1-D sqrt(f) comparison.
        for oz in range(1, 7):
            slope = r["band_power_law_fits"]["by_table"]["FBW"][str(oz)]["high_2_10mhz"]["slope"]
            if oz == 1:
                self.assertLess(slope, 0.1)
            if oz >= 5:
                self.assertGreater(slope, 0.45)
                self.assertLess(slope, 0.6)
            int_slope = r["band_power_law_fits"]["by_table"]["INT"][str(oz)]["high_2_10mhz"]["slope"]
            if oz >= 3:
                self.assertGreater(int_slope, 0.48)
                self.assertLess(int_slope, 0.56)

        # Ratio variation with frequency / copper weight.
        self.assertAlmostEqual(r["cross_winding_ratio_int_over_fbw"]["global"]["min_ratio"], 1.0915433856947956, places=14)
        self.assertEqual(r["cross_winding_ratio_int_over_fbw"]["global"]["min_oz"], 1)
        self.assertAlmostEqual(r["cross_winding_ratio_int_over_fbw"]["global"]["max_ratio"], 2.147248975430992, places=12)
        self.assertEqual(r["cross_winding_ratio_int_over_fbw"]["global"]["max_oz"], 6)
        self.assertTrue(r["cross_winding_ratio_int_over_fbw"]["frequency_dependence"]["varies_with_frequency_for_every_oz"])
        sel = {item["freq_khz"]: item for item in r["cross_winding_ratio_int_over_fbw"]["selected_freqs"]}
        self.assertAlmostEqual(sel[1000.0]["max_over_min_m1_pct"], 93.28084669462477, places=9)
        self.assertAlmostEqual(sel[10000.0]["max_over_min_m1_pct"], 53.22614255377924, places=9)
        self.assertFalse(sel[10000.0]["strictly_increasing_with_oz"])
        self.assertTrue(sel[0.2]["strictly_increasing_with_oz"])

    def test_one_d_comparison_and_epistemic_sections(self) -> None:
        r = self.report
        od = r["one_d_dowell_symmetric_comparison"]
        self.assertEqual(od["status"], "DIMENSIONLESS_QUALITATIVE_TREND_COMPARISON_ONLY_NOT_VALIDATION")
        self.assertFalse(od["absolute_validation_allowed"])
        self.assertFalse(od["mapping_of_oz_to_thickness_or_khz_to_delta_performed"])
        self.assertFalse(od["feemm_or_maxwell_l3_reproduction_claimed"])
        self.assertFalse(od["all_comparisons_quantitative_validation"])
        self.assertEqual(len(od["comparisons"]), 8)
        self.assertTrue(all(c["can_quantitatively_validate"] is False for c in od["comparisons"]))
        self.assertTrue(all("NOT" in c["assessment"] or "CONSISTENT" in c["assessment"] or "DEVIATION" in c["assessment"] for c in od["comparisons"]))
        by_id = {c["id"]: c for c in od["comparisons"]}
        self.assertEqual(by_id["C1"]["assessment"], "DIRECTIONALLY_CONSISTENT")
        self.assertEqual(by_id["C2"]["assessment"], "DIRECTIONALLY_CONSISTENT")
        self.assertEqual(by_id["C3"]["assessment"], "DIRECTIONALLY_CONSISTENT_ORDINAL_ONLY")
        self.assertEqual(by_id["C5"]["assessment"], "MIXED_INT_PARTIAL_CONSISTENT_FBW_OZ1_NOT_EXPLAINED")
        self.assertEqual(by_id["C8"]["assessment"], "NOT_TESTABLE_UNDECIDABLE")
        self.assertNotIn("{'1':", by_id["C5"]["data_evidence"])
        ep = r["epistemic_classification"]
        self.assertGreaterEqual(len(ep["direct_observations"]), 8)
        self.assertGreaterEqual(len(ep["interpretation_assumptions"]), 4)
        self.assertGreaterEqual(len(ep["undecidable_or_not_testable"]), 6)
        self.assertEqual(ep["counts"]["direct_observations"], len(ep["direct_observations"]))
        self.assertTrue(any("Maxwell 2-D or 3-D" in u["question"] for u in ep["undecidable_or_not_testable"]))
        self.assertTrue(all(a["supported_by_pinned_source"] is False for a in ep["interpretation_assumptions"] if a["id"] != "ASM-04"))

    def test_missing_geometry_is_explicit_and_not_fabricated(self) -> None:
        r = self.report
        gaps = r["upstream_metadata_gaps"]
        self.assertEqual(gaps["status"], "NOT_DOCUMENTED_IN_PINNED_DATA_README")
        self.assertEqual(gaps["inferred_values"], {})
        self.assertGreaterEqual(len(gaps["missing_fields"]), 8)
        joined = " ".join(gaps["missing_fields"])
        for term in ("solver_dimensionality", "conductor_width", "excitation", "number_of_layers", "mesh"):
            self.assertIn(term, joined)
        all_keys = collect_keys(r)
        forbidden_fake_keys = {
            "num_layers",
            "n_layers",
            "layer_count",
            "turns",
            "conductor_width_mm",
            "conductor_thickness_mm",
            "excitation_current_a",
            "solver_dimension",
            "stackup_mm",
            "temperature_c",
        }
        self.assertEqual(all_keys & forbidden_fake_keys, set())
        self.assertNotRegex(self.raw_json, r'"(?:num_layers|n_layers|layer_count|turns)"\s*:')
        self.assertNotRegex(self.raw_json, r'"(?:conductor_width_mm|conductor_thickness_mm|excitation_current_a|solver_dimension)"\s*:')
        # Delta is dimensionless only: no physical thickness or mapping table exists.
        ref = r["one_d_dowell_symmetric_comparison"]["theoretical_reference"]
        self.assertFalse(ref["mapping_performed"])
        self.assertNotIn("thickness_mm_by_oz", self.raw_json)
        self.assertNotIn("delta_by_frequency", self.raw_json)

    def test_anomalies_and_limitations_visible(self) -> None:
        ids = [a["id"] for a in self.report["integrity"]["anomalies"]]
        self.assertEqual(ids, ["AN-01", "AN-02", "AN-03", "AN-04", "AN-05"])
        kinds = {a["kind"] for a in self.report["integrity"]["anomalies"]}
        self.assertIn("FREQUENCY_GRID_IRREGULARITY", kinds)
        self.assertIn("SHALLOW_LOW_FREQUENCY_LOSS_DIP", kinds)
        self.assertIn("FBW_1OZ_HIGH_FREQUENCY_OUTLIER", kinds)
        self.assertIn("NONCONSTANT_BUT_TINY_RATIO_AT_0P2KHZ", kinds)
        self.assertTrue(any("not measurement data (L4)" in lim for lim in self.report["limitations"]))
        self.assertTrue(any("No error bars" in lim for lim in self.report["limitations"]))
        self.assertIn("fbw_external_trends_v017", self.raw_md)
        self.assertIn("UNVERIFIED_EXTERNAL_REFERENCE", self.raw_md)
        self.assertIn("不是** PM-DOS 求解/验证", self.raw_md)


class TestWritesErrorsAndCLI(unittest.TestCase):
    def test_run_analysis_writes_compact_outputs_and_preserves_inputs(self) -> None:
        before = _input_hashes()
        delivered = json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "trends.json"
            out_md = Path(tmp) / "trends.md"
            report = analyze.run_analysis(MANIFEST_JSON, out_json, out_md)
            self.assertTrue(out_json.is_file())
            self.assertTrue(out_md.is_file())
            self.assertLess(out_json.stat().st_size, 200 * 1024)
            _assert_json_close(self, json.loads(out_json.read_text(encoding="utf-8")), delivered)
            self.assertEqual(out_md.read_text(encoding="utf-8"), ARTIFACT_MD.read_text(encoding="utf-8"))
            _assert_json_close(self, report, delivered)
        self.assertEqual(before, _input_hashes())

    def test_run_analysis_size_cap_and_protected_paths_do_not_write(self) -> None:
        before = _input_hashes()
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "tiny.json"
            out_md = Path(tmp) / "tiny.md"
            with self.assertRaises(analyze.FbwTrendDataError) as ctx:
                analyze.run_analysis(MANIFEST_JSON, out_json, out_md, max_json_bytes=1000)
            self.assertIn("byte cap", str(ctx.exception))
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())

            temp_manifest, base = _temp_external_copy(tmp)
            manifest_before = sha256_file(temp_manifest)
            with self.assertRaises(analyze.FbwTrendDataError) as ctx2:
                analyze.run_analysis(temp_manifest, temp_manifest, base / "x.md")
            self.assertIn("refusing to overwrite", str(ctx2.exception))
            self.assertEqual(sha256_file(temp_manifest), manifest_before)
            out_json2 = base / "same.out"
            with self.assertRaises(analyze.FbwTrendDataError) as ctx3:
                analyze.run_analysis(temp_manifest, out_json2, out_json2)
            self.assertIn("must be different", str(ctx3.exception))
            self.assertFalse(out_json2.exists())
        self.assertEqual(before, _input_hashes())

    def test_cli_success_and_failure_behaviour(self) -> None:
        before = _input_hashes()
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "cli.json"
            out_md = Path(tmp) / "cli.md"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = analyze.main(["--manifest", str(MANIFEST_JSON), "--out", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 0)
            self.assertIn("FBW rows=858 INT rows=858", stdout.getvalue())
            self.assertIn("nonconstant=True", stdout.getvalue())
            self.assertTrue(out_json.is_file() and out_md.is_file())

            bad_json = Path(tmp) / "bad.json"
            bad_md = Path(tmp) / "bad.md"
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                rc2 = analyze.main(
                    [
                        "--manifest",
                        str(MANIFEST_JSON),
                        "--out",
                        str(bad_json),
                        "--md",
                        str(bad_md),
                        "--expected-sha256",
                        "0" * 64,
                    ]
                )
            self.assertEqual(rc2, 2)
            self.assertIn("SHA-256 mismatch", stderr.getvalue())
            self.assertFalse(bad_json.exists())
            self.assertFalse(bad_md.exists())
        self.assertEqual(before, _input_hashes())

    def test_build_report_detects_missing_and_corrupt_local_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp_manifest, base = _temp_external_copy(tmp)
            (base / FBW_REL).unlink()
            with self.assertRaises(FileNotFoundError):
                analyze.build_report(temp_manifest, expected_manifest_sha256=analyze.PINNED_MANIFEST_SHA256)
        with tempfile.TemporaryDirectory() as tmp:
            temp_manifest, base = _temp_external_copy(tmp)
            tab = base / FBW_REL
            raw = tab.read_bytes()
            self.assertEqual(raw[-2:-1], b"1")
            tab.write_bytes(raw[:-2] + b"2" + raw[-1:])  # same byte size, changed last value -> SHA mismatch
            with self.assertRaises(analyze.FbwTrendDataError) as ctx:
                analyze.build_report(temp_manifest, expected_manifest_sha256=analyze.PINNED_MANIFEST_SHA256)
            self.assertIn("SHA-256 mismatch", str(ctx.exception))
        with tempfile.TemporaryDirectory() as tmp:
            temp_manifest, base = _temp_external_copy(tmp)
            # README exists but loses required origin statements; manifest hash still pinned,
            # so the failure must come from content extraction by making the SHA consistent.
            readme = base / README_REL
            readme.write_text("not the pinned readme\n", encoding="utf-8")
            man = json.loads(temp_manifest.read_text(encoding="utf-8"))
            entry = next(e for e in man["local_files"] if e["path"] == README_REL)
            raw = readme.read_bytes()
            entry["bytes"] = len(raw)
            entry["sha256"] = sha256_bytes(raw)
            temp_manifest.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
            with self.assertRaises(analyze.FbwTrendDataError) as ctx:
                analyze.build_report(temp_manifest, expected_manifest_sha256=None, expected_readme_sha256=None)
            self.assertIn("data_README.md lacks expected", str(ctx.exception))

    def test_build_report_detects_missing_row_with_consistent_manifest_hash(self) -> None:
        before = _input_hashes()
        with tempfile.TemporaryDirectory() as tmp:
            temp_manifest, base = _temp_external_copy(tmp)
            tab_path = base / FBW_REL
            lines = tab_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 859)
            tab_path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
            raw = tab_path.read_bytes()
            man = json.loads(temp_manifest.read_text(encoding="utf-8"))
            entry = next(e for e in man["local_files"] if e["path"] == FBW_REL)
            entry["bytes"] = len(raw)
            entry["sha256"] = sha256_bytes(raw)
            temp_manifest.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
            new_manifest_sha = sha256_file(temp_manifest)
            with self.assertRaises(analyze.FbwTrendDataError) as ctx:
                analyze.build_report(
                    temp_manifest,
                    expected_manifest_sha256=new_manifest_sha,
                    expected_tab_sha256={"FBW": None, "INT": analyze.PINNED_TAB_SHA256["INT"]},
                    expected_readme_sha256=analyze.PINNED_README_SHA256,
                )
            self.assertIn("expected 858 numeric rows, got 857", str(ctx.exception))
        self.assertEqual(before, _input_hashes())

    def test_build_report_detects_tampered_selected_case_with_consistent_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp_manifest, base = _temp_external_copy(tmp)
            man = json.loads(temp_manifest.read_text(encoding="utf-8"))
            case = next(c for c in man["cases"] if c["dataset_id"] == "fbw_open_ansys_fr_vs_freq_fbw")
            case["solid_loss_w"] = float(case["solid_loss_w"]) + 0.5
            temp_manifest.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
            with self.assertRaises(analyze.FbwTrendDataError) as ctx:
                analyze.build_report(
                    temp_manifest,
                    expected_manifest_sha256=sha256_file(temp_manifest),
                    expected_tab_sha256=analyze.PINNED_TAB_SHA256,
                    expected_readme_sha256=analyze.PINNED_README_SHA256,
                )
            self.assertIn("solid_loss_w disagrees", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
