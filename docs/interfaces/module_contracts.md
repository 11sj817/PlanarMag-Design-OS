# 模块接口规范（V0.1）

所有模块通过 `planarmag.core.models` 中的协议对象或 SQLite 表交换数据。内部 SI；CLI/报告可用工程单位。每个入口必须有明确输入、输出、单位、异常/失败语义。下表中的“状态”对应 `docs/architecture/status_matrix.md`。

## 通用失败语义

- 输入不合法/越界：抛出 `ValueError`（计算函数）或 `pydantic.ValidationError`（协议对象）。
- 外部求解器失败：不伪造结果；在数据库写入 `status=FAILED, converged=0` 的 run；向调用方返回/抛出真实错误信息。
- 可用性缺失：返回 `status=BLOCKED/UNVERIFIED` 的结构化能力报告，或测试 `skip`（仅限依赖外部授权的集成测试）。
- 模型超域：不返回“可用设计值”，返回 `FALLBACK_TO_SIMULATION` 标记。

## M01 需求与参数中心

- 输入：项目需求、运行工况（自然语言/表格/API → `ProjectSpec`、`OperatingPoint`）。
- 输出：带单位与 `Provenance` 的 `Param`；`OperatingPoint.phase_currents_rms_a` 明确区分各绕组/孔组电流。
- V0.1：`benchmark_project_spec()`, `benchmark_operating_point()`；`Param.value/unit/provenance` 为必填。
- 扩展点：增加拓扑专用 validator；接入 PLECS/实测波形填充 `phase_currents_rms_a`。

## M02 工程知识库

- 输入：文献元数据、全文片段、人工蒸馏、验证结果。
- 输出：`LiteratureRecord`（编目）、`ExtractedKnowledge`（精读）、`EngineeringKnowledgeEntry`（规则/公式，含 assumptions/limitations/source/validation_status）。
- V0.1：Zotero 只读导出、OpenAlex DOI/检索、10 条蒸馏、14 条知识条目。
- 禁止：未读全文却标记 `FULLTEXT_READ`；把单篇论文结果自动标为通用规则。

## M03 理论计算引擎

- 输入/输出均为 SI（`m, m^2, Hz, A, V, W, ohm, K`）。
- `analytical.conductor`: `copper_resistivity`, `skin_depth`, `via_barrel_area`, `via_dc_resistance`, `parallel_via_loss`, `min_vias_for_loss`, `required_via_diameter`, `min_vias_for_current_density`, `foil_cross_section`, `foil_dc_resistance`, `foil_current_density`, `required_foil_width`, `via_point`。
- `analytical.transformer`: `turns_ratio`, `flux_density_sine_rms`, `flux_density_square_rms`, `magnetizing_inductance`, `core_loss_steinmetz`, `llc_resonant_frequency_hz`。
- 异常：非正/非有限输入 → `ValueError`；反推无解 → `ValueError`。

## M04 绕组设计引擎

- 输入：`ConnectionGraph`（`WindingSpec` 列表、节点、边、激励）。
- 边类型：`layer`（带匝数与极性）、`via`/`interconnect`（0 匝电气连接）、可选 `terminal`。
- 输出：`WindingCheckResult {ok, findings[], winding_summary, components}`。
- 检查码：`OPEN_CIRCUIT`, `MISSING_LAYER_EDGE`, `SHORTED_TURN`, `PARALLEL_TURNS_MISMATCH`, `PRIMARY_SECONDARY_SHORT`, `CROSS_WINDING_SHORT`, `POLARITY_REVERSED`, `TURNS_MISMATCH`, `UNKNOWN_NODE` 等。
- V0.1 局限：只检查拓扑与声明匝数/极性，不求解电流分布；自动生成最优层序还没实现。

## M05 几何引擎

