# Studio V1 多目标自动设计与优化引擎（`planarmag.studio.optimizer`）

> 研究用途 · 硬件 **NOT_RELEASED**。所有候选均为 L0/L1 解析/模块快速评估筛选结果，不是最终设计；每个候选都带 `high_fidelity_review_required: true`、`review_status: "HIGH_FIDELITY_REVIEW_REQUIRED"`、`released_for_design: false`，必须完成 FEMM / Maxwell / PLECS / 热 / 绝缘 / 实验复核。本模块不调用任何求解器、RPC、网络或子进程。

## 1. 稳定 API

```python
from planarmag.studio.optimizer import optimize_design, run_optimization

result = optimize_design(project: dict, options: dict | None = None) -> dict
# run_optimization 是 optimize_design 的别名
```

返回 JSON 安全字典（`json.dumps(..., allow_nan=False)` 可序列化，非有限数值一律转为 `null`），至少包含：

| 键 | 含义 |
|---|---|
| `ok` / `status` | 存在可行 Pareto 解时 `ok=True, status="PARETO_READY_RESEARCH_ONLY"`；无可行解时 `ok=False, status="NO_FEASIBLE_CANDIDATE"`、`selected=None` |
| `algorithm` / `algorithm_effective` | 请求算法与有效实现（如 `GA`→`nsga2`、`BAYES_FALLBACK_RANDOM_SEARCH`、`SURROGATE_ASSISTED_NSGA2_CONSTRAINED`） |
| `variables` / `bounds` | 活跃设计变量定义（类型、单位、上下界或离散集、默认值）及等价的 `bounds` 字典 |
| `objectives` | 全部目标目录（含未激活 / N/A 项及原因、方向、权重、质量标签、Pareto 范围） |
| `constraints` | 硬约束 / 信息性约束 / 优化器预算约束定义及状态 |
| `evaluations` | 实际评估器调用次数（唯一设计，缓存命中不重复计数）；另有 `evaluations_cached`、`evaluations_failed` |
| `pareto` | 可行且互不支配的候选列表（按偏好得分从优到劣排序） |
| `candidates` | 全部可行候选（去重目标向量代表 + 受支配可行点），按偏好排名 |
| `rejected` / `rejected_count` | 不可行候选（含违反约束 / 评估异常）记录；最多返回 60 条，计数完整 |
| `selected` | 偏好排序最优的可行 Pareto 候选；无可行解为 `None` |
| `ranking` | 前若干名排名摘要（rank、score、objectives、variables） |
| `history` | 每代 / 每批统计（评估次数、可行数、最小违反量、可行最优原始目标值等） |
| `files` | `output_dir` 给出时写出 `result.json`、`pareto.csv`、`pareto.png` 的绝对路径；否则为 `null` |
| `warnings` / `assumptions` / `limitations` | 显式警告、假设与局限 |
| `high_fidelity_review_required` / `review_status` / `review_requirements` | 固定 `True` / `"HIGH_FIDELITY_REVIEW_REQUIRED"` / 复核清单 |
| `hardware` / `not_for_fabrication` / `released_for_design` | 固定 `"NOT_RELEASED"` / `True` / `False` |
| `evaluator` / `provenance` / `baseline` | 评估器版本与模块来源、候选评估来源计数、模块可用性、基准设计对照 |

**输入拒绝**：`project`/`options` 非字典、缺少 `core`/`winding`、未知算法/变量/目标、边界非法（`lower >= upper`）、空离散集、默认值不在离散集、固定值越界或不在离散集、连续/离散变量类型非法、`sweep_variables` 不是 1–2 个、枚举/扫描网格超过 `max_evaluations`、请求不可用目标（如无成本系数却请求 `cost`）、权重为负或全零、未知权重键、重复目标、`population < 2`、`max_evaluations < population` 等一律抛出 `ValueError`。

