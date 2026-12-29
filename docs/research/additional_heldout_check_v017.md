# V0.1.7 独立补充 held-out 验证数据检查（冻结 v003 代理 + 真实 FEMM 对照）

- 检查 ID：`additional_heldout_check_v017`；状态：**VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION**（子类 `ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE`）；硬件状态：`NOT_RELEASED`
- 运行时间（UTC）：2026-12-29T02:25:15+00:00；性质：**独立观察（observation-only）**，不改变 v003 official evaluation/metrics、不改变 DB 状态、不用于任何发布授权
- 模型：`via-coupon-kgeom-dc` `v003`（gpr，只读加载，refit=false；模型文件哈希前后一致：True；官方 evaluation*.json 哈希前后一致：True；主 DB 只读且哈希前后一致：True）
- 模型 SHA-256：`ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`；metadata SHA-256：`97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`
- 数据 Hash（metadata）：`123b3f45187ef88582e0dddfc2560246d90966d478909687db777bf464c2e36b`；v003 状态未改动（DB 只读记录：`RELEASED_RESEARCH`）

## 1. 结论摘要

- **总体判定：`VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION` / `ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE`**（仅针对本次 5 个新 `r3_staggered` 物理设计的独立观察，不是官方 VERIFY2，不是模型/硬件发布）。
- H1（`r3_staggered`，3×2 staggered，pitch 1.1×1.1 mm）in_domain=True，K_pred=1.320521±0.041142 vs K_femm=1.322423，相对误差 0.1439% ≤ 2.0%，通过预注册容限（IN_DOMAIN_PASS）。
- H2（`r3_staggered`，3×3 staggered，pitch 1.3×1.1 mm）in_domain=True，K_pred=1.515637±0.039410 vs K_femm=1.518133，相对误差 0.1644% ≤ 2.0%，通过预注册容限（IN_DOMAIN_PASS）。
- H3（`r3_staggered`，3×4 staggered，pitch 1.1×1.0 mm）in_domain=True，K_pred=1.572608±0.043166 vs K_femm=1.587965，相对误差 0.9670% ≤ 2.0%，通过预注册容限（IN_DOMAIN_PASS）。
- H4（`r3_staggered`，3×2 staggered，pitch 1.3×1.2 mm）in_domain=True，K_pred=1.349842±0.038706 vs K_femm=1.344403，相对误差 0.4046% ≤ 2.0%，通过预注册容限（IN_DOMAIN_PASS）。
- H5（`r3_staggered`，3×3 staggered，pitch 1.4×1.18 mm）in_domain=True，K_pred=1.528207±0.038829 vs K_femm=1.526207，相对误差 0.1310% ≤ 2.0%，通过预注册容限（IN_DOMAIN_PASS）。
- 所有真实 FEMM L2 DC 求解均需通过 KCL/电流平衡检查；本次实际结果：H1 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=4.107825191113079e-14)；H2 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=2.4646951146678475e-14)；H3 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=5.10702591327572e-15)；H4 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=5.551115123125783e-14)；H5 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=2.3314683517128287e-15)。
- 独立汇总观察（非官方 VERIFY2）：n=5，域覆盖率=100.0%，R²=0.995051，MAPE=0.3622%，max rel error=0.9670%（H3）。
- 原始临时文件已按 SHA-256/大小清单删除（15 个文件，2184632 bytes）；v003 模型文件哈希前后一致=True，官方 evaluation*.json 哈希前后一致=True，主 DB SHA-256 前后一致=True；未 refit、未写主 DB、未改训练目录、未改官方指标/模型状态。
- std 与误差关系：平均 GPR std=0.040251，平均 |误差|=0.005439（|误差|/std 均值比例 0.135）；平均 |z|=0.131，max |z|=0.356；|误差|≤1σ 的点 5/5，≤2σ 的点 5/5。
- 新漏洞观察：**未发现超过预注册 2% 容限的域内大偏差；但 KI-14（r1_staggered 退化族域门禁漏洞）仍未关闭，本轮不覆盖该族**。
- 判据（FEMM 求解前固定）：frozen v003 metadata applicability_domain: 8-D feature box (outside_z <= 1.0) AND 12-parameter raw box (abs_tol 1e-9); in_domain = feature_in_domain AND raw_param_in_domain；容限 **2.0%**（2.0% is the in-domain relative-error tolerance already fixed before the FEMM solves of independent_family_check_v016 (about 1.83x the worst frozen v003 held-out relative error: VERIFY2 max 1.093%, VERIFY max 0.866%, TEST max 0.366%). It is carried forward unchanged and was fixed before any FEMM solve of this V0.1.7 check was executed.）。
- 点级判定：H1 `r3_staggered` 2列 pitch 1.1×1.1 = **IN_DOMAIN_PASS**；H2 `r3_staggered` 3列 pitch 1.3×1.1 = **IN_DOMAIN_PASS**；H3 `r3_staggered` 4列 pitch 1.1×1.0 = **IN_DOMAIN_PASS**；H4 `r3_staggered` 2列 pitch 1.3×1.2 = **IN_DOMAIN_PASS**；H5 `r3_staggered` 3列 pitch 1.4×1.18 = **IN_DOMAIN_PASS**。

