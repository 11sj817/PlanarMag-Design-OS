# PlanarMag Design OS（PM-DOS）V0.1.6 实际运行报告

- 报告生成时间（UTC）：2026-12-28T15:56:39+00:00
- 版本来源（动态读取）：`pyproject.toml` = `0.1.6`，`src/planarmag/__init__.py` = `0.1.6`，一致 = True
- 工程目录：`PlanarMag-Design-OS/`（独立 Git 仓库，独立于已有 100 W 与 16.5 kW 工程）
- 总体状态：**V0.1.6 已执行范围动态验收 = `VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`（VERIFIED 19 / FAILED 0 / UNVERIFIED 1）；所有硬件/制造相关结论均为 NOT_RELEASED**
- 历史增量（V0.1.2）：20 个并行子代理全部返回并由主会话复核整合——修复原始参数适用域漏洞与 VERIFY2 物理重复、重建前自动归档历史状态、FEMM 多端口耦合孔壁电阻原型、可验证的网格/圆弧细化、N=20 非均流损耗预算评估、KiCad 研究板 DRC 清零、动态验收报告与全量交付清单哈希；新增 Steinmetz/iGSE 磁芯损耗、绕组层序综合、矩形螺旋几何、Maxwell/PLECS 离线适配测试、离线 CI，并完成 GitHub 公开源码调研（见 docs/research/）。
- 历史增量（V0.1.4）：Maxwell 3D 单铜板与 FEMM 2-D AC 5×0.5 mm 同截面对照相差 +4.11%/+0.37%（确认 +42–45% 对 1-D 的偏差来自有限宽度边缘效应）；真实 Maxwell 3D 2via 双层铜 coupon 100 kHz 求解成功（UNVERIFIED_LIVE，单频/未做多档网格收敛）；FEMM AC 18 组铜箔参数扫描（VERIFIED_LIVE_AC）；核心损耗 41 条材料注册模块；10 条人工复核文献基准点；临时文件追加清理约 347 MB。
- 历史增量（V0.1.5）：20 个并行子代理推进——Maxwell 3D 2via 多频/多档网格验证首轮 3 个必需 case 失败（3dedy 异常终止/Memory allocation error），仅可选 100 kHz 粗网格精确复现成功；FEMM 双箔/多层/网格/空气盒扫描；r4_staggered OOD 真实检查；跨模型对比、核心材料/文献/外部数据扩展；PLECS RPC 可达但两次 simulate 超时；清理 ~521 MB。
- 本轮增量（V0.1.6）：20 个并行子代理 + 2 次 bounded follow-up——Maxwell 3D 2via 通过内存感知重试与 `--resume-from` 补跑补齐 100/400 kHz 两档网格（0.20/0.15 mm），达到 **`VERIFIED_LIVE_BENCHMARK`**（400 kHz coarse/fine R_ac=2.56131/2.56131 mΩ；100/400 kHz 网格变化 −0.0267%/−0.00026%；频率趋势 +6.0%/+6.03%；首轮 partial 失败与一次 construct 干扰仍保留、未覆盖）；FEMM 2-D AC 完成 4 层 3 档铜网格+空气网格、双箔 4 档铜网格+空气网格/空气盒、1 MHz 单箔、20/60/100°C 温度扫描；发现并如实记录 v003 域门禁对退化未见族 `r1_staggered` 的域内大偏差漏洞（+4.44%/+4.73%，KI-14 OPEN）；PLECS 在用户授权下完成唯一一次 600 s 长预算尝试仍服务端超时、无波形；新增热阻/LLC FHA/L0-L1 损耗预算/L4 测量导入校验/PLECS 波形分析模块、Dowell-多层对照、外部基准可用性与 3 版文献基准（30 条/23 来源，其中 2 条 L0 复现）。V0.1.6 临时 raw 清理约 1.63 GB（详见报告 §10b 与 artifacts）。
- 验收口径：V01-01..V01-20 及已知问题均由 `scripts/build_report.py` 从实际文件、SQLite、测试日志、模型评估预测复算与 DRC JSON 动态计算；未修复的问题在报告与 validation 中显式保留，不声称已修复。子代理机读记录：`artifacts/validation/subagent_audit_v016.json`（launched=20, returned=20, followups=2）；历史记录 v015/v013/V0.1.2 保留。
- 结论范围：只证明 V0.1.6 代码、数据、外部求解器调用与验收流程的真实状态；不证明任何 12 kW / 16.5 kW / 800 V 实物设计合格。

## 1. 本机资源与软件接口能力检查

| 项目 | 本轮实际状态 | 关键证据 |
|---|---|---|
| Python | 可用，3.13.13 | `artifacts/capability/capability_report.json` |
| MATLAB | VERIFIED_CLI，MATLAB_VERSION=24.1.0.2537033 (R2024a) | 子系统工具箱 114 个，Simscape Electrical=True |
| FEMM 4.2 + pyfemm | **VERIFIED_LIVE_CURRENT_FLOW_DC_2D**；数据工厂为真实 2D DC 电流场；另有独立 2D AC 磁学探针/扫描；V0.1.6 扩展多层网格/双箔收敛/1 MHz/温度扫描（见第 10b 节），不混入 L2 DC 代理数据 | 探针 KCL 残差 1.15e-14；全库 58 个 L2 样本最大 KCL 残差 8.26e-14（由 DB runs.settings_json 计算） |
| Ansys Maxwell / PyAEDT | INTERFACE_AVAILABLE_NOT_EXECUTED：PyAEDT 1.9.0 可导入，`ansysedt.exe` 存在（capability 探针未求解）；独立实跑完成单铜板/双铜箔/2via；V0.1.5 2via 首轮 `FAILED` 保留；**V0.1.6 2via 多频/两档网格 campaign 达到 `VERIFIED_LIVE_BENCHMARK`**（简化 coupon，见第 10b 节） | `artifacts/maxwell_v012/`、`artifacts/maxwell_via3d/`、`artifacts/maxwell_via3d_validation/`、`artifacts/maxwell_via3d_validation_v016/`、`artifacts/maxwell_via3d_validation_v016_complete/`、`artifacts/validation/maxwell_via_validation_v016_summary.json` |
| PLECS 4.7.5 | INSTALLED_UNVERIFIED_AUTOMATION：已安装，只读解析 `LLC16K.plecs`（95 组件/70 连接/关键 Lr/Lm/Cr）；V0.1.5 RPC 可达、load/close 成功但两次 simulate（75/45 s）服务端超时；**V0.1.6 用户授权下唯一一次 600 s 长预算 simulate 仍服务端超时（601.1 s）**，无波形；`live_simulation_executed=False` | `artifacts/plecs_llc16k_structure.json`、`artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`、`artifacts/plecs_live/llc_sim_run_long_v016.json`；源模型 SHA-256 未变，未改注册表/首选项或终止任何 PLECS 进程 |
| KiCad 10.0.3 | **VERIFIED_LIVE_HEADLESS_BUILD_AND_DRC**：无界面生成/保存/回读研究板 + DRC；**DRC 通过**（0 违规 / 0 未连接，`drc_clean=True`；capability 与 DRC JSON 一致=True；来源 `kicad_via_coupon.kicad_pcb`） | 能力已验证不等于 DRC 通过；不生成制造发布包 |
| Zotero | **只读**打开 `D:\文献\ZoteroData\zotero.sqlite`；编目 104 条（99 条有 PDF） | 未修改 Zotero；实际主库不是默认空库 `C:\Users\19863\Zotero\zotero.sqlite` |
| OpenAlex / 文献工作流 | DOI 核对 9/9 命中；12/12 组关键词检索成功，返回 36 条候选 | 证据在 `artifacts/literature/literature_learning_summary.json`、`openalex_doi_checks.json`、`openalex_search_results.jsonl`；不替代全文阅读 |
| 已有工程/资料 | 只读盘点 100 W 评审、16.5 kW 课题、学习简报；未改动 | 详见 `artifacts/capability/capability_report.json` 的 `project_resources` |

- **Maxwell V0.1.2 探测**：`ansys.aedt.core` 版本 1.9.0，状态 `INTERFACE_AVAILABLE`；非 GUI 会话开启/关闭证据见 `artifacts/capability/maxwell_probe_v012.json`（`live_solve_executed=False`，无建模/analyze）。
- **PLECS V0.1.2 探测**：状态 `INSTALLED_UNVERIFIED_AUTOMATION`；RPC 配置 `enabled`（enabled=True, port=1080），`live_simulation_executed=False`；未修改注册表/首选项、未发起 RPC 调用。
- 20 个并行子代理的可核验启动/返回记录：`artifacts/validation/subagent_audit_v016.json`（V0.1.6，launched=20, returned=20, followups=2），历史 `subagent_audit_v015.json`、`subagent_audit_v013.json`、`subagent_audit.json` 保留（主会话逐项复核后整合）。
- GitHub 开源调研详见 `docs/research/`（V0.1.5 含 25 个仓库定向核对）；仅作设计参考，未复制 GPL/无许可证代码，第三方结论未当作已验证结果。

**Dowell 复用说明**：未在上级 AHB 目录发现可独立复用的 Dowell 源码；因此实现经典闭式与层解析 1-D 模型，并用测试互校。

## 2. 架构与统一数据协议

- 15 个核心协议对象 + 4 个知识模型，导出 JSON Schema 到 `schemas/`；`Param` 必须带单位与 `Provenance`。对象数量与 schema 文件存在性见 V01-03 动态检查。
- 本轮保持原协议/表结构兼容，未进行破坏性重命名；新增 `Layout scan` 样本仅作为 `split=LAYOUT_SCAN` 存放，不进入模型训练/验证/测试。
- 14 模块状态与契约见 `docs/architecture/status_matrix.md` 与 `docs/interfaces/module_contracts.md`。

## 3. BENCHMARK-001：过孔直流基准与 L0/L2 几何优化

输入均为教学假设：400 kHz 仅作频域背景；66.64 A 是所研究孔组有效值，不是整机直流输出电流；不代表实际制造参数。

