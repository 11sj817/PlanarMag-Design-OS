"""Offline read-only / pure-function tests for V0.1.7 N=20 isothermal temperature analysis.

No FEMM/AEDT call, no network, no DB write. The tests cover:
  * rho(T) factors (1.0 / 1.1572 / 1.3144) reused from copper_resistivity;
  * budget helpers, fixed-S N_min, per-layout linear scaling and invariants;
  * a small synthetic coupled linear network verifying the uniform-scaling
    theorem (fixed-current branch: I_k/S/K invariant, V/P scale by f; fixed-voltage
    branch: currents/losses scale by 1/f with S/K still invariant);
  * missing / malformed / hash-mismatched / structurally invalid source JSON and
    optional V0.1.5 cross-check degradation;
  * synthetic end-to-end payload/CLI generation into a temporary directory;
  * read-only re-derivation of the delivered artifact JSON/MD from the pinned
    source summary (source and V0.1.5 inputs unchanged).
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity  # noqa: E402
from planarmag.core.constants import COPPER_ALPHA_20_PER_K, COPPER_RHO_20_OHM_M  # noqa: E402

_MOD_NAME = "pmdos_assess_n20_coupled_temperature_v017"
_SPEC = importlib.util.spec_from_file_location(
    _MOD_NAME, ROOT / "scripts" / "assess_n20_coupled_temperature_v017.py"
)
assert _SPEC is not None and _SPEC.loader is not None
tempv017 = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = tempv017
_SPEC.loader.exec_module(tempv017)

SOURCE_JSON = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_full" / "n20_coupled_full_summary.json"
V015_JSON = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_loss_summary.json"
ART_JSON = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_temperature_v017.json"
ART_MD = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_temperature_v017.md"

I_RMS = 66.64
P_BUDGET = 0.25
R_B_20C = 0.0010806473723684532
R_SHEET_IDEAL = 0.00022734065934065936
R_BARREL_IDEAL = R_B_20C / 20.0
R_TOTAL_IDEAL = R_SHEET_IDEAL + R_BARREL_IDEAL
MAX_JSON_BYTES = 150 * 1024


# ---------------------------------------------------------------------------
# Synthetic fixture builders (no files, no solver)
# ---------------------------------------------------------------------------


def _currents(n: int = 20, skew: float = 0.0, seed: int = 0) -> list[float]:
    weights = [1.0 + skew * ((k * 7 + seed * 3) % 11) / 10.0 for k in range(n)]
    total = sum(weights)
    return [w / total for w in weights]


def _currents_with_sharing(sharing: float, n: int = 20) -> list[float]:
    """Positive via currents summing to 1 A with S = N*sum(I_k^2) = sharing (1 <= S <= 1.5).

    Uses w_k = (1 + b cos(2 pi k / N))/N with b = sqrt(2(S-1)); then sum(w)=1 and
    N*sum(w^2) = 1 + b^2/2 = S. Positivity requires b < 1 (S < 1.5).
    """
    if not (1.0 <= sharing < 1.5):
        raise ValueError("sharing must be in [1.0, 1.5)")
    b = math.sqrt(max(0.0, 2.0 * (sharing - 1.0)))
    weights = [(1.0 + b * math.cos(2.0 * math.pi * k / n)) / n for k in range(n)]
    total = sum(weights)
    return [w / total for w in weights]


def _fixed0v_metrics(currents: list[float], p_sheet_w: float) -> dict:
    n = len(currents)
    sum_i2 = sum(c * c for c in currents)
    i_total = 1.0
    p_barrel = R_B_20C * sum_i2
    p_total = p_sheet_w + p_barrel
    return {
        "i_total_a": i_total,
        "sum_via_current_a": sum(currents),
        "sharing_factor": n * sum_i2 / i_total**2,
        "geometry_factor_total": p_total / R_TOTAL_IDEAL,
        "geometry_factor_sheet": p_sheet_w / R_SHEET_IDEAL,
        "p_sheet_w": p_sheet_w,
        "p_barrel_w": p_barrel,
        "p_total_w": p_total,
        "r_sheet_eff_ohm": p_sheet_w,
        "r_barrel_eff_ohm": p_barrel,
        "r_total_eff_ohm": p_total,
        "r_sheet_ideal_ohm": R_SHEET_IDEAL,
        "r_barrel_ideal_ohm": R_BARREL_IDEAL,
        "r_total_ideal_ohm": R_TOTAL_IDEAL,
        "single_via_r_dc_ohm": R_B_20C,
        "via_current_max_over_mean": n * max(currents),
        "via_current_min_over_mean": n * min(currents),
    }


def _synthetic_layout(
    idx: int,
    coupon_id: str,
    *,
    sharing: float | None = None,
    p_sheet_w: float | None = None,
    old_skew: float = 2.0,
) -> dict:
    if sharing is None:
        lo, hi = 1.2145300707760835, 1.48
        sharing = lo + (hi - lo) * idx / 11.0
    currents = _currents_with_sharing(sharing)
    old_currents = _currents(skew=old_skew, seed=idx + 7)
    p_sheet = 0.00025 * (1.0 + 0.02 * idx) if p_sheet_w is None else float(p_sheet_w)
    coupled = _fixed0v_metrics(currents, p_sheet)
    coupled["v_in_v"] = coupled["p_total_w"]
    coupled["via_currents_a"] = currents
    coupled["via_barrel_area_m2"] = 2.5525440310417068e-08
    old_sheet = p_sheet * 1.2
    old_block = _fixed0v_metrics(old_currents, old_sheet)
    old_block["via_currents_a"] = old_currents
    pitch = float(coupon_id.rsplit("p", 1)[1])
    pattern = "staggered" if "staggered" in coupon_id else "rect"
    return {
        "label": "synthetic_best" if idx == 0 else ("synthetic_worst" if idx == 11 else coupon_id),
        "coupon_id": coupon_id,
        "fixed0v_rank": idx + 1,
        "fixed0v_role": "best_fixed0v" if idx == 0 else ("worst_fixed0v" if idx == 11 else "other"),
        "status": "VERIFIED",
        "verified": True,
        "failed_checks": [],
        "tier": "L2_FEMM_2D",
        "design": {
            "n_rows": 5,
            "n_cols": 4,
            "n_vias": 20,
            "pattern": pattern,
            "pitch_x_mm": pitch,
            "pitch_y_mm": pitch,
            "pad_width_mm": 6.5,
            "finished_diameter_mm": 0.3,
            "plating_um": 25.0,
            "barrel_length_mm": 1.6,
            "copper_thickness_um": 35.0,
            "temp_c": 20.0,
        },
        "barrel_resistance": {
            "rho_effective_ohm_m": 1.724e-8,
            "temp_c": 20.0,
            "single_via_r_dc_ohm": R_B_20C,
            "via_barrel_area_m2": 2.5525440310417068e-08,
        },
        "coupled": coupled,
        "fixed_zero_volt_reference": {
            "status": "PASSED",
            "metrics": old_block,
            "via_currents_a": old_currents,
        },
    }


def _synthetic_summary(layouts: list[dict] | None = None, **overrides) -> dict:
    if layouts is None:
        layouts = [_synthetic_layout(i, cid) for i, cid in enumerate(sorted(tempv017.EXPECTED_COUPON_IDS))]
    data = {
        "schema": "femm_n20_coupled_full_summary_v1",
        "status": "VERIFIED",
        "verified": True,
        "complete": True,
        "tier": "L2_FEMM_2D",
        "timestamp_utc": "2026-01-01T00:00:00+00:00",
        "benchmark": "BENCHMARK-001",
        "scope": "synthetic fixture for offline tests only",
        "common_parameters": {
            "n_vias": 20,
            "temp_c": 20.0,
            "total_current_a": 1.0,
            "finished_diameter_mm": 0.3,
            "plating_um": 25.0,
            "barrel_length_mm": 1.6,
            "mesh_size_mm": 0.15,
        },
        "layouts": layouts,
        "limitations": ["synthetic fixture; not solver data"],
    }
    data.update(overrides)
    return data


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    raw = path.read_bytes()
    lf = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return _sha256_bytes(lf)


def _write_json_bytes(path: Path, obj: dict) -> str:
    raw = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return _sha256_bytes(raw)


def _solve_dense(a: list[list[float]], b: list[float]) -> list[float]:
    """Small dense Gaussian elimination with partial pivoting (pure Python)."""
    n = len(b)
    m = [list(map(float, a[i])) + [float(b[i])] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-18:
            raise ValueError("singular matrix")
        m[col], m[pivot] = m[pivot], m[col]
        pv = m[col][col]
        for j in range(col, n + 1):
            m[col][j] /= pv
        for r in range(n):
            if r == col:
                continue
            fac = m[r][col]
            if fac:
                for j in range(col, n + 1):
                    m[r][j] -= fac * m[col][j]
    return [m[i][n] for i in range(n)]


def _synthetic_coupled_network(n_vias: int = 5, seed: float = 0.7) -> tuple[list[list[float]], float]:
    """Deterministic symmetric positive-definite port conductance matrix G ((N+1)x(N+1))."""
    size = n_vias + 1
    a = [
        [math.sin(seed * (i + 1) * (j + 1)) + (3.0 if i == j else 0.0) for j in range(size)]
        for i in range(size)
    ]
    g = [[sum(a[k][i] * a[k][j] for k in range(size)) + (0.5 if i == j else 0.0) for j in range(size)] for i in range(size)]
    return g, R_B_20C


def _solve_network(g: list[list[float]], r_b: float, *, i_total: float | None = None, v_in: float | None = None) -> dict:
    """Solve the coupled multi-port system for prescribed total current or terminal voltage."""
    n = len(g) - 1
    g_ii = g[0][0]
    g_vi = [g[k + 1][0] for k in range(n)]
    g_iv = [g[0][k + 1] for k in range(n)]
    g_vv = [[g[k + 1][l + 1] for l in range(n)] for k in range(n)]
    mat = [[(1.0 if k == l else 0.0) + g_vv[k][l] * r_b for l in range(n)] for k in range(n)]
    # a = -(I + G_vv R_b)^-1 G_vi  so that I = a * V_in
    neg_g_vi = [-x for x in g_vi]
    a_vec = _solve_dense(mat, neg_g_vi)
    if i_total is not None and v_in is None:
        denom = g_ii + sum(g_iv[k] * r_b * a_vec[k] for k in range(n))
        v_in = i_total / denom
    elif v_in is not None and i_total is None:
        i_total = (g_ii + sum(g_iv[k] * r_b * a_vec[k] for k in range(n))) * v_in
    else:
        raise ValueError("specify exactly one of i_total or v_in")
    currents = [a_vec[k] * v_in for k in range(n)]
    p_barrel = r_b * sum(i * i for i in currents)
    p_total = v_in * i_total
    p_sheet = p_total - p_barrel
    r_sheet_eff = p_sheet / i_total**2
    r_total_eff = v_in / i_total
    sharing = n * sum(i * i for i in currents) / i_total**2
    return {
        "v_in": v_in,
        "i_total": i_total,
        "currents": currents,
        "sharing_factor": sharing,
        "p_sheet": p_sheet,
        "p_barrel": p_barrel,
        "p_total": p_total,
        "r_sheet_eff": r_sheet_eff,
        "r_total_eff": r_total_eff,
    }


# ---------------------------------------------------------------------------
# Pure tests: rho factors, helpers, layout scaling, network theorem
# ---------------------------------------------------------------------------


class TestRhoFactorsAndHelpers(unittest.TestCase):
    def test_factors_match_copper_resistivity_and_linear_formula(self):
        self.assertEqual(COPPER_RHO_20_OHM_M, 1.724e-8)
        self.assertEqual(COPPER_ALPHA_20_PER_K, 0.00393)
        self.assertAlmostEqual(tempv017.rho_factor(20.0), 1.0, places=12)
        self.assertAlmostEqual(tempv017.rho_factor(60.0), 1.1572, places=12)
        self.assertAlmostEqual(tempv017.rho_factor(100.0), 1.3144, places=12)
        for t in (20.0, 60.0, 100.0):
            self.assertEqual(tempv017.rho_factor(t), copper_resistivity(t) / COPPER_RHO_20_OHM_M)
            self.assertAlmostEqual(tempv017.rho_factor(t), tempv017.linear_rho_factor(t), places=12)
            self.assertAlmostEqual(tempv017.linear_rho_factor(t), 1.0 + 0.00393 * (t - 20.0), places=12)
        self.assertAlmostEqual(tempv017.rho_factor(60.0), 1.1572, places=12)
        self.assertAlmostEqual(tempv017.rho_factor(100.0), 1.3144, places=12)
        for bad in (float("nan"), float("inf"), float("-inf"), -273.15, -260.0):
            with self.assertRaises(ValueError, msg=repr(bad)):
                tempv017.rho_factor(bad)

    def test_temperature_model_block(self):
        model = tempv017.build_temperature_model()
        self.assertEqual(model["temperatures_c"], [20.0, 60.0, 100.0])
        self.assertEqual(model["rho20_ohm_m"], 1.724e-8)
        self.assertEqual(model["alpha20_per_k"], 0.00393)
        self.assertEqual(model["reference_temp_c"], 20.0)
        self.assertIn("copper_resistivity", model["implementation"])
        self.assertIn("not_a_predicted", model["temperature_role"])
        self.assertTrue(model["all_factors_match_linear_formula"])
        self.assertLessEqual(model["max_factor_identity_rel_diff"], 1e-12)
        self.assertEqual([p["temp_c"] for p in model["points"]], [20.0, 60.0, 100.0])
        for point, expected_factor in zip(model["points"], (1.0, 1.1572, 1.3144)):
            t = point["temp_c"]
            self.assertAlmostEqual(point["rho_factor_vs_20c"], expected_factor, places=12)
            self.assertAlmostEqual(point["rho_factor_linear_formula"], expected_factor, places=12)
            self.assertAlmostEqual(point["rho_ohm_m"], copper_resistivity(t), places=20)
            self.assertAlmostEqual(point["rho_ohm_m"], 1.724e-8 * expected_factor, places=20)
            self.assertTrue(point["rho_factor_matches_linear_formula"])

    def test_budget_and_n_min_helpers(self):
        self.assertTrue(tempv017.barrel_budget_pass(0.25))
        self.assertTrue(tempv017.barrel_budget_pass(0.249999))
        self.assertTrue(tempv017.barrel_budget_pass(0.0))
        self.assertFalse(tempv017.barrel_budget_pass(0.2500001))
        for bad in (-0.1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                tempv017.barrel_budget_pass(bad)
        with self.assertRaises(ValueError):
            tempv017.barrel_budget_pass(0.1, 0.0)
        self.assertEqual(tempv017.n_min_fixed_S(0.25), 20)
        self.assertEqual(tempv017.n_min_fixed_S(0.2500001), 21)
        self.assertEqual(tempv017.n_min_fixed_S(0.29142865703543636), 24)
        self.assertEqual(tempv017.n_min_fixed_S(0.3607985194379917), 29)
        self.assertEqual(tempv017.n_min_fixed_S(0.0), 1)
        base = 0.29142865703543636
        self.assertEqual(
            [tempv017.n_min_fixed_S(base * f) for f in (1.0, 1.1572, 1.3144)],
            [24, 27, 31],
        )
        self.assertEqual(tempv017.n_min_fixed_S(0.25, n_vias=20, budget_w=0.25), 20)
        self.assertEqual(tempv017.n_min_fixed_S(0.25, n_vias=30, budget_w=0.25), 30)
        for kwargs in (
            dict(p_barrel_w=-0.1),
            dict(p_barrel_w=float("nan")),
            dict(p_barrel_w=0.1, n_vias=0),
            dict(p_barrel_w=0.1, n_vias=2.5),
            dict(p_barrel_w=0.1, n_vias=True),
            dict(p_barrel_w=0.1, budget_w=0.0),
            dict(p_barrel_w=0.1, budget_w=-1.0),
            dict(p_barrel_w=0.1, budget_w=float("nan")),
        ):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                tempv017.n_min_fixed_S(**kwargs)
        self.assertEqual(tempv017.temp_key(20.0), "20")
        self.assertEqual(tempv017.temp_key(60.0), "60")
        self.assertEqual(tempv017.temp_key(100.0), "100")
        self.assertEqual(tempv017._range([3.0, 1.0, 2.0]), [1.0, 3.0])
        with self.assertRaises(ValueError):
            tempv017._range([])

    def test_analyze_layout_scaling_and_input_immutability(self):
        layout = _synthetic_layout(0, sorted(tempv017.EXPECTED_COUPON_IDS)[0])
        before = copy.deepcopy(layout)
        row = tempv017.analyze_layout(layout)
        self.assertEqual(layout, before)  # pure: input mapping untouched
        c = layout["coupled"]
        p_sheet_20 = c["p_sheet_w"] * I_RMS**2
        p_barrel_20 = c["p_barrel_w"] * I_RMS**2
        p_total_20 = c["p_total_w"] * I_RMS**2
        self.assertEqual(set(row["by_temperature"]), {"20", "60", "100"})
        self.assertLessEqual(row["invariants"]["max_identity_rel_diff_20c"], 1e-9)
        sig = None
        for key, f in (("20", 1.0), ("60", 1.1572), ("100", 1.3144)):
            e = row["by_temperature"][key]
            self.assertEqual(e["temp_c"], float(key))
            self.assertAlmostEqual(e["rho_factor_vs_20c"], f, places=12)
            self.assertAlmostEqual(e["p_sheet_w"], p_sheet_20 * f, places=12)
            self.assertAlmostEqual(e["p_barrel_w"], p_barrel_20 * f, places=12)
            self.assertAlmostEqual(e["p_total_w"], p_total_20 * f, places=12)
            self.assertAlmostEqual(e["r_sheet_eff_mohm"], c["r_sheet_eff_ohm"] * 1e3 * f, places=12)
            self.assertAlmostEqual(e["r_barrel_eff_mohm"], c["r_barrel_eff_ohm"] * 1e3 * f, places=12)
            self.assertAlmostEqual(e["r_total_eff_mohm"], c["r_total_eff_ohm"] * 1e3 * f, places=12)
            self.assertEqual(e["barrel_budget_0p25w_pass"], p_barrel_20 * f <= P_BUDGET)
            self.assertFalse(e["barrel_budget_0p25w_pass"])  # synthetic default: ~0.30 W at 20C
            self.assertEqual(e["n_min_fixed_S_assumption"], tempv017.n_min_fixed_S(p_barrel_20 * f))
            self.assertAlmostEqual(e["barrel_budget_margin_w"], P_BUDGET - p_barrel_20 * f, places=12)
            old_base = layout["fixed_zero_volt_reference"]["metrics"]
            old_sheet_20 = old_base["p_sheet_w"] * I_RMS**2
            old_barrel_20 = old_base["p_barrel_w"] * I_RMS**2
            old_total_20 = old_base["p_total_w"] * I_RMS**2
            old = e["fixed0v_upper_bound"]
            self.assertAlmostEqual(old["p_sheet_w"], old_sheet_20 * f, places=12)
            self.assertAlmostEqual(old["p_barrel_w"], old_barrel_20 * f, places=12)
            self.assertAlmostEqual(old["p_total_w"], old_total_20 * f, places=12)
            self.assertAlmostEqual(old["barrel_ratio_over_coupled"], old_barrel_20 / p_barrel_20, places=12)
            self.assertAlmostEqual(old["total_ratio_over_coupled"], old_total_20 / p_total_20, places=12)
            self.assertEqual(old["barrel_budget_0p25w_pass"], old_barrel_20 * f <= P_BUDGET)
            self.assertEqual(old["n_min_fixed_S_assumption"], tempv017.n_min_fixed_S(old_barrel_20 * f))
            if sig is None:
                sig = (old["barrel_ratio_over_coupled"], old["total_ratio_over_coupled"])
            else:
                self.assertAlmostEqual(old["barrel_ratio_over_coupled"], sig[0], places=12)
                self.assertAlmostEqual(old["total_ratio_over_coupled"], sig[1], places=12)
        self.assertEqual(row["invariants"]["sharing_factor_S"], c["sharing_factor"])
        self.assertEqual(row["invariants"]["geometry_factor_total"], c["geometry_factor_total"])
        self.assertEqual(row["invariants"]["geometry_factor_sheet"], c["geometry_factor_sheet"])
        # spot-check base-20C fields
        base = row["base_20c_at_target_current"]
        self.assertAlmostEqual(base["p_barrel_w"], p_barrel_20, places=12)
        self.assertAlmostEqual(base["p_sheet_w"], p_sheet_20, places=12)
        self.assertAlmostEqual(base["p_total_w"], p_total_20, places=12)
        self.assertAlmostEqual(base["barrel_loss_share_of_total_at_20c"], p_barrel_20 / p_total_20, places=12)
        # source 1 A values are recorded unchanged
        src = row["source_20c_values_at_1a"]
        self.assertEqual(src["p_sheet_w"], c["p_sheet_w"])
        self.assertEqual(src["p_barrel_w"], c["p_barrel_w"])
        self.assertEqual(src["p_total_w"], c["p_total_w"])

    def test_layout_budget_pass_count_can_shrink_with_temperature(self):
        cid = sorted(tempv017.EXPECTED_COUPON_IDS)[0]
        # S = 1.02 -> P_barrel(20C) = R_b * (S/20) * 66.64^2 ~= 0.2447 W: passes at 20C, fails at 60/100C
        layout = _synthetic_layout(0, cid, sharing=1.02)
        row = tempv017.analyze_layout(layout)
        p20 = R_B_20C * (1.02 / 20.0) * I_RMS**2
        self.assertAlmostEqual(p20, 0.244750819538138, places=12)
        self.assertLess(p20, P_BUDGET)
        self.assertGreater(p20 * 1.1572, P_BUDGET)
        self.assertTrue(row["by_temperature"]["20"]["barrel_budget_0p25w_pass"])
        self.assertFalse(row["by_temperature"]["60"]["barrel_budget_0p25w_pass"])
        self.assertFalse(row["by_temperature"]["100"]["barrel_budget_0p25w_pass"])
        self.assertEqual(
            [row["by_temperature"][k]["n_min_fixed_S_assumption"] for k in ("20", "60", "100")],
            [tempv017.n_min_fixed_S(p20 * f) for f in (1.0, 1.1572, 1.3144)],
        )
        self.assertEqual(
            [row["by_temperature"][k]["n_min_fixed_S_assumption"] for k in ("20", "60", "100")],
            [20, 23, 26],
        )
        # A high-loss layout fails at all three temperatures
        high = tempv017.analyze_layout(_synthetic_layout(1, cid, sharing=1.48))
        self.assertFalse(any(v["barrel_budget_0p25w_pass"] for v in high["by_temperature"].values()))

    def test_network_uniform_scaling_theorem_numeric(self):
        g20, rb20 = _synthetic_coupled_network(n_vias=5)
        base = _solve_network(g20, rb20, i_total=1.0)
        self.assertGreater(base["p_sheet"], 0.0)
        self.assertGreater(base["p_barrel"], 0.0)
        self.assertGreaterEqual(base["sharing_factor"], 1.0)
        k_total_20 = base["r_total_eff"] / R_TOTAL_IDEAL
        k_sheet_20 = base["r_sheet_eff"] / R_SHEET_IDEAL
        for f in (1.0, 1.1572, 1.3144):
            # Uniform isothermal scaling: G(T)=G20/f, R_b(T)=f*R_b20
            g_t = [[v / f for v in row] for row in g20]
            rb_t = rb20 * f
            fixed_i = _solve_network(g_t, rb_t, i_total=1.0)
            # same dimensionless current sharing / S / K, scaled V and losses
            for a, b in zip(fixed_i["currents"], base["currents"]):
                self.assertAlmostEqual(a, b, places=12)
            self.assertAlmostEqual(fixed_i["sharing_factor"], base["sharing_factor"], places=12)
            self.assertAlmostEqual(fixed_i["i_total"], base["i_total"], places=12)
            self.assertAlmostEqual(fixed_i["v_in"], base["v_in"] * f, places=12)
            self.assertAlmostEqual(fixed_i["p_sheet"], base["p_sheet"] * f, places=12)
            self.assertAlmostEqual(fixed_i["p_barrel"], base["p_barrel"] * f, places=12)
            self.assertAlmostEqual(fixed_i["p_total"], base["p_total"] * f, places=12)
            self.assertAlmostEqual(fixed_i["r_total_eff"] / (R_TOTAL_IDEAL * f), k_total_20, places=12)
            self.assertAlmostEqual(fixed_i["r_sheet_eff"] / (R_SHEET_IDEAL * f), k_sheet_20, places=12)
            # fixed terminal voltage branch: currents and losses scale 1/f, S/K still invariant
            fixed_v = _solve_network(g_t, rb_t, v_in=base["v_in"])
            for a, b in zip(fixed_v["currents"], base["currents"]):
                self.assertAlmostEqual(a, b / f, places=12)
            self.assertAlmostEqual(fixed_v["sharing_factor"], base["sharing_factor"], places=12)
            self.assertAlmostEqual(fixed_v["i_total"], base["i_total"] / f, places=12)
            self.assertAlmostEqual(fixed_v["p_sheet"], base["p_sheet"] / f, places=12)
            self.assertAlmostEqual(fixed_v["p_barrel"], base["p_barrel"] / f, places=12)
            self.assertAlmostEqual(fixed_v["p_total"], base["p_total"] / f, places=12)
            self.assertAlmostEqual(fixed_v["v_in"], base["v_in"], places=12)
            self.assertAlmostEqual(fixed_v["r_total_eff"] / (R_TOTAL_IDEAL * f), k_total_20, places=12)


# ---------------------------------------------------------------------------
# Validation, errors and synthetic end-to-end
# ---------------------------------------------------------------------------


class TestValidationAndErrors(unittest.TestCase):
    def test_validate_accepts_synthetic_and_loads_with_hash(self):
        synth = _synthetic_summary()
        tempv017.validate_source_summary(synth)
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_temp_v017_") as td:
            src = Path(td) / "source.json"
            sha = _write_json_bytes(src, synth)
            data, meta = tempv017.load_source_summary(src, sha)
            self.assertEqual(data, synth)
            self.assertEqual(meta["sha256"], sha)
            self.assertEqual(meta["expected_sha256"], sha)
            self.assertTrue(meta["sha256_matches_expected"])
            self.assertTrue(meta["read_only"])
            self.assertEqual(meta["bytes"], src.stat().st_size)

    def test_missing_and_bad_json_and_hash_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_temp_v017_") as td:
            root = Path(td)
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(root / "does_not_exist.json", None)
            self.assertIn("not found", str(cm.exception))
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(root, None)
            self.assertIn("not a file", str(cm.exception))

            bad = root / "bad.json"
            bad.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(bad, None)
            self.assertIn("invalid JSON", str(cm.exception))

            nan_file = root / "nan.json"
            nan_file.write_text('{"schema": "x", "value": NaN}', encoding="utf-8")
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(nan_file, None)
            self.assertIn("invalid JSON", str(cm.exception))

            inf_file = root / "inf.json"
            inf_file.write_text('{"schema": "x", "value": Infinity}', encoding="utf-8")
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(inf_file, None)
            self.assertIn("invalid JSON", str(cm.exception))

            wrong_root = root / "list.json"
            wrong_root.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(wrong_root, None)
            self.assertIn("JSON object", str(cm.exception))

            # hash mismatch checked before using any number
            good = root / "good.json"
            sha = _write_json_bytes(good, _synthetic_summary())
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(good, "0" * 64)
            self.assertIn("SHA-256 mismatch", str(cm.exception))
            data, meta = tempv017.load_source_summary(good, sha)
            self.assertTrue(meta["sha256_matches_expected"])

            # bad UTF-8
            bin_file = root / "bin.json"
            bin_file.write_bytes(b"\xff\xfe\x00")
            with self.assertRaises(tempv017.SourceDataError) as cm:
                tempv017.load_source_summary(bin_file, None)
            self.assertIn("UTF-8", str(cm.exception))

    def test_structure_validation_rejects_each_defect(self):
        def assert_invalid(mutator, fragment: str):
            data = _synthetic_summary()
            mutator(data)
            with self.assertRaises(tempv017.SourceDataError, msg=fragment) as cm:
                tempv017.validate_source_summary(data)
            self.assertIn(fragment, str(cm.exception))

        assert_invalid(lambda d: d.__setitem__("schema", "other"), "schema must be")
        assert_invalid(lambda d: d.__setitem__("status", "FAILED"), "status must be 'VERIFIED'")
        assert_invalid(lambda d: d.__setitem__("verified", False), "verified must be true")
        assert_invalid(lambda d: d.__setitem__("complete", False), "complete must be true")
        assert_invalid(lambda d: d.__setitem__("layouts", d["layouts"][:11]), "must contain 12")
        assert_invalid(lambda d: d.__setitem__("layouts", "nope"), "layouts must be a list")
        assert_invalid(lambda d: d["layouts"][1].__setitem__("coupon_id", d["layouts"][0]["coupon_id"]), "duplicates")
        assert_invalid(lambda d: d["layouts"][0].__setitem__("status", "FAILED"), "layouts[0].status must be 'VERIFIED'")
        assert_invalid(lambda d: d["layouts"][0].__setitem__("verified", False), "layouts[0].verified must be true")
        assert_invalid(lambda d: d["layouts"][0].__setitem__("failed_checks", ["x"]), "failed_checks must be empty")
        assert_invalid(lambda d: d["layouts"][0]["design"].pop("n_vias"), "design.n_vias is missing")
        assert_invalid(lambda d: d["layouts"][0]["design"].__setitem__("n_vias", 19), "n_vias must be 20")
        assert_invalid(lambda d: d["layouts"][0]["design"].__setitem__("temp_c", 60.0), "design.temp_c must be 20.0")
        assert_invalid(lambda d: d["layouts"][0]["design"].__setitem__("pattern", ""), "design.pattern must be")
        assert_invalid(lambda d: d["layouts"][0]["design"].__setitem__("pitch_x_mm", 0.0), "pitch_x_mm must be > 0")
        assert_invalid(lambda d: d["layouts"][0]["barrel_resistance"].__setitem__("temp_c", 60.0), "barrel_resistance.temp_c must be 20.0")
        assert_invalid(
            lambda d: d["layouts"][0]["barrel_resistance"].__setitem__("single_via_r_dc_ohm", R_B_20C * 1.01),
            "differs from coupled.single_via_r_dc_ohm",
        )
        assert_invalid(lambda d: d["layouts"][0]["coupled"].pop("p_barrel_w"), "coupled.p_barrel_w is missing")
        assert_invalid(lambda d: d["layouts"][0]["coupled"].__setitem__("p_total_w", float("nan")), "finite number")
        assert_invalid(lambda d: d["layouts"][0]["coupled"].__setitem__("sharing_factor", -1.0), "must be > 0")
        assert_invalid(lambda d: d["layouts"][0]["coupled"].__setitem__("via_currents_a", [0.05] * 19), "must have 20 entries")
        assert_invalid(lambda d: d["layouts"][0]["coupled"]["via_currents_a"].__setitem__(0, -0.1), "must be >= 0")
        assert_invalid(lambda d: d["layouts"][0]["coupled"]["via_currents_a"].__setitem__(0, 0.2), "sum")
        assert_invalid(lambda d: d["layouts"][0]["coupled"].__setitem__("via_currents_a", "x"), "via_currents_a must be a list")
        assert_invalid(lambda d: d["layouts"][0]["fixed_zero_volt_reference"]["metrics"].pop("p_total_w"), "metrics.p_total_w is missing")
        assert_invalid(lambda d: d["layouts"][0]["fixed_zero_volt_reference"].__setitem__("via_currents_a", [0.05] * 18), "must have 20 entries")
        assert_invalid(lambda d: d["layouts"][0].__setitem__("fixed0v_rank", 99), "fixed0v_rank values must be 1..12")
        assert_invalid(lambda d: d["common_parameters"].__setitem__("n_vias", 19), "common_parameters.n_vias must be 20")
        assert_invalid(lambda d: d["common_parameters"].__setitem__("temp_c", 60.0), "common_parameters.temp_c must be 20.0")
        assert_invalid(lambda d: d["common_parameters"].__setitem__("total_current_a", 2.0), "common_parameters.total_current_a must be 1.0")
        assert_invalid(lambda d: d.update({"layouts": [d["layouts"][0]] * 12}), "duplicates")

    def test_crosscheck_v015_missing_malformed_and_mismatched(self):
        synth = _synthetic_summary()
        rows = [tempv017.analyze_layout(layout) for layout in synth["layouts"]]
        summary = tempv017.compute_summary(rows)
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_temp_v017_") as td:
            root = Path(td)
            missing = tempv017.crosscheck_v015(root / "missing_v015.json", summary, rows)
            self.assertFalse(missing["available"])
            self.assertIsNone(missing["all_consistent"])
            self.assertIn("not found", missing["reason"])

            bad = root / "bad_v015.json"
            bad.write_text("{broken", encoding="utf-8")
            bad_res = tempv017.crosscheck_v015(bad, summary, rows)
            self.assertFalse(bad_res["available"])
            self.assertIn("invalid JSON", bad_res["reason"])
            self.assertIsNotNone(bad_res["sha256"])

            wrong = root / "wrong_v015.json"
            wrong.write_text("{}", encoding="utf-8")
            wrong_res = tempv017.crosscheck_v015(wrong, summary, rows)
            self.assertFalse(wrong_res["available"])
            self.assertIn("root/summary", wrong_res["reason"])

            # valid JSON with deliberately wrong values -> available but inconsistent, with mismatch names
            mismatched = {
                "status": "VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE",
                "current_rms_a": 66.64,
                "barrel_loss_budget_w": 0.25,
                "rho_ratio_60c_over_20c": 1.1572,
                "summary": {"n_layouts": 12},
                "layouts": [],
            }
            wrong_vals = root / "wrong_vals_v015.json"
            _write_json_bytes(wrong_vals, mismatched)
            res = tempv017.crosscheck_v015(wrong_vals, summary, rows)
            self.assertTrue(res["available"])
            self.assertFalse(res["all_consistent"])
            self.assertGreater(res["comparisons_count"], 0)
            self.assertGreater(len(res["mismatches"]), 0)
            self.assertIn("v015.coupon_id_set_mismatch", res["mismatches"])
            self.assertIn("summary.coupled_barrel_loss_20c_w_range", res["mismatches"])

    def test_build_payload_and_cli_with_synthetic_source(self):
        synth = _synthetic_summary()
        before = copy.deepcopy(synth)
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_temp_v017_") as td:
            root = Path(td)
            src = root / "synthetic_source.json"
            sha = _write_json_bytes(src, synth)
            missing_v015 = root / "no_v015.json"

            payload = tempv017.build_payload(src, sha, missing_v015)
            self.assertEqual(synth, before)  # input data not mutated
            self.assertEqual(_sha256_file(src), sha)  # input file not modified
            self.assertEqual(payload["schema"], "n20_coupled_temperature_v017")
            self.assertEqual(payload["status"], tempv017.STATUS)
            self.assertTrue(payload["temperature_is_input_not_prediction"])
            self.assertEqual(payload["new_solver_runs"], 0)
            self.assertFalse(payload["femm_or_aedt_run"])
            self.assertTrue(payload["source"]["sha256_matches_expected"])
            self.assertEqual(payload["source"]["sha256"], sha)
            self.assertEqual(len(payload["layouts"]), 12)
            self.assertIsInstance(payload["assumptions"], list)
            self.assertGreaterEqual(len(payload["assumptions"]), 7)
            self.assertIsInstance(payload["warnings"], list)
            self.assertGreaterEqual(len(payload["warnings"]), 8)
            self.assertIsInstance(payload["limitations"], list)
            self.assertTrue(any("V0.1.5 cross-check summary unavailable" in w for w in payload["warnings"]))
            self.assertFalse(payload["summary"]["v015_crosscheck"]["available"])
            self.assertTrue(payload["summary"]["temperature_invariance_checks"]["all_20c_identities_within_tolerance"])
            self.assertTrue(payload["summary"]["temperature_invariance_checks"]["all_scaled_values_match_factor"])
            by_t = payload["summary"]["by_temperature"]
            self.assertEqual(set(by_t), {"20", "60", "100"})
            for key, f in (("20", 1.0), ("60", 1.1572), ("100", 1.3144)):
                self.assertAlmostEqual(by_t[key]["rho_factor_vs_20c"], f, places=12)
                # synthetic default fails the 0.25 W barrel budget in every layout at all temperatures
                self.assertEqual(by_t[key]["coupled"]["barrel_budget_0p25w_pass_count"], 0)
                self.assertEqual(by_t[key]["coupled"]["barrel_budget_0p25w_pass_count_label"], "0/12")
                self.assertEqual(len(by_t[key]["coupled"]["n_min_fixed_S_by_coupon"]), 12)
                self.assertEqual(
                    by_t[key]["coupled"]["p_barrel_w_range"],
                    [min(r["by_temperature"][key]["p_barrel_w"] for r in payload["layouts"]),
                     max(r["by_temperature"][key]["p_barrel_w"] for r in payload["layouts"])],
                )
            # S/K are temperature-invariant in the summary
            self.assertEqual(by_t["20"]["coupled"]["sharing_factor_S_range"], by_t["100"]["coupled"]["sharing_factor_S_range"])
            self.assertEqual(by_t["20"]["coupled"]["geometry_factor_total_range"], by_t["60"]["coupled"]["geometry_factor_total_range"])

            out_json = root / "out.json"
            out_md = root / "out.md"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = tempv017.main(
                    [
                        "--source", str(src),
                        "--expected-source-sha256", sha,
                        "--v015-summary", str(missing_v015),
                        "--out", str(out_json),
                        "--md", str(out_md),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertTrue(out_json.is_file() and out_md.is_file())
            self.assertLess(out_json.stat().st_size, MAX_JSON_BYTES)
            self.assertEqual(json.loads(out_json.read_text(encoding="utf-8")), payload)
            self.assertEqual(out_md.read_text(encoding="utf-8"), tempv017.render_markdown(payload))
            self.assertEqual(_sha256_file(src), sha)
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("V0.1.5 对照（只读）：** 不可用", md_text)
            self.assertIn("不是**实际绕组温升", md_text)

            # failure paths: hash mismatch, bad JSON, missing source -> rc=1 and no output written
            out_bad = root / "should_not_exist.json"
            md_bad = root / "should_not_exist.md"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_mismatch = tempv017.main(
                    ["--source", str(src), "--expected-source-sha256", "f" * 64, "--v015-summary", str(missing_v015),
                     "--out", str(out_bad), "--md", str(md_bad)]
                )
            self.assertEqual(rc_mismatch, 1)
            self.assertFalse(out_bad.exists() or md_bad.exists())

            bad_json = root / "synthetic_bad.json"
            bad_json.write_text("{oops", encoding="utf-8")
            bad_sha = _sha256_file(bad_json)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_bad = tempv017.main(
                    ["--source", str(bad_json), "--expected-source-sha256", bad_sha, "--v015-summary", str(missing_v015),
                     "--out", str(out_bad), "--md", str(md_bad)]
                )
            self.assertEqual(rc_bad, 1)
            self.assertFalse(out_bad.exists() or md_bad.exists())

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_missing = tempv017.main(
                    ["--source", str(root / "missing.json"), "--v015-summary", str(missing_v015),
                     "--out", str(out_bad), "--md", str(md_bad)]
                )
            self.assertEqual(rc_missing, 1)
            self.assertFalse(out_bad.exists() or md_bad.exists())


# ---------------------------------------------------------------------------
# Read-only artifact tests against the delivered V0.1.7 files
# ---------------------------------------------------------------------------


class TestArtifactReadOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for path in (ART_JSON, ART_MD, SOURCE_JSON, V015_JSON):
            if not path.exists():
                raise unittest.SkipTest(f"artifact or source missing: {path}")
        cls.raw_text = ART_JSON.read_text(encoding="utf-8")
        cls.data = json.loads(cls.raw_text)
        cls.md = ART_MD.read_text(encoding="utf-8")
        cls.source_sha = _sha256_file(SOURCE_JSON)
        cls.v015_sha = _sha256_file(V015_JSON)
        cls.source_bytes = SOURCE_JSON.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")

    def test_artifact_metadata_assumptions_warnings_and_source_hash(self):
        d = self.data
        self.assertEqual(d["schema"], "n20_coupled_temperature_v017")
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["assessment_id"], "n20_coupled_temperature_v017")
        self.assertEqual(d["status"], "VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE")
        self.assertEqual(d["evidence_tier"], "L0_LINEAR_ISOTHERMAL_SCALING_OF_L2_DC_20C_COUPLED_PROBE")
        self.assertEqual(d["temperature_model_status"], "ISOTHERMAL_LINEAR_RHO_SCALING_INFERENCE_ONLY")
        self.assertTrue(d["temperature_is_input_not_prediction"])
        self.assertEqual(d["new_solver_runs"], 0)
        self.assertFalse(d["femm_or_aedt_run"])
        self.assertTrue(d["deterministic"])
        self.assertLess(ART_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertGreater(ART_MD.stat().st_size, 2000)
        self.assertLess(ART_MD.stat().st_size, 64 * 1024)

        src = d["source"]
        self.assertEqual(src["path"], "artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json")
        self.assertEqual(src["sha256"], self.source_sha)
        self.assertEqual(src["sha256"], tempv017.EXPECTED_SOURCE_SHA256)
        self.assertTrue(src["sha256_matches_expected"])
        self.assertEqual(src["expected_sha256"], tempv017.EXPECTED_SOURCE_SHA256)
        self.assertTrue(src["read_only"])
        self.assertFalse(src["modified"])
        self.assertEqual(src["layout_count"], 12)
        self.assertEqual(src["bytes"], len(self.source_bytes))
        self.assertEqual(src["source_status"], "VERIFIED")

        tmp = d["temperature_model"]
        self.assertEqual(tmp["rho20_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(tmp["alpha20_per_k"], COPPER_ALPHA_20_PER_K)
        self.assertEqual(tmp["reference_temp_c"], 20.0)
        self.assertIn("copper_resistivity", tmp["implementation"])
        self.assertIn("not_a_predicted", tmp["temperature_role"])
        self.assertTrue(tmp["all_factors_match_linear_formula"])
        self.assertEqual([p["temp_c"] for p in tmp["points"]], [20.0, 60.0, 100.0])
        self.assertAlmostEqual(tmp["points"][0]["rho_factor_vs_20c"], 1.0, places=12)
        self.assertAlmostEqual(tmp["points"][1]["rho_factor_vs_20c"], 1.1572, places=12)
        self.assertAlmostEqual(tmp["points"][2]["rho_factor_vs_20c"], 1.3144, places=12)
        self.assertEqual(tmp["points"][0]["rho_factor_vs_20c"], 1.0)
        self.assertEqual(tmp["points"][1]["rho_factor_vs_20c"], 1.1572)
        self.assertEqual(tmp["points"][2]["rho_factor_vs_20c"], 1.3144)
        for point in tmp["points"]:
            self.assertEqual(point["rho_ohm_m"], copper_resistivity(point["temp_c"]))
            self.assertTrue(point["rho_factor_matches_linear_formula"])

        assumptions = "\n".join(d["assumptions"]).lower()
        self.assertGreaterEqual(len(d["assumptions"]), 7)
        for phrase in (
            "uniform isothermal",
            "not a result",
            "not a prediction",
            "fixed total rms current",
            "66.64 a rms",
            "n_min",
            "old fixed-0 v",
        ):
            self.assertIn(phrase, assumptions)
        warnings = "\n".join(d["warnings"]).lower()
        self.assertGreaterEqual(len(d["warnings"]), 8)
        for phrase in ("not modeled", "no ac", "input parameter", "teaching assumption", "not_released", "fixed-current"):
            self.assertIn(phrase, warnings)
        limitations = "\n".join(d["limitations"]).lower()
        self.assertGreaterEqual(len(d["limitations"]), 7)
        for phrase in ("dc conduction only (0 hz)", "2-d planar", "self-heating", "not a design rule", "not_released"):
            self.assertIn(phrase, limitations)
        self.assertNotIn("v0.1.5 cross-check summary unavailable", warnings)
        self.assertNotIn("mismatches", warnings)

    def test_artifact_recompute_consistency_and_inputs_unchanged(self):
        source_sha_before = _sha256_file(SOURCE_JSON)
        v015_sha_before = _sha256_file(V015_JSON)
        source_stat_before = (SOURCE_JSON.stat().st_size, SOURCE_JSON.stat().st_mtime_ns)
        v015_stat_before = (V015_JSON.stat().st_size, V015_JSON.stat().st_mtime_ns)
        recomputed = tempv017.build_payload(SOURCE_JSON, tempv017.EXPECTED_SOURCE_SHA256, V015_JSON)
        self.assertEqual(recomputed, self.data)
        self.assertEqual(tempv017.render_markdown(recomputed), self.md)
        # deterministic serialization matches the delivered file bytes
        expected_text = json.dumps(recomputed, ensure_ascii=False, indent=2) + "\n"
        self.assertEqual(self.raw_text, expected_text)
        # read-only inputs unchanged word-for-word
        self.assertEqual(_sha256_file(SOURCE_JSON), source_sha_before)
        self.assertEqual(_sha256_file(V015_JSON), v015_sha_before)
        self.assertEqual((SOURCE_JSON.stat().st_size, SOURCE_JSON.stat().st_mtime_ns), source_stat_before)
        self.assertEqual((V015_JSON.stat().st_size, V015_JSON.stat().st_mtime_ns), v015_stat_before)
        self.assertEqual(source_sha_before, tempv017.EXPECTED_SOURCE_SHA256)

    def test_temperature_ranges_pass_counts_and_n_min(self):
        by_t = self.data["summary"]["by_temperature"]
        self.assertEqual(self.data["summary"]["temperatures_c"], [20.0, 60.0, 100.0])
        self.assertEqual(self.data["summary"]["n_layouts"], 12)
        self.assertEqual(set(by_t), {"20", "60", "100"})
        expected_barrel = {
            "20": [0.29142865703543636, 0.3607985194379917],
            "60": [0.337241241921407, 0.417516046693644],
            "100": [0.38305382680737754, 0.47423357394929627],
        }
        expected_sheet = {
            "20": [1.1415550135367547, 1.2994413896969275],
            "60": [1.3210074616647325, 1.5037135761572844],
            "100": [1.5004599097927105, 1.7079857626176416],
        }
        expected_total = {
            "20": [1.432983670572191, 1.660239909134919],
            "60": [1.6582487035861395, 1.9212296228509282],
            "100": [1.8835137366000878, 2.1822193365669373],
        }
        expected_old_barrel = {
            "20": [0.7930997332956662, 1.0862135653669855],
            "60": [0.9177750113697449, 1.2569663378426756],
            "100": [1.0424502894438237, 1.4277191103183657],
        }
        expected_old_total = {
            "20": [1.8278481066250498, 2.2150539431957923],
            "60": [2.1151858289865078, 2.563260423066171],
            "100": [2.4025235513479655, 2.9114669029365494],
        }
        expected_nmin = {"20": [24, 29], "60": [27, 34], "100": [31, 38]}
        expected_nmin_delta = {"20": [0, 0], "60": [3, 5], "100": [7, 9]}
        expected_factors = {"20": 1.0, "60": 1.1572, "100": 1.3144}
        for key in ("20", "60", "100"):
            block = by_t[key]
            c = block["coupled"]
            old = block["fixed0v_upper_bound"]
            self.assertAlmostEqual(block["rho_factor_vs_20c"], expected_factors[key], places=12)
            self.assertEqual(block["rho_ohm_m"], copper_resistivity(float(key)))
            for actual, expected in zip(c["p_barrel_w_range"], expected_barrel[key]):
                self.assertAlmostEqual(actual, expected, places=12)
            for actual, expected in zip(c["p_sheet_w_range"], expected_sheet[key]):
                self.assertAlmostEqual(actual, expected, places=12)
            for actual, expected in zip(c["p_total_w_range"], expected_total[key]):
                self.assertAlmostEqual(actual, expected, places=12)
            for actual, expected in zip(old["p_barrel_w_range"], expected_old_barrel[key]):
                self.assertAlmostEqual(actual, expected, places=12)
            for actual, expected in zip(old["p_total_w_range"], expected_old_total[key]):
                self.assertAlmostEqual(actual, expected, places=12)
            self.assertEqual(c["barrel_budget_0p25w_pass_count"], 0)
            self.assertEqual(c["barrel_budget_0p25w_pass_count_label"], "0/12")
            self.assertFalse(any(c["barrel_budget_0p25w_pass_by_coupon"].values()))
            self.assertEqual(len(c["barrel_budget_0p25w_pass_by_coupon"]), 12)
            self.assertLess(c["barrel_budget_0p25w_best_margin_w"], 0.0)  # not even the best layout passes
            self.assertLess(c["barrel_budget_0p25w_worst_margin_w"], c["barrel_budget_0p25w_best_margin_w"])
            self.assertAlmostEqual(c["barrel_budget_0p25w_best_margin_w"], P_BUDGET - expected_barrel[key][0], places=12)
            self.assertAlmostEqual(c["barrel_budget_0p25w_worst_margin_w"], P_BUDGET - expected_barrel[key][1], places=12)
            self.assertEqual(c["n_min_fixed_S_range"], expected_nmin[key])
            self.assertEqual(c["n_min_fixed_S_delta_vs_20c_range"], expected_nmin_delta[key])
            self.assertEqual(len(c["n_min_fixed_S_by_coupon"]), 12)
            self.assertEqual(old["barrel_budget_0p25w_pass_count"], 0)
            self.assertEqual(old["barrel_budget_0p25w_pass_count_label"], "0/12")
            self.assertEqual(old["n_min_fixed_S_range"], [64, 87] if key == "20" else ([74, 101] if key == "60" else [84, 115]))
            # old fixed-0 V is still a conservative upper bound in every layout and at every T
            self.assertGreater(old["barrel_ratio_over_coupled_range"][0], 1.0)
            self.assertGreater(old["total_ratio_over_coupled_range"][0], 1.0)
            self.assertAlmostEqual(old["barrel_ratio_over_coupled_range"][0], 2.6230955524727304, places=9)
            self.assertAlmostEqual(old["barrel_ratio_over_coupled_range"][1], 3.074012657072766, places=9)
            self.assertAlmostEqual(old["total_ratio_over_coupled_range"][0], 1.269000216027164, places=9)
            self.assertAlmostEqual(old["total_ratio_over_coupled_range"][1], 1.3341770252649592, places=9)
        # invariants are exactly temperature-independent
        s_range = [1.2145300707760835, 1.503629244311481]
        k_total_range = [1.1468029474068437, 1.3286739132471344]
        k_sheet_range = [1.1307061484182144, 1.2870920379801023]
        for key in ("20", "60", "100"):
            self.assertEqual(by_t[key]["coupled"]["sharing_factor_S_range"], s_range)
            self.assertEqual(by_t[key]["coupled"]["geometry_factor_total_range"], k_total_range)
            self.assertEqual(by_t[key]["coupled"]["geometry_factor_sheet_range"], k_sheet_range)
            self.assertEqual(by_t[key]["coupled"]["p_barrel_w_min_coupon_id"], "layout20-r5c4-rect-p1.0")
            self.assertEqual(by_t[key]["coupled"]["p_barrel_w_max_coupon_id"], "layout20-r4c5-staggered-p1.4")
        inv = self.data["summary"]["temperature_invariance_checks"]
        self.assertTrue(inv["all_20c_identities_within_tolerance"])
        self.assertTrue(inv["all_scaled_values_match_factor"])
        self.assertLessEqual(max(inv["max_rel_residuals_20c"].values()), 1e-9)
        self.assertLessEqual(inv["max_rel_error_linear_scaling_identity"], 1e-12)
        self.assertEqual(inv["identity_tolerance_rel"], 1e-9)

    def test_artifact_layouts_complete_and_consistent(self):
        layouts = self.data["layouts"]
        self.assertEqual(len(layouts), 12)
        ids = [row["coupon_id"] for row in layouts]
        self.assertEqual(set(ids), set(tempv017.EXPECTED_COUPON_IDS))
        self.assertEqual(len(set(ids)), 12)
        self.assertEqual(sorted(row["fixed0v_rank"] for row in layouts), list(range(1, 13)))
        for row in layouts:
            inv = row["invariants"]
            self.assertLessEqual(inv["max_identity_rel_diff_20c"], 1e-9)
            self.assertAlmostEqual(
                inv["sharing_factor_S"], inv["sharing_factor_recomputed_from_20c_via_currents"], places=10
            )
            self.assertAlmostEqual(inv["fixed0v_upper_bound"]["sharing_factor_S"],
                                   inv["fixed0v_upper_bound"]["sharing_factor_recomputed_from_20c_via_currents"], places=10)
            self.assertFalse(row["temperature_invariance"]["sharing_factor_S_changes_with_temp"])
            self.assertFalse(row["temperature_invariance"]["geometry_factor_total_changes_with_temp"])
            base = row["by_temperature"]["20"]
            base_old = base["fixed0v_upper_bound"]
            base_ratios = (base_old["barrel_ratio_over_coupled"], base_old["total_ratio_over_coupled"])
            base_nmin = base["n_min_fixed_S_assumption"]
            self.assertAlmostEqual(base["p_total_w"], base["p_sheet_w"] + base["p_barrel_w"], places=12)
            self.assertAlmostEqual(base_old["p_total_w"], base_old["p_sheet_w"] + base_old["p_barrel_w"], places=12)
            for key, f in (("20", 1.0), ("60", 1.1572), ("100", 1.3144)):
                e = row["by_temperature"][key]
                self.assertAlmostEqual(e["rho_factor_vs_20c"], f, places=12)
                self.assertAlmostEqual(e["p_sheet_w"], base["p_sheet_w"] * f, places=10)
                self.assertAlmostEqual(e["p_barrel_w"], base["p_barrel_w"] * f, places=10)
                self.assertAlmostEqual(e["p_total_w"], base["p_total_w"] * f, places=10)
                self.assertAlmostEqual(e["r_sheet_eff_mohm"], base["r_sheet_eff_mohm"] * f, places=10)
                self.assertAlmostEqual(e["r_barrel_eff_mohm"], base["r_barrel_eff_mohm"] * f, places=10)
                self.assertAlmostEqual(e["r_total_eff_mohm"], base["r_total_eff_mohm"] * f, places=10)
                self.assertAlmostEqual(e["p_total_w"], e["p_sheet_w"] + e["p_barrel_w"], places=10)
                self.assertEqual(e["barrel_budget_0p25w_pass"], e["p_barrel_w"] <= P_BUDGET)
                self.assertFalse(e["barrel_budget_0p25w_pass"])
                self.assertEqual(e["n_min_fixed_S_assumption"], tempv017.n_min_fixed_S(e["p_barrel_w"]))
                if key == "20":
                    self.assertEqual(e["n_min_fixed_S_assumption"] - base_nmin, 0)
                else:
                    self.assertGreater(e["n_min_fixed_S_assumption"] - base_nmin, 0)
                old = e["fixed0v_upper_bound"]
                self.assertAlmostEqual(old["p_sheet_w"], base_old["p_sheet_w"] * f, places=10)
                self.assertAlmostEqual(old["p_barrel_w"], base_old["p_barrel_w"] * f, places=10)
                self.assertAlmostEqual(old["p_total_w"], base_old["p_total_w"] * f, places=10)
                self.assertAlmostEqual(old["barrel_ratio_over_coupled"], base_ratios[0], places=9)
                self.assertAlmostEqual(old["total_ratio_over_coupled"], base_ratios[1], places=9)
                self.assertFalse(old["barrel_budget_0p25w_pass"])
                self.assertEqual(old["n_min_fixed_S_assumption"], tempv017.n_min_fixed_S(old["p_barrel_w"]))
            self.assertLess(row["base_20c_at_target_current"]["barrel_loss_share_of_total_at_20c"], 0.25)
            self.assertGreater(row["base_20c_at_target_current"]["barrel_loss_share_of_total_at_20c"], 0.15)

    def test_artifact_v015_crosscheck(self):
        v015 = self.data["summary"]["v015_crosscheck"]
        self.assertTrue(v015["available"])
        self.assertTrue(v015["read_only"])
        self.assertTrue(v015["all_consistent"])
        self.assertEqual(v015["mismatches"], [])
        self.assertEqual(v015["comparisons_count"], 180)
        self.assertEqual(v015["comparisons_passed"], 180)
        self.assertEqual(v015["sha256"], self.v015_sha)
        self.assertLessEqual(v015["max_abs_rel_diff"], 1e-9)
        self.assertEqual(v015["source_mode"], "all_12_layouts_coupled_full_summary")
        stored = json.loads(V015_JSON.read_text(encoding="utf-8"))
        by_t = self.data["summary"]["by_temperature"]
        self.assertEqual(stored["rho_ratio_60c_over_20c"], 1.1572)
        self.assertEqual(by_t["20"]["coupled"]["p_barrel_w_range"], stored["summary"]["coupled_barrel_loss_20c_w_range"])
        self.assertEqual(by_t["60"]["coupled"]["p_barrel_w_range"], stored["summary"]["coupled_barrel_loss_60c_w_range"])
        self.assertEqual(by_t["20"]["coupled"]["barrel_budget_0p25w_pass_count"],
                         stored["summary"]["coupled_barrel_budget_pass_count_20c"])
        self.assertEqual(by_t["60"]["coupled"]["barrel_budget_0p25w_pass_count"],
                         stored["summary"]["coupled_barrel_budget_pass_count_60c"])
        self.assertEqual(by_t["20"]["coupled"]["n_min_fixed_S_range"], stored["summary"]["n_min_fixed_S_assumption_range_20c"])
        self.assertEqual(by_t["60"]["coupled"]["n_min_fixed_S_range"], stored["summary"]["n_min_fixed_S_assumption_range_60c"])
        # v015 has no 100 degC / total-loss numbers; V0.1.7 adds them
        self.assertNotIn("coupled_barrel_loss_100c_w_range", stored["summary"])
        self.assertIn("100", by_t)

    def test_markdown_content_and_readonly_sections(self):
        md = self.md
        for phrase in (
            "# N=20 耦合孔壁电阻模型等温温度敏感性与损耗预算（V0.1.7，只读后处理）",
            "VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE",
            tempv017.EXPECTED_SOURCE_SHA256,
            "rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))",
            "0.2914–0.3608",
            "0.3372–0.4175",
            "0.3831–0.4742",
            "1.1416–1.2994",
            "1.5005–1.7080",
            "1.4330–1.6602",
            "1.8835–2.1822",
            "0/12",
            "24–29",
            "27–34",
            "31–38",
            "0.7931–1.0862",
            "1.0425–1.4277",
            "不是**实际绕组温升",
            "自热、温度梯度、热反馈均未建模",
            "固定总电流分支",
            "固定端电压分支",
            "旧固定 0 V",
            "## 7. 显式假设",
            "## 8. 警告",
            "## 9. 限制",
            "## 10. 只读来源与复现",
            "NOT_RELEASED",
            "python scripts/assess_n20_coupled_temperature_v017.py",
        ):
            self.assertIn(phrase, md, msg=phrase)
        for cid in tempv017.EXPECTED_COUPON_IDS:
            self.assertIn(f"`{cid}`", md)
        self.assertNotIn("traceback", md.lower())

    def test_artifact_exact_top_level_keys(self):
        self.assertEqual(
            set(self.data),
            {
                "schema",
                "schema_version",
                "assessment_id",
                "status",
                "status_meaning",
                "scope",
                "evidence_tier",
                "temperature_model_status",
                "temperature_is_input_not_prediction",
                "new_solver_runs",
                "femm_or_aedt_run",
                "deterministic",
                "source",
                "source_consistency",
                "benchmark",
                "temperature_model",
                "theoretical_scaling",
                "layouts",
                "summary",
                "assumptions",
                "warnings",
                "limitations",
            },
        )
        self.assertEqual(
            set(self.data["summary"]),
            {"n_layouts", "temperatures_c", "by_temperature", "temperature_invariance_checks", "v015_crosscheck"},
        )


if __name__ == "__main__":
    unittest.main()
