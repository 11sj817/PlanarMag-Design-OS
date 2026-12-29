# V0.1.8 耦合 N=20 布局独立研究级代理候选（`coupled-layout-research-v018`）

- 候选 ID：`coupled-layout-research-v018`；状态：**`UNVERIFIED_RESEARCH_ONLY`**（`EXPLORATORY_12_LAYOUT_CROSS_VALIDATED_RESEARCH_CANDIDATE`）；硬件状态：**`NOT_RELEASED`**
- 生成时间（UTC）：2026-12-29T05:26:40+00:00
- 只读数据源：`artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`；规范 LF 文本 SHA-256 `88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc`，与固定期望 `88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc` 一致：`True`；原始字节 SHA-256 `4fad6260c09184d971e1d27652ee7fa62305959f84164b08ca9b8c2f2a44ae9d`（196687 字节）。
- 隔离边界：**不进入主数据库 `databases/simulation_factory.sqlite`，不修改/不混入 v003 `via-coupon-kgeom-dc` 固定 0 V L2 DC 模型或旧数据集；不晋级、不发布；硬件 `NOT_RELEASED`**。

## 1. 结论摘要

- 样本：12 个 N=20 耦合布局、4 个几何族（`r5c4`/`r4c5` × `rect`/`staggered`）、3 个 pitch 水平（1.0/1.2/1.4 mm），构成 2×2×3 全因子、**0 个重复点**；仅 3 个设计因子变化。
- 目标：主目标 `geometry_factor_total`（K_geom_total）、副目标 `sharing_factor`（S），以及由精确恒等式关联的 `p_total_w_at_1a_20c` 与 `p_barrel_w_at_1a_20c`（相对误差指标与 K/S 完全一致，见 §3）。
- 推荐简单候选 `ridge_linear_3factor_alpha1`（3 个透明设计特征 + 截距，4 个有效参数）：K_geom_total 的 LOOCV MAPE **0.6790%**、最大相对误差 **2.0305%**、R² **0.9571**；LOFO MAPE **1.3091%**、最大相对误差 **3.1619%**、R² **0.8552**。
- 同一推荐候选对 S：LOOCV MAPE **1.0628%**、R² **0.9515**；LOFO MAPE **1.2224%**、R² **0.9454**。
- 对比纯物理基线（K=1, S=1, R_ideal）：K 的 LOOCV MAPE 从 **18.3734%** 降到 **0.6790%**（降低 96.30%）；LOFO 从 **18.3734%** 降到 **1.3091%**（降低 92.87%）；S 的 LOOCV 从 **25.4032%** 降到 **1.0628%**。
- 高复杂度交互/二次模型（7/10 参数）LOOCV 点估计略好，但 LOFO 明显恶化：`ridge_interactions_alpha1` K 的 LOFO MAPE 6.0564%、R² -2.3389；`ridge_poly2_alpha1` K 的 LOFO MAPE 4.6137%、R² -0.9521。12 点不足以支持交互/二次项，不采纳。
- **状态判定：`UNVERIFIED_RESEARCH_ONLY`**（`EXPLORATORY_ONLY_INSUFFICIENT_FOR_RELEASE`），`release_gate_pass=False`、`promotion_eligible=False`。原因：12 点、无重复、无独立未触碰验证集、原始材料/几何/温度参数几乎全为常数。

## 2. 数据源校验与 12 点观测

- 源校验：`12` 个布局、`4` 个几何族、全部布局 `VERIFIED`；校验项 7 项，失败 0 项；身份残差容限 `1e-09`。
- 恒等式最大相对残差：via 电流求和 `4.5297e-14`，S 重算 `9.1039e-14`，P_barrel=R_b·ΣI² `3.8661e-16`，P_total=P_sheet+P_barrel `0.0000`，K_geom_total `0.0000`。
- 公共理想电阻（12 点完全相同）：R_sheet_ideal=0.2273 mΩ，R_barrel_ideal=0.0540 mΩ，R_total_ideal=0.2814 mΩ，单孔 R_b=1.0806 mΩ（1 A, 20 °C）。

