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
- V0.1 状态：`INTERFACE_AVAILABLE_NOT_EXECUTED`；`write_unverified_maxwell_script()` 仅生成未验证脚手架，不纳入流水线结果。

## M09 PLECS 适配器（契约）

- 输入：运行工况、Lm/Lr/Cr/变比/寄生 R_ac 等；输出：工况电流/电压波形、各绕组 RMS、谐波、ZVS 条件、损耗。
- 运行记录必须包含模型哈希、PLECS 版本、步长/求解器、终止时间与日志哈希。
- V0.1 状态：仅安装探测与 `.plecs` 头只读解析；未执行任何 PLECS 仿真。

## M10 优化与代理模型

- `optimize_via_array(...) -> {optimization_result: OptimizationResult, candidates, objective_keys, weights}`；
- 约束：`loss_ok`、`drc_geometry_ok`；`feasible = both`；
- Pareto 定义：所有目标最小化，非支配；权重在结果中明示；不是唯一设计决策。
- 数据驱动：见 `docs/workflows/literature_and_data_factory.md`；模型只在域内给研究参考，超域回退真实仿真。

## M11 EDA（KiCad）

- `probe_kicad()`；`export_via_array_board(vias, out_pcb, label, ...)`；`run_drc(pcb_path, report_path)`。
- 输出研究板明确带 `NOT FOR FABRICATION` 标注；`export_via_array_board` 只做几何/连通研究，不等于完整 PCB 工程。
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

## V0.1.1 增补契约（向后兼容）

- `analytical.conductor`：所有公共函数拒绝 NaN/Inf/非正电阻率；`copper_resistivity` 检查线性模型仍为正；`required_via_diameter` 与 `min_vias_for_current_density` 支持 `sharing_factor`；`via_point` 的 `loss_budget_w` 校验。
- `winding.check_winding_graph`：空绕组、缺端子、非法字段均失败；短路/并联/标签冲突按实际声明层与图结构分类（新增码 `EMPTY_WINDING`, `MISSING_TERMINAL`, `PARALLEL_POLARITY_MISMATCH`, `WINDING_LABEL_MISMATCH`, `DANGLING_INTERCONNECT`, `INVALID_POLARITY`）。
- `geometry.check_via_layout`：增加 pad≥hole、antipad≥pad 校验；请求 pad/antipad 间距但对象缺少对应直径时抛 `ValueError`；板边净空按任意简单多边形距离计算。
- `optimization.optimize_via_array`：候选含不可行点（约束过滤可观察）；Pareto 目标为 `total_loss_w, footprint_area_m2, n_vias`，权重 0.45/0.35/0.20；铜体积仅报告不参与目标。
- `solvers.femm.run_mesh_convergence(coupon, out_dir, mesh_sizes_m, rel_tol)`：返回 `mesh_converged`、`levels[]`、`relative_change_two_finest`；KCL 残差 ≠ 网格收敛。
- `experiments.fitting.evaluate_frozen_model` 返回域覆盖字段；`release_research_model(..., verify_split="verify2", min_domain_coverage=1.0)` 强制 TEST 与 `VERIFY2` 精度门禁及 100% 域内覆盖。
- `experiments.layout_optimization.run_n20_layout_scan`：真实 FEMM DC 2D，固定 Pad 宽 6.5 mm，样本仅存 `split=LAYOUT_SCAN`，禁止进入训练/验证/测试。
- KiCad `run_drc` 返回 `drc_clean`、`violation_count`、`unconnected_count`、`other_report_items_count`；只有 `drc_clean=True` 才表示 DRC 清零（仍非制造放行）。
