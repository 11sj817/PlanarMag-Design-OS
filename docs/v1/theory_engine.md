# PM-DOS Studio V1 理论计算引擎（design_theory）

> 状态：离线 L0/L1 理论门面，研究用途，**硬件 NOT_RELEASED**。  
> 代码：`src/planarmag/studio/design_theory.py`  
> 测试：`tests/test_studio_theory.py`  
> 任务：T03 理论公式与基础参数设计（基线 `main@7ae4939`，仅新增本模块/测试/文档/报告）

## 1. 定位与边界

`design_theory.py` 是 Studio V1 的统一离线理论计算入口：

- 只做确定性 L0/L1 解析计算：输入项目字典 → SI 归一化 → 复用现有 `analytical/`、`solvers/dowell/engine.py` 公式 → 输出可追溯 `records` 与 `summary`。
- **不调用** FEMM / Maxwell / PLECS 等外部求解器、RPC、子进程或网络；不产生求解器结果、收敛或实测证据。
- **不编造**材料参数、厂商磁芯尺寸、窗口尺寸、气隙、热阻、漏感/寄生电容；缺失输入一律 `UNVERIFIED` 并给出原因，不返回 `NaN`/`Infinity`。
- 所有数值计算与存储使用 SI；`display_value`/`display_unit` 仅用于展示（mT、uH、mm、mohm、um 等）。
- 硬件状态在顶层与 `summary` 中固定为 `"NOT_RELEASED"`。

## 2. 公共接口

```python
from planarmag.studio.design_theory import calculate_all, evaluate_design

result = calculate_all(project)   # evaluate_design 是与 calculate_all 相同的可调用别名
```

返回字典恰好包含以下 8 个顶层键：

| 键 | 类型 | 说明 |
|---|---|---|
| `ok` | bool | `True`：输入通过校验并已执行理论计算（可含部分 UNVERIFIED）；`False`：输入校验失败（`status="INVALID_INPUT"`） |
| `status` | str | `ok=True` 时为 `VALID`（全部记录 VALID）/ `WARN`（无 UNVERIFIED 但有 WARN）/ `PARTIAL`（存在 UNVERIFIED，如漏感/寄生电容/缺输入）；`ok=False` 时为 `INVALID_INPUT` |
| `inputs_normalized` | dict | 校验并归一化后的 SI 输入（含来源键/假设说明）；非法输入时保留可解析部分 |
| `records` | list[dict] | 逐条可追溯计算记录（见 §3）；非法输入时为 `validation.error.N` 错误记录 |
| `summary` | dict | 关键汇总值 + 别名 + `reasons`（每个 null 值的原因）+ `record_counts` + `status` + `hardware` |
| `warnings` | list[str] | 输入归一化假设 + 每个 WARN/UNVERIFIED 记录的原因 + 材料库查询告警（去重） |
| `limitations` | list[str] | 固定模型局限清单（离线/非求解器/1-D Dowell/Steinmetz 经验模型/漏感电容不伪造/单节点热/默认 100°C 铜常数等） |
| `hardware` | str | 恒为 `"NOT_RELEASED"` |

容错：顶层若只含 `{"project": {...}}` 包装（来自 Studio HTTP 层）会自动解包。

### 2.1 记录 schema

每条 `records` 元素包含：

| 字段 | 说明 |
|---|---|
| `id` / `key` | 稳定唯一记录标识（如 `magnetic.b_pk`） |
| `group` | `power` / `magnetic` / `conductor` / `core_loss` / `parasitic` / `thermal` / `validation` |
| `name`, `symbol` | 中文名称与符号 |
| `value` | SI 数值；`UNVERIFIED` 时为 `null` |
| `unit` / `si_unit` | SI 单位（如 `T`, `H`, `m^2`, `ohm`, `W/m^3`, `K/W`, `1`） |
| `formula` | 公式文本（含适用约定） |
| `inputs` / `input_sources` | 输入来源列表 `[{symbol, source, value[, unit]}]`，`source` 指回 `project.*` / `core.*` / `winding.*` / `vias.*` / `record:<id>` / `planarmag.core.constants.*` 或 `missing: ...` |
| `assumptions` | 该记录的所有显式假设/适用条件 |
| `source_module` | 复用或实现该公式的模块路径（如 `planarmag.solvers.dowell.engine.foil_layer_sequence_loss`） |
| `status` | `VALID` / `WARN` / `UNVERIFIED` |
| `note` | WARN/UNVERIFIED 原因、方法说明（VALID 可空） |
| `display_value`, `display_unit` | 可选展示量（不参与计算） |
| 方法附加字段 | 如 Dowell `method`, `m_layers`, `layer_count`, `layer_sequence`, `layers`（逐层损耗）；Steinmetz `k_si`, `alpha`, `beta`, `record_id`, `provenance` 等 |

