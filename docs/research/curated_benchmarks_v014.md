# 文献验证基准点人工整理（v0.1.4 / curated benchmarks v014）

- **整理 / 核对时间（UTC）**：2026-12-28，`retrieved_at = 2026-12-28T05:25:20Z`
- **结构化数据**：`datasets/literature/curated_benchmark_points_v014.jsonl`（**10 行**，25,267 字节，SHA-256 `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5`）
- **测试**：`tests/test_curated_benchmark_points.py`（只读校验 schema / 正数 / 单位白名单 / 来源字段 / quote 长度 / provenance / 与本文档交叉引用）
- **上游未整理片段**（只读引用，不改写）：
  - `datasets/literature/zotero_numeric_extracts_v013.jsonl`（496 条，310,567 字节，SHA-256 `05820f43456b2a285888708c71d02b929062615ea7d132747f46e2c48555730b`，`UNVERIFIED_SNIPPET_NOT_CURATED`）
  - `datasets/literature/oa_case_extracts_v013.jsonl`（40 条，32,686 字节，`UNVERIFIED_SNIPPET_NOT_CURATED`；对应 OA PDF 已删除）
  - 只读映射：`datasets/literature/zotero_numeric_manifest_v013.json`（`scanned_pdfs[]` 给出 `zotero_key / attachment_key / pdf_filename / pdf_sha256(16 位前缀) / pages`）
- **条目状态**：10 条全部为 `verification_status = "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET"`、`status = "CURATED_NOT_REPRODUCED"`。这表示**数值、单位、工况已回到原始 Zotero PDF 指定页（或已存 OA 片段）人工核对**，**不表示** PM-DOS 任何模型已复现这些基准，也不构成设计规则或硬件放行（硬件仍为 `NOT_RELEASED`）。

## 1. 方法与口径

1. **候选来源**：按 v013 关键词（`AC resistance`、`Dowell`、`winding loss`、`via` / `过孔`、`core loss` / `Steinmetz` / `磁芯损耗` 等）从 496 条 Zotero 片段中筛出约 60 条数值候选，再逐条只读打开 `<ZOTERO_DATA>/storage/<attachment_key>/<pdf_filename>` 的 PDF 指定页（`page` 为 1-based PDF 物理页，与 v013 一致），阅读数值所在段落、表格标题/表体与图注；同时通读 40 条 OA 片段。
2. **入表门槛**：数值、单位、关键工况（频率 / 几何 / 材料等）与证据类型（实测 / 仿真 / 解析模型 / 工程演示）均可从原页或已存 OA 片段确认；无法确认或仅有图线/近似百分比者不入结构化集合。上限 10 条，按“直接可验证性 + 工况完整度 + 与 PM-DOS 模型验证的相关性”排序。
3. **quote 口径**：为对应 PDF 页文本经空白归一化后的连续原文短引文（≤300 字符；实际 66–204 字符）；中文引文仅受 PDF 换行造成的空白影响，已去除换行空白（核对时用去空白子串比对）；BQ8SJ58K 的 `ﬁeld` 保留 PDF 连字 `ﬁ`；Xie 2026 p.15 的欧姆符保留 PDF 原字符 `mΩ`（U+2126）。未复制整段/整表/全文。
4. **单位口径**：`value` / `unit` 保留原文报告单位；`value_si` / `unit_si` 为换算值（1 mΩ = 1e-3 Ω；1% = 0.01；1 mm = 1e-3 m；1 mW/cm³ = 1e3 W/m³；`K/W`、`1` 的换算因子为 1）。负号/百分比等派生量只在 `notes` / `conditions` 中说明并标明为整理者计算。
5. **只读合规**：Zotero 库与 PDF 均未修改；PDF 仅用 PyMuPDF 只读打开核对，未复制进仓库；每条的 `pdf_sha256`（16 位前缀）已与 manifest 及实际文件 SHA-256 核对一致。OA PDF 已删除，只使用 JSONL 中已存短片段与元数据，未凭记忆补全全文。
6. **数字核对脚本（一次性本地核验，未入仓库）**：10/10 条 `pdf_sha256`、`pdf_filename` 与 manifest 一致；10/10 条 quote 在指定页可回查（9 条为空白归一化后精确连续子串，1 条中文引文为去空白后连续子串）。

## 2. 入表条目清单（10 条）

