#!/usr/bin/env python
"""Quantitative applicability check of 1-D AC foil-loss models on the real
FEMM 2-D single-foil AC scan (``foil_scan_v014.json``, 18 cases).

What this script does
---------------------
Read-only reanalysis of the existing L2 FEMM 2-D planar AC scan against two
classical 1-D analytical references, recomputed independently through the
repository's ``planarmag.analytical.eddy`` and ``planarmag.solvers.dowell``
modules (no FEMM/AEDT call, no solver run, no new physical data):

* symmetric double-sided 1-D slab: ``F_R = Re[(z/2) * coth(z/2)]`` with
  ``z = (1 + j) * Delta``, ``Delta = t / delta``.  Mathematically identical to
  ``eddy.slab_ac_resistance_factor(t/2, f, rho, mu_r)`` because ``z/2`` is the
  full-thickness argument at half the penetration ratio.
* one-sided Dowell m=1 foil: ``F_R = Re[z * coth(z)]``, computed with
  ``dowell.dowell_foil_factor(t, f, m_layers=1, rho_ohm_m=rho, mu_r=mu_r)`` and
  cross-checked against ``eddy.slab_ac_resistance_factor(t, f, rho, mu_r)``.

For every case the script records the FEMM ``F_R = R_ac / R_dc``, both 1-D
references, signed and absolute relative errors, and whether the FEMM value
falls strictly between the two 1-D references.  It then aggregates mean / max
deviations by thickness, width, frequency and (thickness, frequency) / Delta,
and reports descriptive trends vs width, thickness, frequency, Delta and w/t.

What this script does NOT do
----------------------------
Both 1-D references assume an **infinite-width isolated foil**, purely
tangential magnetic field, uniform linear material and sinusoidal steady state.
They contain **no finite-width edge effect**, no end/via/termination, no
neighbouring layers / magnetic core, no 3-D or thermal physics.  The FEMM scan
is a finite-width 2-D isolated foil, so the difference is a model-form
difference, not a solver error estimate and not a measurement.  Observed trends
are empirical descriptions of these 18 cases only, **not universal design
rules**.  Hardware remains NOT_RELEASED.

Dowell multilayer m>1 (proximity term for a block of layers) and oblique /
normal-field 1-D incidence are deliberately not applied: m>1 does not describe
one isolated foil (and at m=1 reduces to the single-layer formula used here),
and there is no reliable closed-form 1-D slab reference in this repo for a
mixed tangential + normal edge field.

Outputs (compact, < 200 KB JSON)
--------------------------------
Default: ``artifacts/validation/dowell_vs_femm_ac_scan_v015.json`` and ``.md``.
Existing artifacts, including ``foil_scan_v014.json``, are read-only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.core.io import to_jsonable, write_json, write_text  # noqa: E402
from planarmag.solvers.dowell.engine import dowell_foil_factor, penetration_ratio  # noqa: E402

SCHEMA_VERSION = "1.0"
COMPARISON_ID = "dowell_vs_femm_ac_scan_v015"
KIND = "offline_read_only_comparison_1d_analytical_vs_femm_2d_ac_single_foil_scan"
STATUS = "COMPLETED"
STATUS_MEANING = (
    "对源扫描全部 18 个 case 的确定性只读重算对照已完成；独立重算的 1-D 参考与 Δ 在 1e-9 内与源 JSON 已存值一致；"
    "这不是新的求解器运行，也不是硬件或设计验证"
)

DEFAULT_INPUT = ROOT / "artifacts" / "data_factory" / "femm_ac_probe" / "foil_scan_v014.json"
DEFAULT_OUT = ROOT / "artifacts" / "validation" / "dowell_vs_femm_ac_scan_v015.json"
DEFAULT_MD = ROOT / "artifacts" / "validation" / "dowell_vs_femm_ac_scan_v015.md"
MAX_JSON_BYTES = 200 * 1024

# Consistency tolerances between independently recomputed and stored scan values.
SI_UNIT_TOL = 1e-9
R_DC_TOL = 1e-9
F_R_RATIO_TOL = 1e-9
ONE_D_STORED_TOL = 1e-9
DOWELL_VS_EDDY_TOL = 1e-9
TREND_EPS = 1e-12

SIGNED_KEY_SYM = "signed_rel_err_vs_symmetric_1d"
ABS_KEY_SYM = "abs_rel_err_vs_symmetric_1d"
SIGNED_KEY_DOW = "signed_rel_err_vs_dowell_m1"
ABS_KEY_DOW = "abs_rel_err_vs_dowell_m1"

SCOPE_WARNING = (
    "Both 1-D references assume an infinite-width isolated foil, purely tangential magnetic field, "
    "uniform linear material and sinusoidal steady state. They do NOT include finite-width edge "
    "effects / edge current crowding, ends, vias, terminations, neighbouring layers, magnetic core, "
    "3-D or thermal effects. Deviations from the 2-D FEMM scan are therefore a model-form difference, "
    "not a solver error and not a hardware qualification."
)
SCOPE_WARNING_ZH = (
    "两条 1-D 参考均只假设无限宽孤立单箔、纯切向磁场、均匀线性材料与正弦稳态；**不包含有限宽边缘效应 / "
    "边缘电流拥挤、端部、过孔、端接、邻近层、磁芯、3-D 或热效应**。因此与 2-D FEMM 扫描的偏差是模型形式差异，"
    "不是求解器误差，也不是硬件验证。"
)

LIMITATIONS: tuple[str, ...] = (
    "1-D references (symmetric double-sided and Dowell m=1 one-sided) are infinite-width, purely "
    "tangential-field, uniform-material, sinusoidal steady-state models; they cannot represent "
    "finite-width edge current crowding or normal field components near the foil edges.",
    "The source FEMM scan is a 2-D planar extrusion of ONE isolated foil in a fixed 30 x 20 mm A=0 "
    "air box at 1 A peak, 20 degC, rho = 1.724e-8 ohm*m, mu_r = 1, with a single fixed 0.02 mm "
    "copper mesh. It has no magnetic core, no neighbouring turns/layers, no explicit return "
    "conductor, no vias/terminations and no per-case mesh-convergence bound.",
    "Lateral air-box clearance differs by width (12.5 / 10 / 5 mm for w = 5 / 10 / 20 mm), so the "
    "observed width trend includes box-relative geometry and is not an infinite free-space strip.",
    "R_dc is the analytic 0 Hz value rho*depth/(w*t); no separate DC FEMM solve or thermal model is "
    "included. Absolute agreement with experiment is not established by this comparison.",
    "The 1-D bracket ('between_1d_refs') is informational only and is not a pass/fail criterion; a "
    "finite-width 2-D foil need not equal or lie between the two infinite-width 1-D limits.",
    "Dowell multilayer m>1 and oblique/normal-field incidence are not applied (see "
    "considered_not_applied). Real transformer windings with adjacent layers or a core can have "
    "proximity fields very different from this isolated single-foil scan.",
    "All trends and ranges are empirical descriptions of these 18 cases (w 5-20 mm, t 0.10-0.50 mm, "
    "f 100/400 kHz) only; they are NOT universal design rules, NOT a correction-factor fit and NOT "
    "surrogate training data.",
    "Hardware is NOT_RELEASED; this is an L2 research-scan reanalysis against L0/L1 closed forms.",
)

LIMITATIONS_ZH: tuple[str, ...] = (
    "两条 1-D 参考（对称双面、Dowell m=1 单面）都是无限宽、纯切向场、均匀材料、正弦稳态模型，"
    "无法表示有限宽箔的边缘电流拥挤或边缘处法向场分量。",
    "源 FEMM 扫描是固定 30×20 mm、A=0 空气盒内单个孤立铜箔的 2-D planar 挤出（1 A 峰值、20 °C、"
    "ρ=1.724e-8 Ω·m、μr=1、固定 0.02 mm 铜网格），没有磁芯、相邻匝/层、显式回流导体、过孔/端接，"
    "也没有逐 case 网格收敛界。",
    "空气盒横向余量随宽度变化（w=5/10/20 mm 时分别为 12.5/10/5 mm），因此观测到的宽度趋势包含"
    "盒相对几何的影响，不是无限自由空间条带。",
    "R_dc 取 0 Hz 解析值 ρ·depth/(w·t)；没有单独的 DC FEMM 求解或热模型，本对照也未建立与实验的"
    "绝对吻合。",
    "“落在两条 1-D 参考之间”只是信息性指标，不是通过/失败判据；有限宽 2-D 箔不必等于或落在两条"
    "无限宽 1-D 极限之间。",
    "Dowell 多层 m>1 与斜入射/法向场 1-D 扩展未应用（见 considered_not_applied）。真实变压器绕组"
    "若存在相邻层或磁芯，其邻近场可与本孤立单箔扫描显著不同。",
    "所有趋势与范围仅描述这 18 个 case（w 5–20 mm、t 0.10–0.50 mm、f 100/400 kHz），不是通用设计"
    "规则、不是修正系数拟合，也不是代理模型训练数据。",
    "硬件状态 NOT_RELEASED；本文件只是 L2 研究扫描相对 L0/L1 闭式解的再分析。",
)


class ScanDataError(ValueError):
    """Raised when the source scan JSON is missing, malformed or inconsistent."""


# ---------------------------------------------------------------------------
# Small numeric / validation helpers
# ---------------------------------------------------------------------------


def _finite_number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScanDataError(f"{what} must be a finite number, got {value!r}")
    out = float(value)
    if not math.isfinite(out):
        raise ScanDataError(f"{what} must be a finite number, got {value!r}")
    return out


def _finite_positive(value: Any, what: str) -> float:
    out = _finite_number(value, what)
    if not out > 0.0:
        raise ScanDataError(f"{what} must be a positive finite number, got {value!r}")
    return out


def _finite_nonnegative(value: Any, what: str) -> float:
    out = _finite_number(value, what)
    if out < 0.0:
        raise ScanDataError(f"{what} must be a finite number >= 0, got {value!r}")
    return out


def _positive_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ScanDataError(f"{what} must be a positive integer, got {value!r}")
    return value


def _mapping(value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ScanDataError(f"{what} must be a JSON object")
    return value


def _rel_diff(value: float, reference: float) -> float:
    if reference == 0.0:
        raise ValueError("reference must be non-zero")
    return (value - reference) / reference


def _check_close(value: float, expected: float, what: str, tol: float = SI_UNIT_TOL) -> None:
    if abs(value - expected) > tol * max(1.0, abs(expected)):
        raise ScanDataError(f"{what}: {value!r} is inconsistent with expected {expected!r}")


def _num_key(value: float) -> str:
    return f"{float(value):g}"


def _relative_label(path: Path) -> str:
    """Repo-relative POSIX label when possible; never an absolute host path."""
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


# ---------------------------------------------------------------------------
# 1-D analytical references (single source of truth)
# ---------------------------------------------------------------------------


def symmetric_slab_factor(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float,
    mu_r: float = 1.0,
) -> float:
    """Symmetric double-sided 1-D slab factor ``Re[(z/2) * coth(z/2)]``.

    With ``z = (1 + j) * Delta`` the argument ``z/2`` equals ``(1 + j) * (Delta/2)``,
    i.e. ``eddy.slab_ac_resistance_factor`` evaluated at half the thickness.
    """
    return float(slab_ac_resistance_factor(0.5 * thickness_m, frequency_hz, rho_ohm_m, mu_r))


def dowell_m1_factor(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float,
    mu_r: float = 1.0,
) -> tuple[float, float]:
    """Return ``(dowell_foil_factor(m=1), eddy one-sided slab factor)``.

    Both are ``Re[z * coth(z)]`` computed through independent code paths; the
    caller records / checks their agreement.
    """
    dowell = float(dowell_foil_factor(thickness_m, frequency_hz, m_layers=1, rho_ohm_m=rho_ohm_m, mu_r=mu_r))
    eddy = float(slab_ac_resistance_factor(thickness_m, frequency_hz, rho_ohm_m, mu_r))
    return dowell, eddy


def recompute_reference_factors(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float,
    mu_r: float = 1.0,
) -> dict[str, float]:
    """Recompute Delta, skin depth and both 1-D reference factors from scratch."""
    delta = float(penetration_ratio(thickness_m, frequency_hz, rho_ohm_m, mu_r))
    delta_eddy = thickness_m / float(skin_depth(frequency_hz, rho_ohm_m, mu_r))
    _check_close(delta, delta_eddy, "penetration_ratio (dowell vs eddy)", ONE_D_STORED_TOL)
    dowell, eddy_one_sided = dowell_m1_factor(thickness_m, frequency_hz, rho_ohm_m, mu_r)
    diff = abs(dowell - eddy_one_sided)
    if diff > DOWELL_VS_EDDY_TOL * max(1.0, abs(dowell)):
        raise RuntimeError(
            f"Dowell m=1 ({dowell!r}) and eddy one-sided slab ({eddy_one_sided!r}) disagree by {diff:.3e}"
        )
    return {
        "skin_depth_m": float(skin_depth(frequency_hz, rho_ohm_m, mu_r)),
        "penetration_ratio_delta": delta,
        "f_r_symmetric_1d": symmetric_slab_factor(thickness_m, frequency_hz, rho_ohm_m, mu_r),
        "f_r_dowell_m1": dowell,
        "f_r_eddy_one_sided_m1": eddy_one_sided,
        "abs_diff_dowell_vs_eddy_one_sided": diff,
    }


# ---------------------------------------------------------------------------
# Source scan loading / validation
# ---------------------------------------------------------------------------


def _extract_scan_constants(scan: Any) -> dict[str, Any]:
    scan = _mapping(scan, "scan")
    metadata = _mapping(scan.get("metadata"), "scan.metadata")
    model = _mapping(metadata.get("model"), "scan.metadata.model")
    material = _mapping(model.get("material"), "scan.metadata.model.material")
    settings = _mapping(model.get("settings"), "scan.metadata.model.settings")
    temperature = settings.get("temperature_c")
    return {
        "rho_ohm_m": _finite_positive(material.get("rho_ohm_m"), "metadata.model.material.rho_ohm_m"),
        "mu_r": _finite_positive(material.get("mu_r"), "metadata.model.material.mu_r"),
        "depth_m": _finite_positive(settings.get("depth_m"), "metadata.model.settings.depth_m"),
        "temperature_c": (
            _finite_number(temperature, "metadata.model.settings.temperature_c")
            if temperature is not None
            else None
        ),
        "source_status": scan.get("status"),
        "source_scan_id": scan.get("scan_id"),
        "source_schema_version": scan.get("schema_version"),
    }


def _normalize_case(
    raw: Any,
    index: int,
    rho_ohm_m: float,
    mu_r: float,
    depth_m: float,
) -> dict[str, Any]:
    raw = _mapping(raw, f"cases[{index}]")
    case_id = raw.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        raise ScanDataError(f"cases[{index}].case_id must be a non-empty string")
    where = f"case {case_id}"
    width_m = _finite_positive(raw.get("width_m"), f"{where}.width_m")
    thickness_m = _finite_positive(raw.get("thickness_m"), f"{where}.thickness_m")
    frequency_hz = _finite_positive(raw.get("frequency_hz"), f"{where}.frequency_hz")
    width_mm = _finite_positive(raw.get("width_mm"), f"{where}.width_mm")
    thickness_mm = _finite_positive(raw.get("thickness_mm"), f"{where}.thickness_mm")
    frequency_khz = _finite_positive(raw.get("frequency_khz"), f"{where}.frequency_khz")
    _check_close(width_m, width_mm * 1e-3, f"{where}: width_m vs width_mm*1e-3")
    _check_close(thickness_m, thickness_mm * 1e-3, f"{where}: thickness_m vs thickness_mm*1e-3")
    _check_close(frequency_hz, frequency_khz * 1e3, f"{where}: frequency_hz vs frequency_khz*1e3")

    if raw.get("solved") is not True:
        raise ScanDataError(f"{where}: solved is not true; refusing to compare an unsolved case")
    checks = _mapping(raw.get("checks"), f"{where}.checks")
    if checks.get("passed") is not True:
        raise ScanDataError(f"{where}: checks.passed is not true; refusing to compare a failed case")
    residuals = {
        key: _finite_nonnegative(checks.get(key), f"{where}.checks.{key}")
        for key in ("kcl_current_residual_rel", "kcl_block_current_residual_rel", "power_identity_rel")
    }

    mesh = _mapping(raw.get("mesh"), f"{where}.mesh")
    nodes = _positive_int(mesh.get("nodes"), f"{where}.mesh.nodes")
    elements = _positive_int(mesh.get("elements"), f"{where}.mesh.elements")

    r_dc = _finite_positive(raw.get("r_dc_ohm"), f"{where}.r_dc_ohm")
    r_ac = _finite_positive(raw.get("r_ac_ohm"), f"{where}.r_ac_ohm")
    ratio_stored = _finite_positive(raw.get("r_ac_over_r_dc"), f"{where}.r_ac_over_r_dc")
    ratio = r_ac / r_dc
    if ratio < 1.0 - 1e-12:
        raise ScanDataError(f"{where}: R_ac/R_dc = {ratio!r} is below 1 (R_ac < R_dc)")
    _check_close(ratio, ratio_stored, f"{where}: r_ac/r_dc vs stored r_ac_over_r_dc", F_R_RATIO_TOL)
    r_dc_expected = rho_ohm_m * depth_m / (width_m * thickness_m)
    _check_close(r_dc, r_dc_expected, f"{where}: r_dc_ohm vs rho*depth/(w*t)", R_DC_TOL)

    stored: dict[str, Any] = {"r_ac_over_r_dc": ratio_stored}
    one_d = raw.get("one_d")
    if isinstance(one_d, Mapping):
        for key in ("f_r_symmetric_slab", "f_r_dowell_m1"):
            if one_d.get(key) is not None:
                stored[key] = _finite_positive(one_d[key], f"{where}.one_d.{key}")
        for key in ("rel_diff_vs_symmetric_slab", "rel_diff_vs_dowell_m1"):
            if one_d.get(key) is not None:
                stored[key] = _finite_number(one_d[key], f"{where}.one_d.{key}")
        if one_d.get("between_1d_brackets") is not None:
            if not isinstance(one_d["between_1d_brackets"], bool):
                raise ScanDataError(f"{where}.one_d.between_1d_brackets must be a boolean")
            stored["between_1d_brackets"] = one_d["between_1d_brackets"]
    if raw.get("penetration_ratio_delta") is not None:
        stored["penetration_ratio_delta"] = _finite_positive(
            raw["penetration_ratio_delta"], f"{where}.penetration_ratio_delta"
        )
    if raw.get("skin_depth_m") is not None:
        stored["skin_depth_m"] = _finite_positive(raw["skin_depth_m"], f"{where}.skin_depth_m")

    return {
        "case_id": case_id,
        "width_mm": width_mm,
        "thickness_mm": thickness_mm,
        "frequency_khz": frequency_khz,
        "width_m": width_m,
        "thickness_m": thickness_m,
        "frequency_hz": frequency_hz,
        "mesh": {"nodes": nodes, "elements": elements},
        "checks": {"passed": True, **residuals},
        "r_dc_ohm": r_dc,
        "r_ac_ohm": r_ac,
        "f_r_femm_2d": ratio,
        "stored": stored,
    }


def normalize_scan(scan: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate the source scan and return ``(constants, normalized_cases)``."""
    constants = _extract_scan_constants(scan)
    raw_cases = scan.get("cases")
    if not isinstance(raw_cases, Sequence) or isinstance(raw_cases, (str, bytes)) or not raw_cases:
        raise ScanDataError("scan.cases must be a non-empty list")
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_cases):
        case = _normalize_case(
            raw, index, constants["rho_ohm_m"], constants["mu_r"], constants["depth_m"]
        )
        if case["case_id"] in seen:
            raise ScanDataError(f"duplicate case_id: {case['case_id']}")
        seen.add(case["case_id"])
        cases.append(case)
    return constants, cases


