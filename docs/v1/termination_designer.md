# PM-DOS Studio V1 端接与铜箔出线设计（termination_designer）

> 状态：离线 L0 解析/几何预检，研究用途，**硬件 NOT_RELEASED**。  
> 代码：`src/planarmag/studio/termination_designer.py`  
> 测试：`tests/test_studio_termination_designer.py`  
> 任务：T08 端接与铜箔出线设计（研发子代理 08，基线 `main@7ae4939`；仅新增本模块/测试/文档/报告）  
> 约束：不调用 FEMM/Maxwell/PLECS/AEDT、RPC、网络、子进程；不读写文件；不编造材料/实测/3-D 结果。

## 1. 定位与边界

`termination_designer` 是 Studio V1 的端接/铜箔出线方案参数化生成、分析比较与损耗分解入口：

- 输入项目字典（如 `projects/V1-STUDIO-DEMO/project.json`）→ SI 归一化 → 生成 **5 个候选**（C1 单侧集中直出、C2 双侧分散对侧双出线、C3 渐扩出线+圆角、C3B 突缩/台阶对照、C4 原边 P1→P2 内层换层）→ 解析比较/评分/推荐。
- 只做 **L0 离线几何与 1-D 直流解析**：R_dc、DC 铜损、局部 J 估计、铜/占位面积、最窄铜宽、渐扩角、平面回路面积与数量级回路电感近似；**不做** 3-D 电流场/交流损耗/电感提取、热、绝缘或板厂 DRC。
- 与已有 PM020 证据（T16/T15/主报告 400 kHz 试片）只读对照，作为边界说明，**不把特定试片/模型结论套用到所有设计**，也不复制 T16 已指出的 T13 过时结论。
- 所有输出 `hardware="NOT_RELEASED"`；推荐仅为 `PROVISIONAL_RESEARCH_RECOMMENDATION`，不构成制造、上电、绝缘或热签核。

## 2. 公共接口

```python
from planarmag.studio.termination_designer import (
    design_terminations, termination_table, render_termination_svg,
)

result = design_terminations(project, options=None)
table  = termination_table(result)            # {"columns": [...], "rows": [...]} 工程单位
svg    = render_termination_svg(result, scheme_id=None)  # 自包含 2-D SVG 预览
```

`design_terminations` 返回**恰好**以下 10 个顶层键（`TOP_LEVEL_KEYS`）：

| 键 | 类型 | 说明 |
|---|---|---|
| `ok` | bool | `True`：生成候选并比较；`False`：非法输入（`INVALID_INPUT`）或缺关键输入（`UNVERIFIED`） |
| `status` | str | 正常 `"PARTIAL"`（存在 3-D/热/绝缘等 UNVERIFIED）；非法 `"INVALID_INPUT"`；缺关键输入 `"UNVERIFIED"` |
| `schemes` | list[dict] | 候选列表（C1, C2, C3, C3B, C4）；`ok=False` 时为空 |
| `selected` | dict / None | 推荐与评分、权重、理由、全局 `unverified` 清单；`ok=False` 时为 `None` |
| `comparisons` | list[dict] | C2/C3/C3B vs C1、C3 vs C3B、C4 通孔+反焊盘 vs 埋孔/无避让反例、模型 vs 已有证据边界 |
| `checks` | list[dict] | `{name, status, detail}`，`status ∈ PASS/FAIL/WARN/UNVERIFIED` |
| `warnings` | list[str] | 几何假设、超限、缺埋孔长度、输出电容未请求等（去重、确定性） |
| `assumptions` | list[str] | A01–A11 模型假设/局限（固定清单） |
| `existing_evidence` | dict | 只读证据摘要（T16/T15/PM020 400 kHz/项目声明）+ 边界说明 |
| `hardware` | str | 恒为 `"NOT_RELEASED"` |

每个候选 `schemes[i]` 主要字段：`id, name, name_en, domain, candidate_type, description, matches_project_termination, fixed_basis, current_a, geometry, resistance, loss, current_density, inductance, area, process_complexity, risk, score, checks, unverified, status, hardware`；C4 另有 `via_options`（`through_antipad`, `buried`, `no_antipad_counterexample`）。

