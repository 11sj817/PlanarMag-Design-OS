# V0.1.5（0bcb794）进度与成熟度独立审查

- 审计对象：`PlanarMag-Design-OS` 当前 `HEAD` = `0bcb794aa9c67efc07ac934e473c1ff7af4bd470`（`main`，`origin/main` 指向同一提交；提交时间 2026-12-28 21:12:47 +0800，标题 `Fix Linux CI portability for V0.1.5 cross-platform hashes and floating-point checks`）。父提交链：`97cad74`（21:06:28，`PM-DOS V0.1.5: Maxwell via validation FAILED (3/4 cases), FEMM AC multi-study, cross-model/OOD checks, PLECS RPC timeout, literature/external data`）→ `8b717ac`（V0.1.4 末次提交）。
- 审计时间：2026-12-28 21:2x–21:3x（+08:00，UTC 13:2x–13:3x 区间）。
- 审计方式：**只读独立复核**。未修改任何已有代码/数据/文档，未运行任何求解器（FEMM/Maxwell/PLECS/KiCad），未重跑完整 unittest 或 `run_ci_checks.py`，未执行 `git commit/push`；Python 一律 `-B` + `PYTHONDONTWRITEBYTECODE=1`，SQLite 以 `mode=ro` 只读 URI 打开；唯一重跑的测试是 `tests.test_core_materials`（46 项，只读行为验证）。复核脚本与输出只留在仓库外 `D:\Temp\19863\opencode\v015_audit_*.py` / `v015_audit_*_out.txt`。仓库内唯一新增文件是本 Markdown。
- 证据标签：**observation** = 本轮实际读到的文件/命令输出；**inference** = 由观察推导；**unknown** = 本轮无法取得或未复核。
- 硬件/制造状态：**NOT_RELEASED**（本轮未发现任何相反证据；全部阶段均为研究/证据级）。

> **版本绑定提示（observation，重要）**：审计开始时（约 21:20 +08:00）`git status --porcelain=v1` 为 **0 行**，工作树干净。审计期间并行会话正在推进 **V0.1.6**，工作树持续变化：21:30:31 复核时 `git status` 为 **46 行** = **5 个已跟踪文件被修改**（`scripts/run_maxwell_via_validation.py`、`scripts/run_plecs_llc_sim.py`、`scripts/summarize_new_data.py`、`src/planarmag/analytical/__init__.py`、`tests/test_maxwell_via_validation_script.py`，`git diff --stat` 约 +3361/−56 行）＋ **41 个未跟踪条目**（如 `artifacts/data_factory/femm_ac_probe/{foil_1mhz,multilayer_mesh,two_foil_convergence}_v016.json`、`artifacts/maxwell_via3d_validation_v016/`、`src/planarmag/analytical/{llc,thermal,loss_budget}.py`、`src/planarmag/experiments/l4_measurements.py`、`docs/reviews/datasets_audit_v016.md` 等）；至本轮写作结束复核（约 21:40 +08:00）已增至 **59 行**（含并行新增的未跟踪文件与本审查新增的 `docs/reviews/v015_progress_audit.md`）。这些并行文件**全部不属于 `0bcb794`**、不在 628 文件清单内、未被本审查读取/运行或纳入任何结论。本报告全部结论绑定到 `0bcb794`（并用 `git show HEAD:<path>` 字节复核了被并行修改的 5 个文件在 `0bcb794` 的清单哈希一致，见 §3.2）；受控且未被并行改动的 623 个清单文件亦全部匹配。

---

## 1. 结论摘要

**总体判断：V0.1.5 在“AC 物理证据从单箔/单点扩展到双箔、多层、网格与空气盒＋跨模型定量对照，以及把失败诚实落盘”上明显前进；证据基础设施继续加固；但数据库、代理模型、系统级波形、热/绝缘/L4 与自动设计主干均未改变，新增物理证据全部停留在紧凑 JSON 研究 coupon 层。相对“完整自动平面变压器设计平台”主观约 25–30%（V0.1.4 为 22–27%，上调约 2–3 个百分点）。**

| 审计维度 | 结论 | 关键观察（除标注外均为 observation） |
|---|---|---|
| Git/版本 | **VERIFIED** | `HEAD=0bcb794`，`origin/main` 指向同一提交，`git reflog origin/main` 最新为 `update by push`；`pyproject.toml`=0.1.5、`src/planarmag/__init__.py`=0.1.5（与 `V0_1_validation.json.version_info.consistent=true` 一致）；审计起点工作树 0 行，审计中并行 V0.1.6 改动见版本绑定提示 |
| 交付清单/哈希自校验 | **VERIFIED（0bcb794 快照）** | `artifacts/DELIVERY_MANIFEST.json`（2026-12-28T13:12:41Z）**628** 条；对 `0bcb794` 独立复核 **628/628** 匹配（623 个未改动工作树文件 + 5 个被并行修改文件的 `git show HEAD:` 字节均与清单 SHA-256/字节数一致），0 缺失 0 不匹配；1059 个受控文件 = 628 清单 + 428 `artifacts/archive/**` + 3 个排除文件（manifest 自身、`delivery_manifest_verification.json`、`independent_audit.json`），无漏项。**当前工作树因并行 V0.1.6 仅 623/628 匹配**，不属于 `0bcb794` |
| 独立交付审计 | **VERIFIED** | `artifacts/validation/independent_audit.json`（13:12:43Z）：`overall_status=VERIFIED`，**6/6** 必需项 VERIFIED（`db_integrity`、`cross_split_duplicates`、`femm_l2_recompute`、`model_release_evaluation`、`delivery_manifest`、`kicad_drc_consistency`），`problem_count=0` |
| 动态验收/已知问题 | **VERIFIED（19/0/1）** | `artifacts/validation/V0_1_validation.json`：`target_id=PM-DOS-V0.1.5`，`overall_status=VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`，`hardware_release_status=NOT_RELEASED`；V01-01..20：**VERIFIED 19 / FAILED 0 / UNVERIFIED 1（V01-20）**；KI-01、KI-04 CLOSED；**KI-02、KI-03、KI-05 OPEN** |
| 自动测试 | **VERIFIED（仅保存日志）** | `artifacts/test_log.txt`：`Ran 1090 tests in 54.661s` / `OK (skipped=9)` = 1081 通过 + 9 按设计跳过（**全部为 opt-in 真实 FEMM 测试**：coupled_mesh_sensitivity、femm_ac_airbox_sensitivity、femm_ac_foil_scan、femm_ac_mesh_convergence、femm_ac_multilayer、femm_ac_probe、femm_ac_two_foil、femm_coupled、femm_mesh_refined 各 1）；本轮未重跑完整套件 |
| 离线 CI 子集 | **配置/本地日志口径 VERIFIED；托管运行 UNVERIFIED** | `.github/workflows/ci.yml`：`ubuntu-latest` × Python `3.11`/`3.13`，仅跑 `python -B scripts/run_ci_checks.py`；`OFFLINE_TESTS` 为 **52 个模块**。从完整日志按模块严格归属并归位 3 条 docstring 输出型测试后，52 模块合计 **998 条**（991 通过 + 7 opt-in FEMM skip），与 README/AGENTS 一致（口径细节见 §3.3/§6）。**任务提示的 GitHub Actions run `52302303499` 双版本成功无法在本只读会话独立确认**：仓库内无该 run 的记录/导出（`git grep` 0 命中）、本机无 `gh`、未认证 GitHub API 对私有仓库返回 404 |
| 数据库/模型 | **VERIFIED（窄域 DC 2D 研究代理；V0.1.5 未改动）** | SQLite `integrity_check=ok`、FK 违规 0；**82 samples / 82 runs**（L1_DOWELL 24 + L2_FEMM_2D 58：FIT 28 / VAL 4 / TEST 4 / VERIFY 5 / VERIFY2 5 / LAYOUT_SCAN 12）；**L3=0、L4=0**；v001/v002 `CANDIDATE`，v003 `RELEASED_RESEARCH`（TEST n=4 R²=0.998564/MAPE=0.2276%；VERIFY2 n=5 R²=0.989194/MAPE=0.5954%/max rel=1.0931%，域覆盖 1.0）；V0.1.5 全部新求解/数据**均未写入 DB/代理** |
| Maxwell 3D 2via 多频/多档网格验证 | **FAILED（真实求解器错误，如实记录）** | `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`：4 case 执行/1 solved/3 failed，总耗时 838.6 s；3 个必需 case（`400k_coarse`、`100k_fine`、`400k_fine`）均在 `analyze` 失败（`3dedy` 异常终止 ×2 + `Memory allocation error` ×1），0 passes、无损耗；可选 `100k_coarse_repro` SOLVED，SolidLoss=0.001208164069 W → R_ac=**2.416328138 mΩ**，与 V0.1.4 精确复现（relative difference **0**，179,101 单元/31,085 铜 tets）；清理 **89 文件 / 268,629,673 B**；独立校验器 `maxwell_via_validation_summary.json`：overall **FAILED**（v014 `UNVERIFIED_LIVE`、v015 `FAILED`；counts 0/1/1，6 problems） |
| FEMM 2-D AC 扩展（4 项） | **VERIFIED_LIVE_AC（各探针自身范围）** | 双箔 `VERIFIED_LIVE_AC_2D_TWO_FOIL`：100/400 kHz 每片 R_ac/R_dc=**1.9250/4.0158** vs Maxwell 3-D 双箔 1.8969/4.1829 → **+1.48%/−3.99%**，44/44 校验；单箔铜网格 4 档（0.030/0.020/0.012/0.008 mm）最细两档变化 **0.260%/0.150%**；4 层 block vs interleaved 6/6：100 kHz F_R **4.9784 vs 1.8812（−62.2%）**、400 kHz **11.1877 vs 4.0163（−64.1%）**，绝对值为 Dowell 的 −16.1%…−29.9%；空气盒 4 case×3 盒 12/12，最大 |ΔR_ac| **0.771%/0.859%**，宽度趋势在 3 盒中均保持（2/2 对） |
| 跨模型对比/OOD | **VERIFIED / VERIFIED_OOD_REJECTED** | `ac_model_comparison_v015.json`：4 个几何匹配点 FEMM vs Maxwell max |rel| **4.105%**、mean **2.488%**（100k 单箔 +4.105%、400k 单箔 +0.367%、100k 双箔 +1.484%、400k 双箔 −3.995%）；**50** 个不可比配对标记 `comparable=False` 并排除（25 单块 + 25 双箔）；17 项检查全过。18 点扫描 vs 对称 1-D 全高 +17.17%…+91.58%（mean +57.21%）、vs Dowell m=1 −29.83%…+58.36%（mean signed +3.70%、mean abs 23.49%）；10/18 落 1-D 区间内，8/18 高于两者。OOD：`r4_staggered` 真实 FEMM DC K_geom=**1.329260**；v003 特征域 `in_domain=False`（outside_z=**1.462**，n_rows）且原始参数域拒绝 → 正确回退真实仿真；硬预测 1.4302（+7.593%）仅观察（would_be_used=False） |
| PLECS | **UNVERIFIED / SIMULATION FAILED (TIMEOUT)** | `llc_sim_live_attempt_summary_v015.json`：端口 1080 监听；`plecs.get` 收到 HTTP 200 应用层 fault `-32500`（故意查询不存在组件，证明 RPC 传输可达）；对唯一改名临时副本 `plecs.load`/`plecs.close` 均成功（result 0，`VERIFIED_LIVE`）；两次有界 `plecs.simulate`（75 s 完整 0.475 s 窗口；45 s 局部 5 ms 窗口）均返回服务端 fault **-34000 Simulation exceeded maximum runtime**，**无波形**（`live_simulation_executed=false`，`simulation_result_received=false`）；源模型 SHA-256 `8b416f4b…` 前后一致；临时副本 2×100,912 B 已清理 |
| 核心材料边界修复 | **VERIFIED（软件行为）；物理精度 UNVERIFIED** | `core_materials.py`（83,465 B，SHA-256 `ddf553e2…`）与 41 行数据集（SHA-256 `42c40c8e…`，未改）实际加载 41 条/10 材料；本轮实测：3F4 查询 200 °C/−40 °C 接受、**201 °C/−41 °C/1000 °C 拒绝**（实现方默认边界 `[-40,200] °C`，可由记录字段 `temperature_range_c` 覆盖）；3C98 100 kHz 计算警告含 `overlap`；3F4 3.0 MHz 单点延伸段有专门警告；3F36 499999.5 Hz `frequency_gap` 诊断命中 1 Hz 缺口；6 个示例（3 域内/2 显式外推/1 拒绝）；`tests.test_core_materials` 本轮重跑 **46/46 OK**（2.124 s） |
| 文献/外部数据集 | **VERIFIED（模式/溯源）；内容未复现** | `validate_datasets` 记录：**25 文件 / 902 记录 / 0 failures / 84 warnings**（68 `duplicate_doi` + 13 `absolute_path` + 3 `unsupported_file_type`）。curated v015 +10 行（v014 10 + v015 10 = **20 行 / 16 个唯一来源**，source_kind：实测/测量类 9、仿真 7、解析/工程计算 3、演示 1；全部 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` / `CURATED_NOT_REPRODUCED`）；OA 6 篇 / 48 条 `UNVERIFIED` 片段（9 下载尝试、3 失败，9 文件 10,245,352 B 已清理）；`planar3d_benchmarks_v015.json` 114 条 `UNVERIFIED_EXTERNAL_REFERENCE`（4 个宽松许可仓库：MIT 110 + Apache-2.0 4；18 本地文件 307,353 B + 主清单 366,082 B = 673,435 B） |
| 清理 | **VERIFIED（清单自洽）；被删原始文件不可恢复** | 本轮逐项复算 V0.1.5 清理合计 **521,095,186 B = 521.10 MB（496.96 MiB）**，与 README/报告“约 521 MB”一致；archive 外无 `.aedt/.aedtresults/.fem/.ans/.pdf` 残留（仅 74 `.fec` + 74 `.anc` 历史受控 FEMM 证据）；另 0.29 MB GitHub scratch 仅见 README/报告文字记录，**未找到逐文件哈希清单（unknown）** |
| 生产级自动设计能力 | **NOT_RELEASED / 主干仍缺失** | 无多频/多档网格 Maxwell via/绕组/磁芯模型；无 PLECS 波形；L4=0；无热/绝缘/局放/EMC/机械模型；无 AC/耦合/L3 目标代理；新数据未入 DB/优化闭环；无完整叠层/磁芯/绕组设计生成或制造发布 |

---

## 2. 审计范围与方法

- 读取并交叉核对：`AGENTS.md`、`README.md`、`docs/architecture/status_matrix.md`、`docs/reviews/v014_progress_audit.md`、`docs/reviews/core_materials_audit.md`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/validation/V0_1_validation.json`、`artifacts/validation/independent_audit.json`、`artifacts/validation/delivery_manifest_verification.json`、`artifacts/validation/subagent_audit_v015.json`、`artifacts/DELIVERY_MANIFEST.json`、`artifacts/test_log.txt`、`.github/workflows/ci.yml`、`scripts/run_ci_checks.py`、`artifacts/validation/maxwell_via_validation_summary.json`、`artifacts/validation/datasets_validation_v013.json`、V0.1.5 全部核心 artifact（`maxwell_via3d_validation/`、`femm_ac_probe/*_v015.json`、`ac_model_comparison_v015.json`、`dowell_vs_femm_ac_scan_v015.json`、`ood_family_check_v015.json`、`plecs_live/*_v015.json`、`analytical/core_loss_examples_v015.json`、`datasets/literature/*_v015*`、`datasets/external/planar3d_benchmarks_v015.json`）、`src/planarmag/analytical/core_materials.py`（关键路径与行为）、`docs/research/via_3d_result_review_v015.md`、`docs/workflows/l4_validation_plan_v015.md`、`docs/research/github_planar3d_data_v015.md`。
- 独立重算（python `-B`，只读）：`git` HEAD/origin/reflog/status；628 条清单逐条 SHA-256 与字节数（工作树 + 被并行修改文件的 `git show HEAD:` 快照）；受控文件覆盖；测试日志 Ran/OK/逐测试归属与 52 离线模块合计；SQLite 完整性/表计数/模型状态；v003 评估指标；Maxwell via 逐 case 错误文本/R_ac/网格/清理字节；校验器汇总计数；FEMM 四项研究的数值范围/相对差/检查计数/清理字节；ac_model_comparison 匹配与排除数；Dowell 扫描聚合与 bracketing；OOD 域值；PLECS RPC 调用与清理；核心材料加载/边界/警告/示例；数据集文件/记录/警告/来源计数；清理字节合计；archive 外原始求解器文件扩展名清点。
- 本轮**实际重跑**：仅 `python -B -m unittest tests.test_core_materials`（46 项，OK）与只读 Python 探针；未重跑整套 unittest / `run_ci_checks.py`，未调用任何求解器，未联网访问 GitHub API 之外的外部服务（未认证 API 仅 1 次只读 GET，返回 404）。
- 并发说明：并行 V0.1.6 的修改与未跟踪文件不属于本审计，未读其内容、未运行、未纳入结论；本报告仅创建 `docs/reviews/v015_progress_audit.md`。

