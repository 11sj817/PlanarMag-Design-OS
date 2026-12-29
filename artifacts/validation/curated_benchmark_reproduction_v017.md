# 文献基准 L0 复现记录（V0.1.7 / curated benchmarks v016 新增 10 条）

- **记录 ID / schema**：`CURATED-BENCHMARK-L0-REPRO-V017` / `pmdos_curated_benchmark_reproduction_v017`（schema_version `0.1.7`）
- **生成时间（UTC）**：`2026-12-29T02:25:32Z`
- **硬件状态**：**NOT_RELEASED**（仅 research-only 文献基准核对，不构成设计规则、材料数据或放行证据）
- **输入（只读，未修改；文本哈希按 LF 规范化）**：
  - `datasets/literature/curated_benchmark_points_v016.jsonl`：10 行，37488 字节，SHA-256 `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`
  - 材料库（只读检查/哈希；未选取或拟合参数）：`datasets/core_loss/steinmetz_parameters_v013.jsonl`，41 行，125341 字节，SHA-256 `42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553`；可用材料 `['3C90', '3C94', '3C95', '3C96', '3C98', '3F3', '3F36', '3F4', 'N87', 'PC95']`
  - 上轮整理/可用性评估（仅引用作分类，不计为复现）：`docs/research/curated_benchmarks_v016.md`，SHA-256 `56fcd8fd30da0017760dd35ae910de485040812b6475e61e44c9aa12fb86696c`
- **范围**：仅从 v016 JSONL 记录读取输入；#10 Siemens 过孔桶 DC 电阻做 L0 闭式复算；4 条（Hu 2001 解析误差 23%、Mensouri 2025 副边 Rac 0.2 mΩ、Souza 2026 PT-B 65.2 °C、Mukherjee 2021 预测损耗 55 W）仅做记录内单位/算术 sanity；其余 5 条逐条分类与缺口说明。**未运行 FEMM / Maxwell / 热求解器 / 实验，未回读 PDF，未修改数据集。**

## 1. 结论速览

| 状态 | 数量 | case_ids |
|---|---:|---|
| `REPRODUCED_L0` | 1 | `siemens2022_via_barrel_dc_resistance_calc_3p47mohm` |
| `UNIT_SANITY_ONLY` | 4 | `hu2001_planar_inductor_analytic_rac_error_23pct`, `mensouri2025_matrix_secondary_rac_fea_300khz`, `souza2026_ptb_max_temperature_measured_operating_65p2c`, `mukherjee2021_mv_planar_transformer_loss_predicted_55w` |
| `NOT_REPRODUCIBLE_MISSING_INPUTS` | 5 | `lin2026_asym_leakage_measured_600khz`, `hu2001_planar_inductor_rac_fea_1mhz`, `mensouri2025_matrix_integrated_leakage_fea_15p33uh`, `prakash2026_planar_secondary_winding_loss_simulated_12p2w`, `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` |

| 可复现性分类 | 数量 | case_ids |
|---|---:|---|
| `IMMEDIATE_L0`（可立即 L0） | 1 | `siemens2022_via_barrel_dc_resistance_calc_3p47mohm` |
| `NEEDS_FEMM`（需 FEMM） | 1 | `hu2001_planar_inductor_rac_fea_1mhz` |
| `NEEDS_MAXWELL_3D`（需 Maxwell/3D） | 5 | `lin2026_asym_leakage_measured_600khz`, `mensouri2025_matrix_secondary_rac_fea_300khz`, `mensouri2025_matrix_integrated_leakage_fea_15p33uh`, `prakash2026_planar_secondary_winding_loss_simulated_12p2w`, `mukherjee2021_mv_planar_transformer_loss_predicted_55w` |
| `NOT_REPRODUCIBLE_MISSING_INPUTS`（缺参数不可复现） | 3 | `hu2001_planar_inductor_analytic_rac_error_23pct`, `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz`, `souza2026_ptb_max_temperature_measured_operating_65p2c` |

