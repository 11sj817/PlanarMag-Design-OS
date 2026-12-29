# V0.1.8 多族独立 FEMM 验证数据与冻结 v003 观察检查

- 检查 ID：`multifamily_femm_check_v018`；状态：**VERIFIED_MULTIFAMILY_OBSERVATION**（子类 `MIXED_IN_DOMAIN_PASS_AND_OOD_REJECTED_NO_CURRENT_GATE_LOOPHOLE`）；硬件状态：`NOT_RELEASED`
- 运行时间（UTC）：2026-12-29T05:27:48+00:00 → 2026-12-29T05:28:01+00:00
- 性质：**仅观察（observation-only）**；**不是官方 VERIFY2**；**不关闭 KI-14**；不修改 v003 official evaluation/metrics、不重训/refit、不写主 DB、不授权任何发布/制造。
- 模型：`via-coupon-kgeom-dc` `v003`（只读加载；`model.joblib` SHA-256 `ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`，`metadata.json` SHA-256 `97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`，data_hash `123b3f45187ef88582e0dddfc2560246d90966d478909687db777bf464c2e36b`；前后一致=True）。
- 适用域门禁版本：`domain.py` 快照 SHA-256 `a73682da3c9f0dd293167a3e4da23349f6e7f2cbd4ca30b519250fc2c45a60bf`（engine `in_memory_readonly_snapshot_exec_of_domain_py`，运行期间文件变化=False）；保存的 `domain_gate_general_support_v018.json` 存在=True（只读优先引用其门禁元数据，SHA-256 `693f295cbf06ccfca40bcefbabd86f834424b7d5b8594cb09f7a5ee8cfb11777`，状态 `VERIFIED_OFFLINE_GATE_GENERALIZATION`，其 `module_sha256_at_generation` 与本次快照一致=True；逐点域判定由上述代码快照计算）。

## 1. 结论摘要

