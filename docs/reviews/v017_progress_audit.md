# V0.1.7（b95b168）进度、真实性与成熟度独立审计

- 审计对象：`PlanarMag-Design-OS` 的 V0.1.7 提交 **`b95b1686615aa9e72e0c78b5c91129eb5298ccb5`**（`PM-DOS V0.1.7: fix Python 3.11 deterministic N=20 recomputation (math.fsum)`，提交时间 2026-12-29 11:24:11 +08:00）；其前序 V0.1.7 提交为 **`470507fb13bdbbc53829fc036fb6654b2f9bf002`**（`PM-DOS V0.1.7: KI-14 domain gate hardening, Maxwell 100Hz/1kHz quasi-DC anchor, FEMM 400k/gap/1MHz/100C, PLECS 0.2ms partial window, L0 thermal/LLC, 40 curated benchmarks`）。两提交之间的差异仅为 `b95b168` 的 11 个文件（`math.fsum` 确定性修复 + 重生成报告/测试日志/清单/审计记录，`+86/−86`）；`aa5624a..b95b168` 合计 97 个文件、`+98,302/−689` 行。
- 审计时间：2026-12-29 13:0x–13:5x（+08:00）。
- 审计方式：**只读独立复核**。未修改任何已有代码/数据/文档，未运行任何求解器（FEMM/Maxwell/PLECS/KiCad），未联网或调用外部 API，未重跑完整 unittest / `run_ci_checks.py` / `validate_datasets.py` / 任何生成脚本，未执行 `git commit/push`。临时只读解析脚本与输出仅放在仓库外 `D:\Temp\19863\opencode\v018_audit_tmp`（审计结束后清理）。SQLite 以 `mode=ro&immutable=1` 打开。
- 证据标签：**observation** = 本轮实际读到的文件/命令输出/算术复算；**inference** = 由观察推导；**unknown** = 本轮无法取得或未复核。
- 硬件/制造状态：**NOT_RELEASED**（未发现任何相反证据；所有阶段均为研究/证据级）。

> **版本绑定提示（observation，重要）**：审计开始时 `git status --porcelain` 为 **0 行**，工作树干净，`HEAD=b95b168`。审计期间并行会话在同一工作树推进 **V0.1.8**，工作树陆续出现未提交修改/未跟踪文件（最终观察到 7 个已跟踪文件被改：`src/planarmag/analytical/{llc,loss_budget,thermal,thermal_dynamic}.py`、`src/planarmag/experiments/{domain,l4_measurements}.py`、`src/planarmag/solvers/plecs/waveform_analysis.py`，以及约 30 余条 `*_v018*`/新模块/新测试未跟踪条目）。这些并行改动**不属于 `b95b168`**，本审计未评价、未依赖其内容；冻结清单复核按"当前工作树字节或 `git show b95b168:` 字节"取其一：最终时点 **758 个工作树文件直接匹配 + 7 个被并行修改文件以 `b95b168` blob 匹配 = 765/765**，`neither=0`（更早一次复核时为 762 + 3，亦为 765/765）。本报告全部结论绑定 `b95b168` 快照。

---

## 1. 结论摘要