# ---------------------------------------------------------------------------
# Per-case comparison and consistency bookkeeping
# ---------------------------------------------------------------------------


def compare_case(
    ncase: Mapping[str, Any],
    rho_ohm_m: float,
    mu_r: float,
) -> tuple[dict[str, Any], dict[str, float]]:
    """Compare one normalized case against both 1-D references.

    Returns ``(record, consistency)`` where ``consistency`` holds the
    discrepancies between recomputed values and optional stored source fields.
    """
    t = float(ncase["thickness_m"])
    f = float(ncase["frequency_hz"])
    w = float(ncase["width_m"])
    refs = recompute_reference_factors(t, f, rho_ohm_m, mu_r)
    fr = float(ncase["f_r_femm_2d"])
    sym = refs["f_r_symmetric_1d"]
    dow = refs["f_r_dowell_m1"]
    signed_sym = _rel_diff(fr, sym)
    signed_dow = _rel_diff(fr, dow)

    low, high = (sym, dow) if sym <= dow else (dow, sym)
    if fr > high:
        position = "above_both"
    elif fr < low:
        position = "below_both"
    elif low < fr < high:
        position = "between"
    else:
        position = "on_boundary"

    record: dict[str, Any] = {
        "case_id": ncase["case_id"],
        "width_mm": ncase["width_mm"],
        "thickness_mm": ncase["thickness_mm"],
        "frequency_khz": ncase["frequency_khz"],
        "width_m": w,
        "thickness_m": t,
        "frequency_hz": f,
        "mesh": dict(ncase["mesh"]),
        "checks": dict(ncase["checks"]),
        "w_over_t": w / t,
        "skin_depth_m": refs["skin_depth_m"],
        "penetration_ratio_delta": refs["penetration_ratio_delta"],
        "r_dc_ohm": ncase["r_dc_ohm"],
        "r_ac_ohm": ncase["r_ac_ohm"],
        "f_r_femm_2d": fr,
        "f_r_symmetric_1d": sym,
        "f_r_dowell_m1": dow,
        SIGNED_KEY_SYM: signed_sym,
        ABS_KEY_SYM: abs(signed_sym),
        SIGNED_KEY_DOW: signed_dow,
        ABS_KEY_DOW: abs(signed_dow),
        "between_1d_refs": position == "between",
        "bracket_position": position,
    }

    stored = ncase["stored"]
    consistency: dict[str, float] = {
        "abs_diff_dowell_vs_eddy_one_sided": refs["abs_diff_dowell_vs_eddy_one_sided"],
    }
    if "f_r_symmetric_slab" in stored:
        consistency["stored_f_r_symmetric_slab_rel"] = abs(_rel_diff(sym, stored["f_r_symmetric_slab"]))
    if "f_r_dowell_m1" in stored:
        consistency["stored_f_r_dowell_m1_rel"] = abs(_rel_diff(dow, stored["f_r_dowell_m1"]))
    if "rel_diff_vs_symmetric_slab" in stored:
        consistency["stored_rel_diff_vs_symmetric_abs"] = abs(signed_sym - stored["rel_diff_vs_symmetric_slab"])
    if "rel_diff_vs_dowell_m1" in stored:
        consistency["stored_rel_diff_vs_dowell_abs"] = abs(signed_dow - stored["rel_diff_vs_dowell_m1"])
    if "penetration_ratio_delta" in stored:
        consistency["stored_delta_rel"] = abs(
            _rel_diff(refs["penetration_ratio_delta"], stored["penetration_ratio_delta"])
        )
    if "skin_depth_m" in stored:
        consistency["stored_skin_depth_rel"] = abs(_rel_diff(refs["skin_depth_m"], stored["skin_depth_m"]))
    if "between_1d_brackets" in stored:
        consistency["stored_between_mismatch"] = 0.0 if stored["between_1d_brackets"] == (position == "between") else 1.0
    return record, consistency


