# V0.1.1（d857ec9）已保存证据独立审计

- 审计对象：`PlanarMag-Design-OS` Git 提交 `d857ec996a4aabd051bff48422b34ef229a0f3b1`（V0.1.1，父提交 `fa77043`）所保存的代码、数据库与 artifacts。
- 审计时间：2026-12-28 09:43–09:53（+08:00）。
- 审计方式：只读独立复核。未运行 FEMM/pyfemm、KiCad、git commit/push、测试套件或任何会写数据库/artifacts 的脚本；Python 一律 `-B`；SQLite 一律用 `file:...?mode=ro&immutable=1` 只读 URI 打开临时快照。
- 快照：审计期间工作区被另一进程持续修改（见 §1.1），因此以 `git archive --format=tar HEAD` 导出到 `D:\Temp\19863\opencode\v011audit\head_snapshot` 的 `d857ec9` 内容为准；快照数据库 `databases/simulation_factory.sqlite` 的 SHA-256 = `1cfa4bcc39acebc6d2d6328bf53ce7b50d0d157e68b94a8a6acc24469ce7bd5f`，与 `artifacts/DELIVERY_MANIFEST.json` 中记录一致。
- 复核脚本与输出留在 `D:\Temp\19863\opencode\v011audit\`（不进入仓库）。本文件是本次审计在仓库内创建的唯一文件。
- 物理设计/硬件发布状态：**NOT_RELEASED**（不变）。

---

## 1. 结论摘要

**总体结论：原始求解/数据库/指标复算的核心数据链大体真实（VERIFIED）；但验证叙事、适用域门禁、网格收敛证据和发布前提存在实质缺陷（FAILED）；审计范围外的能力项为 UNVERIFIED。V0.1.1 的 `RELEASED_RESEARCH` 结论及验证清单不能按原文照单接受，需在 V0.1.2 修正并重新出证据。**

| # | 审计项 | 结论 | 关键依据 |
|---|---|---|---|
| 1 | Git / 清单 SHA-256 / 验证 JSON / 82 tests | **VERIFIED（带保留）**；清单完整性 **FAILED** | HEAD=`d857ec9`；09:44 时点清单 48/48 匹配工作树；但清单只覆盖 45/289 个受控证据文件，且 6 个条目哈希绑定 CRLF 工作树副本 |
| 2 | SQLite 完整性、计数、KCL、target/SHA 链 | **VERIFIED** | `integrity_check=ok`、`foreign_key_check=[]`、82 样本/82 运行、58 个 L2 全 PASSED、最大 KCL 残差 `8.260e-14`、target 与 58 份 FEMM JSON 逐条完全相等、`.fec/.anc` SHA-256 58/58 一致 |
| 2b | 跨 split 重复设计 | **FAILED** | `VERIFY-5` 与 `VERIFY2-2` 物理参数、特征向量、`.fec`/`.anc` SHA-256 全部相同（`bdf4de1f…` / `65dc95d4…`），仅 `coupon_id` 不同；VERIFY2 只有 4 个独立设计 |
| 3 | 模型状态与 v003 指标复算 | 状态与指标 **VERIFIED**；"未触碰 VERIFY2" **FAILED** | v001/v002/v003 状态与复算指标均与报告一致；剔除重复点后 VERIFY2(n=4)：R²=`0.992897`、MAPE=`0.4709%`、max rel=`0.6959%`，仍高于门禁阈值 |
| 4 | 适用域漏洞 | **FAILED** | 保持 8 维特征相同，任意改 `plating_um`、`barrel_length_mm`、`copper_thickness_um`（乃至 `temp_c`），v003（以及 v001/v002 在其域内基点）`outside_z=0.0`、`in_domain=True`，预测值逐位不变 |
| 5 | 网格收敛证据 | **FAILED（作为收敛证据）** | 4 档网格 0.40/0.25/0.15/0.10 mm，节点数 4449→4436→4426→4468（非单调，最细/最粗仅 +0.43%），单元数 +0.40%，弧段角固定 12°；不构成真实网格细化 |
| 6 | KiCad DRC 原始 JSON | **VERIFIED（计数）**；DRC 本身未通过 | 25 violations（24 warning + 1 error）+ 18 unconnected（全 error）+ 0 parity；`drc_clean=False`；报告只写总数未写严重级别构成 |
| 7 | N=20 布局扫描损耗独立计算 | 求解/S 复算 **VERIFIED**；0.25 W 预算结论 **FAILED（报告未披露）** | 理想 `R_single=1.080647 mΩ`；12 布局 S=3.3052–4.5268、66.64 A 孔壁损耗 0.7931–1.0862 W，**0/12 ≤ 0.25 W**；计入极板扩展总损耗 1.83–2.22 W；固定 0 V 电极近似 |
| 8 | 其他陈述（图题、硬编码、`--fresh` 等） | **FAILED（多项）** | `factory_figures.py:112` 图题称 v002 "pass TEST + untouched VERIFY" 不实；验证 JSON 19/20 状态硬编码；`--fresh` 直接删除数据库/模型/历史；报告适用域措辞与实测矛盾 |

**分项判定：**

- **VERIFIED**：HEAD/提交结构；`test_log.txt` 与 82 个测试方法的一致性（仅核对已保存日志，未重跑）；SQLite 完整性与外键一致性；tier/split 计数；58 个 L2 运行状态与 KCL；target 与逐条 FEMM JSON 一致性；原始 `.fec/.anc` SHA-256；v001/v002/v003 状态与报告/评估文件指标复算一致性；v003 指标复算值；训练 ID 与 TEST/VERIFY2 无 ID 重叠；基准参考点（0.02552544 mm²、1.080647 mΩ、N=20、0.239952 W、0.286937 mm）；L0 优化 81/73/10 与选中点数值；Dowell 400 kHz/70 µm F_R=1.3508 与 1.0178；KiCad DRC 原始计数；N=20 的 S 与求解状态。
- **FAILED**：VERIFY2 "5 个未触碰独立点"及去重后仍以原文表述的发布前提；适用域对 plating/barrel/copper（及温度）零防护；网格收敛声明；清单只覆盖 48/289 证据文件及换行符敏感哈希；`factory_figures.py` v002 验证通过图题；parity 图把 VERIFY2 标为 "VERIFY (untouched)"；验证 JSON 绝大多数状态硬编码；`--fresh` 无备份删除历史；报告未披露 N=20 全部布局超出 0.25 W 预算；报告适用域文字自相矛盾。
- **UNVERIFIED（本审计范围外，未独立复核）**：Maxwell/PyAEDT、PLECS、MATLAB 能力探测；Zotero 只读编目 104 条与文献学习/OpenAlex 9/9、12/12、36 条；Xie 2026 复现数值；`run_all_checks_console.txt` 的真实执行过程；测试套件当前能否重跑通过（禁止运行会写库/调用求解器的测试）。硬件/制造/绝缘/热/EMC 一律 NOT_RELEASED。

---

### 1.1 工作区并发修改观察（重要）

审计开始时 `git status --short` 为空，随后工作树在同一小时内被另一进程持续改写：

| 本地时间 | 观察 |
|---|---|
| ~09:43 | `git status --porcelain=v1` 出现 ` M src/planarmag/solvers/femm/adapter.py`（+91/−10 行，FEMM 锁与网格细化逻辑）及未跟踪 `artifacts/data_factory/femm_mesh_convergence_refined/` |
| ~09:44 | 对工作树当前文件核验清单：48/48 SHA-256 匹配；SQLite 读取尚未变化 |
| 09:46:58 | 工作树 `databases/simulation_factory.sqlite` SHA-256 已变为 `6c4b5b6d7f2bb65c63bfffadbe674ffb1ba0cc97889af6271d213621c2784d89`（≠ HEAD `1cfa4bcc…`）；10 个已修改文件 |
| 09:52:46 | 20 个已修改文件 + 21 个未跟踪条目（`features.py`、`domain.py`、`fitting.py`、`factory.py`、`run_simulation_factory.py`、`databases/simulation_factory.sqlite`、`artifacts/capability/kicad_via_coupon_drc.json`、`v003/evaluation_verify2.json`、多个新测试与 `femm_coupled_probe/` 等） |

**observation**：这些改动不是本审计产生的；本审计未写入、未暂存、未提交任何仓库文件（仅新建本 Markdown）。
**inference**：这是并行的 V0.1.2 开发/修复工作；若直接以当前工作树重新生成报告，证据将不再是 `d857ec9`。
**unknown**：并发进程的最终目标与完成度不在本审计范围。

---

## 2. 逐项证据

### 2.1 Git、交付清单、验证 JSON、test_log

**命令**：`git log --oneline -2`；`git rev-parse HEAD`；`python -B D:\Temp\19863\opencode\v011audit\audit_meta.py`；`meta_snap.py`；`head_blob_check.py`；`manifest_cats.py`。

- `HEAD = d857ec996a4aabd051bff48422b34ef229a0f3b1`，仅两个提交：`fa77043`（V0.1）、`d857ec9`（V0.1.1）；提交时间 `2026-12-28 01:41:48 +0800`；分支 `main`。`HEAD` 树共 369 个受控文件（src 49、tests 12、scripts 7、adapters 3、artifacts 252、databases 8、docs 9、schemas 20 等）。
- **交付清单** `artifacts/DELIVERY_MANIFEST.json`：`version=0.1.1`、`generated_at=2026-12-27T17:40:59+00:00`、`files` 共 **48** 条（3 个根文件 + 45 个证据/文档/模式文件）。09:44 对工作树逐条重算 SHA-256 与字节数：**48/48 匹配，0 缺失，0 不匹配**；`artifacts/validation/delivery_manifest_verification.json` 记录 `checked=48, missing=[], mismatched=[], status=VERIFIED`，与之一致。
- **HEAD blob 对照**：`git cat-file blob HEAD:<path>` 逐条 SHA-256，**42/48 直接匹配**；其余 6 个（`artifacts/test_log.txt`、`benchmark-001/via_optimization_candidates.csv`、`via_pareto_front.csv`、`models/.../v001/metadata.json`、`v002/metadata.json`、`v003/metadata.json`）在 HEAD blob 为 LF、清单哈希对应工作树 CRLF 副本；将换行统一后 48/48 内容一致。**保留意见**：清单哈希未做换行归一化，换行配置不同的检出/跨平台复核会对这 6 个文件报不匹配。
- **清单覆盖缺口（FAILED）**：`artifacts/`、`databases/`、`docs/`、`schemas/` 共 289 个受控证据文件中仅 **45 个**（15.6%）进入清单，**244 个未覆盖**。未覆盖的关键证据包括：58 个入库 L2 运行对应的 174 个原始 `.fec/.anc/.json` 文件、`artifacts/capability/kicad_via_coupon_drc.json`（DRC 原始 JSON）、3 个 `model.joblib`、`v002/evaluation_verify2.json`、全部 `artifact_manifest.json`、网格/探针原始文件、`femm_layout_n20/n20_layout_scan.csv` 等。清单由 `scripts/build_report.py:388-409` 的 `key_paths` 白名单生成，而非全量交付物。
- **验证 JSON** `artifacts/validation/V0_1_validation.json`：`target_id=PM-DOS-V0.1.1-OPTIMIZATION`、`generated_at=2026-12-27T17:40:59+00:00`、`overall_status=VERIFIED_FOR_EXECUTED_SCOPE_WITH_EXPLICIT_UNVERIFIED_ITEMS`、`hardware_release_status=NOT_RELEASED`；20 条 checks 的分布：`VERIFIED` 11、`VERIFIED_DC_2D_SCOPE` 3、`VERIFIED_L0_ONLY` 1、`VERIFIED_L1_ONLY` 1、`VERIFIED_WITH_UNVERIFIED_LIVE_RUNS` 1、`VERIFIED_RESEARCH_SURROGATE` 1、`VERIFIED_READONLY_AUDIT_INTEGRATED` 1、`UNVERIFIED_NOT_IMPLEMENTED` 1；`tests={ran:82, seconds:9.604, ok:true, skipped:0}`；`models` 为 v001/v002 CANDIDATE、v003 RELEASED_RESEARCH。**注意**：`build_report.py:326-347` 中除 V01-17 外 19 条状态均为字面量硬编码，`overall_status` 在 `build_report.py:353` 亦为硬编码（详见 §2.8）。
- **test_log**：`artifacts/test_log.txt`（9568 B，SHA-256 `30ae37be…` 与清单一致）共 82 行 `... ok`、0 行 FAIL/ERROR、82 个唯一测试名，结尾 `Ran 82 tests in 9.604s` / `OK`；模块分布 `test_winding_graph 17、test_analytical 14、test_data_factory 11、test_dowell 9、test_geometry 8、test_literature 6、test_protocol_models 6、test_benchmark_artifacts 5、test_femm_integration 3、test_femm_studies 2、test_kicad_integration 1`，与 `tests/test_*.py` 源码中 82 个 `def test_` 数量逐文件一致。日志以空行 + `--- STDERR ---` 开头（无 STDOUT 段，unittest 默认输出到 stderr）。**本审计未重跑测试**；只确认已保存日志与验证 JSON、源码计数自洽。

### 2.2 SQLite 与 L2 证据链

**命令**：`python -B ...\schema.py`、`db_snap.py`、`db_extra.py`（快照 DB，`mode=ro&immutable=1`）。

- 完整性/约束：`PRAGMA integrity_check` → `['ok']`；`PRAGMA quick_check` → `['ok']`；`PRAGMA foreign_key_check` → `[]`；`PRAGMA user_version=1`；表 `samples/runs/models/active_rounds` 行数 `82/82/3/2`；`samples.run_id → runs.run_id` 外键存在；孤儿样本 0、孤儿运行 0、重复 `sample_id`/`run_id` 0。（注：单独连接默认 `PRAGMA foreign_keys=0`，但 `foreign_key_check` 为空，数据本身无违反。）
- **tier/split 计数**（与报告及 `data_factory_summary.json` 一致）：

| tier | split | 数量 | target | 状态 |
|---|---|---:|---|---|
| L1_DOWELL | UNASSIGNED | 24 | `f_r_total` | 24 PASSED / converged=1；target 1.000070–9.908307 |
| L2_FEMM_2D | FIT | 28 | `geometry_factor_total` | PASSED |
| L2_FEMM_2D | VAL | 4 | 同上 | PASSED |
| L2_FEMM_2D | TEST | 4 | 同上 | PASSED |
| L2_FEMM_2D | VERIFY | 5 | 同上 | PASSED |
| L2_FEMM_2D | VERIFY2 | 5 | 同上 | PASSED |
| L2_FEMM_2D | LAYOUT_SCAN | 12 | 同上 | PASSED |

- L2 run：`solver=FEMM_CURRENT_FLOW`、`solver_version=FEMM 4.2 22Oct2023 / pyfemm 0.1.4`、`physics=DC conduction (f=0 Hz)…`，58/58 `status=PASSED, converged=1`；创建时间范围 `2026-12-27T17:36:47Z`–`17:38:33Z`；分组为 `r1_rect/r2_rect/r2_staggered/r3_rect`（FIT+VAL）与 `r3_staggered`（TEST 4 + VERIFY 5 + VERIFY2 5）、`layout20_*`（4 组×3）。
- **KCL**：58 条 `kcl_via_residual_rel` 最大 **`8.260059303211165e-14`**（`sample-init-r1_rect-1-kg`），最小 `4.440892098500626e-16`（layout r4c5-rect-p1.4）；全部满足 `|sum(I_via)−I_total|/I_total < 1e-9`。与报告"最大 8.26e-14"一致。
- **target vs 逐条 FEMM JSON**：对 58 个运行逐个读取 `artifact_dir/<name>.json`，`metrics.geometry_factor_total` 与数据库 `samples.target_value` **逐条严格相等（差值为 0，0 条不匹配）**；values 范围与 summary 一致。
- **原始输入/解 SHA-256**：从每个 L2 run 的 `settings_json.artifacts` 取 `femm_input_sha256`/`femm_solution_sha256`，与对应 `.fec`/`.anc` 文件实测 SHA-256 及 JSON 内 `artifacts` 字段比对，**58/58 全部一致，0 不匹配**；58 条 `fec/anc` 哈希各有 57 个唯一值（唯一重复见下）；`mesh_json` 与 JSON `mesh` 的 `reported_nodes/reported_elements/mesh_size_mm/arc_max_deg` 0 不匹配；`params_json` 11 个几何/温度字段与 JSON `coupon` 换算 0 不匹配；由 `params_json` 重算 8 维特征与 `features_json` 0 不匹配；每条 `via_currents_a` 长度 = `n_vias`。
- **跨 split 物理重复（FAILED）**：按 `n_rows,n_cols,pattern,family,pitch_x_mm,pitch_y_mm,finished_diameter_mm,plating_um,barrel_length_mm,inlet_length_mm,pad_width_mm,copper_thickness_um,edge_margin_mm,temp_c` 做键，全库仅 1 组重复（跨 split 1 对）：

| 项 | VERIFY | VERIFY2 |
|---|---|---|
| 样本 | `sample-verify-r3_staggered-5-kg` | `sample-verify2-r3_staggered-2-kg` |
| run | `femm-verify-r3_staggered-5` | `femm-verify2-r3_staggered-2` |
| 参数 | 3×2 staggered，n=6，px=1.2，py=1.0，d=0.30 mm，plating 25 µm，barrel 1.6 mm，inlet 3 mm，pad 4 mm，copper 35 µm，edge 1.2 mm，temp 20 °C | **完全相同** |
| target | `1.346458300802767` | `1.346458300802767`（逐位相同） |
| `.fec` SHA-256 | `bdf4de1fab362ed4…` | `bdf4de1fab362ed4…`（相同） |
| `.anc` SHA-256 | `65dc95d484dbdcbf…` | `65dc95d484dbdcbf…`（相同） |
| 特征向量/孔电流 | 8 维特征相同；`via_currents_a` 相同（maxdiff=0） | 同左 |

  两文件仅 `coupon_id`/路径不同，求解指标（KCL `4.5297e-14`、sharing factor `1.9496486525`、p_sheet `3.887808e-4`）完全相同。**该点已在 v002 的 VERIFY 冻结评估中出现，VERIFY2 并非 5 个独立未触碰点，实际只有 4 个独立设计。** 其他 split 之间（FIT/VAL/TEST 与 VERIFY/VERIFY2）无重复；`TEST`（r3c2/c3/c4 px1.2,py1.2 与 r3c3 px1.0,py1.2）与 `VERIFY2` 参数不重叠。`r3_staggered` 族同时承载 TEST/VERIFY/VERIFY2（报告已披露同族不同点）。

### 2.3 模型状态与指标复算

**命令**：`python -B ...\model_eval.py`（`sys.path` 指向快照 `src`，加载各版本 `model.joblib` 与快照 DB，`predict_with_std` + `regression_metrics` + `applicability_domain`）。

| 版本 | 类型 | DB 状态 | 训练 ID 数（含 4 个 VAL ID） | 复算 TEST (n=4) | 复算 VERIFY (n=5) | 复算 VERIFY2 (n=5) | 与报告/评估文件 |
|---|---|---|---|---:|---|---|---|
| v001 | bootstrap_ridge_poly2 | CANDIDATE | 16（12 FIT+4 VAL） | R²=-0.345841, MAPE=6.272171%, max rel=14.125066%，域内 4/4 | 无评估文件（域内 0/5, z 2.31/4.0） | — | 一致（报告 R²=-0.3458, MAPE=6.27%） |
| v002 | gpr | CANDIDATE | 22（12 FIT+6 AL+4 VAL） | R²=0.998343, MAPE=0.258857%, max rel=0.316859%，域内 4/4 | R²=0.995198, MAPE=0.490321%, max rel=0.733035%，**域内 0/5** | R²=0.995161, MAPE=0.419097%, max rel=0.733035%，域内 1/5 | 一致；门禁 FAIL（report 行 116、255） |
| v003 | gpr | RELEASED_RESEARCH | 32（28 FIT+4 VAL） | **R²=0.9985643880, MAPE=0.2276326%, max rel=0.3660407%**，域内 4/4 | R²=0.995885, MAPE=0.401751%, max rel=0.865549%，域内 5/5 | **R²=0.9940659654, MAPE=0.4492432%, max rel=0.6958849%**，域内 5/5 | 与 `evaluation.json`/`evaluation_verify2.json` 及报告行 117 完全一致 |

- v003 在 **去除重复点后的 VERIFY2**（剔除 `sample-verify2-r3_staggered-2-kg`，n=4）：**R²=0.9928973195，MAPE=0.470937%，max rel=0.6958849%，MAE=0.00686622，max abs=0.01050109，bias=-0.00563276，域内 4/4**。剔除重复点后的 VERIFY（剔除 `sample-verify-r3_staggered-5-kg`，n=4）：R²=0.9940188402，MAPE=0.411571%，max rel=0.865549%。两者仍满足 `acceptance_gate` 阈值（n≥3、R²≥0.75、MAPE≤5%、max rel≤10%）与 100% 域覆盖（`fitting.py:239-250, 316-379`），因此**去重不改变数值门禁结果，但"未触碰 VERIFY2（5 点）"的发布前提与验证 JSON 第 165 行"disjoint"表述只对 TEST↔VERIFY2 成立，对 VERIFY↔VERIFY2 不成立**。
- 训练样本 ID 重叠检查：v001/v002/v003 的 `training_sample_ids` 与 TEST、VERIFY、VERIFY2、LAYOUT_SCAN 的样本 ID 交集均为空集（`[]`）；每个版本 4 个 `validation_sample_ids` 均包含在 `training_sample_ids` 中（最终重拟合使用 16/22/32 行）。训练组均不含 `r3_staggered`。元数据 feature_min/max/std 与用训练 ID 重算值一致（差 <1e-9）。
- 各版本 `model.joblib` 预测与 `evaluation*.json` 中 `predictions` 逐点一致（TEST 4 点、VERIFY 5 点、VERIFY2 5 点均在 1e-10 内）；`models` 表、`model_versions.json`、`V0_1_validation.json` 的状态三者一致。v003 metadata 的 `status_scope` 仍为 `RESEARCH_CORRECTION_ONLY…`，释放状态存于 DB。

### 2.4 适用域漏洞（实测）

**命令**：`python -B ...\applicability_test.py`、`applicability_test2.py`（直接 import 快照 `planarmag.experiments.features.feature_vector` 与 `planarmag.experiments.models.applicability_domain`；`X_train` 由 v003 的 32 个训练 ID 的 DB `params_json` 重建）。

- HEAD 的 `applicability_domain`（快照 `src/planarmag/experiments/models.py:196-240`）只接收 8 维特征；`feature_vector` 仅读取 `n_vias/pitch_x_mm/pitch_y_mm/finished_diameter_mm/pattern/n_rows/inlet_length_mm/pad_width_mm`（`features.py:53-73`）。v003 `applicability_domain` 元数据只有 `feature_min/feature_max/feature_mean/feature_std/outside_z_limit` 五个键，**没有 plating/barrel/copper/temp 的原始参数域**。
- v003 训练域：`d_over_px∈[0.2142857143, 0.3]`、`d_over_py∈[0.25, 0.3]`、`px_over_py∈[0.8333333333, 1.2]`、`inlet_over_width` 恒为 0.75（有效尺度下限 `0.0375`，`feature_scale_effective`），其余 4 维同前。
- **基点 A：`sample-test-r3_staggered-1-kg`（v003 判定 in_domain=True，z=0，预测 1.3347504792）**，仅改被折叠的原始参数、保持 8 维特征不变：

| 变更（其余参数同基点 A） | 8 维特征逐位相同 | `outside_z` | `in_domain` | v003 预测 | Δpred |
|---|---|---:|---|---:|---:|
| `plating_um` 25→100 | True | 0.0 | **True** | 1.3347504792 | 0.0 |
| `plating_um` 25→5 / →1 / →1000 | True | 0.0 | **True** | 1.3347504792 | 0.0 |
| `barrel_length_mm` 1.6→0.4 / →6.4 / →100 | True | 0.0 | **True** | 1.3347504792 | 0.0 |
| `copper_thickness_um` 35→10 / →70 / →500 | True | 0.0 | **True** | 1.3347504792 | 0.0 |
| 三者同时改（100 µm, 6.4 mm, 70 µm） | True | 0.0 | **True** | 1.3347504792 | 0.0 |
| 三者极端（1000 µm, 100 mm, 500 µm） | True | 0.0 | **True** | 1.3347504792 | 0.0 |
| 对照：`finished_diameter_mm` 0.30→0.50 | False | 13.7230 | False | 1.3612568816 | +5.38e-2 |
| 对照（基点 `sample-verify2-r3_staggered-1`）：`pitch_x_mm` 1.0→1.6 | False | 2.9411 | False | 1.3990278744 | +9.15e-2 |

- 基点 B：`sample-verify2-r3_staggered-1-kg`（v003 判定 in_domain=True，z=0，预测 1.3075043939）；改 plating 25→100/5/1/1000、barrel 1.6→0.4/6.4/100、copper 35→10/70/500、三者同改（100, 6.4, 70）与（1, 0.1, 5），以及 `temp_c` 20→120：**全部 `feat_identical=True, outside_z=0.0, in_domain=True, outside=[]，预测恒为 1.3075043939`（Δpred=0）**。
- v001/v002 在基点 A 上同样 in_domain=True（各自预测 1.5177293519 / 1.3340964211），上述 plating/barrel/copper 变更同样 `outside_z=0.0, in_domain=True`、预测不变（`applicability_test2.py` 输出）。在基点 B 上 v001/v002 因 `d_over_py=0.3` 本就出域（z=4.0），与其原始参数无关。
- **结论**：报告行 121 "模型**不覆盖**这些参数的缩放或改变"与行 123 "超域（按 8 维特征范围及恒定特征有效尺度判断）不得用于设计决策"仅靠文档声明；代码与冻结模型实际对 plating/barrel/copper/temp 的任意取值均返回 in-domain，且给出与标称设计完全相同的预测。这是一个可复现的适用域漏洞（**observation**）。

### 2.5 网格收敛研究

**命令**：`python -B ...\mesh.py`（读取快照 `artifacts/data_factory/femm_mesh_convergence/` 的 summary 与 4 个原始 JSON）。

| 档位 tag | mesh_size_mm | arc_max_deg | reported_nodes | reported_elements | K_geom,total | K_geom,sheet | sharing_factor | KCL 残差 | 与上一档 ΔK_total |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mesh400um | 0.40 | 12 | 4449 | 8678 | 1.39667558 | 1.01386493 | 2.574480 | 6.66e-16 | — |
| mesh250um | 0.25 | 12 | 4436 | 8658 | 1.39679811 | 1.01383114 | 2.575083 | 1.60e-14 | +8.772e-5 (+0.0088%) |
| mesh150um | 0.15 | 12 | 4426 | 8636 | 1.39679949 | 1.01380948 | 2.575155 | 1.15e-14 | +9.874e-7 (+0.0001%) |
| mesh100um | 0.10 | 12 | 4468 | 8713 | 1.39676858 | 1.01385130 | 2.574901 | 3.11e-14 | −2.213e-5 (−0.0022%) |

- summary：`status=PASSED, mesh_converged=True, tolerance=0.02`，`relative_change_two_finest.geometry_factor_total=2.2125418574658308e-05`（0.0022%），与报告行 72 数字一致。
- **FAILED 点（observation）**：网格尺寸缩小 4 倍，节点数 `4449→4436→4426→4468` **非单调**，最细相对最粗仅 `+0.43%`（1.0042706×）；单元数 `8678→8658→8636→8713`，最细/最粗 `+0.40%`（1.0040332×）；四个档位 `arc_max_deg` 全部固定为 12°（summary 与各 JSON `coupon/settings` 均如此），HEAD 适配器只在 `run_mesh_convergence` 中替换 `mesh_size_m`（快照 `adapter.py:498-501`），`ci_setblockprop(..., coupon.mesh_size_m*1e3, 0)`/`ci_setsegmentprop` 本意是设网格尺寸（`adapter.py:287,295,305`）。节点数未随网格尺寸单调增加，说明这些运行**没有展示有效的网格细化**；`mesh_converged=True` 仅因两最细档（0.15 vs 0.10 mm）K_geom 差值 ≤2%，不能等同于离散收敛，更不能说明几何模型被真正加密。
- **inference**：可能原因是 FEMM 网格主要由固定的 12° 弧段离散/几何边主导（或该 mesh size 字段未按预期生效），在未重跑 FEMM 并检查网格前无法确认。
- **unknown**：具体根因（FEMM 4.2 网格器行为 / pyfemm 参数传递 / 网格尺寸大于局部几何特征等）。
- 测试 `tests/test_femm_studies.py:17-31` 只断言 `mesh_converged`、`status`、等级数 ≥3、`mesh_nodes>100`、两最细 K 变化 < tolerance，**不检查节点数单调增加**，因此 82 tests 全绿不能覆盖该问题。

### 2.6 KiCad DRC 原始 JSON

**命令**：`python -B ...\kicad.py`（读取快照 `artifacts/capability/kicad_via_coupon_drc.json`；未运行 KiCad）。

- 文件：`$schema=https://schemas.kicad.org/drc.v1.json`，`kicad_version=10.0.3`，`date=2026-12-28T01:36:43`（本地），`source=kicad_via_coupon.kicad_pcb`，`coordinate_units=mm`，`included_severities=['error','warning']`。
- **`violations` 25 条**：按类型/严重级别：

