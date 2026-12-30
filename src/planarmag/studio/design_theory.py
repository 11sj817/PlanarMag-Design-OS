"""PM-DOS Studio V1 offline theoretical design engine (L0/L1 facade).

This module is the single deterministic theory entry point used by the Studio
workbench.  It does **not** call any external solver, RPC endpoint or network:
it normalises a project dictionary to SI, calls existing analytical / Dowell
building blocks where available and returns fully traceable records.

Public API
----------
``calculate_all(project: dict) -> dict``
    Returns ``{ok, status, inputs_normalized, records, summary, warnings,
    limitations, hardware}``.  ``hardware`` is always ``"NOT_RELEASED"``.
``evaluate_design(project)``
    Alias of :func:`calculate_all` (same callable object).

Record schema (every item in ``records``)
-----------------------------------------
``id`` / ``key``, ``group``, ``name``, ``symbol``, ``value``, ``unit`` (SI),
``formula``, ``inputs`` (traceable sources), ``input_sources`` (same list),
``assumptions``, ``source_module``, ``status`` in ``VALID/WARN/UNVERIFIED``,
``note`` plus optional ``display_value``/``display_unit`` and method detail.

Status semantics
----------------
* record ``VALID``      : computed from complete inputs with the stated model.
* record ``WARN``       : computed but with an explicit approximation, fallback
                          or failed engineering check (e.g. B_pk > B_max).
* record ``UNVERIFIED`` : input missing/incomplete or lookup refused; ``value``
                          is ``None`` and ``note`` explains what is missing.
* overall ``ok=True`` with ``status`` = ``VALID`` (all VALID), ``WARN`` (some
  WARN, no UNVERIFIED) or ``PARTIAL`` (some UNVERIFIED, e.g. leakage /
  parasitic capacitance when no full geometry exists).
* invalid input returns ``ok=False``, ``status="INVALID_INPUT"`` and
  ``UNVERIFIED`` validation-error records (never NaN / Infinity).

No material constant is invented: copper constants come from
``planarmag.core.constants`` (explicitly cited in assumptions), Steinmetz
parameters must be supplied by the project or looked up from the read-only
v013 dataset with explicit material/frequency/flux/temperature.
"""

from __future__ import annotations

from numbers import Integral, Real
import json
import math
import re
from typing import Any

from planarmag.analytical.conductor import (
    copper_resistivity,
    parallel_via_loss,
    skin_depth,
    via_barrel_area,
    via_current_density,
    via_dc_resistance,
)
from planarmag.analytical.core_loss import core_loss_w, volumetric_loss_steinmetz
from planarmag.analytical.thermal import temperature_rise_k
from planarmag.analytical.transformer import (
    flux_density_square_rms,
    magnetizing_inductance,
    turns_ratio,
)
from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    MU_0_H_PER_M,
    REFERENCE_TEMP_C,
)
from planarmag.solvers.dowell.engine import (
    FoilLayer,
    dowell_foil_factor,
    foil_layer_sequence_loss,
)

__all__ = ["calculate_all", "evaluate_design", "HARDWARE_STATUS"]

HARDWARE_STATUS = "NOT_RELEASED"
STUDIO_SOURCE = "planarmag.studio.design_theory"
DEFAULT_COPPER_TEMP_C = 100.0

_COPPER_CONSTANT_NOTE = (
    "未给出 sigma_s_m 时使用 planarmag.core.constants 的退火铜常数 "
    f"rho20={COPPER_RHO_20_OHM_M!r} ohm*m, alpha20={COPPER_ALPHA_20_PER_K!r} /K，"
    "按 rho(T)=rho20*(1+alpha20*(T-20)) 线性温度修正（约 0-200 degC 适用）"
)

_BASE_LIMITATIONS = [
    "L0/L1 离线理论估算，仅用于早期研究、趋势比较与量级筛选；不替代 FEM/实验，硬件 NOT_RELEASED。",
    "未调用 FEMM/Maxwell/PLECS 等外部求解器、RPC 或网络；不产生求解器结果/收敛证据。",
    "Dowell 为 1-D 无限宽箔、正弦稳态、切向磁场模型；不含端部、过孔/端接、气隙边缘场与 3-D 效应。",
    "Steinmetz 为经验模型（经典正弦公式，无直流偏置/波形/温升耦合）；材料库条目仅为研究参考，非已验证设计输入。",
    "漏感与寄生电容缺少完整绕组几何、层间绝缘/介电常数与耦合模型，保持 UNVERIFIED，不伪造数值。",
    "热仅做单节点稳态 ΔT=Rth*P 估算；不含耦合迭代、对流/辐射/接触热阻、温度相关材料参数。",
    "未提供温度时铜导体按 100 degC 默认假设；未给 sigma_s_m 时使用显式退火铜常数（见假设）。",
    "励磁电流为对称方波三角波估计，忽略磁滞、饱和非线性、气隙边缘磁通与端部效应。",
    "不编造材料参数、厂商磁芯尺寸、气隙或热阻；缺失项以 UNVERIFIED + 原因返回。",
]

_MISSING = object()

# ---------------------------------------------------------------------------
# Summary field table (canonical key -> alias keys)
# ---------------------------------------------------------------------------

_SUMMARY_FIELDS: list[tuple[str, tuple[str, ...]]] = [
    ("input_voltage_v", ("Vin",)),
    ("output_voltage_v", ("Vout",)),
    ("output_power_w", ("Pout",)),
    ("input_power_w", ("Pin",)),
    ("efficiency_target", ()),
    ("output_current_a", ("Iout",)),
    ("input_current_a", ("Iin",)),
    ("turns_ratio", ()),
    ("volts_per_turn_v_per_turn", ()),
    ("volt_seconds_per_turn_vs", ()),
    ("b_pk_t", ("Bmax", "Bpk")),
    ("delta_b_t", ()),
    ("lm_h", ("Lm",)),
    ("im_pk_a", ("Im_pk",)),
    ("gap_required_m", ("gap_m", "gap_required")),
    ("gap_input_m", ()),
    ("ae_m2", ()),
    ("aw_m2", ()),
    ("area_product_m4", ("Ap",)),
    ("ve_m3", ("Ve",)),
    ("b_peak_check_ratio", ()),
    ("skin_depth_m", ()),
    ("skin_depth_20c_m", ()),
    ("skin_depth_100c_m", ()),
    ("copper_resistivity_ohm_m", ()),
    ("j_cu_primary_a_per_m2", ()),
    ("j_cu_secondary_a_per_m2", ()),
    ("j_cu_a_per_m2", ("Jcu",)),
    ("foil_r_dc_per_m_ohm", ()),
    ("r_dc_primary_ohm", ("Rdc_primary",)),
    ("r_dc_secondary_ohm", ("Rdc_secondary",)),
    ("r_dc_total_ohm", ("Rdc",)),
    ("rac_ratio", ("Rac_ratio",)),
    ("r_ac_equivalent_ohm", ("Rac",)),
    ("p_cu_dc_w", ("Pcu_dc",)),
    ("p_cu_w", ("Pcu",)),
    ("p_core_w", ("Pcore",)),
    ("p_via_w", ("Pvia",)),
    ("r_via_single_ohm", ()),
    ("r_via_parallel_ohm", ()),
    ("j_via_a_per_m2", ()),
    ("total_loss_w", ()),
    ("efficiency_estimate", ()),
    ("temperature_rise_k", ()),
    ("hotspot_c", ()),
    ("leakage_inductance_h", ()),
    ("parasitic_capacitance_f", ()),
]
_SUMMARY_ALIASES: dict[str, tuple[str, ...]] = dict(_SUMMARY_FIELDS)


def _empty_summary(reason: str) -> tuple[dict[str, Any], dict[str, str]]:
    summary: dict[str, Any] = {}
    reasons: dict[str, str] = {}
    for canonical, aliases in _SUMMARY_FIELDS:
        for key in (canonical, *aliases):
            summary[key] = None
            reasons[key] = reason
    summary["reasons"] = reasons
    return summary, reasons


def _put_summary(
    summary: dict[str, Any],
    reasons: dict[str, str],
    canonical: str,
    value: Any,
    reason: str | None = None,
) -> None:
    keys = (canonical, *_SUMMARY_ALIASES[canonical])
    cleaned = _clean_number(value)
    if cleaned is None:
        for key in keys:
            summary[key] = None
            reasons[key] = reason or "无法计算（输入不足）"
        return
    for key in keys:
        summary[key] = cleaned
        reasons.pop(key, None)


# ---------------------------------------------------------------------------
# Small validation / value helpers
# ---------------------------------------------------------------------------


def _is_real_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError, TypeError):
        return False


def _is_integral(value: Any) -> bool:
    return isinstance(value, Integral) and not isinstance(value, bool)


def _clean_number(value: Any) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        try:
            number = float(value)
        except (OverflowError, ValueError, TypeError):
            return None
        return number if math.isfinite(number) else None
    return None


def _get_alias(mapping: Any, keys: tuple[str, ...]) -> tuple[Any, str | None]:
    if not isinstance(mapping, dict):
        return _MISSING, None
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key], key
    return _MISSING, None


def _fmt_range(unit: str, *, positive: bool, nonneg: bool, gt: float | None, ge: float | None, lt: float | None, le: float | None) -> str:
    parts: list[str] = []
    if positive:
        parts.append("> 0")
    if nonneg:
        parts.append(">= 0")
    if gt is not None:
        parts.append(f"> {gt:g}")
    if ge is not None:
        parts.append(f">= {ge:g}")
    if lt is not None:
        parts.append(f"< {lt:g}")
    if le is not None:
        parts.append(f"<= {le:g}")
    suffix = f" {unit}" if unit else ""
    return " 且 ".join(parts) + suffix


def _scaled_num(
    mapping: Any,
    specs: tuple[tuple[str, float], ...],
    path: str,
    errors: list[str],
    *,
    required: bool = False,
    positive: bool = False,
    nonneg: bool = False,
    gt: float | None = None,
    ge: float | None = None,
    lt: float | None = None,
    le: float | None = None,
    unit: str = "",
) -> tuple[float | None, str | None]:
    raw, key = _get_alias(mapping, tuple(name for name, _ in specs))
    if raw is _MISSING:
        if required:
            errors.append(f"缺少必填输入 {path}.{specs[0][0]}")
        return None, None
    assert key is not None
    scale = dict(specs)[key]
    if not _is_real_number(raw):
        errors.append(f"{path}.{key} 必须为有限数值，得到 {raw!r}")
        return None, key
    value = float(raw) * scale
    if not math.isfinite(value):
        errors.append(f"{path}.{key} 乘单位换算系数后溢出/非有限，得到 {raw!r}")
        return None, key
    ok = True
    if positive and not value > 0.0:
        ok = False
    if nonneg and value < 0.0:
        ok = False
    if gt is not None and not value > gt:
        ok = False
    if ge is not None and value < ge:
        ok = False
    if lt is not None and not value < lt:
        ok = False
    if le is not None and value > le:
        ok = False
    if not ok:
        bounds = _fmt_range(unit, positive=positive, nonneg=nonneg, gt=gt, ge=ge, lt=lt, le=le)
        errors.append(f"{path}.{key} 超出允许范围（{bounds}），得到 {raw!r}")
        return None, key
    return value, key