**单候选失败隔离**：单次评估异常不会中断运行；该候选被记录为不可行（`evaluation_status="FAILED"`、`violation=1e6`、`rejected` 中带错误信息），算法继续。全部候选失败/不可行时返回结构化的 `NO_FEASIBLE_CANDIDATE` 结果，不崩溃。

## 2. `options` 配置

| 键 | 默认 | 说明 |
|---|---|---|
| `algorithm` | `"nsga2"` | `enumerate`、`sweep`、`ga`（= `nsga2`）、`nsga2`、`bayes`、`surrogate` |
| `evaluator` | `"auto"` | `auto`/`studio`：优先调用 Studio 模块，缺失/异常逐项回退内联 L0；`fast_l0`：强制内联 L0 快速评估器 |
| `variables` | 自动 | 字典/列表显式定义活跃变量（给出则**替换**自动活跃集合）：`{"name": {"values": [...]}}`、`{"name": {"lower":..,"upper":..,"type":"continuous"|"integer"}}`，可带 `default`、`unit`、`description` |
| `fixed` | `{}` | 固定变量值（支持全部受支持变量，包括未激活变量）；固定的变量不参与搜索、也不被修复 |
| `exclude` | — | 从自动变量集中移除的变量名列表 |
| `include_layer_sequence` / `include_via_type` | `false` | 自动变量集是否加入层序 / 过孔类型（盲/埋孔）变量 |
| `population` / `generations` | 项目 `optimization.*` 或 24 / 10 | NSGA-II / surrogate 参数 |
| `seed` | 项目 `optimization.seed` 或 `20261230` | 所有随机算子与采样均使用该种子；同种子同配置可复现 |
| `max_evaluations` | NSGA-II/surrogate 500；bayes 40；enumerate/sweep 5000 | 预算上限；达到后停止并记 `truncated=True`；网格超过预算直接拒绝 |
| `enumerate_points` | 7（或按变量名映射） | `enumerate` 中连续变量的等距网格点数（含端点） |
| `sweep_variables` / `sweep_points` | 首个变量 / 7 | `sweep` 的 1–2 个扫描变量及各变量点数（标量或按变量名映射） |
| `objectives` | 自动 | 目标列表（字符串或 `{"name","direction":"minimize"|"maximize","weight"}`）；显式请求不可用目标会报错 |
| `objective_weights` | — | 对活跃目标按名称覆盖权重（非负、和 > 0）；**仅用于 Pareto 内偏好排序** |
| `turns_ratio_target` / `turns_ratio_rel_tol` | `Vin/Vout`（或项目约束）/ 0.01 | 匝比目标与相对容差 |
| `target_lm_h` / `lm_rel_tol` | 项目/选项 / 0.10 | 励磁电感目标与相对容差；未提供则 `lm_target` 约束 N/A |
| `window_fill_factor` | 0.8 | 方窗假设下箔宽 fill 系数；`<= 0` 关闭窗口适配约束与修复 |
| `layer_sequences` | — | `layers` 变量取整数层数时到层序字符串的映射（如 `{"4": "SPPS"}`） |
| `core_loss_allow_extrapolation` / `core_loss_record_id` | `False` / — | 显式允许 `loss_analyzer` 的 Steinmetz 域外推及指定材料记录（如 `ferroxcube_3c95_row18`）；启用后结果标 `COMPUTED_WITH_EXTRAPOLATION` / `UNVERIFIED` |
| `cost_model` | 项目 `cost_model`/`cost`/`optimization.cost_model` | 显式成本系数（见 §5） |
| `bayes_initial` / `surrogate_k` | 自动 / 5 | 贝叶斯初始样本数 / kNN 代理近邻数 |
| `output_dir` | `None` | 给出时写 `result.json`、`pareto.csv`、`pareto.png`（matplotlib Agg，无网络/字体下载） |

## 3. 算法

