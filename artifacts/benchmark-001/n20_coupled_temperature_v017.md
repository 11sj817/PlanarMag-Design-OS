# N=20 耦合孔壁电阻模型等温温度敏感性与损耗预算（V0.1.7，只读后处理）

- **状态：`VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE`** — Read-only deterministic post-processing of the VERIFIED V0.1.3/V0.1.5 12-layout 20 degC 0 Hz 2-D coupled-barrel FEMM summary; source SHA-256 verified. Values at 60/100 degC are isothermal linear-rho(T) scaling inferences from the 20 degC solution, not new solver runs and not a prediction of actual winding temperature.
- **口径：** 基于 V0.1.3/V0.1.5 全部 12 个 N=20 布局的 20°C、DC 0 Hz、2-D 平面耦合集总孔壁电阻 FEMM 数据（只读）；在其上做 L0 均匀等温线性电阻率缩放推断。**未运行 FEMM/AEDT，未修改旧 summary、脚本或 DB。** 证据层级：`L0_LINEAR_ISOTHERMAL_SCALING_OF_L2_DC_20C_COUPLED_PROBE`。
- **来源（只读）：** `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`；SHA-256 `88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc`（与固定值 `88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc` 一致：`True`）；源状态 `VERIFIED`，布局数 12，源时间戳 `2026-12-28T03:50:50.166631+00:00`。
- **V0.1.5 对照（只读）：** `artifacts/benchmark-001/n20_coupled_loss_summary.json`；SHA-256 `c40c99d8c3a9d761952b35aa0566ac2831f2597a1cf7eb94b575a81d2ed6c9fa`；对照 180 项，最大相对差 0.000e+00；全部一致。
- **温度角色：** T 是**均匀等温集总模型的输入参数**，**不是**实际绕组温升、热点温度或热设计的预测；自热、温度梯度、热反馈均未建模。
- **电流/预算：** 66.64 A RMS 是通过组教学假设（绝非 DC 输出电流或厂商参数）；0.25 W 为孔壁损耗教学预算。

## 1. 温度因子

`rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))`，`f(T) = rho(T) / rho20 = 1 + alpha20_per_k * (T - 20 degC)`

- ρ20 = 1.724000e-08 Ω·m（20°C），α20 = 0.00393 /K；实现复用 `planarmag.analytical.conductor.copper_resistivity`；与显式线性公式最大相对差 0.000e+00（一致：`True`）。
- 孔壁电阻：`R_b(T) = rho(T) * L_barrel / (pi * t * (d_finished + t)) = f(T) * R_b(20 degC)`；片层导纳：`G(T) = G(20 degC) / f(T)`。

| T (°C) | ρ(T) (Ω·m) | f(T)=ρ(T)/ρ20 | 线性公式 1+α20(T−20) |
|---:|---:|---:|---:|
| 20 | 1.724000e-08 | 1.000000 | 1.000000 |
| 60 | 1.995013e-08 | 1.157200 | 1.157200 |
| 100 | 2.266026e-08 | 1.314400 | 1.314400 |

## 2. 关键结果摘要（66.64 A RMS，0 Hz 2-D 等温集总模型推断）

- **温度因子 f(T)：** 20°C = 1.0000；60°C = 1.157200；100°C = 1.314400（与现有 `copper_resistivity` 一致）。
- **孔壁损耗 P_barrel(T)（12 布局范围）：** 20°C 0.2914–0.3608 W；60°C 0.3372–0.4175 W；100°C 0.3831–0.4742 W。
- **片层损耗 P_sheet(T)（12 布局范围）：** 20°C 1.1416–1.2994 W；60°C 1.3210–1.5037 W；100°C 1.5005–1.7080 W。
- **总铜损 P_total = P_sheet + P_barrel（12 布局范围）：** 20°C 1.4330–1.6602 W；60°C 1.6582–1.9212 W；100°C 1.8835–2.1822 W。
- **0.25 W 孔壁预算通过数：** 20°C 0/12；60°C 0/12；100°C 0/12（三档均仍为 0/12）。
  - 最接近预算的布局（20°C 最优 layout20-r5c4-rect-p1.0）：20°C 已超预算 0.0414 W（+16.57%）；100°C 超预算 0.1331 W（+53.22%）。
