# Studio V1 过孔设计与优化引擎（`via_designer.py`）

状态：研究用途（L0 解析筛选 + 几何启发式排序） · 硬件始终 **NOT_RELEASED** · 不调用求解器 / RPC / 网络 / EDA。
实现：`src/planarmag/studio/via_designer.py`；测试：`tests/test_studio_via_designer.py`。
复用（只读导入，不重复框架）：`planarmag.analytical.conductor`（`via_barrel_area`、`via_dc_resistance`、`copper_resistivity`、`skin_depth`、`parallel_via_loss`）、`planarmag.geometry.via_array`（`ViaSpec`、`array_bounding_box`、`check_via_layout`）、`planarmag.optimization.via_optimizer`（`TEACHING_GEOMETRY_RULES`、`pareto_indices`）、`planarmag.optimization.sharing_budget`（`sharing_factor`）、`planarmag.core.constants`。

## 1. 层级与范围（DC / AC / 2D / 3D 严格区分）

| 项目 | 本模块行为 | 层级 / 可信度 |
|---|---|---|
| 单孔直流电阻 `R_dc` | 直圆柱孔壁 `rho(T)·L/(π·t·(d+t))` | L0 解析，可手算复核 |
| 温度修正 | `rho(T)=rho20·[1+α·(T−20)]`，线性模型 | L0，约 0–200 °C 工程范围；非热仿真 |
| 孔组等效电阻 / 损耗 | 串并联拓扑 + 显式 or 理想 `S` | L0 解析 + 显式假设；无均流数据时 `S=1` 仅下界，`UNVERIFIED` |
| 孔壁交流附加损耗 | 孔壁单侧平板趋肤近似 `F_skin(u)`；邻近仅当调用方给 `proximity_factor` | L0 近似（`WARN`）；**不把 DC 电阻当 AC 电阻** |
| 铜箔扩散损耗 | 可选轴对称径向焊盘扩散估算，默认不计入 | L0 近似；缺铜箔厚度 → `UNVERIFIED` |
| 有效占板面积 / 几何 DRC | 阵列包围盒 + 教学间距规则或显式约束 | 几何计算 + 教学规则（非板厂 DFM） |
| 2-D / 3-D 场求解 | **不执行**；FEMM/AEDT 仅只读引用摘要 | 已有证据 L2/L3，跨尺度不可直接通用 |
| 工艺 / 实测 | 盲/埋孔工艺未知；不产生实测数据 | `UNVERIFIED` / 无 L4 |

> **研究用途 · 硬件 NOT_RELEASED。** 所有候选仅用于早期量级筛选与趋势比较；硬件放行需独立电磁/热/工艺评审与低能量实测。

## 2. 稳定 API

```python
from planarmag.studio.via_designer import design_vias, optimize_vias

result = design_vias(project: dict, options: dict | None = None) -> dict
optimize_vias is design_vias  # 别名（同一 callable）
```

返回顶层键：

```
{schema_version, kind, model_version, ok, status, hardware, hardware_status,
 candidates, selected, pareto_front_ids, pareto_front_count, checks, warnings,
 assumptions, existing_evidence, inputs, baseline, direct_copper, layer_transition,
 search, sharing_sensitivity, statement, per_via_current_statement, formulas,
 limitations, provenance}
```

- `hardware` / `hardware_status` 恒为 `"NOT_RELEASED"`。
- `ok=True` 表示输入有效且计算完成（包括 `NO_FEASIBLE_CANDIDATE` 与 `PARTIAL`）；输入非法/缺必填为 `ok=False`。
- `status`：`OK`（很少见，无警告） / `OK_WITH_WARNINGS` / `PARTIAL`（存在关键 `UNVERIFIED`：均流、J、AC、长度、工艺） / `NO_FEASIBLE_CANDIDATE` / `INVALID_INPUT` / `MISSING_INPUT`。
- `checks` 为 `[{id, name, status: PASS|WARN|FAIL|UNVERIFIED, detail, ...}]`；关键检查 id：`current_sharing`、`current_density_limit`、`ac_loss`、`baseline_length`、`manufacturing_process`。
- 纯 JSON 可序列化（`json.dumps(..., allow_nan=False)` 通过；非有限数清洗为 `None`）。
- 每个候选都带 `sharing`、`current_density`、`ac`、`spreading`、`local_crowding_risk`、`objectives`、`score_breakdown`、`checks`、`rejection_reasons`、`unverified_checks`。

