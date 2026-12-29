"""Read-only / pure-function tests for the V0.1.7 curated v016 benchmark L0 reproduction.

The tests read the v016 curated JSONL dataset, the core-loss dataset, and the
stored ``curated_benchmark_reproduction_v017.json/.md`` artifacts.  They never
modify datasets or artifacts: the CLI check writes only to a temporary
directory and verifies that the committed inputs/outputs are byte-for-byte
untouched.

Passing these tests proves only the tested software/record behavior:
* the committed Siemens via-barrel DC resistance equals an independent
  recomputation from the JSONL record inputs (3.466942 mohm vs 3.47/3.467 mohm);
* the four UNIT_SANITY_ONLY rows carry unit/arithmetic checks only and mark
  ``target_quantity_reproduced = false``;
* the five classification-only rows carry no numeric outputs;
* all 10 v016 cases are present with provenance matching the JSONL records
  and statuses/classifications from the allowed vocabularies;
* missing/invalid inputs produce ``NOT_REPRODUCIBLE_MISSING_INPUTS`` with
  ``outputs=None`` and never fabricated numbers;
* the LF-normalised text hash is cross-platform deterministic (CRLF == LF);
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
SCRIPT_PATH = ROOT / "scripts" / "reproduce_curated_benchmarks_v017.py"
ARTIFACT_JSON_PATH = ROOT / "artifacts" / "validation" / "curated_benchmark_reproduction_v017.json"
ARTIFACT_MD_PATH = ROOT / "artifacts" / "validation" / "curated_benchmark_reproduction_v017.md"
V016_PATH = ROOT / "datasets" / "literature" / "curated_benchmark_points_v016.jsonl"
CORE_LOSS_PATH = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"
PRIOR_DOC_PATH = ROOT / "docs" / "research" / "curated_benchmarks_v016.md"
MAX_JSON_BYTES = 150 * 1024
V016_SHA256 = "94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5"
CORE_LOSS_SHA256 = "42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553"

_spec = importlib.util.spec_from_file_location("reproduce_curated_benchmarks_v017_under_test", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
repro = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = repro
_spec.loader.exec_module(repro)

CASE_LIN = "lin2026_asym_leakage_measured_600khz"
CASE_HU_FEA = "hu2001_planar_inductor_rac_fea_1mhz"
CASE_HU_ANALYTIC = "hu2001_planar_inductor_analytic_rac_error_23pct"
CASE_MENSOURI_RAC = "mensouri2025_matrix_secondary_rac_fea_300khz"
CASE_MENSOURI_LEAKAGE = "mensouri2025_matrix_integrated_leakage_fea_15p33uh"
CASE_PRAKASH = "prakash2026_planar_secondary_winding_loss_simulated_12p2w"
CASE_TAYLOR = "taylor2017_pcb_planar_2d_fea_error_21pct_5mhz"
CASE_SOUZA = "souza2026_ptb_max_temperature_measured_operating_65p2c"
CASE_MUKHERJEE = "mukherjee2021_mv_planar_transformer_loss_predicted_55w"
CASE_SIEMENS = "siemens2022_via_barrel_dc_resistance_calc_3p47mohm"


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


def _rel_close(a: float, b: float, rel_tol: float = 1e-12, abs_tol: float = 0.0) -> bool:
    return math.isfinite(a) and math.isfinite(b) and abs(a - b) <= max(rel_tol * max(abs(a), abs(b)), abs_tol)


class TestCuratedBenchmarkReproductionV017Artifact(unittest.TestCase):
    artifact: dict[str, Any]
    rows: list[dict[str, Any]]
    cases_by_id: dict[str, dict[str, Any]]
    rows_by_id: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        for path in (V016_PATH, CORE_LOSS_PATH, PRIOR_DOC_PATH, ARTIFACT_JSON_PATH, ARTIFACT_MD_PATH):
            if not path.is_file():
                raise AssertionError(f"required file missing: {path}")
        cls.rows = _load_jsonl(V016_PATH)
        cls.artifact = json.loads(ARTIFACT_JSON_PATH.read_text(encoding="utf-8"), parse_constant=_reject_constant)
        cls.cases_by_id = {case["case_id"]: case for case in cls.artifact["cases"]}
        cls.rows_by_id = {row["case_id"]: row for row in cls.rows}

    # ------------------------------------------------------------------
    # Artifact metadata, compactness and hygiene
    # ------------------------------------------------------------------

    def test_artifact_metadata_size_and_hygiene(self) -> None:
        art = self.artifact
        self.assertEqual(art["schema"], "pmdos_curated_benchmark_reproduction_v017")
        self.assertEqual(art["schema_version"], "0.1.7")
        self.assertEqual(art["version"], "0.1.7")
        self.assertEqual(art["record_id"], "CURATED-BENCHMARK-L0-REPRO-V017")
        self.assertEqual(art["target_id"], "PM-DOS-V0.1.7")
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
        self.assertEqual(art["methodology"]["solver_runs_performed"], [])
        self.assertIs(art["methodology"]["classification_as_reproduction"], False)

    def test_inputs_match_datasets_on_disk(self) -> None:
        datasets = {item["version"]: item for item in self.artifact["inputs"]["datasets"]}
        self.assertEqual(set(datasets), {"v016"})
        item = datasets["v016"]
        self.assertEqual(item["path"], V016_PATH.relative_to(ROOT).as_posix())
        self.assertEqual(item["bytes"], len(_canonical_text_bytes(V016_PATH)))
        self.assertEqual(item["sha256"], _canonical_sha256(V016_PATH))
        self.assertEqual(item["sha256"], V016_SHA256)
        self.assertEqual(item["records"], len(self.rows))
        self.assertEqual(len(self.rows), 10)

        core = self.artifact["inputs"]["core_loss_material_dataset"]
        self.assertTrue(core["available"])
        self.assertEqual(core["path"], CORE_LOSS_PATH.relative_to(ROOT).as_posix())
        self.assertEqual(core["bytes"], len(_canonical_text_bytes(CORE_LOSS_PATH)))
        self.assertEqual(core["sha256"], _canonical_sha256(CORE_LOSS_PATH))
        self.assertEqual(core["sha256"], CORE_LOSS_SHA256)
        core_rows = _load_jsonl(CORE_LOSS_PATH)
        self.assertEqual(core["row_count"], len(core_rows))
        self.assertEqual(core["row_count"], 41)
        self.assertEqual(
            set(core["materials_available"]),
            {str(r["material"]) for r in core_rows if r.get("material") is not None},
        )
        self.assertIs(core["material_lookup_performed"], False)

        prior_docs = {doc["path"]: doc for doc in self.artifact["inputs"]["prior_assessment_documents"]}
        self.assertIn(PRIOR_DOC_PATH.relative_to(ROOT).as_posix(), prior_docs)
        prior = prior_docs[PRIOR_DOC_PATH.relative_to(ROOT).as_posix()]
        self.assertEqual(prior["sha256"], _canonical_sha256(PRIOR_DOC_PATH))
        self.assertEqual(prior["bytes"], len(_canonical_text_bytes(PRIOR_DOC_PATH)))

        cases = self.artifact["cases"]
        self.assertEqual(len(cases), 10)
        self.assertEqual(len(self.cases_by_id), 10, "case_id values must be unique")
        self.assertEqual(set(self.cases_by_id), set(self.rows_by_id))
        expected_order = [(row["case_id"], "v016", i) for i, row in enumerate(self.rows, start=1)]
        observed_order = [(case["case_id"], case["dataset_version"], case["dataset_line"]) for case in cases]
        self.assertEqual(observed_order, expected_order)
        for case in cases:
            self.assertEqual(case["case_ref"], f"v016#{case['dataset_line']}")
            self.assertEqual(case["dataset_version"], "v016")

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
                self.assertEqual(prov["dataset_path"], datasets[case["dataset_version"]]["path"])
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
                self.assertTrue(prov["scope_limits"].strip())
                self.assertTrue(bool(row["doi"]) or prov["source_url"].startswith("<ZOTERO_DATA>/storage/"))
                self.assertRegex(str(prov["pdf_sha256"]), r"^[0-9a-f]{16}$")
                self.assertEqual(len(prov["pdf_sha256"]), 16)

                rec_prov = prov["record_provenance"]
                self.assertIs(rec_prov["locator_matches_top_level"], True)
                self.assertEqual(rec_prov["source_type"], "ZOTERO_PDF_PAGE")
                self.assertIs(rec_prov["full_text_copied"], False)
                self.assertIs(rec_prov["pdf_modified"], False)
                for key in ("attachment_key", "zotero_key", "pdf_filename", "pdf_sha256", "page"):
                    self.assertEqual(rec_prov[key], row["provenance"][key])
                    self.assertEqual(rec_prov[key], row[key])

                reported = case["reported"]
                self.assertEqual(reported["quantity"], row["quantity"])
                self.assertEqual(reported["value"], row["value"])
                self.assertEqual(reported["unit"], row["unit"])
                self.assertEqual(reported["value_si"], row["value_si"])
                self.assertEqual(reported["unit_si"], row["unit_si"])

                self.assertIn(case["status"], repro.ALLOWED_STATUSES)
                self.assertIn(case["classification"], repro.ALLOWED_CLASSIFICATIONS)
                self.assertIsInstance(case["classification_reason"], str)
                self.assertTrue(case["classification_reason"].strip())
                self.assertIsInstance(case["missing_inputs"], list)
                self.assertIsInstance(case["limitations"], list)
                self.assertTrue(case["limitations"])

                prior = case["prior_assessment"]
                self.assertEqual(prior["document"], "docs/research/curated_benchmarks_v016.md")
                self.assertIs(prior["used_as_reproduction"], False)
                self.assertTrue((ROOT / prior["document"]).is_file())
                self.assertTrue(prior["location"].strip())
                self.assertTrue(prior["finding"].strip())

    # ------------------------------------------------------------------
    # Exact L0 recomputation: v016 #10 Siemens via barrel
    # ------------------------------------------------------------------

    def test_siemens_l0_recomputed_exactly_from_jsonl_record(self) -> None:
        row = self.rows_by_id[CASE_SIEMENS]
        cond = row["conditions"]
        mil = 25.4e-6
        d_m = cond["drill_diameter_mil"] * mil
        b_m = cond["plating_thickness_mil"] * mil
        length_m = cond["board_thickness_mil"] * mil
        rho = cond["copper_resistivity_ohm_m"]
        r_o = d_m / 2.0
        r_i = (d_m - 2.0 * b_m) / 2.0
        area = math.pi * (r_o * r_o - r_i * r_i)
        resistance_ohm = rho * length_m / area
        resistance_mohm = resistance_ohm * 1e3

        # Independent expectations from the record (guards against unit slips).
        self.assertAlmostEqual(d_m, 0.0002032, places=15)
        self.assertAlmostEqual(b_m, 1.778e-5, places=15)
        self.assertAlmostEqual(length_m, 0.0020828, places=15)
        self.assertTrue(_rel_close(area, 1.0357100872752853e-8, 1e-12))
        self.assertTrue(_rel_close(resistance_ohm, 0.003466942384858324, 1e-12))
        self.assertTrue(_rel_close(resistance_mohm, 3.466942384858324, 1e-12))
        # PM-DOS helper identity: finished inner diameter = drill - 2*b.
        self.assertTrue(_rel_close(area, repro.via_barrel_area(d_m - 2.0 * b_m, b_m), 1e-12))
        self.assertTrue(
            _rel_close(
                resistance_ohm,
                repro.via_dc_resistance(d_m - 2.0 * b_m, b_m, length_m, rho),
                1e-12,
            )
        )

        case = self.cases_by_id[CASE_SIEMENS]
        self.assertEqual(case["status"], "REPRODUCED_L0")
        self.assertEqual(case["classification"], "IMMEDIATE_L0")
        self.assertTrue(case["run_in_this_record"])
        self.assertEqual(case["missing_inputs"], [])
        self.assertEqual(case["formula"]["resistance_reported"], cond["formula"])
        self.assertIn("R = rho * L / A", case["formula"]["l0_closed_form"])
        self.assertIn("via_barrel_area", case["formula"]["area_identity"])
        self.assertEqual(case["formula"]["model_layer"], "L0_THEORY_CLOSED_FORM_DC_COPPER_BARREL_ONLY")

        inp = case["inputs"]
        self.assertEqual(inp["reported_engineering"]["drill_diameter_mil"], cond["drill_diameter_mil"])
        self.assertEqual(inp["reported_engineering"]["plating_thickness_mil"], cond["plating_thickness_mil"])
        self.assertEqual(inp["reported_engineering"]["board_thickness_mil"], cond["board_thickness_mil"])
        self.assertEqual(inp["reported_engineering"]["copper_resistivity_ohm_m"], rho)
        self.assertEqual(
            inp["reported_engineering"]["curator_recomputed_dc_resistance_mohm"],
            cond["curator_recomputed_dc_resistance_mohm"],
        )
        self.assertTrue(_rel_close(inp["si"]["drill_diameter_m"], d_m, 0.0))
        self.assertTrue(_rel_close(inp["si"]["plating_thickness_m"], b_m, 0.0))
        self.assertTrue(_rel_close(inp["si"]["barrel_length_m"], length_m, 0.0))
        self.assertEqual(inp["si"]["copper_resistivity_ohm_m"], rho)
        self.assertTrue(_rel_close(inp["si"]["finished_inner_diameter_m"], d_m - 2.0 * b_m, 0.0))

        out = case["outputs"]
        self.assertTrue(_rel_close(out["area_record_formula_m2"], area))
        self.assertTrue(_rel_close(out["area_via_barrel_area_m2"], area))
        self.assertTrue(_rel_close(out["area_mm2"], area * 1e6))
        self.assertTrue(out["area_identity_holds"])
        self.assertTrue(out["helper_identity_holds"])
        self.assertTrue(_rel_close(out["dc_resistance_ohm"], resistance_ohm))
        self.assertTrue(_rel_close(out["dc_resistance_mohm"], resistance_mohm))
        self.assertTrue(_rel_close(out["dc_resistance_via_dc_resistance_ohm"], resistance_ohm))
        self.assertIs(out["target_quantity_reproduced"], True)
        self.assertEqual(out["tolerance_check"], "PASS")

        comp = case["comparison_to_source"]
        self.assertEqual(row["value"], 3.47)
        self.assertEqual(row["value_si"], 0.00347)
        self.assertTrue(_rel_close(comp["reported_value_mohm"], 3.47, 0.0))
        self.assertTrue(_rel_close(comp["reported_value_si_ohm"], 0.00347, 0.0))
        self.assertTrue(comp["reported_value_si_consistent"])
        self.assertTrue(_rel_close(comp["abs_diff_mohm"], resistance_mohm - 3.47, abs_tol=1e-12))
        self.assertTrue(_rel_close(comp["rel_diff_pct"], (resistance_mohm - 3.47) / 3.47 * 100.0))
        self.assertLess(abs(comp["rel_diff_pct"]), 0.1)
        self.assertTrue(comp["within_tolerance"])
        self.assertEqual(comp["tolerance_rel"], 1e-3)
        self.assertEqual(comp["record_curator_recomputed_mohm"], 3.467)
        self.assertTrue(_rel_close(comp["computed_minus_curator_mohm"], resistance_mohm - 3.467, abs_tol=1e-12))
        self.assertTrue(
            _rel_close(comp["computed_vs_curator_rel_diff_pct"], (resistance_mohm - 3.467) / 3.467 * 100.0, abs_tol=1e-12)
        )
        self.assertLess(abs(comp["computed_vs_curator_rel_diff_pct"]), 0.1)
        self.assertTrue(comp["curator_within_tolerance"])

        # Record inputs are explicit, including rho; temperature_c stays null and was not fabricated.
        self.assertIsNone(cond["temperature_c"])
        self.assertEqual(cond["copper_resistivity_ohm_m"], 1.724e-08)
        self.assertEqual(row["unit"], "mohm")
        self.assertEqual(row["unit_si"], "ohm")
        self.assertEqual(row["status"], "CURATED_NOT_REPRODUCED")  # dataset itself is never rewritten
        for other_row in self.rows:
            self.assertEqual(other_row["status"], "CURATED_NOT_REPRODUCED")

    # ------------------------------------------------------------------
    # UNIT_SANITY_ONLY entries: not target reproductions
    # ------------------------------------------------------------------

    def test_unit_sanity_only_entries_are_not_target_reproductions(self) -> None:
        expected = {
            CASE_HU_ANALYTIC: ("NOT_REPRODUCIBLE_MISSING_INPUTS", "22.1374", "1.8321"),
            CASE_MENSOURI_RAC: ("NEEDS_MAXWELL_3D", "40.1338", "60.0000"),
            CASE_SOUZA: ("NOT_REPRODUCIBLE_MISSING_INPUTS", "38.2", "88.9714"),
            CASE_MUKHERJEE: ("NEEDS_MAXWELL_3D", "55", "15"),
        }
        for case_id, (classification, _token1, _token2) in expected.items():
            with self.subTest(case_id=case_id):
                case = self.cases_by_id[case_id]
                self.assertEqual(case["status"], "UNIT_SANITY_ONLY")
                self.assertEqual(case["classification"], classification)
                self.assertTrue(case["run_in_this_record"])
                self.assertIsNotNone(case["formula"])
                self.assertIsNotNone(case["inputs"])
                self.assertIsNotNone(case["outputs"])
                self.assertIsNotNone(case["comparison_to_source"])
                self.assertIs(case["outputs"]["target_quantity_reproduced"], False)
                self.assertTrue(case["outputs"]["sanity_checks_pass"])
                self.assertTrue(case["missing_inputs"], "sanity-only case must still list missing full-reproduction inputs")

        hu = self.cases_by_id[CASE_HU_ANALYTIC]["outputs"]
        self.assertEqual(hu["unit_sanity"]["value_percent"], 23.0)
        self.assertTrue(_rel_close(hu["unit_sanity"]["value_si_fraction"], 0.23, 0.0))
        self.assertTrue(hu["unit_sanity"]["matches_record_value_si"])
        ratio = hu["ratio_sanity"]
        self.assertTrue(_rel_close(ratio["fea_reference_mohm_parsed"], 0.655))
        self.assertTrue(_rel_close(ratio["quick_over_fea_computed"], 0.80 / 0.655))
        self.assertTrue(ratio["curator_ratio_consistent"])
        self.assertTrue(_rel_close(ratio["quick_rel_error_pct_computed"], (0.80 - 0.655) / 0.655 * 100.0))
        self.assertTrue(ratio["quick_error_consistent_with_about_statement"])
        self.assertTrue(_rel_close(ratio["closed_form_without_gap_rel_error_pct"], (0.738 - 0.655) / 0.655 * 100.0))
        self.assertTrue(_rel_close(ratio["closed_form_with_gap_rel_error_pct"], (0.667 - 0.655) / 0.655 * 100.0))
        self.assertTrue(ratio["without_gap_within_record_range"])
        self.assertFalse(ratio["with_gap_within_record_range"])  # 1.83% vs printed 2%-13% lower bound
        self.assertGreater(ratio["with_gap_below_range_low_pp"], 0.0)

        mens = self.cases_by_id[CASE_MENSOURI_RAC]["outputs"]
        self.assertTrue(_rel_close(mens["unit_sanity"]["interleaved_winding_rac_ohm"], 0.0002))
        table = mens["table_iii_arithmetic"]
        self.assertTrue(_rel_close(table["rac_reduction_pct"], (0.5 - 0.2) / 0.5 * 100.0))
        self.assertTrue(_rel_close(table["winding_loss_reduction_pct"], (2.99 - 1.79) / 2.99 * 100.0))
        self.assertTrue(_rel_close(table["core_loss_change_pct"], (25.99 - 22.23) / 22.23 * 100.0))

        souza = self.cases_by_id[CASE_SOUZA]["outputs"]
        self.assertEqual(souza["unit_sanity"]["temperature_c"], 65.2)
        self.assertTrue(_rel_close(souza["temperature_rise_sanity"]["computed_rise_k"], 38.2))
        self.assertTrue(souza["temperature_rise_sanity"]["rise_matches_record_curator"])
        self.assertTrue(_rel_close(souza["power_balance_sanity"]["computed_total_loss_w"], 10.4))
        self.assertTrue(souza["power_balance_sanity"]["power_balance_consistent_within_rounding"])
        self.assertTrue(_rel_close(souza["efficiency_sanity"]["computed_efficiency_pct"], 83.9 / 94.3 * 100.0))
        self.assertTrue(souza["efficiency_sanity"]["efficiency_consistent_within_rounding"])
        self.assertLess(abs(souza["efficiency_sanity"]["diff_pp"]), 0.1)

        muk = self.cases_by_id[CASE_MUKHERJEE]["outputs"]
        ks = muk["loss_component_sum_sanity"]
        self.assertEqual(ks["predicted_core_loss_w"], 15.0)
        self.assertEqual(ks["predicted_conduction_loss_w"], 40.0)
        self.assertEqual(ks["sum_w"], 55.0)
        self.assertTrue(ks["sum_matches_reported_total"])

    def test_classification_only_entries_have_no_numeric_outputs(self) -> None:
        expected_classes = {
            CASE_LIN: "NEEDS_MAXWELL_3D",
            CASE_HU_FEA: "NEEDS_FEMM",
            CASE_MENSOURI_LEAKAGE: "NEEDS_MAXWELL_3D",
            CASE_PRAKASH: "NEEDS_MAXWELL_3D",
            CASE_TAYLOR: "NOT_REPRODUCIBLE_MISSING_INPUTS",
        }
        classification_only = [c for c in self.artifact["cases"] if not c["run_in_this_record"]]
        self.assertEqual({c["case_id"] for c in classification_only}, set(expected_classes))
        self.assertEqual(len(classification_only), 5)
        for case in classification_only:
            with self.subTest(case_id=case["case_id"]):
                self.assertEqual(case["classification"], expected_classes[case["case_id"]])
                self.assertEqual(case["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertIsNone(case["formula"])
                self.assertIsNone(case["inputs"])
                self.assertIsNone(case["outputs"])
                self.assertIsNone(case["comparison_to_source"])
                self.assertGreaterEqual(len(case["missing_inputs"]), 3)
                self.assertTrue(case["classification_reason"].strip())
                self.assertTrue(case["limitations"])

    # ------------------------------------------------------------------
    # Status / classification invariants and summary consistency
    # ------------------------------------------------------------------

    def test_status_classification_invariants_and_summary(self) -> None:
        allowed_status = set(repro.ALLOWED_STATUSES)
        allowed_class = set(repro.ALLOWED_CLASSIFICATIONS)
        for case in self.artifact["cases"]:
            with self.subTest(case_id=case["case_id"]):
                self.assertIn(case["status"], allowed_status)
                self.assertIn(case["classification"], allowed_class)
                if case["status"] == "REPRODUCED_L0":
                    self.assertEqual(case["classification"], "IMMEDIATE_L0")
                    self.assertTrue(case["run_in_this_record"])
                    self.assertEqual(case["missing_inputs"], [])
                    self.assertIsNotNone(case["formula"])
                    self.assertIsNotNone(case["inputs"])
                    self.assertIsNotNone(case["outputs"])
                    self.assertIsNotNone(case["comparison_to_source"])
                    self.assertIs(case["outputs"]["target_quantity_reproduced"], True)
                    self.assertEqual(case["outputs"]["tolerance_check"], "PASS")
                elif case["status"] == "UNIT_SANITY_ONLY":
                    self.assertTrue(case["run_in_this_record"])
                    self.assertTrue(case["missing_inputs"])
                    self.assertIsNotNone(case["formula"])
                    self.assertIsNotNone(case["inputs"])
                    self.assertIsNotNone(case["outputs"])
                    self.assertIsNotNone(case["comparison_to_source"])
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

        summary = self.artifact["summary"]
        self.assertEqual(summary["total_cases"], 10)
        self.assertEqual(
            summary["by_status"],
            {"REPRODUCED_L0": 1, "UNIT_SANITY_ONLY": 4, "NOT_REPRODUCIBLE_MISSING_INPUTS": 5},
        )
        self.assertEqual(
            summary["by_classification"],
            {"IMMEDIATE_L0": 1, "NEEDS_FEMM": 1, "NEEDS_MAXWELL_3D": 5, "NOT_REPRODUCIBLE_MISSING_INPUTS": 3},
        )
        self.assertEqual(summary["reproduced_l0_case_ids"], [CASE_SIEMENS])
        self.assertEqual(
            summary["unit_sanity_only_case_ids"],
            [CASE_HU_ANALYTIC, CASE_MENSOURI_RAC, CASE_SOUZA, CASE_MUKHERJEE],
        )
        self.assertEqual(
            summary["not_reproducible_case_ids"],
            [CASE_LIN, CASE_HU_FEA, CASE_MENSOURI_LEAKAGE, CASE_PRAKASH, CASE_TAYLOR],
        )
        self.assertEqual(
            summary["classification_only_case_ids"],
            [CASE_LIN, CASE_HU_FEA, CASE_MENSOURI_LEAKAGE, CASE_PRAKASH, CASE_TAYLOR],
        )
        self.assertIs(summary["assessment_is_not_reproduction"], True)
        self.assertIs(summary["datasets_modified"], False)
        self.assertEqual(summary["hardware_status"], "NOT_RELEASED")
        self.assertEqual(sum(summary["by_status"].values()), len(self.artifact["cases"]))
        self.assertEqual(sum(summary["by_classification"].values()), len(self.artifact["cases"]))

        # Explicit expected class sets.
        by_class: dict[str, set[str]] = {}
        for case in self.artifact["cases"]:
            by_class.setdefault(case["classification"], set()).add(case["case_id"])
        self.assertEqual(by_class["IMMEDIATE_L0"], {CASE_SIEMENS})
        self.assertEqual(by_class["NEEDS_FEMM"], {CASE_HU_FEA})
        self.assertEqual(
            by_class["NEEDS_MAXWELL_3D"],
            {CASE_LIN, CASE_MENSOURI_RAC, CASE_MENSOURI_LEAKAGE, CASE_PRAKASH, CASE_MUKHERJEE},
        )
        self.assertEqual(
            by_class["NOT_REPRODUCIBLE_MISSING_INPUTS"],
            {CASE_HU_ANALYTIC, CASE_TAYLOR, CASE_SOUZA},
        )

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
            "3.466942",
            "3.47",
            "3.467",
            "R = rho * L / A",
            "pi * ((d_drill/2)^2 - ((d_drill - 2*b)/2)^2)",
            "22.1374",
            "40.1338",
            "38.2 K",
            "10.4000 W",
            "磁芯 15 W",
            "+ 导通 40 W",
            "target_quantity_reproduced",
            "不是设计规则",
            "不是板级",
            "NOT_RELEASED",
            "未修改数据集",
            "docs/research/curated_benchmarks_v016.md",
        ):
            self.assertIn(token, md, f"Markdown missing required detail: {token}")

    def test_in_memory_build_matches_stored_artifact(self) -> None:
        rebuilt = repro.build_artifact(root=ROOT, generated_at=self.artifact["generated_at"])
        self.assertEqual(rebuilt, self.artifact)
        rebuilt_text = json.dumps(rebuilt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        self.assertEqual(rebuilt_text, ARTIFACT_JSON_PATH.read_text(encoding="utf-8"))
        self.assertEqual(repro.render_markdown(rebuilt), ARTIFACT_MD_PATH.read_text(encoding="utf-8"))


class TestReproductionPureFunctionsAndMissingInputsV017(unittest.TestCase):
    rows: list[dict[str, Any]]
    rows_by_id: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = _load_jsonl(V016_PATH)
        cls.rows_by_id = {row["case_id"]: row for row in cls.rows}

    def test_siemens_missing_or_invalid_inputs_never_fabricate_numbers(self) -> None:
        row = self.rows_by_id[CASE_SIEMENS]
        for field in (
            "drill_diameter_mil",
            "plating_thickness_mil",
            "board_thickness_mil",
            "copper_resistivity_ohm_m",
        ):
            with self.subTest(missing=field):
                probe = copy.deepcopy(row)
                probe["conditions"].pop(field)
                result = repro.reproduce_siemens_via_barrel(probe)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertEqual(result["classification"], "IMMEDIATE_L0")
                self.assertIsNone(result["outputs"])
                self.assertIsNone(result["comparison_to_source"])
                self.assertIn(f"conditions.{field}", result["missing_inputs"])
                blob = json.dumps(result, ensure_ascii=False)
                self.assertNotIn("3.4669", blob)
                self.assertNotIn("3.467", blob)
                self.assertNotIn("3.47", blob)

        for field, bad in (
            ("drill_diameter_mil", 0.0),
            ("plating_thickness_mil", -1.0),
            ("board_thickness_mil", None),
            ("copper_resistivity_ohm_m", float("nan")),
            ("drill_diameter_mil", float("inf")),
        ):
            with self.subTest(invalid=f"{field}={bad!r}"):
                probe = copy.deepcopy(row)
                probe["conditions"][field] = bad
                result = repro.reproduce_siemens_via_barrel(probe)
                self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                self.assertIsNone(result["outputs"])
                self.assertIn(f"conditions.{field}", result["missing_inputs"])

        # Plating must be thinner than the drill radius (barrel must exist).
        probe = copy.deepcopy(row)
        probe["conditions"]["plating_thickness_mil"] = 4.0
        result = repro.reproduce_siemens_via_barrel(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIsNone(result["outputs"])
        self.assertIn("plating_thickness_mil < drill_diameter_mil / 2", result["missing_inputs"])

        # Formula, units, value/value_si consistency and provenance gates.
        probe = copy.deepcopy(row)
        probe["conditions"].pop("formula")
        result = repro.reproduce_siemens_via_barrel(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("conditions.formula", result["missing_inputs"])

        probe = copy.deepcopy(row)
        probe["unit"] = "ohm"
        result = repro.reproduce_siemens_via_barrel(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("unit==mohm/unit_si==ohm", result["missing_inputs"])

        probe = copy.deepcopy(row)
        probe["value"] = None
        result = repro.reproduce_siemens_via_barrel(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("reported_value_mohm_and_ohm", result["missing_inputs"])

        probe = copy.deepcopy(row)
        probe["value_si"] = 0.0035  # inconsistent with value=3.47 mohm
        result = repro.reproduce_siemens_via_barrel(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("reported_value_si_consistent_with_mohm", result["missing_inputs"])

        probe = copy.deepcopy(row)
        probe.pop("quote")
        result = repro.reproduce_siemens_via_barrel(probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("quote", result["missing_inputs"])

        # Source record is untouched by all probes.
        self.assertEqual(row["conditions"]["copper_resistivity_ohm_m"], 1.724e-08)
        self.assertEqual(row["conditions"]["drill_diameter_mil"], 8.0)
        self.assertEqual(row["status"], "CURATED_NOT_REPRODUCED")

    def test_sanity_missing_inputs_never_fabricate_numbers(self) -> None:
        cases = [
            (
                CASE_HU_ANALYTIC,
                repro.sanity_hu2001_analytic,
                (
                    "quick_estimate_mohm",
                    "closed_form_with_gap_mohm",
                    "closed_form_without_gap_mohm",
                    "conductor_thickness_skin_depths",
                    "core_air_gap_mm",
                    "frequency_hz",
                    "pcb_substrate_thickness_mm",
                    "curator_quick_over_FEA_ratio",
                    "reference",
                    "closed_form_error_range_pct",
                ),
                ("22.137", "1.2213"),
            ),
            (
                CASE_MENSOURI_RAC,
                repro.sanity_mensouri_rac,
                (
                    "separate_winding_rac_mohm",
                    "separate_winding_loss_w",
                    "interleaved_winding_loss_w",
                    "separate_core_loss_w",
                    "interleaved_core_loss_w",
                    "frequency_hz",
                    "winding_thickness_mm",
                    "winding_width_mm",
                    "central_leg_air_gap_mm",
                    "primary_voltage_rms_v",
                    "load_resistance_ohm",
                    "turns_ratio",
                ),
                ("40.133", "60.000"),
            ),
            (
                CASE_SOUZA,
                repro.sanity_souza_temperature,
                (
                    "ambient_temperature_c",
                    "temperature_c",
                    "curator_rise_above_ambient_k",
                    "input_power_w",
                    "output_power_w",
                    "total_loss_w",
                    "efficiency_pct",
                    "frequency_hz",
                    "duty_cycle_pct",
                    "input_voltage_v",
                    "output_voltage_v",
                ),
                ("88.971",),
            ),
            (
                CASE_MUKHERJEE,
                repro.sanity_mukherjee_loss,
                (
                    "predicted_core_loss_w",
                    "predicted_conduction_loss_w",
                    "frequency_hz",
                    "copper_thickness_oz",
                    "turns_ratio",
                    "core",
                    "loss_model",
                    "converter",
                    "turns",
                    "temperature_c",
                ),
                (),
            ),
        ]
        for case_id, func, fields, forbidden in cases:
            row = self.rows_by_id[case_id]
            for field in fields:
                with self.subTest(case_id=case_id, missing=field):
                    probe = copy.deepcopy(row)
                    probe["conditions"].pop(field)
                    result = func(probe)
                    self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                    self.assertIsNone(result["outputs"])
                    self.assertIsNone(result["comparison_to_source"])
                    expected_key = (
                        "conditions.reference_fea_mohm" if field == "reference" else f"conditions.{field}"
                    )
                    self.assertIn(expected_key, result["missing_inputs"])
                    blob = json.dumps(result, ensure_ascii=False)
                    for token in forbidden:
                        self.assertNotIn(token, blob, f"computed token {token!r} leaked into fallback")

            # Invalid values for one numeric condition disable the sanity result.
            first_numeric = next(f for f in fields if f not in ("reference", "closed_form_error_range_pct"))
            bad_values = (
                (None, float("nan"), -300.0)
                if case_id == CASE_SOUZA
                else (None, float("nan"), -1.0, 0.0)
            )
            for bad in bad_values:
                with self.subTest(case_id=case_id, invalid=f"{first_numeric}={bad!r}"):
                    probe = copy.deepcopy(row)
                    probe["conditions"][first_numeric] = bad
                    result = func(probe)
                    self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
                    self.assertIsNone(result["outputs"])
                    self.assertIn(f"conditions.{first_numeric}", result["missing_inputs"])

            # Source record is untouched by all probes.
            self.assertEqual(row["status"], "CURATED_NOT_REPRODUCED")

    def test_sanity_unit_and_provenance_gates(self) -> None:
        hu = copy.deepcopy(self.rows_by_id[CASE_HU_ANALYTIC])
        hu["unit_si"] = "percent"
        result = repro.sanity_hu2001_analytic(hu)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("unit==%/unit_si==1", result["missing_inputs"])

        hu = copy.deepcopy(self.rows_by_id[CASE_HU_ANALYTIC])
        hu["value_si"] = 0.5
        result = repro.sanity_hu2001_analytic(hu)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("reported_value_si_consistent_with_percent", result["missing_inputs"])

        hu = copy.deepcopy(self.rows_by_id[CASE_HU_ANALYTIC])
        hu["conditions"]["reference"] = "finite-element simulation without a number"
        result = repro.sanity_hu2001_analytic(hu)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("conditions.reference_fea_mohm", result["missing_inputs"])

        mens = copy.deepcopy(self.rows_by_id[CASE_MENSOURI_RAC])
        mens["unit"] = "ohm"
        result = repro.sanity_mensouri_rac(mens)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("unit==mohm/unit_si==ohm", result["missing_inputs"])

        souza = copy.deepcopy(self.rows_by_id[CASE_SOUZA])
        souza["conditions"]["temperature_c"] = 60.0  # disagrees with reported value 65.2
        result = repro.sanity_souza_temperature(souza)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("conditions.temperature_c==value", result["missing_inputs"])

        souza = copy.deepcopy(self.rows_by_id[CASE_SOUZA])
        souza["unit"] = "K"
        result = repro.sanity_souza_temperature(souza)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("unit==degC/unit_si==degC", result["missing_inputs"])

        muk = copy.deepcopy(self.rows_by_id[CASE_MUKHERJEE])
        muk["conditions"]["core"] = "  "
        result = repro.sanity_mukherjee_loss(muk)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("conditions.core", result["missing_inputs"])

        muk = copy.deepcopy(self.rows_by_id[CASE_MUKHERJEE])
        muk["conditions"]["temperature_c"] = 80.0  # null allowed for sanity; finite is not needed
        result = repro.sanity_mukherjee_loss(muk)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertFalse(result["outputs"]["target_quantity_reproduced"])

        hu_probe = copy.deepcopy(self.rows_by_id[CASE_HU_ANALYTIC])
        hu_probe.pop("quote")
        result = repro.sanity_hu2001_analytic(hu_probe)
        self.assertEqual(result["status"], "NOT_REPRODUCIBLE_MISSING_INPUTS")
        self.assertIn("quote", result["missing_inputs"])

    def test_sanity_inconsistent_arithmetic_flags_fail_not_fabricated(self) -> None:
        hu = copy.deepcopy(self.rows_by_id[CASE_HU_ANALYTIC])
        hu["conditions"]["quick_estimate_mohm"] = 1.0
        result = repro.sanity_hu2001_analytic(hu)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertIsNotNone(result["outputs"])
        self.assertIs(result["outputs"]["target_quantity_reproduced"], False)
        self.assertFalse(result["outputs"]["ratio_sanity"]["quick_error_consistent_with_about_statement"])
        self.assertFalse(result["outputs"]["sanity_checks_pass"])

        souza = copy.deepcopy(self.rows_by_id[CASE_SOUZA])
        souza["conditions"]["total_loss_w"] = 12.0
        result = repro.sanity_souza_temperature(souza)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertIsNotNone(result["outputs"])
        self.assertIs(result["outputs"]["target_quantity_reproduced"], False)
        self.assertFalse(result["outputs"]["power_balance_sanity"]["power_balance_consistent_within_rounding"])
        self.assertFalse(result["outputs"]["sanity_checks_pass"])

        souza = copy.deepcopy(self.rows_by_id[CASE_SOUZA])
        souza["conditions"]["efficiency_pct"] = 90.0
        result = repro.sanity_souza_temperature(souza)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertFalse(result["outputs"]["efficiency_sanity"]["efficiency_consistent_within_rounding"])
        self.assertFalse(result["outputs"]["sanity_checks_pass"])
        self.assertIs(result["outputs"]["target_quantity_reproduced"], False)

        muk = copy.deepcopy(self.rows_by_id[CASE_MUKHERJEE])
        muk["conditions"]["predicted_conduction_loss_w"] = 41.0
        result = repro.sanity_mukherjee_loss(muk)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertIsNotNone(result["outputs"])
        self.assertFalse(result["outputs"]["loss_component_sum_sanity"]["sum_matches_reported_total"])
        self.assertFalse(result["outputs"]["sanity_checks_pass"])
        self.assertIs(result["outputs"]["target_quantity_reproduced"], False)

        mens = copy.deepcopy(self.rows_by_id[CASE_MENSOURI_RAC])
        mens["conditions"]["separate_core_loss_w"] = 30.0
        result = repro.sanity_mensouri_rac(mens)
        self.assertEqual(result["status"], "UNIT_SANITY_ONLY")
        self.assertIs(result["outputs"]["target_quantity_reproduced"], False)
        self.assertTrue(
            _rel_close(result["outputs"]["table_iii_arithmetic"]["core_loss_change_pct"], (25.99 - 30.0) / 30.0 * 100.0)
        )

    def test_pure_functions_do_not_mutate_input_records(self) -> None:
        probes = (
            (CASE_SIEMENS, repro.reproduce_siemens_via_barrel),
            (CASE_HU_ANALYTIC, repro.sanity_hu2001_analytic),
            (CASE_MENSOURI_RAC, repro.sanity_mensouri_rac),
            (CASE_SOUZA, repro.sanity_souza_temperature),
            (CASE_MUKHERJEE, repro.sanity_mukherjee_loss),
        )
        for case_id, func in probes:
            with self.subTest(case_id=case_id):
                row = self.rows_by_id[case_id]
                before = copy.deepcopy(row)
                snapshot = json.dumps(row, ensure_ascii=False, sort_keys=True)
                _ = func(row)
                self.assertEqual(json.dumps(row, ensure_ascii=False, sort_keys=True), snapshot)
                self.assertEqual(row, before)

    def test_unknown_case_is_rejected_not_silently_classified(self) -> None:
        probe = copy.deepcopy(self.rows_by_id[CASE_LIN])
        probe["case_id"] = "synthetic_unknown_case_should_not_be_classified"
        with self.assertRaises(KeyError):
            repro.classify_case(probe)
        # A sanity/reproduced case id is not accepted by the classification-only helper either.
        probe = copy.deepcopy(self.rows_by_id[CASE_SIEMENS])
        with self.assertRaises(KeyError):
            repro.classify_case(probe)


class TestReproductionCliAndHashingV017(unittest.TestCase):
    def test_canonical_text_hash_is_cross_platform_lf_normalized(self) -> None:
        rows = _load_jsonl(V016_PATH)
        self.assertEqual(len(rows), 10)
        self.assertEqual(_canonical_sha256(V016_PATH), V016_SHA256)
        self.assertEqual(_canonical_sha256(CORE_LOSS_PATH), CORE_LOSS_SHA256)
        self.assertEqual(repro.canonical_text_sha256(V016_PATH), V016_SHA256)
        self.assertEqual(repro.canonical_text_bytes(V016_PATH), _canonical_text_bytes(V016_PATH))
        self.assertEqual(repro._canonical_text_bytes(V016_PATH), _canonical_text_bytes(V016_PATH))

        sample = (
            json.dumps(rows[0], ensure_ascii=False) + "\n" + json.dumps(rows[1], ensure_ascii=False) + "\n"
        ).encode("utf-8")
        crlf_sample = sample.replace(b"\n", b"\r\n")
        self.assertNotEqual(hashlib.sha256(sample).hexdigest(), hashlib.sha256(crlf_sample).hexdigest())
        with tempfile.TemporaryDirectory(prefix="curated_repro_v017_hash_") as tmp:
            tmp_path = Path(tmp)
            lf_jsonl = tmp_path / "points_lf.jsonl"
            crlf_jsonl = tmp_path / "points_crlf.jsonl"
            lf_jsonl.write_bytes(sample)
            crlf_jsonl.write_bytes(crlf_sample)
            self.assertEqual(repro.canonical_text_bytes(lf_jsonl), sample)
            self.assertEqual(repro.canonical_text_bytes(crlf_jsonl), sample)
            self.assertEqual(repro._canonical_text_bytes(crlf_jsonl), sample)
            self.assertEqual(repro.canonical_text_sha256(lf_jsonl), repro.canonical_text_sha256(crlf_jsonl))
            self.assertEqual(repro._file_info(lf_jsonl), repro._file_info(crlf_jsonl))
            self.assertEqual(repro._file_info(lf_jsonl)["bytes"], len(sample))
            self.assertEqual(repro._file_info(lf_jsonl)["sha256"], hashlib.sha256(sample).hexdigest())
            self.assertEqual(repro._load_jsonl_rows(lf_jsonl), repro._load_jsonl_rows(crlf_jsonl))

            # Same LF normalisation for Markdown / JSON text files.
            lf_md = tmp_path / "doc_lf.md"
            crlf_md = tmp_path / "doc_crlf.md"
            md_bytes = "# 标题\n\nline one\nline two\n".encode("utf-8")
            lf_md.write_bytes(md_bytes)
            crlf_md.write_bytes(md_bytes.replace(b"\n", b"\r\n"))
            self.assertEqual(repro.canonical_text_sha256(lf_md), repro.canonical_text_sha256(crlf_md))

            # Binary suffixes are hashed as-is (no CRLF rewriting).
            lf_bin = tmp_path / "blob_lf.bin"
            crlf_bin = tmp_path / "blob_crlf.bin"
            bin_bytes = b"abc\ndef\n"
            lf_bin.write_bytes(bin_bytes)
            crlf_bin.write_bytes(bin_bytes.replace(b"\n", b"\r\n"))
            self.assertEqual(repro.canonical_text_bytes(lf_bin), bin_bytes)
            self.assertEqual(repro.canonical_text_bytes(crlf_bin), bin_bytes.replace(b"\n", b"\r\n"))
            self.assertNotEqual(repro.canonical_text_sha256(lf_bin), repro.canonical_text_sha256(crlf_bin))

            # Non-finite constants are rejected by the strict JSONL loader.
            bad_jsonl = tmp_path / "bad.jsonl"
            bad_jsonl.write_text('{"x": NaN}\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                repro._load_jsonl_rows(bad_jsonl)

    def test_cli_writes_deterministic_outputs_only_to_temp_dir(self) -> None:
        artifact = json.loads(ARTIFACT_JSON_PATH.read_text(encoding="utf-8"))
        generated_at = artifact["generated_at"]
        tracked = (V016_PATH, CORE_LOSS_PATH, PRIOR_DOC_PATH, ARTIFACT_JSON_PATH, ARTIFACT_MD_PATH)
        before = {
            str(path): (_sha256(path), path.stat().st_size, path.stat().st_mtime_ns) for path in tracked
        }

        with tempfile.TemporaryDirectory(prefix="curated_repro_v017_") as tmp:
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
            self.assertEqual(
                produced,
                ["curated_benchmark_reproduction_v017.json", "curated_benchmark_reproduction_v017.md"],
            )
            self.assertEqual(
                (out_dir / "curated_benchmark_reproduction_v017.json").read_bytes(),
                ARTIFACT_JSON_PATH.read_bytes(),
                "CLI JSON output differs from the committed deterministic artifact",
            )
            self.assertEqual(
                (out_dir / "curated_benchmark_reproduction_v017.md").read_bytes(),
                ARTIFACT_MD_PATH.read_bytes(),
                "CLI Markdown output differs from the committed deterministic artifact",
            )
            summary_line = json.loads(completed.stdout.strip().splitlines()[-1])
            self.assertEqual(summary_line["total_cases"], 10)
            self.assertEqual(summary_line["hardware_status"], "NOT_RELEASED")
            self.assertEqual(
                summary_line["by_status"],
                {"REPRODUCED_L0": 1, "UNIT_SANITY_ONLY": 4, "NOT_REPRODUCIBLE_MISSING_INPUTS": 5},
            )
            self.assertEqual(
                summary_line["by_classification"],
                {"IMMEDIATE_L0": 1, "NEEDS_FEMM": 1, "NEEDS_MAXWELL_3D": 5, "NOT_REPRODUCIBLE_MISSING_INPUTS": 3},
            )

        after = {
            str(path): (_sha256(path), path.stat().st_size, path.stat().st_mtime_ns) for path in tracked
        }
        self.assertEqual(before, after, "CLI run touched a dataset, prior assessment or committed artifact")
        # Datasets still carry the exact hashes documented in the input provenance.
        self.assertEqual(_canonical_sha256(V016_PATH), V016_SHA256)
        self.assertEqual(_canonical_sha256(CORE_LOSS_PATH), CORE_LOSS_SHA256)
        # Raw bytes are still LF-normalised already (no CRLF drift on disk).
        self.assertEqual(V016_PATH.read_bytes(), _canonical_text_bytes(V016_PATH))
        self.assertEqual(CORE_LOSS_PATH.read_bytes(), _canonical_text_bytes(CORE_LOSS_PATH))


if __name__ == "__main__":
    unittest.main()