- **固定 S 的 N_min：** 20°C 24–29；60°C 27–34（较 20°C 逐布局增量 +3..+5）；100°C 31–38（逐布局增量 +7..+9）。
- **旧固定 0 V 上界（同一 f(T) 缩放，仅参考）：** 孔壁 0.7931–1.0862 W（20°C）→ 0.9178–1.2570 W（60°C）→ 1.0425–1.4277 W（100°C）；总铜损 1.8278–2.2151 W → 2.1152–2.5633 W → 2.4025–2.9115 W；通过数 20°C 0/12、60°C 0/12、100°C 0/12。
  - 旧固定 0 V / 耦合比值（与温度无关）：孔壁 2.623–3.074×；总铜损 1.269–1.334×——三档温度下旧模型仍是保守上界，排序与相对差距不变。

## 3. 汇总表（按温度）

| T (°C) | f(T) | S | K_geom,total | 孔壁 P (W) | 片层 P (W) | 总铜损 P (W) | 0.25 W 通过 | N_min (固定 S) | 旧固定0V 孔壁 (W) | 旧固定0V 总铜损 (W) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 20 | 1.000000 | 1.2145–1.5036 | 1.1468–1.3287 | 0.2914–0.3608 | 1.1416–1.2994 | 1.4330–1.6602 | 0/12 | 24–29 | 0.7931–1.0862 | 1.8278–2.2151 |
| 60 | 1.157200 | 1.2145–1.5036 | 1.1468–1.3287 | 0.3372–0.4175 | 1.3210–1.5037 | 1.6582–1.9212 | 0/12 | 27–34 | 0.9178–1.2570 | 2.1152–2.5633 |
| 100 | 1.314400 | 1.2145–1.5036 | 1.1468–1.3287 | 0.3831–0.4742 | 1.5005–1.7080 | 1.8835–2.1822 | 0/12 | 31–38 | 1.0425–1.4277 | 2.4025–2.9115 |

## 4. 理论缩放说明（为什么电流分配 / S / K_geom 不随均匀等温温度变化）

耦合网络方程（`solvers/femm/coupled.py`，20°C 提取导纳矩阵 G）：

```
(I_N + G_vv diag(R_b)) I = -G_vi V_in
I_total = G_ii V_in + G_iv diag(R_b) I
```

均匀等温假设下所有铜导体（片层与每个孔壁）同为温度 T：片层电导矩阵 `G(T) = G(20)/f(T)`（因 G = σ·几何算子，σ=1/ρ），每个集总孔壁电阻 `R_b(T) = f(T)·R_b(20)`。将其代入并把第一式乘以 `f(T)`：

```
(f(T) I_N + G_vv(20) diag(R_b(20))) I = -G_vi(20) V_in(T)
```

- **固定总电流分支（本报告 66.64 A RMS 预算采用）：** 若 `I_total` 不变，则 `V_in(T) = f(T)·V_in(20)`、`I_k(T) = I_k(20)`（每个孔电流不变）。因此电流分数 `I_k/I_total`、`S = N·ΣI_k²/I_total²`、`K_geom_sheet = R_sheet_eff/R_sheet_ideal`、`K_geom_total = R_total_eff/R_total_ideal`、`I_max/I_mean`、`I_min/I_mean` 全部与 f(T) 无关；`P_sheet(T)=f·P_sheet(20)`、`P_barrel(T)=f·P_barrel(20)`、`P_total(T)=f·P_total(20)`，`R_eff(T)=f·R_eff(20)`（`R_ideal` 同为铜电阻，同比缩放，故 K_geom 不变）。
- **固定端电压分支（对照，不用于本预算）：** 若 `V_in` 固定，则 `I_k(T) = I_k(20)/f(T)`，各损耗按 `1/f(T)` 缩放，`S` 与 `K_geom` 仍不变。
- **旧固定 0 V 模型：** 孔电极固定 0 V，片层电流分布由几何/边界决定；片层电导按 `1/f(T)`、`R_b` 按 `f(T)` 缩放时，电流分数与 S/K_geom 同样不变，`P_sheet/P_barrel/P_total` 同比按 `f(T)` 缩放。因此旧固定 0 V 上界与耦合结果在 20/60/100°C 共享同一温度因子，二者比值与排序不随温度变化。
- **适用边界：** 上述不变性仅对“所有铜电阻同乘同一 f(T)”的线性 DC 电阻网络成立；若只缩放 R_b 或只缩放片层 ρ，电流分配、S 与 K_geom 会改变（本报告未建模该非均匀情形）。这是模型假设下的解析结论，不是 60/100°C 的新 FEMM 求解或实测。

