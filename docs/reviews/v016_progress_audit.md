# V0.1.6（aa5624a）进度与成熟度独立审查

- 审计对象：`PlanarMag-Design-OS` 当前 `HEAD` = `aa5624a4a8549f5bd33a23105ce9e07ce04a1a1e`（`main`，`origin/main` 指向同一提交；`git reflog show origin/main` 最新为 `update by push`；提交时间 2026-12-28 23:58:18 +0800，标题 `PM-DOS V0.1.6: Maxwell 2via VERIFIED_LIVE_BENCHMARK, FEMM AC extensions, v003 gate loophole KI-14, PLECS 600s timeout, analytical/L4 modules, 30 curated benchmarks`；父提交 `0bcb794` 为 V0.1.5 末次提交；本提交 95 个文件变更，`+104,179 / −1,299` 行）。
- 审计时间：2026-12-29 10:0x–10:3x（+08:00，UTC 02:0x–02:3x 区间）。
- 审计方式：**只读独立复核**。未修改任何已有代码/数据/文档，未运行任何求解器（FEMM/Maxwell/PLECS/KiCad），未重跑完整 unittest / `run_ci_checks.py` / `validate_datasets.py` / 任何求解或生成脚本，未执行 `git commit/push`。Python 一律 `python -B` + `PYTHONDONTWRITEBYTECODE=1`，SQLite 以 `mode=ro` 只读 URI 打开；复核脚本与输出只留在仓库外 `D:\Temp\19863\opencode\v016_audit_a..f.py` 及对应 `*_out.txt`。仓库内唯一新增文件是本 Markdown。
- 证据标签：**observation** = 本轮实际读到的文件/命令输出；**inference** = 由观察推导；**unknown** = 本轮无法取得或未复核。
- 硬件/制造状态：**NOT_RELEASED**（本轮未发现任何相反证据；全部阶段均为研究/证据级）。

> **版本绑定提示（observation，重要）**：审计开始时 `git status --porcelain=v1` 为 0 行，工作树干净。审计期间并行会话正在推进 **V0.1.7**，工作树持续变化：先出现 `M src/planarmag/experiments/domain.py`；随后为 **3 个已跟踪文件被修改**（`docs/interfaces/module_contracts.md`、`scripts/run_plecs_llc_sim.py`、`src/planarmag/experiments/domain.py`，`git diff --stat` 约 +539/−41 行）＋ 约 26 个未跟踪条目（`artifacts/**/*_v017*`、`scripts/*_v017.py`、`src/planarmag/analytical/{system_budget,thermal_dynamic}.py`、`tests/test_*_v017.py` 等）。这些并行文件**全部不属于 `aa5624a`**、不在 696 文件清单内、未被本审查读取/运行或纳入任何结论。本报告全部结论绑定到 `aa5624a`；对清单，审计中实测 **693 个工作树文件匹配 + 3 个被并行修改文件的 `git show HEAD:` 字节匹配**（3/3 `HEAD blob match=True`、字节数一致）→ **aa5624a 快照 696/696 匹配**，0 缺失 0 不匹配；当前工作树 693/696 的 3 个不匹配完全来自并行 V0.1.7 的未提交修改。

---

## 1. 结论摘要

**总体判断：V0.1.6 在“Maxwell 3D 2via 简化 coupon 首次完成 100/400 kHz 两档网格独立验证（`VERIFIED_LIVE_BENCHMARK`）”与“FEMM 2-D AC 收敛性/频段/温度覆盖继续加厚”，以及“主动用独立 FEMM 检查暴露 v003 域门禁真实漏洞（KI-14 OPEN/HIGH）并把失败/超时如实落盘”上有实质进展；证据基础设施与诚实度继续领先，但数据库/代理主干、PLECS 波形、L4 实测、热/绝缘/EMC 闭环与完整自动设计链路均未改变。相对“完整自动平面变压器设计平台”主观约 27–32%（V0.1.5 为 25–30%，上调约 2 个百分点）。**

| 审计维度 | 结论 | 关键观察（除标注外均为 observation） |
|---|---|---|
| Git/版本 | **VERIFIED** | `HEAD=aa5624a`，`origin/main` 同一提交，`reflog` 最新 `update by push`；`pyproject.toml`=0.1.6、`src/planarmag/__init__.py`=0.1.6（与 `V0_1_validation.json.version_info.consistent=true` 一致）；审计起点工作树干净，审计中并行 V0.1.7 改动见版本绑定提示 |
| 交付清单/哈希自校验 | **VERIFIED（aa5624a 快照）** | `artifacts/DELIVERY_MANIFEST.json`（2026-12-28T15:56:40Z）**696** 条；对 `aa5624a` 独立复核 **696/696** 匹配（693 个工作树文件 + 3 个被并行修改文件的 `git show HEAD:` 字节），0 缺失 0 不匹配；受控文件 `git ls-files`=**1127** = 696 清单 + 428 `artifacts/archive/**` + 3 个排除文件（manifest 自身、`delivery_manifest_verification.json`、`independent_audit.json`），无漏项；`delivery_manifest_verification.json` 为 `checked=696, missing=[], mismatched=[], status=VERIFIED` |
| 独立交付审计 | **VERIFIED** | `artifacts/validation/independent_audit.json`（15:56:42Z）：`overall_status=VERIFIED`，`all_required_verified=true`，**6/6** 必需项 VERIFIED（`db_integrity`、`cross_split_duplicates`、`femm_l2_recompute`、`model_release_evaluation`、`delivery_manifest`、`kicad_drc_consistency`），`problem_count=0` |
| 动态验收/已知问题 | **VERIFIED（19/0/1）** | `artifacts/validation/V0_1_validation.json`（15:56:39Z）：`target_id=PM-DOS-V0.1.6`，`overall_status=VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`，`hardware_release_status=NOT_RELEASED`；V01-01..20：**VERIFIED 19 / FAILED 0 / UNVERIFIED 1（V01-20）**；KI-01、KI-04 CLOSED；**KI-02（MEDIUM）、KI-03（MEDIUM）、KI-05（INFO）、KI-14（HIGH）OPEN** |
| 自动测试 | **VERIFIED（仅保存日志）** | `artifacts/test_log.txt`：`Ran 1635 tests in 60.117s` / `OK (skipped=13)` = **1622 通过 + 13 skipped** + 0 fail/error；13 个 skip **全部为 opt-in 真实 FEMM 测试**（含 v016 新增 4 个 live opt-in：1 MHz、4 层网格、温度、双箔收敛）。本轮未重跑完整套件 |
| 离线 CI 子集 | **配置/本地日志口径 VERIFIED；托管运行 UNVERIFIED** | `.github/workflows/ci.yml`：`ubuntu-latest` × Python `3.11`/`3.13`，仅跑 `python -B scripts/run_ci_checks.py`；`OFFLINE_TESTS` 为 **67 个模块**（无重复）。从验证 JSON 逐模块复算：67 模块显式合计 **1522**（1511 通过 + 11 opt-in FEMM skip），归位 4 条 docstring 输出型离线测试后为 **1526**（**1515 通过 + 11 skipped**），与 README/AGENTS 一致。**任务提示的 GitHub Actions run `52331504839` 无法在本只读会话独立确认**：本机无 `gh`，未认证 API 访问返回 **HTTP 403 rate limit**，仓库内无该 run 号/日志导出 |
| 数据库/模型 | **VERIFIED（窄域 DC 2D 研究代理；V0.1.6 未写入新数据/未重训）** | SQLite `integrity_check=ok`、FK 违规 0；**82 samples / 82 runs**（L1_DOWELL 24 + L2_FEMM_2D 58：FIT 28 / VAL 4 / TEST 4 / VERIFY 5 / VERIFY2 5 / LAYOUT_SCAN 12）；**L3=0、L4=0**；v001/v002 `CANDIDATE`，v003 `RELEASED_RESEARCH`（TEST n=4 R²=0.998564/MAPE=0.2276%/max rel=0.3660%；VERIFY2 n=5 R²=0.989194/MAPE=0.5954%/max rel=1.0931%，域覆盖 1.0）。V0.1.6 全部新求解/数据**均未写入 DB/代理** |
| Maxwell 3D 2via 多频/两档网格验证 | **VERIFIED_LIVE_BENCHMARK（仅简化 2via 双层铜 coupon）** | `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`：3 个必需 case 全部 SOLVED——`400k_coarse` R_ac=**2.561313438 mΩ**（179,100 elems / 32,172 tets / 2 passes / Energy Error 0.0450% / ΔEnergy 0.1047%）、`100k_fine` R_ac=**2.415683894 mΩ**（303,938 / 52,799 / 2 passes / 0.0185% / 0.0948%）、`400k_fine` R_ac=**2.561306864 mΩ**（303,941 / 53,110 / 2 passes / 0.0251% / 0.0970%）；100/400 kHz 网格变化 **−0.0267% / −0.00026%**（≤5%），频率趋势 **+6.000% / +6.028%**，criteria **11/11** 通过；可选 `100k_coarse_repro` 因预算跳过（`performed=false`，剩余 288.8 s < 门限 300 s）；独立校验器 `maxwell_via_validation_v016_summary.json`：overall **VERIFIED**（1/0/0/0/1，0 problems）。首轮 partial 目录（`400k_coarse`/`100k_fine` SOLVED，`400k_fine` construct 失败）保留为 `UNVERIFIED_LIVE`；清理物理删除合计 **1,178,152,129 B**（见 §3.12 口径） |
| FEMM 2-D AC 扩展（4 项） | **VERIFIED_LIVE_AC（各探针自身 2-D 范围）** | 4 层 3 档铜网格+空气网格 **8/8**：最细两档 block/interleaved 总 F_R 变化 **−0.0786% / −0.0466%**（逐层最大 0.0911%），空气网格 **−0.0465% / −0.0272%**，低于 Dowell 持续（−29.95% / −20.17%，非网格伪影；物理解释仍为推断）；双箔收敛 **9/9**：400 kHz 最细两档 **−0.0722%**、100 kHz **−0.0085%**，空气网格 +0.0351%，空气盒 30×20→60×40 **+0.4148%**，20/20 gating 检查通过，vs Maxwell 3-D 400 kHz −4.06% / 100 kHz +1.47%；1 MHz **12/12**：R_ac/R_dc **1.5197 / 1.5005 / 5.8656**，网格噪声 ≤0.41%；温度 **14/14**：2 截面×20/60/100 °C×100/400 kHz 主 12 + 2 网格噪声，R_ac/R_dc 1.1298–3.7217，20→100 °C R_dc **+31.44%**、R_ac **+13.47%…+26.71%**（8/8 对）、比值 **−3.60%…−13.67%**（8/8 对）；均为孤立 2-D coupon，未入 DB/代理 |
| v003 独立未见族检查（KI-14） | **FAILED（真实门禁漏洞，如实暴露）** | `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json`：3/3 真实 FEMM DC 通过 KCL（P1/P2 `r1_staggered` 退化族，KCL ~5.4e-14/3.4e-14；P3 `r2_rect` 8 孔对照 4.1e-14）；P1/P2 被 v003 特征域（outside_z=0）与原始参数域同时判 **in_domain=True、would_be_used=True**，真实误差 **+4.440% / +4.727%**（>2% 预注册容限）；P3 误差 **−0.0289%（存储 rel_error_pct=0.0289，abs）** 通过；`status=FAILED`、`status_subtype=IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`、KI-14 OPEN/HIGH；模型/DB 未改未重训，v003 历史状态仍 `RELEASED_RESEARCH` |
| Dowell vs FEMM 多层对照 | **COMPLETED（离线只读重算）** | `artifacts/validation/dowell_vs_femm_multilayer_v016.json`：6 真实 FEMM case / 24 层记录；总量 signed 偏差 **−29.89%…−16.06%**（平均 −23.12%，max abs 29.89% block 100 kHz fine；FEMM 6/6 低于 Dowell）；逐层 −31.13%…−14.74%；两模型均 interleaved < block（FEMM 降幅 62.2%/64.1% vs Dowell 66.8%/67.0%）；仅固定 2-D 开放几何观察 |
| PLECS 600 s 长尝试 | **FAILED(TIMEOUT) / UNVERIFIED** | `artifacts/plecs_live/llc_sim_run_long_v016.json`：端口 1080 LISTENING；`plecs.load` HTTP 200 0.517 s → `plecs.simulate` **601.128 s** 收到服务端 fault **-34000: Simulation exceeded maximum runtime of 600 seconds.** → `plecs.close` 0.471 s；`result_files=[]`，`live_simulation_executed=false`，`simulation_result_received=false`，`physical_verification=UNVERIFIED`，wall 602.175 s；源模型 SHA-256 `8b416f4b…` 未变；临时改名副本 100,912 B SHA 前后一致并删除；临时工作目录 142,629 B 见 §3.12 口径 |
| 解析/工程模块与 L4 导入 | **VERIFIED_SOFTWARE（L0/L1/校验工具；非求解器/实验证据）** | `analytical/thermal.py`（55 测试；Fineline 192.915/193.008 K/W、TI 261.156 K/W；2 curated + 3 illustrative 示例；4 条缺输入未编造）；`analytical/llc.py`（24 测试；13 示例中 12 computed/1 rejected，structure-derived 示例非 PLECS 结果）；`analytical/loss_budget.py`（32 测试；6 示例实际为 2 域内 + **1 外推** + 3 拒绝，见 §5 口径债）；`experiments/l4_measurements.py`（69 测试；示例 artifact_status=`SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`、`contains_real_measurements=false`，真实 L4 仍 0）；`solvers/plecs/waveform_analysis.py`（63 测试；`simulation_evidence=false`、`live_simulation_executed=false`）；Maxwell anchor plan 仅 dry-run（86 个 executed 类标志全 False） |
| 文献/外部数据/数据集校验 | **VERIFIED（模式/内部一致性）；内容真伪 UNVERIFIED** | canonical `datasets_validation_v013.json` 已重生成（15:32:27Z）：**26 文件 / 912 记录 / 0 failures / 84 warnings**（68 duplicate_doi + 13 absolute_path + 3 unsupported_file_type）；curated v016 +10（三版合计 **30 行 / 23 来源**，全部 `CURATED_NOT_REPRODUCED`）；`curated_benchmark_reproduction_v016`：**2 `REPRODUCED_L0`**（Fineline 192.915/193.008 vs 193 K/W；TI 261.156 vs 261 K/W）、**1 `UNIT_SANITY_ONLY`**（Dixon 3F35 45 mW/cm³=45 kW/m³）、17 未复现（3 需 FEMM / 6 需 Maxwell 3D / 9 缺输入）；**但仅覆盖 v014+v015 共 20 行，未含 v016 新增 10 行**（§5）；`external_benchmark_usability_v016`：114 条 → **3 L0 exact / 17 approx R_dc / 91 not computable / 3 input-only**（PCB 螺旋近似平均 abs 1.69%、max 5.36%；P67 约 +2.47%，均非验证） |
| 清理 | **VERIFIED（清单自洽）；被删原始文件不可恢复** | V0.1.6 合计 **1,628,296,671 B ≈ 1.63 GB** 逐项复算一致；其中 **1,628,154,042 B** 可由 JSON 逐文件哈希清单核对，PLECS 工作目录 **142,629 B** 仅见 README/报告文字（JSON 未记录，unknown）；`artifacts/archive` 外无 `.aedt/.aedtresults/.fem/.ans/.pdf` 残留（仅 74 `.fec` + 74 `.anc` 历史受控 FEMM 证据） |
| 生产级自动设计能力 | **NOT_RELEASED / 主干仍缺失** | 无完整 Maxwell 变压器/磁芯/热/DC 锚点/端子功率平衡实跑；PLECS 无波形；L4=0；无热网络/自热/绝缘/局放/EMC/机械；v003 门禁漏洞未修复/未重训且仍返回 would_be_used=True；无 AC/耦合/L3 代理；v016 新数据未入 DB/优化闭环；无完整叠层/磁芯/绕组设计生成或制造发布 |

