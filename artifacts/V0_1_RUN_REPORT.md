# PlanarMag Design OS（PM-DOS）V0.1 实际运行报告

- 报告生成时间（UTC）：2026-12-27T17:02:20+00:00
- 工程目录：`PlanarMag-Design-OS/`（独立 Git 仓库、独立于已有 100 W 与 16.5 kW 工程）
- 总体状态：**V0.1 基准闭环已实际运行并验证；所有硬件/制造相关结论均为 NOT_RELEASED**
- 结论范围：本报告只证明 V0.1 代码、数据、外部求解器调用与验收流程的真实状态；不证明任何 12 kW/16.5 kW/800 V 实物设计合格。

## 1. 本机资源与软件接口能力检查

| 项目 | 本轮实际状态 | 关键证据 |
|---|---|---|
| Python | 可用，3.13.13 | `artifacts/capability/capability_report.json` |
| MATLAB | VERIFIED_CLI，MATLAB_VERSION=24.1.0.2537033 (R2024a) | 子系统工具箱 114 个，含 Simulink/Simscape Electrical=True |
| FEMM 4.2 + pyfemm | **VERIFIED_LIVE_CURRENT_FLOW_DC_2D**；已真实求解 2D 直流电流场并回读电流/损耗 | 探针 KCL 残差 1.15e-14；仅 DC 2D，不代表高频 AC 涡流 |
| Ansys Maxwell / PyAEDT | INTERFACE_AVAILABLE_NOT_EXECUTED：PyAEDT 1.9.0 可导入，`ansysedt.exe` 存在；**本轮未启动/未运行 3D 求解** | 未生成任何 Maxwell 结果；仅生成未验证脚本脚手架 |
| PLECS 4.7.5 | INSTALLED_UNVERIFIED_AUTOMATION：已安装，可只读解析已有 `LLC16K.plecs` 头信息；**本轮未执行 PLECS 仿真** | 已有 PLECS 工程仅作只读资源引用，不当作本轮运行证据 |
| KiCad 10.0.3 | **VERIFIED_LIVE_HEADLESS_BUILD_AND_DRC**：`kicad-cli` 与自带 `pcbnew` Python 可无界面生成、保存、回读 PCB 并运行 DRC | 20 过孔研究板读回成功；DRC 报告 25 违规/18 未连接，属未完成布线研究板，不隐藏、不放行 |
| Zotero | **只读**打开 `D:\文献\ZoteroData\zotero.sqlite`；目录 104 条记录（99 条有 PDF 附件） | 未修改 Zotero 数据库或附件；此前 `C:\Users\19863\Zotero\zotero.sqlite` 为空库，已识别实际主库 |
| OpenAlex | 文献 DOI 核对 9/9 命中；12/12 组关键词检索成功，返回 36 条候选 | 仅作发现/元数据核对，不替代全文阅读；Crossref 本轮遇 429 限流，未用于结果 |
| 已有工程/资料 | 只读盘点 100 W 评审工程、16.5 kW 课题目录、两份学习简报；未改动 | 详见 `artifacts/capability/capability_report.json` 的 `project_resources`；100 W 工程自身标注 `FAILED · NOT_RELEASED`，与本项目无关且未被改写 |

**未复用声明**：在上级 `AHB` 目录中未发现可独立复用的 Dowell 源码（仅发现 100 W 评审的 `dowell.csv` 结果与学习简报）。因此 PM-DOS 实现了经典 Dowell 闭式公式与层解析 1-D 箔片求解器，并用单元测试互相校验（相对差 < 1e-9 量级）。

## 2. 架构与统一数据协议

- 已完成 15 个统一协议对象：`ProjectSpec, OperatingPoint, MaterialSpec, CoreSpec, StackupSpec, WindingSpec, ConnectionGraph, GeometrySpec, TerminationSpec, ViaSpec, SimulationSpec, SimulationResult, OptimizationResult, MeasurementResult, ValidationReport`，并导出 19 份 JSON Schema（含 4 个知识模型）到 `schemas/`。
- 全部内部计算使用 SI；核心输入 `Param` 必须带单位与 `Provenance`（来源类别、引用、版本、验证状态）。
- 14 个模块的 V0.1 实现状态、接口契约与未实现项见 `docs/architecture/status_matrix.md` 与 `docs/interfaces/module_contracts.md`。

## 3. BENCHMARK-001：过孔直流基准与参数扫描

