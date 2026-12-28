# 文献基准 L0 复现记录（V0.1.6 / curated benchmarks v014 + v015）

- **记录 ID / schema**：`CURATED-BENCHMARK-L0-REPRO-V016` / `pmdos_curated_benchmark_reproduction_v016`（schema_version `0.1.6`）
- **生成时间（UTC）**：`2026-12-28T15:45:18Z`
- **硬件状态**：**NOT_RELEASED**（仅 research-only 文献基准核对，不构成设计规则、材料数据或放行证据）
- **输入（只读，未修改）**：
  - `datasets/literature/curated_benchmark_points_v014.jsonl`：10 行，25257 字节，SHA-256 `d5f943a4897926eb0a07f6bd08b52f9e20adf9ebd8b9a00ef54df0c7f865a952`
  - `datasets/literature/curated_benchmark_points_v015.jsonl`：10 行，37308 字节，SHA-256 `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c`
  - 材料库（只读检查 3F35 是否在库）：`datasets/core_loss/steinmetz_parameters_v013.jsonl`，SHA-256 `42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553`
  - 上轮评估（仅引用作分类，不计为复现）：`docs/research/benchmark_reproducibility_v015.md`，SHA-256 `ec905b5c071a530f50e9e5e4149e8fd2d3ecd634a3ac2355409d5c42da382a6e`
  - 上轮评估（仅引用作分类，不计为复现）：`docs/research/curated_benchmarks_v015.md`，SHA-256 `8083a639e7abc9cda8fe70176b41ce6518614428b9308edbcf9bb8646bbe1ea6`
- **范围**：仅从 JSONL 记录读取输入；v014 #9 Fineline 与 v015 #10 TI AN-2020 做 L0 闭式复算；v014 #10 Dixon 仅做单位/派生体积/频率-B sanity；其余 17 条逐条分类与缺口说明。**未运行 FEMM / Maxwell / 热求解器 / 实验，未回读 PDF，未修改数据集。**

## 1. 结论速览

| 状态 | 数量 | case_ids |
|---|---:|---|
| `REPRODUCED_L0` | 2 | `fineline2021_single_via_thermal_resistance_193k_per_w`, `ti2013_an2020_single_via_thermal_resistance_261k_per_w` |
| `UNIT_SANITY_ONLY` | 1 | `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt` |
| `NOT_REPRODUCIBLE_MISSING_INPUTS` | 17 | `xie2026_planar_rac_optimized_1mhz`, `xie2026_planar_rac_model_deviation_1mhz`, `li2023_matrix_planar_rac_proposed_500khz`, `pim_inductor_rac_55p6mohm_200khz`, `shen2026_litz_dowell_deviation_6pct`, `ranjram2019_via_array_1x5_isolation_fr_1p38`, `ranjram2019_via_termination_pair_edge_fr_2p1`, `shen2020_optimal_via_diameter_unfilled_0p25mm`, `souza2026_planar_rac_measured_ptb_160khz`, `souza2026_planar_leakage_measured_ptb_160khz`, `wang2025_3di_leakage_simulated_dom_550khz`, `wang2025_3di_secondary_rac_simulated_dom_550khz`, `li2026_planar_rac_3dfem_1mhz`, `sanusi2025_vertical_duplex_total_loss_measured_full_load`, `gorecki2026_thermal_model_deviation_dc_1p5k`, `ferroxcube2001_forward_pcb_temp_rise_500khz_32k`, `pi2025_der1054q_secondary_winding_temp_800v_112c` |

| 可复现性分类 | 数量 | case_ids |
|---|---:|---|
| `IMMEDIATE_L0`（可立即 L0） | 2 | `fineline2021_single_via_thermal_resistance_193k_per_w`, `ti2013_an2020_single_via_thermal_resistance_261k_per_w` |
| `NEEDS_FEMM`（需 FEMM） | 3 | `pim_inductor_rac_55p6mohm_200khz`, `ranjram2019_via_array_1x5_isolation_fr_1p38`, `ranjram2019_via_termination_pair_edge_fr_2p1` |
| `NEEDS_MAXWELL_3D`（需 Maxwell/3D） | 6 | `xie2026_planar_rac_optimized_1mhz`, `li2023_matrix_planar_rac_proposed_500khz`, `souza2026_planar_rac_measured_ptb_160khz`, `wang2025_3di_leakage_simulated_dom_550khz`, `wang2025_3di_secondary_rac_simulated_dom_550khz`, `li2026_planar_rac_3dfem_1mhz` |
| `NOT_REPRODUCIBLE_MISSING_INPUTS`（缺参数不可复现） | 9 | `xie2026_planar_rac_model_deviation_1mhz`, `shen2026_litz_dowell_deviation_6pct`, `shen2020_optimal_via_diameter_unfilled_0p25mm`, `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt`, `souza2026_planar_leakage_measured_ptb_160khz`, `sanusi2025_vertical_duplex_total_loss_measured_full_load`, `gorecki2026_thermal_model_deviation_dc_1p5k`, `ferroxcube2001_forward_pcb_temp_rise_500khz_32k`, `pi2025_der1054q_secondary_winding_temp_800v_112c` |

> 口径：`classification` 描述“目标量可复现的路径/缺口”，`status` 描述“本记录实际做到的数值工作”。只有 `status = REPRODUCED_L0` 的条目在本记录中被数值复算；`UNIT_SANITY_ONLY` 与 17 条分类条目不构成目标物理量的复现。上轮评估文档只作分类引用（`used_as_reproduction = false`）。

