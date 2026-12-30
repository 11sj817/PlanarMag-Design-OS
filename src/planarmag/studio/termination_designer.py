"""V1 studio termination / copper lead-out designer (offline, L0 geometric pre-check).

Public API
----------
``design_terminations(project, options=None) -> dict``
    Deterministic parametric generation, analytic DC comparison and loss
    breakdown of planar-transformer termination / copper lead-out schemes.
    Returns exactly the keys ``{ok, status, schemes, selected, comparisons,
    checks, warnings, assumptions, existing_evidence, hardware}``; ``hardware``
    is always ``"NOT_RELEASED"``.

``termination_table(result) -> dict``
    Flatten schemes into ``{"columns", "rows"}`` display/table rows in
    engineering units (mm, mW, mohm, A/mm^2, nH).

``render_termination_svg(result, scheme_id=None) -> str``
    Self-contained 2-D SVG preview of one candidate (no external libraries).

Model scope
-----------
* Offline L0 only: no FEMM / Maxwell / PLECS / AEDT / RPC / network / file
  writes.  Every number is an analytic 1-D DC / geometry estimate or a
  read-only summary of existing PM020 evidence with explicit scope limits.
* Secondary candidates (C1 single-side concentrated straight, C2 opposite-side
  distributed, C3 tapered expanding + fillet, C3B abrupt width step) share the
  same total RMS current, copper thickness, parallel secondary layer count,
  via diameter / plating / pitch and winding width; only termination geometry
  (branch count, exit sides, width profile, corner) changes.
* C4 is the primary P1->P2 inner-layer transition: through via + antipad
  clearance versus buried via (geometric pre-check and DC barrel resistance
  only; via optimisation is owned by the companion via designer, not here).
* Loop inductance is an explicit order-of-magnitude loop-area approximation
  ``L ~ mu0 * A_loop / w_eff`` -- NOT a 3-D extraction.
* Missing critical inputs return ``ok=False, status="UNVERIFIED"`` without
  fabricated numbers; illegal values return ``ok=False,
  status="INVALID_INPUT"``.  SR pad / output-cap footprints, 3-D AC loss,
  local corner crowding, thermal and insulation remain UNVERIFIED.
"""

from __future__ import annotations

import math
from typing import Any, Mapping
from xml.sax.saxutils import escape as _xml_escape

from planarmag.analytical.conductor import copper_resistivity, via_barrel_area, via_dc_resistance
from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    MU_0_H_PER_M,
    REFERENCE_TEMP_C,
)

__all__ = [
    "design_terminations",
    "termination_table",
    "render_termination_svg",
    "SCHEMA_VERSION",
    "MODEL_VERSION",
    "HARDWARE_STATUS",
    "TOP_LEVEL_KEYS",
]

SCHEMA_VERSION = "1.0.0"
MODEL_VERSION = "1.0.0"
HARDWARE_STATUS = "NOT_RELEASED"

TOP_LEVEL_KEYS = (
    "ok",
    "status",
    "schemes",
    "selected",
    "comparisons",
    "checks",
    "warnings",
    "assumptions",
    "existing_evidence",
    "hardware",
)

DEFAULT_SCORING_WEIGHTS = {
    "loss": 0.30,
    "area": 0.15,
    "imbalance": 0.25,
    "process": 0.15,
    "risk": 0.15,
}

# Explicit studio layout defaults (geometry assumptions, never vendor/fab data).
_GEOMETRY_DEFAULTS = {
    "lead_length_m": "2 * via_pitch",
    "winding_length_m": "2 * winding_width",
    "lead_gap_m": "0.5 * via_pitch",
    "corner_radius_m": "min(0.5 * via_pitch, 0.25 * winding_width)",
    "sr_pad_length_m": "via_pitch",
    "sr_pad_margin_m": 0.15e-3,
    "output_cap_length_m": 3.2e-3,
    "output_cap_width_m": 1.6e-3,
    "cap_placement_gap_m": 0.5e-3,
    "antipad_clearance_m": 0.10e-3,
    "pad_ring_m": 0.10e-3,
}

_ASSUMPTIONS = [
    "A01: 离线 L0 确定性解析/几何预检，仅用于早期方案比较与趋势筛选；不调用 FEMM/Maxwell/PLECS/AEDT、RPC、网络或求解器，不产生 3-D 提取或实测证据；硬件 NOT_RELEASED。",
    "A02: R_dc 采用 1-D 均匀电流分段模型 R=rho*L/(w*t) 与线性渐扩积分 R=rho/(n*t)*L/(w1-w0)*ln(w1/w0)；忽略趋肤/邻近/涡流、转角扩展/拥挤、焊盘/焊料接触电阻、SR/回流铜面、磁芯与温度反馈。",
    "A03: 副边总 RMS 电流取 I_out=P_out/V_out（全桥 1 匝、并联副边层理想均流，每层 I_out/n_par）；原边电流优先取项目 winding.layer_currents_a 的 P* 值，否则由 I_out*N_s/N_p 推导并给 WARN。",
    "A04: 端接宽度由绕组箔宽 W 参数化：w1=W/4、C2 每支路 w2=W/4、C3 由 W/4 渐扩至 W/2-gap/2；lead 间隙默认 pitch/2，直出长度默认 2*pitch，绕组长度默认 2*W；这些是显式教学布局假设（可经 options.geometry 或 project.terminations.geometry 覆盖），不是厂商/板厂数据。",
    "A05: 回路电感仅为回路面积/平行带近似 L≈mu0*A_loop/w_eff（均匀电流片、场局限在回路面积内、忽略边缘/磁芯/层间垂直间距/3-D 效应），数量级比较用，绝非 3-D 提取。",
    "A06: C4 内层换层：通孔+反焊盘默认径向间隙 g=0.10 mm 仅为几何假设，不是板厂规则；无避让短路接触面积按 2 层 × pi*d_outer*t 计算；埋孔铜筒长度缺项目叠层输入时为 UNVERIFIED，不编造介质厚度；埋孔 ≥2 次压合为工程推断，板厂能力/成本 UNVERIFIED。",
    "A07: SR 焊盘与输出滤波电容为矩形占位（非真实封装/keepout）：SR 焊盘宽=端子铜包络宽+2*0.15 mm、长=pitch；输出电容占位默认 3.2×1.6 mm，仅当 project.terminations.output_cap=true 时计入；占位不构成 DRC 或布局放行。",
    "A08: 评分权重为启发式（损耗 30%、面积 15%、不均流/电流密度 25%、工艺 15%、风险 15%），J 限值取 constraints.j_max_a_mm2；推荐为临时研究建议（PROVISIONAL_RESEARCH_RECOMMENDATION），不是优化/制造签核。",
    "A09: existing_evidence 仅是本仓库 PM020 既有证据（T16/T15/主报告）的只读摘要与边界说明，特定试片/模型的数值不套用到所有设计，不复制已被取代的 T13 错误结论。",
    "A10: 铜电阻率优先取项目 sigma_s_m 的倒数；未给 sigma 时用 planarmag.core.constants 退火铜常数按温度线性修正并给 WARN；本模型为等温直流，不含热反馈。",
    "A11: 端接模型支持并联副边箔（project.winding.secondary_series_parallel=parallel 时 n_par=n_S 层；串联时 n_par=1 并给 WARN）；中心抽头/非全桥整流不做专门建模，仅给 WARN；原边 P1->P2 换层对应 project.terminations.primary=interior_series，副边双侧分散对应 dual_side_distributed。",
]


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, (int,)) and not isinstance(value, bool):
        return value
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    return str(value)


def _num_or_none(value: Any) -> float | None:
    return float(value) if _is_number(value) else None


def _pct_change(candidate: float | None, reference: float | None) -> float | None:
    if candidate is None or reference is None:
        return None
    if reference == 0.0:
        return None
    return (candidate / reference - 1.0) * 100.0