输入均为教学假设（400 kHz 仅作频域/趋肤深度背景；66.64 A 是所研究孔组电流有效值，不是整机直流输出电流；不代表英诺赛科/英飞凌/实际制造参数）。

| 检查项 | 期望 | 实算 | 结果 |
|---|---:|---:|---|
| 0.30 mm 成品孔 + 25 µm 孔铜截面积 | 约 0.02553 mm² | 0.02552544 mm² | PASS |
| 单孔直流电阻（L_eff=1.60 mm，ρ20=1.724e-8 Ω·m） | 约 1.081 mΩ | 1.080647 mΩ | PASS |
| 理想均流、仅孔壁直流损耗、0.25 W 预算下的最少孔数 | 20 | 20（损耗 0.239952 W） | PASS |
| N=20 时反推所需成品孔径 | — | 0.286937 mm（0.25 mm 不足，0.30 mm 满足） | PASS（反推回代损耗=0.2400 W） |
| 400 kHz 铜趋肤深度（背景参考） | — | 0.1045 mm | 参考，不进入直流公式 |

10 组孔径×孔铜组合的完整结果见 `artifacts/benchmark-001/via_diameter_plating_table.csv`。其中 0.50 mm/25 µm 组合最少仅需 12 孔；0.20 mm/25 µm 需 28 孔。

![via scan](benchmark-001/via_scan_loss_vs_diameter.png)

铜箔宽度初选（按 5/10/20 A/mm² 假设、35/70/105 µm 铜厚，针对 33.32 A 与 66.64 A 两个说明性电流）已输出到 `artifacts/benchmark-001/foil_width_initial_table.csv`；该表只展示反推公式，不构成绕组设计。

## 4. 参数化几何与多目标 L0 筛选

已实现：矩形/交错过孔阵列（单排/双排/多排、间距、孔径、焊盘、反焊盘）、几何规则检查（孔到孔、焊盘到焊盘、反焊盘网络、板边净空）、等宽/渐扩/局部铜颈/分支出线多边形与 2D 工程图。

- L0 候选数 73，满足损耗预算与教学几何规则 73；Pareto 前沿 70 个（4 个最小化目标：损耗、反焊盘占位、孔数、铜体积）。
- 透明权重（损耗 40%、占位 30%、孔数 20%、铜体积 10%）下的示例加权选择：`d500um-t25um-N18-r3c6`，d=0.5 mm，孔铜=25 µm，N=18，3×6 排列，间距 1.2 mm，直流孔壁损耗 0.1650 W，反焊盘占位 23.80 mm²。
- **解释**：该示例选择只是 L0 偏好权重的产物；前沿有 70 个非支配点，说明仅靠直流解析无法唯一决策。高频邻近/趋肤、三维均流、温升、绝缘与工艺尚未加入，不得据此放行。0.30 mm/25 µm/N=20 仍作为基准参照点保留。

![pareto](benchmark-001/pareto_via.png)

![copper exits](benchmark-001/copper_exit_variants.png)

## 5. Dowell 1-D 模型与层序筛选

实现经典 Dowell 闭式 F_R 与层解析 1-D 箔片扩散模型；对相同 m 层箔片块，层解析模型与闭式公式相对差 < 1e-9（测试覆盖 m=1/2/5）。在 400 kHz、10 A RMS/层、10 mm 宽、8 层箔片示例中（70 µm 铜）：

| 层序（70 µm，400 kHz） | F_R=P_ac/P_dc |
|---|---:|
| block_PPPPSSSS | 1.3508 |
| interleaved_PSPSPSPS | 1.0178 |

该结果仅说明 1-D 层序/安匝分布筛选能力。Dowell 不覆盖端接、过孔、气隙边缘场、三维不均流与磁芯损耗；不得将 Dowell 结果宣称为完整变压器损耗。

![dowell](benchmark-001/dowell_fr_scan.png)

## 6. 自主文献学习、知识库与文献复现

- Zotero 只读编目：104 条记录、99 条带 PDF、71 条有 DOI；主题自动分类见 `artifacts/literature/catalog_summary.json`。
- 结构化精读记录：10 条（含 Xie 2026、Chen 2016、Taylor 2017、Shen 2020、Hu 2001、Chakkirala 2022、Prakash 2021、Wu 2024 等）；工程知识条目：14 条，全部带来源、适用条件、假设、局限性与验证状态。未读全文的文献只保留为 CATALOGED，不生成设计规则。
- 复现案例（Xie et al., Electronics 2026, 15, 2032, DOI 10.3390/electronics15102032，Section 2.2）：使用论文公开的 3×3 阻抗矩阵、源内阻 1e9 Ω 与两种连接矩阵 B 重新求解。

