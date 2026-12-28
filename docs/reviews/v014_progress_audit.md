# V0.1.4（8b717ac）进度与成熟度独立审查

- 审计对象：`PlanarMag-Design-OS` 当前 `HEAD` = `8b717acacb6681e805f0af288eda786bd7eeb86c`（`main`，提交时间 2026-12-28 13:55:46 +0800，标题 `Fix remaining Linux CI portability checks for V0.1.4 artifacts`）。父提交链：`c3e109f`（13:52:26，`Fix Linux CI portability for V0.1.4 artifact tests ...`）→ `4ec9bb9`（13:48:03，`PM-DOS V0.1.4: Maxwell-FEMM AC cross-check, real Maxwell 3D via coupon, FEMM AC foil scan, core-material registry, curated literature benchmarks`）。
- 审计时间：2026-12-28 20:10–20:30（+08:00，UTC 12:10–12:30 区间）。
- 审计方式：**只读独立复核**。未修改任何已有代码/数据/文档，未运行任何求解器（FEMM/Maxwell/PLECS/KiCad），未重跑 unittest 或 `run_ci_checks.py`，未执行 `git commit/push`；Python 一律 `-B`，SQLite 以 `mode=ro` 只读 URI 打开；复核脚本与输出只留在仓库外 `D:\Temp\19863\opencode\v014_audit_scan.py`、`v014_audit_scan_out.txt`、`v014_audit_tests.py`、`v014_audit_tests2.py`。仓库内唯一新增文件是本 Markdown。
- 证据标签：**observation** = 本轮实际读到的文件/命令输出；**inference** = 由观察推导；**unknown** = 本轮无法取得或未复核。
- 硬件/制造状态：**NOT_RELEASED**（本轮未发现任何相反证据）。
- **版本绑定提示（observation）**：审计开始时（约 20:10 +08:00）`git status --porcelain=v1` 为 0 行，工作树干净；审计期间并行会话持续写入 **V0.1.5 未跟踪文件**：20:24 首次出现 7 个（`artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json`、`docs/research/ood_family_check_v015.md`、`scripts/run_ood_family_check.py`、`scripts/extract_oa_benchmarks_v015.py`、`scripts/run_femm_ac_airbox_sensitivity.py`、`scripts/run_femm_ac_two_foil.py`、`tests/test_ood_family_check.py`），至 20:33 复核时已增至 **24 个非本审计未跟踪文件**（含 `artifacts/data_factory/femm_ac_probe/{airbox_sensitivity,two_foil_proximity}_v015.json`、`artifacts/analytical/core_loss_examples_v015.json`、`artifacts/plecs_live/llc_sim_plan_v015.json`、`docs/research/via_3d_result_review_v015.md`、`docs/workflows/l4_validation_plan_v015.md`、`scripts/run_femm_ac_mesh_convergence.py`、`scripts/run_femm_ac_multilayer.py`、`scripts/run_maxwell_via_validation.py`、`scripts/run_plecs_llc_sim.py`、`scripts/run_core_loss_examples.py`、`src/planarmag/solvers/maxwell/planar3d_runner.py` 等，数量仍在增长）。它们**全部不属于 `8b717ac`**、未入 542 文件清单（末段复核 542/542 仍全部匹配）、未被本审查读取、运行或纳入任何结论；`datasets/literature/curated_benchmark_points_v015.jsonl` 在本轮检查时**不存在**。本报告全部结论绑定到审计开始时干净工作树的 `8b717ac`；受控文件（tracked）在末段复核时仍无修改（`git diff --stat` 为空）。

---

## 1. 结论摘要

**总体判断：V0.1.4 在“证据基础设施 + 真实求解覆盖广度”上继续扎实前进，并诚实解决/解释了 V0.1.3 最大的物理疑点（Maxwell 单铜板对 1-D 偏差）；但多物理闭环与设计自动化主干几乎未动——新数据仍停在紧凑 JSON 证据层，未进入数据库、代理模型、损耗/热/系统闭环。相对“完整自动平面变压器设计平台”主观约 22–27%（V0.1.3 为 20–25%）。**

| 审计维度 | 结论 | 关键观察（均为 observation，另有标注除外） |
|---|---|---|
| Git/版本/工作区 | **VERIFIED** | `HEAD=8b717ac`，`origin/main` 指向同一提交（reflog `update by push`）；`pyproject.toml` 与 `__init__.py` 均为 `0.1.4`；审计开始时 `git status` 0 行，末段出现并行未跟踪 v015 文件（见版本绑定提示） |
| 交付清单/哈希自校验 | **VERIFIED** | `artifacts/DELIVERY_MANIFEST.json`（2026-12-28T05:55:38Z）**542** 条；本轮独立重算 **542/542 存在，SHA-256 与字节数全部匹配**，0 缺失 0 不匹配；973 个受控文件 = 542 清单 + 428 `artifacts/archive/**`（排除）+ 3 个排除文件（manifest 自身、`delivery_manifest_verification.json`、`independent_audit.json`），无漏项；较 V0.1.3 的 524 条 +18 |
| 独立交付审计 | **VERIFIED** | `artifacts/validation/independent_audit.json`（05:55:39Z）：`overall_status=VERIFIED`，**6/6** 项 VERIFIED（db_integrity、cross_split_duplicates、femm_l2_recompute、model_release_evaluation、delivery_manifest、kicad_drc_consistency），`problem_count=0` |
| 自动测试 | **VERIFIED（仅保存日志）** | `artifacts/test_log.txt`：`Ran 723 tests in 61.289s` / `OK (skipped=5)` = 718 通过 + 5 按设计跳过（全部为 opt-in 真实 FEMM 测试）；本轮未重跑 |
| 离线 CI | **配置/本地子集 VERIFIED；托管运行 UNVERIFIED** | `.github/workflows/ci.yml`：`ubuntu-latest` × Python `3.11`/`3.13`，执行 `python -B scripts/run_ci_checks.py`；脚本列 **38 个离线模块**，保存的完整日志中这 38 模块合计 **642 条**（639 通过 + 3 skip），与 README/AGENTS 一致；提交历史含两次 Linux 可移植性修正（`c3e109f`、`8b717ac`）。**但**仓库内无托管 CI 运行记录，本机无 `gh`，未认证 GitHub API 对私有仓库返回 404 → 任务提示的 CI run `52235345724` 双版本成功**无法在本只读审计中独立确认** |
| 数据库/模型 | **VERIFIED（窄域 DC 2D 研究代理；V0.1.4 未改动）** | SQLite `integrity_check=ok`；82 samples / 82 runs（L1_DOWELL 24 + L2_FEMM_2D 58）；**L3=0、L4=0**；v001/v002 `CANDIDATE`，v003 `RELEASED_RESEARCH`；v003 TEST n=4 R²=0.998564 / MAPE 0.2276% / max rel 0.3660%，VERIFY2 n=5 R²=0.989194 / MAPE 0.5954% / max rel 1.0931%，TEST/VERIFY2/VERIFY 域覆盖均 100%；V0.1.4 新增 Maxwell/FEMM AC 结果**均未写入 DB** |
| Maxwell 3D ↔ FEMM 2D AC 交叉验证 | **VERIFIED（交叉核对记录；不改变原 Maxwell 状态）** | 5×0.5 mm 同截面：FEMM 2-D R_ac/R_dc=**1.7628/3.3494** vs Maxwell 3-D single block=**1.6933/3.3372** → **+4.11%/+0.37%**；FEMM 9 个 case、40/40 校验通过；两者相对无限宽双面 1-D 均高 +42–51%，支持“有限宽 3-D 边缘电流拥挤”解释。`CROSSCHECK_COMPLETE`（辅助记录） |
| Maxwell 3D 2via 双层铜 coupon | **UNVERIFIED_LIVE（真实求解成功，但仅单频点）** | 100 kHz：`is_solved=true`、2 自适应 pass（137,227→179,101 单元；铜内 31,085 tets）、能量误差 0.0298%、原始 SolidLoss=**0.001208164 W**、R_ac=**2.4163 mΩ**（峰值相量约定）、179,101 elements；R_ac/R_dc_naive=0.9624（仅尺度参考）；无多档网格/DC 锚点/端子电流-功率平衡；40 文件/268.3 MB 哈希后清理，无残留 AEDT 进程 |
| Maxwell 独立校验器汇总 | **FAILED（如实保留）** | `artifacts/validation/maxwell_validation_summary.json`（05:39:07Z，8 个输入文件）：overall **FAILED**，**1 VERIFIED / 3 FAILED / 4 UNVERIFIED**，18 条 problems；双箔仍只在 `--slab-tolerance 0.20` 下验证（100 kHz −19.46%，默认 15% 会 FAIL）；交叉验证 JSON 作为 auxiliary 记 UNVERIFIED，不重判主记录；via3d 不在该校验器输入目录内 |
| FEMM AC 18 组铜箔扫描 | **VERIFIED_LIVE_AC（单箔 2-D）** | 18/18 真实求解通过（w=5/10/20 mm × t=0.1/0.35/0.5 mm × 100/400 kHz）；R_ac/R_dc：100 kHz **1.1720–2.1149**，400 kHz **1.4592–4.1379**；KCL 残差 ≤4.47e-11、功率恒等 ≤4.64e-9；频率单调 9/9；**宽度趋势：窄箔更高 0/12 成立，宽箔更高 12/12 成立**（与预注册假设相反，已如实记录）；固定 0.02 mm 铜网格、无逐 case 网格收敛；36 文件/49.22 MB 清理 |
| 核心材料注册 | **VERIFIED（仅软件行为与数据溯源）** | 模块实测加载 **41 条 / 10 种材料**（3C90/3C94/3C95/3C96/3C98、3F3/3F36/3F4、N87、PC95；Ferroxcube、TDK Corporation、TDK Electronics (EPCOS)）；无默认材料，必须显式材料+温度；越界默认拒绝，`allow_extrapolation=True` 才外推并警告；N87 反推 k、3C90 工作簿与数据手册差异、PC95 拟合偏差、Ferroxcube 非保证值等显式告警；材料物理正确性未复现验证 |
| 文献人工基准 + 数据集 | **VERIFIED（溯源/模式）；模型复现 UNVERIFIED** | `curated_benchmark_points_v014.jsonl` **10 条**，全部 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` / `CURATED_NOT_REPRODUCED`，含 5 类证据（PAPER_EXPERIMENT / PAPER_SIMULATION / PAPER_ANALYTICAL_MODEL / ENGINEERING_TECHNICAL_GUIDE_CALCULATION / ENGINEERING_PRESENTATION）；`datasets_validation_v013.json`：**14 文件 / 717 记录 / 0 failures / 79 warnings**（13/707 + 新增 10 行）。本轮未打开 Zotero/PDF 独立复核页码与引文（unknown） |
| PLECS | **BLOCKED / UNVERIFIED（无变化）** | 端口 1080 未监听，`live_simulation_executed=false`，无 RPC 调用；仅只读静态结构提取（95 组件/70 连接/201 参数） |
| V0.1.4 临时文件清理 | **VERIFIED（记录自洽）；原始文件不可恢复** | 交叉验证 18 文件/29,810,157 B + Maxwell via 40 文件/268,257,419 B + FEMM AC 扫描 36 文件/49,219,197 B = **347,286,773 B ≈ 347.29 MB**；archive 外无 `.aedt/.fem/.ans/.pdf` 残留（仅 148 个历史 `.fec/.anc`） |
| 生产级自动设计能力 | **NOT_RELEASED / 主干仍缺失** | 无多频/网格收敛的 Maxwell 过孔或绕组/磁芯模型；无 PLECS 实跑；无 L4；无热/绝缘/局域放电/EMC；无耦合/AC/L3 目标代理；无制造发布 |

---

## 2. 审计范围与方法

- 读取并交叉核对：`AGENTS.md`、`README.md`、`docs/architecture/status_matrix.md`、`docs/roadmap/roadmap.md`、`docs/reviews/v013_progress_audit.md`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/validation/V0_1_validation.json`、`artifacts/validation/independent_audit.json`、`artifacts/validation/delivery_manifest_verification.json`、`artifacts/validation/maxwell_validation_summary.json`、`artifacts/validation/new_data_summary.md`、`artifacts/validation/datasets_validation_v013.json`、`artifacts/maxwell_v012/ac_crosscheck_femm2d.json`、`artifacts/maxwell_via3d/via3d_live_summary.json`、`artifacts/data_factory/femm_ac_probe/foil_scan_v014.json`、`src/planarmag/analytical/core_materials.py`、`datasets/literature/curated_benchmark_points_v014.jsonl`、`docs/research/curated_benchmarks_v014.md`、`.github/workflows/ci.yml`、`scripts/run_ci_checks.py`、`artifacts/DELIVERY_MANIFEST.json`、`artifacts/test_log.txt`、`.git` 元数据。
- 独立重算（python `-B`，只读）：542 条清单 SHA-256/字节数与受控文件覆盖；SQLite 完整性/计数/模型状态；测试日志解析与 38 离线模块计数；v003 评估指标；交叉验证两频点相对差；via3d 的 R_ac=2P/I² 与清理字节；18 组扫描的频点范围/宽窄趋势计数；`core_materials.load_steinmetz_records()` 实际加载计数；curated 行数与状态；V0.1.4 清理字节合计；仓库 archive 外原始求解器文件扩展名清点。
- 未做：重跑 unittest / `run_ci_checks.py`、调用任何求解器、复算 FEM、打开 Zotero 库或外部 PDF、访问 GitHub 远端（未认证 API 返回 404，`gh` 不存在）。
- 并发说明：审计期间出现的未跟踪 v015 文件（20:24 见 7 个、20:33 增至 24 个，见版本绑定提示）是并行会话产出，未读、未运行、未纳入；本报告唯一写入的仓库文件是本 Markdown（在 `git status` 中与并行未跟踪文件并列可见）。