| 检查项 | 期望 | 实算 | 结果 |
|---|---:|---:|---|
| 0.30 mm 成品孔 + 25 µm 孔铜截面积 | 0.02553 mm² | 0.02552544 mm²（复算 0.02552544） | PASS |
| 单孔直流电阻（L_eff=1.60 mm，ρ20=1.724e-8 Ω·m） | 1.081 mΩ | 1.080647 mΩ（复算 1.0806474） | PASS |
| 理想均流、0.25 W 预算下最少孔数 | 20 | 20（复算 20） | PASS |
| N=20 时反推所需成品孔径（纯解析复算） | — | 0.286937 mm（d=0.25 mm 损耗 0.28358 W > 0.25 W；d=0.30 mm 损耗 0.23995 W ≤ 0.25 W） | PASS |

**L0 多目标筛选出口径修订**：候选集加入低于最少孔数的不可行点，并用 3 个最小化目标（损耗、反焊盘占位、孔数；权重 45%/35%/20%）避免铜体积与孔数重复计权。
- 候选 81 个，其中 8 个因超出 0.25 W 损耗预算被约束过滤，可行 73 个；Pareto 前沿 10 个（由 `optimization_result.json` 与 CSV 交叉核对，见 V01-07）。
- 示例加权选择：`d500um-t25um-N21-r3c7`，d=0.5 mm，孔铜=25 µm，N=21，3×7，间距 1.2 mm，损耗 0.1415 W，占位 27.88 mm²。
- 该选择依赖教学权重且 Pareto 前沿全部落在 0.50 mm/25 µm 系列，说明 L0 直流+教学几何规则不足以唯一决策；必须结合高频 AC、热、孔铜工艺与绝缘。0.30 mm/25 µm/N=20 仅保留为基准参照点。

![via scan](benchmark-001/via_scan_loss_vs_diameter.png)

![pareto](benchmark-001/pareto_via.png)

![copper exits](benchmark-001/copper_exit_variants.png)

### N=20 真实 FEMM 电流场布局扫描（L2 DC 2D）

固定 N=20、d=0.30 mm、25 µm 孔铜、1.60 mm 孔长、入口 3 mm、Pad 宽 6.5 mm、35 µm 铜厚，仅改变 4×5/5×4 排列、矩形/交错、节距 1.0/1.2/1.4 mm，共 12 个真实 FEMM 求解（12 报告通过、排名中 12 个 PASSED，最大 KCL 相对残差 4.17e-14）。固定 Pad 宽用于隔离排列效应；pad/antipad 制造规则与占位未在该 coupon 中建模。

| 排名 | 布局 | K_geom,total | 均流系数 S | 总有效直流 R (mΩ) |
|---:|---|---:|---:|---:|
| 1 | 5×4 rect，p=1.0 mm | 1.4628 | 3.305 | 0.4116 |
| 2 | 5×4 rect，p=1.2 mm | 1.4837 | 3.471 | 0.4175 |
| 3 | 5×4 rect，p=1.4 mm | 1.4973 | 3.540 | 0.4213 |
| 4 | 4×5 rect，p=1.0 mm | 1.5654 | 3.643 | 0.4404 |
| 5 | 5×4 staggered，p=1.0 mm | 1.5842 | 3.792 | 0.4457 |
| 最差 | 4×5 staggered，p=1.4 mm | 1.7727 | 4.527 | 0.4988 |

**结果（旧固定 0 V 电极近似）**：本组 DC 2D 条件下最优为 `layout20-r5c4-rect-p1.0`（K_geom=1.4628，相对最差降低 17.5%），但 `via_current_max_over_mean`=4.20，仍有显著不均流。该结果只说明排列/节距对 DC 扩展与均流有可测影响，且固定 0 V 电极会高估电流集中与孔壁损耗（见下节耦合模型），不能外推到高频 AC、温升、绝缘或可制造性。

![n20 layout](data_factory/femm_layout_n20/n20_layout_scan.png)

### N=20 非均流损耗预算与耦合孔壁电阻修正（DC 2D）

- **旧固定 0 V 近似（12 个布局）**：孔间电流不均流因子 S=NΣI_k²/I² 范围 3.3052–4.5268；66.64 A、20°C 时孔壁损耗约 0.7931–1.0862 W，满足 0.25 W 预算 0/12；固定 S 假设下所需孔数约 64–87。这是把每个孔设为固定 0 V 电极的上界型教学近似（高估电流集中），不能直接当最终设计结论。
- **耦合孔壁电阻（12 个 N=20 布局，真实 FEMM 多端口导纳，每布局 N+1=21 次求解）**：S=1.2145–1.5036，K_geom,total=1.1468–1.3287；20°C 孔壁损耗 0.2914–0.3608 W（0.25 W 通过 0/12）；60°C 按 ρ(T) 线性缩放 0.3372–0.4175 W；固定 S 假设下 N_min≈[24, 29]（20°C）。
- 同口径 3×3 对比（`artifacts/data_factory/femm_coupled_probe/`）：旧固定 0 V 的 K_geom,total=1.3907、S=2.5258，耦合模型 K_geom,total=1.1143、S=1.1106，旧模型高估总 K_geom 约 19.9%。耦合模型中片层损耗略升而孔壁损耗大幅下降，总损耗下降；N=20 排序不变但差距收窄。
- 口径限制：耦合模型仍是 0 Hz、2-D planar、等温、集总恒定 R_b(T) 静态孔壁近似，未做 AC 趋肤/邻近/涡流、3-D 或热反馈；代理模型 K_geom 以旧固定 0 V 数据集为目标，**不得与耦合模型指标混用**。数据见 `artifacts/benchmark-001/n20_loss_budget_assessment.json`、`n20_coupled_loss_summary.json` 与 `artifacts/data_factory/femm_coupled_probe/n20_coupled_probe.json`。

### FEMM 网格细化与敏感性研究

对 3×3、1.2 mm 节距 coupon 采用 4 档网格（0.40/0.25/0.15/0.10 mm）；节点数分别为 4449、5603、7756、12335、单元数分别为 8678、10992、15291、24450。最细两档的 K_geom 相对变化（由各档 geometry_factor_total 复算）0.000033（报告值 0.000033，判据 ≤2.0%），`mesh_converged`（复算）=True；细化有效性见摘要中的 `mesh_refinement_effective`（要求节点/单元数逐档单调增长）。该检查只证明当前 coupon 的网格敏感性，不代表 AC/3D 物理正确。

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

SQLite `databases/simulation_factory.sqlite`（存在=True，integrity_check=ok，OK=True）：82 条样本 / 82 次运行；L1 Dowell 24 条（`UNASSIGNED`，不参与模型拟合）；L2 FEMM DC 2D 58 条 = 模型数据 46 条（FIT 28、VAL 4、TEST 4、VERIFY 5、VERIFY2 5）+ N=20 布局扫描 12 条。L2 运行 PASSED 58/58、收敛 58/58（动态读取），最大 KCL 相对残差 8.26e-14。

**模型/域问题的代码层修复记录（V0.1.2；行业批注中未修复的历史数据问题见下方 known issues）**：
1. 旧适用域对训练中恒定的特征（std=0）用 1.0 代替标准差，导致 pitch_y 从 1.2 外推到 1.4 仍被判“域内”；现改用特征幅值相关的有效尺度下限，并把原始几何/材料参数域（d、孔铜、孔长、inlet、pad 宽、铜厚、温度等）并入适用域：改变其中任一参数超出训练值即判域外。
2. 旧发布门禁不检查适用域：v002 在 VERIFY 上 0/5 点位于训练域内却因数值误差小可被发布；现门禁强制 TEST 与未触碰验证集域内覆盖率 100%，且 v002 被降为 `CANDIDATE`（历史评估未被追溯改写）。
3. GPR 旧核噪声趋近 1e-8、长度尺度触上界，不确定度近似常数；现采用正则化 ARD RBF + 白噪声下限 1e-5，长度尺度边界 [0.3, 10]。
4. 训练集最初只有 px∈{1.0,1.2}、py=1.2；通过 10 个训练族边界点（px=1.4、py=1.0；不包含 r3_staggered）做**有意域扩展**真实 FEMM 扫描。
5. V0.1.1 的 VERIFY2 第 2 点与 VERIFY 第 5 点物理设计重复；V0.1.2 已替换为新的 r3_staggered 设计 (3×4, staggered, 1.2×1.0 mm) 并加入跨 split 物理签名重复拦截（`run_femm_job` 默认拒绝跨 split 重复），重建后 DB 重复组数应为 0。
6. `run_simulation_factory.py --fresh` 现在默认先把旧 DB、模型目录和 data_factory 输出移入 `artifacts/archive/<UTC时间戳>_fresh/` 并写 SHA-256 清单，再重建，避免不可逆删除历史证据。
7. 主动学习候选池从 DB 动态排除 TEST/VERIFY/VERIFY2 族，修正零方差特征标准化，并优先覆盖不同几何族与节距分层。

| 版本 | 模型类型 | DB 状态（models 表） | TEST（predictions 复算） | 未触碰 VERIFY2（predictions 复算） | VERIFY-A（信息性） | 门禁（复算） / 备注 |
|---|---|---|---|---|---|---|
| v001 | bootstrap_ridge_poly2 | `CANDIDATE` | n=4, R²=-0.3458, MAPE=6.272%, max rel=14.125% | - | - | N/A：缺少 VERIFY2 评估；TEST accuracy check failed: r2_ge_min, mape_le_max, max_rel_le_max; VERIFY2 evaluation missing |
| v002 | gpr | `CANDIDATE` | n=4, R²=0.9983, MAPE=0.259%, max rel=0.317% | n=5, R²=0.9974, MAPE=0.325%, max rel=0.491% | R²=0.9952，域内 0/5 | FAIL：VERIFY2 domain coverage 0.20 < 1.00 |
| v003 | gpr | `RELEASED_RESEARCH` | n=4, R²=0.9986, MAPE=0.228%, max rel=0.366% | n=5, R²=0.9892, MAPE=0.595%, max rel=1.093% | R²=0.9959，域内 5/5 | PASS（TEST 与 VERIFY2 数值与域覆盖复算满足）；仅研究代理，不是制造放行 |