### 2.1 项目默认值（`project.vias`，无默认则报错/UNVERIFIED）

从 `projects/V1-STUDIO-DEMO/project.json` 可读取：`count=6`、`type="plated_through_hole"→through`、`finished_diameter_m=0.30 mm`、`plating_m=25 µm`、`length_m=1.6 mm`、`sigma_s_m=58 MS/m`、`pitch_m=1.0 mm`、`arrangement="rectangular"→rect`、`layers="1-4"`、`location_preference="near_core_leg"`、`allow_direct_copper=true`；层数取 `project.winding.layers=4`，频率取 `project.frequency_hz=200 kHz`，J 限制取 `project.constraints.j_max_a_mm2=20 A/mm²`，温度无绕组值时按 `project.max_temp_c=100 °C`（显式警告，非热预测），铜箔厚度取 `project.winding.foil_thickness_m=70 µm`（仅用于可选扩散估算）。

字段与别名（均支持显式覆盖，`options.vias` 或 `options.*` 顶层均可）：

- 类型 `type/via_type/kind`：`through`（含 `plated_through_hole`/`pth`）、`blind`、`buried`；未知类型报错。
- 几何：`count`、`finished_diameter_m`（或由 `drill_diameter_m − 2·plating_m` 推导并警告）、`drill_diameter_m`（须 > 成品孔径）、`plating_m`、`pad_diameter_m`、`antipad_diameter_m`、`pitch_m / pitch_x_m / pitch_y_m`、`layers`（`"1-4"`、`"2-3"`、列表等）、`board_thickness_m` 或 `length_m`（作板厚）、`span_length_m`（盲/埋显式跨层长度）、`stackup.layer_z_m`（显式层 z 坐标，决定真实跨层长度）。
- 电气/材料：`current_rms_a/current_a`（或由 `current_dc_a` + `current_harmonics_a` 合成 RMS）、`current_phase_deg`、`frequency_hz`、`sigma_s_m`（20 °C 电导率；`rho20_ohm_m` 亦可）、`alpha_per_k`（默认仓库铜常数 0.00393/K）、`temperature_c`、`sharing_factor`、`via_currents_a`、`role/purpose/use`（`primary_layer_transition`/`secondary_busbar` 及中文别名）、`via_topology`（`parallel`/`series`）、`series_groups`、`parallel_branches`。
- 约束/规则：`j_max_a_mm2`（或 `j_max_a_per_m2`）、`min_finished_diameter_m`、`max_area_m2`、`min_hole_to_hole_m`、`min_pad_to_pad_m`、`min_antipad_web_m`、`max_vias`（默认教学 48）。
- 直连/选项：`allow_direct_copper`、`same_net`、`path_allowed`、`same_layer_connection`、`proximity_factor`、`include_spreading`、`foil_thickness_m`、`search`、`search_types/allowed_types`、`search_counts`、`search_diameters_m`、`search_platings_m`、`search_arrangements`、`search_locations`、`search_pitches_m`、`weights`、`allow_unverified_process_selection`、`max_candidates_returned`（默认 40）、`max_pareto_returned`（默认 60）、`include_evidence`、`evidence_root`、`evidence_paths`。

缺失必填（类型、数量、成品孔径/钻孔+镀层、镀层、通孔长度）→ `ok=False`、`status=MISSING_INPUT` 并逐条列出；非法值（负值、非整数、非有限、未知枚举、电镀≥孔径、钻孔≤成品孔径等）→ `INVALID_INPUT`。未给电流、频率、均流、J_max、铜箔厚度不阻塞计算，但对应结果保持 `UNVERIFIED`，不编造默认值（σ 未给时用仓库退火铜常数并显式警告；温度、焊盘/反焊盘、排列等默认均为显式教学假设并写入 `assumptions`/`warnings`）。

### 2.2 选项摘要

