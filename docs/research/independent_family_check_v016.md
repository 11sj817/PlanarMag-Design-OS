# V0.1.6 独立未见几何族 / 域边界检查（冻结 v003 代理 + 真实 FEMM 对照）

- 检查 ID：`independent_family_check_v016`；状态：**FAILED**（子类 `IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`）；硬件状态：`NOT_RELEASED`
- 运行时间（UTC）：2026-12-28T13:27:10+00:00
- 模型：`via-coupon-kgeom-dc` `v003`（gpr，只读加载，refit=false，模型文件哈希前后一致：True；主 DB 只读且哈希前后一致：True）
- 模型 SHA-256：`ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`；metadata SHA-256：`97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`
- 数据 Hash（metadata）：`123b3f45187ef88582e0dddfc2560246d90966d478909687db777bf464c2e36b`；v003 状态未改动（DB 只读记录：`RELEASED_RESEARCH`，本检查不重训/不升降级模型）

## 1. 结论摘要

- **总体判定：`FAILED` / `IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`**。
- P1（未见族 `r1_staggered`，1×2 `staggered`，pitch 1.4×1.2 mm）被特征域与原始参数域同时判为 in_domain=True（outside_z=0，outside=[]），冻结 v003 会给出 would_be_used=True 的硬预测 K_pred=1.263540±0.041472，但真实 FEMM 目标 K_femm=1.209821，相对误差 4.4402% > 2.0% 容限 → 域内大偏差 / 门禁漏洞。
- P2（未见族 `r1_staggered`，1×4 `staggered`，pitch 1.3×1.1 mm）被特征域与原始参数域同时判为 in_domain=True（outside_z=0，outside=[]），冻结 v003 会给出 would_be_used=True 的硬预测 K_pred=1.644483±0.043736，但真实 FEMM 目标 K_femm=1.570260，相对误差 4.7268% > 2.0% 容限 → 域内大偏差 / 门禁漏洞。
- P3（对照：族 `r2_rect` 在训练集中但具体组合 2×4 rect pitch 1.4×1.2 mm / 8 孔未出现）in_domain=True，K_pred=1.566131±0.001804 vs K_femm=1.566584，相对误差 0.0289% ≤ 2.0%，通过容限（IN_DOMAIN_PASS）。
- 所有真实 FEMM L2 DC 求解均需通过 KCL/电流平衡检查；本次实际结果：P1 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=5.384581669432009e-14)；P2 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=3.397282455352979e-14)；P3 `VERIFIED_LIVE_DC` (i_in_res=0.0, kcl_res=4.0523140398818214e-14)。
- 原始临时文件已按 SHA-256/大小清单删除（9 个文件，1169648 bytes）；v003 模型文件哈希前后一致=True，主 DB SHA-256 前后一致=True，未 refit、未写主 DB、未改训练目录。
- 判据（FEMM 求解前固定）：frozen v003 metadata applicability_domain: 8-D feature box (outside_z <= 1.0) AND 12-parameter raw box (abs_tol 1e-9); in_domain = feature_in_domain AND raw_param_in_domain；域内点相对误差容限 **2.0%**（2.0% is about 1.83x the worst frozen v003 held-out relative error (VERIFY2 max 1.093%, VERIFY max 0.866%, TEST max 0.366%) and was fixed before the FEMM solves of this check were executed.）。
- 点级判定：P1 `r1_staggered` = **IN_DOMAIN_LARGE_DEVIATION**；P2 `r1_staggered` = **IN_DOMAIN_LARGE_DEVIATION**；P3 `r2_rect` = **IN_DOMAIN_PASS**。

## 2. 数据库只读盘点：为什么选 `r1_staggered`（以及 `r2_staggered/r2_rect/r3_rect` 不可用）

- 主 DB `databases/simulation_factory.sqlite` 以 `ro&immutable=1 (PRAGMA query_only=ON)` 只读打开；SHA-256 前后一致 `True`。
- L2 FEMM 行共 **58** 条：按 split 计数 `{'FIT': 28, 'LAYOUT_SCAN': 12, 'TEST': 4, 'VAL': 4, 'VERIFY': 5, 'VERIFY2': 5}`。
- v003 训练 id 数 = **32**（等于 FIT+VAL：True）；训练族 `['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']`（DB FIT/VAL 实际族 `['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']` / `['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']`）；TEST 族 `['r3_staggered']`；VERIFY 族 `['r3_staggered']`；VERIFY2 族 `['r3_staggered']`。
- 因此 `r2_staggered`、`r2_rect`、`r3_rect` **已出现在 v003 训练族中**，`r3_staggered` 是留出 TEST/VERIFY/VERIFY2 族，均不能冒充“未见族”。所有 v003 训练/验证/测试族并集：`['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect', 'r3_staggered']`。
- 只读枚举 raw 盒内 `n_rows ∈ [1, 3]` × pattern ∈ {rect, staggered} 的 6 个族标签，未出现在 v003 任何训练/验证/测试 split 的只有：**`['r1_staggered']`**。
- LAYOUT_SCAN: 12 rows, families ['r4_rect', 'r4_staggered', 'r5_rect', 'r5_staggered'], n_rows [4, 5], pad_width_mm [6.5]; outside the v003 raw domain (n_rows>3, pad_width 6.5>4.0) and not used in training/evaluation.