> 上表 DB 状态列直接读取 `models.status`；指标列由 `evaluation*.json` 的逐点 predictions 用实际值/预测值复算（非硬编码），并与文件内 metrics 及 DB metrics 比对；门禁列使用复算指标与复算域内覆盖率。

- 主动学习轮次 `AL-20261228T032346Z`（模型 v001）：预算 6，选中 6 点，全部 PASSED=True，全部入库 FIT=True，不含 TEST 族=True，预算匹配=True。
- 有意域扩展轮次 `DOMAIN-EXP-20261228T032401Z`（模型 v002）：选中 10 点，全部 PASSED=True，全部入库 FIT=True，族=['r1_rect', 'r2_rect', 'r2_staggered', 'r3_rect']，不含 TEST 族=True。
- 适用域门禁拒绝记录：v002 状态保持 CANDIDATE：VERIFY-A 域内 0/5（R²=0.9952），VERIFY2 域内 1/5。数值误差小不抵消域覆盖不足；旧模型未被追溯改成通过。
- 目标模型 v003（DB 状态 `RELEASED_RESEARCH`）：VERIFY2 复算 R²=0.9892、MAPE=0.595%、域内 5/5（all_in_domain=True）；VERIFY-A（信息性）R²=0.9959、域内 5/5。
- v003 训练参数覆盖（由 DB 训练样本汇总）：{"n_rows": [1.0, 3.0], "n_cols": [2.0, 4.0], "n_vias": [2.0, 12.0], "pitch_x_mm": [1.0, 1.4], "pitch_y_mm": [1.0, 1.2]}；恒定特征=['inlet_over_width']；训练折内固定几何参数={"finished_diameter_mm": 0.3, "plating_um": 25.0, "barrel_length_mm": 1.6, "inlet_length_mm": 3.0, "pad_width_mm": 4.0, "copper_thickness_um": 35.0, "edge_margin_mm": 1.2, "temp_c": 20.0}。模型**不覆盖**这些固定参数的外推（原始参数域已并入适用域检查，改变孔铜/孔长/铜厚/温度等超出训练范围会被判域外并回退真实仿真），见 KI-05。
- 不确定度说明：v003 在 VERIFY2 上预测标准差约 0.0388–0.0492，实际绝对误差 0.0025–0.0176；区间偏保守，只用于主动学习探索和风险提示，不作为校准置信区间。
- 适用范围与回退：超域（V0.1.2 联合检查 8 维特征范围、零方差特征有效尺度及原始几何/材料参数域）不得用于设计决策，必须回退真实仿真；当前数据层级为 L2 DC 2D 固定 0 V 电极近似（代理模型 K_geom 目标），不能用于 AC、温升、耦合模型或制造放行。

![parity](data_factory/figures/model_v003_parity.png)

![kgeom dataset](data_factory/figures/femm_kgeom_dataset.png)

![active learning](data_factory/figures/active_learning_round.png)

**由审计/数据导出的下一轮工作**：扩展未覆盖的几何参数（d、孔铜、inlet、pad width）需新增独立特征和分层扫描；增加更多几何族并让 TEST/VERIFY2 分属不同未见族；对主动学习采用空间填充/分层采集（上一轮 6 点均集中在 px=1.0）；将 AC/3D 与实测转入 Maxwell/L4 流程。

## 7. V0.1.2 新增能力与 GitHub 开源资料结合

- **耦合孔壁电阻原型**：`src/planarmag/solvers/femm/coupled.py` 用多端口导纳提取（入口 + N 个孔，N+1 次 FEMM 求解）串联集总 R_b 求解电流分配；3×3 coupon 与两个 N=20 代表布局均通过 KCL/能量守恒/直接 FEMM 复验。旧固定 0 V 模型给出的是偏高的总损耗/电流集中上界；耦合模型结果与旧代理模型目标 K_geom 不可混用。证据：`artifacts/data_factory/femm_coupled_probe/`。
- **网格细化与并发保护**：`run_mesh_convergence` 同时细化块网格与孔圆弧最大角度（默认由 12° 逐档减半），记录节点/单元数并检查单调增长与 `mesh_refinement_effective`；`FemmSession` 增加跨进程文件锁。4 档真实 FEMM 节点 4449→5603→7756→12335，最细两档 K_geom 变化约 3.27e-5。
- **磁芯损耗基础模块**：`analytical/core_loss.py` 实现经典 Steinmetz、iGSE（闭合周期分段线性 B(t)）与 log 空间参数拟合；仅数值/解析工具，**未内置任何真实材料参数**，未做工程校准。
- **绕组与几何扩展**：`winding/synthesis.py` 提供 block/interleaved/custom 层序→合法 `ConnectionGraph` 综合并可转 Dowell 箔层；`geometry/spiral.py` 提供矩形/45° 倒角平面螺旋几何、自交检查、中心线长度与理想直流电阻（无圆弧圆角/端接/过孔项）。
- **Maxwell / PLECS 适配器**：Maxwell 侧核对 `ansys.aedt.core 1.9.0` API 并在非 GUI 会话中实际开启/关闭 AEDT 2026 R1（未建模、未求解）；PLECS 侧只读探测到 4.7.5 安装与注册表 RPC 已启用（端口 1080），但当前无监听，未发起网络调用或仿真。两者真实求解均仍为 UNVERIFIED。
- **KiCad 10.0.3 研究板**：重做同网络 F.Cu/B.Cu 互连、入口 SMD 焊盘与板框/丝印后，实际 DRC `violations=0`、`unconnected=0`、`drc_clean=True`；研究板仍标 NOT FOR FABRICATION，不代表制造放行。
- **CI 与独立审计**：新增 `.github/workflows/ci.yml` 与 `scripts/run_ci_checks.py`（仅离线子集，不把 FEMM/KiCad 等本机求解器算作 CI 通过）；新增 `scripts/audit_delivery.py` 对 DB、跨 split 重复、FEMM 原始文件/KCL、模型指标、清单与 DRC 做独立只读复算。
- **GitHub 开源资料结合**：`docs/research/README.md` 及三份分领域调研文档核对 40 余条仓库调研记录（跨文档有重叠；许可证、commit、源码/文档事实）；采用了 `ansys.aedt.core` 1.9 API 边界、MAS/MKF 平面/箔片模型与数据模型、PLECS 官方 RPC 说明等设计参考，具体本地模块均为原创实现，未复制 GPL/无许可证代码。

## 8. 20 个并行子代理任务与整合记录（V0.1.2）

本轮重新启动 20 个并行通用子代理（全部返回；其中耦合模型代理进行 1 次追加 N=20 代表布局实跑），可核验记录见 `artifacts/validation/subagent_audit.json`（launched=20, returned=20）。所有改动由主会话逐一复核并纳入全流程重跑：

| # | 子代理任务 | 整合结果 |
|---:|---|---|
| 1 | 原始几何/材料参数适用域 | 并入 features/fitting，外推 plating=18µm/barrel=2.4mm/copper=70µm 均判域外 |
| 2 | VERIFY2 重复修复 + 去重拦截 | 替换重复点；`run_femm_job` 拒绝跨 split 物理重复 |
| 3 | 重建前自动归档 | `experiments/archive.py` + `--fresh` 归档并写 SHA-256 清单 |
| 4 | KiCad 连通与 DRC | 研究板真实 DRC 0 违规/0 未连接（仍非制造放行） |
| 5 | FEMM 网格/圆弧细化 | 节点/单元单调增长；增加 FemmSession 跨进程锁 |
| 6 | 耦合孔壁电阻原型 | 多端口导纳 + R_b 联立；3×3 与 N=20 两布局实跑通过 |
| 7 | N=20 非均流损耗预算 | 固定 0 V 上界（0.793–1.086 W）与评估脚本/JSON |
| 8 | 动态报告与图题修正 | V01-01..20 与已知问题动态计算；修正 v002 误导图题 |
| 9 | Steinmetz/iGSE 磁芯损耗 | `analytical/core_loss.py` + 17 项测试（无材料库） |
| 10 | 绕组层序综合 | `winding/synthesis.py` + 连接图检查闭环 |
| 11 | GitHub 平面磁件资料 | `docs/research/github_planar_sources.md` |
| 12 | GitHub Maxwell/PLECS 资料 | `docs/research/github_maxwell_plecs_sources.md` |
| 13 | GitHub FEMM/Dowell/损耗资料 | `docs/research/github_femm_loss_sources.md` |
| 14 | Maxwell/PyAEDT 适配器 | 非 GUI 会话探测通过；28 项离线测试；无真实求解 |
| 15 | PLECS 适配器 | 只读探测 RPC 配置；15 项离线测试；无真实调用 |
| 16 | V0.1.1 独立证据审计 | `docs/reviews/v011_independent_audit.md`（暴露重复/域/网格/清单问题） |
| 17 | 独立交付审计脚本 | `scripts/audit_delivery.py` + 15 项测试 |
| 18 | 离线 CI | `.github/workflows/ci.yml` + `scripts/run_ci_checks.py` |
| 19 | 主动学习防泄漏/分层 | 动态排除 held-out 族、修正零方差标准化 |
| 20 | 矩形平面螺旋几何 | `geometry/spiral.py` + 24 项测试 |

V0.1.3 后续已推进：完成真实 Maxwell 3D 单铜板/双铜箔求解（数据见 artifacts/maxwell_v012）、FEMM 2D AC 探针、全部 12 个 N=20 耦合布局与网格敏感性、PLECS 静态结构提取及多源文献/公开数据集（见下一节）。仍未完成：Maxwell 3D 生产级验证、PLECS 实时仿真、L4 实验校准。

## 9. 自动化测试与验收证据

