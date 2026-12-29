# GitHub 开源资料调研索引（2026-12-28）

本目录是 V0.1.2 期间对 GitHub 公开项目的只读调研记录。所有仓库均通过 GitHub REST API 按 commit SHA 读取元数据/源码/文档；**未克隆、未安装、未直接运行第三方项目，也未复制 GPL/无许可证代码**。作者自述结果均未经 PM-DOS 复现，引用时保留原始 commit 与许可证。

| 文档 | 范围 | 主要结论 / 对 PM-DOS 的用途 |
|---|---|---|
| [github_planar_sources.md](github_planar_sources.md) | 平面磁件、绕组几何、KiCad 生成、MAS/MKF 数据模型（12 仓库） | `dzimmanck/python-planar-magnetics` 的螺旋/KiCad 导出思路；`upb-lea/kicad_planar_winding_generator` 的矩形窗口参数；MAS 的 `planar`/`foil` 与 PCB 字段；`planar-studio` 的 Pass/Fail/Unknown/Outdated 证据语义。用于新增 `geometry/spiral.py`、`winding/synthesis.py` 的接口设计参考（原创实现）。 |
| [github_maxwell_plecs_sources.md](github_maxwell_plecs_sources.md) | Maxwell 3D 涡流（PyAEDT 1.9）+ PLECS 自动化（13 仓库） | `ansys/pyaedt-examples` 的 `eddy_current.py` 实际是 Maxwell 2D reduced-matrix 示例，不能直接当 3D 模板；本机 `ansys.aedt.core 1.9.0` 与 AEDT 2026 R1 已核对；PLECS 4.7 使用 localhost RPC（默认禁用）。用于 `solvers/maxwell/adapter.py`、`solvers/plecs/adapter.py` 的接口与状态边界。 |
| [github_femm_loss_sources.md](github_femm_loss_sources.md) | FEMM、Dowell、平面/箔片损耗模型（15 仓库） | OpenMagnetics MKF（MIT）的平面/箔片损耗模型谱系；MAS 数据字段；Dowell 公开实现比对（`power-design-toolkit` GPL-3.0 只读，公式一致；FBW-open m>1 分支不可当经典参考）；公开标准测试向量未找到，需自建独立交叉验证。 |

## 已结合的本地实现（原创代码，非第三方代码复制）

| 本地模块 | 开源调研触发的设计选择 | 复现/验证状态 |
|---|---|---|
| `src/planarmag/geometry/spiral.py` | 参考公开平面绕组几何的参数化思路，采用 SI 内部单位、开口中心线、内窗禁布与 45° 倒角近似；不依赖 `shapely`，自实现线段相交/自交检查 | 24 项单测通过；未做 KiCad DRC/制造签核 |
| `src/planarmag/winding/synthesis.py` | 参考 MAS/MKF 的层序/平面绕组描述，提供 block/interleaved/custom 层序到 `ConnectionGraph` 的确定性综合，并接入 `check_winding_graph` | 24 项单测通过；仅拓扑，不含几何/绝缘/端接净空 |
| `src/planarmag/analytical/core_loss.py` | 参考 MKF 的 Steinmetz/iGSE 模型谱系，实现经典 Steinmetz、iGSE 与 log 空间参数拟合 | 17 项单测（合成参数）；**无真实材料参数库** |
| `src/planarmag/solvers/maxwell/adapter.py` | 依据 PyAEDT 1.9.0 本地源码核对修正 API 边界：`ansys.aedt.core` 模块名、`solution_type="EddyCurrent"`、`assign_matrix` 无 `"EddyCurrent"` 键等 | V0.1.2 时点：非 GUI 会话开启/关闭实测通过、真实 Maxwell 求解未执行；后续 V0.1.3–V0.1.7 真实求解/失败/局部窗口记录见本索引后续版本与 `artifacts/` |
| `src/planarmag/solvers/plecs/adapter.py` | 参考 PLECS 官方 XML-RPC 说明，增加默认不联网的只读探测与可选短超时客户端 | V0.1.2 时点：15 项离线单测通过、真实 RPC/仿真未执行；后续 V0.1.5–V0.1.7 RPC/超时/0.2 ms 局部窗口记录见本索引后续版本（完整窗口仍 UNVERIFIED） |

## 许可证与引用原则