- **总体判定：`VERIFIED_MULTIFAMILY_OBSERVATION` / `MIXED_IN_DOMAIN_PASS_AND_OOD_REJECTED_NO_CURRENT_GATE_LOOPHOLE`**（仅描述本次 10 个新物理设计上的真实 FEMM 求解、完整性、清理与冻结 v003 在当前门禁下的行为；不是模型/硬件发布）。
- M1（`r1_staggered`，1×2 `staggered`，pitch 1.1×1.1 mm） 当前门禁 OOD 拒识（joint out ['degenerate_staggered_joint_feature']）→ fallback_to_real_simulation=True，would_be_used=False；硬预测仅观察：K_pred=1.222020±0.054798 vs K_femm=1.1853881786156442，相对误差 3.0903%。
- M2（`r1_staggered`，1×3 `staggered`，pitch 1.3×1.2 mm） 当前门禁 OOD 拒识（joint out ['degenerate_staggered_joint_feature']）→ fallback_to_real_simulation=True，would_be_used=False；硬预测仅观察：K_pred=1.454201±0.038814 vs K_femm=1.394435019088812，相对误差 4.286%。
- M3（`r1_staggered`，1×4 `staggered`，pitch 1.1×1.0 mm） 当前门禁 OOD 拒识（joint out ['degenerate_staggered_joint_feature']）→ fallback_to_real_simulation=True，would_be_used=False；硬预测仅观察：K_pred=1.576582±0.057380 vs K_femm=1.519969428832458，相对误差 3.7246%。
- M4（`r1_staggered`，1×4 `staggered`，pitch 1.4×1.2 mm） 当前门禁 OOD 拒识（joint out ['degenerate_staggered_joint_feature']）→ fallback_to_real_simulation=True，would_be_used=False；硬预测仅观察：K_pred=1.666363±0.038769 vs K_femm=1.5933103027219018，相对误差 4.5849%。
- M5（`r4_staggered`，4×2 `staggered`，pitch 1.2×1.1 mm） 当前门禁 OOD 拒识（feature out ['n_rows']；raw out ['n_rows']）→ fallback_to_real_simulation=True，would_be_used=False；硬预测仅观察：K_pred=1.458841±0.101774 vs K_femm=1.3596992248349118，相对误差 7.2915%。
- M6（`r4_staggered`，4×3 `staggered`，pitch 1.2×1.1 mm） 当前门禁 OOD 拒识（feature out ['n_rows']；raw out ['n_rows']）→ fallback_to_real_simulation=True，would_be_used=False；硬预测仅观察：K_pred=1.561172±0.102799 vs K_femm=1.4930725061596184，相对误差 4.5611%。
- M7（`r2_rect`，2×3 `rect`，pitch 1.1×1.1 mm） 在当前门禁下 in_domain=True，K_pred=1.395047±0.009875 vs K_femm=1.395442，相对误差 0.0283% ≤ 2.0% → IN_DOMAIN_PASS。
- M8（`r2_rect`，2×2 `rect`，pitch 1.3×1.1 mm） 在当前门禁下 in_domain=True，K_pred=1.234905±0.014200 vs K_femm=1.238131，相对误差 0.2605% ≤ 2.0% → IN_DOMAIN_PASS。
- M9（`r3_rect`，3×3 `rect`，pitch 1.1×1.1 mm） 在当前门禁下 in_domain=True，K_pred=1.385855±0.009876 vs K_femm=1.386228，相对误差 0.0269% ≤ 2.0% → IN_DOMAIN_PASS。
- M10（`r3_rect`，3×4 `rect`，pitch 1.1×1.0 mm） 在当前门禁下 in_domain=True，K_pred=1.471871±0.017455 vs K_femm=1.472992，相对误差 0.0761% ≤ 2.0% → IN_DOMAIN_PASS。
- 退化 `r1_staggered`（n_rows=1）新大偏差证据：4/4 点 （['M1', 'M2', 'M3', 'M4']）在旧边际门禁（feature∧raw 盒）下会被接纳，硬预测相对误差平均 3.9215%、最大 4.5849%（全部高估 K_target=True），超过 2.0% 容限；当前门禁（联合特征支持）已将其全部拒识为 OOD_REJECTED，因此当前门禁下无新门禁漏洞（no new gate loophole），但 KI-14 仍 OPEN、v003 在该联合特征上的精度缺陷被新数据再次确认。
- 未见非退化族 `r4_staggered`（n_rows=4，n=2）均同时被 feature 盒与 raw 盒拒识（OOD_REJECTED，fallback）；硬预测相对误差仅观察：{'M5': 7.2915, 'M6': 4.5611}%。
- 真实 FEMM 求解汇总：M1 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=7.99e-15, nodes=4004)；M2 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=7.47e-14, nodes=3782)；M3 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=1.09e-13, nodes=3738)；M4 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=7.12e-14, nodes=3565)；M5 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=4.82e-14, nodes=4487)；M6 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=5.24e-14, nodes=4658)；M7 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=3.95e-14, nodes=4180)；M8 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=1.41e-14, nodes=4200)；M9 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=2.18e-14, nodes=4477)；M10 `VERIFIED_LIVE_DC` (i_in_res=0, kcl_res=9.44e-15, nodes=4617)。
- 观测汇总（非官方 VERIFY2）：n=10，FEM 成功=10，当前门禁域覆盖率=40.0%（4/10），当前门禁 in-domain max rel err=0.2605%；大偏差点（当前门禁）=[]；新大偏差证据（退化 r1_staggered，旧边际门禁观察）=True；本检查为 observation-only，不是官方 VERIFY2，不修改官方指标/模型/DB，不关闭 KI-14，不授权发布。
- 原始临时文件已逐文件 SHA-256/大小登记并删除（30 个文件，4211030 bytes；删除后目录仍存在=False）；v003 模型/官方 evaluation 文件/历史 v015-v017 artifact 哈希前后一致=True/True/True；主 DB 只读哈希前后一致=True。
- 判据（FEMM 求解前固定）：feature 8-D box (outside_z <= 1.0) AND 12-parameter raw box (abs_tol 1e-9) AND joint-feature support (current domain.py snapshot)；域内相对误差容限 **2.0%**（2.0% is the in-domain relative-error tolerance pre-registered before the FEMM solves of independent_family_check_v016 / additional_heldout_check_v017 (about 1.83x the worst frozen v003 held-out relative error: VERIFY2 max 1.093%, VERIFY max 0.866%, TEST max 0.366%); it is carried forward unchanged before any FEMM solve of this V0.1.8 check.）。

## 2. 数据库只读 census 与设计唯一性

- 主 DB `databases/simulation_factory.sqlite` 以 `ro&immutable=1 (PRAGMA query_only=ON)` 只读打开；全部 82 条样本（其中 L2 PASSED FEMM 58 条、非 L2 24 条）；SHA-256 前后一致=True（`3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`）。
- L2 按 split：`{'FIT': 28, 'LAYOUT_SCAN': 12, 'TEST': 4, 'VAL': 4, 'VERIFY': 5, 'VERIFY2': 5}`；按族：`{'r1_rect': 7, 'r2_rect': 8, 'r2_staggered': 9, 'r3_rect': 8, 'r3_staggered': 14, 'r4_rect': 3, 'r4_staggered': 3, 'r5_rect': 3, 'r5_staggered': 3}`；训练 id 数=32（=FIT+VAL：True）；训练族 `['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']`，TEST 族 `['r3_staggered']`，VERIFY/VERIFY2 族 `['r3_staggered']`/`['r3_staggered']`。
- 另与 v015/v016/v017 已存检查的 9 个设计（v015=1, v016=3, v017=5）按物理设计哈希与孔位布局签名逐一比对；库内已有 r1_rect 的 (n_cols,px) 组合、r2_rect/r3_rect 网格点、r3_staggered 14 个点以及 v015 的 4x2 1.0x1.0 均被避开。