| type | severity | 数量 | 说明 |
|---|---|---:|---|
| `via_dangling` | warning | 20 | "Via is not connected or connected on only one layer" |
| `copper_edge_clearance` | **error** | 1 | 板边间距约束 0.5 mm，实际 0.0000 mm（走线 `[VIA_GROUP]` F.Cu 压 Edge.Cuts） |
| `track_dangling` | warning | 1 | "Track has unconnected end" |
| `silk_edge_clearance` | warning | 1 | 丝印被板边裁剪 |
| `text_thickness` | warning | 1 | 线宽 0.0625 < 最小 0.08 mm |
| `text_height` | warning | 1 | 字高 0.5 < 最小 0.8 mm |
| 合计 | 24 warning + 1 error | **25** | |

- **`unconnected_items` 18 条**：全部 `type=unconnected_items, severity=error`，描述均为 "Missing connection between items"，每项含 2 个 `过孔 [VIA_GROUP] (F.Cu - B.Cu)`（过孔阵列间未连线）。
- `schematic_parity=[]`（0 条）；`ignored_checks` 5 项（`missing_courtyard`、`track_not_centered_on_via`、`tuning_profile_track_geometries`、`footprint_filters_mismatch`、`footprint_type_mismatch`）。
- `capability_report.json` 中 `kicad.drc.drc_clean=False`、`drc_note` 说明 25 violations / 18 unconnected。**结论**：`drc_clean=False` 与报告行 18/165 的"25 违规/18 未连接"计数一致；但报告未说明 `violations` 中仅 1 条为 error、其余 24 条为 warning，而另有 18 条 unconnected（全部 error）——严重级别构成应明示；该研究板不具备制造/发布条件（NOT_RELEASED）。