## 2. 设计选择、唯一性与几何合法性

- 主 DB `databases/simulation_factory.sqlite` 以 `ro&immutable=1 (PRAGMA query_only=ON)` 只读打开；SHA-256 前后一致 `True`（`3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`）。
- L2 FEMM 行共 **58** 条：按 split 计数 `{'FIT': 28, 'LAYOUT_SCAN': 12, 'TEST': 4, 'VAL': 4, 'VERIFY': 5, 'VERIFY2': 5}`；其中 `r3_staggered` 共 14 条（训练集中 0 条）。
- v003 训练 id 数 = 32（等于 FIT+VAL：True）；训练族 `['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']`；TEST 族 `['r3_staggered']`（n=4）；VERIFY 族 `['r3_staggered']`（n=5）；VERIFY2 族 `['r3_staggered']`（n=5）。
- 证据缺口说明：v003 官方 held-out splits 全部只有 r3_staggered 一个家族：TEST n=4、VERIFY n=5、VERIFY2 n=5；因此 KI-02 的 'VERIFY2 仅 5 点且同族' 证据缺口包含两层：点数少（n=5）与同族（全部 r3_staggered）。本检查在同一 held-out 家族内新增 5 个未进入任何 DB 行的全新物理设计，补充点数证据；但由于仍是同一 r3_staggered 族，不解决跨族覆盖问题，也不能替代未见族检查（KI-14 仍未关闭）。
- 选择原则：选择非退化（n_rows=3，奇数行真实错位 px/2）、有代表性的 r3_staggered 新组合：覆盖 n_cols=2/3/4（N=6/9/12）、px∈{1.1,1.3,1.4 max}、py∈{1.0 min,1.1,1.18,1.2 max}，包含内部 off-grid 点（H1 1.1×1.1、H2 1.3×1.1）与域边界点（H3 py=1.0 且 N=12 边界、H4 py=1.2/d_py 下界、H5 px=1.4/d_px 下界且 px/py=1.1864 接近特征上界 1.2）。五个组合均不在 DB 任一 split（含 LAYOUT_SCAN）中，且满足 v003 原始参数盒与 8-D 特征盒。
- 非退化说明：所有点 n_rows=3>=2，staggered 奇数行沿 x 平移 px/2，孔位不与同参数 rect 布局重合，避免 v016 r1_staggered (n_rows=1) 的退化布局问题；物理设计哈希与孔位布局签名均唯一。
- 同族限制（如实声明）：r3_staggered 已在 v003 训练 metadata 的 test_groups 中，并用于官方 TEST/VERIFY/VERIFY2 评估；本检查的设计没有进入 v003 训练/验证/拟合数据（DB 中无对应行），对拟合模型是真正 held-out，但不是 '未见几何族'，不能用来证明域门禁对未见族有效。
- FEMM 求解前域预检全部通过：`True`（outside_z={'H1': 0.0, 'H2': 0.0, 'H3': 0.0, 'H4': 0.0, 'H5': 0.0}，原始参数域 outside={'H1': [], 'H2': [], 'H3': [], 'H4': [], 'H5': []}）；原始参数盒范围 `{'n_rows': [1, 3], 'n_cols': [2, 4], 'pitch_x_mm': [1.0, 1.4], 'pitch_y_mm': [1.0, 1.2], 'other_raw_params_fixed_at_training_values': True}`；8-D 特征盒附加约束：px/py <= 1.2 (feature upper bound; lower bound 1.0/1.2=0.8333 is automatic for raw px>=1.0, py<=1.2); the pitch box is continuous, so the five points are a representative non-exhaustive subset rather than a grid enumeration；All 14 existing DB r3_staggered rows use discrete grid pitches px in {1.0,1.2,1.4} and py in {1.0,1.2}; DB already has 14 distinct (n_cols, px, py) combinations of r3_staggered and the 5 new designs are all absent off-grid combinations (px=1.1/1.3/1.4, py=1.0/1.1/1.18/1.2)。
- LAYOUT_SCAN: 12 rows, families ['r4_rect', 'r4_staggered', 'r5_rect', 'r5_staggered'], n_rows [4, 5], pad_width_mm [6.5]; outside the v003 raw domain (n_rows>3, pad_width 6.5>4.0) and not used in training/evaluation.

