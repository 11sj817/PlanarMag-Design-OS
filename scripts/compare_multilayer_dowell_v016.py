#!/usr/bin/env python
"""V0.1.6 independent Dowell 1-D layer-resolved vs FEMM 2-D AC comparison for
the 4-layer foil block / interleaved scan (``multilayer_scan_v015.json``, 6 cases).

What this script does
---------------------
Read-only reanalysis of the existing FEMM 2-D planar time-harmonic 4-layer foil
scan (V0.1.5, ``artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json``).
No FEMM/AEDT call, no solver run, no new physical data:

* Verifies the source artifact SHA-256 against the pinned V0.1.5 digest and
  validates the source structure (6 expected cases, solved/checks, metadata
  constants, per-layer/total identities, stored Dowell reference fields,
  summary consistency where present) BEFORE using any number.
* For each of the 6 real FEMM cases (100 kHz block/interleaved fine + coarse
  copper mesh, 400 kHz block/interleaved fine) independently recomputes the
  Dowell 1-D reference with ``planarmag.solvers.dowell.engine``:
  ``FoilLayer`` + ``foil_layer_sequence_loss`` using the same bottom-to-top sign
  pattern, 0.5 A peak per layer (I_rms = 0.5/sqrt(2) A), rho = 1.724e-8 ohm*m,
  mu_r = 1, and scales per-metre losses by the 1 m extrusion depth so that the
  total DC loss is aligned to P_dc = 0.001724 W.  The layer-resolved total F_R
  is also cross-checked against the closed-form ``dowell_foil_factor`` with the
  equivalent classical layer count (m = 2 for the [+, +, -, -] block because
  the MMF profile 0 -> K -> 2K -> K -> 0 is two mirrored 2-layer halves; m = 1
  for the interleaved [+, -, +, -] stack where each foil sees a one-sided
  field).  The naive m = 4 unidirectional formula is NOT applied to these
  windings and is recorded only as a warning.
* FEMM per-layer Joule loss is taken from the per-layer block integral
  ``block_resistive_loss_w`` (time-average, type 4), NOT from the terminal real
  power ``0.5*Re(V_k*conj(I_k))`` which can differ strongly layer by layer due
  to mutual-field real-power transfer.  Both are recorded; only the block
  integral and the summed identities are used for F_R / loss comparison.
* Compares total F_R, per-layer F_R and loss shares, P_ac, interleaved/block
  ratio and reduction percentage, signed/absolute relative deviations, trend
  consistency, two-mesh noise at 100 kHz, and summaries by frequency, topology,
  mesh tag, layer position (outer/inner) and layer index.

What this script does NOT do
----------------------------
The 1-D reference assumes infinite-width foils, purely tangential magnetic
field, uniform linear material, sinusoidal steady state and a **closed magnetic
window** (net ampere-turn sum zero with H = 0 below the first and above the
last layer, all return MMF inside the stack).  The FEMM 2-D model is a
core-less, open-boundary stack of four finite-width (10 mm) foils in air gaps
inside a 30 x 20 mm A = 0 air box: return flux can spread around the foil
edges, the magnetic window is open and normal/edge field components exist.
Deviations are therefore a model-form difference, not a solver error estimate
and not experimental validation.  Oblique/normal-field 1-D formulas are
deliberately NOT applied.  This is a same-geometry 2-D research comparison of
6 bounded cases, NOT a transformer design rule, NOT a correction-factor fit and
NOT surrogate training data.  Hardware remains NOT_RELEASED.

Outputs (compact, < 200 KB JSON)
--------------------------------
Default: ``artifacts/validation/dowell_vs_femm_multilayer_v016.json`` and ``.md``.
Existing artifacts, including ``multilayer_scan_v015.json``, are read-only.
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
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.core.io import to_jsonable, write_json, write_text  # noqa: E402
from planarmag.solvers.dowell.engine import (  # noqa: E402
    FoilLayer,
    dowell_foil_factor,
    foil_layer_sequence_loss,
    penetration_ratio,
)

SCHEMA_VERSION = "1.0"
COMPARISON_ID = "dowell_vs_femm_multilayer_v016"
KIND = "offline_read_only_comparison_dowell_1d_layer_resolved_vs_femm_2d_ac_multilayer_stack"
STATUS = "COMPLETED"
STATUS_MEANING = (
    "对 V0.1.5 四层箔扫描全部 6 个真实 FEMM case 的确定性只读重算对照已完成；输入 SHA-256 与固定源摘要一致，"
    "独立重算的 Dowell 层解析总 F_R/每层 F_R/P_ac 与源 JSON 已存值在 1e-9 内一致，闭式等效层数交叉核对通过；"
    "这不是新的求解器运行，也不是变压器设计规则或硬件验证"
)

DEFAULT_INPUT = ROOT / "artifacts" / "data_factory" / "femm_ac_probe" / "multilayer_scan_v015.json"
DEFAULT_OUT = ROOT / "artifacts" / "validation" / "dowell_vs_femm_multilayer_v016.json"
DEFAULT_MD = ROOT / "artifacts" / "validation" / "dowell_vs_femm_multilayer_v016.md"
MAX_JSON_BYTES = 200 * 1024

# Pinned V0.1.5 source digest (111,471 bytes). Changing the source requires a
# deliberate review and update of this pin.
EXPECTED_SOURCE_SHA256 = "424c9586b2006483b22b451c940a9db00d2324e3b389b6a7eb068fdad27d2972"
EXPECTED_SOURCE_SCAN_ID = "femm_ac_multilayer_scan_v015"
EXPECTED_SOURCE_STATUS = "VERIFIED_LIVE_AC"
EXPECTED_SOURCE_SCHEMA_VERSION = "1.0"
EXPECTED_N_LAYERS = 4
EXPECTED_SIGN_PATTERNS: dict[str, tuple[int, ...]] = {
    "block": (1, 1, -1, -1),
    "interleaved": (1, -1, 1, -1),
}
# case_id -> (topology, frequency_khz, mesh_tag, role)
EXPECTED_CASES: dict[str, tuple[str, float, str, str]] = {
    "block_t0p5mm_f100khz_fine": ("block", 100.0, "fine", "primary"),
    "interleaved_t0p5mm_f100khz_fine": ("interleaved", 100.0, "fine", "primary"),
    "block_t0p5mm_f100khz_coarse": ("block", 100.0, "coarse", "mesh_check"),
    "interleaved_t0p5mm_f100khz_coarse": ("interleaved", 100.0, "coarse", "mesh_check"),
    "block_t0p5mm_f400khz_fine": ("block", 400.0, "fine", "secondary_frequency"),
    "interleaved_t0p5mm_f400khz_fine": ("interleaved", 400.0, "fine", "secondary_frequency"),
}
EXPECTED_MESH_COPPER_MM = {"fine": 0.02, "coarse": 0.035}
EXPECTED_MESH_AIR_MM = 0.25
P_DC_ALIGNMENT_W = 0.001724

# Consistency tolerances.
ONE_D_STORED_TOL = 1e-9
CLOSED_FORM_TOL = 1e-8
DC_TOL = 1e-9
POWER_LIMIT = 1e-5
CURRENT_LIMIT = 1e-5
TREND_EPS = 1e-12

SCOPE_WARNING = (
    "The Dowell 1-D layer model assumes infinite-width foils, purely tangential field, uniform linear "
    "material, sinusoidal steady state and a CLOSED magnetic window (net ampere-turn sum zero, H=0 below "
    "the first and above the last layer, all return MMF inside the stack). The FEMM 2-D scan is a core-less "
    "open-boundary stack of finite-width (10 mm) foils separated by 0.2 mm air gaps in a 30 x 20 mm A=0 air "
    "box, where return flux can spread around foil edges. Deviations are a model-form difference, not a "
    "solver error estimate, not experimental validation and not a transformer design rule."
)
SCOPE_WARNING_ZH = (
    "Dowell 1-D 层模型假设无限宽箔、纯切向磁场、均匀线性材料、正弦稳态与**闭合磁窗口**（安匝和为零，"
    "首层下方与末层上方 H=0，全部回流磁动势封闭在叠层内）。FEMM 2-D 扫描是无磁芯、开放边界的有限宽（10 mm）"
    "四层箔堆叠，层间为 0.2 mm 空气隙，置于 30×20 mm、A=0 的空气盒中，回流磁通可绕箔边缘扩散。"
    "因此偏差是模型形式差异，不是求解器误差、不是实验验证，也不是变压器设计规则。"
)

LIMITATIONS: tuple[str, ...] = (
    "Dowell 1-D (closed-form and layer-resolved foil_layer_sequence_loss) assumes infinite-width foils, "
    "purely tangential magnetic field, uniform linear material, sinusoidal steady state and a closed "
    "magnetic window (all return MMF inside the stack); it excludes finite-width edges, open-window return "
    "flux around foil edges, air-gap fringing, magnetic core, vias/ends/terminations, 3-D and thermal effects.",
    "Source FEMM scan is a 2-D planar time-harmonic extrusion (depth 1 m) of four 10 x 0.5 mm copper foils "
    "with 0.2 mm air gaps in a core-less 30 x 20 mm A=0 air box at 20 degC, rho = 1.724e-8 ohm*m, mu_r = 1, "
    "prescribed real +/-0.5 A peak per layer. It has no core, no 3-D terminations and no experimental anchor.",
    "Only two copper meshes (fine 0.020 mm / coarse 0.035 mm, air 0.250 mm) at 100 kHz and fine mesh only at "
    "400 kHz; the coarse/fine pair is a two-mesh noise check, not a mesh-convergence proof or Richardson "
    "extrapolation. No spatial field/B/H map is included.",
    "Per-layer FEMM Joule loss is the block-integral block_resistive_loss_w (time-average). The per-layer "
    "terminal real power 0.5*Re(V_k*conj(I_k)) differs strongly layer by layer because mutual fields transfer "
    "real power between layers; only the sum over layers equals total loss and it must NOT be used as "
    "layer-k Joule loss.",
    "The six-case grid varies only layer order (block/interleaved), frequency (100/400 kHz) and copper mesh "
    "(100 kHz); width, thickness, gap, temperature and material are fixed. All trends/ranges are empirical "
    "descriptions of these 6 cases only, NOT transformer design rules, NOT a correction-factor fit and NOT "
    "surrogate training data.",
    "FEMM total F_R falling below Dowell F_R is a model-form difference between a 2-D open, core-less "
    "finite-width stack and a 1-D closed-window infinite-width stack; it is not a solver error estimate and "
    "does not validate either model against experiment.",
    "Hardware is NOT_RELEASED; this is an L2 research-scan reanalysis against an L1 1-D layer model, not a "
    "production AC adapter.",
)

LIMITATIONS_ZH: tuple[str, ...] = (
    "Dowell 1-D（闭式与层解析 foil_layer_sequence_loss）假设无限宽箔、纯切向磁场、均匀线性材料、正弦稳态与"
    "闭合磁窗口（全部回流磁动势封闭在叠层内）；不包含有限宽边缘、绕箔边缘扩散的开放窗口回流磁通、空气隙边缘场、"
    "磁芯、过孔/端部/端接、3-D 或热效应。",
    "源 FEMM 扫描是四片 10×0.5 mm 铜箔、0.2 mm 空气隙、无磁芯 30×20 mm A=0 空气盒内的 2-D planar 时谐挤出"
    "（深度 1 m），20 °C、ρ=1.724e-8 Ω·m、μr=1、每层指定实峰值 ±0.5 A；无磁芯、无 3-D 端接、无实验锚点。",
    "仅有两档铜网格（细 0.020 mm / 粗 0.035 mm，空气 0.250 mm）且仅 100 kHz 有粗细对；400 kHz 只有细网格。"
    "粗细对只是两档网格噪声检查，不是网格收敛证明或 Richardson 外推；也没有 B/H 场分布图。",
    "每层 FEMM 焦耳损耗取自块积分 block_resistive_loss_w（时间平均）。每层端口有功 0.5·Re(V_k·conj(I_k)) 因层间"
    "互感实功率转移而逐层差异很大，只有所有层求和才等于总损耗；它绝不能当作第 k 层焦耳损耗使用。",
    "6 个 case 只改变层序（block/interleaved）、频率（100/400 kHz）与 100 kHz 铜网格（粗/细）；宽度、厚度、"
    "间隙、温度与材料固定。所有趋势/范围仅描述这 6 个算例，不是变压器设计规则、不是修正系数拟合，也不是"
    "代理模型训练数据。",
    "FEMM 总 F_R 低于 Dowell 是 2-D 开放、无磁芯、有限宽堆叠与 1-D 闭合窗口、无限宽堆叠之间的模型形式差异，"
    "不是求解器误差估计，也不构成任一模型对实验的验证。",
    "硬件状态 NOT_RELEASED；本文件是 L2 研究扫描相对 L1 一维层模型的再分析，不是生产级 AC 适配器。",
)


class ScanDataError(ValueError):
    """Raised when the source scan JSON is missing, malformed or inconsistent."""


class SourceIntegrityError(ScanDataError):
    """Raised when the source scan SHA-256 does not match the pinned/expected digest."""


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


def _nonempty_sequence(value: Any, what: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or not value:
        raise ScanDataError(f"{what} must be a non-empty list")
    return value


def _float_list(value: Any, length: int, what: str, *, positive: bool = False) -> list[float]:
    seq = _nonempty_sequence(value, what)
    if len(seq) != length:
        raise ScanDataError(f"{what} must have length {length}, got {len(seq)}")
    if positive:
        return [_finite_positive(v, f"{what}[{i}]") for i, v in enumerate(seq)]
    return [_finite_number(v, f"{what}[{i}]") for i, v in enumerate(seq)]


def _rel_diff(value: float, reference: float) -> float:
    if reference == 0.0:
        raise ValueError("reference must be non-zero")
    return (value - reference) / reference


def _rel_close(value: float, expected: float, what: str, tol: float = ONE_D_STORED_TOL) -> None:
    scale = abs(expected) if expected != 0.0 else 1.0
    if abs(value - expected) > tol * scale:
        raise ScanDataError(f"{what}: {value!r} is inconsistent with expected {expected!r} (rel tol {tol:g})")


def _abs_close(value: float, expected: float, what: str, tol: float = 1e-9) -> None:
    if abs(value - expected) > tol:
        raise ScanDataError(f"{what}: {value!r} is inconsistent with expected {expected!r} (abs tol {tol:g})")


def _complex_pair(value: Any, what: str) -> tuple[float, float]:
    mapping = _mapping(value, what)
    return _finite_number(mapping.get("re"), f"{what}.re"), _finite_number(mapping.get("im"), f"{what}.im")


def _num_key(value: float) -> str:
    return f"{float(value):g}"


def _relative_label(path: Path) -> str:
    """Repo-relative POSIX label when possible; never an absolute host path."""
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


# ---------------------------------------------------------------------------
# Dowell 1-D layer-resolved reference (independent recomputation)
# ---------------------------------------------------------------------------


def equivalent_classical_m_layers(sign_pattern: Sequence[int]) -> int:
    """Maximum |partial MMF sum| for a unit-current layer sign pattern.

    For equal-magnitude layer currents the layer-resolved total F_R equals the
    classical Dowell closed form with m = peak normalized MMF.  Block [+, +, -,
    -] -> 2 (two mirrored 2-layer halves); interleaved [+, -, +, -] -> 1 (each
    foil sees a one-sided field).  This is NOT m = n_layers in general.
    """
    if not sign_pattern:
        raise ValueError("sign_pattern must be non-empty")
    cumulative = 0
    peak = 0
    for sign in sign_pattern:
        if sign not in (-1, 1):
            raise ValueError(f"sign_pattern entries must be +1 or -1, got {sign!r}")
        cumulative += int(sign)
        peak = max(peak, abs(cumulative))
    if cumulative != 0:
        raise ValueError("sign_pattern must close the magnetic window (sum = 0)")
    return peak


def dowell_layer_reference(
    constants: Mapping[str, Any], topology: str, frequency_hz: float
) -> dict[str, Any]:
    """Recompute the Dowell 1-D layer-resolved reference for one topology/frequency.

    Uses ``FoilLayer`` / ``foil_layer_sequence_loss`` from the repository engine
    with signed RMS layer currents ``sign_k * I_peak/sqrt(2)``.  Per-metre
    losses are multiplied by the extrusion depth so all energies are in W for
    the same 1 m deep 2-D coupon as FEMM.
    """
    if topology not in EXPECTED_SIGN_PATTERNS:
        raise ValueError(f"unknown topology: {topology!r}")
    thickness = float(constants["thickness_m"])
    width = float(constants["width_m"])
    depth = float(constants["depth_m"])
    i_rms = float(constants["i_rms_a"])
    rho = float(constants["rho_ohm_m"])
    mu_r = float(constants["mu_r"])
    signs = constants["sign_patterns"][topology]
    layers = [
        FoilLayer(f"L{index + 1}", thickness, width, float(signs[index]) * i_rms)
        for index in range(len(signs))
    ]
    res = foil_layer_sequence_loss(layers, frequency_hz, rho_ohm_m=rho, mu_r=mu_r)
    per_layer_p_dc_w = [float(row["p_dc_w_per_m"]) * depth for row in res["layers"]]
    per_layer_p_ac_w = [float(row["p_ac_w_per_m"]) * depth for row in res["layers"]]
    per_layer_f_r = [float(row["f_r"]) for row in res["layers"]]
    total_p_dc_w = float(res["total_p_dc_w_per_m"]) * depth
    total_p_ac_w = float(res["total_p_ac_w_per_m"]) * depth
    f_r_total = float(res["f_r_total"])
    r_dc_layer = float(constants["r_dc_layer_ohm"])
    r_ac_per_layer = [f_r * r_dc_layer for f_r in per_layer_f_r]
    m_eff = equivalent_classical_m_layers(signs)
    classical = float(dowell_foil_factor(thickness, frequency_hz, m_layers=m_eff, rho_ohm_m=rho, mu_r=mu_r))
    closed_form_rel_diff = (f_r_total - classical) / classical
    if abs(closed_form_rel_diff) > CLOSED_FORM_TOL:
        raise RuntimeError(
            f"layer-resolved Dowell F_R ({f_r_total!r}) disagrees with closed form m={m_eff} "
            f"({classical!r}) by {closed_form_rel_diff:.3e}"
        )
    return {
        "method": "planarmag.solvers.dowell.engine.FoilLayer + foil_layer_sequence_loss (1-D foil boundary-field diffusion)",
        "equivalent_classical_m_layers": m_eff,
        "f_r_classical_closed_form": classical,
        "classical_rel_diff": closed_form_rel_diff,
        "r_dc_layer_ohm": r_dc_layer,
        "total_p_dc_w": total_p_dc_w,
        "total_p_ac_w": total_p_ac_w,
        "r_ac_total_series_equiv_ohm": float(sum(r_ac_per_layer)),
        "f_r_total": f_r_total,
        "per_layer": [
            {
                "layer_id": str(res["layers"][i]["layer_id"]),
                "i_rms_a": float(res["layers"][i]["i_rms_a"]),
                "p_dc_w": per_layer_p_dc_w[i],
                "p_ac_w": per_layer_p_ac_w[i],
                "f_r": per_layer_f_r[i],
                "r_ac_ohm": r_ac_per_layer[i],
                "loss_share": per_layer_p_ac_w[i] / total_p_ac_w,
                "h_bottom_a_per_m": float(res["layers"][i]["h_bottom_a_per_m"]),
                "h_top_a_per_m": float(res["layers"][i]["h_top_a_per_m"]),
            }
            for i in range(len(signs))
        ],
    }


# ---------------------------------------------------------------------------
# Source scan loading / validation
# ---------------------------------------------------------------------------


def _extract_constants(scan: Any) -> dict[str, Any]:
    scan = _mapping(scan, "scan")
    if scan.get("scan_id") != EXPECTED_SOURCE_SCAN_ID:
        raise ScanDataError(
            f"scan.scan_id must be {EXPECTED_SOURCE_SCAN_ID!r}, got {scan.get('scan_id')!r}"
        )
    if scan.get("status") != EXPECTED_SOURCE_STATUS:
        raise ScanDataError(
            f"scan.status must be {EXPECTED_SOURCE_STATUS!r}, got {scan.get('status')!r}"
        )
    if str(scan.get("schema_version")) != EXPECTED_SOURCE_SCHEMA_VERSION:
        raise ScanDataError(
            f"scan.schema_version must be {EXPECTED_SOURCE_SCHEMA_VERSION!r}, got {scan.get('schema_version')!r}"
        )
    metadata = _mapping(scan.get("metadata"), "scan.metadata")
    model = _mapping(metadata.get("model"), "scan.metadata.model")
    settings = _mapping(model.get("settings"), "scan.metadata.model.settings")
    material = _mapping(model.get("material"), "scan.metadata.model.material")
    copper = _mapping(material.get("copper"), "scan.metadata.model.material.copper")
    circuits = _mapping(model.get("circuits"), "scan.metadata.model.circuits")

    width_mm = _finite_positive(settings.get("width_mm"), "settings.width_mm")
    thickness_mm = _finite_positive(settings.get("thickness_mm"), "settings.thickness_mm")
    layer_gap_mm = _finite_positive(settings.get("layer_gap_mm"), "settings.layer_gap_mm")
    n_layers = _positive_int(settings.get("n_layers"), "settings.n_layers")
    if n_layers != EXPECTED_N_LAYERS:
        raise ScanDataError(f"settings.n_layers must be {EXPECTED_N_LAYERS}, got {n_layers}")
    depth_m = _finite_positive(settings.get("depth_m"), "settings.depth_m")
    i_peak = _finite_positive(settings.get("current_per_layer_peak_a"), "settings.current_per_layer_peak_a")
    rho = _finite_positive(settings.get("rho_ohm_m"), "settings.rho_ohm_m")
    mu_r = _finite_positive(settings.get("mu_r"), "settings.mu_r")
    temperature = settings.get("temperature_c")
    temperature_c = None if temperature is None else _finite_number(temperature, "settings.temperature_c")

    _rel_close(_finite_positive(copper.get("rho_ohm_m"), "material.copper.rho_ohm_m"), rho, "material.copper.rho_ohm_m vs settings.rho_ohm_m")
    _rel_close(_finite_positive(copper.get("mu_r"), "material.copper.mu_r"), mu_r, "material.copper.mu_r vs settings.mu_r")

    signs_raw = _mapping(circuits.get("sign_patterns_bottom_to_top"), "circuits.sign_patterns_bottom_to_top")
    sign_patterns: dict[str, tuple[int, ...]] = {}
    for topology in ("block", "interleaved"):
        seq = signs_raw.get(topology)
        if not isinstance(seq, Sequence) or isinstance(seq, (str, bytes)) or len(seq) != n_layers:
            raise ScanDataError(f"circuits.sign_patterns_bottom_to_top.{topology} must be a list of {n_layers} signs")
        parsed: list[int] = []
        for i, v in enumerate(seq):
            if isinstance(v, bool) or not isinstance(v, int) or v not in (-1, 1):
                raise ScanDataError(f"circuits.sign_patterns_bottom_to_top.{topology}[{i}] must be +1 or -1")
            parsed.append(v)
        if tuple(parsed) != EXPECTED_SIGN_PATTERNS[topology]:
            raise ScanDataError(
                f"circuits.sign_patterns_bottom_to_top.{topology} must be {EXPECTED_SIGN_PATTERNS[topology]}, got {tuple(parsed)}"
            )
        sign_patterns[topology] = tuple(parsed)

    width_m = width_mm * 1e-3
    thickness_m = thickness_mm * 1e-3
    i_rms = i_peak / math.sqrt(2.0)
    r_dc_layer = rho * depth_m / (width_m * thickness_m)
    p_dc_w = n_layers * i_rms**2 * r_dc_layer
    _rel_close(_finite_positive(circuits.get("r_dc_layer_ohm"), "circuits.r_dc_layer_ohm"), r_dc_layer, "circuits.r_dc_layer_ohm vs rho*depth/(w*t)", DC_TOL)
    _rel_close(_finite_positive(circuits.get("p_dc_total_w"), "circuits.p_dc_total_w"), p_dc_w, "circuits.p_dc_total_w vs n*I_rms^2*R_dc_layer", DC_TOL)
    _rel_close(p_dc_w, P_DC_ALIGNMENT_W, "P_dc alignment label", 1e-9)

    return {
        "width_mm": width_mm,
        "thickness_mm": thickness_mm,
        "layer_gap_mm": layer_gap_mm,
        "n_layers": n_layers,
        "depth_m": depth_m,
        "width_m": width_m,
        "thickness_m": thickness_m,
        "i_peak_a": i_peak,
        "i_rms_a": i_rms,
        "rho_ohm_m": rho,
        "mu_r": mu_r,
        "temperature_c": temperature_c,
        "sign_patterns": sign_patterns,
        "r_dc_layer_ohm": r_dc_layer,
        "p_dc_w": p_dc_w,
        "source_status": scan.get("status"),
        "source_scan_id": scan.get("scan_id"),
        "source_schema_version": scan.get("schema_version"),
        "metadata": metadata,
    }


def _normalize_dowell_stored(raw: Any, where: str, constants: Mapping[str, Any], femm_f_r_total: float) -> dict[str, Any]:
    d = _mapping(raw, f"{where}.dowell_1d")
    method = d.get("method")
    if not isinstance(method, str) or "foil_layer_sequence_loss" not in method:
        raise ScanDataError(f"{where}.dowell_1d.method must reference foil_layer_sequence_loss, got {method!r}")
    n = int(constants["n_layers"])
    i_rms = float(constants["i_rms_a"])
    r_dc_layer = float(constants["r_dc_layer_ohm"])
    p_dc = float(constants["p_dc_w"])
    per_layer_f_r = _float_list(d.get("per_layer_f_r"), n, f"{where}.dowell_1d.per_layer_f_r", positive=True)
    per_layer_p_ac = _float_list(d.get("per_layer_p_ac_w"), n, f"{where}.dowell_1d.per_layer_p_ac_w", positive=True)
    h_bottom = _float_list(d.get("per_layer_h_bottom_a_per_m"), n, f"{where}.dowell_1d.per_layer_h_bottom_a_per_m")
    h_top = _float_list(d.get("per_layer_h_top_a_per_m"), n, f"{where}.dowell_1d.per_layer_h_top_a_per_m")
    if any(v < -1e-9 for v in (*h_bottom, *h_top)):
        raise ScanDataError(f"{where}.dowell_1d H magnitudes must be non-negative")

    current_rms = _finite_positive(d.get("current_rms_per_layer_a"), f"{where}.dowell_1d.current_rms_per_layer_a")
    stored_r_dc = _finite_positive(d.get("r_dc_layer_ohm"), f"{where}.dowell_1d.r_dc_layer_ohm")
    stored_r_dc_total = _finite_positive(d.get("r_dc_total_series_equiv_ohm"), f"{where}.dowell_1d.r_dc_total_series_equiv_ohm")
    stored_p_dc = _finite_positive(d.get("total_p_dc_w"), f"{where}.dowell_1d.total_p_dc_w")
    stored_p_ac = _finite_positive(d.get("total_p_ac_w"), f"{where}.dowell_1d.total_p_ac_w")
    stored_f_r = _finite_positive(d.get("f_r_total"), f"{where}.dowell_1d.f_r_total")
    stored_r_ac = _finite_positive(d.get("r_ac_total_series_equiv_ohm"), f"{where}.dowell_1d.r_ac_total_series_equiv_ohm")
    stored_over_femm = _finite_positive(d.get("r_ac_over_femm_r_ac_total"), f"{where}.dowell_1d.r_ac_over_femm_r_ac_total")

    _rel_close(current_rms, i_rms, f"{where}.dowell_1d.current_rms_per_layer_a", ONE_D_STORED_TOL)
    _rel_close(stored_r_dc, r_dc_layer, f"{where}.dowell_1d.r_dc_layer_ohm", ONE_D_STORED_TOL)
    _rel_close(stored_r_dc_total, n * r_dc_layer, f"{where}.dowell_1d.r_dc_total_series_equiv_ohm", ONE_D_STORED_TOL)
    _rel_close(stored_p_dc, p_dc, f"{where}.dowell_1d.total_p_dc_w", ONE_D_STORED_TOL)
    _rel_close(stored_p_ac, sum(per_layer_p_ac), f"{where}.dowell_1d.total_p_ac_w vs sum(per_layer_p_ac_w)", ONE_D_STORED_TOL)
    _rel_close(stored_f_r, sum(per_layer_f_r) / n, f"{where}.dowell_1d.f_r_total vs mean(per_layer_f_r)", ONE_D_STORED_TOL)
    _rel_close(stored_f_r, stored_p_ac / stored_p_dc, f"{where}.dowell_1d.f_r_total vs P_ac/P_dc", ONE_D_STORED_TOL)
    _rel_close(stored_r_ac, stored_r_dc_total * stored_f_r, f"{where}.dowell_1d.r_ac_total_series_equiv_ohm", ONE_D_STORED_TOL)
    _rel_close(stored_f_r / femm_f_r_total, stored_over_femm, f"{where}.dowell_1d.r_ac_over_femm_r_ac_total", ONE_D_STORED_TOL)
    return {
        "method": method,
        "current_rms_per_layer_a": current_rms,
        "r_dc_layer_ohm": stored_r_dc,
        "r_dc_total_series_equiv_ohm": stored_r_dc_total,
        "total_p_dc_w": stored_p_dc,
        "total_p_ac_w": stored_p_ac,
        "f_r_total": stored_f_r,
        "r_ac_total_series_equiv_ohm": stored_r_ac,
        "per_layer_f_r": per_layer_f_r,
        "per_layer_p_ac_w": per_layer_p_ac,
        "per_layer_h_bottom_a_per_m": h_bottom,
        "per_layer_h_top_a_per_m": h_top,
        "r_ac_over_femm_r_ac_total": stored_over_femm,
    }


def _normalize_layer(raw: Any, index: int, where: str, constants: Mapping[str, Any]) -> dict[str, Any]:
    n = int(constants["n_layers"])
    lay = _mapping(raw, f"{where}.layers[{index}]")
    lwhere = f"{where}.L{index + 1}"
    layer_index = _positive_int(lay.get("layer_index"), f"{lwhere}.layer_index")
    if layer_index != index + 1:
        raise ScanDataError(f"{lwhere}.layer_index must be {index + 1}, got {layer_index}")
    circuit_name = lay.get("circuit_name")
    if not isinstance(circuit_name, str) or circuit_name != f"L{index + 1}":
        raise ScanDataError(f"{lwhere}.circuit_name must be 'L{index + 1}', got {circuit_name!r}")
    y_center_mm = _finite_number(lay.get("y_center_mm"), f"{lwhere}.y_center_mm")

    topology = str(constants["_topology"])
    sign = constants["sign_patterns"][topology][index]
    ipk_sign = sign * float(constants["i_peak_a"])
    current_set = _finite_number(lay.get("current_set_peak_a"), f"{lwhere}.current_set_peak_a")
    _rel_close(current_set, ipk_sign, f"{lwhere}.current_set_peak_a vs sign*I_peak", ONE_D_STORED_TOL)

    i_re, i_im = _complex_pair(lay.get("current_femm"), f"{lwhere}.current_femm")
    _rel_close(i_re, current_set, f"{lwhere}.current_femm.re vs current_set_peak_a", CURRENT_LIMIT)
    if abs(i_im) > CURRENT_LIMIT * max(1.0, abs(current_set)):
        raise ScanDataError(f"{lwhere}.current_femm.im is not ~0: {i_im!r}")
    v_re, v_im = _complex_pair(lay.get("voltage_femm"), f"{lwhere}.voltage_femm")
    z_re, z_im = _complex_pair(lay.get("z_terminal_ohm"), f"{lwhere}.z_terminal_ohm")
    z = complex(z_re, z_im)
    i_ph = complex(i_re, i_im)
    if abs(z * i_ph - complex(v_re, v_im)) > 1e-6 * max(1.0, abs(complex(v_re, v_im))):
        raise ScanDataError(f"{lwhere}.z_terminal_ohm*current does not reproduce voltage_femm")

    terminal_real = _finite_number(lay.get("terminal_real_power_w"), f"{lwhere}.terminal_real_power_w")
    expected_real = 0.5 * (v_re * i_re + v_im * i_im)  # peak-phasor convention: 0.5*Re(V*conj(I))
    _abs_close(terminal_real, expected_real, f"{lwhere}.terminal_real_power_w vs 0.5*Re(V*conj(I))", 1e-9)
    if "terminal_reactive_power_var" in lay and lay.get("terminal_reactive_power_var") is not None:
        q_stored = _finite_number(lay.get("terminal_reactive_power_var"), f"{lwhere}.terminal_reactive_power_var")
        q_expected = 0.5 * (v_im * i_re - v_re * i_im)
        _abs_close(q_stored, q_expected, f"{lwhere}.terminal_reactive_power_var vs 0.5*Im(V*conj(I))", 1e-9)

    p_block = _finite_positive(lay.get("block_resistive_loss_w"), f"{lwhere}.block_resistive_loss_w")
    p_block_total = _finite_positive(lay.get("block_total_loss_w"), f"{lwhere}.block_total_loss_w")
    _rel_close(p_block_total, p_block, f"{lwhere}.block_total_loss_w vs block_resistive_loss_w", ONE_D_STORED_TOL)
    area = _finite_positive(lay.get("block_copper_area_m2"), f"{lwhere}.block_copper_area_m2")
    _rel_close(area, float(constants["width_m"]) * float(constants["thickness_m"]), f"{lwhere}.block_copper_area_m2 vs w*t", 1e-6)

    bc_re, bc_im = _complex_pair(lay.get("block_current"), f"{lwhere}.block_current")
    _rel_close(bc_re, current_set, f"{lwhere}.block_current.re vs current_set_peak_a", CURRENT_LIMIT)
    if abs(bc_im) > CURRENT_LIMIT * max(1.0, abs(current_set)):
        raise ScanDataError(f"{lwhere}.block_current.im is not ~0: {bc_im!r}")

    r_dc_layer = _finite_positive(lay.get("r_dc_layer_ohm"), f"{lwhere}.r_dc_layer_ohm")
    _rel_close(r_dc_layer, float(constants["r_dc_layer_ohm"]), f"{lwhere}.r_dc_layer_ohm", ONE_D_STORED_TOL)

    p_dc_layer_peak = 0.5 * current_set**2 * r_dc_layer
    r_ac_recomputed = p_block / (0.5 * current_set**2)
    f_r_recomputed = p_block / p_dc_layer_peak
    r_ac_stored = _finite_positive(lay.get("r_ac_from_loss_ohm"), f"{lwhere}.r_ac_from_loss_ohm")
    f_r_stored = _finite_positive(lay.get("f_r_from_loss"), f"{lwhere}.f_r_from_loss")
    _rel_close(r_ac_stored, r_ac_recomputed, f"{lwhere}.r_ac_from_loss_ohm vs P_block/(0.5*I^2)", ONE_D_STORED_TOL)
    _rel_close(f_r_stored, f_r_recomputed, f"{lwhere}.f_r_from_loss vs P_block/(0.5*I^2*R_dc_layer)", ONE_D_STORED_TOL)
    if f_r_recomputed < 1.0 - 1e-6:
        raise ScanDataError(f"{lwhere}: F_R from block loss {f_r_recomputed!r} is below 1")

    return {
        "layer_index": layer_index,
        "layer_id": f"L{index + 1}",
        "circuit_name": circuit_name,
        "y_center_mm": y_center_mm,
        "current_set_peak_a": current_set,
        "voltage_femm": {"re": v_re, "im": v_im},
        "z_terminal_ohm": {"re": z_re, "im": z_im, "magnitude": abs(z)},
        "terminal_real_power_w": terminal_real,
        "p_block_loss_w": p_block,
        "p_block_total_w": p_block_total,
        "block_copper_area_m2": area,
        "r_dc_layer_ohm": r_dc_layer,
        "r_ac_ohm": r_ac_recomputed,
        "f_r": f_r_recomputed,
    }


def _normalize_case(raw: Any, index: int, constants: Mapping[str, Any]) -> dict[str, Any]:
    raw = _mapping(raw, f"cases[{index}]")
    case_id = raw.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        raise ScanDataError(f"cases[{index}].case_id must be a non-empty string")
    if case_id not in EXPECTED_CASES:
        raise ScanDataError(f"unexpected case_id: {case_id!r}")
    where = f"case {case_id}"
    topology, expected_freq_khz, expected_mesh_tag, expected_role = EXPECTED_CASES[case_id]
    if raw.get("topology") != topology:
        raise ScanDataError(f"{where}: topology must be {topology!r}, got {raw.get('topology')!r}")
    if raw.get("mesh_tag") != expected_mesh_tag:
        raise ScanDataError(f"{where}: mesh_tag must be {expected_mesh_tag!r}, got {raw.get('mesh_tag')!r}")
    if raw.get("role") != expected_role:
        raise ScanDataError(f"{where}: role must be {expected_role!r}, got {raw.get('role')!r}")

    frequency_khz = _finite_positive(raw.get("frequency_khz"), f"{where}.frequency_khz")
    frequency_hz = _finite_positive(raw.get("frequency_hz"), f"{where}.frequency_hz")
    _rel_close(frequency_khz, expected_freq_khz, f"{where}.frequency_khz vs expected case grid", 1e-9)
    _rel_close(frequency_hz, frequency_khz * 1e3, f"{where}.frequency_hz vs frequency_khz*1e3", 1e-9)
    thickness_mm = _finite_positive(raw.get("thickness_mm"), f"{where}.thickness_mm")
    _rel_close(thickness_mm, float(constants["thickness_mm"]), f"{where}.thickness_mm vs settings", 1e-9)
    depth_m = _finite_positive(raw.get("depth_m"), f"{where}.depth_m")
    _rel_close(depth_m, float(constants["depth_m"]), f"{where}.depth_m vs settings", 1e-9)

    copper_mm = _finite_positive(raw.get("mesh_copper_mm"), f"{where}.mesh_copper_mm")
    air_mm = _finite_positive(raw.get("mesh_air_mm"), f"{where}.mesh_air_mm")
    _rel_close(copper_mm, EXPECTED_MESH_COPPER_MM[expected_mesh_tag], f"{where}.mesh_copper_mm", 1e-9)
    _rel_close(air_mm, EXPECTED_MESH_AIR_MM, f"{where}.mesh_air_mm", 1e-9)

    if raw.get("solved") is not True:
        raise ScanDataError(f"{where}: solved is not true; refusing to compare an unsolved case")
    if "error" not in raw or raw.get("error") is not None:
        raise ScanDataError(f"{where}: error must be present and null, got {raw.get('error')!r}")
    checks = _mapping(raw.get("checks"), f"{where}.checks")
    if checks.get("passed") is not True:
        raise ScanDataError(f"{where}: checks.passed is not true; refusing to compare a failed case")
    residuals = {}
    for key in (
        "current_residual_rel",
        "net_ampturn_residual_rel",
        "block_current_residual_rel",
        "net_block_current_residual_rel",
        "power_identity_total_rel",
    ):
        val = _finite_nonnegative(checks.get(key), f"{where}.checks.{key}")
        if val > POWER_LIMIT:
            raise ScanDataError(f"{where}.checks.{key} = {val!r} exceeds {POWER_LIMIT:g}")
        residuals[key] = val

    mesh = _mapping(raw.get("mesh"), f"{where}.mesh")
    nodes = _positive_int(mesh.get("nodes"), f"{where}.mesh.nodes")
    elements = _positive_int(mesh.get("elements"), f"{where}.mesh.elements")

    skin_stored = _finite_positive(raw.get("skin_depth_m"), f"{where}.skin_depth_m")
    delta_stored = _finite_positive(raw.get("penetration_ratio_delta"), f"{where}.penetration_ratio_delta")
    centers = _float_list(raw.get("layer_centers_mm"), int(constants["n_layers"]), f"{where}.layer_centers_mm")
    if any(b <= a for a, b in zip(centers, centers[1:])):
        raise ScanDataError(f"{where}.layer_centers_mm must be strictly increasing")

    signs = constants["sign_patterns"][topology]
    setup_peak = _float_list(
        raw.get("current_distribution_set_peak_a"),
        int(constants["n_layers"]),
        f"{where}.current_distribution_set_peak_a",
    )
    for i, (val, sign) in enumerate(zip(setup_peak, signs)):
        _rel_close(val, sign * float(constants["i_peak_a"]), f"{where}.current_distribution_set_peak_a[{i}]", ONE_D_STORED_TOL)

    case_constants = dict(constants)
    case_constants["_topology"] = topology
    raw_layers = _nonempty_sequence(raw.get("layers"), f"{where}.layers")
    if len(raw_layers) != int(constants["n_layers"]):
        raise ScanDataError(f"{where}.layers must have {constants['n_layers']} entries, got {len(raw_layers)}")
    layers = [_normalize_layer(raw_layers[i], i, where, case_constants) for i in range(len(raw_layers))]

    p_dc = float(constants["p_dc_w"])
    totals = _mapping(raw.get("totals"), f"{where}.totals")
    p_dc_stored = _finite_positive(totals.get("p_dc_w"), f"{where}.totals.p_dc_w")
    _rel_close(p_dc_stored, p_dc, f"{where}.totals.p_dc_w", ONE_D_STORED_TOL)
    r_dc_layer = float(constants["r_dc_layer_ohm"])
    _rel_close(_finite_positive(totals.get("r_dc_layer_ohm"), f"{where}.totals.r_dc_layer_ohm"), r_dc_layer, f"{where}.totals.r_dc_layer_ohm", ONE_D_STORED_TOL)
    r_dc_total = _finite_positive(totals.get("r_dc_total_series_equiv_ohm"), f"{where}.totals.r_dc_total_series_equiv_ohm")
    _rel_close(r_dc_total, len(layers) * r_dc_layer, f"{where}.totals.r_dc_total_series_equiv_ohm", ONE_D_STORED_TOL)
    p_block_total = _finite_positive(totals.get("p_total_block_loss_w"), f"{where}.totals.p_total_block_loss_w")
    p_term_total = _finite_positive(totals.get("p_total_terminal_w"), f"{where}.totals.p_total_terminal_w")
    r_ac_total = _finite_positive(totals.get("r_ac_total_series_equiv_ohm"), f"{where}.totals.r_ac_total_series_equiv_ohm")
    f_r_total = _finite_positive(totals.get("f_r_total"), f"{where}.totals.f_r_total")

    sum_block = sum(lay["p_block_loss_w"] for lay in layers)
    sum_term = sum(lay["terminal_real_power_w"] for lay in layers)
    sum_r_ac = sum(lay["r_ac_ohm"] for lay in layers)
    _rel_close(p_block_total, sum_block, f"{where}.totals.p_total_block_loss_w vs sum(layer block loss)", ONE_D_STORED_TOL)
    _rel_close(p_term_total, sum_term, f"{where}.totals.p_total_terminal_w vs sum(layer terminal power)", ONE_D_STORED_TOL)
    _rel_close(r_ac_total, sum_r_ac, f"{where}.totals.r_ac_total_series_equiv_ohm vs sum(layer r_ac)", ONE_D_STORED_TOL)
    _rel_close(f_r_total, p_block_total / p_dc_stored, f"{where}.totals.f_r_total vs P_block/P_dc", ONE_D_STORED_TOL)
    _rel_close(f_r_total, r_ac_total / r_dc_total, f"{where}.totals.f_r_total vs R_ac_total/R_dc_total", ONE_D_STORED_TOL)
    _rel_close(f_r_total, sum(lay["f_r"] for lay in layers) / len(layers), f"{where}.totals.f_r_total vs mean(layer F_R)", ONE_D_STORED_TOL)

    power_identity = abs(p_block_total - p_term_total) / max(abs(p_block_total), abs(p_term_total))
    if power_identity > POWER_LIMIT:
        raise ScanDataError(f"{where}: |P_block - P_terminal|/P = {power_identity!r} exceeds {POWER_LIMIT:g}")
    _abs_close(residuals["power_identity_total_rel"], power_identity, f"{where}.checks.power_identity_total_rel vs totals", 1e-9)

    sum_current_re, sum_current_im = _complex_pair(totals.get("sum_current_a"), f"{where}.totals.sum_current_a")
    if abs(sum_current_re) > CURRENT_LIMIT or abs(sum_current_im) > CURRENT_LIMIT:
        raise ScanDataError(f"{where}.totals.sum_current_a is not ~0: ({sum_current_re!r}, {sum_current_im!r})")
    sbc_re, sbc_im = _complex_pair(totals.get("sum_block_current_a"), f"{where}.totals.sum_block_current_a")
    if abs(sbc_re) > CURRENT_LIMIT or abs(sbc_im) > CURRENT_LIMIT:
        raise ScanDataError(f"{where}.totals.sum_block_current_a is not ~0: ({sbc_re!r}, {sbc_im!r})")
    rms_list = _float_list(totals.get("current_rms_set_a"), len(layers), f"{where}.totals.current_rms_set_a", positive=True)
    for i, val in enumerate(rms_list):
        _rel_close(val, float(constants["i_rms_a"]), f"{where}.totals.current_rms_set_a[{i}]", ONE_D_STORED_TOL)

    dowell_stored = _normalize_dowell_stored(raw.get("dowell_1d"), where, constants, f_r_total)

    return {
        "case_id": case_id,
        "topology": topology,
        "role": expected_role,
        "mesh_tag": expected_mesh_tag,
        "frequency_khz": frequency_khz,
        "frequency_hz": frequency_hz,
        "thickness_mm": thickness_mm,
        "depth_m": depth_m,
        "skin_depth_m": skin_stored,
        "delta": delta_stored,
        "mesh": {"nodes": nodes, "elements": elements, "copper_mm": copper_mm, "air_mm": air_mm},
        "checks": {"passed": True, **residuals},
        "layers": layers,
        "totals": {
            "p_dc_w": p_dc_stored,
            "p_total_block_loss_w": p_block_total,
            "p_total_terminal_w": p_term_total,
            "power_identity_rel": power_identity,
            "r_dc_layer_ohm": r_dc_layer,
            "r_dc_total_series_equiv_ohm": r_dc_total,
            "r_ac_total_series_equiv_ohm": r_ac_total,
            "f_r_total": f_r_total,
        },
        "stored_dowell": dowell_stored,
    }


def _validate_summary(scan: Mapping[str, Any], ncases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate the optional source summary block against normalized cases."""
    summary = scan.get("summary")
    if summary is None:
        return {"summary_checked": False, "summary_fine_entries_checked": 0, "summary_mesh_check_pairs_checked": 0}
    summary = _mapping(summary, "scan.summary")
    by_id = {c["case_id"]: c for c in ncases}
    if summary.get("cases_recorded") != len(ncases):
        raise ScanDataError("summary.cases_recorded disagrees with cases length")
    if summary.get("cases_solved") != len(ncases):
        raise ScanDataError("summary.cases_solved disagrees with all-solved validated cases")
    if summary.get("cases_passed_checks") != len(ncases):
        raise ScanDataError("summary.cases_passed_checks disagrees with passed checks")

    fine_entries = 0
    by_freq = _mapping(summary.get("femm_by_frequency_khz"), "scan.summary.femm_by_frequency_khz")
    for freq_key in ("100", "400"):
        freq_entry = _mapping(by_freq.get(freq_key), f"scan.summary.femm_by_frequency_khz.{freq_key}")
        for topology in ("block", "interleaved"):
            where = f"scan.summary.femm_by_frequency_khz.{freq_key}.{topology}"
            entry = _mapping(freq_entry.get(topology), where)
            case_id = entry.get("case_id")
            if case_id not in by_id:
                raise ScanDataError(f"{where}.case_id is unknown: {case_id!r}")
            case = by_id[case_id]
            if case["topology"] != topology or _num_key(case["frequency_khz"]) != freq_key or case["mesh_tag"] != "fine":
                raise ScanDataError(f"{where}.case_id does not point at the expected fine case")
            totals = case["totals"]
            _rel_close(_finite_positive(entry.get("f_r_total"), f"{where}.f_r_total"), totals["f_r_total"], f"{where}.f_r_total", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(entry.get("r_ac_total_ohm"), f"{where}.r_ac_total_ohm"), totals["r_ac_total_series_equiv_ohm"], f"{where}.r_ac_total_ohm", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(entry.get("r_dc_total_ohm"), f"{where}.r_dc_total_ohm"), totals["r_dc_total_series_equiv_ohm"], f"{where}.r_dc_total_ohm", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(entry.get("p_total_w"), f"{where}.p_total_w"), totals["p_total_block_loss_w"], f"{where}.p_total_w", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(entry.get("p_dc_w"), f"{where}.p_dc_w"), totals["p_dc_w"], f"{where}.p_dc_w", ONE_D_STORED_TOL)
            for key in ("per_layer_f_r", "per_layer_p_block_w"):
                vals = _float_list(entry.get(key), len(case["layers"]), f"{where}.{key}", positive=True)
                expected = [lay["f_r"] for lay in case["layers"]] if key == "per_layer_f_r" else [lay["p_block_loss_w"] for lay in case["layers"]]
                for i, (a, b) in enumerate(zip(vals, expected)):
                    _rel_close(a, b, f"{where}.{key}[{i}]", ONE_D_STORED_TOL)
            z_list = _nonempty_sequence(entry.get("per_layer_z_terminal_ohm"), f"{where}.per_layer_z_terminal_ohm")
            if len(z_list) != len(case["layers"]):
                raise ScanDataError(f"{where}.per_layer_z_terminal_ohm length mismatch")
            for i, (z_raw, lay) in enumerate(zip(z_list, case["layers"])):
                z_re, z_im = _complex_pair(z_raw, f"{where}.per_layer_z_terminal_ohm[{i}]")
                _rel_close(z_re, lay["z_terminal_ohm"]["re"], f"{where}.per_layer_z_terminal_ohm[{i}].re", ONE_D_STORED_TOL)
                _rel_close(z_im, lay["z_terminal_ohm"]["im"], f"{where}.per_layer_z_terminal_ohm[{i}].im", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(entry.get("dowell_f_r_total"), f"{where}.dowell_f_r_total"), case["stored_dowell"]["f_r_total"], f"{where}.dowell_f_r_total", ONE_D_STORED_TOL)
            fine_entries += 1

    mesh_pairs = 0
    mesh_check = summary.get("mesh_check")
    if isinstance(mesh_check, Mapping) and "pairs" in mesh_check:
        pairs = _nonempty_sequence(mesh_check.get("pairs"), "scan.summary.mesh_check.pairs")
        tolerance = _finite_positive(mesh_check.get("tolerance"), "scan.summary.mesh_check.tolerance")
        all_within = True
        for i, raw_pair in enumerate(pairs):
            pwhere = f"scan.summary.mesh_check.pairs[{i}]"
            pair = _mapping(raw_pair, pwhere)
            fid = pair.get("fine_case_id")
            cid = pair.get("coarse_case_id")
            if fid not in by_id or cid not in by_id:
                raise ScanDataError(f"{pwhere}: unknown fine/coarse case id")
            fine, coarse = by_id[fid], by_id[cid]
            if fine["mesh_tag"] != "fine" or coarse["mesh_tag"] != "coarse" or fine["topology"] != coarse["topology"]:
                raise ScanDataError(f"{pwhere}: fine/coarse cases do not form a topology-matched mesh pair")
            _rel_close(_finite_positive(pair.get("f_r_total_fine"), f"{pwhere}.f_r_total_fine"), fine["totals"]["f_r_total"], f"{pwhere}.f_r_total_fine", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(pair.get("f_r_total_coarse"), f"{pwhere}.f_r_total_coarse"), coarse["totals"]["f_r_total"], f"{pwhere}.f_r_total_coarse", ONE_D_STORED_TOL)
            rel_total = _rel_diff(coarse["totals"]["r_ac_total_series_equiv_ohm"], fine["totals"]["r_ac_total_series_equiv_ohm"])
            _abs_close(_finite_number(pair.get("rel_diff_r_ac_total_coarse_vs_fine"), f"{pwhere}.rel_diff_r_ac_total_coarse_vs_fine"), rel_total, f"{pwhere}.rel_diff_r_ac_total_coarse_vs_fine", 1e-9)
            per_layer = [
                _rel_diff(cl["r_ac_ohm"], fl["r_ac_ohm"]) for fl, cl in zip(fine["layers"], coarse["layers"])
            ]
            stored_layers = _float_list(pair.get("per_layer_rel_diff"), len(fine["layers"]), f"{pwhere}.per_layer_rel_diff")
            for k, (a, b) in enumerate(zip(stored_layers, per_layer)):
                _abs_close(a, b, f"{pwhere}.per_layer_rel_diff[{k}]", 1e-9)
            max_layer = max(abs(v) for v in per_layer)
            _abs_close(_finite_number(pair.get("max_abs_rel_diff_per_layer_r_ac"), f"{pwhere}.max_abs_rel_diff_per_layer_r_ac"), max_layer, f"{pwhere}.max_abs_rel_diff_per_layer_r_ac", 1e-9)
            within_stored = pair.get("within_limit")
            if not isinstance(within_stored, bool):
                raise ScanDataError(f"{pwhere}.within_limit must be a boolean")
            within_computed = abs(rel_total) <= tolerance
            if within_stored != within_computed:
                raise ScanDataError(f"{pwhere}.within_limit is inconsistent with recomputed values")
            all_within = all_within and within_computed
            mesh_pairs += 1
        all_stored = mesh_check.get("all_within_limit")
        if not isinstance(all_stored, bool):
            raise ScanDataError("scan.summary.mesh_check.all_within_limit must be a boolean")
        if all_stored != all_within:
            raise ScanDataError("scan.summary.mesh_check.all_within_limit is inconsistent with pairs")
    return {
        "summary_checked": True,
        "summary_fine_entries_checked": fine_entries,
        "summary_mesh_check_pairs_checked": mesh_pairs,
    }