| 指标 | 本地复现 | 论文值 | 相对误差 | 结果 |
|---|---:|---:|---:|---|
| scheme_1_coil_loss | 1.228691 mW | 1.2290 mW | -0.0252% | PASS |
| scheme_2_coil_loss | 0.872602 mW | 0.8726 mW | +0.0003% | PASS |
| scheme_1_layer_current_magnitudes（模值） | 0.22940, 0.95684, 1.00000 A | 0.22937, 0.95687, 1.00000 A | 最大 0.0131% | PASS |

**复现中发现的原文不一致（如实记录，不静默修正）**：论文正文给出的方案 2 电流三元组 (-0.5, -0.5, 1) A 与论文自己给出的 Zcoil 相乘会得到 1.0310 mW，而论文报告 0.8726 mW；使用论文的 B2 矩阵按式 (6) 求解得到 [0.5, -1.0, 0.5] A 与 0.87260 mW，与报告损耗吻合。复现需使用 0.5 因子（峰值相量约定）并排除 1e9 Ω 源支路损耗。详见 `artifacts/literature/reproduction_xie2026.md`。

## 7. 仿真数据工厂、物理修正拟合与主动学习闭环

SQLite 结构化数据库 `databases/simulation_factory.sqlite` 当前共 55 条样本 / 55 次运行：L1 Dowell 24 条；L2 FEMM 直流电流场 31 条（20 初始 + 6 主动学习 + 5 未被拟合使用过的验证批）；FIT 18、VAL 4、TEST 4、VERIFY 5。全部 31 次 FEMM 求解收敛并满足电流守恒（最大 KCL 相对残差 8.26e-14，最大输入电流残差 0.00e+00）。

**物理驱动定义**：确定性公式计算 `R_dc_ideal = rho(T)*L_inlet/(W*t) + R_via_single/N`，模型只拟合无量纲修正 `K_geom = R_total_eff / R_total_ideal`；预测 `R_dc = R_ideal * K_geom_pred`。FEMM 的 `R_total_eff` 来自真实 2D 电流场铜层损耗 + 由逐孔 FEMM 电流计算的孔壁损耗。

**FEMM 模型边界**：FEMM 4.2 电流场求解器（`csolv`）是 2D 稳态/准静态导电方程，本用例为 0 Hz 直流：入口加规定总电流，各过孔孔壁为独立 0 V 电极，孔内为绝缘体，孔壁电阻解析叠加。它真实捕捉 2D 铜层扩展与直流并联孔间不均流，但不包含高频趋肤/邻近效应、涡流、三维孔筒、焊盘/反焊盘电容、温升与磁芯。

| 模型版本 | 选择模型 | 原始 TEST（4 点，r3_staggered 族） | 独立 VERIFY（5 点，冻结后未再拟合） | 注册状态 |
|---|---|---|---|---|
| v001 | bootstrap_ridge_poly2 | R²=-0.3458, MAPE=6.27%, max rel=14.13% → 门禁 FAIL | R²=0.6638, MAPE=3.39% | CANDIDATE（未发布） |
| v002 | gpr | R²=0.9979, MAPE=0.288%, max rel=0.326% → PASS | R²=0.9975, MAPE=0.335%, max rel=0.582% → PASS | RELEASED_RESEARCH（仅研究代理模型） |

- **无泄漏设计**：TEST 与 VERIFY 均属于几何族 `r3_staggered`，训练/验证族为 `r1_rect, r2_rect, r2_staggered, r3_rect`；主动学习候选池排除了 TEST 族，且排除已仿真设计。v002 在 VERIFY 批求解前冻结，评估不重新拟合。
- **主动学习实际效果**：v001 门禁失败（高估低间距/外推族损耗），随后真实 FEMM 补算 6 个点（2 个高不确定度、2 个预测低损耗、2 个平衡 LCB），全部成功入库；v002 由验证集选择 GPR，在 TEST 与未触碰 VERIFY 上均通过门禁。v001 仍保留为 CANDIDATE，可回滚/对比。
- **适用范围与回退**：v002 仅覆盖固定 2D 直流 coupon 几何范围（d=0.30 mm、孔铜 25 µm、L=1.6 mm、入口 3 mm、铜层宽 4 mm、铜厚 35 µm、1–3 排、2–4 列、矩形/交错、节距 1.0–1.4 mm 等）。超域查询被 `applicability_domain` 标记并返回“回退到真实仿真”；不用于 AC 损耗、温升或制造放行。