| 选项 | 说明 |
|---|---|
| `temperature_c` | 铜工作温度（>−273.15 °C） |
| `current_rms_a` | 孔组总 RMS 电流（A） |
| `sharing_factor` | 显式 `S ≥ 1`（调用方输入，非实测） |
| `via_currents_a` | 显式各孔电流列表（长度须等于基准 `count`）；据此计算 `S` 与精确峰值 |
| `j_max_a_mm2` | 仅来自输入/`project.constraints`，无内置通用标准 |
| `role` + `series_groups/parallel_branches/via_topology` | 拓扑：原边串联换层 vs 副边并联汇流 vs 孔串联 |
| `proximity_factor` | 显式邻近因子 `≥ 1`（缺省=1 不建模） |
| `include_spreading` | 是否把可选铜箔扩散电阻计入孔组总电阻（默认 False） |
| `path_allowed/same_net/same_layer_connection` | 直连铜箔候选规则输入 |
| `search` 与 `search_*` | 候选搜索网格；完整枚举上限 6000 组合 |
| `weights` | 4 个目标的权重（默认 0.40/0.25/0.20/0.15，自动归一化） |
| `allow_unverified_process_selection` | 默认 False：盲/埋孔不选为 `selected`（除非无通孔候选） |
| `include_evidence` / `evidence_root` | 已有证据只读摘要；缺文件自动跳过并 warning |

## 3. 公式

1. **孔壁面积**：`A = π·t·(d_finished + t)`（`d` 成品孔径，`t` 孔壁铜厚；不含焊盘/平面）。
2. **单孔 DC 电阻**：`R_dc = ρ(T)·L / A`。
3. **温度修正**：`ρ(T)=ρ20·[1+α·(T−20)]`，`ρ20=1/σ`（`sigma_s_m` 视为 20 °C 值）。
4. **孔组拓扑**：
   - 并联孔组（默认）：`R_eq_group = S·R_dc/N`；
   - 孔串联（`via_topology="series"`，如叠孔路径）：`R_eq_group = N·R_dc`；
   - 网络：`R_group = (G/P)·R_eq_group`，`G=series_groups`（原边串联换层数），`P=parallel_branches`（副边并联支路数）；
   - 损耗 `P_barrel = I_total²·R_group = G·S·R_dc·I_total²/(N·P)`（并联孔）；
   - 每孔平均电流：并联 `I_total/(P·N)`，串联孔 `I_total/P`；峰值 = 平均 × peak-to-mean 因子（由 `via_currents_a` 精确得出，或显式 `S` 近似 `S×均值` 并标记估计，缺均流数据时 `None`）。