- **非支配排序 / 拥挤距离 / 约束支配**（公开函数，可独立测试）：
  - `dominates(a,b,maximize)`、`pareto_front_indices`、`fast_non_dominated_sort`、`crowding_distance`、`hypervolume_2d`；
  - `constraint_dominates` 实现 Deb 可行性规则：可行支配不可行；都不可行时违反量小者优先（相等时按目标 Pareto）；都可行时按 Pareto；`constrained_fronts` 为带约束的快速非支配排序。
  - 违反量 = 各硬约束归一化违反量之和（相对超限比例；计数类约束为失败个数）。
- **`nsga2` / `ga`**：实数编码混合整数 NSGA-II（基因 `[0,1]^n` 解码为连续/整数/离散/类别值）；SBX 交叉（`eta_c=15`，概率 0.9）+ 多项式变异（`eta_m=20`，概率 `1/n`，可覆盖）；二元锦标赛按（约束排名、拥挤距离、违反量）；父代+子代合并后按约束非支配排序与拥挤距离截断；外部评估缓存（修复后相同设计只评估一次）；基线设计为首个初始个体。通用函数 `nsga2_optimize(fitness_fn, n_genes, ...)` 在同一引擎上对任意目标函数（如 ZDT1）运行。
- **`enumerate`**：对活跃变量做笛卡尔积（离散/类别取给定值，连续按 `enumerate_points` 等距量化）；`evaluations == grid_size`（除非修复后重复设计被缓存合并）；`grid_size > max_evaluations` 拒绝。
- **`sweep`**：1–2 个变量扫描，其余活跃变量固定在默认值（或 `options.fixed`）；支持 `gap_m` 等未自动激活变量按需构造默认范围；网格数精确等于各轴长度乘积。
- **`bayes`**：多目标 ParEGO 风格 GP + 期望改进（EI）：每次迭代随机 Dirichlet 权重 + 增广 Tchebycheff 标量化（在 min-max 归一化目标上）并叠加违反量罚项作为 GP 目标；`sklearn` 的 `GaussianProcessRegressor`（Matern ν=2.5 + WhiteKernel，`normalize_y=True`）拟合；候选池 = 全局随机 + 当前优解局部扰动；按 EI 选点。`sklearn` 缺失或 GP 拟合失败时自动回退为同种子随机/局部搜索，记录 `algorithm_effective="BAYES_FALLBACK_RANDOM_SEARCH"` 与警告。通用函数 `bayesian_optimize(fitness_fn, n_genes, ...)` 提供单目标 GP+EI 与同样回退。有限离散空间下按最大轮数显式终止，不会死循环。
- **`surrogate`**：代理辅助 NSGA-II。每代生成 `2 × population` 子代候选，用已评估档案的距离加权 kNN 代理（默认 k=5，预测目标向量与保守违反量）做约束非支配排序+拥挤距离预选，仅将 `population` 个候选交给真实评估器；`result["surrogate"]` 记录类型与说明。最终目标值全部来自真实评估器，不是代理预测。
- **评估预算**：`max_evaluations` 限制真实评估器调用次数；NSGA-II 在子代评估中途达到预算时保留已评估子代、`truncated=True` 并写警告。`history` 记录每代 `evaluations`（累计唯一评估数）、可行个体数、rank-1 可行数、最小违反量、可行个体最小原始目标值。

## 4. 设计变量

`options.variables` 可显式定义任意子集；未指定的变量保持项目基准值（或 `fixed`）。自动活跃集合从项目推导：