### 2.7 N=20 布局扫描独立计算

**命令**：`python -B ...\layout_audit.py`（逐个读取 `artifacts/data_factory/femm_layout_n20/layout20-*/layout20-*.json` 的 `via_currents_a`、`coupon`、`metrics`，与 `n20_layout_scan_summary.json` 对照）。

- 每个 coupon 相同：`d_finished=0.30 mm`、`t_plating=25 µm`、`L_barrel=1.6 mm`、`rho=1.724e-8 Ω·m`、`temp_c=20`、`total_current_a=1.0 A`。独立计算：`A = π·t·(d+t) = 2.552544031041707e-8 m²`；**`R_single = rho·L/A = 1.080647372368453e-3 Ω`（1.080647 mΩ）**；理想均流 N=20、66.64 A 时 `P_ideal = R·66.64²/20 = 0.239952 W`（与基准 0.23995178 W 一致，低于 0.25 W）。
- 对每个布局：`S = N·ΣI_k²/(ΣI_k)²`，按总电流 66.64 A 缩放（`scale=66.64/ΣI_k`，各布局 `ΣI_k=1.000000`），`P_barrel = R_single·ΣI_k²·scale²`：

| 布局 coupon_id | N | ΣI_k² | S（独立，=summary） | P_barrel@66.64A (W) | ≤0.25 W | max/mean |
|---|---:|---:|---:|---:|---|---:|
| layout20-r4c5-rect-p1.0 | 20 | 0.1821673 | 3.64335 | 0.874227 | 否 | 4.86 |
| layout20-r4c5-rect-p1.2 | 20 | 0.1949503 | 3.89901 | 0.935573 | 否 | 4.88 |
| layout20-r4c5-rect-p1.4 | 20 | 0.2045809 | 4.09162 | 0.981791 | 否 | 4.81 |
| layout20-r4c5-staggered-p1.0 | 20 | 0.2000471 | 4.00094 | 0.960033 | 否 | 5.86 |
| layout20-r4c5-staggered-p1.2 | 20 | 0.2147686 | 4.29537 | 1.030682 | 否 | 5.95 |
| layout20-r4c5-staggered-p1.4 | 20 | 0.2263400 | 4.52680 | 1.086214 | 否 | 6.06 |
| **layout20-r5c4-rect-p1.0** | 20 | 0.1652623 | **3.30525（最小）** | **0.793100（最小）** | 否 | 4.20 |
| layout20-r5c4-rect-p1.2 | 20 | 0.1735394 | 3.47079 | 0.832822 | 否 | 3.96 |
| layout20-r5c4-rect-p1.4 | 20 | 0.1770041 | 3.54008 | 0.849449 | 否 | 3.97 |
| layout20-r5c4-staggered-p1.0 | 20 | 0.1896019 | 3.79204 | 0.909906 | 否 | 5.00 |
| layout20-r5c4-staggered-p1.2 | 20 | 0.1962233 | 3.92447 | 0.941683 | 否 | 4.91 |
| layout20-r5c4-staggered-p1.4 | 20 | 0.1949109 | 3.89822 | 0.935384 | 否 | 5.49 |