| coupon_id | 族 | staggered | col/row | pitch mm | K_geom_total | S | P_total W (1 A) | P_barrel W (1 A) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `layout20-r4c5-rect-p1.0` | `r4_rect` | rect | 1.25 | 1.0 | 1.21412 | 1.29755 | 3.4162e-04 | 7.0110e-05 |
| `layout20-r4c5-rect-p1.2` | `r4_rect` | rect | 1.25 | 1.2 | 1.22924 | 1.39042 | 3.4588e-04 | 7.5128e-05 |
| `layout20-r4c5-rect-p1.4` | `r4_rect` | rect | 1.25 | 1.4 | 1.24660 | 1.48001 | 3.5076e-04 | 7.9968e-05 |
| `layout20-r4c5-staggered-p1.0` | `r4_staggered` | staggered | 1.25 | 1.0 | 1.27345 | 1.31209 | 3.5832e-04 | 7.0895e-05 |
| `layout20-r4c5-staggered-p1.2` | `r4_staggered` | staggered | 1.25 | 1.2 | 1.30002 | 1.40954 | 3.6579e-04 | 7.6161e-05 |
| `layout20-r4c5-staggered-p1.4` | `r4_staggered` | staggered | 1.25 | 1.4 | 1.32867 | 1.50363 | 3.7385e-04 | 8.1245e-05 |
| `layout20-r5c4-rect-p1.0` | `r5_rect` | rect | 0.80 | 1.0 | 1.14680 | 1.21453 | 3.2268e-04 | 6.5624e-05 |
| `layout20-r5c4-rect-p1.2` | `r5_rect` | rect | 0.80 | 1.2 | 1.16057 | 1.28414 | 3.2655e-04 | 6.9385e-05 |
| `layout20-r5c4-rect-p1.4` | `r5_rect` | rect | 0.80 | 1.4 | 1.17987 | 1.34958 | 3.3198e-04 | 7.2921e-05 |
| `layout20-r5c4-staggered-p1.0` | `r5_staggered` | staggered | 0.80 | 1.0 | 1.19105 | 1.23358 | 3.3513e-04 | 6.6653e-05 |
| `layout20-r5c4-staggered-p1.2` | `r5_staggered` | staggered | 0.80 | 1.2 | 1.21423 | 1.30524 | 3.4165e-04 | 7.0525e-05 |
| `layout20-r5c4-staggered-p1.4` | `r5_staggered` | staggered | 0.80 | 1.4 | 1.24315 | 1.37071 | 3.4979e-04 | 7.4063e-05 |

## 3. 目标、恒等式与透明特征

- `K_geom_total = p_total_w / r_total_ideal_ohm = R_total_eff / R_total_ideal`（主目标）。
- `S = N·ΣI_k²/I_total² = r_barrel_eff / r_barrel_ideal`（副目标，电流分配不均匀度）。
- `p_total_w_at_1a_20c = K_geom_total × R_total_ideal`、`p_barrel_w_at_1a_20c = S × R_barrel_ideal`：源观测最大相对残差分别为 `1.5673e-16` 与 `9.0761e-14`；所有候选预测的两条恒等式最大相对残差 `1.2918e-13`。

| 特征 | 定义（仅使用设计参数，求解前可得） | 12 点取值 |
|---|---|---|
| `pattern_staggered` | 1.0 if design.pattern == 'staggered' else 0.0 (0.0 for 'rect') | 0.00, 1.00 |
| `col_row_ratio` | design.n_cols / design.n_rows (0.80 for r5c4, 1.25 for r4c5) | 0.80, 1.25 |
| `pitch_mm` | design.pitch_x_mm (domain requires pitch_x_mm == pitch_y_mm) | 1.00, 1.20, 1.40 |

