# 模块接口规范（V0.1–V0.1.8）

所有模块通过 `planarmag.core.models` 中的协议对象或 SQLite 表交换数据。内部 SI；CLI/报告可用工程单位。每个入口必须有明确输入、输出、单位、异常/失败语义。下表中的“状态”对应 `docs/architecture/status_matrix.md`；`schema_version` 仍为 `0.1.0`，版本增补只做向后兼容扩展。

> 当前口径（V0.1.8）：本文档保留 M01–M14 稳定协议与接口章节，并在文末按版本追加“增补契约”。硬件与制造状态始终为 **NOT_RELEASED**；FEMM 2-D AC 探针、Maxwell 3-D 简化 coupon、L0/L1 解析模块、L4 导入校验与 PLECS 波形解析均为研究/软件级证据，不等同于生产级 AC/热/绝缘/EMC 模型、PLECS 仿真成功、实验验证或制造放行。

## 通用失败语义

- 输入不合法/越界：抛出 `ValueError`（计算函数）或 `pydantic.ValidationError`（协议对象）。
- 外部求解器失败：不伪造结果；在数据库写入 `status=FAILED, converged=0` 的 run；向调用方返回/抛出真实错误信息。
- 可用性缺失：返回 `status=BLOCKED/UNVERIFIED` 的结构化能力报告，或测试 `skip`（仅限依赖外部授权的集成测试）。
- 模型超域：不返回“可用设计值”，返回 `FALLBACK_TO_SIMULATION` 标记。
- 未验证数据边界：L4 导入记录恒标 `UNVERIFIED_L4_IMPORT`；PLECS 波形解析仅返回 `SYNTHETIC_ONLY`/`PARSED_UNVERIFIED`；两者都不构成求解/实验验证或硬件放行依据。

## M01 需求与参数中心

- 输入：项目需求、运行工况（自然语言/表格/API → `ProjectSpec`、`OperatingPoint`）。
- 输出：带单位与 `Provenance` 的 `Param`；`OperatingPoint.phase_currents_rms_a` 明确区分各绕组/孔组电流。
- V0.1：`benchmark_project_spec()`, `benchmark_operating_point()`；`Param.value/unit/provenance` 为必填。
- 扩展点：增加拓扑专用 validator；接入 PLECS/实测波形填充 `phase_currents_rms_a`。

## M02 工程知识库

