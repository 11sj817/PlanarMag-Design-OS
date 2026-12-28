# PM-DOS 架构总览（V0.1.4）

## 1. 目标与边界

PM-DOS 面向高频平面变压器的长期研究：把需求、物理模型、几何、外部求解器、优化、EDA、实验与文献知识接入同一套可追溯数据协议。V0.1 的目标不是堆功能，而是建立**不会因后续加功能而频繁重构**的骨架，并用一个真实可运行的最小闭环证明骨架有效。

V0.1.2 已执行的闭环：

```
教学假设/需求(BENCHMARK-001)
  -> 统一协议 ProjectSpec/OperatingPoint
  -> L0 过孔/铜箔理论计算 + 参数化过孔阵列/出线/矩形螺旋几何
  -> L1 Dowell 层序筛选 + 绕组综合（拓扑层）
  -> L2 真实 FEMM 2D 直流电流场扫描（46 模型数据 + 12 布局扫描）
     + 多端口耦合孔壁电阻原型（3×3 与 2 个 N=20 代表布局）
     + 非均流损耗预算（固定 0 V 上界 vs 耦合探针）
  -> SQLite 仿真数据库（--fresh 前自动归档 + 物理去重）
  -> 物理基线 R_dc_ideal × 学习修正 K_geom(x)（特征域 + 原始参数域）
  -> 分组验证 / 主动学习 / 模型版本 / 回退 / 独立审计
  -> 文献复现、GitHub 开源调研、能力探测、离线 CI、自动化测试与动态报告
```

尚未接入真实执行的阶段（Maxwell 3D、PLECS、实验）保留版本化接口契约，明确标记 UNVERIFIED。

## 2. 分层架构

| 层 | 包/目录 | 职责 | 稳定性 |
|---|---|---|---|
| 协议层 | `src/planarmag/core/` | 15 个核心数据对象、Provenance、单位约定、哈希/原子写 | 最高；修改需 schema 版本与迁移 |
| 需求层 | `requirements/` | 项目需求/工况/BENCHMARK 教学假设 | 稳定接口，字段可扩展 |
| 物理层 | `analytical/`, `winding/`, `solvers/dowell/` | 确定性 L0/L1 计算、Steinmetz/iGSE 磁芯损耗工具、绕组图检查 + 层序综合 | 稳定函数签名；公式升级需基准回归 |
| 几何层 | `geometry/` | 与求解器无关的过孔阵列、铜箔出线多边形、矩形/45°倒角螺旋几何、几何规则、2D 图 | 稳定几何原语；可增加输出适配器 |
| 求解器适配层 | `solvers/femm/`, `solvers/maxwell/`, `solvers/plecs/` | FEMM 默认固定 0 V DC 2D + 耦合孔壁电阻原型；Maxwell/PLECS 探测与离线测试；记录设置/版本/收敛；不改变核心协议 | 可替换/新增求解器 |
| 数据与学习层 | `experiments/` | SQLite 数据工厂、检索、特征、原始参数域、拟合、主动学习、模型版本、归档 | 数据库 schema 版本化；模型可迭代 |
| 知识与文献层 | `knowledge/` | Zotero 只读编目、OpenAlex 核对/检索、蒸馏记录、复现 | 记录只追加/版本化；不自动把论文结论升为规则 |
| 优化层 | `optimization/` | 枚举、约束筛选、Pareto、透明权重；后续贝叶斯/NSGA | 目标/约束可配置 |
| EDA 层 | `eda/`, `adapters/kicad/` | 复用外部 KiCad，无界面生成研究板与 DRC | 适配器不修改 EDA 内核 |
| 编排/验收/报告 | `orchestration/`, `validation/`, `reporting/`, `scripts/` | 任务状态枚举、验证记录、报告与交付清单 | 流程可扩展为任务状态机 |

## 3. 关键设计决策

