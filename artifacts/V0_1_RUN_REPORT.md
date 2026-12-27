# PlanarMag Design OS（PM-DOS）V0.1 实际运行报告（20 子代理审计后的优化增量）

- 报告生成时间（UTC）：2026-12-27T17:40:59+00:00
- 工程目录：`PlanarMag-Design-OS/`（独立 Git 仓库，独立于已有 100 W 与 16.5 kW 工程）
- 总体状态：**V0.1 已执行范围 VERIFIED；所有硬件/制造相关结论均为 NOT_RELEASED**
- 本轮增量：20 个只读子代理全部返回审计/文献意见；主会话据此修复 Dowell 大 Δ 与数值稳定性、物理输入校验、绕组图检查器、适用域零方差缺陷、模型门禁、FEMM 网格/温度/节点统计，并新增域扩展 + 未触碰 VERIFY2、网格收敛和 N=20 真实 FEMM 布局扫描。
- 结论范围：只证明 V0.1 代码、数据、外部求解器调用与验收流程的真实状态；不证明任何 12 kW / 16.5 kW / 800 V 实物设计合格。

## 1. 本机资源与软件接口能力检查

| 项目 | 本轮实际状态 | 关键证据 |
|---|---|---|
| Python | 可用，3.13.13 | `artifacts/capability/capability_report.json` |
| MATLAB | VERIFIED_CLI，MATLAB_VERSION=24.1.0.2537033 (R2024a) | 子系统工具箱 114 个，Simscape Electrical=True |
| FEMM 4.2 + pyfemm | **VERIFIED_LIVE_CURRENT_FLOW_DC_2D**；真实 2D 直流电流场；仅 DC 2D，不代表高频 AC 涡流 | 探针 KCL 残差 1.15e-14；全库 58 个 L2 样本最大 KCL 残差 8.26e-14 |
| Ansys Maxwell / PyAEDT | INTERFACE_AVAILABLE_NOT_EXECUTED：PyAEDT 1.9.0 可导入，`ansysedt.exe` 存在；**本轮未启动/未运行 3D 或涡流求解** | 未生成任何 Maxwell 结果；仅未执行脚手架 |
| PLECS 4.7.5 | INSTALLED_UNVERIFIED_AUTOMATION：已安装，可只读解析已有 `LLC16K.plecs` 头信息；**本轮未执行 PLECS 仿真** | 子代理确认官方文档载明 RPC（默认关闭、需首选项启用、仅 localhost）是候选自动化路径，仍需实测 |
| KiCad 10.0.3 | **VERIFIED_LIVE_HEADLESS_BUILD_AND_DRC**：无界面生成/保存/回读研究板 + DRC；**DRC 未通过**（25 违规 / 18 未连接，`drc_clean=False`） | 能力已验证不等于 DRC 通过；不生成制造发布包 |
| Zotero | **只读**打开 `D:\文献\ZoteroData\zotero.sqlite`；编目 104 条（99 条有 PDF） | 未修改 Zotero；实际主库不是默认空库 `C:\Users\19863\Zotero\zotero.sqlite` |
| OpenAlex / 文献工作流 | DOI 核对 9/9 命中；12/12 组关键词检索成功，返回 36 条候选 | 证据在 `artifacts/literature/literature_learning_summary.json`、`openalex_doi_checks.json`、`openalex_search_results.jsonl`；不替代全文阅读 |
| 已有工程/资料 | 只读盘点 100 W 评审、16.5 kW 课题、学习简报；未改动 | 详见 `artifacts/capability/capability_report.json` 的 `project_resources` |

**Dowell 复用说明**：未在上级 AHB 目录发现可独立复用的 Dowell 源码；因此实现经典闭式与层解析 1-D 模型，并用测试互校。

## 2. 架构与统一数据协议

- 15 个核心协议对象 + 4 个知识模型，导出 19 份 JSON Schema 到 `schemas/`；`Param` 必须带单位与 `Provenance`。
- 本轮保持原协议/表结构兼容，未进行破坏性重命名；新增 `Layout scan` 样本仅作为 `split=LAYOUT_SCAN` 存放，不进入模型训练/验证/测试。
- 14 模块状态与契约见 `docs/architecture/status_matrix.md` 与 `docs/interfaces/module_contracts.md`。