状态语义：

- `VALID`：输入完整，按所列公式/模型直接计算（仍附带模型适用假设）。
- `WARN`：已计算，但包含显式近似/回退或未通过工程检查（如 `B_pk > bmax_t`、Dowell 经典回退、默认 RMS 电流近似、材料库查询仅研究参考、损耗法效率估算）。
- `UNVERIFIED`：输入缺失/不完整、材料库查询被拒（超域/歧义/未知材料/非 SI `unit_note`）、或物理上不可实现（如目标 Lm 对应负气隙）；`value=null` 且 `note` 说明缺什么。

### 2.2 `summary` 键

`summary` 同时提供描述性键与任务约定的短别名（值相同）：

| 描述键 | 别名 | 单位 | 含义 |
|---|---|---|---|
| `input_voltage_v` | `Vin` | V | 输入电压 |
| `output_voltage_v` | `Vout` | V | 输出电压 |
| `output_power_w` | `Pout` | W | 输出功率 |
| `input_power_w` | `Pin` | W | 目标效率下输入功率 |
| `efficiency_target` | — | 1 | 目标效率（已归一化为 0-1 小数） |
| `output_current_a` | `Iout` | A | 输出直流电流 |
| `input_current_a` | `Iin` | A | 输入直流平均电流 |
| `turns_ratio` | — | 1 | N_p / N_s |
| `volts_per_turn_v_per_turn` | — | V/turn | 初级每匝电压 |
| `volt_seconds_per_turn_vs` | — | V*s/turn | 每匝半周期伏秒 |
| `b_pk_t` | `Bmax`, `Bpk` | T | 峰值磁通密度 |
| `delta_b_t` | — | T | 峰峰值磁通摆幅 |
| `lm_h` | `Lm` | H | 励磁电感 |
| `im_pk_a` | `Im_pk` | A | 励磁电流峰值估计 |
| `gap_required_m` | `gap_m`, `gap_required` | m | 目标 Lm 反算气隙（未提供目标 Lm 时为 null） |
| `gap_input_m` | — | m | 项目给定 `core.gap_m` |
| `ae_m2`, `aw_m2` | — | m^2 | 磁芯有效截面积 / 窗口面积 |
| `area_product_m4` | `Ap` | m^4 | 面积积 `Ae*Aw` |
| `ve_m3` | `Ve` | m^3 | 有效体积 |
| `b_peak_check_ratio` | — | 1 | `B_pk / bmax_t` |
| `skin_depth_m` | — | m | 工作温度趋肤深度 |
| `skin_depth_20c_m`, `skin_depth_100c_m` | — | m | 20/100°C 参考趋肤深度 |
| `copper_resistivity_ohm_m` | — | ohm*m | 工作温度铜电阻率 |
| `j_cu_primary_a_per_m2`, `j_cu_secondary_a_per_m2` | — | A/m^2 | 初/次级铜箔平均电流密度 |
| `j_cu_a_per_m2` | `Jcu` | A/m^2 | 上述两者最大值 |
| `foil_r_dc_per_m_ohm` | — | ohm/m | 单箔单位长度直流电阻 |
| `r_dc_primary_ohm` | `Rdc_primary` | ohm | 初级直流电阻 |
| `r_dc_secondary_ohm` | `Rdc_secondary` | ohm | 次级直流电阻 |
| `r_dc_total_ohm` | `Rdc` | ohm | 两绕组直流电阻之和（非折算） |
| `rac_ratio` | `Rac_ratio` | 1 | Dowell 交流系数 `F_R`（层解析 `f_r_total` 或经典闭式） |
| `r_ac_equivalent_ohm` | `Rac` | ohm | `R_dc,p * F_R`（摘要折算，不是完整端到端阻抗） |
| `p_cu_dc_w` | `Pcu_dc` | W | 直流铜损 |
| `p_cu_w` | `Pcu` | W | 交流铜损（Dowell 层解析或经典近似） |
| `p_core_w` | `Pcore` | W | 磁芯损耗 |
| `p_via_w` | `Pvia` | W | 过孔组直流损耗 |
| `r_via_single_ohm`, `r_via_parallel_ohm` | — | ohm | 单孔 / 并联等效直流电阻 |
| `j_via_a_per_m2` | — | A/m^2 | 孔壁平均电流密度 |
| `total_loss_w` | — | W | 效率估算所用损耗和 |
| `efficiency_estimate` | — | 1 | 损耗法效率估算 |
| `temperature_rise_k` | — | K | 单节点温升 |
| `hotspot_c` | — | degC | `ambient_c + ΔT` 预估热点温度 |
| `leakage_inductance_h` | — | H | 恒为 null（缺完整几何，UNVERIFIED） |
| `parasitic_capacitance_f` | — | F | 恒为 null（缺几何/耦合模型，UNVERIFIED） |