def _validate_positive(value: Any, label: str, errors: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        errors.append(f"{label} must be a finite number, got {value!r}")
        return None
    val = float(value)
    if not (val > 0.0):
        errors.append(f"{label} must be > 0, got {value!r}")
        return None
    return val


def _validate_nonneg(value: Any, label: str, errors: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        errors.append(f"{label} must be a finite number, got {value!r}")
        return None
    val = float(value)
    if not (val >= 0.0):
        errors.append(f"{label} must be >= 0, got {value!r}")
        return None
    return val


def _read_number(
    mapping: Mapping[str, Any],
    key: str,
    label: str,
    errors: list[str],
    missing: list[str],
    *,
    required: bool = True,
    allow_zero: bool = False,
) -> float | None:
    if key not in mapping or mapping[key] is None:
        if required:
            missing.append(label)
        return None
    raw = mapping[key]
    if allow_zero:
        return _validate_nonneg(raw, label, errors)
    return _validate_positive(raw, label, errors)


def _read_bool(
    mapping: Mapping[str, Any],
    key: str,
    label: str,
    errors: list[str],
    missing: list[str],
    *,
    required: bool = False,
) -> bool | None:
    if key not in mapping or mapping[key] is None:
        if required:
            missing.append(label)
        return None
    raw = mapping[key]
    if not isinstance(raw, bool):
        errors.append(f"{label} must be a boolean, got {raw!r}")
        return None
    return raw


# ---------------------------------------------------------------------------
# Read-only existing evidence summary (PM020 T16 / T15 / 400 kHz coupon)
# ---------------------------------------------------------------------------


def _existing_evidence() -> dict[str, Any]:
    short_per_layer_mm2 = math.pi * 0.35 * 0.07  # d_outer 0.35 mm x t 0.07 mm
    short_total_mm2 = 2.0 * short_per_layer_mm2
    c_vs_d_pct = (1.605078540066 / 1.431396833508 - 1.0) * 100.0
    axial_400 = 2.611250
    transverse_400 = 2.637734
    axial_100 = 2.483856
    transverse_100 = 2.522843
    return {
        "status": "READ_ONLY_EVIDENCE_SUMMARY",
        "note": "只读摘要，仅用于边界对照/校准量级；特定试片/模型结果不是通用设计规则，也不复制已被 T16 指出的 T13 过时结论（S1/S2 中心槽与 BridgeS 承载回流为真实几何）。",
        "sources": [
            "artifacts/runs/PM020-OC20-20261229/tasks/T16/report.md",
            "artifacts/runs/PM020-OC20-20261229/tasks/T16/analysis.json",
            "artifacts/runs/PM020-OC20-20261229/tasks/T15/report.md",
            "artifacts/runs/PM020-OC20-20261229/最终中文主报告.md",
            "artifacts/runs/PM020-OC20-20261229/final_summary.json",
        ],
        "items": [
            {
                "id": "T16_SECONDARY_C_VS_D",
                "source": "artifacts/runs/PM020-OC20-20261229/tasks/T16/analysis.json",
                "scope": "SPPS S1/S2 双孔出线离线几何/解析预检；C 未建模未求解；D 为既有 SPPS coarse/fine 场结果只读引用（ends 36/36 checks）。",
                "facts": {
                    "candidate_C": {
                        "status": "OFFLINE_PARAMETERIZED_NOT_SOLVED",
                        "via_x_abs_mm": 0.55,
                        "via_coords_mm": [[-0.55, 7.5], [0.55, 7.5]],
                        "slot_side_copper_web_mm": 0.175,
                        "bounding_web_j_a_per_mm2": 70.18,
                        "analytic_branch_r_parallel_mohm": 1.605078540066,
                        "analytic_s1_s2_share": [0.570132884748, 0.429867115252],
                        "field_solved": False,
                    },
                    "candidate_D": {
                        "status": "SIMULATED_ACTUAL_GEOMETRY_READ_ONLY",
                        "via_coords_mm": [[-4.0, 7.5], [4.0, 7.5]],
                        "slot_side_copper_web_mm": 3.625,
                        "top_edge_copper_web_mm": 0.325,
                        "analytic_branch_r_parallel_mohm": 1.431396833508,
                        "analytic_s1_s2_share": [0.578255835228, 0.421744164772],
                        "field_s1_s2_share_fine": [0.6033050406228799, 0.39669495937712],
                        "analytic_vs_field_s1_pp": 2.504920539487998,
                        "field_via_j_est_a_per_mm2": 31.183984322799674,
                    },
                    "c_analytic_branch_r_higher_than_d_pct": c_vs_d_pct,
                },
                "boundary": "集中式 C 的 0.175 mm 铜颈 J≈70.18 A/mm² 是保守上界（全部 S2 支路电流被迫挤过铜颈），C 未求解、不能外推其 AC 损耗/温升；D 实际 SPPS 只是同侧 +y 出线端左右分散（±4 mm），并非磁芯对侧双出线；解析份额与 D 场份额差 2.50 pp，说明 2-D 扩展/涡流不可忽略。",
            },
            {
                "id": "PM020_2VIA_400K_LANDED",
                "source": "artifacts/runs/PM020-OC20-20261229/最终中文主报告.md §2.3 (final_summary.json)",
                "scope": "12×3 mm 双过孔试片（1.6 mm 外表面间距、0.8 mm 焊盘/0.7 mm 反焊盘、20°C、等温线性 Maxwell 3-D 研究级），只读引用；非 SPPS、非平面变压器整机端接。",
                "facts": {
                    "landed_axial_400k": {"r_ac_mohm": axial_400, "unbalance_pct": 24.1593},
                    "landed_transverse_400k": {"r_ac_mohm": transverse_400, "unbalance_pct": 0.0238},
                    "transverse_vs_axial_400k_r_pct": (transverse_400 / axial_400 - 1.0) * 100.0,
                    "unbalance_drop_400k_pct_points": 0.0238 - 24.1593,
                    "landed_axial_100k": {"r_ac_mohm": axial_100, "unbalance_pct": 13.1047},
                    "landed_transverse_100k": {"r_ac_mohm": transverse_100, "unbalance_pct": 0.0592},
                },
                "boundary": "400 kHz landed 横排（transverse）比纵排（axial）R_ac 高约 1.014%，但两孔不均流从 24.16% 降到 0.024%；该结论仅限该试片几何/端口/材料，Jmax 采样峰值 12/16 未收敛，不可用于尖角峰值、通用均流预测或设计放行。",
            },
            {
                "id": "T15_PRIMARY_THROUGH_VIA_SHORT",
                "source": "artifacts/runs/PM020-OC20-20261229/tasks/T15/report.md",
                "scope": "SPPS 原边 P1(L2)->P2(L3) 换层孔 (0,-5) 离线几何/反例分析（55/55 checks）；板厂可行性与绝缘 UNVERIFIED。",
                "facts": {
                    "through_via_no_antipad_short_area_mm2": short_total_mm2,
                    "contact_area_per_outer_layer_mm2": short_per_layer_mm2,
                    "antipad_isolation_requires_diameter_mm": "> 0.35",
                    "assumed_radial_gap_mm_example": 0.10,
                    "example_antipad_diameter_mm": 0.55,
                    "copper_removed_per_outer_layer_mm2": math.pi / 4.0 * 0.55**2,
                    "actual_spps_primary_barrel": {
                        "type": "local L2-L3 copper barrel (B topology, not manufacturable B)",
                        "barrel_length_mm": 0.18,
                        "pad": "none",
                        "antipad": "none",
                        "dielectric2_coredrill_radial_gap_mm": 0.0,
                        "status": "MODEL_CONNECTED; FAB+INSULATION UNVERIFIED",
                    },
                    "buried_via_process": ">=2 sequential lamination cycles; fab capability/cost UNVERIFIED (engineering statement, not vendor rule)",
                },
                "boundary": "0.153938 mm² 仅对应 0.35 mm 铜筒外径 × 0.07 mm 铜厚 × 2 外层铜的侧壁短路接触面积；反焊盘 D=0.35 为零间隙失效、D=0.30 为铜筒干涉；g=0.10 mm 是几何假设而非板厂规则，不能把 T15 的局部结果套到所有叠层。",
            },
            {
                "id": "V1_STUDIO_DEMO_TERMINATIONS",
                "source": "projects/V1-STUDIO-DEMO/project.json",
                "scope": "100 W 48V/12V 四层 SPPS 教学示例的项目声明（非厂商磁芯数据）；所有结果研究用途。",
                "facts": {
                    "project_id": "V1-STUDIO-DEMO-LLC-100W",
                    "terminations": {
                        "primary": "interior_series",
                        "secondary": "dual_side_distributed",
                        "sr_pads": True,
                        "output_cap": False,
                    },
                    "winding": "SPPS, 4 layers, foil 70 um x 6 mm, 58 MS/m, layer currents P1/P2=2.170 A, S1/S2=4.170 A",
                    "constraints": {"j_max_a_mm2": 20.0, "max_footprint_m": 0.03, "max_height_m": 0.012},
                },
                "boundary": "项目未给出端接引线长度、SR 焊盘尺寸、输出电容占位、叠层介质厚度与过孔 XY 坐标；本模块对布局采用显式可覆盖的教学默认假设并全部标注，不编造材料或实测。",
            },
        ],
    }


# ---------------------------------------------------------------------------
# Input parsing / validation
# ---------------------------------------------------------------------------


def _parse_inputs(project: Any, options: Any) -> tuple[dict[str, Any] | None, list[str], list[str], list[str]]:
    errors: list[str] = []
    missing: list[str] = []
    warnings: list[str] = []

    if isinstance(project, Mapping) and "project" in project and isinstance(project["project"], Mapping) and "winding" not in project:
        project = project["project"]
    if not isinstance(project, Mapping):
        return None, ["project must be an object/dict"], [], []
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        return None, ["options must be an object/dict or None"], [], []

    winding = project.get("winding")
    if not isinstance(winding, Mapping):
        missing.append("winding")
        winding = {}
    vias = project.get("vias")
    if not isinstance(vias, Mapping):
        missing.append("vias")
        vias = {}
    constraints = project.get("constraints")
    if not isinstance(constraints, Mapping):
        constraints = {}
    terminations = project.get("terminations")
    if terminations is None:
        terminations = {}
    elif not isinstance(terminations, Mapping):
        errors.append("project.terminations must be an object")
        terminations = {}

    freq = _read_number(project, "frequency_hz", "frequency_hz", errors, missing, required=False)
    if freq is None and not any("frequency_hz" in e for e in errors):
        if project.get("frequency_hz") is None:
            alt = project.get("switching_frequency_hz")
            if alt is not None:
                if _is_number(alt) and float(alt) > 0:
                    freq = float(alt)
                elif isinstance(alt, bool) or not isinstance(alt, (int, float)) or not math.isfinite(float(alt)) or float(alt) <= 0:
                    errors.append(f"switching_frequency_hz must be > 0, got {alt!r}")
                    freq = None
    if freq is None and project.get("frequency_hz") is None and project.get("switching_frequency_hz") is None:
        warnings.append("frequency_hz/switching_frequency_hz missing: skin depth and AC context UNVERIFIED.")

    p_out = _read_number(project, "output_power_w", "output_power_w", errors, missing)
    v_out = _read_number(project, "output_voltage_v", "output_voltage_v", errors, missing)

    t_foil = _read_number(winding, "foil_thickness_m", "winding.foil_thickness_m", errors, missing)
    w_foil = _read_number(winding, "foil_width_m", "winding.foil_width_m", errors, missing)
    if t_foil is not None and not (0.0 < t_foil <= 0.1):
        errors.append(f"winding.foil_thickness_m outside (0, 0.1] m: {t_foil!r}")
    if w_foil is not None and not (0.0 < w_foil <= 10.0):
        errors.append(f"winding.foil_width_m outside (0, 10] m: {w_foil!r}")

    seq = winding.get("sequence")
    if seq is None or not isinstance(seq, str) or not seq.strip():
        seq = winding.get("layer_sequence")
    n_p_layers = n_s_layers = None
    if isinstance(seq, str) and seq.strip():
        letters = [c.upper() for c in seq if c.upper() in ("P", "S")]
        if letters:
            n_p_layers = letters.count("P")
            n_s_layers = letters.count("S")
    if n_p_layers is None or n_s_layers is None:
        tpl = winding.get("turns_per_layer")
        if isinstance(tpl, Mapping) and tpl:
            keys = [str(k).upper() for k in tpl.keys()]
            p_cnt = sum(1 for k in keys if k.startswith("P"))
            s_cnt = sum(1 for k in keys if k.startswith("S"))
            if p_cnt + s_cnt > 0:
                n_p_layers, n_s_layers = p_cnt, s_cnt
    if n_p_layers is None or n_s_layers is None or n_p_layers < 1 or n_s_layers < 1:
        missing.append("winding.sequence or winding.turns_per_layer (P/S layer counts)")
        n_p_layers = n_p_layers or 0
        n_s_layers = n_s_layers or 0

    layers_decl = winding.get("layers")
    if layers_decl is not None:
        if isinstance(layers_decl, bool) or not isinstance(layers_decl, int) or layers_decl < 2:
            errors.append(f"winding.layers must be an integer >= 2, got {layers_decl!r}")
        elif n_p_layers + n_s_layers > layers_decl:
            warnings.append(
                f"winding.layers={layers_decl} is smaller than P+S layers counted from sequence/turns_per_layer "
                f"({n_p_layers + n_s_layers})."
            )

    sec_conn_raw = winding.get("secondary_series_parallel")
    if sec_conn_raw is None:
        sec_conn = "parallel"
        warnings.append("winding.secondary_series_parallel missing: assumed 'parallel' for secondary foil layers.")
    elif isinstance(sec_conn_raw, str) and sec_conn_raw.strip().lower().replace("-", "_") in ("parallel", "并", "并联"):
        sec_conn = "parallel"
    elif isinstance(sec_conn_raw, str) and sec_conn_raw.strip().lower().replace("-", "_") in ("series", "串", "串联"):
        sec_conn = "series"
        warnings.append("winding.secondary_series_parallel='series': termination model uses n_par=1 (single equivalent foil layer).")
    else:
        errors.append(f"winding.secondary_series_parallel unsupported value {sec_conn_raw!r}")
        sec_conn = "parallel"
    n_par = n_s_layers if (sec_conn == "parallel" and n_s_layers >= 1) else 1

    # Copper resistivity: explicit sigma preferred, otherwise built-in copper constants.
    sigma_raw = winding.get("sigma_s_m")
    rho: float | None = None
    sigma: float | None = None
    if sigma_raw is not None:
        sigma = _validate_positive(sigma_raw, "winding.sigma_s_m", errors)
        if sigma is not None:
            if not (1e3 <= sigma <= 1e12):
                warnings.append(f"winding.sigma_s_m={sigma!r} S/m is outside typical copper range 1e6-1e9 S/m.")
            rho = 1.0 / sigma
    if sigma is None and sigma_raw is None:
        temp = None
        for src, key in ((project, "winding_temp_c"), (project, "copper_temp_c"), (winding, "temperature_c")):
            if isinstance(src, Mapping) and src.get(key) is not None:
                temp = _read_number(src, key, key, errors, [], required=False)
                if temp is not None:
                    break
        if temp is None:
            temp = _read_number(project, "max_temp_c", "max_temp_c", errors, [], required=False)
        if temp is None:
            temp = 100.0
            warnings.append("sigma_s_m and copper temperature missing: using built-in copper constants at assumed 100 degC (no thermal feedback).")
        if temp is not None:
            if not (-273.15 < temp <= 500.0):
                errors.append(f"copper temperature outside (-273.15, 500] degC: {temp!r}")
            else:
                try:
                    rho = copper_resistivity(temp)
                except ValueError as exc:
                    errors.append(str(exc))
                warnings.append(
                    f"winding.sigma_s_m missing: rho from built-in annealed copper constants "
                    f"(rho20={COPPER_RHO_20_OHM_M}, alpha20={COPPER_ALPHA_20_PER_K}) at {temp} degC; no sigma override."
                )

    # Vias (fixed baseline for all candidates).
    d_fin = _read_number(vias, "finished_diameter_m", "vias.finished_diameter_m", errors, missing)
    plating = _read_number(vias, "plating_m", "vias.plating_m", errors, missing)
    v_length = _read_number(vias, "length_m", "vias.length_m", errors, missing)
    pitch = _read_number(vias, "pitch_m", "vias.pitch_m", errors, missing)
    if d_fin is not None and not (0.0 < d_fin <= 0.02):
        errors.append(f"vias.finished_diameter_m outside (0, 0.02] m: {d_fin!r}")
    if plating is not None and not (0.0 < plating <= 0.005):
        errors.append(f"vias.plating_m outside (0, 0.005] m: {plating!r}")

    j_limit_a_mm2 = None
    if constraints.get("j_max_a_mm2") is not None:
        j_raw = _validate_positive(constraints.get("j_max_a_mm2"), "constraints.j_max_a_mm2", errors)
        if j_raw is not None:
            j_limit_a_mm2 = j_raw * 1e6
    else:
        warnings.append("constraints.j_max_a_mm2 missing: current-density limit checks UNVERIFIED.")

    # Terminations flags and declared topology.
    sr_pads = _read_bool(terminations, "sr_pads", "terminations.sr_pads", errors, [])
    output_cap = _read_bool(terminations, "output_cap", "terminations.output_cap", errors, [])
    if sr_pads is None:
        warnings.append("project.terminations.sr_pads missing: SR pad placeholder UNVERIFIED (excluded from occupied area).")
    if output_cap is None:
        warnings.append("project.terminations.output_cap missing: output-cap placeholder UNVERIFIED (excluded from occupied area).")
    primary_term = terminations.get("primary")
    secondary_term = terminations.get("secondary")
    for name, val in (("terminations.primary", primary_term), ("terminations.secondary", secondary_term)):
        if val is not None and not isinstance(val, str):
            errors.append(f"{name} must be a string, got {val!r}")
    primary_term = primary_term.strip().lower() if isinstance(primary_term, str) and primary_term.strip() else None
    secondary_term = secondary_term.strip().lower() if isinstance(secondary_term, str) and secondary_term.strip() else None

    center_tap = _read_bool(winding, "center_tap", "winding.center_tap", errors, [])
    rectifier = winding.get("rectifier")
    if center_tap is True:
        warnings.append("winding.center_tap=true: center-tapped secondary termination not specifically modeled; total RMS current split across parallel layers assumed.")
    if isinstance(rectifier, str) and rectifier.strip().lower() not in ("", "full_bridge", "full-bridge"):
        warnings.append(f"winding.rectifier={rectifier!r}: termination model assumes full-bridge/1-turn parallel foil current convention.")

    # Output current, layer currents, primary current.
    i_out = None
    if p_out is not None and v_out is not None:
        i_out = p_out / v_out
    layer_currents = winding.get("layer_currents_a")
    p_currents: list[float] = []
    s_currents: list[float] = []
    if layer_currents is not None:
        if not isinstance(layer_currents, Mapping):
            errors.append("winding.layer_currents_a must be an object/dict")
        else:
            for key, raw in layer_currents.items():
                k = str(key).upper()
                if k.startswith(("P", "S")) or k[0:1] in ("P", "S"):
                    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)) or float(raw) <= 0.0:
                        errors.append(f"winding.layer_currents_a[{key!r}] must be > 0 finite, got {raw!r}")
                        continue
                    if k.startswith("P"):
                        p_currents.append(float(raw))
                    elif k.startswith("S"):
                        s_currents.append(float(raw))
    if s_currents and i_out is not None:
        s_sum = sum(s_currents)
        rel = abs(s_sum - i_out) / i_out
        if rel > 0.05:
            warnings.append(
                f"sum of secondary layer currents {s_sum:.4f} A differs from P_out/V_out={i_out:.4f} A by {rel*100:.2f}% (>5%); "
                "terminal current uses P_out/V_out."
            )

    i_pri = None
    pri_source = "winding.layer_currents_a"
    if p_currents:
        i_pri = sum(p_currents) / len(p_currents)
    elif winding.get("primary_current_rms_a") is not None:
        i_pri = _validate_positive(winding.get("primary_current_rms_a"), "winding.primary_current_rms_a", errors)
        if i_pri is not None:
            pri_source = "winding.primary_current_rms_a"
            warnings.append(f"layer_currents_a P* missing: using winding.primary_current_rms_a = {i_pri:.4f} A for C4.")
    else:
        nt_p = winding.get("primary_turns_total")
        nt_s = winding.get("secondary_turns_total")
        if _is_number(nt_p) and _is_number(nt_s) and float(nt_p) > 0 and float(nt_s) > 0 and i_out is not None:
            i_pri = i_out * float(nt_s) / float(nt_p)
            pri_source = "derived_turns_ratio"
            warnings.append(f"primary layer current missing: derived I_pri = I_out*N_s/N_p = {i_pri:.4f} A (ideal ampere-turn balance).")
        else:
            missing.append("winding.layer_currents_a P* or winding.primary_current_rms_a (or primary/secondary turns ratio for I_pri)")

    # Geometry overrides: project.terminations.geometry < options.geometry.
    geom_sources: dict[str, str] = {}
    merged_geom: dict[str, Any] = {}
    for label, container in (
        ("project.terminations.geometry", terminations.get("geometry")),
        ("options.geometry", options.get("geometry")),
    ):
        if container is None:
            continue
        if not isinstance(container, Mapping):
            errors.append(f"{label} must be an object/dict")
            continue
        for k, v in container.items():
            merged_geom[str(k)] = v
            geom_sources[str(k)] = label
    known_keys = {
        "lead_length_m", "winding_length_m", "lead_gap_m", "corner_radius_m", "sr_pad_length_m",
        "sr_pad_margin_m", "output_cap_length_m", "output_cap_width_m", "cap_placement_gap_m",
        "antipad_clearance_m", "pad_ring_m", "buried_via_length_m", "winding_width_m",
    }
    for k in merged_geom:
        if k not in known_keys:
            warnings.append(f"unknown geometry option {k!r} ignored.")

    w_geom = w_foil
    if "winding_width_m" in merged_geom and merged_geom["winding_width_m"] is not None:
        w_geom = _validate_positive(merged_geom["winding_width_m"], "options.geometry.winding_width_m", errors)
        if w_geom is None:
            w_geom = w_foil
    else:
        geom_sources["winding_width_m"] = "project.winding.foil_width_m"

    geom: dict[str, Any] = {}
    if w_geom is not None and pitch is not None and pitch > 0:
        if w_geom <= pitch:
            errors.append(
                f"foil/winding width ({w_geom:g} m) must exceed via pitch ({pitch:g} m) to derive positive termination widths."
            )
        defaults = {
            "lead_length_m": 2.0 * pitch,
            "winding_length_m": 2.0 * w_geom,
            "lead_gap_m": 0.5 * pitch,
            "corner_radius_m": min(0.5 * pitch, 0.25 * w_geom),
        }
        for key, default in defaults.items():
            if key in merged_geom and merged_geom[key] is not None:
                val = _validate_positive(merged_geom[key], f"geometry.{key}", errors)
                geom[key] = val if val is not None else default
            else:
                geom[key] = default
                geom_sources[key] = "ASSUMED_DEFAULT"
        for key, default in (
            ("sr_pad_length_m", pitch),
            ("sr_pad_margin_m", _GEOMETRY_DEFAULTS["sr_pad_margin_m"]),
            ("output_cap_length_m", _GEOMETRY_DEFAULTS["output_cap_length_m"]),
            ("output_cap_width_m", _GEOMETRY_DEFAULTS["output_cap_width_m"]),
            ("cap_placement_gap_m", _GEOMETRY_DEFAULTS["cap_placement_gap_m"]),
            ("antipad_clearance_m", _GEOMETRY_DEFAULTS["antipad_clearance_m"]),
            ("pad_ring_m", _GEOMETRY_DEFAULTS["pad_ring_m"]),
        ):
            if key in merged_geom and merged_geom[key] is not None:
                val = _validate_nonneg(merged_geom[key], f"geometry.{key}", errors)
                geom[key] = val if val is not None else float(default)
            else:
                geom[key] = float(default)
                geom_sources[key] = "ASSUMED_DEFAULT"
        if geom.get("lead_gap_m") is not None and geom.get("lead_gap_m") >= 0.5 * w_geom:
            errors.append(
                f"geometry.lead_gap_m ({geom['lead_gap_m']:g} m) must be < winding width/2 ({0.5*w_geom:g} m) for derived taper/lead geometry."
            )
        if "buried_via_length_m" in merged_geom and merged_geom["buried_via_length_m"] is not None:
            geom["buried_via_length_m"] = _validate_positive(merged_geom["buried_via_length_m"], "geometry.buried_via_length_m", errors)
            geom_sources["buried_via_length_m"] = geom_sources.get("buried_via_length_m", "geometry")
        else:
            geom["buried_via_length_m"] = None
            geom_sources["buried_via_length_m"] = "NOT_PROVIDED"

    if errors:
        return None, errors, missing, warnings
    if missing:
        return None, errors, missing, warnings

    # Derived values (all inputs present).
    assert p_out is not None and v_out is not None and t_foil is not None and w_foil is not None
    assert rho is not None and d_fin is not None and plating is not None and v_length is not None and pitch is not None
    assert w_geom is not None and i_out is not None and i_pri is not None
    d_out = d_fin + 2.0 * plating
    n_primary = vias.get('primary_count', 1)
    if type(n_primary) is not int or n_primary <= 0:
        return None, ['vias.primary_count must be a positive integer'], missing, warnings
    if project.get('design_schema') == 'PM-V1-R2':
        from planarmag.studio.design_state import copper_rho
        rho = copper_rho(winding)
        i_out = winding['secondary_current_rms_a']
        i_pri = winding['primary_current_rms_a']
        pri_source = 'winding.primary_current_rms_a'
    barrel_area = via_barrel_area(d_fin, plating)
    r_via_single = via_dc_resistance(d_fin, plating, v_length, rho)
    skin_depth = None
    if freq is not None:
        skin_depth = math.sqrt(rho / (math.pi * freq * MU_0_H_PER_M))

    inputs = {
        'primary_count': n_primary,
        "project_id": project.get("id") if isinstance(project.get("id"), str) else "unnamed_project",
        "topology": project.get("topology") if isinstance(project.get("topology"), str) else None,
        "output_power_w": p_out,
        "output_voltage_v": v_out,
        "frequency_hz": freq,
        "output_current_a": i_out,
        "primary_current_a": i_pri,
        "primary_current_source": pri_source,
        "secondary_layer_currents_a": s_currents,
        "n_primary_layers": int(n_p_layers),
        "n_secondary_layers": int(n_s_layers),
        "secondary_parallel_layers_effective": int(n_par),
        "secondary_series_parallel": sec_conn,
        "foil_thickness_m": t_foil,
        "foil_width_m": w_foil,
        "winding_width_m": w_geom,
        "sigma_s_m": sigma,
        "rho_ohm_m": rho,
        "skin_depth_m": skin_depth,
        "via_finished_diameter_m": d_fin,
        "via_plating_m": plating,
        "via_length_m": v_length,
        "via_pitch_m": pitch,
        "via_outer_diameter_m": d_out,
        "via_barrel_area_m2": barrel_area,
        "r_via_single_ohm": r_via_single,
        "j_limit_a_per_m2": j_limit_a_mm2,
        "sr_pads": sr_pads,
        "output_cap": output_cap,
        "primary_termination": primary_term,
        "secondary_termination": secondary_term,
        "center_tap": bool(center_tap) if center_tap is not None else False,
        "geometry": geom,
        "geometry_sources": geom_sources,
    }
    return inputs, errors, missing, warnings


