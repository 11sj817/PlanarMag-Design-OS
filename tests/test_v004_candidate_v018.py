"""Read-only validation of the V0.1.8 isolated v004 research-candidate experiment.

These tests never run FEMM and never modify the main database, the frozen v003
artifacts, the v015/v016/v017 check artifacts or any history.  They validate the
candidate artifact schema, uniqueness against the main DB and prior checks,
group-split leakage guards, replay candidate and frozen v003 predictions in
memory, and exercise the pure helper functions of the v018 module.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sqlite3
import unittest
from pathlib import Path

import numpy as np

from planarmag.core.io import sha256_file
from planarmag.experiments.domain import build_raw_param_domain, evaluate_domain
from planarmag.experiments.features import FEATURE_NAMES, feature_vector, physical_design_hash
from planarmag.experiments.models import load_predictor, predict_with_std, regression_metrics
from planarmag.experiments.v018_candidate import (
    CANDIDATE_STATUS,
    MODEL_ID,
    V004_FEATURE_NAMES,
    assert_group_disjoint,
    build_effective_joint_support,
    check_candidate_joint_support,
    evaluate_candidate_domain,
    evaluate_candidate_gate,
    metrics_by_group,
    research_point_verdict,
    resolve_candidate_status,
    staggered_effective,
    v004_feature_vector,
)
from planarmag.solvers.femm.adapter import FemmViaCoupon

ROOT = Path(__file__).resolve().parents[1]
ART_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v004_candidate"
EVAL_PATH = ART_DIR / "evaluation.json"
META_PATH = ART_DIR / "metadata.json"
MANIFEST_PATH = ART_DIR / "artifact_manifest.json"
MODEL_PATH = ART_DIR / "model.joblib"
MD_PATH = ROOT / "docs" / "research" / "v004_candidate_v018.md"
V003_DIR = ROOT / "artifacts" / "models" / MODEL_ID / "v003"
DB_PATH = ROOT / "databases" / "simulation_factory.sqlite"
SCRIPT_PATH = ROOT / "scripts" / "run_v004_candidate_v018.py"
REF_PATHS = {
    "ood_family_check_v015.json": ROOT / "artifacts" / "models" / MODEL_ID / "ood_family_check_v015.json",
    "independent_family_check_v016.json": ROOT / "artifacts" / "models" / MODEL_ID / "independent_family_check_v016.json",
    "additional_heldout_check_v017.json": ROOT / "artifacts" / "models" / MODEL_ID / "additional_heldout_check_v017.json",
}
TMP_ROOT = Path(r"D:\Temp\19863\opencode\v018_v004_tmp")
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")

EXPECTED_MAIN_DB_SHA = "3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c"
EXPECTED_V003_SHA = {
    "model.joblib": "ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593",
    "metadata.json": "97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d",
    "evaluation.json": "f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999",
    "evaluation_verify.json": "9b9a4040ee79ff77ef92b1fafa6c4fd5718c38e9ab5f4b11b96078761703eaf1",
    "evaluation_verify2.json": "7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e",
    "artifact_manifest.json": "a8b82fd654973e433aff97895d03955c35b99f17864a430bc9ab7868e66cdb74",
}
EXPECTED_REF_SHA = {
    "ood_family_check_v015.json": "ae3e5bb15083e27bf7079cbda6031fa5629b10223bdcbe485a793c2c60b36666",
    "independent_family_check_v016.json": "38de48e311ce572f9074b2657f2c919bd3bf936cea0168d60874ab08914db886",
    "additional_heldout_check_v017.json": "d4e596408388cad71882d22168f92d27a306f352460299a2c1fb99301d2e7639",
}
FIXED_RAW = {
    "finished_diameter_mm": 0.30,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "pad_width_mm": 4.0,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
}

EXPECTED_POINTS = {
    "T01": dict(split="V004_FIT", family="r1_rect", coupon_id="v018-t01-r1c2-rect-p1.3x1.1", n_rows=1, n_cols=2, pattern="rect", pitch_x_mm=1.3, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.2016463296393893, physical_design_hash="84e5a9032d057630e04f1b50c06c68fe3326bf63f32b038aecf7c6438984fd13", hole_layout_signature="cbf377cb3d59ead6dc2c59236330c40d3052184ce5701f384e7a44042470f494"),
    "T02": dict(split="V004_FIT", family="r1_rect", coupon_id="v018-t02-r1c4-rect-p1.1x1.0", n_rows=1, n_cols=4, pattern="rect", pitch_x_mm=1.1, pitch_y_mm=1.0, pad_width_mm=4.0, k_target=1.519969428832458, physical_design_hash="e0570c5c928b2993018b883f2b8a14eaa821e202ff568edb23e064bb5753d942", hole_layout_signature="e04cebfd3dcd0d89696dd1900475efbc053aac611df1c8d83b7ad6af72992262"),
    "T03": dict(split="V004_FIT", family="r2_rect", coupon_id="v018-t03-r2c2-rect-p1.3x1.1", n_rows=2, n_cols=2, pattern="rect", pitch_x_mm=1.3, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.2381306392977267, physical_design_hash="d38c0e7f1b6e1658dba02f696d7cf0b7a1ccbd72cf891382bdf8a761ed1766da", hole_layout_signature="8e85e89ffe1a618e6ee357e9ec9a9bbd0c0b4f27ee962afd32926239b1cda3dd"),
    "T04": dict(split="V004_FIT", family="r2_rect", coupon_id="v018-t04-r2c4-rect-p1.1x1.0", n_rows=2, n_cols=4, pattern="rect", pitch_x_mm=1.1, pitch_y_mm=1.0, pad_width_mm=4.0, k_target=1.511018508103053, physical_design_hash="48d900fcaa531d27ac81d536e099f7921624642e580b7f8fbaf35b50380e105d", hole_layout_signature="7f7460e9f38c99e7a3e0ce3d3ce02c0b2b2080394702b9e2f45185c235c3e597"),
    "T05": dict(split="V004_FIT", family="r2_staggered", coupon_id="v018-t05-r2c3-staggered-p1.3x1.1", n_rows=2, n_cols=3, pattern="staggered", pitch_x_mm=1.3, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.5359574643036722, physical_design_hash="57d83f9d8d5e4da6445988f0304d4b03b5207b2df30a73dd74b7c419c4c91157", hole_layout_signature="59c963a202ec0101bca8fd2af81f54e360dc9a668fb81f6947ac820818bae619"),
    "T06": dict(split="V004_FIT", family="r2_staggered", coupon_id="v018-t06-r2c4-staggered-p1.1x1.0", n_rows=2, n_cols=4, pattern="staggered", pitch_x_mm=1.1, pitch_y_mm=1.0, pad_width_mm=4.0, k_target=1.6174258121817893, physical_design_hash="7fbb26a4b70015ea3a057d77e4347ac59693d5ee27690bbb549af6e5e1e20cde", hole_layout_signature="30736981036675994f1cabb30f6860d729bcd4a8511801332ca374a1c1b9e0c2"),
    "T07": dict(split="V004_FIT", family="r3_rect", coupon_id="v018-t07-r3c2-rect-p1.3x1.1", n_rows=3, n_cols=2, pattern="rect", pitch_x_mm=1.3, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.2493848908918523, physical_design_hash="0865352e439e4b57ad1e6caf38a5bad0d9634f75554d07d66d914f33976aa3a0", hole_layout_signature="8bfa460012f339bc3e4fac43d64e5472ef3aae9374db58545a7aac62afac225c"),
    "T08": dict(split="V004_FIT", family="r3_rect", coupon_id="v018-t08-r3c4-rect-p1.1x1.0", n_rows=3, n_cols=4, pattern="rect", pitch_x_mm=1.1, pitch_y_mm=1.0, pad_width_mm=4.0, k_target=1.4729919410440968, physical_design_hash="8045ccbf985880833a1046b6ffc86359368d4f3c87c82163d6fcc570c9f394b7", hole_layout_signature="36e7a29953726eee2afb3fd69748f13cf907367c40ecc1fcf89fed3e1ef73528"),
    "V01": dict(split="V004_VAL", family="r1_staggered", coupon_id="v018-v01-r1c2-staggered-p1.1x1.1", n_rows=1, n_cols=2, pattern="staggered", pitch_x_mm=1.1, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.1853881786156442, physical_design_hash="ef34075b39aee2cddeaaf8f89144188828ff413e530db675c742c036d8c2147d", hole_layout_signature="8b0d0f82cb3ebf45498da8afb10b11936e022b8ba3dcfafa288fd8d9a5d436fb"),
    "V02": dict(split="V004_VAL", family="r1_staggered", coupon_id="v018-v02-r1c3-staggered-p1.1x1.0", n_rows=1, n_cols=3, pattern="staggered", pitch_x_mm=1.1, pitch_y_mm=1.0, pad_width_mm=4.0, k_target=1.3579499322554844, physical_design_hash="9f4975cca8cc2cd4fde10fd4fe8bf225a299c33cf06556dba2dd843539d77018", hole_layout_signature="b92b323ddc54de3f3acea8b0eba449bee4a5555e823b2e9b770a02670f8b8402"),
    "V03": dict(split="V004_VAL", family="r1_staggered", coupon_id="v018-v03-r1c3-staggered-p1.3x1.2", n_rows=1, n_cols=3, pattern="staggered", pitch_x_mm=1.3, pitch_y_mm=1.2, pad_width_mm=4.0, k_target=1.394435019088812, physical_design_hash="346033677cd178b348c3b4806a09c8b15c05728c5c6886c1fc9ae01cee687286", hole_layout_signature="62ecb221f19c7a63dbb6d07111b872017ff4d112acbdd5aabf83d013aa136c7a"),
    "V04": dict(split="V004_VAL", family="r1_staggered", coupon_id="v018-v04-r1c4-staggered-p1.4x1.2", n_rows=1, n_cols=4, pattern="staggered", pitch_x_mm=1.4, pitch_y_mm=1.2, pad_width_mm=4.0, k_target=1.5933103027219018, physical_design_hash="8d56b06ebbf8740144018be048cbde0bc6f498387f79e718cac5bdf0083ca020", hole_layout_signature="c711ee04d82f5372d50efe345beac14b579aaf06145d3693234f84acd868a8e4"),
    "S01": dict(split="V004_TEST", family="r3_staggered", coupon_id="v018-s01-r3c3-staggered-p1.1x1.1", n_rows=3, n_cols=3, pattern="staggered", pitch_x_mm=1.1, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.4823465120922434, physical_design_hash="810d568ce83dd258c9f87de023cab52ded36acf7c40e58c5d8d1ec3cbfa196be", hole_layout_signature="70d7c73158ac2d48acd805529868946a4da9609e21fe9b6d0facc83b92bdf112"),
    "S02": dict(split="V004_TEST", family="r3_staggered", coupon_id="v018-s02-r3c4-staggered-p1.3x1.1", n_rows=3, n_cols=4, pattern="staggered", pitch_x_mm=1.3, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.6179114100848622, physical_design_hash="3b0ec20eba1ec722c77909de4c1e6ece07aedb6d80d3c3f3a5d0324c1cef5a80", hole_layout_signature="6460333ea0ff7101edac6314704e6d6e785cf6c9f963384366d5002c86196445"),
    "S03": dict(split="V004_TEST", family="r3_staggered", coupon_id="v018-s03-r3c2-staggered-p1.1x1.2", n_rows=3, n_cols=2, pattern="staggered", pitch_x_mm=1.1, pitch_y_mm=1.2, pad_width_mm=4.0, k_target=1.314432247951633, physical_design_hash="200f08dc7f142262d424cf84f4baaa1c8a3fb5f1278263bccf47974d2be97d1f", hole_layout_signature="f99246e5127c5ad38d91e85bddd5fad344ae5ca4f10aca1073735e0d0355340e"),
    "S04": dict(split="V004_TEST", family="r3_staggered", coupon_id="v018-s04-r3c3-staggered-p1.1x1.0", n_rows=3, n_cols=3, pattern="staggered", pitch_x_mm=1.1, pitch_y_mm=1.0, pad_width_mm=4.0, k_target=1.490165304164219, physical_design_hash="2ff6cd602a0854c0a389962694b429b03bce3e3631010c58bd51c467b58fae32", hole_layout_signature="5bdad083a993ae7d1bc6ab43434bc34881a740d3ae1fb45ceeada9afecf4d22b"),
    "O01": dict(split="V004_OOD_CONTROL", family="r4_staggered", coupon_id="v018-o01-r4c2-staggered-p1.1x1.1", n_rows=4, n_cols=2, pattern="staggered", pitch_x_mm=1.1, pitch_y_mm=1.1, pad_width_mm=4.0, k_target=1.341537082891761, physical_design_hash="c6f667904ccb3aa206810ac493e5a74e73f0a17bcba7da1c5d4d5972a90bb541", hole_layout_signature="2a1328e9feeb6462e7b6a1a5df0c06b763870c4f4322a6179eba6b44a9d1157b"),
    "O02": dict(split="V004_OOD_CONTROL", family="r4_staggered", coupon_id="v018-o02-r4c3-staggered-p1.2x1.0", n_rows=4, n_cols=3, pattern="staggered", pitch_x_mm=1.2, pitch_y_mm=1.0, pad_width_mm=4.0, k_target=1.50077906709198, physical_design_hash="ce389308e6f6396f89ece2f5870db4c6ea992cc7804b5d2c972c1d96a1b5f875", hole_layout_signature="d536db53cdc5d61fd4d3dcab9751444e1f6fc74158f081ad2ef7c606f1a563dc"),
}


def _load_script_module():
    spec = importlib.util.spec_from_file_location("run_v004_candidate_v018_under_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


SCRIPT = _load_script_module()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_main_db_l2_rows() -> list[dict]:
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        rows = con.execute(
            "SELECT s.sample_id, s.params_json, s.target_value, s.split, s.group_id "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id "
            "WHERE s.target_name = 'geometry_factor_total' AND s.tier = 'L2_FEMM_2D' "
            "AND s.solver = 'FEMM_CURRENT_FLOW' AND r.status = 'PASSED' "
            "ORDER BY s.split, s.group_id, s.sample_id"
        ).fetchall()
    finally:
        con.close()
    return [
        {
            "sample_id": r["sample_id"],
            "params": json.loads(r["params_json"]),
            "target_value": float(r["target_value"]),
            "split": r["split"],
            "group_id": r["group_id"],
        }
        for r in rows
    ]


def _read_all_main_samples() -> list[dict]:
    uri = DB_PATH.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        rows = con.execute("SELECT sample_id, tier, split, group_id, params_json FROM samples ORDER BY sample_id").fetchall()
        models = con.execute("SELECT model_id, version, status, model_type FROM models ORDER BY model_id, version").fetchall()
    finally:
        con.close()
    return [
        {"sample_id": r["sample_id"], "tier": r["tier"], "split": r["split"], "group_id": r["group_id"], "params": json.loads(r["params_json"])}
        for r in rows
    ], [dict(m) for m in models]


def _linear_reference_designs() -> list[dict]:
    refs = []
    for name, path in REF_PATHS.items():
        data = _read_json(path)
        if name == "ood_family_check_v015.json":
            params = (data.get("ood_design") or {}).get("params")
            if params:
                refs.append({"source": name, "point_id": "ood", "params": params})
        else:
            for d in data.get("designs", []):
                refs.append({"source": name, "point_id": str(d.get("point_id")), "params": d["params"]})
    return refs


def _params_from_design_record(rec_or_design: dict) -> dict:
    p = rec_or_design["params"]
    return dict(p)


class PureHelperTests(unittest.TestCase):
    def test_staggered_effective_physics(self):
        self.assertEqual(staggered_effective({"n_rows": 1, "n_cols": 2, "pattern": "staggered"}), 0.0)
        self.assertEqual(staggered_effective({"n_rows": 1, "n_cols": 2, "pattern": "rect"}), 0.0)
        self.assertEqual(staggered_effective({"n_rows": 2, "n_cols": 2, "pattern": "staggered"}), 1.0)
        self.assertEqual(staggered_effective({"n_rows": 3, "n_cols": 4, "pattern": "staggered"}), 1.0)
        self.assertEqual(staggered_effective({"n_rows": 4, "n_cols": 2, "pattern": "rect"}), 0.0)
        with self.assertRaises(ValueError):
            staggered_effective({"n_rows": 2, "n_cols": 2, "pattern": "other"})

    def test_v004_features_degenerate_twin_identical_but_legacy_differs(self):
        base = {"n_rows": 1, "n_cols": 3, "n_vias": 3, "pattern": "staggered", "pitch_x_mm": 1.1, "pitch_y_mm": 1.0, **FIXED_RAW}
        twin = dict(base)
        twin["pattern"] = "rect"
        self.assertEqual(v004_feature_vector(base, V004_FEATURE_NAMES), v004_feature_vector(twin, V004_FEATURE_NAMES))
        self.assertNotEqual(feature_vector(base, FEATURE_NAMES), feature_vector(twin, FEATURE_NAMES))
        fv = dict(zip(V004_FEATURE_NAMES, v004_feature_vector(base, V004_FEATURE_NAMES)))
        self.assertEqual(fv["staggered_effective"], 0.0)
        self.assertNotIn("staggered", V004_FEATURE_NAMES)
        self.assertEqual(len(V004_FEATURE_NAMES), 8)

    def test_effective_joint_support_rule(self):
        r1_rect = {"n_rows": 1, "n_cols": 2, "pattern": "rect", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}
        r2_stag = {"n_rows": 2, "n_cols": 2, "pattern": "staggered", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}
        support = build_effective_joint_support([r1_rect, r2_stag])
        self.assertTrue(support["effective_n_rows_le_1_supported"])
        self.assertEqual(support["degenerate_staggered_training_row_count"], 0)
        self.assertTrue(support["degenerate_staggered_resolved_by_rect_twin"])
        query = {"n_rows": 1, "n_cols": 2, "pattern": "staggered", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}
        chk = check_candidate_joint_support(support, [query, r2_stag])
        self.assertEqual(chk["joint_feature_in_domain"], [True, True])
        self.assertTrue(chk["joint_feature_details"][0]["degenerate_staggered_effective_equivalent_to_rect"])
        # Without n_rows<=1 support the degenerate staggered query is rejected.
        bad = build_effective_joint_support([r2_stag])
        chk_bad = check_candidate_joint_support(bad, [query])
        self.assertFalse(chk_bad["joint_feature_in_domain"][0])
        self.assertIn("degenerate_staggered_unsupported_effective_rect_twin", chk_bad["joint_feature_outside"][0])
        # Unsupported/unknown support is conservative.
        chk_none = check_candidate_joint_support(None, [query])
        self.assertFalse(chk_none["joint_feature_in_domain"][0])

    def test_candidate_domain_in_and_out(self):
        def _with_vias(p: dict) -> dict:
            out = dict(p)
            out["n_vias"] = int(out["n_rows"]) * int(out["n_cols"])
            return out

        rows = [
            _with_vias({"n_rows": 1, "n_cols": 2, "pattern": "rect", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}),
            _with_vias({"n_rows": 2, "n_cols": 2, "pattern": "rect", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}),
            _with_vias({"n_rows": 2, "n_cols": 2, "pattern": "staggered", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}),
            _with_vias({"n_rows": 3, "n_cols": 2, "pattern": "rect", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}),
        ]
        X = np.array([v004_feature_vector(p, V004_FEATURE_NAMES) for p in rows], dtype=float)
        q_stag = _with_vias({"n_rows": 1, "n_cols": 2, "pattern": "staggered", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW})
        q_ood = _with_vias({"n_rows": 4, "n_cols": 2, "pattern": "staggered", "pitch_x_mm": 1.1, "pitch_y_mm": 1.1, **FIXED_RAW})
        q_plating = dict(q_stag)
        q_plating["plating_um"] = 30.0
        Xq = np.array([v004_feature_vector(p, V004_FEATURE_NAMES) for p in (q_stag, q_ood, q_plating)], dtype=float)
        dom = evaluate_candidate_domain(X, V004_FEATURE_NAMES, Xq, train_params=rows, query_params=[q_stag, q_ood, q_plating])
        self.assertEqual(dom["in_domain"], [True, False, False])
        self.assertTrue(dom["joint_feature_in_domain"][0])
        self.assertIn("n_rows", dom["raw_param_outside"][1])
        self.assertIn("plating_um", dom["raw_param_outside"][2])
        self.assertEqual(dom["decisions"][0], "IN_DOMAIN")
        self.assertEqual(dom["fallback_to_real_simulation"], [False, True, True])

    def test_assert_group_disjoint_guards(self):
        a = {"n_rows": 1, "n_cols": 2, "pattern": "rect", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}
        b = {"n_rows": 2, "n_cols": 2, "pattern": "staggered", "pitch_x_mm": 1.2, "pitch_y_mm": 1.2, **FIXED_RAW}
        ok = assert_group_disjoint(
            {"fit": [{"sample_id": "s1", "group_id": "r1_rect", "params": a}], "test": [{"sample_id": "s2", "group_id": "r2_staggered", "params": b}]}
        )
        self.assertTrue(ok["pairwise_disjoint"])
        with self.assertRaises(ValueError):
            assert_group_disjoint(
                {"fit": [{"sample_id": "s1", "group_id": "r1_rect", "params": a}], "test": [{"sample_id": "s1", "group_id": "r2_staggered", "params": b}]}
            )
        with self.assertRaises(ValueError):
            assert_group_disjoint(
                {"fit": [{"sample_id": "s1", "group_id": "r1_rect", "params": a}], "test": [{"sample_id": "s2", "group_id": "r1_rect", "params": b}]}
            )
        with self.assertRaises(ValueError):
            assert_group_disjoint(
                {"fit": [{"sample_id": "s1", "group_id": "r1_rect", "params": a}], "test": [{"sample_id": "s2", "group_id": "r2_staggered", "params": a}]}
            )

    def test_gate_verdict_and_status_pure(self):
        good_val = {"max_abs_rel_error_pct": 0.3, "mape_pct": 0.2}
        good_test = {"max_abs_rel_error_pct": 1.2, "mape_pct": 0.4}
        kw = dict(
            femm_all_verified=True, n_new_points=18, integrity_ok=True, cleanup_ok=True, no_leakage=True,
            val_n=4, val_domain_coverage=1.0, val_metrics=good_val,
            test_n=18, test_domain_coverage=1.0, test_metrics=good_test,
            ood_control_n=2, ood_control_coverage=0.0,
        )
        g = evaluate_candidate_gate(**kw)
        self.assertTrue(g["pass"])
        self.assertEqual(resolve_candidate_status(g["pass"]), CANDIDATE_STATUS)
        self.assertEqual(resolve_candidate_status(False), "FAILED")
        for key, bad_value in (
            ("femm_all_verified", False),
            ("integrity_ok", False),
            ("cleanup_ok", False),
            ("no_leakage", False),
            ("val_domain_coverage", 0.75),
            ("ood_control_coverage", 1.0),
        ):
            k2 = dict(kw)
            k2[key] = bad_value
            self.assertFalse(evaluate_candidate_gate(**k2)["pass"], msg=key)
        k3 = dict(kw)
        k3["val_metrics"] = {"max_abs_rel_error_pct": 2.5, "mape_pct": 0.2}
        self.assertFalse(evaluate_candidate_gate(**k3)["pass"])
        k4 = dict(kw)
        k4["test_metrics"] = {"max_abs_rel_error_pct": 1.0, "mape_pct": float("nan")}
        self.assertFalse(evaluate_candidate_gate(**k4)["pass"])
        self.assertEqual(research_point_verdict(True, True, 0.01), "IN_DOMAIN_PASS")
        self.assertEqual(research_point_verdict(True, True, 0.05), "IN_DOMAIN_LARGE_DEVIATION")
        self.assertEqual(research_point_verdict(False, True, 0.0), "OOD_REJECTED")
        self.assertEqual(research_point_verdict(True, False, 0.0), "FEMM_FAILED")
        m = metrics_by_group([{"family": "a", "actual": 1.0, "predicted": 1.0}, {"family": "a", "actual": 2.0, "predicted": 2.0}])
        self.assertEqual(m["a"]["n"], 2)
        self.assertAlmostEqual(m["a"]["rmse"], 0.0)

    def test_script_layout_and_geometry_pure(self):
        spec_v = next(s for s in SCRIPT.POINT_SPECS if s["point_id"] == "V01")
        spec_t = next(s for s in SCRIPT.POINT_SPECS if s["point_id"] == "T01")
        cv = SCRIPT.build_coupon(spec_v)
        gv = SCRIPT.geometry_validation(cv)
        self.assertTrue(gv["all_geometry_checks_pass"])
        self.assertEqual(gv["layout"]["n_holes"], 2)
        self.assertEqual(SCRIPT.layout_signature(gv["layout"]), EXPECTED_POINTS["V01"]["hole_layout_signature"])
        # r1_staggered layout equals rect twin of same dims (different from T01 geometry).
        rect_twin = FemmViaCoupon(
            coupon_id="twin", n_rows=1, n_cols=2, pitch_x_m=1.1e-3, pitch_y_m=1.1e-3,
            finished_diameter_m=0.3e-3, plating_thickness_m=25e-6, barrel_length_m=1.6e-3,
            inlet_length_m=3.0e-3, pad_width_m=4.0e-3, edge_margin_m=1.2e-3,
            copper_thickness_m=35e-6, pattern="rect", temp_c=20.0,
        )
        self.assertEqual(SCRIPT.layout_signature(gv["layout"]), SCRIPT.layout_signature(rect_twin.layout_mm()))
        self.assertNotEqual(EXPECTED_POINTS["V01"]["hole_layout_signature"], EXPECTED_POINTS["T01"]["hole_layout_signature"])
        ct = SCRIPT.build_coupon(spec_t)
        self.assertTrue(SCRIPT.geometry_validation(ct)["all_geometry_checks_pass"])


class ArtifactSchemaIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = _read_json(EVAL_PATH)
        cls.meta = _read_json(META_PATH)
        cls.manifest = _read_json(MANIFEST_PATH)
        cls.md_text = MD_PATH.read_text(encoding="utf-8")

    def test_artifacts_exist_compact_and_manifest_hashes_match(self):
        for p in (EVAL_PATH, META_PATH, MANIFEST_PATH, MODEL_PATH, MD_PATH):
            self.assertTrue(p.exists(), msg=str(p))
        actual_files = sorted(p for p in ART_DIR.iterdir() if p.is_file())
        total_bytes = sum(p.stat().st_size for p in actual_files)
        self.assertLess(total_bytes, MAX_ARTIFACT_BYTES)
        self.assertLess(self.manifest["total_listed_bytes"], MAX_ARTIFACT_BYTES)
        listed = {f["name"]: f for f in self.manifest["files"]}
        expected_names = {p.name for p in actual_files if p.name != MANIFEST_PATH.name}
        self.assertEqual(set(listed), expected_names)
        self.assertIn("model.joblib", listed)
        self.assertIn("metadata.json", listed)
        self.assertIn("evaluation.json", listed)
        for name, entry in listed.items():
            p = ART_DIR / name
            self.assertEqual(entry["size_bytes"], p.stat().st_size, msg=name)
            self.assertEqual(entry["sha256"], sha256_file(p), msg=name)
            self.assertRegex(entry["sha256"], HEX64)
        self.assertEqual(self.manifest["total_listed_bytes"], sum(f["size_bytes"] for f in listed.values()))
        cand_files = self.data["candidate_model"]["files"]
        self.assertEqual(cand_files["model.joblib"]["sha256"], sha256_file(MODEL_PATH))
        self.assertEqual(cand_files["model.joblib"]["size_bytes"], MODEL_PATH.stat().st_size)
        self.assertEqual(cand_files["metadata.json"]["sha256"], sha256_file(META_PATH))
        self.assertEqual(self.data["candidate_model"]["artifact_dir"], "artifacts/models/via-coupon-kgeom-dc/v004_candidate")
        self.assertTrue(self.manifest["post_write_integrity"]["all_core_unchanged"])
        self.assertTrue(self.manifest["post_write_integrity"]["main_db_unchanged"])
        self.assertTrue(self.manifest["post_write_integrity"]["v003_files_unchanged"])
        self.assertFalse((ART_DIR / "evaluation.json.eval").exists())

    def test_status_release_and_scope(self):
        d = self.data
        self.assertEqual(d["check_id"], "v004_candidate_v018")
        self.assertEqual(d["status"], "CANDIDATE_RESEARCH_ONLY")
        self.assertEqual(d["status_subtype"], "ALL_PREREGISTERED_RESEARCH_GATES_PASSED_CANDIDATE_ONLY")
        self.assertEqual(d["hardware_status"], "NOT_RELEASED")
        self.assertEqual(d["release_status"], "NOT_RELEASED_NOT_PROMOTED")
        self.assertFalse(d["main_db_written"])
        self.assertFalse(d["v003_modified"])
        self.assertFalse(d["candidate_promoted"])
        self.assertTrue(d["gate"]["pass"])
        self.assertTrue(all(d["gate"]["checks"].values()))
        self.assertEqual(self.meta["status"], CANDIDATE_STATUS)
        self.assertEqual(self.meta["release_status"], "NOT_RELEASED_NOT_PROMOTED")
        self.assertEqual(self.meta["model_id"], MODEL_ID)
        self.assertEqual(self.meta["version"], "v004-candidate")
        self.assertEqual(self.meta["model_type"], "gpr")
        self.assertIn("CANDIDATE_RESEARCH_ONLY", self.meta["status_scope"])
        self.assertIn("NOT", self.meta["status_scope"] + self.meta["release_status"])

    def test_model_metadata_schema_and_load(self):
        m = self.meta
        required = {
            "model_id", "version", "status", "release_status", "target_name", "model_type", "hyperparameters",
            "feature_names", "feature_transform", "physics_equation", "data_hash", "training_sample_ids",
            "validation_sample_ids", "test_sample_ids", "ood_control_sample_ids", "training_groups",
            "validation_groups", "test_groups", "ood_control_groups", "refit_on_validation_or_test",
            "train_metrics", "validation_metrics_holdout", "test_metrics_independent", "candidate_comparison",
            "native_std", "applicability_domain", "raw_param_domain", "joint_feature_support", "seed", "sklearn_version",
        }
        self.assertTrue(required.issubset(set(m)))
        self.assertEqual(m["target_name"], "geometry_factor_total")
        self.assertEqual(m["feature_names"], V004_FEATURE_NAMES)
        self.assertEqual(m["base_feature_names"], FEATURE_NAMES)
        self.assertFalse(m["refit_on_validation_or_test"])
        self.assertRegex(m["data_hash"], HEX64)
        self.assertEqual(len(m["training_sample_ids"]), 40)
        self.assertEqual(len(m["validation_sample_ids"]), 4)
        self.assertEqual(len(m["test_sample_ids"]), 18)
        self.assertEqual(len(m["ood_control_sample_ids"]), 2)
        self.assertEqual(m["training_groups"], ["r1_rect", "r2_rect", "r2_staggered", "r3_rect"])
        self.assertEqual(m["validation_groups"], ["r1_staggered"])
        self.assertEqual(m["test_groups"], ["r3_staggered"])
        self.assertEqual(m["ood_control_groups"], ["r4_staggered"])
        self.assertFalse(set(m["validation_sample_ids"]) & set(m["training_sample_ids"]))
        self.assertFalse(set(m["test_sample_ids"]) & set(m["training_sample_ids"]))
        self.assertFalse(set(m["ood_control_sample_ids"]) & set(m["training_sample_ids"]))
        self.assertFalse(set(m["test_sample_ids"]) & set(m["validation_sample_ids"]))
        types = {c["model_type"] for c in m["candidate_comparison"]}
        self.assertTrue({"physics_baseline", "ridge_linear", "ridge_poly2", "gpr", "bootstrap_ridge_poly2"} <= types)
        model, meta_loaded = load_predictor(ART_DIR)
        self.assertEqual(meta_loaded, m)
        self.assertEqual(meta_loaded["model_type"], m["model_type"])
        self.assertTrue(hasattr(model, "predict"))
        # metadata vs evaluation consistency
        self.assertEqual(self.data["candidate_model"]["model_type"], m["model_type"])
        self.assertEqual(self.data["candidate_model"]["data_hash"], m["data_hash"])
        self.assertEqual(self.data["candidate_model"]["status"], CANDIDATE_STATUS)
        self.assertEqual(self.data["candidate_evaluation"]["train_metrics_in_sample"], m["train_metrics"])
        self.assertEqual(self.data["candidate_evaluation"]["validation_r1_staggered"]["metrics"], m["validation_metrics_holdout"])
        self.assertEqual(self.data["candidate_evaluation"]["test_r3_staggered"]["metrics"], m["test_metrics_independent"])

    def test_markdown_sections(self):
        md = self.md_text
        for marker in (
            "V0.1.8", "CANDIDATE_RESEARCH_ONLY", "NOT_RELEASED", "KI-14", "r1_staggered", "r3_staggered",
            "r4_staggered", "v003", "FEMM", "清理", "限制", "SHA-256", "主 DB", "staggered_effective",
        ):
            self.assertIn(marker, md, msg=marker)
        self.assertIn("## 6. KI-14 是否修复与是否牺牲其他族", md)
        self.assertIn("官方 KI-14", md)


class MainDbAndV003ReadOnlyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = _read_json(EVAL_PATH)
        cls.meta = _read_json(META_PATH)

    def test_main_db_and_v003_and_reference_hashes_unchanged(self):
        self.assertEqual(sha256_file(DB_PATH), EXPECTED_MAIN_DB_SHA)
        self.assertEqual(DB_PATH.stat().st_size, 565248)
        for name, expected in EXPECTED_V003_SHA.items():
            self.assertEqual(sha256_file(V003_DIR / name), expected, msg=f"v003/{name}")
        for name, expected in EXPECTED_REF_SHA.items():
            self.assertEqual(sha256_file(REF_PATHS[name]), expected, msg=name)
        integrity = self.data["integrity"]
        self.assertTrue(integrity["main_db_v003_reference_unchanged"])
        self.assertEqual(integrity["pre"]["main_db"]["sha256"], EXPECTED_MAIN_DB_SHA)
        self.assertEqual(integrity["post_work_before_artifact_writes"]["main_db"]["sha256"], EXPECTED_MAIN_DB_SHA)
        self.assertEqual(integrity["pre"]["main_db"], integrity["post_work_before_artifact_writes"]["main_db"])
        self.assertEqual(integrity["pre"]["v003_files"], integrity["post_work_before_artifact_writes"]["v003_files"])
        for name, expected in EXPECTED_V003_SHA.items():
            self.assertEqual(integrity["pre"]["v003_files"][name]["sha256"], expected)
        for name, expected in EXPECTED_REF_SHA.items():
            self.assertEqual(integrity["pre"]["reference_artifacts"][name]["sha256"], expected)
        self.assertFalse(integrity["v003_refit"])
        self.assertFalse(integrity["v003_files_written"])
        self.assertFalse(integrity["main_db_written"])
        self.assertFalse(integrity["model_status_changed_in_main_db"])
        self.assertFalse(integrity["candidate_registered_in_main_db"])
        self.assertEqual(integrity["v003_model_status_in_main_db_readonly"], "RELEASED_RESEARCH")
        self.assertEqual(self.data["db_readonly_census"]["sha256_before"], EXPECTED_MAIN_DB_SHA)
        self.assertEqual(self.data["db_readonly_census"]["sha256_after"], EXPECTED_MAIN_DB_SHA)
        self.assertTrue(self.data["db_readonly_census"]["unchanged"])

    def test_readonly_census_replay_and_no_candidate_in_db(self):
        l2 = _read_main_db_l2_rows()
        samples, models = _read_all_main_samples()
        self.assertEqual(len(l2), 58)
        self.assertEqual(len(samples), 82)
        census = self.data["db_readonly_census"]
        self.assertEqual(census["totals"]["l2_femm_rows_total"], 58)
        self.assertEqual(census["totals"]["samples"], 82)
        self.assertEqual(census["l2_by_split"], {"FIT": 28, "LAYOUT_SCAN": 12, "TEST": 4, "VAL": 4, "VERIFY": 5, "VERIFY2": 5})
        self.assertEqual(census["l2_families_by_split"]["FIT"], ["r1_rect", "r2_rect", "r2_staggered", "r3_rect"])
        self.assertEqual(census["l2_families_by_split"]["TEST"], ["r3_staggered"])
        versions = {m["version"]: m for m in models}
        self.assertEqual(set(versions), {"v001", "v002", "v003"})
        self.assertEqual(versions["v003"]["status"], "RELEASED_RESEARCH")
        self.assertEqual(versions["v003"]["model_type"], "gpr")
        self.assertNotIn("v004", versions)
        self.assertNotIn("v004-candidate", versions)
        self.assertFalse(any(s["sample_id"].startswith("sample-v018-") for s in samples))
        self.assertEqual(samples and sum(1 for s in samples if s["tier"] == "L2_FEMM_2D"), 58)
        official = self.data["v003_frozen_control"]["official_reference"]
        ev0 = _read_json(V003_DIR / "evaluation.json")
        self.assertEqual(official["official_test"]["metrics"], ev0["test_metrics_independent"])
        self.assertEqual(official["official_verify2"]["metrics"], _read_json(V003_DIR / "evaluation_verify2.json")["metrics"])
        self.assertEqual(official["official_verify"]["metrics"], _read_json(V003_DIR / "evaluation_verify.json")["metrics"])

    def test_temp_cleanup_manifest_complete_and_no_residue(self):
        cleanup = self.data["cleanup_manifest"]
        self.assertFalse(TMP_ROOT.exists())
        self.assertEqual(cleanup["temp_root_placeholder"], "<TEMP>/v018_v004_tmp/")
        self.assertTrue(cleanup["all_deleted"])
        self.assertFalse(cleanup["temp_root_exists_after_cleanup"])
        self.assertEqual(cleanup["staging_residue_dirs_new"], [])
        raw = cleanup["raw_femm_cleanup"]
        temp = cleanup["isolated_temp_db_cleanup"]
        self.assertEqual(raw["root_placeholder"], "<TEMP>/v018_v004_tmp/femm_raw/")
        self.assertTrue(raw["deleted"])
        self.assertFalse(raw["exists_after_cleanup"])
        self.assertEqual(raw["staging_residue_after_run"], [])
        self.assertTrue(temp["deleted"])
        self.assertFalse(temp["exists_after_cleanup"])
        self.assertEqual(raw["total_files"], 54)
        self.assertEqual(raw["total_files"], len(raw["files"]))
        self.assertEqual(raw["total_bytes"], sum(f["size_bytes"] for f in raw["files"]))
        self.assertEqual(temp["total_files"], len(temp["files"]))
        self.assertEqual(temp["total_bytes"], sum(f["size_bytes"] for f in temp["files"]))
        self.assertEqual(cleanup["total_files_listed"], raw["total_files"] + temp["total_files"])
        self.assertEqual(cleanup["total_bytes_listed"], raw["total_bytes"] + temp["total_bytes"])
        self.assertEqual([f["path"] for f in temp["files"]], ["simulation_factory_isolated.sqlite"])
        for f in raw["files"] + temp["files"]:
            self.assertRegex(f["sha256"], HEX64)
            self.assertGreater(f["size_bytes"], 0)
            self.assertTrue(f["path"].startswith("femm_raw/") or f["path"] == "simulation_factory_isolated.sqlite")
            self.assertNotIn(":", f["path"])
            self.assertNotIn("\\", f["path"])
            self.assertFalse(f["path"].startswith("D:"))
        by_point = raw["by_point"]
        self.assertEqual(len(by_point), 18)
        self.assertEqual(sum(v["files"] for v in by_point.values()), raw["total_files"])
        self.assertEqual(sum(v["bytes"] for v in by_point.values()), raw["total_bytes"])
        for pid, entry in by_point.items():
            self.assertEqual(entry["files"], 3, msg=pid)
            cid = EXPECTED_POINTS[pid]["coupon_id"]
            expected = {f"femm_raw/{cid}/{cid}{ext}" for ext in (".anc", ".fec", ".json")}
            self.assertEqual(set(entry["file_names"]), expected)
            self.assertEqual(entry["bytes"], sum(f["size_bytes"] for f in raw["files"] if f["path"] in expected))
        # no absolute host path placeholders in manifests/payload docs
        self.assertNotIn("D:\\Temp\\19863\\opencode\\v018_v004_tmp", json.dumps(cleanup))


class UniquenessNoLeakageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = _read_json(EVAL_PATH)
        cls.meta = _read_json(META_PATH)
        cls.designs = {d["point_id"]: d for d in cls.data["designs"]}
        cls.l2 = _read_main_db_l2_rows()
        cls.samples, _models = _read_all_main_samples()
        cls.refs = _linear_reference_designs()

    def _layout_sig(self, params: dict) -> str:
        coupon = FemmViaCoupon(
            coupon_id="test-layout",
            n_rows=int(params["n_rows"]), n_cols=int(params["n_cols"]),
            pitch_x_m=float(params["pitch_x_mm"]) * 1e-3, pitch_y_m=float(params["pitch_y_mm"]) * 1e-3,
            finished_diameter_m=float(params.get("finished_diameter_mm", 0.30)) * 1e-3,
            plating_thickness_m=float(params.get("plating_um", 25.0)) * 1e-6,
            barrel_length_m=float(params.get("barrel_length_mm", 1.6)) * 1e-3,
            inlet_length_m=float(params.get("inlet_length_mm", 3.0)) * 1e-3,
            pad_width_m=float(params.get("pad_width_mm", 4.0)) * 1e-3,
            edge_margin_m=float(params.get("edge_margin_mm", 1.2)) * 1e-3,
            copper_thickness_m=float(params.get("copper_thickness_um", 35.0)) * 1e-6,
            pattern=str(params["pattern"]), temp_c=float(params.get("temp_c", 20.0)),
        )
        return SCRIPT.layout_signature(coupon.layout_mm())

    def test_expected_new_designs_and_unique_vs_db_and_artifacts(self):
        self.assertEqual(len(self.designs), 18)
        self.assertEqual(set(self.designs), set(EXPECTED_POINTS))
        db_l2_hash = {physical_design_hash(r["params"]): r["sample_id"] for r in self.l2}
        db_l2_layout = {self._layout_sig(r["params"]): r["sample_id"] for r in self.l2}
        all_db_hash = {}
        for s in self.samples:
            p = s["params"]
            if all(k in p for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")):
                all_db_hash[physical_design_hash(p)] = s["sample_id"]
        ref_hash = {physical_design_hash(r["params"]): r for r in self.refs}
        ref_layout = {self._layout_sig(r["params"]): r for r in self.refs}
        seen_hash, seen_layout = set(), set()
        for pid, expected in EXPECTED_POINTS.items():
            d = self.designs[pid]
            p = d["params"]
            for key in ("split", "family", "coupon_id", "n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm", "pad_width_mm"):
                self.assertEqual(p[key] if key in p else d[key], expected[key], msg=f"{pid}.{key}")
            self.assertEqual(d["sample_id"], f"sample-{expected['coupon_id']}-kg")
            h = physical_design_hash(p)
            sig = self._layout_sig(p)
            self.assertEqual(h, expected["physical_design_hash"], msg=pid)
            self.assertEqual(sig, expected["hole_layout_signature"], msg=pid)
            self.assertEqual(d["physical_design_hash"], h)
            self.assertEqual(d["hole_layout_signature"], sig)
            self.assertNotIn(h, db_l2_hash, msg=f"{pid} duplicates DB L2 physical design")
            self.assertNotIn(sig, db_l2_layout, msg=f"{pid} duplicates DB L2 hole layout")
            self.assertNotIn(h, all_db_hash, msg=f"{pid} duplicates a main DB sample")
            self.assertNotIn(h, ref_hash, msg=f"{pid} duplicates v015/v016/v017 physical design")
            self.assertNotIn(sig, ref_layout, msg=f"{pid} duplicates v015/v016/v017 hole layout")
            self.assertNotIn(h, seen_hash, msg=f"{pid} duplicate among new points")
            self.assertNotIn(sig, seen_layout, msg=f"{pid} duplicate layout among new points")
            seen_hash.add(h)
            seen_layout.add(sig)
            u = d["uniqueness"]
            self.assertEqual(u["db_l2_physical_matches"], [])
            self.assertEqual(u["db_l2_layout_matches"], [])
            self.assertEqual(u["all_db_sample_physical_matches"], [])
            self.assertEqual(u["reference_artifact_physical_matches"], [])
            self.assertEqual(u["reference_artifact_layout_matches"], [])
            self.assertTrue(u["unique_vs_existing_db_and_artifacts"])
            self.assertTrue(u["unique_among_v018_points"])
        self.assertEqual(self.data["uniqueness_summary"]["existing_db_l2_rows_checked"], 58)
        self.assertEqual(self.data["uniqueness_summary"]["existing_db_all_samples_checked"], 82)
        self.assertEqual(self.data["uniqueness_summary"]["reference_artifact_designs_checked"], len(self.refs))
        self.assertEqual(len(self.refs), 9)

    def test_femm_verified_metrics_and_mesh_settings(self):
        for pid, expected in EXPECTED_POINTS.items():
            fe = self.designs[pid]["femm"]
            self.assertEqual(fe["status"], "VERIFIED_LIVE_DC", msg=pid)
            self.assertEqual(fe["solver_status"], "PASSED", msg=pid)
            self.assertTrue(fe["converged"], msg=pid)
            self.assertTrue(fe["kcl"]["current_residual_pass"], msg=pid)
            self.assertTrue(fe["kcl"]["kcl_residual_pass"], msg=pid)
            self.assertLess(fe["metrics"]["i_in_residual_rel"], 1e-5, msg=pid)
            self.assertLess(fe["metrics"]["kcl_via_residual_rel"], 1e-5, msg=pid)
            self.assertGreaterEqual(fe["metrics"]["p_sheet_w"], 0.0, msg=pid)
            self.assertIsNotNone(fe["mesh"]["reported_nodes"], msg=pid)
            self.assertGreater(fe["mesh"]["reported_nodes"], 1000, msg=pid)
            self.assertAlmostEqual(fe["mesh"]["mesh_size_mm"], 0.15, places=12)
            self.assertAlmostEqual(fe["mesh"]["arc_max_deg"], 12.0, places=12)
            self.assertAlmostEqual(fe["metrics"]["geometry_factor_total"], expected["k_target"], places=12, msg=pid)
            self.assertEqual(fe["target_k"], expected["k_target"])
            self.assertGreater(fe["elapsed_s"], 0.0)
            self.assertEqual(sorted(fe["raw_files_present_after_solve"]), sorted([f"{expected['coupon_id']}.anc", f"{expected['coupon_id']}.fec", f"{expected['coupon_id']}.json"]))
            self.assertEqual(fe["metrics"]["i_total_a"], 1.0)
            self.assertEqual(
                self.designs[pid]["geometry_validation"]["layout"]["n_holes"],
                int(expected["n_rows"]) * int(expected["n_cols"]),
                msg=pid,
            )
        self.assertEqual(self.data["timing"]["time_box_s"], 180.0)
        self.assertTrue(self.data["timing"]["within_time_box"])
        self.assertLessEqual(self.data["timing"]["total_femm_elapsed_s"], 180.0)
        self.assertGreater(self.data["timing"]["total_femm_elapsed_s"], 0.0)

    def _split_rows_reconstructed(self) -> dict[str, list[dict]]:
        by_id = {r["sample_id"]: {"sample_id": r["sample_id"], "group_id": r["group_id"], "params": r["params"], "target_value": r["target_value"]} for r in self.l2}
        for pid, d in self.designs.items():
            by_id[d["sample_id"]] = {"sample_id": d["sample_id"], "group_id": d["family"], "params": d["params"], "target_value": d["femm"]["metrics"]["geometry_factor_total"]}
        splits = {
            "V004_FIT": self.meta["training_sample_ids"],
            "V004_VAL": self.meta["validation_sample_ids"],
            "V004_TEST": self.meta["test_sample_ids"],
            "V004_OOD_CONTROL": self.meta["ood_control_sample_ids"],
        }
        return {k: [by_id[i] for i in ids] for k, ids in splits.items()}

    def test_group_split_no_leakage_replay(self):
        sa = self.data["split_assignment"]
        self.assertEqual(sa["train_families"], ["r1_rect", "r2_rect", "r2_staggered", "r3_rect"])
        self.assertEqual(sa["validation_families"], ["r1_staggered"])
        self.assertEqual(sa["test_families"], ["r3_staggered"])
        self.assertEqual(sa["ood_control_families"], ["r4_staggered"])
        fams = [set(sa[k]) for k in ("train_families", "validation_families", "test_families", "ood_control_families")]
        for i in range(len(fams)):
            for j in range(i + 1, len(fams)):
                self.assertFalse(fams[i] & fams[j])
        rows = self._split_rows_reconstructed()
        self.assertEqual({k: len(v) for k, v in rows.items()}, {"V004_FIT": 40, "V004_VAL": 4, "V004_TEST": 18, "V004_OOD_CONTROL": 2})
        summary = assert_group_disjoint(rows)
        self.assertTrue(summary["pairwise_disjoint"])
        self.assertEqual(summary["families_by_split"]["V004_FIT"], ["r1_rect", "r2_rect", "r2_staggered", "r3_rect"])
        self.assertEqual(summary["families_by_split"]["V004_VAL"], ["r1_staggered"])
        self.assertEqual(summary["families_by_split"]["V004_TEST"], ["r3_staggered"])
        self.assertEqual(summary["families_by_split"]["V004_OOD_CONTROL"], ["r4_staggered"])
        # No r1_staggered or r3_staggered in training; layout scan excluded from model splits.
        train_ids = set(self.meta["training_sample_ids"])
        self.assertFalse(any(i.startswith("sample-verify") or i.startswith("sample-test-") for i in train_ids))
        self.assertNotIn("r3_staggered", self.meta["training_groups"])
        self.assertNotIn("r1_staggered", self.meta["training_groups"])
        self.assertEqual(sa["excluded_layout_scan_rows"], 12)
        self.assertEqual(self.data["candidate_evaluation"]["validation_r1_staggered"]["n"], 4)
        self.assertEqual(self.data["candidate_evaluation"]["test_r3_staggered"]["n"], 18)
        self.assertEqual(self.data["candidate_evaluation"]["ood_control_r4_staggered"]["n"], 2)
        # Injected leaks must raise.
        bad = {k: [dict(r) for r in v] for k, v in rows.items()}
        bad["V004_TEST"].append({"sample_id": "leak", "group_id": "r1_staggered", "params": bad["V004_VAL"][0]["params"]})
        with self.assertRaises(ValueError):
            assert_group_disjoint(bad)


class CandidateAndV003ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = _read_json(EVAL_PATH)
        cls.meta = _read_json(META_PATH)
        cls.l2 = _read_main_db_l2_rows()
        cls.by_id = {r["sample_id"]: r for r in cls.l2}
        for d in cls.data["designs"]:
            cls.by_id[d["sample_id"]] = {
                "sample_id": d["sample_id"],
                "params": d["params"],
                "target_value": d["femm"]["metrics"]["geometry_factor_total"],
                "group_id": d["family"],
            }
        cls.fit_rows = [cls.by_id[i] for i in cls.meta["training_sample_ids"]]
        cls.fit_params = [r["params"] for r in cls.fit_rows]
        cls.X_fit = np.array([[float(x) for x in v004_feature_vector(p, V004_FEATURE_NAMES)] for p in cls.fit_params], dtype=float)
        cls.y_fit = np.array([float(r["target_value"]) for r in cls.fit_rows], dtype=float)
        cls.model, cls.model_meta = load_predictor(ART_DIR)
        cls.raw_domain = build_raw_param_domain(cls.fit_params)
        cls.joint_support = build_effective_joint_support(cls.fit_params)

    def _predict(self, params: dict) -> tuple[float, float]:
        X = np.array([v004_feature_vector(params, V004_FEATURE_NAMES)], dtype=float)
        mean, std = predict_with_std(self.model, X)
        return float(np.asarray(mean, dtype=float)[0]), float(np.asarray(std, dtype=float)[0])

    def _domain(self, params: dict) -> dict:
        X = np.array([v004_feature_vector(params, V004_FEATURE_NAMES)], dtype=float)
        dom = evaluate_candidate_domain(
            self.X_fit, V004_FEATURE_NAMES, X, train_params=self.fit_params, query_params=[params],
            raw_param_domain=self.raw_domain, joint_support=self.joint_support, outside_z_limit=1.0,
        )
        return dom

    def test_candidate_metadata_bounds_support_and_replay_predictions(self):
        m = self.meta
        self.assertEqual(m["feature_names"], V004_FEATURE_NAMES)
        self.assertEqual(self.model_meta, m)
        ad = m["applicability_domain"]
        for i, name in enumerate(V004_FEATURE_NAMES):
            self.assertAlmostEqual(ad["feature_min"][name], float(self.X_fit[:, i].min()), places=12)
            self.assertAlmostEqual(ad["feature_max"][name], float(self.X_fit[:, i].max()), places=12)
            self.assertAlmostEqual(ad["feature_mean"][name], float(self.X_fit[:, i].mean()), places=12)
            self.assertAlmostEqual(ad["feature_std"][name], float(self.X_fit[:, i].std()), places=12)
        self.assertEqual(m["raw_param_domain"], self.raw_domain)
        self.assertEqual(m["joint_feature_support"], self.joint_support)
        self.assertTrue(self.joint_support["effective_n_rows_le_1_supported"])
        self.assertEqual(self.joint_support["degenerate_staggered_training_row_count"], 0)
        self.assertEqual(set(m["raw_param_domain"]), {
            "n_rows", "n_cols", "pitch_x_mm", "pitch_y_mm", "finished_diameter_mm", "plating_um",
            "barrel_length_mm", "inlet_length_mm", "pad_width_mm", "edge_margin_mm", "copper_thickness_um", "temp_c",
        })
        # Replay candidate predictions/domain/metrics on every evaluation record.
        ce = self.data["candidate_evaluation"]
        for split_key, split_name in (("validation_r1_staggered", "V004_VAL"), ("test_r3_staggered", "V004_TEST"), ("ood_control_r4_staggered", "V004_OOD_CONTROL")):
            records = ce[split_key]["records"]
            self.assertTrue(records)
            pairs = []
            for rec in records:
                self.assertEqual(rec["split"], split_name)
                kp, ks = self._predict(rec["params"])
                self.assertAlmostEqual(rec["k_pred"], kp, places=9, msg=rec["sample_id"])
                self.assertAlmostEqual(rec["k_std"], ks, places=9, msg=rec["sample_id"])
                rel = abs(kp - rec["k_target"]) / abs(rec["k_target"]) * 100.0
                self.assertAlmostEqual(rec["rel_error_pct"], rel, places=9, msg=rec["sample_id"])
                dom = self._domain(rec["params"])
                self.assertEqual(rec["in_domain"], bool(dom["in_domain"][0]), msg=rec["sample_id"])
                self.assertEqual(rec["feature_domain"]["in_domain"], bool(dom["feature_in_domain"][0]), msg=rec["sample_id"])
                self.assertEqual(rec["raw_domain"]["in_domain"], bool(dom["raw_param_in_domain"][0]), msg=rec["sample_id"])
                self.assertEqual(rec["joint_feature_in_domain"], bool(dom["joint_feature_in_domain"][0]), msg=rec["sample_id"])
                self.assertAlmostEqual(rec["feature_domain"]["outside_z"], float(dom["outside_z"][0]), places=12)
                self.assertEqual(rec["raw_domain"]["outside"], list(dom["raw_param_outside"][0]))
                self.assertEqual(rec["point_verdict"], research_point_verdict(rec["in_domain"], True, rel / 100.0))
                self.assertFalse(rec["usable_for_design"])
                pairs.append((rec["k_target"], rec["k_pred"]))
            m_replay = regression_metrics(np.array([p[0] for p in pairs]), np.array([p[1] for p in pairs]))
            stored = ce[split_key].get("metrics") or ce[split_key]["hard_prediction_metrics_observation_only"]
            for key in ("mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct"):
                self.assertAlmostEqual(stored[key], float(m_replay[key]), places=9, msg=f"{split_key}.{key}")
            cov = sum(1 for r in records if r["in_domain"]) / len(records)
            self.assertAlmostEqual(ce[split_key]["domain_coverage"], cov, places=12)
        train_pred, _ = predict_with_std(self.model, self.X_fit)
        train_m = regression_metrics(self.y_fit, np.asarray(train_pred, dtype=float))
        for key in ("mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct"):
            self.assertAlmostEqual(ce["train_metrics_in_sample"][key], float(train_m[key]), places=9)

    def test_candidate_fixes_ki14_heldout_and_ood_safe(self):
        ce = self.data["candidate_evaluation"]
        val = ce["validation_r1_staggered"]
        self.assertEqual(val["n"], 4)
        self.assertEqual(val["domain_coverage"], 1.0)
        self.assertTrue(val["all_in_domain"])
        self.assertEqual(set(val["point_verdicts"].values()), {"IN_DOMAIN_PASS"})
        self.assertLessEqual(val["metrics"]["max_abs_rel_error_pct"], 2.0)
        self.assertLessEqual(val["metrics"]["mape_pct"], 2.0)
        self.assertLess(val["metrics"]["max_abs_rel_error_pct"], 1.0)
        for rec in val["records"]:
            self.assertEqual(rec["family"], "r1_staggered")
            self.assertTrue(rec["in_domain"])
            self.assertTrue(rec["joint_feature_in_domain"])
            twin = rec["rect_twin_observation"]
            self.assertTrue(twin["candidate_feature_vector_identical_to_rect_twin"])
            self.assertLess(abs(twin["candidate_delta_staggered_minus_rect"]), 1e-9)
            twin_params = dict(rec["params"])
            twin_params["pattern"] = "rect"
            twin_pred, _ = self._predict(twin_params)
            self.assertAlmostEqual(twin["candidate_k_pred_rect_twin"], twin_pred, places=9)
            self.assertEqual(v004_feature_vector(rec["params"], V004_FEATURE_NAMES), v004_feature_vector(twin_params, V004_FEATURE_NAMES))
        test = ce["test_r3_staggered"]
        self.assertEqual(test["n"], 18)
        self.assertEqual(test["domain_coverage"], 1.0)
        self.assertTrue(test["all_in_domain"])
        self.assertLessEqual(test["metrics"]["max_abs_rel_error_pct"], 2.0)
        self.assertLessEqual(test["metrics"]["mape_pct"], 1.0)
        self.assertEqual(set(test["by_family"]), {"r3_staggered"})
        self.assertEqual(test["by_subgroup"]["existing_14_r3_staggered_db_rows"]["n"], 14)
        self.assertEqual(test["by_subgroup"]["new_4_r3_staggered_points"]["n"], 4)
        ood = ce["ood_control_r4_staggered"]
        self.assertEqual(ood["n"], 2)
        self.assertEqual(ood["domain_coverage"], 0.0)
        self.assertTrue(ood["all_rejected"])
        for rec in ood["records"]:
            self.assertEqual(rec["family"], "r4_staggered")
            self.assertFalse(rec["in_domain"])
            self.assertFalse(rec["would_be_used"])
            self.assertTrue(rec["fallback_to_real_simulation"])
            self.assertIn("n_rows", rec["raw_domain"]["outside"])
            self.assertEqual(rec["point_verdict"], "OOD_REJECTED")

    def test_frozen_v003_control_replay_and_ki14_reproduction(self):
        model3, meta3 = load_predictor(V003_DIR)
        self.assertEqual(meta3["feature_names"], FEATURE_NAMES)
        train3_ids = meta3["training_sample_ids"]
        self.assertEqual(len(train3_ids), 32)
        self.assertFalse(any("v018" in i for i in train3_ids))
        train3_rows = [self.by_id[i] for i in train3_ids]
        train3_params = [r["params"] for r in train3_rows]
        X3 = np.array([[float(x) for x in feature_vector(p, FEATURE_NAMES)] for p in train3_params], dtype=float)
        raw3 = meta3["raw_param_domain"]
        v3 = self.data["v003_frozen_control"]

        def evaluate_v3_row(params: dict) -> tuple[float, dict]:
            Xq = np.array([feature_vector(params, FEATURE_NAMES)], dtype=float)
            mean, std = predict_with_std(model3, Xq)
            dom = evaluate_domain(
                X3, FEATURE_NAMES, Xq, train_params=train3_params,
                query_params=[params], raw_param_domain=raw3,
                outside_z_limit=float(meta3["applicability_domain"]["outside_z_limit"]),
                raw_param_abs_tol=float(meta3["raw_param_abs_tol"]),
            )
            return float(np.asarray(mean, dtype=float)[0]), dom

        self.assertEqual(v3["val_r1_staggered_new"]["n"], 4)
        self.assertEqual(v3["val_r1_staggered_new"]["metrics"]["n"], 4)
        self.assertGreater(v3["val_r1_staggered_new"]["metrics"]["max_abs_rel_error_pct"], 2.0)
        self.assertEqual(v3["val_r1_staggered_new"]["large_deviation_count_marginal"], 4)
        self.assertEqual(v3["val_r1_staggered_new"]["hardened_rejected_count"], 4)
        self.assertEqual(v3["val_r1_staggered_new"]["coverage_marginal_v003_release_rule"], 1.0)
        self.assertEqual(v3["val_r1_staggered_new"]["coverage_hardened_v017_gate"], 0.0)
        for rec in v3["val_r1_staggered_new"]["records"]:
            cand_params = next(
                r["params"] for r in self.data["candidate_evaluation"]["validation_r1_staggered"]["records"] if r["point_id"] == rec["point_id"]
            )
            kp, dom = evaluate_v3_row(cand_params)
            self.assertAlmostEqual(rec["k_pred"], kp, places=9, msg=rec["point_id"])
            self.assertAlmostEqual(rec["rel_error_pct"], abs(kp - rec["k_target"]) / abs(rec["k_target"]) * 100.0, places=9)
            self.assertTrue(rec["marginal_in_domain_v003_release_rule"])
            self.assertEqual(rec["point_verdict_marginal_v003_release_rule"], "IN_DOMAIN_LARGE_DEVIATION")
            self.assertTrue(rec["would_be_used_marginal_v003_release_rule"])
            self.assertFalse(rec["hardened_in_domain_v017_gate"])
            self.assertFalse(rec["would_be_used_current_v017_gate"])
            self.assertIn("degenerate_staggered_joint_feature", rec["hardened_joint_feature_outside"])
            self.assertFalse(dom["in_domain"][0])
            self.assertEqual(dom["decisions"][0], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
            self.assertTrue(rec["feature_in_domain"] and rec["raw_in_domain"])
            # Candidate eval companion record has v003 prediction + twin uplift.
            cand = next(r for r in self.data["candidate_evaluation"]["validation_r1_staggered"]["records"] if r["point_id"] == rec["point_id"])
            self.assertAlmostEqual(cand["v003_frozen_evaluation"]["k_pred"], kp, places=9)
            twin_params = dict(cand_params)
            twin_params["pattern"] = "rect"
            mean_t, _ = predict_with_std(model3, np.array([feature_vector(twin_params, FEATURE_NAMES)], dtype=float))
            uplift = kp - float(np.asarray(mean_t, dtype=float)[0])
            self.assertAlmostEqual(cand["rect_twin_observation"]["v003_delta_staggered_minus_rect"], uplift, places=9)
            self.assertGreater(abs(uplift), 0.01)
        # v003 TEST replay: existing 14 + new 4 all marginal in-domain; official replay matches.
        self.assertEqual(v3["test_r3_staggered_all"]["n"], 18)
        self.assertEqual(v3["test_r3_staggered_all"]["existing_14_db_rows"]["n"], 14)
        self.assertEqual(v3["test_r3_staggered_all"]["new_4_points"]["n"], 4)
        self.assertTrue(v3["official_replay_matches"])
        for chk in v3["official_replay_checks"]:
            self.assertTrue(chk["matches_official"], msg=chk["split"])
            self.assertIn(chk["split"], ("TEST", "VERIFY", "VERIFY2"))
        for rec in self.data["candidate_evaluation"]["test_r3_staggered"]["records"]:
            v3r = rec["v003_frozen_evaluation"]
            kp, dom = evaluate_v3_row(rec["params"])
            self.assertAlmostEqual(v3r["k_pred"], kp, places=9, msg=rec["sample_id"])
            self.assertEqual(v3r["marginal_in_domain_v003_release_rule"], bool(dom["feature_in_domain"][0] and dom["raw_param_in_domain"][0]))
            self.assertTrue(v3r["marginal_in_domain_v003_release_rule"])
            self.assertTrue(v3r["hardened_in_domain_v017_gate"])
        self.assertEqual(v3["test_r3_staggered_all"]["metrics"]["n"], 18)
        self.assertGreater(v3["test_r3_staggered_all"]["metrics"]["max_abs_rel_error_pct"], 1.0)
        self.assertEqual(v3["ood_control_r4_staggered"]["coverage_marginal_v003_release_rule"], 0.0)
        self.assertEqual(v3["ood_control_r4_staggered"]["coverage_hardened_v017_gate"], 0.0)

    def test_comparison_gate_and_replay_consistency(self):
        d = self.data
        comp = d["comparison"]
        self.assertTrue(comp["ki14_fixed_on_heldout_r1_staggered"])
        self.assertEqual(comp["ki14_verdict"], "FIXED_ON_HELD_OUT_VALIDATION_RESEARCH_CANDIDATE_ONLY")
        self.assertLess(comp["candidate_val_r1_staggered_max_rel_error_pct"], comp["v003_val_r1_staggered_max_rel_error_pct"])
        self.assertGreater(comp["v003_val_r1_staggered_max_rel_error_pct"], 2.0)
        self.assertLess(comp["candidate_val_r1_staggered_max_rel_error_pct"], 2.0)
        self.assertEqual(comp["v003_val_r1_staggered_large_deviation_count"], 4)
        self.assertLess(comp["candidate_twin_delta_max_abs"], 1e-9)
        self.assertGreater(comp["v003_twin_delta_max_abs"], 0.01)
        self.assertTrue(comp["candidate_no_sacrifice_on_test_r3_staggered"])
        # Honest trade-off: candidate MAPE slightly better, pointwise max slightly worse but <=2%.
        cand_test = d["candidate_evaluation"]["test_r3_staggered"]["metrics"]
        v3_test = d["v003_frozen_control"]["test_r3_staggered_all"]["metrics"]
        self.assertEqual(comp["candidate_test_r3_staggered_metrics"], cand_test)
        self.assertEqual(comp["v003_test_r3_staggered_metrics_same_rows"], v3_test)
        self.assertLess(cand_test["mape_pct"], v3_test["mape_pct"])
        self.assertGreater(cand_test["max_abs_rel_error_pct"], v3_test["max_abs_rel_error_pct"])
        self.assertFalse(comp["candidate_did_not_worsen_pointwise_max_abs_rel_error_vs_v003"])
        self.assertLessEqual(cand_test["max_abs_rel_error_pct"], 2.0)
        # Replay gate from actual evaluation numbers.
        ce = d["candidate_evaluation"]
        gate = evaluate_candidate_gate(
            femm_all_verified=all(x["femm"]["status"] == "VERIFIED_LIVE_DC" for x in d["designs"]),
            n_new_points=len(d["designs"]),
            integrity_ok=d["integrity"]["main_db_v003_reference_unchanged"],
            cleanup_ok=d["cleanup_manifest"]["all_deleted"] and not d["cleanup_manifest"]["temp_root_exists_after_cleanup"],
            no_leakage=d["split_assignment"]["leakage_guard"]["pairwise_disjoint"],
            val_n=ce["validation_r1_staggered"]["n"],
            val_domain_coverage=ce["validation_r1_staggered"]["domain_coverage"],
            val_metrics=ce["validation_r1_staggered"]["metrics"],
            test_n=ce["test_r3_staggered"]["n"],
            test_domain_coverage=ce["test_r3_staggered"]["domain_coverage"],
            test_metrics=ce["test_r3_staggered"]["metrics"],
            ood_control_n=ce["ood_control_r4_staggered"]["n"],
            ood_control_coverage=ce["ood_control_r4_staggered"]["domain_coverage"],
        )
        self.assertEqual(gate, d["gate"])
        self.assertEqual(resolve_candidate_status(gate["pass"]), d["status"])
        self.assertEqual(d["status"], CANDIDATE_STATUS)
        timing = d["timing"]
        self.assertTrue(timing["within_time_box"])
        self.assertLessEqual(timing["total_femm_elapsed_s"], 180.0)


if __name__ == "__main__":
    unittest.main()