| 变量 | 自动默认 | 类型 | 说明 / 合法性与修复 |
|---|---|---|---|
| `core_scale` | `[0.5, 1.3]`，默认 1.0 | 连续 | 参数化几何相似缩放 `s`：`Ae, Aw ∝ s²`、`Le, MLT ∝ s`、`Ve ∝ s³`（显式教学假设，非厂商磁芯数据） |
| `ae_m2` | 支持（与 `core_scale` 互斥） | 连续/离散 | 映射为 `s = sqrt(Ae/Ae0)` 并执行同一套几何相似缩放 |
| `gap_m` | 仅在提供 `target_lm_h` 时激活；否则固定在 `project.core.gap_m` | 连续 | 影响 `Lm`；L0 Dowell 不含经验证的气隙边缘损耗模型，无目标 Lm 时不参与搜索/约束 |
| `primary_turns` / `secondary_turns` | 默认集合如 `[2,4,8]` × `[1,2]`（含基准匝数及满足名义匝比的组合） | 整数离散 | 修复：`primary_turns ← round(target_ratio × secondary_turns)`（若在允许集合内），否则 `turns_ratio` 约束失败；修改匝数/层序时重建 `windings.turns_per_layer` 并移除旧显式层电流 |
| `foil_thickness_m` | `[35,50,70,105,140] µm ∪ 基准值` | 离散 | 直接作用于铜箔厚度 |
| `foil_width_m` | `[max(2×pitch,0.5mm), window_fill×sqrt(Aw0)×s_max]`（含基准值） | 连续 | 修复：超过 `window_fill×sqrt(Aw0)×s` 时夹紧到上限（记录 `repairs`），仍超限则 `foil_fits_window` 失败 |
| `layer_sequence`（别名 `layers`） | 仅 `include_layer_sequence=True` 或显式提供时激活 | 类别 | 合法字符仅 `P/S`；默认几何不变时层数=长度；`layers` 整数值需要 `options.layer_sequences` 映射 |
| `via_count` | `[6,8,10,12,16,18,20,24,30,36] ∪ 基准值` | 整数离散 | 过孔并联数 |
| `via_type` | 仅 `include_via_type=True` 或显式提供时激活 | 类别 | 默认固定项目过孔类型；可选 `blind`/`buried` 会被 `via_geometry` 层跨度检查拦截（项目层跨度 `1-4` 不合法） |
| `via_finished_diameter_m` | `[0.2,0.3,0.4] mm ∪ 基准值` | 离散 | 0.4 mm 在 1 mm 间距教学 DRC 下 `via_drc` 失败 |
| `secondary_termination` | `termination_designer` 副边方案列表（`C1,C2,C3,C3B`） | 类别 | 以所选方案 `checks` 的 FAIL 数作为 `secondary_termination_checks` 硬约束；原边换层 `C4` 为项目固定架构，不是决策变量 |

固定信息写入 `result["fixed"]`，包含固定原因（例如未提供 `target_lm_h` 时固定 `gap_m`、L0 经典 Dowell 不区分层序默认固定 `layer_sequence`、默认固定 `via_type`）。评估前修复记录在候选 `repairs` 中并附原因。

## 5. 目标

目标目录（`result["objectives"]` 列出全部条目；未激活项带 `status` 与 `reason`）：

| 目标 | 方向 | 单位 | 来源 / 可用条件 |
|---|---|---|---|
| `total_loss_w` | min | W | `conduction_loss_w + core_loss_w`；仅当磁芯损耗可用时可用 |
| `conduction_loss_w` | min | W | 绕组铜损 + 过孔损耗 + 可用端接损耗（DC）；`total_loss_w` 不可用时作为默认首要损耗目标 |
| `winding_copper_loss_w` | min | W | `loss_analyzer.summary.p_cu_w`（或内联 Dowell） |
| `core_loss_w` | min | W | `loss_analyzer.core.p_core_w`；材料数据域内可计算，或显式 `core_loss_allow_extrapolation=True`（标 `COMPUTED_WITH_EXTRAPOLATION` / `UNVERIFIED`）；否则 N/A |
| `volume_m3` | min | m³ | 参数化磁芯有效体积 `Ve0×s³`（仅磁芯体积，不含铜/PCB/过孔；显式假设） |
| `via_effective_area_mm2` | min | mm² | `via_designer` 候选 `effective_area_mm2`；内联 L0 无此模型→ N/A |
| `cost` | min（可改） | 币种 | 仅当项目/选项提供显式成本系数：`base_cost + core_cost_per_m3×Ve + copper_cost_per_m3×(绕组铜体积+过孔孔壁铜体积) + via_cost_each×N_via + termination_cost_fixed + secondary_termination_cost_by_scheme[scheme]`；支持 `copper_cost_per_kg` 仅当同时给出 `copper_density_kg_per_m3`。无系数→ N/A（不编造） |
| `temperature_rise_k` | min | K | 仅当项目 `thermal` 提供显式数值 Rth/边界且 `thermal_coupled` 求解出绕组节点时可用（L0 一维集总，继承损耗 UNVERIFIED 警告）；缺热阻→ N/A、不纳入 |

