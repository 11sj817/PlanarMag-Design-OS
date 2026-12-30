# Studio V1 集总热网络与电磁热耦合（T14）

- 模块：`src/planarmag/studio/thermal_coupled.py`
- 测试：`tests/test_studio_thermal_coupled.py`
- 版本：`SCHEMA_VERSION = 1.0.0`，`MODEL_VERSION = 1.0.0`
- 硬件状态：**NOT_RELEASED**（研究/教学/筛选用途，非设计放行，非热设计签核）
- 求解器/RPC/网络：**不调用**（纯离线确定性计算；不使用 FEMM/Maxwell/AEDT/PLECS，不做 socket/subprocess 调用）
- 模型定位：**1-D 集总热阻网络（稳态 + 可选一阶/集总瞬态 + 可选电-热迭代）**，不是 3-D CFD/FEA 热求解器，未经实验校准。

## 1. 稳定 API

```python
analyze_thermal(project, operating=None, loss_result=None, options=None) -> dict
iterate_electrothermal(project, options=None, operating=None, loss_result=None) -> dict
build_thermal_network(project, options=None) -> dict
transient_step_response(project, options=None, loss_result=None, operating=None) -> dict
thermal_to_json(result) -> str
```

- `project`、`operating`、`loss_result`、`options` 均为普通 dict（或 `None`），**不修改调用方输入**。
- `analyze_thermal` 返回体至少包含：`{ok, status, nodes, network, boundary, sources, iterations, result, hotspot, checks, warnings, limitations, hardware:"NOT_RELEASED"}`，另附 `missing, transient, loss_source, assumptions, provenance, schema_version, model_version, inputs, max_temp_c_limit` 等。
- `status` 判定（优先级从高到低）：
  1. `FAIL`：任一校验项 `FAIL`（电-热发散/热失控、能量平衡失败、热点超过显式 `max_temp_c` 等）；此时 `ok=False`，绝不伪造收敛；
  2. `UNVERIFIED`：缺少必需显式输入（热阻/边界、环境温度、铜损/磁芯损耗、via 导热率等），`result` 为 `None` 或为已给损耗的**部分**结果（`losses_complete=False` 且 `missing` 明列缺失项）；
  3. `WARN`：已求解但存在警告/假设（如自动损耗源本身为 `WARN/UNVERIFIED`、磁芯损耗固定不随温度变化、默认铜损参考温度 20 °C、PCB k 仅元数据、忽略未知 `rth_*` 键、瞬态准静态假设等）；
  4. `VALID`：全部必需输入显式、求解通过全部校验且无警告。
- 非法数值/结构输入直接抛 `ValueError`：负/零/NaN/Inf/布尔热阻、负/NaN/Inf/布尔功率、负/NaN 环境温度（低于绝对零度）、负/零 `h`/`area_m2`/界面热阻/`k`/`Cth`、自环边、未声明却出现的热容节点、断路/未连到 `ambient` 的奇异网络、奇异或病态（条件数 > 1e14）矩阵、非法边界冲突（同时给 `rth_ext_k_per_w` 与 `h_conv_w_m2_k`）、非法选项（`damping` 不在 (0,1]、`tol<=0`、`max_iter<1`、`runaway_temp_c <= ambient_c`、非法磁芯温度模型等）。返回前递归检查有限性并执行 `json.dumps(result, allow_nan=False)` 自检。

## 2. 热网络：显式输入（`project["thermal"]`）

### 2.1 节点与热阻

