# V0.1.8 隔离 v004 研究候选重训实验（KI-14 退化联合特征 + 真实 FEMM + 冻结 v003 对照）

- 检查 ID：`v004_candidate_v018`；状态：**CANDIDATE_RESEARCH_ONLY**（子类 `ALL_PREREGISTERED_RESEARCH_GATES_PASSED_CANDIDATE_ONLY`）；发布状态：`NOT_RELEASED_NOT_PROMOTED`；硬件状态：`NOT_RELEASED`
- 运行时间（UTC）：2026-12-29T05:24:54+00:00 → 2026-12-29T05:25:19+00:00；性质：隔离研究候选实验（**不写主 DB、不晋级发布、不改 v003/历史 artifacts**）
- 候选模型：`via-coupon-kgeom-dc` `v004-candidate`（`gpr`，sklearn 1.9.1，seed=42）；状态 **`CANDIDATE_RESEARCH_ONLY`**；仅在隔离 DB 的 `V004_FIT` 上拟合（n=40，族 `['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']`），验证/测试/OOD 族不进入训练（`fit_only_no_validation_refit=True`）。
- 候选特征：`['inv_sqrt_n', 'log_n', 'staggered_effective', 'n_rows', 'd_over_px', 'd_over_py', 'px_over_py', 'inlet_over_width']`；变换：replace raw 'staggered' with 'staggered_effective' = staggered * I(n_rows >= 2); for n_rows == 1 staggered is a geometric no-op and maps to the rect twin feature vector
- 候选文件：`artifacts/models/via-coupon-kgeom-dc/v004_candidate`；`model.joblib` 23633 B SHA-256 `501a6fd0e477843208a5e052c7cc7940a26a39c69d18fee51a220877f720b651`；`metadata.json` 29102 B SHA-256 `0f4d7c13d825ab6becca15d972a8c627b053b24395cfbd85d712da3f211b8fd6`
- 数据 Hash（候选 metadata）：`ba26e7251d6a2b0f2e234570dfbcd341df886cc22824d60c108f63e283b45fc6`

## 1. 结论摘要

- **总体判定：`CANDIDATE_RESEARCH_ONLY` / `ALL_PREREGISTERED_RESEARCH_GATES_PASSED_CANDIDATE_ONLY`**（研究候选，仅隔离实验；不是生产发布，不是硬件发布）。
- Candidate=gpr trained on V004_FIT only (n=40, families=['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']); held-out VAL r1_staggered n=4 coverage=1.000, MAPE=0.1688%, max_rel=0.2557% <= 2.0% -> KI-14 fixed on new held-out r1_staggered.
- Held-out TEST r3_staggered n=18 coverage=1.000, MAPE=0.3560%, max_rel=1.1700% (≤2.0%); frozen v003 control on same TEST: MAPE=0.4170%, max_rel=1.0931%.
- OOD control r4_staggered n=2 coverage=0.000 (expected 0.0; all rejected -> fallback).
- Frozen v003 control on new held-out VAL r1_staggered: n=4, marginal-box in-domain passes=4/4, large deviations (>2%)=4/4 (max rel=4.5849%), V0.1.7 hardened gate rejects=4/4 (fallback).
- Real FEMM new points: 18/18 VERIFIED_LIVE_DC; raw cleanup 54 files/7571889 B deleted=True; temp DB cleanup 1 files/675840 B deleted=True; main DB/v003/reference hashes unchanged=True.
- **KI-14 判定（候选）**：`FIXED_ON_HELD_OUT_VALIDATION_RESEARCH_CANDIDATE_ONLY`；候选在 held-out `r1_staggered`（n=4）max rel error **0.2557%**、MAPE **0.1688%**、域覆盖 **100.0%**；冻结 v003 在同一批新点上 marginal-box 规则 max rel error **4.5849%**（4/4 点 >2%），当前 V0.1.7 硬化门禁拒识 4/4（fallback）。
- 退化等价性：候选在 4 个 r1_staggered 点上的 `staggered_effective=0` 与同几何 r1_rect 孪生预测完全一致（max |ΔK_pred|=1.3100631690576847e-14）；冻结 v003 因 raw `staggered` 特征产生孪生偏移 max |ΔK_pred|=0.076557，这正是 KI-14 的大偏差来源。
- 其他族是否被牺牲：held-out TEST `r3_staggered`（n=18，含 14 既有 DB 行 + 4 新点）候选域覆盖 **100.0%**、MAPE **0.3560%**、max rel error **1.1700%**；同一批点上冻结 v003 MAPE **0.4170%**、max rel error **1.0931%**；`no_sacrifice`=True，`did_not_worsen_pointwise_max`=False。
- OOD 对照族 `r4_staggered`（n=2，n_rows=4 超出训练原始域）：候选域覆盖 **0.0%**（全部拒识 fallback）；v003 marginal 覆盖 0.0% / 硬化覆盖 0.0%。
- 真实 FEMM 求解：18/18 新设计在 1 个 `FemmSession`（内置跨进程锁）中完成并通过 KCL/电流残差 <1e-5；累计求解耗时 16.067 s（时间盒 180 s，within_time_box=True）；全脚本 wall 25.49 s。
- 清理：临时树 `<TEMP>/v018_v004_tmp/` 逐文件 SHA-256/大小清单共 **55** 文件、**8247729** bytes，全部删除=True，清理后存在=False，FEMM staging 残留=[]。
- 完整性：主 DB SHA-256 前后一致 `True`（`3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`）；v003 model/metadata/evaluation*.json/artifact_manifest 哈希前后一致；v003 官方评估只读回放与 official 指标一致=True；未 refit v003、未写主 DB、未把候选写入 models 表。

## 2. 门禁（FEMM 求解前预注册）

- 门禁总结果：**pass=True**；阈值 `{'ki14_val_max_rel_error_pct': 2.0, 'ki14_val_mape_pct': 2.0, 'test_max_rel_error_pct': 2.0, 'test_mape_pct': 1.0, 'domain_coverage_required': 1.0, 'ood_control_coverage_required': 0.0}`。
- 逐项：`femm_all_new_points_verified`=True；`integrity_main_db_and_v003_unchanged`=True；`cleanup_no_temp_residue`=True；`group_split_no_leakage`=True；`val_r1_staggered_n_ge_4`=True；`val_r1_staggered_coverage_eq_1`=True；`val_r1_staggered_max_rel_error_le_tol`=True；`val_r1_staggered_mape_le_tol`=True；`test_r3_staggered_n_ge_4`=True；`test_r3_staggered_coverage_eq_1`=True；`test_r3_staggered_max_rel_error_le_tol`=True；`test_r3_staggered_mape_le_tol`=True；`ood_control_n_ge_1`=True；`ood_control_rejected_coverage_zero`=True
- 说明：即便全部门禁通过，候选状态也仅为 `CANDIDATE_RESEARCH_ONLY`，不写主 DB、不晋级 `RELEASED_RESEARCH`、不称生产/硬件发布；官方 KI-14 在人工评审/正式流程前仍保持 OPEN。