> 口径：`classification` 描述“目标量可复现的路径/缺口”，`status` 描述“本记录实际做到的数值工作”。只有 `status = REPRODUCED_L0` 的条目在本记录中被数值复算；`UNIT_SANITY_ONLY` 仅做记录内单位/算术核对（`target_quantity_reproduced = false`），5 条分类条目不构成目标物理量的复现。`docs/research/curated_benchmarks_v016.md` §5 只作分类引用（`used_as_reproduction = false`）。

## 2. L0 完整复现：v016 #10 Siemens 2022 过孔桶 DC 电阻 3.47 mΩ

- **case_id**：`siemens2022_via_barrel_dc_resistance_calc_3p47mohm`；**状态**：`REPRODUCED_L0`；**分类**：`IMMEDIATE_L0`
- **来源**：`YH3S72YV.pdf` (Zotero `YH3S72YV` / `MFTZAIJE`, sha `e20d8b82dad8702e`)；p.3 text (formula p.2-3)；`ENGINEERING_TECHNICAL_GUIDE_CALCULATION`
- **原文短引文**：> As an example, a via with an 8-mil drill via with 1/2-oz (0.7-mil) plating that goes all the way through an 82-mil board, the resistance of that via would be 3.47 mΩ end to end.
- **输入来源（全部取自 JSONL 记录）**：`{'drill_diameter_mil': 'conditions.drill_diameter_mil', 'plating_thickness_mil': 'conditions.plating_thickness_mil', 'board_thickness_mil': 'conditions.board_thickness_mil', 'copper_resistivity_ohm_m': 'conditions.copper_resistivity_ohm_m', 'curator_recomputed_dc_resistance_mohm': 'conditions.curator_recomputed_dc_resistance_mohm', 'formula': 'conditions.formula', 'reported_value': 'value / value_si (unit mohm / ohm)'}`
- **公式**：`R = rho * L / [pi*(d/2)^2 - pi*((d - 2*t)/2)^2]`；L0：`R = rho * L / A; A = pi * ((d_drill/2)^2 - ((d_drill - 2*b)/2)^2) = pi * b * (d_drill - b) = pi * b * (d_finished + b)`
- **几何换算（1 mil = 25.4 µm）**：d_drill = 8 mil = 2.03200000e-04 m；b = 0.7 mil = 1.77800000e-05 m；L = 82 mil = 2.08280000e-03 m；完工内径 d_finished = d − 2b = 1.67640000e-04 m；rho = 1.724e-08 Ω·m
- **面积**：记录公式 A = pi*((d/2)² − ((d−2b)/2)²) = `1.035710087275e-08 m²` = `0.01035710 mm²`；与 `via_barrel_area(d_finished, b)` = `1.035710087275e-08 m²` 一致（相对差 0.000e+00，`true`）
- **复算结果**：`R = rho * L / A` = **3.466942 mΩ**（`3.466942384858e-03 Ω`）；与 `via_dc_resistance(d_finished, b, L, rho)` 一致（相对差 0.000e+00，`true`）
- **对原文 3.47 mΩ**：差 -0.003058 mΩ，相对差 -0.0881%；对记录整理者 3.467 mΩ：差 -0.000058 mΩ，相对差 -0.0017%；容差 ≤ 0.1% → **PASS**
- **温度字段说明**：记录 `temperature_c: null`；复算只使用记录显式给出的 `copper_resistivity_ohm_m = 1.724e-8 Ω·m`，该公式为等温 DC 桶电阻且原文 scope 明确忽略温度依赖；未推断或补造温度。
- **限制**：仅一维理想直圆柱铜筒等温 DC 电阻（均匀电流密度）；不含焊盘/铜平面扩散、阵列均流、趋肤/邻近效应、粗糙度或温度修正；厂商白皮书解析算例（非实测、非 FEA、非同行评审），单点不是设计规则。

## 3. 仅单位/记录内算术核对（UNIT_SANITY_ONLY，非目标量复现）

> 明确边界：以下 4 条 `status = UNIT_SANITY_ONLY`，`outputs.target_quantity_reproduced = false`。只核对记录内数值的单位换算与算术关系，**不是**目标物理量的复现。

### 3.1 v016 #3 `hu2001_planar_inductor_analytic_rac_error_23pct`（目标 23% 未复现）

