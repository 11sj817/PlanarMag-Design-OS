"""Tests for the Studio V1 benchmark pack, comparison matrix and 6 kW sensitivity.

All tests are offline and read-only with respect to the repository: no
network, no solver, no RPC, no Zotero access, and no repository file is
written.  The only write test uses a temporary directory as a fake project
root (``write_benchmark_csv`` under ``<tmp>/artifacts/v1_studio``); rejected
export paths are verified not to create anything.

Input-file SHA-256 hashes are recorded before and after the read APIs to prove
the inputs are unchanged.
"""

from __future__ import annotations

import ast
import builtins
import csv
import hashlib
import inspect
import json
import math
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from planarmag.analytical.eddy import slab_ac_resistance_factor
from planarmag.studio import benchmarks as bm

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "studio" / "benchmarks.py"

T18_DIR = ROOT / "artifacts" / "runs" / "PM020-OC20-20261229" / "tasks" / "T18"
T18_RESULT = T18_DIR / "result.json"
T18_CSV = T18_DIR / "shindo2025_via_resistance_4x2.csv"
T18_FIG17 = T18_DIR / "shindo2025_fig17_layer_loss.csv"
T18_FIG21 = T18_DIR / "shindo2025_fig21_secondary_currents.csv"
T19_DIR = ROOT / "artifacts" / "runs" / "PM020-OC20-20261229" / "tasks" / "T19"
T19_RESULT = T19_DIR / "result.json"
T19_FACTS = T19_DIR / "paper_facts.csv"
MATRIX6K_DIR = ROOT / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "matrix6k"
MATRIX6K_RECALC = MATRIX6K_DIR / "recalculation.json"
MATRIX6K_DIFFERENCE = MATRIX6K_DIR / "difference.csv"
MATRIX6K_SR = MATRIX6K_DIR / "SR_615k.json"
MATRIX6K_CUTS = MATRIX6K_DIR / "candidate" / "cuts.csv"
CATALOG = ROOT / "databases" / "literature" / "catalog.jsonl"
CURATED_V014 = ROOT / "datasets" / "literature" / "curated_benchmark_points_v014.jsonl"
CURATED_V018_MD = ROOT / "docs" / "research" / "curated_benchmarks_v018.md"
PM020_SUMMARY = ROOT / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "summary.json"
PM020_WINDING = ROOT / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "winding.json"
FEMM_MULTILAYER = ROOT / "artifacts" / "validation" / "dowell_vs_femm_multilayer_v016.json"
MAXWELL_V16 = ROOT / "artifacts" / "validation" / "maxwell_via_validation_v016_summary.json"

INPUT_FILES = [
    T18_RESULT,
    T18_CSV,
    T18_FIG17,
    T18_FIG21,
    T19_RESULT,
    T19_FACTS,
    MATRIX6K_RECALC,
    MATRIX6K_DIFFERENCE,
    MATRIX6K_SR,
    MATRIX6K_CUTS,
    MATRIX6K_DIR / "candidate" / "pcb.json",
    MATRIX6K_DIR / "candidate" / "pcb.conv",
    CATALOG,
    CURATED_V014,
    CURATED_V018_MD,
    PM020_SUMMARY,
    PM020_WINDING,
    FEMM_MULTILAYER,
    MAXWELL_V16,
]


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _hashes(paths: list[Path]) -> dict[str, str | None]:
    return {str(p): _sha256(p) for p in paths}


def _assert_json_roundtrip(test: unittest.TestCase, obj: object) -> str:
    text = json.dumps(obj, ensure_ascii=False, allow_nan=False)
    test.assertEqual(json.loads(text), obj)
    return text


class BenchmarkPackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pack = bm.get_benchmark_pack()
        cls.by_id = cls.pack["benchmarks_by_id"]

    def test_pack_contains_five_benchmarks_with_required_fields(self):
        pack = self.pack
        self.assertEqual(pack["count"], 5)
        self.assertEqual(len(pack["benchmarks"]), 5)
        self.assertEqual(tuple(pack["benchmark_ids"]), bm.BENCHMARK_IDS)
        self.assertEqual(pack["hardware"], "NOT_RELEASED")
        self.assertFalse(pack["new_solver_run"])
        self.assertFalse(pack["network_used"])
        self.assertFalse(pack["zotero_write"])
        self.assertEqual(set(pack["benchmarks_by_id"]), set(bm.BENCHMARK_IDS))
        for bid in bm.BENCHMARK_IDS:
            b = self.by_id[bid]
            self.assertEqual(b["hardware"], "NOT_RELEASED")
            self.assertIn(b["reproduction_status"], bm.REPRODUCTION_STATUSES)
            for key in (
                "source",
                "local_availability",
                "paper_facts",
                "key_values",
                "scope_conflicts",
                "missing_materials",
                "evidence_paths",
                "reproduction_status_reason",
                "data_sources",
            ):
                self.assertIn(key, b, f"{bid} missing {key}")
            self.assertTrue(b["source"].get("title"))
            self.assertTrue(b["missing_materials"], f"{bid} must list missing materials")
            self.assertTrue(b["evidence_paths"], f"{bid} must list evidence paths")
            for p in b["evidence_paths"]:
                self.assertIsInstance(p, str)
                self.assertNotIn(":\\", p, "no absolute host paths in evidence_paths")
            self.assertNotEqual(b["reproduction_status"], "VERIFIED")
        _assert_json_roundtrip(self, pack)

    def test_statuses_honest_and_nothing_faked_verified(self):
        pack = self.pack
        statuses = {bid: self.by_id[bid]["reproduction_status"] for bid in bm.BENCHMARK_IDS}
        self.assertEqual(
            statuses,
            {
                "shindo2025_via_placement": "UNVERIFIED",
                "prakash2026_6kw_llc": "UNVERIFIED",
                "ranjram2019_planar_magnetic_terminations": "NOT_ATTEMPTED",
                "prakash2023_tpel_termination_optimization": "UNAVAILABLE",
                "innoscience_db055_12kw": "NOT_ATTEMPTED",
            },
        )
        self.assertEqual(pack["summary"]["verified_reproduction_count"], 0)
        self.assertEqual(
            pack["summary"]["by_reproduction_status"],
            {"VERIFIED": 0, "SOLVED_UNVERIFIED": 0, "UNVERIFIED": 2, "NOT_ATTEMPTED": 2, "UNAVAILABLE": 1},
        )
        # Paper-fact audit statuses may be VERIFIED only inside T18/T19 scope, never as reproduction status.
        sh = self.by_id["shindo2025_via_placement"]
        six = self.by_id["prakash2026_6kw_llc"]
        self.assertIn("EXTRACTION", sh["paper_fact_status"])
        self.assertIn("AUDIT", six["paper_fact_status"])
        self.assertEqual(sh["reproduction_status"], "UNVERIFIED")
        self.assertEqual(six["reproduction_status"], "UNVERIFIED")

    def test_shindo_matches_t18_files(self):
        sh = self.by_id["shindo2025_via_placement"]
        kv = sh["key_values"]
        self.assertEqual(kv["resistance_table_4x2_count"], 8)
        self.assertEqual(kv["ideal_reference_mohm"], 502.0)
        self.assertEqual(kv["single_pcb_R_s_mohm"], 251.0)
        rows = {r["prototype"]: r for r in kv["resistance_table_4x2"]}
        self.assertEqual(set(rows), {f"Prototype{i}" for i in range(1, 9)})
        # d=0.125 reported additional; d=1.0 derived-only and flagged.
        d0125 = [r for r in rows.values() if math.isclose(r["spacing_mm"], 0.125)]
        d10 = [r for r in rows.values() if math.isclose(r["spacing_mm"], 1.0)]
        self.assertEqual(len(d0125), 4)
        self.assertEqual(len(d10), 4)
        self.assertEqual({r["additional_resistance_reported_mohm"] for r in d0125}, {140.0, 124.0, 113.0, 100.0})
        self.assertEqual({r["derived_additional_estimate_mohm"] for r in d10}, {100.0, 92.0, 90.0, 87.0})
        for r in d0125:
            self.assertFalse(r["additional_is_derived_estimate"])
            self.assertTrue(r["additional_reported_available"])
            self.assertEqual(r["additional_estimate_flag"], "REPORTED_FIG15")
            self.assertIsNone(r["derived_additional_estimate_mohm"])
        for r in d10:
            self.assertTrue(r["additional_is_derived_estimate"])
            self.assertFalse(r["additional_reported_available"])
            self.assertIsNone(r["additional_resistance_reported_mohm"])
            self.assertEqual(r["additional_estimate_flag"], "DERIVED_ESTIMATE_ASSUMES_RI_502_NOT_REPORTED")
            self.assertTrue(r["derived_additional_is_estimate"])
            self.assertAlmostEqual(r["total_minus_ideal_mohm"], r["total_resistance_mohm"] - 502.0, places=6)
        # Derivation caveat explicitly present.
        self.assertIn("derived", kv["d_1_0_additional_caveat"].lower())
        self.assertIn("502", kv["d_1_0_additional_caveat"])

        if not (T18_CSV.is_file() and T18_RESULT.is_file()):
            self.skipTest("T18 files absent; pack snapshot already asserted")
        # Pack loaded real files, not snapshots.
        ds = sh["data_sources"]["T18"]
        self.assertTrue(ds["resistance_csv"]["loaded"])
        self.assertFalse(ds["resistance_csv"]["used_snapshot"])
        self.assertEqual(ds["resistance_csv"]["sha256"], _sha256(T18_CSV))
        raw_rows = _read_csv(T18_CSV)
        self.assertEqual(len(raw_rows), 8)
        for raw in raw_rows:
            r = rows[raw["prototype"]]
            self.assertEqual(r["placement"], raw["placement"])
            self.assertAlmostEqual(r["spacing_mm"], float(raw["spacing_mm"]), places=9)
            self.assertAlmostEqual(r["total_resistance_mohm"], float(raw["total_resistance_mohm"]), places=6)
            self.assertAlmostEqual(r["total_uncertainty_mohm"], float(raw["total_uncertainty_mohm"]), places=6)
            self.assertEqual(r["total_value_origin"], raw["total_value_origin"])
            self.assertAlmostEqual(r["ideal_reference_mohm"], float(raw["ideal_reference_mohm"]), places=6)
            self.assertAlmostEqual(r["total_minus_ideal_mohm"], float(raw["total_minus_ideal_mohm"]), places=6)
            rep = raw["additional_resistance_reported_mohm"].strip()
            if rep:
                self.assertAlmostEqual(r["additional_resistance_reported_mohm"], float(rep), places=6)
                self.assertAlmostEqual(r["additional_uncertainty_mohm"], float(raw["additional_uncertainty_mohm"]), places=6)
                self.assertFalse(r["additional_is_derived_estimate"])
            else:
                self.assertIsNone(r["additional_resistance_reported_mohm"])
                self.assertTrue(r["additional_is_derived_estimate"])
                self.assertAlmostEqual(r["derived_additional_estimate_mohm"], float(raw["total_minus_ideal_mohm"]), places=6)
                self.assertAlmostEqual(r["derived_uncertainty_mohm"], float(raw["derived_uncertainty_mohm"]), places=6)
        # Fig 17 summary matches CSV aggregation.
        if T18_FIG17.is_file():
            agg: dict[str, dict[str, float]] = {}
            for raw in _read_csv(T18_FIG17):
                p = raw["prototype"]
                w = float(raw["copper_loss_w"])
                b = agg.setdefault(p, {"layers": 0.0, "pin": 0.0})
                if raw["loss_group"].lower() == "connection pin":
                    b["pin"] += w
                else:
                    b["layers"] += w
            summary = kv["fig17_layer_loss"]["summary_by_prototype"]
            self.assertEqual(set(summary), set(agg))
            for p, b in agg.items():
                total = b["layers"] + b["pin"]
                self.assertAlmostEqual(summary[p]["layers_1_8_sum_w"], b["layers"], places=5)
                self.assertAlmostEqual(summary[p]["connection_pin_w"], b["pin"], places=5)
                self.assertAlmostEqual(summary[p]["total_copper_loss_w"], total, places=5)
                self.assertAlmostEqual(summary[p]["connection_pin_share_pct"], b["pin"] / total * 100.0, places=2)
        # Fig 21 matches CSV labels.
        if T18_FIG21.is_file():
            raw21 = {r["prototype"]: r for r in _read_csv(T18_FIG21)}
            pack21 = {r["prototype"]: r for r in kv["fig21_secondary_currents"]["rows"]}
            self.assertEqual(set(raw21), set(pack21))
            for p, raw in raw21.items():
                self.assertAlmostEqual(pack21[p]["A1_a"], float(raw["winding_A1_current_a"]), places=6)
                self.assertAlmostEqual(pack21[p]["A2_a"], float(raw["winding_A2_current_a"]), places=6)
        # T18 result.json consistency for d=1.0 derived rows and Task status.
        t18 = _read_json(T18_RESULT)
        self.assertEqual(t18["status"], "VERIFIED")
        template_derived = {r["prototype"]: r["derived_value_mohm"] for r in t18["template_rows"] if r["row_id"].endswith("_additional") and r["spacing_mm"] == 1.0}
        self.assertEqual(template_derived, {"Prototype5": 100.0, "Prototype6": 92.0, "Prototype7": 90.0, "Prototype8": 87.0})

    def test_sixkw_matches_t19_and_matrix6k(self):
        six = self.by_id["prakash2026_6kw_llc"]
        kv = six["key_values"]
        lm = kv["Lm_uH"]
        lr = kv["Lr_nH"]
        losses = kv["losses_W"]
        layers = kv["layer_currents"]
        eff = kv["efficiency_pct"]
        # Core distinctions always present.
        self.assertEqual(lm["design_choice_p5_uH"], 25.0)
        self.assertFalse(lm["design_choice_is_reproduction_target"])
        self.assertEqual(lm["measured_per_transformer_p7_uH"], 13.0)
        self.assertEqual(lr["body_text_p7_measured_nH"], 85.0)
        self.assertEqual(lr["table_II_p7_table_nH"], 70.0)
        self.assertTrue(lr["conflict_open"])
        self.assertEqual(losses["paper_secondary_winding_simulation_total_100C_W"], 12.2)
        self.assertEqual(losses["paper_sr_termination_simulation_total_100C_W_approx"], 18.0)
        self.assertIn("whole converter", losses["paper_secondary_scope"].lower())
        self.assertIn("both transformers", losses["paper_secondary_scope"].lower())
        self.assertIn("NOT_DIRECTLY_COMPARABLE", losses["local_vs_paper_12p2W_comparability"])
        self.assertEqual(eff["paper_measured_peak_pct"], 98.75)
        self.assertEqual(eff["paper_measured_full_load_pct"], 97.8)
        self.assertAlmostEqual(layers["paper_outer_share_pct"], 48.07692307692308, places=9)
        self.assertGreater(layers["local_T1_outer_share_pct"], 50.0)
        self.assertGreater(layers["local_T2_outer_share_pct"], 50.0)
        self.assertIn("INNER", layers["pattern"])
        self.assertIn("OUTER", layers["pattern"])
        self.assertIn("uniform amplitude", layers["pattern"].lower())
        self.assertIn("NOT_DEFINED", layers["paper_amplitude_definition"])
        ids = {c["id"] for c in six["scope_conflicts"]}
        self.assertTrue({"C1", "C2", "C3", "C4", "C5", "C6"}.issubset(ids))
        c1 = next(c for c in six["scope_conflicts"] if c["id"] == "C1")
        self.assertIn("85", c1["issue"])
        self.assertIn("70", c1["issue"])
        c4 = next(c for c in six["scope_conflicts"] if c["id"] == "C4")
        self.assertIn("difference.csv", c4["issue"])
        self.assertIn("per-transformer", c4["issue"].lower())
        self.assertIn("difference.csv row 7", losses["difference_csv_row7_scope_flag"])

        if not (T19_RESULT.is_file() and MATRIX6K_RECALC.is_file()):
            self.skipTest("T19 or matrix6k files absent; snapshot already asserted")
        t19 = _read_json(T19_RESULT)
        rec = _read_json(MATRIX6K_RECALC)
        self.assertEqual(t19["benchmark_reproduction_status"], "UNVERIFIED")
        self.assertFalse(t19["baseline"]["solver_rerun"])
        ds = six["data_sources"]
        self.assertTrue(ds["T19"]["result_json"]["loaded"])
        self.assertFalse(ds["T19"]["result_json"]["used_snapshot"])
        self.assertEqual(ds["T19"]["result_json"]["sha256"], _sha256(T19_RESULT))
        self.assertTrue(ds["matrix6k"]["recalculation_json"]["loaded"])
        self.assertEqual(ds["matrix6k"]["recalculation_json"]["sha256"], _sha256(MATRIX6K_RECALC))
        offline = t19["recalculated_offline"]
        self.assertEqual(lm["local_4M_open_uH"], rec["lm_4M_uH"])
        self.assertEqual(lm["local_4M_open_uH"], offline["lm_4M_open_uH"])
        self.assertEqual(lr["local_Lsc_shorted_secondaries_proxy_nH"], rec["Lsc_nH"])
        self.assertEqual(lr["local_Lsc_shorted_secondaries_proxy_nH"], offline["Lsc_shorted_secondaries_nH"])
        for a, b in zip(lr["local_Ln_proxy_4M_over_Lsc"], offline["implied_local_Ln_4M_over_Lsc"]):
            self.assertAlmostEqual(a, b, places=9)
        for a, b in zip(lm["local_vs_13uH_measured_pct"], offline["lm_4M_vs_13uH_pct"]):
            self.assertAlmostEqual(a, b, places=9)
        for a, b in zip(lm["local_vs_25uH_design_choice_pct"], offline["lm_4M_vs_25uH_pct"]):
            self.assertAlmostEqual(a, b, places=9)
        for a, b in zip(lr["local_vs_70nH_table_II_pct"], offline["Lsc_vs_70nH_pct"]):
            self.assertAlmostEqual(a, b, places=9)
        for a, b in zip(lr["local_vs_85nH_body_pct"], offline["Lsc_vs_85nH_pct"]):
            self.assertAlmostEqual(a, b, places=9)
        self.assertAlmostEqual(lr["ratio_13uH_over_85nH"], 152.94117647058823, places=9)
        self.assertAlmostEqual(lr["ratio_13uH_over_70nH"], 185.71428571428572, places=9)
        self.assertAlmostEqual(lm["local_4M_open_mean_uH"], sum(rec["lm_4M_uH"]) / 2.0, places=12)
        self.assertAlmostEqual(losses["local_total_copper_W"], rec["Pcu_W"], places=9)
        self.assertAlmostEqual(losses["local_secondary_total_W"], sum(rec["volume_w"][1::2]), places=9)
        self.assertAlmostEqual(losses["local_secondary_total_W"], offline["secondary_total_copper_W"], places=9)
        self.assertAlmostEqual(losses["local_T1_secondary_W"], rec["volume_w"][1], places=9)
        self.assertAlmostEqual(losses["local_T2_secondary_W"], rec["volume_w"][3], places=9)
        self.assertAlmostEqual(
            losses["informational_ratio_secondary_total_over_paper_12p2"],
            offline["local_secondary_total_over_paper_12p2"],
            places=9,
        )
        self.assertAlmostEqual(layers["local_T1_outer_share_pct"], offline["secondary_layer_peaks_A"]["T1"]["outer_fraction_pct"], places=9)
        self.assertAlmostEqual(layers["local_T2_outer_share_pct"], offline["secondary_layer_peaks_A"]["T2"]["outer_fraction_pct"], places=9)
        self.assertAlmostEqual(layers["local_T1_outer_share_pct"], offline["paper_layer_outer_fraction_pct"] + offline["secondary_layer_peaks_A"]["T1"]["outer_minus_paper_pp"], places=9)
        for k in ("S1", "S2", "S3", "S4"):
            self.assertAlmostEqual(layers["local_T1_peaks_A"][k], offline["secondary_layer_peaks_A"]["T1"][k], places=9)
            self.assertAlmostEqual(layers["local_T2_peaks_A"][k], offline["secondary_layer_peaks_A"]["T2"][k], places=9)
        # Local assumptions from recalculation.json.
        ass = kv["local_model_assumptions"]
        self.assertAlmostEqual(ass["gap_mm"], rec["assumptions"]["gap_mm"], places=9)
        self.assertAlmostEqual(ass["core_mu_r"], rec["assumptions"]["mu_r"], places=9)
        self.assertAlmostEqual(ass["copper_sigma_S_per_m"], rec["assumptions"]["sigma_s_m"], places=3)
        self.assertAlmostEqual(ass["copper_t_mm"], rec["assumptions"]["t_mm"], places=9)
        self.assertEqual(ass["sequence_per_cell"], rec["graph_per_cell"]["sequence"])
        self.assertAlmostEqual(losses["sr_last_cycle_replay"]["output_w"], offline["sr_last_cycle_replay"]["output_W"], places=6)
        self.assertAlmostEqual(losses["sr_last_cycle_replay"]["output_v"], offline["sr_last_cycle_replay"]["output_V"], places=6)
        self.assertAlmostEqual(losses["sr_last_cycle_replay"]["Pcu_fundamental_matrix_W"], offline["sr_last_cycle_replay"]["Pcu_fundamental_matrix_W"], places=6)
        if MATRIX6K_SR.is_file():
            sr_file = _read_json(MATRIX6K_SR)
            self.assertAlmostEqual(losses["sr_last_cycle_replay"]["output_w"], sr_file["output_w"], places=6)
            self.assertEqual(losses["sr_last_cycle_replay"]["samples"], sr_file["samples"])
        # Facts from T19 result carry key numbers.
        facts = {f.get("fact_id"): f for f in six["paper_facts"] if f.get("fact_id")}
        self.assertIn("F12", facts)
        self.assertIn("13", str(facts["F13"]["value"]))
        self.assertIn("12.2", str(facts["F26"]["value"]))
        self.assertEqual(facts["F33"]["value"], "97.8")
        # difference.csv row 7 really is the per-transformer-vs-total row; pack flags it read-only.
        if MATRIX6K_DIFFERENCE.is_file():
            diff_rows = _read_csv(MATRIX6K_DIFFERENCE)
            self.assertEqual(len(diff_rows), 8)
            loss_row = next(r for r in diff_rows if r["quantity"] == "secondary loss")
            self.assertIn("16.1911", loss_row["local"])
            self.assertEqual(loss_row["paper"], "12.2 W")
            self.assertIn("per-transformer", c4["issue"].lower())

    def test_other_benchmarks_honest_availability_and_facts(self):
        ran = self.by_id["ranjram2019_planar_magnetic_terminations"]
        rk = ran["key_values"]
        self.assertEqual(rk["via_array_isolated_1x5"]["FR_Rac_over_Rdc"], 1.38)
        self.assertEqual(rk["via_array_isolated_1x5"]["effective_vias_Ne"], 3.6)
        self.assertEqual(rk["via_pair_termination"]["edge_FR"], 2.1)
        self.assertEqual(rk["via_pair_termination"]["broadside_FR"], 1.61)
        self.assertEqual(rk["via_array_isolated_1x5"]["source_kind"], "PAPER_SIMULATION")
        self.assertEqual(rk["curated_points_status"], "CURATED_NOT_REPRODUCED")
        self.assertNotEqual(ran["reproduction_status"], "VERIFIED")

        p23 = self.by_id["prakash2023_tpel_termination_optimization"]
        self.assertEqual(p23["reproduction_status"], "UNAVAILABLE")
        self.assertEqual(p23["key_values"]["verified_numeric_values"], [])
        self.assertFalse(p23["local_availability"]["catalog_fulltext_available"])
        self.assertEqual(p23["local_availability"]["catalog_attachments"], [])
        self.assertFalse(p23["paper_facts"])
        self.assertTrue(any("NOT available locally" in m for m in p23["missing_materials"]))
        self.assertTrue(any("AB67DL37" in m for m in p23["missing_materials"]))

        db = self.by_id["innoscience_db055_12kw"]
        self.assertEqual(db["reproduction_status"], "NOT_ATTEMPTED")
        dk = db["key_values"]
        self.assertIsNone(dk["transformer_level"])
        conv = dk["converter_level"]
        self.assertEqual(conv["input_voltage_v"], 800)
        self.assertEqual(conv["rated_power_kw"], 12.0)
        self.assertEqual(conv["peak_efficiency_pct_at_50pct_load"], 98.63)
        self.assertEqual(conv["full_load_efficiency_pct"], 98.18)
        self.assertEqual(conv["bom_transformers"], "T_6KW transformer x2")
        self.assertEqual(db["source"]["doi"], None)
        self.assertFalse(db["source"]["peer_reviewed"])
        self.assertFalse(db["local_availability"]["related_teardown_article"]["used"])

    def test_ranjram_matches_curated_v014(self):
        ran = self.by_id["ranjram2019_planar_magnetic_terminations"]
        if not CURATED_V014.is_file():
            self.skipTest("curated v014 absent")
        rows = {}
        for line in CURATED_V014.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("zotero_key") == "BQ8SJ58K":
                rows[row["case_id"]] = row
        self.assertEqual(len(rows), 2)
        rk = ran["key_values"]
        iso = rows["ranjram2019_via_array_1x5_isolation_fr_1p38"]
        pair = rows["ranjram2019_via_termination_pair_edge_fr_2p1"]
        self.assertEqual(rk["via_array_isolated_1x5"]["FR_Rac_over_Rdc"], iso["value"])
        self.assertEqual(rk["via_pair_termination"]["edge_FR"], pair["value"])
        self.assertEqual(rk["via_pair_termination"]["broadside_FR"], pair["conditions"]["broadside_configuration_FR"])
        self.assertEqual(rk["via_array_isolated_1x5"]["curated_status"], iso["status"])
        self.assertEqual(rk["via_pair_termination"]["curated_status"], pair["status"])
        self.assertEqual(iso["source_kind"], "PAPER_SIMULATION")
        self.assertEqual(pair["source_kind"], "PAPER_SIMULATION")
        self.assertEqual(ran["key_values"]["curated_points_source"], "file")
        self.assertEqual(ran["data_sources"]["catalog"]["sha256"], _sha256(CATALOG))

    def test_db055_doc_and_catalog_consistency(self):
        db = self.by_id["innoscience_db055_12kw"]
        if not CATALOG.is_file():
            self.skipTest("catalog absent")
        self.assertEqual(db["data_sources"]["catalog"]["sha256"], _sha256(CATALOG))
        self.assertIn("T33P6IHK", CATALOG.read_text(encoding="utf-8"))
        if CURATED_V018_MD.is_file():
            doc = db["local_availability"]["curated_doc"]
            self.assertTrue(doc["exists"])
            self.assertTrue(doc["facts_consistent_with_doc_line"])
            lines = CURATED_V018_MD.read_text(encoding="utf-8").splitlines()
            self.assertIn("T33P6IHK", lines[doc["line"] - 1])
            self.assertIn("98.63", lines[doc["line"] - 1])
            self.assertIn("98.18", lines[doc["line"] - 1])
        else:
            self.skipTest("curated v018 doc absent")

    def test_pack_graceful_when_all_inputs_missing(self):
        with tempfile.TemporaryDirectory() as td:
            pack = bm.get_benchmark_pack(root=td)
            self.assertEqual(pack["count"], 5)
            self.assertEqual(pack["hardware"], "NOT_RELEASED")
            self.assertEqual(pack["summary"]["verified_reproduction_count"], 0)
            self.assertTrue(pack["missing_files"])
            self.assertTrue(pack["warnings"])
            self.assertEqual(
                pack["summary"]["by_reproduction_status"],
                {"VERIFIED": 0, "SOLVED_UNVERIFIED": 0, "UNVERIFIED": 2, "NOT_ATTEMPTED": 2, "UNAVAILABLE": 1},
            )
            sh = pack["benchmarks_by_id"]["shindo2025_via_placement"]
            self.assertTrue(sh["data_sources"]["T18"]["resistance_csv"]["used_snapshot"])
            self.assertEqual(len(sh["key_values"]["resistance_table_4x2"]), 8)
            self.assertEqual(sh["key_values"]["resistance_table_4x2"][1]["derived_additional_estimate_mohm"], 100.0)
            six = pack["benchmarks_by_id"]["prakash2026_6kw_llc"]
            self.assertTrue(six["data_sources"]["matrix6k"]["recalculation_json"]["used_snapshot"])
            self.assertEqual(six["key_values"]["Lm_uH"]["local_4M_open_uH"], [13.061084386771718, 13.06168894585477])
            self.assertEqual(pack["benchmarks_by_id"]["prakash2023_tpel_termination_optimization"]["reproduction_status"], "UNAVAILABLE")
            _assert_json_roundtrip(self, pack)


class ComparisonMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.matrix = bm.build_comparison_matrix()
        cls.groups = {g["group_id"]: g for g in cls.matrix["groups"]}

    def _group_with_prefix(self, prefix: str) -> list[dict]:
        return [g for gid, g in self.groups.items() if gid.startswith(prefix)]

    def test_structure_every_group_has_exactly_five_source_types(self):
        m = self.matrix
        self.assertEqual(m["hardware"], "NOT_RELEASED")
        self.assertFalse(m["new_solver_run"])
        self.assertEqual(tuple(m["source_types"]), bm.SOURCE_TYPES)
        self.assertEqual(m["group_count"], len(m["groups"]))
        self.assertEqual(m["row_count"], len(m["rows"]))
        self.assertEqual(m["row_count"], m["group_count"] * 5)
        seen = set()
        for g in m["groups"]:
            self.assertEqual(tuple(g["sources"].keys()), bm.SOURCE_TYPES)
            for st in bm.SOURCE_TYPES:
                e = g["sources"][st]
                self.assertEqual(e["source_type"], st)
                self.assertEqual(e["tier"], bm.SOURCE_TIER[st])
                for key in ("available", "status", "value", "unit", "comparability", "difference_pct", "evidence", "notes"):
                    self.assertIn(key, e)
                if not e["available"]:
                    self.assertIsNone(e["value"])
                    self.assertIsNone(e["difference_pct"])
                if "NON_COMPARABLE" in e["comparability"]:
                    self.assertIsNone(e["difference_pct"], f"non-comparable entry must not expose difference_pct: {g['group_id']}::{st}")
                seen.add(st)
        self.assertEqual(seen, set(bm.SOURCE_TYPES))
        for g in m["groups"]:
            self.assertTrue(g["conditions"])
            self.assertTrue(g["metric"])
        _assert_json_roundtrip(self, m)

    def test_matrix_contains_expected_benchmarks_and_local_columns(self):
        bids = {g["benchmark_id"] for g in self.matrix["groups"]}
        for bid in (
            "shindo2025_via_placement",
            "prakash2026_6kw_llc",
            "ranjram2019_planar_magnetic_terminations",
            "prakash2023_tpel_termination_optimization",
            "innoscience_db055_12kw",
            "pm020_maxwell_2via_coupon",
            "pm020_spps_4layer",
            "pm020_femm_multilayer_4layer_foil",
            "pm020_foil_5x0.5mm_crosscheck",
        ):
            self.assertIn(bid, bids)
        self.assertEqual(len(self._group_with_prefix("foil_5x0.5mm_ac_")), 4)

    def test_shindo_matrix_group_values_and_derived_flags(self):
        g = self.groups["shindo2025_via_resistance_4x2"]
        pe = g["sources"]["paper_experiment"]
        self.assertTrue(pe["available"])
        self.assertEqual(len(pe["values"]), 8)
        d10 = [r for r in pe["values"] if r["spacing_mm"] == 1.0]
        self.assertTrue(all(r["additional_is_derived_estimate"] for r in d10))
        self.assertEqual([r["derived_additional_estimate_mohm"] for r in d10], [100.0, 92.0, 90.0, 87.0])
        th = g["sources"]["theory"]
        self.assertTrue(th["available"])
        self.assertEqual(th["status"], "ARITHMETIC_IDENTITY_ONLY")
        self.assertTrue(th["values"]["all_rounded_totals_match"])
        self.assertIsNone(g["sources"]["femm"]["value"])
        self.assertEqual(g["sources"]["femm"]["status"], "NOT_AVAILABLE")
        mx = g["sources"]["maxwell"]
        self.assertTrue(mx["available"])
        self.assertIn("NON_COMPARABLE", mx["comparability"])
        self.assertIsNone(mx["difference_pct"])
        self.assertIn("R_dc_0Hz_fine_mohm", mx["values"])
        ps = g["sources"]["paper_simulation"]
        self.assertIn("NON_COMPARABLE", ps["comparability"])
        self.assertIsNone(ps["difference_pct"])
        self.assertIn("fig17_total_copper_loss_mW_at_1Arms", ps["values"])
        self.assertEqual(ps["values"]["jmag_frequency"], "NOT_STATED")

    def test_sixkw_matrix_groups_expose_conflicts_and_non_comparable_scope(self):
        # Lm
        g = self.groups["prakash2026_6kw_Lm_per_transformer"]
        mx = g["sources"]["maxwell"]
        self.assertTrue(mx["available"])
        self.assertEqual(mx["status"], "SOLVED_UNVERIFIED_PROXY")
        self.assertAlmostEqual(mx["difference_pct"], 0.47220512548649457, places=9)
        self.assertEqual(mx["difference_detail"]["per_transformer_vs_13uH_pct"], [0.46987989824398385, 0.4745303527290053])
        self.assertEqual(mx["difference_detail"]["per_transformer_vs_25uH_design_choice_pct"], [-47.75566245291313, -47.75324421658092])
        pe = g["sources"]["paper_experiment"]
        self.assertEqual(pe["value"], 13.0)
        self.assertEqual(pe["values"]["design_choice_p5_uH"], 25.0)
        self.assertFalse(pe["values"]["design_choice_is_reproduction_target"])
        self.assertEqual(g["sources"]["paper_simulation"]["status"], "NOT_REPORTED")
        self.assertFalse(g["sources"]["theory"]["available"])
        self.assertFalse(g["sources"]["femm"]["available"])
        # Lr
        g = self.groups["prakash2026_6kw_Lr_or_Lsc_per_transformer"]
        mx = g["sources"]["maxwell"]
        self.assertIsNone(mx["difference_pct"])
        self.assertEqual(mx["comparability"], "PROXY_ONLY_SOURCE_CONFLICT_OPEN")
        self.assertEqual(mx["difference_detail"]["vs_70nH_tableII_pct"], [11.005977475304535, 11.138285796191019])
        self.assertEqual(mx["difference_detail"]["vs_85nH_body_pct"], [-8.583312667396264, -8.474352873725044])
        pe = g["sources"]["paper_experiment"]
        self.assertEqual(pe["values"]["body_text_p7_nH"], 85.0)
        self.assertEqual(pe["values"]["table_II_p7_nH"], 70.0)
        self.assertIn("CONFLICT", pe["status"])
        # Secondary winding loss
        g = self.groups["prakash2026_6kw_secondary_winding_loss_100C"]
        ps = g["sources"]["paper_simulation"]
        self.assertEqual(ps["value"], 12.2)
        self.assertEqual(ps["values"]["total_secondary_winding_loss_W"], 12.2)
        mx = g["sources"]["maxwell"]
        self.assertTrue(mx["available"])
        self.assertIn("NON_COMPARABLE", mx["comparability"])
        self.assertIsNone(mx["difference_pct"])
        self.assertAlmostEqual(mx["value"], 32.36309031604923, places=9)
        self.assertFalse(mx["difference_detail"]["is_error_pct"])
        self.assertAlmostEqual(mx["difference_detail"]["informational_ratio_secondary_total_over_12p2"], 2.652712320987642, places=9)
        self.assertFalse(g["sources"]["paper_experiment"]["available"])
        # SR termination
        g = self.groups["prakash2026_6kw_sr_termination_loss_100C"]
        self.assertEqual(g["sources"]["paper_simulation"]["value"], 18.0)
        self.assertFalse(g["sources"]["maxwell"]["available"])
        self.assertFalse(g["sources"]["femm"]["available"])
        # Layer outer share
        g = self.groups["prakash2026_6kw_secondary_layer_outer_share"]
        self.assertAlmostEqual(g["sources"]["paper_simulation"]["value"], 48.07692307692308, places=9)
        mx = g["sources"]["maxwell"]
        self.assertEqual(mx["comparability"], "PATTERN_MISMATCH_NOT_FIXABLE_BY_COMMON_SCALE")
        self.assertAlmostEqual(mx["difference_detail"]["T1_minus_paper_pp"], 4.748008680091587, places=9)
        self.assertAlmostEqual(mx["difference_detail"]["T2_minus_paper_pp"], 4.794875067697724, places=9)
        self.assertAlmostEqual(mx["difference_pct"], 9.924599097700883, places=6)
        self.assertIsNone(g["sources"]["paper_experiment"]["value"])
        # Efficiency
        g = self.groups["prakash2026_6kw_full_load_efficiency"]
        pe = g["sources"]["paper_experiment"]
        self.assertEqual(pe["values"]["peak_measured_pct"], 98.75)
        self.assertEqual(pe["values"]["full_load_measured_pct"], 97.8)
        self.assertFalse(g["sources"]["maxwell"]["available"])
        self.assertEqual(g["sources"]["paper_simulation"]["status"], "CALCULATED_CURVE_ONLY_NOT_EXTRACTED")

    def test_other_benchmarks_matrix_honest(self):
        g = self.groups["ranjram2019_via_array_and_pair_FR"]
        ps = g["sources"]["paper_simulation"]
        self.assertEqual(ps["value"], 1.38)
        self.assertEqual(ps["values"]["paired_edge_FR"], 2.1)
        self.assertEqual(ps["values"]["paired_broadside_FR"], 1.61)
        self.assertEqual(ps["status"], "CURATED_NOT_REPRODUCED")
        self.assertFalse(g["sources"]["femm"]["available"])
        self.assertFalse(g["sources"]["paper_experiment"]["available"])
        mx = g["sources"]["maxwell"]
        self.assertIn("NON_COMPARABLE", mx["comparability"])
        self.assertIsNone(mx["difference_pct"])
        # Prakash 2023: all unavailable, no fabricated values.
        g = self.groups["prakash2023_tpel_termination_optimization_unavailable"]
        for st in bm.SOURCE_TYPES:
            e = g["sources"][st]
            self.assertFalse(e["available"])
            self.assertIsNone(e["value"])
            self.assertIsNone(e["values"])
            self.assertIsNone(e["difference_pct"])
        # DB055: only converter-level efficiency; no transformer data.
        g = self.groups["innoscience_db055_converter_efficiency"]
        pe = g["sources"]["paper_experiment"]
        self.assertEqual(pe["value"], 98.63)
        self.assertEqual(pe["values"]["full_load_efficiency_pct"], 98.18)
        self.assertEqual(pe["values"]["bom_transformers"], "T_6KW transformer x2")
        self.assertEqual(g["sources"]["paper_simulation"]["available"], False)

    def test_local_femm_maxwell_theory_groups_and_no_l2_dc_mixing(self):
        # Foil cross-check groups (x4) match stored summary values.
        foil_groups = self._group_with_prefix("foil_5x0.5mm_ac_")
        self.assertEqual(len(foil_groups), 4)
        freq_by_group = {g["group_id"]: int(g["group_id"].split("_ac_")[1].replace("hz", "")) for g in foil_groups}
        if PM020_SUMMARY.is_file():
            summary = _read_json(PM020_SUMMARY)
            foil_rows = {int(r["hz"]): r for r in summary["foil"]}
            for g in foil_groups:
                hz = freq_by_group[g["group_id"]]
                raw = foil_rows[hz]
                th = g["sources"]["theory"]
                fe = g["sources"]["femm"]
                mx = g["sources"]["maxwell"]
                self.assertAlmostEqual(th["value"], raw["dowell_symmetric"], places=9)
                self.assertAlmostEqual(fe["value"], raw["femm"], places=9)
                self.assertAlmostEqual(mx["value"], raw["maxwell"], places=9)
                self.assertAlmostEqual(fe["difference_pct"], raw["femm_minus_mw_pct"], places=9)
                self.assertAlmostEqual(th["difference_pct"], raw["sym_minus_mw_pct"], places=9)
                self.assertFalse(g["sources"]["paper_simulation"]["available"])
                self.assertFalse(g["sources"]["paper_experiment"]["available"])
            g100 = next(g for g in foil_groups if freq_by_group[g["group_id"]] == 100000)
            self.assertAlmostEqual(g100["sources"]["femm"]["difference_pct"], 4.105213530136087, places=9)
            self.assertAlmostEqual(g100["sources"]["theory"]["difference_pct"], -30.967341001033077, places=9)
            self.assertIn("VERIFIED_LIVE_AC_2D", g100["sources"]["femm"]["status"])
            self.assertIn("UNVERIFIED_LIVE", g100["sources"]["maxwell"]["status"])

        # FEMM multilayer vs L1 Dowell.
        g = self.groups["pm020_femm_multilayer_4layer_foil"]
        th = g["sources"]["theory"]
        fe = g["sources"]["femm"]
        self.assertTrue(th["available"] and fe["available"])
        self.assertAlmostEqual(th["values"]["block_100k"], 7.100829831783679, places=9)
        self.assertAlmostEqual(fe["values"]["block_100k"], 4.978352440603435, places=9)
        self.assertAlmostEqual(th["values"]["interleaved_100k"], 2.3553389420275654, places=9)
        self.assertAlmostEqual(fe["values"]["interleaved_100k"], 1.881176406325006, places=9)
        self.assertAlmostEqual(th["values"]["block_400k"], 14.501471181930093, places=9)
        self.assertAlmostEqual(fe["values"]["block_400k"], 11.187665268255067, places=9)
        self.assertAlmostEqual(th["values"]["interleaved_400k"], 4.784565390008089, places=9)
        self.assertAlmostEqual(fe["values"]["interleaved_400k"], 4.016251529764788, places=9)
        self.assertAlmostEqual(th["difference_detail"]["dowell_vs_femm_pct"]["block_100k"], (7.100829831783679 / 4.978352440603435 - 1) * 100, places=9)
        self.assertTrue(all(v > 0 for v in th["difference_detail"]["dowell_vs_femm_pct"].values()))
        self.assertIn("AC", g["conditions"])
        self.assertIn("2-D FEMM AC", g["conditions"])
        self.assertFalse(g["sources"]["maxwell"]["available"])
        self.assertIn("NOT_AVAILABLE", g["sources"]["maxwell"]["status"])

        # PM020 2-via Maxwell coupon + L0 reference; FEMM absent (no DC mixing).
        g = self.groups["pm020_maxwell_2via_coupon_R"]
        mx = g["sources"]["maxwell"]
        self.assertTrue(mx["available"])
        self.assertAlmostEqual(mx["values"]["R_dc_0Hz_fine_mohm"]["bare.axial"], 2.4946581350353647, places=9)
        self.assertAlmostEqual(mx["values"]["R_ac_400kHz_fine_mohm"]["landed.axial"], 2.61124956, places=9)
        self.assertAlmostEqual(mx["values"]["v016_2via_coupon_R_ac_mohm"]["100kHz_fine"], 2.415684, places=5)
        th = g["sources"]["theory"]
        self.assertAlmostEqual(th["value"], 2.487169, places=6)
        self.assertAlmostEqual(th["values"]["single_barrel_mohm"], 1.033452, places=6)
        self.assertAlmostEqual(
            th["difference_detail"]["per_layout_diff_vs_H_NOM_straight_reference_pct"]["bare.axial"],
            (2.487169 - 2.4946581350353647) / 2.4946581350353647 * 100,
            places=6,
        )
        self.assertFalse(g["sources"]["femm"]["available"])
        self.assertIn("0 Hz DC", " ".join(g["sources"]["femm"]["notes"]))
        self.assertIn("2VIA_IS_3D", g["sources"]["femm"]["comparability"])

        # SPPS 4-layer Maxwell.
        g = self.groups["pm020_spps_4layer_winding"]
        mx = g["sources"]["maxwell"]
        self.assertAlmostEqual(mx["values"]["fine"]["lsc_nH"], 19.657690979545364, places=9)
        self.assertAlmostEqual(mx["values"]["fine"]["two_M_uH"], 0.9560578646528061, places=9)
        self.assertAlmostEqual(mx["values"]["fine"]["matrix_power_mW"], 18.43024584637498, places=9)
        self.assertAlmostEqual(mx["values"]["coarse"]["lsc_nH"], 19.783315255114164, places=9)
        self.assertGreater(mx["values"]["coarse_minus_fine_pct"]["lsc_pct"], 0.0)
        self.assertLess(abs(mx["values"]["coarse_minus_fine_pct"]["lsc_pct"]), 0.7)
        self.assertFalse(g["sources"]["femm"]["available"])
        self.assertFalse(g["sources"]["theory"]["available"])
        # Global tier sanity: no femm source may be DC/coupled, and all FEMM rows carry L2 tier.
        for g in self.matrix["groups"]:
            for st in bm.SOURCE_TYPES:
                e = g["sources"][st]
                self.assertEqual(e["tier"], bm.SOURCE_TIER[st])
                if st == "femm":
                    self.assertNotIn("DC_ONLY", e["status"].upper())
                    self.assertNotIn("COUPLED", e["comparability"].upper())
                    if e["available"]:
                        self.assertIn("AC", e["status"].upper())
        self.assertIn("0 Hz DC", self.matrix["l2_dc_not_mixed"])
        self.assertIn("excluded", self.matrix["l2_dc_not_mixed"])
        self.assertIn("L2 AC", self.matrix["l2_dc_not_mixed"])

    def test_matrix_graceful_when_inputs_missing(self):
        with tempfile.TemporaryDirectory() as td:
            m = bm.build_comparison_matrix(root=td)
            self.assertEqual(m["group_count"], 17)
            self.assertEqual(m["row_count"], 85)
            g = next(x for x in m["groups"] if x["group_id"] == "foil_5x0.5mm_ac_100000hz")
            self.assertAlmostEqual(g["sources"]["femm"]["difference_pct"], 4.105213530136087, places=9)
            g2 = next(x for x in m["groups"] if x["group_id"] == "pm020_maxwell_2via_coupon_R")
            self.assertAlmostEqual(g2["sources"]["maxwell"]["values"]["R_dc_0Hz_fine_mohm"]["bare.axial"], 2.494658, places=6)
            self.assertTrue(m["warnings"])
            _assert_json_roundtrip(self, m)