## 3. BENCHMARK-001：过孔直流基准与 L0/L2 几何优化

输入均为教学假设：400 kHz 仅作频域背景；66.64 A 是所研究孔组有效值，不是整机直流输出电流；不代表实际制造参数。

| 检查项 | 期望 | 实算 | 结果 |
|---|---:|---:|---|
| 0.30 mm 成品孔 + 25 µm 孔铜截面积 | 约 0.02553 mm² | 0.02552544 mm² | PASS |
| 单孔直流电阻（L_eff=1.60 mm，ρ20=1.724e-8 Ω·m） | 约 1.081 mΩ | 1.080647 mΩ | PASS |
| 理想均流、0.25 W 预算下最少孔数 | 20 | 20（损耗 0.239952 W） | PASS |
| N=20 时反推所需成品孔径 | — | 0.286937 mm（0.25 mm 不足，0.30 mm 满足） | PASS |

**L0 多目标筛选出口径修订**：候选集加入低于最少孔数的不可行点，并用 3 个最小化目标（损耗、反焊盘占位、孔数；权重 45%/35%/20%）避免铜体积与孔数重复计权。
- 候选 81 个，其中 8 个因超出 0.25 W 损耗预算被约束过滤，可行 73 个；Pareto 前沿 10 个（此前 4 目标时 70 个，区分度不足）。
- 示例加权选择：`d500um-t25um-N21-r3c7`，d=0.5 mm，孔铜=25 µm，N=21，3×7，间距 1.2 mm，损耗 0.1415 W，占位 27.88 mm²。
- 该选择依赖教学权重且 Pareto 前沿全部落在 0.50 mm/25 µm 系列，说明 L0 直流+教学几何规则不足以唯一决策；必须结合高频 AC、热、孔铜工艺与绝缘。0.30 mm/25 µm/N=20 仅保留为基准参照点。

![via scan](benchmark-001/via_scan_loss_vs_diameter.png)

![pareto](benchmark-001/pareto_via.png)

![copper exits](benchmark-001/copper_exit_variants.png)

### N=20 真实 FEMM 电流场布局扫描（L2 DC 2D）

固定 N=20、d=0.30 mm、25 µm 孔铜、1.60 mm 孔长、入口 3 mm、Pad 宽 6.5 mm、35 µm 铜厚，仅改变 4×5/5×4 排列、矩形/交错、节距 1.0/1.2/1.4 mm，共 12 个真实 FEMM 求解（12 通过、全部满足 KCL）。固定 Pad 宽用于隔离排列效应；pad/antipad 制造规则与占位未在该 coupon 中建模。

| 排名 | 布局 | K_geom,total | 均流系数 S | 总有效直流 R (mΩ) |
|---:|---|---:|---:|---:|
| 1 | 5×4 rect，p=1.0 mm | 1.4628 | 3.305 | 0.4116 |
| 2 | 5×4 rect，p=1.2 mm | 1.4837 | 3.471 | 0.4175 |
| 3 | 5×4 rect，p=1.4 mm | 1.4973 | 3.540 | 0.4213 |
| 4 | 4×5 rect，p=1.0 mm | 1.5654 | 3.643 | 0.4404 |
| 5 | 5×4 staggered，p=1.0 mm | 1.5842 | 3.792 | 0.4457 |
| 最差 | 4×5 staggered，p=1.4 mm | 1.7727 | 4.527 | 0.4988 |

**结果**：本组 DC 2D 条件下最优为 `layout20-r5c4-rect-p1.0`（K_geom=1.4628，相对最差降低 17.5%），但 `via_current_max_over_mean`=4.20，仍有显著不均流。该结果只说明排列/节距对 DC 扩展与均流有可测影响，不能外推到高频 AC、温升、绝缘或可制造性。

![n20 layout](data_factory/femm_layout_n20/n20_layout_scan.png)

### FEMM 网格收敛研究