![parity](data_factory/figures/model_v002_parity.png)

![kgeom dataset](data_factory/figures/femm_kgeom_dataset.png)

![active learning](data_factory/figures/active_learning_round.png)

**下一轮仿真/改进建议**（由本轮结果直接导出）：
1. 把孔径、孔铜厚度、入口距离、Pad 宽度纳入扫描，而不是只变排布与节距；当前模型不能外推到这些维度。
2. 为每个几何族保留独立的 TEST/VERIFY 点，并增加每族样本数（当前每族 4–5 点，R² 对 4 点小测试集较敏感）。
3. 主动学习批次强制按设计变量分层（本轮因 v001 偏差集中于节距 1.0 mm 的低损耗组合，新批次应至少覆盖节距 1.2/1.4 mm 与不同孔铜）。
4. 真正的高频 AC 损耗、端接三维效应与漏感/寄生电容必须转到 Maxwell 3D 小规模真实扫描；当前 FEMM DC 数据不能混入 AC 训练集（数据层级保持 L2-DC 标识）。

## 8. 自动化测试与验收证据

- `python -m unittest discover -s tests -v`：**Ran 63 tests in 5.873 s，OK**；跳过 0 项。日志：`artifacts/test_log.txt`。
- 关键验证：L0 解析公式与基准期望一致；Dowell 闭式 vs 层解析 <1e-9；绕组图检查覆盖 9 类故障场景；15 个协议对象全部通过 JSON Schema；真实 FEMM 集成测试通过；KiCad 无界面创建/回读测试通过；数据库无泄漏检查与模型回滚测试通过。
- 全部验收项、状态（VERIFIED / FAILED / UNVERIFIED）与证据见 `artifacts/validation/V0_1_validation.json` 与 `docs/architecture/status_matrix.md`。

## 9. 未实现、未验证与阻塞事项（不得误读为已完成）

- **Maxwell 3D 实跑未完成（UNVERIFIED / 环境接口存在但本轮未执行）**：未生成任何 Maxwell 3D 结果、未做 3D 涡流扫描；只提供 PyAEDT 接口探测与未验证脚手架。
- **PLECS 实跑未完成（UNVERIFIED）**：未执行 LLC 整机波形/工况扫描；已有 100 W 的 `LLC16K.plecs` 仅只读引用。
- **FEMM 涡流/AC 损耗未实现**：FEMM 电流场仅用于 2D 直流；高频趋肤/邻近效应必须由 3D/2D 涡流求解器或经过验证的解析模型完成。
- **实验数据（L4）为空**：没有测量、温升、阻抗曲线或制造偏差数据；未做任何模型校准。
- **高压/安规/热/磁饱和**：未做；800 V 级实物必须经过工程审查、绝缘配合、局部放电、热与保护验证，当前平台输出一律 NOT_RELEASED。
- **EDA 放行**：KiCad 只生成研究用未布线过孔 coupon；DRC 存在 25 违规/18 未连接，未生成可制造 Gerber/钻孔发布包。
- **文献学习范围**：104 条编目、10 条结构化精读、14 条知识条目；其余编目文献尚未全文精读，不自动升级为设计规则。
- **子代理并行学习**：本轮尝试启动 3 个只读子代理分担 EDA/CAE 接口与文献蒸馏，但子代理因平台配额限制未能返回结果；相关工作已由主会话直接完成并留下证据。

## 10. 复现命令

```powershell
cd PlanarMag-Design-OS
python -m pip install -e . --no-deps
python scripts/run_v01_benchmark.py
python scripts/run_literature_learning.py
python scripts/run_capability_checks.py
python scripts/run_simulation_factory.py --fresh --budget 6
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/build_report.py
python scripts/run_all_checks.py
```

主要交付入口：`README.md`、`docs/architecture/`、`schemas/`、`projects/BENCHMARK-001/`、`databases/`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/DELIVERY_MANIFEST.json`。