- `ViaArraySpec` → `list[ViaSpec]`；`pattern ∈ {"rect","staggered"}`；坐标、孔/焊盘/反焊盘直径、连接层均记录。
- `check_via_layout(vias, min_hole_to_hole_m, min_pad_to_pad_m, min_antipad_web_m, board_outline_m, min_board_edge_clearance_m)` → 违规列表。规则阈值由调用者传入，均为教学/项目假设，不是通用工艺规范。
- `make_copper_exit(style, ...)`，`style ∈ {"straight","taper","straight_neck","branch"}` → `CopperExitDesign {polygons, r_ideal_ohm, bottleneck_width_m, total_area_m2}`（1-D 近似电阻）。
- `CopperPolygon`/`GeometrySpec` 协议可用于导出；FEMM 适配器当前直接由参数构型，后续统一由 `GeometrySpec` 导出。

## M06 Dowell

- `dowell_foil_factor(thickness_m, frequency_hz, m_layers, rho_ohm_m, mu_r) -> F_R`
- `dowell_winding_loss(...) -> {r_dc_ohm, f_r, r_ac_ohm, p_ac_w}`
- `dowell_harmonic_loss(r_dc_ohm, thickness_m, harmonics=[(h, I_rms)], fundamental_hz, m_layers)`
- `foil_layer_sequence_loss(layers=[FoilLayer(layer_id, thickness_m, width_m, current_rms_a)], frequency_hz) -> {total_p_dc_w_per_m, total_p_ac_w_per_m, f_r_total, layers[], model, limitations}`
- 要求层电流安匝闭合，否则 `ValueError`。只用于 1-D 筛选。

## M07 FEMM 2D 适配器

- 输入：`FemmViaCoupon`（行/列/节距/孔径/孔铜/孔长/入口长度/铜层宽/边距/铜厚/pattern/电流/电阻率/网格/精度/弧分段角）。
- 输出：`solve_via_coupon(...) -> dict` 并写 `*.fec/*.anc/*.json`。关键输出：`status`, `converged`, `metrics`（`p_sheet_w`, `r_sheet_eff_ohm`, `geometry_factor_sheet`, `geometry_factor_total`, `sharing_factor`, `kcl_via_residual_rel`, `via_current_min/max/mean_a`, `via_current_density_mean/max`, ...）, `via_currents_a`, `analytical`, `settings`, `limitations`。
- 会话复用：`FemmSession` 上下文管理器，一次批量扫描复用 FEMM 进程。
- 物理限制：0 Hz 直流、2D 平面、固定 0 V 孔壁电极、解析叠加孔壁电阻；不得宣称 AC/3D 能力。
- 路径：FEMM 原生文件写入对非 ASCII 路径不稳定，适配器在 ASCII 暂存目录求解后复制到项目 Unicode 路径。

## M08 Maxwell 适配器（契约）

- 输入：`GeometrySpec`, `MaterialSpec`, `OperatingPoint`, `SimulationSpec`。
- 输出：`SimulationResult`（几何/材料/工况版本、求解器/版本、设置、网格、频率、收敛、原始产物哈希）。
- 必须支持分级：A 理想绕组；B 铜箔叠层；C 出线+过孔；D 完整端接/功率连接；E 电磁热联合；AC 铜损/电感矩阵/寄生电容可由不同求解器完成。
- V0.1.2 状态：`UNVERIFIED_LIVE`；已核对 `ansys.aedt.core 1.9.0` / AEDT 2026 R1 接口并实际开启/关闭非 GUI 会话（无模型、无 analyze）；`build_eddy_current_model()` 仅显式调用时创建最小单铜块模型、永不调用 `analyze`；`write_unverified_maxwell_script()` 脚手架不纳入流水线结果。真实 3D/涡流求解仍为 UNVERIFIED。

## M09 PLECS 适配器（契约）

- 输入：运行工况、Lm/Lr/Cr/变比/寄生 R_ac 等；输出：工况电流/电压波形、各绕组 RMS、谐波、ZVS 条件、损耗。
- 运行记录必须包含模型哈希、PLECS 版本、步长/求解器、终止时间与日志哈希。
- V0.1.2 状态：`INSTALLED_UNVERIFIED_AUTOMATION`；安装/版本与 `.plecs` 头只读解析、注册表只读 RPC 配置探测（enabled=True, port=1080）及默认可不联网的短超时客户端；端口未监听、未调用 RPC、未执行任何 PLECS 仿真。

## M10 优化与代理模型