---

## 3. 实测核实结果

### 3.1 Git、版本与提交（observation）

- `git rev-parse HEAD` = `0bcb794aa9c67efc07ac934e473c1ff7af4bd470`；`git branch -vv`：`main 0bcb794 [origin/main]`；`git rev-parse origin/main` 同为 `0bcb794`；`git reflog show origin/main` 最新 5 条均为 `update by push`（`0bcb794`←`97cad74`←`8b717ac`←`c3e109f`←`4ec9bb9`）→ **本地观察**：`97cad74`、`0bcb794` 已推送；**unknown**：远端此刻状态。
- 版本一致性：`pyproject.toml`=0.1.5、`src/planarmag/__init__.py`=0.1.5（`SCHEMA_VERSION` 仍为 0.1.0），与 `V0_1_validation.json.version_info` 一致。
- `0bcb794` 仅改 11 个文件：4 个测试（`test_compare_ac_models`、`test_femm_ac_airbox_sensitivity`、`test_femm_ac_two_foil`、`test_maxwell_via_validation_script`，跨平台哈希/浮点断言）＋ 重新生成的 `test_log.txt`、`V0_1_RUN_REPORT.md`、`V0_1_validation.*`、`DELIVERY_MANIFEST.json`、`delivery_manifest_verification.json`、`independent_audit.json`；无物理代码变更。主增量在 `97cad74`（V0.1.5 功能提交）。

### 3.2 交付清单、验证与独立审计（observation）

- `artifacts/DELIVERY_MANIFEST.json`：`version=0.1.5`，`generated_at=2026-12-28T13:12:41+00:00`，**628** 条（字典 `path -> {exists,size_bytes,sha256}`）。
  - 对 `0bcb794`：**628/628 匹配**。具体：审计早期并行改动仅涉及 4 个文件时可实测 624 个工作树文件匹配，另 4 个文件的 `git show HEAD:<path>` 字节与清单一致；21:30 时并行修改增至 5 个文件（新增 `scripts/summarize_new_data.py`），逐一用 `git show HEAD:` 复核这 5 个文件的 HEAD 字节均与清单 `size_bytes`/`sha256` 完全一致（例：`scripts/run_maxwell_via_validation.py` 139,729 B `feb630ea…`；`scripts/run_plecs_llc_sim.py` 70,940 B `3c5ea453…`；`scripts/summarize_new_data.py`；`src/planarmag/analytical/__init__.py` 657 B `259ca756…`；`tests/test_maxwell_via_validation_script.py` 61,420 B `b65da34f…`），其余 623 个工作树文件全部匹配 → `0bcb794` 快照 628/628，0 缺失/0 不匹配。**当前工作树 623/628**，5 个不匹配全部来自并行 V0.1.6 的未提交修改。
  - 受控文件 `git ls-files` = **1059** = 628 清单 + 428 `artifacts/archive/**`（有意排除）+ 3 个排除文件；无“受控、非 archive、非排除”却漏出清单的文件；清单条目全部为已跟踪文件。
  - `artifacts/validation/delivery_manifest_verification.json`：`checked=628, missing=[], mismatched=[], status=VERIFIED`（生成于 13:12:42Z）。
  - **口径提示**：清单 SHA-256 是在 Windows 工作树字节上计算的（无 `.gitattributes`；大量文本文件为 CRLF，另有部分 LF）。用 `git show HEAD:`（LF 规范化后的 blob）直接重算 628 条会有 184 条不匹配——这不是清单错误，而是**清单绑定 Windows 检出字节、对行尾敏感**；Linux CI 检出为 LF，故清单不可跨平台复核，且 `run_ci_checks.py` 与离线测试只检查清单存在/合成夹具，不校验真实清单哈希（见 §6）。
- `artifacts/validation/V0_1_validation.json`（13:12:41Z）：`target_id=PM-DOS-V0.1.5`、`revision` 存在；`checks_summary`：verified 19（V01-01..19）、failed 0、unverified 1（V01-20）；`known_issues`：KI-01 CLOSED、KI-02 OPEN（MEDIUM）、KI-03 OPEN（MEDIUM）、KI-04 CLOSED、KI-05 OPEN（INFO）。
- `artifacts/validation/independent_audit.json`（13:12:43Z）：`overall_status=VERIFIED`、`all_required_verified=true`、6/6、`problem_count=0`：
  1. `db_integrity`：integrity ok、FK 违规 0、runs 82/samples 82、failed runs 0、L1 24 + L2 58、models 分布 CANDIDATE 2 / RELEASED_RESEARCH 1；
  2. `cross_split_duplicates`：82 样本跨 split 重复 0 组（同 split 也 0）；
  3. `femm_l2_recompute`：58/58 VERIFIED，最大 KCL 残差 8.260e-14，目标差 0，116 原始文件哈希 0 不匹配；
  4. `model_release_evaluation`：唯一 released 模型 `via-coupon-kgeom-dc:v003`，TEST/VERIFY2 域覆盖均 1.0；
  5. `delivery_manifest`：628/628 匹配、0 缺失/0 不匹配；报告图片 8 个引用全部存在；
  6. `kicad_drc_consistency`：原始 DRC 0 违规/0 未连接，与 capability 报告一致。

### 3.3 测试日志与离线 CI 子集（observation）