- `python -m unittest discover -s tests -v`：**Ran 1635 tests in 60.117 s，OK**；通过行 1622，结果行 1635，跳过 13 项；Ran/OK 格式完整=True；失败测试=无；原因=无。日志：`artifacts/test_log.txt`。
- 测试覆盖：V0.1 全部既有测试（解析公式与校验、Dowell、绕组图、几何、协议 Schema、真实 FEMM、SQLite/门禁/回滚、KiCad、文献/复现）+ V0.1.2 新增离线/集成测试（原始参数域、跨 split 去重、归档、KiCad DRC 清零、网格/圆弧细化、耦合孔壁电阻、非均流预算、动态报告、核心损耗、绕组综合、螺旋几何、Maxwell/PLECS 适配器、审计脚本、主动学习策略、CI 子集）。
- 交付清单由 `scripts/build_report.py` 在报告和验证记录写完后按 `deliverable` 全量列表（696 个路径：源码、测试、文档、知识库、数据库、Schema 及含 FEMM 原始 .fec/.anc 在内的 artifacts）逐文件计算 SHA-256 并立即复核；`artifacts/archive/**`（历史快照）、清单自身、`delivery_manifest_verification.json` 与 `independent_audit.json` 有意排除在清单递归之外并记录在文档中。复核结果写入 `artifacts/validation/delivery_manifest_verification.json`，缺失或不匹配时脚本以非零退出。

## 10. V0.1.3/V0.1.4 新增真实求解与文献/公开数据（紧凑留存）

- **Maxwell 3D 单铜板（20×5×0.5 mm，1 A 峰值，AEDT 2026 R1 AC Magnetic/EddyCurrent）**：真实求解 `analyze_returned=True`、`is_solved=True`，状态 `UNVERIFIED_LIVE`（verified_live=False，failed_postchecks=['highest_frequency_within_20pct_of_analytic']）。1.0 kHz: R_ac/R_dc=1.0010（相对双面1D解析 +0.10%）；10.0 kHz: R_ac/R_dc=1.0732（相对双面1D解析 +7.12%）；100.0 kHz: R_ac/R_dc=1.6933（相对双面1D解析 +44.86%）；400.0 kHz: R_ac/R_dc=3.3372（相对双面1D解析 +41.69%）。100/400 kHz 比无限宽双面 1D 解析高约 42–45%；长度加倍控制仅变化约 −1%，归因于 5 mm 有限宽度 3-D 边缘电流拥挤（未导出场图，属推断），另有约 2–3% 网格敏感度。原始工程 37 个文件/63.1 MB 已记录 SHA-256 后删除。
- **Maxwell 3D 双铜箔（两片 20×5×0.5 mm、0.2 mm 真空间隙、反向 1 A 峰值）**：真实求解 `is_solved=True`，状态 `VERIFIED_LIVE`（verified_live=True）。100 kHz: 每片 R_ac/R_dc=1.8969（相对 Dowell m=1 -19.46%）；400 kHz: 每片 R_ac/R_dc=4.1829（相对 Dowell m=1 -12.57%）。在运行后验 20% 容差下通过；独立校验器默认 15% 容差下 19.46% 会 FAIL，故口径为“20% 阈值内通过”；原始工程 37 个文件/130.8 MB 已记录哈希后删除。
- **Maxwell 独立校验汇总**（`--slab-tolerance 0.20`，见 `artifacts/validation/maxwell_validation_summary.json`）：overall=FAILED，VERIFIED/FAILED/UNVERIFIED=1/3/4；双铜箔=VERIFIED，单铜板与两个控制算例因 3-D 有限宽度边缘效应超 1-D 参考 20% 判据为 FAILED，粗网格/探索/清理清单/交叉核对辅助记录=UNVERIFIED（交叉核对 JSON 为 auxiliary_probe_record，不改变主结果 pass/fail 判定）。未通过项如实保留，不调阈值伪造通过。
- **FEMM 2-D AC 磁学探针（10×0.5 mm 铜箔，深度 1 m，`VERIFIED_LIVE_AC`）**：0 Hz R_dc=3.4480 mΩ；100 kHz R_ac=6.6219 mΩ（R_ac/R_dc=1.9205）；400 kHz R_ac=12.7801 mΩ（R_ac/R_dc=3.7065）；400 kHz 粗/细铜网格相对差 0.0041。有限宽 2-D 边缘电流拥挤使其介于双面对称 1-D 与单面 Dowell m=1 参考之间；不是完整 AC 生产适配器。原始 .fem/.ans 17.32 MB 已记录哈希后删除。
- **FEMM 耦合孔壁电阻全部 12 个 N=20 布局（DC 0 Hz 2-D）**：12/12 VERIFIED；S=1.2145–1.5036，K_geom,total=1.1468–1.3287；66.64 A RMS/20°C 孔壁损耗 0.2914–0.3608 W（0.25 W 通过 0/12；固定 S 的 N_min [24, 29]）。原始临时目录 16.97 MB 已记录 SHA-256 后清理。
- **FEMM 耦合 N=20 网格敏感性（最佳布局）**：节点 [6209, 9553]、单元 [12185, 18832]；S/K_geom_total 相对变化 0.000112/0.000174（≤2% 通过）；临时文件 3.20 MB 已清理。仅两档该布局，不等同完整 AC/3-D 收敛。
- **PLECS LLC16K 只读结构提取**：解析 95 个组件、70 条连接、201 个参数；模型 SHA-256 `8b416f4b64bcb9bb…` 未变。V0.1.4 时端口未监听；V0.1.5 端口可达、load/close 成功但 simulate 被运行时限中止（无波形/未物理验证），见下方 V0.1.5 小节与 `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`。
- **Maxwell–FEMM AC 交叉验证（同截面 5×0.5 mm，100/400 kHz）**：FEMM 2-D R_ac/R_dc=1.7628/3.3494，Maxwell 3-D 单铜板=1.6933/3.3372，相差 **+4.11% / +0.37%**（≤5%）；FEMM 2-D 对无限宽双面 1-D 解也高 +50.8%/+42.2%，支持“+42–45% 偏差来自有限宽 3-D 边缘电流拥挤而非 Maxwell 求解错误”的解释；仅 5% 工程阈值检查，不是完整不确定度分析。临时 .fem/.ans 29.81 MB 已哈希后清理。
- **Maxwell 3D 2via 双层铜 coupon 真实求解（100 kHz）**：`is_solved=True`，原始 SolidLoss=1.208164e-03 W，峰值约定 R_ac=0.002416 Ω（R_ac/R_dc_naive=0.9624，仅尺度参考非验证）；总单元 179101、铜内四面体 31085，2 个自适应 pass 收敛；状态 `UNVERIFIED_LIVE`（单频、未做多档网格收敛/直流锚点，不能称生产级验证）。临时工程 40 文件/268.3 MB 已哈希后删除，无残留 AEDT 进程。
- **FEMM AC 铜箔参数扫描（w=5/10/20 mm × t=0.1/0.35/0.5 mm × 100/400 kHz，18 组真实求解）**：状态 `VERIFIED_LIVE_AC`，100 kHz R_ac/R_dc=1.1720–2.1149，400 kHz=1.4592–4.1379；数据呈“越宽 R_ac/R_dc 越大”（更接近单面 Dowell，已如实修正预设方向）；无磁芯/邻近绕组/过孔/端接。临时 raw 49.22 MB 已哈希后清理。
- **文献/公开数据集（均含 provenance，仅紧凑数据）**：数据集校验 status=VERIFIED，files=26、records=912、failures=0、warnings=84。新增 OpenAlex 元数据 108 条、Zotero 114 篇 PDF 的 496 条短片段、4 篇 OA 论文的 40 条短片段、MKF(MIT) 86 个 R_ac/R_dc 参考点+4 个 MAS(Apache)样例、41 条厂商 Steinmetz 参数（10 材料）、10 条人工回原页复核的基准点（`curated_benchmark_points_v014.jsonl`）；均为元数据/未整理片段或外部参考，不作为已验证设计数据。`docs/research/` 另有 v013/v014 只读调研。
- **核心损耗注册模块**：`analytical/core_materials.py` 读取 41 条 Steinmetz 记录，必须显式指定材料/温度；条件越界默认拒绝，仅 `allow_extrapolation=True` 时外推并给出警告；N87 反推 k、3C90 来源差异、3C98 重叠记录等均显式提示，无默认材料、不改数据集。
- **空间清理**：V0.1.3 已清理 Maxwell 3D ~465 MB、FEMM 耦合 16.97+3.20 MB、FEMM AC 17.32 MB、OA PDF 17.25 MB；V0.1.4 追加清理 Maxwell–FEMM 交叉验证 29.81 MB、Maxwell 3D 过孔临时工程 268.26 MB、FEMM AC 参数扫描 49.22 MB，均记录大小与 SHA-256 后删除，仓库仅保留紧凑 JSON/MD/CSV；已跟踪的 V0.1/V0.1.2 原始 FEMM 证据未追溯删除。清理工具见 `scripts/compact_solver_artifacts.py` 与 `docs/workflows/artifact_retention.md`。

### V0.1.5 新增真实求解、验证、数据与审计（紧凑留存）