| # | case_id | 主题 | 数值（原文 → SI） | 关键工况 | 来源（DOI / Zotero key / PDF 页） | 证据类型 | 可验证什么 |
|---:|---|---|---|---|---|---|---|
| 1 | `xie2026_planar_rac_optimized_1mhz` | 平面绕组 AC 电阻（实测） | 80.55 mΩ → 0.08055 Ω（4 次平均） | 1 MHz；4:1；8 层（两块 4 层 PCB 叠放）；DMR95 PTS18 | `10.3390/electronics15102032`；`5UQXRZWP` / `7JH5HAWG` p.18（Table 3） | PAPER_EXPERIMENT | 1 MHz 平面变压器（优化互连结构）AC 电阻量级与互连方案差异 |
| 2 | `xie2026_planar_rac_model_deviation_1mhz` | AC 电阻模型偏差（实测 vs 理论/3D FEM） | 理论偏差 11.11 mΩ（绝对，实测 84.25 / 理论 73.14 / 仿真 79.93 mΩ） | 1 MHz；对称结构（4:1，8 层；L1/L4/L5/L8 串联原边，L2/L3/L6/L7 并联副边） | 同上 p.15（Table 2） | PAPER_EXPERIMENT（含文中仿真/理论对照） | 理论模型/3D FEM 相对实测的偏差幅度（−13.2% / −5.1%） |
| 3 | `li2023_matrix_planar_rac_proposed_500khz` | 平面绕组 AC 电阻（3D 仿真） | 4.24 mΩ → 0.00424 Ω（折算到原边；对比 4.71 / 5.24 mΩ） | 500 kHz；13 层；2 oz；6:1（1 匝原/副边）；Ansys Maxwell 3D | `10.1109/JESTPE.2022.3215623`；`6SQ9CVMQ` / `YIQDS8L9` p.7（Table II） | PAPER_SIMULATION | 500 kHz 矩阵平面变压器 AC/DC 电阻仿真基准 |
| 4 | `pim_inductor_rac_55p6mohm_200khz` | 平面电感 AC 电阻（实测，含气隙边缘磁通） | 55.6 mΩ → 0.0556 Ω（=16.4×Rdc） | 200 kHz 电感电流纹波（开关 100 kHz）；2 匝；0.5 mm 气隙；EILP-64 N87；4 oz (140 µm) 铜 | `10.1109/tie.2012.2186777`；`68XNU4EX` / `C67SBK6R` p.11（中文译文 `NIIDXI3C` p.10 同值） | PAPER_EXPERIMENT | 带气隙平面电感 AC 电阻及 fringing 放大系数 (16.4×) |
| 5 | `shen2026_litz_dowell_deviation_6pct` | Dowell 偏差（模型 vs 2D FEM） | 最大相对误差 6%（Bessel 法高频段 30%） | 100 kHz–1 MHz；CLLC 利兹线变压器 18:15，2×EE41 DMR96A，分布气隙 0.03 mm×5，200 kHz 谐振，86 °C | `10.13234/j.issn.2095-2805.2026.1.10`；`9XATYKQF` / `TH8RPQJV` p.9（结论亦见 p.10） | PAPER_SIMULATION | Dowell 类一维模型在利兹线（非 PCB 箔！）上的误差量级 |
| 6 | `ranjram2019_via_array_1x5_isolation_fr_1p38` | 过孔阵列 AC 电阻因子（2D 仿真） | FR = Rac/Rdc = 1.38（有效孔数 Ne = 3.6 / 5） | 1 MHz；1×5 孤立阵列；a = s = 10 mil；总正弦 1 A peak；2D ANSYS Maxwell | `10.1109/COMPEL.2019.8769642`；`BQ8SJ58K` / `VD3G3ZSS` p.2（Fig. 1） | PAPER_SIMULATION | 过孔阵列邻近效应导致的 Rac/Rdc 升高与均流不均 |
| 7 | `ranjram2019_via_termination_pair_edge_fr_2p1` | 过孔端接对 AC 电阻因子（2D 仿真） | 边缘构型 FR = 2.1（宽边构型 FR = 1.61） | 1 MHz；1×5 端接对；a = s = 10 mil；端接间距 dt = 0.8 mm；每端 1 A 反向 | 同上 p.5（Fig. 6） | PAPER_SIMULATION | 平面绕组端接过孔阵列的构型敏感性（edge vs broadside） |
| 8 | `shen2020_optimal_via_diameter_unfilled_0p25mm` | 过孔热设计（解析模型） | 最优孔径 ≈ 0.25 mm → 0.25 mm；0.8 mm 时热阻 +44% | 未填充（空气）；孔间距 s = 0.2 mm；SnAgCu 填充时最优 ≈ 0.8 mm，0.2 mm 时 +23% | `10.1109/TPEL.2019.2915029`；`D3PFZ8C3` / `X9FS8BFE` p.6（Eq. 7 / Fig. 4） | PAPER_ANALYTICAL_MODEL | 过孔阵列热阻对孔径/填充材料的最优趋势 |
| 9 | `fineline2021_single_via_thermal_resistance_193k_per_w` | 单过孔热阻（工程计算） | 193 K/W → 193 K/W | d = 250 µm；镀铜 25 µm；板厚 1.6 mm；λCu = 384 W/mK；A = 0.021588 mm² | 无 DOI；`U98NDAGF` / `NT95C2VX` p.5 | ENGINEERING_TECHNICAL_GUIDE_CALCULATION | 一维铜套热阻解析公式的可复算 sanity check |
| 10 | `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt` | 磁芯损耗密度（工程演示） | 45 mW/cm³ → 45,000 W/m³（总计 90 mW） | 500 kHz；40 mT 峰值 AC（ΔB = 80 mT）；3F35；ER25；单匝副边正激 | 无 DOI；`TLFQ9RWZ` / `2897VZG3` p.19（印刷页 4-17） | ENGINEERING_PRESENTATION | 500 kHz / 40 mT 下 3F35 体积损耗密度点数级复核 |

### 2.1 逐条说明（工况 / 证据 / 限制）