- 规范节点名：`winding`、`core`、`pcb`（别名 `board`→`pcb`）、`ambient`（固定温度边界节点，温度由环境温度给出）、可选 `via`、`hotspot` 以及任意自定义节点名。`ambient` 节点不能注入功率、不能作为边界连接目标、不能设 `Cth`。
- 节点集合由边/边界/via/pcb/`c_th_j_per_k`/`network.nodes` 推导；若没有任何边但仍给出冷却标签，节点骨架默认为 `winding/core/pcb/ambient`（温度均为 `None`，状态 `UNSOLVED`）。
- 每节点 `Cth` 可选：`thermal.c_th_j_per_k: {node: C_th [J/K]}`，必须显式且 > 0；未给不影响稳态，但瞬态为 `UNVERIFIED`。
- 热阻来源（全部显式，且必须有限、> 0 K/W）：
  1. `thermal.edges` / `thermal.network.edges`：`[{node_a, node_b, rth_k_per_w, label?, method?}]`（别名 `from/to/a/b`、`rth`/`resistance_k_per_w`）。同一对节点重复出现 = 并联支路，电导相加。缺 `rth_k_per_w`（键缺失或 `null`）→ 记入 `missing`，不编造。
  2. `thermal.rth_k_per_w` 映射：`{"winding-core": 2.0, "board:ambient": 4.0}`（分隔符 `->`、`-`、`:`、`~` 或单个 `_`）。
  3. 命名键 `thermal.rth_<a>_<b>_k_per_w` 或 `rth_<a>_to_<b>_k_per_w`（如 `rth_winding_ambient_k_per_w`、`rth_core_ambient_k_per_w`、`rth_winding_pcb_k_per_w`）；值为 `null` 时记入 `missing` 指明键名；无法解析为两节点的 `rth_*` 键给 warning 并忽略（如 `rth_ja_k_per_w`）。
  4. 拓扑预设 `thermal.topology`：
     - `"series"`：需 `series_order`（以 `ambient` 结尾、节点不重复）+ `series_rth_k_per_w`（长度 = len(order)-1）；
     - `"star"` / `"parallel"`：需 `star_rth_k_per_w` / `parallel_rth_k_per_w`（或 `rth_to_ambient_k_per_w`）映射 `node -> Rth(node, ambient)`；
     - `"general"` / `"auto"` / 省略：仅由显式边构建；`network.topology` 字段为推导标签（`single_node`、`single_node_parallel`、`star`、`star_parallel`、`series_chain`、`general`、`general_with_parallel_edges`）。
  5. `thermal.via_array`（对象或列表）：`{node_a, node_b, count, finished_diameter_m, plating_thickness_m, length_m, k_w_m_k, parallel_extra_paths_k_per_w?}`。**铜导热率 `k_w_m_k` 必须显式给出**（不默认 400 W/mK）；`count`/`finished_diameter_m`/`plating_thickness_m`/`length_m` 若 via 规格未给，可显式取自 `project.vias` 同名字段（`count`、`finished_diameter_m`、`plating_m`/`plating_thickness_m`、`length_m`），并在 `network.via_array[].sources` 记录来源。单孔热阻调用 `planarmag.analytical.thermal.via_barrel_thermal_resistance(d, b, L, k)`（即既有 API 中的 via 筒壁热阻；`via_sleeve_thermal_resistance` 为其别名），阵列调用 `planarmag.analytical.thermal_dynamic.via_array_thermal_resistance(count, single_R, extras)`。
  6. `thermal.pcb_conduction` / `thermal.pcb`（可选，PCB 层间等效 `k_z`/`k_xy`）：`{node_a, node_b, area_m2, k_z_w_m_k 或 k_xy_w_m_k, direction:"z"|"xy", thickness_m(z) 或 length_m(xy)}`，调用 `analytical.thermal.plane_wall_thermal_resistance(length_m, area_m2, k)`。若只给 `k_z_w_m_k`/`k_xy_w_m_k` 而没有任何节点/几何字段，则仅作为 `network.pcb_effective_k` 元数据并 warning，不加边。缺几何/节点/`k` 时列入 `missing`（`UNVERIFIED`）。

### 2.2 边界条件（到固定 `ambient` 节点）