5. **均流系数**：`S = N·ΣI_k² / I_total²`（复用 `sharing_budget.sharing_factor`；`S=1` 理想）。未提供 `sharing_factor` 或各孔电流时：`S_used=1.0`，范围 `[1.0, null]`，`status="IDEAL_EQUAL_SHARING_ASSUMED_UNVERIFIED"`，`is_measured=False`。
6. **电流密度**：`J_mean = I_mean/A`，`J_peak`（若可得）= `I_max/A`，单位 A/mm²；仅当给定 `J_max` 时检查：均值超限 → `FAIL`；显式/精确峰值超限 → `FAIL`；只有 `S` 时峰值标记估计并通过则 `PASS_ESTIMATE_FROM_SHARING_FACTOR`；仅有理想 `S=1` 时即使均值≤限制仍为 `UNVERIFIED_IDEAL_SHARING_PEAK_UNKNOWN`，绝不报 PASS。
7. **交流附加损耗（L0 近似）**：`δ=sqrt(ρ/(π·f·μ0))`，`u=t/δ`，`F_skin = u·(sinh 2u + sin 2u)/(cosh 2u − cos 2u)`（`u<1e−3` 用级数 `1+4u⁴/45` 防抵消，`u>50` 取 `u`），`R_ac = F_skin·proximity_factor·R_dc`。`proximity_factor` 缺省 1（未建模），状态 `APPROX_L0_WALL_SKIN_ONLY`；缺频率 → `UNVERIFIED_NO_FREQUENCY` 且所有 AC 数值为 `None`。200 kHz / 25 µm / 20 °C 时 `δ≈147.8 µm`，`F_skin≈1.000073`——孔壁趋肤增量极小，**不能**用本因子解释 PM020 回路 400 kHz 约 +6% 的增量（铜箔/端接/扩散占主导）。
8. **铜箔扩散（可选）**：`R_spread = ρ/(2π·t_foil)·ln(d_pad/(d+2t))`（轴对称径向到焊盘边缘）；按网络拓扑系数折算到孔组；`include_spreading=True` 时加到总电阻/总损耗（`r_group_barrel_only_*` 仍保留），默认只报告不计入。无铜箔厚度 → `UNVERIFIED_NO_FOIL_THICKNESS`。
9. **有效占板面积**：阵列最外缘孔中心包围盒 + 反焊盘直径（无则焊盘/成品孔）的矩形：`A_occ=(x_range+D_env)·(y_range+D_env)`。与 `geometry.via_array.array_bounding_box(..., include_diameter="antipad")` 对基准/选中候选交叉核对一致。
10. **几何 DRC**：孔到孔 `dist−d ≥ min_hole_to_hole`、焊盘到焊盘 `dist−pad ≥ min_pad_to_pad`、反焊盘间距 `dist−antipad ≥ min_antipad_web`，以及 `pad≥d`、`antipad≥pad`。默认取教学规则 0.25 / 0.20 / 0.20 mm（`TEACHING_GEOMETRY_RULES`），可被显式输入覆盖。`check_via_layout` 对基准候选作参考复核。
11. **盲/埋孔长度**：通孔 = 板厚（`board_thickness_m` 或 `length_m` 作板厚）；盲/埋依次取 `stackup.layer_z_m`（显式叠层）→ `span_length_m`（显式跨层）→ 均匀叠层假设 `L=T·(b−a)/(N−1)`（标记 `uniform_stackup_assumption` + 制造 `UNVERIFIED`）。盲孔必须一外一内（N≥3）；埋孔必须两内层（N≥4）；违规跨层列入 `rejection_reasons`。
12. **直接同层铜箔候选**：`same_layer ∧ same_net ∧ path_allowed=True ∧ allow_direct_copper=True` → `candidate=True`，状态 `DIRECT_COPPER_CANDIDATE_FOR_T08_T19_GEOMETRY_CHECK`，`requires_geometry_check="T08/T19"`；跨层 → `NOT_APPLICABLE_CROSS_LAYER`；路径未给 → `UNVERIFIED_PATH`（不武断）；路径禁止 / 异网 / 未开启 → `BLOCKED_PATH` / `DIFFERENT_NET` / `DISABLED`。实际可布线、间距、绝缘、爬电交 T08/T19 校核。
13. **启发式指标（透明、非实测/非成本模型）**：
    - `sharing_risk_index H = 0.5·arr_risk + 0.3·loc_risk + 0.2·clamp(antipad/pitch,0,1)`，`arr_risk`：distributed 0.10、staggered 0.35、arc 0.40、rect 0.55、concentrated 0.85；`loc_risk`：outer_edge 0.10、inner_edge 0.30、coordinates 0.40、unspecified 0.45、near_core_leg 0.65。
    - `nonuniformity_index = S_used·(1+H)`（无显式均流数据时含启发式成分，`UNVERIFIED`）。
    - `manufacturing_complexity = type_cost(through 0 / blind 0.55 / buried 0.80) + 0.15·min(1,N/20) + 0.05·min(1,aspect/10) + 0.05·[d<0.25mm] + 0.05·[staggered|arc] + 0.05·[series vias]`。
    - `local_crowding_risk = clamp(0.40·arr_risk + 0.25·loc_risk + 0.15·密度 + 0.20·J利用率_or_0.5, 0, 1.5)`，`HIGH` 若 `≥0.60` 或 J 利用率 > 1，`MEDIUM ≥0.38`，否则 `LOW`；为排序启发式，非场求解。

## 4. 手算基准与关键数值（测试断言）

| 场景 | 数值 | 说明 |
|---|---:|---|
| 单孔 0.30 mm / 25 µm / 1.6 mm / 58 MS/m，20 °C | **1.080734 mΩ** | `ρ20=1/58e6`；`A=2.552544e-8 m²` |
| 同上但取 `ρ20=1.724e-8 Ω·m` | **1.080647 mΩ** | 与仓库既有 FEMM/FEMM-coupled 单孔口径一致 |
| 0.64 mm 有效跨层（盲孔示例） | **0.432294 mΩ** | 与任务给的“约 0.432 mΩ 量级”吻合 |
| 2.5 个 1.6 mm 单孔并联 | 0.432294 mΩ | 同上；**注意**：0.432 mΩ 不是 0.3 mm/25 µm/1.6 mm 单孔值（单孔为 1.0807 mΩ） |
| 6 孔并联 20 °C（演示几何） | 0.180122 mΩ | `R_dc/6` |
| 6 孔并联 100 °C（演示默认温度） | **0.236753 mΩ** | 单孔 1.420517 mΩ；温升因子 `1+0.00393×80=1.3144` |
| 6 孔串联（`via_topology=series`） | 6.484403 mΩ | `6·R_dc` |
| 原边 `G=2` vs 副边 `P=2`（同 6 孔） | `2R/6` vs `R/12`（差 4 倍） | 串联换层 vs 并联汇流 |
| 演示 6 孔阵列 pitch 1 mm（教学 pad 0.6/antipad 0.8） | **5.04 mm²** | 2×3，bbox 2.8×1.8 mm |
| 演示默认 100 °C AC 200 kHz（25 µm） | `F_skin≈1.000042` | 孔壁趋肤增量极小；未计邻近/3-D |

