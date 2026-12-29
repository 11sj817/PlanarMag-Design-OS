# L0 热/绝缘/EMC 显式输入研究原型（V0.1.8）

> **状态：** `L0_RESEARCH_PROTOTYPE_ONLY` / `ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY`。本模块只做显式输入下的教科书级算术筛选，**不是**绝缘配合、局放、介电耐压、EMC 或安规签核，**不输出**合规/设计放行结论；所有硬件保持 `NOT_RELEASED`。示例数值全部是圆整的合成参数，不是材料数据、标准限值、测量或求解器结果。

- 模块：`src/planarmag/analytical/insulation_emc.py`（`planarmag.analytical.insulation_emc`，V0.1.8）
- 示例 artifact：`artifacts/analytical/insulation_emc_examples_v018.json` / `.md`（7 个计算示例 + 11 个拒绝示例）
- 测试：`tests/test_insulation_emc_v018.py`
- 证据层级：L0（理论/解析）；未使用外部数据集、L4 测量或任何求解器（FEMM/Maxwell/PLECS）

## 1. 目标与边界

本模块补上 V0.1.7 审计指出的空白（`analytical/` 无绝缘/EMC 能力），以**显式输入原型**的方式提供：

1. 平板/层间一维均匀场与给定电压、厚度、相对介电常数下的电场强度、电位移、单位面积电容及显式安全系数/场强裕量；
2. 显式 clearance/creepage 算术裕量（`distance − required`），`required` 只由调用方给出，不做标准自动查表；
3. 简单 EMC/寄生代理：平行板/层间电容、回流环路部分电感近似（双圆导线、平行宽电流片）和理想容性共模位移电流量级。

模块**不内置**任何标准限值、clearance/creepage 表、材料相对介电常数、介质强度、几何或频率默认值；仅从 `planarmag.core.constants` 导入通用物理常数 `EPS_0_F_PER_M = 8.8541878128e-12 F/m`、`MU_0_H_PER_M = 4π×10⁻⁷ H/m`。六个公开计算函数的全部参数均为必填（`inspect.signature` 无默认值）。

**不做的事：**不判断合格/不合格，不输出 `PASS`/`FAIL`，不认定“绝缘合格/可加电/可制造”；所有结果 `compliance_or_design_release_conclusion = None`。负裕量或安全系数小于 1 会作为正常数值返回（不是异常，也不是自动拒绝），必须由正式工程评审处理。任何标准符合性（IEC/UL/IPC 等）判定、局放起始电压、耐压、爬电距离/电气间隙规则、污染等级/海拔/涂覆修正、EMC 限值均不在本模块内。

## 2. 公式与输入（全部 SI）