- 支持 `thermal.boundary` / `thermal.boundaries`（单对象、列表或 `label->spec` 映射）以及顶层简写 `boundary_node` + `rth_ext_k_per_w` / `h_conv_w_m2_k`+`area_m2` / `rth_interface_k_per_w`。
- 每条边界：
  - 显式外部热阻：`rth_ext_k_per_w`（或边界内 `rth_k_per_w`）；或
  - 显式对流：`h_conv_w_m2_k` 与 `area_m2` **同时给出**，`R_conv = 1/(h·A)`；缺 `area_m2` 或 `h_conv_w_m2_k` → `missing` 指明字段，不默认；
  - 可选界面热阻 `rth_interface_k_per_w`（别名 `rth_tim_k_per_w`、`rth_contact_k_per_w`）与外部热阻/对流热阻**串联**：`R_total = R_ext + R_interface`；
  - 同时给 `rth_ext_k_per_w` 与 `h_conv_w_m2_k`/`area_m2` → `ValueError`（歧义，不自动并联）；
  - `cooling` / `mode` 字符串（`"natural"`、`"forced_air"`、`"liquid"` 等）**仅作标签**存入 `boundary.entries[].cooling` 与 `boundary.cooling_label`；`flow` 等字段不参与任何 `h` 关联式，不会凭冷却名称/流量编造 `h` 或 `Rth`。
- 若项目只有 `cooling` 名称（如示例工程 `natural`、两个 `rth_*_ambient_k_per_w: null`）而无数值边界/热阻 → `boundary.numeric_boundary_supplied=False`、`network.edges=[]`、`status="UNVERIFIED"`、`result=None`、`missing` 列出缺失键与通用网络热阻项，并 warning 明示冷却标签仅为元数据、未编造默认 `h`/`Rth`。**本模块不提供任何教学/经验默认 `h` 或 `Rth`**（因此不存在需要关闭的默认值）。
- 环境温度 `ambient_c`（或 `ambient_temperature_k`）来源优先级：`options` > `operating` > `project.thermal` > `project`；键：`ambient_c`, `ambient_temp_c`, `t_ambient_c`, `ta_c`, `ambient_temperature_c`（°C）或 `ambient_temperature_k`, `ambient_k`, `t_ambient_k`（K）。缺失 → `UNVERIFIED` 并在 `missing` 列出。绝对温度必须 > 0 K（°C > -273.15）。
- 温度上限 `max_temp_c`（可选，来源优先级同上）：给定时检查热点，`margin = max_temp_c - T_hotspot`；超出 → 校验 `max_temperature_limit=FAIL`、`status="FAIL"`、warning；未给 → 该校验 `UNVERIFIED`（不影响其他结果）。

## 3. 稳态求解与公式

- 每条边电导 `G_ij = 1/R_ij` [W/K]；未知节点（除 `ambient` 外全部节点）线性方程组：

  ```
  G θ = P ,   G_ii = Σ_j G_ij (含到 ambient 的边界电导)，G_ij = -G_ij (i≠j)
  T_i[K] = θ_i + T_amb[K] ,  T_amb[K] = ambient_c + 273.15
  ```

- 实现复用 `planarmag.analytical.thermal.solve_thermal_network_1d`（纯 Python 部分主元高斯消元 + 行均衡回退；矩阵奇异/未连接 `ambient` 抛 `ValueError`），并先做 BFS 连通性检查；再用 numpy 组装缩减电导矩阵计算 2-范数条件数（> 1e14 拒绝为病态）。
- 求解后校验（写入 `checks`）：
  - `resistances_positive`、`network_connected_to_ambient`、`matrix_conditioning`（cond ≤ 1e10 PASS，否则 WARN）；
  - `power_nonnegative`、`power_balance`（`|ΣP - boundary_heat_out|`）、`energy_balance_residual`（求解器节点/全局能量残差）、`edge_flow_consistency`（`max |flow_e - (T_a-T_b)/R_e|`）；
  - `temperatures_finite_above_0k`（所有节点 > 0 K）、`temperatures_not_below_ambient`（非负热源 + 正电导网络下所有未知节点温升 ≥ -1e-7 K）；
  - `loss_sources_present`、`electrothermal_convergence`（仅耦合时）、`core_loss_temperature_dependence`（仅耦合时）、`max_temperature_limit`、`transient_available`、`transient_response`（请求瞬态时）。
