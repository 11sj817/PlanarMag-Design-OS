# FBW-open ANSYS Maxwell SolidLoss 扫频外部参考：趋势与可用性分析（V0.1.7）

- 分析 ID：`fbw_external_trends_v017`；schema：`fbw-external-trends-v017`
- **证据状态**：`UNVERIFIED_EXTERNAL_REFERENCE`（第三方外部参考，**不是** PM-DOS 求解/验证）；分析状态：`EXTERNAL_TREND_ANALYSIS_ONLY_NOT_VALIDATION`；硬件：`NOT_RELEASED`
- 范围：只读、离线；未运行 Maxwell/FEMM/任何求解器、未联网、未修改源外部数据。

## 1. 输入与 SHA-256

| 输入 | 相对路径 | pin SHA-256 (前 16) | 实算 (前 16) | 核对 |
|---|---|---|---|---|
| manifest | `datasets/external/planar3d_benchmarks_v015.json` | 1f44ebd08c3238b0… | 1f44ebd08c3238b0… | PASS |
| FBW .tab | `planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab` | 28bda646353182b8… | 28bda646353182b8… | PASS |
| INT .tab | `planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab` | 81b4cdeeafb10fae… | 81b4cdeeafb10fae… | PASS |
| data README | `planar3d/sources/FBW-open/data_README.md` | 2a5913d6e3f8aa43… | 2a5913d6e3f8aa43… | PASS |

- 来源：`woutershans/FBW-open` @ `252c7c85dabcaf6904393ac2c2ddeb6680109f31`，许可证 `MIT`，manifest 检索时间 `2026-12-28T12:39:44Z`，证据类型 `FEM_SIMULATION_EXTERNAL_UNSPECIFIED_DIMENSION`。
- README 证据行：L11（`ansys_` = ANSYS Maxwell / Simplorer FEA）；L21 / L22（FBW / INT winding AC loss vs frequency + copper thickness）。
- manifest 上下文与 48 条结构化选取点已逐条回查原始表：48 条，0 不一致；完整性状态 `PASS_WITH_NOTES`。

## 2. 数据形态与一致性

| 表 | 数值行 | oz | 点/oz | 频率 kHz | SolidLoss 最小 W | SolidLoss 最大 W |
|---|---|---|---|---|---|---|
| FBW | 858 | 1–6 | 143 | 0.2–10000 | 1.067960 @ 6oz/1.852kHz | 6.721232 @ 1oz/1e+04kHz |
| INT | 858 | 1–6 | 143 | 0.2–10000 | 1.166524 @ 6oz/1.262kHz | 10.034374 @ 2oz/1e+04kHz |

- 点数/缺失：两表各 `858` 行（`143` 点/oz × 6 oz），无缺失单元、无非有限/非正/重复 `(oz,f)`；FBW/INT 频率网格完全一致且严格递增。
- 网格形状：中位 log10 步长 `0.03333333`（约 30.0 点/十倍频），139/142 个区间规则；不规则区间：928.318→1000 kHz (log10 step 0.032303); 1000→1002.37 kHz (log10 step 0.001030); 9283.18→10000 kHz (log10 step 0.032303)。
- 异常提示：1000.0→1002.374467 kHz 仅相差 0.2374%（近重复 1 MHz 点）；未发现缺失行，但这些是网格/数据模式说明，不影响行数核对。

异常/备注（详见 JSON `integrity.anomalies`）：
- `AN-01` [FREQUENCY_GRID_IRREGULARITY]：Grid is not uniformly 30 points/decade: three intervals differ from the median log-step, including the near-duplicate pair 1000.0 and 1002.37446725455 kHz.
- `AN-02` [SHALLOW_LOW_FREQUENCY_LOSS_DIP]：Every curve dips by 0.055-0.070% from 0.2 kHz to a single local minimum at 1.26-3.70 kHz, then rises strictly to 10 MHz; data are not frequency-monotonic over the full sweep.
- `AN-03` [SMALL_P_TIMES_OZ_DRIFT_AT_LOW_FREQUENCY]：At 0.2 kHz P*oz is not exactly constant across copper weights: it rises slightly from oz1 to oz6 in both tables.
- `AN-04` [FBW_1OZ_HIGH_FREQUENCY_OUTLIER]：At 10 MHz FBW 1 oz loss is above all thicker FBW entries (and above the 2-6 oz cluster), unlike the fixed-current 1-D plateau expectation and unlike INT where 1 oz is below the 2-6 oz cluster.
- `AN-05` [NONCONSTANT_BUT_TINY_RATIO_AT_0P2KHZ]：INT/FBW at 0.2 kHz is numerically nonconstant and strictly increasing with oz, matching the V0.1.6 rounded range 1.0915-1.0922, but its total span is only 0.0578% of the mean.

## 3. 频率趋势：低频浅谷、高频幂律斜率

每条曲线并非全频段严格单调：所有 12 条曲线各有 1 个局部极小值，随后严格上升至 10 MHz。