### 20°C 数据验证（源数据恒等式 + 缩放算术）

- 全部 12 布局 20°C 恒等式最大相对残差（容差 1e-09）：`all_20c_identities_within_tolerance = True`；最大残差 9.088e-14。

| 20°C 恒等式（12 布局最大相对残差） | 值 |
|---|---:|
| `sum_via_currents_equals_i_total` | 4.541e-14 |
| `sharing_factor_from_via_currents` | 9.088e-14 |
| `p_barrel_from_Rb_sum_I2` | 1.953e-16 |
| `p_sheet_equals_r_sheet_eff_times_i_total_squared` | 0.000e+00 |
| `p_total_equals_sheet_plus_barrel` | 0.000e+00 |
| `v_in_equals_p_total_over_i_total` | 1.660e-16 |
| `K_geom_sheet_equals_r_eff_over_r_ideal` | 0.000e+00 |
| `K_geom_total_equals_r_eff_over_r_ideal` | 0.000e+00 |
| `fixed0v_sum_via_currents_equals_i_total` | 4.174e-14 |
| `fixed0v_sharing_factor_from_via_currents` | 8.344e-14 |
| `fixed0v_p_barrel_from_Rb_sum_I2` | 0.000e+00 |
| `fixed0v_p_sheet_equals_r_sheet_eff_times_i_total_squared` | 0.000e+00 |
| `fixed0v_p_total_equals_sheet_plus_barrel` | 0.000e+00 |
| `fixed0v_K_geom_sheet_equals_r_eff_over_r_ideal` | 0.000e+00 |
| `fixed0v_K_geom_total_equals_r_eff_over_r_ideal` | 0.000e+00 |

- 本报告缩放值与 `P(T)=f(T)·P(20)` 的最大相对误差 0.000e+00（`all_scaled_values_match_factor = True`）。
- 现有 20°C 耦合结果引用：`n20_coupled_full_summary.json`（12/12 VERIFIED，S=1.2145–1.5036，K_geom,total=1.1468–1.3287，20°C 孔壁 0.2914–0.3608 W，0/12 通过，N_min 24–29）；`n20_mesh_sensitivity.json` 仅验证最佳布局两档网格（S/K_geom 变化 0.011%–0.019%，≤2%）。

## 5. 各布局结果（66.64 A RMS，固定总电流分支）

### 5.1 耦合模型（片层 + 孔壁）

