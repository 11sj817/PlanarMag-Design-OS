# Studio V1 损耗分析：Dowell 1-D、解析损耗、谐波、层序与气隙限制

- 模块：`src/planarmag/studio/loss_analyzer.py`
- 测试：`tests/test_studio_loss_analyzer.py`
- 版本：`SCHEMA_VERSION = 1.0.0`，`MODEL_VERSION = 1.0.0`
- 硬件状态：**NOT_RELEASED**（研究/教学/筛选用途，非设计放行）
- 求解器/RPC/网络：**不调用**（纯离线确定性分析，只读既有 JSON/CSV 对照产物）

## 1. 稳定 API

```python
analyze_losses(project: dict, operating: dict | None = None) -> dict
compare_loss_models = analyze_losses   # 同一 callable 的别名
```

- `project`、`operating` 均为普通 dict，不修改调用方输入；`ValueError` 用于结构性/数值非法输入（负频率、非有限数、布尔数字、非法层序/谐波/波形/Parseval 不一致、非 SI Steinmetz 单位注释、非法气隙参数等）。可选输入缺失不会编造数值，而是返回 `UNVERIFIED`/`None` 并带 warnings。
- 返回体顶层键（至少包含）：

```text
ok, status, summary, layers, layer_table, harmonics, comparisons,
comparison_table, comparison_skips, comparison_summary, core, gap,
inputs, assumptions, limitations, warnings, provenance, hardware="NOT_RELEASED"
```

- `ok`：请求已按契约处理时为 `True`；非法输入直接抛 `ValueError`。
- `status` 三态：
  - `VALID`：层解析铜损、显式谐波（Parseval 通过）、无未决核心假设；
  - `WARN`：结果已算出但含显式假设/警告（未给谐波→正弦基波假设、谐波截断、核心损耗未证等）；
  - `UNVERIFIED`：铜损无法完整计算，或层解析约定不满足而回退到经典闭式、缺平均匝长/频率/电流/几何等。
- 所有数值 SI，返回前递归检查有限数并 `json.dumps(..., allow_nan=False)` 自检。

### 1.1 输入读取与优先级

`operating` 优先于 `project`；`project.winding`/`project.core`/`operating.winding`/`operating.core` 等嵌套对象均支持。主要字段：

| 物理量 | 支持字段（示例） |
|---|---|
| 频率 | `frequency_hz`, `switching_frequency_hz`, `operating_frequency_hz`, `frequency_khz`, `frequency_mhz` |
| 层序 | `layer_sequence`/`sequence`：`"SPPS"`, `"PSSP"`, `"PSPS"`, `"SPPS×2"`, `"SPPSx2"`；显式 `layers` 列表（字符串或含 `side/turns/current_rms_a/direction` 的对象） |
| 层数 | `layer_count`, `layers`（整数）, `num_layers`；与层序不一致时报错 |
| 每层匝数 | `turns_per_layer`（标量/按层 id 映射/列表）、`windings.P/S.turns_per_layer`、显式层对象 `turns` |
| 总匝数/并联 | `primary_turns`/`secondary_turns`（或 `*_total`）、`parallel_primary`/`parallel_secondary`、`windings.P/S.expected_turns` |
| 每层电流 | `layer_currents_a`（按层 id 映射/按顺序列表）、显式层对象 `current_rms_a`、`current_direction`（`±1`/`+`/`-`/`forward`/`reverse`） |
| 原副边 RMS | `primary_current_rms_a`, `secondary_current_rms_a`（及常见别名） |
| 铜箔 | `copper_thickness_m`/`foil_thickness_m`（及 `_mm`/`_um`）、`copper_width_m`/`foil_width_m`、`mean_turn_length_m` |
| 铜电阻率 | `copper_resistivity_ohm_m`/`rho_ohm_m` > `sigma_s_m`/`conductivity_s_m`（ρ=1/σ）> `copper_temperature_c` 等温度（经 `copper_resistivity(T)`）；同一来源内按此顺序；来源之间按 `operating` 优先。全部缺失时用 20 °C 的 `COPPER_RHO_20_OHM_M` 并在 warnings/assumptions 明示 |
| 磁芯 | `core.material`, `core.steinmetz`（或 `core.steinmetz_k/alpha/beta` 或 `core.k/alpha/beta`）, `core.b_pk_t`, `core.temperature_c`/`temp_c`, `core.ve_m3`/`volume_m3` |
| 气隙 | `core.gap_m`/`gap_m`（或 `_mm`）；可选 `gap_correction` |

