# 文献基准点可复现性 / 可验证性评估（V0.1.5）

- **评估日期（UTC）**：2026-12-28
- **评估对象**：`datasets/literature/curated_benchmark_points_v014.jsonl` 的 **10 条**已人工复核基准点（v014 中均为 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` / `CURATED_NOT_REPRODUCED`）
- **方法**：只读审查 v014 JSONL 与 `curated_benchmarks_v014.md`、`knowledge/reproduction.py` 及现有 L0/L1/L2/L3 模块代码；用项目 L0 函数做纯算术复核（见 §6）。**本轮未运行 FEMM / Maxwell / 任何新求解器，未回读 PDF，未修改代码、数据或 Zotero。**
- **口径**：本文的“可立即定量复现”指现有 PM-DOS 能力层（或闭式 L0 公式）具备复现全部输入与目标量的条件，**不等于已经生成 PASS 复现记录**；在真正落盘复现记录前，10 条数据状态仍为 `CURATED_NOT_REPRODUCED`。所有硬件结论仍为 `NOT_RELEASED`，文献单点不是设计规则。

## 0. 结论速览

| 分级 | 数量 | 条目 | 判定依据 |
|---|---:|---|---|
| **A 可立即定量复现** | **1** | #9 `fineline2021_single_via_thermal_resistance_193k_per_w` | 全部输入显式；L0 闭式 `R_th = l/(λA)`，`A = π(d+b)b` 与 `analytical/conductor.py::via_barrel_area` 同式；精确算得 **192.915 K/W**（对 193 K/W 偏差 −0.044%），按原文 A 得 193.008 K/W（+0.004%）。平台尚缺热阻函数与复现记录，补最小 L0 函数 + 测试即可完成 |
| **B 部分核对** | **1** | #10 `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt` | 仅能核对单位换算（45 mW/cm³ = 45 kW/m³ = 45,000 W/m³）与隐含体积（90 mW ÷ 45 mW/cm³ = 2.0 cm³）；**目标量 Pv(500 kHz, 40 mT) 不可复现**（3F35 不在 41 条厂商 Steinmetz 库、温度/波形/Ve 缺失） |
| **C 不可直接复现** | **8** | #1–#8 | 缺目标定义性输入（绕组宽/长/介质/过孔几何、温度、波形、镀层/孔高、逐频点数据、论文方程等）或平台缺少对应物理能力（磁芯+气隙 fringing、利兹线、过孔阵列 AC、热模型）；当前只能“仅文献比较”，或在补齐输入/新建模型后另立复现记录 |

**关键口径更正（Xie 2026）**：`knowledge/reproduction.py` 已有的 `REPRO-XIE-2026-3LAYER`（`REPRODUCED`）复现的是同文 **Section 2.2 三层箔互连阻抗矩阵算例**（3.6 × 0.07 mm 箔、1 MHz、1.229 mW / 0.8726 mW），**不是** v014 的 #1（8 层 4:1 样机实测 80.55 mΩ）或 #2（Table 2 理论/3D FEM 偏差 11.11 mΩ）。**#1、#2 目前没有被任何平台模型复现，不能计为“已复现条目”。** 详见 §3。

---

## 1. PM-DOS 现有能力边界（只列与本文判定直接相关的部分）

| 层 | 现有实现（本次只读核对） | 能做什么 | 关键缺口（不能做什么） |
|---|---|---|---|
| **L0 解析** | `analytical/conductor.py`（`copper_resistivity`、`skin_depth`、`via_barrel_area`、`via_dc_resistance`、`foil_dc_resistance` 等）；`analytical/eddy.py`（1-D slab `Re[z·coth z]` 与对称场参考）；`analytical/core_loss.py`（Steinmetz、iGSE、log 拟合，**无内建材料参数**）；`analytical/core_materials.py`（41 条、10 种材料：3C90/3C94/3C95/3C96/3C98/3F3/3F36/3F4/N87/PC95；需显式 material+temperature，超域拒绝） | 1-D 导电/涡流解析、直流过孔电阻、单位/公式 sanity、库内材料+明确温度下的磁芯损耗 | **无热阻/热网络模块**；无气隙 fringing 模型；无利兹线模型；**无 3F35 / DMR95 / DMR96A 材料参数** |
| **L1 Dowell** | `solvers/dowell/engine.py`：`dowell_foil_factor`（m 层等厚箔块闭式）、`dowell_winding_loss` / `dowell_harmonic_loss` / `dowell_scan`、`foil_layer_sequence_loss`（任意层序、每层带符号安匝的 1-D 箔层扩散方程） | 无限宽实心箔、正弦稳态、切向场下的 1-D AC/DC 电阻因子与层序损耗 | 无端部、过孔/端接、气隙 fringing、磁芯、3-D crowding、实测夹具；**不是利兹线模型**；不能用于含气隙电感的 16.4× 放大 |
| **FEMM 2D AC** | `solvers/femm/ac_probe.py`：`FemmAcFoilSpec` + `simulate_ac_foil_case`；**单个孤立实心矩形箔**、2-D 平面时谐涡流、1 m 挤出深度、1 A peak、20 °C 铜电阻率（1.724e-8 Ω·m）。已验证 10 × 0.5 mm 箔 @ 0/100/400 kHz（`VERIFIED_LIVE_AC`）；`foil_scan_v014.json` 18 例（w = 5/10/20 mm × t = 0.1/0.35/0.5 mm × 100/400 kHz，`VERIFIED_LIVE_AC`） | 单箔有限宽度边缘 crowding 的 `R_ac/R_dc` 与 1-D 参考带对照；spec 支持改 width/thickness/frequency（1 MHz 需新跑并按后检验收） | 无磁芯、无邻层/多导体、无气隙、无过孔/端接、无 3-D。另有 FEMM coupled barrel 是 **0 Hz DC**，不能提供任何 AC 的 FR |
| **Maxwell 3D** | `solvers/maxwell/live_benchmark.py`：单铜块（20×5×0.5 mm；1/10/100/400 kHz；`UNVERIFIED_LIVE`）与两平行箔（100/400 kHz；按 20% 后检为 `VERIFIED_LIVE`，独立验证器默认 15% 容差下为 `FAILED`）；`solvers/maxwell/via3d_runner.py`：双层铜带 + `2via` 或 `3x3` 过孔 coupon（已有 100 kHz 2via 实跑：R_ac = 2.4163 mΩ、179,101 单元、`UNVERIFIED_LIVE`，无多级网格收敛与 DC anchor）；同截面 5×0.5 mm 已与 FEMM 2D AC 交叉核对（+4.11% / +0.37% @ 100/400 kHz） | 块/双箔/简化过孔 coupon 的 3-D 涡流损耗 | 无磁芯、无多绕组/多层变压器、无 1×5 过孔阵列 2-D 模型、无实测夹具；全部为 coupon 级证据，不是设计签核 |
| **L4 实测** | 平台无实验标定数据（README：`measurement calibration (L4 empty)`） | — | 不能复现实测点；只能用模型预测去对照已发表实测值，夹具/接触电阻/焊点/杂散不可从记录重建 |
| **仅文献比较** | v014 curated JSONL / MD | 引用数值与 `scope_limits`；作为 benchmark reference | 不等于模型验证，不构成设计规则、材料参数或误差上界 |

**分级定义**

- **A 可立即定量复现**：目标定义性输入齐全，目标量可由现有层或明确的闭式 L0 公式直接算出，并可预先声明数值容差。
- **B 部分核对**：只能核对单位换算、数值自洽、隐含体积等子项；目标物理量本身无法计算。
- **C 不可直接复现**：至少一个目标定义性输入缺失，或所需物理能力平台不存在；任何替代数字都必须建立在猜测的几何/温度/波形上，不能称为复现。

---

## 2. 逐条评估（10 条）

### 2.1 总览表

| # | case_id | 数值（原文 → SI） | 来源 / 页 | 证据类型 | 复现输入齐全？ | 现有可用层 | 判定 |
|---:|---|---|---|---|---|---|---|
| 1 | `xie2026_planar_rac_optimized_1mhz` | 80.55 mΩ → 0.08055 Ω（4 次平均）；对照 94.25 / 82.69 / 84.25 mΩ | `10.3390/electronics15102032` p.18 Table 3（`5UQXRZWP`/`7JH5HAWG`） | 实测（单原型） | 否：缺箔宽/匝长/介质厚度/过孔端接几何/完整叠层/温度/夹具 | 仅文献比较；完整复现需 Maxwell 3D 全结构 + 补几何 | C 不可直接复现 |
| 2 | `xie2026_planar_rac_model_deviation_1mhz` | 理论偏差 11.11 mΩ → 0.01111 Ω（理论 73.14 / 实测 84.25 / 3D FEM 79.93 mΩ；−13.19% / −5.13%） | 同上 p.15 Table 2 | 实测 + 文中理论计算 + 3D FEM | 否：同 #1；另缺论文理论模型方程/边界与 3D FEM 端口/网格设置 | 仅文献比较 | C 不可直接复现 |
| 3 | `li2023_matrix_planar_rac_proposed_500khz` | 4.24 mΩ → 0.00424 Ω（折算原边，500 kHz）；Rdc 0.85 mΩ；对照 4.71 / 5.24 mΩ | `10.1109/JESTPE.2022.3215623` p.7 Table II（`6SQ9CVMQ`/`YIQDS8L9`） | 仿真（Ansys Maxwell 3D） | 否：缺 3D 绕组几何（原文 Fig. 4–9）、磁芯几何、叠层/介质、端口激励细节、温度 | 仅文献比较；L1 只能带假设做 1-D sanity；目标需 Maxwell 3D + 几何重建 | C 不可直接复现 |
| 4 | `pim_inductor_rac_55p6mohm_200khz` | 55.6 mΩ → 0.0556 Ω（= 16.4×Rdc；Rdc≈3.4 mΩ；L≈5.81 µH） | `10.1109/tie.2012.2186777` p.11（`68XNU4EX`/`C67SBK6R`；译文 `NIIDXI3C` p.10 同值） | 实测（单原型，含杂散） | 否：缺绕组宽/长/层数、气隙位置与绕组-气隙间距、磁芯窗口、夹具/杂散、温度 | 无气隙 fringing / 磁芯 AC 能力；L1 最多为无 fringing 下界（仍需几何假设） | C 不可直接复现 |
| 5 | `shen2026_litz_dowell_deviation_6pct` | 6% → 0.06（Dowell 类 Rp/Rs/Rm 对 2D FEM 最大误差；Bessel 30%；所提模型对实测 ESR ≈15%） | `10.13234/j.issn.2095-2805.2026.1.10` p.9（`9XATYKQF`/`TH8RPQJV`；p.10 重复） | 仿真（模型 vs 2D FEM） | 否：缺 Rp/Rs/Rm 逐频点值、利兹线束结构/孔隙、磁芯窗口/绕组长度、2D FEM 设置；**对象是利兹线非 PCB 箔** | 仅文献比较；L1 是实心箔模型，平台无利兹线模型与 2D FEM 阻抗矩阵 | C 不可直接复现 |
| 6 | `ranjram2019_via_array_1x5_isolation_fr_1p38` | FR = Rac/Rdc = 1.38（1 MHz；Ne = 3.6/5） | `10.1109/COMPEL.2019.8769642` p.2 Fig. 1（`BQ8SJ58K`/`VD3G3ZSS`） | 仿真（2D ANSYS Maxwell） | 否：镀层厚度与孔高/板厚未单列（薄镀层 25.4 µm 为文字假设），温度/电导率未单列 | 无 2D via-array AC 能力：FEMM AC 仅单箔、FEMM coupled 是 0 Hz DC、Maxwell via3d 是 2via/3×3 双层带 coupon（仅 100 kHz，`UNVERIFIED_LIVE`） | C 不可直接复现 |
| 7 | `ranjram2019_via_termination_pair_edge_fr_2p1` | edge FR = 2.1（broadside 1.61） | 同上 p.5 Fig. 6 | 仿真（2D ANSYS Maxwell） | 否：同 #6；另缺 edge/broadside 几何定义与 dt = 0.8 mm 的量测基准 | 同 #6；需新增 2D via-array AC 模型（两阵列反相） | C 不可直接复现 |
| 8 | `shen2020_optimal_via_diameter_unfilled_0p25mm` | 最优孔径 ≈ 0.25 mm → 0.00025 m；0.8 mm 时 +44%；焊料填充最优 ≈ 0.8 mm、0.2 mm 时 +23%；Pattern II/I = 0.866 | `10.1109/TPEL.2019.2915029` p.6（`D3PFZ8C3`/`X9FS8BFE`；s=0.2 mm 见 p.4；Fig. 4 p.4） | 解析模型（论文称经 Icepak/实验验证；最优值来自模型） | 否：Eq. (5)–(7) 具体方程、归一化定义、阵列规模/孔径区间/铜厚/焊盘与边界假设不在整理记录中，需回读原文 | 平台无任何热模型/热求解器；仅可作为未来 L0 公式实现目标 | C 不可直接复现 |
| 9 | `fineline2021_single_via_thermal_resistance_193k_per_w` | 193 K/W（单过孔，1-D 铜套） | Fineline 技术指南 p.5（`U98NDAGF`/`NT95C2VX`；无 DOI） | 工程 1-D 解析计算（非实测/FEA） | **是**：d=250 µm、b=25 µm、l=1.6 mm、λCu=384 W/mK、A 公式与数值、空气柱忽略项全部显式 | **L0 闭式可立即复算**；`via_barrel_area` 给出同一 A 公式（平台尚无热阻函数/测试） | **A 可立即定量复现** |
| 10 | `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt` | 45 mW/cm³ → 45,000 W/m³；总 90 mW；500 kHz、40 mT peak AC（ΔB=80 mT） | TI Topic 4 p.19（印刷 4-17；`TLFQ9RWZ`/`2897VZG3`；无 DOI） | 工程演示（读 3F35 损耗曲线） | 否：缺温度、详细 B(t)/占空比、磁芯有效体积（≈2 cm³ 系反推）；3F35 不在 41 条厂商库 | 仅可单位/隐含体积核对；`core_materials` 会因材料未收录/缺温度拒绝；`core_loss` 有公式无材料参数 | **B 部分核对** |

### 2.2 逐条说明

#### #1 `xie2026_planar_rac_optimized_1mhz`

- **数值/单位**：80.55 mΩ（0.08055 Ω；Optimized 结构 4 次测量 79.67 / 81.13 / 78.56 / 82.82 mΩ 的平均）；同表 Sandwich 94.25、Interleave 82.69、Symmetrical 84.25 mΩ。
- **来源/页/类型**：`10.3390/electronics15102032`，Zotero `5UQXRZWP` / 附件 `7JH5HAWG`，p.18 Table 3（样机与测量细节 p.13–14）；**PAPER_EXPERIMENT**（实测，单原型）。
- **输入核查**：**有**——频率 1 MHz；匝比 4:1；8 层（两块相同 4 层 PCB 叠放 L1–L8）；L1–L4 金相铜厚 43.16 / 16.23 / 14.76 / 42.12 µm；磁芯 DMEGC DMR95、PTS18；优化与对称等互连连接表；测量方法（副边短路、原边阻抗、WK6500B + 1J1011 夹具、4 次平均）。**缺**——箔宽、绕组长度（平均匝长）、层间介质厚度与完整叠层顺序、过孔/端接/引出几何、温度（`temperature_c: null`，铜电阻率对应温度未知）、夹具接触电阻/焊点寄生。宽度与长度缺失使绝对 R_dc 无法确定。
- **可用层与判定**：**不可直接复现（仅文献比较）**。现有 L1 只能给出与几何无关的厚度级信息：按 PM-DOS `copper_resistivity(20 °C)`，1 MHz 时铜趋肤深度 δ = 66.08 µm；14.76–43.16 µm 各层 Δ = 0.223–0.653（单箔 m=1 的 F_R 仅 1.0002–1.0161，但相邻层邻近效应与层连接会显著改变结果，记录未给出完整层序/宽度，不能算整绕组）。现有 Maxwell 3D 只有块/双箔/2via coupon，不能建 8 层变压器。**1 MHz 单箔探针扩展（§5 Step 3）不是对本条的复现**。完整复现需先回读原文补齐几何/叠层/温度，再建 Maxwell 3D 全结构（或取得作者几何/模型）。
- **优先级**：**P1**（先补输入；不可用 L1 假设几何后宣称复现）。

#### #2 `xie2026_planar_rac_model_deviation_1mhz`

- **数值/单位**：入表值 11.11 mΩ（0.01111 Ω，理论计算相对实测的绝对偏差）；同表：实测 84.25 mΩ、理论 73.14 mΩ、3D FEM 79.93 mΩ；整理者计算：理论 −11.11 mΩ（−13.19%）、FEM −4.32 mΩ（−5.13%），均以实测为基准。
- **来源/页/类型**：同上，p.15 Table 2 / 正文；**PAPER_EXPERIMENT**（含文中理论计算与 3D FEM 对照）。
- **输入核查**：同 #1 的缺失（宽/长/介质/过孔/叠层/温度/夹具）；**另缺**——论文理论模型的完整方程、端口/边界与去除项的精确定义（记录仅说明“理论模型去掉了外部端子与层间互连部分”）、论文 3D FEM 的几何/端口/网格设置。理论模型与完整样机不是同一物理对象。
- **可用层与判定**：**不可直接复现（仅文献比较）**。本条目标本身是“模型偏差幅度”，不是独立物理量；复现它需要同时重建论文理论模型、论文 3D FEM 与实测样机，任一缺失都不能声称复现。PM-DOS 的 L1/Dowell 是另一种 1-D 箔模型，**不等同于**论文未在整理记录中给出的理论模型；且 L1 仍需宽/长/层序。作者把部分差异归因于夹具接触电阻、焊点与 PCB 制造公差（`scope_limits` 明确不是通用误差上界）。
- **优先级**：**P1**（跟随 #1；只作误差量级参考，不作误差上界/设计规则）。

#### #3 `li2023_matrix_planar_rac_proposed_500khz`

- **数值/单位**：4.24 mΩ（0.00424 Ω，折算到原边，500 kHz，Proposed 13-layer）；Rdc 0.85 mΩ；Counterpart 13-layer 4.71 mΩ（Rdc 0.92）、10-layer 5.24 mΩ（Rdc 1.11）。
- **来源/页/类型**：`10.1109/JESTPE.2022.3215623`，`6SQ9CVMQ` / `YIQDS8L9` p.7 Table II（原表标题印作 “WINGDING RESISTANCES COMPARISON”）；**PAPER_SIMULATION**（Ansys Maxwell 3D，扫频 100 kHz–1.1 MHz、步长 100 kHz，Fig. 11）。
- **输入核查**：**有**——频率 500 kHz；13 层；铜厚 2 oz（70 µm）；匝比 6:1（原/副边各 1 匝）；原边 4 层并联；副边 3 种绕组 × 3 层并联（合并交错 merged-interleaving）；LLC 500 kHz / 30 V / 5 V / 660 W；原边 30 A RMS、每个副边整流 21.3 A；按 15 A/mm² 选铜；磁芯占位 35.2 × 36.8 mm²（对照 56.8 × 33.8 mm²）。**缺**——完整 3-D 绕组几何（`scope_limits` 明确“需从原文 Fig. 4–9 取”）、线宽/匝长/过孔与端接、1 中心柱 + 6 边柱矩阵磁芯的具体几何与窗口、层间介质厚度/叠层顺序、3D 激励与端口/对称设置、温度（null）。
- **可用层与判定**：**不可直接复现（仅文献比较）**。Rac/Rdc = 4.24/0.85 ≈ 4.99 只能作量级背景；L1 `foil_layer_sequence_loss` 仅在完整层序/每层电流/匝长已知时才可做 1-D 估算，当前记录不足以建立层序表，且 1-D 无矩阵磁芯、端接、过孔；现有 Maxwell 3D 没有 13 层矩阵变压器模型。复现路径：先回读原文 Fig. 4–9 重建几何（明确标注数字化/假设项），再建 Maxwell 3D（或获取作者模型）。
- **优先级**：**P1**（几何依赖重；先做参数闭合，暂不直接跑）。

#### #4 `pim_inductor_rac_55p6mohm_200khz`

- **数值/单位**：55.6 mΩ（0.0556 Ω，每个集成平面电感 L1/L2，200 kHz 电流纹波）；Rac/Rdc = 16.4；Rdc ≈ 3.4 mΩ（Fig. 13 标注；55.6/16.4 = 3.39 mΩ 自洽）；L ≈ 5.81 µH。同页 T1/T2 每只 10.3 mΩ、漏感 52.7 nH（该句未明确频率，未入表）。
- **来源/页/类型**：`10.1109/tie.2012.2186777`，`68XNU4EX` / `C67SBK6R` p.11（中文译文 `NIIDXI3C` p.10 Fig. 13 同值）；**PAPER_EXPERIMENT**（PSM1735 阻抗分析仪，副边开路、两原边短路、折算到原边、含电路杂散参数；单原型）。
- **输入核查**：**有**——频率（开关 100 kHz；电感电流纹波 200 kHz）；2 匝；0.5 mm 气隙；EILP-64（正文 EELP-64 + I-64）N87 磁芯；4 oz（140 µm）铜。**缺**——每匝绕组宽度/长度/层数/匝间布局、气隙在磁芯中的确切位置与数量、**绕组到气隙的距离**、磁芯窗口/尺寸、PCB 叠层/端接、测试夹具与电路杂散参数、温度（null）。`scope_limits` 明确气隙 fringing 主导、测量含电路杂散；fringing 对绕组-气隙间距极敏感，而该尺寸缺失。
- **可用层与判定**：**不可直接复现（仅文献比较）**。现有 L1 Dowell 假设无限宽箔、无气隙/磁芯，不可能产生 16.4× fringing 放大；FEMM 2D AC 仅单箔、无磁芯/无气隙；Maxwell 3D 仅块/双箔/过孔 coupon、无磁芯气隙。即使用 L1，也至多是在假设宽/长后给“忽略 fringing 的下界”，不能对照 55.6 mΩ 或 16.4×，不能把该下界当复现。
- **优先级**：**P1（偏后）**——需新增带磁芯 + 气隙的 FEMM 2D AC 或 Maxwell 3D 能力，并先补齐绕组/气隙几何与温度。

#### #5 `shen2026_litz_dowell_deviation_6pct`

- **数值/单位**：入表值 6%（`0.06`）：基于 Dowell 模型的互阻参数（Rp、Rs、Rm）计算结果相对 2D FEM 的最大相对误差（100 kHz–1 MHz）；Bessel 函数法在高频段最大相对误差 **30%**；论文所提互阻模型对短路法实测 ESR（Wayne Kerr 6500B，±0.05%）最大误差约 **15%**（后两者是记录中的对照数字，不是入表值；15% 不是 Dowell 的误差）。
- **来源/页/类型**：`10.13234/j.issn.2095-2805.2026.1.10`，`9XATYKQF` / `TH8RPQJV` p.9（p.10 结论重复；Table 1 p.8；Maxwell 扫频 100 kHz–1 MHz 见 p.8）；**PAPER_SIMULATION**（模型 vs 2D FEM 阻抗矩阵；另含实测 ESR 对照）。
- **输入核查**：**有**——CLLC 高频变压器 2×EE41 DMR96A、Lm 89.8 µH、中柱分布气隙 0.03 mm × 5、18:15 匝、原/副边各 2 层并联、SPSP、原边利兹线 0.05 mm × 165（h = 1.00 mm）、副边 0.05 mm × 250（h = 1.24 mm）、谐振 200 kHz、工作温度 86 °C、扫频 100 kHz–1 MHz。**缺**——Rp/Rs/Rm 的逐频点数值（记录只给最大值 6% / 30%，Fig. 9 曲线未数字化）、利兹线束排列/绞合/绝缘孔隙/填充率、绕组长度/磁芯窗口/2D FEM 边界与网格设置。**且对象是利兹线变压器，不是 PCB 平面箔绕组**；`scope_limits` 明确“不能转用为 PCB 平面绕组误差上界”。
- **可用层与判定**：**不可直接复现（仅文献比较，且与 PCB 箔验证不同类）**。PM-DOS L1 是实心箔层模型，没有利兹线孔隙/多股/绞合模型，也没有 2D FEM 阻抗矩阵或 Rm 提取流程；即使建模，还需先获得逐频点曲线数据才能对照“最大 6%”。
- **优先级**：**P2**——不作为 PCB 箔平台近期验证项；若未来要覆盖利兹线，需另建多股/孔隙模型并数字化原文曲线。

#### #6 `ranjram2019_via_array_1x5_isolation_fr_1p38`

- **数值/单位**：FR = Rac/Rdc = 1.38（1 MHz，1×5 孤立过孔阵列）；等效 Ne = 5/1.38 ≈ 3.6 个 DC 过孔。
- **来源/页/类型**：`10.1109/COMPEL.2019.8769642`，`BQ8SJ58K` / `VD3G3ZSS` p.2 正文与 Fig. 1；**PAPER_SIMULATION**（2D ANSYS Maxwell）。
- **输入核查**：**有**——1 MHz；1×5 单排孤立阵列；a = 10 mil（过孔外半径）；s = 10 mil 边到边间距；N = 5；总正弦 1 A peak；2D Maxwell。**缺**——镀层厚度与过孔高度/板厚未单列（只有“薄镀层典型 1 mil / 25.4 µm”的文字假设；记录说明该例未单列板厚/孔高）、温度/电导率未单列、FR 口径是否只计孔壁（是否含焊盘/端接铜）未明。按 PM-DOS `skin_depth(1 MHz, 20 °C)` δ = 66.08 µm，25.4 µm 镀层约 0.38δ，属于“相对趋肤深度较薄”但并非零厚度。
- **可用层与判定**：**不可直接复现（仅文献比较）**。现有 FEMM 2D AC 探针仅支持单个矩形箔，不能建多过孔阵列；FEMM coupled barrel 是 **0 Hz DC**，不能算 AC 的 FR；Maxwell `via3d` coupon 仅支持 `2via` / `3x3` 双层铜带结构，已有实跑仅 100 kHz 且 `UNVERIFIED_LIVE`，不是 1×5 孤立 2D 阵列。未来可在 FEMM 2D AC 中新增“多圆导体/过孔阵列”模型，以薄镀层为显式假设并做镀层厚度/孔高敏感性分析；在能力建立前不能声称复现。
- **优先级**：**P2（中等价值）**——端接过孔 AC 是平台空白；但需新模型，不能直接跑。

#### #7 `ranjram2019_via_termination_pair_edge_fr_2p1`

- **数值/单位**：端接对（两 1×5 过孔阵列）edge 构型 FR = 2.1；broadside 构型 FR = 1.61（2.1/1.61 − 1 ≈ +30.4%）。
- **来源/页/类型**：同上 p.5 正文与 Fig. 6；**PAPER_SIMULATION**（2D ANSYS Maxwell）。
- **输入核查**：**有**——1 MHz；两 1×5 过孔阵列；a = s = 10 mil；端接间距 dt = 0.8 mm；每端净正弦 1 A peak，Termination 2 反向。**缺**——同 #6 的镀层厚度/孔高/温度；另缺 edge / broadside 完整几何定义与 dt = 0.8 mm 的量测基准（阵列中心距或最近孔边距）、两阵列是否与绕组/其他铜结构隔离、焊盘是否计入。记录说明 excursion trace 与 3D 边缘效应不在本基准内。
- **可用层与判定**：**不可直接复现（仅文献比较）**。需在 #6 的多过孔 2D AC 模型基础上加两阵列反相激励；现有 FEMM AC 单箔探针、0 Hz coupled、Maxwell 2via coupon 均不具备该几何。
- **优先级**：**P2**——若建立 2D via-array AC 能力，可与 #6 同批覆盖。

#### #8 `shen2020_optimal_via_diameter_unfilled_0p25mm`

- **数值/单位**：未填充（空气）时使过孔阵列热阻最小的最优孔径 ≈ 0.25 mm（入表值 0.25 mm = 0.00025 m）；0.8 mm 未填充时热阻 +44%；SnAgCu 焊料填充（k = 57.3 W/mK）最优 ≈ 0.8 mm，0.2 mm 时 +23%；同面积 Pattern II（错排）热阻为 Pattern I 的 √3/2 ≈ 0.866。
- **来源/页/类型**：`10.1109/TPEL.2019.2915029`，`D3PFZ8C3` / `X9FS8BFE` p.6（s = 0.2 mm 见 p.4；Fig. 4(b)(c) 给出 t = 0.4 / 1.6 mm、k_filler = 0.026 / 0.35 / 20 / 57.3 W/mK）；**PAPER_ANALYTICAL_MODEL**（Eq. (5)–(7) 与 Fig. 4；论文称模型经 ANSYS Icepak CFD 与实验验证；**最优孔径本身是解析模型结果，不是直接测量**）。
- **输入核查**：**有**——s = 0.2 mm、板厚 t = 0.4 / 1.6 mm、k_filler 取值、Pattern I/II、44% / 23% / 0.866 数字。**缺**——Eq. (5)–(7) 的具体表达式与归一化热阻定义、阵列规模/孔径搜索区间、铜厚、焊盘/FR-4 材料与边界条件（大散热器假设等）；PDF 文本层还丢失 φ 字形，记录用 “about 0.25 mm” 表述。这些均需回读原文 p.4–6 才能重算。
- **可用层与判定**：**不可直接复现（仅文献比较）**。PM-DOS 当前没有任何热阻/热网络/FEA 热模型（全库仅有热边界免责声明）；要复现需回读原文取得 Eq. (5)–(7) 与假设，再实现 L0 热阻模型并数字化 Fig. 4 曲线对照；论文的 Icepak CFD/实验验证不在平台能力内。注意本条是热最优、不是电气 Rac/均流最优。
- **优先级**：**P2**——与电气 Rac 验证不同线；不是设计规则。

#### #9 `fineline2021_single_via_thermal_resistance_193k_per_w`

- **数值/单位**：193 K/W（单热过孔，1-D 纯铜套）；d = 250 µm、b = 25 µm、l = 1.6 mm、λCu = 384 W/mK、原文 A = π(d+b)b = 0.021588 mm²；同页空气柱热阻 1,244,712 K/W（并联可忽略）。
- **来源/页/类型**：Fineline 技术指南（A. Schweitzer，2021-11）p.5，Zotero `U98NDAGF` / `NT95C2VX`，无 DOI；**ENGINEERING_TECHNICAL_GUIDE_CALCULATION**（1-D 解析算例，非实测、非 FEA、非同行评审）。
- **输入核查**：**全部显式**——d、b、l、λCu、闭式公式 `R_th = l/(λCu·A)`、A 公式、填充（空气）与忽略项。作为理想 1-D 铜套算例，不需频率/电流/温度/边界条件。唯一口径差异：按 `A = π(d+b)b` 用未舍入尺寸计算，A = 0.02159845 mm²，原文写 0.021588 mm²（相对差 0.048%）；对应 R_th = 192.915 K/W（精确 A）vs 193.008 K/W（原文 A），两者四舍五入均为 **193 K/W**。
- **可用层与判定**：**可立即定量复现（L0 解析）**。`analytical/conductor.py::via_barrel_area(250e-6, 25e-6)` 给出完全相同的 A = 2.159845e-8 m²（`π·b·(d+b)`）；但平台目前没有热阻函数、单元测试或复现记录，需新增一个最小 L0 纯函数 + 测试 + 复现记录（建议 ID：`REPRO-FINELINE-2021-VIA-RTH`），才能把本条从 `CURATED_NOT_REPRODUCED` 推进为 `REPRODUCED`（仅限 1-D 公式）。边界：不含焊盘/铜平面扩散热阻、界面材料、对流/辐射；不能外推为板级热设计或任何热签核。
- **优先级**：**P0**——10 条中唯一可立即完整定量复现的条目。

#### #10 `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt`

- **数值/单位**：45 mW/cm³ = 45 kW/m³ = 45,000 W/m³；总磁芯损耗 90 mW；500 kHz、40 mT peak AC（ΔB = 80 mT，正激单极性摆幅）；ER25（Ae = 70×10⁻⁶ m²，隐含 Ve ≈ 2 cm³）；48 V 输入 / 2.5 V 输出 / 6:1 匝比 / 单匝副边。
- **来源/页/类型**：Dixon，TI “Designing Planar Magnetics (Topic 4)” p.19（印刷页 4-17），Zotero `TLFQ9RWZ` / `2897VZG3`，无 DOI；**ENGINEERING_PRESENTATION**（2006 TI 研讨会设计示例，从 3F35 磁芯损耗曲线反查得到，不是受控测量）。
- **输入核查**：**有**——频率 500 kHz、B_pk = 40 mT / ΔB = 80 mT、材料 3F35、磁芯 ER25/Ae、单极性正激波形、总损耗 90 mW。**缺**——温度（`temperature_c: null`）、详细 B(t)（占空比/上升沿/直流偏置）、磁芯有效体积 Ve/有效长度 le（≈2 cm³ 是从 90 mW ÷ 45 mW/cm³ 反推，并非原文给出的 datasheet 值）、3F35 的 Steinmetz/iGSE 参数（PM-DOS 41 条厂商库不含 3F35；只含 3C90/3C94/3C95/3C96/3C98/3F3/3F36/3F4/N87/PC95）。记录亦明确该值“不是 Steinmetz 参数拟合”。
- **可用层与判定**：**部分核对（仅单位/隐含体积）**。可立即核对：45 mW/cm³ = 45,000 W/m³；90 mW ÷ 45 mW/cm³ = 2.0 cm³。但 **Pv(500 kHz, 40 mT) 不能复现**：`core_materials.steinmetz_loss_density` 要求库内材料 + 明确温度，对 3F35 或 `temperature_c=None` 会拒绝；`core_loss.py` 的 Steinmetz/iGSE 公式无内建材料参数，iGSE 还需要 B(t) 波形；原文值是读曲线而非受控测量。不可用单点反拟合 Steinmetz 参数，也不可凭记忆补 3F35 系数。
- **优先级**：**P1（低）**——若未来要作为磁芯损耗验证点，须先从一次厂商数据按明确温度/材料补入 3F35 参数（单列 provenance），并明确波形假设；本条当前仅保留单位换算/量级 sanity 记录。

---

## 3. 与 `knowledge/reproduction.py` 已有 Xie 2026 复现的关系

### 3.1 已有 `REPRO-XIE-2026-3LAYER` 实际复现了什么

| 维度 | 已有 `REPRO-XIE-2026-3LAYER` | v014 #1 | v014 #2 |
|---|---|---|---|
| 论文 / DOI | Xie et al., Electronics 2026, 15, 2032；`10.3390/electronics15102032` | 同 | 同 |
| 位置 / 工况 | **Section 2.2, Eqs. (5)–(11), pp. 5–7**；1 MHz；3 层 2-D 轴对称 Maxwell 涡流模型；箔 3.6 × 0.07 mm，层间距 0.07 mm | **p.18 Table 3**；1 MHz；8 层 4:1 样机（两块 4 层 PCB 叠放，DMR95 PTS18） | **p.15 Table 2**；同上“对称结构”8 层样机 |
| 复现对象 | 用论文印刷的 3×3 复阻抗矩阵 `Zcoil` + 两个连接矩阵 B，求解源支路 1e9 Ω 的连接网络，复算线圈损耗 | 优化互连结构实测 R_ac = 80.55 mΩ（及 94.25 / 82.69 / 84.25 mΩ 对照） | 理论计算 73.14 vs 实测 84.25 vs 3D FEM 79.93 mΩ；偏差 11.11 / 4.32 mΩ |
| 方法 / 层 | L0 电路代数；`Zcoil` 本身取自论文（并未由 PM-DOS 重算 2-D 轴对称 FEM） | 需 Maxwell 3D 全结构（或经确认的 8 层 Zcoil）+ 实测夹具对照 | 需论文理论模型 + 论文 3D FEM + 实测 |
| 现有结果 | `REPRODUCED`：scheme-1 损耗 1.22869 mW（−0.025%）、scheme-2 0.87260 mW（+0.0003%）；scheme-1 层电流幅值最大相对差 0.013%；如实记录 scheme-2 印刷电流 triplet `[-0.5, -0.5, 1.0]` 与 0.8726 mW 不自洽（按印刷 Zcoil 应为 1.0310 mW） | 未复现；`CURATED_NOT_REPRODUCED` | 未复现；`CURATED_NOT_REPRODUCED` |

### 3.2 是否重复 / 可扩展

- **不重复，也不覆盖 #1/#2**。已有复现是同一论文的另一个算例：3 层理想箔的**互连矩阵代数**验证（mW 级线圈损耗）；v014 #1/#2 是 8 层 4:1 实物的**mΩ 级阻抗**与“理论/FEM 相对实测偏差”。两者对象、量纲、证据类型均不同。不能把 `REPRO-XIE-2026-3LAYER` 的 `REPRODUCED` 记为“Xie 2026 基准点已复现”。
- **可扩展 1（1 MHz 单箔对比，非本条复现）**：`solvers/femm/ac_probe.py` 的 `FemmAcFoilSpec` 支持设置 width / thickness / frequency。可新增 1 MHz 单箔 FEMM 2D AC 探针运行：
  - 箔 3.6 × 0.07 mm（Section 2.2 箔尺寸）与箔 10 × 0.5 mm（与已有 100/400 kHz 探针同几何）；
  - L0 参考（本轮用项目函数算得，仅参考不是结果）：1 MHz、20 °C 时 δCu = 66.08 µm；70 µm 箔 Δ = 1.0593，对称 1-D slab F_R = 1.0070，单边 Dowell m=1 F_R = 1.1068；0.5 mm 箔 Δ = 7.5663，对称 slab F_R = 3.7880，单边 Dowell m=1 F_R = 7.5663；
  - 已有 v014 18 例扫描表明：2-D FEMM 结果并不总落在两 1-D 带之间——0.5 mm 厚箔在 10 mm 宽时位于带内（w10×t0.5 mm @100 kHz：1.9238 ∈ [1.1690, 2.3553]；@400 kHz：3.7217 ∈ [2.3553, 4.7846]），而 0.1 mm 薄箔高于单边 Dowell m=1（w10×t0.1 mm @100 kHz：1.2687 vs 1.0047），且观测趋势是“箔越宽 R_ac/R_dc 越高”。因此 3.6 × 0.07 mm @ 1 MHz 不应预设落在带内，须实测并如实报告方向。
  - 该扩展只证明“FEMM 2D AC 单箔在 1 MHz 的适用范围与有限宽度偏差”，**不是**对 #1（80.55 mΩ）或 #2 的复现。
- **可扩展 2（连接网络求解器复用）**：若未来通过 Maxwell 3D 或论文/作者数据获得经过核验的 8 层 `Zcoil` 与对应 B 矩阵，`solve_impedance_connection` 可直接推广到 8 层求解。但已有 1e9 Ω 源支路模型、0.5 因子约定和 scheme-2 印刷电流不一致是 Section 2.2 特定算例的注意事项，不应原样套到实测样机阻抗上。
- **可扩展 3（L1 逐层复核）**：`foil_layer_sequence_loss` 可在完整层序/每层电流/匝长给定后做 1-D 层序估算，用于解释“层序/proximity 贡献”，但它不含端接/过孔/磁芯/3-D，不能替代 Maxwell 3D 目标结果。

---

## 4. 优先级与行动清单

| 优先级 | 条目 | 现在能做什么（现有能力） | 缺什么 / 需要什么能力 | 出口判据（建议预先声明） |
|---|---|---|---|---|
| **P0 立即（L0 完整复现）** | #9 Fineline 193 K/W | 新增最小 L0 函数 `R_th = l/(λ·π(d+b)b)` + 单测 + 复现 JSON/MD（复用 `via_barrel_area` 面积式） | 无输入缺口；仅需注意原文 A 的 0.048% 舍入差 | 精确 A：192.915 K/W（−0.044%）；原文 A：193.008 K/W（+0.004%）；容差 ≤0.1%；状态 `REPRODUCED`（仅 1-D 铜套公式） |
| **P0 立即（L0 sanity）** | #10 Dixon 45 mW/cm³ | 单位换算 + 隐含体积核对；登记缺失项 | 3F35 一次参数（明确温度）、B(t)/占空比、Ve/le | 仅记录 `PARTIAL`/Pv 点 `UNVERIFIED`；不拟合参数、不写入材料库 |
| **P0 立即（L2 探针扩展）** | Xie Section 2.2 单箔（**不是 #1/#2**） | 现有 `ac_probe` 在 1 MHz 跑 3.6×0.07 mm 与/或 10×0.5 mm 单箔；对照 L0 对称 slab / L1 Dowell m=1；与 100/400 kHz 扫描趋势衔接 | 仅需新 FEMM 会话、后检与哈希清理；无新物理 | 记录 R_ac/R_dc、与 1-D 偏差、网格噪声、KCL/功率恒等；只对实跑 case 给状态；禁止标为“Xie 8 层 80.55 mΩ 复现” |
| **P1 需补输入后做 L1 / Maxwell 3D** | #1 #2 Xie 8 层；#3 Li 2023；#4 PIM | 只读回查原 PDF 页补齐参数清单；能算的 L1 1-D 对照（明确边界） | #1/#2：宽、匝长、介质厚度、过孔/端接、叠层、温度、夹具；#3：Fig. 4–9 的 3D 几何、磁芯、叠层、温度；#4：绕组宽长/层数、气隙位置与间距、夹具、温度 + **带气隙磁芯 AC 能力** | 输入齐 → 建一个 Maxwell 3D（#4 需 FEMM 2D AC 带磁芯气隙或 Maxwell 3D）；不齐 → 保持 `CURATED_NOT_REPRODUCED`；假设只能做敏感性 |
| **P2 能力缺口 / 仅文献比较** | #5 Shen 2026（Litz）；#6 #7 Ranjram（via-array AC）；#8 Shen 2020（thermal） | 仅文献比较；记录能力缺口与所需输入 | #5：利兹线模型 + 逐频点 Rp/Rs/Rm 数据（且对象非 PCB 箔）；#6/#7：2D 多过孔 AC 模型（薄镀层/孔高显式假设 + 敏感性）；#8：回读 Eq. (5)–(7) + Fig. 4 数字化 + 热模型 | 能力实现前不声称复现；单点不作设计规则/误差上界 |

**为什么把 #1/#2 放在 P1 而不是 P0**：两者与已有复现同论文但不同算例；记录只给铜厚、连接表和总值，没有宽、长、介质厚度、过孔端接几何和温度。任何用 L1/Dowell 算出的“Rac”都必须先假设这些缺失尺寸，属于假设分析而非复现；正确顺序是先回读原文补齐输入，再建 Maxwell 3D。1 MHz 单箔探针扩展只需运行现有能力，故列为 P0，但必须与 #1/#2 的目标分开记录。

---

## 5. 最小可执行验证计划（5 步）

> 总原则：先做输入齐全且现有层能闭合的条目；每一步都先声明对照量、容差与证据边界；任何不匹配如实记 FAIL/PARTIAL/UNVERIFIED，不调参追文献数字；文献单点只作 benchmark reference，不作设计规则。

### Step 1（现在，L0，约 0.5 天）：完整复现 #9 单过孔热阻并落盘复现记录

- **动作**：新增一个最小 L0 纯函数（如 `via_sleeve_thermal_resistance(d_finished_m, plating_m, length_m, k_cu_w_mk)`，放在 `analytical/conductor.py` 或独立 `analytical/via_thermal.py`；仅复用现有 `via_barrel_area` 面积式）+ 单元测试 + `knowledge/reproduction.py` 新复现函数或脚本 + `artifacts/literature/` 复现记录（建议 `REPRO-FINELINE-2021-VIA-RTH`）。
- **输入与预期**：d = 250 µm、b = 25 µm、l = 1.6 mm、λ = 384 W/mK；A = π(d+b)b = 2.159845e-8 m²（0.02159845 mm²）；R_th = 192.915 K/W；若按原文印刷 A = 0.021588 mm² 则 193.008 K/W；对照 193 K/W，建议容差 ≤0.1%（或 ±0.5 K/W）。
- **证据/未知项**：测试输出、复现记录 JSON/MD、数据状态变更（仅该条、仅 1-D 公式）；无公式内未知项；明确排除焊盘/铜平面扩散、界面材料、对流/辐射，不构成板级热签核。

### Step 2（现在，L0 sanity，约 0.5 小时）：#10 Dixon 单位/体积核对 + 缺口登记

- **动作**：只读计算并记录 45 mW/cm³ = 45 kW/m³ = 45,000 W/m³，90 mW ÷ 45 mW/cm³ = 2.0 cm³；在评估记录中写明 `core_materials.steinmetz_loss_density` 对 3F35/缺温度的拒绝行为与 `core_loss.py` 无内建材料参数，登记缺口（温度、B(t)/占空比、Ve/le、3F35 一次参数）。
- **退出判据**：Pv(500 kHz, 40 mT) 保持 UNVERIFIED/仅部分核对；不从单点拟合 Steinmetz，不将 45 mW/cm³ 写成材料参数或设计规则。

### Step 3（现在，L2 探针扩展，约 1 次 FEMM 会话）：1 MHz 单箔 FEMM 2D AC

- **动作**：用现有 `FemmAcFoilSpec` / `run_ac_probe`（或调用 `simulate_ac_foil_case` 的小脚本；几何/频率在 spec 中显式给出、不修改默认探针结论）跑两组 1 MHz 单箔：(a) 3.6 mm × 0.07 mm（Section 2.2 箔尺寸）；(b) 10 mm × 0.5 mm（与已有 100/400 kHz 探针同几何）；0 Hz 作 R_dc 锚（解析值对照）、1 A peak、rho = 1.724e-8 Ω·m、mesh 与空气盒按现有探针约定（0.07 mm 箔需相应加密 mesh 并做两档网格噪声检查）；记录节点/单元、KCL、功率恒等、两档网格差；按 V0.1.3/0.1.4 临时文件政策记录 SHA-256/大小清单后清理 `.fem/.ans`。
- **预先声明的 L0 参考（不是结果）**：δ(1 MHz, 20 °C) = 66.08 µm；0.07 mm 箔 Δ = 1.0593，对称 1-D slab F_R = 1.0070，Dowell m=1 F_R = 1.1068；0.5 mm 箔 Δ = 7.5663，对称 slab F_R = 3.7880，Dowell m=1 F_R = 7.5663。鉴于已有 18 例中薄箔可高于单边 Dowell、且越宽比值越高，对 3.6 × 0.07 mm @ 1 MHz 不预设落在带内，按实跑报告。
- **边界/未知项**：这是 FEMM 2D AC 探针在 1 MHz 的新 case，需按实际后检决定状态，不回写或扩大既有 `ac_magnetics_probe.json` 的 VERIFIED 范围；不声称复现 #1/#2（8 层 80.55 mΩ / Table 2 偏差）。

### Step 4（紧接着，桌面工作，约 0.5–1 天）：#1–#4 参数闭合 gate

- **动作**：只读回查原文页（Xie p.13–15、Li p.3–9、PIM p.10–11），为 #1–#4 每条填“几何（宽/长/介质/过孔/磁芯/叠层）/频率/铜厚/电流与激励/端口与边界/材料/温度/夹具或仿真设置”核对表，逐条标记 `READY_L1`、`READY_MAXWELL3D`、`NEEDS_NEW_PHYSICS`（#4 气隙 fringing）或 `BLOCKED_MISSING_INPUT`。
- **规则**：不得用猜测的宽/长/温度直接生成 PASS 数字；必须假设时单列为“假设/敏感性分析”。对 #2 单独记录“论文理论模型去除了外部端子与层间互连”（与完整样机不是同一对象）。
- **退出判据**：可审计的参数闭合矩阵；只有 `READY_*` 条目进入 Step 5，其余保持 `CURATED_NOT_REPRODUCED` 并写明缺口。

### Step 5（条件执行，L3 Maxwell 3D 或新能力）：只做一个最成熟候选

- **动作**：若 Step 4 产出 `READY_MAXWELL3D` 条目，只选一个（优先几何更可能补齐的 Xie 8 层对称结构或 Li 2023）建 Maxwell 3D EddyCurrent 模型：DC/低频锚定 + 论文频点 + 多级网格收敛 + 电流/功率后检 + 原始文件哈希清理；对照论文报告值（实测或 3D FEM），预先声明对照容差（例如相对差 ≤5%，或按论文自身报告的不确定度；PASS/FAIL/PARTIAL 如实记录并解释差异来源）。若只有 `READY_L1`，只做 L1 1-D 对照并明确“无限宽箔/无气隙/无端接”边界，不称为 3-D 复现。
- **条件分支（不在关键路径）**：仅当平台把端接过孔 AC 列为下一优先级，才在 FEMM 2D AC 中新增多过孔阵列能力覆盖 #6/#7（把薄镀层 ≈25.4 µm、孔高 1.6 mm 作为显式假设并做敏感性）；仅当热模型立项，才回读 #8 Eq. (5)–(7) 并数字化 Fig. 4 做 L0 热模型。两者在能力实现前保持“仅文献比较”。
- **不要做的**：#5（利兹线）在建立利兹线模型且取得逐频点数据前不投入 PCB 箔验证；任何条目都不从单点拟合材料参数、不将文献值写成设计规则/误差上界/放行阈值。

---

## 6. 证据、未知项与限制

### 6.1 本轮实际读取与核对

- **数据/文档**：`datasets/literature/curated_benchmark_points_v014.jsonl`（10 行，逐行读取）；`docs/research/curated_benchmarks_v014.md`（10 条整理依据与 `scope_limits`）；`docs/research/literature_zotero_data_v013.md`（片段来源与限制）；`README.md`；`AGENTS.md`。
- **代码/产物**：`knowledge/reproduction.py`（`ZCOIL_OHM`、`B_SCHEME_1/2`、`solve_impedance_connection`、`reproduce_xie2026_three_layer`）；`artifacts/literature/reproduction_xie2026.json` / `.md`（`REPRODUCED`，对比误差与 scheme-2 不一致）；`analytical/conductor.py`、`analytical/eddy.py`、`analytical/core_loss.py`、`analytical/core_materials.py`、`solvers/dowell/engine.py`、`solvers/femm/ac_probe.py`、`solvers/maxwell/{live_benchmark,via3d_runner,models3d}.py`（函数/类清单与文档字符串）；`datasets/core_loss/steinmetz_parameters_v013.jsonl`（材料集合核对：无 3F35/DMR95/DMR96A）；`artifacts/data_factory/femm_ac_probe/foil_scan_v014.json`（18 例与 1-D 带对照）；`artifacts/maxwell_via3d/via3d_live_summary.json`（`UNVERIFIED_LIVE`、limitations）；`artifacts/maxwell_v012/ac_crosscheck_femm2d.json`、`artifacts/maxwell_v012/*.json`（块/双箔状态与 limitations）。
- **本轮 L0 纯算术复核**（调用项目函数，非求解器运行）：`copper_resistivity(20 °C)` = 1.724e-8 Ω·m；`skin_depth`：100 kHz = 208.97 µm、200 kHz = 147.77 µm、400 kHz = 104.49 µm、500 kHz = 93.46 µm、1 MHz = 66.08 µm；1-D 因子：70 µm @ 1 MHz（Δ=1.0593，对称 1.0070，Dowell m=1 1.1068）、0.5 mm @ 1 MHz（Δ=7.5663，对称 3.7880，Dowell m=1 7.5663）；`via_barrel_area(250 µm, 25 µm)` = 2.159845e-8 m²；R_th：192.915 K/W（精确 A）/ 193.008 K/W（原文 A）；单位换算 45 mW/cm³ = 45,000 W/m³、90/45 = 2.0 cm³；数值自洽：55.6/3.4 = 16.35、55.6/16.4 = 3.39 mΩ、5/1.38 = 3.623、2.1/1.61 − 1 = +30.4%、4.24/0.85 = 4.99、5.24/4.24 − 1 = +23.6%。

### 6.2 主要未知项（按条目）

| 条目 | 缺失/未知（决定能否复现） |
|---|---|
| #1 / #2 Xie 8 层 | 箔宽、匝长、层间介质/叠层、过孔/端接几何、温度、夹具接触/焊点；#2 另缺论文理论模型方程/边界与 3D FEM 设置 |
| #3 Li 2023 | 3D 绕组几何（Fig. 4–9）、线宽/匝长、磁芯几何、叠层/介质、端口激励设置、温度 |
| #4 PIM 电感 | 绕组宽/长/层数、气隙位置与数量、绕组-气隙间距、磁芯窗口、夹具/杂散、温度；平台无气隙 fringing/磁芯 AC 能力 |
| #5 Shen 2026 | 逐频点 Rp/Rs/Rm 数据、利兹线束结构/孔隙、磁芯窗口/绕组长度、2D FEM 设置；对象为利兹线非 PCB 箔 |
| #6 / #7 Ranjram | 镀层厚度、孔高/板厚、温度/电导率、焊盘是否计入、dt 几何基准；平台无 2D via-array AC 能力 |
| #8 Shen 2020 | Eq. (5)–(7)、归一化热阻定义、阵列规模/孔径区间/铜厚/边界假设、Fig. 4 曲线；平台无热模型 |
| #9 Fineline | 公式内无未知；边界为 1-D 纯铜套（不含焊盘/铜平面扩散、界面材料、对流/辐射）；A 的 0.048% 舍入差已记录 |
| #10 Dixon | 温度、B(t)/占空比/直流偏置、Ve/le、3F35 一次 Steinmetz/iGSE 参数；平台无 3F35 数据 |

### 6.3 限制

1. 本文是**桌面可复现性评估**：未运行任何求解器，未回读原 PDF；数值/页码/口径以 v014 人工核对记录为准，L0 纯算术仅验证 #9 与单位换算等子项，不构成对任何求解器精度、模型泛化或硬件的验证。
2. “A/B/C”分级只描述**当前平台能力与输入完备度**，不是完成状态；10 条数据在落盘复现记录前仍为 `CURATED_NOT_REPRODUCED`。本轮只新增本评估文档，未修改数据、代码、测试、artifact 或 manifest。
3. 所有文献单点（含 1 MHz 80.55 mΩ、55.6 mΩ、4.24 mΩ、193 K/W 等）仅作 research-only benchmark reference：不得升级为设计规则、材料库参数、误差上界或放行阈值；硬件仍为 `NOT_RELEASED`。