- **min/max**：S 最小 `3.305246`（`r5c4-rect-p1.0`）、最大 `4.526799`（`r4c5-staggered-p1.4`）；孔壁损耗最小 **`0.793100 W`**、最大 **`1.086214 W`**。**满足 ≤0.25 W 的布局数量：0/12**（最小者仍超预算 `+0.543100 W`，约 3.17×；10/12 的孔壁损耗已 ≤1.0 W 但均大于 0.25 W）。若计入极板扩展损耗（`geometry_factor_sheet·R_sheet_ideal·66.64²`），单组总损耗为 **1.8278–2.2151 W**（最优 `r5c4-rect-p1.0` 1.8278 W，最差 `r4c5-staggered-p1.4` 2.2151 W）。
- 12/12 `status=PASSED`，KCL 残差 `4.44e-16`–`4.17e-14`，`ΣI_k` 与 `I_total` 守恒；独立 S 与 summary `sharing_factor` 最大绝对差 = 0；`via_currents_a` 与 `metrics.via_current_*` 自洽（如最优布局 `via_current_max_over_mean=4.20`、`via_current_min_over_mean=0.002296`，有一个过孔几乎不分流）。
- **模型近似说明**：以上是 FEMM **2-D DC 0 Hz 电流场 + 解析孔壁电阻**，孔壁被视为理想固定 0 V 电极（每个孔单独固定 0 V；`limitations`: "Ideal fixed 0 V via electrodes; external interconnect impedance is not included."），孔壁电流密度按均匀轴向分布处理；不含外部互联/平面回流网络阻抗、AC 趋肤/邻近效应、温升或 pad/antiprot 制造规则。66.64 A 是孔组 RMS 教学假设，不是整机直流输出电流。**在该近似下，N=20 基准的 0.25 W 预算在全部真实布局中不成立**；报告第 3 节 N=20 表只列 K_geom/S/总有效 R，未披露这一点。