## 2. L0 完整复现（一）：v014 #9 Fineline 单过孔热阻 193 K/W

- **case_id**：`fineline2021_single_via_thermal_resistance_193k_per_w`；**状态**：`REPRODUCED_L0`；**分类**：`IMMEDIATE_L0`
- **来源**：`Schweitzer_2021_Fineline_Temperature-Management-PCB.pdf` (Zotero `U98NDAGF` / `NT95C2VX`, sha `3efd73cc8fbca9b2`)；p.5 worked 1-D analytical example (no table)；`ENGINEERING_TECHNICAL_GUIDE_CALCULATION`
- **原文短引文**：> We note: With a PCB thickness of 1.6mm, with a via diameter of 250µm and a copper thickness of 25µm in the sleeve, a single thermal via has a thermal resistance of 193 K/W.
- **输入来源（全部取自 JSONL 记录）**：`{'via_diameter_um': 'conditions.via_diameter_um', 'copper_plating_thickness_um': 'conditions.copper_plating_thickness_um', 'pcb_thickness_mm': 'conditions.pcb_thickness_mm', 'copper_thermal_conductivity_w_mk': 'conditions.copper_thermal_conductivity_w_mk', 'effective_area_mm2_recorded': 'conditions.effective_area_mm2', 'area_formula': 'conditions.area_formula', 'formula': 'conditions.formula', 'reported_value': 'value / value_si (unit K/W)'}`
- **公式**：`R_th = l / (lambda_Cu * A)`；`A = pi * (d + b) * b`；L0：`R_th = l / (k_Cu * A); A = pi * (d + b) * b = pi * b * (d + b)`
- **精确面积**：`A = pi*(d+b)*b = pi*b*(d+b)` = `2.159844949343e-08 m^2` = `0.02159845 mm^2`（与 `via_barrel_area(250e-6, 25e-6)` 同式；原文印刷 A = `0.021588` mm²）
- **复算结果**：精确 A → `R_th = l/(λCu·A)` = **192.915083 K/W**（对 193 K/W：差 -0.084917 K/W，-0.0440%）；按原文印刷 A → **193.008461 K/W**（+0.0044%）
- **容差判定**：两种口径对报告值 193 K/W 的相对差均 ≤ 0.1% → **PASS**；精确 A 与原文 A 相对差 +0.0484%（原文面积舍入，未静默修正）
- **限制**：仅 1-D 理想纯铜套导热；不含焊盘/铜平面扩散、热界面材料、对流/辐射；厂商技术指南算例（非实测、非 FEA、非同行评审）。

## 3. L0 完整复现（二）：v015 #10 TI AN-2020 单过孔热阻 261 K/W

> 说明：该条属于 v014/v015 其余 18 条（v014 #9/#10 之外）的分类范围；因其记录内 L0 输入齐全，本次在分类时一并独立复算，避免把“可立即 L0”的评估结论当成复现。

- **case_id**：`ti2013_an2020_single_via_thermal_resistance_261k_per_w`；**状态**：`REPRODUCED_L0`；**分类**：`IMMEDIATE_L0`
- **来源**：`TI_AN-2020_SNVA419C_Thermal-Design.pdf` (Zotero `HKFCH93L` / `MQ92ENHA`, sha `abed730cebeffb70`)；p.4 Table 1 and Eq. (3) (array examples p.7)；`ENGINEERING_TECHNICAL_GUIDE_CALCULATION`
- **原文短引文**：> θVIA 261 °C / W Thermal Via length = 0.165 cm (65 resistance of mils), 0.5 ounce copper typical 12 mil plating thickness = 0.00175 via. cm, drill hole radius = 6 mil (0.01524 cm), thermal conductivity of copper (λCu) = 4 W / (cm °C)
- **输入来源（全部取自 JSONL 记录）**：`{'via_length_cm': 'conditions.via_length_cm', 'drill_hole_radius_cm': 'conditions.drill_hole_radius_cm', 'copper_plating_thickness_cm': 'conditions.copper_plating_thickness_cm', 'copper_thermal_conductivity_w_per_cm_k': 'conditions.copper_thermal_conductivity_w_per_cm_k', 'formula': 'conditions.formula', 'reported_value': 'value / value_si (unit K/W)'}`
- **公式**：`theta_VIA = (1/lambda_Cu * Length) / (pi * (r^2 - (r - t)^2))`；L0：`theta_VIA = (1/lambda_Cu * L) / (pi * (r^2 - (r - t)^2)) = L / (k_Cu * A)`
- **精确面积**：`A = pi*(r^2-(r-t)^2) = pi*t*(2r-t)` = `1.579514246409e-08 m^2` = `0.000157951 cm^2`（与 `via_barrel_area(2r-2t, t)` 一致；记录整理者复算 `0.000157951` cm²）
- **复算结果**：`theta_VIA = L/(λCu·A)` = **261.156239 K/W**（对原文 261 K/W：差 +0.156239 K/W，+0.0599%；对记录整理者复算 261.16 K/W 相对差 -0.0014%）
- **容差判定**：≤ 0.1% → **PASS**
- **限制**：仅 1-D 纯铜筒；忽略 FR4、焊盘/铜平面扩散、热界面材料、对流/辐射与孔间耦合；p.7 “Rules of Thumb” 与 Table 1 数值冲突（原文疑笔误），仅使用 Table 1 几何。

