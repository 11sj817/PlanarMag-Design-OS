"""Physical-design deduplication tests for the simulation factory.

Covers:
  * verification_designs()/verification2_designs() physical uniqueness (in code and
    against the project-owned SQLite record, opened strictly read-only),
  * physical_design_signature() equivalence/differentiation,
  * run_femm_job() cross-split duplicate interception using a temporary database
    and a fake solver double (no FEMM process is started).
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from planarmag.experiments.factory import (
    INITIAL_FEMM_DESIGNS,
    design_to_coupon,
    design_to_params,
    domain_expansion_designs,
    find_physical_duplicates,
    physical_design_signature,
    run_femm_job,
    verification2_designs,
    verification_designs,
)
from planarmag.experiments.features import params_to_features
from planarmag.experiments.store import SimulationStore

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "databases" / "simulation_factory.sqlite"


def _read_existing_l2_samples(db_path: Path) -> list[dict]:
    """Read L2 FEMM samples without creating files, schemas or write locks."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    try:
        rows = con.execute(
            "SELECT sample_id, split, group_id, params_json FROM samples WHERE tier = ?",
            ("L2_FEMM_2D",),
        ).fetchall()
    finally:
        con.close()
    return [
        {"sample_id": r[0], "split": r[1], "group_id": r[2], "params": json.loads(r[3])}
        for r in rows
    ]


def _fake_solve_via_coupon(calls: list[str]):
    """Unit-test double for solve_via_coupon; never invokes FEMM."""

    def _solve(coupon, target_dir, *, session=None, write_artifacts=True):
        calls.append(coupon.coupon_id)
        return {
            "converged": True,
            "status": "PASSED",
            "solver_version": "FAKE-UNIT-TEST-NO-FEMM",
            "physics": "fake unit-test double (no solver executed)",
            "settings": {"fake": True},
            "problem_info": {"fake": True},
            "analytical": {},
            "metrics": {"geometry_factor_total": 1.2345},
            "limitations": ["fake test double; no FEMM call"],
            "artifacts": {},
            "via_currents_a": [],
            "holes": [],
            "mesh": {"reported_nodes": 1, "reported_elements": 1, "note": "fake mesh for unit test only"},
        }

    return _solve