| 函数 | 公式 | 输入（必填，SI） | 输出 | 公式来源/性质 |
|---|---|---|---|---|
| `parallel_plate_uniform_field` | `E = V / d`；`D = ε0 εr E`；`C'' = ε0 εr / d`；`safety_factor = E_allow / E`；`field_margin = E_allow − E` | `voltage_v` [V]、`thickness_m` [m]、`relative_permittivity` [1]、`allowable_field_v_per_m` [V/m] | `electric_field_v_per_m`、`electric_displacement_c_per_m2`、`capacitance_per_area_f_per_m2`、`safety_factor`、`field_margin_v_per_m` | 经典静电学：无限大平行等势板间一维均匀场（高斯定律/平行板电容）；教科书结果，不声称具体文献 |
| `parallel_plate_capacitance` | `C = ε0 εr A / d`；`C'' = C / A = ε0 εr / d` | `area_m2` [m²]、`thickness_m` [m]、`relative_permittivity` [1] | `capacitance_f` [F]、`capacitance_per_area_f_per_m2` [F/m²] | 同上，理想平行板电容 |
| `clearance_creepage_margin` | `margin = actual − required`；`relative_margin = margin / required`；`distance_ratio = actual / required` | `actual_distance_m` [m]、`required_distance_m` [m] | `margin_m` [m]、`relative_margin` [1]、`distance_ratio` [1] | 显式算术定义；`required_distance_m` 由调用方负责给出依据，模块不做查表 |
| `parallel_wire_loop_partial_inductance` | `L_loop ≈ (μ0 l / π)·(ln(d/a) + 1/4)`；`L' = L_loop / l` | `length_m` [m]、`center_spacing_m` [m]（d）、`conductor_radius_m` [m]（a） | `inductance_h` [H]、`inductance_per_length_h_per_m` [H/m] | 经典磁静力学/双线传输线单位长度电感，长线 `d ≫ a`、`l ≫ d` 近似；`1/4` 为均匀直流电流内电感项；**近似** |
| `wide_sheet_return_loop_inductance` | `L_loop ≈ μ0 h l / w`；`L' = μ0 h / w` | `length_m` [m]、`sheet_spacing_m` [m]（h）、`sheet_width_m` [m]（w） | `inductance_h` [H]、`inductance_per_length_h_per_m` [H/m] | 经典平行宽电流片/平行板传输线部分电感，`w ≫ h`、`l ≫ h`、无边缘场；**近似** |
| `common_mode_displacement_current` | `ω = 2π f`；`I_cm = ω C V = 2π f C V` | `frequency_hz` [Hz]、`voltage_v` [V]、`capacitance_f` [F] | `angular_frequency_rad_per_s` [rad/s]、`current_a` [A] | 理想电容本构关系 `I = C dV/dt` 的正弦幅值形式；输入/输出同峰值或同 RMS 约定 |

每个函数返回冻结 dataclass 结果（`UniformFieldResult`、`ParallelPlateCapacitanceResult`、`ClearanceCreepageMarginResult`、`ParallelWireLoopInductanceResult`、`WideSheetLoopInductanceResult`、`CommonModeCurrentResult`），包含数值字段、`formula`、`formula_source`、`inputs`、`units`、`warnings`、`research_status="L0_RESEARCH_PROTOTYPE_ONLY"`、`evidence_tier="L0"`、`hardware_status="NOT_RELEASED"`、`compliance_or_design_release_conclusion=None`，并提供 `as_dict()` 返回可 JSON 序列化字典。模块级 `LIMITATIONS` 给出完整限制清单；所有结果 `warnings` 均含 L0 研究原型/非签核声明与逐公式假设。

**均匀场与 εr：** 在理想一维均匀场中 `E = V/d` 与 `εr` 无关；`εr` 只进入 `D` 和 `C''`，这一事实写入 docstring、`warnings` 与示例 artifact。`εr` 必须 `≥ 1.0`（真空下界，被动介质物理约束），不是材料默认值。

**校验：** 所有数值参数必须是有限实数（Python/NumPy real），拒绝 `bool`、字符串、`None`、`NaN`、`±Inf`、零和负值；`relative_permittivity < 1.0` 拒绝；双圆导线要求 `center_spacing_m > 2 × conductor_radius_m`（不重叠）；中间/最终派生量非有限（上溢/下溢）也转为 `ValueError`。

## 3. 假设与适用域