def _validate_metadata_dowell_reference(constants: Mapping[str, Any], ncases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate the optional metadata.dowell_1d_reference block against cases."""
    ref_block = constants["metadata"].get("dowell_1d_reference")
    if ref_block is None:
        return {"metadata_dowell_reference_checked": False, "metadata_dowell_reference_entries_checked": 0}
    ref_block = _mapping(ref_block, "scan.metadata.dowell_1d_reference")
    by_topology_freq = {
        (c["topology"], _num_key(c["frequency_khz"])): c for c in ncases if c["mesh_tag"] == "fine"
    }
    expected_keys = {
        "block@100khz": ("block", "100"),
        "interleaved@100khz": ("interleaved", "100"),
        "block@400khz": ("block", "400"),
        "interleaved@400khz": ("interleaved", "400"),
    }
    checked = 0
    for key, (topology, freq_key) in expected_keys.items():
        where = f"metadata.dowell_1d_reference.{key}"
        entry = _mapping(ref_block.get(key), where)
        case = by_topology_freq.get((topology, freq_key))
        if case is None:
            raise ScanDataError(f"{where}: no matching fine case in cases")
        if entry.get("topology") != topology:
            raise ScanDataError(f"{where}.topology mismatch")
        _rel_close(_finite_positive(entry.get("frequency_hz"), f"{where}.frequency_hz"), case["frequency_hz"], f"{where}.frequency_hz", ONE_D_STORED_TOL)
        _rel_close(_finite_positive(entry.get("current_rms_per_layer_a"), f"{where}.current_rms_per_layer_a"), float(constants["i_rms_a"]), f"{where}.current_rms_per_layer_a", ONE_D_STORED_TOL)
        stored = case["stored_dowell"]
        _rel_close(_finite_positive(entry.get("total_p_dc_w"), f"{where}.total_p_dc_w"), stored["total_p_dc_w"], f"{where}.total_p_dc_w", ONE_D_STORED_TOL)
        _rel_close(_finite_positive(entry.get("total_p_ac_w"), f"{where}.total_p_ac_w"), stored["total_p_ac_w"], f"{where}.total_p_ac_w", ONE_D_STORED_TOL)
        _rel_close(_finite_positive(entry.get("f_r_total"), f"{where}.f_r_total"), stored["f_r_total"], f"{where}.f_r_total", ONE_D_STORED_TOL)
        _rel_close(_finite_positive(entry.get("r_ac_total_series_equiv_ohm"), f"{where}.r_ac_total_series_equiv_ohm"), stored["r_ac_total_series_equiv_ohm"], f"{where}.r_ac_total_series_equiv_ohm", ONE_D_STORED_TOL)
        raw_layers = _nonempty_sequence(entry.get("layers"), f"{where}.layers")
        if len(raw_layers) != len(case["layers"]):
            raise ScanDataError(f"{where}.layers length mismatch")
        signature = constants["sign_patterns"][topology]
        rho = float(constants["rho_ohm_m"])
        w_t = float(constants["width_m"]) * float(constants["thickness_m"])
        depth = float(constants["depth_m"])
        for i, raw_layer in enumerate(raw_layers):
            lwhere = f"{where}.layers[{i}]"
            lay = _mapping(raw_layer, lwhere)
            if lay.get("layer_id") != f"L{i + 1}":
                raise ScanDataError(f"{lwhere}.layer_id must be L{i + 1}")
            expected_i_rms = signature[i] * float(constants["i_rms_a"])
            _rel_close(_finite_number(lay.get("i_rms_a"), f"{lwhere}.i_rms_a"), expected_i_rms, f"{lwhere}.i_rms_a", ONE_D_STORED_TOL)
            expected_p_dc_per_m = float(constants["i_rms_a"]) ** 2 * rho / w_t
            _rel_close(_finite_positive(lay.get("p_dc_w_per_m"), f"{lwhere}.p_dc_w_per_m"), expected_p_dc_per_m, f"{lwhere}.p_dc_w_per_m", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(lay.get("p_ac_w_per_m"), f"{lwhere}.p_ac_w_per_m"), stored["per_layer_p_ac_w"][i] / depth, f"{lwhere}.p_ac_w_per_m", ONE_D_STORED_TOL)
            _rel_close(_finite_positive(lay.get("f_r"), f"{lwhere}.f_r"), stored["per_layer_f_r"][i], f"{lwhere}.f_r", ONE_D_STORED_TOL)
        checked += 1
    return {"metadata_dowell_reference_checked": True, "metadata_dowell_reference_entries_checked": checked}


def normalize_scan(scan: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate the source scan and return ``(constants, normalized_cases)``."""
    constants = _extract_constants(scan)
    raw_cases = _nonempty_sequence(scan.get("cases"), "scan.cases")
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_cases):
        case = _normalize_case(raw, index, constants)
        if case["case_id"] in seen:
            raise ScanDataError(f"duplicate case_id: {case['case_id']}")
        seen.add(case["case_id"])
        cases.append(case)
    if seen != set(EXPECTED_CASES):
        missing = sorted(set(EXPECTED_CASES) - seen)
        extra = sorted(seen - set(EXPECTED_CASES))
        raise ScanDataError(f"case set mismatch: missing={missing}, extra={extra}")
    if len(cases) != len(EXPECTED_CASES):
        raise ScanDataError(f"expected {len(EXPECTED_CASES)} cases, got {len(cases)}")
    # Fine mesh must be strictly finer than coarse at 100 kHz for both topologies.
    by_key = {(c["topology"], c["frequency_khz"], c["mesh_tag"]): c for c in cases}
    for topology in ("block", "interleaved"):
        fine = by_key[(topology, 100.0, "fine")]
        coarse = by_key[(topology, 100.0, "coarse")]
        if not (coarse["mesh"]["nodes"] < fine["mesh"]["nodes"] and coarse["mesh"]["elements"] < fine["mesh"]["elements"]):
            raise ScanDataError(f"{topology}: coarse mesh must have fewer nodes/elements than fine mesh at 100 kHz")
    constants["summary_validation"] = _validate_summary(scan, cases)
    constants["metadata_reference_validation"] = _validate_metadata_dowell_reference(constants, cases)
    return constants, cases


