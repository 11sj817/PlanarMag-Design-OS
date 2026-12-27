"""Read-only checks of the persisted BENCHMARK-001 artifacts.

These tests intentionally do NOT regenerate artifacts, so the delivered manifest
hashes stay valid.  Regenerate artifacts explicitly with scripts/run_v01_benchmark.py.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "benchmark-001"


class TestBenchmark001Artifacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = json.loads((ART / "benchmark_001_summary.json").read_text(encoding="utf-8"))
        cls.opt = json.loads((ART / "optimization_result.json").read_text(encoding="utf-8"))

    def test_reference_expectations(self):
        ref = self.summary["reference"]
        self.assertTrue(self.summary["checks"]["all_reference_pass"])
        self.assertAlmostEqual(ref["barrel_area_mm2"], 0.02552544, places=7)
        self.assertAlmostEqual(ref["single_via_resistance_mohm"], 1.080647, places=5)
        self.assertEqual(ref["min_vias_loss"], 20)
        self.assertAlmostEqual(ref["required_diameter_for_n20_mm"], 0.286937, places=5)
        self.assertGreater(ref["required_diameter_for_n20_check"]["d_0.25_mm_gives_loss_w"], 0.25)
        self.assertLess(ref["required_diameter_for_n20_check"]["d_0.30_mm_gives_loss_w"], 0.25)

    def test_via_table_complete(self):
        df = pd.read_csv(ART / "via_diameter_plating_table.csv")
        self.assertEqual(len(df), 10)
        self.assertEqual(set(df["finished_diameter_mm"].round(2)), {0.20, 0.25, 0.30, 0.40, 0.50})
        self.assertEqual(set(df["plating_um"]), {18, 25})
        self.assertTrue(df["meets_loss_budget"].all())
        row = df[(df["finished_diameter_mm"] == 0.30) & (df["plating_um"] == 25)].iloc[0]
        self.assertEqual(int(row["min_vias"]), 20)

    def test_optimization_constraints_and_pareto(self):
        cand = pd.read_csv(ART / "via_optimization_candidates.csv")
        self.assertGreater(len(cand), 50)
        self.assertGreater(self.opt["candidate_count"], self.opt["feasible_count"])  # constraint filter really removes candidates
        self.assertTrue((~cand["feasible"]).any())
        self.assertTrue((cand["total_loss_w"][cand["feasible"]] <= 0.25 + 1e-12).all())
        self.assertTrue(cand["drc_geometry_ok"].all())
        objs = list(self.opt["objective_names"])
        self.assertEqual(objs, ["total_loss_w", "footprint_area_m2", "n_vias"])
        self.assertAlmostEqual(sum(self.opt["weights_teaching"].values()), 1.0, places=12)
        front = pd.read_csv(ART / "via_pareto_front.csv")
        self.assertGreaterEqual(len(front), 1)
        self.assertEqual(len(front), self.opt["pareto_front_count"])
        # No feasible candidate should dominate a front member on all three objectives.
        feas = cand[cand["feasible"]]
        for _, f in front.iterrows():
            dominated = False
            for _, c in feas.iterrows():
                if c["candidate_id"] == f["candidate_id"]:
                    continue
                if all(c[k] <= f[k] + 1e-15 for k in objs) and any(c[k] < f[k] - 1e-15 for k in objs):
                    dominated = True
                    break
            self.assertFalse(dominated, f"front point dominated: {f['candidate_id']}")
        self.assertEqual(self.opt["evidence_tier"], "L0_THEORY")
        self.assertEqual(self.opt["recommended_candidate_id"], self.summary["optimization"]["recommended_candidate_id"])
        self.assertIn(self.opt["recommended_candidate_id"], set(cand[cand["feasible"]]["candidate_id"]))

    def test_geometry_and_dowell_artifacts(self):
        exits = json.loads((ART / "copper_exit_variants.json").read_text(encoding="utf-8"))
        self.assertEqual(set(exits["variants"]), {"straight", "taper", "straight_neck", "branch"})
        for name in ["copper_exit_variants.png", "via_scan_loss_vs_diameter.png", "pareto_via.png", "recommended_via_layout.png", "dowell_fr_scan.png"]:
            p = ART / name
            self.assertTrue(p.exists() and p.stat().st_size > 1000, name)
        d400 = [r for r in self.summary["dowell_at_400khz"] if r["copper_thickness_um"] == 70]
        block = next(r for r in d400 if r["sequence"] == "block_PPPPSSSS")
        inter = next(r for r in d400 if r["sequence"] == "interleaved_PSPSPSPS")
        self.assertLess(inter["f_r_total"], block["f_r_total"])

    def test_teaching_scope_marked(self):
        self.assertEqual(self.summary["status_scope"], "L0 analytical / teaching benchmark; NOT_RELEASED")
        layout = json.loads((ART / "recommended_via_layout.json").read_text(encoding="utf-8"))
        self.assertIn("NOT a manufacturing release", layout["geometry_rule_note"])
        self.assertEqual(len(layout["vias"]), int(layout["rows"]) * int(layout["cols"]))


if __name__ == "__main__":
    unittest.main()