规则：任何数值字段无法计算时值为 `None`，并在 `summary["reasons"][key]` 给出原因（描述键与别名键均有对应原因）。`summary["record_counts"]` 给出 VALID/WARN/UNVERIFIED/total 计数。

## 3. 输入归一化、别名与校验

### 3.1 必填与可选

- 必填（缺失/非有限/非正 → `ok=False`）：`input_voltage_v`（>0，≤1e6 V）、`output_voltage_v`（>0，≤1e6 V）、`output_power_w`（>0，≤1e9 W）、`frequency_hz`（>0，≤1e9 Hz）。
- 可选：`efficiency_target`（0<η≤1；1<η≤100 按百分数归一化并 warning；缺失 → Pin/Iin/损耗预算 UNVERIFIED）、`ambient_c`（-273.15<T≤300°C）、`max_temp_c`（-273.15<T≤500°C，且若同时给 ambient 必须 `max>ambient`）、`topology`（`LLC` / `generic`，省略或空串默认 `generic`，未知值报错）、`name`（省略/空串默认 `unnamed_project`）。
- 铜工作温度优先级：顶层 `winding_temp_c`/`copper_temp_c`/`operating_temp_c` → `max_temp_c` → 默认 **100°C**（显式假设并 warning）。若给 `winding.sigma_s_m`，直接 `rho=1/sigma`（假设对应工作温度，不再温度修正）。
- 未给 `sigma_s_m` 时使用 `planarmag.core.constants` 常数：`COPPER_RHO_20_OHM_M = 1.724e-8 ohm*m`、`COPPER_ALPHA_20_PER_K = 3.93e-3 /K`，经 `conductor.copper_resistivity(T)` 线性温度修正（约 0-200°C 适用）。

### 3.2 别名（节选）

