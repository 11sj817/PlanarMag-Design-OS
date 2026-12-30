"""V1 via design and screening engine (offline, L0/L1 analytical only).

Public API
----------
``design_vias(project: dict, options: dict | None = None) -> dict``
    Deterministic via-group design, evaluation and candidate search.
    Alias: :data:`optimize_vias` (same callable object).

Return contract (stable keys)
-----------------------------
``{schema_version, kind, ok, status, candidates, selected, pareto_front_ids,
checks, warnings, assumptions, existing_evidence, hardware, inputs, baseline,
direct_copper, layer_transition, search, sharing_sensitivity, statement,
formulas, limitations, provenance}``

``hardware`` is always ``"NOT_RELEASED"``.  No external solver (FEMM /
Maxwell / PLECS), RPC, EDA tool or network is ever invoked.  Existing
evidence JSON files are opened read-only for cross-scale context only and are
never used as design inputs or model calibration.

Scope separation (explicit)
---------------------------
* **DC (L0)**: cylindrical barrel ``R_dc = rho(T) * L / (pi * t * (d + t))``,
  temperature correction ``rho(T) = rho20 * (1 + alpha * (T - 20))``, group
  resistance by series/parallel electrical topology and a sharing factor ``S``
  (``S = N * sum(I_k^2) / I_total^2``).  If no sharing data is supplied the
  ideal ``S = 1`` is used as a flagged lower bound and the sharing result is
  ``UNVERIFIED`` -- never presented as measured or converged.
* **AC (L0 approximation only)**: wall skin effect of a single-sided slab of
  thickness ``t`` with ``u = t / delta``:
  ``F_skin = u * (sinh(2u) + sin(2u)) / (cosh(2u) - cos(2u))``.  Proximity is
  *not* modelled unless the caller supplies an explicit ``proximity_factor >=
  1``.  Pad/plane spreading, 3-D barrel/pad corners, end effects and eddy
  currents in foils are not included.  The DC resistance is never reported as
  an AC resistance.
* **2-D / 3-D**: this module performs no 2-D or 3-D field solve.  Existing
  FEMM 2-D DC and Maxwell 3-D summaries are quoted as read-only evidence with
  their distinct tiers and are explicitly not directly transferable.
* **Copper foil spreading (optional L0)**: axisymmetric radial spreading from
  the barrel outer radius to the pad edge
  ``R_spread = rho / (2*pi*t_foil) * ln(d_pad / (d + 2t))`` when foil
  thickness and pad diameter are available.  It is reported separately and is
  *not* added to the group resistance unless ``options["include_spreading"]``
  is true.
* **Manufacturing**: geometry DRC rules come from the repository teaching
  rules (``planarmag.optimization.via_optimizer.TEACHING_GEOMETRY_RULES``) or
  explicit caller inputs; they are not manufacturer DFM limits.  Blind/buried
  vias are always tagged with unknown/unverified manufacturing process and
  uniform-stackup span lengths are flagged.  Per-via allowable current is not
  a universal standard and is only checked against a caller/project ``J_max``.
"""

from __future__ import annotations

import hashlib
import json
import math
import numbers
from pathlib import Path
from typing import Any

from planarmag.analytical.conductor import (
    copper_resistivity,
    parallel_via_loss,
    skin_depth,
    via_barrel_area,
    via_dc_resistance,
)
from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    REFERENCE_TEMP_C,
)
from planarmag.core.models import ViaSpec
from planarmag.geometry.via_array import array_bounding_box, check_via_layout
from planarmag.optimization.sharing_budget import sharing_factor as currents_sharing_factor
from planarmag.optimization.via_optimizer import TEACHING_GEOMETRY_RULES, pareto_indices

__all__ = [
    "design_vias",
    "optimize_vias",
    "load_existing_evidence",
    "HARDWARE_STATUS",
    "PER_VIA_CURRENT_STATEMENT",
]

SCHEMA_VERSION = "1.0.0"
MODEL_VERSION = "1.0.0"
HARDWARE_STATUS = "NOT_RELEASED"
PROJECT_ROOT = Path(__file__).resolve().parents[3]

OBJECTIVE_KEYS = (
    "r_group_eff_mohm",
    "effective_area_mm2",
    "nonuniformity_index",
    "manufacturing_complexity",
)
DEFAULT_WEIGHTS = {
    "r_group_eff_mohm": 0.40,
    "effective_area_mm2": 0.25,
    "nonuniformity_index": 0.20,
    "manufacturing_complexity": 0.15,
}

DEFAULT_SEARCH_COUNTS = (2, 3, 4, 6, 8, 12, 16, 20)
DEFAULT_SEARCH_DIAMETERS_M = (0.20e-3, 0.30e-3, 0.40e-3)
DEFAULT_SEARCH_ARRANGEMENTS = ("rect", "staggered", "arc", "concentrated", "distributed")
DEFAULT_SEARCH_LOCATIONS = ("near_core_leg", "inner_edge", "outer_edge")
DEFAULT_SEARCH_PITCHES_M = (1.0e-3, 1.2e-3)
DISTRIBUTED_SPACING_FACTOR = 1.5
MAX_SEARCH_EVALUATIONS = 6000
PAD_RULE_M = float(TEACHING_GEOMETRY_RULES["pad_annular_ring_m"])
ANTIPAD_RULE_M = float(TEACHING_GEOMETRY_RULES["antipad_clearance_radial_m"])

TYPE_COMPLEXITY = {"through": 0.0, "blind": 0.55, "buried": 0.80}
ARRANGEMENT_RISK = {
    "distributed": 0.10,
    "staggered": 0.35,
    "arc": 0.40,
    "rect": 0.55,
    "concentrated": 0.85,
}
LOCATION_RISK = {
    "outer_edge": 0.10,
    "inner_edge": 0.30,
    "coordinates": 0.40,
    "unspecified": 0.45,
    "near_core_leg": 0.65,
}

EVIDENCE_REL_PATHS = {
    "n20_coupled_full": "artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json",
    "pm020_dual_via": "artifacts/experiments/PM020-20261229-01a2c024/report/summary.json",
    "maxwell_via3d_v016": "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json",
    "maxwell_via3d_lowfreq_v017": "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json",
}

PER_VIA_CURRENT_STATEMENT = (
    "每孔允许电流不是通用标准：必须按具体板厂工艺、成品孔径/孔铜厚度、温升、寿命与适用标准"
    "（如 IPC-2152 / IPC-6012 等）及项目约束核定；本模块的 J_max/最大孔流只来自项目或调用方输入，"
    "未提供时保持 UNVERIFIED，不内置通用安规电流值。"
)

_SCOPE_NOTE = (
    "已有证据仅作只读摘要与跨尺度对照：FEMM 2-D DC、AEDT 3-D 与解析 L0 属于不同层级，"
    "几何/边界/频率/口径不同，不可直接通用、不可作为本工具候选的校准或放行依据。"
)

_BASE_ASSUMPTIONS = [
    "L0/L1 离线解析筛选：不调用 FEMM/Maxwell/PLECS、不调用 RPC/EDA、不访问网络；硬件始终 NOT_RELEASED。",
    "单孔直流电阻 R_dc = rho(T) * L / A，A = pi * t * (d_finished + t)（直圆柱孔壁，不含焊盘/平面/端部）。",
    "温度修正 rho(T) = rho20 * (1 + alpha * (T - 20 degC))；vias.sigma_s_m 按 20 degC 电导率处理（rho20 = 1/sigma）。",
    "孔组等效电阻 R_group = (series_groups / parallel_branches) * R_eq_group；并联组 R_eq_group = S * R_dc / N，"
    "串联孔（via_topology=series）R_eq_group = N * R_dc；P_loss = I_total^2 * R_group。",
    "不均流系数 S = N * sum(I_k^2) / I_total^2（S=1 为理想均流）；未提供显式 S 或各孔电流时按 S=1 理想下界计算并标记 UNVERIFIED，"
    "不宣称已收敛或实测。",
    "交流附加损耗仅采用孔壁单侧平板趋肤 L0 近似 F_skin(u)=u*(sinh 2u+sin 2u)/(cosh 2u-cos 2u), u=t/delta；"
    "未提供 proximity_factor 时不建模邻近效应，且不包含焊盘/铜箔/平面扩散与 3-D 孔口效应；DC 电阻绝不当作 AC 电阻。",
    "铜箔扩散损耗（可选）采用轴对称径向近似 R_spread=rho/(2*pi*t_foil)*ln(d_pad/(d+2t))，默认不计入孔组电阻，"
    "缺少铜箔厚度或焊盘不大于孔外径时保持 UNVERIFIED/不适用。",
    "有效占板面积为阵列最外缘孔中心包围盒加反焊盘（无则焊盘/成品孔）外径的矩形包络面积；不含走线/间距预算与板框。",
    "几何 DRC 采用仓库教学规则（孔到孔 0.25 mm、焊盘到焊盘 0.20 mm、反焊盘间距 0.20 mm）或调用方显式约束，"
    "不是板厂 DFM 上限，也不覆盖电压爬电/绝缘/板边间距。",
    "阵列定义：rect=最接近方形因子的矩形网格；staggered=交错行偏移半节距；arc=按弦长=节距的圆周均布；"
    "concentrated=紧凑填充网格；distributed=紧凑网格按 1.5 倍节距展开（启发式教学定义）。",
    "sharing_risk_index、manufacturing_complexity、local_crowding_risk 为透明的排序启发式指标，不是仿真、实测或成本模型。",
    "已有证据只读引用，跨层级不可直接通用；盲/埋孔工艺与跨层长度（均匀叠层假设时）均标记制造未知/UNVERIFIED。",
]

_FORMULAS = {
    "single_via_dc": "R_dc = rho(T) * L / (pi * t * (d_finished + t))",
    "resistivity": "rho(T) = rho20 * (1 + alpha * (T - 20 degC)), rho20 = 1 / sigma_s_m (when sigma supplied)",
    "barrel_area": "A = pi * t * (d_finished + t)",
    "sharing_factor": "S = N * sum(I_k^2) / I_total^2 (S = 1 ideal equal sharing)",
    "group_parallel": "R_eq_group = S * R_dc / N; R_group = (series_groups / parallel_branches) * R_eq_group",
    "group_series_vias": "R_eq_group = N * R_dc; R_group = (series_groups / parallel_branches) * R_eq_group",
    "barrel_loss": "P_barrel = I_total^2 * R_group = G * S * R_dc * I_total^2 / (N * P) (parallel vias)",
    "current_per_via": "I_mean = I_total / (parallel_branches * N) (parallel vias); I_max = peak_to_mean_factor * I_mean",
    "current_density": "J_mean = I_mean / A; J_peak = I_max / A; screening limit J_max from project/options only",
    "ac_skin_wall": "F_skin = u * (sinh(2u) + sin(2u)) / (cosh(2u) - cos(2u)), u = t / delta, delta = sqrt(rho / (pi * f * mu0))",
    "ac_total": "R_ac = R_dc * F_skin * proximity_factor (proximity_factor default 1 = not modelled)",
    "spreading_optional": "R_spread = rho / (2 * pi * t_foil) * ln(d_pad / (d + 2t))",
    "effective_area": "A_occ = (x_range + D_env) * (y_range + D_env), D_env = antipad diameter (or pad / finished hole if absent)",
    "manufacturing_complexity": (
        "C = type_cost + 0.15*min(1, N/20) + 0.05*min(1, aspect/10) + 0.05*[d<0.25mm] "
        "+ 0.05*[staggered|arc] + 0.05*[series_vias]; type_cost through=0, blind=0.55, buried=0.80 (heuristic)"
    ),
    "sharing_risk_index": "H = 0.5*arrangement_risk + 0.3*location_risk + 0.2*clamp(antipad/pitch, 0, 1) (heuristic)",
    "nonuniformity_index": "U = S_used * (1 + H) (objective; heuristic when S is unverified)",
    "weighted_score": "score = sum_k w_k * (v_k - min_k)/(max_k - min_k) over feasible candidates (minimized)",
}

_LIMITATIONS = [
    "DC 结果为 L0 解析直圆柱孔壁模型：不含孔口/焊盘转角电流集中、孔壁厚度不均、塞孔/镀层缺陷与热-电耦合。",
    "AC 仅孔壁单侧平板趋肤近似；邻近效应、回流平面、焊盘/铜箔扩散、3-D 效应与谐波频谱损耗未验证（整体回路 AC 增量应以 3-D/实验为准）。",
    "铜箔扩散损耗只提供可选轴对称径向估算，不含平面收缩/绕流、开孔反焊盘与多孔相互耦合。",
    "并联均流未做场求解：无显式 sharing 数据时仅给理想下界与启发式风险指标，均流收敛保持 UNVERIFIED。",
    "盲孔/埋孔只按跨层几何估算长度；制造工艺（激光钻、叠孔、填孔电镀、可靠性）未知，不构成可制造性结论。",
    "几何 DRC 为教学规则/调用方输入，不是板厂 DFM、电压绝缘、爬电或安规认证。",
    "既有 FEMM/AEDT 证据层级与几何不同，仅作摘要对照，不参与候选评分或校准。",
    "硬件始终 NOT_RELEASED：任何候选均需独立电磁/热/工艺评审与低能量实测。",
]


# ---------------------------------------------------------------------------
# Generic validation / JSON helpers
# ---------------------------------------------------------------------------

_MISSING = object()


def _is_real(value: Any) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _is_finite(value: Any) -> bool:
    if not _is_real(value):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError, TypeError):
        return False


def _clean_number(value: Any) -> float | int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        try:
            number = float(value)
        except (OverflowError, ValueError, TypeError):
            return None
        return number if math.isfinite(number) else None
    return None


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (numbers.Real,)) and not isinstance(value, bool):
        cleaned = _clean_number(value)
        return cleaned
    if value is None or isinstance(value, (str, bool)):
        return value
    return str(value)


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


_TYPE_ALIASES = {
    "through": "through",
    "plated_through_hole": "through",
    "plated through hole": "through",
    "plated-through-hole": "through",
    "pth": "through",
    "through_hole": "through",
    "through-hole": "through",
    "通孔": "through",
    "blind": "blind",
    "blind_via": "blind",
    "blind via": "blind",
    "blind-via": "blind",
    "盲孔": "blind",
    "buried": "buried",
    "buried_via": "buried",
    "buried via": "buried",
    "buried-via": "buried",
    "埋孔": "buried",
}

_ARRANGEMENT_ALIASES = {
    "rect": "rect",
    "rectangular": "rect",
    "rectangle": "rect",
    "grid": "rect",
    "square": "rect",
    "矩阵": "rect",
    "矩形": "rect",
    "staggered": "staggered",
    "stagger": "staggered",
    "hex": "staggered",
    "交错": "staggered",
    "arc": "arc",
    "circular": "arc",
    "circle": "arc",
    "ring": "arc",
    "弧形": "arc",
    "圆弧": "arc",
    "环形": "arc",
    "concentrated": "concentrated",
    "cluster": "concentrated",
    "clustered": "concentrated",
    "compact": "concentrated",
    "集中": "concentrated",
    "distributed": "distributed",
    "spread": "distributed",
    "spread_out": "distributed",
    "分散": "distributed",
    "分布": "distributed",
}

_LOCATION_ALIASES = {
    "near_core_leg": "near_core_leg",
    "near core leg": "near_core_leg",
    "core_leg": "near_core_leg",
    "近磁芯柱": "near_core_leg",
    "靠近磁芯柱": "near_core_leg",
    "inner_edge": "inner_edge",
    "inner": "inner_edge",
    "inner side": "inner_edge",
    "内缘": "inner_edge",
    "outer_edge": "outer_edge",
    "outer": "outer_edge",
    "outer side": "outer_edge",
    "外缘": "outer_edge",
}