1. **物理与学习解耦**：`R_dc_ideal` 始终由公式计算，学习模型只预测无量纲修正 `K_geom`；在新数据不足或超域时可直接退回物理基线或真实仿真。
2. **几何单一来源**：`ViaSpec`/`CopperPolygon` 由几何层生成，再派生 FEMM `.fec`、KiCad `.kicad_pcb` 与 2D 图；避免各软件各维护一套不一致模型。V0.1 的 FEMM 适配器直接从 `FemmViaCoupon` 构建同一参数集；后续应统一由 `GeometrySpec` 导出。
3. **求解器适配器隔离**：FEMM 的 ASCII 暂存路径、`.fec/.anc` 细节、pyfemm COM 调用都封装在 `solvers/femm/adapter.py`，上层只消费 JSON 结果与指标。
4. **数据层级明确**：`EvidenceTier` 区分 L0/L1/L2/L3/L4，一条样本只有单一 tier 与 solver 标识；禁止把 FEMM DC 数据冒充 AC 数据。
5. **版本与血缘**：样本保存 geometry_hash、几何/材料/工况版本、solver settings、模型 data_hash 与训练/验证/测试 sample IDs；协议对象可序列化为 canonical JSON 并哈希。
6. **安全隔离**：平台所有生成物标注 `NOT_RELEASED`/研究用途；EDA 生成与制造发布分离，不生成放行制造包。

## 4. 接口演进与兼容策略

- `schema_version` 当前为 `0.1.0`；新增可选字段不破坏旧数据；删除/改义字段必须递增版本并提供迁移脚本/测试。
- SQLite `PRAGMA user_version = 1`；后续迁移以只增表/列为主，保留历史 run/sample/model 记录。
- 模型产物目录 `artifacts/models/<model_id>/<version>/` 只追加；状态变化写入 DB，不覆盖旧模型。回滚通过状态切换和显式命令完成。
- 求解器适配器版本写入每次 run 的 `solver_version`；更换求解器/版本会产生新的 run，不覆盖旧结果。

## 5. 当前未闭环/接口占位

- `solvers/maxwell/`：adapter 接口探测 + `live_benchmark.py` 真实 AEDT 2026 R1 AC Magnetic (EddyCurrent) 单铜板/双铜箔求解；`scripts/run_maxwell_via_live.py`/`via3d_runner.py` 真实 2via 双层铜 coupon 100 kHz 求解（`UNVERIFIED_LIVE`，R_ac=2.4163 mΩ，179,101 单元）；`artifacts/maxwell_v012/`（单铜板/双铜箔/交叉验证）与 `artifacts/maxwell_via3d/`（2via 100 kHz）；FEMM 2-D AC 同截面对照确认单铜板 +42–45% 偏差来自有限宽度边缘效应（差 +4.11%/+0.37%）；所有临时工程共 ~465+268 MB 已哈希清理，无生产级 Maxwell 模型/完整绕组结果。
- `solvers/femm/`：`adapter.py` 固定 0 V DC 2-D + `coupled.py` 多端口+串联 R_b（全部 12 个 N=20 布局 + 最佳布局两档网格敏感性）+ `ac_probe.py` 真实 FEMM 2-D AC 磁学探针（单铜箔 0/100/400 kHz，`VERIFIED_LIVE_AC`）；均有明确 2-D/DC/等温边界，不是变压器级 AC。
- `solvers/plecs/`：只读探测 PLECS 4.7.5、注册表 RPC（enabled=True, port=1080 未监听）；`extract_plecs_model_structure.py` 只读提取 LLC16K（95 组件、70 连接、Lr/Lm/Cr 等，`artifacts/plecs_llc16k_structure.json`）；**未发起真实 RPC/仿真**（BLOCKED/UNVERIFIED）。
- `docs/research/` 与 `datasets/`：V0.1.2/V0.1.3 多份只读调研与 provenance 校验数据集（OpenAlex/Zotero/OA 片段、MKF/MAS 外部参考、Steinmetz 参数）；均为设计参考/未整理数据，不作为已验证设计规则；不保存全文 PDF/大文件。
- 实验/耦合：L4 为空；耦合模型未替换默认 46 点固定 0 V 数据集/代理目标，未在耦合目标上重训代理；PLECS 实跑仍阻塞；`artifacts/archive/**` 保留历史快照不自动清理。
- `orchestration/`、`validation/`：目前以脚本工作流 + 状态枚举 + 验证 JSON 实现，尚未实现持久化任务状态机与中断恢复。
- `experiments/`：现有为小数据代理模型与主动学习接口；尚未实现 XGBoost/神经网络/多保真度模型，也未在数据足够前引入。
- `experiments` L4/experiment 校准：`MeasurementResult` 协议存在，但无实验数据。