1. **MIT / Apache-2.0 / BSD**：可参考并后续复用；若复制/改写第三方代码或数据，必须在文件/文档中保留版权、许可证与 commit 归属。本轮未复制第三方代码。
2. **GPL-2.0 / GPL-3.0**（如 `power-design-toolkit`、`CoilForge`、`HVplanar`）：仅只读交叉参考，不纳入本仓库代码。
3. **无许可证 / 非商业许可**（如 `Sunidhi-Satika/Planar_Transformer`、`LaplaceYoung/ansys-aedt-mcp`）：禁止复用代码或数据；仅记录链接与公开事实。
4. 外部主张以实际读取的 commit 为准；仓库 README 与源码不一致时以源码为准（已有记录，如 MKF 的 Dowell 遗留说明与 MAS 样例字段方向）。所有第三方结论均需在 PM-DOS 中独立复算后才可用于设计判断。

## V0.1.3 新增调研与数据（2026-12-28）

| 文档 / 数据 | 内容 | 状态与限制 |
|---|---|---|
| `docs/research/github_maxwell3d_examples_v013.md` | 核对 20 个 GitHub 仓库，提炼 PyAEDT 1.9 + Maxwell 3D EddyCurrent 的实际用法/损耗报告名/单位/清理经验 | 只读调研；未运行第三方代码；1.9.0+AEDT 2026 R1 的未确认 API 已标注 |
| `docs/research/literature_maxwell_benchmarks_v013.md` | OpenAlex/Crossref/arXiv 14 组查询；25 条候选（15 OA）、8 个优先基准（3D FEM/实测平面电感等） | 仅元数据/公开摘要，未获取全文；不是已验证数据 |
| `docs/research/literature_openalex_v013.md` + `datasets/literature/openalex_planar_records_v013.jsonl` | 14 查询 108 条唯一记录（99 DOI/37 OA URL） | 元数据，未逐条二次核验；未保存全文 |
| `docs/research/literature_zotero_data_v013.md` + `datasets/literature/zotero_numeric_extracts_v013.jsonl` | 114 篇本机 PDF 只读扫描 → 496 条带页号/DOI/哈希短片段 | 未整理原文（`UNVERIFIED_SNIPPET_NOT_CURATED`），需人工复核；未修改 Zotero |
| `docs/research/literature_oa_cases_v013.md` + `datasets/literature/oa_case_extracts_v013.jsonl` | 4 篇 OA 论文 40 条短片段；PDF 17.25 MB 用后删除 | 未整理原文；403/乱码失败如实记录 |
| `docs/research/core_loss_materials_v013.md` + `datasets/core_loss/steinmetz_parameters_v013.jsonl` | 41 条厂商来源 Steinmetz 参数（10 种铁氧体：Ferroxcube 8、TDK PC95/N87） | 有单位换算与来源差异（如 3C90 差异、N87 局部拟合），不能直接当设计库 |
| `datasets/external/`（MKF MIT、MAS Apache-2.0） | 11 组/86 个 MKF R_ac/R_dc 参考点、4 个 MAS provenance-wrapped 样例 | 外部参考数据，非 PM-DOS 求解结果；86 点逐点回查源码行通过 |
| `docs/research/plecs_llc16k_structure_v013.md` + `artifacts/plecs_llc16k_structure.json` | LLC16K.plecs 只读结构/参数提取（95 组件/70 连接/201 参数） | 非仿真结果；RPC 端口 1080 未监听，未执行 PLECS |
| `docs/workflows/artifact_retention.md` + `scripts/compact_solver_artifacts.py` | 临时求解文件哈希清单后清理规范与工具 | 只删除明确 run 目录内 raw；不追溯删除已跟踪证据/历史归档 |

**V0.1.3 数据总览**：`artifacts/validation/datasets_validation_v013.json`（14 文件 / 717 记录 / 0 failures / 79 warnings，含 V0.1.4 新增整理点）；`artifacts/validation/new_data_summary.md`；`artifacts/validation/maxwell_validation_summary.json`。

## V0.1.4 新增（2026-12-28）