**自动激活规则**：首要损耗目标（`total_loss_w` 可用则用之，否则 `conduction_loss_w`，再退 `winding_copper_loss_w`/`core_loss_w`）+ `volume_m3`（可用时）+ `via_effective_area_mm2`（可用时）+ `cost`（可用时）+ `temperature_rise_k`（可用时）；等权。可用 `options.objectives` 显式指定任意子集/方向/权重；`objective_weights` 只覆盖活跃目标权重。**Pareto 非支配性只由目标向量与方向决定**；权重和 min-max 归一化仅用于在 Pareto 集内计算 `score` 并选出 `selected`（归一化在 Pareto 范围上做，受支配候选在相同范围上评分后排在 Pareto 之后）。Pareto 列表与 `pareto.csv` 按排名从优到劣输出。

## 6. 约束

`result["constraints"]` 列出定义；每个候选 `constraints` 列出逐项结果 `{name,status,value,limit,unit,violation,normalized_violation,detail,source}`。状态：`PASS` / `FAIL` / `N/A` / `UNVERIFIED`。只有 `FAIL` 计入 `violation`；`N/A` 与 `UNVERIFIED` 不计入且带原因。

| 硬约束 | 判据 | 说明 |
|---|---|---|
| `bmax_t` | `B_pk ≤ constraints.bmax_t` | `B_pk = V_pri,pk/(4 f N_p A_e)`（design_theory / 内联同一公式） |
| `foil_current_density` | `max(J_p, J_s) ≤ j_max_a_mm2` | `J = I_rms/(w_f t_f parallel)` |
| `via_current_density` | `J_via,mean ≤ j_limit` | `J=(I_via/N)/A_barrel`；限值来自项目/`via_designer`，不是通用标准 |
| `via_geometry` | 层跨度/类型合法 | `via_designer` `layer_span` / 拒绝原因；内联 L0 仅区分通孔 vs 非通孔（不支持非通孔） |
| `via_drc` | 教学间距 DRC `PASS` | 仅 `via_designer` 可用时启用；内联 L0 为 `UNVERIFIED`（不计违反） |
| `turns_ratio` | `|Np/Ns − target|/target ≤ rel_tol` | 优先由修复满足；无法修复则违反 |
| `lm_target` | `|Lm − target_lm_h|/target ≤ lm_rel_tol` | 仅在提供 `target_lm_h` 时启用；否则 N/A |
| `secondary_termination_checks` | 所选副边方案 FAIL 检查数 = 0 | 如 C1/C3/C3B 的 `j_limit` 失败、C2 在窄箔/薄箔下 `j_limit` 失败 |
| `winding_design_checks` | `winding_designer` FAIL 检查数 = 0 | 回退时用内联整数匝/层序一致性检查 |
| `foil_fits_window` | `w ≤ window_fill×sqrt(Aw0)×s` | 方窗显式假设；超出先修复夹紧，固定值不修复直接违反 |
| `thermal_limit` | `ambient + ΔT ≤ max_temp_c` | 仅在显式热阻/热边界且热模块求解成功时启用；否则 N/A |
| `pcb_footprint` / `pcb_height` | 由 `core.width_m/depth_m/footprint_m2/height_m` 按 `s` 缩放后与 `max_footprint_m`/`max_height_m` 比较 | 项目未给出磁芯外形尺寸时标 `UNVERIFIED`，**不编造**外形；示例项目因此不纳入这两项 |

