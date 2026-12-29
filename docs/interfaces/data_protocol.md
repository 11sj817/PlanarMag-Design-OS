# 统一数据协议（V0.1.7 增补；核心协议 schema_version 0.1.0 未变）

代码源：`src/planarmag/core/models.py`；JSON Schema：`schemas/`（由 `scripts/export_schemas.py` 生成）。`schema_version = "0.1.0"`。

## 1. 通用约定

- **内部单位**：SI（m, m², Hz, A, V, W, Ω, K/°C 明确标注）。字段名尽量用 `_m`, `_m2`, `_hz`, `_a`, `_v`, `_w`, `_ohm`；工程单位只在展示/表头/设计向量中出现，如 `pitch_x_mm`, `plating_um`。
- **Provenance**：`source_kind ∈ {MANUFACTURER_CONFIRMED, PAPER_EXPERIMENT, PAPER_SIMULATION, THEORY, ENGINEERING_ASSUMPTION, PENDING_VALIDATION, CALCULATED, SIMULATION, MEASUREMENT}`，`source_ref`, `version`, `validation_status`, `note`。
- **Param**：`{value, unit, provenance, description?}`；核心输入参数必须通过 Param 或等价结构携带单位与来源。
- **对象 ID**：`project_id`, `design_id`, `operating_point_id`, `simulation_id`, `result_id`, 以及 run/sample/model/version；`SimulationResult` 必须引用 `geometry_id`, `material_id`, `operating_point_id` 与 `simulation_id`。
- **标准化序列化**：`canonical_json` 排序键、紧凑分隔符；哈希 `sha256(canonical_json(obj))` 用于去重/血缘。

## 2. 15 个核心协议对象

| 对象 | 关键字段（节选） | 说明 |
|---|---|---|
| `ProjectSpec` | project_id, design_id, topology, requirements{Param}, constraints{Param}, tags | 需求、约束、项目标识 |
| `OperatingPoint` | operating_point_id, frequency_hz, voltages/power, phase_currents_rms_a{str:float}, provenance | 运行工况；电流按绕组/孔组 |
| `MaterialSpec` | material_id, kind, properties{Param}, provenance | 铜/铁氧体/介质等 |
| `CoreSpec` | core_id, shape, material_id, Ae_m2, le_m, Ve_m3, gap_m, parameters | 磁芯几何 |
| `StackupSpec` | stackup_id, layer_count, layers[LayerSpec], board_thickness_m | 层数一致性校验 |
| `WindingSpec` | winding_id, side, topology, expected_turns, expected_polarity, terminal_a/b, layers[LayerSpec] | 期望电气关系 |
| `ConnectionGraph` | graph_id, windings[], nodes[], edges[], excitations[] | 实际连接关系；M04 输入 |
| `GeometrySpec` | geometry_id, version, copper_polygons[], vias[], cutouts[], board_outline_m[], parameters | 与求解器无关的几何 |
| `TerminationSpec` | termination_id, winding_id, net, style, geometry_ref, copper_polygon_ids, via_ids, constraints | 出线与端接定义 |
| `ViaSpec` | via_id, net, x_m, y_m, finished_diameter_m, plating_thickness_m, barrel_length_m, pad/antipad, row/col, connected_layers | 单孔完整几何/网络 |
| `SimulationSpec` | simulation_id, tier, solver, version, geometry/material/op IDs, settings, mesh, convergence | 求解前的完整设置 |
| `SimulationResult` | result_id, simulation_id, tier, solver, status, converged, metrics/units, raw, artifacts[] | 求解后的可追溯结果 |
| `OptimizationResult` | optimization_id, objective_names, candidates[], selected[], method, evidence_tier | 候选、目标、约束满足、证据层级 |
| `MeasurementResult` | measurement_id, sample_id, conditions, values, uncertainties, raw_artifacts | 实验与不确定度 |
| `ValidationReport` | validation_id, target_id, overall_status, checks[] | 软件/流程验收（非硬件放行） |

## 3. 知识/文献协议对象（`knowledge/models.py`）

- `LiteratureRecord`：Zotero key、title、authors、year、venue、DOI、abstract、collections、tags、attachments(path/exists/size/sha256)、fulltext_available、evidence_status、research_topics。
- `ExtractedKnowledge`：对象、结构、几何/材料参数、频率/激励、公式、仿真/实验/边界条件、原始结果、图表说明、适用范围、局限、复现程度、页码/章节、证据类型与状态。
- `EngineeringKnowledgeEntry`：陈述、公式、变量、假设、局限、单位、适用范围、来源/DOI、证据类型、验证状态、关联模块、版本。
- `ReproductionResult`：输入、本地/论文输出、比较、差异、误差来源、状态、产物。

## 4. 数据层级与证据