## 5. 自动搜索、约束与 Pareto

- 默认网格：类型 `[through, blind, buried]`（盲/埋受层数约束：≥3 / ≥4 层且显式层跨度 `1-2` / `2-3`）、数量 `[2,3,4,6,8,12,16,20] ∪ {基准 count}`、成品孔径 `[0.20,0.30,0.40] mm`、镀层 `[基准镀层]`、排列 `[rect, staggered, arc, concentrated, distributed]`、位置 `[near_core_leg, inner_edge, outer_edge]`、节距 `[基准 pitch, 基准 pitch+0.2 mm]`（无基准时 `[1.0,1.2] mm`）。演示工程共 2160 组合（可被 `search_*` 覆盖，>6000 组合报错）。
- 阵列定义：`rect` 取最接近方形因子 `rows×cols=N`；`staggered` 在 `geometry.via_array` 语义下奇数行偏移半节距；`arc` 圆周均布且弦长 = pitch；`concentrated` 紧凑填充 `ceil(sqrt(N))` 行；`distributed` 同紧凑网格但间距 ×1.5。
- 硬约束（不满足 → `feasible=False` 与 `rejection_reasons`）：跨层合法性、有效长度/电阻可得、阵列几何与 DRC、`min_finished_diameter_m`、`max_area_m2`、`max_count`、J 超限（仅确定超限时；均流未知只标记 `UNVERIFIED`）。
- 4 个最小化目标：`r_group_eff_mohm`、`effective_area_mm2`、`nonuniformity_index`、`manufacturing_complexity`。`pareto_indices`（复用优化模块）求非支配前沿；可行候选内做 min–max 归一化加权评分（默认 0.40/0.25/0.20/0.15，可被 `weights` 覆盖）。`score_breakdown` 可逐项复算 `weighted_score`。
- **默认选择规则**：`selected` 取可行搜索候选中 `type=="through"` 的加权最优；盲/埋孔（工艺未知）仍进入 `candidates` 与 Pareto，但默认不选为 `selected`，除非 `allow_unverified_process_selection=True` 或没有任何可行通孔候选（回退并 warning）。`search=False` 时只评估基准候选。
- 输出截断：`candidates` = 基准候选 + 前 `max_candidates_returned`（默认 40）+ Pareto 成员（默认前 60），`search.truncated` 如实标记；`pareto_front_ids` 始终基于全部可行候选计算。
- 声明：**每孔允许电流不是通用标准**（`statement` / `per_via_current_statement`），`J_max` 只来自项目/调用方输入。

## 6. 已有证据对照（只读摘要，跨尺度不可直接通用）

`existing_evidence` 默认读取 4 个仓库 JSON（只读、记录 SHA-256、不改文件；缺失/不可读时该条 `available=False` 并加入 `warnings`，设计仍可完成）：

