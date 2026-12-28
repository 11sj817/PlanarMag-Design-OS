# PM-DOS V0.1.5 validation summary

- Generated (UTC): 2026-12-28T13:04:30+00:00
- Version: pyproject=0.1.5; __init__=0.1.5; consistent=True
- Overall (executed scope): **VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS**
- Hardware / manufacturing release: **NOT_RELEASED**
- Checks: VERIFIED=19, FAILED=0, UNVERIFIED=1
- Tests: available=True, ran=1090, skipped=9, OK=True, status=VERIFIED, complete_format=True, reason=none
- Open known issues: KI-02, KI-03, KI-05

| ID | Requirement | Status | Measured | Evidence |
|---|---|---|---|---|
| V01-01 | 本机工具/版本/接口与已有资源检查（只读） | VERIFIED | sections_ok=True; femm=VERIFIED_LIVE_CURRENT_FLOW_DC_2D; maxwell=INTERFACE_AVAILABLE_NOT_EXECUTED; plecs=INSTALLED_UNVERIFIED_AUTOMATION; kicad=VERIFIED_LIVE_HEADLESS_BUILD_AND_DRC | artifacts/capability/capability_report.json |
| V01-02 | 独立 Git 项目及基础目录（版本来源一致） | VERIFIED | git=True; pyproject=0.1.5; __init__=0.1.5; consistent=True | .git; pyproject.toml; src/planarmag; src/planarmag/__init__.py |
| V01-03 | 15 个统一协议对象 + JSON Schema | VERIFIED | objects=19; missing=0; invalid=0; tests=VERIFIED | schemas/index.json; tests/test_protocol_models.py |
| V01-04 | L0 理论引擎（公式、单位、输入校验、温度耦合、反推） | VERIFIED | barrel_area=0.02552544 mm2; R_single=1.080647 mOhm; N_min=20; tests=VERIFIED | artifacts/benchmark-001/reference_via_point.json; benchmark_001_summary.json; tests/test_analytical.py; tests/test_benchmark_artifacts.py |
| V01-05 | 绕组连接图检查（开路/短路环/极性/并联/标签/非法字段） | VERIFIED | source=True; tests_defined=17; passed_in_log=17; tests=VERIFIED | src/planarmag/winding/graph.py; tests/test_winding_graph.py |
| V01-06 | 参数化过孔阵列、出线几何、DRC 辅助与 2D 图 | VERIFIED | pngs_ok=5/5; exit_variants=['branch', 'straight', 'straight_neck', 'taper']; tests=VERIFIED | artifacts/benchmark-001/*.png; copper_exit_variants.json; src/planarmag/geometry/; tests/test_geometry.py |
| V01-07 | 过孔扫描与多目标 L0 筛选（含约束淘汰、3 目标 Pareto） | VERIFIED | candidates=81/81; feasible=73; pareto=10; objectives=3; tests=VERIFIED | artifacts/benchmark-001/via_optimization_candidates.csv; via_pareto_front.csv; optimization_result.json |
| V01-08 | Dowell 1-D 闭式 + 层解析（高 Δ 稳定、ρ 一致、谐波/扫描） | VERIFIED | block F_R=1.3508; interleaved F_R=1.0178; lower=True; csv_rows=24; tests=VERIFIED | tests/test_dowell.py; artifacts/benchmark-001/dowell_sequence_screen.csv; benchmark_001_summary.json |
| V01-09 | 真实外部求解器：FEMM 2D DC 电流场（L2 运行、KCL 残差、收敛） | VERIFIED | L2=58 (model=46, layout=12); passed=58; converged=58; maxKCL=8.26e-14; maxIin=0.00e+00; tests=VERIFIED | databases/simulation_factory.sqlite; artifacts/data_factory/; tests/test_femm_integration.py |
| V01-10 | Maxwell/PLECS/KiCad 接口检查与 KiCad 研究板 DRC 如实判定（不把接口存在当求解成功；drc_clean 必须为 True） | VERIFIED | kicad_build_saved=True; drc_clean=True; violations=0; unconnected=0; drc_report_consistent=True; capability maxwell_live=False; capability plecs_live=False; V0.1.5 maxwell_via_validation=FAILED; V0.1.5 plecs_simulate=FAILED; tests=VERIFIED | artifacts/capability/capability_report.json; artifacts/capability/kicad_via_coupon_drc.json; tests/test_kicad_integration.py; artifacts/maxwell_via3d_validation/; artifacts/plecs_live/ |
| V01-11 | 文献检索/编目/知识蒸馏/复现工作流 | VERIFIED | catalog_lines=104; extractions=10; knowledge=14; reproduction=REPRODUCED; comparisons_pass=True; tests=VERIFIED | databases/literature/catalog.jsonl; databases/knowledge/*.jsonl; artifacts/literature/reproduction_xie2026.json; literature_learning_summary.json |
| V01-12 | Simulation Data Factory + SQLite 结构化检索 | VERIFIED | available=True; integrity=ok; samples=82; runs=82; summary_consistent=True; tests=VERIFIED | databases/simulation_factory.sqlite; artifacts/data_factory/data_factory_summary.json; tests/test_data_factory.py |
| V01-13 | 物理修正拟合、分组 TEST、未触碰 VERIFY2、域覆盖门禁、模型版本/回滚 | VERIFIED | statuses={'v001': 'CANDIDATE', 'v002': 'CANDIDATE', 'v003': 'RELEASED_RESEARCH'}; target=v003; TEST n=4 R2=0.9986 MAPE=0.228% cov=1.00; VERIFY2 n=5 R2=0.9892 MAPE=0.595% cov=1.00; model_evidence=VERIFIED; leakage_ok=True; tests=VERIFIED | databases/simulation_factory.sqlite; artifacts/models/**/v003/evaluation.json; evaluation_verify2.json |
| V01-14 | 主动学习闭环 + 有意域扩展（真实 FEMM 入库→重训→独立验证） | VERIFIED | rounds=2; AL=1; expansion=1; issues=[]; tests=VERIFIED | artifacts/data_factory/femm_active; femm_domain_expansion; data_factory_summary.json; databases/simulation_factory.sqlite (active_rounds) |
| V01-15 | FEMM 网格收敛研究与节点/单元统计 | VERIFIED | levels=4; nodes=[4449, 5603, 7756, 12335]; rel_change(recomputed)=3.26916e-05 vs reported=3.26916e-05; tol=0.02; converged=True; db_mesh_complete=58/58; tests=VERIFIED | artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json; tests/test_femm_integration.py; tests/test_femm_studies.py |
| V01-16 | BENCHMARK-001 N=20 真实 FEMM DC 2D 排列/节距扫描 | VERIFIED | candidates=12; passed=12; db_rows=12; maxKCL=4.17e-14; best=femm-layout20-r5c4-rect-p1.0(1.4628); leakage=[]; tests=VERIFIED | artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json; n20_layout_scan.png; tests/test_femm_studies.py |
| V01-17 | 自动测试与验收证据（仅存在且 Ran/OK 格式完整时认作通过） | VERIFIED | available=True; Ran=1090; OK=True; complete_format=True; passed_lines=1081; skipped=9; reason=none | artifacts/test_log.txt |
| V01-18 | 实际运行报告、验证记录与哈希自校验交付清单 | VERIFIED | key_files=628; preexisting_missing=0; post-write SHA-256 verification recorded separately | artifacts/V0_1_RUN_REPORT.md; artifacts/validation/V0_1_validation.json; artifacts/DELIVERY_MANIFEST.json; artifacts/validation/delivery_manifest_verification.json |
| V01-19 | 每轮 20 个并行子代理推进真实求解/数据/审计并由主会话复核整合（需可核验机读记录） | VERIFIED | record=artifacts/validation/subagent_audit_v015.json; launched=20; returned=20; followups=2 | artifacts/validation/subagent_audit_v015.json (machine-readable); docs/architecture/status_matrix.md; report section 7/10b |
| V01-20 | Maxwell 3D/涡流实跑、PLECS 实跑、L4 实验校准、AC 涡流损耗、制造放行 | UNVERIFIED | capability maxwell_live=False; capability plecs_live=False; external maxwell via validation=FAILED; external PLECS simulate=FAILED; L4_samples=0; drc_clean=True; NOT_RELEASED (L4/manufacturing/full-production AC still out of executed scope) | artifacts/capability/capability_report.json; databases/simulation_factory.sqlite; artifacts/maxwell_via3d_validation/; artifacts/plecs_live/; artifacts/data_factory/femm_ac_probe/ |