| Tier | 含义 | V0.1 数据 |
|---|---|---|
| `L0_THEORY` | 理论/解析 | 过孔/铜箔 L0、Dowell 理论对照、优化筛选 |
| `L1_DOWELL` | Dowell 层解析 1-D | 24 条 L1 样本（F_R） |
| `L2_FEMM_2D` | FEMM 2-D 电流场 | 58 条 DC coupon 样本（46 模型数据：20 初始 + 6 主动 + 5 VERIFY + 10 域扩展 + 5 独立 VERIFY2；另 12 条 LAYOUT_SCAN 工程研究不进入模型） |
| `L3_MAXWELL_3D` | Maxwell 3-D | 0（未执行） |
| `L4_EXPERIMENT` | 实测 | 0（未提供） |

FEMM 结果必须附带 `physics = "DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically"`，禁止混入 AC 训练集。默认 L2 数据集与 v003 代理模型目标 K_geom 采用固定 0 V 孔电极近似；`solvers/femm/coupled.py` 的多端口+串联 R_b 耦合结果保存于 `artifacts/data_factory/femm_coupled_probe/`，属独立探针，不得与固定 0 V K_geom 混用。

L0/L1 新增数据：Steinmetz/iGSE 核心损耗（仅合成参数测试，无真实材料数据）与螺旋几何/绕组综合仅作为确定性工具/单元测试，不写入 L2 训练集。

## 5. SQLite 仿真数据库（`databases/simulation_factory.sqlite`，user_version=1）

```sql
runs(run_id PK, project_id, tier, solver, solver_version, physics, status, converged,
     geometry_version, material_version, operating_point_version, geometry_hash,
     settings_json, mesh_json, source, artifact_dir, created_at)
samples(sample_id PK, run_id FK, tier, solver, target_name, target_value, target_unit,
        features_json, params_json, group_id, split, source, created_at)
models(model_id, version, target_name, model_type, status, metrics_json,
       validation_json, data_hash, artifact_dir, notes, created_at, updated_at,
       PRIMARY KEY(model_id, version))
active_rounds(round_id PK, target_name, model_id, model_version, acquisition,
              budget, selected_json, status, created_at)
```