def _int_field(
    mapping: Any,
    keys: tuple[str, ...],
    path: str,
    errors: list[str],
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> tuple[int | None, str | None]:
    raw, key = _get_alias(mapping, keys)
    if raw is _MISSING:
        return None, None
    assert key is not None
    if not _is_integral(raw):
        errors.append(f"{path}.{key} 必须为整数，得到 {raw!r}")
        return None, key
    value = int(raw)
    if min_val is not None and value < min_val:
        errors.append(f"{path}.{key} 必须 >= {min_val}，得到 {raw!r}")
        return None, key
    if max_val is not None and value > max_val:
        errors.append(f"{path}.{key} 必须 <= {max_val}，得到 {raw!r}")
        return None, key
    return value, key


def _str_field(
    mapping: Any,
    keys: tuple[str, ...],
    path: str,
    errors: list[str],
    *,
    required: bool = False,
) -> tuple[str | None, str | None]:
    raw, key = _get_alias(mapping, keys)
    if raw is _MISSING:
        if required:
            errors.append(f"缺少必填输入 {path}.{keys[0]}")
        return None, None
    assert key is not None
    if not isinstance(raw, str) or not raw.strip():
        errors.append(f"{path}.{key} 必须为非空字符串，得到 {raw!r}")
        return None, key
    return raw.strip(), key


def _parse_layer_sequence(raw: Any, path: str, errors: list[str]) -> list[dict[str, Any]] | None:
    """Parse a layer sequence into [{'role': 'P'|'S', 'sign': +-1, 'index': i}]."""
    tokens: list[Any]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            errors.append(f"{path} 不能为空字符串")
            return None
        parts = [part for part in re.split(r"[\s,|/;]+", text) if part]
        if len(parts) == 1 and len(parts[0]) > 1 and all(ch.upper() in ("P", "S") for ch in parts[0]):
            parts = list(parts[0])
        elif len(parts) == 1 and "-" in parts[0]:
            hyphen_parts = parts[0].split("-")
            # Treat "S-P-P-S" as a separator list, but keep sign tokens like "P-" / "-P" intact.
            if len(hyphen_parts) > 1 and all(hp for hp in hyphen_parts):
                parts = hyphen_parts
        tokens = parts
    elif isinstance(raw, (list, tuple)):
        tokens = list(raw)
    else:
        errors.append(f"{path} 必须为字符串或列表，得到 {raw!r}")
        return None
    if not tokens:
        errors.append(f"{path} 不能为空")
        return None
    parsed: list[dict[str, Any]] = []
    for idx, token in enumerate(tokens):
        sign = 1
        if isinstance(token, dict):
            role_raw = token.get("winding", token.get("role", token.get("type")))
            sign_raw = token.get("sign", 1)
            if sign_raw in (-1, 1):
                sign = int(sign_raw)
            elif isinstance(sign_raw, str) and sign_raw.strip() in ("+", "-", "+1", "-1"):
                sign = -1 if sign_raw.strip().startswith("-") else 1
            else:
                errors.append(f"{path}[{idx}].sign 必须为 +1/-1，得到 {sign_raw!r}")
                return None
        else:
            role_raw = token
        if not isinstance(role_raw, str) or not role_raw.strip():
            errors.append(f"{path}[{idx}] 必须为表示初级/次级的字符串（P/PRI/SEC）或含 winding 的对象，得到 {token!r}")
            return None
        text = role_raw.strip().upper()
        if text.startswith("+"):
            text = text[1:]
        elif text.startswith("-"):
            sign = -sign
            text = text[1:]
        if text.endswith("+"):
            text = text[:-1]
        elif text.endswith("-"):
            sign = -sign
            text = text[:-1]
        if text.startswith("P") or "初" in text:
            role = "P"
        elif text.startswith("S") or "次" in text or "副" in text:
            role = "S"
        else:
            errors.append(f"{path}[{idx}] 无法识别层角色 {role_raw!r}（需以 P/PRIMARY 或 S/SECONDARY 开头）")
            return None
        parsed.append({"index": idx + 1, "role": role, "sign": sign, "token": str(role_raw)})
    return parsed


# ---------------------------------------------------------------------------
# Input normalisation
# ---------------------------------------------------------------------------

_VIN_KEYS = ("input_voltage_v", "vin_v", "vin", "input_voltage", "voltage_in_v", "v_in_v")
_VOUT_KEYS = ("output_voltage_v", "vout_v", "vout", "output_voltage", "voltage_out_v", "v_out_v")
_POUT_KEYS = ("output_power_w", "pout_w", "pout", "output_power", "power_w", "p_out_w")
_FREQ_KEYS = ("frequency_hz", "f_hz", "frequency", "fsw_hz", "switching_frequency_hz", "fs_hz", "f_sw_hz")
_ETA_KEYS = ("efficiency_target", "efficiency", "target_efficiency", "eta_target", "eta")
_AMB_KEYS = ("ambient_c", "ambient_temp_c", "t_ambient_c", "ta_c", "ambient_temperature_c")
_TMAX_KEYS = ("max_temp_c", "max_temperature_c", "t_max_c", "max_allowed_temp_c", "hotspot_limit_c")
_TOP_WINDING_TEMP_KEYS = (
    "winding_temp_c",
    "copper_temp_c",
    "operating_temp_c",
    "winding_temperature_c",
    "copper_temperature_c",
)
_TOP_CORE_TEMP_KEYS = ("core_loss_temp_c", "core_temp_c", "core_material_temp_c")
_BRIDGE_KEYS = ("llc_bridge", "bridge", "bridge_type")
_VPRI_KEYS = ("primary_voltage_amplitude_v", "vpri_pk_v", "primary_voltage_v")


def _normalize_project(project: Any) -> tuple[dict[str, Any], list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(project, dict):
        return {}, [f"project 必须为字典对象，得到 {type(project).__name__}"], []

    # ---- top-level scalar inputs ----
    name = "unnamed_project"
    raw_name, _ = _get_alias(project, ("name", "project_name", "title"))
    if raw_name is not _MISSING:
        if isinstance(raw_name, str):
            if raw_name.strip():
                name = raw_name.strip()
        else:
            errors.append(f"project.name 必须为字符串，得到 {raw_name!r}")

    topology_raw, topology_key = _get_alias(project, ("topology", "topology_type", "converter_topology"))
    topology = "generic"
    if topology_raw is not _MISSING:
        if not isinstance(topology_raw, str):
            errors.append(f"project.{topology_key} 必须为字符串 'LLC' 或 'generic'，得到 {topology_raw!r}")
        elif topology_raw.strip():
            tok = topology_raw.strip()
            if "LLC" in tok.upper():
                topology = "LLC"
            elif tok.lower() == "generic":
                topology = "generic"
            else:
                errors.append(f"project.{topology_key} 不支持的拓扑 {topology_raw!r}（仅支持 'LLC' / 'generic'）")

    vin, vin_key = _scaled_num(
        project, tuple((k, 1.0) for k in _VIN_KEYS), "project", errors,
        required=True, positive=True, le=1.0e6, unit="V",
    )
    vout, vout_key = _scaled_num(
        project, tuple((k, 1.0) for k in _VOUT_KEYS), "project", errors,
        required=True, positive=True, le=1.0e6, unit="V",
    )
    pout, pout_key = _scaled_num(
        project, tuple((k, 1.0) for k in _POUT_KEYS), "project", errors,
        required=True, positive=True, le=1.0e9, unit="W",
    )
    freq, freq_key = _scaled_num(
        project, tuple((k, 1.0) for k in _FREQ_KEYS), "project", errors,
        required=True, positive=True, le=1.0e9, unit="Hz",
    )

    eta, eta_key = _scaled_num(
        project, tuple((k, 1.0) for k in _ETA_KEYS), "project", errors,
        positive=True, le=100.0, unit="1 (或百分数 1-100)",
    )
    eta_source = f"project.{eta_key}" if eta_key else None
    if eta is not None and eta > 1.0:
        if eta <= 100.0:
            warnings.append(
                f"efficiency_target={eta!r} 大于 1，按百分数解释并归一化为 {eta / 100.0!r}（源键 project.{eta_key}）"
            )
            eta = eta / 100.0
            eta_source = f"project.{eta_key} (percent -> fraction)"
    amb, amb_key = _scaled_num(
        project, tuple((k, 1.0) for k in _AMB_KEYS), "project", errors,
        gt=-273.15, le=300.0, unit="degC",
    )
    tmax, tmax_key = _scaled_num(
        project, tuple((k, 1.0) for k in _TMAX_KEYS), "project", errors,
        gt=-273.15, le=500.0, unit="degC",
    )
    if amb is not None and tmax is not None and not tmax > amb:
        errors.append(f"project.max_temp_c 必须大于 ambient_c，得到 ambient={amb!r} degC, max={tmax!r} degC")

    op_temp, op_temp_key = _scaled_num(
        project, tuple((k, 1.0) for k in _TOP_WINDING_TEMP_KEYS), "project", errors,
        gt=-273.15, le=500.0, unit="degC",
    )
    winding_temp_source = f"project.{op_temp_key}" if op_temp_key else None
    winding_temp_is_default = False
    if op_temp is None:
        if tmax is not None:
            op_temp = tmax
            winding_temp_source = f"project.{tmax_key} (max_temp_c as copper operating temperature)"
            warnings.append(
                "未提供 winding/copper 温度，按 project.max_temp_c 作为铜导体工作温度计算（显式假设）"
            )
        else:
            op_temp = DEFAULT_COPPER_TEMP_C
            winding_temp_source = "default assumption 100 degC (no winding_temp_c / max_temp_c provided)"
            winding_temp_is_default = True
            warnings.append(
                "未提供绕组/铜温度与 max_temp_c，按默认 100 degC 计算铜电阻率/趋肤深度（显式假设，非材料常数）"
            )

    # ---- LLC bridge / primary voltage amplitude ----
    llc_block = project.get("llc")
    if llc_block is not None and not isinstance(llc_block, dict):
        errors.append(f"project.llc 必须为字典对象，得到 {type(llc_block).__name__}")
        llc_block = {}
    if not isinstance(llc_block, dict):
        llc_block = {}

    bridge_raw, bridge_key = _get_alias(project, _BRIDGE_KEYS)
    bridge_path = "project"
    if bridge_raw is _MISSING:
        bridge_raw, bridge_key = _get_alias(llc_block, _BRIDGE_KEYS)
        bridge_path = "llc"
    bridge: str | None = None
    if bridge_raw is not _MISSING:
        if not isinstance(bridge_raw, str) or not bridge_raw.strip():
            errors.append(f"{bridge_path}.{bridge_key} 必须为 'full' 或 'half'，得到 {bridge_raw!r}")
        else:
            btok = bridge_raw.strip().lower().replace("-", "_").replace(" ", "_")
            if btok in ("full", "full_bridge"):
                bridge = "full"
            elif btok in ("half", "half_bridge"):
                bridge = "half"
            else:
                errors.append(f"{bridge_path}.{bridge_key} 不支持的桥式 {bridge_raw!r}（仅支持 'full' / 'half'）")

    vpri_amp, vpri_key = _scaled_num(
        project, tuple((k, 1.0) for k in _VPRI_KEYS), "project", errors,
        positive=True, le=1.0e6, unit="V",
    )
    vpri_source = f"project.{vpri_key}" if vpri_key else None
    if vpri_amp is None:
        vpri_amp, vpri_key = _scaled_num(
            llc_block, tuple((k, 1.0) for k in _VPRI_KEYS), "llc", errors,
            positive=True, le=1.0e6, unit="V",
        )
        if vpri_key:
            vpri_source = f"llc.{vpri_key}"

    # copper resistivity for windings (winding.sigma_s_m overrides)
    default_rho = copper_resistivity(op_temp) if isinstance(op_temp, float) else COPPER_RHO_20_OHM_M

    # ---- core ----
    core_raw = project.get("core")
    core_present = core_raw is not None
    if core_raw is not None and not isinstance(core_raw, dict):
        errors.append(f"project.core 必须为字典对象，得到 {type(core_raw).__name__}")
        core_raw = {}
    core_in: dict[str, Any] = core_raw if isinstance(core_raw, dict) else {}

    core_ae, ae_key = _scaled_num(core_in, (("ae_m2", 1.0), ("ae", 1.0), ("effective_area_m2", 1.0), ("core_area_m2", 1.0), ("ae_mm2", 1.0e-6)), "core", errors, positive=True, ge=1.0e-12, le=10.0, unit="m^2")
    core_le, le_key = _scaled_num(core_in, (("le_m", 1.0), ("le", 1.0), ("effective_length_m", 1.0), ("magnetic_path_length_m", 1.0), ("le_mm", 1.0e-3)), "core", errors, positive=True, ge=1.0e-9, le=100.0, unit="m")
    core_ve, ve_key = _scaled_num(core_in, (("ve_m3", 1.0), ("ve", 1.0), ("effective_volume_m3", 1.0), ("core_volume_m3", 1.0), ("ve_cm3", 1.0e-6)), "core", errors, positive=True, ge=1.0e-18, le=10.0, unit="m^3")
    core_aw, aw_key = _scaled_num(core_in, (("window_area_m2", 1.0), ("aw_m2", 1.0), ("wa_m2", 1.0), ("window_area", 1.0), ("winding_window_area_m2", 1.0), ("aw_mm2", 1.0e-6)), "core", errors, positive=True, ge=1.0e-12, le=10.0, unit="m^2")
    core_bmax, bmax_key = _scaled_num(core_in, (("bmax_t", 1.0), ("b_max_t", 1.0), ("b_sat_t", 1.0), ("bsat_t", 1.0), ("b_saturation_t", 1.0)), "core", errors, positive=True, le=3.0, unit="T")
    core_gap, gap_key = _scaled_num(core_in, (("gap_m", 1.0), ("air_gap_m", 1.0), ("lg_m", 1.0), ("gap_length_m", 1.0), ("total_gap_m", 1.0), ("gap_mm", 1.0e-3)), "core", errors, nonneg=True, le=0.5, unit="m")
    core_mu, mu_key = _scaled_num(core_in, (("mu_r", 1.0), ("relative_permeability", 1.0), ("mur", 1.0), ("mu_relative", 1.0), ("mu", 1.0)), "core", errors, positive=True, le=1.0e8, unit="1")
    if core_mu is not None and core_mu < 1.0:
        warnings.append(f"core.mu_r={core_mu!r} < 1，超出常规磁芯相对磁导率范围，请核对输入")
    core_al_h, al_key = _scaled_num(core_in, (("al_nh", 1.0e-9), ("al_nh_per_turn2", 1.0e-9), ("al_nh_n2", 1.0e-9)), "core", errors, positive=True, le=10.0, unit="H/N^2 (input nH/N^2)")
    if core_al_h is None:
        core_al_h, al_key = _scaled_num(core_in, (("al_h", 1.0), ("al_h_per_turn2", 1.0)), "core", errors, positive=True, le=10.0, unit="H/N^2")
    core_material, mat_key = _str_field(core_in, ("material", "core_material", "grade"), "core", errors)
    if core_material is None:
        # A blank material string (e.g. unselected UI field) is treated as missing, not as a hard error.
        raw_mat, raw_mat_key = _get_alias(core_in, ("material", "core_material", "grade"))
        if raw_mat is not _MISSING and isinstance(raw_mat, str) and not raw_mat.strip():
            core_material = None
            mat_key = raw_mat_key
            errors[:] = [e for e in errors if not e.startswith(f"core.{raw_mat_key}")]
        elif raw_mat is not _MISSING and not isinstance(raw_mat, str):
            pass  # type error already recorded by _str_field
    core_target_lm, tlm_key = _scaled_num(core_in, (("target_lm_h", 1.0), ("lm_target_h", 1.0), ("desired_lm_h", 1.0), ("target_magnetizing_inductance_h", 1.0), ("lm_design_h", 1.0)), "core", errors, positive=True, le=1.0e3, unit="H")
    if core_target_lm is None:
        core_target_lm, tlm_key = _scaled_num(project, (("target_lm_h", 1.0), ("lm_target_h", 1.0), ("desired_lm_h", 1.0), ("target_magnetizing_inductance_h", 1.0), ("lm_design_h", 1.0)), "project", errors, positive=True, le=1.0e3, unit="H")
        if tlm_key:
            tlm_key = "project." + tlm_key

    # core loss temperature: core dict first, then explicit project keys
    core_temp, core_temp_key = _scaled_num(core_in, (("temp_c", 1.0), ("core_loss_temp_c", 1.0), ("core_loss_temperature_c", 1.0)), "core", errors, gt=-273.15, le=500.0, unit="degC")
    core_temp_source = f"core.{core_temp_key}" if core_temp_key else None
    if core_temp is None:
        core_temp, core_temp_key = _scaled_num(project, tuple((k, 1.0) for k in _TOP_CORE_TEMP_KEYS), "project", errors, gt=-273.15, le=500.0, unit="degC")
        if core_temp_key:
            core_temp_source = f"project.{core_temp_key}"
    if core_temp is None and op_temp_key is not None:
        core_temp = op_temp
        core_temp_source = f"project.{op_temp_key}"
    if core_temp is None and tmax is not None:
        core_temp = tmax
        core_temp_source = f"project.{tmax_key}"
    if core_temp is None and amb is not None:
        # Ambient alone is not accepted as core-loss temperature: core loss must not be under-estimated.
        pass

    # Steinmetz parameters: nested core.steinmetz or flat core keys
    steinmetz: dict[str, Any] | None = None
    stz_raw = core_in.get("steinmetz") if isinstance(core_in, dict) else None
    flat_k, flat_k_key = _get_alias(core_in, ("steinmetz_k", "k"))
    flat_a, flat_a_key = _get_alias(core_in, ("steinmetz_alpha", "alpha"))
    flat_b, flat_b_key = _get_alias(core_in, ("steinmetz_beta", "beta"))
    stz_container: dict[str, Any] | None = None
    stz_path = "core.steinmetz"
    if stz_raw is not None:
        if not isinstance(stz_raw, dict):
            errors.append(f"core.steinmetz 必须为包含 k/alpha/beta 的字典，得到 {stz_raw!r}")
        else:
            stz_keys = ("k", "steinmetz_k", "alpha", "steinmetz_alpha", "beta", "steinmetz_beta")
            any_value = any(stz_raw.get(key) is not None for key in stz_keys)
            if any_value:
                stz_container = stz_raw
            # else: empty placeholder dict {}/all-None -> treated as absent (UNVERIFIED, not invalid)
    elif flat_k is not _MISSING or flat_a is not _MISSING or flat_b is not _MISSING:
        stz_container = {
            "k": flat_k if flat_k is not _MISSING else None,
            "alpha": flat_a if flat_a is not _MISSING else None,
            "beta": flat_b if flat_b is not _MISSING else None,
        }
        stz_path = "core"
    if stz_container is not None:
        stz_k, _ = _scaled_num(stz_container, (("k", 1.0), ("steinmetz_k", 1.0)), stz_path, errors, required=True, positive=True, unit="W/m^3/(Hz^alpha*T^beta)")
        stz_alpha, _ = _scaled_num(stz_container, (("alpha", 1.0), ("steinmetz_alpha", 1.0)), stz_path, errors, required=True, positive=True, le=10.0, unit="1")
        stz_beta, _ = _scaled_num(stz_container, (("beta", 1.0), ("steinmetz_beta", 1.0)), stz_path, errors, required=True, positive=True, le=10.0, unit="1")
        unit_note_raw = stz_container.get("unit_note")
        unit_note: str | None = None
        if unit_note_raw is not None:
            if isinstance(unit_note_raw, str):
                unit_note = unit_note_raw.strip()
            else:
                errors.append(f"{stz_path}.unit_note 必须为字符串，得到 {unit_note_raw!r}")
        if stz_k is not None and stz_alpha is not None and stz_beta is not None:
            steinmetz = {
                "k": stz_k,
                "alpha": stz_alpha,
                "beta": stz_beta,
                "unit_note": unit_note,
            }

    core = {
        "present": core_present,
        "material": core_material,
        "material_key": f"core.{mat_key}" if mat_key else None,
        "ae_m2": core_ae,
        "le_m": core_le,
        "ve_m3": core_ve,
        "window_area_m2": core_aw,
        "bmax_t": core_bmax,
        "gap_m": core_gap,
        "mu_r": core_mu,
        "al_h": core_al_h,
        "al_nh": None if core_al_h is None else core_al_h * 1.0e9,
        "target_lm_h": core_target_lm,
        "target_lm_key": tlm_key,
        "temp_c": core_temp,
        "temp_source": core_temp_source,
        "steinmetz": steinmetz,
        "keys": {
            "ae": ae_key, "le": le_key, "ve": ve_key, "window_area": aw_key,
            "bmax": bmax_key, "gap": gap_key, "mu_r": mu_key, "al": al_key,
            "material": mat_key, "target_lm": tlm_key,
        },
    }

    # ---- winding ----
    winding_raw = project.get("winding")
    winding_present = winding_raw is not None
    if winding_raw is not None and not isinstance(winding_raw, dict):
        errors.append(f"project.winding 必须为字典对象，得到 {type(winding_raw).__name__}")
        winding_raw = {}
    win_in: dict[str, Any] = winding_raw if isinstance(winding_raw, dict) else {}

    layers, layers_key = _int_field(win_in, ("layers", "layer_count", "n_layers", "num_layers"), "winding", errors, min_val=1, max_val=32)
    np_turns, np_key = _int_field(win_in, ("primary_turns", "np", "n_primary", "primary_turns_count", "n_p", "n_primary_turns"), "winding", errors, min_val=1, max_val=100000)
    ns_turns, ns_key = _int_field(win_in, ("secondary_turns", "ns", "n_secondary", "secondary_turns_count", "n_s", "n_secondary_turns"), "winding", errors, min_val=1, max_val=100000)
    foil_t, foil_t_key = _scaled_num(
        win_in,
        (("foil_thickness_m", 1.0), ("foil_thickness_mm", 1.0e-3), ("foil_thickness_um", 1.0e-6), ("copper_thickness_m", 1.0), ("copper_thickness_mm", 1.0e-3)),
        "winding", errors, positive=True, ge=1.0e-9, le=0.1, unit="m",
    )
    foil_w, foil_w_key = _scaled_num(
        win_in,
        (("foil_width_m", 1.0), ("foil_width_mm", 1.0e-3), ("winding_width_m", 1.0), ("winding_width_mm", 1.0e-3), ("conductor_width_m", 1.0)),
        "winding", errors, positive=True, ge=1.0e-9, le=10.0, unit="m",
    )
    win_sigma, win_sigma_key = _scaled_num(
        win_in, (("sigma_s_m", 1.0), ("sigma_s_per_m", 1.0), ("conductivity_s_m", 1.0), ("conductivity_s_per_m", 1.0)),
        "winding", errors, positive=True, ge=1.0e3, le=1.0e12, unit="S/m",
    )
    if win_sigma is not None and not (1.0e6 <= win_sigma <= 1.0e9):
        warnings.append(f"winding.sigma_s_m={win_sigma!r} S/m 超出常见铜/铝导体范围（1e6-1e9 S/m），请核对单位")
    par_p, par_p_key = _int_field(win_in, ("parallel_primary", "parallel_primary_count", "primary_parallel", "n_parallel_primary"), "winding", errors, min_val=1, max_val=1024)
    par_s, par_s_key = _int_field(win_in, ("parallel_secondary", "parallel_secondary_count", "secondary_parallel", "n_parallel_secondary"), "winding", errors, min_val=1, max_val=1024)
    fill_factor, fill_key = _scaled_num(win_in, (("fill_factor", 1.0), ("copper_fill_factor", 1.0), ("window_fill_factor", 1.0)), "winding", errors, positive=True, le=1.0, unit="1")
    mlt, mlt_key = _scaled_num(
        win_in,
        (("mean_turn_length_m", 1.0), ("mean_turn_length_mm", 1.0e-3), ("mtl_m", 1.0), ("mean_length_per_turn_m", 1.0), ("turn_length_m", 1.0), ("average_turn_length_m", 1.0), ("avg_turn_length_m", 1.0), ("length_per_turn_m", 1.0)),
        "winding", errors, positive=True, ge=1.0e-9, le=100.0, unit="m",
    )
    if mlt is None and mlt_key is None:
        mlt, mlt_key = _scaled_num(
            project, (("mean_turn_length_m", 1.0), ("mtl_m", 1.0)), "project", errors, positive=True, ge=1.0e-9, le=100.0, unit="m"
        )
        if mlt_key:
            mlt_key = "project." + mlt_key
    ip_rms_in, ip_rms_key = _scaled_num(
        win_in,
        tuple((k, 1.0) for k in ("primary_current_rms_a", "i_primary_rms_a", "ip_rms_a", "pri_current_rms_a", "primary_rms_current_a")),
        "winding", errors, nonneg=True, le=1.0e6, unit="A",
    )
    is_rms_in, is_rms_key = _scaled_num(
        win_in,
        tuple((k, 1.0) for k in ("secondary_current_rms_a", "i_secondary_rms_a", "is_rms_a", "sec_current_rms_a", "secondary_rms_current_a")),
        "winding", errors, nonneg=True, le=1.0e6, unit="A",
    )

    seq_raw, seq_key = _get_alias(
        win_in,
        ("layer_sequence", "layers_sequence", "winding_layer_sequence", "layer_order", "layer_roles", "layer_stack", "sequence", "stack"),
    )
    if isinstance(seq_raw, str) and not seq_raw.strip():
        seq_raw, seq_key = _MISSING, None
    elif isinstance(seq_raw, (list, tuple)) and len(seq_raw) == 0:
        seq_raw, seq_key = _MISSING, None
    layer_sequence: list[dict[str, Any]] | None = None
    if seq_raw is not _MISSING:
        layer_sequence = _parse_layer_sequence(seq_raw, f"winding.{seq_key}", errors)
        if layer_sequence is not None:
            if layers is None and layers_key is None:
                layers = len(layer_sequence)
                layers_key = f"{seq_key} (derived)"
            elif layers is not None and len(layer_sequence) != layers:
                errors.append(f"winding.{seq_key} 长度 {len(layer_sequence)} 与 winding.layers={layers} 不一致")
                layer_sequence = None

    if win_sigma is not None:
        rho_w = 1.0 / win_sigma
        rho_w_source = f"1 / winding.{win_sigma_key} (assumed at operating temperature {op_temp!r} degC, no temperature correction)"
        rho_w_note = "winding.sigma_s_m 由项目给定，直接取 rho=1/sigma（假设该电导率对应工作温度，不再做温度修正）"
    else:
        rho_w = default_rho
        rho_w_source = f"copper_resistivity(T={op_temp!r} degC) from planarmag.analytical.conductor"
        rho_w_note = _COPPER_CONSTANT_NOTE

    winding = {
        "present": winding_present,
        "layers": layers,
        "layers_key": layers_key,
        "primary_turns": np_turns,
        "primary_turns_key": np_key,
        "secondary_turns": ns_turns,
        "secondary_turns_key": ns_key,
        "foil_thickness_m": foil_t,
        "foil_thickness_key": foil_t_key,
        "foil_width_m": foil_w,
        "foil_width_key": foil_w_key,
        "sigma_s_m": win_sigma,
        "sigma_key": win_sigma_key,
        "rho_ohm_m": rho_w,
        "rho_source": rho_w_source,
        "rho_note": rho_w_note,
        "parallel_primary": par_p if par_p is not None else 1,
        "parallel_primary_key": par_p_key,
        "parallel_secondary": par_s if par_s is not None else 1,
        "parallel_secondary_key": par_s_key,
        "fill_factor": fill_factor,
        "mean_turn_length_m": mlt,
        "mean_turn_length_key": mlt_key,
        "layer_sequence": layer_sequence,
        "layer_sequence_key": seq_key if seq_raw is not _MISSING else None,
        "primary_current_rms_a": ip_rms_in,
        "primary_current_rms_key": ip_rms_key,
        "secondary_current_rms_a": is_rms_in,
        "secondary_current_rms_key": is_rms_key,
    }

    # ---- vias ----
    vias_raw = project.get("vias")
    vias_present = vias_raw is not None
    if vias_raw is not None and not isinstance(vias_raw, dict):
        errors.append(f"project.vias 必须为字典对象，得到 {type(vias_raw).__name__}")
        vias_raw = {}
    vias_in: dict[str, Any] = vias_raw if isinstance(vias_raw, dict) else {}
    via_count, vc_key = _int_field(vias_in, ("count", "n_vias", "n", "quantity", "via_count"), "vias", errors, min_val=1, max_val=100000)
    via_d, vd_key = _scaled_num(vias_in, (("finished_diameter_m", 1.0), ("finished_diameter_mm", 1.0e-3), ("diameter_m", 1.0), ("finished_hole_diameter_m", 1.0)), "vias", errors, positive=True, ge=1.0e-9, le=0.5, unit="m")
    via_plating, vp_key = _scaled_num(vias_in, (("plating_m", 1.0), ("plating_thickness_m", 1.0), ("plating_um", 1.0e-6), ("plating_thickness_um", 1.0e-6), ("plating_mm", 1.0e-3)), "vias", errors, positive=True, ge=1.0e-9, le=0.05, unit="m")
    via_len, vl_key = _scaled_num(vias_in, (("length_m", 1.0), ("via_length_m", 1.0), ("barrel_length_m", 1.0), ("effective_length_m", 1.0), ("length_mm", 1.0e-3), ("via_length_mm", 1.0e-3)), "vias", errors, positive=True, ge=1.0e-9, le=10.0, unit="m")
    via_sigma, vs_key = _scaled_num(vias_in, (("sigma_s_m", 1.0), ("sigma_s_per_m", 1.0), ("conductivity_s_m", 1.0)), "vias", errors, positive=True, ge=1.0e3, le=1.0e12, unit="S/m")
    if via_sigma is not None and not (1.0e6 <= via_sigma <= 1.0e9):
        warnings.append(f"vias.sigma_s_m={via_sigma!r} S/m 超出常见铜/铝导体范围（1e6-1e9 S/m），请核对单位")
    via_current_in, via_current_key = _scaled_num(vias_in, (("current_a", 1.0), ("current_rms_a", 1.0), ("i_a", 1.0), ("i_rms_a", 1.0), ("via_current_a", 1.0), ("total_current_a", 1.0)), "vias", errors, nonneg=True, le=1.0e6, unit="A")
    if via_sigma is not None:
        rho_v = 1.0 / via_sigma
        rho_v_source = f"1 / vias.{vs_key} (assumed at operating temperature {op_temp!r} degC, no temperature correction)"
        rho_v_note = "vias.sigma_s_m 由项目给定，直接取 rho=1/sigma（假设对应工作温度，不再做温度修正）"
    else:
        rho_v = default_rho
        rho_v_source = f"copper_resistivity(T={op_temp!r} degC) from planarmag.analytical.conductor"
        rho_v_note = _COPPER_CONSTANT_NOTE
    vias = {
        "present": vias_present,
        "count": via_count,
        "count_key": vc_key,
        "finished_diameter_m": via_d,
        "finished_diameter_key": vd_key,
        "plating_m": via_plating,
        "plating_key": vp_key,
        "length_m": via_len,
        "length_key": vl_key,
        "sigma_s_m": via_sigma,
        "sigma_key": vs_key,
        "rho_ohm_m": rho_v,
        "rho_source": rho_v_source,
        "rho_note": rho_v_note,
        "current_a": via_current_in,
        "current_key": via_current_key,
    }

    # ---- thermal ----
    thermal_raw = project.get("thermal")
    if thermal_raw is not None and not isinstance(thermal_raw, dict):
        errors.append(f"project.thermal 必须为字典对象，得到 {type(thermal_raw).__name__}")
        thermal_raw = {}
    thermal_in: dict[str, Any] = thermal_raw if isinstance(thermal_raw, dict) else {}
    rth, rth_key = _scaled_num(
        thermal_in,
        (("rth_k_per_w", 1.0), ("thermal_resistance_k_per_w", 1.0), ("theta_ja_k_per_w", 1.0), ("rth_ja_k_per_w", 1.0), ("rth_k_w", 1.0)),
        "thermal", errors, nonneg=True, le=1.0e6, unit="K/W",
    )
    rth_path = "thermal"
    if rth is None and rth_key is None:
        rth, rth_key = _scaled_num(
            project,
            (("rth_k_per_w", 1.0), ("thermal_resistance_k_per_w", 1.0), ("theta_ja_k_per_w", 1.0), ("rth_ja_k_per_w", 1.0)),
            "project", errors, nonneg=True, le=1.0e6, unit="K/W",
        )
        if rth_key:
            rth_key = "project." + rth_key
            rth_path = "project"
    thermal_power_in, thermal_power_key = _scaled_num(
        thermal_in, (("power_w", 1.0), ("loss_w", 1.0), ("total_loss_w", 1.0), ("p_w", 1.0)),
        "thermal", errors, nonneg=True, le=1.0e9, unit="W",
    )
    if thermal_power_in is None and thermal_power_key is None:
        thermal_power_in, thermal_power_key = _scaled_num(
            project, (("thermal_power_w", 1.0), ("dissipation_w", 1.0)), "project", errors, nonneg=True, le=1.0e9, unit="W"
        )
        if thermal_power_key:
            thermal_power_key = "project." + thermal_power_key
    thermal = {
        "present": thermal_raw is not None,
        "rth_k_per_w": rth,
        "rth_key": rth_key,
        "power_w": thermal_power_in,
        "power_key": thermal_power_key,
    }

    # ---- resolved primary voltage amplitude ----
    if vpri_amp is not None:
        pass
    elif topology == "LLC" and bridge == "half":
        vpri_amp = vin / 2.0
        vpri_source = "derived: input_voltage_v / 2 (LLC half-bridge primary square-wave amplitude)"
    elif topology == "LLC":
        vpri_amp = vin
        vpri_source = "derived: input_voltage_v (LLC full-bridge convention; override with primary_voltage_amplitude_v or llc_bridge='half')"
    else:
        vpri_amp = vin
        vpri_source = "derived: input_voltage_v (generic symmetric square-wave primary amplitude assumption)"

    core["ve_source"] = "provided" if core_ve is not None else ("Ae*le approximation" if (core_ae is not None and core_le is not None) else None)

    norm: dict[str, Any] = {
        "name": name,
        "topology": topology,
        "input_voltage_v": vin,
        "output_voltage_v": vout,
        "output_power_w": pout,
        "frequency_hz": freq,
        "efficiency_target": eta,
        "efficiency_target_source": eta_source,
        "ambient_c": amb,
        "max_temp_c": tmax,
        "winding_temp_c": op_temp,
        "winding_temp_source": winding_temp_source,
        "winding_temp_is_default": winding_temp_is_default,
        "bridge": bridge,
        "primary_voltage_amplitude_v": vpri_amp,
        "primary_voltage_amplitude_source": vpri_source,
        "copper_rho_ohm_m": rho_w,
        "copper_rho_source": rho_w_source,
        "copper_rho_note": rho_w_note,
        "core": core,
        "winding": winding,
        "vias": vias,
        "thermal": thermal,
    }
    return norm, errors, warnings


# ---------------------------------------------------------------------------
# Record helpers
# ---------------------------------------------------------------------------


def _src(symbol: str, source: str, value: Any, unit: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"symbol": symbol, "source": source, "value": _clean_number(value)}
    if unit is not None:
        item["unit"] = unit
    return item


def _missing_src(symbol: str, missing_paths: str) -> dict[str, Any]:
    return {"symbol": symbol, "source": f"missing: {missing_paths}", "value": None}


def _rec(
    record_id: str,
    group: str,
    name: str,
    symbol: str,
    value: Any,
    unit: str,
    formula: str,
    inputs: list[dict[str, Any]],
    assumptions: list[str],
    source_module: str,
    status: str = "VALID",
    note: str = "",
    *,
    display: tuple[float, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if status not in ("VALID", "WARN", "UNVERIFIED"):
        raise ValueError(f"invalid record status {status!r}")
    cleaned = _clean_number(value)
    if status != "UNVERIFIED" and cleaned is None:
        status = "UNVERIFIED"
        cleaned = None
        note = (note + "; " if note else "") + "结果非有限/无法计算"
    if status == "UNVERIFIED":
        cleaned = None
    record: dict[str, Any] = {
        "id": record_id,
        "key": record_id,
        "group": group,
        "name": name,
        "symbol": symbol,
        "value": cleaned,
        "unit": unit,
        "si_unit": unit,
        "formula": formula,
        "inputs": inputs,
        "input_sources": inputs,
        "assumptions": list(assumptions),
        "source_module": source_module,
        "status": status,
        "note": note,
    }
    if display is not None and cleaned is not None:
        dval = _clean_number(cleaned * display[0])
        if dval is not None:
            record["display_value"] = dval
            record["display_unit"] = display[1]
    if extra:
        record.update(extra)
    return record


def _normalise_layer_roles(layer_sequence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    roles: list[dict[str, Any]] = []
    for item in layer_sequence:
        base_sign = 1 if item["role"] == "P" else -1
        roles.append(
            {
                "index": item["index"],
                "role": item["role"],
                "sign": base_sign * item.get("sign", 1),
                "token": item["token"],
            }
        )
    return roles


def _unit_note_suspicious(unit_note: str | None) -> bool:
    """Heuristic guard: flag unit_note that clearly names non-SI Steinmetz units.

    Coefficients are always used in the SI convention of core_loss.py
    (f in Hz, B in T, P_v in W/m^3).  When unit_note mentions only non-SI
    units (kHz / mT / kW/m^3 / mW/cm^3) without also naming the SI target
    units, we refuse the calculation instead of silently mis-scaling k.
    """
    if not unit_note:
        return False
    text = unit_note.lower().replace(" ", "").replace("³", "3").replace("²", "2")
    non_si = any(tok in text for tok in ("khz", "kw/m3", "mw/cm3", "mw/cc", "mt"))
    has_hz_si = bool(re.search(r"(?<![km])hz", text))
    has_wm3_si = bool(re.search(r"(?<![km])w/m(?:\^?3)", text))
    si_hint = has_hz_si and has_wm3_si
    return non_si and not si_hint


# ---------------------------------------------------------------------------
# Main API
# ---------------------------------------------------------------------------


def _routed_copper(result, design):
    """Expose the same per-layer calculation in theory, reports and optimization."""
    from .design_state import winding_loss, routed_losses
    copper = winding_loss(design)
    summary = result['summary']
    wind = design['project']['winding']
    rows = copper['layer_rows']
    values = {}
    resistances = []
    for side, label in [('P', 'primary'), ('S', 'secondary')]:
        layers = [row for row in rows if row['side'] == side]
        peak = max(row['j_a_mm2'] for row in layers) * 1e6
        power = sum(row['p_dc_w'] for row in layers)
        resistance = power / wind[label + '_current_rms_a'] ** 2
        resistances.append(resistance)
        summary['j_cu_' + label + '_a_per_m2'] = peak
        summary['r_dc_' + label + '_ohm'] = resistance
        values['foil_current_density_' + label] = (peak, 'max(I_layer / (w_layer t_layer))')
        values['foil_r_dc_' + label] = (resistance, 'sum(I_layer² R_layer) / I_port²')
    summary.update(geometry_hash=design['geometry_hash'], layout_hash=design.get('layout_hash'),
                   j_cu_a_per_m2=max(row['j_a_mm2'] for row in rows) * 1e6,
                   r_dc_total_ohm=sum(resistances), copper_resistivity_ohm_m=copper['rho_ohm_m'],
                   foil_r_dc_per_m_ohm=None, p_cu_dc_w=copper['p_dc_total_w'], p_cu_w=copper['p_total_w'],
                   rac_ratio=copper['f_r_total'], r_ac_equivalent_ohm=None, winding_layers=rows)
    values.update(p_cu_dc=(copper['p_dc_total_w'], 'sum(I_layer² ρ l_layer / (w_layer t_layer))'),
                  dowell_f_r=(copper['f_r_total'], 'sum(P_ac) / sum(P_dc)'),
                  dowell_p_ac=(copper['p_total_w'], 'sum(P_sheet_layer × l_layer)'))
    if design.get('layout'):
        terminal = routed_losses(design)
        summary.update(p_via_w=terminal['p_via_w'], p_term_w=terminal['p_term_w'], via_banks=terminal['banks'])
    for rec in result['records']:
        key = rec['id'].removeprefix('conductor.')
        if key in values:
            value, formula = values[key]
            rec.update(value=value, formula=formula, assumptions=['PCB 逐层几何，端接单列，交流采用等效电流片'],
                       inputs=rows, input_sources=rows, note='design_state.winding_loss', status='VALID')
            rec.pop('extra', None)
        elif key == 'foil_r_dc_per_m' or rec['id'].startswith('via.'):
            rec['note'] = '单箔或等效通孔参考值，实际逐层及孔组结果见 summary。'
    return result


def calculate_all(project: dict, *, design=None) -> dict[str, Any]:
    """Run the offline L0/L1 theoretical design calculation facade.

    See module docstring for the return schema.  Never calls a solver, RPC or
    network and never returns NaN/Infinity.  Hardware remains ``NOT_RELEASED``.
    """
    raw_project = project
    if isinstance(raw_project, dict):
        # Tolerate a {"project": {...}} wrapper from the Studio HTTP layer.
        top_markers = ("input_voltage_v", "vin_v", "vin", "output_voltage_v", "vout_v", "vout", "output_power_w", "pout_w", "frequency_hz", "f_hz")
        if isinstance(raw_project.get("project"), dict) and not any(k in raw_project for k in top_markers):
            raw_project = raw_project["project"]

    if design is None and isinstance(raw_project, dict) and raw_project.get('design_schema') == 'PM-V1-R2':
        from .design_state import resolve_design
        design = resolve_design(raw_project)
    if design is not None:
        raw_project = design['project']
    norm, errors, norm_warnings = _normalize_project(raw_project)
    if errors:
        reason = "输入校验失败，未执行计算"
        summary, reasons_map = _empty_summary(reason)
        summary["reasons"] = reasons_map
        summary["_error"] = "INVALID_INPUT"
        error_records = [
            _rec(
                f"validation.error.{idx}",
                "validation",
                "输入校验错误",
                "error",
                None,
                "-",
                "输入校验：字段必须为有限数值、类型正确并处于物理允许范围",
                [{"symbol": "project", "source": f"validation.error.{idx}", "value": None}],
                ["未执行任何计算；请修正 project 输入后重试"],
                STUDIO_SOURCE,
                "UNVERIFIED",
                note=msg,
            )
            for idx, msg in enumerate(errors, start=1)
        ]
        warnings = list(dict.fromkeys([*errors, *norm_warnings]))
        return {
            "ok": False,
            "status": "INVALID_INPUT",
            "inputs_normalized": norm,
            "records": error_records,
            "summary": summary,
            "warnings": warnings,
            "limitations": list(_BASE_LIMITATIONS),
            "hardware": HARDWARE_STATUS,
        }

    records: list[dict[str, Any]] = []
    warnings: list[str] = list(norm_warnings)
    limitations: list[str] = list(_BASE_LIMITATIONS)
    summary, reasons_map = _empty_summary("未计算")
    summary["reasons"] = reasons_map

    def add(record: dict[str, Any]) -> dict[str, Any]:
        records.append(record)
        return record

    # Pull normalised inputs -------------------------------------------------
    vin: float = norm["input_voltage_v"]
    vout: float = norm["output_voltage_v"]
    pout: float = norm["output_power_w"]
    freq: float = norm["frequency_hz"]
    eta: float | None = norm["efficiency_target"]
    amb: float | None = norm["ambient_c"]
    tmax: float | None = norm["max_temp_c"]
    op_temp: float = norm["winding_temp_c"]
    vpri_amp: float = norm["primary_voltage_amplitude_v"]
    topology: str = norm["topology"]
    core: dict[str, Any] = norm["core"]
    winding: dict[str, Any] = norm["winding"]
    vias: dict[str, Any] = norm["vias"]
    thermal: dict[str, Any] = norm["thermal"]

    # =====================================================================
    # 1) Power, current, turns ratio, volts per turn / volt-seconds
    # =====================================================================
    iout = pout / vout
    if eta is not None:
        pin = pout / eta
        iin = pin / vin
        loss_budget_target = pin - pout
    else:
        pin = None
        iin = None
        loss_budget_target = None

    add(_rec(
        "power.output", "power", "输出功率", "P_out", pout, "W",
        "P_out = project.output_power_w（设计目标值）",
        [_src("P_out", "project.output_power_w", pout, "W")],
        ["输出功率视为给定设计目标，不含裕量/降额"],
        STUDIO_SOURCE, "VALID",
        display=(1.0, "W"),
    ))
    if pin is not None:
        add(_rec(
            "power.input", "power", "输入功率（目标效率下）", "P_in", pin, "W",
            "P_in = P_out / eta_target",
            [
                _src("P_out", "record:power.output", pout, "W"),
                _src("eta_target", norm["efficiency_target_source"], eta, "1"),
            ],
            ["输入功率由目标效率反推，不代表实际损耗计算结果"],
            STUDIO_SOURCE, "VALID",
            note=f"eta_target={eta!r} 来源 {norm['efficiency_target_source']}",
        ))
        add(_rec(
            "power.loss_budget", "power", "目标损耗预算", "P_loss,target", loss_budget_target, "W",
            "P_loss,target = P_in - P_out = P_out * (1/eta_target - 1)",
            [
                _src("P_in", "record:power.input", pin, "W"),
                _src("P_out", "record:power.output", pout, "W"),
            ],
            ["目标效率隐含的总允许损耗预算；用于与理论损耗估算比较"],
            STUDIO_SOURCE, "VALID",
        ))
    else:
        add(_rec(
            "power.input", "power", "输入功率（目标效率下）", "P_in", None, "W",
            "P_in = P_out / eta_target",
            [_missing_src("P_out", "project.output_power_w"), _missing_src("eta_target", "project.efficiency_target")],
            ["缺少目标效率时不假设默认效率，输入功率保持 UNVERIFIED"],
            STUDIO_SOURCE, "UNVERIFIED",
            note="缺少 efficiency_target，无法确定目标效率下的输入功率（不编造默认效率）",
        ))
        add(_rec(
            "power.loss_budget", "power", "目标损耗预算", "P_loss,target", None, "W",
            "P_loss,target = P_in - P_out",
            [_missing_src("eta_target", "project.efficiency_target")],
            [],
            STUDIO_SOURCE, "UNVERIFIED",
            note="缺少 efficiency_target，无法计算目标损耗预算",
        ))

    add(_rec(
        "current.output", "power", "输出电流（直流）", "I_out", iout, "A",
        "I_out = P_out / V_out",
        [
            _src("P_out", "record:power.output", pout, "W"),
            _src("V_out", "project.output_voltage_v", vout, "V"),
        ],
        ["输出电流按直流输出功率/输出电压定义；不含纹波与整流波形系数"],
        STUDIO_SOURCE, "VALID",
    ))
    if iin is not None:
        add(_rec(
            "current.input", "power", "输入电流（直流平均）", "I_in", iin, "A",
            "I_in = P_in / V_in = P_out / (eta_target * V_in)",
            [
                _src("P_in", "record:power.input", pin, "W"),
                _src("V_in", "project.input_voltage_v", vin, "V"),
            ],
            ["按直流母线平均输入电流计算；不含输入纹波/无功环流"],
            STUDIO_SOURCE, "VALID",
        ))
    else:
        add(_rec(
            "current.input", "power", "输入电流（直流平均）", "I_in", None, "A",
            "I_in = P_in / V_in = P_out / (eta_target * V_in)",
            [_missing_src("P_in", "record:power.input (missing efficiency_target)")],
            ["缺少目标效率，输入电流保持 UNVERIFIED"],
            STUDIO_SOURCE, "UNVERIFIED",
            note="缺少 efficiency_target，输入功率未确定，故输入电流 UNVERIFIED",
        ))

    n_p = winding["primary_turns"]
    n_s = winding["secondary_turns"]
    turns_ratio_value: float | None = None
    if n_p is not None and n_s is not None:
        turns_ratio_value = turns_ratio(n_p, n_s)
        add(_rec(
            "magnetic.turns_ratio", "magnetic", "匝比（初级/次级）", "n", turns_ratio_value, "1",
            "n = N_p / N_s",
            [
                _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
                _src("N_s", f"winding.{winding['secondary_turns_key']}", n_s, "turns"),
            ],
            ["n 为初级对次级匝比 N_p/N_s；中心抽头/多股并绕需在匝数中正确体现"],
            "planarmag.analytical.transformer.turns_ratio", "VALID",
        ))
    else:
        missing = []
        if n_p is None:
            missing.append("winding.primary_turns")
        if n_s is None:
            missing.append("winding.secondary_turns")
        add(_rec(
            "magnetic.turns_ratio", "magnetic", "匝比（初级/次级）", "n", None, "1",
            "n = N_p / N_s",
            [_missing_src("N_p", "winding.primary_turns"), _missing_src("N_s", "winding.secondary_turns")],
            [],
            "planarmag.analytical.transformer.turns_ratio", "UNVERIFIED",
            note="缺少匝数：" + "、".join(missing),
        ))

    volts_per_turn: float | None = None
    if n_p is not None:
        volts_per_turn = vin / n_p
        add(_rec(
            "magnetic.volts_per_turn", "magnetic", "每匝电压（初级）", "V/N", volts_per_turn, "V/turn",
            "V_per_turn = V_in / N_p",
            [
                _src("V_in", "project.input_voltage_v", vin, "V"),
                _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
            ],
            ["按输入电压施加在初级绕组 N_p 匝上的平均值定义；不包含占空比/管压降修正"],
            STUDIO_SOURCE, "VALID",
            display=(1.0, "V/turn"),
        ))
        volt_seconds_per_turn = vin / (2.0 * freq * n_p)
        add(_rec(
            "magnetic.volt_seconds_per_turn", "magnetic", "每匝伏秒（半周期）", "V*s/N", volt_seconds_per_turn, "V*s/turn",
            "V*s_per_turn = V_in / (2 * f * N_p) = DeltaB * A_e",
            [
                _src("V_in", "project.input_voltage_v", vin, "V"),
                _src("f", "project.frequency_hz", freq, "Hz"),
                _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
            ],
            ["对称双极性方波：半周期 T/2=1/(2f) 内电压幅值 V_in 加在初级；忽略导通压降"],
            STUDIO_SOURCE, "VALID",
            display=(1.0e6, "uV*s/turn"),
        ))
    else:
        volt_seconds_per_turn = None
        add(_rec(
            "magnetic.volts_per_turn", "magnetic", "每匝电压（初级）", "V/N", None, "V/turn",
            "V_per_turn = V_in / N_p",
            [_missing_src("N_p", "winding.primary_turns")],
            [],
            STUDIO_SOURCE, "UNVERIFIED",
            note="缺少 winding.primary_turns，无法计算每匝电压",
        ))
        add(_rec(
            "magnetic.volt_seconds_per_turn", "magnetic", "每匝伏秒（半周期）", "V*s/N", None, "V*s/turn",
            "V*s_per_turn = V_in / (2 * f * N_p) = DeltaB * A_e",
            [_missing_src("N_p", "winding.primary_turns")],
            [],
            STUDIO_SOURCE, "UNVERIFIED",
            note="缺少 winding.primary_turns，无法计算每匝伏秒",
        ))

    # =====================================================================
    # 2) Magnetic: geometry, flux density, inductance, gap, checks
    # =====================================================================
    ae = core["ae_m2"]
    le = core["le_m"]
    ve_in = core["ve_m3"]
    aw = core["window_area_m2"]
    bmax_t = core["bmax_t"]
    gap_in = core["gap_m"]
    mu_r = core["mu_r"]
    al_h = core["al_h"]
    target_lm = core["target_lm_h"]
    ve: float | None = ve_in if ve_in is not None else (ae * le if (ae is not None and le is not None) else None)
    ve_assumption = "项目给定有效体积 core.ve_m3" if ve_in is not None else "Ve ≈ Ae * le（由项目 Ae/le 近似，忽略几何形状修正）"
    ve_formula = "V_e = core.ve_m3（项目给定）" if ve_in is not None else "V_e ≈ A_e * l_e"

    # core geometry records
    add(_rec(
        "magnetic.core_ae", "magnetic", "磁芯有效截面积", "A_e", ae, "m^2",
        "A_e = core.ae_m2（项目给定，不编造厂商尺寸）",
        [_src("A_e", f"core.{core['keys']['ae']}" if core["keys"]["ae"] else "core.ae_m2", ae, "m^2")] if ae is not None else [_missing_src("A_e", "core.ae_m2")],
        ["取自项目输入；不自动选择或推断磁芯型号尺寸"],
        STUDIO_SOURCE, "VALID" if ae is not None else "UNVERIFIED",
        note="" if ae is not None else "缺少 core.ae_m2，无法计算磁通密度/电感等",
        display=(1.0e6, "mm^2"),
        extra={"ae_source": "project"},
    ))
    add(_rec(
        "magnetic.core_window_area", "magnetic", "磁芯窗口面积", "A_w", aw, "m^2",
        "A_w = core.window_area_m2（项目给定，不编造厂商尺寸）",
        [_src("A_w", f"core.{core['keys']['window_area']}", aw, "m^2")] if aw is not None else [_missing_src("A_w", "core.window_area_m2")],
        ["取自项目输入；不自动推断磁芯窗口尺寸"],
        STUDIO_SOURCE, "VALID" if aw is not None else "UNVERIFIED",
        note="" if aw is not None else "缺少 core.window_area_m2（或 aw_m2/wa_m2），窗口面积 UNVERIFIED",
        display=(1.0e6, "mm^2"),
    ))
    if ae is not None and aw is not None:
        ap = ae * aw
        add(_rec(
            "magnetic.area_product", "magnetic", "面积积", "A_p", ap, "m^4",
            "A_p = A_e * A_w",
            [
                _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
                _src("A_w", "record:magnetic.core_window_area", aw, "m^2"),
            ],
            ["面积积仅由项目给定 Ae 与 Aw 相乘，不编造窗口/磁芯尺寸"],
            STUDIO_SOURCE, "VALID",
            display=(1.0e8, "cm^4"),
        ))
    else:
        missing = []
        if ae is None:
            missing.append("core.ae_m2")
        if aw is None:
            missing.append("core.window_area_m2")
        add(_rec(
            "magnetic.area_product", "magnetic", "面积积", "A_p", None, "m^4",
            "A_p = A_e * A_w",
            [_missing_src("A_e/A_w", " / ".join(missing))],
            [],
            STUDIO_SOURCE, "UNVERIFIED",
            note="缺少面积积所需输入：" + "、".join(missing),
        ))

    add(_rec(
        "magnetic.core_volume", "magnetic", "磁芯有效体积", "V_e", ve, "m^3",
        ve_formula,
        ([_src("V_e", "core.ve_m3", ve_in, "m^3")] if ve_in is not None else
         [_src("A_e", "record:magnetic.core_ae", ae, "m^2"), _src("l_e", "core.le_m", le, "m")]) if ve is not None else [_missing_src("V_e", "core.ve_m3 或 (core.ae_m2 与 core.le_m)")],
        [ve_assumption] if ve is not None else [],
        STUDIO_SOURCE, "VALID" if ve is not None else "UNVERIFIED",
        note="" if ve is not None else "缺少 core.ve_m3，且无法由 Ae*le 近似（缺少 Ae 或 le）",
        display=(1.0e9, "cm^3"),
    ))

    # flux density
    vpri_source = norm["primary_voltage_amplitude_source"]
    flux_assumptions = [
        "激励波形假设：对称双极性方波加在初级，电压幅值 V_pri,pk",
        f"V_pri,pk 来源：{vpri_source}",
        "线性磁芯、无直流偏置、忽略绕组电阻压降/开关管压降；B_pk 为峰值磁通密度（±B_pk 对称摆幅）",
        "按任务约定采用系数 4（B_pk = V/(4 f N Ae)，对称方波幅值口径）；纯正弦 RMS 电压对应 sqrt(2)*pi ≈ 4.44288（见 transformer.flux_density_sine_rms），本引擎不混用",
    ]
    if topology == "LLC":
        flux_assumptions.append("LLC 默认按全桥初级方波幅值=Vin 约定；半桥请设 llc_bridge='half' 或 primary_voltage_amplitude_v=Vin/2")
    else:
        flux_assumptions.append("generic 拓扑按初级承受输入电压幅值 V_in 的对称方波约定；若实际绕组电压不同请设 primary_voltage_amplitude_v")
    bpk: float | None = None
    db: float | None = None
    if ae is not None and n_p is not None:
        bpk = flux_density_square_rms(v_rms_v=vpri_amp, frequency_hz=freq, turns=n_p, ae_m2=ae)
        db = 2.0 * bpk
        add(_rec(
            "magnetic.b_pk", "magnetic", "峰值磁通密度", "B_pk", bpk, "T",
            "B_pk = V_pri,pk / (4 * f * N_p * A_e)",
            [
                _src("V_pri,pk", vpri_source, vpri_amp, "V"),
                _src("f", "project.frequency_hz", freq, "Hz"),
                _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
                _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
            ],
            flux_assumptions,
            "planarmag.analytical.transformer.flux_density_square_rms", "VALID",
            display=(1.0e3, "mT"),
            extra={"waveform": "symmetric_bipolar_square", "primary_voltage_amplitude_v": vpri_amp},
        ))
        add(_rec(
            "magnetic.delta_b", "magnetic", "磁通摆幅（峰峰值）", "DeltaB", db, "T",
            "DeltaB = 2 * B_pk（对称双极性 ±B_pk）",
            [_src("B_pk", "record:magnetic.b_pk", bpk, "T")],
            ["对称无直流偏置波形，磁通从 -B_pk 摆到 +B_pk"],
            STUDIO_SOURCE, "VALID",
            display=(1.0e3, "mT"),
        ))
    else:
        missing = []
        if ae is None:
            missing.append("core.ae_m2")
        if n_p is None:
            missing.append("winding.primary_turns")
        add(_rec(
            "magnetic.b_pk", "magnetic", "峰值磁通密度", "B_pk", None, "T",
            "B_pk = V_pri,pk / (4 * f * N_p * A_e)",
            [_missing_src("A_e/N_p", " / ".join(missing))],
            flux_assumptions,
            "planarmag.analytical.transformer.flux_density_square_rms", "UNVERIFIED",
            note="缺少磁通密度所需输入：" + "、".join(missing),
        ))
        add(_rec(
            "magnetic.delta_b", "magnetic", "磁通摆幅（峰峰值）", "DeltaB", None, "T",
            "DeltaB = 2 * B_pk",
            [_missing_src("B_pk", "record:magnetic.b_pk (UNVERIFIED)")],
            [],
            STUDIO_SOURCE, "UNVERIFIED",
            note="B_pk 未计算，DeltaB 保持 UNVERIFIED",
        ))

    # magnetizing inductance
    lm: float | None = None
    lm_status = "UNVERIFIED"
    lm_note = ""
    lm_formula = ""
    lm_inputs: list[dict[str, Any]] = []
    lm_assumptions: list[str] = []
    lm_source = STUDIO_SOURCE
    if n_p is None:
        lm_note = "缺少 winding.primary_turns，无法计算励磁电感"
        lm_inputs = [_missing_src("N_p", "winding.primary_turns")]
        lm_formula = "L_m = AL * N_p^2 或 L_m = N_p^2 / R_total"
    elif al_h is not None:
        lm = magnetizing_inductance(al_h, n_p)
        lm_status = "VALID"
        lm_formula = "L_m = AL * N_p^2"
        lm_inputs = [
            _src("AL", f"core.{core['keys']['al']}", al_h, "H/turn^2"),
            _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
        ]
        lm_assumptions = ["AL 由项目 core.al_nh 给定（线性区、忽略直流偏置/公差）；AL 优先于 gap/mu_r 路径"]
        lm_source = "planarmag.analytical.transformer.magnetizing_inductance"
    elif ae is not None and gap_in is not None and gap_in > 0.0:
        if le is not None and mu_r is not None:
            lm = (n_p ** 2) / (le / (MU_0_H_PER_M * mu_r * ae) + gap_in / (MU_0_H_PER_M * ae))
            lm_status = "VALID"
            lm_formula = "L_m = N_p^2 / (l_e/(mu0*mu_r*A_e) + l_g/(mu0*A_e))"
            lm_inputs = [
                _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
                _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
                _src("l_e", "core.le_m", le, "m"),
                _src("mu_r", "core.mu_r", mu_r, "1"),
                _src("l_g", f"core.{core['keys']['gap']}", gap_in, "m"),
            ]
            lm_assumptions = [
                "1-D 均匀磁路：总磁阻 = 磁芯磁阻 l_e/(mu0*mu_r*A_e) + 气隙磁阻 l_g/(mu0*A_e)",
                "忽略气隙边缘磁通(fringing)、磁芯非线性/饱和与温度对 mu_r 的影响",
            ]
            lm_source = STUDIO_SOURCE
        else:
            lm = MU_0_H_PER_M * (n_p ** 2) * ae / gap_in
            lm_status = "WARN"
            missing_bits = []
            if le is None:
                missing_bits.append("core.le_m")
            if mu_r is None:
                missing_bits.append("core.mu_r")
            lm_note = "缺少 " + "、".join(missing_bits) + "，按气隙主导近似（忽略磁芯磁阻）计算"
            lm_formula = "L_m ≈ mu0 * N_p^2 * A_e / l_g（气隙主导近似）"
            lm_inputs = [
                _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
                _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
                _src("l_g", f"core.{core['keys']['gap']}", gap_in, "m"),
            ]
            lm_assumptions = ["气隙主导近似：mu_r*le 项忽略；忽略气隙边缘磁通(fringing)"]
    elif ae is not None and le is not None and mu_r is not None:
        lm = MU_0_H_PER_M * mu_r * (n_p ** 2) * ae / le
        lm_formula = "L_m = mu0 * mu_r * N_p^2 * A_e / l_e"
        lm_inputs = [
            _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
            _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
            _src("l_e", "core.le_m", le, "m"),
            _src("mu_r", "core.mu_r", mu_r, "1"),
        ]
        lm_assumptions = ["均匀闭合磁路，忽略气隙边缘磁通与磁芯非线性"]
        if gap_in is None:
            lm_status = "WARN"
            lm_note = "未提供 core.gap_m，按无气隙（gap=0）均匀磁路处理；若实际开气隙请提供 gap_m 或 al_nh"
        else:
            lm_status = "VALID"
    else:
        missing = []
        if ae is None:
            missing.append("core.ae_m2")
        if not (al_h is not None):
            missing.append("core.al_nh 或 (core.gap_m 与 core.mu_r / core.le_m)")
        lm_note = "缺少励磁电感所需输入：" + "、".join(missing)
        lm_inputs = [_missing_src("L_m", "core.al_nh 或 core.gap_m/mu_r/le_m")]

    add(_rec(
        "magnetic.lm", "magnetic", "励磁电感", "L_m", lm, "H",
        lm_formula,
        lm_inputs,
        lm_assumptions,
        lm_source, lm_status,
        note=lm_note,
        display=(1.0e6, "uH") if lm is not None else None,
    ))

    if lm is not None and lm > 0.0:
        im_pk = vpri_amp / (4.0 * freq * lm)
        add(_rec(
            "magnetic.im_pk", "magnetic", "励磁电流峰值估计", "I_m,pk", im_pk, "A",
            "I_m,pk = V_pri,pk / (4 * f * L_m)（对称方波三角励磁电流）",
            [
                _src("V_pri,pk", vpri_source, vpri_amp, "V"),
                _src("f", "project.frequency_hz", freq, "Hz"),
                _src("L_m", "record:magnetic.lm", lm, "H"),
            ],
            ["线性励磁电感、对称方波电压下三角波励磁电流：di/dt=V/L，半周期 ΔI=V/(2fL)，峰值 ΔI/2", "未叠加负载电流；忽略磁滞/饱和"],
            STUDIO_SOURCE,
            "WARN" if lm_status == "WARN" else "VALID",
            note=lm_note if lm_status == "WARN" else "",
            display=(1.0e3, "mA"),
            extra={"i_m_rms_a": im_pk / math.sqrt(3.0)},
        ))
    else:
        add(_rec(
            "magnetic.im_pk", "magnetic", "励磁电流峰值估计", "I_m,pk", None, "A",
            "I_m,pk = V_pri,pk / (4 * f * L_m)",
            [_missing_src("L_m", "record:magnetic.lm (UNVERIFIED)")],
            [],
            STUDIO_SOURCE, "UNVERIFIED",
            note="励磁电感未计算，励磁电流估计 UNVERIFIED",
        ))

    # gap length from target Lm
    gap_required: float | None = None
    gap_req_note = ""
    gap_req_status = "UNVERIFIED"
    if target_lm is None:
        gap_req_note = "未提供目标励磁电感 target_lm_h（core 或顶层），无法由目标 Lm/Ae/mu 反算气隙"
        add(_rec(
            "magnetic.gap_required", "magnetic", "目标励磁电感对应气隙长度", "l_g,req", None, "m",
            "l_g = mu0 * A_e * N_p^2 / L_m,target - l_e / mu_r",
            [_missing_src("L_m,target", "core.target_lm_h / project.target_lm_h")],
            [], STUDIO_SOURCE, "UNVERIFIED", note=gap_req_note,
        ))
    elif ae is None or n_p is None:
        missing = []
        if ae is None:
            missing.append("core.ae_m2")
        if n_p is None:
            missing.append("winding.primary_turns")
        gap_req_note = "缺少气隙反算输入：" + "、".join(missing)
        add(_rec(
            "magnetic.gap_required", "magnetic", "目标励磁电感对应气隙长度", "l_g,req", None, "m",
            "l_g = mu0 * A_e * N_p^2 / L_m,target - l_e / mu_r",
            [_missing_src("A_e/N_p", " / ".join(missing))],
            [], STUDIO_SOURCE, "UNVERIFIED", note=gap_req_note,
        ))
    elif le is not None and mu_r is not None:
        lg_calc = MU_0_H_PER_M * ae * (n_p ** 2) / target_lm - le / mu_r
        if lg_calc < 0.0:
            gap_req_note = (
                f"按磁路公式得到负气隙 {lg_calc:.6e} m：目标 Lm={target_lm!r} H 超过当前磁芯无气隙电感，"
                "无法通过增加气隙实现（不返回负气隙）"
            )
            add(_rec(
                "magnetic.gap_required", "magnetic", "目标励磁电感对应气隙长度", "l_g,req", None, "m",
                "l_g = mu0 * A_e * N_p^2 / L_m,target - l_e / mu_r",
                [
                    _src("L_m,target", f"{core['target_lm_key'] or 'core.target_lm_h'}", target_lm, "H"),
                    _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
                    _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
                    _src("l_e", "core.le_m", le, "m"),
                    _src("mu_r", "core.mu_r", mu_r, "1"),
                ],
                [], STUDIO_SOURCE, "UNVERIFIED", note=gap_req_note,
            ))
        else:
            gap_required = lg_calc
            add(_rec(
                "magnetic.gap_required", "magnetic", "目标励磁电感对应气隙长度", "l_g,req", gap_required, "m",
                "l_g = mu0 * A_e * N_p^2 / L_m,target - l_e / mu_r",
                [
                    _src("L_m,target", f"{core['target_lm_key'] or 'core.target_lm_h'}", target_lm, "H"),
                    _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
                    _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
                    _src("l_e", "core.le_m", le, "m"),
                    _src("mu_r", "core.mu_r", mu_r, "1"),
                ],
                ["1-D 均匀磁路、忽略气隙边缘磁通(fringing)与磁芯非线性；总气隙长度（磨削中柱或边柱合计）"],
                STUDIO_SOURCE, "VALID",
                display=(1.0e3, "mm"),
            ))
    else:
        lg_calc = MU_0_H_PER_M * ae * (n_p ** 2) / target_lm
        missing_bits = []
        if le is None:
            missing_bits.append("core.le_m")
        if mu_r is None:
            missing_bits.append("core.mu_r")
        gap_required = lg_calc
        gap_req_status = "WARN"
        gap_req_note = "缺少 " + "、".join(missing_bits) + "，按气隙主导近似反算（忽略磁芯磁阻）"
        add(_rec(
            "magnetic.gap_required", "magnetic", "目标励磁电感对应气隙长度", "l_g,req", gap_required, "m",
            "l_g ≈ mu0 * A_e * N_p^2 / L_m,target（气隙主导近似）",
            [
                _src("L_m,target", f"{core['target_lm_key'] or 'core.target_lm_h'}", target_lm, "H"),
                _src("A_e", "record:magnetic.core_ae", ae, "m^2"),
                _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
            ],
            ["气隙主导近似：忽略磁芯磁阻项 le/mu_r；忽略边缘磁通"],
            STUDIO_SOURCE, "WARN", note=gap_req_note,
            display=(1.0e3, "mm"),
        ))

    # echo provided gap (input record) so a project-specified gap is visible
    add(_rec(
        "magnetic.gap_input", "magnetic", "项目给定气隙长度", "l_g,in", gap_in, "m",
        "l_g,in = core.gap_m（项目给定）",
        [_src("l_g,in", f"core.{core['keys']['gap']}", gap_in, "m")] if gap_in is not None else [_missing_src("l_g,in", "core.gap_m")],
        ["仅回显项目输入气隙；未据此反算，也不编造气隙"],
        STUDIO_SOURCE, "VALID" if gap_in is not None else "UNVERIFIED",
        note="" if gap_in is not None else "未提供 core.gap_m（可选输入）",
        display=(1.0e3, "mm"),
    ))

    # peak flux check
    b_peak_ratio: float | None = None
    if bpk is not None and bmax_t is not None:
        b_peak_ratio = bpk / bmax_t
        if b_peak_ratio > 1.0:
            check_status = "WARN"
            check_note = f"峰值磁通密度 B_pk={bpk:.6g} T 超过项目给定上限 bmax_t={bmax_t:.6g} T（比值 {b_peak_ratio:.4g}），存在饱和风险"
        else:
            check_status = "VALID"
            check_note = ""
        add(_rec(
            "magnetic.b_peak_check", "magnetic", "峰值磁通检查", "B_pk/B_max", b_peak_ratio, "1",
            "ratio = B_pk / B_max；检查 ratio <= 1",
            [
                _src("B_pk", "record:magnetic.b_pk", bpk, "T"),
                _src("B_max", "core.bmax_t", bmax_t, "T"),
            ],
            ["B_max 为项目给定饱和/设计上限（core.bmax_t），非模块默认材料值；未考虑温度/直流偏置降额"],
            STUDIO_SOURCE, check_status, note=check_note,
        ))
    else:
        missing = []
        if bpk is None:
            missing.append("B_pk（见 magnetic.b_pk）")
        if bmax_t is None:
            missing.append("core.bmax_t")
        add(_rec(
            "magnetic.b_peak_check", "magnetic", "峰值磁通检查", "B_pk/B_max", None, "1",
            "ratio = B_pk / B_max；检查 ratio <= 1",
            [_missing_src("B_pk/B_max", " / ".join(missing))],
            ["不编造默认材料饱和磁密 bmax_t"],
            STUDIO_SOURCE, "UNVERIFIED",
            note="缺少峰值磁通检查所需输入：" + "、".join(missing),
        ))

    # =====================================================================
    # 3) Conductors: skin depth, foil DC/AC, Dowell, vias
    # =====================================================================
    rho20 = copper_resistivity(REFERENCE_TEMP_C)
    rho100 = copper_resistivity(100.0)
    rho_w = winding["rho_ohm_m"]
    sd20 = skin_depth(freq, rho20)
    sd100 = skin_depth(freq, rho100)
    sd_op = skin_depth(freq, rho_w)
    add(_rec(
        "conductor.resistivity", "conductor", "铜导体电阻率（工作温度）", "rho_Cu", rho_w, "ohm*m",
        "rho(T) = rho20 * (1 + alpha20 * (T - 20))，或 sigma_s_m 给定时 rho = 1/sigma_s_m",
        ([_src("sigma_s_m", f"winding.{winding['sigma_key']}", winding["sigma_s_m"], "S/m")] if winding["sigma_s_m"] is not None else
         [_src("T", norm["winding_temp_source"], op_temp, "degC"),
          _src("rho20", "planarmag.core.constants.COPPER_RHO_20_OHM_M", COPPER_RHO_20_OHM_M, "ohm*m"),
          _src("alpha20", "planarmag.core.constants.COPPER_ALPHA_20_PER_K", COPPER_ALPHA_20_PER_K, "1/K")]),
        [winding["rho_note"]],
        "planarmag.analytical.conductor.copper_resistivity" if winding["sigma_s_m"] is None else STUDIO_SOURCE,
        "VALID",
        display=(1.0e8, "uohm*cm"),
    ))
    for rid, sym, label, rho_used, temp_used, sd_val in (
        ("conductor.skin_depth_20c", "delta_20", "趋肤深度（20 degC 铜）", rho20, 20.0, sd20),
        ("conductor.skin_depth_100c", "delta_100", "趋肤深度（100 degC 铜）", rho100, 100.0, sd100),
    ):
        add(_rec(
            rid, "conductor", label, sym, sd_val, "m",
            "delta = sqrt(rho / (pi * f * mu0 * mu_r))，mu_r=1",
            [
                _src("f", "project.frequency_hz", freq, "Hz"),
                _src("rho", f"copper_resistivity({temp_used!r} degC)", rho_used, "ohm*m"),
                _src("mu_r", "conductor.skin_depth default", 1.0, "1"),
            ],
            [_COPPER_CONSTANT_NOTE, "非磁性铜导体 mu_r=1；仅考虑正弦频率 f 下的趋肤深度"],
            "planarmag.analytical.conductor.skin_depth", "VALID",
            display=(1.0e6, "um"),
        ))
    add(_rec(
        "conductor.skin_depth_operating", "conductor", "趋肤深度（工作温度）", "delta_op", sd_op, "m",
        "delta = sqrt(rho_Cu / (pi * f * mu0 * mu_r))，mu_r=1",
        [
            _src("f", "project.frequency_hz", freq, "Hz"),
            _src("rho_Cu", winding["rho_source"], rho_w, "ohm*m"),
            _src("mu_r", "conductor.skin_depth default", 1.0, "1"),
        ],
        [winding["rho_note"], f"工作温度 {op_temp!r} degC 来源：{norm['winding_temp_source']}"],
        "planarmag.analytical.conductor.skin_depth", "VALID",
        display=(1.0e6, "um"),
    ))

    # --- winding quantities ---
    t_foil = winding["foil_thickness_m"]
    w_foil = winding["foil_width_m"]
    p_p = winding["parallel_primary"]
    p_s = winding["parallel_secondary"]
    mlt = winding["mean_turn_length_m"]
    rho_w_note = winding["rho_note"]

    # winding RMS current estimates (explicit or approximation)
    ip_rms: float | None = None
    ip_source: str = ""
    ip_approx = True
    if winding["primary_current_rms_a"] is not None:
        ip_rms = winding["primary_current_rms_a"]
        ip_source = f"winding.{winding['primary_current_rms_key']}"
        ip_approx = False
    elif iin is not None:
        ip_rms = iin
        ip_source = "derived: I_in (DC average used as primary RMS approximation)"
        ip_approx = True
    elif n_p is not None and n_s is not None and iout is not None:
        ip_rms = (n_s / n_p) * iout
        ip_source = "derived: (N_s/N_p) * I_out (ideal ampere-turn balance; efficiency_target missing)"
        ip_approx = True

    is_rms: float | None = None
    is_source: str = ""
    is_approx = True
    if winding["secondary_current_rms_a"] is not None:
        is_rms = winding["secondary_current_rms_a"]
        is_source = f"winding.{winding['secondary_current_rms_key']}"
        is_approx = False
    else:
        is_rms = iout
        is_source = "derived: I_out (DC output current used as secondary RMS approximation)"
        is_approx = True

    # foil current density
    j_pri: float | None = None
    j_sec: float | None = None
    if t_foil is not None and w_foil is not None:
        area_single = w_foil * t_foil
        if ip_rms is not None:
            j_pri = ip_rms / (area_single * p_p)
            add(_rec(
                "conductor.foil_current_density_primary", "conductor", "初级铜箔电流密度", "J_p", j_pri, "A/m^2",
                "J_p = I_p,rms / (w_f * t_f * parallel_primary)",
                [
                    _src("I_p,rms", ip_source, ip_rms, "A"),
                    _src("w_f", f"winding.{winding['foil_width_key']}", w_foil, "m"),
                    _src("t_f", f"winding.{winding['foil_thickness_key']}", t_foil, "m"),
                    _src("parallel_primary", f"winding.{winding['parallel_primary_key']}" if winding["parallel_primary_key"] else "winding.parallel_primary (default 1)", p_p, "1"),
                ],
                ["假设 parallel_primary 片并联铜箔均流，电流密度取总铜截面平均值；RMS 电流为近似时见备注"],
                STUDIO_SOURCE, "WARN" if ip_approx else "VALID",
                note="初级 RMS 电流未显式给出，采用近似：" + ip_source if ip_approx else "",
                display=(1.0e-6, "A/mm^2"),
            ))
        else:
            add(_rec(
                "conductor.foil_current_density_primary", "conductor", "初级铜箔电流密度", "J_p", None, "A/m^2",
                "J_p = I_p,rms / (w_f * t_f * parallel_primary)",
                [_missing_src("I_p,rms", "winding.primary_current_rms_a 或可计算的 I_in/匝比")],
                [], STUDIO_SOURCE, "UNVERIFIED", note="缺少初级 RMS 电流（且输入功率/匝比不足）",
            ))
        if is_rms is not None:
            j_sec = is_rms / (area_single * p_s)
            add(_rec(
                "conductor.foil_current_density_secondary", "conductor", "次级铜箔电流密度", "J_s", j_sec, "A/m^2",
                "J_s = I_s,rms / (w_f * t_f * parallel_secondary)",
                [
                    _src("I_s,rms", is_source, is_rms, "A"),
                    _src("w_f", f"winding.{winding['foil_width_key']}", w_foil, "m"),
                    _src("t_f", f"winding.{winding['foil_thickness_key']}", t_foil, "m"),
                    _src("parallel_secondary", f"winding.{winding['parallel_secondary_key']}" if winding["parallel_secondary_key"] else "winding.parallel_secondary (default 1)", p_s, "1"),
                ],
                ["假设 parallel_secondary 片并联铜箔均流，电流密度取总铜截面平均值；中心抽头次级每臂电流可能为 I_out/2 量级，需显式给 secondary_current_rms_a"],
                STUDIO_SOURCE, "WARN" if is_approx else "VALID",
                note="次级 RMS 电流未显式给出，采用近似：" + is_source if is_approx else "",
                display=(1.0e-6, "A/mm^2"),
            ))
        else:  # pragma: no cover - iout always available for valid projects
            add(_rec(
                "conductor.foil_current_density_secondary", "conductor", "次级铜箔电流密度", "J_s", None, "A/m^2",
                "J_s = I_s,rms / (w_f * t_f * parallel_secondary)",
                [_missing_src("I_s,rms", "winding.secondary_current_rms_a")],
                [], STUDIO_SOURCE, "UNVERIFIED", note="缺少次级 RMS 电流",
            ))
    else:
        missing = []
        if t_foil is None:
            missing.append("winding.foil_thickness_m")
        if w_foil is None:
            missing.append("winding.foil_width_m")
        for rid, label, sym, formula in (
            ("conductor.foil_current_density_primary", "初级铜箔电流密度", "J_p", "J_p = I_p,rms / (w_f * t_f * parallel_primary)"),
            ("conductor.foil_current_density_secondary", "次级铜箔电流密度", "J_s", "J_s = I_s,rms / (w_f * t_f * parallel_secondary)"),
        ):
            add(_rec(
                rid, "conductor", label, sym, None, "A/m^2", formula,
                [_missing_src("w_f/t_f", " / ".join(missing))],
                [], STUDIO_SOURCE, "UNVERIFIED",
                note="缺少铜箔几何输入：" + "、".join(missing),
            ))

    # foil DC resistance per metre (single foil) and per winding
    r_per_m: float | None = None
    rdc_p: float | None = None
    rdc_s: float | None = None
    rdc_total: float | None = None
    rdc_p_note = ""
    rdc_s_note = ""
    if t_foil is not None and w_foil is not None:
        r_per_m = rho_w / (w_foil * t_foil)
        add(_rec(
            "conductor.foil_r_dc_per_m", "conductor", "单箔单位长度直流电阻", "r_dc'", r_per_m, "ohm/m",
            "r_dc' = rho_Cu / (w_f * t_f)",
            [
                _src("rho_Cu", winding["rho_source"], rho_w, "ohm*m"),
                _src("w_f", f"winding.{winding['foil_width_key']}", w_foil, "m"),
                _src("t_f", f"winding.{winding['foil_thickness_key']}", t_foil, "m"),
            ],
            [rho_w_note, "单层铜箔、忽略端部/过孔/趋肤效应；与长度无关"],
            STUDIO_SOURCE, "VALID",
            display=(1.0e3, "mohm/m"),
        ))
        if mlt is not None and n_p is not None:
            rdc_p = rho_w * (mlt * n_p) / (w_foil * t_foil * p_p)
            add(_rec(
                "conductor.foil_r_dc_primary", "conductor", "初级铜箔直流电阻", "R_dc,p", rdc_p, "ohm",
                "R_dc,p = rho_Cu * (l_turn * N_p) / (w_f * t_f * parallel_primary)",
                [
                    _src("rho_Cu", winding["rho_source"], rho_w, "ohm*m"),
                    _src("l_turn", f"winding.{winding['mean_turn_length_key']}", mlt, "m"),
                    _src("N_p", f"winding.{winding['primary_turns_key']}", n_p, "turns"),
                    _src("w_f", f"winding.{winding['foil_width_key']}", w_foil, "m"),
                    _src("t_f", f"winding.{winding['foil_thickness_key']}", t_foil, "m"),
                    _src("parallel_primary", winding["parallel_primary_key"] or "winding.parallel_primary (default 1)", p_p, "1"),
                ],
                [rho_w_note, "总铜长 = l_turn * N_p，假设各匝平均匝长相同；并联箔均流；不含端接/过孔/趋肤/邻近效应"],
                STUDIO_SOURCE, "VALID",
                display=(1.0e3, "mohm"),
            ))
        else:
            missing = []
            if mlt is None:
                missing.append("winding.mean_turn_length_m")
            if n_p is None:
                missing.append("winding.primary_turns")
            rdc_p_note = "缺少 " + "、".join(missing)
            add(_rec(
                "conductor.foil_r_dc_primary", "conductor", "初级铜箔直流电阻", "R_dc,p", None, "ohm",
                "R_dc,p = rho_Cu * (l_turn * N_p) / (w_f * t_f * parallel_primary)",
                [_missing_src("l_turn/N_p", " / ".join(missing))],
                [], STUDIO_SOURCE, "UNVERIFIED", note=rdc_p_note,
            ))
        if mlt is not None and n_s is not None:
            rdc_s = rho_w * (mlt * n_s) / (w_foil * t_foil * p_s)
            add(_rec(
                "conductor.foil_r_dc_secondary", "conductor", "次级铜箔直流电阻", "R_dc,s", rdc_s, "ohm",
                "R_dc,s = rho_Cu * (l_turn * N_s) / (w_f * t_f * parallel_secondary)",
                [
                    _src("rho_Cu", winding["rho_source"], rho_w, "ohm*m"),
                    _src("l_turn", f"winding.{winding['mean_turn_length_key']}", mlt, "m"),
                    _src("N_s", f"winding.{winding['secondary_turns_key']}", n_s, "turns"),
                    _src("w_f", f"winding.{winding['foil_width_key']}", w_foil, "m"),
                    _src("t_f", f"winding.{winding['foil_thickness_key']}", t_foil, "m"),
                    _src("parallel_secondary", winding["parallel_secondary_key"] or "winding.parallel_secondary (default 1)", p_s, "1"),
                ],
                [rho_w_note, "总铜长 = l_turn * N_s，假设各匝平均匝长相同；并联箔均流；不含端接/过孔/趋肤/邻近效应"],
                STUDIO_SOURCE, "VALID",
                display=(1.0e3, "mohm"),
            ))
        else:
            missing = []
            if mlt is None:
                missing.append("winding.mean_turn_length_m")
            if n_s is None:
                missing.append("winding.secondary_turns")
            rdc_s_note = "缺少 " + "、".join(missing)
            add(_rec(
                "conductor.foil_r_dc_secondary", "conductor", "次级铜箔直流电阻", "R_dc,s", None, "ohm",
                "R_dc,s = rho_Cu * (l_turn * N_s) / (w_f * t_f * parallel_secondary)",
                [_missing_src("l_turn/N_s", " / ".join(missing))],
                [], STUDIO_SOURCE, "UNVERIFIED", note=rdc_s_note,
            ))
    else:
        missing = []
        if t_foil is None:
            missing.append("winding.foil_thickness_m")
        if w_foil is None:
            missing.append("winding.foil_width_m")
        add(_rec(
            "conductor.foil_r_dc_per_m", "conductor", "单箔单位长度直流电阻", "r_dc'", None, "ohm/m",
            "r_dc' = rho_Cu / (w_f * t_f)",
            [_missing_src("w_f/t_f", " / ".join(missing))], [], STUDIO_SOURCE, "UNVERIFIED",
            note="缺少铜箔几何输入：" + "、".join(missing),
        ))
        add(_rec(
            "conductor.foil_r_dc_primary", "conductor", "初级铜箔直流电阻", "R_dc,p", None, "ohm",
            "R_dc,p = rho_Cu * (l_turn * N_p) / (w_f * t_f * parallel_primary)",
            [_missing_src("w_f/t_f", " / ".join(missing))], [], STUDIO_SOURCE, "UNVERIFIED",
            note="缺少铜箔几何输入：" + "、".join(missing),
        ))
        add(_rec(
            "conductor.foil_r_dc_secondary", "conductor", "次级铜箔直流电阻", "R_dc,s", None, "ohm",
            "R_dc,s = rho_Cu * (l_turn * N_s) / (w_f * t_f * parallel_secondary)",
            [_missing_src("w_f/t_f", " / ".join(missing))], [], STUDIO_SOURCE, "UNVERIFIED",
            note="缺少铜箔几何输入：" + "、".join(missing),
        ))
    if rdc_p is not None and rdc_s is not None:
        rdc_total = rdc_p + rdc_s

    # DC copper loss
    pcu_dc: float | None = None
    pcu_dc_status = "UNVERIFIED"
    pcu_dc_note = ""
    if rdc_p is not None and rdc_s is not None and ip_rms is not None and is_rms is not None:
        pcu_dc = ip_rms ** 2 * rdc_p + is_rms ** 2 * rdc_s
        pcu_dc_status = "WARN" if (ip_approx or is_approx) else "VALID"
        if ip_approx or is_approx:
            pcu_dc_note = "部分 RMS 电流为近似值：" + ip_source + "；" + is_source
        add(_rec(
            "conductor.p_cu_dc", "conductor", "绕组直流铜损（DC）", "P_cu,dc", pcu_dc, "W",
            "P_cu,dc = I_p,rms^2 * R_dc,p + I_s,rms^2 * R_dc,s",
            [
                _src("I_p,rms", ip_source, ip_rms, "A"),
                _src("R_dc,p", "record:conductor.foil_r_dc_primary", rdc_p, "ohm"),
                _src("I_s,rms", is_source, is_rms, "A"),
                _src("R_dc,s", "record:conductor.foil_r_dc_secondary", rdc_s, "ohm"),
            ],
            [rho_w_note, "仅直流欧姆损耗；不含趋肤/邻近效应、端接/过孔损耗；RMS 电流为近似时见备注"],
            STUDIO_SOURCE, pcu_dc_status, note=pcu_dc_note,
        ))
    else:
        missing = []
        if rdc_p is None:
            missing.append("R_dc,p")
        if rdc_s is None:
            missing.append("R_dc,s")
        if ip_rms is None:
            missing.append("I_p,rms")
        if is_rms is None:
            missing.append("I_s,rms")
        add(_rec(
            "conductor.p_cu_dc", "conductor", "绕组直流铜损（DC）", "P_cu,dc", None, "W",
            "P_cu,dc = I_p,rms^2 * R_dc,p + I_s,rms^2 * R_dc,s",
            [_missing_src("P_cu,dc", " / ".join(missing))], [], STUDIO_SOURCE, "UNVERIFIED",
            note="缺少直流铜损输入：" + "、".join(missing),
        ))

    # --- Dowell AC factor / loss ---
    f_r: float | None = None
    f_r_status = "UNVERIFIED"
    f_r_note = ""
    f_r_method = "unavailable"
    pcu_ac: float | None = None
    pcu_ac_per_m: float | None = None
    dowell_extra: dict[str, Any] = {}
    layer_rows_out: list[dict[str, Any]] | None = None
    layer_model_used = False
    roles = _normalise_layer_roles(winding["layer_sequence"]) if winding["layer_sequence"] else None
    layers = winding["layers"]

    # Check layer-resolved applicability: each layer = one turn, parallel foils split current.
    layer_applicable = False
    layer_reason = ""
    if roles is not None:
        if t_foil is None or w_foil is None:
            layer_reason = "缺少 winding.foil_thickness_m / foil_width_m"
        elif n_p is None or n_s is None:
            layer_reason = "缺少 winding.primary_turns / secondary_turns，无法校验层序列安匝平衡"
        else:
            n_lp = sum(1 for r in roles if r["role"] == "P")
            n_ls = sum(1 for r in roles if r["role"] == "S")
            if n_lp != n_p * p_p or n_ls != n_s * p_s:
                layer_reason = (
                    f"层序列初级层数 {n_lp}、次级层数 {n_ls} 与 turns*parallel 约定不一致"
                    f"（要求 N_p*parallel_primary={n_p * p_p}，N_s*parallel_secondary={n_s * p_s}；"
                    "层解析假设每层=1 匝，多匝/并绕需满足该条件）"
                )
            elif is_rms is None:
                layer_reason = "缺少次级 RMS 电流"
            else:
                layer_applicable = True
    elif winding["layer_sequence_key"] is not None:
        layer_reason = "layer_sequence 解析失败"

    if layer_applicable and roles is not None:
        try:
            # Layer currents from ideal ampere-turn balance: Np*Ip = Ns*Is (magnetizing current excluded).
            ip_layer_total = (n_s / n_p) * is_rms  # type: ignore[operator]
            foil_layers = []
            for r in roles:
                if r["role"] == "P":
                    curr = r["sign"] * ip_layer_total / p_p
                    lid = f"L{r['index']}_P"
                else:
                    curr = r["sign"] * is_rms / p_s  # type: ignore[operator]
                    lid = f"L{r['index']}_S"
                foil_layers.append(FoilLayer(lid, t_foil, w_foil, curr))  # type: ignore[arg-type]
            layer_result = foil_layer_sequence_loss(foil_layers, freq, rho_ohm_m=rho_w)
            f_r = float(layer_result["f_r_total"])
            pcu_ac_per_m = float(layer_result["total_p_ac_w_per_m"])
            layer_rows_out = []
            for row in layer_result["layers"]:  # type: ignore[index]
                layer_rows_out.append({
                    "layer_id": str(row["layer_id"]),
                    "thickness_m": float(row["thickness_m"]),
                    "width_m": float(row["width_m"]),
                    "i_rms_a": float(row["i_rms_a"]),
                    "p_dc_w_per_m": float(row["p_dc_w_per_m"]),
                    "p_ac_w_per_m": float(row["p_ac_w_per_m"]),
                    "f_r": float(row["f_r"]),
                })
            layer_model_used = True
            f_r_method = "layer_sequence"
            f_r_status = "VALID"
            dowell_extra = {
                "method": "layer_sequence",
                "layer_count": len(roles),
                "layer_sequence": [r["token"] for r in roles],
                "layers": layer_rows_out,
                "p_ac_w_per_m": pcu_ac_per_m,
                "p_dc_w_per_m": float(layer_result["total_p_dc_w_per_m"]),
            }
            add(_rec(
                "conductor.dowell_f_r", "conductor", "Dowell 交流电阻系数（层解析）", "F_R", f_r, "1",
                "F_R = P_ac / P_dc（1-D 箔层边界场扩散方程逐层求解）",
                [
                    _src("f", "project.frequency_hz", freq, "Hz"),
                    _src("t_f", f"winding.{winding['foil_thickness_key']}", t_foil, "m"),
                    _src("w_f", f"winding.{winding['foil_width_key']}", w_foil, "m"),
                    _src("rho_Cu", winding["rho_source"], rho_w, "ohm*m"),
                    _src("layer_sequence", f"winding.{winding['layer_sequence_key']}", len(roles), "layers"),
                    _src("I_s,rms", is_source, is_rms, "A"),
                ],
                [
                    "Dowell 1-D 箔模型：无限宽箔、正弦稳态、切向磁场、均匀材料；不含端部、过孔/端接、气隙边缘场与 3-D 效应",
                    "层解析假设每层=1 匝（层数满足 N_p*parallel_primary 与 N_s*parallel_secondary）",
                    "层电流由理想安匝平衡 N_p*I_p,rms = N_s*I_s,rms 折算（不含励磁电流分量）；parallel 箔均流",
                    f"所有层共用同一铜箔厚度/宽度 ({t_foil!r} m / {w_foil!r} m) 与电阻率",
                    "层电流与 RMS 来源：" + is_source + ("（近似）" if is_approx else "（显式）"),
                ],
                "planarmag.solvers.dowell.engine.foil_layer_sequence_loss", "VALID",
                note="" if not is_approx else "层解析使用次级 RMS 电流：" + is_source,
                extra=dowell_extra,
            ))
            if mlt is not None:
                pcu_ac = pcu_ac_per_m * mlt
                add(_rec(
                    "conductor.dowell_p_ac", "conductor", "绕组交流铜损（Dowell 层解析）", "P_cu,ac", pcu_ac, "W",
                    "P_cu,ac = P_ac' * l_turn（P_ac' 为层解析单位长度总损耗，每层按 l_turn 计）",
                    [
                        _src("P_ac'", "record:conductor.dowell_f_r.p_ac_w_per_m", pcu_ac_per_m, "W/m"),
                        _src("l_turn", f"winding.{winding['mean_turn_length_key']}", mlt, "m"),
                    ],
                    [
                        "每层视为 1 匝、长度=l_turn；总损耗=各层单位长度损耗之和 × l_turn",
                        "不含端部、过孔/端接、气隙边缘场；正弦稳态基波频率 f",
                        "次级 RMS 电流来源：" + is_source + ("（近似，层电流由安匝平衡折算）" if is_approx else "（显式）"),
                    ],
                    "planarmag.solvers.dowell.engine.foil_layer_sequence_loss",
                    "WARN" if is_approx else "VALID",
                    note="层电流使用近似 RMS 电流：" + is_source if is_approx else "",
                ))
            else:
                add(_rec(
                    "conductor.dowell_p_ac", "conductor", "绕组交流铜损（Dowell 层解析）", "P_cu,ac", None, "W",
                    "P_cu,ac = P_ac' * l_turn",
                    [_missing_src("l_turn", "winding.mean_turn_length_m")],
                    ["缺少平均匝长时仅能给出单位长度损耗 P_ac'"],
                    "planarmag.solvers.dowell.engine.foil_layer_sequence_loss", "UNVERIFIED",
                    note=f"缺少 winding.mean_turn_length_m，无法将层解析单位长度损耗 P_ac'={pcu_ac_per_m:.6g} W/m 换算为总铜损 P_cu,ac",
                ))
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            layer_reason = f"层解析调用失败（{exc}）"
            layer_model_used = False
            layer_applicable = False

    if not layer_model_used:
        # Classical Dowell closed-form fallback (block of m identical layers)
        if t_foil is not None and layers is not None:
            f_r = dowell_foil_factor(t_foil, freq, int(layers), rho_ohm_m=rho_w)
            f_r_method = "classical_foil_factor"
            f_r_status = "WARN"
            if winding["layer_sequence"] is not None and layer_reason:
                f_r_note = "层序列不可用于层解析：" + layer_reason + "；回退为经典 Dowell 闭式 F_R(m=layers) 近似"
            else:
                f_r_note = (
                    "未提供 winding.layer_sequence；按经典 Dowell 闭式 F_R 单块 m=layers 同电流箔近似"
                    "（趋势/量级估计，不区分初/次级排布；提供 layer_sequence 可启用层解析）"
                )
            dowell_extra = {
                "method": "classical_foil_factor",
                "m_layers": int(layers),
                "penetration_ratio_delta": t_foil / sd_op,
            }
            add(_rec(
                "conductor.dowell_f_r", "conductor", "Dowell 交流电阻系数（经典闭式）", "F_R", f_r, "1",
                "F_R = Delta * [(sinh(2D)+sin(2D))/(cosh(2D)-cos(2D)) + (2/3)(m^2-1)(sinh(D)-sin(D))/(cosh(D)+cos(D))], D=t_f/delta",
                [
                    _src("f", "project.frequency_hz", freq, "Hz"),
                    _src("t_f", f"winding.{winding['foil_thickness_key']}", t_foil, "m"),
                    _src("m_layers", f"winding.{winding['layers_key']}", int(layers), "layers"),
                    _src("rho_Cu", winding["rho_source"], rho_w, "ohm*m"),
                ],
                [
                    "Dowell 1966 经典 1-D 闭式：m 层相同铜箔组成单块且每层载同向同幅电流；无限宽箔、正弦稳态、切向磁场",
                    "不含端部、过孔/端接、气隙边缘场、3-D 效应；未区分初/次级交错时仅为趋势/保守量级估计",
                    "经典 m=layers 假设与真实层排布不同，故状态为 WARN（批准用于趋势比较而非定量签核）",
                ],
                "planarmag.solvers.dowell.engine.dowell_foil_factor", "WARN",
                note=f_r_note,
                extra=dowell_extra,
            ))
            # AC copper loss via classical factor on total DC copper loss (explicit approximation)
            if pcu_dc is not None:
                pcu_ac = f_r * pcu_dc
                add(_rec(
                    "conductor.dowell_p_ac", "conductor", "绕组交流铜损（Dowell 经典近似）", "P_cu,ac", pcu_ac, "W",
                    "P_cu,ac ≈ F_R(m=layers) * P_cu,dc",
                    [
                        _src("F_R", "record:conductor.dowell_f_r", f_r, "1"),
                        _src("P_cu,dc", "record:conductor.p_cu_dc", pcu_dc, "W"),
                    ],
                    [
                        "将经典单块 Dowell 系数乘以总直流铜损的近似估计；未区分初/次级排布",
                        "正弦稳态基波频率 f；不含端部、过孔/端接与 3-D 效应",
                    ],
                    "planarmag.solvers.dowell.engine.dowell_foil_factor", "WARN",
                    note="未启用层解析，P_cu,ac 为经典 Dowell 近似估计（WARN）",
                ))
            else:
                add(_rec(
                    "conductor.dowell_p_ac", "conductor", "绕组交流铜损（Dowell 经典近似）", "P_cu,ac", None, "W",
                    "P_cu,ac ≈ F_R(m=layers) * P_cu,dc",
                    [_missing_src("P_cu,dc", "record:conductor.p_cu_dc (UNVERIFIED)")],
                    [], "planarmag.solvers.dowell.engine.dowell_foil_factor", "UNVERIFIED",
                    note="缺少 P_cu,dc（通常缺平均匝长或 RMS 电流），无法换算交流铜损",
                ))
        else:
            missing = []
            if t_foil is None:
                missing.append("winding.foil_thickness_m")
            if layers is None:
                missing.append("winding.layers")
            add(_rec(
                "conductor.dowell_f_r", "conductor", "Dowell 交流电阻系数", "F_R", None, "1",
                "Dowell 层解析（foil_layer_sequence_loss）或经典闭式 F_R",
                [_missing_src("F_R", " / ".join(missing))],
                [], "planarmag.solvers.dowell.engine", "UNVERIFIED",
                note="缺少 Dowell 所需输入：" + "、".join(missing) + "（不编造层数/铜厚）",
            ))
            add(_rec(
                "conductor.dowell_p_ac", "conductor", "绕组交流铜损（Dowell）", "P_cu,ac", None, "W",
                "P_cu,ac = P_ac' * l_turn（层解析）或 F_R * P_cu,dc（经典近似）",
                [_missing_src("P_cu,ac", " / ".join(missing))],
                [], "planarmag.solvers.dowell.engine", "UNVERIFIED",
                note="缺少 Dowell 所需输入：" + "、".join(missing),
            ))

    # summary copper fields
    j_max = None
    if j_pri is not None or j_sec is not None:
        j_max = max(v for v in (j_pri, j_sec) if v is not None)

    # --- vias ---
    via_single: float | None = None
    via_parallel_r: float | None = None
    via_j: float | None = None
    via_loss: float | None = None
    vc = vias["count"]
    vd = vias["finished_diameter_m"]
    vp = vias["plating_m"]
    vl = vias["length_m"]
    rho_v = vias["rho_ohm_m"]
    if vias["current_a"] is not None:
        via_current = vias["current_a"]
        via_current_source = f"vias.{vias['current_key']}"
        via_current_approx = False
    elif vias["present"]:
        via_current = iout
        via_current_source = "derived: I_out (默认过孔承载输出电流/次级侧假设；可用 vias.current_a 覆盖)"
        via_current_approx = True
    else:
        via_current = None
        via_current_source = ""
        via_current_approx = True

    via_area: float | None = None
    if vd is not None and vp is not None:
        via_area = via_barrel_area(vd, vp)
        add(_rec(
            "conductor.via_barrel_area", "conductor", "过孔孔壁铜截面积", "A_via", via_area, "m^2",
            "A_via = pi * t_plating * (d_finished + t_plating)",
            [
                _src("d_finished", f"vias.{vias['finished_diameter_key']}", vd, "m"),
                _src("t_plating", f"vias.{vias['plating_key']}", vp, "m"),
            ],
            ["环形孔壁铜筒截面，不含焊盘/塞孔/填充物；忽略孔壁粗糙度"],
            "planarmag.analytical.conductor.via_barrel_area", "VALID",
            display=(1.0e12, "um^2"),
        ))
        if vl is not None:
            via_single = via_dc_resistance(vd, vp, vl, rho_v)
            add(_rec(
                "conductor.via_r_dc_single", "conductor", "单个过孔直流电阻", "R_via,1", via_single, "ohm",
                "R_via,1 = rho_via * l_via / A_via，A_via = pi*t*(d+t)",
                [
                    _src("rho_via", vias["rho_source"], rho_v, "ohm*m"),
                    _src("l_via", f"vias.{vias['length_key']}", vl, "m"),
                    _src("d_finished", f"vias.{vias['finished_diameter_key']}", vd, "m"),
                    _src("t_plating", f"vias.{vias['plating_key']}", vp, "m"),
                ],
                [vias["rho_note"], "直流电阻，不含焊盘/平面扩散电阻、接触电阻与趋肤效应；孔壁长度按给定 effective length"],
                "planarmag.analytical.conductor.via_dc_resistance", "VALID",
                display=(1.0e3, "mohm"),
            ))
            if vc is not None:
                via_parallel_r = via_single / vc
                add(_rec(
                    "conductor.via_r_dc_parallel", "conductor", "并联过孔组等效直流电阻", "R_via,eq", via_parallel_r, "ohm",
                    "R_via,eq = R_via,1 / N_via（理想均流并联）",
                    [
                        _src("R_via,1", "record:conductor.via_r_dc_single", via_single, "ohm"),
                        _src("N_via", f"vias.{vias['count_key']}", vc, "1"),
                    ],
                    ["N 个相同过孔理想均流并联（sharing_factor=1）；不含焊盘/平面/端接电阻"],
                    "planarmag.analytical.conductor.via_dc_resistance + planarmag.studio.design_theory", "VALID",
                    display=(1.0e3, "mohm"),
                ))
                if via_current is not None:
                    via_loss = parallel_via_loss(via_current, vc, via_single, 1.0)
                    add(_rec(
                        "conductor.via_loss", "conductor", "过孔组直流损耗", "P_via", via_loss, "W",
                        "P_via = I_via,total^2 * R_via,1 / N_via（sharing_factor=1）",
                        [
                            _src("I_via,total", via_current_source, via_current, "A"),
                            _src("R_via,1", "record:conductor.via_r_dc_single", via_single, "ohm"),
                            _src("N_via", f"vias.{vias['count_key']}", vc, "1"),
                        ],
                        ["理想均流并联（sharing_factor=1）；仅孔壁直流损耗，不含焊盘/平面扩散与交流效应"],
                        "planarmag.analytical.conductor.parallel_via_loss",
                        "WARN" if via_current_approx else "VALID",
                        note="默认过孔电流取输出电流 I_out（次级侧假设），可用 vias.current_a 覆盖" if via_current_approx else "",
                    ))
                else:
                    add(_rec(
                        "conductor.via_loss", "conductor", "过孔组直流损耗", "P_via", None, "W",
                        "P_via = I_via,total^2 * R_via,1 / N_via",
                        [_missing_src("I_via,total", "vias.current_a 或 I_out")],
                        [], "planarmag.analytical.conductor.parallel_via_loss", "UNVERIFIED",
                        note="缺少过孔电流且无法由输出电流确定",
                    ))
            else:
                add(_rec(
                    "conductor.via_r_dc_parallel", "conductor", "并联过孔组等效直流电阻", "R_via,eq", None, "ohm",
                    "R_via,eq = R_via,1 / N_via",
                    [_missing_src("N_via", "vias.count")], [], STUDIO_SOURCE, "UNVERIFIED", note="缺少 vias.count",
                ))
                add(_rec(
                    "conductor.via_loss", "conductor", "过孔组直流损耗", "P_via", None, "W",
                    "P_via = I_via,total^2 * R_via,1 / N_via",
                    [_missing_src("N_via", "vias.count")], [], STUDIO_SOURCE, "UNVERIFIED", note="缺少 vias.count",
                ))
        else:
            add(_rec(
                "conductor.via_r_dc_single", "conductor", "单个过孔直流电阻", "R_via,1", None, "ohm",
                "R_via,1 = rho_via * l_via / A_via",
                [_missing_src("l_via", "vias.length_m")], [], "planarmag.analytical.conductor.via_dc_resistance", "UNVERIFIED",
                note="缺少 vias.length_m，无法计算过孔直流电阻",
            ))
            add(_rec(
                "conductor.via_r_dc_parallel", "conductor", "并联过孔组等效直流电阻", "R_via,eq", None, "ohm",
                "R_via,eq = R_via,1 / N_via",
                [_missing_src("R_via,1", "record:conductor.via_r_dc_single (UNVERIFIED)")],
                [], STUDIO_SOURCE, "UNVERIFIED", note="单个过孔电阻未计算（缺少 vias.length_m）",
            ))
            add(_rec(
                "conductor.via_loss", "conductor", "过孔组直流损耗", "P_via", None, "W",
                "P_via = I_via,total^2 * R_via,1 / N_via",
                [_missing_src("R_via,1", "record:conductor.via_r_dc_single (UNVERIFIED)")],
                [], "planarmag.analytical.conductor.parallel_via_loss", "UNVERIFIED", note="单个过孔电阻未计算（缺少 vias.length_m）",
            ))
        # current density needs only d, t, count, current (not length)
        if vc is not None and via_current is not None:
            via_j = via_current_density(via_current / vc, vd, vp)
            add(_rec(
                "conductor.via_current_density", "conductor", "过孔孔壁平均电流密度", "J_via", via_j, "A/m^2",
                "J_via = (I_via,total / N_via) / A_via，A_via = pi*t*(d+t)",
                [
                    _src("I_via,total", via_current_source, via_current, "A"),
                    _src("N_via", f"vias.{vias['count_key']}", vc, "1"),
                    _src("d_finished", f"vias.{vias['finished_diameter_key']}", vd, "m"),
                    _src("t_plating", f"vias.{vias['plating_key']}", vp, "m"),
                ],
                ["理想均流假设下平均孔壁电流密度；不含电流拥挤/趋肤效应"],
                "planarmag.analytical.conductor.via_current_density",
                "WARN" if via_current_approx else "VALID",
                note="默认过孔电流取输出电流 I_out（次级侧假设），可用 vias.current_a 覆盖" if via_current_approx else "",
                display=(1.0e-6, "A/mm^2"),
            ))
        else:
            missing = []
            if vc is None:
                missing.append("vias.count")
            if via_current is None:
                missing.append("vias.current_a 或 I_out")
            add(_rec(
                "conductor.via_current_density", "conductor", "过孔孔壁平均电流密度", "J_via", None, "A/m^2",
                "J_via = (I_via,total / N_via) / A_via",
                [_missing_src("J_via", " / ".join(missing))], [], "planarmag.analytical.conductor.via_current_density", "UNVERIFIED",
                note="缺少过孔电流密度输入：" + "、".join(missing),
            ))
    else:
        missing = []
        if vd is None:
            missing.append("vias.finished_diameter_m")
        if vp is None:
            missing.append("vias.plating_m")
        if not vias["present"]:
            missing = ["vias（未提供项目 vias 字典）"]
        for rid, label, sym, unit, formula, srcmod in (
            ("conductor.via_barrel_area", "过孔孔壁铜截面积", "A_via", "m^2", "A_via = pi * t_plating * (d_finished + t_plating)", "planarmag.analytical.conductor.via_barrel_area"),
            ("conductor.via_r_dc_single", "单个过孔直流电阻", "R_via,1", "ohm", "R_via,1 = rho_via * l_via / A_via", "planarmag.analytical.conductor.via_dc_resistance"),
            ("conductor.via_r_dc_parallel", "并联过孔组等效直流电阻", "R_via,eq", "ohm", "R_via,eq = R_via,1 / N_via", "planarmag.analytical.conductor.via_dc_resistance + planarmag.studio.design_theory"),
            ("conductor.via_current_density", "过孔孔壁平均电流密度", "J_via", "A/m^2", "J_via = (I_via,total / N_via) / A_via", "planarmag.analytical.conductor.via_current_density"),
            ("conductor.via_loss", "过孔组直流损耗", "P_via", "W", "P_via = I_via,total^2 * R_via,1 / N_via", "planarmag.analytical.conductor.parallel_via_loss"),
        ):
            add(_rec(
                rid, "conductor", label, sym, None, unit, formula,
                [_missing_src(sym, " / ".join(missing))], [], srcmod, "UNVERIFIED",
                note="缺少过孔几何输入：" + "、".join(missing) + "（不编造过孔尺寸/数量）",
            ))

    # =====================================================================
    # 4) Core loss: explicit Steinmetz or read-only material dataset lookup
    # =====================================================================
    pv_core: float | None = None
    pcore: float | None = None
    core_loss_assumptions = [
        "经典 Steinmetz 经验式 P_v = k * f^alpha * B_pk^beta，适用于正弦/对称波形、均匀磁通密度、无直流偏置/无温度耦合（除非系数本身对应给定工况）",
        "k 必须采用 SI 约定：f 单位 Hz、B_pk 单位 T（峰值）、P_v 单位 W/m^3；系数须来自可追溯拟合/厂商数据并覆盖目标频率、磁密、温度与波形",
        "B_pk 为峰值磁通密度（magnetic.b_pk）；V_e 为有效磁芯体积；不含气隙边缘磁通、局部饱和、磁滞回线畸变与热耦合",
    ]
    stz = core["steinmetz"]
    if stz is not None:
        k_stz = stz["k"]
        a_stz = stz["alpha"]
        b_stz = stz["beta"]
        unit_note = stz["unit_note"]
        stz_inputs_base = [
            _src("k", "core.steinmetz.k", k_stz, "W/m^3/(Hz^alpha*T^beta)"),
            _src("alpha", "core.steinmetz.alpha", a_stz, "1"),
            _src("beta", "core.steinmetz.beta", b_stz, "1"),
        ]
        suspicious = _unit_note_suspicious(unit_note)
        if bpk is None:
            missing = []
            if ae is None:
                missing.append("core.ae_m2")
            if n_p is None:
                missing.append("winding.primary_turns")
            add(_rec(
                "core_loss.density", "core_loss", "磁芯损耗密度（Steinmetz）", "P_v", None, "W/m^3",
                "P_v = k * f^alpha * B_pk^beta",
                [*stz_inputs_base, _missing_src("B_pk", " / ".join(missing))],
                core_loss_assumptions,
                "planarmag.analytical.core_loss.volumetric_loss_steinmetz", "UNVERIFIED",
                note="缺少 B_pk（" + "、".join(missing) + "），无法计算磁芯损耗密度",
            ))
        elif suspicious:
            add(_rec(
                "core_loss.density", "core_loss", "磁芯损耗密度（Steinmetz）", "P_v", None, "W/m^3",
                "P_v = k * f^alpha * B_pk^beta",
                [*stz_inputs_base, _src("B_pk", "record:magnetic.b_pk", bpk, "T")],
                core_loss_assumptions,
                "planarmag.analytical.core_loss.volumetric_loss_steinmetz", "UNVERIFIED",
                note=f"core.steinmetz.unit_note={unit_note!r} 疑似非 SI 单位（需 Hz/T/W/m^3）；未自动换算，拒绝计算以免单位错误",
            ))
        else:
            try:
                pv_core = volumetric_loss_steinmetz(freq, bpk, k_stz, a_stz, b_stz)
                note_parts = []
                status_density = "VALID"
                if unit_note:
                    note_parts.append(f"unit_note={unit_note!r}（已记录；未做单位换算，按 SI 约定使用 k）")
                add(_rec(
                    "core_loss.density", "core_loss", "磁芯损耗密度（Steinmetz）", "P_v", pv_core, "W/m^3",
                    "P_v = k * f^alpha * B_pk^beta",
                    [*stz_inputs_base, _src("f", "project.frequency_hz", freq, "Hz"), _src("B_pk", "record:magnetic.b_pk", bpk, "T")],
                    core_loss_assumptions + ([f"core.steinmetz.unit_note={unit_note!r}"] if unit_note else []),
                    "planarmag.analytical.core_loss.volumetric_loss_steinmetz", status_density,
                    note="; ".join(note_parts),
                    display=(1.0e-3, "kW/m^3"),
                    extra={
                        "k_si": k_stz, "alpha": a_stz, "beta": b_stz,
                        "unit_note": unit_note, "method": "explicit_project_steinmetz",
                    },
                ))
            except (ValueError, OverflowError) as exc:
                add(_rec(
                    "core_loss.density", "core_loss", "磁芯损耗密度（Steinmetz）", "P_v", None, "W/m^3",
                    "P_v = k * f^alpha * B_pk^beta",
                    [*stz_inputs_base, _src("B_pk", "record:magnetic.b_pk", bpk, "T")],
                    core_loss_assumptions,
                    "planarmag.analytical.core_loss.volumetric_loss_steinmetz", "UNVERIFIED",
                    note=f"Steinmetz 密度计算失败：{exc}",
                ))
        if pv_core is not None and ve is not None:
            try:
                pcore = core_loss_w(freq, bpk, k_stz, a_stz, b_stz, ve)  # type: ignore[arg-type]
                add(_rec(
                    "core_loss.total", "core_loss", "磁芯损耗（Steinmetz）", "P_core", pcore, "W",
                    "P_core = P_v * V_e = k * f^alpha * B_pk^beta * V_e",
                    [
                        _src("P_v", "record:core_loss.density", pv_core, "W/m^3"),
                        _src("V_e", "record:magnetic.core_volume", ve, "m^3"),
                    ],
                    core_loss_assumptions + [ve_assumption],
                    "planarmag.analytical.core_loss.core_loss_w", "VALID",
                    note=(f"core.steinmetz.unit_note={stz['unit_note']!r}（按 SI 约定使用 k，未换算）" if stz.get("unit_note") else ""),
                ))
            except (ValueError, OverflowError) as exc:
                add(_rec(
                    "core_loss.total", "core_loss", "磁芯损耗（Steinmetz）", "P_core", None, "W",
                    "P_core = P_v * V_e",
                    [_src("P_v", "record:core_loss.density", pv_core, "W/m^3"), _src("V_e", "record:magnetic.core_volume", ve, "m^3")],
                    core_loss_assumptions, "planarmag.analytical.core_loss.core_loss_w", "UNVERIFIED",
                    note=f"磁芯总损耗计算失败：{exc}",
                ))
        elif pv_core is not None:
            add(_rec(
                "core_loss.total", "core_loss", "磁芯损耗（Steinmetz）", "P_core", None, "W",
                "P_core = P_v * V_e",
                [_missing_src("V_e", "core.ve_m3 或 core.ae_m2 + core.le_m")],
                core_loss_assumptions, "planarmag.analytical.core_loss.core_loss_w", "UNVERIFIED",
                note="缺少磁芯有效体积 V_e，仅有损耗密度 P_v (W/m^3)；不编造 V_e",
            ))
        else:
            add(_rec(
                "core_loss.total", "core_loss", "磁芯损耗（Steinmetz）", "P_core", None, "W",
                "P_core = P_v * V_e",
                [_missing_src("P_v", "record:core_loss.density (UNVERIFIED)")],
                core_loss_assumptions, "planarmag.analytical.core_loss.core_loss_w", "UNVERIFIED",
                note="损耗密度未计算，磁芯总损耗 UNVERIFIED",
            ))
    elif core["material"] is not None:
        material = core["material"]
        if bpk is None:
            missing = []
            if ae is None:
                missing.append("core.ae_m2")
            if n_p is None:
                missing.append("winding.primary_turns")
            add(_rec(
                "core_loss.density", "core_loss", "磁芯损耗密度（材料库查询）", "P_v", None, "W/m^3",
                "P_v = k_SI * f^alpha * B_pk^beta（core_materials 数据集查询）",
                [_missing_src("B_pk", " / ".join(missing))],
                core_loss_assumptions, "planarmag.analytical.core_materials.steinmetz_loss_density", "UNVERIFIED",
                note="缺少 B_pk（" + "、".join(missing) + "），无法查询材料库损耗",
            ))
        elif core["temp_c"] is None:
            add(_rec(
                "core_loss.density", "core_loss", "磁芯损耗密度（材料库查询）", "P_v", None, "W/m^3",
                "P_v = k_SI * f^alpha * B_pk^beta（core_materials 数据集查询）",
                [
                    _src("material", f"core.{core['keys']['material']}", material, None),
                    _missing_src("temperature_c", "core.temp_c / project.core_loss_temp_c / winding_temp_c / max_temp_c"),
                ],
                core_loss_assumptions + ["材料库查询必须显式给出温度（离散温度点精确匹配或厂商温度多项式区间），不得以猜测温度替代"],
                "planarmag.analytical.core_materials.steinmetz_loss_density", "UNVERIFIED",
                note=f"core.material={material!r} 但未提供显式磁芯损耗温度（core.temp_c / project.core_loss_temp_c / winding_temp_c / max_temp_c）；材料库查询保持 UNVERIFIED",
            ))
        else:
            temp_c = core["temp_c"]
            try:
                lookup = _steinmetz_material_lookup(material, freq, bpk, temp_c)
                pv_core = float(lookup["pv_w_m3"])
                lookup_warnings = [str(w) for w in lookup.get("warnings", [])]
                for lw in lookup_warnings:
                    warnings.append(f"core_materials[{lookup.get('record_id')}]: {lw}")
                prov = lookup.get("provenance", {})
                add(_rec(
                    "core_loss.density", "core_loss", "磁芯损耗密度（材料库查询）", "P_v", pv_core, "W/m^3",
                    "P_v = k_SI * f^alpha * B_pk^beta（数据集记录，经典 Steinmetz 正弦公式）",
                    [
                        _src("material", f"core.{core['keys']['material']}", material, None),
                        _src("f", "project.frequency_hz", freq, "Hz"),
                        _src("B_pk", "record:magnetic.b_pk", bpk, "T"),
                        _src("temperature_c", core["temp_source"], temp_c, "degC"),
                    ],
                    core_loss_assumptions + [
                        "数据来源：planarmag.analytical.core_materials（datasets/core_loss/steinmetz_parameters_v013.jsonl，只读查询，禁止外推）",
                        "材料库条目为研究参考估算（非已验证设计输入）；适用域边界/重叠/间隙告警见 lookup_warnings",
                    ],
                    "planarmag.analytical.core_materials.steinmetz_loss_density", "WARN",
                    note=f"record_id={lookup.get('record_id')}; k_source={lookup.get('k_source')}; 厂商/数据集适用条件限制见 warnings",
                    extra={
                        "method": "material_dataset_lookup",
                        "record_id": lookup.get("record_id"),
                        "material_dataset": lookup.get("material"),
                        "manufacturer": lookup.get("manufacturer"),
                        "k_si": lookup.get("k_si"),
                        "alpha": lookup.get("alpha"),
                        "beta": lookup.get("beta"),
                        "k_source": lookup.get("k_source"),
                        "verification_status": lookup.get("verification_status"),
                        "provenance": prov,
                        "lookup_warnings": lookup_warnings,
                    },
                ))
                if ve is not None and math.isfinite(pv_core * ve):
                    pcore = pv_core * ve
                    add(_rec(
                        "core_loss.total", "core_loss", "磁芯损耗（材料库查询）", "P_core", pcore, "W",
                        "P_core = P_v * V_e（P_v 来自 core_materials 查询）",
                        [
                            _src("P_v", "record:core_loss.density", pv_core, "W/m^3"),
                            _src("V_e", "record:magnetic.core_volume", ve, "m^3"),
                        ],
                        core_loss_assumptions + [ve_assumption, "材料库查询结果为研究参考估算（WARN）"],
                        "planarmag.analytical.core_materials + planarmag.studio.design_theory", "WARN",
                        note=f"record_id={lookup.get('record_id')}；仅经典 Steinmetz 估算",
                    ))
                elif ve is not None:
                    add(_rec(
                        "core_loss.total", "core_loss", "磁芯损耗（材料库查询）", "P_core", None, "W",
                        "P_core = P_v * V_e",
                        [
                            _src("P_v", "record:core_loss.density", pv_core, "W/m^3"),
                            _src("V_e", "record:magnetic.core_volume", ve, "m^3"),
                        ],
                        core_loss_assumptions, "planarmag.analytical.core_materials + planarmag.studio.design_theory", "UNVERIFIED",
                        note="P_core = P_v * V_e 数值溢出/非有限，拒绝返回非有限值",
                    ))
                else:
                    add(_rec(
                        "core_loss.total", "core_loss", "磁芯损耗（材料库查询）", "P_core", None, "W",
                        "P_core = P_v * V_e",
                        [_missing_src("V_e", "core.ve_m3 或 core.ae_m2 + core.le_m")],
                        core_loss_assumptions, "planarmag.analytical.core_materials + planarmag.studio.design_theory", "UNVERIFIED",
                        note="缺少磁芯有效体积 V_e，无法将查询所得损耗密度换算为总磁芯损耗",
                    ))
            except (ValueError, FileNotFoundError) as exc:
                msg = " ".join(str(exc).split())
                if len(msg) > 420:
                    msg = msg[:417] + "..."
                add(_rec(
                    "core_loss.density", "core_loss", "磁芯损耗密度（材料库查询）", "P_v", None, "W/m^3",
                    "P_v = k_SI * f^alpha * B_pk^beta（core_materials 数据集查询）",
                    [
                        _src("material", f"core.{core['keys']['material']}", material, None),
                        _src("f", "project.frequency_hz", freq, "Hz"),
                        _src("B_pk", "record:magnetic.b_pk", bpk, "T"),
                        _src("temperature_c", core["temp_source"], temp_c, "degC"),
                    ],
                    core_loss_assumptions + ["材料库查询禁止外推；查不到/超出声明适用域时拒绝并保持 UNVERIFIED"],
                    "planarmag.analytical.core_materials.steinmetz_loss_density", "UNVERIFIED",
                    note=f"材料库查询未通过（material={material!r}, f={freq!r} Hz, B_pk={bpk!r} T, T={temp_c!r} degC）：{msg}",
                ))
                add(_rec(
                    "core_loss.total", "core_loss", "磁芯损耗（材料库查询）", "P_core", None, "W",
                    "P_core = P_v * V_e",
                    [_missing_src("P_v", "record:core_loss.density (UNVERIFIED)")],
                    core_loss_assumptions, "planarmag.analytical.core_materials + planarmag.studio.design_theory", "UNVERIFIED",
                    note="损耗密度查询未通过，磁芯总损耗 UNVERIFIED",
                ))
    else:
        add(_rec(
            "core_loss.density", "core_loss", "磁芯损耗密度（Steinmetz）", "P_v", None, "W/m^3",
            "P_v = k * f^alpha * B_pk^beta",
            [_missing_src("steinmetz/material", "core.steinmetz.{k,alpha,beta} 或 core.material")],
            core_loss_assumptions,
            "planarmag.analytical.core_loss.volumetric_loss_steinmetz", "UNVERIFIED",
            note="未提供 core.steinmetz 参数，也未提供 core.material；不编造默认材质或损耗系数",
        ))
        add(_rec(
            "core_loss.total", "core_loss", "磁芯损耗（Steinmetz）", "P_core", None, "W",
            "P_core = P_v * V_e",
            [_missing_src("P_v", "record:core_loss.density (UNVERIFIED)")],
            core_loss_assumptions,
            "planarmag.analytical.core_loss.core_loss_w", "UNVERIFIED",
            note="磁芯损耗系数或材料缺失，磁芯总损耗 UNVERIFIED",
        ))

    # =====================================================================
    # 5) Leakage inductance and parasitic capacitance (always UNVERIFIED)
    # =====================================================================
    add(_rec(
        "parasitic.leakage_inductance", "parasitic", "漏感", "L_lk", None, "H",
        "需要完整绕组几何/场模型（层间绝缘厚度、排布、端部与气隙边缘场）；本模块不提供无几何依据的漏感闭式近似",
        [_missing_src("L_lk", "winding.insulation_thickness_m / 绕组几何与耦合模型（未建模）")],
        ["缺少完整几何与耦合模型；不伪造漏感近似值，保持 UNVERIFIED"],
        STUDIO_SOURCE, "UNVERIFIED",
        note="缺少完整绕组几何（层间绝缘厚度、绕组排布/交错、端部与气隙边缘场）与耦合模型；漏感保持 UNVERIFIED，不伪造经验值",
    ))
    add(_rec(
        "parasitic.parasitic_capacitance", "parasitic", "寄生电容", "C_par", None, "F",
        "需要层间/匝间/绕组对磁芯几何、介电常数与静电场耦合模型；本模块不计算寄生电容",
        [_missing_src("C_par", "层间介质厚度/介电常数/重叠面积/耦合模型（未建模）")],
        ["缺少几何与耦合模型；不伪造寄生电容数值，保持 UNVERIFIED"],
        STUDIO_SOURCE, "UNVERIFIED",
        note="缺少层间/匝间/对磁芯几何、介电常数与耦合模型；寄生电容保持 UNVERIFIED，不伪造数值",
    ))

    # =====================================================================
    # 6) Efficiency estimate from computed losses
    # =====================================================================
    total_loss: float | None = None
    eta_est: float | None = None
    if (
        pcu_ac is not None and pcore is not None
        and math.isfinite(pcu_ac) and math.isfinite(pcore)
        and math.isfinite(pcu_ac + pcore)
    ):
        pvia_for_eff = via_loss if (via_loss is not None and math.isfinite(via_loss)) else 0.0
        total_loss = pcu_ac + pcore + pvia_for_eff
        if not math.isfinite(total_loss):
            total_loss = None
        elif total_loss >= 0.0:
            eta_est = pout / (pout + total_loss)
    if eta_est is not None:
        missing_via_note = ""
        if via_loss is None:
            missing_via_note = "；未含过孔损耗（过孔输入缺失或 UNVERIFIED）"
        add(_rec(
            "power.efficiency_estimate", "power", "效率估算（损耗法）", "eta_est", eta_est, "1",
            "eta_est = P_out / (P_out + P_cu,ac + P_core + P_via)",
            [
                _src("P_out", "record:power.output", pout, "W"),
                _src("P_cu,ac", "record:conductor.dowell_p_ac", pcu_ac, "W"),
                _src("P_core", "record:core_loss.total", pcore, "W"),
                _src("P_via", "record:conductor.via_loss", via_loss, "W"),
            ],
            [
                "仅基于当前可计算的 P_cu,ac + P_core (+ P_via)；不含端接、漏感/涡流端部效应、驱动/控制与死区损耗",
                "效率估算为单点稳态值，未做温度/参数迭代" + missing_via_note,
            ],
            STUDIO_SOURCE, "WARN",
            note="基于理论损耗单项求和的效率估算（WARN）；不是实测效率，也不绑定 target" + missing_via_note,
        ))
    else:
        missing = []
        if pcu_ac is None:
            missing.append("P_cu,ac")
        if pcore is None:
            missing.append("P_core")
        if not missing:
            missing.append("损耗求和非有限（数值溢出）")
        add(_rec(
            "power.efficiency_estimate", "power", "效率估算（损耗法）", "eta_est", None, "1",
            "eta_est = P_out / (P_out + P_cu,ac + P_core + P_via)",
            [_missing_src("P_loss", " / ".join(missing))],
            [], STUDIO_SOURCE, "UNVERIFIED",
            note="缺少效率估算所需损耗：" + "、".join(missing),
        ))

    # =====================================================================
    # 6b) Thermal: single-node ΔT = Rth * P only when explicit inputs exist
    # =====================================================================
    rth = thermal["rth_k_per_w"]
    thermal_power = thermal["power_w"]
    thermal_power_source = ""
    thermal_power_note = ""
    thermal_power_status = "UNVERIFIED"
    if thermal_power is not None:
        thermal_power_source = thermal["power_key"] or "thermal.power_w"
        thermal_power_source = "thermal." + thermal_power_source if not thermal_power_source.startswith(("thermal.", "project.")) else thermal_power_source
        thermal_power_status = "VALID"
        thermal_power_note = ""
    elif total_loss is not None:
        thermal_power = total_loss
        thermal_power_source = "derived: P_cu,ac + P_core (+ P_via) from theory records"
        thermal_power_status = "WARN"
        thermal_power_note = "总损耗由理论损耗项求和（未含端接/漏感等）；未提供显式 thermal.power_w"
    dT: float | None = None
    dT_status = "UNVERIFIED"
    dT_note = ""
    if rth is not None and thermal_power is not None:
        dT = temperature_rise_k(thermal_power, rth)
        dT_status = "VALID" if thermal_power_status == "VALID" else "WARN"
        dT_note = thermal_power_note
        add(_rec(
            "thermal.temperature_rise", "thermal", "稳态温升（单节点 Rth*P）", "DeltaT", dT, "K",
            "DeltaT = R_th * P_loss",
            [
                _src("P_loss", thermal_power_source, thermal_power, "W"),
                _src("R_th", thermal["rth_key"] or "thermal.rth_k_per_w", rth, "K/W"),
            ],
            [
                "仅单节点稳态集中热阻模型 ΔT=Rth*P；不含耦合迭代、对流/辐射/接触热阻、温度相关损耗与热容",
                "R_th 由项目显式给定，不编造封装/散热条件；不区分磁芯/绕组/过孔局部热点",
            ],
            "planarmag.analytical.thermal.temperature_rise_k", dT_status,
            note=dT_note,
            display=(1.0, "K"),
        ))
    else:
        missing = []
        if rth is None:
            missing.append("热阻 thermal.rth_k_per_w（或 theta_ja_k_per_w / 顶层 rth_k_per_w）")
        if thermal_power is None:
            missing.append("损耗 thermal.power_w 或可计算的 P_cu,ac + P_core")
        add(_rec(
            "thermal.temperature_rise", "thermal", "稳态温升（单节点 Rth*P）", "DeltaT", None, "K",
            "DeltaT = R_th * P_loss",
            [_missing_src("DeltaT", " / ".join(missing))],
            ["仅当项目给出热阻与损耗（或可计算总损耗）时计算 ΔT=Rth*P；否则 UNVERIFIED"],
            "planarmag.analytical.thermal.temperature_rise_k", "UNVERIFIED",
            note="缺少热计算输入：" + "、".join(missing) + "（可选耦合迭代不在本模块）",
        ))

    hotspot: float | None = None
    if dT is not None and amb is not None:
        hotspot = amb + dT
        over_limit = tmax is not None and hotspot > tmax
        if dT_status == "VALID" and not over_limit:
            hot_status = "VALID"
            hot_note = ""
        elif over_limit:
            hot_status = "WARN"
            hot_note = f"预估热点温度 {hotspot:.6g} degC 超过项目上限 max_temp_c={tmax:.6g} degC"
        else:
            hot_status = "WARN"
            hot_note = dT_note
        add(_rec(
            "thermal.hotspot_temperature", "thermal", "预估热点温度（Ta + ΔT）", "T_hot", hotspot, "degC",
            "T_hot = T_ambient + DeltaT",
            [
                _src("T_ambient", "project.ambient_c", amb, "degC"),
                _src("DeltaT", "record:thermal.temperature_rise", dT, "K"),
            ],
            ["单节点均匀温度假设；热点温度仅为 Ta+ΔT 估算，不代表局部最高温度或热稳态收敛结果"],
            STUDIO_SOURCE, hot_status, note=hot_note,
        ))
    else:
        missing = []
        if dT is None:
            missing.append("DeltaT")
        if amb is None:
            missing.append("project.ambient_c")
        add(_rec(
            "thermal.hotspot_temperature", "thermal", "预估热点温度（Ta + ΔT）", "T_hot", None, "degC",
            "T_hot = T_ambient + DeltaT",
            [_missing_src("T_hot", " / ".join(missing))],
            [], STUDIO_SOURCE, "UNVERIFIED",
            note="缺少热点温度输入：" + "、".join(missing),
        ))

    # =====================================================================
    # 7) Summary
    # =====================================================================
    _put_summary(summary, reasons_map, "input_voltage_v", vin, None)
    _put_summary(summary, reasons_map, "output_voltage_v", vout, None)
    _put_summary(summary, reasons_map, "output_power_w", pout, None)
    _put_summary(summary, reasons_map, "input_power_w", pin, "缺少 efficiency_target，输入功率未确定")
    _put_summary(summary, reasons_map, "efficiency_target", eta, "未提供 efficiency_target")
    _put_summary(summary, reasons_map, "output_current_a", iout, None)
    _put_summary(summary, reasons_map, "input_current_a", iin, "缺少 efficiency_target，输入电流未确定")
    _put_summary(summary, reasons_map, "turns_ratio", turns_ratio_value, "缺少 primary_turns/secondary_turns")
    _put_summary(summary, reasons_map, "volts_per_turn_v_per_turn", volts_per_turn, "缺少 primary_turns")
    _put_summary(summary, reasons_map, "volt_seconds_per_turn_vs", volt_seconds_per_turn, "缺少 primary_turns")
    _put_summary(summary, reasons_map, "b_pk_t", bpk, "缺少 core.ae_m2 或 winding.primary_turns，B_pk 未计算")
    _put_summary(summary, reasons_map, "delta_b_t", db, "B_pk 未计算")
    _put_summary(summary, reasons_map, "lm_h", lm, lm_note or "缺少 AL 或 gap/mu_r/le 等励磁电感输入")
    _put_summary(summary, reasons_map, "im_pk_a", (vpri_amp / (4.0 * freq * lm)) if (lm is not None and lm > 0) else None, "L_m 未计算")
    _put_summary(summary, reasons_map, "gap_required_m", gap_required, gap_req_note or "缺少 target_lm_h / Ae / N_p 或目标不可实现")
    _put_summary(summary, reasons_map, "gap_input_m", gap_in, "未提供 core.gap_m")
    _put_summary(summary, reasons_map, "ae_m2", ae, "缺少 core.ae_m2")
    _put_summary(summary, reasons_map, "aw_m2", aw, "缺少 core.window_area_m2")
    _put_summary(summary, reasons_map, "area_product_m4", (ae * aw) if (ae is not None and aw is not None) else None, "缺少 core.ae_m2 或 core.window_area_m2")
    _put_summary(summary, reasons_map, "ve_m3", ve, "缺少 core.ve_m3 且无法由 Ae*le 近似")
    _put_summary(summary, reasons_map, "b_peak_check_ratio", b_peak_ratio, "缺少 B_pk 或 core.bmax_t")
    _put_summary(summary, reasons_map, "skin_depth_m", sd_op, None)
    _put_summary(summary, reasons_map, "skin_depth_20c_m", sd20, None)
    _put_summary(summary, reasons_map, "skin_depth_100c_m", sd100, None)
    _put_summary(summary, reasons_map, "copper_resistivity_ohm_m", rho_w, None)
    _put_summary(summary, reasons_map, "j_cu_primary_a_per_m2", j_pri, "缺少 foil 尺寸或初级 RMS 电流")
    _put_summary(summary, reasons_map, "j_cu_secondary_a_per_m2", j_sec, "缺少 foil 尺寸或次级 RMS 电流")
    _put_summary(summary, reasons_map, "j_cu_a_per_m2", j_max, "缺少 foil 尺寸或绕组 RMS 电流")
    _put_summary(summary, reasons_map, "foil_r_dc_per_m_ohm", r_per_m, "缺少 foil 厚度/宽度")
    _put_summary(summary, reasons_map, "r_dc_primary_ohm", rdc_p, rdc_p_note or "缺少 mean_turn_length_m / primary_turns")
    _put_summary(summary, reasons_map, "r_dc_secondary_ohm", rdc_s, rdc_s_note or "缺少 mean_turn_length_m / secondary_turns")
    _put_summary(summary, reasons_map, "r_dc_total_ohm", rdc_total, "缺少 R_dc,p 或 R_dc,s")
    _put_summary(summary, reasons_map, "rac_ratio", f_r, f_r_note or "缺少 Dowell 所需层数/铜厚/层序列")
    rac_equiv = (rdc_p * f_r) if (rdc_p is not None and f_r is not None) else None
    _put_summary(
        summary, reasons_map, "r_ac_equivalent_ohm", rac_equiv,
        "缺少 R_dc,p 或 F_R" if rac_equiv is None else None,
    )
    _put_summary(summary, reasons_map, "p_cu_dc_w", pcu_dc, pcu_dc_note or "缺少 R_dc/RMS 电流")
    _put_summary(
        summary, reasons_map, "p_cu_w", pcu_ac,
        "缺少 Dowell 所需输入或平均匝长" if pcu_ac is None else None,
    )
    _put_summary(
        summary, reasons_map, "p_core_w", pcore,
        "缺少 Steinmetz 参数/材料或 B_pk/Ve" if pcore is None else None,
    )
    _put_summary(
        summary, reasons_map, "p_via_w", via_loss,
        "缺少过孔几何/电流（UNVERIFIED）" if via_loss is None else None,
    )
    _put_summary(summary, reasons_map, "r_via_single_ohm", via_single, "缺少过孔直径/镀层/长度")
    _put_summary(summary, reasons_map, "r_via_parallel_ohm", via_parallel_r, "缺少单个过孔电阻或 count")
    _put_summary(summary, reasons_map, "j_via_a_per_m2", via_j, "缺少过孔几何/数量/电流")
    _put_summary(
        summary, reasons_map, "total_loss_w", total_loss,
        "缺少 P_cu,ac 或 P_core，无法求总损耗" if total_loss is None else None,
    )
    _put_summary(
        summary, reasons_map, "efficiency_estimate", eta_est,
        "缺少 P_cu,ac 或 P_core，无法估算效率" if eta_est is None else None,
    )
    _put_summary(summary, reasons_map, "temperature_rise_k", dT, dT_note or ("缺少热阻或损耗" if dT is None else None))
    _put_summary(
        summary, reasons_map, "hotspot_c", hotspot,
        "缺少 DeltaT 或 ambient_c" if hotspot is None else None,
    )
    _put_summary(
        summary, reasons_map, "leakage_inductance_h", None,
        "缺少完整绕组几何/耦合模型；漏感保持 UNVERIFIED（不伪造）",
    )
    _put_summary(
        summary, reasons_map, "parasitic_capacitance_f", None,
        "缺少几何/介电常数/耦合模型；寄生电容保持 UNVERIFIED（不伪造）",
    )

    # record counts and overall status
    counts = {"VALID": 0, "WARN": 0, "UNVERIFIED": 0}
    for rec in records:
        counts[rec["status"]] += 1
    counts["total"] = len(records)
    if counts["UNVERIFIED"] > 0:
        overall = "PARTIAL"
    elif counts["WARN"] > 0:
        overall = "WARN"
    else:
        overall = "VALID"
    summary["status"] = overall
    summary["record_counts"] = counts
    summary["reasons"] = reasons_map
    summary["hardware"] = HARDWARE_STATUS
    summary["inputs_name"] = norm["name"]
    summary["inputs_topology"] = norm["topology"]

    # dynamic warnings from records (WARN / UNVERIFIED) - notes are already human readable
    for rec in records:
        if rec["status"] == "UNVERIFIED":
            warnings.append(f"UNVERIFIED {rec['id']}: {rec['note'] or '缺少必要输入'}")
        elif rec["status"] == "WARN":
            warnings.append(f"WARN {rec['id']}: {rec['note'] or '存在近似/假设，见 assumptions'}")
    warnings = list(dict.fromkeys(warnings))

    result = {
        "ok": True,
        "status": overall,
        "inputs_normalized": norm,
        "records": records,
        "summary": summary,
        "warnings": warnings,
        "limitations": limitations,
        "hardware": HARDWARE_STATUS,
    }
    if design is not None:
        result = _routed_copper(result, design)
    # final defensive JSON sanity: all values finite, no NaN/Inf, plain JSON types
    json.dumps(result, allow_nan=False)
    return result


def _steinmetz_material_lookup(material: str, frequency_hz: float, b_pk_t: float, temperature_c: float) -> dict[str, Any]:
    """Read-only wrapper around core_materials.steinmetz_loss_density (explicit args, no extrapolation)."""
    from planarmag.analytical.core_materials import steinmetz_loss_density

    return steinmetz_loss_density(
        material=material,
        frequency_hz=frequency_hz,
        b_pk_t=b_pk_t,
        temperature_c=temperature_c,
        allow_extrapolation=False,
    )


evaluate_design = calculate_all  # documented alias: identical callable object