**总体判断：V0.1.7 是一次"证据基础设施与诚实度继续加固、物理/多物理闭环基本原地踏步"的增量。** 实质新增为：KI-14 的离线联合特征门禁加固（仅拒绝退化 `staggered=1, n_rows≤1`，不重训模型，KI-14 仍 OPEN/HIGH）、5 个同族 `r3_staggered` 独立 held-out 观察点、Maxwell 3D 2via 的 100 Hz/1 kHz 低频 EddyCurrent 准直流锚点（`UNVERIFIED_LIVE`，非 DC Conduction/非认证 R_dc）、FEMM 2-D AC 的 400 kHz 网格/间隙/1 MHz 网格/100 °C 宽频四组孤立 coupon 加厚、PLECS 首次在真正有界 `TimeSpan=0.2 ms` 下返回 1001×53 局部启动窗口数据（`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，非稳态、位于栅极驱动与母线起坡之前）、以及 L0 瞬态热/LLC FHA 预算示例与 N=20 等温温度缩放。**模型、DB、发布状态、L4 实测、热/绝缘/EMC 验证均未改变；V0.1.7 没有产生新的物理闭环能力。** 相对"完整自动平面变压器设计平台"的主观成熟度约 **28–33%**（V0.1.6 为 27–32%，仅上调约 0–1 个百分点；见 §4）。

| 审计维度 | 结论 | 关键观察（除标注外均为 observation） |
|---|---|---|
| Git / 版本 | **VERIFIED** | `HEAD=b95b168…`，前序 `470507f…`；`pyproject.toml`=0.1.7、`src/planarmag/__init__.py`=0.1.7，`V0_1_validation.json.version_info.consistent=true`；审计起点工作树干净，审计中并行 V0.1.8 改动不计入本版本 |
| 交付清单 / 哈希自校验 | **VERIFIED（Windows 工作树快照）** | `artifacts/DELIVERY_MANIFEST.json`（2026-12-29T03:24:09Z）765 条；独立复核 **765/765** 匹配 `b95b168` 快照（758 工作树 + 7 `HEAD` blob），0 缺失 0 不匹配；`delivery_manifest_verification.json` 为 `checked=765, missing=[], mismatched=[], status=VERIFIED`。**但 194/765 条目是 CRLF 工作树字节，与 Git blob（LF 归一化）不同**（见 R-05） |
| 独立交付审计 | **VERIFIED** | `artifacts/validation/independent_audit.json`（03:24:11Z）：`overall_status=VERIFIED`，`required_item_count=6`，**6/6 VERIFIED**（`db_integrity`、`cross_split_duplicates`、`femm_l2_recompute`、`model_release_evaluation`、`delivery_manifest`、`kicad_drc_consistency`），`problem_count=0`；其中 765/765 清单检查同样受 R-05 口径影响 |
| 动态验收 / 已知问题 | **VERIFIED（19/0/1）** | `artifacts/validation/V0_1_validation.json`（03:24:08Z）：`target_id=PM-DOS-V0.1.7`，`overall_status=VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`，`hardware_release_status=NOT_RELEASED`；V01-01..20 = **VERIFIED 19 / FAILED 0 / UNVERIFIED 1（V01-20）**；KI-01、KI-04 CLOSED；**KI-02（MEDIUM）、KI-03（MEDIUM）、KI-05（INFO）、KI-14（HIGH）OPEN** |
| 自动测试 | **VERIFIED（保存日志）** | `artifacts/test_log.txt`：`Ran 2027 tests in 69.955s` / `OK (skipped=17)`；逐行统计 17 个 skipped **全部为 opt-in 真实 FEMM 测试**（`PMDOS_RUN_FEMM_*`/`PMDOS_RUN_N20_*`/`PMDOS_FEMM_RUN_REFINED` 门控），无失败/错误行；本轮未重跑测试套件 |
| 离线 CI 子集 | **配置/本地口径 VERIFIED；托管运行 UNVERIFIED** | `.github/workflows/ci.yml`：`ubuntu-latest` × Python `3.11`/`3.13`，仅执行 `python -B scripts/run_ci_checks.py`；`scripts/run_ci_checks.py` 的 `OFFLINE_TESTS` 静态解析为 **81 个模块、无重复**。`1883 tests` 与 `81 模块` 见 AGENTS/README/status_matrix；**1883 未独立复算/重跑**（保存的验证 JSON 中 81 模块分项合计 1879 + `unknown` 桶 5 条 docstring 测试 = 1884，差异来自分桶口径）；仓库无 GitHub Actions run 日志/run-id，托管 CI 是否通过 **unknown** |
| 数据库 / v003 | **VERIFIED（窄域 DC 2D 研究代理；V0.1.7 未写库/未重训）** | 只读 SQLite：`integrity_check=ok`；**82 samples / 82 runs**（`L1_DOWELL` 24 + `L2_FEMM_2D` 58；FIT 28 / VAL 4 / TEST 4 / VERIFY 5 / VERIFY2 5 / LAYOUT_SCAN 12）；**L3=0、L4=0**；v001/v002 `CANDIDATE`、v003 `RELEASED_RESEARCH`（TEST n=4 R²=0.998564 / MAPE 0.2276% / max rel 0.3660%；VERIFY2 n=5 R²=0.989194 / MAPE 0.5954% / max rel 1.0931%；TEST/VERIFY2/VERIFY 域覆盖 1.0）；`L4=0` |
| KI-14 门禁加固 + H1–H5 | **离线门禁加固 VERIFIED；KI-14 仍 OPEN/HIGH；H1–H5 仅观察** | `domain_gate_hardening_v017.json`：规则仅拒 `pattern=staggered` 且 `n_rows≤1` 且该联合组合未在训练/验证出现；P1/P2 由域内→`OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`（would_be_used=False），P3 2×4 rect 仍域内；硬预测数值未变（P1 1.263540 / P2 1.644483 / P3 1.566131）；TEST、VERIFY2 域覆盖复算保持 1.0/1.0；v003/官方评估/DB/v016 artifact 哈希前后一致、未重训。`additional_heldout_check_v017.json`：H1–H5 5/5 真实 FEMM DC PASSED（KCL 2.33e-15…5.55e-14），全在域内，相对误差 **0.1439% / 0.1644% / 0.9670% / 0.4046% / 0.1310%**，R²=0.995051，MAPE=0.3622%，max rel=0.9670%；同属 `r3_staggered`、仅观察、单默认网格、未入 DB/非官方 VERIFY2 |
| Maxwell 3D 2via 低频锚点 | **UNVERIFIED_LIVE（准直流；非认证 R_dc）** | `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json`：`100hz_coarse` SOLVED，R_ac=**2.386988992 mΩ**，SolidLoss=0.001193494496 W，179,096 单元 / 31,085 铜 tets，2 passes，能量误差 0.0282% / Δ0.1007%，182.5 s；`1khz_coarse_optional` SOLVED，R_ac=**2.386992622 mΩ**（+0.000152% vs 100 Hz），133.35 s；总 wall 318.75 s ≤ 700 s；100 Hz 相对 naive −4.932%、相对 ladder 1-D −1.278%，低于 v014 100 kHz coarse 约 1.214%；状态 `UNVERIFIED_LIVE` / `QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR_NOT_DC_CONDUCTION`，`is_certified_rdc=false`，非 DC Conduction；独立校验器 `ARTIFACT_CONSISTENT` 94/94；82 文件 / 536,484,779 B 清理、无 AEDT 残留、旧 summary 未改。限制：单粗网格、无低频网格收敛、无端子电流/功率平衡、无场导出、简化 2via coupon |
| V0.1.6 2via 记录级审计 | **VERIFIED_SCOPE_OK** | `artifacts/validation/maxwell_via_v016_audit.json`：46 PASS / 0 CONCERN / 0 FAIL；3 个必需 case 的 R_ac/SolidLoss/网格/能量/频率趋势与摘要一致；首轮 partial 保留；清理对账 123 文件/1,178,122,327 B vs 实际物理删除 129 文件/1,178,152,129 B，差 6 文件/29,802 B 即首轮失败 construct（`campaign_vs_actual_delta.explained_by_failed_construct=true`）；仅简化 coupon 记录级审计 |
| FEMM 2-D AC v017 四项 | **VERIFIED_LIVE_AC（各 2-D 研究 coupon 自身范围）** | ① 4 层 400 kHz 3 档铜网格+空气网格 `8/8`：最细两档总 F_R 变化 block **−0.233%** / interleaved **−0.232%**，逐层最大 0.241%；空气网格最大 0.0431%；0.020 mm 重现 v015；最细 F_R block 11.1617 / interleaved 4.0069；16 文件/145,614,641 B。② 4 层间隙扫描 100 kHz `8/8`（0.1/0.2/0.5/0.8 mm × block/interleaved）：block 5.2639→3.8749（**−26.39%**）、interleaved 1.9417→1.6673（**−14.13%**）；Dowell 无 gap 参数且 FEMM 全档低于 Dowell；0.2 mm 复现 v015/v016；16 文件/93,090,651 B；一次未产物中止尝试无字节清单。③ 1 MHz 3 档网格 `12/12`：最细两档 0.0359%/0.1800%/0.0077%；空气 ≤0.0385%；6/6 v016 重叠完全复现；最细 R_ac/R_dc 1.5197 / 1.5005 / **5.8652**（报告/README 写 5.8656，见 R-08）；24 文件/72,815,015 B。④ 100 °C 宽频 `16/16`（25 kHz–1 MHz，14 主 + 2 网格噪声）：R_ac/R_dc 1.0152–5.1761，12/12 对严格单调；6/6 v016 重叠完全复现；网格噪声 0.343%/0.223%；32 文件/35,863,389 B |
| PLECS 0.2 ms 局部窗口 | **UNVERIFIED（真实返回但非稳态、物理未验证）** | `artifacts/plecs_live/llc_sim_{run_local,local_summary}_v017.json` + CSV 139,849 B：唯一一次对改名临时副本调用，实际发送 `SolverOpts.TimeSpan=0.0002 s`（`solver_opts_timespan_field_sent=true`，模型头 0.475 s）；load 0.450 s / simulate **15.895 s**（无 fault）/ close 0.492 s；返回 **1001 时点（0–0.2 ms）× 53 列**；状态 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM` / `PARTIAL_WINDOW_SIMULATION_UNVERIFIED`，`verification_status=UNVERIFIED`，`physical_verification=UNVERIFIED`，`hardware_release=NOT_RELEASED`；5 项 validation flags 全 false；源模型 SHA-256 `8b416f4b…` 未变；临时文件 420,221 B（JSON 清单 2 文件）+ 160,072 B（工作目录 13 文件，仅见研究文档）= **580,293 B**。CSV 复核：53 列 = **46 列恒 0 + 2 列恒 999（signal_34/38）+ 5 列一次跳变**；报告/README 的“46 列恒 0、5 列一次跳变”漏写 2 列恒 999（见 R-03）。只读诊断：0.2 ms 窗口早于栅极驱动使能（≈3.22 ms）与母线起坡（≈8.52 ms），不能验证 LLC 调压/SR/稳态 |
| LLC / 热 / N=20 解析模块 | **VERIFIED_SOFTWARE/L0；非求解器或实验证据** | `thermal_dynamic`（39 测试；2 个 curated 稳态 sanity：193 K/W→16/40 孔 12.0625/4.825 K/W、261 K/W→16.3125/6.525 K/W；4 个显式合成瞬态；无内置默认值/未编造热容）；`system_budget` + LLC FHA 联合示例（22 测试；5 情景：1 域内 + 1 显式外推 + 3 拒绝；主例总损 **2.573965 W**、效率 **97.4506%**、T_w **95.114 °C**、T_core **99.949 °C**；外推例 20.891 W/54.69%；理想解析 + illustrative 假设，非 PLECS/实验）；N=20 等温缩放（18 测试；12 布局、20/60/100 °C；孔壁 0.2914–0.3608 → 0.3831–0.4742 W；总铜损 1.4330–1.6602 → 1.8835–2.1822 W；0.25 W 预算三档均 **0/12**；固定 S 的 N_min 24–29 → 27–34 → 31–38；与 v015 180 项对照一致；无新求解、T 为输入） |
| 文献 / 数据 / 审计 | **数据溯源/软件 VERIFIED；内容真伪与可复现性 UNVERIFIED** | curated v017 +10（**40 行/31 来源**，全部 `CURATED_NOT_REPRODUCED`；v017 含 8 个新来源、实测 7 / 仿真 3）；`curated_benchmark_reproduction_v017` 仅覆盖 **v016 10 行**：**1 `REPRODUCED_L0`**（Siemens 过孔桶 3.466942 mΩ，vs 3.47 mΩ −0.088%、vs 3.467 mΩ −0.0017%，0.1% 容差 PASS）+ 4 `UNIT_SANITY_ONLY` + 5 缺输入；FBW 外部趋势 `UNVERIFIED_EXTERNAL_REFERENCE`（858/858 行 × 2 文件，仅无量纲描述）；OA v017：8/8 查询、60 候选、**6 篇/48 条片段**（全部 `UNVERIFIED_SNIPPET_NOT_CURATED`，24 条带 license/caution warning；6 PDF 共 **21,008,589 B** 已哈希删除）；数据集校验 **29 文件/976 记录/0 failures/90 warnings**（74 duplicate_doi、13 absolute_path、3 unsupported_file_type） |
| 清理 | **VERIFIED（清单自洽；被删原文件不可恢复）** | V0.1.7 记录在案合计 **907,641,989 B ≈ 907.64 MB**，各分项文件数/字节数/哈希清单逐项复算一致（见 §3.11）；包含 OA PDF 21,008,589 B；**不包含**一次未产物的间隙扫描中止尝试（临时目录已删但无字节清单，字节数 unknown）；PLECS 总计 580,293 B 中仅 420,221 B 在 JSON 清理清单、160,072 B 只列在研究文档代码块 |
| 生产级自动设计能力 | **NOT_RELEASED / 主干仍缺失** | 无完整变压器/磁芯/绕组/热 Maxwell 模型，无真实 DC Conduction/端子功率平衡；PLECS 完整 0.475 s 窗口仍超时、仅预驱动启动片段；L4=0；无热网络标定/自热/绝缘/局放/EMC/机械验证；v003 未重训且仍为 `RELEASED_RESEARCH`；AC/耦合/L3 数据未入 DB/代理/优化闭环；无制造放行 |

---

## 2. 审计范围与方法