- `n_vias=20`、`n_rows`/`n_cols`（由 `col_row_ratio` 与固定 20 孔线性决定）、`pitch_x==pitch_y` 以及 finished_diameter、plating、barrel_length、inlet_length、pad_width、edge_margin、copper_thickness、temp_c、total_current_a 在 12 点中均为常数：保留在适用域校验中，不放入模型矩阵以避免秩亏。
- 防泄漏：特征只来自 `design` 的 pattern/n_rows/n_cols/pitch_x_mm；目标、via 电流、网格数、求解残差等求解后量一律排除；测试以目标扰动验证 held-out 预测不变。

## 4. 候选模型与评估协议

| 候选模型 | 类别 | 有效参数 | 说明 |
|---|---|---:|---|
| `physics_ideal_baseline` | physics | 0 | Pure analytical baseline without fitting: K=1, S=1, P_total=R_total_ideal, P_barrel=R_barrel_ideal at 1 A/20 degC (ignores current crowding and barrel coupling). |
| `training_mean_baseline` | constant | 1 | Constant fold-training mean; 1 fitted parameter. |
| `ols_linear_3factor` | linear | 4 | OLS on the 3 standardized design factors (pattern_staggered, col_row_ratio, pitch_mm) + intercept; 4 parameters. |
| `ridge_linear_3factor_alpha1` ★推荐 | linear | 4 | Ridge alpha=1.0 on the 3 standardized design factors + unpenalized intercept; 4 effective parameters. Pre-specified simple research candidate. |
| `ridge_linear_3factor_alpha10` | linear | 4 | Ridge alpha=10.0 on the same 3 factors; stronger shrinkage sensitivity check. |
| `ridge_interactions_alpha1` | nonlinear_interaction | 7 | Ridge alpha=1.0 on 3 standardized main effects + 3 pairwise products (standardized), 7 parameters: finite-complexity interaction check. |
| `ridge_poly2_alpha1` | nonlinear_quadratic | 10 | Ridge alpha=1.0 on full degree-2 polynomial (3 main + 3 pairwise + 3 squares, standardized), 10 parameters: deliberately higher-capacity complexity probe for n=12. |

- 推荐 `ridge_linear_3factor_alpha1` 为**预先指定的简单候选**（alpha=1.0 固定、3 个特征、4 个参数），理由是简约和 LOFO 稳健性；不是从 LOOCV 榜单里挑选最好点估计的结果。
- LOOCV：12 折，每折留出 1 个布局，标准化统计量与模型系数只用其余 11 个布局拟合；所有目标/候选/折均无超参搜索。
- LOFO（留一族）：族定义为 `r{n_rows}_{pattern}`，共 4 族（r5_rect、r5_staggered、r4_rect、r4_staggered），每折留出整族 3 个 pitch 点，用其余 3 族 9 点拟合后预测留出族。
- 说明：LOOCV/LOFO 都是同一 12 点网格上的内部交叉验证，**不是独立未触碰验证集**；LOFO 训练折仍包含相同的因子水平，只检验缺失族组合的交互外推。

## 5. LOOCV 结果（12 折）

### 目标 `geometry_factor_total`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 18.3734 | 24.7370 | -18.6973 | 0.2333 | 0.2273 | -0.2273 |
| `training_mean_baseline` | 1 | 3.8022 | 8.3220 | -0.1901 | 0.0573 | 0.0468 | 3.7007e-17 |
| `ols_linear_3factor` | 4 | 0.6105 | 1.4294 | 0.9672 | 0.0095 | 0.0075 | -1.1541e-04 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 0.6790 | 2.0305 | 0.9571 | 0.0109 | 0.0085 | -1.0167e-04 |
| `ridge_linear_3factor_alpha10` | 4 | 2.0441 | 5.1204 | 0.6429 | 0.0314 | 0.0252 | -4.8603e-05 |
| `ridge_interactions_alpha1` | 7 | 0.5230 | 1.5698 | 0.9735 | 0.0086 | 0.0065 | -6.7987e-04 |
| `ridge_poly2_alpha1` | 10 | 0.3352 | 1.0667 | 0.9881 | 0.0057 | 0.0041 | -3.1674e-05 |