| 表 | oz | P@0.2kHz W | Pmin W | f_min kHz | 低于首点 % | P@10MHz W | P10/P0 | 拐点 | 谷后严格升 |
|---|---|---|---|---|---|---|---|---|---|
| FBW | 1 | 6.370358 | 6.366367 | 3.6957 | 0.0626 | 6.721232 | 1.05508 | 1 (local_min) | 是 |
| FBW | 2 | 3.197604 | 3.195560 | 2.7187 | 0.0639 | 4.750769 | 1.48573 | 1 (local_min) | 是 |
| FBW | 3 | 2.134532 | 2.133138 | 2.5179 | 0.0653 | 4.932488 | 2.31081 | 1 (local_min) | 是 |
| FBW | 4 | 1.601963 | 1.600894 | 2.1596 | 0.0667 | 5.071923 | 3.16607 | 1 (local_min) | 是 |
| FBW | 5 | 1.282090 | 1.281216 | 2 | 0.0682 | 5.065556 | 3.95101 | 1 (local_min) | 是 |
| FBW | 6 | 1.068704 | 1.067960 | 1.8522 | 0.0696 | 5.057408 | 4.73228 | 1 (local_min) | 是 |
| INT | 1 | 6.953522 | 6.949697 | 2.7187 | 0.0550 | 9.264936 | 1.33241 | 1 (local_min) | 是 |
| INT | 2 | 3.491557 | 3.489611 | 2.1596 | 0.0557 | 10.034374 | 2.87390 | 1 (local_min) | 是 |
| INT | 3 | 2.331028 | 2.329709 | 1.7154 | 0.0566 | 10.010831 | 4.29460 | 1 (local_min) | 是 |
| INT | 4 | 1.749531 | 1.748526 | 1.5887 | 0.0574 | 10.007009 | 5.71982 | 1 (local_min) | 是 |
| INT | 5 | 1.400238 | 1.399423 | 1.3626 | 0.0582 | 10.010867 | 7.14941 | 1 (local_min) | 是 |
| INT | 6 | 1.167211 | 1.166524 | 1.2619 | 0.0589 | 10.010838 | 8.57672 | 1 (local_min) | 是 |

分频段 OLS 幂律拟合 `P_w ≈ A·(f_kHz)^s`（斜率 s；每格为 s / R²）：

| 表 | oz | low_0p2_2khz | low_2_20khz | mid_20_200khz | mid_200_1000khz | high_1_10mhz | high_2_10mhz |
|---|---|---|---|---|---|---|---|
| FBW | 1 | -0.0002 / 0.753 | +0.0000 / 0.769 | +0.0001 / 0.908 | +0.0006 / 0.905 | +0.0184 / 0.789 | +0.0287 / 0.881 |
| FBW | 2 | -0.0002 / 0.752 | +0.0000 / 0.897 | +0.0002 / 0.825 | +0.0054 / 0.870 | +0.1512 / 0.874 | +0.2181 / 0.946 |
| FBW | 3 | -0.0002 / 0.750 | +0.0000 / 0.882 | +0.0008 / 0.783 | +0.0238 / 0.873 | +0.3373 / 0.941 | +0.4405 / 0.981 |
| FBW | 4 | -0.0002 / 0.748 | +0.0000 / 0.839 | +0.0022 / 0.770 | +0.0635 / 0.894 | +0.4663 / 0.982 | +0.5445 / 0.998 |
| FBW | 5 | -0.0002 / 0.746 | +0.0001 / 0.805 | +0.0051 / 0.767 | +0.1227 / 0.919 | +0.5222 / 0.997 | +0.5470 / 0.999 |
| FBW | 6 | -0.0002 / 0.743 | +0.0001 / 0.785 | +0.0101 / 0.770 | +0.1939 / 0.940 | +0.5351 / 0.999 | +0.5222 / 0.999 |
| INT | 1 | -0.0002 / 0.752 | +0.0000 / 0.880 | +0.0001 / 0.894 | +0.0024 / 0.871 | +0.1022 / 0.806 | +0.1578 / 0.900 |
| INT | 2 | -0.0002 / 0.748 | +0.0000 / 0.924 | +0.0010 / 0.782 | +0.0324 / 0.864 | +0.4522 / 0.971 | +0.5494 / 0.998 |
| INT | 3 | -0.0002 / 0.742 | +0.0001 / 0.867 | +0.0045 / 0.764 | +0.1367 / 0.892 | +0.5398 / 0.999 | +0.5227 / 0.998 |
| INT | 4 | -0.0002 / 0.735 | +0.0002 / 0.811 | +0.0136 / 0.764 | +0.3048 / 0.937 | +0.5187 / 0.998 | +0.4920 / 1.000 |
| INT | 5 | -0.0002 / 0.725 | +0.0004 / 0.783 | +0.0318 / 0.771 | +0.4574 / 0.976 | +0.4992 / 1.000 | +0.4912 / 1.000 |
| INT | 6 | -0.0002 / 0.709 | +0.0007 / 0.770 | +0.0617 / 0.786 | +0.5430 / 0.995 | +0.4935 / 1.000 | +0.4927 / 1.000 |