层 id 默认按出现次序生成：`SPPS` → `S1, P1, P2, S2`；`PSPS` → `P1, S1, P2, S2`。`SPPS×N` 展开为 N 个 SPPS 串联总层数（N=2→8 层，N=4→16 层）。

### 1.2 层解析约定与经典回退

层解析（`foil_layer_sequence_loss`）仅在以下条件全部满足时启用：

1. 层序/显式层列表存在，含 P/S；
2. 每层恰好 **1 匝**（`turns_per_layer == 1`），且与总匝数/并联约定一致：`n_layers_side == total_turns_side * parallel_side`（若总匝数、并联已给）；
3. 每层电流已知（显式每层电流，或由原/副边 RMS 与并联数拆分；仅给一侧 RMS 时，只有在两侧总匝数已知时才按理想安匝平衡 `Np·Ip = Ns·Is` 推导另一侧，并写 assumption/warning）；
4. 安匝闭合：`sum(I_layer / width_m) = 0`（容差 `max(1e-6, 1e-9*sum|I_layer/width_m|)` A/m）。

任一条件不满足（例如示例项目 `P` 每层 2 匝，或电流不闭合/缺电流）时，**不静默给层序结果**：改用 `dowell_foil_factor(thickness, f, m_layers=层数)` 的经典单块闭式回退（含 m=总层数的保守假设），`summary.copper_model_method="classical_fallback"`，整体 `status="UNVERIFIED"`，并在 `warnings`、`summary.fallback_reason`、逐层行 `method="classical_block_fallback_not_layer_resolved"`（`f_r`/`p_total_w` 为 `None`）中明确标注。回退时若给出每层电流/匝数，可得到逐层 DC 损耗；总损耗仅为经典近似，不可当成层序解析结果。

## 2. 公式与既有引擎复用

### 2.1 复用清单

- `planarmag.solvers.dowell.engine.foil_layer_sequence_loss`：层解析 1-D 箔片边界场扩散（高 Δ 指数缩放基函数 + 分层 Gauss-Legendre 积分，见引擎 docstring）。
- `planarmag.solvers.dowell.engine.dowell_foil_factor`：经典 Dowell 闭式 `F_R`（回退与 PM020 单面交叉核对）。
- `planarmag.solvers.dowell.engine.dowell_harmonic_loss`：经典回退路径的谐波 `F_R` 加权（直接复用，不重写公式）。
- `planarmag.analytical.conductor.copper_resistivity`：线性铜温度模型。
- `planarmag.analytical.core_loss.volumetric_loss_steinmetz`：显式 SI Steinmetz 参数计算。
- `planarmag.analytical.core_materials.steinmetz_loss_density`：只读 v013 材料记录查询（无默认材料/温度，不外推，除非显式 `allow_extrapolation=True`，且仍标记 UNVERIFIED）。

### 2.2 铜损公式

- 趋肤深度与穿透比：`δ = sqrt(ρ / (π f μ0 μr))`，`Δ = t / δ`（`μr=1`）。
- 经典 Dowell 闭式：
  ```
  F_R = Δ * [ (sinh(2Δ)+sin(2Δ))/(cosh(2Δ)-cos(2Δ))
            + (2/3)*(m^2-1) * (sinh(Δ)-sin(Δ))/(cosh(Δ)+cos(Δ)) ]
  ```
  `m` 为同向同幅单块层数（Δ>20 使用引擎极限分支，Δ<1e-4 返回 1）。
- 层解析：沿叠层从 `H=0` 出发，每层 `H_next = H + I_layer/w`；箔内复数扩散方程 `H'' = γ² H`，`γ = sqrt(j ω μ0 μr / ρ)`；单位长度每层损耗
  `p_layer' = w/ρ ∫_0^t |J(y)|² dy`（引擎 `p_ac_w_per_m`，已含 DC+趋肤+邻近效应），
  `p_dc' = I² ρ/(w t)`。闭合条件 `sum(I/w)=0`。输出：
  - 每层 `R_dc' = ρ/(w t)` [Ω/m]、`R_dc,per_turn = R_dc' * l_turn`、`R_dc,layer = turns*R_dc,per_turn`、`R_ac,layer = F_R,layer*R_dc,layer`；
  - `P_cu = Σ p_layer' * l_turn`；`F_R,total = P_cu / P_dc`；
  - `r_dc' = R_dc'`（summary `r_dc_ohm_per_m` / `r_dc_per_turn_ohm`）；等效电阻 `R_dc,eff=P_dc/I_ref²`、`R_ac,eff=P_cu/I_ref²`，`I_ref` 优先取原边 RMS 电流（否则 `max|I_layer|`），并记录 `i_ref_source`。