- `artifacts/test_log.txt`：`Ran 1090 tests in 54.661s` / `OK (skipped=9)`；逐测试归属结果 **1081 通过 + 9 skipped + 0 fail/error**，与 `V0_1_validation.json.tests` 一致。9 个 skip 全部为 opt-in 真实 FEMM 测试（见 §1 表），无 ML/网络 skip。
- `scripts/run_ci_checks.py` 的 `OFFLINE_TESTS` 为本轮实际解析：**52 个模块**、无重复；`EXCLUDED_TESTS` 列 11 个模块及原因（真实 FEMM/KiCad、可选 `[ml]`、Zotero 本地路径、Windows 路径等）。`OFFLINE_TESTS` 中不含 `test_ood_family_check`（需要 `[ml]`），也不含 `test_data_factory`/`test_domain_raw`/`test_active_learning_policy`/`test_sharing_budget` 等。
- 从完整测试日志按模块严格归属并修正 3 条 docstring 输出型测试（无 `test_xxx (module.Class...)` 前缀，仅描述文本 + `... ok`）后：
  - 离线 52 模块 = **998 条**（**991 通过 + 7 skipped**；skip 为 7 个 opt-in 真实 FEMM 模块：`test_femm_ac_airbox_sensitivity`、`test_femm_ac_foil_scan`、`test_femm_ac_mesh_convergence`、`test_femm_ac_multilayer`、`test_femm_ac_probe`、`test_femm_ac_two_foil`、`test_coupled_mesh_sensitivity` 各 1）；
  - 非离线 11 模块 = 92 条（90 通过 + `test_femm_coupled`、`test_femm_mesh_refined` 各 1 skip）；
  - 998 + 92 = 1090 ✓。
  - 3 条 docstring 测试分别是 `test_femm_ac_foil_scan`（离线，line 399）、`test_kicad_integration`（非离线，line 558）、`test_validate_maxwell_results`（离线，line 1097）。**口径债务**：`V0_1_validation.json.tests.modules` 把 3 条都归入 `unknown` 桶，故其 52 个离线模块显式相加为 **996**（989+7）；把其中 2 条离线测试归位后才与 **998** 一致（见 §6）。
- **离线子集断言边界（inference）**：998 是“本地 Windows 完整日志中 52 个离线模块”的计数；托管 Linux runner 仅装基础依赖，`test_plecs_structure`、`test_plecs_adapter_unit`（同仓库 `LLC16K.plecs` 在 sibling 目录，不在仓库）、`test_maxwell_adapter_unit`（PyAEDT API）等在 Linux 上可能有额外 host skip，因此 `run_ci_checks.py` 在 Linux 上的 `tests executed` 不一定等于 998（worth 记录，非失败）。
- **托管 CI run 52302303499（UNVERIFIED / unknown）**：`gh` 命令不存在；未认证 `GET https://api.github.com/repos/11sj817/PlanarMag-Design-OS/actions/runs/52302303499` 返回 **HTTP 404**（私有仓库不可匿名访问）；仓库内无该 run 号、无 Actions 日志导出、无 CI 徽章（`git grep 52302303499` 0 命中）。仓库证据只支持：工作流矩阵为 `ubuntu-latest`×[3.11,3.13]、离线子集 52/998、`0bcb794` 专门修复 Linux 可移植性（隐含此前 Linux 运行曾暴露问题）、本地 reflog 显示 `0bcb794` 已推送。**“CI run 52302303499 成功”只能视为父会话/用户提供的外部观察线索，本审查不能独立确认也不能证伪。**

### 3.4 数据库、代理与已知问题（observation）

- SQLite（只读）：`PRAGMA integrity_check=ok`，FK 违规 0；`samples=82`、`runs=82`、`models=3`、`active_rounds=2`。分布与 V0.1.4 完全相同：L1_DOWELL/UNASSIGNED 24；L2_FEMM_2D：FIT 28、VAL 4、TEST 4、VERIFY 5、VERIFY2 5、LAYOUT_SCAN 12。**L3（Maxwell）与 L4（实验）样本数仍为 0**；V0.1.5 的 Maxwell via validation、FEMM AC 四项研究、跨模型对比、OOD 点、核心材料示例、curated/OA/GitHub 数据**全部未入 SQLite / 数据工厂 / 训练集**。
- 模型：`v001` CANDIDATE、`v002` CANDIDATE、`v003` RELEASED_RESEARCH（GPR）。v003 评估文件复算一致：
  - TEST（n=4）：R²=0.998564388，MAPE=0.227633%，max rel=0.366041%，MAE=0.0032414，4/4 域内；
  - VERIFY2（n=5）：R²=0.989194042，MAPE=0.595362%，max rel=1.093064%，MAE=0.0090090，domain_coverage=1.0（5/5）；
  - VERIFY（信息性，n=5）：R²=0.995885，MAPE=0.401751%，max rel=0.865549%。
- 适用域未变：仅固定几何/材料参数（d=0.3 mm、plating 25 µm、barrel 1.6 mm、inlet 3.0 mm、pad 4.0 mm、copper 35 µm、edge 1.2 mm、T=20 °C）的 2-D DC 固定 0 V coupon `K_geom`；KI-02（VERIFY2 仅 5 点且与 TEST 同族 `r3_staggered`）、KI-03（v002 被域门禁拒绝保持 CANDIDATE）、KI-05（固定参数/恒定特征 `inlet_over_width`）均仍 OPEN。

### 3.5 V0.1.5 Maxwell 3D 2via 多频/多档网格验证（observation）

`artifacts/maxwell_via3d_validation/via3d_validation_summary.json`（schema `maxwell_via3d_validation_v1`，run `v015_20261228`，started 12:29:45Z / finished 12:43:43Z，elapsed 838.6 s，campaign budget 1200 s，per-case timebox 600 s；coarse 0.20 mm/150k max elements，fine 0.15 mm/300k max elements）：

| case | 必需 | 频率 | 网格 | 状态 | 耗时 | 结果 / 错误 |
|---|---|---:|---:|---|---:|---|
| `400k_coarse` | 是 | 400 kHz | 0.20 mm | **FAILED** | 268.18 s | `analyze` 返回 False；AEDT 消息 `Process '3dedy' terminated abnormally. It may have run out of memory or could have been killed by the user.` ×1；0 adaptive passes / 无 `.sd` 损耗 / 无 R_ac |
| `100k_fine` | 是 | 100 kHz | 0.15 mm | **FAILED** | 134.28 s | 同上 `3dedy terminated abnormally`；0 passes / 无结果 |
| `400k_fine` | 是 | 400 kHz | 0.15 mm | **FAILED** | 252.14 s | `Memory allocation error.`；0 passes / 无结果 |
| `100k_coarse_repro` | 否 | 100 kHz | 0.20 mm | **SOLVED** | 180.42 s | 全部后验通过：SolidLoss=0.001208164069 W，R_ac=**0.002416328138 Ω = 2.416328138 mΩ**，179,101 单元 / 31,085 铜 tets，2 passes，Energy Error 0.029817%，ΔEnergy 0.10037%，R_ac/R_dc_naive=0.96237 |

- 汇总字段：`status=FAILED`，`verified_live=false`，`verified_live_benchmark=false`，`campaign_complete=true`，`is_solver_result=true`，`has_live_loss_result=true`（因可选复现 case 有真实损耗），`source_tier=L3_MAXWELL_3D_LIVE`，`hardware_release_status=NOT_RELEASED`；`status_reason` 明示 3 个 case 的显式求解器错误。
- **精确复现复核**：`reference_v014` 只读引用 `artifacts/maxwell_via3d/via3d_live_summary.json`（SHA-256 `b10695c6…`，`status=UNVERIFIED_LIVE`）；V0.1.4 `results[0].r_ac_equivalent_ohm=0.002416328138` 与本轮 `100k_coarse_repro` 相同，`comparison_to_v014` 记录 `relative_difference_vs_v014=0.0`、`same_mesh_as_v014=true`、`reproducibility.passed=true`（容差 1%）。`raw_solid_loss_w` 两次相同（0.001208164069 W）。**observation**：复现是同一几何/同一粗网格设置下的精确数值复现，不是新的物理验证。
- `mesh_convergence`：100 kHz 与 400 kHz 两频点均 `passed=false`（`coarse or fine solve invalid/missing`）；`frequency_trend`：`direction=not_confirmed_increasing`，`passed=false`；`criteria.evaluations` 共 **11 项**，`failed_criteria` 8 项、`passed_criteria` 3 项（`reference_v014_valid`、`reproducibility_100k_coarse`、`process_and_temp_cleanup`）；其余必需项（无显式求解器错误、必需 case 全部解出、求解后验、能量后验、网格细化真实发生、100k/400k 网格收敛、频率趋势）全部 failed。
- 清理：`raw_cleanup_total`：4 case 全部清理，**89 文件 / 268,629,673 B**（16/123,888 + 16/123,886 + 16/123,790 + 41/268,258,109），`all_removed=true`；`process_cleanup`：`ansysedt.exe`/`MAXWELLCOMENGINE.exe` 前后 PID 空、`leftover_pids={}`、新 temp 目录残留 0。
- 失败原因口径：README/报告将“当时可用物理内存 2.7–3.9 GB”列为**推断性相关**，并明确非已证实 OS OOM；JSON 自身只记录 AEDT 错误文本。**observation + inference**：`Memory allocation error` 是直接错误文本，`3dedy` 的 “may have run out of memory” 是 AEDT 自家措辞（“may”），不能升级为已证明 OOM；但 3 个失败均发生在细网格/400 kHz 的 `analyze` 阶段且内存受限是合理主因。
- **独立校验器** `artifacts/validation/maxwell_via_validation_summary.json`（12:50:37Z，输入 2 文件）：`overall_status=FAILED`，`counts={verified:0, unverified_live:1, failed:1, total:2}`，6 条 problems：
  - `via3d_live_summary.json`（V0.1.4）→ `UNVERIFIED_LIVE`：缺 400 kHz；仅 1 个网格档（`elements:179101`）；
  - `via3d_validation_summary.json`（V0.1.5）→ `FAILED`：`campaign_cases_status FAIL`、`declared_status_not_failed FAIL`（自报 FAILED 即判 FAIL）、缺 400 kHz、仅 1 网格档。
  - 校验器阈值（`required_frequencies_hz=[100k,400k]`、`mesh_relative_change_max=0.05`、`min_distinct_mesh_levels=2`、`required_amplitude_convention=peak` 等）未为通过而放宽。
- 限制（JSON `limitations` 9 条）：仅 2via 双层铜 coupon（12×3×0.035 mm 铜条 + 2 个 d=0.3 mm 过孔），无焊盘/反焊盘/介质损耗/磁芯/温度/粗糙度/端接；无 DC/低频锚点；无端子电流/功率平衡与场导出；峰值相量约定继承自 single-block 基准但未在 via 上复验；`R_dc_naive` 仅尺度参考。**结论：V0.1.5 未把 via 模型从 `UNVERIFIED_LIVE` 提升，反而以真实失败确认其仍未验证。**

### 3.6 V0.1.5 FEMM 2-D AC 四项研究（observation）

均为孤立 2-D 挤出研究 coupon（无磁芯/窗口/过孔/端接/3-D/热），不进入数据工厂/代理；原始 `.fem/.ans` 已按逐文件 SHA-256 清单清理。

