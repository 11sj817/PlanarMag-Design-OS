# V0.1 最小闭环工作流（阶段一至阶段十对照）

| 阶段 | 标准工作流 | V0.1 实际执行 | 输入 | 输出/通过条件 | 状态 |
|---|---|---|---|---|---|
| 1 | 需求定义与电气参数确认 | BENCHMARK-001 教学假设 + `ProjectSpec/OperatingPoint`；明确 66.64 A 仅为孔组 RMS | 教学假设 | 带 provenance/单位的协议 JSON | **已执行**（仅教学案例） |
| 2 | 理论计算、磁芯/匝数初选 | 过孔/铜箔 L0 计算、孔径反推、宽度初选；变压器关系函数 | BENCHMARK 参数 | 参考点全部通过期望检查；10 组扫描表 | **已执行**（无完整磁芯选型流程） |
| 3 | 候选绕组层序与串并联 | 绕组图检查器 + `winding/synthesis.py` block/interleaved/custom 层序综合与 Dowell 箔层；Dowell 层序对比 | 4P4S / 串并联/单层示例 | 17 绕组图测试 + 24 综合测试通过；L1 层序对比（仅每层 1 匝可转 Dowell） | **部分执行**：拓扑综合已实现；无 LLC 真实波形/几何/绝缘 |
| 4 | Dowell 快速损耗筛选 | 经典 Dowell + 层解析模型 + 24 条 L1 数据 | 8 层箔片示例 | 互校 <1e-9；谐波/扫描测试通过 | **已执行 (L1)** |
| 5 | FEMM 2D 验证 | 真实 FEMM 4.2 电流场 DC coupon（46 模型数据 + 12 布局扫描）；4 档网格/圆弧细化；耦合孔壁电阻全部 12 个 N=20 布局 + 最佳布局两档网格敏感性；真实 FEMM 2-D AC 磁学单铜箔探针（0/100/400 kHz）；V0.1.5：18 组单箔扫描、双铜箔（+1.48%/−3.99% vs Maxwell）、4 档铜网格收敛（0.260%/0.150%）、4 层 block/interleaved（100 kHz F_R 4.978 vs 1.881）、空气盒敏感性（≤0.859%） | `FemmViaCoupon` / `coupled.py` / `ac_probe.py` / `run_femm_ac_*.py` | 58 次 DC 求解全部 PASSED；耦合 S=1.2145–1.5036、0.291–0.361 W（0/12 满足 0.25 W）；AC 探针及扩展均真实求解并各自校验（V0.1.6 4 层网格/双箔/1 MHz/温度；V0.1.7 400 kHz 4 层网格/间隙扫描/1 MHz 3 档/100°C 宽频，均 `VERIFIED_LIVE_AC` 研究 coupon）；raw 分批按哈希清理 | **已执行 (DC 2D + 2D AC 研究探针)**；均非完整 AC 生产模型 |
| 6 | 参数化 PCB 绕组/出线/过孔 | 过孔阵列、等宽/渐扩/铜颈/分支出线多边形、2D 图；矩形/45° 倒角平面螺旋几何 `geometry/spiral.py`；KiCad 研究板 | 几何参数 | 图形/JSON/CSV；几何规则检查；24 螺旋几何测试 | **已执行**（局部过孔/单层螺旋几何，无完整多层绕组版图/圆弧圆角/端接） |
| 7 | Maxwell 3D 端接与绕组优化 | V0.1.3 真实单铜板/双铜箔；V0.1.4 同截面 FEMM 交叉验证（+4.11%/+0.37%）与 2via 100 kHz（`UNVERIFIED_LIVE`）；V0.1.5 多频/多网格首轮失败（保留）；**V0.1.6 内存感知重试 + `--resume-from` 补齐 100/400 kHz 两档网格，简化 2via coupon 达到 `VERIFIED_LIVE_BENCHMARK`**（400 kHz coarse/fine 2.561313/2.561307 mΩ；网格变化 −0.0267%/−0.00026%；频率趋势 +6.000%/+6.028%；可选复现因预算跳过）；**V0.1.7 真实 100 Hz/1 kHz 低频 EddyCurrent 锚点均 SOLVED（100 Hz R_ac=2.386989 mΩ）但仅 `UNVERIFIED_LIVE` 准直流、非认证 R_dc，单粗网格/无低频网格收敛/无端子功率平衡；V0.1.6 2via 独立审计 VERIFIED_SCOPE_OK（46/0/0）** | `live_benchmark.py` / `run_maxwell_via_live.py` / `run_maxwell_via_validation.py` / `run_maxwell_via_lowfreq_v017.py` / `via_anchor_plan.py` / `artifacts/maxwell_via3d_validation_v016_complete/` / `artifacts/maxwell_via3d_lowfreq_v017/` | 完整 campaign 独立校验 VERIFIED；v016 raw 实际删除 1,178,152,129 B；v017 低频锚点 raw 82 文件/536,484,779 B 清理、无残留；仍非完整变压器模型，未做真实 DC Conduction/端子功率平衡 | **部分执行（简化 coupon 基准已验证＋准直流锚点；完整模型未做）** |
| 8 | PLECS 整机验证与工况反馈 | 只读结构提取 LLC16K.plecs；V0.1.5 端口可达、load/close 成功、两次 simulate（75/45 s）超时；V0.1.6 用户授权唯一一次 600 s 长预算 simulate 仍 601.128 s 服务端超时，无波形；新增离线波形分析模块（63 测试，仅合成） **V0.1.7 真正设置 `SolverOpts.TimeSpan=0.2 ms` 后 simulate 15.895 s 返回 1001 点×53 列，但仅为局部启动窗口（`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，非稳态、无收敛/能量/信号映射验证）**；只读诊断确认 45 s 尝试也未设 TimeSpan、推断 CScript Ts=5 ns 等瓶颈 | `run_plecs_live_probe.py` / `run_plecs_llc_sim.py` / `waveform_analysis.py` / `artifacts/plecs_live/{llc_sim_run_long_v016,llc_sim_run_local_v017,llc_sim_local_summary_v017}.json` / `docs/research/plecs_runtime_diagnosis_v017.md` | 源模型哈希未变、临时 v016 243,541 B、v017 580,293 B 清理、未改配置/进程；v016 无波形/损耗 FAILED(timeout)；v017 仅局部窗口 UNVERIFIED，不能用于损耗/热/应力/放行 | **仅取得 0.2 ms 局部启动窗口；完整窗口/稳态未验证**；需评估 CScript/MaxStep 或模型降阶并重新授权 |
| 9 | EDA 工程生成与制造审查 | KiCad 10.0.3 无界面生成研究板并回读 + DRC | 20 孔 coupon | 读回成功；修正同网络走线/入口焊盘/板框/丝印后 **DRC 0 违规 / 0 未连接**（仍为 NOT FOR FABRICATION 研究板） | **能力已执行**；无制造放行 |
| 10 | 实物实验与模型校准 | 无 L4 数据；保留 `MeasurementResult` 协议；V0.1.5 低能量验证计划文档；V0.1.6 L4 导入/校验模块（69 测试，仅合成示例）；V0.1.6 热阻/损耗/LLC FHA 为 L0 解析模块，非实测；V0.1.7 新增瞬态热/过孔阵列、LLC FHA+损耗+显式热网络示例、N=20 等温温度缩放，均非实测/FEA/PLECS | — | 合成/illustrative 示例显式标记非实测；V0.1.6 解析模块审计列 P2/P3 加固项；真实 L4=0；硬件 NOT_RELEASED | **未执行（仅计划/导入校验/L0 工具）** |

## 阶段跳过规则

- 本轮跳过的阶段（7、8、10）在验证记录中标记为 UNVERIFIED，不参与任何放行结论。
- 外部软件未执行不阻止独立模块运行；V0.1 的 L0/L1/L2(FEMM DC)/文献/EDA 能力检查均可独立运行。
- 任何阶段失败都保留真实日志/状态（如 FEMM 失败 run 记为 FAILED），不静默丢弃。

## 本轮数据流/复现顺序

```
scripts/run_v01_benchmark.py        -> artifacts/benchmark-001/*, projects/BENCHMARK-001/*
scripts/run_literature_learning.py  -> databases/literature/*, databases/knowledge/*, artifacts/literature/*
scripts/run_capability_checks.py    -> artifacts/capability/* (含 KiCad DRC / Maxwell/PLECS 只读探测)
scripts/run_simulation_factory.py   -> 先归档旧状态到 artifacts/archive/<UTC>_fresh/；重建 DB/data_factory/models
scripts/assess_n20_loss_budget.py   -> artifacts/benchmark-001/n20_loss_budget_assessment.json（固定 0 V 上界）
scripts/assess_n20_coupled_loss.py  -> artifacts/benchmark-001/n20_coupled_loss_summary.json（耦合探针后处理）
scripts/export_schemas.py           -> schemas/*
python -m unittest discover -s tests -v -> artifacts/test_log.txt（V0.1.8：2477 项，18 项 skipped）
scripts/build_report.py             -> 动态 V01/KI（含 KI-14 门禁加固但仍 OPEN）、报告、validation、全量交付清单 SHA-256（V0.1.7 重新生成）
scripts/audit_delivery.py           -> artifacts/validation/independent_audit.json（独立只读复算）
scripts/run_ci_checks.py            -> 离线 CI 子集（V0.1.8：96 模块 2247 测试，GitHub Actions 同脚本）
scripts/run_all_checks.py           -> 全流程串联（遇失败即停止，不掩盖）

# V0.1.3 数据/求解与清理（多为手动或独立运行，避免每次全量重跑）
scripts/run_coupled_n20_full.py     -> n20_full/n20_coupled_full_summary.json（12 布局；raw 16.18 MB 已清理）
scripts/run_coupled_mesh_sensitivity.py -> n20_mesh_sensitivity.json（raw 3.05 MB 已清理）
python -m planarmag.solvers.femm.ac_probe -> femm_ac_probe/ac_magnetics_probe.json（raw 17.32 MB 已清理）
python -m planarmag.solvers.maxwell.live_benchmark -> artifacts/maxwell_v012/*（raw ~465 MB 已清理）
scripts/validate_maxwell_results.py --slab-tolerance 0.20 -> artifacts/validation/maxwell_validation_summary.json
scripts/validate_datasets.py        -> artifacts/validation/datasets_validation_v013.json（V0.1.8：32 文件/1040 记录/0 failures/97 warnings）
scripts/summarize_new_data.py       -> artifacts/validation/new_data_summary.json/.md
scripts/compact_solver_artifacts.py --audit/--apply -> 临时求解文件哈希清理；规范见 docs/workflows/artifact_retention.md

# V0.1.5 增量（均有紧凑摘要与清理清单；真实求解/联网命令需显式运行）
scripts/run_maxwell_via_validation.py --execute -> artifacts/maxwell_via3d_validation/（真实 campaign FAILED；268.63 MB 清理）
scripts/validate_maxwell_via_results.py         -> artifacts/validation/maxwell_via_validation_summary.json（V0.1.4 UNVERIFIED_LIVE / V0.1.5 FAILED）
scripts/run_femm_ac_two_foil.py / run_femm_ac_mesh_convergence.py / run_femm_ac_multilayer.py / run_femm_ac_airbox_sensitivity.py -> femm_ac_probe/*_v015.json
scripts/run_ood_family_check.py                 -> artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json
scripts/compare_ac_models.py                    -> artifacts/validation/ac_model_comparison_v015.json（4 匹配/50 不可比）
scripts/compare_dowell_femm_scan.py             -> artifacts/validation/dowell_vs_femm_ac_scan_v015.json
scripts/run_core_loss_examples.py               -> artifacts/analytical/core_loss_examples_v015.json/.md
scripts/extract_oa_benchmarks_v015.py           -> datasets/literature/oa_benchmark_*_v015.*（48 片段/6 论文；PDF 清理）
scripts/harvest_planar3d_data_v015.py           -> datasets/external/planar3d*（114 外部参考，4 宽松许可源）
python -m planarmag.solvers.maxwell.planar3d_runner -> artifacts/maxwell_planar3d_plan.json（dry-run only，executed=False）
scripts/run_plecs_llc_sim.py                    -> artifacts/plecs_live/llc_sim_plan_v015.json（默认 dry-run；运行时 RPC 传输可达但 simulate 超时无波形）

# V0.1.7 增量（域门禁/低频锚点/FEMM 扩展/PLECS 局部窗口/模块/数据；真实求解/网络需显式运行并清理）
scripts/run_maxwell_via_lowfreq_v017.py --execute --run-id v017_live_100hz -> artifacts/maxwell_via3d_lowfreq_v017/（UNVERIFIED_LIVE 准直流，非认证 R_dc）
scripts/audit_maxwell_via_v016.py              -> artifacts/validation/maxwell_via_v016_audit.json（VERIFIED_SCOPE_OK）
scripts/run_femm_ac_multilayer_mesh_400k_v017.py / run_femm_ac_multilayer_gap_v017.py / run_femm_ac_1mhz_mesh_v017.py / run_femm_ac_freq_sweep_100c_v017.py -> femm_ac_probe/*_v017.json
scripts/run_v003_additional_heldout_v017.py    -> artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json（5 点观察，非官方 VERIFY2）
scripts/run_llc_fha_budget_v017.py             -> artifacts/analytical/llc_fha_budget_examples_v017.json（理想解析示例）
scripts/reproduce_curated_benchmarks_v017.py   -> artifacts/validation/curated_benchmark_reproduction_v017.json（1/10 L0 复现）
scripts/analyze_fbw_trends_v017.py             -> artifacts/validation/fbw_external_trends_v017.json（外部趋势参考）
scripts/assess_n20_coupled_temperature_v017.py -> artifacts/benchmark-001/n20_coupled_temperature_v017.json（等温线性缩放）
scripts/extract_oa_benchmarks_v017.py          -> datasets/literature/oa_benchmark_*_v017.*（48 片段，逐行 license/caution，PDF 清理）

# V0.1.8 增量（通用门禁/隔离 v004/多族 FEMM、Maxwell DC 预检/端子/方案、PLECS 映射/策略、P2/P3 加固、L4/绝缘 EMC/数据）
scripts/run_v004_candidate_v018.py / run_v018_multifamily_check.py -> artifacts/models/via-coupon-kgeom-dc/{v004_candidate/,multifamily_femm_check_v018.json}（主 DB/v003 只读）
scripts/run_maxwell_via_dc_v018.py --execute（需可用内存≥5GB）-> artifacts/maxwell_via3d_dc_v018/（本次 BLOCKED，无 AEDT/R_dc）
scripts/check_maxwell_terminal_balance_v018.py / plan_maxwell_winding_core_v018.py -> artifacts/validation/maxwell_terminal_balance_v018.json; artifacts/maxwell_winding_core_plan_v018.json（dry-run）
scripts/map_plecs_signals_v018.py / plecs_runtime_strategy_v018.py -> artifacts/plecs_live/{signal_mapping,runtime_strategy}_v018.json（只读/无 RPC）
scripts/build_ac_coupled_dataset_v018.py / train_coupled_layout_candidate_v018.py -> artifacts/data_factory/ac_coupled_research_v018/; artifacts/models/coupled-layout-research-v018/
scripts/validate_l4_package_v018.py --summary-only -> artifacts/workflows/l4_package_template_v018.*（空白模板/无加电/真实 L4=0）
scripts/extract_oa_benchmarks_v018.py / audit_test_isolation_v018.py -> datasets/literature/oa_benchmark_*_v018.*; artifacts/validation/test_isolation_audit_v018.json
```

## 关卡（Gate）说明

- **BENCHMARK 参考点门禁**：截面积、单孔 R、最少孔数在相对误差 0.2% 内与解析期望一致；不通过则 benchmark 退出码 1。
- **FEMM 求解门禁**：`status=PASSED` 且 `converged=True`、输入电流误差 <1e-5、KCL 残差 <1e-5、损耗非负；否则样本不入训练集。
- **代理模型门禁**：见 `docs/workflows/literature_and_data_factory.md`；必须同时通过原始 TEST 与未触碰 VERIFY2，且 8 维特征域与原始几何/材料参数域域内覆盖率均为 100%、无训练-评估泄漏、无跨 split 物理重复；仅发布 `RELEASED_RESEARCH`。当前 v003 通过，v002 因 VERIFY-A 0/5 域内保持 `CANDIDATE`。
- **硬件门禁**：始终 `NOT_RELEASED`，不因软件测试/仿真/DRC 通过而改变。
