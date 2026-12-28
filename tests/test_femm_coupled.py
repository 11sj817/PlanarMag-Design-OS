"""Tests for the opt-in coupled via-barrel-resistance FEMM network prototype.

Synthetic conductance-matrix tests run without FEMM.  The real-FEMM integration
test is skipped when pyfemm/FEMM is unavailable; it relies on FemmSession's
built-in shared FEMM file lock (no manual lock acquisition here).
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np

from planarmag.solvers.femm.adapter import (
    FemmSession,
    FemmViaCoupon,
    femm_environment,
    solve_via_coupon,
)
from planarmag.solvers.femm.coupled import (
    N20_LAYOUT_SPECS,
    coupon_resistance_metrics,
    default_n20_probe_coupons,
    extract_port_conductance_matrix,
    run_n20_coupled_probe,
    solve_coupled_network,
    solve_femm_with_via_potentials,
    solve_fixed_zero_volt_network,
)

ROOT = Path(__file__).resolve().parents[1]
PROBE_DIR = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe"
N20_PROBE = PROBE_DIR / "n20_coupled_probe.json"
LAYOUT_N20_DIR = ROOT / "artifacts" / "data_factory" / "femm_layout_n20"
N20_BEST = "layout20-r5c4-rect-p1.0"
N20_WORST = "layout20-r4c5-staggered-p1.4"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _two_branch_conductance(r_sheet_1: float, r_sheet_2: float) -> np.ndarray:
    """3-port star sheet: inlet node 0 connected to via 1 and via 2 by sheet resistors."""
    g1, g2 = 1.0 / r_sheet_1, 1.0 / r_sheet_2
    return np.array(
        [
            [g1 + g2, -g1, -g2],
            [-g1, g1, 0.0],
            [-g2, 0.0, g2],
        ],
        dtype=float,
    )


def _general_conductance() -> np.ndarray:
    """4-port connected Laplacian with direct via-via sheet coupling."""
    edges = [
        (0, 1, 1.0 / 1.0e-3),
        (0, 2, 1.0 / 2.0e-3),
        (0, 3, 1.0 / 1.5e-3),
        (1, 2, 1.0 / 10.0e-3),
        (2, 3, 1.0 / 20.0e-3),
        (1, 3, 1.0 / 15.0e-3),
    ]
    g = np.zeros((4, 4), dtype=float)
    for a, b, w in edges:
        g[a, a] += w
        g[b, b] += w
        g[a, b] -= w
        g[b, a] -= w
    return g


class TestCoupledNetworkSynthetic(unittest.TestCase):
    def assertClose(self, a: float, b: float, rel: float = 1e-10, abs_tol: float = 1e-15) -> None:
        self.assertLessEqual(abs(a - b), max(abs_tol, rel * max(abs(a), abs(b))), msg=f"{a!r} vs {b!r}")

    def test_single_via_two_port_analytic(self):
        g_sheet = 2000.0  # S -> R_sheet = 0.5 mOhm
        r_b = 1.0e-3
        i_total = 10.0
        g = [[g_sheet, -g_sheet], [-g_sheet, g_sheet]]
        res = solve_coupled_network(g, r_b, i_total)
        self.assertEqual(res["status"], "PASSED")
        r_sheet = 1.0 / g_sheet
        v_in_expected = i_total * (r_sheet + r_b)
        self.assertClose(res["v_in_v"], v_in_expected)
        self.assertClose(res["via_currents_a"][0], i_total)
        self.assertClose(res["via_electrode_potentials_v"][0], r_b * i_total)
        self.assertClose(res["p_sheet_w"], i_total**2 * r_sheet)
        self.assertClose(res["p_barrel_w"], i_total**2 * r_b)
        self.assertClose(res["p_total_w"], i_total**2 * (r_sheet + r_b))
        self.assertClose(res["r_eq_ohm"], r_sheet + r_b)
        self.assertClose(res["r_total_eff_ohm"], r_sheet + r_b)
        self.assertClose(res["sharing_factor"], 1.0)
        c = res["checks"]
        self.assertTrue(c["kcl_ok"] and c["energy_ok"] and c["non_negativity_ok"])
        self.assertLess(c["kcl_residual_rel"], 1e-12)
        self.assertLess(c["energy_balance_residual_rel"], 1e-12)

        # zero-barrel limit equals the old fixed-0 V result
        fixed = solve_fixed_zero_volt_network(g, i_total)
        self.assertClose(fixed["via_currents_a"][0], i_total)
        self.assertClose(fixed["v_in_v"], i_total * r_sheet)
        limit = solve_coupled_network(g, 1e-12, i_total)
        self.assertClose(limit["via_currents_a"][0], fixed["via_currents_a"][0], rel=1e-9)
        self.assertClose(limit["p_sheet_w"], fixed["p_sheet_w"], rel=1e-9)

    def test_two_vias_unequal_barrel_resistance_analytic(self):
        r_sheet_1, r_sheet_2 = 1.0e-3, 2.0e-3
        r_b1, r_b2 = 2.0e-3, 0.5e-3
        i_total = 3.0
        g = _two_branch_conductance(r_sheet_1, r_sheet_2)
        res = solve_coupled_network(g, [r_b1, r_b2], i_total)

        branch_1 = r_sheet_1 + r_b1
        branch_2 = r_sheet_2 + r_b2
        g_eq = 1.0 / branch_1 + 1.0 / branch_2
        v_in = i_total / g_eq
        i1, i2 = v_in / branch_1, v_in / branch_2
        sharing = 2.0 * (i1**2 + i2**2) / (i1 + i2) ** 2
        p_sheet = i1**2 * r_sheet_1 + i2**2 * r_sheet_2
        p_barrel = i1**2 * r_b1 + i2**2 * r_b2

        self.assertEqual(res["status"], "PASSED")
        self.assertClose(res["v_in_v"], v_in)
        self.assertClose(res["via_currents_a"][0], i1)
        self.assertClose(res["via_currents_a"][1], i2)
        self.assertClose(res["via_electrode_potentials_v"][0], r_b1 * i1)
        self.assertClose(res["via_electrode_potentials_v"][1], r_b2 * i2)
        self.assertClose(res["sum_via_current_a"], i_total)
        self.assertClose(res["sharing_factor"], sharing)
        self.assertClose(res["p_sheet_w"], p_sheet)
        self.assertClose(res["p_barrel_w"], p_barrel)
        self.assertClose(res["p_total_w"], p_sheet + p_barrel)
        self.assertClose(res["p_in_w"], v_in * i_total)
        self.assertClose(res["r_eq_ohm"], v_in / i_total)
        self.assertClose(res["r_sheet_eff_ohm"], p_sheet / i_total**2)
        self.assertClose(res["r_barrel_eff_ohm"], p_barrel / i_total**2)
        self.assertGreater(res["via_currents_a"][1], res["via_currents_a"][0])  # branch 2 has lower total R (2.5 vs 3.0 mOhm)
        self.assertGreater(res["sharing_factor"], 1.0)
        c = res["checks"]
        self.assertTrue(c["kcl_ok"] and c["energy_ok"] and c["power_identity_ok"] and c["barrel_law_ok"] and c["non_negativity_ok"])
        self.assertLess(c["kcl_residual_rel"], 1e-12)
        self.assertLess(c["energy_balance_residual_rel"], 1e-12)

    def test_general_network_matches_full_nodal_reference(self):
        g = _general_conductance()
        r_b = [1.0e-3, 2.0e-3, 0.5e-3]
        i_total = 5.0
        res = solve_coupled_network(g, r_b, i_total)

        # Independent reference: full nodal admittance including barrel conductances.
        n = 3
        m_ref = g.copy()
        for k in range(n):
            m_ref[k + 1, k + 1] += 1.0 / r_b[k]
        rhs = np.zeros(n + 1)
        rhs[0] = i_total
        x_ref = np.linalg.solve(m_ref, rhs)
        v_in_ref = float(x_ref[0])
        v_via_ref = x_ref[1:]
        i_ref = v_via_ref / np.asarray(r_b)
        p_sheet_ref = float(x_ref @ (g @ x_ref))
        p_barrel_ref = float(np.sum(np.asarray(r_b) * i_ref**2))

        self.assertClose(res["v_in_v"], v_in_ref)
        for k in range(n):
            self.assertClose(res["via_currents_a"][k], float(i_ref[k]))
            self.assertClose(res["via_electrode_potentials_v"][k], float(v_via_ref[k]))
        self.assertClose(res["p_sheet_w"], p_sheet_ref, rel=1e-9)
        self.assertClose(res["p_barrel_w"], p_barrel_ref, rel=1e-9)
        self.assertClose(res["p_total_w"], p_sheet_ref + p_barrel_ref, rel=1e-9)
        self.assertClose(res["v_in_v"] * i_total, p_sheet_ref + p_barrel_ref, rel=1e-9)
        self.assertClose(res["r_eq_ohm"], (p_sheet_ref + p_barrel_ref) / i_total**2, rel=1e-9)
        self.assertEqual(res["status"], "PASSED")
        self.assertLess(res["checks"]["kcl_residual_rel"], 1e-12)
        self.assertLess(res["checks"]["energy_balance_residual_rel"], 1e-12)
        self.assertTrue(res["checks"]["non_negativity_ok"])

        # same network with zero-ish barrel R equals fixed-0 V solution
        fixed = solve_fixed_zero_volt_network(g, i_total)
        self.assertLess(fixed["v_in_v"], res["v_in_v"])
        # With unequal R_b the coupling may increase OR decrease sharing relative to
        # fixed-0 V (here R_b = 1/2/0.5 mOhm pushes current toward the low-R_b via),
        # but total dissipation at fixed-0 V is still an upper bound (Thomson).
        p_total_fixed = fixed["p_sheet_w"] + float(np.sum(np.asarray(r_b) * np.asarray(fixed["via_currents_a"]) ** 2))
        self.assertGreaterEqual(p_total_fixed, res["p_total_w"] - 1e-15)
        limit = solve_coupled_network(g, [1e-12] * n, i_total)
        for k in range(n):
            self.assertClose(limit["via_currents_a"][k], fixed["via_currents_a"][k], rel=1e-8)
        self.assertClose(limit["p_sheet_w"], fixed["p_sheet_w"], rel=1e-8)

    def test_coupling_reduces_total_resistance_relative_to_fixed_zero_volt(self):
        g = _general_conductance()
        r_b = 1.5e-3
        i_total = 2.0
        fixed = solve_fixed_zero_volt_network(g, i_total)
        coupled = solve_coupled_network(g, r_b, i_total)
        p_total_fixed = fixed["p_sheet_w"] + r_b * sum(i * i for i in fixed["via_currents_a"])
        # Thomson principle: constrained fixed-0 V flow cannot have lower total dissipation.
        self.assertGreaterEqual(p_total_fixed, coupled["p_total_w"] - 1e-15)
        # ... while the coupled sheet loss is higher (more spreading) and barrel loss lower.
        self.assertGreater(coupled["p_sheet_w"], fixed["p_sheet_w"])
        barrel_fixed = r_b * sum(i * i for i in fixed["via_currents_a"])
        self.assertLess(coupled["p_barrel_w"], barrel_fixed)
        self.assertLess(coupled["sharing_factor"], fixed["sharing_factor"])
        self.assertGreater(coupled["sharing_factor"], 1.0)

    def test_temperature_scaling_invariance(self):
        # Uniform conductivity change scales G -> G / s and R_b -> R_b * s with
        # s = rho(T)/rho(20C); currents, sharing and K_geom are unchanged and
        # resistances scale by s.
        g = _general_conductance()
        r_b = np.array([1.0e-3, 2.0e-3, 0.5e-3])
        i_total = 4.0
        s = 1.0 + 0.00393 * (100.0 - 20.0)
        base = solve_coupled_network(g, r_b, i_total)
        hot = solve_coupled_network(g / s, r_b * s, i_total)
        for a, b in zip(base["via_currents_a"], hot["via_currents_a"]):
            self.assertClose(a, b, rel=1e-12)
        self.assertClose(base["sharing_factor"], hot["sharing_factor"], rel=1e-12)
        self.assertClose(hot["r_total_eff_ohm"], base["r_total_eff_ohm"] * s, rel=1e-10)
        self.assertClose(hot["p_total_w"], base["p_total_w"] * s, rel=1e-10)
        self.assertClose(hot["p_sheet_w"], base["p_sheet_w"] * s, rel=1e-10)

    def test_symmetrization_and_diagnostics(self):
        g = _general_conductance()
        g_asym = g.copy()
        g_asym[0, 1] *= 1.01  # deliberately break reciprocity
        res = solve_coupled_network(g_asym, 1e-3, 1.0, symmetrize=True)
        self.assertGreater(res["checks"]["reciprocity_before_symmetrization_rel"], 1e-3)
        ref = solve_coupled_network(0.5 * (g_asym + g_asym.T), 1e-3, 1.0)
        for a, b in zip(res["via_currents_a"], ref["via_currents_a"]):
            self.assertClose(a, b, rel=1e-12)

    def test_non_physical_matrix_is_flagged_failed(self):
        g = [[1.0, 1.0], [1.0, 1.0]]  # not a passive Laplacian (negative via current)
        res = solve_coupled_network(g, 1e-3, 1.0)
        self.assertEqual(res["status"], "FAILED")
        self.assertFalse(res["checks"]["non_negativity_ok"])
        self.assertLess(res["via_currents_a"][0], 0.0)

    def test_invalid_inputs_raise(self):
        g = _two_branch_conductance(1e-3, 2e-3)
        with self.assertRaises(ValueError):
            solve_coupled_network([[1.0, 2.0]], 1e-3, 1.0)  # not square
        with self.assertRaises(ValueError):
            solve_coupled_network([[1.0]], 1e-3, 1.0)  # only one port
        with self.assertRaises(ValueError):
            solve_coupled_network([[1.0, float("nan")], [float("nan"), 1.0]], 1e-3, 1.0)
        with self.assertRaises(ValueError):
            solve_coupled_network([[0.0, 0.0], [0.0, 0.0]], 1e-3, 1.0)
        with self.assertRaises(ValueError):
            solve_coupled_network(g, -1e-3, 1.0)
        with self.assertRaises(ValueError):
            solve_coupled_network(g, 0.0, 1.0)
        with self.assertRaises(ValueError):
            solve_coupled_network(g, [1e-3, 2e-3, 3e-3], 1.0)  # wrong length
        with self.assertRaises(ValueError):
            solve_coupled_network(g, [1e-3, float("inf")], 1.0)
        with self.assertRaises(ValueError):
            solve_coupled_network(g, 1e-3, 0.0)
        with self.assertRaises(ValueError):
            solve_fixed_zero_volt_network(g, -1.0)

    def test_coupon_metrics_single_via_ideal_uniform_sheet(self):
        coupon = FemmViaCoupon(
            "u1x1", 1, 1, 1.2e-3, 1.0e-3, 0.30e-3, 25e-6, 1.6e-3, total_current_a=2.0, mesh_size_m=0.15e-3
        )
        ana = coupon.analytical()
        g_sheet = 1.0 / ana["r_sheet_ideal_ohm"]
        g = [[g_sheet, -g_sheet], [-g_sheet, g_sheet]]
        i_total = 2.0
        res = solve_coupled_network(g, ana["single_via_r_dc_ohm"], i_total)
        m = coupon_resistance_metrics(
            coupon,
            res["via_currents_a"],
            res["p_sheet_w"],
            p_barrel_w=res["p_barrel_w"],
        )
        self.assertAlmostEqual(m["sharing_factor"], 1.0, places=12)
        self.assertAlmostEqual(m["geometry_factor_sheet"], 1.0, places=12)
        self.assertAlmostEqual(m["geometry_factor_total"], 1.0, places=12)
        self.assertAlmostEqual(m["r_total_eff_ohm"], ana["r_total_ideal_equal_share_ohm"], places=15)
        self.assertAlmostEqual(m["p_barrel_w"], ana["single_via_r_dc_ohm"] * i_total**2, places=15)


class TestFemmCoupledIntegration(unittest.TestCase):
    def test_real_femm_coupled_3x3_coupon(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        coupon = FemmViaCoupon(
            "it_3x3_coupled",
            3,
            3,
            1.2e-3,
            1.0e-3,
            0.30e-3,
            25e-6,
            1.6e-3,
            mesh_size_m=0.15e-3,
        )
        r_b = coupon.analytical()["single_via_r_dc_ohm"]
        with tempfile.TemporaryDirectory(prefix="pmdos_femm_coupled_test_") as tmp:
            tmp_path = Path(tmp)
            with FemmSession() as session:  # owns the shared FEMM lock
                ext = extract_port_conductance_matrix(coupon, session=session)
                self.assertEqual(ext["n_solves"], 10)
                self.assertEqual(ext["n_ports"], 10)
                self.assertEqual(ext["port_names"], ["IN"] + [f"V{k}" for k in range(1, 10)])
                ec = ext["checks"]
                self.assertLess(ec["reciprocity_rel"], 1e-2)
                self.assertLess(ec["row_sum_sym_rel"], 1e-4)
                self.assertTrue(ec["passivity_ok"])
                self.assertTrue(ec["vv_positive_definite_ok"])
                self.assertLess(ec["max_block_vs_driven_power_rel"], 1e-2)
                g = np.asarray(ext["conductance_s"])
                self.assertEqual(g.shape, (10, 10))
                self.assertGreater(g[0, 0], 0.0)
                self.assertTrue(np.all(np.diag(g)[1:] > 0.0))

                coupled = solve_coupled_network(g, r_b, coupon.total_current_a)
                self.assertEqual(coupled["status"], "PASSED", coupled["checks"])
                self.assertTrue(coupled["checks"]["kcl_ok"])
                self.assertTrue(coupled["checks"]["energy_ok"])
                self.assertTrue(coupled["checks"]["power_identity_ok"])
                self.assertTrue(coupled["checks"]["non_negativity_ok"])
                self.assertLess(coupled["checks"]["kcl_residual_rel"], 1e-6)
                self.assertLess(coupled["checks"]["energy_balance_residual_rel"], 1e-6)
                self.assertTrue(all(i >= 0.0 for i in coupled["via_currents_a"]))
                self.assertEqual(len(coupled["via_currents_a"]), 9)
                self.assertAlmostEqual(coupled["sum_via_current_a"], coupon.total_current_a, places=5)

                fixed = solve_fixed_zero_volt_network(g, coupon.total_current_a)
                self.assertEqual(fixed["status"], "PASSED")

                old = solve_via_coupon(coupon, tmp_path / "old", session=session, write_artifacts=False)
                self.assertEqual(old["status"], "PASSED")
                max_diff_rel = max(
                    abs(a - b) for a, b in zip(old["via_currents_a"], fixed["via_currents_a"])
                ) / coupon.total_current_a
                self.assertLess(max_diff_rel, 1e-2)

                direct = solve_femm_with_via_potentials(
                    coupon,
                    coupled["via_electrode_potentials_v"],
                    tmp_path / "direct",
                    session=session,
                    write_artifacts=False,
                )
            self.assertEqual(direct["status"], "PASSED")
            self.assertLess(direct["metrics"]["kcl_via_residual_rel"], 1e-5)
            max_direct_diff = max(
                abs(a - b) for a, b in zip(direct["via_currents_a"], coupled["via_currents_a"])
            ) / coupon.total_current_a
            self.assertLess(max_direct_diff, 1e-2)
            p_sheet_rel = abs(direct["metrics"]["p_sheet_w"] - coupled["p_sheet_w"]) / coupled["p_sheet_w"]
            self.assertLess(p_sheet_rel, 1e-2)

            # Physics sanity: barrel feedback reduces the unphysical current crowding.
            self.assertGreater(fixed["sharing_factor"], 1.0)
            self.assertLess(coupled["sharing_factor"], fixed["sharing_factor"])
            self.assertGreaterEqual(coupled["sharing_factor"], 1.0 - 1e-9)
            # Old fixed-0 V total dissipation is an upper bound on the coupled total.
            old_barrel = r_b * sum(i * i for i in old["via_currents_a"])
            old_total = old["metrics"]["p_sheet_w"] + old_barrel
            self.assertGreaterEqual(old_total, coupled["p_total_w"] - 1e-9 * old_total)


class TestFemmCoupledProbeArtifact(unittest.TestCase):
    def test_probe_artifact_verified(self):
        p = PROBE_DIR / "3x3-r3c3-rect-p1.2x1.0_coupled_probe.json"
        if not p.exists():
            self.skipTest(f"probe artifact not generated yet: {p}")
        res = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(res["schema"], "femm_coupled_probe_v1")
        self.assertEqual(res["status"], "VERIFIED")
        self.assertTrue(res["verified"])
        self.assertTrue(all(res["checks"].values()), [k for k, v in res["checks"].items() if not v])
        self.assertEqual(res["tier"], "L2_FEMM_2D")
        self.assertEqual(res["extraction"]["n_solves"], 10)
        self.assertEqual(len(res["coupled_model"]["via_currents_a"]), 9)
        cm = res["coupled_model"]["network"]["checks"]
        self.assertTrue(cm["kcl_ok"] and cm["energy_ok"] and cm["non_negativity_ok"])
        self.assertLess(cm["kcl_residual_rel"], 1e-6)
        self.assertLess(cm["energy_balance_residual_rel"], 1e-6)
        self.assertIn("old_fixed0v", res["comparison"])
        self.assertIn("coupled", res["comparison"])
        self.assertTrue((PROBE_DIR / "3x3-r3c3-rect-p1.2x1.0_coupled_probe.md").exists())
        # layout_n20 artifacts must stay untouched by this probe
        n20 = ROOT / "artifacts" / "data_factory" / "femm_layout_n20" / "n20_layout_scan_summary.json"
        self.assertTrue(n20.exists())


class TestN20ProbeCouponSpecs(unittest.TestCase):
    def test_n20_coupon_specs_match_layout_scan_reference(self):
        coupons = {c.coupon_id: c for c in default_n20_probe_coupons()}
        self.assertEqual(set(coupons), {N20_BEST, N20_WORST})
        self.assertEqual([s["coupon_id"] for s in N20_LAYOUT_SPECS], [N20_BEST, N20_WORST])
        best, worst = coupons[N20_BEST], coupons[N20_WORST]
        self.assertEqual((best.n_rows, best.n_cols, best.pattern), (5, 4, "rect"))
        self.assertAlmostEqual(best.pitch_x_m, 1.0e-3)
        self.assertAlmostEqual(best.pitch_y_m, 1.0e-3)
        self.assertEqual((worst.n_rows, worst.n_cols, worst.pattern), (4, 5, "staggered"))
        self.assertAlmostEqual(worst.pitch_x_m, 1.4e-3)
        self.assertAlmostEqual(worst.pitch_y_m, 1.4e-3)
        for coupon in (best, worst):
            self.assertEqual(coupon.n_rows * coupon.n_cols, 20)
            self.assertAlmostEqual(coupon.finished_diameter_m, 0.30e-3)
            self.assertAlmostEqual(coupon.plating_thickness_m, 25e-6)
            self.assertAlmostEqual(coupon.barrel_length_m, 1.6e-3)
            self.assertAlmostEqual(coupon.inlet_length_m, 3.0e-3)
            self.assertAlmostEqual(coupon.edge_margin_m, 1.2e-3)
            self.assertAlmostEqual(coupon.copper_thickness_m, 35e-6)
            self.assertAlmostEqual(coupon.temp_c, 20.0)
            self.assertAlmostEqual(coupon.total_current_a, 1.0)
            self.assertAlmostEqual(coupon.pad_width_m, 6.5e-3)
            ref_path = LAYOUT_N20_DIR / coupon.coupon_id / f"{coupon.coupon_id}.json"
            self.assertTrue(ref_path.exists())
            ref = json.loads(ref_path.read_text(encoding="utf-8"))
            self.assertEqual(ref["status"], "PASSED")
            self.assertEqual(ref["coupon"]["pattern"], coupon.pattern)
            for key in (
                "n_rows", "n_cols", "pitch_x_m", "pitch_y_m", "pad_width_m",
                "finished_diameter_m", "plating_thickness_m", "barrel_length_m",
                "inlet_length_m", "edge_margin_m", "copper_thickness_m", "temp_c",
                "total_current_a", "mesh_size_m",
            ):
                self.assertAlmostEqual(float(ref["coupon"][key]), float(getattr(coupon, key)), places=12, msg=key)


class TestFemmCoupledN20ProbeArtifact(unittest.TestCase):
    def test_n20_probe_artifact_verified(self):
        if not N20_PROBE.exists():
            self.skipTest(f"N=20 probe artifact not generated yet: {N20_PROBE}")
        res = json.loads(N20_PROBE.read_text(encoding="utf-8"))
        self.assertEqual(res["schema"], "femm_n20_coupled_probe_v1")
        self.assertEqual(res["status"], "VERIFIED")
        self.assertTrue(res["verified"])
        self.assertTrue(res["complete"])
        self.assertTrue(all(res["checks"].values()), res["checks"])
        self.assertEqual(res["tier"], "L2_FEMM_2D")
        self.assertIn("DC", res["scope"])
        self.assertIn("NOT_RELEASED", res["scope"])
        self.assertEqual(res["method"]["extraction_solves_per_layout"], "N+1 = 21 (port 0 = inlet, ports 1..20 = via electrodes)")
        self.assertEqual(len(res["layouts"]), 2)
        by_label = {lay["label"]: lay for lay in res["layouts"]}
        self.assertEqual(set(by_label), {"best_fixed0v", "worst_fixed0v"})
        self.assertEqual(by_label["best_fixed0v"]["coupon_id"], N20_BEST)
        self.assertEqual(by_label["worst_fixed0v"]["coupon_id"], N20_WORST)
        expected_port_names = ["IN"] + [f"V{k}" for k in range(1, 21)]
        for label, lay in by_label.items():
            self.assertEqual(lay["status"], "VERIFIED")
            self.assertTrue(lay["verified"])
            self.assertEqual(lay["failed_checks"], [])
            self.assertTrue(all(lay["checks"].values()), [k for k, v in lay["checks"].items() if not v])
            self.assertEqual(lay["extraction"]["n_solves"], 21)
            self.assertEqual(lay["extraction"]["port_names"], expected_port_names)
            self.assertEqual(len(lay["extraction"]["conductance_s"]), 21)
            self.assertEqual(len(lay["extraction"]["conductance_s"][0]), 21)
            self.assertTrue(lay["extraction"]["mesh"]["same_counts_all_ports"])
            # design fields as required for BENCHMARK-001
            d = lay["coupon"]
            self.assertEqual(d["n_rows"] * d["n_cols"], 20)
            self.assertAlmostEqual(d["finished_diameter_m"], 0.30e-3)
            self.assertAlmostEqual(d["plating_thickness_m"], 25e-6)
            self.assertAlmostEqual(d["barrel_length_m"], 1.6e-3)
            self.assertAlmostEqual(d["inlet_length_m"], 3.0e-3)
            self.assertAlmostEqual(d["edge_margin_m"], 1.2e-3)
            self.assertAlmostEqual(d["copper_thickness_m"], 35e-6)
            self.assertAlmostEqual(d["temp_c"], 20.0)
            self.assertAlmostEqual(d["total_current_a"], 1.0)
            self.assertAlmostEqual(d["pad_width_m"], 6.5e-3)
            # fixed-0 V reference must be present and consistent with fixed-0 V from G
            self.assertIsNotNone(lay["fixed_zero_volt_reference"])
            self.assertEqual(lay["fixed_zero_volt_reference"]["status"], "PASSED")
            self.assertTrue(lay["checks"]["reference_femm_input_hash_ok"])
            self.assertTrue(lay["checks"]["reference_femm_solution_hash_ok"])
            self.assertTrue(lay["checks"]["fixed_from_G_matches_reference_ok"])
            self.assertTrue(lay["checks"]["extraction_mesh_matches_reference"])
            # coupled network checks
            cn = lay["coupled_model"]["network"]
            self.assertEqual(cn["status"], "PASSED")
            self.assertTrue(
                cn["checks"]["kcl_ok"]
                and cn["checks"]["energy_ok"]
                and cn["checks"]["power_identity_ok"]
                and cn["checks"]["barrel_law_ok"]
                and cn["checks"]["non_negativity_ok"]
            )
            self.assertLess(cn["checks"]["kcl_residual_rel"], 1e-6)
            self.assertLess(cn["checks"]["energy_balance_residual_rel"], 1e-6)
            self.assertGreaterEqual(cn["via_current_min_a"], 0.0)
            self.assertEqual(len(cn["via_currents_a"]), 20)
            self.assertEqual(len(cn["via_electrode_potentials_v"]), 20)
            self.assertAlmostEqual(cn["sum_via_current_a"], 1.0, places=6)
            self.assertEqual(len(lay["comparison"]["per_via"]), 20)
            # direct FEMM verification
            direct_checks = lay["direct_femm_verification"]["checks"]
            self.assertTrue(
                direct_checks["via_currents_agree_ok"]
                and direct_checks["p_sheet_agree_ok"]
                and direct_checks["v_in_agree_ok"]
                and direct_checks["femm_kcl_ok"]
            )
            ag = lay["direct_femm_verification"]["agreement"]
            self.assertLess(ag["max_via_current_diff_rel_i_total"], 1e-2)
            self.assertLess(ag["p_sheet_rel_diff"], 1e-2)
            # old fixed-0 V vs coupled model physics/accounting
            o = lay["comparison"]["old_fixed0v"]
            c = lay["comparison"]["coupled"]
            self.assertGreater(o["sharing_factor"], c["sharing_factor"])
            self.assertGreaterEqual(c["sharing_factor"], 1.0 - 1e-9)
            self.assertLess(c["geometry_factor_total"], o["geometry_factor_total"])
            self.assertGreater(c["geometry_factor_sheet"], o["geometry_factor_sheet"])
            self.assertGreater(c["p_sheet_w"], o["p_sheet_w"])
            self.assertLess(c["p_barrel_w"], o["p_barrel_w"])
            self.assertLessEqual(c["p_total_w"], o["p_total_w"])
            self.assertGreater(o["via_current_max_over_mean"], c["via_current_max_over_mean"])
        best, worst = by_label["best_fixed0v"], by_label["worst_fixed0v"]
        self.assertEqual((best["coupon"]["n_rows"], best["coupon"]["n_cols"], best["coupon"]["pattern"]), (5, 4, "rect"))
        self.assertAlmostEqual(best["coupon"]["pitch_x_m"], 1.0e-3)
        self.assertAlmostEqual(best["coupon"]["pitch_y_m"], 1.0e-3)
        self.assertEqual((worst["coupon"]["n_rows"], worst["coupon"]["n_cols"], worst["coupon"]["pattern"]), (4, 5, "staggered"))
        self.assertAlmostEqual(worst["coupon"]["pitch_x_m"], 1.4e-3)
        self.assertAlmostEqual(worst["coupon"]["pitch_y_m"], 1.4e-3)
        # the best/worst ranking is preserved under the coupled model
        self.assertLess(
            best["coupled_model"]["coupon_metrics"]["geometry_factor_total"],
            worst["coupled_model"]["coupon_metrics"]["geometry_factor_total"],
        )
        self.assertEqual(res["comparison_summary"]["ranking"]["by_coupled_K_geom_total"], ["best_fixed0v", "worst_fixed0v"])
        self.assertEqual(res["comparison_summary"]["ranking"]["by_old_fixed0v_K_geom_total"], ["best_fixed0v", "worst_fixed0v"])
        # layout_n20 reference artifacts were only read, never rewritten (hash check)
        for cid in (N20_BEST, N20_WORST):
            ref = json.loads((LAYOUT_N20_DIR / cid / f"{cid}.json").read_text(encoding="utf-8"))
            for key in ("femm_input", "femm_solution"):
                p = Path(ref["artifacts"][key])
                self.assertTrue(p.exists())
                self.assertEqual(_sha256_file(p), ref["artifacts"][key + "_sha256"])
        self.assertTrue((PROBE_DIR / "n20_coupled_probe.md").exists())


class TestFemmCoupledN20RealFemmGated(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("PMDOS_RUN_N20_FEMM_COUPLED") == "1" and femm_environment().get("available"),
        "set PMDOS_RUN_N20_FEMM_COUPLED=1 (and provide FEMM/pyfemm) to run the real-FEMM N=20 coupled check; ~25-55 s",
    )
    def test_real_femm_n20_coupled_gated(self):
        raw_ids = os.environ.get("PMDOS_N20_COUPON_IDS", N20_BEST)
        coupon_ids = [x.strip() for x in raw_ids.split(",") if x.strip()]
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_coupled_") as tmp:
            res = run_n20_coupled_probe(
                Path(tmp) / "n20_coupled_probe.json",
                coupon_ids=coupon_ids,
                layout_n20_root=LAYOUT_N20_DIR,
                raw_root=Path(tmp) / "raw",
                write_raw_artifacts=False,
                write_markdown=False,
            )
        self.assertTrue(res["verified"], res.get("checks"))
        self.assertTrue(res["checks"]["all_requested_layouts_completed"])
        self.assertEqual(len(res["layouts"]), len(coupon_ids))
        for lay in res["layouts"]:
            self.assertEqual(lay["status"], "VERIFIED", lay.get("failed_checks"))
            self.assertEqual(lay["extraction"]["n_solves"], 21)
            self.assertEqual(len(lay["coupled_model"]["via_currents_a"]), 20)
            self.assertTrue(lay["coupled_model"]["network"]["checks"]["kcl_ok"])
            self.assertTrue(lay["coupled_model"]["network"]["checks"]["energy_ok"])
            self.assertTrue(lay["coupled_model"]["network"]["checks"]["non_negativity_ok"])


if __name__ == "__main__":
    unittest.main()
