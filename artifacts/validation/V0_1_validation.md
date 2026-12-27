# PM-DOS V0.1.1 validation summary

- Overall (executed scope): **VERIFIED_FOR_EXECUTED_SCOPE_WITH_EXPLICIT_UNVERIFIED_ITEMS**
- Hardware / manufacturing release: **NOT_RELEASED**
- Tests: 82 ran, skipped 0, OK=True

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| V01-01 | 本机工具/版本/接口与已有资源检查（只读） | VERIFIED | artifacts/capability/capability_report.json |
| V01-02 | 独立 Git 项目及基础目录 | VERIFIED | PlanarMag-Design-OS/.git; pyproject.toml; src/planarmag |
| V01-03 | 15 个统一协议对象 + JSON Schema | VERIFIED | schemas/index.json; tests/test_protocol_models.py |
| V01-04 | L0 理论引擎（公式、单位、输入校验、温度耦合、反推） | VERIFIED | artifacts/benchmark-001/reference_via_point.json; tests/test_analytical.py |
| V01-05 | 绕组连接图检查（开路/短路环/极性/并联/标签/非法字段） | VERIFIED | tests/test_winding_graph.py (17 tests); src/planarmag/winding/graph.py |
| V01-06 | 参数化过孔阵列、出线几何、DRC 辅助与 2D 图 | VERIFIED | artifacts/benchmark-001/*.png; artifacts/benchmark-001/copper_exit_variants.json; tests/test_geometry.py |
| V01-07 | 过孔扫描与多目标 L0 筛选（含约束淘汰、3 目标 Pareto） | VERIFIED_L0_ONLY | artifacts/benchmark-001/via_optimization_candidates.csv; via_pareto_front.csv; optimization_result.json |
| V01-08 | Dowell 1-D 闭式 + 层解析（高 Δ 稳定、ρ 一致、谐波/扫描） | VERIFIED_L1_ONLY | tests/test_dowell.py (8 tests); artifacts/benchmark-001/dowell_sequence_screen.csv |
| V01-09 | 真实外部求解器：FEMM 2D DC 电流场 58 个 L2 运行（46 模型数据 + 12 布局扫描） | VERIFIED | databases/simulation_factory.sqlite; artifacts/data_factory/; tests/test_femm_integration.py |
| V01-10 | Maxwell/PLECS/KiCad 接口检查（不把接口存在当求解成功） | VERIFIED_WITH_UNVERIFIED_LIVE_RUNS | KiCad headless build+DRC executed (DRC not clean: 25 violations/18 unconnected); Maxwell/PyAEDT interface detected, live solve NOT executed; PLECS installed, not executed |
| V01-11 | 文献检索/编目/知识蒸馏/复现工作流 | VERIFIED | databases/literature/catalog.jsonl; databases/knowledge/*.jsonl; artifacts/literature/reproduction_xie2026.md (REPRODUCED) |
| V01-12 | Simulation Data Factory + SQLite 结构化检索 | VERIFIED | databases/simulation_factory.sqlite; artifacts/data_factory/data_factory_summary.json; tests/test_data_factory.py |
| V01-13 | 物理修正拟合、分组 TEST、未触碰 VERIFY2、域覆盖门禁、模型版本/回滚 | VERIFIED_RESEARCH_SURROGATE | artifacts/models/via-coupon-kgeom-dc/v003/evaluation.json; evaluation_verify2.json; artifacts/models/.../v001,v002 remain CANDIDATE |
| V01-14 | 主动学习闭环 + 有意域扩展（真实 FEMM 入库→重训→独立验证） | VERIFIED_DC_2D_SCOPE | artifacts/data_factory/femm_active; femm_domain_expansion; artifacts/data_factory/data_factory_summary.json |
| V01-15 | FEMM 网格收敛研究与节点/单元统计 | VERIFIED_DC_2D_SCOPE | artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json; tests/test_femm_integration.py; tests/test_femm_studies.py |
| V01-16 | BENCHMARK-001 N=20 真实 FEMM DC 2D 排列/节距扫描 | VERIFIED_DC_2D_SCOPE | artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json; tests/test_femm_studies.py |
| V01-17 | 自动测试与验收证据 | VERIFIED | artifacts/test_log.txt; ran=82, skipped=0 |
| V01-18 | 实际运行报告、验证记录与哈希自校验交付清单 | VERIFIED | artifacts/V0_1_RUN_REPORT.md; artifacts/validation/V0_1_validation.json; artifacts/DELIVERY_MANIFEST.json; artifacts/validation/delivery_manifest_verification.json |
| V01-19 | 20 个只读子代理审计/学习并整合关键修复 | VERIFIED_READONLY_AUDIT_INTEGRATED | artifacts/V0_1_RUN_REPORT.md section 7; docs/architecture/status_matrix.md |
| V01-20 | Maxwell 3D/涡流实跑、PLECS 实跑、L4 实验校准、AC 涡流损耗、制造放行 | UNVERIFIED_NOT_IMPLEMENTED | explicitly out of executed scope; no results fabricated |

## Explicitly UNVERIFIED / not implemented

- Maxwell 3D / eddy-current live solve and 3D scan
- PLECS system simulation and real LLC waveform extraction
- FEMM AC eddy-current winding loss (FEMM current-flow is DC 2-D only)
- L4 measurements, thermal calibration, insulation/partial-discharge/EMC and hardware release
- KiCad manufacturing release (research coupon DRC is not clean; no Gerber/drill release package)
- Independent unseen geometry family beyond r3_staggered for VERIFY2; TEST and VERIFY2 share family but use disjoint parameters and neither is used for fitting/selection
- Literature full-text distillation beyond 10 curated records; remaining catalog records are CATALOGED only