信息性（不产生违反）：`leakage_inductance`（`UNVERIFIED`，无验证漏感模型，不硬约束假值）、`insulation_validation`（`UNVERIFIED`）、`manufacturing_dfm`（`UNVERIFIED`）。优化器约束：`max_evaluations`（`ENFORCED`，记录上限与实际用量）。

**可行性**：`violation ≤ 1e-9` 且评估未失败且所有活跃目标均有数值。不可行候选只出现在 `rejected`（带违反约束/错误），不进入 `pareto`、`candidates` 或 `selected`。**原边换层端接 C4 继承警告**：`termination_designer` 对固定架构 C4 报 `C4.j_limit` FAIL（单通孔载流 85 A/mm²）；它不属于决策变量，不计入优化硬约束，但会写入 `selected.inherited_warnings`、`result["inherited_baseline_warnings"]` 与 `warnings`，表明所有候选都继承该未闭合问题，必须高精度复核/重新设计端接。

## 7. 评估器与快速近似局限

评估流程（`options.evaluator="auto"`，默认）：

| 物理量 | 优先来源 | 失败/缺失回退 |
|---|---|---|
| `B_pk`、`turns_ratio`、`Lm`、铜箔 `J`、`gap_required_m` | `design_theory.calculate_all` | 内联 L0（公式逐项一致） |
| 绕组检查（层序/整数匝/连接/MMF） | `winding_designer.design_winding` | 内联整数匝/层序一致性检查 |
| 过孔 R / 损耗 / 电流密度 / 有效面积 / DRC | `via_designer.design_vias`（`search=False, current_a=副边 RMS`） | 内联圆柱孔壁公式（同 `via_designer` R/P/J/铜体积；无 DRC、无有效面积） |
| 端接 DC 损耗 / 面积 / 检查 | `termination_designer.design_terminations` | N/A（端接损耗不进入 conduction 并注明） |
| 绕组铜损（Dowell）/ 磁芯损耗 | `loss_analyzer.analyze_losses`（传入 `B_pk`；仅显式选项允许外推） | 内联经典 Dowell `P_cu = P_dc×F_R`；磁芯仅显式 SI Steinmetz `k f^α B^β Ve` |
| 温升 | `thermal_coupled.analyze_thermal`（仅当显式 Rth/边界存在且损耗结果可用） | N/A（不编造 Rth/温升） |
| 成本 / 体积 | 显式成本系数 / `Ve0×s³` | N/A |

候选/结果评估器标签：`STUDIO_MODULES_V1`（全部关键量来自 Studio 模块）、`STUDIO_MODULES_WITH_L0_FALLBACK`（部分回退）、`L0_FAST_EVALUATOR_V1`（强制或模块全部缺失）。`result["evaluator"]` 记录模块可用性、导入错误、逐候选评估器计数、指标来源计数。内联 L0 与 `design_theory`/`via_designer` 在示例项目的 `B_pk`、`Lm`、铜箔 `J`、`P_cu,dc`、经典 `F_R`、`P_cu`、过孔单孔电阻/损耗/电流密度/孔壁铜体积上逐项一致（测试相对误差 < 1e-12）。