### 目标 `sharing_factor`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 25.4032 | 33.4942 | -16.2532 | 0.3564 | 0.3459 | -0.3459 |
| `training_mean_baseline` | 1 | 5.7728 | 11.8015 | -0.1901 | 0.0936 | 0.0779 | 9.2519e-17 |
| `ols_linear_3factor` | 4 | 1.0606 | 1.9375 | 0.9615 | 0.0168 | 0.0142 | 1.2591e-04 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 1.0628 | 2.5478 | 0.9515 | 0.0189 | 0.0147 | 1.1092e-04 |
| `ridge_linear_3factor_alpha10` | 4 | 3.1310 | 6.8725 | 0.6394 | 0.0515 | 0.0425 | 5.3025e-05 |
| `ridge_interactions_alpha1` | 7 | 0.8674 | 2.3465 | 0.9678 | 0.0154 | 0.0117 | 7.4172e-04 |
| `ridge_poly2_alpha1` | 10 | 0.7459 | 1.7928 | 0.9775 | 0.0129 | 0.0101 | 3.4556e-05 |

### 目标 `p_total_w_at_1a_20c`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 18.3734 | 24.7370 | -18.6973 | 6.5649e-05 | 6.3961e-05 | -6.3961e-05 |
| `training_mean_baseline` | 1 | 3.8022 | 8.3220 | -0.1901 | 1.6137e-05 | 1.3160e-05 | 2.7105e-20 |
| `ols_linear_3factor` | 4 | 0.6105 | 1.4294 | 0.9672 | 2.6782e-06 | 2.1099e-06 | -3.2473e-08 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 0.6790 | 2.0305 | 0.9571 | 3.0651e-06 | 2.3842e-06 | -2.8608e-08 |
| `ridge_linear_3factor_alpha10` | 4 | 2.0441 | 5.1204 | 0.6429 | 8.8395e-06 | 7.0990e-06 | -1.3676e-08 |
| `ridge_interactions_alpha1` | 7 | 0.5230 | 1.5698 | 0.9735 | 2.4098e-06 | 1.8194e-06 | -1.9130e-07 |
| `ridge_poly2_alpha1` | 10 | 0.3352 | 1.0667 | 0.9881 | 1.6133e-06 | 1.1650e-06 | -8.9123e-09 |

### 目标 `p_barrel_w_at_1a_20c`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 25.4032 | 33.4942 | -16.2532 | 1.9257e-05 | 1.8691e-05 | -1.8691e-05 |
| `training_mean_baseline` | 1 | 5.7728 | 11.8015 | -0.1901 | 5.0576e-06 | 4.2084e-06 | -2.2588e-21 |
| `ols_linear_3factor` | 4 | 1.0606 | 1.9375 | 0.9615 | 9.0966e-07 | 7.6745e-07 | 6.8031e-09 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 1.0628 | 2.5478 | 0.9515 | 1.0208e-06 | 7.9683e-07 | 5.9934e-09 |
| `ridge_linear_3factor_alpha10` | 4 | 3.1310 | 6.8725 | 0.6394 | 2.7840e-06 | 2.2957e-06 | 2.8651e-09 |
| `ridge_interactions_alpha1` | 7 | 0.8674 | 2.3465 | 0.9678 | 8.3227e-07 | 6.2958e-07 | 4.0077e-08 |
| `ridge_poly2_alpha1` | 10 | 0.7459 | 1.7928 | 0.9775 | 6.9474e-07 | 5.4444e-07 | 1.8671e-09 |

## 6. Leave-one-family-out 结果（4 折）