### 2.8 其他发现（observation / inference / unknown）

| ID | 类型 | 发现与证据 | 判定 |
|---|---|---|---|
| F1 | observation | 快照 `src/planarmag/reporting/factory_figures.py:112` 图题：`"...v001 failed the original TEST gate; adding these real FEMM points enabled v002 GPR to pass TEST + untouched VERIFY"`；该图 `active_learning_round.png` 被报告行 129 嵌入。事实：v002 TEST 数值通过（R²=0.9983）但 VERIFY 域覆盖 0/5、VERIFY2 域覆盖 1/5，门禁 FAIL、状态 CANDIDATE；报告正文行 116 与验证 JSON 均如此写，与图题直接矛盾。 | **FAILED（不实图题）** |
| F2 | observation | `factory_figures.py:23,45` 把 VERIFY2 的评估数据在 legend/标签中写作 `"VERIFY (untouched, after freeze)"`/`"VERIFY"`（`build_report.py` 调用 `plot_model_parity(v3_test, v3_verify2, ...)`），且把与 VERIFY-5 重复的 VERIFY2-2 当作独立点绘制；图题 "held-out geometry family r3_staggered"。 | **FAILED（图例与独立性误导）** |
| F3 | observation / inference | `scripts/build_report.py:326-347` 的 20 条验收 check 中 19 条 `status` 为字面量，`overall_status`（:353）与清单验证结论（:423）也不是由独立断言计算；仅 V01-17 引用 `test_summary.ok`。**inference**：验证 JSON 的"VERIFIED"是脚本自证，不是对数据的重新判定；即使证据过期/失效，只要文件哈希自洽，`build_report.py` 仍会写出相同 VERIFIED 条目。 | **FAILED（验证自证）** |
| F4 | observation / inference | `scripts/run_simulation_factory.py:69-87`：`--fresh` 直接 `unlink()` 数据库，`shutil.rmtree()` 删除 `femm_initial/active/verify/domain_expansion/verify2/mesh_convergence/layout_n20`、`dowell_l1`、summary 与 `artifacts/models/<MODEL_ID>` 全部历史版本；无备份、无归档、无确认。AGENTS 标准命令还默认推荐 `--fresh`。**inference**：重跑即丢失既有模型版本、主动学习批次与原始求解历史，违背"Keep prior versions"；是否已有外部备份：unknown。 | **FAILED（数据保全风险）** |
| F5 | observation / inference | 清单覆盖 45/289 个受控证据；174 个 L2 原始文件、KiCad DRC JSON、3 个 `model.joblib`、`v002/evaluation_verify2.json`、`artifact_manifest.json` 均不在内；6 个条目哈希依赖 CRLF。**inference**：`checked=48, VERIFIED` 不能代表完整交付物完整性，且换行变化可使校验结果漂移。 | **FAILED（清单不完整/换行敏感）** |
| F6 | observation | 报告行 113/120、`build_report.py:248,255`、`V0_1_validation.json:165`、`evaluation_verify2.json` 的 `note` 均宣称 VERIFY2 "未触碰/untouched" 或与 VERIFY 独立；实际 1/5 点（VERIFY2-2 = VERIFY-5，`.fec/.anc` 哈希相同）已在前序 VERIFY 批出现。 | **FAILED（不实陈述）** |
| F7 | observation | 报告行 121 称模型"不覆盖"plating/barrel/copper 改变，行 164 又称"适用域只含固定的 d/plating/L/inlet/pad/copper-thickness 几何"（实际上 d 经 `d_over_px/d_over_py`、inlet/pad 经 `inlet_over_width` 在 8 维特征内；plating/L/copper/temp 完全不在任何域检查内）；行 123 的"超域只能回退仿真"对上述参数不触发。§2.4 实测返回 in-domain。 | **FAILED（文档与实现矛盾）** |
| F8 | observation | 报告行 53-66 与 summary 未披露 N=20 布局在 66.64 A 下 0/12 满足 0.25 W 预算（孔壁最小 0.793 W，总损耗 1.83–2.22 W）；报告行 39-40 仍以理想均流 0.239952 W 作为基准结论。 | **FAILED（关键风险漏报）** |
| F9 | observation | 各模型 `artifact_manifest.json` 仅列 `model.joblib/metadata.json/evaluation.json` 3 个文件，遗漏同目录 `evaluation_verify.json`、`evaluation_verify2.json`（v002/v003）等；v003 元数据 `status_scope` 未随 DB `RELEASED_RESEARCH` 更新。 | 轻微不一致 |
| F10 | observation / unknown | `tests/test_femm_studies.py:17-31` 只检查 `mesh_converged` 标志与两最细档变化；`tests/test_data_factory.py:97-128` 只检查训练 ID 与 VERIFY2 ID 不交、`all_in_domain`，不检查跨 split 物理设计唯一性或 plating/barrel/copper 原始参数；`tests/test_femm_integration.py` 同类。**unknown**：是否还有其他未被 82 个测试覆盖的缺陷，本审计只做上述定点核查。 | 测试覆盖不足 |
| F11 | observation | 报告行 6 与多处称"未触碰 VERIFY2"；同时验证 JSON 列表第 6 条自己承认 "TEST and VERIFY2 share family..."，但未披露 VERIFY↔VERIFY2 重复。 | 与 F6 同源 |