class Sensitivity6kWTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = bm.sensitivity_6kw()
        cls.by_param: dict[str, list[dict]] = {}
        for row in cls.result["results"]:
            cls.by_param.setdefault(row["parameter"], []).append(row)

    def test_default_structure_assumptions_and_explicit_status(self):
        r = self.result
        self.assertEqual(r["status"], "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY")
        self.assertEqual(r["hardware"], "NOT_RELEASED")
        self.assertFalse(r["new_solver_run"])
        self.assertFalse(r["network_used"])
        self.assertIn("UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY", r["unverified_flags"])
        self.assertIn("NO_NEW_SOLVER_RUN", r["unverified_flags"])
        self.assertIn("NO_3D_PREDICTION", r["unverified_flags"])
        self.assertIn("no solver was re-run", r["scope"])
        self.assertEqual(set(r["parameter_ranges"]), set(bm.SENS_PARAM_ORDER))
        for name, info in r["parameter_ranges"].items():
            self.assertLess(info["min"], info["max"])
            self.assertGreaterEqual(info["steps"], 2)
            self.assertIn("formula", info)
            self.assertTrue(info["formula"])
            self.assertTrue(info["assumptions"])
            self.assertTrue(all(isinstance(a, str) and a for a in info["assumptions"]))
            self.assertGreaterEqual(info["base"], info["min"])
            self.assertLessEqual(info["base"], info["max"])
        # 6 parameters x 5 steps + sr (4 steps) = 34 rows
        self.assertEqual(r["result_count"], 34)
        self.assertEqual(len(r["results"]), 34)
        expected_counts = {
            "gap_mm": 5,
            "mu_r": 5,
            "copper_sigma_ms_m": 5,
            "copper_thickness_um": 5,
            "frequency_khz": 5,
            "amplitude_factor": 5,
            "sr_termination_loss_w": 4,
        }
        self.assertEqual({k: len(v) for k, v in self.by_param.items()}, expected_counts)
        for row in r["results"]:
            self.assertEqual(row["status"], "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY")
            self.assertIn("baseline_value", row)
            self.assertIn("result_value", row)
            self.assertIn("change_pct_vs_baseline", row)
        self.assertTrue(r["limitations"])
        self.assertIn("analytical scaling", r["assumptions"]["scope"])
        _assert_json_roundtrip(self, r)

    def test_baseline_matches_stored_matrix_when_present(self):
        base = self.result["baseline"]
        self.assertEqual(base["lm_4M_open_uH"], [13.061084386771718, 13.06168894585477])
        self.assertEqual(base["Lsc_shorted_secondaries_nH"], [77.70418423271317, 77.79680005733371])
        self.assertAlmostEqual(base["total_copper_loss_W"], 46.75099504443411, places=9)
        self.assertAlmostEqual(base["secondary_total_copper_W"], 32.36309031604923, places=9)
        self.assertAlmostEqual(base["T1_outer_share_pct"], 52.82493175701467, places=9)
        self.assertAlmostEqual(base["T2_outer_share_pct"], 52.871798144620804, places=9)
        self.assertAlmostEqual(base["paper_outer_share_pct"], 48.07692307692308, places=9)
        if MATRIX6K_RECALC.is_file():
            rec = _read_json(MATRIX6K_RECALC)
            self.assertEqual(base["source"], "file:matrix6k/recalculation.json")
            self.assertEqual(base["lm_4M_open_uH"], rec["lm_4M_uH"])
            self.assertEqual(base["Lsc_shorted_secondaries_nH"], rec["Lsc_nH"])
            self.assertAlmostEqual(base["total_copper_loss_W"], rec["Pcu_W"], places=12)
            inputs = base["inputs_meta"]
            self.assertEqual(inputs["recalculation_json"]["sha256"], _sha256(MATRIX6K_RECALC))
            if T19_RESULT.is_file():
                t19 = _read_json(T19_RESULT)
                self.assertAlmostEqual(base["paper_outer_share_pct"], t19["recalculated_offline"]["paper_layer_outer_fraction_pct"], places=9)
                self.assertEqual(base["T1_outer_share_pct"], t19["recalculated_offline"]["secondary_layer_peaks_A"]["T1"]["outer_fraction_pct"])
                self.assertEqual(base["T2_outer_share_pct"], t19["recalculated_offline"]["secondary_layer_peaks_A"]["T2"]["outer_fraction_pct"])
        else:
            self.skipTest("matrix6k recalculation.json absent; snapshot baseline asserted")

    def test_gap_and_mu_r_monotonic_bounds_and_formula(self):
        r = self.result
        base_lm = r["baseline"]["lm_4M_open_mean_uH"]
        gap_rows = self.by_param["gap_mm"]
        lms = [row["result_value"] for row in gap_rows]
        # Lm strictly decreases as gap increases.
        for a, b in zip(lms, lms[1:]):
            self.assertGreater(a, b)
        self.assertAlmostEqual(gap_rows[0]["value"], 0.28, places=12)
        self.assertAlmostEqual(gap_rows[-1]["value"], 0.36, places=12)
        self.assertAlmostEqual(lms[0], base_lm * 0.32 / 0.28, places=12)
        self.assertAlmostEqual(lms[-1], base_lm * 0.32 / 0.36, places=12)
        base_row = next(row for row in gap_rows if row["is_baseline"])
        self.assertAlmostEqual(base_row["value"], 0.32, places=12)
        self.assertAlmostEqual(base_row["result_value"], base_lm, places=12)
        self.assertAlmostEqual(base_row["change_pct_vs_baseline"], 0.0, places=9)
        # Ln proxy crosses both paper candidate ratios in the gap envelope.
        ln_first = gap_rows[0]["extra_metrics"]["Ln_proxy_mean"]
        ln_last = gap_rows[-1]["extra_metrics"]["Ln_proxy_mean"]
        self.assertGreater(ln_first, 186.0)
        self.assertLess(ln_last, 152.94117647058823)
        # mu_r
        mu_rows = self.by_param["mu_r"]
        lms_mu = [row["result_value"] for row in mu_rows]
        for a, b in zip(lms_mu, lms_mu[1:]):
            self.assertLess(a, b)
        self.assertAlmostEqual(mu_rows[0]["value"], 1100.0, places=12)
        self.assertAlmostEqual(mu_rows[-1]["value"], 1500.0, places=12)
        self.assertAlmostEqual(lms_mu[0], base_lm * 1100.0 / 1300.0, places=12)
        self.assertAlmostEqual(lms_mu[-1], base_lm * 1500.0 / 1300.0, places=12)
        self.assertAlmostEqual(next(row for row in mu_rows if row["is_baseline"])["result_value"], base_lm, places=12)
        self.assertAlmostEqual(r["parameter_ranges"]["gap_mm"]["elasticity_at_base"], -1.0, places=6)
        self.assertAlmostEqual(r["parameter_ranges"]["mu_r"]["elasticity_at_base"], 1.0, places=6)

    def test_sigma_frequency_thickness_and_sr_monotonic_and_endpoints(self):
        r = self.result
        pcu = r["baseline"]["total_copper_loss_W"]
        sec = r["baseline"]["secondary_total_copper_W"]
        # sigma decreasing loss
        rows = self.by_param["copper_sigma_ms_m"]
        vals = [row["result_value"] for row in rows]
        for a, b in zip(vals, vals[1:]):
            self.assertGreater(a, b)
        self.assertAlmostEqual(vals[0], pcu * 44.127 / 41.64, places=12)
        self.assertAlmostEqual(vals[-1], pcu * 44.127 / 46.93, places=12)
        self.assertAlmostEqual(r["parameter_ranges"]["copper_sigma_ms_m"]["elasticity_at_base"], -1.0, places=6)
        # frequency increasing sqrt proxy
        rows = self.by_param["frequency_khz"]
        vals = [row["result_value"] for row in rows]
        for a, b in zip(vals, vals[1:]):
            self.assertLess(a, b)
        self.assertAlmostEqual(vals[0], pcu * math.sqrt(500.0 / 615.0), places=12)
        self.assertAlmostEqual(vals[-1], pcu * math.sqrt(700.0 / 615.0), places=12)
        self.assertAlmostEqual(r["parameter_ranges"]["frequency_khz"]["elasticity_at_base"], 0.5, places=6)
        # thickness non-increasing, equals 1-D slab proxy
        rows = self.by_param["copper_thickness_um"]
        vals = [row["result_value"] for row in rows]
        for a, b in zip(vals, vals[1:]):
            self.assertGreaterEqual(a, b)
        self.assertGreater(vals[0], vals[-1])
        rho = 1.0 / (44.127e6)
        fr0 = slab_ac_resistance_factor(70e-6, 615e3, rho)
        for row in rows:
            t_um = row["value"]
            fr_t = slab_ac_resistance_factor(t_um * 1e-6, 615e3, rho)
            ratio = (fr_t / t_um) / (fr0 / 70.0)
            self.assertAlmostEqual(row["result_value"], pcu * ratio, places=10)
            self.assertAlmostEqual(row["extra_metrics"]["loss_scale_factor_F_R_over_t"], ratio, places=12)
        self.assertLess(r["parameter_ranges"]["copper_thickness_um"]["elasticity_at_base"], 0.0)
        # sr termination additive scenario
        rows = self.by_param["sr_termination_loss_w"]
        vals = [row["result_value"] for row in rows]
        for a, b in zip(vals, vals[1:]):
            self.assertLess(a, b)
        self.assertAlmostEqual(rows[0]["value"], 0.0, places=12)
        self.assertAlmostEqual(rows[-1]["value"], 18.0, places=12)
        self.assertAlmostEqual(vals[0], sec, places=12)
        self.assertAlmostEqual(vals[-1], sec + 18.0, places=12)
        base_row = next(row for row in rows if row["is_baseline"])
        self.assertAlmostEqual(base_row["value"], 0.0, places=12)
        self.assertAlmostEqual(base_row["result_value"], sec, places=12)

    def test_amplitude_invariance_and_outer_share(self):
        r = self.result
        rows = self.by_param["amplitude_factor"]
        base = r["baseline"]
        for row in rows:
            self.assertAlmostEqual(row["result_value"], base["T1_outer_share_pct"], places=10)
            self.assertAlmostEqual(row["extra_metrics"]["secondary_outer_share_T2_pct"], base["T2_outer_share_pct"], places=10)
            self.assertTrue(row["extra_metrics"]["invariant"])
            self.assertAlmostEqual(row["change_pct_vs_baseline"], 0.0, places=9)
            # scaled peak equals k * base peaks
            k = row["value"]
            for layer in ("S1", "S2", "S3", "S4"):
                self.assertAlmostEqual(row["extra_metrics"]["T1_peaks_scaled_A"][layer], k * base["secondary_layer_peaks_A"]["T1"][layer], places=12)
        self.assertTrue(r["invariants"]["uniform_amplitude_outer_share_invariant"])
        self.assertAlmostEqual(r["invariants"]["local_minus_paper_pp"][0], base["T1_outer_share_pct"] - base["paper_outer_share_pct"], places=9)
        self.assertGreater(r["invariants"]["local_minus_paper_pp"][0], 4.7)
        self.assertGreater(r["invariants"]["local_minus_paper_pp"][1], 4.7)
        self.assertAlmostEqual(r["parameter_ranges"]["amplitude_factor"]["elasticity_at_base"], 0.0, places=12)
        self.assertEqual(r["parameter_ranges"]["amplitude_factor"]["range_swing_pct"], 0.0)

    def test_sensitivity_ranking_sorted_and_consistent(self):
        r = self.result
        ranking = r["sensitivity_ranking"]
        self.assertEqual([x["rank"] for x in ranking], list(range(1, len(bm.SENS_PARAM_ORDER) + 1)))
        self.assertEqual({x["parameter"] for x in ranking}, set(bm.SENS_PARAM_ORDER))
        swings = [x["range_swing_pct"] for x in ranking]
        self.assertEqual(swings, sorted(swings, reverse=True))
        for x in ranking:
            self.assertTrue(x["range_is_default_assumption"])
            rows = self.by_param[x["parameter"]]
            vals = [row["result_value"] for row in rows]
            self.assertAlmostEqual(x["result_min"], min(vals), places=12)
            self.assertAlmostEqual(x["result_max"], max(vals), places=12)
            expected_swing = (max(vals) - min(vals)) / min(vals) * 100.0
            self.assertAlmostEqual(x["range_swing_pct"], expected_swing, places=9)
        self.assertEqual(ranking[-1]["parameter"], "amplitude_factor")
        self.assertAlmostEqual(ranking[-1]["range_swing_pct"], 0.0, places=12)
        self.assertGreater(ranking[0]["range_swing_pct"], 50.0)

    def test_param_overrides_and_equivalence(self):
        default = self.result
        empty = bm.sensitivity_6kw(params={})
        self.assertEqual(
            [(x["parameter"], x["value"], x["result_value"]) for x in default["results"]],
            [(x["parameter"], x["value"], x["result_value"]) for x in empty["results"]],
        )
        res = bm.sensitivity_6kw(
            params={"gap_mm": [0.30, 0.34], "mu_r": {"min": 1200.0, "max": 1400.0, "steps": 3}}
        )
        gap_rows = [x for x in res["results"] if x["parameter"] == "gap_mm"]
        mu_rows = [x for x in res["results"] if x["parameter"] == "mu_r"]
        self.assertEqual(len(gap_rows), 5)
        self.assertAlmostEqual(gap_rows[0]["value"], 0.30, places=12)
        self.assertAlmostEqual(gap_rows[-1]["value"], 0.34, places=12)
        self.assertEqual(len(mu_rows), 3)
        self.assertAlmostEqual(mu_rows[0]["value"], 1200.0, places=12)
        self.assertAlmostEqual(mu_rows[-1]["value"], 1400.0, places=12)
        self.assertEqual(res["parameter_ranges"]["mu_r"]["steps"], 3)
        self.assertEqual(res["parameter_ranges"]["gap_mm"]["steps"], 5)
        self.assertFalse(res["parameter_ranges"]["gap_mm"]["range_is_default_assumption"])
        self.assertTrue(res["parameter_ranges"]["copper_thickness_um"]["range_is_default_assumption"])
        # base equal to stored baseline is accepted
        res2 = bm.sensitivity_6kw(params={"gap_mm": {"min": 0.28, "max": 0.36, "base": 0.32, "steps": 3}})
        self.assertEqual(len([x for x in res2["results"] if x["parameter"] == "gap_mm"]), 3)
        self.assertEqual(res["status"], "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY")
        _assert_json_roundtrip(self, res)

    def test_invalid_params_rejected(self):
        bad_params = [
            [1, 2],
            "gap_mm=0.3",
            {"unknown_param": [1.0, 2.0]},
            {"gap_mm": [0.30]},
            {"gap_mm": [0.30, 0.34, 5]},
            {"gap_mm": [0.40, 0.30]},
            {"gap_mm": [0.32, 0.32]},
            {"gap_mm": [-0.10, 0.36]},
            {"gap_mm": [0.0, 0.36]},
            {"gap_mm": [0.28, 0.36], "mu_r": [0.5, 2.0]},
            {"mu_r": [1.0, 2.0]},
            {"mu_r": [0.99, 1500.0]},
            {"sr_termination_loss_w": [-1.0, 18.0]},
            {"copper_sigma_ms_m": [0.0, 46.0]},
            {"copper_thickness_um": [-5.0, 140.0]},
            {"frequency_khz": [0.0, 700.0]},
            {"amplitude_factor": [-1.0, 2.0]},
            {"gap_mm": [0.28, float("nan")]},
            {"gap_mm": [float("inf"), 0.36]},
            {"gap_mm": {"min": 0.28, "max": 0.36, "steps": 1}},
            {"gap_mm": {"min": 0.28, "max": 0.36, "steps": 52}},
            {"gap_mm": {"min": 0.28, "max": 0.36, "steps": 2.5}},
            {"gap_mm": {"min": 0.28, "max": 0.36, "steps": True}},
            {"gap_mm": {"min": 0.28, "max": 0.36, "base": 0.30}},
            {"gap_mm": {"min": 0.28, "max": 0.36, "foo": 1}},
            {"gap_mm": "wide"},
            {"gap_mm": [True, 2.0]},
            {"gap_mm": [0.35, 0.40]},
        ]
        for params in bad_params:
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    bm.sensitivity_6kw(params=params)
        # module still returns a valid result after rejections
        self.assertEqual(bm.sensitivity_6kw()["status"], "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY")

    def test_sensitivity_graceful_missing_root(self):
        with tempfile.TemporaryDirectory() as td:
            res = bm.sensitivity_6kw(root=td)
            self.assertEqual(res["status"], "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY")
            self.assertEqual(res["result_count"], 34)
            self.assertEqual(res["baseline"]["source"], "embedded_snapshot_fallback")
            self.assertAlmostEqual(res["baseline"]["lm_4M_open_mean_uH"], 13.061386666313243, places=12)
            self.assertAlmostEqual(res["baseline"]["total_copper_loss_W"], 46.75099504443411, places=9)
            gap_rows = [x for x in res["results"] if x["parameter"] == "gap_mm"]
            self.assertAlmostEqual(gap_rows[0]["result_value"], res["baseline"]["lm_4M_open_mean_uH"] * 0.32 / 0.28, places=12)
            _assert_json_roundtrip(self, res)


class ReproductionStatusSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pack = bm.get_benchmark_pack()
        cls.summary = bm.reproduction_status_summary()

    def test_summary_matches_pack_and_marks_no_new_solve(self):
        s = self.summary
        self.assertEqual(s["hardware"], "NOT_RELEASED")
        self.assertFalse(s["new_solver_run"])
        self.assertFalse(s["network_used"])
        self.assertFalse(s["zotero_write"])
        self.assertEqual(s["item_count"], 5)
        self.assertEqual(len(s["items"]), 5)
        self.assertEqual(tuple(s["items_by_id"].keys()), bm.BENCHMARK_IDS)
        self.assertEqual(s["counts"], {"VERIFIED": 0, "SOLVED_UNVERIFIED": 0, "UNVERIFIED": 2, "NOT_ATTEMPTED": 2, "UNAVAILABLE": 1})
        self.assertEqual(s["verified_reproduction_count"], 0)
        self.assertEqual(sum(s["counts"].values()), 5)
        for bid in bm.BENCHMARK_IDS:
            it = s["items_by_id"][bid]
            b = self.pack["benchmarks_by_id"][bid]
            self.assertEqual(it["reproduction_status"], b["reproduction_status"])
            self.assertEqual(it["status_reason"], b["reproduction_status_reason"])
            self.assertEqual(it["evidence_paths"], b["evidence_paths"])
            self.assertEqual(len(it["missing_inputs"]), len(b["missing_materials"]))
            self.assertTrue(it["missing_inputs"])
            self.assertFalse(it["new_solver_run_this_round"])
            self.assertNotEqual(it["reproduction_status"], "VERIFIED")
        self.assertIn("no new solver", s["summary_statement"].lower())
        self.assertIn("NOT_RELEASED", s["summary_statement"])
        _assert_json_roundtrip(self, s)

    def test_summary_key_conflicts_and_gaps(self):
        s = self.summary["items_by_id"]
        sh = s["shindo2025_via_placement"]
        self.assertTrue(any("100/92/90/87" in g for g in sh["key_gaps"]))
        self.assertTrue(any("derived" in g for g in sh["key_gaps"]))
        six = s["prakash2026_6kw_llc"]
        joined = " | ".join(six["key_conflicts"])
        for token in ("25 uH", "13 uH", "85 nH", "70 nH", "12.2 W", "18 W", "48.077%", "52.825%"):
            self.assertIn(token, joined)
        self.assertIn("SOLVED_UNVERIFIED", six["local_solver_status"])
        ran = s["ranjram2019_planar_magnetic_terminations"]
        self.assertTrue(any("0 Hz DC" in g for g in ran["key_gaps"]))
        p23 = s["prakash2023_tpel_termination_optimization"]
        self.assertTrue(any("fulltext_available=false" in g for g in p23["key_gaps"]))
        db = s["innoscience_db055_12kw"]
        self.assertTrue(any("98.63" in g and "98.18" in g for g in db["key_gaps"]))

    def test_summary_graceful_missing_root(self):
        with tempfile.TemporaryDirectory() as td:
            s = bm.reproduction_status_summary(root=td)
            self.assertEqual(s["item_count"], 5)
            self.assertEqual(s["counts"]["VERIFIED"], 0)
            self.assertEqual(s["counts"]["UNVERIFIED"], 2)
            _assert_json_roundtrip(self, s)