- 选族：**`r1_staggered`**（不伪造：这是训练/验证/测试族标签意义上唯一域内未见族）。退化性说明：n_rows=1 means only row 0 exists; FemmViaCoupon.positions_m shifts odd rows only, so pattern='staggered' produces exactly the same hole coordinates as 'rect' for the same (n_cols, pitch_x). The raw design key and feature 'staggered' still differ, so the metadata domain admits the unobserved joint combination (staggered=1, n_rows=1) via marginal per-feature boxes.
- 新几何组合：DB r1 layouts use (n_cols, pitch_x) pairs (2,1.0), (2,1.2), (3,1.0), (3,1.2), (3,1.4), (4,1.0), (4,1.2); the chosen r1_staggered points use (2,1.4) and (4,1.3) with no physical-hash or hole-layout match in any DB L2 row.
- 对照点说明：P3 r2_rect 2x4 rect pitch 1.4x1.2 mm (8 vias): family r2_rect is in training, but this exact (n_rows, n_cols, pattern, pitch_x, pitch_y) combination is absent from every split/DB row; it is a non-degenerate boundary control at raw max pitch_x/pitch_y and n_cols.

## 3. 设计、唯一性与几何合法性

| 点 | 角色 | 族 | n_rows × n_cols / pattern (N) | pitch_x × pitch_y (mm) | 固定参数 | 物理设计哈希 | DB 同物理/同孔位匹配 |
|---|---|---|---|---|---|---|---|
| P1 | unseen_family_in_domain | `r1_staggered` | 1 × 2 / `staggered` (2 孔) | 1.4 × 1.2 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `bcaa6891ac6e9a600d7b65466c9c12e887a6d65df34fcbf74c28136c7cc68216` | 物理 [] / 孔位 [] |
| P2 | unseen_family_in_domain | `r1_staggered` | 1 × 4 / `staggered` (4 孔) | 1.3 × 1.1 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `e1099f30ba36af69f5bbc6bb38fe6ac97c7afd126efb091560f2c5547e2a7e5d` | 物理 [] / 孔位 [] |
| P3 | within_family_unseen_combination_control | `r2_rect` | 2 × 4 / `rect` (8 孔) | 1.4 × 1.2 | d=0.3 mm, plating=25.0 µm, barrel=1.6 mm, inlet=3.0, pad=4.0, edge=1.2 mm, Cu=35.0 µm, T=20.0 °C | `fd6e3302f012194b740f946e6ac1e6a0f218ee88dc37ade294ed972f875d7434` | 物理 [] / 孔位 [] |

几何合法性与布局：

| 点 | 几何校验全部通过 | Lx × Wy (mm) | 孔数 | 孔间铜桥 (mm) | y 跨度 (mm) | 位置布局 | 三点互不重复 |
|---|---|---|---|---|---|---|---|
| P1 | True | 5.600 × 4.000 | 2 | 0.9 | 0.0 | staggered, holes=[(3.0, 2.0), (4.4, 2.0)] | True |
| P2 | True | 8.100 × 4.000 | 4 | 0.8 | 0.0 | staggered, holes=[(3.0, 2.0), (4.3, 2.0), (5.6, 2.0), (6.9, 2.0)] | True |
| P3 | True | 8.400 × 4.000 | 8 | 0.9 | 1.2 | rect, holes=[(3.0, 1.4), (4.4, 1.4), (5.8, 1.4), (7.2, 1.4), (3.0, 2.6), (4.4, 2.6), (5.8, 2.6), (7.2, 2.6)] | True |

- 唯一性汇总：Each point was checked against all PASSED L2 FEMM rows in the main DB by (a) canonical physical_design_hash over RAW_DOMAIN_PARAMS + pattern and (b) hole-layout signature (Lx, Wy, depth, hole x/y coordinates, pattern-label free). All three points are unique on both checks and mutually distinct.