- 读取并交叉核对：`AGENTS.md`、`README.md`、`docs/architecture/status_matrix.md`、`docs/reviews/v016_progress_audit.md`、`docs/reviews/analytical_modules_audit_v017.md`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/validation/{V0_1_validation.json,independent_audit.json,delivery_manifest_verification.json,subagent_audit_v017.json,datasets_validation_v013.json,curated_benchmark_reproduction_v017.json,fbw_external_trends_v017.json,maxwell_via_v016_audit.json}`、`artifacts/DELIVERY_MANIFEST.json`、`artifacts/test_log.txt`、`.github/workflows/ci.yml`、`scripts/run_ci_checks.py`、`scripts/build_report.py`（清单相关片段）、`scripts/audit_delivery.py`（哈希函数片段）、V0.1.7 全部核心 artifact：`artifacts/models/via-coupon-kgeom-dc/{domain_gate_hardening,additional_heldout_check}_v017.json`、`artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json`、`artifacts/data_factory/femm_ac_probe/{multilayer_mesh_400k,multilayer_gap_sweep,foil_1mhz_mesh,freq_sweep_100c}_v017.json`、`artifacts/plecs_live/{llc_sim_run_local,llc_sim_local_summary}_v017.json` 与 CSV、`artifacts/analytical/{thermal_dynamic,llc_fha_budget}_examples_v017.json`、`artifacts/benchmark-001/n20_coupled_temperature_v017.json`、`datasets/literature/{curated_benchmark_points,oa_benchmark_extracts}_v017.jsonl` 与 `oa_benchmark_manifest_v017.json`、`docs/research/plecs_llc_local_attempt_v017.md`、`docs/research/plecs_runtime_diagnosis_v017.md`（关键结论段）。
- 独立重算（Python 只读解析 + `git` + 只读 SQLite）：HEAD/提交差异/工作树状态；765 条清单逐条 SHA-256/字节（工作树 + `b95b168` blob）与 CRLF 差异、Git blob 对比；测试日志 Ran/OK/skip 逐条归属；`OFFLINE_TESTS` 静态模块数与保存日志的模块分项；DB 表计数/分层/split/模型状态；v003 指标（以验证 JSON 复算值 + DB metrics 对照）；KI-14 门禁前后/P1–P3/覆盖/完整性字段；H1–H5 逐点误差、KCL、清理；Maxwell 低频两 case 数值/参照/清理/独立校验；v016 审计清理对账字段；FEMM 四文件 summary/checks/重叠复现/清理字节；PLECS 清理、CSV 列统计（独立解析 1001×54 列）；LLC/热/N20 汇总；curated 行数/来源去重/状态、OA 片段与 PDF 字节、数据集警告；清理总额逐项相加。
- 本轮**未重跑**任何测试/生成脚本/求解器/网络请求；所有结论来自保存产物的读取、算术复算、Git 对象与文件哈希，以及只读 CSV/JSON 统计。不覆盖脚本重新执行时是否产生相同结果（unknown）。

---

## 3. 实测核实结果

### 3.1 Git、版本与提交（observation）

- `git rev-parse HEAD` = `b95b1686615aa9e72e0c78b5c91129eb5298ccb5`；`git log --oneline -5`：`b95b168`、`470507f`、`aa5624a`（V0.1.6）、`0bcb794`（V0.1.5 Linux CI 修复）、`97cad74`（V0.1.5）。
- `pyproject.toml`：`version = "0.1.7"`；`src/planarmag/__init__.py`：`__version__ = "0.1.7"`；与 `V0_1_validation.json.version_info` 一致。
- `b95b168` 相对 `470507f` 仅改 11 个文件：`scripts/assess_n20_coupled_temperature_v017.py`（`math.fsum` 确定性）、`artifacts/{V0_1_RUN_REPORT.md,test_log.txt,DELIVERY_MANIFEST.json}`、`artifacts/validation/{V0_1_validation.json,V0_1_validation.md,delivery_manifest_verification.json,independent_audit.json,new_data_summary.json,new_data_summary.md,subagent_audit_v017.json}`。
- 审计起点工作树干净；审计期间出现并行 V0.1.8 未提交修改/新文件（最终 7 个 `M` + 34 个 `??`，41 行），不属 `b95b168`，本审计未采用。

### 3.2 交付清单、独立审计、V01/KI、子代理记录（observation）

- `artifacts/DELIVERY_MANIFEST.json`：`version=0.1.7`，`generated_at=2026-12-29T03:24:09+00:00`，`files` 为 dict，**765 条**。独立复核：在清单生成时点，762 个工作树未变文件 SHA-256/字节数与清单一致、3 个被并行修改文件的 `git show b95b168:` blob 一致；最终时点 758 工作树 + 7 `HEAD` blob = **765/765 匹配，0 缺失 0 不匹配**。`delivery_manifest_verification.json`：`checked=765, missing=[], mismatched=[], status=VERIFIED`。清单自身为 LF（0 CRLF，3833 个 `\n`，以换行结尾）。
- **跨平台口径（见 R-05）**：765 条中 204 条含 `\r\n` 字节（含 10 个 PNG 二进制）；按扩展名统计 CRLF 文本主要为 `.anc` 74、`.fec` 74、`.json` 24、`.md` 8、`.csv` 6、`.txt` 3、`.py` 3、`.kicad_pcb` 1、`.jsonl` 1。与 `b95b168` 的 Git blob 字节对比：**571/765 匹配，194/765 不匹配**（全部为 Git 将工作树 CRLF 归一化为 LF 的文本文件；如 `artifacts/test_log.txt` 清单 331,003 B vs blob 328,766 B，差 2237 B = CRLF 行数）。仓库无 `.gitattributes`，`git config core.autocrlf=true`。
- `independent_audit.json`（03:24:11Z）：`overall_status=VERIFIED`，`required_item_count=6`，`VERIFIED=6/FAILED=0/UNVERIFIED=0`，`problem_count=0`；`femm_l2_recompute` 复算 58/58 样本、116 个 `.fec/.anc` 哈希、最大 KCL 8.260e-14、最大目标差 0；`model_release_evaluation`：`v003` TEST/VERIFY2 覆盖率 1.0。
- `V0_1_validation.json`（03:24:08Z）：`V01-01..V01-19 VERIFIED`，`V01-20 UNVERIFIED`；`known_issues_open=['KI-02','KI-03','KI-05','KI-14']`。KI-02 实测：VERIFY2 5 点、TEST 4 点、共享族 `r3_staggered`、`small_sample_lt_10=true`、无物理重复；KI-03：仅 v002 被域门禁拒绝（VERIFY 覆盖 0.0、VERIFY2 0.2）且保持 CANDIDATE；KI-05：v003 固定 8 项原始参数、恒定特征 `inlet_over_width`、训练 32 样本；KI-14：`check_status=FAILED`，P1/P2 原始误差 +4.4402%/+4.7268%，P3 +0.0289%，门禁加固字段见 §3.5。
- `subagent_audit_v017.json`：`launched=20, returned=20, state=all_returned, followups=0`；为父会话记录的工作流机读台账，非第三方独立验证。

### 3.3 测试日志与离线 CI（observation + unknown）

- `artifacts/test_log.txt`：`Ran 2027 tests in 69.955s`，`OK (skipped=17)`；逐条解析得到 17 个 `... skipped` 全部为 opt-in FEMM 测试（`test_coupled_mesh_sensitivity`、4 个 `test_femm_ac_*_v017`、`test_femm_ac_1mhz_probe_v016`、`airbox`、`foil_scan`、`mesh_convergence`、`multilayer`、`mesh_v016`、`probe`、`temperature_v016`、`two_foil`、`two_foil_convergence_v016`、`test_femm_coupled`、`test_femm_mesh_refined`），无 FAIL/ERROR。
- `.github/workflows/ci.yml` 为 Python 3.11/3.13 matrix，仅跑 `scripts/run_ci_checks.py`。静态 AST 解析 `OFFLINE_TESTS`：**81 个模块、无重复**；官方列出的 4 个需 `[ml]` 模块不在其中（`test_ood_family_check`、`test_independent_family_check_v016`、`test_domain_joint_support_v017`、`test_additional_heldout_check_v017`），另有 `test_active_learning_policy`、`test_data_factory`、`test_domain_raw`、`test_factory_dedup`、`test_femm_integration`、`test_kicad_integration`、`test_literature`、`test_femm_coupled`、`test_femm_mesh_refined`、`test_sharing_budget`、`test_oa_benchmark_extraction_v018`（并行 v018 文件）等 15 个未列入。
- **“81 模块 / 1883 测试”**：81 模块已静态核实；1883 未能独立复算——保存的 `V0_1_validation.json` 中 81 模块分项合计为 **1879**（passed+failed+skipped+other），`unknown` 桶另有 5 条 passed（docstring 输出型测试），合并为 1884；`test_log` 逐行解析为 2020 条带状态行（另有 subtest/输出型行）。本轮未运行 `run_ci_checks.py`，**1883 的精确值 unknown**；仓库内无 GitHub Actions 运行日志或 run-id，托管 CI 结果 **unknown**。

### 3.4 数据库、v003 与已知问题（observation）

- 只读 `databases/simulation_factory.sqlite`：`integrity_check=ok`；表 `runs/samples/models/active_rounds`；82 samples / 82 runs，`runs.status` 全为 `PASSED`；分层仅 `L1_DOWELL 24 + L2_FEMM_2D 58`（**L3=0、L4=0**）；split：FIT 28、VAL 4、TEST 4、VERIFY 5、VERIFY2 5、LAYOUT_SCAN 12、UNASSIGNED 24。
- 模型：`v001 bootstrap_ridge_poly2 CANDIDATE`（TEST R²=-0.3458）、`v002 gpr CANDIDATE`（域覆盖 VERIFY 0.0/VERIFY2 0.2）、`v003 gpr RELEASED_RESEARCH`（TEST n=4 R²=0.998564/MAPE 0.2276%/max rel 0.3660%；VERIFY2 n=5 R²=0.989194/MAPE 0.5954%/max rel 1.0931%；VERIFY n=5 R²=0.995885/MAPE 0.4018%）。与 `V0_1_validation.json` 复算一致。
- v003 训练域：原始参数仅 `n_rows 1–3, n_cols 2–4, pitch_x 1.0–1.4, pitch_y 1.0–1.2` 可变，`d=0.3/plating=25/barrel=1.6/inlet=3.0/pad=4.0/copper=35/edge_margin=1.2/temp=20` 固定；`inlet_over_width=0.75` 恒定。DB 与模型在 V0.1.7 未变（`domain_gate_hardening_v017.json.database_integrity`：DB SHA-256 前后同为 `3a6a0cc4…`、大小 565,248 B 不变；`v003_files_unchanged=true`）。

### 3.5 KI-14 门禁加固与 H1–H5（observation；门禁语义限制为 inference）

- `domain_gate_hardening_v017.json`（2026-12-29T02:20:50Z，`VERIFIED_OFFLINE_GATE_HARDENING`）：
  - 规则 `joint_feature_support_degenerate_staggered_n_rows_le_1`：仅当 `pattern='staggered'`（或特征 `staggered>=0.5`）且 `n_rows<=1` 且 `(staggered=1, n_rows<=1)` 未在训练/验证联合出现时，`joint_feature_in_domain=False` → `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`、`would_be_used=False`；若元数据/训练行不可用则保守拒绝。
  - 前后对照：P1 `in_domain True→False`、`would_be_used True→False`（保留误差观测 +4.4402%）；P2 同理（+4.7268%）；P3 `2×4 rect` 保持 in-domain（0.0289%）；硬预测数值全部未变（1.263540 / 1.644483 / 1.566131）。
  - 覆盖：TEST 4/4（r3_staggered）与 VERIFY2 5/5（r3_staggered）记录与复算域覆盖均为 1.0，`coverage_preserved=true`；`v003_files_unchanged=true`、官方评估不变、v016 artifact 哈希不变（`38de48e3…`）、`model_retrained_or_refit=false`、`model_status_changed=false`。
  - 限制（JSON `limitations`）：非模型精度改进；仅覆盖此退化联合组合，**不是**对所有未观测联合组合的穷举证明；未做新求解/重训/DB 写入；VERIFY split 未在本文件复算（构造上同为 n_rows=3 不受影响）。
- `additional_heldout_check_v017.json`（02:26:37Z，`VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION` / `ALL_POINTS_IN_DOMAIN_WITHIN_TOLERANCE`，`observation_only=true`）：
  - 5 个新非退化 `r3_staggered` 设计：H1 3×2 p=1.1×1.1、H2 3×3 p=1.3×1.1、H3 3×4 p=1.1×1.0、H4 3×2 p=1.3×1.2、H5 3×3 p=1.4×1.18；均声明与 DB 全部 82 样本及 v015/v016 唯一。
  - 5/5 FEMM DC PASSED（`VERIFIED_LIVE_DC`），KCL 残差 H1 4.11e-14 / H2 2.46e-14 / H3 5.11e-15 / H4 5.55e-14 / H5 2.33e-15，输入电流残差 0；每点单默认网格（0.15 mm 块网格、12° 圆弧），无多档网格收敛。
  - K_pred vs K_femm：H1 1.320521 vs 1.322423（0.1439%）、H2 1.515637 vs 1.518133（0.1644%）、H3 1.572608 vs 1.587965（**0.9670%**）、H4 1.349842 vs 1.344403（0.4046%）、H5 1.528207 vs 1.526207（0.1310%）；全部 <2% 预注册容限且 <1σ；独立观察汇总 R²=0.995051、MAPE=0.3622%、max rel=0.9670%、域覆盖 1.0；仅观察，不修改官方 TEST/VERIFY2、模型或 DB；临时 raw 15 文件/2,184,632 B 已哈希清理。
  - 限制：5 点同属 `r3_staggered`，不提供新几何族、不关闭 KI-02 的同族限制、不关闭 KI-14；2.0% 容限为预注册工程口径。

### 3.6 Maxwell 3D 2via 低频锚点与 V0.1.6 记录级审计（observation）

- `via3d_lowfreq_summary.json`（2026-12-29T02:33:57Z）：
  - `100hz_coarse`：SOLVED、`postchecks_passed=true`、`elapsed_s=182.5`；R_ac=2.386988992 mΩ、SolidLoss=0.001193494496 W、179,096 单元、2 passes、能量误差 0.0282% / Δ0.1007%、几何签名与 v014 一致。
  - `1khz_coarse_optional`：SOLVED、`elapsed_s=133.35`；R_ac=2.386992622 mΩ、SolidLoss=0.001193496311 W（较 100 Hz +0.000152%）。
  - 参照：naive 1-D 2.510810 mΩ（−4.9315%）、ladder 1-D 2.417879 mΩ（−1.2776%）、v014 100 kHz coarse 2.416328 mΩ（低约 1.214%）；v016 100/400 kHz 均 ≥ 低频；`anchor_checks` 全部通过（required 的 100 Hz 求解、±5% 带、频率排序、预算 700 s 内）。
  - 状态：`UNVERIFIED_LIVE`、`verified_live=false`、`is_certified_rdc=false`、`status_qualifier=QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR_NOT_DC_CONDUCTION`；`postchecks_not_performed` 明列 5 项：真实 DC Conduction 认证 R_dc、100 Hz/1 kHz 多档网格收敛、端子电流/过孔分流/电压功率平衡、RMS-vs-peak 激励独立确认、细网格（0.15 mm）低频点。独立校验 `ARTIFACT_CONSISTENT`、94/94 checks、`status_consistent=true`。
  - 清理：82 文件/536,484,779 B（每 case 41 文件：268,242,286 + 268,242,493），`all_removed=true`、`no_residual_aedt_processes=true`、`old_summaries_unchanged=true`。
- `maxwell_via_v016_audit.json`：`verdict=VERIFIED_SCOPE_OK`、46 PASS / 0 CONCERN / 0 FAIL；`recomputed.cleanup`：partial 88/723,384,279 + reused_plus_new 123/1,178,122,327 + 续跑新增 41/454,767,850；actual_first_plus_resume_deletions=129/1,178,152,129；`campaign_vs_actual_delta`=6/29,802，`explained_by_failed_construct=true`。`residual_limitations` 重申仅简化 2via coupon、无 pad/anti-pad/core/thermal/full winding、无端子功率平衡、100 kHz 网格比较为 v014 coarse vs v016 fine（非同一 run 复现）、可选 `100k_coarse_repro` 仍未做。

### 3.7 FEMM 2-D AC V0.1.7 四项（observation）

| 研究（文件） | 求解/检查 | 关键数值（复算/读取） | 清理 |
|---|---|---|---|
| 4 层 400 kHz 3 档铜网格+空气网格 `multilayer_mesh_400k_v017.json` | 8/8 SOLVED；max current residual 0、block current 6.05e-10、power identity 3.07e-9；节点/单元逐档严格增 | 最细两档 F_R：block 11.18767→11.16169（−0.2327%）、interleaved 4.01625→4.00694（−0.2323%）；逐层最大 0.2414%（L3 interleaved）；空气网格 0.25→0.50 mm：block −0.0431%、interleaved −0.0263%（逐层最大 0.0502%/0.0340%）；0.020 mm 档与 v015 2 点完全一致（diff 0.0、节点单元相等）；Dowell 400 kHz 14.5015，FEMM 全档更低；拓扑降幅 64.10% vs Dowell 67.01% | 16 文件 / 145,614,641 B，16 SHA-256，`all_deleted=true` |
| 4 层间隙扫描 `multilayer_gap_sweep_v017.json` | 8/8 SOLVED（100 kHz；gap 0.1/0.2/0.5 必需 + 0.8 可选）；checks 通过（power identity 2.12e-9） | block F_R 5.26390→3.87485（**−26.388%**）、interleaved 1.94169→1.66732（**−14.130%**），均随 gap 单调不增；interleaved 降幅 63.11%→56.97%（−6.14 pp）；gap 0.2 mm 复现 v015 与 v016（diff 0.0）；Dowell 无 gap 参数（block 7.1008 / interleaved 2.3553），FEMM 各档均更低；固定铜 0.02 mm/空气 0.25 mm；节点 74,079–78,297 | 16 文件 / 93,090,651 B；另一次未产物中止尝试临时目录已删但**无字节清单、未计入** |
| 1 MHz 单箔 3 档网格 `foil_1mhz_mesh_v017.json` | 12/12 SOLVED（10 必需 + 2 空气支撑）；KCL/功率/复 V-I 检查通过 | 最细两档 |ΔR_ac|：a_3.6×0.07 0.0359%、c_li2.56×0.08 0.1800%、b_10×0.5 0.0077%（均 ≤1%）；空气网格最大 0.0385%；6/6 v016 重叠完全复现（diff 0.0、网格计数一致）；3 档/4 档最细值 R_ac/R_dc = 1.519671 / 1.500524 / **5.865152**（b 最细 0.006 mm；0.008 mm 为 5.865603，见 R-08） | 24 文件 / 72,815,015 B |
| 100 °C 宽频扫描 `freq_sweep_100c_v017.json` | 16/16 SOLVED（14 主 + 2 网格噪声）；checks 通过 | 2 截面（10×0.5、5×0.1 mm）× 7 频点（25/50/100/200/400/800/1000 kHz），100 °C 等温 ρ=2.2660256e-8 Ω·m；R_ac/R_dc 1.01516–5.17609；R_ac 与 R_ac/R_dc 各 12/12 相邻频点严格单调升；25→1000 kHz 比值增长厚箔 ×4.0004（+3.00045）、薄箔 ×1.6234（+0.62342）；v016 100 °C 4 主点 + 2 网格噪声共 6 点完全复现（diff 0.0）；400 kHz 0.02→0.015 mm 网格噪声 0.343%（10×0.5）/0.223%（5×0.1） | 32 文件 / 35,863,389 B |

四项 `status=VERIFIED_LIVE_AC`（1 MHz 项 `VERIFIED_LIVE_AC_1MHZ_MESH`），`errors=[]`；局限性均在 JSON 明示：孤立 2-D 挤出、无磁芯/过孔/端接/3-D/自热，温度仅均匀等温线性 ρ(T)，Dowell 偏差物理解释未场验证；**均未入 DB/代理/优化**。

### 3.8 PLECS 0.2 ms 局部窗口与运行诊断（observation；机制解释为 inference）

- `llc_sim_local_summary_v017.json`：`status=UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，`verification_status=UNVERIFIED`，`window_classification=PARTIAL_WINDOW_SIMULATION_UNVERIFIED`，`partial_window=true`，`physical_verification=UNVERIFIED`，`hardware_release=NOT_RELEASED`；`validation_flags` 五项（收敛/稳态/能量平衡/精度/启动瞬态完整性）全 false。
- 运行：`plecs.load` 0.450 s（result 0）、`plecs.simulate` **15.895 s**（无 fault、`result_received=true`）、`plecs.close` 0.492 s；`SolverOpts.TimeSpan=0.0002 s` 字段实际发送（`source=cli_override`），模型头 `TimeSpan=0.475 s`、`Solver=radau`、`MaxStep=2.0e-7`；`covers_full_model_header_window=false`。
- 返回数据：`time_count=1001`（0–0.0002 s，步长 2.0e-7 s，单调非降），`signal_count=53`（Plain 载荷无名称，位置标签 `signal_1..signal_53`）。独立解析 CSV（`llc16k_waveforms_local_v017.csv`，54 列 = time + 53，1001 行，139,849 B）：**46 列恒 0；2 列恒 999（signal_34、signal_38）；5 列首样本一次跳变**（signal_17 1.55→2.07363868；signal_19 0→12.1091825；signal_40 0→323.0；signal_43 999.0→0.0；signal_45 0→1.0）；无周期纹波。`statistics.signals_total=53`。
- 清理：`run_local.execution.cleanup` 清单 2 文件 420,221 B（改名副本 100,912 B `75dd7dc6…` + 原始 RPC 返回 319,309 B `090180d9…`，`deleted=true`、`kept=false`）；工作目录另 13 文件 160,072 B 仅在 `docs/research/plecs_llc_local_attempt_v017.md` 代码块逐文件列出并求和一致；总计 580,293 B。源模型 SHA-256 `8b416f4b…` 前后一致。
- 诊断（`docs/research/plecs_runtime_diagnosis_v017.md`，只读，未新仿真）：V0.1.5 的 45 s 尝试未发送 `TimeSpan`（实际仍求解 0.475 s，仅输出截到 5 ms）；最可疑瓶颈为 `Startup_SR` CScript 固定离散 `Ts=5e-9 s`（0.475 s ≈ 9,500 万 tick，inference）叠加 radau/MaxStep 2e-7；**`Pdel≈3.222857e-3 s` 之前门极驱动被禁止、`Bus_Td≈8.522857e-3 s` 之前母线斜坡为 0、约 0.10836 s 才到终值**，因此 0.2 ms 窗口处于"无驱动、母线未起坡"的初始段，不能验证 LLC 调压/SR/稳态；0.2 ms/15.895 s 线性外推 0.475 s ≈ 10.5 h 仅为粗略估计（inference，未经分段验证）。