- `optimize_via_array(...) -> {optimization_result: OptimizationResult, candidates, objective_keys, weights}`；
- 约束：`loss_ok`、`drc_geometry_ok`；`feasible = both`；
- Pareto 定义：所有目标最小化，非支配；权重在结果中明示；不是唯一设计决策。
- 数据驱动：见 `docs/workflows/literature_and_data_factory.md`；模型只在域内给研究参考，超域回退真实仿真。

## M11 EDA（KiCad）

- `probe_kicad()`；`export_via_array_board(vias, out_pcb, label, ...)`；`run_drc(pcb_path, report_path)`。
- 输出研究板明确带 `NOT FOR FABRICATION` 标注；`export_via_array_board` 只做几何/连通研究，不等于完整 PCB 工程。V0.1.2 研究 coupon 的真实 KiCad 10.0.3 DRC 为 0 违规/0 未连接（`drc_clean=True`），但仍是研究样板。
- 不修改已有 KiCad/EasyEDA/Altium 工程与内核；不自动发布 Gerber/钻孔制造包。

## M12 实验反馈（协议）

- `MeasurementResult` 包含 `conditions`, `values`, `uncertainties`, `units`, `raw_artifacts`, `provenance`。
- 必须保留原始数据，不允许通过修改实测数据使模型/仿真“吻合”。
- V0.1 未实现导入/校准流程。

## M13 编排

- `TaskStatus = PENDING/RUNNING/PASSED/FAILED/BLOCKED/REVIEW_REQUIRED`。
- V0.1 由确定性脚本承担编排：`run_simulation_factory.py` 等；未实现持久化任务表、断点恢复、资源配额与 LLM 智能体。
- 扩展点：将 `runs`/`active_rounds` 与任务表关联，增加 job 状态机与重试上限。

## M14 项目与报告

- BENCHMARK-001 目录：`projects/BENCHMARK-001/{project_spec.json, operating_point.json}`；
- 报告：`artifacts/V0_1_RUN_REPORT.md`、CSV/JSON/PNG、验证 JSON、交付清单 SHA-256 与自校验记录 `artifacts/validation/delivery_manifest_verification.json`。
- 未实现：多项目设计版本树、DOCX/PPT 自动导出、仿真/实验对比仪表板。

## V0.1.4 增补契约（交叉验证、过孔实跑与材料注册；向后兼容）

- `scripts/run_ac_crosscheck.py` → `artifacts/maxwell_v012/ac_crosscheck_femm2d.json`：同截面 5×0.5 mm 的 FEMM 2-D AC（100/400 kHz）与 Maxwell 3-D 单铜板对比、1-D 参考、KCL/功率/网格/深度检查、29.8 MB raw 清理记录；记录型 `record_type=auxiliary_probe_record`，不改变现有 Maxwell 记录状态。
- `scripts/run_maxwell_via_live.py`（配合 `via3d_runner.py`）→ `artifacts/maxwell_via3d/via3d_live_summary.json/.md`：2via 双层铜 coupon 真实 AEDT 求解（默认 dry-run，`--execute` 才启动；checkpoint、timebox、`raw_cleanup` SHA-256 清单）；当前结果为 100 kHz `UNVERIFIED_LIVE`（单频/单网格、无直流锚点），原始 268.3 MB 工程已删除且无 AEDT 残留。
- `scripts/run_femm_ac_foil_scan.py` → `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json/.md`：18 组 2-D 单铜箔 AC 扫描（w 5/10/20 mm、t 0.1/0.35/0.5 mm、100/400 kHz），含每 case R_dc/R_ac/R_ac_R_dc、双面/单面 1-D 偏差、节点/单元、清理清单；数据呈“越宽 R_ac/R_dc 越高”，预设反向假设记录为 false。`tests/test_femm_ac_probe.py` 的产物目录断言允许 `foil_scan_v014.*`。
- `analytical/core_materials.py`：`load_steinmetz_records()`、`find_steinmetz_records()`、`steinmetz_loss_density(...)`；显式 `material`+`temperature_c`、无默认材料；范围缺失不作为覆盖、越界默认 `ValueError`、`allow_extrapolation=True` 才外推并 warnings；`k_source` 区分厂商/换算/温度多项式/工具反推；不修改数据集。
- `datasets/literature/curated_benchmark_points_v014.jsonl`：10 条人工回原页复核基准点（`CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`/`CURATED_NOT_REPRODUCED`），含 value/value_si、conditions、quote≤300、pdf_sha256、page；不得当已验证设计规则。`scripts/validate_datasets.py` 现覆盖 14 文件/717 记录/0 failures。
- `docs/reviews/v013_progress_audit.md`：V0.1.3 独立只读进度审计（主观成熟度约 20–25%；证据基础设施 60–70%；物理/多物理 10–15%）；V0.1.4 项目已针对其最高优先级建议完成交叉验证与 2via 实跑，但审计文档保持原始 V0.1.3 快照不改写。