- `docs/research/curated_benchmarks_v014.md` + `datasets/literature/curated_benchmark_points_v014.jsonl`：10 条人工回到 Zotero PDF 原页复核的基准点（AC 电阻、过孔热/端接、磁芯损耗、Dowell 偏差等），均为 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`/`CURATED_NOT_REPRODUCED`，不能当通用设计规则。
- `docs/reviews/v013_progress_audit.md`：V0.1.3 独立成熟度审查（主观约 20–25%；证据基础设施 60–70%、物理/多物理闭环 10–15%）。
- 新仿真结果与清理记录：`artifacts/maxwell_v012/ac_crosscheck_femm2d.json`（Maxwell 3D vs FEMM 2D AC 同截面对照）、`artifacts/maxwell_via3d/via3d_live_summary.json`（2via 100 kHz，`UNVERIFIED_LIVE`）、`artifacts/data_factory/femm_ac_probe/foil_scan_v014.json`（18 组 FEMM 2D AC 扫描）。

## V0.1.5 新增（2026-12-28）

| 文档 / 数据 | 内容 | 状态与限制 |
|---|---|---|
| `docs/research/curated_benchmarks_v015.md` + `datasets/literature/curated_benchmark_points_v015.jsonl` | 新增 10 条回原 PDF 页核对的基准点（与 v014 合计 20 条/16 来源；9/20 实测/测量类、7/20 仿真） | 全部 `CURATED_NOT_REPRODUCED`，不能直接当通用设计规则 |
| `docs/research/benchmark_reproducibility_v015.md` | 20 条基准的可复现性评估与最小验证计划 | 1 条可立即 L0 复算（Fineline 单孔热阻 193 K/W）、1 条部分 sanity、8 条缺参数不可直接复现；已有 Xie 2026 复现不覆盖 80.55/11.11 mΩ 点 |
| `docs/research/oa_benchmarks_v015.md` + `datasets/literature/oa_benchmark_extracts_v015.jsonl` + `oa_benchmark_manifest_v015.json` | OpenAlex 9/9 查询，6 篇 OA 论文 48 条带页码短片段；9 个下载文件/响应体 10.25 MB 用后删除 | `UNVERIFIED_SNIPPET_NOT_CURATED`，非人工基准，不存全文 PDF；片段可能截断/公式失真 |
| `docs/research/github_planar3d_data_v015.md` + `datasets/external/planar3d/` + `datasets/external/planar3d_benchmarks_v015.json` | 核对 25 个 GitHub 仓库；仅收录 MIT×3 + Apache-2.0×1 共 4 源、18 小文件、114 条外部参考（673 KB） | 全部 `UNVERIFIED_EXTERNAL_REFERENCE`；白名单许可下未找到 via 3D FEM/实测数据；GPL/无许可/CC-BY 仅记录未复制 |
| `docs/research/ood_family_check_v015.md` + `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | r4_staggered 未见族真实 FEMM DC：K_geom=1.329260；v003 特征域 outside_z=1.462 与原始参数域均拒识并回退；硬预测 +7.593% 仅观察 | 单族/单网格检查，不代表所有未见族或 AC/热/3-D |
| `docs/research/via_3d_result_review_v015.md` | Maxwell 3D 2via 解析量复核（单孔 R_dc、2 孔并联、铜条、naive 与改进 1-D 串并联参照 2.41788 mΩ vs R_ac 2.41633 mΩ） | 只是尺度自洽，非校准基准；缺 DC 锚点/端子功率平衡/多档网格/多频 |
| `docs/reviews/v014_progress_audit.md`、`docs/reviews/core_materials_audit.md` | 独立 V0.1.4 进度审计（主观成熟度约 22–27%）与核心材料注册边界审计 | 只读审计；材料审计发现已修复（Ferroxcube 实现方温度界、3C98/3F36/单点/3F4 下界诊断） |
| `docs/workflows/l4_validation_plan_v015.md` | L4 低能量实验验证计划（单箔/叠层/via/小功率样件、四线 DC、4TP AC、温升、漏感、不确定度、`MeasurementResult` 闭环） | 仅计划文档，未执行任何实验；样件均 `NOT_RELEASED`，启动前需用户/工程/EHS 批准 |
| V0.1.5 仿真/对比/清理摘要 | `maxwell_via3d_validation/`（真实 campaign FAILED：3 必需 case 求解器失败，可选 100 kHz 粗网格精确复现）、FEMM AC 双箔/多层/网格/空气盒、`ac_model_comparison_v015.json`、`dowell_vs_femm_ac_scan_v015.json`、`artifacts/analytical/core_loss_examples_v015.json`、`artifacts/plecs_live/*_v015.json` | 详见 `artifacts/V0_1_RUN_REPORT.md` §10；V0.1.5 raw/下载清理约 521 MB；所有探针为研究级，不是生产 AC 模型或硬件放行 |

## V0.1.6 新增（2026-12-28）