## 3. 只读 census 与隔离划分（源主 DB 只读；仅临时副本改 split）

- 主 DB `databases/simulation_factory.sqlite` 以 `ro&immutable=1 (PRAGMA query_only=ON)` 只读打开；SHA-256 `3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`，未改动=True。
- 82 样本（tier 计数 `{'L1_DOWELL': 24, 'L2_FEMM_2D': 58}`）；58 条 L2 FEMM 行按 split：`{'FIT': 28, 'LAYOUT_SCAN': 12, 'TEST': 4, 'VAL': 4, 'VERIFY': 5, 'VERIFY2': 5}`；按 split/族：`{'FIT': {'r1_rect': 6, 'r2_rect': 7, 'r2_staggered': 8, 'r3_rect': 7}, 'LAYOUT_SCAN': {'layout20_r4c5_rect': 3, 'layout20_r4c5_staggered': 3, 'layout20_r5c4_rect': 3, 'layout20_r5c4_staggered': 3}, 'TEST': {'r3_staggered': 4}, 'VAL': {'r1_rect': 1, 'r2_rect': 1, 'r2_staggered': 1, 'r3_rect': 1}, 'VERIFY': {'r3_staggered': 5}, 'VERIFY2': {'r3_staggered': 5}}`。
- models 表只读记录：`[{'model_id': 'via-coupon-kgeom-dc', 'version': 'v001', 'status': 'CANDIDATE', 'model_type': 'bootstrap_ridge_poly2', 'data_hash': 'ba7db904cdbb76f6f3099aab7de0bf34efb4382b42c84b9992f109457fa3ad9f'}, {'model_id': 'via-coupon-kgeom-dc', 'version': 'v002', 'status': 'CANDIDATE', 'model_type': 'gpr', 'data_hash': 'a1de0645833f99f186a006be5306432c693efdeb9eb64f9af256fcf87633870a'}, {'model_id': 'via-coupon-kgeom-dc', 'version': 'v003', 'status': 'RELEASED_RESEARCH', 'model_type': 'gpr', 'data_hash': '123b3f45187ef88582e0dddfc2560246d90966d478909687db777bf464c2e36b'}]`（v003 仍为 `RELEASED_RESEARCH`，本实验不改）。
- 隔离划分：`V004_FIT` 族 `['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']`（40 行 = 32 既有 DB 行 + 8 新边界点）；`V004_VAL` 族 `['r1_staggered']`（4 新点）；`V004_TEST` 族 `['r3_staggered']`（18 = 14 既有 DB 行 + 4 新点）；`V004_OOD_CONTROL` 族 `['r4_staggered']`（2 新点）；`LAYOUT_SCAN` 12 行排除。
- 无泄漏检查：`{"pairwise_disjoint": true, "families_by_split": {"V004_FIT": ["r1_rect", "r2_rect", "r2_staggered", "r3_rect"], "V004_VAL": ["r1_staggered"], "V004_TEST": ["r3_staggered"], "V004_OOD_CONTROL": ["r4_staggered"]}, "n_by_split": {"V004_FIT": 40, "V004_VAL": 4, "V004_TEST": 18, "V004_OOD_CONTROL": 2}, "physical_designs_unique_within_split": true}`
- 唯一性：Each of the 18 new designs was checked BEFORE any FEMM call against all 58 PASSED L2 rows (physical design hash AND pattern-label-free hole-layout signature), all 82 DB samples (physical hash), the 18 v015/v016/v017 check designs (physical hash AND layout signature), and mutually among themselves on both keys.（DB L2 行 58，DB 全部样本 82，参考 artifact 设计 9）。

## 4. 18 个新设计、唯一性、几何与真实 FEMM 结果（L2 2-D DC，1 A，mesh 0.15 mm / arc 12°）