#### 1) `xie2026_planar_rac_optimized_1mhz`（Xie 等，Electronics 2026）
- **数值**：p.18 Table 3 四种互连结构各测 4 次；优化结构 79.67 / 81.13 / 78.56 / 82.82 mΩ，平均 **80.55 mΩ**；三明治 94.25、交错 82.69、对称 84.25 mΩ。Table 3 原列顺序即 Optimized / Sandwich / Interleave / Symmetrical。
- **工况**：p.13–14：4:1，DMR95（DMEGC）PTS18 磁芯，两块相同 4 层 PCB 叠放共 8 层（L1–L8）；金相截面铜厚 L1 43.16 / L2 16.23 / L3 14.76 / L4 42.12 µm；优化结构为原边 L2,L4,L6,L8 串联、副边 L1,L3,L5,L7 并联（p.18）；对称结构为原边 L1,L4,L5,L8 串联、副边 L2,L3,L6,L7 并联（p.13）。测量：副边短路、原边测阻抗，WK6500B 阻抗分析仪 + 1J1011 夹具（p.14）；1 MHz 条件来自 p.18 表后结论句。温度未报告。
- **可验证**：1 MHz 平面变压器 AC 电阻（约 80 mΩ 量级）与互连结构差异（优化 80.55 vs 三明治 94.25，约 −14.5%）。
- **限制**：单一原型、仅 1 MHz、无温度记录、仅 4 次重复测量作为离散度信息；不能当作通用设计规则。

#### 2) `xie2026_planar_rac_model_deviation_1mhz`（Xie 等，Electronics 2026）
- **数值**：p.15 Table 2 / 正文（1 MHz，对称结构）：阻抗分析仪实测 **84.25 mΩ**；3D FEM 仿真 79.93 mΩ（偏差 4.32 mΩ）；理论计算 73.14 mΩ（偏差 **11.11 mΩ**，为入表值）。整理者计算：理论 −11.11 mΩ（−13.19%）、仿真 −4.32 mΩ（−5.13%）。
- **工况**：同一 8 层 4:1 对称结构（见条目 1）；理论模型去掉了外部端子与层间互连部分（p.15）；3D FEM 采用物理结构模型，副边短路、原边单位电流激励（p.15）。
- **可验证**：AC 电阻理论/数值模型相对实测的偏差量级；可用于给 PM-DOS 的 L1/Dowell 类解析模型与 3D FEM 偏差设定对照。
- **限制**：单原型、单频点；作者把部分差异归因于夹具接触电阻、焊点与 PCB 制造公差；不是一般性误差上界。
- **入口**：v013 片段位于同文 p.18（Table 3）；本偏差点位于同次回页复核的 p.15 Table 2。

#### 3) `li2023_matrix_planar_rac_proposed_500khz`（Li 等，IEEE JESTPE 2023）
- **数值**：p.7 Table II（原表标题印刷为 “WINGDING RESISTANCES COMPARISON”）：Proposed 13-layer：Rdc 0.85 mΩ、**Rac（折算到原边，500 kHz）4.24 mΩ**；Counterpart 13-layer：0.92 / 4.71 mΩ；Counterpart 10-layer：1.11 / 5.24 mΩ。
- **工况**：p.7 正文与 Fig. 11 图注：Ansys Maxwell 3D 仿真，扫频 100 kHz–1.1 MHz、步长 100 kHz；p.3：1 中心柱 + 6 边柱矩阵磁芯，原/副边均 1 匝实现 6:1，6 个平面变压器原边串联、副边整流并联，500 kHz / 30 V / 5 V / 660 W LLC；p.6：原边 30 A RMS、每个副边整流 21.3 A、按 15 A/mm² 选 2 oz 铜，13 层 = 4 层并联原边 + 3 种副边 × 3 层 = 9 层；磁芯占位 35.2×36.8 mm² vs 56.8×33.8 mm²。温度未报告。
- **可验证**：500 kHz 矩阵平面变压器 AC/DC 电阻仿真基准与 13 层 vs 10 层对比（4.24 → 5.24 mΩ，+23.6%）。注意 4.24 mΩ 是折算到原边、副边短路的整体绕组电阻。
- **限制**：仅仿真（论文未给出这些电阻值的实测对照）；完整三维几何需依据原文 Fig. 4–9 重建；未报告温度。

#### 4) `pim_inductor_rac_55p6mohm_200khz`（PIM 模块，IEEE TIE 2013）
- **数值**：英文原文 p.11：“The ac resistance of each inductor is **55.6-mΩ** when the inductor current ripple works at 200-kHz.” 同页：气隙 fringing 使 L1/L2 的 AC 电阻为 DC 电阻的 **16.4 倍**；Fig. 13(b) 标注 55.6 mΩ、3.4 mΩ、5.81 µH（55.6/16.4 = 3.39 mΩ，与 3.4 mΩ 标注一致）。中文译文 `NIIDXI3C` p.10 的 Fig. 13 标注同为 55.6 mΩ / 3.4 mΩ / 5.81 µH。
- **工况**：p.11 与 Table V（p.10）：PSM1735 阻抗分析仪，副边开路、两侧原边短路，结果折算到原边，含电路杂散参数；L1/L2 为 2 匝、每气隙 0.5 mm、EILP-64（正文写 EELP-64 + I-64）N87 磁芯、4 oz（140 µm）PCB 铜；开关频率 100 kHz，电感电流纹波 200 kHz；同页还给出 T1/T2 每只 10.3 mΩ、52.7 nH（该句未明确标频率，未入表）。
- **可验证**：带 0.5 mm 气隙的平面电感 200 kHz AC 电阻实测值及 fringing 放大倍数（16.4×），适合检验含气隙边缘磁通的平面绕组模型。
- **限制**：对象是集成 boost 电感 L1/L2，不是变压器主绕组；包含气隙边缘磁通与测试杂散；单原型。

