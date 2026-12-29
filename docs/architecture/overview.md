# PM-DOS 架构总览（V0.1.8）

## 1. 目标与边界

PM-DOS 面向高频平面变压器的长期研究：把需求、物理模型、几何、外部求解器、优化、EDA、实验与文献知识接入同一套可追溯数据协议。V0.1 建立骨架与最小闭环；V0.1.2–V0.1.7 在此骨架上追加真实求解与失败证据、FEMM 2-D AC 研究探针、L0/L1 解析模块、L4 导入校验与文献/外部数据，但**尚未成为完整自动平面变压器设计平台**，所有硬件与制造结论保持 **NOT_RELEASED**。V0.1.7 增补：KI-14 离线联合特征门禁加固（未重训/不改 DB）、Maxwell 2via 100 Hz/1 kHz 准直流锚点（`UNVERIFIED_LIVE`）、FEMM 400 kHz 网格/间隙/1 MHz 3 档/100°C 宽频研究 coupon、PLECS 0.2 ms 局部窗口（`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`）、L0 瞬态热/过孔阵列与 LLC FHA 联合示例、N=20 等温温度缩放、40 条文献基准与独立审计。V0.1.8 增补：通用 joint-feature support 门禁、隔离 v004 研究候选（未写 DB/未晋级）、多族真实 FEMM 检查、Maxwell DC Conduction 因内存门槛 `BLOCKED`（无 R_dc）/端子平衡证据缺口/绕组磁芯热 dry-run、PLECS 53 列只读映射与运行策略、P2/P3 边界加固、L4 空白就绪包、L0 绝缘/EMC 原型、独立 AC/耦合研究数据集与耦合探索候选、50 条文献基准与测试隔离审计；硬件仍 `NOT_RELEASED`。

当前可执行闭环（截至 V0.1.6）：

```text
教学假设/需求(BENCHMARK-001)
  -> 统一协议 ProjectSpec/OperatingPoint/Param/Provenance
  -> L0 过孔/铜箔理论 + 参数化过孔阵列/出线/矩形-45°倒角螺旋几何
  -> L1 Dowell 层序筛选 + 绕组综合（拓扑层）
  -> L2 真实 FEMM 2D 直流电流场（46 模型 coupon + 12 布局扫描 = 58 L2）
     + 多端口耦合孔壁电阻原型（全部 12 个 N=20 布局 + 最佳布局两档网格敏感性）
     + 非均流损耗预算（固定 0 V 上界与耦合探针分列）
  -> SQLite 仿真数据库（--fresh 前自动归档 + 物理去重；L3=0、L4=0）
  -> 物理基线 R_dc_ideal × 学习修正 K_geom（特征域 + 原始参数域；v003 研究级，KI-14 OPEN）
  -> 分组验证 / 主动学习 / 模型版本 / 回退 / 独立审计
  -> 文献/外部数据溯源 + Maxwell 简化 coupon / FEMM 2-D AC 研究探针 / PLECS 静态解析与超时记录
  -> 动态报告/验收 V01、离线 CI、完整测试与交付清单
```

尚未闭环的能力（详见 §5/§6）：Maxwell 3-D 仅有简化 coupon（单铜块/双箔/2via 双层铜）；V0.1.6 2via 多频/两档网格 `VERIFIED_LIVE_BENCHMARK` 仅限该简化 coupon，无焊盘/反焊盘/磁芯/热/完整绕组/DC 锚点；FEMM 2-D AC 为孤立研究探针，不是生产 AC 适配器或训练数据；PLECS 真实仿真全部服务端超时、无波形（`FAILED/UNVERIFIED`）；L4 实测为空（DB L4=0，仅有导入校验模块与合成示例）；无热/绝缘/局放/EMC/机械验证或制造放行。

## 2. 分层架构