- 输出温度：`nodes[name].temperature_c / temperature_k / temperature_rise_k`（K 与 °C 温升数值相同）；`result.node_temperatures_c`、`node_rises_k`、`power_by_node_w`、`boundary_heat_out_w`、`energy_residual_w`、`max_edge_flow_residual_w`、`condition_number`、`hotspot_to_ambient_rth_k_per_w = ΔT_hotspot/ΣP`。
- 热点 `hotspot = {node, temperature_c, temperature_k, temperature_rise_k, power_w, margin_k?, max_temp_c_limit?, from_converged_iteration, converged}`：非 `ambient` 节点中温度最高者（并列按节点顺序确定）。

## 4. 热源读取与分配

- 优先级：`loss_result` > 显式 `options.losses` > `operating.losses` > `project.thermal.losses` > `project.losses` > 只读 `planarmag.studio.loss_analyzer.analyze_losses(project, operating)` > 只读 `planarmag.studio.design_theory.calculate_all(project)` 回退（仅当前者抛异常或没有任何可用损耗时）。自动调用失败/不可用不会中断，warning 记录异常类型与信息。
- 损耗映射可识别：
  - 直接键或 `summary.*`（大小写不敏感）：铜损 `p_cu_harmonic_total_w`（优先，谐波加权总铜损）> `p_cu_with_harmonics_w` > `p_cu_total_w` > `p_cu_w` > `pcu_w` > `p_cu`…；磁芯 `core_loss_w` > `p_core_w` > `pcore_w`…；过孔 `p_via_w` > `pvia_w` > `via_loss_w`…；其他 `p_other_w` > `other_loss_w`…。
  - 可选 `copper_loss_ref_temp_c` / `copper_temperature_c` / `t_ref_c` 等与 `p_other_node` / `other_target_node`。
  - 兼容 `analyze_losses` 返回体（`summary.p_cu_harmonic_total_w` / `summary.copper_temperature_c` / `summary.core_loss_w`）与 `design_theory.calculate_all` 返回体（`summary.p_cu_w` / `p_core_w` / `p_via_w` / `status`）。
  - 值必须有限且 ≥ 0；负值/NaN/Inf/布尔 → `ValueError`；无法识别任何字段 → `ValueError`。
- 热源节点分配（可用 `thermal.loss_nodes` 或 `options.loss_nodes` 覆盖，键 `p_cu_w/p_core_w/p_via_w/p_other_w` 及别名）：
  - `p_cu_w` → `winding`；
  - `p_core_w` → `core`；
  - `p_via_w` → `via`（若网络有 `via` 节点），否则 `pcb`；
  - `p_other_w` → `losses.other_node`（若显式）否则 `pcb`。
  - 显式覆盖指向网络中不存在的节点 → `ValueError`；默认目标节点不在网络中且功率 > 0 → `missing` 记 “thermal path for …”，不求解；功率 = 0 的热源无需路径。
  - 分配到 `ambient` → `ValueError`。
- 缺失铜损或磁芯损耗：记入 `missing`（`p_cu_w` / `p_core_w`）；若至少有一个可用非负热源且网络/环境完整，则用**已知**损耗求解（部分结果，`result.losses_complete=false`，`status="UNVERIFIED"`，`efficiency_hint.status="UNVERIFIED_PARTIAL"`）；若一个可用热源都没有 → `result=None`、`UNVERIFIED`。`p_via_w`/`p_other_w` 缺失不算必需缺失。
- `sources` 列表固定包含 4 项（`p_cu_w, p_core_w, p_via_w, p_other_w`），每项 `{name, power_w, base_power_w, node, status:"USED"|"MISSING", origin, coupling_adjusted}`。
- 效率提示：若显式给出 `output_power_w`（>0）则 `η_hint = P_out/(P_out + ΣP_available)`；损耗不完整时明确标为 `UNVERIFIED_PARTIAL`（偏乐观上界提示，不是有效效率）；缺 `output_power_w` 时为 `None`。