### 2.1 输入归一化与校验

- 必填关键输入（缺失 → `ok=False, status="UNVERIFIED"`，不计算、不编造）：`output_power_w`、`output_voltage_v`、`winding.foil_thickness_m`、`winding.foil_width_m`、`winding.sequence` 或 `winding.layer_sequence`（计 P/S 层数）、`vias.finished_diameter_m`、`vias.plating_m`、`vias.length_m`、`vias.pitch_m`；原边电流来源：`winding.layer_currents_a` 的 P* 值，否则 `winding.primary_current_rms_a`，否则 `primary_turns_total/secondary_turns_total` 按 `I_out·N_s/N_p` 推导（WARN）。
- 非法值（负数、0、NaN/Inf、bool、字符串、非整型层数、非法布尔标志、`pitch ≥ foil_width` 等）→ `ok=False, status="INVALID_INPUT"`，`warnings` 给出具体错误，`schemes=[]`。
- 缺 `frequency_hz`/`switching_frequency_hz` → 仍计算 DC，但趋肤深度/AC 背景 `UNVERIFIED`（`FREQUENCY_SKIN_DEPTH`）。
- 缺 `winding.sigma_s_m` → 用 `planarmag.core.constants` 退火铜常数按温度线性修正（缺温度默认 100°C）并 WARN；不编造材料参数。
- `winding.secondary_series_parallel="parallel"` 时 `n_par = n_S 层数`；`"series"` 时 `n_par=1` 并 WARN；`center_tap=true` 或非全桥整流仅 WARN（不做专门建模）。
- 副边总 RMS 电流 `I_out = P_out/V_out`；若 `layer_currents_a` 的 S* 之和与 `I_out` 偏差 >5% 给 WARN。

### 2.2 几何默认与 `options.geometry` 覆盖

项目未提供端接引线长度、SR 焊盘尺寸、输出电容占位、叠层介质厚度、过孔 XY 坐标；模块采用**显式教学布局默认**（写入 `warnings` 与 `assumptions`，不是厂商/板厂数据），可由 `options.geometry`（优先级更高）或 `project.terminations.geometry` 覆盖：

| 键 | 默认 | 约束 | 说明 |
|---|---|---|---|
| `lead_length_m` | `2·pitch` = 2.0 mm | >0 | 绕组出线边到 SR 焊盘中心的直出长度 L |
| `winding_length_m` | `2·W` = 12.0 mm | >0 | 绕组投影长度（回路面积基准） |
| `lead_gap_m` | `0.5·pitch` = 0.5 mm | >0 且 <W/2 | 同侧端子内边间距 / C2 支路间隙 |
| `corner_radius_m` | `min(0.5·pitch, 0.25·W)` = 0.5 mm | ≥0（C3 生效半径 ≤ w_start/2） | C3 圆角半径 |
| `sr_pad_length_m` | `pitch` = 1.0 mm | >0 | SR 焊盘占位长度 |
| `sr_pad_margin_m` | 0.15 mm | ≥0 | 焊盘相对端子铜包络每侧外扩 |
| `output_cap_length_m` / `output_cap_width_m` | 3.2 / 1.6 mm | >0 | 输出电容占位矩形（仅 `output_cap=true` 计入） |
| `cap_placement_gap_m` | 0.5 mm | ≥0 | 输出电容占位距焊盘/引线端间隙 |
| `antipad_clearance_m` | 0.10 mm | ≥0 | C4 通孔反焊盘径向间隙（0 触发几何短路 FAIL） |
| `pad_ring_m` | 0.10 mm | ≥0 | C4 焊盘环宽占位 |
| `buried_via_length_m` | 无（UNVERIFIED） | >0 | C4 埋孔铜筒长度（来自真实叠层介质厚度，不编造） |
| `winding_width_m` | `winding.foil_width_m` = 6 mm | >0 且 >pitch | 覆盖参数化宽度基准 W |