| 文档 / 数据 | 内容 | 状态与限制 |
|---|---|---|
| `docs/research/curated_benchmarks_v016.md` + `datasets/literature/curated_benchmark_points_v016.jsonl` | 新增 10 条回原页核对基准（7 篇新来源 + 1 条同源独立量；与 v014/v015 合计 30 条/23 来源） | 全部 `CURATED_NOT_REPRODUCED`；仅 1 条过孔 DC 电阻可直接 L0 复算 |
| `artifacts/validation/curated_benchmark_reproduction_v016.json/.md` | 对 30 条基准的复现记录：2 条 `REPRODUCED_L0`（Fineline 193 K/W、TI AN-2020 261 K/W），Dixon 3F35 仅 unit/volume sanity，17 条分类不可直接复现 | L0 单孔热阻仅理想一维解析，非板级/实验验证；Dixon 3F35 材料库无该牌号 |
| `docs/reviews/v015_progress_audit.md` | V0.1.5（0bcb794）独立进度审计 | 成熟度主观约 25–30%；证据基础设施 68–74%，物理/多物理闭环 13–18% |
| `docs/reviews/datasets_audit_v016.md` | 数据集/许可证独立审计（curated v014–v016、OA v015、planar3d v015） | 26 文件/912 记录/0 failures/84 warnings；OA 片段缺逐行 license_note（Low–Medium）；未回读原始 PDF/网页字节 |
| `docs/research/independent_family_check_v016.md` + `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json` | v003 独立未见族真实 FEMM DC 检查：r1_staggered 被域内放行但误差 +4.44%/+4.73% | **`FAILED` / KI-14 OPEN/HIGH**；仅退化族 3 点/2-D DC 单网格；未改 DB/模型 |
| `docs/research/plecs_llc_long_attempt_v016.md` + `artifacts/plecs_live/llc_sim_run_long_v016.json` | 用户授权唯一一次 600 s 长预算 LLC 仿真尝试 | 601.128 s 服务端超时 fault -34000，无波形，状态 FAILED/UNVERIFIED；源模型未变，临时 243,541 B 清理 |
| `docs/workflows/l4_measurement_intake_v016.md` + `artifacts/workflows/l4_measurement_intake_example_v016.json` | L4 测量导入/校验/观察性对比模块与明确合成示例 | 真实 L4=0；示例 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`；不自动校准/不放行 |
| `artifacts/validation/external_benchmark_usability_v016.json/.md` | 对 114 条 V0.1.5 外部参考的可用性评估：3 L0 精确、17 近似 R_dc、91 不可计算、3 仅输入 | 外部数据仍 `UNVERIFIED_EXTERNAL_REFERENCE`；FBW 仅趋势参考，PyETK 仅输入模板 |
| V0.1.6 仿真/模块摘要 | Maxwell 2via 多频/两档网格 `VERIFIED_LIVE_BENCHMARK`（含 partial 历史）；FEMM 4 层网格/双箔收敛/1 MHz/温度扫描；Dowell 多层对照；thermal/llc/loss_budget/waveform_analysis 模块 | 详见 `artifacts/V0_1_RUN_REPORT.md` §10b；V0.1.6 清理 1,628,296,671 B（约 1.63 GB）；所有物理结论研究级，硬件 NOT_RELEASED |

## V0.1.7 新增（2026-12-29）

| 文档 / 数据 | 内容 | 状态与限制 |
|---|---|---|
| `docs/research/domain_gate_hardening_v017.md` + `artifacts/models/via-coupon-kgeom-dc/domain_gate_hardening_v017.json` | KI-14 离线加固：联合特征支持检查拒绝未支持的 `staggered=1, n_rows<=1`；P1/P2 由域内→OOD 回退、P3 对照仍域内；TEST/VERIFY2 覆盖 1.0；v003/DB 未改未重训 | 仅门禁重放，**非模型精度提升**；KI-14 仍 OPEN/HIGH；规则仅覆盖该退化联合特征 |
| `docs/research/additional_heldout_check_v017.md` + `artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json` | 5 个新非退化 `r3_staggered` off-grid 物理设计（H1–H5）真实 FEMM DC：5/5 PASSED、全部域内、误差 0.144–0.967%、独立 R²=0.9951/MAPE=0.3622%、raw 2,184,632 B 清理 | **仅观察，非官方 VERIFY2/TEST**；不改变 v003 指标/DB；不关闭 KI-14；同属 r3_staggered 族 |
| `docs/research/plecs_llc_local_attempt_v017.md` + `docs/research/plecs_runtime_diagnosis_v017.md` + `artifacts/plecs_live/*_v017.json` + `llc16k_waveforms_local_v017.csv` | 真正有界 `SolverOpts.TimeSpan=0.2 ms`：simulate 15.895 s 返回 1001×53 点；只读诊断（45 s 尝试亦未设 TimeSpan；推断 CScript Ts=5 ns/~95M tick + radau/MaxStep 2e-7 瓶颈） | 仅 0.2 ms 局部启动窗口，`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`；非稳态、无收敛/能量/信号映射验证，不可用于损耗/热/应力/放行；完整窗口仍未验证 |
| `docs/research/curated_benchmarks_v017.md` + `datasets/literature/curated_benchmark_points_v017.jsonl` | 新增 10 条页核基准（8 个新来源：5 DOI + 3 无 DOI；7 实测/3 仿真）；累计 40 条/31 来源；v016 10 条 L0 复现记录见 `artifacts/validation/curated_benchmark_reproduction_v017.*`（1 REPRODUCED_L0 3.466942 mΩ / 4 单位 sanity / 5 缺输入） | 全部 `CURATED_NOT_REPRODUCED`；v017 暂无条目可直接由当前 L0/1-D/FEMM/Maxwell 精确复算；`datasets_validation_v013.json` 29 文件/976 记录/0 failures/90 warnings |
| `docs/research/oa_benchmarks_v017.md` + `datasets/literature/oa_benchmark_{extracts,manifest}_v017.*` | OpenAlex 8/8，6 篇 OA 论文/48 条 30 字段短片段（逐行 `license`/`license_note`/`caution`/`warnings`/preprint 标记）；6 PDF/21,008,589 B 哈希后删除 | 全部 `UNVERIFIED_SNIPPET_NOT_CURATED`，非人工基准；license 照录 OpenAlex 未核验出版方条款；下载 0 失败但仅 6 篇上限 |
| `docs/reviews/v016_progress_audit.md`、`docs/reviews/analytical_modules_audit_v017.md` | 独立只读审计 V0.1.6 进度（成熟度主观约 27–32%、证据基础设施 70–75%、物理闭环 15–20%；清单 CRLF 耦合等债）与 5 个 V0.1.6 解析模块（正常域 VERIFIED、243 测试；P2/P3 边界加固项） | 只读；P2/P3（loss_budget 极端输入溢出、waveform summary CSV 越界/inf-nan、L4 默认预检非严格、LLC/thermal 边界等）未在 V0.1.7 修改，列为后续限制 |
| `artifacts/validation/fbw_external_trends_v017.json/.md` + `artifacts/validation/maxwell_via_v016_audit.json/.md` | FBW 外部 SolidLoss 趋势（2×858 行、0.2 kHz 比值 1.091543–1.092174、1 MHz 近似重复点）；V0.1.6 Maxwell 2via 独立审计 `VERIFIED_SCOPE_OK`（46/0/0，清理对账闭环） | FBW 仅无量纲外部参考 `UNVERIFIED_EXTERNAL_REFERENCE`，不用于 PM-DOS 验证；Maxwell 审计仅简化 coupon 记录级范围 |
| V0.1.7 仿真/模块/清理摘要 | Maxwell 100 Hz/1 kHz 准直流锚点（`UNVERIFIED_LIVE`，2.386989 mΩ，非认证 R_dc）；FEMM 400 kHz 网格/间隙、1 MHz 3 档、100°C 宽频（均 `VERIFIED_LIVE_AC` 2-D 研究 coupon）；thermal_dynamic/system_budget 示例、N=20 温度缩放；记录清理 907,641,989 B | 详见 `artifacts/V0_1_RUN_REPORT.md` §10c；所有物理结论研究级，硬件 `NOT_RELEASED` |

## V0.1.8 新增（2026-12-29）

| 文档 / 数据 | 内容 | 状态与限制 |
|---|---|---|
| `docs/research/domain_gate_general_support_v018.md` + `artifacts/models/via-coupon-kgeom-dc/domain_gate_general_support_v018.json` | 通用 joint-feature support 门禁（pattern/退化与活跃交互区间/可选严格精确单元）；P1/P2 与新退化 r1 OOD，P3/H1–H5/TEST/VERIFY2 覆盖 1.0；v003/DB 未改 | 仅离线门禁，不是模型精度提升；KI-14 仍 OPEN |
| `docs/research/v004_candidate_v018.md` + `artifacts/models/via-coupon-kgeom-dc/v004_candidate/` | 隔离 v004 候选：18 新真实 FEMM（4 族），staggered_effective+GPR；held-out r1 max 0.256%（v003 4.585%），r3 max 1.170%（v003 1.0931%），r4 OOD 拒识；清理 8,247,729 B | `CANDIDATE_RESEARCH_ONLY`，未写主 DB/未晋级/未正式关闭 KI-14；有限样本/单网格 L2 DC |
| `docs/research/multifamily_femm_check_v018.md` + `multifamily_femm_check_v018.json` | 10 新设计/4 族真实 FEMM 10/10 PASS；当前门禁覆盖 4/10（r2/r3_rect 域内 max 0.26%）；旧边际退化 r1 3.09–4.58% 现被拒识；清理 4,211,030 B | 观察-only、非官方 VERIFY2，不关闭 KI-14 |
| `docs/research/ac_coupled_dataset_v018.md` + `artifacts/data_factory/ac_coupled_research_v018/` | 137 条 AC 研究记录（13 来源/56 物理 case/103 数值设置）+ 12 条耦合 N=20 DC 记录分文件；不混 L2 DC/训练 | `RESEARCH_ONLY`，非生产 AC 适配器；缺失字段 null |
| `docs/research/coupled_layout_candidate_v018.md` + `artifacts/models/coupled-layout-research-v018/` | 12 布局 3 因子 Ridge 探索候选：K LOOCV MAPE 0.679%/LOFO 1.309%；交互/二次过拟合 LOFO 拒绝；域外 fallback | `UNVERIFIED_RESEARCH_ONLY`、未过发布门/不写主 DB；12 点无独立验证/L4 |
| `docs/research/insulation_emc_prototype_v018.md` + `analytical/insulation_emc.py` + examples | 6 个显式输入 L0 公式（均匀场/裕量/平行板电容/双线回路/宽片回流/共模位移电流）；7 illustrative + 11 拒绝 | 教科书算术，无材料/标准默认值/合规结论；非绝缘/局放/EMC 签核 |
| `docs/research/plecs_signal_mapping_v018.md` + `signal_mapping_v018.json` | 53/53 列结构映射（12 Measurements + 34 Startup_SR OutputFcn + 7 ThermalInputs）；7 列数值互证、46 列结构性零一致 | 只读/无 RPC/未改模型；0.2 ms 仍非稳态/UNVERIFIED |
| `docs/research/plecs_strategy_v018.md` + `runtime_strategy_v018.json` | 0.475 s=95M ticks/≥2.375M steps；0.1–2 ms 均驱动/母线起坡前；完整窗口外推 0.6–10.5 h；建议先批准 0.1 ms 有界窗口 | `UNVERIFIED_PLANNING_ONLY`；无 RPC/新波形，G1–G8 未满足 |
| `docs/research/curated_benchmarks_v018.md` + `curated_benchmark_points_v018.jsonl` | +10 页核点（7 新来源；实测 6/仿真 4）→累计 50 条/38 来源 | 全部 `CURATED_NOT_REPRODUCED`；含 3 条相邻 PCB 部件需 scope 区分 |
| `docs/research/oa_benchmarks_v018.md` + `oa_benchmark_*_v018.*` | OpenAlex 8 查询、6 篇/48 条 30 字段片段（含逐行 license/caution）；11 临时文件 31,083,309 B 清理 | `UNVERIFIED_SNIPPET_NOT_CURATED`；未捕获矩阵/过孔热/EMC 实测专题 |
| `docs/reviews/v017_progress_audit.md`、`docs/reviews/test_isolation_audit_v018.md` + JSON | V0.1.7 独立进度审计（成熟度约 28–33%；纠正 1 MHz 5.8652/PLECS 46+2+5 列）；测试隔离审计（114 模块，CRLF/清单/硬编码路径等风险） | 只读；残余 `.gitattributes`/CRLF 清单依赖等风险保留，V0.1.8 修复新模块路径与关键哈希 |
| 其他 V0.1.8 产物 | `maxwell_via3d_dc_v018/`（BLOCKED 内存门槛 3.5–4.7GiB<5GB，无 R_dc）、`maxwell_terminal_balance_v018.json`（INSUFFICIENT/UNVERIFIED）、`maxwell_winding_core_plan_v018.json`（dry-run）、`l4_package_template_v018.*`（空白模板/无加电/真实 L4=0）、`*_hardening_v018.*`（P2/P3 软件边界） | 详见 `artifacts/V0_1_RUN_REPORT.md` §10d；硬件 `NOT_RELEASED` |