对 3×3、1.2 mm 节距 coupon 采用 4 档网格（0.40/0.25/0.15/0.10 mm）；节点数分别为 4449、4436、4426、4468。最细两档的 K_geom 相对变化 0.0022%（判据 ≤2.0%），`mesh_converged=True`。该检查只证明网格敏感性，不代表 AC/3D 物理正确。

## 4. Dowell 1-D 模型：本轮修复与层序筛选

- 修复大 Δ 渐近分支漏乘 Δ 的错误；层解析模型改用指数缩放基函数 + 边界层加密积分，消除高 Δ 溢出/相消；层解析 R_dc 改用输入电阻率（不再硬编码 ρ20），补齐 μr/零电流/负电阻校验。
- 测试现覆盖 Δ≈1.06、15、34、76、106 等高穿透比与 ρ=3e-8 Ω·m；层解析与闭式 Dowell 相对差 <1e-9。
- 400 kHz、10 A RMS/层、10 mm 宽、8 层箔片、70 µm 铜：

| 层序 | F_R=P_ac/P_dc |
|---|---:|
| block_PPPPSSSS | 1.3508 |
| interleaved_PSPSPSPS | 1.0178 |

仍为 1-D 筛选：不覆盖端接、过孔、气隙边缘场、三维不均流和磁芯损耗。

![dowell](benchmark-001/dowell_fr_scan.png)

## 5. 文献学习、知识库与复现

- Zotero 只读编目 104 条（99 条 PDF，71 条 DOI）；精读记录 10 条；知识条目 14 条。
- 证据分类新增 `INDUSTRY_PRESENTATION` 与 `REVIEW`；厂商演讲不再标为 `MANUFACTURER_CONFIRMED`，综述不再标为 `PAPER_EXPERIMENT`。
- Xie 2026 复现（DOI 10.3390/electronics15102032，Section 2.2）：

| 指标 | 本地复现 | 论文值 | 相对误差 | 结果 |
|---|---:|---:|---:|---|
| scheme_1_coil_loss | 1.228691 mW | 1.2290 mW | -0.0252% | PASS |
| scheme_2_coil_loss | 0.872602 mW | 0.8726 mW | +0.0003% | PASS |
| scheme_1_layer_current_magnitudes（模值） | 0.22940, 0.95684, 1.00000 A | 0.22937, 0.95687, 1.00000 A | 最大 0.0131% | PASS |

**原文不一致与约定**：论文方案 2 正文打印电流 (-0.5,-0.5,1) A 与自身 Zcoil 相乘得 1.0310 mW，而报告 0.8726 mW；用论文 B2 矩阵按式 (6) 求解得 [0.5,-1.0,0.5] A 与 0.87260 mW。要复现论文毫瓦值还需乘 0.5 因子并排除 1e9 Ω 源支路损耗；论文未明确说明该相量约定，本报告将其标为“复现所需经验约定”，不宣称为论文明确约定。详见 `artifacts/literature/reproduction_xie2026.md`。

## 6. 仿真数据工厂、域扩展、拟合与主动学习

SQLite `databases/simulation_factory.sqlite`：82 条样本 / 82 次运行；L1 Dowell 24 条（`UNASSIGNED`，不参与模型拟合）；L2 FEMM DC 2D 58 条 = 模型数据 46 条（FIT 28、VAL 4、TEST 4、VERIFY 5、VERIFY2 5）+ N=20 布局扫描 12 条。全部 58 次 L2 运行 PASSED/收敛，最大 KCL 相对残差 8.26e-14。

**本轮发现并修复的模型/域问题**：
1. 旧适用域对训练中恒定的特征（std=0）用 1.0 代替标准差，导致 pitch_y 从 1.2 外推到 1.4 仍被判“域内”；现改用特征幅值相关的有效尺度下限，任何明显偏离恒定训练特征的点均判域外。
2. 旧发布门禁不检查适用域：v002 在 VERIFY 上 0/5 点位于训练域内却因数值误差小可被发布；现门禁强制 TEST 与未触碰验证集域内覆盖率 100%，且 v002 被降为 `CANDIDATE`。
3. GPR 旧核噪声趋近 1e-8、长度尺度触上界，不确定度近似常数；现采用正则化 ARD RBF + 白噪声下限 1e-5，长度尺度边界 [0.3, 10]。
4. 训练集最初只有 px∈{1.0,1.2}、py=1.2；通过 10 个训练族边界点（px=1.4、py=1.0；不包含 r3_staggered）做**有意域扩展**真实 FEMM 扫描，再训练 v003。