- 低频段（0.2–2 kHz）斜率约 `-0.0002`、R²≈0.71–0.75，仅反映约 0.06% 的平滑浅谷；单一幂律在含谷底的低频段不是好的物理模型。
- 高频段斜率随铜厚增大：2–10 MHz OLS 斜率 FBW 为 1oz=0.029, 2oz=0.218, 3oz=0.440, 4oz=0.545, 5oz=0.547, 6oz=0.522；INT 为 1oz=0.158, 2oz=0.549, 3oz=0.523, 4oz=0.492, 5oz=0.491, 6oz=0.493。
- 厚铜子集接近强趋肤极限的 √f 斜率 0.5（如 FBW 5–6 oz、INT 2–6 oz），但 FBW 1–3 oz 与 INT 1 oz 明显更平；这只是无量纲方向对照，不用于反推几何或层数。

## 4. 铜厚趋势：低频反比、归一化上升、最优铜厚随频率变薄

`oz` 仅作有序厚度代理，不做 oz→µm 换算。固定频率下 `P_w ≈ A·oz^b` 的拟合指数 b：

| 频率 kHz | FBW b | FBW R² | FBW 最小oz | FBW 最大oz | INT b | INT R² | INT 最小oz | INT 最大oz |
|---|---|---|---|---|---|---|---|---|
| 0.2 | -0.9964 | 1.0000 | 6oz | 1oz | -0.9961 | 1.0000 | 6oz | 1oz |
| 2 | -0.9964 | 1.0000 | 6oz | 1oz | -0.9961 | 1.0000 | 6oz | 1oz |
| 20 | -0.9963 | 1.0000 | 6oz | 1oz | -0.9951 | 1.0000 | 6oz | 1oz |
| 100.237 | -0.9929 | 1.0000 | 6oz | 1oz | -0.9734 | 0.9997 | 6oz | 1oz |
| 200 | -0.9831 | 0.9999 | 6oz | 1oz | -0.9151 | 0.9954 | 6oz | 1oz |
| 1000 | -0.8208 | 0.9820 | 6oz | 1oz | -0.4291 | 0.7503 | 3oz | 1oz |
| 2000 | -0.6226 | 0.9123 | 5oz | 1oz | -0.2117 | 0.5315 | 3oz | 1oz |
| 10000 | -0.1298 | 0.4703 | 2oz | 1oz | +0.0382 | 0.6339 | 1oz | 2oz |

- FBW 在 0.2 kHz 的 `P·oz` 从 oz1 到 oz6 漂移 `+0.657%`；虽近似 1/oz，但并非理想常数。
- INT 在 0.2 kHz 的 `P·oz` 从 oz1 到 oz6 漂移 `+0.715%`；虽近似 1/oz，但并非理想常数。
- 10 MHz 相对首点归一化上升 `P(10MHz)/P(0.2kHz)` 随铜厚严格单调增大：
  - FBW: 1oz=1.0551, 2oz=1.4857, 3oz=2.3108, 4oz=3.1661, 5oz=3.9510, 6oz=4.7323
  - INT: 1oz=1.3324, 2oz=2.8739, 3oz=4.2946, 4oz=5.7198, 5oz=7.1494, 6oz=8.5767

| 表 | 从该频率起 kHz | 原始损耗最小 oz |
|---|---|---|
| FBW | 0.2 | 6 oz |
| FBW | 1588.66 | 5 oz |
| FBW | 2517.85 | 4 oz |
| FBW | 3990.52 | 3 oz |
| FBW | 8597.32 | 2 oz |
| INT | 0.2 | 6 oz |
| INT | 399.052 | 5 oz |
| INT | 632.456 | 4 oz |
| INT | 1000 | 3 oz |
| INT | 2159.55 | 2 oz |
| INT | 6829.1 | 1 oz |

| oz | FBW P@10MHz W | FBW P10/P0 | INT P@10MHz W | INT P10/P0 | R(10MHz)=INT/FBW |
|---|---|---|---|---|---|
| 1 | 6.721232 | 1.0551 | 9.264936 | 1.3324 | 1.37846 |
| 2 | 4.750769 | 1.4857 | 10.034374 | 2.8739 | 2.11216 |
| 3 | 4.932488 | 2.3108 | 10.010831 | 4.2946 | 2.02957 |
| 4 | 5.071923 | 3.1661 | 10.007009 | 5.7198 | 1.97302 |
| 5 | 5.065556 | 3.9510 | 10.010867 | 7.1494 | 1.97626 |
| 6 | 5.057408 | 4.7323 | 10.010838 | 8.5767 | 1.97944 |

- 10 MHz 原始损耗：FBW 2–6 oz 极差仅 6.760%，但 FBW 1 oz 高于 6 oz `+32.90%`（高于全 oz 最小 +41.48%）；INT 2–6 oz 极差 `0.273%`，1 oz 低于 6 oz `-7.45%`。

## 5. FBW vs INT 比值 `R = INT/FBW`（同表列 oz 与频率逐点相除）