#### 5) `shen2026_litz_dowell_deviation_6pct`（沈焜等，电源学报 2026）
- **数值**：p.9 正文（p.10 结论重复）：基于 **Dowell 模型**的互阻参数（Rp、Rs、Rm）计算结果与仿真结果最大相对误差 **6%**；高频段基于 **Bessel 函数法**最大相对误差 **30%**（vs 二维有限元阻抗矩阵，Fig. 9）。
- **工况**：p.8 Table 1 与正文：CLLC 高频变压器，2×EE41 并联 DMR96A，Lm 89.8 µH，中柱分布气隙 0.03 mm×5，18:15 匝，原/副边各 2 层并联、SPSP，利兹线原边 0.05 mm×165（h = 1.00 mm）、副边 0.05 mm×250（h = 1.24 mm），谐振频率 200 kHz，工作温度 86 °C；ANSYS Maxwell 扫频 100 kHz–1 MHz。p.9–10：所提互阻模型对短路法实测 ESR（Wayne Kerr 6500B，±0.05%）最大相对误差约 15%。
- **可验证**：Dowell 一维模型在“多股利兹线紧密排列 + 分布气隙”变压器上的 ESR 误差量级（6%），以及 Bessel 法在紧耦合高频段的 30% 偏差。
- **限制**：**利兹线，不是 PCB 平面箔绕组**；6% 是 100 kHz–1 MHz 扫频下 Rp/Rs/Rm 对 2D FEM 的最大误差（非单点实测）。论文明确指出 Dowell 近似箔导体、更适用于紧密封装圆线；不可直接当作 PCB 平面绕组误差上界。

#### 6) `ranjram2019_via_array_1x5_isolation_fr_1p38`（Ranjram 等，IEEE COMPEL 2019）
- **数值**：p.2：孤立 1×5 过孔阵列，2D ANSYS Maxwell，**FR = Rac/Rdc = 1.38 @ 1 MHz**；等价于 5 个孔在 1 MHz 的电阻等于 3.6 个孔在 DC 的电阻（Ne = N/FR = 3.6，相当于“损失”1.4 个孔）。
- **工况**：Fig. 1 图注：a = 10 mil（外半径）、s = 10 mil（孔边到边间距）、各孔并联、总正弦电流 1 A peak @ 1 MHz。p.2：FR ≡ Rac/Rdc；研究区间为镀层厚度小于集肤深度（典型 1 mil / 25.4 µm 在 25 °C 铜中对应 3.5 MHz 单集肤深度），单孔 FR 接近 1，阵列因邻近效应使电流向阵列外缘集中。该例未单列板厚/孔高。
- **可验证**：过孔阵列交流电阻因子与均流不均（边缘孔电流大），可用于检验过孔群 AC/耦合模型。
- **限制**：2D 仿真、孤立阵列、单一几何；非实测；孔高与镀层厚度在该例中未单独给出。

#### 7) `ranjram2019_via_termination_pair_edge_fr_2p1`（Ranjram 等，IEEE COMPEL 2019）
- **数值**：p.5 正文 + Fig. 6：端接对 1×5 过孔阵列，**edge 构型 FR = 2.1**（入表值）；**broadside 构型 FR = 1.61**。
- **工况**：Fig. 6 图注：两阵列 a = s = 10 mil，端接间距 dt = 0.8 mm，每个端接的孔并联、载 1 A 正弦电流 @ 1 MHz，Termination 2 电流反向；2D ANSYS Maxwell。Edge 构型 = 两排过孔沿绕组宽度方向排列、沿短边相对；broadside = 沿长边相对。
- **可验证**：平面变压器端接过孔阵列 AC 电阻对构型的敏感性（edge 2.1 vs broadside 1.61，约 +30%），适合验证端接区 Rac/FR 模型。
- **限制**：2D 仿真、固定几何（a=s=10 mil，dt=0.8 mm，1 MHz）；非实测；excursion trace 与 3D 边缘效应不在本基准内。

#### 8) `shen2020_optimal_via_diameter_unfilled_0p25mm`（Shen 等，IEEE TPEL 2020）
- **数值**：p.6：未填充（空气）时，使过孔阵列热阻最小的**最优孔径约 0.25 mm**（入表值）；若选 0.8 mm，热阻增加 44%。SnAgCu 焊料填充（kfiller = 57.3 W/mK）时最优孔径约 0.8 mm；若选 0.2 mm，热阻增加 23%。同页：相等阵列面积下 Pattern II（错排）热阻约为 Pattern I（方阵）的 √3/2 = 86.6%。
- **工况**：p.4 明确分析中使用孔间距 s = 0.2 mm；Fig. 4(b)(c) 给出 PCB 厚度 t = 0.4 mm 与 1.6 mm、填充导热系数 0.026 / 0.35 / 20 / 57.3 W/(m·K) 下的归一化热阻–孔径曲线；p.6 Eq. (7) 对 Pattern I/II 给出同一最优孔径公式。p.1 与 p.13：模型经 ANSYS Icepak CFD 与实验验证；**最优孔径本身来自解析模型**（Eq. 7 / Fig. 4），不是直接测量的最优点。
- **可验证**：过孔阵列热阻最优孔径与填充材料（空气 vs 焊料）的权衡趋势，可检验解析/半解析过孔热模型。
- **限制**：解析模型结果（“about 0.25 mm”）；假设垂直传热、大散热器；最优值依赖填充材料导热系数与孔间距；**不是电气 Rac/均流最优**。