| 版本 | 选择模型 | 原始 TEST（4 点，r3_staggered 族） | 未触碰 VERIFY2（5 点，模型冻结后） | 域覆盖/门禁 | 状态 |
|---|---|---|---|---|---|
| v001 | bootstrap_ridge_poly2 | R²=-0.3458, MAPE=6.27% | — | TEST 域内 | CANDIDATE |
| v002 | gpr | R²=0.9983, MAPE=0.259% | VERIFY-A: R²=0.9952 但域内 0/5 | VERIFY-A 域覆盖 0.0 → 门禁 FAIL | CANDIDATE |
| v003 | gpr | R²=0.9986, MAPE=0.228%, max rel=0.366% | R²=0.9941, MAPE=0.449%, max rel=0.696% | TEST/VERIFY2 域覆盖均 1.0 → PASS | **RELEASED_RESEARCH**（仅研究代理） |

- 主动学习第 1 轮（v001，6 个真实 FEMM 点）结果：预算 6，全部 PASSED，全部入库 FIT；其作用是把 v002 的 TEST 拟合从 R²=-0.3458 提升到 0.9983，但域外 VERIFY-A 暴露了适用范围问题，因此未发布 v002。
- v003 在 VERIFY-A 上（信息性评估，不用于发布门禁）R²=0.9959、MAPE=0.402%、域内 5/5；在未触碰 VERIFY2 上全部 5 点在域内。
- v003 训练参数覆盖：{"n_rows": [1.0, 3.0], "n_cols": [2.0, 4.0], "n_vias": [2.0, 12.0], "pitch_x_mm": [1.0, 1.4], "pitch_y_mm": [1.0, 1.2], "inlet_length_mm": [3.0, 3.0], "pad_width_mm": [4.0, 4.0], "copper_thickness_um": [35.0, 35.0]}。固定几何参数 d=0.30 mm、plating=25 µm、barrel length=1.6 mm、inlet=3.0 mm、pad width=4.0 mm、copper thickness=35 µm；模型**不覆盖**这些参数的缩放或改变（仅作为特征常量/未纳入适用域参数）。
- 不确定度说明：v003 GPR 在 VERIFY2 上预测标准差约 0.0388–0.0492，实际绝对误差 0.0025–0.0105；区间偏保守，只用于主动学习探索和风险提示，不作为校准置信区间。
- 适用范围与回退：超域（按 8 维特征范围及恒定特征有效尺度判断）不得用于设计决策，必须回退真实仿真；当前数据层级为 L2 DC 2D，不能用于 AC、温升或制造放行。

![parity](data_factory/figures/model_v003_parity.png)

![kgeom dataset](data_factory/figures/femm_kgeom_dataset.png)

![active learning](data_factory/figures/active_learning_round.png)

**由审计/数据导出的下一轮工作**：扩展未覆盖的几何参数（d、孔铜、inlet、pad width）需新增独立特征和分层扫描；增加更多几何族并让 TEST/VERIFY2 分属不同未见族；对主动学习采用空间填充/分层采集（上一轮 6 点均集中在 px=1.0）；将 AC/3D 与实测转入 Maxwell/L4 流程。

## 7. 20 个并行子代理审计与本轮已整合修复

本轮共启动 20 个只读子代理，全部返回；未让子代理写文件，所有修改由主会话复核后实施：