## 4. 部分核对（仅 unit / derived-volume / frequency-B sanity）：v014 #10 Dixon 3F35 45 mW/cm³

> 明确边界：本节只做单位换算、派生体积与频率/B 字段自洽核对，**不是磁芯损耗 Pv 的复现**，也不冒充完整复现。

- **case_id**：`dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt`；**状态**：`UNIT_SANITY_ONLY`；**分类**：`NOT_REPRODUCIBLE_MISSING_INPUTS`（**目标 Pv 未复现**）
- **来源**：`Dixon_TI_Topic4_Designing-Planar-Magnetics.pdf` (Zotero `TLFQ9RWZ` / `2897VZG3`, sha `816eae50c4b64de7`)；p.19 (printed page 4-17) design example text；`ENGINEERING_PRESENTATION`
- **原文短引文**：> Working backwards on the core loss curve for 3F35 at 40mT, core loss is 45mW/cm3
- **单位换算**：`1 mW/cm^3 = 1e-3 W / 1e-6 m^3 = 1000 W/m^3` → 45 mW/cm³ = **45,000.0 W/m³** = 45.0 kW/m³；与记录 `value_si = 45,000.0 W/m³` 一致（`true`）
- **体积核对（循环自洽，非独立 datasheet 值）**：`V_eff = P_total / p_v = 0.090 W / 45000 W/m³` = `2.000e-06 m³` = **2.000 cm³**；记录 core 文本给出的近似体积 `2.0 cm³`，一致（`true`）。由 Ve/Ae 反推的隐含 le ≈ 28.571 mm 仅作派生展示，不用于计算 Pv。
- **频率 / B 内部一致性**：f = 500.0 kHz（与 converter 文本中的 500.0 kHz 一致：`true`）；B_pk(AC) = 0.04 T；ΔB(swing) = 0.08 T（waveform 文本 ΔB = 0.08 T、峰值 = 0.04 T，匹配：`true` / `true`）；ΔB / B_pk = 2.000，`ΔB = 2·B_pk` 算术关系成立（`true`）。仅核对记录字段自洽，不验证正激 B(t)/占空比/直流偏置。
- **明确不可复现（目标量）**：`Pv(3F35, 500 kHz, 40 mT peak AC) [mW/cm^3 or W/m^3]` → `UNVERIFIED_NOT_REPRODUCED`（`possible_from_record = false`）。缺口：温度（记录 `temperature_c: null`）、详细 B(t)/占空比/直流偏置、独立 Ve/le、3F35 的 Steinmetz/iGSE 参数（不在 41 条材料库中）。
- **材料库只读核查**：材料库可用材料 `['3C90', '3C94', '3C95', '3C96', '3C98', '3F3', '3F36', '3F4', 'N87', 'PC95']`；`3F35` 是否在库：`false`。以记录温度调用：`ValueError: temperature_c is required and must be a finite number, got None`；仅用于隔离缺材料错误的 25 °C 探针调用（不是记录输入/材料参数）：`ValueError: no Steinmetz records found for material '3F35'; available materials: ['3C90', '3C94', '3C95', '3C96', '3C98', '3F3', '3F36', '3F4', 'N87', 'PC95']; no default material is selected`
- **限制**：不从单点拟合 Steinmetz/iGSE 参数，不写入材料库，不把 45 mW/cm³ 当作材料数据、设计规则或误差上界；该值是 TI 研讨会设计例读曲线所得，非受控测量。

## 5. 其余 17 条可复现性分类（未复现；缺口原因）

