"""Offline regression checks. Read original data only and never launch a solver."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from planarmag.core.io import sha256_file
from planarmag.studio import active_learning as learning


class AdmissionTests(unittest.TestCase):
    def test_cannot_enable_solve_by_truthy_string(self):
        with self.assertRaisesRegex(ValueError, "solve_next"):
            learning.run_active_learning(ROOT, solve_next="false")
        for budget in (0, 1.5, True, 7):
            with self.assertRaisesRegex(ValueError, "budget"):
                learning.run_active_learning(ROOT, budget=budget)

    def test_blocked_or_unsubstantiated_ac_never_becomes_a_label(self):
        for status in ("DRY_RUN", "SOLVED_UNVERIFIED", "VERIFIED_LIVE_AC", "VERIFIED_LIVE_DC"):
            receipt = learning.winding_sample({"ok": True, "status": status, "copper_loss_w": 1.0},
                                               geometry_hash="a" * 64, input_hash="b" * 64)
            self.assertFalse(receipt["ok"])
            self.assertIsNone(receipt["sample"])
            self.assertFalse(receipt["may_enter_l2_dc_training"])

    def test_incomplete_cache_preserved_without_second_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "labels" / ("a" * 16)
            folder.mkdir(parents=True)
            with patch.object(learning.subprocess, "Popen", side_effect=AssertionError("unexpected worker")):
                with self.assertRaises(FileNotFoundError):
                    learning._solve_or_reuse(Path(temp) / "run", {"id": "a" * 64}, {})
            self.assertEqual(list(folder.iterdir()), [])


@unittest.skipUnless(importlib.util.find_spec("sklearn") and (ROOT / "databases/simulation_factory.sqlite").is_file()
                     and (ROOT / "artifacts/data_factory/femm_initial").is_dir(), "requires DC research archive and [ml]")
class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = learning._audit(ROOT)["accepted"]

    def test_native_terminal_balance_independent_of_stored_target(self):
        row = self.rows[0]
        path = ROOT / row["artifact_dir"]
        model = path / path.name
        report = json.loads(model.with_suffix(".json").read_text(encoding="utf-8"))
        coupon = learning.FemmViaCoupon(**report["coupon"])
        fec = model.with_suffix(".fec").read_bytes()
        solution = model.with_suffix(".anc").read_bytes()
        check = learning._native_label(fec, solution, coupon, report, row["params"])
        self.assertAlmostEqual(check["recomputed_k"], row["target_value"], places=9)
        report["metrics"]["p_sheet_w"] *= 2
        with self.assertRaisesRegex(ValueError, "power imbalance"):
            learning._native_label(fec, solution, coupon, report, row["params"])
        with self.assertRaisesRegex(ValueError, "header"):
            learning._native_label(fec, b"damaged" + solution, coupon, report, row["params"])

    def test_family_leakage_and_equivalent_layout_block_replay(self):
        held = next(r for r in self.rows if r["split"] == "TEST")
        with self.assertRaisesRegex(ValueError, "family leakage"):
            learning._split([dict(r, split="FIT") if r is held else r for r in self.rows])
        single = next(r for r in self.rows if r["family"] == "r1_rect")
        degenerate = dict(single["params"], pattern="staggered", pitch_y_mm=1.1)
        with self.assertRaisesRegex(ValueError, "duplicate physical"):
            learning._split([*self.rows, dict(single, sample_id="copy", params=degenerate)])

    def test_domain_fallback_precedes_acquisition(self):
        training, _, _ = learning._split(self.rows)
        original = training[0]["params"]
        outside = dict(original, plating_um=2 * original["plating_um"])
        self.assertEqual(learning.feature_vector(original), learning.feature_vector(outside))
        response = learning._acquire(None, training, {"ood": outside})
        self.assertIsNone(response["selected"])
        self.assertEqual(response["fallback_ids"], ["ood"])

    def test_bounded_replay_saves_frozen_model_without_design_release(self):
        db = ROOT / "databases/simulation_factory.sqlite"
        before = sha256_file(db)
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(learning, "_solve_or_reuse", side_effect=AssertionError("offline replay")):
                result = learning.run_active_learning(temp, budget=2)
            self.assertTrue(result["ok"], result.get("reason"))
            self.assertFalse(result["solver_invoked"])
            self.assertFalse(result["use_for_design"])
            self.assertEqual(len(result["acquisitions"]), 2)
            train = set(result["training_sample_ids"])
            self.assertEqual(len(train), len(result["seed_sample_ids"]) + 2)
            self.assertTrue(train.isdisjoint(result["unrevealed_labels"]))
            self.assertTrue(set(result["training_families"]).isdisjoint(result["heldout_families"]))
            for split in learning.HOLDOUTS:
                score = result["scores"][split]
                self.assertTrue(train.isdisjoint(o["sample_id"] for o in score["observations"]))
                self.assertTrue(score["passed"], score)
                self.assertEqual(score["domain_coverage"], 1.0)
            selected = result["next_solver_request"]["selected"]
            self.assertNotIn(selected["id"], {r["physical_design_hash"] for r in self.rows})
            saved = Path(result["result_file"])
            self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), result)
            self.assertEqual(sha256_file(saved.parent / result["model"]["path"]), result["model"]["sha256"])
        self.assertEqual(sha256_file(db), before)