### 3.9 LLC FHA / 瞬态热 / N=20 等温缩放（observation）

- `thermal_dynamic_examples_v017.json`：curated 稳态组合 2 例（Fineline 193 K/W → 16/40 孔 12.0625/4.825 K/W；TI 261 K/W → 16.3125/6.525 K/W，匹配记录 16.3/6.525）；4 个显式合成一阶瞬态例（τ 等）；`material_or_geometry_defaults_built_into_module=0`、`curated_heat_capacities_fabricated=0`、`transient_results_presented_as_measured_or_fea=0`、`l4_measurements_calibrated=0`；限制为单节点线性恒物性集总模型，无空间梯度/非线性/自热反馈，非热签核。
- `llc_fha_budget_examples_v017.json`：`model_level=L0_IDEAL_FHA_PLUS_L0_L1_LOSS_BUDGET_PLUS_L0_1D_THERMAL_ILLUSTRATIVE`，`RESEARCH_ONLY_NOT_RELEASED`；5 情景 outcomes：域内 1、显式外推 1、拒绝 3（400 kHz 超 PC95 声明频段、90 °C 无离散温度、0.5 Ω 落入容性区）；主例：Vo=11.8409 V、I_r=4.80409 A、铜箔 0.280453 + 磁芯 2.277388 + 过孔 0.011660 + 铜条 0.004464 = **2.573965 W**、效率 97.4506%、T_winding 95.114 °C、T_core 99.949 °C；`plecs_or_solver_results_used=false`；限制明确：理想正弦 FHA、未表示中心抽头半绕组、PC95 厂商拟合与同文档表可差约 −16%、无磁芯形状因子、效率为事后算术、非热反馈。
- `n20_coupled_temperature_v017.json`：`VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE`，`new_solver_runs=0`；对全部 12 布局 20 °C 结果按 ρ(T)/ρ20（1.0 / 1.1572 / 1.3144）线性后处理：孔壁 0.2914–0.3608 → 0.3372–0.4175 → 0.3831–0.4742 W；总铜损 1.4330–1.6602 → 1.6582–1.9212 → 1.8835–2.1822 W；0.25 W 预算 0/12（三档）；固定 S 的 N_min 24–29 → 27–34 → 31–38；与 v015 源 180 项对照 `all_consistent=true`、max diff 0.0；`temperature_is_input_not_prediction=true`。