### 目标 `geometry_factor_total`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 18.3734 | 24.7370 | -18.6973 | 0.2333 | 0.2273 | -0.2273 |
| `training_mean_baseline` | 1 | 4.4536 | 9.4699 | -0.6847 | 0.0682 | 0.0548 | -1.8504e-17 |
| `ols_linear_3factor` | 4 | 1.3869 | 2.1524 | 0.8833 | 0.0180 | 0.0170 | -3.7007e-17 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 1.3091 | 3.1619 | 0.8552 | 0.0200 | 0.0164 | -5.5511e-17 |
| `ridge_linear_3factor_alpha10` | 4 | 3.0103 | 6.8820 | 0.1901 | 0.0473 | 0.0372 | 0.0000 |
| `ridge_interactions_alpha1` | 7 | 6.0564 | 11.8966 | -2.3389 | 0.0961 | 0.0743 | 0.0000 |
| `ridge_poly2_alpha1` | 10 | 4.6137 | 8.8069 | -0.9521 | 0.0735 | 0.0567 | 3.7007e-17 |

### 目标 `sharing_factor`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 25.4032 | 33.4942 | -16.2532 | 0.3564 | 0.3459 | -0.3459 |
| `training_mean_baseline` | 1 | 5.9398 | 12.5517 | -0.3066 | 0.0981 | 0.0802 | 1.2953e-16 |
| `ols_linear_3factor` | 4 | 0.8825 | 1.6680 | 0.9731 | 0.0141 | 0.0118 | 7.4015e-17 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 1.2224 | 2.7318 | 0.9454 | 0.0200 | 0.0169 | 9.2519e-17 |
| `ridge_linear_3factor_alpha10` | 4 | 3.8130 | 7.7397 | 0.4829 | 0.0617 | 0.0517 | 1.2953e-16 |
| `ridge_interactions_alpha1` | 7 | 7.7103 | 10.8418 | -0.5125 | 0.1055 | 0.1035 | 2.0354e-16 |
| `ridge_poly2_alpha1` | 10 | 5.8821 | 8.4201 | 0.1161 | 0.0807 | 0.0790 | 2.5905e-16 |

### 目标 `p_total_w_at_1a_20c`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 18.3734 | 24.7370 | -18.6973 | 6.5649e-05 | 6.3961e-05 | -6.3961e-05 |
| `training_mean_baseline` | 1 | 4.4536 | 9.4699 | -0.6847 | 1.9199e-05 | 1.5415e-05 | -9.0350e-21 |
| `ols_linear_3factor` | 4 | 1.3869 | 2.1524 | 0.8833 | 5.0535e-06 | 4.7821e-06 | -1.3553e-20 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 1.3091 | 3.1619 | 0.8552 | 5.6289e-06 | 4.6252e-06 | -9.0350e-21 |
| `ridge_linear_3factor_alpha10` | 4 | 3.0103 | 6.8820 | 0.1901 | 1.3312e-05 | 1.0455e-05 | -1.3553e-20 |
| `ridge_interactions_alpha1` | 7 | 6.0564 | 11.8966 | -2.3389 | 2.7029e-05 | 2.0913e-05 | 1.3553e-20 |
| `ridge_poly2_alpha1` | 10 | 4.6137 | 8.8069 | -0.9521 | 2.0667e-05 | 1.5960e-05 | 2.7105e-20 |

### 目标 `p_barrel_w_at_1a_20c`

| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `physics_ideal_baseline` | 0 | 25.4032 | 33.4942 | -16.2532 | 1.9257e-05 | 1.8691e-05 | -1.8691e-05 |
| `training_mean_baseline` | 1 | 5.9398 | 12.5517 | -0.3066 | 5.2994e-06 | 4.3323e-06 | 9.0350e-21 |
| `ols_linear_3factor` | 4 | 0.8825 | 1.6680 | 0.9731 | 7.6029e-07 | 6.3860e-07 | 9.0350e-21 |
| `ridge_linear_3factor_alpha1` ★ | 4 | 1.2224 | 2.7318 | 0.9454 | 1.0833e-06 | 9.1583e-07 | 1.0164e-20 |
| `ridge_linear_3factor_alpha10` | 4 | 3.8130 | 7.7397 | 0.4829 | 3.3339e-06 | 2.7951e-06 | 6.7763e-21 |
| `ridge_interactions_alpha1` | 7 | 7.7103 | 10.8418 | -0.5125 | 5.7017e-06 | 5.5910e-06 | 7.9056e-21 |
| `ridge_poly2_alpha1` | 10 | 5.8821 | 8.4201 | 0.1161 | 4.3588e-06 | 4.2668e-06 | 1.3553e-20 |