DB 中已有的 r3_staggered 设计（只读 census）：sample-test-r3_staggered-1-kg (TEST, 2列 1.2×1.2)；sample-test-r3_staggered-2-kg (TEST, 3列 1.2×1.2)；sample-test-r3_staggered-3-kg (TEST, 4列 1.2×1.2)；sample-test-r3_staggered-4-kg (TEST, 3列 1.0×1.2)；sample-verify-r3_staggered-1-kg (VERIFY, 2列 1.4×1.2)；sample-verify-r3_staggered-2-kg (VERIFY, 3列 1.4×1.2)；sample-verify-r3_staggered-3-kg (VERIFY, 4列 1.4×1.2)；sample-verify-r3_staggered-4-kg (VERIFY, 4列 1.0×1.0)；sample-verify-r3_staggered-5-kg (VERIFY, 2列 1.2×1.0)；sample-verify2-r3_staggered-1-kg (VERIFY2, 2列 1.0×1.0)；sample-verify2-r3_staggered-2-kg (VERIFY2, 4列 1.2×1.0)；sample-verify2-r3_staggered-3-kg (VERIFY2, 3列 1.0×1.0)；sample-verify2-r3_staggered-4-kg (VERIFY2, 3列 1.2×1.0)；sample-verify2-r3_staggered-5-kg (VERIFY2, 4列 1.0×1.2)。

| 点 | 族 | n_rows × n_cols / pattern (N) | pitch_x × pitch_y (mm) | 固定参数 | 物理设计哈希 | 孔位签名 | DB 同物理/同孔位匹配 |
|---|---|---|---|---|---|---|---|
| H1 | `r3_staggered` | 3 × 2 / `staggered` (6 孔) | 1.1 × 1.1 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `5f433163f044a789009958e130c9b8acdb9355eb20f1eea2aa70a42239187abd` | `b2884fe638dd199fe1fbf10c624903d5b8a32147ba4e713f2fc797f0cdd55cd7` | 物理 [] / 孔位 [] |
| H2 | `r3_staggered` | 3 × 3 / `staggered` (9 孔) | 1.3 × 1.1 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `5d9df851e4f615801a3364460c18e45894e7a747dc0e08088f8d0ecf96ef75dd` | `2734cb040e4494d8bc4cdbdd7d0d07332a8492c2c7d5b05b09d43d27b9fd5551` | 物理 [] / 孔位 [] |
| H3 | `r3_staggered` | 3 × 4 / `staggered` (12 孔) | 1.1 × 1.0 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `76b6ebddc0772152f77c9c43d1527eb6e9e1d74b67a4a1ae38f78f49d9da7356` | `0f74f6d9d3e1bb2d22658081667694d5249656b579a6c1482609e2d4d8e1307f` | 物理 [] / 孔位 [] |
| H4 | `r3_staggered` | 3 × 2 / `staggered` (6 孔) | 1.3 × 1.2 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `a5c12561afa7565a0a16c51385616a63269a741baf85b53ca7a272e8a676ce18` | `95e9d459b20c2f2c5476f88c15a64d0305225b85e20acf34d93421711b64b228` | 物理 [] / 孔位 [] |
| H5 | `r3_staggered` | 3 × 3 / `staggered` (9 孔) | 1.4 × 1.18 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `a181f38e485e67835422d382598254fc6222f796885aed9e650f0066b06a0ae4` | `fccadb0e7998a24dc645ffaed9c5ebe4b99a42aa9ca1194cad6e710c6e92f311` | 物理 [] / 孔位 [] |