- **状态/分类**：`UNIT_SANITY_ONLY` / `NOT_REPRODUCIBLE_MISSING_INPUTS`；来源 DOI `10.1109/63.931082`；p.8 §IV design example (printed page 564)
- **原文短引文**：> The simplified formula based on (9) provided a quick esti- mate of ac resistance with about 23% error in this case. More careful analysis using (3) resulted in error of 2% to 13%, with most of the error being due to the uncertainty in defining the parameter for this geometry.
- **单位换算**：23% = `0.23`；与记录 `value_si` 一致（`true`）
- **记录内比值算术**：FEA 基准（由 `conditions.reference` 解析）0.655 mΩ；quick 0.8/0.655 = 1.221374（记录整理者比值 `1.221`，相对差 +0.0306%）；quick 相对偏差 **22.1374%**，与记录取整值 23% 相差 -0.8626 个百分点（“about 23%” 舍入范围内：`true`）
- **闭式 (3) 两项**：不含气隙 0.738/0.655 → 12.6718%（在记录区间 [2.0, 13.0] 内：`true`）；含气隙 0.667/0.655 → 1.8321%（低于区间下界 0.1679 个百分点，`false`；notes 另述 1.8%，仅如实标注，未静默修正）
- **sanity_checks_pass**：`true`；**target_quantity_reproduced**：`false`
- **缺失输入（完整复现 23%）**：`paper_eq3_eq9_exact_expressions_and_spacing_parameter_s_definition`, `trace_width_and_winding_length`, `copper_conductivity_and_absolute_copper_thickness`, `exact_core_part_material_and_gapped_core_3d_geometry`, `temperature_c`, `fringing_flux_analytic_model_or_fea_setup`

### 3.2 v016 #4 `mensouri2025_matrix_secondary_rac_fea_300khz`（目标 0.2 mΩ 3-D FEA 未复现）

- **状态/分类**：`UNIT_SANITY_ONLY` / `NEEDS_MAXWELL_3D`；来源 DOI `10.1109/gpecom65896.2025.11061939`；p.6 Table III
- **原文短引文**：> TABLE III: Comparisons of separate winding and interleaved winding structures Winding structure Core loss(W) Winding loss(W) Rac(mΩ) Separate winding 22.23 2.99 0.5 Interleaved winding 25.99 1.79 0.2
- **单位换算**：0.2 mΩ = `0.0002` Ω；与记录 `value_si` 一致（`true`）
- **Table III 记录内算术**：分离 0.5 → 交错 0.2 mΩ（降 **60.0000%**）；绕组损耗 2.99 → 1.79 W（降 **40.1338%**）；磁芯损耗 22.23 → 25.99 W（+16.9141%）
- **sanity_checks_pass**：`true`；**target_quantity_reproduced**：`false`
- **缺失输入（完整复现 0.2 mΩ）**：`complete_five_leg_matrix_core_geometry_leg_diameters_and_window`, `winding_turn_count_layers_and_parallel_branch_layout`, `per_layer_copper_conductivity_and_temperature_c`, `full_3d_winding_termination_and_via_geometry`, `three_dimensional_solver_excitation_and_loss_mesh_setup`, `secondary_winding_current_waveform_and_parallel_sharing_definition`

### 3.3 v016 #8 `souza2026_ptb_max_temperature_measured_operating_65p2c`（目标 65.2 °C 未复现）

- **状态/分类**：`UNIT_SANITY_ONLY` / `NOT_REPRODUCIBLE_MISSING_INPUTS`；来源 DOI `10.18618/rep.e202623`；p.9 Table 7
- **原文短引文**：> Total Losses [W] 11.6 10.4 10.2 Tamb - Environmental temperature [°C] 28.0 27.0 25.0 Tmax - Environmental temperature [°C] 77.8 65.2 59.0
- **温升算术**：65.2 °C − 环境 27 °C = **38.2 K**（记录整理者 38.2 K，差 0.000e+00 K，`true`）
- **功率/效率算术**：Pin − Pout = 94.3 − 83.9 = **10.4000 W**（记录 total_loss_w 10.4 W，一致：`true`）；效率 88.9714% 对记录 88.93%（差 +0.0414 个百分点，舍入一致：`true`）
- **sanity_checks_pass**：`true`；**target_quantity_reproduced**：`false`
- **缺失输入（完整复现 65.2 °C）**：`loss_breakdown_between_core_windings_and_other_components`, `planar_transformer_thermal_network_or_thermal_fem`, `thermocouple_location_attachment_and_measurement_uncertainty`, `boundary_conditions_airflow_ambient_control_and_emissivity`, `neighboring_component_heat_coupling_and_loss_map`, `core_and_winding_material_thermal_properties_and_geometry_tolerances`