## V0.1.3 增补契约（真实求解与数据采集；向后兼容）

- `solvers/maxwell/live_benchmark.py`：独立 CLI（`--model A|B` 等），真实调用 AEDT 2026 R1 `EddyCurrent`（运行期 `AC Magnetic`）；输出紧凑 JSON 含 geometry/setup/solve（`analyze_returned/is_solved/solve_s`）、adaptive pass/mesh 统计、原始 SolidLoss、R_ac/R_dc、1-D 参考（双面/单面）、postchecks、raw_cleanup 清单。临时工程必须位于 `D:\Temp\19863\opencode\...` 并于哈希/大小入 JSON 后删除；绝不把未求解或后验失败标为 VERIFIED_LIVE。
- `solvers/maxwell/models3d.py`（`CopperSlab3D`, `ParallelFoilStack3D`, `ViaArray3D` 草稿、`pyaedt_geometry_plan`）与 `via3d_runner.py`（`Via3DConfig`, `run_via3d_simulation(execute=False)`, dry-run plan）：纯配置/API 计划，`executed=False`，真实调用前需核对 1.9 API；不得冒充求解结果。
- `scripts/validate_maxwell_results.py`：独立只读校验 `artifacts/maxwell_v012/*.json`，按 `--slab-tolerance`（默认 0.15，V0.1.3 最终记录用 0.20 对齐运行后验）对比 1-D 参考/DC/单调/损耗一致/清理字段，输出 JSON；不改输入。
- `solvers/femm/ac_probe.py`：真实 FEMM 2-D AC magnetics 探针（`ac_probe` 输出 `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`），`status=VERIFIED_LIVE_AC` 仅限单铜箔 2-D；记录 0/100/400 kHz 复阻抗、电路/功率校验、两档铜网格噪声、raw `.fem/.ans` 清理清单。
- `scripts/run_coupled_n20_full.py`：全部 12 个 N=20 布局耦合模型（复用已有 2 布局，跑其余 10 布局）；输出 `n20_full/n20_coupled_full_summary.json`（196 KB 紧凑，不含 raw），临时 FEMM 目录哈希后删除。`scripts/run_coupled_mesh_sensitivity.py`：最佳布局两档网格/圆弧敏感性，输出 `n20_mesh_sensitivity.json`（71 KB）并清理临时 raw。
- `analytical/eddy.py`：`slab_ac_resistance_factor`, `slab_impedance_per_square`, `slab_dc_resistance_ohm`（单面场与双面场约定见公式文档 §11.1）。
- `scripts/extract_plecs_model_structure.py`：只读解析 `LLC16K.plecs` 到 `artifacts/plecs_llc16k_structure.json`（<200 KB；不执行仿真、不改模型）；`scripts/run_plecs_live_probe.py`：端口/RPC 只读探测，端口未监听记 `BLOCKED_PORT_NOT_LISTENING`，默认不联网不调用。
- `scripts/compact_solver_artifacts.py`：`audit_directory`, `compact_run_dir(run_dir, dest_dir, ..., dry_run=True)` / `--apply`；保留小 JSON/CSV/MD/TXT，记录 raw 文件 size/SHA-256 到 `raw_cleanup_manifest.json` 后删除；拒绝越界/符号链接/活跃冲突。规范见 `docs/workflows/artifact_retention.md`。
- `datasets/`：所有外部/文献数据遵循 `datasets/SCHEMA.md` 与 `scripts/validate_datasets.py`（VERIFIED 无 failures；警告审阅）；不存全文 PDF/绝对本机路径；外部样例使用 provenance wrapper 保留上游载荷与 SHA-256。采集脚本：`mine_zotero_numeric_data.py`, `collect_openalex_planar_data.py`, `extract_oa_literature_data.py`, `harvest_github_numeric_data.py`, `collect_core_loss_parameters.py`；均只读/有界网络、清理临时 PDF/下载。
- `scripts/summarize_new_data.py`：只读扫描新结果/数据集/文档，输出 `artifacts/validation/new_data_summary.json/.md`（VERIFIED/UNVERIFIED/NOT_FOUND，仅记录证据，不计为求解本身）。

