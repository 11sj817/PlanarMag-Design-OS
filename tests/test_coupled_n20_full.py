"""Read-only validation of the BENCHMARK-001 all-12 N=20 coupled FEMM summary.

No real FEMM call is made here: the tests only read the compact summary JSON
(if generated) and exercise the pure parsing / budget / aggregation functions
with temporary synthetic data.  Real FEMM runs stay explicit via
``scripts/run_coupled_n20_full.py``.
"""

from __future__ import annotations

import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_coupled_n20_full.py"
SUMMARY = (
    ROOT
    / "artifacts"
    / "data_factory"
    / "femm_coupled_probe"
    / "n20_full"
    / "n20_coupled_full_summary.json"
)
METHOD_MD = SUMMARY.with_name("n20_coupled_full_method.md")
LAYOUT_SCAN = ROOT / "artifacts" / "data_factory" / "femm_layout_n20" / "n20_layout_scan_summary.json"
EXISTING_PROBE = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_coupled_probe.json"
EXISTING_RAW = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_raw"
EXISTING_BUDGET = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_loss_summary.json"
TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_n20_full")
I_RMS = 66.64
P_BUDGET = 0.25
R_B_20C = 0.0010806473723684532  # rho(20C) * L_barrel / (pi * t * (d + t))

EXPECTED_COUPON_IDS = {
    f"layout20-r{rows}c{cols}-{pattern}-p{pitch:.1f}"
    for (rows, cols) in ((5, 4), (4, 5))
    for pattern in ("rect", "staggered")
    for pitch in (1.0, 1.2, 1.4)
}
BEST_ID = "layout20-r5c4-rect-p1.0"
WORST_ID = "layout20-r4c5-staggered-p1.4"