| 层 | 包/目录 | 职责 | 稳定性 |
|---|---|---|---|
| 协议层 | `src/planarmag/core/` | 核心协议对象（见 `docs/interfaces/data_protocol.md`）、`Provenance`、单位约定、哈希/原子写；`schema_version=0.1.0` | 最高；修改需 schema 版本与迁移 |
| 需求层 | `requirements/` | 项目需求/工况/BENCHMARK 教学假设 | 稳定接口，字段可扩展 |
| 物理层 | `analytical/`, `winding/`, `solvers/dowell/` | 确定性 L0/L1 计算：导体/变压器、Steinmetz/iGSE 磁芯损耗（`core_loss.py`）、41 条厂商材料查询（`core_materials.py`）、1-D 平板涡流参考（`eddy.py`）；V0.1.6 研究级 `thermal.py`/`llc.py`/`loss_budget.py`；绕组图检查 + 层序综合 | 稳定函数签名；公式升级需基准回归；热/LLC/损耗预算仅为 L0/L1 解析筛选，非求解器/实验验证 |
| 几何层 | `geometry/` | 与求解器无关的过孔阵列、铜箔出线多边形、矩形/45°倒角螺旋几何、几何规则、2D 图 | 稳定几何原语；无圆弧圆角/3D/STEP 统一导出 |
| 求解器适配层 | `solvers/femm/`, `solvers/maxwell/`, `solvers/plecs/` | FEMM：默认固定 0 V DC 2-D + 耦合孔壁原型 + 孤立 2-D AC 研究探针；Maxwell：适配器探测/建模（不调用 `analyze`）+ 真实 AEDT 简化 coupon 求解/独立校验器 + dry-run 计划；PLECS：只读结构解析、RPC/仿真尝试记录（无波形）+ 离线波形分析工具；记录设置/版本/收敛/清理 | 可替换/新增求解器；研究探针与真实失败记录不进入生产数据/代理/放行链 |
| 数据与学习层 | `experiments/` | SQLite 数据工厂（82 样本：L1 24 + L2 58）、检索、特征、原始参数域、拟合、主动学习、模型版本、归档；V0.1.6 `l4_measurements.py` 严格 L4 导入/校验/观察性对比 | 数据库 schema 版本化；模型可迭代；L3/L4 入库仍为 0 |
| 知识与文献层 | `knowledge/` | Zotero 只读编目、OpenAlex 核对/检索、蒸馏记录、复现 | 记录只追加/版本化；不自动把论文结论升为规则 |
| 优化层 | `optimization/` | 枚举、约束筛选、Pareto、透明权重；非均流损耗预算评估；后续贝叶斯/NSGA | 目标/约束可配置 |
| EDA 层 | `eda/`, `adapters/kicad/` | 复用外部 KiCad，无界面生成研究板与 DRC | 适配器不修改 EDA 内核；不导出制造包 |
| 编排/验收/报告 | `orchestration/`, `validation/`, `reporting/`, `scripts/` | 任务状态枚举、确定性脚本工作流、动态验证报告/交付清单/独立审计 | 流程可扩展为任务状态机；当前无持久化调度 |

## 3. 关键设计决策