- **Maxwell 3D 2via 多频/多档网格验证（V0.1.5）**：status=`FAILED`，campaign_complete=True，executed/solved/failed=4/1/3。3 个必需 case（400 kHz coarse、100 kHz fine、400 kHz fine）在 AEDT `analyze` 阶段失败：`3dedy` 异常终止（2 例）及 `Memory allocation error`（1 例，日志明确；结合当时可用内存约 2.7–3.9 GB 推断与内存压力有关，非已证实 OS OOM）。可选 `100k_coarse_repro` 真实 SOLVED 并与 V0.1.4 精确复现：R_ac=2.416328 mΩ，relative_difference=0.000000，网格统计一致=True。网格/频率收敛无法评估，独立校验器总体仍 `FAILED`；临时工程 89 文件/268.63 MB 已哈希清理，无 AEDT 残留进程。
- **Maxwell 3D via 独立校验器（V0.1.4 + V0.1.5）**：overall=`FAILED`，VERIFIED/UNVERIFIED_LIVE/FAILED=0/1/1；V0.1.4 单频/单网格判 `UNVERIFIED_LIVE`，V0.1.5 有真实求解器错误判 `FAILED`，不降低判据。
- **FEMM 2-D AC 双铜箔邻近效应（VERIFIED_LIVE_AC_2D_TWO_FOIL）**：两片 5×0.5 mm、0.2 mm 间隙、反向 1 A 峰值，100/400 kHz 每片 R_ac/R_dc：100 kHz: FEMM 1.9250 vs Maxwell 1.8969（+1.48%）; 400 kHz: FEMM 4.0158 vs Maxwell 4.1829（-3.99%）；44 项校验通过，与 Maxwell 3-D 双箔每片值差 ≤10%（主要邻近效应可由 2-D 截面解释）。4 项网格/深度/空气盒/功率检查记录在 JSON；临时 raw 12 文件/28.18 MB 已哈希清理。
- **FEMM AC 单箔铜网格收敛（VERIFIED_LIVE_AC）**：2 个 case × 4 档铜网格（节点/单元逐档严格增长），w10mm_t0p5mm_f400khz: 铜网格 0.03/0.02/0.012/0.008 mm，最细两档变化 0.260%；w5mm_t0p5mm_f400khz: 铜网格 0.03/0.02/0.012/0.008 mm，最细两档变化 0.150%；预注册阈值 1%，2/2 收敛；0.020 mm 档与 v014 完全一致。临时 raw 16 文件/42.10 MB 已哈希清理。仅铜网格/两 case，不覆盖空气网格或 100 kHz/薄箔。
- **FEMM AC 4 层箔 block vs interleaved（VERIFIED_LIVE_AC）**：6/6 求解通过；100 kHz: block F_R=4.9784 vs interleaved 1.8812（降低 62.2%，Dowell 同向）；400 kHz: block F_R=11.1877 vs interleaved 4.0163（降低 64.1%，Dowell 同向）。FEMM 绝对 F_R 均低于 Dowell（无磁芯/开放窗口边界扩散，推断待场图验证）；两档网格噪声 ≤0.242%。临时 raw 最终 12 文件/56.41 MB，加先前失败尝试 1 次/56.41 MB 均哈希清理。
- **FEMM AC 空气盒敏感性**：4 个代表 case × 3 种盒（30×20 / 60×40 / 80×50 mm）共 12/12 次求解通过；相对标准盒最大 |ΔR_ac|：60×40 = 0.771%，80×50 = 0.859%；宽度趋势在三种盒下均保持（`width_trend_robust_to_airbox=True`）。临时 raw 24 文件/58.47 MB 已哈希清理。
- **跨求解器 AC 对比（FEMM/Maxwell/Dowell；status=`VERIFIED`）**：同几何匹配 4 点（5×0.5×20 mm 单箔 100/400 kHz；双箔 0.2 mm 间隙 100/400 kHz 每箔）FEMM vs Maxwell 最大 |rel|=4.105%，平均 2.488%；50 个不匹配配对全部 `comparable=False` 并排除统计。1-D 适用性见下条。
- **Dowell/对称 1-D vs FEMM AC 18 组扫描（status=`COMPLETED`）**：相对对称双面 1-D 平均 +57.21%、最大 91.58%（全部低于 FEMM）；相对单面 Dowell m=1 平均 signed +3.70%、平均绝对 23.49%、范围 -29.83%…+58.36%；FEMM 落在两参考之间 10/18，高于两者 8/18。仅本固定网格 18 点经验观察，不是通用设计规则。
- **v003 未见几何族 OOD 门禁真实 FEMM 检查（status=`VERIFIED_OOD_REJECTED`）**：r4_staggered（4×2 staggered 1.0×1.0 mm）真实 FEMM 得 K_geom=1.329260；特征域 in_domain=False（outside_z=1.462，越界特征=['n_rows']），原始参数域 in_domain=False；正确回退真实仿真，未发现门禁漏洞。硬预测仅观察（would_be_used=False）：K_pred=1.4302，偏差 +7.593%。临时 raw 3 文件/457145 B 已哈希清理。
- **核心损耗计算示例与边界修复**：6 个真实数据集示例（in-domain 3、显式外推 2、拒绝 1），每条带来源/警告；独立审计后 `core_materials.py` 为 Ferroxcube 温度多项式施加实现方保守边界 [-40, 200]°C（非厂商声明，可被记录字段覆盖），并补充 3C98 重叠警告、3F36 1 Hz 缺口、单点延伸段与 3F4 下界推断说明；真实数据集未改，相关 71 项测试通过。
- **人工复核文献基准 v015**：新增 10 条（每行均回原 PDF 页核对），与 v014 合计 20 条 / 16 来源，全部 `CURATED_NOT_REPRODUCED`；合并后实测/测量类 9/20、仿真 7/20、解析/工程计算 3/20、工程演示 1/20。可复现性评估：1 条可立即 L0 复算（Fineline 单孔热阻 193 K/W），1 条仅单位/体积 sanity，8 条缺几何/温度/波形等不能直接复现；详见 `docs/research/curated_benchmarks_v015.md`、`benchmark_reproducibility_v015.md`。
- **OA 论文片段抽取 v015**：OpenAlex 9/9 查询成功，6 篇 OA 论文 / 48 条带页码短片段（`UNVERIFIED_SNIPPET_NOT_CURATED`，非人工基准）；3 个下载失败如实记录；9 个下载文件/响应体共 10.25 MB 已哈希删除。
- **GitHub 公开平面 3D 参考数据 v015**：核对 25 个仓库，仅收录 MIT×3 + Apache-2.0×1 共 4 个许可兼容源、114 条 `UNVERIFIED_EXTERNAL_REFERENCE` 外部参考（含 FastHenry 螺旋、FBW ANSYS SolidLoss 扫频、litzgen 实测转述、PyETK 输入配置）；白名单许可下未找到过孔 3D FEM/实测过孔数据，GPL/无许可证/CC-BY 数据仅记录未复制。全部为二手/第三方参考，未复跑求解器，不混入 PM-DOS L2/L3 训练。
- **PLECS 真实 RPC 传输与有界 LLC 仿真尝试**：端口可达，`plecs.get` 返回 HTTP 200 应用层 fault（故意查询不存在组件，证明服务在线）；`plecs.load`/`plecs.close` 对唯一临时副本成功，源模型 SHA-256 未变；两次 `plecs.simulate`（完整 0–0.475 s 窗口 75 s、5 ms 局部窗口 45 s）均收到服务端 fault `-34000: Simulation exceeded maximum runtime`，未返回波形（live_simulation_executed=False，simulation_status=`FAILED`）。临时副本 2×100,912 B 已哈希清理，未改注册表/首选项、未终止或操作用户模型。保持 `UNVERIFIED`/无物理验证。
- **其他 V0.1.5 文档/审计**：独立进度审计 `docs/reviews/v014_progress_audit.md`（成熟度主观约 22–27%）；核心材料独立审计 `docs/reviews/core_materials_audit.md`；Maxwell 2via 解析复核 `docs/research/via_3d_result_review_v015.md`（改进 1-D 串并联参照 2.41788 mΩ vs R_ac 2.41633 mΩ，差 −0.06%，但非校准基准）；L4 低能量实验验证计划 `docs/workflows/l4_validation_plan_v015.md`（仅计划，未执行任何实验，样件仍 NOT_RELEASED）。
- **空间清理（V0.1.5）**：Maxwell via validation 268.63 MB、FEMM 双箔 28.18 MB、FEMM 网格 42.10 MB、FEMM 多层 56.41 MB×2 次（含一次清理阶段 MemoryError 的已解算尝试）+ 空气盒 58.47 MB、OOD 0.46 MB、OA 下载 10.25 MB、PLECS 临时副本 0.20 MB，合计约 **521.1 MB**（另 GitHub 下载临时目录 0.29 MB 由主会话收尾清理），均先记录大小/SHA-256 再删除；仓库仅保留紧凑 JSON/MD/CSV。

### V0.1.6 新增真实求解、验证、模型/模块与审计（紧凑留存）

