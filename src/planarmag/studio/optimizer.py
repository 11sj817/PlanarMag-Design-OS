"""PM-DOS Studio V1 — multi-objective automatic design / optimization engine (T18).

Research-only, offline optimizer for planar transformer design exploration.

Design goals
------------
* Deterministic, seeded multi-objective optimisation (constrained NSGA-II,
  enumeration, 1-D/2-D sweeps, GP+EI Bayesian optimisation, surrogate-assisted
  NSGA-II) on top of the Studio L0/L1 analysis modules.
* Honest physics: every loss/constraint number is either produced by the
  Studio modules (``design_theory``, ``winding_designer``, ``via_designer``,
  ``termination_designer``, ``loss_analyzer``, ``thermal_coupled``) or by the
  documented inline fast L0 evaluator (``L0_FAST_EVALUATOR``).  Missing
  physics (leakage inductance, thermal Rth, cost coefficients, core loss
  outside the material data domain) is reported as ``N/A``/``UNVERIFIED`` and
  never fabricated or used as a fake hard constraint.
* No solver, RPC, network or subprocess call is made anywhere in this module.
* Every candidate is a research candidate only: hardware ``NOT_RELEASED``,
  ``high_fidelity_review_required=True`` (FEMM/Maxwell/PLECS/thermal review).

Stable API
----------
``optimize_design(project, options=None) -> dict`` (alias ``run_optimization``).
"""

from __future__ import annotations

import copy
import csv
import importlib
import json
import math
import time
import warnings as _warnings_mod
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

OPTIMIZER_VERSION = "1.0.0"
EVALUATOR_STUDIO_VERSION = "STUDIO_MODULES_V1"
EVALUATOR_FAST_VERSION = "L0_FAST_EVALUATOR_V1"
HARDWARE = "NOT_RELEASED"
MU0 = 4.0e-7 * math.pi
ALPHA_CU_20 = 0.00393
RHO_CU_20 = 1.724137931034483e-8

ALGORITHMS = ("enumerate", "sweep", "ga", "nsga2", "bayes", "surrogate")

REVIEW_REQUIREMENTS = [
    "FEMM 2-D AC 涡流/邻近损耗与气隙边缘场复核（含有限宽、端部、层序）",
    "Maxwell 3-D 完整绕组+过孔+端接 AC 损耗、电流拥挤与端子功率平衡复核",
    "PLECS/电路仿真 实际 LLC 拓扑波形、谐振电流、谐波与开关损耗复核",
    "热复核：显式热阻/热网络或 CFD/温升实验（Rth、热点、环境与绝缘等级）",
    "磁芯损耗复核：厂商损耗数据/实测（尤其 Steinmetz 数据域外推结果）",
    "PCB DFM/绝缘/耐压/爬电/局放与板厂工艺确认（含原边换层端接通孔载流）",
]

STUDIO_MODULE_NAMES = (
    "design_theory",
    "winding_designer",
    "via_designer",
    "termination_designer",
    "loss_analyzer",
    "thermal_coupled",
)

SUPPORTED_VARIABLES = (
    "core_scale",
    "ae_m2",
    "gap_m",
    "primary_turns",
    "secondary_turns",
    "foil_thickness_m",
    "foil_width_m",
    "layer_sequence",
    "layers",
    "via_count",
    "primary_via_count", "via_pitch_m", "feed_width_m", "bank_orientation", "feed_position",
    "via_type",
    "via_finished_diameter_m",
    "secondary_termination",
)
VARIABLE_ALIASES = {
    "ae": "ae_m2",
    "core_ae_m2": "ae_m2",
    "via_diameter_m": "via_finished_diameter_m",
    "via_finish_diameter_m": "via_finished_diameter_m",
    "termination_scheme": "secondary_termination",
    "secondary_termination_scheme": "secondary_termination",
    "layer_order": "layer_sequence",
}

_VAR_META: dict[str, dict[str, Any]] = {
    "core_scale": {
        "unit": "1",
        "description": "参数化磁芯几何相似缩放 s：Ae, Aw ∝ s^2；Le, MLT ∝ s；Ve ∝ s^3",
    },
    "ae_m2": {"unit": "m^2", "description": "磁芯有效截面积（映射为等效 core_scale = sqrt(Ae/Ae0) 做几何相似缩放）"},
    "gap_m": {"unit": "m", "description": "磁芯气隙长度（影响 Lm；L0 Dowell 不含气隙边缘损耗模型）"},
    "primary_turns": {"unit": "turns", "description": "原边总匝数（按名义匝比修复/校验）"},
    "secondary_turns": {"unit": "turns", "description": "副边总匝数（按名义匝比修复/校验）"},
    "foil_thickness_m": {"unit": "m", "description": "铜箔厚度"},
    "foil_width_m": {"unit": "m", "description": "铜箔宽度（受方窗假设下窗口宽度约束并自动修复）"},
    "layer_sequence": {"unit": "1", "description": "层序字符串（如 SPPS；层数=字符串长度）"},
    "layers": {"unit": "1", "description": "层叠选项（层序字符串或由 options.layer_sequences 映射的层数）"},
    "via_count": {"unit": "1", "description": "副边两端合计孔数"},
    "primary_via_count": {"unit": "1", "description": "原边每处换层并联孔数"},
    "via_pitch_m": {"unit": "m", "description": "孔距"},
    "feed_width_m": {"unit": "m", "description": "端接引入宽度上限"},
    "bank_orientation": {"unit": "1", "description": "副边孔组单排或双排"},
    "feed_position": {"unit": "1", "description": "居中或端部引入"},
    "via_type": {"unit": "1", "description": "过孔类型（plated_through_hole/through/blind/buried）"},
    "via_finished_diameter_m": {"unit": "m", "description": "过孔成品孔径"},
    "secondary_termination": {"unit": "1", "description": "副边端接方案（termination_designer scheme id，如 C1/C2/C3/C3B）"},
}

_OBJECTIVE_CATALOG: list[dict[str, Any]] = [
    {"name": "via_peak_j_proxy_a_mm2", "label": "孔壁峰值电流密度（导轨估计）", "unit": "A/mm^2",
     "direction": "minimize", "source": "design_state.routed_losses L0"},
    {"name": "via_peak_to_mean", "label": "孔电流峰均比（直流导轨敏感度）", "unit": "1",
     "direction": "minimize", "source": "design_state.via_screen L0"},
    {
        "name": "total_loss_w",
        "label": "总损耗（绕组铜损+过孔+端接+磁芯）",
        "unit": "W",
        "direction": "minimize",
        "source": "loss_analyzer 铜损 + via_designer/termination_designer + loss_analyzer 磁芯损耗",
    },
    {
        "name": "conduction_loss_w",
        "label": "铜导体损耗（可计算项：绕组铜损+过孔+端接；不含磁芯）",
        "unit": "W",
        "direction": "minimize",
        "source": "loss_analyzer p_cu_w + via_designer loss + termination_designer p_dc",
    },
    {
        "name": "winding_copper_loss_w",
        "label": "绕组铜损（Dowell/模块解析）",
        "unit": "W",
        "direction": "minimize",
        "source": "loss_analyzer.summary.p_cu_w",
    },
    {
        "name": "core_loss_w",
        "label": "磁芯损耗（Steinmetz；数据域外推时 UNVERIFIED）",
        "unit": "W",
        "direction": "minimize",
        "source": "loss_analyzer.core.p_core_w",
    },
    {
        "name": "volume_m3",
        "label": "磁芯有效体积（参数化几何相似缩放估计）",
        "unit": "m^3",
        "direction": "minimize",
        "source": "project.core.ve_m3 * core_scale^3（显式假设；不含铜/PCB/过孔体积）",
    },
    {
        "name": "via_effective_area_mm2",
        "label": "过孔组有效占位面积（via_designer 模型）",
        "unit": "mm^2",
        "direction": "minimize",
        "source": "via_designer candidate.effective_area_mm2",
    },
    {
        "name": "cost",
        "label": "成本（仅项目/选项显式成本系数模型）",
        "unit": "currency",
        "direction": "minimize",
        "source": "project.cost_model / options.cost_model",
    },
    {
        "name": "temperature_rise_k",
        "label": "绕组温升（仅显式 Rth 一维集总热网络）",
        "unit": "K",
        "direction": "minimize",
        "source": "thermal_coupled.analyze_thermal nodes.winding.temperature_rise_k",
    },
]
_OBJECTIVE_NAMES = [item["name"] for item in _OBJECTIVE_CATALOG]


# ===========================================================================
# Small numeric / JSON helpers
# ===========================================================================


def _is_real(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _num(value: Any) -> float | None:
    if _is_real(value):
        return float(value)
    return None


def _clean_float(value: Any) -> float | None:
    v = _num(value)
    if v is None:
        return None
    if not math.isfinite(v):
        return None
    return float(v)


def _jsonable(obj: Any) -> Any:
    """Recursively convert numpy scalars/arrays and non-finite floats."""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (np.floating,)):  # numpy float
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, (np.ndarray,)):
        return [_jsonable(v) for v in obj.tolist()]
    return obj


def _round_sig(value: Any, sig: int = 12) -> Any:
    v = _num(value)
    if v is None:
        return value
    if v == 0.0:
        return 0.0
    return float(f"{v:.{sig}g}")


def _first_num(container: Mapping[str, Any] | None, keys: Sequence[str]) -> float | None:
    if not isinstance(container, Mapping):
        return None
    for key in keys:
        if key in container:
            v = _num(container.get(key))
            if v is not None:
                return v
    return None


def _deep_get(mapping: Mapping[str, Any] | None, path: Sequence[str]) -> Any:
    cur: Any = mapping
    for key in path:
        if not isinstance(cur, Mapping) or key not in cur:
            return None
        cur = cur[key]
    return cur


# ===========================================================================
# Pareto / constraint-dominance primitives
# ===========================================================================


def _normalize_maximize(maximize: Sequence[bool] | None, n_obj: int) -> list[bool]:
    if maximize is None:
        return [False] * n_obj
    out = [bool(x) for x in maximize]
    if len(out) != n_obj:
        raise ValueError(f"maximize length {len(out)} != number of objectives {n_obj}")
    return out


def _min_vec(objectives: Sequence[float], maximize: Sequence[bool] | None = None) -> list[float]:
    mx = _normalize_maximize(maximize, len(objectives))
    return [(-float(v) if mx[i] else float(v)) for i, v in enumerate(objectives)]


def dominates(
    a: Sequence[float],
    b: Sequence[float],
    maximize: Sequence[bool] | None = None,
    tol: float = 0.0,
) -> bool:
    """True if objective vector ``a`` Pareto-dominates ``b`` (all minimized by default)."""
    if len(a) != len(b):
        raise ValueError("objective vectors must have the same length")
    am = _min_vec(a, maximize)
    bm = _min_vec(b, maximize)
    le_all = True
    lt_any = False
    for x, y in zip(am, bm):
        if x > y + tol:
            le_all = False
            break
        if x < y - tol:
            lt_any = True
    return le_all and lt_any


def pareto_front_indices(
    objectives: Sequence[Sequence[float]],
    maximize: Sequence[bool] | None = None,
    tol: float = 1e-12,
) -> list[int]:
    """Indices of non-dominated objective vectors (first front, includes duplicates)."""
    n = len(objectives)
    if n == 0:
        return []
    mx = _normalize_maximize(maximize, len(objectives[0]))
    mins = [_min_vec(o, mx) for o in objectives]
    front: list[int] = []
    for i in range(n):
        dominated = False
        for j in range(n):
            if i == j:
                continue
            if dominates(mins[j], mins[i], None, tol):
                dominated = True
                break
        if not dominated:
            front.append(i)
    return front


def fast_non_dominated_sort(
    objectives: Sequence[Sequence[float]],
    maximize: Sequence[bool] | None = None,
    tol: float = 1e-12,
) -> list[list[int]]:
    """Deb's fast non-dominated sorting. Returns fronts as lists of indices."""
    n = len(objectives)
    if n == 0:
        return []
    n_obj = len(objectives[0])
    mx = _normalize_maximize(maximize, n_obj)
    mins = [_min_vec(o, mx) for o in objectives]
    S: list[list[int]] = [[] for _ in range(n)]
    n_dom = [0] * n
    fronts: list[list[int]] = [[]]
    for p in range(n):
        for q in range(p + 1, n):
            if dominates(mins[p], mins[q], None, tol):
                S[p].append(q)
                n_dom[q] += 1
            elif dominates(mins[q], mins[p], None, tol):
                S[q].append(p)
                n_dom[p] += 1
    for p in range(n):
        if n_dom[p] == 0:
            fronts[0].append(p)
    i = 0
    while i < len(fronts) and fronts[i]:
        nxt: list[int] = []
        for p in fronts[i]:
            for q in S[p]:
                n_dom[q] -= 1
                if n_dom[q] == 0:
                    nxt.append(q)
        i += 1
        if nxt:
            fronts.append(sorted(nxt))
    return [f for f in fronts if f]


def crowding_distance(
    front_objectives: Sequence[Sequence[float]],
    maximize: Sequence[bool] | None = None,
) -> list[float]:
    """Crowding distance for one non-dominated front (boundary = inf, interior normalised)."""
    n = len(front_objectives)
    if n == 0:
        return []
    n_obj = len(front_objectives[0])
    mx = _normalize_maximize(maximize, n_obj)
    data = [_min_vec(o, mx) for o in front_objectives]
    dist = [0.0] * n
    if n <= 2:
        return [math.inf] * n
    for m in range(n_obj):
        order = sorted(range(n), key=lambda i: (data[i][m], i))
        dist[order[0]] = math.inf
        dist[order[-1]] = math.inf
        lo = data[order[0]][m]
        hi = data[order[-1]][m]
        if hi - lo <= 0.0:
            continue
        span = hi - lo
        for pos in range(1, n - 1):
            if math.isinf(dist[order[pos]]):
                continue
            prev_v = data[order[pos - 1]][m]
            next_v = data[order[pos + 1]][m]
            dist[order[pos]] += (next_v - prev_v) / span
    for i in range(n):
        if not math.isfinite(dist[i]):
            dist[i] = math.inf
    return dist


def constraint_dominates(
    obj_a: Sequence[float],
    viol_a: float,
    obj_b: Sequence[float],
    viol_b: float,
    maximize: Sequence[bool] | None = None,
    tol: float = 1e-12,
) -> bool:
    """Deb feasibility-rule constrained dominance.

    * feasible beats infeasible;
    * both infeasible -> lower total constraint violation wins;
    * both feasible (or equal violation tie) -> Pareto dominance on objectives.
    """
    va = float(viol_a)
    vb = float(viol_b)
    a_feas = va <= tol
    b_feas = vb <= tol
    if a_feas and not b_feas:
        return True
    if b_feas and not a_feas:
        return False
    if not a_feas and not b_feas:
        if va < vb - tol:
            return True
        if va > vb + tol:
            return False
    return dominates(obj_a, obj_b, maximize, tol)


def constrained_fronts(
    objectives: Sequence[Sequence[float]],
    violations: Sequence[float],
    maximize: Sequence[bool] | None = None,
    tol: float = 1e-12,
) -> list[list[int]]:
    """Fast non-dominated sort with constraint dominance."""
    n = len(objectives)
    if n == 0:
        return []
    mx = _normalize_maximize(maximize, len(objectives[0]))
    mins = [_min_vec(o, mx) for o in objectives]
    viols = [float(v) for v in violations]
    S: list[list[int]] = [[] for _ in range(n)]
    n_dom = [0] * n
    fronts: list[list[int]] = [[]]
    for p in range(n):
        for q in range(p + 1, n):
            pq = constraint_dominates(mins[p], viols[p], mins[q], viols[q], None, tol)
            qp = constraint_dominates(mins[q], viols[q], mins[p], viols[p], None, tol)
            if pq:
                S[p].append(q)
                n_dom[q] += 1
            elif qp:
                S[q].append(p)
                n_dom[p] += 1
    for p in range(n):
        if n_dom[p] == 0:
            fronts[0].append(p)
    i = 0
    while i < len(fronts) and fronts[i]:
        nxt: list[int] = []
        for p in fronts[i]:
            for q in S[p]:
                n_dom[q] -= 1
                if n_dom[q] == 0:
                    nxt.append(q)
        i += 1
        if nxt:
            fronts.append(sorted(nxt))
    return [f for f in fronts if f]


def hypervolume_2d(
    points: Sequence[Sequence[float]],
    reference: Sequence[float],
    maximize: Sequence[bool] | None = None,
) -> float:
    """Exact 2-D hypervolume indicator (better = larger; points worse than reference ignored)."""
    if len(reference) != 2:
        raise ValueError("hypervolume_2d requires a 2-D reference point")
    mx = _normalize_maximize(maximize, 2)
    ref = _min_vec(reference, mx)
    pts = []
    for p in points:
        q = _min_vec(p, mx)
        if q[0] <= ref[0] and q[1] <= ref[1]:
            pts.append(q)
    if not pts:
        return 0.0
    # Keep only non-dominated points (minimization).
    nd = []
    for i, p in enumerate(pts):
        if any(j != i and dominates(pts[j], p) for j in range(len(pts))):
            continue
        nd.append(p)
    # Sort by f1 ascending, f2 ascending.
    nd.sort(key=lambda q: (q[0], q[1]))
    hv = 0.0
    y_prev = ref[1]
    for x, y in nd:
        if y < y_prev:
            hv += (ref[0] - x) * (y_prev - y)
            y_prev = y
    return float(hv)


# ===========================================================================
# Generic NSGA-II core (also used by tests on ZDT1 / simple bi-objective)
# ===========================================================================


class _BudgetReached(Exception):
    """Internal signal: evaluation budget exhausted."""


def _sbx_crossover(
    p1: np.ndarray,
    p2: np.ndarray,
    rng: np.random.Generator,
    eta_c: float = 15.0,
    prob: float = 0.9,
    bounds: tuple[float, float] = (0.0, 1.0),
) -> tuple[np.ndarray, np.ndarray]:
    lo, hi = bounds
    c1 = p1.copy()
    c2 = p2.copy()
    if rng.random() > prob:
        return c1, c2
    for i in range(len(p1)):
        if rng.random() > 0.5 or abs(float(p1[i] - p2[i])) <= 1e-14:
            continue
        y1 = min(float(p1[i]), float(p2[i]))
        y2 = max(float(p1[i]), float(p2[i]))
        span = y2 - y1
        if span <= 1e-14:
            continue
        rand = float(rng.random())
        beta = 1.0 + 2.0 * (y1 - lo) / span
        alpha = 2.0 - beta ** (-(eta_c + 1.0))
        if rand <= 1.0 / alpha:
            betaq = (rand * alpha) ** (1.0 / (eta_c + 1.0))
        else:
            betaq = (1.0 / (2.0 - rand * alpha)) ** (1.0 / (eta_c + 1.0))
        ch1 = 0.5 * ((y1 + y2) - betaq * span)
        beta = 1.0 + 2.0 * (hi - y2) / span
        alpha = 2.0 - beta ** (-(eta_c + 1.0))
        if rand <= 1.0 / alpha:
            betaq = (rand * alpha) ** (1.0 / (eta_c + 1.0))
        else:
            betaq = (1.0 / (2.0 - rand * alpha)) ** (1.0 / (eta_c + 1.0))
        ch2 = 0.5 * ((y1 + y2) + betaq * span)
        ch1 = min(hi, max(lo, ch1))
        ch2 = min(hi, max(lo, ch2))
        if rng.random() <= 0.5:
            c1[i], c2[i] = ch1, ch2
        else:
            c1[i], c2[i] = ch2, ch1
    return c1, c2


def _polynomial_mutation(
    genes: np.ndarray,
    rng: np.random.Generator,
    eta_m: float = 20.0,
    prob: float | None = None,
    bounds: tuple[float, float] = (0.0, 1.0),
) -> np.ndarray:
    lo, hi = bounds
    out = genes.copy()
    d = len(out)
    pm = (1.0 / d) if prob is None else float(prob)
    for i in range(d):
        if rng.random() > pm:
            continue
        y = float(out[i])
        delta1 = (y - lo) / (hi - lo)
        delta2 = (hi - y) / (hi - lo)
        rnd = float(rng.random())
        mut_pow = 1.0 / (eta_m + 1.0)
        if rnd < 0.5:
            xy = 1.0 - delta1
            val = 2.0 * rnd + (1.0 - 2.0 * rnd) * (xy ** (eta_m + 1.0))
            deltaq = val**mut_pow - 1.0
        else:
            xy = 1.0 - delta2
            val = 2.0 * (1.0 - rnd) + 2.0 * (rnd - 0.5) * (xy ** (eta_m + 1.0))
            deltaq = 1.0 - val**mut_pow
        out[i] = min(hi, max(lo, y + deltaq * (hi - lo)))
    return out


def _rank_population(pop: list[dict[str, Any]], maximize: Sequence[bool]) -> list[list[int]]:
    if not pop:
        return []
    objectives = [ind["objectives"] for ind in pop]
    viols = [ind["violation"] for ind in pop]
    fronts = constrained_fronts(objectives, viols, maximize)
    for rank, front in enumerate(fronts):
        objs_min = [_min_vec(pop[i]["objectives"], maximize) for i in front]
        cd = crowding_distance(objs_min, None)
        for idx, dist in zip(front, cd):
            pop[idx]["rank"] = rank
            pop[idx]["crowding"] = dist
    return fronts