- **均匀场/平板场**：无限大平行等势板、一维均匀场、介质均匀且各向同性、无空间电荷；板间距远小于板尺寸，边缘场可忽略。仅适合做数量级初筛和“若场均匀则 E、D、SF 是多少”的算术核对。
- **间隙/爬电裕量**：只比较调用方给出的实际距离与要求距离；实际距离如何定义（沿面、穿透、最短路径）与要求距离如何得到（标准、工程规则、供应商要求）完全由调用方负责并可追溯。
- **平行板电容**：`A` 为均匀重叠面积，`C = ε0 εr A/d` 忽略边缘场、有限板尺寸、多层介质串联、界面极化、频率/温度依赖与介质损耗；适合层间电容一阶量级估计。
- **双圆导线环路电感近似**：长线、`d ≫ a`、`l ≫ d`、均匀直流电流（含 `1/4` 内电感项）。高频下趋肤/邻近效应使内部电感消失并重排电流，该式仅作数量级上限式代理；忽略端部/引线、邻近导体、磁芯/磁导率。
- **宽片回流环路电感近似**：两片平行宽电流片、反向均匀电流、`w ≫ h`、`l ≫ h`、无边缘场；忽略趋肤/邻近效应、边缘拥挤、有限宽厚、邻近导体、磁芯/过孔/引线。对平面变压器层间回流只作一阶量级代理。
- **共模位移电流**：仅理想电容 `I = 2π f C V`；`C` 是单一等效电容，`V` 是该电容上的正弦电压幅值（峰值/RMS 约定一致）；忽略绕组/杂散电容网络、开关节点 dv/dt 谐波频谱、电感、谐振、传播、接地阻抗、滤波与 LISN/EMC 限值。
- **参数来源**：`allowable_field_v_per_m`、`required_distance_m`、`relative_permittivity` 及所有几何/频率/电容都必须由调用方提供并带来源；示例中的 800 V、0.2 mm、εr=3.0、20 MV/m、2.0/1.5 mm、50 mm/2 mm/0.25 mm、50 mm/0.2 mm/10 mm、100 kHz/100 V/10 pF 均为 `ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY`，不得作为设计输入或材料/标准数据引用。

## 4. 示例与拒绝示例摘要

artifacts（`insulation_emc_examples_v018.json`，42 KB < 100 KB；`.md` 为同内容可读版）中所有计算值由当前模块现场重算并写入，测试再次独立重算并比对：

| 示例 | 结果摘要（SI） |
|---|---|
| `illustrative_uniform_field_safety_factor` | V=800 V、d=2e-4 m、εr=3.0、E_allow=2e7 V/m → E=4.0e6 V/m、D=1.06250254e-4 C/m²、C''=1.32812817e-7 F/m²、SF=5.0、field_margin=+1.6e7 V/m |
| `illustrative_parallel_plate_capacitance` | A=1e-4 m²、d=2e-4 m、εr=3.0 → C=1.32812817e-11 F（13.28 pF）、C''=1.32812817e-7 F/m² |
| `illustrative_clearance_creepage_positive_margin` | 2.0 mm 对 1.5 mm → margin=+5.0e-4 m、relative_margin=0.333333333、distance_ratio=1.33333333 |
| `illustrative_clearance_creepage_negative_margin` | 1.2 mm 对 1.5 mm → margin=−3.0e-4 m、relative_margin=−0.2、distance_ratio=0.8（正常返回的算术亏量，非合规判定） |
| `illustrative_parallel_wire_loop_inductance` | l=0.05 m、d=2e-3 m、a=2.5e-4 m → L'=9.31776617e-7 H/m、L=4.65888308e-8 H（46.59 nH，近似） |
| `illustrative_wide_sheet_return_loop_inductance` | l=0.05 m、h=2e-4 m、w=0.01 m → L'=2.51327412e-8 H/m、L=1.25663706e-9 H（1.257 nH，近似） |
| `illustrative_common_mode_displacement_current` | f=1e5 Hz、V=100 V、C=1e-11 F → ω=628318.531 rad/s、I=6.28318531e-4 A（0.628 mA，理想容性代理） |

11 个拒绝示例覆盖：零厚度除零、`NaN` 电压、`Inf` 允许场强、负电压、场强上溢、`bool` 相对介电常数、`εr<1` 越界、负 required 距离、`d=2a` 接触几何、零频率，以及**缺参数**（省略 `allowable_field_v_per_m` 触发 `TypeError`，证明无内置限值默认）。错误类型与消息按实际运行逐字记录，测试重放并核对。

## 5. 限制