几何合法性与布局：

| 点 | 几何校验全部通过 | Lx × Wy (mm) | 孔数 | 孔间铜桥 (mm) | y 跨度 (mm) | x 错位跨度 (mm) | 孔位布局 (mm) | 五点互不重复 |
|---|---|---|---|---|---|---|---|---|
| H1 | True | 5.850 × 4.000 | 6 | 0.8 | 2.2 | 1.65 | staggered, holes=[(3.0, 0.9), (4.1, 0.9), (3.55, 2.0), (4.65, 2.0), (3.0, 3.1), (4.1, 3.1)] | True |
| H2 | True | 7.450 × 4.000 | 9 | 0.8 | 2.2 | 3.25 | staggered, holes=[(3.0, 0.9), (4.3, 0.9), (5.6, 0.9), (3.65, 2.0), (4.95, 2.0), (6.25, 2.0), (3.0, 3.1), (4.3, 3.1), (5.6, 3.1)] | True |
| H3 | True | 8.050 × 4.000 | 12 | 0.7 | 2.0 | 3.85 | staggered, holes=[(3.0, 1.0), (4.1, 1.0), (5.2, 1.0), (6.3, 1.0), (3.55, 2.0), (4.65, 2.0), (5.75, 2.0), (6.85, 2.0), (3.0, 3.0), (4.1, 3.0), (5.2, 3.0), (6.3, 3.0)] | True |
| H4 | True | 6.150 × 4.000 | 6 | 0.9 | 2.4 | 1.95 | staggered, holes=[(3.0, 0.8), (4.3, 0.8), (3.65, 2.0), (4.95, 2.0), (3.0, 3.2), (4.3, 3.2)] | True |
| H5 | True | 7.700 × 4.000 | 9 | 0.88 | 2.36 | 3.5 | staggered, holes=[(3.0, 0.82), (4.4, 0.82), (5.8, 0.82), (3.7, 2.0), (5.1, 2.0), (6.5, 2.0), (3.0, 3.18), (4.4, 3.18), (5.8, 3.18)] | True |

- 唯一性汇总：Each of the five points was checked BEFORE any FEMM run against all 58 PASSED L2 FEMM rows in the main DB by (a) canonical physical_design_hash over RAW_DOMAIN_PARAMS + pattern, and (b) its 2-D hole-layout signature (Lx, Wy, depth, hole x/y coordinates, pattern-label free). All five are unique on both checks, unique against all 82 DB samples (physical hash; the 24 L1_DOWELL rows carry no coupon geometry), unique against the v015 OOD and v016 artifact designs, and mutually distinct.

## 3. 真实 FEMM 目标（L2 2-D DC current-flow，1 A，默认 mesh 0.15 mm / arc 12°）

- 运行计时：总 FEMM 耗时 7.181 s（时间盒 60 s，within_time_box=True）；单次 FemmSession 内置锁。