- **Maxwell 3D 2via 多频/两档网格验证（V0.1.6，`VERIFIED_LIVE_BENCHMARK` / verified=True）**：内存感知首轮（partial 目录仍保留，状态 `UNVERIFIED_LIVE`：400k_coarse、100k_fine SOLVED，400k_fine 因操作干扰 construct 失败）后通过 `--resume-from` 仅补跑缺失 400k_fine；最终 400k_coarse: SOLVED R_ac=2.561313 mΩ / SolidLoss=1.280657e-03 W；100k_fine: SOLVED R_ac=2.415684 mΩ / SolidLoss=1.207842e-03 W；400k_fine: SOLVED R_ac=2.561307 mΩ / SolidLoss=1.280653e-03 W。100 kHz 网格 179,101→303,938 单元，R_ac 变化 -0.02666%；400 kHz 179,100→303,941 单元，变化 -0.00026%（均 ≤5%）；频率趋势粗/细网格 R_ac(400k)/R_ac(100k) = +6.000% / +6.028%，全部必需判据通过；可选 100k coarse 精确复现因预算不足跳过（允许）。合并完成 campaign 清理 123 文件/1178122327 B（其中首轮 88 文件/723384279 B + 本轮补跑新增 41 文件/454,767,850 B；首轮含失败 construct 29,802 B，实际物理删除合计 1,178,152,129 B），无残留进程/临时目录。独立校验器 `maxwell_via_validation_v016_summary.json` overall=`VERIFIED`；仅简化 coupon 基准，非完整变压器/制造放行。
- **Maxwell 过孔 DC/低频锚点与端子功率平衡计划（dry-run，V0.1.6）**：`artifacts/maxwell_via_anchor_plan_v016.json` 仅计划（全部 executed=False、无 AEDT 调用）：DC Conduction + 100 Hz–1 kHz 低频 EddyCurrent 锚点、100 kHz 端子电流/复功率/损耗平衡后处理与 12 条拟定验收门限；无法作为 R_dc 或验证结果。
- **FEMM 4 层箔 3 档铜网格 + 空气网格（V0.1.6，`VERIFIED_LIVE_AC`）**：100 kHz，8/8 SOLVED；铜网格 0.035/0.020/0.012 mm，最细两档 block/interleaved 总 F_R 相对变化 **−0.0786% / −0.0466%**（逐层最大 0.0911%，均 ≤1.5%）；空气网格 0.25→0.50 mm 变化 −0.0465%/−0.0272%（均 ≤1.5%）；绝对 F_R 低于 Dowell 在三档下持续（block −29.95%、interleaved −20.17%，非网格噪声；物理解释仍为推断）。临时 raw 最终 16 文件/145,614,279 B + 先前失败尝试 1 次/142325989 B 已哈希清理。
- **FEMM 双铜箔 4 档铜网格 + 空气网格/空气盒（V0.1.6，`VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE`）**：9/9 SOLVED（400 kHz 铜网格 0.035/0.025/0.015/0.010 mm + 100 kHz 0.025/0.015/0.010 mm + 空气网格/空气盒）；400 kHz 最细两档 R_ac 变化 **0.0722%**、100 kHz 最细两档 **0.0085%**（≤1% 收敛）；空气网格 0.50→0.25 mm 变化 +0.0351%、空气盒 30×20→60×40 +0.4148%；最细档 vs Maxwell 400 kHz −4.06%、100 kHz +1.47%；与 v015 重叠档完全可复现。临时 raw 18 文件/58313602 B 已哈希清理。
- **FEMM 1 MHz 单箔探针（V0.1.6，`VERIFIED_LIVE_AC_1MHZ`）**：12/12 SOLVED；3 组截面（3.6×0.07 / 2.56×0.08 / 10×0.5 mm）在 100/400 kHz 与 1 MHz；1 MHz R_ac/R_dc = **1.5197 / 1.5005 / 5.8656**，1 MHz 两档铜网格噪声 0.242%/0.333%/0.407%（≤1%）；KCL/功率/复 V-I 校验全过。Li 2026 总绕组 54.3 mΩ 基准仍未复现（单箔参照不可直接验证 8 层总绕组）。临时 raw 24 文件/70.85 MB 已哈希清理。
- **FEMM AC 温度扫描（V0.1.6，`VERIFIED_LIVE_AC`）**：14/14 SOLVED（2 截面 × 20/60/100°C × 100/400 kHz 主网格 12 + 2 网格噪声）；R_ac/R_dc 总体 1.1298–3.7217；20→100°C 时 R_dc +31.44%，绝对 R_ac +13.47%…+26.71%（随温度升高），R_ac/R_dc 随温度递减（−3.60%…−13.67%，8/8 对）；ρ(T) 仅均匀等温线性模型，无自热/热网络。临时 raw 28 文件/31.63 MB 已哈希清理。
- **v003 独立未见族 FEMM 检查（V0.1.6，status=`FAILED` / `IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`）— 发现域门禁漏洞（KI-14 OPEN, HIGH）**：3/3 真实 FEMM DC 通过 KCL（P1/P2 未见退化族 `r1_staggered`，P3 族内未见组合对照）；P1 r1_staggered: K_femm=1.209821 / K_pred=1.263540，误差 +4.440%（IN_DOMAIN_LARGE_DEVIATION）；P2 r1_staggered: K_femm=1.570260 / K_pred=1.644483，误差 +4.727%（IN_DOMAIN_LARGE_DEVIATION）；P3 r2_rect: K_femm=1.566584 / K_pred=1.566131，误差 +0.029%（IN_DOMAIN_PASS）；特征域与原始参数域均把 P1/P2 判为域内并允许预测，相对误差超过预注册 2% 容限，属联合特征组合漏放（非 FEMM 或一般插值问题）；v003/DB 未改动、未重训（历史状态仍 `RELEASED_RESEARCH`，但不得再用于该联合特征/此类输入，后续需收紧门禁或重训）。临时 raw 9 文件/1169648 B 已哈希清理。
- **Dowell 1-D vs FEMM 4 层多层扫描（V0.1.6，`COMPLETED`）**：6 个真实 case / 24 层记录；总量 signed 偏差 -29.89%…-16.06%，平均 -23.12%，最大绝对 29.89%（FEMM 在 6/6 低于 Dowell）；逐层 −31.13%…−14.74%；两种模型均给出 interleaved < block（FEMM 降幅 62.2%/64.1%，Dowell 66.8%/67.0%）；层间损耗分布与端口功率区别已说明，仅本固定几何/频率/网格观察，非设计规则。
- **V0.1.6 解析/工程模块（离线，非求解器证据）**：`analytical/thermal.py`（55 项测试；复算 Fineline 192.915/193.008 K/W 与 TI 261.156 K/W，4 条缺参数未编造）、`analytical/llc.py`（24 项测试；LLC FHA 增益/阻抗/电流/容感性判据，示例为 illustrative 非 PLECS 结果）、`analytical/loss_budget.py`（32 项测试；Dowell 铜箔 + 显式 Steinmetz 磁芯 + 过孔/铜条 DC 损耗聚合，6 例含 2 外推/3 拒绝）、`experiments/l4_measurements.py`（69 项测试；严格 L4 SI/不确定度/哈希/路径校验与观察性对比，示例明确合成，真实 L4=0）、`solvers/plecs/waveform_analysis.py`（63 项测试；RMS/功率/谐波/CSV/JSON 解析，仅合成/PARSED_UNVERIFIED）。
- **PLECS 用户授权长预算尝试（V0.1.6）**：端口 1080 监听；唯一一次 `plecs.load` 0.517 s / `plecs.simulate` **601.128 s** 收到服务端 fault `-34000: Simulation exceeded maximum runtime of 600 seconds` / `plecs.close` 0.471 s；无波形、无 CSV，状态 `FAILED / UNVERIFIED`；源模型 SHA 未变，临时副本 100,912 B + 临时工作目录 142,629 B 已清理；不建议盲目加时，需排查 CScript/MaxStep 或有界 TimeSpan 前先实测。
- **V0.1.6 文献/数据/审计**：`curated_benchmark_points_v016.jsonl` 新增 10 条页核点（三版合计 **30 条/23 来源**，全部 `CURATED_NOT_REPRODUCED`）；`curated_benchmark_reproduction_v016`：**2 条 REPRODUCED_L0**（Fineline 193 K/W、TI 261 K/W）、1 条 unit/volume sanity（Dixon 3F35）、17 条按 FEMM/Maxwell/缺输入分类；外部基准可用性：114 条中 3 条 L0 精确重算、17 条近似 R_dc（PCB 螺旋误差平均 1.69%/最大 5.36%，非验证）、91 条不可计算、3 条仅输入；OA 独立审计发现 48 条片段缺逐行 license_note（Low–Medium，docs/reviews/datasets_audit_v016.md）；数据集校验 **26 文件/912 记录/0 failures/84 warnings**；`docs/reviews/v015_progress_audit.md` 主观成熟度约 25–30%；`subagent_audit_v016.json` 记录本轮 20+2 follow-ups。
- **空间清理（V0.1.6）**：Maxwell V0.1.6 实际删除 1,178,152,129 B（首轮 88 文件/723,384,279 B 含失败 construct 29,802 B + 续跑新增 41 文件/454,767,850 B）、FEMM 多层网格 287,940,268 B（含先前失败尝试）、1 MHz 70,848,300 B、双箔收敛 58,313,602 B、温度扫描 31,629,183 B、v003 独立族 1,169,648 B、PLECS 长尝试 243,541 B，合计 **1,628,296,671 B ≈ 1,628.30 MB（约 1.63 GB）**；均先记录大小/SHA-256 再删除，仓库仅保留紧凑 JSON/MD/CSV。

## 11. 未实现、未验证与阻塞事项

