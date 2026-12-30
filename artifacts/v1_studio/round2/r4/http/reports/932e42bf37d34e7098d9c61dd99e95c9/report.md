# PlanarMag Design OS V1 研究设计报告 — 100 W 48V/12V LLC 四层 SPPS 教学示例

- 生成时间（UTC）：2026-12-30T10:03:53.867106+00:00
- 项目 ID：`V1-STUDIO-DEMO-LLC-100W`；拓扑：`LLC`
- 硬件状态：**NOT_RELEASED**（研究用途；制造、绝缘、热、实物加电均未放行）
- 证据分层：L0/L1 解析与 Dowell、L2/L3 已有真实求解只读引用、L4 实测=0；AI/解析候选必须经高精度复核。

## 1. 输入摘要

- 输入/输出：48 V → 12 V，100 W，200000 Hz
- 磁芯：EXAMPLE-E-CORE-01 / 材料 3C95，Ae=8.32e-05 m²，le=0.0592 m，gap=0.0002 m，数据状态 TEACHING_EXAMPLE_ASSUMPTION
- 绕组：层序 PSPS，层数 4，Np=4，Ns=1，铜厚 0.00014 m，铜宽 0.006 m

## 2. 分阶段结果与状态

### 理论/L0–L1

- 状态：`PARTIAL`；warnings：13
  - WARN：未提供 winding/copper 温度，按 project.max_temp_c 作为铜导体工作温度计算（显式假设）
  - WARN：UNVERIFIED magnetic.gap_required: 未提供目标励磁电感 target_lm_h（core 或顶层），无法由目标 Lm/Ae/mu 反算气隙
  - WARN：WARN conductor.dowell_f_r: 层序列不可用于层解析：层序列初级层数 2、次级层数 2 与 turns*parallel 约定不一致（要求 N_p*parallel_primary=4，N_s*parallel_secondary=2；层解析假设每层=1 匝，多匝/并绕需满足该条件）；回退为经典 Dowell 闭式 F_R(m=layers) 近似
  - WARN：WARN conductor.dowell_p_ac: 未启用层解析，P_cu,ac 为经典 Dowell 近似估计（WARN）
  - WARN：WARN conductor.via_loss: 默认过孔电流取输出电流 I_out（次级侧假设），可用 vias.current_a 覆盖
- 关键值：turns_ratio=4；b_pk_t=0.180288；lm_h=7.41048e-06；r_dc_primary_ohm=0.0125591；p_cu_w=0.116132
- 记录数：43（UNVERIFIED 8 项，不得作为已验证结论）

### 绕组拓扑

- 状态：`PASS_WITH_WARNINGS`；warnings：1
  - WARN：MMF_NOT_CLOSED: final cumulative MMF 0.34699999999999953 A-turn
- 层数：4；检查：13 PASS / 2 WARN / 0 FAIL
- PSPS，原副边 4 / 1 匝。

### PCB 几何

- 状态：`WARN`；warnings：15
  - WARN：core_geometry_assumptions: geometry derived with explicit defaults/teaching assumptions (core dimensions from Ae/Aw, track-width fit, lead/via defaults, etc.); see result.assumptions and result.warnings; NOT vendor datasheet geometry
  - WARN：requested copper width clamped to fit the core window (P1:6.000->2.463mm, S1:6.000->5.176mm, P2:6.000->2.463mm, S2:6.000->5.176mm); set track_width_m / post_aspect_ratio / core dimensions to control this explicitly
  - WARN：ASSUMPTION: turn spacing not specified; assumed 0.25 mm
  - WARN：ASSUMPTION: lead-out protrusion not specified; assumed 0.5 mm
  - WARN：ASSUMPTION: minimum copper spacing rule not specified; assumed 0.15 mm