---

## 3. 实测核实结果

### 3.1 Git、版本与 CI（observation）

- `git rev-parse HEAD` = `8b717acacb6681e805f0af288eda786bd7eeb86c`；`git branch -vv`：`main 8b717ac [origin/main]`；`git rev-parse origin/main` 同为 `8b717ac`；`git reflog show origin/main` 最新记录 `8b717ac refs/remotes/origin/main@{0}: update by push`（前一条 `c3e109f`、`4ec9bb9` 均为 `update by push`）→ **本地观察**：`4ec9bb9`、`c3e109f`、`8b717ac` 均已推送；**unknown**：远端此刻状态（未联网核对）。
- 版本一致性：`pyproject.toml`=0.1.4、`src/planarmag/__init__.py`=0.1.4（与 `V0_1_validation.json.version_info.consistent=true` 一致）。
- 提交时间线（+0800）：`4ec9bb9` 13:48:03（V0.1.4 主增量）→ `c3e109f` 13:52:26 → `8b717ac` 13:55:46；两次后续提交均为 Linux CI 可移植性/慢 runner 修正，改动 10 个文件（含测试、manifest、validation、test_log、SQLite 二进制），未改物理代码。
- **CI 配置（VERIFIED）**：`.github/workflows/ci.yml` 在 `push`/`pull_request`/`workflow_dispatch` 下运行 `ubuntu-latest` × Python `["3.11", "3.13"]`（`fail-fast: false`，15 分钟超时），仅 `pip install -e .` 后执行 `python -B scripts/run_ci_checks.py`，不调用本机求解器。
- **离线子集（VERIFIED，保存日志口径）**：`scripts/run_ci_checks.py` 的 `OFFLINE_TESTS` 显式为 **38 个模块**，`EXCLUDED_TESTS` 列 10 个不运行的模块及原因（真实 FEMM/KiCad/Zotero/ML 依赖/Windows 绝对路径）。从保存的完整测试日志归并多行输出后，38 个离线模块合计 **642 条**（639 通过 + 3 条 opt-in skip：`test_coupled_mesh_sensitivity`、`test_femm_ac_probe`、`test_femm_ac_foil_scan` 各 1；Linux 上还会有宿主相关 skip），与 README/AGENTS/roadmap 的“38 模块 / 642 测试”一致；非离线 10 个模块 81 条；合计 723 条。**口径提示**：`V0_1_validation.json.tests.modules` 的模块表把 2 条多行输出测试归入 `unknown` 桶（3 条中另 1 条属 `test_kicad_integration`），故该表离线模块显式相加为 640，需按日志原文归位后才与 642 一致。
- **托管 CI 运行 52235345724（UNVERIFIED / unknown）**：仓库内没有 GitHub Actions 运行日志、状态徽章或导出文件（`git grep 52235345724` 无命中）；本机无 `gh` 命令；未认证 `GET https://api.github.com/repos/11sj817/PlanarMag-Design-OS/actions/runs/52235345724` 返回 **HTTP 404**（私有仓库不可匿名访问）。因此“Python 3.11/3.13 双版本成功”只能作为父会话/用户提供的外部观察线索，**本只读审计不能独立确认，也不能证伪**；仓库证据只支持：工作流矩阵确为双版本、离线子集 38/642、且主增量后做了两轮 Linux 可移植性修正。

### 3.2 交付清单、验证 JSON 与独立审计（observation）

- `artifacts/DELIVERY_MANIFEST.json`：`version=0.1.4`，`generated_at=2026-12-28T05:55:38+00:00`，`files` **542** 条。
  - 本轮逐条独立重算：**542/542 存在，SHA-256 全部匹配，`size_bytes` 全部匹配，0 缺失，0 不匹配**。
  - 受控文件 `git ls-files` 共 **973** 个 = 542 清单条目 + 428 `artifacts/archive/**`（有意排除）+ 3 个后续文件（`artifacts/DELIVERY_MANIFEST.json`、`artifacts/validation/delivery_manifest_verification.json`、`artifacts/validation/independent_audit.json`）；未发现受控且非 archive/排除名单却漏出清单的文件，清单条目也全部为已跟踪文件。
  - `artifacts/validation/delivery_manifest_verification.json`：`checked=542, missing=[], mismatched=[], status=VERIFIED`，与本轮一致。较 V0.1.3（524）新增 18 个受控文件。