## V0.1.2 增补契约（向后兼容）

- `experiments/features.py`：`RAW_DOMAIN_PARAMS`、`raw_param_vector()`、`physical_design_key()` / `physical_design_hash()`；`experiments/domain.py`：`build_raw_param_domain()`、`check_raw_param_domain()`、`evaluate_domain()`。训练时 metadata 写 `raw_param_domain`；`evaluate_frozen_model()` 旧 metadata 由训练样本重算原始参数域。
- `experiments/factory.py`：`physical_design_signature()`、`find_physical_duplicates()`；`run_femm_job(..., allow_duplicate=False)` 默认拒绝跨 split 物理重复；`verification2_designs()` 的 5 个点与 TEST/VERIFY/FIT/VAL 全部物理唯一。
- `experiments/archive.py`：`archive_factory_state(project_root, paths, reason)` 把待清理路径移入 `artifacts/archive/<UTC>_<reason>/` 并写逐文件 SHA-256 清单；`scripts/run_simulation_factory.py --fresh` 默认归档，`--no-archive` 为危险显式选项。
- `solvers/femm/adapter.py`：`FemmSession` 获取跨进程锁；`run_mesh_convergence(coupon, out_dir, mesh_sizes_m=(...), rel_tol=0.02, arc_max_degs=None, min_refinement_growth=1.25)` 返回每档 `mesh_size_m/arc_max_deg/mesh_nodes/mesh_elements`、`mesh_refinement_effective`、`mesh_converged`；节点/单元必须逐档严格递增。
- `solvers/femm/coupled.py`：`solve_via_coupon_coupled(...)` / `run_n20_coupled_probe(...)` 多端口导纳提取（N+1 次 FEMM）+ 串联集中 R_b 线性求解，返回 KCL/能量/非负性/直接 FEMM 复验；为 opt-in 原型，默认 adapter/数据工厂仍使用固定 0 V；不改变 `LAYOUT_SCAN` 产物。
- `optimization/sharing_budget.py`：`assess_n20_loss_budget(scan_csv)` 读取 LAYOUT_SCAN CSV/JSON，输出逐布局 S、20/60°C 孔壁损耗、预算判定、固定 S 假设 N_min；`scripts/assess_n20_loss_budget.py` 与 `assess_n20_coupled_loss.py` 分别生成 `artifacts/benchmark-001/n20_loss_budget_assessment.json` 与 `n20_coupled_loss_summary.json`。
- `analytical/core_loss.py`：`volumetric_loss_steinmetz`、`core_loss_w`、`steinmetz_k_to_igse_ki`、`igse_volumetric_loss`、`igse_core_loss_w`、`fit_steinmetz`；无内置材料参数，单位约定与限制见 `docs/theory/formulas.md` §9。
- `winding/synthesis.py`：`WindingLayerConfig`、`build_layer_sequence`、`build_connection_graph`、`synthesize_winding`、`to_foil_layers`；层序模板 block/interleaved/custom；`to_foil_layers` 仅支持每层 1 匝；生成图通过 `check_winding_graph` 检查。
- `geometry/spiral.py`：`SpiralSpec`、`generate_spiral_winding`、`shoelace_area`、`segments_intersect`、`polygon_is_simple`、`dc_resistance_ohm`、`to_copper_polygons`；支持 square/45° chamfer，不支持圆弧圆角；长度/电阻假设见 `docs/theory/formulas.md` §10。
- `solvers/maxwell/adapter.py`：`probe_maxwell(deep=False)`、`check_eddy_current_api()`、`minimal_eddy_current_config()`、`eddy_current_api_plan()`、`build_eddy_current_model()`；导入模块为 `ansys.aedt.core`；`build_eddy_current_model` 永不调用 `analyze`；只有真实求解且后验通过才可标 `VERIFIED_LIVE`（当前未发生）。
- `solvers/plecs/adapter.py`：`probe_plecs()`、`probe_plecs_rpc_config()`、`call_plecs_rpc(..., allow_network_call=False)`；默认不联网；仅 localhost；`live_simulation_executed` 在实现真实仿真前恒为 False。
- `experiments/active_learning.py`：`collect_heldout_families()`、`filter_candidate_pool_by_heldout()`、`effective_feature_scale()`；`select_active_batch` 动态排除 TEST/VERIFY/VERIFY2 族，输出 `excluded_heldout_families`、`family_coverage`、`selected_by_family/pitch`、`shortfall`；无域内候选返回明确空批次。
- `scripts/build_report.py`：`discover_delivery_files()` 全量交付树清单（排除 `artifacts/archive/**`、manifest 自身、`delivery_manifest_verification.json`、`independent_audit.json` 及缓存）；V01-01..20 与 KI-01..13 全动态计算；`scripts/audit_delivery.py` 独立只读审计（DB/重复/FEMM 原始哈希/KCL/模型门禁/清单/DRC）；`scripts/run_ci_checks.py` 离线子集（15 模块 202 测试，GitHub Actions 使用同一脚本）。
- KiCad `kicad_adapter.export_via_array_board`：新 builder 同网络 F.Cu/B.Cu 走线、SMD 入口焊盘、板框按铜/丝印净空自动外扩；V0.1.2 研究板真实 DRC 0 违规/0 未连接、`drc_clean=True`，仍标 NOT FOR FABRICATION 且不生成制造包。