参数化宽度：`w1 = W/4 = 1.5 mm`；C2 每支路 `w2 = W/4`；C3/C3B `w_start = W/4`，`w_end = W/2 - gap/2 = 2.75 mm`。

## 3. 候选方案

固定基准（C1–C3B 相同）：`I_out=8.3333 A`、铜厚 `70 µm`、并联副边层 `n_par=2`、孔径 `0.30 mm` / 孔壁 `25 µm`（外径 0.35 mm）/ 孔距 `1.0 mm`、`rho=1/58e6 Ω·m`、箔宽 `W=6 mm`、`j_max=20 A/mm²`（来自 `constraints`）。只改变端接变量：支路数、出线侧、宽度轮廓、转角/渐扩。

| ID | 名称 | 端接变量 | 每端子支路 b | 几何要点 |
|---|---|---|---|---|
| **C1** | 单侧集中直出 | 同侧 `+y` 中心集中、直矩形、90° 直角 | 1 | 两引线内边 ±0.25 mm，外扩至 ±1.75 mm，宽 1.5 mm，长 2 mm |
| **C2** | 双侧分散（对侧双出线） | 端子 A/B 分置 `+y/-y` 对侧；每端子 2 条对称并联支路 | 2 | 4 条引线各宽 1.5 mm，位于 x=±1.0 mm；每端一个焊盘宽 3.8 mm；对应 `dual_side_distributed` |
| **C3** | 渐扩出线 + 圆角 | 同侧；内边间距固定 0.5 mm，外缘 1.5→2.75 mm 线性渐扩；圆角 r=0.5 mm | 1 | 渐扩角 `atan((w_end-w_start)/L)=32.005°` |
| **C3B** | 突缩/台阶对照 | 与 C3 同起止宽度、同铜面积，在 L/2 处由 1.5→2.75 mm 突变；90° 直角 | 1 | 台阶“壁角”记 90°（非平滑 taper） |
| **C4** | 原边 P1→P2 内层换层 | 通孔+外层反焊盘（默认 g=0.10 mm 假设）vs L2–L3 埋孔（长度缺省 UNVERIFIED） | — | 固定项目孔尺寸；无避让短路反例；对应 `interior_series` |

`matches_project_termination` 按项目声明匹配：demo `secondary=dual_side_distributed → C2 True`、`primary=interior_series → C4 True`。

## 4. 公式与模型

### 4.1 直流电阻 / 损耗 / 局部电流密度

一般式（每端子 `b` 条并联支路，每条支路含 `n_par` 个并联层，宽 `w(y)`，长 `L`）：

- 支路电阻 `R_branch = rho/(n_par·t) · ∫₀ᴸ dy/w(y)`；端子电阻 `R_terminal = R_branch/b`；端接总 `R_dc = 2·R_terminal`（A、B 两端子串联构成回路）。
- 直线：`∫ = L/w` → `R_dc = 2·rho·L/(b·n_par·t·w)`。
- 线性渐扩（C3）：`∫ = L/(w_end-w_start)·ln(w_end/w_start)` → `R_dc = 2·rho/(n_par·t)·L/(w_end-w_start)·ln(w_end/w_start)`（`b=1`）。
- 台阶（C3B）：`∫ = (L/2)/w_start + (L/2)/w_end`。
- 直流损耗 `P_dc = I_out² · R_dc`。
- 局部电流密度（每层、最窄宽度、均匀假设）`J_max = I_out / (b·n_par·t·w_min)`；宽端 `J_end = I_out/(b·n_par·t·w_end)`。
- 铜面积（引线，含并联层）`A_cu = 2·b·n_par·L·w_mean`；`w_mean=(w_start+w_end)/2`。
- 解析支路份额：对称支路相等 → `branch_imbalance_pct = max |I_k/I - 1/b|·b·100% = 0%`（仅解析理想对称；真实不对称/AC 邻近 UNVERIFIED）。

### 4.2 回路面积 / 回路电感近似