- `artifacts/validation/V0_1_validation.json`：`target_id=PM-DOS-V0.1.4`、`generated_at=2026-12-28T05:55:37+00:00`、`overall_status=VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`、`hardware_release_status=NOT_RELEASED`；V01-01..V01-20：**VERIFIED 19 / FAILED 0 / UNVERIFIED 1（V01-20）**；known issues：KI-01 CLOSED、KI-04 CLOSED，**KI-02 / KI-03 / KI-05 OPEN**（KI-02：VERIFY2 仅 5 点且与 TEST 同族 `r3_staggered`；KI-05：v003 固定几何/材料参数 d=0.3 mm、plating=25 µm、barrel=1.6 mm、inlet=3.0 mm、pad=4.0 mm、copper=35 µm、edge=1.2 mm、T=20 °C）。
- `artifacts/validation/independent_audit.json`（05:55:39Z）：`overall_status=VERIFIED`，`all_required_verified=true`，6 项必需检查全部 VERIFIED，`problem_count=0`：
  1. `db_integrity`：integrity ok，foreign_key violations 0，runs=82/samples=82，failed_runs=0；
  2. `cross_split_duplicates`：82 样本，跨 split 重复 0 组；
  3. `femm_l2_recompute`：58/58 VERIFIED，最大 KCL 残差 8.260e-14，k_geom 差 0，116 个原始文件哈希 0 不匹配；
  4. `model_release_evaluation`：v003 TEST/VERIFY2 域覆盖 1.0；
  5. `delivery_manifest`：542/542 匹配；
  6. `kicad_drc_consistency`：0 违规/0 未连接，与 capability JSON 一致。

### 3.3 测试日志（observation）

- `artifacts/test_log.txt` 尾部：`Ran 723 tests in 61.289s` / `OK (skipped=5)`；日志内 716 条单行 `... ok` + 2 条夹带警告/usage 输出后接 `... ok` 的测试（`test_fake_module_with_missing_methods_is_unavailable`、`test_project_overwrite_guard_via_cli_parser`）= **718 通过**，5 条 skipped，0 失败/错误，与 `V0_1_validation.json.tests`（ran=723, passed_lines=718, skipped=5）一致。
- 5 条 skip 全为按设计跳过的真实 FEMM 测试：`test_coupled_mesh_sensitivity`（opt-in N=20 耦合网格敏感性）、`test_femm_ac_probe`（opt-in 真实 AC 探针）、`test_femm_ac_foil_scan`（opt-in 真实 AC 扫描）、`test_femm_coupled`（opt-in N=20 耦合）、`test_femm_mesh_refined`（opt-in 3×3 细化）。
- 新增 V0.1.4 测试模块均在列：`test_ac_crosscheck` 24、`test_maxwell_via_live_script` 14、`test_femm_ac_foil_scan` 18+1 skip、`test_core_materials` 36、`test_curated_benchmark_points` 9；`test_maxwell_via3d_runner` 36、`test_validate_maxwell_results` 20（模块表口径）。
- 与 V0.1.3 对比：620 项（4 skip，43 模块 + 2 未归属）→ 723 项（5 skip，48 模块）；**测试通过只证明软件行为、记录格式与校验逻辑，不等于物理正确性**（与 AGENTS.md 一致）。

### 3.4 数据库、代理模型与数据工厂（observation）

- SQLite `databases/simulation_factory.sqlite`（`mode=ro`）：`PRAGMA integrity_check=ok`；表行数 samples=82、runs=82、models=3、active_rounds=2（本轮未逐项复算 active_rounds，与 validation 一致）。**与 V0.1.3 完全相同的 82 条**：

| tier | split | 数量 |
|---|---|---:|
| L1_DOWELL | UNASSIGNED | 24 |
| L2_FEMM_2D | FIT | 28 |
| L2_FEMM_2D | VAL | 4 |
| L2_FEMM_2D | TEST | 4 |
| L2_FEMM_2D | VERIFY | 5 |
| L2_FEMM_2D | VERIFY2 | 5 |
| L2_FEMM_2D | LAYOUT_SCAN | 12 |

- **L3（Maxwell：单铜板/双箔/2via）与 L4（实验）样本数仍为 0**；V0.1.4 的交叉验证、Maxwell via、FEMM AC 18 组扫描、核心材料与文献基准**均未写入 SQLite / 数据工厂 / 代理训练集**（仅有紧凑 JSON/JSONL 文件证据）。
- 模型表：`v001` `CANDIDATE`（bootstrap_ridge_poly2）、`v002` `CANDIDATE`（gpr，VERIFY-A 0/5、VERIFY2 1/5 域内被拒，KI-03）、`v003` `RELEASED_RESEARCH`（gpr）。v003 评估文件与 validation 复算一致：
  - TEST：n=4，R²=0.998564，MAPE=0.22763%，max rel=0.36604%，MAE=0.003241；
  - VERIFY2：n=5，R²=0.989194，MAPE=0.59536%，max rel=1.09306%，MAE=0.009009，域覆盖 5/5；
  - VERIFY（信息性）：n=5，R²=0.995885，MAPE=0.40175%，max rel=0.86555%，域覆盖 5/5。
- 适用范围未变：仅固定几何/材料参数下 2-D DC 固定 0 V 电极 coupon 的 `K_geom`；`inlet_over_width` 为恒定特征；不适用于 AC、耦合、3-D、热或制造决策。V0.1.4 未重训、未新增模型版本。

### 3.5 V0.1.4：Maxwell 3-D ↔ FEMM 2-D AC 交叉验证（observation）

`artifacts/maxwell_v012/ac_crosscheck_femm2d.json`（`status=CROSSCHECK_COMPLETE`，`record_type=auxiliary_crosscheck_comparison`，timestamp 2026-12-28T05:08:11Z；FEMM 4.2 22Oct2023 / pyfemm 0.1.4；脚本 `scripts/run_ac_crosscheck.py`）：

- **对比对象**：同 5×0.5 mm 截面、1 A 峰值、σ=58 MS/m、ρ=1.72413793e-8 Ω·m、0.5 mm 厚；FEMM 2-D planar 取 depth=20 mm（与 Maxwell 单铜板 20 mm 长度对齐，R_dc 可直接比较）；Maxwell 3-D single block 为既有 V0.1.3 记录（只读，文件 SHA-256 前后不变）。
- **FEMM 侧**：9 个真实 case（0 Hz DC 锚点、100/400 kHz 细网格 0.015 mm、400 kHz 粗网格 0.025 mm、depth 20 mm vs 1.0 m 深度缩放、5 mm 与 10 mm 宽度上下文）；**40/40 校验通过**：DC 解析 R_dc 相对误差 2.36e-15（5 mm）/5.66e-15（10 mm），KCL 残差 ≤4.08e-13，功率恒等 ≤3.18e-11；400 kHz 两档网格噪声 5 mm 0.525%、10 mm 0.408%；depth 线性缩放误差 3.0e-16；10×0.5 mm 重算与 V0.1.3 探针差异 0.0。

| 频率 | FEMM 2-D R_ac/R_dc | Maxwell 3-D R_ac/R_dc | FEMM 相对 Maxwell | 双面 1-D slab | 单面 Dowell m=1 | FEMM vs 双面 1-D | Maxwell vs 双面 1-D |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 kHz | **1.7628** | **1.6933** | **+4.11%**（0.04105） | 1.16894 | 2.35523 | +50.81% | +44.86% |
| 400 kHz | **3.3494** | **3.3372** | **+0.37%**（0.00367） | 2.35523 | 4.78437 | +42.21% | +41.69% |

- **结论口径**：在 5% 强阈值/8% 接受阈值内两频点均一致（`femm_2d_vs_maxwell_block_within_5pct_both=true`，`max_abs_ratio_rel_diff=0.04105`）；有限宽 2-D 物理复现了 Maxwell 对无限宽 1-D 的 +42–45% 偏差（跨两个独立求解器），支持“偏差来自 5 mm 有限宽边缘电流拥挤，而非 Maxwell 求解错误”的解释。**限制**：仍是 5% 工程阈值检查而非不确定度分析；100 kHz 的 +4.11% 残差未分解（端面/端子、空气盒边界、网格差异）；未导出电流密度/场图；交叉验证是辅助记录，**不改变** Maxwell 单铜板原 `UNVERIFIED_LIVE` 或校验器总体 FAILED；10×0.5 mm FEMM 与 Maxwell 双箔仅作上下文（宽/场边界/维度不同，不声称等价，400 kHz 相差 −11.39% 超 8%）。
- **清理**：18 文件 / 29,810,157 B，全部哈希后删除，`tmp_dir_exists_after_cleanup=false`。

### 3.6 V0.1.4：Maxwell 3-D 2via 双层铜 coupon（observation）

`artifacts/maxwell_via3d/via3d_live_summary.json`（schema `maxwell_via3d_live_v1`，run `20261228T051542Z_56228`，AEDT 2026 R1 / PyAEDT 1.9.0 非图形，`solution_type_runtime="AC Magnetic"`）：