# ---------------------------------------------------------------------------
# Per-case comparison and consistency bookkeeping
# ---------------------------------------------------------------------------


def compare_case(ncase: Mapping[str, Any], constants: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, float]]:
    """Independently recompute Dowell 1-D and compare against one normalized FEMM case."""
    t = float(constants["thickness_m"])
    w = float(constants["width_m"])
    f = float(ncase["frequency_hz"])
    rho = float(constants["rho_ohm_m"])
    mu_r = float(constants["mu_r"])
    n = int(constants["n_layers"])
    depth = float(constants["depth_m"])
    p_dc = float(constants["p_dc_w"])

    skin = float(skin_depth(f, rho, mu_r))
    delta = float(penetration_ratio(t, f, rho, mu_r))
    dowell = dowell_layer_reference(constants, str(ncase["topology"]), f)
    stored_dowell = ncase["stored_dowell"]

    # FEMM values recomputed strictly from per-layer block Joule loss (not terminal power).
    femm_layers = ncase["layers"]
    p_block_total = sum(lay["p_block_loss_w"] for lay in femm_layers)
    p_term_total = sum(lay["terminal_real_power_w"] for lay in femm_layers)
    f_r_total = p_block_total / p_dc
    femm_per_layer = []
    for lay in femm_layers:
        share = lay["p_block_loss_w"] / p_block_total
        femm_per_layer.append(
            {
                "layer_id": lay["layer_id"],
                "p_dc_w": 0.5 * lay["current_set_peak_a"] ** 2 * lay["r_dc_layer_ohm"],
                "p_block_loss_w": lay["p_block_loss_w"],
                "p_terminal_real_w": lay["terminal_real_power_w"],
                "terminal_over_block_loss": lay["terminal_real_power_w"] / lay["p_block_loss_w"],
                "r_ac_ohm": lay["r_ac_ohm"],
                "f_r": lay["f_r"],
                "loss_share": share,
            }
        )

    femm = {
        "p_ac_total_block_loss_w": p_block_total,
        "p_ac_total_terminal_w": p_term_total,
        "terminal_vs_block_rel_diff": _rel_diff(p_term_total, p_block_total),
        "r_ac_total_series_equiv_ohm": sum(lay["r_ac_ohm"] for lay in femm_layers),
        "f_r_total": f_r_total,
        "per_layer": femm_per_layer,
    }
    dowell_pd = {
        "method": dowell["method"],
        "equivalent_classical_m_layers": dowell["equivalent_classical_m_layers"],
        "f_r_classical_closed_form": dowell["f_r_classical_closed_form"],
        "classical_rel_diff": dowell["classical_rel_diff"],
        "total_p_dc_w": dowell["total_p_dc_w"],
        "total_p_ac_w": dowell["total_p_ac_w"],
        "r_ac_total_series_equiv_ohm": dowell["r_ac_total_series_equiv_ohm"],
        "f_r_total": dowell["f_r_total"],
        "per_layer": dowell["per_layer"],
    }

    # Total and per-layer deviations.
    total_signed = _rel_diff(f_r_total, dowell["f_r_total"])
    signed_layers = [
        _rel_diff(femm_per_layer[i]["f_r"], dowell["per_layer"][i]["f_r"]) for i in range(n)
    ]
    abs_layers = [abs(v) for v in signed_layers]
    max_idx = 0
    for i in range(1, n):
        if abs_layers[i] > abs_layers[max_idx]:
            max_idx = i

    def _mean(values: Sequence[float]) -> float:
        return float(statistics.fmean(values))

    femm_outer = [femm_per_layer[0]["f_r"], femm_per_layer[-1]["f_r"]]
    femm_inner = [femm_per_layer[i]["f_r"] for i in range(1, n - 1)]
    dow_outer = [dowell["per_layer"][0]["f_r"], dowell["per_layer"][-1]["f_r"]]
    dow_inner = [dowell["per_layer"][i]["f_r"] for i in range(1, n - 1)]
    outer_ids = [femm_per_layer[0]["layer_id"], femm_per_layer[-1]["layer_id"]]
    inner_ids = [femm_per_layer[i]["layer_id"] for i in range(1, n - 1)]

    comparison = {
        "total_signed_rel_err": total_signed,
        "total_abs_rel_err": abs(total_signed),
        "dowell_over_femm_f_r_ratio": dowell["f_r_total"] / f_r_total,
        "p_ac_total_dowell_over_femm": dowell["total_p_ac_w"] / p_block_total,
        "per_layer_signed_rel_err": signed_layers,
        "per_layer_abs_rel_err": abs_layers,
        "mean_signed_per_layer_rel_err": _mean(signed_layers),
        "mean_abs_per_layer_rel_err": _mean(abs_layers),
        "max_abs_per_layer_rel_err": abs_layers[max_idx],
        "max_abs_per_layer_id": femm_per_layer[max_idx]["layer_id"],
        "mean_signed_outer_layers_rel_err": _mean([signed_layers[0], signed_layers[-1]]),
        "mean_signed_inner_layers_rel_err": _mean(signed_layers[1:-1]),
        "max_abs_loss_share_diff": max(
            abs(femm_per_layer[i]["loss_share"] - dowell["per_layer"][i]["loss_share"]) for i in range(n)
        ),
        "inner_outer": {
            "outer_layer_ids": outer_ids,
            "inner_layer_ids": inner_ids,
            "femm_outer_mean_f_r": _mean(femm_outer),
            "femm_inner_mean_f_r": _mean(femm_inner),
            "femm_inner_over_outer": _mean(femm_inner) / _mean(femm_outer),
            "dowell_outer_mean_f_r": _mean(dow_outer),
            "dowell_inner_mean_f_r": _mean(dow_inner),
            "dowell_inner_over_outer": _mean(dow_inner) / _mean(dow_outer),
        },
    }

    record: dict[str, Any] = {
        "case_id": ncase["case_id"],
        "topology": ncase["topology"],
        "role": ncase["role"],
        "mesh_tag": ncase["mesh_tag"],
        "frequency_khz": ncase["frequency_khz"],
        "frequency_hz": f,
        "thickness_mm": ncase["thickness_mm"],
        "width_mm": constants["width_mm"],
        "layer_gap_mm": constants["layer_gap_mm"],
        "depth_m": depth,
        "n_layers": n,
        "mesh": dict(ncase["mesh"]),
        "skin_depth_m": skin,
        "penetration_ratio_delta": delta,
        "r_dc_layer_ohm": constants["r_dc_layer_ohm"],
        "p_dc_w": p_dc,
        "femm": femm,
        "dowell": dowell_pd,
        "comparison": comparison,
    }

    p_per_layer_f_r = [
        abs(_rel_diff(dowell["per_layer"][i]["f_r"], stored_dowell["per_layer_f_r"][i])) for i in range(n)
    ]
    p_per_layer_ac = [
        abs(_rel_diff(dowell["per_layer"][i]["p_ac_w"], stored_dowell["per_layer_p_ac_w"][i])) for i in range(n)
    ]
    h_diff = max(
        max(abs(dowell["per_layer"][i]["h_bottom_a_per_m"] - stored_dowell["per_layer_h_bottom_a_per_m"][i]) for i in range(n)),
        max(abs(dowell["per_layer"][i]["h_top_a_per_m"] - stored_dowell["per_layer_h_top_a_per_m"][i]) for i in range(n)),
    )
    consistency: dict[str, float] = {
        "stored_skin_depth_rel": abs(_rel_diff(skin, ncase["skin_depth_m"])),
        "stored_delta_rel": abs(_rel_diff(delta, ncase["delta"])),
        "stored_dowell_f_r_total_rel": abs(_rel_diff(dowell["f_r_total"], stored_dowell["f_r_total"])),
        "stored_dowell_total_p_ac_rel": abs(_rel_diff(dowell["total_p_ac_w"], stored_dowell["total_p_ac_w"])),
        "stored_dowell_total_p_dc_rel": abs(_rel_diff(dowell["total_p_dc_w"], stored_dowell["total_p_dc_w"])),
        "stored_dowell_r_ac_total_rel": abs(_rel_diff(dowell["r_ac_total_series_equiv_ohm"], stored_dowell["r_ac_total_series_equiv_ohm"])),
        "stored_dowell_per_layer_f_r_rel_max": max(p_per_layer_f_r),
        "stored_dowell_per_layer_p_ac_rel_max": max(p_per_layer_ac),
        "stored_dowell_h_abs_max": h_diff,
    }
    return record, consistency