- 经典回退总铜损：`P_cu ≈ F_R(m=层数) * P_dc`；`P_dc` 由逐层 `turns*I_layer²*R_dc,per_turn` 或两端 RMS/总匝数/并联数求得。

### 2.3 谐波与非正弦波

- 输入二选一（同时给出报错）：
  1. 显式谱 `{h: I_rms_h, ...}`（键 `h` 为正整数；可选 `h=0` 或 `dc_current_a` 作为独立 DC；可选 `i_rms_total_a` 作 Parseval/RMS 校验；`h=1` 必须存在且非零作为缩放基波）。支持 `{"components": {...}, "i_rms_total_a": ...}` 包装。
  2. 显式波形参数（`current_waveform`/`waveform_params`/`waveform` 对象）：
     - 矩形：`type="rectangular"`, `i_amplitude_a`, `duty` (0<D≤1), `max_harmonic`（默认 100）。
       `I_dc = A·D`，`I_h,rms = √2·A·|sin(π h D)|/(π h)`。
     - 梯形：`type="trapezoidal"`, `i_amplitude_a`, `duty`（总导通底宽含上升/下降）, `rise_time_s` 或 `rise_time_fraction`（`tr=rise_time_s*f`，`2tr≤D`）：
       `I_dc = A·(D - tr)`，
       `I_h,rms = √2·A·|sin(π h tr)·sin(π h (D-tr))| / (π² h² tr)`（tr→0 退化为矩形）。
       时域 RMS：矩形 `A√D`；梯形 `A√(D - 4tr/3)`。
- 缺省：两者都未给时，只做**正弦基波假设**（归一化 `I_1=1`, `I_dc=0`, THD=0），`harmonics.source="assumed_sinusoidal_fundamental"`, `assumed_sinusoidal=True`，并写 warning/status `WARN`；不编造波形或谐波。
- Parseval/RMS：
  - 显式谱有 `i_rms_total_a` 时校验 `sqrt(I_dc² + Σ_{h≥1} I_h²)`，相对误差 > `parseval_tolerance_rel`（默认 `1e-3`）抛 `ValueError`；无声明总 RMS 时 `parseval.checked=False, consistent=None`。
  - 显式波形用解析时域 RMS 对比截断谐波 RMS，报告 `relative_error`、`tail_energy_fraction`、`truncated_at_max_harmonic`；默认容差 0.02，超差给 warning。
- 损耗：
  - 设 `s_h = I_h / I_1`，`s_dc = I_dc / I_1`；项目层电流作为基波基准，按 `s_h` 缩放各层电流。层解析路径对每个 `h` 调用 `foil_layer_sequence_loss` 于 `h·f`（`h=1` 复用基波结果），每层、总损耗为 `s_h²` 倍；DC 损耗单独 `s_dc²·P_dc,base`。
  - 经典回退路径调用 `dowell_harmonic_loss(r_dc_ohm=P_dc, harmonics=[(h,s_h)], fundamental_hz=f, m_layers=... )`，再单独加 DC `s_dc²·P_dc`。
  - 输出 `components` 每行 `h, frequency_hz, i_rms_a, scale_relative_to_fundamental, f_r_effective, loss_w, loss_share, method`；`dc` 单独；`thd_percent = 100·sqrt(Σ_{h≥2} I_h²)/I_1`；`total_copper_loss_w` 含 DC，`harmonic_only_copper_loss_w` 不含 DC；层解析时逐层附 `p_harmonic_total_w`, `f_r_harmonic_effective`, `p_harmonic_excess_w`。
  - `summary.p_cu_total_w`/`f_r_total` 保持基波频率结果；谐波加权总铜损在 `summary.p_cu_harmonic_total_w`（别名 `p_cu_with_harmonics_w`）和 `harmonics.total_copper_loss_w`，避免概念混淆。