def _load_module():
    spec = importlib.util.spec_from_file_location("run_coupled_n20_full_test_target", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _reject_constant(token: str):
    raise ValueError(f"non-finite JSON constant in summary: {token}")


def _load_summary_strict(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)


def _assert_all_finite(test: unittest.TestCase, obj, path: str = "root") -> None:
    if obj is None or isinstance(obj, (str, bool)):
        return
    if isinstance(obj, (int, float)):
        test.assertTrue(math.isfinite(float(obj)), msg=f"non-finite number at {path}: {obj!r}")
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_all_finite(test, v, f"{path}.{k}")
        return
    if isinstance(obj, list):
        for i, v in enumerate(obj):
            _assert_all_finite(test, v, f"{path}[{i}]")
        return
    test.fail(f"unexpected type at {path}: {type(obj)}")


def _synthetic_layout(cid: str, *, p_barrel_w: float, k_total: float, sharing: float, status: str = "VERIFIED"):
    r_barrel = p_barrel_w
    r_sheet = 2.5e-4
    return {
        "label": cid,
        "coupon_id": cid,
        "status": status,
        "verified": status == "VERIFIED",
        "coupled": {
            "sharing_factor": sharing,
            "geometry_factor_total": k_total,
            "geometry_factor_sheet": 1.1,
            "r_sheet_eff_ohm": r_sheet,
            "r_barrel_eff_ohm": r_barrel,
            "r_total_eff_ohm": r_sheet + r_barrel,
            "p_sheet_w": r_sheet,
            "p_barrel_w": p_barrel_w,
            "p_total_w": r_sheet + p_barrel_w,
            "via_current_max_over_mean": 1.5,
            "via_current_min_over_mean": 0.5,
        },
        "fixed_zero_volt_reference": {
            "metrics": {
                "sharing_factor": sharing + 1.0,
                "geometry_factor_total": k_total + 0.2,
            }
        },
    }


class TestCoupledN20ParsingAndBudgetSynthetic(unittest.TestCase):
    """Pure-function tests that run with temporary synthetic data (no FEMM)."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _load_module()

    def test_coupled_budget_at_rms_boundary_and_scaling(self):
        exact = self.mod.coupled_budget_at_rms(P_BUDGET / I_RMS**2)
        self.assertAlmostEqual(exact["p_barrel_w_at_20c"], P_BUDGET, places=12)
        self.assertTrue(exact["pass_0p25w"])
        self.assertEqual(exact["n_min_fixed_S"], 20)

        above = self.mod.coupled_budget_at_rms((P_BUDGET * 1.000001) / I_RMS**2)
        self.assertFalse(above["pass_0p25w"])
        self.assertEqual(above["n_min_fixed_S"], 21)

        typical = self.mod.coupled_budget_at_rms(6.56239364823292e-05)  # best fixed-0V probe value
        self.assertAlmostEqual(typical["p_barrel_w_at_20c"], 0.29142865703543636, places=12)
        self.assertFalse(typical["pass_0p25w"])
        self.assertEqual(typical["n_min_fixed_S"], 24)

    def test_summarize_verified_layouts_synthetic_json_roundtrip(self):
        layouts = [
            _synthetic_layout("synth-a", p_barrel_w=5.0e-5, k_total=1.10, sharing=1.20),
            _synthetic_layout("synth-b", p_barrel_w=1.0e-4, k_total=1.30, sharing=1.60),
            _synthetic_layout("synth-failed", p_barrel_w=0.0, k_total=0.0, sharing=0.0, status="FAILED"),
        ]
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_full_synth_") as td:
            tmp_path = Path(td) / "synthetic_summary.json"
            payload = {"schema": "synthetic", "status": "PARTIAL", "layouts": layouts}
            self.mod.atomic_write_json(tmp_path, payload)
            self.assertTrue(tmp_path.exists())
            self.assertFalse(tmp_path.with_name(tmp_path.name + ".tmp").exists())
            loaded = _load_summary_strict(tmp_path)
        s = self.mod.summarize_verified_layouts(loaded["layouts"])
        self.assertEqual(s["n_layouts_total"], 3)
        self.assertEqual(s["n_verified"], 2)
        self.assertEqual(s["n_failed"], 1)
        self.assertFalse(s["complete"])

        self.assertAlmostEqual(s["coupled_sharing_factor"]["min"], 1.20, places=12)
        self.assertAlmostEqual(s["coupled_sharing_factor"]["max"], 1.60, places=12)
        self.assertAlmostEqual(s["coupled_sharing_factor"]["mean"], 1.40, places=12)
        self.assertEqual(s["coupled_sharing_factor"]["min_coupon_id"], "synth-a")
        self.assertEqual(s["coupled_sharing_factor"]["max_coupon_id"], "synth-b")

        budget = s["loss_budget_20c_66p64a"]
        p_a = 5.0e-5 * I_RMS**2
        p_b = 1.0e-4 * I_RMS**2
        self.assertAlmostEqual(budget["p_barrel_w"]["min"], p_a, places=12)
        self.assertAlmostEqual(budget["p_barrel_w"]["max"], p_b, places=12)
        self.assertAlmostEqual(budget["p_barrel_w"]["mean"], 0.5 * (p_a + p_b), places=12)
        self.assertEqual(budget["pass_count_0p25w"], 1)
        self.assertFalse(budget["pass_by_coupon"]["synth-b"])
        self.assertTrue(budget["pass_by_coupon"]["synth-a"])
        self.assertEqual(budget["n_min_fixed_S_by_coupon"]["synth-a"], 18)
        self.assertEqual(budget["n_min_fixed_S_by_coupon"]["synth-b"], 36)
        self.assertEqual(budget["n_min_fixed_S_range"], [18, 36])

        rank = self.mod.compute_ranking(loaded["layouts"])
        self.assertEqual(rank["coupled_best_coupon_id"], "synth-a")
        self.assertEqual(rank["coupled_worst_coupon_id"], "synth-b")

    def test_empty_layout_list_is_handled(self):
        s = self.mod.summarize_verified_layouts([])
        self.assertEqual(s["n_verified"], 0)
        self.assertIsNone(s["coupled_sharing_factor"])
        self.assertIsNone(s["loss_budget_20c_66p64a"]["p_barrel_w"])
        self.assertEqual(s["loss_budget_20c_66p64a"]["pass_count_0p25w"], 0)
        self.assertIsNone(s["loss_budget_20c_66p64a"]["n_min_fixed_S_range"])
        self.assertEqual(self.mod.compute_ranking([]), {})

    @unittest.skipUnless(LAYOUT_SCAN.exists(), "N=20 layout scan summary not present")
    def test_load_full_specs_covers_12_unique_layouts_without_femm(self):
        specs = self.mod.load_full_specs(LAYOUT_SCAN.parent)
        self.assertEqual(len(specs), 12)
        self.assertEqual({s["coupon_id"] for s in specs}, EXPECTED_COUPON_IDS)
        self.assertEqual([s["fixed0v_rank"] for s in specs], list(range(1, 13)))
        best = next(s for s in specs if s["fixed0v_rank"] == 1)
        worst = next(s for s in specs if s["fixed0v_rank"] == 12)
        self.assertEqual(best["coupon_id"], BEST_ID)
        self.assertEqual(worst["coupon_id"], WORST_ID)
        for s in specs:
            coupon = s["coupon"]
            self.assertEqual(coupon.n_rows * coupon.n_cols, 20)
            self.assertAlmostEqual(coupon.finished_diameter_m, 0.30e-3)
            self.assertAlmostEqual(coupon.plating_thickness_m, 25e-6)
            self.assertAlmostEqual(coupon.barrel_length_m, 1.6e-3)
            self.assertAlmostEqual(coupon.inlet_length_m, 3.0e-3)
            self.assertAlmostEqual(coupon.edge_margin_m, 1.2e-3)
            self.assertAlmostEqual(coupon.copper_thickness_m, 35e-6)
            self.assertAlmostEqual(coupon.pad_width_m, 6.5e-3)
            self.assertAlmostEqual(coupon.temp_c, 20.0)
            self.assertAlmostEqual(coupon.total_current_a, 1.0)


@unittest.skipUnless(SUMMARY.exists(), f"N=20 full coupled summary not generated yet: {SUMMARY}")
class TestCoupledN20FullSummaryArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load_module()
        cls.summary_path = SUMMARY
        cls.raw_text = SUMMARY.read_text(encoding="utf-8")
        cls.res = json.loads(cls.raw_text, parse_constant=_reject_constant)
        cls.layouts = cls.res["layouts"]
        cls.by_coupon = {lay["coupon_id"]: lay for lay in cls.layouts}

    def test_schema_status_scope_and_size(self):
        res = self.res
        self.assertEqual(res["schema"], "femm_n20_coupled_full_summary_v1")
        self.assertEqual(res["status"], "VERIFIED")
        self.assertTrue(res["verified"])
        self.assertTrue(res["complete"])
        self.assertEqual(res["tier"], "L2_FEMM_2D")
        self.assertEqual(res["benchmark"], "BENCHMARK-001")
        scope = res["scope"]
        for token in ("DC", "0 Hz", "2-D", "NOT_RELEASED", "coupled"):
            self.assertIn(token, scope)
        self.assertEqual(res["method"]["extraction_solves_per_layout"].split(" ")[0], "N+1")
        self.assertIn("21", res["method"]["extraction_solves_per_layout"])
        self.assertIn("I_N + G_vv diag(R_b)", res["method"]["linear_system"])
        self.assertEqual(len(res["port_order"]), 21)
        self.assertEqual(res["port_order"][0], "IN")
        self.assertEqual(res["port_order"][-1], "V20")
        self.assertTrue(all(res["checks"][k] for k in (
            "all_12_layouts_attempted", "unique_coupon_ids", "expected_12_coupon_ids_match_scan", "all_layouts_verified"
        )))
        self.assertTrue(res["checks"]["raw_temp_dir_deleted"])
        # compact artifact: well below the 1-2 MB budget
        self.assertLess(self.summary_path.stat().st_size, 2 * 1024 * 1024)
        self.assertLess(len(self.raw_text.encode("utf-8")), 2 * 1024 * 1024)
        self.assertTrue(METHOD_MD.exists(), "short method note missing")
        md = METHOD_MD.read_text(encoding="utf-8")
        for token in ("NOT_RELEASED", "DC", "0 Hz", "Method", "Limitations"):
            self.assertIn(token, md)
        # summary JSON itself must contain no NaN/Infinity tokens at all
        _assert_all_finite(self, res)

    def test_12_unique_layouts_match_scan_and_design_parameters(self):
        self.assertEqual(len(self.layouts), 12)
        coupon_ids = [lay["coupon_id"] for lay in self.layouts]
        labels = [lay["label"] for lay in self.layouts]
        self.assertEqual(len(set(coupon_ids)), 12)
        self.assertEqual(len(set(labels)), 12)
        self.assertEqual(set(coupon_ids), EXPECTED_COUPON_IDS)
        self.assertEqual(sorted(lay["fixed0v_rank"] for lay in self.layouts), list(range(1, 13)))
        if LAYOUT_SCAN.exists():
            scan = json.loads(LAYOUT_SCAN.read_text(encoding="utf-8"))
            scan_ids = [row["coupon_id"] for row in scan["ranking"]]
            self.assertEqual(set(scan_ids), set(coupon_ids))
            self.assertEqual(
                [lay["coupon_id"] for lay in sorted(self.layouts, key=lambda l: l["fixed0v_rank"])],
                scan_ids,
            )
        for lay in self.layouts:
            d = lay["design"]
            self.assertEqual(d["n_rows"] * d["n_cols"], 20)
            self.assertEqual(d["n_vias"], 20)
            self.assertEqual(d["coupon_id"], lay["coupon_id"])
            self.assertAlmostEqual(d["finished_diameter_mm"], 0.30, places=12)
            self.assertAlmostEqual(d["plating_um"], 25.0, places=9)
            self.assertAlmostEqual(d["barrel_length_mm"], 1.6, places=12)
            self.assertAlmostEqual(d["inlet_length_mm"], 3.0, places=12)
            self.assertAlmostEqual(d["pad_width_mm"], 6.5, places=12)
            self.assertAlmostEqual(d["edge_margin_mm"], 1.2, places=12)
            self.assertAlmostEqual(d["copper_thickness_um"], 35.0, places=9)
            self.assertAlmostEqual(d["temp_c"], 20.0, places=12)
            self.assertAlmostEqual(d["total_current_a"], 1.0, places=12)
            self.assertIn(d["pattern"], ("rect", "staggered"))
            pitch = d["pitch_x_mm"]
            self.assertIn(round(pitch, 1), (1.0, 1.2, 1.4))
            self.assertAlmostEqual(d["pitch_y_mm"], pitch, places=12)
            self.assertEqual(
                lay["coupon_id"],
                f"layout20-r{d['n_rows']}c{d['n_cols']}-{d['pattern']}-p{round(pitch, 1):.1f}",
            )
            self.assertEqual(lay["provenance"]["source"] in ("reused_existing_probe_json", "computed_real_femm_worker"), True)

    def test_each_layout_verified_with_finite_checks_and_mesh(self):
        for lay in self.layouts:
            cid = lay["coupon_id"]
            self.assertEqual(lay["status"], "VERIFIED", msg=cid)
            self.assertTrue(lay["verified"], msg=cid)
            self.assertEqual(lay["failed_checks"], [], msg=cid)
            self.assertEqual(lay["tier"], "L2_FEMM_2D")
            checks = lay["checks"]
            self.assertTrue(checks["all_layout_checks_ok"], msg=cid)
            self.assertTrue(all(checks["layout_checks"].values()), msg=f"{cid}: {[k for k, v in checks['layout_checks'].items() if not v]}")
            self.assertTrue(checks["extra_summary_checks"]["summary_self_consistency_ok"], msg=cid)
            self.assertTrue(all(v for k, v in checks["extra_summary_checks"].items() if k != "summary_self_consistency_ok"), msg=cid)
            net = checks["network"]
            for key in ("kcl_ok", "energy_ok", "power_identity_ok", "barrel_law_ok", "non_negativity_ok"):
                self.assertTrue(net[key], msg=f"{cid}.{key}")
            self.assertLess(net["kcl_residual_rel"], 1e-6)
            self.assertLess(net["energy_balance_residual_rel"], 1e-6)
            self.assertLess(net["sheet_power_identity_residual_rel"], 1e-6)
            self.assertLess(net["barrel_law_residual_rel"], 1e-9)
            direct = checks["direct_femm"]
            self.assertEqual(direct["status"], "PASSED", msg=cid)
            for key in ("femm_kcl_ok", "via_currents_agree_ok", "p_sheet_agree_ok", "v_in_agree_ok"):
                self.assertTrue(direct[key], msg=f"{cid}.{key}")
            self.assertLess(direct["kcl_via_residual_rel"], 1e-5)
            self.assertLess(direct["max_via_current_diff_rel_i_total"], 1e-2)
            self.assertLess(direct["p_sheet_rel_diff"], 1e-2)
            self.assertLess(direct["v_in_rel_diff"], 1e-2)
            self.assertEqual(len(direct["via_currents_a"]), 20)
            # mesh: positive node/element counts, identical across all 21 solves, equal to reference mesh
            mesh = lay["mesh"]
            self.assertGreater(mesh["nodes"], 0)
            self.assertGreater(mesh["elements"], 0)
            self.assertTrue(mesh["same_counts_all_ports"], msg=cid)
            self.assertTrue(mesh["matches_reference"], msg=cid)
            self.assertEqual(mesh["nodes"], mesh["reference_nodes"])
            self.assertEqual(mesh["elements"], mesh["reference_elements"])
            self.assertEqual(mesh["per_port_nodes_unique"], [mesh["nodes"]])
            self.assertEqual(mesh["per_port_elements_unique"], [mesh["elements"]])
            # design/geometry barrel resistance
            self.assertAlmostEqual(lay["barrel_resistance"]["single_via_r_dc_ohm"], R_B_20C, places=12)
            # fixed-0 V reference metrics present and finite
            ref = lay["fixed_zero_volt_reference"]
            self.assertEqual(ref["status"], "PASSED", msg=cid)
            self.assertTrue(ref["femm_file_hashes_ok"], msg=cid)
            self.assertTrue(ref["metrics_consistent_with_reference_json"], msg=cid)
            self.assertLess(ref["metrics_max_rel_diff_vs_reference_json"], 1e-9)
            for key in ("sharing_factor", "geometry_factor_total", "geometry_factor_sheet",
                        "r_sheet_eff_ohm", "r_barrel_eff_ohm", "r_total_eff_ohm",
                        "p_sheet_w", "p_barrel_w", "p_total_w"):
                self.assertIn(key, ref["metrics"])
                self.assertTrue(math.isfinite(ref["metrics"][key]))

    def test_20_via_currents_sum_to_1A_and_sharing_budget_identities(self):
        for lay in self.layouts:
            cid = lay["coupon_id"]
            c = lay["coupled"]
            currents = c["via_currents_a"]
            self.assertEqual(len(currents), 20, msg=cid)
            self.assertEqual(len(c["via_electrode_potentials_v"]), 20, msg=cid)
            self.assertGreaterEqual(min(currents), -1e-9, msg=cid)
            self.assertGreater(min(currents), 0.0, msg=cid)
            self.assertAlmostEqual(sum(currents), 1.0, places=6, msg=cid)
            self.assertAlmostEqual(c["sum_via_current_a"], 1.0, places=6, msg=cid)
            mean_i = sum(currents) / 20.0
            self.assertAlmostEqual(c["via_current_mean_a"], mean_i, places=12)
            self.assertAlmostEqual(c["via_current_max_over_mean"], max(currents) / mean_i, places=9)
            self.assertAlmostEqual(c["via_current_min_over_mean"], min(currents) / mean_i, places=9)
            self.assertAlmostEqual(c["via_current_max_a"], max(currents), places=12)
            self.assertAlmostEqual(c["via_current_min_a"], min(currents), places=12)
            sharing = 20.0 * sum(i * i for i in currents) / (sum(currents) ** 2)
            self.assertAlmostEqual(c["sharing_factor"], sharing, places=9)
            self.assertGreaterEqual(c["sharing_factor"], 1.0 - 1e-9)
            self.assertLess(c["sharing_factor"], 4.0)
            self.assertGreaterEqual(min(c["via_electrode_potentials_v"]), 0.0, msg=cid)
            r_b = lay["barrel_resistance"]["single_via_r_dc_ohm"]
            self.assertAlmostEqual(c["p_barrel_w"], r_b * sum(i * i for i in currents), places=12)
            self.assertAlmostEqual(c["p_sheet_w"], c["r_sheet_eff_ohm"], places=12)
            self.assertAlmostEqual(c["r_total_eff_ohm"], c["r_sheet_eff_ohm"] + c["r_barrel_eff_ohm"], places=12)
            self.assertAlmostEqual(c["p_total_w"], c["p_sheet_w"] + c["p_barrel_w"], places=12)
            self.assertAlmostEqual(c["geometry_factor_sheet"], c["r_sheet_eff_ohm"] / c["r_sheet_ideal_ohm"], places=9)
            self.assertAlmostEqual(c["geometry_factor_total"], c["r_total_eff_ohm"] / c["r_total_ideal_ohm"], places=9)
            self.assertLess(c["sharing_factor"], lay["fixed_zero_volt_reference"]["metrics"]["sharing_factor"])
            self.assertLess(c["geometry_factor_total"], lay["fixed_zero_volt_reference"]["metrics"]["geometry_factor_total"])
            # fixed-0 V reference also has 20 currents summing to 1 A
            ref_i = lay["fixed_zero_volt_reference"]["via_currents_a"]
            self.assertEqual(len(ref_i), 20)
            self.assertAlmostEqual(sum(ref_i), 1.0, places=6, msg=cid)
            self.assertGreater(min(ref_i), 0.0, msg=cid)

    def test_summary_ranges_and_20c_budget_conversion(self):
        s = self.res["summary"]
        self.assertEqual(s["n_expected"], 12)
        self.assertEqual(s["n_layouts_total"], 12)
        self.assertEqual(s["n_verified"], 12)
        self.assertEqual(s["n_failed"], 0)
        self.assertTrue(s["complete"])

        def _check_stats(stats, getter, name):
            vals = [(getter(l), l["coupon_id"]) for l in self.layouts]
            lo = min(vals, key=lambda p: p[0])
            hi = max(vals, key=lambda p: p[0])
            self.assertAlmostEqual(stats["min"], lo[0], places=12, msg=name)
            self.assertAlmostEqual(stats["max"], hi[0], places=12, msg=name)
            self.assertAlmostEqual(stats["mean"], sum(v for v, _ in vals) / 12.0, places=12, msg=name)
            self.assertEqual(stats["min_coupon_id"], lo[1], msg=name)
            self.assertEqual(stats["max_coupon_id"], hi[1], msg=name)

        _check_stats(s["coupled_sharing_factor"], lambda l: l["coupled"]["sharing_factor"], "S")
        _check_stats(s["coupled_geometry_factor_total"], lambda l: l["coupled"]["geometry_factor_total"], "Kt")
        _check_stats(s["coupled_geometry_factor_sheet"], lambda l: l["coupled"]["geometry_factor_sheet"], "Ks")
        _check_stats(s["coupled_r_sheet_eff_ohm"], lambda l: l["coupled"]["r_sheet_eff_ohm"], "Rsheet")
        _check_stats(s["coupled_r_barrel_eff_ohm"], lambda l: l["coupled"]["r_barrel_eff_ohm"], "Rbarrel")
        _check_stats(s["coupled_r_total_eff_ohm"], lambda l: l["coupled"]["r_total_eff_ohm"], "Rtotal")
        _check_stats(
            s["coupled_via_current_max_over_mean"],
            lambda l: l["coupled"]["via_current_max_over_mean"],
            "Imax/mean",
        )
        _check_stats(
            s["coupled_via_current_min_over_mean"],
            lambda l: l["coupled"]["via_current_min_over_mean"],
            "Imin/mean",
        )
        _check_stats(
            s["fixed0v_sharing_factor"],
            lambda l: l["fixed_zero_volt_reference"]["metrics"]["sharing_factor"],
            "S_fixed0v",
        )
        _check_stats(
            s["fixed0v_geometry_factor_total"],
            lambda l: l["fixed_zero_volt_reference"]["metrics"]["geometry_factor_total"],
            "Kt_fixed0v",
        )

        # S / K ranges are physically reasonable for N=20 (coupling >= 1; S below fixed-0 V)
        self.assertGreaterEqual(s["coupled_sharing_factor"]["min"], 1.0 - 1e-9)
        self.assertLess(s["coupled_sharing_factor"]["max"], 2.0)
        self.assertGreater(s["coupled_geometry_factor_total"]["min"], 1.0)
        self.assertLess(s["coupled_geometry_factor_total"]["max"], 2.0)
        self.assertLess(s["coupled_sharing_factor"]["max"], s["fixed0v_sharing_factor"]["min"])

        # 66.64 A RMS, 20 degC barrel loss budget: P(66.64 A) = p_barrel(1 A) * 66.64^2
        b = s["loss_budget_20c_66p64a"]
        self.assertEqual(b["i_rms_a"], I_RMS)
        self.assertEqual(b["temp_c"], 20.0)
        self.assertEqual(b["budget_w"], P_BUDGET)
        self.assertEqual(b["n_vias"], 20)
        expected_p = {}
        expected_pass = {}
        expected_nmin = {}
        for lay in self.layouts:
            cid = lay["coupon_id"]
            p20 = lay["coupled"]["p_barrel_w"] * I_RMS**2
            block = lay["loss_budget_66p64a_20c"]
            self.assertAlmostEqual(block["p_barrel_w_at_20c"], p20, places=12, msg=cid)
            self.assertAlmostEqual(block["p_sheet_w_at_20c"], lay["coupled"]["p_sheet_w"] * I_RMS**2, places=12)
            self.assertAlmostEqual(block["p_total_w_at_20c"], lay["coupled"]["p_total_w"] * I_RMS**2, places=12)
            self.assertEqual(block["barrel_budget_0p25w_pass"], p20 <= P_BUDGET, msg=cid)
            nmin = int(math.ceil(20 * p20 / P_BUDGET))
            self.assertEqual(block["n_min_fixed_S_assumption"], nmin, msg=cid)
            expected_p[cid] = p20
            expected_pass[cid] = p20 <= P_BUDGET
            expected_nmin[cid] = nmin
        _check_stats(b["p_barrel_w"], lambda l: expected_p[l["coupon_id"]], "P_barrel_20C")
        self.assertEqual(b["pass_by_coupon"], expected_pass)
        self.assertEqual(b["pass_count_0p25w"], sum(expected_pass.values()))
        self.assertEqual(b["pass_count_label"], f"{sum(expected_pass.values())}/12")
        self.assertEqual(b["n_min_fixed_S_by_coupon"], expected_nmin)
        self.assertEqual(b["n_min_fixed_S_range"], [min(expected_nmin.values()), max(expected_nmin.values())])
        # plausibility of the teaching budget conversion for this parameter set
        for p20 in expected_p.values():
            self.assertGreater(p20, 0.2)
            self.assertLess(p20, 0.5)
        self.assertGreaterEqual(b["n_min_fixed_S_range"][0], 20)
        self.assertLessEqual(b["n_min_fixed_S_range"][1], 100)
        # 0.25 W budget: all 12 are above budget here (min 0.2914 W > 0.25 W)
        self.assertEqual(b["pass_count_0p25w"], 0, "all N=20 coupled layouts exceed 0.25 W barrel loss at 66.64 A RMS")

    def test_reused_best_worst_matches_existing_probe_and_budget_summary(self):
        self.assertEqual(self.by_coupon[BEST_ID]["label"], "best_fixed0v")
        self.assertEqual(self.by_coupon[WORST_ID]["label"], "worst_fixed0v")
        reuse = self.res["reuse"]
        self.assertEqual(set(reuse["reused_coupon_ids"]), {BEST_ID, WORST_ID})
        self.assertEqual(len(reuse["computed_coupon_ids"]), 10)
        self.assertEqual(set(reuse["computed_coupon_ids"]) | set(reuse["reused_coupon_ids"]), EXPECTED_COUPON_IDS)
        self.assertTrue(reuse["best_worst_both_reused"])
        for cid in (BEST_ID, WORST_ID):
            lay = self.by_coupon[cid]
            self.assertEqual(lay["provenance"]["source"], "reused_existing_probe_json")
            self.assertTrue(lay["provenance"]["reuse_validation_passed"])
            val = reuse["reuse_validation"][cid]
            self.assertTrue(val["passed"], msg=f"{cid}: {val['reasons']}")
            self.assertTrue(all(val["checks"].values()))
            self.assertEqual(val["reasons"], [])
            self.assertLess(val["max_rel_diff_recomputed_vs_stored"], 1e-8)
        for cid in reuse["computed_coupon_ids"]:
            self.assertEqual(self.by_coupon[cid]["provenance"]["source"], "computed_real_femm_worker")

        # Cross-check against the pre-existing best/worst probe JSON (read-only)
        if EXISTING_PROBE.exists():
            probe = json.loads(EXISTING_PROBE.read_text(encoding="utf-8"))
            probe_by = {l["coupon_id"]: l for l in probe["layouts"]}
            for cid in (BEST_ID, WORST_ID):
                old = probe_by[cid]["comparison"]["coupled"]
                new = self.by_coupon[cid]["coupled"]
                for key in ("sharing_factor", "geometry_factor_total", "geometry_factor_sheet",
                            "r_sheet_eff_ohm", "r_barrel_eff_ohm", "r_total_eff_ohm",
                            "p_sheet_w", "p_barrel_w", "p_total_w"):
                    self.assertAlmostEqual(new[key], old[key], places=12, msg=f"{cid}.{key}")
                for a, b in zip(new["via_currents_a"], probe_by[cid]["coupled_model"]["via_currents_a"]):
                    self.assertAlmostEqual(a, b, places=12)
        # Cross-check the budget convention against the existing 2-layout loss summary
        if EXISTING_BUDGET.exists():
            old_budget = json.loads(EXISTING_BUDGET.read_text(encoding="utf-8"))
            old_by = {l["coupon_id"]: l for l in old_budget["layouts"]}
            for cid in (BEST_ID, WORST_ID):
                old = old_by[cid]
                new_b = self.by_coupon[cid]["loss_budget_66p64a_20c"]
                self.assertAlmostEqual(new_b["p_barrel_w_at_20c"], old["p_barrel_w_at_20c"], places=12)
                self.assertEqual(new_b["barrel_budget_0p25w_pass"], old["barrel_budget_0p25w_pass_at_20c"])
                self.assertEqual(new_b["n_min_fixed_S_assumption"], old["n_min_fixed_S_assumption_at_20c"])
                self.assertAlmostEqual(
                    self.by_coupon[cid]["coupled"]["sharing_factor"], old["sharing_factor_S"], places=12
                )

    def test_ranking_and_raw_manifest_deleted(self):
        ranking = self.res["ranking"]
        self.assertEqual(len(ranking["coupled_K_geom_total_order_best_to_worst"]), 12)
        self.assertEqual(set(ranking["coupled_K_geom_total_order_best_to_worst"]), EXPECTED_COUPON_IDS)
        self.assertEqual(set(ranking["fixed0v_K_geom_total_order_best_to_worst"]), EXPECTED_COUPON_IDS)
        ordered = sorted(self.layouts, key=lambda l: l["coupled"]["geometry_factor_total"])
        self.assertEqual(ranking["coupled_K_geom_total_order_best_to_worst"], [l["coupon_id"] for l in ordered])
        self.assertEqual(ranking["coupled_best_coupon_id"], BEST_ID)
        self.assertEqual(ranking["coupled_worst_coupon_id"], WORST_ID)
        self.assertEqual(ranking["fixed0v_best_coupon_id"], BEST_ID)
        self.assertEqual(ranking["fixed0v_worst_coupon_id"], WORST_ID)
        self.assertTrue(ranking["best_and_worst_preserved"])

        raw = self.res["raw_artifacts"]
        self.assertEqual(Path(raw["temp_root"]), TEMP_ROOT)
        self.assertTrue(raw["deleted_after_summary"])
        self.assertFalse(raw["temp_root_exists_after_delete"])
        self.assertEqual(raw["deleted_bytes"], raw["total_bytes"])
        self.assertGreater(raw["total_bytes"], 1_000_000)
        self.assertGreater(raw["total_files"], 0)
        self.assertFalse(TEMP_ROOT.exists(), "raw temporary directory still exists after summary deletion")
        # manifest totals equal the sum over the 12 layout manifests
        all_files = []
        for lay in self.layouts:
            m = lay["raw_artifacts"]
            self.assertGreaterEqual(m["file_count"], 4)
            self.assertGreater(m["total_bytes"], 0)
            self.assertEqual(m["file_count"], len(m["files"]))
            self.assertEqual(m["total_bytes"], sum(f["size_bytes"] for f in m["files"]))
            kinds = " ".join(f["path"] for f in m["files"])
            self.assertIn(lay["coupon_id"], kinds)
            self.assertIn(".fec", kinds)
            self.assertIn(".anc", kinds)
            self.assertIn("extraction_port_matrix.json", kinds)
            self.assertIn("layout_result.json", kinds)
            for f in m["files"]:
                self.assertGreater(f["size_bytes"], 0)
                self.assertEqual(len(f["sha256"]), 64)
                self.assertTrue(all(ch in "0123456789abcdef" for ch in f["sha256"]))
                self.assertFalse(Path(f["path"]).is_absolute())
            all_files.extend(m["files"])
        self.assertEqual(raw["total_files"], len(all_files))
        self.assertEqual(raw["total_bytes"], sum(f["size_bytes"] for f in all_files))
        # pre-existing probe artifacts must remain untouched/present
        self.assertTrue(EXISTING_PROBE.exists())
        self.assertTrue(EXISTING_RAW.exists())
        self.assertTrue((EXISTING_RAW / BEST_ID / "extraction" / f"{BEST_ID}_extract.fec").exists())
        self.assertTrue((EXISTING_RAW / WORST_ID / "coupled_direct" / f"{WORST_ID}-coupled-direct.anc").exists())


if __name__ == "__main__":
    unittest.main()