- **几何与激励**：上下两层铜条 12×3×0.035 mm，2 个镀通过孔（成品内径 0.3 mm、镀铜 25 µm、外径 0.35 mm、孔长 1.6 mm、节距 1.0 mm，中心 (5.5, 0) 与 (6.5, 0) mm），介电间隙 1.53 mm，总叠层 1.6 mm；电流从顶层 x-min 端面流入、底层 x-min 端面流出；无焊盘/反焊盘/磁芯/介质损耗。σ=58 MS/m；频率 **仅 100 kHz**；配置字段名 `current_rms_a=1.0`，但实际按峰值相量施加（`applied_amplitude_convention=peak_phasor_AEDT_assign_current_numeric`），R_ac=2P/I_peak²。
- **求解**：`analyze_called=true`、`analyze_returned=true`、`is_solved=true`、`solve_completed=true`；AEDT 消息含 `Conduction path validate success` 与 `Normal completion of simulation`，0 错误消息；求解 131.82 s，总耗时 181.18 s，子进程退出码 0；运行前后无 `ansysedt.exe`/`MAXWELLCOMENGINE.exe` 残留（owned PID 38264 已释放）。
- **网格/收敛**：2 个自适应 pass：pass 1 137,227 tets，pass 2 **179,101 tets**（`top_copper` **31,085 tets**、`Region` 148,016）；pass 2 能量误差 0.029817%、Δ能量 0.10037%（目标 1%）；profile 标记收敛且无 `Adaptive Passes did not converge` 警告。**但 `mesh_convergence_study_performed=false`**——仅自适应 2 pass，不是多档网格收敛研究。
- **损耗与电阻**：原始 `.sd`（`DV57_SOL20_PD0_V0.sd`）SolidLoss=**0.001208164069 W**（与 PyAEDT 换算 SI 后比值 1.000，无 mW 歧义；`.sd` 中 1 Hz/2 Hz 非请求频点被忽略）→ R_ac=2P/I²=**0.002416328138 Ω = 2.4163 mΩ**。R_dc_naive（1-D 串并联段和，忽略过孔周围扩展/拥挤与死端残桩）=0.002510810265 Ω，**R_ac/R_dc_naive=0.9624**（仅 0.5–5 宽 sanity 带检查，非验证）。
- **状态与未做**：`UNVERIFIED_LIVE`（`verified_live=false`，`failed_postchecks=[]`，`postchecks_not_performed` 明列 3 项）：(1) 无 ≥2 档多级网格细化收敛；(2) 无端子电流平衡/功率平衡提取；(3) 无低频/DC 点复验峰值-vs-RMS 约定。**口径提示（inference）**：R_ac（2.4163 mΩ）略低于朴素直流段和（2.5108 mΩ，比值 0.962）在 100 kHz（铜皮厚 0.035 mm < 趋肤深度 0.209 mm，趋肤效应弱）并非不可能（朴素段和忽略过孔附近电流拥挤/扩展、死端导体），但它是**必须用 DC/低频锚点与网格收敛解释的疑点**；若幅值约定实为 RMS，R_ac 会翻倍（4.83 mΩ），因此“沿用 block 1 kHz 已验证的峰值约定但未在 via 上复验”是实质残余风险。
- **清理**：40 文件 / **268,257,419 B**，`removed=true`，`status=deleted_after_hash_manifest`，无残留进程。
- **限制**：简化 coupon，非变压器/绕组/完整 PCB 叠层；无焊盘/反焊盘/阻焊/磁芯/温度/粗糙度；未接入数据工厂、未接入 Maxwell 独立校验器输入目录（`artifacts/maxwell_v012`），也不是生产级 via 模型。

### 3.7 V0.1.4：FEMM 2-D AC 铜箔 18 组参数扫描（observation）

`artifacts/data_factory/femm_ac_probe/foil_scan_v014.json`（`status=VERIFIED_LIVE_AC`，`scan_id=femm_ac_foil_scan_v014`，timestamp 05:27:30–05:28:06Z，总耗时 35.81 s）：

- **网格设计**：w ∈ {5, 10, 20} mm × t ∈ {0.1, 0.35, 0.5} mm × f ∈ {100, 400} kHz = **18 case，18/18 真实求解、18/18 通过检查**；单孤立矩形铜箔，depth=1 m，1 A 峰值串联，ρ=1.724e-8 Ω·m（20 °C），空气盒固定 30×20 mm、四边 A=0；**固定铜网格 0.02 mm / 空气 0.5 mm，无逐 case 网格收敛研究**；R_dc 用 0 Hz 解析 ρ·depth/(w·t)。
- **范围（summary 与逐 case 复算一致）**：
  - 100 kHz：R_ac/R_dc **1.1720–2.1149**（最小 `w5mm_t0p1mm`，最大 `w20mm_t0p5mm`）；
  - 400 kHz：R_ac/R_dc **1.4592–4.1379**（最小 `w5mm_t0p1mm`，最大 `w20mm_t0p5mm`）；
  - 逐厚度（100/400 kHz 最小–最大）：t=0.1 mm 1.1720–1.3801 / 1.4592–1.6981；t=0.35 mm 1.5241–1.8017 / 2.4921–2.9519；t=0.5 mm 1.7642–2.1149 / 3.3573–4.1379。
- **数值检查**：最大节点 38,317 / 单元 76,396；KCL 电流残差 0，块电流残差最大 4.47e-11，功率恒等最大 4.64e-9（全部 ≤1e-5 门限）；频率单调（同 w,t 下 400 kHz > 100 kHz）9/9 对成立；与 V0.1.3 基线 `w10×t0.5`（0.02 mm vs 0.015 mm 网格）重叠点相对差 0.17%（100 kHz）/0.41%（400 kHz），基线文件只读未改。
- **宽度趋势（关键）**：预注册假设“更窄铜箔 → 边缘拥挤更大 → R_ac/R_dc 更高”**0/12 对成立**；相反方向“更宽铜箔 → R_ac/R_dc 更高”**12/12 对成立**（如 t=0.5 mm、400 kHz：w=5→10→20 mm 为 3.3573 → 3.7217 → 4.1379；t=0.1 mm、100 kHz 为 1.1720 → 1.2687 → 1.3801）。记录已如实写明假设被推翻、不反转数据。**inference**：与固定 30 mm 宽空气盒的相对几何有关（w=5 mm 时侧向净空 12.5 mm，w=20 mm 时仅 5.0 mm，越宽越接近单面场边界），也与 2-D 有限宽场分布本身有关；记录 limitations 明示“width trends include this box-relative geometry and are not an infinite free-space strip”，后续需单独做空气盒敏感性才能分离物理与边界效应。
- **对 1-D**：相对双面对称 slab +17.2%…+91.6%；相对单面 Dowell m=1 −29.8%…+58.4%；落在 1-D 括号内 10/18（仅信息性，不作门禁）。
- **限制与清理**：仅孤立单箔 2-D，无 3-D 端接/过孔/引线、无磁芯/邻近层/回流导体；不进入代理训练；36 文件 / **49,219,197 B** 哈希后删除。

### 3.8 V0.1.4：核心材料注册模块（observation）

- 本轮实际 `import planarmag.analytical.core_materials` 并调用 `load_steinmetz_records()`：成功加载 **41 条记录 / 10 种材料**（3C90、3C94、3C95、3C96、3C98、3F3、3F36、3F4、N87、PC95），制造商标签 Ferroxcube / TDK Corporation / TDK Electronics (EPCOS)。
- 代码审查要点（`src/planarmag/analytical/core_materials.py`，1,202 行）：只读逐行严格校验（必需字段、单位白名单、非有限数拒绝、record_id 去重、k_SI 与单位换算/温度多项式/派生 k 的一致性）；**无默认材料、无默认温度**；`steinmetz_loss_density(material, frequency_hz, b_pk_t, temperature_c, ...)` 四个条件全部必填；缺失边界不视为覆盖（Ferroxcube 行 f_min ≤ f < f_max；TDK PC95 闭区间且离散温度精确匹配、不发明插值；N87 MDT 行仅精确参考点）；条件不满足抛 `ValueError`，仅 `allow_extrapolation=True` 时外推并返回 `extrapolation=True` 与逐项 `warnings`；多条同材料记录可兼容时要求显式 `record_id`。
- 告警覆盖：N87 `k` 由厂商工具 `P_vsin` 反推；3C90 工作簿公式与 2008 数据手册显著不符（约 764 vs 450 kW/m³ @100 kHz/200 mT/100 °C；约 114 vs ≤80 kW/m³ @100 kHz/100 mT）；PC95 拟合与同文档 p.4 表在 100 kHz/200 mT 可差约 −16%；Ferroxcube 典型值/非保证限值/>1000 mW/cm³ 不可靠声明；Obsolete 状态；β<α 记录不能转 iGSE k_i。
- 测试：`tests/test_core_materials.py` 36 项全部通过（保存日志）。**边界**：验证的是软件行为与数据溯源；41 条材料参数的物理正确性/适用域未由模型或实验复现；模块仅在 `analytical/__init__.py`、报告生成与测试中被引用，尚未进入 BENCHMARK 损耗预算、热模型或代理训练（observation：`git grep core_materials` 无 `optimization/`、`experiments/`、`knowledge/` 引用）。

### 3.9 V0.1.4：人工文献基准与数据集（observation）

- `datasets/literature/curated_benchmark_points_v014.jsonl`：**10 条**，全部 `verification_status=CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`、`status=CURATED_NOT_REPRODUCED`；来源类型 5 类：
  1. `xie2026_planar_rac_optimized_1mhz`：80.55 mΩ @1 MHz（8 层 4:1 平面变压器实测平均，PAPER_EXPERIMENT，DOI 10.3390/electronics15102032 p.18 Table 3）；
  2. `xie2026_planar_rac_model_deviation_1mhz`：理论偏差 11.11 mΩ（实测 84.25 / 理论 73.14 / 3D FEM 79.93 mΩ，p.15 Table 2）；
  3. `li2023_matrix_planar_rac_proposed_500khz`：4.24 mΩ @500 kHz 折算原边（13 层，Ansys Maxwell 3D 仿真，PAPER_SIMULATION，p.7 Table II）；
  4. `pim_inductor_rac_55p6mohm_200khz`：55.6 mΩ @200 kHz（=16.4×R_dc，含 0.5 mm 气隙，实测，PAPER_EXPERIMENT）；
  5. `shen2026_litz_dowell_deviation_6pct`：Dowell 互阻参数 vs 2D FEM 最大误差 6%（利兹线、非 PCB 箔，PAPER_SIMULATION，明确 scope_limit）；
  6. `ranjram2019_via_array_1x5_isolation_fr_1p38`：1×5 孤立过孔阵列 FR=1.38 @1 MHz（2D ANSYS Maxwell，PAPER_SIMULATION）；
  7. `ranjram2019_via_termination_pair_edge_fr_2p1`：端接对 edge FR=2.1（broadside 1.61）@1 MHz（PAPER_SIMULATION）；
  8. `shen2020_optimal_via_diameter_unfilled_0p25mm`：未填充过孔热阻最优孔径约 0.25 mm（解析模型，PAPER_ANALYTICAL_MODEL）；
  9. `fineline2021_single_via_thermal_resistance_193k_per_w`：单过孔热阻 193 K/W（d=250 µm、25 µm 镀铜、1.6 mm 板厚，一维解析算例，ENGINEERING_TECHNICAL_GUIDE_CALCULATION）；
  10. `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt`：3F35 45 mW/cm³ @500 kHz/40 mT 峰值（ΔB=80 mT 单极性，ER25 总损耗 90 mW，读曲线，ENGINEERING_PRESENTATION）。