### 3.4 v016 #9 `mukherjee2021_mv_planar_transformer_loss_predicted_55w`（目标 55 W 预测未复现）

- **状态/分类**：`UNIT_SANITY_ONLY` / `NEEDS_MAXWELL_3D`；来源 `Mukherjee_2021_APEC_High-Frequency-Planar-Transformer-MV-Isolation.pdf` (Zotero `NSASLEZA` / `Y6H9BNCY`, sha `33ac309be9d6f61b`)；p.9 (report page 6; Table I p.6)
- **原文短引文**：> Predicted transformer loss of approximately 55 W per transformer, with 7.5 kW three phase power processed by the converter module, is consistent with the experimental results. Out of a total loss of 55 W, 15 W is the core loss and 40 W is the conduction loss.
- **单位/分量相加**：55 W = 55 W；磁芯 15 W + 导通 40 W = **55 W**（记录总值 55 W，差 0.000e+00 W，`true`）
- **sanity_checks_pass**：`true`；**target_quantity_reproduced**：`false`
- **缺失输入（完整复现 55 W）**：`full_3d_planar_transformer_winding_and_core_geometry`, `line_cycle_voltage_and_current_waveforms_and_harmonic_spectrum`, `per_layer_trace_width_length_and_winding_termination_layout`, `core_material_grade_and_steinmetz_igse_parameters_at_declared_temperature`, `operating_temperature_c`, `three_dimensional_maxwell_geometry_excitation_and_mesh_settings`, `air_gap_geometry_and_dielectric_layout_details`

## 4. 未做数值复算的分类条目（5 条；缺口原因）

