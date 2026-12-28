# V0.1.3（c53d558）进度与成熟度独立审查

- 审计对象：`PlanarMag-Design-OS` 当前 `HEAD` = `c53d558e3a40409d730fdf067baff39ce7023929`（`main`，提交时间 2026-12-28 12:26:19 +0800，标题 `Fix offline CI portability: declare requests, platform-neutral symlink/path tests`；父提交 `fd3bc7e` = V0.1.3 主增量提交 2026-12-28 12:21:53 +0800）。
- 审计时间：2026-12-28（本地时区 +08:00，UTC 04:xx–05:xx 区间）。
- 审计方式：**只读独立复核**。未修改任何已有代码/数据/文档，未运行求解器（FEMM/Maxwell/PLECS/KiCad），未重跑测试套件，未执行 `git commit/push`；Python 一律 `-B`，SQLite 以 `mode=ro` 只读 URI 打开；复核脚本与输出只留在 `D:\Temp\19863\opencode\v013_audit_scan*.py` 及对应 `*_out.txt`。仓库内唯一新增文件是本 Markdown。
- 证据标签：**observation** = 本轮实际读到的文件/命令输出；**inference** = 由观察推导；**unknown** = 本轮无法取得或未复核。
- 硬件/制造状态：**NOT_RELEASED**（本轮未发现任何相反证据）。

---

## 1. 结论摘要

**总体判断：V0.1.3 的“软件工程与证据纪律”明显成熟且真实可复核；新增的真实求解/数据采集是真实运行但覆盖极窄；独立校验器对 Maxwell 数据给出总体 FAILED 是如实记录；距离“自动平面变压器设计平台”仍处于早期研究原型阶段（主观估计约 20–25%，见 §4，不是精确测量）。**

| 审计维度 | 结论 | 关键观察（均为 observation，另有标注除外） |
|---|---|---|
| Git/版本/工作区 | **VERIFIED** | `HEAD=c53d558`，`origin/main` 与 HEAD 一致（本地 remote-tracking ref），`git status --porcelain` 0 行；`pyproject.toml` 与 `__init__.py` 均为 `0.1.3` |
| 交付清单/哈希自校验 | **VERIFIED** | `artifacts/DELIVERY_MANIFEST.json` 524 条，本轮独立重算 **524/524 SHA-256 与 size 全部匹配**，0 缺失 0 不匹配；`delivery_manifest_verification.json` 记录一致；覆盖全部非 archive 受控文件（955 受控文件 = 524 清单 + 428 archive + 3 个排除的后续审计/清单文件） |
| 独立交付审计 | **VERIFIED** | `artifacts/validation/independent_audit.json`：`overall_status=VERIFIED`，6/6 项 VERIFIED（db_integrity、cross_split_duplicates、femm_l2_recompute、model_release_evaluation、delivery_manifest、kicad_drc_consistency），`problem_count=0` |
| 测试 | **VERIFIED（仅已有日志）** | `artifacts/test_log.txt`：`Ran 620 tests in 49.628s`，`OK (skipped=4)`，616 通过行；本轮未重跑 |
| 离线 CI | **PARTIAL / 托管端 UNVERIFIED** | `.github/workflows/ci.yml` 存在（push/PR/manual，Python 3.11/3.13，`python -B scripts/run_ci_checks.py`）；`run_ci_checks.py` 显式列 33 个离线模块；README/AGENTS 称 33 模块/539 测试，但保存的完整测试日志中这 33 模块合计 538 条（含 2 skip）；无 `gh` CLI、仓库内无托管运行日志，GitHub Actions 实际结果 **unknown** |
| 数据库/模型 | **VERIFIED（限于窄域 DC 2D 研究代理）** | SQLite `integrity_check=ok`；82 samples / 82 runs（L1_DOWELL 24 + L2_FEMM_2D 58）；L4=0；v001/v002 `CANDIDATE`，v003 `RELEASED_RESEARCH`；v003 TEST n=4 R²=0.99856 / MAPE 0.228% / max rel 0.366%，VERIFY2 n=5 R²=0.98919 / MAPE 0.595% / max rel 1.093%，域覆盖 TEST 与 VERIFY2 均 100%；本轮独立复算 58 条 L2 物理签名，跨 split 重复 **0** |
| Maxwell 3D 真实求解 | **PARTIAL / 校验总体 FAILED** | 单铜板 4 频点 `UNVERIFIED_LIVE`（与双面 1D 偏差 +0.10/+7.12/+44.86/+41.69%，最高频后验失败）；双箔 2 频点 `VERIFIED_LIVE`（对 Dowell m=1 −19.46%/−12.57%，仅在运行后验 20% 容差内通过，校验器默认 15% 会失败）；独立校验器 `overall_status=FAILED`，计数 **1 VERIFIED / 3 FAILED / 3 UNVERIFIED** |
| FEMM 2-D AC 探针 | **VERIFIED（仅单箔探针）** | `status=VERIFIED_LIVE_AC`，14/14 检查通过；10×0.5 mm 单铜箔 0/100/400 kHz，R_ac/R_dc=1.9205 / 3.7065；两档铜网格噪声 0.408%；无过孔/端接/磁芯/3D |
| FEMM 耦合 N=20 | **VERIFIED（DC 0 Hz 2-D，单几何族）** | 12/12 布局 VERIFIED（S=1.2145–1.5036，K_geom_total=1.1468–1.3287，孔壁损耗 0.2914–0.3608 W @66.64 A/20°C，0/12 满足 0.25 W）；最佳布局两档网格变化 ≤0.0216%；仍为 0 Hz 等温集总 R_b |
| PLECS | **BLOCKED / UNVERIFIED** | 端口 1080 未监听（TCP timeout，netstat 无监听），`rpc_call_attempted=false`，`live_simulation_executed=false`，20 个既有 PLECS 进程未触碰；仅只读静态解析 LLC16K.plecs（95 组件/70 连接/201 参数） |
| 数据集 | **VERIFIED（溯源与模式）；工程可用性未验证** | 13 文件 / 707 记录 / 0 failures / 79 warnings（65 duplicate_doi + 13 absolute_path + 1 unsupported_file_type）；片段与 Steinmetz 参数为未整理/未验证设计输入 |
| 临时文件清理 | **VERIFIED（清理记录）；原始文件不可恢复** | 记录可核实：Maxwell 465,306,366 B（6 工作目录/242 文件）+ FEMM 耦合 16,971,095 B + 耦合网格 3,197,140 B + FEMM AC 17,319,036 B + OA PDF 17,249,942 B = **520,043,579 B ≈ 520.04 MB（495.95 MiB）**；被删文件本轮无法重新哈希，只能核对清单与工具 |
| 生产级自动设计能力 | **NOT_RELEASED / 大部分未实现** | 无生产级 Maxwell 过孔/绕组/磁芯模型、无 PLECS 实跑、无 L4、无热/绝缘/EMC、无多目标优化闭环、无制造发布 |

---

## 2. 审计范围与方法