class CsvExportAndIsolationTests(unittest.TestCase):
    def test_csv_export_only_under_v1_studio_with_temp_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "artifacts" / "v1_studio" / "benchmarks_test.csv"
            meta = bm.write_benchmark_csv(out, root=root)
            self.assertTrue(meta["ok"])
            self.assertEqual(meta["path"], "artifacts/v1_studio/benchmarks_test.csv")
            self.assertEqual(meta["hardware"], "NOT_RELEASED")
            self.assertEqual(meta["bytes"], out.stat().st_size)
            self.assertEqual(meta["sha256"], _sha256(out))
            with out.open("r", encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), meta["rows"])
            matrix = bm.build_comparison_matrix(root=root)
            self.assertEqual(len(rows), matrix["row_count"])
            self.assertEqual(tuple(rows[0].keys()), tuple(bm.CSV_COLUMNS))
            self.assertEqual({r["source_type"] for r in rows}, set(bm.SOURCE_TYPES))
            # no leftover .tmp file
            self.assertFalse((out.parent / (out.name + ".tmp")).exists())
            # relative path under root also accepted
            meta2 = bm.write_benchmark_csv("artifacts/v1_studio/nested/bench.csv", root=root)
            self.assertTrue(meta2["ok"])
            self.assertTrue((root / "artifacts" / "v1_studio" / "nested" / "bench.csv").is_file())

    def test_csv_export_rejects_paths_outside_allowed_dir_without_creating(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = [
                "artifacts/benchmarks.csv",
                "artifacts/v1_studio_evil/x.csv",
                "src/planarmag/studio/x.csv",
                "artifacts/v1_studio",
                "artifacts/v1_studio/x.txt",
                "../outside.csv",
            ]
            for rel in bad:
                with self.subTest(rel=rel):
                    target = (root / rel).resolve()
                    with self.assertRaises(ValueError):
                        bm.write_benchmark_csv(rel, root=root)
                    self.assertFalse(target.is_file())
            self.assertFalse((root / "artifacts" / "v1_studio_evil").exists())
            self.assertFalse((root / "artifacts" / "v1_studio").exists())
            self.assertFalse((root / "src").exists())
            # absolute path outside the temp root is rejected too
            with tempfile.TemporaryDirectory() as other:
                outside = Path(other) / "x.csv"
                with self.assertRaises(ValueError):
                    bm.write_benchmark_csv(outside, root=root)
                self.assertFalse(outside.exists())
            # real repository path outside artifacts/v1_studio rejected and nothing created/modified
            real_root = ROOT
            probe = real_root / "artifacts" / "v1_studio_benchmarks_should_not_exist.csv"
            self.assertFalse(probe.exists())
            with self.assertRaises(ValueError):
                bm.write_benchmark_csv(probe, root=real_root)
            self.assertFalse(probe.exists())

    def test_input_file_hashes_unchanged_before_after_all_read_apis(self):
        before = _hashes(INPUT_FILES)
        self.assertTrue(any(v is not None for v in before.values()), "expected real input files to exist")
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network access forbidden")):
            pack = bm.get_benchmark_pack()
            matrix = bm.build_comparison_matrix()
            sens = bm.sensitivity_6kw(params={"gap_mm": [0.30, 0.34], "mu_r": {"min": 1200, "max": 1400, "steps": 3}})
            summary = bm.reproduction_status_summary()
        self.assertEqual(pack["count"], 5)
        self.assertGreater(matrix["group_count"], 0)
        self.assertEqual(sens["status"], "UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY")
        self.assertEqual(summary["item_count"], 5)
        after = _hashes(INPUT_FILES)
        self.assertEqual(before, after, "read APIs must not modify input files")

    def test_module_has_no_network_solver_or_zotero_write_imports(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        lowered = {m.lower() for m in imported}
        for mod in ("socket", "requests", "urllib", "http", "httpx", "aiohttp", "subprocess", "pyfemm", "pyaedt", "win32com", "sqlite3"):
            self.assertNotIn(mod, lowered, f"forbidden import {mod}")
        # Only stdlib + planarmag.analytical.eddy are imported.
        self.assertTrue(lowered.issubset({"__future__", "copy", "csv", "hashlib", "io", "json", "math", "os", "re", "datetime", "pathlib", "typing", "planarmag"}))
        # No os.system/popen/startfile/remove/unlink anywhere; os.replace is allowed only inside write_benchmark_csv.
        for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)]:
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                        self.assertNotIn(node.func.attr, {"system", "popen", "startfile", "remove", "unlink", "rename"})
                        if node.func.attr == "replace":
                            self.assertEqual(fn.name, "write_benchmark_csv")
        # File-writing open() calls exist only inside write_benchmark_csv.
        writers: list[str] = []
        for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)]:
            for node in ast.walk(fn):
                if isinstance(node, ast.Call):
                    mode = None
                    if isinstance(node.func, ast.Attribute) and node.func.attr == "open":
                        for kw in node.keywords:
                            if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                                mode = kw.value.value
                        if len(node.args) >= 1 and isinstance(node.args[0], ast.Constant):
                            mode = node.args[0].value
                    elif isinstance(node.func, ast.Name) and node.func.id == "open":
                        for kw in node.keywords:
                            if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                                mode = kw.value.value
                        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                            mode = node.args[1].value
                    if isinstance(mode, str) and any(ch in mode for ch in "wax+"):
                        writers.append(fn.name)
        self.assertEqual(set(writers), {"write_benchmark_csv"})
        self.assertNotIn("zotero.sqlite", source.lower())
        self.assertNotIn("http://", source.lower())
        # URLs in metadata strings are allowed; network calls are not.
        self.assertNotIn("urllib", lowered)
        self.assertNotIn("requests", lowered)

    def test_readonly_apis_do_not_open_files_for_writing(self):
        real_io_open = builtins.open
        written: list[str] = []

        def guarded_open(file, mode="r", *args, **kwargs):
            if any(ch in str(mode) for ch in "wax+"):
                written.append(f"{file}:{mode}")
                raise AssertionError(f"unexpected write open: {file} mode={mode}")
            return real_io_open(file, mode, *args, **kwargs)

        # Path.read_bytes uses io.open internally, not builtins.open, so this specifically guards direct open() calls.
        with mock.patch("builtins.open", side_effect=guarded_open):
            bm.get_benchmark_pack()
            bm.build_comparison_matrix()
            bm.sensitivity_6kw()
            bm.reproduction_status_summary()
        self.assertEqual(written, [])