### 5.1 0.2 kHz 比值核查（V0.1.6 观察 1.0915–1.0922）

| oz | R(0.2 kHz) | 相对最小增量 |
|---|---|---|
| 1 | 1.091543 | +0.000000 |
| 2 | 1.091929 | +0.000386 |
| 3 | 1.092056 | +0.000512 |
| 4 | 1.092117 | +0.000574 |
| 5 | 1.092152 | +0.000609 |
| 6 | 1.092174 | +0.000631 |

- 数值上**非常数**：1.091543–1.092174，随 oz 严格递增；四舍五入到 4 位为 `[1.0915, 1.0922]`，与 V0.1.6 的 `[1.0915, 1.0922]` 一致（`True`）。
- 幅度：绝对极差 `0.000631082`，仅为均值的 `0.0578%`（max/min−1 = `0.0578%`）；无误差棒，因此“非零”可确认，但其物理显著性**不可判定**。

### 5.2 随频率与铜厚的变化

| 频率 kHz | oz1..6 的 R | min | max | 跨 oz 极差 (max/min−1) | min/max 所在 oz |
|---|---|---|---|---|---|
| 0.2 | 1.0915 / 1.0919 / 1.0921 / 1.0921 / 1.0922 / 1.0922 | 1.091543 | 1.092174 | 0.058% | 1/6 |
| 100.237 | 1.0917 / 1.0927 / 1.0953 / 1.1018 / 1.1152 / 1.1390 | 1.091744 | 1.139042 | 4.332% | 1/6 |
| 1000 | 1.0955 / 1.1490 / 1.3413 / 1.6663 / 1.9629 / 2.1174 | 1.095480 | 2.117353 | 93.281% | 1/6 |
| 10000 | 1.3785 / 2.1122 / 2.0296 / 1.9730 / 1.9763 / 1.9794 | 1.378458 | 2.112158 | 53.226% | 1/2 |

| oz | R@0.2kHz | R 最小@kHz | R 最大@kHz | R@10MHz | R10M/R0.2 | Spearman(f,R) |
|---|---|---|---|---|---|---|
| 1 | 1.091543 | 1.091543 @ 0.2 | 1.378458 @ 1e+04 | 1.37846 | 1.2629 | 1.0000 |
| 2 | 1.091929 | 1.091929 @ 0.2 | 2.112158 @ 1e+04 | 2.11216 | 1.9343 | 1.0000 |
| 3 | 1.092056 | 1.092056 @ 0.2 | 2.136107 @ 5024 | 2.02957 | 1.8585 | 0.9983 |
| 4 | 1.092117 | 1.092117 @ 0.2 | 2.142293 @ 2936 | 1.97302 | 1.8066 | 0.9922 |
| 5 | 1.092152 | 1.092152 @ 0.2 | 2.145540 @ 1852 | 1.97626 | 1.8095 | 0.9834 |
| 6 | 1.092174 | 1.092174 @ 0.2 | 2.147249 @ 1262 | 1.97944 | 1.8124 | 0.9706 |

- 全表范围：`1.091543`（oz 1，0.2 kHz）至 `2.147249`（oz 6，1261.91 kHz），max/min−1 = `96.72%`。
- 随频率：每个 oz 的最小 R 都出现在 0.2 kHz，Spearman ρ(f,R) 为 oz1=1.0000, oz2=1.0000, oz3=0.9983, oz4=0.9922, oz5=0.9834, oz6=0.9706；10 MHz/0.2 kHz 的 R 上升倍数为 oz1=1.263, oz2=1.934, oz3=1.858, oz4=1.807, oz5=1.810, oz6=1.812。
- 随铜厚：0.2 kHz 变化极小；随频率升高跨 oz 差异扩大，最大跨 oz 极差 95.62%（1261.91 kHz，oz 1 min / oz 6 max）；10 MHz 时 oz 排序非单调（oz2 最大）。

## 6. 与 1-D Dowell / 对称板理论的无量纲形状对比（非验证）

状态：`DIMENSIONLESS_QUALITATIVE_TREND_COMPARISON_ONLY_NOT_VALIDATION`；未做 oz→厚度或 kHz→Δ 映射，未做绝对验证，不声称 FEMM/Maxwell L3 复现。

`Delta = h/delta`；`dowell_m*_fr` 为 `dowell_foil_factor` 的无量纲 `F_R`；`sym_slab_fr = Re[(z/2)coth(z/2)]`（两侧 ±K/2 场）。`raw shape = F_R/Delta` 与固定电流下单位厚度基准的原始损耗成正比：