- 同侧（C1/C3/C3B）：`A_loop = W·L_winding + (w_mean + gap)·L`（绕组投影 72 mm² + 端接增量）。
- 对侧（C2）：`A_loop = W·(L_winding + 2L)`（回路包围绕组投影，跨两侧出线）。
- 有效电流片宽度 `w_eff = n_par·b·w_mean`。
- **回路电感数量级近似**：`L_loop ≈ μ0 · A_loop / w_eff`（平行带/回路面积近似；均匀电流片、场局限在回路面积内，忽略边缘场/磁芯/层间垂直间距/3-D 效应）。**不是 3-D 提取**；C4 垂直换层不适用，`loop_inductance_h=None, status=UNVERIFIED_REQUIRES_3D`。

### 4.3 SR 焊盘 / 输出电容占位

- `sr_pads=true`：每端子一个矩形占位，宽 `端子铜包络宽 + 2×0.15 mm`（C1：1.8 mm；C2：3.8 mm；C3/C3B：3.05 mm），长 `pitch=1.0 mm`，位于引线端之外；计入 `occupied_area = copper_area + sr_pads_area + output_cap_area`。`sr_pads=false` → `NOT_REQUESTED`，面积 0；未声明 → `UNVERIFIED`，不计入并给 WARN。
- `output_cap=false`（demo）→ `NOT_REQUESTED`，面积 0；`true` → 3.2×1.6 mm 矩形占位（5.12 mm²），沿 `+y` 侧置于焊盘/引线端之外 `cap_placement_gap`；未声明 → `UNVERIFIED`。
- C3/C3B 焊盘间隙检查：内边间隙 0.5 mm − 2×0.15 mm = 0.2 mm > 0（通过，非制造 DRC）。

### 4.4 C4 原边换层孔

- 单孔孔壁截面积 `A_b = π·t_plating·(d_finished + t_plating) = 0.02552544 mm²`（复用 `analytical.conductor.via_barrel_area`）。
- 通孔电阻 `R_via = rho·L_barrel/A_b`（复用 `via_dc_resistance`；demo `L=1.6 mm` → **1.080734 mΩ**）；一个换层端接的 `P_dc=I_pri²·R_via`，原边完整回路含 2 个换层（Series+Close）→ `R`、`P` 各 ×2。
- 孔壁均匀电流密度 `J_barrel = I_pri/A_b = 85.013 A/mm²`（`I_pri=2.170 A`）；原边平面 `J_plane=I_pri/(W·t)=5.167 A/mm²`；最窄铜宽按孔壁等效 `A_b/t = 0.364649 mm`。
- 通孔+反焊盘：`D_antipad = d_outer + 2g`（默认 g=0.10 mm → 0.55 mm）；`g>0` 为几何通过（`g<0.05 mm` 为 TIGHT WARN），`g=0` → `FAIL_SHORT`；每外层铜去除面积 `π·D_antipad²/4`（g=0.10 → 0.237583 mm²）。
- **无避让短路反例**（与 T15 CE1 同式）：通孔穿过 S1/S2 外层铜，每层圆筒侧壁接触面积 `π·d_outer·t = 0.076969 mm²`，两层合计 **0.153938 mm²** → `FAIL_SHORT`。
- L2–L3 埋孔：铜筒长度缺省时 `r_dc_single_ohm=None, status=UNVERIFIED_MISSING_STACKUP_LENGTH`；仅当输入 `buried_via_length_m` 时计算 `R=rho·L_buried/A_b`；工艺 ≥2 次顺序压合（工程推断，板厂 UNVERIFIED）。过孔数量/孔径/阵列优化不在本模块（联动 T07 过孔设计，仅给 J/损耗预警）。

## 5. Demo 算例结果（`projects/V1-STUDIO-DEMO/project.json`）