- 顶层：`vin_v/vin/input_voltage`、`vout_v/vout/output_voltage`、`pout_w/pout/output_power/power_w`、`f_hz/frequency/fsw_hz/fs_hz/switching_frequency_hz`、`efficiency/target_efficiency/eta_target/eta`、`ambient_temp_c/ta_c`、`max_temperature_c/t_max_c/hotspot_limit_c`、`winding_temp_c/copper_temp_c/operating_temp_c`、`llc_bridge/bridge/bridge_type`、`primary_voltage_amplitude_v/vpri_pk_v/primary_voltage_v`。
- core：`ae/ae_mm2`、`le/le_mm`、`ve/ve_cm3`、`aw_m2/wa_m2/window_area_m2/aw_mm2`、`bmax_t/b_max_t/b_sat_t/bsat_t`、`air_gap_m/lg_m/gap_mm`、`mu_r/relative_permeability/mu`、`al_nh/al_nh_per_turn2`（单位 nH/N²，内部 ×1e-9 转 H）、`core_material/grade`、`target_lm_h/lm_target_h/desired_lm_h`（也可在顶层）、`temp_c/core_loss_temp_c/core_loss_temperature_c`（或顶层 `core_loss_temp_c/core_temp_c/core_material_temp_c`，其次显式 `winding_temp_c/copper_temp_c/max_temp_c`）、`steinmetz:{k,alpha,beta,unit_note?}`（或扁平 `k/alpha/beta/steinmetz_k/...`；空占位 `{}` 视作未提供）。
- winding：`layer_count/n_layers/num_layers`、`np/n_primary/n_p`、`ns/n_secondary/n_s`、`foil_thickness_m/foil_thickness_mm/foil_thickness_um/copper_thickness_m`、`foil_width_m/foil_width_mm/winding_width_m/conductor_width_m`、`parallel_primary/primary_parallel`、`parallel_secondary/secondary_parallel`、`fill_factor/copper_fill_factor`、`mean_turn_length_m/mtl_m/turn_length_m/average_turn_length_m/avg_turn_length_m/mean_turn_length_mm`（也可在顶层 `mean_turn_length_m/mtl_m`）、`primary_current_rms_a/ip_rms_a`、`secondary_current_rms_a/is_rms_a`、`layer_sequence/layer_order/layer_roles/sequence/stack`。
- 层序列格式：字符串或列表，如 `["S","P","P","S"]`、`"S-P-P-S"`、`"SPPS"`、`"次-初-初-次"`、`["S1","P2",...]`，也可为 `{"winding":"P","sign":+1}` 对象。每个 token 以 P/PRIMARY/初 表示初级，S/SECONDARY/次/副 表示次级；前后缀 `+/-` 可翻转电流符号。长度必须等于 `winding.layers`（若 `layers` 省略则由序列长度推导）。
- vias：`count/n_vias/n/quantity`、`finished_diameter_m/_mm/diameter_m`、`plating_m/plating_thickness_m/plating_um`、`length_m/via_length_m/barrel_length_m/effective_length_m/length_mm`、`sigma_s_m/conductivity_s_m`、`current_a/current_rms_a/i_rms_a/total_current_a`。
- thermal：`rth_k_per_w/thermal_resistance_k_per_w/theta_ja_k_per_w/rth_ja_k_per_w`（也可顶层同名键）、`power_w/loss_w/total_loss_w`（或顶层 `thermal_power_w/dissipation_w`）。

### 3.3 校验规则

- 数值必须为有限实数（拒绝 bool、NaN、Inf、字符串）；整数字段拒绝布尔与非整数浮点。
- 范围：`winding.layers` 整数 1..32；`primary_turns/secondary_turns` 整数 1..100000；`parallel_*` 整数 1..1024；`vias.count` 整数 1..100000；`foil_thickness_m` (0, 0.1]；`foil_width_m` (0, 10]；`mean_turn_length_m` (0, 100]；`fill_factor` (0, 1]；`ae_m2` (0, 10]；`le_m` (0, 100]；`ve_m3` (0, 10]；`window_area_m2` (0, 10]；`bmax_t` (0, 3]；`gap_m` [0, 0.5]；`mu_r` (0, 1e8]；`al_nh` 对应 AL (0, 10] H/N²；`target_lm_h` (0, 1000]；`sigma_s_m` [1e3, 1e12]（超出 1e6-1e9 额外 warning）；过孔尺寸/长度均为正；`rth` ≥0；热损耗 ≥0；`steinmetz.k/alpha/beta` 正有限且 alpha/beta ≤10；`core.steinmetz` 若提供任一参数则 k/alpha/beta 必须齐全。
- 空字符串/空列表的 `core.material`、`steinmetz`、`layer_sequence` 视为"未提供"（可选字段，不使整个项目非法）。
- 校验失败：返回 `ok=False, status="INVALID_INPUT"`，`records` 为 `validation.error.N` 记录（含具体错误），`warnings` 列出错误，`summary` 全 null + 原因，`hardware="NOT_RELEASED"`；不抛异常、不产生 NaN。

## 4. 公式范围与来源模块

### 4.1 功率、电流、匝比、伏秒

| 记录 id | 公式 | 来源/说明 |
|---|---|---|
| `power.output` | `P_out = project.output_power_w` | 设计目标值 |
| `power.input` | `P_in = P_out / eta_target` | 缺 η 时 UNVERIFIED（不假设默认效率） |
| `power.loss_budget` | `P_loss,target = P_in - P_out` | 目标损耗预算 |
| `current.output` | `I_out = P_out / V_out` | 直流输出电流 |
| `current.input` | `I_in = P_in / V_in` | 直流母线平均输入电流 |
| `magnetic.turns_ratio` | `n = N_p / N_s` | `analytical.transformer.turns_ratio` |
| `magnetic.volts_per_turn` | `V/turn = V_in / N_p` | 初级每匝电压 |
| `magnetic.volt_seconds_per_turn` | `V*s/turn = V_in / (2 f N_p) = ΔB * A_e` | 对称方波半周期伏秒 |