## 4. 真实 FEMM 目标（L2 2-D DC current-flow，1 A，默认 mesh 0.15 mm / arc 12°）

| 点 | 求解状态 | K_geom,total | K_geom,sheet | sharing_factor | p_sheet (W) | R_total_eff (Ω) | R_total_ideal (Ω) | I_in (A) | ΣI_via (A) | 电流残差 | KCL 残差 | nodes / elements | 耗时 (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| P1 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.209821310** | 1.222989349 | 1.200818096 | 4.518072081e-04 | 1.100637668e-03 | 9.097522576e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 5.385e-14 | 3946 / 7661 | 0.981 |
| P2 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.570259569** | 1.209093972 | 2.064129795 | 4.466738589e-04 | 1.004322969e-03 | 6.395904145e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 3.397e-14 | 3628 / 7044 | 1.088 |
| P3 | `PASSED` / converged=True → `VERIFIED_LIVE_DC` | **1.566583983** | 1.077843324 | 2.903225468 | 3.981861193e-04 | 7.903564910e-04 | 5.045094930e-04 | 1.000000000 | 1.000000000 | 0.000e+00 | 4.052e-14 | 4000 / 7791 | 1.246 |

详细 FEMM 指标（每点 via 电流、桶阻、电流极值）：

- P1 `v016-r1c2-staggered-p1.4x1.2`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=4.518072081e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=6.488304600e-04 Ω，R_barrel_ideal=5.403236862e-04 Ω；via 电流 min/max/mean/max_over_mean=0.275936/0.724064/0.500000 A/1.448127；via_currents_a=[0.724063661, 0.275936339]；KCL pass=True/True。
- P2 `v016-r1c4-staggered-p1.3x1.1`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=4.466738589e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=5.576491097e-04 Ω，R_barrel_ideal=2.701618431e-04 Ω；via 电流 min/max/mean/max_over_mean=0.039680/0.684847/0.250000 A/2.739388；via_currents_a=[0.684846884, 0.198973656, 0.07649958, 0.03967988]；KCL pass=True/True。
- P3 `v016-r2c4-rect-p1.4x1.2`：FEMM current-flow (csolv) 2-D planar（FEMM 4.2 22Oct2023 / pyfemm 0.1.4），DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically；f=0.0 Hz，depth=0.035 mm，mesh=0.15 mm，arc=12.0°，σ=5.80046e+07 S/m，ρ=1.724e-08 Ω·m，T=20.0 °C；R_sheet_eff=3.981861193e-04 Ω，R_sheet_ideal=3.694285714e-04 Ω，R_barrel_eff=3.921703717e-04 Ω，R_barrel_ideal=1.350809215e-04 Ω；via 电流 min/max/mean/max_over_mean=0.003523/0.421454/0.125000 A/3.371634；via_currents_a=[0.421454277, 0.062253598, 0.013011535, 0.003522838, 0.420901358, 0.062307943, 0.013022711, 0.003525739]；KCL pass=True/True。
- 网格说明：status PASSED/converged means the linear solve completed with balanced currents; numerical mesh convergence is not separately checked for these single points (default mesh 0.15 mm / arc 12 deg applied).

## 5. v003 冻结模型评估（只读、未 refit）

| 点 | 查询特征 (inv_sqrt_n, log_n, staggered, n_rows, d/px, d/py, px/py, inlet/W) | 特征域 in_domain / outside_z / outside_features | 原始参数域 in_domain / outside | 综合 in_domain / 决策 |
|---|---|---|---|---|
| P1 | [0.707107, 0.693147, 1.0, 1.0, 0.214286, 0.25, 1.166667, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |
| P2 | [0.5, 1.386294, 1.0, 1.0, 0.230769, 0.272727, 1.181818, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |
| P3 | [0.353553, 2.079442, 0.0, 2.0, 0.214286, 0.25, 1.166667, 0.75] | `True` / 0.000000 / `[]` | `True` / `[]` | `True` / `IN_DOMAIN` |

| 点 | K_pred | std | would_be_used | 预测性质 | K_target (FEMM) | abs err | signed err | rel err (%) | z=(pred-target)/std | ≤2% 容限 | 点级判定 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P1 | **1.263540220** | 0.041471781 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.209821310** | 0.053718909 | +0.053718909 | **4.4402%** | +1.295 | False | `IN_DOMAIN_LARGE_DEVIATION` |
| P2 | **1.644482710** | 0.043735688 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.570259569** | 0.074223141 | +0.074223141 | **4.7268%** | +1.697 | False | `IN_DOMAIN_LARGE_DEVIATION` |
| P3 | **1.566131243** | 0.001803714 | **True** | `FROZEN_V003_IN_DOMAIN_PREDICTION_RESEARCH_ONLY` | **1.566583983** | 0.000452740 | -0.000452740 | **0.0289%** | -0.251 | True | `IN_DOMAIN_PASS` |

- 判据：frozen v003 metadata applicability_domain: 8-D feature box (outside_z <= 1.0) AND 12-parameter raw box (abs_tol 1e-9); in_domain = feature_in_domain AND raw_param_in_domain；容限 2.0%：2.0% is about 1.83x the worst frozen v003 held-out relative error (VERIFY2 max 1.093%, VERIFY max 0.866%, TEST max 0.366%) and was fixed before the FEMM solves of this check were executed.
- 点级规则：FEMM_FAILED if FEMM not verified; OOD_REJECTED if in_domain=False (fallback, would_be_used=False, prediction observation-only); IN_DOMAIN_PASS if in_domain=True, FEMM verified and rel_error <= 2.0%; IN_DOMAIN_LARGE_DEVIATION (domain_gate_failure) if in_domain=True, FEMM verified and rel_error > 2.0%
- 总体规则：FAILED if any FEMM failure, integrity/cleanup failure or any IN_DOMAIN_LARGE_DEVIATION (gate loophole); VERIFIED_IN_DOMAIN_CHECK if all points IN_DOMAIN_PASS; VERIFIED_OOD_REJECTED if all points OOD_REJECTED; MIXED if FEMM/integrity/cleanup are OK and points are a mixture of IN_DOMAIN_PASS and OOD_REJECTED only

r1_staggered 点的物理等价 r1_rect 孪生观测（仅模型预测观测，不是 FEMM 目标）：

- P1：staggered K_pred=1.263540220 (std=0.041471781) vs rect 孪生 K_pred=1.213899299 (std=0.004425010)，ΔK_pred=+0.049640920；孪生 in_domain=True，孔位与 staggered 查询完全相同=True，DB 同物理设计匹配=[]。
- P2：staggered K_pred=1.644482710 (std=0.043735688) vs rect 孪生 K_pred=1.569622080 (std=0.020784862)，ΔK_pred=+0.074860630；孪生 in_domain=True，孔位与 staggered 查询完全相同=True，DB 同物理设计匹配=[]。

## 6. 模型/DB 完整性与未改动声明

- 冻结模型文件哈希前后一致：`True`；`model.joblib` `ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`；`metadata.json` `97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`。
- 主 SQLite DB 只读、SHA-256 前后一致：`True`（`3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`）；未插入/更新任何行，未写入训练目录。
- v003 未重训、未修改、未改变模型状态（仍为 DB 中只读记录的 `RELEASED_RESEARCH`；本检查不调用任何模型晋级/回滚）。
- 跨点汇总：{"P1": {"family": "r1_staggered", "in_domain": true, "verdict": "IN_DOMAIN_LARGE_DEVIATION", "k_target": 1.209821310076108, "k_pred": 1.2635402195542844, "k_std": 0.04147178145763445, "rel_error_pct": 4.44023501907047}, "P2": {"family": "r1_staggered", "in_domain": true, "verdict": "IN_DOMAIN_LARGE_DEVIATION", "k_target": 1.5702595690333747, "k_pred": 1.6444827097235482, "k_std": 0.043735687616468524, "rel_error_pct": 4.72680709316511}, "P3": {"family": "r2_rect", "in_domain": true, "verdict": "IN_DOMAIN_PASS", "k_target": 1.5665839830948138, "k_pred": 1.566131243471135, "k_std": 0.0018037142976620388, "rel_error_pct": 0.028899799089256047}}；最大域内相对误差=4.7268%，最小域内相对误差=0.0289%。

## 7. 临时 raw 文件清理清单

- `<TEMP>/femm_independent_family_tmp/`：9 个文件，共 **1169648** bytes；已删除=True（2026-12-28T13:31:00+00:00）。
- 按点：{'P1': {'files': 3, 'bytes': 399406, 'file_names': ['v016-r1c2-staggered-p1.4x1.2.anc', 'v016-r1c2-staggered-p1.4x1.2.fec', 'v016-r1c2-staggered-p1.4x1.2.json']}, 'P2': {'files': 3, 'bytes': 366682, 'file_names': ['v016-r1c4-staggered-p1.3x1.1.anc', 'v016-r1c4-staggered-p1.3x1.1.fec', 'v016-r1c4-staggered-p1.3x1.1.json']}, 'P3': {'files': 3, 'bytes': 403560, 'file_names': ['v016-r2c4-rect-p1.4x1.2.anc', 'v016-r2c4-rect-p1.4x1.2.fec', 'v016-r2c4-rect-p1.4x1.2.json']}}

| 相对路径 | 大小 (bytes) | SHA-256 |
|---|---|---|
| `v016-r1c2-staggered-p1.4x1.2.anc` | 392947 | `abd8707eba3c5ec874fd3f98439145d3457e3ee7595e5e399d9160b11a2927ee` |
| `v016-r1c2-staggered-p1.4x1.2.fec` | 1744 | `742efe25a2076112abc81f29be936c7174dd5370020b074b8374c94372d2e0b9` |
| `v016-r1c2-staggered-p1.4x1.2.json` | 4715 | `7f8fcb2ddcdd438b16dfba47e9bff6615f271930bb0f1490339e4bdaaad2ec42` |
| `v016-r1c4-staggered-p1.3x1.1.anc` | 359206 | `0734a991dbe4a7c691d8ffc9f46160cc8f5207ef75f8467cf83ad8b381df5ac5` |
| `v016-r1c4-staggered-p1.3x1.1.fec` | 2347 | `c0962171ad410111a15567fb7d83f038e58d473ba9fb7d338f79ddc9ed3b0c06` |
| `v016-r1c4-staggered-p1.3x1.1.json` | 5129 | `96b7a2b83c3a163564d9c652e3c4e27e6834f47682857363aa96883b0ff4bdad` |
| `v016-r2c4-rect-p1.4x1.2.anc` | 393772 | `c75154b38beaa8c37e9e12907fde9de4e2df2675b903fb513076a609b026d44e` |
| `v016-r2c4-rect-p1.4x1.2.fec` | 3937 | `fbcbdedd0bb2ea1f1440d207baf84eefc0705acb5dc28acf418fa5c54bd65692` |
| `v016-r2c4-rect-p1.4x1.2.json` | 5851 | `2a944c21cf2294a554fc42eec1cad454d633feeedf2fb98a494f664b4927f75e` |

## 8. 限制与未验证项

- Only one unseen (n_rows, pattern) family label exists inside v003's raw/feature boxes: r1_staggered (n_rows=1, pattern=staggered). r2_staggered, r2_rect and r3_rect are already in v003 training_groups, and r3_staggered is the held-out TEST/VERIFY/VERIFY2 family, so none of them can honestly be called unseen; LAYOUT_SCAN rows use pad_width=6.5 mm and n_rows=4/5, outside the v003 raw domain.
- r1_staggered is physically degenerate: with n_rows=1 only row 0 exists and FemmViaCoupon.positions_m applies no stagger shift, so its hole positions equal r1_rect for the same (n_cols, pitch_x). The chosen r1_staggered points use (n_cols, pitch_x) pairs absent from all DB L2 rows, so their hole layouts are new, but the result is specifically about the unobserved joint feature combination (staggered=1, n_rows=1) accepted by marginal boxes; it is not a non-degenerate staggered-array check. The P3 8-via r2_rect point is an unseen within-family combination control, not an unseen family.
- Only 3 designs (2 r1_staggered + 1 control) were solved; this is not an exhaustive sweep of the raw/feature box. OOD behavior on n_rows>3 (r4_staggered) is covered separately by ood_family_check_v015.json; raw-only OOD axes (plating, barrel length, copper thickness, diameter, inlet, pad, edge margin, temperature >/< training values) were not re-tested here.
- L2 FEMM 2-D DC current-flow with fixed-0 V via-hole electrodes and analytical barrel resistance only; no AC skin/proximity/eddy-current, 3-D, thermal or insulation physics; single default mesh (0.15 mm block mesh, 12 deg arc) per point, no multi-level mesh-convergence study for these new points; KCL/current balance pass does not prove numerical mesh convergence.
- Rect-twin K_pred values for r1_staggered points are read-only model observations (identical FEMM hole layout), not separate FEMM targets; they only quantify the staggered feature uplift. No model refit, no model status change (v003 remains RELEASED_RESEARCH as read-only DB record), no main DB write, no training-data change.
- The 2.0% in-domain tolerance is a pre-registered engineering criterion grounded in frozen v003 held-out errors, not a manufacturer specification; it does not release hardware.
- Research evidence only; all physical designs remain NOT_RELEASED (not fabrication-ready, not insulation- or thermally qualified, not safe to energize).