| coupon_id | S | K_geom,total | 孔壁 20°C (W) | 孔壁 60°C (W) | 孔壁 100°C (W) | 片层 20°C (W) | 片层 60°C (W) | 片层 100°C (W) | 总铜损 20°C (W) | 总铜损 60°C (W) | 总铜损 100°C (W) | N_min 20/60/100°C | 0.25 W 通过 20/60/100°C |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|:---:|
| `layout20-r5c4-rect-p1.0` | 1.2145 | 1.1468 | 0.2914 | 0.3372 | 0.3831 | 1.1416 | 1.3210 | 1.5005 | 1.4330 | 1.6582 | 1.8835 | 24/27/31 | 否/否/否 |
| `layout20-r5c4-rect-p1.2` | 1.2841 | 1.1606 | 0.3081 | 0.3566 | 0.4050 | 1.1421 | 1.3216 | 1.5011 | 1.4502 | 1.6782 | 1.9061 | 25/29/33 | 否/否/否 |
| `layout20-r5c4-rect-p1.4` | 1.3496 | 1.1799 | 0.3238 | 0.3747 | 0.4256 | 1.1505 | 1.3313 | 1.5122 | 1.4743 | 1.7061 | 1.9378 | 26/30/35 | 否/否/否 |
| `layout20-r4c5-rect-p1.0` | 1.2976 | 1.2141 | 0.3113 | 0.3603 | 0.4092 | 1.2058 | 1.3953 | 1.5848 | 1.5171 | 1.7556 | 1.9941 | 25/29/33 | 否/否/否 |
| `layout20-r5c4-staggered-p1.0` | 1.2336 | 1.1911 | 0.2960 | 0.3425 | 0.3891 | 1.1923 | 1.3797 | 1.5671 | 1.4883 | 1.7222 | 1.9562 | 24/28/32 | 否/否/否 |
| `layout20-r4c5-rect-p1.2` | 1.3904 | 1.2292 | 0.3336 | 0.3861 | 0.4385 | 1.2024 | 1.3914 | 1.5804 | 1.5360 | 1.7775 | 2.0189 | 27/31/36 | 否/否/否 |
| `layout20-r5c4-staggered-p1.2` | 1.3052 | 1.2142 | 0.3132 | 0.3624 | 0.4117 | 1.2040 | 1.3933 | 1.5826 | 1.5172 | 1.7558 | 1.9943 | 26/29/33 | 否/否/否 |
| `layout20-r5c4-staggered-p1.4` | 1.3707 | 1.2432 | 0.3289 | 0.3806 | 0.4323 | 1.2245 | 1.4170 | 1.6094 | 1.5534 | 1.7976 | 2.0418 | 27/31/35 | 否/否/否 |
| `layout20-r4c5-rect-p1.4` | 1.4800 | 1.2466 | 0.3551 | 0.4110 | 0.4668 | 1.2026 | 1.3916 | 1.5806 | 1.5577 | 1.8025 | 2.0474 | 29/33/38 | 否/否/否 |
| `layout20-r4c5-staggered-p1.0` | 1.3121 | 1.2735 | 0.3148 | 0.3643 | 0.4138 | 1.2764 | 1.4771 | 1.6777 | 1.5912 | 1.8414 | 2.0915 | 26/30/34 | 否/否/否 |
| `layout20-r4c5-staggered-p1.2` | 1.4095 | 1.3000 | 0.3382 | 0.3914 | 0.4446 | 1.2862 | 1.4884 | 1.6906 | 1.6244 | 1.8798 | 2.1352 | 28/32/36 | 否/否/否 |
| `layout20-r4c5-staggered-p1.4` | 1.5036 | 1.3287 | 0.3608 | 0.4175 | 0.4742 | 1.2994 | 1.5037 | 1.7080 | 1.6602 | 1.9212 | 2.1822 | 29/34/38 | 否/否/否 |

### 5.2 旧固定 0 V 上界参考（仅对比，不混入耦合指标/代理目标）

| coupon_id | S_fixed0V | K_geom,total_fixed0V | 孔壁 20°C (W) | 孔壁 60°C (W) | 孔壁 100°C (W) | 总铜损 20°C (W) | 总铜损 60°C (W) | 总铜损 100°C (W) | N_min 20/60/100°C |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `layout20-r5c4-rect-p1.0` | 3.3052 | 1.4628 | 0.7931 | 0.9178 | 1.0425 | 1.8278 | 2.1152 | 2.4025 | 64/74/84 |
| `layout20-r5c4-rect-p1.2` | 3.4708 | 1.4837 | 0.8328 | 0.9637 | 1.0947 | 1.8540 | 2.1454 | 2.4368 | 67/78/88 |
| `layout20-r5c4-rect-p1.4` | 3.5401 | 1.4973 | 0.8494 | 0.9830 | 1.1165 | 1.8709 | 2.1650 | 2.4591 | 68/79/90 |
| `layout20-r4c5-rect-p1.0` | 3.6433 | 1.5654 | 0.8742 | 1.0117 | 1.1491 | 1.9560 | 2.2635 | 2.5709 | 70/81/92 |
| `layout20-r5c4-staggered-p1.0` | 3.7920 | 1.5842 | 0.9099 | 1.0529 | 1.1960 | 1.9795 | 2.2907 | 2.6019 | 73/85/96 |
| `layout20-r4c5-rect-p1.2` | 3.8990 | 1.5975 | 0.9356 | 1.0826 | 1.2297 | 1.9962 | 2.3100 | 2.6238 | 75/87/99 |
| `layout20-r5c4-staggered-p1.2` | 3.9245 | 1.6080 | 0.9417 | 1.0897 | 1.2377 | 2.0092 | 2.3251 | 2.6409 | 76/88/100 |
| `layout20-r5c4-staggered-p1.4` | 3.8982 | 1.6147 | 0.9354 | 1.0824 | 1.2295 | 2.0176 | 2.3348 | 2.6519 | 75/87/99 |
| `layout20-r4c5-rect-p1.4` | 4.0916 | 1.6240 | 0.9818 | 1.1361 | 1.2905 | 2.0293 | 2.3483 | 2.6673 | 79/91/104 |
| `layout20-r4c5-staggered-p1.0` | 4.0009 | 1.6812 | 0.9600 | 1.1110 | 1.2619 | 2.1008 | 2.4310 | 2.7613 | 77/89/101 |
| `layout20-r4c5-staggered-p1.2` | 4.2954 | 1.7298 | 1.0307 | 1.1927 | 1.3547 | 2.1615 | 2.5013 | 2.8411 | 83/96/109 |
| `layout20-r4c5-staggered-p1.4` | 4.5268 | 1.7727 | 1.0862 | 1.2570 | 1.4277 | 2.2151 | 2.5633 | 2.9115 | 87/101/115 |