### 3.10 文献、复现、OA/FBW 与数据集校验（observation；内容真伪 unknown）

- curated：v014–v017 各 10 行，合计 **40 行**；按 DOI/标题、source_url、attachment_key、title 去重均为 **31 个来源**；`status` 全为 `CURATED_NOT_REPRODUCED`。v017 10 行来自 8 个新来源（5 DOI + 3 无 DOI），`source_kind`：PAPER_EXPERIMENT 5、PAPER_SIMULATION 3、ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT 1、MANUFACTURER_DESIGN_REPORT_MEASUREMENT 1（实测 7/仿真 3）。
- `curated_benchmark_reproduction_v017.json`（02:25:32Z）：`inputs.datasets` 仅 `curated_benchmark_points_v016.jsonl`（10 行，SHA-256 `94422d19…`）；`summary.total_cases=10`：`REPRODUCED_L0=1`、`UNIT_SANITY_ONLY=4`、`NOT_REPRODUCIBLE_MISSING_INPUTS=5`；分类 `IMMEDIATE_L0=1 / NEEDS_FEMM=1 / NEEDS_MAXWELL_3D=5 / NOT_REPRODUCIBLE_MISSING_INPUTS=3`。Siemens 例：`dc_resistance_mohm=3.4669423849`，vs 原文 3.47 mΩ `rel_diff_pct=-0.08812%`、vs 整理者 3.467 mΩ `-0.00166%`、容差 0.1% PASS。`solver_runs_performed=[]`。**v017 新增 10 行未纳入本复现记录**。
- `fbw_external_trends_v017.json`：`UNVERIFIED_EXTERNAL_REFERENCE`，仅对已收录 MIT 许可 FBW-open 的 ANSYS SolidLoss `.tab` 做无量纲/描述性重解析；缺几何/激励/维度，`pm_dos_validation` 非验证；限制明确 0.058% 量级差异无法与数值噪声区分。
- OA v017：`oa_benchmark_manifest_v017.json` `counts`：queries 8/8、候选 60、排除 12、下载尝试 6、选中 6 篇、片段 48、失败 0、warnings 24；6 篇论文 license：cc-by 3、cc-by-nc-nd 1、null 2；48 条片段 license 分布 {cc-by 24, cc-by-nc-nd 8, null 16}，全部 48 条有 `license_note`，24 条带 `warnings`/caution；全部 `interpretation_status=UNVERIFIED`（`UNVERIFIED_SNIPPET_NOT_CURATED`）；`cleanup.files` 6 条共 **21,008,589 B**（5,657,105 + 3,385,495 + 7,575,330 + 1,121,063 + 2,277,671 + 991,925），均 `deleted=true`、`verified_absent=true`，下载字节与 PDF 字节逐项一致。
- 数据集校验（`artifacts/validation/datasets_validation_v013.json`）：`status=VERIFIED, exit_code=0, file_count=29, records=976, failure_count=0, warning_count=90`；警告构成 `duplicate_doi 74`（其中 curated v017 5 条、OA extracts v017 6 条）、`absolute_path 13`（`datasets/external/mkf_winding_loss_reference_v013.json` 的 `provenance.source_comments`）、`unsupported_file_type 3`（`mkf_sources/TestWindingLosses.h`、FBW 两个 `.tab`）。