| Δ | Dowell m=1 F_R | Dowell m=2 F_R | Dowell m=4 F_R | 对称板 F_R | m=2 F_R/Δ | 对称板 F_R/Δ |
|---|---|---|---|---|---|---|
| 0.1 | 1.00001 | 1.00004 | 1.00018 | 1.00000 | 10.0004 | 10.0000 |
| 0.3 | 1.00072 | 1.00342 | 1.01422 | 1.00004 | 3.3447 | 3.3335 |
| 1 | 1.08564 | 1.40601 | 2.68750 | 1.00554 | 1.4060 | 1.0055 |
| 3 | 3.01014 | 9.53830 | 35.65096 | 1.37809 | 3.1794 | 0.4594 |
| 10 | 10.00000 | 30.00251 | 110.01256 | 4.99937 | 3.0003 | 0.4999 |
| 30 | 30.00000 | 90.00000 | 330.00000 | 15.00000 | 3.0000 | 0.5000 |

- 无量纲性质：`F_R` 随 Δ 严格增大（所有考察模型）；高 Δ 时 Dowell F_R/Δ → 1 (m=1)、3 (m=2)、11 (m=4)，对称板 → 0.5，均对应 F_R∝√f 的强趋肤斜率 0.5。
- 固定电流原始损耗形状 `F_R/Δ` 的极小值位置：Dowell m=1 Δ≈1.580（很浅）、m=2 Δ≈0.963、m=4 Δ≈0.662，对称板 Δ≈3.128。因此频率升高（δ 减小）时最优厚度向薄铜移动。

**`C1` low_frequency_inverse_thickness_scaling — `DIRECTIONALLY_CONSISTENT`**
- 数据观察（外部表）：At 0.2 kHz, log-log exponent vs oz: FBW -0.9964 (R2 0.999999), INT -0.9961 (R2 0.999999); P(1oz)/P(6oz) = 5.9608 (FBW) / 5.9574 (INT). Residual P*oz drift oz1->oz6: +0.657% (FBW), +0.715% (INT).
- 1-D 期望（无量纲）：1-D DC limit (Delta<<1): F_R -> 1 and fixed-current loss rho*L*I^2/(w*h) scales as h^-1 (oz^-1), so thicker copper lowers raw loss; ideal 1-D DC scaling keeps P*oz constant.
- 说明：Inverse-thickness direction agrees; the small P*oz drift is not explained by ideal 1-D DC scaling and its cause is undecidable.

**`C2` normalized_ac_penalty_increases_with_copper_weight — `DIRECTIONALLY_CONSISTENT`**
- 数据观察（外部表）：Normalized rise P(f)/P(0.2 kHz) at 10 MHz is strictly increasing with oz: FBW 1oz=1.0551, 2oz=1.4857, 3oz=2.3108, 4oz=3.1661, 5oz=3.9510, 6oz=4.7323; INT 1oz=1.3324, 2oz=2.8739, 3oz=4.2946, 4oz=5.7198, 5oz=7.1494, 6oz=8.5767.
- 1-D 期望（无量纲）：At fixed frequency and current, Dowell F_R(Delta) and symmetric-slab F_R(Delta) are strictly increasing with Delta = h/skin_depth; thicker copper therefore has a larger relative AC penalty.
- 说明：Ordinal direction agrees for both tables; magnitudes are not mapped because absolute thickness/frequency-to-Delta scale is unknown.

**`C3` minimum_raw_loss_copper_weight_shifts_thinner_with_frequency — `DIRECTIONALLY_CONSISTENT_ORDINAL_ONLY`**
- 数据观察（外部表）：Best (minimum raw SolidLoss) oz transitions: FBW 6oz@0.2kHz -> 5oz@1588.66kHz -> 4oz@2517.85kHz -> 3oz@3990.52kHz -> 2oz@8597.32kHz; INT 6oz@0.2kHz -> 5oz@399.052kHz -> 4oz@632.456kHz -> 3oz@1000kHz -> 2oz@2159.55kHz -> 1oz@6829.1kHz. At 10 MHz best oz is FBW 2oz and INT 1oz.
- 1-D 期望（无量纲）：For fixed current, the fixed-frequency raw-loss shape F_R(Delta)/Delta has an interior minimum at finite Delta (Dowell m=1: 1.580, m=2: 0.963, m=4: 0.662; symmetric slab: 3.128). As f rises, Delta=h/delta(f) rises, so the loss-minimising thickness shifts thinner roughly as f^-1/2.
- 说明：Transition ordering agrees qualitatively with Dowell-type proximity/plateau behaviour; absolute transition frequencies are not predicted because Delta(kHz,oz) is not mapped. Slab/m=1 minima are shallow.

**`C4` high_frequency_power_law_slope — `PARTIALLY_CONSISTENT`**
- 数据观察（外部表）：OLS slopes over 2-10 MHz (FBW): 1oz=0.029, 2oz=0.218, 3oz=0.440, 4oz=0.545, 5oz=0.547, 6oz=0.522; (INT): 1oz=0.158, 2oz=0.549, 3oz=0.523, 4oz=0.492, 5oz=0.491, 6oz=0.493. 1-10 MHz slopes (FBW): 1oz=0.018, 2oz=0.151, 3oz=0.337, 4oz=0.466, 5oz=0.522, 6oz=0.535; (INT): 1oz=0.102, 2oz=0.452, 3oz=0.540, 4oz=0.519, 5oz=0.499, 6oz=0.493.
- 1-D 期望（无量纲）：In the strong-skin limit (Delta>>1) both Dowell and symmetric-slab F_R scale as Delta ~ sqrt(f), so the log-log frequency slope approaches 0.5 for every thickness; finite-Delta curves are flatter.
- 说明：Thicker-copper subsets sit near 0.5 (FBW 5-6 oz; INT 2-6 oz at 2-10 MHz) which is directionally consistent, but FBW 1-3 oz and INT 1 oz are far below 0.5 and no Delta scale is available to check whether that is finite-Delta behaviour or another effect.

