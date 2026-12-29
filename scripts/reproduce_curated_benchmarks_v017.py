#!/usr/bin/env python
"""L0 reproduction and reproducibility triage of curated v016 benchmarks (V0.1.7).

Scope
-----
This script evaluates the **10 literature benchmark rows added in v016**
(``datasets/literature/curated_benchmark_points_v016.jsonl``) with the same
evidence caliber as the V0.1.6 reproduction record, without modifying any
dataset, old script or old artifact:

1. Reads the v016 curated JSONL and the core-loss Steinmetz dataset read-only.
   Dataset/document text hashes are LF-normalised (CRLF -> LF) so the same
   input bytes hash identically on Windows and POSIX checkouts.
2. For every one of the 10 rows, checks from the JSONL record itself whether
   the geometry / material / frequency / temperature / current inputs needed
   by the target quantity are present.  No parameter is guessed, back-filled
   from memory, or taken from a prior classification.
3. Numerically recomputes only the target that is complete in the record and
   is covered by PM-DOS's existing L0 closed-form capability: the Siemens 2022
   plated-through-hole via barrel DC resistance (8 mil drill, 0.7 mil
   plating, 82 mil board, rho = 1.724e-8 ohm-m).  The record annulus formula
   and ``planarmag.analytical.conductor.via_barrel_area`` /
   ``via_dc_resistance`` are evaluated and compared with the reported
   3.47 mohm and the record's curator recomputation 3.467 mohm.
4. For four rows with correct record-internal unit conversion / arithmetic,
   performs **only** those sanity checks and labels them ``UNIT_SANITY_ONLY``
   with ``target_quantity_reproduced = false``.  A sanity check is never
   counted as a reproduction of the target physical quantity.
5. Classifies the remaining rows as ``NEEDS_FEMM``, ``NEEDS_MAXWELL_3D`` or
   ``NOT_REPRODUCIBLE_MISSING_INPUTS`` with the missing inputs and reasons.
   Classification-only rows carry no numeric reproduction output.
6. Writes compact JSON and Markdown artifacts (default
   ``artifacts/validation``; override with ``--out-dir``).  No FEMM / Maxwell /
   thermal solver / experiment is run and no PDF is re-read.

Boundaries
----------
* ``hardware_status = NOT_RELEASED``.  These are research-only benchmark
  checks, not design rules, material data, error bounds, thermal validation
  or hardware release evidence.
* The single ``REPRODUCED_L0`` check covers only an ideal 1-D isothermal DC
  copper barrel with uniform current density and no pads/planes/skin effect
  or temperature dependence, exactly as scoped in the source record.
* The prior assessment in ``docs/research/curated_benchmarks_v016.md`` is
  cited for triage only (``used_as_reproduction = false``).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from planarmag.analytical.conductor import via_barrel_area, via_dc_resistance  # noqa: E402

SCHEMA = "pmdos_curated_benchmark_reproduction_v017"
SCHEMA_VERSION = "0.1.7"
RECORD_ID = "CURATED-BENCHMARK-L0-REPRO-V017"
TARGET_ID = "PM-DOS-V0.1.7"
HARDWARE_STATUS = "NOT_RELEASED"

OUTPUT_JSON_NAME = "curated_benchmark_reproduction_v017.json"
OUTPUT_MD_NAME = "curated_benchmark_reproduction_v017.md"
DEFAULT_OUT_DIR = ROOT / "artifacts" / "validation"

DATASETS = (("v016", "datasets/literature/curated_benchmark_points_v016.jsonl"),)
CORE_LOSS_DATASET_REL = "datasets/core_loss/steinmetz_parameters_v013.jsonl"
PRIOR_ASSESSMENT_DOCS = ("docs/research/curated_benchmarks_v016.md",)

# Status vocabulary (same caliber as V0.1.6).
STATUS_REPRODUCED_L0 = "REPRODUCED_L0"
STATUS_UNIT_SANITY_ONLY = "UNIT_SANITY_ONLY"
STATUS_NOT_REPRODUCIBLE = "NOT_REPRODUCIBLE_MISSING_INPUTS"
ALLOWED_STATUSES = (STATUS_REPRODUCED_L0, STATUS_UNIT_SANITY_ONLY, STATUS_NOT_REPRODUCIBLE)

# Classification vocabulary (same caliber as V0.1.6).
CLASS_IMMEDIATE_L0 = "IMMEDIATE_L0"
CLASS_NEEDS_FEMM = "NEEDS_FEMM"
CLASS_NEEDS_MAXWELL_3D = "NEEDS_MAXWELL_3D"
CLASS_NOT_REPRODUCIBLE = "NOT_REPRODUCIBLE_MISSING_INPUTS"
ALLOWED_CLASSIFICATIONS = (
    CLASS_IMMEDIATE_L0,
    CLASS_NEEDS_FEMM,
    CLASS_NEEDS_MAXWELL_3D,
    CLASS_NOT_REPRODUCIBLE,
)
CLASSIFICATION_LABELS = {
    CLASS_IMMEDIATE_L0: "可立即 L0",
    CLASS_NEEDS_FEMM: "需 FEMM",
    CLASS_NEEDS_MAXWELL_3D: "需 Maxwell/3D",
    CLASS_NOT_REPRODUCIBLE: "缺参数不可复现",
}
STATUS_LABELS = {
    STATUS_REPRODUCED_L0: "L0 闭式复现（仅限所声明的 1-D 公式范围）",
    STATUS_UNIT_SANITY_ONLY: "仅单位/记录内算术核对，目标物理量未复现",
    STATUS_NOT_REPRODUCIBLE: "缺参数/能力，不可复现（不编造输入）",
}

# Physical / numerical constants.
MIL_TO_M = 25.4e-6  # 1 mil = 0.001 inch = 25.4 um exactly
L0_REL_TOL = 1.0e-3  # pre-declared 0.1% tolerance vs rounded reported/curator values
ARITHMETIC_REL_TOL = 1.0e-9

CASE_LIN = "lin2026_asym_leakage_measured_600khz"
CASE_HU_FEA = "hu2001_planar_inductor_rac_fea_1mhz"
CASE_HU_ANALYTIC = "hu2001_planar_inductor_analytic_rac_error_23pct"
CASE_MENSOURI_RAC = "mensouri2025_matrix_secondary_rac_fea_300khz"
CASE_MENSOURI_LEAKAGE = "mensouri2025_matrix_integrated_leakage_fea_15p33uh"
CASE_PRAKASH = "prakash2026_planar_secondary_winding_loss_simulated_12p2w"
CASE_TAYLOR = "taylor2017_pcb_planar_2d_fea_error_21pct_5mhz"
CASE_SOUZA_TEMP = "souza2026_ptb_max_temperature_measured_operating_65p2c"
CASE_MUKHERJEE = "mukherjee2021_mv_planar_transformer_loss_predicted_55w"
CASE_SIEMENS = "siemens2022_via_barrel_dc_resistance_calc_3p47mohm"

EXPECTED_CASE_IDS = (
    CASE_LIN,
    CASE_HU_FEA,
    CASE_HU_ANALYTIC,
    CASE_MENSOURI_RAC,
    CASE_MENSOURI_LEAKAGE,
    CASE_PRAKASH,
    CASE_TAYLOR,
    CASE_SOUZA_TEMP,
    CASE_MUKHERJEE,
    CASE_SIEMENS,
)

SANITY_CASE_IDS = (CASE_HU_ANALYTIC, CASE_MENSOURI_RAC, CASE_SOUZA_TEMP, CASE_MUKHERJEE)
CLASSIFICATION_ONLY_CASE_IDS = (CASE_LIN, CASE_HU_FEA, CASE_MENSOURI_LEAKAGE, CASE_PRAKASH, CASE_TAYLOR)

LOCATION_HINTS: dict[str, str] = {
    CASE_LIN: "p.13 §5.1 (Fig. 16; Table 4 p.12; Table 1 p.4)",
    CASE_HU_FEA: "p.8 §IV design example (printed page 564)",
    CASE_HU_ANALYTIC: "p.8 §IV design example (printed page 564)",
    CASE_MENSOURI_RAC: "p.6 Table III",
    CASE_MENSOURI_LEAKAGE: "p.6 text (Fig. 13/14)",
    CASE_PRAKASH: "p.6 text",
    CASE_TAYLOR: "p.14 Discussion item 2 (Fig. 8b context)",
    CASE_SOUZA_TEMP: "p.9 Table 7",
    CASE_MUKHERJEE: "p.9 (report page 6; Table I p.6)",
    CASE_SIEMENS: "p.3 text (formula p.2-3)",
}

PRIOR_ASSESSMENT_DOC = PRIOR_ASSESSMENT_DOCS[0]


def _prior(location: str, finding: str) -> dict[str, Any]:
    return {
        "document": PRIOR_ASSESSMENT_DOC,
        "location": location,
        "finding": finding,
        "used_as_reproduction": False,
    }


# Triage metadata and full-reproduction gaps for the 10 v016 rows.  Numbers in
# a reproduced or sanity result always come from the JSONL record itself; these
# strings only record classification decisions and missing-input lists.
CASE_META: dict[str, dict[str, Any]] = {
    CASE_LIN: {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "status": STATUS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "copper_thickness_or_copper_weight",
            "track_width_and_winding_layout_dimensions",
            "asymmetric_winding_vertical_position_and_3d_winding_geometry",
            "measurement_temperature_c",
            "impedance_analyzer_model_fixture_and_shorting_details",
            "leakage_inductance_analytic_or_3d_fem_model_setup",
        ],
        "reason": (
            "目标 1.8 µH 是 380 V–12 V LLC 样机在 600 kHz、Fig. 5c 非对称装配（E core–气隙–绕组–E core）"
            "下实测正半周漏感（负半周 1.6 µH）。记录给出磁芯 PC200 EE22/12/16、1 mm 气隙、16:1 中心抽头、"
            "4 层 1.6 mm FR4、600 kHz 与测量条件（副边短路、滤波电容在路），但未给铜厚/铜重、线宽与版图、"
            "绕组在窗口中的垂直位置与完整 3-D 几何、测量温度与阻抗分析仪/夹具细节；仓库无漏感解析或 3-D 提取"
            "模型。完整复现需补齐几何/温度并用 Maxwell 3D 求解非对称漏感场；当前仅分类，未做数值复算。"
        ),
        "prior_assessment": _prior(
            "§5 #1",
            "不可直接（可作未来漏感/3-D FEA 目标）：缺铜厚/线宽且漏感随绕组在窗口内的位置/气隙边界变化，"
            "仓库无漏感解析/2-D 提取模型。",
        ),
    },
    CASE_HU_FEA: {
        "classification": CLASS_NEEDS_FEMM,
        "status": STATUS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "trace_width_and_winding_length",
            "absolute_copper_thickness_and_copper_conductivity",
            "exact_core_part_material_and_core_geometry",
            "temperature_c",
            "three_dimensional_trace_end_and_termination_geometry",
            "fea_mesh_boundary_and_excitation_setup",
        ],
        "reason": (
            "目标 0.655 mΩ 是 1 MHz 单匝 PCB 平面电感（100 nH、0.5 mm 基板、0.06 mm 磁芯气隙、导体厚 "
            "1.51 趋肤深度、7 A DC + 8 A pk-pk 纹波）的 FEA AC 电阻。记录缺走线宽度/长度、绝对铜厚与电导率、"
            "磁芯牌号/材质与完整磁芯几何、温度（temperature_c = null）与 FEA 网格/边界/激励设置；现有 FEMM "
            "2-D AC 探针仅验证单箔 10×0.5 mm、0–400 kHz、无磁芯/气隙，1 MHz 与有气隙/有限长走线均超域。"
            "需先补齐输入并扩展带气隙磁芯的 2-D FEMM AC 能力（3-D 端接/有限长效应另需 Maxwell 3D 核对）才能"
            "复现；当前仅分类。"
        ),
        "prior_assessment": _prior(
            "§5 #2",
            "部分可（需补假设，且超出当前 FEMM 探针已验证范围）：1 MHz/有气隙/有限长走线超域，缺线宽、"
            "电导率、磁芯牌号；0.655 mΩ 含气隙边缘磁通与 3-D 端接效应，不能由 L0 m=1 单板公式复算。",
        ),
    },
    CASE_HU_ANALYTIC: {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "status": STATUS_UNIT_SANITY_ONLY,
        "missing_inputs": [
            "paper_eq3_eq9_exact_expressions_and_spacing_parameter_s_definition",
            "trace_width_and_winding_length",
            "copper_conductivity_and_absolute_copper_thickness",
            "exact_core_part_material_and_gapped_core_3d_geometry",
            "temperature_c",
            "fringing_flux_analytic_model_or_fea_setup",
        ],
        "reason": (
            "目标 23% 是论文简化式(9) 快速估算相对其 FEA 0.655 mΩ 的偏差（闭式(3) 范围 2%–13%）。记录给出 "
            "0.80/0.738/0.667/0.655 mΩ 与整理者比值，可做记录内单位/比值 sanity（0.80/0.655 = 1.221、"
            "+22.14% 与 “about 23%” 在 1 个百分点内一致；12.67%/1.83% 与 13%/1.8% 对应，1.83% 略低于"
            "印刷区间下界 2%），但缺论文式(3)/(9) 具体表达式与 s 定义、走线宽/长、电导率、磁芯完整几何与"
            "温度，平台亦无 fringing 解析模型；目标 23% 未复现，sanity 不计为复现。"
        ),
        "prior_assessment": _prior(
            "§5 #3",
            "不可直接（可作未来 fringing 解析式的回归目标）：23% 是论文式(9) vs 其 FEA 的偏差，仓库 L0 无"
            "准分布气隙/边缘磁通公式与 s/g 定义，不能直接复算 23% 或 0.738 vs 0.667 mΩ。",
        ),
    },
    CASE_MENSOURI_RAC: {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "status": STATUS_UNIT_SANITY_ONLY,
        "missing_inputs": [
            "complete_five_leg_matrix_core_geometry_leg_diameters_and_window",
            "winding_turn_count_layers_and_parallel_branch_layout",
            "per_layer_copper_conductivity_and_temperature_c",
            "full_3d_winding_termination_and_via_geometry",
            "three_dimensional_solver_excitation_and_loss_mesh_setup",
            "secondary_winding_current_waveform_and_parallel_sharing_definition",
        ],
        "reason": (
            "目标 0.2 mΩ 为五柱集成漏感矩阵变压器（N49、10:1、300 kHz、270 V RMS、0.5 Ω 负载、0.105 mm 厚 × "
            "10 mm 宽、0.5 mm 中柱气隙）交错副边绕组的 Altair Flux 3D FEA AC 电阻。记录内 Table III 数值"
            "可做算术 sanity（分离 0.5 mΩ→交错 0.2 mΩ 降 60.0%；绕组损耗 2.99→1.79 W 降 40.13%；磁芯损耗 "
            "22.23→25.99 W 升 16.91%，与正文约 40%/60%/+17% 一致），但缺完整五柱磁芯尺寸、匝数/层数/并联"
            "支路与 3-D 绕组/端接几何、铜电导率与温度、3-D 求解设置；平台无五柱矩阵/3-D 涡流模型，目标 "
            "0.2 mΩ 未复现。"
        ),
        "prior_assessment": _prior(
            "§5 #4",
            "不可直接（3-D 矩阵变压器 FEA 基准）：需五柱矩阵磁芯 + 串联原边/并联副边 + 0.5 mm 气隙完整 3-D "
            "几何与材料；当前 FEMM 单箔 2-D 探针或 Maxwell 单块/双箔算例不能重建。",
        ),
    },
    CASE_MENSOURI_LEAKAGE: {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "status": STATUS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "complete_optimized_five_leg_core_geometry_fig13",
            "winding_turn_count_layers_and_3d_layout",
            "air_gap_and_winding_position_geometry",
            "copper_and_core_material_properties_at_temperature",
            "temperature_c",
            "3d_short_circuit_excitation_and_solver_setup",
        ],
        "reason": (
            "目标 15.33 µH 为优化后五柱集成漏感矩阵变压器（300 kHz、N49、10:1、绕组宽 7 mm、中柱气隙 "
            "0.35 mm，Fig. 13 几何）的 Altair Flux 3D 短路阻抗法 FEA 漏感。记录给出频率/匝比/材料/优化后"
            "绕组宽与气隙及基线 4.95 µH/目标 15 µH，但完整优化磁芯几何只在 Fig. 13（未列表）、缺匝数/层数/"
            "3-D 绕组及气隙位置、铜/磁芯属性与温度、3-D 激励/网格设置；仓库无漏感提取模型，需 Maxwell 3D "
            "重建后才能复现；当前仅分类。"
        ),
        "prior_assessment": _prior(
            "§5 #5",
            "不可直接：同 #4，15.33 µH 绑定未列表的 Fig. 13 优化五柱几何，仓库无漏感提取/3-D 矩阵变压器"
            "模型，仅作目标量级参考。",
        ),
    },
    CASE_PRAKASH: {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "status": STATUS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "per_layer_copper_thickness",
            "per_layer_track_width_length_and_layout",
            "winding_current_waveform_and_harmonic_spectrum",
            "core_geometry_material_parameters_and_air_gap_layout",
            "parallel_branch_current_sharing_and_termination_geometry",
            "simulation_loss_model_mesh_and_excitation_setup",
        ],
        "reason": (
            "目标 12.2 W 为 6 kW、800 V/50 V、615 kHz LLC DCX 平面变压器在 100 °C 绕组温度下副边 PCB 绕组"
            "损耗仿真值（两个 EI 合并四柱、8 层 PCB 四原边串联/四副边并联交错、气隙在中面；同页端接损耗约 "
            "18 W 另计，不含磁芯损耗）。记录给出频率、温度 100 °C、拓扑与 DMR59，但正文未列逐层铜厚、线宽/"
            "匝长/版图、绕组电流波形/谐波、并联支路均流、磁芯/气隙完整几何及仿真设置；平台无 3-D 多层绕组"
            "损耗模型，需补齐几何与激励后做 3-D 涡流/损耗仿真；当前仅分类。"
        ),
        "prior_assessment": _prior(
            "§5 #6",
            "不可直接（3-D 多层集成平面变压器损耗基准）：缺逐层铜厚/版图/损耗分项；12.2 W 只是副边绕组且"
            "端接另约 18 W，当前模型不能由输入直接得到 12.2 W。",
        ),
    },
    CASE_TAYLOR: {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "status": STATUS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "exact_turn_layout_trace_lengths_pitch_and_termination_geometry",
            "excitation_current_amplitude_and_waveform",
            "temperature_c",
            "absolute_measured_and_2d_fea_resistance_values_or_digitized_fig8b_curves",
            "measurement_fixture_contact_and_dielectric_stackup_details",
            "2d_and_3d_fem_boundary_mesh_and_excitation_setup",
        ],
        "reason": (
            "目标 21% 为 5 MHz 下 4 匝 2 层 PCB（35 µm 铜、3 mm 线宽、无磁芯；HP4294 实测 1 kHz–30 MHz、"
            "有效约 ≤8 MHz；2D 网格约 10 µm、3D 60 µm）2D FEA 相对实测铜损误差的曲线近似界（原文 “can "
            "reach more than 21% at 5MHz”，3D <5% @ f<6 MHz），不是单点表格值。记录缺完整匝长/节距/端接"
            "版图、激励电流（conditions 未列）、温度（null）、实测与 2D FEA 绝对电阻值或数字化 Fig. 8b "
            "数据及夹具/介质细节；无法由记录直接复算 21%，且 5 MHz 远超当前 FEMM 探针验证域，仅作 2-D 外推"
            "边界警示；当前仅分类。"
        ),
        "prior_assessment": _prior(
            "§5 #7",
            "不可直接对照（重要边界警示）：4 匝 2 层 35 µm、3 mm 线宽、无磁芯、5 MHz，远超 FEMM AC 探针"
            "验证域；21% 由误差曲线支持，非单点表格实测值。",
        ),
    },
    CASE_SOUZA_TEMP: {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "status": STATUS_UNIT_SANITY_ONLY,
        "missing_inputs": [
            "loss_breakdown_between_core_windings_and_other_components",
            "planar_transformer_thermal_network_or_thermal_fem",
            "thermocouple_location_attachment_and_measurement_uncertainty",
            "boundary_conditions_airflow_ambient_control_and_emissivity",
            "neighboring_component_heat_coupling_and_loss_map",
            "core_and_winding_material_thermal_properties_and_geometry_tolerances",
        ],
        "reason": (
            "目标 65.2 °C 为 PT-B 平面变压器在约 352.6 V / 83.9 W、160 kHz、23% 占空比运行点的实测最高"
            "（磁芯）温度（Tamb 27.0 °C；总损耗 10.4 W 为变换器输入减输出，未分解）。记录内可做算术 "
            "sanity（65.2−27.0 = 38.2 K 与整理者温升一致；94.3−83.9 = 10.4 W 与 total_loss_w 一致；"
            "83.9/94.3 = 88.97% 与记录 88.93% 相差 0.041 个百分点，属舍入范围），但缺磁芯/绕组损耗拆分、"
            "热网络/热仿真、热电偶位置与边界/气流/邻近器件热耦合；平台无平面变压器热模型，目标 65.2 °C "
            "未复现。"
        ),
        "prior_assessment": _prior(
            "§5 #8",
            "不可直接（热设计量级参考）：仓库无平面变压器热网络/CFD，只有过孔一维热阻；65.2 °C / 10.4 W "
            "为变换器级运行结果，损耗未分解为磁芯/绕组，不能由当前模型算出 65.2 °C。",
        ),
    },
    CASE_MUKHERJEE: {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "status": STATUS_UNIT_SANITY_ONLY,
        "missing_inputs": [
            "full_3d_planar_transformer_winding_and_core_geometry",
            "line_cycle_voltage_and_current_waveforms_and_harmonic_spectrum",
            "per_layer_trace_width_length_and_winding_termination_layout",
            "core_material_grade_and_steinmetz_igse_parameters_at_declared_temperature",
            "operating_temperature_c",
            "three_dimensional_maxwell_geometry_excitation_and_mesh_settings",
            "air_gap_geometry_and_dielectric_layout_details",
        ],
        "reason": (
            "目标 55 W 为 7.5 kW 三相模块（1000 V dc、200 kHz、1:1、30:30 匝、12 层、2 oz、EILP 102、"
            "5 mil RF775 聚酰亚胺、有气隙）每台平面变压器预测总损耗，由 3D Ansys Maxwell 涡流阻抗矩阵"
            "（200 kHz）+ 工频周期平均 iGSE 磁芯损耗 + 多谐波 Dowell 绕组损耗得到。记录可做分量相加 sanity"
            "（15 W 磁芯 + 40 W 导通 = 55 W），但缺完整 3-D 绕组/磁芯/气隙几何、工频周期电压/电流波形与谐波、"
            "每层走线宽/长/端接、磁芯牌号与温度相关的 iGSE/Steinmetz 参数、运行温度（null）与 3-D 求解设置；"
            "作者称预测与实验一致但无实测损耗数值；目标 55 W 预测未复现。"
        ),
        "prior_assessment": _prior(
            "§5 #9",
            "不可直接（高功率中压平面变压器损耗量级参考）：55 W 来自 3-D FEM 阻抗矩阵 + 多谐波 Dowell + "
            "工频周期平均 iGSE，缺完整 3-D 几何/电流波形/磁芯损耗参数且无实测损耗数字。",
        ),
    },
    CASE_SIEMENS: {
        "classification": CLASS_IMMEDIATE_L0,
        "status": STATUS_REPRODUCED_L0,
        "missing_inputs": [],
        "reason": (
            "记录显式给出 8 mil 钻孔、0.7 mil 镀铜、82 mil 板厚、铜电阻率 1.724e-8 Ω·m 与环形面积/电阻公式；"
            "以 L0 闭式 R = rho * L / [pi*((d/2)^2 - ((d-2*b)/2)^2)] = rho * L / via_barrel_area(d-2b, b) "
            "直接复算，与原文 3.47 mΩ 及记录整理者复算 3.467 mΩ 均在 0.1% 容差内一致。"
        ),
        "prior_assessment": _prior(
            "§5 #10",
            "可（L0 桶电阻公式直接复算）：孔径、镀层、板厚、电阻率全部显式；R = 3.467 mΩ 与原文 3.47 mΩ "
            "相差约 0.09%；与耦合桶模型解析 R_b 同型，可直接做 DC 桶电阻单元校核。",
        ),
    },
}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _reject_non_finite(token: str) -> None:
    raise ValueError(f"JSON constant {token!r} is not allowed")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_TEXT_CANONICAL_SUFFIXES = {".json", ".jsonl", ".md", ".txt", ".csv"}


def canonical_text_bytes(path: Path) -> bytes:
    """Read bytes with CRLF normalised to LF for text inputs (cross-platform stable hashes)."""
    path = Path(path)
    data = path.read_bytes()
    if path.suffix.lower() in _TEXT_CANONICAL_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    return data


# Backward-compatible private alias matching the v016 helper name.
_canonical_text_bytes = canonical_text_bytes


def canonical_text_sha256(path: Path) -> str:
    return _sha256_bytes(canonical_text_bytes(path))


def _file_info(path: Path) -> dict[str, Any]:
    data = canonical_text_bytes(path)
    return {"bytes": len(data), "sha256": _sha256_bytes(data)}


def _load_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            obj = json.loads(line, parse_constant=_reject_non_finite)
            if not isinstance(obj, dict):
                raise ValueError(f"{path}: line {line_no} is not a JSON object")
            rows.append(obj)
    return rows


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _isfinite_number(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value))


def _isfinite_positive(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value)) and float(value) > 0.0


def _isfinite_temperature_c(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value)) and float(value) > -273.15


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _rel_diff_pct(value: float, reference: float) -> float:
    return (value - reference) / reference * 100.0


def _merge_missing(*lists: list[str]) -> list[str]:
    merged: list[str] = []
    for items in lists:
        for item in items:
            if item not in merged:
                merged.append(item)
    return merged


def _conditions(record: dict[str, Any]) -> dict[str, Any]:
    cond = record.get("conditions")
    return cond if isinstance(cond, dict) else {}


def _provenance_missing(record: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for field in ("case_id", "page", "source_url", "quote", "pdf_sha256"):
        if field not in record or record[field] in (None, ""):
            missing.append(field)
    return missing


def _record_provenance_summary(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("provenance") if isinstance(row.get("provenance"), dict) else {}
    keys = (
        "source_type",
        "attachment_key",
        "zotero_key",
        "pdf_filename",
        "pdf_sha256",
        "page",
        "quote_normalization",
        "full_text_copied",
        "pdf_modified",
    )
    summary = {key: raw.get(key) for key in keys}
    summary["locator_matches_top_level"] = (
        raw.get("attachment_key") == row.get("attachment_key")
        and raw.get("zotero_key") == row.get("zotero_key")
        and raw.get("pdf_filename") == row.get("pdf_filename")
        and raw.get("pdf_sha256") == row.get("pdf_sha256")
        and raw.get("page") == row.get("page")
    )
    return summary


def _provenance(
    row: dict[str, Any],
    dataset_version: str,
    dataset_path: str,
    dataset_line: int,
    dataset_sha256: str,
) -> dict[str, Any]:
    record_prov = _record_provenance_summary(row)
    if not record_prov["locator_matches_top_level"]:
        raise ValueError(f"record provenance locator disagrees with top-level fields: {row.get('case_id')!r}")
    if record_prov.get("full_text_copied") is not False or record_prov.get("pdf_modified") is not False:
        raise ValueError(f"record provenance flags are not read-only/full_text_copied=false: {row.get('case_id')!r}")
    return {
        "case_id": row["case_id"],
        "dataset_version": dataset_version,
        "dataset_path": dataset_path,
        "dataset_line": dataset_line,
        "dataset_sha256": dataset_sha256,
        "source_title": row["title"],
        "year": row["year"],
        "source_kind": row["source_kind"],
        "topic": row["topic"],
        "quantity": row["quantity"],
        "doi": row["doi"],
        "source_url": row["source_url"],
        "zotero_key": row["zotero_key"],
        "attachment_key": row["attachment_key"],
        "pdf_filename": row["pdf_filename"],
        "pdf_sha256": row["pdf_sha256"],
        "page": row["page"],
        "location": LOCATION_HINTS.get(row["case_id"], f"p.{row['page']}"),
        "quote": row["quote"],
        "notes": row["notes"],
        "scope_limits": row["scope_limits"],
        "license_note": row["license_note"],
        "retrieved_at": row["retrieved_at"],
        "verification_status": row["verification_status"],
        "dataset_status": row["status"],
        "record_provenance": record_prov,
    }


def _reported(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "quantity": row["quantity"],
        "value": row["value"],
        "unit": row["unit"],
        "value_si": row["value_si"],
        "unit_si": row["unit_si"],
    }


# ---------------------------------------------------------------------------
# v016 #10 Siemens 2022: via barrel DC resistance 3.47 mohm (REPRODUCED_L0)
# ---------------------------------------------------------------------------


def reproduce_siemens_via_barrel(record: dict[str, Any]) -> dict[str, Any]:
    """Recompute the Siemens via-barrel DC resistance from JSONL record inputs only.

    Required record inputs (``conditions``): ``drill_diameter_mil`` (drill
    diameter d), ``plating_thickness_mil`` (barrel plating b),
    ``board_thickness_mil`` (barrel length L), ``copper_resistivity_ohm_m``
    (rho), plus the declared ``formula`` string.  Reported target value/unit
    (``mohm`` -> ``ohm``) is needed for comparison.  If any required input is
    absent or non-physical, no numeric result is produced and the status is
    ``NOT_REPRODUCIBLE_MISSING_INPUTS``.
    """
    conditions = _conditions(record)
    missing: list[str] = []
    numeric_fields = (
        ("drill_diameter_mil", "m", MIL_TO_M),
        ("plating_thickness_mil", "m", MIL_TO_M),
        ("board_thickness_mil", "m", MIL_TO_M),
        ("copper_resistivity_ohm_m", "ohm*m", 1.0),
    )
    si_values: dict[str, float] = {}
    for field, _si_unit, factor in numeric_fields:
        raw = conditions.get(field)
        if not _isfinite_positive(raw):
            missing.append(f"conditions.{field}")
        else:
            si_values[field] = float(raw) * factor

    formula = conditions.get("formula")
    if not _nonempty_str(formula):
        missing.append("conditions.formula")
    if (
        "drill_diameter_mil" in si_values
        and "plating_thickness_mil" in si_values
        and si_values["plating_thickness_mil"] * 2.0 >= si_values["drill_diameter_mil"]
    ):
        missing.append("plating_thickness_mil < drill_diameter_mil / 2")
    if record.get("unit") != "mohm" or record.get("unit_si") != "ohm":
        missing.append("unit==mohm/unit_si==ohm")
    if not _isfinite_positive(record.get("value")) or not _isfinite_positive(record.get("value_si")):
        missing.append("reported_value_mohm_and_ohm")
    elif abs(float(record["value_si"]) - float(record["value"]) * 1.0e-3) > 1.0e-9 * max(
        abs(float(record["value_si"])), abs(float(record["value"]) * 1.0e-3), 1.0e-30
    ):
        missing.append("reported_value_si_consistent_with_mohm")
    missing.extend(_provenance_missing(record))

    l0_formula = (
        "R = rho * L / A; A = pi * ((d_drill/2)^2 - ((d_drill - 2*b)/2)^2) "
        "= pi * b * (d_drill - b) = pi * b * (d_finished + b)"
    )
    if missing:
        return {
            "classification": CLASS_IMMEDIATE_L0,
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": {
                "resistance_reported": formula if isinstance(formula, str) else None,
                "l0_closed_form": l0_formula,
                "model_layer": "L0_THEORY_CLOSED_FORM_DC_COPPER_BARREL_ONLY",
            },
            "inputs": {"available_si": si_values, "missing_or_invalid": missing},
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": missing,
            "classification_reason": (
                "记录缺少或未通过校验的 L0 输入/公式/报告单位；按约束不补猜任何参数，不输出数值结果，"
                "状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS（UNVERIFIED）。"
            ),
            "limitations": [
                "No numeric reproduction attempted because at least one required record input is missing or invalid."
            ],
        }

    d_m = si_values["drill_diameter_mil"]
    b_m = si_values["plating_thickness_mil"]
    length_m = si_values["board_thickness_mil"]
    rho = si_values["copper_resistivity_ohm_m"]
    finished_d_m = d_m - 2.0 * b_m

    area_record_formula_m2 = math.pi * (d_m / 2.0) ** 2 - math.pi * ((d_m - 2.0 * b_m) / 2.0) ** 2
    area_barrel_m2 = via_barrel_area(finished_d_m, b_m)
    r_direct_ohm = rho * length_m / area_record_formula_m2
    r_helper_ohm = via_dc_resistance(finished_d_m, b_m, length_m, rho)
    area_abs_diff = abs(area_record_formula_m2 - area_barrel_m2)
    area_rel_diff = area_abs_diff / area_record_formula_m2
    helper_rel_diff = abs(r_direct_ohm - r_helper_ohm) / r_direct_ohm

    r_mohm = r_direct_ohm * 1.0e3
    reported_mohm = float(record["value"])
    reported_si_ohm = float(record["value_si"])
    abs_diff_mohm = r_mohm - reported_mohm
    rel_diff_pct = _rel_diff_pct(r_mohm, reported_mohm)
    within_tol_reported = abs(rel_diff_pct) / 100.0 <= L0_REL_TOL

    comparison: dict[str, Any] = {
        "reported_value_mohm": reported_mohm,
        "reported_value_si_ohm": reported_si_ohm,
        "reported_value_si_consistent": True,
        "abs_diff_mohm": abs_diff_mohm,
        "rel_diff_pct": rel_diff_pct,
        "within_tolerance": within_tol_reported,
        "tolerance_rel": L0_REL_TOL,
    }
    curator_raw = conditions.get("curator_recomputed_dc_resistance_mohm")
    curator_mohm: float | None = None
    curator_within_tol = True
    if _isfinite_positive(curator_raw):
        curator_mohm = float(curator_raw)
        curator_rel_diff_pct = _rel_diff_pct(r_mohm, curator_mohm)
        curator_within_tol = abs(curator_rel_diff_pct) / 100.0 <= L0_REL_TOL
        comparison.update(
            {
                "record_curator_recomputed_mohm": curator_mohm,
                "computed_minus_curator_mohm": r_mohm - curator_mohm,
                "computed_vs_curator_rel_diff_pct": curator_rel_diff_pct,
                "curator_within_tolerance": curator_within_tol,
                "record_curator_vs_reported_rel_diff_pct": _rel_diff_pct(curator_mohm, reported_mohm),
            }
        )

    area_identity_ok = area_rel_diff <= 1.0e-12
    helper_identity_ok = helper_rel_diff <= 1.0e-12
    tolerance_pass = bool(within_tol_reported and curator_within_tol and area_identity_ok and helper_identity_ok)

    reported_engineering: dict[str, Any] = {
        "drill_diameter_mil": float(conditions["drill_diameter_mil"]),
        "plating_thickness_mil": float(conditions["plating_thickness_mil"]),
        "board_thickness_mil": float(conditions["board_thickness_mil"]),
        "copper_resistivity_ohm_m": rho,
        "finished_inner_diameter_mil": float(conditions["drill_diameter_mil"]) - 2.0 * float(conditions["plating_thickness_mil"]),
        "curator_recomputed_dc_resistance_mohm": curator_mohm,
    }

    return {
        "classification": CLASS_IMMEDIATE_L0,
        "status": STATUS_REPRODUCED_L0,
        "formula": {
            "resistance_reported": formula,
            "l0_closed_form": l0_formula,
            "area_identity": (
                "pi * ((d_drill/2)^2 - ((d_drill - 2*b)/2)^2) == pi * b * (d_drill - b) == "
                "planarmag.analytical.conductor.via_barrel_area(d_drill - 2*b, b) "
                "(finished inner diameter = drill diameter - 2*plating; copper barrel only, no pads)"
            ),
            "resistance_helper_identity": (
                "planarmag.analytical.conductor.via_dc_resistance(d_finished, b, L, rho) "
                "== rho * L / A (same annular barrel area)"
            ),
            "model_layer": "L0_THEORY_CLOSED_FORM_DC_COPPER_BARREL_ONLY",
        },
        "inputs": {
            "record_fields": {
                "drill_diameter_mil": "conditions.drill_diameter_mil",
                "plating_thickness_mil": "conditions.plating_thickness_mil",
                "board_thickness_mil": "conditions.board_thickness_mil",
                "copper_resistivity_ohm_m": "conditions.copper_resistivity_ohm_m",
                "curator_recomputed_dc_resistance_mohm": "conditions.curator_recomputed_dc_resistance_mohm",
                "formula": "conditions.formula",
                "reported_value": "value / value_si (unit mohm / ohm)",
            },
            "reported_engineering": reported_engineering,
            "si": {
                "drill_diameter_m": d_m,
                "plating_thickness_m": b_m,
                "barrel_length_m": length_m,
                "copper_resistivity_ohm_m": rho,
                "finished_inner_diameter_m": finished_d_m,
            },
        },
        "outputs": {
            "finished_inner_diameter_m": finished_d_m,
            "area_record_formula_m2": area_record_formula_m2,
            "area_via_barrel_area_m2": area_barrel_m2,
            "area_mm2": area_record_formula_m2 * 1.0e6,
            "area_identity_abs_diff_m2": area_abs_diff,
            "area_identity_rel_diff": area_rel_diff,
            "area_identity_holds": area_identity_ok,
            "dc_resistance_ohm": r_direct_ohm,
            "dc_resistance_mohm": r_mohm,
            "dc_resistance_via_dc_resistance_ohm": r_helper_ohm,
            "helper_identity_rel_diff": helper_rel_diff,
            "helper_identity_holds": helper_identity_ok,
            "target_quantity_reproduced": True,
            "tolerance_check": "PASS" if tolerance_pass else "FAIL",
            "tolerance_definition": (
                "|relative difference vs reported mohm value (and record curator recomputation when present)| "
                "<= 0.1% and record-formula/PM-DOS via_barrel_area + via_dc_resistance identities verified"
            ),
        },
        "comparison_to_source": comparison,
        "missing_inputs": [],
        "classification_reason": (
            f"记录内 d_drill={float(conditions['drill_diameter_mil']):g} mil、"
            f"b={float(conditions['plating_thickness_mil']):g} mil、"
            f"L={float(conditions['board_thickness_mil']):g} mil、rho={rho:g} Ω·m、公式及报告值 "
            f"{reported_mohm:g} mΩ 齐全；用 L0 闭式 R = rho*L/A"
            "（A = pi*((d/2)^2 - ((d-2b)/2)^2) = via_barrel_area(d-2b, b)）直接复算，"
            f"得 {r_mohm:.6f} mΩ，对 {reported_mohm:g} mΩ 偏差 {rel_diff_pct:+.4f}%"
            + (
                f"，对整理者 {curator_mohm:g} mΩ 偏差 {comparison['computed_vs_curator_rel_diff_pct']:+.4f}%"
                if curator_mohm is not None
                else ""
            )
            + "，均在 0.1% 容差内。temperature_c 为 null 不阻塞：记录显式给出 rho，公式为等温 DC 桶电阻"
            "且原文明确忽略温度依赖；未推断或补造温度。"
        ),
        "limitations": [
            "仅复现一维理想直圆柱铜筒等温 DC 电阻闭式公式（均匀电流密度），不是板级/3-D 场仿真或热签核。",
            "不含焊盘/铜平面扩散、过孔阵列均流、趋肤/邻近效应、镀层粗糙度或温度修正；记录 temperature_c=null，"
            "计算只使用记录显式 rho=1.724e-8 Ω·m，未用默认温度/电导率替代任何缺失输入。",
            "厂商白皮书解析算例（非同行评审、非实测、非 FEA）；conditions 中另两个算例（8.8 µΩ、3.737 mΩ）"
            "未在本条复算（其几何仅编码在键名/notes，未作为独立数值字段给出）。",
            "单点仅作 DC 桶电阻解析 sanity check，不是设计规则、材料数据或硬件放行证据。",
        ],
    }


# ---------------------------------------------------------------------------
# v016 #3 Hu 2001 analytic error 23%: record-internal arithmetic sanity only
# ---------------------------------------------------------------------------


def _parse_fea_mohm_from_reference(reference: Any) -> float | None:
    if not isinstance(reference, str):
        return None
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*mohm", reference)
    if not match:
        return None
    value = float(match.group(1))
    return value if math.isfinite(value) and value > 0.0 else None


def sanity_hu2001_analytic(record: dict[str, Any]) -> dict[str, Any]:
    """Record-internal unit/ratio sanity for the Hu 2001 23% analytic-error row.

    Never reproduces the paper's 23% analytic formula-vs-FEA deviation; only
    checks the arithmetic of the four Rac numbers already printed in the record.
    """
    meta = CASE_META[CASE_HU_ANALYTIC]
    conditions = _conditions(record)
    missing: list[str] = []
    raw_numeric_fields = (
        "quick_estimate_mohm",
        "closed_form_with_gap_mohm",
        "closed_form_without_gap_mohm",
        "conductor_thickness_skin_depths",
        "core_air_gap_mm",
        "frequency_hz",
        "pcb_substrate_thickness_mm",
        "curator_quick_over_FEA_ratio",
    )
    for field in raw_numeric_fields:
        if not _isfinite_positive(conditions.get(field)):
            missing.append(f"conditions.{field}")
    fea_mohm = _parse_fea_mohm_from_reference(conditions.get("reference"))
    if fea_mohm is None:
        missing.append("conditions.reference_fea_mohm")
    error_range = conditions.get("closed_form_error_range_pct")
    range_ok = (
        isinstance(error_range, list)
        and len(error_range) == 2
        and all(_isfinite_positive(x) for x in error_range)
        and float(error_range[0]) <= float(error_range[1])
    )
    if not range_ok:
        missing.append("conditions.closed_form_error_range_pct")
    if record.get("unit") != "%" or record.get("unit_si") != "1":
        missing.append("unit==%/unit_si==1")
    if not _isfinite_positive(record.get("value")) or not _isfinite_positive(record.get("value_si")):
        missing.append("reported_value_percent_and_fraction")
    elif abs(float(record["value_si"]) - float(record["value"]) / 100.0) > 1.0e-12 * max(
        abs(float(record["value_si"])), abs(float(record["value"]) / 100.0), 1.0e-30
    ):
        missing.append("reported_value_si_consistent_with_percent")
    missing.extend(_provenance_missing(record))

    sanity_formula = {
        "sanity_scope": "Unit conversion and record-internal ratio/error arithmetic only; target analytic error is NOT reproduced.",
        "ratio_definition": "error_pct = (estimate_mohm - fea_mohm) / fea_mohm * 100",
        "percent_to_fraction": "value_fraction = value_percent / 100",
        "target_model": None,
    }
    if missing:
        return {
            "classification": meta["classification"],
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": sanity_formula,
            "inputs": {
                "available_conditions": {
                    key: conditions.get(key)
                    for key in (*raw_numeric_fields, "reference", "closed_form_error_range_pct")
                    if key in conditions
                },
                "missing_or_invalid": missing,
            },
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": _merge_missing(missing, meta["missing_inputs"]),
            "classification_reason": (
                "记录缺少或未通过校验的单位/比值 sanity 输入（或来源字段）；按约束不补猜，不输出任何数值，"
                "状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS。"
            ),
            "limitations": [
                "No unit/ratio sanity reported because at least one required record field is missing or invalid.",
                "Target analytic-vs-FEA error is not reproduced in any case.",
            ],
        }

    value_pct = float(record["value"])
    value_fraction = float(record["value_si"])
    quick = float(conditions["quick_estimate_mohm"])
    cf_without_gap = float(conditions["closed_form_without_gap_mohm"])
    cf_with_gap = float(conditions["closed_form_with_gap_mohm"])
    curator_ratio = float(conditions["curator_quick_over_FEA_ratio"])
    range_low = float(error_range[0])
    range_high = float(error_range[1])

    unit_consistent = abs(value_fraction - value_pct / 100.0) <= 1.0e-12 * max(
        abs(value_fraction), abs(value_pct / 100.0), 1.0e-30
    )
    quick_ratio = quick / fea_mohm
    quick_abs_error = quick - fea_mohm
    quick_rel_error_pct = _rel_diff_pct(quick, fea_mohm)
    cf_without_ratio = cf_without_gap / fea_mohm
    cf_without_rel_error_pct = _rel_diff_pct(cf_without_gap, fea_mohm)
    cf_with_gap_ratio = cf_with_gap / fea_mohm
    cf_with_gap_rel_error_pct = _rel_diff_pct(cf_with_gap, fea_mohm)

    curator_ratio_rel_diff_pct = _rel_diff_pct(quick_ratio, curator_ratio)
    curator_ratio_consistent = abs(curator_ratio_rel_diff_pct) <= 0.1  # 0.1% rounding tolerance for 1.221
    quick_error_abs_diff_pp = quick_rel_error_pct - value_pct
    quick_error_approx_consistent = abs(quick_error_abs_diff_pp) <= 1.0  # "about 23%" rounded to 1 pp
    without_gap_within_range = range_low - 1.0e-9 <= cf_without_rel_error_pct <= range_high + 1.0e-9
    with_gap_within_range = range_low - 1.0e-9 <= cf_with_gap_rel_error_pct <= range_high + 1.0e-9
    with_gap_below_range_pp = max(0.0, range_low - cf_with_gap_rel_error_pct)
    sanity_pass = bool(unit_consistent and curator_ratio_consistent and quick_error_approx_consistent and without_gap_within_range)

    return {
        "classification": meta["classification"],
        "status": STATUS_UNIT_SANITY_ONLY,
        "formula": sanity_formula,
        "inputs": {
            "record_fields": {
                "value": "value (percent, rounded 'about 23%' quick-estimate error)",
                "value_si": "value_si (fraction)",
                "quick_estimate_mohm": "conditions.quick_estimate_mohm",
                "closed_form_without_gap_mohm": "conditions.closed_form_without_gap_mohm",
                "closed_form_with_gap_mohm": "conditions.closed_form_with_gap_mohm",
                "fea_reference_mohm": "conditions.reference (parsed 'finite-element simulation: 0.655 mohm')",
                "curator_quick_over_FEA_ratio": "conditions.curator_quick_over_FEA_ratio",
                "closed_form_error_range_pct": "conditions.closed_form_error_range_pct",
            },
            "from_record": {
                "value_percent": value_pct,
                "value_si_fraction": value_fraction,
                "unit": record["unit"],
                "unit_si": record["unit_si"],
                "quick_estimate_mohm": quick,
                "closed_form_without_gap_mohm": cf_without_gap,
                "closed_form_with_gap_mohm": cf_with_gap,
                "fea_reference_mohm_parsed": fea_mohm,
                "dc_resistance_mohm": float(conditions.get("dc_resistance_mohm")) if _isfinite_positive(conditions.get("dc_resistance_mohm")) else None,
                "frequency_hz": float(conditions["frequency_hz"]),
                "core_air_gap_mm": float(conditions["core_air_gap_mm"]),
                "pcb_substrate_thickness_mm": float(conditions["pcb_substrate_thickness_mm"]),
                "conductor_thickness_skin_depths": float(conditions["conductor_thickness_skin_depths"]),
                "temperature_c": conditions.get("temperature_c"),
            },
        },
        "outputs": {
            "unit_sanity": {
                "value_percent": value_pct,
                "value_si_fraction": value_fraction,
                "record_value_si": value_fraction,
                "matches_record_value_si": unit_consistent,
            },
            "ratio_sanity": {
                "fea_reference_mohm_parsed": fea_mohm,
                "quick_over_fea_computed": quick_ratio,
                "record_curator_quick_over_fea_ratio": curator_ratio,
                "curator_ratio_rel_diff_pct": curator_ratio_rel_diff_pct,
                "curator_ratio_consistent": curator_ratio_consistent,
                "quick_abs_error_mohm": quick_abs_error,
                "quick_rel_error_pct_computed": quick_rel_error_pct,
                "reported_quick_error_pct_rounded": value_pct,
                "quick_error_abs_diff_pp": quick_error_abs_diff_pp,
                "quick_error_consistent_with_about_statement": quick_error_approx_consistent,
                "closed_form_without_gap_over_fea": cf_without_ratio,
                "closed_form_without_gap_rel_error_pct": cf_without_rel_error_pct,
                "closed_form_with_gap_over_fea": cf_with_gap_ratio,
                "closed_form_with_gap_rel_error_pct": cf_with_gap_rel_error_pct,
                "record_closed_form_error_range_pct": [range_low, range_high],
                "without_gap_within_record_range": without_gap_within_range,
                "with_gap_within_record_range": with_gap_within_range,
                "with_gap_below_range_low_pp": with_gap_below_range_pp,
                "note": (
                    "0.667/0.655 gives 1.83%, slightly below the printed range lower bound 2%; notes separately "
                    "quote 1.8%. The rounded record values are reported as-is and not silently adjusted."
                ),
            },
            "sanity_checks_pass": sanity_pass,
            "target_quantity_reproduced": False,
        },
        "comparison_to_source": {
            "unit_matches_record_value_si": unit_consistent,
            "curator_ratio_matches": curator_ratio_consistent,
            "quick_error_consistent_with_reported_about_value": quick_error_approx_consistent,
            "closed_form_without_gap_within_record_range": without_gap_within_range,
            "closed_form_with_gap_within_record_range": with_gap_within_range,
            "target_quantity_reproduced": False,
        },
        "missing_inputs": list(meta["missing_inputs"]),
        "classification_reason": (
            f"记录内可核对单位换算（{value_pct:g}% = {value_fraction:g}）与电阻比值：quick/FEA = "
            f"{quick:g}/{fea_mohm:g} = {quick_ratio:.6f}（相对 FEA 偏差 {quick_rel_error_pct:.4f}%，与记录 "
            f"{value_pct:g}% 相差 {abs(quick_error_abs_diff_pp):.4f} 个百分点）；闭式不含气隙 "
            f"{cf_without_gap:g}/{fea_mohm:g} → {cf_without_rel_error_pct:.4f}%"
            f"（记录区间 {range_low:g}%–{range_high:g}% 内：{without_gap_within_range}），含气隙 "
            f"{cf_with_gap:g}/{fea_mohm:g} → {cf_with_gap_rel_error_pct:.4f}%"
            f"（低于区间下界 {with_gap_below_range_pp:.4f} 个百分点，notes 另述 1.8%，未静默修改）。"
            "仅是记录内单位/比值算术 sanity，论文式(9)/(3) 与目标 23% 解析-vs-FEA 偏差未复现，"
            "且缺走线宽/长、电导率、磁芯完整几何与温度，故分类为 NOT_REPRODUCIBLE_MISSING_INPUTS。"
        ),
        "limitations": [
            "仅做记录内单位换算与 0.80/0.738/0.667/0.655 mΩ 比值/误差算术核对，不是目标 23% 的复现。",
            "未实现论文式(3)/(9) 或准分布气隙/边缘磁通解析模型；未使用任何记录外几何/电导率/温度。",
            "0.667/0.655 算得 1.83%，略低于记录印刷区间 2%–13% 的下界（notes 另述 1.8%），仅如实标注，不调参、不修改记录。",
            "文献单点仅作 research-only benchmark reference，不是通用误差上界或设计规则。",
        ],
    }


# ---------------------------------------------------------------------------
# v016 #4 Mensouri 2025 secondary Rac 0.2 mohm: record-internal arithmetic sanity only
# ---------------------------------------------------------------------------


def sanity_mensouri_rac(record: dict[str, Any]) -> dict[str, Any]:
    """Record-internal unit / Table III arithmetic sanity for the 3-D FEA Rac row."""
    meta = CASE_META[CASE_MENSOURI_RAC]
    conditions = _conditions(record)
    missing: list[str] = []
    numeric_fields = (
        "separate_winding_rac_mohm",
        "separate_winding_loss_w",
        "interleaved_winding_loss_w",
        "separate_core_loss_w",
        "interleaved_core_loss_w",
        "frequency_hz",
        "winding_thickness_mm",
        "winding_width_mm",
        "central_leg_air_gap_mm",
        "primary_voltage_rms_v",
        "load_resistance_ohm",
        "turns_ratio",
    )
    for field in numeric_fields:
        if not _isfinite_positive(conditions.get(field)):
            missing.append(f"conditions.{field}")
    if record.get("unit") != "mohm" or record.get("unit_si") != "ohm":
        missing.append("unit==mohm/unit_si==ohm")
    if not _isfinite_positive(record.get("value")) or not _isfinite_positive(record.get("value_si")):
        missing.append("reported_value_mohm_and_ohm")
    elif abs(float(record["value_si"]) - float(record["value"]) * 1.0e-3) > 1.0e-12 * max(
        abs(float(record["value_si"])), abs(float(record["value"]) * 1.0e-3), 1.0e-30
    ):
        missing.append("reported_value_si_consistent_with_mohm")
    missing.extend(_provenance_missing(record))

    sanity_formula = {
        "sanity_scope": "Unit conversion and record-internal Table III arithmetic only; 3-D FEA Rac is NOT reproduced.",
        "percentage_change": "(new - old) / old * 100",
        "mohm_to_ohm": "value_ohm = value_mohm * 1e-3",
        "target_model": None,
    }
    if missing:
        return {
            "classification": meta["classification"],
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": sanity_formula,
            "inputs": {
                "available_conditions": {
                    key: conditions.get(key)
                    for key in (*numeric_fields, "simulation", "core", "temperature_c")
                    if key in conditions
                },
                "missing_or_invalid": missing,
            },
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": _merge_missing(missing, meta["missing_inputs"]),
            "classification_reason": (
                "记录缺少或未通过校验的单位/Table III 算术 sanity 输入（或来源字段）；按约束不补猜，"
                "不输出任何数值，状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS。"
            ),
            "limitations": [
                "No unit/Table III arithmetic sanity reported because at least one required record field is missing or invalid.",
                "Target 3-D FEA secondary winding AC resistance is not reproduced in any case.",
            ],
        }

    value_mohm = float(record["value"])
    value_si_ohm = float(record["value_si"])
    unit_consistent = abs(value_si_ohm - value_mohm * 1.0e-3) <= 1.0e-12 * max(
        abs(value_si_ohm), abs(value_mohm * 1.0e-3), 1.0e-30
    )
    separate_rac = float(conditions["separate_winding_rac_mohm"])
    sep_wl = float(conditions["separate_winding_loss_w"])
    int_wl = float(conditions["interleaved_winding_loss_w"])
    sep_cl = float(conditions["separate_core_loss_w"])
    int_cl = float(conditions["interleaved_core_loss_w"])

    rac_reduction_pct = (separate_rac - value_mohm) / separate_rac * 100.0
    winding_loss_reduction_pct = (sep_wl - int_wl) / sep_wl * 100.0
    core_loss_change_pct = (int_cl - sep_cl) / sep_cl * 100.0
    sanity_pass = bool(unit_consistent and value_mohm > 0.0 and separate_rac > 0.0)

    return {
        "classification": meta["classification"],
        "status": STATUS_UNIT_SANITY_ONLY,
        "formula": sanity_formula,
        "inputs": {
            "record_fields": {
                "value": "value (mohm, interleaved secondary winding Rac)",
                "value_si": "value_si (ohm)",
                "separate_winding_rac_mohm": "conditions.separate_winding_rac_mohm",
                "separate_winding_loss_w": "conditions.separate_winding_loss_w",
                "interleaved_winding_loss_w": "conditions.interleaved_winding_loss_w",
                "separate_core_loss_w": "conditions.separate_core_loss_w",
                "interleaved_core_loss_w": "conditions.interleaved_core_loss_w",
            },
            "from_record": {
                "interleaved_winding_rac_mohm": value_mohm,
                "interleaved_winding_rac_ohm": value_si_ohm,
                "separate_winding_rac_mohm": separate_rac,
                "separate_winding_loss_w": sep_wl,
                "interleaved_winding_loss_w": int_wl,
                "separate_core_loss_w": sep_cl,
                "interleaved_core_loss_w": int_cl,
                "frequency_hz": float(conditions["frequency_hz"]),
                "turns_ratio": float(conditions["turns_ratio"]),
                "winding_thickness_mm": float(conditions["winding_thickness_mm"]),
                "winding_width_mm": float(conditions["winding_width_mm"]),
                "central_leg_air_gap_mm": float(conditions["central_leg_air_gap_mm"]),
                "primary_voltage_rms_v": float(conditions["primary_voltage_rms_v"]),
                "load_resistance_ohm": float(conditions["load_resistance_ohm"]),
                "temperature_c": conditions.get("temperature_c"),
                "simulation": conditions.get("simulation"),
            },
        },
        "outputs": {
            "unit_sanity": {
                "interleaved_winding_rac_mohm": value_mohm,
                "interleaved_winding_rac_ohm": value_si_ohm,
                "record_value_si_ohm": value_si_ohm,
                "matches_record_value_si": unit_consistent,
            },
            "table_iii_arithmetic": {
                "separate_winding_rac_mohm": separate_rac,
                "interleaved_winding_rac_mohm": value_mohm,
                "rac_reduction_pct": rac_reduction_pct,
                "separate_winding_loss_w": sep_wl,
                "interleaved_winding_loss_w": int_wl,
                "winding_loss_reduction_pct": winding_loss_reduction_pct,
                "separate_core_loss_w": sep_cl,
                "interleaved_core_loss_w": int_cl,
                "core_loss_change_pct": core_loss_change_pct,
                "note": (
                    "Arithmetic from Table III record values only (60.0% Rac reduction, 40.13% winding-loss "
                    "reduction, +16.91% core-loss change, matching the rounded ~60%/~40%/+17% quoted in "
                    "notes/curation). Does not reproduce the 3-D FEA values themselves."
                ),
            },
            "sanity_checks_pass": sanity_pass,
            "target_quantity_reproduced": False,
        },
        "comparison_to_source": {
            "unit_matches_record_value_si": unit_consistent,
            "rac_reduction_pct_from_record": rac_reduction_pct,
            "winding_loss_reduction_pct_from_record": winding_loss_reduction_pct,
            "core_loss_change_pct_from_record": core_loss_change_pct,
            "target_quantity_reproduced": False,
        },
        "missing_inputs": list(meta["missing_inputs"]),
        "classification_reason": (
            f"记录内可核对单位换算 {value_mohm:g} mΩ = {value_si_ohm:g} Ω 与 Table III 算术：分离→交错副边 "
            f"Rac {separate_rac:g}→{value_mohm:g} mΩ 降 {rac_reduction_pct:.4f}%；绕组损耗 {sep_wl:g}→"
            f"{int_wl:g} W 降 {winding_loss_reduction_pct:.4f}%；磁芯损耗 {sep_cl:g}→{int_cl:g} W 变化 "
            f"{core_loss_change_pct:+.4f}%（与正文约 40%/60%/+17% 一致）。这只是记录内算术 sanity；目标 "
            "0.2 mΩ 为 Altair Flux 3D FEA 结果，缺完整五柱磁芯/绕组/端接 3-D 几何、匝数/并联支路、铜电导率"
            "与温度、3-D 求解设置，平台无 3-D 矩阵变压器模型，未复现，分类 NEEDS_MAXWELL_3D。"
        ),
        "limitations": [
            "仅核对记录内单位换算与 Table III 数值的百分比变化，不是目标 0.2 mΩ（3-D FEA 副边 Rac）的复现。",
            "未运行 Altair Flux / Maxwell / FEMM；未推断缺失的五柱磁芯尺寸、匝数/层数/并联支路或温度。",
            "百分比为按表内四舍五入值（0.5/0.2 mohm、2.99/1.79 W、22.23/25.99 W）的算术结果，"
            "保留 4 位小数不代表源数据精度。",
            "文献单点（仅 FEA、无样机实测）仅作 research-only benchmark reference，不是设计规则或误差界。",
        ],
    }


# ---------------------------------------------------------------------------
# v016 #8 Souza 2026 PT-B max temperature 65.2 degC: record-internal sanity only
# ---------------------------------------------------------------------------


def sanity_souza_temperature(record: dict[str, Any]) -> dict[str, Any]:
    """Record-internal unit / power-balance / rise sanity for the 65.2 degC thermal row."""
    meta = CASE_META[CASE_SOUZA_TEMP]
    conditions = _conditions(record)
    missing: list[str] = []
    if not _isfinite_temperature_c(record.get("value")) or not _isfinite_temperature_c(record.get("value_si")):
        missing.append("reported_temperature_c")
    if record.get("unit") != "degC" or record.get("unit_si") != "degC":
        missing.append("unit==degC/unit_si==degC")
    if not _isfinite_temperature_c(conditions.get("ambient_temperature_c")):
        missing.append("conditions.ambient_temperature_c")
    if not _isfinite_temperature_c(conditions.get("temperature_c")):
        missing.append("conditions.temperature_c")
    if "temperature_c" in conditions and _isfinite_temperature_c(conditions.get("temperature_c")) and _isfinite_temperature_c(record.get("value")):
        if abs(float(conditions["temperature_c"]) - float(record["value"])) > 1.0e-9 * max(
            abs(float(conditions["temperature_c"])), abs(float(record["value"])), 1.0
        ):
            missing.append("conditions.temperature_c==value")
    for field in (
        "input_power_w",
        "output_power_w",
        "total_loss_w",
        "efficiency_pct",
        "frequency_hz",
        "duty_cycle_pct",
        "input_voltage_v",
        "output_voltage_v",
    ):
        if not _isfinite_positive(conditions.get(field)):
            missing.append(f"conditions.{field}")
    if not _isfinite_number(conditions.get("curator_rise_above_ambient_k")):
        missing.append("conditions.curator_rise_above_ambient_k")
    if _isfinite_temperature_c(record.get("value")) and _isfinite_temperature_c(record.get("value_si")):
        if abs(float(record["value_si"]) - float(record["value"])) > 1.0e-9 * max(
            abs(float(record["value_si"])), abs(float(record["value"])), 1.0
        ):
            missing.append("reported_value_si_consistent_with_degC")
    missing.extend(_provenance_missing(record))

    sanity_formula = {
        "sanity_scope": "Unit conversion, power balance, efficiency and temperature-rise arithmetic only; thermal target is NOT reproduced.",
        "temperature_rise": "rise_K = value_degC - ambient_temperature_c",
        "power_balance": "computed_total_loss_w = input_power_w - output_power_w",
        "efficiency": "efficiency_pct = output_power_w / input_power_w * 100",
        "target_model": None,
    }
    if missing:
        return {
            "classification": meta["classification"],
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": sanity_formula,
            "inputs": {
                "available_conditions": {
                    key: conditions.get(key)
                    for key in (
                        "ambient_temperature_c",
                        "temperature_c",
                        "curator_rise_above_ambient_k",
                        "input_power_w",
                        "output_power_w",
                        "total_loss_w",
                        "efficiency_pct",
                        "frequency_hz",
                        "duty_cycle_pct",
                        "input_voltage_v",
                        "output_voltage_v",
                    )
                    if key in conditions
                },
                "missing_or_invalid": missing,
            },
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": _merge_missing(missing, meta["missing_inputs"]),
            "classification_reason": (
                "记录缺少或未通过校验的单位/功率/温升 sanity 输入（或来源字段）；按约束不补猜，不输出任何"
                "数值，状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS。"
            ),
            "limitations": [
                "No unit/power/temperature-rise sanity reported because at least one required record field is missing or invalid.",
                "Target measured maximum temperature is not reproduced in any case.",
            ],
        }

    temperature_c = float(record["value"])
    temperature_si_c = float(record["value_si"])
    ambient_c = float(conditions["ambient_temperature_c"])
    curator_rise_k = float(conditions["curator_rise_above_ambient_k"])
    pin = float(conditions["input_power_w"])
    pout = float(conditions["output_power_w"])
    total_loss_w = float(conditions["total_loss_w"])
    efficiency_recorded_pct = float(conditions["efficiency_pct"])

    unit_consistent = abs(temperature_si_c - temperature_c) <= 1.0e-12 * max(abs(temperature_si_c), abs(temperature_c), 1.0)
    rise_k = temperature_c - ambient_c
    rise_consistent = abs(rise_k - curator_rise_k) <= 1.0e-9 * max(abs(rise_k), abs(curator_rise_k), 1.0)
    power_balance_w = pin - pout
    power_balance_consistent = abs(power_balance_w - total_loss_w) <= 0.05  # half of 0.1 W printed resolution
    efficiency_computed_pct = pout / pin * 100.0
    efficiency_diff_pp = efficiency_computed_pct - efficiency_recorded_pct
    efficiency_consistent = abs(efficiency_diff_pp) <= 0.1  # 0.1 W rounded power inputs -> <= 0.1 pp
    sanity_pass = bool(unit_consistent and rise_consistent and power_balance_consistent and efficiency_consistent)

    return {
        "classification": meta["classification"],
        "status": STATUS_UNIT_SANITY_ONLY,
        "formula": sanity_formula,
        "inputs": {
            "record_fields": {
                "value": "value (degC, PT-B max core temperature)",
                "value_si": "value_si (degC)",
                "ambient_temperature_c": "conditions.ambient_temperature_c",
                "curator_rise_above_ambient_k": "conditions.curator_rise_above_ambient_k",
                "input_power_w": "conditions.input_power_w",
                "output_power_w": "conditions.output_power_w",
                "total_loss_w": "conditions.total_loss_w",
                "efficiency_pct": "conditions.efficiency_pct",
            },
            "from_record": {
                "temperature_c": temperature_c,
                "temperature_si_c": temperature_si_c,
                "ambient_temperature_c": ambient_c,
                "curator_rise_above_ambient_k": curator_rise_k,
                "input_power_w": pin,
                "output_power_w": pout,
                "total_loss_w": total_loss_w,
                "efficiency_pct_recorded": efficiency_recorded_pct,
                "frequency_hz": float(conditions["frequency_hz"]),
                "duty_cycle_pct": float(conditions["duty_cycle_pct"]),
                "input_voltage_v": float(conditions["input_voltage_v"]),
                "output_voltage_v": float(conditions["output_voltage_v"]),
            },
        },
        "outputs": {
            "unit_sanity": {
                "temperature_c": temperature_c,
                "temperature_si_c": temperature_si_c,
                "record_value_si_c": temperature_si_c,
                "matches_record_value_si": unit_consistent,
            },
            "temperature_rise_sanity": {
                "computed_rise_k": rise_k,
                "record_curator_rise_k": curator_rise_k,
                "abs_diff_k": rise_k - curator_rise_k,
                "rise_matches_record_curator": rise_consistent,
            },
            "power_balance_sanity": {
                "input_power_w": pin,
                "output_power_w": pout,
                "computed_total_loss_w": power_balance_w,
                "record_total_loss_w": total_loss_w,
                "abs_diff_w": power_balance_w - total_loss_w,
                "power_balance_consistent_within_rounding": power_balance_consistent,
                "rounding_tolerance_w": 0.05,
                "note": "Converter-level input minus output loss only; not separated into core and winding loss.",
            },
            "efficiency_sanity": {
                "computed_efficiency_pct": efficiency_computed_pct,
                "record_efficiency_pct": efficiency_recorded_pct,
                "diff_pp": efficiency_diff_pp,
                "efficiency_consistent_within_rounding": efficiency_consistent,
                "rounding_tolerance_pp": 0.1,
            },
            "sanity_checks_pass": sanity_pass,
            "target_quantity_reproduced": False,
        },
        "comparison_to_source": {
            "unit_matches_record_value_si": unit_consistent,
            "temperature_rise_matches_record_curator": rise_consistent,
            "power_balance_matches_record_total_loss": power_balance_consistent,
            "efficiency_matches_record_within_rounding": efficiency_consistent,
            "target_quantity_reproduced": False,
        },
        "missing_inputs": list(meta["missing_inputs"]),
        "classification_reason": (
            f"记录内可核对单位换算 {temperature_c:g} °C = {temperature_si_c:g} °C 与算术：温升 "
            f"{temperature_c:g} − {ambient_c:g} = {rise_k:g} K（记录整理者 {curator_rise_k:g} K，差 "
            f"{abs(rise_k - curator_rise_k):.3e} K）；Pin − Pout = {pin:g} − {pout:g} = {power_balance_w:.4f} W"
            f"（记录 total_loss_w {total_loss_w:g} W，差 {abs(power_balance_w - total_loss_w):.3e} W）；"
            f"效率 {pout:g}/{pin:g} = {efficiency_computed_pct:.4f}%（记录 {efficiency_recorded_pct:g}%，"
            f"差 {efficiency_diff_pp:+.4f} 个百分点，舍入范围内）。这只是记录内算术 sanity；目标 65.2 °C "
            "为实测最高（磁芯）温度，缺磁芯/绕组损耗拆分、热电偶位置/不确定度、边界/气流/邻近器件热耦合与"
            "平面变压器热模型，未复现，分类 NOT_REPRODUCIBLE_MISSING_INPUTS。"
        ),
        "limitations": [
            "仅核对记录内单位换算、温升、变换器级功率差与效率舍入一致性，不是目标 65.2 °C 温度的复现。",
            "总损耗 10.4 W 是变换器输入减输出（含其他器件），不是磁芯/绕组损耗拆分；温度是单原型单工况实测，"
            "热电偶位置与方法未详述。",
            "未运行热网络/CFD/FEA；未推断缺失的损耗分解、边界条件或热阻参数。",
            "记录 Table 7 表头把 Tmax 误标为 environmental temperature（正文明确为磁芯/最高温度）；本记录只按"
            "正文与记录数值做算术核对。",
        ],
    }


# ---------------------------------------------------------------------------
# v016 #9 Mukherjee 2021 predicted loss 55 W: record-internal component-sum sanity only
# ---------------------------------------------------------------------------


def sanity_mukherjee_loss(record: dict[str, Any]) -> dict[str, Any]:
    """Record-internal component-sum / unit sanity for the 55 W predicted loss row."""
    meta = CASE_META[CASE_MUKHERJEE]
    conditions = _conditions(record)
    missing: list[str] = []
    if record.get("unit") != "W" or record.get("unit_si") != "W":
        missing.append("unit==W/unit_si==W")
    if not _isfinite_positive(record.get("value")) or not _isfinite_positive(record.get("value_si")):
        missing.append("reported_value_w")
    elif abs(float(record["value_si"]) - float(record["value"])) > 1.0e-12 * max(
        abs(float(record["value_si"])), abs(float(record["value"])), 1.0e-30
    ):
        missing.append("reported_value_si_consistent_with_w")
    for field in (
        "predicted_core_loss_w",
        "predicted_conduction_loss_w",
        "frequency_hz",
        "copper_thickness_oz",
        "turns_ratio",
    ):
        if not _isfinite_positive(conditions.get(field)):
            missing.append(f"conditions.{field}")
    for field in ("core", "loss_model", "converter", "turns"):
        if not _nonempty_str(conditions.get(field)):
            missing.append(f"conditions.{field}")
    if "temperature_c" not in conditions:
        missing.append("conditions.temperature_c")
    missing.extend(_provenance_missing(record))

    sanity_formula = {
        "sanity_scope": "Unit conversion and sum of the two reported loss components only; predicted 3-D FEM/iGSE/Dowell loss is NOT reproduced.",
        "component_sum": "sum_w = predicted_core_loss_w + predicted_conduction_loss_w",
        "target_model": None,
    }
    if missing:
        return {
            "classification": meta["classification"],
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": sanity_formula,
            "inputs": {
                "available_conditions": {
                    key: conditions.get(key)
                    for key in (
                        "predicted_core_loss_w",
                        "predicted_conduction_loss_w",
                        "frequency_hz",
                        "copper_thickness_oz",
                        "turns_ratio",
                        "core",
                        "loss_model",
                        "turns",
                        "temperature_c",
                    )
                    if key in conditions
                },
                "missing_or_invalid": missing,
            },
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": _merge_missing(missing, meta["missing_inputs"]),
            "classification_reason": (
                "记录缺少或未通过校验的单位/损耗分量 sanity 输入（或来源字段）；按约束不补猜，不输出任何"
                "数值，状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS。"
            ),
            "limitations": [
                "No unit/component-sum sanity reported because at least one required record field is missing or invalid.",
                "Target predicted transformer loss is not reproduced in any case.",
            ],
        }

    reported_w = float(record["value"])
    reported_si_w = float(record["value_si"])
    core_loss_w = float(conditions["predicted_core_loss_w"])
    conduction_loss_w = float(conditions["predicted_conduction_loss_w"])
    unit_consistent = abs(reported_si_w - reported_w) <= 1.0e-12 * max(abs(reported_si_w), abs(reported_w), 1.0e-30)
    sum_w = core_loss_w + conduction_loss_w
    diff_w = sum_w - reported_w
    sum_consistent = abs(diff_w) <= 1.0e-9 * max(abs(sum_w), abs(reported_w), 1e-30)
    sanity_pass = bool(unit_consistent and sum_consistent)

    return {
        "classification": meta["classification"],
        "status": STATUS_UNIT_SANITY_ONLY,
        "formula": sanity_formula,
        "inputs": {
            "record_fields": {
                "value": "value (W, predicted transformer total loss)",
                "value_si": "value_si (W)",
                "predicted_core_loss_w": "conditions.predicted_core_loss_w",
                "predicted_conduction_loss_w": "conditions.predicted_conduction_loss_w",
                "temperature_c": "conditions.temperature_c",
            },
            "from_record": {
                "predicted_total_loss_w": reported_w,
                "predicted_total_loss_si_w": reported_si_w,
                "predicted_core_loss_w": core_loss_w,
                "predicted_conduction_loss_w": conduction_loss_w,
                "frequency_hz": float(conditions["frequency_hz"]),
                "copper_thickness_oz": float(conditions["copper_thickness_oz"]),
                "turns_ratio": float(conditions["turns_ratio"]),
                "core": conditions["core"],
                "loss_model": conditions["loss_model"],
                "turns": conditions["turns"],
                "temperature_c": conditions.get("temperature_c"),
            },
        },
        "outputs": {
            "unit_sanity": {
                "predicted_total_loss_w": reported_w,
                "predicted_total_loss_si_w": reported_si_w,
                "record_value_si_w": reported_si_w,
                "matches_record_value_si": unit_consistent,
            },
            "loss_component_sum_sanity": {
                "predicted_core_loss_w": core_loss_w,
                "predicted_conduction_loss_w": conduction_loss_w,
                "sum_w": sum_w,
                "reported_total_w": reported_w,
                "sum_minus_reported_w": diff_w,
                "sum_matches_reported_total": sum_consistent,
                "note": (
                    "Adds the two reported loss components only (15 W core + 40 W conduction = 55 W in this row); "
                    "does not reproduce the iGSE / Dowell / 3-D Maxwell loss prediction."
                ),
            },
            "sanity_checks_pass": sanity_pass,
            "target_quantity_reproduced": False,
        },
        "comparison_to_source": {
            "unit_matches_record_value_si": unit_consistent,
            "component_sum_matches_reported_total": sum_consistent,
            "target_quantity_reproduced": False,
        },
        "missing_inputs": list(meta["missing_inputs"]),
        "classification_reason": (
            f"记录内可核对单位换算 {reported_w:g} W = {reported_si_w:g} W 与分量相加：磁芯 "
            f"{core_loss_w:g} W + 导通 {conduction_loss_w:g} W = {sum_w:g} W（记录总值 {reported_w:g} W，"
            f"差 {diff_w:.3e} W）。这只是记录内算术 sanity；目标 55 W 为 3D Maxwell 阻抗矩阵 + 工频周期"
            "平均 iGSE + 多谐波 Dowell 的预测值，缺完整 3-D 绕组/磁芯/气隙几何、工频周期波形/谐波、每层走线"
            "与端接、磁芯牌号与温度相关损耗参数、运行温度（null）和 3-D 求解设置，且无实测损耗数字，未复现，"
            "分类 NEEDS_MAXWELL_3D。"
        ),
        "limitations": [
            "仅核对单位换算与记录内两个损耗分量相加（15 W + 40 W），不是目标 55 W 预测值的复现。",
            "未运行 Maxwell / FEMM / iGSE / Dowell 多谐波模型；未推断缺失的 3-D 几何、波形、磁芯牌号/温度相关参数或运行温度。",
            "记录无实测损耗数值，作者“与实验一致”为文字陈述，本记录不把它当作实测证据。",
            "中压隔离设计、NREL 会议预印本、单工作点；仅作 research-only benchmark reference，不是设计规则。",
        ],
    }


# ---------------------------------------------------------------------------
# Classification-only cases
# ---------------------------------------------------------------------------


def classify_case(record: dict[str, Any]) -> dict[str, Any]:
    """Return a classification-only entry (no solver run, no fabricated outputs)."""
    case_id = record["case_id"]
    meta = CASE_META.get(case_id)
    if meta is None:
        raise KeyError(f"no classification metadata for curated case_id {case_id!r}")
    if case_id not in CLASSIFICATION_ONLY_CASE_IDS:
        raise KeyError(f"case_id {case_id!r} is not handled by classify_case")
    return {
        "classification": meta["classification"],
        "status": STATUS_NOT_REPRODUCIBLE,
        "formula": None,
        "inputs": None,
        "outputs": None,
        "comparison_to_source": None,
        "missing_inputs": list(meta["missing_inputs"]),
        "classification_reason": meta["reason"],
        "limitations": [
            "Classification only in V0.1.7; no FEMM / Maxwell / thermal solver / experiment was run and no numeric reproduction is claimed.",
            "Prior assessment findings (docs/research/curated_benchmarks_v016.md §5) are cited for triage only and are not counted as reproduction.",
        ],
    }


def build_case(
    row: dict[str, Any],
    dataset_version: str,
    dataset_path: str,
    dataset_line: int,
    dataset_sha256: str,
) -> dict[str, Any]:
    case_id = row["case_id"]
    meta = CASE_META.get(case_id)
    if meta is None:
        raise KeyError(f"no classification metadata for curated case_id {case_id!r}")
    provenance = _provenance(row, dataset_version, dataset_path, dataset_line, dataset_sha256)
    if case_id == CASE_SIEMENS:
        body = reproduce_siemens_via_barrel(row)
        run_in_record = True
    elif case_id == CASE_HU_ANALYTIC:
        body = sanity_hu2001_analytic(row)
        run_in_record = True
    elif case_id == CASE_MENSOURI_RAC:
        body = sanity_mensouri_rac(row)
        run_in_record = True
    elif case_id == CASE_SOUZA_TEMP:
        body = sanity_souza_temperature(row)
        run_in_record = True
    elif case_id == CASE_MUKHERJEE:
        body = sanity_mukherjee_loss(row)
        run_in_record = True
    else:
        body = classify_case(row)
        run_in_record = False
    body["prior_assessment"] = copy.deepcopy(meta["prior_assessment"])
    body["run_in_this_record"] = run_in_record
    return {
        "case_id": case_id,
        "case_ref": f"{dataset_version}#{dataset_line}",
        "dataset_version": dataset_version,
        "dataset_line": dataset_line,
        "reported": _reported(row),
        "provenance": provenance,
        **body,
    }


def _core_loss_info(core_loss_path: Path) -> dict[str, Any]:
    if not core_loss_path.is_file():
        return {"path": CORE_LOSS_DATASET_REL, "available": False}
    data = canonical_text_bytes(core_loss_path)
    rows = _load_jsonl_rows(core_loss_path)
    materials = sorted({str(row.get("material")) for row in rows if row.get("material") is not None})
    return {
        "path": CORE_LOSS_DATASET_REL,
        "available": True,
        "bytes": len(data),
        "sha256": _sha256_bytes(data),
        "row_count": len(rows),
        "materials_available": materials,
        "material_lookup_performed": False,
        "note": (
            "Read-only completeness/hash check only. No v016 row supplies a complete material + temperature + "
            "B(t)/frequency point that could be recomputed with the Steinmetz dataset, so no material parameter "
            "was selected, fitted or added."
        ),
    }


def build_artifact(
    root: Path = ROOT,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build the complete V0.1.7 reproduction artifact from the read-only inputs."""
    root = Path(root)
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    core_loss_path = root / CORE_LOSS_DATASET_REL

    dataset_inputs: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    seen_ids: list[str] = []
    for dataset_version, rel_path in DATASETS:
        path = root / rel_path
        if not path.is_file():
            raise FileNotFoundError(f"required curated dataset missing: {rel_path}")
        data = canonical_text_bytes(path)
        dataset_sha = _sha256_bytes(data)
        rows = _load_jsonl_rows(path)
        dataset_inputs.append(
            {
                "version": dataset_version,
                "path": rel_path,
                "bytes": len(data),
                "sha256": dataset_sha,
                "records": len(rows),
            }
        )
        for line_no, row in enumerate(rows, start=1):
            case_id = row["case_id"]
            if case_id in seen_ids:
                raise ValueError(f"duplicate case_id across curated datasets: {case_id!r}")
            seen_ids.append(case_id)
            cases.append(build_case(row, dataset_version, rel_path, line_no, dataset_sha))

    if tuple(seen_ids) != EXPECTED_CASE_IDS:
        raise ValueError(
            "curated v016 dataset case_id sequence does not match the expected 10-row V0.1.7 scope: "
            f"observed {seen_ids!r}"
        )

    prior_docs: list[dict[str, Any]] = []
    for rel_doc in PRIOR_ASSESSMENT_DOCS:
        doc_path = root / rel_doc
        if doc_path.is_file():
            prior_docs.append({"path": rel_doc, **_file_info(doc_path)})
        else:
            prior_docs.append({"path": rel_doc, "available": False})

    core_info = _core_loss_info(core_loss_path)

    by_status = {status: 0 for status in ALLOWED_STATUSES}
    by_classification = {cls: 0 for cls in ALLOWED_CLASSIFICATIONS}
    for case in cases:
        if case["status"] not in by_status:
            raise ValueError(f"unexpected status {case['status']!r}")
        if case["classification"] not in by_classification:
            raise ValueError(f"unexpected classification {case['classification']!r}")
        by_status[case["status"]] += 1
        by_classification[case["classification"]] += 1

    def _ids(predicate) -> list[str]:
        return [case["case_id"] for case in cases if predicate(case)]

    summary = {
        "total_cases": len(cases),
        "by_status": by_status,
        "by_classification": by_classification,
        "reproduced_l0_case_ids": _ids(lambda c: c["status"] == STATUS_REPRODUCED_L0),
        "unit_sanity_only_case_ids": _ids(lambda c: c["status"] == STATUS_UNIT_SANITY_ONLY),
        "not_reproducible_case_ids": _ids(lambda c: c["status"] == STATUS_NOT_REPRODUCIBLE),
        "classification_only_case_ids": _ids(lambda c: not c["run_in_this_record"]),
        "sanity_checked_case_ids": _ids(lambda c: c["status"] == STATUS_UNIT_SANITY_ONLY),
        "solver_runs_performed": [],
        "assessment_is_not_reproduction": True,
        "datasets_modified": False,
        "hardware_status": HARDWARE_STATUS,
    }

    artifact = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "record_id": RECORD_ID,
        "target_id": TARGET_ID,
        "version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "hardware_status": HARDWARE_STATUS,
        "hardware_release_status": HARDWARE_STATUS,
        "scope": (
            "L0 reproduction of the v016 curated benchmark point #10 Siemens 2022 plated-through-hole via-barrel "
            "DC resistance from complete record inputs; record-internal unit/arithmetic sanity only for four v016 "
            "rows (Hu 2001 analytic 23% error, Mensouri 2025 secondary Rac 0.2 mohm, Souza 2026 PT-B 65.2 degC, "
            "Mukherjee 2021 predicted loss 55 W) with target_quantity_reproduced=false; classification and gap "
            "reasons with missing inputs for the remaining five v016 rows. No FEM/3D/thermal solver, no experiment, "
            "no PDF re-read, no dataset change. Research-only; hardware is NOT_RELEASED."
        ),
        "methodology": {
            "reproduction_rule": (
                "Only inputs present in the curated JSONL record are used. Missing or non-physical inputs produce "
                "NOT_REPRODUCIBLE_MISSING_INPUTS with outputs=null; no parameter is guessed, back-filled from memory, "
                "or taken from the prior assessment."
            ),
            "L0_formula_siemens_via_barrel": (
                "R = rho * L / [pi*(d_drill/2)^2 - pi*((d_drill - 2*b)/2)^2] = rho * L / [pi*b*(d_drill - b)] "
                "= rho * L / via_barrel_area(d_finished=d_drill-2*b, b) = via_dc_resistance(d_finished, b, L, rho)"
            ),
            "tolerance_rel_for_L0": L0_REL_TOL,
            "tolerance_statement": (
                "Pre-declared 0.1% relative tolerance vs the reported rounded 3.47 mohm and the record curator "
                "recomputation 3.467 mohm, plus exact area/helper identity checks; tolerance applies only to the "
                "1-D isothermal DC barrel formula."
            ),
            "sanity_scope": (
                "UNIT_SANITY_ONLY rows check only unit conversion and record-internal arithmetic; they never "
                "reproduce the target physical quantity and always carry target_quantity_reproduced=false."
            ),
            "text_hash_normalization": (
                "For .json/.jsonl/.md/.txt/.csv inputs, CRLF is replaced by LF before byte count and SHA-256; "
                "binary files are hashed as-is. Dataset/document hashes are therefore cross-platform deterministic."
            ),
            "classification_as_reproduction": False,
            "prior_assessment_usage": (
                "docs/research/curated_benchmarks_v016.md §5 is cited for triage only (used_as_reproduction=false); "
                "it is never counted as reproduction."
            ),
            "solver_runs_performed": [],
        },
        "status_definitions": STATUS_LABELS,
        "classification_definitions": CLASSIFICATION_LABELS,
        "classification_rules": {
            CLASS_IMMEDIATE_L0: "Target-defining inputs complete in the record; L0 closed-form recomputation possible now.",
            CLASS_NEEDS_FEMM: "Target requires a 2-D gapped-core/multi-conductor eddy-current FE model beyond the single-foil probe; record also lacks required geometry/conditions; no solver run.",
            CLASS_NEEDS_MAXWELL_3D: "Target requires full 3-D winding/interconnect/core geometry and a 3-D eddy-current/loss solver; record lacks complete 3-D geometry or solver setup; no solver run.",
            CLASS_NOT_REPRODUCIBLE: "Target-defining inputs (or equations/loss breakdown/model/thermal model) are absent; cannot close without inventing parameters.",
        },
        "inputs": {
            "datasets": dataset_inputs,
            "core_loss_material_dataset": core_info,
            "prior_assessment_documents": prior_docs,
            "pdf_full_text_in_repo": False,
            "network_used": False,
            "solvers_used": False,
        },
        "summary": summary,
        "cases": cases,
        "limitations": [
            "The single REPRODUCED_L0 check covers only an ideal 1-D isothermal DC copper barrel with uniform current density; pads/planes, via arrays, skin/proximity effects and temperature dependence are excluded. Not a board-level or thermal validation.",
            "Four UNIT_SANITY_ONLY rows check only unit conversion and record-internal arithmetic; target quantities (23% analytic error, 0.2 mohm 3-D FEA Rac, 65.2 degC measured temperature, 55 W predicted loss) are NOT reproduced and are marked target_quantity_reproduced=false.",
            "Five classification-only rows were not numerically reproduced; missing inputs and reasons are listed, and the v016 curated assessment is cited only as triage (used_as_reproduction=false).",
            "No FEMM, Maxwell, PLECS, CFD, thermal-network or experimental work was performed. All literature points remain research-only references, not design rules, not material data, not error bounds.",
            "hardware_status is NOT_RELEASED; nothing in this artifact authorizes fabrication, thermal qualification, insulation coordination or energization.",
        ],
    }
    return artifact


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _fmt(value: Any, digits: int = 4) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        return f"{value:.{digits}f}"
    return str(value)