---

## 2. 审计范围与方法

- 读取并交叉核对：`AGENTS.md`、`README.md`、`docs/architecture/status_matrix.md`、`docs/reviews/v015_progress_audit.md`、`docs/reviews/datasets_audit_v016.md`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/validation/{V0_1_validation.json,V0_1_validation.md,independent_audit.json,delivery_manifest_verification.json,subagent_audit_v016.json,datasets_validation_v013.json,new_data_summary.json,curated_benchmark_reproduction_v016.json,external_benchmark_usability_v016.json,dowell_vs_femm_multilayer_v016.json,maxwell_via_validation_v016_summary.json}`、`artifacts/DELIVERY_MANIFEST.json`、`artifacts/test_log.txt`、`.github/workflows/ci.yml`、`scripts/run_ci_checks.py`、V0.1.6 全部核心 artifact：`artifacts/maxwell_via3d_validation_v016_complete/`、`artifacts/maxwell_via3d_validation_v016/`、`artifacts/maxwell_via_anchor_plan_v016.json`、`artifacts/data_factory/femm_ac_probe/{multilayer_mesh,two_foil_convergence,foil_1mhz,temperature_sweep}_v016.json`、`artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json`、`artifacts/plecs_live/{llc_sim_run_long_v016.json,waveform_analysis_contract_v016.json}`、`artifacts/analytical/{thermal,llc_fha,loss_budget}_examples_v016.json`、`artifacts/workflows/l4_measurement_intake_example_v016.json`、`datasets/literature/curated_benchmark_points_{v014,v015,v016}.jsonl`、`docs/research/*v016*`。
- 独立重算（python `-B`，只读）：`git` HEAD/origin/reflog/status；696 条清单逐条 SHA-256 与字节数（工作树 + 被并行修改文件的 `git show HEAD:`）；受控文件覆盖；CRLF/行尾归一化影响；测试日志 Ran/OK/逐测试归属与 67 个离线模块合计；SQLite 完整性/表计数/模型状态；v003 TEST/VERIFY2 逐点复算；Maxwell complete/partial/validator 数值、网格、频率、清理；FEMM 四项数值/收敛/检查/清理；独立族检查 KCL/K/域/误差与 twin 观察；Dowell 多层聚合与逐 case；PLECS RPC 时序/错误/清理；curated/复现分类/外部可用性/数据集警告；清理字节合计；archive 外原始求解器文件扩展名清点。
- 本轮未重跑任何测试套件或生成脚本（与 v015 审计不同，本轮未重跑任何 unittest 模块），未调用任何求解器，未联网下载数据（仅 1 次未认证 GitHub API 只读 GET，返回 403 rate limit）。所有“通过/数值”结论均为对已保存日志、JSON 产物的读取与算术复算，或 Git/文件哈希的独立复核；不重新执行 FEM/脚本自身。

---

## 3. 实测核实结果

### 3.1 Git、版本与提交（observation）

- `git rev-parse HEAD` = `aa5624a4a8549f5bd33a23105ce9e07ce04a1a1e`；`git branch -vv`：`main aa5624a [origin/main]`；`git rev-parse origin/main` 同为 `aa5624a`；`git reflog show origin/main` 最新 5 条均为 `update by push`（`aa5624a`←`0bcb794`←`97cad74`←`8b717ac`←`c3e109f`）→ **本地观察**：`aa5624a` 已推送；**unknown**：远端此刻状态。
- 版本一致性：`pyproject.toml`=0.1.6、`src/planarmag/__init__.py`=0.1.6，与 `V0_1_validation.json.version_info`（`consistent=true, status=VERIFIED`）一致。
- `aa5624a` 单提交包含 95 个文件变更（+104,179/−1,299 行），涵盖 V0.1.6 全部源码/测试/文档/数据集/新 artifacts/报告/清单/审计；所有 V0.1.6 产物时间戳在 2026-12-28T15:32–15:56Z，提交时间 15:58:18Z，产物均在提交内。`aa5624a` 无 `.gitattributes`（`Test-Path .gitattributes` = False）。

### 3.2 交付清单、验证与独立审计（observation）

- `artifacts/DELIVERY_MANIFEST.json`：`version=0.1.6`，`generated_at=2026-12-28T15:56:40+00:00`，**696** 条（`files: path -> {exists,size_bytes,sha256}`）。
  - 对 `aa5624a`：**696/696 匹配**。审计起点工作树干净；审计中并行 V0.1.7 依次修改 1→3 个已跟踪文件，最终快照 3 个（`docs/interfaces/module_contracts.md` 20,498 B、`scripts/run_plecs_llc_sim.py` 94,353 B、`src/planarmag/experiments/domain.py` 7,917 B），其 `git show HEAD:` 字节的 SHA-256 与字节数 **3/3 与清单完全一致**，其余 693 个工作树文件全部匹配 → `aa5624a` 快照 696/696，0 缺失/0 不匹配。**当前工作树 693/696**，3 个不匹配全部来自并行 V0.1.7 的未提交修改；其余未跟踪 `*_v017*` 文件不在清单内。
  - 受控文件 `git ls-files` = **1127** = 696 清单 + 428 `artifacts/archive/**`（有意排除）+ 3 个排除文件（manifest 自身、`delivery_manifest_verification.json`、`independent_audit.json`）；无“受控、非 archive、非排除”却漏出清单的文件；清单条目全部为已跟踪文件。
  - `artifacts/validation/delivery_manifest_verification.json`：`checked=696, missing=[], mismatched=[], status=VERIFIED, verified_at=15:56:40Z`。
  - **口径提示（延续 V0.1.5）**：清单 SHA-256 基于 Windows 工作树字节；696 个清单文件中 **200 个含 CRLF 字节**；把工作树内容按 LF 归一化后仍有 **202/696** 哈希不等于清单值；`git show HEAD:`（LF 规范化 blob）与清单一致 **506/696**（190 不一致）。即清单绑定 Windows 检出字节、对行尾敏感；Linux CI 检出为 LF，故清单不可跨平台逐字节复核，且 `run_ci_checks.py`/离线测试不校验真实清单哈希（只查存在/临时夹具）。并行 V0.1.7 任意一次受控文件编辑都会即刻使工作树校验降为 693/696（但 `HEAD` 快照仍可完整复核）。
- `artifacts/validation/V0_1_validation.json`（15:56:39Z）：`target_id=PM-DOS-V0.1.6`、`overall_status=VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`、`hardware_release_status=NOT_RELEASED`；`checks_summary`：verified 19（V01-01..19）、failed 0、unverified 1（V01-20）；`known_issues`：KI-01 CLOSED、KI-02 OPEN MEDIUM、KI-03 OPEN MEDIUM、KI-04 CLOSED、KI-05 OPEN INFO、**KI-14 OPEN HIGH**。
- `artifacts/validation/independent_audit.json`（15:56:42Z）：`overall_status=VERIFIED`、`all_required_verified=true`、`required_item_count=6`、`item_status_counts={VERIFIED:6, FAILED:0, UNVERIFIED:0}`、`problem_count=0`、`failed_problem_count=0`、`unverified_problem_count=0`：
  1. `db_integrity`：integrity ok、FK 违规 0、runs 82/samples 82、failed runs 0、L1 24 + L2 58；
  2. `cross_split_duplicates`：82 样本跨 split 重复 0 组（same-split 也 0）；
  3. `femm_l2_recompute`：58/58 VERIFIED，最大 KCL 残差 8.260e-14，目标差 0，116 原始 `.fec/.anc` 文件哈希 0 不匹配（`artifact_files_hashed=116, hash_mismatches=0`）；
  4. `model_release_evaluation`：唯一 released 模型 `via-coupon-kgeom-dc:v003`，TEST/VERIFY2 域覆盖均 1.0，状态 VERIFIED；
  5. `delivery_manifest`：696/696 匹配、0 缺失/0 不匹配；报告 8 个本地图片引用全部存在；
  6. `kicad_drc_consistency`：原始 DRC 0 违规/0 未连接，capability 报告 `drc_clean=True/violation_count=0/unconnected_count=0` 一致。

### 3.3 测试日志与离线 CI 子集（observation）

- `artifacts/test_log.txt`（259,831 B，SHA-256 `2f06df19…`）：`Ran 1635 tests in 60.117s` / `OK (skipped=13)`；逐测试归属 **1622 通过 + 13 skipped + 0 fail/error**，与 `V0_1_validation.json.tests` 一致（`passed_lines=1622, result_lines=1635, complete_format=true, failed_tests=[]`）。
- 13 个 skip 全部为 opt-in 真实 FEMM 测试：`test_coupled_mesh_sensitivity`、`test_femm_ac_1mhz_probe_v016`、`test_femm_ac_airbox_sensitivity`、`test_femm_ac_foil_scan`、`test_femm_ac_mesh_convergence`、`test_femm_ac_multilayer`、`test_femm_ac_multilayer_mesh_v016`、`test_femm_ac_probe`、`test_femm_ac_temperature_v016`、`test_femm_ac_two_foil`、`test_femm_ac_two_foil_convergence_v016`、`test_femm_coupled`、`test_femm_mesh_refined` 各 1。
- `scripts/run_ci_checks.py` 的 `OFFLINE_TESTS` 解析为 **67 个模块**（无重复）；`EXCLUDED_TESTS` 列 12 个模块及原因（真实 FEMM/KiCad、可选 `[ml]`、Zotero 本地路径、Windows 路径、`test_ood_family_check` 与 `test_independent_family_check_v016` 需 `[ml]`）。
- 从完整测试日志 + `V0_1_validation.json.tests.modules` 交叉核算：
  - 67 个离线模块在 `tests.modules` 显式合计 **1522**（**1511 通过 + 11 skipped**；11 个 skip 为 11 个 opt-in 真实 FEMM 模块：`test_coupled_mesh_sensitivity`、`test_femm_ac_airbox_sensitivity`、`test_femm_ac_foil_scan`、`test_femm_ac_mesh_convergence`、`test_femm_ac_multilayer`、`test_femm_ac_multilayer_mesh_v016`、`test_femm_ac_probe`、`test_femm_ac_two_foil`、`test_femm_ac_two_foil_convergence_v016`、`test_femm_ac_1mhz_probe_v016`、`test_femm_ac_temperature_v016` 各 1）；
  - 另有 4 条无模块前缀的 docstring 输出型测试属于离线模块（`test_compare_multilayer_dowell_v016`、`test_femm_ac_foil_scan`、`test_summarize_new_data`、`test_validate_maxwell_results` 各 1），归位后离线子集 = **1526 条 = 1515 通过 + 11 skipped**，与“67 模块 / 1526 测试”一致；第 5 条 docstring 测试属非离线 `test_kicad_integration`；
  - 非离线 13 个模块合计 109 条（107 通过 + `test_femm_coupled`/`test_femm_mesh_refined` 各 1 skip）；1526 + 109 = 1635 ✓。**口径债**：`tests.modules` 仍把 5 条 docstring 测试归入 `unknown` 桶（passed 5），故其 67 个离线模块显式相加为 1522 而非 1526；按 v015 同样规则归位 4 条后才与 1526 一致。
- V0.1.6 新增模块测试数（`tests.modules`）：`test_thermal` 55、`test_llc_analytical` 24、`test_loss_budget` 32、`test_l4_measurements` 69、`test_plecs_waveform_analysis` 63、`test_maxwell_via_anchor_plan` 43、`test_independent_family_check_v016` 17（非离线）、`test_analyze_external_benchmarks_v016` 45、`test_reproduce_curated_benchmarks_v016` 16、`test_curated_benchmark_points_v016` 14、`test_plecs_llc_long_v016` 12、`test_compare_multilayer_dowell_v016` 22、`test_femm_ac_1mhz_probe_v016` 22+1 skip、`test_femm_ac_temperature_v016` 23+1 skip、`test_femm_ac_multilayer_mesh_v016` 39+1 skip、`test_femm_ac_two_foil_convergence_v016` 33+1 skip。
- `.github/workflows/ci.yml`：`on: push/pull_request/workflow_dispatch`，`permissions: contents: read`，`ubuntu-latest`、`timeout-minutes: 15`、矩阵 Python `3.11`/`3.13`，仅安装基础依赖并运行 `python -B scripts/run_ci_checks.py`，不调用真实求解器。
- **离线子集断言边界（inference）**：1526 是“本地 Windows 完整日志中 67 个离线模块”的计数；托管 Linux runner 仅装基础依赖，`test_plecs_structure`、`test_plecs_adapter_unit`、`test_maxwell_adapter_unit` 等 host-dependent 测试可能额外 skip，`run_ci_checks.py` 在 Linux 上的实际 executed 数可能不同。
- **托管 CI run 52331504839（UNVERIFIED / unknown）**：`Get-Command gh` 不存在；未认证 `GET https://api.github.com/repos/11sj817/PlanarMag-Design-OS/actions/runs/52331504839` 返回 **HTTP 403 rate limit exceeded**（本轮未能取得 404/200 内容）；`git grep 52331504839 HEAD` 0 命中；仓库内无该 run 的日志/记录。仓库证据只支持：工作流矩阵、67/1526 离线口径、`origin/main` 本地 reflog 显示 `aa5624a` 已推送。**“CI run 52331504839 双版本成功”只能视为父会话/用户提供的外部观察线索，本审查不能独立确认也不能证伪。**

### 3.4 数据库、v003 与已知问题（observation）

- SQLite（只读 `mode=ro`）：`PRAGMA integrity_check=ok`，FK 违规 0；`samples=82`、`runs=82`、`models=3`、`active_rounds=2`。分布与 V0.1.5 完全相同：L1_DOWELL/UNASSIGNED 24；L2_FEMM_2D：FIT 28、VAL 4、TEST 4、VERIFY 5、VERIFY2 5、LAYOUT_SCAN 12。**L3（Maxwell）与 L4（实验）样本数均为 0**；V0.1.6 的 Maxwell via complete/partial、FEMM AC 四项研究、v003 独立族 3 点、Dowell 对照、文献/外部分析、解析示例**全部未入 SQLite/训练集**；`active_rounds` 仍为 V0.1.2 的 `AL-…`（6 点）与 `DOMAIN-EXP-…`（10 点）。
- 模型：`v001` CANDIDATE、`v002` CANDIDATE、`v003` RELEASED_RESEARCH（GPR）。v003 评估文件逐点复算与存储一致：
  - TEST（n=4）：R²=**0.998564388**，MAPE=**0.227633%**，max rel=**0.366041%**，MAE=0.0032414，4/4 域内（outside_z 全 0）；
  - VERIFY2（n=5）：R²=**0.989194042**，MAPE=**0.595362%**，max rel=**1.093064%**，MAE=0.0090090，domain_coverage=**1.0**（5/5）；
  - VERIFY（信息性，n=5）：R²=0.995885，MAPE=0.401751%，max rel=0.865549%。
- 已知问题：KI-01 CLOSED（0 重复组）、KI-02 OPEN MEDIUM（VERIFY2 仅 5 点且与 TEST 同族 `r3_staggered`）、KI-03 OPEN MEDIUM（v002 被域门禁拒绝保持 CANDIDATE）、KI-04 CLOSED（KiCad DRC clean 仍非制造放行）、KI-05 OPEN INFO（固定几何/材料参数与恒定特征 `inlet_over_width`）、**KI-14 OPEN HIGH**（v003 门禁漏洞，详见 §3.7；模型/DB 未改，v003 历史状态仍 `RELEASED_RESEARCH`，但不得再用于该联合特征/此类输入）。

### 3.5 Maxwell 3D 2via 多频/两档网格验证（observation）

**完成目录 `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`（141,585 B，run `v016_20261228_resume400kfine`，started 13:45:23Z / finished 13:50:00Z，elapsed 277.13 s；--resume-from 续跑）：**

| case | 必需 | 频率 | 网格 | 状态 | 耗时 | R_ac (mΩ) | 网格（总 elems / 铜 tets） | passes / Energy Error / ΔEnergy |
|---|---|---:|---:|---|---:|---:|---|---|
| `400k_coarse` | 是 | 400 kHz | 0.20 mm | **SOLVED** | 205.34 s | **2.561313438** | 179,100 / 32,172 | 2 / 0.045006% / 0.10474% |
| `100k_fine` | 是 | 100 kHz | 0.15 mm | **SOLVED** | 411.57 s | **2.415683894** | 303,938 / 52,799 | 2 / 0.018533% / 0.094785% |
| `400k_fine` | 是 | 400 kHz | 0.15 mm | **SOLVED** | 275.05 s | **2.561306864** | 303,941 / 53,110 | 2 / 0.025114% / 0.09704% |
| `100k_coarse_repro` | 否 | 100 kHz | 0.20 mm | **SKIPPED_BUDGET** | — | — | — | 不执行（预算跳过） |

- 汇总字段：`status=VERIFIED_LIVE_BENCHMARK`、`verified_live=true`、`verified_live_benchmark=true`、`campaign_complete=true`、`is_solver_result=true`、`has_live_loss_result=true`、`source_tier=L3_MAXWELL_3D_LIVE`、`hardware_release_status=NOT_RELEASED`；campaign budget 580 s、per-case timebox 600 s、memory gate 5.0 GB（start available 4.99 GB、end 6.197 GB、gate_skips 空、early_stop 空）、cores 2、minimum/maximum passes 1/12、PercentError 1.0、aedt_version 2026.1。
- **网格收敛**：100 kHz——粗网格取 V0.1.4 只读参照 2.416328138 mΩ / 179,101 elems / 31,085 tets / 0.20 mm vs 本轮 fine 2.415683894 / 303,938 / 52,799 / 0.15 mm → ΔR_ac −0.000644 mΩ，signed **−0.02666%**（≤5%）；400 kHz——coarse 2.561313438 / 179,100 / 32,172 vs fine 2.561306864 / 303,941 / 53,110 → **−0.00026%**（≤5%）；两频点 `mesh_element_increase=true`、`mesh_max_length_decreased=true`。**频率趋势**：coarse R_ac(400k)/R_ac(100k) = +6.000232%，fine = +6.028230%，`direction=increasing`、`passed=true`。
- **criteria**：11 项评估全过（`failed_criteria=[]`）：`reference_v014_valid`、`no_explicit_solver_errors`、`required_cases_all_solved`、`required_case_postchecks_passed`、`energy_posterior_all_passed`、`mesh_refinement_real`、`mesh_convergence_100k`、`mesh_convergence_400k`、`frequency_trend_positive`、`reproducibility_100k_coarse`、`process_and_temp_cleanup`。
- **可选复现**：`reproducibility.performed=false`、`required=false`、`passed=null`、`skipped_reason="skipped: remaining budget 303.8 s - reserve 15 s = 288.8 s < gate 300 s"`；README/报告明确“未确认与 V0.1.4 精确复现；100 kHz fine vs V0.1.4 coarse 是网格变化比较而非同网格复现”。
- **续跑绑定**：`checkpoint_meta={provisional:false, completed_case_ids:['100k_coarse_repro','100k_fine','400k_coarse','400k_fine'], reused_case_ids:['100k_fine','400k_coarse'], new_case_ids:['100k_coarse_repro','400k_fine']}`；campaign.resume 记录 `resume_from=v016 partial summary`、`prior_status=UNVERIFIED_LIVE`、`prior_elapsed_s=774.67`、`resume_elapsed_s=277.13`、`cumulative_elapsed_s=1051.8`、`prior_raw_cleanup_total=88 files/723,384,279 B`。
- **首轮 partial 目录 `artifacts/maxwell_via3d_validation_v016/`（observation）**：`status=UNVERIFIED_LIVE`、`verified_live=false`、`verified_live_benchmark=false`、`campaign_complete=true`，`400k_coarse` 与 `100k_fine` SOLVED，`400k_fine` FAILED（construct 阶段；README 说明为运行中人工进程清理干扰）；保持只读历史证据，未被覆盖。
- **独立校验器 `artifacts/validation/maxwell_via_validation_v016_summary.json`**（15:32:27Z）：`overall_status=VERIFIED`，`overall_reason="1 via summary file(s) independently verified (multi-frequency 100/400 kHz + mesh convergence)"`，`counts={verified:1, unverified_live:0, failed:0, auxiliary:0, total:1}`，`problems=[]`；阈值未放宽：`required_frequencies_hz=[100k,400k]`、`mesh_relative_change_max=0.05`、`min_distinct_mesh_levels=2`、`required_amplitude_convention=peak`。
- **清理与进程**：`raw_cleanup_total`：complete 汇总 `executed_cases_with_cleanup=3, deleted_file_count=123, total_bytes_deleted=1,178,122,327, all_removed=true`（per-case：400k_coarse 41/268,752,471；100k_fine 41/454,602,006；400k_fine 41/454,767,850）；partial 汇总 88 files/723,384,279（含失败 construct 6 files/29,802）；本轮续跑新增 41 files/454,767,850 → **物理删除 129 files/1,178,152,129 B**（= partial 88/723,384,279 + 续跑新增 41/454,767,850；complete 汇总 123/1,178,122,327 = 1,178,152,129 − 29,802 失败 construct，未重复计复用清单）。`process_cleanup`：前后 `ansysedt.exe`/`MAXWELLCOMENGINE.exe` PID 均空、`leftover_pids={}`、`cleanup_ok=true`、`new_temp_dirs_remaining=[]`、`temp_cleanup_ok=true`。
- **限制（JSON `limitations` 9 条，observation）**：仅简化 2via 双层铜 coupon（两条 12×3×0.035 mm 铜条 + 两个电镀过孔，非变压器/绕组/PCB 叠层）；无 capture pad、反焊盘、阻焊、介质损耗、磁芯、温度、粗糙度；仅 2 档网格（非正式多级渐近收敛）；R_ac 峰值相量约定继承自 block 基准、未在 via 上做 DC/低频锚点；R_dc_naive 仅 1-D 串并联尺度参考；未做端子电流/功率平衡与场导出；原始 `.aedt/.aedtresults` 已按文件哈希删除；硬件 NOT_RELEASED。
- **DC/低频锚点与端子功率平衡计划 `artifacts/maxwell_via_anchor_plan_v016.json`**：`status=UNVERIFIED_DRY_RUN_NOT_EXECUTED`、`plan_only=true`、`executed=false`、`verified_live=false`、`is_solver_result=false`、`is_rdc_result=false`、`is_validation_result=false`、`hardware_release_status=NOT_RELEASED`；递归扫描 86 个 `executed` 类布尔标志全为 **False**（含 5 个 geometry_operations 等），计划含 dc_anchor_plan / lowfreq_anchor_plan / balance_100k_postprocess_plan / mesh_refinement_plan / terminal_power_balance_acceptance 等，**无 AEDT 调用、无 R_dc/功率平衡结果**。

### 3.6 V0.1.6 FEMM 2-D AC 四项研究（observation）

均为孤立/简化 2-D 挤出研究 coupon（无磁芯/窗口/过孔/端接/3-D/热），不进入数据工厂/代理；原始 `.fem/.ans` 已按逐文件 SHA-256 清单清理。

1. **4 层 3 档铜网格 + 空气网格** `multilayer_mesh_v016.json`（`status=VERIFIED_LIVE_AC`；8/8 SOLVED、8/8 checks）：
   - 4 层 10×0.5 mm、100 kHz、铜网格 0.035/0.020/0.012 mm，空气 0.25 mm；节点 [33,252, 76,344, 183,623]、单元 [66,104, 152,289, 366,852] 逐档严格增长（`mesh_refinement_effective=true`）；最细两档总 F_R：block **4.978352→4.974443**（signed **−0.07859%**），interleaved **1.881176→1.880300**（**−0.04660%**），逐层最大 |Δ| **0.09106%**（均 ≤1.5% total / 2% per-layer 阈值）；R_ac_total/R_dc_total 与 F_R 一致（构造上相同）。
   - 空气网格 0.25→0.50 mm（最细铜网格 0.012 mm）：block 4.974443→4.972133（**−0.04645%**），interleaved 1.880300→1.879789（**−0.02718%**）；节点/单元随空气变粗而下降（183,623→177,680 / 366,852→355,107）。
   - 与 Dowell 1-D：三档下 FEMM 均低于 Dowell（最细层 block FEMM 4.974443 vs Dowell 7.100830 = **−29.95%**；interleaved 1.880300 vs 2.355339 = **−20.17%**）；结论“not a mesh artifact”；开放无磁芯回流磁通扩散解释在 JSON 中明确标为 `hypothesis_not_independently_verified`（未独立验证的推断）。
   - 清理：最终 16 文件/**145,614,279 B** + 先前失败尝试 16 文件/**142,325,989 B**（`prior_failed_attempts`，同样哈希后删除）= **32 文件 / 287,940,268 B**。`max_per_layer_terminal_vs_loss_rel_diagnostic=2.5425` 为非门禁诊断项（记录在 JSON）。
2. **双箔 4 档铜网格 + 空气网格/空气盒** `two_foil_convergence_v016.json`（`status=VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE`；9/9 runs、20/20 gating checks 通过）：
   - 400 kHz 铜网格 0.035/0.025/0.015/0.010 mm（4/4 有效、节点/单元逐档增长），最细两档 R_ac,mean 0.000553860721→0.000553460935 Ω（r_ac/r_dc 4.015811→4.012913），**|Δ|=0.07223%**（≤1%）；100 kHz 0.025/0.015/0.010 mm（3/3 有效），**|Δ|=0.00854%**；均含 3/2 相邻档严格增长。
   - 空气网格 0.50→0.25 mm（400 kHz，0.010 mm 铜网格）：R_ac,mean 0.000553460935→0.000553654924，**+0.03505%**（节点 66,314→72,564、单元 132,375→144,733 增长）；空气盒 30×20→60×40 mm（0.010 mm 铜网格、0.50 mm 空气）：R_ac,mean 0.000553460935→0.000555756734，**+0.41481%**（阈值 2%，通过）。
   - 与 v015 重叠 3 个档位（`frequency+mesh_copper+air+box+depth` 匹配）R_ac 与 X 最大差 **0.0**、网格计数全部一致；vs Maxwell 3-D 双箔（只读 `artifacts/maxwell_v012/maxwell_3d_two_foils.json`，SHA-256 `b2dadf4a…`）：400 kHz 每箔 R_ac/R_dc FEMM 4.012913 vs Maxwell 4.182913 → **−4.064%**（≤10%）；100 kHz **+1.47%**（README；JSON 记录 max abs rel diff `max_abs_rel_diff_r_ac_over_r_dc=0.040642`、`all_within_10pct=true`）。
   - 清理：18 文件/**58,313,602 B**（`all_deleted=true`）。
3. **1 MHz 单箔探针** `foil_1mhz_v016.json`（`status=VERIFIED_LIVE_AC_1MHZ`；12/12 SOLVED，6 必需 + 6 其他；6 项 checks 全过）：
   - 3 截面（a 3.6×0.07、b 10×0.5、c Li 2.56×0.08 mm）× 100/400 kHz/1 MHz；1 MHz R_ac/R_dc（细铜网格 0.006/0.008/0.006 mm）：**a=1.519671**、**c=1.500524**、**b=5.865603**（对应 R_ac 0.1039648 / 0.1263137 / 0.0202246 Ω，R_dc 0.0684127 / 0.0841797 / 0.003448 Ω；R_ac 随频率 6/6 单调上升，`frequency_monotonic=true`）；1 MHz 两档铜网格噪声 **0.242%/0.333%/0.4065%**（≤1%，3 对可用，`mesh_noise_gating_ok=true`）。
   - 校验：最大 KCL current residual 0.0、block 1.54e-10、power identity 2.19e-9、complex V-I consistency 0.0；`all_solved_cases_passed=true`。
   - Li 2026 总绕组 54.3 mΩ 基准仍未复现；仅作同宽/厚单箔参照（限制见 JSON）。
   - 清理：24 文件/**70,848,300 B**（`all_deleted=true`）。
4. **温度扫描** `temperature_sweep_v016.json`（`status=VERIFIED_LIVE_AC`；14/14 SOLVED：2 截面 `w10mm_t0p5mm`、`w5mm_t0p1mm` × 20/60/100 °C × 100/400 kHz 主 12 + 2 个 100 °C/400 kHz 细网格噪声 case；7 项 checks 全过）：
   - R_ac/R_dc 总体 **1.129837–3.721709**（min `w5_t0p1_f100_T100C`，max `w10_t0p5_f400_T20C`）；R_ac 总体 0.006633–0.063088 Ω；R_dc 总体 0.003448–0.045321 Ω。
   - 20→100 °C：R_dc **+31.44%**（8/8 对单调升）；绝对 R_ac **+13.474%…+26.707%**（8/8 对单调升，min `w10_t0p5@400k`，max `w5_t0p1@100k`）；R_ac/R_dc **−3.601%…−13.668%**（8/8 对单调降，非 gating）；频率单调 R_ac 6/6 对满足。物理解释：ρ(T) 线性升、穿透比 t/δ 降（ρ(T) 均匀等温线性，无自热/热网络）。
   - 网格噪声（信息性、非 gating）：2 对（各截面 100 °C/400 kHz，0.020 vs 0.015 mm）最大 |Δ|=**0.3427%** ≤1%；仅一个温度/频率/每截面两档，非逐 case 网格收敛。
   - v014 20 °C 一致性：4 个重叠 case 的 R_ac 与比值相对差均 **0.0**（同几何/ρ/网格/深度/1 A peak），`v014` 文件 SHA 前后未变。
   - 清理：28 文件/**31,629,183 B**（`all_deleted=true`）。

### 3.7 v003 独立未见族检查与 KI-14（observation；twin 分析为 inference）

`artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json`（`status=FAILED`、`status_subtype=IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`、`hardware_status=NOT_RELEASED`；`created_at_utc=2026-12-28T13:27:10Z`，3 次 FEMM 求解 13:30:57–13:31:00Z）：

- **方法**：冻结 v003（`model.joblib` SHA-256 `ce64033e…`，`metadata.json` `97fab781…`）只读加载、`refit=false`；以 8 维特征盒（outside_z ≤ 1.0）+ 12 参数原始盒判定域内；预注册 tolerance **2.0%**（约 1.83× v003 最差 held-out 相对误差 1.093%）；3 点真实 FEMM L2 DC：P1/P2 为未见退化族 `r1_staggered`（n_rows=1, staggered=1），P3 为族内未见组合对照 `r2_rect` 2×4 / pitch 1.4×1.2 mm / 8 孔；FEMM 设置 f=0 Hz、1 A、20 °C、mesh 0.15 mm、arc 12°。
- **真实 FEMM 目标与 KCL**：P1 `VERIFIED_LIVE_DC` K_geom,total=**1.209821310**（i_in_res=0.0，kcl=5.385e-14；3946 nodes/7661 elems）；P2 `VERIFIED_LIVE_DC` K=**1.570259569**（kcl=3.397e-14；3628/7044）；P3 `VERIFIED_LIVE_DC` K=**1.566583983**（kcl=4.052e-14；4000/7791）。
- **v003 判定与误差**：

| 点 | 族/角色 | feature in_domain / outside_z | raw in_domain | would_be_used | K_pred ± std | K_FEMM | (pred−target)/target | 存储 rel_error_pct | verdict |
|---|---|---|---:|---|---:|---:|---:|---:|---|
| P1 | `r1_staggered` 1×2, px=1.4, py=1.2 | True / 0.0 | True（outside=[]） | **True** | 1.263540 ± 0.041472 | 1.209821 | **+4.440235%** | 4.440235 | IN_DOMAIN_LARGE_DEVIATION |
| P2 | `r1_staggered` 1×4, px=1.3, py=1.1 | True / 0.0 | True（outside=[]） | **True** | 1.644483 ± 0.043736 | 1.570260 | **+4.726807%** | 4.726807 | IN_DOMAIN_LARGE_DEVIATION |
| P3 | `r2_rect` 2×4, px=1.4, py=1.2（对照） | True / 0.0 | True（outside=[]） | True | 1.566131 ± 0.001804 | 1.566584 | **−0.028900%** | 0.028900（正幅度） | IN_DOMAIN_PASS |

- **结论**：`domain_gate_failure=true`、`gate_loophole_points=['P1','P2']`、`control_passed_points=['P3']`、`n_points=3, n_femm_verified=3, n_in_domain=3, n_in_domain_pass=1, n_in_domain_large_deviation=2, max_in_domain_rel_error_pct=4.726807, tolerance_pct=2.0, in_domain_check_passed=false`。P1/P2 误差超预注册 2% 容限；P3 通过。**未改模型/DB/训练数据、未重训**（`integrity.model_files_unchanged=true`、`db_unchanged=true`、`v003_model_status_in_db_readonly=RELEASED_RESEARCH`、`model_status_changed=false`、`model_retrained_or_refit=false`、`main_db_written=false`、`training_data_changed=false`、`metadata_bounds_match_training=true`、`v003_evaluation_refit=false`）；DB 只读 census：L2 58 行、训练样本 32、SHA before=after。
- **物理退化与模型偏差来源（observation + inference）**：JSON 明示 `r1_staggered` 在 n_rows=1 时只有 row 0、`FemmViaCoupon.positions_m` 不施加 stagger 位移，孔位与同 `(n_cols, pitch_x)` 的 `r1_rect` 完全相同；但 v003 训练集中 `staggered=1` 只出现在 `n_rows=2`（`r2_staggered`），`n_rows=1` 只出现在 `r1_rect`（`staggered=0`），因此 `(n_rows=1, staggered=1)` 是逐特征边界盒内的未观测联合组合。**inference**：JSON 的 `rect_twin_observation` 显示模型对同孔位 rect twin 的预测几乎等于真实 FEMM（P1 twin K_pred=1.213899 vs target 1.209821，差 +0.337%；P2 twin K_pred=1.569622 vs target 1.570260，差 −0.041%），而 staggered 预测相对 twin 分别抬高 **+0.049641（+4.09%）/+0.074861（+4.77%）**，几乎正好等于 P1/P2 的误差（4.44%/4.73%）。即偏差主要来自 GPR 把仅在 n_rows=2 学到的 `staggered=1` 偏移外推到退化的 n_rows=1，而非 FEMM 误差或一般插值失败。该推断与 JSON 逐字观察一致，但根因分解未做消融实验（**unknown**：是否其他未见联合组合亦存在类似漏洞）。
- **局限（JSON `limitations` 7 条）**：v003 原始/特征盒内唯一真正未见族是退化 `r1_staggered`（`r2_staggered`/`r2_rect`/`r3_rect` 已在训练组，`r3_staggered` 是 held-out TEST/VERIFY/VERIFY2 族，`LAYOUT_SCAN` pad_width=6.5 mm、n_rows=4/5 超出原始域）；P1/P2 的 `(n_cols, pitch_x)` 孔位布局虽新，但结论仅针对 `(staggered=1, n_rows=1)` 未观测联合组合，不是非退化交错阵列检查；仅 3 点、单网格 0.15 mm、2-D DC 固定 0 V；0.0289% 对照的存储 `rel_error_pct` 为正幅度而 signed 为 −0.0289%（RUN_REPORT 第 246 行写“+0.029%”，README 第 45 行写“−0.03%”，见 §5）。
- **清理**：9 文件 / **1,169,648 B**，已删除；文件名/字节哈希清单在 JSON `raw_cleanup`。

### 3.8 Dowell 1-D vs FEMM 4 层多层对照（observation）

`artifacts/validation/dowell_vs_femm_multilayer_v016.json`（`status=COMPLETED`、`hardware_status=NOT_RELEASED`，generated 2026-12-28T13:32:13Z；来源为只读 V0.1.5 4 层扫描 JSON，源 SHA 固定校验通过，离线无新求解）：

- **范围**：6 个真实 FEMM case（block/interleaved × 100/400 kHz fine + 100 kHz coarse）/ 24 层记录；铜 0.5 mm、宽 10 mm、层间 0.2 mm、深度 1 m；层解析 Dowell 与闭式等效层数交叉校验在 1e-9 内一致。
- **总量偏差**（signed `(Dowell − FEMM)/FEMM` 或对应定义，见 JSON definitions；FEMM vs Dowell）：范围 **−29.89%…−16.06%**，平均 **−23.12%**，median abs 21.49%，max abs **29.89%**（`block_t0p5mm_f100khz_fine`，FEMM 4.978352 vs Dowell 7.100830，ratio 1.4263）；6/6 case FEMM 低于 Dowell。按频率：100 kHz 4 case 平均 −24.95%，400 kHz 2 case 平均约 −19.45%（400 kHz block −22.85%，interleaved −16.06%）。按拓扑：block 3 case 平均 −27.49%，interleaved 3 case 平均 −18.74%。
- **逐层**：−31.13%…−14.74%（block 100k 内层最差 −31.13%，interleaved 400k 外层/内层约 −17.4%/−14.74%；P_ac/层分布对称）；两模型均给出 interleaved < block：100 kHz FEMM 降幅 **62.21%**（4.978→1.881）vs Dowell **66.83%**（7.101→2.355）；400 kHz FEMM **64.10%**（11.188→4.016）vs Dowell **67.00%**（14.501→4.785）；趋势一致。
- **口径限制**：仅固定几何/频率/网格观察，不构成设计规则或硬件验证；1-D 闭式/层解析与 2-D 开放无磁芯盒的边界条件不同；`considered_not_applied` 列出 4 个未应用对照；`limitations` 7 条。

### 3.9 PLECS 600 s 长尝试（observation）

`artifacts/plecs_live/llc_sim_run_long_v016.json`（36,766 B，SHA-256 `de2b661d…`，generated 2026-12-28T13:29:06Z）：

- `status=FAILED`、`block_code=FAILED_RPC_SIMULATE`、`blocked=false`、`live_simulation_executed=false`、`simulation_result_received=false`、`physical_verification=UNVERIFIED`、`rpc_call_attempted=true`；`port_check.listening=true`、`state=LISTENING`；flags：`allow_rpc=true, execute=true, keep_temp=false, allow_extended_sim_timeout=true, long_outputs_requested=true`。
- 模型：源 `…\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs`，size 100,882 B，SHA-256 `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`，`source_unchanged=true`；启动前只改临时副本第 2 行模型名（`LLC16K`→`LLC16K_PMDOS_20261228T132906Z_0257d4`，`only_name_header_changed=true`）。
- 仿真窗口：0–0.475 s（模型 header TimeSpan=0.475，`covers_full_model_header_window=true`），`output_times_points=1001`，`raw_result_file` 目标未产生。
- RPC 实际时序（`execution.rpc_calls`）：
  1. `plecs.load`：HTTP 200，**0.517 s**，无 fault；
  2. `plecs.simulate`：HTTP 200，**601.128 s** → fault **-34000**，`fault_string="Simulation error: Simulation exceeded maximum runtime of 600 seconds. "`，`error="plecs.simulate failed: XML-RPC fault -34000: …"`；
  3. `plecs.close`：HTTP 200，**0.471 s**，无 fault；
  - `result_files=[]`、`result_summary` 无波形；`wall_elapsed_s=602.175`。
- 清理：临时副本 100,912 B，SHA-256 前后均为 `17c0b56f…`，`cleanup.manifest` 1 文件 / `manifest_total_bytes=100,912`、`deleted=true, kept=false, error=null`；**JSON 未见临时工作目录 142,629 B 的字节/文件清单**（README 第 52 行与 RUN_REPORT 第 249/251 行称“临时副本 100,912 B + 工作目录 142,629 B 已清理、合计 243,541 B”；全仓 `git grep` 该数字仅命中 README/RUN_REPORT → 142,629 B 部分无 artifact 清单，**unknown**，见 §5/§3.12）。
- 结论：RPC/加载/关闭通路再次实证可达，但 LLC16K 在当前模型/求解设置下 600 s 服务端时限内仍无任何波形/损耗/效率/稳态结果；报告建议不要盲目加时，先排查 CScript/MaxStep 或有界 TimeSpan。`next_steps` 6 条与 `warnings=[]`。

### 3.10 解析/工程模块、L4 导入与波形分析（observation）

- `artifacts/analytical/thermal_examples_v016.json`（33,309 B）：`summary`：6 条热主题 curated 记录复核，2 条可用 L0 1-D 模块复算、4 条不可（缺参数不编造）；2 条 curated 示例（Fineline `via_barrel_thermal_resistance_k_per_w`=**192.915083**（精确面积）与 193.008461 K/W（记录截断面积 0.021588 mm²），对照记录值 193 K/W；TI AN-2020 **261.156239 K/W**，对照 261 K/W）+ 3 条 illustrative 示例；`material_defaults_built_into_module=0`、`l4_measurements_calibrated=0`；`test_thermal` 55 项通过。
- `artifacts/analytical/llc_fha_examples_v016.json`（74,700 B）：`summary`：13 示例（12 computed + 1 rejected、1 个 15 点 sweep），`all_boolean_checks_passed=true`、`all_outputs_finite=true`、`structure_derived_examples_are_simulation_results=false`；限制明确“structure-derived examples 是静态模型文本的 illustrative 映射，不是 PLECS 输出；PLECS live 仍 UNVERIFIED/FAILED”；`test_llc_analytical` 24 项通过。
- `artifacts/analytical/loss_budget_examples_v016.json`（83,419 B）：`status=RESEARCH_ONLY_NOT_RELEASED`；`summary={total:6, computed:3, computed_in_domain:2, computed_extrapolation:1, rejected:3, all_outcomes_match_expectations:true}`；逐例：`pc95_in_domain_100khz_100mt_100c_foil_70um`（computed_in_domain）、`…foil_500um_vi_output`（computed_in_domain）、`pc95_temperature_90c_rejected`（rejected）、`pc95_frequency_400khz_100c_rejected`（rejected）、`pc95_frequency_400khz_100c_extrapolated`（computed_extrapolation）、`invalid_via_count_rejected`（rejected）。**与 README/AGENTS/RUN_REPORT “2 外推/3 拒绝”表述不一致（见 §5）**；`test_loss_budget` 32 项通过。
- `artifacts/workflows/l4_measurement_intake_example_v016.json`（14,611 B）：`artifact_status=SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`、`contains_real_measurements=false`、`records=4`；`notice` 明示所有 ID/数值/哈希/人员/仪器均虚构，原始哈希只是占位标签字符串 SHA-256、对应原始文件不存在，不得作为 L4 证据/训练/校准/设计输入；DB L4 仍 0；`test_l4_measurements` 69 项通过。
- `artifacts/plecs_live/waveform_analysis_contract_v016.json`（32,103 B）：`simulation_evidence=false`、`live_simulation_executed=false`，范围明示不含 PLECS RPC/进程/模型/求解器调用；`implemented_checks` 4 项、`rejected_inputs` 11 项；`test_plecs_waveform_analysis` 63 项通过。
- `artifacts/maxwell_via_anchor_plan_v016.json`：dry-run 计划，见 §3.5；`test_maxwell_via_anchor_plan` 43 项通过。

### 3.11 文献、外部数据与数据集校验（observation）

- `curated_benchmark_points_v016.jsonl`（37,488 B，SHA-256 `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`）：10 行，`case_id` 10 唯一，全部 `status=CURATED_NOT_REPRODUCED`、`verification_status=CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`；v016 的 `source_kind`：PAPER_EXPERIMENT 3、PAPER_SIMULATION 6、ENGINEERING_TECHNICAL_GUIDE_CALCULATION 1；内容覆盖漏感、AC 电阻 FEA/解析误差、绕组损耗/总损耗、最大温度、过孔 DC 电阻（Lin 1.8 µH、Hu 0.655 mΩ/23%、Mensouri 0.2 mΩ/15.33 µH、Prakash 12.2 W、Taylor 21%、Souza 65.2 °C、Mukherjee 55 W、Siemens 3.47 mΩ）。v014 10 + v015 10 + v016 10 = **30 行 / 23 个唯一来源**（`source_url`/`title`/`zotero_key` 均 23），全部 `CURATED_NOT_REPRODUCED`。
- `artifacts/validation/curated_benchmark_reproduction_v016.json`（107,190 B，generated 2026-12-28T15:45:18Z，`solver_runs_performed=[]`、`network_used=false`、`datasets_modified=false`）：
  - **输入仅 `curated_benchmark_points_v014.jsonl` 与 `v015.jsonl` 各 10 条（合计 20 条）；`cases` 20 条 = v014 10 + v015 10，无 v016 行**；inputs 记录的 v014 bytes=25,257、sha256=`d5f943a4897926eb0a07f6bd08b52f9e20adf9ebd8b9a00ef54df0c7f865a952`（LF 归一化后的规范字节），而磁盘/清单/数据集校验的 v014 为 25,267 B、sha256=`ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5`（CRLF 字节）；v015 37,308 B / `03fb909e…` 两者一致。脚本 `_canonical_text_bytes` 明确对 `.json/.jsonl/.md/.txt/.csv` 做 CRLF→LF 归一化后哈希，属**双哈希口径**（见 §5）。
  - `summary`：`total_cases=20, by_status={REPRODUCED_L0:2, UNIT_SANITY_ONLY:1, NOT_REPRODUCIBLE_MISSING_INPUTS:17}, by_classification={IMMEDIATE_L0:2, NEEDS_FEMM:3, NEEDS_MAXWELL_3D:6, NOT_REPRODUCIBLE_MISSING_INPUTS:9}`。
  - `REPRODUCED_L0`（2）：Fineline `r_th_exact_area=192.915083 K/W`（相对 193 −0.0440%）、`r_th_recorded_area=193.008461 K/W`；TI AN-2020 `theta_via=261.156239 K/W`（相对 261 +0.0599%）；容差 0.1% 均 PASS。
  - `UNIT_SANITY_ONLY`（1）：Dixon 3F35 45 mW/cm³ = 45 kW/m³（派生体积 2 cm³ 自洽），Pv(500 kHz,40 mT) **未复现**、3F35 材料参数未拟合/未入库。
  - 分类未复现 17（仅分类，未数值复现）：需 FEMM 3、需 Maxwell 3D 6、缺输入 9；`unit_sanity_only_case_ids` 为 Dixon 1 条、`not_reproducible_case_ids` 17 条，2+1+17=20，三组互斥。
- `artifacts/validation/external_benchmark_usability_v016.json`（187,751 B）：7 datasets / 114 cases，`classification_counts={L0_EXACT_RECOMPUTED:3, L0_APPROX_RECOMPUTED_RDC:17, NOT_COMPUTABLE_WITH_CURRENT_L0:91, INPUT_ONLY_NO_REFERENCE_RESULT:3}`；`l0_recomputed_case_count=20`；`usable_for_counts` 以 `EXTERNAL_TREND_REFERENCE_ONLY:96` 等为主。重算摘要：`p55_exact_symmetric_slab` 4 行对精确 1-D/存储值差 ≤3.3e-16（EXACT_1D_IDENTITY_NOT_VALIDATION，非验证）；`jlcpcb_trace_rdc_approx` 16 例 vs JLC 解析预测 mean abs **1.685%**、median abs 1.182%、max abs **5.356%**（`kicad_jlcpcb8l__L_circle_lowDCR_25x25mm_N10`），vs FastHenry R_dc mean abs 1.784%/max 8.616%；`p67_rdc_approx` 1 层 17 匝方形螺旋 L=0.25616 Ω 左右（README 称 +2.47% vs measured/second-hand；按 JSON 字段为准）；`spiral2l_ambiguity_sensitivity` 因方形/圆形与端接约定缺失判 `NOT_COMPUTABLE_WITH_CURRENT_L0`（square −0.202%/circle −21.30% 仅敏感性，不得事后择优）。FBW `.tab` 为外部 Maxwell SolidLoss 扫频，缺尺寸/叠层/激励，仅趋势参考；PyETK 仅输入模板。全部仍 `UNVERIFIED_EXTERNAL_REFERENCE`，不混入 L2/L3 训练。
- canonical `artifacts/validation/datasets_validation_v013.json`（15:32:27Z，130,764 B）：`status=VERIFIED, exit_code=0, file_count=26, records=912, failure_count=0, warning_count=84`；警告构成 `{duplicate_doi:68, absolute_path:13, unsupported_file_type:3}`，与 `docs/reviews/datasets_audit_v016.md` S2 预览一致（该审计 F-09 指出的 canonical 滞后（仍 25/902）已在本提交修复；F-01 OA 逐行 license_note 等其余建议是否处理不属本审计核心，未回查原文）。
- **unknown**：本轮未打开 Zotero/PDF、未联网复核 curated 页码/引文/PDF 哈希与外部仓库上游字节，也未重跑复现脚本；全部 `CURATED_NOT_REPRODUCED` / `UNVERIFIED_EXTERNAL_REFERENCE` 语义保持不变，不是设计规则或硬件放行证据。

### 3.12 临时文件清理核查（observation）

| 来源 | 证据位置 | 文件数 | 记录字节 | MB（10⁶） | 状态 |
|---|---|---:|---:|---:|---|
| Maxwell V0.1.6 首轮 partial（含失败 construct 6 files/29,802） | `maxwell_via3d_validation_v016/via3d_validation_summary.json.raw_cleanup_total` | 88 | 723,384,279 | 723.38 | `all_removed=true`（400k_coarse 41/268,752,471；100k_fine 41/454,602,006；失败 construct 6/29,802） |
| Maxwell V0.1.6 续跑新增（400k_fine） | `…_complete/via3d_validation_summary.json.raw_cleanup_total.per_case` | 41 | 454,767,850 | 454.77 | 已删；complete 汇总 123 文件/1,178,122,327 B 为三成功 case 复用+新增（不含首轮失败 construct 29,802 B） |
| **Maxwell V0.1.6 物理删除小计** | partial + 续跑新增 | **129** | **1,178,152,129** | 1,178.15 | 与 README/报告一致；`all_removed=true`，无残留进程/临时目录 |
| FEMM 4 层网格（最终 + 先前失败尝试） | `multilayer_mesh_v016.json.raw_cleanup` + `prior_failed_attempts` | 16 + 16 | 145,614,279 + 142,325,989 = **287,940,268** | 287.94 | 两次均逐文件 SHA-256 删除 |
| FEMM 1 MHz 单箔 | `foil_1mhz_v016.json.raw_cleanup` | 24 | 70,848,300 | 70.85 | `all_deleted=true` |
| FEMM 双箔收敛 | `two_foil_convergence_v016.json.raw_cleanup` | 18 | 58,313,602 | 58.31 | `all_deleted=true` |
| FEMM 温度扫描 | `temperature_sweep_v016.json.raw_cleanup` | 28 | 31,629,183 | 31.63 | `all_deleted=true` |
| v003 独立族检查 | `independent_family_check_v016.json.raw_cleanup` | 9 | 1,169,648 | 1.17 | `deleted=true` |
| PLECS 长尝试临时副本 | `llc_sim_run_long_v016.json.execution.cleanup` | 1 | 100,912 | 0.10 | `deleted=true`，SHA 前后一致 |
| PLECS 临时工作目录（文字声称） | README 第 52 行 / RUN_REPORT 第 249/251 行（JSON 未记录） | — | 142,629（声称） | 0.14 | **unknown**：JSON 无该目录逐文件字节/哈希清单；全仓 grep 仅命中 README/报告 |
| **V0.1.6 合计（报告口径）** | 1,178,152,129 + 287,940,268 + 70,848,300 + 58,313,602 + 31,629,183 + 1,169,648 + 243,541 | — | **1,628,296,671** | **1,628.30（约 1.63 GB）** | 与 README/报告一致；其中 **1,628,154,042 B** 可由 JSON 清单复核，142,629 B 仅文字记录 |

- 仓库 `artifacts/archive/` 之外原始求解器文件清点：**无 `.aedt/.aedtresults/.fem/.ans/.pdf` 残留**；仅 74 `.fec` + 74 `.anc` V0.1/V0.1.2 历史受控 FEMM 证据。被删原始文件本轮无法重新哈希/读取，仅能核对清单字节、状态与算术自洽。`artifacts/archive/**` 428 个文件为有意排除的历史快照（含旧 `.fec/.anc` 等），未纳入清单。
- **口径注意（observation）**：REPORT 第 240 行同时写“合并完成 campaign 清理 123 文件/1,178,122,327 B（首轮 88 文件/723,384,279 B + 本轮补跑新增 41 文件/454,767,850 B）… 实际物理删除合计 1,178,152,129 B”——123/1,178,122,327 与 129/1,178,152,129 差 29,802 B（首轮失败 construct），报告已说明但读者易混；V0.1.6 总清理采用物理删除 1,178,152,129（正确）。

### 3.13 子代理审计记录（observation）

- `artifacts/validation/subagent_audit_v016.json`（17,433 B，recorded 2026-12-28T15:45:00Z）：`launched=20`、`returned=20`、`state=all_returned`、`followups=2`、`target_revision=0.1.6`、`subagents` 20 条、`parent_integration` 列 5+ 项主会话复核动作（版本升级、重生成 datasets/maxwell validator、KI-14 动态加入 report、报告/测试/清单/审计重生成等）；`V0_1_validation.json.V01-19` 动态读取该文件并记 VERIFIED（`launched=20, returned=20, followups=2`）。仅证明记录存在与字段一致；子代理声明本身不是独立验收的一部分。

---

## 4. 当前成熟度与距离“自动平面变压器设计平台”

### 4.1 状态分类（基于第 3 节证据）

- **VERIFIED（本轮可复核范围内成立）**：
  - 软件/证据底座：`aa5624a` 快照 696/696 清单 SHA-256、独立审计 6/6、V01 19/0/1、保存日志 1635 项（1622 通过/13 opt-in skip）、离线子集 67 模块/1526 条（1515 通过/11 skip，含 4 条 docstring 归位口径）、SQLite 完整性与 82 样本/v003 指标、archive 外无新原始文件残留、清理 1,628,296,671 B 算术自洽（1,628,154,042 B 有 JSON 清单）。
  - V0.1.6 新增真实执行与记录：Maxwell 3D 2via 100/400 kHz 两档网格 3 必需 case 全部 SOLVED、网格/频率判据与独立校验器 VERIFIED、首轮 partial 失败保留、过程/临时清理；FEMM 4 层 3 档网格+空气、双箔 4 档网格+空气/盒、1 MHz、温度 4 项真实求解与自洽检查；v003 独立族真实 FEMM 检查并如实判 FAILED（KI-14）；Dowell vs FEMM 多层离线对照；PLECS 600 s 授权长尝试真实时序/超时/绿色源未变/临时副本清理；thermal/llc/loss_budget/l4/waveform 模块与 6 类示例/契约（软件行为）；curated 30 行/23 来源、20 行复现分类 2 L0+1 sanity、外部 114 条可用性分类、datasets 26/912/0/84 与 canonical 重生成。
  - 既有 V0.1–V0.1.5 真实证据：58 FEMM DC 样本/116 原始哈希、v003 研究代理（历史评估）、12 布局耦合 DC、Dowell L1、KiCad 研究板 DRC、Xie 2026 复现。
- **PARTIAL（真实但范围受限/未闭环）**：
  - Maxwell 3-D：仅简化 2via 双层铜 coupon 达到 `VERIFIED_LIVE_BENCHMARK`；无焊盘/反焊盘/磁芯/介质/温度/粗糙度/完整绕组/PCB 叠层；仅 2 档网格、无 DC/低频锚点、无端子功率平衡/场导出；单块仍 `UNVERIFIED_LIVE`、双箔仅 20% 容差、V0.1.5 campaign 仍 `FAILED`、`100k_coarse_repro` 跳过；`planar3d_runner` 仍仅 dry-run。
  - FEMM 2-D AC：全部为孤立/简化 2-D 研究 coupon；温度仅均匀等温线性 ρ(T)，无自热/热网络；4 层低于 Dowell 的开放边界解释为未独立验证推断；未进入 DB/代理/优化；不能外推为完整变压器 AC 损耗。
  - 解析/工程模块：thermal 仅单孔/一维 L0 示例，llc 仅理想 FHA 示例，loss_budget 仅 6 示例且无默认材料，l4 仅合成示例，waveform 仅离线契约；无热网络/自热/绝缘/EMC/完整 LLC 模态/实验校准；均未接入设计闭环预测。
  - 代理模型：仅 v003 固定 0 V DC 2D、固定几何/材料参数、VERIFY2 5 点同族（KI-02）、恒定特征（KI-05）、不确定度未校准；耦合/AC/L3 无新模型；v003 因 KI-14 在联合特征上不可信；OOD 仅此前 r4_staggered 单族 + 本次 r1_staggered 暴露漏洞。
  - 文献/外部数据：30 条 curated 全部 `CURATED_NOT_REPRODUCED`，仅 2 条 L0 热阻复现 + 1 条 unit sanity；复现/分类仅覆盖 v014+v015 20 行；外部 114 条全部 `UNVERIFIED_EXTERNAL_REFERENCE`，L0 仅 20/114 可重算且非验证；OA/GitHub 内容真伪未独立回源。
  - 系统级/EDA：PLECS 无任何波形/损耗/效率/稳态；KiCad 仅研究 coupon。
- **UNVERIFIED / BLOCKED**：
  - Maxwell 2via 绝对 R_ac 的 DC/低频锚定与峰值相量约定复验、端子功率平衡；`100k_coarse_repro` 未执行；正式多级网格渐近收敛未做；完整 3-D 变压器模型不存在。
  - PLECS LLC16K 波形/损耗/效率/稳态（600 s 内服务端超时，无结果）；PLECS 工作目录 142,629 B 清理明细；托管 CI run `52331504839` 结果；GitHub Actions Linux 额外 host skip 数；文献/外部来源页与引文逐字真伪；被删原始求解器文件内容（仅清单可核）。
- **FAILED（如实保留）**：
  - v003 独立族检查 `FAILED`（`IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`；P1/P2 in-domain 且 would_be_used=True，误差 +4.44%/+4.73% > 2% 容限；P3 对照通过）→ KI-14 OPEN/HIGH；
  - PLECS `plecs.simulate` 长尝试 `FAILED`（fault -34000，600 s 超时，无波形）；物理验证 `UNVERIFIED`；
  - 历史既有：Maxwell via validation V0.1.5 `FAILED`（3 必需 case 在 analyze 失败）、V0.1.4 via `UNVERIFIED_LIVE`；`artifacts/maxwell_v012` 主校验 summary 仍 `FAILED`（未改）。
- **NOT_RELEASED**：任何 PCB 制造、800 V/高压绝缘、热、局放、安规、EMC、样机加电、制造发布均未做；所有硬件相关结论保持 NOT_RELEASED。

### 4.2 主观成熟度评估（明确标注：主观判断，不是测量值）

> 下表评分与百分比是审计者依据第 3 节证据的主观加权判断，用于传达“还差多远”，不是客观测量或精确进度指标。

| 能力维度 | V0.1.5 评分 | **V0.1.6 评分（0–10）** | 变化依据 |
|---|---:|---:|---|
| 证据链/审计/清理/可复现记录 | 9.0 | **9.0** | 696/696 快照清单、6/6 独立审计、1635 测试、67/1526 离线口径、1.63 GB 清理、首轮 Maxwell partial 失败与 resume 完整保留、KI-14 主动暴露并落盘；扣分：PLECS 工作目录 142,629 B 无 JSON 清单、V01-20 旧字段/README PLECS 旧行、loss_budget 外推数文字不一致、reproduction 仅覆盖 20/30、new_data_summary 未覆盖全部 v016 分析/解析产物、托管 CI 无留痕、清单行尾耦合仍在 |
| 软件架构/协议/Schema/离线测试 | 8.5 | **8.8** | 离线子集 52→67 模块、998→1526 条；新增 5 个解析/导入/波形模块与 dry-run 计划（55/24/32/69/63/43 测试）；扣分：模块表 `unknown` 桶仍存 5 条 docstring 测试、清单依赖 Windows 行尾且 CI 不校验真实清单、Linux CI 结果未落盘 |
| L0/L1 解析与 DC 2D 数据工厂 | 5.5 | **5.5** | 新增 thermal/llc/loss_budget 模块与示例、Loss budget 首次把 Dowell 铜损+Steinmetz 磁芯+过孔/铜条 DC 损耗聚合（L0/L1 示例）；但 DB/代理/数据工厂完全未变（82 条）；v003 暴露域门禁漏洞，DC 代理可信度未升反受限 |
| 耦合 DC 2D 研究 | 3.5 | **3.5** | 无变化（12 布局 0/12 满足 0.25 W，未重训代理） |
| 2-D AC（FEMM） | 5.0 | **6.0** | 4 层 3 档铜网格+空气网格收敛（≤0.091%）、双箔 4 档网格+空气/盒（≤0.072%/+0.415%）、1 MHz 三截面（R_ac/R_dc 1.5197/1.5005/5.8656）、20/60/100 °C 温度扫描（14/14）；但均孤立 2-D coupon，无磁芯/过孔/端接/3-D/自热，未入 DB/代理 |
| 3-D AC（Maxwell） | 3.0 | **4.3** | 2via 双层铜 coupon 首次完成 100/400 kHz 两档网格验证（`VERIFIED_LIVE_BENCHMARK`、独立校验器 VERIFIED、failure→resume 链完整）；仍是简化 coupon（无焊盘/反焊盘/磁芯/热/完整绕组）、仅 2 档网格、无 DC 锚点/端子功率平衡、可选复现跳过，不能外推生产模型 |
| 系统级（PLECS）与波形耦合 | 1.5 | **1.5** | 授权 600 s 长尝试仍服务端超时 601.1 s 无波形；新增离线 waveform_analysis 契约（合成/未验证）不产生仿真证据；瓶颈量化为“当前模型/求解设置 600 s 内不可完成”，但无任何电路波形/损耗/效率结果 |
| 磁芯损耗/热/绝缘/EMC/机械 | 2.0 | **2.6** | thermal L0 示例（Fineline/TI 复算）、loss_budget 首次接入 41 行 Steinmetz 显式材料与 6 示例、温度扫描 ρ(T) 均温响应；但无热网络/自热/磁芯几何/绝缘/局放/EMC/机械模型，无实验校准，材料参数未成为设计放行库 |
| L4 实测校准/制造发布 | 0.5 | **0.6** | 新增 `l4_measurements.py` 严格导入/校验/观察性对比模块（69 测试）与合成示例；DB L4 仍 0，无任何真实测量；0.6 只反映“导入校验工具就绪” |

- **整体相对“完整自动平面变压器设计平台”**：**主观约 27–32%**（V0.1.5 为 25–30%，上调约 2 个百分点）。分解：**证据/软件基础设施约 70–75%**（V0.1.5 约 68–74%）；**物理/多物理设计与闭环约 15–20%**（V0.1.5 约 13–18%）。
- **依据**：V0.1.6 的增量主要是“Maxwell 3D 2via 简化 coupon 从单点/失败推进到首个已验证的多频两档网格 benchmark”“FEMM 2D AC 从单箔/双箔/多层扩展到 4 层 3 档网格+空气网格、双箔 4 档网格+空气/盒、1 MHz 与温度扫描”“主动独立检查暴露 v003 域门禁漏洞并诚实保留”“新增 L0/L1 解析与导入工具、Dowell-多层对照与文献/外部数据分类”。这些让 3-D AC 子维度从 3.0 升到 4.3、2-D AC 从 5.0 升到 6.0、解析/热/损耗子维度小幅上升；但 **没有新增任何完整 Maxwell 变压器/磁芯/热/DC 锚点/端子功率平衡，没有 PLECS 波形，没有 L4 实测，没有热/绝缘/EMC 闭环，没有 AC/耦合/L3 代理，没有把任何 v016 求解/数据接入 DB/优化闭环，也没有从规格到优化到 EDA 的自动设计链路**；v003 的 KI-14 还说明现成代理在未见联合特征上会给出错误域内预测。故整体距“完整自动设计平台”仍约七成。

### 4.3 相对 V0.1.5 改变了什么

1. **Maxwell 3D 2via 首次达到 `VERIFIED_LIVE_BENCHMARK`**：内存感知首轮 partial（2 solved + 1 construct 失败）保留只读后，`--resume-from` 仅补跑 `400k_fine`（277.13 s，累计 1051.8 s）；400 kHz coarse/fine 2.561313/2.561307 mΩ、100 kHz fine 2.415684 mΩ；100/400 kHz 网格变化 −0.0267%/−0.00026%、频率趋势 +6.000%/+6.028%；criteria 11/11、独立校验器 VERIFIED；首轮清理 88/723,384,279 B + 续跑新增 41/454,767,850 B = 1,178,152,129 B；无残留进程/目录。**意义**：V0.1.4 单频 `UNVERIFIED_LIVE`、V0.1.5 `FAILED` 之后首次用同一 2via coupon 走完多频两档网格验证；范围仍仅简化 coupon。
2. **FEMM 2-D AC 收敛性/频段/温度覆盖继续加厚**：4 层 3 档铜网格+空气网格（8/8；最细两档 −0.0786%/−0.0466%，空气 −0.0465%/−0.0272%；低于 Dowell 持续 −29.95%/−20.17%）；双箔 4 档铜网格+空气/盒（9/9；400 kHz −0.0722%、100 kHz −0.0085%、空气 +0.0351%、盒 +0.4148%；20/20 检查、与 v015 重叠档 0 差、vs Maxwell −4.06%/+1.47%）；1 MHz 单箔（12/12；R_ac/R_dc 1.5197/1.5005/5.8656，噪声 ≤0.41%）；20/60/100 °C 温度（14/14；R_dc +31.44%、R_ac +13.47–26.71%、比值 −3.60…−13.67%，8/8 对）；全部 2-D 研究 coupon，未入 DB/代理。
3. **v003 独立未见族检查暴露 KI-14**：真实 FEMM 3/3 通过 KCL；P1/P2 `r1_staggered` 被冻结 v003 判域内且 would_be_used=True，误差 +4.44%/+4.73% > 2% 容限；P3 `r2_rect` 对照 −0.03% 通过；模型/DB 未改未重训；`rect_twin_observation` 表明偏差几乎全来自 staggered=1 特征（训练仅 n_rows=2 有），而非 FEMM/一般插值；KI-14 OPEN/HIGH。**意义**：把“V0.1.5 r4_staggered 单族正确拒绝”扩展为“逐特征边界盒对未观测联合组合有系统漏洞”的实证，避免把窄域代理误当可靠。
4. **PLECS 从 75/45 s 超时推进到 600 s 授权长尝试仍超时并完成诊断**：load 0.517 s / simulate 601.128 s → 服务端 -34000 “exceeded maximum runtime of 600 seconds” / close 0.471 s；无波形；源模型 SHA 未变；临时改名副本 100,912 B 清理；不再建议盲目加时，改为排查 CScript/MaxStep/有界 TimeSpan；保持 `FAILED/UNVERIFIED`。
5. **新增 L0/L1 解析、导入校验与 dry-run 计划**：`thermal.py`（55 测试；Fineline 192.915/193.008、TI 261.156 K/W；2 curated+3 illustrative；4 缺输入未编造）、`llc.py`（24 测试；13 示例 12 computed/1 rejected，illustrative 非 PLECS）、`loss_budget.py`（32 测试；Dowell 铜+显式材料 Steinmetz+过孔/铜条 DC，6 示例实际 2 域内/1 外推/3 拒绝）、`l4_measurements.py`（69 测试；严格 SI/不确定度/k=1/原始 SHA-256/路径校验+观察对比；合成示例、真实 L4=0）、`waveform_analysis.py`（63 测试；合成/解析未验证契约）、`via_anchor_plan`（43 测试；dry-run，全部 executed=False）。均为 L0/L1 或工具/计划，非求解器/实验证据。
6. **Dowell 1-D vs FEMM 多层首次定量对照**：6 真实 case/24 层；总量偏差 −29.89%…−16.06%（平均 −23.12%，6/6 FEMM 低于 Dowell）；逐层 −31.13%…−14.74%；两模型均 interleaved<block（FEMM 62.2%/64.1% vs Dowell 66.8%/67.0%）；仅固定 2-D 开放几何观察，暴露 1-D vs 2-D 系统偏差但未场验证归因。
7. **文献/外部数据继续扩充并首次做 L0 复现分类**：curated +10（30 条/23 来源，全部未复现）；复现 2 条 `REPRODUCED_L0`（Fineline、TI 单孔热阻，仅 1-D 闭式范围）、1 条 `UNIT_SANITY_ONLY`（Dixon 3F35 单位/体积）、17 条分类未复现（3 FEMM/6 Maxwell3D/9 缺输入），但仅覆盖 v014+v015 20 行；外部 114 条可用性 3 L0 exact/17 approx R_dc/91 不可计算/3 仅输入；datasets 26/912/0/84（canonical 重生成修复 F-09）。
8. **工程化/清理**：版本 0.1.5→0.1.6（清单 628→696、测试 1090→1635、skip 9→13、离线 52/998→67/1526、新增 15 个离线模块；V01 19/0/1、KI-14 OPEN HIGH、独立审计 6/6、subagent 20/20/2 follow-ups；清理 +1.63 GB）。**未改变**：SQLite 82 样本、v001/v002/v003 状态与指标、FEMM 耦合 DC、L4=0、L3=0、无热/绝缘/EMC、无生产级 3-D/AC 模型、无制造放行。

### 4.4 仍然 UNVERIFIED / FAILED / 缺失（按主题）

| 主题 | 状态 | 说明 |
|---|---|---|
| Maxwell 3D 2via 完整验证面 | **VERIFIED_LIVE_BENCHMARK（简化 coupon）** | 仅 2via 双层铜 coupon、2 档网格、100/400 kHz；无焊盘/反焊盘/磁芯/介质/热/粗糙度/完整绕组；无 DC/低频锚点与端子功率平衡实跑（dry-run 计划 executed=False）；峰值相量约定未在 via 上复验；可选 100k coarse 复现跳过；非正式多级网格渐近研究 |
| Maxwell 3D 变压器/绕组/磁芯 | **缺失 / dry-run** | 仅单块/双箔/2via coupon；planar3d 4P4S 仅 dry-run；无完整变压器 3-D 模型/网格/热/磁芯 |
| FEMM 2-D AC | **VERIFIED_LIVE_AC（范围窄）** | 单箔/双箔/4 层、1 MHz、20/60/100 °C 等孤立 2-D coupon；无磁芯/窗口/过孔/端接/3-D/自热；温度仅均匀等温线性 ρ(T)；4 层低于 Dowell 归因为推断未场验证；未入 DB/代理/优化 |
| v003 域门禁 | **FAILED（KI-14 OPEN/HIGH）** | 未见退化族 `r1_staggered` 被特征域+原始参数域判域内且 would_be_used=True，真实误差 +4.44%/+4.73% > 2% 容限；模型/DB 未改未重训，历史状态仍 RELEASED_RESEARCH；不得用于该联合特征/此类输入；需联合支持门禁或重训 + 独立复验 |
| PLECS | **FAILED(TIMEOUT) / UNVERIFIED** | 75/45 s 与 600 s 授权长尝试（实际 601.1 s）均服务端 -34000 超时、无波形；无损耗/效率/稳态/物理验证；临时工作目录 142,629 B 无 artifact 清单 |
| L4 实验 | **缺失（仅工具/合成示例）** | DB L4=0；`l4_measurements.py` 仅严格导入/校验/观察对比，示例明示合成、无真实测量；无温升/阻抗曲线/效率/制造偏差/校准 |
| 热/绝缘/局放/EMC/机械 | **缺失/仅 L0 示例** | thermal.py 仅单孔 1-D 热阻示例（2 curated+3 illustrative），无热网络/自热/热-电耦合；无绝缘/局放/EMC/机械模型或测试；材料参数未成为设计放行库 |
| 代理模型 | **受限且暴露漏洞** | 仅 v003 固定 0 V DC 2D；KI-02（VERIFY2 5 点同族）、KI-05（固定参数）、不确定度未校准；无耦合/AC/L3/多保真模型；v016 数据未入 DB/训练；v003 对 r1_staggered 类不可用 |
| 核心材料/文献基准 | **软件/溯源已整理；复现缺失** | 41 行材料未实验校准；30 条 curated 全部 CURATED_NOT_REPRODUCED（2 L0 热阻 + 1 unit sanity）；复现/分类只覆盖 v014+v015 20 行；外部 114 条全部未验证参考；未混入训练 |
| 系统级/EDA/设计生成 | **缺失** | PLECS 无波形；KiCad 仅研究 coupon DRC clean；无完整叠层/磁芯/绕组/过孔/端接几何生成与 Gerber/STEP/原理图发布；无多目标多保真优化闭环 |
| 证据集成/口径 | **部分滞后** | V01-20 仍写 FEMM AC NOT_RUN；README 旧 PLECS 行；PLECS 142,629 B 无 JSON 清单；loss_budget 外推数文档不一致；reproduction 20/30；new_data_summary 未覆盖全部 v016 分析/解析产物；清单 Windows 行尾耦合；托管 CI 无日志留存 |

---

## 5. 口径债与风险清单（区分 observation / inference / unknown）

| 编号 | 严重度 | 类型 | 观察 / 风险 | 建议 |
|---|---|---|---|---|
| F-01 | **High（物理/模型风险）** | Observation（已验证） | v003 在 `aa5624a` 中无任何修复/重训/禁用：DB 状态仍 `RELEASED_RESEARCH`，模型自身门禁对 P1/P2 返回 in_domain=True、would_be_used=True；KI-14 仅以文档/报告/已知问题形式存在。twin 分析显示错误几乎全部来自 `staggered=1` 特征从 n_rows=2 外推到退化 n_rows=1（twin 预测仅 +0.34%/−0.04% 偏差）——**inference**；任何仅硬编码拒绝 `r1_staggered` 的“修复”都不能证明其他未观测联合组合（如其他 pattern/层数/参数组合）安全，且需对 TEST/VERIFY2 及新 held-out 族重新独立验证。审计结束时并行 V0.1.7 工作树出现 `domain_gate_hardening_v017.json`、`test_domain_joint_support_v017.py` 等未跟踪文件（不属 `aa5624a`，本轮未读取/评价）→ 是否只拒 r1_staggered **unknown** | 采用通用联合支持规则（按训练中实际观测到的 `(family/pattern/n_rows)` 或特征联合包络/最近邻支持度判定，而非单族黑名单），或在训练集加入退化/联合族数据后重训新版本并保留 v003；对现行 v003 加运行时联合门禁/降级 CANDIDATE 研究状态并写回归测试；独立复验 P1/P2/P3 + TEST/VERIFY2 + 至少 1 个非退化新联合族 |
| F-02 | Medium | Observation（已验证） | 清单仍绑定 Windows 工作树字节：无 `.gitattributes`，696 个清单文件中 200 个含 CRLF；LF 归一化工作树哈希 202/696 不等于清单值；`git show HEAD:` blob 与清单一致 506/696（190 不一致）；Linux CI 不校验真实清单哈希；并行 V0.1.7 修改 3 个受控文件后工作树即降至 693/696（HEAD 快照仍可 696/696） | 增加 `.gitattributes`（`* text=auto eol=lf` 或明确二进制规则）+ 用 LF 规范字节生成清单，或让 CI 校验真实清单（跨平台 canonical hash）；在清单中记录 hash 模式/平台说明 |
| F-03 | Low–Medium | Observation（已验证） | 双哈希口径混用：`curated_benchmark_reproduction_v016.json` 的 inputs 对文本做 CRLF→LF 归一化（v014 记为 25,257 B / `d5f943a4…`），而磁盘/清单/`datasets_validation` 用原始字节（v014 25,267 B / `ce8eda8a…`）；v015 因本身为 LF 两者相同。跨产物直接比 hash 会误判“输入被改” | 在 reproduction JSON 明示 `hash_mode=canonical_lf` 并同时记录 raw bytes/sha，或统一全仓哈希口径 |
| F-04 | Medium | Observation（已验证） | `curated_benchmark_reproduction_v016.json` 只读 v014+v015（20 行），**未覆盖 v016 新增 10 行 curated**（script 输入列表仅 v014/v015；cases 20 = v014 10 + v015 10）；README“30 total”与 reproduction“total_cases 20”并列易被误读为 30 条全部分类/复现；v016 10 行是否可 L0 复现/只需 FEMM 等未分类 | 重命名/标注为 v014–v015 覆盖范围，或在 v017 将 v016 10 行纳入同一分类；文档明确 30 curated vs 20 reproduced/classified |
| F-05 | Medium | Observation（已验证） | 清理账目：PLECS 临时工作目录 **142,629 B** 只在 README/RUN_REPORT 文字出现，`llc_sim_run_long_v016.json.execution.cleanup` 只含 1 文件/100,912 B；V0.1.6 总清理 1,628,296,671 B 中包含这 142,629 B，但可由 JSON 清单复核的为 1,628,154,042 B；被删内容不可恢复 | 补逐文件/目录字节清单或删除未证实数字；在总清理表区分“有清单”和“文字记录”；PLECS 清理写入 `cleanup.work_dir_manifest` |
| F-06 | Low | Observation（已验证） | Maxwell 清理计数两套：complete 汇总 123 文件/1,178,122,327 B vs 物理删除 129 文件/1,178,152,129 B（差 29,802 B 首轮失败 construct 6 文件）；REPORT 第 240 行同时出现两组数字，V0.1.6 总清理用后者（正确但易混） | 在 summary 中显式加 `physical_total_including_prior_failed_artifacts=129/1178152129`，或把首轮失败 construct 附到 complete 汇总说明 |
| F-07 | Low–Medium | Observation（已验证） | 文档数值错误：README 第 51 行、AGENTS 第 49 行、RUN_REPORT 第 248 行均写 loss_budget “6 examples incl. **2 extrapolation**/3 rejection”；实际 `loss_budget_examples_v016.json.summary` 与 6 个例为 **computed_in_domain 2 + computed_extrapolation 1 + rejected 3**（computed 3） | 将文字改为“2 域内 + 1 外推 + 3 拒绝”；报告/README/AGENTS 同步 |
| F-08 | Low–Medium | Observation（已验证） | `V0_1_validation.json` V01-20 仍保留旧字段 `femm_ac_eddy_current = "NOT_RUN / NOT_SUPPORTED_BY_FEMM_CURRENT_FLOW; only DC 2-D current-flow was executed; AC/3-D copper-loss solver not run"`，与 V0.1.3 起 FEMM 2-D AC 探针及 V0.1.6 四项 AC 扩展矛盾（V01-20 整体 UNVERIFIED 的意图是生产级 AC/3D/L4/制造，但该字段易被读成“FEMM AC 从未运行”）；V01-10 仍保留 capability maxwell_live=false/plecs_live=false（与外部 evidence 字段并存，命名易误读） | 更新字段为“FEMM 2-D AC research probes 已跑（列出 v016 四文件）；仅生产级 AC/3D/L4 未验证”，或重命名/加注 capability vs external evidence |
| F-09 | Low | Observation（已验证） | README 第 20 行 PLECS 表格行仍写“live RPC probe **BLOCKED** (port 1080 not listening; no config/process changed)”，与同文件 V0.1.5/V0.1.6 行（端口可达、load/close 成功、600 s simulate 超时）矛盾；README 第 21 行 v003 行仍只写 `RELEASED_RESEARCH`，未在同一行注明 KI-14 限制 | 更新旧表行；在 v003 行加 KI-14 注记/链接 |
| F-10 | Low | Observation（已验证） | `new_data_summary.json` 已更新（15:55:24Z，76 items：29 VERIFIED/45 UNVERIFIED/2 NOT_FOUND），含 v016 Maxwell/FEMM/PLECS/waveform 条目，但未索引 `external_benchmark_usability_v016`、`curated_benchmark_reproduction_v016`、`dowell_vs_femm_multilayer_v016`、`maxwell_via_anchor_plan_v016`、`analytical/*_v016`、`l4_measurement_intake_example_v016`（token 0 命中） | 在 summarize_new_data 增补这些 artifact 类型；或文档明确其只覆盖求解/数据/波形类 |
| F-11 | Low | Observation（已验证） | 托管 CI run `52331504839` 无法独立确认（无 `gh`、API 403 rate limit、仓库无 run ID/日志）；离线 67/1526 来自本地 Windows 日志（1522 显式 + 4 docstring）；`tests.modules` 仍把 5 条 docstring 测试放 `unknown` 桶，使显式相加为 1522；Linux runner 可能有额外 host skip | 把托管 CI 的 run URL/日志摘要（含 Linux 实际 skipped 列表）存入 `artifacts/validation/`；把 docstring 测试归属到模块，消除 `unknown` 桶 |
| F-12 | Low | Observation（已验证） | 符号/措辞不一致：P3 对照 `rel_error_pct` 存为 +0.028900（幅度），signed (pred−target)/target = −0.028900%；RUN_REPORT 第 246 行写“误差 +0.029%”，README 第 45 行写“−0.03%”；P1/P2/P3 的绝对值/有符号口径未统一 | 统一报告 signed error 与 abs error 字段，报告正文标注口径 |
| F-13 | Info | Observation（已验证） | Maxwell `100k_coarse_repro` 因预算跳过（`performed=false`；剩余预算 288.8 s < gate 300 s），100 kHz 网格比较为 V0.1.4 coarse vs v016 fine，非同 run 精确复现；首轮 partial 失败目录保留；仅 2 档网格（fine 0.15 mm / coarse 0.20 mm）、峰值相量约定未 via 锚定、DC 锚点/端子功率平衡仅 dry-run（86 executed 标志全 False） | 不在报告/README 中将 100 kHz 两档变化称为“复现”；预算允许时跑同网格 `100k_coarse_repro`；补 DC/低频锚点与端子功率平衡后再谈绝对 R_ac 可信度 |
| F-14 | Info | Observation（已验证） | FEMM AC 限制：温度仅均匀等温线性 ρ(T)（无自热/热反馈）、网格噪声仅 2 对信息性；4 层低于 Dowell 的开放边界解释为未独立验证推断；多层诊断 `max_per_layer_terminal_vs_loss_rel_diagnostic=2.54` 非门禁；所有 AC 数据未入 DB/代理 | 保持研究 coupon 标注；若升级为设计数据，先定义独立 L2_AC 层级/生产适配器/验证门，并做场图/磁芯/自热/端接覆盖 |
| F-15 | Info | Observation（已验证） | 文献/外部数据仍全部未复现/未验证参考；datasets_audit_v016 的 F-01（OA extracts 48 行缺逐行 `license_note`/`type`/`caution`）在本提交中是否修复未复核；F-09 canonical 滞后已修复（26/912/0/84） | 如继续使用 OA 片段，补逐行许可/预印本 caution；外部数据仅趋势/输入参考，不复跑求解器不称验证 |