1. 仅 L0 教科书公式算术；无任何 L4 测量、求解器、热/电耦合或实验校准。
2. 不做绝缘配合/标准查表：无 IEC/UL/IPC 限值、clearance/creepage 表、污染等级/海拔/涂覆/CTI、工作电压修正或电气间隙规则；不内置材料相对介电常数或介质强度。
3. 不做局部放电、耐压、介质老化/寿命、空间电荷、湿气/温度/频率依赖、多层介质场强分配、边缘/三结合点场强集中或热-电耦合；均匀场结果不能用于判定局放或击穿。
4. 电容/电感/共模电流均为理想化代理：无边缘场、多层堆叠、绕组电容网络、垂直接地/屏蔽、开关波形谐波、谐振、传播、滤波、LISN 或 EMC 限值。
5. 不输出合规/设计放行结论；`margin<0`、`SF<1`、`d≤2a` 等只有最后一项是输入校验拒绝，前两者是需工程评审的观察值。
6. 无不确定度传播、公差叠加或与测量比较的统计（留待 L4）。

## 6. 后续 L4 验证建议（仅计划，未执行）

以下均为**计划建议**，本轮未执行任何实验、未产生 L4 记录、未修改数据库（`L4=0` 不变）；任何硬件样件保持 `NOT_RELEASED`，800 V+ 需正式工程评审与低能量测试计划。

1. **介电耐压/漏电流阶跃**：在受控样件上做直流斜坡升压并记录泄漏电流-电压曲线，提取击穿/拐点电压并与 `E=V/d`（若可测厚）比对；记录厚度分布（SEM/显微）、电极面积、温度、湿度、升压速率与样本数，报告中位数/分布而非单点“安全系数”。
2. **局部放电起始/熄灭电压（PDIV/PDEV）**：用校准局放检测器在屏蔽环境下测量不同厚度、不同介质/涂层、不同边缘/电极结构的 PDIV/PDEV，检验均匀场模型对边缘/气隙/空隙的偏差；明确区分“无局放”判据与模块均匀场算术，不将均匀场 `SF` 当 PD 裕量。
3. **沿面/间隙裕量与爬电**：按计划中的几何/污染/涂覆/海拔组合制作样件，记录实际沿面路径与间隙（显微/CT 或截面），将测量裕量与显式 `required_distance_m` 比较；验证重点是“几何/路径测量不确定度”和“要求值来源可追溯”，而非为模块引入标准表。
4. **层间/绕组电容**：用 LCR 表/阻抗分析仪在多个频率（如 1 kHz–1 MHz）与小信号电平下测量层间/绕组电容，记录 εr 的频率/温度依赖、边缘场与多层堆叠效应；与 `C=ε0εrA/d` 对比得到经验修正因子（只作为后续带来源的 L4 修正，不回写为本模块默认值）。
5. **环路部分电感**：用阻抗分析仪/VNA 测量双导线与宽回流片测试结构的低频环路电感（及短路/开路校准），记录几何公差、引线与端接；与两近似式对比，量化 `d≫a`、`w≫h` 条件和内电感项 `1/4` 的偏差；高频段另测趋肤/邻近效应导致的偏差。
6. **共模电流**：在屏蔽/受控测试台上用电流探头/LISN（或等效测量）测开关节点激励下的共模电流频谱，与 `I=2πfCV` 在基波/特征频率处的量级对比；记录实际 `C`（来自第 4 项）、dv/dt、接地/屏蔽/滤波条件，验证该代理仅作量级估计的定位。
7. **L4 记录与证据边界**：若未来接入实验数据，应按 `experiments/l4_measurements.py` 的严格模式记录几何/材料/工况版本、仪器、校准、不确定度、原始文件哈希与样本量，导入状态保持 `UNVERIFIED_L4_IMPORT`，与本 L0 模块独立存放；不得把本模块的合成示例或 L0 示例写入 L4。

## 7. 复现与文件

```powershell
python -m unittest tests.test_insulation_emc_v018 -v
```

测试只读：重算手算/公式恒等/单位/边界/非法输入/溢出；逐条重放 artifact 的计算与拒绝示例；检查模块无默认参数、无标准/材料常量、无文件/数据库 I/O、无绝对路径；运行前后核对主数据库、v003 模型文件、旧 artifacts 与本模块/artifact 字节不变。测试通过只证明软件行为与示例算术一致，不构成绝缘/局放/EMC/安规或硬件验证。