### 2.4 磁芯损耗（与铜损分开）

- 仅经典正弦 Steinmetz：`P_v = k f^α B_pk^β [W/m³]`，`P_core = P_v · V_e`。
- 优先显式 `core.steinmetz`（SI `k/α/β`；若 `unit_note` 明示 kHz/mT/mW/cm³ 等非 SI 单位则拒绝，不做隐式换算）；否则按 `core.material` 只读查询 v013（需显式 `b_pk_t`, `temperature_c`, `ve_m3`, 频率；无默认材料/温度；越界被拒绝，除非显式 `allow_extrapolation=True` 且仍为 UNVERIFIED/extrapolation）。
- `summary.p_cu_total_w` 不含磁芯损耗；`summary.core_loss_w` 单独；仅当二者都有值时给 `total_copper_plus_core_w`。`core.status` 取值 `NOT_PROVIDED`/`UNVERIFIED`/`COMPUTED_ANALYTICAL`/`COMPUTED_MATERIAL_RECORD`/`COMPUTED_WITH_EXTRAPOLATION`。

### 2.5 气隙边缘效应

- 经典 Dowell 1-D **没有气隙参数**；仅给定 `gap_m` 时：`gap.status="NOT_APPLIED_NO_VALIDATED_MODEL"`，`applied=False`，`f_r_gap_adjusted=None`，`p_cu_gap_adjusted_w=None`，warning 明示未建模，主 `f_r_total`/`p_cu_total_w` 不变。
- 只有提供显式、带来源的敏感性参数才计算（仍标 `UNVERIFIED_SENSITIVITY_ONLY`，不是已验证修正）：
  ```json
  "gap_correction": {
    "model": "explicit_linear_sensitivity",
    "source": "可追溯文献/实验来源",
    "coefficient_per_m": 10.0,
    "reference_gap_m": 0.0
  }
  ```
  公式：`F_R,adj = F_R · [1 + coefficient_per_m·(gap_m - reference_gap_m)]`，`P_cu,adj = P_cu · factor`；要求 source 非空、factor>0，否则不应用/报错。输出仅写到 `gap` 和 `summary.f_r_gap_adjusted`/`p_cu_gap_adjusted_w`，不覆盖主结果。
- 设计建议（定性、未验证）：分布式/阶梯气隙、气隙远离绕组窗口、增加箔片到气隙边缘间距/屏蔽、交错层序；3-D 端部、过孔、有限宽、气隙边缘磁场、磁芯交互必须用 FEMM/Maxwell/实验验证。

## 3. 外部只读对照（L1 vs 既有 L2/L3）

全部只读，不新运行求解器，不修改既有产物；所有对照行 `solver_invoked=False`、`hardware="NOT_RELEASED"`。

| 来源文件 | 提取内容 | 数据层级 | 选择/说明 |
|---|---|---|---|
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | 4 层 10×0.5 mm、100/400 kHz、block/interleaved 的 fine-mesh solved case | 存量 **L2 FEMM 2-D AC** vs **L1 Dowell 1-D** 重算 | 取 `role=primary/secondary_frequency` fine；coarse mesh-check 过滤（其结论在 V0.1.6 汇总中） |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | 400 kHz 最细铜网格 0.012 mm + 标准空气网格 0.25 mm 的 block/interleaved | 存量 **L2 FEMM 2-D AC** vs L1 重算 | 只取最细铜网格/标准空气网格，pinned 选择记录在 `comparison_summary.sources` |
| `artifacts/experiments/PM020-20261229-01a2c024/foil/comparison.json`（缺失时回退 `matrix.csv`） | 20×5×0.5 mm 单箔 100/400 kHz：FEMM（L2）与存量 Maxwell（L3，`UNVERIFIED_LIVE`） | 存量 **L2/L3** vs 产物中 `dowell_symmetric` L1 单箔对称参考 | 同时用 `dowell_foil_factor(m=1)` 重算单面参考并与 `one_sided_reference` 交叉核对；几何由 `dc_ohm` 校验（ρ=1/58e6, L=0.02, w=0.005, t=0.0005） |
| `artifacts/validation/dowell_vs_femm_multilayer_v016.json` | V0.1.6 已知结论汇总（6 case signed/abs 误差、FEMM<Dowell、层序同向） | 既有 **L1 vs L2** 只读再分析 | 写入 `comparison_summary.known_validation_v016` 并进入 `limitations` |