#### 9) `fineline2021_single_via_thermal_resistance_193k_per_w`（Fineline 技术指南，2021-11）
- **数值**：p.5 算例：板厚 1.6 mm、孔径 250 µm、孔壁镀铜 25 µm、λCu = 384 W/mK、有效面积 A = π(d+b)b = 0.021588 mm² → **单热过孔热阻 193 K/W**。整理者复算：R = l/(λA) = 0.0016/(384 × 0.021588e-6) = 0.1930 K/W。同页：孔内空气柱热阻 1,244,712 K/W，并联后可忽略。
- **工况**：一维纯铜套导热计算；p.7 在计入 FR-4 后提到阵列每孔热阻下降约 2–3 K/W（后续示例）。
- **可验证**：过孔热阻基本公式/单元测试级 sanity check（输入量全部显式给出）。
- **限制**：一维理想铜套，不含焊盘/铜平面扩散热阻、界面材料、对流与辐射；PCB 厂商技术指南（未经同行评审、非实测）；**仅作解析校核**，不能替代板级热仿真或实验。

#### 10) `dixon2006_3f35_core_loss_45mw_cm3_500khz_40mt`（TI Topic 4，Dixon，2006）
- **数值**：p.19（印刷页 4-17）：ER25 磁芯、单匝副边、2.5 V 输出、ΔB = 80 mT（40 mT peak AC）正激变换器，从 3F35 磁芯损耗曲线反查得 **45 mW/cm³**（45 kW/m³ = 45,000 W/m³），总磁芯损耗 90 mW（隐含磁芯体积约 2 cm³）。
- **工况**：同页开头：ER25 Ae = 70×10⁻⁶ m²；500 kHz（周期 2 µs）；48 V 通信输入、2.5 V 输出、6:1 匝比；同页末尾明确“上述结论适用于 ER25 磁芯在 500 kHz 运行”。温度未给出。
- **可验证**：3F35 在 500 kHz / 40 mT 峰值的体积损耗密度点数级复核（含 W/m³ 单位换算）。
- **限制**：TI 研讨会设计示例（2006），数值是读损耗曲线得到，不是受控测量；温度、详细波形（除单极性 80 mT 摆幅外）未给出；单点数据不能拟合 Steinmetz 参数；非设计规则。

## 3. 未入表候选（已回原页核对，但因 10 条上限 / 证据层级 / 主题重叠未入 JSONL）

以下均已打开原始 PDF 页核对；如后续需要扩充，可按同样字段格式加入 v015 并保留本文件为基准点汇总。

