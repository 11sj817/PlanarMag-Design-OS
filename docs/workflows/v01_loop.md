# V0.1 最小闭环工作流（阶段一至阶段十对照）

| 阶段 | 标准工作流 | V0.1 实际执行 | 输入 | 输出/通过条件 | 状态 |
|---|---|---|---|---|---|
| 1 | 需求定义与电气参数确认 | BENCHMARK-001 教学假设 + `ProjectSpec/OperatingPoint`；明确 66.64 A 仅为孔组 RMS | 教学假设 | 带 provenance/单位的协议 JSON | **已执行**（仅教学案例） |
| 2 | 理论计算、磁芯/匝数初选 | 过孔/铜箔 L0 计算、孔径反推、宽度初选；变压器关系函数 | BENCHMARK 参数 | 参考点全部通过期望检查；10 组扫描表 | **已执行**（无完整磁芯选型流程） |
| 3 | 候选绕组层序与串并联 | 绕组图检查器 + `winding/synthesis.py` block/interleaved/custom 层序综合与 Dowell 箔层；Dowell 层序对比 | 4P4S / 串并联/单层示例 | 17 绕组图测试 + 24 综合测试通过；L1 层序对比（仅每层 1 匝可转 Dowell） | **部分执行**：拓扑综合已实现；无 LLC 真实波形/几何/绝缘 |
| 4 | Dowell 快速损耗筛选 | 经典 Dowell + 层解析模型 + 24 条 L1 数据 | 8 层箔片示例 | 互校 <1e-9；谐波/扫描测试通过 | **已执行 (L1)** |
| 5 | FEMM 2D 验证 | 真实 FEMM 4.2 电流场 DC coupon：20 初始 + 6 主动 + 5 VERIFY + 10 域扩展 + 5 独立 VERIFY2 = 46 模型数据；另 12 个 N=20 布局扫描；4 档网格/圆弧细化（节点 4449→12335，逐档单调）；耦合孔壁电阻 3×3 与 2 个 N=20 布局探针（多端口导纳，直接 FEMM 复验） | `FemmViaCoupon` / `run_mesh_convergence` / `coupled.py` | 58 次 L2 求解全部 PASSED、KCL 最大 8.26e-14；最细两档 K_geom 变化 3.27e-5；耦合模型中旧固定 0 V 高估总 K_geom 约 20–25% | **已执行 (DC 2D)**；非 AC 涡流；耦合仅探针 |
| 6 | 参数化 PCB 绕组/出线/过孔 | 过孔阵列、等宽/渐扩/铜颈/分支出线多边形、2D 图；矩形/45° 倒角平面螺旋几何 `geometry/spiral.py`；KiCad 研究板 | 几何参数 | 图形/JSON/CSV；几何规则检查；24 螺旋几何测试 | **已执行**（局部过孔/单层螺旋几何，无完整多层绕组版图/圆弧圆角/端接） |
| 7 | Maxwell 3D 端接与绕组优化 | 仅接口探测 + 未执行脚手架 | — | 无 3D 结果 | **未执行 / UNVERIFIED** |
| 8 | PLECS 整机验证与工况反馈 | 仅只读已有 PLECS 模型头信息 | — | 无 PLECS 结果 | **未执行 / UNVERIFIED** |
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
python -m unittest discover -s tests -v -> artifacts/test_log.txt（283 项，2 项按设计跳过）
scripts/build_report.py             -> 动态 V01/KI、报告、validation、443 文件 SHA-256 清单
scripts/audit_delivery.py           -> artifacts/validation/independent_audit.json（独立只读复算）
scripts/run_ci_checks.py            -> 离线 CI 子集（15 模块 202 测试，GitHub Actions 同脚本）
scripts/run_all_checks.py           -> 全流程串联（遇失败即停止，不掩盖）
```

## 关卡（Gate）说明

- **BENCHMARK 参考点门禁**：截面积、单孔 R、最少孔数在相对误差 0.2% 内与解析期望一致；不通过则 benchmark 退出码 1。
- **FEMM 求解门禁**：`status=PASSED` 且 `converged=True`、输入电流误差 <1e-5、KCL 残差 <1e-5、损耗非负；否则样本不入训练集。
- **代理模型门禁**：见 `docs/workflows/literature_and_data_factory.md`；必须同时通过原始 TEST 与未触碰 VERIFY2，且 8 维特征域与原始几何/材料参数域域内覆盖率均为 100%、无训练-评估泄漏、无跨 split 物理重复；仅发布 `RELEASED_RESEARCH`。当前 v003 通过，v002 因 VERIFY-A 0/5 域内保持 `CANDIDATE`。
- **硬件门禁**：始终 `NOT_RELEASED`，不因软件测试/仿真/DRC 通过而改变。