## 5. 电-热耦合迭代

- 启用方式：`options={"electrothermal": True}`、`iterate=True`、`mode="electrothermal"`、`coupling={...,"enabled":True}` 或直接调用 `iterate_electrothermal(project, options)`。`coupling={"enabled": False}` 且无其他启用标志时保持稳态直接求解。
- 铜电阻率模型（每次迭代在绕组节点平均温度处评估）：

  ```
  ρ(T) = ρ20 · [1 + α · (T − 20 °C)]
  ```

  `ρ20` 默认取仓库常量 `planarmag.core.constants.COPPER_RHO_20_OHM_M = 1.724e-8 Ω·m`，`α` 默认 `COPPER_ALPHA_20_PER_K = 3.93e-3 /K`（来源始终写入 `result.copper_resistivity_model`）；可用 `options/coupling/thermal/project.winding` 的显式 `rho20_ohm_m`/`copper_rho20_ohm_m` 与 `alpha_per_k`/`copper_alpha_per_k`/`temperature_coefficient_per_k` 覆盖（选项 > `project.thermal` > `project.winding`）。`α` 必须 > 0，ρ(T) 非正/溢出在迭代中判为评估失败。
- 铜损更新方法 `method`（`options.coupling.method` 或 `options.method`）：
  1. `"scale_copper"`（默认）：`P_cu(T) = P_cu_ref · ρ(T)/ρ(T_ref)`（简化 `R ∝ ρ(T)`；不改变 Dowell 的 `F_R`）。`T_ref` 优先级：`copper_loss_ref_temp_c`/`ref_temp_c`（options/coupling > loss_result summary 的 `copper_temperature_c` > `project.thermal.copper_loss_ref_temp_c`/`copper_temperature_c`）；全部缺失时显式 warning 并取 20.0 °C（ρ20 参考温度，不静默）。
  2. `"reanalyze_losses"`：每轮以 `operating.copper_temperature_c = T_winding` 只读重调 `loss_analyzer.analyze_losses(project, operating)` 取铜损（Dowell 层解析/回退随温度重算）；若返回无铜损/抛异常 → 该轮评估失败（`FAIL`），不伪造损耗；非 `VALID` 状态在结果中 warning。
- 磁芯损耗温度依赖：仅当显式给出 `core_loss_temperature_model`（`project.thermal` 或 options/coupling）时生效：

  ```json
  {"type": "linear" | "exponential", "t_ref_c": 100.0, "slope_per_k": 0.001, "source": "..."}
  ```

  `linear`: `P_core(T_core) = P_core_ref · (1 + slope·(T_core − t_ref_c))`；`exponential`: `· exp(slope·(T_core − t_ref_c))`。未给模型时磁芯损耗保持常数，并在耦合模式写 warning 且 `core_loss_temperature_dependence` 校验为 `WARN`；`source` 缺失时 warning。因子非正/非有限 → 该轮评估失败 `FAIL`。非耦合稳态不使用磁芯温度因子（`core_loss_treated_as="as_supplied_fixed"`）。
- 迭代算法（同步固定点 + 可选阻尼）：

  ```
  T_in^(0) = ambient（全部节点；可用 initial_winding_temp_c 覆盖 winding 初值）
  每轮 k = 1..max_iter:
    由 T_in^(k-1) 计算 P_cu^(k)（及 P_core^(k)），组装 P，求解 G θ = P 得 T_raw^(k)
    记录: T_in, T_raw(所有节点), p_cu, p_core, p_total, max_map_change_k=|T_raw-T_in|_max,
          delta_p_cu_w, delta_p_core_w, driving_node, converged, status
    map_change ≤ tol_temp_k 且 delta_p ≤ tol_loss_w → converged
    T_in^(k) = T_in^(k-1) + damping · (T_raw^(k) − T_in^(k-1))
  ```

  默认 `max_iter=50`、`tol_temp_k=0.01 K`、`tol_loss_w=1e-4 W`、`damping=1.0`（`0<damping≤1`），均可配置；`runaway_temp_c` 默认 1500 °C。