| 点 | 族 | pattern / n_rows×n_cols (N) | pitch_x × pitch_y (mm) | 角色 | 物理设计哈希 | 孔位签名 | DB 物理/孔位匹配 | 历史检查匹配 |
|---|---|---|---|---|---|---|---|---|
| M1 | `r1_staggered` | `staggered` 1×2 (2) | 1.1 × 1.1 | degenerate_r1_staggered | `ef34075b39aee2cddeaaf8f89144188828ff413e530db675c742c036d8c2147d` | `8b0d0f82cb3ebf45498da8afb10b11936e022b8ba3dcfafa288fd8d9a5d436fb` | [] / [] | [] |
| M2 | `r1_staggered` | `staggered` 1×3 (3) | 1.3 × 1.2 | degenerate_r1_staggered | `346033677cd178b348c3b4806a09c8b15c05728c5c6886c1fc9ae01cee687286` | `62ecb221f19c7a63dbb6d07111b872017ff4d112acbdd5aabf83d013aa136c7a` | [] / [] | [] |
| M3 | `r1_staggered` | `staggered` 1×4 (4) | 1.1 × 1.0 | degenerate_r1_staggered | `ebef24cb2f8bbf15d172093602a6002e5eb5bfbad44328d99434e67a8c1ee671` | `e04cebfd3dcd0d89696dd1900475efbc053aac611df1c8d83b7ad6af72992262` | [] / [] | [] |
| M4 | `r1_staggered` | `staggered` 1×4 (4) | 1.4 × 1.2 | degenerate_r1_staggered | `8d56b06ebbf8740144018be048cbde0bc6f498387f79e718cac5bdf0083ca020` | `c711ee04d82f5372d50efe345beac14b579aaf06145d3693234f84acd868a8e4` | [] / [] | [] |
| M5 | `r4_staggered` | `staggered` 4×2 (8) | 1.2 × 1.1 | ood_new_family_r4_staggered | `b5e64417c96c1a7b7662db0ec7e314d95fe225faea5b69647dc3a0a998df765f` | `1433ed3fab9fc2863eb57738bcccb276a61294bdbedfb5ea0b7c0420a9ca49f7` | [] / [] | [] |
| M6 | `r4_staggered` | `staggered` 4×3 (12) | 1.2 × 1.1 | ood_new_family_r4_staggered | `6a0b8dabdaefb90a6c2cf36e3ecc73ca2cfccfdb3941588ef515cd65d351c704` | `130044534b7c8d813a59d615453a0091fdcbd273f653626c54cf0e62b2db18c0` | [] / [] | [] |
| M7 | `r2_rect` | `rect` 2×3 (6) | 1.1 × 1.1 | in_box_unseen_combo_r2_rect | `1823c5166c6bc58138d2549b5340b0fc5250cdb6ef693a0d328cfb7976ce4dab` | `1aeaab3b07d1d48a6d3438c483d423352c430e99ddc8dfa6132614f1b14dd51f` | [] / [] | [] |
| M8 | `r2_rect` | `rect` 2×2 (4) | 1.3 × 1.1 | in_box_unseen_combo_r2_rect | `d38c0e7f1b6e1658dba02f696d7cf0b7a1ccbd72cf891382bdf8a761ed1766da` | `8e85e89ffe1a618e6ee357e9ec9a9bbd0c0b4f27ee962afd32926239b1cda3dd` | [] / [] | [] |
| M9 | `r3_rect` | `rect` 3×3 (9) | 1.1 × 1.1 | in_box_unseen_combo_r3_rect | `646c7250471e6ff236660447bd5569221ecb28cc40d77feccc6fd3b4e27a10db` | `7c83bb9c7ec8e7a0f96bceffaee9ac661079a93356479494b69c337ced914229` | [] / [] | [] |
| M10 | `r3_rect` | `rect` 3×4 (12) | 1.1 × 1.0 | in_box_unseen_combo_r3_rect | `8045ccbf985880833a1046b6ffc86359368d4f3c87c82163d6fcc570c9f394b7` | `36e7a29953726eee2afb3fd69748f13cf907367c40ecc1fcf89fed3e1ef73528` | [] / [] | [] |

- 唯一性：Each of the 10 points was checked BEFORE any FEMM run against (a) all 58 PASSED L2 FEMM rows in the main DB by physical_design_hash and 2-D hole-layout signature (Lx, Wy, depth, hole x/y, pattern-label free), (b) all 82 DB samples by physical_design_hash (24 non-L2 L1_DOWELL rows carry no coupon geometry), and (c) the 9 stored v015/v016/v017 designs by both hash and hole-layout signature. All 10 are unique on every check and mutually distinct.
- 固定原始参数（`RAW_DOMAIN_PARAMS` 其余 8 项固定，均与 v003 训练固定值一致）：`{'finished_diameter_mm': 0.3, 'plating_um': 25.0, 'barrel_length_mm': 1.6, 'inlet_length_mm': 3.0, 'pad_width_mm': 4.0, 'edge_margin_mm': 1.2, 'copper_thickness_um': 35.0, 'temp_c': 20.0}`；每点皆记录完整 13 个原始参数（含 pattern）+ n_vias。几何合法性全部通过（孔间铜桥 >= 0.20 mm、阵列+孔径+0.2 mm 余量 <= pad_width、inlet/edge 余量、孔数=N、layout 公式与错位规则；详见 JSON `geometry_validation.checks`）。