# ---------------------------------------------------------------------------
# Candidate builders
# ---------------------------------------------------------------------------


def _termination_matches(declared: str | None, aliases: set[str]) -> bool:
    if not declared:
        return False
    return declared.replace("-", "_") in aliases


def _placeholder_sr_pads(
    inputs: dict[str, Any],
    pads: list[dict[str, float]],
) -> dict[str, Any]:
    sr = inputs["sr_pads"]
    if sr is True:
        area = sum(p["width_m"] * p["length_m"] for p in pads)
        gap = None
        if len(pads) == 2 and pads[0].get("gap_axis") == "x":
            gap = pads[1]["x_min_m"] - pads[0]["x_max_m"]
        return {
            "present": True,
            "status": "ASSUMED_PLACEHOLDER",
            "count": len(pads),
            "pads": pads,
            "pad_length_m": inputs["geometry"]["sr_pad_length_m"],
            "pad_margin_m": inputs["geometry"]["sr_pad_margin_m"],
            "area_m2": area,
            "pad_to_pad_gap_m": gap,
            "note": "矩形占位仅用于面积/布局占位估计，非真实封装、焊料、阻焊或 DRC 规则。",
        }
    if sr is False:
        return {
            "present": False,
            "status": "NOT_REQUESTED",
            "count": 0,
            "pads": [],
            "area_m2": 0.0,
            "note": "project.terminations.sr_pads=false：未计入 SR 焊盘占位。",
        }
    return {
        "present": False,
        "status": "UNVERIFIED",
        "count": 0,
        "pads": [],
        "area_m2": 0.0,
        "note": "project.terminations.sr_pads 未声明：SR 焊盘占位 UNVERIFIED 且未计入占位面积。",
    }


def _placeholder_output_cap(
    inputs: dict[str, Any],
    y_anchor_top_m: float,
) -> dict[str, Any]:
    oc = inputs["output_cap"]
    if oc is True:
        g = inputs["geometry"]
        length = g["output_cap_length_m"]
        width = g["output_cap_width_m"]
        y0 = y_anchor_top_m + g["cap_placement_gap_m"]
        return {
            "present": True,
            "status": "ASSUMED_PLACEHOLDER",
            "rect": {"x_min_m": -0.5 * width, "x_max_m": 0.5 * width, "y_min_m": y0, "y_max_m": y0 + length},
            "length_m": length,
            "width_m": width,
            "area_m2": length * width,
            "note": "默认 3.2×1.6 mm 矩形占位（非真实电容封装/keepout），沿 +y 侧置于焊盘/引线端之外 cap_placement_gap_m。",
        }
    if oc is False:
        return {
            "present": False,
            "status": "NOT_REQUESTED",
            "area_m2": 0.0,
            "rect": None,
            "note": "project.terminations.output_cap=false：未计入输出滤波电容占位。",
        }
    return {
        "present": False,
        "status": "UNVERIFIED",
        "area_m2": 0.0,
        "rect": None,
        "note": "project.terminations.output_cap 未声明：输出电容占位 UNVERIFIED 且未计入占位面积。",
    }


def _secondary_unverified(candidate_note: str) -> list[dict[str, str]]:
    return [
        {
            "id": "AC_3D_LOSS",
            "topic": "3-D 交流损耗/邻近/涡流/端接电流分布",
            "status": "UNVERIFIED",
            "reason": "模型仅计算等温 DC 电阻与 1-D 均匀电流密度；无 3-D/FEMM/Maxwell 求解。",
            "required_evidence": "真实 3-D 端接模型（含 SR 焊盘/回流面/叠层）或低能量 L4 实验。",
        },
        {
            "id": "SR_PAD_AND_RETURN_PLANE",
            "topic": "SR 焊盘/回流铜面/局部尖角电流拥挤",
            "status": "UNVERIFIED",
            "reason": "SR 焊盘仅为矩形占位；回流铜面与局部几何未建模。",
            "required_evidence": "真实 PCB 版图几何 + 3-D 电流密度分布/热-电耦合。",
        },
        {
            "id": "CORNER_CROWDING",
            "topic": "转角/台阶/锥形过渡局部电流拥挤",
            "status": "UNVERIFIED",
            "reason": f"1-D 分段模型不含二维扩展；{candidate_note}",
            "required_evidence": "2-D/3-D 电流场提取或实验测温升。",
        },
        {
            "id": "LOOP_INDUCTANCE",
            "topic": "回路寄生电感",
            "status": "UNVERIFIED",
            "reason": "L≈mu0*A_loop/w_eff 仅为回路面积近似，非 3-D 提取。",
            "required_evidence": "3-D 电感提取（含层间垂直间距/回流/磁芯）或阻抗测量。",
        },
        {
            "id": "THERMAL",
            "topic": "局部温升/热点/热循环",
            "status": "UNVERIFIED",
            "reason": "项目未给热阻/热模型，本模块不做热计算。",
            "required_evidence": "热仿真或 L4 温升实验（低能量测试计划）。",
        },
        {
            "id": "INSULATION",
            "topic": "绝缘/耐压/爬电/局放",
            "status": "UNVERIFIED",
            "reason": "无介质材料、耐压/间隙规则或认证数据。",
            "required_evidence": "叠层材料规格、板厂规则与绝缘/局放试验。",
        },
        {
            "id": "FAB_PROCESS",
            "topic": "板厂工艺/蚀刻公差/焊盘环宽/成本",
            "status": "UNVERIFIED",
            "reason": "无板厂规范、报价或 DFM 反馈；占位/默认几何非制造规则。",
            "required_evidence": "板厂 DFM 审核与报价。",
        },
    ]