- 终止判据与状态（记录在 `result.termination_reason`、`result.converged`、`iterations[-1].status`）：
  - `"converged"`：达到容差 → `converged=True`，校验 `electrothermal_convergence=PASS`；
  - `"thermal_runaway_temperature_cap_exceeded"`：某轮最高节点温度超过 `runaway_temp_c` → `FAIL`，`converged=False`，`ok=False`；
  - `"diverging_iteration"`：驱动节点残差连续 4 轮同号且绝对值严格递增、末值 > 100·tol → `FAIL`；
  - `"oscillation_detected"`（驱动节点残差符号变化 ≥3 次）或 `"max_iter_reached"`：未收敛但未判发散 → `WARN`，`converged=False`，`ok=True`，`electrothermal_convergence=WARN`；
  - `"evaluation_failed: ..."`：某轮重调损耗/温度因子评估异常 → `FAIL`（若此前已有求解轮次，结果保留最后一轮迭代并标 `converged=False`；若首轮即失败则 `result=None`）。
  - 任何未收敛情形都在 `warnings` 中明确写 “FAILED / did not converge … last iterate … NOT a converged solution”；`hotspot.from_converged_iteration=False`。
- 迭代收敛后结果取最后一轮已求解温度与损耗；`sources[].power_w` 为最终耦合后损耗（`coupling_adjusted` 标明是否偏离基准值，`base_power_w` 保留原值）；`copper_resistivity_model`、`core_loss_temperature_model`、`coupling_tolerances`、`converged_iteration` 写入 `result`。

## 6. 瞬态（可选）

- 显式 `c_th_j_per_k` 全部/任一给出时可用；通过 `transient_step_response(project, options)`（必须提供 `t_s` 或 `time_s`，可选 `pulse_duration_s`、`transient_node`）或 `analyze_thermal(..., options={"transient": {"t_s": ..., "pulse_duration_s": ...}})`（或 `options.t_s`）调用。支持阶跃（t=0 起恒定功率）与矩形脉冲（0→t_on 开，t_on 后关，线性叠加），热源在瞬态期间保持常数（稳态/耦合后的功率）。
- 方法：
  1. **单节点/准静态约化一阶**（只有部分节点给 Cth，`len(unknown)==1` 或仅一个节点带 Cth）：其余节点按准静态（零热容）消元，驱动点等效热阻 `R_eq = 1/(G_NN − G_NR G_RR^{-1} G_RN)`，`τ = R_eq·C_N`，`P_eff = ΔT_ss,N / R_eq`；调用 `analytical.thermal_dynamic.step_response_temperature_rise_k` / `pulse_temperature_rise_k`：

     ```
     ΔT(t) = P_eff·R_eq·(1 − exp(−t/τ)) = ΔT_ss,N·(1 − exp(−t/τ))  （阶跃）
     脉冲：t≤t_on 同上；t>t_on 为 P_eff·R_eq·(1−e^(−t_on/τ))·e^(−(t−t_on)/τ)
     ```

     多节点但仅部分节点有 Cth 时写 warning（其余节点准静态），请求瞬态时该 warning 合入顶层 warnings（总状态 `WARN`）。
  2. **全节点 Cth 多节点矩阵指数**（未知节点均给 Cth 且节点数 >1）：对称化 `A = C^{-1/2} G C^{-1/2}`，`numpy.linalg.eigh` 得特征值 `λ_i>0`、特征向量 `V`，`θ_ss = G^{-1}P`：

     ```
     θ(t) = θ_ss − C^{-1/2} V diag(exp(−λ t)) V^T C^{1/2} θ_ss
     脉冲(t>t_on)：θ_step(t) − θ_step(t−t_on)
     ```

     时间常数 `τ_i = 1/λ_i`（`time_constants_s` 升序，`tau_s` 为最慢时间常数）。校验特征值全正有限、响应非负（数值容差内），`t=0` 响应为 0、长时趋近稳态。