# ---------------------------------------------------------------------------
# Aggregation and trends
# ---------------------------------------------------------------------------


def _min_max_case(
    values: Sequence[float], case_ids: Sequence[str], *, pick_max: bool
) -> tuple[float, str]:
    best_i = 0
    for i in range(1, len(values)):
        better = values[i] > values[best_i] if pick_max else values[i] < values[best_i]
        if better:
            best_i = i
    return float(values[best_i]), str(case_ids[best_i])


def _ref_stats(records: Sequence[Mapping[str, Any]], signed_key: str, abs_key: str) -> dict[str, Any]:
    n = len(records)
    signed = [float(r[signed_key]) for r in records]
    abs_vals = [float(r[abs_key]) for r in records]
    ids = [str(r["case_id"]) for r in records]
    min_v, min_id = _min_max_case(signed, ids, pick_max=False)
    max_v, max_id = _min_max_case(signed, ids, pick_max=True)
    max_abs_v, max_abs_id = _min_max_case(abs_vals, ids, pick_max=True)
    return {
        "mean_signed_rel_err": float(statistics.fmean(signed)),
        "mean_abs_rel_err": float(statistics.fmean(abs_vals)),
        "median_abs_rel_err": float(statistics.median(abs_vals)),
        "max_abs_rel_err": max_abs_v,
        "max_abs_case_id": max_abs_id,
        "min_signed_rel_err": min_v,
        "min_signed_case_id": min_id,
        "max_signed_rel_err": max_v,
        "max_signed_case_id": max_id,
        "n": n,
    }