- `docs/research/curated_benchmarks_v014.md`（33,667 B）记录整理方法、逐条工况/限制、7 条已回页但未入表候选（A1–A7）与 11 条上下文/数值不确定候选（B1–B11），并说明 10/10 条 PDF SHA-256 前缀、页码与引文已在整理时本地核对（用后删除临时输出）。
- `artifacts/validation/datasets_validation_v013.json`：`status=VERIFIED`、`exit_code=0`、`file_count=14`、`records=717`、`failure_count=0`、`warning_count=79`（V0.1.3 为 13/707/0/79；新增 curated 10 行后 717，警告总数不变：curated 自身 6 条均为 `duplicate_doi`，全库仍 65 个重复 DOI 分组 + 13 条 external POSIX 路径 + 1 条 `.h` 非 JSON）。
- **unknown**：本轮未打开 Zotero 库或 PDF 核对 10 条引文/页码/PDF 哈希；未复现任何一条基准；`validate_datasets.py` 的 VERIFIED 仍只证明模式/溯源/哈希规则。

### 3.10 V0.1.4 临时文件清理核查（observation）

| 来源 | 证据字段 | 文件数 | 记录字节 | MB（10⁶） | 状态 |
|---|---|---:|---:|---:|---|
| Maxwell↔FEMM 交叉验证（`ac_crosscheck_femm2d.json.raw_cleanup`） | 18 个 `.fem/.ans` 逐条 SHA-256 | 18 | 29,810,157 | 29.81 | `deleted_after_hash_manifest`，tmp 目录已删 |
| Maxwell 3D 2via（`via3d_live_summary.json.raw_cleanup`） | 40 个文件逐条 SHA-256（`.aedt`、`.aedtresults`、`.sd`、场文件等） | 40 | 268,257,419 | 268.26 | `removed=true`，`deleted_after_hash_manifest` |
| FEMM AC 18 组扫描（`foil_scan_v014.json.raw_cleanup`） | 36 个 `.fem/.ans`（每 case 2 个，逐 case `raw_files` 亦列） | 36 | 49,219,197 | 49.22 | `all_deleted=true`，temp root 已删 |
| **V0.1.4 合计** | | **94** | **347,286,773** | **347.29** | 与 README/报告“约 347 MB”一致 |

- 叠加 V0.1.3 审计口径的 520,043,579 B（495.95 MiB），累计约 **867,330,352 B ≈ 867.33 MB**。
- 仓库 `archive/` 外原始求解器文件清点：仅 74 个 `.fec` + 74 个 `.anc`（V0.1/V0.1.2 历史受控 FEMM 证据），**无 `.aedt/.aedtresults/.fem/.ans/.pdf` 残留**；被删文件本轮无法重新哈希，只能核对清单字节/状态/工具测试；各 JSON 报告 `errors=[]`、无残留进程。

### 3.11 Maxwell 独立校验器为何仍为总体 FAILED（observation + inference）

`artifacts/validation/maxwell_validation_summary.json`（2026-12-28T05:39:07Z，验证器 `scripts/validate_maxwell_results.py` 以 `--slab-tolerance 0.20` 运行，输入目录 `artifacts/maxwell_v012`）：

- **汇总**：`n_input_files=8`，`overall_status=FAILED`，`counts={verified:1, failed:3, unverified:4}`，18 条 problems。
- **逐文件**：1 VERIFIED = `maxwell_3d_two_foils.json`；3 FAILED = `maxwell_3d_block_eddy.json`（slab 最大相对误差 +44.86% > 20%）、`maxwell_3d_block_length40_control_100khz.json`（+43.39% 且单频点）、`maxwell_3d_block_thin_control_1p6mhz.json`（+57.91% 且单频点）；4 UNVERIFIED = `ac_crosscheck_femm2d.json`（auxiliary，`record_type=auxiliary_crosscheck_comparison`，非完整 Maxwell 模型/求解/结果记录）、`exploratory_failures.json`、`maxwell_3d_block_eddy_coarse_100khz.json`（粗网格未收敛辅助记录）、`session_cleanup_manifest.json`。
- **原因（observation + inference）**：
  1. 校验器主判据是把 coupon 与**无限宽 1-D 解析**（单块用双面对称 slab；双箔用单面 Dowell m=1）比较，容差 20%；5 mm 宽单块的有限宽 3-D 边缘拥挤使其必然高出双面 1-D +41.7–44.9%（现已由 FEMM 2-D 交叉验证支持为真实物理效应），因此按现行判据**仍然只能 FAIL**——这是判据与有限宽物理不匹配，而不是 V0.1.4 新数据失败；
  2. V0.1.4 交叉验证 JSON 被校验器归类为 `auxiliary_probe_record` → UNVERIFIED，按设计**不改变**主记录或总体判定；没有为通过而放宽阈值或篡改状态；
  3. 双箔仅通过运行后验 20% 容差（100 kHz −19.46%，400 kHz −12.57%），验证器默认 `DEFAULT_SLAB_REL_TOL=0.15` 下 100 kHz 仍会 FAIL；
  4. via3d 记录位于 `artifacts/maxwell_via3d/`，**不在校验器输入目录**，本轮校验器 8 个文件未覆盖它；它自身状态 `UNVERIFIED_LIVE` 与未做的 3 项后验一致。

### 3.12 文档/验证脚本口径一致性观察（observation；影响为 inference）

1. **V01-10/V01-20 字段仍滞后于真实求解**：`V0_1_validation.json` 的 V01-10 仍为 `maxwell_live=False; plecs_live=False`，V01-20 仍为 `maxwell_live=False; ... femm_ac_eddy_current="NOT_RUN / NOT_SUPPORTED_BY_FEMM_CURRENT_FLOW; only DC 2-D current-flow was executed..."`，而报告 §10 与 artifacts 已记录真实 Maxwell 3-D（单块/双箔/2via）、FEMM 2-D AC 探针与 18 组扫描以及交叉验证。**inference**：V01-20 的意图仍是保留“生产级 AC/3D、PLECS、L4、制造放行”未验证，但字段未消费 V0.1.3/V0.1.4 新证据（v013 审计已指出，本轮仍未修），容易误读为“从未跑过 Maxwell/FEMM AC”；且 19 项 VERIFIED 中没有任何一项专门校验 V0.1.4 四个新产物的数值自洽（只通过测试与清单间接覆盖），属于验收集成债。
2. **`docs/architecture/status_matrix.md`**：标题仍是“PM-DOS V0.1.2 模块状态矩阵”（正文已含 V0.1.3/V0.1.4 行）；M08 行“未实现/限制”仍写“过孔 3D 仅 dry-run 计划”，与文末 V0.1.4 行“2via 真实 100 kHz 求解”矛盾；M10 行仍写“仅 2 个 N=20 布局耦合实跑”（实际已 12 布局）；M14 行仍写“GitHub 托管 CI 实际运行待推送后验证”。
3. **`artifacts/validation/new_data_summary.md`**（05:39:07Z，38 项：VERIFIED 12 / UNVERIFIED 24 / NOT_FOUND 2）：**未扫描 `artifacts/maxwell_via3d/`（全文 0 次 via3d 命中）**；FEMM AC 扫描只列首 case 的 R_ac（40.41/50.31 mΩ）与 `baseline_width_mm=10`，没有 18 组范围或宽度趋势；v013 留下的 coarse 探针频率误解析（“1 Hz, 2 Hz…”）和 MAS 样例 0/1 provenance 口径仍存在；交叉验证记为 UNVERIFIED（与 auxiliary 定位一致，不算错误但信息量低）。
4. **`README.md`**：表头仍写“What actually runs (V0.1.3)”“Not run / not verified in V0.1.3”，与 V0.1.4 标题/新增章节并存；`docs/interfaces/module_contracts.md` 第 144 行仍写 `run_ci_checks.py` “15 模块 202 测试”（roadmap V0.1.2 行同为 15/202），与当前 38/642 不一致（历史行可理解，契约文档数值已过期）。
5. **托管 CI 结果未留痕**：仓库内无 `run_ci_checks.py` 实际输出或 Actions 运行导出；`test_log.txt` 是本机完整套件 723 项，不是 CI 子集 642 项的运行日志。

---

## 4. 当前成熟度与距离“自动平面变压器设计平台”

### 4.1 状态分类（基于第 3 节证据）