- 无任何 `c_th_j_per_k`：稳态可正常 `VALID`，但 `transient.status="UNVERIFIED"`、`missing=["c_th_j_per_k"]`、`rise_k=None`；若显式请求瞬态（给 `t_s`），顶层 `missing` 增加 `c_th_j_per_k`、`status="UNVERIFIED"`，校验 `transient_response=UNVERIFIED`。`transient_step_response` 缺 `t_s`、负 `t_s`、`pulse_duration_s<=0`、脉冲无 `t_s`、NaN/Inf、`transient_node="ambient"` 或不在网络中 → `ValueError`；指定节点无 Cth → `UNVERIFIED` 并缺 `c_th_j_per_k[node]`。
- 瞬态块字段：`status, evaluated, method, node, t_s, pulse_duration_s, ambient_temp_c, steady_rise_k, steady_temperature_c, rise_k, temperature_c, node_rises_k, node_temperatures_c, tau_s, time_constants_s, r_eq_k_per_w, c_th_j_per_k, quasi_static_nodes, missing, warnings, limitations`。

## 7. 典型算例数值（本轮测试/实际运行）

| 算例 | 输入（全部显式） | 输出 |
|---|---|---|
| 单节点手算 | `R=5 K/W`, `P_cu=10 W`, `p_core=0`, `ambient=40 °C` | `ΔT=50 K`，`T_winding=90.0 °C`，能量残差 <1e-9 W，`VALID` |
| 两节点串联分压 | `winding-core R=2`, `core-ambient R=3`, `P_cu=10 W`, `p_core=0`, `ambient=25 °C` | `T_winding=75.0 °C`，`T_core=55.0 °C`，拓扑 `series_chain` |
| 星形/并联 | `star {winding:4, core:5}`, `P_cu=2, P_core=1`, `ambient=20 °C`；两条 10 K/W 并联 `P=4 W` | `T_winding=28.0 °C`, `T_core=25.0 °C`；并联等效 5 K/W → `40.0 °C` |
| 过孔阵列并联 | `d=0.3 mm, plating=25 µm, L=1.6 mm, k=400 W/mK, n=6`；额外并联 100 K/W | 单孔 `156.7064 K/W`；6 孔 `26.1177 K/W`；含 100 K/W 并联 `20.7090 K/W`；`winding→pcb` 经 via + `pcb→ambient 10 K/W`, `P_cu=5 W`, `ambient=40 °C` → `T_pcb=90.0 °C`, `T_winding=40+5·(20.7090+10)=193.545 °C` |
| 对流边界 + 界面 | `h=25 W/m²K`, `A=0.02 m²`, `R_interface=1.0 K/W`, `node=core`, `P_core=4 W`, `ambient=30 °C` | `R=1/(25·0.02)+1=3.0 K/W`；`T_core=42.0 °C` |
| 铜损温度迭代（scale_copper） | `R=5 K/W`, `P_cu=10 W @ T_ref=20 °C`, `p_core=0`, `ambient=40 °C`, `α=3.93e-3`（tol 1e-7 K / 1e-9 W） | 固定点 `T_w=107.118855 °C`（恒 ρ 时为 90 °C），`P_cu=13.423771 W`，16 轮收敛；`damping=0.5` 38 轮收敛同一固定点 |
| 重调 loss_analyzer（reanalyze_losses） | 4 层 `PSPS` 层解析铜损 + 显式 Steinmetz 磁芯 `1.0 W`，`R(winding-core)=1`, `R(core-ambient)=4`, `ambient=40 °C`, 参考 20 °C（tol 0.01 K / 1e-4 W） | `T_w=44.0169 °C`，`P_cu=0.003371 W`（>20 °C 时 0.003248 W），`P_core=1.0 W` 固定，2 轮收敛；状态 `WARN`（损耗源正弦假设告警） |
| 热失控反例 | `R=30 K/W`, `P_cu=10 W @20 °C`, `ambient=40 °C` → `R·P0·α=1.179>1` | 第 4 轮超过 1500 °C 上限 → `FAIL`, `converged=False`, `termination_reason="thermal_runaway_temperature_cap_exceeded"`，最后一轮 1725.17 °C 仍如实记录 |
| 瞬态一阶手算 | `R=5 K/W`, `Cth=2 J/K`, `P=10 W`, `ambient=40 °C`；`t=10 s` 阶跃；10 s 脉冲在 `t=15 s` | `τ=10 s`；阶跃 `ΔT=31.6060 K`（`T=71.6060 °C`）；脉冲 `ΔT=19.1700 K`（与 `thermal_dynamic` 逐位一致） |
| 多节点矩阵指数 | `R(winding-core)=2`, `R(core-ambient)=3`, `C_w=1, C_c=4 J/K`, `P=10 W`, `ambient=25 °C` | 稳态温升 `50/30 K`；`τ=[1.5538, 15.4462] s`；`t=1e-6 s` 时 `ΔT_w≈1e-5 K`；`t→大` 收敛到稳态 |
| 部分 Cth 约化 | 同上仅 `C_w=1 J/K` | `R_eq=5 K/W`, `τ=5 s`；`t=5 s` 阶跃 `ΔT_w=31.6060 K`；`core` 标 `quasi_static_nodes`，`WARN` |
| 示例工程 `V1-STUDIO-DEMO` | `cooling="natural"`, `rth_*_ambient_k_per_w: null` | `UNVERIFIED`；`missing` 含 `project.thermal.rth_core_ambient_k_per_w`、`project.thermal.rth_winding_ambient_k_per_w`、`p_core_w`；自动损耗源 `analyze_losses` 给出经典回退 `P_cu=0.131727 W`（`UNVERIFIED`），`result=None` |