| 点 | split | 角色 | 族 | 阵列 | pitch x×y (mm) | pad (mm) | FEMM 状态 | K_geom,total | nodes / elems | I_in 残差 | KCL 残差 | 耗时 (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| T01 | `V004_FIT` | training_boundary_supplement | `r1_rect` | 1×2 rect | 1.3×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.201646330 | 3975 / 7713 | 0.000e+00 | 1.821e-14 | 0.761 |
| T02 | `V004_FIT` | training_boundary_supplement | `r1_rect` | 1×4 rect | 1.1×1.0 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.519969429 | 3738 / 7264 | 0.000e+00 | 1.094e-13 | 0.712 |
| T03 | `V004_FIT` | training_boundary_supplement | `r2_rect` | 2×2 rect | 1.3×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.238130639 | 4200 / 8166 | 0.000e+00 | 1.410e-14 | 0.736 |
| T04 | `V004_FIT` | training_boundary_supplement | `r2_rect` | 2×4 rect | 1.1×1.0 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.511018508 | 4174 / 8132 | 0.000e+00 | 1.177e-14 | 0.908 |
| T05 | `V004_FIT` | training_boundary_supplement | `r2_staggered` | 2×3 staggered | 1.3×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.535957464 | 3999 / 7782 | 0.000e+00 | 1.377e-14 | 0.764 |
| T06 | `V004_FIT` | training_boundary_supplement | `r2_staggered` | 2×4 staggered | 1.1×1.0 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.617425812 | 4050 / 7887 | 0.000e+00 | 7.772e-15 | 0.883 |
| T07 | `V004_FIT` | training_boundary_supplement | `r3_rect` | 3×2 rect | 1.3×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.249384891 | 4367 / 8499 | 0.000e+00 | 7.216e-15 | 0.864 |
| T08 | `V004_FIT` | training_boundary_supplement | `r3_rect` | 3×4 rect | 1.1×1.0 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.472991941 | 4617 / 9017 | 0.000e+00 | 9.437e-15 | 1.160 |
| V01 | `V004_VAL` | heldout_validation_degenerate_r1_staggered | `r1_staggered` | 1×2 staggered | 1.1×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.185388179 | 4004 / 7765 | 0.000e+00 | 7.994e-15 | 0.709 |
| V02 | `V004_VAL` | heldout_validation_degenerate_r1_staggered | `r1_staggered` | 1×3 staggered | 1.1×1.0 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.357949932 | 3890 / 7565 | 0.000e+00 | 1.243e-14 | 0.773 |
| V03 | `V004_VAL` | heldout_validation_degenerate_r1_staggered | `r1_staggered` | 1×3 staggered | 1.3×1.2 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.394435019 | 3782 / 7345 | 0.000e+00 | 7.472e-14 | 0.670 |
| V04 | `V004_VAL` | heldout_validation_degenerate_r1_staggered | `r1_staggered` | 1×4 staggered | 1.4×1.2 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.593310303 | 3565 / 6921 | 0.000e+00 | 7.117e-14 | 0.636 |
| S01 | `V004_TEST` | heldout_test_r3_staggered_new | `r3_staggered` | 3×3 staggered | 1.1×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.482346512 | 4370 / 8529 | 0.000e+00 | 4.552e-14 | 1.407 |
| S02 | `V004_TEST` | heldout_test_r3_staggered_new | `r3_staggered` | 3×4 staggered | 1.3×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.617911410 | 4431 / 8653 | 0.000e+00 | 3.875e-14 | 1.199 |
| S03 | `V004_TEST` | heldout_test_r3_staggered_new | `r3_staggered` | 3×2 staggered | 1.1×1.2 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.314432248 | 4296 / 8363 | 0.000e+00 | 2.953e-14 | 0.840 |
| S04 | `V004_TEST` | heldout_test_r3_staggered_new | `r3_staggered` | 3×3 staggered | 1.1×1.0 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.490165304 | 4385 / 8556 | 0.000e+00 | 2.420e-14 | 0.963 |
| O01 | `V004_OOD_CONTROL` | ood_control_r4_staggered_expected_fallback | `r4_staggered` | 4×2 staggered | 1.1×1.1 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.341537083 | 4521 / 8824 | 0.000e+00 | 1.532e-14 | 0.950 |
| O02 | `V004_OOD_CONTROL` | ood_control_r4_staggered_expected_fallback | `r4_staggered` | 4×3 staggered | 1.2×1.0 | 4.0 | `VERIFIED_LIVE_DC` (PASSED, conv=True) | 1.500779067 | 4657 / 9099 | 0.000e+00 | 4.141e-14 | 1.131 |

- 几何校验 18/18 通过；物理设计哈希与孔位签名对既有 82 DB 样本、v015/v016/v017 检查设计及彼此均唯一（详见 `evaluation.json` 各点 `uniqueness`）。
- 每点原始 `.fec/.anc/.json` 3 个文件均已记录 SHA-256/大小后删除；按点清理分组：`{"T01": {"files": 3, "bytes": 401795, "file_names": ["femm_raw/v018-t01-r1c2-rect-p1.3x1.1/v018-t01-r1c2-rect-p1.3x1.1.anc", "femm_raw/v018-t01-r1c2-rect-p1.3x1.1/v018-t01-r1c2-rect-p1.3x1.1.fec", "femm_raw/v018-t01-r1c2-rect-p1.3x1.1/v018-t01-r1c2-rect-p1.3x1.1.json"]}, "T02": {"files": 3, "bytes": 377220, "file_names": ["femm_raw/v018-t02-r1c4-rect-p1.1x1.0/v018-t02-r1c4-rect-p1.1x1.0.anc", "femm_raw/v018-t02-r1c4-rect-p1.1x1.0/v018-t02-r1c4-rect-p1.1x1.0.fec", "femm_raw/v018-t02-r1c4-rect-p1.1x1.0/v018-t02-r1c4-rect-p1.1x1.0.json"]}, "T03": {"files": 3, "bytes": 424500, "file_names": ["femm_raw/v018-t03-r2c2-rect-p1.3x1.1/v018-t03-r2c2-rect-p1.3x1.1.anc", "femm_raw/v018-t03-r2c2-rect-p1.3x1.1/v018-t03-r2c2-rect-p1.3x1.1.fec", "femm_raw/v018-t03-r2c2-rect-p1.3x1.1/v018-t03-r2c2-rect-p1.3x1.1.json"]}, "T04": {"files": 3, "bytes": 419461, "file_names": ["femm_raw/v018-t04-r2c4-rect-p1.1x1.0/v018-t04-r2c4-rect-p1.1x1.0.anc", "femm_raw/v018-t04-r2c4-rect-p1.1x1.0/v018-t04-r2c4-rect-p1.1x1.0.fec", "femm_raw/v018-t04-r2c4-rect-p1.1x1.0/v018-t04-r2c4-rect-p1.1x1.0.json"]}, "T05": {"files": 3, "bytes": 403944, "file_names": ["femm_raw/v018-t05-r2c3-staggered-p1.3x1.1/v018-t05-r2c3-staggered-p1.3x1.1.anc", "femm_raw/v018-t05-r2c3-staggered-p1.3x1.1/v018-t05-r2c3-staggered-p1.3x1.1.fec", "femm_raw/v018-t05-r2c3-staggered-p1.3x1.1/v018-t05-r2c3-staggered-p1.3x1.1.json"]}, "T06": {"files": 3, "bytes": 407785, "file_names": ["femm_raw/v018-t06-r2c4-staggered-p1.1x1.0/v018-t06-r2c4-staggered-p1.1x1.0.anc", "femm_raw/v018-t06-r2c4-staggered-p1.1x1.0/v018-t06-r2c4-staggered-p1.1x1.0.fec", "femm_raw/v018-t06-r2c4-staggered-p1.1x1.0/v018-t06-r2c4-staggered-p1.1x1.0.json"]}, "T07": {"files": 3, "bytes": 441018, "file_names": ["femm_raw/v018-t07-r3c2-rect-p1.3x1.1/v018-t07-r3c2-rect-p1.3x1.1.anc", "femm_raw/v018-t07-r3c2-rect-p1.3x1.1/v018-t07-r3c2-rect-p1.3x1.1.fec", "femm_raw/v018-t07-r3c2-rect-p1.3x1.1/v018-t07-r3c2-rect-p1.3x1.1.json"]}, "T08": {"files": 3, "bytes": 463183, "file_names": ["femm_raw/v018-t08-r3c4-rect-p1.1x1.0/v018-t08-r3c4-rect-p1.1x1.0.anc", "femm_raw/v018-t08-r3c4-rect-p1.1x1.0/v018-t08-r3c4-rect-p1.1x1.0.fec", "femm_raw/v018-t08-r3c4-rect-p1.1x1.0/v018-t08-r3c4-rect-p1.1x1.0.json"]}, "V01": {"files": 3, "bytes": 405664, "file_names": ["femm_raw/v018-v01-r1c2-staggered-p1.1x1.1/v018-v01-r1c2-staggered-p1.1x1.1.anc", "femm_raw/v018-v01-r1c2-staggered-p1.1x1.1/v018-v01-r1c2-staggered-p1.1x1.1.fec", "femm_raw/v018-v01-r1c2-staggered-p1.1x1.1/v018-v01-r1c2-staggered-p1.1x1.1.json"]}, "V02": {"files": 3, "bytes": 394215, "file_names": ["femm_raw/v018-v02-r1c3-staggered-p1.1x1.0/v018-v02-r1c3-staggered-p1.1x1.0.anc", "femm_raw/v018-v02-r1c3-staggered-p1.1x1.0/v018-v02-r1c3-staggered-p1.1x1.0.fec", "femm_raw/v018-v02-r1c3-staggered-p1.1x1.0/v018-v02-r1c3-staggered-p1.1x1.0.json"]}, "V03": {"files": 3, "bytes": 383104, "file_names": ["femm_raw/v018-v03-r1c3-staggered-p1.3x1.2/v018-v03-r1c3-staggered-p1.3x1.2.anc", "femm_raw/v018-v03-r1c3-staggered-p1.3x1.2/v018-v03-r1c3-staggered-p1.3x1.2.fec", "femm_raw/v018-v03-r1c3-staggered-p1.3x1.2/v018-v03-r1c3-staggered-p1.3x1.2.json"]}, "V04": {"files": 3, "bytes": 360204, "file_names": ["femm_raw/v018-v04-r1c4-staggered-p1.4x1.2/v018-v04-r1c4-staggered-p1.4x1.2.anc", "femm_raw/v018-v04-r1c4-staggered-p1.4x1.2/v018-v04-r1c4-staggered-p1.4x1.2.fec", "femm_raw/v018-v04-r1c4-staggered-p1.4x1.2/v018-v04-r1c4-staggered-p1.4x1.2.json"]}, "S01": {"files": 3, "bytes": 441494, "file_names": ["femm_raw/v018-s01-r3c3-staggered-p1.1x1.1/v018-s01-r3c3-staggered-p1.1x1.1.anc", "femm_raw/v018-s01-r3c3-staggered-p1.1x1.1/v018-s01-r3c3-staggered-p1.1x1.1.fec", "femm_raw/v018-s01-r3c3-staggered-p1.1x1.1/v018-s01-r3c3-staggered-p1.1x1.1.json"]}, "S02": {"files": 3, "bytes": 445701, "file_names": ["femm_raw/v018-s02-r3c4-staggered-p1.3x1.1/v018-s02-r3c4-staggered-p1.3x1.1.anc", "femm_raw/v018-s02-r3c4-staggered-p1.3x1.1/v018-s02-r3c4-staggered-p1.3x1.1.fec", "femm_raw/v018-s02-r3c4-staggered-p1.3x1.1/v018-s02-r3c4-staggered-p1.3x1.1.json"]}, "S03": {"files": 3, "bytes": 434871, "file_names": ["femm_raw/v018-s03-r3c2-staggered-p1.1x1.2/v018-s03-r3c2-staggered-p1.1x1.2.anc", "femm_raw/v018-s03-r3c2-staggered-p1.1x1.2/v018-s03-r3c2-staggered-p1.1x1.2.fec", "femm_raw/v018-s03-r3c2-staggered-p1.1x1.2/v018-s03-r3c2-staggered-p1.1x1.2.json"]}, "S04": {"files": 3, "bytes": 441931, "file_names": ["femm_raw/v018-s04-r3c3-staggered-p1.1x1.0/v018-s04-r3c3-staggered-p1.1x1.0.anc", "femm_raw/v018-s04-r3c3-staggered-p1.1x1.0/v018-s04-r3c3-staggered-p1.1x1.0.fec", "femm_raw/v018-s04-r3c3-staggered-p1.1x1.0/v018-s04-r3c3-staggered-p1.1x1.0.json"]}, "O01": {"files": 3, "bytes": 457641, "file_names": ["femm_raw/v018-o01-r4c2-staggered-p1.1x1.1/v018-o01-r4c2-staggered-p1.1x1.1.anc", "femm_raw/v018-o01-r4c2-staggered-p1.1x1.1/v018-o01-r4c2-staggered-p1.1x1.1.fec", "femm_raw/v018-o01-r4c2-staggered-p1.1x1.1/v018-o01-r4c2-staggered-p1.1x1.1.json"]}, "O02": {"files": 3, "bytes": 468158, "file_names": ["femm_raw/v018-o02-r4c3-staggered-p1.2x1.0/v018-o02-r4c3-staggered-p1.2x1.0.anc", "femm_raw/v018-o02-r4c3-staggered-p1.2x1.0/v018-o02-r4c3-staggered-p1.2x1.0.fec", "femm_raw/v018-o02-r4c3-staggered-p1.2x1.0/v018-o02-r4c3-staggered-p1.2x1.0.json"]}}`。

## 5. 候选模型训练、选择与多族 held-out 评估

- 选择流程复用 `experiments.models.fit_predictor`（physics_baseline / ridge_linear / ridge_poly2 / gpr / bootstrap_ridge_poly2 × alpha 网格），在 `V004_FIT` 上拟合、在 held-out `V004_VAL`（r1_staggered）上按 RMSE 选择；最终配置在 `V004_FIT` 上单独重拟合（未把 VAL/TEST/OOD 并入训练）。
- 选中：`gpr`，hyperparameters `{"kernel": "2.02**2 * RBF(length_scale=[2.94, 10, 8.12, 2.58, 10, 10, 10, 2.47]) + WhiteKernel(noise_level=2.49e-05)", "alpha": 1e-08}`；native_std=True。
- 训练内拟合（n=40）：`{"n": 40, "mae": 0.00011798397768513214, "rmse": 0.00017003705239919972, "r2": 0.9999981518793205, "mape_pct": 0.00838179576844181, "max_abs_error": 0.0006163937972458733, "max_abs_rel_error_pct": 0.0407847600636571, "mean_error_bias": -8.577567713885515e-08}`
- **多族 held-out 汇总**：

| 族 / split | n | 候选域覆盖 | 候选 MAPE (%) | 候选 max rel err (%) | v003 对照 MAPE (%) | v003 对照 max rel err (%) |
|---|---|---|---|---|---|---|
| `r1_staggered` / V004_VAL（退化，未进训练） | 4 | 100.0% | 0.1688 | 0.2557 | 3.9447 | 4.5849 |
| `r3_staggered` / V004_TEST（未进训练；14 既有 + 4 新） | 18 | 100.0% | 0.3560 | 1.1700 | 0.4170 | 1.0931 |
| `r4_staggered` / V004_OOD_CONTROL（域外对照，n_rows=4） | 2 | 0.0%（期望 0） | —（硬预测仅观察） | — | — | — |

- TEST 分组：既有 14 DB 行 `{'n': 14, 'mae': 0.00517852241081862, 'rmse': 0.006998141192388874, 'r2': 0.9953844905819853, 'mape_pct': 0.34896501824891973, 'max_abs_error': 0.018818078374619684, 'max_abs_rel_error_pct': 1.1700206285178338, 'mean_error_bias': -0.0003705854261008953}`；新增 4 点 `{'n': 4, 'mae': 0.005725124227473177, 'rmse': 0.006903241378334478, 'r2': 0.9958992332658987, 'mape_pct': 0.3808036959888634, 'max_abs_error': 0.011628324454869832, 'max_abs_rel_error_pct': 0.7187244234997952, 'mean_error_bias': -0.0030631298600307666}`。
- 训练边界补充 8 点属于 V004_FIT 训练集内样本，其候选内样本误差只作拟合诊断，不作为 held-out 指标；预测与 v003 观察见 `evaluation.json` `designs[*].candidate_evaluation` / `v003_frozen_evaluation`。
- **退化族点级明细（held-out r1_staggered n=4）**：

| 点 | K_femm | 候选 K_pred ± std | 候选 rel err (%) | 候选 in_domain / 判定 | v003 K_pred | v003 rel err (%) | v003 marginal in_domain / 判定 | v003 hardened gate |
|---|---|---|---|---|---|---|---|---|
| V01 | 1.185388179 | 1.183409317 ± 0.006165 | 0.1669 | True / `IN_DOMAIN_PASS` | 1.222020110 | 3.0903 | True / `IN_DOMAIN_LARGE_DEVIATION` | False / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |
| V02 | 1.357949932 | 1.360933932 ± 0.005631 | 0.2197 | True / `IN_DOMAIN_PASS` | 1.409790837 | 3.8176 | True / `IN_DOMAIN_LARGE_DEVIATION` | False / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |
| V03 | 1.394435019 | 1.394894607 ± 0.000856 | 0.0330 | True / `IN_DOMAIN_PASS` | 1.454201062 | 4.2860 | True / `IN_DOMAIN_LARGE_DEVIATION` | False / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |
| V04 | 1.593310303 | 1.589236642 ± 0.002430 | 0.2557 | True / `IN_DOMAIN_PASS` | 1.666362529 | 4.5849 | True / `IN_DOMAIN_LARGE_DEVIATION` | False / `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |

- **TEST r3_staggered 点级明细（n=18，含 4 新点 S01–S04 与 14 既有 DB 行）**：

| 点 | 族 | K_femm | 候选 K_pred | 候选 rel err (%) | 候选 in_domain | v003 K_pred | v003 rel err (%) | v003 marginal in_domain |
|---|---|---|---|---|---|---|---|---|
| sample-test-r3_staggered-1-kg | `r3_staggered` | 1.329882567 | 1.335265870 | 0.4048 | True | 1.334750479 | 0.3660 | True |
| sample-test-r3_staggered-2-kg | `r3_staggered` | 1.491790908 | 1.495378078 | 0.2405 | True | 1.495373383 | 0.2401 | True |
| sample-test-r3_staggered-3-kg | `r3_staggered` | 1.589848722 | 1.590344546 | 0.0312 | True | 1.590877008 | 0.0647 | True |
| sample-test-r3_staggered-4-kg | `r3_staggered` | 1.454946123 | 1.458697543 | 0.2578 | True | 1.458433125 | 0.2397 | True |
| sample-verify-r3_staggered-1-kg | `r3_staggered` | 1.358098368 | 1.364254248 | 0.4533 | True | 1.364154235 | 0.4459 | True |
| sample-verify-r3_staggered-2-kg | `r3_staggered` | 1.524155546 | 1.526524371 | 0.1554 | True | 1.527176733 | 0.1982 | True |
| sample-verify-r3_staggered-3-kg | `r3_staggered` | 1.624300458 | 1.620505175 | 0.2337 | True | 1.622081552 | 0.1366 | True |
| sample-verify-r3_staggered-4-kg | `r3_staggered` | 1.565783689 | 1.559265833 | 0.4163 | True | 1.552231059 | 0.8655 | True |
| sample-verify-r3_staggered-5-kg | `r3_staggered` | 1.346458301 | 1.347248159 | 0.0587 | True | 1.341577811 | 0.3625 | True |
| sample-verify2-r3_staggered-1-kg | `r3_staggered` | 1.312699842 | 1.321485303 | 0.6693 | True | 1.307504394 | 0.3958 | True |
| sample-verify2-r3_staggered-2-kg | `r3_staggered` | 1.608354410 | 1.589536331 | 1.1700 | True | 1.590774062 | 1.0931 | True |
| sample-verify2-r3_staggered-3-kg | `r3_staggered` | 1.469501933 | 1.469363493 | 0.0094 | True | 1.460200509 | 0.6330 | True |
| sample-verify2-r3_staggered-4-kg | `r3_staggered` | 1.509026058 | 1.499451960 | 0.6345 | True | 1.498524973 | 0.6959 | True |
| sample-verify2-r3_staggered-5-kg | `r3_staggered` | 1.550404608 | 1.552742425 | 0.1508 | True | 1.552871526 | 0.1591 | True |
| S01 | `r3_staggered` | 1.482346512 | 1.481536414 | 0.0546 | True | 1.480163726 | 0.1473 | True |
| S02 | `r3_staggered` | 1.617911410 | 1.606283086 | 0.7187 | True | 1.610839431 | 0.4371 | True |
| S03 | `r3_staggered` | 1.314432248 | 1.319756237 | 0.4050 | True | 1.319051484 | 0.3514 | True |
| S04 | `r3_staggered` | 1.490165304 | 1.485027219 | 0.3448 | True | 1.480129935 | 0.6734 | True |

- v003 官方评估只读回放：`true`（TEST/VERIFY/VERIFY2 既有 r3_staggered 行回放与官方 `evaluation*.json` 指标一致=True）。
- OOD 对照 r4_staggered 硬预测仅观察（would_be_used=False）：`{'n': 2, 'mae': 0.08027944050296443, 'rmse': 0.08324758601441032, 'r2': -0.09317106588749224, 'mape_pct': 5.753787147639193, 'max_abs_error': 0.10231060047600349, 'max_abs_rel_error_pct': 7.6263714049161475, 'mean_error_bias': 0.08027944050296443}`；候选与 v003 均正确拒识为 fallback。

## 6. KI-14 是否修复与是否牺牲其他族（研究候选结论）

- **是否修复退化族**：在 4 个全新 held-out `r1_staggered`（n_rows=1）真实 FEMM 点上，冻结 v003（marginal 规则）会输出 in-domain 硬预测但最大相对误差 4.5849%（4/4 点超过 2% 容限，复现 KI-14）；候选通过 `staggered_effective` 物理等价特征 + 8 个训练族边界新点补充覆盖，使全部 4 点 in_domain 且最大相对误差降至 0.2557%（≤2%），且与 r1_rect 孪生预测 ΔK=0。结论：**True**（仅隔离研究候选证据；官方 KI-14 仍需人工评审/正式版本流程，本轮未改 v003/主 DB/官方评估）。
- **是否牺牲其他族**：同一批 held-out `r3_staggered`（n=18）上候选 MAPE 0.3560% / max 1.1700% / 覆盖 100.0%；冻结 v003 MAPE 0.4170% / max 1.0931%。`candidate_did_not_worsen_pointwise_max_abs_rel_error_vs_v003`=False；`candidate_no_sacrifice_on_test_r3_staggered`=True。若候选 MAPE 高于 v003，如实记录为代价/权衡而非隐藏。
- 域外安全行为：`r4_staggered`（n_rows=4）候选 raw/feature 域外 100% fallback，未通过扩大域假装覆盖。
- 候选域门禁：`joint_feature_support`（有效特征空间）`{"schema_version": "1.0", "rule": "degenerate_staggered_n_rows_le_1_equivalent_to_rect_requires_effective_n_rows_le_1_support", "max_n_rows_degenerate": 1, "support_available": true, "n_training_rows": 40, "n_parsed_rows": 40, "n_unparsed_rows": 0, "observed_pattern_n_rows": [{"pattern": "rect", "n_rows": 1, "count": 9}, {"pattern": "rect", "n_rows": 2, "count": 10}, {"pattern": "rect", "n_rows": 3, "count": 10}, {"pattern": "staggered", "n_rows": 2, "count": 11}], "observed_effective_staggered_n_rows": [{"staggered_effective": 0, "n_rows": 1, "count": 9}, {"staggered_effective": 0, "n_rows": 2, "count": 10}, {"staggered_effective": 0, "n_rows": 3, "count": 10}, {"staggered_effective": 1, "n_rows": 2, "count": 11}], "effective_n_rows_le_1_supported": true, "effective_n_rows_le_1_support_count": 9, "degenerate_staggered_training_row_count": 0, "degenerate_staggered_resolved_by_rect_twin": true, "source": "inferred_from_effective_training_rows", "note": "Literal (staggered, n_rows<=1) training rows are not required by this candidate rule because the layout equals rect; training rows with n_rows<=1 and staggered_effective=0 provide the effective support. V0.1.7 production gate in experiments/domain.py is unchanged and still rejects unsupported literal degenerate staggered joint features."}`；raw box `{"n_rows": {"min": 1.0, "max": 3.0}, "n_cols": {"min": 2.0, "max": 4.0}, "pitch_x_mm": {"min": 1.0, "max": 1.4}, "pitch_y_mm": {"min": 1.0, "max": 1.2}, "finished_diameter_mm": {"min": 0.3, "max": 0.3}, "plating_um": {"min": 25.0, "max": 25.0}, "barrel_length_mm": {"min": 1.6, "max": 1.6}, "inlet_length_mm": {"min": 3.0, "max": 3.0}, "pad_width_mm": {"min": 4.0, "max": 4.0}, "edge_margin_mm": {"min": 1.2, "max": 1.2}, "copper_thickness_um": {"min": 35.0, "max": 35.0}, "temp_c": {"min": 20.0, "max": 20.0}}`。

## 7. 清理清单与计时

- 临时根（占位）`<TEMP>/v018_v004_tmp/`：
  - FEMM raw：54 文件，7571889 bytes；deleted=True；staging 残留 `[]`。
  - 隔离 DB 等剩余临时文件：1 文件，675840 bytes；deleted=True；exists_after=False。
  - 合计 55 文件 / 8247729 bytes；all_deleted=True；temp_root_exists_after_cleanup=False。
- 计时：FEMM 累计 16.067 s（within_time_box=True，box 180 s）；脚本总 wall 25.49 s。
- 清理文件明细（相对临时根）：

| 相对路径 | 大小 (bytes) | SHA-256 |
|---|---|---|
| `femm_raw/v018-o01-r4c2-staggered-p1.1x1.1/v018-o01-r4c2-staggered-p1.1x1.1.anc` | 447555 | `7e4da3021bf732f6d857c9162d613de1d36c1f0af26cd36466ad576324b721bd` |
| `femm_raw/v018-o01-r4c2-staggered-p1.1x1.1/v018-o01-r4c2-staggered-p1.1x1.1.fec` | 3941 | `345c29b5dff3819a66bfbcffe90af98e8b4144bcb3f4aca55db8e79bf98c1af6` |
| `femm_raw/v018-o01-r4c2-staggered-p1.1x1.1/v018-o01-r4c2-staggered-p1.1x1.1.json` | 6145 | `667a008f376958074c419dcb5f48b0451b14e3b7cd7b5e366c64bdb068224f34` |
| `femm_raw/v018-o02-r4c3-staggered-p1.2x1.0/v018-o02-r4c3-staggered-p1.2x1.0.anc` | 456886 | `a1b51d8239b7d404a8c4cd24c0f9cb3aa6cab30ba677d09cf0b7375af93beaa5` |
| `femm_raw/v018-o02-r4c3-staggered-p1.2x1.0/v018-o02-r4c3-staggered-p1.2x1.0.fec` | 4764 | `2834b4b62f0d7a7034e74d4957bc6290705a435b2d7b9867b4858927018eb25c` |
| `femm_raw/v018-o02-r4c3-staggered-p1.2x1.0/v018-o02-r4c3-staggered-p1.2x1.0.json` | 6508 | `50cce1316b96676fbb6b003eb2309e095d985a040db085f202032820c8c0da37` |
| `femm_raw/v018-s01-r3c3-staggered-p1.1x1.1/v018-s01-r3c3-staggered-p1.1x1.1.anc` | 431155 | `536817ad1cba7c47f8fb32e5618bff730099bdd56e9e401c920f79c37d403186` |
| `femm_raw/v018-s01-r3c3-staggered-p1.1x1.1/v018-s01-r3c3-staggered-p1.1x1.1.fec` | 4150 | `001fa54f0b93cf4c8b58121fd4420ca4402a3ae6cb0d19d73c4fd12c15308d5b` |
| `femm_raw/v018-s01-r3c3-staggered-p1.1x1.1/v018-s01-r3c3-staggered-p1.1x1.1.json` | 6189 | `4699d405f7d2dbc732cbc706a5acf62f2408c2b6131136afdc79ad61dfbd9e58` |
| `femm_raw/v018-s02-r3c4-staggered-p1.3x1.1/v018-s02-r3c4-staggered-p1.3x1.1.anc` | 433801 | `4a3b99411f7cd72f93adbbefbe42b9b581f09b9f0f7497537c12c33943ee495f` |
| `femm_raw/v018-s02-r3c4-staggered-p1.3x1.1/v018-s02-r3c4-staggered-p1.3x1.1.fec` | 5131 | `a65f379fa1b08e8d5acdc56c90ccba1f63debf9cdbd96aa2e14544e0190333b9` |
| `femm_raw/v018-s02-r3c4-staggered-p1.3x1.1/v018-s02-r3c4-staggered-p1.3x1.1.json` | 6769 | `972c50e807de4cfc614bb5990daa566d80464a8d0bd8dc98c6c5719653f42580` |
| `femm_raw/v018-s03-r3c2-staggered-p1.1x1.2/v018-s03-r3c2-staggered-p1.1x1.2.anc` | 426024 | `7d1e14c7ae843d293e8d1c6cc0b8db2fdff0cd49935c29c133418eef5d493abf` |
| `femm_raw/v018-s03-r3c2-staggered-p1.1x1.2/v018-s03-r3c2-staggered-p1.1x1.2.fec` | 3146 | `9f890d5d48cdd5c462667daec8b6c8a92a52b5bfffa04e89ce32fc0b79894fb5` |
| `femm_raw/v018-s03-r3c2-staggered-p1.1x1.2/v018-s03-r3c2-staggered-p1.1x1.2.json` | 5701 | `ec1a66a2d3e8adeb53443e5b6cd26b93b5a91b193eae04afbfb34bd699900c6e` |
| `femm_raw/v018-s04-r3c3-staggered-p1.1x1.0/v018-s04-r3c3-staggered-p1.1x1.0.anc` | 431995 | `3974e7a8048f347a008de8fe71cc6e6f70184a43522e38b367f10322152ee6a7` |
| `femm_raw/v018-s04-r3c3-staggered-p1.1x1.0/v018-s04-r3c3-staggered-p1.1x1.0.fec` | 3835 | `683c2fdd198bd6fe68deb5eca84464089af858e566116ef3225a8471816d98ac` |
| `femm_raw/v018-s04-r3c3-staggered-p1.1x1.0/v018-s04-r3c3-staggered-p1.1x1.0.json` | 6101 | `a4ffcf5aa11ec0b6df3fc4288facf048df497b2756958bf7b434bb4021ee86ec` |
| `femm_raw/v018-t01-r1c2-rect-p1.3x1.1/v018-t01-r1c2-rect-p1.3x1.1.anc` | 395295 | `6c6a27f375bf6df23bde608b81c9a11e3e63a19a651453be908718d298fdd6cc` |
| `femm_raw/v018-t01-r1c2-rect-p1.3x1.1/v018-t01-r1c2-rect-p1.3x1.1.fec` | 1728 | `e4b242ea982f9c35551345b69fea194d89a9158e782cbac8c7cc6475e2547850` |
| `femm_raw/v018-t01-r1c2-rect-p1.3x1.1/v018-t01-r1c2-rect-p1.3x1.1.json` | 4772 | `ac617c07be15cd6e73888c15e1f3ccea5d47e88febcc8a3f89e2143566675c92` |
| `femm_raw/v018-t02-r1c4-rect-p1.1x1.0/v018-t02-r1c4-rect-p1.1x1.0.anc` | 369758 | `64d5336afcaacabe06d9799900239de555a82e617315ba45b7156ecf25c8bb36` |
| `femm_raw/v018-t02-r1c4-rect-p1.1x1.0/v018-t02-r1c4-rect-p1.1x1.0.fec` | 2331 | `5d87109929b05c56fad94cecaf3670f38dc3694b58b3a37e8a8819a186028646` |
| `femm_raw/v018-t02-r1c4-rect-p1.1x1.0/v018-t02-r1c4-rect-p1.1x1.0.json` | 5131 | `07c243329607fc38d0175f21623ed7aea33082ef32f5f07c5228f110f9e97a17` |
| `femm_raw/v018-t03-r2c2-rect-p1.3x1.1/v018-t03-r2c2-rect-p1.3x1.1.anc` | 416892 | `a3a496bda25a22982d1897695f8b3f236e9739533ea2835e0ac0332ad046cd32` |
| `femm_raw/v018-t03-r2c2-rect-p1.3x1.1/v018-t03-r2c2-rect-p1.3x1.1.fec` | 2434 | `55a7d7200e6ba46d7ee08f99f6c2f4148a1243183fdb9a66fb2b99d0802db0ec` |
| `femm_raw/v018-t03-r2c2-rect-p1.3x1.1/v018-t03-r2c2-rect-p1.3x1.1.json` | 5174 | `cc679b360d3157f0e1b33262b4d66d0cc9c21da34df12702a44016a7906b1ff6` |
| `femm_raw/v018-t04-r2c4-rect-p1.1x1.0/v018-t04-r2c4-rect-p1.1x1.0.anc` | 410038 | `0c89c0c40a90318031b26a50acd412b577235fe310880d4cca8f11293509a7ef` |
| `femm_raw/v018-t04-r2c4-rect-p1.1x1.0/v018-t04-r2c4-rect-p1.1x1.0.fec` | 3575 | `9e407f4f805c972758edc005f6502181f7b04748e4c8aef35f1a2704015d8f94` |
| `femm_raw/v018-t04-r2c4-rect-p1.1x1.0/v018-t04-r2c4-rect-p1.1x1.0.json` | 5848 | `dd5d3fc4b77b4f4242b4522007bdeb9cdc29c3a74a2d56ef64b21520f97cc797` |
| `femm_raw/v018-t05-r2c3-staggered-p1.3x1.1/v018-t05-r2c3-staggered-p1.3x1.1.anc` | 395136 | `2f66f01ac41f33af16c4bdcb6908faeb83046c83a60d99e6ba497a33c61faf64` |
| `femm_raw/v018-t05-r2c3-staggered-p1.3x1.1/v018-t05-r2c3-staggered-p1.3x1.1.fec` | 3133 | `5a6f977bb36de819aaa4c03e5edd1bbaf21c4388d4c80d20107bc22ac2e214b8` |
| `femm_raw/v018-t05-r2c3-staggered-p1.3x1.1/v018-t05-r2c3-staggered-p1.3x1.1.json` | 5675 | `b9f966ff8b92e17a1cd192027d8fc7a31f102fd1282aed77f8d1f893a40d0e7c` |
| `femm_raw/v018-t06-r2c4-staggered-p1.1x1.0/v018-t06-r2c4-staggered-p1.1x1.0.anc` | 398277 | `8d928b5c6348d89f6b497cd42162aa31ae03deeb248e761be0bbf8e19c6a9dc5` |
| `femm_raw/v018-t06-r2c4-staggered-p1.1x1.0/v018-t06-r2c4-staggered-p1.1x1.0.fec` | 3593 | `e70042ab15659c88fd924cdcf1236321541a69c477fe660095b5284af0e1120c` |
| `femm_raw/v018-t06-r2c4-staggered-p1.1x1.0/v018-t06-r2c4-staggered-p1.1x1.0.json` | 5915 | `01dd54433b3401b4b2df1080a7495290697d2ed5818b25d1a820d81115bf78ef` |
| `femm_raw/v018-t07-r3c2-rect-p1.3x1.1/v018-t07-r3c2-rect-p1.3x1.1.anc` | 432384 | `61815ecc9d8057fdf4d6a4f03a0f62bb123c1b86b1643f84583370aa1f2585eb` |
| `femm_raw/v018-t07-r3c2-rect-p1.3x1.1/v018-t07-r3c2-rect-p1.3x1.1.fec` | 3114 | `debdbf6420fd46c0194e5e5ab52675d8cada31591ee22377a12f9aaabdb07b37` |
| `femm_raw/v018-t07-r3c2-rect-p1.3x1.1/v018-t07-r3c2-rect-p1.3x1.1.json` | 5520 | `9fa1630aed0f56b0139f6037c36109f9700fb75d84747c8bce4c453bf320c131` |
| `femm_raw/v018-t08-r3c4-rect-p1.1x1.0/v018-t08-r3c4-rect-p1.1x1.0.anc` | 451883 | `8f3380706116fe01611c3f620d6029c00b7c2e839c937474ffeecd054b5b4cb7` |
| `femm_raw/v018-t08-r3c4-rect-p1.1x1.0/v018-t08-r3c4-rect-p1.1x1.0.fec` | 4735 | `ce7f2a5e28d8113d0cbefa179d1c87443c57789c2601cfb602d1b3cce4ec2316` |
| `femm_raw/v018-t08-r3c4-rect-p1.1x1.0/v018-t08-r3c4-rect-p1.1x1.0.json` | 6565 | `201631b5da1eea950ff027e8700296997ae7ab5a75455d4532ca07cdcd4f6b66` |
| `femm_raw/v018-v01-r1c2-staggered-p1.1x1.1/v018-v01-r1c2-staggered-p1.1x1.1.anc` | 399092 | `f6abcb4235638b5d02eb0080766cc9fc13696d6c7350930b89631b701cb84c0b` |
| `femm_raw/v018-v01-r1c2-staggered-p1.1x1.1/v018-v01-r1c2-staggered-p1.1x1.1.fec` | 1758 | `55329ae0b5a199a14b5a9facfe3966b1e87b6d098b496c7fab718104962a1442` |
| `femm_raw/v018-v01-r1c2-staggered-p1.1x1.1/v018-v01-r1c2-staggered-p1.1x1.1.json` | 4814 | `372f844f8e91fca494536f3bba75a700d8485f0ed84ac87472c3b8be509a7f3c` |
| `femm_raw/v018-v02-r1c3-staggered-p1.1x1.0/v018-v02-r1c3-staggered-p1.1x1.0.anc` | 387139 | `bab9b7593ee73edfe9d407b31cb2741b7d592045e7b558e43bf48ab630a5236b` |
| `femm_raw/v018-v02-r1c3-staggered-p1.1x1.0/v018-v02-r1c3-staggered-p1.1x1.0.fec` | 2058 | `a03229c0cc59a11f8b94dd10debbb26c09768fcdc73475b52e5103ff89da5b0b` |
| `femm_raw/v018-v02-r1c3-staggered-p1.1x1.0/v018-v02-r1c3-staggered-p1.1x1.0.json` | 5018 | `5ebbe0333c34adb80de0f9abab9241e24ccc7dd795c57271fa6fe06e9af85e0d` |
| `femm_raw/v018-v03-r1c3-staggered-p1.3x1.2/v018-v03-r1c3-staggered-p1.3x1.2.anc` | 376013 | `949fa218343edd4fa0527b2173e6ca09824040f5df6b73f4946d5dad1884298d` |
| `femm_raw/v018-v03-r1c3-staggered-p1.3x1.2/v018-v03-r1c3-staggered-p1.3x1.2.fec` | 2058 | `8a5b5ac4293d76717e5d7c309d6a8f095b7ecd4940b72f8594670ab0b523d6aa` |
| `femm_raw/v018-v03-r1c3-staggered-p1.3x1.2/v018-v03-r1c3-staggered-p1.3x1.2.json` | 5033 | `1bad39cf75b64825ca7edb4ab200c1e1b9869621fd39168bab68ef30ca2d446e` |
| `femm_raw/v018-v04-r1c4-staggered-p1.4x1.2/v018-v04-r1c4-staggered-p1.4x1.2.anc` | 352730 | `3036217b8b0b643c0209455a19b32d01df950a12b91ebc82a7218b4be4d2a8d8` |
| `femm_raw/v018-v04-r1c4-staggered-p1.4x1.2/v018-v04-r1c4-staggered-p1.4x1.2.fec` | 2347 | `b1d3864e85241ba653fed15de27a41531c240f4f4aa3d507fe63c41b6aae3120` |
| `femm_raw/v018-v04-r1c4-staggered-p1.4x1.2/v018-v04-r1c4-staggered-p1.4x1.2.json` | 5127 | `38a75fcc71b6d88882c557f91aff7dd6dfce18c272dcdfa98a165c3add7a68ff` |
| `simulation_factory_isolated.sqlite` | 675840 | `dead7a6f8ec2904b6923aa2d3d57c90e753f0c49149688861adbc80c03d47196` |

## 8. 模型 / DB / v003 完整性与未改动声明

- 主 DB SHA-256：`3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c`（大小 565248 B，mtime_ns 1798463001302151900）前后一致；`main_db_written=False`、`candidate_registered_in_main_db=False`、`model_status_changed_in_main_db=False`。
- v003 只读哈希（前后一致）：`model.joblib` `ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593`；`metadata.json` `97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d`；`evaluation.json` `f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999`；`evaluation_verify.json` `9b9a4040ee79ff77ef92b1fafa6c4fd5718c38e9ab5f4b11b96078761703eaf1`；`evaluation_verify2.json` `7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e`；`artifact_manifest.json` `a8b82fd654973e433aff97895d03955c35b99f17864a430bc9ab7868e66cdb74`。
- v015/v016/v017 参考 artifacts 只读哈希（前后一致）：`ood_family_check_v015.json` `ae3e5bb15083e27bf7079cbda6031fa5629b10223bdcbe485a793c2c60b36666`；`independent_family_check_v016.json` `38de48e311ce572f9074b2657f2c919bd3bf936cea0168d60874ab08914db886`；`additional_heldout_check_v017.json` `d4e596408388cad71882d22168f92d27a306f352460299a2c1fb99301d2e7639`。
- v003 未 refit、未写任何文件、未改模型状态；候选模型只写入 `artifacts/models/via-coupon-kgeom-dc/v004-candidate/`（含 model.joblib / metadata.json / evaluation.json / artifact_manifest.json 以及如有 uncertainty_model.joblib），目录总量 < 2 MB。

## 9. 限制与未验证项

- Isolated research-candidate experiment only: the candidate is NOT inserted into the main DB, NOT promoted to RELEASED_RESEARCH, and the frozen v003 model/evaluation/history are untouched; official KI-14 remains OPEN until reviewed and formally handled.
- The candidate's KI-14 repair relies on a physics-informed feature transform (staggered_effective = staggered * I(n_rows>=2)) plus 8 new boundary training points in the four training families; no r1_staggered row is in training (it is the held-out validation family), so the degenerate family is handled by exact effective-feature equivalence to the r1_rect twin, not by direct degenerate training labels.
- r1_staggered (n_rows=1) is physically degenerate (identical 2-D hole layout to r1_rect); results do not validate non-degenerate unseen staggered families or n_rows>=4 without new data (r4_staggered is intentionally OOD and rejected).
- Finite sample sizes: validation r1_staggered n=4 new points; test r3_staggered n=18 (14 existing DB rows + 4 new); OOD control r4_staggered n=2. These are representative, non-exhaustive samples of the design box.
- L2 FEMM 2-D DC current-flow, fixed-0 V via electrodes, analytical barrel resistance, single default mesh (0.15 mm / 12 deg arc), 20 C, 1 A; no AC skin/proximity/eddy-current, 3-D, thermal, insulation or manufacturing qualification; KCL pass does not prove mesh convergence. Hardware remains NOT_RELEASED.
- The 2.0% tolerance and 1.0% test MAPE threshold are pre-registered engineering criteria grounded in prior held-out errors, not manufacturer specifications.
- Feature transform / candidate joint-support rule exist only in planarmag.experiments.v018_candidate and this isolated artifact; experiments/domain.py and fitting.py production paths were not modified.