### 推荐模型的留一族分族表现

| 目标 | 留出族 | n | MAPE % | 最大相对误差 % | R² | 平均偏差 |
|---|---|---:|---:|---:|---:|---:|
| `geometry_factor_total` | `r4_rect` | 3 | 1.0746 | 1.4204 | -0.0882 | 0.0133 |
| `geometry_factor_total` | `r4_staggered` | 3 | 2.4270 | 3.1619 | -1.1070 | -0.0317 |
| `geometry_factor_total` | `r5_rect` | 3 | 0.3590 | 0.4530 | 0.9012 | 0.0018 |
| `geometry_factor_total` | `r5_staggered` | 3 | 1.3759 | 1.9808 | 0.2959 | 0.0166 |
| `sharing_factor` | `r4_rect` | 3 | 1.3142 | 2.2117 | 0.9192 | -0.0116 |
| `sharing_factor` | `r4_staggered` | 3 | 1.6271 | 2.7318 | 0.8847 | -0.0141 |
| `sharing_factor` | `r5_rect` | 3 | 1.2561 | 1.9443 | 0.8929 | 0.0164 |
| `sharing_factor` | `r5_staggered` | 3 | 0.6921 | 1.3200 | 0.9590 | 0.0093 |

## 7. 与简单基线对比及复杂度观察

| 目标 | 方案 | 物理基线 MAPE % | 均值基线 MAPE % | 推荐 MAPE % | 较物理基线降低 % | 较均值基线降低 % |
|---|---|---:|---:|---:|---:|---:|
| `geometry_factor_total` | LOOCV | 18.3734 | 3.8022 | 0.6790 | 96.30 | 82.14 |
| `geometry_factor_total` | LOFO | 18.3734 | 4.4536 | 1.3091 | 92.87 | 70.61 |
| `sharing_factor` | LOOCV | 25.4032 | 5.7728 | 1.0628 | 95.82 | 81.59 |
| `sharing_factor` | LOFO | 25.4032 | 5.9398 | 1.2224 | 95.19 | 79.42 |
| `p_total_w_at_1a_20c` | LOOCV | 18.3734 | 3.8022 | 0.6790 | 96.30 | 82.14 |
| `p_total_w_at_1a_20c` | LOFO | 18.3734 | 4.4536 | 1.3091 | 92.87 | 70.61 |
| `p_barrel_w_at_1a_20c` | LOOCV | 25.4032 | 5.7728 | 1.0628 | 95.82 | 81.59 |
| `p_barrel_w_at_1a_20c` | LOFO | 25.4032 | 5.9398 | 1.2224 | 95.19 | 79.42 |

全 12 点重新拟合的推荐模型标准化系数（截距为标准化特征=0 时的目标均值；`pattern_staggered`、`col_row_ratio`、`pitch_mm` 顺序）：

| 目标 | 截距 | coef(pattern_staggered) | coef(col_row_ratio) | coef(pitch_mm) |
|---|---:|---:|---:|---:|
| `geometry_factor_total` | 1.2273 | 0.0287 | 0.0351 | 0.0163 |
| `sharing_factor` | 1.3459 | 0.0091 | 0.0489 | 0.0609 |
| `p_total_w_at_1a_20c` | 3.4533e-04 | 8.0817e-06 | 9.8791e-06 | 4.5821e-06 |
| `p_barrel_w_at_1a_20c` | 7.2723e-05 | 4.9278e-07 | 2.6412e-06 | 3.2893e-06 |