---

## 6. 按优先级的下一步建议（主观建议，非本轮执行）

1. **P0 — 修复 KI-14 并建立联合支持门禁（不是只拉黑 r1_staggered）**
   - 现状：v003 对 `(n_rows=1, staggered=1)` 判域内并返回 would_be_used=True，误差 +4.44%/+4.73%；twin 观察表明偏移来自 `staggered=1` 特征外推；DB/模型未改。
   - 动作：在适用域层增加“训练中实际观测的类别/族联合支持”检查（例如按 `(n_rows, pattern)`/family 精确支持或特征联合凸包/最近邻距离阈值），拒绝训练中未同时出现的组合；或在保持旧 v003 只读的同时重训新版本（v004）纳入退化族/扩展联合样本；在未修复前将 v003 运行时降级/标记并加测试确保该类输入 fallback 到真实 FEMM。
   - 验收证据：同一 `independent_family_check_v016` 3 点重跑为 P1/P2 OOD_REJECTED（fallback）或新模型误差 ≤2%；既有 TEST/VERIFY2 指标与域覆盖不退化；新增至少 1 个非退化未见联合族/参数组合独立检查；DB 历史 v003 保留、状态迁移有记录。
2. **P0 — Maxwell 2via 从 benchmark 走向“物理可信”**：先执行已规划 dry-run 的 DC/低频锚点（DC Conduction / 100 Hz–1 kHz）与 100 kHz 端子电流/复功率/损耗平衡后处理，验证峰值相量约定；预算允许时补 `100k_coarse_repro` 同网格复现与第 3 档网格；再把 pad/反焊盘/介质/热/完整绕组纳入新模型，禁止直接外推到制造。
3. **P0/P1 — 把 FEMM 2-D AC 与 Maxwell L3 证据结构化入库（独立 AC/L3 层级）**：将 v014–v016 FEMM/Maxwell 结果（保持 tier 标签，不混入 L2 DC 固定 0 V 训练集）纳入只读数据目录/DB，定义 AC 目标（双箔/多层 F_R、R_ac/R_dc）的独立模型/域/held-out 评估与 OOD 回退；v003 旧目标保持隔离。
4. **P1 — PLECS 不再盲目加时，先做可判定的求解设置/有界模型诊断**：在用户授权下对临时副本评估更轻求解设置（CScript/MaxStep/容差/TimeSpan）或先跑最小 LC/单开关周期基准测启动/步进开销，记录每次 solver 设置、耗时、fault、清理清单（含工作目录逐文件字节）；若仍不可完成，形成量化不可行结论并降级待办；绝不改注册表/首选项或杀用户进程。
5. **P1 — 热/损耗模块接入闭环与 L4 最低风险测量**：把 `thermal.py`/`loss_budget.py`（含显式 material+temperature+record_id 与所有 warnings）接入 BENCHMARK 类示例预算与温度反馈原型（先用 193/261 K/W 做 sanity），明确 L0/L1 非校准；按 `l4_validation_plan_v015` 在安全审查/用户授权后做最低能量单箔/双箔 DC/AC 四线测量，写入 `MeasurementResult` 使 DB L4>0 并做误差归因（硬件仍 NOT_RELEASED）。
6. **P1 — 文献复现/外部数据分类补齐与来源边界**：把 v016 新增 10 条 curated 纳入复现/分类（当前只 20/30）；对外部 17 条近似 R_dc 与 3 条 exact 的结果保持“非验证”标签；补齐 OA 逐行 license_note；不把任何 curated/外部值当设计规则。
7. **P2 — 清理口径与文档债务**：修 F-04/F-05/F-06/F-07/F-08/F-09/F-10/F-11/F-12（loss_budget 外推数、V01-20 旧字段、README PLECS/v003 行、PLECS 142,629 B 清单、new_data_summary 覆盖、docstring 归属、P3 符号、托管 CI 留痕）；为交付清单定 LF 规范并让 CI 校验真实清单；重新生成受影响报告/validation/manifest/audit。