| # | 来源（Zotero key / 页） | 已核对内容 | 未入表原因 |
|---|---|---|---|
| A1 | `HKFCH93L` / `MQ92ENHA` p.4 Table 1、p.7 §3.2.1（TI AN-2020，SNVA419C） | 典型 12 mil 过孔（孔长 0.165 cm = 65 mil，0.5 oz 镀铜 0.00175 cm，钻孔半径 6 mil，λCu = 4 W/(cm·°C)）单孔 θVIA = **261 °C/W**；p.7：4×4（16 孔）阵列 261/16 ≈ **16.3 °C/W**；镀满 8 mil 孔 128 °C/W（16 孔 → 8 °C/W）；12 mil 孔改 1 oz 镀铜 140 °C/W（4×4 → 8.75 °C/W）；40 孔 12 mil 阵列 6.525 °C/W | 工程应用笔记解析计算，非实测/仿真；与条目 9 同属过孔热阻计算，受 10 条上限限制；可在扩充时作为不同几何的交叉核验 |
| A2 | `7MENCLHT` / `9WUZLAZM` p.4–5 Table 1、Table 2（Brooks & Adam，Signal Integrity Journal 2019） | 0.26 mm 直径、0.03 mm 镀铜过孔，1.6 mm FR4，6 in 走线（27 mil / 200 mil 宽，0.5 oz + 1 oz 铜，板距胶合板 2.5 in）。**实测**（Table 2）：27 mil、6.65 A → 走线 114 °C、过孔 **109 °C**；27 mil、4.75 A → 66 / 64.5 °C；200 mil、4.75 A → 30.5 / 31.5 °C；200 mil、8.55 A → 40.5 / 44.5 °C。TRM 仿真（Table 1）：108.2 / 114.2 °C 等 | 行业杂志文章（非同行评审），环境温度未报告，板级“走线主导过孔温度”案例而非平面变压器；与条目 8/9 主题重叠，受 10 条上限限制 |
| A3 | `BQ8SJ58K` / `VD3G3ZSS` p.8 Table II | 原边折算短路电阻**实测**：10:1/2、6 层：理想 0.56 Ω，d=20 mil 0.91 Ω（+63%），d=100 mil 1 Ω（+79%），EIC 0.72 Ω（+29%）；10:1/2、12 层：0.29 / 0.73（+152%）/ 0.43（+48%）；20:1、12 层：1.13 / 1.83 Ω（+62%） | 论文未在正文/图注给出该实验的测量频率；作者注明测量值包含短路线电阻；受 10 条上限限制（同文 p.2、p.5 两条仿真 FR 已入表） |
| A4 | `E96KZE7D` / `VYJN8QVP` p.5 Table 1 | 论文转引厂商数据：N87 与 N92/N97/N49 在 25 kHz/200 mT、100 kHz/200 mT、300 kHz/100 mT、500 kHz/50 mT、1 MHz/50 mT、100 °C 下的 Pv（kW/m³）：N87 = 57 / 375 / 390 / 215 / –；N92 = 70 / 410 / 410 / 230 / –；N97 = 45 / 300 / 340 / 205 / –；N49 = – / – / 330 / 80 / 475 | 二手厂商数据（论文 Table 1 引用 TDK 数据手册 [29–32]），非论文原始测量；与 v013 厂商 Steinmetz 数据集主题重叠，受 10 条上限限制 |
| A5 | `USLPJT7I` / `ETNIJGI4` p.7–9 Table IV、Table V | 8 匝 1:1 平面变压器（DMR95 ECW16.8，两块 4 层板，铜厚 0.08 mm，层宽 2.56 mm）：2-D FEM 44.7 mΩ @100 kHz → 47.1 @500 kHz → 52.3 @1 MHz；3-D FEM 44.8 → 49.8 → 54.3 mΩ；改进 8 段模型 44.7 → 47.0 → 52.3 mΩ（对 2-D FEM 误差 <0.22%） | **仿真数值清楚**，但 p.9 Table IV 标题写 “Impedance Analyser Rac Measurement Results” 而 p.8 正文说明 Table IV 是计算结果；实测 Rac 仅以曲线（Fig. 22）给出、无数字表，避免把仿真误标为实测；受 10 条上限限制，建议后续仅以 Table V 的 2D/3D FEM 值入表 |
| A6 | OA `W4396593717`（`10.1109/apec48139.2024.10509410`）p.3–6 已存片段 | 4 kW、400 V/10 A、1:1、200–800 kHz（标称 500 kHz）；E64/10/50 磁芯、2 oz 铜（70 µm）、每匝 16 mm 宽；反称交错样机**仿真**磁芯损耗 **19.6 W**、绕组损耗 **3.5 W**（磁芯用 3D 涡流仿真，绕组用 2D 涡流细网格仿真；p.4 片段提及 500 kHz、400 V RMS 磁密与 10 A RMS 电流密度） | OA PDF 已删除，仅能依据已存片段；是变换器工况下的部件级总损耗，已存片段未给出 B(t) 波形数值与磁芯体积，不能直接代入 Pv(B,f,T) 模型；受 10 条上限限制 |
| A7 | OA `W4413824501`（`10.3390/act14090424`）p.12、p.15 已存片段 | PCB 电机定子多过孔 3D FEM：单孔 0.60 mm 时相电阻 0.1008 Ω、峰值电流密度 425 A/mm²（相对 0.30 mm 基线降 4.63% / 22.73%）；GM-via 两孔 0.30 mm @第 1 位置相电阻 0.0878 Ω、212 A/mm²；工况含 3650 rpm、0.3 Nm、12.57 A rms 线电流，25 µm 镀铜 | 研究对象是 **PCB 电机定子**（相电阻含整体绕组），非平面变压器；OA PDF 已删除，仅凭片段无法补全频率/磁密等条件；受 10 条上限与主题相关性限制 |

## 4. 候选但未入表（上下文或数值不确定）