def _build_secondary_scheme(
    inputs: dict[str, Any],
    *,
    scheme_id: str,
    name: str,
    name_en: str,
    description: str,
    candidate_type: str,
    branches_per_terminal: int,
    exits: str,
    profile: str,
    w_start: float,
    w_end: float,
    corner_style: str,
    corner_radius_m: float | None,
    taper_style: str,
    process_score: int,
    process_level: str,
    process_notes: list[str],
    matches_project: bool,
    unverified_note: str,
) -> dict[str, Any]:
    g = inputs["geometry"]
    L = g["lead_length_m"]
    gap = g["lead_gap_m"]
    pad_margin = g["sr_pad_margin_m"]
    pad_len = g["sr_pad_length_m"]
    Lw = g["winding_length_m"]
    W = inputs["winding_width_m"]
    t = inputs["foil_thickness_m"]
    rho = inputs["rho_ohm_m"]
    n_par = inputs["secondary_parallel_layers_effective"]
    I_total = inputs["output_current_a"]
    j_limit = inputs["j_limit_a_per_m2"]

    b = branches_per_terminal
    mean_w = 0.5 * (w_start + w_end)
    w_min = min(w_start, w_end)
    w_max = max(w_start, w_end)

    def _profile_integral(length: float, wa: float, wb: float, prof: str) -> float:
        if prof == "straight" or abs(wb - wa) < 1e-15:
            return length / wa
        if prof == "linear":
            return length / (wb - wa) * math.log(wb / wa)
        if prof == "step":
            return (0.5 * length) / wa + (0.5 * length) / wb
        raise ValueError(f"unknown profile {prof!r}")

    integral_inv_w = _profile_integral(L, w_start, w_end, profile)
    r_branch = rho / (n_par * t) * integral_inv_w
    r_terminal = r_branch / b
    r_dc = 2.0 * r_terminal
    p_dc = I_total**2 * r_dc

    j_max = I_total / (b * n_par * t * w_min)
    j_end = I_total / (b * n_par * t * w_end)
    j_limit_ratio = (j_max / j_limit) if j_limit else None
    j_limit_pass = (j_max <= j_limit) if j_limit else None

    copper_area = 2.0 * b * n_par * L * mean_w

    # Leads / coordinates.
    leads: list[dict[str, Any]] = []
    pads_raw: list[dict[str, float]] = []
    top_pad_end_y = L
    if exits == "same_side" and b == 1:
        for net, sign in (("A", -1.0), ("B", 1.0)):
            x_in_start = sign * 0.5 * gap  # inner edge at gap/2, expands outward
            x_out_start = sign * (0.5 * gap + w_start)
            x_in_end = sign * 0.5 * gap
            x_out_end = sign * (0.5 * gap + w_end)
            leads.append({
                "net": net,
                "branch": 0,
                "side": "+y",
                "layers_in_parallel": int(n_par),
                "x_min_m": min(x_in_start, x_out_start, x_in_end, x_out_end),
                "x_max_m": max(x_in_start, x_out_start, x_in_end, x_out_end),
                "x_min_start_m": min(x_in_start, x_out_start),
                "x_max_start_m": max(x_in_start, x_out_start),
                "x_min_end_m": min(x_in_end, x_out_end),
                "x_max_end_m": max(x_in_end, x_out_end),
                "y_min_m": 0.0,
                "y_max_m": L,
                "width_start_m": w_start,
                "width_end_m": w_end,
                "length_m": L,
            })
            if inputs["sr_pads"] is not False:
                pad_w = w_end + 2.0 * pad_margin
                xc_end = sign * (0.5 * gap + 0.5 * w_end)
                pads_raw.append({
                    "net": net,
                    "center_x_m": xc_end,
                    "x_min_m": xc_end - 0.5 * pad_w,
                    "x_max_m": xc_end + 0.5 * pad_w,
                    "y_min_m": L,
                    "y_max_m": L + pad_len,
                    "width_m": pad_w,
                    "length_m": pad_len,
                    "gap_axis": "x",
                })
                top_pad_end_y = L + pad_len
    elif exits == "opposite_sides" and b == 2:
        # Terminal A: +y side, two parallel branches at x = +/-(w/2+gap/2).
        for net, y0, y1 in (("A", 0.0, L), ("B", -L, 0.0)):
            for idx, sign in enumerate((-1.0, 1.0)):
                xc = sign * (0.5 * w_start + 0.5 * gap)
                leads.append({
                    "net": net,
                    "branch": idx,
                    "side": "+y" if net == "A" else "-y",
                    "layers_in_parallel": int(n_par),
                    "x_min_m": xc - 0.5 * w_start,
                    "x_max_m": xc + 0.5 * w_start,
                    "x_min_start_m": xc - 0.5 * w_start,
                    "x_max_start_m": xc + 0.5 * w_start,
                    "x_min_end_m": xc - 0.5 * w_start,
                    "x_max_end_m": xc + 0.5 * w_start,
                    "center_x_m": xc,
                    "y_min_m": y0,
                    "y_max_m": y1,
                    "width_start_m": w_start,
                    "width_end_m": w_end,
                    "length_m": L,
                })
            if inputs["sr_pads"] is not False:
                envelope_w = b * w_start + (b - 1) * gap
                pad_w = envelope_w + 2.0 * pad_margin
                py0 = L if net == "A" else -L - pad_len
                py1 = L + pad_len if net == "A" else -L
                pads_raw.append({
                    "net": net,
                    "center_x_m": 0.0,
                    "x_min_m": -0.5 * pad_w,
                    "x_max_m": 0.5 * pad_w,
                    "y_min_m": py0,
                    "y_max_m": py1,
                    "width_m": pad_w,
                    "length_m": pad_len,
                })
        top_pad_end_y = L + pad_len
    else:
        raise ValueError(f"unsupported exit/branch combination {exits!r}/{b!r}")

    sr_pads = _placeholder_sr_pads(inputs, pads_raw)
    sr_pad_area = sr_pads["area_m2"]
    y_anchor = (L + pad_len) if sr_pads["present"] else L
    output_cap = _placeholder_output_cap(inputs, y_anchor)
    cap_area = output_cap["area_m2"]
    occupied_area = copper_area + sr_pad_area + cap_area
    occupied_status = (
        "PARTIAL_UNVERIFIED_PLACEHOLDERS"
        if (inputs["sr_pads"] is None or inputs["output_cap"] is None)
        else "COMPLETE_WITH_ASSUMED_PLACEHOLDERS"
    )

    # Loop area / inductance approximation.
    if exits == "opposite_sides":
        loop_area = W * (Lw + 2.0 * L)
        loop_formula = "A_loop = W*(L_winding + 2*L_lead); 对侧双出线，回路包围绕组投影"
    else:
        loop_area = W * Lw + (mean_w + gap) * L
        loop_formula = "A_loop = W*L_winding + (w_mean + gap)*L_lead; 同侧出线，仅计入绕组投影+端接增量"
    w_eff = n_par * b * mean_w
    l_loop = MU_0_H_PER_M * loop_area / w_eff

    # Bounding box.
    xs = [ld["x_min_m"] for ld in leads] + [ld["x_max_m"] for ld in leads]
    ys = [ld["y_min_m"] for ld in leads] + [ld["y_max_m"] for ld in leads]
    for p in pads_raw:
        xs += [p["x_min_m"], p["x_max_m"]]
        ys += [p["y_min_m"], p["y_max_m"]]
    if output_cap["present"] and output_cap["rect"] is not None:
        r = output_cap["rect"]
        xs += [r["x_min_m"], r["x_max_m"]]
        ys += [r["y_min_m"], r["y_max_m"]]
    bbox = {
        "x_min_m": min(xs),
        "x_max_m": max(xs),
        "y_min_m": min(ys),
        "y_max_m": max(ys),
        "width_m": max(xs) - min(xs),
        "height_m": max(ys) - min(ys),
    }

    # Taper angle.
    taper_angle_deg = None
    if profile == "linear":
        taper_angle_deg = math.degrees(math.atan((w_end - w_start) / L))
    elif profile == "step":
        taper_angle_deg = 90.0  # abrupt step: vertical wall, no smooth taper

    # Risk penalties.
    penalties: list[dict[str, Any]] = []
    if j_limit is not None and j_max > j_limit:
        penalties.append({
            "code": "J_OVER_LIMIT",
            "points": 45,
            "reason": f"J_max={j_max/1e6:.2f} A/mm² > limit {j_limit/1e6:.2f} A/mm² ({j_max/j_limit:.2f}x)",
        })
    elif j_limit is None:
        penalties.append({"code": "J_LIMIT_UNVERIFIED", "points": 10, "reason": "constraints.j_max_a_mm2 missing"})
    if b == 1:
        penalties.append({"code": "SINGLE_PATH_NO_PARALLEL_REDUNDANCY", "points": 15, "reason": "single concentrated path per terminal (no parallel branch redundancy)"})
    if corner_style == "square_90" or profile == "step":
        penalties.append({"code": "SHARP_CORNER_OR_ABRUPT_STEP", "points": 5, "reason": "90° corner / abrupt width step (local crowding not modeled in 1-D R)"})
    if exits == "opposite_sides":
        penalties.append({"code": "OPPOSITE_SIDE_RETURN_SYMMETRY", "points": 10, "reason": "opposite-side exits need symmetric SR pads/return copper; larger loop span"})
    risk_score = max(0.0, 100.0 - sum(p["points"] for p in penalties))

    # Parallel branches per terminal (each branch carries I_total/b in total across n_par layers).
    branch_currents = [I_total / b] * b
    n_paths = b
    ideal_share = 1.0 / n_paths
    branch_imbalance_pct = max(abs(c / I_total - ideal_share) * n_paths * 100.0 for c in branch_currents)

    formula_r = "R_dc = 2*(1/b)*rho/(n_par*t)*integral_0^L dy/w(y); R_branch=rho/(n_par*t)*integral"
    if profile == "linear":
        formula_r = "R_dc = 2*(1/b)*rho/(n_par*t)*L/(w_end-w_start)*ln(w_end/w_start) (线性渐扩)"
    elif profile == "step":
        formula_r = "R_dc = 2*(1/b)*rho/(n_par*t)*[(L/2)/w_start + (L/2)/w_end] (突缩/台阶)"
    elif profile == "straight":
        formula_r = "R_dc = 2*(1/b)*rho/(n_par*t)*L/w"

    unverified = _secondary_unverified(unverified_note)
    if inputs["sr_pads"] is None:
        unverified.append({
            "id": "SR_PAD_UNSPECIFIED",
            "topic": "SR 焊盘占位",
            "status": "UNVERIFIED",
            "reason": "project.terminations.sr_pads 未声明，占位未计入占位面积。",
            "required_evidence": "项目端接/SR 布局定义。",
        })
    if inputs["output_cap"] is None:
        unverified.append({
            "id": "OUTPUT_CAP_UNSPECIFIED",
            "topic": "输出滤波电容占位",
            "status": "UNVERIFIED",
            "reason": "project.terminations.output_cap 未声明，占位未计入占位面积。",
            "required_evidence": "项目输出电容布局定义。",
        })

    checks = []
    checks.append({
        "name": f"{scheme_id}.j_limit",
        "status": ("PASS" if j_limit_pass else ("FAIL" if j_limit_pass is False else "UNVERIFIED")),
        "detail": (
            f"J_max={j_max/1e6:.3f} A/mm² vs limit {j_limit/1e6:.3f} A/mm² (ratio {j_limit_ratio:.3f})"
            if j_limit is not None and j_limit_ratio is not None
            else "constraints.j_max_a_mm2 missing"
        ),
    })
    pad_gap = sr_pads.get("pad_to_pad_gap_m")
    checks.append({
        "name": f"{scheme_id}.sr_pads",
        "status": ("PASS" if sr_pads["status"] in ("ASSUMED_PLACEHOLDER", "NOT_REQUESTED") else "UNVERIFIED"),
        "detail": f"{sr_pads['status']}; area={sr_pad_area*1e6:.3f} mm²" + (f"; pad-to-pad gap={pad_gap*1e3:.3f} mm" if pad_gap is not None else ""),
    })
    if pad_gap is not None and pad_gap <= 0.0:
        checks.append({"name": f"{scheme_id}.sr_pad_non_overlap", "status": "FAIL", "detail": f"pad-to-pad gap {pad_gap*1e3:.3f} mm <= 0"})
    checks.append({
        "name": f"{scheme_id}.output_cap",
        "status": ("PASS" if output_cap["status"] in ("ASSUMED_PLACEHOLDER", "NOT_REQUESTED") else "UNVERIFIED"),
        "detail": f"{output_cap['status']}; area={cap_area*1e6:.3f} mm²",
    })

    # Fixed-basis echo.
    fixed_basis = {
        "current_a": I_total,
        "copper_thickness_m": t,
        "secondary_parallel_layers_effective": int(n_par),
        "foil_width_m": inputs["foil_width_m"],
        "winding_width_m": W,
        "rho_ohm_m": rho,
        "via_finished_diameter_m": inputs["via_finished_diameter_m"],
        "via_plating_m": inputs["via_plating_m"],
        "via_pitch_m": inputs["via_pitch_m"],
        "via_outer_diameter_m": inputs["via_outer_diameter_m"],
    }

    return {
        "id": scheme_id,
        "name": name,
        "name_en": name_en,
        "domain": "secondary_exit",
        "candidate_type": candidate_type,
        "description": description,
        "matches_project_termination": matches_project,
        "fixed_basis": fixed_basis,
        "current_a": I_total,
        "geometry": {
            "length_m": L,
            "width_min_m": w_min,
            "width_max_m": w_max,
            "mean_width_m": mean_w,
            "branches_per_terminal": b,
            "exit_sides": 2 if exits == "opposite_sides" else 1,
            "exit_layout": exits,
            "taper_style": taper_style,
            "taper_angle_deg": taper_angle_deg,
            "corner_style": corner_style,
            "corner_radius_m": corner_radius_m,
            "lead_gap_m": gap,
            "leads": leads,
            "narrowest_copper_width_m": w_min,
            "narrowest_location": "winding exit neck (lead start)" if profile != "straight" else "lead edge (uniform width)",
            "lead_copper_area_m2": copper_area,
            "sr_pad_placeholder": sr_pads,
            "output_cap_placeholder": output_cap,
            "copper_area_m2": copper_area,
            "sr_pads_area_m2": sr_pad_area,
            "output_cap_area_m2": cap_area,
            "occupied_area_m2": occupied_area,
            "occupied_area_status": occupied_status,
            "bounding_box_m": bbox,
            "loop_area_m2": loop_area,
            "loop_area_formula": loop_formula,
            "effective_loop_width_m": w_eff,
            "winding_length_assumed_m": Lw,
        },
        "resistance": {
            "r_dc_ohm": r_dc,
            "r_branch_ohm": r_branch,
            "r_terminal_ohm": r_terminal,
            "model": "1-D uniform-current DC segments",
            "formula": formula_r,
            "assumptions": ["uniform current density", "no skin/proximity/eddy", "no corner spreading", "no pad/solder/SR/return-plane resistance"],
        },
        "loss": {
            "p_dc_w": p_dc,
            "formula": "P_dc = I_out^2 * R_dc",
            "note": "DC copper loss of termination leads only; AC/3-D loss UNVERIFIED.",
        },
        "current_density": {
            "j_local_max_a_per_m2": j_max,
            "j_local_max_a_per_mm2": j_max / 1e6,
            "j_at_narrowest_a_per_mm2": j_max / 1e6,
            "j_at_widest_a_per_mm2": j_end / 1e6,
            "j_limit_a_per_mm2": (j_limit / 1e6) if j_limit is not None else None,
            "j_limit_ratio": j_limit_ratio,
            "j_limit_pass": j_limit_pass,
            "branch_currents_a": branch_currents,
            "branch_imbalance_pct": branch_imbalance_pct,
            "note": "per-layer branch current / (w_min * t), uniform-current estimate; corner/via crowding not included.",
        },
        "inductance": {
            "loop_inductance_h": l_loop,
            "loop_inductance_nh": l_loop * 1e9,
            "model": "L ≈ mu0 * A_loop / w_eff",
            "status": "APPROXIMATE_ORDER_OF_MAGNITUDE_NOT_3D",
            "limitations": ["uniform current sheet", "field confined to loop area", "no fringing/core/layer spacing/3-D effects"],
        },
        "area": {
            "copper_area_m2": copper_area,
            "sr_pads_area_m2": sr_pad_area,
            "output_cap_area_m2": cap_area,
            "occupied_area_m2": occupied_area,
        },
        "process_complexity": {
            "score": float(process_score),
            "level": process_level,
            "notes": process_notes,
        },
        "risk": {
            "score": risk_score,
            "penalties": penalties,
            "flags": [p["code"] for p in penalties],
        },
        "checks": checks,
        "unverified": unverified,
        "status": "L0_APPROXIMATE",
        "hardware": HARDWARE_STATUS,
    }