### 4.2 磁通密度、磁路与气隙

- 初级方波幅值 `V_pri,pk`：显式 `primary_voltage_amplitude_v/vpri_pk_v` 优先；否则 LLC 默认全桥约定 `= V_in`（`llc_bridge="half"` 时 `= V_in/2`）；generic 默认 `= V_in`。若实际绕组电压不同须用显式字段覆盖。
- `magnetic.b_pk`：`B_pk = V_pri,pk / (4 * f * N_p * A_e)`，调用 `planarmag.analytical.transformer.flux_density_square_rms(v_rms_v=V_pri,pk, frequency_hz=f, turns=N_p, ae_m2=A_e)`。  
  说明：任务约定使用系数 4（对称方波幅值口径）。纯正弦 RMS 电压精确式为 `V_rms/(sqrt(2)*pi*f*N*Ae)`（`transformer.flux_density_sine_rms`，系数 4.44288…），本模块不混用两套口径，并在 `assumptions` 中写明。
- `magnetic.delta_b`：`ΔB = 2 * B_pk`（对称 ±B_pk，无直流偏置）。
- 几何记录：`magnetic.core_ae`（`core.ae_m2`）、`magnetic.core_window_area`（`core.window_area_m2`）、`magnetic.area_product`（`A_p = A_e * A_w`，不编造尺寸）、`magnetic.core_volume`（优先 `core.ve_m3`；否则 `V_e ≈ A_e * l_e` 近似）。
- `magnetic.lm`：
  1. 给定 `core.al_nh`（转 `AL` H/N²）且有 `N_p`：`L_m = AL * N_p^2`（`transformer.magnetizing_inductance`），AL 优先。
  2. 否则给定 `gap_m > 0`、`A_e`、`N_p` 且 `le_m`、`mu_r` 齐全：  
     `L_m = N_p^2 / ( l_e/(mu0*mu_r*A_e) + l_g/(mu0*A_e) )`（VALID，1-D 均匀磁路，忽略边缘磁通/饱和）。
  3. 缺 `le_m` 或 `mu_r` 但有 `gap_m>0`：气隙主导近似 `L_m ≈ mu0 * N_p^2 * A_e / l_g`（WARN，明确忽略磁芯磁阻）。
  4. 未给 `gap_m`（或 `gap_m=0`）但 `le_m`、`mu_r`、`A_e`、`N_p` 齐全：`L_m = mu0 * mu_r * N_p^2 * A_e / l_e`；若 `gap_m` 完全缺省则 WARN（按无气隙处理），显式 `gap_m=0` 则 VALID。
  5. 其余 → UNVERIFIED（不编造 mu_r/le）。
- `magnetic.im_pk`：`I_m,pk = V_pri,pk / (4 * f * L_m)`（对称方波下三角励磁电流：半周期 `ΔI=V/(2fL)`，峰值 `ΔI/2`；`extra.i_m_rms_a = I_m,pk/sqrt(3)`）。
- `magnetic.gap_required`：仅当提供目标 `target_lm_h`（core 或顶层）、`A_e`、`N_p` 时：
  - `le_m`、`mu_r` 齐全：`l_g = mu0 * A_e * N_p^2 / L_m,target - l_e / mu_r`；若结果 <0 → UNVERIFIED（不返回负气隙，note 给出负值原因）。
  - 缺 `le_m/mu_r`：气隙主导近似 `l_g ≈ mu0*A_e*N_p^2 / L_m,target`（WARN）。
  - 缺目标 Lm/Ae/Np → UNVERIFIED。`magnetic.gap_input` 仅回显项目给定 `core.gap_m`（不用于反算）。
- `magnetic.b_peak_check`：`ratio = B_pk / core.bmax_t`；`ratio>1` → WARN（饱和风险）；缺 `bmax_t` 或 `B_pk` → UNVERIFIED（不编造材料饱和磁密）。

### 4.3 导体、趋肤深度、Dowell 与过孔