# ---------------------------------------------------------------------------
# Aggregation and trends
# ---------------------------------------------------------------------------


def _signed_stats(items: Sequence[tuple[str, float]]) -> dict[str, Any]:
    pairs = [(str(ref), float(val)) for ref, val in items]
    if not pairs:
        raise ValueError("items must be non-empty")
    n = len(pairs)
    signed = [v for _, v in pairs]
    abs_vals = [abs(v) for v in signed]

    def _pick(values: Sequence[float], *, pick_max: bool) -> tuple[float, str]:
        best = 0
        for i in range(1, len(values)):
            if (values[i] > values[best]) if pick_max else (values[i] < values[best]):
                best = i
        return float(values[best]), pairs[best][0]

    max_abs, max_abs_ref = _pick(abs_vals, pick_max=True)
    min_signed, min_signed_ref = _pick(signed, pick_max=False)
    max_signed, max_signed_ref = _pick(signed, pick_max=True)
    return {
        "n": n,
        "mean_signed_rel_err": float(statistics.fmean(signed)),
        "mean_abs_rel_err": float(statistics.fmean(abs_vals)),
        "median_abs_rel_err": float(statistics.median(abs_vals)),
        "max_abs_rel_err": max_abs,
        "max_abs_ref": max_abs_ref,
        "min_signed_rel_err": min_signed,
        "min_signed_ref": min_signed_ref,
        "max_signed_rel_err": max_signed,
        "max_signed_ref": max_signed_ref,
        "negative_count": sum(1 for v in signed if v < 0.0),
        "positive_count": sum(1 for v in signed if v > 0.0),
        "zero_count": sum(1 for v in signed if v == 0.0),
    }