- **VERIFIED（本轮可复核范围内成立）**：
  - 软件/证据底座：HEAD 干净（审计起点）、版本一致、542/542 清单 SHA-256 自校验、独立审计 6/6、723 项保存日志 718 通过/5 按设计跳过、SQLite 完整性 ok、38 离线模块 642 测试从日志可复算。
  - V0.1.3 已建立的：82 样本数据工厂（L1 24 + L2 DC 58）、58/58 FEMM DC 与 116 原始文件哈希、v003 窄域研究代理指标、FEMM 耦合 12 布局、Dowell 层解析、KiCad DRC、Xie 2026 复现、清理工具。
  - V0.1.4 新增的真实执行与记录：Maxwell↔FEMM 同截面交叉验证（FEMM 9 case/40 校验、+4.11%/+0.37%）；Maxwell 3-D 2via 100 kHz 真实求解（`is_solved=true`、SolidLoss/R_ac/网格/pass/清理齐全）；FEMM AC 18/18 单箔扫描与诚实趋势修正（含 KCL/功率恒等/频率单调/重叠基线复核）；核心材料注册 41 条/10 材料软件行为与越界门禁；curated 10 条基准溯源（数据集 14/717/0 failures/79 warnings）；V0.1.4 347.29 MB 原始文件按哈希清单清理且无仓库残留。
- **PARTIAL（真实但范围受限/未闭环）**：
  - Maxwell 3-D：单块 4 频点（`UNVERIFIED_LIVE`）、双箔 2 频点（20% 容差内 `VERIFIED_LIVE`）、2via 单频点（`UNVERIFIED_LIVE`）；无多档网格收敛、无多频过孔、无 DC 锚点、无焊盘/反焊盘/磁芯/端接/完整绕组；`via3d_runner` 仅 coupon 级；校验器总体 FAILED。
  - FEMM AC：单孤立箔 2-D 扫描，无邻近层/双箔/磁芯/端接/3-D；固定网格无逐 case 网格收敛；空气盒固定导致宽度趋势与边界耦合；未入数据工厂/DB/代理。
  - 代理模型：仍只有 v003（固定 0 V DC 2D、固定几何/材料参数、VERIFY2 5 点同族 KI-02、恒定特征 KI-05、未校准不确定度）；耦合/AC/L3 数据未重训。
  - 核心损耗/文献：41 行材料注册仅为软件层；10 条文献基准未复现；均未接入损耗预算/热/代理。
  - 设计生成/EDA：仍只有研究 coupon，无完整平面变压器叠层/磁芯/绕组物理几何、无制造包（`NOT FOR FABRICATION`）。
- **UNVERIFIED / BLOCKED**：
  - PLECS 实跑（端口 1080 未监听，`BLOCKED_PORT_NOT_LISTENING`，无波形/效率/损耗）。
  - Maxwell 2via 的绝对 R_ac 可信度（峰值 vs RMS 约定未在 via 上复验、无 DC 锚点/功率平衡、无网格收敛、R_ac/R_dc_naive=0.9624 待解释）。
  - 交叉验证 100 kHz +4.11% 残差来源分解；有限宽边缘效应尚无导出场图/电流密度分布直接证据（2-D/3-D 一致性支持属强 inference）。
  - FEMM AC 宽度趋势中“物理效应 vs 固定空气盒相对几何”的分离。
  - 托管 CI run 52235345724 结果（本审计无法访问）。
  - 文献引文/页码的独立回页复核（未打开 Zotero/PDF）；材料参数的物理正确性；被删原始文件内容（仅清单可核）。
- **FAILED（如实保留）**：
  - Maxwell 独立校验器总体 `FAILED`（1 VERIFIED / 3 FAILED / 4 UNVERIFIED，18 problems）：单块与两个控制超 1-D 20% 判据、两个控制仅单频；双箔在默认 15% 阈值下 100 kHz −19.46% 不通过；粗网格探索未收敛；`probe_a2` 外部端子错误已记录。
- **NOT_RELEASED**：任何 PCB 制造、800 V/高压绝缘、热、局放、安规、EMC、样机加电、制造发布均未做。

### 4.2 主观成熟度评估（明确标注：主观判断，不是测量值）

> 下表评分与百分比是审计者依据第 3 节证据的主观加权判断，用于传达“差多远”，不是客观测量或精确进度指标。

| 能力维度 | V0.1.3 评分 | **V0.1.4 评分（0–10）** | 变化依据 |
|---|---:|---:|---|
| 证据链/审计/清理/可复现记录 | 8 | **8.5** | 542/542 清单、6/6 审计、723 测试、+347 MB 哈希清理、诚实状态口径；扣分：V01-20/V01-10 滞后方数据、via3d 未入汇总/校验器、托管 CI 无留痕 |
| 软件架构/协议/Schema/离线测试 | 7 | **8** | 19 Schema、723 测试（5 skip）、离线子集 38 模块 642 条可复算、两次 Linux 可移植性修正；扣分：文档漂移、托管 CI 结果不可本地验证 |
| L0/L1 解析与 DC 2D 数据工厂 | 5 | **5.5** | 核心材料注册（41/10）与文献基准入库增加“可用证据输入”；物理数据工厂未变（82 条，单一几何族/固定参数） |
| 耦合 DC 2D 研究 | 3.5 | **3.5** | 无变化（12 布局仍 0/12 满足 0.25 W，未重训代理） |
| 2-D AC（FEMM） | 2 | **3.5** | 从 1 个探针到 18 组 w×t×f 扫描 + 跨求解器交叉核对 + 趋势证伪；仍单孤立箔、无邻近/磁芯/端接、无逐 case 网格收敛 |
| 3-D AC（Maxwell） | 2 | **3** | 从块/双箔到首次 2via 真实求解 + 与 FEMM 交叉验证解释 1-D 偏差；但 via 仅单频 `UNVERIFIED_LIVE`、整体校验仍 FAILED、无多档网格/多频 |
| 系统级（PLECS）与波形耦合 | 1 | **1** | 仍 BLOCKED，仅静态结构解析 |
| 磁芯损耗/热/绝缘/EMC/机械 | 0.5–1 | **1.5** | 材料注册模块 + 1 条 3F35 磁芯基准 + 2 条过孔热基准；仍无热/绝缘/EMC 模型或数据，材料值未校准 |
| L4 实测校准/制造发布 | 0 | **0** | DB L4=0，无测量，NOT_RELEASED |

- **整体相对“完整自动平面变压器设计平台”**：**主观约 22–27%**（V0.1.3 为 20–25%，上调约 2 个百分点）。分解：**证据/软件基础设施约 65–72%**（V0.1.3 60–70%）；**物理/多物理设计与闭环约 12–17%**（V0.1.3 10–15%）。
- **依据**：V0.1.4 的增量几乎全部落在“验证、交叉核对、材料/文献证据、清理与审计”上：它让 3-D Maxwell 结果与 2-D FEMM 互相印证、把过孔从 dry-run 推进到 1 个真实 3-D 频点、把 FEMM AC 从 1 点扩到 18 点并诚实推翻自己的预设；但**没有产生任何一个经过闭环验证的设计输出**——没有多频/网格收敛的 3-D via/绕组模型，没有磁芯损耗+热+绝缘约束，没有 PLECS 系统波形，没有耦合/AC 代理，没有 L4 实测，也没有从规格到优化再到 EDA 的自动链路；新数据未进入 DB/代理，故物理闭环得分只小幅上调。

### 4.3 相对 V0.1.3 改变了什么

1. **物理疑点闭合（最大进展）**：V0.1.3 中“Maxwell 单块比 1-D 高 +42–45%”只是推断；V0.1.4 用 FEMM 2-D 同截面真实求解复现 1.7628/3.3494，与 Maxwell 1.6933/3.3372 仅差 +4.11%/+0.37%，把“有限宽 3-D 边缘电流拥挤、非 Maxwell 求解错误”升级为双求解器相互支持（仍非场图直接证明）。
2. **Maxwell 过孔 3-D 从 0 到 1**：`via3d_runner` 从 dry-run 计划变为 1 次真实 100 kHz 2via 双层铜 coupon 求解（`is_solved=true`、179,101 单元、2 pass 收敛、SolidLoss/R_ac 有原始 `.sd` 佐证），但仅 `UNVERIFIED_LIVE`，且 `R_ac/R_dc_naive=0.9624`、单频/无网格/无 DC 锚点使其尚不能当物理基准。
3. **FEMM AC 从探针到参数扫描**：1 个 10×0.5 mm 探针（0/100/400 kHz）→ 18 组 w×t×f 单箔扫描，范围 1.1720–2.1149（100 kHz）/1.4592–4.1379（400 kHz），并发现/如实记录“越宽 R_ac/R_dc 越高”与预注册假设相反；让团队第一次看到 2-D AC 有限宽效应与空气盒相对几何的影响。
4. **磁芯损耗从纯公式到受控材料注册**：`core_materials.py` 把 41 条厂商 Steinmetz 参数封装为“无默认材料、显式工况、越界拒绝/显式外推、来源差异告警”的只读查询与计算层，未伪造“已验证材料库”。
5. **文献从原始片段到 10 条人工回页基准**：496 条 Zotero 片段 + 40 条 OA 片段中整理出 10 条带页码/短引文/工况/证据类型/限制的基准（AC 电阻、Dowell 偏差、过孔 FR/热、3F35 磁芯损耗），数据集 13/707 → 14/717，0 failures 不变，全部明确 `CURATED_NOT_REPRODUCED`。
6. **工程化小幅提升**：测试 620 → 723（skip 4 → 5）、清单 524 → 542（+18 文件）、独立审计 6/6、清理累计 +347 MB、离线 CI 子集 33/539 → 38/642；V0.1.3 审计指出的“CI 托管状态、V01-20 滞后、new_data_summary 缺陷”仅部分缓解（CI 可移植性修了两次，但 V01-20/summary/status_matrix 口径滞后仍在）。
7. **未改变**：SQLite 82 样本、v001/v002/v003 状态与指标、FEMM 耦合模型、PLECS BLOCKED、L4=0、无热/绝缘/EMC、无生产级 3-D 模型、无制造放行。

