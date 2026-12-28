# V0.1.5 OOD 几何族拒识验证（v003 代理模型 + 真实 FEMM 对照）

- 检查 ID：`ood_family_check_v015`；状态：**VERIFIED_OOD_REJECTED**；硬件状态：`NOT_RELEASED`
- 运行时间（UTC）：2026-12-28T12:24:32+00:00
- 模型：`via-coupon-kgeom-dc` `v003`（gpr，只读加载，refit=false，模型文件哈希前后一致：True）
- 模型 SHA-256：`ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`；metadata SHA-256：`97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`
- 数据 Hash（metadata）：`123b3f45187ef88582e0dddfc2560246d90966d478909687db777bf464c2e36b`

## 1. 域外几何族设计（未见族 `r4_staggered`）

| 参数 | 值 |
|---|---|
| n_rows × n_cols / pattern | 4 × 2 / `staggered`（N=8）|
| pitch_x × pitch_y | 1.0 × 1.0 mm |
| finished diameter / plating / barrel | 0.3 mm / 25.0 µm / 1.6 mm |
| inlet / pad_width / edge_margin | 3.0 / 4.0 / 1.2 mm |
| copper / temp / current | 35.0 µm / 20.0 °C / 1 A |

- 设计物理哈希：`47a64cf08d088545fa06c7266973366501ce518c0803ed595309c11f19ec29fd`；DB 中同物理设计样本：False（唯一性检查通过：True）
- 几何合法性：`True`（FemmViaCoupon 构造校验 + layout_mm），Lx=5.7 mm、Wy=4.0 mm、孔数=8、孔间铜桥=0.7 mm、阵列 y 跨度=3.0 mm
- OOD 理由：n_rows=4 exceeds the v003 training raw-parameter bound n_rows in [1, 3]; family r4_staggered is absent from v003 training_groups ['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect'] and test_groups ['r3_staggered']; all other geometry/material parameters equal the v003 training values.

## 2. 真实 FEMM 目标（L2 2-D DC current-flow）

- 求解状态：`PASSED` / converged=True → `VERIFIED_LIVE_DC`；FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4）
- 物理范围：DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically
- 设置：f=0.0 Hz，depth=0.034999999999999996 mm，mesh=0.15 mm，arc_max=12.0°，sigma=5.80046e+07 S/m，rho=1.724e-08 Ω·m，temp=20.0 °C
- 网格：nodes=4534，elements=8836；耗时 2.222 s

| 指标 | 值 |
|---|---|
| **K_geom,total = geometry_factor_total** | **1.329260052** |
| geometry_factor_sheet | 1.045269637 |
| sharing_factor | 2.105936522 |
| p_sheet / r_total_eff / r_total_ideal | 3.861524686e-04 W / 6.706243147e-04 Ω / 5.045094930e-04 Ω |
| r_sheet_eff / r_sheet_ideal | 3.861524686e-04 Ω / 3.694285714e-04 Ω |
| r_barrel_eff / r_barrel_ideal | 2.844718461e-04 Ω / 1.350809215e-04 Ω |
| I_in / ΣI_via / I_total | 1.000000000 A / 1.000000000 A / 1.0 A |
| 电流残差 / KCL 残差（限值 1e-05）| 0.000e+00 / 4.330e-15 |
| via 电流 min / max / mean / max/mean | 0.005482 / 0.357654 / 0.125000 A / 2.861229 |

- KCL 判定：current_residual_pass=True，kcl_residual_pass=True
- 说明：status PASSED/converged means the linear solve completed with balanced currents; numerical mesh convergence is not separately checked for this single OOD point (default mesh 0.15 mm / arc 12 deg applied).

## 3. v003 适用域判定（冻结模型，未 refit）

- 特征域：in_domain=**False**，outside_z=**1.462117**（限值 1.0），outside_features=**['n_rows']**
- 原始参数域：in_domain=**False**，outside=**['n_rows']**（n_rows=4 > 训练上界 3；其余 11 项原始参数均在训练范围内）
- 综合判定：`in_domain=False` → `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`；fallback_to_real_simulation=True
- 域门禁漏洞（domain_gate_failure）：**False**；domain_gate_effective=True

查询特征向量与域外明细：

| 特征 | 查询值 |
|---|---|
| inv_sqrt_n | 0.353553 |
| log_n | 2.079442 |
| staggered | 1.000000 |
| n_rows | 4.000000 |
| d_over_px | 0.300000 |
| d_over_py | 0.300000 |
| px_over_py | 1.000000 |
| inlet_over_width | 0.750000 |

- 域外特征 `n_rows`：value=4.0，训练域 [1.0, 3.0]，effective_std=0.683940，超出位移=1.000000，z=1.462117 > 1.0

## 4. 硬预测对照（仅观察，`would_be_used=False`）

- 若忽略域门禁硬预测：K_pred=**1.430195981**（std=0.106617682），would_be_used=**False**
- 真实目标：K_target=**1.329260052**；|K_pred-K_target|=0.100935929，相对偏差=7.5934%
- Hard prediction recorded ONLY to show what the frozen surrogate would have returned if the applicability gate were ignored. in_domain=False, so would_be_used=False; this is not a usable prediction and the error is an observation only, not a model-accuracy claim.

## 5. 临时 raw 文件清理清单

- `<TEMP>/femm_ood_check_tmp/`：3 个文件，共 457145 bytes；已删除=True

| 相对路径 | 大小 (bytes) | SHA-256 |
|---|---|---|
| `ood-r4c2-staggered-p1.0.anc` | 447837 | `48d8f2964d0166cebf2695444f020179c8fac0ffe0411626b2c754ad21a88860` |
| `ood-r4c2-staggered-p1.0.fec` | 3541 | `aab41ba6b6d63c7921e036f4be4dbd1bff0f2e8377ffe9be34b5b1bd30579ecb` |
| `ood-r4c2-staggered-p1.0.json` | 5767 | `f3904f5b9c5d4651674c911479caeca4308974fa694783063170a82d56f7ea65` |

## 6. 限制与未验证项

- Single OOD geometry family and single FEMM point (r4_staggered, 4x2 staggered, 1.0x1.0 mm); does not prove the domain gate catches every possible unseen family.
- L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only; no AC/skin/proximity/eddy-current, 3-D, thermal or insulation physics.
- Single default mesh (0.15 mm block mesh, 12 deg arc) for this OOD point; multi-level numerical mesh convergence was not run for it. KCL/current balance checks passed.
- Hard prediction error is an observation of extrapolation behavior only; in_domain=False means the surrogate must not be used for this design and the error is not a model-accuracy claim.
- The in-domain reference 3x2 staggered 1.0x1.0 mm already exists in the v003 VERIFY2 split, so no extra in-domain FEMM control was run.
- Raw .fec/.anc/.json files were hashed/size-listed and deleted; only this compact JSON and the accompanying MD survive. Main SQLite DB and v003 model artifacts were not modified.
- Research evidence only; all physical designs remain NOT_RELEASED (not fabrication-ready, not insulation- or thermally qualified).