| case_id | 分类 | 状态 | 来源 / 页·位置 | 缺口/原因（仅分类，不计为复现） |
|---|---|---|---|---|
| `lin2026_asym_leakage_measured_600khz` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.3390/en19020382`; p.13 §5.1 (Fig. 16; Table 4 p.12; Table 1 p.4) | 目标 1.8 µH 是 380 V–12 V LLC 样机在 600 kHz、Fig. 5c 非对称装配（E core–气隙–绕组–E core）下实测正半周漏感（负半周 1.6 µH）。记录给出磁芯 PC200 EE22/12/16、1 mm 气隙、16:1 中心抽头、4 层 1.6 mm FR4、600 kHz 与测量条件（副边短路、滤波电容在路），但未给铜厚/铜重、线宽与版图、绕组在窗口中的垂直位置与完整 3-D 几何、测量温度与阻抗分析仪/夹具细节；仓库无漏感解析或 3-D 提取模型。完整复现需补齐几何/温度并用 Maxwell 3D 求解非对称漏感场；当前仅分类，未做数值复算。 |
| `hu2001_planar_inductor_rac_fea_1mhz` | `NEEDS_FEMM` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/63.931082`; p.8 §IV design example (printed page 564) | 目标 0.655 mΩ 是 1 MHz 单匝 PCB 平面电感（100 nH、0.5 mm 基板、0.06 mm 磁芯气隙、导体厚 1.51 趋肤深度、7 A DC + 8 A pk-pk 纹波）的 FEA AC 电阻。记录缺走线宽度/长度、绝对铜厚与电导率、磁芯牌号/材质与完整磁芯几何、温度（temperature_c = null）与 FEA 网格/边界/激励设置；现有 FEMM 2-D AC 探针仅验证单箔 10×0.5 mm、0–400 kHz、无磁芯/气隙，1 MHz 与有气隙/有限长走线均超域。需先补齐输入并扩展带气隙磁芯的 2-D FEMM AC 能力（3-D 端接/有限长效应另需 Maxwell 3D 核对）才能复现；当前仅分类。 |
| `mensouri2025_matrix_integrated_leakage_fea_15p33uh` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/gpecom65896.2025.11061939`; p.6 text (Fig. 13/14) | 目标 15.33 µH 为优化后五柱集成漏感矩阵变压器（300 kHz、N49、10:1、绕组宽 7 mm、中柱气隙 0.35 mm，Fig. 13 几何）的 Altair Flux 3D 短路阻抗法 FEA 漏感。记录给出频率/匝比/材料/优化后绕组宽与气隙及基线 4.95 µH/目标 15 µH，但完整优化磁芯几何只在 Fig. 13（未列表）、缺匝数/层数/3-D 绕组及气隙位置、铜/磁芯属性与温度、3-D 激励/网格设置；仓库无漏感提取模型，需 Maxwell 3D 重建后才能复现；当前仅分类。 |
| `prakash2026_planar_secondary_winding_loss_simulated_12p2w` | `NEEDS_MAXWELL_3D` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1109/APEC51134.2026.11517167`; p.6 text | 目标 12.2 W 为 6 kW、800 V/50 V、615 kHz LLC DCX 平面变压器在 100 °C 绕组温度下副边 PCB 绕组损耗仿真值（两个 EI 合并四柱、8 层 PCB 四原边串联/四副边并联交错、气隙在中面；同页端接损耗约 18 W 另计，不含磁芯损耗）。记录给出频率、温度 100 °C、拓扑与 DMR59，但正文未列逐层铜厚、线宽/匝长/版图、绕组电流波形/谐波、并联支路均流、磁芯/气隙完整几何及仿真设置；平台无 3-D 多层绕组损耗模型，需补齐几何与激励后做 3-D 涡流/损耗仿真；当前仅分类。 |
| `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | DOI `10.1049/iet-pel.2017.0086`; p.14 Discussion item 2 (Fig. 8b context) | 目标 21% 为 5 MHz 下 4 匝 2 层 PCB（35 µm 铜、3 mm 线宽、无磁芯；HP4294 实测 1 kHz–30 MHz、有效约 ≤8 MHz；2D 网格约 10 µm、3D 60 µm）2D FEA 相对实测铜损误差的曲线近似界（原文 “can reach more than 21% at 5MHz”，3D <5% @ f<6 MHz），不是单点表格值。记录缺完整匝长/节距/端接版图、激励电流（conditions 未列）、温度（null）、实测与 2D FEA 绝对电阻值或数字化 Fig. 8b 数据及夹具/介质细节；无法由记录直接复算 21%，且 5 MHz 远超当前 FEMM 探针验证域，仅作 2-D 外推边界警示；当前仅分类。 |

### 4.1 分类条目缺失输入与上轮引用

- **`lin2026_asym_leakage_measured_600khz`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`copper_thickness_or_copper_weight`, `track_width_and_winding_layout_dimensions`, `asymmetric_winding_vertical_position_and_3d_winding_geometry`, `measurement_temperature_c`, `impedance_analyzer_model_fixture_and_shorting_details`, `leakage_inductance_analytic_or_3d_fem_model_setup`。上轮引用：`docs/research/curated_benchmarks_v016.md` §5 #1：不可直接（可作未来漏感/3-D FEA 目标）：缺铜厚/线宽且漏感随绕组在窗口内的位置/气隙边界变化，仓库无漏感解析/2-D 提取模型。（`used_as_reproduction = false`）
- **`hu2001_planar_inductor_rac_fea_1mhz`** — 分类 `NEEDS_FEMM`；缺失输入：`trace_width_and_winding_length`, `absolute_copper_thickness_and_copper_conductivity`, `exact_core_part_material_and_core_geometry`, `temperature_c`, `three_dimensional_trace_end_and_termination_geometry`, `fea_mesh_boundary_and_excitation_setup`。上轮引用：`docs/research/curated_benchmarks_v016.md` §5 #2：部分可（需补假设，且超出当前 FEMM 探针已验证范围）：1 MHz/有气隙/有限长走线超域，缺线宽、电导率、磁芯牌号；0.655 mΩ 含气隙边缘磁通与 3-D 端接效应，不能由 L0 m=1 单板公式复算。（`used_as_reproduction = false`）
- **`mensouri2025_matrix_integrated_leakage_fea_15p33uh`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`complete_optimized_five_leg_core_geometry_fig13`, `winding_turn_count_layers_and_3d_layout`, `air_gap_and_winding_position_geometry`, `copper_and_core_material_properties_at_temperature`, `temperature_c`, `3d_short_circuit_excitation_and_solver_setup`。上轮引用：`docs/research/curated_benchmarks_v016.md` §5 #5：不可直接：同 #4，15.33 µH 绑定未列表的 Fig. 13 优化五柱几何，仓库无漏感提取/3-D 矩阵变压器模型，仅作目标量级参考。（`used_as_reproduction = false`）
- **`prakash2026_planar_secondary_winding_loss_simulated_12p2w`** — 分类 `NEEDS_MAXWELL_3D`；缺失输入：`per_layer_copper_thickness`, `per_layer_track_width_length_and_layout`, `winding_current_waveform_and_harmonic_spectrum`, `core_geometry_material_parameters_and_air_gap_layout`, `parallel_branch_current_sharing_and_termination_geometry`, `simulation_loss_model_mesh_and_excitation_setup`。上轮引用：`docs/research/curated_benchmarks_v016.md` §5 #6：不可直接（3-D 多层集成平面变压器损耗基准）：缺逐层铜厚/版图/损耗分项；12.2 W 只是副边绕组且端接另约 18 W，当前模型不能由输入直接得到 12.2 W。（`used_as_reproduction = false`）
- **`taylor2017_pcb_planar_2d_fea_error_21pct_5mhz`** — 分类 `NOT_REPRODUCIBLE_MISSING_INPUTS`；缺失输入：`exact_turn_layout_trace_lengths_pitch_and_termination_geometry`, `excitation_current_amplitude_and_waveform`, `temperature_c`, `absolute_measured_and_2d_fea_resistance_values_or_digitized_fig8b_curves`, `measurement_fixture_contact_and_dielectric_stackup_details`, `2d_and_3d_fem_boundary_mesh_and_excitation_setup`。上轮引用：`docs/research/curated_benchmarks_v016.md` §5 #7：不可直接对照（重要边界警示）：4 匝 2 层 35 µm、3 mm 线宽、无磁芯、5 MHz，远超 FEMM AC 探针验证域；21% 由误差曲线支持，非单点表格实测值。（`used_as_reproduction = false`）

## 5. 全部 10 条缺失输入与状态汇总

| # | case_id | status | classification | missing_inputs |
|---:|---|---|---|---|
| 1 | `lin2026_asym_leakage_measured_600khz` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` | `copper_thickness_or_copper_weight`, `track_width_and_winding_layout_dimensions`, `asymmetric_winding_vertical_position_and_3d_winding_geometry`, `measurement_temperature_c`, `impedance_analyzer_model_fixture_and_shorting_details`, `leakage_inductance_analytic_or_3d_fem_model_setup` |
| 2 | `hu2001_planar_inductor_rac_fea_1mhz` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_FEMM` | `trace_width_and_winding_length`, `absolute_copper_thickness_and_copper_conductivity`, `exact_core_part_material_and_core_geometry`, `temperature_c`, `three_dimensional_trace_end_and_termination_geometry`, `fea_mesh_boundary_and_excitation_setup` |
| 3 | `hu2001_planar_inductor_analytic_rac_error_23pct` | `UNIT_SANITY_ONLY` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `paper_eq3_eq9_exact_expressions_and_spacing_parameter_s_definition`, `trace_width_and_winding_length`, `copper_conductivity_and_absolute_copper_thickness`, `exact_core_part_material_and_gapped_core_3d_geometry`, `temperature_c`, `fringing_flux_analytic_model_or_fea_setup` |
| 4 | `mensouri2025_matrix_secondary_rac_fea_300khz` | `UNIT_SANITY_ONLY` | `NEEDS_MAXWELL_3D` | `complete_five_leg_matrix_core_geometry_leg_diameters_and_window`, `winding_turn_count_layers_and_parallel_branch_layout`, `per_layer_copper_conductivity_and_temperature_c`, `full_3d_winding_termination_and_via_geometry`, `three_dimensional_solver_excitation_and_loss_mesh_setup`, `secondary_winding_current_waveform_and_parallel_sharing_definition` |
| 5 | `mensouri2025_matrix_integrated_leakage_fea_15p33uh` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` | `complete_optimized_five_leg_core_geometry_fig13`, `winding_turn_count_layers_and_3d_layout`, `air_gap_and_winding_position_geometry`, `copper_and_core_material_properties_at_temperature`, `temperature_c`, `3d_short_circuit_excitation_and_solver_setup` |
| 6 | `prakash2026_planar_secondary_winding_loss_simulated_12p2w` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` | `per_layer_copper_thickness`, `per_layer_track_width_length_and_layout`, `winding_current_waveform_and_harmonic_spectrum`, `core_geometry_material_parameters_and_air_gap_layout`, `parallel_branch_current_sharing_and_termination_geometry`, `simulation_loss_model_mesh_and_excitation_setup` |
| 7 | `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `exact_turn_layout_trace_lengths_pitch_and_termination_geometry`, `excitation_current_amplitude_and_waveform`, `temperature_c`, `absolute_measured_and_2d_fea_resistance_values_or_digitized_fig8b_curves`, `measurement_fixture_contact_and_dielectric_stackup_details`, `2d_and_3d_fem_boundary_mesh_and_excitation_setup` |
| 8 | `souza2026_ptb_max_temperature_measured_operating_65p2c` | `UNIT_SANITY_ONLY` | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `loss_breakdown_between_core_windings_and_other_components`, `planar_transformer_thermal_network_or_thermal_fem`, `thermocouple_location_attachment_and_measurement_uncertainty`, `boundary_conditions_airflow_ambient_control_and_emissivity`, `neighboring_component_heat_coupling_and_loss_map`, `core_and_winding_material_thermal_properties_and_geometry_tolerances` |
| 9 | `mukherjee2021_mv_planar_transformer_loss_predicted_55w` | `UNIT_SANITY_ONLY` | `NEEDS_MAXWELL_3D` | `full_3d_planar_transformer_winding_and_core_geometry`, `line_cycle_voltage_and_current_waveforms_and_harmonic_spectrum`, `per_layer_trace_width_length_and_winding_termination_layout`, `core_material_grade_and_steinmetz_igse_parameters_at_declared_temperature`, `operating_temperature_c`, `three_dimensional_maxwell_geometry_excitation_and_mesh_settings`, `air_gap_geometry_and_dielectric_layout_details` |
| 10 | `siemens2022_via_barrel_dc_resistance_calc_3p47mohm` | `REPRODUCED_L0` | `IMMEDIATE_L0` | —（输入齐全） |

