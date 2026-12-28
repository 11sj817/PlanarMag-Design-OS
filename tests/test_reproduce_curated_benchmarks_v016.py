"""Read-only / pure-function tests for the V0.1.6 curated benchmark L0 reproduction.

The tests read the curated JSONL datasets, the material dataset, and the stored
``curated_benchmark_reproduction_v016.json/.md`` artifacts.  They never modify
datasets or artifacts: the CLI check writes only to a temporary directory and
verifies that the committed inputs/outputs are byte-for-byte untouched.

Passing these tests proves only the tested software/record behavior:
* the committed L0 numbers equal an independent recomputation from the JSONL
  record inputs (Fineline 193 K/W and TI AN-2020 261 K/W);
* the Dixon entry is unit/derived-volume sanity only and does NOT claim a Pv
  reproduction;
* all 20 curated cases are present with provenance matching the JSONL records
  and statuses/classifications from the allowed vocabularies;
* missing inputs produce ``NOT_REPRODUCIBLE_MISSING_INPUTS`` with ``outputs=None``
  and never fabricated numbers;
* the CLI is deterministic and writes only to ``--out-dir``.

Nothing here proves a hardware design, a board-level thermal model, a solver
result or a design rule.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "reproduce_curated_benchmarks_v016.py"
ARTIFACT_JSON_PATH = ROOT / "artifacts" / "validation" / "curated_benchmark_reproduction_v016.json"
ARTIFACT_MD_PATH = ROOT / "artifacts" / "validation" / "curated_benchmark_reproduction_v016.md"
V014_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v014.jsonl"
V015_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v015.jsonl"
CORE_LOSS_PATH = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"
MAX_JSON_BYTES = 150 * 1024

_spec = importlib.util.spec_from_file_location("reproduce_curated_benchmarks_v016_under_test", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
repro = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = repro
_spec.loader.exec_module(repro)

FINELINE = "fineline2021_single_via_thermal_resistance_193k_per_w"
DIXON = "dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt"
TI = "ti2013_an2020_single_via_thermal_resistance_261k_per_w"


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant: {token}")


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line, parse_constant=_reject_constant))
    return rows


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_text_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix.lower() in {".json", ".jsonl", ".md", ".txt", ".csv"}:
        data = data.replace(b"\r\n", b"\n")
    return data


def _canonical_sha256(path: Path) -> str:
    return hashlib.sha256(_canonical_text_bytes(path)).hexdigest()


def _rel_close(a: float, b: float, rel_tol: float = 1e-12) -> bool:
    return math.isfinite(a) and math.isfinite(b) and abs(a - b) <= rel_tol * max(abs(a), abs(b), 1e-300)


class TestCuratedBenchmarkReproductionArtifact(unittest.TestCase):
    artifact: dict[str, Any]
    v014: list[dict[str, Any]]
    v015: list[dict[str, Any]]
    cases_by_id: dict[str, dict[str, Any]]
    rows_by_id: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        for path in (V014_PATH, V015_PATH, CORE_LOSS_PATH, ARTIFACT_JSON_PATH, ARTIFACT_MD_PATH):
            if not path.is_file():
                raise AssertionError(f"required file missing: {path}")
        cls.v014 = _load_jsonl(V014_PATH)
        cls.v015 = _load_jsonl(V015_PATH)
        cls.artifact = json.loads(ARTIFACT_JSON_PATH.read_text(encoding="utf-8"), parse_constant=_reject_constant)
        cls.cases_by_id = {case["case_id"]: case for case in cls.artifact["cases"]}
        cls.rows_by_id = {row["case_id"]: row for row in cls.v014 + cls.v015}

    # ------------------------------------------------------------------
    # Artifact metadata, compactness and hygiene
    # ------------------------------------------------------------------

    def test_artifact_metadata_size_and_hygiene(self) -> None:
        art = self.artifact
        self.assertEqual(art["schema"], "pmdos_curated_benchmark_reproduction_v016")
        self.assertEqual(art["schema_version"], "0.1.6")
        self.assertEqual(art["version"], "0.1.6")
        self.assertEqual(art["record_id"], "CURATED-BENCHMARK-L0-REPRO-V016")
        self.assertEqual(art["hardware_status"], "NOT_RELEASED")
        self.assertEqual(art["hardware_release_status"], "NOT_RELEASED")
        datetime.fromisoformat(art["generated_at"].replace("Z", "+00:00"))

        json_bytes = ARTIFACT_JSON_PATH.stat().st_size
        self.assertLess(json_bytes, MAX_JSON_BYTES, f"JSON artifact too large: {json_bytes} bytes")
        md_text = ARTIFACT_MD_PATH.read_text(encoding="utf-8")
        self.assertGreater(len(md_text), 5000)
        self.assertIn("NOT_RELEASED", md_text)

        raw_json = ARTIFACT_JSON_PATH.read_text(encoding="utf-8")
        for label, text in (("json", raw_json), ("md", md_text)):
            self.assertNotIn("C:\\Users", text, f"absolute Windows host path leaked into {label}")
            self.assertNotIn("file://", text, f"file:// URI leaked into {label}")
            self.assertIsNone(
                re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", text),
                f"drive-letter path leaked into {label}",
            )

        self.assertEqual(art["inputs"]["pdf_full_text_in_repo"], False)
        self.assertEqual(art["inputs"]["network_used"], False)
        self.assertEqual(art["inputs"]["solvers_used"], False)
        self.assertEqual(art["summary"]["solver_runs_performed"], [])

    def test_inputs_match_datasets_on_disk(self) -> None:
        datasets = {item["version"]: item for item in self.artifact["inputs"]["datasets"]}
        self.assertEqual(set(datasets), {"v014", "v015"})
        for version, path, rows in (("v014", V014_PATH, self.v014), ("v015", V015_PATH, self.v015)):
            item = datasets[version]
            self.assertEqual(item["path"], path.relative_to(ROOT).as_posix())
            self.assertEqual(item["bytes"], len(_canonical_text_bytes(path)))
            self.assertEqual(item["sha256"], _canonical_sha256(path))
            self.assertEqual(item["records"], len(rows))
            self.assertEqual(len(rows), 10)

        cases = self.artifact["cases"]
        self.assertEqual(len(cases), 20)
        self.assertEqual(len(self.cases_by_id), 20, "case_id values must be unique")
        self.assertEqual(set(self.cases_by_id), set(self.rows_by_id))

        expected_order = [(row["case_id"], "v014", i) for i, row in enumerate(self.v014, start=1)] + [
            (row["case_id"], "v015", i) for i, row in enumerate(self.v015, start=1)
        ]
        observed_order = [(case["case_id"], case["dataset_version"], case["dataset_line"]) for case in cases]
        self.assertEqual(observed_order, expected_order)
        for case in cases:
            self.assertEqual(case["case_ref"], f"{case['dataset_version']}#{case['dataset_line']}")

    # ------------------------------------------------------------------
    # Provenance / reported values against JSONL records
    # ------------------------------------------------------------------

    def test_provenance_and_reported_values_match_every_dataset_record(self) -> None:
        datasets = {item["version"]: item for item in self.artifact["inputs"]["datasets"]}
        for case in self.artifact["cases"]:
            with self.subTest(case_id=case["case_id"]):
                row = self.rows_by_id[case["case_id"]]
                prov = case["provenance"]
                self.assertEqual(prov["case_id"], row["case_id"])
                self.assertEqual(prov["dataset_version"], case["dataset_version"])
                self.assertEqual(prov["dataset_line"], case["dataset_line"])
                self.assertEqual(prov["dataset_sha256"], datasets[case["dataset_version"]]["sha256"])
                self.assertEqual(
                    prov["dataset_path"], datasets[case["dataset_version"]]["path"]
                )
                self.assertEqual(prov["source_title"], row["title"])
                self.assertEqual(prov["year"], row["year"])
                self.assertEqual(prov["source_kind"], row["source_kind"])
                self.assertEqual(prov["topic"], row["topic"])
                self.assertEqual(prov["quantity"], row["quantity"])
                self.assertEqual(prov["doi"], row["doi"])
                self.assertEqual(prov["source_url"], row["source_url"])
                self.assertEqual(prov["zotero_key"], row["zotero_key"])
                self.assertEqual(prov["attachment_key"], row["attachment_key"])
                self.assertEqual(prov["pdf_filename"], row["pdf_filename"])
                self.assertEqual(prov["pdf_sha256"], row["pdf_sha256"])
                self.assertEqual(prov["page"], row["page"])
                self.assertEqual(prov["quote"], row["quote"])
                self.assertEqual(prov["notes"], row["notes"])
                self.assertEqual(prov["scope_limits"], row["scope_limits"])
                self.assertEqual(prov["license_note"], row["license_note"])
                self.assertEqual(prov["retrieved_at"], row["retrieved_at"])
                self.assertEqual(prov["verification_status"], row["verification_status"])
                self.assertEqual(prov["dataset_status"], row["status"])
                self.assertIn(f"p.{row['page']}", prov["location"])
                self.assertTrue(prov["quote"].strip())
                self.assertTrue(prov["notes"].strip())
                self.assertTrue(bool(row["doi"]) or prov["source_url"].startswith("<ZOTERO_DATA>/storage/"))

                reported = case["reported"]
                self.assertEqual(reported["quantity"], row["quantity"])
                self.assertEqual(reported["value"], row["value"])
                self.assertEqual(reported["unit"], row["unit"])
                self.assertEqual(reported["value_si"], row["value_si"])
                self.assertEqual(reported["unit_si"], row["unit_si"])

    # ------------------------------------------------------------------
    # Exact L0 recomputation: v014 #9 Fineline
    # ------------------------------------------------------------------

    def test_fineline_l0_recomputed_exactly_from_jsonl_record(self) -> None:
        row = self.rows_by_id[FINELINE]
        cond = row["conditions"]
        d_m = cond["via_diameter_um"] * 1e-6
        b_m = cond["copper_plating_thickness_um"] * 1e-6
        l_m = cond["pcb_thickness_mm"] * 1e-3
        k = cond["copper_thermal_conductivity_w_mk"]
        area = math.pi * (d_m + b_m) * b_m
        r_exact = l_m / (k * area)
        area_recorded_m2 = cond["effective_area_mm2"] * 1e-6
        r_recorded = l_m / (k * area_recorded_m2)
        self.assertTrue(_rel_close(area, repro.via_barrel_area(d_m, b_m)))
        # Independent expectation from the source record (also guards against unit slips).
        self.assertAlmostEqual(area, 2.159844949342983e-8, places=20)
        self.assertAlmostEqual(r_exact, 192.91508253563072, places=9)
        self.assertAlmostEqual(r_recorded, 193.0084614909518, places=9)

        case = self.cases_by_id[FINELINE]
        self.assertEqual(case["status"], "REPRODUCED_L0")
        self.assertEqual(case["classification"], "IMMEDIATE_L0")
        self.assertTrue(case["run_in_this_record"])
        self.assertEqual(case["missing_inputs"], [])
        self.assertEqual(case["formula"]["thermal_resistance_reported"], cond["formula"])
        self.assertEqual(case["formula"]["area_reported"], cond["area_formula"])
        self.assertIn("R_th = l / (k_Cu * A)", case["formula"]["l0_closed_form"])

        inp = case["inputs"]
        self.assertEqual(inp["reported_engineering"]["via_diameter_um"], cond["via_diameter_um"])
        self.assertEqual(inp["reported_engineering"]["copper_plating_thickness_um"], cond["copper_plating_thickness_um"])
        self.assertEqual(inp["reported_engineering"]["pcb_thickness_mm"], cond["pcb_thickness_mm"])
        self.assertEqual(inp["reported_engineering"]["copper_thermal_conductivity_w_mk"], k)
        self.assertEqual(inp["reported_engineering"]["effective_area_mm2_recorded"], cond["effective_area_mm2"])
        self.assertTrue(_rel_close(inp["si"]["finished_diameter_m"], d_m, 0.0))
        self.assertTrue(_rel_close(inp["si"]["plating_thickness_m"], b_m, 0.0))
        self.assertTrue(_rel_close(inp["si"]["length_m"], l_m, 0.0))
        self.assertEqual(inp["si"]["copper_thermal_conductivity_w_per_mk"], k)
        self.assertTrue(_rel_close(inp["si"]["effective_area_recorded_m2"], area_recorded_m2))

        out = case["outputs"]
        self.assertTrue(_rel_close(out["area_via_barrel_area_m2"], area))
        self.assertTrue(_rel_close(out["area_formula_evaluated_m2"], area))
        self.assertTrue(_rel_close(out["area_mm2"], area * 1e6))
        self.assertEqual(out["area_recorded_mm2"], cond["effective_area_mm2"])
        self.assertTrue(_rel_close(out["r_th_exact_area_k_per_w"], r_exact))
        self.assertTrue(_rel_close(out["r_th_recorded_area_k_per_w"], r_recorded))
        self.assertEqual(out["tolerance_check"], "PASS")

        comp = case["comparison_to_source"]
        reported = row["value"]
        self.assertEqual(reported, 193)
        self.assertTrue(_rel_close(comp["reported_value_k_per_w"], 193.0, 0.0))
        self.assertTrue(_rel_close(comp["exact_area_minus_reported_k_per_w"], r_exact - reported))
        self.assertTrue(_rel_close(comp["exact_area_rel_diff_pct"], (r_exact - reported) / reported * 100.0))
        self.assertTrue(_rel_close(comp["recorded_area_rel_diff_pct"], (r_recorded - reported) / reported * 100.0))
        self.assertTrue(_rel_close(comp["computed_area_rel_diff_vs_recorded_pct"], (area / area_recorded_m2 - 1.0) * 100.0))
        self.assertLess(abs(comp["exact_area_rel_diff_pct"]), 0.1)
        self.assertLess(abs(comp["recorded_area_rel_diff_pct"]), 0.1)
        self.assertEqual(comp["tolerance_rel"], 1e-3)
        self.assertTrue(comp["exact_area_within_tolerance"])
        self.assertTrue(comp["recorded_area_within_tolerance"])
        self.assertEqual(row["unit"], "K/W")
        self.assertEqual(row["unit_si"], "K/W")
        self.assertEqual(row["status"], "CURATED_NOT_REPRODUCED")  # dataset itself is never rewritten

    def test_ti_an2020_l0_recomputed_exactly_from_jsonl_record(self) -> None:
        row = self.rows_by_id[TI]
        cond = row["conditions"]
        r = cond["drill_hole_radius_cm"] * 1e-2
        t = cond["copper_plating_thickness_cm"] * 1e-2
        length = cond["via_length_cm"] * 1e-2
        k = cond["copper_thermal_conductivity_w_per_cm_k"] * 100.0
        area = math.pi * (r * r - (r - t) * (r - t))
        theta = length / (k * area)
        self.assertTrue(_rel_close(area, repro.via_barrel_area(2.0 * (r - t), t)))
        self.assertAlmostEqual(area * 1e4, 0.0001579514246408608, places=15)
        self.assertAlmostEqual(theta, 261.15623897531435, places=9)

        case = self.cases_by_id[TI]
        self.assertEqual(case["status"], "REPRODUCED_L0")
        self.assertEqual(case["classification"], "IMMEDIATE_L0")
        self.assertTrue(case["run_in_this_record"])
        self.assertEqual(case["missing_inputs"], [])
        self.assertEqual(case["formula"]["thermal_resistance_reported"], cond["formula"])
        self.assertIn("pi * (r^2 - (r - t)^2)", case["formula"]["l0_closed_form"])
        self.assertTrue(_rel_close(case["inputs"]["si"]["length_m"], length))
        self.assertTrue(_rel_close(case["inputs"]["si"]["drill_hole_radius_m"], r))
        self.assertTrue(_rel_close(case["inputs"]["si"]["plating_thickness_m"], t))
        self.assertTrue(_rel_close(case["inputs"]["si"]["copper_thermal_conductivity_w_per_mk"], k))

        out = case["outputs"]
        self.assertTrue(_rel_close(out["area_annulus_m2"], area))
        self.assertTrue(_rel_close(out["area_via_barrel_area_equivalent_m2"], repro.via_barrel_area(2.0 * (r - t), t)))
        self.assertTrue(_rel_close(out["area_cm2"], area * 1e4))
        self.assertTrue(_rel_close(out["theta_via_k_per_w"], theta))
        self.assertEqual(out["tolerance_check"], "PASS")

        comp = case["comparison_to_source"]
        self.assertEqual(row["value"], 261)
        self.assertTrue(_rel_close(comp["abs_diff_k_per_w"], theta - 261.0))
        self.assertTrue(_rel_close(comp["rel_diff_pct"], (theta - 261.0) / 261.0 * 100.0))
        self.assertLess(abs(comp["rel_diff_pct"]), 0.1)
        self.assertTrue(comp["within_tolerance"])
        self.assertEqual(comp["record_curator_area_cm2"], cond["curator_recomputed_area_cm2"])
        self.assertEqual(comp["record_curator_theta_k_per_w"], cond["curator_recomputed_theta_k_per_w"])
        self.assertTrue(
            _rel_close(
                comp["computed_area_rel_diff_vs_record_curator_pct"],
                (area * 1e4 - cond["curator_recomputed_area_cm2"]) / cond["curator_recomputed_area_cm2"] * 100.0,
            )
        )
        self.assertTrue(
            _rel_close(
                comp["computed_theta_rel_diff_vs_record_curator_pct"],
                (theta - cond["curator_recomputed_theta_k_per_w"]) / cond["curator_recomputed_theta_k_per_w"] * 100.0,
            )
        )

    # ------------------------------------------------------------------
    # Dixon: unit / volume sanity only, target Pv NOT reproduced
    # ------------------------------------------------------------------

    def test_dixon_is_unit_volume_sanity_only_and_not_full_reproduction(self) -> None:
        row = self.rows_by_id[DIXON]
        cond = row["conditions"]
        pv_w_m3 = row["value"] * 1e3  # mW/cm^3 -> W/m^3
        volume_m3 = (cond["total_core_loss_mw"] * 1e-3) / pv_w_m3
        self.assertEqual(pv_w_m3, 45000.0)
        self.assertTrue(_rel_close(volume_m3, 2.0e-6))

        case = self.cases_by_id[DIXON]
        self.assertEqual(case["status"], "UNIT_SANITY_ONLY")
        self.assertEqual(case["classification"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertTrue(case["run_in_this_record"])
        out = case["outputs"]
        self.assertEqual(
            set(out),
            {
                "unit_sanity",
                "volume_sanity",
                "frequency_b_sanity",
                "sanity_checks_pass",
                "target_quantity_reproduced",
            },
        )
        self.assertTrue(_rel_close(out["unit_sanity"]["value_converted_w_per_m3"], pv_w_m3))
        self.assertTrue(_rel_close(out["unit_sanity"]["record_value_si"], row["value_si"]))
        self.assertTrue(out["unit_sanity"]["matches_record_value_si"])
        self.assertTrue(_rel_close(out["unit_sanity"]["equivalent_kw_per_m3"], 45.0))
        self.assertTrue(_rel_close(out["volume_sanity"]["derived_effective_volume_m3"], volume_m3))
        self.assertTrue(_rel_close(out["volume_sanity"]["derived_effective_volume_cm3"], volume_m3 * 1e6))
        self.assertEqual(out["volume_sanity"]["derived_effective_volume_cm3"], 2.0)
        self.assertEqual(out["volume_sanity"]["record_stated_approx_volume_cm3"], 2.0)
        self.assertTrue(out["volume_sanity"]["volume_matches_record_statement"])
        self.assertTrue(_rel_close(out["volume_sanity"]["implied_le_mm_from_derived_volume"], 2.0e-6 / 70e-6 * 1e3))
        self.assertEqual(out["frequency_b_sanity"]["frequency_hz"], cond["frequency_hz"])
        self.assertEqual(out["frequency_b_sanity"]["flux_density_peak_t"], cond["flux_density_peak_t"])
        self.assertEqual(out["frequency_b_sanity"]["flux_density_swing_t"], cond["flux_density_swing_t"])
        self.assertTrue(out["frequency_b_sanity"]["swing_equals_2x_peak"])
        self.assertTrue(_rel_close(out["frequency_b_sanity"]["swing_over_peak"], 2.0))
        self.assertEqual(out["frequency_b_sanity"]["converter_text_frequency_khz"], 500.0)
        self.assertIs(out["frequency_b_sanity"]["frequency_matches_converter_text"], True)
        self.assertTrue(_rel_close(out["frequency_b_sanity"]["waveform_text_delta_swing_t"], 0.08))
        self.assertTrue(_rel_close(out["frequency_b_sanity"]["waveform_text_peak_ac_t"], 0.04))
        self.assertIs(out["frequency_b_sanity"]["waveform_delta_matches"], True)
        self.assertIs(out["frequency_b_sanity"]["waveform_peak_matches"], True)
        self.assertTrue(out["sanity_checks_pass"])
        self.assertIs(out["target_quantity_reproduced"], False, "Dixon must not claim a Pv reproduction")

        full = case["full_reproduction"]
        self.assertEqual(full["status"], "UNVERIFIED_NOT_REPRODUCED")
        self.assertIs(full["possible_from_record"], False)
        self.assertIs(full["not_a_steinmetz_fit"], True)
        self.assertIn("Pv", full["target"])
        missing_text = " ".join(full["missing_inputs"])
        self.assertIn("temperature_c", missing_text)
        self.assertIn("B(t)", missing_text)
        self.assertIn("3F35", missing_text)
        self.assertIn("Ve", missing_text)
        self.assertEqual(case["missing_inputs"], full["missing_inputs"])
        self.assertIsNone(cond["temperature_c"])

        check = full["material_dataset_check"]
        self.assertTrue(check["dataset_available"])
        self.assertEqual(check["row_count"], 41)
        self.assertEqual(check["material_from_record"], "3F35 ferrite")
        self.assertEqual(check["material_lookup_name"], "3F35")
        self.assertIs(check["material_present"], False)
        self.assertNotIn("3F35", check["materials_available"])
        self.assertIn("temperature_c is required", check["lookup_with_record_temperature"]["raised"])
        self.assertIn("no Steinmetz records found for material '3F35'", check["lookup_with_probe_temperature_25c"]["raised"])
        self.assertIn("NOT a record input", check["lookup_with_probe_temperature_25c"]["note"])

        # Dataset stays unchanged and is not augmented with 3F35.
        material_rows = _load_jsonl(CORE_LOSS_PATH)
        self.assertEqual(len(material_rows), 41)
        self.assertNotIn("3F35", {r.get("material") for r in material_rows})

    # ------------------------------------------------------------------
    # Status / classification invariants and summary consistency
    # ------------------------------------------------------------------

    def test_status_and_classification_vocabulary_and_gaps(self) -> None:
        allowed_status = set(repro.ALLOWED_STATUSES)
        allowed_class = set(repro.ALLOWED_CLASSIFICATIONS)
        for case in self.artifact["cases"]:
            with self.subTest(case_id=case["case_id"]):
                self.assertIn(case["status"], allowed_status)
                self.assertIn(case["classification"], allowed_class)
                self.assertIsInstance(case["classification_reason"], str)
                self.assertTrue(case["classification_reason"].strip())
                self.assertIsInstance(case["missing_inputs"], list)
                self.assertIsInstance(case["limitations"], list)
                self.assertTrue(case["limitations"])

                prior = case["prior_assessment"]
                self.assertEqual(prior["used_as_reproduction"], False)
                self.assertTrue((ROOT / prior["document"]).is_file())
                self.assertTrue(prior["location"].strip())
                self.assertTrue(prior["finding"].strip())

                if case["status"] == "REPRODUCED_L0":
                    self.assertEqual(case["classification"], "IMMEDIATE_L0")
                    self.assertTrue(case["run_in_this_record"])
                    self.assertEqual(case["missing_inputs"], [])
                    self.assertIsNotNone(case["formula"])
                    self.assertIsNotNone(case["inputs"])
                    self.assertIsNotNone(case["outputs"])
                    self.assertIsNotNone(case["comparison_to_source"])
                elif case["status"] == "UNIT_SANITY_ONLY":
                    self.assertEqual(case["case_id"], DIXON)
                    self.assertTrue(case["run_in_this_record"])
                    self.assertTrue(case["missing_inputs"])
                    self.assertIsNotNone(case["outputs"])
                    self.assertIs(case["outputs"]["target_quantity_reproduced"], False)
                else:
                    self.assertTrue(case["missing_inputs"], "non-reproduced case must list missing inputs")
                    if not case["run_in_this_record"]:
                        self.assertIsNone(case["formula"])
                        self.assertIsNone(case["inputs"])
                        self.assertIsNone(case["outputs"])
                        self.assertIsNone(case["comparison_to_source"])
                        self.assertGreaterEqual(len(case["missing_inputs"]), 3)

                if case["classification"] == "IMMEDIATE_L0":
                    self.assertEqual(case["status"], "REPRODUCED_L0")

        # Classification-only entries must not carry any numeric reproduction output.
        classification_only = [c for c in self.artifact["cases"] if not c["run_in_this_record"]]
        self.assertEqual(len(classification_only), 17)
        self.assertEqual({c["case_id"] for c in classification_only} & {FINELINE, DIXON, TI}, set())

    def test_summary_counts_and_expected_classification_sets(self) -> None:
        cases = self.artifact["cases"]
        summary = self.artifact["summary"]
        self.assertEqual(summary["total_cases"], 20)
        self.assertEqual(
            summary["by_status"],
            {"REPRODUCED_L0": 2, "UNIT_SANITY_ONLY": 1, "NOT_REPRODUCIBLE_MISSING_INPUTS": 17},
        )
        self.assertEqual(
            summary["by_classification"],
            {"IMMEDIATE_L0": 2, "NEEDS_FEMM": 3, "NEEDS_MAXWELL_3D": 6, "NOT_REPRODUCIBLE_MISSING_INPUTS": 9},
        )
        self.assertEqual(set(summary["reproduced_l0_case_ids"]), {FINELINE, TI})
        self.assertEqual(summary["unit_sanity_only_case_ids"], [DIXON])
        self.assertEqual(len(summary["not_reproducible_case_ids"]), 17)
        self.assertEqual(len(summary["classification_only_case_ids"]), 17)
        self.assertIs(summary["assessment_is_not_reproduction"], True)
        self.assertIs(summary["datasets_modified"], False)
        self.assertEqual(summary["hardware_status"], "NOT_RELEASED")

        by_class: dict[str, set[str]] = {}
        for case in cases:
            by_class.setdefault(case["classification"], set()).add(case["case_id"])
        self.assertEqual(
            by_class["NEEDS_FEMM"],
            {
                "pim_inductor_rac_55p6mohm_200khz",
                "ranjram2019_via_array_1x5_isolation_fr_1p38",
                "ranjram2019_via_termination_pair_edge_fr_2p1",
            },
        )
        self.assertEqual(
            by_class["NEEDS_MAXWELL_3D"],
            {
                "xie2026_planar_rac_optimized_1mhz",
                "li2023_matrix_planar_rac_proposed_500khz",
                "souza2026_planar_rac_measured_ptb_160khz",
                "wang2025_3di_leakage_simulated_dom_550khz",
                "wang2025_3di_secondary_rac_simulated_dom_550khz",
                "li2026_planar_rac_3dfem_1mhz",
            },
        )
        self.assertEqual(by_class["IMMEDIATE_L0"], {FINELINE, TI})
        self.assertEqual(
            by_class["NOT_REPRODUCIBLE_MISSING_INPUTS"],
            {
                "xie2026_planar_rac_model_deviation_1mhz",
                "shen2026_litz_dowell_deviation_6pct",
                "shen2020_optimal_via_diameter_unfilled_0p25mm",
                DIXON,
                "souza2026_planar_leakage_measured_ptb_160khz",
                "sanusi2025_vertical_duplex_total_loss_measured_full_load",
                "gorecki2026_thermal_model_deviation_dc_1p5k",
                "ferroxcube2001_forward_pcb_temp_rise_500khz_32k",
                "pi2025_der1054q_secondary_winding_temp_800v_112c",
            },
        )
        self.assertEqual(summary["by_status"]["REPRODUCED_L0"], 2)
        self.assertEqual(sum(summary["by_classification"].values()), len(cases))

    def test_markdown_contains_formulas_inputs_limits_and_all_cases(self) -> None:
        md = ARTIFACT_MD_PATH.read_text(encoding="utf-8")
        for case_id in self.cases_by_id:
            self.assertIn(case_id, md, f"case_id missing from Markdown: {case_id}")
        for token in (
            "REPRODUCED_L0",
            "UNIT_SANITY_ONLY",
            "NOT_REPRODUCIBLE_MISSING_INPUTS",
            "NEEDS_FEMM",
            "NEEDS_MAXWELL_3D",
            "IMMEDIATE_L0",
            "192.915083",
            "193.008461",
            "261.156239",
            "45,000.0 W/m³",
            "2.000 cm³",
            "R_th = l / (k_Cu * A)",
            "pi * (r^2 - (r - t)^2)",
            "temperature_c: null",
            "不是磁芯损耗 Pv 的复现",
            "不是通用设计规则",
            "不是板级热签核",
            "NOT_RELEASED",
            "未修改数据集",
        ):
            self.assertIn(token, md, f"Markdown missing required detail: {token}")


class TestReproductionPureFunctionsAndMissingInputs(unittest.TestCase):
    v014: list[dict[str, Any]]
    v015: list[dict[str, Any]]
    fineline_row: dict[str, Any]
    dixon_row: dict[str, Any]
    ti_row: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.v014 = _load_jsonl(V014_PATH)
        cls.v015 = _load_jsonl(V015_PATH)
        cls.fineline_row = next(r for r in cls.v014 if r["case_id"] == FINELINE)
        cls.dixon_row = next(r for r in cls.v014 if r["case_id"] == DIXON)
        cls.ti_row = next(r for r in cls.v015 if r["case_id"] == TI)

    def test_fineline_missing_or_invalid_inputs_never_fabricate_numbers(self) -> None:
        for field in (
            "via_diameter_um",
            "copper_plating_thickness_um",
            "pcb_thickness_mm",
            "copper_thermal_conductivity_w_mk",
        ):
            with self.subTest(missing=field):
                probe = copy.deepcopy(self.fineline_row)
                probe["conditions"].pop(field)
                result = repro.reproduce_fineline(probe)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertEqual(result["classification"], "IMMEDIATE_L0")
                self.assertIsNone(result["outputs"])
                self.assertIsNone(result["comparison_to_source"])
                self.assertIn(f"conditions.{field}", result["missing_inputs"])
                blob = json.dumps(result, ensure_ascii=False)
                self.assertNotIn("192.9", blob)
                self.assertNotIn("193.0", blob)

        for field, bad in (("via_diameter_um", 0.0), ("copper_thermal_conductivity_w_mk", -1.0), ("pcb_thickness_mm", float("nan")), ("copper_plating_thickness_um", None)):
            with self.subTest(invalid=f"{field}={bad!r}"):
                probe = copy.deepcopy(self.fineline_row)
                probe["conditions"][field] = bad
                result = repro.reproduce_fineline(probe)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertIsNone(result["outputs"])
                self.assertIn(f"conditions.{field}", result["missing_inputs"])

        for field in ("formula", "area_formula"):
            with self.subTest(missing_formula=field):
                probe = copy.deepcopy(self.fineline_row)
                probe["conditions"].pop(field)
                result = repro.reproduce_fineline(probe)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertIsNone(result["outputs"])
                self.assertIn(f"conditions.{field}", result["missing_inputs"])

        probe = copy.deepcopy(self.fineline_row)
        probe["unit"] = "ohm"
        result = repro.reproduce_fineline(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("unit==K/W", result["missing_inputs"])

        probe = copy.deepcopy(self.fineline_row)
        probe["value"] = None
        result = repro.reproduce_fineline(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("reported_value_K_per_W", result["missing_inputs"])

        # Source record is untouched by all probes.
        self.assertEqual(self.fineline_row["conditions"]["copper_thermal_conductivity_w_mk"], 384)
        self.assertEqual(self.fineline_row["status"], "CURATED_NOT_REPRODUCED")

    def test_ti_missing_inputs_never_fabricate_numbers(self) -> None:
        for field in (
            "via_length_cm",
            "drill_hole_radius_cm",
            "copper_plating_thickness_cm",
            "copper_thermal_conductivity_w_per_cm_k",
        ):
            with self.subTest(missing=field):
                probe = copy.deepcopy(self.ti_row)
                probe["conditions"].pop(field)
                result = repro.reproduce_ti_an2020(probe)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertEqual(result["classification"], "IMMEDIATE_L0")
                self.assertIsNone(result["outputs"])
                self.assertIn(f"conditions.{field}", result["missing_inputs"])
                blob = json.dumps(result, ensure_ascii=False)
                self.assertNotIn("261.1", blob)

        probe = copy.deepcopy(self.ti_row)
        probe["conditions"].pop("formula")
        result = repro.reproduce_ti_an2020(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("conditions.formula", result["missing_inputs"])

        probe = copy.deepcopy(self.ti_row)
        probe["conditions"]["copper_plating_thickness_cm"] = probe["conditions"]["drill_hole_radius_cm"]
        result = repro.reproduce_ti_an2020(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIsNone(result["outputs"])
        self.assertTrue(any("copper_plating_thickness_cm < drill_hole_radius_cm" in m for m in result["missing_inputs"]))

        probe = copy.deepcopy(self.ti_row)
        probe["value_si"] = -261.0
        result = repro.reproduce_ti_an2020(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("reported_value_K_per_W", result["missing_inputs"])

    def test_dixon_missing_inputs_disable_sanity_without_fabrication(self) -> None:
        for field in (
            "total_core_loss_mw",
            "frequency_hz",
            "flux_density_peak_t",
            "flux_density_swing_t",
            "material",
            "core",
        ):
            with self.subTest(missing=field):
                probe = copy.deepcopy(self.dixon_row)
                probe["conditions"].pop(field)
                result = repro.check_dixon(probe, core_loss_path=CORE_LOSS_PATH)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertIsNone(result["outputs"])
                self.assertIsNone(result["comparison_to_source"])
                self.assertIn(f"conditions.{field}", result["missing_inputs"])
                self.assertNotIn("full_reproduction", result)
                blob = json.dumps(result, ensure_ascii=False)
                self.assertNotIn("45000", blob)
                self.assertNotIn("45,000", blob)

        for field, bad in (("value", None), ("unit", "W/kg"), ("value_si", -1.0), ("unit_si", "mW/cm^3")):
            with self.subTest(invalid=field):
                probe = copy.deepcopy(self.dixon_row)
                probe[field] = bad
                result = repro.check_dixon(probe, core_loss_path=CORE_LOSS_PATH)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertIsNone(result["outputs"])

        # A missing temperature_c key is caught explicitly (record has null, which is accepted for sanity only).
        probe = copy.deepcopy(self.dixon_row)
        probe["conditions"].pop("temperature_c")
        result = repro.check_dixon(probe, core_loss_path=CORE_LOSS_PATH)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("conditions.temperature_c", result["missing_inputs"])

        # Even with all sanity fields present, temperature remains missing -> Pv never reproduced.
        result = repro.check_dixon(copy.deepcopy(self.dixon_row), core_loss_path=CORE_LOSS_PATH)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertIsNone(result["formula"]["full_pv_model"])
        self.assertIs(result["full_reproduction"]["possible_from_record"], False)

    def test_dixon_inconsistent_frequency_b_fields_fail_sanity_flag(self) -> None:
        probe = copy.deepcopy(self.dixon_row)
        probe["conditions"]["flux_density_swing_t"] = 0.06
        result = repro.check_dixon(probe, core_loss_path=CORE_LOSS_PATH)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertFalse(result["outputs"]["frequency_b_sanity"]["swing_equals_2x_peak"])
        self.assertFalse(result["outputs"]["sanity_checks_pass"])
        self.assertIs(result["outputs"]["target_quantity_reproduced"], False)

    def test_pure_functions_do_not_mutate_input_records(self) -> None:
        for row, func in (
            (self.fineline_row, repro.reproduce_fineline),
            (self.dixon_row, lambda r: repro.check_dixon(r, core_loss_path=CORE_LOSS_PATH)),
            (self.ti_row, repro.reproduce_ti_an2020),
        ):
            with self.subTest(case_id=row["case_id"]):
                before = copy.deepcopy(row)
                snapshot = json.dumps(row, ensure_ascii=False, sort_keys=True)
                _ = func(row)
                self.assertEqual(json.dumps(row, ensure_ascii=False, sort_keys=True), snapshot)
                self.assertEqual(row, before)

    def test_unknown_case_is_rejected_not_silently_classified(self) -> None:
        probe = copy.deepcopy(self.fineline_row)
        probe["case_id"] = "synthetic_unknown_case_should_not_be_classified"
        with self.assertRaises(KeyError):
            repro.classify_case(probe)


class TestReproductionCli(unittest.TestCase):
    def test_cli_writes_deterministic_outputs_only_to_temp_dir(self) -> None:
        artifact = json.loads(ARTIFACT_JSON_PATH.read_text(encoding="utf-8"))
        generated_at = artifact["generated_at"]
        tracked = (V014_PATH, V015_PATH, CORE_LOSS_PATH, ARTIFACT_JSON_PATH, ARTIFACT_MD_PATH)
        before = {
            str(path): (_sha256(path), path.stat().st_size, path.stat().st_mtime_ns) for path in tracked
        }

        with tempfile.TemporaryDirectory(prefix="curated_repro_v016_") as tmp:
            out_dir = Path(tmp) / "nested_out"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT_PATH),
                    "--out-dir",
                    str(out_dir),
                    "--generated-at",
                    generated_at,
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=120,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, f"CLI failed:\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}")
            self.assertTrue(out_dir.is_dir())
            produced = sorted(p.name for p in out_dir.iterdir())
            self.assertEqual(produced, ["curated_benchmark_reproduction_v016.json", "curated_benchmark_reproduction_v016.md"])
            self.assertEqual(
                (out_dir / "curated_benchmark_reproduction_v016.json").read_bytes(),
                ARTIFACT_JSON_PATH.read_bytes(),
                "CLI JSON output differs from the committed deterministic artifact",
            )
            self.assertEqual(
                (out_dir / "curated_benchmark_reproduction_v016.md").read_bytes(),
                ARTIFACT_MD_PATH.read_bytes(),
                "CLI Markdown output differs from the committed deterministic artifact",
            )
            summary_line = json.loads(completed.stdout.strip().splitlines()[-1])
            self.assertEqual(summary_line["total_cases"], 20)
            self.assertEqual(summary_line["hardware_status"], "NOT_RELEASED")

        after = {
            str(path): (_sha256(path), path.stat().st_size, path.stat().st_mtime_ns) for path in tracked
        }
        self.assertEqual(before, after, "CLI run touched a dataset or committed artifact")
        # Datasets still carry the exact curated hashes documented in the input provenance.
        self.assertEqual(_canonical_sha256(V014_PATH), "d5f943a4897926eb0a07f6bd08b52f9e20adf9ebd8b9a00ef54df0c7f865a952")
        self.assertEqual(_canonical_sha256(V015_PATH), "03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c")


if __name__ == "__main__":
    unittest.main()