class PublicApiContractTests(unittest.TestCase):
    def test_stable_names_exports_and_signatures(self):
        for name in (
            "get_benchmark_pack",
            "build_comparison_matrix",
            "sensitivity_6kw",
            "reproduction_status_summary",
            "write_benchmark_csv",
        ):
            self.assertTrue(hasattr(bm, name))
            self.assertIn(name, bm.__all__)
            self.assertTrue(callable(getattr(bm, name)))
        sig_pack = inspect.signature(bm.get_benchmark_pack)
        self.assertEqual(len(sig_pack.parameters), 1)
        self.assertIsNone(sig_pack.parameters["root"].default)
        sig_matrix = inspect.signature(bm.build_comparison_matrix)
        self.assertEqual(len(sig_matrix.parameters), 1)
        sig_sens = inspect.signature(bm.sensitivity_6kw)
        self.assertEqual(list(sig_sens.parameters)[:2], ["params", "root"])
        self.assertIsNone(sig_sens.parameters["params"].default)
        sig_sum = inspect.signature(bm.reproduction_status_summary)
        self.assertEqual(len(sig_sum.parameters), 1)
        sig_csv = inspect.signature(bm.write_benchmark_csv)
        self.assertEqual(list(sig_csv.parameters)[:2], ["out_path", "root"])
        self.assertEqual(bm.HARDWARE_STATUS, "NOT_RELEASED")
        self.assertEqual(bm.REPRODUCTION_STATUSES, ("VERIFIED", "SOLVED_UNVERIFIED", "UNVERIFIED", "NOT_ATTEMPTED", "UNAVAILABLE"))
        self.assertEqual(bm.SOURCE_TYPES, ("theory", "femm", "maxwell", "paper_simulation", "paper_experiment"))

    def test_no_argument_calls_work(self):
        self.assertIsInstance(bm.get_benchmark_pack(), dict)
        self.assertIsInstance(bm.build_comparison_matrix(), dict)
        self.assertIsInstance(bm.sensitivity_6kw(), dict)
        self.assertIsInstance(bm.reproduction_status_summary(), dict)
        self.assertIsInstance(bm.sensitivity_6kw(None), dict)


if __name__ == "__main__":
    unittest.main()