### 3.11 清理对账（observation）

| 分项 | 文件数 | 字节数 | 可复核来源 / 备注 |
|---|---:|---:|---|
| Maxwell 2via 低频（100 Hz + 1 kHz） | 82 | 536,484,779 | 两 case 各 41 文件/268,242,286 + 268,242,493；`all_removed=true`、无残留进程 |
| FEMM 4 层 400 kHz 网格 | 16 | 145,614,641 | JSON `raw_cleanup.files` 逐项求和一致，16 个 64 位 SHA-256 |
| FEMM 4 层间隙扫描 | 16 | 93,090,651 | 同上；**另有 1 次未产物中止尝试目录已删、无字节清单（unknown，未计入）** |
| FEMM 1 MHz 3 档网格 | 24 | 72,815,015 | 同上 |
| FEMM 100 °C 宽频 | 32 | 35,863,389 | 同上 |
| v003 追加 held-out | 15 | 2,184,632 | `.fec/.anc/.json` 逐项哈希；目录删除确认 |
| PLECS 局部窗口 | 2 (+13) | 580,293 | JSON 清单 2 文件 420,221 B + 研究文档工作目录 13 文件 160,072 B（人工求和一致） |
| OA v017 PDF | 6 | 21,008,589 | manifest `cleanup.files` 6 项，均 `verified_absent=true` |
| **合计** | — | **907,641,989** | 与 RUN_REPORT/README/AGENTS 的 907,641,989 B 完全一致；其中 OA PDF 21,008,589 B，其余 886,633,400 B |

复算：536,484,779 + 145,614,641 + 93,090,651 + 72,815,015 + 35,863,389 + 2,184,632 + 580,293 + 21,008,589 = **907,641,989 B**。所有被删原始求解器文件不可恢复，仅哈希/大小清单；本轮未发现 `artifacts/archive` 之外的原始 `.aedt/.fem/.ans/.pdf` 残留（按清单提交内容判断）。

---

## 4. 成熟度评估（主观判断，非测量值）

### 4.1 主观百分比与依据

- **相对"完整自动平面变压器设计平台"：约 28–33%**（V0.1.6 审计为 27–32%；本轮仅上调约 **0–1 个百分点**，若只看物理闭环增量则基本持平）。
- 分解：**证据/软件基础设施约 72–77%**（V0.1.6 为 70–75%）；**物理/多物理设计与闭环约 15–20%**（V0.1.6 为 15–20%，持平）。
- 依据（全部对应 §3）：
  - 证据侧加分：门禁边界规则与前后对照、H1–H5 独立观察、Maxwell 低频准直流锚点与 94/94 记录校验、v016 2via 记录级审计、FEMM 四组可复现 coupon（多组精确复现 0.0 差）、PLECS 首次真实返回有界局部数据并完成只读诊断、文献基准累计 40 条、v016 10 条复现分类（1 L0）、OA 逐行许可/caution、数据集 29/976/0/90、清理逐项可对账。诚实度与可审计性继续是本项目最强项。
  - 物理/闭环侧几乎无变化：DB 仍是 82 条 L1/L2（L3=0、L4=0），v003 未重训、仍是固定几何/20 °C 的 DC 2D 旧固定 0 V 目标代理；没有新的几何族 held-out；Maxwell 仍是简化 2via coupon 且低频为 EddyCurrent 准直流；FEMM AC 仍是孤立 2-D coupon 且未入 DB/代理/优化；PLECS 仅 0.2 ms 预驱动启动片段；热/绝缘/EMC 无物理验证；解析新增均为 L0/illustrative；无端到端设计→多物理验证→放行闭环（且硬件永为 `NOT_RELEASED`）。

### 4.2 V0.1.7 改变了什么（相对 V0.1.6）