| case_id | 分类 | 状态 | 来源 / 页·位置 | 缺口/原因（上轮评估引用，不计为复现） |
|---|---|---|---|---|
| `xie2026_planar_rac_optimized_1mhz` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.3390/electronics15102032`; p.18 Table 3 (averaged row) | 目标 80.55 mΩ 是 8 层 4:1 样机的实测 AC 电阻（优化互连结构）。记录只有频率、连接表、每层铜厚（L1-L4）与总值，缺箔宽、匝长、层间介质/完整叠层、过孔/端接几何、温度与夹具接触/焊点寄生。现有 L1 只能在假设宽/长/层序后给出 1-D 估算，不能算绝对值；完整复现需补齐几何后建 Maxwell 3D 全结构。 |
| `xie2026_planar_rac_model_deviation_1mhz` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.3390/electronics15102032`; p.15 Table 2 and text | 目标 11.11 mΩ 是论文理论计算(73.14 mΩ)、论文 3D FEM(79.93 mΩ)与实测(84.25 mΩ)之间的偏差，需同时重建论文理论模型、论文 3D FEM 与实测样机。记录缺样机几何/温度/夹具，也缺论文理论方程、去除外部端子与层间互连的精确定义及 FEM 设置；现有 L1/Dowell 不等同于论文理论模型。 |
| `li2023_matrix_planar_rac_proposed_500khz` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/JESTPE.2022.3215623`; p.7 Table II (Fig. 11 sweep context) | 目标 4.24 mΩ 为 Ansys Maxwell 3D 仿真的 13 层矩阵平面变压器折算原边 AC 电阻。记录给频率、层数、2 oz 铜、匝比、LLC 工况与磁芯占位，但完整 3-D 绕组几何只在原文 Fig. 4-9，缺线宽/匝长/磁芯窗口/层间介质与叠层/端口激励设置，温度未报告；需补齐几何后建 Maxwell 3D。 |
| `pim_inductor_rac_55p6mohm_200khz` | `NEEDS_FEMM` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/tie.2012.2186777`; p.11 text (Table V p.10 context; Fig. 13 annotation) | 目标 55.6 mΩ（=16.4×Rdc）由 0.5 mm 气隙边缘磁通主导。记录缺绕组宽/长/层数、气隙位置与数量、绕组-气隙距离、磁芯窗口、夹具/电路杂散与温度。现有 L1 无气隙 fringing，FEMM 2D AC 探针仅单箔，需先补齐几何并新增带磁芯+气隙的 FEMM 2D AC（或 Maxwell 3D）能力。 |
| `shen2026_litz_dowell_deviation_6pct` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.13234/j.issn.2095-2805.2026.1.10`; p.9 text (conclusion repeated p.10; Table 1 p.8) | 目标 6% 是 Dowell 类互阻参数（Rp/Rs/Rm）相对 2D FEM 在 100 kHz-1 MHz 的最大相对误差；记录只给最大值及 30%（Bessel）/约 15%（所提模型对实测 ESR）对照，缺逐频点数据、利兹线束/绞合/孔隙结构与 2D FEM 设置；对象为利兹线变压器而非 PCB 箔，平台无利兹线模型。 |
| `ranjram2019_via_array_1x5_isolation_fr_1p38` | `NEEDS_FEMM` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/COMPEL.2019.8769642`; p.2 text and Fig. 1 caption | 目标 FR=Rac/Rdc=1.38 为 1×5 孤立过孔阵列的 2D ANSYS Maxwell 仿真；记录给 a=s=10 mil、1 MHz、1 A peak，但镀层厚度与孔高/板厚未单列（25.4 µm 薄镀层仅为文字量级），温度/电导率未单列，FR 口径是否含焊盘未明。现有 FEMM AC 仅单箔、coupled barrel 为 0 Hz DC、Maxwell via coupon 仅 2via/3x3；需新增 2D 多过孔阵列 AC 模型并显式声明薄镀层/孔高假设与敏感性。 |
| `ranjram2019_via_termination_pair_edge_fr_2p1` | `NEEDS_FEMM` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/COMPEL.2019.8769642`; p.5 text and Fig. 6 caption | 目标 edge 构型 FR=2.1（broadside 1.61）为两 1×5 过孔阵列、各载 1 A 反向正弦电流的 2D ANSYS Maxwell 仿真；缺镀层厚度/孔高/温度，另缺 edge 与 broadside 完整几何定义、dt=0.8 mm 的量测基准及焊盘/邻铜是否计入。需在两阵列反相 2D via-array AC 模型建立后才能复现。 |
| `shen2020_optimal_via_diameter_unfilled_0p25mm` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/TPEL.2019.2915029`; p.6 text (Eq. 7 / Fig. 4(b),(c) on p.4-6) | 目标 0.25 mm 最优孔径与 44%/23%/0.866 均来自论文解析热阻模型 Eq.(5)-(7) 与 Fig. 4；记录给 s=0.2 mm、t=0.4/1.6 mm 与 k_filler 取值，但缺方程具体形式、归一化热阻定义、阵列规模/孔径搜索区间、铜厚/焊盘/FR-4 材料与边界条件，且平台无热阻/热网络模型。需先回读原文 Eq.(5)-(7) 并数字化 Fig. 4 后才能建 L0 热模型；不是电气 Rac 最优。 |
| `souza2026_planar_rac_measured_ptb_160khz` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.18618/rep.e202623`; p.7 Table 5 (PT-B column, Rpca row at 160 kHz) | 目标 1.42 Ω（PT-B 原边 Rac@160 kHz，Rac/Rdc=2.958）含 0.178 mm 气隙边缘磁通、PTH 过孔与 3-D 对齐效应；记录只给外层铜厚约 90 µm（规格 35 µm），逐层铜厚、测量温度与 Rpca 接线条件未知。上轮评估只认为可在显式层排列/厚度假设下作多层 1-D 对照，不能直接用单箔公式或精确 2D/3D 复现；绝对值复现需补全几何后做 Maxwell 3D。 |
| `souza2026_planar_leakage_measured_ptb_160khz` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.18618/rep.e202623`; p.7 Table 5 (PT-B column, Llk row at 160 kHz) | 目标 1.98 µH 为 PT-B 实测漏感；仓库无漏感解析/2D 提取模型，记录缺逐层几何/对齐公差、测量温度与短路接线细节；论文 2-D FEA 的 PPSS/PSSP 参考值不能替代 3-D 对齐样机实测。可作未来漏感模型/LLC 参数目标，不能直接复现。 |
| `wang2025_3di_leakage_simulated_dom_550khz` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/tpel.2025.3574041`; p.6 Table II (DOM column, leakage inductance row) | 目标 61.9 nH（DOM）为 Ansys Maxwell 3D 仿真漏感；记录给频率、6 oz 铜、三块 4 层板与磁芯，但 3Di 垂直互连/过孔/各层走线版图只在图中，Table II 未明确折算边且温度未报告。需重建完整 3-D 几何后做 Maxwell 3D；现有 FEMM 单箔/2D 探针不能捕捉垂直互连与端接。 |
| `wang2025_3di_secondary_rac_simulated_dom_550khz` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/tpel.2025.3574041`; p.6 Table II (DOM column, secondary AC resistance row) | 目标 4.2 mΩ（DOM 副边）为含过孔/端子/3D 垂直互连的 Maxwell 3D 仿真总 AC 电阻；记录缺各层走线长宽、Rdc 锚点与 3D 互连几何，温度未报告。6 oz 铜@550 kHz 的 h/δ≈2.36 仅可作单层趋势参考，不能复现 4.2 mΩ。 |
| `li2026_planar_rac_3dfem_1mhz` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.24295/cpsstpea.2026.00017`; p.9 Table V (1000 kHz row, 3-D FEM column) | 目标 54.3 mΩ 为 1 MHz 3-D FEM 仿真 AC 电阻（2-D FEM 52.3 mΩ）；记录给铜厚 0.08 mm、线宽 2.56 mm、层数、频率与 100 kHz 激励，但总 Rac 由 8 层串联+边缘效应+端接决定，3D 几何只在图中，100 kHz 之外 3D 扫频激励幅值未述。0.08 mm 铜@1 MHz 的 h/δ≈1.21 仅可作单层量级校核；复现需重建几何并做 3-D FEM。 |
| `sanusi2025_vertical_duplex_total_loss_measured_full_load` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/TPEL.2025.3569233`; p.12 text (full-load loss distribution, Fig. 30 reference) | 目标 59.8 W 为含开关导通损耗的变换器级实测总损耗（模型 57.6 W 为论文自己的模型）；Fig. 30 分项仅有图形无数值表，缺纯变压器磁芯/绕组损耗拆分、环境温度与模型方程。不能当作纯变压器损耗复现；仅可作系统级损耗/效率预算的量级 sanity。 |
| `gorecki2026_thermal_model_deviation_dc_1p5k` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.3390/electronics15071394`; p.8 text (Fig. 3 DC-supply test; Table 4 on p.7) | 目标 1.5 K 为 DC 励磁下紧凑热模型与实测的偏差；Table 4 热阻由同一批样机实测温度拟合（标定后一致性，非盲测），需 6 节点自热/互热阻矩阵与损耗模型；平台无平面变压器热网络，AC 工况仅有曲线无数值误差界，环境温度原文有 21 °C（p.7）与 20 °C（p.8）两处。 |
| `ferroxcube2001_forward_pcb_temp_rise_500khz_32k` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `8VFEEEFY` / `Ferroxcube_Design-of-Planar-Power-Transformers.pdf`; p.12 (printed page 11) thermocouple measurement text | 目标 32 K 为 500 kHz AC RMS 电流下单块 10 层 PCB 的热电偶实测温升（加 E-E14 磁芯前）；记录给电流、叠层与走线宽，但无损耗分解、热电偶位置与气流条件，平台无 PCB 热模型/CFD，无法从输入算出 32 K；仅作工程热设计 sanity 参照。 |
| `pi2025_der1054q_secondary_winding_temp_800v_112c` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `ZMSIBERH` / `PI_2025_DER-1054Q_120W-Planar-Transformer-800V.pdf`; p.45 Table 9 (800 VDC column, secondary winding row) | 目标 112 °C 为厂商热箱实测（60 °C 环境、800 VDC/10 A、至少 1 h）副边 PCB 绕组绝对温度，含邻近半导体加热；记录无损耗分解/热阻网络/热电偶位置公差，现有模型不能由 2 层 1 mm FR4、2.5 oz 铜、58 kHz 等输入算出 112 °C；仅作 800 V 级平面变压器温升量级/边界参考。 |

### 5.1 缺失输入与上轮评估引用明细

- **`xie2026_planar_rac_optimized_1mhz`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`foil_width`, `winding_turn_length`, `interlayer_dielectric_thickness_and_full_stackup`, `via_termination_and_lead_geometry`, `temperature_c`, `fixture_contact_resistance_and_solder_parasitics`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.1, §2.2 #1, §4 P1：判定 C 不可直接复现（仅文献比较）；完整复现需先回读原文补齐几何/叠层/温度，再建 Maxwell 3D 全结构；§3 注明已有 REPRO-XIE-2026-3LAYER 是 Section 2.2 另一算例，不是本条。（`used_as_reproduction = false`）
- **`xie2026_planar_rac_model_deviation_1mhz`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`foil_width`, `winding_turn_length`, `interlayer_dielectric_and_stackup`, `via_termination_geometry`, `temperature_c`, `fixture_contact_and_solder_parasitics`, `paper_theoretical_model_equations_and_removed_part_definitions`, `paper_3d_fem_geometry_port_and_mesh_settings`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.2 #2, §3.1-§3.2：判定 C 不可直接复现（仅文献比较）；目标本身是模型偏差幅度；现有 REPRO-XIE-2026-3LAYER 不覆盖本条，不能把该 REPRODUCED 记为 Xie Table 2 基准点已复现。（`used_as_reproduction = false`）
- **`li2023_matrix_planar_rac_proposed_500khz`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`full_3d_winding_geometry_fig4_to_fig9`, `trace_width_and_turn_length`, `matrix_core_geometry_and_window`, `interlayer_dielectric_and_stackup`, `3d_excitation_port_and_symmetry_settings`, `temperature_c`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.2 #3, §4 P1：判定 C 不可直接复现（仅文献比较）；Rac/Rdc≈4.99 仅作量级背景；先回读 Fig. 4-9 重建几何，再建 Maxwell 3D（现有 Maxwell 无 13 层矩阵变压器模型）。（`used_as_reproduction = false`）
- **`pim_inductor_rac_55p6mohm_200khz`** — 分类 `NEEDS_FEMM`；缺失输入：`winding_width_and_length`, `layer_count_and_turn_layout`, `air_gap_location_and_count`, `winding_to_gap_distance`, `core_window_geometry`, `fixture_and_circuit_stray_parameters`, `temperature_c`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.2 #4, §4 P1：判定 C 不可直接复现；需新增带磁芯+气隙的 FEMM 2D AC 或 Maxwell 3D 能力，并先补齐绕组/气隙几何与温度；L1 最多是在假设几何下忽略 fringing 的下界，不能对照 55.6 mΩ 或 16.4×。（`used_as_reproduction = false`）
- **`shen2026_litz_dowell_deviation_6pct`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`per_frequency_Rp_Rs_Rm_values`, `litz_bundle_strand_transposition_porosity_and_fill_structure`, `winding_length_and_core_window_geometry`, `2d_fem_mesh_and_boundary_setup`, `litz_wire_loss_model`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.2 #5, §4 P2：判定 C 不可直接复现（仅文献比较，且与 PCB 箔验证不同类）；L1 是实心箔模型，不能把 6% 当作 PCB 平面绕组误差上界；不纳入近期 PCB 箔平台验证。（`used_as_reproduction = false`）
- **`ranjram2019_via_array_1x5_isolation_fr_1p38`** — 分类 `NEEDS_FEMM`；缺失输入：`plating_thickness_explicit_for_this_case`, `via_height_or_board_thickness`, `temperature_or_conductivity`, `whether_pads_or_termination_copper_are_included_in_FR`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.2 #6, §4 P2：判定 C 不可直接复现；需在 FEMM 2D AC 中新增多圆导体/过孔阵列模型（薄镀层 25.4 µm、孔高为显式假设），能力建立前不能声称复现；现有 Maxwell via3d 是 100 kHz 2via/3x3 coupon，不是 1×5 孤立 2D 阵列。（`used_as_reproduction = false`）
- **`ranjram2019_via_termination_pair_edge_fr_2p1`** — 分类 `NEEDS_FEMM`；缺失输入：`plating_thickness`, `via_height_or_board_thickness`, `temperature_or_conductivity`, `complete_edge_and_broadside_geometry_definition`, `dt_0p8mm_measurement_reference`, `whether_pads_or_neighbor_copper_are_included`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.2 #7, §4 P2：判定 C 不可直接复现；需在 #6 的多过孔 2D AC 模型上增加两阵列反相激励；现有 FEMM 单箔探针、0 Hz coupled 与 Maxwell 2via coupon 均不具备该几何。（`used_as_reproduction = false`）
- **`shen2020_optimal_via_diameter_unfilled_0p25mm`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`eq5_to_eq7_exact_expressions`, `normalized_thermal_resistance_definition`, `array_size_and_diameter_search_range`, `copper_thickness_and_pad_geometry`, `boundary_conditions_and_material_properties`, `digitized_fig4_curves`, `thermal_network_or_thermal_model`。上轮引用：`docs/research/benchmark_reproducibility_v015.md` §2.2 #8, §4 P2：判定 C 不可直接复现；需回读原文 Eq.(5)-(7) 与 Fig. 4 定义并实现 L0 热阻模型，Icepak CFD/实验不在平台能力内；注意本条是热最优、不是电气 Rac/均流最优。（`used_as_reproduction = false`）
- **`souza2026_planar_rac_measured_ptb_160khz`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`layer_by_layer_copper_thickness_of_PT-B_beyond_external_approx_90um`, `measurement_temperature`, `Rpca_wiring_and_fixture_conditions`, `full_3d_winding_alignment_via_and_termination_geometry`, `air_gap_fringing_geometry_model`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #1：可（Dowell/1-D 多层对照，需设置层排列假设）；但气隙边缘磁通、3D 对齐与逐层铜厚未知，不能直接跑 FEMM 2-D/Maxwell 3-D 精确复现，也不能用单箔 m=1 slab 公式直接算 2.958。（`used_as_reproduction = false`）
- **`souza2026_planar_leakage_measured_ptb_160khz`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`leakage_inductance_physical_model_or_3d_geometry`, `layer_by_layer_geometry_and_alignment_tolerances`, `measurement_temperature`, `frequency_sweep_range_and_short_circuit_wiring_details`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #2：不可直接（仓库暂无漏感解析模型；可作未来模型/LLC 参数目标）；几何/匝数/频率/气隙/铜厚齐全，但需重建 4 层交错版图且无现成漏感模型。（`used_as_reproduction = false`）
- **`wang2025_3di_leakage_simulated_dom_550khz`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`complete_3d_interconnect_via_and_per_layer_trace_geometry`, `reference_side_of_leakage`, `temperature_c`, `3d_solver_setup_and_excitation`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #3：不可直接（仅部分：3D 仿真参考/趋势）；完整 3D 绕组/过孔版图只在图中，Table II 未给折算边与 Rdc；61.9 nH 量级可作 LLC 趋势 sanity check，不是实测复现。（`used_as_reproduction = false`）
- **`wang2025_3di_secondary_rac_simulated_dom_550khz`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`per_layer_trace_length_and_width`, `via_and_vertical_3d_interconnect_geometry`, `dc_resistance_anchor`, `temperature_c`, `winding_connection_and_reference_side_details`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #4：不可直接（部分：铜厚/频率趋势）；总副边 AC 电阻含过孔/端子/3D 互连，缺每层长度/宽度与 Rdc，不能直接复现 4.2 mΩ；p.9 实测等效电阻是变换器级不同物理量。（`used_as_reproduction = false`）
- **`li2026_planar_rac_3dfem_1mhz`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`full_3d_winding_length_and_termination_geometry_fig16_fig21`, `excitation_amplitude_for_3d_sweep_above_100khz`, `temperature_c`, `2d_and_3d_fem_mesh_and_boundary_setup`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #5：部分可（2-D/3-D FEM 基准；Dowell 仅单层近似）；1 MHz 超出当前 FEMM AC 探针已验证频率（0/100/400 kHz），需从 Fig. 16/21 重建 3D/FEMM 几何；不能直接代入 m=1 公式得到 54.3 mΩ。（`used_as_reproduction = false`）
- **`sanusi2025_vertical_duplex_total_loss_measured_full_load`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`digitized_fig30_loss_breakdown`, `transformer_only_core_and_winding_loss_values`, `ambient_temperature_c`, `component_waveforms_switching_and_magnetic_material_parameters`, `full_3d_geometry_and_paper_model_equations`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #6：不可直接（仅系统级损耗量级 sanity check）；59.8 W 是含开关导通损耗的变换器总损耗，不能当作纯变压器绕组/磁芯损耗验证点；需先数字化 Fig. 30 才能拆出变压器部分。（`used_as_reproduction = false`）
- **`gorecki2026_thermal_model_deviation_dc_1p5k`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`compact_thermal_network_equations`, `table4_thermal_resistances_for_all_six_transformers`, `per_winding_and_core_loss_inputs`, `boundary_conditions_and_airflow`, `planar_transformer_thermal_network_model`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #7：不可直接（仓库无平面变压器热网络；可作未来热模型基准）；Table 4 参数由实测温度拟合，1.5 K 不是独立盲测；当前只有过孔一维热阻/解析能力，无平面变压器热网络求解器。（`used_as_reproduction = false`）
- **`ferroxcube2001_forward_pcb_temp_rise_500khz_32k`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`pcb_loss_dissipation_and_loss_breakdown`, `thermocouple_positions_airflow_and_boundary_conditions`, `pcb_thermal_model_or_cfd`, `material_thermal_properties_and_stackup_details`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #8：不可直接（工程热设计 sanity check）；32 K 是 PCB 在未说明气流下热电偶温升，对应损耗未单独给出，需热 CFD/热阻网络才能预测，当前无 PCB 热模型。（`used_as_reproduction = false`）
- **`pi2025_der1054q_secondary_winding_temp_800v_112c`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`loss_breakdown_and_thermal_resistance_network`, `thermocouple_positions_tolerances_and_airflow`, `neighboring_semiconductor_heat_coupling`, `planar_transformer_thermal_model`。上轮引用：`docs/research/curated_benchmarks_v015.md` §5 #9：不可直接（800 V 级温升量级参考）；无损耗分解/热阻网络，绝对温度受系统邻近器件加热影响，当前模型不能由给定输入算出 112 °C；厂商设计报告非同行评审、单样机。（`used_as_reproduction = false`）

## 6. 全部 20 条 provenance 索引

| # | case_ref | case_id | 报告值 | 来源（DOI / 本地哈希） | page / 位置 | status | classification |
|---:|---|---|---|---|---|---|---|
| 1 | `v014#1` | `xie2026_planar_rac_optimized_1mhz` | 80.55 mohm | DOI `10.3390/electronics15102032` | p.18 · p.18 Table 3 (averaged row) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 2 | `v014#2` | `xie2026_planar_rac_model_deviation_1mhz` | 11.11 mohm | DOI `10.3390/electronics15102032` | p.15 · p.15 Table 2 and text | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 3 | `v014#3` | `li2023_matrix_planar_rac_proposed_500khz` | 4.24 mohm | DOI `10.1109/JESTPE.2022.3215623` | p.7 · p.7 Table II (Fig. 11 sweep context) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 4 | `v014#4` | `pim_inductor_rac_55p6mohm_200khz` | 55.6 mohm | DOI `10.1109/tie.2012.2186777` | p.11 · p.11 text (Table V p.10 context; Fig. 13 annotation) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_FEMM` |
| 5 | `v014#5` | `shen2026_litz_dowell_deviation_6pct` | 6 % | DOI `10.13234/j.issn.2095-2805.2026.1.10` | p.9 · p.9 text (conclusion repeated p.10; Table 1 p.8) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 6 | `v014#6` | `ranjram2019_via_array_1x5_isolation_fr_1p38` | 1.38 1 | DOI `10.1109/COMPEL.2019.8769642` | p.2 · p.2 text and Fig. 1 caption | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_FEMM` |
| 7 | `v014#7` | `ranjram2019_via_termination_pair_edge_fr_2p1` | 2.1 1 | DOI `10.1109/COMPEL.2019.8769642` | p.5 · p.5 text and Fig. 6 caption | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_FEMM` |
| 8 | `v014#8` | `shen2020_optimal_via_diameter_unfilled_0p25mm` | 0.25 mm | DOI `10.1109/TPEL.2019.2915029` | p.6 · p.6 text (Eq. 7 / Fig. 4(b),(c) on p.4-6) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 9 | `v014#9` | `fineline2021_single_via_thermal_resistance_193k_per_w` | 193 K/W | `NT95C2VX` / `Schweitzer_2021_Fineline_Temperature-Management-PCB.pdf` / `3efd73cc8fbca9b2` | p.5 · p.5 worked 1-D analytical example (no table) | `REPRODUCED_L0` | `IMMEDIATE_L0` |
| 10 | `v014#10` | `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt` | 45 mW/cm^3 | `2897VZG3` / `Dixon_TI_Topic4_Designing-Planar-Magnetics.pdf` / `816eae50c4b64de7` | p.19 · p.19 (printed page 4-17) design example text | `UNIT_SANITY_ONLY` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 11 | `v015#1` | `souza2026_planar_rac_measured_ptb_160khz` | 1.42 ohm | DOI `10.18618/rep.e202623` | p.7 · p.7 Table 5 (PT-B column, Rpca row at 160 kHz) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 12 | `v015#2` | `souza2026_planar_leakage_measured_ptb_160khz` | 1.98 uH | DOI `10.18618/rep.e202623` | p.7 · p.7 Table 5 (PT-B column, Llk row at 160 kHz) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 13 | `v015#3` | `wang2025_3di_leakage_simulated_dom_550khz` | 61.9 nH | DOI `10.1109/tpel.2025.3574041` | p.6 · p.6 Table II (DOM column, leakage inductance row) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 14 | `v015#4` | `wang2025_3di_secondary_rac_simulated_dom_550khz` | 4.2 mohm | DOI `10.1109/tpel.2025.3574041` | p.6 · p.6 Table II (DOM column, secondary AC resistance row) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 15 | `v015#5` | `li2026_planar_rac_3dfem_1mhz` | 54.3 mohm | DOI `10.24295/cpsstpea.2026.00017` | p.9 · p.9 Table V (1000 kHz row, 3-D FEM column) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 16 | `v015#6` | `sanusi2025_vertical_duplex_total_loss_measured_full_load` | 59.8 W | DOI `10.1109/TPEL.2025.3569233` | p.12 · p.12 text (full-load loss distribution, Fig. 30 reference) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 17 | `v015#7` | `gorecki2026_thermal_model_deviation_dc_1p5k` | 1.5 K | DOI `10.3390/electronics15071394` | p.8 · p.8 text (Fig. 3 DC-supply test; Table 4 on p.7) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 18 | `v015#8` | `ferroxcube2001_forward_pcb_temp_rise_500khz_32k` | 32 K | `8VFEEEFY` / `Ferroxcube_Design-of-Planar-Power-Transformers.pdf` / `fb118ecbe155a7ed` | p.12 · p.12 (printed page 11) thermocouple measurement text | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 19 | `v015#9` | `pi2025_der1054q_secondary_winding_temp_800v_112c` | 112 degC | `ZMSIBERH` / `PI_2025_DER-1054Q_120W-Planar-Transformer-800V.pdf` / `8f9d6bafd3ab166c` | p.45 · p.45 Table 9 (800 VDC column, secondary winding row) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 20 | `v015#10` | `ti2013_an2020_single_via_thermal_resistance_261k_per_w` | 261 K/W | `MQ92ENHA` / `TI_AN-2020_SNVA419C_Thermal-Design.pdf` / `abed730cebeffb70` | p.4 · p.4 Table 1 and Eq. (3) (array examples p.7) | `REPRODUCED_L0` | `IMMEDIATE_L0` |