| 方向 | 关键发现 | 本轮处理 |
|---|---|---|
| Dowell 审计 | 大 Δ 分支漏乘 Δ；层解析高 Δ 溢出/相消；R_dc 用错 ρ；缺校验 | 已修复并由高 Δ/变 ρ 测试覆盖 |
| 物理解析审计 | 非有限/负值可传播；温度模型缺边界；正弦系数 4.44 不精确；并联密度未考虑 S | 已加严格校验；改用 √2π；密度函数支持 sharing_factor |
| 绕组图审计 | 空绕组/缺端子/默认极性漏报；反并联误分类；三匝闭环误报；via 标签误判短路 | 检查器重写并新增 7 个测试；现在区分短路环、并联极性/匝数、标签冲突、非法字段 |
| 拟合/域审计 | v002 的 VERIFY 在旧门禁下未检查域覆盖（按修复后尺度为 0/5 域内）仍可能发布；GPR 不确定度失真；TEST 覆盖未检查 | 修复零方差域缺陷；新门禁要求域覆盖 100%；GPR 正则化；VERIFY2 未触碰评估 |
| FEMM 审计 | 单一 KCL 不能证明网格收敛；温度字段未联动 ρ；节点数未记录 | 节点/单元数入 run；ρ(T) 联动；4 档网格收敛研究（0.00002 相对变化） |
| 几何/优化审计 | 约束过滤无淘汰；目标冗余；DRC 缺 pad/antipad 默认检查；分支越界 | 加入不可行候选（8 个被淘汰）；Pareto 改 3 目标（10 点）；DRC/多边形板边/分支边界修复 |
| KiCad 审计 | 过孔未连接、走线压板边、丝印过小导致 DRC 25 违规/18 未连接 | 已确认根因并明确失败；未修成“假通过”；作为下一轮研究板布线改进项 |
| Maxwell/PLECS | 接口存在但未实测；PLECS 官方文档提示 RPC 默认关闭 | 仍标 UNVERIFIED；不生成任何伪造结果 |
| 文献/安全审计 | 证据分类、原文不一致、报告路径/清单哈希、DRC 易误读 | 证据类型细化；报告如实说明；清单自校验（见下）；DRC 单独标 `drc_clean=False` |

尚未在本轮整合的审计建议（记录为后续）：GeometrySpec→求解器统一 deck、任务状态持久化、数据表 upsert/WAL 细节、均匀化/自适应解析改进模型、真实 Maxwell/PLECS 运行、更系统的主动学习空间填充策略测试。

## 8. 自动化测试与验收证据

- `python -m unittest discover -s tests -v`：**Ran 82 tests in 9.604 s，OK**；跳过 0 项。日志：`artifacts/test_log.txt`。
- 测试覆盖：解析公式与严格校验、Dowell 高 Δ/变 ρ/谐波、17 个绕组图场景、几何与 DRC、15 个协议对象 JSON Schema、真实 FEMM 求解 + 网格收敛 + 温度、SQLite 搜索、无泄漏检查、域检测（含零方差回归测试）、门禁、模型回滚、KiCad 无界面创建/回读、文献目录/复现。
- 交付清单由 `scripts/build_report.py` 在报告和验证记录写完后重新生成并逐文件复核 SHA-256；验证结果在 `artifacts/validation/delivery_manifest_verification.json`。

## 9. 未实现、未验证与阻塞事项

- Maxwell 3D/涡流实跑：**UNVERIFIED**（仅 PyAEDT 接口探测与未执行脚手架）。
- PLECS 整机仿真：**UNVERIFIED**（仅只读模型头；RPC 方案需在用户授权下实测）。
- FEMM AC 涡流损耗：**未实现**（FEMM 当前只做 DC 2D 电流场）；高频 AC 需 Maxwell 或经基准验证的 2D/2.5D 解析模型。
- 实验 L4：**为空**；无测量、温升、阻抗曲线、制造偏差；无实验校准。
- TEST 与 VERIFY2 同为未见族 `r3_staggered`，属于同族不同参数点；它们在训练/选择中未使用，但不等同于两个完全不同的未见几何族。
- v003 的适用域只含固定的 d/plating/L/inlet/pad/copper-thickness 几何；模型不覆盖这些维度的外推；特征中 `inlet_over_width` 恒定，未作为几何域变量。
- KiCad 研究板 DRC 仍有 25 违规/18 未连接（DRC 未通过），无制造 Gerber/钻孔发布包。
- 800 V+ 高压/安规/绝缘/局部放电/热/磁饱和：未做；一律 NOT_RELEASED。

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

主要入口：`README.md`、`docs/architecture/`、`schemas/`、`projects/BENCHMARK-001/`、`databases/`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/DELIVERY_MANIFEST.json`。