def _nsga2_run(
    fitness_fn: Callable[[np.ndarray], tuple[Sequence[float], float, Any]],
    n_genes: int,
    population_size: int,
    generations: int,
    seed: int,
    maximize: Sequence[bool],
    initial_genes: Sequence[Sequence[float]] | None = None,
    preselect_fn: Callable[[np.ndarray, int], Sequence[int]] | None = None,
    crossover_prob: float = 0.9,
    eta_c: float = 15.0,
    mutation_prob: float | None = None,
    eta_m: float = 20.0,
    eval_counter: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """Constrained real-coded NSGA-II on unit hypercube genes [0,1]^n."""
    if n_genes < 1:
        raise ValueError("n_genes must be >= 1")
    if population_size < 2:
        raise ValueError("population_size must be >= 2")
    if generations < 0:
        raise ValueError("generations must be >= 0")
    rng = np.random.default_rng(int(seed))

    def make_individual(genes: np.ndarray) -> dict[str, Any]:
        g = np.clip(np.asarray(genes, dtype=float), 0.0, 1.0)
        objectives, violation, payload = fitness_fn(g)
        objectives = [float(v) for v in objectives]
        violation = float(violation)
        if not all(math.isfinite(v) for v in objectives):
            raise ValueError("fitness_fn returned non-finite objective value")
        if not math.isfinite(violation):
            violation = 1e12
        return {
            "genes": g,
            "objectives": objectives,
            "violation": violation,
            "feasible": violation <= 1e-12,
            "payload": payload,
            "rank": 0,
            "crowding": 0.0,
        }

    # Initial population.
    pop: list[dict[str, Any]] = []
    init: list[np.ndarray] = []
    if initial_genes:
        for g in initial_genes:
            arr = np.clip(np.asarray(g, dtype=float), 0.0, 1.0)
            if arr.shape != (n_genes,):
                raise ValueError("initial_genes entry has wrong length")
            init.append(arr)
    while len(init) < population_size:
        init.append(rng.random(n_genes))
    init = init[:population_size]
    for g in init:
        pop.append(make_individual(g))
    _rank_population(pop, maximize)

    def snapshot(gen: int, phase: str) -> dict[str, Any]:
        return {
            "generation": gen,
            "phase": phase,
            "evaluations": eval_counter() if eval_counter is not None else None,
            "population": [
                {
                    "genes": [float(x) for x in ind["genes"]],
                    "objectives": [float(x) for x in ind["objectives"]],
                    "violation": float(ind["violation"]),
                    "feasible": bool(ind["feasible"]),
                    "rank": int(ind["rank"]),
                    "crowding": _clean_float(ind["crowding"]),
                    "payload": ind["payload"],
                }
                for ind in pop
            ],
        }

    snapshots = [snapshot(0, "init")]
    truncated = False
    completed_generations = 0

    def tournament() -> dict[str, Any]:
        i = int(rng.integers(0, len(pop)))
        j = int(rng.integers(0, len(pop)))
        a, b = pop[i], pop[j]
        if a["rank"] != b["rank"]:
            return a if a["rank"] < b["rank"] else b
        ca, cb = a["crowding"], b["crowding"]
        if ca != cb:
            return a if ca > cb else b
        va, vb = a["violation"], b["violation"]
        if va != vb:
            return a if va < vb else b
        return a if rng.random() < 0.5 else b

    for gen in range(1, generations + 1):
        offspring_genes: list[np.ndarray] = []
        while len(offspring_genes) < population_size:
            p1 = tournament()["genes"]
            p2 = tournament()["genes"]
            c1, c2 = _sbx_crossover(p1, p2, rng, eta_c=eta_c, prob=crossover_prob)
            c1 = _polynomial_mutation(c1, rng, eta_m=eta_m, prob=mutation_prob)
            c2 = _polynomial_mutation(c2, rng, eta_m=eta_m, prob=mutation_prob)
            offspring_genes.append(c1)
            if len(offspring_genes) < population_size:
                offspring_genes.append(c2)
        offspring_genes = offspring_genes[:population_size]
        if preselect_fn is not None:
            try:
                mat = np.vstack(offspring_genes)
                sel = list(preselect_fn(mat, population_size))
                sel = [int(i) for i in sel if 0 <= int(i) < len(offspring_genes)]
                if len(sel) >= 2:
                    offspring_genes = [offspring_genes[i] for i in sel[:population_size]]
            except _BudgetReached:
                raise
            except Exception:
                # A failing surrogate pre-selection must never break the run.
                pass
        children: list[dict[str, Any]] = []
        for g in offspring_genes:
            try:
                children.append(make_individual(g))
            except _BudgetReached:
                truncated = True
                break
        if not children:
            break
        combined = pop + children
        _rank_population(combined, maximize)
        combined_sorted = sorted(
            combined,
            key=lambda ind: (
                ind["rank"],
                -ind["crowding"] if math.isfinite(ind["crowding"]) else -math.inf,
                ind["violation"],
                tuple(float(x) for x in ind["genes"]),
            ),
        )
        pop = combined_sorted[:population_size]
        _rank_population(pop, maximize)
        snapshots.append(snapshot(gen, "evolve"))
        completed_generations = gen
        if truncated:
            break
    return {
        "population": pop,
        "snapshots": snapshots,
        "truncated": truncated,
        "generations_completed": completed_generations,
    }


def nsga2_optimize(
    fitness_fn: Callable[[np.ndarray], Any],
    n_genes: int,
    population_size: int = 24,
    generations: int = 10,
    seed: int = 0,
    maximize: Sequence[bool] | None = None,
    max_evaluations: int | None = None,
    initial_genes: Sequence[Sequence[float]] | None = None,
    preselect_fn: Callable[[np.ndarray, int], Sequence[int]] | None = None,
    mutation_prob: float | None = None,
    crossover_prob: float = 0.9,
    eta_c: float = 15.0,
    eta_m: float = 20.0,
    cache: bool = True,
) -> dict[str, Any]:
    """Generic constrained NSGA-II minimiser/maximiser on genes in [0,1]^n.

    ``fitness_fn(genes)`` returns either ``(objectives, violation)`` or a dict
    with keys ``objectives`` and optional ``violation``.  Deterministic for a
    fixed seed.  No solver/RPC/network is involved.
    """
    if n_genes < 1:
        raise ValueError("n_genes must be >= 1")
    if population_size < 2:
        raise ValueError("population_size must be >= 2")
    if generations < 0:
        raise ValueError("generations must be >= 0")
    if max_evaluations is not None and max_evaluations < population_size:
        raise ValueError("max_evaluations must be >= population_size")
    n_obj: list[int] = []
    mx_box: dict[str, Any] = {"mx": None}

    def adapt(genes: np.ndarray) -> tuple[list[float], float, dict[str, Any] | None]:
        res = fitness_fn(genes.copy())
        payload = None
        if isinstance(res, Mapping):
            objectives = list(res["objectives"])
            violation = float(res.get("violation", res.get("constraint_violation", 0.0)))
            payload = res
        elif isinstance(res, (tuple, list)) and len(res) == 2:
            objectives = list(res[0])
            violation = float(res[1])
        elif isinstance(res, (tuple, list)) and len(res) == 3:
            objectives, violation, payload = list(res[0]), float(res[1]), res[2]
        else:
            raise ValueError("fitness_fn must return (objectives, violation) or a dict")
        objectives = [float(v) for v in objectives]
        if not n_obj:
            n_obj.append(len(objectives))
        elif len(objectives) != n_obj[0]:
            raise ValueError("fitness_fn returned inconsistent objective lengths")
        return objectives, violation, payload

    cache_store: dict[tuple[float, ...], tuple[list[float], float, Any]] = {}
    counters = {"calls": 0, "cached": 0}

    # Probe once so the number of objectives and maximize flags are known up-front.
    probe = np.zeros(n_genes, dtype=float)
    if initial_genes:
        probe = np.clip(np.asarray(initial_genes[0], dtype=float), 0.0, 1.0)
    probe_obj, probe_viol, probe_payload = adapt(probe)
    counters["calls"] = 1
    probe_key = tuple(float(round(float(x), 12)) for x in probe)
    cache_store[probe_key] = (probe_obj, probe_viol, probe_payload)
    mx = _normalize_maximize(maximize, len(probe_obj))
    if maximize is not None and len(maximize) != len(probe_obj):
        raise ValueError(f"maximize length {len(maximize)} != number of objectives {len(probe_obj)}")
    mx_box["mx"] = mx

    probe_hits = {"n": 0}

    def fitness(genes: np.ndarray) -> tuple[list[float], float, Any]:
        key = tuple(float(round(float(x), 12)) for x in genes)
        if key == probe_key:
            probe_hits["n"] += 1
            if probe_hits["n"] > 1:
                counters["cached"] += 1
            return cache_store[probe_key]
        if cache and key in cache_store:
            counters["cached"] += 1
            return cache_store[key]
        if max_evaluations is not None and counters["calls"] >= max_evaluations:
            raise _BudgetReached()
        objectives, violation, payload = adapt(genes)
        if len(objectives) != len(mx_box["mx"]):
            raise ValueError("fitness_fn returned inconsistent objective lengths")
        counters["calls"] += 1
        cache_store[key] = (objectives, violation, payload)
        return cache_store[key]

    init_arrs: list[list[float]] = [probe.tolist()]
    if initial_genes:
        for g in list(initial_genes)[1:]:
            init_arrs.append([float(x) for x in g])
    runner = _nsga2_run(
        fitness,
        n_genes,
        population_size,
        generations,
        seed,
        maximize=mx,
        initial_genes=init_arrs,
        preselect_fn=preselect_fn,
        mutation_prob=mutation_prob,
        crossover_prob=crossover_prob,
        eta_c=eta_c,
        eta_m=eta_m,
        eval_counter=lambda: counters["calls"],
    )
    histories = []
    for snap in runner["snapshots"]:
        pop_s = snap["population"]
        feas = [p for p in pop_s if p["feasible"]]
        r1 = [p for p in pop_s if p["rank"] == 0 and p["feasible"]]
        histories.append(
            {
                "generation": snap["generation"],
                "phase": snap["phase"],
                "evaluations": snap["evaluations"],
                "population_size": len(pop_s),
                "feasible_in_population": len(feas),
                "rank1_feasible_in_population": len(r1),
                "min_violation": min((p["violation"] for p in pop_s), default=None),
            }
        )
    # Pareto archive over all evaluated points (feasible only).
    eval_points = [
        {"objectives": list(v[0]), "violation": float(v[1])}
        for v in cache_store.values()
    ]
    feas_points = [p for p in eval_points if p["violation"] <= 1e-12]
    pareto: list[dict[str, Any]] = []
    if feas_points:
        mx_final = mx if mx is not None else [False] * len(feas_points[0]["objectives"])
        idx = pareto_front_indices([p["objectives"] for p in feas_points], mx_final)
        seen: set[tuple[float, ...]] = set()
        for i in idx:
            key = tuple(round(float(x), 12) for x in feas_points[i]["objectives"])
            if key in seen:
                continue
            seen.add(key)
            pareto.append(
                {
                    "objectives": feas_points[i]["objectives"],
                    "violation": feas_points[i]["violation"],
                }
            )
        pareto.sort(key=lambda p: tuple(round(float(x), 12) for x in p["objectives"]))
    return {
        "ok": bool(pareto),
        "pareto": pareto,
        "evaluations": counters["calls"],
        "evaluations_cached": counters["cached"],
        "history": histories,
        "truncated": bool(runner["truncated"]),
        "generations_completed": runner["generations_completed"],
        "final_population": runner["population"],
        "n_objectives": n_obj[0] if n_obj else 0,
    }


# ===========================================================================
# Bayesian optimisation helpers (GP + expected improvement)
# ===========================================================================


def _load_sklearn_gp() -> tuple[Any, Any, Any, Any]:
    """Import scikit-learn GP pieces lazily (tests may patch this to force fallback)."""
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel

    return GaussianProcessRegressor, ConstantKernel, Matern, WhiteKernel


def _fit_gp(X: np.ndarray, y: np.ndarray, seed: int = 0) -> Any:
    GP, ConstantKernel, Matern, WhiteKernel = _load_sklearn_gp()
    d = X.shape[1]
    kernel = ConstantKernel(1.0, (1e-3, 1e3)) * Matern(length_scale=np.ones(d), length_scale_bounds=(1e-2, 1e2), nu=2.5) + WhiteKernel(
        noise_level=1e-6, noise_level_bounds=(1e-10, 1e-2)
    )
    model = GP(
        kernel=kernel,
        alpha=1e-8,
        normalize_y=True,
        n_restarts_optimizer=0,
        random_state=int(seed),
    )
    with _warnings_mod.catch_warnings():
        _warnings_mod.simplefilter("ignore")
        model.fit(X, y)
    return model


def _gp_predict(model: Any, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    with _warnings_mod.catch_warnings():
        _warnings_mod.simplefilter("ignore")
        mu, std = model.predict(X, return_std=True)
    mu = np.asarray(mu, dtype=float).reshape(-1)
    std = np.asarray(std, dtype=float).reshape(-1)
    std = np.where(np.isfinite(std), np.maximum(std, 1e-12), 1e-12)
    mu = np.where(np.isfinite(mu), mu, np.nanmean(mu[np.isfinite(mu)]) if np.any(np.isfinite(mu)) else 0.0)
    return mu, std


def _expected_improvement(mu: np.ndarray, std: np.ndarray, best: float) -> np.ndarray:
    """EI for minimisation."""
    imp = best - mu
    s = np.maximum(std, 1e-12)
    z = imp / s
    phi = np.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
    Phi = 0.5 * (1.0 + np.vectorize(math.erf)(z / math.sqrt(2.0)))
    ei = imp * Phi + s * phi
    return np.maximum(ei, 0.0)


def bayesian_optimize(
    fitness_fn: Callable[[np.ndarray], Any],
    n_genes: int,
    n_init: int = 6,
    n_iter: int = 20,
    seed: int = 0,
    maximize: bool = False,
) -> dict[str, Any]:
    """Generic GP+EI Bayesian minimiser on [0,1]^n (scalar objective).

    On sklearn import/GP failure it degrades to seeded random/local search and
    reports ``fallback_used=True`` plus warnings.  Deterministic for a fixed seed.
    """
    if n_genes < 1:
        raise ValueError("n_genes must be >= 1")
    if n_init < 1:
        raise ValueError("n_init must be >= 1")
    if n_iter < 0:
        raise ValueError("n_iter must be >= 0")
    rng = np.random.default_rng(int(seed))

    def eval_point(x: np.ndarray) -> tuple[float, float]:
        res = fitness_fn(x.copy())
        if isinstance(res, Mapping):
            val = float(res["objective"])
            viol = float(res.get("violation", 0.0))
        elif isinstance(res, (tuple, list)):
            val = float(res[0])
            viol = float(res[1]) if len(res) > 1 else 0.0
        else:
            val = float(res)
            viol = 0.0
        if not math.isfinite(val):
            val = 1e12
        return val, viol

    def penalized(val: float, viol: float) -> float:
        y = -val if maximize else val
        if viol > 0.0:
            y = y + 1e3 * (1.0 + viol)
        return y

    X_list: list[np.ndarray] = []
    y_orig: list[float] = []
    y_pen: list[float] = []
    viol_list: list[float] = []
    for _ in range(n_init):
        x = rng.random(n_genes)
        v, viol = eval_point(x)
        X_list.append(x)
        y_orig.append(v)
        viol_list.append(viol)
        y_pen.append(penalized(v, viol))

    fallback_used = False
    warnings: list[str] = []
    algorithm_effective = "BAYES_GP_EI"
    local_sigma = 0.08
    for it in range(n_iter):
        X = np.vstack(X_list)
        y = np.asarray(y_pen, dtype=float)
        # Candidate pool: global random + local perturbations around best points.
        n_pool = 384
        pool = rng.random((n_pool, n_genes))
        order = np.argsort(y)
        top = order[: min(3, len(order))]
        local = []
        for _ in range(128):
            base = X_list[int(rng.choice(top))]
            cand = np.clip(base + rng.normal(0.0, local_sigma, size=n_genes), 0.0, 1.0)
            local.append(cand)
        pool = np.vstack([pool, np.asarray(local)])
        chosen: np.ndarray | None = None
        if not fallback_used:
            try:
                model = _fit_gp(X, y, seed=seed + it)
                mu, std = _gp_predict(model, pool)
                ei = _expected_improvement(mu, std, float(np.min(y)))
                order_pool = np.argsort(-ei)
                for idx in order_pool:
                    cand = pool[int(idx)]
                    if np.min(np.linalg.norm(X - cand, axis=1)) > 1e-6:
                        chosen = cand
                        break
                if chosen is None:
                    chosen = pool[int(order_pool[0])]
            except Exception as exc:  # sklearn missing / GP numerical failure
                fallback_used = True
                algorithm_effective = "BAYES_FALLBACK_RANDOM_SEARCH"
                warnings.append(
                    f"GP/EI unavailable at iteration {it} ({type(exc).__name__}: {exc}); "
                    "falling back to seeded random/local search for remaining iterations."
                )
        if chosen is None:
            # Fallback proposal: half local around best, half global random.
            if rng.random() < 0.5:
                base = X_list[int(np.argmin(y))]
                chosen = np.clip(base + rng.normal(0.0, 0.12, size=n_genes), 0.0, 1.0)
            else:
                chosen = rng.random(n_genes)
        v, viol = eval_point(chosen)
        X_list.append(chosen)
        y_orig.append(v)
        viol_list.append(viol)
        y_pen.append(penalized(v, viol))
    best_idx = int(np.argmin(y_pen))
    return {
        "ok": True,
        "best_x": [float(x) for x in X_list[best_idx]],
        "best_y": float(y_orig[best_idx]),
        "best_penalized": float(y_pen[best_idx]),
        "x_history": [[float(v) for v in x] for x in X_list],
        "y_history": [float(v) for v in y_orig],
        "violations": [float(v) for v in viol_list],
        "evaluations": len(X_list),
        "fallback_used": fallback_used,
        "warnings": warnings,
        "algorithm_effective": algorithm_effective,
    }


# ===========================================================================
# Variable spec / baseline / repair
# ===========================================================================


def _import_studio_modules() -> dict[str, Any]:
    """Lazily import the Studio analysis modules; missing/broken -> None + error."""
    modules: dict[str, Any] = {}
    for name in STUDIO_MODULE_NAMES:
        try:
            modules[name] = importlib.import_module(f"planarmag.studio.{name}")
            modules[f"{name}__error"] = None
        except Exception as exc:  # pragma: no cover - defensive
            modules[name] = None
            modules[f"{name}__error"] = f"{type(exc).__name__}: {exc}"
    return modules


def _canonical_var_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"variable name must be a non-empty string, got {name!r}")
    key = name.strip()
    key = VARIABLE_ALIASES.get(key, key)
    if key not in SUPPORTED_VARIABLES:
        raise ValueError(
            f"unknown design variable {name!r}; supported: {', '.join(SUPPORTED_VARIABLES)}"
        )
    return key


def _turns_ratio_target(project: Mapping[str, Any], options: Mapping[str, Any]) -> float | None:
    for key in ("turns_ratio_target", "nominal_turns_ratio", "turns_ratio_nominal"):
        v = _num(options.get(key))
        if v is not None and v > 0:
            return v
    cons = project.get("constraints") if isinstance(project.get("constraints"), Mapping) else {}
    for key in ("turns_ratio_nominal", "nominal_turns_ratio", "turns_ratio_target"):
        v = _num(cons.get(key))
        if v is not None and v > 0:
            return v
    v = _num(project.get("turns_ratio_target"))
    if v is not None and v > 0:
        return v
    vin = _num(project.get("input_voltage_v"))
    vout = _num(project.get("output_voltage_v"))
    if vin is not None and vout is not None and vin > 0 and vout > 0:
        return vin / vout
    return None


def _target_lm_h(project: Mapping[str, Any], options: Mapping[str, Any]) -> float | None:
    for key in ("target_lm_h", "lm_target_h", "target_magnetizing_inductance_h"):
        v = _num(options.get(key))
        if v is not None and v > 0:
            return v
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    for key in ("target_lm_h", "lm_target_h", "desired_lm_h", "target_magnetizing_inductance_h"):
        v = _num(core.get(key))
        if v is not None and v > 0:
            return v
    for key in ("target_lm_h", "lm_target_h", "desired_lm_h", "target_magnetizing_inductance_h"):
        v = _num(project.get(key))
        if v is not None and v > 0:
            return v
    return None


def _cost_model(project: Mapping[str, Any], options: Mapping[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for src in (
        project.get("cost_model"),
        project.get("cost") if isinstance(project.get("cost"), Mapping) else None,
        _deep_get(project, ("optimization", "cost_model")),
        options.get("cost_model"),
    ):
        if isinstance(src, Mapping):
            merged.update(dict(src))
    return merged


def _thermal_inputs_present(project: Mapping[str, Any]) -> bool:
    th = project.get("thermal")
    if not isinstance(th, Mapping):
        return False
    for key in (
        "rth_core_ambient_k_per_w",
        "rth_winding_ambient_k_per_w",
        "rth_k_per_w",
        "rth_thermal_resistance_k_per_w",
        "theta_ja_k_per_w",
        "rth_ja_k_per_w",
    ):
        if _num(th.get(key)) is not None:
            return True
    for key in ("edges", "boundary", "boundaries", "via_array", "pcb_conduction"):
        val = th.get(key)
        if isinstance(val, (list, tuple)) and len(val) > 0:
            return True
        if isinstance(val, Mapping) and len(val) > 0:
            return True
    return False


def _baseline_values(
    project: Mapping[str, Any],
    modules: Mapping[str, Any],
    options: Mapping[str, Any],
) -> dict[str, Any]:
    """Extract baseline values of every supported design variable from the project."""
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    winding = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    vias = project.get("vias") if isinstance(project.get("vias"), Mapping) else {}
    terms = project.get("terminations") if isinstance(project.get("terminations"), Mapping) else {}
    base: dict[str, Any] = {}
    base["core_scale"] = 1.0
    ae = _num(core.get("ae_m2"))
    if ae is not None and ae > 0:
        base["ae_m2"] = ae
    gap = _num(core.get("gap_m"))
    if gap is not None and gap >= 0:
        base["gap_m"] = gap
    n_p = _num(winding.get("primary_turns", winding.get("primary_turns_total")))
    n_s = _num(winding.get("secondary_turns", winding.get("secondary_turns_total")))
    if n_p is not None and n_p > 0:
        base["primary_turns"] = int(round(n_p))
    if n_s is not None and n_s > 0:
        base["secondary_turns"] = int(round(n_s))
    t_f = _num(winding.get("foil_thickness_m"))
    if t_f is not None and t_f > 0:
        base["foil_thickness_m"] = t_f
    w_f = _num(winding.get("foil_width_m"))
    if w_f is not None and w_f > 0:
        base["foil_width_m"] = w_f
    seq = winding.get("layer_sequence", winding.get("sequence"))
    if isinstance(seq, str) and seq.strip():
        base["layer_sequence"] = seq.strip().upper()
        base["layers"] = seq.strip().upper()
    count = _num(vias.get("count"))
    if count is not None and count >= 1:
        base["via_count"] = int(round(count))
        base['primary_via_count'] = vias.get('primary_count', 1)
        base['via_pitch_m'] = vias.get('pitch_m')
        base['bank_orientation'] = vias.get('bank_orientation', 'double_row')
        base['feed_position'] = vias.get('feed_position', 'center')
        base['feed_width_m'] = vias.get('feed_width_m', w_f)
    vtype = vias.get("type")
    if isinstance(vtype, str) and vtype.strip():
        base["via_type"] = vtype.strip()
    d_fin = _num(vias.get("finished_diameter_m"))
    if d_fin is not None and d_fin > 0:
        base["via_finished_diameter_m"] = d_fin
    # Baseline secondary termination scheme (requires termination_designer).
    term_mod = modules.get("termination_designer")
    if term_mod is not None:
        try:
            res = term_mod.design_terminations(dict(project), {})
            sec_ids = [s["id"] for s in res.get("schemes", []) if s.get("domain") == "secondary_exit"]
            selected = res.get("selected", {}).get("secondary")
            if sec_ids:
                base["secondary_termination"] = selected if selected in sec_ids else sec_ids[0]
                base["_termination_scheme_ids"] = sec_ids
                base["_termination_primary_id"] = res.get("selected", {}).get("primary")
        except Exception:
            pass
    if project.get('routing') == 'winding_board':
        base['secondary_termination'] = terms.get('secondary', 'C2')
        base['_termination_scheme_ids'] = ['C2']
    if "secondary_termination" not in base:
        # Without the module we do not invent scheme ids; only an explicit
        # project/option scheme string is accepted.
        declared = terms.get("secondary")
        scheme_ids = options.get("termination_scheme_ids")
        if isinstance(declared, str) and isinstance(scheme_ids, (list, tuple)) and declared in scheme_ids:
            base["secondary_termination"] = declared
    return base


def _normalize_values(spec: Mapping[str, Any]) -> list[Any]:
    values = list(spec["values"])
    if spec["type"] == "discrete":
        uniq = sorted({float(v) for v in values})
        return uniq
    return values


def _default_value_for_spec(spec: Mapping[str, Any], base: Mapping[str, Any]) -> Any:
    name = spec["name"]
    values = spec.get("values")
    if values:
        vals = _normalize_values(spec)
        raw = base.get(name)
        if spec["type"] in ("discrete", "integer"):
            rv = _num(raw)
            if rv is not None:
                if spec["type"] == "integer" and int(round(rv)) in vals:
                    return int(round(rv))
                for v in vals:
                    if abs(float(v) - rv) <= 1e-12 * max(1.0, abs(rv)):
                        return v if spec["type"] != "integer" else int(v)
        else:
            if raw in vals:
                return raw
        return vals[0]
    lo, hi = float(spec["lower"]), float(spec["upper"])
    rv = _num(base.get(name))
    if rv is not None and lo <= rv <= hi:
        return rv
    return 0.5 * (lo + hi)


def _make_spec(
    name: str,
    base: Mapping[str, Any],
    raw: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    canonical = _canonical_var_name(name)
    meta = _VAR_META.get(canonical, {})
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ValueError(f"variable spec for {name!r} must be an object/dict")
    spec: dict[str, Any] = {
        "name": canonical,
        "unit": raw.get("unit", meta.get("unit", "")),
        "description": raw.get("description", meta.get("description", "")),
    }
    if "values" in raw and raw["values"] is not None:
        values = raw["values"]
        if not isinstance(values, (list, tuple)) or len(values) == 0:
            raise ValueError(f"variable {canonical!r}: values must be a non-empty list")
        all_numeric = all(_num(v) is not None for v in values)
        if all_numeric:
            clean = sorted({float(v) for v in values})
            if raw.get('type') == 'integer' or canonical in ('primary_turns', 'secondary_turns', 'via_count', 'primary_via_count'):
                if any(abs(v - round(v)) > 1e-12 for v in clean):
                    raise ValueError(f"variable {canonical!r}: integer variable has non-integer values")
                clean = [int(round(v)) for v in clean]
                spec["type"] = "integer"
            else:
                spec["type"] = "discrete"
            spec["values"] = clean
        else:
            clean_str = []
            for v in values:
                if not isinstance(v, str) or not v.strip():
                    raise ValueError(f"variable {canonical!r}: categorical values must be non-empty strings")
                if v not in clean_str:
                    clean_str.append(v)
            spec["type"] = "categorical"
            spec["values"] = clean_str
    elif "lower" in raw or "upper" in raw:
        lo = _num(raw.get("lower"))
        hi = _num(raw.get("upper"))
        if lo is None or hi is None:
            raise ValueError(f"variable {canonical!r}: lower and upper must both be finite numbers")
        if not lo < hi:
            raise ValueError(f"variable {canonical!r}: lower ({lo}) must be < upper ({hi})")
        typ = raw.get('type', 'integer' if canonical in ('primary_turns', 'secondary_turns', 'via_count', 'primary_via_count') else 'continuous')
        if typ == "integer":
            step = raw.get("step", 1)
            if not _is_real(step) or float(step) <= 0:
                raise ValueError(f"variable {canonical!r}: integer step must be positive")
            if abs(lo - round(lo)) > 1e-12 or abs(hi - round(hi)) > 1e-12 or abs(float(step) - round(float(step))) > 1e-12:
                raise ValueError(f"variable {canonical!r}: integer bounds/step must be integers")
            vals = list(range(int(round(lo)), int(round(hi)) + 1, int(round(float(step)))))
            if not vals:
                raise ValueError(f"variable {canonical!r}: empty integer range")
            if len(vals) > 512:
                raise ValueError(f"variable {canonical!r}: integer range too large ({len(vals)} values)")
            spec.update({"type": "integer", "values": vals, "lower": float(vals[0]), "upper": float(vals[-1])})
        elif typ == "continuous":
            spec.update({"type": "continuous", "lower": float(lo), "upper": float(hi)})
        else:
            raise ValueError(f"variable {canonical!r}: type must be continuous, integer, discrete or categorical")
    else:
        raise ValueError(f"variable {canonical!r}: provide either 'values' or 'lower'/'upper'")
    # default
    if "default" in raw and raw["default"] is not None:
        dv = raw["default"]
        if spec["type"] == "categorical":
            if dv not in spec["values"]:
                raise ValueError(f"variable {canonical!r}: default {dv!r} not in values")
            spec["default"] = dv
        else:
            dnum = _num(dv)
            if dnum is None:
                raise ValueError(f"variable {canonical!r}: default must be numeric")
            if "values" in spec:
                if not any(abs(float(v) - dnum) <= 1e-12 * max(1.0, abs(dnum)) for v in spec["values"]):
                    raise ValueError(f"variable {canonical!r}: default {dv!r} not in values")
                spec["default"] = int(round(dnum)) if spec["type"] == "integer" else next(
                    v for v in spec["values"] if abs(float(v) - dnum) <= 1e-12 * max(1.0, abs(dnum))
                )
            else:
                if not (spec["lower"] <= dnum <= spec["upper"]):
                    raise ValueError(f"variable {canonical!r}: default {dv!r} outside bounds")
                spec["default"] = float(dnum)
    else:
        spec["default"] = _default_value_for_spec(spec, base)
    return spec


def _auto_variable_specs(
    project: Mapping[str, Any],
    options: Mapping[str, Any],
    modules: Mapping[str, Any],
    base: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Default active design variables derived from the project."""
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    winding = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    specs: dict[str, dict[str, Any]] = {}

    ae = _num(core.get("ae_m2"))
    le = _num(core.get("le_m"))
    ve = _num(core.get("ve_m3"))
    aw = _num(core.get("aw_m2"))
    if ae is not None and ae > 0 and (ve is not None or le is not None):
        s_lo, s_hi = (0.5, 1.3)
        specs["core_scale"] = _make_spec(
            "core_scale", base, {"lower": s_lo, "upper": s_hi, "default": 1.0}
        )

    target_lm = _target_lm_h(project, options)
    gap = _num(base.get("gap_m"))
    if target_lm is not None and gap is not None and _num(core.get("mu_r")) is not None:
        lo = min(5.0e-5, 0.25 * gap) if gap > 0 else 5.0e-5
        hi = max(1.0e-3, 2.0 * gap)
        specs["gap_m"] = _make_spec("gap_m", base, {"lower": lo, "upper": hi, "default": min(max(gap, lo), hi)})

    n_p = base.get("primary_turns")
    n_s = base.get("secondary_turns")
    ratio = _turns_ratio_target(project, options)
    if n_p and n_s and ratio is not None:
        sec_values = sorted({int(n_s), int(2 * n_s)}) if 2 * n_s <= 4 else [int(n_s)]
        prim_set = {int(n_p)}
        for sv in sec_values:
            d = ratio * sv
            if abs(d - round(d)) < 1e-9 and round(d) >= 1:
                prim_set.add(int(round(d)))
        if int(n_p) % 2 == 0 and int(n_p) // 2 >= 1:
            prim_set.add(int(n_p) // 2)
        if int(n_p) * 2 <= 16:
            prim_set.add(int(n_p) * 2)
        prim_values = sorted(prim_set)
        specs["primary_turns"] = _make_spec("primary_turns", base, {"values": prim_values, "default": int(n_p)})
        specs["secondary_turns"] = _make_spec("secondary_turns", base, {"values": sec_values, "default": int(n_s)})

    if _num(base.get("foil_thickness_m")) is not None:
        standard = [3.5e-5, 5.0e-5, 7.0e-5, 1.05e-4, 1.4e-4]
        vals = sorted({float(x) for x in standard} | {float(base["foil_thickness_m"])})
        specs["foil_thickness_m"] = _make_spec("foil_thickness_m", base, {"values": vals})

    if _num(base.get("foil_width_m")) is not None and ae is not None and aw is not None and aw > 0:
        s_max = 1.3
        if "core_scale" in specs:
            s_max = float(specs["core_scale"]["upper"])
        window_fill = _num(options.get("window_fill_factor"))
        if window_fill is None:
            window_fill = 0.8
        if window_fill > 0:
            max_w = window_fill * math.sqrt(aw) * s_max
            pitch = _num((project.get("vias") or {}).get("pitch_m")) if isinstance(project.get("vias"), Mapping) else None
            lo = max(2.0 * pitch if pitch else 0.001, 0.0005)
            hi = max(max_w, lo * 1.01)
            w0 = float(base["foil_width_m"])
            lo = min(lo, w0)
            hi = max(hi, w0)
            specs["foil_width_m"] = _make_spec("foil_width_m", base, {"lower": lo, "upper": hi, "default": w0})

    if "secondary_turns" in specs and options.get("include_layer_sequence"):
        seq = base.get("layer_sequence")
        if isinstance(seq, str) and set(seq) <= {"P", "S"}:
            n_p_layers = seq.count("P")
            n_s_layers = seq.count("S")
            seqs = []
            import itertools

            for positions in itertools.combinations(range(len(seq)), n_p_layers):
                arr = ["S"] * len(seq)
                for p in positions:
                    arr[p] = "P"
                seqs.append("".join(arr))
            specs["layer_sequence"] = _make_spec("layer_sequence", base, {"values": seqs, "default": seq})

    if _num(base.get("via_count")) is not None:
        standard = [6, 8, 10, 12, 16, 18, 20, 24, 30, 36]
        vals = sorted({int(x) for x in standard} | {int(base["via_count"])})
        specs["via_count"] = _make_spec("via_count", base, {"values": vals})
        counts = sorted({1, 5, 6, 8, base['primary_via_count']})
        specs['primary_via_count'] = _make_spec('primary_via_count', base, {'values': counts, 'default': 6})

    if options.get("include_via_type") and "via_type" in base:
        vtype = base["via_type"]
        candidates = [vtype]
        for extra in ("blind", "buried"):
            if extra not in candidates:
                candidates.append(extra)
        specs["via_type"] = _make_spec("via_type", base, {"values": candidates})

    if _num(base.get("via_finished_diameter_m")) is not None:
        std = [0.0002, 0.0003, 0.0004]
        vals = sorted({float(x) for x in std} | {float(base["via_finished_diameter_m"])})
        specs["via_finished_diameter_m"] = _make_spec("via_finished_diameter_m", base, {"values": vals})

    scheme_ids = base.get("_termination_scheme_ids")
    if isinstance(scheme_ids, list) and scheme_ids and "secondary_termination" in base:
        specs["secondary_termination"] = _make_spec(
            "secondary_termination", base, {"values": list(scheme_ids)}
        )

    # options.exclude removes auto variables
    exclude = options.get("exclude")
    if exclude is not None:
        if not isinstance(exclude, (list, tuple)):
            raise ValueError("options.exclude must be a list of variable names")
        for nm in exclude:
            cname = _canonical_var_name(nm)
            specs.pop(cname, None)
    return specs


def _resolve_variable_specs(
    project: Mapping[str, Any],
    options: Mapping[str, Any],
    modules: Mapping[str, Any],
    base: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    raw_vars = options.get("variables")
    if raw_vars is None:
        specs = _auto_variable_specs(project, options, modules, base)
    else:
        specs = {}
        if isinstance(raw_vars, Mapping):
            items: list[tuple[str, Mapping[str, Any] | None]] = []
            # SQLite jobs serialize mapping keys in lexical order. CLI and queued
            # runs must enumerate the same design under a given request hash.
            # The explicit list form below preserves a caller-specified order.
            for name, raw in sorted(raw_vars.items()):
                if isinstance(raw, Mapping):
                    items.append((name, raw))
                elif isinstance(raw, (list, tuple)):
                    items.append((name, {"values": list(raw)}))
                else:
                    raise ValueError(f"variable {name!r}: spec must be an object or value list")
        elif isinstance(raw_vars, (list, tuple)):
            items = []
            for raw in raw_vars:
                if isinstance(raw, str):
                    items.append((raw, None))
                elif isinstance(raw, Mapping):
                    if "name" not in raw:
                        raise ValueError("variable spec in list must contain 'name'")
                    items.append((str(raw["name"]), raw))
                else:
                    raise ValueError("options.variables list entries must be names or objects")
        else:
            raise ValueError("options.variables must be a dict or list")
        for name, raw in items:
            canonical = _canonical_var_name(name)
            if canonical in specs:
                raise ValueError(f"duplicate variable spec for {canonical!r}")
            if raw is None:
                raw = _auto_variable_specs(project, options, modules, base).get(canonical)
                if raw is None:
                    raise ValueError(f"no auto variable spec available for {canonical!r}; provide explicit bounds/values")
            specs[canonical] = _make_spec(canonical, base, raw)
    if "core_scale" in specs and "ae_m2" in specs:
        raise ValueError("core_scale and ae_m2 are mutually exclusive design variables")
    if "layer_sequence" in specs and "layers" in specs:
        raise ValueError("layer_sequence and layers are aliases; specify only one")
    # Aliases in spec values: layers -> layer_sequence semantics
    if "layers" in specs:
        spec = specs.pop("layers")
        spec["name"] = "layer_sequence"
        values = []
        for v in spec["values"]:
            if isinstance(v, str):
                values.append(v)
            elif _num(v) is not None and abs(float(v) - round(float(v))) < 1e-9:
                mapping = options.get("layer_sequences")
                key = str(int(round(float(v))))
                if isinstance(mapping, Mapping) and key in mapping:
                    values.append(str(mapping[key]))
                else:
                    raise ValueError(
                        "layers integer values require options.layer_sequences mapping "
                        "(e.g. {'4': 'SPPS'}); or provide layer_sequence strings"
                    )
            else:
                raise ValueError("layers values must be layer-sequence strings or mapped integers")
        spec["values"] = values
        spec["type"] = "categorical"
        if spec.get("default") not in values:
            spec["default"] = values[0]
        specs["layer_sequence"] = spec
    if "layer_sequence" in specs:
        seq_spec = specs["layer_sequence"]
        if seq_spec.get("type") != "categorical":
            raise ValueError("layer_sequence variable must be categorical strings (e.g. 'SPPS')")
        for val in seq_spec["values"]:
            if not isinstance(val, str) or not val or any(ch not in "PS" for ch in val.upper()):
                raise ValueError(f"invalid layer_sequence value {val!r}: only P/S characters allowed")
        seq_spec["values"] = [str(v).upper() for v in seq_spec["values"]]
        seq_spec["default"] = str(seq_spec["default"]).upper()
    # fixed values are constant and therefore removed from active variables
    auto_full = _auto_variable_specs(project, options, modules, base)
    fallback_specs: dict[str, dict[str, Any]] = dict(auto_full)
    raw_fixed = options.get("fixed")
    if isinstance(raw_fixed, Mapping):
        for nm in raw_fixed:
            cname = _canonical_var_name(nm)
            if cname not in specs and cname not in fallback_specs:
                try:
                    fallback_specs[cname] = _fallback_single_variable_spec(cname, options, base)
                except ValueError:
                    pass
    fixed = _resolve_fixed(options, specs, base, fallback_specs)
    for name in list(specs):
        if name in fixed:
            specs.pop(name)
    if not specs:
        raise ValueError("no active design variables: all variables fixed/excluded (provide options.variables)")
    return specs, fixed


def _resolve_fixed(
    options: Mapping[str, Any],
    specs: Mapping[str, Mapping[str, Any]],
    base: Mapping[str, Any],
    fallback_specs: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    raw = options.get("fixed")
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError("options.fixed must be an object/dict of variable name -> value")
    fixed: dict[str, Any] = {}
    for name, value in raw.items():
        canonical = _canonical_var_name(name)
        if canonical in specs:
            spec = specs[canonical]
        elif fallback_specs and canonical in fallback_specs:
            spec = fallback_specs[canonical]
        else:
            # accept a fixed value for a supported variable even if not active
            spec = None
        if spec is not None:
            if spec["type"] == "categorical":
                if value not in spec["values"]:
                    raise ValueError(f"fixed {canonical!r}={value!r} not in allowed values {spec['values']}")
                fixed[canonical] = value
            elif spec["type"] in ("discrete", "integer"):
                v = _num(value)
                if v is None:
                    raise ValueError(f"fixed {canonical!r} must be numeric")
                match = [x for x in spec["values"] if abs(float(x) - v) <= 1e-12 * max(1.0, abs(v))]
                if not match:
                    raise ValueError(f"fixed {canonical!r}={value!r} not in allowed values {spec['values']}")
                fixed[canonical] = int(match[0]) if spec["type"] == "integer" else float(match[0])
            else:
                v = _num(value)
                if v is None or not (spec["lower"] <= v <= spec["upper"]):
                    raise ValueError(
                        f"fixed {canonical!r}={value!r} outside bounds [{spec['lower']}, {spec['upper']}]"
                    )
                fixed[canonical] = float(v)
        else:
            # variable not active: validate basic type; legality is checked by evaluator/constraints
            if canonical in ('layer_sequence', 'layers', 'via_type', 'secondary_termination', 'bank_orientation', 'feed_position'):
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"fixed {canonical!r} must be a non-empty string")
                fixed[canonical] = value
            else:
                v = _num(value)
                if v is None:
                    raise ValueError(f"fixed {canonical!r} must be a finite number")
                if canonical in ('primary_turns', 'secondary_turns', 'via_count', 'primary_via_count'):
                    if v < 1 or v != int(v):
                        raise ValueError(f'fixed {canonical} must be a positive integer')
                    fixed[canonical] = int(v)
                else:
                    fixed[canonical] = float(v)
                if canonical in ("primary_turns", "secondary_turns") and fixed[canonical] < 1:
                    raise ValueError(f"fixed {canonical} must be >= 1")
                if canonical in ("foil_thickness_m", "foil_width_m", "ae_m2", "via_finished_diameter_m") and fixed[canonical] <= 0:
                    raise ValueError(f"fixed {canonical} must be > 0")
                if canonical == "core_scale" and fixed[canonical] <= 0:
                    raise ValueError("fixed core_scale must be > 0")
                if canonical == "gap_m" and fixed[canonical] < 0:
                    raise ValueError("fixed gap_m must be >= 0")
    # fixed layer_sequence/layers alias
    if "layers" in fixed and "layer_sequence" in fixed and fixed["layers"] != fixed["layer_sequence"]:
        raise ValueError("conflicting fixed values for layers and layer_sequence")
    if "layers" in fixed and "layer_sequence" not in fixed:
        fixed["layer_sequence"] = fixed.pop("layers")
    return fixed


def _encode_value(value: Any, spec: Mapping[str, Any]) -> float:
    if spec["type"] == "continuous":
        lo, hi = float(spec["lower"]), float(spec["upper"])
        return min(1.0, max(0.0, (float(value) - lo) / (hi - lo)))
    vals = _normalize_values(spec)
    if spec["type"] == "categorical":
        return vals.index(value) / (len(vals) - 1) if len(vals) > 1 else 0.0
    v = float(value)
    best_i = min(range(len(vals)), key=lambda i: abs(float(vals[i]) - v))
    return best_i / (len(vals) - 1) if len(vals) > 1 else 0.0


def _decode_gene(gene: float, spec: Mapping[str, Any]) -> Any:
    g = min(1.0, max(0.0, float(gene)))
    if spec["type"] == "continuous":
        return float(spec["lower"]) + g * (float(spec["upper"]) - float(spec["lower"]))
    vals = _normalize_values(spec)
    if len(vals) == 1:
        return vals[0]
    idx = int(round(g * (len(vals) - 1)))
    idx = min(len(vals) - 1, max(0, idx))
    value = vals[idx]
    return int(value) if spec["type"] == "integer" else value


# ===========================================================================
# Project mutation / repair / context
# ===========================================================================


def _extract_core_context(project: Mapping[str, Any], winding: Mapping[str, Any]) -> dict[str, Any]:
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    ae0 = _num(core.get("ae_m2"))
    le0 = _num(core.get("le_m"))
    ve0 = _num(core.get("ve_m3"))
    aw0 = _num(core.get("aw_m2", core.get("window_area_m2")))
    mlt0 = _num(winding.get("mean_turn_length_m"))
    return {"ae0": ae0, "le0": le0, "ve0": ve0, "aw0": aw0, "mlt0": mlt0}


def _effective_core_scale(values: Mapping[str, Any], ctx: Mapping[str, Any]) -> float:
    if "core_scale" in values:
        return float(values["core_scale"])
    if "ae_m2" in values and ctx.get("ae0"):
        ae0 = float(ctx["ae0"])
        val = float(values["ae_m2"])
        if val > 0 and ae0 > 0:
            return math.sqrt(val / ae0)
    return 1.0


def _repair_values(
    values: dict[str, Any],
    specs: Mapping[str, Mapping[str, Any]],
    fixed: Mapping[str, Any],
    ctx: Mapping[str, Any],
    options: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Deterministic legality repair before evaluation (turns ratio, window fit)."""
    out = dict(values)
    repairs: list[dict[str, Any]] = []
    ratio_target = ctx.get("turns_ratio_target")
    if (
        ratio_target
        and "secondary_turns" in out
        and "primary_turns" in out
        and "primary_turns" not in fixed
        and "secondary_turns" not in fixed
    ):
        sec = out["secondary_turns"]
        desired = float(ratio_target) * float(sec)
        if abs(desired - round(desired)) < 1e-9:
            desired_i = int(round(desired))
            if abs(float(out["primary_turns"]) - desired_i) > 1e-12:
                allowed = None
                spec = specs.get("primary_turns")
                if spec and spec.get("values"):
                    allowed = spec["values"]
                if desired_i >= 1 and (allowed is None or any(int(x) == desired_i for x in allowed)):
                    old = out["primary_turns"]
                    out["primary_turns"] = desired_i
                    repairs.append(
                        {
                            "variable": "primary_turns",
                            "from": old,
                            "to": desired_i,
                            "reason": f"repair turns ratio to nominal {ratio_target:g} x secondary_turns",
                        }
                    )
    fill = _num(options.get("window_fill_factor"))
    if fill is None:
        fill = 0.8
    if (
        fill > 0
        and ctx.get("aw0")
        and "foil_width_m" in out
        and "foil_width_m" not in fixed
    ):
        s_eff = _effective_core_scale(out, ctx)
        max_w = float(fill) * math.sqrt(float(ctx["aw0"])) * s_eff
        cur = float(out["foil_width_m"])
        if cur > max_w * (1.0 + 1e-12):
            spec = specs.get("foil_width_m")
            lo = float(spec["lower"]) if spec and spec.get("type") == "continuous" else max_w
            new_w = max(lo, max_w)
            if new_w < cur:
                out["foil_width_m"] = new_w
                repairs.append(
                    {
                        "variable": "foil_width_m",
                        "from": cur,
                        "to": new_w,
                        "reason": (
                            f"clamp foil width to square-window fit limit {fill:g}*sqrt(Aw0)*s={max_w:.6g} m "
                            "(explicit geometric-similarity assumption)"
                        ),
                    }
                )
    return out, repairs


def _apply_values_to_project(
    project: Mapping[str, Any],
    values: Mapping[str, Any],
    ctx: Mapping[str, Any],
    spec_names: Iterable[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return modified project and application metadata."""
    p = copy.deepcopy(dict(project))
    core = p.setdefault("core", {})
    winding = p.setdefault("winding", {})
    vias = p.setdefault("vias", {})
    meta: dict[str, Any] = {"repairs_applied": [], "scaling_applied": False}
    names = set(spec_names)

    # --- core geometric similarity scaling ---
    s_eff = 1.0
    scale_applied = False
    if "core_scale" in values and "core_scale" in names:
        s_eff = float(values["core_scale"])
        scale_applied = True
    elif "ae_m2" in values and "ae_m2" in names:
        ae_new = float(values["ae_m2"])
        ae0 = ctx.get("ae0")
        if ae_new <= 0 or not ae0:
            raise ValueError("ae_m2 variable requires a positive baseline core.ae_m2")
        s_eff = math.sqrt(ae_new / float(ae0))
        scale_applied = True
    if scale_applied:
        s2 = s_eff * s_eff
        s3 = s2 * s_eff
        if ctx.get("ae0") is not None:
            core["ae_m2"] = float(ctx["ae0"]) * s2
        if ctx.get("le0") is not None:
            core["le_m"] = float(ctx["le0"]) * s_eff
        if ctx.get("ve0") is not None:
            core["ve_m3"] = float(ctx["ve0"]) * s3
        elif core.get("ae_m2") is not None and core.get("le_m") is not None:
            core["ve_m3"] = float(core["ae_m2"]) * float(core["le_m"])
        if ctx.get("aw0") is not None:
            if "window_area_m2" in core:
                core["window_area_m2"] = float(ctx["aw0"]) * s2
            core["aw_m2"] = float(ctx["aw0"]) * s2
        if ctx.get("mlt0") is not None:
            winding["mean_turn_length_m"] = float(ctx["mlt0"]) * s_eff
        meta["scaling_applied"] = True

    if "gap_m" in values and "gap_m" in names:
        core["gap_m"] = float(values["gap_m"])

    # --- winding turns / layer sequence / foil ---
    base_seq = ctx.get("baseline_sequence")
    base_np = ctx.get("baseline_primary_turns")
    base_ns = ctx.get("baseline_secondary_turns")
    seq_final = values.get("layer_sequence", base_seq) if ("layer_sequence" in names or "layer_sequence" in values) else base_seq
    for label in ('primary', 'secondary'):
        key = label + '_turns'
        if key in names:
            winding[key] = winding[key + '_total'] = values[key]
    if seq_final is not None:
        winding['layer_sequence'] = winding['sequence'] = str(seq_final).upper()
    if "foil_thickness_m" in values and "foil_thickness_m" in names:
        winding["foil_thickness_m"] = float(values["foil_thickness_m"])
    if "foil_width_m" in values and "foil_width_m" in names:
        winding["foil_width_m"] = float(values["foil_width_m"])

    # --- vias ---
    if "via_count" in values and "via_count" in names:
        vias["count"] = int(round(float(values["via_count"])))
    if "via_type" in values and "via_type" in names:
        vias["type"] = str(values["via_type"])
    if "via_finished_diameter_m" in values and "via_finished_diameter_m" in names:
        vias["finished_diameter_m"] = float(values["via_finished_diameter_m"])

    from .design_state import normalize_project
    for name, field in [('primary_via_count', 'primary_count'), ('via_pitch_m', 'pitch_m'),
                        ('feed_position', 'feed_position'), ('bank_orientation', 'bank_orientation'),
                        ('feed_width_m', 'feed_width_m')]:
        if name in names:
            vias[field] = values[name]
    if 'secondary_termination' in names:
        p.setdefault('terminations', {})['secondary'] = values['secondary_termination']
    meta['s_eff'] = s_eff
    meta['secondary_termination'] = values.get('secondary_termination')
    return normalize_project(p), meta


# ===========================================================================
# Inline fast L0 evaluator (consistent with design_theory / via_designer formulas)
# ===========================================================================


def _dowell_foil_factor_inline(thickness_m: float, frequency_hz: float, m_layers: int, rho_ohm_m: float) -> float:
    if not (thickness_m > 0 and frequency_hz > 0 and rho_ohm_m > 0 and m_layers >= 1):
        raise ValueError("invalid Dowell inputs")
    delta_skin = math.sqrt(rho_ohm_m / (math.pi * frequency_hz * MU0))
    d = thickness_m / delta_skin
    if d < 1e-4:
        return 1.0
    if d > 20.0:
        return d * (1.0 + (2.0 / 3.0) * (m_layers * m_layers - 1))
    t1 = (math.sinh(2 * d) + math.sin(2 * d)) / (math.cosh(2 * d) - math.cos(2 * d))
    t2 = (math.sinh(d) - math.sin(d)) / (math.cosh(d) + math.cos(d))
    fr = d * (t1 + (2.0 / 3.0) * (m_layers * m_layers - 1) * t2)
    return max(1.0, fr)


def _compute_l0_fast(project: Mapping[str, Any], options: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Inline L0 fast physics consistent with design_theory/via_designer formulas.

    Returns a dict with values and ``missing`` notes.  No external module, solver
    or network is touched.  Copper loss uses the classical Dowell foil factor;
    core loss is only computed when explicit SI Steinmetz (k, alpha, beta) is
    present in the project.  Termination loss and thermal are not modelled.
    """
    options = options or {}
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    winding = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    vias = project.get("vias") if isinstance(project.get("vias"), Mapping) else {}
    out: dict[str, Any] = {"missing": [], "warnings": []}

    freq = _first_num(project, ("frequency_hz", "switching_frequency_hz", "f_hz", "fs_hz"))
    vin = _num(project.get("input_voltage_v"))
    vout = _num(project.get("output_voltage_v"))
    pout = _num(project.get("output_power_w"))
    eta = _first_num(project, ("efficiency_target", "efficiency"))
    if eta is not None and eta > 1.0:
        eta = eta / 100.0
    if freq is None:
        raise ValueError("project.frequency_hz is required")
    if vin is None:
        raise ValueError("project.input_voltage_v is required")
    vpri = _first_num(project, ("primary_voltage_amplitude_v", "vpri_pk_v"))
    if vpri is None:
        bridge = str(project.get("llc_bridge") or project.get("bridge") or "").strip().lower()
        topology = str(project.get("topology") or "").strip().upper()
        vpri = vin / 2.0 if (topology == "LLC" and bridge == "half") else vin

    ae = _num(core.get("ae_m2"))
    le = _num(core.get("le_m"))
    ve = _num(core.get("ve_m3"))
    if ve is None and ae is not None and le is not None:
        ve = ae * le
    aw = _num(core.get("aw_m2", core.get("window_area_m2")))
    mu_r = _num(core.get("mu_r"))
    gap = _num(core.get("gap_m"))
    al_h = _num(core.get("al_nh"))
    if al_h is not None:
        # design_theory: al_nh is in H/turn^2 via _scaled_num? check: core.al_nh -> AL in H (nH scaling)
        al_h = al_h * 1e-9 if al_h > 1e-3 else al_h

    n_p = _num(winding.get("primary_turns", winding.get("primary_turns_total")))
    n_s = _num(winding.get("secondary_turns", winding.get("secondary_turns_total")))
    layers = _num(winding.get("layers", winding.get("layer_count")))
    seq = winding.get("layer_sequence", winding.get("sequence"))
    if layers is None and isinstance(seq, str) and seq:
        layers = float(len(seq))
    mlt = _num(winding.get("mean_turn_length_m"))
    t_foil = _num(winding.get("foil_thickness_m"))
    w_foil = _num(winding.get("foil_width_m"))
    sigma = _num(winding.get("sigma_s_m"))
    p_p = _num(winding.get("parallel_primary")) or 1.0
    p_s = _num(winding.get("parallel_secondary")) or 1.0
    ip_rms = _num(winding.get("primary_current_rms_a"))
    is_rms = _num(winding.get("secondary_current_rms_a"))
    if ip_rms is None and pout is not None and eta and vin:
        ip_rms = pout / (eta * vin)
    if is_rms is None and pout is not None and vout:
        is_rms = pout / vout
    temp_c = _first_num(project, ("winding_temp_c", "copper_temp_c", "max_temp_c"))
    if sigma is not None and sigma > 0:
        rho = 1.0 / sigma
        rho_source = "1 / project.winding.sigma_s_m (assumed at operating temperature, no temperature correction)"
    else:
        t_use = temp_c if temp_c is not None else 100.0
        rho = RHO_CU_20 * (1.0 + ALPHA_CU_20 * (t_use - 20.0))
        rho_source = f"annealed copper rho20*(1+alpha*(T-20)) at T={t_use} C (explicit assumption)"
    out["rho_ohm_m"] = rho
    out["rho_source"] = rho_source
    out["frequency_hz"] = freq
    out["vpri_amplitude_v"] = vpri

    # flux density / Lm / turns ratio
    if n_p and ae and n_p > 0 and ae > 0:
        bpk = vpri / (4.0 * freq * n_p * ae)
        out["b_pk_t"] = bpk
        out["delta_b_t"] = 2.0 * bpk
    else:
        out["b_pk_t"] = None
        out["missing"].append("B_pk inputs (core.ae_m2/primary_turns)")
    if n_p and n_s:
        out["turns_ratio"] = n_p / n_s
    else:
        out["turns_ratio"] = None
    lm: float | None = None
    if n_p is not None:
        if al_h is not None:
            lm = al_h * n_p * n_p
        elif ae and gap is not None and gap > 0:
            if le is not None and mu_r is not None:
                lm = (n_p * n_p) / (le / (MU0 * mu_r * ae) + gap / (MU0 * ae))
            else:
                lm = MU0 * n_p * n_p * ae / gap
        elif ae and le and mu_r:
            lm = MU0 * mu_r * n_p * n_p * ae / le
    out["lm_h"] = lm
    out["gap_m"] = gap
    target_lm = _target_lm_h(project, options)
    gap_req = None
    if target_lm and ae and n_p and le is not None and mu_r is not None:
        lg = MU0 * ae * n_p * n_p / target_lm - le / mu_r
        gap_req = lg if lg >= 0 else None
    out["gap_required_m"] = gap_req

    # foil current density / DC resistance / Dowell
    jp_amm2: float | None = None
    js_amm2: float | None = None
    p_cu_dc: float | None = None
    f_r: float | None = None
    p_cu: float | None = None
    if t_foil and w_foil and t_foil > 0 and w_foil > 0:
        area_single = w_foil * t_foil
        if ip_rms is not None:
            jp_amm2 = ip_rms / (area_single * p_p) / 1e6
        if is_rms is not None:
            js_amm2 = is_rms / (area_single * p_s) / 1e6
        if mlt and n_p and n_s and ip_rms is not None and is_rms is not None:
            rdc_p = rho * (mlt * n_p) / (area_single * p_p)
            rdc_s = rho * (mlt * n_s) / (area_single * p_s)
            p_cu_dc = ip_rms * ip_rms * rdc_p + is_rms * is_rms * rdc_s
            out["r_dc_primary_ohm"] = rdc_p
            out["r_dc_secondary_ohm"] = rdc_s
            if layers and layers >= 1:
                m_layers = int(round(layers))
                f_r = _dowell_foil_factor_inline(t_foil, freq, m_layers, rho)
                p_cu = p_cu_dc * f_r
    out["j_foil_primary_a_mm2"] = jp_amm2
    out["j_foil_secondary_a_mm2"] = js_amm2
    out["j_foil_max_a_mm2"] = max([v for v in (jp_amm2, js_amm2) if v is not None]) if (jp_amm2 is not None or js_amm2 is not None) else None
    out["p_cu_dc_w"] = p_cu_dc
    out["f_r_total"] = f_r
    out["p_cu_w"] = p_cu
    out["copper_model_method"] = "L0_inline_dowell_classical"
    out["layer_count"] = int(round(layers)) if layers else None

    # winding copper volume [m^3]
    copper_vol = None
    if mlt and t_foil and w_foil and n_p and n_s:
        copper_vol = mlt * n_p * w_foil * t_foil * p_p + mlt * n_s * w_foil * t_foil * p_s
    out["winding_copper_volume_m3"] = copper_vol

    # inline winding consistency checks
    w_fails: list[str] = []
    if not (n_p and n_s and n_p >= 1 and n_s >= 1 and abs(n_p - round(n_p)) < 1e-9 and abs(n_s - round(n_s)) < 1e-9):
        w_fails.append("turns must be positive integers")
    if isinstance(seq, str) and seq:
        npl = seq.upper().count("P")
        nsl = seq.upper().count("S")
        p_conn = str(winding.get("primary_series_parallel", "series")).lower()
        s_conn = str(winding.get("secondary_series_parallel", "parallel")).lower()
        if npl <= 0 or nsl <= 0:
            w_fails.append("layer_sequence must contain both P and S layers")
        elif n_p and n_s:
            p_tpl = n_p / npl if p_conn != "parallel" else n_p
            s_tpl = n_s if s_conn == "parallel" else n_s / nsl
            if abs(p_tpl - round(p_tpl)) > 1e-9 or abs(s_tpl - round(s_tpl)) > 1e-9:
                w_fails.append("fractional turns per layer (inconsistent turns/layer_sequence)")
    out["winding_checks_failed"] = w_fails

    # core loss (explicit SI Steinmetz only)
    stz = core.get("steinmetz") or core.get("steinmetz_parameters") or project.get("steinmetz")
    p_core = None
    core_status = "N/A"
    core_reason = "no in-domain core-loss record / explicit Steinmetz coefficients"
    if isinstance(stz, Mapping):
        k = _num(stz.get("k", stz.get("steinmetz_k")))
        alpha = _num(stz.get("alpha", stz.get("steinmetz_alpha")))
        beta = _num(stz.get("beta", stz.get("steinmetz_beta")))
        if k and alpha and beta and ve and out.get("b_pk_t") is not None:
            pv = k * (freq ** alpha) * (out["b_pk_t"] ** beta)
            p_core = pv * ve
            core_status = "COMPUTED_EXPLICIT_STEINMETZ"
            core_reason = "P_v = k f^alpha B^beta using explicit project Steinmetz coefficients"
            out["p_core_density_w_m3"] = pv
    out["p_core_w"] = p_core
    out["core_loss_status"] = core_status
    out["core_loss_reason"] = core_reason

    # inline via model (R, loss, J) — same formula as via_designer/analytical.conductor
    via: dict[str, Any] = {"available": False}
    count = _num(vias.get("count"))
    vtype = str(vias.get("type", "through")).strip().lower()
    d_fin = _num(vias.get("finished_diameter_m"))
    plating = _num(vias.get("plating_m"))
    vlen = _num(vias.get("length_m"))
    if count and d_fin and plating and vlen and is_rms is not None:
        sigma_v = _num(vias.get("sigma_s_m")) or sigma
        if sigma_v and sigma_v > 0:
            v_temp = _first_num(vias, ("temperature_c",)) if "temperature_c" in vias else temp_c
            v_temp_use = v_temp if v_temp is not None else 100.0
            rho20_v = 1.0 / sigma_v
            rho_t = rho20_v * (1.0 + ALPHA_CU_20 * (v_temp_use - 20.0))
            a_barrel = math.pi * plating * (d_fin + plating)
            r_single = rho_t * vlen / a_barrel
            r_group = r_single / count
            p_via = is_rms * is_rms * r_group
            j_via = (is_rms / count) / a_barrel / 1e6
            via = {
                "available": True,
                "count": int(round(count)),
                "type": vtype,
                "loss_w": p_via,
                "j_mean_a_mm2": j_via,
                "r_single_ohm": r_single,
                "r_group_ohm": r_group,
                "barrel_area_m2": a_barrel,
                "effective_area_mm2": None,
                "copper_volume_m3": a_barrel * vlen * count,
                "drc_status": "UNVERIFIED",
                "layer_span_status": "PASS" if vtype in ("through", "plated_through_hole", "plated_through") else "FAIL",
                "reasons": [] if vtype in ("through", "plated_through_hole", "plated_through") else [f"via_type {vtype!r} not validated in inline L0"],
                "source": "inline_l0",
            }
            if via["layer_span_status"] == "FAIL":
                via["reasons"].append("layer_span_invalid_for_type")
    out["via"] = via
    return out


# ===========================================================================
# Studio-module evaluator + fallback + constraint assembly
# ===========================================================================


def _constraint_definitions(
    project: Mapping[str, Any],
    options: Mapping[str, Any],
    modules: Mapping[str, Any],
    base: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return (definitions list, by_name dict) for hard/informational constraints."""
    cons = project.get("constraints") if isinstance(project.get("constraints"), Mapping) else {}
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    jmax = _num(cons.get("j_max_a_mm2"))
    bmax = _num(cons.get("bmax_t"))
    if bmax is None:
        bmax = _num(core.get("bmax_t"))
    ratio_target = _turns_ratio_target(project, options)
    ratio_tol = _num(options.get("turns_ratio_rel_tol"))
    if ratio_tol is None:
        ratio_tol = 0.01
    target_lm = _target_lm_h(project, options)
    lm_tol = _num(options.get("lm_rel_tol"))
    if lm_tol is None:
        lm_tol = 0.10
    fill = _num(options.get("window_fill_factor"))
    if fill is None:
        fill = 0.8
    thermal_avail = _thermal_inputs_present(project) and modules.get("thermal_coupled") is not None
    dims = _core_dimensions(project)

    defs: list[dict[str, Any]] = []

    def add(
        name: str,
        label: str,
        unit: str,
        operator: str,
        limit: Any,
        limit_source: str,
        ctype: str,
        enabled: bool,
        note: str = "",
        status_override: str | None = None,
    ) -> None:
        status = status_override or ("ENABLED" if enabled else "N/A")
        defs.append(
            {
                "name": name,
                "label": label,
                "unit": unit,
                "operator": operator,
                "limit": limit,
                "limit_source": limit_source,
                "type": ctype,
                "status": status if enabled or status_override else "N/A",
                "note": note,
            }
        )

    add(
        "bmax_t",
        "峰值磁通密度上限",
        "T",
        "<=",
        bmax,
        "project.constraints.bmax_t or project.core.bmax_t",
        "hard",
        bmax is not None and bmax > 0,
        "B_pk = V_pri,pk/(4 f N_p A_e)（对称双极性方波，design_theory/inline L0）",
    )
    add(
        "foil_current_density",
        "铜箔电流密度上限",
        "A/mm^2",
        "<=",
        jmax,
        "project.constraints.j_max_a_mm2",
        "hard",
        jmax is not None and jmax > 0,
        "J = I_rms/(w_f t_f parallel)（design_theory 定义；不含端部/过孔）",
    )
    add(
        "via_current_density",
        "过孔孔壁平均电流密度上限",
        "A/mm^2",
        "<=",
        jmax,
        "project.constraints.j_max_a_mm2",
        "hard",
        jmax is not None and jmax > 0 and bool(project.get("vias")),
        "J_via = (I_via/N_via)/A_barrel；J_max 仅来自项目约束，不是通用标准",
    )
    add(
        "via_geometry",
        "过孔层跨度/类型几何合法性",
        "1",
        "==",
        "PASS",
        "via_designer checks.layer_span / rejection_reasons",
        "hard",
        bool(project.get("vias")),
        "通孔/盲孔/埋孔层跨度合法性与孔径工艺检查",
    )
    add(
        "via_drc",
        "过孔阵列几何 DRC（教学间距规则）",
        "1",
        "==",
        "PASS",
        "via_designer checks.drc (teaching_rules)",
        "hard",
        bool(project.get("vias")) and modules.get("via_designer") is not None,
        "仅孔径/焊盘/反焊盘/间距教学规则；非板厂 DFM 认证",
        status_override="ENABLED" if (project.get("vias") and modules.get("via_designer") is not None) else "UNVERIFIED",
    )
    add(
        "turns_ratio",
        "匝比约束（相对名义匝比）",
        "1",
        "within",
        {
            "target": ratio_target,
            "rel_tol": ratio_tol,
        },
        "options.turns_ratio_target or Vin/Vout",
        "hard",
        ratio_target is not None,
        "|Np/Ns - target|/target <= rel_tol；偏差由 repair 优先修复",
    )
    add(
        "lm_target",
        "励磁电感目标约束",
        "H",
        "within",
        {
            "target": target_lm,
            "rel_tol": lm_tol,
        },
        "project/options target_lm_h",
        "hard",
        target_lm is not None,
        "未提供 target_lm_h 时 N/A，不编造目标电感",
    )
    add(
        "secondary_termination_checks",
        "副边端接方案检查",
        "failures",
        "==",
        0,
        "termination_designer scheme.checks",
        "hard",
        modules.get("termination_designer") is not None and "secondary_termination" in base,
        '所选副边端接必须通过全部硬约束。',
        status_override="ENABLED" if (modules.get("termination_designer") is not None and "secondary_termination" in base) else "UNVERIFIED",
    )
    peak_limit = cons.get('via_peak_j_proxy_limit_a_mm2')
    if peak_limit is not None:
        from .design_state import positive
        peak_limit = positive(peak_limit, 'via_peak_j_proxy_limit_a_mm2')
        add('via_peak_screen', '直流导轨孔壁峰值初筛', 'A/mm²', '<=', peak_limit,
            'project.constraints.via_peak_j_proxy_limit_a_mm2', 'hard', True,
            '仅为直流导轨灵敏度筛选，局部交流峰值待三维复核。')
    add('primary_termination_checks', '原边 C4 换层', 'failures', '==', 0,
        'termination_designer.C4', 'hard', True, '每处孔组和引入铜箔均须通过')
    add('design_consistency', '实际绕组几何与材料口径', 'failures', '==', 0,
        'design_state', 'hard', True, '缺失几何或校验数据时淘汰')
    add(
        "winding_design_checks",
        "绕组设计合法性检查",
        "failures",
        "==",
        0,
        "winding_designer checks / inline L0",
        "hard",
        bool(project.get("winding")),
        "层序/匝数/整数匝/连接/MMF 等 FAIL 检查数必须为 0",
    )
    add(
        "foil_fits_window",
        "铜箔宽度窗口适配（方窗假设）",
        "m",
        "<=",
        "window_fill*sqrt(Aw)*s",
        f"explicit assumption: foil_width_m <= {fill:g}*sqrt(core.aw_m2)",
        "hard",
        fill > 0 and _num(core.get("aw_m2", core.get("window_area_m2"))) is not None and bool(project.get("winding")),
        "显式几何相似假设：窗口为正方形，窗口宽度≈sqrt(Aw)，箔宽不超过填充系数×窗口宽度；越界由 repair 夹紧",
    )
    add(
        "thermal_limit",
        "最高温度约束（环境+Rth 温升）",
        "degC",
        "<=",
        _num(project.get("max_temp_c")),
        "project.max_temp_c",
        "hard",
        thermal_avail,
        "仅当项目提供显式数值热阻/热边界并可用 thermal_coupled 求解时纳入；缺 Rth 则 N/A，不编造温升"
        if not thermal_avail
        else "一维集总热网络 L0（调用方显式 Rth，继承损耗 UNVERIFIED 警告）",
        status_override="ENABLED" if thermal_avail else "N/A",
    )
    footprint_limit = _num(cons.get("max_footprint_m"))
    height_limit = _num(cons.get("max_height_m"))
    dims_available = bool(project.get('winding'))
    winding_dims = project.get('winding') or {}
    height_known = dims.get('height_m') is not None or all(
        _num(winding_dims.get(k)) for k in ('window_height_m', 'yoke_m'))
    add(
        "pcb_footprint",
        "PCB 平面尺寸约束",
        "m",
        "<=",
        footprint_limit,
        "project.constraints.max_footprint_m",
        "hard",
        footprint_limit is not None and dims_available,
        '按实际生成的板宽、板深及显式磁芯外形取最大值。',
        status_override=(
            "ENABLED"
            if (footprint_limit is not None and dims_available)
            else ("UNVERIFIED" if footprint_limit is not None else "N/A")
        ),
    )
    add(
        "pcb_height",
        "PCB 高度约束",
        "m",
        "<=",
        height_limit,
        "project.constraints.max_height_m",
        "hard",
        height_limit is not None and height_known,
        "磁芯外形高度或全窗高加两侧轭厚，缺失时阻止带高度约束的推荐",
        status_override=(
            "ENABLED"
            if (height_limit is not None and height_known)
            else ("UNVERIFIED" if height_limit is not None else "N/A")
        ),
    )
    # Informational constraints (never counted as violation)
    add(
        "leakage_inductance",
        "漏感约束/模型",
        "H",
        "N/A",
        None,
        "no validated leakage model",
        "informational",
        False,
        "L0 无完整绕组/绝缘/气隙边缘场耦合模型，漏感保持 UNVERIFIED，不作为硬约束、不伪造数值",
        status_override="UNVERIFIED",
    )
    add(
        "insulation_validation",
        "绝缘/耐压/爬电/局放",
        "1",
        "N/A",
        None,
        "no insulation model/test data",
        "informational",
        False,
        "缺少介质材料规格、耐压/间隙规则与绝缘试验数据；仅研究筛选，需高压绝缘评审与低能量实验",
        status_override="UNVERIFIED",
    )
    add(
        "manufacturing_dfm",
        "制造/板厂 DFM 与工艺假设",
        "1",
        "N/A",
        None,
        "no fab DFM rules",
        "informational",
        False,
        "过孔 DRC 仅为教学规则；盲/埋孔、铜厚/蚀刻公差、压合次数与板厂能力 UNVERIFIED，需板厂确认",
        status_override="UNVERIFIED",
    )
    add(
        "max_evaluations",
        "最大评估次数",
        "1",
        "<=",
        _num(options.get("max_evaluations")),
        "options.max_evaluations",
        "optimizer",
        True,
        "优化器预算上限；达到后停止并记录 truncated",
        status_override="ENFORCED",
    )
    return defs, {d["name"]: d for d in defs}


def _core_dimensions(project: Mapping[str, Any]) -> dict[str, Any]:
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    return {
        "width_m": _num(core.get("width_m")),
        "depth_m": _num(core.get("depth_m")),
        "height_m": _num(core.get("height_m")),
        "footprint_m2": _num(core.get("footprint_m2")),
    }


def _ck(
    name: str,
    status: str,
    value: Any = None,
    limit: Any = None,
    unit: str = "",
    violation: float = 0.0,
    detail: str = "",
    source: str = "",
) -> dict[str, Any]:
    return {
        "name": name,
        "status": status,
        "value": _clean_float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value,
        "limit": _jsonable(limit),
        "unit": unit,
        "violation": _clean_float(violation) or 0.0,
        "normalized_violation": _clean_float(violation) or 0.0,
        "detail": detail,
        "source": source,
    }


def _rel_excess(value: float, limit: float) -> float:
    if limit is None or limit <= 0 or not math.isfinite(limit):
        return 0.0
    return max(0.0, (float(value) - float(limit)) / float(limit))


def _band_excess(value: float, target: float, rel_tol: float) -> float:
    dev = abs(float(value) - float(target))
    tol_abs = abs(float(target)) * float(rel_tol)
    if rel_tol <= 0:
        return dev / max(abs(target), 1e-300)
    return max(0.0, (dev - tol_abs) / max(tol_abs, 1e-300))


def _compute_cost(
    project: Mapping[str, Any],
    options: Mapping[str, Any],
    metrics: Mapping[str, Any],
    values: Mapping[str, Any],
) -> tuple[float | None, dict[str, Any], str | None]:
    cm = _cost_model(project, options)
    numeric_terms = {
        k: float(v)
        for k, v in cm.items()
        if _is_real(v)
    }
    dict_terms = {k: v for k, v in cm.items() if isinstance(v, Mapping)}
    coeff_keys = {
        "base_cost",
        "core_cost_per_m3",
        "copper_cost_per_m3",
        "copper_cost_per_kg",
        "copper_density_kg_per_m3",
        "via_cost_each",
        "termination_cost_fixed",
        "termination_cost",
    }
    has_coeff = any(k in numeric_terms for k in coeff_keys) or bool(dict_terms.get("secondary_termination_cost_by_scheme"))
    if not has_coeff:
        return None, {"enabled": False, "reason": "no explicit cost coefficients"}, "no explicit cost coefficients in project.cost_model/project.cost/options.cost_model"
    volume = _num(metrics.get("volume_m3"))
    copper_vol = _num(metrics.get("copper_volume_m3"))
    via_count = _num(metrics.get('total_vias', metrics.get('via_count')))
    scheme = values.get("secondary_termination")
    terms: list[dict[str, Any]] = []
    total = 0.0
    missing_terms: list[str] = []

    def add_term(label: str, coefficient: float, quantity: float | None, quantity_name: str) -> None:
        nonlocal total
        if quantity is None:
            missing_terms.append(f"{label}: missing {quantity_name}")
            return
        value = float(coefficient) * float(quantity)
        total += value
        terms.append({"label": label, "coefficient": float(coefficient), "quantity": float(quantity), "quantity_unit": quantity_name, "cost": value})

    if "base_cost" in numeric_terms:
        v = numeric_terms["base_cost"]
        total += v
        terms.append({"label": "base_cost", "coefficient": 1.0, "quantity": 1.0, "cost": v})
    if "core_cost_per_m3" in numeric_terms:
        add_term("core_cost_per_m3", numeric_terms["core_cost_per_m3"], volume, "m^3")
    copper_cost = numeric_terms.get("copper_cost_per_m3")
    if copper_cost is None and "copper_cost_per_kg" in numeric_terms:
        dens = numeric_terms.get("copper_density_kg_per_m3")
        if dens and dens > 0:
            copper_cost = numeric_terms["copper_cost_per_kg"] * dens
        else:
            missing_terms.append("copper_cost_per_kg requires explicit copper_density_kg_per_m3")
    if copper_cost is not None:
        add_term("copper_cost", copper_cost, copper_vol, "m^3")
    if "via_cost_each" in numeric_terms:
        add_term("via_cost_each", numeric_terms["via_cost_each"], via_count, "count")
    if "termination_cost_fixed" in numeric_terms:
        v = numeric_terms["termination_cost_fixed"]
        total += v
        terms.append({"label": "termination_cost_fixed", "cost": v})
    elif "termination_cost" in numeric_terms and not isinstance(cm.get("termination_cost"), Mapping):
        v = numeric_terms["termination_cost"]
        total += v
        terms.append({"label": "termination_cost", "cost": v})
    by_scheme = dict_terms.get("secondary_termination_cost_by_scheme")
    if isinstance(by_scheme, Mapping) and scheme is not None:
        if scheme in by_scheme and _is_real(by_scheme[scheme]):
            v = float(by_scheme[scheme])
            total += v
            terms.append({"label": f"secondary_termination[{scheme}]", "cost": v})
        else:
            missing_terms.append(f"secondary_termination_cost_by_scheme missing scheme {scheme!r}")
    if missing_terms:
        # still return cost but warn: partial cost model must be explicit
        return total, {"enabled": True, "terms": terms, "currency": cm.get("currency", "unspecified"), "missing_terms": missing_terms}, "; ".join(missing_terms)
    return total, {"enabled": True, "terms": terms, "currency": cm.get("currency", "unspecified"), "missing_terms": []}, None


def _evaluate_candidate_impl(
    project: Mapping[str, Any],
    values: Mapping[str, Any],
    ctx: dict[str, Any],
    options: Mapping[str, Any],
    modules: Mapping[str, Any],
    cdefs: Mapping[str, Mapping[str, Any]],
    force_fast: bool,
) -> dict[str, Any]:
    """Evaluate one (already repaired) variable assignment.  Never calls a solver."""
    warnings: list[str] = []
    assumptions: list[str] = []
    metric_sources: dict[str, str] = {}
    from .design_state import resolve_design, via_screen, winding_loss
    try:
        pmod, meta = _apply_values_to_project(project, values, ctx, values.keys())
        design = resolve_design(pmod)
    except ValueError as exc:
        reason = str(exc)
        check = 'via_drc' if 'antipad_web' in reason else 'design_consistency'
        if 'cannot be split' in reason:
            check = 'turns_ratio_and_layer_split'
        rejected = _failed_eval_record(exc)
        rejected.update(evaluation_status='REJECTED_GEOMETRY', error=None, evaluator='PCB_GEOMETRY',
                        warnings=[reason], constraints=[_ck(check, 'FAIL', None, 'PASS', '', 1., reason, 'pcb_geometry')])
        return rejected
    pmod = design['project']
    rails = via_screen(design)
    if design['adjusted_width']:
        warnings.append('已按窗口适配，全部筛选使用各层成形宽度。')
    # names that are actually varied/fixed for this evaluation: all provided values
    s_eff = float(meta.get("s_eff", 1.0))
    chosen_term = values.get("secondary_termination", ctx.get("baseline_termination"))
    use_studio = not force_fast
    studio_used = False
    fallback_used = False

    l0 = _compute_l0_fast(pmod, options)

    # ---------------------------------------------------------------- metrics
    physics_source = "L0_FAST_EVALUATOR"
    b_pk = l0.get("b_pk_t")
    delta_b = l0.get("delta_b_t")
    turns_ratio = l0.get("turns_ratio")
    lm_h = l0.get("lm_h")
    gap_required = l0.get("gap_required_m")
    jp_amm2 = l0.get("j_foil_primary_a_mm2")
    js_amm2 = l0.get("j_foil_secondary_a_mm2")
    dt_summary: dict[str, Any] = {}
    if use_studio and modules.get("design_theory") is not None:
        try:
            dt = modules["design_theory"].calculate_all(pmod, design=design)
            dt_summary = dt.get("summary", {}) if isinstance(dt, Mapping) else {}
            if _num(dt_summary.get("b_pk_t")) is not None:
                b_pk = float(dt_summary["b_pk_t"])
                delta_b = _num(dt_summary.get("delta_b_t"))
                physics_source = "design_theory"
                studio_used = True
            if _num(dt_summary.get("turns_ratio")) is not None:
                turns_ratio = float(dt_summary["turns_ratio"])
            if _num(dt_summary.get("lm_h")) is not None:
                lm_h = float(dt_summary["lm_h"])
            if dt_summary.get("gap_required_m") is not None:
                gap_required = _num(dt_summary.get("gap_required_m"))
            if _num(dt_summary.get("j_cu_primary_a_per_m2")) is not None:
                jp_amm2 = float(dt_summary["j_cu_primary_a_per_m2"]) / 1e6
            if _num(dt_summary.get("j_cu_secondary_a_per_m2")) is not None:
                js_amm2 = float(dt_summary["j_cu_secondary_a_per_m2"]) / 1e6
        except Exception as exc:
            fallback_used = True
            warnings.append(f"design_theory failed ({type(exc).__name__}: {exc}); using inline L0 physics")
    elif use_studio:
        fallback_used = True
        if modules.get("design_theory__error"):
            warnings.append(f"design_theory unavailable ({modules['design_theory__error']}); using inline L0 physics")
    metric_sources["core_physics"] = physics_source

    # ------------------------------------------------------------- winding checks
    winding_fails: list[str] = list(l0.get("winding_checks_failed") or [])
    winding_status = "L0_INLINE_CHECK"
    winding_source = "L0_FAST_EVALUATOR"
    mmf_max = None
    if use_studio and modules.get("winding_designer") is not None:
        try:
            wr = modules["winding_designer"].design_winding(pmod, {})
            checks = wr.get("checks", []) if isinstance(wr, Mapping) else []
            winding_fails = [str(c.get("name", c.get("id", "check"))) for c in checks if c.get("status") == "FAIL"]
            winding_status = str(wr.get("status", "UNKNOWN"))
            mmf = wr.get("mmf", {}) if isinstance(wr.get("mmf"), Mapping) else {}
            mmf_max = _num(mmf.get("max_mmf_turns"))
            winding_source = "winding_designer"
            studio_used = True
        except Exception as exc:
            fallback_used = True
            warnings.append(f"winding_designer failed ({type(exc).__name__}: {exc}); using inline winding checks")
    elif use_studio:
        fallback_used = True
    metric_sources["winding"] = winding_source

    # ---------------------------------------------------------------- via metrics
    via_source = "L0_FAST_EVALUATOR"
    via_loss = l0["via"].get("loss_w") if l0["via"].get("available") else None
    via_j = l0["via"].get("j_mean_a_mm2") if l0["via"].get("available") else None
    via_area = None
    via_copper_vol = l0["via"].get("copper_volume_m3") if l0["via"].get("available") else None
    via_feasible: bool | None = None if l0["via"].get("available") else None
    via_reasons: list[str] = list(l0["via"].get("reasons") or [])
    via_drc_status = "UNVERIFIED"
    via_span_status = l0["via"].get("layer_span_status", "UNVERIFIED")
    via_count_eff = l0["via"].get("count")
    via_j_limit = _num((project.get("constraints") or {}).get("j_max_a_mm2")) if isinstance(project.get("constraints"), Mapping) else None
    if modules.get('via_designer') is not None and l0['via'].get('available'):
        try:
            is_rms_v = _num(pmod.get("winding", {}).get("secondary_current_rms_a"))
            if is_rms_v is None:
                is_rms_v = _num(pmod.get("output_power_w")) / _num(pmod.get("output_voltage_v")) if _num(pmod.get("output_voltage_v")) else None
            vopts: dict[str, Any] = {"search": False, "include_evidence": False}
            if is_rms_v is not None:
                vopts["current_a"] = float(is_rms_v)
            vr = modules["via_designer"].design_vias(pmod, vopts)
            cands = vr.get("candidates", []) if isinstance(vr, Mapping) else []
            cand = cands[0] if cands else None
            if cand is None:
                raise ValueError("via_designer returned no candidate")
            via_loss = _num(cand.get("loss_total_dc_w"))
            if via_loss is None:
                via_loss = _num(cand.get("loss_barrel_dc_w"))
            via_j = _num(cand.get("j_mean_a_mm2"))
            via_area = _num(cand.get("effective_area_mm2"))
            via_copper_vol = _num(cand.get("copper_volume_group_m3")) or via_copper_vol
            via_feasible = bool(cand.get("feasible"))
            via_reasons = list(cand.get("rejection_reasons") or [])
            checks = cand.get("checks", {}) if isinstance(cand.get("checks"), Mapping) else {}
            via_drc_status = str((checks.get("drc") or {}).get("status", "UNKNOWN"))
            via_span_status = str((checks.get("layer_span") or {}).get("status", "UNKNOWN"))
            if _num(cand.get("j_limit_a_mm2")) is not None:
                via_j_limit = float(cand["j_limit_a_mm2"])
            via_count_eff = _num(cand.get("count")) or via_count_eff
            via_source = "via_designer"
            studio_used = True
        except Exception as exc:
            fallback_used = True
            via_area = None
            warnings.append(f"via_designer failed ({type(exc).__name__}: {exc}); using inline L0 via model")
    elif use_studio and l0["via"].get("available"):
        fallback_used = True
    metric_sources["via"] = via_source

    # ------------------------------------------------------------- termination
    term_available = False
    term_sec_loss = None
    term_pri_loss = None
    term_fail_count: int | None = None
    term_occupied_area = None
    term_status = "N/A"
    term_source = "N/A"
    term_primary_id = None
    term_primary_fail_checks: list[str] = []
    if modules.get('termination_designer') is not None:
        try:
            tr = modules['termination_designer'].design_terminations(pmod, {}, design=design)
            schemes = tr.get("schemes", []) if isinstance(tr, Mapping) else []
            by_id = {s.get("id"): s for s in schemes}
            chosen = by_id.get(chosen_term) if chosen_term is not None else None
            if chosen is None and chosen_term is None:
                sel_id = tr.get("selected", {}).get("secondary")
                chosen = by_id.get(sel_id)
            if chosen is None:
                raise ValueError(f"termination scheme {chosen_term!r} not found in termination_designer schemes {sorted(by_id)}")
            sec_checks = chosen.get("checks", []) or []
            term_fail_count = sum(1 for c in sec_checks if c.get("status") == "FAIL")
            loss = chosen.get("loss", {}) if isinstance(chosen.get("loss"), Mapping) else {}
            term_sec_loss = _num(loss.get("p_dc_w"))
            term_occupied_area = _num((chosen.get("area") or {}).get("occupied_area_m2"))
            term_status = str(chosen.get("status", "UNKNOWN"))
            pri_id = tr.get("selected", {}).get("primary")
            pri = by_id.get(pri_id)
            if pri is not None:
                term_primary_id = pri_id
                ploss = pri.get("loss", {}) if isinstance(pri.get("loss"), Mapping) else {}
                term_pri_loss = _num(ploss.get("p_dc_two_transitions_w"))
                if term_pri_loss is None:
                    term_pri_loss = _num(ploss.get("p_dc_w"))
                if term_pri_loss is not None and term_pri_loss == _num(ploss.get("p_dc_w")):
                    # one-transition value only -> two transitions explicit 2x (C4 formula)
                    term_pri_loss = 2.0 * term_pri_loss
                term_primary_fail_checks = [str(c.get("name", "check")) for c in (pri.get("checks", []) or []) if c.get("status") == "FAIL"]
            term_available = True
            term_source = "termination_designer"
            studio_used = True
        except Exception as exc:
            fallback_used = True
            term_available = False
            term_fail_count = None
            warnings.append(f"termination_designer failed ({type(exc).__name__}: {exc}); termination loss/checks N/A")
    elif use_studio:
        fallback_used = True
    metric_sources["termination"] = term_source
    term_loss = None
    if term_available:
        parts = [v for v in (term_sec_loss, term_pri_loss) if v is not None]
        if parts:
            term_loss = sum(parts)

    # ------------------------------------------------------------------- losses
    loss_source = "L0_FAST_EVALUATOR"
    loss_available = False
    p_cu_w = l0.get("p_cu_w")
    p_cu_dc_w = l0.get("p_cu_dc_w")
    f_r_total = l0.get("f_r_total")
    copper_model_method = l0.get("copper_model_method")
    p_core_w = l0.get("p_core_w")
    core_loss_status = l0.get("core_loss_status", "N/A")
    core_loss_reason = l0.get("core_loss_reason", "")
    core_loss_record_id = None
    core_loss_warnings: list[str] = []
    loss_result: dict[str, Any] | None = None
    loss_extra_warnings: list[str] = []
    if use_studio and modules.get("loss_analyzer") is not None:
        try:
            operating: dict[str, Any] = {}
            if b_pk is not None:
                operating["b_pk_t"] = float(b_pk)
            allow_extrap = bool(options.get("core_loss_allow_extrapolation", options.get("allow_core_loss_extrapolation", False)))
            record_id = options.get("core_loss_record_id", options.get("steinmetz_record_id"))
            if allow_extrap:
                operating["allow_extrapolation"] = True
                if record_id is not None:
                    operating["record_id"] = str(record_id)
            lr = modules['loss_analyzer'].analyze_losses(pmod, operating, design=design)
            loss_result = lr
            summary = lr.get("summary", {}) if isinstance(lr, Mapping) else {}
            p_cu_lr = _num(summary.get("p_cu_w"))
            if p_cu_lr is None:
                p_cu_lr = _num(summary.get("p_cu_total_w"))
            if p_cu_lr is not None:
                p_cu_w = p_cu_lr
                p_cu_dc_w = _num(summary.get("p_dc_total_w")) or p_cu_dc_w
                f_r_total = _num(summary.get("f_r_total")) or f_r_total
                copper_model_method = summary.get("copper_model_method") or copper_model_method
                loss_available = True
                loss_source = "loss_analyzer"
                studio_used = True
            core = lr.get("core", {}) if isinstance(lr, Mapping) else {}
            pc = _num(core.get("p_core_w"))
            cst = str(core.get("status", "UNVERIFIED"))
            if pc is not None and cst.upper() not in ("UNVERIFIED", "MISSING", "N/A", "FAILED"):
                p_core_w = pc
                core_loss_status = cst
                core_loss_record_id = core.get("record_id")
                core_loss_reason = (
                    f"core loss computed by loss_analyzer ({cst}, record={core_loss_record_id}); "
                    "Steinmetz empirical model"
                )
                core_loss_warnings = [str(x) for x in (core.get("warnings") or [])][:4]
            else:
                p_core_w = None
                core_loss_status = cst if cst else "UNVERIFIED"
                reasons = core.get("reasons") or core.get("missing") or []
                core_loss_reason = "; ".join(str(r) for r in reasons)[:500] or "core loss UNVERIFIED by loss_analyzer"
            loss_extra_warnings = [str(x) for x in (lr.get("warnings") or [])][:4]
        except Exception as exc:
            fallback_used = True
            loss_source = "L0_FAST_EVALUATOR"
            loss_result = None
            warnings.append(f"loss_analyzer failed ({type(exc).__name__}: {exc}); using inline L0 loss")
    elif use_studio:
        fallback_used = True
    metric_sources["losses"] = loss_source
    if p_core_w is not None and ("EXTRAPOLATION" in str(core_loss_status).upper()):
        metric_sources["core_loss"] = f"loss_analyzer:{core_loss_status}"
    elif p_core_w is not None:
        metric_sources["core_loss"] = loss_source
    else:
        metric_sources["core_loss"] = "N/A"

    vias = pmod['vias']
    geometry = design['geometry']
    jp_amm2, js_amm2 = (max(a['j_a_mm2'] for a in design['layers'] if a['side'] == side) for side in 'PS')
    via_j = rails['secondary']['mean_j_a_mm2']
    via_loss = 2 * rails['secondary']['p_uniform_w']
    vr_peak = max(g['peak_to_mean'] for g in rails.values())
    n_primary = vias['primary_count']
    terminal = None
    n_groups = 2
    if design.get('layout'):
        from .design_state import routed_losses
        terminal = (loss_result or {}).get('summary', {}).get('terminal') or routed_losses(design)
        n_groups = terminal['primary_groups']
        term_sec_loss, term_pri_loss = terminal['p_term_secondary_w'], terminal['p_term_primary_w']
        term_loss, via_loss = terminal['p_term_w'], terminal['p_via_w']
        rails = dict(primary=terminal['banks']['C4'], secondary=terminal['banks']['S_OUT'])
        vr_peak = terminal['peak_to_mean']
        metric_sources['termination'] = 'routed leads and L0 DC rails; barrels separately accounted'
    total_vias = vias['count'] + n_groups * n_primary
    via_area = total_vias * (vias['pitch_m'] * 1e3)**2
    via_copper_vol = total_vias * math.pi * vias['plating_m'] * (
        vias['finished_diameter_m'] + vias['plating_m']) * vias['length_m']
    if loss_result is None:
        copper = winding_loss(design)
        p_cu_w, p_cu_dc_w = copper['p_total_w'], copper['p_dc_total_w']
        f_r_total, copper_model_method = copper['f_r_total'], copper['model_method']
        metric_sources['losses'] = 'design_state.winding_loss'
    metric_sources['via_sharing'] = 'L0 resistive rail sensitivity, assumed feed geometry'
    metric_sources['via_area'] = f'allocated pitch cells for {n_groups} primary and 2 secondary banks'
    metric_sources['copper_geometry'] = design['geometry_hash']
    via_loss_val = _clean_float(via_loss)
    term_loss_val = _clean_float(term_loss)
    p_cu_val = _clean_float(p_cu_w)
    p_core_val = _clean_float(p_core_w)
    conduction_parts = [v for v in (p_cu_val, via_loss_val, term_loss_val) if v is not None]
    conduction_loss_w = sum(conduction_parts) if p_cu_val is not None else None
    total_loss_w = (conduction_loss_w + p_core_val) if (conduction_loss_w is not None and p_core_val is not None) else None
    core_loss_available = p_core_val is not None
    core_loss_extrapolated = bool(core_loss_available and "EXTRAPOLATION" in str(core_loss_status).upper())

    # ------------------------------------------------------------------ thermal
    temp_rise = None
    thermal_ambient = None
    thermal_source = "N/A"
    thermal_status = "N/A"
    thermal_hotspot = None
    if use_studio and modules.get("thermal_coupled") is not None and loss_result is not None and _thermal_inputs_present(pmod):
        try:
            thr = modules["thermal_coupled"].analyze_thermal(pmod, {}, loss_result, {})
            nodes = thr.get("nodes", {}) if isinstance(thr, Mapping) else {}
            wn = nodes.get("winding", {}) if isinstance(nodes, Mapping) else {}
            if str(wn.get("status")) == "SOLVED" and _num(wn.get("temperature_rise_k")) is not None:
                temp_rise = float(wn["temperature_rise_k"])
                an = nodes.get("ambient", {}) if isinstance(nodes, Mapping) else {}
                thermal_ambient = _num(an.get("temperature_c"))
                thermal_source = "thermal_coupled"
                thermal_status = str(thr.get("status", "UNVERIFIED"))
                hotspot = thr.get("hotspot", {}) if isinstance(thr.get("hotspot"), Mapping) else {}
                thermal_hotspot = _num(hotspot.get("temperature_c"))
                studio_used = True
            else:
                thermal_status = str(thr.get("status", "UNVERIFIED"))
        except Exception as exc:
            fallback_used = True
            warnings.append(f"thermal_coupled failed ({type(exc).__name__}: {exc}); temperature N/A")
    metric_sources["thermal"] = thermal_source

    # --------------------------------------------------------- volumes & cost
    ve = None
    core = pmod.get("core") if isinstance(pmod.get("core"), Mapping) else {}
    if _num(core.get("ve_m3")) is not None:
        ve = float(core["ve_m3"])
    elif _num(core.get("ae_m2")) is not None and _num(core.get("le_m")) is not None:
        ve = float(core["ae_m2"]) * float(core["le_m"])
    winding_copper_vol = sum(r['width_m'] * r['thickness_m'] * r['length_m'] for r in design['layers'])
    copper_volume_m3 = None
    if winding_copper_vol is not None or via_copper_vol is not None:
        copper_volume_m3 = float(winding_copper_vol or 0.0) + float(via_copper_vol or 0.0)

    metrics: dict[str, Any] = {
        'geometry_hash': design['geometry_hash'], 'layout_hash': design.get('layout_hash'),
        'primary_width_m': design['width_m']['P'], 'secondary_width_m': design['width_m']['S'],
        'width_adjusted': design['adjusted_width'], 'footprint_m': design['footprint_m'],
        'total_vias': total_vias, 'primary_groups': n_groups, 'routed_terminal': terminal,
        'board_thickness_m': vias['length_m'], 'primary_via_count': n_primary,
        'j_via_primary_a_mm2': rails['primary']['mean_j_a_mm2'], 'j_via_secondary_a_mm2': via_j,
        'j_secondary_term_a_mm2': chosen['current_density']['j_local_max_a_per_mm2'] if term_available else None,
        'via_peak_j_proxy_a_mm2': terminal['peak_j_proxy_a_mm2'] if terminal else None,
        'via_peak_to_mean': vr_peak, 'via_sharing': rails,
        "b_pk_t": _clean_float(b_pk),
        "delta_b_t": _clean_float(delta_b),
        "turns_ratio": _clean_float(turns_ratio),
        "lm_h": _clean_float(lm_h),
        "gap_m": _clean_float(core.get("gap_m")),
        "gap_required_m": _clean_float(gap_required),
        "j_foil_primary_a_mm2": _clean_float(jp_amm2),
        "j_foil_secondary_a_mm2": _clean_float(js_amm2),
        "j_foil_max_a_mm2": _clean_float(
            max([v for v in (jp_amm2, js_amm2) if _num(v) is not None]) if (jp_amm2 is not None or js_amm2 is not None) else None
        ),
        "j_via_mean_a_mm2": _clean_float(via_j),
        "j_via_limit_a_mm2": _clean_float(via_j_limit),
        "p_cu_w": p_cu_val,
        "p_cu_dc_w": _clean_float(p_cu_dc_w),
        "f_r_total": _clean_float(f_r_total),
        "copper_model_method": copper_model_method,
        "p_core_w": p_core_val,
        "core_loss_available": core_loss_available,
        "core_loss_status": core_loss_status,
        "core_loss_extrapolated": core_loss_extrapolated,
        "core_loss_reason": core_loss_reason,
        "core_loss_record_id": core_loss_record_id,
        "p_via_w": via_loss_val,
        "p_term_w": term_loss_val,
        "p_term_secondary_w": _clean_float(term_sec_loss),
        "p_term_primary_w": _clean_float(term_pri_loss),
        "p_term_secondary_id": chosen_term,
        "p_term_primary_id": term_primary_id,
        "winding_copper_loss_w": p_cu_val,
        "core_loss_w": p_core_val,
        "conduction_loss_w": _clean_float(conduction_loss_w),
        "total_loss_w": _clean_float(total_loss_w),
        "volume_m3": _clean_float(ve),
        "via_effective_area_mm2": _clean_float(via_area),
        "via_count": _clean_float(via_count_eff),
        "via_type": str(pmod.get("vias", {}).get("type", "")) if isinstance(pmod.get("vias"), Mapping) else "",
        "via_loss_w": via_loss_val,
        "via_feasible": via_feasible,
        "via_rejection_reasons": via_reasons,
        "via_drc_status": via_drc_status,
        "via_span_status": via_span_status,
        "via_source": via_source,
        "winding_checks_failed": winding_fails,
        "winding_status": winding_status,
        "mmf_max_turns": _clean_float(mmf_max),
        "termination_scheme": chosen_term,
        "termination_primary_id": term_primary_id,
        "termination_status": term_status,
        "termination_available": term_available,
        "termination_checks_failed_count": term_fail_count,
        "termination_occupied_area_m2": _clean_float(term_occupied_area),
        "termination_primary_fail_checks": term_primary_fail_checks,
        "termination_loss_w": term_loss_val,
        "temperature_rise_k": _clean_float(temp_rise),
        "temperature_ambient_c": _clean_float(thermal_ambient),
        "thermal_status": thermal_status,
        "thermal_hotspot_c": _clean_float(thermal_hotspot),
        "copper_volume_m3": _clean_float(copper_volume_m3),
        "winding_copper_volume_m3": _clean_float(winding_copper_vol),
        "s_eff": _clean_float(s_eff),
        "cost": None,
        "cost_model_enabled": False,
        "solver_invoked": False,
        "network_invoked": False,
    }

    # N/A reasons for objective catalog
    na: dict[str, str] = {}
    if total_loss_w is None:
        if not core_loss_available:
            na["total_loss_w"] = f"core loss N/A (UNVERIFIED): {core_loss_reason}"[:400]
            na["core_loss_w"] = f"core loss N/A (UNVERIFIED): {core_loss_reason}"[:400]
        else:
            na["total_loss_w"] = "conduction/copper loss unavailable"
    if conduction_loss_w is None:
        na["conduction_loss_w"] = "winding copper loss unavailable"
    if p_cu_val is None:
        na["winding_copper_loss_w"] = "winding copper loss unavailable"
    if ve is None:
        na["volume_m3"] = "core volume (ve_m3 or ae*le) unavailable"
    if via_area is None:
        na["via_effective_area_mm2"] = "via_designer effective area unavailable (module missing or via inputs incomplete)"
    if temp_rise is None:
        if not _thermal_inputs_present(pmod):
            na["temperature_rise_k"] = "thermal Rth/boundary inputs missing (project.thermal null/incomplete); not fabricated"
        else:
            na["temperature_rise_k"] = f"thermal_coupled unsolved or unavailable (status={thermal_status})"
    metrics["objective_na_reasons"] = na

    # cost
    cost_val, cost_info, cost_warning = _compute_cost(pmod, options, metrics, values)
    metrics["cost"] = _clean_float(cost_val)
    metrics["cost_model_enabled"] = bool(cost_info.get("enabled"))
    metrics["cost_info"] = cost_info
    if cost_warning:
        warnings.append(f"cost: {cost_warning}")
    if metrics["cost"] is None:
        na["cost"] = "no explicit cost coefficients in project/options (not fabricated)"
    metrics["objective_na_reasons"] = na

    # ------------------------------------------------------------ constraints
    crecs: list[dict[str, Any]] = []

    def cdef(name: str) -> Mapping[str, Any]:
        return cdefs.get(name, {})

    peak_limit = cdef('via_peak_screen').get('limit')
    if peak_limit is not None:
        peak = metrics['via_peak_j_proxy_a_mm2']
        excess = _rel_excess(peak, peak_limit) if peak is not None else 1.0
        crecs.append(_ck('via_peak_screen', 'FAIL' if excess else 'PASS', peak, peak_limit,
                         'A/mm²', excess, f'rail peak estimate={peak}, limit={peak_limit}', 'routed_losses'))
    primary_fail = list(term_primary_fail_checks or [])
    if via_j_limit is None or rails['primary']['mean_j_a_mm2'] > via_j_limit * (1 + 1e-12):
        primary_fail.append('C4.barrel_current_density')
    if term_primary_id != 'C4' or term_pri_loss is None:
        primary_fail.append('C4.missing')
    failures = []
    if not term_available or term_sec_loss is None:
        failures.append('secondary_termination_missing')
    if via_source != 'via_designer' or via_drc_status != 'PASS':
        failures.append('via_drc_unverified')
    if vias['count'] % 2:
        failures.append('secondary_requires_equal_terminal_groups')
    if use_studio and (loss_result is None or not loss_available):
        failures.append('geometry_loss_missing')
    if 'foil_width_m' in (options.get('fixed') or {}) and design['adjusted_width']:
        failures.append('foil_fits_window: exact fixed width cannot be routed')
    if design.get('layout') and chosen_term != 'C2':
        failures.append('board_requires_C2')
    for name, problems in [('primary_termination_checks', primary_fail), ('design_consistency', failures)]:
        crecs.append(_ck(name, 'FAIL' if problems else 'PASS', len(problems), 0, 'failures',
                         float(len(problems)), ', '.join(problems), 'generated_geometry'))
    # bmax
    d = cdef("bmax_t")
    if d.get("status") == "ENABLED" and b_pk is not None:
        lim = float(d["limit"])
        crecs.append(_ck("bmax_t", "PASS" if b_pk <= lim * (1 + 1e-12) else "FAIL", b_pk, lim, "T", _rel_excess(b_pk, lim), "", "design_theory" if physics_source == "design_theory" else "inline_l0"))
    else:
        crecs.append(_ck("bmax_t", "N/A", b_pk, d.get("limit"), "T", 0.0, "limit or B_pk unavailable", physics_source))
    # foil current density
    d = cdef("foil_current_density")
    j_foil_max = metrics["j_foil_max_a_mm2"]
    if d.get("status") == "ENABLED" and j_foil_max is not None:
        lim = float(d["limit"])
        crecs.append(_ck("foil_current_density", "PASS" if j_foil_max <= lim * (1 + 1e-12) else "FAIL", j_foil_max, lim, "A/mm^2", _rel_excess(j_foil_max, lim), "", physics_source))
    else:
        crecs.append(_ck("foil_current_density", "N/A", j_foil_max, d.get("limit"), "A/mm^2", 0.0, "limit or J unavailable", physics_source))
    # via current density
    d = cdef("via_current_density")
    if d.get("status") == "ENABLED" and via_j is not None and via_j_limit is not None:
        lim = float(via_j_limit)
        crecs.append(_ck("via_current_density", "PASS" if via_j <= lim * (1 + 1e-12) else "FAIL", via_j, lim, "A/mm^2", _rel_excess(via_j, lim), "", via_source))
    else:
        crecs.append(_ck("via_current_density", "N/A", via_j, d.get("limit"), "A/mm^2", 0.0, "via current density unavailable or limit missing", via_source))
    # via geometry (span/type)
    d = cdef("via_geometry")
    if d.get("status") == "ENABLED" and l0["via"].get("available"):
        geom_fail = False
        reasons_geom = [r for r in via_reasons if r != "j_current_density"]
        if via_span_status == "FAIL" or any("layer_span" in str(r) or "blind" in str(r) or "buried" in str(r) or "aspect" in str(r) for r in reasons_geom):
            geom_fail = True
        if via_source == "via_designer" and via_feasible is False and reasons_geom:
            geom_fail = True
        crecs.append(
            _ck(
                "via_geometry",
                "FAIL" if geom_fail else "PASS",
                via_span_status,
                "PASS",
                "",
                1.0 if geom_fail else 0.0,
                f"rejection_reasons={via_reasons}" if via_reasons else "",
                via_source,
            )
        )
    else:
        crecs.append(_ck("via_geometry", "N/A", None, "PASS", "", 0.0, "via inputs incomplete", via_source))
    # via DRC (teaching rules, studio only)
    d = cdef("via_drc")
    if d.get("status") == "ENABLED" and via_source == "via_designer":
        if via_drc_status == "PASS":
            crecs.append(_ck("via_drc", "PASS", via_drc_status, "PASS", "", 0.0, "teaching spacing rules", via_source))
        else:
            crecs.append(_ck("via_drc", "FAIL", via_drc_status, "PASS", "", 1.0, f"via_designer DRC status {via_drc_status}; reasons={via_reasons}", via_source))
    else:
        crecs.append(_ck("via_drc", "UNVERIFIED", via_drc_status if via_source == "via_designer" else None, "PASS", "", 0.0, "inline L0 does not validate via DRC (UNVERIFIED, not counted)", via_source))
    # turns ratio
    d = cdef("turns_ratio")
    tr_lim = d.get("limit") if isinstance(d.get("limit"), Mapping) else None
    if d.get("status") == "ENABLED" and tr_lim and turns_ratio is not None and tr_lim.get("target") is not None:
        viol = _band_excess(turns_ratio, float(tr_lim["target"]), float(tr_lim["rel_tol"]))
        crecs.append(_ck("turns_ratio", "PASS" if viol <= 0 else "FAIL", turns_ratio, tr_lim, "1", viol, "", physics_source))
    else:
        crecs.append(_ck("turns_ratio", "N/A", turns_ratio, tr_lim, "1", 0.0, "turns ratio target or turns unavailable", physics_source))
    # Lm target
    d = cdef("lm_target")
    lm_lim = d.get("limit") if isinstance(d.get("limit"), Mapping) else None
    if d.get("status") == "ENABLED" and lm_lim and lm_h is not None and lm_lim.get("target") is not None:
        viol = _band_excess(lm_h, float(lm_lim["target"]), float(lm_lim["rel_tol"]))
        crecs.append(_ck("lm_target", "PASS" if viol <= 0 else "FAIL", lm_h, lm_lim, "H", viol, "", physics_source))
    else:
        crecs.append(_ck("lm_target", "N/A", lm_h, lm_lim, "H", 0.0, "target_lm_h not provided (not fabricated)" if d.get("status") != "ENABLED" else "Lm unavailable", physics_source))
    # secondary termination checks
    d = cdef("secondary_termination_checks")
    if d.get("status") == "ENABLED" and term_available and term_fail_count is not None:
        crecs.append(
            _ck(
                "secondary_termination_checks",
                "PASS" if term_fail_count == 0 else "FAIL",
                term_fail_count,
                0,
                "failures",
                float(term_fail_count),
                f"scheme={chosen_term} status={term_status}",
                term_source,
            )
        )
    else:
        crecs.append(_ck("secondary_termination_checks", "UNVERIFIED", term_fail_count, 0, "failures", 0.0, "termination_designer unavailable or scheme unknown (UNVERIFIED, not counted)", term_source))
    # winding checks
    d = cdef("winding_design_checks")
    if d.get("status") == "ENABLED":
        nfail = len(winding_fails)
        crecs.append(_ck("winding_design_checks", "PASS" if nfail == 0 else "FAIL", nfail, 0, "failures", float(nfail), f"checks failed: {winding_fails}" if winding_fails else "", winding_source))
    else:
        crecs.append(_ck("winding_design_checks", "N/A", None, 0, "failures", 0.0, "no winding", winding_source))
    # window fit
    d = cdef("foil_fits_window")
    fill = _num(options.get("window_fill_factor"))
    if fill is None:
        fill = 0.8
    if d.get("status") == "ENABLED" and ctx.get("aw0") is not None:
        max_w = float(fill) * math.sqrt(float(ctx["aw0"])) * s_eff
        w_use = max(design['width_m'].values())
        if w_use is not None:
            viol = _rel_excess(w_use, max_w)
            crecs.append(_ck("foil_fits_window", "PASS" if w_use <= max_w * (1 + 1e-12) else "FAIL", w_use, max_w, "m", viol, f"max width = {fill:g}*sqrt(Aw0)*s", "explicit_square_window_assumption"))
        else:
            crecs.append(_ck("foil_fits_window", "N/A", None, max_w, "m", 0.0, "foil width unavailable", "explicit_square_window_assumption"))
    else:
        crecs.append(_ck("foil_fits_window", "N/A", None, d.get("limit"), "m", 0.0, "window area/width unavailable", "explicit_square_window_assumption"))
    # thermal limit
    d = cdef("thermal_limit")
    max_temp = _num(project.get("max_temp_c"))
    if d.get("status") == "ENABLED":
        amb = thermal_ambient
        if temp_rise is not None and max_temp is not None and amb is not None:
            est = amb + temp_rise
            rise_limit = max_temp - amb
            viol = max(0.0, (est - max_temp) / rise_limit) if rise_limit > 0 else max(0.0, est - max_temp)
            crecs.append(_ck("thermal_limit", "PASS" if est <= max_temp * (1 + 1e-12) else "FAIL", est, max_temp, "degC", viol, f"ambient={amb} C + rise={temp_rise:.6g} K (L0)", thermal_source))
        else:
            crecs.append(_ck("thermal_limit", "N/A", temp_rise, max_temp, "degC", 0.0, f"thermal unsolved/unavailable (status={thermal_status})", thermal_source))
    else:
        crecs.append(_ck("thermal_limit", "N/A", None, max_temp, "degC", 0.0, "thermal Rth/boundary inputs missing; constraint N/A (not fabricated)", "N/A"))
    # PCB dimensions
    dims = _core_dimensions(project)
    d = cdef("pcb_footprint")
    fp_limit = _num((project.get("constraints") or {}).get("max_footprint_m")) if isinstance(project.get("constraints"), Mapping) else None
    if d.get("status") == "ENABLED" and fp_limit is not None:
        outline = [design['footprint_m']]
        for field in ('width_m', 'depth_m'):
            if dims.get(field) is not None:
                outline.append(float(dims[field]) * s_eff)
        if dims.get('footprint_m2') is not None:
            outline.append(math.sqrt(float(dims['footprint_m2'])) * s_eff)
        dim_val = max(outline)
        viol = _rel_excess(dim_val, fp_limit)
        crecs.append(_ck('pcb_footprint', 'PASS' if not viol else 'FAIL', dim_val, fp_limit, 'm',
                         viol, 'board envelope and explicit core dimensions', 'pcb_geometry'))
    else:
        crecs.append(_ck("pcb_footprint", d.get("status", "N/A"), None, fp_limit, "m", 0.0, "project.core footprint/height not provided; PCB size constraint UNVERIFIED (not fabricated)" if fp_limit is not None else "limit missing", "N/A"))
    d = cdef("pcb_height")
    h_limit = _num((project.get("constraints") or {}).get("max_height_m")) if isinstance(project.get("constraints"), Mapping) else None
    if d.get('status') == 'ENABLED' and h_limit is not None:
        winding_dims = pmod['winding']
        window = winding_dims.get('window_height_m')
        h_val = float(dims.get('height_m') or 0) * s_eff
        if window and winding_dims.get('yoke_m'):
            h_val = max(h_val, window + 2 * winding_dims['yoke_m'])
        viol = _rel_excess(max(h_val, vias['length_m']), h_limit)
        if window:
            viol += _rel_excess(vias['length_m'], window)
        crecs.append(_ck('pcb_height', 'FAIL' if viol else 'PASS', h_val, h_limit, 'm', viol,
                         'core, full window, two yokes and board fit', 'generated_geometry'))
    else:
        crecs.append(_ck("pcb_height", d.get("status", "N/A"), None, h_limit, "m", 0.0, "project.core.height_m not provided; height constraint UNVERIFIED (not fabricated)" if h_limit is not None else "limit missing", "N/A"))

    for check in crecs:
        definition = cdef(check['name'])
        required = definition.get('type') == 'hard' and definition.get('status') == 'ENABLED'
        if check['name'] == 'pcb_height' and h_limit is not None:
            required = True
        if required and check['status'] != 'PASS':
            check.update(status='FAIL', violation=check.get('violation') or 1.0)
    violation = 0.0
    for c in crecs:
        if c["status"] == "FAIL":
            violation += float(c["violation"] or 1.0)
    feasible = not any(c['status'] == 'FAIL' for c in crecs)

    if fallback_used and not studio_used:
        evaluator_label = EVALUATOR_FAST_VERSION
    elif fallback_used:
        evaluator_label = "STUDIO_MODULES_WITH_L0_FALLBACK"
    elif studio_used:
        evaluator_label = EVALUATOR_STUDIO_VERSION
    else:
        evaluator_label = EVALUATOR_FAST_VERSION

    assumptions.append(
        "仅当参数化几何相似缩放变量生效时：Ae, Aw ∝ s^2；Le, MLT ∝ s；Ve ∝ s^3；窗口按正方形假设（宽度≈sqrt(Aw)）"
        if meta.get("scaling_applied")
        else "未启用 core_scale/Ae 几何缩放：使用项目原始磁芯几何"
    )
    if term_available:
        assumptions.append(
            '实际引线与直流导轨估算，孔壁按各层中心跨距单计，未计三维端接交流损耗。' if terminal else
            '解析端接按副边选型和原边两处换层，未计三维端接交流损耗。' 
        )
    if p_core_val is None:
        assumptions.append("磁芯损耗 UNVERIFIED/N/A：未在材料数据域内计算，也未启用显式外推；总损耗 N/A")
    elif core_loss_extrapolated:
        assumptions.append(
            f"磁芯损耗来自 loss_analyzer 的显式外推（{core_loss_status}, record={core_loss_record_id}）：Steinmetz 经验模型且超出声明数据域，仅研究趋势，UNVERIFIED"
        )
        warnings.append(
            f"core loss is COMPUTED_WITH_EXTRAPOLATION (Steinmetz extrapolation, record={core_loss_record_id}); not a validated design value"
        )
    if via_source == "L0_FAST_EVALUATOR" and use_studio:
        assumptions.append("via_designer 不可用/失败：过孔 R/P/J 采用内联 L0 公式（与 via_designer 相同的圆柱孔壁公式，但不含 DRC 与有效面积）")
    if term_loss is None and p_cu_val is not None:
        assumptions.append("conduction_loss_w 不含端接损耗（termination_designer 不可用或方案不存在）")
    if temp_rise is not None:
        warnings.append(
            f"temperature rise from L0 1-D lumped thermal network with caller-supplied Rth (thermal status={thermal_status}); inherits loss UNVERIFIED caveats"
        )
    if pmod.get("thermal") and not _thermal_inputs_present(pmod):
        assumptions.append("项目 thermal 缺少数值 Rth/热边界：温升与温度约束保持 N/A（未编造热阻/温升）")

    return {
        'project': pmod, 'geometry_hash': design['geometry_hash'], 'layout_hash': design.get('layout_hash'),
        "metrics": metrics,
        "constraints": crecs,
        "violation": float(violation),
        "feasible": bool(feasible),
        "evaluation_status": "OK",
        "error": None,
        "warnings": warnings[:12],
        "assumptions": assumptions,
        "metric_sources": metric_sources,
        "evaluator": evaluator_label,
        "loss_extra_warnings": loss_extra_warnings,
        "core_loss_warnings": core_loss_warnings,
    }


def _failed_eval_record(exc: Exception) -> dict[str, Any]:
    msg = f"{type(exc).__name__}: {exc}"
    return {
        "metrics": {
            "objective_na_reasons": {name: f"evaluation failed: {msg}" for name in _OBJECTIVE_NAMES},
            "b_pk_t": None,
            "core_loss_available": False,
            "core_loss_status": "EVALUATION_FAILED",
            "p_cu_w": None,
            "p_core_w": None,
            "total_loss_w": None,
            "conduction_loss_w": None,
            "via_effective_area_mm2": None,
            "volume_m3": None,
            "cost": None,
            "temperature_rise_k": None,
        },
        "constraints": [_ck("evaluation", "FAIL", None, "OK", "", 1.0e6, msg, "optimizer")],
        "violation": 1.0e6,
        "feasible": False,
        "evaluation_status": "FAILED",
        "error": msg,
        "warnings": [f"evaluation failed: {msg}"],
        "assumptions": [],
        "metric_sources": {},
        "evaluator": "EVALUATION_FAILED",
        "loss_extra_warnings": [],
        "core_loss_warnings": [],
    }


# ===========================================================================
# Objective catalog selection, candidate records, preference ranking
# ===========================================================================


def _build_objective_catalog(
    sample_metrics: Mapping[str, Any],
    options: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    """Return (catalog entries, active names, resolved objective specs)."""
    na = sample_metrics.get("objective_na_reasons", {}) if isinstance(sample_metrics.get("objective_na_reasons"), Mapping) else {}

    def has_value(name: str) -> bool:
        return _num(sample_metrics.get(name)) is not None

    values_avail = {}
    for item in _OBJECTIVE_CATALOG:
        nm = item["name"]
        if nm == "core_loss_w":
            avail = bool(sample_metrics.get("core_loss_available")) and has_value("core_loss_w")
        elif nm == "total_loss_w":
            avail = has_value("total_loss_w")
        else:
            avail = has_value(nm)
        values_avail[nm] = avail

    raw_objs = options.get("objectives")
    resolved: list[dict[str, Any]] = []
    if raw_objs is not None:
        if not isinstance(raw_objs, (list, tuple)) or len(raw_objs) == 0:
            raise ValueError("options.objectives must be a non-empty list")
        seen: set[str] = set()
        for raw in raw_objs:
            if isinstance(raw, str):
                name, direction, weight = raw, None, 1.0
            elif isinstance(raw, Mapping):
                name = raw.get("name")
                direction = raw.get("direction")
                w_raw = raw.get("weight", 1.0)
                if not _is_real(w_raw) or float(w_raw) < 0:
                    raise ValueError(f"objective {name!r}: weight must be a finite number >= 0")
                weight = float(w_raw)
            else:
                raise ValueError("options.objectives entries must be names or objects")
            if name not in _OBJECTIVE_NAMES:
                raise ValueError(f"unknown objective {name!r}; supported: {', '.join(_OBJECTIVE_NAMES)}")
            if name in seen:
                raise ValueError(f"duplicate objective {name!r}")
            seen.add(name)
            if direction is not None and direction not in ("minimize", "maximize"):
                raise ValueError(f"objective {name!r}: direction must be 'minimize' or 'maximize'")
            if not values_avail[name]:
                reason = na.get(name) or "metric unavailable for baseline/current evaluator"
                raise ValueError(f"requested objective {name!r} is unavailable: {reason}")
            base = next(x for x in _OBJECTIVE_CATALOG if x["name"] == name)
            resolved.append(
                {
                    "name": name,
                    "direction": direction or base["direction"],
                    "weight": float(weight),
                    "source_request": "user",
                }
            )
        if sum(x["weight"] for x in resolved) <= 0:
            raise ValueError("sum of objective weights must be > 0")
    else:
        auto: list[str] = []
        if values_avail["total_loss_w"]:
            auto.append("total_loss_w")
        elif values_avail["conduction_loss_w"]:
            auto.append("conduction_loss_w")
        elif values_avail["winding_copper_loss_w"]:
            auto.append("winding_copper_loss_w")
        elif values_avail["core_loss_w"]:
            auto.append("core_loss_w")
        if values_avail["volume_m3"]:
            auto.append("volume_m3")
        if values_avail["via_effective_area_mm2"]:
            auto.append("via_effective_area_mm2")
        if values_avail['via_peak_to_mean']:
            auto.append('via_peak_to_mean')
        if values_avail['via_peak_j_proxy_a_mm2']:
            auto.append('via_peak_j_proxy_a_mm2')
        if values_avail["cost"]:
            auto.append("cost")
        if values_avail["temperature_rise_k"]:
            auto.append("temperature_rise_k")
        if not auto:
            # Last-resort auto objective so a run where every evaluation failed still
            # returns a structured NO_FEASIBLE_CANDIDATE result instead of crashing.
            auto = ["volume_m3"] if _num(sample_metrics.get("volume_m3")) is not None or not sample_metrics else []
        if not auto:
            auto = ["volume_m3"]
        base = {x["name"]: x for x in _OBJECTIVE_CATALOG}
        resolved = [{"name": nm, "direction": base[nm]["direction"], "weight": 1.0, "source_request": "auto"} for nm in auto]
    # Optional convenience: override weights of active objectives by name.
    ow = options.get("objective_weights")
    if ow is not None:
        if not isinstance(ow, Mapping):
            raise ValueError("options.objective_weights must be an object/dict of objective name -> weight")
        active_set = {x["name"] for x in resolved}
        for objective in resolved:
            if objective['source_request'] == 'auto' and objective['name'] in ('via_peak_to_mean', 'via_peak_j_proxy_a_mm2'):
                objective['weight'] = 0.0
        for nm, wv in ow.items():
            if nm not in active_set:
                raise ValueError(
                    f"options.objective_weights key {nm!r} is not an active objective {sorted(active_set)}; "
                    "use options.objectives to change the active set"
                )
            if not _is_real(wv) or float(wv) < 0:
                raise ValueError(f"objective weight for {nm!r} must be a finite number >= 0")
            for x in resolved:
                if x["name"] == nm:
                    x["weight"] = float(wv)
    total_w = sum(x["weight"] for x in resolved)
    if total_w <= 0:
        raise ValueError("sum of objective weights must be > 0")
    for x in resolved:
        x["normalized_weight"] = x["weight"] / total_w

    active_names = [x["name"] for x in resolved]
    catalog: list[dict[str, Any]] = []
    for item in _OBJECTIVE_CATALOG:
        nm = item["name"]
        entry = dict(item)
        req = next((x for x in resolved if x["name"] == nm), None)
        avail = values_avail[nm]
        entry["available"] = bool(avail)
        if req is not None:
            entry["active"] = True
            entry["direction"] = req["direction"]
            entry["weight"] = req["weight"]
            entry["normalized_weight"] = req["normalized_weight"]
            entry["status"] = "ACTIVE"
            entry["reason"] = None
            if nm in ("total_loss_w", "core_loss_w") and sample_metrics.get("core_loss_extrapolated"):
                entry["quality"] = "UNVERIFIED_STEINMETZ_EXTRAPOLATION"
                entry["note"] = (
                    f"磁芯损耗为 Steinmetz 域外推（{sample_metrics.get('core_loss_status')}, record={sample_metrics.get('core_loss_record_id')}）；仅研究趋势，UNVERIFIED"
                )
            elif nm == "temperature_rise_k":
                entry["quality"] = "L0_LUMPED_THERMAL_CALLER_RTH"
                entry["note"] = "一维集总热网络，Rth 为调用方显式输入；继承损耗 UNVERIFIED 警告"
            elif nm == "volume_m3":
                entry["quality"] = "PARAMETRIC_CORE_VOLUME_ESTIMATE"
                entry["note"] = "仅磁芯有效体积（Ae/Ve 几何相似缩放），不含铜/PCB/过孔"
            else:
                entry["quality"] = "L0_L1_ANALYTICAL"
        else:
            entry["active"] = False
            entry["direction"] = item["direction"]
            entry["weight"] = 0.0
            entry["normalized_weight"] = 0.0
            if avail:
                entry["status"] = "AVAILABLE_NOT_ACTIVE"
                entry["reason"] = "available but not in active objective set"
                if nm in ("total_loss_w", "core_loss_w") and sample_metrics.get("core_loss_extrapolated"):
                    entry["quality"] = "UNVERIFIED_STEINMETZ_EXTRAPOLATION"
            else:
                entry["status"] = "N/A"
                entry["reason"] = na.get(nm, "metric unavailable")
                entry["quality"] = "N/A"
        if nm == "cost" and not sample_metrics.get("cost_model_enabled"):
            entry["note"] = "项目未提供显式 cost coefficients（cost_model/core_cost_per_m3/copper_cost_per_m3/via_cost_each 等）；成本 N/A，不编造"
        catalog.append(entry)
    order = {name: i for i, name in enumerate(active_names)}
    catalog.sort(key=lambda entry: order.get(entry['name'], len(order)))
    return catalog, active_names, resolved


def _objective_values(metrics: Mapping[str, Any], active_names: Sequence[str]) -> dict[str, float | None]:
    return {name: _num(metrics.get(name)) for name in active_names}


def _compute_preference_scores(
    values_list: Sequence[Sequence[float]],
    directions: Sequence[str],
    weights: Sequence[float],
    fronts: Sequence[int] | None = None,
) -> list[float]:
    """Weighted sum of min-max normalised objectives (only for preference ranking)."""
    n = len(values_list)
    if n == 0:
        return []
    n_obj = len(values_list[0])
    norm = []
    for j in range(n_obj):
        col = [float(v[j]) for v in values_list]
        lo, hi = min(col), max(col)
        rng = hi - lo
        col_n = []
        for v in col:
            if rng <= 0:
                z = 0.0
            else:
                z = (v - lo) / rng  # minimize -> 0 best
                if directions[j] == "maximize":
                    z = 1.0 - z
            col_n.append(z)
        norm.append(col_n)
    tw = sum(weights)
    w = [float(x) / tw for x in weights] if tw > 0 else [1.0 / n_obj] * n_obj
    scores = []
    for i in range(n):
        scores.append(sum(w[j] * norm[j][i] for j in range(n_obj)))
    return scores


# ===========================================================================
# Optimization orchestration
# ===========================================================================


class _EvaluatorCache:
    def __init__(
        self,
        project: dict[str, Any],
        ctx: dict[str, Any],
        options: dict[str, Any],
        modules: dict[str, Any],
        cdefs: dict[str, dict[str, Any]],
        force_fast: bool,
        max_evaluations: int,
    ) -> None:
        self.project = project
        self.ctx = ctx
        self.options = options
        self.modules = modules
        self.cdefs = cdefs
        self.force_fast = force_fast
        self.max_evaluations = max_evaluations
        self.cache: dict[str, dict[str, Any]] = {}
        self.archive: list[dict[str, Any]] = []
        self.calls = 0
        self.failed = 0
        self.cache_hits = 0
        self.fallback_count = 0
        self.evaluator_counts: dict[str, int] = {}

    def key(self, values: Mapping[str, Any]) -> str:
        items = []
        for k in sorted(values):
            v = values[k]
            if _num(v) is not None and not isinstance(v, str):
                items.append([k, _round_sig(v)])
            else:
                items.append([k, v])
        return json.dumps(items, ensure_ascii=False, sort_keys=True)

    def evaluate(self, values: Mapping[str, Any], genes: Sequence[float] | None = None, enforce_budget: bool = True) -> dict[str, Any]:
        k = self.key(values)
        if k in self.cache:
            self.cache_hits += 1
            rec = self.cache[k]
            if genes is not None:
                rec["genes_hits"] = rec.get("genes_hits", 0) + 1
            return rec
        if enforce_budget and self.calls >= self.max_evaluations:
            raise _BudgetReached()
        self.calls += 1
        try:
            ev = _evaluate_candidate_impl(
                self.project, dict(values), self.ctx, self.options, self.modules, self.cdefs, self.force_fast
            )
            if ev.get("evaluation_status") == "FAILED":
                self.failed += 1
        except Exception as exc:
            ev = _failed_eval_record(exc)
            self.failed += 1
        label = ev.get("evaluator", "UNKNOWN")
        self.evaluator_counts[label] = self.evaluator_counts.get(label, 0) + 1
        if "FALLBACK" in label:
            self.fallback_count += 1
        rec = {
            "id": f"E{self.calls:04d}",
            "key": k,
            "values": {kk: (int(vv) if isinstance(vv, int) else vv) for kk, vv in values.items()},
            "genes": [float(x) for x in genes] if genes is not None else None,
            "eval": ev,
        }
        self.cache[k] = rec
        self.archive.append(rec)
        return rec


def _validate_common_inputs(project: Any, options: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(project, Mapping):
        raise ValueError(f"project must be a dict, got {type(project).__name__}")
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        raise ValueError(f"options must be a dict or None, got {type(options).__name__}")
    proj = copy.deepcopy(dict(project))
    opts = copy.deepcopy(dict(options))
    if not isinstance(proj.get("core"), Mapping):
        raise ValueError("project.core must be an object/dict")
    if not isinstance(proj.get("winding"), Mapping):
        raise ValueError("project.winding must be an object/dict")
    alg = opts.get("algorithm")
    if alg is None:
        alg = "nsga2"
    if not isinstance(alg, str) or alg.lower() not in ALGORITHMS:
        raise ValueError(f"unknown algorithm {alg!r}; supported: {', '.join(ALGORITHMS)}")
    opts["algorithm"] = "nsga2" if alg.lower() == "ga" else alg.lower()
    ev_mode = opts.get("evaluator", "auto")
    if ev_mode not in ("auto", "studio", "fast_l0"):
        raise ValueError("options.evaluator must be 'auto', 'studio' or 'fast_l0'")
    opts["evaluator"] = ev_mode
    seed = opts.get("seed")
    if seed is None:
        seed = _deep_get(proj, ("optimization", "seed"))
    if seed is None:
        seed = 20261230
    if isinstance(seed, bool) or not isinstance(seed, (int, np.integer)):
        raise ValueError("options.seed must be an integer")
    opts["seed"] = int(seed)
    return proj, opts


def _resolve_eval_algo_options(
    project: Mapping[str, Any],
    options: Mapping[str, Any],
    algorithm: str,
    n_vars: int,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if options.get("max_evaluations") is not None:
        me = options["max_evaluations"]
        if isinstance(me, bool) or not isinstance(me, (int, np.integer)) or int(me) < 1:
            raise ValueError("options.max_evaluations must be an integer >= 1")
        out["max_evaluations"] = int(me)
    else:
        if algorithm in ("enumerate", "sweep"):
            out["max_evaluations"] = 5000
        elif algorithm == "bayes":
            out["max_evaluations"] = 40
        else:
            out["max_evaluations"] = 500
    if algorithm in ("nsga2", "surrogate"):
        pop = options.get("population")
        if pop is None:
            pop = _deep_get(project, ("optimization", "population"))
        if pop is None:
            pop = 24
        gens = options.get("generations")
        if gens is None:
            gens = _deep_get(project, ("optimization", "generations"))
        if gens is None:
            gens = 10
        if isinstance(pop, bool) or not isinstance(pop, (int, np.integer)) or int(pop) < 2:
            raise ValueError("options.population must be an integer >= 2")
        if isinstance(gens, bool) or not isinstance(gens, (int, np.integer)) or int(gens) < 0:
            raise ValueError("options.generations must be an integer >= 0")
        out["population"] = int(pop)
        out["generations"] = int(gens)
        if out["max_evaluations"] < out["population"]:
            raise ValueError("max_evaluations must be >= population")
    return out


def _catalog_from_values(values: Mapping[str, Any], metrics: Mapping[str, Any], active_names: Sequence[str]) -> dict[str, float | None]:
    return _objective_values(metrics, active_names)


def _objective_vector_from_eval(ev: Mapping[str, Any], active_names: Sequence[str]) -> list[float] | None:
    metrics = ev.get("metrics", {})
    vec = []
    for name in active_names:
        v = _num(metrics.get(name))
        if v is None:
            return None
        vec.append(v)
    return vec


def _candidate_record(
    rec: Mapping[str, Any],
    active_names: Sequence[str],
    resolved_objs: Sequence[Mapping[str, Any]],
    cdefs: Mapping[str, Mapping[str, Any]],
    idx: int | None = None,
) -> dict[str, Any]:
    ev = rec["eval"]
    metrics = ev.get("metrics", {})
    vals = {name: _num(metrics.get(name)) for name in active_names}
    obj_vec = [vals[n] for n in active_names]
    feasible = bool(ev.get("feasible")) and all(v is not None for v in obj_vec) and ev.get("evaluation_status") != "FAILED"
    violation = float(ev.get("violation", 0.0))
    if not all(v is not None for v in obj_vec):
        violation = max(violation, 1.0)
    # compact metrics subset (keep all floats/statuses useful for CSV/report)
    keep_metrics = [
        'primary_width_m', 'secondary_width_m', 'width_adjusted', 'board_thickness_m',
        'j_via_primary_a_mm2', 'j_via_secondary_a_mm2', 'primary_via_count', 'j_secondary_term_a_mm2',
        'total_vias', 'primary_groups', 'routed_terminal',
        'via_peak_j_proxy_a_mm2', 'footprint_m', 'via_sharing', 'via_peak_to_mean', 'geometry_hash', 'layout_hash',
        "b_pk_t",
        "delta_b_t",
        "turns_ratio",
        "lm_h",
        "gap_m",
        "j_foil_primary_a_mm2",
        "j_foil_secondary_a_mm2",
        "j_foil_max_a_mm2",
        "j_via_mean_a_mm2",
        "j_via_limit_a_mm2",
        "p_cu_w",
        "p_cu_dc_w",
        "f_r_total",
        "copper_model_method",
        "winding_copper_loss_w",
        "core_loss_w",
        "p_core_w",
        "core_loss_status",
        "core_loss_extrapolated",
        "core_loss_record_id",
        "p_via_w",
        "p_term_w",
        "p_term_secondary_w",
        "p_term_primary_w",
        "p_term_secondary_id",
        "p_term_primary_id",
        "conduction_loss_w",
        "total_loss_w",
        "volume_m3",
        "via_effective_area_mm2",
        "via_count",
        "via_type",
        "via_loss_w",
        "via_drc_status",
        "via_span_status",
        "winding_status",
        "winding_checks_failed",
        "mmf_max_turns",
        "termination_scheme",
        "termination_primary_id",
        "termination_status",
        "termination_occupied_area_m2",
        "termination_primary_fail_checks",
        "temperature_rise_k",
        "temperature_ambient_c",
        "thermal_status",
        "copper_volume_m3",
        "winding_copper_volume_m3",
        "cost",
        "cost_model_enabled",
        "cost_info",
        "s_eff",
    ]
    metrics_out = {k: _jsonable(metrics.get(k)) for k in keep_metrics if k in metrics}
    metrics_out["objective_na_reasons"] = _jsonable(metrics.get("objective_na_reasons", {}))
    candidate = {
        'project': ev['project'], 'geometry_hash': ev['geometry_hash'], 'layout_hash': ev.get('layout_hash'),
        "id": rec.get("id"),
        "rank": None,
        "score": None,
        "feasible": feasible,
        "violation": _clean_float(violation),
        "evaluation_status": ev.get("evaluation_status", "OK"),
        "error": ev.get("error"),
        "genes": _jsonable(rec.get("genes")),
        "variables": _jsonable(rec.get("values")),
        "objectives": {k: _clean_float(v) for k, v in vals.items()},
        "objective_vector": [_clean_float(v) for v in obj_vec],
        "metrics": _jsonable(metrics_out),
        "constraints": [_jsonable(c) for c in ev.get("constraints", [])],
        "evaluator": ev.get("evaluator"),
        "metric_sources": _jsonable(ev.get("metric_sources", {})),
        "warnings": list(ev.get("warnings", []))[:12],
        "assumptions": list(ev.get("assumptions", []))[:12],
        "high_fidelity_review_required": True,
        "review_status": "HIGH_FIDELITY_REVIEW_REQUIRED",
        "review_requirements": list(REVIEW_REQUIREMENTS),
        "hardware": HARDWARE,
        "released_for_design": False,
        "not_final_design": True,
        "disclaimer": (
            "研究用途筛选候选，非最终设计：L0/L1 解析/模块估算不得作为设计结论；"
            "必须完成 FEMM/Maxwell/PLECS/热/绝缘与实验复核；硬件 NOT_RELEASED。"
        ),
    }
    return candidate


def _history_from_snapshots(
    snapshots: Sequence[Mapping[str, Any]],
    cache: _EvaluatorCache,
    active_names: Sequence[str],
    directions: Sequence[str],
    weights: Sequence[float],
    reference_point: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    for snap in snapshots:
        pop = snap.get("population", [])
        feas = []
        for ind in pop:
            vec = None
            payload = ind.get("payload")
            if isinstance(payload, Mapping):
                ev = payload.get("eval", {})
                vec = _objective_vector_from_eval(ev, active_names)
            elif ind.get("feasible"):
                vec = ind.get("objectives")
            if ind.get("feasible") and vec is not None and all(_num(x) is not None for x in vec):
                feas.append(vec)
        r1 = [ind for ind in pop if ind.get("rank") == 0 and ind.get("feasible")]
        entry: dict[str, Any] = {
            "generation": snap.get("generation"),
            "phase": snap.get("phase"),
            "evaluations": snap.get("evaluations") if snap.get("evaluations") is not None else cache.calls,
            "population_size": len(pop),
            "feasible_in_population": len(feas),
            "rank1_feasible_in_population": len(r1),
            "min_violation": _clean_float(min((ind.get("violation", 0.0) for ind in pop), default=None)),
        }
        if feas:
            # best per objective (raw min, independent of direction) + weighted preference best
            best_obj = {}
            for j, name in enumerate(active_names):
                col = [v[j] for v in feas]
                best_obj[name] = min(col)
            entry["best_objectives_among_feasible_min_raw"] = _jsonable(best_obj)
        history.append(entry)
    return history


def _fallback_single_variable_spec(
    name: str,
    options: Mapping[str, Any],
    base: Mapping[str, Any],
) -> dict[str, Any]:
    """Build a reasonable default spec for a supported variable that is not in the auto set."""
    if name == "gap_m" and _num(base.get("gap_m")) is not None:
        gap = float(base["gap_m"])
        lo = min(5.0e-5, 0.25 * gap) if gap > 0 else 5.0e-5
        hi = max(1.0e-3, 2.0 * gap)
        return _make_spec("gap_m", base, {"lower": lo, "upper": hi, "default": min(max(gap, lo), hi)})
    if name == "foil_thickness_m" and _num(base.get("foil_thickness_m")) is not None:
        vals = sorted({3.5e-5, 5.0e-5, 7.0e-5, 1.05e-4, 1.4e-4, float(base["foil_thickness_m"])})
        return _make_spec(name, base, {"values": vals})
    if name == "foil_width_m" and _num(base.get("foil_width_m")) is not None:
        w0 = float(base["foil_width_m"])
        return _make_spec(name, base, {"lower": min(0.5 * w0, 0.002), "upper": max(2.0 * w0, 0.01), "default": w0})
    if name == "core_scale":
        return _make_spec(name, base, {"lower": 0.5, "upper": 1.3, "default": 1.0})
    if name == "via_count" and _num(base.get("via_count")) is not None:
        vals = sorted({6, 8, 10, 12, 16, 18, 20, 24, 30, 36, int(base["via_count"])})
        return _make_spec(name, base, {"values": vals})
    if name == "via_finished_diameter_m" and _num(base.get("via_finished_diameter_m")) is not None:
        vals = sorted({0.0002, 0.0003, 0.0004, float(base["via_finished_diameter_m"])})
        return _make_spec(name, base, {"values": vals})
    if name == "via_type" and base.get("via_type"):
        return _make_spec(name, base, {"values": [base["via_type"]]})
    if name == "layer_sequence" and base.get("layer_sequence"):
        return _make_spec(name, base, {"values": [base["layer_sequence"]]})
    if name == "secondary_termination" and base.get("secondary_termination"):
        vals = base.get("_termination_scheme_ids") or [base["secondary_termination"]]
        return _make_spec(name, base, {"values": list(vals)})
    if name in ("primary_turns", "secondary_turns"):
        raw = options.get("sweep_values", {}).get(name) if isinstance(options.get("sweep_values"), Mapping) else None
        if raw:
            return _make_spec(name, base, {"values": list(raw)})
    raise ValueError(f"variable {name!r} is not an active variable and has no default spec; provide options.variables with explicit values/bounds")


def _run_enumerate_or_sweep(
    project: dict[str, Any],
    options: dict[str, Any],
    modules: dict[str, Any],
    base: dict[str, Any],
    specs: dict[str, dict[str, Any]],
    fixed: dict[str, Any],
    ctx: dict[str, Any],
    cdefs: dict[str, dict[str, Any]],
    algorithm: str,
    algo_opts: dict[str, Any],
    cache: _EvaluatorCache,
) -> tuple[list[tuple[dict[str, Any], list[float] | None]], list[dict[str, Any]], bool, list[str], int]:
    """Return (evaluated [(values, genes)], history, truncated, warnings, grid_size)."""
    warnings: list[str] = []
    max_evals = algo_opts["max_evaluations"]
    seed = options["seed"]
    rng = np.random.default_rng(seed + (17 if algorithm == "sweep" else 3))

    def grid_for_var(spec: Mapping[str, Any], points: int | None, name: str) -> list[Any]:
        if spec["type"] == "continuous":
            npts = int(points) if points is not None else 7
            if npts < 2:
                raise ValueError(f"{algorithm}: grid points per continuous variable must be >= 2")
            lo, hi = float(spec["lower"]), float(spec["upper"])
            return [lo + (hi - lo) * i / (npts - 1) for i in range(npts)]
        if spec["type"] == "integer" and not spec.get("values"):
            vals = list(range(int(spec["lower"]), int(spec["upper"]) + 1))
            return vals
        return list(_normalize_values(spec))

    sweep_vars: list[str] = []
    if algorithm == "sweep":
        raw_sv = options.get("sweep_variables", options.get("sweep_vars"))
        if raw_sv is None:
            raw_sv = list(specs.keys())[:1]
        if isinstance(raw_sv, str):
            raw_sv = [raw_sv]
        if not isinstance(raw_sv, (list, tuple)) or not (1 <= len(raw_sv) <= 2):
            raise ValueError("options.sweep_variables must specify 1 or 2 variable names")
        for nm in raw_sv:
            cname = _canonical_var_name(nm)
            if cname in fixed:
                raise ValueError(f"sweep variable {cname!r} is also fixed")
            if cname not in specs:
                # build a default spec for a supported variable on demand
                auto = _auto_variable_specs(project, options, modules, base)
                if cname in auto:
                    specs[cname] = auto[cname]
                else:
                    specs[cname] = _fallback_single_variable_spec(cname, options, base)
            sweep_vars.append(cname)
        if len(set(sweep_vars)) != len(sweep_vars):
            raise ValueError("duplicate sweep variable")
        grid_vars = sweep_vars
    else:
        grid_vars = list(specs.keys())

    # Build per-variable grids.
    axes: list[list[Any]] = []
    for name in grid_vars:
        spec = specs[name]
        if algorithm == "sweep":
            pts = options.get("sweep_points")
            if isinstance(pts, Mapping):
                pts = pts.get(name)
            axes.append(grid_for_var(spec, pts, name))
        else:
            pts = options.get("enumerate_points")
            if isinstance(pts, Mapping):
                pts = pts.get(name)
            axes.append(grid_for_var(spec, pts, name))
    grid_size = 1
    for ax in axes:
        grid_size *= len(ax)
    if grid_size < 1:
        raise ValueError("empty enumeration/sweep grid")
    if grid_size > max_evals:
        raise ValueError(
            f"{algorithm} grid size {grid_size} exceeds max_evaluations={max_evals}; "
            "raise options.max_evaluations or narrow the grid"
        )

    # Baseline values for non-swept variables.
    baseline_all: dict[str, Any] = {}
    for name, spec in list(specs.items()) + list(_auto_variable_specs(project, options, modules, base).items()):
        if name not in baseline_all:
            baseline_all[name] = spec["default"]
    for name in SUPPORTED_VARIABLES:
        if name in base and name not in baseline_all:
            baseline_all[name] = base[name]
    baseline_all.update(fixed)
    baseline_all.update(base.get("_baseline_supported", {}) if isinstance(base.get("_baseline_supported"), dict) else {})

    def resolve_base_value(name: str) -> Any:
        if name in fixed:
            return fixed[name]
        if name in specs:
            return specs[name]["default"]
        if name in base:
            return base[name]
        raise ValueError(f"no baseline value for {name!r}")

    evals: list[tuple[dict[str, Any], list[float] | None]] = []
    history: list[dict[str, Any]] = []
    truncated = False
    # For sweep, non-swept active variables are fixed at baseline (or options.fixed).
    if algorithm == "sweep":
        base_values_other = {}
        for name in specs:
            if name in sweep_vars:
                continue
            base_values_other[name] = resolve_base_value(name)
        for name in fixed:
            base_values_other[name] = fixed[name]
    else:
        base_values_other = {}
        for name in specs:
            if name not in grid_vars:
                base_values_other[name] = resolve_base_value(name)
        for name in fixed:
            base_values_other[name] = fixed[name]

    produced: list[tuple[dict[str, Any], list[float] | None]] = []
    # Cartesian product
    import itertools

    combos = list(itertools.product(*axes)) if axes else [()]
    # For enumerate, evaluation order is deterministic product; apply a seeded
    # shuffle only if requested (default deterministic product order).
    for combo in combos:
        values = dict(base_values_other)
        raw_genes = []
        for name, val in zip(grid_vars, combo):
            values[name] = int(val) if specs[name]["type"] == "integer" else (float(val) if specs[name]["type"] != "categorical" else val)
        # encode genes for records
        genes = []
        for name in specs:
            if name in values:
                genes.append(_encode_value(values[name], specs[name]))
            else:
                genes.append(0.0)
        repaired, repairs = _repair_values(values, specs, fixed, ctx, options)
        try:
            rec = cache.evaluate(repaired, genes)
        except _BudgetReached:
            truncated = True
            warnings.append("max_evaluations reached during enumerate/sweep; remaining grid points skipped")
            break
        # annotate repairs (keep first non-empty repair evidence for cache-shared designs)
        if repairs:
            rec["repairs"] = repairs
        elif "repairs" not in rec:
            rec["repairs"] = []
        produced.append((rec["values"], [float(g) for g in genes]))
        evals.append((rec["values"], [float(g) for g in genes]))
        if len(evals) % max(1, min(25, len(combos))) == 0 or len(evals) == len(combos):
            feas_n = sum(1 for r in cache.archive if r["eval"].get("feasible"))
            history.append(
                {
                    "generation": len(history),
                    "phase": algorithm,
                    "evaluations": cache.calls,
                    "grid_points_total": len(combos),
                    "grid_points_done": len(evals),
                    "feasible_unique": feas_n,
                    "min_violation": _clean_float(min((r["eval"].get("violation", 0.0) for r in cache.archive), default=None)),
                }
            )
    return evals, history, truncated, warnings, grid_size


def _domain_nsga2_fitness_factory(
    cache: _EvaluatorCache,
    specs: Mapping[str, Mapping[str, Any]],
    fixed: Mapping[str, Any],
    ctx: dict[str, Any],
    options: dict[str, Any],
    active_names: Sequence[str],
    max_evaluations: int,
    budget_offset: int = 0,
) -> Callable[[np.ndarray], tuple[list[float], float, dict[str, Any]]]:
    names = list(specs.keys())
    fixed_items = dict(fixed)

    def decode_genes(genes: np.ndarray) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        values = dict(fixed_items)
        for nm, g in zip(names, genes):
            values[nm] = _decode_gene(float(g), specs[nm])
        repaired, repairs = _repair_values(values, specs, fixed, ctx, options)
        return repaired, repairs

    def fitness(genes: np.ndarray) -> tuple[list[float], float, dict[str, Any]]:
        values, repairs = decode_genes(genes)
        remaining = max_evaluations - budget_offset
        if cache.calls >= remaining:
            raise _BudgetReached()
        rec = cache.evaluate(values, [float(x) for x in genes], enforce_budget=True)
        rec["repairs"] = repairs
        ev = rec["eval"]
        vec = _objective_vector_from_eval(ev, active_names)
        violation = float(ev.get("violation", 0.0))
        if vec is None:
            # active objective unavailable for this candidate -> infeasible candidate
            vec = [1.0e9] * len(active_names)
            violation = max(violation, 1.0)
            rec["incomplete_objective"] = True
        elif ev.get("evaluation_status") == "FAILED":
            vec = [1.0e9] * len(active_names)
            violation = max(violation, 1.0e6)
        return vec, violation, rec

    return fitness


def _run_domain_bayes(
    project: dict[str, Any],
    options: dict[str, Any],
    modules: dict[str, Any],
    specs: dict[str, dict[str, Any]],
    fixed: dict[str, Any],
    ctx: dict[str, Any],
    cdefs: dict[str, dict[str, Any]],
    active_names: Sequence[str],
    resolved_objs: Sequence[Mapping[str, Any]],
    cache: _EvaluatorCache,
    max_evaluations: int,
    baseline_values: dict[str, Any],
    baseline_genes: list[float],
) -> tuple[list[dict[str, Any]], bool, list[str], str]:
    """ParEGO-style multi-objective GP+EI over normalized design genes."""
    names = list(specs.keys())
    n_vars = len(names)
    rng = np.random.default_rng(options["seed"] + 101)
    warnings: list[str] = []
    directions = [o["direction"] for o in resolved_objs]
    maximize = [d == "maximize" for d in directions]
    truncated = False

    def eval_genes(genes: Sequence[float]) -> dict[str, Any] | None:
        nonlocal truncated
        values = dict(fixed)
        for nm, g in zip(names, genes):
            values[nm] = _decode_gene(float(g), specs[nm])
        repaired, repairs = _repair_values(values, specs, fixed, ctx, options)
        if cache.calls >= max_evaluations:
            truncated = True
            return None
        rec = cache.evaluate(repaired, [float(x) for x in genes], enforce_budget=True)
        if repairs:
            rec["repairs"] = repairs
        elif "repairs" not in rec:
            rec["repairs"] = []
        return rec

    n_init = options.get("bayes_initial")
    if n_init is None:
        n_init = min(max(2 * n_vars, 6), max(2, max_evaluations // 2))
    if isinstance(n_init, bool) or not isinstance(n_init, (int, np.integer)) or int(n_init) < 1:
        raise ValueError("options.bayes_initial must be an integer >= 1")
    n_init = min(int(n_init), max_evaluations)
    # baseline is the first initial sample
    samples: list[dict[str, Any]] = []
    if cache.calls < max_evaluations:
        base_rec = cache.evaluate(baseline_values, baseline_genes, enforce_budget=True)
        base_rec["repairs"] = []
        samples.append(base_rec)
    while len(samples) < n_init and cache.calls < max_evaluations:
        g = rng.random(n_vars)
        rec = eval_genes(g)
        if rec is None:
            break
        samples.append(rec)
    fallback_used = False
    algorithm_effective = "BAYES_PAREGO_GP_EI"
    iteration = 0
    # Each round proposes one candidate; cache hits (finite/discrete spaces) do not
    # consume evaluator budget, so bound rounds explicitly to guarantee termination.
    max_rounds = max(1, max_evaluations)
    while cache.calls < max_evaluations and iteration < max_rounds:
        iteration += 1
        # Build dataset of samples with objectives, compute random-weight scalarisation
        valid: list[tuple[np.ndarray, list[float], float]] = []
        for rec in samples:
            vec = _objective_vector_from_eval(rec["eval"], active_names)
            if vec is None:
                continue
            genes = rec.get("genes") or []
            if len(genes) != n_vars:
                continue
            valid.append((np.asarray(genes, dtype=float), vec, float(rec["eval"].get("violation", 0.0))))
        if not valid:
            g = rng.random(n_vars)
            if eval_genes(g) is None:
                break
            continue
        n_obj = len(active_names)
        w = rng.dirichlet(np.ones(n_obj))
        X = np.vstack([v[0] for v in valid])
        objs = np.asarray([v[1] for v in valid], dtype=float)
        viols = np.asarray([v[2] for v in valid], dtype=float)
        mins = objs.min(axis=0)
        maxs = objs.max(axis=0)
        spans = np.where((maxs - mins) > 0, maxs - mins, 1.0)
        Z = (objs - mins) / spans
        for j, mx in enumerate(maximize):
            if mx:
                Z[:, j] = 1.0 - Z[:, j]
        tcheb = (w * Z).max(axis=1) + 0.05 * (w * Z).sum(axis=1)
        target = np.where(viols <= 1e-12, tcheb, 2.0 + 10.0 * viols)
        chosen: np.ndarray | None = None
        if not fallback_used:
            try:
                model = _fit_gp(X, target, seed=options["seed"] + iteration)
                pool = rng.random((320, n_vars))
                top = np.argsort(target)[: min(3, len(target))]
                local = []
                for _ in range(96):
                    base = X[int(rng.choice(top))]
                    local.append(np.clip(base + rng.normal(0.0, 0.08, size=n_vars), 0.0, 1.0))
                pool = np.vstack([pool, np.asarray(local)])
                mu, std = _gp_predict(model, pool)
                ei = _expected_improvement(mu, std, float(np.min(target)))
                order = np.argsort(-ei)
                for idx in order:
                    cand = pool[int(idx)]
                    if np.min(np.linalg.norm(X - cand, axis=1)) > 1e-6:
                        chosen = cand
                        break
                if chosen is None:
                    chosen = pool[int(order[0])]
            except Exception as exc:
                fallback_used = True
                algorithm_effective = "BAYES_FALLBACK_RANDOM_SEARCH"
                warnings.append(
                    f"GP/EI unavailable at iteration {iteration} ({type(exc).__name__}: {exc}); "
                    "falling back to seeded random/local search for remaining iterations."
                )
        if chosen is None:
            if rng.random() < 0.5:
                base = X[int(np.argmin(target))]
                chosen = np.clip(base + rng.normal(0.0, 0.12, size=n_vars), 0.0, 1.0)
            else:
                chosen = rng.random(n_vars)
        calls_before = cache.calls
        rec = eval_genes(chosen)
        if rec is None:
            break
        samples.append(rec)
        if cache.calls == calls_before:
            # A duplicate proposal; bounded rounds above guarantee termination.
            continue
    return samples, truncated, warnings, algorithm_effective


# ===========================================================================
# Final result assembly (pareto, ranking, files)
# ===========================================================================


def _build_final_result(
    project: dict[str, Any],
    options: dict[str, Any],
    modules: dict[str, Any],
    base: Mapping[str, Any],
    specs: dict[str, dict[str, Any]],
    fixed: dict[str, Any],
    ctx: dict[str, Any],
    cdefs: dict[str, dict[str, Any]],
    cache: _EvaluatorCache,
    active_names: list[str],
    resolved_objs: list[dict[str, Any]],
    catalog: list[dict[str, Any]],
    algorithm: str,
    algorithm_effective: str,
    seed: int,
    elapsed_s: float,
    history: list[dict[str, Any]],
    warnings: list[str],
    assumptions: list[str],
    truncated: bool,
    baseline_record: dict[str, Any] | None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    extra = dict(extra or {})
    directions = [o["direction"] for o in resolved_objs]
    maximize = [d == "maximize" for d in directions]
    weights = [float(o["weight"]) for o in resolved_objs]

    # Evaluate all archive entries into candidate records with objective vectors & feasibility.
    feasible_candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_obj: dict[tuple[float, ...], dict[str, Any]] = {}
    duplicate_groups: dict[tuple[float, ...], list[str]] = {}
    for rec in cache.archive:
        ev = rec["eval"]
        vec = _objective_vector_from_eval(ev, active_names)
        is_feas = bool(ev.get("feasible")) and vec is not None and ev.get("evaluation_status") != "FAILED"
        if not is_feas:
            failed = []
            if ev.get("error"):
                failed.append(f"evaluation_error: {ev['error']}")
            for c in ev.get("constraints", []):
                if c.get("status") == "FAIL":
                    failed.append(f"{c.get('name')}: {c.get('detail') or c.get('value')}")
            if vec is None:
                failed.append("active objective unavailable")
            rejected.append(
                {
                    "id": rec.get("id"),
                    "variables": _jsonable(rec.get("values")),
                    'geometry_hash': ev.get('geometry_hash'), 'metrics': ev.get('metrics', {}),
                    "violation": _clean_float(ev.get("violation")),
                    "feasible": False,
                    "failed_constraints": failed[:10],
                    "evaluation_status": ev.get("evaluation_status"),
                    "error": ev.get("error"),
                    "reasons": _jsonable(ev.get("metrics", {}).get("via_rejection_reasons", []))
                    if isinstance(ev.get("metrics"), Mapping)
                    else [],
                    "high_fidelity_review_required": True,
                    "hardware": HARDWARE,
                }
            )
            continue
        cand = _candidate_record(rec, active_names, resolved_objs, cdefs)
        repairs = rec.get("repairs")
        if repairs:
            cand["repairs"] = _jsonable(repairs)
        key = tuple(round(float(x), 10) for x in vec)
        duplicate_groups.setdefault(key, []).append(str(cand["id"]))
        if key in seen_obj:
            # keep representative with fewer repairs / earlier id deterministic
            prev = seen_obj[key]
            if len(cand.get("repairs", [])) < len(prev.get("repairs", [])):
                seen_obj[key] = cand
            continue
        seen_obj[key] = cand
    # Deduplicate identical objective vectors deterministically before Pareto.
    unique_feasible = list(seen_obj.values())
    for c in unique_feasible:
        key = tuple(round(float(x), 10) for x in c["objective_vector"])
        c["equivalent_objective_duplicates"] = max(0, len(duplicate_groups.get(key, [])) - 1)

    # Non-dominated front among unique feasible candidates.
    pareto: list[dict[str, Any]] = []
    if unique_feasible:
        objs = [c["objective_vector"] for c in unique_feasible]
        idx = pareto_front_indices(objs, maximize)
        pareto = [unique_feasible[i] for i in idx]
        # deterministic ordering by objective vector
        pareto.sort(key=lambda c: tuple(round(float(x), 12) for x in c["objective_vector"]))
    # Preference scores: normalise over Pareto front (fallback to all feasible if no pareto).
    ref_set = pareto if pareto else unique_feasible
    unweighted = (project.get('routing') == 'winding_board' and not options.get('objective_weights')
                  and not any(isinstance(o, dict) and 'weight' in o for o in options.get('objectives') or []))
    scores_ref = ([0.] * len(ref_set) if unweighted else
                  _compute_preference_scores([c["objective_vector"] for c in ref_set], directions, weights))
    if pareto:
        for c, s in zip(pareto, scores_ref):
            c["score"] = _clean_float(round(s, 12))
        # rank feasible candidates using scores normalized against pareto ranges
        pareto_scores = {c["id"]: c["score"] for c in pareto}
        pareto_ranked = sorted(pareto, key=lambda c: (c["score"], c["id"]))
        for r, c in enumerate(pareto_ranked, 1):
            c["rank"] = r
        # Pareto list is presented in preference-rank order (best first) for CSV/plot/API.
        pareto[:] = list(pareto_ranked)
        # dominated feasible candidates (for candidates list)
        pareto_ids = {c["id"] for c in pareto}
        dominated = [c for c in unique_feasible if c["id"] not in pareto_ids]
        if dominated:
            # normalise dominated values against pareto min/max for scoring
            n_obj = len(active_names)
            mins = [min(c["objective_vector"][j] for c in pareto) for j in range(n_obj)]
            maxs = [max(c["objective_vector"][j] for c in pareto) for j in range(n_obj)]
            for c in dominated:
                z = []
                for j, v in enumerate(c["objective_vector"]):
                    rngj = maxs[j] - mins[j]
                    if rngj <= 0:
                        z.append(0.0)
                    else:
                        zn = (v - mins[j]) / rngj
                        if directions[j] == "maximize":
                            zn = 1.0 - zn
                        z.append(max(0.0, zn))
                tw = sum(weights)
                c["score"] = _clean_float(round(sum((weights[j] / tw) * z[j] for j in range(n_obj)), 12))
            dominated.sort(key=lambda c: (c["score"], c["id"]))
            for r, c in enumerate(dominated, len(pareto_ranked) + 1):
                c["rank"] = r
        candidates_sorted = pareto_ranked + dominated
        if unweighted:
            for candidate in candidates_sorted:
                candidate['score'] = None
        selected = copy.deepcopy(pareto_ranked[0])
        selected['selection_basis'] = 'representative_by_id' if unweighted else 'preference' 
    else:
        candidates_sorted = []
        selected = None
    if selected is not None:
        ok = True
        status = "PARETO_READY_RESEARCH_ONLY"
        if any(c.get("error") for c in rejected) or truncated or cache.fallback_count:
            # still ok; warnings carry caveats
            pass
    else:
        ok = False
        status = "NO_FEASIBLE_CANDIDATE"

    # Ranking summary
    ranking = [
        {
            "rank": c["rank"],
            "candidate_id": c["id"],
            "score": c["score"],
            "objectives": dict(c["objectives"]),
            "variables": dict(c["variables"]),
            "feasible": True,
            "high_fidelity_review_required": True,
            "hardware": HARDWARE,
        }
        for c in candidates_sorted[: max(len(pareto), 10)]
    ]

    # Pareto objective ranges per active objective
    for entry in catalog:
        if entry["active"] and pareto:
            nm = entry["name"]
            vals = [c["objectives"][nm] for c in pareto if c["objectives"].get(nm) is not None]
            if vals:
                entry["pareto_range"] = {"min": min(vals), "max": max(vals)}

    # Evaluator metadata
    modules_available = {name: modules.get(name) is not None for name in STUDIO_MODULE_NAMES}
    module_errors = {name: modules.get(f"{name}__error") for name in STUDIO_MODULE_NAMES if modules.get(f"{name}__error")}
    used_sources: dict[str, int] = {}
    for rec in cache.archive:
        for k, v in (rec["eval"].get("metric_sources") or {}).items():
            key = f"{k}:{v}"
            used_sources[key] = used_sources.get(key, 0) + 1
    if options["evaluator"] == "fast_l0":
        ev_name = EVALUATOR_FAST_VERSION
    elif cache.evaluator_counts.get(EVALUATOR_STUDIO_VERSION, 0) == len(cache.archive) and cache.archive:
        ev_name = EVALUATOR_STUDIO_VERSION
    elif cache.evaluator_counts.get(EVALUATOR_FAST_VERSION, 0) == len(cache.archive) and cache.archive:
        ev_name = EVALUATOR_FAST_VERSION
    else:
        ev_name = "MIXED_STUDIO_AND_L0_FAST_FALLBACK"
    evaluator = {
        "name": ev_name,
        "version": OPTIMIZER_VERSION,
        "source": (
            "planarmag.studio.{design_theory,winding_designer,via_designer,termination_designer,loss_analyzer,thermal_coupled} "
            f"or inline {EVALUATOR_FAST_VERSION}"
        ),
        "forced_fast_l0": options["evaluator"] == "fast_l0",
        "modules_available": modules_available,
        "module_import_errors": module_errors,
        "candidate_evaluator_counts": cache.evaluator_counts,
        "fallback_candidates": cache.fallback_count,
        "metric_source_counts": used_sources,
        "notes": [
            "优先调用 Studio 模块；缺失/异常时回退到与 design_theory/via_designer 公式一致的内联 L0 快速评估器并标注",
            "L0_FAST_EVALUATOR 只做 L0 解析（B_pk/Lm/铜箔 J/Dowell 经典 F_R/过孔圆柱孔壁 R；磁芯损耗仅显式 Steinmetz；不含端接/热/DRC/绝缘）",
            "所有评估器均为解析/经验快速模型，不是 FEM/电路/热求解器",
        ],
    }

    # Fixed gap note etc.
    fixed_info = {}
    for name, val in fixed.items():
        fixed_info[name] = {"value": val, "source": "options.fixed"}
    if "gap_m" not in specs and "gap_m" in base and _target_lm_h(project, options) is None:
        fixed_info.setdefault(
            "gap_m",
            {
                "value": base.get("gap_m"),
                "source": "project.core.gap_m (fixed)",
                "reason": "未提供 target_lm_h 且 L0 Dowell 无经验证气隙边缘损耗模型，gap_m 不参与目标/硬约束，故保持项目基准值不参与搜索",
            },
        )
    if "layer_sequence" not in specs:
        fixed_info.setdefault(
            "layer_sequence",
            {
                "value": base.get("layer_sequence"),
                "source": "project.winding.layer_sequence (fixed)",
                "reason": "L0 经典 Dowell 回退不区分层序；默认不将中性层序变量纳入搜索，可用 options.include_layer_sequence 或 options.variables 启用",
            },
        )
    if "via_type" not in specs:
        fixed_info.setdefault(
            "via_type",
            {
                "value": base.get("via_type"),
                "source": "project.vias.type (fixed)",
                "reason": "默认固定为项目过孔类型；可用 options.include_via_type 或 options.variables 启用盲/埋孔类型筛选",
            },
        )

    bounds: dict[str, Any] = {}
    variables_meta: list[dict[str, Any]] = []
    for name, spec in specs.items():
        vm = {
            "name": name,
            "type": spec["type"],
            "unit": spec.get("unit", ""),
            "description": spec.get("description", ""),
            "default": _jsonable(spec.get("default")),
        }
        if spec["type"] == "continuous":
            vm["lower"] = float(spec["lower"])
            vm["upper"] = float(spec["upper"])
            bounds[name] = {"type": "continuous", "lower": float(spec["lower"]), "upper": float(spec["upper"]), "unit": spec.get("unit", "")}
        else:
            vals = _normalize_values(spec)
            vm["values"] = _jsonable(vals)
            bounds[name] = {"type": spec["type"], "values": _jsonable(vals), "unit": spec.get("unit", "")}
        variables_meta.append(vm)

    # Constraints result: definitions + optimizer budget status + baseline inherited warnings.
    constraints_out: list[dict[str, Any]] = []
    for d in cdefs.values():
        dd = dict(d)
        if dd["name"] == "max_evaluations":
            dd["status"] = "ENFORCED"
            dd["limit"] = cache.max_evaluations
            dd["used"] = cache.calls
            dd["satisfied"] = cache.calls <= cache.max_evaluations
        constraints_out.append(dd)

    # Aggregate warnings and assumptions (dedupe, preserve order).
    all_warnings: list[str] = []
    for w in list(warnings):
        if w and w not in all_warnings:
            all_warnings.append(w)
    for rec in cache.archive[:1]:
        for w in rec["eval"].get("warnings", []):
            if w not in all_warnings:
                all_warnings.append(w)
    # Include representative candidate warnings (extrapolation, thermal etc.)
    for key in ("core_loss_extrapolated", "temperature_rise_k"):
        pass
    if baseline_record is not None:
        for w in baseline_record["eval"].get("warnings", []):
            if w not in all_warnings:
                all_warnings.append(w)
    if selected is not None and selected["evaluator"] != EVALUATOR_STUDIO_VERSION:
        note = f"selected candidate evaluator={selected['evaluator']} (not high-fidelity)"
        if note not in all_warnings:
            all_warnings.append(note)
    if truncated:
        all_warnings.append("evaluation budget reached before requested generations completed (truncated=True)")
    if not pareto:
        all_warnings.append("no feasible candidate satisfied all evaluable hard constraints; no recommendation is returned (selected=None)")
    if any(not e["available"] for e in catalog):
        for e in catalog:
            if not e["available"]:
                reason = str(e.get("reason") or "")
                if len(reason) > 260:
                    reason = reason[:257] + "..."
                wmsg = f"objective {e['name']} is N/A: {reason}"
                if wmsg not in all_warnings:
                    all_warnings.append(wmsg)

    all_assumptions: list[str] = []
    for a in list(assumptions):
        if a and a not in all_assumptions:
            all_assumptions.append(a)
    base_assumptions = [
        "研究用途/教学示例筛选：硬件 NOT_RELEASED；所有候选均非最终设计，必须完成 FEMM/Maxwell/PLECS/热/绝缘/实验高精度复核",
        "未调用 FEMM/Maxwell/PLECS 等求解器、RPC 或网络；无求解器结果/收敛证据",
        "未提供 target_lm_h 时不约束 Lm；漏感无验证模型，保持 UNVERIFIED 且不作为硬约束",
        "绝缘/耐压/爬电/局放与板厂 DFM 未建模，仅显式边界说明（UNVERIFIED）",
        "Pareto 非支配性基于目标向量（不使用权重的支配关系）；权重与归一化仅用于最终偏好排序",
    ]
    for a in base_assumptions:
        if a not in all_assumptions:
            all_assumptions.append(a)
    if any("core_scale" in specs or "ae_m2" in specs for _ in [0]):
        all_assumptions.append(
            "参数化磁芯几何相似缩放显式假设：s=core_scale（或 sqrt(Ae/Ae0)）；Ae, Aw ∝ s^2；Le, MLT ∝ s；Ve ∝ s^3；"
            "窗口按正方形假设 宽度≈sqrt(Aw)；mean_turn_length_m 随 s 缩放；该假设为教学参数化，不是厂商磁芯数据"
        )
    if "foil_width_m" in specs:
        all_assumptions.append(
            f"箔宽窗口适配显式假设：foil_width_m <= window_fill_factor*sqrt(core.aw_m2)*s（默认 fill=0.8），越界在评估前夹紧修复；窗口正方形假设"
        )
    if "secondary_turns" in specs and "primary_turns" in specs:
        all_assumptions.append(
            "匝数约束/修复：按名义匝比 target（options.turns_ratio_target 或 Vin/Vout）将 primary_turns 修复为 round(target*secondary_turns)（若在允许离散集内），然后校验相对容差"
        )
    if "secondary_termination" in specs and modules.get("termination_designer") is not None:
        all_assumptions.append(
            '原边 C4 和副边端接均通过硬约束才可入选。孔壁按理想均流初筛，峰均比为直流导轨敏感度，待三维复核。'
        )
    if _cost_model(project, options):
        all_assumptions.append(
            "成本目标仅在项目/选项提供显式成本系数时计算：base_cost + core_cost_per_m3*Ve + copper_cost_per_m3*(绕组铜体积+过孔孔壁铜体积) + via_cost_each*N_via + termination_cost；未提供的系数项不参与（不编造）"
        )
    if options.get("core_loss_allow_extrapolation", options.get("allow_core_loss_extrapolation", False)):
        all_assumptions.append(
            "已显式启用磁芯损耗 Steinmetz 域外推（options.core_loss_allow_extrapolation=True）：core loss 标为 COMPUTED_WITH_EXTRAPOLATION/UNVERIFIED，仅研究趋势，必须由厂商数据/实测复核"
        )
    # Append candidate assumptions from selected/baseline (limited)
    if selected is not None:
        for a in selected.get("assumptions", []):
            if a not in all_assumptions:
                all_assumptions.append(a)
    all_assumptions = all_assumptions[:40]

    files: dict[str, Any] = {"output_dir": None, "result_json": None, "pareto_csv": None, "pareto_png": None}
    result: dict[str, Any] = {
        "ok": bool(ok),
        "status": status,
        "algorithm": algorithm,
        "algorithm_effective": algorithm_effective,
        "optimizer_version": OPTIMIZER_VERSION,
        "seed": int(seed),
        "elapsed_s": _clean_float(round(float(elapsed_s), 4)),
        "evaluations": int(cache.calls),
        "evaluations_cached": int(cache.cache_hits),
        "evaluations_failed": int(cache.failed),
        "truncated": bool(truncated),
        "grid_size": extra.get("grid_size"),
        "population": extra.get("population"),
        "generations_requested": extra.get("generations_requested"),
        "generations_completed": extra.get("generations_completed"),
        "evaluator": _jsonable(evaluator),
        "variables": variables_meta,
        "bounds": bounds,
        "fixed": _jsonable(fixed_info),
        "supported_variables": list(SUPPORTED_VARIABLES),
        "objectives": catalog,
        "constraints": constraints_out,
        "pareto": pareto,
        "pareto_size": len(pareto),
        "candidates": candidates_sorted,
        'rejected': rejected,
        "rejected_count": len(rejected),
        "selected": selected,
        "ranking": ranking,
        "preference": {
            "method": "nondominated_id_order" if unweighted else "weighted_sum_minmax_over_pareto",
            "weights": {} if unweighted else {o["name"]: o["weight"] for o in resolved_objs},
            "normalized_weights": {} if unweighted else {o["name"]: o["normalized_weight"] for o in resolved_objs},
            "directions": {o["name"]: o["direction"] for o in resolved_objs},
            "note": "无权重时按编号展示前沿；首项用于回读。" if unweighted else "按指定偏好排列前沿。",
        },
        "history": history,
        "files": files,
        "warnings": all_warnings,
        "assumptions": all_assumptions,
        "limitations": [
            "L0/L1 解析/模块快速评估（Dowell 1-D、解析磁芯 Steinmetz、1-D 集总热、DC 端接/过孔）；不含 2-D/3-D 场、有限宽端部、气隙边缘场、电流拥挤、谐波波形（默认正弦）与温度耦合",
            "磁芯损耗数据域外推（若启用）为 UNVERIFIED；温升仅在显式 Rth 提供时为 L0 估算；成本/尺寸/绝缘/制造假设为显式简化",
            "Pareto 前沿为有限评估预算下的启发式近似，不保证全局最优；不同算法/种子/预算结果可能不同",
            "所有候选仍需 FEMM/Maxwell/PLECS/热/绝缘/实验高精度复核，不得作为最终设计或制造放行依据",
        ],
        "high_fidelity_review_required": True,
        "review_status": "HIGH_FIDELITY_REVIEW_REQUIRED",
        "review_requirements": list(REVIEW_REQUIREMENTS),
        "hardware": HARDWARE,
        "not_for_fabrication": True,
        "released_for_design": False,
        "provenance": {
            "module": "planarmag.studio.optimizer",
            "version": OPTIMIZER_VERSION,
            "evaluator": ev_name,
            "solver_invoked": False,
            "rpc_or_network_invoked": False,
            "hardware": HARDWARE,
            "source_tier": "L0_L1_ANALYTICAL_ONLY",
            "high_fidelity_review_required": True,
        },
    }
    if extra.get("surrogate"):
        result["surrogate"] = _jsonable(extra["surrogate"])
    if extra.get("bayes"):
        result["bayes"] = _jsonable(extra["bayes"])
    if extra.get("baseline"):
        result["baseline"] = _jsonable(extra["baseline"])
    # JSON-safety pass (non-finite -> None)
    return _jsonable(result)


# ===========================================================================
# Artifacts: CSV / JSON / PNG
# ===========================================================================


def _pareto_csv_columns(result: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    var_cols = [f"var_{v['name']}" for v in result.get("variables", [])]
    obj_cols = [f"obj_{o['name']}" for o in result.get("objectives", []) if o.get("active")]
    metric_cols = [
        "metric_b_pk_t",
        "metric_turns_ratio",
        "metric_lm_h",
        "metric_j_foil_primary_a_mm2",
        "metric_j_foil_secondary_a_mm2",
        "metric_j_via_mean_a_mm2",
        "metric_p_cu_w",
        "metric_p_core_w",
        "metric_p_via_w",
        "metric_p_term_w",
        "metric_core_loss_status",
        "metric_core_loss_extrapolated",
        "metric_thermal_status",
        "metric_temperature_rise_k",
        "metric_termination_scheme",
        "metric_cost",
        "metric_s_eff",
    ]
    base_cols = ["rank", "candidate_id", "score", "violation", "feasible", "evaluator"]
    tail_cols = [
        "constraints_summary",
        "repairs",
        "high_fidelity_review_required",
        "review_status",
        "hardware",
        "disclaimer",
    ]
    return base_cols + var_cols + obj_cols + metric_cols + tail_cols, var_cols + obj_cols + metric_cols


def _csv_cell(value: Any) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return "N/A"
        # compact but round-trip precise
        return f"{value:.12g}"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(_jsonable(value), ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _write_pareto_csv(result: Mapping[str, Any], path: Path) -> None:
    columns, _ = _pareto_csv_columns(result)
    pareto = result.get("pareto", [])
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for c in pareto:
            row = []
            metrics = c.get("metrics", {})
            csum = ";".join(
                f"{x.get('name')}={x.get('status')}"
                + (f"({x.get('value')})" if x.get("value") is not None else "")
                for x in c.get("constraints", [])
            )
            for col in columns:
                if col == "rank":
                    row.append(_csv_cell(c.get("rank")))
                elif col == "candidate_id":
                    row.append(_csv_cell(c.get("id")))
                elif col == "score":
                    row.append(_csv_cell(c.get("score")))
                elif col == "violation":
                    row.append(_csv_cell(c.get("violation")))
                elif col == "feasible":
                    row.append(_csv_cell(bool(c.get("feasible"))))
                elif col == "evaluator":
                    row.append(_csv_cell(c.get("evaluator")))
                elif col.startswith("var_"):
                    name = col[4:]
                    row.append(_csv_cell(c.get("variables", {}).get(name)))
                elif col.startswith("obj_"):
                    name = col[4:]
                    row.append(_csv_cell(c.get("objectives", {}).get(name)))
                elif col.startswith("metric_"):
                    name = col[7:]
                    row.append(_csv_cell(metrics.get(name)))
                elif col == "constraints_summary":
                    row.append(csum)
                elif col == "repairs":
                    row.append(_csv_cell(c.get("repairs", [])))
                elif col == "high_fidelity_review_required":
                    row.append(_csv_cell(bool(c.get("high_fidelity_review_required", True))))
                elif col == "review_status":
                    row.append(_csv_cell(c.get("review_status")))
                elif col == "hardware":
                    row.append(_csv_cell(c.get("hardware", HARDWARE)))
                elif col == "disclaimer":
                    row.append(_csv_cell(c.get("disclaimer")))
                else:
                    row.append("")
            writer.writerow(row)


def _plot_pareto(result: Mapping[str, Any], path: Path) -> list[str]:
    """Write Pareto plot (2D/3D scatter and/or parallel coordinates) with matplotlib Agg."""
    warns: list[str] = []
    active = [o for o in result.get("objectives", []) if o.get("active")]
    pareto = result.get("pareto", [])
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        warns.append(f"matplotlib unavailable; pareto.png skipped ({type(exc).__name__}: {exc})")
        return warns
    n_obj = len(active)
    names = [o["name"] for o in active]
    units = [o.get("unit", "") for o in active]
    labels = [
        f"{o['name']} [{o.get('unit', '')}]".replace(" [1]", "").replace(" []", "")
        for o in active
    ]
    title = "Pareto front (research only; hardware NOT_RELEASED; high-fidelity review required)"
    if not pareto or n_obj == 0:
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.axis("off")
        ax.text(0.5, 0.5, "No feasible Pareto solutions\n(research only - hardware NOT_RELEASED)", ha="center", va="center", fontsize=13)
        fig.suptitle(title)
        fig.tight_layout()
        fig.savefig(path, dpi=140)
        plt.close(fig)
        return warns

    def col(name: str) -> list[float]:
        return [float(c["objectives"][name]) for c in pareto]

    try:
        if n_obj == 1:
            fig, ax = plt.subplots(figsize=(8, 4.5))
            vals = col(names[0])
            ax.scatter(range(len(vals)), vals, c="#1f77b4", label="Pareto points")
            ax.set_xlabel("Pareto index")
            ax.set_ylabel(labels[0])
            ax.grid(True, alpha=0.3)
            ax.legend()
            fig.suptitle(title)
            fig.tight_layout()
        elif n_obj == 2:
            fig, axes = plt.subplots(1, 2, figsize=(12, 4.8))
            x, y = col(names[0]), col(names[1])
            sc = axes[0].scatter(x, y, c=range(len(x)), cmap="viridis", s=45, edgecolors="k", linewidths=0.4)
            order = sorted(range(len(x)), key=lambda i: (x[i], y[i]))
            axes[0].plot([x[i] for i in order], [y[i] for i in order], "--", color="gray", lw=0.8, alpha=0.6)
            axes[0].set_xlabel(labels[0])
            axes[0].set_ylabel(labels[1])
            axes[0].set_title("Pareto scatter")
            axes[0].grid(True, alpha=0.3)
            # parallel coordinates
            for i in range(len(x)):
                axes[1].plot([0, 1], [x[i], y[i]], color=plt.cm.viridis(i / max(1, len(x) - 1)), alpha=0.7)
            axes[1].set_xticks([0, 1])
            axes[1].set_xticklabels([names[0], names[1]])
            axes[1].set_title("Parallel coordinates")
            axes[1].grid(True, alpha=0.3)
            fig.suptitle(title)
            fig.tight_layout()
        elif n_obj == 3:
            fig = plt.figure(figsize=(13, 9.5))
            ax0 = fig.add_subplot(2, 2, 1)
            x, y, z = col(names[0]), col(names[1]), col(names[2])
            sc = ax0.scatter(x, y, c=z, cmap="viridis", s=50, edgecolors="k", linewidths=0.4)
            ax0.set_xlabel(labels[0])
            ax0.set_ylabel(labels[1])
            ax0.set_title("Projection: obj1 vs obj2 (color=obj3)")
            ax0.grid(True, alpha=0.3)
            cb = fig.colorbar(sc, ax=ax0)
            cb.set_label(labels[2])
            ax1 = fig.add_subplot(2, 2, 2)
            sc1 = ax1.scatter(x, z, c=y, cmap="plasma", s=50, edgecolors="k", linewidths=0.4)
            ax1.set_xlabel(labels[0])
            ax1.set_ylabel(labels[2])
            ax1.set_title("Projection: obj1 vs obj3 (color=obj2)")
            ax1.grid(True, alpha=0.3)
            cb1 = fig.colorbar(sc1, ax=ax1)
            cb1.set_label(labels[1])
            ax2 = fig.add_subplot(2, 2, 3, projection="3d")
            ax2.scatter(x, y, z, c=z, cmap="viridis", s=35, depthshade=True)
            ax2.set_xlabel(labels[0])
            ax2.set_ylabel(labels[1])
            ax2.set_zlabel(labels[2])
            ax2.set_title("3D Pareto scatter")
            ax3 = fig.add_subplot(2, 2, 4)
            # parallel coordinates normalised per objective
            raw = [col(n) for n in names]
            norm_vals = []
            for j, vals in enumerate(raw):
                lo, hi = min(vals), max(vals)
                norm_vals.append([(v - lo) / (hi - lo) if hi > lo else 0.5 for v in vals])
            for i in range(len(pareto)):
                ax3.plot([0, 1, 2], [norm_vals[j][i] for j in range(3)], alpha=0.6, color=plt.cm.viridis(i / max(1, len(pareto) - 1)))
            ax3.set_xticks([0, 1, 2])
            ax3.set_xticklabels(names, rotation=10)
            ax3.set_ylabel("normalised value (0=best per axis for min)")
            ax3.set_title("Parallel coordinates (normalised)")
            ax3.grid(True, alpha=0.3)
            fig.suptitle(title)
            fig.tight_layout()
        else:
            fig = plt.figure(figsize=(13, 8.5))
            ax0 = fig.add_subplot(1, 2, 1)
            sc = ax0.scatter(col(names[0]), col(names[1]), c=col(names[2]), cmap="viridis", s=45, edgecolors="k", linewidths=0.4)
            ax0.set_xlabel(labels[0])
            ax0.set_ylabel(labels[1])
            ax0.set_title("Projection: first two objectives")
            ax0.grid(True, alpha=0.3)
            cb = fig.colorbar(sc, ax=ax0)
            cb.set_label(labels[2])
            ax1 = fig.add_subplot(1, 2, 2)
            raw = [col(n) for n in names]
            norm_vals = []
            for j, vals in enumerate(raw):
                lo, hi = min(vals), max(vals)
                norm_vals.append([(v - lo) / (hi - lo) if hi > lo else 0.5 for v in vals])
            xs = list(range(n_obj))
            for i in range(len(pareto)):
                ax1.plot(xs, [norm_vals[j][i] for j in range(n_obj)], alpha=0.5, color=plt.cm.viridis(i / max(1, len(pareto) - 1)))
            ax1.set_xticks(xs)
            ax1.set_xticklabels(names, rotation=15)
            ax1.set_ylabel("normalised value")
            ax1.set_title(f"Parallel coordinates ({n_obj} objectives)")
            ax1.grid(True, alpha=0.3)
            fig.suptitle(title)
            fig.tight_layout()
        fig.savefig(path, dpi=150)
        plt.close(fig)
    except Exception as exc:
        try:
            plt.close("all")
        except Exception:
            pass
        warns.append(f"pareto.png plotting failed ({type(exc).__name__}: {exc})")
    return warns


def _write_artifacts(result: dict[str, Any], output_dir: str | Path) -> None:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "result.json"
    csv_path = out_dir / "pareto.csv"
    png_path = out_dir / "pareto.png"
    result["files"] = {
        "output_dir": str(out_dir.resolve()),
        "result_json": str(json_path.resolve()),
        "pareto_csv": str(csv_path.resolve()),
        "pareto_png": str(png_path.resolve()),
    }
    _write_pareto_csv(result, csv_path)
    plot_warnings = _plot_pareto(result, png_path)
    if plot_warnings:
        for w in plot_warnings:
            if w not in result["warnings"]:
                result["warnings"].append(w)
        if not png_path.exists() or png_path.stat().st_size == 0:
            result["files"]["pareto_png"] = None
    payload = json.dumps(result, ensure_ascii=False, indent=1, allow_nan=False)
    json_path.write_text(payload, encoding="utf-8")


# ===========================================================================
# Public API
# ===========================================================================


def optimize_design(project: dict, options: dict | None = None) -> dict:
    """Run a multi-objective automatic design exploration on top of Studio L0/L1 modules.

    Parameters
    ----------
    project:
        Project mapping (e.g. ``projects/V1-STUDIO-DEMO/project.json``).  Never mutated.
    options:
        Optional configuration.  See ``docs/v1/optimizer.md``.  Important keys:
        ``algorithm`` (``enumerate``, ``sweep``, ``ga``/``nsga2``, ``bayes``,
        ``surrogate``), ``evaluator`` (``auto``/``studio``/``fast_l0``),
        ``population``, ``generations``, ``max_evaluations``, ``seed``,
        ``variables``, ``fixed``, ``objectives``, ``sweep_variables``,
        ``core_loss_allow_extrapolation``, ``core_loss_record_id``,
        ``output_dir``, ``cost_model``.

    Returns
    -------
    dict
        JSON-safe result with stable keys ``ok, status, algorithm, variables,
        bounds, objectives, constraints, evaluations, pareto, candidates,
        selected, history, files, warnings, assumptions,
        high_fidelity_review_required, hardware`` plus provenance and metadata.
        Invalid caller input raises ``ValueError``; per-candidate evaluation
        failures become infeasible records and never crash the run.
        Hardware is always ``NOT_RELEASED`` and every candidate requires
        high-fidelity review.
    """
    t_start = time.perf_counter()
    project, options = _validate_common_inputs(project, options)
    if project.get('design_schema') == 'PM-V1-R2' or project.get('routing') == 'winding_board':
        from .design_state import normalize_project
        project = normalize_project(project)
    algorithm = options["algorithm"]
    modules = _import_studio_modules()
    base = _baseline_values(project, modules, options)
    base["_baseline_supported"] = {k: v for k, v in base.items() if k in SUPPORTED_VARIABLES}
    specs, fixed = _resolve_variable_specs(project, options, modules, base)
    if not specs:
        raise ValueError("no active design variables remain after applying options.fixed")
    winding0 = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    ctx = _extract_core_context(project, winding0)
    ctx["baseline_sequence"] = base.get("layer_sequence")
    ctx["baseline_primary_turns"] = base.get("primary_turns")
    ctx["baseline_secondary_turns"] = base.get("secondary_turns")
    ctx["turns_ratio_target"] = _turns_ratio_target(project, options)
    ctx["baseline_termination"] = base.get("secondary_termination")
    ctx["baseline_termination_primary"] = base.get("_termination_primary_id")
    cdefs_list, cdefs = _constraint_definitions(project, options, modules, base)
    algo_opts = _resolve_eval_algo_options(project, options, algorithm, len(specs))
    max_evals = algo_opts["max_evaluations"]
    if "max_evaluations" in cdefs:
        cdefs["max_evaluations"]["limit"] = max_evals
    force_fast = options["evaluator"] == "fast_l0"
    seed = options["seed"]

    # baseline values for every supported variable (used as fixed/base for non-active vars)
    base_values_full: dict[str, Any] = {k: v for k, v in base.items() if k in SUPPORTED_VARIABLES and not k.startswith("_")}
    base_values_full.update(fixed)

    global_warnings: list[str] = []
    global_assumptions: list[str] = []
    total_elapsed_before = time.perf_counter()

    # ------------------------------------------------------------------ enumerate / sweep
    if algorithm in ("enumerate", "sweep"):
        cache = _EvaluatorCache(project, ctx, options, modules, cdefs, force_fast, max_evals)
        evals, history, truncated, warn, grid_size = _run_enumerate_or_sweep(
            project, options, modules, base, specs, fixed, ctx, cdefs, algorithm, algo_opts, cache
        )
        # Objective catalog from evaluated points (prefer a feasible one, else first)
        sample_metrics: Mapping[str, Any] = {}
        if cache.archive:
            ok_recs = [r for r in cache.archive if r["eval"].get("evaluation_status") != "FAILED"]
            feas = [r for r in ok_recs if r["eval"].get("feasible")]
            pick = feas[0] if feas else (ok_recs[0] if ok_recs else None)
            if pick is not None:
                sample_metrics = pick["eval"].get("metrics", {})
        if not sample_metrics:
            sample_metrics = _fallback_sample_metrics(project)
        catalog, active_names, resolved_objs = _build_objective_catalog(sample_metrics, options)
        # baseline record (if grid contains baseline values, reference that; else an extra informational probe not counted if budget allows? do not spend extra budget)
        baseline_record = None
        base_key = cache.key(_repair_values({**{k: specs[k]["default"] for k in specs}, **fixed}, specs, fixed, ctx, options)[0])
        if base_key in cache.cache:
            baseline_record = cache.cache[base_key]
        result = _build_final_result(
            project, options, modules, base, specs, fixed, ctx, cdefs, cache, active_names, resolved_objs, catalog,
            algorithm,
            "ENUMERATE_CARTESIAN_PRODUCT" if algorithm == "enumerate" else "SWEEP_GRID",
            seed, time.perf_counter() - t_start, history, global_warnings + warn, global_assumptions,
            truncated, baseline_record,
            extra={"grid_size": grid_size, "baseline": baseline_record["eval"]["metrics"] if baseline_record else None},
        )
        if baseline_record is not None:
            result["baseline"] = {
                "candidate_id": baseline_record["id"],
                "variables": _jsonable(baseline_record["values"]),
                "feasible": bool(baseline_record["eval"].get("feasible")),
                "violation": _clean_float(baseline_record["eval"].get("violation")),
                "objectives": _jsobjective_values(baseline_record["eval"], active_names),
                "constraint_failures": [
                    c["name"] for c in baseline_record["eval"].get("constraints", []) if c.get("status") == "FAIL"
                ],
            }
        if options.get("output_dir"):
            _write_artifacts(result, options["output_dir"])
        return _jsonable(result)

    # ---------------------------------------------------------- NSGA-II / surrogate / bayes
    cache = _EvaluatorCache(project, ctx, options, modules, cdefs, force_fast, max_evals)
    # baseline probe (counts as 1 evaluation and is the first individual / first Bayes sample)
    baseline_values = _repair_values(
        {**{k: specs[k]["default"] for k in specs}, **fixed}, specs, fixed, ctx, options
    )[0]
    baseline_genes = [
        _encode_value(baseline_values[k], specs[k]) if k in specs else 0.0 for k in specs
    ]
    baseline_probe = cache.evaluate(baseline_values, baseline_genes, enforce_budget=True)
    baseline_probe["repairs"] = _repair_values(
        {**{k: specs[k]["default"] for k in specs}, **fixed}, specs, fixed, ctx, options
    )[1]
    sample_metrics = baseline_probe["eval"].get("metrics", {})
    if baseline_probe["eval"].get("evaluation_status") == "FAILED" or not sample_metrics:
        # Structured fallback so a failed baseline does not crash the run; every
        # candidate that lacks active objective values becomes infeasible/rejected.
        sample_metrics = _fallback_sample_metrics(project)
    catalog, active_names, resolved_objs = _build_objective_catalog(sample_metrics, options)
    directions = [o["direction"] for o in resolved_objs]
    maximize = [d == "maximize" for d in directions]
    weights = [float(o["weight"]) for o in resolved_objs]

    history: list[dict[str, Any]] = []
    truncated = False
    extra: dict[str, Any] = {"baseline": None}
    if algorithm in ("nsga2", "surrogate"):
        pop_size = algo_opts["population"]
        gens_req = algo_opts["generations"]
        if max_evals < pop_size:
            raise ValueError("max_evaluations must be >= population")
        # Domain fitness uses cache; baseline already in cache so first individual is free.
        budget_left = max_evals  # total budget includes baseline probe
        names = list(specs.keys())

        def decode_for_fitness(genes: np.ndarray) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            values = dict(fixed)
            for nm, g in zip(names, genes):
                values[nm] = _decode_gene(float(g), specs[nm])
            repaired, repairs = _repair_values(values, specs, fixed, ctx, options)
            return repaired, repairs

        def fitness(genes: np.ndarray) -> tuple[list[float], float, dict[str, Any]]:
            values, repairs = decode_for_fitness(genes)
            if cache.calls >= max_evals:
                raise _BudgetReached()
            rec = cache.evaluate(values, [float(x) for x in genes], enforce_budget=True)
            if repairs:
                rec["repairs"] = repairs
            elif "repairs" not in rec:
                rec["repairs"] = []
            ev = rec["eval"]
            vec = _objective_vector_from_eval(ev, active_names)
            violation = float(ev.get("violation", 0.0))
            if ev.get("evaluation_status") == "FAILED":
                vec = [1.0e9] * len(active_names)
                violation = max(violation, 1.0e6)
            elif vec is None:
                rec["incomplete_objective"] = True
                vec = [1.0e9] * len(active_names)
                violation = max(violation, 1.0)
            return vec, violation, rec

        preselect_fn = None
        surrogate_info: dict[str, Any] | None = None
        if algorithm == "surrogate":
            k_nn = int(options.get("surrogate_k", 5))
            k_nn = max(1, k_nn)

            def preselect(offspring_mat: np.ndarray, n_select: int) -> list[int]:
                # Build archive of evaluated genes with objective vectors/violations.
                arch = []
                for rec in cache.archive:
                    g = rec.get("genes")
                    if g is None or len(g) != len(names):
                        continue
                    vec = _objective_vector_from_eval(rec["eval"], active_names)
                    if vec is None:
                        continue
                    arch.append((np.asarray(g, dtype=float), vec, float(rec["eval"].get("violation", 0.0))))
                if len(arch) < 2:
                    return list(range(min(n_select, len(offspring_mat))))
                X = np.vstack([a[0] for a in arch])
                V = np.asarray([a[1] for a in arch], dtype=float)
                viols = np.asarray([a[2] for a in arch], dtype=float)
                pred_vecs = []
                pred_viols = []
                for row in offspring_mat:
                    d = np.linalg.norm(X - row, axis=1)
                    k = min(k_nn, len(d))
                    idx = np.argsort(d)[:k]
                    w = 1.0 / (d[idx] + 1e-6)
                    w = w / w.sum()
                    pred_vecs.append((w[:, None] * V[idx]).sum(axis=0).tolist())
                    # conservative violation estimate: weighted average + nearest
                    pv = float((w * viols[idx]).sum())
                    if viols[idx[0]] > 1e-12 and pv <= 1e-12:
                        pv = float(viols[idx[0]])
                    pred_viols.append(pv)
                # constrained non-dominated sort + crowding on predicted values
                fronts = constrained_fronts(pred_vecs, pred_viols, maximize)
                selected: list[int] = []
                for front in fronts:
                    if len(selected) + len(front) <= n_select:
                        selected.extend(front)
                    else:
                        objs_min = [_min_vec(pred_vecs[i], maximize) for i in front]
                        cd = crowding_distance(objs_min, None)
                        order = sorted(range(len(front)), key=lambda k: (-cd[k] if math.isfinite(cd[k]) else math.inf, front[k]))
                        selected.extend(front[k] for k in order[: n_select - len(selected)])
                    if len(selected) >= n_select:
                        break
                return selected

            preselect_fn = preselect
            surrogate_info = {
                "type": "IDW_KNN_SURROGATE_PRESELECTION",
                "k_neighbors": k_nn,
                "description": "Generate 2*population NSGA-II offspring candidates; pre-select population_size candidates with a distance-weighted k-NN surrogate (objectives + conservative violation) and constrained non-dominated/crowding ranking; all reported objectives are evaluated by the true evaluator (not surrogate)",
            }

        runner_res = _nsga2_run(
            fitness,
            len(names),
            pop_size,
            gens_req,
            seed,
            maximize=maximize,
            initial_genes=[baseline_genes],
            preselect_fn=preselect_fn,
            mutation_prob=options.get("mutation_prob"),
            crossover_prob=float(options.get("crossover_prob", 0.9)),
            eta_c=float(options.get("eta_c", 15.0)),
            eta_m=float(options.get("eta_m", 20.0)),
            eval_counter=lambda: cache.calls,
        )
        truncated = bool(runner_res["truncated"])
        history = _history_from_snapshots(runner_res["snapshots"], cache, active_names, directions, weights)
        gens_done = runner_res["generations_completed"]
        algorithm_effective = (
            "SURROGATE_ASSISTED_NSGA2_CONSTRAINED" if algorithm == "surrogate" else "NSGA2_CONSTRAINED_MIXED_INTEGER"
        )
        extra.update(
            {
                "grid_size": None,
                "population": pop_size,
                "generations_requested": gens_req,
                "generations_completed": gens_done,
            }
        )
        if surrogate_info:
            extra["surrogate"] = surrogate_info
        if truncated:
            global_warnings.append(
                f"max_evaluations={max_evals} reached: completed {gens_done}/{gens_req} generations (truncated=True)"
            )
        baseline_record = baseline_probe
        result = _build_final_result(
            project, options, modules, base, specs, fixed, ctx, cdefs, cache, active_names, resolved_objs, catalog,
            algorithm, algorithm_effective, seed, time.perf_counter() - t_start, history,
            global_warnings, global_assumptions, truncated, baseline_record, extra=extra,
        )
    elif algorithm == "bayes":
        samples, b_trunc, b_warn, b_eff = _run_domain_bayes(
            project, options, modules, specs, fixed, ctx, cdefs, active_names, resolved_objs,
            cache, max_evals, baseline_values, baseline_genes,
        )
        truncated = b_trunc
        global_warnings.extend(b_warn)
        history = []
        # simple batch history over evaluated archive
        arch = cache.archive
        for i, rec in enumerate(arch):
            if (i + 1) % max(1, min(10, len(arch))) == 0 or i == len(arch) - 1:
                history.append(
                    {
                        "generation": len(history),
                        "phase": "bayes",
                        "evaluations": i + 1,
                        "feasible_unique": sum(1 for r in arch[: i + 1] if r["eval"].get("feasible")),
                        "min_violation": _clean_float(min((r["eval"].get("violation", 0.0) for r in arch[: i + 1]), default=None)),
                    }
                )
        extra.update({"grid_size": None, "population": None, "generations_requested": None, "generations_completed": None})
        if b_eff.startswith("BAYES_FALLBACK"):
            for w in global_warnings:
                if "GP/EI unavailable" in w:
                    break
            else:
                global_warnings.append("GP/EI unavailable; Bayesian optimization fell back to seeded random/local search")
        extra["bayes"] = {
            "type": "PAREGO_RANDOM_WEIGHT_TCHEBYCHEFF_GP_EI",
            "n_initial_target": options.get("bayes_initial"),
            "evaluations": cache.calls,
            "fallback_used": b_eff.startswith("BAYES_FALLBACK"),
            "objective_scalarisation": "random Dirichlet weights + augmented Tchebycheff on min-max normalised objectives + constraint penalty in GP target",
        }
        baseline_record = baseline_probe
        result = _build_final_result(
            project, options, modules, base, specs, fixed, ctx, cdefs, cache, active_names, resolved_objs, catalog,
            "bayes", b_eff, seed, time.perf_counter() - t_start, history,
            global_warnings, global_assumptions, truncated, baseline_record, extra=extra,
        )
    else:  # pragma: no cover
        raise ValueError(f"unsupported algorithm {algorithm!r}")

    # Add baseline summary to result
    if baseline_probe is not None:
        be = baseline_probe["eval"]
        bvec = _objective_vector_from_eval(be, active_names)
        result["baseline"] = {
            "candidate_id": baseline_probe.get("id"),
            "variables": _jsonable(baseline_probe.get("values")),
            "feasible": bool(be.get("feasible")) and bvec is not None,
            "violation": _clean_float(be.get("violation")),
            "objectives": {k: _clean_float(_num(be.get("metrics", {}).get(k))) for k in active_names},
            "constraint_failures": [c["name"] for c in be.get("constraints", []) if c.get("status") == "FAIL"],
            "note": "项目基准设计（未修改变量）的 L0/L1 评估，用于对照；不作为推荐候选，除非其自身可行",
        }
    if options.get("output_dir"):
        _write_artifacts(result, options["output_dir"])
        result = _jsonable(result)
    return _jsonable(result)


def _fallback_sample_metrics(project: Mapping[str, Any]) -> dict[str, Any]:
    """Availability probe from raw project fields when all evaluations failed."""
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    ve = _num(core.get("ve_m3"))
    if ve is None and _num(core.get("ae_m2")) is not None and _num(core.get("le_m")) is not None:
        ve = float(core["ae_m2"]) * float(core["le_m"])
    na = {
        "total_loss_w": "evaluation failed (no reliable physics output)",
        "conduction_loss_w": "evaluation failed (no reliable physics output)",
        "winding_copper_loss_w": "evaluation failed (no reliable physics output)",
        "core_loss_w": "evaluation failed (no reliable physics output)",
        "via_effective_area_mm2": "evaluation failed (no reliable physics output)",
        "cost": "evaluation failed (no reliable physics output)",
        "temperature_rise_k": "evaluation failed (no reliable physics output)",
    }
    if ve is None:
        na["volume_m3"] = "core volume unavailable"
    return {
        "volume_m3": _clean_float(ve),
        "core_loss_available": False,
        "objective_na_reasons": na,
    }


def _jsobjective_values(ev: Mapping[str, Any], active_names: Sequence[str]) -> dict[str, float | None]:
    metrics = ev.get("metrics", {})
    return {n: _clean_float(_num(metrics.get(n))) for n in active_names}


def _objective_vector_for_baseline(ev: Mapping[str, Any], active_names: Sequence[str]) -> list[float] | None:
    return _objective_vector_from_eval(ev, active_names)


# Public alias
run_optimization = optimize_design

__all__ = [
    "optimize_design",
    "run_optimization",
    "nsga2_optimize",
    "bayesian_optimize",
    "dominates",
    "pareto_front_indices",
    "fast_non_dominated_sort",
    "crowding_distance",
    "constraint_dominates",
    "constrained_fronts",
    "hypervolume_2d",
    "REVIEW_REQUIREMENTS",
    "SUPPORTED_VARIABLES",
    "ALGORITHMS",
    "OPTIMIZER_VERSION",
    "EVALUATOR_STUDIO_VERSION",
    "EVALUATOR_FAST_VERSION",
]