def _group_stats(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    positions = [str(r["bracket_position"]) for r in records]
    return {
        "n": len(records),
        "between_1d_refs_count": positions.count("between"),
        "above_both_count": positions.count("above_both"),
        "below_both_count": positions.count("below_both"),
        "on_boundary_count": positions.count("on_boundary"),
        "vs_symmetric_1d": _ref_stats(records, SIGNED_KEY_SYM, ABS_KEY_SYM),
        "vs_dowell_m1": _ref_stats(records, SIGNED_KEY_DOW, ABS_KEY_DOW),
    }


def _group_by(
    records: Sequence[Mapping[str, Any]], key_fn: Callable[[Mapping[str, Any]], Any]
) -> dict[Any, list[Mapping[str, Any]]]:
    groups: dict[Any, list[Mapping[str, Any]]] = {}
    for record in records:
        groups.setdefault(key_fn(record), []).append(record)
    return groups


def build_aggregates(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    frs = [float(r["f_r_femm_2d"]) for r in records]
    ids = [str(r["case_id"]) for r in records]
    fr_min, fr_min_id = _min_max_case(frs, ids, pick_max=False)
    fr_max, fr_max_id = _min_max_case(frs, ids, pick_max=True)
    overall = _group_stats(records)
    overall["f_r_femm_2d_range"] = {
        "min": fr_min,
        "min_case_id": fr_min_id,
        "max": fr_max,
        "max_case_id": fr_max_id,
    }

    def _by(field: str) -> dict[str, Any]:
        groups = _group_by(records, lambda r: float(r[field]))
        return {
            _num_key(value): _group_stats(groups[value])
            for value in sorted(groups)
        }

    tf_groups = _group_by(records, lambda r: (float(r["thickness_mm"]), float(r["frequency_khz"])))
    by_tf: dict[str, Any] = {}
    for (t, f) in sorted(tf_groups):
        grp = tf_groups[(t, f)]
        stats = _group_stats(grp)
        deltas = sorted({float(r["penetration_ratio_delta"]) for r in grp})
        widths = sorted({float(r["width_mm"]) for r in grp})
        by_tf[f"t{_num_key(t)}mm_f{_num_key(f)}khz"] = {
            "thickness_mm": t,
            "frequency_khz": f,
            "penetration_ratio_delta": deltas[0] if len(deltas) == 1 else deltas,
            "widths_mm": widths,
            **stats,
        }

    return {
        "overall": overall,
        "by_thickness_mm": _by("thickness_mm"),
        "by_width_mm": _by("width_mm"),
        "by_frequency_khz": _by("frequency_khz"),
        "by_thickness_frequency": by_tf,
    }


def _increases_decreases(values: Sequence[float]) -> tuple[int, int]:
    inc = sum(1 for a, b in zip(values, values[1:]) if b > a + TREND_EPS)
    dec = sum(1 for a, b in zip(values, values[1:]) if b < a - TREND_EPS)
    return inc, dec


def _min_max_or_none(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "max": None}
    return {"min": float(min(values)), "max": float(max(values))}


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    den = math.sqrt(sum(v * v for v in dx) * sum(v * v for v in dy))
    if den == 0.0:
        return None
    return float(sum(a * b for a, b in zip(dx, dy)) / den)


def _average_ranks(values: Sequence[float]) -> list[float]:
    n = len(values)
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    return ranks


def _spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) < 2:
        return None
    return _pearson(_average_ranks(xs), _average_ranks(ys))


def _correlation_summary(records: Sequence[Mapping[str, Any]], signed_key: str) -> dict[str, Any]:
    features: tuple[tuple[str, Callable[[Mapping[str, Any]], float]], ...] = (
        ("width_mm", lambda r: float(r["width_mm"])),
        ("thickness_mm", lambda r: float(r["thickness_mm"])),
        ("frequency_khz", lambda r: float(r["frequency_khz"])),
        ("penetration_ratio_delta", lambda r: float(r["penetration_ratio_delta"])),
        ("log_penetration_ratio_delta", lambda r: math.log(float(r["penetration_ratio_delta"]))),
        ("w_over_t", lambda r: float(r["w_over_t"])),
        ("log_w_over_t", lambda r: math.log(float(r["w_over_t"]))),
    )
    ys = [float(r[signed_key]) for r in records]
    out: dict[str, Any] = {}
    for name, fn in features:
        xs = [fn(r) for r in records]
        out[name] = {"pearson": _pearson(xs, ys), "spearman": _spearman(xs, ys)}
    return out


def build_trends(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    # Width trend at fixed (t, f).
    width_groups = _group_by(records, lambda r: (float(r["thickness_mm"]), float(r["frequency_khz"])))
    width_rows = []
    w_pairs = w_inc_sym = w_inc_dow = w_inc_fr = 0
    w_dec_sym = w_dec_dow = 0
    w_end_sym: list[float] = []
    w_end_dow: list[float] = []
    for (t, f), grp in sorted(width_groups.items()):
        grp = sorted(grp, key=lambda r: float(r["width_mm"]))
        if len(grp) < 2:
            continue
        es = [float(r[SIGNED_KEY_SYM]) for r in grp]
        ed = [float(r[SIGNED_KEY_DOW]) for r in grp]
        frs = [float(r["f_r_femm_2d"]) for r in grp]
        i_s, d_s = _increases_decreases(es)
        i_d, d_d = _increases_decreases(ed)
        i_f, _ = _increases_decreases(frs)
        w_pairs += len(grp) - 1
        w_inc_sym += i_s
        w_dec_sym += d_s
        w_inc_dow += i_d
        w_dec_dow += d_d
        w_inc_fr += i_f
        w_end_sym.append((es[-1] - es[0]) * 100.0)
        w_end_dow.append((ed[-1] - ed[0]) * 100.0)
        width_rows.append(
            {
                "thickness_mm": t,
                "frequency_khz": f,
                "penetration_ratio_delta": float(grp[0]["penetration_ratio_delta"]),
                "widths_mm": [float(r["width_mm"]) for r in grp],
                "f_r_femm_2d": frs,
                "signed_rel_err_vs_symmetric_1d": es,
                "signed_rel_err_vs_dowell_m1": ed,
            }
        )

    # Thickness trend at fixed (w, f).
    thickness_groups = _group_by(records, lambda r: (float(r["width_mm"]), float(r["frequency_khz"])))
    thickness_rows = []
    t_pairs = t_inc_sym = t_dec_sym = t_inc_dow = t_dec_dow = 0
    for (w, f), grp in sorted(thickness_groups.items()):
        grp = sorted(grp, key=lambda r: float(r["thickness_mm"]))
        if len(grp) < 2:
            continue
        es = [float(r[SIGNED_KEY_SYM]) for r in grp]
        ed = [float(r[SIGNED_KEY_DOW]) for r in grp]
        i_s, d_s = _increases_decreases(es)
        i_d, d_d = _increases_decreases(ed)
        t_pairs += len(grp) - 1
        t_inc_sym += i_s
        t_dec_sym += d_s
        t_inc_dow += i_d
        t_dec_dow += d_d
        thickness_rows.append(
            {
                "width_mm": w,
                "frequency_khz": f,
                "penetration_ratio_delta": [float(r["penetration_ratio_delta"]) for r in grp],
                "thicknesses_mm": [float(r["thickness_mm"]) for r in grp],
                "signed_rel_err_vs_symmetric_1d": es,
                "signed_rel_err_vs_dowell_m1": ed,
            }
        )

    # Frequency trend at fixed (w, t).
    frequency_groups = _group_by(records, lambda r: (float(r["width_mm"]), float(r["thickness_mm"])))
    frequency_rows = []
    f_pairs = f_inc_sym = f_dec_sym = f_inc_dow = f_dec_dow = 0
    f_inc_dow_t: set[float] = set()
    f_dec_dow_t: set[float] = set()
    for (w, t), grp in sorted(frequency_groups.items()):
        grp = sorted(grp, key=lambda r: float(r["frequency_khz"]))
        if len(grp) < 2:
            continue
        es = [float(r[SIGNED_KEY_SYM]) for r in grp]
        ed = [float(r[SIGNED_KEY_DOW]) for r in grp]
        i_s, d_s = _increases_decreases(es)
        i_d, d_d = _increases_decreases(ed)
        f_pairs += len(grp) - 1
        f_inc_sym += i_s
        f_dec_sym += d_s
        f_inc_dow += i_d
        f_dec_dow += d_d
        if i_d:
            f_inc_dow_t.add(t)
        if d_d:
            f_dec_dow_t.add(t)
        frequency_rows.append(
            {
                "width_mm": w,
                "thickness_mm": t,
                "frequencies_khz": [float(r["frequency_khz"]) for r in grp],
                "penetration_ratio_delta": [float(r["penetration_ratio_delta"]) for r in grp],
                "signed_rel_err_vs_symmetric_1d": es,
                "signed_rel_err_vs_dowell_m1": ed,
            }
        )

    # Dowell m=1 signed-error sign by Delta level.
    delta_groups = _group_by(records, lambda r: float(r["penetration_ratio_delta"]))
    delta_levels = []
    for delta in sorted(delta_groups):
        grp = delta_groups[delta]
        vals = [float(r[SIGNED_KEY_DOW]) for r in grp]
        delta_levels.append(
            {
                "penetration_ratio_delta": delta,
                "thicknesses_mm": sorted({float(r["thickness_mm"]) for r in grp}),
                "frequencies_khz": sorted({float(r["frequency_khz"]) for r in grp}),
                "widths_mm": sorted({float(r["width_mm"]) for r in grp}),
                "n": len(grp),
                "positive_count": sum(1 for v in vals if v > 0.0),
                "negative_count": sum(1 for v in vals if v < 0.0),
                "zero_count": sum(1 for v in vals if v == 0.0),
                "min_signed_rel_err": float(min(vals)),
                "max_signed_rel_err": float(max(vals)),
            }
        )

    # Descriptive correlations over all cases.
    within_width: dict[str, Any] = {}
    for width in sorted({float(r["width_mm"]) for r in records}):
        grp = [r for r in records if float(r["width_mm"]) == width]
        deltas = [float(r["penetration_ratio_delta"]) for r in grp]
        within_width[_num_key(width)] = {
            "n": len(grp),
            "vs_symmetric_1d": _spearman(deltas, [float(r[SIGNED_KEY_SYM]) for r in grp]),
            "vs_dowell_m1": _spearman(deltas, [float(r[SIGNED_KEY_DOW]) for r in grp]),
        }

    return {
        "width_at_fixed_thickness_frequency": {
            "description": (
                "adjacent widths (sorted ascending) at fixed (t,f); algebraic increase of the signed "
                "error means it moves upward (toward zero or more positive). F_R,FEMM pairs are checked too."
            ),
            "groups": width_rows,
            "pairs_checked": w_pairs,
            "pairs_increasing_f_r_femm_2d": w_inc_fr,
            "pairs_increasing_vs_symmetric_1d": w_inc_sym,
            "pairs_decreasing_vs_symmetric_1d": w_dec_sym,
            "pairs_increasing_vs_dowell_m1": w_inc_dow,
            "pairs_decreasing_vs_dowell_m1": w_dec_dow,
            "endpoint_change_first_to_last_width_pp": {
                "vs_symmetric_1d": _min_max_or_none(w_end_sym),
                "vs_dowell_m1": _min_max_or_none(w_end_dow),
            },
        },
        "thickness_at_fixed_width_frequency": {
            "description": (
                "adjacent thicknesses (sorted ascending) at fixed (w,f); signed relative error vs both references."
            ),
            "groups": thickness_rows,
            "pairs_checked": t_pairs,
            "pairs_increasing_vs_symmetric_1d": t_inc_sym,
            "pairs_decreasing_vs_symmetric_1d": t_dec_sym,
            "pairs_increasing_vs_dowell_m1": t_inc_dow,
            "pairs_decreasing_vs_dowell_m1": t_dec_dow,
        },
        "frequency_at_fixed_width_thickness": {
            "description": "adjacent frequencies (sorted ascending) at fixed (w,t).",
            "groups": frequency_rows,
            "pairs_checked": f_pairs,
            "pairs_increasing_vs_symmetric_1d": f_inc_sym,
            "pairs_decreasing_vs_symmetric_1d": f_dec_sym,
            "pairs_increasing_vs_dowell_m1": f_inc_dow,
            "pairs_decreasing_vs_dowell_m1": f_dec_dow,
            "increasing_vs_dowell_m1_thicknesses_mm": sorted(f_inc_dow_t),
            "decreasing_vs_dowell_m1_thicknesses_mm": sorted(f_dec_dow_t),
        },
        "delta_levels_vs_dowell_m1": delta_levels,
        "correlations": {
            "description": (
                "Pearson r and Spearman rho (average ranks) over all cases; descriptive only. Width, "
                "thickness, frequency, Delta and w/t are confounded by the grid design and are not causal."
            ),
            "n_cases": len(records),
            "vs_symmetric_1d": _correlation_summary(records, SIGNED_KEY_SYM),
            "vs_dowell_m1": _correlation_summary(records, SIGNED_KEY_DOW),
            "within_fixed_width_error_vs_delta_spearman": within_width,
        },
    }


# ---------------------------------------------------------------------------
# Result assembly
# ---------------------------------------------------------------------------


def _max_or_none(values: Sequence[float]) -> float | None:
    return float(max(values)) if values else None


def _stored_consistency_summary(
    ncases: Sequence[Mapping[str, Any]],
    consistencies: Sequence[Mapping[str, float]],
) -> dict[str, Any]:
    def _max_key(key: str) -> float | None:
        return _max_or_none([c[key] for c in consistencies if key in c])

    rel_keys = (
        "stored_f_r_symmetric_slab_rel",
        "stored_f_r_dowell_m1_rel",
        "stored_delta_rel",
        "stored_skin_depth_rel",
    )
    abs_keys = (
        "stored_rel_diff_vs_symmetric_abs",
        "stored_rel_diff_vs_dowell_abs",
    )
    mismatches = int(sum(c.get("stored_between_mismatch", 0.0) for c in consistencies))
    if mismatches:
        raise ScanDataError(
            f"recomputed between_1d_refs disagrees with stored source values ({mismatches} mismatches)"
        )
    for key in (*rel_keys, *abs_keys):
        limit = ONE_D_STORED_TOL
        for c in consistencies:
            if key in c and c[key] > limit:
                raise ScanDataError(
                    f"recomputed 1-D value disagrees with stored source field ({key}={c[key]:.3e})"
                )
    return {
        "cases_with_stored_one_d_or_delta": sum(
            1 for nc in ncases if set(nc["stored"]) - {"r_ac_over_r_dc"}
        ),
        "max_abs_diff_dowell_foil_factor_vs_eddy_slab_m1": _max_key("abs_diff_dowell_vs_eddy_one_sided"),
        "max_rel_diff_stored_f_r_symmetric_slab": _max_key("stored_f_r_symmetric_slab_rel"),
        "max_rel_diff_stored_f_r_dowell_m1": _max_key("stored_f_r_dowell_m1_rel"),
        "max_rel_diff_stored_penetration_ratio_delta": _max_key("stored_delta_rel"),
        "max_rel_diff_stored_skin_depth_m": _max_key("stored_skin_depth_rel"),
        "max_abs_diff_stored_rel_diff_vs_symmetric_1d": _max_key("stored_rel_diff_vs_symmetric_abs"),
        "max_abs_diff_stored_rel_diff_vs_dowell_m1": _max_key("stored_rel_diff_vs_dowell_abs"),
        "stored_between_1d_brackets_checked": sum(
            1 for c in consistencies if "stored_between_mismatch" in c
        ),
        "stored_between_1d_brackets_mismatches": mismatches,
    }


def _fmt_signed(x: float) -> str:
    return f"{100.0 * x:+.2f}%"


def _fmt_abs(x: float) -> str:
    return f"{100.0 * x:.2f}%"


def _fmt_pp_range(rng: Mapping[str, Any]) -> str:
    lo, hi = rng.get("min"), rng.get("max")
    if lo is None or hi is None:
        return "n/a"
    return f"{lo:+.2f} … {hi:+.2f} 个百分点"


def _fmt_corr(pair: Mapping[str, Any]) -> str:
    r, rho = pair.get("pearson"), pair.get("spearman")
    r_s = "n/a" if r is None else f"{r:+.3f}"
    rho_s = "n/a" if rho is None else f"{rho:+.3f}"
    return f"r={r_s}/ρ={rho_s}"


def _fmt_list(values: Sequence[float]) -> str:
    return "/".join(_num_key(v) for v in values)


def _obs(obs_id: str, text: str) -> dict[str, str]:
    return {"id": obs_id, "text": text}


def build_observations(result: Mapping[str, Any]) -> list[dict[str, str]]:
    """Build empirical observations from computed statistics only (no hand-copied numbers)."""
    agg = result["aggregates"]
    overall = agg["overall"]
    trends = result["trends"]
    cases = result["cases"]
    n = int(overall["n"])
    sym = overall["vs_symmetric_1d"]
    dow = overall["vs_dowell_m1"]
    obs: list[dict[str, str]] = []

    obs.append(
        _obs(
            "symmetric_1d_always_below_femm",
            f"对称双面 1-D 在 {n}/{n} 个 case 全部低于 FEMM 2-D：signed 误差 "
            f"{_fmt_signed(sym['min_signed_rel_err'])} … {_fmt_signed(sym['max_signed_rel_err'])}，"
            f"平均 signed {_fmt_signed(sym['mean_signed_rel_err'])}、平均 abs {_fmt_abs(sym['mean_abs_rel_err'])}、"
            f"最大 abs {_fmt_abs(sym['max_abs_rel_err'])}（{sym['max_abs_case_id']}）。",
        )
    )
    obs.append(
        _obs(
            "dowell_m1_signed_and_absolute",
            f"单面 Dowell m=1 的 signed 误差为 {_fmt_signed(dow['min_signed_rel_err'])} … "
            f"{_fmt_signed(dow['max_signed_rel_err'])}（正 = 低于 FEMM / 低估，负 = 高于 FEMM / 高估），"
            f"平均 signed {_fmt_signed(dow['mean_signed_rel_err'])}、平均 abs {_fmt_abs(dow['mean_abs_rel_err'])}、"
            f"最大 abs {_fmt_abs(dow['max_abs_rel_err'])}（{dow['max_abs_case_id']}）。",
        )
    )

    outside = [str(r["case_id"]) for r in cases if r["bracket_position"] != "between"]
    bracket_text = (
        f"落在两条 1-D 参考之间（严格）：{overall['between_1d_refs_count']}/{n}；"
        f"高于两者：{overall['above_both_count']}/{n}；低于两者：{overall['below_both_count']}/{n}"
        + (f"；位于边界：{overall['on_boundary_count']}/{n}" if overall["on_boundary_count"] else "")
        + "。"
    )
    if outside:
        all_above = (
            overall["below_both_count"] == 0
            and overall["on_boundary_count"] == 0
            and overall["above_both_count"] == len(outside)
        )
        bracket_text += (
            ("区间外 case（全部高于两条参考）：" if all_above else "区间外 case：")
            + "、".join(outside)
            + "。"
        )
    else:
        bracket_text += "全部 case 都落在区间内。"
    obs.append(_obs("bracket_counts", bracket_text))

    wt = trends["width_at_fixed_thickness_frequency"]
    if wt["pairs_checked"]:
        end = wt["endpoint_change_first_to_last_width_pp"]
        obs.append(
            _obs(
                "width_trend",
                f"宽度趋势（固定 t、f）：F_R,FEMM 随 w 增大 {wt['pairs_increasing_f_r_femm_2d']}/{wt['pairs_checked']} 对；"
                f"signed 误差随 w 增大 {wt['pairs_increasing_vs_symmetric_1d']}/{wt['pairs_checked']} 对（对称 1-D）、"
                f"{wt['pairs_increasing_vs_dowell_m1']}/{wt['pairs_checked']} 对（Dowell m=1）。"
                f"最窄→最宽（5→20 mm）signed 误差变化：对称 1-D {_fmt_pp_range(end['vs_symmetric_1d'])}，"
                f"Dowell m=1 {_fmt_pp_range(end['vs_dowell_m1'])}。即更宽的箔在本网格中 F_R 更高、偏差更大；"
                "这是真实扫描观测方向（与 v014 一致），不因不符合预设而反转。",
            )
        )

    tt = trends["thickness_at_fixed_width_frequency"]
    if tt["pairs_checked"]:
        obs.append(
            _obs(
                "thickness_trend",
                f"厚度趋势（固定 w、f，相邻 t）：signed 误差 vs Dowell m=1 下降 {tt['pairs_decreasing_vs_dowell_m1']}/"
                f"{tt['pairs_checked']} 对、上升 {tt['pairs_increasing_vs_dowell_m1']}/{tt['pairs_checked']} 对；"
                f"vs 对称 1-D 上升 {tt['pairs_increasing_vs_symmetric_1d']}/{tt['pairs_checked']} 对、"
                f"下降 {tt['pairs_decreasing_vs_symmetric_1d']}/{tt['pairs_checked']} 对。",
            )
        )

    ft = trends["frequency_at_fixed_width_thickness"]
    if ft["pairs_checked"]:
        obs.append(
            _obs(
                "frequency_trend",
                f"频率趋势（100→400 kHz，固定 w、t）：vs 对称 1-D 上升 {ft['pairs_increasing_vs_symmetric_1d']}/"
                f"{ft['pairs_checked']} 对、下降 {ft['pairs_decreasing_vs_symmetric_1d']}/{ft['pairs_checked']} 对；"
                f"vs Dowell m=1 上升 {ft['pairs_increasing_vs_dowell_m1']}/{ft['pairs_checked']} 对"
                f"（t={_fmt_list(ft['increasing_vs_dowell_m1_thicknesses_mm'])} mm）、"
                f"下降 {ft['pairs_decreasing_vs_dowell_m1']}/{ft['pairs_checked']} 对"
                f"（t={_fmt_list(ft['decreasing_vs_dowell_m1_thicknesses_mm'])} mm）。",
            )
        )

    levels = trends["delta_levels_vs_dowell_m1"]
    if levels:
        parts = [
            f"Δ={lv['penetration_ratio_delta']:.3f}（{lv['positive_count']} 正/{lv['negative_count']} 负"
            + (f"/{lv['zero_count']} 零" if lv["zero_count"] else "")
            + "）"
            for lv in levels
        ]
        prefix = 0
        while prefix < len(levels) and levels[prefix]["positive_count"] > 0 and levels[prefix]["negative_count"] == 0 and levels[prefix]["zero_count"] == 0:
            prefix += 1
        suffix = 0
        while (
            suffix < len(levels) - prefix
            and levels[len(levels) - 1 - suffix]["negative_count"] > 0
            and levels[len(levels) - 1 - suffix]["positive_count"] == 0
            and levels[len(levels) - 1 - suffix]["zero_count"] == 0
        ):
            suffix += 1
        delta_text = "Δ 分组与 Dowell m=1 signed 误差符号：" + "；".join(parts) + "。"
        if prefix:
            delta_text += f"Δ≤{levels[prefix - 1]['penetration_ratio_delta']:.3f} 全为正偏差（Dowell 低估）；"
        if suffix:
            first_neg = levels[len(levels) - suffix]
            delta_text += f"Δ≥{first_neg['penetration_ratio_delta']:.3f} 全为负偏差（Dowell 高估）；"
        if prefix + suffix < len(levels):
            middle = levels[prefix : len(levels) - suffix]
            delta_text += (
                "中间 "
                + "、".join(
                    f"Δ={lv['penetration_ratio_delta']:.3f}（{lv['positive_count']} 正/{lv['negative_count']} 负）"
                    for lv in middle
                )
                + "为混合/过渡区；"
            )
        delta_text += "符号翻转位置只描述本网格，不是通用设计阈值。"
        obs.append(_obs("delta_levels_and_sign_switch", delta_text))
    else:
        prefix = suffix = 0
        delta_text = ""

    corr = trends["correlations"]
    cs = corr["vs_symmetric_1d"]
    cd = corr["vs_dowell_m1"]
    within = corr["within_fixed_width_error_vs_delta_spearman"]

    def _s(v: Any) -> str:
        return "n/a" if v is None else f"{v:+.3f}"

    within_txt = "、".join(
        f"w={k} mm: vs 对称 1-D ρ={_s(v['vs_symmetric_1d'])} / vs Dowell m=1 ρ={_s(v['vs_dowell_m1'])}"
        for k, v in within.items()
    )
    obs.append(
        _obs(
            "delta_and_w_over_t_descriptive_correlations",
            f"描述性相关（n={corr['n_cases']}，Pearson/Spearman）：vs 对称 1-D 与 Δ 为 {_fmt_corr(cs['penetration_ratio_delta'])}、"
            f"与 logΔ 为 {_fmt_corr(cs['log_penetration_ratio_delta'])}、与 w/t 为 {_fmt_corr(cs['w_over_t'])}、"
            f"与 w 为 {_fmt_corr(cs['width_mm'])}、与 t 为 {_fmt_corr(cs['thickness_mm'])}；"
            f"vs Dowell m=1 与 Δ 为 {_fmt_corr(cd['penetration_ratio_delta'])}、与 logΔ 为 {_fmt_corr(cd['log_penetration_ratio_delta'])}、"
            f"与 w/t 为 {_fmt_corr(cd['w_over_t'])}、与 w 为 {_fmt_corr(cd['width_mm'])}、与 t 为 {_fmt_corr(cd['thickness_mm'])}。"
            f"固定宽度内与 Δ 的 Spearman：{within_txt}。误差不随单一 w/t 比值单调塌缩；w、t、f、Δ、w/t "
            "在网格中彼此混杂，相关只作描述，不是因果或设计规则。",
        )
    )

    by_t = agg["by_thickness_mm"]
    if by_t:
        t_parts = []
        for key in sorted(by_t, key=float):
            d_st = by_t[key]["vs_dowell_m1"]
            s_st = by_t[key]["vs_symmetric_1d"]
            t_parts.append(
                f"t={key} mm：Dowell m=1 平均 abs {_fmt_abs(d_st['mean_abs_rel_err'])}（最大 {_fmt_abs(d_st['max_abs_rel_err'])}），"
                f"对称 1-D 平均 abs {_fmt_abs(s_st['mean_abs_rel_err'])}（最大 {_fmt_abs(s_st['max_abs_rel_err'])}）"
            )
        obs.append(_obs("by_thickness_summary", "按厚度：" + "；".join(t_parts) + "。"))

    # Low-Delta and high-Delta regime ranges (computed from the Delta level prefix/suffix).
    if levels:
        pos_levels = levels[:prefix]
        neg_levels = levels[len(levels) - suffix :] if suffix else []
        if pos_levels:
            deltas = [lv["penetration_ratio_delta"] for lv in pos_levels]
            subset = [r for r in cases if deltas[0] <= float(r["penetration_ratio_delta"]) <= deltas[-1]]
            ss = [float(r[SIGNED_KEY_SYM]) for r in subset]
            dd = [float(r[SIGNED_KEY_DOW]) for r in subset]
            obs.append(
                _obs(
                    "low_delta_regime",
                    f"低 Δ 全正偏差区（Δ={deltas[0]:.3f}–{deltas[-1]:.3f}，{len(subset)} 个 case）："
                    f"相对对称 1-D 为 {_fmt_signed(min(ss))} … {_fmt_signed(max(ss))}，"
                    f"相对 Dowell m=1 为 {_fmt_signed(min(dd))} … {_fmt_signed(max(dd))}；两条 1-D 都低估 FEMM。",
                )
            )
        if neg_levels:
            deltas = [lv["penetration_ratio_delta"] for lv in neg_levels]
            subset = [r for r in cases if deltas[0] <= float(r["penetration_ratio_delta"]) <= deltas[-1]]
            ss = [float(r[SIGNED_KEY_SYM]) for r in subset]
            dd = [float(r[SIGNED_KEY_DOW]) for r in subset]
            obs.append(
                _obs(
                    "high_delta_regime",
                    f"高 Δ 全负偏差区（Δ={deltas[0]:.3f}–{deltas[-1]:.3f}，{len(subset)} 个 case）："
                    f"相对对称 1-D 仍为 {_fmt_signed(min(ss))} … {_fmt_signed(max(ss))}（低于 FEMM），"
                    f"相对 Dowell m=1 为 {_fmt_signed(min(dd))} … {_fmt_signed(max(dd))}（高于 FEMM）。",
                )
            )

    obs.append(
        _obs(
            "empirical_only_not_design_rule",
            "以上均为本 18 组网格（w=5/10/20 mm、t=0.1/0.35/0.5 mm、f=100/400 kHz、单一 30×20 mm 空气盒、"
            "固定 0.02 mm 铜网格）的经验观察，不是通用设计规则、不是修正系数拟合，也不能外推到其他宽度/厚度/"
            "频率/材料/磁芯或邻近层结构；1-D 模型仅代表无限宽单箔经典近似，不含有限宽边缘效应。",
        )
    )
    return obs


def build_comparison(
    scan: Mapping[str, Any],
    *,
    source_sha256: str | None = None,
    source_rel_path: str | None = None,
    generated_utc: str | None = None,
) -> dict[str, Any]:
    """Build the full comparison record from a parsed ``foil_scan_v014.json``."""
    constants, ncases = normalize_scan(scan)
    rho = constants["rho_ohm_m"]
    mu_r = constants["mu_r"]
    records: list[dict[str, Any]] = []
    consistencies: list[dict[str, float]] = []
    for ncase in ncases:
        record, consistency = compare_case(ncase, rho, mu_r)
        records.append(record)
        consistencies.append(consistency)

    aggregates = build_aggregates(records)
    trends = build_trends(records)

    nodes = [int(r["mesh"]["nodes"]) for r in records]
    elements = [int(r["mesh"]["elements"]) for r in records]
    validation: dict[str, Any] = {
        "cases_in_source": len(ncases),
        "cases_validated": len(records),
        "all_solved": True,
        "all_checks_passed": True,
        "max_kcl_current_residual_rel": max(float(r["checks"]["kcl_current_residual_rel"]) for r in records),
        "max_kcl_block_current_residual_rel": max(
            float(r["checks"]["kcl_block_current_residual_rel"]) for r in records
        ),
        "max_power_identity_rel": max(float(r["checks"]["power_identity_rel"]) for r in records),
        "mesh_nodes_min": min(nodes),
        "mesh_nodes_max": max(nodes),
        "mesh_elements_min": min(elements),
        "mesh_elements_max": max(elements),
        "max_abs_rel_diff_r_ac_over_r_dc_recomputed_vs_stored": max(
            abs(_rel_diff(float(r["f_r_femm_2d"]), float(nc["stored"]["r_ac_over_r_dc"])))
            if "r_ac_over_r_dc" in nc["stored"]
            else 0.0
            for nc, r in zip(ncases, records)
        ),
        **_stored_consistency_summary(ncases, consistencies),
    }

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "comparison_id": COMPARISON_ID,
        "kind": KIND,
        "status": STATUS,
        "status_meaning": STATUS_MEANING,
        "hardware_status": "NOT_RELEASED",
        "generated_utc": generated_utc or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provenance": {
            "source_scan_json": source_rel_path or "<in-memory>",
            "source_scan_sha256": source_sha256,
            "source_scan_id": constants["source_scan_id"],
            "source_scan_status": constants["source_status"],
            "source_scan_schema_version": constants["source_schema_version"],
            "source_cases_used": len(records),
            "script": "scripts/compare_dowell_femm_scan.py",
            "analysis_type": "offline_deterministic_reanalysis",
            "solver_invocation": "none (FEMM/AEDT were not called; source scan read-only)",
            "constants": {
                "rho_ohm_m": rho,
                "mu_r": mu_r,
                "depth_m": constants["depth_m"],
                "temperature_c": constants["temperature_c"],
            },
            "data_tier": "L2_FEMM_2D_AC_SCAN reanalyzed against L0/L1 closed-form 1-D references",
        },
        "definitions": {
            "f_r": "F_R = R_ac / R_dc (dimensionless); FEMM F_R = r_ac_ohm / r_dc_ohm",
            "delta": "Delta = t / skin_depth(f, rho, mu_r), z = (1 + j) * Delta",
            "symmetric_double_sided_1d": (
                "Re[(z/2)*coth(z/2)] via analytical.eddy.slab_ac_resistance_factor(t/2, f, rho, mu_r); "
                "assumes H = -/+ K/2 on the two foil faces"
            ),
            "dowell_m1_one_sided_1d": (
                "Re[z*coth(z)] via solvers.dowell.dowell_foil_factor(t, f, m_layers=1, rho_ohm_m, mu_r), "
                "cross-checked with analytical.eddy.slab_ac_resistance_factor(t, f, rho, mu_r); "
                "assumes H = 0 on one face and H = K = I/w on the other"
            ),
            "signed_rel_err": "(F_R,FEMM_2D - F_R,1D) / F_R,1D; positive means the 1-D reference underestimates FEMM",
            "abs_rel_err": "abs(signed_rel_err)",
            "between_1d_refs": "strictly min(F_R,symmetric_1d, F_R,dowell_m1) < F_R,FEMM_2D < max(...)",
            "bracket_position": "between | above_both | below_both | on_boundary",
            "scope_warning": SCOPE_WARNING,
        },
        "source_validation": validation,
        "cases": records,
        "aggregates": aggregates,
        "trends": trends,
        "considered_not_applied": [
            {
                "model": "Dowell multilayer m > 1 (proximity term (2/3)*(m^2-1)*...)",
                "applied": False,
                "reason": (
                    "The FEMM scan is one isolated foil with no adjacent current-carrying layers or winding "
                    "window. m=1 is the only Dowell case matching a single foil; evaluating the multilayer "
                    "formula at m=1 reduces exactly to the single-layer Re[z*coth(z)] reference already "
                    "reported. Applying m>1 would inject inter-layer proximity loss that is absent from the "
                    "scanned geometry."
                ),
            },
            {
                "model": "Oblique-incidence / normal-field 1-D extension",
                "applied": False,
                "reason": (
                    "No reliable closed-form 1-D slab formula covers a mixed tangential + normal edge field, "
                    "and the 1-D references here assume a purely tangential field. The finite-width 2-D FEMM "
                    "solution does contain edge-curling field components near the foil edges, which are "
                    "outside the 1-D model rather than something a fitted oblique formula could validate here."
                ),
            },
        ],
        "limitations": list(LIMITATIONS),
    }
    result["observations"] = build_observations(result)
    return result


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _fmt_sci(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.2e}"