### 4.4 仍然 UNVERIFIED / FAILED / 缺失（按主题）

| 主题 | 状态 | 说明 |
|---|---|---|
| Maxwell 整体校验 | **FAILED（如实）** | 1/3/4；主因是判据用无限宽 1-D 20% 比较有限宽 3-D 块；交叉验证为 auxiliary 不重判；双箔 100 kHz −19.46% 超默认 15%；阈值未放宽 |
| Maxwell 2via | **UNVERIFIED_LIVE** | 单频 100 kHz、无多档网格、无 DC/低频锚点、无端子电流/功率平衡、峰值-vs-RMS 约定未在 via 复验、R_ac/R_dc_naive=0.9624；无焊盘/反焊盘/磁芯 |
| FEMM AC 扫描 | **VERIFIED_LIVE_AC（范围窄）** | 仅孤立单箔 2-D、固定网格（无逐 case 收敛）、固定空气盒影响宽度趋势；无双箔/多层邻近/磁芯/端接；未入 DB/代理 |
| 交叉验证 | **记录 VERIFIED；机理为强 inference** | 5% 阈值检查非不确定度分析；100 kHz +4.11% 残差未分解；无场图 |
| PLECS | **BLOCKED / UNVERIFIED** | 1080 未监听，无实时仿真/波形/效率 |
| L4 实验 | **缺失** | DB L4=0，无测量/温升/阻抗曲线/制造偏差/校准 |
| 热 / 绝缘 / 局放 / EMC / 机械 | **缺失** | 无模型、无数据、无测试；2 条过孔热基准与 1 条 3F35 基准未被模型复现或接入预算 |
| 代理模型 | **受限** | 仅 v003 固定 0 V DC 2D；VERIFY2 仅 5 点同族（KI-02）、固定参数不可外推（KI-05）、不确定度未校准；无耦合/AC/L3/多保真模型 |
| 核心材料/文献基准 | **数据已整理；复现缺失** | 41 行未作为验证设计输入；10 条 `CURATED_NOT_REPRODUCED`；79 warnings 未收敛 |
| 证据集成 | **滞后** | V01-10/V01-20 字段、status_matrix、new_data_summary（未扫 via3d、趋势缺失）、module_contracts CI 数字；托管 CI 结果无留痕；via3d 不在 Maxwell 校验器输入 |
| 设计生成/制造 | **缺失** | 仅研究 coupon + DRC；无完整叠层/磁芯/绕组几何、无优化闭环、无 Gerber/制造放行 |

---

## 5. 按优先级的下一步建议（10 条）

> 排序原则：先把 3-D 过孔与 AC 物理从“单点/单箔”推进到“可交叉验证的多频/多档/多几何证据”，再用基准与文献复现检验模型，随后重训代理并解除 PLECS/L4/热绝缘缺口；每条给出可验收证据形式；硬件始终 NOT_RELEASED。

1. **P0 — Maxwell 3-D 2via 多频 + 多档网格 + DC 锚点（把 `UNVERIFIED_LIVE` 变成可判定）**
   - 现状：100 kHz 单点、2 自适应 pass、无 DC 锚点、无端子功率平衡；R_ac=2.4163 mΩ 低于 R_dc_naive=2.5108 mΩ（比值 0.9624）；峰值/RMS 约定未在 via 上复验。
   - 动作：先跑低频/直流锚点（如 0.1/1/10 kHz 或 DC conduction）对照解析 R_dc（单孔 + 条带段，显式含扩展/拥挤修正），核验 `assign_current` 幅值与 `R_ac=2P/I²` 约定；再跑 100/400 kHz × ≥3 档系统网格（max length 0.4/0.2/0.1 mm 或 skin-depth layers 1/2/3），记录每档总单元/铜内 tets/pass/`.sd` SolidLoss/R_ac；补端子电流积分或功率平衡后验与场图（电流密度截面）。也可加 3×3 或单 via/4via 作趋势对照。
   - 验收证据：紧凑 JSON 每频点×每网格档、收敛判据（最细两档变化 ≤2%）与 `mesh_converged` 字段、DC 锚点误差表、峰值/RMS 约定核验说明；只有全部后验通过才允许从 `UNVERIFIED_LIVE` 升级；并明确是否纳入 Maxwell 校验器输入。

2. **P0/P1 — FEMM 2-D AC 双箔/多层邻近 + 空气盒敏感性 + 逐 case 网格噪声**
   - 动作：复用 `ac_probe.py` 做两箔反向电流（0.2 mm 间隙，与 Maxwell 模型 B 同几何 20×5×0.5 mm 对应 2-D 截面）、不同间隙/层数/交错层序的 2-D 扫描；对至少代表 case（薄箔、厚箔、宽箔）做 2–3 档铜网格噪声界；单独扫描空气盒宽度（如 20/30/50 mm 或 A=0 边界移到 ≥5×箔宽）以分离“宽度趋势物理 vs 固定盒相对几何”。
   - 验收证据：双箔/多层扫描 JSON、与 Maxwell 双箔 1.8969/4.1829 及 Dowell m=1/m 层序的定量对照表、每 case 网格噪声与盒宽敏感性曲线；明确哪些差异来自 2-D→3-D 端接效应；仍不进入代理训练，除非定义独立 L2 AC 层级。

3. **P1 — Dowell 1-D vs FEMM 2-D AC vs Maxwell 3-D 系统对照（含端接/过孔基准）**
   - 动作：在同一 (w,t,f) 网格上并排给出双面对称 1-D、单面 Dowell m=1、层解析 Dowell、FEMM 2-D、Maxwell 3-D，量化“无限宽 1-D → 有限宽 2-D 边缘拥挤 → 3-D 端面/端子”三层修正；复现 Ranjram 2019 的 2-D 过孔阵列 FR=1.38 与端接对 edge 2.1 / broadside 1.61（同 a=s=10 mil、1 MHz、1 A peak），检验模型能否给出同量级/同趋势。
   - 验收证据：对照报告 + 图（R_ac/R_dc 对 w/t、对 1-D 偏差）、过孔基准复现误差表；据此决定是否需要有限宽 2-D 修正因子或修正校验器判据（例如将 2-D FEMM 作为块/箔的合理参考），但不得修改历史记录。

4. **P1 — 核心材料与 10 条文献基准的模型复现（从 `CURATED_NOT_REPRODUCED` 到可追溯复现/不可复现说明）**
   - 动作：用 `analytical/core_loss.py` + `core_materials.py` 复算 Dixon 3F35 45 mW/cm³ @500 kHz/40 mT（标注读曲线/温度缺失 caveat）、Fineline 单孔热阻 193 K/W、Shen 2020 热最优孔径趋势；用 L0/L1 复算 Xie/Li/PIM 相应量级（说明几何/工况缺口，不可硬凑）；把材料损耗接入 BENCHMARK-001 类损耗预算示例（铜损 + 磁芯损耗），校验厂商曲线/数据手册差异（3C90、PC95、N87）。
   - 验收证据：逐条复现记录（输入、公式/模型、误差、不可复现原因）、材料曲线对比图或表、含磁芯损耗的示例预算 JSON；未复现的基准保持未复现状态，不强行宣称验证。

5. **P1 — 代理模型重训与跨族独立验证（关闭 KI-02/KI-05）**
   - 动作：不在 v003 旧目标上混数据；为耦合 DC（`K_geom_total`/`R_total` 或 S）、或 FEMM AC 单箔扫描定义独立模型目标与 tier；扩展几何/材料参数（d、plating、barrel、inlet、pad、铜厚、温度中至少关键维度）并构造 TEST 与 VERIFY2 **不同几何族**、≥10 个独立 VERIFY2 点；校准 GPR 不确定度（覆盖率/可靠性图）；验证域外回退真实仿真。
   - 验收证据：新模型目录（metadata/evaluation/evaluation_verify2/逐点预测）、重复 0 组、TEST+VERIFY2 双 100% 域覆盖门禁日志、与 v003 对比表；旧 v003 保留不回写。

6. **P1 — 解除 PLECS 阻塞（需用户手动操作）并做整机联合验证**
   - 动作（需用户）：在 PLECS Preferences 确认 XML-RPC 启用 1080 并手动完全重启 PLECS；授权后先跑只读 `python scripts/run_plecs_live_probe.py --allow-rpc`（仅 `plecs.get`）；通过后对 `LLC16K.plecs` 只读副本运行轻载/额定/过载工况，导出绕组/谐振腔/开关电流波形与效率/损耗，记录模型 SHA-256、步长与求解器设置；把 RMS/谐波电流回灌 Dowell/FEMM/Maxwell。
   - 验收证据：端口监听与 RPC 响应记录、PLECS 仿真日志 + 紧凑 CSV/波形哈希、原模型 SHA-256 未变、RMS/谐波回灌接口测试；未获授权/重启前保持 `BLOCKED/UNVERIFIED`，不改注册表/首选项、不杀用户进程。