## 8. 局限与明确不做的事

1. **1-D 集总热阻网络**：节点等温，不解析节点内部温度梯度；不含 3-D 热传导、扩散热阻/收缩热阻（spreading/constriction）、磁芯窗口/气隙局部热点、接触面压力/厚度分布、辐射（除非用户将其线性化并入显式 `Rth`）、CFD/自然对流关联式；**不是 3-D CFD/FEA 求解器**。
2. **非实验校准**：全部 `Rth/h/A/R_interface/k/Cth` 由调用方显式提供，其来源与不确定性由调用方负责；本模块未做任何实验标定或 FEA 对照，结果只代表所给集总网络。
3. **稳态线性常物性**：`G θ = P` 中热阻恒定，不随温度变化；单一固定 `ambient` 边界，不支持多个独立温度边界（可自定义节点但固定边界只识别 `ambient`）。
4. **冷却标签不赋默认值**：`natural`/`forced_air`/`liquid` 及 `flow` 仅为标签；不提供 `h` 经验值、不实现流量→`h` 关联式、不设“教学默认”；缺数值边界必为 `UNVERIFIED`。
5. **耦合简化**：铜损温度反馈采用线性 `ρ(T)` + `R∝ρ` 缩放或重调 Dowell 解析损耗；磁芯损耗只有显式因子模型才随温度变化，且未做磁芯热失控/居里温度/绝缘等级建模；未考虑热应力、焊点/绝缘老化与长期可靠性。
6. **瞬态简化**：一阶/线性集总热容模型，阶跃/矩形脉冲且损耗在瞬态期间不变（不包含损耗随温度瞬态反馈）；部分 `Cth` 时其余节点准静态为显式假设；`thermal_dynamic` 与矩阵指数均未做 3-D 扩散或非线性对流验证。
7. **求解环境**：只使用标准库、numpy 与仓库内 `analytical.thermal`/`analytical.thermal_dynamic`/`analytical.conductor`/`core.constants`；自动损耗读取为只读 `studio.loss_analyzer`/`studio.design_theory`；不调用 FEMM/Maxwell/AEDT/PLECS、RPC 或网络。硬件始终 `NOT_RELEASED`，任何热结果不得作为制造/上电/热签核依据。