1. `n20_coupled_full` — `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`（tier `L2_FEMM_2D`，status `VERIFIED`）：12/12 布局，N=20，0.3 mm/25 µm/1.6 mm；单孔解析 `1.080647 mΩ@20 °C`（ρ=1.724e-8）；耦合 `S=1.2145–1.5036`（均值 1.3459）；`P_barrel` at 66.64 A RMS, 20 °C = **0.2914–0.3608 W**；对 0.25 W 预算 **0/12** 通过；固定 S 的 `N_min=[24,29]`；best `layout20-r5c4-rect-p1.0`，worst `layout20-r4c5-staggered-p1.4`。范围：0 Hz 2-D 平面片 + 集总孔阻，无 AC/3-D/热；66.64 A 为教学假设。
2. `pm020_dual_via` — `artifacts/experiments/PM020-20261229-01a2c024/report/summary.json`（tier AEDT 3-D 双孔双层 coupon；16 组 fine VERIFIED，L4 实测 0 条）：400 kHz fine 回路电阻 **2.61125–2.67308 mΩ**（bare axial 2.64684、bare transverse 2.67308、landed axial 2.61125、landed transverse 2.63773）；0 Hz 2.44652–2.53315 mΩ；100 kHz 2.48386–2.56205 mΩ；不均衡 0.0002%–24.16%；L≈2.61–2.71 nH（非 DC）。**跨尺度说明**：两孔并联孔壁解析仅 `0.54037 mΩ`，约占 400 kHz 回路总电阻的 20.2–20.7%，其余来自 12×3 mm 铜箔、扩散与端接——因此回路 R 不能当孔阻用。
3. `maxwell_via3d_v016`（`VERIFIED_LIVE_BENCHMARK`，简化双孔 coupon，无焊盘/反焊盘）：400 kHz fine `R_ac=2.561307 mΩ`，100 kHz fine `2.415684 mΩ`；`R_dc_naive_reference=2.51081 mΩ` 只是 naive 参考，非认证 DC。
4. `maxwell_via3d_lowfreq_v017`（`UNVERIFIED_LIVE`）：100 Hz `2.386989 mΩ`、1 kHz `2.386993 mΩ`，准 DC 涡流锚点，单粗网格、非 DC Conduction、`is_certified_rdc=False`。

`sharing_sensitivity`（仅当未提供显式均流且证据可用）用 N=20 耦合证据的 `S` 范围 `[1.2145, 1.5036]` 对基准/选中候选做敏感性展示，明确标注“跨尺度参考，不是本布局预测或校准”。已有证据不参与评分、不参与候选过滤。

## 7. 假设与置信度

- **可复核（高）**：单孔 `R_dc`、温度线性修正、串并联代数、包围盒面积、DRC 距离、`F_skin` 公式；均有手算测试与仓库模块交叉。
- **显式近似（中/低）**：孔壁趋肤（忽略邻近/3-D/端部）、径向扩散、共享风险/复杂度启发式、均匀叠层长度。
- **仅显式输入（非本模块实测）**：`S`、各孔电流、`J_max`、`proximity_factor`、焊盘/反焊盘/约束值；来源写入字段与 `assumptions`。
- **未验证（UNVERIFIED）**：无均流数据时的峰值/均流、盲埋孔制造工艺与叠层、无频率时 AC、无铜箔厚度时扩散、无 `J_max` 时电流密度上限、所有 3-D/热/绝缘/可靠性结论。

## 8. 未实现 / 限制

- 不做 2-D/3-D 场求解，不做 AC 3-D、孔口/焊盘转角电流集中、平面绕流、回流平面邻近效应、介质损耗。
- 不逐频计算谐波损耗（谐波仅用于 RMS 合成与元数据）。
- 不做热-电耦合、温升预测或温度相关电流重分配；温度必须由调用方/project 提供（或显式默认假设）。
- 不提供板厂 DFM/工艺规则（激光钻、叠孔、填孔电镀、深径比上限、铜厚公差）；不提供电压绝缘/爬电/安规认证。
- 不做 L4 实测、不读取/生成求解器结果、不调用 RPC/网络；已有证据仅只读摘要。
- 搜索为确定性枚举 + Pareto + 加权评分启发式，不是全局最优或成本模型；默认权重与风险/复杂度系数为教学值。
- `direct_copper` 仅为规则候选，必须经 T08/T19 几何与 DRC 校核；本模块不判断可布线性。

## 9. 测试

`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m unittest tests.test_studio_via_designer -v`（21 项测试，离线，约 2–3 s）：单孔手算/0.432 mΩ 说明、N 并联 vs 串联、原边串联 vs 副边并联、温度/孔径/镀层/钻孔推导、盲埋跨层长度与非法跨层、阵列面积/DRC 与 `geometry.via_array` 对照、均流缺失/显式 S/显式电流、J 限制与“非通用标准”、AC 趋肤/邻近/缺频率、铜箔扩散可选、DC+谐波 RMS 合成与中文角色/坐标位置、直连铜箔规则、非法/缺参拒绝、搜索/Pareto/权重/截断/约束、已有证据与缺失证据、AST 禁止导入 + socket 屏蔽 + JSON 可序列化 + 别名。