- 观察（仅限这 12 点趋势）：三个因子系数均为正，即在该网格内 staggered、较大 `col_row_ratio`（r4c5 相对 r5c4）与较大 pitch 对应更高的 K_geom_total 与 S；这是数据内相关性，不是普适设计规则。
- 复杂度：OLS、Ridge(alpha=1/10) 的 LOOCV 与 LOFO 均明显优于物理/均值基线；交互项/二次项虽然把 LOOCV 点估计进一步压低，但 LOFO 误差和 R² 显著恶化（见 §1、§6），是 12 点小样本过拟合的典型信号，因此不作为候选模型保存。

## 8. 适用域与域外行为

- 适用域：仅限 12 个已观测组合——`n_vias=20`，形状 `[[4, 5], [5, 4]]`，pattern ['rect', 'staggered']，`pitch_x==pitch_y` 且 pitch ∈ [1.0, 1.2, 1.4] mm，所有固定原始参数与 20 °C 耦合探测一致（容差 1e-09）。
- 域外规则：任何不满足条件的输入 → `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`；模型不输出可用于决策的点预测（预测被扣留），必须回退真实 FEMM 仿真。

| 探针 | 角色 | 域内 | 决策 | 域外原因 | 代理预测是否使用 | 预测（仅域内） |
|---|---|---|---|---|---|---|
| `in_domain_r5c4_rect_p1.2` | observed_layout | True | `IN_DOMAIN` | — | True | K=1.16348, S=1.28792 |
| `in_domain_r4c5_staggered_p1.4` | observed_layout | True | `IN_DOMAIN` | — | True | K=1.31109, S=1.47848 |
| `ood_intermediate_pitch_1.1mm` | out_of_domain_probe | False | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | unobserved_pitch_level_mm:1.1 | False | 扣留（回退真实仿真） |
| `ood_unseen_shape_r2c10_n20` | out_of_domain_probe | False | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | unobserved_shape:n_rows=2,n_cols=10; feature_outside_box:col_row_ratio | False | 扣留（回退真实仿真） |
| `ood_via_count_25_r5c5` | out_of_domain_probe | False | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | raw_parameter_out_of_domain:n_vias; unobserved_shape:n_rows=5,n_cols=5 | False | 扣留（回退真实仿真） |
| `ood_barrel_length_2.0mm` | out_of_domain_probe | False | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | raw_parameter_out_of_domain:barrel_length_mm | False | 扣留（回退真实仿真） |
| `ood_temperature_60c` | out_of_domain_probe | False | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | raw_parameter_out_of_domain:temp_c | False | 扣留（回退真实仿真） |
| `ood_pitch_x_ne_pitch_y` | out_of_domain_probe | False | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | pitch_x_not_equal_pitch_y | False | 扣留（回退真实仿真） |

## 9. 状态、限制与后续

- 状态：**`UNVERIFIED_RESEARCH_ONLY`**（`EXPLORATORY_ONLY_INSUFFICIENT_FOR_RELEASE`）；`release_gate_pass=False`；`hardware_status=NOT_RELEASED`；不注册主 DB、不改 v003、不晋级/发布。
- 未通过的发布前检查：
  - `n_samples_ge_30`：pass=False；观测：12；要求：>= 30
  - `replicated_designs_for_pure_error`：pass=False；观测：0；要求：>= 1 replicate per factor combination
  - `independent_untouched_verification_split`：pass=False；观测：no untouched split outside the 12-layout grid; LOOCV/LOFO are internal cross-validation only；要求：independent held-out family/verification designs outside the 12-layout grid
  - `variation_in_raw_geometry_material_parameters`：pass=False；观测：only pattern, n_rows/n_cols and pitch vary; n_vias, finished_diameter_mm, plating_um, barrel_length_mm, inlet_length_mm, pad_width_mm, edge_margin_mm, copper_thickness_um, temp_c, total_current_a are constant；要求：multi-level variation in raw geometry/material/operating parameters
  - `l4_measurement_validation`：pass=False；观测：none；要求：independent L4 measurements
  - `db_registered_and_official_gate`：pass=False；观测：isolated JSON candidate, not registered；要求：would violate isolation; not applicable