## Known issues (explicit; never marked fixed without data)

| ID | Status | Severity | Issue | Measured | Note |
|---|---|---|---|---|---|
| KI-01 | CLOSED | INFO | DB 中跨 split 物理重复设计（尚未由数据修复） | {"cross_split_group_count": 0, "duplicate_group_count": 0, "groups": [], "same_target_cross_split_group_count": 0, "train_eval_group_count": 0, "verify2_overlap_group_count": 0, "within_split_group_count": 0} | 仅显式记录，未删除、合并或重新生成任何数据；若跨 split 组数为 0 则为 CLOSED。 |
| KI-02 | OPEN | MEDIUM | VERIFY2 验证集点数与独立性限制（尚未由数据修复） | {"db_test_samples": 4, "db_verify2_samples": 5, "evaluation_predictions": 5, "evaluation_stored_n": 5, "shared_test_verify2_groups": ["r3_staggered"], "small_sample_lt_10": true, "target_version": "v003", "verify2_overlap_duplicate_groups": 0} | VERIFY2 点数偏少、与 TEST 同族或与其它 split 存在物理重复时仅记为已知问题；未重新采样或修改数据。 |
| KI-03 | OPEN | MEDIUM | 历史模型被适用域门禁拒绝（保持 CANDIDATE，未追溯修复） | {"rejected_models": [{"status": "CANDIDATE", "verify2_domain_coverage": 0.2, "verify2_in_domain": 1, "verify2_r2": 0.9974495594352115, "verify2_total": 5, "verify_domain_coverage": 0.0, "verify_in_domain": 0, "verify_r2": 0.9951984050920696, "verify_total": 5, "version": "v002"}]} | 被拒模型保持 CANDIDATE 且未重新训练/改写历史评估；后续新版本不是对旧模型的追溯修复。 |
| KI-04 | CLOSED | INFO | KiCad 研究板 DRC 通过（仍非制造放行） | {"available": true, "drc_clean": true, "error": null, "mismatches": [], "report_consistent": true, "severity_counts": {}, "unconnected_count": 0, "violation_count": 0} | DRC 结果只表示 EDA 规则检查状态；即使 drc_clean=True 也不授权制造放行；未生成制造 Gerber/钻孔发布包，硬件保持 NOT_RELEASED。 |
| KI-05 | OPEN | INFO | v003 适用域仅覆盖固定几何/材料参数与恒定特征（超范围直接拒绝） | {"constant_features": ["inlet_over_width"], "fixed_training_params": {"barrel_length_mm": 1.6, "copper_thickness_um": 35.0, "edge_margin_mm": 1.2, "finished_diameter_mm": 0.3, "inlet_length_mm": 3.0, "pad_width_mm": 4.0, "plating_um": 25.0, "temp_c": 20.0}, "outside_z_limit": 1.0, "target_version": "v003", "training_sample_count": 32, "variable_training_params": {}} | 模型不覆盖固定几何/材料参数（d、孔铜、孔长、inlet、pad 宽、铜厚、温度等）的缩放或改变；V0.1.2 已将原始参数域并入适用域，任何超出训练范围的值直接判域外并必须回退真实仿真。 |