## 3. 真实 FEMM 目标（L2 2-D DC current-flow，1 A，mesh 0.15 mm，arc 12°）

- 计时：总 FEMM 求解耗时 13.326 s（时间盒 180 s，within_time_box=True）；`FemmSession` 内置跨进程锁等待 0.157 s；单次 session 完成全部点。

| 点 | 族 | 求解状态 | K_geom,total | K_geom,sheet | sharing | p_sheet (W) | R_total_eff (Ω) | I_in (A) | ΣI_via (A) | 电流残差 | KCL 残差 | nodes / elements | 耗时 (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| M1 | `r1_staggered` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.185388179** | 1.221439682 | 1.160739 | 4.512347e-04 | 1.078410e-03 | 1.000000000 | 1.000000000 | 0.00e+00 | 7.99e-15 | 4004 / 7765 | 0.824 |
| M2 | `r1_staggered` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.394435019** | 1.211234590 | 1.582321 | 4.474647e-04 | 1.017442e-03 | 1.000000000 | 1.000000000 | 0.00e+00 | 7.47e-14 | 3782 / 7345 | 0.740 |
| M3 | `r1_staggered` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.519969429** | 1.205051416 | 1.950599 | 4.451804e-04 | 9.721579e-04 | 1.000000000 | 1.000000000 | 0.00e+00 | 1.09e-13 | 3738 / 7264 | 0.767 |
| M4 | `r1_staggered` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.593310303** | 1.211313833 | 2.115665 | 4.474939e-04 | 1.019066e-03 | 1.000000000 | 1.000000000 | 0.00e+00 | 7.12e-14 | 3565 / 6921 | 0.772 |
| M5 | `r4_staggered` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.359699225** | 1.054758606 | 2.193672 | 3.896580e-04 | 6.859812e-04 | 1.000000000 | 1.000000000 | 0.00e+00 | 4.82e-14 | 4487 / 8746 | 1.135 |
| M6 | `r4_staggered` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.493072506** | 1.054589530 | 3.291862 | 3.895955e-04 | 6.860407e-04 | 1.000000000 | 1.000000000 | 0.00e+00 | 5.24e-14 | 4658 / 9102 | 1.244 |
| M7 | `r2_rect` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.395442437** | 1.081262789 | 2.039872 | 3.994494e-04 | 7.668465e-04 | 1.000000000 | 1.000000000 | 0.00e+00 | 3.95e-14 | 4180 / 8134 | 0.999 |
| M8 | `r2_rect` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.238130639** | 1.083789862 | 1.449182 | 4.003829e-04 | 7.918965e-04 | 1.000000000 | 1.000000000 | 0.00e+00 | 1.41e-14 | 4200 / 8166 | 0.900 |
| M9 | `r3_rect` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.386227956** | 1.016754293 | 2.522998 | 3.756181e-04 | 6.785593e-04 | 1.000000000 | 1.000000000 | 0.00e+00 | 2.18e-14 | 4477 / 8726 | 2.282 |
| M10 | `r3_rect` | `PASSED`/conv=True → `VERIFIED_LIVE_DC` | **1.472991941** | 1.021382284 | 3.325632 | 3.773278e-04 | 6.768140e-04 | 1.000000000 | 1.000000000 | 0.00e+00 | 9.44e-15 | 4617 / 9017 | 3.664 |

详细 FEMM 设置：f=0 Hz，depth=0.035 mm，σ=58004640.37 S/m（ρ_eff=1.724e-8 Ω·m，T=20 °C），via 壁固定 0 V，inlet 规定总电流 1 A；`status=PASSED/converged` 表示线性求解完成且电流平衡/KCL<1e-5；此检查每点仅用默认单网格，不做多级网格收敛验证（历史 v003 训练数据由同一适配器同设置生成）。

## 4. 冻结 v003 逐点评估（只读、未 refit）与门禁判定

| 点 | 族 | feature in / outside_z / outside_features | raw in / outside | joint in / outside | 综合 in_domain / 决策 | 前 V0.1.7 边际域 (feature∧raw) |
|---|---|---|---|---|---|---|
| M1 | `r1_staggered` | `True` / 0.0000 / `[]` | `True` / `[]` | `False` / `['degenerate_staggered_joint_feature']` | `False` / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | `True` |
| M2 | `r1_staggered` | `True` / 0.0000 / `[]` | `True` / `[]` | `False` / `['degenerate_staggered_joint_feature']` | `False` / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | `True` |
| M3 | `r1_staggered` | `True` / 0.0000 / `[]` | `True` / `[]` | `False` / `['degenerate_staggered_joint_feature']` | `False` / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | `True` |
| M4 | `r1_staggered` | `True` / 0.0000 / `[]` | `True` / `[]` | `False` / `['degenerate_staggered_joint_feature']` | `False` / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | `True` |
| M5 | `r4_staggered` | `False` / 1.4621 / `['n_rows']` | `False` / `['n_rows']` | `True` / `[]` | `False` / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | `False` |
| M6 | `r4_staggered` | `False` / 1.4621 / `['n_rows']` | `False` / `['n_rows']` | `True` / `[]` | `False` / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | `False` |
| M7 | `r2_rect` | `True` / 0.0000 / `[]` | `True` / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` | `True` |
| M8 | `r2_rect` | `True` / 0.0000 / `[]` | `True` / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` | `True` |
| M9 | `r3_rect` | `True` / 0.0000 / `[]` | `True` / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` | `True` |
| M10 | `r3_rect` | `True` / 0.0000 / `[]` | `True` / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` | `True` |

| 点 | K_pred | std | would_be_used | K_target (FEMM) | 误差 (pred−target) | abs err | rel err (%) | z | ≤2% 容限 | 当前门禁判定 | 前 V0.1.7 边际门禁判定（仅观察） |
|---|---|---|---|---|---|---|---|---|---|---|---|
| M1 | 1.222020110 | 0.054798403 | **False** | 1.185388179 | +0.036631931 | 0.036631931 | **3.0903%** | +0.668 | False | `OOD_REJECTED` | `MARGINAL_IN_DOMAIN_LARGE_DEVIATION` |
| M2 | 1.454201062 | 0.038814494 | **False** | 1.394435019 | +0.059766043 | 0.059766043 | **4.2860%** | +1.540 | False | `OOD_REJECTED` | `MARGINAL_IN_DOMAIN_LARGE_DEVIATION` |
| M3 | 1.576582005 | 0.057380294 | **False** | 1.519969429 | +0.056612576 | 0.056612576 | **3.7246%** | +0.987 | False | `OOD_REJECTED` | `MARGINAL_IN_DOMAIN_LARGE_DEVIATION` |
| M4 | 1.666362529 | 0.038768775 | **False** | 1.593310303 | +0.073052227 | 0.073052227 | **4.5849%** | +1.884 | False | `OOD_REJECTED` | `MARGINAL_IN_DOMAIN_LARGE_DEVIATION` |
| M5 | 1.458841410 | 0.101773647 | **False** | 1.359699225 | +0.099142185 | 0.099142185 | **7.2915%** | +0.974 | False | `OOD_REJECTED` | `MARGINAL_OOD_REJECTED` |
| M6 | 1.561172346 | 0.102798688 | **False** | 1.493072506 | +0.068099840 | 0.068099840 | **4.5611%** | +0.662 | False | `OOD_REJECTED` | `MARGINAL_OOD_REJECTED` |
| M7 | 1.395047214 | 0.009875055 | **True** | 1.395442437 | -0.000395223 | 0.000395223 | **0.0283%** | -0.040 | True | `IN_DOMAIN_PASS` | `MARGINAL_IN_DOMAIN_PASS` |
| M8 | 1.234905456 | 0.014200190 | **True** | 1.238130639 | -0.003225183 | 0.003225183 | **0.2605%** | -0.227 | True | `IN_DOMAIN_PASS` | `MARGINAL_IN_DOMAIN_PASS` |
| M9 | 1.385855385 | 0.009875737 | **True** | 1.386227956 | -0.000372571 | 0.000372571 | **0.0269%** | -0.038 | True | `IN_DOMAIN_PASS` | `MARGINAL_IN_DOMAIN_PASS` |
| M10 | 1.471870586 | 0.017454530 | **True** | 1.472991941 | -0.001121355 | 0.001121355 | **0.0761%** | -0.064 | True | `IN_DOMAIN_PASS` | `MARGINAL_IN_DOMAIN_PASS` |

- `joint_feature_support`（从 v003 训练行推断，v003 metadata 无该字段）：`{"schema_version": "2.0", "rule": "joint_feature_support_general_discrete_plus_interaction_v018", "max_n_rows_degenerate": 1, "support_available": true, "n_training_rows": 32, "n_parsed_rows": 32, "n_unparsed_rows": 0, "degenerate_staggered_joint_supported": false, "degenerate_staggered_training_row_count": 0, "source": "inferred_from_training_rows", "observed_pattern_n_rows": [{"pattern": "rect", "n_rows": 1, "n_rows_le_1": true, "count": 7}, {"pattern": "rect", "n_rows": 2, "n_rows_le_1": false, "count": 8}, {"pattern": "rect", "n_rows": 3, "n_rows_le_1": false, "count": 8}, {"pattern": "staggered", "n_rows": 2, "n_rows_le_1": false, "count": 9}], "observed_patterns": ["rect", "staggered"], "pattern_support": {"rect": {"count": 23, "observed_n_rows": [1, 2, 3], "interaction_sensitive": false, "active_region_n_rows": [1, 2, 3], "inactive_region_n_rows": []}, "staggered": {"count": 9, "observed_n_rows": [2], "interaction_sensitive": true, "active_region_n_rows": [2], "inactive_region_n_rows": []}}, "constraints": {"require_observed_pattern": true, "require_active_interaction_regime": true, "require_exact_pattern_n_rows": false, "max_n_rows_degenerate_staggered": 1}, "active_rules": ["discrete_pattern_support", "degenerate_interaction_exact_cell_support", "interaction_active_regime_support", "optional_exact_pattern_n_rows_support"]}`。
- 规则：joint_feature_support_general_discrete_plus_interaction_v018。前 V0.1.7 边际门禁判定仅把 feature 盒 ∧ raw 盒的结果列出，用来显示退化 `r1_staggered` 在旧门禁下会被误接纳；当前门禁判定才是 v003 实际 fallback 决策依据。

## 5. 按族汇总（观测统计，非官方指标）

| 族 | 点数 | FEM 成功 | feature/raw/joint in | 当前门禁 in_domain (覆盖率) | 边际域 in (覆盖率) | 平均 rel err (%) | 最大 rel err (%) | ≤2% 点数 | 当前门禁大偏差点 | 边际门禁大偏差点 |
|---|---|---|---|---|---|---|---|---|---|---|
| `r1_staggered` | 4 | 4 | 4/4/0 | 0 (0%) | 4 (100%) | 3.9215 | 4.5849 | 0/4 | `[]` | `['M1', 'M2', 'M3', 'M4']` |
| `r4_staggered` | 2 | 2 | 0/0/2 | 0 (0%) | 0 (0%) | 5.9263 | 7.2915 | 0/2 | `[]` | `[]` |
| `r2_rect` | 2 | 2 | 2/2/2 | 2 (100%) | 2 (100%) | 0.1444 | 0.2605 | 2/2 | `[]` | `[]` |
| `r3_rect` | 2 | 2 | 2/2/2 | 2 (100%) | 2 (100%) | 0.0515 | 0.0761 | 2/2 | `[]` | `[]` |

- 全部 FEM 成功点（n=10，含 OOD 硬预测仅作观察）：R²=0.800081，MAPE=2.7930%，MAE=0.039842，max rel err=7.2915%（M5）。
- 当前门禁 in-domain 点（n=4）：R²=0.999586，MAPE=0.0980%，max rel err=0.2605%；域覆盖率=40.0%。
- 前 V0.1.7 边际域 in-domain 点（n=8）：R²=0.896057，MAPE=2.0097%，max rel err=4.5849%（仅用于 KI-14 观察）。

### 5.1 退化 `r1_staggered`（n_rows=1）新大偏差证据

- 点数=4，FEM 成功=4；位于 raw∧feature 边际域内=4/4（outside_z=0）；当前门禁联合特征拒识=True（outside 原因 `['degenerate_staggered_joint_feature']`，点 `['M1', 'M2', 'M3', 'M4']`）。
- 硬预测相对误差：平均 3.9215%，最大 4.5849%；全部 signed error > 0（K_pred 高估 K_target）=True。
- **是否发现新大偏差证据（>2% 容限）**：**True**；点 `['M1', 'M2', 'M3', 'M4']` 在旧边际门禁下会被判 in-domain 并触发大偏差；当前门禁下它们为 `OOD_REJECTED`（would_be_used=False），当前门禁大偏差点=[]。
- 结论：v003 在退化 `r1_staggered` 上的精度问题得到**新的独立真实 FEMM 证据**（与 v016 P1/P2 同向）；当前门禁（`joint_feature_support_general_discrete_plus_interaction_v018`）在本次新点上按预期将其拒识并 fallback 到真实仿真。KI-14 仍 **OPEN**，本检查不关闭 KI-14，也不修改 v003 或重训。

### 5.2 未见非退化族 `r4_staggered`（n_rows=4）OOD 拒识

- 点数=2，FEM 成功=2；同时被 feature 盒（outside_features=n_rows）与 raw 盒（outside=n_rows）拒识的点：`['M5', 'M6']`（全部=True）。
- 硬预测相对误差（仅观察，would_be_used=False）：`{'M5': 7.291479143436565, 'M6': 4.561053784739275}`。

### 5.3 域内对照族 `r2_rect` / `r3_rect`（盒内未见组合）

- 见上表与逐点表：feature/raw/joint 均为 in-domain 的点按冻结 v003 给出 would_be_used=True 的硬预测；若其相对误差超过 2% 容限，则会在状态中如实记为当前门禁 `IN_DOMAIN_LARGE_DEVIATION` 并判 FAILED。

## 6. 模型 / DB / 历史 artifact 完整性与未改动声明

- 冻结 v003 文件（只读加载，未 refit）：`model.joblib` `ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`，`metadata.json` `97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`；前后一致=True。
- 官方评估文件（只读引用，未修改）：前后一致=True；`official_metrics_modified=False`。
- 历史检查 artifact（v015/v016/v017 JSON）：前后一致=True。
- 主 DB：`ro&immutable=1` 只读，SHA-256 前后一致=True（`3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`，size=565248）；`main_db_written=False`、`training_data_changed=False`、`model_retrained_or_refit=False`、`model_status_changed=False`。DB 只读记录的 v003 状态仍为 `RELEASED_RESEARCH`（本检查不做晋级/回滚）。

## 7. 临时 raw 文件清理清单

- `<TEMP>/v018_multifamily_tmp/`：30 个文件，共 **4211030** bytes；已删除=True；清理后目录仍存在=False（2026-12-29T05:28:01+00:00）。
- 按点：{"M1": {"files": 3, "bytes": 405579, "file_names": ["v018-r1c2-staggered-p1.1x1.1.anc", "v018-r1c2-staggered-p1.1x1.1.fec", "v018-r1c2-staggered-p1.1x1.1.json"]}, "M2": {"files": 3, "bytes": 383018, "file_names": ["v018-r1c3-staggered-p1.3x1.2.anc", "v018-r1c3-staggered-p1.3x1.2.fec", "v018-r1c3-staggered-p1.3x1.2.json"]}, "M3": {"files": 3, "bytes": 377164, "file_names": ["v018-r1c4-staggered-p1.1x1.0.anc", "v018-r1c4-staggered-p1.1x1.0.fec", "v018-r1c4-staggered-p1.1x1.0.json"]}, "M4": {"files": 3, "bytes": 360118, "file_names": ["v018-r1c4-staggered-p1.4x1.2.anc", "v018-r1c4-staggered-p1.4x1.2.fec", "v018-r1c4-staggered-p1.4x1.2.json"]}, "M5": {"files": 3, "bytes": 453690, "file_names": ["v018-r4c2-staggered-p1.2x1.1.anc", "v018-r4c2-staggered-p1.2x1.1.fec", "v018-r4c2-staggered-p1.2x1.1.json"]}, "M6": {"files": 3, "bytes": 470037, "file_names": ["v018-r4c3-staggered-p1.2x1.1.anc", "v018-r4c3-staggered-p1.2x1.1.fec", "v018-r4c3-staggered-p1.2x1.1.json"]}, "M7": {"files": 3, "bytes": 422477, "file_names": ["v018-r2c3-rect-p1.1x1.1.anc", "v018-r2c3-rect-p1.1x1.1.fec", "v018-r2c3-rect-p1.1x1.1.json"]}, "M8": {"files": 3, "bytes": 424424, "file_names": ["v018-r2c2-rect-p1.3x1.1.anc", "v018-r2c2-rect-p1.3x1.1.fec", "v018-r2c2-rect-p1.3x1.1.json"]}, "M9": {"files": 3, "bytes": 451417, "file_names": ["v018-r3c3-rect-p1.1x1.1.anc", "v018-r3c3-rect-p1.1x1.1.fec", "v018-r3c3-rect-p1.1x1.1.json"]}, "M10": {"files": 3, "bytes": 463106, "file_names": ["v018-r3c4-rect-p1.1x1.0.anc", "v018-r3c4-rect-p1.1x1.0.fec", "v018-r3c4-rect-p1.1x1.0.json"]}}

| 相对路径 | 大小 (bytes) | SHA-256 |
|---|---|---|
| `v018-r1c2-staggered-p1.1x1.1.anc` | 399092 | `f6abcb4235638b5d02eb0080766cc9fc13696d6c7350930b89631b701cb84c0b` |
| `v018-r1c2-staggered-p1.1x1.1.fec` | 1758 | `55329ae0b5a199a14b5a9facfe3966b1e87b6d098b496c7fab718104962a1442` |
| `v018-r1c2-staggered-p1.1x1.1.json` | 4729 | `2ddecda3a431e85077b20955bad535ff4852d578ee42a2f69d64eba7a0dcb997` |
| `v018-r1c3-staggered-p1.3x1.2.anc` | 376013 | `949fa218343edd4fa0527b2173e6ca09824040f5df6b73f4946d5dad1884298d` |
| `v018-r1c3-staggered-p1.3x1.2.fec` | 2058 | `8a5b5ac4293d76717e5d7c309d6a8f095b7ecd4940b72f8594670ab0b523d6aa` |
| `v018-r1c3-staggered-p1.3x1.2.json` | 4947 | `cc66700a59c43201d0a31777963123e1a1d1581e978a33a0e4707076ad8fdc0b` |
| `v018-r1c4-staggered-p1.1x1.0.anc` | 369758 | `64d5336afcaacabe06d9799900239de555a82e617315ba45b7156ecf25c8bb36` |
| `v018-r1c4-staggered-p1.1x1.0.fec` | 2331 | `5d87109929b05c56fad94cecaf3670f38dc3694b58b3a37e8a8819a186028646` |
| `v018-r1c4-staggered-p1.1x1.0.json` | 5075 | `d96271cd7cecf5995d904dacd091177bbe9d22028c1ed9d55fefbc8a3ade368a` |
| `v018-r1c4-staggered-p1.4x1.2.anc` | 352730 | `3036217b8b0b643c0209455a19b32d01df950a12b91ebc82a7218b4be4d2a8d8` |
| `v018-r1c4-staggered-p1.4x1.2.fec` | 2347 | `b1d3864e85241ba653fed15de27a41531c240f4f4aa3d507fe63c41b6aae3120` |
| `v018-r1c4-staggered-p1.4x1.2.json` | 5041 | `aae691f6fd40d4b500d29f3ee8db203b8691fba5cb3a51bf207cb8c3b909ccda` |
| `v018-r2c2-rect-p1.3x1.1.anc` | 416892 | `a3a496bda25a22982d1897695f8b3f236e9739533ea2835e0ac0332ad046cd32` |
| `v018-r2c2-rect-p1.3x1.1.fec` | 2434 | `55a7d7200e6ba46d7ee08f99f6c2f4148a1243183fdb9a66fb2b99d0802db0ec` |
| `v018-r2c2-rect-p1.3x1.1.json` | 5098 | `2ca0cefeff3dd88ba0e09354b3abb68f33055c1fc33af693576065940275aff5` |
| `v018-r2c3-rect-p1.1x1.1.anc` | 413797 | `797fa922c8b47995c4e409db4988b926ef0135243fbad79fd55fd902a54c8357` |
| `v018-r2c3-rect-p1.1x1.1.fec` | 3131 | `cd45fab048b045cfeeff3fcf98baa750b8c7ebe9af2cb1c124887f2646b94cc4` |
| `v018-r2c3-rect-p1.1x1.1.json` | 5549 | `163ad6c047459af9143d097a1682adc609f0dccdab78f9b0a6eefb96e8d86c15` |
| `v018-r3c3-rect-p1.1x1.1.anc` | 441161 | `0a8b8a6fb6820fe75068685c4aa54995f3b900f251a44a4e03b3d6e3a8782cc0` |
| `v018-r3c3-rect-p1.1x1.1.fec` | 4162 | `95b753310c56e3abd1c2b0e227bce1c7b5620b3a88740ab413cc70c88a0b01ce` |
| `v018-r3c3-rect-p1.1x1.1.json` | 6094 | `d809f252e6f56b5c9cdc05eea7379b0acf644178250051ffaf7fcceb43c4be41` |
| `v018-r3c4-rect-p1.1x1.0.anc` | 451883 | `8f3380706116fe01611c3f620d6029c00b7c2e839c937474ffeecd054b5b4cb7` |
| `v018-r3c4-rect-p1.1x1.0.fec` | 4735 | `ce7f2a5e28d8113d0cbefa179d1c87443c57789c2601cfb602d1b3cce4ec2316` |
| `v018-r3c4-rect-p1.1x1.0.json` | 6488 | `53fd5e1fc3d56996640092ee26a2342b8ba0aad6733095990ac269cde78f2257` |
| `v018-r4c2-staggered-p1.2x1.1.anc` | 443798 | `a0dbfa054835ea9709ba6780e2a7461e552fbd109c9063a82fdf15887de90f93` |
| `v018-r4c2-staggered-p1.2x1.1.fec` | 3943 | `12a86d728c440f4f6e08399fc2994ef1ab0d2e2bc730a07237296aca77a5bad9` |
| `v018-r4c2-staggered-p1.2x1.1.json` | 5949 | `69c2057511802aedc54fb13db3eed0e04c1ca1d5fcbbc5d2179e4dc1ed260cce` |
| `v018-r4c3-staggered-p1.2x1.1.anc` | 458020 | `14e39dc47b0c6c0c37222cf35b1f4191a3671e079cb5009fcbf761d8c8bdaf98` |
| `v018-r4c3-staggered-p1.2x1.1.fec` | 5313 | `f3343d657e1166d9015e93fb9b6dda02f60799d1e393e6ff1da1b19b424a0be4` |
| `v018-r4c3-staggered-p1.2x1.1.json` | 6704 | `b4e060c376b073417c84fcdaf4e5ad34b17081c9b919a292418475b12138268b` |

## 8. 限制与未验证项

- Observation-only, NOT official VERIFY2: the 10 new physical designs are not in any DB split, are not used for retraining/refit and do not modify v003 official evaluation/metrics or model/DB status. KI-14 remains OPEN and is not closed by this check.
- Only 10 new designs across 4 families (r1_staggered 4 degenerate points, r4_staggered 2 OOD points, r2_rect 2 points, r3_rect 2 points); this is a representative non-exhaustive subset of the continuous pitch space, not a full grid enumeration or proof of gate behaviour on every possible design.
- L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only: no AC skin/proximity/eddy-current, no 3-D barrel/pad/antipad, no thermal or insulation physics; all designs remain NOT_RELEASED (not fabrication/insulation/thermal qualified).
- One default mesh per point (0.15 mm block mesh, 12 deg arc); KCL/current balance pass does not prove numerical mesh convergence (no multi-level mesh study for these 10 points).
- The 2.0% in-domain tolerance is the pre-registered engineering criterion carried from v016/v017 (grounded in frozen v003 held-out errors); it is not a manufacturer specification.
- Hard predictions for OOD-rejected points are recorded for observation only (would_be_used=False); they are not usable design predictions and their errors are not model-accuracy claims for in-domain use.
- Gate verdicts are computed from an in-memory read-only snapshot of src/planarmag/experiments/domain.py at run start; if another agent updates domain.py concurrently, this artifact records import-time and end-of-run SHA-256, and any saved domain_gate_general_support_v018.json is referenced read-only rather than modified.
- Raw .fec/.anc/.json files were SHA-256/size listed and deleted from <TEMP>/v018_multifamily_tmp/ (ASCII temp dir; manifest uses the <TEMP> placeholder); only the compact JSON and MD survive in-repo.