class TestVerificationDesignUniqueness(unittest.TestCase):
    def test_generated_verification_designs_are_physically_distinct(self):
        verify = verification_designs()
        verify2 = verification2_designs()
        self.assertEqual(len(verify), 5)
        self.assertEqual(len(verify2), 5)
        for d in verify:
            self.assertEqual(d["split"], "VERIFY")
            self.assertEqual(d["family"], "r3_staggered")
            self.assertEqual(d["n_rows"], 3)
            self.assertEqual(d["pattern"], "staggered")
        for d in verify2:
            self.assertEqual(d["split"], "VERIFY2")
            self.assertEqual(d["family"], "r3_staggered")
            self.assertEqual(d["n_rows"], 3)
            self.assertEqual(d["pattern"], "staggered")

        # Every code-defined FEMM design across initial/expansion/verification
        # batches must have a distinct physical signature.
        all_designs = INITIAL_FEMM_DESIGNS + domain_expansion_designs() + verify + verify2
        sigs = [physical_design_signature(d) for d in all_designs]
        self.assertEqual(len(sigs), len(set(sigs)))

        # The old duplicate VERIFY2 point must belong only to VERIFY now.
        old_duplicate = (3, 2, "staggered", 1.2, 1.0)
        verify_keys = {(d["n_rows"], d["n_cols"], d["pattern"], d["pitch_x_mm"], d["pitch_y_mm"]) for d in verify}
        verify2_keys = {(d["n_rows"], d["n_cols"], d["pattern"], d["pitch_x_mm"], d["pitch_y_mm"]) for d in verify2}
        self.assertIn(old_duplicate, verify_keys)
        self.assertNotIn(old_duplicate, verify2_keys)

        # Every verification coupon must pass FemmViaCoupon geometry validation.
        for d in verify + verify2:
            coupon = design_to_coupon(d, d["coupon_id"])
            self.assertGreater(coupon.layout_mm()["length_x_mm"], 0.0)

    def test_verification_designs_unique_against_existing_database(self):
        if not DB.exists():
            self.skipTest("simulation_factory.sqlite not present")
        rows = _read_existing_l2_samples(DB)
        self.assertTrue(rows)
        by_sig: dict[tuple, set[str]] = {}
        for row in rows:
            by_sig.setdefault(physical_design_signature(row["params"]), set()).add(row["split"])

        verify = verification_designs()
        verify2 = verification2_designs()
        verify2_sigs = {physical_design_signature(d) for d in verify2}

        for d in verify2:
            sig = physical_design_signature(d)
            other_splits = by_sig.get(sig, set()) - {"VERIFY2"}
            self.assertFalse(
                other_splits,
                f"VERIFY2 design {d['coupon_id']} duplicates existing DB split(s) {sorted(other_splits)}",
            )

        for d in verify:
            sig = physical_design_signature(d)
            other_splits = by_sig.get(sig, set()) - {"VERIFY"}
            # A pre-fix database can still contain the old VERIFY2 row that
            # duplicated VERIFY #5. Ignore stale VERIFY2 rows that are not part
            # of the current verification2_designs(); a fresh rebuild has none.
            if "VERIFY2" in other_splits and sig not in verify2_sigs:
                other_splits.discard("VERIFY2")
            self.assertFalse(
                other_splits,
                f"VERIFY design {d['coupon_id']} duplicates existing DB split(s) {sorted(other_splits)}",
            )

    def test_verification2_designs_inside_existing_training_feature_box(self):
        if not DB.exists():
            self.skipTest("simulation_factory.sqlite not present")
        rows = _read_existing_l2_samples(DB)
        train = [r for r in rows if r["split"] in ("FIT", "VAL")]
        if not train:
            self.skipTest("no FIT/VAL L2 samples in database")
        feature_rows = [params_to_features(r["params"]) for r in train]
        names = list(feature_rows[0].keys())
        lo = {name: min(f[name] for f in feature_rows) for name in names}
        hi = {name: max(f[name] for f in feature_rows) for name in names}
        for d in verification2_designs():
            features = params_to_features(design_to_params(d))
            for name in names:
                self.assertGreaterEqual(features[name], lo[name] - 1e-12, f"{d['coupon_id']} {name}")
                self.assertLessEqual(features[name], hi[name] + 1e-12, f"{d['coupon_id']} {name}")


class TestPhysicalDesignSignature(unittest.TestCase):
    def setUp(self):
        self.design = {"n_rows": 3, "n_cols": 2, "pattern": "staggered", "pitch_x_mm": 1.2, "pitch_y_mm": 1.0}

    def test_same_physical_design_in_different_representations_matches(self):
        design_extra = dict(
            self.design,
            coupon_id="verify2-r3_staggered-2",
            family="r3_staggered",
            split="VERIFY2",
        )
        params = design_to_params(self.design)
        params["family"] = "r3_staggered"
        params["n_vias"] = 6
        self.assertEqual(len(physical_design_signature(self.design)), 13)
        self.assertEqual(physical_design_signature(self.design), physical_design_signature(design_extra))
        self.assertEqual(physical_design_signature(self.design), physical_design_signature(params))
        self.assertEqual(physical_design_signature(self.design), physical_design_signature(design_to_params(design_extra)))

    def test_every_physical_field_changes_signature(self):
        variants = {
            "n_rows": 2,
            "n_cols": 3,
            "pattern": "rect",
            "pitch_x_mm": 1.3,
            "pitch_y_mm": 1.1,
            "finished_diameter_mm": 0.31,
            "plating_um": 30.0,
            "barrel_length_mm": 1.8,
            "inlet_length_mm": 3.5,
            "pad_width_mm": 6.5,
            "edge_margin_mm": 1.3,
            "copper_thickness_um": 70.0,
            "temp_c": 60.0,
        }
        base = physical_design_signature(self.design)
        for field, value in variants.items():
            changed = dict(self.design)
            changed[field] = value
            self.assertNotEqual(base, physical_design_signature(changed), field)

    def test_layout_scan_pad_width_is_not_confused_with_base_coupon(self):
        layout = dict(self.design, pad_width_mm=6.5)
        self.assertNotEqual(physical_design_signature(self.design), physical_design_signature(layout))


class TestRunFemmJobDuplicateGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SimulationStore(Path(self.tmp.name) / "factory.sqlite")
        self.out_dir = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, design: dict, *, split: str, calls: list[str], allow_duplicate: bool | None = None) -> dict:
        kwargs = {
            "out_dir": self.out_dir,
            "split": split,
            "write_artifacts": False,
        }
        if allow_duplicate is not None:
            kwargs["allow_duplicate"] = allow_duplicate
        fake = _fake_solve_via_coupon(calls)
        with mock.patch("planarmag.experiments.factory.solve_via_coupon", new=fake):
            return run_femm_job(self.store, design, **kwargs)

    def test_cross_split_physical_duplicate_is_blocked_before_solver(self):
        calls: list[str] = []
        base = verification2_designs()[0]
        first = dict(base, coupon_id="dup-seed")
        result = self._run(first, split="VERIFY", calls=calls)
        self.assertEqual(result["status"], "PASSED")
        self.assertEqual(len(calls), 1)

        second = dict(base, coupon_id="dup-attempt", family="r3_staggered")
        with self.assertRaises(ValueError) as ctx:
            self._run(second, split="VERIFY2", calls=calls)
        self.assertEqual(len(calls), 1, "solver double must not be called for a blocked duplicate")
        message = str(ctx.exception)
        self.assertIn("duplicate physical design", message)
        self.assertIn("VERIFY", message)
        self.assertIn("allow_duplicate=True", message)
        self.assertEqual(self.store.get_samples(split="VERIFY2"), [])
        self.assertIsNone(self.store.get_run("femm-dup-attempt"))

    def test_allow_duplicate_true_and_find_physical_duplicates(self):
        calls: list[str] = []
        base = verification2_designs()[0]
        self._run(dict(base, coupon_id="seed-fit"), split="FIT", calls=calls)
        self._run(dict(base, coupon_id="dup-val"), split="VAL", calls=calls, allow_duplicate=True)
        self.assertEqual(len(calls), 2)

        duplicates = find_physical_duplicates(self.store)
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(duplicates[0]["splits"], ["FIT", "VAL"])
        self.assertEqual({s["split"] for s in duplicates[0]["samples"]}, {"FIT", "VAL"})
        self.assertEqual(duplicates[0]["signature"], physical_design_signature(base))

        # A physical design that exists only in the SAME split can be re-run
        # without allow_duplicate (it does not collide with another split).
        same_split_only = verification2_designs()[3]
        self._run(dict(same_split_only, coupon_id="fit-only-1"), split="FIT", calls=calls)
        self._run(dict(same_split_only, coupon_id="fit-only-2"), split="FIT", calls=calls)
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(find_physical_duplicates(self.store)), 1)

    def test_different_physical_parameter_is_not_flagged(self):
        calls: list[str] = []
        base = verification2_designs()[0]
        self._run(dict(base, coupon_id="base-fit"), split="FIT", calls=calls)
        changed = dict(base, coupon_id="changed-pitch", pitch_x_mm=1.2)
        result = self._run(changed, split="VERIFY2", calls=calls)
        self.assertEqual(result["status"], "PASSED")
        self.assertEqual(len(calls), 2)
        self.assertEqual(find_physical_duplicates(self.store), [])

    def test_layout_scan_pad_width_is_not_flagged(self):
        calls: list[str] = []
        base = {
            "n_rows": 3,
            "n_cols": 2,
            "pattern": "staggered",
            "pitch_x_mm": 1.2,
            "pitch_y_mm": 1.0,
            "coupon_id": "base-fit",
        }
        self._run(base, split="FIT", calls=calls)
        layout = dict(base, coupon_id="layout-pad65", pad_width_mm=6.5)
        result = self._run(layout, split="LAYOUT_SCAN", calls=calls)
        self.assertEqual(result["status"], "PASSED")
        self.assertEqual(len(calls), 2)
        self.assertEqual(find_physical_duplicates(self.store), [])


if __name__ == "__main__":
    unittest.main()