**`C5` high_frequency_raw_loss_plateau_across_thickness — `MIXED_INT_PARTIAL_CONSISTENT_FBW_OZ1_NOT_EXPLAINED`**
- 数据观察（外部表）：At 10 MHz, INT 2-6 oz span 0.273% (1 oz is 7.45% below 6 oz); FBW 2-6 oz span 6.760% while FBW 1 oz is +32.90% vs 6 oz and +41.48% vs the all-oz minimum. 10 MHz raw SolidLoss by oz: FBW 1oz=6.7212, 2oz=4.7508, 3oz=4.9325, 4oz=5.0719, 5oz=5.0656, 6oz=5.0574 W; INT 1oz=9.2649, 2oz=10.0344, 3oz=10.0108, 4oz=10.0070, 5oz=10.0109, 6oz=10.0108 W.
- 1-D 期望（无量纲）：At fixed current, strong-skin loss becomes independent of thickness (P ~ I^2*rho*L*C/(w*delta) ~ sqrt(f)); thinner foils not yet asymptotic should sit at or below the plateau, not above it.
- 说明：INT 2-6 oz plateau with 1 oz below is directionally consistent; the FBW 1 oz value above all thicker foils is not explained by simple fixed-current 1-D thickness scaling. Cause is undecidable (undocumented geometry/excitation/2-D/3-D effects possible).

**`C6` frequency_monotonicity_and_low_band_dip — `SMALL_SYSTEMATIC_DEVIATION_FROM_SIMPLE_1D`**
- 数据观察（外部表）：All 12 curves have exactly one local minimum at 1.262-3.696 kHz and then rise strictly to 10 MHz; dip below the 0.2 kHz value is 0.0626-0.0696% (FBW) and 0.0550-0.0589% (INT).
- 1-D 期望（无量纲）：At fixed thickness, Dowell/symmetric-slab F_R increases monotonically with frequency from its DC value; no low-frequency loss dip is predicted.
- 说明：The dip is shallow (0.06-0.07%) and systematic across all curves; because no mesh/tolerance metadata exist, physics vs numerical/solver effects cannot be distinguished.

**`C7` fbw_vs_int_relative_frequency_rise — `DESCRIPTIVE_ONLY_NOT_A_1D_TEST`**
- 数据观察（外部表）：R=INT/FBW ranges from 1.091543 (1 oz, 0.2 kHz) to 2.147249 (6 oz, 1261.91 kHz); at 10 MHz by oz: 1oz=1.3785, 2oz=2.1122, 3oz=2.0296, 4oz=1.9730, 5oz=1.9763, 6oz=1.9794. 10 MHz/0.2 kHz ratio-of-R spans 1.263-1.934.
- 1-D 期望（无量纲）：A single 1-D slab has no FBW/INT configuration; Dowell m-layer F_R depends on layer count and field distribution, which are not documented or mapped.
- 说明：FBW's relative frequency rise is smaller than INT's for the same oz, compatible with a lower proximity/field-balance penalty, but that remains an interpretation; the 0.2 kHz R offset (~1.092) shows the tables are not like-for-like.

**`C8` absolute_loss_or_skin_depth_ratio_mapping — `NOT_TESTABLE_UNDECIDABLE`**
- 数据观察（外部表）：Only (oz, Freq [kHz], SolidLoss [W]) are tabulated; no geometry, current, turns, layer count, stackup, solver dimensionality, mesh/convergence or temperature is present.
- 1-D 期望（无量纲）：Absolute P/R_ac or Delta mapping needs thickness h, current I_rms, length/width, layer number/order and boundary fields; none is available.
- 说明：Assigning 1 oz = 35 um, a layer count, or mapping kHz to Delta would fabricate missing inputs; explicitly not done. No L3/FEMM reproduction is claimed.

上述判断仅为方向/量级定性对照：`DESCRIPTIVE_ONLY_NOT_A_1D_TEST`、`DIRECTIONALLY_CONSISTENT`、`DIRECTIONALLY_CONSISTENT_ORDINAL_ONLY`、`MIXED_INT_PARTIAL_CONSISTENT_FBW_OZ1_NOT_EXPLAINED`、`NOT_TESTABLE_UNDECIDABLE`、`PARTIALLY_CONSISTENT`、`SMALL_SYSTEMATIC_DEVIATION_FROM_SIMPLE_1D`；没有任何一项是 PM-DOS 验证或模型校准。

## 7. 证据分类：直接观察 / 假设 / 不可判定