def _source_locator(prov: dict[str, Any]) -> str:
    doi = prov.get("doi")
    if doi:
        return f"DOI `{doi}`"
    return (
        f"`{prov['pdf_filename']}` (Zotero `{prov['zotero_key']}` / `{prov['attachment_key']}`, "
        f"sha `{prov['pdf_sha256']}`)"
    )


def render_markdown(artifact: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append
    summary = artifact["summary"]
    cases = artifact["cases"]
    by_id = {case["case_id"]: case for case in cases}

    add("# 文献基准 L0 复现记录（V0.1.7 / curated benchmarks v016 新增 10 条）")
    add("")
    add(f"- **记录 ID / schema**：`{artifact['record_id']}` / `{artifact['schema']}`（schema_version `{artifact['schema_version']}`）")
    add(f"- **生成时间（UTC）**：`{artifact['generated_at']}`")
    add(f"- **硬件状态**：**{artifact['hardware_status']}**（仅 research-only 文献基准核对，不构成设计规则、材料数据或放行证据）")
    add("- **输入（只读，未修改；文本哈希按 LF 规范化）**：")
    for item in artifact["inputs"]["datasets"]:
        add(f"  - `{item['path']}`：{item['records']} 行，{item['bytes']} 字节，SHA-256 `{item['sha256']}`")
    core = artifact["inputs"]["core_loss_material_dataset"]
    if core.get("available"):
        add(
            f"  - 材料库（只读检查/哈希；未选取或拟合参数）：`{core['path']}`，"
            f"{core['row_count']} 行，{core['bytes']} 字节，SHA-256 `{core['sha256']}`；可用材料 `{core['materials_available']}`"
        )
    else:
        add(f"  - 材料库：`{core['path']}`（不可用）")
    for item in artifact["inputs"]["prior_assessment_documents"]:
        if item.get("sha256"):
            add(f"  - 上轮整理/可用性评估（仅引用作分类，不计为复现）：`{item['path']}`，SHA-256 `{item['sha256']}`")
    add(
        "- **范围**：仅从 v016 JSONL 记录读取输入；#10 Siemens 过孔桶 DC 电阻做 L0 闭式复算；"
        "4 条（Hu 2001 解析误差 23%、Mensouri 2025 副边 Rac 0.2 mΩ、Souza 2026 PT-B 65.2 °C、"
        "Mukherjee 2021 预测损耗 55 W）仅做记录内单位/算术 sanity；其余 5 条逐条分类与缺口说明。"
        "**未运行 FEMM / Maxwell / 热求解器 / 实验，未回读 PDF，未修改数据集。**"
    )
    add("")
    add("## 1. 结论速览")
    add("")
    add("| 状态 | 数量 | case_ids |")
    add("|---|---:|---|")
    for status in ALLOWED_STATUSES:
        ids = [c["case_id"] for c in cases if c["status"] == status]
        add(f"| `{status}` | {summary['by_status'][status]} | " + (", ".join(f"`{i}`" for i in ids) if ids else "—") + " |")
    add("")
    add("| 可复现性分类 | 数量 | case_ids |")
    add("|---|---:|---|")
    for cls in ALLOWED_CLASSIFICATIONS:
        ids = [c["case_id"] for c in cases if c["classification"] == cls]
        add(f"| `{cls}`（{CLASSIFICATION_LABELS[cls]}） | {summary['by_classification'][cls]} | " + (", ".join(f"`{i}`" for i in ids) if ids else "—") + " |")
    add("")
    add(
        "> 口径：`classification` 描述“目标量可复现的路径/缺口”，`status` 描述“本记录实际做到的数值工作”。"
        "只有 `status = REPRODUCED_L0` 的条目在本记录中被数值复算；`UNIT_SANITY_ONLY` 仅做记录内单位/算术核对"
        "（`target_quantity_reproduced = false`），5 条分类条目不构成目标物理量的复现。"
        "`docs/research/curated_benchmarks_v016.md` §5 只作分类引用（`used_as_reproduction = false`）。"
    )
    add("")

    # Siemens reproduced L0
    add("## 2. L0 完整复现：v016 #10 Siemens 2022 过孔桶 DC 电阻 3.47 mΩ")
    add("")
    si = by_id[CASE_SIEMENS]
    sp = si["provenance"]
    so = si["outputs"]
    sc = si["comparison_to_source"]
    add(f"- **case_id**：`{si['case_id']}`；**状态**：`{si['status']}`；**分类**：`{si['classification']}`")
    add(f"- **来源**：{_source_locator(sp)}；{sp['location']}；`{sp['source_kind']}`")
    add(f"- **原文短引文**：> {sp['quote']}")
    add(f"- **输入来源（全部取自 JSONL 记录）**：`{si['inputs']['record_fields']}`")
    add(f"- **公式**：`{si['formula']['resistance_reported']}`；L0：`{si['formula']['l0_closed_form']}`")
    add(
        f"- **几何换算（1 mil = 25.4 µm）**：d_drill = {si['inputs']['reported_engineering']['drill_diameter_mil']:g} mil = "
        f"{si['inputs']['si']['drill_diameter_m']:.8e} m；b = {si['inputs']['reported_engineering']['plating_thickness_mil']:g} mil = "
        f"{si['inputs']['si']['plating_thickness_m']:.8e} m；L = {si['inputs']['reported_engineering']['board_thickness_mil']:g} mil = "
        f"{si['inputs']['si']['barrel_length_m']:.8e} m；完工内径 d_finished = d − 2b = "
        f"{so['finished_inner_diameter_m']:.8e} m；rho = {si['inputs']['si']['copper_resistivity_ohm_m']} Ω·m"
    )
    add(
        f"- **面积**：记录公式 A = pi*((d/2)² − ((d−2b)/2)²) = `{so['area_record_formula_m2']:.12e} m²` = "
        f"`{so['area_mm2']:.8f} mm²`；与 `via_barrel_area(d_finished, b)` = `{so['area_via_barrel_area_m2']:.12e} m²` "
        f"一致（相对差 {so['area_identity_rel_diff']:.3e}，`{_fmt(so['area_identity_holds'])}`）"
    )
    add(
        f"- **复算结果**：`R = rho * L / A` = **{so['dc_resistance_mohm']:.6f} mΩ**（`{so['dc_resistance_ohm']:.12e} Ω`）；"
        f"与 `via_dc_resistance(d_finished, b, L, rho)` 一致（相对差 {so['helper_identity_rel_diff']:.3e}，`{_fmt(so['helper_identity_holds'])}`）"
    )
    add(
        f"- **对原文 {sc['reported_value_mohm']:g} mΩ**：差 {sc['abs_diff_mohm']:+.6f} mΩ，相对差 {sc['rel_diff_pct']:+.4f}%；"
        f"对记录整理者 {sc.get('record_curator_recomputed_mohm', 0.0):g} mΩ：差 {sc.get('computed_minus_curator_mohm', 0.0):+.6f} mΩ，"
        f"相对差 {sc.get('computed_vs_curator_rel_diff_pct', 0.0):+.4f}%；容差 ≤ 0.1% → **{so['tolerance_check']}**"
    )
    add(
        "- **温度字段说明**：记录 `temperature_c: null`；复算只使用记录显式给出的 `copper_resistivity_ohm_m = 1.724e-8 Ω·m`，"
        "该公式为等温 DC 桶电阻且原文 scope 明确忽略温度依赖；未推断或补造温度。"
    )
    add(
        "- **限制**：仅一维理想直圆柱铜筒等温 DC 电阻（均匀电流密度）；不含焊盘/铜平面扩散、阵列均流、趋肤/邻近效应、"
        "粗糙度或温度修正；厂商白皮书解析算例（非实测、非 FEA、非同行评审），单点不是设计规则。"
    )
    add("")

    # Sanity sections
    add("## 3. 仅单位/记录内算术核对（UNIT_SANITY_ONLY，非目标量复现）")
    add("")
    add(
        "> 明确边界：以下 4 条 `status = UNIT_SANITY_ONLY`，`outputs.target_quantity_reproduced = false`。"
        "只核对记录内数值的单位换算与算术关系，**不是**目标物理量的复现。"
    )
    add("")

    hu = by_id[CASE_HU_ANALYTIC]
    hp = hu["provenance"]
    ho = hu["outputs"]
    hr = ho["ratio_sanity"]
    add("### 3.1 v016 #3 `hu2001_planar_inductor_analytic_rac_error_23pct`（目标 23% 未复现）")
    add("")
    add(f"- **状态/分类**：`{hu['status']}` / `{hu['classification']}`；来源 {_source_locator(hp)}；{hp['location']}")
    add(f"- **原文短引文**：> {hp['quote']}")
    add(
        f"- **单位换算**：{ho['unit_sanity']['value_percent']:g}% = `{ho['unit_sanity']['value_si_fraction']:g}`；"
        f"与记录 `value_si` 一致（`{_fmt(ho['unit_sanity']['matches_record_value_si'])}`）"
    )
    hu_in = hu["inputs"]["from_record"]
    add(
        f"- **记录内比值算术**：FEA 基准（由 `conditions.reference` 解析）{hr['fea_reference_mohm_parsed']:g} mΩ；"
        f"quick {hu_in['quick_estimate_mohm']:g}/{hr['fea_reference_mohm_parsed']:g} = {hr['quick_over_fea_computed']:.6f}"
        f"（记录整理者比值 `{hr['record_curator_quick_over_fea_ratio']}`，"
        f"相对差 {hr['curator_ratio_rel_diff_pct']:+.4f}%）；quick 相对偏差 **{hr['quick_rel_error_pct_computed']:.4f}%**，"
        f"与记录取整值 {hr['reported_quick_error_pct_rounded']:g}% 相差 {hr['quick_error_abs_diff_pp']:+.4f} 个百分点"
        f"（“about 23%” 舍入范围内：`{_fmt(hr['quick_error_consistent_with_about_statement'])}`）"
    )
    add(
        f"- **闭式 (3) 两项**：不含气隙 {hu_in['closed_form_without_gap_mohm']:g}/{hr['fea_reference_mohm_parsed']:g} → "
        f"{hr['closed_form_without_gap_rel_error_pct']:.4f}%"
        f"（在记录区间 {hr['record_closed_form_error_range_pct']} 内：`{_fmt(hr['without_gap_within_record_range'])}`）；"
        f"含气隙 {hu_in['closed_form_with_gap_mohm']:g}/{hr['fea_reference_mohm_parsed']:g} → "
        f"{hr['closed_form_with_gap_rel_error_pct']:.4f}%"
        f"（低于区间下界 {hr['with_gap_below_range_low_pp']:.4f} 个百分点，`{_fmt(hr['with_gap_within_record_range'])}`；"
        "notes 另述 1.8%，仅如实标注，未静默修正）"
    )
    add(f"- **sanity_checks_pass**：`{_fmt(ho['sanity_checks_pass'])}`；**target_quantity_reproduced**：`{_fmt(ho['target_quantity_reproduced'])}`")
    add(f"- **缺失输入（完整复现 23%）**：{', '.join(f'`{m}`' for m in hu['missing_inputs'])}")
    add("")

    mr = by_id[CASE_MENSOURI_RAC]
    mp = mr["provenance"]
    mo = mr["outputs"]
    ma = mo["table_iii_arithmetic"]
    add("### 3.2 v016 #4 `mensouri2025_matrix_secondary_rac_fea_300khz`（目标 0.2 mΩ 3-D FEA 未复现）")
    add("")
    add(f"- **状态/分类**：`{mr['status']}` / `{mr['classification']}`；来源 {_source_locator(mp)}；{mp['location']}")
    add(f"- **原文短引文**：> {mp['quote']}")
    add(
        f"- **单位换算**：{mo['unit_sanity']['interleaved_winding_rac_mohm']:g} mΩ = "
        f"`{mo['unit_sanity']['interleaved_winding_rac_ohm']:g}` Ω；与记录 `value_si` 一致"
        f"（`{_fmt(mo['unit_sanity']['matches_record_value_si'])}`）"
    )
    add(
        f"- **Table III 记录内算术**：分离 {ma['separate_winding_rac_mohm']:g} → 交错 {ma['interleaved_winding_rac_mohm']:g} mΩ"
        f"（降 **{ma['rac_reduction_pct']:.4f}%**）；绕组损耗 {ma['separate_winding_loss_w']:g} → "
        f"{ma['interleaved_winding_loss_w']:g} W（降 **{ma['winding_loss_reduction_pct']:.4f}%**）；磁芯损耗 "
        f"{ma['separate_core_loss_w']:g} → {ma['interleaved_core_loss_w']:g} W（{ma['core_loss_change_pct']:+.4f}%）"
    )
    add(f"- **sanity_checks_pass**：`{_fmt(mo['sanity_checks_pass'])}`；**target_quantity_reproduced**：`{_fmt(mo['target_quantity_reproduced'])}`")
    add(f"- **缺失输入（完整复现 0.2 mΩ）**：{', '.join(f'`{m}`' for m in mr['missing_inputs'])}")
    add("")

    sz = by_id[CASE_SOUZA_TEMP]
    zp = sz["provenance"]
    zo = sz["outputs"]
    add("### 3.3 v016 #8 `souza2026_ptb_max_temperature_measured_operating_65p2c`（目标 65.2 °C 未复现）")
    add("")
    add(f"- **状态/分类**：`{sz['status']}` / `{sz['classification']}`；来源 {_source_locator(zp)}；{zp['location']}")
    add(f"- **原文短引文**：> {zp['quote']}")
    add(
        f"- **温升算术**：{zo['unit_sanity']['temperature_c']:g} °C − 环境 "
        f"{sz['inputs']['from_record']['ambient_temperature_c']:g} °C = **{zo['temperature_rise_sanity']['computed_rise_k']:g} K**"
        f"（记录整理者 {zo['temperature_rise_sanity']['record_curator_rise_k']:g} K，差 "
        f"{zo['temperature_rise_sanity']['abs_diff_k']:.3e} K，"
        f"`{_fmt(zo['temperature_rise_sanity']['rise_matches_record_curator'])}`）"
    )
    add(
        f"- **功率/效率算术**：Pin − Pout = {zo['power_balance_sanity']['input_power_w']:g} − "
        f"{zo['power_balance_sanity']['output_power_w']:g} = **{zo['power_balance_sanity']['computed_total_loss_w']:.4f} W**"
        f"（记录 total_loss_w {zo['power_balance_sanity']['record_total_loss_w']:g} W，一致："
        f"`{_fmt(zo['power_balance_sanity']['power_balance_consistent_within_rounding'])}`）；效率 "
        f"{zo['efficiency_sanity']['computed_efficiency_pct']:.4f}% 对记录 {zo['efficiency_sanity']['record_efficiency_pct']:g}%"
        f"（差 {zo['efficiency_sanity']['diff_pp']:+.4f} 个百分点，舍入一致："
        f"`{_fmt(zo['efficiency_sanity']['efficiency_consistent_within_rounding'])}`）"
    )
    add(f"- **sanity_checks_pass**：`{_fmt(zo['sanity_checks_pass'])}`；**target_quantity_reproduced**：`{_fmt(zo['target_quantity_reproduced'])}`")
    add(f"- **缺失输入（完整复现 65.2 °C）**：{', '.join(f'`{m}`' for m in sz['missing_inputs'])}")
    add("")

    mk = by_id[CASE_MUKHERJEE]
    kp = mk["provenance"]
    ko = mk["outputs"]
    ks = ko["loss_component_sum_sanity"]
    add("### 3.4 v016 #9 `mukherjee2021_mv_planar_transformer_loss_predicted_55w`（目标 55 W 预测未复现）")
    add("")
    add(f"- **状态/分类**：`{mk['status']}` / `{mk['classification']}`；来源 {_source_locator(kp)}；{kp['location']}")
    add(f"- **原文短引文**：> {kp['quote']}")
    add(
        f"- **单位/分量相加**：{ko['unit_sanity']['predicted_total_loss_w']:g} W = {ko['unit_sanity']['predicted_total_loss_si_w']:g} W；"
        f"磁芯 {ks['predicted_core_loss_w']:g} W + 导通 {ks['predicted_conduction_loss_w']:g} W = **{ks['sum_w']:g} W**"
        f"（记录总值 {ks['reported_total_w']:g} W，差 {ks['sum_minus_reported_w']:.3e} W，"
        f"`{_fmt(ks['sum_matches_reported_total'])}`）"
    )
    add(f"- **sanity_checks_pass**：`{_fmt(ko['sanity_checks_pass'])}`；**target_quantity_reproduced**：`{_fmt(ko['target_quantity_reproduced'])}`")
    add(f"- **缺失输入（完整复现 55 W）**：{', '.join(f'`{m}`' for m in mk['missing_inputs'])}")
    add("")

    # Classification-only section
    add("## 4. 未做数值复算的分类条目（5 条；缺口原因）")
    add("")
    add("| case_id | 分类 | 状态 | 来源 / 页·位置 | 缺口/原因（仅分类，不计为复现） |")
    add("|---|---|---|---|---|")
    for case in cases:
        if case["run_in_this_record"]:
            continue
        p = case["provenance"]
        src = f"DOI `{p['doi']}`" if p.get("doi") else f"`{p['attachment_key']}` / `{p['pdf_filename']}`"
        reason = case["classification_reason"].replace("|", "/")
        add(f"| `{case['case_id']}` | `{case['classification']}` | `{case['status']}` | {src}; {p['location']} | {reason} |")
    add("")
    add("### 4.1 分类条目缺失输入与上轮引用")
    add("")
    for case in cases:
        if case["run_in_this_record"]:
            continue
        pa = case["prior_assessment"]
        add(
            f"- **`{case['case_id']}`** — 分类 `{case['classification']}`；缺失输入："
            f"{', '.join(f'`{m}`' for m in case['missing_inputs'])}。上轮引用：`{pa['document']}` {pa['location']}："
            f"{pa['finding']}（`used_as_reproduction = false`）"
        )
    add("")

    # Missing inputs summary for all 10
    add("## 5. 全部 10 条缺失输入与状态汇总")
    add("")
    add("| # | case_id | status | classification | missing_inputs |")
    add("|---:|---|---|---|---|")
    for index, case in enumerate(cases, start=1):
        missing = ", ".join(f"`{m}`" for m in case["missing_inputs"]) if case["missing_inputs"] else "—（输入齐全）"
        add(f"| {index} | `{case['case_id']}` | `{case['status']}` | `{case['classification']}` | {missing} |")
    add("")

    # Provenance index
    add("## 6. 全部 10 条 provenance 索引")
    add("")
    add("| # | case_ref | case_id | 报告值 | 来源（DOI / 本地哈希） | page / 位置 | status | classification |")
    add("|---:|---|---|---|---|---|---|---|")
    for index, case in enumerate(cases, start=1):
        p = case["provenance"]
        r = case["reported"]
        src = (
            f"DOI `{p['doi']}`"
            if p.get("doi")
            else f"`{p['attachment_key']}` / `{p['pdf_filename']}` / `{p['pdf_sha256']}`"
        )
        add(
            f"| {index} | `{case['case_ref']}` | `{case['case_id']}` | {r['value']} {r['unit']} | {src} | "
            f"p.{p['page']} · {p['location']} | `{case['status']}` | `{case['classification']}` |"
        )
    add("")
    add(
        "完整 quote、notes、scope_limits、license_note、doi/source_url、zotero_key、attachment_key、"
        "pdf_filename/pdf_sha256、记录内 provenance 与逐条 formula/inputs/outputs 见同目录 JSON artifact。"
    )
    add("")

    # Limitations
    add("## 7. 限制与使用边界")
    add("")
    add(
        "- 唯一 `REPRODUCED_L0`（v016 #10 Siemens 3.47 mΩ）只复现理想一维等温 DC 铜筒公式；"
        "不含焊盘/铜平面扩散、过孔阵列均流、趋肤/邻近效应或温度依赖，不是板级热签核。"
    )
    add(
        "- 4 条 `UNIT_SANITY_ONLY` 只做单位换算与记录内算术（`target_quantity_reproduced=false`），"
        "目标 23% / 0.2 mΩ / 65.2 °C / 55 W 均未复现，不得写成复现或验证。"
    )
    add("- 5 条分类条目未做数值复算；上轮评估 `docs/research/curated_benchmarks_v016.md` §5 仅作分类引用（`used_as_reproduction=false`）。")
    add("- 文献单点仅作 research-only benchmark reference，不是通用设计规则、误差上界、材料数据或放行阈值；硬件状态为 `NOT_RELEASED`。")
    add("- 未运行 FEMM / Maxwell / PLECS / CFD / 热网络 / 实验；未修改任何数据集或旧 artifact。")
    add("")
    add("Artifact `limitations`（原文）：")
    add("")
    for item in artifact["limitations"]:
        add(f"- {item}")
    add("")
    add("## 8. 复算命令")
    add("")
    add("```powershell")
    add("python -B scripts/reproduce_curated_benchmarks_v017.py")
    add("python -B scripts/reproduce_curated_benchmarks_v017.py --out-dir <TEMP> --generated-at 2026-12-28T00:00:00Z")
    add("python -B -m unittest tests.test_reproduce_curated_benchmarks_v017 -v")
    add("```")
    add("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Output / CLI
# ---------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_outputs(artifact: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    json_text = json.dumps(artifact, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    md_text = render_markdown(artifact)
    json_path = out_dir / OUTPUT_JSON_NAME
    md_path = out_dir / OUTPUT_MD_NAME
    _atomic_write_text(json_path, json_text)
    _atomic_write_text(md_path, md_text)
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="V0.1.7 curated v016 benchmark L0 reproduction / reproducibility triage (read-only datasets)."
    )
    parser.add_argument(
        "--out-dir",
        default=str(DEFAULT_OUT_DIR),
        help="Directory for the JSON and Markdown artifacts (default: artifacts/validation).",
    )
    parser.add_argument(
        "--generated-at",
        default=None,
        help="Optional fixed UTC timestamp (ISO-8601, e.g. 2026-12-28T00:00:00Z) for deterministic output.",
    )
    args = parser.parse_args(argv)
    artifact = build_artifact(root=ROOT, generated_at=args.generated_at)
    json_path, md_path = write_outputs(artifact, Path(args.out_dir))
    summary = artifact["summary"]
    print(
        json.dumps(
            {
                "artifact_json": str(json_path),
                "artifact_md": str(md_path),
                "json_bytes": json_path.stat().st_size,
                "md_bytes": md_path.stat().st_size,
                "total_cases": summary["total_cases"],
                "by_status": summary["by_status"],
                "by_classification": summary["by_classification"],
                "hardware_status": artifact["hardware_status"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