---

## 7. 本次审计未复核项与证据边界

- **版本绑定**：全部结论绑定 `HEAD=aa5624a` 且审计起点干净工作树；审计期间并行 V0.1.7 的 3 个已跟踪文件修改（`docs/interfaces/module_contracts.md`、`scripts/run_plecs_llc_sim.py`、`src/planarmag/experiments/domain.py`）与约 26 个未跟踪 `*_v017*` 条目不属 `aa5624a`、不在 696 清单、未被本审查读取/运行或评价；其后续若提交为新修订，清单/测试数/报告/CI 状态需重新生成复核。当前工作树 693/696 不匹配完全由并行修改造成，3 个改动文件的 HEAD blob 已验证与清单一致。
- **未重跑**：本轮未运行完整 unittest / `run_ci_checks.py` / `validate_datasets.py` / 任何求解器 / 任何 artifact 生成脚本（v016 复现脚本、分析脚本等均未重跑）；1635/13 skip、67/1526、26/912/0/84、v003 指标、Maxwell/FEMM/Dowell/PLECS 数值与清理字节均来自保存日志/JSON/DB 的解析与独立算术/哈希/数据库复算，不重新执行 FEM 或脚本逻辑。因此 artifact 内部自洽性 VERIFIED，不覆盖脚本重新执行时是否会产出相同结果（unknown）。
- **原始文件不可核对**：清理清单的字节/文件数/哈希字段可复算，但被删 `.aedt/.aedtresults/.fem/.ans` 内容不可恢复；PLECS 142,629 B 工作目录无清单（unknown）；archive 外无新原始求解器文件残留。
- **托管 CI 状态 unknown**：无 `gh`，未认证 API 返回 403 rate limit，仓库无 run 52331504839 日志；CI run 成功无法独立确认。可确认的只是工作流矩阵、67/1526 离线口径、本地 `origin/main` push 记录。
- **未打开 Zotero/PDF/外部源**：curated 30 条、OA 48 片段、planar3d 114 条的页码/引文/PDF 哈希/上游值未独立回原文件或联网复核，沿用 provenance 标注；41 条 Steinmetz 参数物理正确性未复核（仅核模块/示例行为与数据字节未变）。
- **主观评分**：§4.2 的 0–10 分与 27–32% 等百分比均为审计者主观加权判断，不是测量值；任何硬件/制造/绝缘/热/安规/EMC 结论保持 **NOT_RELEASED**。