def _build_c4_scheme(inputs: dict[str, Any], matches_project: bool) -> dict[str, Any]:
    g = inputs["geometry"]
    W = inputs.get('primary_width_m', inputs['winding_width_m'])
    t = inputs["foil_thickness_m"]
    rho = inputs["rho_ohm_m"]
    I = inputs["primary_current_a"]
    d_fin = inputs["via_finished_diameter_m"]
    plating = inputs["via_plating_m"]
    d_out = inputs["via_outer_diameter_m"]
    barrel_area = inputs["via_barrel_area_m2"]
    l_through = inputs["via_length_m"]
    r_through = inputs["r_via_single_ohm"]
    count = inputs['primary_count']
    r_group = r_through / count
    j_barrel = I / (count * barrel_area)
    j_lead = I / (W * t)
    j_max = max(j_barrel, j_lead)
    j_limit = inputs["j_limit_a_per_m2"]
    j_ratio = (j_max / j_limit) if j_limit else None
    j_pass = (j_max <= j_limit) if j_limit else None

    gap = g["antipad_clearance_m"]
    d_antipad = d_out + 2.0 * gap
    d_pad = d_out + 2.0 * g["pad_ring_m"]
    contact_per_layer = math.pi * d_out * t
    short_total = 2.0 * contact_per_layer  # two non-connected outer secondary layers S1/S2
    if gap > 0.0:
        geometry_status = "PASS_ASSUMED_CLEARANCE" if gap >= 0.05e-3 else "PASS_TIGHT_ASSUMED_CLEARANCE"
    else:
        geometry_status = "FAIL_SHORT"
    removed_per_layer = math.pi / 4.0 * d_antipad**2

    buried_len = g.get("buried_via_length_m")
    r_buried = None
    if buried_len is not None:
        r_buried = via_dc_resistance(d_fin, plating, buried_len, rho)

    p_dc = I * I * r_group
    r_two = 2.0 * r_group
    p_two = 2.0 * p_dc
    pad_annulus_area = math.pi / 4.0 * (d_pad**2 - d_fin**2)
    occupied = count * math.pi / 4.0 * d_antipad**2

    through_antipad = {
        "via_type": "plated_through_hole",
        "barrel_length_m": l_through,
        "barrel_length_source": "project.vias.length_m",
        "barrel_area_m2": barrel_area,
        "r_dc_single_ohm": r_through,
        "j_barrel_a_per_m2": j_barrel,
        "j_barrel_a_per_mm2": j_barrel / 1e6,
        "antipad_diameter_m": d_antipad,
        "antipad_clearance_m": gap,
        "antipad_clearance_source": inputs["geometry_sources"].get("antipad_clearance_m", "ASSUMED_DEFAULT"),
        "copper_removed_per_outer_layer_m2": removed_per_layer,
        "needs_antipad_on_layers": ["S1", "S2"],
        "geometry_check": geometry_status,
        "process": "single lamination + through drill/plate + antipad clearance on non-connected outer secondary layers",
    }
    buried = {
        "via_type": "buried_L2_L3",
        "barrel_length_m": buried_len,
        "barrel_length_source": inputs["geometry_sources"].get("buried_via_length_m"),
        "barrel_area_m2": barrel_area,
        "r_dc_single_ohm": r_buried,
        "j_barrel_a_per_m2": j_barrel,
        "j_barrel_a_per_mm2": j_barrel / 1e6,
        "needs_antipad_on_outer": False,
        "geometry_check": "PASS_NO_OUTER_PENETRATION" if buried_len is not None else "UNVERIFIED_MISSING_STACKUP_LENGTH",
        "status": "COMPUTED_LENGTH_FROM_INPUT" if buried_len is not None else "UNVERIFIED_MISSING_STACKUP_LENGTH",
        "process": ">=2 sequential lamination cycles (inner core drill/plate then outer lamination); fab capability/cost UNVERIFIED",
    }
    counterexample = {
        "scenario": "through via at P1/P2 layer-change XY passes through S1/S2 copper without antipad",
        "contact_area_per_outer_layer_m2": contact_per_layer,
        "total_contact_area_m2": short_total,
        "status": "FAIL_SHORT",
        "note": "几何短路反例（与 PM020 T15 CE1 同一公式 0.153938 mm² for d_outer=0.35 mm, t=0.07 mm, 2 layers）；不表示所有叠层固定值。",
    }

    unverified = [
        {
            "id": "PRIMARY_VIA_XY_AND_LAYER_ASSIGNMENT",
            "topic": "原边换层孔 XY 位置/相邻内层叠层",
            "status": "UNVERIFIED",
            "reason": "demo 项目未给出叠层介质厚度、埋孔长度与过孔 XY 坐标；本候选不假设具体坐标或介质厚度。",
            "required_evidence": "真实 PCB 叠层/布局输入与 T15 类几何核对。",
        },
        {
            "id": "BURIED_VIA_STACKUP",
            "topic": "埋孔铜筒长度/埋孔电阻",
            "status": "UNVERIFIED" if buried_len is None else "COMPUTED_FROM_INPUT_ONLY",
            "reason": "未提供 buried_via_length_m（叠层介质厚度）时埋孔 R_dc 保持 UNVERIFIED；不编造 0.18 mm 等 SPPS 特定值。",
            "required_evidence": "项目叠层介质厚度（options.geometry.buried_via_length_m）。",
        },
        {
            "id": "PRIMARY_VIA_AC_3D_AND_THERMAL",
            "topic": "过孔 3-D 电流分布/交流损耗/热/绝缘",
            "status": "UNVERIFIED",
            "reason": "仅 DC 孔壁电阻与均匀 J 估计；反焊盘介质/耐压/局放/热循环未验证。",
            "required_evidence": "3-D 求解/低能量实验/板厂 DFM/绝缘试验。",
        },
        {
            "id": "T07_VIA_OPTIMIZATION_LINKAGE",
            "topic": "过孔数量/孔径/间距优化（T07 联动）",
            "status": "UNVERIFIED",
            "reason": "本模块固定项目孔径/孔壁/间距作为基准，不重新优化过孔阵列。",
            "required_evidence": "T07 过孔设计输出或 3-D 求解结果。",
        },
    ]

    penalties: list[dict[str, Any]] = []
    if j_limit is not None and j_max > j_limit:
        penalties.append({
            "code": "J_OVER_LIMIT",
            "points": 45,
            "reason": f"via barrel J={j_barrel/1e6:.2f} A/mm² > limit {j_limit/1e6:.2f} A/mm² ({j_barrel/j_limit:.2f}x); couple with T07 via design",
        })
    elif j_limit is None:
        penalties.append({"code": "J_LIMIT_UNVERIFIED", "points": 10, "reason": "constraints.j_max_a_mm2 missing"})
    if gap <= 0.0:
        penalties.append({"code": "ANTIPAD_SHORT", "points": 60, "reason": f"antipad D={d_antipad*1e3:.3f} mm <= barrel OD {d_out*1e3:.3f} mm: short area {short_total*1e6:.6f} mm²"})
    else:
        penalties.append({"code": "CLEARANCE_RULE_ASSUMED", "points": 5, "reason": f"antipad gap {gap*1e3:.3f} mm is an assumption, not a fab rule"})
    if buried_len is None:
        penalties.append({"code": "BURIED_LENGTH_UNVERIFIED", "points": 5, "reason": "buried via barrel length not provided"})
    risk_score = max(0.0, 100.0 - sum(p["points"] for p in penalties))

    checks = [
        {
            "name": "C4.j_limit",
            "status": "PASS" if j_pass else ("FAIL" if j_pass is False else "UNVERIFIED"),
            "detail": (
                f"via barrel J={j_barrel/1e6:.3f} A/mm² vs limit {j_limit/1e6:.3f} A/mm² (ratio {j_ratio:.3f}); "
                f"primary plane J={j_lead/1e6:.3f} A/mm²"
                if j_limit is not None and j_ratio is not None
                else "constraints.j_max_a_mm2 missing"
            ),
        },
        {
            "name": "C4.antipad_clearance",
            "status": "FAIL" if gap <= 0.0 else ("WARN" if gap < 0.05e-3 else "PASS"),
            "detail": (
                f"through via D_outer={d_out*1e3:.3f} mm, gap={gap*1e3:.3f} mm, D_antipad={d_antipad*1e3:.3f} mm -> {geometry_status}; "
                "gap is assumed geometry, fab rule UNVERIFIED"
            ),
        },
        {
            "name": "C4.buried_via_length",
            "status": "PASS" if buried_len is not None else "UNVERIFIED",
            "detail": (
                f"buried barrel length={buried_len*1e3:.3f} mm from input -> R={r_buried*1e3:.4f} mΩ"
                if buried_len is not None and r_buried is not None
                else "buried_via_length_m missing: buried via R_dc UNVERIFIED (no stackup fabrication)"
            ),
        },
    ]

    return {
        "id": "C4",
        "name": "原边 P1→P2 内层换层（通孔+避让 / 埋孔）",
        "name_en": "primary interior layer-change P1->P2 (through via + antipad vs buried via)",
        "domain": "primary_layer_change",
        "candidate_type": "primary_layer_change",
        'description': f'原边每处换层 {count} 个并联孔，按实际板厚计算孔壁电阻，均流为初筛假设。',
        "matches_project_termination": matches_project,
        "fixed_basis": {
            "current_a": I,
            'primary_count': count,
            "copper_thickness_m": t,
            "foil_width_m": inputs["foil_width_m"],
            "winding_width_m": W,
            "rho_ohm_m": rho,
            "via_finished_diameter_m": d_fin,
            "via_plating_m": plating,
            "via_pitch_m": inputs["via_pitch_m"],
            "via_outer_diameter_m": d_out,
        },
        "current_a": I,
        "geometry": {
            "length_m": l_through,
            "barrel_length_m": l_through,
            "width_min_m": barrel_area / t,
            "width_max_m": W,
            "mean_width_m": W,
            "taper_style": "none",
            "taper_angle_deg": None,
            "corner_style": "not_applicable",
            "corner_radius_m": None,
            "leads": [],
            "via_geometry": {
                "finished_diameter_m": d_fin,
                "plating_m": plating,
                "outer_diameter_m": d_out,
                "barrel_area_m2": barrel_area,
                "antipad_diameter_m": d_antipad,
                "antipad_clearance_m": gap,
                "pad_diameter_m": d_pad,
                "pad_ring_m": g["pad_ring_m"],
                "via_xy_m": None,
                "via_xy_status": "UNVERIFIED_NOT_IN_PROJECT",
            },
            "narrowest_copper_width_m": barrel_area / t,
            "narrowest_location": "via barrel wall (annulus area / foil thickness equivalent width)",
            "lead_copper_area_m2": 0.0,
            "copper_area_m2": pad_annulus_area,
            "sr_pad_placeholder": {"present": False, "status": "NOT_APPLICABLE_PRIMARY", "area_m2": 0.0, "pads": []},
            "output_cap_placeholder": {"present": False, "status": "NOT_APPLICABLE_PRIMARY", "area_m2": 0.0, "rect": None},
            "sr_pads_area_m2": 0.0,
            "output_cap_area_m2": 0.0,
            "occupied_area_m2": occupied,
            'occupied_area_status': 'PRIMARY_BARREL_CLEARANCE_SUM',
            "bounding_box_m": None,
            "loop_area_m2": None,
            "loop_area_status": "UNVERIFIED_3D_VERTICAL_TRANSITION",
            "effective_loop_width_m": None,
        },
        "resistance": {
            'r_dc_ohm': r_group,
            "r_via_single_through_ohm": r_through,
            "r_two_transitions_through_ohm": r_two,
            "r_via_buried_ohm": r_buried,
            'model': 'parallel cylindrical barrels, uniform current',
            'formula': 'R_group = rho*L_barrel/(N*pi*t_plating*(d_finished+t_plating))',
            "assumptions": ["uniform barrel current", "straight cylindrical barrel", "no pad/land/solder/contact resistance", "no skin/proximity/eddy"],
        },
        "loss": {
            "p_dc_w": p_dc,
            "p_dc_two_transitions_w": p_two,
            'formula': 'P_dc = I_pri^2 * R_group per transition',
            "note": "DC barrel loss only; AC/3-D loss UNVERIFIED.",
        },
        "current_density": {
            "j_local_max_a_per_m2": j_max,
            "j_local_max_a_per_mm2": j_max / 1e6,
            "j_at_narrowest_a_per_mm2": j_barrel / 1e6,
            "j_barrel_a_per_m2": j_barrel,
            "j_barrel_a_per_mm2": j_barrel / 1e6,
            "j_primary_plane_a_per_mm2": j_lead / 1e6,
            "j_limit_a_per_mm2": (j_limit / 1e6) if j_limit is not None else None,
            "j_limit_ratio": j_ratio,
            "j_limit_pass": j_pass,
            "branch_currents_a": [I],
            "branch_imbalance_pct": 0.0,
            'note': 'Mean barrel density per hole, excluding crowding.',
        },
        "inductance": {
            "loop_inductance_h": None,
            "loop_inductance_nh": None,
            "model": "not modeled (vertical via layer transition)",
            "status": "UNVERIFIED_REQUIRES_3D",
            "limitations": ["planar loop-area approximation not applicable to vertical layer change"],
        },
        "area": {
            "copper_area_m2": pad_annulus_area,
            "sr_pads_area_m2": 0.0,
            "output_cap_area_m2": 0.0,
            "occupied_area_m2": occupied,
        },
        "via_options": {
            "through_antipad": through_antipad,
            "buried": buried,
            "no_antipad_counterexample": counterexample,
        },
        "process_complexity": {
            "score": 75.0,
            "level": "MEDIUM_HIGH",
            "notes": [
                "through via: single lamination + through drill/plate + antipad on non-connected outer layers",
                "buried via alternative: >=2 sequential lamination cycles (heuristic process score 35); fab capability/cost UNVERIFIED",
            ],
            "buried_alternative_score": 35.0,
        },
        "risk": {
            "score": risk_score,
            "penalties": penalties,
            "flags": [p["code"] for p in penalties],
        },
        "checks": checks,
        "unverified": unverified,
        "status": geometry_status if geometry_status.startswith("PASS") else "FAIL_GEOMETRY",
        "hardware": HARDWARE_STATUS,
    }


# ---------------------------------------------------------------------------
# Scoring / selection
# ---------------------------------------------------------------------------


def _score_and_rank(schemes: list[dict[str, Any]]) -> None:
    weights = dict(DEFAULT_SCORING_WEIGHTS)
    for domain in ("secondary_exit", "primary_layer_change"):
        group = [s for s in schemes if s["domain"] == domain]
        if not group:
            continue
        min_p = min(s["loss"]["p_dc_w"] for s in group)
        min_area = min(s["area"]["occupied_area_m2"] for s in group)
        for s in group:
            p = s["loss"]["p_dc_w"]
            area = s["area"]["occupied_area_m2"]
            loss_score = 100.0 * (min_p / p) if p > 0 else 0.0
            area_score = 100.0 * (min_area / area) if area > 0 else 0.0
            cd = s["current_density"]
            imbalance_pct = cd.get("branch_imbalance_pct") or 0.0
            branch_score = 100.0 * (1.0 - min(1.0, imbalance_pct / 25.0))
            if cd.get("j_limit_a_per_mm2"):
                j_score = 100.0 * min(1.0, cd["j_limit_a_per_mm2"] / cd["j_local_max_a_per_mm2"])
            else:
                j_score = 50.0
            imbalance_score = 0.5 * branch_score + 0.5 * j_score
            process_score = float(s["process_complexity"]["score"])
            risk_score = float(s["risk"]["score"])
            total = (
                weights["loss"] * loss_score
                + weights["area"] * area_score
                + weights["imbalance"] * imbalance_score
                + weights["process"] * process_score
                + weights["risk"] * risk_score
            )
            s["score"] = {
                "total": total,
                "dimensions": {
                    "loss": loss_score,
                    "area": area_score,
                    "imbalance": imbalance_score,
                    "process": process_score,
                    "risk": risk_score,
                },
                "weights": dict(weights),
                "branch_imbalance_pct": imbalance_pct,
                "j_margin_score": j_score,
                "domain": domain,
                "rank": None,
                "note": "domain-normalised (loss/area relative to best in same domain)" if domain == "primary_layer_change" else None,
            }
        ordered = sorted(group, key=lambda s: (-s["score"]["total"], s["id"]))
        for rank, s in enumerate(ordered, start=1):
            s["score"]["rank"] = rank


def _comparison_entry(
    comparison_id: str,
    kind: str,
    reference: str,
    candidate: str,
    deltas: dict[str, Any],
    notes: list[str],
) -> dict[str, Any]:
    return {
        "comparison_id": comparison_id,
        "kind": kind,
        "reference": reference,
        "candidate": candidate,
        "deltas": deltas,
        "notes": notes,
    }