- Maxwell 3D：真实求解数据——单铜板 4 频率、双铜箔 2 频率、2via 双层铜 coupon V0.1.4 100 kHz（UNVERIFIED_LIVE）与 V0.1.6 100/400 kHz 两档网格 campaign（**VERIFIED_LIVE_BENCHMARK**，400 kHz coarse/fine R_ac=2.561313/2.561307 mΩ，100 kHz fine=2.415684 mΩ，100/400 kHz 网格变化 −0.0267%/−0.00026%，频率趋势 +6.0%/+6.03%；可选 100k coarse 精确复现因预算跳过；首轮 partial 失败/construct 干扰如实保留）。仍仅为简化 2via coupon：无焊盘/反焊盘/磁芯/热/完整绕组，未做 DC/低频锚点、端子电流/复功率平衡与场导出，生产级完整模型仍缺；DC/低频锚点与端子功率平衡仅有 dry-run 计划。
- PLECS 整机仿真：capability status=INSTALLED_UNVERIFIED_AUTOMATION；端口 1080 可达，RPC `plecs.get`/`load`/`close` 真实响应；V0.1.5 两次有界 simulate（75/45 s）与 V0.1.6 用户授权唯一一次 600 s 长预算 simulate（实际 601.1 s）均被服务端最大运行时限 fault 中止，未返回波形；`live_simulation_executed=False`，无物理验证，保持 **UNVERIFIED/FAILED(仿真超时)**。LLC16K 只读结构/参数提取、FHA 解析和波形分析模块不是 PLECS 仿真结果。
- FEMM AC：真实跑通单箔 2-D AC 探针、18 组扫描、双铜箔邻近效应、单箔 4 档铜网格、4 层 block/interleaved、空气盒敏感性；V0.1.6 再完成 4 层 3 档铜网格+空气网格、双箔 4 档铜网格+空气网格/空气盒、1 MHz 单箔与 20/60/100°C 温度扫描；均为 2-D 孤立/简化研究 coupon，缺少端接/过孔/磁芯/邻近绕组/3-D、自热/热网络与实验校准，尚未接入生产数据工厂/代理训练；不可外推为完整变压器 AC 损耗。
- v003 代理域门禁漏洞（KI-14，OPEN/HIGH）：独立 FEMM 检查发现未见退化族 `r1_staggered`（n_rows=1, staggered=1）被特征域与原始参数域判为域内并允许硬预测，但相对真实 FEMM 误差 +4.44%/+4.73%（预注册容限 2%）；对照 2×4 rect 误差 −0.03%。未改 DB/模型/未重训，但 v003 不得再用于该联合特征或类似未见组合，需收紧域门禁或重训并重新独立验证。
- 实验 L4：DB 中 L4 样本数 = 0；无测量、温升、阻抗曲线、制造偏差；无实验校准。V0.1.6 新增 L4 导入/校验模块（69 测试）仅含明确合成示例，真实测量仍为 0。
- VERIFY2 验证集：DB 样本数 5，评估预测点数 5，与 TEST 共享几何族 ['r3_staggered']，与其它 split 物理重复组数 0（见 KI-02）。
- DB 跨 split 物理重复设计：0 组（总重复组 0）；无。V0.1.2 数据重建后跨 split 物理重复组数为 0，KI-01 置为 CLOSED。
- 损耗结论口径：旧固定 0 V 电极的 12 布局评估是保守上界（S 3.305–4.527，66.64 A/20°C 孔壁 0.793–1.086 W，0/12 满足 0.25 W）；耦合孔壁电阻模型已覆盖全部 12 个 N=20 布局，S=1.2145–1.5036、K_geom=1.1468–1.3287、0.291–0.361 W（0/12 满足 0.25 W，固定 S 的 N_min 24–29），排序不变但旧模型高估 K_geom 约 20–25%。耦合模型尚未覆盖 46 个模型 coupon，也未在耦合目标上重训代理模型；仅最佳布局做了两档耦合网格敏感性检查（变化 0.011–0.019%）。
- 新增能力边界：`analytical/core_materials.py` 已接入 41 条厂商 Steinmetz 参数，V0.1.5 补充 Ferroxcube 温度多项式实现方边界 [-40, 200]°C（非厂商声明）与重叠/缺口/单点诊断，但无默认材料、越界拒绝/显式外推且来源差异（3C90、N87 反推等）未消除，不能直接当设计放行库；`winding/synthesis.py` 仅拓扑；`geometry/spiral.py` 仅平角/45° 倒角；Maxwell 3D 已求解单铜板/双铜箔/2via coupon，V0.1.6 2via 简化 coupon 多频/两档网格 `VERIFIED_LIVE_BENCHMARK` 但仍非完整变压器模型；PLECS 无可用实时波形（75/45 s 与授权 600 s simulate 均超时）；FEMM AC 为单箔/双箔/多层 2-D 研究探针（含 v016 网格/1 MHz/温度）；V0.1.6 新增 `analytical/thermal.py`、`analytical/llc.py`、`analytical/loss_budget.py`、`experiments/l4_measurements.py`、`solvers/plecs/waveform_analysis.py` 为 L0/L1 解析或导入/分析工具，未接入闭环预测/设计放行；文献基准 30 条仅人工核对，2 条 L0 热阻复现、1 条 unit/volume sanity、27 条未复现；L4 仅验证计划与导入校验模块、无真实测量。所有硬件/制造结论保持 NOT_RELEASED。
- v003 的适用域只含固定几何参数（d=0.3 mm 等）；恒定特征=['inlet_over_width']；模型不覆盖这些维度的外推（KI-05）。
- KiCad 研究板 DRC：drc_clean=True，0 违规/0 未连接（DRC 通过），无制造 Gerber/钻孔发布包（KI-04）。
- 800 V+ 高压/安规/绝缘/局部放电/热/磁饱和：未做；一律 NOT_RELEASED。

## 12. 动态验收检查与已知问题（自动生成）

- 版本：`pyproject.toml`=0.1.6，`__init__.py`=0.1.6，一致=True。
- 验收汇总：VERIFIED 19 项，FAILED 0 项，UNVERIFIED 1 项；总体（已执行范围）= `VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS`；硬件/制造状态 = `NOT_RELEASED`。
- 每项状态由实际文件/数据库/测试日志/模型评估记录动态计算；已知问题即使未修复也列在下方，不声称已修复。

| ID | 状态 | 验收项 | 实测值（自动） | 证据 |
|---|---|---|---|---|
| V01-01 | VERIFIED | 本机工具/版本/接口与已有资源检查（只读） | sections_ok=True; femm=VERIFIED_LIVE_CURRENT_FLOW_DC_2D; maxwell=INTERFACE_AVAILABLE_NOT_EXECUTED; plecs=INSTALLED_UNVERIFIED_AUTOMATION; kicad=VERIFIED_LIVE_HEADLESS_BUILD_AND_DRC | artifacts/capability/capability_report.json |
| V01-02 | VERIFIED | 独立 Git 项目及基础目录（版本来源一致） | git=True; pyproject=0.1.6; __init__=0.1.6; consistent=True | .git; pyproject.toml; src/planarmag; src/planarmag/__init__.py |
| V01-03 | VERIFIED | 15 个统一协议对象 + JSON Schema | objects=19; missing=0; invalid=0; tests=VERIFIED | schemas/index.json; tests/test_protocol_models.py |
| V01-04 | VERIFIED | L0 理论引擎（公式、单位、输入校验、温度耦合、反推） | barrel_area=0.02552544 mm2; R_single=1.080647 mOhm; N_min=20; tests=VERIFIED | artifacts/benchmark-001/reference_via_point.json; benchmark_001_summary.json; tests/test_analytical.py; tests/test_benchmark_artifacts.py |
| V01-05 | VERIFIED | 绕组连接图检查（开路/短路环/极性/并联/标签/非法字段） | source=True; tests_defined=17; passed_in_log=17; tests=VERIFIED | src/planarmag/winding/graph.py; tests/test_winding_graph.py |
| V01-06 | VERIFIED | 参数化过孔阵列、出线几何、DRC 辅助与 2D 图 | pngs_ok=5/5; exit_variants=['branch', 'straight', 'straight_neck', 'taper']; tests=VERIFIED | artifacts/benchmark-001/*.png; copper_exit_variants.json; src/planarmag/geometry/; tests/test_geometry.py |
| V01-07 | VERIFIED | 过孔扫描与多目标 L0 筛选（含约束淘汰、3 目标 Pareto） | candidates=81/81; feasible=73; pareto=10; objectives=3; tests=VERIFIED | artifacts/benchmark-001/via_optimization_candidates.csv; via_pareto_front.csv; optimization_result.json |
| V01-08 | VERIFIED | Dowell 1-D 闭式 + 层解析（高 Δ 稳定、ρ 一致、谐波/扫描） | block F_R=1.3508; interleaved F_R=1.0178; lower=True; csv_rows=24; tests=VERIFIED | tests/test_dowell.py; artifacts/benchmark-001/dowell_sequence_screen.csv; benchmark_001_summary.json |
| V01-09 | VERIFIED | 真实外部求解器：FEMM 2D DC 电流场（L2 运行、KCL 残差、收敛） | L2=58 (model=46, layout=12); passed=58; converged=58; maxKCL=8.26e-14; maxIin=0.00e+00; tests=VERIFIED | databases/simulation_factory.sqlite; artifacts/data_factory/; tests/test_femm_integration.py |
| V01-10 | VERIFIED | Maxwell/PLECS/KiCad 接口检查与 KiCad 研究板 DRC 如实判定（不把接口存在当求解成功；drc_clean 必须为 True） | kicad_build_saved=True; drc_clean=True; violations=0; unconnected=0; drc_report_consistent=True; capability maxwell_live=False; capability plecs_live=False; V0.1.5 maxwell_via_validation=FAILED; V0.1.6 maxwell_via_validation=VERIFIED_LIVE_BENCHMARK; V0.1.5 plecs_simulate=FAILED; V0.1.6 plecs_long=FAILED; tests=VERIFIED | artifacts/capability/capability_report.json; artifacts/capability/kicad_via_coupon_drc.json; tests/test_kicad_integration.py; artifacts/maxwell_via3d_validation_v016_complete/; artifacts/plecs_live/ |
| V01-11 | VERIFIED | 文献检索/编目/知识蒸馏/复现工作流 | catalog_lines=104; extractions=10; knowledge=14; reproduction=REPRODUCED; comparisons_pass=True; tests=VERIFIED | databases/literature/catalog.jsonl; databases/knowledge/*.jsonl; artifacts/literature/reproduction_xie2026.json; literature_learning_summary.json |
| V01-12 | VERIFIED | Simulation Data Factory + SQLite 结构化检索 | available=True; integrity=ok; samples=82; runs=82; summary_consistent=True; tests=VERIFIED | databases/simulation_factory.sqlite; artifacts/data_factory/data_factory_summary.json; tests/test_data_factory.py |
| V01-13 | VERIFIED | 物理修正拟合、分组 TEST、未触碰 VERIFY2、域覆盖门禁、模型版本/回滚 | statuses={'v001': 'CANDIDATE', 'v002': 'CANDIDATE', 'v003': 'RELEASED_RESEARCH'}; target=v003; TEST n=4 R2=0.9986 MAPE=0.228% cov=1.00; VERIFY2 n=5 R2=0.9892 MAPE=0.595% cov=1.00; model_evidence=VERIFIED; leakage_ok=True; tests=VERIFIED | databases/simulation_factory.sqlite; artifacts/models/**/v003/evaluation.json; evaluation_verify2.json |
| V01-14 | VERIFIED | 主动学习闭环 + 有意域扩展（真实 FEMM 入库→重训→独立验证） | rounds=2; AL=1; expansion=1; issues=[]; tests=VERIFIED | artifacts/data_factory/femm_active; femm_domain_expansion; data_factory_summary.json; databases/simulation_factory.sqlite (active_rounds) |
| V01-15 | VERIFIED | FEMM 网格收敛研究与节点/单元统计 | levels=4; nodes=[4449, 5603, 7756, 12335]; rel_change(recomputed)=3.26916e-05 vs reported=3.26916e-05; tol=0.02; converged=True; db_mesh_complete=58/58; tests=VERIFIED | artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json; tests/test_femm_integration.py; tests/test_femm_studies.py |
| V01-16 | VERIFIED | BENCHMARK-001 N=20 真实 FEMM DC 2D 排列/节距扫描 | candidates=12; passed=12; db_rows=12; maxKCL=4.17e-14; best=femm-layout20-r5c4-rect-p1.0(1.4628); leakage=[]; tests=VERIFIED | artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json; n20_layout_scan.png; tests/test_femm_studies.py |
| V01-17 | VERIFIED | 自动测试与验收证据（仅存在且 Ran/OK 格式完整时认作通过） | available=True; Ran=1635; OK=True; complete_format=True; passed_lines=1622; skipped=13; reason=none | artifacts/test_log.txt |
| V01-18 | VERIFIED | 实际运行报告、验证记录与哈希自校验交付清单 | key_files=696; preexisting_missing=0; post-write SHA-256 verification recorded separately | artifacts/V0_1_RUN_REPORT.md; artifacts/validation/V0_1_validation.json; artifacts/DELIVERY_MANIFEST.json; artifacts/validation/delivery_manifest_verification.json |
| V01-19 | VERIFIED | 每轮 20 个并行子代理推进真实求解/数据/审计并由主会话复核整合（需可核验机读记录） | record=artifacts/validation/subagent_audit_v016.json; launched=20; returned=20; followups=2 | artifacts/validation/subagent_audit_v016.json (machine-readable); docs/architecture/status_matrix.md; report section 7/10b |
| V01-20 | UNVERIFIED | Maxwell 3D/涡流实跑、PLECS 实跑、L4 实验校准、AC 涡流损耗、制造放行 | capability maxwell_live=False; capability plecs_live=False; external maxwell via validation V0.1.5=FAILED V0.1.6=VERIFIED_LIVE_BENCHMARK; external PLECS simulate V0.1.5=FAILED V0.1.6-long=FAILED; L4_samples=0; drc_clean=True; NOT_RELEASED (L4/manufacturing/thermal/full-production AC still out of executed scope) | artifacts/capability/capability_report.json; databases/simulation_factory.sqlite; artifacts/maxwell_via3d_validation_v016_complete/; artifacts/plecs_live/; artifacts/data_factory/femm_ac_probe/ |