1. **物理与学习解耦**：`R_dc_ideal` 始终由公式计算，学习模型只预测无量纲修正 `K_geom`；在新数据不足或超域时可直接退回物理基线或真实仿真。v003 为研究级 `RELEASED_RESEARCH`（非设计放行），当前存在域内门禁漏洞 KI-14（见 §5/§6）。
2. **几何单一来源**：`ViaSpec`/`CopperPolygon` 由几何层生成，再派生 FEMM `.fec`、KiCad `.kicad_pcb` 与 2D 图；避免各软件各维护一套不一致模型。V0.1 的 FEMM 适配器直接从 `FemmViaCoupon` 构建同一参数集；后续应统一由 `GeometrySpec` 导出。
3. **求解器适配器隔离**：FEMM 的 ASCII 暂存路径、`.fec/.anc` 细节、pyfemm COM 调用封装在 `solvers/femm/`；Maxwell 的 PyAEDT/AEDT 细节封装在 `solvers/maxwell/`；PLECS 的 RPC/XML-RPC 细节封装在 `solvers/plecs/`；上层只消费紧凑 JSON 结果与指标。临时求解原始文件写在仓库外临时目录（`<TEMP>/...`），按逐文件大小/SHA-256 清单清理后才删除，仓库只保留紧凑 JSON/MD/CSV。
4. **数据层级明确**：`EvidenceTier` 区分 L0/L1/L2/L3/L4，一条样本只有单一 tier 与 solver 标识；FEMM 2-D AC 研究探针、Maxwell coupon 结果、L0/L1 解析示例均不得混入 L1_DOWELL/L2_FEMM_2D DC 训练集或 `LAYOUT_SCAN`；禁止把 FEMM DC 数据冒充 AC 数据；`l4_measurements` 合成示例不得当作实测。
5. **版本与血缘**：样本保存 geometry_hash、几何/材料/工况版本、solver settings、模型 data_hash 与训练/验证/测试 sample IDs；协议对象可序列化为 canonical JSON 并哈希；模型目录与历史失败/公开记录只追加，不覆盖旧版本。
6. **安全隔离**：平台所有生成物标注 `NOT_RELEASED`/研究用途；硬件为 `NOT_RELEASED`，不得描述为可制造、绝缘合格、热合格或可安全加电。KiCad DRC 通过、Maxwell 2via 简化 coupon `VERIFIED_LIVE_BENCHMARK`、L0 基准复现、代理 `RELEASED_RESEARCH` 均不构成制造/硬件放行；EDA 生成与制造发布分离，不生成 Gerber/钻孔放行包。800 V+ PCB 工作需正式工程评审与低能量测试计划。

## 4. 接口演进与兼容策略

- `schema_version` 当前为 `0.1.0`；新增可选字段不破坏旧数据；删除/改义字段必须递增版本并提供迁移脚本/测试。V0.1.2–V0.1.6 的模块与契约均以向后兼容的增补形式记录在 `docs/interfaces/module_contracts.md`。
- SQLite `PRAGMA user_version = 1`；后续迁移以只增表/列为主，保留历史 run/sample/model 记录。
- 模型产物目录 `artifacts/models/<model_id>/<version>/` 只追加；状态变化写入 DB，不覆盖旧模型。回滚通过状态切换和显式命令完成；v003 的 `RELEASED_RESEARCH` 为历史发布状态，KI-14 修复前不得用于对应联合特征/输入类别。
- 求解器适配器版本写入每次 run 的 `solver_version`；更换求解器/版本会产生新的 run，不覆盖旧结果。失败/超时/未完成 campaign 同样保留为只读历史记录（如 V0.1.5 Maxwell via `FAILED`、V0.1.6 first partial `UNVERIFIED_LIVE`、PLECS 600 s 超时）。
- 交付清单与报告由脚本动态生成；清单绑定工作树字节（跨平台行尾需注意），任何代码/文档/数据变更后需重新生成并重跑独立审计。

## 5. 当前能力边界与未闭环项