## 6. 与 V0.1.5 口径对比

- V0.1.5 `n20_coupled_loss_summary.json` 只给出 20/60°C 的**耦合孔壁损耗**（60°C 用 `rho_ratio_60c_over_20c=1.1572` 对孔壁线性缩放）、0.25 W 通过数（20°C 0/12、60°C 0/12）和固定 S 的 N_min 范围（20°C 24–29、60°C 27–34），旧固定 0 V 只记录 20°C 参考值。
- V0.1.7 从固定 SHA-256 的完整摘要重新推导 20/60°C 对应值，180 项对照全部一致：`True`，最大相对差 0.000e+00；同时扩展到 100°C、片层/总铜损、全部 12 布局逐项温度缩放以及旧固定 0 V 的 20/60/100°C 缩放上界参考。
- 两版共享同一温度缩放口径：均匀等温、所有铜电阻同乘 f(T)、固定总电流下损耗按 f(T) 线性缩放、无量纲电流分配/S/K_geom 不变。

## 7. 显式假设

1. Uniform isothermal copper: the 2-D copper sheet and every via barrel wall are all at one common uniform temperature T; no temperature gradient, hot spot, self-heating, thermal resistance network or thermal feedback is modeled.
2. Temperature enters only through the linear copper resistivity model rho(T) = rho20 * (1 + alpha20 * (T - 20 degC)) with rho20 = 1.724e-8 ohm*m and alpha20 = 3.93e-3 /K (reused planarmag.analytical.conductor.copper_resistivity); geometry, mesh, dimensionless network topology and terminal/current boundary conditions are unchanged.
3. All copper resistances carry the same factor f(T) = rho(T)/rho20: sheet conductance scales as G(T) = G(20 degC)/f(T) and each lumped via barrel resistance scales as R_b(T) = f(T) * R_b(20 degC).
4. Loss-budget convention is fixed total RMS current (66.64 A via-group teaching assumption): at fixed total current the dimensionless current distribution, S and K_geom are invariant and V and P scale by f(T). Under a fixed terminal-voltage condition instead, currents and losses would scale by 1/f(T) with the same S/K invariants; that branch is not used for the 66.64 A budget.
5. 60 degC and 100 degC values are conditional isothermal model inferences obtained from the 20 degC 0 Hz 2-D coupled FEMM solution (S, K_geom, via-current fractions reused); no FEMM/AEDT solve was run at 60/100 degC and no new physical data were generated.
6. Temperature T is an input parameter of the uniform isothermal model, NOT a result and NOT a prediction of actual winding temperature rise, hot-spot temperature or thermal design.
7. 66.64 A RMS is a via-group teaching assumption (never DC output current and never a manufacturer parameter); 0.25 W is a teaching barrel-loss budget; N_min = ceil(20 * P_barrel(T) / 0.25) keeps S fixed at its N=20 value and is an order-of-magnitude teaching sensitivity, not a design rule.
8. Old fixed-0 V values stored in the full summary come from read-only layout_n20 references and are used only as a conservative upper-bound comparison; they are never mixed with coupled metrics or the fixed-0 V surrogate target, and scale with the same f(T) under the same all-copper isothermal assumption.
9. V0.1.7 is deterministic read-only post-processing of the pinned V0.1.3/V0.1.5 source summary; existing summaries, scripts and DB are not modified.

## 8. 警告