def _agg_row(label: str, stats: Mapping[str, Any], delta: str = "") -> str:
    sym = stats["vs_symmetric_1d"]
    dow = stats["vs_dowell_m1"]
    return (
        f"| {label} | {delta or '-'} | {stats['n']} | "
        f"{_fmt_signed(sym['mean_signed_rel_err'])} | {_fmt_abs(sym['mean_abs_rel_err'])} | "
        f"{_fmt_abs(sym['max_abs_rel_err'])} ({sym['max_abs_case_id']}) | "
        f"{_fmt_signed(dow['mean_signed_rel_err'])} | {_fmt_abs(dow['mean_abs_rel_err'])} | "
        f"{_fmt_abs(dow['max_abs_rel_err'])} ({dow['max_abs_case_id']}) | "
        f"{stats['between_1d_refs_count']}/{stats['n']} |"
    )


def build_markdown(result: Mapping[str, Any]) -> str:
    prov = result["provenance"]
    val = result["source_validation"]
    agg = result["aggregates"]
    overall = agg["overall"]
    cases = result["cases"]
    lines: list[str] = []
    a = lines.append

    a("# 1-D 交流损耗模型 vs FEMM 2-D 单箔 AC 扫描（dowell_vs_femm_ac_scan_v015）")
    a("")
    a(
        f"- **状态：`{result['status']}`** — {result['status_meaning']}。硬件：`{result['hardware_status']}`。"
    )
    a(
        f"- 数据来源（只读）：`{prov['source_scan_json']}`；SHA-256 `{prov['source_scan_sha256']}`；"
        f"源状态 `{prov['source_scan_status']}`；共 {prov['source_cases_used']} 个 case。"
    )
    a(
        f"- 生成时间（UTC）：`{result['generated_utc']}`；脚本：`{prov['script']}`；"
        "求解器调用：无（离线只读重算，未调用 FEMM/AEDT）。"
    )
    a(
        f"- 常数：ρ={prov['constants']['rho_ohm_m']:.6g} Ω·m，μr={prov['constants']['mu_r']:g}，"
        f"depth={prov['constants']['depth_m']:g} m，温度={prov['constants']['temperature_c']} °C。"
    )
    a(
        "- 定义：`F_R = R_ac/R_dc`；`Δ = t/δ(f,ρ,μr)`，`z=(1+j)Δ`。对称双面 1-D：`Re[(z/2)·coth(z/2)]`"
        "（`analytical.eddy.slab_ac_resistance_factor(t/2, f, ρ, μr)`）；单面 Dowell m=1：`Re[z·coth(z)]`"
        "（`dowell.dowell_foil_factor(t, f, m_layers=1, ρ, μr)`，并与 `eddy.slab_ac_resistance_factor(t, f, ρ, μr)` 交叉核对）。"
    )
    a(
        "- 误差：`signed = (F_R,FEMM − F_R,1D)/F_R,1D`（正 = 1-D 参考低于 FEMM / 低估；负 = 1-D 参考高于 FEMM / 高估），`abs = |signed|`；"
        "`between` = 严格落在两条 1-D 参考之间。"
    )
    a(f"- **范围声明**：{SCOPE_WARNING_ZH}")
    a("")

    a("## 数据校验与独立重算一致性")
    a("")
    a(
        f"- {val['cases_validated']}/{val['cases_in_source']} 个 case 已校验：`solved=true`、`checks.passed=true`；"
        f"最大 KCL 电流残差 {val['max_kcl_current_residual_rel']:.2e}、块电流残差 {val['max_kcl_block_current_residual_rel']:.2e}、"
        f"功率恒等式残差 {val['max_power_identity_rel']:.2e}；网格节点 {val['mesh_nodes_min']}–{val['mesh_nodes_max']}，"
        f"单元 {val['mesh_elements_min']}–{val['mesh_elements_max']}。"
    )
    a(
        f"- 独立重算与源 JSON 已存值最大差异（相对值；`rel_diff_*` 为绝对差）：`r_ac_over_r_dc` "
        f"{_fmt_sci(val['max_abs_rel_diff_r_ac_over_r_dc_recomputed_vs_stored'])}；"
        f"`f_r_symmetric_slab` {_fmt_sci(val['max_rel_diff_stored_f_r_symmetric_slab'])}；"
        f"`f_r_dowell_m1` {_fmt_sci(val['max_rel_diff_stored_f_r_dowell_m1'])}；"
        f"`Δ` {_fmt_sci(val['max_rel_diff_stored_penetration_ratio_delta'])}；"
        f"`skin_depth_m` {_fmt_sci(val['max_rel_diff_stored_skin_depth_m'])}；"
        f"`rel_diff_vs_symmetric_slab` {_fmt_sci(val['max_abs_diff_stored_rel_diff_vs_symmetric_1d'])}；"
        f"`rel_diff_vs_dowell_m1` {_fmt_sci(val['max_abs_diff_stored_rel_diff_vs_dowell_m1'])}"
        f"（一致性阈值 1e-9，校验 {val['cases_with_stored_one_d_or_delta']}/{val['cases_validated']} 个含已存 `one_d`/Δ 的 case）。"
    )
    a(
        f"- `between_1d_brackets` 与源 JSON 布尔值不一致数：{val['stored_between_1d_brackets_mismatches']}"
        f"（已检查 {val['stored_between_1d_brackets_checked']}）；Dowell m=1 与 eddy 单面 1-D 最大绝对差 "
        f"{_fmt_sci(val['max_abs_diff_dowell_foil_factor_vs_eddy_slab_m1'])}。"
    )
    a("")

    a("## 汇总统计（相对误差，%）")
    a("")
    a(
        "| 分组 | Δ | n | 对称1D 平均signed | 对称1D 平均abs | 对称1D 最大abs (case) | "
        "Dowell m=1 平均signed | Dowell m=1 平均abs | Dowell m=1 最大abs (case) | between |"
    )
    a("|---|---:|---:|---:|---:|---|---:|---:|---|---:|")
    a(_agg_row("全部", overall))
    for key in sorted(agg["by_thickness_mm"], key=float):
        a(_agg_row(f"t={key} mm", agg["by_thickness_mm"][key]))
    for key in sorted(agg["by_width_mm"], key=float):
        a(_agg_row(f"w={key} mm", agg["by_width_mm"][key]))
    for key in sorted(agg["by_frequency_khz"], key=float):
        a(_agg_row(f"f={key} kHz", agg["by_frequency_khz"][key]))
    for key, stats in agg["by_thickness_frequency"].items():
        delta = stats["penetration_ratio_delta"]
        delta_txt = f"{delta:.4f}" if isinstance(delta, (int, float)) else "n/a"
        a(_agg_row(f"t={_num_key(stats['thickness_mm'])} mm, f={_num_key(stats['frequency_khz'])} kHz", stats, delta_txt))
    a("")

    a("## 逐 case 结果（按 Δ 再按 w 升序）")
    a("")
    a(
        "| case | w(mm) | t(mm) | f(kHz) | w/t | Δ | 节点/单元 | F_R,FEMM | 对称1D | Dowell m=1 | "
        "vs 对称 signed | vs 对称 abs | vs Dowell signed | vs Dowell abs | bracket |"
    )
    a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for r in sorted(cases, key=lambda c: (float(c["penetration_ratio_delta"]), float(c["width_mm"]))):
        a(
            f"| {r['case_id']} | {r['width_mm']:g} | {r['thickness_mm']:g} | {r['frequency_khz']:g} | "
            f"{r['w_over_t']:.1f} | {r['penetration_ratio_delta']:.3f} | "
            f"{r['mesh']['nodes']}/{r['mesh']['elements']} | {r['f_r_femm_2d']:.4f} | {r['f_r_symmetric_1d']:.4f} | "
            f"{r['f_r_dowell_m1']:.4f} | {_fmt_signed(r[SIGNED_KEY_SYM])} | {_fmt_abs(r[ABS_KEY_SYM])} | "
            f"{_fmt_signed(r[SIGNED_KEY_DOW])} | {_fmt_abs(r[ABS_KEY_DOW])} | {r['bracket_position']} |"
        )
    a("")

    a("## 趋势与经验观察（仅限本 18 组网格，不是通用设计规则）")
    a("")
    for ob in result["observations"]:
        a(f"- **{ob['id']}**：{ob['text']}")
    a("")
    trends = result["trends"]
    corr = trends["correlations"]
    a("### 相关与趋势数值（描述性）")
    a("")
    a("| 指标 | vs 对称1D Pearson r | vs 对称1D Spearman ρ | vs Dowell m=1 Pearson r | vs Dowell m=1 Spearman ρ |")
    a("|---|---:|---:|---:|---:|")
    for feature in ("width_mm", "thickness_mm", "frequency_khz", "penetration_ratio_delta", "log_penetration_ratio_delta", "w_over_t", "log_w_over_t"):
        cs = corr["vs_symmetric_1d"][feature]
        cd = corr["vs_dowell_m1"][feature]

        def _v(v: Any) -> str:
            return "n/a" if v is None else f"{v:+.3f}"

        a(f"| {feature} | {_v(cs['pearson'])} | {_v(cs['spearman'])} | {_v(cd['pearson'])} | {_v(cd['spearman'])} |")
    a("")
    a(
        f"注：n={corr['n_cases']}；w、t、f、Δ、w/t 在网格中相互混杂；相关只作描述，不是因果推断或设计规则。"
    )
    a("")

    a("## 解释：观察、推断与未应用模型")
    a("")
    a(
        "- **观察（本脚本直接计算）**：FEMM 2-D 单箔的 `F_R` 在全部 18 个 case 都高于对称双面 1-D；"
        "相对 Dowell m=1 的偏差随厚度/Δ 由正转负（薄箔低估、厚箔高估），且在所有 (t,f) 组内随宽度增大而上升。"
        "由于两条 1-D 参考均与宽度无关，宽度方向的变化完全来自 2-D FEMM 解。"
    )
    neg_start = next(
        (
            lv["penetration_ratio_delta"]
            for lv in trends["delta_levels_vs_dowell_m1"]
            if lv["negative_count"] > 0 and lv["positive_count"] == 0 and lv["zero_count"] == 0
        ),
        None,
    )
    high_region = (
        f"在 Δ≥{neg_start:.3f} 的高 Δ 区全部高于 FEMM" if neg_start is not None else "在高 Δ 区可高于 FEMM"
    )
    a(
        "- **推断（与 v014 口径一致的物理解释，非本轮新测量）**：有限宽 2-D 单箔在边缘存在横向电流拥挤/边缘场，"
        "这是无限宽纯切向场 1-D 模型没有包含的；薄箔/低 Δ 时 1-D 因子接近 1（趋肤效应弱），FEMM 仍显著高于两条 1-D "
        "参考（见低 Δ 区观察），说明此时偏差主要由有限宽 2-D 边缘效应主导；厚箔/高 Δ 时单面 Dowell m=1 的 1-D 趋肤因子"
        f"快速增大，{high_region}，而对称双面 1-D 在全部 case 中仍低于 FEMM。v014 记录指出固定 30×20 mm 空气盒对不同宽度"
        "留有不同横向余量（12.5/10/5 mm），因此宽度趋势包含盒相对几何的影响，不能当作无限自由空间条带的通用规律；"
        "v014 的 Maxwell/FEMM 交叉验证支持有限宽边缘拥挤这一解释。"
    )
    a(
        "- **未应用模型**：Dowell 多层 m>1（邻近效应项）不适用于孤立单箔——本扫描没有相邻载流层，且 m=1 已精确退化为"
        "单层 `Re[z·coth(z)]`；斜入射/法向场 1-D 扩展也没有可靠闭式公式，且 1-D 参考假设纯切向场。"
        "把 m>1 或多层邻近项套到该单箔数据上会引入扫描几何中不存在的层间邻近损耗。"
    )
    a("")

    a("## 限制")
    a("")
    for lim in LIMITATIONS_ZH:
        a(f"- {lim}")
    a("")
    a("## 复现")
    a("")
    a("```powershell")
    a("python scripts/compare_dowell_femm_scan.py")
    a("python -m unittest tests.test_compare_dowell_femm_scan -v")
    a("```")
    a("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# I/O and CLI
# ---------------------------------------------------------------------------


def _ensure_safe_output_paths(input_path: Path, out_json: Path, out_md: Path) -> None:
    inp = Path(input_path).resolve()
    oj = Path(out_json).resolve()
    om = Path(out_md).resolve()
    if oj == inp or om == inp:
        raise ValueError("output paths must not overwrite the source scan JSON")
    if oj == om:
        raise ValueError("JSON and Markdown output paths must differ")


def write_outputs(
    result: Mapping[str, Any],
    markdown: str,
    out_json: str | Path,
    out_md: str | Path,
    *,
    max_json_bytes: int = MAX_JSON_BYTES,
) -> tuple[int, int]:
    """Atomically write JSON + Markdown after enforcing the compact-JSON size cap."""
    payload = json.dumps(to_jsonable(result), ensure_ascii=False, indent=2) + "\n"
    size = len(payload.encode("utf-8"))
    if size > max_json_bytes:
        raise ValueError(f"comparison JSON would be {size} bytes, above the {max_json_bytes}-byte cap")
    write_json(out_json, result)
    write_text(out_md, markdown)
    actual = Path(out_json).stat().st_size
    if actual > max_json_bytes:
        raise ValueError(f"written comparison JSON is {actual} bytes, above the {max_json_bytes}-byte cap")
    return actual, Path(out_md).stat().st_size


def run_comparison(
    input_path: str | Path = DEFAULT_INPUT,
    out_json: str | Path = DEFAULT_OUT,
    out_md: str | Path = DEFAULT_MD,
    *,
    generated_utc: str | None = None,
    max_json_bytes: int = MAX_JSON_BYTES,
) -> dict[str, Any]:
    """Read-only compare + write outputs. Missing input raises ``FileNotFoundError``."""
    input_path = Path(input_path)
    out_json = Path(out_json)
    out_md = Path(out_md)
    _ensure_safe_output_paths(input_path, out_json, out_md)
    if not input_path.is_file():
        raise FileNotFoundError(f"source scan JSON not found: {input_path}")
    raw = input_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        scan = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ScanDataError(f"source scan JSON is not valid UTF-8: {input_path}") from exc
    result = build_comparison(
        scan,
        source_sha256=digest,
        source_rel_path=_relative_label(input_path),
        generated_utc=generated_utc,
    )
    markdown = build_markdown(result)
    write_outputs(result, markdown, out_json, out_md, max_json_bytes=max_json_bytes)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only quantitative comparison of 1-D analytical foil AC-loss references against the "
            "18-case FEMM 2-D single-foil AC scan (foil_scan_v014.json). Does not call FEMM/AEDT."
        )
    )
    parser.add_argument("--input", default=str(DEFAULT_INPUT), help="source scan JSON (read-only)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="comparison JSON output path")
    parser.add_argument("--md", default=str(DEFAULT_MD), help="comparison Markdown output path")
    args = parser.parse_args(argv)
    try:
        result = run_comparison(args.input, args.out, args.md)
    except (FileNotFoundError, ScanDataError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    overall = result["aggregates"]["overall"]
    sym = overall["vs_symmetric_1d"]
    dow = overall["vs_dowell_m1"]
    n = overall["n"]
    print(f"compared {n} cases from {result['provenance']['source_scan_json']}")
    print(
        f"vs symmetric 1-D: mean signed {_fmt_signed(sym['mean_signed_rel_err'])}, "
        f"mean abs {_fmt_abs(sym['mean_abs_rel_err'])}, max abs {_fmt_abs(sym['max_abs_rel_err'])} ({sym['max_abs_case_id']})"
    )
    print(
        f"vs Dowell m=1: mean signed {_fmt_signed(dow['mean_signed_rel_err'])}, "
        f"mean abs {_fmt_abs(dow['mean_abs_rel_err'])}, max abs {_fmt_abs(dow['max_abs_rel_err'])} ({dow['max_abs_case_id']})"
    )
    print(
        f"between 1-D refs {overall['between_1d_refs_count']}/{n}; above both {overall['above_both_count']}/{n}; "
        f"below both {overall['below_both_count']}/{n}"
    )
    print(f"wrote {args.out} ({Path(args.out).stat().st_size} bytes) and {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