def _case_error_items(records: Sequence[Mapping[str, Any]]) -> list[tuple[str, float]]:
    return [(str(r["case_id"]), float(r["comparison"]["total_signed_rel_err"])) for r in records]


def _layer_entries(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for r in records:
        femm_layers = r["femm"]["per_layer"]
        dow_layers = r["dowell"]["per_layer"]
        for i, (fl, dl) in enumerate(zip(femm_layers, dow_layers)):
            entries.append(
                {
                    "ref": f"{r['case_id']}:{fl['layer_id']}",
                    "case_id": r["case_id"],
                    "layer_id": fl["layer_id"],
                    "layer_index": i + 1,
                    "topology": r["topology"],
                    "mesh_tag": r["mesh_tag"],
                    "frequency_khz": r["frequency_khz"],
                    "signed": float(r["comparison"]["per_layer_signed_rel_err"][i]),
                    "abs": float(r["comparison"]["per_layer_abs_rel_err"][i]),
                    "femm_f_r": fl["f_r"],
                    "dowell_f_r": dl["f_r"],
                    "femm_loss_share": fl["loss_share"],
                    "dowell_loss_share": dl["loss_share"],
                }
            )
    return entries


def _range_with_ref(items: Sequence[tuple[str, float]]) -> dict[str, Any]:
    pairs = [(str(ref), float(val)) for ref, val in items]
    lo = min(pairs, key=lambda p: p[1])
    hi = max(pairs, key=lambda p: p[1])
    return {"min": lo[1], "min_ref": lo[0], "max": hi[1], "max_ref": hi[0]}


def _range_only(values: Sequence[float]) -> dict[str, float]:
    return {"min": float(min(values)), "max": float(max(values))}


def _layer_group_summary(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "n_layers": len(entries),
        "vs_dowell": _signed_stats([(str(e["ref"]), float(e["signed"])) for e in entries]),
        "femm_f_r_range": _range_only([float(e["femm_f_r"]) for e in entries]),
        "dowell_f_r_range": _range_only([float(e["dowell_f_r"]) for e in entries]),
        "mean_femm_loss_share": float(statistics.fmean([float(e["femm_loss_share"]) for e in entries])),
        "mean_dowell_loss_share": float(statistics.fmean([float(e["dowell_loss_share"]) for e in entries])),
        "mean_abs_loss_share_diff": float(
            statistics.fmean([abs(float(e["femm_loss_share"]) - float(e["dowell_loss_share"])) for e in entries])
        ),
    }


def _group_summary(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    entries = _layer_entries(records)
    case_ids = [str(r["case_id"]) for r in records]
    total_stats = _signed_stats(_case_error_items(records))
    layer_stats = _signed_stats([(str(e["ref"]), float(e["signed"])) for e in entries])
    return {
        "n_cases": len(records),
        "n_layers": len(entries),
        "femm_f_r_total_range": _range_with_ref([(str(r["case_id"]), r["femm"]["f_r_total"]) for r in records]),
        "dowell_f_r_total_range": _range_with_ref([(str(r["case_id"]), r["dowell"]["f_r_total"]) for r in records]),
        "p_ac_total_femm_range_w": _range_only([r["femm"]["p_ac_total_block_loss_w"] for r in records]),
        "p_ac_total_dowell_range_w": _range_only([r["dowell"]["total_p_ac_w"] for r in records]),
        "total_vs_dowell": total_stats,
        "per_layer_vs_dowell": layer_stats,
        "femm_below_dowell_total_count": total_stats["negative_count"],
        "femm_above_dowell_total_count": total_stats["positive_count"],
        "max_abs_loss_share_diff": max(
            abs(float(e["femm_loss_share"]) - float(e["dowell_loss_share"])) for e in entries
        ),
        "max_abs_terminal_vs_block_total_rel_diff": max(
            abs(float(r["femm"]["terminal_vs_block_rel_diff"])) for r in records
        ),
        "case_ids": case_ids,
    }


def _by_key(records: Sequence[Mapping[str, Any]], key_fn: Any) -> dict[Any, list[Mapping[str, Any]]]:
    groups: dict[Any, list[Mapping[str, Any]]] = {}
    for r in records:
        groups.setdefault(key_fn(r), []).append(r)
    return groups


def _ordering_entry(
    block: Mapping[str, Any], inter: Mapping[str, Any], frequency_khz: float, mesh_tag: str
) -> dict[str, Any]:
    fb, fi = block["femm"]["f_r_total"], inter["femm"]["f_r_total"]
    db, di = block["dowell"]["f_r_total"], inter["dowell"]["f_r_total"]
    f_ratio, d_ratio = fi / fb, di / db
    f_red, d_red = (1.0 - f_ratio) * 100.0, (1.0 - d_ratio) * 100.0
    both_lower = fi < fb and di < db
    return {
        "frequency_khz": frequency_khz,
        "mesh_tag": mesh_tag,
        "femm_block_case_id": block["case_id"],
        "femm_interleaved_case_id": inter["case_id"],
        "femm_block_f_r": fb,
        "femm_interleaved_f_r": fi,
        "femm_interleaved_over_block_ratio": f_ratio,
        "femm_interleaved_reduction_pct": f_red,
        "dowell_block_f_r": db,
        "dowell_interleaved_f_r": di,
        "dowell_interleaved_over_block_ratio": d_ratio,
        "dowell_interleaved_reduction_pct": d_red,
        "ratio_femm_minus_dowell": f_ratio - d_ratio,
        "reduction_pct_femm_minus_dowell": f_red - d_red,
        "both_models_interleaved_lower": both_lower,
        "agrees": both_lower,
    }


def _mesh_noise_entry(fine: Mapping[str, Any], coarse: Mapping[str, Any]) -> dict[str, Any]:
    f_fine, f_coarse = fine["femm"]["f_r_total"], coarse["femm"]["f_r_total"]
    rel_change = _rel_diff(f_coarse, f_fine)
    layer_rel = [
        _rel_diff(cl["f_r"], fl["f_r"])
        for fl, cl in zip(fine["femm"]["per_layer"], coarse["femm"]["per_layer"])
    ]
    layer_abs = [abs(v) for v in layer_rel]
    max_idx = max(range(len(layer_abs)), key=lambda i: (layer_abs[i], -i))
    err_fine = fine["comparison"]["total_signed_rel_err"]
    err_coarse = coarse["comparison"]["total_signed_rel_err"]
    return {
        "topology": fine["topology"],
        "frequency_khz": fine["frequency_khz"],
        "fine_case_id": fine["case_id"],
        "coarse_case_id": coarse["case_id"],
        "fine_nodes": fine["mesh"]["nodes"],
        "coarse_nodes": coarse["mesh"]["nodes"],
        "fine_elements": fine["mesh"]["elements"],
        "coarse_elements": coarse["mesh"]["elements"],
        "f_r_total_fine": f_fine,
        "f_r_total_coarse": f_coarse,
        "f_r_total_rel_change_coarse_vs_fine": rel_change,
        "per_layer_f_r_rel_change_coarse_vs_fine": layer_rel,
        "max_abs_per_layer_f_r_rel_change": layer_abs[max_idx],
        "max_abs_per_layer_id": fine["femm"]["per_layer"][max_idx]["layer_id"],
        "signed_err_fine": err_fine,
        "signed_err_coarse": err_coarse,
        "signed_err_shift_coarse_minus_fine": err_coarse - err_fine,
        "abs_signed_err_shift": abs(err_coarse - err_fine),
        "mesh_noise_over_femm_dowell_gap": abs(rel_change) / abs(err_fine),
        "within_3pct_two_mesh_noise_tolerance": abs(rel_change) <= 0.03,
    }


def build_aggregates(
    cases: Sequence[Mapping[str, Any]], constants: Mapping[str, Any]
) -> dict[str, Any]:
    entries = _layer_entries(cases)
    overall = _group_summary(cases)
    overall["p_dc_w"] = constants["p_dc_w"]
    overall["i_rms_per_layer_a"] = constants["i_rms_a"]
    overall["r_dc_layer_ohm"] = constants["r_dc_layer_ohm"]

    by_freq = {_num_key(f): _group_summary(g) for f, g in sorted(_by_key(cases, lambda r: r["frequency_khz"]).items())}
    fine_cases = [r for r in cases if r["mesh_tag"] == "fine"]
    by_freq_fine = {_num_key(f): _group_summary(g) for f, g in sorted(_by_key(fine_cases, lambda r: r["frequency_khz"]).items())}
    by_topo = {str(k): _group_summary(g) for k, g in sorted(_by_key(cases, lambda r: r["topology"]).items())}
    by_mesh = {str(k): _group_summary(g) for k, g in sorted(_by_key(cases, lambda r: r["mesh_tag"]).items())}

    outer = [e for e in entries if e["layer_index"] in (1, constants["n_layers"])]
    inner = [e for e in entries if 1 < e["layer_index"] < constants["n_layers"]]
    by_pos = {"outer_L1_L4": _layer_group_summary(outer), "inner_L2_L3": _layer_group_summary(inner)}
    by_layer_index = {
        f"L{k}": _layer_group_summary([e for e in entries if e["layer_index"] == k])
        for k in range(1, int(constants["n_layers"]) + 1)
    }

    fine_groups: dict[str, Any] = {}
    for r in fine_cases:
        fkey = _num_key(r["frequency_khz"])
        key = f"{fkey}_{r['topology']}"
        fine_groups[key] = {
            "case_id": r["case_id"],
            "frequency_khz": r["frequency_khz"],
            "topology": r["topology"],
            "femm_f_r_total": r["femm"]["f_r_total"],
            "dowell_f_r_total": r["dowell"]["f_r_total"],
            "signed_rel_err": r["comparison"]["total_signed_rel_err"],
            "abs_rel_err": r["comparison"]["total_abs_rel_err"],
            "femm_p_ac_w": r["femm"]["p_ac_total_block_loss_w"],
            "dowell_p_ac_w": r["dowell"]["total_p_ac_w"],
            "p_dc_w": r["p_dc_w"],
            "per_layer_f_r_femm": [lay["f_r"] for lay in r["femm"]["per_layer"]],
            "per_layer_f_r_dowell": [lay["f_r"] for lay in r["dowell"]["per_layer"]],
            "per_layer_signed_rel_err": list(r["comparison"]["per_layer_signed_rel_err"]),
            "per_layer_abs_rel_err": list(r["comparison"]["per_layer_abs_rel_err"]),
            "loss_share_femm": [lay["loss_share"] for lay in r["femm"]["per_layer"]],
            "loss_share_dowell": [lay["loss_share"] for lay in r["dowell"]["per_layer"]],
        }

    lookup = {(r["topology"], r["frequency_khz"], r["mesh_tag"]): r for r in cases}
    ordering = {
        "100_fine": _ordering_entry(lookup[("block", 100.0, "fine")], lookup[("interleaved", 100.0, "fine")], 100.0, "fine"),
        "400_fine": _ordering_entry(lookup[("block", 400.0, "fine")], lookup[("interleaved", 400.0, "fine")], 400.0, "fine"),
        "100_coarse": _ordering_entry(lookup[("block", 100.0, "coarse")], lookup[("interleaved", 100.0, "coarse")], 100.0, "coarse"),
    }
    mesh_noise = {
        "block_100khz": _mesh_noise_entry(lookup[("block", 100.0, "fine")], lookup[("block", 100.0, "coarse")]),
        "interleaved_100khz": _mesh_noise_entry(
            lookup[("interleaved", 100.0, "fine")], lookup[("interleaved", 100.0, "coarse")]
        ),
    }

    aggregates = {
        "overall": overall,
        "by_frequency_khz": by_freq,
        "by_frequency_khz_fine": by_freq_fine,
        "by_topology": by_topo,
        "by_mesh_tag": by_mesh,
        "by_layer_position": by_pos,
        "by_layer_index": by_layer_index,
        "by_frequency_topology_fine": fine_groups,
        "topology_ordering": ordering,
        "mesh_noise": mesh_noise,
    }
    return aggregates


def _pct_change(new: float, old: float) -> float:
    return (new - old) / old * 100.0


def build_trends(
    cases: Sequence[Mapping[str, Any]], aggregates: Mapping[str, Any], ordering: Mapping[str, Any]
) -> dict[str, Any]:
    lookup = {(r["topology"], r["frequency_khz"], r["mesh_tag"]): r for r in cases}
    freq_mono: dict[str, Any] = {}
    pairs_ok = 0
    for topology in ("block", "interleaved"):
        r100 = lookup[(topology, 100.0, "fine")]
        r400 = lookup[(topology, 400.0, "fine")]
        f100, f400 = r100["femm"]["f_r_total"], r400["femm"]["f_r_total"]
        d100, d400 = r100["dowell"]["f_r_total"], r400["dowell"]["f_r_total"]
        both_up = f400 > f100 + TREND_EPS and d400 > d100 + TREND_EPS
        pairs_ok += int(both_up)
        freq_mono[topology] = {
            "femm_f_r_100khz": f100,
            "femm_f_r_400khz": f400,
            "femm_change_pct_100_to_400": _pct_change(f400, f100),
            "dowell_f_r_100khz": d100,
            "dowell_f_r_400khz": d400,
            "dowell_change_pct_100_to_400": _pct_change(d400, d100),
            "both_increase": both_up,
        }
    freq_mono["pairs_checked"] = 2
    freq_mono["pairs_consistent_up"] = pairs_ok

    err_freq: dict[str, Any] = {}
    shrink_count = 0
    for topology in ("block", "interleaved"):
        r100 = lookup[(topology, 100.0, "fine")]
        r400 = lookup[(topology, 400.0, "fine")]
        e100 = r100["comparison"]["total_signed_rel_err"]
        e400 = r400["comparison"]["total_signed_rel_err"]
        shrinks = abs(e400) < abs(e100) - TREND_EPS
        shrink_count += int(shrinks)
        err_freq[topology] = {
            "signed_err_100khz": e100,
            "signed_err_400khz": e400,
            "abs_err_100khz": abs(e100),
            "abs_err_400khz": abs(e400),
            "signed_err_change_pp_100_to_400": (e400 - e100) * 100.0,
            "abs_err_decreases_at_400khz": shrinks,
            "femm_below_dowell_both": e100 < 0.0 and e400 < 0.0,
        }
    err_freq["pairs_checked"] = 2
    err_freq["abs_err_decreases_pairs"] = shrink_count

    layer_profiles: list[dict[str, Any]] = []
    block_inner_gt_outer = {"femm": 0, "dowell": 0, "n": 0}
    interleaved_flags = {"dowell_uniform": 0, "femm_outer_gt_inner": 0, "n": 0}
    symmetry: list[dict[str, Any]] = []
    for r in cases:
        io = r["comparison"]["inner_outer"]
        rec = {
            "case_id": r["case_id"],
            "topology": r["topology"],
            "mesh_tag": r["mesh_tag"],
            "frequency_khz": r["frequency_khz"],
            "femm_inner_over_outer": io["femm_inner_over_outer"],
            "dowell_inner_over_outer": io["dowell_inner_over_outer"],
            "femm_inner_gt_outer": io["femm_inner_mean_f_r"] > io["femm_outer_mean_f_r"],
            "dowell_inner_gt_outer": io["dowell_inner_mean_f_r"] > io["dowell_outer_mean_f_r"],
        }
        layer_profiles.append(rec)
        if r["topology"] == "block":
            block_inner_gt_outer["n"] += 1
            block_inner_gt_outer["femm"] += int(rec["femm_inner_gt_outer"])
            block_inner_gt_outer["dowell"] += int(rec["dowell_inner_gt_outer"])
        elif r["topology"] == "interleaved":
            interleaved_flags["n"] += 1
            dow_f = [lay["f_r"] for lay in r["dowell"]["per_layer"]]
            uniform = (max(dow_f) - min(dow_f)) <= 1e-9 * max(abs(v) for v in dow_f)
            interleaved_flags["dowell_uniform"] += int(uniform)
            interleaved_flags["femm_outer_gt_inner"] += int(io["femm_outer_mean_f_r"] > io["femm_inner_mean_f_r"])
        femm_l = [lay["f_r"] for lay in r["femm"]["per_layer"]]
        dow_l = [lay["f_r"] for lay in r["dowell"]["per_layer"]]
        symmetry.append(
            {
                "case_id": r["case_id"],
                "femm_L1_vs_L4_rel_diff": _rel_diff(femm_l[-1], femm_l[0]),
                "femm_L2_vs_L3_rel_diff": _rel_diff(femm_l[-2], femm_l[1]),
                "dowell_L1_vs_L4_rel_diff": _rel_diff(dow_l[-1], dow_l[0]),
                "dowell_L2_vs_L3_rel_diff": _rel_diff(dow_l[-2], dow_l[1]),
            }
        )
    max_femm_mirror = max(
        max(abs(s["femm_L1_vs_L4_rel_diff"]), abs(s["femm_L2_vs_L3_rel_diff"])) for s in symmetry
    )

    trends = {
        "frequency_monotonic": freq_mono,
        "error_vs_frequency": err_freq,
        "layer_profile": {
            "by_case": layer_profiles,
            "block_inner_gt_outer_counts": block_inner_gt_outer,
            "interleaved_counts": interleaved_flags,
        },
        "layer_order_symmetry": {
            "by_case": symmetry,
            "max_abs_femm_mirror_rel_diff": max_femm_mirror,
            "dowell_mirror_rel_diff_all_zero": all(
                abs(s["dowell_L1_vs_L4_rel_diff"]) == 0.0 and abs(s["dowell_L2_vs_L3_rel_diff"]) == 0.0
                for s in symmetry
            ),
        },
        "consistency_summary": {
            "topology_ordering_fine_frequencies_checked": 2,
            "topology_ordering_fine_frequencies_agrees": int(ordering["100_fine"]["agrees"]) + int(ordering["400_fine"]["agrees"]),
            "topology_ordering_coarse_100khz_agrees": bool(ordering["100_coarse"]["agrees"]),
            "frequency_monotonic_pairs_checked": freq_mono["pairs_checked"],
            "frequency_monotonic_pairs_agrees": freq_mono["pairs_consistent_up"],
            "block_inner_gt_outer_cases_checked": block_inner_gt_outer["n"],
            "block_inner_gt_outer_femm_agrees": block_inner_gt_outer["femm"],
            "block_inner_gt_outer_dowell_agrees": block_inner_gt_outer["dowell"],
            "femm_below_dowell_total_cases": aggregates["overall"]["femm_below_dowell_total_count"],
            "total_cases": len(cases),
            "error_abs_decreases_at_400khz_pairs": err_freq["abs_err_decreases_pairs"],
            "error_abs_decreases_at_400khz_pairs_checked": err_freq["pairs_checked"],
            "descriptive_only": (
                "error magnitude shrinking at 400 kHz and the slight FEMM outer-layer excess in the interleaved "
                "stack are empirical descriptions of these 6 cases, not required trend checks or design rules"
            ),
        },
    }
    return trends


# ---------------------------------------------------------------------------
# Result assembly
# ---------------------------------------------------------------------------


def _method_notes(constants: Mapping[str, Any]) -> list[dict[str, Any]]:
    t = float(constants["thickness_m"])
    rho = float(constants["rho_ohm_m"])
    mu_r = float(constants["mu_r"])
    m4_100 = float(dowell_foil_factor(t, 100e3, 4, rho, mu_r))
    m4_400 = float(dowell_foil_factor(t, 400e3, 4, rho, mu_r))
    m2_100 = float(dowell_foil_factor(t, 100e3, 2, rho, mu_r))
    return [
        {
            "model": "Oblique-incidence / normal-field 1-D extension",
            "applied": False,
            "reason": (
                "No reliable closed-form 1-D slab formula covers the mixed tangential + normal/edge field of the "
                "open 2-D stack, and the 1-D Dowell reference assumes a purely tangential field. The 2-D FEMM "
                "solution contains open-window return flux around the foil edges; no fitted oblique formula is "
                "used to paper over that model-form difference."
            ),
        },
        {
            "model": "Classical Dowell m = 4 unidirectional block factor on the [+, +, -, -] or interleaved order",
            "applied": False,
            "reason": (
                "The closed-form m-layer Dowell factor assumes m same-sign layers (MMF 0 -> mK across the block) "
                "closed by an external return sheet. The scanned block [+, +, -, -] has MMF 0 -> K -> 2K -> K -> 0 "
                "(two mirrored 2-layer halves), so its layer-resolved F_R equals the classical m = 2 factor; the "
                "interleaved [+, -, +, -] stack has MMF 0 -> K -> 0 -> K -> 0 -> 0 and equals four one-sided m = 1 "
                "foils. The naive m = 4 value would be "
                f"{m4_100:.4f} at 100 kHz and {m4_400:.4f} at 400 kHz ({m4_100 / m2_100:.2f}x the block m=2 "
                "reference at 100 kHz), so it is NOT applied to this winding; the layer-resolved "
                "FoilLayer/foil_layer_sequence_loss solver is "
                "used and cross-checked against the equivalent classical closed form (m = 2 / m = 1)."
            ),
            "classical_m4_unidirectional_f_r_100khz": m4_100,
            "classical_m4_unidirectional_f_r_400khz": m4_400,
        },
        {
            "model": "Fitted open-window / fringing correction factor to FEMM",
            "applied": False,
            "reason": (
                "Only 6 FEMM cases exist (one width/thickness/gap, two frequencies, one coarse/fine mesh pair at "
                "100 kHz). No correction factor is fitted or claimed; deviations are reported as model-form "
                "differences between 1-D closed-window and 2-D open-window physics."
            ),
        },
        {
            "model": "Per-layer terminal real power 0.5*Re(V_k*conj(I_k)) as layer-k Joule loss",
            "applied": False,
            "reason": (
                "With several current-driven conductors, terminal real power of one layer includes mutual-field "
                "real-power transfer between layers and need not equal that layer's own Joule loss; only the sum "
                "over all layers equals total loss. Per-layer FEMM Joule loss is taken from the block integral "
                "block_resistive_loss_w (type 4, time-average); terminal power is recorded as a diagnostic only."
            ),
        },
    ]


def _stored_consistency_summary(ncases: Sequence[Mapping[str, Any]], consistencies: Sequence[Mapping[str, float]]) -> dict[str, Any]:
    def _max(key: str) -> float:
        return float(max(c[key] for c in consistencies))

    rel_keys = (
        "stored_skin_depth_rel",
        "stored_delta_rel",
        "stored_dowell_f_r_total_rel",
        "stored_dowell_total_p_ac_rel",
        "stored_dowell_total_p_dc_rel",
        "stored_dowell_r_ac_total_rel",
        "stored_dowell_per_layer_f_r_rel_max",
        "stored_dowell_per_layer_p_ac_rel_max",
    )
    for key in rel_keys:
        for c in consistencies:
            if c[key] > ONE_D_STORED_TOL:
                raise ScanDataError(f"recomputed Dowell value disagrees with stored source field ({key}={c[key]:.3e})")
    for c in consistencies:
        if c["stored_dowell_h_abs_max"] > 1e-6:
            raise ScanDataError(
                f"recomputed boundary H magnitude disagrees with stored source field "
                f"(stored_dowell_h_abs_max={c['stored_dowell_h_abs_max']:.3e})"
            )
    return {
        "max_rel_diff_stored_skin_depth_m": _max("stored_skin_depth_rel"),
        "max_rel_diff_stored_penetration_ratio_delta": _max("stored_delta_rel"),
        "max_rel_diff_stored_dowell_f_r_total": _max("stored_dowell_f_r_total_rel"),
        "max_rel_diff_stored_dowell_total_p_ac_w": _max("stored_dowell_total_p_ac_rel"),
        "max_rel_diff_stored_dowell_total_p_dc_w": _max("stored_dowell_total_p_dc_rel"),
        "max_rel_diff_stored_dowell_r_ac_total": _max("stored_dowell_r_ac_total_rel"),
        "max_rel_diff_stored_dowell_per_layer_f_r": _max("stored_dowell_per_layer_f_r_rel_max"),
        "max_rel_diff_stored_dowell_per_layer_p_ac_w": _max("stored_dowell_per_layer_p_ac_rel_max"),
        "max_abs_diff_stored_dowell_boundary_h_a_per_m": _max("stored_dowell_h_abs_max"),
    }


def _fmt_signed(x: float) -> str:
    return f"{100.0 * x:+.2f}%"


def _fmt_abs(x: float) -> str:
    return f"{100.0 * x:.2f}%"


def _fmt_pp(x: float) -> str:
    return f"{x:+.2f} 个百分点"


def _obs(obs_id: str, text: str) -> dict[str, str]:
    return {"id": obs_id, "text": text}


def build_observations(result: Mapping[str, Any]) -> list[dict[str, str]]:
    """Build empirical observations strictly from computed numbers."""
    agg = result["aggregates"]
    trends = result["trends"]
    cases = result["cases"]
    overall = agg["overall"]
    total = overall["total_vs_dowell"]
    layer = overall["per_layer_vs_dowell"]
    obs: list[dict[str, str]] = []

    obs.append(
        _obs(
            "femm_below_dowell_total_all_cases",
            f"总量 F_R：全部 {total['negative_count']}/{total['n']} 个 case 的 FEMM 2-D 低于 Dowell 1-D 闭合窗口参考，"
            f"signed 偏差（(FEMM−Dowell)/Dowell，负=Dowell 高估）范围 {_fmt_signed(total['min_signed_rel_err'])} … "
            f"{_fmt_signed(total['max_signed_rel_err'])}，平均 signed {_fmt_signed(total['mean_signed_rel_err'])}、"
            f"平均 abs {_fmt_abs(total['mean_abs_rel_err'])}、最大 abs {_fmt_abs(total['max_abs_rel_err'])}"
            f"（{total['max_abs_ref']}）。",
        )
    )
    obs.append(
        _obs(
            "per_layer_deviations",
            f"逐层 F_R（{layer['n']} 个层记录）：signed 偏差 {_fmt_signed(layer['min_signed_rel_err'])} … "
            f"{_fmt_signed(layer['max_signed_rel_err'])}，平均 signed {_fmt_signed(layer['mean_signed_rel_err'])}、"
            f"平均 abs {_fmt_abs(layer['mean_abs_rel_err'])}、最大 abs {_fmt_abs(layer['max_abs_rel_err'])}"
            f"（{layer['max_abs_ref']}）。内层（L2/L3）与外侧层（L1/L4）偏差不同，见按层位汇总。",
        )
    )

    ordering = agg["topology_ordering"]
    parts = []
    for key in ("100_fine", "400_fine", "100_coarse"):
        ent = ordering[key]
        parts.append(
            f"{ent['frequency_khz']:g} kHz {ent['mesh_tag']}：FEMM interleaved/block={ent['femm_interleaved_over_block_ratio']:.4f}"
            f"（下降 {ent['femm_interleaved_reduction_pct']:.2f}%），Dowell={ent['dowell_interleaved_over_block_ratio']:.4f}"
            f"（下降 {ent['dowell_interleaved_reduction_pct']:.2f}%），下降百分比差 {ent['reduction_pct_femm_minus_dowell']:+.2f} 个百分点"
        )
    obs.append(
        _obs(
            "topology_ordering_and_reduction",
            "层序趋势：两种模型在 100/400 kHz 都给出 interleaved < block，顺序一致；但 FEMM 的 interleaved 相对收益小于 Dowell："
            + "；".join(parts)
            + "。",
        )
    )

    fm = trends["frequency_monotonic"]
    obs.append(
        _obs(
            "frequency_trend",
            f"频率趋势（细网格 100→400 kHz）：block FEMM {fm['block']['femm_f_r_100khz']:.4f}→{fm['block']['femm_f_r_400khz']:.4f}"
            f"（{fm['block']['femm_change_pct_100_to_400']:+.1f}%），Dowell {fm['block']['dowell_change_pct_100_to_400']:+.1f}%；"
            f"interleaved FEMM {fm['interleaved']['femm_f_r_100khz']:.4f}→{fm['interleaved']['femm_f_r_400khz']:.4f}"
            f"（{fm['interleaved']['femm_change_pct_100_to_400']:+.1f}%），Dowell {fm['interleaved']['dowell_change_pct_100_to_400']:+.1f}%；"
            f"{fm['pairs_consistent_up']}/{fm['pairs_checked']} 对两模型均随频率上升。",
        )
    )

    errf = trends["error_vs_frequency"]
    obs.append(
        _obs(
            "error_magnitude_vs_frequency_descriptive",
            f"相对偏差随频率（描述性）：block 平均 signed {_fmt_signed(errf['block']['signed_err_100khz'])}→"
            f"{_fmt_signed(errf['block']['signed_err_400khz'])}（{errf['block']['signed_err_change_pp_100_to_400']:+.2f} 个百分点），"
            f"interleaved {_fmt_signed(errf['interleaved']['signed_err_100khz'])}→{_fmt_signed(errf['interleaved']['signed_err_400khz'])}"
            f"（{errf['interleaved']['signed_err_change_pp_100_to_400']:+.2f} 个百分点）；"
            f"{errf['abs_err_decreases_pairs']}/{errf['pairs_checked']} 对 |偏差| 在 400 kHz 更小（仅本网格观察，不构成规律）。",
        )
    )

    lp = trends["layer_profile"]
    bi = lp["block_inner_gt_outer_counts"]
    ic = lp["interleaved_counts"]
    probe = next(c for c in cases if c["case_id"] == "block_t0p5mm_f100khz_fine")
    io = probe["comparison"]["inner_outer"]
    inter = next(c for c in cases if c["case_id"] == "interleaved_t0p5mm_f100khz_fine")
    inter_f = [lay["f_r"] for lay in inter["femm"]["per_layer"]]
    obs.append(
        _obs(
            "layer_distribution_shape",
            f"层间分布形状：block 的内层 F_R 高于外侧层，FEMM 在 {bi['femm']}/{bi['n']}、Dowell 在 {bi['dowell']}/{bi['n']} 个 case "
            f"一致（如 100 kHz fine block：FEMM 内/外={io['femm_inner_over_outer']:.3f}，Dowell={io['dowell_inner_over_outer']:.3f}）。"
            f"interleaved 的 Dowell 每层完全相等（{ic['dowell_uniform']}/{ic['n']}），而 FEMM 在 {ic['femm_outer_gt_inner']}/{ic['n']} "
            f"个 case 呈轻微外侧层高于内层（100 kHz fine：L1={inter_f[0]:.4f}, L2={inter_f[1]:.4f}, L3={inter_f[2]:.4f}, "
            f"L4={inter_f[3]:.4f}）。FEMM 镜像不对称最大相对差 "
            f"{_fmt_abs(trends['layer_order_symmetry']['max_abs_femm_mirror_rel_diff'])}，量级远小于层间分布差异。",
        )
    )

    m = next(c for c in cases if c["case_id"] == "block_t0p5mm_f100khz_fine")
    m_l1 = m["femm"]["per_layer"][0]
    obs.append(
        _obs(
            "terminal_power_is_not_layer_joule_loss",
            f"端口有功 ≠ 层焦耳损耗：以 100 kHz fine block L1 为例，FEMM 块损耗 {m_l1['p_block_loss_w'] * 1e3:.4f} mW，"
            f"而端口有功 0.5·Re(V·I*) = {m_l1['p_terminal_real_w'] * 1e3:.4f} mW（{m_l1['terminal_over_block_loss']:.2f} 倍）；"
            "两者在层间因互感实功率转移而显著不同，仅所有层求和满足功率恒等式。本对照的 FEMM 每层 F_R 与总 F_R 只由块损耗"
            " block_resistive_loss_w 计算，端口有功仅作诊断记录。",
        )
    )

    mn = agg["mesh_noise"]
    parts = []
    for key in ("block_100khz", "interleaved_100khz"):
        e = mn[key]
        parts.append(
            f"{e['topology']}: F_R,total 粗/细相对变化 {100.0 * e['f_r_total_rel_change_coarse_vs_fine']:+.3f}%，"
            f"逐层最大 |相对变化| {100.0 * e['max_abs_per_layer_f_r_rel_change']:.3f}%（{e['max_abs_per_layer_id']}），"
            f"对 Dowell 的 signed 偏差仅移动 {e['signed_err_shift_coarse_minus_fine'] * 100.0:+.3f} 个百分点，"
            f"网格噪声/模型差距={e['mesh_noise_over_femm_dowell_gap']:.3f}"
        )
    max_mesh_total = max(
        abs(mn[k]["f_r_total_rel_change_coarse_vs_fine"]) for k in ("block_100khz", "interleaved_100khz")
    )
    gap_hi = 100.0 * abs(total["min_signed_rel_err"])
    gap_lo = 100.0 * abs(total["max_signed_rel_err"])
    obs.append(
        _obs(
            "mesh_noise_small_vs_model_gap",
            "网格噪声（100 kHz 细 0.020 mm vs 粗 0.035 mm）：" + "；".join(parts)
            + f"。两档网格总量变化最大 {100.0 * max_mesh_total:.3f}%，远小于 FEMM 与 Dowell 之间的偏差量级"
            f"（{gap_lo:.1f}–{gap_hi:.1f} 个百分点）；粗细对只是噪声检查，不是收敛证明。",
        )
    )

    obs.append(
        _obs(
            "empirical_only_not_design_rule",
            "以上均为这 6 个 2-D 无磁芯四层箔算例（w=10 mm、t=0.5 mm、g=0.2 mm、f=100/400 kHz、单一 30×20 mm 空气盒）"
            "的同一几何研究比较观察；不是变压器设计规则、不是修正系数拟合、不能外推到其他宽度/厚度/间隙/频率/磁芯/端接结构，"
            "也不是代理模型训练数据。",
        )
    )
    return obs


def build_comparison(
    scan: Mapping[str, Any],
    *,
    source_sha256: str | None = None,
    expected_source_sha256: str | None = EXPECTED_SOURCE_SHA256,
    source_rel_path: str | None = None,
    generated_utc: str | None = None,
) -> dict[str, Any]:
    """Build the full V0.1.6 comparison record from a parsed ``multilayer_scan_v015.json``."""
    if expected_source_sha256 is not None:
        if source_sha256 is None:
            raise SourceIntegrityError("source_sha256 is required when expected_source_sha256 is enforced")
        if source_sha256.lower() != expected_source_sha256.lower():
            raise SourceIntegrityError(
                f"source scan SHA-256 mismatch: expected {expected_source_sha256}, got {source_sha256}"
            )
    constants, ncases = normalize_scan(scan)
    rho = constants["rho_ohm_m"]
    mu_r = constants["mu_r"]

    records: list[dict[str, Any]] = []
    consistencies: list[dict[str, float]] = []
    for ncase in ncases:
        record, consistency = compare_case(ncase, constants)
        records.append(record)
        consistencies.append(consistency)

    stored_summary = _stored_consistency_summary(ncases, consistencies)
    aggregates = build_aggregates(records, constants)
    trends = build_trends(records, aggregates, aggregates["topology_ordering"])

    # Source validation summary.
    max_resid = {
        key: max(float(r["checks"][key]) for r in ncases)
        for key in (
            "current_residual_rel",
            "net_ampturn_residual_rel",
            "block_current_residual_rel",
            "net_block_current_residual_rel",
            "power_identity_total_rel",
        )
    }
    nodes = [int(r["mesh"]["nodes"]) for r in ncases]
    elements = [int(r["mesh"]["elements"]) for r in ncases]
    source_validation: dict[str, Any] = {
        "cases_in_source": len(ncases),
        "cases_validated": len(records),
        "case_ids": [r["case_id"] for r in records],
        "all_solved": True,
        "all_checks_passed": True,
        "all_error_null": True,
        "max_residuals_rel": max_resid,
        "mesh_nodes_min": min(nodes),
        "mesh_nodes_max": max(nodes),
        "mesh_elements_min": min(elements),
        "mesh_elements_max": max(elements),
        "max_rel_diff_recomputed_vs_stored_femm_f_r_total": max(
            abs(_rel_diff(r["femm"]["f_r_total"], nc["totals"]["f_r_total"]))
            for r, nc in zip(records, ncases)
        ),
        "max_rel_diff_recomputed_vs_stored_femm_per_layer_f_r": max(
            abs(_rel_diff(r["femm"]["per_layer"][i]["f_r"], nc["layers"][i]["f_r"]))
            for r, nc in zip(records, ncases)
            for i in range(constants["n_layers"])
        ),
        "max_rel_diff_p_total_terminal_vs_block": max(
            abs(float(r["femm"]["terminal_vs_block_rel_diff"])) for r in records
        ),
        "max_abs_terminal_over_block_loss_ratio": max(
            abs(lay["terminal_over_block_loss"]) for r in records for lay in r["femm"]["per_layer"]
        ),
        "max_abs_closed_form_rel_diff_layer_model_vs_classical_equivalent_m": max(
            abs(float(r["dowell"]["classical_rel_diff"])) for r in records
        ),
        **stored_summary,
        **constants["summary_validation"],
        **constants["metadata_reference_validation"],
        "source_sha256_matches_pin": bool(expected_source_sha256 is not None),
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
            "source_scan_sha256_expected": expected_source_sha256,
            "source_sha_pin_enforced": expected_source_sha256 is not None,
            "source_scan_sha256_match": True if expected_source_sha256 is not None else None,
            "source_scan_id": constants["source_scan_id"],
            "source_scan_status": constants["source_status"],
            "source_scan_schema_version": constants["source_schema_version"],
            "source_cases_used": len(records),
            "script": "scripts/compare_multilayer_dowell_v016.py",
            "analysis_type": "offline_deterministic_reanalysis",
            "solver_invocation": "none (FEMM/AEDT were not called; V0.1.5 multilayer scan read-only)",
            "constants": {
                "rho_ohm_m": rho,
                "mu_r": mu_r,
                "width_mm": constants["width_mm"],
                "thickness_mm": constants["thickness_mm"],
                "layer_gap_mm": constants["layer_gap_mm"],
                "n_layers": constants["n_layers"],
                "depth_m": constants["depth_m"],
                "temperature_c": constants["temperature_c"],
                "current_peak_per_layer_a": constants["i_peak_a"],
                "current_rms_per_layer_a": constants["i_rms_a"],
                "r_dc_layer_ohm": constants["r_dc_layer_ohm"],
                "p_dc_w": constants["p_dc_w"],
                "p_dc_alignment_w": P_DC_ALIGNMENT_W,
                "sign_patterns_bottom_to_top": {k: list(v) for k, v in constants["sign_patterns"].items()},
            },
            "data_tier": "L2_FEMM_2D_AC_MULTILAYER_SCAN reanalyzed against L1_DOWELL_1D_LAYER_MODEL",
        },
        "definitions": {
            "f_r_layer": (
                "F_R,k = P_block,k / (0.5*I_set,k^2*R_dc_layer) for FEMM (block integral, time-average); "
                "p_ac,k / (I_rms^2 * R_dc_layer per metre * depth) for Dowell. Equal for all k here."
            ),
            "f_r_total": (
                "F_R,total = P_ac,total/P_dc = R_ac,total/R_dc,total_series_equiv = mean_k(F_R,k) because all four "
                "layers carry equal-magnitude current"
            ),
            "p_dc_alignment": (
                "I_peak=0.5 A per layer -> I_rms=0.5/sqrt(2)=0.353553 A; R_dc_layer=rho*depth/(w*t)=3.448 mOhm; "
                "P_dc = n_layers*I_rms^2*R_dc_layer = 0.5*sum_k(I_set,k^2)*R_dc_layer = 0.001724 W"
            ),
            "delta": "Delta = t / skin_depth(f, rho, mu_r); R_dc_layer = rho*depth/(w*t)",
            "femm_block_loss_vs_terminal_power": (
                "FEMM per-layer Joule loss is block_resistive_loss_w (mo_blockintegral(4), time-average) and only "
                "its sum equals total loss. terminal_real_power_w = 0.5*Re(V_k*conj(I_k)) includes mutual-field "
                "real-power transfer between layers and MUST NOT be used as layer-k Joule loss; it is diagnostic only."
            ),
            "dowell_layer_model": (
                "FoilLayer + foil_layer_sequence_loss from solvers/dowell/engine.py: bottom-to-top traversal starting "
                "H=0 with H += I_layer/width, net ampere-turn sum zero (closed magnetic window); per-metre loss x depth (1 m)."
            ),
            "closed_form_crosscheck": (
                "Layer-resolved total F_R equals dowell_foil_factor(m) with m = peak normalized MMF: m=2 for block "
                "[+,+,-,-] (two mirrored 2-layer halves) and m=1 for interleaved [+,-,+,-]. Naive m=4 is NOT applied."
            ),
            "signed_rel_err": "(F_R,FEMM - F_R,Dowell) / F_R,Dowell; negative = Dowell overestimates FEMM, positive = Dowell underestimates FEMM",
            "abs_rel_err": "abs(signed_rel_err)",
            "scope_warning": SCOPE_WARNING,
        },
        "source_validation": source_validation,
        "cases": records,
        "aggregates": aggregates,
        "trends": trends,
        "considered_not_applied": _method_notes(constants),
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


def _stats_row(label: str, stats: Mapping[str, Any]) -> str:
    t = stats["total_vs_dowell"]
    lay = stats["per_layer_vs_dowell"]
    return (
        f"| {label} | {stats['n_cases']} | {stats['n_layers']} | "
        f"{_fmt_signed(t['mean_signed_rel_err'])} | {_fmt_abs(t['mean_abs_rel_err'])} | "
        f"{_fmt_abs(t['max_abs_rel_err'])} ({t['max_abs_ref']}) | "
        f"{_fmt_signed(lay['mean_signed_rel_err'])} | {_fmt_abs(lay['mean_abs_rel_err'])} | "
        f"{_fmt_abs(lay['max_abs_rel_err'])} ({lay['max_abs_ref']}) | "
        f"{stats['femm_below_dowell_total_count']}/{stats['n_cases']} |"
    )


def _layer_stats_row(label: str, stats: Mapping[str, Any]) -> str:
    s = stats["vs_dowell"]
    return (
        f"| {label} | {stats['n_layers']} | {_fmt_signed(s['mean_signed_rel_err'])} | {_fmt_abs(s['mean_abs_rel_err'])} | "
        f"{_fmt_abs(s['max_abs_rel_err'])} ({s['max_abs_ref']}) | {stats['femm_f_r_range']['min']:.4f}–{stats['femm_f_r_range']['max']:.4f} | "
        f"{stats['dowell_f_r_range']['min']:.4f}–{stats['dowell_f_r_range']['max']:.4f} | "
        f"{100.0 * stats['mean_femm_loss_share']:.2f}% | {100.0 * stats['mean_dowell_loss_share']:.2f}% | "
        f"{100.0 * stats['mean_abs_loss_share_diff']:.2f} pp |"
    )


def build_markdown(result: Mapping[str, Any]) -> str:
    prov = result["provenance"]
    val = result["source_validation"]
    agg = result["aggregates"]
    overall = agg["overall"]
    cases = result["cases"]
    trends = result["trends"]
    lines: list[str] = []
    a = lines.append

    a("# V0.1.6 Dowell 1-D 层解析 vs FEMM 2-D 四层箔 AC 扫描对照（dowell_vs_femm_multilayer_v016）")
    a("")
    a(f"- **状态：`{result['status']}`** — {result['status_meaning']}。硬件：`{result['hardware_status']}`。")
    a(
        f"- 数据来源（只读）：`{prov['source_scan_json']}`；SHA-256 `{prov['source_scan_sha256']}`；"
        f"固定源摘要 `{prov['source_scan_sha256_expected']}`；校验匹配：`{prov['source_scan_sha256_match']}`；"
        f"源状态 `{prov['source_scan_status']}`；共 {prov['source_cases_used']} 个 case。"
    )
    a(
        f"- 生成时间（UTC）：`{result['generated_utc']}`；脚本：`{prov['script']}`；"
        "求解器调用：无（离线只读重算，未调用 FEMM/AEDT）。"
    )
    c = prov["constants"]
    a(
        f"- 对齐口径：每层峰值 {c['current_peak_per_layer_a']:g} A → I_rms={c['current_rms_per_layer_a']:.6f} A；"
        f"w={c['width_mm']:g} mm、t={c['thickness_mm']:g} mm、层间隙={c['layer_gap_mm']:g} mm、n={c['n_layers']}、"
        f"depth={c['depth_m']:g} m；ρ={c['rho_ohm_m']:.6g} Ω·m、μr={c['mu_r']:g}、T={c['temperature_c']} °C；"
        f"R_dc,layer={c['r_dc_layer_ohm']:.6f} Ω；P_dc={c['p_dc_w']:.6f} W（对齐标签 {c['p_dc_alignment_w']:g} W）。"
    )
    a(
        "- 定义：`F_R,k = P_block,k / (0.5·I_set,k²·R_dc,layer)`；`F_R,total = P_ac,total/P_dc = mean_k(F_R,k)`。"
        "误差 `signed = (F_R,FEMM − F_R,Dowell)/F_R,Dowell`（负 = Dowell 高估 FEMM，正 = Dowell 低估 FEMM），`abs = |signed|`。"
    )
    a(
        "- FEMM 层焦耳损耗：只取每层块积分 `block_resistive_loss_w`（`mo_blockintegral(4)`，时间平均）及其总和；"
        "每层端口有功 `0.5·Re(V_k·conj(I_k))` 因层间互感实功率转移可远不等于本层焦耳损耗，仅作诊断记录，绝不用于 F_R。"
    )
    a(
        "- Dowell 1-D：`FoilLayer` + `foil_layer_sequence_loss`（底层向上，H 从 0 起逐层加 `I_k/w`，安匝和为零 = 闭合磁窗口），"
        "层序符号与 FEMM 一致；逐米损耗乘 depth=1 m。层解析总 F_R 与闭式 `dowell_foil_factor` 按等效经典层数交叉核对："
        "block `[+,+,-,-]` 对应 m=2（两块镜像 2 层半绕组），interleaved `[+,-,+,-]` 对应 m=1；**没有硬套 m=4**。"
    )
    a(f"- **范围声明**：{SCOPE_WARNING_ZH}")
    a("")

    a("## 源数据校验与独立重算一致性")
    a("")
    a(
        f"- SHA-256：输入文件摘要与固定 V0.1.5 摘要一致（`source_sha_pin_enforced={prov['source_sha_pin_enforced']}`，"
        f"`source_scan_sha256_match={prov['source_scan_sha256_match']}`）；输入文件只读、未修改。"
    )
    a(
        f"- {val['cases_validated']}/{val['cases_in_source']} 个 case 通过结构校验：`solved=true`、`checks.passed=true`、"
        f"`error=null`；最大残差：电流 {val['max_residuals_rel']['current_residual_rel']:.2e}、安匝 "
        f"{val['max_residuals_rel']['net_ampturn_residual_rel']:.2e}、块电流 {val['max_residuals_rel']['block_current_residual_rel']:.2e}、"
        f"净块电流 {val['max_residuals_rel']['net_block_current_residual_rel']:.2e}、功率恒等 "
        f"{val['max_residuals_rel']['power_identity_total_rel']:.2e}；网格节点 {val['mesh_nodes_min']}–{val['mesh_nodes_max']}，"
        f"单元 {val['mesh_elements_min']}–{val['mesh_elements_max']}。"
    )
    a(
        f"- FEMM 内部自洽：重算总量 F_R 与源 `totals.f_r_total` 最大相对差 {_fmt_sci(val['max_rel_diff_recomputed_vs_stored_femm_f_r_total'])}；"
        f"逐层 F_R 最大相对差 {_fmt_sci(val['max_rel_diff_recomputed_vs_stored_femm_per_layer_f_r'])}；"
        f"总块损耗 vs 总端口功率最大相对差 {_fmt_sci(val['max_rel_diff_p_total_terminal_vs_block'])}；"
        f"但单层最大端口有功/块损耗比 = {val['max_abs_terminal_over_block_loss_ratio']:.3f}（再次说明不能拿端口有功当层损耗）。"
    )
    a(
        f"- Dowell 独立重算 vs 源 JSON 已存 `dowell_1d`（阈值 1e-9）：总 F_R {_fmt_sci(val['max_rel_diff_stored_dowell_f_r_total'])}、"
        f"总 P_ac {_fmt_sci(val['max_rel_diff_stored_dowell_total_p_ac_w'])}、总 P_dc {_fmt_sci(val['max_rel_diff_stored_dowell_total_p_dc_w'])}、"
        f"R_ac,total {_fmt_sci(val['max_rel_diff_stored_dowell_r_ac_total'])}、逐层 F_R {_fmt_sci(val['max_rel_diff_stored_dowell_per_layer_f_r'])}、"
        f"逐层 P_ac {_fmt_sci(val['max_rel_diff_stored_dowell_per_layer_p_ac_w'])}，边界 H 最大绝对差 "
        f"{_fmt_sci(val['max_abs_diff_stored_dowell_boundary_h_a_per_m'])} A/m；Δ {_fmt_sci(val['max_rel_diff_stored_penetration_ratio_delta'])}、"
        f"δ {_fmt_sci(val['max_rel_diff_stored_skin_depth_m'])}。"
    )
    a(
        f"- 层解析总 F_R vs 等效闭式 `dowell_foil_factor(m_eff)` 最大相对差 {_fmt_sci(val['max_abs_closed_form_rel_diff_layer_model_vs_classical_equivalent_m'])}"
        f"（阈值 1e-8）；源 `summary` 已校验={val['summary_checked']}（细网格频率条目 {val['summary_fine_entries_checked']}、"
        f"网格检查对 {val['summary_mesh_check_pairs_checked']}）；源 `metadata.dowell_1d_reference` 已校验="
        f"{val['metadata_dowell_reference_checked']}（{val['metadata_dowell_reference_entries_checked']} 条）。"
    )
    a("")

    a("## 汇总统计（相对偏差 %，按频率 / 拓扑 / 网格 / 层位）")
    a("")
    a(
        "| 分组 | n case | n layer | 总量平均 signed | 总量平均 abs | 总量最大 abs (ref) | 层平均 signed | 层平均 abs | 层最大 abs (ref) | FEMM<Dowell |"
    )
    a("|---|---:|---:|---:|---:|---|---:|---:|---|---:|")
    a(_stats_row("全部", overall))
    for key in sorted(agg["by_frequency_khz"], key=float):
        a(_stats_row(f"f={key} kHz（含粗细网格）", agg["by_frequency_khz"][key]))
    for key in sorted(agg["by_frequency_khz_fine"], key=float):
        a(_stats_row(f"f={key} kHz（仅细网格）", agg["by_frequency_khz_fine"][key]))
    for key in ("block", "interleaved"):
        a(_stats_row(f"层序 {key}", agg["by_topology"][key]))
    for key in ("fine", "coarse"):
        a(_stats_row(f"网格 {key}", agg["by_mesh_tag"][key]))
    a("")
    a("### 按层位汇总（24 个层记录）")
    a("")
    a("| 层位 | n layer | 平均 signed | 平均 abs | 最大 abs (ref) | FEMM F_R 范围 | Dowell F_R 范围 | FEMM 平均损耗占比 | Dowell 平均损耗占比 | 平均 |损耗占比差| |")
    a("|---|---:|---:|---:|---|---:|---:|---:|---:|---:|")
    a(_layer_stats_row("外侧层 L1/L4", agg["by_layer_position"]["outer_L1_L4"]))
    a(_layer_stats_row("内层 L2/L3", agg["by_layer_position"]["inner_L2_L3"]))
    for k in ("L1", "L2", "L3", "L4"):
        a(_layer_stats_row(f"层位 {k}", agg["by_layer_index"][k]))
    a("")

    a("## 逐 case 汇总（6 个真实 FEMM case）")
    a("")
    a(
        "| case | 拓扑 | f(kHz) | 网格 | 节点/单元 | FEMM F_R | Dowell F_R | signed | abs | FEMM P_ac (mW) | Dowell P_ac (mW) | P_dc (mW) |"
    )
    a("|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in cases:
        a(
            f"| {r['case_id']} | {r['topology']} | {r['frequency_khz']:g} | {r['mesh_tag']} | "
            f"{r['mesh']['nodes']}/{r['mesh']['elements']} | {r['femm']['f_r_total']:.4f} | {r['dowell']['f_r_total']:.4f} | "
            f"{_fmt_signed(r['comparison']['total_signed_rel_err'])} | {_fmt_abs(r['comparison']['total_abs_rel_err'])} | "
            f"{r['femm']['p_ac_total_block_loss_w'] * 1e3:.4f} | {r['dowell']['total_p_ac_w'] * 1e3:.4f} | {r['p_dc_w'] * 1e3:.4f} |"
        )
    a("")

    a("## 每层 F_R 与损耗分布（块损耗 vs 端口有功诊断）")
    a("")
    a(
        "| case | 层 | FEMM F_R,k | Dowell F_R,k | signed | abs | FEMM 损耗占比 | Dowell 损耗占比 | FEMM 块损耗 (mW) | FEMM 端口有功 (mW，仅诊断) | 端口/块损耗 |"
    )
    a("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in cases:
        for fl, dl, sgn, ab in zip(
            r["femm"]["per_layer"],
            r["dowell"]["per_layer"],
            r["comparison"]["per_layer_signed_rel_err"],
            r["comparison"]["per_layer_abs_rel_err"],
        ):
            a(
                f"| {r['case_id']} | {fl['layer_id']} | {fl['f_r']:.4f} | {dl['f_r']:.4f} | {_fmt_signed(sgn)} | {_fmt_abs(ab)} | "
                f"{100.0 * fl['loss_share']:.2f}% | {100.0 * dl['loss_share']:.2f}% | {fl['p_block_loss_w'] * 1e3:.4f} | "
                f"{fl['p_terminal_real_w'] * 1e3:.4f} | {fl['terminal_over_block_loss']:.2f} |"
            )
    a("")

    a("## 拓扑顺序：interleaved/block 比值与下降百分比")
    a("")
    a(
        "| 频率/网格 | FEMM block | FEMM interleaved | FEMM 比值 | FEMM 下降% | Dowell block | Dowell interleaved | Dowell 比值 | Dowell 下降% | 比值差 FEMM−Dowell | 下降%差 FEMM−Dowell | 顺序一致 |"
    )
    a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for key in ("100_fine", "400_fine", "100_coarse"):
        ent = agg["topology_ordering"][key]
        a(
            f"| {ent['frequency_khz']:g} kHz {ent['mesh_tag']} | {ent['femm_block_f_r']:.4f} | {ent['femm_interleaved_f_r']:.4f} | "
            f"{ent['femm_interleaved_over_block_ratio']:.4f} | {ent['femm_interleaved_reduction_pct']:.2f}% | "
            f"{ent['dowell_block_f_r']:.4f} | {ent['dowell_interleaved_f_r']:.4f} | {ent['dowell_interleaved_over_block_ratio']:.4f} | "
            f"{ent['dowell_interleaved_reduction_pct']:.2f}% | {ent['ratio_femm_minus_dowell']:+.4f} | "
            f"{ent['reduction_pct_femm_minus_dowell']:+.2f} 个百分点 | {'是' if ent['agrees'] else '否'} |"
        )
    a("")

    a("## 网格噪声（100 kHz 细 0.020 mm vs 粗 0.035 mm）")
    a("")
    a(
        "| 拓扑 | F_R fine | F_R coarse | 总量相对变化 | 逐层最大相对变化 | signed 偏差 fine | signed 偏差 coarse | 偏差移动 | 网格噪声/模型差距 | ≤3% |"
    )
    a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for key in ("block_100khz", "interleaved_100khz"):
        e = agg["mesh_noise"][key]
        a(
            f"| {e['topology']} | {e['f_r_total_fine']:.4f} | {e['f_r_total_coarse']:.4f} | "
            f"{100.0 * e['f_r_total_rel_change_coarse_vs_fine']:+.3f}% | "
            f"{100.0 * e['max_abs_per_layer_f_r_rel_change']:.3f}%（{e['max_abs_per_layer_id']}） | "
            f"{_fmt_signed(e['signed_err_fine'])} | {_fmt_signed(e['signed_err_coarse'])} | "
            f"{e['signed_err_shift_coarse_minus_fine'] * 100.0:+.3f} pp | {e['mesh_noise_over_femm_dowell_gap']:.3f} | "
            f"{'是' if e['within_3pct_two_mesh_noise_tolerance'] else '否'} |"
        )
    a("")
    a("注：两档网格差只是噪声估计，不是网格收敛证明或 Richardson 外推；400 kHz 只有细网格。")
    a("")

    a("## 趋势与观察（仅限本 6 个 2-D 算例，不是变压器设计规则）")
    a("")
    for ob in result["observations"]:
        a(f"- **{ob['id']}**：{ob['text']}")
    a("")
    cs = trends["consistency_summary"]
    a(
        f"- 趋势一致性汇总：interleaved<block（细网格）{cs['topology_ordering_fine_frequencies_agrees']}/{cs['topology_ordering_fine_frequencies_checked']}，"
        f"100 kHz 粗网格一致={'是' if cs['topology_ordering_coarse_100khz_agrees'] else '否'}；"
        f"100→400 kHz 单调上升 {cs['frequency_monotonic_pairs_agrees']}/{cs['frequency_monotonic_pairs_checked']}；"
        f"block 内层>外侧层 FEMM {cs['block_inner_gt_outer_femm_agrees']}/{cs['block_inner_gt_outer_cases_checked']}、"
        f"Dowell {cs['block_inner_gt_outer_dowell_agrees']}/{cs['block_inner_gt_outer_cases_checked']}；"
        f"FEMM 总 F_R<Dowell {cs['femm_below_dowell_total_cases']}/{cs['total_cases']}；"
        f"400 kHz |偏差| 更小 {cs['error_abs_decreases_at_400khz_pairs']}/{cs['error_abs_decreases_at_400khz_pairs_checked']}（描述性）。"
    )
    a("")

    a("## 解释：2-D 开放边界 vs 1-D 闭合窗口（观察 / 推断 / 未应用模型）")
    a("")
    a(
        "- **观察（本脚本直接计算）**：全部 6 个 case 中 FEMM 总 F_R 与每层 F_R 都低于同口径 Dowell 1-D 层解析值；"
        "两种模型在 100 与 400 kHz 都保持 interleaved < block 的顺序；block 的内层（L2/L3）F_R 高于外侧层（L1/L4），"
        "Dowell 给出严格镜像对称，FEMM 的镜像不对称相对差为 "
        f"{_fmt_abs(trends['layer_order_symmetry']['max_abs_femm_mirror_rel_diff'])}（极小）；interleaved 的 Dowell 每层完全相等，"
        "FEMM 则呈轻微外侧层高于内层。两档网格引起的变化远小于 FEMM–Dowell 偏差。"
    )
    a(
        "- **推断（物理解释，未在本轮测量 B/H 场）**：Dowell 1-D 假设闭合磁窗口——全部回流磁动势封闭在箔叠层内，"
        "首层下方与末层上方 H=0，于是 block 的 L2/L3 看到 1–2 倍 K 的强切向场，邻近损耗被显著放大。"
        "本扫描是无磁芯、开放边界（30×20 mm 空气盒 A=0）且层间为 0.2 mm 空气隙的有限宽箔堆叠，回流磁通可以绕箔边缘"
        "在空气中闭合，层间切向场弱于 1-D 闭合窗口的安匝累积，因而 FEMM 的邻近损耗整体更低；block 的内层强场被缓解得更多，"
        "这与其 −29.9%/−22.9% 的总偏差大于 interleaved 的 −20.1%/−16.1% 一致，也使 FEMM 的 interleaved 相对收益"
        "（下降 62.2%/64.1%）小于 Dowell（66.8%/67.0%）。有限宽 2-D 边缘电流拥挤会抬高损耗（见 V0.1.4 单箔扫描），"
        "但在这 6 个多层算例中似乎被开放窗口回流磁通的缓解所盖过。以上为推断，确认需要 B/H 场采样或含磁芯模型。"
    )
    block100 = next(c for c in cases if c["case_id"] == "block_t0p5mm_f100khz_fine")
    bl1 = block100["femm"]["per_layer"][0]
    a(
        "- **端口功率 vs 块损耗**：多导体电流驱动时每层端口有功 `0.5·Re(V_k·conj(I_k))` 包含层间互感实功率转移，"
        "单层可远大于或小于本层焦耳损耗（100 kHz fine block L1 端口有功是块损耗的 "
        f"{bl1['terminal_over_block_loss']:.2f} 倍，interleaved 中间层的端口有功则小于本层块损耗）；"
        "只有所有层求和等于总损耗。因此本对照的每层 F_R 只取自块积分块损耗，端口有功仅作诊断列出。"
    )
    a(
        "- **未硬套的公式**：未使用斜入射/法向场 1-D 扩展（无可验证闭式，1-D 参考假设纯切向场）；"
        "未把经典单向 m=4 Dowell 公式套到 `[+,+,-,-]` block 或 interleaved 上（m=4 对应四层同向并外部回流，"
        "100 kHz 会给 26.0828 而非 block 正确的 7.1008；本脚本按层解析求解并用等效闭式 m=2 / m=1 交叉核对）；"
        "未拟合任何开放窗口/边缘修正系数。"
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
    a("python scripts/compare_multilayer_dowell_v016.py")
    a("python -m unittest tests.test_compare_multilayer_dowell_v016 -v")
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
    expected_source_sha256: str | None = EXPECTED_SOURCE_SHA256,
    max_json_bytes: int = MAX_JSON_BYTES,
) -> dict[str, Any]:
    """Read-only compare + write outputs. Missing input raises ``FileNotFoundError``."""
    input_path = Path(input_path)
    out_json = Path(out_json)
    out_md = Path(out_md)
    _ensure_safe_output_paths(input_path, out_json, out_md)
    if not input_path.is_file():
        raise FileNotFoundError(f"source multilayer scan JSON not found: {input_path}")
    raw = input_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    # Verify the SHA pin BEFORE parsing/using any source numbers.
    if expected_source_sha256 is not None and digest.lower() != expected_source_sha256.lower():
        raise SourceIntegrityError(
            f"source scan SHA-256 mismatch: expected {expected_source_sha256}, got {digest}"
        )
    try:
        scan = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ScanDataError(f"source scan JSON is not valid UTF-8: {input_path.name}") from exc
    result = build_comparison(
        scan,
        source_sha256=digest,
        expected_source_sha256=expected_source_sha256,
        source_rel_path=_relative_label(input_path),
        generated_utc=generated_utc,
    )
    markdown = build_markdown(result)
    write_outputs(result, markdown, out_json, out_md, max_json_bytes=max_json_bytes)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only V0.1.6 comparison of the Dowell 1-D layer-resolved reference against the 6-case "
            "FEMM 2-D 4-layer foil AC scan (multilayer_scan_v015.json). Does not call FEMM/AEDT."
        )
    )
    parser.add_argument("--input", default=str(DEFAULT_INPUT), help="source multilayer scan JSON (read-only)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="comparison JSON output path")
    parser.add_argument("--md", default=str(DEFAULT_MD), help="comparison Markdown output path")
    parser.add_argument(
        "--expected-sha256",
        default=EXPECTED_SOURCE_SHA256,
        help="expected SHA-256 of the source scan JSON (default: pinned V0.1.5 digest)",
    )
    args = parser.parse_args(argv)
    try:
        result = run_comparison(
            args.input, args.out, args.md, expected_source_sha256=args.expected_sha256
        )
    except (FileNotFoundError, ScanDataError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    overall = result["aggregates"]["overall"]
    total = overall["total_vs_dowell"]
    ordering = result["aggregates"]["topology_ordering"]
    print(f"compared {overall['n_cases']} cases from {result['provenance']['source_scan_json']}")
    print(
        f"FEMM vs Dowell total F_R: mean signed {_fmt_signed(total['mean_signed_rel_err'])}, "
        f"mean abs {_fmt_abs(total['mean_abs_rel_err'])}, max abs {_fmt_abs(total['max_abs_rel_err'])} ({total['max_abs_ref']}); "
        f"FEMM below Dowell {overall['femm_below_dowell_total_count']}/{overall['n_cases']}"
    )
    for key in ("100_fine", "400_fine"):
        ent = ordering[key]
        print(
            f"{ent['frequency_khz']:g} kHz fine: FEMM interleaved/block={ent['femm_interleaved_over_block_ratio']:.4f}, "
            f"Dowell={ent['dowell_interleaved_over_block_ratio']:.4f}, ordering agrees={ent['agrees']}"
        )
    print(f"wrote {args.out} ({Path(args.out).stat().st_size} bytes) and {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