**已复核为真实的报告数值（供对照，不逐一重复）**：基准参考点（面积 `0.0255254403 mm²`、单孔 `1.080647 mΩ`、最少 20 孔/损耗 `0.23995178 W`、N=20 所需成品孔径 `0.28693732 mm`）；L0 优化候选 81、可行 73、Pareto 10 且全为 0.50 mm/25 µm，选中 `d500um-t25um-N21-r3c7`（损耗 `0.141468 W`、占位 `27.88 mm²`）；Dowell 400 kHz/70 µm `block_PPPPSSSS F_R=1.350797`、`interleaved_PSPSPSPS F_R=1.017770`；DB 82 样本/82 运行、58 L2、最大 KCL `8.26e-14`；v003 TEST/VERIFY2 指标与域覆盖 1.0（但域定义见 §2.4）；N=20 最优 `K_geom=1.462809`、相对最差 `1.772686` 降低 17.48%、`via_current_max_over_mean=4.2014`；KiCad 25/18 计数。

---

## 3. 对 V0.1.2 的建议

### P0（发布结论/门禁正确性，必须先修）

1. **重做 VERIFY2 独立性并重新过门禁**
   - 将 `verify2-r3_staggered-2`（r3c2, px=1.2, py=1.0）与 `verify-r3_staggered-5` 判为同一物理设计（参数/`.fec`/`.anc` 哈希全同）；从 VERIFY2 剔除或替换为一个真正未出现的新设计（最好补足 5 个独立点，且改写 `verification2_designs()` 生成逻辑）。
   - 在 `SimulationStore` 写入/加载与流水线中增加按 `physical_design_key`（所有原始几何/材料参数 + pattern）及 `.fec`/`.anc` SHA-256 的跨 split 唯一性检查；训练/验证/测试/VERIFY/VERIFY2/LAYOUT_SCAN 任两 split 间出现同物理设计即失败（LAYOUT_SCAN 是不同 pad/inlet 也应明确标注可比性）。
   - 重新对 v003（或新版本）做去重/新点冻结评估；把"VERIFY2 5 个独立未触碰点"从报告、图题、验证 JSON 中删除。按当前门禁阈值，去重后 4 点数值仍过线，但这是门禁政策的重新裁定，不能沿用旧 5 点原文。若策略规定发布必须基于 5 个未触碰独立点，应先把 v003 降级/回滚，待新点完成后再升。