限制：
- Only 12 layouts exist, one FEMM coupled 2-D DC 0 Hz solve per layout; no replicate solves, so pure measurement/mesh/discretisation error cannot be separated from model error.
- Only 3 design factors vary (pattern rect/staggered, col_row_ratio 0.80/1.25 via r5c4/r4c5, pitch 1.0/1.2/1.4 mm); this is a single 2x2x3 full factorial with no variation in N (fixed 20), finished diameter, plating, barrel length, inlet, pad width, edge margin, copper thickness, temperature or current.
- LOOCV (12 folds) and leave-one-family-out (4 folds) are internal cross-validation on the same 12-point LAYOUT_SCAN-like research grid; there is no independent untouched verification split and no L4 measurement validation.
- LOFO holds out one family (shape x pattern) but the training folds still contain the same factor levels; it tests missing-corner interaction extrapolation only, not extrapolation to new N, diameters, plating, barrel length, temperature, unequal pitch_x/pitch_y, or other patterns.
- Interactions and degree-2 terms improve LOOCV slightly but degrade LOFO to negative R2 on primary target; with 12 points they are not supported and must not be selected as reliable models.
- Input is the coupled-barrel 0 Hz 2-D isothermal lumped-R_b probe (teaching coupon, isothermal 20 degC); no AC skin/proximity/eddy loss, no 3-D barrel/pad effects, no thermal feedback, no core loss.
- Coupled K_geom_total/S metrics must never be mixed with the fixed-0 V v003 L2 DC surrogate target; this candidate is isolated and is not registered in databases/simulation_factory.sqlite.
- The 12 layouts belong to the LAYOUT_SCAN engineering-study grid; they are used only inside this isolated research artifact and must never enter database training/evaluation splits or the v003 surrogate pipeline.
- Mesh refinement was recorded only for layout20-r5c4-rect-p1.0 (fine-vs-coarse |change| 0.011-0.022%, below model residuals); other 11 layouts were not mesh-converged and coupled G is exact only for the extracted FEMM discretisation.
- The model is a transparent local linear trend over 3 factors; coefficients are association within this 12-point grid, not a universal physical law or design rule.
- Hardware status NOT_RELEASED: not for manufacturing, insulation, thermal qualification, AC loss, coupled-barrel design decisions, or any design release; no promotion/release path is provided by this script.

后续若要把研究候选升级为可复用的科研模型（仍非制造放行），至少需要：

- 扩展更多几何族（不同 n_rows×n_cols、非方形/非等 pitch）、不同 N（如 12/24/32 孔）与原始材料/几何参数水平（d_finished、plating、barrel_length、pad_width、copper_thickness、温度/电流）；
- 每个组合至少重复网格/求解设置以估计离散/网格不确定度，并对更多布局做网格收敛（当前仅最佳布局有 mesh sensitivity）；
- 预留真正未触碰的外部验证族/验证集（不出现在任何 LOOCV/LOFO/选型中），并另行定义研究发布门；
- 与独立 L4 测量或 3-D/AC 证据交叉核对（当前仅为 2-D DC 0 Hz 等温耦合模型）；
- 在此之前保持 `UNVERIFIED_RESEARCH_ONLY`、`NOT_RELEASED`，仅作方法学研究记录。

## 10. 产物

- `metadata.json`：数据源/哈希/特征/推荐模型/适用域/状态限制；
- `evaluation.json`：LOOCV 与 LOFO 的全部逐折预测、误差、指标、基线对比、域探针、状态；
- `model.json`：纯 JSON 线性系数（无 pickle/joblib），仅研究用，含适用域与禁用说明；
- `loocv_predictions.csv`：主目标 `geometry_factor_total` 在 LOOCV/LOFO 下全部候选模型的逐点预测/误差表；
- `artifact_manifest.json`：上述产物（不含自身）字节数与 SHA-256；
- 文档：`docs/research/coupled_layout_candidate_v018.md`。