## Explicitly UNVERIFIED / not implemented

- Production-grade Maxwell 3D transformer/full-winding model and calibrated multi-frequency/multi-level-mesh via benchmark (V0.1.5 via validation status=FAILED; required 400 kHz/fine-mesh cases failed in AEDT; only V0.1.4 100 kHz coarse exact reproduction solved)
- PLECS LLC16K system waveform extraction: RPC transport reachable and load/close succeeded, but bounded simulations failed with server maximum-runtime faults (plecs_simulate_status=FAILED, live_simulation_executed=False); no waveform/loss result
- Production AC winding-loss adapter/proxy: FEMM 2-D AC probes, foil/two-foil/multilayer scans and mesh/air-box sensitivity exist as L2 research evidence only; no core/via/3-D/termination integration, no AC/coupled surrogate training
- L4 measurements, thermal calibration, insulation/partial-discharge/EMC and hardware release (L4 samples in DB = 0; hardware release = NOT_RELEASED; V0.1.5 L4 validation plan is documentation only)
- KiCad manufacturing release (research coupon DRC drc_clean=True, violations=0, unconnected=0; no Gerber/drill release package)
- Independent unseen geometry family beyond r3_staggered for VERIFY2; TEST and VERIFY2 share family=['r3_staggered']; VERIFY2 points n=5 (DB=5), VERIFY2-overlap duplicate groups=0
- Literature full-text distillation beyond curated records; remaining catalog records are CATALOGED only; 20 curated benchmarks remain CURATED_NOT_REPRODUCED (1 L0 thermal reproducible, 1 partial sanity, 8 not directly reproducible)

Scope: Only the executed scope of PM-DOS V0.1.5 is assessed from repository evidence; no physical hardware, PCB fabrication, insulation, thermal or 800 V test is qualified. Hardware release status is NOT_RELEASED.