| 点 | 求解状态 | K_geom,total | K_geom,sheet | sharing_factor | p_sheet (W) | R_total_eff (Ω) | R_total_ideal (Ω) | I_in (A) | ΣI_via (A) | 电流残差 | KCL 残差 | nodes / elements | 耗时 (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| H1 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.322423204** | 1.049378671 | 1.882478895 | 3.876704632e-04 | 7.267197751e-04 | 5.495364668e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 4.108e-14 | 4315 / 8403 | 1.065 |
| H2 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.518132611** | 1.052130258 | 2.951894719 | 3.886869780e-04 | 7.431266748e-04 | 4.895005017e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 2.465e-14 | 4295 / 8376 | 1.367 |
| H3 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.587964507** | 1.050539862 | 3.792643191 | 3.880994404e-04 | 7.296419320e-04 | 4.594825191e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 5.107e-15 | 4535 / 8859 | 1.256 |
| H4 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.344402574** | 1.052875615 | 1.942368520 | 3.889623344e-04 | 7.387982406e-04 | 5.495364668e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 5.551e-14 | 4252 / 8277 | 1.105 |
| H5 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.526207385** | 1.053816167 | 2.979626284 | 3.893098013e-04 | 7.470792807e-04 | 4.895005017e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 2.331e-15 | 4249 / 8282 | 2.389 |

详细 FEMM 指标（每点 via 电流、桶阻、电流极值）：

- H1 `v017-r3c2-staggered-p1.1x1.1`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=3.876704632e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=3.390493119e-04 Ω，R_barrel_ideal=1.801078954e-04 Ω；via 电流 min/max/mean/max_over_mean=0.011505/0.380764/0.166667 A/2.284587；via_currents_a=[0.380764466, 0.04279249, 0.141384519, 0.011505203, 0.380763416, 0.042789905]；KCL pass=True/True。
- H2 `v017-r3c3-staggered-p1.3x1.1`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=3.886869780e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=3.544396968e-04 Ω，R_barrel_ideal=1.200719303e-04 Ω；via 电流 min/max/mean/max_over_mean=0.000798/0.393111/0.111111 A/3.537995；via_currents_a=[0.393110524, 0.035588225, 0.003701776, 0.128570308, 0.006058035, 0.000797909, 0.392837559, 0.035629306, 0.003706358]；KCL pass=True/True。
- H3 `v017-r3c4-staggered-p1.1x1.0`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=3.880994404e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=3.415424916e-04 Ω，R_barrel_ideal=9.005394770e-05 Ω；via 电流 min/max/mean/max_over_mean=0.000247/0.385466/0.083333 A/4.625595；via_currents_a=[0.385259911, 0.042134934, 0.006176794, 0.001151871, 0.124040544, 0.005570141, 0.000528041, 0.000246849, 0.385466279, 0.042100732, 0.00617211, 0.001151795]；KCL pass=True/True。
- H4 `v017-r3c2-staggered-p1.3x1.2`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=3.889623344e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=3.498359062e-04 Ω，R_barrel_ideal=1.801078954e-04 Ω；via 电流 min/max/mean/max_over_mean=0.010175/0.387476/0.166667 A/2.324859；via_currents_a=[0.387444169, 0.035173202, 0.144568287, 0.010175219, 0.387476466, 0.035162658]；KCL pass=True/True。
- H5 `v017-r3c3-staggered-p1.4x1.18`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=3.893098013e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=3.577694794e-04 Ω，R_barrel_ideal=1.200719303e-04 Ω；via 电流 min/max/mean/max_over_mean=0.000607/0.394148/0.111111 A/3.547329；via_currents_a=[0.394104079, 0.032079184, 0.002611422, 0.135213997, 0.006518316, 0.000607082, 0.394147698, 0.032105323, 0.002612899]；KCL pass=True/True。
- 网格说明：status PASSED/converged means the linear solve completed with balanced currents; numerical mesh convergence is not separately checked for these single points (default mesh 0.15 mm / arc 12 deg applied).

## 4. v003 冻结模型评估（只读、未 refit）

| 点 | 查询特征 (inv_sqrt_n, log_n, staggered, n_rows, d/px, d/py, px/py, inlet/W) | 特征域 in_domain / outside_z / outside_features | 原始参数域 in_domain / outside | 综合 in_domain / 决策 |
|---|---|---|---|---|
| H1 | [0.408248, 1.791759, 1.0, 3.0, 0.272727, 0.272727, 1.0, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |
| H2 | [0.333333, 2.197225, 1.0, 3.0, 0.230769, 0.272727, 1.181818, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |
| H3 | [0.288675, 2.484907, 1.0, 3.0, 0.272727, 0.3, 1.1, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |
| H4 | [0.408248, 1.791759, 1.0, 3.0, 0.230769, 0.25, 1.083333, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |
| H5 | [0.333333, 2.197225, 1.0, 3.0, 0.214286, 0.254237, 1.186441, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |

| 点 | K_pred | std | would_be_used | 预测性质 | K_target (FEMM) | abs err | signed err | rel err (%) | z=(pred-target)/std | std/|err| | |err|≤1σ | ≤2% 容限 | 点级判定 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| H1 | **1.320520822** | 0.041142493 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.322423204** | 0.001902382 | -0.001902382 | **0.1439%** | -0.046 | 21.627 | True | True | `IN_DOMAIN_PASS` |
| H2 | **1.515637306** | 0.039410265 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.518132611** | 0.002495306 | -0.002495306 | **0.1644%** | -0.063 | 15.794 | True | True | `IN_DOMAIN_PASS` |
| H3 | **1.572608238** | 0.043165672 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.587964507** | 0.015356269 | -0.015356269 | **0.9670%** | -0.356 | 2.811 | True | True | `IN_DOMAIN_PASS` |
| H4 | **1.349841685** | 0.038705937 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.344402574** | 0.005439111 | +0.005439111 | **0.4046%** | +0.141 | 7.116 | True | True | `IN_DOMAIN_PASS` |
| H5 | **1.528207213** | 0.038828639 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.526207385** | 0.001999828 | +0.001999828 | **0.1310%** | +0.052 | 19.416 | True | True | `IN_DOMAIN_PASS` |

- 判据：frozen v003 metadata applicability_domain: 8-D feature box (outside_z <= 1.0) AND 12-parameter raw box (abs_tol 1e-9); in_domain = feature_in_domain AND raw_param_in_domain；容限 2.0%：2.0% is the in-domain relative-error tolerance already fixed before the FEMM solves of independent_family_check_v016 (about 1.83x the worst frozen v003 held-out relative error: VERIFY2 max 1.093%, VERIFY max 0.866%, TEST max 0.366%). It is carried forward unchanged and was fixed before any FEMM solve of this V0.1.7 check was executed.
- 点级规则：FEMM_FAILED if FEMM not verified; OOD_REJECTED if in_domain=False (fallback, would_be_used=False, prediction observation-only); IN_DOMAIN_PASS if in_domain=True, FEMM verified and rel_error <= 2.0%; IN_DOMAIN_LARGE_DEVIATION (domain_gate_failure) if in_domain=True, FEMM verified and rel_error > 2.0%
- 总体规则：FAILED if any FEMM failure, integrity/cleanup failure or any IN_DOMAIN_LARGE_DEVIATION (gate loophole); VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION if all points IN_DOMAIN_PASS (observation-only status, not a model/hardware release); VERIFIED_OOD_REJECTED if all points OOD_REJECTED; MIXED if FEMM/integrity/cleanup are OK and points are a mixture of IN_DOMAIN_PASS and OOD_REJECTED only

## 5. 独立观察汇总与官方指标对照（仅参考，不修改官方评估）

- Independent observation on five new r3_staggered designs only. It is NOT the official v003 evaluation, does not modify evaluation.json / evaluation_verify*.json, DB status or model files, and is not authorized for release.

| 数据集 | n | 域覆盖率 | R² | MAPE (%) | max rel err (%) | 说明 |
|---|---|---|---|---|---|---|
| **本次 V0.1.7 独立观察（新 r3_staggered）** | 5 | 100.0% | **0.995051** | **0.3622** | **0.9670** | 独立观察，不进入官方评估/DB |
| 官方 VERIFY2（仅只读引用） | 5 | 100.0% | 0.989194 | 0.5954 | 1.0931 | v003 官方 evaluation_verify2.json，未改动 |
| 官方 VERIFY（仅只读引用） | 5 | 100.0% | 0.995885 | 0.4018 | 0.8655 | v003 官方 evaluation_verify.json，未改动 |
| 官方 TEST（仅只读引用） | 4 | 100.0% | 0.998564 | 0.2276 | 0.3660 | v003 官方 evaluation.json test_metrics_independent，未改动 |

- 官方评估文件 SHA-256 前后一致：`True`；`official_v003_metrics_modified=False`。
- 本次独立观察与官方 VERIFY2 的差异仅用于展示 v003 在额外新物理设计上的泛化表现；**不能**替换或覆盖 official VERIFY2/TEST/VERIFY 指标，**不能**用于模型晋级/回滚、DB 写入或发布授权（KI-02/KI-14 不因本检查自动关闭）。

## 6. 模型 / DB / 官方评估文件完整性与未改动声明

- 冻结模型文件哈希前后一致：`True`；`model.joblib` `ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`；`metadata.json` `97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`。
- 官方评估文件哈希前后一致：`True`：`evaluation.json` `f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999`；`evaluation_verify.json` `9b9a4040ee79ff77ef92b1fafa6c4fd5718c38e9ab5f4b11b96078761703eaf1`；`evaluation_verify2.json` `7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e`。
- 主 SQLite DB 只读、SHA-256 前后一致：`True`（`3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`）；未插入/更新任何行，未写入训练目录。
- v003 未重训、未修改、未改变模型状态（DB 中只读记录仍为 `RELEASED_RESEARCH`；本检查不调用任何模型晋级/回滚，未 refit）。
- 官方指标未修改：`False`；主 DB 写入：`False`；训练数据修改：`False`。

## 7. 临时 raw 文件清理清单

- `<TEMP>/femm_v003_extra_tmp/`：15 个文件，共 **2184632** bytes；已删除=True（2026-12-29T02:26:37+00:00）；清理后目录存在=False。
- 按点：{"H1": {"files": 3, "bytes": 436571, "file_names": ["v017-r3c2-staggered-p1.1x1.1.anc", "v017-r3c2-staggered-p1.1x1.1.fec", "v017-r3c2-staggered-p1.1x1.1.json"]}, "H2": {"files": 3, "bytes": 433495, "file_names": ["v017-r3c3-staggered-p1.3x1.1.anc", "v017-r3c3-staggered-p1.3x1.1.fec", "v017-r3c3-staggered-p1.3x1.1.json"]}, "H3": {"files": 3, "bytes": 455952, "file_names": ["v017-r3c4-staggered-p1.1x1.0.anc", "v017-r3c4-staggered-p1.1x1.0.fec", "v017-r3c4-staggered-p1.1x1.0.json"]}, "H4": {"files": 3, "bytes": 430127, "file_names": ["v017-r3c2-staggered-p1.3x1.2.anc", "v017-r3c2-staggered-p1.3x1.2.fec", "v017-r3c2-staggered-p1.3x1.2.json"]}, "H5": {"files": 3, "bytes": 428487, "file_names": ["v017-r3c3-staggered-p1.4x1.18.anc", "v017-r3c3-staggered-p1.4x1.18.fec", "v017-r3c3-staggered-p1.4x1.18.json"]}}

| 相对路径 | 大小 (bytes) | SHA-256 |
|---|---|---|
| `v017-r3c2-staggered-p1.1x1.1.anc` | 427873 | `ecc4f8a99719fa8dcc319fee8458bddf91570f8100b9b6613a614da3a3d00328` |
| `v017-r3c2-staggered-p1.1x1.1.fec` | 3146 | `f2c37f92458788f10146837226ec572e95a0c2fb8512895d46e3bbef51658a5a` |
| `v017-r3c2-staggered-p1.1x1.1.json` | 5552 | `d835bf53e09d50cfe1a40300e230063ad04c2aafe09066bf947c139533fa20a1` |
| `v017-r3c2-staggered-p1.3x1.2.anc` | 421457 | `10e31b7a6e960afb297c4ac1214ee231495f827bf9a21777ac5405405fe33e1b` |
| `v017-r3c2-staggered-p1.3x1.2.fec` | 3146 | `799c87044a1aa361523fec2e20dba6c31b07fc26816171d959bd747b65d0612b` |
| `v017-r3c2-staggered-p1.3x1.2.json` | 5524 | `fd1e2d5fad95342a4bc43ede39c3d8d40ab33ecfecb4b686573f068ae0f5d2fd` |
| `v017-r3c3-staggered-p1.3x1.1.anc` | 423200 | `2a9f692295050c77e1b1d2ecbf64419da156999ae525e71fb9ad11e1d29b9996` |
| `v017-r3c3-staggered-p1.3x1.1.fec` | 4164 | `e465bcfc2ab015b5b29234e9d76561a6c25d1c69eed7a2630f54321bda5afacd` |
| `v017-r3c3-staggered-p1.3x1.1.json` | 6131 | `fac195a0fbb84b90d769ab0de144a610942b7f494b7bf2e4d5a96c9cb7cb87c6` |
| `v017-r3c3-staggered-p1.4x1.18.anc` | 418371 | `cd065f581f9418c70c65f87cb00185b9d40c6a0c03a5feef5ab3773084b8ad51` |
| `v017-r3c3-staggered-p1.4x1.18.fec` | 4136 | `9aeb30c35b7b5050ecce32222f3b0b3e23854b5485afd254a92307b53f3fd055` |
| `v017-r3c3-staggered-p1.4x1.18.json` | 5980 | `98b5cea39f3093b1699ab6c32f0b40d19f001083621a14327ce497ecd9dcf356` |
| `v017-r3c4-staggered-p1.1x1.0.anc` | 444659 | `5c46472ed080a01ad27d5f9575642f9023d162a948cca04ff8007072fbb93c77` |
| `v017-r3c4-staggered-p1.1x1.0.fec` | 4753 | `e1f339749780c7acfe36d2e8983aaa698e34b3c8ae33b312df7f35f8b7c21ff3` |
| `v017-r3c4-staggered-p1.1x1.0.json` | 6540 | `94d17f13f851e3bcb9710394573c48954f58a471119361ae18f8eb41aab6992c` |

## 8. 限制与未验证项

- All five new designs belong to the same held-out family r3_staggered (n_rows=3 staggered); this supplements the small-n VERIFY2 evidence gap (5 new unique points) but does NOT provide a new geometry family, does NOT close KI-02's 'same family' limitation, and does NOT close KI-14 (v016 r1_staggered degenerate-family domain-gate loophole remains OPEN; v003 should not be used for that joint feature/class until the gate is fixed and revalidated).
- Five designs are a representative, non-exhaustive subset of the continuous in-box r3_staggered pitch region; not all remaining combinations were solved.
- L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only; no AC skin/proximity/eddy-current, 3-D, thermal or insulation physics; single default mesh (0.15 mm block mesh, 12 deg arc) per point, no multi-level mesh-convergence study for these new points; KCL/current balance pass does not prove numerical mesh convergence.
- The 2.0% in-domain tolerance is the pre-registered engineering criterion carried from v016 (grounded in frozen v003 held-out errors), not a manufacturer specification; it does not release hardware.
- Independent observation only: the five points were NOT inserted into the main DB, were NOT used to refit/select/tune v003, and do NOT modify official evaluation.json / evaluation_verify*.json / model status. The summary R^2/MAPE/max relative error/domain coverage is not the official VERIFY2 result and must not be used for model promotion, rollback or any release authorization.
- Physics model scope unchanged: DC L2 FEMM 2-D coupon, fixed-0 V via electrodes, research-only correction (NOT_RELEASED); not fabrication-ready, not insulation- or thermally qualified, not safe to energize.
- Raw .fec/.anc/.json files were hash/size-listed and deleted; only this compact JSON and the accompanying MD survive. Main SQLite DB, v003 model artifacts and official evaluation files were not modified.