输入：48 V/12 V、100 W、200 kHz、SPPS 4 层、铜厚 70 µm、箔宽 6 mm、σ=58 MS/m（ρ=1.724138e-8 Ω·m）、S1/S2 各 4.170 A（总 I_out=100/12=8.3333 A）、P1/P2=2.170 A、过孔 0.30 mm/25 µm/1.6 mm/间距 1.0 mm、`j_max=20 A/mm²`、`terminations={primary: interior_series, secondary: dual_side_distributed, sr_pads: true, output_cap: false}`。工作频率 200 kHz 下铜趋肤深度 ≈147.77 µm（70 µm 箔厚 < δ，但端接 3-D 拥挤/AC 仍 UNVERIFIED）。

结果：`ok=True, status="PARTIAL", hardware="NOT_RELEASED"`；31 项 checks：24 PASS / 1 WARN / 4 FAIL / 2 UNVERIFIED（FAIL 为 C1/C3/C3B/C4 的 J 限值；WARN 为 `current_density.limit` 汇总；UNVERIFIED 为 buried via 长度两项）。

| 方案 | R_dc (mΩ) | P_dc (mW) | J_max (A/mm²) | J≤20 | 铜面积 (mm²) | 占位面积 (mm²) | w_min (mm) | 渐扩角 (°) | 回路面积 (mm²) | L_loop 近似 (nH) | 综合分 | 域内排名 |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| C1 单侧集中直出 | 0.32841 | 22.806 | 39.683 | FAIL | 12.0 | 15.6 | 1.5 | — | 76.0 | 31.83 | 69.05 | 2 |
| **C2 双侧分散** | **0.16420** | **11.403** | **19.841** | **PASS** | 24.0 | 31.6 | 1.5 | — | 96.0 | **20.11** | **86.41** | **1** |
| C3 渐扩+圆角 | 0.23887 | 16.588 | 39.683 | FAIL | 17.0 | 23.1 | 1.5 | 32.005 | 77.25 | 22.84 | 66.80 | 3 |
| C3B 突缩/台阶 | 0.25377 | 17.623 | 39.683 | FAIL | 17.0 | 23.1 | 1.5 | 90（台阶壁） | 77.25 | 22.84 | 65.59 | 4 |
| C4 原边换层（通孔） | 1.08073 | 5.089 | 85.013 | FAIL | 0.167（焊盘环） | 0.238（反焊盘） | 0.36465（孔壁等效） | — | UNVERIFIED | UNVERIFIED | 78.44* | 1* |

\* C4 属 `primary_layer_change` 独立域（单候选，损耗/面积维度仅在域内归一化），其分数不可与副边方案横向比较；`P_dc` 为单次换层，原边完整回路（2 次换层）R=2.16147 mΩ、P=10.178 mW。

关键对比（解析相对 C1）：
- **C2 vs C1**：R_dc/P_dc/J_max 均 −50.0%（0.16420 mΩ / 11.403 mW / 19.841 A/mm²，恰好 ≤20 限值）；铜面积 +100%、占位面积 +102.6%；回路面积 +26.3%（对侧出线更大），但有效片宽翻倍 → 近似回路电感 −36.8%（20.11 vs 31.83 nH）；综合分 +17.36。
- **C3 vs C1**：R_dc/P_dc −27.26%，J_max 不变（最窄处仍在出线起点 1.5 mm），铜面积 +41.7%、占位 +48.1%，近似电感 −28.3%；综合分 −2.25（面积/工艺代价与 J 超限抵消损耗收益）。
- **C3B vs C1**：R_dc/P_dc −22.73%，其余面积/电感同 C3；综合分 −3.46。
- **C3 vs C3B**（同起止宽度/同铜面积/同回路）：线性渐扩 R_dc 比突缩台阶低 **5.871%**；圆角/台阶局部拥挤未建模（UNVERIFIED）。

**自动推荐**：`selected.scheme_id="C2"`（secondary=`C2`，primary=`C4`），理由：C2 综合分最高（86.41），是唯一满足 20 A/mm² 限值的副边方案（19.84 A/mm²，余量仅 0.8%），损耗最低（11.40 mW）且近似回路电感最低（20.11 nH）；代价是铜/占位面积最大（24/31.6 mm²）、对侧出线需要对称的 SR 焊盘/回流铜面（工艺 75、风险 85，扣分项：对侧回流对称 −10、90° 直角 −5）。C4：通孔+反焊盘在假设 g=0.10 mm 下几何避让，但单孔 J=85.01 A/mm²（4.25× 限值），必须联动 T07 增加并联孔/调整孔径；埋孔需真实叠层长度与 ≥2 次压合确认。