- `split ∈ {FIT, VAL, TEST, VERIFY, VERIFY2, LAYOUT_SCAN, UNASSIGNED}`；`group_id` 为几何族（如 `r3_staggered`）。`LAYOUT_SCAN` 仅用于排列工程研究，禁止进入模型训练/验证/测试；`UNASSIGNED` 当前为 24 条 L1 Dowell 数据。
- **物理去重（V0.1.2）**：`run_femm_job` 按完整几何+材料+温度参数签名拒绝跨 split 重复设计（`allow_duplicate=True` 仅用于显式审计）；V0.1.2 重建后 VERIFY2 为 5 个独立 `r3_staggered` 设计（含 3×4 staggered 1.2×1.0 mm 新点），跨 split 物理重复组数为 0。
- **适用域（V0.1.2）**：模型 metadata 含 `raw_param_domain`（12 个原始几何/材料/温度参数的训练 min/max）与 `applicability_domain.feature_*`；评估同时检查 8 维特征域与原始参数域，输出 `applicability.raw_param_in_domain/raw_param_outside/feature_in_domain/in_domain`。旧模型缺 `raw_param_domain` 时由 `training_sample_ids` 重算。
- `models.validation_json` 中保存 TEST 域覆盖、`verify_evaluation` / `verify2_evaluation` 的逐点预测、指标与适用域结果；`RELEASED_RESEARCH` 要求 TEST 与 `VERIFY2` 均通过精度门禁且域内覆盖率 100%。
- 历史保护：`run_simulation_factory.py --fresh` 默认先将旧 DB、模型目录和 data_factory 输出移动到 `artifacts/archive/<UTC>_fresh/`，并写 `archive_manifest.json`（逐文件 SHA-256）；`artifacts/validation/subagent_audit.json` 记录 20 个并行子代理启动/返回；`independent_audit.json` 由独立脚本生成（不纳入 manifest 递归）。
- **V0.1.3 新数据协议**：
  - `datasets/**/*.jsonl|json` 为紧凑文献/公开参考/磁芯参数数据，字段遵循 `datasets/SCHEMA.md`：外部记录必须有来源 URL/DOI、retrieved_at、许可证/用途（WARN 级）与核验状态；`UNVERIFIED_SNIPPET_NOT_CURATED` 片段不得作为已验证设计数值；外部样例使用 provenance wrapper。
  - `artifacts/maxwell_v012/*.json`：真实 Maxwell 3D 结果（几何/材料/设置/频率、solve 标志、mesh/adaptive pass、原始 SolidLoss、参考对比、postchecks、`raw_cleanup` 哈希清单）；求解成功不等于基准验证通过，状态可为 `VERIFIED_LIVE`/`UNVERIFIED_LIVE`。
  - `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`：FEMM 2-D AC 探针（复电路 V/I、损耗、网格噪声、校验、raw 清理清单）；仅单铜箔 `VERIFIED_LIVE_AC`。
  - `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json`：全 12 布局耦合结果；`n20_mesh_sensitivity.json`：最佳布局两档网格；`artifacts/plecs_llc16k_structure.json`：PLECS 模型只读结构，不是仿真结果；`artifacts/plecs_live/probe_summary.json`：RPC 端口探测（BLOCKED/UNVERIFIED）。
  - 大体积原始求解文件（`.aedt/.aedtresults/.fem/.ans/.fec/.anc` 临时、PDF、下载文件）不进入仓库：先写 `raw_cleanup_manifest`（相对路径、size、SHA-256），再删除；`artifacts/archive/**` 现有历史快照不自动清理；已有 tracked V0.1/V0.1.2 FEMM 原始 `.fec/.anc` 保留。
  - **V0.1.4**：`artifacts/maxwell_v012/ac_crosscheck_femm2d.json`（同截面 FEMM 2-D AC 交叉验证，auxiliary_probe_record）；`artifacts/maxwell_via3d/via3d_live_summary.json`（2via 100 kHz 真实求解，`UNVERIFIED_LIVE`，临时 268.3 MB 清理）；`artifacts/data_factory/femm_ac_probe/foil_scan_v014.json`（18 组单箔 2-D AC 扫描，临时 49.2 MB 清理）；`datasets/literature/curated_benchmark_points_v014.jsonl`（10 条人工回原页复核基准，`source_type` 本地 Zotero/DOI、`curated` 状态）。所有新文件按同一 provenance/清理/验证规则处理。
  - **V0.1.5–V0.1.7 增补（向后兼容）**：`artifacts/maxwell_via3d_validation*`、`artifacts/maxwell_via3d_lowfreq_v017/`（低频锚点 `UNVERIFIED_LIVE`，非认证 R_dc）；FEMM AC `*_v014..v017.json` 研究探针（`VERIFIED_LIVE_AC*` 仅自身 2-D 范围，不混入 L2 DC）；`artifacts/plecs_live/llc_sim_*_v015..v017.json`（包含 V0.1.7 局部窗口 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`；非稳态、不可用于损耗/热/放行）；`experiments/l4_measurements.py` 的 `L4MeasurementRecord` 扩展校验（导入恒为 `UNVERIFIED_L4_IMPORT`，真实 L4=0）；模型评估 `applicability` 增补 `joint_feature_in_domain/outside/support/decisions/fallback_to_real_simulation/warnings`，旧 metadata 无字段时从训练行推断，未联合支持的退化 `staggered=1, n_rows<=1` 返回 `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`（KI-14 门禁加固，未改 v003 历史评估文件）；`analysis` 记录（curated reproduction/FBW/N=20/Maxwell audit）为离线/只读/`UNVERIFIED_EXTERNAL_REFERENCE`，不改变证据等级。
  - **V0.1.8 增补（向后兼容）**：`domain.py` joint-feature support schema 2.0（离散 pattern/退化与活跃交互区间/可选严格精确单元；旧 1.0 兼容）；隔离 v004 候选目录 `artifacts/models/via-coupon-kgeom-dc/v004_candidate/`（`CANDIDATE_RESEARCH_ONLY`，不入主 DB）；Maxwell DC `BLOCKED` 记录、端子证据缺口审计、dry-run 方案均不产生求解数据；PLECS `signal_mapping_v018.json`/`runtime_strategy_v018.json` 为只读离线记录（无新波形/RPC）；`loss_budget/llc/waveform_analysis/l4_measurements/thermal` 边界加固保持旧字段/签名兼容（L4 新增 `formal_acceptance`/预检状态，合成记录默认隔离）；`artifacts/data_factory/ac_coupled_research_v018/` 为独立 research-only 数据集（`usage/evidence_tier` 显式，不混 L2 DC/不训练）；L4 模板 `TEMPLATE_NOT_MEASUREMENT` 禁止作为真实记录导入。
- 结构化检索：`SimulationStore.search_samples(target_name, tier, solver, project_id, param_filters, feature_filters)`；过滤器支持等值或 `[min,max]`，走 SQLite `json_extract`。
- 模型状态：`CANDIDATE`, `RELEASED_RESEARCH`, `SUPERSEDED`（以及未来 `REJECTED` 等）；`RELEASED_RESEARCH` 不等于制造放行。

## 6. 版本与兼容

- 新增可选字段：保持 `schema_version` 或按次版本演进；旧 JSON 应仍可加载（Pydantic 默认值）。
- 删除/改义字段：必须递增 schema 版本，更新 `schemas/`，并提供转换说明/脚本与测试。
- 数据库结构变更：递增 `PRAGMA user_version`，保留历史数据；模型目录追加新版本而不覆盖旧版本。