| # | 来源（Zotero key / 页 或 OA） | 片段/原页情况 | 不确定点 / 未入表原因 |
|---|---|---|---|
| B1 | `AI6RJRY4` / `4T8EVBZM` p.6 Fig. 3（MagNet Challenge，DOI `10.1109/ojpel.2024.3469916`） | 原页与渲染 Fig. 3 核对：N87，25 °C，200 kHz，零直流偏置，梯形波激励，体积磁芯损耗 **113.64 kW/m³**；MagNet 数据覆盖 50–500 kHz、10–300 mT | 正文/图注未给出该样本的磁通密度幅值（Fig. 3 曲线只可目测约 −40 至 +47 mT），缺少 B 无法作为 Pv(B,f,T) 验证点；需数字化 Fig. 3 的 B(t) 后再用 |
| B2 | `5VPUE5IT` / `3GR7B2JY` p.8、p.10（DOI `10.1109/TPEL.2026.3653171`） | 原页文字：无气隙磁芯窗口内绕组，1D 模型在 >10 kHz 相对 2D FEM 误差 >20%（Fig. 11）；dy=4.2 mm 时所提 2D 模型与实测高频误差约 20%（Fig. 17a） | 均为近似百分比并绑定图线，无单一明确数值/频点对应；仅适合作为趋势参考，不能作精确基准点 |
| B3 | `T3885UJS` / `7TXFK62Z` p.6（DOI `10.1109/ECCE-Asia49820.2021.9479302`） | 8 层 4:1 全交错平面变压器（原边 4 层串联、副边 4 层并联），Dowell 方程算得的 Rac 与 FEA（500 kHz–100 MHz）对比 “excellent agreement”（Fig. 13） | 无明确误差数值；Fig. 13 曲线未数字化 → 仅定性候选 |
| B4 | `68XNU4EX` / `C67SBK6R` p.11 | 同页：“52.7-nH leakage inductance and 10.3-mΩ ac resistance referred to the primary sides of each transformer can be derived.” | 该句未明确标出测量频率（转换器开关频率 100 kHz，Fig. 13(a) 标注点）；若需入表，需先核对 Fig. 13(a) 标注频率或原文表 VI/VII 条件 |
| B5 | `A3VCNXTS` / `33QPDV43` p.6–7（DOI `10.1541/ieejjia.20250734`） | 原页：并联箔式绕组变压器，Keysight E4990A 阻抗分析仪，副边测量、原边短路；计算与实测 AC 电阻接近，>70 kHz 误差增大（Fig. 13）；Table 1/2 为图片 | 正文无具体 Rac/误差数值，Fig. 13 与 Table 1/2 未数字化；未入表 |
| B6 | `L748KA9Q` / `LHRGSIHV` p.9、Table IV（DOI `10.1109/TPEL.2026.3750899`） | 原页：8 层 PCB 平面变压器（DMR96A，原边 12 匝/副边 2 匝，Lm 137 µH，总气隙 0.12 mm），Agilent 4294A 测 1 kHz–1 MHz；文字称 100 kHz 时实测与 3D FEM 一致，高频差归因于 ~1 MHz 谐振（Fig. 14）；磁芯损耗用辅助磁芯样品测量 | 实测/仿真 AC 电阻数值只在 Fig. 14 曲线中，正文未给出数字 → 需数字化后才能入表 |
| B7 | OA `W4396593717` p.7 已存片段 | `Cs - Secondary Winding Capacitance (118 pF) Rac - Total AC Winding Resistance (117 mΩ)` | OA PDF 已删除；片段未说明 117 mΩ 的频率、测试或仿真属性及对应样机状态（同文 p.5 仿真绕组损耗 3.5 W、磁芯 19.6 W；p.7 又提到端接效应影响实验）→ 仅作候选，不能确认后入表 |
| B8 | OA `W2556299800`（`10.2991/aest-16.2016.125`）p.3 已存片段 | “current density in common arrangement can achieve 6×107A/mm2 while less than 4×107A/mm2…” | 上标格式丢失（疑为 ×10^7 或其他量纲写法；6×10⁷ A/mm² 物理上明显异常），不可当数值引用；`literature_oa_cases_v013.md` 已作同样警示 |
| B9 | OA `W4206739476`（`10.1109/ojpel.2021.3137016`）p.8 已存片段 | Omicron Bode 100 测漏感/励磁电感（200 kHz，Table 2），AC 电阻只有定性比较（插入分段磁分路的拓扑 Rac 更高） | 已存片段无具体 AC 电阻数值表 → 不入表 |
| B10 | `2YBTUQ8B` / `NVFHRLFR` p.11（APEC 2022 演示） | `Leakage inductance 12.15 μH` | 主题为漏感（非本次四类目标）；且为行业演示、片段上下文不足 → 未纳入 |
| B11 | `A4HMX9MM` / `EW4UJT3Q` p.4（DOI `10.13334/j.0258-8013.pcsee.250539`） | “在300kHz 频率时，SPPS 排布的交流电阻系数相比PSSP 的差异并不大。过孔会导致较大的…” | 句子被截断且无具体数值 → 不入表 |

> 说明：部分 v013 `via` 片段来自与平面变压器无关的电源/PCB 通用指南（如 `4K7637AS`、`VFICPH3Q`、`J69KDTKX` 等），未逐条深入核对，故不列入上表；`9XATYKQF` 的 6%/30% 虽为利兹线对象，因主题明确为 “Dowell 偏差” 且原页上下文完整，仍以明确 scope_limits 入表（条目 5）。

## 5. 校验、警告与测试

1. **数据集校验（临时输出，未覆盖正式 artifact）**：
   - 命令：`python -B scripts/validate_datasets.py --output <TEMP>/datasets_validation_post_v014.json`
   - 结果：**VERIFIED (exit 0)**；`datasets/` 14 个文件 / 717 条记录（原 13 / 707 + 本文件 10）/ **0 failures** / 79 warnings（与整理前 79 条相同）。
   - 本文件自身的 6 条 WARN 均为 `duplicate_doi`（计数为含本文件后的全库次数）：`10.3390/electronics15102032`（7 次）、`10.1109/jestpe.2022.3215623`（7 次）、`10.1109/tie.2012.2186777`（11 次）、`10.13234/j.issn.2095-2805.2026.1.10`（6 次）、`10.1109/compel.2019.8769642`（13 次）、`10.1109/tpel.2019.2915029`（6 次）。审阅结论：这些 DOI 在 v013 的 OpenAlex 元数据 / Zotero 片段 / OA 摘录中已多次出现（全库 65 个重复 DOI 分组、79 条 warning 与整理前一致，本文件未新增警告类别或数量）；本文件每条对应不同数值/页码/工况（例如 Xie 2026 的 p.18 实测值与 p.15 偏差值、BQ8SJ58K 的 p.2 与 p.5 两个仿真几何），**不是重复记录**。其余 warning 为 v013 既有的 13 条 external 数据 POSIX 路径与 1 条 `.h` 非 JSON 文件；无 FAIL。