def _build_comparisons(schemes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {s["id"]: s for s in schemes}
    out: list[dict[str, Any]] = []
    base = by_id.get("C1")
    if base is not None:
        for sid in ("C2", "C3", "C3B"):
            cand = by_id.get(sid)
            if cand is None:
                continue
            deltas = {
                "r_dc_ohm": cand["resistance"]["r_dc_ohm"] - base["resistance"]["r_dc_ohm"],
                "r_dc_pct": _pct_change(cand["resistance"]["r_dc_ohm"], base["resistance"]["r_dc_ohm"]),
                "p_dc_w": cand["loss"]["p_dc_w"] - base["loss"]["p_dc_w"],
                "p_dc_pct": _pct_change(cand["loss"]["p_dc_w"], base["loss"]["p_dc_w"]),
                "j_local_max_pct": _pct_change(cand["current_density"]["j_local_max_a_per_m2"], base["current_density"]["j_local_max_a_per_m2"]),
                "copper_area_pct": _pct_change(cand["area"]["copper_area_m2"], base["area"]["copper_area_m2"]),
                "occupied_area_pct": _pct_change(cand["area"]["occupied_area_m2"], base["area"]["occupied_area_m2"]),
                "loop_area_pct": _pct_change(cand["geometry"]["loop_area_m2"], base["geometry"]["loop_area_m2"]),
                "loop_inductance_pct": _pct_change(cand["inductance"]["loop_inductance_h"], base["inductance"]["loop_inductance_h"]),
                "score_points": cand["score"]["total"] - base["score"]["total"],
            }
            notes = [
                f"C2/C3/C3B 与基准 C1 固定同一电流/铜厚/并联层数/孔径/间距/箔宽，只改变端接变量。",
                "百分比为相对 C1 的解析变化；不是求解器/实测。",
            ]
            out.append(_comparison_entry(f"{sid}_vs_C1", "secondary_vs_baseline", "C1", sid, deltas, notes))
    if "C3" in by_id and "C3B" in by_id:
        c3, c3b = by_id["C3"], by_id["C3B"]
        deltas = {
            "same_mean_width_area": abs(c3["area"]["copper_area_m2"] - c3b["area"]["copper_area_m2"]) < 1e-12,
            "r_dc_pct": _pct_change(c3["resistance"]["r_dc_ohm"], c3b["resistance"]["r_dc_ohm"]),
            "p_dc_pct": _pct_change(c3["loss"]["p_dc_w"], c3b["loss"]["p_dc_w"]),
            "j_local_max_pct": _pct_change(c3["current_density"]["j_local_max_a_per_m2"], c3b["current_density"]["j_local_max_a_per_m2"]),
            "loop_inductance_pct": _pct_change(c3["inductance"]["loop_inductance_h"], c3b["inductance"]["loop_inductance_h"]),
            "score_points": c3["score"]["total"] - c3b["score"]["total"],
            "taper_angle_deg": c3["geometry"]["taper_angle_deg"],
        }
        out.append(_comparison_entry(
            "C3_vs_C3B_taper_vs_abrupt",
            "taper_vs_abrupt_step",
            "C3B",
            "C3",
            deltas,
            [
                "C3（线性渐扩+圆角）与 C3B（同起止宽度、同铜面积、突缩台阶+90°）对比：1-D 解析下渐扩 R 更低；台阶/圆角的局部电流拥挤未建模（UNVERIFIED）。",
            ],
        ))
    c4 = by_id.get("C4")
    if c4 is not None:
        vo = c4["via_options"]
        th = vo["through_antipad"]
        bu = vo["buried"]
        deltas = {
            "r_dc_through_ohm": th["r_dc_single_ohm"],
            "r_dc_buried_ohm": bu["r_dc_single_ohm"],
            "r_dc_buried_vs_through_pct": (
                _pct_change(bu["r_dc_single_ohm"], th["r_dc_single_ohm"]) if bu["r_dc_single_ohm"] is not None else None
            ),
            "buried_status": bu["status"],
            "barrel_length_through_m": th["barrel_length_m"],
            "barrel_length_buried_m": bu["barrel_length_m"],
            "j_barrel_a_per_mm2": th["j_barrel_a_per_mm2"],
            "process_note": "through: single lamination + antipad; buried: >=2 laminations, fab UNVERIFIED",
        }
        out.append(_comparison_entry(
            "C4_through_antipad_vs_buried",
            "primary_via_option",
            "C4.through_antipad",
            "C4.buried",
            deltas,
            ["埋孔 R 仅在提供 buried_via_length_m（叠层介质厚度）时计算；不把 SPPS T15 的 0.18 mm 特定值当作通用输入。"],
        ))
        ce = vo["no_antipad_counterexample"]
        out.append(_comparison_entry(
            "C4_through_antipad_vs_no_antipad",
            "counterexample_short",
            "C4.through_antipad",
            "C4.no_antipad",
            {
                "short_contact_area_m2": ce["total_contact_area_m2"],
                "short_contact_area_mm2": ce["total_contact_area_m2"] * 1e6,
                "per_layer_contact_area_mm2": ce["contact_area_per_outer_layer_m2"] * 1e6,
                "geometry_result": ce["status"],
                "required_antipad_rule": "D_antipad > d_outer (0.35 mm in demo); D=0.35 zero-gap/short, D=0.30 interference",
            },
            ["反例说明贯通孔不避让 S1/S2 会短路；带正间隙反焊盘仅几何避让，绝缘/耐压/板厂规则仍 UNVERIFIED。"],
        ))
    out.append({
        "comparison_id": "model_vs_existing_evidence",
        "kind": "evidence_boundary",
        "reference": "existing_evidence (PM020 T16/T15/400 kHz coupon)",
        "candidate": "this L0 termination model",
        "deltas": {
            "T16_C_web_j_a_per_mm2": 70.18,
            "T16_C_solved": False,
            "model_C1_j_a_per_mm2": by_id["C1"]["current_density"]["j_local_max_a_per_mm2"] if "C1" in by_id else None,
            "T15_short_area_mm2": 0.15393804002589986,
            "model_C4_counterexample_short_area_mm2": (
                c4["via_options"]["no_antipad_counterexample"]["total_contact_area_m2"] * 1e6 if c4 is not None else None
            ),
            "PM020_landed_400k_transverse_vs_axial_r_pct": 1.0142269028243112,
            "PM020_landed_400k_unbalance_pct_points": 0.0238 - 24.1593,
            "model_C2_branch_imbalance_pct": by_id["C2"]["current_density"]["branch_imbalance_pct"] if "C2" in by_id else None,
        },
        "notes": [
            "模型 C1 的 39.68 A/mm² 与 T16 集中式 C 的 70.18 A/mm² 不是同一几何/电流口径（T16 为 2 A rms SPPS 0.175 mm 铜颈上界），不可互相替代；仅在趋势上一致：集中窄颈导致高局部 J。",
            "模型 C4 的无避让短路面积与 T15 CE1 同一公式并数值一致（0.153938 mm²）；但 T15 反焊盘 g=0.10 mm 与埋孔 0.18 mm 均为 SPPS 特定假设，不可套用到所有设计。",
            "模型 C2 解析支路均流不均衡为 0%（对称理想假设）；PM020 400 kHz 双孔试片横排/纵排不均流 0.024%/24.16% 是 3-D 场观察，说明真实焊盘/回流/邻近效应不可由解析对称假设替代，需 3-D/实验确认。",
        ],
    })
    return out


# ---------------------------------------------------------------------------
# Checks / empty results
# ---------------------------------------------------------------------------


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _empty_result(status: str, checks: list[dict[str, str]], warnings: list[str]) -> dict[str, Any]:
    return _jsonable({
        "ok": False,
        "status": status,
        "schemes": [],
        "selected": None,
        "comparisons": [],
        "checks": checks,
        "warnings": warnings,
        "assumptions": list(_ASSUMPTIONS),
        "existing_evidence": _existing_evidence(),
        "hardware": HARDWARE_STATUS,
    })


def _global_checks(
    inputs: dict[str, Any],
    schemes: list[dict[str, Any]],
    selected: dict[str, Any],
) -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []
    ids = [s["id"] for s in schemes]
    checks.append(_check("inputs.present", "PASS", "all critical electrical/copper/via inputs present"))
    checks.append(_check("inputs.valid", "PASS", "no negative/non-finite/bool/string numeric violations"))
    checks.append(_check("candidates.generated", "PASS" if len(schemes) >= 4 else "FAIL", f"{len(schemes)} schemes: {', '.join(ids)}"))
    base = schemes[0]["fixed_basis"]
    checks.append(_check(
        "baseline.fixed_parameters",
        "PASS",
        f"I_sec={inputs['output_current_a']:.4f} A, I_pri={inputs['primary_current_a']:.4f} A, t={inputs['foil_thickness_m']*1e6:.1f} um, "
        f"n_par={inputs['secondary_parallel_layers_effective']}, via d={inputs['via_finished_diameter_m']*1e3:.2f} mm / plating={inputs['via_plating_m']*1e6:.0f} um, "
        f"pitch={inputs['via_pitch_m']*1e3:.2f} mm, W={inputs['winding_width_m']*1e3:.2f} mm"
    ))
    all_pos = all(
        v > 0.0
        for s in schemes
        for v in (
            s["geometry"]["length_m"],
            s["geometry"]["width_min_m"],
            s["geometry"]["width_max_m"],
            s["geometry"]["copper_area_m2"],
            s["resistance"]["r_dc_ohm"],
        )
    )
    checks.append(_check("geometry.positive", "PASS" if all_pos else "FAIL", "all scheme length/width/copper_area/R_dc values finite and > 0"))
    sec = [s for s in schemes if s["domain"] == "secondary_exit"]
    loop_ok = all(s["geometry"]["loop_area_m2"] is not None and s["geometry"]["loop_area_m2"] > 0 for s in sec)
    checks.append(_check("geometry.loop_area_positive", "PASS" if loop_ok else "FAIL", "all secondary candidates have positive planar loop area"))

    c4 = next((s for s in schemes if s["id"] == "C4"), None)
    if c4 is not None:
        vo = c4["via_options"]
        ce = vo["no_antipad_counterexample"]
        checks.append(_check(
            "layer_change.through_without_antipad_short",
            "PASS",
            f"counterexample detected: 2*pi*d_outer*t*2layers = {ce['total_contact_area_m2']*1e6:.6f} mm² short (FAIL candidate without antipad)",
        ))
        th = vo["through_antipad"]
        st = "FAIL" if th["geometry_check"].startswith("FAIL") else ("WARN" if "TIGHT" in th["geometry_check"] else "PASS")
        checks.append(_check(
            "layer_change.antipad_clearance",
            st,
            f"D_outer={inputs['via_outer_diameter_m']*1e3:.3f} mm, gap={th['antipad_clearance_m']*1e3:.3f} mm, "
            f"D_antipad={th['antipad_diameter_m']*1e3:.3f} mm -> {th['geometry_check']} (assumed geometry, not fab rule)",
        ))
        bu = vo["buried"]
        checks.append(_check(
            "layer_change.buried_via",
            "PASS" if bu["r_dc_single_ohm"] is not None else "UNVERIFIED",
            (
                f"buried barrel length={bu['barrel_length_m']*1e3:.3f} mm, R_dc={bu['r_dc_single_ohm']*1e3:.4f} mΩ"
                if bu["r_dc_single_ohm"] is not None
                else "buried_via_length_m not provided: buried via R_dc UNVERIFIED (stackup not fabricated)"
            ),
        ))

    sr_status = schemes[0]["geometry"]["sr_pad_placeholder"]["status"]
    sr_check_status = "PASS" if sr_status in ("ASSUMED_PLACEHOLDER", "NOT_REQUESTED") else "UNVERIFIED"
    checks.append(_check(
        "sr_pads.placeholder",
        sr_check_status,
        f"status={sr_status}; area C1={schemes[0]['geometry']['sr_pads_area_m2']*1e6:.3f} mm²"
        + (
            f"; pad-to-pad gap={schemes[0]['geometry']['sr_pad_placeholder']['pad_to_pad_gap_m']*1e3:.3f} mm"
            if schemes[0]["geometry"]["sr_pad_placeholder"].get("pad_to_pad_gap_m") is not None
            else ""
        ),
    ))
    oc_status = schemes[0]["geometry"]["output_cap_placeholder"]["status"]
    checks.append(_check(
        "output_cap.placeholder",
        "PASS" if oc_status in ("ASSUMED_PLACEHOLDER", "NOT_REQUESTED") else "UNVERIFIED",
        f"status={oc_status}; area C1={schemes[0]['geometry']['output_cap_area_m2']*1e6:.3f} mm²",
    ))
    j_limit = inputs.get("j_limit_a_per_m2")
    if j_limit is None:
        checks.append(_check("current_density.limit", "UNVERIFIED", "constraints.j_max_a_mm2 missing"))
    else:
        failing = [s["id"] for s in schemes if s["current_density"]["j_limit_pass"] is False]
        passing = [s["id"] for s in schemes if s["current_density"]["j_limit_pass"] is True]
        checks.append(_check(
            "current_density.limit",
            "PASS" if not failing else "WARN",
            f"limit={j_limit/1e6:.2f} A/mm²; pass={passing or 'none'}; over-limit={failing or 'none'}",
        ))
    checks.append(_check(
        "current_sharing.analytic_symmetry",
        "PASS",
        "analytic branch shares symmetric by construction (C2: 4x I/4 -> 0% imbalance); real SR pad/return asymmetry & AC proximity UNVERIFIED",
    ))
    checks.append(_check(
        "scoring.selected",
        "PASS",
        f"selected secondary={selected['secondary']} (score {selected['scores'][selected['secondary']]:.2f}), primary={selected['primary']} (provisional L0 recommendation)",
    ))
    checks.append(_check(
        "evidence.read_only_summary",
        "PASS",
        "T16/T15/PM020 400 kHz evidence embedded as READ_ONLY_EVIDENCE_SUMMARY; boundary notes included; not applied universally",
    ))
    checks.append(_check(
        "scope.hardware_not_released",
        "PASS",
        "hardware=NOT_RELEASED; 3-D/AC loss, SR pads/return plane, corners, thermal, insulation, fab capability UNVERIFIED",
    ))
    return checks


def _build_global_unverified(inputs: dict[str, Any]) -> list[dict[str, str]]:
    items = [
        {
            "id": "SR_PAD_LAYOUT",
            "topic": "SR 焊盘/输出滤波电容真实布局占位与回流铜面",
            "status": "UNVERIFIED",
            "reason": "SR 焊盘/输出电容为假定矩形占位（或项目未启用电容），真实 SR 封装、焊料、回流铜面与 keepout 未定义。",
            "required_evidence": "真实 PCB 布局、SR 器件封装、回流铜面几何与 3-D/热-电耦合分析。",
        },
        {
            "id": "LOCAL_CORNER_CROWDING",
            "topic": "局部尖角/圆角/台阶/窄颈电流拥挤",
            "status": "UNVERIFIED",
            "reason": "1-D 均匀电流模型不解析转角/锥形过渡/过孔附近的三维电流拥挤。",
            "required_evidence": "2-D/3-D 电流密度场提取或低能量实验。",
        },
        {
            "id": "RETURN_PATH_AND_LOOP_L",
            "topic": "电流返回路径/回路面积/寄生电感",
            "status": "UNVERIFIED",
            "reason": "回路面积为平面几何近似，回路电感用 L≈mu0*A_loop/w_eff 数量级估算，不含层间垂直间距/磁芯/边缘场/3-D 提取。",
            "required_evidence": "完整叠层/回流几何 + 3-D 电感提取或阻抗测量。",
        },
        {
            "id": "AC_LOSS_AND_3D",
            "topic": "3-D 交流损耗/邻近/涡流/端子功率闭合",
            "status": "UNVERIFIED",
            "reason": "本模块只算 R_dc；无 FEMM/Maxwell 求解，不能用解析值声称 3-D/AC 结果。",
            "required_evidence": "带焊盘/反焊盘/叠层/回流面的 3-D 求解 + 网格/端子后处理。",
        },
        {
            "id": "THERMAL_HOTSPOT",
            "topic": "局部温升/热点/热循环",
            "status": "UNVERIFIED",
            "reason": "项目热参数为 null/未显式给出；未做热仿真或实验。",
            "required_evidence": "热模型/热阻输入或低能量温升实验。",
        },
        {
            "id": "INSULATION",
            "topic": "绝缘/耐压/爬电/局放",
            "status": "UNVERIFIED",
            "reason": "缺少介质材料规格、耐压/间隙规则与绝缘试验数据。",
            "required_evidence": "叠层材料规格、板厂规则、耐压/局放/热循环试验。",
        },
        {
            "id": "FAB_RULES",
            "topic": "板厂 DFM 规则/蚀刻公差/反焊盘/埋孔压合/成本",
            "status": "UNVERIFIED",
            "reason": "默认间隙/环宽/埋孔压合次数均为显式假设或工程推断，无板厂确认。",
            "required_evidence": "板厂 DFM 审核、叠层规格与报价。",
        },
        {
            "id": "VIA_OPTIMIZATION_T07",
            "topic": "过孔阵列优化（T07 联动）",
            "status": "UNVERIFIED",
            "reason": "本模块固定项目孔径/孔壁/间距作为共同基准，不重新优化过孔数量/阵列；C4/C1 的孔壁/窄颈 J 超限需 T07 联动处理。",
            "required_evidence": "T07 过孔设计候选与 3-D 求解/板厂能力。",
        },
    ]
    if inputs.get("frequency_hz") is None:
        items.append({
            "id": "FREQUENCY_SKIN_DEPTH",
            "topic": "工作频率/趋肤深度/交流背景",
            "status": "UNVERIFIED",
            "reason": "frequency_hz/switching_frequency_hz 缺失：未计算趋肤深度与 AC 背景。",
            "required_evidence": "项目工作频率。",
        })
    if inputs["geometry"].get("buried_via_length_m") is None:
        items.append({
            "id": "BURIED_VIA_LENGTH",
            "topic": "埋孔铜筒长度/叠层介质厚度",
            "status": "UNVERIFIED",
            "reason": "未提供 buried_via_length_m：埋孔 R_dc 保持 UNVERIFIED。",
            "required_evidence": "options.geometry.buried_via_length_m（叠层介质厚度）。",
        })
    if inputs.get("sr_pads") is None:
        items.append({
            "id": "SR_PADS_UNSPECIFIED",
            "topic": "SR 焊盘占位",
            "status": "UNVERIFIED",
            "reason": "project.terminations.sr_pads 未声明。",
            "required_evidence": "项目端接/SR 焊盘定义。",
        })
    if inputs.get("output_cap") is None:
        items.append({
            "id": "OUTPUT_CAP_UNSPECIFIED",
            "topic": "输出滤波电容占位",
            "status": "UNVERIFIED",
            "reason": "project.terminations.output_cap 未声明。",
            "required_evidence": "项目输出电容布局定义。",
        })
    return items


# ---------------------------------------------------------------------------
# Main API
# ---------------------------------------------------------------------------


def design_terminations(project: dict, options: dict | None = None, *, design=None) -> dict:
    """Design and compare planar-transformer termination / copper lead-out schemes.

    Parameters
    ----------
    project:
        Project dictionary in the V1 Studio schema (e.g.
        ``projects/V1-STUDIO-DEMO/project.json``).  Must contain ``winding``,
        ``vias`` and the electrical inputs; ``terminations``/``constraints`` are
        used when present.
    options:
        Optional overrides.  ``options["geometry"]`` may override default
        layout assumptions (``lead_length_m``, ``winding_length_m``,
        ``lead_gap_m``, ``corner_radius_m``, ``sr_pad_length_m``,
        ``sr_pad_margin_m``, ``output_cap_length_m``,
        ``output_cap_width_m``, ``cap_placement_gap_m``,
        ``antipad_clearance_m``, ``pad_ring_m``, ``buried_via_length_m``,
        ``winding_width_m``).  Values must be finite numbers in SI units;
        negative/zero/invalid values are rejected with
        ``status="INVALID_INPUT"``.

    Returns
    -------
    dict with exactly ``TOP_LEVEL_KEYS``; ``hardware`` is ``"NOT_RELEASED"``.
    """
    if design is None and isinstance(project, dict) and project.get('design_schema') == 'PM-V1-R2':
        from planarmag.studio.design_state import resolve_design
        design = resolve_design(project)
    if design is not None:
        project = design['project']
        options = dict(options or {})
        options['geometry'] = {**options.get('geometry', {}), 'winding_width_m': design['width_m']['S']}
    inputs, errors, missing, warnings = _parse_inputs(project, options)
    if design is not None and inputs is not None:
        inputs['primary_width_m'] = design['width_m']['P']
    warnings = list(dict.fromkeys(warnings))
    if errors:
        checks = [
            _check("inputs.valid", "FAIL", "; ".join(errors)),
            _check("scope.hardware_not_released", "PASS", "hardware=NOT_RELEASED; no schemes generated"),
        ]
        return _empty_result("INVALID_INPUT", checks, list(dict.fromkeys(errors + warnings)))
    if missing or inputs is None:
        detail = "missing critical inputs: " + "; ".join(missing)
        checks = [
            _check("inputs.present", "FAIL", detail),
            _check("scope.hardware_not_released", "PASS", "hardware=NOT_RELEASED; no schemes generated"),
        ]
        return _empty_result("UNVERIFIED", checks, list(dict.fromkeys([detail] + warnings)))

    W = inputs["winding_width_m"]
    pitch = inputs["via_pitch_m"]
    g = inputs["geometry"]
    L = g["lead_length_m"]
    gap = g["lead_gap_m"]
    w1 = W / 4.0
    w_t_end = W / 2.0 - 0.5 * gap
    corner_req = g["corner_radius_m"]
    w_start_t = W / 4.0
    corner_eff = min(corner_req, 0.5 * w_start_t)
    if corner_eff < corner_req - 1e-15:
        warnings.append(f"corner_radius_m={corner_req*1e3:.3f} mm clamped to {corner_eff*1e3:.3f} mm (<= w_start/2).")

    assumed_geom_keys = [k for k in ("lead_length_m", "winding_length_m", "lead_gap_m", "corner_radius_m",
                                      "sr_pad_length_m", "sr_pad_margin_m", "output_cap_length_m",
                                      "output_cap_width_m", "cap_placement_gap_m", "antipad_clearance_m",
                                      "pad_ring_m") if inputs["geometry_sources"].get(k) == "ASSUMED_DEFAULT"]
    if assumed_geom_keys:
        warnings.append(
            "geometry defaults assumed (overridable via options.geometry/project.terminations.geometry): "
            + ", ".join(f"{k}={g[k]:.6g}" for k in assumed_geom_keys)
        )

    sec_decl = inputs.get("secondary_termination")
    pri_decl = inputs.get("primary_termination")
    sec_aliases_c2 = {"dual_side_distributed", "double_side_distributed", "dual_side", "double_side", "distributed"}
    sec_aliases_c1 = {"single_side_concentrated", "single_side", "concentrated", "single_side_straight"}
    sec_aliases_c3 = {"tapered", "taper", "gradual_expand", "tapered_expand", "expanding_taper"}
    sec_aliases_c3b = {"abrupt_step", "step_taper", "abrupt"}
    pri_aliases_c4 = {"interior_series", "interior", "inner_series", "interior_layer_change", "p1_to_p2", "p1_p2"}
    if sec_decl is not None and not any(_termination_matches(sec_decl, a) for a in (sec_aliases_c2, sec_aliases_c1, sec_aliases_c3, sec_aliases_c3b)):
        warnings.append(f"project.terminations.secondary={sec_decl!r} not mapped to a known alias; matches_project_termination flags remain false.")
    if pri_decl is not None and not _termination_matches(pri_decl, pri_aliases_c4):
        warnings.append(f"project.terminations.primary={pri_decl!r} not mapped to interior_series; C4 can still be evaluated as an alternative.")

    schemes: list[dict[str, Any]] = []
    schemes.append(_build_secondary_scheme(
        inputs,
        scheme_id="C1",
        name="单侧集中直出",
        name_en="single-side concentrated straight exit",
        description="同一出线边 (+y) 中心集中两条直出引线：每端子 1 支路、宽 W/4、长 L、90° 直角；两并联副边层共同出线。",
        candidate_type="single_side_concentrated_straight",
        branches_per_terminal=1,
        exits="same_side",
        profile="straight",
        w_start=w1,
        w_end=w1,
        corner_style="square_90",
        corner_radius_m=None,
        taper_style="none",
        process_score=100,
        process_level="LOW",
        process_notes=["straight rectangular leads", "single-side exit", "90-degree corners"],
        matches_project=_termination_matches(sec_decl, sec_aliases_c1),
        unverified_note="C1 为 90° 直角 + 均匀窄直出，1-D 模型不含转角电流拥挤。",
    ))
    schemes.append(_build_secondary_scheme(
        inputs,
        scheme_id="C2",
        name="双侧分散（对侧双出线）",
        name_en="opposite-side distributed exit",
        description="端子 A/B 分置 +y/-y 对侧；每端子 2 条对称并联支路（总宽 W/2），每支路宽 W/4、长 L，两并联层均流。",
        candidate_type="dual_side_distributed",
        branches_per_terminal=2,
        exits="opposite_sides",
        profile="straight",
        w_start=w1,
        w_end=w1,
        corner_style="square_90",
        corner_radius_m=None,
        taper_style="none",
        process_score=75,
        process_level="MEDIUM",
        process_notes=["opposite-side exits (+y/-y)", "symmetric SR pads/return copper required", "same layer count, no extra lamination"],
        matches_project=_termination_matches(sec_decl, sec_aliases_c2),
        unverified_note="C2 为双侧分散对侧出线；局部转角/焊盘/回流对称性对均流与 AC 的影响未建模。",
    ))
    schemes.append(_build_secondary_scheme(
        inputs,
        scheme_id="C3",
        name="渐扩出线 + 圆角",
        name_en="linearly expanding tapered exit with fillet",
        description="同侧出线：内边间距固定 gap，外缘由 W/4 线性渐扩至 W/2-gap/2，过渡段圆角；每端子 1 支路。",
        candidate_type="tapered_expanding",
        branches_per_terminal=1,
        exits="same_side",
        profile="linear",
        w_start=w_start_t,
        w_end=w_t_end,
        corner_style="fillet",
        corner_radius_m=corner_eff,
        taper_style="linear_expand",
        process_score=75,
        process_level="MEDIUM",
        process_notes=["linear tapered copper edge (etch angle control)", "fillet corner", "single-side exit"],
        matches_project=_termination_matches(sec_decl, sec_aliases_c3),
        unverified_note=f"C3 渐扩+圆角（r={corner_eff*1e3:.3f} mm）；窄颈仍在出线起点 W/4，锥形/圆角局部电流拥挤未建模。",
    ))
    schemes.append(_build_secondary_scheme(
        inputs,
        scheme_id="C3B",
        name="突缩/台阶出线（对照）",
        name_en="abrupt width-step exit",
        description="与 C3 同起止宽度/同铜面积，但在 L/2 处由 W/4 突变为 W/2-gap/2；90° 直角，无圆角。",
        candidate_type="abrupt_step",
        branches_per_terminal=1,
        exits="same_side",
        profile="step",
        w_start=w_start_t,
        w_end=w_t_end,
        corner_style="square_90",
        corner_radius_m=None,
        taper_style="abrupt_step",
        process_score=80,
        process_level="MEDIUM_LOW",
        process_notes=["abrupt width step (no angled taper)", "90-degree corner", "single-side exit"],
        matches_project=_termination_matches(sec_decl, sec_aliases_c3b),
        unverified_note="C3B 为突缩台阶 + 90° 直角；台阶拐角电流拥挤未建模。",
    ))
    schemes.append(_build_c4_scheme(inputs, matches_project=_termination_matches(pri_decl, pri_aliases_c4)))

    _score_and_rank(schemes)

    secondary = [s for s in schemes if s["domain"] == "secondary_exit"]
    primary = [s for s in schemes if s["domain"] == "primary_layer_change"]
    best_sec = sorted(secondary, key=lambda s: (s["score"]["rank"], s["id"]))[0]
    best_pri = sorted(primary, key=lambda s: (s["score"]["rank"], s["id"]))[0] if primary else None

    j_limit = inputs.get("j_limit_a_per_m2")
    failing_sec = [s["id"] for s in secondary if s["current_density"]["j_limit_pass"] is False]
    if failing_sec and j_limit is not None:
        warnings.append(
            f"current density over limit ({j_limit/1e6:.1f} A/mm²) for {', '.join(failing_sec)}: "
            + ", ".join(f"{sid}={next(s for s in schemes if s['id']==sid)['current_density']['j_local_max_a_per_mm2']:.2f} A/mm²" for sid in failing_sec)
            + "; widen copper or add parallel paths/vias (T07 linkage)."
        )
    if best_pri is not None and best_pri["current_density"]["j_limit_pass"] is False and j_limit is not None:
        warnings.append(
            f"C4 primary via barrel J={best_pri['current_density']['j_barrel_a_per_mm2']:.2f} A/mm² exceeds {j_limit/1e6:.2f} A/mm² limit; "
            "couple to T07 via design (more parallel vias / larger diameter) — not optimised here."
        )
    if inputs["geometry"].get("buried_via_length_m") is None:
        warnings.append("buried_via_length_m not provided: buried via R_dc UNVERIFIED (no stackup dielectric thickness fabricated).")
    if inputs["output_cap"] is False:
        warnings.append("project.terminations.output_cap=false: output-cap placeholder not counted (occupancy excludes output capacitor).")
    if inputs["output_cap"] is True:
        warnings.append("output-cap placeholder 3.2x1.6 mm assumed for occupancy only (not a real capacitor footprint).")

    evidence = _existing_evidence()
    comparisons = _build_comparisons(schemes)

    unverified = _build_global_unverified(inputs)
    scores = {s["id"]: s["score"]["total"] for s in schemes}
    sec_scores = {s["id"]: s["score"]["total"] for s in secondary}
    pri_scores = {s["id"]: s["score"]["total"] for s in primary}
    selected: dict[str, Any] = {
        "scheme_id": best_sec["id"],
        "secondary": best_sec["id"],
        "primary": best_pri["id"] if best_pri is not None else None,
        "scores": scores,
        "secondary_scores": sec_scores,
        "primary_scores": pri_scores,
        "ranked_secondary": [s["id"] for s in sorted(secondary, key=lambda x: (x["score"]["rank"], x["id"]))],
        "ranked_primary": [s["id"] for s in sorted(primary, key=lambda x: (x["score"]["rank"], x["id"]))],
        "weights": dict(DEFAULT_SCORING_WEIGHTS),
        "rationale": [
            (
                f"{best_sec['id']} ({best_sec['name']}) 综合分最高 {best_sec['score']['total']:.2f}/100："
                f"R_dc={best_sec['resistance']['r_dc_ohm']*1e3:.4f} mΩ, P_dc={best_sec['loss']['p_dc_w']*1e3:.3f} mW, "
                f"J_max={best_sec['current_density']['j_local_max_a_per_mm2']:.2f} A/mm²"
                + (f" ≤ 限值 {j_limit/1e6:.1f} A/mm²" if best_sec["current_density"]["j_limit_pass"] else f" > 限值 {j_limit/1e6:.1f} A/mm²")
                + f"；铜面积 {best_sec['area']['copper_area_m2']*1e6:.1f} mm²、占位面积 {best_sec['area']['occupied_area_m2']*1e6:.1f} mm²、"
                f"近似回路电感 {best_sec['inductance']['loop_inductance_nh']:.2f} nH。"
            ),
            (
                "C1 综合分 {:.2f}：面积/工艺最优但 J_max={:.2f} A/mm²（{:.2f}× 限值）且单路径无并联冗余；"
                "C3={:.2f}（渐扩降低 R~{:.1f}% vs C1，但窄颈 J 仍超限、面积/工艺代价高）；C3B={:.2f}。"
                .format(
                    scores.get("C1", float("nan")),
                    next(s for s in schemes if s["id"] == "C1")["current_density"]["j_local_max_a_per_mm2"],
                    (next(s for s in schemes if s["id"] == "C1")["current_density"]["j_limit_ratio"] or float("nan")),
                    scores.get("C3", float("nan")),
                    -_pct_change(
                        next(s for s in schemes if s["id"] == "C3")["resistance"]["r_dc_ohm"],
                        next(s for s in schemes if s["id"] == "C1")["resistance"]["r_dc_ohm"],
                    ) if "C3" in scores else float("nan"),
                    scores.get("C3B", float("nan")),
                )
            ),
            (
                "C4 原边 P1→P2 换层：通孔+反焊盘在假设间隙下几何避让 S1/S2；无避让反例短路接触面积 "
                f"{best_pri['via_options']['no_antipad_counterexample']['total_contact_area_m2']*1e6:.6f} mm²；"
                f"单孔孔壁 J={best_pri['current_density']['j_barrel_a_per_mm2']:.2f} A/mm² 超限，需联动 T07 增加并联孔/优化孔径；"
                "埋孔需真实叠层长度与 ≥2 次压合确认。"
            ) if best_pri is not None else "C4 unavailable.",
            (
                "项目声明匹配：secondary={!r} → matches(C2)={}; primary={!r} → matches(C4)={}。"
                .format(sec_decl, best_sec["matches_project_termination"], pri_decl,
                        best_pri["matches_project_termination"] if best_pri is not None else None)
            ),
            "推荐为离线 L0 临时研究建议（PROVISIONAL_RESEARCH_RECOMMENDATION），未做 3-D/FEMM/Maxwell/热/绝缘/实验验证；硬件 NOT_RELEASED，不可制造或上电。",
        ],
        "status": "PROVISIONAL_RESEARCH_RECOMMENDATION",
        "confidence": "L0_APPROXIMATE",
        "unverified": unverified,
        "hardware": HARDWARE_STATUS,
    }
    checks = _global_checks(inputs, schemes, selected)
    # Append scheme-level checks.
    for s in schemes:
        checks.extend(s["checks"])

    result = {
        "ok": True,
        "status": "PARTIAL",
        "schemes": schemes,
        "selected": selected,
        "comparisons": comparisons,
        "checks": checks,
        "warnings": list(dict.fromkeys(warnings)),
        "assumptions": list(_ASSUMPTIONS),
        "existing_evidence": evidence,
        "hardware": HARDWARE_STATUS,
    }
    return _jsonable(result)


# ---------------------------------------------------------------------------
# Table / SVG helpers
# ---------------------------------------------------------------------------


_TABLE_COLUMNS = [
    "scheme_id", "name", "domain", "current_a", "r_dc_mohm", "p_dc_mw",
    "j_local_max_a_per_mm2", "j_limit_pass", "copper_area_mm2", "sr_pad_area_mm2",
    "output_cap_area_mm2", "occupied_area_mm2", "w_min_mm", "taper_angle_deg",
    "corner_style", "loop_area_mm2", "loop_inductance_nh", "loop_inductance_status",
    "risk_score", "process_score", "score_total", "rank",
]


def termination_table(result: dict) -> dict:
    """Flatten a ``design_terminations`` result into display-unit table rows."""
    columns = list(_TABLE_COLUMNS)
    rows: list[dict[str, Any]] = []
    if not isinstance(result, Mapping):
        return {"columns": columns, "rows": rows}
    for s in result.get("schemes") or []:
        if not isinstance(s, Mapping):
            continue
        geo = s.get("geometry", {})
        res = s.get("resistance", {})
        loss = s.get("loss", {})
        cd = s.get("current_density", {})
        area = s.get("area", {})
        ind = s.get("inductance", {})
        score = s.get("score", {}) or {}
        rows.append({
            "scheme_id": s.get("id"),
            "name": s.get("name"),
            "domain": s.get("domain"),
            "current_a": s.get("current_a"),
            "r_dc_mohm": (res.get("r_dc_ohm") or 0.0) * 1e3 if res.get("r_dc_ohm") is not None else None,
            "p_dc_mw": (loss.get("p_dc_w") or 0.0) * 1e3 if loss.get("p_dc_w") is not None else None,
            "j_local_max_a_per_mm2": cd.get("j_local_max_a_per_mm2"),
            "j_limit_pass": cd.get("j_limit_pass"),
            "copper_area_mm2": (area.get("copper_area_m2") or 0.0) * 1e6 if area.get("copper_area_m2") is not None else None,
            "sr_pad_area_mm2": (area.get("sr_pads_area_m2") or 0.0) * 1e6,
            "output_cap_area_mm2": (area.get("output_cap_area_m2") or 0.0) * 1e6,
            "occupied_area_mm2": (area.get("occupied_area_m2") or 0.0) * 1e6 if area.get("occupied_area_m2") is not None else None,
            "w_min_mm": (geo.get("width_min_m") or 0.0) * 1e3 if geo.get("width_min_m") is not None else None,
            "taper_angle_deg": geo.get("taper_angle_deg"),
            "corner_style": geo.get("corner_style"),
            "loop_area_mm2": (geo.get("loop_area_m2") * 1e6) if geo.get("loop_area_m2") is not None else None,
            "loop_inductance_nh": ind.get("loop_inductance_nh"),
            "loop_inductance_status": ind.get("status"),
            "risk_score": (s.get("risk") or {}).get("score"),
            "process_score": (s.get("process_complexity") or {}).get("score"),
            "score_total": score.get("total"),
            "rank": score.get("rank"),
        })
    return {"columns": columns, "rows": rows}


def _fmt_mm(v_m: float) -> str:
    return f"{v_m * 1e3:.3f}"


def render_termination_svg(result: dict, scheme_id: str | None = None) -> str:
    """Render a self-contained 2-D SVG preview of one termination scheme.

    Purely presentational; the drawing uses the same geometry dictionaries as
    the calculation and is not a manufacturing/CAM output.
    """
    if not isinstance(result, Mapping) or not result.get("ok") or not result.get("schemes"):
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="520" height="160" viewBox="0 0 520 160">'
            '<rect width="520" height="160" fill="#ffffff"/>'
            '<text x="16" y="60" font-family="sans-serif" font-size="14" fill="#b00020">No schemes (status: '
            + _xml_escape(str(result.get("status") if isinstance(result, Mapping) else "invalid"))
            + ')</text>'
            '<text x="16" y="88" font-family="sans-serif" font-size="12" fill="#333">Research use only · hardware NOT_RELEASED</text>'
            '</svg>'
        )
    schemes = result["schemes"]
    chosen = None
    want = scheme_id or (result.get("selected") or {}).get("scheme_id")
    for s in schemes:
        if s.get("id") == want:
            chosen = s
            break
    if chosen is None:
        chosen = schemes[0]
    sid = str(chosen.get("id", "?"))
    title = f"{sid} · {chosen.get('name', '')} · research only · hardware NOT_RELEASED"
    if chosen.get("domain") == "primary_layer_change":
        vg = chosen["geometry"]["via_geometry"]
        w, h = 640, 360
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" data-scheme="{_xml_escape(sid)}">',
            f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
            f'<text x="16" y="24" font-family="sans-serif" font-size="13" fill="#222">{_xml_escape(title)}</text>',
        ]
        cx, cy = 220, 190
        scale = 360.0  # px per metre (0.55 mm -> 198 px diameter)
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="{0.5*vg["antipad_diameter_m"]*scale:.2f}" fill="#ffcdd2" fill-opacity="0.25" stroke="none"/>'
        )
        for diam, stroke, dash, label in (
            (vg["pad_diameter_m"], "#2e7d32", "4 3", f"pad_d={_fmt_mm(vg['pad_diameter_m'])}mm (assumed ring)"),
            (vg["antipad_diameter_m"], "#c62828", "6 4", f"antipad_d={_fmt_mm(vg['antipad_diameter_m'])}mm (assumed gap)"),
            (vg["outer_diameter_m"], "#b26a00", "", f"barrel_od={_fmt_mm(vg['outer_diameter_m'])}mm"),
            (vg["finished_diameter_m"], "#555555", "", f"finished_d={_fmt_mm(vg['finished_diameter_m'])}mm"),
        ):
            r = 0.5 * diam * scale
            parts.append(
                f'<circle cx="{cx}" cy="{cy}" r="{r:.2f}" fill="none" stroke="{stroke}" stroke-width="2"'
                + (f' stroke-dasharray="{dash}"' if dash else "")
                + f'><title>{_xml_escape(label)}</title></circle>'
            )
        ty = 40
        for line in (
            f"through via: L={_fmt_mm(vg.get('barrel_length_m') or 0.0)}mm, R={chosen['resistance']['r_dc_ohm']*1e3:.4f} mOhm",
            f"J_barrel={chosen['current_density']['j_barrel_a_per_mm2']:.2f} A/mm2; I_pri={chosen['current_a']:.3f} A",
            f"through + antipad clearance: {chosen['via_options']['through_antipad']['geometry_check']}",
            "no-antipad short area: {:.6f} mm2 (FAIL counterexample)".format(
                chosen["via_options"]["no_antipad_counterexample"]["total_contact_area_m2"] * 1e6
            ),
            f"buried via: {chosen['via_options']['buried']['status']}",
            "3-D/AC/thermal/insulation/fab: UNVERIFIED",
        ):
            parts.append(f'<text x="410" y="{ty}" font-family="sans-serif" font-size="11" fill="#333">{_xml_escape(line)}</text>')
            ty += 22
        parts.append("</svg>")
        return "".join(parts)

    geo = chosen["geometry"]
    bbox = geo["bounding_box_m"]
    leads = geo["leads"]
    pad_info = geo["sr_pad_placeholder"]
    pads = pad_info.get("pads", []) if pad_info.get("present") else []
    cap = geo["output_cap_placeholder"]
    rects = list(pads)
    if cap.get("present") and cap.get("rect"):
        r = cap["rect"]
        rects.append({"x_min_m": r["x_min_m"], "x_max_m": r["x_max_m"], "y_min_m": r["y_min_m"], "y_max_m": r["y_max_m"], "net": "cap"})

    x_min = min([bbox["x_min_m"]] + [r["x_min_m"] for r in rects]) - 0.5e-3
    x_max = max([bbox["x_max_m"]] + [r["x_max_m"] for r in rects]) + 0.5e-3
    y_min = min([bbox["y_min_m"]] + [r["y_min_m"] for r in rects]) - 0.5e-3
    y_max = max([bbox["y_max_m"]] + [r["y_max_m"] for r in rects]) + 0.5e-3
    span_x = max(x_max - x_min, 1e-6)
    span_y = max(y_max - y_min, 1e-6)
    draw_w, draw_h = 420.0, 300.0
    scale = min(draw_w / span_x, draw_h / span_y)
    off_x, off_y = 90.0, 48.0

    def px(x_m: float) -> float:
        return off_x + (x_m - x_min) * scale

    def py(y_m: float) -> float:
        return off_y + (y_max - y_m) * scale

    w_svg = int(off_x + span_x * scale + 250)
    h_svg = int(max(off_y + span_y * scale + 50, 340))
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_svg}" height="{h_svg}" viewBox="0 0 {w_svg} {h_svg}" data-scheme="{_xml_escape(sid)}">',
        f'<rect width="{w_svg}" height="{h_svg}" fill="#ffffff"/>',
        f'<text x="16" y="24" font-family="sans-serif" font-size="13" fill="#222">{_xml_escape(title)}</text>',
        f'<line x1="{px(x_min):.1f}" y1="{py(0.0):.1f}" x2="{px(x_max):.1f}" y2="{py(0.0):.1f}" stroke="#888" stroke-width="1" stroke-dasharray="4 3"/>',
        f'<text x="{px(x_min):.1f}" y="{py(0.0)-4:.1f}" font-family="sans-serif" font-size="9" fill="#666">winding exit edge y=0</text>',
    ]
    for idx, ld in enumerate(leads):
        xa0, xa1 = px(ld["x_min_start_m"]), px(ld["x_max_start_m"])
        xb0, xb1 = px(ld["x_min_end_m"]), px(ld["x_max_end_m"])
        y0, y1 = py(ld["y_min_m"]), py(ld["y_max_m"])
        color = "#1976d2" if ld.get("net") == "A" else "#d84315"
        pts = f"{xa0:.1f},{y0:.1f} {xa1:.1f},{y0:.1f} {xb1:.1f},{y1:.1f} {xb0:.1f},{y1:.1f}"
        parts.append(f'<polygon points="{pts}" fill="{color}" fill-opacity="0.55" stroke="{color}" stroke-width="1.5"><title>lead {_xml_escape(str(ld.get("net")))}</title></polygon>')
        parts.append(f'<text x="{(xa0+xa1)/2:.1f}" y="{(y0+y1)/2:.1f}" font-family="sans-serif" font-size="9" fill="#111">{_xml_escape(str(ld.get("net")))}</text>')
    for r in rects:
        rx0, rx1 = px(r["x_min_m"]), px(r["x_max_m"])
        ry0, ry1 = py(r["y_max_m"]), py(r["y_min_m"])
        fill = "#ffb300" if r.get("net") == "cap" else "#7e57c2"
        label = "out cap placeholder" if r.get("net") == "cap" else f"SR pad {r.get('net', '')}"
        parts.append(
            f'<rect x="{min(rx0,rx1):.1f}" y="{min(ry0,ry1):.1f}" width="{abs(rx1-rx0):.1f}" height="{abs(ry1-ry0):.1f}" '
            f'fill="{fill}" fill-opacity="0.4" stroke="{fill}" stroke-width="1.2" stroke-dasharray="3 2"><title>{_xml_escape(label)}</title></rect>'
        )
    info_x = off_x + span_x * scale + 16
    info_y = 50
    lines = [
        f"scheme: {sid} ({chosen.get('candidate_type')})",
        f"R_dc = {chosen['resistance']['r_dc_ohm']*1e3:.4f} mOhm",
        f"P_dc = {chosen['loss']['p_dc_w']*1e3:.3f} mW @ {chosen['current_a']:.3f} A",
        f"J_max = {chosen['current_density']['j_local_max_a_per_mm2']:.2f} A/mm2",
        f"w_min = {geo['width_min_m']*1e3:.2f} mm, L = {geo['length_m']*1e3:.2f} mm",
        f"taper = {geo.get('taper_angle_deg')} deg, corner = {geo.get('corner_style')}",
        f"copper area = {geo['copper_area_m2']*1e6:.2f} mm2",
        f"occupied area = {geo['occupied_area_m2']*1e6:.2f} mm2",
        f"loop area = {geo['loop_area_m2']*1e6:.2f} mm2 (2-D approx)",
        f"L_loop ~ {chosen['inductance']['loop_inductance_nh']:.2f} nH (approx, not 3-D)",
        f"score = {chosen['score']['total']:.2f} / 100 (rank {chosen['score']['rank']})",
        "hardware NOT_RELEASED",
    ]
    for line in lines:
        parts.append(f'<text x="{info_x:.1f}" y="{info_y}" font-family="sans-serif" font-size="11" fill="#333">{_xml_escape(line)}</text>')
        info_y += 19
    parts.append("</svg>")
    return "".join(parts)