- 误差约定：`signed_rel_error = (external - Dowell)/Dowell`；负值表示 Dowell 高于外部结果。每行带 `reference_data_tier`, `external_data_tier`, `consistency`, `project_condition_match`, `project_mismatch_reason`。
- 已知 V0.1.6 结论：6/6 四层 case 中 FEMM 2-D 总 `F_R` 低于 Dowell 1-D 闭式窗口参考，signed 范围约 `-29.89%…-16.06%`（均值 `-23.12%`）；block/interleaved 在两种模型中均同向（`interleaved < block`），但 FEMM 的交错收益较小。该对照是模型形式差异，不是求解器误差、不是实验验证，也不声称已由场分布验证其解释。
- 缺失/损坏/字段不全的文件或 case：写入 `comparison_skips`（`kind=file_missing/file_unreadable/unsolved_case/missing_fields/reference_mismatch/no_comparable_cases/project_mismatch`）并跳过，不阻塞主铜损计算；当前项目条件与参考 case 不匹配时，参考行仍标 `project_condition_match=False` 并记录 project_mismatch skip，不冒充同条件匹配。
- `comparison_table` 为 UI 用扁平列；完整行在 `comparisons`；来源 SHA-256 记录在 `comparison_summary.sources`。

## 4. 测试

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
cd PlanarMag-Design-OS
python -m unittest tests.test_studio_loss_analyzer -v
```

覆盖：4 层 SPPS/PSSP/PSPS/PPSS 方向、6/8/16 层与 `SPPS×N` 展开、频率/铜厚单调性、高 Δ 稳定性、显式谐波叠加/Parseval/DC/THD/层总量、矩形/梯形解析傅里叶与 Parseval 截断、缺谐波正弦假设、缺输入/多匝回退 UNVERIFIED、demo 项目实测、气隙 warning 与来源敏感性、核心损耗显式/材料记录、既有 FEMM v015/v017/PM020/v016 对照与缺失/损坏跳过、非法输入拒绝、JSON 序列化、socket/subprocess 禁用下无求解器/RPC。实际运行结果与日志见 `artifacts/v1_studio/subagents/T09/report.md`。

## 5. 关键限制与未验证项

1. **1-D 无限宽箔片**：Dowell（层解析与闭式）假设无限宽、均匀线性材料、纯切向 H、每谐波频率正弦稳态、闭合 1-D 磁窗；不含有限宽边缘拥挤、端部/端接/过孔/焊盘/接触、3-D 电流拥挤、气隙边缘场、磁芯交互、温度反馈。既有四层 FEMM 2-D 总 F_R 低于 Dowell 16–30%，说明 1-D 值不可当精确预测。
2. **层序**：只有每层 1 匝、安匝闭合等约定满足才用层解析；多匝/并联不匹配/电流不闭合回退为经典保守块 `m=层数`，整体 UNVERIFIED；回退值不能用于比较层序优劣。
3. **谐波**：显式谱/波形按共同归一化形状缩放所有层（不区分原/副边不同谐波谱与相位）；默认只假设正弦基波；矩形/梯形为显式用户参数，截断谐波会留下 Parseval 尾部残差并披露。
4. **气隙**：`gap_m` 单独不参与计算；线性敏感性参数仅为用户/文献显式输入的研究敏感性，不是经验证的 fringe 修正；3-D 端部、过孔、有限宽、气隙边缘场需 FEMM/Maxwell/实验。
5. **磁芯**：经典正弦 Steinmetz 独立于铜损；无 iGSE/直流偏置/波形/磁芯形状因子/热耦合；缺 B_pk/温度/体积或材料域外时 UNVERIFIED，不外推。
6. **对照范围**：v015/v017 仅限 4 层 10×0.5 mm、100/400 kHz、规定网格/空气盒；PM020 仅限 20×5×0.5 mm 单箔 100/400 kHz；Maxwell 参考状态为存量 `UNVERIFIED_LIVE`；所有对照不代表通用设计规则、代理模型训练数据或实验验证。硬件始终 **NOT_RELEASED**。