- 输入：文献元数据、全文片段、人工蒸馏、验证结果。
- 输出：`LiteratureRecord`（编目）、`ExtractedKnowledge`（精读）、`EngineeringKnowledgeEntry`（规则/公式，含 assumptions/limitations/source/validation_status）。
- V0.1：Zotero 只读导出、OpenAlex DOI/检索、10 条蒸馏、14 条知识条目。
- V0.1.4–V0.1.6：`datasets/literature/curated_benchmark_points_v01{4,5,6}.jsonl` 累计 30 条回原页核对基准（23 个来源，按 URL/标题/PDF 哈希计），全部 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`/`CURATED_NOT_REPRODUCED`；`artifacts/validation/curated_benchmark_reproduction_v016.json` 对其中 v014/v015 的 20 条给出 2 条 `REPRODUCED_L0`（Fineline 单孔 193 K/W、TI 261 K/W）、1 条 `UNIT_SANITY_ONLY`（Dixon 3F35）、17 条分类为不可直接复现（v016 新增 10 条不在该次复现范围）；`external_benchmark_usability_v016.json` 把 114 条外部参考分为 3 条 L0 精确/17 条近似 R_dc/91 条不可计算/3 条仅输入。以上均不是设计规则。
- 禁止：未读全文却标记 `FULLTEXT_READ`；把单篇论文结果自动标为通用规则；把外部参考、OA 片段（`UNVERIFIED_SNIPPET_NOT_CURATED`）或未复现基准当作已验证设计数据。

## M03 理论计算引擎

- 输入/输出均为 SI（`m, m^2, Hz, A, V, W, ohm, K`）。
- `analytical.conductor`: `copper_resistivity`, `skin_depth`, `via_barrel_area`, `via_dc_resistance`, `parallel_via_loss`, `min_vias_for_loss`, `required_via_diameter`, `min_vias_for_current_density`, `foil_cross_section`, `foil_dc_resistance`, `foil_current_density`, `required_foil_width`, `via_point`。
- `analytical.transformer`: `turns_ratio`, `flux_density_sine_rms`, `flux_density_square_rms`, `magnetizing_inductance`, `core_loss_steinmetz`, `llc_resonant_frequency_hz`。
- `analytical.core_loss`（V0.1.2）: `volumetric_loss_steinmetz`, `core_loss_w`, `steinmetz_k_to_igse_ki`, `igse_volumetric_loss`, `igse_core_loss_w`, `fit_steinmetz`；无内置材料参数。
- `analytical.eddy`（V0.1.3）: `slab_ac_resistance_factor`, `slab_impedance_per_square`, `slab_dc_resistance_ohm`（1-D 平板参考，单面/双面场约定见公式文档 §11.1）。
- `analytical.core_materials`（V0.1.4–V0.1.5）: `load_steinmetz_records`, `find_steinmetz_records`, `steinmetz_loss_density`；读取 41 条/10 材料厂商来源 Steinmetz 数据集，必须显式给出材料与温度、无默认材料；越界默认抛 `ValueError`，仅显式 `allow_extrapolation=True` 才外推并写入 warnings；Ferroxcube 多项式温度界 `[-40, 200] °C` 为**实现方保守默认**（非厂商声明，可由记录字段 `temperature_range_c` 覆盖）；对 3C98 区间重叠、3F36 1 Hz 缺口/单点延伸段、3F4 B 下界推断给出显式警告。
- V0.1.6 新增 L0/L1 研究级解析模块（不是求解器或实验证据，也不代表热/绝缘/EMC 验证）：
  - `analytical.thermal`: `plane_wall_thermal_resistance`, `rectangular_pillar_thermal_resistance`, `cylindrical_radial_thermal_resistance`, `via_barrel_thermal_resistance`, `via_sleeve_thermal_resistance`, `thermal_resistance_series/parallel`, `solve_thermal_network_1d` 等；稳态 1-D 导热与调用者给定线性热阻网络，无内置材料常数，不含对流/辐射/接触热阻/扩散热阻/瞬态/各向异性/孔间热耦合，未做实验校准。
  - `analytical.llc`: `llc_fha_tank_parameters`, `llc_fha_ac_load_resistance_ohm`, `llc_fha_input_fundamental_peak_v`, `llc_fha_gain_complex`, `llc_fha_point`, `llc_fha_sweep`；理想 LLC 基波近似（FHA），仅筛选/趋势参考，不是 PLECS 波形复现、时域收敛仿真、效率/损耗模型或设计放行。
  - `analytical.loss_budget`: `compute_loss_budget`（及箔/过孔/铜排分项）；聚合 Dowell 型 1-D 铜箔损耗（L1）、显式材料经典 Steinmetz 磁芯损耗（L0）与集总 DC 过孔/铜排 `I²R`（L0）；严格 SI 输入校验、域界默认拒绝（仅显式 `allow_extrapolation=True` 外推并记录原因）；不含热、绝缘、EMC、端接/气隙边缘场、3-D 邻近效应或非正弦波形。
- 异常：非正/非有限输入 → `ValueError`；反推无解 → `ValueError`；材料/温度/频率越界按上述规则拒绝或显式外推。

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
- V0.1.2 起 `solvers/dowell/engine.py` 另含层解析 1-D 箔片扩散模型（任意层序/安匝分布、指数缩放基 + 边界层积分），并由 `analytical/loss_budget.py` 调用 `foil_layer_sequence_loss`；仍为 1-D 筛选，不覆盖端接、过孔、气隙边缘场、3-D 或磁芯损耗。

## M07 FEMM 2D 适配器

- 输入：`FemmViaCoupon`（行/列/节距/孔径/孔铜/孔长/入口长度/铜层宽/边距/铜厚/pattern/电流/电阻率/网格/精度/弧分段角）。
- 输出：`solve_via_coupon(...) -> dict` 并写 `*.fec/*.anc/*.json`。关键输出：`status`, `converged`, `metrics`（`p_sheet_w`, `r_sheet_eff_ohm`, `geometry_factor_sheet`, `geometry_factor_total`, `sharing_factor`, `kcl_via_residual_rel`, `via_current_min/max/mean_a`, `via_current_density_mean/max`, ...）, `via_currents_a`, `analytical`, `settings`, `limitations`。
- 会话复用：`FemmSession` 上下文管理器，一次批量扫描复用 FEMM 进程；跨进程文件锁避免并发写冲突。
- 物理限制（默认适配器/数据工厂）：0 Hz 直流、2D 平面、固定 0 V 孔壁电极、解析叠加孔壁电阻；默认 L2 DC 数据与 v003 代理目标仅来自该模型，不得宣称 AC/3D 能力。
- 路径：FEMM 原生文件写入对非 ASCII 路径不稳定，适配器在 ASCII 暂存目录求解后复制到项目 Unicode 路径。
- 研究扩展（与默认 DC 适配器及训练数据隔离）：
  - `solvers/femm/coupled.py`（V0.1.2–V0.1.3）：opt-in 多端口片导纳矩阵 + 串联集总 `R_b` 原型，覆盖全部 12 个 N=20 布局及最佳布局两档网格敏感性；仍为 0 Hz、2-D、等温、集总 `R_b`，其 `K_geom/S` 不得与固定 0 V 代理目标混用或混入训练集。
  - `solvers/femm/ac_probe.py` 与 `scripts/run_femm_ac_*.py`（V0.1.3–V0.1.6）：孤立 2-D 平面 AC 磁学研究 coupon（单箔、双箔、4 层 block/interleaved、铜/空气网格、空气盒、1 MHz、20/60/100 °C 温度扫描）；无磁芯、窗口、过孔、端接、3-D 或自热；不是生产级 AC 适配器，也不得进入 L2 DC 训练集或代理目标。

## M08 Maxwell 适配器（契约）

- 输入：`GeometrySpec`, `MaterialSpec`, `OperatingPoint`, `SimulationSpec`。
- 输出：`SimulationResult`（几何/材料/工况版本、求解器/版本、设置、网格、频率、收敛、原始产物哈希）。
- 必须支持分级：A 理想绕组；B 铜箔叠层；C 出线+过孔；D 完整端接/功率连接；E 电磁热联合；AC 铜损/电感矩阵/寄生电容可由不同求解器完成。当前真实求解仅覆盖简化 coupon（单铜块/双箔/2via 双层铜），未实现完整分级或完整绕组/磁芯/端接模型。
- 状态（V0.1.6）：
  - `solvers/maxwell/adapter.py`：`build_eddy_current_model()` 仅显式调用时建模、**永不调用 `analyze`**，不产生求解结果；`write_unverified_maxwell_script()` 脚手架不纳入流水线结果。
  - `artifacts/maxwell_v012/`：单铜块 1/10/100/400 kHz 真实 AEDT 求解为 `UNVERIFIED_LIVE`（有限宽 3-D 边缘效应超过 1-D slab 20% 后验；同截面 FEMM 2-D AC 交叉验证 +4.11%/+0.37% 支持该解释）；双铜箔 100/400 kHz 在运行期 20% 后验内 `VERIFIED_LIVE`，但校验器默认 15% 容差会 FAIL；`artifacts/validation/maxwell_validation_summary.json` 整体仍为 `FAILED`（如实保留）。
  - `artifacts/maxwell_via3d/via3d_live_summary.json`（V0.1.4）：2via 双层铜 100 kHz 真实求解 `UNVERIFIED_LIVE`（单频/单网格、无 DC 锚点；`R_dc_naive` 非验证）。
  - `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`（V0.1.5）：多频/两档网格 campaign `FAILED`（3 个必需 case 在 `analyze` 失败，仅可选 `100k_coarse_repro` 精确复现 V0.1.4；独立校验器 `artifacts/validation/maxwell_via_validation_summary.json` 判 `FAILED`）；只读历史证据。
  - `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`（V0.1.6）：同一 2via 双层铜简化 coupon 经 `--resume-from` 完成，状态 `VERIFIED_LIVE_BENCHMARK`（400 kHz coarse/fine R_ac=2.561313/2.561307 mΩ、100 kHz fine=2.415684 mΩ；网格变化 −0.0267%/−0.00026%；频率趋势 +6.000%/+6.028%；独立校验器 `artifacts/validation/maxwell_via_validation_v016_summary.json` 为 `VERIFIED`）；首轮 partial `artifacts/maxwell_via3d_validation_v016/`（2 solved + 1 人工清理干扰导致的 construct failure）保留只读、不得隐藏；可选 `100k_coarse_repro` 因预算跳过。验证范围仅限该简化 coupon，不可外推到其他几何/N=20/设计放行。
  - `planar3d_runner.py`/`artifacts/maxwell_planar3d_plan.json` 与 `via_anchor_plan.py`/`artifacts/maxwell_via_anchor_plan_v016.json` 均为 dry-run 计划（全部 `executed=False`）；DC 锚点/端子功率平衡尚未实跑。未实现生产级 Maxwell 模型/完整绕组结果。

## M09 PLECS 适配器（契约）

- 输入：运行工况、Lm/Lr/Cr/变比/寄生 R_ac 等；输出：工况电流/电压波形、各绕组 RMS、谐波、ZVS 条件、损耗。
- 运行记录必须包含模型哈希、PLECS 版本、步长/求解器、终止时间与日志哈希。
- 状态（V0.1.6）：
  - 安装探测 PLECS 4.7.5；`artifacts/plecs_llc16k_structure.json`（`scripts/extract_plecs_model_structure.py`）仅为只读静态结构解析（95 组件/70 连接/201 参数），不是仿真结果；源 `LLC16K.plecs` SHA-256 未变。
  - V0.1.5：端口 1080 监听；`plecs.get` 收到 HTTP 200 应用层 fault（证明 RPC 传输可达）；对唯一改名临时副本 `plecs.load`/`plecs.close` 成功；两次有界 `plecs.simulate`（75 s 完整窗口、45 s 局部 5 ms 窗口）均被服务端 `-34000 Simulation exceeded maximum runtime` 中止，无波形（`live_simulation_executed=false`）。
  - V0.1.6：用户授权唯一一次 600 s 长预算尝试，`simulate` 601.128 s 后仍服务端 `-34000` 超时，无波形，状态 `FAILED/UNVERIFIED`（`artifacts/plecs_live/llc_sim_run_long_v016.json`）；临时副本已哈希清理、源模型未变；未改注册表/首选项、未终止用户 PLECS 进程。
  - `solvers/plecs/waveform_analysis.py`（V0.1.6）：纯离线波形解析/统计/谐波（THD）/梯形能量一致性工具，输出状态仅 `SYNTHETIC_ONLY` 或 `PARSED_UNVERIFIED`；仓库无真实 PLECS 波形，不能据此宣称 LLC 波形/损耗/稳态/ZVS 或物理验证成功。
  - 不要盲目增加超时；先调查模型 CScript/MaxStep 或真正有界的 `SolverOpts.TimeSpan`，任何真实调用须显式授权并有界。

## M10 优化与代理模型

- `optimize_via_array(...) -> {optimization_result: OptimizationResult, candidates, objective_keys, weights}`；
- 约束：`loss_ok`、`drc_geometry_ok`；`feasible = both`；
- Pareto 定义：所有目标最小化，非支配；权重在结果中明示；不是唯一设计决策。
- 数据驱动：见 `docs/workflows/literature_and_data_factory.md`；模型只在域内给研究参考，超域回退真实仿真。
- 数据与模型现状（V0.1.6）：SQLite 共 82 样本（L1_DOWELL 24 + L2_FEMM_2D 58，含 12 个 `LAYOUT_SCAN`）；L3=0、L4=0；v001/v002 `CANDIDATE`；v003 `RELEASED_RESEARCH` 仅适用于固定几何/材料参数的 2-D DC 固定 0 V coupon `K_geom`，不适用于 AC/耦合/热/3-D 或制造决策；无 AC/L3/多保真代理。
- **KI-14 OPEN/HIGH（V0.1.6）**：`artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json` 状态 `FAILED`——未见退化族 `r1_staggered` 被 v003 特征域与原始参数域判为域内且会被使用，但真实 FEMM 相对误差 +4.44%/+4.73%（超过 2% 预注册容限；对照 2×4 rect −0.03%）；模型与 DB 未改、未重训。门禁修复并独立复验前，不得将 v003 用于该联合特征/输入类别；V0.1.5 `ood_family_check_v015.json` 对 r4_staggered 的正确拒绝仅覆盖单族。

## M11 EDA（KiCad）

- `probe_kicad()`；`export_via_array_board(vias, out_pcb, label, ...)`；`run_drc(pcb_path, report_path)`。
- 输出研究板明确带 `NOT FOR FABRICATION` 标注；`export_via_array_board` 只做几何/连通研究，不等于完整 PCB 工程。V0.1.2 研究 coupon 的真实 KiCad 10.0.3 DRC 为 0 违规/0 未连接（`drc_clean=True`），但仍是研究样板。
- 不修改已有 KiCad/EasyEDA/Altium 工程与内核；不自动发布 Gerber/钻孔制造包。
- V0.1.6：M11 无新增制造能力；仍仅研究 coupon 与 DRC 记录（0 违规/0 未连接 ≠ 制造放行）。

## M12 实验反馈（协议）

- `MeasurementResult` 包含 `conditions`, `values`, `uncertainties`, `units`, `raw_artifacts`, `provenance`。
- 必须保留原始数据，不允许通过修改实测数据使模型/仿真“吻合”。
- V0.1.6 新增 `experiments/l4_measurements.py`：`L4MeasurementRecord`（复用并可转换为 `MeasurementResult`）、`validate_l4_record`, `load_l4_records`, `parse_l4_text`, `compare_l4_to_reference`；执行严格 SI/单位换算、k=1 不确定度、原始文件 SHA-256/相对路径、禁止宿主绝对路径与重复键等校验；导入记录恒为 `UNVERIFIED_L4_IMPORT`；对比仅计算误差与不确定度区间覆盖（观察性），不校准、不重训、不提升模型、不放行硬件。
- 实测数据现状：SQLite L4 样本=0；`artifacts/workflows/l4_measurement_intake_example_v016.json` 明确为合成示例（`SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`），不是实测；`docs/workflows/l4_validation_plan_v015.md` 仅为未执行计划。尚未实现真实实验数据采集/校准/误差归因或热/绝缘/EMC 实验。

## M13 编排

- `TaskStatus = PENDING/RUNNING/PASSED/FAILED/BLOCKED/REVIEW_REQUIRED`。
- V0.1–V0.1.6 由确定性脚本承担编排（`scripts/run_*.py`、`scripts/validate_*.py`、`scripts/assess_*.py` 等）；V0.1.6 子代理可核验记录 `artifacts/validation/subagent_audit_v016.json` 由 V01-19 动态读取；未实现持久化任务表、断点恢复、资源配额与运行时 LLM 智能体调度。
- 扩展点：将 `runs`/`active_rounds` 与任务表关联，增加 job 状态机与重试上限。

## M14 项目与报告

- BENCHMARK-001 目录：`projects/BENCHMARK-001/{project_spec.json, operating_point.json}`；
- 报告：`artifacts/V0_1_RUN_REPORT.md`、CSV/JSON/PNG、验证 JSON、交付清单 SHA-256 与自校验记录 `artifacts/validation/delivery_manifest_verification.json`、独立只读审计 `artifacts/validation/independent_audit.json`。
- V0.1.6 动态口径：`scripts/build_report.py` 动态计算 V01-01..20 与已知问题 KI-01..05、KI-14（当前 19 VERIFIED / 0 FAILED / 1 UNVERIFIED，KI-02/03/05/14 OPEN，硬件 `NOT_RELEASED`）；`artifacts/test_log.txt` 记录完整 1635 测试（13 skipped，均为 opt-in live FEMM）；离线 CI 子集 67 模块/1526 测试（保存日志口径，托管 CI 结果需推送后确认）；交付清单当前 696 文件（基于工作树字节，跨平台行尾需注意）；`scripts/run_ci_checks.py` 与 `scripts/audit_delivery.py` 保持分离。任何代码/文档/数据变更后须重新生成报告、验证、清单并重跑独立审计。
- 未实现：多项目设计版本树、DOCX/PPT 自动导出、仿真/实验对比仪表板（L4=0，无实测对比数据）。

## V0.1.6 增补契约（Maxwell 2via 简化 coupon 基准、FEMM AC 扩展、解析模块与 L4 导入；向后兼容）

- `scripts/run_maxwell_via_validation.py --resume-from ... --execute` → `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`：同一 2via 双层铜简化 coupon 的 100/400 kHz 两档网格真实 AEDT 求解，状态 `VERIFIED_LIVE_BENCHMARK`；`scripts/validate_maxwell_via_results.py` 独立校验 `artifacts/validation/maxwell_via_validation_v016_summary.json` 为 `VERIFIED`。首轮 partial `artifacts/maxwell_via3d_validation_v016/` 保留只读；`artifacts/maxwell_via_anchor_plan_v016.json` 为 dry-run 计划（`executed=False`）；无焊盘/反焊盘/磁芯/热/完整绕组，不是生产级模型或制造放行。
- FEMM 2-D AC 研究扩展（孤立 coupon，非生产 AC 适配器/训练数据）：`artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json`（4 层铜/空气网格）、`two_foil_convergence_v016.json`（双箔网格/空气盒收敛）、`foil_1mhz_v016.json`（1 MHz 单箔）、`temperature_sweep_v016.json`（20/60/100 °C 等温线性 ρ(T)，无自热）；`artifacts/validation/dowell_vs_femm_multilayer_v016.json` 为 6 case/24 层离线对照（固定几何；FEMM 低于 Dowell 的物理解释仍为推断）。
- 新解析/校验模块（见 M03/M12/M09 与对应测试）：`analytical/thermal.py`（55 测试，`artifacts/analytical/thermal_examples_v016.json`）、`analytical/llc.py`（24 测试，`llc_fha_examples_v016.json`）、`analytical/loss_budget.py`（32 测试，`loss_budget_examples_v016.json` 6 例含 2 外推/3 拒绝）、`experiments/l4_measurements.py`（69 测试，合成示例 `artifacts/workflows/l4_measurement_intake_example_v016.json`，真实 L4=0）、`solvers/plecs/waveform_analysis.py`（63 测试，仅 `SYNTHETIC_ONLY`/`PARSED_UNVERIFIED`）。全部为 L0/L1 或导入/解析工具，不是求解器/实验证据，也不代表热/绝缘/EMC 验证成功。
- v003 独立未见族检查：`scripts/run_v003_independent_family_v016.py` → `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json` 状态 `FAILED`，暴露域内门禁漏洞 **KI-14 OPEN/HIGH**（详见 M10）；模型/DB 未改未重训。
- PLECS：用户授权 600 s 长尝试 `artifacts/plecs_live/llc_sim_run_long_v016.json` 仍服务端 `-34000` 超时、无波形（`FAILED/UNVERIFIED`），详见 M09。
- 文献/外部数据：`datasets/literature/curated_benchmark_points_v016.jsonl` 追加 10 条（合计 30 条/23 来源，全部 `CURATED_NOT_REPRODUCED`）；`artifacts/validation/curated_benchmark_reproduction_v016.json` 对 v014/v015 的 20 条基准给出 2 `REPRODUCED_L0`/1 `UNIT_SANITY_ONLY`/17 不可直接复现（v016 新增 10 条不在该次复现范围）；`artifacts/validation/external_benchmark_usability_v016.json` 对 114 条外部参考分类为 3 精确/17 近似 R_dc/91 不可计算/3 仅输入；`scripts/validate_datasets.py` 当前覆盖 26 文件/912 记录/0 failures/84 warnings（仅模式/溯源校验）。
- 测试/报告/清理：完整测试 1635（13 skipped）；离线 CI 子集 67 模块/1526 测试；交付清单 696 文件；V0.1.6 实际 raw/temp 清理 1,628,296,671 B（约 1.63 GB，逐文件 SHA-256 清单）。硬件与制造仍 `NOT_RELEASED`。

## V0.1.5 增补契约（Maxwell via 失败记录、FEMM AC 研究扩展、核心材料边界与外部数据；向后兼容）

- `scripts/run_maxwell_via_validation.py` → `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`：真实 AEDT 2via 多频/两档网格 campaign `FAILED`（3 个必需 case 在 `analyze` 失败；可选 `100k_coarse_repro` 精确复现 V0.1.4 R_ac=2.416328138 mΩ）；`scripts/validate_maxwell_via_results.py` 判 `artifacts/validation/maxwell_via_validation_summary.json` 整体 `FAILED`（V0.1.4 `UNVERIFIED_LIVE`、V0.1.5 `FAILED`）；只读历史证据，后由 V0.1.6 补跑完成（见 V0.1.6 增补）。`planar3d_runner.py`/`artifacts/maxwell_planar3d_plan.json` 仍仅 dry-run。
- FEMM 2-D AC 研究（孤立 coupon，非生产 AC 适配器/训练数据）：`artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json`（`VERIFIED_LIVE_AC_2D_TWO_FOIL`）、`mesh_convergence_v015.json`、`multilayer_scan_v015.json`、`airbox_sensitivity_v015.json`；`artifacts/validation/ac_model_comparison_v015.json`、`dowell_vs_femm_ac_scan_v015.json`（4 匹配点 max 4.105%/mean 2.488%，50 不可比对显式排除；18 点固定网格观察）。`ood_family_check_v015.json` 对 r4_staggered 正确拒绝仅覆盖单族。
- `analytical/core_materials.py` 边界修复：Ferroxcube 温度多项式实现方默认边界 `[-40, 200] °C`（非厂商声明，可被记录字段 `temperature_range_c` 覆盖）；3C98 overlap、3F36 1 Hz 缺口/单点延伸段、3F4 B 下界推断显式警告；`artifacts/analytical/core_loss_examples_v015.json` 6 例（3 域内/2 外推/1 拒绝）。物理精度仍未实验校准。
- `datasets/literature/curated_benchmark_points_v015.jsonl` 追加 10 条（合计 20 条/16 来源，按 URL/标题/PDF 哈希计，全部 `CURATED_NOT_REPRODUCED`）；`oa_benchmark_extracts_v015.jsonl` 为 48 条未整理片段（`UNVERIFIED_SNIPPET_NOT_CURATED`）；`datasets/external/planar3d_benchmarks_v015.json` 为 114 条 `UNVERIFIED_EXTERNAL_REFERENCE`（仅 4 个宽松许可仓库，无 GPL/无许可/CC-BY 复制）；数据集校验 25 文件/902 记录/0 failures/84 warnings。
- `scripts/run_plecs_llc_sim.py` 有界实跑尝试：端口监听、`plecs.get` 返回应用层 fault（传输可达）、唯一改名临时副本 `load`/`close` 成功；`simulate` 75 s/45 s 两次服务端 `-34000` 超时、无波形（`FAILED/UNVERIFIED`）；`artifacts/plecs_live/llc_sim_plan_v015.json` 为 dry-run；源模型/注册表/首选项未改。`docs/workflows/l4_validation_plan_v015.md` 仅为 L4 低能量验证计划（未执行，样件 `NOT_RELEASED`）。

## V0.1.4 增补契约（交叉验证、过孔实跑与材料注册；向后兼容）

- `scripts/run_ac_crosscheck.py` → `artifacts/maxwell_v012/ac_crosscheck_femm2d.json`：同截面 5×0.5 mm 的 FEMM 2-D AC（100/400 kHz）与 Maxwell 3-D 单铜板对比、1-D 参考、KCL/功率/网格/深度检查、29.8 MB raw 清理记录；记录型 `record_type=auxiliary_probe_record`，不改变现有 Maxwell 记录状态。
- `scripts/run_maxwell_via_live.py`（配合 `via3d_runner.py`）→ `artifacts/maxwell_via3d/via3d_live_summary.json/.md`：2via 双层铜 coupon 真实 AEDT 求解（默认 dry-run，`--execute` 才启动；checkpoint、timebox、`raw_cleanup` SHA-256 清单）；V0.1.4 时结果为 100 kHz `UNVERIFIED_LIVE`（单频/单网格、无直流锚点），原始 268.3 MB 工程已删除且无 AEDT 残留（后续 V0.1.5 `FAILED`、V0.1.6 完成状态见增补）。
- `scripts/run_femm_ac_foil_scan.py` → `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json/.md`：18 组 2-D 单铜箔 AC 扫描（w 5/10/20 mm、t 0.1/0.35/0.5 mm、100/400 kHz），含每 case R_dc/R_ac/R_ac_R_dc、双面/单面 1-D 偏差、节点/单元、清理清单；数据呈“越宽 R_ac/R_dc 越高”，预设反向假设记录为 false。`tests/test_femm_ac_probe.py` 的产物目录断言允许 `foil_scan_v014.*`。
- `analytical/core_materials.py`：`load_steinmetz_records()`、`find_steinmetz_records()`、`steinmetz_loss_density(...)`；显式 `material`+`temperature_c`、无默认材料；范围缺失不作为覆盖、越界默认 `ValueError`、`allow_extrapolation=True` 才外推并 warnings；`k_source` 区分厂商/换算/温度多项式/工具反推；不修改数据集。
- `datasets/literature/curated_benchmark_points_v014.jsonl`：10 条人工回原页复核基准点（`CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`/`CURATED_NOT_REPRODUCED`），含 value/value_si、conditions、quote≤300、pdf_sha256、page；不得当已验证设计规则。`scripts/validate_datasets.py` 在 V0.1.4 时覆盖 14 文件/717 记录/0 failures（V0.1.6 当前为 26 文件/912 记录/0 failures/84 warnings）。
- `docs/reviews/v013_progress_audit.md`：V0.1.3 独立只读进度审计（主观成熟度约 20–25%；证据基础设施 60–70%；物理/多物理 10–15%）；V0.1.4 项目已针对其最高优先级建议完成交叉验证与 2via 实跑，但审计文档保持原始 V0.1.3 快照不改写。

## V0.1.3 增补契约（真实求解与数据采集；向后兼容）

- `solvers/maxwell/live_benchmark.py`：独立 CLI（`--model A|B` 等），真实调用 AEDT 2026 R1 `EddyCurrent`（运行期 `AC Magnetic`）；输出紧凑 JSON 含 geometry/setup/solve（`analyze_returned/is_solved/solve_s`）、adaptive pass/mesh 统计、原始 SolidLoss、R_ac/R_dc、1-D 参考（双面/单面）、postchecks、raw_cleanup 清单。临时工程必须位于仓库外临时目录（`<TEMP>/...`）并于哈希/大小入 JSON 后删除；绝不把未求解或后验失败标为 VERIFIED_LIVE。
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
- `solvers/maxwell/adapter.py`：`probe_maxwell(deep=False)`、`check_eddy_current_api()`、`minimal_eddy_current_config()`、`eddy_current_api_plan()`、`build_eddy_current_model()`；导入模块为 `ansys.aedt.core`；`build_eddy_current_model` 永不调用 `analyze`；只有真实求解且后验通过才可标 `VERIFIED_LIVE`（V0.1.2 时未发生；后续真实求解状态见 V0.1.4–V0.1.6 增补）。
- `solvers/plecs/adapter.py`：`probe_plecs()`、`probe_plecs_rpc_config()`、`call_plecs_rpc(..., allow_network_call=False)`；默认不联网；仅 localhost；`live_simulation_executed` 在获得真实仿真结果前保持 False（V0.1.5/V0.1.6 的 simulate 尝试均超时无波形）。
- `experiments/active_learning.py`：`collect_heldout_families()`、`filter_candidate_pool_by_heldout()`、`effective_feature_scale()`；`select_active_batch` 动态排除 TEST/VERIFY/VERIFY2 族，输出 `excluded_heldout_families`、`family_coverage`、`selected_by_family/pitch`、`shortfall`；无域内候选返回明确空批次。
- `scripts/build_report.py`：`discover_delivery_files()` 全量交付树清单（排除 `artifacts/archive/**`、manifest 自身、`delivery_manifest_verification.json`、`independent_audit.json` 及缓存）；V01-01..20 与 KI 列表全动态计算（V0.1.2 时为 KI-01..13；V0.1.6 当前为 KI-01..05、KI-14）；`scripts/audit_delivery.py` 独立只读审计（DB/重复/FEMM 原始哈希/KCL/模型门禁/清单/DRC）；`scripts/run_ci_checks.py` 离线子集（V0.1.2 时为 15 模块/202 测试；V0.1.6 当前为 67 模块/1526 测试，GitHub Actions 使用同一脚本，实际计数以保存日志为准）。
- KiCad `kicad_adapter.export_via_array_board`：新 builder 同网络 F.Cu/B.Cu 走线、SMD 入口焊盘、板框按铜/丝印净空自动外扩；V0.1.2 研究板真实 DRC 0 违规/0 未连接、`drc_clean=True`，仍标 NOT FOR FABRICATION 且不生成制造包。

## V0.1.8 增补契约（向后兼容）

- `experiments.domain`：joint-feature support schema 2.0 兼容 v0.1.7 1.0 块；新增 `observed_patterns`/`pattern_support`/`discrete_support_available`/`constraints`/`active_rules` 与结果字段 `joint_feature_active_rules`/`joint_feature_constraints`；规则含 `unobserved_discrete_pattern`、`degenerate_staggered_joint_feature`、`unobserved_interaction_regime`、可选 `require_exact_pattern_n_rows`（默认关以保持 r3_staggered TEST/VERIFY2 覆盖 1.0）；拒绝时 `in_domain=False`、`decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`、`fallback_to_real_simulation=True`。仅门禁拒识，不改 v003/DB/历史评估。
- 隔离 v004 候选（`artifacts/models/via-coupon-kgeom-dc/v004_candidate/`）：`CANDIDATE_RESEARCH_ONLY`，不写主 DB、不晋级、不替换 v003；特征为物理启发 `staggered_effective=staggered*I(n_rows>=2)`；输出仅研究记录。多族 FEMM 检查/独立候选均为 observation-only/research-only，不得用于发布/回滚/设计。
- Maxwell DC/端子/方案：`scripts/run_maxwell_via_dc_v018.py` 受管内存门槛≥5GB，状态 `BLOCKED` 时无 R_dc/无求解结果；`check_maxwell_terminal_balance_v018.py` 对缺失端子证据返回 `INSUFFICIENT_TERMINAL_EVIDENCE`/`UNVERIFIED`（不猜填）；`plan_maxwell_winding_core_v018.py` 全部 `executed=False`。
- PLECS：`signal_mapping_v018.json` 为只读结构映射（7 列数值互证/46 列结构零一致），不调用 RPC/不改模型；`runtime_strategy_v018.json` 仅规划/估算；0.2 ms 局部窗口仍 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，完整窗口/稳态/收敛未验证。
- 加固模块向后兼容：`loss_budget`/`llc` 极端输入转 `ValueError`、有限输出；`waveform_analysis` 新增可选 `allow_external_waveform_csv=False`/`include_fundamental_phase=False`/`coherence_tol`，CSV summary 引用默认限制在 base_dir/源目录、拒绝越界/UNC/符号链接、非有限派生/重复 JSON key/非法 CSV 数字拒绝；`l4_measurements` 默认 `preflight`（`formal_acceptance=False`），`strict=True` 需 `archive_root` 且 raw 校验通过，合成记录默认隔离仅显式 demo 转换且非实测标记；`thermal`/`thermal_dynamic` 绝对温度>0K、溢出/下溢/刚性边界拒绝或确定性重试。
- 研究原型/数据：`analytical/insulation_emc.py` 全部输入显式、无默认材料/标准限值/合规结论；`artifacts/workflows/l4_package_template_v018.*` 为空白模板（`TEMPLATE_NOT_MEASUREMENT`，无加电/真实 L4=0）；`artifacts/data_factory/ac_coupled_research_v018/` 为独立 research-only 数据集（不混 L2 DC/不训练）；耦合布局候选 `UNVERIFIED_RESEARCH_ONLY` 未过发布门。

## V0.1.7 增补契约（向后兼容）

- `experiments.domain`：新增 `build_joint_feature_support` / `normalize_joint_feature_support` / `resolve_joint_feature_support` / `check_joint_feature_support`；`combine_domains(feature_domain, raw_check, joint_check=None)`、`evaluate_domain(..., joint_feature_support=None, meta=None)` 兼容扩展。未联合支持的退化 `staggered=1, n_rows<=1` 返回 `joint_feature_in_domain=false`、原因码 `degenerate_staggered_joint_feature`、`decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`、`fallback_to_real_simulation=true`；旧 metadata 无新字段时从训练 `params`/8-D 训练矩阵推断；缺失支持数据保守拒绝。仅门禁拒识，不改变 v003 模型/DB/官方评估。
- `analytical.thermal_dynamic`：`thermal_time_constant_s`、`steady_state_temperature_rise_k`、`step_response_temperature_rise_k`、`step_response_temperature_k`、`time_to_temperature_rise_fraction_s`、`time_to_temperature_rise_k`、`half_life_s`、`pulse_energy_j`、`pulse_temperature_rise_k`、`PowerSegment`、`PiecewiseThermalResponse`、`simulate_piecewise_constant_power`、`piecewise_power_temperature_rise_k`、`via_array_thermal_resistance`、`series_parallel_thermal_resistance`。SI 严格校验、无默认材料/几何/热容；仅单节点线性恒物性，非实测/FEA/L4；超出定义功率历史拒绝外推。
- `analytical.system_budget` + `scripts/run_llc_fha_budget_v017.py`：理想 LLC FHA 工作点 → 显式 L0/L1 损耗预算 → 显式 1-D 热网络示例；输入几何/材料/热阻须显式或可追溯，域外/缺失/容性场景拒绝并给警告；示例为 `RESEARCH_ONLY_NOT_RELEASED`，不调用 PLECS/FEMM/Maxwell，不回代谐振腔。
- `experiments` 数据记录：`domain_gate_hardening_v017.json`（离线门禁重放，`hardware_status=NOT_RELEASED`）、`additional_heldout_check_v017.json`（5 点真实 FEMM 观察，非官方 VERIFY2，不得用于晋级/回滚/DB 发布）。
- Maxwell 低频脚本 `scripts/run_maxwell_via_lowfreq_v017.py`：与 V0.1.4 coarse 几何/网格一致，仅 100 Hz 必需 + 可选 1 kHz，受管 ≤700 s；输出状态 `UNVERIFIED_LIVE`（100 Hz EddyCurrent 准直流锚点，`is_certified_rdc=false`，非 DC Conduction）；独立校验只读 `ARTIFACT_CONSISTENT`。
- PLECS：V0.1.7 记录 `llc_sim_run_local_v017.json` / `llc_sim_local_summary_v017.json` 为 `SolverOpts.TimeSpan=0.0002 s` 的局部窗口（`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`、`partial_window=true`）；返回数据 1001×53，Plain 信号无名，不得外推稳态/损耗/热/应力/放行；脚本兼容字段 `solver_opts_timespan_field_sent/s`。
- 分析记录：`artifacts/validation/{curated_benchmark_reproduction,fbw_external_trends,maxwell_via_v016_audit}_v017.json` / `maxwell_via_v016_audit.json`、`artifacts/benchmark-001/n20_coupled_temperature_v017.json` 均为离线/只读/外部记录，不改变 L4=0 与 `NOT_RELEASED`；FBW 为 `UNVERIFIED_EXTERNAL_REFERENCE`。

## V0.1.1 增补契约（向后兼容）

- `analytical.conductor`：所有公共函数拒绝 NaN/Inf/非正电阻率；`copper_resistivity` 检查线性模型仍为正；`required_via_diameter` 与 `min_vias_for_current_density` 支持 `sharing_factor`；`via_point` 的 `loss_budget_w` 校验。
- `winding.check_winding_graph`：空绕组、缺端子、非法字段均失败；短路/并联/标签冲突按实际声明层与图结构分类（新增码 `EMPTY_WINDING`, `MISSING_TERMINAL`, `PARALLEL_POLARITY_MISMATCH`, `WINDING_LABEL_MISMATCH`, `DANGLING_INTERCONNECT`, `INVALID_POLARITY`）。
- `geometry.check_via_layout`：增加 pad≥hole、antipad≥pad 校验；请求 pad/antipad 间距但对象缺少对应直径时抛 `ValueError`；板边净空按任意简单多边形距离计算。
- `optimization.optimize_via_array`：候选含不可行点（约束过滤可观察）；Pareto 目标为 `total_loss_w, footprint_area_m2, n_vias`，权重 0.45/0.35/0.20；铜体积仅报告不参与目标。
- `solvers.femm.run_mesh_convergence(coupon, out_dir, mesh_sizes_m, rel_tol)`：返回 `mesh_converged`、`levels[]`、`relative_change_two_finest`；KCL 残差 ≠ 网格收敛。
- `experiments.fitting.evaluate_frozen_model` 返回域覆盖字段；`release_research_model(..., verify_split="verify2", min_domain_coverage=1.0)` 强制 TEST 与 `VERIFY2` 精度门禁及 100% 域内覆盖。
- `experiments.layout_optimization.run_n20_layout_scan`：真实 FEMM DC 2D，固定 Pad 宽 6.5 mm，样本仅存 `split=LAYOUT_SCAN`，禁止进入训练/验证/测试。
- KiCad `run_drc` 返回 `drc_clean`、`violation_count`、`unconnected_count`、`other_report_items_count`；只有 `drc_clean=True` 才表示 DRC 清零（仍非制造放行）。