- 几何哈希：`5f33d317296951b7d5ffce4380285ad8af9ec1e76b593c981046c2106b02ecb1`；检查：25 PASS / 1 WARN/FAIL
- 文件：out_dir=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry`；relative=`{'geometry.json': 'geometry.json', 'layers_top.svg': 'layers_top.svg', 'cross_section.svg': 'cross_section.svg', 'model.obj': 'model.obj', 'preview.png': 'prev…`；sha256=`{'geometry.json': 'b996d9eb4494a66411a29f7b2dbf4c73ab31306794a3b7dd08bbbb937fb8f407', 'layers_top.svg': 'fa12a128de75d0071ee0a597ee677619f01265643d62c4a90068a7…`；bytes=`{'geometry.json': 137888, 'layers_top.svg': 51889, 'cross_section.svg': 6525, 'model.obj': 191419, 'preview.png': 170055, 'checks.csv': 3971}`；geometry_json=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry\geom…`；layers_top_svg=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry\laye…`；cross_section_svg=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry\cros…`；model_obj=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry\mode…`；preview_png=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry\wind…`；paths_abs=`{'geometry_json': 'C:\\Users\\19863\\Desktop\\AHB\\平面变压器自动化设计仿真平台\\PlanarMag-Design-OS\\artifacts\\v1_studio\\round2\\r4\\http\\designs\\V1-STUDIO-DEMO-LLC-100…`；paths_rel_cwd=`{'geometry_json': 'artifacts\\v1_studio\\round2\\r4\\http\\designs\\V1-STUDIO-DEMO-LLC-100W\\05bec9482cc3e83e\\geometry\\geometry.json', 'layers_top_svg': 'art…`；checks_csv=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry\chec…`；layout=`C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\v1_studio\round2\r4\http\designs\V1-STUDIO-DEMO-LLC-100W\05bec9482cc3e83e\geometry\layo…`

### 过孔设计

- 状态：`PARTIAL`；warnings：8
  - WARN：温度采用 project.max_temp_c（假设为铜工作温度）
  - WARN：未指定过孔用途 role（原边串联换层/副边并联汇流），按未指定角色计算（series_groups=parallel_branches=1 默认）。
  - WARN：未提供 vias.pad_diameter_m：按教学规则 成品孔径+2×0.15 mm 生成焊盘（非板厂 DFM）。
  - WARN：未提供 vias.antipad_diameter_m：按教学规则 成品孔径+2×0.25 mm 生成反焊盘（非板厂 DFM）。
  - WARN：几何 DRC 采用教学间距规则（孔-孔 0.25 mm / 焊盘-焊盘 0.20 mm / 反焊盘间距 0.20 mm），不是板厂制造极限。
- 候选数：71；selected：`via-through-N6-d400um-t25um-distributed-p1200um-outer_edge-L1-4`；现有证据：AVAILABLE

### 端接设计

- 状态：`PARTIAL`；warnings：5
  - WARN：geometry defaults assumed (overridable via options.geometry/project.terminations.geometry): lead_length_m=0.002, winding_length_m=0.0103514, lead_gap_m=0.0005, corner_radius_m=0.0005, sr_pad_length_m=0.001, sr_pad_margin_m=0.00015, output_…
  - WARN：project.terminations.secondary='c2' not mapped to a known alias; matches_project_termination flags remain false.
  - WARN：current density over limit (20.0 A/mm²) for C1, C3, C3B: C1=23.00 A/mm², C3=23.00 A/mm², C3B=23.00 A/mm²; widen copper or add parallel paths/vias (T07 linkage).
  - WARN：buried_via_length_m not provided: buried via R_dc UNVERIFIED (no stackup dielectric thickness fabricated).
  - WARN：project.terminations.output_cap=false: output-cap placeholder not counted (occupancy excludes output capacitor).
- 方案数：5；selected：`—`

### 损耗

- 状态：`WARN`；warnings：4
  - WARN：铜箔按窗口适配，损耗按层表中的实际宽度计算。
  - WARN：Core loss UNVERIFIED for material '3C95': no record for material '3C95' covers the requested conditions (frequency_hz=200000 Hz, b_pk_t=0.180288461538 T, temperature_c=100 C) within its declared/reference domain; missing bounds are not tre…
  - WARN：gap_m=0.0002 m supplied but classical Dowell 1-D has no gap parameter; gap fringe effect is NOT modeled. Provide an explicit source-backed gap_correction model for sensitivity only, or evaluate with FEMM/Maxwell/experiment.
  - WARN：Harmonic input missing: assumed sinusoidal fundamental only (THD=0 assumption); provide harmonics {h: I_rms_h} or explicit rectangular/trapezoidal waveform for non-sinusoidal loss.
- 布线 SHA-256 43f82512e7d92f3afe40ae8f5e5c066845afc1dd0b83723dbf4b37c4b58bf3e0
- 原边每组 6 孔，副边共 24 孔。
- 绕组直流 0.108602 W
- 绕组交流 0.116132 W
- 孔壁直流近似 0.00222608 W
- 引线与导轨直流近似 0.0321011 W
- 导通损耗估计 0.150459 W
- 平行支路假设均流，端接局部峰值和三维交流损耗待校验。

### 热

- 状态：`UNVERIFIED`；warnings：2
  - WARN：Cooling label 'natural' is metadata only; no default convection coefficient h or external Rth is fabricated from it.
  - WARN：Loss source loss_result has status WARN; the thermal result inherits this caveat.
- 结果：{}

### 多目标优化

- 状态：`NOT_RUN`（本次未执行）

## 3. 关键记录表（前 40 行）

| 区段 | 名称 | 数值 | 单位 | 状态 |
|---|---|---:|---|---|
| theory | 输出功率 | 100 | W | VALID |
| theory | 输入功率（目标效率下） | 104.167 | W | VALID |
| theory | 目标损耗预算 | 4.16667 | W | VALID |
| theory | 输出电流（直流） | 8.33333 | A | VALID |
| theory | 输入电流（直流平均） | 2.17014 | A | VALID |
| theory | 匝比（初级/次级） | 4 | 1 | VALID |
| theory | 每匝电压（初级） | 12 | V/turn | VALID |
| theory | 每匝伏秒（半周期） | 3e-05 | V*s/turn | VALID |
| theory | 磁芯有效截面积 | 8.32e-05 | m^2 | VALID |
| theory | 磁芯窗口面积 | 6.4e-05 | m^2 | VALID |
| theory | 面积积 | 5.3248e-09 | m^4 | VALID |
| theory | 磁芯有效体积 | 4.9152e-06 | m^3 | VALID |
| theory | 峰值磁通密度 | 0.180288 | T | VALID |
| theory | 磁通摆幅（峰峰值） | 0.360577 | T | VALID |
| theory | 励磁电感 | 7.41048e-06 | H | VALID |
| theory | 励磁电流峰值估计 | 8.09664 | A | VALID |
| theory | 目标励磁电感对应气隙长度 | — | m | UNVERIFIED |
| theory | 项目给定气隙长度 | 0.0002 | m | VALID |
| theory | 峰值磁通检查 | 0.600962 | 1 | VALID |
| theory | 铜导体电阻率（工作温度） | 1.72414e-08 | ohm*m | VALID |
| theory | 趋肤深度（20 degC 铜） | 0.000147766 | m | VALID |
| theory | 趋肤深度（100 degC 铜） | 0.000169409 | m | VALID |
| theory | 趋肤深度（工作温度） | 0.000147772 | m | VALID |
| theory | 初级铜箔电流密度 | 6.2935e+06 | A/m^2 | VALID |
| theory | 次级铜箔电流密度 | 5.75007e+06 | A/m^2 | VALID |
| theory | 单箔单位长度直流电阻 | 0.0205255 | ohm/m | VALID |
| theory | 初级铜箔直流电阻 | 0.0125591 | ohm | VALID |
| theory | 次级铜箔直流电阻 | 0.000712318 | ohm | VALID |
| theory | 绕组直流铜损（DC） | 0.108602 | W | VALID |
| theory | Dowell 交流电阻系数（经典闭式） | 1.06934 | 1 | VALID |
| theory | 绕组交流铜损（Dowell 经典近似） | 0.116132 | W | VALID |
| theory | 过孔孔壁铜截面积 | 2.55254e-08 | m^2 | VALID |
| theory | 单个过孔直流电阻 | 0.000783532 | ohm | VALID |
| theory | 并联过孔组等效直流电阻 | 3.26472e-05 | ohm | VALID |
| theory | 过孔组直流损耗 | 0.00226716 | W | WARN |
| theory | 过孔孔壁平均电流密度 | 1.3603e+07 | A/m^2 | WARN |
| theory | 磁芯损耗密度（材料库查询） | — | W/m^3 | UNVERIFIED |
| theory | 磁芯损耗（材料库查询） | — | W | UNVERIFIED |
| theory | 漏感 | — | H | UNVERIFIED |
| theory | 寄生电容 | — | F | UNVERIFIED |

## 4. 限制与安全

- 本报告由 Studio 自动生成；解析/Dowell/集总热模型与代理模型不是 3D 场求解、实测或制造放行。
- 现有真实 Maxwell/FEMM/PLECS 结果仅在各自模型/工况范围有效；独立 AC 功率闭合、PLECS 20+20 周期、细网格重复等已知缺口未因本报告消失。
- 硬件、制造、绝缘、热、安规与加电均保持 NOT_RELEASED；任何样机需正式工程评审与低能量测试计划。