## 6. 评分与选择

权重（`DEFAULT_SCORING_WEIGHTS`，启发式）：损耗 0.30、面积 0.15、不均流/电流密度 0.25、工艺 0.15、风险 0.15。各维度 0–100：

- `loss = 100 · min(P_dc,domain) / P_dc`；`area = 100 · min(occupied_area,domain) / occupied_area`（同域归一化；primary 单候选恒 100，仅域内参考）。
- `imbalance = 0.5 · 100·(1 − min(1, branch_imbalance_pct/25)) + 0.5 · 100·min(1, J_limit/J_max)`（支路解析对称性 + J 余量；j_limit 缺失时该项 50 并 UNVERIFIED）。
- `process`：启发式有序分（C1 100；C3B 80；C2 75；C3 75；C4 通孔 75 / 埋孔备选 35）。
- `risk`：100 减扣分——J 超限 −45；单路径集中无并联冗余 −15；90°/台阶 −5；对侧回流对称 −10；C4 反焊盘间隙为假设 −5、埋孔长度缺失 −5、反焊盘短路 −60。C1 风险 35、C2 85、C3 40、C3B 35、C4 45。

## 7. 与已有证据对照（只读，不套用）

`existing_evidence` 为 `READ_ONLY_EVIDENCE_SUMMARY`，含 4 项：

1. **T16 副边 C vs D**（`tasks/T16/analysis.json`）：集中式 C 仅为离线参数化、**未建模未求解**；其槽侧铜颈 0.175 mm，保守上界 J≈70.18 A/mm²；实际 SPPS 两孔分散式 D 顶部铜颈 0.325 mm；解析支路并联电阻 C=1.60508 mΩ vs D=1.43140 mΩ（C 高 12.13%）；D 既有 fine 场份额 S1/S2=60.33%/39.67%，与解析 57.83%/42.17% 差 2.50 pp。边界：C 的 70.18 A/mm² 是特定几何/电流上界，不能与本模型 C1 的 39.68 A/mm² 互相替代；实际 D 只是同侧 `+y` 左右分散，并非磁芯对侧双出线；C 未求解，不能外推 AC 损耗/温升。
2. **PM020 400 kHz landed 双孔试片**（`最终中文主报告.md` §2.3）：landed axial R_ac=2.611250 mΩ、不均衡 24.1593%；landed transverse R_ac=2.637734 mΩ、不均衡 0.0238% → 横排比纵排 R 高 **+1.014%**（由两值推导），但不均衡大幅下降（−24.1355 pp）；100 kHz 对应 2.483856/2.522843 mΩ、13.1047%/0.0592%。边界：仅限 12×3 mm 双孔试片（1.6 mm 间距、0.8 mm 焊盘/0.7 mm 反焊盘、20°C、等温线性 Maxwell 研究级），非 SPPS/整机端接；Jmax 12/16 未收敛；不能将“横排降不均流”套用到所有设计。模型 C2 解析支路不均衡 0% 是理想对称，真实焊盘/回流/邻近效应需 3-D/实验确认。
3. **T15 原边换层孔**（`tasks/T15/report.md`）：通孔不避让 S1/S2 短路接触面积 0.153938 mm²（每层 0.076969 mm²）；反焊盘需 `D > 0.35 mm`（筒外径），`D=0.35` 零间隙失效、`D=0.30` 干涉；`g=0.10 mm → D=0.55 mm`、每外层去铜 0.237583 mm²（仅假设，不是板厂规则）；实际 SPPS 为局部 L2–L3 铜筒（长 0.18 mm、无 pad/antipad、CoreDrill 径向零间隙缺陷），T15 结论不套到所有叠层；埋孔 ≥2 次压合、板厂能力/成本 UNVERIFIED。本模块 C4 用同一公式复现 0.153938 mm²（测试核对 T15 报告文本），但不把 0.18 mm 当作埋孔默认输入。
4. **项目声明**：demo 的 `terminations`、绕组/约束参数（用于匹配与基准输入）。