**快速近似局限（不得当作高精度结论）**：
- Dowell 1-D 无限宽箔、正弦稳态（默认无谐波）、不含有限宽边缘、端部、气隙边缘场、3-D 电流拥挤与相位差；示例 geometry 因多匝/层解析契约不满足走经典块 Dowell 回退（`classical_fallback`）。
- 磁芯损耗为 Steinmetz 经验模型；示例项目 3C95 在 200 kHz/100 °C 无声明域内 `b_max_t` 覆盖，只有显式开启外推才可计算，且 `loss_analyzer` 标 `COMPUTED_WITH_EXTRAPOLATION`（`UNVERIFIED`），不代表已验证设计值。
- 端接仅含 1-D DC 铜损（副边方案 `p_dc_w` + 固定原边 C4 两倍换层孔损），不含 AC/3-D/焊料/接触电阻；C4 单孔 J 超限未闭合。
- 温升仅在显式数值 Rth 时为一维集总 L0；默认示例热参数为 `null`，温升/温度约束保持 N/A。
- 几何缩放、方窗、`MLT ∝ s`、成本模型与体积模型均为显式假设；未提供成本系数/磁芯外形尺寸/漏感模型/绝缘数据时保持 N/A 或 UNVERIFIED，不伪造。
- 漏感、寄生电容、绝缘/耐压/爬电/局放、板厂 DFM/盲埋孔可靠性均未建模。
- 优化是有限预算内的启发式搜索，不保证全局最优；Pareto 为近似前沿。

## 8. 高精度复核要求

每个候选的 `review_requirements` 固定包含：
1. FEMM 2-D AC 涡流/邻近损耗与气隙边缘场复核（有限宽、端部、层序）；
2. Maxwell 3-D 完整绕组+过孔+端接 AC 损耗、电流拥挤与端子功率平衡复核；
3. PLECS/电路仿真实际 LLC 拓扑波形、谐振电流、谐波与开关损耗复核；
4. 热复核：显式热阻/热网络或 CFD/温升实验（Rth、热点、环境与绝缘等级）；
5. 磁芯损耗复核：厂商损耗数据/实测（尤其 Steinmetz 域外推结果）；
6. PCB DFM/绝缘/耐压/爬电/局放与板厂工艺确认（含原边换层端接通孔载流）。

`hardware` 始终为 `"NOT_RELEASED"`；`high_fidelity_review_required` 始终为 `True` 且逐候选重复声明；AI/解析/L0 快速评估不得作为最终设计结论。

## 9. 实际示例运行（`projects/V1-STUDIO-DEMO/project.json`）