- 铜电阻率 `conductor.resistivity`：见 §3.1。
- 趋肤深度：`δ = sqrt(ρ / (π * f * mu0 * mu_r))`，`mu_r=1`，调用 `conductor.skin_depth`。三条记录：
  - `conductor.skin_depth_20c`：`rho(20°C)=1.724e-8`；
  - `conductor.skin_depth_100c`：`rho(100°C)`；
  - `conductor.skin_depth_operating`：项目工作温度对应 `rho`（若给 `sigma_s_m` 则用 `1/sigma`）。
- 铜箔 RMS 电流：显式 `winding.primary/secondary_current_rms_a` 优先；否则次级用 `I_out`、初级用 `I_in`（ILC/直流平均近似；若缺 η 用 `(N_s/N_p)*I_out` 理想安匝折算）→ 相关记录 WARN，`assumptions/note` 记录来源。
- 铜箔电流密度：`J_p = I_p,rms / (w_f * t_f * parallel_primary)`，`J_s = I_s,rms / (w_f * t_f * parallel_secondary)`（均流/平均截面假设）。
- 铜箔 DC 电阻：`r_dc' = rho/(w_f*t_f)`（ohm/m，单箔）；需 `winding.mean_turn_length_m`（或别名）：
  `R_dc,p = rho * l_turn * N_p / (w_f * t_f * parallel_primary)`，次级同理。不含端接/过孔/趋肤效应；缺平均匝长 → UNVERIFIED。
- DC 铜损：`P_cu,dc = I_p,rms^2 * R_dc,p + I_s,rms^2 * R_dc,s`（RMS 为近似时 WARN）。
- Dowell 交流系数与铜损（复用 `planarmag.solvers.dowell.engine`）：
  - **层解析（优先）**：当提供合法 `layer_sequence` 且满足"每层=1 匝"约定 `n_P_layers == N_p * parallel_primary` 且 `n_S_layers == N_s * parallel_secondary` 时，调用 `foil_layer_sequence_loss(FoilLayer[...], f, rho_ohm_m)`。层电流由理想安匝平衡 `N_p*I_p,rms = N_s*I_s,rms` 折算（次级用显式或 `I_out` 近似；各 `parallel` 箔均流；不含励磁电流分量），层序闭合由引擎校验。输出：
    - `conductor.dowell_f_r`：`F_R = P_ac/P_dc = f_r_total`，`method="layer_sequence"`，附 `layer_count`、`layer_sequence`、逐层 `layers`（`p_dc_w_per_m`, `p_ac_w_per_m`, `f_r`）、`p_ac_w_per_m`, `p_dc_w_per_m`；VALID。
    - `conductor.dowell_p_ac`：`P_cu,ac = P_ac' * l_turn`（W/m × 平均匝长）；缺 `mean_turn_length_m` → UNVERIFIED（仍可在 `dowell_f_r` 记录额外字段读取 `p_ac_w_per_m`）。
  - **经典闭式回退**：未提供 `layer_sequence`（或层数与 `N*parallel` 不一致/层解析失败）时，调用 `dowell_foil_factor(t_f, f, m_layers=layers, rho_ohm_m)`：
    `F_R = D*[(sinh2D+sin2D)/(cosh2D-cos2D) + (2/3)(m²-1)(sinhD-sinD)/(coshD+cosD)]`，`D=t_f/δ`。记录 `method="classical_foil_factor"`, `m_layers`, `penetration_ratio_delta`，状态 WARN（单块 m 层同电流近似，未区分初/次级排布）。
    `P_cu,ac ≈ F_R * P_cu,dc`（基于总直流铜损的近似，WARN；缺 P_cu,dc 时 UNVERIFIED）。
  - 缺少铜厚/层数 → `dowell_f_r`/`dowell_p_ac` UNVERIFIED。
  - 所有 Dowell 记录均注明 1-D 无限宽箔、正弦稳态、切向磁场、不含端部/过孔/端接/气隙边缘场/3-D 效应。
- 过孔（`conductor.via_*`，复用 `analytical.conductor`）：
  - 截面积 `A_via = π * t_plating * (d_finished + t_plating)`（`via_barrel_area`）；
  - 单孔 DC 电阻 `R_via,1 = rho_via * l_via / A_via`（`via_dc_resistance`；`rho_via` 取 `vias.sigma_s_m` 的倒数或工作温度铜电阻率）；
  - 并联等效 `R_via,eq = R_via,1 / N`（理想均流）；
  - 孔壁平均电流密度 `J_via = (I_via,total / N) / A_via`（`via_current_density`）；
  - 过孔组损耗 `P_via = I_via,total^2 * R_via,1 / N`（`parallel_via_loss(..., sharing_factor=1.0)`）。
  - 过孔总电流未显式给 `vias.current_a` 时默认取 `I_out`（次级侧假设，WARN）；缺失 `vias` 或尺寸 → UNVERIFIED。