- 读取并交叉核对：`AGENTS.md`、`README.md`、`docs/architecture/status_matrix.md`、`docs/roadmap/roadmap.md`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/validation/V0_1_validation.json`、`artifacts/validation/independent_audit.json`、`artifacts/validation/delivery_manifest_verification.json`、`artifacts/validation/maxwell_validation_summary.json`、`artifacts/validation/new_data_summary.md`、`artifacts/validation/datasets_validation_v013.json`、`artifacts/maxwell_v012/*.json` 与 `README.md`/`SHA256SUMS.txt`/`session_cleanup_manifest.json`、`artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`、`artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`、`artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json`、`artifacts/plecs_live/probe_summary.json`、`artifacts/plecs_llc16k_structure.json`、`datasets/literature/oa_case_manifest_v013.json`、`datasets/literature/zotero_numeric_manifest_v013.json`、`datasets/literature/openalex_planar_summary_v013.json`、`datasets/external/mkf_winding_loss_reference_v013.json`、`.github/workflows/ci.yml`、`scripts/run_ci_checks.py`、`scripts/validate_maxwell_results.py`（默认阈值）、`.git` 元数据、`artifacts/DELIVERY_MANIFEST.json`、`artifacts/test_log.txt`。
- 独立重算（python `-B`，只读）：清单 524 条哈希/大小；SQLite 计数与完整性；58 条 L2 样本物理签名去重（剔除 `coupon_id`/`family` 等标识后比较 `params_json`）；测试日志模块/断言行统计；Maxwell 每文件清理字节汇总；FEMM/OA 清理字节汇总；`artifacts/maxwell_v012/SHA256SUMS.txt` 逐条核验（10/10 匹配）；仓库中求解器原始扩展名清点（`archive` 外仅 74 个 `.fec` + 74 个 `.anc` 历史 V0.1/V0.1.2 FEMM 原始文件，无 `.aedt/.fem/.ans/.pdf`）。
- 未做：重跑 unittest、运行 `run_ci_checks.py`、调用任何求解器、打开外部 Zotero 库、复算 Maxwell/FEMM 物理场（无原始工程文件，已按策略删除）。
- **工作区并发变化（observation）**：审计开始时 `git status --porcelain=v1` 为 0 行；写完本文件后复核时，工作树出现**非本审计产生**的未提交改动：` M src/planarmag/solvers/maxwell/via3d_runner.py` 以及未跟踪 `artifacts/maxwell_v012/ac_crosscheck_femm2d.json`、`ac_crosscheck_femm2d.md`、`scripts/run_ac_crosscheck.py`、`scripts/run_femm_ac_foil_scan.py`、`tests/test_ac_crosscheck.py`。本轮只创建了 `docs/reviews/v013_progress_audit.md`（见 §3.1/§6）。**inference**：另一会话/进程在审计期间开始了 Maxwell–FEMM 2-D 交叉对照工作；这些新文件不属于 `c53d558`，本审查未读取、未纳入结论。

---

## 3. 实测核实结果

### 3.1 Git、版本与 CI（observation）

- `git status --porcelain=v1`：审计开始时 0 行（工作区干净，全部测量/哈希核对在此时点完成）。`git rev-parse HEAD` = `c53d558e3a40409d730fdf067baff39ce7023929`；`origin/main` 指向同一提交，`git log origin/main..HEAD` 与 `HEAD..origin/main` 均为空（本地 remote-tracking ref 同步；未访问 GitHub 远端，**unknown**：远端此刻是否一致）。
- **审计末段并发写入（observation）**：写完本文档后复核 `git status` 时出现 1 个已修改受控文件（`src/planarmag/solvers/maxwell/via3d_runner.py`）和 5 个非本文档的新未跟踪文件（`artifacts/maxwell_v012/ac_crosscheck_femm2d.json`/`.md`、`scripts/run_ac_crosscheck.py`、`scripts/run_femm_ac_foil_scan.py`、`tests/test_ac_crosscheck.py`）；它们不属于 `c53d558`，也非本轮写入（本轮仅有 `docs/reviews/v013_progress_audit.md`）。**inference**：并行会话正在开展 Maxwell–FEMM 2-D 交叉验证；**unknown**：其内容与质量（本轮未读取）。本审查的 524/524 清单结果对应 `c53d558` 干净工作树时点，若以当前工作树重算，清单将不再匹配这 1 个被修改文件与新增文件。
- 最近提交：`c53d558`（12:26:19 +0800，CI 可移植性修正）、`fd3bc7e`（12:21:53 +0800，V0.1.3 主增量）、`3207394`（V0.1.2）、`d857ec9`（V0.1.1）、`fa77043`（V0.1）。受控文件共 955 个（`git ls-files`）。
- 版本一致性：`pyproject.toml`=0.1.3、`src/planarmag/__init__.py`=0.1.3（与 `V0_1_validation.json.version_info.consistent=true` 一致）。
- CI 配置：`.github/workflows/ci.yml` 在 `push` / `pull_request` / `workflow_dispatch` 下运行 `ubuntu-latest` × Python `3.11`/`3.13`，只安装 `pyproject.toml` 基础依赖后执行 `python -B scripts/run_ci_checks.py`，不调用本机求解器。
- `scripts/run_ci_checks.py` 的 `OFFLINE_TESTS` 显式为 **33 个模块**，`EXCLUDED_TESTS` 列出 10 个不运行的模块及原因；脚本以子进程返回码与 `Ran N tests` 行判定，0 测试或缺失模块记 FAIL，不把未运行模块计为通过。
- **observation**：`artifacts/test_log.txt` 中属于这 33 个模块的测试条目合计 **538 条（其中 2 skip：`test_femm_ac_probe` 1、`test_coupled_mesh_sensitivity` 1）**，与 README/AGENTS/roadmap 中“33 模块 / 539 测试”差 1 条。**inference**：539 可能来自某次本机 Windows 实际运行 `run_ci_checks.py` 的结果（`test_plecs_adapter_unit` 等含仅 Windows 运行的宿主测试，Linux 上会 skip），与完整套件日志口径不同；**unknown**：未找到 `run_ci_checks.py` 的实际输出日志或 GitHub Actions 运行记录，本轮未运行它验证。
- **unknown**：GitHub 托管 CI 的实际通过/失败状态。本机无 `gh` 命令，仓库内没有 Actions 运行导出；只能确认工作流文件与 `c53d558` 已推到 `origin/main`（本地 ref 口径）。因此 CI 状态记为 **PARTIAL/UNVERIFIED**，不是 VERIFIED。

### 3.2 交付清单、验证 JSON 与独立审计（observation）

- `artifacts/DELIVERY_MANIFEST.json`：`version=0.1.3`，`generated_at=2026-12-28T04:26:13+00:00`，`files` **524** 条。
  - 本轮对工作树逐条重算：**524/524 存在，SHA-256 全部匹配，字节数全部匹配，0 缺失，0 不匹配**。
  - 覆盖范围：955 个受控文件 = 524 清单条目 + 428 个 `artifacts/archive/**`（有意排除）+ 3 个后续文件（`artifacts/DELIVERY_MANIFEST.json`、`artifacts/validation/delivery_manifest_verification.json`、`artifacts/validation/independent_audit.json`）。**未发现“受控但不在 archive/排除名单却漏出清单”的文件**（清单 524 条全部为已跟踪文件）。
  - `artifacts/validation/delivery_manifest_verification.json`：`checked=524, missing=[], mismatched=[], status=VERIFIED`，与本轮独立复算一致。
- `artifacts/validation/V0_1_validation.json`：`target_id=PM-DOS-V0.1.3`、`generated_at=2026-12-28T04:26:12+00:00`、`overall_status=VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`、`hardware_release_status=NOT_RELEASED`；V01-01..V01-20 中 VERIFIED 19 / FAILED 0 / UNVERIFIED 1（V01-20）；known issues：KI-01 CLOSED、KI-04 CLOSED，KI-02 / KI-03 / KI-05 OPEN。
- `artifacts/validation/independent_audit.json`：`overall_status=VERIFIED`，`all_required_verified=true`，6 项必需检查全部 VERIFIED，`item_status_counts={'VERIFIED':6,'FAILED':0,'UNVERIFIED':0}`，`problem_count=0`。本轮抽查其结论（DB 计数、重复 0、清单 524/524、模型指标）与独立复算一致。

### 3.3 测试（observation）

- `artifacts/test_log.txt` 尾部：`Ran 620 tests in 49.628s` / `OK (skipped=4)`；日志含 614 条带模块名的 `... ok` 行 + 2 条 docstring 形式 `... ok` 行 = **616 通过**，4 条 `skipped`（`test_coupled_mesh_sensitivity` 1、`test_femm_ac_probe` 1、`test_femm_coupled` 1、`test_femm_mesh_refined` 1），0 失败/错误。与 `V0_1_validation.json.tests` 一致。
- 日志覆盖 43 个测试模块 + 2 条类名解析未归入模块的通过行；V0.1.3 新增测试模块（`test_maxwell_live_benchmark` 31、`test_maxwell_models3d` 31、`test_maxwell_via3d_runner` 36、`test_validate_maxwell_results` 20、`test_compact_solver_artifacts` 20、`test_femm_ac_probe` 13+1 skip、`test_coupled_n20_full` 11、`test_coupled_mesh_sensitivity` 14+1 skip、`test_validate_datasets` 24、`test_plecs_live_probe` 24、`test_plecs_structure` 16、`test_summarize_new_data` 5、`test_external_datasets` 28、`test_core_loss_dataset` 8、`test_oa_case_extraction` 12、`test_openalex_planar_collect` 12、`test_zotero_numeric_mining` 17 等）在列。
- 测试全部为离线/模型级或使用本地固件；真实求解器测试为 opt-in，**620 项通过只证明软件行为与记录格式，不等于求解器物理正确性**（与 AGENTS.md 一致）。

### 3.4 数据库、代理模型与数据工厂（observation）

- SQLite `databases/simulation_factory.sqlite`（`mode=ro`）：`PRAGMA integrity_check=ok`；表行数 samples=82、runs=82、models=3、active_rounds=2；runs 状态全部 `PASSED`（82）。
- 分层/切分（与 `V0_1_validation.json` 一致）：

| tier | split | 数量 |
|---|---|---:|
| L1_DOWELL | UNASSIGNED | 24 |
| L2_FEMM_2D | FIT | 28 |
| L2_FEMM_2D | VAL | 4 |
| L2_FEMM_2D | TEST | 4 |
| L2_FEMM_2D | VERIFY | 5 |
| L2_FEMM_2D | VERIFY2 | 5 |
| L2_FEMM_2D | LAYOUT_SCAN | 12 |

- L2 共 58 = 模型数据 46 + 布局扫描 12；**L3（Maxwell）、L4（实验）样本数均为 0**；FEMM AC 探针与耦合 12 布局未写入该 DB（仅文件证据）。
- 模型表：`v001` `CANDIDATE`（bootstrap_ridge_poly2）、`v002` `CANDIDATE`（gpr，VERIFY-A 0/5、VERIFY2 1/5 域内被拒）、`v003` `RELEASED_RESEARCH`（gpr）。复算指标（`V0_1_validation.json` 与 `artifacts/models/via-coupon-kgeom-dc/v003/evaluation*.json` 一致）：
  - TEST：n=4，R²=0.998564，MAPE=0.22763%，max rel=0.36604%，MAE=0.003241；
  - VERIFY2：n=5，R²=0.989194，MAPE=0.59536%，max rel=1.09306%，MAE=0.009009；域覆盖 5/5=1.0；
  - VERIFY（信息性）：n=5，R²=0.995885，MAPE=0.40175%，域覆盖 5/5。
  - 适用范围：仅 2-D DC 固定 0 V 电极 coupon 的 `K_geom`（d=0.3 mm、plating=25 µm、barrel=1.6 mm、inlet=3.0 mm、pad=4.0 mm、copper=35 µm、edge=1.2 mm、T=20°C 固定），不适用于 AC/耦合/3D/热/制造。
- **本轮独立重复检查**：对 58 条 L2 样本剔除标识字段后的 `params_json` 做物理签名分组，得到 58 个唯一签名、**跨 split 重复签名 0 组**；与 `V0_1_validation.json.dynamic_checks.duplicates`（duplicate_group_count=0、cross_split_group_count=0）及 KI-01 CLOSED 一致。VERIFY 与 VERIFY2 均 5 点、同属 `r3_staggered` 族（KI-02 OPEN，`shared_test_verify2_groups=["r3_staggered"]`），但物理设计不重复。
- 主动学习/域扩展轮次 2 轮（AL-20261228T032346Z 预算 6、DOMAIN-EXP-20261228T032401Z 预算 10），`V0_1_validation.json` 记录全部 PASSED、入库 FIT、无 TEST 族命中；本轮未逐条复算其逐点结果，但 DB 与 validation 汇总一致。

### 3.5 Maxwell 3D 真实求解（observation；均为紧凑 JSON 记录，原始工程已删）

环境（`artifacts/maxwell_v012/README.md` 与各 JSON）：AEDT 2026 R1（`ansysedt.exe` 2026.1），PyAEDT `ansys.aedt.core` 1.9.0 非图形会话；运行期 `solution_type_runtime="AC Magnetic"`，损耗量 `SolidLoss`（`*.sd` 的 `SL(<W>)` 为权威值，与 PyAEDT 显示 mW 比值 0.001）。

**模型 A：单铜块 20×5×0.5 mm，σ=58 MS/m，1 A 峰值**（`maxwell_3d_block_eddy.json`）

| 频率 | R_ac (mΩ) | R_ac/R_dc | 相对双面 1D `Re[(z/2)coth(z/2)]` | 相对单面场 Dowell m=1（对照） |
|---:|---:|---:|---:|---:|
| 1 kHz | 0.138067 | 1.000983 | +0.096% | +0.069% |
| 10 kHz | 0.148025 | 1.073184 | +7.123% | +4.317% |
| 100 kHz | 0.233561 | 1.693316 | **+44.859%** | −28.104% |
| 400 kHz | 0.460298 | 3.337164 | **+41.692%** | −30.249% |

- 求解：`analyze_returned=true`、`is_solved=true`、73.75 s、5 个自适应 pass、总单元 26,131（铜内 11,981 四面体）；全部后验通过，除 `highest_frequency_within_20pct_of_analytic`（400 kHz FEM 比 3.3372 vs 解析 2.3552，误差 +41.69% > 20%）。
- 状态：**`UNVERIFIED_LIVE`**（`verified_live=false`，`failed_postchecks=["highest_frequency_within_20pct_of_analytic"]`）。记录文字将偏差归因于 5 mm 有限宽度边缘电流拥挤（未导出场图，**inference**）。
- 控制算例：长度 40 mm @100 kHz → R_ac/R_dc=1.6762（较 20 mm 的 1.6933 仅 −1.0%，误差 +43.39%，`UNVERIFIED_LIVE`）；厚度 0.1 mm @1.6 MHz（Δ=1.914）→ 1.6932（相对孤立板 +57.91%，相对单面场 −5.88%，`UNVERIFIED_LIVE`）。两控制算例为单频点，被校验器同时以 `frequency_point_count FAIL` 与 `slab_analytic_comparison FAIL` 记录。
- 粗网格探索（`maxwell_3d_block_eddy_coarse_100khz.json`）：8 pass 未收敛（AEDT 警告 `Adaptive Passes did not converge`），总单元 306（铜内 44），R_ac/R_dc=1.1203，比收敛网格低估 100 kHz 损耗 33.8%（`coarse_to_final_loss_ratio=0.6616`）；状态 `UNVERIFIED_LIVE`。

**模型 B：双铜箔 2×(20×5×0.5 mm)，0.2 mm 真空/绝缘间隙，反向 1 A 峰值**（`maxwell_3d_two_foils.json`）

| 频率 | 每片 R_ac/R_dc | 相对单面场 Dowell m=1（匹配参考） | 相对双面 1D（对照） | SolidLoss 总 |
|---:|---:|---:|---:|---:|
| 100 kHz | **1.896887** | **−19.461%** | +62.274% | 2.6164e-4 W |
| 400 kHz | **4.182913** | −12.571% | +77.601% | 5.7696e-4 W |

- 求解：`is_solved=true`、97.53 s、5 个自适应 pass、总单元 53,966（`cu_foil_1` 15,013 + `cu_foil_2` 15,070 四面体）；后验 `highest_frequency_within_20pct_of_analytic.passed=true`（最高频误差 −12.57% 在 20% 容差内）。
- 状态：**`VERIFIED_LIVE`**（`verified_live=true`，`failed_postchecks=[]`）。**限定**：只在运行后验 20% 容差内通过；`scripts/validate_maxwell_results.py` 的 `DEFAULT_SLAB_REL_TOL = 0.15`，100 kHz 的 −19.46% 超出 15% 默认阈值（**inference**：按默认阈值重跑会新增一条 FAIL；本轮未重跑校验器）。无 ≤10 kHz 点，直流尺度检查 `applicable=false`。

**独立校验器汇总**（`artifacts/validation/maxwell_validation_summary.json`）

- `overall_status="FAILED"`，`overall_reason="3 file(s) failed required validation checks (n_verified=1, n_unverified=3)"`；`counts={verified:1, failed:3, unverified:3}`；`problems` 17 条；`thresholds.slab_relative_error_max=0.2`（本轮运行使用 `--slab-tolerance 0.20`）。
- 逐文件：`maxwell_3d_two_foils.json` = VERIFIED；`maxwell_3d_block_eddy.json`（slab max_rel_error=0.44859 > 0.200）、`maxwell_3d_block_length40_control_100khz.json`（误差 0.4339 且单频点）、`maxwell_3d_block_thin_control_1p6mhz.json`（误差 0.5791 且单频点）= FAILED；`exploratory_failures.json`、`maxwell_3d_block_eddy_coarse_100khz.json`、`session_cleanup_manifest.json` = UNVERIFIED（辅助记录，非完整结果记录）。
- 失败记录 `exploratory_failures.json`：首个探针 `analyze=False`，AEDT 报错 `Illegal external terminal 'I_in': An external terminal must border the edge of the problem region...`，后修正 Region ±X 零偏置；该失败被保留在证据中而非丢弃。
- `artifacts/maxwell_v012/SHA256SUMS.txt` 10 个文件本轮逐条核对全部匹配；仓库无 `.aedt/.aedtresults/.sd` 等原始文件（仅 archive 外 148 个历史 FEMM `.fec/.anc`）。
- **observation（口径提示）**：`artifacts/validation/new_data_summary.md` 将 `maxwell_3d_block_eddy.json` 与 controls 标为 UNVERIFIED（另按 `verified_live=false` / `failed_postchecks` 非空判），与 JSON 的 `UNVERIFIED_LIVE` 一致；但摘要表第 1 节 coarse 探针一行显示 “1 Hz, 2 Hz, 3 Hz…+3” 频率列表，明显是把非频率数组误当频率解析（见 §3.11）。

### 3.6 FEMM 2-D AC 磁学探针（observation）

`artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`（`pyfemm 0.1.4`，FEMM 4.2 `fkern` time-harmonic planar；10×0.5 mm 单铜箔、深度 1 m、1 A 峰值串联电路、ρ=1.724e-8 Ω·m）：

| case | 频率 | 铜网格 (mm) | 节点/单元 | Re(V/I) (mΩ) | Im(V/I) (mΩ) | R_ac/R_dc | 块积分损耗 (W) | 等效 L (µH) |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| dc_0hz_fine | 0 | 0.015 | 32,734 / 65,219 | 3.4480 | 0 | 1（基准） | 0.003448 | — |
| ac_100khz_fine | 100 kHz | 0.015 | 32,734 / 65,219 | 6.62187 | 197.378 | **1.92050** | 0.00331094 | 0.314137 |
| ac_400khz_fine | 400 kHz | 0.015 | 32,734 / 65,219 | 12.78005 | 780.409 | **3.70651** | 0.00639003 | 0.310515 |
| ac_400khz_coarse | 400 kHz | 0.025 | 15,781 / 31,313 | 12.83214 | 780.282 | 3.72172 | 0.00641607 | 0.310464 |

- 状态 `VERIFIED_LIVE_AC`；`validation_checks` 14/14 通过：DC 解析匹配误差 5.66e-15、DC/AC 电流约束误差 0、功率恒等残差 3.88e-10（100 kHz）/ 6.80e-11（400 kHz）、R_ac>R_dc、R_ac 随频率递增（+0.00616 Ω）、等效电感跨频率稳定（1.15%）、400 kHz 两档铜网格相对差 **0.40755% ≤ 1%**。
- 1-D 参照（`one_d_references`，仅合理性括号检查，不是门禁）：100 kHz 时 R_ac/R_dc 落在双面对称 1D 1.16897 与单面 Dowell m=1 2.35534 之间（距对称板 +64.29%，距 m=1 −18.46%）；400 kHz 落在 2.35534 与 4.78457 之间（距对称板 +57.37%，距 m=1 −22.53%）；`between_1d_brackets=true`。
- 局限（JSON `limitations` 原文要点）：2-D 平面挤出单孤立矩形箔，无 3-D 端接/过孔/引线/端部效应；无磁芯、无相邻匝/层邻近效应；单串联回路只读自阻抗；FEMM AC 块积分（type 4）为峰值电流下的时间平均损耗。**不是生产 AC 适配器，未接入 DB/代理**。
- 清理：`raw_artifacts` 8 文件、17,319,036 B、`all_deleted=true`、`temp_dir_exists_after_cleanup=false`。

### 3.7 FEMM 耦合 N=20 全布局与网格敏感性（observation）

`artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`：

- `status=VERIFIED`、`verified=true`、`complete=true`；12/12 布局 VERIFIED、0 失败；每布局 N+1=21 次多端口导纳提取求解（另加直接 FEMM 复验），`checks` 全部为 true（`all_12_layouts_attempted`、`unique_coupon_ids`、`expected_12_coupon_ids_match_scan`、`all_layouts_verified`、`raw_temp_dir_deleted`）。
- 汇总（`summary`）：
  - 耦合均流因子 S = **1.214530–1.503629**（均值 1.345919；最好 `layout20-r5c4-rect-p1.0`，最差 `layout20-r4c5-staggered-p1.4`）；
  - K_geom_total = **1.146803–1.328674**（均值 1.227317）；K_geom_sheet = 1.130706–1.287092；
  - R_total_eff = **0.322679–0.373853 mΩ**（片层 0.257055–0.292608 mΩ + 孔壁有效 0.065624–0.081245 mΩ）；
  - 单孔电流 max/mean = 1.7981–2.5270，min/mean = 0.3155–0.5006；
  - 损耗预算（66.64 A RMS、20°C、真实 R_b）：孔壁损耗 **0.291429–0.360799 W**，**0/12 满足 0.25 W**（`pass_count_label="0/12"`）；固定 S 假设反推 N_min≈24–29（见 README/报告；JSON 中为派生说明）。
- 仍为 **0 Hz、2-D planar、单铜层、等温、集总恒阻 R_b(T)**；不可与固定 0 V 代理目标 `K_geom` 混用。旧固定 0 V 结果（同 12 布局）：S 3.305–4.527、K_geom_total 1.4628–1.7727、孔壁损耗 0.793–1.086 W、0/12 满足 0.25 W（见 `V0_1_RUN_REPORT.md` §3）。
- 清理：12 布局各 7 文件，共 84 文件、**16,971,095 B = 16.97 MB（16.18 MiB）**；`raw_temp_dir_deleted=true`。
- 网格敏感性 `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json`（最佳布局 `layout20-r5c4-rect-p1.0`，0.15 mm/12° 与 0.10 mm/6° 两档）：
  - 节点 6,209 → 9,553，单元 12,185 → 18,832；`mesh_refinement_effective=true`；
  - S 相对变化 0.01120%，K_geom_total 0.01743%，全部记录指标最大相对变化 **0.02157%**（远小于 2% 容差）；直接 FEMM 复验与网络 KCL/能量/功率恒等检查全过；
  - 清理 `cleanup` 10 文件、**3,197,140 B = 3.20 MB（3.05 MiB）**，`removed=true`、`completed=true`。
  - 局限：仅最佳布局 2 档、0 Hz DC；不是 AC 或 3-D 网格收敛证据。

### 3.8 PLECS（observation）

- `artifacts/plecs_live/probe_summary.json`：`status="UNVERIFIED"`、`verified_live=false`、`block_code="BLOCKED_PORT_NOT_LISTENING"`、`blocked=true`、`rpc_call_attempted=false`、`live_simulation_executed=false`、`mode="read_only"`。端口检查：`127.0.0.1:1080` TCP 连接 `TIMEOUT`（`listening=false`），`netstat -ano -p TCP` 无 1080 监听 socket；只读 `tasklist` 记录到 20 个既有 `PLECS.exe` 进程，未启动/停止/重启任何进程，未改注册表/首选项，未调用 `plecs.*` RPC。
- `artifacts/plecs_llc16k_structure.json`：`status="PARSED"`、`read_only=true`、`executed=false`、`simulation_executed=false`、`model_modified=false`；模型源 `LLC16K.plecs`（100,882 B，SHA-256 `8b416f4b…` 解析前后未变）只读解析出 **95 组件、70 连接（Signal 42 + Wire 28）、201 参数块、3 端子、33 probe、4 scope、1 个 CScript、167 条初始化赋值**；组件类型计数（Ammeter 1、Capacitor 11、Inductor 4、Mosfet 8、MosfetWithDiode 2、Resistor 16、Transformer 1、VoltageSource 2 等）。**这是静态结构提取，不是仿真结果**。
- 下一步需用户操作（`probe_summary.next_steps`）：在 PLECS Preferences 确认 RPC/XML-RPC 启用 1080 并**手动完全重启** PLECS，授权后先跑 `python scripts/run_plecs_live_probe.py --allow-rpc`（仅 `plecs.get`）。

### 3.9 数据集与文献采集（observation）

`artifacts/validation/datasets_validation_v013.json`：`status="VERIFIED"`、`exit_code=0`、`file_count=13`、`records=707`、`failure_count=0`、`warning_count=79`。

| 文件（`datasets/` 下） | 记录 | warnings | 说明 |
|---|---:|---:|---|
| `core_loss/steinmetz_parameters_v013.jsonl` | 41 | 0 | 10 种铁氧体厂商来源参数（3C90 workbook 与 datasheet 差异、N87 局部拟合等 caveat 见 AGENTS/研究文档）；**不是自动验证的设计输入** |
| `literature/openalex_planar_records_v013.jsonl` | 108 | 5 | OpenAlex 14/14 查询、108 唯一记录（99 DOI、37 OA URL） |
| `literature/zotero_numeric_extracts_v013.jsonl` | 496 | 56 | 114 篇本地 PDF（106 篇命中、2,199 页）→ 496 条片段；`UNVERIFIED_SNIPPET_NOT_CURATED`；Zotero 只读 URI `mode=ro&immutable=1` |
| `literature/oa_case_extracts_v013.jsonl` | 40 | 4 | 4 篇 OA 论文，40 条片段；8 次下载尝试/4 篇入库 |
| `external/mkf_winding_loss_reference_v013.json` | 11（cases） | 13 | MKF（MIT）11 case、n_points 合计 **86** 个 R_ac/R_dc 参考点；`status=UNVERIFIED`，仅外部参考、不得直接入训练集 |
| `external/mas_examples/*.json` | 4×1 | 0 | 4 个 MAS 样例（Apache-2.0，provenance 包装） |
| 4 个 manifest/summary JSON | 1/4/1/1 | 0 | 来源清单与摘要 |

- warnings 构成：**65 duplicate_doi + 13 absolute_path + 1 unsupported_file_type**。`absolute_path` 来自 MKF 上游源码注释中的 `/home/...` 路径（记录在 provenance，保留原文）；`unsupported_file_type` 指向 `datasets/external/mkf_sources/TestWindingLosses.h`（`.h` 文件不属于 13 个已验证数据文件之一，按策略应移至 `docs/research/` 或记录豁免）。
- OA PDF 清理（`datasets/literature/oa_case_manifest_v013.json`）：`downloads.details` 8 条，`cleanup_deleted=true` 且 `cleanup_verified_absent=true` 共 8 条，字节合计 **17,249,942 B = 17.25 MB（16.45 MiB）**（含 4 篇成功解析 PDF 与 93 B 失败响应等临时文件）。
- 数据状态口径：`validate_datasets.py` 的 VERIFIED 只证明模式、provenance 字段、哈希与告警规则；**片段/Steinmetz 参数的工程正确性未逐条复核**（`status_matrix.md` 亦如此标注，与本轮观察一致）。

### 3.10 临时文件清理核查（observation）

| 来源 | 证据字段 | 文件数 | 记录字节 | MB（10⁶） | MiB（2²⁰） |
|---|---|---:|---:|---:|---:|
| Maxwell 模型 A 最终（`..._114041_a_final`） | `maxwell_3d_block_eddy.json.raw_cleanup` | 37 | 63,088,586 | 63.09 | 60.17 |
| Maxwell 模型 B 最终（`..._114041_b_final`） | `maxwell_3d_two_foils.json.raw_cleanup` | 37 | 130,762,807 | 130.76 | 124.71 |
| 被替代的首轮模型 B（`..._114041_b`） | `session_cleanup_manifest.json.removed_workdirs[1]` | 37 | 130,762,808 | 130.76 | 124.71 |
| 长度 40 mm 控制（`..._114041_len40`） | `maxwell_3d_block_length40_control_100khz.json.raw_cleanup` | 36 | 99,163,706 | 99.16 | 94.57 |
| 厚度 0.1 mm 控制（`..._114041_thin`） | `maxwell_3d_block_thin_control_1p6mhz.json.raw_cleanup` | 38 | 40,871,795 | 40.87 | 38.98 |
| 探索/粗网格探针（`..._114041`，含 probe_a..a4） | `session_cleanup_manifest.json.removed_workdirs[0]` 与 coarse JSON `raw_cleanup`（同一目录，只计一次） | 57 | 656,664 | 0.66 | 0.63 |
| **Maxwell 小计** | | **242** | **465,306,366** | **465.31** | **443.75** |
| FEMM 耦合 N=20 全 12 布局 | `n20_coupled_full_summary.json.layouts[*].raw_artifacts` | 84 | 16,971,095 | 16.97 | 16.18 |
| FEMM 耦合网格敏感性 | `n20_mesh_sensitivity.json.cleanup.total_bytes` | 10 | 3,197,140 | 3.20 | 3.05 |
| FEMM 2-D AC 探针 | `ac_magnetics_probe.json.raw_artifacts.total_bytes` | 8 | 17,319,036 | 17.32 | 16.52 |
| OA PDF/临时下载 | `oa_case_manifest_v013.json.downloads.details[*].cleanup_bytes` | 8 | 17,249,942 | 17.25 | 16.45 |
| **合计** | | **352** | **520,043,579** | **520.04** | **495.95** |

- 前三处口径核对：README/报告写 FEMM 耦合 “16.18 MB / 3.05 MB”，是 **MiB** 数值；任务提示的 “16.97 MB / 3.20 MB” 是 **MB（10⁶）** 数值——两者对应同一批字节，均能由 JSON 核实。Maxwell “~465 MB” 为 MB 口径（443.75 MiB），核实一致（5 个最终/控制 JSON 的 `raw_cleanup` 合计 334,543,558 B，加上 `session_cleanup_manifest` 中首轮被替代模型 B 的 130,762,808 B = 465,306,366 B）。
- 清理清单状态均为 `deleted_after_hash_manifest` / `removed=true`；但被删的 `.aedt/.aedtresults/.fem/.ans/PDF` **本轮无法重新计算哈希或读取**，上述只是对已保存清单的加总与自洽核查（`unknown`：删除后无法独立证明清单中每个哈希曾对应实际文件内容，仅能依赖生成时工具与清单）。仓库 `archive/` 外无残留 `.aedt/.fem/.ans/.pdf`，仅 148 个历史受控 `.fec/.anc` FEMM 原始文件（V0.1/V0.1.2 证据，按策略不追溯删除）。

### 3.11 文档/验证口径一致性观察（observation；影响评估见 inference）

1. **V01-20 与能力探测字段滞后于 V0.1.3 新证据**：`artifacts/capability/capability_report.json` 生成于 `2026-12-28T03:22:21+00:00`，早于 Maxwell 实跑（约 03:55–04:04 UTC）、FEMM 耦合（03:43–03:44 UTC）和 FEMM AC 探针；`V0_1_validation.json` 的 V01-10/V01-20 仍读取 `maxwell_live_solve_executed=false`，V01-20 `measured.femm_ac_eddy_current="NOT_RUN / NOT_SUPPORTED_BY_FEMM_CURRENT_FLOW..."`。而 `V0_1_RUN_REPORT.md` §10 与 `artifacts/maxwell_v012/`、`femm_ac_probe/` 明确记录了真实求解。**inference**：V01-20 的意图是把“生产级 AC/3D/PLECS/L4/制造放行”留在 UNVERIFIED 范围内，但现有字段与文字会让读者误以为 V0.1.3 没有跑过任何 Maxwell/FEMM AC；验收脚本尚未消费 V0.1.3 新数据，属于报告/门禁集成债，不是数据造假。
2. **`docs/architecture/status_matrix.md` 局部未同步**：标题仍为“PM-DOS V0.1.2 模块状态矩阵”（正文含 V0.1.3 行）；M10 行“未实现/限制”仍写“仅 2 个 N=20 布局耦合实跑”，而 `n20_full` 已覆盖全部 12 布局（同一文档 M07 与新增行已更新为 12 布局）。**inference**：增量编辑遗漏，无实质影响。
3. **`artifacts/validation/new_data_summary.md`**：35 项中 VERIFIED 10 / UNVERIFIED 23 / NOT_FOUND 2（`datasets/README*`、`artifacts/pelec*`）；其中第 1 节 coarse 探针频率列表显示 “1 Hz, 2 Hz, …” 与 JSON 实际单点 100 kHz 不符（解析脚本把非频率数组当频率）；MAS 样例在摘要中记 UNVERIFIED（0/1 provenance），而 `validate_datasets.py` 因外包装 provenance 记为 VERIFIED。**inference**：辅助汇总脚本的小缺陷，不影响核心结论，但不应把 `new_data_summary` 的 UNVERIFIED 计数当作数据不可用的唯一依据。
4. **数据集目录**：`datasets/external/mkf_sources/TestWindingLosses.h` 触发 `unsupported_file_type` 告警（AGENTS 策略要求 datasets 只用 json/jsonl，其余移至 `docs/research/`）；79 条 warning 已在验证 JSON 中保留、未失败。
5. **CI 数量口径**：README/AGENTS/roadmap 称离线 CI “33 模块 / 539 测试”，本轮从保存日志能核出的 33 模块合计 538（含 2 skip）；差异 1 条的原因本轮未定（见 §3.1），托管 CI 状态未验证。

---

## 4. 当前成熟度与距离“自动平面变压器设计平台”

### 4.1 状态分类（基于第 3 节证据）

- **VERIFIED（在本轮可复核范围内成立）**：
  - 软件工程底座：版本一致、Git 干净、524/524 交付清单 SHA-256 自校验、独立交付审计 6/6 VERIFIED、620 项测试保存日志 616 通过/4 按设计跳过、JSON Schema 19 个、SQLite 完整性 ok。
  - 可追溯数据工厂：82 样本/82 运行（L1 24 + L2 FEMM DC 58）、58/58 L2 PASSED、KCL 最大相对残差 8.26e-14、跨 split 物理重复 0（本轮独立复核）、`--fresh` 归档机制与回滚测试。
  - 窄域研究代理 v003：在固定几何/材料参数与 8 维特征域内 TEST/VERIFY2 100% 覆盖且指标满足门禁（R²≈0.999/0.989），状态口径克制（`RELEASED_RESEARCH`，非制造放行）。
  - 真实求解“执行与记录”：FEMM 2-D DC 58 次、FEMM 耦合 3×3 + 12 布局（每布局 21+ 次求解）及 1 布局 2 档网格、FEMM 2-D AC 探针（0/100/400 kHz + 网格噪声）、Maxwell 3D 模型 A（1/10/100/400 kHz）与 B（100/400 kHz）及 2 个控制 + 1 粗网格探索；AEDT `is_solved=true`、自适应 pass/网格/`.sd` 原始值/清理清单完整。
  - 文献/数据溯源：13 文件、707 记录、0 failures、79 warnings、OA PDF 17.25 MB 哈希后删除；Zotero 只读扫描 114 PDF → 496 片段。
  - 清理与留存：520.04 MB 临时原始文件记录后删除；[archive 保留策略与工具测试]。
- **PARTIAL（真实但范围受限/未闭环）**：
  - Maxwell 3D：两个 coupon（单块、双箔）跑通；单块未过 1D 20% 后验（`UNVERIFIED_LIVE`），双箔仅在 20% 容差内 `VERIFIED_LIVE`（15% 默认更严阈值不通过）；无过孔、完整绕组、磁芯、端接、漏感/寄生电容；`via3d_runner` 仅 dry-run；无多档系统网格收敛。
  - FEMM AC：单箔 2-D 单端口探针 `VERIFIED_LIVE_AC`，无过孔/端接/磁芯/多层邻近效应，未按频点扫 1/10 kHz、未接入数据工厂/DB/代理。
  - FEMM 耦合：12 个 N=20 布局（仍同一 N=20/同一 0.3 mm 孔径/同一 25 µm 孔铜/20°C 几何族），0 Hz DC 等温集总 R_b，0/12 满足 0.25 W 预算；网格敏感性只有最佳布局 2 档；未覆盖 46 个模型 coupon，未以耦合目标重训代理。
  - 代理模型：仅窄域 DC 2D 固定 0 V coupon 的 `K_geom`；VERIFY2 仅 5 点且与 TEST 同属 `r3_staggered` 族（KI-02），恒定参数不可外推（KI-05），GPR 不确定度未校准。
  - 设计生成/EDA：仅研究 coupon，KiCad DRC 0 违规/0 未连接但不生成制造包；绕组仅拓扑/层序综合，无物理端接/过孔/绝缘净空；几何仅 2D 平面/等宽出线/矩形-45° 螺旋，无完整变压器叠层/磁芯/器件布局。
  - 文献/核心损耗：Steinmetz 41 行、MKF 86 点、Zotero/OA 片段均未完成工程复核，未接入损耗/热预算或代理。
- **UNVERIFIED / BLOCKED**：
  - PLECS 实跑（端口 1080 未监听，`BLOCKED_PORT_NOT_LISTENING`，未发起 RPC，无波形/损耗/效率结果）。
  - GitHub 托管 CI 实际运行结果（本轮无网络/gh 工具与运行记录）。
  - Maxwell 偏差机理：有限宽度边缘效应是记录中的推断，未导出场图/电流密度分布验证。
  - 文献片段与 Steinmetz 参数的物理正确性/适用性逐条未验证。
- **FAILED（如实保留的失败项）**：
  - Maxwell 独立校验器总体 `FAILED`（1 VERIFIED / 3 FAILED / 3 UNVERIFIED）：单块与两个控制超过 1D 判据（max rel error 44.86% / 43.39% / 57.91%，阈值 20%），两个控制仅单频点；粗网格探索未收敛（306 单元、铜内 44 四面体，低估损耗 33.8%）；`probe_a2` 外部端子报错（已修正并保留记录）。
  - 默认 15% 阈值下双箔 100 kHz 的 −19.46% 亦不通过（按代码默认值的推断）。
- **NOT_RELEASED（全部物理硬件/制造）**：
  - 任何 PCB 制造、800 V/高压绝缘、热、局放、安规、EMC、样机加电与模型制造发布均未做，全部 `NOT_RELEASED`。

### 4.2 主观成熟度评估（明确标注：主观判断，不是测量值）

> 下表的 0–10 分与整体百分比是**审计者依据第 3 节证据的主观加权判断**，用于传达“差多远”，不是客观测量，不同权重会得到不同结果；不应被引用为精确进度指标。

| 能力维度 | 主观评分（0–10） | 主要依据 |
|---|---:|---|
| 证据链/审计/清理/可复现记录 | 8 | 524/524 清单、独立审计 6/6、原始文件哈希清单、状态口径大多诚实 |
| 软件架构/协议/Schema/离线测试 | 7 | 19 Schema、620 测试（4 skip）、10 个离线排除模块有明确理由；CI 托管结果与少量文档漂移扣分 |
| L0/L1 解析与 DC 2D 数据工厂 | 5 | 58 真实 FEMM DC、Dowell 层解析、v003 窄域高精度代理；但 46 模型 coupon 仅一个几何族/固定参数 |
| 耦合 DC 2D 研究 | 3.5 | 12 布局 + 网格敏感性完整，但单一 N=20 几何、0 Hz、未重训代理、预算 0/12 通过 |
| 2-D AC（FEMM） | 2 | 仅单箔 10×0.5 mm 探针；无过孔/多层/磁芯/工厂接入 |
| 3-D AC（Maxwell） | 2 | 2 个 coupon 真实求解；模型 A 未过 1D 判据、校验总体 FAILED；无过孔/绕组/磁芯/网格收敛 |
| 系统级（PLECS）与波形耦合 | 1 | 阻塞；仅静态结构解析，无仿真/效率/波形 |
| 磁芯损耗/热/绝缘/EMC/机械 | 0.5–1 | iGSE/Steinmetz 仅公式与未验证参数行；无热/绝缘/EMC 模型与数据 |
| L4 实测校准/制造发布 | 0 | DB L4=0；无测量；NOT_RELEASED |

- **整体相对“自动平面变压器设计平台”**：**主观约 20–25%**（基础设施/证据纪律约 60–70%，但物理设计自动化与多物理闭环约 10–15%；按“从规格到可制造、经实测校准的自动设计闭环”加权）。依据：已有可运行协议 + 单点/窄域真实求解 + 研究代理 + 强审计；缺失的是从需求→磁芯/绕组/几何→3D/2D AC+磁芯+热+绝缘→系统仿真→优化→实测校准→制造的整条主干，且每一段目前最多只有 1–2 个 coupon 级证据。

### 4.3 已有 vs 缺失（相对“自动平面变压器设计平台”）

**已有（实证）**
- 统一协议/版本化 JSON Schema（19 个对象）、证据分层标签（L0–L4）与溯源纪律；`Param` 强制单位/provenance。
- L0：过孔/铜箔/涡流解析参考、Steinmetz/iGSE（无内置材料参数）；L1：经典与层解析 Dowell（高 Δ 稳定，互校 <1e-9）。
- 绕组连接图检查与层序综合（block/interleaved/custom → ConnectionGraph → Dowell）；矩形/45° 倒角平面螺旋几何、过孔阵列/出线多边形。
- L2：FEMM 4.2 DC 电流场 58 次真实求解 + 数据工厂 + 主动学习/域扩展 + 耦合孔壁电阻（3×3、12 个 N=20 布局、2 档网格）+ 单箔 2-D AC 探针。
- L3：Maxwell 3D AC Magnetic（AEDT 2026 R1 / PyAEDT 1.9.0）单块 4 频点、双箔 2 频点、2 控制、独立校验器与清理清单；`via3d_runner` API 计划（dry-run）。
- 研究代理 v003（窄域 DC 2D）、数据工厂 SQLite、归档/回滚/门禁。
- KiCad 10.0.3 研究 coupon 无界面生成/回读 + DRC 清零（非制造放行）。
- 文献/外部数据溯源（13 文件/707 记录）、只读 Zotero 扫描、PLECS 静态结构解析、清理工具、独立审计、离线 CI 配置。

**缺失（按对“自动设计平台”的必要性）**
- 生产级 Maxwell 3D 模型：参数化过孔/过孔阵列、完整多层绕组+端接+磁芯、漏感/励磁电感/交流电阻/涡流场、寄生电容（如需）、3-D 网格收敛与场图；`solvers/maxwell/adapter.py` 仍是未验证脚手架。
- FEMM 2-D AC 生产路径：多频点/几何扫描、多层邻近效应、与 DC/coupled 统一几何参数驱动、接入数据工厂与独立 L2 AC 层级。
- 磁芯损耗工程闭环：经过人工复核的 Steinmetz 参数（含温度/偏磁/频率范围/来源差异）、iGSE 与厂商曲线验证、磁芯损耗进入预算与热模型。
- 系统级 PLECS 实跑：真实 LLC/ISOP 工况波形与孔组/绕组 RMS/谐波电流，回灌 Dowell/FEMM/Maxwell；效率/ZVS/同步整流耦合。
- 热/绝缘/EMC/安规：热网络/热 FEM、温升数据、爬电/电气间隙/局部放电/绝缘耐压规则与测试（800 V+ 需正式工程审查与低能量测试计划）。
- 优化与代理：从规格到多目标（损耗/面积/成本/温升/漏感/绝缘）的连续参数优化（NSGA-II/贝叶斯/多保真），跨几何族且校准不确定度的代理模型与可靠域外回退；耦合目标/AC 目标/L3 数据重训。
- L4 实测：测量协议、样机/测试板、误差与不确定度管理、模型校准与漂移追踪（当前 MeasurementResult 仅协议）。
- 设计到制造：完整叠层/磁芯/器件布局、原理图/网表/Gerber/钻孔发布流程、制造规则库、设计生成与制造放行分离的工程审查。
- 工程化：CI 托管结果与本地完整套件闭环、报告/验证脚本消费 V0.1.3 新数据、清理全流程自动化与文档同步。

---

## 5. 按优先级的下一步建议（10 条）

> 排序原则：先消除“真实求解结果是否可信/可解释”的物理疑点（否则后续数据无基准），再补 3-D 生产模型与网格收敛，随后补 AC 扫描、PLECS、核心损耗、文献人工复核与代理重训，最后建热/绝缘/L4 与优化闭环。每条都给出可验收的证据形式；任何硬件结论仍保持 NOT_RELEASED。

1. **P0 — Maxwell 单铜板 vs 1-D 偏差的 2-D 交叉验证（闭合 `UNVERIFIED_LIVE` 物理疑点）**
   - 现状：20×5×0.5 mm 单铜板 100/400 kHz 比双面对称 1D 高 +44.9%/+41.7%，比单面场 Dowell m=1 低约 28–30%；长度翻倍仅 −1%，记录推断为有限宽度边缘效应，但无场图/2-D 交叉证据。
   - 动作：用现有 FEMM AC 探针（`ac_probe.py`）对同一横截面 5 mm×0.5 mm（及宽度扫描 1/2/5/10/20 mm、厚度 0.5 mm）在 1/10/100/400 kHz 做 2-D 有限宽 AC 求解；导出电流密度/损耗分布图；同步跑 Maxwell 宽箔控制（如 w=20/50 mm, t=0.1 mm 高 w/t，Δ≥2）以检验是否收敛到双面 1D。把 2-D FEMM、3-D Maxwell 与 1-D 两个边界的关系定量化。
   - 验收证据：新紧凑 JSON（几何/网格/频点/1-D 括号/场图 PNG 或截面曲线）；若 2-D FEMM 复现 3.337/1.693 量级，则边缘效应归因升级为 VERIFIED，否则重新定位（端接/求解器/单位约定）。

2. **P0 — Maxwell 3-D 网格收敛研究**
   - 现状：最终模型只有 5 个自适应 pass 的单一网格（A 26,131 单元；B 53,966 单元），仅有“299 单元粗网格→收敛网格”的探索（耗损差 33.8%）和 ~2–3% 噪声观察；不构成网格收敛证据。
   - 动作：对 A、B 做 ≥3 档系统网格（skin-depth layers 1/2/3/4、tri max 1.0/0.5/0.25 mm、PercentRefinement、自适应 pass 上限提高，必要时频率自适应点改到 400 kHz），每档记录总单元/铜内单元/自适应 pass/`.sd` 原始 SolidLoss/R_ac；画出 R_ac vs 网格规模并给出相对变化与容差。把网格设置与结果差异写入校验器（如 `mesh_convergence` 检查项）。
   - 验收证据：每模型 ≥3 档真实求解 JSON + 收敛曲线 + 明确定义的 `mesh_converged` 判据（如最细两档变化 ≤2%），并通过独立校验器。

3. **P0/P1 — Maxwell 3-D 过孔与完整绕组模型（从 dry-run 到真实求解）**
   - 现状：`via3d_runner.py` 仅 dry-run API 计划；真实求解只有块/双箔 coupon。
   - 动作：先做单过孔/单孔筒（DC + AC，含孔壁铜厚、焊盘/反焊盘）与 FEMM 耦合 DC、L0 单孔 R 对照；再做 N=20 过孔阵列（与 `n20_full` 同几何）DC/低频验证，再升频到 100/400 kHz；随后加第二层箔/端接/多匝绕组与磁芯（按 roadmap A–E 分级），产出 R_ac、涡流损耗、局部电流拥挤、漏感/励磁电感（至少双箔/绕组），每步记录网格/状态/后验与非制造属性。
   - 验收证据：真实 `is_solved=true` 紧凑 JSON + 与 L0/FEMM 的定量对照 + 独立校验器条目；明确 `NOT_RELEASED`。

4. **P1 — FEMM AC 扫描与 Maxwell 交叉对照，纳入数据工厂独立层级**
   - 动作：扩展 `ac_probe.py` 为参数化多 case 扫描：频率 1/10/100/400 kHz、箔宽/厚/间距/层数变化（先 1–2 层），做 ≥3 档网格；与 Maxwell 模型 A/B 同几何对照（2-D vs 3-D 差即端接/3-D 修正）；把结果作为独立 `L2_FEMM_2D_AC` 层级写入 SQLite/data_factory（不混入 DC 固定 0 V 目标，不直接训练），记录求解器版本/网格/边界条件/清理清单。
   - 验收证据：扫描 summary JSON + 每个代表 case 的网格噪声/功率恒等/KCL 检查 + 与 Maxwell 对照表；DB 新 tier 计数与清单自校验一致。

5. **P1 — 解除 PLECS 阻塞（需用户手动操作），再推进整机联合验证**
   - 动作（需用户）：用户手动在 PLECS Preferences 的 General/XML-RPC 项确认/启用 RPC 端口 1080，并完全关闭后重启 PLECS；确认无其他实例占用 1080 后，由用户授权执行 `python scripts/run_plecs_live_probe.py --allow-rpc`（只发 `plecs.get`，零副作用）。验证通过后，用 `LLC16K.plecs` 的只读副本（保持原文件 SHA-256 不变）在授权会话中加载并运行标称/轻载/过载工况，导出绕组/谐振腔/开关器件电流波形与效率/损耗（记录模型哈希、步长、求解器设置）。
   - 验收证据：端口监听与 RPC 响应记录；PLECS 仿真日志 + 波形/频谱哈希与紧凑 CSV；原模型 SHA-256 未变；把 RMS/谐波电流回灌 Dowell/FEMM 的接口测试。
   - 注：在无用户授权与重启前，保持 `BLOCKED/UNVERIFIED`，不修改注册表/首选项、不杀进程。

6. **P1 — 核心损耗数据人工复核并接入预算**
   - 动作：逐条人工复核 `datasets/core_loss/steinmetz_parameters_v013.jsonl` 41 行/10 材料：核对原始来源（Ferroxcube 8 种、TDK PC95/N87 等）的曲线/工况/单位，保留 3C90 workbook 与 datasheet 差异、N87 局部拟合等 caveat 并标注适用范围（频率、B、温度、DC bias）；用厂商曲线验证 `analytical/core_loss.py` 的 Steinmetz/iGSE（含非正弦分段线性 B(t) 与温度外推边界）；确认无内置材料参数被当作真实数据。复核通过后，再作为带不确定度/适用域的 `manufacturer` 数据接入磁芯损耗预算（先离线评估，不直接进代理训练）。
   - 验收证据：逐行复核记录（source/snapshot hash/适用域/证据等级）+ 对比曲线 PNG + 与厂商曲线误差表 + 含磁芯损耗的 BENCHMARK-001/测试案例预算。

7. **P1 — 文献片段与公开基准的人工整理（从 UNVERIFIED 到可引用）**
   - 动作：优先人工核读 4 篇 OA 论文的 40 条片段（`oa_case_extracts_v013.jsonl`）与 Zotero 496 条片段的高价值子集（先按 DOI/主题筛选），核对工况、量纲、AC/DC 条件与图表取值；核对 MKF 86 个 R_ac/R_dc 点的 case 条件（`status=UNVERIFIED`）作为独立交叉验证集而非训练数据；处理 79 条 warnings（65 duplicate_doi 通过每片段 `source_record_id`/行号区分并保留原文 DOI；13 条 `/home/...` 仅存在于上游引文注释，记录为“上游原文保留”或脱敏；`.h` 文件移出 `datasets/` 或记录豁免），使 `validate_datasets.py` 的警告收敛且可审计。
   - 验收证据：人工整理的 curated JSONL（每条带证据等级 `PAPER_EXPERIMENT/PAPER_SIMULATION/...`、页码/表号/截图哈希、复核人/日期）；用这些基准检验 FEMM AC/Maxwell/Dowell 的对照报告。

8. **P1 — 耦合目标与 AC/L3 数据的代理重训与域扩展**
   - 动作：当前 v003 只拟合旧固定 0 V `K_geom`（DC 2D coupon），耦合模型输出（S、K_geom_total、R_total）与 AC/L3 数据都不在其目标/域内。先在独立实验目标上建立新模型（如 `via-coupon-coupled-dc`，明确目标/特征/层级，不与旧目标混合），用 12 布局 + 新 FEMM 耦合扫描（至少覆盖 d、plating、barrel、inlet、pad、铜厚、温度中的关键维度）扩充数据；为 TEST/VERIFY2 构造**不同几何族**的独立点（关闭 KI-02 单族问题）；对不确定度做校准检查（覆盖度/可靠性图）；保持 `CANDIDATE → RELEASED_RESEARCH` 门禁（TEST + VERIFY2 双 100% 域覆盖），绝不外推到 AC/热/制造。
   - 验收证据：新模型目录（metadata/evaluation/evaluation_verify2/逐点 prediction）、独立重复=0、门禁日志；旧 v003 保留作对比不回写。

9. **P2 — 热、绝缘、实验 L4 与多目标优化闭环**
   - 动作：建立热网络或热 FEM 原型（铜损/磁芯损耗→温升，含铜电阻温度反馈），先用合成/文献工况验证再接入实测；建立绝缘/爬电/电气间隙规则检查（PCB 层间、过孔到边/到异网络、磁芯-绕组），作为设计检查项而非认证；制定 L4 测量协议（低能量测试板/样机，先完成正式工程审查与安全计划，800 V+ 不轻率加电），把 `MeasurementResult` 落库并做 L0–L3 与实测偏差分析；在热/绝缘/成本/损耗约束下引入 NSGA-II/贝叶斯多目标与多保真；在此之前所有物理结论维持 NOT_RELEASED。
   - 验收证据：热/绝缘原型测试与限制说明、L4 数据条目与校准报告、可复现优化运行日志与 Pareto 结果；硬件放行独立审查（不在本仓库自动完成）。

10. **P2 — 对齐验收/汇总脚本与文档口径（小成本，可靠度收益大）**
    - 动作：让 `build_report.py`/`V0_1_validation.json` 消费 V0.1.3 Maxwell/FEMM AC/耦合/数据集/清理结果：把 V01-10/V01-20 的 `maxwell_live_solve_executed=false`、`femm_ac_eddy_current="NOT_RUN"` 拆分为“能力探针（旧）vs V0.1.3 真实求解（新，含状态/校验总体 FAILED）”两个字段，避免自相矛盾；修正 `status_matrix.md` 标题与 M10“仅 2 个布局”旧文字；修复 `new_data_summary.py` 对 coarse 探针频率字段的误解析与 MAS provenance 统计口径；统一 33 模块 CI 测试数（539 vs 538）并保存一次 `run_ci_checks.py` 输出或由托管 CI 结果佐证。
    - 验收证据：重新生成的 `V0_1_RUN_REPORT.md`、`V0_1_validation.json`、清单 524+ 文件哈希自校验、`audit_delivery.py` VERIFIED。

---

## 6. 本次审计未复核项与证据边界

- **版本绑定**：本审查结论绑定 `HEAD=c53d558` 且在审计开始时干净的工作树（`git status` 0 行）。审计末段出现的并发未提交改动（见 §3.1）不属于本审查对象，未核实、未纳入任何结论；若其被提交为新修订，清单哈希、测试数与 CI 状态需重新生成并复核。
- **未重跑**任何测试（620 项结论仅来自保存的 `artifacts/test_log.txt` 与 `V0_1_validation.json` 一致性）与任何求解器；Maxwell/FEMM 的物理数值本轮只从紧凑 JSON 读取与交叉核对，未独立重算 FEM（原始 `.aedt/.fem/.ans` 已删，无法重解）。
- **原始文件已不可核对**：清理总量与清单自洽性可核实（字节数、文件数、状态字段、工具测试记录），但被删文件的内容哈希本轮无法重新验证；`session_cleanup_manifest.json` 与最终模型 B 的 `raw_cleanup` 分属两个不同目录（首轮被替代 B 130,762,808 B 与最终 B 130,762,807 B），不是同一文件的矛盾。
- **托管 CI 状态 unknown**：`.github/workflows/ci.yml` 存在且 HEAD 已推到 `origin/main`（本地 ref 口径），但无 `gh` CLI、无网络查询、无仓库内 Actions 结果，无法确认 GitHub 上是否已实际跑过并变绿。
- **未打开 Zotero 数据库或外部 PDF**：Zotero 114 PDF/106 命中/496 片段仅核对 `datasets/literature/zotero_numeric_manifest_v013.json` 计数，未独立复核片段内容；OpenAlex/DOI 元数据未联网复核；Steinmetz 41 行与 MKF 86 点的工程正确性未复核（与数据自身 `UNVERIFIED` 标注一致）。
- **`new_data_summary.md` 的 35 项统计**仅读其文本与对应 JSON，个别解析缺陷已在 §3.11 记录；未把它当作独立验收结论。
- 所有“主观成熟度百分比/评分”均为审计者判断，不是测量值；任何硬件/制造/绝缘/热/安规结论保持 **NOT_RELEASED**。

---

## 附录：核心证据路径索引

| 证据 | 路径 |
|---|---|
| 本轮复核脚本/输出（仓库外） | `D:\Temp\19863\opencode\v013_audit_scan.py`、`v013_audit_scan2.py`、`v013_audit_scan3.py` 及 `*_out.txt` |
| 交付清单与自校验 | `artifacts/DELIVERY_MANIFEST.json`、`artifacts/validation/delivery_manifest_verification.json` |
| 动态验收与已知问题 | `artifacts/validation/V0_1_validation.json`、`artifacts/V0_1_RUN_REPORT.md` |
| 独立交付审计 | `artifacts/validation/independent_audit.json`、`scripts/audit_delivery.py` |
| 测试日志 | `artifacts/test_log.txt`、`scripts/run_ci_checks.py`、`.github/workflows/ci.yml` |
| 数据库与模型 | `databases/simulation_factory.sqlite`、`artifacts/models/via-coupon-kgeom-dc/v003/evaluation*.json`、`artifacts/data_factory/data_factory_summary.json` |
| Maxwell 3D 证据 | `artifacts/maxwell_v012/README.md`、`maxwell_3d_block_eddy.json`、`maxwell_3d_two_foils.json`、`maxwell_3d_block_length40_control_100khz.json`、`maxwell_3d_block_thin_control_1p6mhz.json`、`maxwell_3d_block_eddy_coarse_100khz.json`、`exploratory_failures.json`、`session_cleanup_manifest.json`、`SHA256SUMS.txt` |
| Maxwell 独立校验 | `artifacts/validation/maxwell_validation_summary.json`、`scripts/validate_maxwell_results.py`（默认 `DEFAULT_SLAB_REL_TOL = 0.15`） |
| FEMM AC 探针 | `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`、`src/planarmag/solvers/femm/ac_probe.py` |
| FEMM 耦合 12 布局/网格 | `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`、`artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` |
| PLECS 状态与结构 | `artifacts/plecs_live/probe_summary.json`、`artifacts/plecs_llc16k_structure.json` |
| 数据集验证与清理 | `artifacts/validation/datasets_validation_v013.json`、`datasets/literature/oa_case_manifest_v013.json`、`datasets/literature/zotero_numeric_manifest_v013.json`、`datasets/external/mkf_winding_loss_reference_v013.json` |
| 新数据汇总（含解析缺陷） | `artifacts/validation/new_data_summary.md`、`artifacts/validation/new_data_summary.json` |
| 模块状态与路线 | `docs/architecture/status_matrix.md`、`docs/roadmap/roadmap.md` |
