#!/usr/bin/env python
"""L0 reproduction and reproducibility triage of curated literature benchmarks (V0.1.6).

What this script does
---------------------
1. Reads the curated benchmark JSONL files (v014: 10 rows, v015: 10 rows)
   read-only.  Every number used for a reproduction is taken from the JSONL
   record itself; nothing is filled in from memory or from the prior
   assessment.
2. Fully reproduces two closed-form L0 via-sleeve thermal-resistance examples:
   * v014 #9 Fineline 2021 single thermal via (193 K/W reported);
   * v015 #10 TI AN-2020 single thermal via (261 K/W reported).
   Inputs are only accepted when all geometry / conductivity fields (and the
   formula declaration) are present and finite.  If an input is missing the
   case is marked ``NOT_REPRODUCIBLE_MISSING_INPUTS`` with no numeric output.
3. Performs a unit / derived-volume / frequency-flux-density sanity check on
   v014 #10 Dixon 2006 (45 mW/cm^3).  It is explicitly recorded as
   ``UNIT_SANITY_ONLY``; the volumetric core-loss target Pv(500 kHz, 40 mT) is
   NOT reproduced (temperature, B(t), independent Ve and 3F35 material
   parameters are missing).
4. Classifies the remaining curated cases as ``IMMEDIATE_L0``,
   ``NEEDS_FEMM``, ``NEEDS_MAXWELL_3D`` or ``NOT_REPRODUCIBLE_MISSING_INPUTS``
   with the missing inputs and a citation to the prior assessment.  The prior
   assessment is never counted as a reproduction.
5. Writes a compact JSON artifact and Markdown companion (default directory
   ``artifacts/validation``; override with ``--out-dir``).  The datasets are
   never modified.  No FEMM / Maxwell / PLECS / experimental run is performed.

Boundaries
----------
* ``hardware_status = NOT_RELEASED``.  These are research-only L0 checks of
  published numbers; they are not material data, design rules, error bounds,
  board-level thermal validation or hardware release evidence.
* The L0 check covers only an ideal 1-D copper sleeve.  Pad / copper-plane
  spreading, thermal interface materials, convection and radiation are out of
  scope, exactly as stated in the source records.
* Existing prior assessment documents (``benchmark_reproducibility_v015.md``
  and ``curated_benchmarks_v015.md``) are referenced as classification input
  only (``used_as_reproduction = false``).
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

from planarmag.analytical.conductor import via_barrel_area  # noqa: E402
from planarmag.analytical.core_materials import steinmetz_loss_density  # noqa: E402

SCHEMA = "pmdos_curated_benchmark_reproduction_v016"
SCHEMA_VERSION = "0.1.6"
RECORD_ID = "CURATED-BENCHMARK-L0-REPRO-V016"
TARGET_ID = "PM-DOS-V0.1.6"
HARDWARE_STATUS = "NOT_RELEASED"

OUTPUT_JSON_NAME = "curated_benchmark_reproduction_v016.json"
OUTPUT_MD_NAME = "curated_benchmark_reproduction_v016.md"
DEFAULT_OUT_DIR = ROOT / "artifacts" / "validation"

DATASETS = (
    ("v014", "datasets/literature/curated_benchmark_points_v014.jsonl"),
    ("v015", "datasets/literature/curated_benchmark_points_v015.jsonl"),
)
CORE_LOSS_DATASET_REL = "datasets/core_loss/steinmetz_parameters_v013.jsonl"
PRIOR_ASSESSMENT_DOCS = (
    "docs/research/benchmark_reproducibility_v015.md",
    "docs/research/curated_benchmarks_v015.md",
)

# Status vocabulary (fixed by the V0.1.6 task contract).
STATUS_REPRODUCED_L0 = "REPRODUCED_L0"
STATUS_UNIT_SANITY_ONLY = "UNIT_SANITY_ONLY"
STATUS_NOT_REPRODUCIBLE = "NOT_REPRODUCIBLE_MISSING_INPUTS"
ALLOWED_STATUSES = (STATUS_REPRODUCED_L0, STATUS_UNIT_SANITY_ONLY, STATUS_NOT_REPRODUCIBLE)

# Classification vocabulary (fixed by the V0.1.6 task contract).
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
    STATUS_UNIT_SANITY_ONLY: "仅单位/派生体积 sanity，目标物理量未复现",
    STATUS_NOT_REPRODUCIBLE: "缺参数/能力，不可复现（不编造输入）",
}

FINELINE_CASE_ID = "fineline2021_single_via_thermal_resistance_193k_per_w"
DIXON_CASE_ID = "dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt"
TI_CASE_ID = "ti2013_an2020_single_via_thermal_resistance_261k_per_w"

THERMAL_REL_TOL = 1.0e-3  # pre-declared 0.1 % tolerance from the V0.1.5 assessment

LOCATION_HINTS: dict[str, str] = {
    "xie2026_planar_rac_optimized_1mhz": "p.18 Table 3 (averaged row)",
    "xie2026_planar_rac_model_deviation_1mhz": "p.15 Table 2 and text",
    "li2023_matrix_planar_rac_proposed_500khz": "p.7 Table II (Fig. 11 sweep context)",
    "pim_inductor_rac_55p6mohm_200khz": "p.11 text (Table V p.10 context; Fig. 13 annotation)",
    "shen2026_litz_dowell_deviation_6pct": "p.9 text (conclusion repeated p.10; Table 1 p.8)",
    "ranjram2019_via_array_1x5_isolation_fr_1p38": "p.2 text and Fig. 1 caption",
    "ranjram2019_via_termination_pair_edge_fr_2p1": "p.5 text and Fig. 6 caption",
    "shen2020_optimal_via_diameter_unfilled_0p25mm": "p.6 text (Eq. 7 / Fig. 4(b),(c) on p.4-6)",
    "fineline2021_single_via_thermal_resistance_193k_per_w": "p.5 worked 1-D analytical example (no table)",
    "dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt": "p.19 (printed page 4-17) design example text",
    "souza2026_planar_rac_measured_ptb_160khz": "p.7 Table 5 (PT-B column, Rpca row at 160 kHz)",
    "souza2026_planar_leakage_measured_ptb_160khz": "p.7 Table 5 (PT-B column, Llk row at 160 kHz)",
    "wang2025_3di_leakage_simulated_dom_550khz": "p.6 Table II (DOM column, leakage inductance row)",
    "wang2025_3di_secondary_rac_simulated_dom_550khz": "p.6 Table II (DOM column, secondary AC resistance row)",
    "li2026_planar_rac_3dfem_1mhz": "p.9 Table V (1000 kHz row, 3-D FEM column)",
    "sanusi2025_vertical_duplex_total_loss_measured_full_load": "p.12 text (full-load loss distribution, Fig. 30 reference)",
    "gorecki2026_thermal_model_deviation_dc_1p5k": "p.8 text (Fig. 3 DC-supply test; Table 4 on p.7)",
    "ferroxcube2001_forward_pcb_temp_rise_500khz_32k": "p.12 (printed page 11) thermocouple measurement text",
    "pi2025_der1054q_secondary_winding_temp_800v_112c": "p.45 Table 9 (800 VDC column, secondary winding row)",
    "ti2013_an2020_single_via_thermal_resistance_261k_per_w": "p.4 Table 1 and Eq. (3) (array examples p.7)",
}

PRIOR_BENCHMARK_DOC = "docs/research/benchmark_reproducibility_v015.md"
PRIOR_CURATED_V015_DOC = "docs/research/curated_benchmarks_v015.md"

FINELINE_PRIOR = {
    "document": PRIOR_BENCHMARK_DOC,
    "location": "§0, §2.2 #9, §4 Step 1, §6.1",
    "finding": (
        "A 可立即定量复现（P0）：全部输入显式；按精确 A 得 192.915 K/W（对 193 K/W 偏差 −0.044%），"
        "按原文 A 得 193.008 K/W（+0.004%）；建议容差 ≤0.1%。"
    ),
    "used_as_reproduction": False,
}

DIXON_PRIOR = {
    "document": PRIOR_BENCHMARK_DOC,
    "location": "§0, §2.2 #10, §4 Step 2, §6.1",
    "finding": (
        "B 部分核对：仅可核对 45 mW/cm³ = 45 kW/m³ = 45,000 W/m³ 与隐含体积 "
        "90 mW ÷ 45 mW/cm³ = 2.0 cm³；目标 Pv(500 kHz, 40 mT) 不可复现"
        "（缺温度、B(t)、独立 Ve/le 与 3F35 材料参数）。"
    ),
    "used_as_reproduction": False,
}

TI_PRIOR = {
    "document": PRIOR_CURATED_V015_DOC,
    "location": "§5 #10 and §2.1 #10 (cross-reference to v014 Fineline)",
    "finding": (
        "可（一维过孔热阻公式直接复算）：12 mil 孔、r=0.01524 cm、L=0.165 cm、"
        "t=0.00175 cm、λCu=4 W/(cm·°C) 全部显式；整理者复算 261.16 °C/W，"
        "与原文 261 K/W 一致。"
    ),
    "used_as_reproduction": False,
}


def _prior(
    document: str,
    location: str,
    finding: str,
) -> dict[str, Any]:
    return {
        "document": document,
        "location": location,
        "finding": finding,
        "used_as_reproduction": False,
    }


# Classification / gap metadata for the 17 cases that are NOT numerically
# reproduced in this record.  All numeric values reported in the artifact come
# from the dataset rows; this table only records triage decisions and gaps.
CLASSIFICATION_META: dict[str, dict[str, Any]] = {
    "xie2026_planar_rac_optimized_1mhz": {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "missing_inputs": [
            "foil_width",
            "winding_turn_length",
            "interlayer_dielectric_thickness_and_full_stackup",
            "via_termination_and_lead_geometry",
            "temperature_c",
            "fixture_contact_resistance_and_solder_parasitics",
        ],
        "reason": (
            "目标 80.55 mΩ 是 8 层 4:1 样机的实测 AC 电阻（优化互连结构）。记录只有频率、连接表、"
            "每层铜厚（L1-L4）与总值，缺箔宽、匝长、层间介质/完整叠层、过孔/端接几何、温度与夹具接触/焊点寄生。"
            "现有 L1 只能在假设宽/长/层序后给出 1-D 估算，不能算绝对值；完整复现需补齐几何后建 Maxwell 3D 全结构。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.1, §2.2 #1, §4 P1",
            "判定 C 不可直接复现（仅文献比较）；完整复现需先回读原文补齐几何/叠层/温度，再建 Maxwell 3D 全结构；"
            "§3 注明已有 REPRO-XIE-2026-3LAYER 是 Section 2.2 另一算例，不是本条。",
        ),
    },
    "xie2026_planar_rac_model_deviation_1mhz": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "foil_width",
            "winding_turn_length",
            "interlayer_dielectric_and_stackup",
            "via_termination_geometry",
            "temperature_c",
            "fixture_contact_and_solder_parasitics",
            "paper_theoretical_model_equations_and_removed_part_definitions",
            "paper_3d_fem_geometry_port_and_mesh_settings",
        ],
        "reason": (
            "目标 11.11 mΩ 是论文理论计算(73.14 mΩ)、论文 3D FEM(79.93 mΩ)与实测(84.25 mΩ)之间的偏差，"
            "需同时重建论文理论模型、论文 3D FEM 与实测样机。记录缺样机几何/温度/夹具，也缺论文理论方程、"
            "去除外部端子与层间互连的精确定义及 FEM 设置；现有 L1/Dowell 不等同于论文理论模型。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.2 #2, §3.1-§3.2",
            "判定 C 不可直接复现（仅文献比较）；目标本身是模型偏差幅度；现有 REPRO-XIE-2026-3LAYER 不覆盖本条，"
            "不能把该 REPRODUCED 记为 Xie Table 2 基准点已复现。",
        ),
    },
    "li2023_matrix_planar_rac_proposed_500khz": {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "missing_inputs": [
            "full_3d_winding_geometry_fig4_to_fig9",
            "trace_width_and_turn_length",
            "matrix_core_geometry_and_window",
            "interlayer_dielectric_and_stackup",
            "3d_excitation_port_and_symmetry_settings",
            "temperature_c",
        ],
        "reason": (
            "目标 4.24 mΩ 为 Ansys Maxwell 3D 仿真的 13 层矩阵平面变压器折算原边 AC 电阻。记录给频率、层数、"
            "2 oz 铜、匝比、LLC 工况与磁芯占位，但完整 3-D 绕组几何只在原文 Fig. 4-9，缺线宽/匝长/磁芯窗口/"
            "层间介质与叠层/端口激励设置，温度未报告；需补齐几何后建 Maxwell 3D。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.2 #3, §4 P1",
            "判定 C 不可直接复现（仅文献比较）；Rac/Rdc≈4.99 仅作量级背景；先回读 Fig. 4-9 重建几何，"
            "再建 Maxwell 3D（现有 Maxwell 无 13 层矩阵变压器模型）。",
        ),
    },
    "pim_inductor_rac_55p6mohm_200khz": {
        "classification": CLASS_NEEDS_FEMM,
        "missing_inputs": [
            "winding_width_and_length",
            "layer_count_and_turn_layout",
            "air_gap_location_and_count",
            "winding_to_gap_distance",
            "core_window_geometry",
            "fixture_and_circuit_stray_parameters",
            "temperature_c",
        ],
        "reason": (
            "目标 55.6 mΩ（=16.4×Rdc）由 0.5 mm 气隙边缘磁通主导。记录缺绕组宽/长/层数、气隙位置与数量、"
            "绕组-气隙距离、磁芯窗口、夹具/电路杂散与温度。现有 L1 无气隙 fringing，FEMM 2D AC 探针仅单箔，"
            "需先补齐几何并新增带磁芯+气隙的 FEMM 2D AC（或 Maxwell 3D）能力。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.2 #4, §4 P1",
            "判定 C 不可直接复现；需新增带磁芯+气隙的 FEMM 2D AC 或 Maxwell 3D 能力，并先补齐绕组/气隙几何与温度；"
            "L1 最多是在假设几何下忽略 fringing 的下界，不能对照 55.6 mΩ 或 16.4×。",
        ),
    },
    "shen2026_litz_dowell_deviation_6pct": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "per_frequency_Rp_Rs_Rm_values",
            "litz_bundle_strand_transposition_porosity_and_fill_structure",
            "winding_length_and_core_window_geometry",
            "2d_fem_mesh_and_boundary_setup",
            "litz_wire_loss_model",
        ],
        "reason": (
            "目标 6% 是 Dowell 类互阻参数（Rp/Rs/Rm）相对 2D FEM 在 100 kHz-1 MHz 的最大相对误差；记录只给"
            "最大值及 30%（Bessel）/约 15%（所提模型对实测 ESR）对照，缺逐频点数据、利兹线束/绞合/孔隙结构与 "
            "2D FEM 设置；对象为利兹线变压器而非 PCB 箔，平台无利兹线模型。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.2 #5, §4 P2",
            "判定 C 不可直接复现（仅文献比较，且与 PCB 箔验证不同类）；L1 是实心箔模型，不能把 6% 当作 PCB "
            "平面绕组误差上界；不纳入近期 PCB 箔平台验证。",
        ),
    },
    "ranjram2019_via_array_1x5_isolation_fr_1p38": {
        "classification": CLASS_NEEDS_FEMM,
        "missing_inputs": [
            "plating_thickness_explicit_for_this_case",
            "via_height_or_board_thickness",
            "temperature_or_conductivity",
            "whether_pads_or_termination_copper_are_included_in_FR",
        ],
        "reason": (
            "目标 FR=Rac/Rdc=1.38 为 1×5 孤立过孔阵列的 2D ANSYS Maxwell 仿真；记录给 a=s=10 mil、1 MHz、"
            "1 A peak，但镀层厚度与孔高/板厚未单列（25.4 µm 薄镀层仅为文字量级），温度/电导率未单列，FR 口径是否"
            "含焊盘未明。现有 FEMM AC 仅单箔、coupled barrel 为 0 Hz DC、Maxwell via coupon 仅 2via/3x3；"
            "需新增 2D 多过孔阵列 AC 模型并显式声明薄镀层/孔高假设与敏感性。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.2 #6, §4 P2",
            "判定 C 不可直接复现；需在 FEMM 2D AC 中新增多圆导体/过孔阵列模型（薄镀层 25.4 µm、孔高为显式假设），"
            "能力建立前不能声称复现；现有 Maxwell via3d 是 100 kHz 2via/3x3 coupon，不是 1×5 孤立 2D 阵列。",
        ),
    },
    "ranjram2019_via_termination_pair_edge_fr_2p1": {
        "classification": CLASS_NEEDS_FEMM,
        "missing_inputs": [
            "plating_thickness",
            "via_height_or_board_thickness",
            "temperature_or_conductivity",
            "complete_edge_and_broadside_geometry_definition",
            "dt_0p8mm_measurement_reference",
            "whether_pads_or_neighbor_copper_are_included",
        ],
        "reason": (
            "目标 edge 构型 FR=2.1（broadside 1.61）为两 1×5 过孔阵列、各载 1 A 反向正弦电流的 2D ANSYS "
            "Maxwell 仿真；缺镀层厚度/孔高/温度，另缺 edge 与 broadside 完整几何定义、dt=0.8 mm 的量测基准及"
            "焊盘/邻铜是否计入。需在两阵列反相 2D via-array AC 模型建立后才能复现。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.2 #7, §4 P2",
            "判定 C 不可直接复现；需在 #6 的多过孔 2D AC 模型上增加两阵列反相激励；现有 FEMM 单箔探针、"
            "0 Hz coupled 与 Maxwell 2via coupon 均不具备该几何。",
        ),
    },
    "shen2020_optimal_via_diameter_unfilled_0p25mm": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "eq5_to_eq7_exact_expressions",
            "normalized_thermal_resistance_definition",
            "array_size_and_diameter_search_range",
            "copper_thickness_and_pad_geometry",
            "boundary_conditions_and_material_properties",
            "digitized_fig4_curves",
            "thermal_network_or_thermal_model",
        ],
        "reason": (
            "目标 0.25 mm 最优孔径与 44%/23%/0.866 均来自论文解析热阻模型 Eq.(5)-(7) 与 Fig. 4；记录给 "
            "s=0.2 mm、t=0.4/1.6 mm 与 k_filler 取值，但缺方程具体形式、归一化热阻定义、阵列规模/孔径搜索区间、"
            "铜厚/焊盘/FR-4 材料与边界条件，且平台无热阻/热网络模型。需先回读原文 Eq.(5)-(7) 并数字化 Fig. 4 "
            "后才能建 L0 热模型；不是电气 Rac 最优。"
        ),
        "prior": _prior(
            PRIOR_BENCHMARK_DOC,
            "§2.2 #8, §4 P2",
            "判定 C 不可直接复现；需回读原文 Eq.(5)-(7) 与 Fig. 4 定义并实现 L0 热阻模型，Icepak CFD/实验不在"
            "平台能力内；注意本条是热最优、不是电气 Rac/均流最优。",
        ),
    },
    "souza2026_planar_rac_measured_ptb_160khz": {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "missing_inputs": [
            "layer_by_layer_copper_thickness_of_PT-B_beyond_external_approx_90um",
            "measurement_temperature",
            "Rpca_wiring_and_fixture_conditions",
            "full_3d_winding_alignment_via_and_termination_geometry",
            "air_gap_fringing_geometry_model",
        ],
        "reason": (
            "目标 1.42 Ω（PT-B 原边 Rac@160 kHz，Rac/Rdc=2.958）含 0.178 mm 气隙边缘磁通、PTH 过孔与 3-D "
            "对齐效应；记录只给外层铜厚约 90 µm（规格 35 µm），逐层铜厚、测量温度与 Rpca 接线条件未知。"
            "上轮评估只认为可在显式层排列/厚度假设下作多层 1-D 对照，不能直接用单箔公式或精确 2D/3D 复现；"
            "绝对值复现需补全几何后做 Maxwell 3D。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #1",
            "可（Dowell/1-D 多层对照，需设置层排列假设）；但气隙边缘磁通、3D 对齐与逐层铜厚未知，"
            "不能直接跑 FEMM 2-D/Maxwell 3-D 精确复现，也不能用单箔 m=1 slab 公式直接算 2.958。",
        ),
    },
    "souza2026_planar_leakage_measured_ptb_160khz": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "leakage_inductance_physical_model_or_3d_geometry",
            "layer_by_layer_geometry_and_alignment_tolerances",
            "measurement_temperature",
            "frequency_sweep_range_and_short_circuit_wiring_details",
        ],
        "reason": (
            "目标 1.98 µH 为 PT-B 实测漏感；仓库无漏感解析/2D 提取模型，记录缺逐层几何/对齐公差、测量温度与短路"
            "接线细节；论文 2-D FEA 的 PPSS/PSSP 参考值不能替代 3-D 对齐样机实测。可作未来漏感模型/LLC 参数"
            "目标，不能直接复现。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #2",
            "不可直接（仓库暂无漏感解析模型；可作未来模型/LLC 参数目标）；几何/匝数/频率/气隙/铜厚齐全，"
            "但需重建 4 层交错版图且无现成漏感模型。",
        ),
    },
    "wang2025_3di_leakage_simulated_dom_550khz": {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "missing_inputs": [
            "complete_3d_interconnect_via_and_per_layer_trace_geometry",
            "reference_side_of_leakage",
            "temperature_c",
            "3d_solver_setup_and_excitation",
        ],
        "reason": (
            "目标 61.9 nH（DOM）为 Ansys Maxwell 3D 仿真漏感；记录给频率、6 oz 铜、三块 4 层板与磁芯，但 3Di "
            "垂直互连/过孔/各层走线版图只在图中，Table II 未明确折算边且温度未报告。需重建完整 3-D 几何后做 "
            "Maxwell 3D；现有 FEMM 单箔/2D 探针不能捕捉垂直互连与端接。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #3",
            "不可直接（仅部分：3D 仿真参考/趋势）；完整 3D 绕组/过孔版图只在图中，Table II 未给折算边与 Rdc；"
            "61.9 nH 量级可作 LLC 趋势 sanity check，不是实测复现。",
        ),
    },
    "wang2025_3di_secondary_rac_simulated_dom_550khz": {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "missing_inputs": [
            "per_layer_trace_length_and_width",
            "via_and_vertical_3d_interconnect_geometry",
            "dc_resistance_anchor",
            "temperature_c",
            "winding_connection_and_reference_side_details",
        ],
        "reason": (
            "目标 4.2 mΩ（DOM 副边）为含过孔/端子/3D 垂直互连的 Maxwell 3D 仿真总 AC 电阻；记录缺各层走线长宽、"
            "Rdc 锚点与 3D 互连几何，温度未报告。6 oz 铜@550 kHz 的 h/δ≈2.36 仅可作单层趋势参考，不能复现 4.2 mΩ。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #4",
            "不可直接（部分：铜厚/频率趋势）；总副边 AC 电阻含过孔/端子/3D 互连，缺每层长度/宽度与 Rdc，"
            "不能直接复现 4.2 mΩ；p.9 实测等效电阻是变换器级不同物理量。",
        ),
    },
    "li2026_planar_rac_3dfem_1mhz": {
        "classification": CLASS_NEEDS_MAXWELL_3D,
        "missing_inputs": [
            "full_3d_winding_length_and_termination_geometry_fig16_fig21",
            "excitation_amplitude_for_3d_sweep_above_100khz",
            "temperature_c",
            "2d_and_3d_fem_mesh_and_boundary_setup",
        ],
        "reason": (
            "目标 54.3 mΩ 为 1 MHz 3-D FEM 仿真 AC 电阻（2-D FEM 52.3 mΩ）；记录给铜厚 0.08 mm、线宽 2.56 mm、"
            "层数、频率与 100 kHz 激励，但总 Rac 由 8 层串联+边缘效应+端接决定，3D 几何只在图中，100 kHz 之外 "
            "3D 扫频激励幅值未述。0.08 mm 铜@1 MHz 的 h/δ≈1.21 仅可作单层量级校核；复现需重建几何并做 3-D FEM。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #5",
            "部分可（2-D/3-D FEM 基准；Dowell 仅单层近似）；1 MHz 超出当前 FEMM AC 探针已验证频率（0/100/400 kHz），"
            "需从 Fig. 16/21 重建 3D/FEMM 几何；不能直接代入 m=1 公式得到 54.3 mΩ。",
        ),
    },
    "sanusi2025_vertical_duplex_total_loss_measured_full_load": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "digitized_fig30_loss_breakdown",
            "transformer_only_core_and_winding_loss_values",
            "ambient_temperature_c",
            "component_waveforms_switching_and_magnetic_material_parameters",
            "full_3d_geometry_and_paper_model_equations",
        ],
        "reason": (
            "目标 59.8 W 为含开关导通损耗的变换器级实测总损耗（模型 57.6 W 为论文自己的模型）；Fig. 30 分项仅有"
            "图形无数值表，缺纯变压器磁芯/绕组损耗拆分、环境温度与模型方程。不能当作纯变压器损耗复现；仅可作"
            "系统级损耗/效率预算的量级 sanity。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #6",
            "不可直接（仅系统级损耗量级 sanity check）；59.8 W 是含开关导通损耗的变换器总损耗，不能当作纯变压器"
            "绕组/磁芯损耗验证点；需先数字化 Fig. 30 才能拆出变压器部分。",
        ),
    },
    "gorecki2026_thermal_model_deviation_dc_1p5k": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "compact_thermal_network_equations",
            "table4_thermal_resistances_for_all_six_transformers",
            "per_winding_and_core_loss_inputs",
            "boundary_conditions_and_airflow",
            "planar_transformer_thermal_network_model",
        ],
        "reason": (
            "目标 1.5 K 为 DC 励磁下紧凑热模型与实测的偏差；Table 4 热阻由同一批样机实测温度拟合（标定后一致性，"
            "非盲测），需 6 节点自热/互热阻矩阵与损耗模型；平台无平面变压器热网络，AC 工况仅有曲线无数值误差界，"
            "环境温度原文有 21 °C（p.7）与 20 °C（p.8）两处。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #7",
            "不可直接（仓库无平面变压器热网络；可作未来热模型基准）；Table 4 参数由实测温度拟合，1.5 K 不是独立"
            "盲测；当前只有过孔一维热阻/解析能力，无平面变压器热网络求解器。",
        ),
    },
    "ferroxcube2001_forward_pcb_temp_rise_500khz_32k": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "pcb_loss_dissipation_and_loss_breakdown",
            "thermocouple_positions_airflow_and_boundary_conditions",
            "pcb_thermal_model_or_cfd",
            "material_thermal_properties_and_stackup_details",
        ],
        "reason": (
            "目标 32 K 为 500 kHz AC RMS 电流下单块 10 层 PCB 的热电偶实测温升（加 E-E14 磁芯前）；记录给电流、"
            "叠层与走线宽，但无损耗分解、热电偶位置与气流条件，平台无 PCB 热模型/CFD，无法从输入算出 32 K；"
            "仅作工程热设计 sanity 参照。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #8",
            "不可直接（工程热设计 sanity check）；32 K 是 PCB 在未说明气流下热电偶温升，对应损耗未单独给出，"
            "需热 CFD/热阻网络才能预测，当前无 PCB 热模型。",
        ),
    },
    "pi2025_der1054q_secondary_winding_temp_800v_112c": {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "missing_inputs": [
            "loss_breakdown_and_thermal_resistance_network",
            "thermocouple_positions_tolerances_and_airflow",
            "neighboring_semiconductor_heat_coupling",
            "planar_transformer_thermal_model",
        ],
        "reason": (
            "目标 112 °C 为厂商热箱实测（60 °C 环境、800 VDC/10 A、至少 1 h）副边 PCB 绕组绝对温度，含邻近半导体"
            "加热；记录无损耗分解/热阻网络/热电偶位置公差，现有模型不能由 2 层 1 mm FR4、2.5 oz 铜、58 kHz 等输入"
            "算出 112 °C；仅作 800 V 级平面变压器温升量级/边界参考。"
        ),
        "prior": _prior(
            PRIOR_CURATED_V015_DOC,
            "§5 #9",
            "不可直接（800 V 级温升量级参考）；无损耗分解/热阻网络，绝对温度受系统邻近器件加热影响，"
            "当前模型不能由给定输入算出 112 °C；厂商设计报告非同行评审、单样机。",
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


def _canonical_text_bytes(path: Path) -> bytes:
    """Read text inputs with CRLF normalised to LF (cross-platform stable hashes)."""
    data = path.read_bytes()
    if path.suffix.lower() in _TEXT_CANONICAL_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    return data


def _file_info(path: Path) -> dict[str, Any]:
    data = _canonical_text_bytes(path)
    return {"bytes": len(data), "sha256": _sha256_bytes(data)}


def _load_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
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


def _isfinite_positive(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value)) and float(value) > 0.0


def _rel_diff_pct(value: float, reference: float) -> float:
    return (value - reference) / reference * 100.0


def _provenance(
    row: dict[str, Any],
    dataset_version: str,
    dataset_path: str,
    dataset_line: int,
    dataset_sha256: str,
) -> dict[str, Any]:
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
# v014 #9 Fineline 2021: single thermal via, 193 K/W
# ---------------------------------------------------------------------------


def reproduce_fineline(record: dict[str, Any]) -> dict[str, Any]:
    """Recompute the Fineline 1-D via-sleeve thermal resistance from record inputs only.

    Required record inputs (``conditions``):
    ``via_diameter_um`` (finished via diameter d), ``copper_plating_thickness_um`` (b),
    ``pcb_thickness_mm`` (l), ``copper_thermal_conductivity_w_mk`` (k), plus the
    declared ``area_formula`` / ``formula`` strings.  Reported target value/unit
    (``K/W``) is needed for the comparison.  If any required input is absent or
    non-physical, no numeric result is produced and the status is
    ``NOT_REPRODUCIBLE_MISSING_INPUTS``.
    """
    conditions = record.get("conditions") if isinstance(record.get("conditions"), dict) else {}
    missing: list[str] = []

    numeric_fields = (
        ("via_diameter_um", "m", 1.0e-6),
        ("copper_plating_thickness_um", "m", 1.0e-6),
        ("pcb_thickness_mm", "m", 1.0e-3),
        ("copper_thermal_conductivity_w_mk", "W/(m*K)", 1.0),
    )
    si_values: dict[str, float] = {}
    for field, _si_unit, factor in numeric_fields:
        raw = conditions.get(field)
        if not _isfinite_positive(raw):
            missing.append(f"conditions.{field}")
        else:
            si_values[field] = float(raw) * factor

    area_formula = conditions.get("area_formula")
    formula = conditions.get("formula")
    if not (isinstance(area_formula, str) and area_formula.strip()):
        missing.append("conditions.area_formula")
    if not (isinstance(formula, str) and formula.strip()):
        missing.append("conditions.formula")
    if record.get("unit") != "K/W" or record.get("unit_si") != "K/W":
        missing.append("unit==K/W")
    if not _isfinite_positive(record.get("value")) or not _isfinite_positive(record.get("value_si")):
        missing.append("reported_value_K_per_W")
    for field in ("case_id", "page", "source_url", "quote"):
        if field not in record or record[field] in (None, ""):
            missing.append(field)

    if missing:
        return {
            "classification": CLASS_IMMEDIATE_L0,
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": {
                "thermal_resistance": formula if isinstance(formula, str) else None,
                "area": area_formula if isinstance(area_formula, str) else None,
                "l0_closed_form": "R_th = l / (k_Cu * A); A = pi * (d + b) * b = pi * b * (d + b)",
            },
            "inputs": {
                "available_si": si_values,
                "missing_or_invalid": missing,
            },
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": missing,
            "classification_reason": (
                "记录缺少或未通过校验的 L0 输入/公式/报告单位；按约束不补猜任何参数，"
                "不输出数值结果，状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS（UNVERIFIED）。"
            ),
            "limitations": [
                "No numeric reproduction attempted because at least one required record input is missing or invalid.",
            ],
        }

    d_um = float(conditions["via_diameter_um"])
    b_um = float(conditions["copper_plating_thickness_um"])
    l_mm = float(conditions["pcb_thickness_mm"])
    k_cu = float(conditions["copper_thermal_conductivity_w_mk"])
    d_m = si_values["via_diameter_um"]
    b_m = si_values["copper_plating_thickness_um"]
    l_m = si_values["pcb_thickness_mm"]

    area_m2 = via_barrel_area(d_m, b_m)
    area_literal_m2 = math.pi * (d_m + b_m) * b_m
    r_exact = l_m / (k_cu * area_m2)

    recorded_area_mm2 = conditions.get("effective_area_mm2")
    recorded_area_valid = _isfinite_positive(recorded_area_mm2)
    if recorded_area_valid:
        recorded_area_m2 = float(recorded_area_mm2) * 1.0e-6
        r_recorded_area = l_m / (k_cu * recorded_area_m2)
    else:
        recorded_area_m2 = None
        r_recorded_area = None

    reported_k_per_w = float(record["value"])
    reported_si = float(record["value_si"])
    abs_diff_exact = r_exact - reported_k_per_w
    rel_diff_exact_pct = _rel_diff_pct(r_exact, reported_k_per_w)
    within_tol_exact = abs(rel_diff_exact_pct) / 100.0 <= THERMAL_REL_TOL

    comparison: dict[str, Any] = {
        "reported_value_k_per_w": reported_k_per_w,
        "reported_value_si_k_per_w": reported_si,
        "reported_value_si_consistent": abs(reported_si - reported_k_per_w) <= 1e-12 * max(1.0, abs(reported_k_per_w)),
        "exact_area_minus_reported_k_per_w": abs_diff_exact,
        "exact_area_rel_diff_pct": rel_diff_exact_pct,
        "exact_area_within_tolerance": within_tol_exact,
        "tolerance_rel": THERMAL_REL_TOL,
    }
    if recorded_area_valid and r_recorded_area is not None and recorded_area_m2 is not None:
        comparison.update(
            {
                "recorded_area_k_per_w": r_recorded_area,
                "recorded_area_minus_reported_k_per_w": r_recorded_area - reported_k_per_w,
                "recorded_area_rel_diff_pct": _rel_diff_pct(r_recorded_area, reported_k_per_w),
                "recorded_area_within_tolerance": abs(_rel_diff_pct(r_recorded_area, reported_k_per_w)) / 100.0
                <= THERMAL_REL_TOL,
                "computed_area_rel_diff_vs_recorded_pct": _rel_diff_pct(area_m2, recorded_area_m2),
            }
        )

    tolerance_pass = bool(
        within_tol_exact
        and comparison.get("recorded_area_within_tolerance", False)
        and abs(area_m2 - area_literal_m2) <= 1e-12 * area_m2
    )

    return {
        "classification": CLASS_IMMEDIATE_L0,
        "status": STATUS_REPRODUCED_L0,
        "formula": {
            "thermal_resistance_reported": formula,
            "area_reported": area_formula,
            "l0_closed_form": "R_th = l / (k_Cu * A); A = pi * (d + b) * b = pi * b * (d + b)",
            "area_identity": (
                "pi * (d + b) * b equals planarmag.analytical.conductor.via_barrel_area(d, b) "
                "= pi * b * (d + b) (same annular copper area, no pads)"
            ),
            "model_layer": "L0_THEORY_CLOSED_FORM_1D_COPPER_SLEEVE_ONLY",
        },
        "inputs": {
            "record_fields": {
                "via_diameter_um": "conditions.via_diameter_um",
                "copper_plating_thickness_um": "conditions.copper_plating_thickness_um",
                "pcb_thickness_mm": "conditions.pcb_thickness_mm",
                "copper_thermal_conductivity_w_mk": "conditions.copper_thermal_conductivity_w_mk",
                "effective_area_mm2_recorded": "conditions.effective_area_mm2",
                "area_formula": "conditions.area_formula",
                "formula": "conditions.formula",
                "reported_value": "value / value_si (unit K/W)",
            },
            "reported_engineering": {
                "via_diameter_um": d_um,
                "copper_plating_thickness_um": b_um,
                "pcb_thickness_mm": l_mm,
                "copper_thermal_conductivity_w_mk": k_cu,
                "effective_area_mm2_recorded": float(recorded_area_mm2) if recorded_area_valid else None,
            },
            "si": {
                "finished_diameter_m": d_m,
                "plating_thickness_m": b_m,
                "length_m": l_m,
                "copper_thermal_conductivity_w_per_mk": k_cu,
                "effective_area_recorded_m2": recorded_area_m2,
            },
        },
        "outputs": {
            "area_formula_evaluated_m2": area_literal_m2,
            "area_via_barrel_area_m2": area_m2,
            "area_mm2": area_m2 * 1.0e6,
            "area_recorded_mm2": float(recorded_area_mm2) if recorded_area_valid else None,
            "r_th_exact_area_k_per_w": r_exact,
            "r_th_recorded_area_k_per_w": r_recorded_area,
            "tolerance_check": "PASS" if tolerance_pass else "FAIL",
            "tolerance_definition": "|relative difference vs reported| <= 0.1% for both exact-area and recorded-area evaluations",
        },
        "comparison_to_source": comparison,
        "missing_inputs": [],
        "classification_reason": (
            "记录内四个公式输入（d、b、l、λCu）、面积/热阻公式、报告值 193 K/W 与来源页码齐全；"
            "用 L0 闭式 R_th = l/(λCu·A) 直接复算，精确面积与原文印刷面积两种口径均在 0.1% 容差内。"
        ),
        "limitations": [
            "仅复现一维理想纯铜套导热公式（1-D copper sleeve only），不是板级热仿真或热签核。",
            "不含焊盘/铜平面扩散热阻、热界面材料、对流与辐射；孔内空气柱按原文视为可忽略并联路径，未计入 R_th。",
            "原文印刷 A=0.021588 mm² 与用未舍入尺寸算出的 0.02159845 mm² 相差约 0.048%；两种结果均已列出，未静默修正原文。",
            "厂商技术指南算例（非同行评审、非实测、非 FEA）；单点仅作解析 sanity check，不是设计规则或硬件放行证据。",
        ],
    }


# ---------------------------------------------------------------------------
# v014 #10 Dixon 2006: 45 mW/cm^3 unit / volume / frequency-B sanity only
# ---------------------------------------------------------------------------


def _parse_ae_m2(core_text: Any) -> float | None:
    if not isinstance(core_text, str):
        return None
    match = re.search(r"Ae\s*=\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\s*m\^2", core_text)
    if not match:
        return None
    value = float(match.group(1))
    return value if math.isfinite(value) and value > 0.0 else None


def _parse_approx_volume_cm3(core_text: Any) -> float | None:
    if not isinstance(core_text, str):
        return None
    match = re.search(r"volume\s*~?\s*([0-9]+(?:\.[0-9]+)?)\s*cm\^?3", core_text)
    if not match:
        return None
    value = float(match.group(1))
    return value if math.isfinite(value) and value > 0.0 else None


def _normalize_material_name(material: str) -> str:
    """Strip a trailing material-form word ('3F35 ferrite' -> '3F35') for lookup only."""
    normalized = re.sub(r"\s+ferrite\s*$", "", material.strip(), flags=re.IGNORECASE).strip()
    return normalized or material.strip()


def _material_dataset_check(
    material: str,
    frequency_hz: float,
    b_pk_t: float,
    temperature_c: Any,
    core_loss_path: Path,
) -> dict[str, Any]:
    """Read-only lookup summary; never adds or fits material parameters."""
    if not core_loss_path.is_file():
        return {
            "dataset_path": CORE_LOSS_DATASET_REL,
            "dataset_available": False,
            "material_present": None,
            "note": "Core-loss Steinmetz dataset not found; material lookup not performed.",
        }
    rows = _load_jsonl_rows(core_loss_path)
    materials = sorted({str(row.get("material")) for row in rows if row.get("material") is not None})
    material_lookup = _normalize_material_name(material)
    material_present = material in materials or material_lookup in materials
    record_temp_probe: dict[str, Any] = {
        "arguments": {"material": material_lookup, "frequency_hz": frequency_hz, "b_pk_t": b_pk_t, "temperature_c": temperature_c},
        "raised": None,
    }
    try:
        steinmetz_loss_density(material_lookup, frequency_hz, b_pk_t, temperature_c, path=core_loss_path)
        record_temp_probe["raised"] = None
    except Exception as exc:  # noqa: BLE001 - captured as evidence
        record_temp_probe["raised"] = f"{type(exc).__name__}: {exc}"

    material_probe: dict[str, Any] = {
        "arguments": {"material": material_lookup, "frequency_hz": frequency_hz, "b_pk_t": b_pk_t, "temperature_c": 25.0},
        "raised": None,
        "note": (
            "25 degC is passed only to isolate the missing-material rejection; it is a probe argument, "
            "NOT a record input, NOT a material parameter and NOT used to compute any loss value."
        ),
    }
    try:
        steinmetz_loss_density(material_lookup, frequency_hz, b_pk_t, 25.0, path=core_loss_path)
        material_probe["raised"] = None
    except Exception as exc:  # noqa: BLE001 - captured as evidence
        material_probe["raised"] = f"{type(exc).__name__}: {exc}"

    return {
        "dataset_path": CORE_LOSS_DATASET_REL,
        "dataset_available": True,
        "row_count": len(rows),
        "materials_available": materials,
        "material_from_record": material,
        "material_lookup_name": material_lookup,
        "material_present": material_present,
        "lookup_with_record_temperature": record_temp_probe,
        "lookup_with_probe_temperature_25c": material_probe,
    }


def check_dixon(record: dict[str, Any], core_loss_path: Path | None = None) -> dict[str, Any]:
    """Unit / derived-volume / frequency-B sanity for Dixon 2006 (never a Pv reproduction)."""
    if core_loss_path is None:
        core_loss_path = ROOT / CORE_LOSS_DATASET_REL
    conditions = record.get("conditions") if isinstance(record.get("conditions"), dict) else {}
    missing: list[str] = []

    value = record.get("value")
    value_si = record.get("value_si")
    unit = record.get("unit")
    unit_si = record.get("unit_si")
    if not _isfinite_positive(value):
        missing.append("value")
    if unit != "mW/cm^3":
        missing.append("unit==mW/cm^3")
    if not _isfinite_positive(value_si):
        missing.append("value_si")
    if unit_si != "W/m^3":
        missing.append("unit_si==W/m^3")

    numeric_fields = (
        "total_core_loss_mw",
        "frequency_hz",
        "flux_density_peak_t",
        "flux_density_swing_t",
    )
    for field in numeric_fields:
        if not _isfinite_positive(conditions.get(field)):
            missing.append(f"conditions.{field}")
    if not (isinstance(conditions.get("material"), str) and conditions["material"].strip()):
        missing.append("conditions.material")
    if not (isinstance(conditions.get("core"), str) and conditions["core"].strip()):
        missing.append("conditions.core")
    if "temperature_c" not in conditions:
        missing.append("conditions.temperature_c")
    for field in ("case_id", "page", "source_url", "quote"):
        if field not in record or record[field] in (None, ""):
            missing.append(field)

    always_missing_for_full_reproduction = [
        "temperature_c"
        + (
            " (null in record)"
            if isinstance(conditions.get("temperature_c"), type(None))
            else " (not provided as an explicit finite test temperature)"
        ),
        "detailed_B(t)_waveform_duty_cycle_and_dc_bias",
        "independent_core_effective_volume_Ve_and_effective_length_le_datasheet_values",
        "3F35_Steinmetz_or_iGSE_parameters_at_declared_temperature_and_waveform",
    ]
    formula = {
        "unit_conversion": "1 mW/cm^3 = 1e-3 W / 1e-6 m^3 = 1000 W/m^3",
        "volume_balance": "V_eff = P_total / p_v (derived, circular consistency check only)",
        "frequency_b_internal_relation": "flux_density_swing_t == 2 * flux_density_peak_t (record-internal arithmetic check only)",
        "full_pv_model": None,
    }

    if missing:
        return {
            "classification": CLASS_NOT_REPRODUCIBLE,
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": formula,
            "inputs": {
                "available_conditions": {
                    key: conditions.get(key)
                    for key in (
                        "total_core_loss_mw",
                        "frequency_hz",
                        "flux_density_peak_t",
                        "flux_density_swing_t",
                        "material",
                        "core",
                        "temperature_c",
                    )
                    if key in conditions
                },
                "missing_or_invalid": missing,
            },
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": missing + [m for m in always_missing_for_full_reproduction if m not in missing],
            "classification_reason": (
                "记录缺少单位换算/体积一致性核对所需的字段之一；按约束不补猜，不输出核对数字，"
                "状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS。"
            ),
            "limitations": ["No sanity arithmetic reported because at least one required record field is missing or invalid."],
        }

    pv_engine_units_per_cm3 = float(value)  # mW/cm^3
    pv_computed_w_m3 = pv_engine_units_per_cm3 * 1000.0  # mW/cm^3 -> W/m^3
    total_loss_mw = float(conditions["total_core_loss_mw"])
    total_loss_w = total_loss_mw * 1.0e-3
    volume_m3 = total_loss_w / pv_computed_w_m3
    volume_cm3 = volume_m3 * 1.0e6

    frequency_hz = float(conditions["frequency_hz"])
    b_peak_t = float(conditions["flux_density_peak_t"])
    b_swing_t = float(conditions["flux_density_swing_t"])
    swing_over_peak = b_swing_t / b_peak_t
    swing_relation_ok = abs(b_swing_t - 2.0 * b_peak_t) <= 1e-12 * max(b_swing_t, b_peak_t, 1.0)

    # Cross-check numeric fields against other text fields of the SAME record.
    converter_text = conditions.get("converter") if isinstance(conditions.get("converter"), str) else ""
    waveform_text = conditions.get("waveform") if isinstance(conditions.get("waveform"), str) else ""
    freq_match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*kHz", converter_text)
    converter_freq_khz = float(freq_match.group(1)) if freq_match else None
    frequency_matches_converter_text = (
        None
        if converter_freq_khz is None
        else abs(frequency_hz / 1000.0 - converter_freq_khz) <= 1e-9 * max(frequency_hz / 1000.0, 1.0)
    )
    delta_match = re.search(r"Delta\s*B\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*mT", waveform_text)
    peak_match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*mT\s+peak\s+AC", waveform_text)
    waveform_delta_swing_t = float(delta_match.group(1)) * 1e-3 if delta_match else None
    waveform_peak_ac_t = float(peak_match.group(1)) * 1e-3 if peak_match else None
    waveform_delta_matches = (
        None
        if waveform_delta_swing_t is None
        else abs(waveform_delta_swing_t - b_swing_t) <= 1e-12 * max(b_swing_t, 1e-3)
    )
    waveform_peak_matches = (
        None
        if waveform_peak_ac_t is None
        else abs(waveform_peak_ac_t - b_peak_t) <= 1e-12 * max(b_peak_t, 1e-3)
    )

    stated_volume_cm3 = _parse_approx_volume_cm3(conditions.get("core"))
    volume_matches_stated = (
        stated_volume_cm3 is not None
        and abs(volume_cm3 - stated_volume_cm3) <= 1e-9 * max(volume_cm3, stated_volume_cm3, 1.0)
    )
    ae_m2 = _parse_ae_m2(conditions.get("core"))
    implied_le_mm = (volume_m3 / ae_m2 * 1.0e3) if ae_m2 else None

    material = str(conditions["material"])
    material_check = _material_dataset_check(
        material=material,
        frequency_hz=frequency_hz,
        b_pk_t=b_peak_t,
        temperature_c=conditions.get("temperature_c"),
        core_loss_path=core_loss_path,
    )

    value_si_consistent = abs(pv_computed_w_m3 - float(value_si)) <= 1e-9 * max(abs(pv_computed_w_m3), abs(float(value_si)), 1.0)
    textual_checks = (frequency_matches_converter_text, waveform_delta_matches, waveform_peak_matches)
    sanity_pass = bool(
        value_si_consistent
        and volume_matches_stated
        and swing_relation_ok
        and all(check is not False for check in textual_checks)
    )

    return {
        "classification": CLASS_NOT_REPRODUCIBLE,
        "status": STATUS_UNIT_SANITY_ONLY,
        "formula": formula,
        "inputs": {
            "record_fields": {
                "value": "value (mW/cm^3)",
                "value_si": "value_si (W/m^3)",
                "total_core_loss_mw": "conditions.total_core_loss_mw",
                "frequency_hz": "conditions.frequency_hz",
                "flux_density_peak_t": "conditions.flux_density_peak_t",
                "flux_density_swing_t": "conditions.flux_density_swing_t",
                "material": "conditions.material",
                "core": "conditions.core",
                "temperature_c": "conditions.temperature_c",
            },
            "from_record": {
                "value_mw_per_cm3": pv_engine_units_per_cm3,
                "value_si_w_per_m3": float(value_si),
                "unit": unit,
                "unit_si": unit_si,
                "total_core_loss_mw": total_loss_mw,
                "frequency_hz": frequency_hz,
                "flux_density_peak_t": b_peak_t,
                "flux_density_swing_t": b_swing_t,
                "material": material,
                "core": conditions["core"],
                "temperature_c": conditions.get("temperature_c"),
                "waveform": conditions.get("waveform"),
                "evidence_basis": conditions.get("evidence_basis"),
            },
        },
        "outputs": {
            "unit_sanity": {
                "value_converted_w_per_m3": pv_computed_w_m3,
                "equivalent_kw_per_m3": pv_computed_w_m3 / 1000.0,
                "record_value_si": float(value_si),
                "matches_record_value_si": value_si_consistent,
            },
            "volume_sanity": {
                "total_core_loss_w": total_loss_w,
                "derived_effective_volume_m3": volume_m3,
                "derived_effective_volume_cm3": volume_cm3,
                "record_stated_approx_volume_cm3": stated_volume_cm3,
                "volume_matches_record_statement": volume_matches_stated,
                "parsed_Ae_m2": ae_m2,
                "implied_le_mm_from_derived_volume": implied_le_mm,
                "circularity_note": (
                    "Ve is derived from the two reported values (90 mW / 45 mW/cm^3) and le is then derived "
                    "from Ve/Ae; neither is an independent datasheet value nor used to compute Pv."
                ),
            },
            "frequency_b_sanity": {
                "frequency_hz": frequency_hz,
                "frequency_khz": frequency_hz / 1000.0,
                "converter_text_frequency_khz": converter_freq_khz,
                "frequency_matches_converter_text": frequency_matches_converter_text,
                "flux_density_peak_t": b_peak_t,
                "flux_density_swing_t": b_swing_t,
                "waveform_text_delta_swing_t": waveform_delta_swing_t,
                "waveform_text_peak_ac_t": waveform_peak_ac_t,
                "waveform_delta_matches": waveform_delta_matches,
                "waveform_peak_matches": waveform_peak_matches,
                "swing_over_peak": swing_over_peak,
                "swing_equals_2x_peak": swing_relation_ok,
                "note": (
                    "Record-internal arithmetic/text-field consistency only (500 kHz, 0.08 T = 2 x 0.04 T); it does "
                    "not validate the forward-converter B(t) waveform, duty cycle or DC bias."
                ),
            },
            "sanity_checks_pass": sanity_pass,
            "target_quantity_reproduced": False,
        },
        "comparison_to_source": {
            "unit_matches_record_value_si": value_si_consistent,
            "derived_volume_matches_record_statement": volume_matches_stated,
            "record_stated_volume_cm3": stated_volume_cm3,
            "derived_volume_cm3": volume_cm3,
            "frequency_matches_converter_text": frequency_matches_converter_text,
            "waveform_delta_matches": waveform_delta_matches,
            "waveform_peak_matches": waveform_peak_matches,
            "swing_equals_2x_peak": swing_relation_ok,
        },
        "full_reproduction": {
            "target": "Pv(3F35, 500 kHz, 40 mT peak AC) [mW/cm^3 or W/m^3]",
            "status": "UNVERIFIED_NOT_REPRODUCED",
            "possible_from_record": False,
            "missing_inputs": always_missing_for_full_reproduction,
            "material_dataset_check": material_check,
            "not_a_steinmetz_fit": True,
            "note": (
                "Only unit conversion and circular volume/frequency-B consistency are checked. "
                "No Steinmetz/iGSE parameters are fitted or invented and no target Pv is claimed."
            ),
        },
        "missing_inputs": always_missing_for_full_reproduction,
        "classification_reason": (
            "目标 Pv(500 kHz, 40 mT) 不可复现：记录缺温度、详细 B(t)/占空比/直流偏置、独立 Ve/le 与 3F35 材料"
            "损耗参数（且该值系读曲线而非受控测量）。仅执行单位换算 45 mW/cm³ = 45,000 W/m³、派生体积 "
            "90 mW ÷ 45 mW/cm³ = 2.0 cm³ 与频率/B 字段内部一致性核对；状态 UNIT_SANITY_ONLY，不冒充完整复现。"
        ),
        "limitations": [
            "仅 unit / derived-volume / frequency-B sanity，不是磁芯损耗 Pv 的复现。",
            "派生体积 Ve≈2 cm³ 与隐含 le≈Ve/Ae 由报告的总损耗与损耗密度反推（循环自洽检查），不是独立 datasheet 参数。",
            "45 mW/cm³ 是 TI 研讨会设计示例从 3F35 曲线反查的值（非受控测量，温度未报告）；不能拟合成 Steinmetz 参数、材料数据、设计规则或误差上界。",
            "未从单点拟合任何材料系数，也未向材料库写入 3F35 数据。",
        ],
    }


# ---------------------------------------------------------------------------
# v015 #10 TI AN-2020: single via thermal resistance, 261 K/W
# ---------------------------------------------------------------------------


def reproduce_ti_an2020(record: dict[str, Any]) -> dict[str, Any]:
    """Recompute the TI AN-2020 single-via 1-D barrel thermal resistance from record inputs only."""
    conditions = record.get("conditions") if isinstance(record.get("conditions"), dict) else {}
    missing: list[str] = []

    numeric_fields = (
        ("via_length_cm", "m", 1.0e-2),
        ("drill_hole_radius_cm", "m", 1.0e-2),
        ("copper_plating_thickness_cm", "m", 1.0e-2),
        ("copper_thermal_conductivity_w_per_cm_k", "W/(m*K)", 100.0),
    )
    si_values: dict[str, float] = {}
    for field, _si_unit, factor in numeric_fields:
        raw = conditions.get(field)
        if not _isfinite_positive(raw):
            missing.append(f"conditions.{field}")
        else:
            si_values[field] = float(raw) * factor

    formula = conditions.get("formula")
    if not (isinstance(formula, str) and formula.strip()):
        missing.append("conditions.formula")
    # The plated barrel exists only if the plating is thinner than the drill radius.
    if (
        "drill_hole_radius_cm" in si_values
        and "copper_plating_thickness_cm" in si_values
        and si_values["copper_plating_thickness_cm"] >= si_values["drill_hole_radius_cm"]
    ):
        missing.append("copper_plating_thickness_cm < drill_hole_radius_cm")
    if record.get("unit") != "K/W" or record.get("unit_si") != "K/W":
        missing.append("unit==K/W")
    if not _isfinite_positive(record.get("value")) or not _isfinite_positive(record.get("value_si")):
        missing.append("reported_value_K_per_W")
    for field in ("case_id", "page", "source_url", "quote"):
        if field not in record or record[field] in (None, ""):
            missing.append(field)

    if missing:
        return {
            "classification": CLASS_IMMEDIATE_L0,
            "status": STATUS_NOT_REPRODUCIBLE,
            "formula": {
                "thermal_resistance_reported": formula if isinstance(formula, str) else None,
                "l0_closed_form": "theta_VIA = L / (k_Cu * A); A = pi * (r^2 - (r - t)^2) = pi * t * (2r - t)",
            },
            "inputs": {"available_si": si_values, "missing_or_invalid": missing},
            "outputs": None,
            "comparison_to_source": None,
            "missing_inputs": missing,
            "classification_reason": (
                "记录缺少或未通过校验的 L0 输入/公式/报告单位；按约束不补猜任何参数，不输出数值结果，"
                "状态标为 NOT_REPRODUCIBLE_MISSING_INPUTS（UNVERIFIED）。"
            ),
            "limitations": ["No numeric reproduction attempted because at least one required record input is missing or invalid."],
        }

    r = si_values["drill_hole_radius_cm"]
    t = si_values["copper_plating_thickness_cm"]
    length_m = si_values["via_length_cm"]
    k = si_values["copper_thermal_conductivity_w_per_cm_k"]

    area_m2 = math.pi * (r * r - (r - t) * (r - t))
    # Equivalent annular area from the shared conductor helper: finished diameter = 2r - 2t.
    finished_diameter_m = 2.0 * (r - t)
    area_helper_m2 = via_barrel_area(finished_diameter_m, t)
    theta = length_m / (k * area_m2)

    reported = float(record["value"])
    reported_si = float(record["value_si"])
    abs_diff = theta - reported
    rel_diff_pct = _rel_diff_pct(theta, reported)
    within_tol = abs(rel_diff_pct) / 100.0 <= THERMAL_REL_TOL

    curator_area_cm2 = conditions.get("curator_recomputed_area_cm2")
    curator_theta = conditions.get("curator_recomputed_theta_k_per_w")
    comparison: dict[str, Any] = {
        "reported_value_k_per_w": reported,
        "reported_value_si_k_per_w": reported_si,
        "reported_value_si_consistent": abs(reported_si - reported) <= 1e-12 * max(1.0, abs(reported)),
        "abs_diff_k_per_w": abs_diff,
        "rel_diff_pct": rel_diff_pct,
        "within_tolerance": within_tol,
        "tolerance_rel": THERMAL_REL_TOL,
    }
    if _isfinite_positive(curator_area_cm2):
        comparison["record_curator_area_cm2"] = float(curator_area_cm2)
        comparison["computed_area_rel_diff_vs_record_curator_pct"] = _rel_diff_pct(area_m2 * 1.0e4, float(curator_area_cm2))
    if _isfinite_positive(curator_theta):
        comparison["record_curator_theta_k_per_w"] = float(curator_theta)
        comparison["computed_theta_rel_diff_vs_record_curator_pct"] = _rel_diff_pct(theta, float(curator_theta))

    tolerance_pass = bool(
        within_tol
        and abs(area_m2 - area_helper_m2) <= 1e-12 * area_m2
    )

    return {
        "classification": CLASS_IMMEDIATE_L0,
        "status": STATUS_REPRODUCED_L0,
        "formula": {
            "thermal_resistance_reported": formula,
            "l0_closed_form": "theta_VIA = (1/lambda_Cu * L) / (pi * (r^2 - (r - t)^2)) = L / (k_Cu * A)",
            "area_identity": (
                "pi * (r^2 - (r - t)^2) == pi * t * (2r - t) == "
                "planarmag.analytical.conductor.via_barrel_area(2r - 2t, t) (copper barrel only, no pads)"
            ),
            "model_layer": "L0_THEORY_CLOSED_FORM_1D_COPPER_BARREL_ONLY",
        },
        "inputs": {
            "record_fields": {
                "via_length_cm": "conditions.via_length_cm",
                "drill_hole_radius_cm": "conditions.drill_hole_radius_cm",
                "copper_plating_thickness_cm": "conditions.copper_plating_thickness_cm",
                "copper_thermal_conductivity_w_per_cm_k": "conditions.copper_thermal_conductivity_w_per_cm_k",
                "formula": "conditions.formula",
                "reported_value": "value / value_si (unit K/W)",
            },
            "reported_engineering": {
                "via_length_cm": float(conditions["via_length_cm"]),
                "drill_hole_radius_cm": float(conditions["drill_hole_radius_cm"]),
                "copper_plating_thickness_cm": float(conditions["copper_plating_thickness_cm"]),
                "copper_thermal_conductivity_w_per_cm_k": float(conditions["copper_thermal_conductivity_w_per_cm_k"]),
            },
            "si": {
                "length_m": length_m,
                "drill_hole_radius_m": r,
                "plating_thickness_m": t,
                "finished_diameter_m_equivalent": finished_diameter_m,
                "copper_thermal_conductivity_w_per_mk": k,
            },
        },
        "outputs": {
            "area_annulus_m2": area_m2,
            "area_via_barrel_area_equivalent_m2": area_helper_m2,
            "area_cm2": area_m2 * 1.0e4,
            "theta_via_k_per_w": theta,
            "tolerance_check": "PASS" if tolerance_pass else "FAIL",
            "tolerance_definition": "|relative difference vs reported 261 K/W| <= 0.1% and annular area identity verified",
        },
        "comparison_to_source": comparison,
        "missing_inputs": [],
        "classification_reason": (
            "记录内 L=0.165 cm、钻孔半径 r=0.01524 cm、镀铜 t=0.00175 cm、λCu=4 W/(cm·°C) 与公式全部显式；"
            "按 L0 闭式 theta_VIA=L/(λCu·A) 直接复算，结果与原文 261 K/W 在 0.1% 容差内一致，"
            "且与记录内整理者复算面积/热阻交叉一致。"
        ),
        "limitations": [
            "仅复现一维理想铜筒导热公式（copper barrel only），不是板级热仿真或热签核。",
            "忽略 FR4、焊盘/铜平面扩散、热界面材料、对流/辐射与孔间耦合；阵列例子仅按等分并联假设记录，未在本文复算为板级结果。",
            "记录提示原文 p.7 'Rules of Thumb' 的板厚/孔径数值与 p.4 Table 1 冲突（疑为原文笔误）；本复现只使用 Table 1 几何。",
            "厂商应用笔记解析算例（非实测、非 FEA）；单点仅作解析 sanity check，不是设计规则或硬件放行证据。",
        ],
    }


# ---------------------------------------------------------------------------
# Classification-only cases
# ---------------------------------------------------------------------------


def classify_case(record: dict[str, Any]) -> dict[str, Any]:
    """Return a classification-only entry (no solver run, no fabricated outputs)."""
    case_id = record["case_id"]
    meta = CLASSIFICATION_META.get(case_id)
    if meta is None:
        raise KeyError(f"no classification metadata for curated case_id {case_id!r}")
    return {
        "classification": meta["classification"],
        "status": STATUS_NOT_REPRODUCIBLE,
        "formula": None,
        "inputs": None,
        "outputs": None,
        "comparison_to_source": None,
        "missing_inputs": list(meta["missing_inputs"]),
        "classification_reason": meta["reason"],
        "prior_assessment": copy.deepcopy(meta["prior"]),
        "limitations": [
            "Classification only in V0.1.6; no FEMM / Maxwell / thermal solver / experiment was run and no numeric reproduction is claimed.",
            "Prior assessment findings are cited for triage only and are not counted as reproduction.",
        ],
    }


def build_case(
    row: dict[str, Any],
    dataset_version: str,
    dataset_path: str,
    dataset_line: int,
    dataset_sha256: str,
    core_loss_path: Path,
) -> dict[str, Any]:
    case_id = row["case_id"]
    provenance = _provenance(row, dataset_version, dataset_path, dataset_line, dataset_sha256)
    if case_id == FINELINE_CASE_ID:
        body = reproduce_fineline(row)
        body["prior_assessment"] = copy.deepcopy(FINELINE_PRIOR)
        body["run_in_this_record"] = True
    elif case_id == DIXON_CASE_ID:
        body = check_dixon(row, core_loss_path=core_loss_path)
        body["prior_assessment"] = copy.deepcopy(DIXON_PRIOR)
        body["run_in_this_record"] = True
    elif case_id == TI_CASE_ID:
        body = reproduce_ti_an2020(row)
        body["prior_assessment"] = copy.deepcopy(TI_PRIOR)
        body["run_in_this_record"] = True
    else:
        body = classify_case(row)
        body["run_in_this_record"] = False

    return {
        "case_id": case_id,
        "case_ref": f"{dataset_version}#{dataset_line}",
        "dataset_version": dataset_version,
        "dataset_line": dataset_line,
        "reported": _reported(row),
        "provenance": provenance,
        **body,
    }


def build_artifact(
    root: Path = ROOT,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build the complete V0.1.6 reproduction artifact from the read-only inputs."""
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    core_loss_path = root / CORE_LOSS_DATASET_REL

    dataset_inputs: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for dataset_version, rel_path in DATASETS:
        path = root / rel_path
        if not path.is_file():
            raise FileNotFoundError(f"required curated dataset missing: {rel_path}")
        data = _canonical_text_bytes(path)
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
            seen_ids.add(case_id)
            cases.append(build_case(row, dataset_version, rel_path, line_no, dataset_sha, core_loss_path))

    prior_docs: list[dict[str, Any]] = []
    for rel_doc in PRIOR_ASSESSMENT_DOCS:
        doc_path = root / rel_doc
        if doc_path.is_file():
            info = _file_info(doc_path)
            prior_docs.append({"path": rel_doc, **info})
        else:
            prior_docs.append({"path": rel_doc, "available": False})

    core_info: dict[str, Any]
    if core_loss_path.is_file():
        core_info = {"path": CORE_LOSS_DATASET_REL, **_file_info(core_loss_path)}
    else:
        core_info = {"path": CORE_LOSS_DATASET_REL, "available": False}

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
            "L0 closed-form reproduction of the curated literature via-sleeve thermal-resistance benchmark with complete "
            "record inputs (v014 #9 Fineline; v015 #10 TI AN-2020 additionally recomputed during classification), "
            "unit/derived-volume sanity only for v014 #10 Dixon, and reproducibility classification with gap reasons for "
            "the remaining 17 curated cases. No FEM/3D solver, no experiment, no PDF re-read, no dataset change. "
            "Research-only; hardware is NOT_RELEASED."
        ),
        "methodology": {
            "reproduction_rule": (
                "Only inputs present in the curated JSONL record are used. Missing or non-physical inputs produce "
                "NOT_REPRODUCIBLE_MISSING_INPUTS with outputs=null; no parameter is guessed, back-filled from memory, "
                "or taken from the prior assessment."
            ),
            "L0_formula_fineline": "R_th = l / (k_Cu * A), A = pi * (d + b) * b (same as planarmag.analytical.conductor.via_barrel_area)",
            "L0_formula_ti_an2020": "theta_VIA = L / (k_Cu * A), A = pi * (r^2 - (r - t)^2) = pi * t * (2r - t)",
            "tolerance_rel_for_L0": THERMAL_REL_TOL,
            "tolerance_statement": (
                "Pre-declared 0.1% relative tolerance vs the reported rounded K/W value for both exact-area and "
                "recorded-area evaluations; tolerance applies only to the 1-D closed-form formula."
            ),
            "dixon_scope": "Unit conversion, derived-volume balance (circular) and frequency-flux-density internal consistency only; Pv not reproduced.",
            "solver_runs_performed": [],
            "prior_assessment_usage": "Cited for classification/triage only (used_as_reproduction=false); never counted as reproduction.",
        },
        "status_definitions": STATUS_LABELS,
        "classification_definitions": CLASSIFICATION_LABELS,
        "classification_rules": {
            CLASS_IMMEDIATE_L0: "Target-defining inputs complete in the record; L0 closed-form recomputation possible now.",
            CLASS_NEEDS_FEMM: "Target requires a 2-D multi-conductor or gapped-core eddy-current FE model not yet available; record also lacks required geometry/conditions; no solver run.",
            CLASS_NEEDS_MAXWELL_3D: "Target requires full 3-D winding/interconnect geometry and a 3-D eddy-current solver; record lacks 3-D geometry or solver setup; no solver run.",
            CLASS_NOT_REPRODUCIBLE: "Target-defining inputs (or equations/loss breakdown/material model) are absent; cannot close without inventing parameters.",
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
            "L0 closed-form checks cover only ideal 1-D copper sleeves/barrels; pad/plane spreading, thermal interface materials, convection and radiation are excluded. Not a board-level thermal validation.",
            "Dixon entry is UNIT_SANITY_ONLY: unit conversion and derived volume/frequency-B consistency are checked, but Pv(3F35, 500 kHz, 40 mT) is NOT reproduced and 3F35 material parameters are not fitted or added.",
            "Classification-only entries (17) were not numerically reproduced; prior assessment findings are cited only as triage input and are not reproduction evidence.",
            "No FEMM, Maxwell, PLECS, CFD or experimental work was performed. All literature points remain research-only references, not design rules, not material data, not error bounds.",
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
    return f"`{prov['pdf_filename']}` (Zotero `{prov['zotero_key']}` / `{prov['attachment_key']}`, sha `{prov['pdf_sha256']}`)"


def render_markdown(artifact: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append
    summary = artifact["summary"]
    cases = artifact["cases"]
    by_id = {case["case_id"]: case for case in cases}

    add("# 文献基准 L0 复现记录（V0.1.6 / curated benchmarks v014 + v015）")
    add("")
    add(f"- **记录 ID / schema**：`{artifact['record_id']}` / `{artifact['schema']}`（schema_version `{artifact['schema_version']}`）")
    add(f"- **生成时间（UTC）**：`{artifact['generated_at']}`")
    add(f"- **硬件状态**：**{artifact['hardware_status']}**（仅 research-only 文献基准核对，不构成设计规则、材料数据或放行证据）")
    add("- **输入（只读，未修改）**：")
    for item in artifact["inputs"]["datasets"]:
        add(f"  - `{item['path']}`：{item['records']} 行，{item['bytes']} 字节，SHA-256 `{item['sha256']}`")
    core = artifact["inputs"]["core_loss_material_dataset"]
    add(f"  - 材料库（只读检查 3F35 是否在库）：`{core['path']}`" + (f"，SHA-256 `{core['sha256']}`" if core.get("sha256") else "（不可用）"))
    for item in artifact["inputs"]["prior_assessment_documents"]:
        if item.get("sha256"):
            add(f"  - 上轮评估（仅引用作分类，不计为复现）：`{item['path']}`，SHA-256 `{item['sha256']}`")
    add("- **范围**：仅从 JSONL 记录读取输入；v014 #9 Fineline 与 v015 #10 TI AN-2020 做 L0 闭式复算；v014 #10 Dixon 仅做单位/派生体积/频率-B sanity；其余 17 条逐条分类与缺口说明。**未运行 FEMM / Maxwell / 热求解器 / 实验，未回读 PDF，未修改数据集。**")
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
    add("> 口径：`classification` 描述“目标量可复现的路径/缺口”，`status` 描述“本记录实际做到的数值工作”。只有 `status = REPRODUCED_L0` 的条目在本记录中被数值复算；`UNIT_SANITY_ONLY` 与 17 条分类条目不构成目标物理量的复现。上轮评估文档只作分类引用（`used_as_reproduction = false`）。")
    add("")

    # L0 sections
    add("## 2. L0 完整复现（一）：v014 #9 Fineline 单过孔热阻 193 K/W")
    add("")
    fin = by_id[FINELINE_CASE_ID]
    fp = fin["provenance"]
    add(f"- **case_id**：`{fin['case_id']}`；**状态**：`{fin['status']}`；**分类**：`{fin['classification']}`")
    add(f"- **来源**：{_source_locator(fp)}；{fp['location']}；`{fp['source_kind']}`")
    add(f"- **原文短引文**：> {fp['quote']}")
    add(f"- **输入来源（全部取自 JSONL 记录）**：`{fin['inputs']['record_fields']}`")
    add(f"- **公式**：`{fin['formula']['thermal_resistance_reported']}`；`{fin['formula']['area_reported']}`；L0：`{fin['formula']['l0_closed_form']}`")
    add(f"- **精确面积**：`A = pi*(d+b)*b = pi*b*(d+b)` = `{fin['outputs']['area_via_barrel_area_m2']:.12e} m^2` = `{fin['outputs']['area_mm2']:.8f} mm^2`（与 `via_barrel_area(250e-6, 25e-6)` 同式；原文印刷 A = `{fin['outputs']['area_recorded_mm2']}` mm²）")
    comp = fin["comparison_to_source"]
    add(f"- **复算结果**：精确 A → `R_th = l/(λCu·A)` = **{fin['outputs']['r_th_exact_area_k_per_w']:.6f} K/W**（对 193 K/W：差 {comp['exact_area_minus_reported_k_per_w']:+.6f} K/W，{comp['exact_area_rel_diff_pct']:+.4f}%）；按原文印刷 A → **{fin['outputs']['r_th_recorded_area_k_per_w']:.6f} K/W**（{comp['recorded_area_rel_diff_pct']:+.4f}%）")
    add(f"- **容差判定**：两种口径对报告值 193 K/W 的相对差均 ≤ 0.1% → **{fin['outputs']['tolerance_check']}**；精确 A 与原文 A 相对差 {comp['computed_area_rel_diff_vs_recorded_pct']:+.4f}%（原文面积舍入，未静默修正）")
    add("- **限制**：仅 1-D 理想纯铜套导热；不含焊盘/铜平面扩散、热界面材料、对流/辐射；厂商技术指南算例（非实测、非 FEA、非同行评审）。")
    add("")

    add("## 3. L0 完整复现（二）：v015 #10 TI AN-2020 单过孔热阻 261 K/W")
    add("")
    add("> 说明：该条属于 v014/v015 其余 18 条（v014 #9/#10 之外）的分类范围；因其记录内 L0 输入齐全，本次在分类时一并独立复算，避免把“可立即 L0”的评估结论当成复现。")
    add("")
    ti = by_id[TI_CASE_ID]
    tp = ti["provenance"]
    add(f"- **case_id**：`{ti['case_id']}`；**状态**：`{ti['status']}`；**分类**：`{ti['classification']}`")
    add(f"- **来源**：{_source_locator(tp)}；{tp['location']}；`{tp['source_kind']}`")
    add(f"- **原文短引文**：> {tp['quote']}")
    add(f"- **输入来源（全部取自 JSONL 记录）**：`{ti['inputs']['record_fields']}`")
    add(f"- **公式**：`{ti['formula']['thermal_resistance_reported']}`；L0：`{ti['formula']['l0_closed_form']}`")
    tcomp = ti["comparison_to_source"]
    add(f"- **精确面积**：`A = pi*(r^2-(r-t)^2) = pi*t*(2r-t)` = `{ti['outputs']['area_annulus_m2']:.12e} m^2` = `{ti['outputs']['area_cm2']:.9f} cm^2`（与 `via_barrel_area(2r-2t, t)` 一致；记录整理者复算 `{tcomp.get('record_curator_area_cm2')}` cm²）")
    add(f"- **复算结果**：`theta_VIA = L/(λCu·A)` = **{ti['outputs']['theta_via_k_per_w']:.6f} K/W**（对原文 261 K/W：差 {tcomp['abs_diff_k_per_w']:+.6f} K/W，{tcomp['rel_diff_pct']:+.4f}%；对记录整理者复算 {tcomp.get('record_curator_theta_k_per_w')} K/W 相对差 {tcomp.get('computed_theta_rel_diff_vs_record_curator_pct'):+.4f}%）")
    add(f"- **容差判定**：≤ 0.1% → **{ti['outputs']['tolerance_check']}**")
    add("- **限制**：仅 1-D 纯铜筒；忽略 FR4、焊盘/铜平面扩散、热界面材料、对流/辐射与孔间耦合；p.7 “Rules of Thumb” 与 Table 1 数值冲突（原文疑笔误），仅使用 Table 1 几何。")
    add("")

    # Dixon
    add("## 4. 部分核对（仅 unit / derived-volume / frequency-B sanity）：v014 #10 Dixon 3F35 45 mW/cm³")
    add("")
    add("> 明确边界：本节只做单位换算、派生体积与频率/B 字段自洽核对，**不是磁芯损耗 Pv 的复现**，也不冒充完整复现。")
    add("")
    dix = by_id[DIXON_CASE_ID]
    dp = dix["provenance"]
    dout = dix["outputs"]
    fs = dix["full_reproduction"]
    add(f"- **case_id**：`{dix['case_id']}`；**状态**：`{dix['status']}`；**分类**：`{dix['classification']}`（**目标 Pv 未复现**）")
    add(f"- **来源**：{_source_locator(dp)}；{dp['location']}；`{dp['source_kind']}`")
    add(f"- **原文短引文**：> {dp['quote']}")
    add(f"- **单位换算**：`{dix['formula']['unit_conversion']}` → 45 mW/cm³ = **{dout['unit_sanity']['value_converted_w_per_m3']:,.1f} W/m³** = {dout['unit_sanity']['equivalent_kw_per_m3']:.1f} kW/m³；与记录 `value_si = {dout['unit_sanity']['record_value_si']:,.1f} W/m³` 一致（`{_fmt(dout['unit_sanity']['matches_record_value_si'])}`）")
    vs = dout["volume_sanity"]
    add(f"- **体积核对（循环自洽，非独立 datasheet 值）**：`V_eff = P_total / p_v = {vs['total_core_loss_w']:.3f} W / {dout['unit_sanity']['value_converted_w_per_m3']:.0f} W/m³` = `{vs['derived_effective_volume_m3']:.3e} m³` = **{vs['derived_effective_volume_cm3']:.3f} cm³**；记录 core 文本给出的近似体积 `{vs['record_stated_approx_volume_cm3']} cm³`，一致（`{_fmt(vs['volume_matches_record_statement'])}`）。由 Ve/Ae 反推的隐含 le ≈ {_fmt(vs['implied_le_mm_from_derived_volume'], 3)} mm 仅作派生展示，不用于计算 Pv。")
    fb = dout["frequency_b_sanity"]
    add(f"- **频率 / B 内部一致性**：f = {fb['frequency_khz']:.1f} kHz（与 converter 文本中的 {fb['converter_text_frequency_khz']} kHz 一致：`{_fmt(fb['frequency_matches_converter_text'])}`）；B_pk(AC) = {fb['flux_density_peak_t']} T；ΔB(swing) = {fb['flux_density_swing_t']} T（waveform 文本 ΔB = {fb['waveform_text_delta_swing_t']} T、峰值 = {fb['waveform_text_peak_ac_t']} T，匹配：`{_fmt(fb['waveform_delta_matches'])}` / `{_fmt(fb['waveform_peak_matches'])}`）；ΔB / B_pk = {fb['swing_over_peak']:.3f}，`ΔB = 2·B_pk` 算术关系成立（`{_fmt(fb['swing_equals_2x_peak'])}`）。仅核对记录字段自洽，不验证正激 B(t)/占空比/直流偏置。")
    add(f"- **明确不可复现（目标量）**：`{fs['target']}` → `{fs['status']}`（`possible_from_record = false`）。缺口：温度（记录 `temperature_c: null`）、详细 B(t)/占空比/直流偏置、独立 Ve/le、3F35 的 Steinmetz/iGSE 参数（不在 41 条材料库中）。")
    mc = fs["material_dataset_check"]
    if mc.get("dataset_available"):
        add(f"- **材料库只读核查**：材料库可用材料 `{mc['materials_available']}`；`3F35` 是否在库：`{_fmt(mc['material_present'])}`。以记录温度调用：`{mc['lookup_with_record_temperature']['raised']}`；仅用于隔离缺材料错误的 25 °C 探针调用（不是记录输入/材料参数）：`{mc['lookup_with_probe_temperature_25c']['raised']}`")
    add("- **限制**：不从单点拟合 Steinmetz/iGSE 参数，不写入材料库，不把 45 mW/cm³ 当作材料数据、设计规则或误差上界；该值是 TI 研讨会设计例读曲线所得，非受控测量。")
    add("")

    # Classification table
    add("## 5. 其余 17 条可复现性分类（未复现；缺口原因）")
    add("")
    add("| case_id | 分类 | 状态 | 来源 / 页·位置 | 缺口/原因（上轮评估引用，不计为复现） |")
    add("|---|---|---|---|---|")
    for case in cases:
        if case["run_in_this_record"]:
            continue
        p = case["provenance"]
        src = f"DOI `{p['doi']}`" if p.get("doi") else f"`{p['attachment_key']}` / `{p['pdf_filename']}`"
        reason = case["classification_reason"].replace("|", "/")
        add(f"| `{case['case_id']}` | `{case['classification']}` | `{case['status']}` | {src}; {p['location']} | {reason} |")
    add("")
    add("### 5.1 缺失输入与上轮评估引用明细")
    add("")
    for case in cases:
        if case["run_in_this_record"]:
            continue
        pa = case["prior_assessment"]
        add(f"- **`{case['case_id']}`** — 分类 `{case['classification']}`；缺失输入：{', '.join(f'`{m}`' for m in case['missing_inputs'])}。上轮引用：`{pa['document']}` {pa['location']}：{pa['finding']}（`used_as_reproduction = false`）")
    add("")

    # Provenance index
    add("## 6. 全部 20 条 provenance 索引")
    add("")
    add("| # | case_ref | case_id | 报告值 | 来源（DOI / 本地哈希） | page / 位置 | status | classification |")
    add("|---:|---|---|---|---|---|---|---|")
    for index, case in enumerate(cases, start=1):
        p = case["provenance"]
        r = case["reported"]
        src = f"DOI `{p['doi']}`" if p.get("doi") else f"`{p['attachment_key']}` / `{p['pdf_filename']}` / `{p['pdf_sha256']}`"
        add(
            f"| {index} | `{case['case_ref']}` | `{case['case_id']}` | {r['value']} {r['unit']} | {src} | p.{p['page']} · {p['location']} | `{case['status']}` | `{case['classification']}` |"
        )
    add("")
    add("完整 quote、notes、scope_limits、license_note、doi/source_url、zotero_key、attachment_key、pdf_filename/pdf_sha256、dataset SHA-256 与逐条 formula/inputs/outputs 见同目录 JSON artifact。")
    add("")

    add("## 7. 限制与使用边界")
    add("")
    add("- 两条 `REPRODUCED_L0` 只复现理想一维铜套/铜筒闭式公式，仅限所声明的 L0 公式范围；不含焊盘/铜平面扩散、热界面材料、对流与辐射，不是板级热签核或热仿真验证。")
    add("- Dixon 仅 `UNIT_SANITY_ONLY`：目标 Pv(3F35, 500 kHz, 40 mT) 未复现；不从单点拟合 Steinmetz/iGSE 参数，不把 45 mW/cm³ 当作材料数据、设计规则或误差上界。")
    add("- 其余 17 条分类条目未做数值复现；上轮评估仅作分类引用（`used_as_reproduction = false`），不计为复现。")
    add("- 文献单点仅作 research-only benchmark reference，不是通用设计规则、误差上界或放行阈值；硬件状态为 `NOT_RELEASED`。")
    add("- 未运行 FEMM / Maxwell / PLECS / CFD / 实验；未修改任何数据集或旧 artifact。")
    add("")
    add("Artifact `limitations`（原文）：")
    add("")
    for item in artifact["limitations"]:
        add(f"- {item}")
    add("")
    add("## 8. 复算命令")
    add("")
    add("```powershell")
    add("python -B scripts/reproduce_curated_benchmarks_v016.py")
    add("python -B scripts/reproduce_curated_benchmarks_v016.py --out-dir <TEMP> --generated-at 2026-12-28T00:00:00Z")
    add("python -B -m unittest tests.test_reproduce_curated_benchmarks_v016 -v")
    add("```")
    add("")
    return "\n".join(lines)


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
        description="V0.1.6 curated literature benchmark L0 reproduction / reproducibility triage (read-only datasets)."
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