2. **补上原始物理参数适用域（修补 §2.4 漏洞）**
   - 在模型 metadata 中持久化 `raw_param_domain`（至少含 `finished_diameter_mm, plating_um, barrel_length_mm, copper_thickness_um, inlet_length_mm, pad_width_mm, edge_margin_mm, pitch_x_mm, pitch_y_mm, n_rows, n_cols, pattern, temp_c`），并在 `applicability_domain`/`evaluate_frozen_model`/主动学习筛选/在线预测入口中做 conjunction（8 维特征域 AND 原始参数域）；对训练中恒定的原始参数（如 plating=25、barrel=1.6、copper=35、temp=20、pad=6.5 等）任何超出容差的查询必须 `in_domain=False` 并给出回退真实仿真的原因。
   - 把该域检查写进发布门禁（TEST 与 VERIFY2 覆盖率按联合域计算）；新增回归测试：在 in-domain 基点上改 plating 25→100、barrel 1.6→6.4、copper 35→70（以及温度）必须 out-of-domain，且预测不应用于设计决策。
   - 在 8 维特征之外评估是否需要把 plating/barrel/copper 纳入特征或限定模型输入 schema，避免"特征折叠后静默外推"。

3. **真正可核查的网格收敛**
   - 重新设计细化：同时变化并可验证 `mesh_size` 与 `arc_max_deg`（或多级弧段角），确保每档报告节点/单元数**单调严格增加**（例如最细/最粗 ≥1.25×，作为写入 summary 的硬条件）；若 FEMM 网格器不响应块 mesh size，应改用可观测的局部细化控制或记录网格尺寸未生效并判 `mesh_converged=False/UNKNOWN`。
   - 在 `run_mesh_convergence` 中把节点/单元单调性与增长倍数设为 `mesh_converged` 的必要条件；`test_femm_studies.py` 增加节点单调性与增长断言；把旧 `femm_mesh_convergence/` 明确重标为"非单调、不足以证明收敛"或由新实验替换。
   - 所有新结果需按 d857ec9 的同一标准入 manifest 与 run 表（当前工作树里进行中的 `femm_mesh_convergence_refined/` 尚未提交、未入清单，不属于 V0.1.1 证据）。