1. **双箔邻近效应** `two_foil_proximity_v015.json`（`status=VERIFIED_LIVE_AC_2D_TWO_FOIL`；两片 5×0.5 mm 铜箔、间隙 0.2 mm、depth 20 mm、反向 ±1 A 峰值；ρ=1.724e-8，σ≈58.00464 MS/m）：
   - 6 个真实 case（dc_0hz_fine、ac_100khz_fine、ac_400khz_fine、ac_400khz_coarse、ac_400khz_depth1m_fine、ac_400khz_widebox_fine）；**44/44 检查通过**（安全/KCL/功率恒等/depth 缩放/网格噪声等）。
   - 每片 R_ac/R_dc：100 kHz **1.9250286**（R_ac,mean=0.2654999 mΩ/片；R_dc,analytic=0.13792 mΩ/片）vs Maxwell 3-D 双箔 1.8968865 → **+1.4836%**；400 kHz **4.0158115**（0.5538607 mΩ）vs Maxwell 4.1829133 → **−3.9949%**；均在 JSON 预注册 10% 容差内。
   - 相对 1-D：100 kHz FEMM 1.9250 vs Dowell m=1 2.3553（−18.27%）、双面对称 slab 1.1690（+64.68%）；记录为“介于 1-D 两参考之间，与有限宽边缘拥挤一致”。
   - 清理：12 文件 / **28,181,610 B**，`all_deleted=true`，tmp root 已删。
2. **单箔铜网格收敛** `mesh_convergence_v015.json`（`status=VERIFIED_LIVE_AC`；10×0.5 mm 与 5×0.5 mm，400 kHz，仅 2 case）：
   - 铜网格 0.030/0.020/0.012/0.008 mm 四档，8/8 求解通过；节点/单元逐档严格增长（w10：12,097→98,060 节点，23,947→195,873 单元；w5：8,168→51,640 节点，16,092→103,028 单元）；预注册阈值 1%；
   - w10：R_ac 0.01285527→0.01275240 Ω，F_R 3.7283→3.6985，最细两档 |Δ|=**0.2601%**（signed −0.260%）；w5：R_ac 0.02321131→0.02306291 Ω，F_R 3.3659→3.3444，最细两档 **0.1499%**（signed −0.150%）；0.020 mm 档与 v014 完全一致；KCL 0/1.24e-10，功率恒等 1.99e-9；
   - 清理：16 文件 / **42,096,862 B**。限制：仅铜网格（空气网格/盒固定）、仅 400 kHz、仅 0.5 mm 厚、仅 2 case；不覆盖 2via/多层/3-D。