完整 quote、notes、scope_limits、license_note、doi/source_url、zotero_key、attachment_key、pdf_filename/pdf_sha256、dataset SHA-256 与逐条 formula/inputs/outputs 见同目录 JSON artifact。

## 7. 限制与使用边界

- 两条 `REPRODUCED_L0` 只复现理想一维铜套/铜筒闭式公式，仅限所声明的 L0 公式范围；不含焊盘/铜平面扩散、热界面材料、对流与辐射，不是板级热签核或热仿真验证。
- Dixon 仅 `UNIT_SANITY_ONLY`：目标 Pv(3F35, 500 kHz, 40 mT) 未复现；不从单点拟合 Steinmetz/iGSE 参数，不把 45 mW/cm³ 当作材料数据、设计规则或误差上界。
- 其余 17 条分类条目未做数值复现；上轮评估仅作分类引用（`used_as_reproduction = false`），不计为复现。
- 文献单点仅作 research-only benchmark reference，不是通用设计规则、误差上界或放行阈值；硬件状态为 `NOT_RELEASED`。
- 未运行 FEMM / Maxwell / PLECS / CFD / 实验；未修改任何数据集或旧 artifact。

Artifact `limitations`（原文）：

- L0 closed-form checks cover only ideal 1-D copper sleeves/barrels; pad/plane spreading, thermal interface materials, convection and radiation are excluded. Not a board-level thermal validation.
- Dixon entry is UNIT_SANITY_ONLY: unit conversion and derived volume/frequency-B consistency are checked, but Pv(3F35, 500 kHz, 40 mT) is NOT reproduced and 3F35 material parameters are not fitted or added.
- Classification-only entries (17) were not numerically reproduced; prior assessment findings are cited only as triage input and are not reproduction evidence.
- No FEMM, Maxwell, PLECS, CFD or experimental work was performed. All literature points remain research-only references, not design rules, not material data, not error bounds.
- hardware_status is NOT_RELEASED; nothing in this artifact authorizes fabrication, thermal qualification, insulation coordination or energization.

## 8. 复算命令

```powershell
python -B scripts/reproduce_curated_benchmarks_v016.py
python -B scripts/reproduce_curated_benchmarks_v016.py --out-dir <TEMP> --generated-at 2026-12-28T00:00:00Z
python -B -m unittest tests.test_reproduce_curated_benchmarks_v016 -v
```
