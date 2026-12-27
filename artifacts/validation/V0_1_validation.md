# PM-DOS V0.1 validation summary

- Overall (executed V0.1 scope): **VERIFIED_FOR_V0.1_EXECUTED_SCOPE_WITH_EXPLICIT_UNVERIFIED_ITEMS**
- Hardware / manufacturing release: **NOT_RELEASED**
- Tests: 63 ran, skipped 0, OK=True

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| V01-01 | 本机工具/版本/接口与已有资源检查 | VERIFIED | artifacts/capability/capability_report.json |
| V01-02 | 独立 Git 项目及基础目录 | VERIFIED | PlanarMag-Design-OS/.git; pyproject.toml; src/planarmag |
| V01-03 | 统一数据模型与 JSON Schema | VERIFIED | schemas/index.json; tests/test_protocol_models.py (15 objects validated) |
| V01-04 | 基础理论计算引擎（过孔/铜箔/趋肤深度/温度/变压器关系） | VERIFIED | artifacts/benchmark-001/reference_via_point.json; tests/test_analytical.py |
| V01-05 | 绕组串并联关系描述与检查 | VERIFIED | src/planarmag/winding/graph.py; tests/test_winding_graph.py (9 fault/valid tests) |
| V01-06 | 参数化铜箔出线与过孔阵列几何 + 2D 工程图 | VERIFIED | artifacts/benchmark-001/copper_exit_variants.png; recommended_via_layout.png; tests/test_geometry.py |
| V01-07 | 过孔孔径/孔数/损耗扫描 + 多目标筛选 | VERIFIED_L0_ONLY | artifacts/benchmark-001/via_diameter_plating_table.csv; via_optimization_candidates.csv; via_pareto_front.csv |
| V01-08 | Dowell 模型实现、层序筛选与交叉校验 | VERIFIED_L1_ONLY | tests/test_dowell.py; artifacts/benchmark-001/dowell_sequence_screen.csv |
| V01-09 | 真实外部求解器自动调用（FEMM 2D 直流电流场，26+ 次真实求解） | VERIFIED | databases/simulation_factory.sqlite; artifacts/capability/femm_probe; tests/test_femm_integration.py |
| V01-10 | Maxwell / PLECS / KiCad 接口能力检查 | VERIFIED_WITH_UNVERIFIED_LIVE_RUNS | KiCad live build/DRC verified; Maxwell/PyAEDT interface detected but live 3D not executed; PLECS installed but not executed; see capability_report.json |
| V01-11 | 文献检索/编目/知识蒸馏/复现工作流 | VERIFIED | databases/literature/catalog.jsonl; databases/knowledge/*.jsonl; artifacts/literature/reproduction_xie2026.md (REPRODUCED) |
| V01-12 | Simulation Data Factory + SQLite 结构化检索 | VERIFIED | databases/simulation_factory.sqlite; data_factory_summary.json; tests/test_data_factory.py |
| V01-13 | 物理修正拟合、分组独立测试、未触碰验证、门禁和版本回滚 | VERIFIED_RESEARCH_SURROGATE | artifacts/models/via-coupon-kgeom-dc/v002/evaluation_verification; artifacts/models/.../evaluation_verify.json; tests/test_data_factory.py |
| V01-14 | 主动学习真实闭环（选择→FEMM→入库→重训→再验证） | VERIFIED_DC_2D_SCOPE | artifacts/data_factory/femm_active; artifacts/data_factory/data_factory_summary.json |
| V01-15 | 自动测试与验收脚本 | VERIFIED | artifacts/test_log.txt; ran=63, skipped=0 |
| V01-16 | 第一份实际运行报告与快速使用说明 | VERIFIED | artifacts/V0_1_RUN_REPORT.md; README.md |
| V01-17 | Maxwell 3D 实跑、PLECS 实跑、实验校准、AC 涡流损耗、制造放行 | UNVERIFIED_NOT_IMPLEMENTED | explicitly out of V0.1 executed scope; no results fabricated |

## Explicitly UNVERIFIED / not implemented

- Maxwell 3D live simulation / 3D AC copper loss / leakage / capacitance scan
- PLECS system simulation and real converter waveform extraction
- FEMM AC eddy-current winding loss (FEMM current-flow used here is DC 2D only)
- L4 measurements, thermal calibration, insulation/partial-discharge/EMC and hardware release
- KiCad manufacturing release (research coupon DRC is not clean and is not released)
- Literature: full-text distillation beyond curated 10 records; remaining catalog entries are CATALOGED only