- **`solvers/maxwell/`（简化 coupon 级）**：真实 AEDT 2026 R1 + PyAEDT 1.9.0 AC Magnetic (EddyCurrent) 求解仅覆盖单铜块/双铜箔/2via 双层铜 coupon，全部为简化几何，无焊盘/反焊盘/磁芯/热/完整绕组，不可外推到其他几何/N=20/制造放行。`artifacts/maxwell_v012/` 单铜块 `UNVERIFIED_LIVE`（1/10/100/400 kHz；有限宽 3-D 边缘效应超过 1-D slab 20% 后验；同截面 FEMM 2-D AC 交叉验证 +4.11%/+0.37% 支持边缘拥挤解释），双铜箔 100/400 kHz 在运行期 20% 后验内 `VERIFIED_LIVE`（校验器默认 15% 容差会 FAIL），`artifacts/validation/maxwell_validation_summary.json` 整体仍 `FAILED`（如实保留）。2via：V0.1.4 100 kHz 单点 `UNVERIFIED_LIVE`；V0.1.5 多频/两档网格 campaign `FAILED`（3 个必需 case 在 `analyze` 失败，仅可选 100 kHz 粗网格精确复现，独立校验器 `artifacts/validation/maxwell_via_validation_summary.json` 判 `FAILED`）；V0.1.6 `--resume-from` 补跑完成，`artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` 为 **`VERIFIED_LIVE_BENCHMARK`**（400 kHz coarse/fine R_ac=2.561313/2.561307 mΩ、100 kHz fine=2.415684 mΩ；网格变化 −0.0267%/−0.00026%；频率趋势 +6.000%/+6.028%；独立校验器 `artifacts/validation/maxwell_via_validation_v016_summary.json` 为 `VERIFIED`）；首轮 partial `artifacts/maxwell_via3d_validation_v016/`（2 solved + 1 人工清理干扰导致的 construct failure）保留只读不隐藏；可选 `100k_coarse_repro` 因预算跳过。`planar3d_runner.py`/`artifacts/maxwell_planar3d_plan.json` 与 `via_anchor_plan.py`/`artifacts/maxwell_via_anchor_plan_v016.json` 均为 dry-run（全部 `executed=False`）；DC 锚点/端子功率平衡未实跑，`adapter.py` 的 `build_eddy_current_model()` 仍永不调用 `analyze`。
- **`solvers/femm/`（默认 DC 2-D + 孤立 AC 研究探针）**：默认 `adapter.py` 为 0 Hz、2-D、固定 0 V 孔壁电极 + 解析叠加孔壁电阻，SQLite 中 58 个 L2 DC coupon（46 模型 + 12 布局扫描）与 v003 目标均来自该模型。`coupled.py` 为 opt-in 多端口片导纳 + 串联集总 `R_b`（全部 12 个 N=20 布局 + 最佳布局两档网格敏感性；0/12 满足 0.25 W 预算；仍为 0 Hz 2-D 等温集总 `R_b`，不得与固定 0 V 代理目标混用）。`ac_probe.py` 与 `scripts/run_femm_ac_*.py` 为孤立 2-D 平面 AC 研究 coupon：单箔 0/100/400 kHz、18 点箔扫描、双箔邻近效应、4 层 block/interleaved、铜/空气网格、空气盒、1 MHz、20/60/100 °C 等温线性 ρ(T) 扫描；无磁芯/窗口/过孔/端接/3-D/自热，网格与盒敏感性结论仅限各自 case，多层绝对值低于 Dowell 的开放边界解释仍为推断；不是生产 AC 适配器，不进入训练/代理/优化。
- **`solvers/plecs/`（无波形）**：PLECS 4.7.5 安装探测、`LLC16K.plecs` 只读静态结构解析（95 组件/70 连接/201 参数，`artifacts/plecs_llc16k_structure.json`）与只读 RPC 配置探测；V0.1.5 端口 1080 监听、`plecs.get` 返回应用层 fault（传输可达）、唯一改名临时副本 `load`/`close` 成功，但 75 s/45 s 两次有界 `simulate` 均服务端 `-34000` 超时无波形；V0.1.6 用户授权唯一一次 600 s 长预算 `simulate` 601.128 s 后仍服务端 `-34000` 超时、无波形（`artifacts/plecs_live/llc_sim_run_long_v016.json`，`FAILED/UNVERIFIED`）；源模型未改、临时副本已清理、未改注册表/首选项或操作用户 PLECS 进程。V0.1.6 `solvers/plecs/waveform_analysis.py` 仅为离线解析/统计/谐波/能量一致性工具（`SYNTHETIC_ONLY`/`PARSED_UNVERIFIED`），仓库无真实 PLECS 波形；没有 LLC 波形/损耗/稳态/ZVS 或物理验证。
- **L4 实验反馈**：SQLite L4 样本=0；`experiments/l4_measurements.py` 实现严格导入/校验（单位/SI、k=1 不确定度、原始文件 SHA-256、相对路径等）与观察性对比，导入记录恒为 `UNVERIFIED_L4_IMPORT`；`artifacts/workflows/l4_measurement_intake_example_v016.json` 为明确合成示例（`SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`）；`docs/workflows/l4_validation_plan_v015.md` 仅为未执行计划（PLAN_ONLY，样件 `NOT_RELEASED`）。无实测输入、校准、误差归因或热/绝缘/EMC 实验。
- **解析/工程模块（L0/L1，研究级）**：`analytical/thermal.py` 仅稳态 1-D 导热/线性热阻网络，无内置材料常数、无对流/辐射/瞬态/各向异性/孔间热耦合，未实验校准（2 条 curated 热阻基准 `REPRODUCED_L0` 仅理想 1-D 单孔解析，Fineline 192.915/193.008 K/W、TI 261.156 K/W；4 条缺输入未编造）；`analytical/llc.py` 仅理想 LLC FHA 筛选/趋势工具，非 PLECS 波形复现或效率/损耗模型；`analytical/loss_budget.py` 仅聚合 Dowell 铜箔 + 显式材料 Steinmetz 磁芯 + 集总 DC 过孔/铜排损耗（6 示例含 2 外推/3 拒绝），不含热/绝缘/EMC/端接/3-D/非正弦波形；`analytical/core_materials.py` 读取 41 条/10 材料厂商 Steinmetz 参数（显式材料+温度，无默认；Ferroxcube 温度界 `[-40, 200] °C` 为实现方保守默认非厂商声明，可被记录字段覆盖；3C98 重叠/3F36 1 Hz 缺口/3F4 B 下界推断有警告），材料参数未经实验校准，不能直接当设计库。
- **代理模型与门禁**：v001/v002 `CANDIDATE`；v003 `RELEASED_RESEARCH` 仅针对固定几何/材料参数的 2-D DC 固定 0 V coupon `K_geom`（历史发布证据 TEST R²=0.9986、VERIFY2 5 点 R²=0.9892；VERIFY2 与 TEST 同族 `r3_staggered` 的 KI-02 与固定参数 KI-05 仍 OPEN）。**KI-14 OPEN/HIGH**：V0.1.6 独立未见族检查 `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json` 状态 `FAILED`——退化族 `r1_staggered` 被特征域+原始参数域判为域内且会被使用，但真实 FEMM 误差 +4.44%/+4.73%（>2% 容限；对照 2×4 rect −0.03%）；模型/DB 未改未重训，修复门禁并独立复验前不得将 v003 用于该联合特征/输入类别。V0.1.5 `ood_family_check_v015.json` 对 r4_staggered 的正确拒绝仅覆盖单族。无 AC/L3/耦合/多保真代理；代理不用于 AC/热/耦合/制造决策。
- **文献与外部数据**：`datasets/` 经 `scripts/validate_datasets.py` 做模式/溯源校验（当前 26 文件/912 记录/0 failures/84 warnings；仅说明格式与溯源，不代表内容已复现或可用）；curated v014–v016 合计 30 条/23 来源（按 URL/标题/PDF 哈希计），全部 `CURATED_NOT_REPRODUCED`，其中 v014/v015 的 20 条复现评估为 2 条 `REPRODUCED_L0`（理想 1-D 单孔热阻）、1 条 `UNIT_SANITY_ONLY`、17 条不可直接复现（v016 新增 10 条不在该次复现范围）；OA v015 为 48 条未整理片段，外部 v015 为 114 条 `UNVERIFIED_EXTERNAL_REFERENCE`（仅宽松许可仓库，无 GPL/无许可/CC-BY 复制），可用性评估为 3 条 L0 精确/17 条近似 R_dc/91 条不可计算/3 条仅输入；不保存全文 PDF/大文件。
- **编排/报告/试验平台**：确定性脚本 + 状态枚举 + 验证 JSON；`scripts/build_report.py` 动态计算 V01-01..20（当前 19 VERIFIED / 0 FAILED / 1 UNVERIFIED）与 KI-01..05、KI-14；完整测试 1635（13 skipped，均为 opt-in live FEMM），离线 CI 子集 67 模块/1526 测试；交付清单 696 文件、独立审计 `artifacts/validation/independent_audit.json` VERIFIED（problems 0）；尚未实现持久化任务状态机、中断恢复、运行时多智能体调度、多项目设计版本树、DOCX/PPT 导出或仿真/实验对比仪表板（L4=0）。
- **设计生成/制造**：仅研究 coupon（KiCad 10.0.3 研究板 DRC 0 违规/0 未连接、`NOT FOR FABRICATION`）与简化求解 coupon；无完整叠层/磁芯/绕组几何生成、原理图/STEP/Gerber/钻孔发布、多目标多保真优化闭环，无制造放行。