## 6. 全部 10 条 provenance 索引

| # | case_ref | case_id | 报告值 | 来源（DOI / 本地哈希） | page / 位置 | status | classification |
|---:|---|---|---|---|---|---|---|
| 1 | `v016#1` | `lin2026_asym_leakage_measured_600khz` | 1.8 uH | DOI `10.3390/en19020382` | p.13 · p.13 §5.1 (Fig. 16; Table 4 p.12; Table 1 p.4) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 2 | `v016#2` | `hu2001_planar_inductor_rac_fea_1mhz` | 0.655 mohm | DOI `10.1109/63.931082` | p.8 · p.8 §IV design example (printed page 564) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_FEMM` |
| 3 | `v016#3` | `hu2001_planar_inductor_analytic_rac_error_23pct` | 23 % | DOI `10.1109/63.931082` | p.8 · p.8 §IV design example (printed page 564) | `UNIT_SANITY_ONLY` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 4 | `v016#4` | `mensouri2025_matrix_secondary_rac_fea_300khz` | 0.2 mohm | DOI `10.1109/gpecom65896.2025.11061939` | p.6 · p.6 Table III | `UNIT_SANITY_ONLY` | `NEEDS_MAXWELL_3D` |
| 5 | `v016#5` | `mensouri2025_matrix_integrated_leakage_fea_15p33uh` | 15.33 uH | DOI `10.1109/gpecom65896.2025.11061939` | p.6 · p.6 text (Fig. 13/14) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 6 | `v016#6` | `prakash2026_planar_secondary_winding_loss_simulated_12p2w` | 12.2 W | DOI `10.1109/APEC51134.2026.11517167` | p.6 · p.6 text | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NEEDS_MAXWELL_3D` |
| 7 | `v016#7` | `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` | 21 % | DOI `10.1049/iet-pel.2017.0086` | p.14 · p.14 Discussion item 2 (Fig. 8b context) | `NOT_REPRODUCIBLE_MISSING_INPUTS` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 8 | `v016#8` | `souza2026_ptb_max_temperature_measured_operating_65p2c` | 65.2 degC | DOI `10.18618/rep.e202623` | p.9 · p.9 Table 7 | `UNIT_SANITY_ONLY` | `NOT_REPRODUCIBLE_MISSING_INPUTS` |
| 9 | `v016#9` | `mukherjee2021_mv_planar_transformer_loss_predicted_55w` | 55 W | `Y6H9BNCY` / `Mukherjee_2021_APEC_High-Frequency-Planar-Transformer-MV-Isolation.pdf` / `33ac309be9d6f61b` | p.9 · p.9 (report page 6; Table I p.6) | `UNIT_SANITY_ONLY` | `NEEDS_MAXWELL_3D` |
| 10 | `v016#10` | `siemens2022_via_barrel_dc_resistance_calc_3p47mohm` | 3.47 mohm | `MFTZAIJE` / `YH3S72YV.pdf` / `e20d8b82dad8702e` | p.3 · p.3 text (formula p.2-3) | `REPRODUCED_L0` | `IMMEDIATE_L0` |