7. **P1/P2 — V0.1.4 数据接入验证/汇总脚本并对齐文档口径（低成本、高可信度收益）**
   - 动作：让 `build_report.py`/`V0_1_validation.json` 消费 V0.1.3/V0.1.4 真实求解（把 V01-10/V01-20 的旧能力探测字段与“已执行真实求解/仍非生产级”拆开；为交叉验证/2via/FEMM AC 扫描/核心材料/curated 增补动态校验项或至少让 `new_data_summary.py` 覆盖 via3d、18 组范围与宽度趋势）；`validate_maxwell_results.py` 支持 `artifacts/maxwell_via3d`（定义相应后验/门禁）；修正 `status_matrix.md` 标题与 M08/M10、`module_contracts.md` CI 数字；把一次托管 CI 运行结果（run ID/URL/摘要）落盘到 `artifacts/validation/` 以便离线复核。
   - 验收证据：重新生成的报告/validation/清单（542+ 文件哈希自校验）、`audit_delivery.py` VERIFIED、`new_data_summary` 含 via3d 与扫描范围。

8. **P2 — L4 实验协议与低能量测试板（从 0 到 1）**
   - 动作：先完成正式工程审查与安全计划（800 V+ 不加电），设计低能量过孔阵列/铜箔 coupon 测试板（4 线 DC 电阻、阻抗分析仪 AC 电阻扫频如 100 kHz/400 kHz/1 MHz、可选热像温升），复用 KiCad 研究板流程并单独评审；实现 `MeasurementResult` 入库（含仪器、夹具、温度、重复次数、不确定度、PDF/原始数据哈希）；对 L0–L3 做偏差分析（夹具/接触电阻/制造公差），校准/更新模型适用域与不确定度。
   - 验收证据：L4 数据条目、测量不确定度预算、L0–L3 vs L4 偏差表、独立的硬件放行审查记录（不在本仓库自动放行）；在此之前保持 NOT_RELEASED。

9. **P2 — 热/绝缘/EMC 最小原型**
   - 动作：建立集总热网络或 1-D/2-D 热原型（铜损 + 磁芯损耗 → 温升，含铜电阻温度反馈），先用 Fineline 193 K/W、Shen 2020 0.25 mm 趋势、Dixon 3F35 损耗做 sanity check，再与 L4 温升对照；建立 PCB 层间/过孔到边/异网络/磁芯-绕组爬电与电气间隙规则检查（参数化、作为设计检查项，不替代安规认证）；EMC 先建立寄生电容/共模路径清单与后续测量计划。
   - 验收证据：热原型代码与测试、限制说明、绝缘规则检查报告、与基准的对照表；所有结论仍为研究级。

10. **P2 — 多目标/多保真优化闭环（在前述模型与数据可用后）**
    - 动作：在耦合 DC、AC、L3、热/绝缘与 PLECS 工况约束下，将过孔/层序/箔宽厚/端接纳入统一多目标优化（NSGA-II/贝叶斯/多保真），目标含损耗、面积、温升、漏感、成本；对 Pareto 代表点用真实求解器抽检并与代理预测对照。
    - 验收证据：可复现优化日志与 Pareto 结果、代表点真实求解对照、超域回退记录；仍不代表制造放行。

---

## 6. 本次审计未复核项与证据边界

- **版本绑定**：全部结论绑定 `HEAD=8b717ac` 且审计开始时干净的工作树。审计期间并行会话持续写入的 24 个未跟踪 v015 文件（20:24 为 7 个，20:33 复核为 24 个；`ood_family_check_v015`、`airbox_sensitivity_v015`、`two_foil_proximity_v015`、`core_loss_examples_v015`、`llc_sim_plan_v015`、`planar3d_runner.py` 等）不属于该提交、未进入 542 清单、未被本审查读取或评价；若其后续被提交为新修订，清单哈希、测试数、报告与 CI 状态需重新生成并复核。受控文件在末段复核时无修改，542/542 清单复算仍全部匹配。
- **未重跑**任何测试或求解器：723 项测试结论仅来自保存的 `artifacts/test_log.txt` 与 validation 一致性；Maxwell/FEMM 物理数值仅从紧凑 JSON 读取、做算术核对（差值、R_ac=2P/I²、范围/趋势计数）与交叉引用，未独立重算 FEM（原始 `.aedt/.fem/.ans` 已删除，无法重解）。v015 并行脚本（如 `run_femm_ac_two_foil.py`、`run_femm_ac_airbox_sensitivity.py`）与本报告无关、未运行。
- **原始文件不可核对**：V0.1.4 的 347.29 MB 清理记录只能核对清单字节数、文件数、哈希字段与状态自洽；被删文件内容本轮无法重新计算哈希或读取。
- **托管 CI 状态 unknown**：未认证 GitHub API 对私有仓库返回 404、无 `gh`、仓库无 Actions 运行日志；CI run `52235345724` 的双版本成功无法在本只读会话独立确认。可确认的只是工作流矩阵、38/642 离线子集、提交历史两次 CI 可移植性修正与本地 `origin/main` push 记录。
- **未打开 Zotero/PDF**：curated 10 条基准的页码、短引文、PDF SHA-256 前缀与“人工回页复核”仅读取 `docs/research/curated_benchmarks_v014.md` 与 JSONL 字段，未独立回原 PDF 校验；OpenAlex/DOI 元数据未联网复核；41 条 Steinmetz 行的工程正确性未复核（与数据自身 caveat/未验证标注一致）。
- **主观评分**：§4.2 的 0–10 分与 22–27% 等百分比均为审计者主观加权判断，不是测量值；任何硬件/制造/绝缘/热/安规/EMC 结论保持 **NOT_RELEASED**。

---

## 附录：核心证据路径索引

| 证据 | 路径 |
|---|---|
| 本轮复核脚本/输出（仓库外） | `D:\Temp\19863\opencode\v014_audit_scan.py`、`v014_audit_scan_out.txt`、`v014_audit_tests.py`、`v014_audit_tests2.py` |
| 交付清单与自校验 | `artifacts/DELIVERY_MANIFEST.json`、`artifacts/validation/delivery_manifest_verification.json` |
| 动态验收与已知问题 | `artifacts/validation/V0_1_validation.json`、`artifacts/V0_1_RUN_REPORT.md` |
| 独立交付审计 | `artifacts/validation/independent_audit.json`、`scripts/audit_delivery.py` |
| 测试/CI | `artifacts/test_log.txt`、`.github/workflows/ci.yml`、`scripts/run_ci_checks.py` |
| 数据库与模型 | `databases/simulation_factory.sqlite`、`artifacts/models/via-coupon-kgeom-dc/v003/evaluation*.json` |
| Maxwell↔FEMM 交叉验证 | `artifacts/maxwell_v012/ac_crosscheck_femm2d.json`、`scripts/run_ac_crosscheck.py`、`tests/test_ac_crosscheck.py` |
| Maxwell 3D 2via | `artifacts/maxwell_via3d/via3d_live_summary.json`、`scripts/run_maxwell_via_live.py`、`src/planarmag/solvers/maxwell/via3d_runner.py` |
| Maxwell 独立校验 | `artifacts/validation/maxwell_validation_summary.json`、`scripts/validate_maxwell_results.py`、`artifacts/maxwell_v012/maxwell_3d_*.json` |
| FEMM AC 18 组扫描 | `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json`、`artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`、`scripts/run_femm_ac_foil_scan.py` |
| 核心材料注册 | `src/planarmag/analytical/core_materials.py`、`tests/test_core_materials.py`、`datasets/core_loss/steinmetz_parameters_v013.jsonl`、`docs/research/core_loss_materials_v013.md` |
| 人工文献基准与数据集 | `datasets/literature/curated_benchmark_points_v014.jsonl`、`docs/research/curated_benchmarks_v014.md`、`artifacts/validation/datasets_validation_v013.json`、`artifacts/validation/new_data_summary.md` |
| 模块状态与路线 | `docs/architecture/status_matrix.md`、`docs/roadmap/roadmap.md`、`docs/reviews/v013_progress_audit.md` |
| 并行未跟踪 v015 文件（未纳入；20:24 见 7 个 → 20:33 见 24 个，持续增长） | `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json`、`artifacts/data_factory/femm_ac_probe/{airbox_sensitivity,two_foil_proximity}_v015.json`、`artifacts/analytical/core_loss_examples_v015.json`、`artifacts/plecs_live/llc_sim_plan_v015.json`、`docs/research/{ood_family_check,via_3d_result_review}_v015.md`、`docs/workflows/l4_validation_plan_v015.md`、`scripts/run_ood_family_check.py`、`scripts/run_femm_ac_airbox_sensitivity.py`、`scripts/run_femm_ac_two_foil.py`、`scripts/run_femm_ac_mesh_convergence.py`、`scripts/run_femm_ac_multilayer.py`、`scripts/run_maxwell_via_validation.py`、`scripts/run_plecs_llc_sim.py`、`scripts/run_core_loss_examples.py`、`scripts/extract_oa_benchmarks_v015.py`、`src/planarmag/solvers/maxwell/planar3d_runner.py`、`tests/test_ood_family_check.py`、`tests/test_core_loss_examples.py`、`tests/test_plecs_llc_sim_script.py`（全部未跟踪、不属于 8b717ac，未读取/未运行） |