计数：直接观察 9 条，解释假设 5 条，不可判定 7 条。

### 7.1 数据直接观察
- `OBS-01` Each table has 858 numeric rows = 6 oz x 143 frequencies, 0.2-10000 kHz; FBW and INT share the same strictly increasing frequency grid; no non-finite, non-positive, duplicate (oz,f) or missing cells were found.（依据：`integrity / data_summary; parsed raw .tab rows`）
- `OBS-02` The grid has 139 of 142 intervals at median log10 step 0.03333333 (~30.0 pts/decade); the 1000.0 -> 1002.374467 kHz interval is only 0.2374% wide.（依据：`frequency_trends.grid / anomalies[AN-01]`）
- `OBS-03` All 12 loss curves are non-monotonic in frequency: each falls by 0.0550-0.0696% to a single minimum at 1.2619-3.6957 kHz, then rises strictly to 10 MHz.（依据：`frequency_trends.by_table / anomalies[AN-02]`）
- `OBS-04` At 0.2 kHz raw loss scales nearly as oz^-1 (FBW exponent -0.9964, INT -0.9961); P*oz drifts by +0.657% (FBW) and +0.715% (INT) from oz1 to oz6.（依据：`copper_thickness_trends / anomalies[AN-03]`）
- `OBS-05` At 10 MHz the normalized rise P/P(0.2 kHz) increases monotonically with oz: FBW 1.0551 (1 oz) to 4.7323 (6 oz); INT 1.3324 (1 oz) to 8.5767 (6 oz).（依据：`copper_thickness_trends.normalized_rise_vs_first_frequency`）
- `OBS-06` The raw-loss-minimising copper weight shifts thinner as frequency rises: FBW 6 -> 5 -> 4 -> 3 -> 2 oz; INT 6 -> 5 -> 4 -> 3 -> 2 -> 1 oz. At 10 MHz FBW 1 oz is +41.48% above the all-oz minimum, while INT 2-6 oz span only 0.273%.（依据：`copper_thickness_trends.best_oz_transitions / ten_mhz_endpoint / anomalies[AN-04]`）
- `OBS-07` R=INT/FBW at 0.2 kHz is 1.091543 (1 oz) to 1.092174 (6 oz): nonconstant, strictly increasing with oz, rounded range [1.0915, 1.0922] (matches V0.1.6: True), total span 0.000631082 = 0.0578% of mean.（依据：`cross_winding_ratio_int_over_fbw.at_0p2khz / anomalies[AN-05]`）
- `OBS-08` R varies strongly with frequency and copper weight: minimum 1.091543 at 1 oz/0.2 kHz, maximum 2.147249 at 6 oz/1261.91 kHz; at 10 MHz it spans 1.3785-2.1122 across oz.（依据：`cross_winding_ratio_int_over_fbw`）
- `OBS-09` Both raw .tab files, README and manifest match their pinned SHA-256 values; manifest dataset contexts and all 48 selected structured cases match the raw tables.（依据：`source / integrity / data_summary.manifest_consistency`）

### 7.2 解释假设（未被上游文档确认，仅用于解释）
- `ASM-01` Integer oz (1-6) is used only as an ordered thickness proxy (thicker oz means thicker copper).（上游直接支持：`False`；若失败：Thickness ordering/interpretation would change; no oz-to-mm conclusion is drawn.）
- `ASM-02` Within each table, the undocumented excitation/current and winding layout are identical across oz and frequency, so Watts may be compared across the sweep.（上游直接支持：`False`；若失败：Raw cross-oz/cross-frequency comparisons could mix geometry/excitation changes; within-table trend conclusions would weaken.）
- `ASM-03` The FBW and INT tables are treated as two different winding arrangements without assuming identical conductor geometry, turns or normalization.（上游直接支持：`False`；若失败：Cross-table R remains a data ratio, never an efficiency or same-geometry comparison regardless.）
- `ASM-04` The SolidLoss column is the copper winding AC/eddy loss of the simulated winding, as described by 'winding AC loss' in the pinned README; no core/other loss is assumed.（上游直接支持：`True`；若失败：The column could include other loss contributions; only the tabulated number itself remains certain.）
- `ASM-05` 1-D Dowell/symmetric-slab theory is applied only through dimensionless Delta and fixed-current shim-free foil assumptions for ordinal/trend comparison.（上游直接支持：`False`；若失败：Trend comparisons are qualitative context only and are not used as validation either way.）