### 4.4 磁芯损耗（Steinmetz）

- 记录 `core_loss.density`（`P_v` W/m³）与 `core_loss.total`（`P_core` W）。
- **显式参数优先**：项目给 `core.steinmetz.{k,alpha,beta}` 时调用 `analytical.core_loss`：
  - `P_v = volumetric_loss_steinmetz(f, B_pk, k, alpha, beta) = k * f^alpha * B_pk^beta`；
  - `P_core = core_loss_w(f, B_pk, k, alpha, beta, V_e) = P_v * V_e`（缺 `V_e` 时仅给密度，总损耗 UNVERIFIED）。
  - `k` 必须为 SI 约定：f [Hz]、B_pk [T 峰值]、P_v [W/m^3]。`unit_note` 仅记录，不做单位换算；若 `unit_note` 明显只含非 SI 单位（如 kHz / mT / kW/m^3 / mW/cm^3）且未给出 SI 目标单位，判定 `UNVERIFIED` 拒绝计算以免 k 错标。
- **材料库只读查询**：未给显式 Steinmetz 但给 `core.material` 时，仅当同时具备确认的 `B_pk`、`f` 与显式温度（`core.temp_c` / 顶层 `core_loss_temp_c` 等 / 显式 `winding_temp_c` / `max_temp_c`；仅 ambient 不够）才调用 `analytical.core_materials.steinmetz_loss_density(material, f, B_pk, T)`，`allow_extrapolation=False`：
  - 成功：`core_loss.density` / `core_loss.total` 状态 WARN（研究参考估算），附 `record_id`, `material`, `manufacturer`, `k_si`, `alpha`, `beta`, `k_source`, `verification_status`, `provenance`, `lookup_warnings`；材料库告警写入 `warnings`（前缀 `core_materials[record_id]:`）。
  - 查不到/超声明适用域/多记录歧义/离散温度不匹配/未知材料 → UNVERIFIED，note 记录原因（截断至 420 字符），不编造、不外推。
- 既无显式参数也无 `core.material` → UNVERIFIED（不设默认材质）。
- 所有记录在 `assumptions` 中注明 Steinmetz 适用条件：经典正弦/对称波形、均匀 B、无直流偏置/温度耦合（除非系数对应工况）、须覆盖目标频率/磁密/温度/波形，不含局部饱和与气隙边缘磁通。

### 4.5 漏感与寄生电容（恒 UNVERIFIED）

- `parasitic.leakage_inductance`、`parasitic.parasitic_capacitance` 恒为 `UNVERIFIED`、`value=None`，`note`/`assumptions` 说明缺少完整绕组几何（层间绝缘厚度、排布/交错、端部与气隙边缘场）与耦合模型，不提供无几何依据的闭式/经验伪造值。`summary.leakage_inductance_h`/`parasitic_capacitance_f` 恒为 null + reason。

### 4.6 热与效率估算

- `thermal.temperature_rise`：仅当同时有热阻 `R_th`（`thermal.rth_k_per_w` 或其别名/顶层同名键）和损耗时，调用 `analytical.thermal.temperature_rise_k(P, R_th)` 得 `ΔT = R_th * P`：
  - 损耗优先显式 `thermal.power_w`（VALID）；
  - 否则用可计算的 `P_cu,ac + P_core (+ P_via)` 求和（VALID→WARN，note 说明未含端接/漏感等，且缺 Pcu 或 Pcore 时不使用部分和 → UNVERIFIED）。
  - 无热阻或无损耗 → UNVERIFIED。**不做耦合迭代**（由主控其它模块负责）。
- `thermal.hotspot_temperature`：`T_hot = ambient_c + ΔT`；缺任一 → UNVERIFIED；若提供 `max_temp_c` 且 `T_hot > max_temp_c` → WARN 并告警。
- `power.efficiency_estimate`：需 `Pcu` 与 `Pcore` 均可计算：`η_est = P_out / (P_out + P_cu,ac + P_core + P_via)`（`P_via` 缺失时记 0 并在 note 说明，WARN）。不是实测效率，不含端接/漏感/驱动损耗；缺任一主要损耗项 → UNVERIFIED。