4. **N=20 布局损耗预算披露与重评**
   - 在报告 N=20 小节与 summary 中增加 66.64 A 下独立计算的孔壁损耗列（以及总损耗），明确 0/12 ≤0.25 W、最小 0.7931 W（`r5c4-rect-p1.0`）、最大 1.0862 W，并说明固定 0 V 电极/均匀孔壁电流近似及未含外部互联阻抗。
   - 结论上不要把"理想均流 N=20=0.239952 W"与"真实布局满足 0.25 W"混同；要么在报告明确标注该基准仅理想均流、实际布局不达标，要么把 N 增大/改变几何（或重新协商教学预算）后重新扫描并给出通过数量。

### P1（证据完整性与诚实表述）

5. **拆掉硬编码验证状态**：`build_report.py:326-347` 改为由可执行断言/读取证据计算每条 `status`（例如从 DB 重算计数/KCL/哈希/域覆盖/去重/网格单调性/测试结果，任一失败即 FAILED 或 UNVERIFIED）；`overall_status`、`verified_at` 应由这些结果聚合生成；清单校验应覆盖所有交付证据而不只是白名单，或明确改名 `KEY_FILES_MANIFEST` 并在报告中写明覆盖 45/289。
6. **修正图题与图例**：`factory_figures.py:112` 改为"v001 failed TEST; active-learning points raised v002 TEST R² to 0.9983, but v002 failed the strict VERIFY domain-coverage gate (0/5 in-domain) and stayed CANDIDATE"之类的事实描述；`plot_model_parity` 对 `v3_verify2` 明确标 `"VERIFY2"`，不再使用 `"VERIFY (untouched…)"`，并在图注/标注中说明 5 个 VERIFY2 点中 1 个与 VERIFY-5 重复（若保留旧数据）。
7. **保护历史数据**：`run_simulation_factory.py --fresh` 改为默认拒绝覆盖或先做带时间戳的归档/备份（DB + 全部 model 版本 + artifacts 原始文件），仅在显式 `--force` 且归档成功后删除；保留 v001/v002/v003 各版本与 active_rounds；必要时增加 DB schema 版本迁移而非删库重建。
8. **清单与可复现性**：把 58 个 L2 运行的 `.fec/.anc/.json`、KiCad DRC JSON、`model.joblib`、`evaluation_verify*.json`、`artifact_manifest.json`、网格/探针原始产物纳入清单（或生成全量 manifest + 重点子集）；对文本文件按规范化字节（如 LF）或 Git blob 计算哈希，避免跨平台换行假不匹配；每个模型 `artifact_manifest.json` 补全同目录评估文件。
9. **报告文字勘误**：行 121/123/164 统一为实际实现（"8 维特征域已覆盖 d/pitch/rows/n_vias/inlet/pad 比值；plating/barrel/copper/temp 未纳入域检查，模型预测不随其变化，属已知识别外推，必须回退真实仿真"，并在 V0.1.2 修复后更新）；KiCad 处补充 `24 warning + 1 error` 及 `18 unconnected (error)` 的严重级别构成；把 VERIFY2 重复点风险写入 §9 未验证/限制；保留 `NOT_RELEASED`。

### P2（流程与回归）

10. 把 §2.3–§2.7 的独立核对固化为离线回归测试（不调用 FEMM）：跨 split 物理设计/`.fec` 哈希唯一性、原始参数域拒绝、v003 TEST/VERIFY2/去重指标、网格节点单调性、N=20 损耗预算计数、图题/报告关键字与验证状态非硬编码。修完后按顺序重新生成 `test_log.txt`、`V0_1_validation.*`、`DELIVERY_MANIFEST.json` 并重跑 `run_all_checks.py`，在干净提交上审计新版本号（如 V0.1.2 / 新 target_id），不要在原 `PM-DOS-V0.1.1-OPTIMIZATION` 记录上原地覆盖。
11. **版本/工作区隔离**：V0.1.2 工作请在新分支或 worktree 进行；本次审计已观察到 `d857ec9` 工作区被并发改写（含 DB 与产物），后续任何报告/清单必须声明所基于的 commit 与生成时工作树状态（建议记录 `git status --porcelain` 与 DB SHA-256 到验证 JSON）。

---

## 4. 审计范围外（UNVERIFIED）

- 未重跑 `python -m unittest discover -s tests -v`（测试含 FEMM/KiCad 调用与写产物副作用），故 82 tests 只按已保存日志核对，不代表当前工作树测试结果。
- 未运行 FEMM/pyfemm、KiCad CLI/DRC、MATLAB、PLECS、Maxwell/PyAEDT、Zotero、OpenAlex 查询；`capability_report.json` 中工具版本/探测结论、文献目录 104 条/10 条精读/14 条知识、Xie 2026 复现数值、`run_all_checks_console.txt` 的 PASS 过程均未独立验证。
- 未验证报告中与功率电子设计相关的任何外推结论；所有工程/硬件结论继续为 **UNVERIFIED / NOT_RELEASED**。
- 未评估 V0.1.2 草案（工作树中未提交的 `features.py/domain.py/adapter.py` 等改动）是否正确；本审计仅针对 `d857ec9` 已保存证据。

---

## 5. 复核轨迹（命令/文件索引）

- 快照：`git -C <repo> archive --format=tar HEAD -o D:\Temp\19863\opencode\v011audit\head.tar` + 解包到 `D:\Temp\19863\opencode\v011audit\head_snapshot`（09:46:58）。
- 元数据/哈希：`audit_meta.py`、`meta_snap.py`、`head_blob_check.py`、`manifest_cats.py`。
- 数据库：`schema.py`、`db_snap.py`、`db_extra.py`（对快照 DB 使用 `file:...?mode=ro&immutable=1`）。
- 模型/适用域：`model_eval.py`、`applicability_test.py`、`applicability_test2.py`、`applicability_test2.txt`。
- 网格/KiCad/布局/基准：`mesh.py`、`kicad.py`、`layout_audit.py`、`bench_check.py`。
- 关键源码行号（均指 `d857ec9` 快照）：`features.py:18-27,53-73`；`models.py:196-240`；`fitting.py:239-250,253-313,316-379`；`adapter.py:287,295,305,473-544`；`factory_figures.py:18-63,96-117`；`build_report.py:140,236-266,326-369,388-434`；`run_simulation_factory.py:59-88`；`test_femm_studies.py:17-45`；`test_data_factory.py:97-128`；`V0_1_RUN_REPORT.md:15,18,53-72,105,113-123,129,143,164`；`artifacts/validation/V0_1_validation.json:83-85,165`。