---

## 附录：核心证据指纹（本轮实测，SHA-256 前 16 位/完整见下）

| 证据 | 字节 | SHA-256（完整） |
|---|---:|---|
| `artifacts/DELIVERY_MANIFEST.json` | 142,733 | `930db0997758945284fb30454ce84b6569ee10ed8a2376d85ec1d94ba770f042` |
| `artifacts/V0_1_RUN_REPORT.md` | 67,929 | `dcad9fcc252403b82768a9819d7cc2bd99e292a894a15d332bbd1679f60521f2` |
| `artifacts/validation/V0_1_validation.json` | 76,752 | `2b821ec79d48955395954b07ecaae00ce88a8a446848075f3adf2792af152b3f` |
| `artifacts/validation/independent_audit.json` | 73,073 | `45381f421c67a31f90382ca8b7283345d0d7169b617eb6b0bdc2089f113a9e38` |
| `artifacts/test_log.txt` | 259,831 | `2f06df19730e75504925f84a5af130bdae9fc9c8a75d20908ea0734aeab1fd23` |
| `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` | 141,585 | `47c023e6beee02a0c73149e57fa05d6f4477ce953162576f5b6045771cbef99e` |
| `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json` | 121,323 | `45944431820d74f99cda8315db2eceb8fd5597762dd55c7b4206f99f6b83f18a` |
| `artifacts/validation/maxwell_via_validation_v016_summary.json` | 22,930 | `d276001b6df03cf923aed53e365b71226ae500ff4573f0556ca54ddb081c9ab8` |
| `artifacts/maxwell_via_anchor_plan_v016.json` | 108,907 | `425297ef5930d4c9d48b2784de4c2a62adc2b2be5b093e559bde1af2b28529e4` |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | 166,964 | `5f96c110b2a3b00524d8cca3babe3ee67bb08177ae7481bad29d37ae6f355838` |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | 102,378 | `2e1dddb3c381d4ac636d0440c43fb6a218ee2a6b4674214a812ffc0a83b0009f` |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | 87,727 | `a6820561ba81c6be0e486817b23bde4d996a2ecb1a7685e22d1e58896a541344` |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | 94,446 | `82bcdea88dbed66d86960ae7f5017230bba92f970b60b033bc34a1b7582876fb` |
| `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json` | 55,726 | `38de48e311ce572f9074b2657f2c919bd3bf936cea0168d60874ab08914db886` |
| `artifacts/plecs_live/llc_sim_run_long_v016.json` | 36,766 | `de2b661d6b07383eb3895e1ae2f9d42bc9bf9241811a59ccf40b8be18d0de800` |
| `artifacts/validation/dowell_vs_femm_multilayer_v016.json` | 98,107 | `2746ed3e49f6a0242a8b2a1fc48b51dd1dd0085ea5741bfde58180d3b49187f5` |
| `artifacts/validation/curated_benchmark_reproduction_v016.json` | 107,190 | `9f0fc6215211006808e40a9e14e58ee80f142b93f0db1a86e24643cc0078feaf` |
| `artifacts/validation/external_benchmark_usability_v016.json` | 187,751 | `14779b89e1a2e0ce7a16defbd2e035cfdbcbe7cc2c8328decd0fe88dce8c6950` |
| `datasets/literature/curated_benchmark_points_v016.jsonl` | 37,488 | `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5` |
| `artifacts/validation/datasets_validation_v013.json` | 130,764 | `e4bee93c1e7cfe8a7b72bc6687b2545396b910d6758bdb7bff0812402e2369c0` |
| `artifacts/validation/new_data_summary.json` | 335,465 | `d2635b399d4374166e0a05d5d1f489f958fc11996b0b56d473d1a959b4e87856` |
| `artifacts/validation/subagent_audit_v016.json` | 17,433 | `997f37363d42e41a4dbeed5a8b8789001a34948e68da0e71e4b05985116f491b` |
| `artifacts/analytical/thermal_examples_v016.json` | 33,309 | `7281cfb117f844d0d9d2c8e28af0941ea73e2ae5af32abb4470d51463045dfcd` |
| `artifacts/analytical/llc_fha_examples_v016.json` | 74,700 | `1831c0ecb65ae1520715e9427fc45af0e29504fed1554788f1315bb56aa21b8b` |
| `artifacts/analytical/loss_budget_examples_v016.json` | 83,419 | `bd2124280f3348659f55ce999eb6dc1af9fb0ac7356f2c6894288d0e105864de` |
| `artifacts/workflows/l4_measurement_intake_example_v016.json` | 14,611 | `d8bbc4eb70c11e1e29a9e1c4fbbdd898dfaaff7bdc86927ed078d10c0f4d94df` |
| `artifacts/plecs_live/waveform_analysis_contract_v016.json` | 32,103 | `e17c0964b7e61a6aac66f592e2aa1f12d29fe34df4c89a603a47893233e84e7b` |
| `databases/simulation_factory.sqlite` | 565,248 | `3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c` |

**最终判定**：在“Git/版本绑定、清单 HEAD 快照哈希、独立审计/V01/测试日志/离线口径解析、DB/v003 指标复算、V0.1.6 真实产物内部数值/状态/清理算术一致性”范围内 **VERIFIED**（aa5624a 快照 696/696）；在“托管 CI run 52331504839、PLECS 142,629 B 工作目录清理明细、文献/外部来源真伪、被删原始求解器文件内容、脚本重新执行结果”范围内 **UNVERIFIED**；v003 独立族检查与 PLECS 长尝试按产物记为 **FAILED**（如实）；所有硬件/制造/热/绝缘/EMC 结论保持 **NOT_RELEASED**。相对完整自动平面变压器设计平台，主观成熟度约 **27–32%**（证据/软件基础设施约 70–75%，物理/多物理闭环约 15–20%）。