## 6. 证据层级与已知限制

### 6.1 证据层级（L0–L4）

| 层级 | 定义 | 当前仓库状态（V0.1.6） | 关键边界 |
|---|---|---|---|
| L0 | 理论/解析 | 导体/变压器/磁芯损耗/eddy/thermal/llc/loss_budget 解析函数与示例；curated 热阻 2 条 `REPRODUCED_L0`；核心材料 41 条厂商 Steinmetz 参数 | 解析/示例非求解器或实验验证；不含热网络/绝缘/EMC/完整 LLC 模态或实验校准 |
| L1 | Dowell 1-D | SQLite L1_DOWELL 24 样本；经典与层解析 1-D 箔片扩散模型；`loss_budget` 铜箔项 | 仅 1-D 箔片，不覆盖端接/过孔/气隙边缘场/3-D/磁芯损耗 |
| L2 | FEMM 2-D | SQLite L2_FEMM_2D 58 样本（46 模型 coupon + 12 `LAYOUT_SCAN`，0 Hz DC 固定 0 V）；耦合 DC 原型覆盖 12 个 N=20 布局；AC 研究探针为孤立 2-D coupon | AC 探针无磁芯/窗口/过孔/端接/3-D/自热，不进入 DB/训练/代理；耦合原型为 0 Hz 2-D 等温集总 `R_b`，未重训代理 |
| L3 | Maxwell 3-D | 单铜块/双铜箔/2via 双层铜简化 coupon 真实 AEDT 求解；V0.1.6 2via `VERIFIED_LIVE_BENCHMARK`（独立校验器 VERIFIED）；首轮 partial 保留只读；V0.1.5 campaign `FAILED` 保留；DB L3=0 | 仅简化 2via coupon，无焊盘/反焊盘/磁芯/热/完整绕组；DC 锚点/端子功率平衡仅 dry-run；不可外推到其他几何/N=20/制造放行 |
| L4 | 实验 | DB L4=0；`experiments/l4_measurements.py` 仅严格导入/校验/观察性对比；示例为合成 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`；L4 验证计划未执行 | 无实测数据、无校准/误差归因、无热/绝缘/EMC 实验；样件均 `NOT_RELEASED`，硬件不得描述为绝缘合格、热合格或可安全加电；800 V+ 需正式工程评审与低能量测试计划 |

### 6.2 已知限制与运维注意

- **硬件与制造**：所有物理设计保持 **NOT_RELEASED**；任何求解收敛、DRC 通过、基准复现或代理研究状态都不授权制造、绝缘鉴定、热鉴定或加电测试。
- **KI-14（OPEN/HIGH；V0.1.8 通用门禁已加固）**：v003 适用域门禁在退化未见族 `r1_staggered` 上漏放域内大偏差（+4.44%/+4.73%）；V0.1.8 通用 joint-feature support 框架（pattern/退化与活跃交互区间/可选严格精确单元）使 P1/P2 与新退化 r1 点全部 OOD/fallback，P3/H1–H5/TEST/VERIFY2 保持覆盖 1.0；v003/DB 未改未重训，物理偏差仍在。隔离 v004 候选（18 新真实 FEMM，held-out r1 max 0.256% vs v003 4.585%，r3 max 1.170% vs 1.0931%，r4 OOD 拒识）仅 `CANDIDATE_RESEARCH_ONLY`、未写主 DB/未晋级/未正式关闭 KI-14；仍待人工评审/正式重训与更多独立族验证；KI-02/KI-03/KI-05 亦仍 OPEN。
- **Maxwell**：`VERIFIED_LIVE_BENCHMARK` 仅覆盖简化 2via 双层铜 coupon 的 100/400 kHz 两档网格基准（V0.1.6 独立审计 VERIFIED_SCOPE_OK）；V0.1.7 100 Hz/1 kHz 低频 EddyCurrent 锚点真实 SOLVED（100 Hz R_ac=2.386989 mΩ）但仅 `UNVERIFIED_LIVE` 准直流、非 DC Conduction/非认证 R_dc；**V0.1.8 真实 DC Conduction 因可用内存 3.5–4.7 GiB <5 GB 未启动 AEDT（`BLOCKED`，无 R_dc）**；端子平衡检查判现有 9 SOLVED case `INSUFFICIENT_TERMINAL_EVIDENCE`；绕组/磁芯/热扩展仅 A–D dry-run 方案（全部 executed=False）；V0.1.5 失败记录与 V0.1.6 partial 首轮只读保留。
- **FEMM AC**：所有 AC 结果均为孤立 2-D 研究 coupon（有限宽边缘拥挤；无磁芯/过孔/端接/3-D/自热）；V0.1.7 增补 400 kHz 4 层网格/间隙扫描、1 MHz 3 档网格与 100°C 宽频；多层绝对值低于 Dowell（Dowell 1-D 亦无 gap 依赖）的开放边界归因未场验证；网格/空气盒/间隙研究只覆盖各自 case；未进入数据工厂/代理/优化。
- **PLECS**：75 s/45 s/600 s 三次完整窗口 `simulate` 均服务端 `-34000` 超时无波形；V0.1.7 真正有界 `SolverOpts.TimeSpan=0.2 ms` 在 15.895 s 返回 1001×53 局部启动窗口数据（`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，非稳态）；V0.1.8 只读完成 53/53 列结构映射（7 列数值互证，46 列结构性零一致；无 RPC/未改模型）与运行策略（0.1–2 ms 均驱动/母线起坡前，完整窗口外推 0.6–10.5 h；建议先需批准 0.1 ms 有界窗口；G1–G8 未满足）；不可用于损耗/热/应力/放行。
- **L4/热/绝缘/EMC**：无真实 L4 测量、无绝缘/局放/EMC/机械验证；V0.1.8 L4 低能量就绪包为空白模板（7 审批 PENDING、无加电，真实 L4=0）；L0 绝缘/EMC 原型仅显式输入教科书公式算术（无材料/标准默认值、非合规）；热/LLC/N20 示例为 L0/illustrative/等温后处理；P2/P3 加固仅软件边界，非实测/求解器验证。
- **数据与可复现性**：临时原始求解文件按逐文件 SHA-256 清单清理后不可恢复，仅紧凑 JSON/MD/CSV 可查；V0.1.6 清理 1,628,296,671 B，V0.1.7 记录清理 907,641,989 B，V0.1.8 主要记录清理 43,542,068 B；测试隔离审计提示缺 `.gitattributes`/CRLF 清单依赖等跨平台残余风险；历史 tracked V0.1/V0.1.2 证据与 `artifacts/archive/**` 不追溯删除。
- **交付/CI**：交付清单基于 Windows 工作树字节（行尾敏感），托管 CI（GitHub Actions 3.11/3.13）结果需推送后确认；任何变更后须重新生成 `artifacts/test_log.txt`、`artifacts/validation/V0_1_validation.*`、`artifacts/DELIVERY_MANIFEST.json` 并重跑 `scripts/audit_delivery.py`。