1. **KI-14 门禁加固（离线、不重训）**：新增联合特征支持检查，拒绝未观测的 `(staggered=1, n_rows≤1)` 退化组合并回退真实仿真；P1/P2 由域内改为拒绝、P3 保持域内；TEST/VERIFY2 覆盖保持 1.0；模型/DB/官方评估/v016 artifact 未变。**只减少了不可靠预测，不提升模型精度，KI-14 仍 OPEN。**
2. **5 个独立 held-out 真实 FEMM 观察点（H1–H5）**：5/5 通过、全部域内、误差 ≤0.967%、R²=0.9951；仅观察、同族、单网格、未入 DB/官方评估。
3. **Maxwell 3D 2via 低频锚点**：100 Hz 与可选 1 kHz 真实 SOLVED，首次给出 100 Hz 准直流点（2.386989 mΩ，在 1-D 合理性带 ±5% 内、低于 100 kHz 约 1.21%）；但明确 `UNVERIFIED_LIVE`、非 DC Conduction/非认证 R_dc、无端子平衡/网格收敛。
4. **V0.1.6 2via 记录级独立审计与清理对账闭环**：46/46 PASS，129/1,178,152,129 B 与 123/1,178,122,327 B 差 6/29,802 B 解释为首轮失败 construct。
5. **FEMM 2-D AC 四组研究 coupon**：400 kHz 4 层 3 档网格+空气网格（−0.233%/−0.232%，逐层 0.241%）、4 层间隙扫描（block −26.39%/interleaved −14.13%，Dowell 无 gap 参数）、1 MHz 3 档网格（0.036%/0.180%/0.0077%，6/6 复现 v016）、100 °C 25 kHz–1 MHz 单调宽频（1.0152–5.1761）。均为孤立 2-D 研究数据，未入代理。
6. **PLECS 首次真实返回数据**：真正发送 `SolverOpts.TimeSpan=0.2 ms` 后 15.895 s 返回 1001×53；但为栅极驱动/母线起坡之前的启动片段，无稳态/收敛/能量/信号映射；状态 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`。只读运行诊断定位了旧 45 s 尝试未设 TimeSpan 及可能的 CScript/MaxStep 瓶颈。
7. **L0 解析/工程模块与等温后处理**：`thermal_dynamic`（一阶瞬态+过孔阵列）、`system_budget` + LLC FHA 联合示例（2.574 W / 97.45%，illustrative）、N=20 耦合模型 20/60/100 °C 等温线性缩放（0/12 过 0.25 W；N_min 24–29→27–34→31–38）；均非求解器/实验证据。
8. **文献/数据/审计**：curated +10（40/31 来源，全未复现）；v016 10 条 L0 复现分类（1 REPRODUCED_L0 + 4 sanity + 5 缺输入）；FBW 外部趋势（仅无量纲）；OA v017 6 篇/48 片段带逐行许可/caution 并清理 6 PDF；数据集 29/976/0/90；V0.1.6 进度审计与解析模块审计（P2/P3 待修项记录）。
9. **集成**：2027 测试/17 skip；离线 CI 子集 81 模块（1883 测试数未独立复算）；清单 765；独立审计 6/6；V01 19/0/1；清理 907,641,989 B；`b95b168` 修复 N=20 温度后处理在 Python 3.11 的确定性（`math.fsum`）。

### 4.3 仍缺 / UNVERIFIED / FAILED（按主题）

| 主题 | 状态 | 说明 |
|---|---|---|
| KI-14 / v003 通用域门禁 | **OPEN/HIGH（模型未重训）** | 规则仅覆盖退化 staggered 联合特征；其它未观测联合组合是否还有域内大偏差仍 **unknown**；v003 仍 `RELEASED_RESEARCH`；H1–H5 仅同族观察、非官方 VERIFY2，不关 KI-14/KI-02 |
| Maxwell 3D | **简化 coupon 记录级 VERIFIED；低频锚点 UNVERIFIED_LIVE** | 无真实 DC Conduction/认证 R_dc；无低频多档网格；无端子电流/功率平衡/场导出；无 pad/反焊盘/磁芯/热/完整绕组；100k_coarse 复现仍跳过；V0.1.5 campaign `FAILED` 历史保留；外部/文献结果未做变压器级验证 |
| FEMM 2-D AC | **各 coupon VERIFIED_LIVE_AC；非生产模型** | 孤立 2-D、无磁芯/过孔/端接/3-D/自热；温度仅均匀等温线性 ρ；4 层低于 Dowell 的开放边界解释为推断；逐层终端-损耗诊断（约 2.9/2.7）非门禁；未入 DB/代理/优化 |
| PLECS 整机 | **UNVERIFIED / 局部窗口非稳态** | 完整 0.475 s 窗口仍未验证（V0.1.5/1.6 超时 FAILED 保留）；0.2 ms 窗口无驱动无母线起坡；53 列无信号名、2 列恒 999；无收敛/能量/精度/损耗/热/应力结果；不得用于设计结论 |
| 热 / 绝缘 / EMC / 机械 | **未验证（L0 示例）** | 无一阶以上热网络、自热反馈、温升实验、绝缘/局放/爬电/EMC/机械验证；`thermal_dynamic` 与 LLC 示例为单节点/illustrative；N=20 温度缩放 T 为输入非预测；800 V+ 安规未做 |
| L4 实验 | **L4=0** | DB 无 L4 样本/无 measurements 表；`l4_measurements` 仅导入/校验模块（示例合成）；无任何实测校准或误差归因；`l4_validation_plan` 仅计划 |
| 代理模型 / 数据工厂 | **仅 L1/L2 DC 2D 研究代理** | 82 样本未变；无 AC/耦合/热/L3 数据入 DB，无对应代理训练、域门禁或 held-out 评估；耦合孔壁模型 12 布局未重训代理；v003 仅固定参数；无 XGBoost/NN/多保真度/多目标优化闭环 |
| 制造 / 放行 | **NOT_RELEASED** | KiCad 研究板 DRC 0/0 但无 Gerber/钻孔发布包；无制造规则库/完整叠层/器件；所有物理设计 `NOT_RELEASED` |

---

## 5. 残余口径债与风险清单

| 编号 | 严重度 | 类型 | 观察 / 风险 | 建议 |
|---|---|---|---|---|
| R-01 | **High（物理/模型风险）** | Observation + unknown | KI-14 仅以规则 `pattern=staggered && n_rows≤1` 拒绝未观测联合组合（`domain_gate_hardening_v017.json.rule/limitations`）；v003 未重训、DB 状态仍 `RELEASED_RESEARCH`；JSON 自述不是穷举联合覆盖证明。其它未观测联合组合（如其它 pattern/n_rows/固定参数内组合）是否还有域内大偏差 **unknown**。H1–H5 全部同族 `r3_staggered`、单默认网格、观察性，不关闭 KI-14/KI-02 | 采用通用联合支持（按训练观测的联合单元/最近邻/联合凸包）或重训 v004 并独立复验；同步评估是否把 v003 降级或加运行时通用门禁；新增至少一个非退化未见族/联合组合测试 |
| R-02 | **Medium–High（Maxwell 口径）** | Observation | 100 Hz/1 kHz `UNVERIFIED_LIVE` 是 EddyCurrent 准直流锚点，`is_certified_rdc=false`、非 DC Conduction；单粗网格（0.20 mm max、179,096 单元）、无低频网格收敛；无端子电流/KCL、电压/功率平衡、场导出；1 kHz−100 Hz 仅 +0.000152%（数值分辨率意义未证）；简化 2via coupon 无 pad/反焊盘/磁芯/热/完整绕组；v016 可选 `100k_coarse_repro` 仍跳过。报告称"低频 anchor"时须与 R_dc 严格区分（当前 JSON 标注正确） | 执行真实 DC Conduction + 低频细网格 + 端子平衡后处理与 RMS/peak 独立核验；预算允许补 100k coarse 同网格复现；再扩展 pad/磁芯/绕组；任何外推均保持 NOT_RELEASED |
| R-03 | **High（PLECS 解读风险）** | Observation + inference | 0.2 ms 局部窗口位于 `Pdel≈3.22 ms` 门极使能前、`Bus_Td≈8.52 ms` 母线起坡前（`plecs_runtime_diagnosis_v017.md`），不能验证 LLC 行为；53 列无名、5 项 validation flags 全 false、无稳态/收敛/能量/精度。CSV 独立复核列构成 = 46 恒 0 + **2 恒 999（signal_34/38）** + 5 一次跳变；而 RUN_REPORT L264、README L56、status_matrix L55 仅写"46 列恒 0、5 列首样本一次跳变"，漏写 2 列 999（详细研究文档已提及）。原始 RPC 返回 319,309 B 已删除，仅保留 `.9g` 舍入 CSV | 在报告/README/status_matrix 补全 53 列构成；先做信号映射/输出探针与有名输出，再逐步扩大有界窗口；不将局部数据外推为损耗/热/应力 |
| R-04 | **Medium（清理口径）** | Observation + unknown | 907,641,989 B 逐项复算一致，但含 OA PDF 21,008,589 B（非求解器清理）；"FEMM 间隙扫描一次未产物的中止尝试"临时目录已删无字节清单、未计入（字节 **unknown**）。PLECS 580,293 B = JSON 清理清单 420,221 B（2 文件）+ 工作目录 160,072 B（13 文件逐项哈希只写在 `docs/research/plecs_llc_local_attempt_v017.md` 代码块，未写入 JSON cleanup）；v016 审计 F-05 的"工作目录字节未入 JSON 清单"模式在 v017 重现（金额降到 160 KB，但仍跨文档） | 在 JSON cleanup 中增加 `work_dir_manifest`（13 文件哈希/字节）或明确标注总计含文档清单；中止尝试若无法恢复字节数，单列"unknown bytes"而不并入；报告中区分"求解器/临时数据清理"与"文献 PDF 清理" |
| R-05 | **Medium（跨平台证据可复现性）** | Observation + inference | 清单 765 条在 Windows 工作树逐字节匹配，但 **194/765 与 Git blob（LF）不同**（571/765 同 blob）；204 条文件含 CRLF 字节（含 PNG），无 `.gitattributes`、`core.autocrlf=true`；CI 不校验真实清单。推断：Linux 新克隆工作树为 LF 时，这 194 条清单哈希将不匹配，`audit_delivery.py`/`build_report.py` 的原始字节哈希校验在非 Windows 环境会失败或需重生成清单。v016 F-02 未修复 | 增加 `.gitattributes`（`* text=auto eol=lf` 或显式二进制/文本规则），用 LF 规范字节生成清单或引入 `hash_mode=canonical_lf`；CI 增加清单校验或标注平台绑定 |
| R-06 | **Low–Medium（测试/CI 证据）** | Observation + unknown | `test_log` 2027/17 skip 与 17 个 FEMM opt-in 已核实；`OFFLINE_TESTS` 81 模块已静态核实；"1883 tests" 未由保存日志精确复算（81 模块分项合计 1879 + 5 条 docstring `unknown` = 1884）；`V0_1_validation` 的 `tests.modules.unknown=5` 仍存在；无托管 CI 日志/run-id，GitHub Actions 结果 **unknown**（本轮不联网） | 将离线 CI 实跑日志（含 Linux 实际 skip 列表与总测试数）存档至 `artifacts/validation/`；消除 docstring 测试 `unknown` 分桶；确认 1883 的来源/版本 |
| R-07 | **Medium（解析模块健壮性）** | Observation（沿用审计文档；本轮未重测） | `docs/reviews/analytical_modules_audit_v017.md` 记录的 P2/P3 项在 V0.1.7 未修：`loss_budget` 极端电流 `**2` 抛 `OverflowError`/`sharing_factor=1e308` 产生 inf；`waveform_analysis` 解析 summary JSON 时 `waveform_csv.path` 可越出 `base_dir`；`l4_measurements` 默认预检（无 `archive_root`）ok 仍为 True；`llc` 极端数值 `ZeroDivisionError`/inf；`thermal` 接受 ≤0 K 等。AGENTS/status_matrix 明示"未在本轮改旧模块"。（注：并行 v018 工作树正在改这些文件，不属 `b95b168`，本轮未评价） | 按审计 P2/P3 清单逐项修复并加边界回归测试；在修复前不得宣称模块"任意输入鲁棒"或生产级验收门禁 |
| R-08 | **Low（数值表述）** | Observation | RUN_REPORT L262 与 README L54 写 1 MHz"最细档 R_ac/R_dc 1.5197 / 1.5005 / **5.8656**"；JSON `by_section.b_10x0p5` 最细 0.006 mm 档为 **5.865152**（应作 5.8652），5.865603（5.8656）是 0.008 mm 次细档/v016 值。a、c 两截面最细值 1.519671、1.500524 与文述一致 | 修正报告/README 的档位对应关系，或注明 5.8656 为 v016/0.008 mm 级别并列出 0.006 mm 最细值 |
| R-09 | **Low（报告口径）** | Observation | `V01-10` 的 `measured_summary` 仍只列 V0.1.5/1.6 Maxwell/PLECS 失败状态（`capability_plecs_live=False`），不含 v017 PLECS 局部窗口；该信息只在 `V01-20`；`V01-20` 仍保留旧字段 `capability_femm_ac_eddy_current_probe_field="NOT_RUN / NOT_SUPPORTED_BY_FEMM_CURRENT_FLOW; only DC 2-D current-flow was executed; AC/3-D copper-loss solver not run"` 与同节 `femm_ac_research_probe_latest_v017_status=VERIFIED_LIVE_AC` 并存（v016 F-08 只部分修复：新增了 v017 字段但未改旧字段）；README v003 行仍未注 KI-14（v016 F-09 的 PLECS 行已更新） | 清理/重命名 capability 字段，统一"capability 探针"与"外部真实求解证据"口径；在 V01-10 加 v017 PLECS 字段与 V01-20 交叉引用；在 v003 行加 KI-14 链接 |
| R-10 | **Medium（证据边界）** | Observation + inference | 四组 v017 FEMM AC 全为孤立 2-D coupon（无磁芯/过孔/端接/3-D/自热），100 °C 仅均匀等温线性 ρ(T)；4 层 FEMM 低于 Dowell 归因于开放空气盒边界（**inference**，未场图验证）；`max_per_layer_terminal_vs_loss_rel_diagnostic` 仍高（400 kHz 4 层 2.93、gap 2.67）非门禁；gap 扫描固定网格/单频/单几何；网格收敛主要限铜网格（空气仅单对）；全部未入 DB/代理 | 保持研究 coupon 标签；若升级为设计数据，先定义独立 AC 层级/验证门与生产适配器，覆盖磁芯/端接/过孔/3-D/热-电耦合与场验证 |
| R-11 | **Medium（模型/数据闭环）** | Observation | DB 仍 82 条 L1/L2；L3=0、L4=0；无 AC/耦合/热/L3 训练集与代理；v003 仅固定几何/20 °C 的旧固定 0 V DC 目标；耦合孔壁模型（12 布局）未重训代理；VERIFY2 n=5 与 TEST 同族（KI-02）、固定原始参数（KI-05）、v002 历史 CANDIDATE（KI-03）；无可复现的端到端自动设计闭环 | 先建独立 AC/耦合数据层级与 held-out 族，重训并解决 KI-14/KI-02；把 N=20 耦合等温/AC 结果接入优化与不确定性；没有 L4 前保持研究代理定位 |
| R-12 | **Medium（文献/复现范围）** | Observation + unknown | curated 40 行/31 来源全部 `CURATED_NOT_REPRODUCED`；`curated_benchmark_reproduction_v017` 仅覆盖 v016 10 行（1/4/5），v017 10 行未分类；累计 40 行中仅 3 条 L0 复现（Fineline、TI、Siemens），其余未由 PM-DOS 模型复现。FBW 仅无量纲外部参考（缺几何/激励/无法换算 R_ac）。OA 48 条片段未人工整理，其中 24 条来自 1 篇 cc-by-nc-nd + 2 篇 license=null（每篇 8 条），24 条 cc-by 无 warning；许可使用边界与上游正确性 **unknown** | 在下一轮把 v017 10 行纳入同一复现/分类；保持 OA 片段仅作低权重线索并保留逐行 license/caution；不将 FBW/外部曲线或 curated 值当设计规则 |
| R-13 | **Low（可移植性）** | Observation | v017 多个 JSON 含本机绝对路径：FEMM 四文件 `raw_cleanup.temp_root` 为 `D:\Temp\19863\opencode\...`（每个 JSON 7 处盘符路径）；PLECS `run_local/summary` 含 `source_model.source_path="C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\...\LLC16K.plecs"` 与 `D:\Temp\...` 临时路径（run JSON 15 处）。与 OA manifest 使用 `<TEMP>` 占位符的做法不一致 | 对 `artifacts/` 也统一用 `<TEMP>`/`<PROJECT>` 占位符或相对路径记录清理/源模型位置，避免泄露主机路径并便于跨机审计 |
| R-14 | **Info（证据层级）** | Observation | Maxwell 低频"独立校验 94/94"是对已保存 summary 的只读一致性校验（`independent_validation.validator`），非重跑/重新求解；v016 审计 46/46 是记录级审计；`subagent_audit_v017` 20/20 为父会话台账；`artifacts/validation/*` 复算均为软件口径。这些不能替代物理/计量/独立第三方验证 | 在摘要中保留"记录级/自洽级"限定词；关键物理结论在 L4/第三方复验前保持 UNVERIFIED |

---

## 6. 本次审计未复核项与证据边界

- **版本绑定**：全部结论绑定 `b95b168`（含前序 `470507f`）；审计期间并行 V0.1.8 未提交修改与未跟踪文件不属本版本、未被采用。清单复核对并行改动文件取 `b95b168` blob（见版本绑定提示）。
- **未重跑**：未运行 unittest、`run_ci_checks.py`、`validate_datasets.py`、`build_report.py`、`audit_delivery.py` 或任何求解/生成脚本。2027/17 skip 来自 `artifacts/test_log.txt`；v003 指标、Maxwell/FEMM/PLECS/解析数值与清理字节来自保存日志/JSON/CSV/DB 的解析与算术复算；**脚本重新执行是否产生相同产物 unknown**。
- **离线 CI 托管运行 unknown**：仓库无 GitHub Actions run 日志/run-id，本轮不联网；只确认 workflow 配置与 `OFFLINE_TESTS` 81 模块静态列表。`1883 tests` 的精确计数未独立复现。
- **被删原始文件不可核对**：清理清单的文件数/字节/哈希字段可复算，但被删 `.aedt/.aedtresults/.fem/.ans/.pdf` 与 PLECS 原始 RPC 返回内容不可恢复；间隙扫描中止尝试的临时目录字节数 **unknown**；PLECS 工作目录 160,072 B 仅有研究文档逐文件清单（无独立磁盘核验）。
- **未访问外部来源**：未打开 Zotero/PDF/网络；curated 40 条、OA 48 条、FBW `.tab`、MKF/planar3d 外部数据的页码/引文/上游正确性未独立复核，沿用其 provenance 标签；Steinmetz 41 条材料参数物理正确性未复核。
- **未重测解析模块边界**：R-07 的 P2/P3 结论引用 `docs/reviews/analytical_modules_audit_v017.md` 与 AGENTS/status_matrix 声明，本轮未重新构造极端输入复测（并行 v018 工作树已改动相关文件，不属 `b95b168`）。
- **主观评分**：§4 的百分比均为审计者主观加权判断，不是测量值，也不构成任何硬件/制造/绝缘/热/安规/EMC 放行依据。

---

**最终判定**：在"Git/版本绑定、`b95b168` 快照清单 765/765 与独立审计 6/6 与 V01 19/0/1 复算、测试日志 2027/17 skip、DB 82 样本/v003 指标、KI-14 门禁前后字段与 H1–H5 数值、Maxwell 低频两 case 与 v016 对账、FEMM 四项数值/清理、PLECS CSV 1001×53 列构成、LLC/热/N20 汇总、curated 40/31、v016 复现 1/10、OA 48 片段/6 PDF 21,008,589 B、清理 907,641,989 B 逐项相加"范围内 **VERIFIED（记录与算术自洽）**；在"托管 CI 运行、离线 1883 精确测试数、被删原始求解器文件/PLECS 原始返回内容、间隙扫描中止尝试字节数、文献/外部来源真伪、脚本重跑结果"范围内 **UNVERIFIED**；历史 V0.1.5 Maxwell campaign `FAILED`、v016 独立族检查 `FAILED`、V0.1.5/1.6 PLECS 完整窗口 `FAILED` 原样保留，V0.1.7 未新增主项 FAILED，但 KI-14 仍 **OPEN/HIGH**、V01-20 仍 **UNVERIFIED**、硬件 **NOT_RELEASED**。相对完整自动平面变压器设计平台，主观成熟度约 **28–33%**（证据/软件基础设施约 72–77%，物理/多物理闭环约 15–20%；较 V0.1.6 仅 +0–1 个百分点）。