## 8. 未验证项与限制（`selected.unverified` / 各方案 `unverified`）

- **3-D/AC**：只算等温 DC；3-D 电流拥挤、趋肤/邻近/涡流、AC 损耗、端子功率闭合、网格收敛全部 UNVERIFIED（需真实 3-D 求解/低能量 L4 实验）。
- **SR 焊盘/回流铜面/输出电容占位**：矩形占位/假定尺寸，非真实封装、焊料、阻焊、keepout 或回流铜面；demo `output_cap=false` 未计入；真实布局需 DFM/3-D/热-电耦合。
- **局部尖角/圆角/台阶/窄颈**：1-D 均匀电流不解析局部拥挤（C1 的 90°、C3 圆角、C3B 台阶、C4 孔口）。
- **回路电感**：`L≈μ0·A_loop/w_eff` 仅数量级近似，不含层间垂直间距/磁芯/边缘场；C4 垂直换层不建模。
- **热**：无 Rth/热仿真/实验，局部温升/热点 UNVERIFIED。
- **绝缘/耐压/爬电/局放**：无介质材料/规则/试验数据，反焊盘/层间绝缘 UNVERIFIED。
- **板厂工艺/成本**：默认几何、反焊盘间隙、环宽、埋孔压合次数均为假设/工程推断，非制造规则。
- **T07 联动**：未优化过孔阵列；C1/C3/C3B 窄颈与 C4 孔壁 J 超限需加宽铜箔/增加并联路径/T07 过孔设计。
- **通用边界**：模型是 48V/12V 100W 教学示例的离线研究/趋势筛选工具，不是优化签核或制造放行；硬件 `NOT_RELEASED`。

## 9. 测试与复现

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -m unittest tests.test_studio_termination_designer -v
```

测试（37 项，离线，~0.2 s）覆盖：顶层契约/硬件 NOT_RELEASED/JSON 往返；demo 固定基准与 C1/C2/C3/C3B 手算 R_dc/P/J/面积/回路电感；几何正数与坐标一致；渐扩/集中/双侧差异；J 限值与评分选择；对比与项目声明匹配；checks/warnings/UNVERIFIED；增大铜宽降低 R/J；加长引线线性增大 R；SR 焊盘/输出电容占位开/关/缺失；缺频率/缺 sigma；几何覆盖与优先级；C4 手算、反焊盘通过/零间隙 FAIL/紧间隙 WARN；无避让短路反例与 T15 一致性；埋孔缺省 UNVERIFIED/提供长度计算；原边电流来源回退；非法参数（负值/0/NaN/Inf/bool/字符串/pitch≥W）拒绝；缺关键输入 `UNVERIFIED`；`center_tap`/未知声明仅 WARN；证据摘要与 T16/T15/主报告只读核对；`termination_table`、SVG 合法 XML；AST 无求解器/网络导入；运行时禁 socket/subprocess/open；确定性。测试运行日志保存在 `D:\Temp\19863\opencode\T08_test_final.log`（仓库外临时目录），摘要见 `artifacts/v1_studio/subagents/T08/report.md`。

## 10. 路由与变更记录

- 只新增 `src/planarmag/studio/termination_designer.py`、`tests/test_studio_termination_designer.py`、`docs/v1/termination_designer.md`、`artifacts/v1_studio/subagents/T08/report.md`；未修改其他文件、未执行 git 写、未触碰并发 PM020 工作区或运行中 AEDT。
- 只读复用：`analytical/conductor.py`（`via_barrel_area`, `via_dc_resistance`, `copper_resistivity`）、`core/constants.py`（铜常数、μ0）；未调用 `solvers/`。
- 版本：`SCHEMA_VERSION=MODEL_VERSION="1.0.0"`；基线 `main@7ae4939`。