3. **4 层 block vs interleaved** `multilayer_scan_v015.json`（`status=VERIFIED_LIVE_AC`；4 层 0.5 mm 箔，各层独立串联电路，block `[+0.5,+0.5,−0.5,−0.5]` A pk，interleaved `[+0.5,−0.5,+0.5,−0.5]` A pk）：
   - **6/6 求解并通过**；自身两档网格噪声检查（100 kHz，0.035 vs 0.02 mm 铜网格）≤0.242%，全部 within 3% 限。
   - 100 kHz：block F_R,total=**4.978352**（R_ac,total=0.068661 Ω）vs interleaved **1.881176**（0.025945 Ω），interleaved 低 **62.21%**；400 kHz：block **11.187665**（0.154300 Ω）vs interleaved **4.016252**（0.055392 Ω），低 **64.10%**；
   - Dowell 1-D 同电流分布：100 kHz 7.10083 vs 2.35534（interleaved 低 66.83%）；400 kHz 14.50147 vs 4.78457；方向一致（interleaved 更低）；
   - **绝对 F_R：FEMM 全部低于 Dowell**（100 kHz block −29.89%、interleaved −20.13%；400 kHz block −22.85%、interleaved −16.06%）；JSON 归因为“开放无磁芯 2-D 几何中回流磁通可绕边缘扩散，层间切向场弱于 1-D 闭合窗口 MMF”，并明确标注为未独立验证的推断（非门禁）；per-layer 终端电压与损耗诊断差最高 2.93（`max_per_layer_terminal_vs_loss_rel_diagnostic`），记录为非门禁诊断项。
   - 清理：最终 12 文件 /**56,406,826 B** + 一次已解算但清单收集阶段因系统内存压力 `MemoryError` 的先前尝试 12 文件 / **56,406,826 B**（同样逐文件 SHA-256 后清理，`prior_failed_attempts` 记录）；节点 33,252–76,344、单元 66,104–152,289。
4. **空气盒敏感性** `airbox_sensitivity_v015.json`（`status=VERIFIED_LIVE_AC`；4 代表 case：w5/w20 × t0.5 mm × 100/400 kHz；3 盒 30×20 / 60×40 / 80×50 mm）：
   - **12/12 求解并通过**；相对标准盒 30×20 的最大 |ΔR_ac|：60×40 = **0.7714%**（w5_t0.5_f400k），80×50 = **0.8592%**（同 case），均 <1% `minor` 阈值；60×40 vs 80×50 最大 0.660%；标准盒与 v014 4/4 完全一致（0.0）。
   - 宽度趋势（同 t,f 下宽箔 R_ac/R_dc 更高）：三盒均 2/2 对成立 → `width_trend_robust_to_airbox=true`；**observation**：盒增大时变化非单调（60×40 最大 0.771% → 80×50 最大 0.859%），但量级 <1%，支持“宽度趋势不是固定盒伪影”的结论仅限这些 4 case/3 盒。
   - 清理：24 文件 / **58,469,068 B**。

### 3.7 跨模型对比与 Dowell/1-D 适用性（observation）

- `artifacts/validation/ac_model_comparison_v015.json`（`status=VERIFIED`，17 项检查全过、其中 12 项 gating）：
  - **4 个几何匹配点**（primary metric = R_ac/R_dc 相对差）：100 kHz 单箔 +4.1052%（FEMM 1.76283 vs Maxwell 1.69332）、400 kHz 单箔 +0.3668%（3.34941 vs 3.33716）、100 kHz 双箔 +1.4836%（1.92503 vs 1.89689）、400 kHz 双箔 −3.9949%（4.01581 vs 4.18291）；max |rel|=**4.105%**，mean |rel|=**2.488%**。双箔电导率相差约 0.008%（R_dc 相对差 −0.008%），单箔电导率一致；已如实记录。
  - **50 个不匹配配对**全部 `comparable=False` 并排除统计（by model：25 单块 + 25 双箔；原因含 width 32、length 46、thickness 24、foil_count 27、field_boundary 27、gap 27，多标签）；JSON 同时保留 `optional_studies`（双箔/网格/多层/空气盒/via validation 摘要引用）。
  - 1-D 适用性（18 点固定网格扫描）：vs 双面对称 1-D 全部高于 1-D：+17.17%…+91.58%（mean +57.21%，8/18 高于 1-D 括号上界、10/18 位于括号内）；vs 单面 Dowell m=1：−29.83%…+58.36%（mean signed +3.70%，mean abs 23.49%）；`femm_r_ac_over_r_dc_range` 1.17204–4.13795；记录为“仅本 18 点经验观察，不是通用设计规则”。
- `artifacts/validation/dowell_vs_femm_ac_scan_v015.json`（`status=COMPLETED`，18 case，独立重算与上一致）：`between_1d_refs_count=10`、`above_both_count=8`、`below_both_count=0`；厚度分组：t=0.1 mm 6/6 高于两参考，t=0.35/0.5 mm 各 5/6 落区间内（除最宽 10/20 mm 组合）；逐点 `one_sided_eddy_vs_dowell_rel_diff` ≤3e-16（Dowell m=1 与单面 slab 解析一致）。

### 3.8 OOD 未见几何族门禁真实检查（observation）

`artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json`（`status=VERIFIED_OOD_REJECTED`；scope 明示“单族、单点、不重训、不写主 DB、不改训练数据”）：

- OOD 设计：`ood-r4c2-staggered-p1.0`（4×2 staggered，8 vias，d=0.3 mm，25 µm plating，barrel 1.6 mm，inlet 3.0 mm，pad 4.0 mm，edge 1.2 mm，copper 35 µm，T=20 °C，pitch 1.0×1.0 mm；唯一自由度 `n_rows=4` 超出 v003 训练边界 [1,3]，其余参数与训练固定值相同）。
- 真实 FEMM L2 DC 目标：`VERIFIED_LIVE_DC`，2016-12-28T12:24:32–12:24:35Z（2.22 s），K_geom=**1.329260052**；临时文件 3 个 / **457,145 B** 已哈希删除。
- v003 只读加载（model SHA `ce64033e…`，refit=false，前后文件未变）：特征域 `in_domain=false`，`outside_z=1.462117`（阈值 1.0），outside_features=`['n_rows']`（n_rows=4，训练界 [1,3]）；原始参数域 `in_domain=false`，outside=`['n_rows']`；决策 `fallback_to_real_simulation=true`、`domain_gate_effective=true`；硬预测 K_pred=1.430196（std=0.10662）相对目标 +7.593%（would_be_used=false，observation-only）。**结论**：门禁在该单族上正确拒绝并回退；未覆盖其他未见族/多族/其他参数维度，不代表全部门禁鲁棒。

### 3.9 核心材料边界修复与测试（observation）

- 被审对象：`src/planarmag/analytical/core_materials.py` 现 83,465 B、SHA-256 `ddf553e2…`（V0.1.4 审计时为 58,878 B `22133867…`，V0.1.5 经后续 follow-up 修改）；数据集 `datasets/core_loss/steinmetz_parameters_v013.jsonl` SHA-256 `42c40c8e…` **未变**（与 V0.1.4 审计一致），`load_steinmetz_records()` 返回 **41 条 / 10 种材料**。
- 本轮实测探针（`D:\Temp\19863\opencode\v015_audit_core.py`，只读导入）：
  - `3F4 1 MHz/0.04 T`：T=200 °C 接受（`pv=291230.548 W/m³`, extrap=False，4 条警告含“implementation temperature bound [-40, 200] C … not vendor-declared”与“lower bound 0 T … implementation inference”）；T=−40 °C 接受（`pv=184481.315`）；**T=201 °C、−41 °C、1000 °C 均抛 `ValueError`（域不覆盖，allow_extrapolation=False）**。V0.1.4 审计发现的“极端温度 `extrapolation=False` 仍计算”风险已修复为默认拒绝（实现方保守边界，非厂商声明；记录字段 `temperature_range_c` 可覆盖）。
  - 3C98：`find_steinmetz_records(3C98, 100 kHz, 100 °C)` 返回 2 条且 `diagnostics.overlap.has_overlap=true`、`notes` 含重叠提示；`steinmetz_loss_density(3C98,100k,0.1T,100°C, record_id=row26, allow=True)` 的 warnings 含 `overlap: frequency_hz=100000 lies in overlapping declared frequency ranges of 2 same-material record(s)…`（4 条）。V0.1.4 审计的“无 overlap 警告”已修复。
  - 3F4 3.0 MHz/0.05 T/100 °C：返回 row30，warnings 含 `Single-point / extension frequency segment [3000000, 3000001) Hz (1 Hz wide)…`（4 条）。
  - 3F36 499999.5 Hz：`diagnostics.frequency_gap.in_declared_gap=true`，gap `[499999.0, 500000.0]` 宽 1 Hz，notes 明示“lies in a gap … no record was invented or widened”；计算 `allow_extrapolation=True` 仍报三路歧义。
  - PC95 100 kHz/0.1 T/100 °C 基线仍 `pv=37235.512`（extrap=False，1 条参考拟合警告）。
- `artifacts/analytical/core_loss_examples_v015.json`：6 例，`summary` 与逐例一致（total 6 / computed 5 / in-domain 3 / extrapolation 2 / rejected 1）：PC95 100k/0.1T/100 °C 37235.51（域内）、3C95 100k/0.1T/80 °C 55763.91（外推，仅因 b_max 未声明）、3F4 1 MHz/0.04T/80 °C 92981.97（域内）、N87 100k/0.1T/100 °C 50700.0（域内）、PC95 90 °C 拒绝、PC95 400 kHz 外推 520807.8。
- 本轮重跑 `tests.test_core_materials`：**Ran 46 tests in 2.124s / OK**（V0.1.4 为 36 项，+10 项覆盖新边界）。仅证明软件读取/域判定/警告/示例行为，不证明材料参数物理精度或设计可用性。

### 3.10 文献、OA 与外部数据（observation）

- `datasets/literature/curated_benchmark_points_v015.jsonl`：**10 行**（37,308 B），v014 10 行 + v015 10 行 = **20 行**；唯一 `source_url` / `title` / `pdf_sha256` 均 **16**（唯一 DOI 12，因部分行共享 DOI），与“20 条/16 来源”一致；`verification_status` 20/20 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`，`status` 20/20 `CURATED_NOT_REPRODUCED`。`source_kind`：PAPER_EXPERIMENT 7 + ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT 1 + MANUFACTURER_DESIGN_REPORT_MEASUREMENT 1 = 实测/测量类 **9/20**；PAPER_SIMULATION **7/20**；PAPER_ANALYTICAL_MODEL 1 + ENGINEERING_TECHNICAL_GUIDE_CALCULATION 2 = 解析/工程计算 3；ENGINEERING_PRESENTATION 1。v015 行覆盖 AC 电阻/漏感/变换器损耗/温升/单孔热阻（如 1.42 Ω@160 kHz、61.9 nH、54.3 mΩ@1 MHz 仿真、32 K PCB 温升、261 K/W 单孔热阻等），均带页码/短引文/条件/限制。
- 可复现性评估（`docs/research/benchmark_reproducibility_v015.md` 报告 + 子代理 outcome）：1 条可立即 L0 复算（Fineline 单孔热阻 193 K/W）、1 条仅单位/体积 sanity（Dixon 3F35）、8 条缺几何/温度/波形不可直接复现；本轮未打开 Zotero/PDF 回页核验。
- `datasets/literature/oa_benchmark_extracts_v015.jsonl` + `oa_benchmark_manifest_v015.json`：OpenAlex 9/9 查询成功、62 候选、9 下载尝试、6 篇成功（各 8 条片段，共 **48 条**，全部 `status=UNVERIFIED` / `interpretation_status=UNVERIFIED_SNIPPET_NOT_CURATED`）、3 次下载失败（含 HTTP 403 等）如实记录；解析 0 失败；清理 **9 文件 / 10,245,352 B**（其中 6 PDF 10,222,706 B），`all_files_verified_absent=true`。
- `datasets/external/planar3d_benchmarks_v015.json`：manifest `status=UNVERIFIED`，`cases` **114 条**全部 `verification_status=UNVERIFIED_EXTERNAL_REFERENCE`/`status=UNVERIFIED`；来源 4 仓库：`johnatmorlock/kicad-pcb-magnetics` 57、`woutershans/FBW-open` 48、`jonahsaunders/litzgen` 5、`ansys/ansys-pyetk` 4（MIT 110 + Apache-2.0 4）；记录 `repositories_checked` 25 个（含 GPL/无许可证/CC-BY 仅记录未复制；`impedora/validation` 因数据 CC-BY-4.0 未复制，列为最高价值后续候选）；本地 `planar3d/` 18 文件 307,353 B + 主清单 366,082 B = **673,435 B**（与文档一致）。**warning 口径**：其中 2 个 `.tab` 文件（FBW-open 源数据）被验证器标为 `unsupported_file_type`（未做模式校验），README 未提及此细节。
- `artifacts/validation/datasets_validation_v013.json`（12:50:39Z，文件名保留历史 `v013`）：`status=VERIFIED`、`file_count=25`、`records=902`、`failure_count=0`、`warning_count=84` = `duplicate_doi` 68（zotero 47、curated v014 6、curated v015 5、oa_case v013 4、oa v015 3、openalex 3）+ `absolute_path` 13（均在 `mkf_winding_loss_reference_v013.json` 的 `provenance.source_comments`，v013 遗留）+ `unsupported_file_type` 3（`mkf_sources/TestWindingLosses.h` + 2 个 FBW `.tab`）。**unknown**：本轮未重跑 `validate_datasets.py`，数值来自该报告 JSON；`VERIFIED` 仅代表模式/溯源/哈希规则。

### 3.11 PLECS RPC 与有界仿真尝试（observation）

- `artifacts/plecs_live/rpc_transport_probe_v015.json`：`port_listening=true`、`port_state=LISTENING`、`rpc_config_state=enabled`、`rpc_call_attempted=true`；`rpc_probe` 返回 HTTP 200 且 fault `-32500: method execution error: Invalid component path: '__pm_dos_probe__'`（故意查询不存在组件，证明 XML-RPC 服务实际执行了请求）；探针脚本自身严格口径仍为 `UNVERIFIED` / `RPC_PROBE_UNVERIFIED`（`live_simulation_executed=false`）。
- `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`（12:34:48Z）两次有界尝试，均针对唯一改名临时副本（源 `LLC16K.plecs` SHA-256 `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`，`overall.source_model_sha256_now` 相同）：
  1. `llc_sim_run_v015.json`（run 12:31:18Z）：`plecs.load` 成功（HTTP 200，result 0，0.984 s，`VERIFIED_LIVE`）→ `plecs.simulate` 完整 0.475 s 窗口、server 75 s 超时（客户端 95 s），76.067 s 后返回 fault `-34000: Simulation error: Simulation exceeded maximum runtime of 75 seconds.`，`called=false`、`result_files=[]`、`live_simulation_executed=false` → `plecs.close` 成功（result 0，0.178 s）；
  2. `llc_sim_run_partial_v015.json`（run 12:33:29Z）：局部窗口 0–5 ms（`output_times_points=2501`，短于模型 header 0.475 s）、server 45 s 超时（客户端 65 s），`load` 0.404 s 成功 → `simulate` 45.74 s 后 fault `-34000 ... 45 seconds`，无结果 → `close` 0.115 s 成功；
  - 两次均记录 `source_unchanged=true`、临时副本清理 100,912 B ×2（SHA-256 与清理前一致）、`total_plecs_wall_wait_s=123.488`、`overall.simulation_status=FAILED`、`physical_verification=UNVERIFIED`、`temp_leftover_dirs=[]`；未改注册表/首选项、未终止/操作用户 PLECS 进程。
- **状态**：从 V0.1.4 的“RPC 端口不可达（BLOCKED）”推进到“RPC 传输与 load/close 实证可达”，但仿真仍 **FAILED(TIMEOUT)**、无任何波形/损耗/效率/稳态结果 → 物理验证 **UNVERIFIED**。LLC16K 静态结构（95 组件/70 连接/201 参数）仍只是只读解析。

### 3.12 V0.1.5 临时文件清理核查（observation）

| 来源 | 证据位置 | 文件数 | 记录字节 | MB（10⁶） | 状态 |
|---|---|---:|---:|---:|---|
| Maxwell via validation | `via3d_validation_summary.json.raw_cleanup_total` + 逐 case `raw_cleanup` | 89 | 268,629,673 | 268.63 | 4 case 全部 `removed=true`，`deleted_after_hash_manifest`，无残留进程/temp |
| FEMM 双箔 | `two_foil_proximity_v015.json.raw_cleanup` | 12 | 28,181,610 | 28.18 | `all_deleted=true`，tmp root 已删 |
| FEMM 单箔网格 | `mesh_convergence_v015.json.raw_cleanup` | 16 | 42,096,862 | 42.10 | `all_deleted=true` |
| FEMM 4 层多层（最终 + 先前失败尝试） | `multilayer_scan_v015.json.raw_cleanup` + `prior_failed_attempts[0]` | 12 + 12 | 56,406,826 ×2 = 112,813,652 | 112.81 | 两次均逐文件 SHA-256 并删除；先前尝试在清单收集时 `MemoryError`（全部 6 case 已解算） |
| FEMM 空气盒 | `airbox_sensitivity_v015.json.raw_cleanup` | 24 | 58,469,068 | 58.47 | `all_deleted=true` |
| OOD 真实 FEMM | `ood_family_check_v015.json.raw_cleanup` | 3 | 457,145 | 0.46 | SHA-256 清单，已删 |
| OA 下载（6 PDF + 3 失败响应体） | `oa_benchmark_manifest_v015.json.cleanup` | 9 | 10,245,352 | 10.25 | 全部 `deleted=true`、`verified_absent=true` |
| PLECS 临时副本 | `llc_sim_live_attempt_summary_v015.json.runs[*].cleanup` | 2 | 201,824 | 0.20 | 100,912 B ×2，已删，`kept=false` |
| **V0.1.5 合计** | | **179** | **521,095,186** | **521.10**（496.96 MiB） | 与 README/报告“约 521 MB/521.1 MB”一致 |
| GitHub scratch（README/报告文字） | 无逐文件清单找到 | — | — | 0.29（声称） | **unknown**：仅文字记录，未找到哈希清单，不可复核 |

- 仓库 `artifacts/archive/` 之外原始求解器文件清点：仅 74 个 `.fec` + 74 个 `.anc`（V0.1/V0.1.2 历史受控 FEMM 证据），**无 `.aedt/.aedtresults/.fem/.ans/.pdf` 残留**。被删原始文件本轮无法重新哈希/读取，仅能核对清单字节、状态与算术自洽。

### 3.13 子代理审计记录（observation）

- `artifacts/validation/subagent_audit_v015.json`（recorded 12:55Z）：`launched=20`、`returned=20`、`state=all_returned`、`followups=2`（#20 PLECS 实质探测、#14 核心材料边界修复），20 个条目 `state=completed` 且各有 outcome 摘要；`parent_integration` 列 5 项复核动作（版本升级、跨版本测试白名单、重生成核心损耗示例、重跑校验器/测试/清单/独立审计、CI 子集更新）。`V0_1_validation.json.V01-19` 动态读取该文件并记 VERIFIED。仅证明记录存在与其字段一致性，不把子代理声明当独立验收。

---

## 4. 当前成熟度与距离“自动平面变压器设计平台”

### 4.1 状态分类（基于第 3 节证据）

- **VERIFIED（本轮可复核范围内成立）**：
  - 软件/证据底座：`0bcb794` 快照 628/628 清单 SHA-256、独立审计 6/6、V01 19/0/1、保存日志 1090 项（1081 通过/9 opt-in skip）、离线子集 52 模块/998 条口径可复算、SQLite 完整性与 82 样本/v003 指标、archive 外无新原始文件残留、清理 521.10 MB 清单自洽。
  - V0.1.5 新增真实执行与记录：Maxwell via campaign 真实执行并如实 `FAILED`（3 必需失败原因/文本/无结果 + 可选精确复现 R_ac=2.416328138 mΩ, rel diff 0）；FEMM 双箔（44/44 检查，+1.48%/−3.99% vs Maxwell 3D）、单箔 4 档铜网格（0.150%/0.260%）、4 层 block/interleaved（−62.2%/−64.1%，方向同 Dowell）、空气盒（≤0.859%，宽度趋势 3 盒保持）；跨模型对比 4 匹配点/50 排除；Dowell 扫描 18 点统计；OOD 单族真实 FEMM 拒绝并回退；核心材料边界修复与 46 测试/6 示例；OA 48 片段、curated 20/16、planar3d 114 条外部参考及本地文件；PLECS RPC 传输/load/close 实证与两次有界超时记录。
  - V0.1.3/V0.1.4 既有的 58 FEMM DC、116 原始哈希、v003 代理、12 布局耦合 DC、Dowell L1、KiCad 研究板 DRC、Xie 2026 复现、清理工具。
- **PARTIAL（真实但范围受限/未闭环）**：
  - FEMM 2-D AC：全部为孤立 2-D 研究 coupon（无磁芯/窗口/过孔/端接/3-D/热）；网格收敛只做单箔 400 kHz 2 case 铜网格（双箔/多层/100 kHz/薄箔未覆盖）；空气盒只 4 case×3 盒；多层绝对值比 Dowell 低 16–30% 的归因未场验证；**未进入 DB/代理/优化**。
  - Maxwell 3-D：单块 4 频点 `UNVERIFIED_LIVE`、双箔 2 频点 20% 容差内、2via 单频点 `UNVERIFIED_LIVE` + V0.1.5 多频/多档 campaign `FAILED`；仍无多频/多档网格 via、无 DC 锚点/端子功率平衡、无绕组/磁芯/焊盘/反焊盘/热；`planar3d_runner` 仅 dry-run（4P4S 计划，executed=False）。
  - 代理模型：仅 v003（固定 0 V DC 2D、固定几何/材料参数、VERIFY2 5 点同族 KI-02、恒定特征 KI-05、不确定度未校准）；耦合/AC/L3 无新模型；OOD 仅 1 族。
  - 核心材料/文献：41 行材料注册软件加固 + 6 示例，但材料参数未实验校准、未接入损耗预算/热/代理；20 条文献基准全部 `CURATED_NOT_REPRODUCED`（仅 1 条可立即 L0 复算）；OA/GitHub 数据 `UNVERIFIED` 未人工整理。
  - 系统级/EDA：PLECS 仅传输与加载验证，无波形；KiCad 仅研究 coupon。
- **UNVERIFIED / BLOCKED**：
  - Maxwell 2via 绝对 R_ac 可信度（无 DC/低频锚点、无多档网格、无端子功率平衡、峰值约定未在 via 上复验、R_ac/R_dc_naive=0.962 的解释仍待 DC 锚点；解析复核 1-D 改进参照 2.41788 mΩ vs 2.41633 mΩ（−0.06%）只是尺度自洽，非校准基准）。
  - PLECS LLC16K 波形/损耗/效率/稳态（两次 simulate 服务端超时，无结果；模型启动/步进开销极大，盲目加时可能仍无效）。
  - 多层 FEMM 绝对 F_R 低于 Dowell 的物理归因；双箔/多层 2-D→3-D 端接修正；100 kHz 单箔 +4.105% 残差来源。
  - 托管 CI run `52302303499` 结果（本机无 `gh`、API 404、仓库无日志）。
  - GitHub scratch 0.29 MB 清理明细（无清单）；v015 文献页码/引文/PDF 哈希的独立回页复核（未打开 Zotero/PDF）；材料参数物理正确性；被删原始求解器文件内容（仅清单可核）。
- **FAILED（如实保留）**：
  - Maxwell via validation campaign `FAILED`（3/4 case 在 `analyze` 失败：`3dedy` 异常终止 ×2、`Memory allocation error` ×1；无网格/频率收敛，无 400 kHz via 数据）；
  - 独立 Maxwell via 校验器 `overall FAILED`（2 文件：V0.1.4 `UNVERIFIED_LIVE`、V0.1.5 `FAILED`；0 VERIFIED）；
  - PLECS `simulate` 两次 `FAILED_RPC_SIMULATE`（fault -34000，75 s/45 s）；物理验证 `UNVERIFIED`；
  - 历史既有：Maxwell `artifacts/maxwell_v012` 主校验 summary 仍 `FAILED`（1 VERIFIED/3 FAILED/4 UNVERIFIED；V0.1.5 未改）。
- **NOT_RELEASED**：任何 PCB 制造、800 V/高压绝缘、热、局放、安规、EMC、样机加电、制造发布均未做；L4 计划文档明确 `PLAN_ONLY / NOT_EXECUTED / NOT_RELEASED`。

### 4.2 主观成熟度评估（明确标注：主观判断，不是测量值）

> 下表评分与百分比是审计者依据第 3 节证据的主观加权判断，用于传达“还差多远”，不是客观测量或精确进度指标。

| 能力维度 | V0.1.4 评分 | **V0.1.5 评分（0–10）** | 变化依据 |
|---|---:|---:|---|
| 证据链/审计/清理/可复现记录 | 8.5 | **9.0** | 628/628 快照清单、6/6 独立审计、1090 测试、+521 MB 逐文件哈希清理、失败证据（Maxwell FAILED、PLECS TIMEOUT）完整落盘；扣分：new_data_summary 未更新、V01-20 仍写 FEMM AC “NOT_RUN”、README PLECS 行滞后、GitHub scratch 0.29 MB 无清单、托管 CI 无留痕 |
| 软件架构/协议/Schema/离线测试 | 8 | **8.5** | 离线子集 38→52 模块、642→998 条；核心材料边界修复含 10 新测试；扣分：module_contracts 仍写 15/202、模块表 unknown 桶、清单依赖 Windows 行尾且 CI 不校验、Linux CI 结果未落盘 |
| L0/L1 解析与 DC 2D 数据工厂 | 5.5 | **5.5** | 核心材料注册与示例更稳健（+1 维度小幅质量提升），但数据工厂/DB/代理未变（82 条，单一几何族/固定参数） |
| 耦合 DC 2D 研究 | 3.5 | **3.5** | 无变化（12 布局 0/12 满足 0.25 W，未重训代理） |
| 2-D AC（FEMM） | 3.5 | **5.0** | 单箔 18 点 → 双箔邻近（与 Maxwell 3D 差 1.5%/4.0%，44 检查）+ 4 档铜网格收敛 + 4 层 block/interleaved 趋势 + 空气盒敏感性；仍无磁芯/过孔/端接/3-D，未入 DB/代理 |
| 3-D AC（Maxwell） | 3 | **3.0** | 多频/多档 campaign 真实执行但 FAILED（3 必需 case 失败；仅可选精确复现）；诚实负结果提升可信度但物理覆盖未增加；整体 via 仍 UNVERIFIED_LIVE / FAILED |
| 系统级（PLECS）与波形耦合 | 1 | **1.5** | RPC 从不可达变为可达，load/close 真实成功，但 simulate 两次服务端超时无波形；仍无任何电路仿真结果 |
| 磁芯损耗/热/绝缘/EMC/机械 | 1.5 | **2.0** | 核心材料温度边界/重叠/缺口/单点诊断修复 + 6 示例 + 新增热/漏感/温升类 curated 基准；仍无热/绝缘/EMC 模型、无实验校准，材料未接入损耗预算 |
| L4 实测校准/制造发布 | 0 | **0.5** | 仅形成 L4 低能量验证计划文档（PLAN_ONLY），DB L4=0、无任何测量；0.5 只反映“有可评审计划” |

- **整体相对“完整自动平面变压器设计平台”**：**主观约 25–30%**（V0.1.4 为 22–27%，上调约 2–3 个百分点）。分解：**证据/软件基础设施约 68–74%**（V0.1.4 65–72%）；**物理/多物理设计与闭环约 13–18%**（V0.1.4 12–17%）。
- **依据**：V0.1.5 的增量主要在“AC 2-D 证据从单箔扩到双箔/多层/网格/空气盒并与 Maxwell 3-D 做定量对照”“把 Maxwell via 多频/多档失败与 PLECS 超时如实落盘”“核心材料边界与文献/外部数据补充”；这些让 2-D AC 子维度从 3.5 升到 5.0，但 **没有新增任何一个经过多档网格/多频验证的 3-D 模型，没有 PLECS 波形，没有 L4 实测，没有热/绝缘/EMC 闭环，没有 AC/耦合代理，也没有从规格到优化到 EDA 的自动设计链路**；全部新求解结果仍未进入数据库/代理/优化，故物理闭环仅小幅上调，整体距“完整自动设计平台”仍约七成以上。

### 4.3 相对 V0.1.4 改变了什么

1. **FEMM 2-D AC 从单箔扫描扩展到双箔邻近/多层/网格/空气盒**：双箔每片 R_ac/R_dc 与 Maxwell 3-D 双箔仅差 +1.48%/−3.99%（44/44 检查）；单箔 4 档铜网格最细两档 0.150%/0.260%；4 层 block vs interleaved 方向与 Dowell 一致（−62.2%/−64.1%），但绝对值比 Dowell 低 16–30%（记录为开放边界推断）；空气盒最大影响 0.859%，宽度趋势在 3 盒保持。物理覆盖面与自身校验显著强于 V0.1.4。
2. **跨模型对照从 2 点变 4 点并明确排除不可比项**：FEMM vs Maxwell 4 匹配点 max 4.105%、mean 2.488%，50 个不可比配对显式 `comparable=False`；Dowell/对称 1-D vs 18 点扫描给出完整分布（10/18 括号内、8/18 高于两者），并诚实保留“本固定网格观察非通用规则”。
3. **Maxwell 3-D 2via 多频/多档验证诚实失败**：真实 AEDT 执行 4 case（~838.6 s），3 必需 case 在 `analyze` 因 `3dedy` 异常终止/`Memory allocation error` 失败，可选 100 kHz 粗网格精确复现 V0.1.4（R_ac=2.416328138 mΩ, rel diff 0）；独立校验器维持 `FAILED`（v014 `UNVERIFIED_LIVE`），89 文件/268.63 MB 哈希清理。**意义在于把“单点未验证”升级为“有明确失败证据与复现锚点”，而不是通过验证。**
4. **OOD 门禁首次用未见几何族真实 FEMM 检验**：`r4_staggered`（n_rows=4）被特征域（outside_z=1.462）与原始参数域双重拒绝并回退真实仿真（K=1.329260；硬预测 +7.593% 仅观察），证明门禁在该族有效（仅 1 族）。
5. **PLECS 从“端口不可达”到“传输可达但仿真超时”**：`plecs.get` HTTP 200 应用层 fault、`load`/`close` 成功，`simulate` 两次返回服务端 `-34000` 超时（75 s/45 s）且无波形；源模型未改、临时副本已清理。阻塞原因从“RPC 配置未开”转为“模型/求解设置在该运行时限内无法完成”。
6. **核心材料模块边界加固**：Ferroxcube 多项式实现方温度边界 `[-40,200] °C`（非厂商声明、可覆盖）、3C98 overlap 警告、3F4 单点延伸段警告、3F36 1 Hz 缺口诊断、3F4 B 下界推断提示；测试 36→46；6 个计算/外推/拒绝示例；数据集未改。
7. **文献/外部数据继续扩充**：curated 再 +10 条（20 条/16 来源，全部未复现）、OA 6 篇/48 未整理片段、25 仓库筛查→4 宽松源/114 条未验证外部参考（无 via 3D FEM）；数据集 14/717/79 → **25/902/84**。
8. **工程化**：版本 0.1.4→0.1.5；清单 542→628（+86 文件）；测试 723→1090（skip 5→9）；离线模块 38→52、642→998；提交历史含 0bcb794 Linux 可移植性修正；清理 +521 MB。**未改变**：SQLite 82 样本、v001/v002/v003 状态与指标、FEMM 耦合 DC、L4=0、无热/绝缘/EMC、无生产级 3-D/AC 模型、无制造放行。

### 4.4 仍然 UNVERIFIED / FAILED / 缺失（按主题）

| 主题 | 状态 | 说明 |
|---|---|---|
| Maxwell 3-D 2via 多频/多档 | **FAILED（如实）** | 3 必需 case 在 analyze 失败（3dedy 异常终止 ×2 + memory allocation error ×1）；仅可选 100 kHz 粗网格精确复现；无 400 kHz、无网格/频率收敛；低内存仅为推断非证实 OOM |
| Maxwell via 校验 | **FAILED** | 0 VERIFIED / 1 UNVERIFIED_LIVE（v014）/ 1 FAILED（v015）；无 DC/低频锚点、无端子功率平衡、峰值约定未在 via 复验、R_dc_naive 非验证 |
| Maxwell 3-D 变压器/绕组 | **缺失 / dry-run** | 仅单块/双箔/2via coupon；planar3d 4P4S block/interleaved 仅 dry-run 计划（全部 executed=False） |
| FEMM 2-D AC | **VERIFIED_LIVE_AC（范围窄）** | 单箔/双箔/4 层 2-D 孤立 coupon；网格收敛只单箔 400 kHz 2 case 铜网格；空气盒只 4 case×3 盒；多层绝对值低于 Dowell 的开放边界解释未场验证；未入 DB/代理 |
| PLECS | **FAILED(TIMEOUT) / UNVERIFIED** | RPC 传输与 load/close 可达；两次 simulate 服务端超时无波形；无损耗/效率/稳态/物理验证 |
| L4 实验 | **缺失（仅计划）** | DB L4=0；`docs/workflows/l4_validation_plan_v015.md` 为 PLAN_ONLY；无测量/温升/阻抗曲线/制造偏差/校准 |
| 热/绝缘/局放/EMC/机械 | **缺失** | 无模型/数据/测试；仅有热/温升/漏感类 curated 基准（未复现）与核心损耗材料注册（未接入预算/热） |
| 代理模型 | **受限（未变）** | 仅 v003 固定 0 V DC 2D；VERIFY2 5 点同族（KI-02）、固定参数（KI-05）、不确定度未校准；无耦合/AC/L3/多保真模型；OOD 仅 1 族 |
| 核心材料/文献基准 | **软件/溯源已整理；复现缺失** | 41 行材料未校准、未进入损耗/热/代理；20 条基准全部 `CURATED_NOT_REPRODUCED`（1 条可立即 L0 复算）；OA/GitHub 数据未整理 |
| 证据集成/口径 | **部分滞后** | new_data_summary 未覆盖 V0.1.5；V01-20 仍写 FEMM AC NOT_RUN；README PLECS 行与 module_contracts CI 数字滞后；托管 CI 结果与 GitHub scratch 清单缺失；清单 Windows 行尾耦合 |
| 设计生成/制造 | **缺失** | 仅研究 coupon + DRC；无完整叠层/磁芯/绕组几何、多目标优化闭环、Gerber/制造发布 |

---

## 5. 按优先级的下一步建议（8 条）

> 排序原则：先把已暴露的求解器阻塞（Maxwell 内存/细网格、PLECS 步进超时）用可控预算变成“可判定”的少量成功或明确不可行结论；同时把 V0.1.5 新增 AC 证据结构化入库、建立独立 AC/耦合代理目标；随后补 L4/热/绝缘与文档债务。硬件始终 NOT_RELEASED；任何 AEDT/PLECS 实跑需显式授权、限时与清理清单。

1. **P0 — 解除 Maxwell 2via 内存/细网格阻塞，补 DC 锚点与端子功率平衡（把 FAILED 变成可判定）**
   - 现状：`400k_coarse`、`100k_fine`、`400k_fine` 均在 `analyze` 失败，仅 `100k_coarse_repro` 成功；可用内存 2.7–3.9 GB 是相关推断而非证实 OOM；无 400 kHz、无多档网格、无 DC 锚点。
   - 动作：先释放工作站内存/关闭其他 AEDT 进程；在粗网格上降低峰值内存（降低 max elements、提高初始网格质量、关闭不必要的场输出/高精度设置），一次只跑一个 case 并保留 timebox 与失败即停；优先拿到 `100k_fine` 与 `400k_coarse` 至少一个新增有效点；加入低频/DC（0.1/1/10 kHz 或 DC conduction）锚点对照解析 R_dc 并复核 `assign_current` 峰值约定；补端子电流积分或功率平衡；记录每 case 可用内存快照与 AEDT 错误文本。不要为通过而放宽校验器判据（当前要求 100/400 kHz + ≥2 网格档）。
   - 验收证据：至少 100 kHz coarse+fine 与 400 kHz coarse 的真实 SOLVED（含 `.sd` SolidLoss/R_ac/单元/pass/能量后验）；网格变化 ≤5%、DC 锚点误差表、功率平衡后验；若仍失败，给出有界的资源/设置边界结论并保持 FAILED。注：本轮观察到并行 V0.1.6 已在 `scripts/run_maxwell_via_validation.py` 加入内存门控/失败即停的未提交改动（observation，未评估）。
2. **P0 — 让 PLECS 出第一个有界波形，或证明该模型在当前求解设置下不可行**
   - 现状：RPC 传输/load/close 可用，但 0.475 s 全窗口 75 s 超时、5 ms 局部窗口 45 s 也超时，说明瓶颈在模型启动/步进开销（radau/MaxStep 2e-7 级别）而非窗口长度本身。
   - 动作：在用户批准下对临时副本评估更轻的求解设置（最大步长/求解器/容差/输出点数），或先用极小测试模型（仅一个开关周期或纯 LC）测启动/步进开销基线；仅当能在授权时限内完成才继续 LLC16K；记录每次尝试的 solver 设置、elapsed、fault、临时副本哈希与清理。不得改注册表/首选项或终止用户进程。
   - 验收证据：至少一个带哈希的紧凑波形 CSV/JSON（含步长/求解器/工况/源模型 SHA-256 未变）与 RMS/损耗提取；若仍超时，形成“在该机器/模型设置下不可行”的量化证据（耗时 vs 步数/窗口），从待办中明确降级。
3. **P0/P1 — 把 V0.1.5 新 AC 证据结构化入库并定义独立 AC/L3 数据层级与代理目标**
   - 动作：将 FEMM 双箔/多层/网格/空气盒与 Maxwell 2via（无论最终通过与否的失败/复现行）以带 tier 标签（L2_FEMM_2D_AC、L3_MAXWELL_3D）的只读记录进入结构化库/清单（不得混入 L2 DC 固定 0 V 训练集）；为 AC 目标（如双箔/多层 F_R 或 R_ac/R_dc）单独建模型版本、数据划分与域（几何/频率/厚度/间隙/层数），先从纯 2-D FEMM 数据/解析特征做基线，再逐步加入 L3 锚点；旧 v003 保留不重训。
   - 验收证据：新 DB 记录/版本化数据文件、与 DC 目标隔离的 schema/测试、至少一个 AC 代理的独立 held-out 评估（含 OOD 回退），且不声称生产级。
4. **P1 — 深化 FEMM 2-D AC 到更接近真实绕组的几何：多层网格收敛、双箔/多层 100 kHz 网格噪声、磁芯/窗口与间隙扫描**
   - 动作：对双箔和多层（block/interleaved）补代表 case 的多档铜网格（+空气网格/盒）收敛；补 0 Hz/低频锚点；给 4 层扫描补 0.35 mm/0.1 mm 厚度或不同层数/间距，量化 FEMM 绝对 F_R 低于 Dowell 的幅度随开放边界/盒宽变化；可选加入有限磁导率磁芯/窗口或邻近导体，检验“开放边界导致低于 Dowell”的归因；与 Maxwell 3-D 在可匹配几何上做 2-D→3-D 端接修正分析。
   - 验收证据：各研究 JSON 含网格收敛表/盒子敏感性/检查计数与清理清单；多层绝对偏差归因有对照数据或明确保持推断；结果仍不进入生产 AC 适配器，除非定义独立层级与验证门。
5. **P1 — 执行 L4 低能量测量（先过安全/工程审查，用户明确授权后）**
   - 动作：按 `docs/workflows/l4_validation_plan_v015.md` 先做一个最低风险 coupon（如单箔/双箔 4 线 DC + 4 线对 AC 100/400 kHz，可选温升），采用低电压/限流/低能量；实现/跑通 `MeasurementResult` 入库（仪器、夹具、温度、重复次数、不确定度、原始数据哈希）；对 L0–L3 同工况做误差归因。
   - 验收证据：L4 数据条目（DB L4 >0）、不确定度预算、L0–L3 vs L4 偏差表；任何测量不自动授权硬件放行，样件仍 NOT_RELEASED；800 V+ 与高压绝缘测试不在本轮低能量范围。
6. **P1 — 核心材料与文献基准从“数据/警告”走到“可追溯复现+接入”**
   - 动作：用 `analytical/core_loss.py`/`core_materials.py` 复算 Fineline 单孔热阻 193 K/W（唯一标为可立即 L0 复现）并记录误差/假设；对 Dixon 3F35 做单位/体积 sanity；对 N87 200 mT 等不可复现/外推点明确拒绝或补采厂商行；把 41 行材料以显式 material+temperature+record_id 方式接入 BENCHMARK 类铜损+磁芯损耗示例预算（带全部 warnings/边界），但不把厂商典型值当设计放行值；将 20 条 curated 基准逐条标出“已复现/部分 sanity/不可复现原因”，避免长期停留在未复现。
   - 验收证据：复现记录（输入、公式、误差、缺口）、含磁芯损耗的示例预算 JSON、材料边界测试；不达标者保持未复现。
7. **P2 — 热/绝缘/EMC 最小原型与契约扩展（先把研究级最小模型建起来）**
   - 动作：基于铜损（Dowell/FEMM）+ 磁芯损耗（core_materials）建立集总热网络或 1-D/2-D 热原型（含铜电阻温度反馈），先用 193 K/W、Shen 0.25 mm 热最优孔径与热基准做 sanity；建立 PCB 层间/过孔/异网络/磁芯-绕组爬电与电气间隙的参数化研究级规则检查（非安规认证）；EMC 先列寄生电容/共模路径清单与测量计划。
   - 验收证据：热原型代码与测试、温升示例/限制说明、绝缘规则检查报告（全部研究级）。
8. **P1/P2 — 清理口径/文档债务并补齐可移植的证据留痕（低成本、高可信度）**
   - 动作：重新生成 `new_data_summary`（现过期，未含 V0.1.5）；修正 `README.md` PLECS 旧行、`module_contracts.md` “15 模块 202 测试”、`V0_1_validation.json` V01-20 的 FEMM AC “NOT_RUN” 字段与 V01-10 capability 字段口径；为交付清单确定跨平台行尾规范（`.gitattributes` 或 LF 归一化哈希）并让 Linux CI 能校验真实清单；把 V01/`test_log` 模块表 `unknown` 桶修好；把一次托管 CI 运行日志/run ID 落盘 `artifacts/validation/`；为 GitHub scratch 0.29 MB 等清理补逐文件哈希清单或删除该未证实数字；补充 `datasets_validation` 中 2 个 `.tab` 文件的说明。
   - 验收证据：重新生成的报告/validation/manifest（哈希自校验）、`audit_delivery.py` VERIFIED、Linux 离线子集与清单校验在 CI 可重复通过并留痕。

> 说明：更长期的“完整设计平台”还缺：完整平面变压器叠层/磁芯/绕组/过孔/端接几何生成与 EDA 导出（Gerber/STEP/原理图）、多目标多保真优化（损耗/面积/温升/漏感/成本/绝缘）、经多档网格/多频/实验校准的生产级 L3/AC/热模型——这些应在上述 1–7 产出可验证数据后再排期，当前不宜宣称接近完成。

---

## 6. 口径与文档债务清单（本轮观察）

1. **清单行尾/平台耦合（中）**：`DELIVERY_MANIFEST.json` 的 SHA-256 基于 Windows 工作树字节（大量 CRLF），无 `.gitattributes`；用 `git show HEAD:` LF blob 重算 184/628 不匹配；Linux CI 检出为 LF，`run_ci_checks.py`/离线测试不校验真实清单哈希（`test_audit_delivery` 仅查存在并用临时夹具测试逻辑），因此清单的“自校验”只在 Windows 本机成立。并行 V0.1.6 一旦改动任意受控文件，工作树即刻 623/628（当前实测），说明清单对在途编辑脆弱。
2. **`new_data_summary.md` 过期（中）**：manifest 内 `artifacts/validation/new_data_summary.md`（25,917 B）生成时间 2026-12-28T05:39:07Z（V0.1.4 时期），38 项；全文 **0 次** `via3d`/`v015` 命中，未列 V0.1.5 的 Maxwell via validation、FEMM 四项研究、跨模型对比、OOD、curated v015/OA/GitHub 数据；README 仍把它列为 “New data summary”。
3. **README 旧表行未同步（低）**：`README.md:20` 的 PLECS 行仍写“live RPC probe **BLOCKED** (port 1080 not listening; no config/process changed)”，与同文件 V0.1.5 行/章节（端口可达、load/close 成功、simulate 超时）矛盾。
4. **`docs/interfaces/module_contracts.md:144` 过期（低）**：仍写离线子集“15 模块 202 测试”，实际 52 模块/998 条（同文档 roadmap 历史行可理解，但契约行是当前口径）。
5. **`V0_1_validation.json` V01-20 字段滞后（中）**：`measured.femm_ac_eddy_current` 仍为 `"NOT_RUN / NOT_SUPPORTED_BY_FEMM_CURRENT_FLOW; only DC 2-D current-flow was executed; AC/3-D copper-loss solver not run"`，与 V0.1.3 起的 FEMM 2-D AC 探针、18 点扫描及 V0.1.5 四项 AC 研究矛盾（该项整体 UNVERIFIED 的意图是生产级 AC/3D/PLECS/L4/制造，但该字段会误导为“从未跑过 FEMM AC”）。V01-10 用 capability 探针 `maxwell_live=False/plecs_live=False` + 外部队列 `external_*` 的拆分口径合理，但字段命名仍易误读，建议加注释/字段名区分 capability 与 live evidence。
6. **测试模块表 `unknown` 桶（低）**：`V0_1_validation.json.tests.modules` 把 3 条 docstring 输出型测试归入 `unknown`（passed 3），使 52 个离线模块显式相加为 996（989+7）而非 998；需将 `test_femm_ac_foil_scan` 1 条、`test_validate_maxwell_results` 1 条归回离线（998），`test_kicad_integration` 1 条归回非离线。
7. **“52 模块 / 998 测试”口径（低）**：998 来自本地 Windows 完整日志的离线模块计数（991 通过 + 7 opt-in FEMM skip）；托管 Linux 基础依赖环境有额外 host-dependent skip（如 PyAEDT API、sibling PLECS 模型、Zotero 本地库等），实际 `tests executed` 可能不同；仓库内没有 Linux CI 运行日志可对照。
8. **清理数字中的 GitHub scratch 0.29 MB（低/unknown）**：README 与报告称“GitHub 下载临时目录 0.29 MB 由主会话收尾清理”，但仓库内未找到对应逐文件大小/SHA-256 清单（`git grep` 仅命中 README/报告文字），其余 8 项共 521.10 MB 均有清单可算。建议补清单或删除该数字。
9. **数据集警告口径变化（低）**：84 warnings 的构成为 68 `duplicate_doi` + 13 `absolute_path`（MKF v013 遗留）+ **3** `unsupported_file_type`（`TestWindingLosses.h` + FBW 两个 `.tab`）；v014 为 79（65+13+1）。`datasets/external/planar3d/sources/FBW-open/*.tab` 作为源文件保留但未被验证器做模式校验，报告/README 只提“0 failures/84 warnings”未说明此细节；验证器报告文件名仍为 `datasets_validation_v013.json`（历史名，覆盖 v015 数据）。
10. **文献“16 来源”口径（低）**：20 行按 `source_url`/`title`/`pdf_sha256` 均为 16 个唯一来源；按 DOI 仅 12 个唯一（部分来源无 DOI 或多行共享），对外引用“16 来源”时应注明按 URL/标题/PDF 哈希计数。
11. **PLECS 探针状态措辞（低）**：`rpc_transport_probe_v015.json` 自身 `status=UNVERIFIED/RPC_PROBE_UNVERIFIED`（严格判据要求非 fault 结果），其“传输可达”结论来自 `assessment` 文本（HTTP 200 应用层 fault 证明服务执行请求）；summary 文件引用 `probe_summary_sha256`/`plan_v015_sha256`，阅读时需区分“传输/加载成功（VERIFIED_LIVE）”与“仿真成功（FAILED/UNVERIFIED）”。
12. **多行/宿主路径小项（低）**：`maxwell_via_validation_summary.json.inputs[].path` 与 `independent_audit.json.root` 等嵌入 Windows 绝对路径（跨机器不可复现字节）；`femm_ac_probe/*_v015.json` 部分 `raw_cleanup.temp_root` 用 `D:\Temp\...` 字面路径（而 via/OA 用 `<TEMP>` 占位）。不属于 datasets 清单规则，但影响跨平台哈希/隐私一致性。
13. **docs/reviews 历史文件**：`v014_progress_audit.md` 仍引用旧 CI run `52235345724` 与本机旧结论（历史文档，应保留原文）；本轮未改。

---

## 7. 本次审计未复核项与证据边界

- **版本绑定**：全部结论绑定 `HEAD=0bcb794` 且审计开始时干净工作树。审计期间并行 V0.1.6 对 5 个已跟踪文件的修改与 41 个未跟踪条目不属 `0bcb794`、不在 628 清单、未被本审查读取/运行或评价；若其后续提交为新修订，清单哈希/测试数/报告/CI 状态需重新生成并复核。当前工作树 623/628 不匹配完全由并行修改造成。
- **未重跑**完整 unittest / `run_ci_checks.py` / `validate_datasets.py` / 任何求解器：1090 项测试、52/998 离线口径、25/902 数据集结论来自保存日志与 JSON 的解析核对；仅 `tests.test_core_materials`（46 项）与核心材料只读探针由本轮重跑。Maxwell/FEMM 数值仅从紧凑 JSON 读取并做算术/归属/范围复核（他处没有原始 `.aedt/.fem/.ans`，无法独立重算 FEM）。
- **原始文件不可核对**：清理清单的字节/文件数/哈希字段可复算，但被删内容不可恢复；GitHub scratch 0.29 MB 仅文字记录（unknown）。
- **托管 CI 状态 unknown**：无 `gh`，未认证 API 404，仓库无 run 日志；CI run `52302303499` 双版本成功无法独立确认。可确认的只是工作流矩阵、52/998 离线口径、`0bcb794` 的 Linux 可移植性修正与本地 `origin/main` push 记录。
- **未打开 Zotero/PDF/外部源**：curated 20 条与 OA 48 条、planar3d 114 条的页码/引文/PDF 哈希/上游值均未独立回原文件或联网复核，沿用其 provenance 标注（全部非“已验证设计数据”）；41 条 Steinmetz 参数的物理正确性未复核，仅验证模块边界/警告/示例行为与数据集字节未变。
- **主观评分**：§4.2 的 0–10 分与 25–30% 等百分比均为审计者主观加权判断，不是测量值；任何硬件/制造/绝缘/热/安规/EMC 结论保持 **NOT_RELEASED**。

---

## 附录：核心证据路径索引

| 证据 | 路径 |
|---|---|
| 本轮复核脚本/输出（仓库外） | `D:\Temp\19863\opencode\v015_audit_scan_a..g.py`、`v015_audit_ci_counts.py`、`v015_audit_manifest_head.py`、`v015_audit_core.py` 及对应 `*_out.txt` |
| 交付清单与自校验 | `artifacts/DELIVERY_MANIFEST.json`、`artifacts/validation/delivery_manifest_verification.json` |
| 动态验收与已知问题 | `artifacts/validation/V0_1_validation.json`、`artifacts/V0_1_RUN_REPORT.md` |
| 独立交付审计 | `artifacts/validation/independent_audit.json`、`scripts/audit_delivery.py` |
| 测试/CI | `artifacts/test_log.txt`、`.github/workflows/ci.yml`、`scripts/run_ci_checks.py` |
| 数据库与模型 | `databases/simulation_factory.sqlite`、`artifacts/models/via-coupon-kgeom-dc/v003/evaluation*.json`、`ood_family_check_v015.json` |
| Maxwell via validation（V0.1.5） | `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`、`artifacts/validation/maxwell_via_validation_summary.json`、`scripts/run_maxwell_via_validation.py`、`scripts/validate_maxwell_via_results.py`、`docs/research/via_3d_result_review_v015.md` |
| FEMM AC V0.1.5 四项研究 | `artifacts/data_factory/femm_ac_probe/{two_foil_proximity,mesh_convergence,multilayer_scan,airbox_sensitivity}_v015.json`（及同名 `.md`） |
| 跨模型对比 | `artifacts/validation/ac_model_comparison_v015.json`、`dowell_vs_femm_ac_scan_v015.json`（及 `.md`） |
| 核心材料 | `src/planarmag/analytical/core_materials.py`、`artifacts/analytical/core_loss_examples_v015.json`、`tests/test_core_materials.py`、`datasets/core_loss/steinmetz_parameters_v013.jsonl`、`docs/reviews/core_materials_audit.md` |
| 文献/外部数据 | `datasets/literature/curated_benchmark_points_v01{4,5}.jsonl`、`oa_benchmark_*_v015.*`、`datasets/external/planar3d_benchmarks_v015.json`、`datasets/external/planar3d/`、`artifacts/validation/datasets_validation_v013.json` |
| PLECS | `artifacts/plecs_live/{rpc_transport_probe_v015,llc_sim_plan_v015,llc_sim_live_attempt_summary_v015,llc_sim_run_v015,llc_sim_run_partial_v015}.json`、`scripts/run_plecs_llc_sim.py` |
| 子代理记录 | `artifacts/validation/subagent_audit_v015.json` |
| L4 计划/文档 | `docs/workflows/l4_validation_plan_v015.md`、`docs/research/benchmark_reproducibility_v015.md`、`docs/research/github_planar3d_data_v015.md` |