## V0.1.1 增补契约（向后兼容）

- `analytical.conductor`：所有公共函数拒绝 NaN/Inf/非正电阻率；`copper_resistivity` 检查线性模型仍为正；`required_via_diameter` 与 `min_vias_for_current_density` 支持 `sharing_factor`；`via_point` 的 `loss_budget_w` 校验。
- `winding.check_winding_graph`：空绕组、缺端子、非法字段均失败；短路/并联/标签冲突按实际声明层与图结构分类（新增码 `EMPTY_WINDING`, `MISSING_TERMINAL`, `PARALLEL_POLARITY_MISMATCH`, `WINDING_LABEL_MISMATCH`, `DANGLING_INTERCONNECT`, `INVALID_POLARITY`）。
- `geometry.check_via_layout`：增加 pad≥hole、antipad≥pad 校验；请求 pad/antipad 间距但对象缺少对应直径时抛 `ValueError`；板边净空按任意简单多边形距离计算。
- `optimization.optimize_via_array`：候选含不可行点（约束过滤可观察）；Pareto 目标为 `total_loss_w, footprint_area_m2, n_vias`，权重 0.45/0.35/0.20；铜体积仅报告不参与目标。
- `solvers.femm.run_mesh_convergence(coupon, out_dir, mesh_sizes_m, rel_tol)`：返回 `mesh_converged`、`levels[]`、`relative_change_two_finest`；KCL 残差 ≠ 网格收敛。
- `experiments.fitting.evaluate_frozen_model` 返回域覆盖字段；`release_research_model(..., verify_split="verify2", min_domain_coverage=1.0)` 强制 TEST 与 `VERIFY2` 精度门禁及 100% 域内覆盖。
- `experiments.layout_optimization.run_n20_layout_scan`：真实 FEMM DC 2D，固定 Pad 宽 6.5 mm，样本仅存 `split=LAYOUT_SCAN`，禁止进入训练/验证/测试。
- KiCad `run_drc` 返回 `drc_clean`、`violation_count`、`unconnected_count`、`other_report_items_count`；只有 `drc_clean=True` 才表示 DRC 清零（仍非制造放行）。