- Isothermal inference only: 60/100 degC numbers are f(T)-scaled consequences of the 20 degC 0 Hz 2-D coupled FEMM data under a uniform all-copper temperature assumption; no FEMM/AEDT solve was performed at 60/100 degC.
- Temperature is an input parameter, not a predicted winding temperature: self-heating, spatial temperature gradients, hot spots, thermal resistance/network and thermal feedback are NOT modeled.
- No AC or 3-D effects: skin/proximity/eddy-current, core/dielectric loss, 3-D barrel/pad geometry, contact/solder resistance and current crowding in the barrel are NOT included.
- Fixed-current scaling branch: P(T) = f(T) * P(20 degC) at 66.64 A RMS. At fixed terminal voltage, currents and losses would instead scale as 1/f(T) while S/K_geom remain invariant.
- Scaling invariance requires ALL copper resistances (sheet and every barrel) to share the same f(T); scaling only R_b or only sheet resistivity would change current sharing/S/K_geom and is not modeled.
- 66.64 A RMS is a teaching assumption, never DC output current or a manufacturer parameter; 0.25 W budget and fixed-S N_min are teaching sensitivities, not design rules.
- The linear rho(T) model is an engineering approximation for normal temperature range (~0-200 degC); thermal cycling, material texture/impurity, plating voids and solder fill are not represented.
- Old fixed-0 V values are a conservative upper-bound reference only and must not be mixed with coupled metrics or used as the fixed-0 V surrogate target.
- Hardware status NOT_RELEASED: not fabrication-ready and not insulation-, thermal- or safety-qualified; temperature here is not a thermal design or qualification result.

## 9. 限制

- DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss, no frequency dependence, no core/dielectric loss.
- 2-D planar sheet only: barrel resistance is a lumped constant R_b per via; no 3-D barrel/pad/antipad geometry, via current crowding, dielectric loss or magnetic/core effects.
- Uniform isothermal temperature only: no self-heating, temperature gradients, hot spots, thermal resistance network, cooling boundary conditions or thermal feedback; T is an input parameter, not an output or prediction of actual winding temperature.
- Linear scaling is exact only for a linear resistor network with every copper resistance scaled by the same f(T); non-uniform temperature or partial scaling (e.g., only R_b scaled) would change current sharing/S/K_geom and is not modeled.
- 60/100 degC values are model inferences from the single 20 degC solution, not independent FEMM/AEDT solves and not measured data; source 20 degC coupled data are isothermal lumped-Rb L2 2-D results.
- All 12 layouts use a single mesh (0.15 mm block mesh, 12 deg arc segments); mesh sensitivity exists only for the best layout (n20_mesh_sensitivity.json, coarse 0.15 mm/12 deg vs fine 0.10 mm/6 deg: S and K_geom_total change 0.011%/0.017%, all recorded metrics within 2%), not a full convergence extrapolation.
- N_min = ceil(20 * P_barrel(T) / 0.25) assumes the sharing factor S stays fixed at its N=20 value when N changes; actual S varies with N and layout. Order-of-magnitude teaching sensitivity only, not a design rule.
- The 66.64 A RMS via-group current and 0.25 W budget are teaching assumptions, never DC output current or a manufacturer parameter; old fixed-0 V references are upper-bound only.
- Teaching coupon geometry; hardware remains NOT_RELEASED, not fabrication-ready, not insulation/thermal/safety qualified.

## 10. 只读来源与复现

- 只读源：`artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`（191138 字节），SHA-256 `88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc`；固定期望 `88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc`；只读标记 `True`，未修改 `False`。
- 只读 V0.1.5 对照源：`artifacts/benchmark-001/n20_coupled_loss_summary.json`，SHA-256 `c40c99d8c3a9d761952b35aa0566ac2831f2597a1cf7eb94b575a81d2ed6c9fa`。
- 复现：`python scripts/assess_n20_coupled_temperature_v017.py`（默认读取只读源、校验 SHA-256、写出 `n20_coupled_temperature_v017.json` 与本文件；不调用 FEMM/AEDT、不写 DB、不修改旧文件）。
- 数据层级：源数据为 L2 FEMM 2-D DC 0 Hz 20°C 耦合孔壁电阻探针（12 布局，lumped R_b）；60/100°C 为本报告在其上的 L0 线性等温缩放推断，不是独立求解器结果或实测。