## 5. 假设与局限汇总

1. **离线理论级**：L0/L1 确定性估算，仅用于早期研究/趋势比较/量级筛选；不能作为制造、绝缘、热或安全签核，硬件 `NOT_RELEASED`。
2. **波形约定**：功率/电流为直流量；B/Im 采用对称双极性方波（系数 4，`V_pri,pk` 默认按 Vin/全桥 LLC 约定，可显式覆盖）；未给 RMS 电流时以 DC 电流近似（WARN）。未做 LLC FHA/时域波形、占空比、死区、同步整流压降建模。
3. **Dowell 1-D 局限**：无限宽箔、正弦稳态、切向磁场；不含端部、过孔/端接、气隙边缘场、3-D 电流拥挤；经典回退按 `m=layers` 单块近似（WARN）；层解析要求"每层=1 匝且层数 = turns × parallel"且假设理想安匝平衡（不含励磁电流）。
4. **Steinmetz 经验模型**：经典正弦式，无直流偏置/温度/波形修正（除非系数来自对应工况）；材料库 v013 行有各自适用域、厂商差异及研究参考告警，禁止外推。
5. **不伪造**：无默认材质、无厂商磁芯尺寸、无默认饱和磁密/磁导率/热阻；缺项 → UNVERIFIED + 原因。
6. **漏感/寄生电容**：无完整几何与耦合模型，恒 UNVERIFIED。
7. **热**：单节点稳态 Rth 模型，无耦合迭代/对流/辐射/接触热阻/局部热点。
8. **铜温度默认**：未给绕组温度与 max_temp_c 时默认 100°C（显式假设并 warning）；sigma_s_m 给定时不做温度修正。
9. **数值精度**：所有中间结果检查有限性，非法/溢出输入不产生 NaN；最终结果经 `json.dumps(..., allow_nan=False)` 防御性检查。

## 6. 参考算例（测试同款 4 层 SPPS）

测试工程 `tests/test_studio_theory.py::spps_project`：Vin=24 V, Vout=24 V, Pout=50 W, f=100 kHz, η=0.95, max_temp=100°C，Ae=1.6e-4 m², le=0.08 m, Ve=1.28e-5 m³, Aw=2.0e-4 m², gap=0.5 mm, mu_r=2000, bmax=0.4 T, Steinmetz k=2.5/α=1.3/β=2.5，4 层 SPPS（`["S","P","P","S"]`），Np=Ns=2，铜厚 0.1 mm，箔宽 20 mm，平均匝长 60 mm，8 过孔（d=0.3 mm, plating=25 µm, L=1.6 mm）。

运行 `python -m unittest tests.test_studio_theory -v`：24 tests OK（0.15 s 左右，离线）。该算例结果：`ok=True, status="PARTIAL"`，43 条记录（VALID 31 / WARN 7 / UNVERIFIED 5），关键值：

| 量 | 值 |
|---|---|
| Iout / Iin | 2.08333 A / 2.19298 A |
| Pin (η=0.95) | 52.6316 W |
| B_pk / ΔB | 0.1875 T / 0.375 T |
| L_m / I_m,pk | 1.48935 µH / 40.29 A |
| F_R（层解析 SPPS）/ P_cu,ac | 1.00269 / 0.01183 W |
| P_core（显式 Steinmetz） | 1.54047 W |
| R_via,1 / R_via,eq | 1.42040 mΩ / 0.17755 mΩ |
| η_est（损耗法） | 0.96987 |
| 漏感 / 寄生电容 / 热（缺热阻） | null + UNVERIFIED（明确原因） |

## 7. 变更与复核记录

- 本模块仅新增 `src/planarmag/studio/design_theory.py`、`tests/test_studio_theory.py`、`docs/v1/theory_engine.md`、`artifacts/v1_studio/subagents/T03/report.md`；不修改现有 `analytical/`、`solvers/` 或并发 PM020 工作区文件。
- 测试命令：`PYTHONDONTWRITEBYTECODE=1 python -m unittest tests.test_studio_theory -v`（结果见 T03 report）。