### 已知问题（数据/范围限制；未声称已修复）

| ID | 状态 | 严重度 | 问题 | 实测值 | 说明 |
|---|---|---|---|---|---|
| KI-01 | CLOSED | INFO | DB 中跨 split 物理重复设计（尚未由数据修复） | {"cross_split_group_count": 0, "duplicate_group_count": 0, "groups": [], "same_target_cross_split_group_count": 0, "train_eval_group_count": 0, "verify2_overlap_group_count": 0, "within_split_group_count": 0} | 仅显式记录，未删除、合并或重新生成任何数据；若跨 split 组数为 0 则为 CLOSED。 |
| KI-02 | OPEN | MEDIUM | VERIFY2 验证集点数与独立性限制（尚未由数据修复） | {"db_test_samples": 4, "db_verify2_samples": 5, "evaluation_predictions": 5, "evaluation_stored_n": 5, "shared_test_verify2_groups": ["r3_staggered"], "small_sample_lt_10": true, "target_version": "v003", "verify2_overlap_duplicate_groups": 0} | VERIFY2 点数偏少、与 TEST 同族或与其它 split 存在物理重复时仅记为已知问题；未重新采样或修改数据。 |
| KI-03 | OPEN | MEDIUM | 历史模型被适用域门禁拒绝（保持 CANDIDATE，未追溯修复） | {"rejected_models": [{"status": "CANDIDATE", "verify2_domain_coverage": 0.2, "verify2_in_domain": 1, "verify2_r2": 0.9974495594352115, "verify2_total": 5, "verify_domain_coverage": 0.0, "verify_in_domain": 0, "verify_r2": 0.9951984050920696, "verify_total": 5, "version": "v002"}]} | 被拒模型保持 CANDIDATE 且未重新训练/改写历史评估；后续新版本不是对旧模型的追溯修复。 |
| KI-04 | CLOSED | INFO | KiCad 研究板 DRC 通过（仍非制造放行） | {"available": true, "drc_clean": true, "error": null, "mismatches": [], "report_consistent": true, "severity_counts": {}, "unconnected_count": 0, "violation_count": 0} | DRC 结果只表示 EDA 规则检查状态；即使 drc_clean=True 也不授权制造放行；未生成制造 Gerber/钻孔发布包，硬件保持 NOT_RELEASED。 |
| KI-05 | OPEN | INFO | v003 适用域仅覆盖固定几何/材料参数与恒定特征（超范围直接拒绝） | {"constant_features": ["inlet_over_width"], "fixed_training_params": {"barrel_length_mm": 1.6, "copper_thickness_um": 35.0, "edge_margin_mm": 1.2, "finished_diameter_mm": 0.3, "inlet_length_mm": 3.0, "pad_width_mm": 4.0, "plating_um": 25.0, "temp_c": 20.0}, "outside_z_limit": 1.0, "target_version": "v003", "training_sample_count": 32, "variable_training_params": {}} | 模型不覆盖固定几何/材料参数（d、孔铜、孔长、inlet、pad 宽、铜厚、温度等）的缩放或改变；V0.1.2 已将原始参数域并入适用域，任何超出训练范围的值直接判域外并必须回退真实仿真。 |
| KI-14 | OPEN | HIGH | v003 适用域门禁漏放未见退化族 r1_staggered 的域内大偏差（V0.1.6 独立 FEMM 检查发现） | {"check_status": "FAILED", "gate_loophole_points": ["P1", "P2"], "max_in_domain_rel_error_pct": 4.72680709316511, "n_in_domain_large_deviation": 2, "n_points": 3, "status_subtype": "IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE", "summary_table": {"P1": {"family": "r1_staggered", "in_domain": true, "k_pred": 1.2635402195542844, "k_std": 0.04147178145763445, "k_target": 1.209821310076108, "rel_error_pct": 4.44023501907047, "verdict": "IN_DOMAIN_LARGE_DEVIATION"}, "P2": {"family": "r1_staggered", "in_domain": true, "k_pred": 1.6444827097235482, "k_std": 0.043735687616468524, "k_target": 1.5702595690333747, "rel_error_pct": 4.72680709316511, "verdict": "IN_DOMAIN_LARGE_DEVIATION"}, "P3": {"family": "r2_rect", "in_domain": true, "k_pred": 1.566131243471135, "k_std": 0.0018037142976620388, "k_target": 1.5665839830948138, "rel_error_pct": 0.028899799089256047, "verdict": "IN_DOMAIN_PASS"}}, "tolerance_pct": 2.0} | 冻结 v003 的特征域/原始参数域逐特征边界把未见 (n_rows=1, pattern=staggered) 组合判为域内并允许预测，真实 FEMM K_geom 偏差 +4.44%/+4.73%（预注册容限 2%）；未重训、未改 DB/模型状态（仍历史标记 RELEASED_RESEARCH），但模型不得再用于该联合特征/此类输入，后续需收紧域门禁或重训并重新做独立验证。 |

主要入口：`README.md`、`docs/architecture/`、`schemas/`、`projects/BENCHMARK-001/`、`databases/`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/DELIVERY_MANIFEST.json`。

## 13. 复现命令

```powershell
cd PlanarMag-Design-OS
python -m pip install -e . --no-deps
python scripts/run_v01_benchmark.py
python scripts/run_literature_learning.py
python scripts/run_capability_checks.py
python scripts/run_simulation_factory.py --fresh --budget 6   # 默认先归档旧 DB/模型/data_factory 到 artifacts/archive/
python scripts/run_coupled_n20_full.py                      # 真实 FEMM 全部 12 布局耦合探针（约 5 分钟；临时 raw 自动清理）
python scripts/run_coupled_mesh_sensitivity.py             # 最佳 N=20 布局两档耦合网格敏感性
python -m planarmag.solvers.femm.ac_probe                  # 真实 FEMM 2-D AC 磁学探针
python -m planarmag.solvers.maxwell.live_benchmark --help  # 真实 Maxwell 3D 涡流需本机 AEDT/PyAEDT；临时工程用后清理
python scripts/validate_maxwell_results.py --slab-tolerance 0.20
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/validate_datasets.py
python scripts/summarize_new_data.py
python scripts/build_report.py
python scripts/assess_n20_loss_budget.py
python scripts/assess_n20_coupled_loss.py
python scripts/audit_delivery.py
python scripts/run_ci_checks.py                              # 离线子集，与 GitHub Actions 相同
python scripts/run_all_checks.py

# V0.1.6 增量（真实求解/联网脚本仅在需要时运行；临时 raw 自动哈希清理）
python scripts/run_maxwell_via_validation.py --execute --outdir artifacts/maxwell_via3d_validation_v016 --cores 2 --total-budget-s 900
python scripts/run_maxwell_via_validation.py --resume-from artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json --execute --outdir artifacts/maxwell_via3d_validation_v016_complete --cores 2 --total-budget-s 580
python scripts/validate_maxwell_via_results.py --via-summary artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json --output artifacts/validation/maxwell_via_validation_v016_summary.json
python scripts/run_femm_ac_multilayer_mesh_v016.py
python scripts/run_femm_ac_two_foil_convergence_v016.py
python scripts/run_femm_ac_1mhz_probe_v016.py
python scripts/run_femm_ac_temperature_v016.py
python scripts/run_v003_independent_family_v016.py
python scripts/compare_multilayer_dowell_v016.py
python scripts/reproduce_curated_benchmarks_v016.py
python scripts/analyze_external_benchmarks_v016.py
python scripts/run_plecs_llc_sim.py --allow-rpc --execute --allow-extended-sim-timeout --sim-rpc-timeout 620 --plecs-timeout 600 --output artifacts/plecs_live/llc_sim_run_long_v016.json
```