命令：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -B artifacts/v1_studio/optimization/run_demo.py
```

配置：`algorithm="nsga2"`、`evaluator="auto"`、`population=18`、`generations=10`、`seed=20261230`、`max_evaluations=200`、`core_loss_allow_extrapolation=True`、`core_loss_record_id="ferroxcube_3c95_row18"`、`objective_weights={total_loss_w:0.5, volume_m3:0.25, via_effective_area_mm2:0.25}`。

实测结果（2026-12-30，产物位于 `artifacts/v1_studio/optimization/`）：

| 项 | 值 |
|---|---|
| 状态 | `ok=True`, `PARETO_READY_RESEARCH_ONLY`, `NSGA2_CONSTRAINED_MIXED_INTEGER` |
| 唯一评估次数 / 缓存命中 / 失败 | 156 / 43 / 0（预算 200 内；实际尝试 199 次，含基准缓存命中） |
| 非支配 Pareto 解数 | **22** |
| 可行唯一候选 / 不可行候选 | 89 / 67 |
| 耗时 | 结果内 `elapsed_s=4.595 s`；脚本墙钟 5.14 s（测试环境 4.6–5.6 s） |
| 活跃目标 | `total_loss_w`（权重 0.5，`UNVERIFIED_STEINMETZ_EXTRAPOLATION`）、`volume_m3`（0.25）、`via_effective_area_mm2`（0.25）；`cost`/`temperature_rise_k` 为 N/A |
| 最佳候选 `E0141`（rank 1，score 0.0427） | `core_scale=0.7907`、`primary_turns=8`、`secondary_turns=2`、`foil_thickness_m=105 µm`、`foil_width_m=6.326 mm`（窗口上限修复）、`via_count=24`、`via_diameter=0.2 mm`、`secondary_termination=C2` |
| 最佳候选目标值 | 总损耗 **0.7468 W** = 铜导体 0.2023 W（绕组 0.1745 + 过孔 0.00594 + 端接 0.02191，其中副边 0.00721 + 原边 C4 0.01470）+ 磁芯 0.5444 W（**Steinmetz 外推，UNVERIFIED**）；磁芯体积 **4.746e-6 m³（4.746 cm³）**；过孔有效面积 **21.09 mm²** |
| 最佳候选约束 | `bmax=0.0923 T ≤ 0.30` PASS；铜箔 `J_max=6.27 A/mm² ≤ 20` PASS；过孔 `J=19.65 A/mm² ≤ 20` PASS；`turns_ratio=4.0` PASS；`via_geometry`/`via_drc`/`secondary_termination_checks`/`winding_design_checks`/`foil_fits_window` PASS；`lm_target`/`thermal_limit` N/A；`pcb_footprint`/`pcb_height` UNVERIFIED（项目未给磁芯外形）；违反量 0 |
| 最高损耗-最小体积端 Pareto 点 | 如 `core_scale≈0.70, 8:2` 体积 ≈2.1 cm³ 但总损耗可达 5 W 量级（外推磁芯损耗在小磁芯/高 B 下急剧上升） |
| 基准设计对照 | 基准 `via_count=6` 过孔 J=54.4 A/mm² > 20 → 不可行（`via_current_density`），说明优化器确实通过约束支配找到可行区 |
| 警告 | 磁芯损耗外推 UNVERIFIED；固定原边端接 C4 `C4.j_limit` FAIL（继承警告，需复核）；`cost`/`temperature_rise_k` N/A（显式原因） |
| 产物 | `pareto.csv`（22 行 + 表头，40 列）、`result.json`、`pareto.png`（2D 投影 + 3D 散点 + 归一化平行坐标）、`run_log.txt`、`run_demo.py` |

产物哈希（见 `artifacts/v1_studio/optimization/run_log.txt`）：`result.json` 1,183,679 B / SHA-256 `5815927d1d611b549c46f4db88551831fc6f6e534a3c7350d659c118061fbdb6`；`pareto.csv` 26,077 B / `99e75f4a8925889ee3d088cae8fcb774c8a2f827ae8aaafb562de4a38e5d5b5b`；`pareto.png` 366,721 B / `3498cc8bc1cf4661275650640b56e6cc3cb7be5e8138ac23b0a0f94de0135ecf`。核心外推结果、原边端接 C4 载流问题与任何被选候选都必须经 §8 高精度复核；示例项目为教学示例，不可作为最终设计或硬件放行依据。

## 10. 测试

`python -B tests/test_studio_optimizer.py -v`（日志：`artifacts/v1_studio/optimization/test_log.txt`）：**47 tests, OK**（约 13 s）。覆盖：
- 非支配排序/约束支配/拥挤距离/2-D 超体积手算；ZDT1 收敛（max err < 0.05、mean err < 0.02）与 Pareto 互不支配；种子可复现；预算截断；最大化方向与权重仅影响偏好排序；
- 约束支配/修复反例：匝比修复成功与不可修复拒绝、宽度窗口夹紧修复、固定超限宽度违反、Bmax/铜箔 J/过孔 J/端接检查/PCB 尺寸/温升/Lm 约束；
- 枚举/扫描网格数（1-D、2-D、连续量化、超预算拒绝）；基线/模块缺失回退 `L0_FAST_EVALUATOR_V1`；单候选异常隔离与全失败结构化返回；
- 贝叶斯：通用 GP+EI 改进与种子复现、sklearn 缺失回退、域内 ParEGO 复现与回退；`surrogate` 代理预选 NSGA-II；
- 内联 L0 与 `design_theory`/`via_designer`/手算一致；成本/热/磁芯外推/N/A 语义；无求解器/RPC/网络（AST 静态检查 + socket 运行时替身）；demo 实际 NSGA-II 运行、产物 CSV/JSON/PNG 与完整性；`hardware="NOT_RELEASED"`、`high_fidelity_review_required=True`、JSON `allow_nan=False` 与 CSV 无 NaN。
