# PM-DOS V0.1 模块状态矩阵（M01–M14 + 新增能力）

状态口径：
- **VERIFIED**：本轮在交付版本上实际运行并通过对应测试/检查。
- **VERIFIED_<scope>**：仅在标注范围内验证（例如 L0 解析、DC 2D）。
- **PARTIAL / CONTRACT_ONLY**：部分实现或仅有接口，不冒充完成。
- **UNVERIFIED / NOT_IMPLEMENTED**：未执行或未实现。
- 所有硬件相关结论：**NOT_RELEASED**。

| 模块 | V0.1 实际实现 | 验收状态 | 证据入口 | 未实现/限制 |
|---|---|---|---|---|
| M01 需求与参数中心 | `ProjectSpec/OperatingPoint/Param/Provenance`；BENCHMARK-001 教学假设；工况电流与直流输出电流严格区分 | **VERIFIED_BENCHMARK**；通用 UI 未实现 | `src/planarmag/requirements/benchmark.py`; `projects/BENCHMARK-001/`; 协议测试 | 无自然语言需求解析；无多工况数据库 UI；无拓扑专用校验库 |
| M02 工程知识库 | 结构化 `EngineeringKnowledgeEntry`/`ExtractedKnowledge` 模型；14 条知识、10 条文献蒸馏；Zotero 只读编目 104 条；OpenAlex 检索/DOI 核对工作流 | **VERIFIED_MINIMAL** | `databases/knowledge/*.jsonl`; `artifacts/literature/` | 无独立语义检索服务/向量库；仅 10 篇精读；未做全库全文自动抽取 |
| M03 理论计算引擎 | 铜电阻率温度修正、趋肤深度、过孔面积/单孔 R/并联损耗/最少孔数/孔径反推/电流密度、铜箔截面积/R/宽度反推、变压器基本关系；本轮补齐有限值/正电阻率/整数匝数/严格正系数校验；反推与密度函数支持 `sharing_factor` | **VERIFIED (L0)** | `analytical/`; `tests/test_analytical.py`; `reference_via_point.json` | 未实现磁芯损耗材料库拟合、LLC 增益/工作模态、复杂波形解析；仅基础函数 |
| M04 绕组设计引擎 | `LayerSpec/WindingSpec/ConnectionGraph`；基于真实连接图的检查器：空绕组、缺端子、开路、跨绕组/原副边短路（按声明铜层归属）、短路匝环、并联匝数不一致、反并联极性不一致、极性反向、总匝数不符、标签冲突、非法 turns/polarity | **VERIFIED_CORE_CHECK** | `winding/graph.py`; `tests/test_winding_graph.py` (17 tests) | 未实现自动绕组综合器；未与 LLC 波形/并联合流直接耦合；矩阵变压器生成器未实现 |
| M05 PCB 几何引擎 | 矩形/交错过孔阵列（行列/间距/孔径/孔铜/焊盘/反焊盘）；孔-孔/焊盘/反焊盘/板边（任意简单多边形）规则检查；等宽/渐扩/局部铜颈/分支出线（几何边界校验）；2D 图；FEMM coupon 几何；KiCad 研究板几何 | **VERIFIED_2D_RESEARCH** | `geometry/`; `artifacts/benchmark-001/*.png`; `artifacts/capability/kicad_via_coupon.kicad_pcb` | 无三维预览/STEP/DXF 统一导出；无复杂器件焊盘/SR/电容布局；无高压绝缘几何自动核查 |
| M06 Dowell 分析引擎 | 经典 Dowell 箔片闭式 F_R；层解析 1-D 箔片扩散模型（任意层序/安匝分布，指数缩放基 + 边界层积分，高 Δ 稳定；R_dc 使用输入 ρ）；谐波损耗；频厚扫描；互校 <1e-9 | **VERIFIED_L1** | `solvers/dowell/engine.py`; `tests/test_dowell.py` (8 tests); 24 条 L1 数据 | 仅 1-D 箔片；不覆盖端接、过孔、气隙边缘场、3D/磁芯损耗；平行层电流分配需外部给定 |
| M07 FEMM 2D 仿真引擎 | 真实 FEMM 4.2 电流场 `csolv` 适配器：2D 铜箔+孔电极、逐孔电流、KCL 校核、ρ(T) 联动、节点/单元数记录、网格收敛研究、真实求解 58 个 L2 coupon（46 模型数据 + 12 布局扫描） | **VERIFIED_LIVE_DC_2D** | `solvers/femm/adapter.py`; `artifacts/data_factory/`; `tests/test_femm_integration.py`; `tests/test_femm_studies.py` | FEMM 电流场仅 DC 2D；不计算铜的高频涡流/趋肤/邻近 AC 损耗；无磁芯/漏感场模型；网格收敛仅针对当前 coupon |
| M08 Maxwell 3D 仿真引擎 | PyAEDT 1.9.0 接口探测；`ansysedt.exe` 路径；未执行脚手架脚本；接口契约（A–E 级） | **CONTRACT_ONLY / UNVERIFIED_LIVE** | `solvers/maxwell/adapter.py`; `artifacts/capability/capability_report.json` | 未启动 AEDT、未建 3D 模型、未做 Maxwell 扫描；无 AC 铜损/漏感/寄生电容结果；不得将脚手架当结果 |
| M09 PLECS 系统仿真引擎 | 安装探测 + 只读解析已有 `LLC16K.plecs` 头；接口契约 | **CONTRACT_ONLY / UNVERIFIED_LIVE** | `solvers/plecs/adapter.py`; `capability_report.json` | 未执行 PLECS；未提取真实波形/谐波/电流有效值；无 PLECS-Maxwell 参数回灌 |
| M10 优化决策引擎 | 过孔 L0 枚举（含不可行点）/约束筛选/3 目标 Pareto/透明权重；Dowell 层序比较；N=20 真实 FEMM 排列/节距扫描；基于 GPR 不确定度的主动学习 + 有意域扩展；超域检测 | **VERIFIED_L0_AND_DC_2D_SCOPE** | `optimization/`; `experiments/`; `artifacts/data_factory/`; `tests/test_femm_studies.py` | 无 NSGA-II/贝叶斯优化/多保真度；无热/绝缘/成本完整目标；L0 权重与几何规则为教学假设；主动学习策略仍需空间填充改进 |
| M11 EDA 与制造引擎 | KiCad 10.0.3 无界面板生成/保存/回读 + `kicad-cli` DRC；研究板明确标注；不生成制造发布包 | **VERIFIED_INTERFACE_AND_RESEARCH_BUILD** | `eda/kicad_adapter.py`; `adapters/kicad/`; `artifacts/capability/`; `tests/test_kicad_integration.py` | 未做完整叠层/网络/器件焊盘/DRC 清零；未导出 Gerber/钻孔发布包；不接 Altium/EasyEDA 自动化（既有工具不改动） |
| M12 实验反馈引擎 | `MeasurementResult` 协议；无 L4 数据 | **CONTRACT_ONLY** | `core/models.py` | 未做实测输入、模型校准、误差归因、热成像/效率数据管理 |
| M13 AI 智能体调度中心 | 确定性工作流脚本；`TaskStatus` 枚举；主动学习闭环；无 LLM 代理、无持久化任务状态机/中断恢复 | **PARTIAL / DETERMINISTIC_WORKFLOW_ONLY** | `scripts/`; `core/models.py`; `artifacts/data_factory/` | 无自然语言→结构化任务；无多代理调度；无任务队列/重试/资源限制持久化 |
| M14 项目与报告中心 | BENCHMARK-001 独立项目目录；自动运行报告 Markdown、图表、CSV/JSON、验证记录、交付清单 | **VERIFIED_V01_REPORT** | `projects/BENCHMARK-001/`; `artifacts/V0_1_RUN_REPORT.md`; `artifacts/DELIVERY_MANIFEST.json` | 无 DOCX/PPT 可编辑导出；无多项目 12 kW/16.5 kW 设计版本管理界面 |
| 新增：自主文献学习 | Zotero 只读编目、OpenAlex DOI 核对与 12 组关键词检索、结构化蒸馏、复现 Xie 2026、知识 JSONL | **VERIFIED_MINIMAL_LOOP** | `knowledge/`; `scripts/run_literature_learning.py`; `artifacts/literature/` | 检索结果尚未批量精读；未集成全文语义检索；无定时增量任务 |
| 新增：仿真数据工厂 | SQLite 结构化 run/sample/model/active_round；L1 Dowell 24 条 + L2 FEMM DC 58 条（46 模型数据 + 12 布局扫描）；失败也入库；检索 API/CLI；网格收敛与 N=20 布局扫描 | **VERIFIED_DC_2D_AND_L1** | `experiments/store.py`; `factory.py`; `layout_optimization.py`; `databases/simulation_factory.sqlite` | 无 Maxwell/PLECS 数据；无 Parquet 导出；无后台调度/恢复队列 |
| 新增：物理模型拟合与版本 | `R_ideal*K(x)`；ridge/quadratic/GPR/bootstrap；分组 FIT/VAL/TEST + VERIFY-A + 未触碰 VERIFY2；域覆盖 100% 门禁；状态与回退；v001/v002 `CANDIDATE`，v003 `RELEASED_RESEARCH` | **VERIFIED_RESEARCH_SURROGATE** | `experiments/fitting.py`; `models.py`; `artifacts/models/via-coupon-kgeom-dc/`; tests | 仅固定几何域 DC coupon（d/plating/L/inlet/pad/copper 未作为域变量）；无 XGBoost/NN/多保真度；非制造放行 |
| 新增：主动学习接口 | 实际执行 1 轮（6 次真实 FEMM）：不确定度/低预测损耗/LCB 三类选择 + 排除 TEST 族/已模拟点 + 多样性；再训练 v002 并独立验证 | **VERIFIED_DC_2D_SCOPE** | `experiments/active_learning.py`; `artifacts/data_factory/femm_active/` | 本轮候选集中在节距 1.0 mm；缺少计算资源配额/暂停恢复；采样式需下一轮改进 |