def _norm_type(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    token = raw.strip().lower()
    if token in _TYPE_ALIASES:
        return _TYPE_ALIASES[token]
    token2 = token.replace("-", "_").replace(" ", "_")
    if token2 in _TYPE_ALIASES:
        return _TYPE_ALIASES[token2]
    if "blind" in token or "盲" in token:
        return "blind"
    if "buried" in token or "埋" in token:
        return "buried"
    if "through" in token or "pth" in token or "通孔" in token:
        return "through"
    return None


def _norm_arrangement(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    token = raw.strip().lower()
    if token in _ARRANGEMENT_ALIASES:
        return _ARRANGEMENT_ALIASES[token]
    token2 = token.replace("-", "_").replace(" ", "_")
    return _ARRANGEMENT_ALIASES.get(token2)


def _parse_bool(raw: Any, path: str, errors: list[str], default: bool | None = None) -> bool | None:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, numbers.Integral) and not isinstance(raw, bool) and int(raw) in (0, 1):
        return bool(int(raw))
    if isinstance(raw, str):
        token = raw.strip().lower()
        if token in ("true", "1", "yes", "y", "on"):
            return True
        if token in ("false", "0", "no", "n", "off"):
            return False
    errors.append(f"{path} 必须为布尔值，得到 {raw!r}")
    return default


def _pick(sources: list[tuple[str, Any]], keys: tuple[str, ...]) -> tuple[Any, str | None]:
    for label, src in sources:
        if not isinstance(src, dict):
            continue
        for key in keys:
            if key in src and src[key] is not None:
                return src[key], f"{label}.{key}"
    return _MISSING, None


def _pick_scaled(
    sources: list[tuple[str, Any]],
    specs: tuple[tuple[str, float], ...],
    path: str,
    errors: list[str],
    *,
    required: bool = False,
    positive: bool = False,
    nonneg: bool = False,
    gt: float | None = None,
    ge: float | None = None,
    le: float | None = None,
    default: float | None = None,
    default_source: str | None = None,
    unit: str = "",
) -> tuple[float | None, str | None]:
    raw = _MISSING
    used: str | None = None
    scale = 1.0
    for label, src in sources:
        if not isinstance(src, dict):
            continue
        for key, factor in specs:
            if key in src and src[key] is not None:
                raw = src[key]
                used = f"{label}.{key}"
                scale = factor
                break
        if raw is not _MISSING:
            break
    if raw is _MISSING:
        if required:
            errors.append(f"缺少必填输入 {path}.{specs[0][0]}")
        return default, default_source
    if not _is_real(raw):
        errors.append(f"{used} 必须为有限数值，得到 {raw!r}")
        return None, used
    try:
        value = float(raw) * scale
    except (OverflowError, ValueError, TypeError):
        errors.append(f"{used} 换算后溢出/非法，得到 {raw!r}")
        return None, used
    if not math.isfinite(value):
        errors.append(f"{used} 必须为有限数值，得到 {raw!r}")
        return None, used
    ok = True
    if positive and not value > 0.0:
        ok = False
    if nonneg and value < 0.0:
        ok = False
    if gt is not None and not value > gt:
        ok = False
    if ge is not None and value < ge:
        ok = False
    if le is not None and value > le:
        ok = False
    if not ok:
        suffix = f" {unit}" if unit else ""
        bounds = []
        if positive:
            bounds.append("> 0")
        if nonneg:
            bounds.append(">= 0")
        if gt is not None:
            bounds.append(f"> {gt:g}")
        if ge is not None:
            bounds.append(f">= {ge:g}")
        if le is not None:
            bounds.append(f"<= {le:g}")
        errors.append(f"{used} 超出允许范围（{' 且 '.join(bounds)}{suffix}），得到 {raw!r}")
        return None, used
    return value, used


def _pick_int(
    sources: list[tuple[str, Any]],
    keys: tuple[str, ...],
    path: str,
    errors: list[str],
    *,
    required: bool = False,
    min_val: int | None = None,
    max_val: int | None = None,
    default: int | None = None,
    default_source: str | None = None,
) -> tuple[int | None, str | None]:
    raw, used = _pick(sources, keys)
    if raw is _MISSING:
        if required:
            errors.append(f"缺少必填输入 {path}.{keys[0]}")
        return default, default_source
    if isinstance(raw, bool) or not isinstance(raw, numbers.Integral):
        errors.append(f"{used} 必须为整数，得到 {raw!r}")
        return None, used
    value = int(raw)
    if min_val is not None and value < min_val:
        errors.append(f"{used} 必须 >= {min_val}，得到 {raw!r}")
        return None, used
    if max_val is not None and value > max_val:
        errors.append(f"{used} 必须 <= {max_val}，得到 {raw!r}")
        return None, used
    return value, used


def _parse_layers(
    raw: Any,
    path: str,
    errors: list[str],
) -> tuple[tuple[int, int] | None, tuple[int, ...] | None, str | None]:
    """Parse layer span / connected layers into ``((a, b), connected, label)``."""

    def _layer_token(token: Any) -> int | None:
        if isinstance(token, bool):
            return None
        if isinstance(token, numbers.Integral):
            value = int(token)
            return value if value >= 1 else None
        if isinstance(token, numbers.Real) and math.isfinite(float(token)) and float(token).is_integer():
            value = int(float(token))
            return value if value >= 1 else None
        if isinstance(token, str):
            text = token.strip().upper()
            if text.startswith("L"):
                text = text[1:]
            if text.isdigit():
                value = int(text)
                return value if value >= 1 else None
        return None

    if raw is None:
        return None, None, None
    if isinstance(raw, (numbers.Integral, numbers.Real)) and not isinstance(raw, bool):
        value = _layer_token(raw)
        if value is None:
            errors.append(f"{path} 层号必须为正整数，得到 {raw!r}")
            return None, None, None
        return (value, value), (value,), f"{value}"
    if isinstance(raw, (list, tuple)):
        tokens = [_layer_token(item) for item in raw]
        if not tokens or any(tok is None for tok in tokens):
            errors.append(f"{path} 层列表必须全部为正整数层号，得到 {raw!r}")
            return None, None, None
        vals = [int(tok) for tok in tokens if tok is not None]
        connected = tuple(sorted(set(vals)))
        span = (min(connected), max(connected))
        label = ",".join(str(v) for v in connected)
        return span, connected, label
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            errors.append(f"{path} 不能为空字符串")
            return None, None, None
        cleaned = text.upper().replace(" ", "")
        for sep in ("→", "—", "–", "~", "至", "TO"):
            cleaned = cleaned.replace(sep, "-")
        if "-" in cleaned and "," not in cleaned:
            parts = [p for p in cleaned.split("-") if p != ""]
            if len(parts) != 2:
                errors.append(f"{path} 无法解析层跨度 {raw!r}（示例 '1-4' / '2-3'）")
                return None, None, None
            a, b = _layer_token(parts[0]), _layer_token(parts[1])
            if a is None or b is None:
                errors.append(f"{path} 层号必须为正整数，得到 {raw!r}")
                return None, None, None
            span = (min(a, b), max(a, b))
            connected = (span[0],) if span[0] == span[1] else (span[0], span[1])
            return span, connected, f"{a}-{b}"
        parts = [p for p in cleaned.replace("，", ",").replace("/", ",").split(",") if p != ""]
        if not parts:
            errors.append(f"{path} 无法解析层信息 {raw!r}")
            return None, None, None
        vals = [_layer_token(p) for p in parts]
        if any(v is None for v in vals):
            errors.append(f"{path} 层号必须为正整数，得到 {raw!r}")
            return None, None, None
        ints = [int(v) for v in vals if v is not None]
        connected = tuple(sorted(set(ints)))
        span = (min(connected), max(connected))
        return span, connected, ",".join(str(v) for v in connected)
    errors.append(f"{path} 必须为层跨度字符串（'1-4'）、层号列表或正整数，得到 {raw!r}")
    return None, None, None


def _parse_location(raw: Any, path: str, errors: list[str]) -> dict[str, Any]:
    if raw is None:
        return {"kind": "unspecified", "label": "unspecified", "coords_m": None}
    if isinstance(raw, dict):
        x_raw = raw.get("x_m", raw.get("x_mm"))
        y_raw = raw.get("y_m", raw.get("y_mm"))
        if x_raw is None or y_raw is None:
            errors.append(f"{path} 坐标位置必须含 x_m/y_m（或 x_mm/y_mm），得到 {raw!r}")
            return {"kind": "unspecified", "label": "unspecified", "coords_m": None}
        if not _is_real(x_raw) or not _is_real(y_raw):
            errors.append(f"{path} 坐标必须为有限数值，得到 {raw!r}")
            return {"kind": "unspecified", "label": "unspecified", "coords_m": None}
        x_scale = 1e-3 if ("x_m" not in raw and "x_mm" in raw) else 1.0
        y_scale = 1e-3 if ("y_m" not in raw and "y_mm" in raw) else 1.0
        x = float(x_raw) * x_scale
        y = float(y_raw) * y_scale
        if not (math.isfinite(x) and math.isfinite(y)):
            errors.append(f"{path} 坐标必须为有限数值，得到 {raw!r}")
            return {"kind": "unspecified", "label": "unspecified", "coords_m": None}
        return {"kind": "coordinates", "label": "coordinates", "coords_m": [x, y]}
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        if not (_is_real(raw[0]) and _is_real(raw[1])):
            errors.append(f"{path} 坐标必须为有限数值，得到 {raw!r}")
            return {"kind": "unspecified", "label": "unspecified", "coords_m": None}
        return {"kind": "coordinates", "label": "coordinates", "coords_m": [float(raw[0]), float(raw[1])]}
    if isinstance(raw, str):
        token = raw.strip().lower()
        if token in _LOCATION_ALIASES:
            kind = _LOCATION_ALIASES[token]
            return {"kind": kind, "label": raw.strip(), "coords_m": None}
        token2 = token.replace("-", "_").replace(" ", "_")
        if token2 in _LOCATION_ALIASES:
            return {"kind": _LOCATION_ALIASES[token2], "label": raw.strip(), "coords_m": None}
    errors.append(f"{path} 无法识别位置 {raw!r}（支持 near_core_leg / inner_edge / outer_edge 或 {{x_m,y_m}}）")
    return {"kind": "unspecified", "label": "unspecified", "coords_m": None}


# ---------------------------------------------------------------------------
# Existing evidence (read-only summaries, never design inputs)
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _range(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {"min": min(values), "max": max(values), "mean": math.fsum(values) / len(values)}


def _parse_n20_evidence(data: dict[str, Any]) -> dict[str, Any]:
    summary = data.get("summary") or {}
    layouts = data.get("layouts") or []
    loss = summary.get("loss_budget_20c_66p64a") or {}
    p_barrel = loss.get("p_barrel_w") or {}
    ranking = data.get("ranking") or {}
    single_r = None
    if layouts and isinstance(layouts[0], dict):
        barrel = layouts[0].get("barrel_resistance") or {}
        single_r = barrel.get("single_via_r_dc_ohm")
    sharing = summary.get("coupled_sharing_factor") or {}
    k_total = summary.get("coupled_geometry_factor_total") or {}
    out = {
        "status": data.get("status"),
        "tier": data.get("tier"),
        "n_layouts_verified": summary.get("n_verified"),
        "n_layouts_total": summary.get("n_layouts_total"),
        "single_via_r_dc_mohm_20c": None if single_r is None else float(single_r) * 1e3,
        "coupled_sharing_factor": {
            "min": sharing.get("min"),
            "max": sharing.get("max"),
            "mean": sharing.get("mean"),
            "min_coupon_id": sharing.get("min_coupon_id"),
            "max_coupon_id": sharing.get("max_coupon_id"),
        },
        "coupled_geometry_factor_total": {
            "min": k_total.get("min"),
            "max": k_total.get("max"),
            "mean": k_total.get("mean"),
        },
        "p_barrel_w_at_66p64a_rms_20c": {
            "min": p_barrel.get("min"),
            "max": p_barrel.get("max"),
            "mean": p_barrel.get("mean"),
            "min_coupon_id": p_barrel.get("min_coupon_id"),
            "max_coupon_id": p_barrel.get("max_coupon_id"),
        },
        "budget_w": loss.get("budget_w"),
        "pass_count_0p25w": loss.get("pass_count_0p25w"),
        "pass_count_0p25w_label": loss.get("pass_count_label"),
        "n_min_fixed_S_range": loss.get("n_min_fixed_S_range"),
        "best_coupon_id": ranking.get("coupled_best_coupon_id"),
        "worst_coupon_id": ranking.get("coupled_worst_coupon_id"),
    }
    return out


def _parse_pm020_evidence(data: dict[str, Any]) -> dict[str, Any]:
    groups = [
        g
        for g in (data.get("groups") or [])
        if isinstance(g, dict) and g.get("state") == "VERIFIED" and g.get("mesh") == "fine" and "R_ohm" in g
    ]
    by_hz: dict[int, list[dict[str, Any]]] = {}
    for g in groups:
        hz = g.get("hz")
        if isinstance(hz, numbers.Real) and not isinstance(hz, bool):
            by_hz.setdefault(int(hz), []).append(g)
    freq_summary: dict[str, Any] = {}
    for hz in sorted(by_hz):
        entries = by_hz[hz]
        r_mohm = [float(g["R_ohm"]) * 1e3 for g in entries]
        unbal = [float(g["unbalance"]) for g in entries if _is_real(g.get("unbalance"))]
        sharing = [float(g["sharing"]) for g in entries if _is_real(g.get("sharing"))]
        jmax = [float(g["surface_grid_j_rms_max_a_m2"]) * 1e-6 for g in entries if _is_real(g.get("surface_grid_j_rms_max_a_m2"))]
        ind = [float(g["L_H"]) * 1e9 for g in entries if _is_real(g.get("L_H"))]
        freq_summary[str(hz)] = {
            "n_cases": len(entries),
            "r_mohm": _range(r_mohm),
            "unbalance": _range(unbal),
            "sharing_factor": _range(sharing),
            "j_surface_grid_max_a_mm2": _range(jmax),
            "loop_inductance_nh": _range(ind),
            "variants": sorted({str(g.get("variant")) for g in entries}),
            "layouts": sorted({str(g.get("layout")) for g in entries}),
        }
    # Cross-scale context only: analytic barrel-only 2-via parallel reference at 20 C.
    barrel_single_mohm = (1.0 / 58.0e6) * 1.6e-3 / (math.pi * 25e-6 * (0.3e-3 + 25e-6)) * 1e3
    barrel_two_parallel_mohm = barrel_single_mohm / 2.0
    r400 = (freq_summary.get("400000") or {}).get("r_mohm")
    context = {
        "note": "Analytic barrel-only reference uses 0.3 mm finished / 25 um plating / 1.6 mm / 58 MS/m at 20 degC; "
        "the PM020 loop also includes 12x3 mm foils, spreading and terminals, so loop R is NOT a barrel measurement.",
        "barrel_single_mohm_at_20c": barrel_single_mohm,
        "two_parallel_barrels_mohm_at_20c": barrel_two_parallel_mohm,
    }
    if r400:
        context["two_barrel_share_of_400k_loop_pct"] = {
            "min": 100.0 * barrel_two_parallel_mohm / r400["max"],
            "max": 100.0 * barrel_two_parallel_mohm / r400["min"],
        }
    return {
        "status": "VERIFIED_FINE_GROUPS",
        "tier": "L3_AEDT_3D_AC_MAGNETIC_AND_DC_CONDUCTION_COUPON",
        "report_id": data.get("id"),
        "generated_utc": data.get("generated_utc"),
        "hardware": data.get("hardware"),
        "n_fine_verified_groups": len(groups),
        "frequencies_hz": sorted(by_hz),
        "by_frequency": freq_summary,
        "l4_real_count": data.get("L4_count"),
        "cross_scale_context": context,
    }


def _maxwell_r_ac_mohm(case: dict[str, Any]) -> float | None:
    for result in case.get("results") or []:
        if isinstance(result, dict) and _is_real(result.get("r_ac_equivalent_ohm")):
            return float(result["r_ac_equivalent_ohm"]) * 1e3
    return None


def _parse_maxwell_evidence(data: dict[str, Any], *, lowfreq: bool) -> dict[str, Any]:
    solved: dict[str, float | None] = {}
    for case in data.get("cases") or []:
        if isinstance(case, dict) and case.get("solved"):
            solved[str(case.get("case_id"))] = _maxwell_r_ac_mohm(case)
    geometry = data.get("geometry") or {}
    out: dict[str, Any] = {
        "status": data.get("status"),
        "tier": data.get("source_tier"),
        "status_qualifier": data.get("status_qualifier"),
        "solved_r_ac_mohm_by_case": solved,
        "r_dc_naive_reference_mohm": None,
        "model_scope": geometry.get("model_scope"),
        "geometry_note": geometry.get("description"),
    }
    for case in data.get("cases") or []:
        if isinstance(case, dict) and _is_real(case.get("r_dc_naive_reference_ohm")):
            out["r_dc_naive_reference_mohm"] = float(case["r_dc_naive_reference_ohm"]) * 1e3
            break
    if not lowfreq:
        out["r_ac_400k_fine_mohm"] = solved.get("400k_fine")
        out["r_ac_100k_fine_mohm"] = solved.get("100k_fine")
        out["r_ac_400k_coarse_mohm"] = solved.get("400k_coarse")
        out["caveat"] = "Simplified two-layer copper strip + two via barrels coupon; no pads/antipads/core; R_dc_naive_reference is NOT a certified DC anchor."
    else:
        out["r_ac_100hz_coarse_mohm"] = solved.get("100hz_coarse")
        out["r_ac_1khz_coarse_mohm"] = solved.get("1khz_coarse_optional")
        out["is_certified_rdc"] = data.get("is_certified_rdc")
        out["caveat"] = "Low-frequency EddyCurrent quasi-DC anchor on coarse mesh; not DC Conduction and not a certified R_dc."
    return out


def load_existing_evidence(
    base_dir: str | Path | None = None,
    paths: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Read-only summary of existing repository via evidence (never raises for missing files)."""
    root = Path(base_dir) if base_dir is not None else PROJECT_ROOT
    rel_paths = dict(EVIDENCE_REL_PATHS)
    if isinstance(paths, dict):
        rel_paths.update({str(k): str(v) for k, v in paths.items()})
    warnings: list[str] = []
    entries: dict[str, dict[str, Any]] = {}
    tiers = {
        "n20_coupled_full": "L2_FEMM_2D_DC_COUPLED_RESEARCH",
        "pm020_dual_via": "L3_AEDT_3D_TWO_VIA_COUPON",
        "maxwell_via3d_v016": "L3_MAXWELL_3D_AC_COUPON",
        "maxwell_via3d_lowfreq_v017": "L3_MAXWELL_3D_LOWFREQ_ANCHOR",
    }
    for evidence_id, rel in rel_paths.items():
        entry: dict[str, Any] = {
            "id": evidence_id,
            "available": False,
            "path": rel,
            "tier": tiers.get(evidence_id),
            "status": None,
            "scope": None,
            "summary": {},
            "caveats": [],
            "direct_use_as_design_model": False,
        }
        full = root / rel
        try:
            if not full.is_file():
                raise FileNotFoundError(f"file not found: {rel}")
            data = json.loads(full.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("evidence JSON root is not an object")
            entry["sha256"] = _sha256_file(full)
            if evidence_id == "n20_coupled_full":
                entry["summary"] = _parse_n20_evidence(data)
                entry["status"] = data.get("status")
                entry["tier"] = data.get("tier") or entry["tier"]
                entry["scope"] = data.get("scope")
                entry["caveats"] = [
                    "L2 FEMM 2-D DC 0 Hz planar sheet only with lumped analytical barrel resistance; no AC/skin/proximity, no 3-D barrel, no thermal feedback.",
                    "N=20 layout-scan coupon (0.3 mm finished / 25 um / 1.6 mm); 66.64 A RMS is a teaching assumption, not DC output current.",
                    "Coupled sharing factor / barrel losses are specific to that coupon; not directly transferable to other via counts/geometries.",
                    "Layout-scan samples are engineering studies only and must never enter model training/evaluation splits.",
                ]
            elif evidence_id == "pm020_dual_via":
                entry["summary"] = _parse_pm020_evidence(data)
                entry["status"] = entry["summary"].get("status")
                entry["scope"] = (
                    "AEDT 3-D two-via double-layer coupon (12x3 mm foils, 35 um copper, 0.3 mm finished via, 25 um plating, "
                    "1.6 mm, 58 MS/m, 20 degC), bare/landed x axial/transverse, 0/100/100k/400k Hz, fine mesh."
                )
                entry["caveats"] = [
                    "Coupon includes long foils and terminals; loop R is NOT a via-barrel-only resistance.",
                    "Two-via coupon only; not a transformer winding, no core/thermal/insulation qualification.",
                    "J surface-grid peaks are sampling-grid dependent and several cells fail mesh-convergence J checks (see source report).",
                    "No physical measurement (L4 real count = 0 in source report); hardware NOT_RELEASED.",
                ]
            elif evidence_id == "maxwell_via3d_v016":
                entry["summary"] = _parse_maxwell_evidence(data, lowfreq=False)
                entry["status"] = data.get("status")
                entry["scope"] = "Simplified two-layer copper strip + two via barrel coupon (no pads/antipads/core); 100/400 kHz AC Magnetic."
                entry["caveats"] = [
                    "Simplified coupon without pads/antipads/core; not a transformer.",
                    "R_dc_naive_reference is a naive hand reference, not a certified DC Conduction result.",
                ]
            elif evidence_id == "maxwell_via3d_lowfreq_v017":
                entry["summary"] = _parse_maxwell_evidence(data, lowfreq=True)
                entry["status"] = data.get("status")
                entry["scope"] = "Same two-via coupon as v016; 100 Hz / 1 kHz low-frequency quasi-DC EddyCurrent anchor."
                entry["caveats"] = [
                    "Single coarse mesh, quasi-DC EddyCurrent; not DC Conduction and not certified R_dc.",
                    "Historical read-only evidence; not used for design calibration.",
                ]
            else:
                entry["summary"] = {"top_level_keys": sorted(data.keys())[:30]}
                entry["status"] = data.get("status")
                entry["scope"] = "generic existing evidence JSON (summary keys only)"
            entry["available"] = True
        except Exception as exc:  # noqa: BLE001 - missing/unreadable evidence must never break design
            entry["error"] = f"{type(exc).__name__}: {exc}"
            warnings.append(f"已有证据 {evidence_id} 不可用，已跳过（{rel}）：{type(exc).__name__}: {exc}")
        entries[evidence_id] = entry
    available_ids = [k for k, v in entries.items() if v.get("available")]
    unavailable_ids = [k for k, v in entries.items() if not v.get("available")]
    if not entries:
        status = "UNAVAILABLE"
    elif not unavailable_ids:
        status = "AVAILABLE"
    elif available_ids:
        status = "AVAILABLE_PARTIAL"
    else:
        status = "UNAVAILABLE"
    return {
        "status": status,
        "scope_note": _SCOPE_NOTE,
        "base_dir": str(base_dir) if base_dir is not None else "<repository_root>",
        "sources": entries,
        "available_ids": available_ids,
        "unavailable_ids": unavailable_ids,
        "warnings": _dedupe(warnings),
        "read_only": True,
    }


def _evidence_from_options(options: dict[str, Any]) -> dict[str, Any]:
    include_raw = options.get("include_evidence", True)
    if include_raw is False:
        return {
            "status": "SKIPPED",
            "scope_note": _SCOPE_NOTE,
            "base_dir": None,
            "sources": {},
            "available_ids": [],
            "unavailable_ids": list(EVIDENCE_REL_PATHS),
            "warnings": [],
            "read_only": True,
            "note": "include_evidence=False; existing evidence not loaded.",
        }
    root = options.get("evidence_root")
    paths = options.get("evidence_paths") if isinstance(options.get("evidence_paths"), dict) else None
    return load_existing_evidence(root, paths)


# ---------------------------------------------------------------------------
# Geometry / array helpers
# ---------------------------------------------------------------------------


def _factor_pair_most_square(count: int) -> tuple[int, int]:
    pairs = [(rows, count // rows) for rows in range(1, count + 1) if count % rows == 0]
    return min(pairs, key=lambda rc: (max(rc) / min(rc), rc[0] + rc[1], abs(rc[0] - rc[1]), rc[0]))


def _generate_centers(
    arrangement: str,
    count: int,
    pitch_x_m: float,
    pitch_y_m: float,
) -> tuple[list[tuple[float, float]], dict[str, Any]]:
    """Deterministic center positions (rows along y, cols along x; arc chord = pitch)."""
    if count < 1:
        raise ValueError("count must be >= 1")
    if not (pitch_x_m > 0 and pitch_y_m > 0 and math.isfinite(pitch_x_m) and math.isfinite(pitch_y_m)):
        raise ValueError("pitch must be positive and finite")
    meta: dict[str, Any] = {"arrangement": arrangement}
    if arrangement in ("rect", "staggered"):
        rows, cols = _factor_pair_most_square(count)
        centers: list[tuple[float, float]] = []
        for r in range(rows):
            for c in range(cols):
                x = c * pitch_x_m + (0.5 * pitch_x_m if (arrangement == "staggered" and r % 2 == 1) else 0.0)
                y = r * pitch_y_m
                centers.append((x, y))
        meta.update({"rows": rows, "cols": cols})
        return centers, meta
    if arrangement == "arc":
        if count < 2:
            raise ValueError("arc arrangement requires count >= 2")
        if count == 2:
            radius = pitch_x_m / 2.0
        else:
            radius = pitch_x_m / (2.0 * math.sin(math.pi / count))
        centers = []
        for k in range(count):
            angle = 2.0 * math.pi * k / count
            centers.append((radius * math.cos(angle), radius * math.sin(angle)))
        meta.update({"rows": 1, "cols": count, "arc_radius_m": radius})
        return centers, meta
    if arrangement in ("concentrated", "distributed"):
        rows = int(math.ceil(math.sqrt(count)))
        cols = int(math.ceil(count / rows))
        factor = DISTRIBUTED_SPACING_FACTOR if arrangement == "distributed" else 1.0
        sx = pitch_x_m * factor
        sy = pitch_y_m * factor
        centers = []
        for idx in range(count):
            r = idx // cols
            c = idx % cols
            centers.append((c * sx, r * sy))
        meta.update({"rows": rows, "cols": cols, "spacing_factor": factor})
        return centers, meta
    raise ValueError(f"unsupported arrangement {arrangement!r}")


def _layout_metrics(
    centers: list[tuple[float, float]],
    finished_diameter_m: float,
    pad_diameter_m: float,
    antipad_diameter_m: float | None,
    *,
    min_hole_to_hole_m: float,
    min_pad_to_pad_m: float,
    min_antipad_web_m: float,
) -> dict[str, Any]:
    """Pure-math mirror of geometry.via_array checks + bbox (fast path)."""
    violations: list[dict[str, Any]] = []
    if pad_diameter_m < finished_diameter_m - 1e-15:
        violations.append({"rule": "pad_lt_hole"})
    if antipad_diameter_m is not None and antipad_diameter_m < pad_diameter_m - 1e-15:
        violations.append({"rule": "antipad_lt_pad"})
    n = len(centers)
    for i in range(n):
        xi, yi = centers[i]
        for j in range(i + 1, n):
            xj, yj = centers[j]
            dist = math.hypot(xi - xj, yi - yj)
            if dist - finished_diameter_m < min_hole_to_hole_m - 1e-15:
                violations.append({"rule": "hole_to_hole", "distance_m": dist})
            if dist - pad_diameter_m < min_pad_to_pad_m - 1e-15:
                violations.append({"rule": "pad_to_pad", "distance_m": dist})
            if antipad_diameter_m is not None and dist - antipad_diameter_m < min_antipad_web_m - 1e-15:
                violations.append({"rule": "antipad_web", "distance_m": dist})
    rules = sorted({v["rule"] for v in violations})
    xs = [c[0] for c in centers]
    ys = [c[1] for c in centers]
    env_d = antipad_diameter_m if antipad_diameter_m is not None else pad_diameter_m
    extra = env_d / 2.0
    bbox = {
        "x_min_m": min(xs) - extra,
        "x_max_m": max(xs) + extra,
        "y_min_m": min(ys) - extra,
        "y_max_m": max(ys) + extra,
    }
    width = bbox["x_max_m"] - bbox["x_min_m"]
    height = bbox["y_max_m"] - bbox["y_min_m"]
    return {
        "violations": violations,
        "violation_count": len(violations),
        "violation_rules": rules,
        "drc_ok": len(violations) == 0,
        "bbox_m": bbox,
        "envelope_diameter_m": env_d,
        "area_m2": width * height,
        "width_m": width,
        "height_m": height,
        "min_center_spacing_m": _min_spacing(centers),
    }


def _min_spacing(centers: list[tuple[float, float]]) -> float | None:
    if len(centers) < 2:
        return None
    best = math.inf
    for i in range(len(centers)):
        for j in range(i + 1, len(centers)):
            d = math.hypot(centers[i][0] - centers[j][0], centers[i][1] - centers[j][1])
            if d < best:
                best = d
    return best if math.isfinite(best) else None


def _existing_geometry_reference(
    centers: list[tuple[float, float]],
    finished_diameter_m: float,
    plating_m: float,
    length_for_spec_m: float,
    pad_diameter_m: float,
    antipad_diameter_m: float | None,
    connected_layers: tuple[int, ...] | None,
    *,
    min_hole_to_hole_m: float,
    min_pad_to_pad_m: float,
    min_antipad_web_m: float,
) -> dict[str, Any]:
    """Cross-check fast layout metrics against geometry.via_array (reuse, not duplicate)."""
    layer_names = [f"L{idx}" for idx in (connected_layers or (1,))]
    vias = [
        ViaSpec(
            via_id=f"ARR-{idx + 1}",
            net="VIA_GROUP",
            x_m=float(x),
            y_m=float(y),
            finished_diameter_m=float(finished_diameter_m),
            plating_thickness_m=float(plating_m),
            barrel_length_m=float(max(length_for_spec_m, 1e-9)),
            pad_diameter_m=float(pad_diameter_m),
            antipad_diameter_m=None if antipad_diameter_m is None else float(antipad_diameter_m),
            connected_layers=layer_names,
            row=0,
            col=idx,
        )
        for idx, (x, y) in enumerate(centers)
    ]
    violations = check_via_layout(
        vias,
        min_hole_to_hole_m=min_hole_to_hole_m,
        min_pad_to_pad_m=min_pad_to_pad_m,
        min_antipad_web_m=min_antipad_web_m if antipad_diameter_m is not None else None,
    )
    bbox = array_bounding_box(vias, include_diameter="antipad" if antipad_diameter_m is not None else "pad")
    area = (bbox["x_max_m"] - bbox["x_min_m"]) * (bbox["y_max_m"] - bbox["y_min_m"])
    return {
        "module": "planarmag.geometry.via_array",
        "violation_count": len(violations),
        "violation_rules": sorted({str(v.get("rule")) for v in violations}),
        "area_m2": area,
        "bbox_m": bbox,
    }


# ---------------------------------------------------------------------------
# Physics / score helpers
# ---------------------------------------------------------------------------


def _skin_factor_slab(u: float) -> float:
    """One-sided slab skin factor F = u*(sinh 2u + sin 2u)/(cosh 2u - cos 2u)."""
    if not (u >= 0.0 and math.isfinite(u)):
        raise ValueError("u must be finite and >= 0")
    if u == 0.0:
        return 1.0
    if u < 1e-3:
        u2 = u * u
        return 1.0 + (4.0 / 45.0) * u2 * u2
    if u > 50.0:
        return u
    return u * (math.sinh(2.0 * u) + math.sin(2.0 * u)) / (math.cosh(2.0 * u) - math.cos(2.0 * u))


def _check_span(
    via_type: str,
    span: tuple[int, int] | None,
    n_layers: int | None,
) -> tuple[bool, list[str], list[str]]:
    reasons: list[str] = []
    notes: list[str] = []
    if span is None:
        if via_type == "through":
            notes.append("layer_span_unspecified")
            return True, reasons, notes
        reasons.append("layer_span_missing")
        return False, reasons, notes
    a, b = span
    if a < 1 or b < a:
        reasons.append("layer_index_invalid")
        return False, reasons, notes
    if n_layers is None:
        if via_type == "through":
            notes.append("layer_count_unknown")
            return True, reasons, notes
        reasons.append("layer_count_unknown_for_blind_or_buried")
        return False, reasons, notes
    if b > n_layers:
        reasons.append("layer_index_out_of_range")
        return False, reasons, notes
    if via_type == "through":
        if a == b and n_layers > 1:
            notes.append("same_layer_no_layer_transition")
        if not (a == 1 and b == n_layers):
            notes.append("through_spans_full_board_connected_layers_subset")
        return True, reasons, notes
    if a == b:
        reasons.append("same_layer_span_invalid_for_blind_or_buried")
        return False, reasons, notes
    if via_type == "blind":
        if n_layers < 3:
            reasons.append("blind_requires_at_least_3_layers")
        elif not ((a == 1 and 2 <= b <= n_layers - 1) or (b == n_layers and 2 <= a <= n_layers - 1)):
            reasons.append("blind_must_connect_outer_layer_to_inner_layer")
        return len(reasons) == 0, reasons, notes
    if via_type == "buried":
        if n_layers < 4:
            reasons.append("buried_requires_at_least_4_layers")
        elif not (2 <= a < b <= n_layers - 1):
            reasons.append("buried_must_connect_inner_layers_only")
        return len(reasons) == 0, reasons, notes
    reasons.append("unknown_via_type")
    return False, reasons, notes


def _resolve_length(
    spec: dict[str, Any],
    ctx: dict[str, Any],
) -> tuple[float | None, str, list[str]]:
    via_type = spec["type"]
    span = spec.get("span")
    notes: list[str] = []
    if via_type == "through":
        length = ctx.get("board_thickness_m")
        if length is not None:
            return float(length), str(ctx.get("board_thickness_source") or "board_thickness"), notes
        explicit = spec.get("explicit_length_m")
        if explicit is not None:
            return float(explicit), "explicit_length_m", notes
        return None, "unavailable", notes
    explicit = spec.get("explicit_length_m")
    layer_z = ctx.get("layer_z_m")
    if span is not None and isinstance(layer_z, list) and len(layer_z) >= span[1]:
        length = abs(float(layer_z[span[1] - 1]) - float(layer_z[span[0] - 1]))
        if length > 0 and math.isfinite(length):
            return length, "explicit_stackup_z_m", notes
    if explicit is not None and float(explicit) > 0:
        return float(explicit), "explicit_span_length_m", notes
    n_layers = ctx.get("n_layers")
    thickness = ctx.get("board_thickness_m")
    if span is not None and n_layers and thickness and span[1] > span[0] and n_layers > 1:
        length = float(thickness) * (span[1] - span[0]) / (n_layers - 1)
        notes.append("uniform_stackup_assumption")
        return length, "uniform_stackup_assumption", notes
    return None, "unavailable", notes


def _resolve_sharing(
    ctx: dict[str, Any],
    count: int,
    via_topology: str,
    source: str,
) -> dict[str, Any]:
    mode = ctx.get("sharing_mode", "none")
    S_used = 1.0
    peak_factor: float | None = None
    peak_is_estimate = True
    status = "IDEAL_EQUAL_SHARING_ASSUMED_UNVERIFIED"
    range_pair: list[float | None] = [1.0, None]
    input_factor = ctx.get("sharing_factor")
    currents = ctx.get("sharing_currents")
    currents_S = ctx.get("sharing_S_from_currents")
    currents_peak = ctx.get("sharing_peak_factor_from_currents")
    note = ""
    if via_topology == "series":
        status = "NOT_APPLICABLE_SERIES_VIAS"
        S_used = 1.0
        peak_factor = 1.0
        peak_is_estimate = False
        note = "串联孔（via_topology=series）每孔通过同一支路电流，组内不均流系数不适用；R_eq_group = N * R_dc。"
        if mode == "factor" and input_factor is not None:
            range_pair = [float(input_factor), float(input_factor)]
        elif mode == "currents" and currents_S is not None:
            range_pair = [currents_S, currents_S]
        return {
            "mode": mode,
            "status": status,
            "sharing_factor_input": input_factor if mode == "factor" else None,
            "sharing_factor_used_for_resistance": 1.0,
            "sharing_factor_range": range_pair,
            "currents_input_count": len(currents) if currents is not None else None,
            "peer_to_mean_factor": 1.0,
            "peak_to_mean_factor": peak_factor,
            "peak_is_estimate": peak_is_estimate,
            "source": "series_vias_common_branch_current",
            "is_measured": False,
            "is_unverified": False,
            "note": note,
        }
    if mode == "currents" and currents_S is not None:
        S_used = float(currents_S)
        peak_factor = float(currents_peak) if currents_peak is not None else None
        same_count = len(currents) == count if currents is not None else False
        exact_layout = source == "project_baseline" and same_count
        status = "EXPLICIT_CURRENTS_INPUT"
        range_pair = [S_used, S_used]
        peak_is_estimate = not exact_layout
        note = (
            "S 与最大/平均孔流由调用方提供的各孔电流列表计算（显式输入，不是本模块实测）；"
            + ("与当前候选数量一致，峰值取列表最大值。" if same_count else "列表长度与当前候选数量不同，按参考布局形状近似外推峰值。")
        )
    elif mode == "factor" and input_factor is not None:
        S_used = float(input_factor)
        peak_factor = S_used
        status = "EXPLICIT_SHARING_FACTOR_INPUT"
        range_pair = [S_used, S_used]
        peak_is_estimate = True
        note = "S 为调用方显式输入；无各孔电流列表时以 S×I_mean 估算峰值（真实峰值/均值 >= S，属近似筛选）。"
    else:
        S_used = 1.0
        peak_factor = None
        status = "IDEAL_EQUAL_SHARING_ASSUMED_UNVERIFIED"
        range_pair = [1.0, None]
        peak_is_estimate = True
        note = "未提供 sharing_factor 或各孔电流：按理想均流 S=1 计算下界（UNVERIFIED），范围 [1.0, 未定]，不表示均流收敛或实测。"
    return {
        "mode": mode,
        "status": status,
        "sharing_factor_input": input_factor if mode == "factor" else None,
        "sharing_factor_used_for_resistance": S_used,
        "sharing_factor_range": range_pair,
        "currents_input_count": len(currents) if currents is not None else None,
        "peak_to_mean_factor": peak_factor,
        "peak_is_estimate": peak_is_estimate,
        "source": ctx.get("sharing_source") if mode != "none" else "ideal_assumption_unverified",
        "is_measured": False,
        "is_unverified": status == "IDEAL_EQUAL_SHARING_ASSUMED_UNVERIFIED",
        "note": note,
    }


def _evaluate_ac(
    ctx: dict[str, Any],
    plating_m: float,
    r_dc_single_ohm: float | None,
    r_total_ohm: float | None,
    loss_dc_w: float | None,
) -> dict[str, Any]:
    caveats = [
        "仅孔壁单侧平板趋肤 L0 近似；未计邻近效应、孔口/焊盘/铜箔/平面扩散与 3-D 效应。",
        "整体回路 AC 增量还包含铜箔/端接（例如 PM020 双孔 coupon 400 kHz 相对 0 Hz 约 +4~6%），不能由本孔壁因子单独外推。",
        "谐波频谱损耗未逐频计算；若提供谐波列表仅作元数据记录。",
    ]
    freq = ctx.get("frequency_hz")
    rho = ctx.get("rho_ohm_m")
    plating = plating_m
    if freq is None:
        return {
            "status": "UNVERIFIED_NO_FREQUENCY",
            "frequency_hz": None,
            "rho_ohm_m": rho,
            "skin_depth_m": None,
            "skin_depth_um": None,
            "thickness_over_delta": None,
            "skin_factor": None,
            "proximity_factor": None,
            "proximity_source": "not_modelled",
            "total_ac_factor": None,
            "r_ac_single_ohm": None,
            "r_ac_single_mohm": None,
            "r_ac_group_effective_ohm": None,
            "r_ac_group_effective_mohm": None,
            "loss_ac_total_w": None,
            "extra_loss_vs_dc_w": None,
            "model": "none (frequency missing; DC resistance is NOT reported as AC)",
            "caveats": caveats,
        }
    try:
        delta = skin_depth(float(freq), float(rho))
        u = float(plating) / delta
        f_skin = _skin_factor_slab(u)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "UNVERIFIED_SKIN_MODEL_ERROR",
            "frequency_hz": float(freq),
            "rho_ohm_m": rho,
            "skin_depth_m": None,
            "skin_depth_um": None,
            "thickness_over_delta": None,
            "skin_factor": None,
            "proximity_factor": None,
            "proximity_source": "not_modelled",
            "total_ac_factor": None,
            "r_ac_single_ohm": None,
            "r_ac_single_mohm": None,
            "r_ac_group_effective_ohm": None,
            "r_ac_group_effective_mohm": None,
            "loss_ac_total_w": None,
            "extra_loss_vs_dc_w": None,
            "model": "unverified due to skin model error",
            "error": f"{type(exc).__name__}: {exc}",
            "caveats": caveats,
        }
    prox_input = ctx.get("proximity_factor")
    prox = float(prox_input) if prox_input is not None else 1.0
    prox_source = "explicit_input" if prox_input is not None else "not_modelled_default_1.0"
    total_factor = f_skin * prox
    r_ac_single = None if r_dc_single_ohm is None else r_dc_single_ohm * total_factor
    r_ac_total = None if r_total_ohm is None else r_total_ohm * total_factor
    loss_ac = None if (r_ac_total is None or ctx.get("current_total_a") is None) else r_ac_total * ctx["current_total_a"] ** 2
    extra = None if (loss_ac is None or loss_dc_w is None) else loss_ac - loss_dc_w
    return {
        "status": "APPROX_L0_WALL_SKIN_ONLY" if prox_input is None else "APPROX_L0_WALL_SKIN_PLUS_EXPLICIT_PROXIMITY",
        "frequency_hz": float(freq),
        "rho_ohm_m": float(rho),
        "skin_depth_m": delta,
        "skin_depth_um": delta * 1e6,
        "thickness_over_delta": u,
        "skin_factor": f_skin,
        "proximity_factor": prox,
        "proximity_source": prox_source,
        "total_ac_factor": total_factor,
        "r_ac_single_ohm": r_ac_single,
        "r_ac_single_mohm": None if r_ac_single is None else r_ac_single * 1e3,
        "r_ac_group_effective_ohm": r_ac_total,
        "r_ac_group_effective_mohm": None if r_ac_total is None else r_ac_total * 1e3,
        "loss_ac_total_w": loss_ac,
        "extra_loss_vs_dc_w": extra,
        "model": "F_skin = u*(sinh 2u + sin 2u)/(cosh 2u - cos 2u), u = t/delta; R_ac = F_skin * proximity_factor * R_dc",
        "caveats": caveats,
    }


def _evaluate_spreading(
    ctx: dict[str, Any],
    pad_m: float,
    finished_d: float,
    plating_m: float,
    rho: float,
    topology_coeff: float,
    r_total_barrel: float | None,
    current_total: float | None,
) -> dict[str, Any]:
    foil_t = ctx.get("foil_thickness_m")
    base = {
        "include_requested": bool(ctx.get("include_spreading", False)),
        "included_in_group_resistance": False,
        "foil_thickness_m": foil_t,
        "foil_thickness_source": ctx.get("foil_thickness_source"),
        "pad_diameter_m": pad_m,
        "barrel_outer_diameter_m": finished_d + 2.0 * plating_m,
        "r_spread_single_ohm": None,
        "r_spread_single_mohm": None,
        "r_spread_group_ohm": None,
        "r_spread_group_mohm": None,
        "loss_spreading_w": None,
        "r_total_with_spreading_ohm": None,
        "r_total_with_spreading_mohm": None,
        "formula": "R_spread = rho / (2*pi*t_foil) * ln(d_pad / (d + 2t))  [axisymmetric radial spreading to pad edge only]",
        "note": "可选 L0 轴对称径向扩散估算；不含平面绕流/收缩、孔口转角、反焊盘与多孔耦合。",
    }
    if foil_t is None:
        base["status"] = "UNVERIFIED_NO_FOIL_THICKNESS"
        return base
    outer = finished_d + 2.0 * plating_m
    if not (pad_m > outer * (1.0 + 1e-12)):
        base["status"] = "NOT_APPLICABLE_PAD_NOT_LARGER_THAN_BARREL"
        return base
    try:
        r_spread_single = rho / (2.0 * math.pi * float(foil_t)) * math.log(pad_m / outer)
    except Exception as exc:  # noqa: BLE001
        base["status"] = "UNVERIFIED_SPREADING_MODEL_ERROR"
        base["error"] = f"{type(exc).__name__}: {exc}"
        return base
    r_spread_group = r_spread_single * topology_coeff
    loss = None if current_total is None else r_spread_group * current_total ** 2
    total_with = None if r_total_barrel is None else r_total_barrel + r_spread_group
    base.update(
        {
            "status": "APPROX_L0_RADIAL_PAD_SPREADING",
            "included_in_group_resistance": bool(ctx.get("include_spreading", False)),
            "r_spread_single_ohm": r_spread_single,
            "r_spread_single_mohm": r_spread_single * 1e3,
            "r_spread_group_ohm": r_spread_group,
            "r_spread_group_mohm": r_spread_group * 1e3,
            "loss_spreading_w": loss,
            "r_total_with_spreading_ohm": total_with,
            "r_total_with_spreading_mohm": None if total_with is None else total_with * 1e3,
        }
    )
    return base


def _candidate_id(spec: dict[str, Any], prefix: str = "") -> str:
    span = spec.get("span")
    span_txt = f"L{span[0]}-{span[1]}" if span else "Lna"
    d_um = round(float(spec["finished_diameter_m"]) * 1e6)
    t_um = round(float(spec["plating_m"]) * 1e6)
    pitch = spec.get("pitch_x_m")
    pitch_txt = f"p{round(float(pitch) * 1e6)}um" if pitch is not None else "pna"
    loc = spec.get("location", {}).get("kind", "unspecified")
    if loc == "coordinates":
        coords = spec.get("location", {}).get("coords_m") or [0.0, 0.0]
        loc = f"coords{round(float(coords[0]) * 1e6)}x{round(float(coords[1]) * 1e6)}"
    topo = ""
    if spec.get("via_topology") == "series":
        topo = "-series"
    return (
        f"{prefix}via-{spec['type']}-N{spec['count']}-d{d_um}um-t{t_um}um-"
        f"{spec['arrangement']}-{pitch_txt}-{loc}-{span_txt}{topo}"
    )


def _evaluate_spec(
    spec: dict[str, Any],
    ctx: dict[str, Any],
    *,
    candidate_id: str | None = None,
    source: str = "search",
    include_existing_geometry_check: bool = False,
    include_centers: bool = False,
) -> dict[str, Any]:
    via_type = spec["type"]
    count = int(spec["count"])
    d = float(spec["finished_diameter_m"])
    t = float(spec["plating_m"])
    span: tuple[int, int] | None = spec.get("span")
    connected = spec.get("connected_layers")
    via_topology = spec.get("via_topology", "parallel")
    series_groups = int(spec.get("series_groups", 1))
    parallel_branches = int(spec.get("parallel_branches", 1))
    arrangement = spec["arrangement"]
    location = spec.get("location") or {"kind": "unspecified", "coords_m": None}
    pitch_x = spec.get("pitch_x_m")
    pitch_y = spec.get("pitch_y_m")

    warnings: list[str] = []
    # ---- pad / antipad ----
    if ctx.get("pad_explicit_m") is not None:
        pad = float(ctx["pad_explicit_m"])
        pad_source = ctx.get("pad_source") or "explicit"
    else:
        pad = d + 2.0 * PAD_RULE_M
        pad_source = "teaching_rule_default"
    if ctx.get("antipad_explicit_m") is not None:
        antipad: float | None = float(ctx["antipad_explicit_m"])
        antipad_source = ctx.get("antipad_source") or "explicit"
    else:
        antipad = d + 2.0 * ANTIPAD_RULE_M
        antipad_source = "teaching_rule_default"

    try:
        area_barrel = via_barrel_area(d, t)
    except Exception:  # noqa: BLE001
        area_barrel = None

    # ---- span / length / manufacturing ----
    span_valid, span_reasons, span_notes = _check_span(via_type, span, ctx.get("n_layers"))
    length_m, length_source, length_notes = _resolve_length(spec, ctx)
    if "uniform_stackup_assumption" in length_notes:
        warnings.append("盲/埋孔跨层长度采用均匀叠层假设（板厚按层数均分），实际叠层/介质厚度未知，制造状态 UNVERIFIED。")
    if via_type == "through":
        manufacturing_status = "THROUGH_PROCESS_NOT_DFM_VERIFIED"
    elif via_type == "blind":
        manufacturing_status = "UNVERIFIED_BLIND_VIA_PROCESS"
        warnings.append("盲孔（blind）制造工艺（激光钻/叠孔/填孔电镀/可靠性）未知，结果仅几何筛选。")
    else:
        manufacturing_status = "UNVERIFIED_BURIED_VIA_PROCESS"
        warnings.append("埋孔（buried）制造工艺（压合/激光钻/填孔电镀/可靠性）未知，结果仅几何筛选。")

    # ---- single-via DC resistance ----
    rho = float(ctx["rho_ohm_m"])
    r_single: float | None = None
    r_error: str | None = None
    if length_m is not None and length_m > 0:
        try:
            r_single = via_dc_resistance(d, t, length_m, rho)
        except Exception as exc:  # noqa: BLE001
            r_error = f"{type(exc).__name__}: {exc}"
    else:
        r_error = "effective length unavailable"

    # ---- sharing / topology ----
    sharing = _resolve_sharing(ctx, count, via_topology, source)
    S_used = float(sharing["sharing_factor_used_for_resistance"])
    I_total = ctx.get("current_total_a")
    peak_factor = sharing.get("peak_to_mean_factor")
    r_group_branch: float | None = None
    r_group_uniform: float | None = None
    r_total: float | None = None
    if r_single is not None:
        if via_topology == "parallel":
            r_group_branch = S_used * r_single / count
            r_group_uniform = r_single / count
        else:
            r_group_branch = count * r_single
            r_group_uniform = count * r_single
        r_total = series_groups * r_group_branch / parallel_branches
    topology_coeff = (
        series_groups * S_used / (parallel_branches * count)
        if via_topology == "parallel"
        else series_groups * count / parallel_branches
    )

    current_mean: float | None = None
    current_max: float | None = None
    if I_total is not None:
        if via_topology == "parallel":
            current_mean = I_total / (parallel_branches * count)
        else:
            current_mean = I_total / parallel_branches
        if peak_factor is not None:
            current_max = current_mean * float(peak_factor)
    loss_dc = None if (r_total is None or I_total is None) else r_total * I_total ** 2

    # ---- array geometry / DRC ----
    centers: list[tuple[float, float]] | None = None
    layout_meta: dict[str, Any] = {}
    array_error: str | None = None
    metrics: dict[str, Any] | None = None
    if pitch_x is not None and pitch_y is not None:
        try:
            centers, layout_meta = _generate_centers(arrangement, count, float(pitch_x), float(pitch_y))
            metrics = _layout_metrics(
                centers,
                d,
                pad,
                antipad,
                min_hole_to_hole_m=ctx["min_hole_to_hole_m"],
                min_pad_to_pad_m=ctx["min_pad_to_pad_m"],
                min_antipad_web_m=ctx["min_antipad_web_m"],
            )
        except Exception as exc:  # noqa: BLE001
            array_error = f"{type(exc).__name__}: {exc}"
            centers = None
    else:
        array_error = "pitch_missing"

    effective_area_m2 = None if metrics is None else metrics["area_m2"]
    bbox_m = None if metrics is None else metrics["bbox_m"]
    drc_violation_rules = [] if metrics is None else metrics["violation_rules"]
    drc_count = None if metrics is None else metrics["violation_count"]
    drc_status = "UNVERIFIED_NO_PITCH" if metrics is None else ("PASS" if metrics["drc_ok"] else "FAIL")

    existing_geom = None
    if include_existing_geometry_check and metrics is not None and centers is not None:
        try:
            existing_geom = _existing_geometry_reference(
                centers,
                d,
                t,
                length_m if length_m is not None else (ctx.get("board_thickness_m") or 1e-3),
                pad,
                antipad,
                connected,
                min_hole_to_hole_m=ctx["min_hole_to_hole_m"],
                min_pad_to_pad_m=ctx["min_pad_to_pad_m"],
                min_antipad_web_m=ctx["min_antipad_web_m"],
            )
            if existing_geom["violation_count"] != metrics["violation_count"] or not math.isclose(
                existing_geom["area_m2"], metrics["area_m2"], rel_tol=1e-12, abs_tol=0.0
            ):
                warnings.append("快速几何校验与 geometry.via_array 参考结果不一致，请检查阵列定义。")
        except Exception as exc:  # noqa: BLE001
            existing_geom = {"module": "planarmag.geometry.via_array", "error": f"{type(exc).__name__}: {exc}"}

    # ---- current density ----
    area_mm2 = None if area_barrel is None else area_barrel * 1e6
    j_mean = None if (current_mean is None or area_mm2 is None) else current_mean / area_mm2
    j_peak = None if (current_max is None or area_mm2 is None) else current_max / area_mm2
    j_limit = ctx.get("j_max_a_mm2")
    per_via_at_limit_mean = None if (j_limit is None or area_mm2 is None) else j_limit * area_mm2
    eps = 1e-12
    if j_limit is None:
        j_status = "UNVERIFIED_NO_J_LIMIT"
    elif j_mean is None:
        j_status = "UNVERIFIED_NO_CURRENT"
    elif j_mean > j_limit * (1.0 + eps):
        j_status = "FAIL"
    elif j_peak is not None:
        if j_peak > j_limit * (1.0 + eps):
            j_status = "FAIL"
        elif sharing.get("peak_is_estimate"):
            j_status = "PASS_ESTIMATE_FROM_SHARING_FACTOR"
        else:
            j_status = "PASS"
    else:
        j_status = "UNVERIFIED_IDEAL_SHARING_PEAK_UNKNOWN"
    j_check = {
        "status": j_status,
        "j_mean_a_mm2": j_mean,
        "j_peak_a_mm2": j_peak,
        "j_limit_a_mm2": j_limit,
        "utilization_mean": None if (j_mean is None or j_limit is None) else j_mean / j_limit,
        "utilization_peak": None if (j_peak is None or j_limit is None) else j_peak / j_limit,
        "margin_peak_a_mm2": None if (j_peak is None or j_limit is None) else j_limit - j_peak,
        "per_via_current_at_limit_mean_a": per_via_at_limit_mean,
        "peak_is_estimate": bool(sharing.get("peak_is_estimate")) if j_peak is not None else None,
        "limit_source": ctx.get("j_max_source"),
        "note": PER_VIA_CURRENT_STATEMENT,
    }

    # ---- spreading (optional) then AC ----
    r_total_barrel_only = r_total
    loss_barrel_dc = None if (r_total_barrel_only is None or I_total is None) else r_total_barrel_only * I_total ** 2
    spreading = _evaluate_spreading(ctx, pad, d, t, rho, topology_coeff, r_total_barrel_only, I_total)
    if ctx.get("include_spreading") and spreading.get("r_spread_group_ohm") is not None and r_total is not None:
        r_total = r_total + float(spreading["r_spread_group_ohm"])
        spreading["included_in_group_resistance"] = True
        spreading["r_total_with_spreading_ohm"] = r_total
        spreading["r_total_with_spreading_mohm"] = r_total * 1e3
        spreading["loss_spreading_w"] = None if I_total is None else float(spreading["r_spread_group_ohm"]) * I_total ** 2
    loss_dc = None if (r_total is None or I_total is None) else r_total * I_total ** 2
    ac = _evaluate_ac(ctx, t, r_single, r_total, loss_dc)

    # ---- aspect ratio (teaching guidance only) ----
    aspect = None if length_m is None else length_m / d
    if aspect is None:
        aspect_check = {"status": "UNVERIFIED", "value": None, "note": "有效孔长未知，无法计算深径比。"}
    elif aspect > 8.0:
        aspect_check = {
            "status": "WARN",
            "value": aspect,
            "note": "深径比 > 8 为教学提示阈值，不是通用板厂上限；需按具体工艺核定。",
        }
    else:
        aspect_check = {"status": "PASS", "value": aspect, "note": "仅教学提示（阈值 8），非 DFM 标准。"}

    # ---- risk / complexity heuristics ----
    arr_risk = ARRANGEMENT_RISK.get(arrangement, 0.55)
    loc_kind = str(location.get("kind") or "unspecified")
    loc_risk = LOCATION_RISK.get(loc_kind, 0.45)
    density = _clamp((antipad / float(pitch_x)) if pitch_x else 0.5, 0.0, 1.0)
    sharing_risk_index = round(0.5 * arr_risk + 0.3 * loc_risk + 0.2 * density, 6)
    sharing_factor_for_objective = S_used if via_topology == "parallel" else 1.0
    nonuniformity_index = round(sharing_factor_for_objective * (1.0 + sharing_risk_index), 6)
    complexity_breakdown = {
        "type_cost": TYPE_COMPLEXITY.get(via_type, 0.5),
        "count_cost": round(0.15 * min(1.0, count / 20.0), 6),
        "aspect_cost": round(0.05 * min(1.0, (aspect or 0.0) / 10.0), 6),
        "small_hole_cost": 0.05 if d < 0.25e-3 else 0.0,
        "pattern_cost": 0.05 if arrangement in ("staggered", "arc") else 0.0,
        "series_via_cost": 0.05 if via_topology == "series" else 0.0,
    }
    complexity = round(sum(complexity_breakdown.values()), 6)

    j_util = None
    if j_limit is not None and j_peak is not None:
        j_util = j_peak / j_limit
    elif j_limit is not None and j_mean is not None:
        j_util = j_mean / j_limit
    crowd_score = _clamp(
        0.40 * arr_risk
        + 0.25 * loc_risk
        + 0.15 * density
        + 0.20 * (min(1.5, j_util) if j_util is not None else 0.5),
        0.0,
        1.5,
    )
    if (j_util is not None and j_util > 1.0) or crowd_score >= 0.60:
        crowd_level = "HIGH"
    elif crowd_score >= 0.38:
        crowd_level = "MEDIUM"
    else:
        crowd_level = "LOW"
    local_crowding_risk = {
        "level": crowd_level,
        "score": round(crowd_score, 6),
        "basis": "heuristic_geometry_and_j_margin_screening_only_not_simulation",
        "factors": {
            "arrangement_risk": arr_risk,
            "location_risk": loc_risk,
            "antipad_over_pitch": round(density, 6),
            "j_utilization": None if j_util is None else round(j_util, 6),
        },
        "note": "局部电流集中风险为排序启发式（排列/位置/间距/电流密度裕量），不是场求解或实测；孔口转角/趋肤/邻近需 3-D 或实验确认。",
    }

    # ---- feasibility / rejection ----
    rejection_reasons: list[str] = []
    if not span_valid:
        rejection_reasons.extend(f"layer_span:{r}" for r in span_reasons)
    if r_single is None:
        rejection_reasons.append(f"resistance_unavailable:{r_error or 'unknown'}")
    if array_error is not None and metrics is None:
        rejection_reasons.append(f"array_geometry:{array_error}")
    if metrics is not None and not metrics["drc_ok"]:
        rejection_reasons.extend(f"drc:{rule}" for rule in drc_violation_rules)
    min_d = ctx.get("min_finished_diameter_m")
    if min_d is not None and d < float(min_d) - 1e-15:
        rejection_reasons.append("min_finished_diameter")
    max_area = ctx.get("max_area_m2")
    if max_area is not None and effective_area_m2 is not None and effective_area_m2 > float(max_area) * (1.0 + 1e-12):
        rejection_reasons.append("max_area")
    if count > int(ctx.get("max_count", TEACHING_GEOMETRY_RULES["max_vias"])):
        rejection_reasons.append("max_count")
    if j_status == "FAIL":
        rejection_reasons.append("j_current_density")
    feasible = len(rejection_reasons) == 0 and r_total is not None

    unverified_checks: list[str] = []
    if sharing["is_unverified"]:
        unverified_checks.append("current_sharing_ideal_assumed")
    if via_type in ("blind", "buried"):
        unverified_checks.append("blind_buried_process_unknown")
    if "uniform_stackup_assumption" in length_notes:
        unverified_checks.append("blind_buried_length_uniform_stackup_assumption")
    if ac["status"].startswith("UNVERIFIED"):
        unverified_checks.append("ac_loss_unverified")
    else:
        unverified_checks.append("ac_loss_l0_wall_skin_approximation_only")
    if spreading["status"].startswith("UNVERIFIED"):
        unverified_checks.append("foil_spreading_unverified")
    if j_status.startswith("UNVERIFIED"):
        unverified_checks.append("current_density_limit_unverified")
    if metrics is None:
        unverified_checks.append("array_area_unverified")

    objectives = {
        "r_group_eff_mohm": None if r_total is None else r_total * 1e3,
        "effective_area_mm2": None if effective_area_m2 is None else effective_area_m2 * 1e6,
        "nonuniformity_index": nonuniformity_index,
        "manufacturing_complexity": complexity,
    }

    cid = candidate_id or _candidate_id(spec)
    cand: dict[str, Any] = {
        "candidate_id": cid,
        "source": source,
        "type": via_type,
        "count": count,
        "layers": spec.get("layers_label"),
        "layer_span": list(span) if span else None,
        "connected_layers": list(connected) if connected else None,
        "span_valid": span_valid,
        "span_notes": span_notes,
        "effective_length_m": length_m,
        "effective_length_mm": None if length_m is None else length_m * 1e3,
        "length_source": length_source,
        "manufacturing_status": manufacturing_status,
        "finished_diameter_m": d,
        "finished_diameter_mm": d * 1e3,
        "finished_diameter_source": spec.get("finished_diameter_source"),
        "drill_diameter_m": spec.get("drill_diameter_m"),
        "drill_diameter_mm": None if spec.get("drill_diameter_m") is None else float(spec["drill_diameter_m"]) * 1e3,
        "plating_m": t,
        "plating_um": t * 1e6,
        "pad_diameter_m": pad,
        "pad_diameter_mm": pad * 1e3,
        "pad_source": pad_source,
        "antipad_diameter_m": antipad,
        "antipad_diameter_mm": None if antipad is None else antipad * 1e3,
        "antipad_source": antipad_source,
        "pitch_x_m": pitch_x,
        "pitch_y_m": pitch_y,
        "pitch_mm": None if pitch_x is None else float(pitch_x) * 1e3,
        "arrangement": arrangement,
        "layout": layout_meta if metrics is not None else None,
        "location": location,
        "role": spec.get("role") or ctx.get("role"),
        "via_topology": via_topology,
        "series_groups": series_groups,
        "parallel_branches": parallel_branches,
        "temperature_c": ctx["temperature_c"],
        "temperature_source": ctx["temperature_source"],
        "rho20_ohm_m": ctx["rho20_ohm_m"],
        "alpha_per_k": ctx["alpha_per_k"],
        "rho_ohm_m": rho,
        "sigma_s_m": ctx.get("sigma_s_m"),
        "barrel_area_m2": area_barrel,
        "barrel_area_mm2": area_mm2,
        "r_dc_single_ohm": r_single,
        "r_dc_single_mohm": None if r_single is None else r_single * 1e3,
        "r_group_branch_ohm": r_group_branch,
        "r_group_uniform_ohm": r_group_uniform,
        "r_group_barrel_only_ohm": r_total_barrel_only,
        "r_group_barrel_only_mohm": None if r_total_barrel_only is None else r_total_barrel_only * 1e3,
        "r_group_effective_ohm": r_total,
        "r_group_effective_mohm": None if r_total is None else r_total * 1e3,
        "current_total_a": I_total,
        "current_source": ctx.get("current_source"),
        "current_per_via_mean_a": current_mean,
        "current_per_via_max_a": current_max,
        "current_per_via_max_is_estimate": bool(sharing.get("peak_is_estimate")) if current_max is not None else None,
        "loss_barrel_dc_w": loss_barrel_dc,
        "loss_total_dc_w": loss_dc,
        "effective_area_m2": effective_area_m2,
        "effective_area_mm2": None if effective_area_m2 is None else effective_area_m2 * 1e6,
        "bbox_m": bbox_m,
        "width_mm": None if metrics is None else metrics["width_m"] * 1e3,
        "height_mm": None if metrics is None else metrics["height_m"] * 1e3,
        "envelope_diameter_m": None if metrics is None else metrics["envelope_diameter_m"],
        "min_center_spacing_m": None if metrics is None else metrics["min_center_spacing_m"],
        "copper_volume_group_m3": None if (area_barrel is None or length_m is None) else count * area_barrel * length_m,
        "copper_volume_group_mm3": None
        if (area_barrel is None or length_m is None)
        else count * area_barrel * length_m * 1e9,
        "copper_volume_network_m3": None
        if (area_barrel is None or length_m is None)
        else count * series_groups * parallel_branches * area_barrel * length_m,
        "sharing": sharing,
        "current_density": j_check,
        "j_mean_a_mm2": j_mean,
        "j_peak_est_a_mm2": j_peak,
        "j_limit_a_mm2": j_limit,
        "ac": ac,
        "spreading": spreading,
        "sharing_risk_index": sharing_risk_index,
        "nonuniformity_index": nonuniformity_index,
        "local_crowding_risk": local_crowding_risk,
        "manufacturing_complexity": complexity,
        "complexity_breakdown": complexity_breakdown,
        "aspect_ratio": aspect,
        "checks": {
            "layer_span": {"status": "PASS" if span_valid else "FAIL", "reasons": span_reasons, "notes": span_notes},
            "drc": {
                "status": drc_status,
                "violation_count": drc_count,
                "violation_rules": drc_violation_rules,
                "rules_source": ctx.get("drc_rules_source"),
                "note": "几何 DRC 仅检查孔径/焊盘/反焊盘间距，不是板厂 DFM 或绝缘认证。",
            },
            "current_density": j_check,
            "aspect_ratio": aspect_check,
            "manufacturing_process": {
                "status": "UNVERIFIED" if via_type in ("blind", "buried") else "WARN",
                "detail": manufacturing_status,
                "note": "盲/埋孔工艺未知（UNVERIFIED）；通孔工艺同样未经板厂 DFM 确认。",
            },
        },
        "existing_geometry_check": existing_geom,
        "feasible": feasible,
        "rejection_reasons": rejection_reasons,
        "unverified_checks": unverified_checks,
        "warnings": _dedupe(warnings),
        "objectives": objectives,
        "weighted_score": None,
        "score_breakdown": None,
        "is_pareto": False,
    }
    if include_centers and centers is not None:
        cand["centers_m"] = [[float(x), float(y)] for x, y in centers]
    return cand


# ---------------------------------------------------------------------------
# Input normalization
# ---------------------------------------------------------------------------


def _prepare_context(project: Any, options: Any) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    assumptions: list[str] = []

    if options is None:
        options = {}
    if not isinstance(options, dict):
        return {"errors": [f"options 必须为字典对象，得到 {type(options).__name__}"], "warnings": [], "assumptions": []}
    if project is None:
        return {"errors": ["缺少必填输入 project（必须为包含 vias 的字典）"], "warnings": [], "assumptions": []}
    if not isinstance(project, dict):
        return {"errors": [f"project 必须为字典对象，得到 {type(project).__name__}"], "warnings": [], "assumptions": []}
    # tolerate {"project": {...}} wrapper from HTTP layer
    if isinstance(project.get("project"), dict) and "vias" not in project and not any(
        k in project for k in ("id", "topology", "frequency_hz", "constraints")
    ):
        project = project["project"]

    vias_raw = project.get("vias")
    if vias_raw is None:
        vias: dict[str, Any] = {}
    elif not isinstance(vias_raw, dict):
        return {"errors": [f"project.vias 必须为字典对象，得到 {type(vias_raw).__name__}"], "warnings": [], "assumptions": []}
    else:
        vias = dict(vias_raw)
    opt_vias = options.get("vias")
    if opt_vias is not None:
        if not isinstance(opt_vias, dict):
            errors.append(f"options.vias 必须为字典对象，得到 {type(opt_vias).__name__}")
        else:
            vias.update(opt_vias)

    override_keys = (
        "type", "via_type", "kind",
        "count", "n_vias",
        "finished_diameter_m", "finished_diameter_mm", "diameter_m", "diameter_mm",
        "drill_diameter_m", "drill_diameter_mm",
        "plating_m", "plating_um", "plating_thickness_m",
        "length_m", "via_length_m", "span_length_m", "board_thickness_m",
        "layers", "layer_span", "connected_layers",
        "arrangement", "pattern", "array",
        "pitch_m", "pitch_x_m", "pitch_y_m",
        "location", "location_preference",
        "role", "purpose", "use",
        "sigma_s_m", "rho20_ohm_m", "alpha_per_k", "temperature_c",
        "current_a", "current_rms_a", "current_harmonics_a", "current_dc_a",
        "frequency_hz",
        "sharing_factor", "current_sharing_factor", "via_currents_a",
        "via_topology", "group_topology", "series_groups", "parallel_branches",
        "j_max_a_mm2", "j_max_a_per_m2",
        "pad_diameter_m", "antipad_diameter_m",
        "allow_direct_copper", "same_net", "path_allowed", "routing_path_allowed",
        "same_layer_connection",
        "foil_thickness_m", "proximity_factor", "include_spreading",
    )
    for key in override_keys:
        if key in options and options[key] is not None:
            vias[key] = options[key]

    sources: list[tuple[str, Any]] = [("vias", vias), ("options", options), ("project", project)]
    if isinstance(project.get("constraints"), dict):
        sources.append(("project.constraints", project["constraints"]))
    if isinstance(project.get("stackup"), dict):
        sources.append(("project.stackup", project["stackup"]))
    if isinstance(project.get("winding"), dict):
        sources.append(("project.winding", project["winding"]))

    # ---- temperature ----
    temp, temp_src = _pick_scaled(
        [("options", options), ("vias", vias)],
        (("temperature_c", 1.0), ("copper_temp_c", 1.0), ("winding_temp_c", 1.0), ("operating_temp_c", 1.0)),
        "vias",
        errors,
        gt=-273.15,
        le=500.0,
    )
    if temp is None:
        temp, temp_src = _pick_scaled(
            [("project", project)],
            (("copper_temp_c", 1.0), ("winding_temp_c", 1.0), ("max_temp_c", 1.0)),
            "project",
            errors,
            gt=-273.15,
            le=500.0,
        )
        if temp_src:
            assumptions.append(f"未给出过孔温度，按 {temp_src} 作为铜导体工作温度（显式假设，非热仿真结果）。")
            warnings.append(f"温度采用 {temp_src}（假设为铜工作温度）")
    if temp is None and not any("temperature" in e for e in errors):
        temp = REFERENCE_TEMP_C
        temp_src = "default_reference_20c"
        warnings.append("未提供过孔温度/最高温度，按 20 degC 参考温度计算（显式假设，不代表实际温升）。")
        assumptions.append("未提供温度时按 20 degC 参考温度计算，不做热预测。")

    alpha, alpha_src = _pick_scaled(
        [("options", options), ("vias", vias)],
        (("alpha_per_k", 1.0), ("alpha20_per_k", 1.0), ("temp_coeff_per_k", 1.0)),
        "vias",
        errors,
        positive=True,
        default=COPPER_ALPHA_20_PER_K,
        default_source="planarmag.core.constants.COPPER_ALPHA_20_PER_K",
    )

    # ---- conductivity / resistivity ----
    sigma, sigma_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (("sigma_s_m", 1.0), ("sigma_s_per_m", 1.0), ("conductivity_s_m", 1.0)),
        "vias",
        errors,
        positive=True,
    )
    rho20_direct, rho20_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (("rho20_ohm_m", 1.0),),
        "vias",
        errors,
        positive=True,
    )
    if sigma is not None:
        rho20 = 1.0 / sigma
        rho_src = f"1 / {sigma_src}"
        if rho20_direct is not None and abs(rho20_direct - rho20) > 1e-6 * rho20:
            warnings.append(f"rho20_ohm_m（{rho20_src}）与 1/sigma_s_m（{sigma_src}）不一致，采用 1/sigma。")
            assumptions.append("rho20 采用 1/sigma_s_m，忽略与之不一致的 rho20_ohm_m 输入。")
    elif rho20_direct is not None:
        rho20 = rho20_direct
        rho_src = rho20_src or "rho20_ohm_m"
        sigma = 1.0 / rho20
    else:
        rho20 = COPPER_RHO_20_OHM_M
        sigma = 1.0 / rho20
        rho_src = "planarmag.core.constants.COPPER_RHO_20_OHM_M (default assumption)"
        warnings.append("未提供 vias.sigma_s_m / rho20_ohm_m，使用 core.constants 退火铜常数 rho20=1.724e-8 ohm*m（显式假设）。")
        assumptions.append("sigma 未给出，采用仓库退火铜常数 rho20=1.724e-8 ohm*m（显式假设，非项目输入）。")

    rho = None
    if temp is not None and alpha is not None and rho20 is not None:
        try:
            rho = copper_resistivity(float(temp), rho20_ohm_m=float(rho20), alpha20_per_k=float(alpha))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"铜电阻率模型 rho(T) 计算失败：{exc}")

    # ---- frequency ----
    freq, freq_src = _pick_scaled(
        [("vias", vias), ("options", options), ("project", project)],
        (("frequency_hz", 1.0), ("f_hz", 1.0), ("switching_frequency_hz", 1.0)),
        "project",
        errors,
        positive=True,
        le=1e12,
    )

    # ---- current (DC/RMS/harmonics/phase metadata) ----
    cur, cur_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (
            ("current_rms_a", 1.0),
            ("current_a", 1.0),
            ("i_rms_a", 1.0),
            ("total_current_a", 1.0),
            ("via_group_current_a", 1.0),
            ("current", 1.0),
        ),
        "vias",
        errors,
        nonneg=True,
        le=1e6,
    )
    current_meta: dict[str, Any] = {}
    harmonics_raw, harmonics_src = _pick([("vias", vias), ("options", options)], ("current_harmonics_a", "harmonic_currents_a", "harmonics_a", "current_spectrum_a"))
    dc_raw, dc_src = _pick([("vias", vias), ("options", options)], ("current_dc_a", "dc_current_a"))
    harmonics: list[float] | None = None
    if harmonics_raw is not _MISSING:
        if not isinstance(harmonics_raw, (list, tuple)) or not all(_is_finite(h) and float(h) >= 0 for h in harmonics_raw):
            errors.append(f"{harmonics_src} 必须为非负有限数值列表")
        else:
            harmonics = [float(h) for h in harmonics_raw]
            current_meta["harmonics_rms_a"] = harmonics
            current_meta["harmonics_source"] = harmonics_src
    dc_component: float | None = None
    if dc_raw is not _MISSING:
        if not (_is_finite(dc_raw) and float(dc_raw) >= 0):
            errors.append(f"{dc_src} 必须为非负有限数值")
        else:
            dc_component = float(dc_raw)
            current_meta["dc_a"] = dc_component
            current_meta["dc_source"] = dc_src
    phase_raw, phase_src = _pick([("vias", vias), ("options", options)], ("current_phase_deg", "phase_deg"))
    if phase_raw is not _MISSING:
        if not _is_finite(phase_raw):
            errors.append(f"{phase_src} 必须为有限数值")
        else:
            current_meta["phase_deg"] = float(phase_raw)
    if cur is None and (harmonics is not None or dc_component is not None):
        val = 0.0
        if dc_component is not None:
            val += dc_component ** 2
        if harmonics:
            val += math.fsum(h * h for h in harmonics)
        cur = math.sqrt(val)
        cur_src = "computed_from_supplied_dc_and_harmonics"
        current_meta["rms_derivation"] = "I_rms = sqrt(I_dc^2 + sum(I_h,rms^2))"
        assumptions.append("总 RMS 电流由调用方提供的 DC 与谐波分量合成（显式公式），谐波损耗未逐频计算。")
    if cur is not None and cur == 0.0:
        warnings.append("过孔组总电流为 0 A：损耗与电流密度为 0，均流/交流指标无意义。")

    # ---- J limit ----
    j_mm2, j_src = _pick_scaled(
        [("options", options), ("vias", vias), ("project.constraints", project.get("constraints")), ("project", project)],
        (("j_max_a_mm2", 1.0), ("j_limit_a_mm2", 1.0), ("max_current_density_a_mm2", 1.0)),
        "options/vias/project.constraints",
        errors,
        positive=True,
    )
    if j_mm2 is None:
        j_m2, j_m2_src = _pick_scaled(
            [("options", options), ("vias", vias), ("project.constraints", project.get("constraints")), ("project", project)],
            (("j_max_a_per_m2", 1.0),),
            "options/vias/project.constraints",
            errors,
            positive=True,
        )
        if j_m2 is not None:
            j_mm2 = j_m2 * 1e-6
            j_src = j_m2_src

    # ---- sharing ----
    sharing_factor_input, sf_src = _pick_scaled(
        [("options", options), ("vias", vias)],
        (("sharing_factor", 1.0), ("current_sharing_factor", 1.0)),
        "vias/options",
        errors,
        ge=1.0,
    )
    currents_raw, currents_src = _pick(
        [("options", options), ("vias", vias)],
        ("via_currents_a", "via_currents", "per_via_currents_a"),
    )
    sharing_currents: tuple[float, ...] | None = None
    sharing_S: float | None = None
    sharing_peak: float | None = None
    if currents_raw is not _MISSING:
        if not isinstance(currents_raw, (list, tuple)) or not currents_raw:
            errors.append(f"{currents_src} 必须为非空数值列表")
        elif not all(_is_finite(v) for v in currents_raw):
            errors.append(f"{currents_src} 必须全部为有限数值")
        else:
            vals = [float(v) for v in currents_raw]
            if math.fsum(vals) <= 0:
                errors.append(f"{currents_src} 之和必须 > 0")
            elif any(v < 0 for v in vals):
                errors.append(f"{currents_src} 必须为非负电流（幅值/RMS）")
            else:
                try:
                    sharing_currents = tuple(vals)
                    sharing_S = currents_sharing_factor(vals)
                    mean = math.fsum(vals) / len(vals)
                    sharing_peak = max(abs(v) for v in vals) / mean if mean > 0 else None
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{currents_src} 无法计算均流系数：{exc}")
    if sharing_currents is not None:
        sharing_mode = "currents"
        sharing_source = f"{currents_src} (caller-supplied per-via currents; not measured by this module)"
        if sharing_factor_input is not None and sharing_S is not None:
            if abs(sharing_factor_input - sharing_S) > 1e-3 * max(1.0, sharing_S):
                warnings.append(
                    f"显式 sharing_factor={sharing_factor_input} 与 via_currents_a 计算值 S={sharing_S:.6f} 不一致，采用电流列表计算值。"
                )
    elif sharing_factor_input is not None:
        sharing_mode = "factor"
        sharing_source = f"{sf_src} (explicit caller input)"
    else:
        sharing_mode = "none"
        sharing_source = "ideal_assumption_unverified"

    # ---- role / topology ----
    role_raw, role_src = _pick([("vias", vias), ("options", options)], ("role", "purpose", "use", "application", "via_role", "winding_side"))
    role = "unspecified"
    if role_raw is _MISSING:
        warnings.append("未指定过孔用途 role（原边串联换层/副边并联汇流），按未指定角色计算（series_groups=parallel_branches=1 默认）。")
        assumptions.append("role 未指定：默认按单组并联换层计算，不推断原边/副边电流或支路数。")
    elif not isinstance(role_raw, str) or not role_raw.strip():
        errors.append(f"{role_src} 必须为非空字符串")
    else:
        token = role_raw.strip().lower()
        if any(k in token for k in ("secondary", "bus", "副", "汇流", "大电流", "output", "rectifier", "sec")):
            role = "secondary_busbar"
        elif any(k in token for k in ("primary", "pri", "原", "换层", "层间", "interlayer", "series")):
            role = "primary_layer_transition"
        else:
            errors.append(f"{role_src} 无法识别过孔用途 {role_raw!r}（支持 primary_layer_transition / secondary_busbar）")

    via_topology_raw, topo_src = _pick([("options", options), ("vias", vias)], ("via_topology", "group_topology", "electrical_topology"))
    via_topology = "parallel"
    if via_topology_raw is not _MISSING:
        if not isinstance(via_topology_raw, str) or via_topology_raw.strip().lower() not in ("parallel", "series"):
            errors.append(f"{topo_src} 必须为 'parallel' 或 'series'，得到 {via_topology_raw!r}")
        else:
            via_topology = via_topology_raw.strip().lower()
    series_groups, sg_src = _pick_int(
        [("options", options), ("vias", vias)],
        ("series_groups", "n_series_groups", "series_transitions"),
        "options/vias",
        errors,
        min_val=1,
        max_val=1000,
        default=1,
        default_source="default_1",
    )
    parallel_branches, pb_src = _pick_int(
        [("options", options), ("vias", vias)],
        ("parallel_branches", "n_parallel_branches", "parallel_paths"),
        "options/vias",
        errors,
        min_val=1,
        max_val=1000,
        default=1,
        default_source="default_1",
    )
    if role == "primary_layer_transition" and parallel_branches and parallel_branches > 1:
        warnings.append("role=primary_layer_transition 但 parallel_branches>1：原边串联换层通常为单支路，请确认拓扑输入。")
    if role == "secondary_busbar" and series_groups and series_groups > 1:
        warnings.append("role=secondary_busbar 但 series_groups>1：副边并联汇流通常只有一组换层，请确认拓扑输入。")

    # ---- layers / board thickness / stackup ----
    n_layers, nl_src = _pick_int(
        [("project.winding", project.get("winding")), ("project", project), ("project.stackup", project.get("stackup")), ("vias", vias), ("options", options)],
        ("layers", "layer_count", "n_layers", "num_layers", "stackup_layers"),
        "project",
        errors,
        min_val=1,
        max_val=128,
    )
    if n_layers is None:
        n_layers, nl_src = _pick_int(
            [("project", project), ("project.stackup", project.get("stackup")), ("vias", vias), ("options", options)],
            ("layers", "layer_count", "n_layers", "num_layers"),
            "project",
            errors,
            min_val=1,
            max_val=128,
        )

    board_thickness, bt_src = _pick_scaled(
        [("options", options), ("vias", vias), ("project", project), ("project.stackup", project.get("stackup"))],
        (("board_thickness_m", 1.0), ("board_thickness_mm", 1e-3), ("pcb_thickness_m", 1.0), ("pcb_thickness_mm", 1e-3)),
        "project",
        errors,
        positive=True,
        le=1.0,
    )
    vias_length, vl_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (
            ("length_m", 1.0),
            ("via_length_m", 1.0),
            ("barrel_length_m", 1.0),
            ("effective_length_m", 1.0),
            ("span_length_m", 1.0),
            ("length_mm", 1e-3),
            ("via_length_mm", 1e-3),
        ),
        "vias",
        errors,
        positive=True,
        le=1.0,
    )
    explicit_span_length, esl_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (
            ("span_length_m", 1.0),
            ("span_length_mm", 1e-3),
            ("via_span_length_m", 1.0),
            ("via_span_length_mm", 1e-3),
        ),
        "vias",
        errors,
        positive=True,
        le=1.0,
    )

    layer_z_raw, layer_z_src = _pick(
        [("options", options), ("project.stackup", project.get("stackup")), ("project", project)],
        ("layer_z_m", "layer_z_mm", "stackup_z_m", "stackup_z_mm"),
    )
    layer_z_m: list[float] | None = None
    if layer_z_raw is not _MISSING:
        scale = 1e-3 if (layer_z_src and layer_z_src.endswith("_mm")) else 1.0
        if not isinstance(layer_z_raw, (list, tuple)) or len(layer_z_raw) < 2 or not all(_is_finite(z) for z in layer_z_raw):
            errors.append(f"{layer_z_src} 必须为至少 2 个有限数值的列表（单位 m）")
        else:
            zs = [float(z) * scale for z in layer_z_raw]
            layer_z_m = zs
            if n_layers is None:
                n_layers = len(zs)
            elif len(zs) != n_layers:
                errors.append(f"{layer_z_src} 长度 {len(zs)} 与层数 {n_layers} 不一致")
            if any(zs[i + 1] <= zs[i] for i in range(len(zs) - 1)):
                errors.append(f"{layer_z_src} 必须严格递增")

    # ---- baseline type / geometry ----
    type_raw, type_src = _pick([("vias", vias), ("options", options)], ("type", "via_type", "kind", "hole_type"))
    baseline_type: str | None = None
    if type_raw is _MISSING:
        errors.append("缺少必填输入 vias.type（through / blind / buried）")
    elif not isinstance(type_raw, str) or _norm_type(type_raw) is None:
        errors.append(f"{type_src} 无法识别过孔类型 {type_raw!r}（仅支持 through / blind / buried）")
    else:
        baseline_type = _norm_type(type_raw)

    count, count_src = _pick_int(
        [("vias", vias), ("options", options)],
        ("count", "n_vias", "n", "quantity", "via_count"),
        "vias",
        errors,
        required=True,
        min_val=1,
        max_val=100000,
    )
    plating, plating_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (
            ("plating_m", 1.0),
            ("plating_thickness_m", 1.0),
            ("plating_um", 1e-6),
            ("plating_thickness_um", 1e-6),
            ("plating_mm", 1e-3),
            ("plating_thickness_mm", 1e-3),
        ),
        "vias",
        errors,
        required=True,
        positive=True,
        le=0.05,
    )
    finished_d, fd_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (
            ("finished_diameter_m", 1.0),
            ("finished_diameter_mm", 1e-3),
            ("finished_hole_diameter_m", 1.0),
            ("finished_hole_diameter_mm", 1e-3),
            ("diameter_m", 1.0),
            ("diameter_mm", 1e-3),
            ("hole_diameter_m", 1.0),
        ),
        "vias",
        errors,
        positive=True,
        le=0.5,
    )
    drill_d, drill_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (("drill_diameter_m", 1.0), ("drill_diameter_mm", 1e-3), ("drill_m", 1.0), ("drill_mm", 1e-3)),
        "vias",
        errors,
        positive=True,
        le=0.5,
    )
    if finished_d is None and drill_d is not None and plating is not None:
        derived = drill_d - 2.0 * plating
        if derived <= 0:
            errors.append(f"由钻孔径 {drill_d!r} m 减 2×镀层 {plating!r} m 得到的成品孔径 <= 0")
        else:
            finished_d = derived
            fd_src = f"{drill_src} - 2*plating (derived finished diameter)"
            warnings.append("未提供成品孔径，按 钻孔径 - 2×孔壁铜厚 推导成品孔径（显式假设）。")
            assumptions.append("finished_diameter = drill_diameter - 2*plating（调用方未给成品孔径）。")
    elif finished_d is None and drill_d is None:
        errors.append("缺少必填输入 vias.finished_diameter_m（或 drill_diameter_m 与 plating_m）")
    if finished_d is not None and drill_d is not None:
        if drill_d <= finished_d:
            errors.append(f"drill_diameter_m（{drill_d!r}）必须大于 finished_diameter_m（{finished_d!r}）")
        elif plating is not None and drill_d < finished_d + 2.0 * plating * 0.5:
            warnings.append("钻孔径与 成品孔径+2×镀层 不一致（drill < finished + plating），请核对几何输入。")
    if finished_d is not None and plating is not None and plating >= finished_d:
        errors.append(f"plating_m（{plating!r}）必须小于 finished_diameter_m（{finished_d!r}）")

    # layers for baseline
    layers_raw, layers_src = _pick(
        [("vias", vias), ("options", options)],
        ("layers", "layer_span", "span_layers", "layers_span", "connected_layers", "layer_range", "layers_connected"),
    )
    span: tuple[int, int] | None = None
    connected: tuple[int, ...] | None = None
    layers_label: str | None = None
    if layers_raw is not _MISSING:
        span, connected, layers_label = _parse_layers(layers_raw, layers_src or "vias.layers", errors)
    elif baseline_type == "through" and n_layers:
        span = (1, int(n_layers))
        connected = (1, int(n_layers)) if int(n_layers) > 1 else (1,)
        layers_label = f"1-{int(n_layers)}"
        assumptions.append(f"未提供 vias.layers，通孔默认连接全部 {n_layers} 层。")
    elif baseline_type in ("blind", "buried"):
        errors.append(f"缺少必填输入 vias.layers（{baseline_type} 需要跨层信息，如 '1-2'）")
    if baseline_type == "through" and span is not None and n_layers is None and span[0] == 1 and span[1] >= 2:
        n_layers = span[1]
        nl_src = f"inferred_from_through_span ({layers_src})"
        warnings.append(f"未提供层数，按通孔层跨度 {span[0]}-{span[1]} 推断层数 n_layers={n_layers}（显式假设）。")

    # board thickness / through length resolution
    if board_thickness is None and vias_length is not None:
        board_thickness = vias_length
        bt_src = f"{vl_src} (vias length used as board thickness)"
    if baseline_type == "through":
        if board_thickness is not None:
            if vias_length is not None and board_thickness != vias_length and abs(vias_length - board_thickness) > 0.01 * board_thickness:
                warnings.append(
                    f"通孔 length_m={vias_length} 与 board_thickness_m={board_thickness} 不一致；通孔有效导电长度按板厚计算。"
                )
        else:
            errors.append("缺少必填输入 通孔有效长度（vias.length_m 或 board_thickness_m）")
    else:
        if explicit_span_length is None and layer_z_m is None:
            if not (n_layers and board_thickness and n_layers > 1):
                errors.append("缺少必填输入 盲/埋孔跨层长度（layer_z_m、span_length_m，或 board_thickness_m + 层数用于均匀叠层假设）")

    # pad / antipad
    pad_explicit, pad_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (
            ("pad_diameter_m", 1.0),
            ("pad_diameter_mm", 1e-3),
            ("pad_m", 1.0),
            ("pad_mm", 1e-3),
            ("pad_diameter_um", 1e-6),
        ),
        "vias",
        errors,
        positive=True,
        le=0.5,
    )
    antipad_explicit, anti_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (
            ("antipad_diameter_m", 1.0),
            ("antipad_diameter_mm", 1e-3),
            ("antipad_m", 1.0),
            ("antipad_mm", 1e-3),
            ("antipad_clearance_diameter_m", 1.0),
        ),
        "vias",
        errors,
        positive=True,
        le=0.5,
    )
    if pad_explicit is not None and finished_d is not None and pad_explicit < finished_d:
        errors.append(f"pad_diameter_m（{pad_explicit!r}）不能小于 finished_diameter_m（{finished_d!r}）")

    # pitch
    px, px_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (("pitch_x_m", 1.0), ("pitch_x_mm", 1e-3)),
        "vias",
        errors,
        positive=True,
        le=0.2,
    )
    py, py_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (("pitch_y_m", 1.0), ("pitch_y_mm", 1e-3)),
        "vias",
        errors,
        positive=True,
        le=0.2,
    )
    pitch_base, pitch_src = _pick_scaled(
        [("vias", vias), ("options", options)],
        (("pitch_m", 1.0), ("pitch_mm", 1e-3), ("pitch", 1.0)),
        "vias",
        errors,
        positive=True,
        le=0.2,
    )
    if pitch_base is not None:
        if px is None:
            px = pitch_base
            px_src = pitch_src
        if py is None:
            py = pitch_base
            py_src = pitch_src
    if px is not None and py is None:
        py, py_src = px, px_src
    if py is not None and px is None:
        px, px_src = py, py_src
    if px is None and py is None:
        warnings.append("未提供 pitch（中心距）：基准候选有效占板面积/阵列 DRC 保持 UNVERIFIED；自动搜索使用显式搜索节距网格。")

    # arrangement / location
    arr_raw, arr_src = _pick([("vias", vias), ("options", options)], ("arrangement", "array", "array_type", "pattern", "layout", "arrangement_type"))
    arrangement = "rect"
    if arr_raw is _MISSING:
        assumptions.append("未提供 arrangement，基准候选默认 rect（矩形阵列，显式假设）。")
    elif not isinstance(arr_raw, str) or _norm_arrangement(arr_raw) is None:
        errors.append(f"{arr_src} 无法识别阵列形式 {arr_raw!r}（rect/staggered/arc/concentrated/distributed）")
    else:
        arrangement = _norm_arrangement(arr_raw) or "rect"

    loc_raw, loc_src = _pick([("vias", vias), ("options", options)], ("location", "location_preference", "placement", "position", "via_location"))
    location = _parse_location(loc_raw if loc_raw is not _MISSING else None, loc_src or "vias.location", errors)

    # constraints: min hole / max area / max count / DRC rules
    min_d, min_d_src = _pick_scaled(
        [("options", options), ("vias", vias), ("project.constraints", project.get("constraints")), ("project", project)],
        (("min_finished_diameter_m", 1.0), ("min_hole_diameter_m", 1.0), ("min_via_diameter_m", 1.0), ("min_via_diameter_mm", 1e-3)),
        "constraints",
        errors,
        positive=True,
        le=0.5,
    )
    max_area, max_area_src = _pick_scaled(
        [("options", options), ("vias", vias), ("project.constraints", project.get("constraints")), ("project", project)],
        (("max_area_m2", 1.0), ("max_vias_area_m2", 1.0), ("max_via_area_m2", 1.0), ("max_area_mm2", 1e-6), ("max_vias_area_mm2", 1e-6)),
        "constraints",
        errors,
        positive=True,
        le=1.0,
    )
    max_count, mc_src = _pick_int(
        [("options", options), ("vias", vias)],
        ("max_vias", "max_count"),
        "options/vias",
        errors,
        min_val=1,
        max_val=100000,
        default=int(TEACHING_GEOMETRY_RULES["max_vias"]),
        default_source="TEACHING_GEOMETRY_RULES.max_vias",
    )

    def _drc_rule(keys: tuple[str, ...], default: float) -> tuple[float, str]:
        val, src = _pick_scaled(
            [("options", options), ("vias", vias), ("project.constraints", project.get("constraints")), ("project", project)],
            tuple((k, (1e-3 if k.endswith("_mm") else 1.0)) for k in keys),
            "drc",
            errors,
            nonneg=True,
            le=0.05,
        )
        if val is None:
            return default, "teaching_rules"
        return val, src or "explicit"

    min_hole_hole, hole_rule_src = _drc_rule(("min_hole_to_hole_m", "min_hole_to_hole_mm"), float(TEACHING_GEOMETRY_RULES["min_hole_to_hole_m"]))
    min_pad_pad, pad_rule_src = _drc_rule(("min_pad_to_pad_m", "min_pad_to_pad_mm"), float(TEACHING_GEOMETRY_RULES["min_pad_to_pad_m"]))
    min_anti_web, anti_rule_src = _drc_rule(("min_antipad_web_m", "min_antipad_web_mm"), float(TEACHING_GEOMETRY_RULES["min_antipad_web_m"]))
    drc_sources = {hole_rule_src, pad_rule_src, anti_rule_src}
    drc_rules_source = "teaching_rules" if "teaching_rules" in drc_sources else "explicit"

    # foil thickness / proximity / flags
    foil_t, foil_src = _pick_scaled(
        [("options", options), ("vias", vias), ("project.winding", project.get("winding")), ("project", project)],
        (("foil_thickness_m", 1.0), ("foil_thickness_mm", 1e-3), ("foil_thickness_um", 1e-6), ("copper_thickness_m", 1.0), ("foil_m", 1.0)),
        "project.winding",
        errors,
        positive=True,
        le=0.05,
    )
    prox, prox_src = _pick_scaled(
        [("options", options), ("vias", vias)],
        (("proximity_factor", 1.0), ("ac_proximity_factor", 1.0)),
        "options/vias",
        errors,
        ge=1.0,
        le=1000.0,
    )
    inc_spread_raw, inc_spread_src = _pick([("options", options), ("vias", vias)], ("include_spreading",))
    include_spreading = _parse_bool(inc_spread_raw if inc_spread_raw is not _MISSING else None, inc_spread_src or "options.include_spreading", errors, default=False) or False
    adc_raw, adc_src = _pick([("vias", vias), ("options", options)], ("allow_direct_copper", "direct_copper_allowed"))
    allow_direct_copper = _parse_bool(adc_raw if adc_raw is not _MISSING else None, adc_src or "vias.allow_direct_copper", errors, default=False) or False
    same_net_raw, same_net_src = _pick([("options", options), ("vias", vias)], ("same_net", "same_net_connection"))
    same_net = _parse_bool(same_net_raw if same_net_raw is not _MISSING else None, same_net_src or "same_net", errors, default=True)
    path_raw, path_src = _pick([("options", options), ("vias", vias)], ("path_allowed", "routing_path_allowed", "copper_path_allowed"))
    path_allowed = _parse_bool(path_raw, path_src or "path_allowed", errors, default=None) if path_raw is not _MISSING else None
    slc_raw, slc_src = _pick([("options", options), ("vias", vias)], ("same_layer_connection", "same_layer"))
    same_layer_connection = _parse_bool(slc_raw, slc_src or "same_layer_connection", errors, default=None) if slc_raw is not _MISSING else None

    allow_unverified_select_raw = options.get("allow_unverified_process_selection")
    allow_unverified_select = _parse_bool(allow_unverified_select_raw, "options.allow_unverified_process_selection", errors, default=False) or False
    search_raw = options.get("search", options.get("run_search", options.get("auto_search", True)))
    run_search = _parse_bool(search_raw, "options.search", errors, default=True)
    if run_search is None:
        run_search = True

    # validate via_currents length vs count
    if sharing_currents is not None and count is not None and len(sharing_currents) != count:
        errors.append(
            f"via_currents_a 长度（{len(sharing_currents)}）必须等于基准 count（{count}）；如需对不同孔数外推请用 sharing_factor。"
        )
    if sharing_mode == "factor" and sharing_currents is None and sharing_S is None and sharing_factor_input is not None:
        sharing_S = sharing_factor_input

    # ---- search grid ----
    search_types_raw = options.get("search_types", options.get("allowed_types", options.get("types")))
    if search_types_raw is None:
        search_types = ["through", "blind", "buried"]
    elif not isinstance(search_types_raw, (list, tuple)) or not search_types_raw:
        errors.append("options.search_types 必须为非空类型列表")
        search_types = ["through"]
    else:
        search_types = []
        for item in search_types_raw:
            t_norm = _norm_type(item)
            if t_norm is None:
                errors.append(f"options.search_types 含无法识别类型 {item!r}")
            elif t_norm not in search_types:
                search_types.append(t_norm)

    counts_raw = options.get("search_counts", options.get("counts"))
    if counts_raw is None:
        base_counts = set(DEFAULT_SEARCH_COUNTS)
        if count is not None and 1 <= count <= int(TEACHING_GEOMETRY_RULES["max_vias"]):
            base_counts.add(int(count))
        search_counts = sorted(base_counts)
    elif not isinstance(counts_raw, (list, tuple)) or not counts_raw:
        errors.append("options.search_counts 必须为非空整数列表")
        search_counts = []
    else:
        search_counts = []
        for item in counts_raw:
            if isinstance(item, bool) or not isinstance(item, numbers.Integral) or int(item) < 1:
                errors.append(f"options.search_counts 元素必须为正整数，得到 {item!r}")
            elif int(item) not in search_counts:
                search_counts.append(int(item))

    diam_raw = options.get("search_diameters_m")
    if diam_raw is None and options.get("search_diameters_mm") is not None:
        mm_list = options.get("search_diameters_mm")
        diam_raw = [v * 1e-3 for v in mm_list] if isinstance(mm_list, (list, tuple)) and all(_is_finite(v) for v in mm_list) else mm_list
    if diam_raw is None:
        search_diameters = list(DEFAULT_SEARCH_DIAMETERS_M)
    elif not isinstance(diam_raw, (list, tuple)) or not diam_raw or not all(_is_finite(v) and float(v) > 0 for v in diam_raw):
        errors.append("options.search_diameters_m 必须为非空正数列表（单位 m）")
        search_diameters = []
    else:
        search_diameters = sorted({float(v) for v in diam_raw})

    plating_raw = options.get("search_plating_m")
    if plating_raw is None and options.get("search_plating_um") is not None:
        um_list = options.get("search_plating_um")
        plating_raw = [v * 1e-6 for v in um_list] if isinstance(um_list, (list, tuple)) and all(_is_finite(v) for v in um_list) else um_list
    if plating_raw is None:
        search_platings = [float(plating)] if plating is not None else []
    elif not isinstance(plating_raw, (list, tuple)) or not plating_raw or not all(_is_finite(v) and float(v) > 0 for v in plating_raw):
        errors.append("options.search_plating_m 必须为非空正数列表（单位 m）")
        search_platings = []
    else:
        search_platings = sorted({float(v) for v in plating_raw})

    arr_search_raw = options.get("search_arrangements", options.get("arrangements"))
    if arr_search_raw is None:
        search_arrangements = list(DEFAULT_SEARCH_ARRANGEMENTS)
    elif not isinstance(arr_search_raw, (list, tuple)) or not arr_search_raw:
        errors.append("options.search_arrangements 必须为非空列表")
        search_arrangements = []
    else:
        search_arrangements = []
        for item in arr_search_raw:
            a_norm = _norm_arrangement(item)
            if a_norm is None:
                errors.append(f"options.search_arrangements 含无法识别阵列 {item!r}")
            elif a_norm not in search_arrangements:
                search_arrangements.append(a_norm)

    loc_search_raw = options.get("search_locations", options.get("locations"))
    if loc_search_raw is None:
        search_locations: list[dict[str, Any]] = [
            {"kind": k, "label": k, "coords_m": None} for k in DEFAULT_SEARCH_LOCATIONS
        ]
    elif not isinstance(loc_search_raw, (list, tuple)) or not loc_search_raw:
        errors.append("options.search_locations 必须为非空列表")
        search_locations = []
    else:
        search_locations = []
        seen_locations: set[tuple[Any, ...]] = set()
        for item in loc_search_raw:
            loc_parsed = _parse_location(item, "options.search_locations", errors)
            if loc_parsed["kind"] not in ("unspecified",):
                loc_key = (loc_parsed["kind"], tuple(loc_parsed.get("coords_m") or ()))
                if loc_key not in seen_locations:
                    seen_locations.add(loc_key)
                    search_locations.append(loc_parsed)

    pitches_raw = options.get("search_pitches_m")
    if pitches_raw is None and options.get("search_pitches_mm") is not None:
        mm_list = options.get("search_pitches_mm")
        pitches_raw = [v * 1e-3 for v in mm_list] if isinstance(mm_list, (list, tuple)) and all(_is_finite(v) for v in mm_list) else mm_list
    if pitches_raw is None:
        if pitch_base is not None:
            base_p = float(pitch_base)
            search_pitches = sorted({base_p, round(base_p + 0.2e-3, 12)})
        else:
            search_pitches = list(DEFAULT_SEARCH_PITCHES_M)
    elif not isinstance(pitches_raw, (list, tuple)) or not pitches_raw or not all(_is_finite(v) and float(v) > 0 for v in pitches_raw):
        errors.append("options.search_pitches_m 必须为非空正数列表（单位 m）")
        search_pitches = []
    else:
        search_pitches = sorted({float(v) for v in pitches_raw})

    # weights
    weights = dict(DEFAULT_WEIGHTS)
    weights_raw = options.get("weights")
    if weights_raw is not None:
        if not isinstance(weights_raw, dict):
            errors.append("options.weights 必须为字典")
        else:
            for key, val in weights_raw.items():
                if key not in DEFAULT_WEIGHTS:
                    errors.append(f"options.weights 含未知目标 {key!r}")
                elif not (_is_finite(val) and float(val) > 0):
                    errors.append(f"options.weights[{key!r}] 必须为正数")
                else:
                    weights[key] = float(val)
            total_w = sum(weights.values())
            if total_w > 0:
                weights = {k: v / total_w for k, v in weights.items()}

    max_ret_raw = options.get("max_candidates_returned", 40)
    max_pareto_raw = options.get("max_pareto_returned", 60)
    if isinstance(max_ret_raw, bool) or not isinstance(max_ret_raw, numbers.Integral) or int(max_ret_raw) < 1:
        errors.append("options.max_candidates_returned 必须为正整数")
        max_candidates_returned = 40
    else:
        max_candidates_returned = int(max_ret_raw)
    if isinstance(max_pareto_raw, bool) or not isinstance(max_pareto_raw, numbers.Integral) or int(max_pareto_raw) < 1:
        errors.append("options.max_pareto_returned 必须为正整数")
        max_pareto_returned = 60
    else:
        max_pareto_returned = int(max_pareto_raw)

    if errors:
        return {"errors": errors, "warnings": warnings, "assumptions": assumptions}

    ctx: dict[str, Any] = {
        "n_layers": n_layers,
        "n_layers_source": nl_src,
        "board_thickness_m": board_thickness,
        "board_thickness_source": bt_src,
        "layer_z_m": layer_z_m,
        "temperature_c": float(temp),
        "temperature_source": temp_src,
        "alpha_per_k": float(alpha),
        "alpha_source": alpha_src,
        "rho20_ohm_m": float(rho20),
        "rho_source": rho_src,
        "rho_ohm_m": float(rho),
        "sigma_s_m": float(sigma),
        "frequency_hz": freq,
        "frequency_source": freq_src,
        "current_total_a": cur,
        "current_source": cur_src,
        "current_meta": current_meta,
        "j_max_a_mm2": j_mm2,
        "j_max_a_m2": None if j_mm2 is None else j_mm2 * 1e6,
        "j_max_source": j_src,
        "sharing_mode": sharing_mode,
        "sharing_factor": sharing_factor_input,
        "sharing_currents": sharing_currents,
        "sharing_S_from_currents": sharing_S,
        "sharing_peak_factor_from_currents": sharing_peak,
        "sharing_source": sharing_source,
        "role": role,
        "role_source": role_src,
        "via_topology": via_topology,
        "series_groups": int(series_groups or 1),
        "parallel_branches": int(parallel_branches or 1),
        "pad_explicit_m": pad_explicit,
        "pad_source": pad_src,
        "antipad_explicit_m": antipad_explicit,
        "antipad_source": anti_src,
        "min_hole_to_hole_m": min_hole_hole,
        "min_pad_to_pad_m": min_pad_pad,
        "min_antipad_web_m": min_anti_web,
        "drc_rules_source": drc_rules_source,
        "min_finished_diameter_m": min_d,
        "min_finished_diameter_source": min_d_src,
        "max_area_m2": max_area,
        "max_area_source": max_area_src,
        "max_count": int(max_count or TEACHING_GEOMETRY_RULES["max_vias"]),
        "max_count_source": mc_src,
        "proximity_factor": prox,
        "proximity_source": prox_src,
        "foil_thickness_m": foil_t,
        "foil_thickness_source": foil_src,
        "include_spreading": bool(include_spreading),
        "allow_direct_copper": bool(allow_direct_copper),
        "same_net": bool(same_net) if same_net is not None else True,
        "path_allowed": path_allowed,
        "same_layer_connection": same_layer_connection,
        "allow_unverified_process_selection": bool(allow_unverified_select),
        "search": bool(run_search),
        "search_types": search_types,
        "search_counts": search_counts,
        "search_diameters_m": search_diameters,
        "search_platings_m": search_platings,
        "search_arrangements": search_arrangements,
        "search_locations": search_locations,
        "search_pitches_m": search_pitches,
        "weights": weights,
        "max_candidates_returned": max_candidates_returned,
        "max_pareto_returned": max_pareto_returned,
        "baseline_plating_m": plating,
        "baseline_pitch_m": pitch_base,
    }

    baseline_spec = {
        "type": baseline_type,
        "count": int(count),
        "finished_diameter_m": float(finished_d),
        "finished_diameter_source": fd_src,
        "drill_diameter_m": drill_d,
        "plating_m": float(plating),
        "span": span,
        "connected_layers": connected,
        "layers_label": layers_label,
        "explicit_length_m": explicit_span_length,
        "arrangement": arrangement,
        "location": location,
        "pitch_x_m": px,
        "pitch_y_m": py,
        "role": role,
        "via_topology": via_topology,
        "series_groups": int(series_groups or 1),
        "parallel_branches": int(parallel_branches or 1),
    }

    # ---- baseline warnings/assumptions ----
    if pad_explicit is None:
        warnings.append(
            f"未提供 vias.pad_diameter_m：按教学规则 成品孔径+2×{PAD_RULE_M * 1e3:g} mm 生成焊盘（非板厂 DFM）。"
        )
        assumptions.append(f"焊盘直径默认 = finished_diameter + 2*{PAD_RULE_M:g} m（教学假设）。")
    if antipad_explicit is None:
        warnings.append(
            f"未提供 vias.antipad_diameter_m：按教学规则 成品孔径+2×{ANTIPAD_RULE_M * 1e3:g} mm 生成反焊盘（非板厂 DFM）。"
        )
        assumptions.append(f"反焊盘直径默认 = finished_diameter + 2*{ANTIPAD_RULE_M:g} m（教学假设）。")
    if drc_rules_source == "teaching_rules":
        warnings.append(
            "几何 DRC 采用教学间距规则（孔-孔 0.25 mm / 焊盘-焊盘 0.20 mm / 反焊盘间距 0.20 mm），不是板厂制造极限。"
        )
    if cur is None:
        warnings.append("未提供过孔组电流（vias.current_rms_a/current_a 或谐波/DC 分量）：损耗/电流密度/均流保持 UNVERIFIED。")
    if sharing_mode == "none":
        warnings.append(
            "未提供 sharing_factor 或各孔电流列表：按理想均流 S=1 计算下界（UNVERIFIED），均流范围 [1.0, 未定]，不代表实测或收敛。"
        )
    if freq is None:
        warnings.append("未提供频率：交流附加损耗/趋肤模型保持 UNVERIFIED（DC 电阻不作为 AC 电阻）。")
    if j_mm2 is None:
        warnings.append("未提供 J_max 约束：电流密度限制保持 UNVERIFIED（每孔允许电流不是通用标准，不内置默认安规值）。")
    if foil_t is None:
        warnings.append("未提供铜箔厚度：铜箔扩散损耗保持 UNVERIFIED（不计入孔组电阻）。")
    if same_layer_connection is True and span is not None and span[0] != span[1]:
        warnings.append("options.same_layer_connection=True 但 layers 声明为跨层：按同层连接评估直连候选，请核对输入。")

    return {
        "errors": [],
        "warnings": _dedupe(warnings),
        "assumptions": _dedupe(assumptions),
        "ctx": ctx,
        "baseline_spec": baseline_spec,
    }


# ---------------------------------------------------------------------------
# Search / scoring
# ---------------------------------------------------------------------------


def _direct_copper_assessment(spec: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    span = spec.get("span")
    same_layer_span = bool(span is not None and span[0] == span[1])
    slc = ctx.get("same_layer_connection")
    same_layer = bool(slc) if slc is not None else same_layer_span
    layer_transition_required = not same_layer
    same_net = ctx.get("same_net")
    path_allowed = ctx.get("path_allowed")
    allow = bool(ctx.get("allow_direct_copper"))
    reasons: list[str] = []
    if not allow:
        status = "DISABLED"
        candidate = False
        reasons.append("allow_direct_copper 未开启（或为 False）")
    elif not same_net:
        status = "DIFFERENT_NET"
        candidate = False
        reasons.append("非同网连接不能使用同层铜箔直连")
    elif layer_transition_required:
        status = "NOT_APPLICABLE_CROSS_LAYER"
        candidate = False
        reasons.append("跨层互连需要换层结构；同层直连仅在无需换层（同层）时成立")
    elif path_allowed is True:
        status = "DIRECT_COPPER_CANDIDATE_FOR_T08_T19_GEOMETRY_CHECK"
        candidate = True
        reasons.append("同层、同网、路径允许且 allow_direct_copper=True：列为 direct copper 候选")
    elif path_allowed is False:
        status = "BLOCKED_PATH"
        candidate = False
        reasons.append("路径不允许（path_allowed=False）")
    else:
        status = "UNVERIFIED_PATH"
        candidate = False
        reasons.append("未提供 path_allowed，无法判断同层路径是否允许（不武断给候选）")
    return {
        "same_layer": same_layer,
        "same_layer_span": same_layer_span,
        "same_net": same_net,
        "path_allowed": path_allowed,
        "allow_direct_copper": allow,
        "layer_transition_required": layer_transition_required,
        "candidate": candidate,
        "status": status,
        "requires_geometry_check": "T08/T19",
        "handoff": "T08/T19 PCB geometry & DRC check",
        "reasons": reasons,
        "note": "规则：同层 + 同网 + 路径允许 + allow_direct_copper=True 时才列为 direct copper 候选；"
        "本模块不判断实际可布线/间距/绝缘，交由 T08/T19 几何校核，不武断。",
    }


def _build_search_specs(ctx: dict[str, Any], baseline_spec: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    n_layers = ctx.get("n_layers")
    grid = {
        "types": list(ctx["search_types"]),
        "counts": list(ctx["search_counts"]),
        "diameters_m": list(ctx["search_diameters_m"]),
        "platings_m": list(ctx["search_platings_m"]),
        "arrangements": list(ctx["search_arrangements"]),
        "locations": [loc["kind"] for loc in ctx["search_locations"]],
        "pitches_m": list(ctx["search_pitches_m"]),
    }
    specs: list[dict[str, Any]] = []
    seen: set[str] = set()
    skipped_types: list[dict[str, Any]] = []
    for via_type in ctx["search_types"]:
        if via_type == "through":
            spans: list[tuple[int, int] | None] = [(1, int(n_layers))] if n_layers else [None]
        elif via_type == "blind":
            if n_layers is None or int(n_layers) < 3:
                skipped_types.append({"type": via_type, "reason": "requires >= 3 layers to define blind span"})
                continue
            spans = [(1, 2)]
        else:
            if n_layers is None or int(n_layers) < 4:
                skipped_types.append({"type": via_type, "reason": "requires >= 4 layers to define buried span"})
                continue
            spans = [(2, 3)]
        for count in ctx["search_counts"]:
            if count > int(ctx["max_count"]):
                continue
            for d in ctx["search_diameters_m"]:
                for plating in ctx["search_platings_m"]:
                    for pitch in ctx["search_pitches_m"]:
                        for arrangement in ctx["search_arrangements"]:
                            if arrangement == "arc" and count < 2:
                                continue
                            for loc in ctx["search_locations"]:
                                for span in spans:
                                    connected = (span[0], span[1]) if span and span[0] != span[1] else ((span[0],) if span else None)
                                    label = f"{span[0]}-{span[1]}" if span else None
                                    spec = {
                                        "type": via_type,
                                        "count": int(count),
                                        "finished_diameter_m": float(d),
                                        "finished_diameter_source": "search_grid",
                                        "plating_m": float(plating),
                                        "span": span,
                                        "connected_layers": connected,
                                        "layers_label": label,
                                        "explicit_length_m": None,
                                        "arrangement": arrangement,
                                        "location": loc,
                                        "pitch_x_m": float(pitch),
                                        "pitch_y_m": float(pitch),
                                        "role": baseline_spec.get("role"),
                                        "via_topology": ctx["via_topology"],
                                        "series_groups": ctx["series_groups"],
                                        "parallel_branches": ctx["parallel_branches"],
                                    }
                                    cid = _candidate_id(spec, prefix="search-")
                                    if cid in seen:
                                        continue
                                    seen.add(cid)
                                    specs.append(spec)
    summary = {
        "grid": grid,
        "n_combinations": len(specs),
        "skipped_types": skipped_types,
        "max_search_evaluations": MAX_SEARCH_EVALUATIONS,
    }
    return specs, summary


def _score_candidates(candidates: list[dict[str, Any]], weights: dict[str, float]) -> tuple[list[dict[str, Any]], list[str]]:
    scored: list[dict[str, Any]] = []
    for c in candidates:
        if not c.get("feasible"):
            continue
        obj = c.get("objectives") or {}
        if all(_is_finite(obj.get(k)) for k in OBJECTIVE_KEYS):
            scored.append(c)
    if not scored:
        return [], []
    mins = {k: min(float(c["objectives"][k]) for c in scored) for k in OBJECTIVE_KEYS}
    maxs = {k: max(float(c["objectives"][k]) for c in scored) for k in OBJECTIVE_KEYS}
    for c in scored:
        obj = c["objectives"]
        breakdown: dict[str, Any] = {}
        total = 0.0
        for k in OBJECTIVE_KEYS:
            denom = maxs[k] - mins[k]
            z = (float(obj[k]) - mins[k]) / denom if denom > 1e-15 else 0.0
            w = float(weights[k])
            contribution = w * z
            total += contribution
            breakdown[k] = {
                "value": obj[k],
                "min": mins[k],
                "max": maxs[k],
                "normalized": z,
                "weight": w,
                "contribution": contribution,
            }
        c["weighted_score"] = total
        c["score_breakdown"] = breakdown
    flat = []
    for c in scored:
        row = {k: float(c["objectives"][k]) for k in OBJECTIVE_KEYS}
        row["_id"] = c["candidate_id"]
        flat.append(row)
    try:
        idx = pareto_indices(flat, list(OBJECTIVE_KEYS), feasible_key=None)
    except Exception:  # noqa: BLE001 - defensive fallback (identical dominance rule)
        idx = []
        for i, ri in enumerate(flat):
            dominated = False
            for j, rj in enumerate(flat):
                if i == j:
                    continue
                le_all = all(rj[k] <= ri[k] + 1e-15 for k in OBJECTIVE_KEYS)
                lt_any = any(rj[k] < ri[k] - 1e-15 for k in OBJECTIVE_KEYS)
                if le_all and lt_any:
                    dominated = True
                    break
            if not dominated:
                idx.append(i)
    front_ids = {flat[i]["_id"] for i in idx}
    for c in scored:
        c["is_pareto"] = c["candidate_id"] in front_ids
    ordered = sorted(scored, key=lambda c: (c["weighted_score"], c["objectives"]["r_group_eff_mohm"], c["candidate_id"]))
    front_sorted = [c["candidate_id"] for c in ordered if c["is_pareto"]]
    return ordered, front_sorted


def _attach_centers(cand: dict[str, Any], ctx: dict[str, Any]) -> None:
    px, py = cand.get("pitch_x_m"), cand.get("pitch_y_m")
    if px is None or py is None:
        return
    try:
        centers, _ = _generate_centers(cand["arrangement"], int(cand["count"]), float(px), float(py))
    except Exception:  # noqa: BLE001
        return
    if cand.get("centers_m") is None:
        cand["centers_m"] = [[float(x), float(y)] for x, y in centers]
    if cand.get("existing_geometry_check") is None:
        try:
            ref = _existing_geometry_reference(
                centers,
                float(cand["finished_diameter_m"]),
                float(cand["plating_m"]),
                cand.get("effective_length_m") or ctx.get("board_thickness_m") or 1e-3,
                float(cand["pad_diameter_m"]),
                cand.get("antipad_diameter_m"),
                tuple(cand["connected_layers"]) if cand.get("connected_layers") else None,
                min_hole_to_hole_m=ctx["min_hole_to_hole_m"],
                min_pad_to_pad_m=ctx["min_pad_to_pad_m"],
                min_antipad_web_m=ctx["min_antipad_web_m"],
            )
            cand["existing_geometry_check"] = ref
            if ref["violation_count"] != (cand["checks"]["drc"]["violation_count"] or 0):
                cand.setdefault("warnings", []).append(
                    "所选候选快速几何校验与 geometry.via_array 参考结果不一致，请检查阵列定义。"
                )
        except Exception as exc:  # noqa: BLE001
            cand["existing_geometry_check"] = {"module": "planarmag.geometry.via_array", "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# Main API
# ---------------------------------------------------------------------------


def _invalid_result(
    errors: list[str],
    warnings: list[str],
    assumptions: list[str],
    existing: dict[str, Any],
    options: dict[str, Any],
) -> dict[str, Any]:
    status = "MISSING_INPUT" if errors and all("缺少必填" in e for e in errors) else "INVALID_INPUT"
    all_warnings = _dedupe([*errors, *warnings, *existing.get("warnings", [])])
    checks = [
        {
            "id": "input_validation",
            "name": "输入校验",
            "status": "UNVERIFIED" if status == "MISSING_INPUT" else "FAIL",
            "detail": "；".join(errors),
            "errors": list(errors),
        }
    ]
    result = {
        "schema_version": SCHEMA_VERSION,
        "kind": "via_design",
        "model_version": MODEL_VERSION,
        "ok": False,
        "status": status,
        "hardware": HARDWARE_STATUS,
        "hardware_status": HARDWARE_STATUS,
        "candidates": [],
        "selected": None,
        "pareto_front_ids": [],
        "pareto_front_count": 0,
        "checks": checks,
        "warnings": all_warnings,
        "assumptions": _dedupe([*_BASE_ASSUMPTIONS, *assumptions]),
        "existing_evidence": existing,
        "inputs": {},
        "baseline": None,
        "direct_copper": None,
        "layer_transition": None,
        "search": {"ran": False, "evaluated": 0, "feasible": 0, "rejected": 0, "retained": 0},
        "sharing_sensitivity": None,
        "statement": PER_VIA_CURRENT_STATEMENT,
        "per_via_current_statement": PER_VIA_CURRENT_STATEMENT,
        "formulas": dict(_FORMULAS),
        "limitations": list(_LIMITATIONS),
        "provenance": {
            "source_kind": "CALCULATED",
            "source_ref": "planarmag.studio.via_designer.design_vias",
            "version": MODEL_VERSION,
            "model_level": "L0_analytical_via_screening",
            "solver_invoked": False,
            "network_invoked": False,
            "validation_status": "INVALID_INPUT",
            "hardware": HARDWARE_STATUS,
        },
    }
    return result


def design_vias(project: dict, options: dict | None = None) -> dict:
    """Design, evaluate and screen via groups from a project dictionary (offline L0/L1)."""
    options_dict = options if isinstance(options, dict) else {}
    existing = _evidence_from_options(options_dict)
    prep = _prepare_context(project, options)
    if prep["errors"]:
        return _invalid_result(prep["errors"], prep.get("warnings", []), prep.get("assumptions", []), existing, options_dict)

    ctx: dict[str, Any] = prep["ctx"]
    baseline_spec: dict[str, Any] = prep["baseline_spec"]
    warnings: list[str] = list(prep["warnings"])
    assumptions: list[str] = list(prep["assumptions"])

    baseline = _evaluate_spec(
        baseline_spec,
        ctx,
        candidate_id=_candidate_id(baseline_spec, prefix="baseline-"),
        source="project_baseline",
        include_existing_geometry_check=True,
        include_centers=True,
    )
    warnings.extend(baseline.get("warnings", []))

    direct = _direct_copper_assessment(baseline_spec, ctx)
    span = baseline_spec.get("span")
    layer_transition = {
        "required": bool(direct["layer_transition_required"]),
        "type": baseline_spec["type"],
        "from_layer": None if span is None else span[0],
        "to_layer": None if span is None else span[1],
        "span_layer_count": None if span is None else span[1] - span[0] + 1,
        "effective_length_m": baseline["effective_length_m"],
        "length_source": baseline["length_source"],
        "manufacturing_status": baseline["manufacturing_status"],
        "location": baseline["location"]["kind"],
        "placement_origin_m": baseline["location"].get("coords_m"),
        "note": "换层位置/实际可布线与板框间距需由 T08/T19 几何与 DRC 校核；坐标为相对放置原点。",
    }

    search_summary: dict[str, Any] = {
        "ran": False,
        "evaluated": 0,
        "feasible": 0,
        "rejected": 0,
        "retained": 0,
        "truncated": False,
        "search_space": None,
        "rejection_reason_counts": {},
    }
    search_candidates: list[dict[str, Any]] = []
    if ctx["search"]:
        specs, grid_summary = _build_search_specs(ctx, baseline_spec)
        search_summary["search_space"] = grid_summary
        if len(specs) > MAX_SEARCH_EVALUATIONS:
            msg = f"搜索空间 {len(specs)} 超过上限 {MAX_SEARCH_EVALUATIONS}，请缩小 search_* 网格。"
            return _invalid_result([msg], warnings, assumptions, existing, options_dict)
        reason_counts: dict[str, int] = {}
        for spec in specs:
            cand = _evaluate_spec(spec, ctx, source="search")
            if cand["feasible"]:
                search_candidates.append(cand)
            else:
                for reason in cand["rejection_reasons"]:
                    key = str(reason).split(":", 1)[0]
                    reason_counts[key] = reason_counts.get(key, 0) + 1
        search_summary.update(
            {
                "ran": True,
                "evaluated": len(specs),
                "feasible": len(search_candidates),
                "rejected": len(specs) - len(search_candidates),
                "rejection_reason_counts": dict(sorted(reason_counts.items())),
            }
        )
        if any(t in ("blind", "buried") for t in ctx["search_types"]) and search_candidates:
            warnings.append(
                "搜索包含盲孔/埋孔候选：其制造工艺未知（UNVERIFIED），默认不选为 selected（仅作 Pareto/权衡对照，除非 allow_unverified_process_selection=True）。"
            )

    # ---- score feasible search candidates + baseline ----
    pool: list[dict[str, Any]] = list(search_candidates)
    baseline_for_pool = baseline
    pool_for_score = pool + [baseline_for_pool]
    ordered_scored, front_ids = _score_candidates(pool_for_score, ctx["weights"])
    scored_search = [c for c in ordered_scored if c["source"] == "search"]

    # ---- selection ----
    selected = None
    selection_note = ""
    if ctx["search"]:
        if scored_search:
            if ctx["allow_unverified_process_selection"]:
                eligible = scored_search
            else:
                eligible = [c for c in scored_search if c["type"] == "through"]
                if not eligible:
                    eligible = scored_search
                    selection_note = (
                        "没有可用的通孔（through）候选通过约束，回退选择盲/埋孔候选（制造工艺 UNVERIFIED）；"
                        "可通过 allowed_types 限制类型或检查约束。"
                    )
                    warnings.append(selection_note)
            selected = eligible[0]
    else:
        if baseline.get("weighted_score") is not None and baseline.get("feasible"):
            selected = baseline
        else:
            selection_note = "search=False：仅评估基准候选；基准不可行或目标不完整，selected=None。"
    if selected is not None:
        _attach_centers(selected, ctx)

    # ---- retained candidates ----
    retained: dict[str, dict[str, Any]] = {baseline["candidate_id"]: baseline}
    ranked_feasible = [c for c in ordered_scored]
    for c in ranked_feasible[: ctx["max_candidates_returned"]]:
        retained[c["candidate_id"]] = c
    pareto_members = [c for c in ranked_feasible if c["is_pareto"]]
    for c in pareto_members[: ctx["max_pareto_returned"]]:
        retained[c["candidate_id"]] = c
    if not ctx["search"]:
        retained = {baseline["candidate_id"]: baseline}
    candidates_out = sorted(
        retained.values(),
        key=lambda c: (
            c.get("weighted_score") is None,
            c.get("weighted_score") if c.get("weighted_score") is not None else math.inf,
            c["objectives"]["r_group_eff_mohm"] if c["objectives"].get("r_group_eff_mohm") is not None else math.inf,
            c["candidate_id"],
        ),
    )
    front_returned = [c["candidate_id"] for c in candidates_out if c.get("is_pareto")]
    search_summary["retained"] = len(candidates_out)
    search_summary["truncated"] = any(c["candidate_id"] not in retained for c in ordered_scored)
    search_summary["pareto_front_count"] = len(front_ids)
    search_summary["pareto_front_ids_returned"] = front_returned

    # ---- sharing sensitivity to cross-scale reference S (read-only evidence) ----
    sharing_sensitivity = None
    n20 = (existing.get("sources") or {}).get("n20_coupled_full") or {}
    s_range = ((n20.get("summary") or {}).get("coupled_sharing_factor") or {}) if n20.get("available") else {}
    s_min, s_max = s_range.get("min"), s_range.get("max")
    if (
        _is_finite(s_min)
        and _is_finite(s_max)
        and ctx["sharing_mode"] == "none"
        and baseline["via_topology"] == "parallel"
        and baseline["r_group_uniform_ohm"] is not None
    ):
        scale = ctx["series_groups"] / ctx["parallel_branches"]
        items = []
        for label, cand in (("baseline", baseline), ("selected", selected)):
            if cand is None or cand["via_topology"] != "parallel" or cand["r_group_uniform_ohm"] is None:
                continue
            base_total = cand["r_group_uniform_ohm"] * scale
            r_at = [base_total * float(s) * 1e3 for s in (s_min, s_max)]
            loss_at = None
            if ctx.get("current_total_a") is not None:
                loss_at = [base_total * float(s) * ctx["current_total_a"] ** 2 for s in (s_min, s_max)]
            items.append(
                {
                    "label": label,
                    "candidate_id": cand["candidate_id"],
                    "r_group_eff_mohm_at_reference_S": r_at,
                    "loss_barrel_dc_w_at_reference_S": loss_at,
                }
            )
        if items:
            sharing_sensitivity = {
                "basis": "跨尺度参考：现有 L2 FEMM 2-D DC N=20 布局的 coupled sharing factor 范围，仅示敏感性，不是本布局的预测或校准。",
                "S_reference_range": [s_min, s_max],
                "S_reference_source": "n20_coupled_full (read-only evidence)",
                "items": items,
            }

    # ---- top-level checks ----
    checks: list[dict[str, Any]] = []

    def add_check(cid: str, name: str, status: str, detail: str, **extra: Any) -> None:
        item = {"id": cid, "name": name, "status": status, "detail": detail}
        item.update(extra)
        checks.append(item)

    add_check("input_validation", "输入校验", "PASS", "project/options 结构与数值校验通过")
    if baseline["pad_source"] == "teaching_rule_default" or baseline["antipad_source"] == "teaching_rule_default":
        add_check(
            "baseline_pad_antipad",
            "焊盘/反焊盘来源",
            "WARN",
            "基准候选焊盘/反焊盘使用教学规则默认值，非板厂 DFM 输入。",
            pad_source=baseline["pad_source"],
            antipad_source=baseline["antipad_source"],
        )
    else:
        add_check("baseline_pad_antipad", "焊盘/反焊盘来源", "PASS", "焊盘/反焊盘由调用方显式给出")

    if baseline["type"] in ("blind", "buried"):
        add_check(
            "baseline_length",
            "盲/埋孔跨层长度",
            "UNVERIFIED",
            f"长度来源 {baseline['length_source']}；盲/埋孔工艺与叠层未知，制造状态 {baseline['manufacturing_status']}。",
            length_source=baseline["length_source"],
        )
    elif baseline["length_source"] == "unavailable":
        add_check("baseline_length", "通孔有效长度", "UNVERIFIED", "有效长度不可用")
    else:
        add_check("baseline_length", "有效导电长度", "PASS", f"长度来源 {baseline['length_source']}，L={baseline['effective_length_m']}")

    drc_base = baseline["checks"]["drc"]
    if drc_base["status"] == "PASS":
        add_check("baseline_drc", "基准阵列几何间距", "PASS", "基准阵列通过几何间距检查（教学规则/显式约束）", rules_source=ctx["drc_rules_source"])
    elif drc_base["status"] == "FAIL":
        add_check(
            "baseline_drc",
            "基准阵列几何间距",
            "FAIL",
            f"基准阵列几何违规：{drc_base['violation_rules']}（{drc_base['violation_count']} 项）",
            rules_source=ctx["drc_rules_source"],
        )
    else:
        add_check("baseline_drc", "基准阵列几何间距", "UNVERIFIED", "缺少 pitch，基准阵列面积/间距未验证")

    if ctx["sharing_mode"] == "none":
        add_check(
            "current_sharing",
            "并联均流系数",
            "UNVERIFIED",
            "未提供 sharing_factor 或各孔电流：S=1 为理想下界，范围 [1.0, 未定]，不宣称均流收敛或实测。",
            sharing_factor_range=[1.0, None],
        )
    else:
        add_check(
            "current_sharing",
            "并联均流系数",
            "PASS",
            f"使用显式输入均流数据（{baseline['sharing']['status']}，S={baseline['sharing']['sharing_factor_used_for_resistance']:.6g}）；"
            "为调用方输入，非本模块实测。",
            sharing_factor_range=baseline["sharing"]["sharing_factor_range"],
        )

    j_base = baseline["current_density"]["status"]
    if j_base == "FAIL":
        add_check("current_density_limit", "电流密度限制", "FAIL", f"基准电流密度超限：{j_base}", baseline_status=j_base)
    elif j_base == "PASS":
        add_check("current_density_limit", "电流密度限制", "PASS", "基准 J_mean 与显式均流峰值均不超过给定 J_max", baseline_status=j_base)
    elif j_base.startswith("PASS_"):
        add_check("current_density_limit", "电流密度限制", "WARN", f"基准 J_mean ≤ J_max，峰值按均流因子估算（{j_base}）", baseline_status=j_base)
    else:
        add_check("current_density_limit", "电流密度限制", "UNVERIFIED", f"电流密度限制未验证（{j_base}）", baseline_status=j_base)

    ac_base = baseline["ac"]
    if ac_base["status"].startswith("UNVERIFIED"):
        add_check("ac_loss", "交流附加损耗", "UNVERIFIED", f"交流附加损耗未验证（{ac_base['status']}）；DC 电阻不作为 AC 电阻。", ac_status=ac_base["status"])
    else:
        add_check(
            "ac_loss",
            "交流附加损耗",
            "WARN",
            f"仅 L0 孔壁趋肤近似（{ac_base['status']}，F_skin={ac_base['skin_factor']:.6g}，proximity={ac_base['proximity_factor']:.6g}）；"
            "邻近/3-D/铜箔扩散未验证。",
            ac_status=ac_base["status"],
        )

    if baseline["spreading"]["status"].startswith("UNVERIFIED"):
        add_check("foil_spreading", "铜箔扩散损耗", "UNVERIFIED", f"未计入（{baseline['spreading']['status']}）")
    elif baseline["spreading"]["status"].startswith("NOT_APPLICABLE"):
        add_check("foil_spreading", "铜箔扩散损耗", "UNVERIFIED", "不适用（焊盘不大于孔外径）")
    else:
        add_check(
            "foil_spreading",
            "铜箔扩散损耗",
            "PASS" if baseline["spreading"]["included_in_group_resistance"] else "WARN",
            f"L0 轴对称径向扩散估算可用（R_spread={baseline['spreading']['r_spread_group_mohm']:.6g} mΩ/组）；"
            + ("已计入孔组电阻。" if baseline["spreading"]["included_in_group_resistance"] else "默认未计入孔组电阻（include_spreading=False）。"),
        )

    if direct["candidate"]:
        add_check("direct_copper", "同层铜箔直连候选", "PASS", f"direct copper 候选（{direct['status']}），交 T08/T19 几何校核。")
    elif direct["status"] in ("NOT_APPLICABLE_CROSS_LAYER", "DISABLED"):
        add_check("direct_copper", "同层铜箔直连候选", "PASS", f"不构成同层直连候选（{direct['status']}）。")
    else:
        add_check("direct_copper", "同层铜箔直连候选", "UNVERIFIED" if direct["status"] == "UNVERIFIED_PATH" else "WARN", f"{direct['status']}：{'; '.join(direct['reasons'])}")

    if ctx["search"]:
        if search_summary["feasible"] > 0:
            add_check(
                "search",
                "自动候选搜索",
                "PASS",
                f"评估 {search_summary['evaluated']} 个组合，可行 {search_summary['feasible']} 个，拒绝 {search_summary['rejected']} 个。",
            )
        else:
            add_check("search", "自动候选搜索", "FAIL", f"评估 {search_summary['evaluated']} 个组合，无可行候选。")
    else:
        add_check("search", "自动候选搜索", "PASS", "search=False，仅评估基准候选。")

    if selected is not None:
        if selected["type"] in ("blind", "buried"):
            add_check(
                "manufacturing_process",
                "制造工艺状态",
                "UNVERIFIED",
                f"所选候选为 {selected['type']}，工艺未知（{selected['manufacturing_status']}）；仅研究筛选。",
                selected_id=selected["candidate_id"],
            )
        else:
            add_check(
                "manufacturing_process",
                "制造工艺状态",
                "WARN",
                "所选候选为通孔，但仅通过教学/输入几何规则，未做板厂 DFM、可靠性与绝缘认证。",
                selected_id=selected["candidate_id"],
            )
    else:
        add_check("manufacturing_process", "制造工艺状态", "UNVERIFIED", selection_note or "无可行候选，无法确定制造状态。")

    ev_available = existing.get("available_ids") or []
    if existing.get("status") == "SKIPPED":
        add_check("existing_evidence", "已有证据对照", "UNVERIFIED", "include_evidence=False，未加载已有证据。")
    elif ev_available:
        add_check(
            "existing_evidence",
            "已有证据对照",
            "PASS",
            f"只读引用 {len(ev_available)} 个已有证据文件（{', '.join(ev_available)}）；不同层级/几何，不可直接通用。",
        )
    else:
        add_check("existing_evidence", "已有证据对照", "UNVERIFIED", "已有证据文件均不可用，已跳过（见 warnings）。")

    # ---- overall status ----
    essential_ids = {"current_sharing", "current_density_limit", "ac_loss", "baseline_length", "manufacturing_process"}
    essential_unverified = any(c["id"] in essential_ids and c["status"] == "UNVERIFIED" for c in checks)
    any_fail = any(c["status"] == "FAIL" for c in checks)
    if selected is None and (ctx["search"] or not baseline.get("feasible")):
        status = "NO_FEASIBLE_CANDIDATE"
    elif essential_unverified:
        status = "PARTIAL"
    elif any(c["status"] == "WARN" for c in checks) or warnings:
        status = "OK_WITH_WARNINGS"
    else:
        status = "OK"
    # A failed baseline DRC is not hidden: if nothing feasible, status already NO_FEASIBLE_CANDIDATE.
    if status == "OK_WITH_WARNINGS" and any_fail:
        status = "OK_WITH_WARNINGS"  # baseline failed but selected candidate/other checks passed

    all_warnings = _dedupe([*warnings, *existing.get("warnings", [])])
    if direct["candidate"]:
        all_warnings = _dedupe(
            [
                *all_warnings,
                "同层同网且路径允许：direct copper 仅为候选，实际可布线与间距/绝缘须由 T08/T19 几何校核。",
            ]
        )

    assumptions_all = _dedupe([*_BASE_ASSUMPTIONS, *assumptions])
    if not ctx["search"]:
        assumptions_all = _dedupe([*assumptions_all, "search=False：未自动枚举候选，selected 仅在基准候选可行时给出。"])
    if not ctx["allow_unverified_process_selection"]:
        assumptions_all = _dedupe(
            [*assumptions_all, "默认不选择盲孔/埋孔（工艺未知）为 selected，除非 allow_unverified_process_selection=True 或无通孔候选可用。"]
        )

    inputs_summary = {
        "type": baseline["type"],
        "count": baseline["count"],
        "finished_diameter_m": baseline["finished_diameter_m"],
        "drill_diameter_m": baseline["drill_diameter_m"],
        "plating_m": baseline["plating_m"],
        "board_thickness_m": ctx["board_thickness_m"],
        "board_thickness_source": ctx["board_thickness_source"],
        "n_layers": ctx["n_layers"],
        "n_layers_source": ctx["n_layers_source"],
        "layer_span": baseline["layer_span"],
        "layers": baseline["layers"],
        "effective_length_m": baseline["effective_length_m"],
        "length_source": baseline["length_source"],
        "layer_z_m": ctx["layer_z_m"],
        "temperature_c": ctx["temperature_c"],
        "temperature_source": ctx["temperature_source"],
        "alpha_per_k": ctx["alpha_per_k"],
        "alpha_source": ctx["alpha_source"],
        "rho20_ohm_m": ctx["rho20_ohm_m"],
        "rho_source": ctx["rho_source"],
        "rho_ohm_m": ctx["rho_ohm_m"],
        "sigma_s_m": ctx["sigma_s_m"],
        "frequency_hz": ctx["frequency_hz"],
        "frequency_source": ctx["frequency_source"],
        "current_total_a": ctx["current_total_a"],
        "current_source": ctx["current_source"],
        "current_meta": ctx["current_meta"],
        "j_max_a_mm2": ctx["j_max_a_mm2"],
        "j_max_source": ctx["j_max_source"],
        "sharing_mode": ctx["sharing_mode"],
        "sharing_factor": ctx["sharing_factor"],
        "sharing_source": ctx["sharing_source"],
        "role": ctx["role"],
        "via_topology": ctx["via_topology"],
        "series_groups": ctx["series_groups"],
        "parallel_branches": ctx["parallel_branches"],
        "pad_diameter_m": baseline["pad_diameter_m"],
        "pad_source": baseline["pad_source"],
        "antipad_diameter_m": baseline["antipad_diameter_m"],
        "antipad_source": baseline["antipad_source"],
        "pitch_x_m": baseline["pitch_x_m"],
        "pitch_y_m": baseline["pitch_y_m"],
        "arrangement": baseline["arrangement"],
        "location": baseline["location"],
        "drc_rules": {
            "min_hole_to_hole_m": ctx["min_hole_to_hole_m"],
            "min_pad_to_pad_m": ctx["min_pad_to_pad_m"],
            "min_antipad_web_m": ctx["min_antipad_web_m"],
            "source": ctx["drc_rules_source"],
        },
        "constraints": {
            "min_finished_diameter_m": ctx["min_finished_diameter_m"],
            "max_area_m2": ctx["max_area_m2"],
            "max_count": ctx["max_count"],
            "max_vias_source": ctx["max_count_source"],
        },
        "foil_thickness_m": ctx["foil_thickness_m"],
        "proximity_factor": ctx["proximity_factor"],
        "include_spreading": ctx["include_spreading"],
        "allow_direct_copper": ctx["allow_direct_copper"],
        "same_net": ctx["same_net"],
        "path_allowed": ctx["path_allowed"],
        "weights": dict(ctx["weights"]),
        "search": bool(ctx["search"]),
    }

    result = {
        "schema_version": SCHEMA_VERSION,
        "kind": "via_design",
        "model_version": MODEL_VERSION,
        "ok": True,
        "status": status,
        "hardware": HARDWARE_STATUS,
        "hardware_status": HARDWARE_STATUS,
        "candidates": candidates_out,
        "selected": selected,
        "pareto_front_ids": front_ids,
        "pareto_front_count": len(front_ids),
        "checks": checks,
        "warnings": all_warnings,
        "assumptions": assumptions_all,
        "existing_evidence": existing,
        "inputs": inputs_summary,
        "baseline": baseline,
        "direct_copper": direct,
        "layer_transition": layer_transition,
        "search": search_summary,
        "sharing_sensitivity": sharing_sensitivity,
        "statement": PER_VIA_CURRENT_STATEMENT,
        "per_via_current_statement": PER_VIA_CURRENT_STATEMENT,
        "formulas": dict(_FORMULAS),
        "limitations": list(_LIMITATIONS),
        "provenance": {
            "source_kind": "CALCULATED",
            "source_ref": "planarmag.studio.via_designer.design_vias",
            "version": MODEL_VERSION,
            "model_level": "L0_analytical_via_screening",
            "solver_invoked": False,
            "network_invoked": False,
            "reused_modules": [
                "planarmag.analytical.conductor",
                "planarmag.geometry.via_array",
                "planarmag.optimization.via_optimizer",
                "planarmag.optimization.sharing_budget",
                "planarmag.core.constants",
            ],
            "validation_status": "UNVALIDATED_OFFLINE_SCREENING",
            "hardware": HARDWARE_STATUS,
            "note": "Offline deterministic via screening; outputs are research-only, hardware NOT_RELEASED.",
        },
    }
    return _jsonable(result)


optimize_vias = design_vias