### 7.3 不可判定 / 不可测试
- `UND-01` Is the external data a Maxwell 2-D or 3-D solve, what excitation/mesh/convergence/temperature produced it, and can any L3 or FEMM 2-D model be reproduced or validated from it? —— The pinned README provides none of these settings; absolute loss/R_ac and field topology are unavailable. NOT_TESTABLE.
- `UND-02` What absolute copper thickness, layer count/order, width/length, current, or Delta=h/skin_depth corresponds to each (oz, kHz)? —— No geometry or current metadata; converting oz to micrometres or fitting a Delta scale would be fabrication/calibration without authority.
- `UND-03` Is the 0.055-0.070% low-frequency dip physical (2-D/3-D redistribution, temperature, etc.) or a numerical/mesh artifact? —— No error bars, mesh-convergence or repeat-run data are present.
- `UND-04` Why is FBW 1 oz loss at 10 MHz above all thicker FBW entries (41.5% above the 2 oz minimum) while INT 2-6 oz form a tight plateau? —— Could reflect undocumented geometry/excitation differences, 2-D/3-D effects, layer/field-balance details or solver setup; cannot be attributed from the table alone.
- `UND-05` What causes the 0.0578% oz-dependence of INT/FBW at 0.2 kHz, the 0.66-0.72% P*oz drift, and deviations from simple 1-D slopes? —— The tiny variations are numerically real in the data but have no uncertainty estimate or documented setup; physics vs numerical/model-configuration differences cannot be separated.
- `UND-06` Is FBW intrinsically lower-loss than INT for equivalent designs? —— 0.2 kHz R~1.092 indicates non-identical normalization/geometry; only descriptive same-table ratios are available.
- `UND-07` Do these trends generalize to other copper weights, frequencies, temperatures, cores, waveforms or hardware? —— Only 1-6 oz, 0.2-10000 kHz, sinusoidal/undocumented excitation, one undocumented temperature/material state exist; hardware is NOT_RELEASED.

### 7.4 禁止推论
- `DO_NOT_TREAT_AS_PM_DOS_VALIDATION_OR_ACCEPTANCE_EVIDENCE`
- `DO_NOT_REPRODUCE_OR_CALIBRATE_MAXWELL_L3_OR_FEMM_2D_FROM_THESE_TRENDS`
- `DO_NOT_USE_AS_TRAINING_DATA_SURROGATE_TARGET_OR_DESIGN_RELEASE_INPUT`
- `DO_NOT_COMPARE_ABSOLUTE_SOLIDLOSS_ACROSS_FBW_AND_INT_AS_LIKE_FOR_LIKE`
- `DO_NOT_ASSIGN_GEOMETRY_LAYERS_CURRENT_TEMPERATURE_OR_OZ_TO_UM_FROM_THIS_ANALYSIS`
- `DO_NOT_TREAT_MAXWELL_DIMENSIONALITY_AS_CONFIRMED_3D`
- `HARDWARE_IS_NOT_RELEASED`

## 8. 未记录的缺失几何/求解信息（未推断、未填充）

状态：`NOT_DOCUMENTED_IN_PINNED_DATA_README`；`inferred_values = {}`（无任何推断值）。缺失字段：
- `solver_product_version_and_solver_type`
- `solver_dimensionality_2d_or_3d`
- `excitation_current_voltage_waveform_and_terminals`
- `conductor_width_length_and_turns`
- `copper_thickness_in_si_units`
- `number_of_layers_layer_order_and_stackup`
- `dielectric_and_core_geometry`
- `mesh_adaptive_passes_and_convergence_criteria`
- `material_temperature_conductivity_and_permeability`
- `boundary_conditions_and_loss_normalisation_definition`

The pinned data/README.md only states that 'ansys_' files come from ANSYS Maxwell/Simplorer FEA and describes these tables as FBW/INT winding AC loss vs frequency + copper thickness. No geometry, stackup, layer count, excitation, solver dimensionality or mesh data exist in the pinned inputs; none is guessed here. oz is used only as an ordinal thickness proxy.

## 9. 限制与复现

- External third-party ANSYS Maxwell SolidLoss exports: not produced, rerun, reviewed or validated by PM-DOS; status stays UNVERIFIED_EXTERNAL_REFERENCE and hardware NOT_RELEASED.
- Solver dimensionality/type, excitation, current, terminals, conductor width/length/turns, layer count/order, stackup, mesh/convergence, temperature and conductivity are absent from the pinned README; SolidLoss [W] cannot be converted to R_ac and absolute comparison is impossible.
- No error bars, mesh-convergence or numerical-tolerance metadata are provided; tiny features (0.055-0.070% low-frequency dip, 0.0578% ratio spread at 0.2 kHz, 0.66-0.72% P*oz drift) cannot be separated into physics vs discretisation/solver effects.
- The 1-D Dowell/symmetric-slab comparison is dimensionless trend context only; no mapping from oz to thickness or from kHz to skin-depth ratio is performed, and no layer count/field arrangement is assumed.
- FBW and INT tables are probably not identical designs (0.2 kHz INT/FBW ratio about 1.092); cross-table ratios are descriptive data ratios, not efficiency ratios of equivalent windings.
- Only 1-6 oz and 0.2-10000 kHz are covered; no extrapolation, thermal/insulation/core-loss/3-D conclusion or hardware qualification follows.
- The result is not measurement data (L4), not FEMM 2-D AC validation (L2) and not Maxwell 3-D validation (L3).

```powershell
python scripts/analyze_fbw_trends_v017.py
python -m unittest tests.test_analyze_fbw_trends_v017 -v
```