2. **测试**：`python -B -m unittest tests.test_curated_benchmark_points -v`
   - 覆盖：strict JSON / 字段类型 / `value` 与 `value_si` 严格为正且有限 / 单位白名单与换算一致性（mohm、%、1、mm、K/W、mW/cm³）/ `source_kind` 白名单 / DOI 或 `<ZOTERO_DATA>/storage/...` 占位符 `source_url` / `zotero_key`、`attachment_key`、`pdf_sha256`、`pdf_filename`、`page` / ISO-8601 `retrieved_at` / `verification_status` 与 `status` / quote 非空、单行、≤300 字符且含数字 / 无绝对路径与 `file://` / 每条经 `validate_record` 无 failure 且无 warning / 文件临时副本经 `validate_root` 为 VERIFIED / 每个 `case_id` 在本文件出现 / 坏合成行会被拒绝（仅内存构造，不写数据集）。
   - **文件为空时**：`setUpClass` 以显式 UNVERIFIED 消息 `SkipTest`，不生成任何替代/合成基准行；独立 helper 测试不依赖实际行（已用空文件临时副本实际验证：内容类测试整体跳过、0 failures、0 errors）。
   - 结果：**Ran 9 tests — OK（9/9 通过）**。
3. **未做/边界**：未运行 PM-DOS 任何模型去复现这些基准；未修改 `artifacts/validation/datasets_validation_v013.json`、`artifacts/test_log.txt`、`artifacts/DELIVERY_MANIFEST.json` 或任何 v013 文件；未做 git commit/push。

## 6. 可复现检索方式

以下命令只读；`<ZOTERO_DATA>` 指本机 Zotero 数据目录（只读挂载，不写入仓库）。

```powershell
# 1) 列出 v013 候选片段（示例：AC resistance / Dowell / 过孔 / 磁芯损耗）
python -X utf8 -c "import json; rows=[json.loads(l) for l in open('datasets/literature/zotero_numeric_extracts_v013.jsonl',encoding='utf-8') if l.strip()]; [print(r['keyword'], r['zotero_key'], r['attachment_key'], 'p.'+str(r['page']), '|', r['snippet']) for r in rows if r['keyword'] in ('AC resistance','Dowell','via','过孔','core loss','Steinmetz','磁芯损耗')]"

# 2) 在 v014 JSONL 中按 case_id 查看已整理条目（含 quote / conditions / scope_limits）
python -X utf8 -c "import json; [print(json.dumps(json.loads(l), ensure_ascii=False, indent=1)) for l in open('datasets/literature/curated_benchmark_points_v014.jsonl',encoding='utf-8') if 'xie2026_planar_rac' in l]"

# 3) 只读回查原 PDF 页（page 为 1-based；先核对 sha256 前 16 位 = 记录中的 pdf_sha256）
python -X utf8 -c "import fitz,hashlib,sys; ak,fn,pg='7JH5HAWG','Xie_2026_Electronics_Optimal-Interconnections-Planar-Transformer-Windings.pdf',18; p=sys.argv[1]+'/storage/'+ak+'/'+fn; print(hashlib.sha256(open(p,'rb').read()).hexdigest()[:16]); print(fitz.open(p)[pg-1].get_text('text'))" "<ZOTERO_DATA>"
```

- 映射来源：`zotero_numeric_manifest_v013.json` 的 `scanned_pdfs[]`（按 `zotero_key + attachment_key` 定位 `pdf_filename`、`pdf_sha256`、`pages`）。
- OA 片段：直接过滤 `datasets/literature/oa_case_extracts_v013.jsonl` 的 `doi` / `keyword` / `snippet`；`pdf_deleted = true`，不可再打开 PDF。
- 重新校验：

```powershell
python -B -m unittest tests.test_curated_benchmark_points -v
python -B scripts/validate_datasets.py --output <TEMP>/datasets_validation_post_v014.json
```

## 7. 局限与使用边界

1. **样本偏差**：10 条是在 496 + 40 条未整理片段中按主题与可核对性人工挑选，不是系统综述；未覆盖全部平面变压器文献，也不代表领域基准分布。
2. **证据层级混合**：10 条中 3 条实测（条目 1、2、4）、4 条仿真（3、5、6、7）、1 条解析模型（8）、1 条厂商技术指南计算（9）、1 条行业研讨会演示（10）。`source_kind` 已逐条区分；工程演示/厂商指南不等同于同行评审实测。
3. **工况不完整处**：多条未报告温度（条目 1、3、4、10 等）或未报告磁密波形（条目 10 仅 40 mT 峰值 AC/80 mT 摆幅）；已在 `conditions` / `notes` / `scope_limits` 写明，不可外推为通用设计规则或验收阈值。
4. **对象差异**：条目 5 是利兹线而非 PCB 平面箔；条目 4 是带气隙集成电感而非变压器主绕组；条目 10 是正激变压器单点读曲线。引用时必须连同 `scope_limits`。
5. **OA 路径未入结构化表**：OA PDF 已删除，仅复核了已存片段；`W4396593717` 的 19.6 W / 3.5 W 仿真损耗与 `W4413824501` 的电机定子相电阻值记录在第 3 节 A6/A7，若主会话认可其证据层级可后续补入；未凭记忆补全任何 OA 全文。
6. **未复现**：本文件的 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` 只覆盖“文献数值与来源页一致”，不覆盖“PM-DOS 模型与基准一致”。后续模型对照（例如用 `analytical/conductor.py` 的 Dowell/AC 电阻、`analytical/core_loss.py` 的 Steinmetz、过孔热阻计算）应另建校验记录并区分 PASS/FAIL；硬件仍为 `NOT_RELEASED`。