完整 quote、notes、scope_limits、license_note、doi/source_url、zotero_key、attachment_key、pdf_filename/pdf_sha256、记录内 provenance 与逐条 formula/inputs/outputs 见同目录 JSON artifact。

## 7. 限制与使用边界

- 唯一 `REPRODUCED_L0`（v016 #10 Siemens 3.47 mΩ）只复现理想一维等温 DC 铜筒公式；不含焊盘/铜平面扩散、过孔阵列均流、趋肤/邻近效应或温度依赖，不是板级热签核。
- 4 条 `UNIT_SANITY_ONLY` 只做单位换算与记录内算术（`target_quantity_reproduced=false`），目标 23% / 0.2 mΩ / 65.2 °C / 55 W 均未复现，不得写成复现或验证。
- 5 条分类条目未做数值复算；上轮评估 `docs/research/curated_benchmarks_v016.md` §5 仅作分类引用（`used_as_reproduction=false`）。
- 文献单点仅作 research-only benchmark reference，不是通用设计规则、误差上界、材料数据或放行阈值；硬件状态为 `NOT_RELEASED`。
- 未运行 FEMM / Maxwell / PLECS / CFD / 热网络 / 实验；未修改任何数据集或旧 artifact。

Artifact `limitations`（原文）：

- The single REPRODUCED_L0 check covers only an ideal 1-D isothermal DC copper barrel with uniform current density; pads/planes, via arrays, skin/proximity effects and temperature dependence are excluded. Not a board-level or thermal validation.
- Four UNIT_SANITY_ONLY rows check only unit conversion and record-internal arithmetic; target quantities (23% analytic error, 0.2 mohm 3-D FEA Rac, 65.2 degC measured temperature, 55 W predicted loss) are NOT reproduced and are marked target_quantity_reproduced=false.
- Five classification-only rows were not numerically reproduced; missing inputs and reasons are listed, and the v016 curated assessment is cited only as triage (used_as_reproduction=false).
- No FEMM, Maxwell, PLECS, CFD, thermal-network or experimental work was performed. All literature points remain research-only references, not design rules, not material data, not error bounds.
- hardware_status is NOT_RELEASED; nothing in this artifact authorizes fabrication, thermal qualification, insulation coordination or energization.

## 8. 复算命令

```powershell
python -B scripts/reproduce_curated_benchmarks_v017.py
python -B scripts/reproduce_curated_benchmarks_v017.py --out-dir <TEMP> --generated-at 2026-12-28T00:00:00Z
python -B -m unittest tests.test_reproduce_curated_benchmarks_v017 -v
```
