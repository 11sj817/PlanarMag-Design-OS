# V0.1 最小闭环工作流（阶段一至阶段十对照）

| 阶段 | 标准工作流 | V0.1 实际执行 | 输入 | 输出/通过条件 | 状态 |
|---|---|---|---|---|---|
| 1 | 需求定义与电气参数确认 | BENCHMARK-001 教学假设 + `ProjectSpec/OperatingPoint`；明确 66.64 A 仅为孔组 RMS | 教学假设 | 带 provenance/单位的协议 JSON | **已执行**（仅教学案例） |
| 2 | 理论计算、磁芯/匝数初选 | 过孔/铜箔 L0 计算、孔径反推、宽度初选；变压器关系函数 | BENCHMARK 参数 | 参考点全部通过期望检查；10 组扫描表 | **已执行**（无完整磁芯选型流程） |
| 3 | 候选绕组层序与串并联 | 绕组图检查器 + `winding/synthesis.py` block/interleaved/custom 层序综合与 Dowell 箔层；Dowell 层序对比 | 4P4S / 串并联/单层示例 | 17 绕组图测试 + 24 综合测试通过；L1 层序对比（仅每层 1 匝可转 Dowell） | **部分执行**：拓扑综合已实现；无 LLC 真实波形/几何/绝缘 |
| 4 | Dowell 快速损耗筛选 | 经典 Dowell + 层解析模型 + 24 条 L1 数据 | 8 层箔片示例 | 互校 <1e-9；谐波/扫描测试通过 | **已执行 (L1)** |
| 5 | FEMM 2D 验证 | 真实 FEMM 4.2 电流场 DC coupon（46 模型数据 + 12 布局扫描）；4 档网格/圆弧细化；V0.1.3 耦合孔壁电阻全部 12 个 N=20 布局 + 最佳布局两档网格敏感性；真实 FEMM 2-D AC 磁学单铜箔探针（0/100/400 kHz） | `FemmViaCoupon` / `coupled.py` / `ac_probe.py` | 58 次 DC 求解全部 PASSED；耦合 S=1.2145–1.5036、0.291–0.361 W（0/12 满足 0.25 W）；AC 探针 100/400 kHz R_ac/R_dc=1.9205/3.7065，两档网格差 0.408%；临时 raw 17–20 MB 已按哈希清理 | **已执行 (DC 2D + 单箔 2D AC 探针)**；非完整 AC 生产模型 |
| 6 | 参数化 PCB 绕组/出线/过孔 | 过孔阵列、等宽/渐扩/铜颈/分支出线多边形、2D 图；矩形/45° 倒角平面螺旋几何 `geometry/spiral.py`；KiCad 研究板 | 几何参数 | 图形/JSON/CSV；几何规则检查；24 螺旋几何测试 | **已执行**（局部过孔/单层螺旋几何，无完整多层绕组版图/圆弧圆角/端接） |
| 7 | Maxwell 3D 端接与绕组优化 | V0.1.3 真实单铜板/双铜箔求解；V0.1.4：同截面 FEMM 2-D AC 交叉验证确认单铜板偏差来自有限宽 3-D 边缘（+4.11%/+0.37%）；真实 2via 双层铜 coupon 100 kHz 求解（R_ac=2.4163 mΩ，179,101 单元，2 pass 收敛，`UNVERIFIED_LIVE`）；临时工程共 ~465+268 MB 用后哈希清理 | `live_benchmark.py` / `run_maxwell_via_live.py` / `artifacts/maxwell_v012/` / `artifacts/maxwell_via3d/` | 单铜板/双箔/2via 数据可复核；2via 仅单频、无多档网格/DC 锚点；独立校验 overall FAILED 如实记录 | **部分执行（仅研究 coupon）**；无完整绕组/磁芯/生产级 AC 模型 |
| 8 | PLECS 整机验证与工况反馈 | 仅只读结构提取 LLC16K.plecs（95 组件/70 连接/Lr/Lm/Cr 参数）；RPC 端口 1080 探测 | `extract_plecs_model_structure.py` / `run_plecs_live_probe.py` | 模型哈希未变；端口未监听、20 个既有进程未触碰；无仿真结果 | **未执行（BLOCKED_PORT_NOT_LISTENING）**；需用户重启 PLECS 并授权 |
| 9 | EDA 工程生成与制造审查 | KiCad 10.0.3 无界面生成研究板并回读 + DRC | 20 孔 coupon | 读回成功；修正同网络走线/入口焊盘/板框/丝印后 **DRC 0 违规 / 0 未连接**（仍为 NOT FOR FABRICATION 研究板） | **能力已执行**；无制造放行 |
| 10 | 实物实验与模型校准 | 无 L4 数据；仅保留 `MeasurementResult` 协议 | — | — | **未执行** |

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
python -m unittest discover -s tests -v -> artifacts/test_log.txt（723 项，5 项按设计跳过）
scripts/build_report.py             -> 动态 V01/KI、报告、validation、542 文件 SHA-256 清单
scripts/audit_delivery.py           -> artifacts/validation/independent_audit.json（独立只读复算）
scripts/run_ci_checks.py            -> 离线 CI 子集（38 模块 642 测试，GitHub Actions 同脚本）
scripts/run_all_checks.py           -> 全流程串联（遇失败即停止，不掩盖）

# V0.1.3 数据/求解与清理（多为手动或独立运行，避免每次全量重跑）
scripts/run_coupled_n20_full.py     -> n20_full/n20_coupled_full_summary.json（12 布局；raw 16.18 MB 已清理）
scripts/run_coupled_mesh_sensitivity.py -> n20_mesh_sensitivity.json（raw 3.05 MB 已清理）
python -m planarmag.solvers.femm.ac_probe -> femm_ac_probe/ac_magnetics_probe.json（raw 17.32 MB 已清理）
python -m planarmag.solvers.maxwell.live_benchmark -> artifacts/maxwell_v012/*（raw ~465 MB 已清理）
scripts/validate_maxwell_results.py --slab-tolerance 0.20 -> artifacts/validation/maxwell_validation_summary.json
scripts/validate_datasets.py        -> artifacts/validation/datasets_validation_v013.json（13 文件/707 记录/0 failures）
scripts/summarize_new_data.py       -> artifacts/validation/new_data_summary.json/.md
scripts/compact_solver_artifacts.py --audit/--apply -> 临时求解文件哈希清理；规范见 docs/workflows/artifact_retention.md
```

## 关卡（Gate）说明

- **BENCHMARK 参考点门禁**：截面积、单孔 R、最少孔数在相对误差 0.2% 内与解析期望一致；不通过则 benchmark 退出码 1。
- **FEMM 求解门禁**：`status=PASSED` 且 `converged=True`、输入电流误差 <1e-5、KCL 残差 <1e-5、损耗非负；否则样本不入训练集。
- **代理模型门禁**：见 `docs/workflows/literature_and_data_factory.md`；必须同时通过原始 TEST 与未触碰 VERIFY2，且 8 维特征域与原始几何/材料参数域域内覆盖率均为 100%、无训练-评估泄漏、无跨 split 物理重复；仅发布 `RELEASED_RESEARCH`。当前 v003 通过，v002 因 VERIFY-A 0/5 域内保持 `CANDIDATE`。
- **硬件门禁**：始终 `NOT_RELEASED`，不因软件测试/仿真/DRC 通过而改变。
