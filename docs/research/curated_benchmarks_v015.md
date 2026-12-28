# 文献验证基准点人工整理（v0.1.5 / curated benchmarks v015）

- **整理 / 核对时间（UTC）**：2026-12-28，`retrieved_at = 2026-12-28T12:30:37Z`
- **结构化数据**：`datasets/literature/curated_benchmark_points_v015.jsonl`（**10 行**，37,308 字节，SHA-256 `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c`）
- **测试**：`tests/test_curated_benchmark_points_v015.py`（只读校验 schema / 正数 / 单位白名单与换算 / 来源哈希 / provenance / quote / 与本文档交叉引用 / 不与 v014 `case_id` 重复；空文件显式 skip 并标 UNVERIFIED）
- **上一版（未改动）**：`datasets/literature/curated_benchmark_points_v014.jsonl`（10 行，SHA-256 `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5`）、`docs/research/curated_benchmarks_v014.md`
- **上游未整理片段**（只读引用，不改写）：
  - `datasets/literature/zotero_numeric_extracts_v013.jsonl`（496 条，`UNVERIFIED_SNIPPET_NOT_CURATED`）
  - 只读映射：`datasets/literature/zotero_numeric_manifest_v013.json`（`scanned_pdfs[]` 给出 `zotero_key / attachment_key / pdf_filename / pdf_sha256(16 位前缀) / pages`）
- **条目状态**：10 条全部为 `verification_status = "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET"`、`status = "CURATED_NOT_REPRODUCED"`。这表示**数值、单位、工况已回到原始 Zotero PDF 指定页（1-based PDF 物理页）人工核对、引文可回查**，**不表示** PM-DOS 任何模型已复现这些基准，也不构成设计规则或硬件放行（硬件仍为 `NOT_RELEASED`）。

## 1. 方法与口径

1. **候选来源**：以 v013 的 496 条 Zotero 片段为索引（按 `AC resistance`、`winding loss`、`leakage inductance`、`Dowell`、`planar transformer`、`via` / `过孔`、`core loss` 等关键词分组），结合本地 114 篇 Zotero PDF 的定向检索，优先挑选**平板/平面变压器实测或仿真**且带明确数值表/正文数值的候选；v014 已用的 8 篇文献不再重复选新条目，v014 文档第 3/4 节列出的部分候选在本次复核后仍未入表（见 §3）。
2. **入表门槛**：数值、单位、关键工况（频率 / 几何 / 铜厚 / 材料 / 电流或功率 / 环境温度等）与证据类型（实测 / 仿真 / 解析计算 / 工程指南）均可从原页确认；quote 为指定页文本层经空白归一化后的**连续原文子串**（≤300 字符，实际 38–232 字符）。对仅以曲线给出、表格为图片、或条件缺失无法确认的候选不入结构化表。
3. **quote 归一化**：仅将 PDF 文本层中的连续空白（空格/换行/制表）折叠为单个空格并去首尾空白；不修正原文拼写、连字或符号。保留 PDF 原文中的 `µ`、`Ω/Ω`、`°C`、`◦C`（U+25E6，出现在 Górecki 2026 p.8）及 TI Table 1 因双栏文本层提取造成的列交错顺序；每条 quote 均在生成时用同一归一化函数回查指定页确认是连续子串。
4. **单位口径**：`value` / `unit` 保留原文报告单位（`uH` 为 PDF `µH` 的 ASCII 写法，`mohm` 为 `mΩ` 的 ASCII 写法，`degC` 为 `°C`）；`value_si` / `unit_si` 为换算值（1 mΩ = 1e-3 Ω；1 µH = 1e-6 H；1 nH = 1e-9 H；W、K、K/W、°C 换算因子为 1）。温度**差值/温升**用 `K`（与 °C 差值数值相等，`notes` 说明原文写法）；绝对温度用 `degC` / `unit_si = degC`（按 `datasets/SCHEMA.md` §4 显式标 °C）。整理者计算的比值、差值、百分比只在 `conditions`（键名以 `curator_` 开头）和 `notes` 中给出，并标明为整理者计算。
5. **只读合规**：Zotero 库与 PDF 均未修改；PDF 仅用 PyMuPDF 只读打开核对，未复制进仓库；每条 `pdf_sha256`（16 位前缀）均由实际文件 SHA-256 核对（10/10 一致，亦与 manifest 一致）；10/10 条 quote 在指定页归一化文本中回查为连续子串，且 quote 含报告数值与数字。无全文/整表/整段复制。
6. **provenance 字段**：每条记录保留与 v014 相同的顶层字段（`zotero_key`、`attachment_key`、`pdf_filename`、`pdf_sha256`、`page`、`source_url`、`doi`、`quote`、`notes`、`scope_limits`、`verification_status`、`status` 等），并新增 `provenance` 对象（`source_type = "ZOTERO_PDF_PAGE"`、同一组定位字段、`quote_normalization`、`full_text_copied = false`、`pdf_modified = false`），测试校验其与顶层字段一致。

## 2. 入表条目清单（10 条，均为新文献，不与 v014 重复）

| # | case_id | 主题 | 数值（原文 → SI） | 关键工况 | 来源（DOI / Zotero key / PDF 页·表） | 证据类型 | 可验证什么 |
|---:|---|---|---|---|---|---|---|
| 1 | `souza2026_planar_rac_measured_ptb_160khz` | 平面绕组 AC 电阻（实测） | 1.42 Ω → 1.42 Ω（原边 PT-B；Rdc 0.48 Ω，比值 2.958） | 160 kHz；4 层 PCB；EI38 铁氧体 R；18:6 匝；气隙 0.178 mm；PT-B 外层铜厚约 90 µm（规格 35 µm） | `10.18618/rep.e202623`；`W9A845LJ` / `MXHU3GPB` p.7（Table 5） | PAPER_EXPERIMENT | 160 kHz 平面变压器原边 AC 电阻及层排列（PSSP vs PPSS/非交错）差异 |
| 2 | `souza2026_planar_leakage_measured_ptb_160khz` | 漏感（实测） | 1.98 µH → 1.98e-6 H（PT-B；对比 PT-A 6.3、PT-B* 4.34、ETD39 9.46 µH） | 160 kHz；同 #1 的 EI38、18:6、4 层、气隙 0.178 mm、铜厚 | 同上 p.7（Table 5） | PAPER_EXPERIMENT | 平面变压器漏感随绕组对齐/交错的变化（对齐交错最低） |
| 3 | `wang2025_3di_leakage_simulated_dom_550khz` | 漏感（3D 仿真） | 61.9 nH → 6.19e-8 H（DOM；对比 SOM 30.9 nH） | 550 kHz；3Di LLC-DCX 8:1，40–48 V→5–6 V，500 W；四单元 1:1:1 矩阵；三块 4 层板；6 oz 铜；DMR53 E-I 磁芯，无附加气隙 | `10.1109/tpel.2025.3574041`；`6FV8NXT2` / `LJQP659M` p.6（Table II） | PAPER_SIMULATION | 550 kHz 3Di 矩阵平面变压器漏感仿真基准与工作模式差异 |
| 4 | `wang2025_3di_secondary_rac_simulated_dom_550khz` | 平面绕组 AC 电阻（3D 仿真） | 4.2 mΩ → 0.0042 Ω（DOM 副边；原边 2.9 mΩ；SOM 副边 2.5 mΩ） | 550 kHz；同 #3 的三块 4 层板、6 oz 铜、DMR53、无附加气隙 | 同上 p.6（Table II） | PAPER_SIMULATION | 550 kHz 3Di 矩阵平面变压器原/副边 AC 电阻仿真基准 |
| 5 | `li2026_planar_rac_3dfem_1mhz` | 平面绕组 AC 电阻（3D FEM） | 54.3 mΩ → 0.0543 Ω（1 MHz 3-D FEM；2-D FEM 52.3 mΩ） | 100 kHz–1 MHz；8 匝平面变压器（两块 4 层板串联，原/副边各 4 层串联，1:1）；DMR95 ECW16.8；线宽 2.56 mm；铜厚 0.08 mm；磁芯窗口 3.32×4.21 mm | `10.24295/cpsstpea.2026.00017`；`USLPJT7I` / `ETNIJGI4` p.9（Table V） | PAPER_SIMULATION | 1 MHz 平面变压器 AC 电阻 2-D/3-D FEM 基准与 100 kHz–1 MHz 扫频曲线 |
| 6 | `sanusi2025_vertical_duplex_total_loss_measured_full_load` | 损耗（实测，变换器级总损耗） | 59.8 W → 59.8 W（模型预测 57.6 W；整理者算 −2.2 W / −3.68%） | 满载：48.25 V→0.954 V / 488 A（465.6 W），540 kHz；48:1 DCX，nt=Nphs=24；18 层板 3 oz/ft² 铜；DMR50；气隙 0.07 mm；2×8 CFM 风扇 | `10.1109/tpel.2025.3569233`；`HF3T9TDU` / `AT56NWL6` p.12（Fig. 30 正文） | PAPER_EXPERIMENT | 全载总损耗实测与模型对照（含磁芯、绕组、开关导通损耗） |
| 7 | `gorecki2026_thermal_model_deviation_dc_1p5k` | 平面变压器热模型偏差（实测 vs 计算） | 1.5 K（原文 1.5 °C 差值） | 直流励磁（仅原边发热）；原边 100–120 °C；环境 21 °C（p.7）/ Ta 20 °C（p.8）；6 只平面变压器；ELP22/6/16 磁芯（N49/N87/N92/N97）；35 µm 铜；4 块 1.6 mm PCB | `10.3390/electronics15071394`；`E96KZE7D` / `VYJN8QVP` p.8（Fig. 3 正文；Table 4 见 p.7） | PAPER_EXPERIMENT | 紧凑热模型在 6 只平面变压器上 DC 工况的实测-计算最大偏差 |
| 8 | `ferroxcube2001_forward_pcb_temp_rise_500khz_32k` | 平面变压器温升（实测，热电偶） | 32 K（原文 32 °C 温升） | 500 kHz；24 V→5 V 正激设计例；E-E14/3F3；10 层 70 µm Cu PCB（约 2.6 mm）；原边 1079 mA、副边 2441 mA（同直流试验 RMS 值）；环境 40 °C，允许温升 50 °C | 无 DOI；`RCM34G65` / `8VFEEEFY` p.12（印刷页 11） | ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT | 500 kHz 交流电流下 PCB 温升（对比直流 20 K；加磁芯后 PCB 49 K、磁芯热点 53 K） |
| 9 | `pi2025_der1054q_secondary_winding_temp_800v_112c` | 平面变压器温升（厂商实测，绝对温度） | 112 °C（200/800/900 VDC 列：109/112/112 °C；整理者算 800 V 时高于 60 °C 环境 52 K） | 60 °C 环境；800 VDC 输入；12 V/10 A（120 W）；58 kHz；反激；20:1；ER41/3C95；2 层 FR4 1 mm、2.5 oz 铜 Flex PCB；100% 负载 ≥1 h | 无 DOI；`3BIDQ524` / `ZMSIBERH` p.45（Table 9）；规格见 p.24 Table 5/6、p.19 | MANUFACTURER_DESIGN_REPORT_MEASUREMENT | 800 V 汽车平面变压器副边 PCB 绕组在 60 °C 环境下的实测温度量级 |
| 10 | `ti2013_an2020_single_via_thermal_resistance_261k_per_w` | 过孔热阻（工程解析计算） | 261 K/W（原文 261 °C/W；整理者复算 261.16 K/W） | 12 mil 孔（钻半径 6 mil = 0.01524 cm）；孔长 0.165 cm（65 mil）；0.5 oz 镀铜 0.00175 cm；λCu = 4 W/(cm·°C) | 无 DOI；`HKFCH93L` / `MQ92ENHA` p.4（Table 1 / Eq. 3，p.7 阵列例） | ENGINEERING_TECHNICAL_GUIDE_CALCULATION | 单过孔一维铜筒热阻公式与几何/材料输入的直接复算 |

### 2.1 逐条说明（工况 / 证据 / 限制）

#### 1) `souza2026_planar_rac_measured_ptb_160khz`（Souza 等，Eletrônica de Potência 2026）
- **数值**：p.7 Table 5 表头列为 PT-A / PT-B / PT-B* / ETD39。`Rpca - at 160 kHz [Ohm]` 行 = 1.58 / **1.42** / 1.72 / 3.30 Ω（入表值 1.42 Ω，PT-B）。同表 `Rpdc` = 0.95 / 0.48 / 0.98 / 58.0 Ω，`Rsdc` = 172 / 170 / 104 / 20 Ω，`Rsca` = 191 / 260 / 447 / 250 Ω，`Llk` = 6.3 / 1.98 / 4.34 / 9.46 µH。整理者算得 PT-B 原边 Rac/Rdc = 1.42/0.48 = 2.958。
- **工况**：p.7 正文：三只平面样机与一只传统 ETD39 用 Agilent 4294 阻抗分析仪测量；PT-B 为 P-S-S-P 交错且垂直对齐（p.7）。p.5 Table 3：EI38 磁芯、Magnetics Ferrite R、Ae 192 mm²、Ve 8520 mm³、Np/Ns = 18/6、原边线宽 0.92 mm、副边 3.0 mm、外层绝缘 0.32 mm、内层 0.80 mm、气隙 0.178 mm，绕组距气隙 2.2 mm（p.5 正文）。p.6：PT-B 实测外层铜厚约 90 µm（原规格 35 µm），该偏差已纳入 Ansys Maxwell 3D 仿真。p.7 给出三只样机实测 vs 3D FEA 的 Rac 偏差 3.09% / 12.9% / 6.25%。
- **可验证**：160 kHz 平面变压器原边 AC 电阻（Ω 量级）及对齐/交错的影响；Rac/Rdc（2.958）可与 Dowell 类多层模型在相同层排列/铜厚/频率下对照。
- **限制 / 注意**：Table 5 未报告测量温度与 Rpca 的具体开路/短路接线；PT-B 除 ~90 µm 外层外的逐层铜厚未知；测量含气隙边缘磁通、PTH 过孔与 3D 端接效应。p.9 结论称漏感偏差 “below 1%”，与 p.7 的 2.86% / 15.15% / 14.75% 矛盾；本整理以 p.7 为准，不使用 p.9 该句。

#### 2) `souza2026_planar_leakage_measured_ptb_160khz`（Souza 等，2026）
- **数值**：p.7 Table 5 `Llk [µH] at 160 kHz` 行 = 6.3 / **1.98** / 4.34 / 9.46 µH（PT-A / PT-B / PT-B* / ETD39；入表值 1.98 µH，PT-B）。
- **工况**：同 #1；p.5 Table 4 给出 2-D FEA 的 Llk@160 kHz 为 2.8 µH（PPSS）/ 0.534 µH（PSSP），3D 对齐修正后实测 PT-B 1.98 µH、PT-B* 4.34 µH、错位 PT-A 6.3 µH。Agilent 4294 阻抗分析仪（p.7）。
- **可验证**：平面变压器漏感对层对齐/交错和端接几何的敏感性；PT-B 的 1.98 µH 可作为 18:6、EI38、0.178 mm 气隙、4 层 PCB 的漏感基准量级。
- **限制**：单篇/单组样机；测量温度、扫频范围、短路接线细节未报告；漏感受气隙边缘磁通与 3D 对齐影响；p.9 “below 1%” 与 p.7 数值冲突，未采用。

#### 3) `wang2025_3di_leakage_simulated_dom_550khz`（Wang 等，IEEE TPEL 2025）
- **数值**：p.6 Table II `SIMULATED WINDING RESISTANCE AND LEAKAGE INDUCTANCE AT 550 KHZ`：DOM / SOM 两列；漏感 61.9 / 30.9 nH（入表值 61.9 nH，DOM），原边 AC 电阻 2.9 / 1.5 mΩ，副边 AC 电阻 4.2 / 2.5 mΩ。
- **工况**：p.5：PCB 版图导入 Ansys Maxwell 3D 仿真；p.4：40–48 V 输入、5–6 V 输出、500 W；四只 1:1:1 平面变压器单元（原边 Np = 1，副边 1:1 中心抽头）构成矩阵；DMEGC DMR53 磁芯，两组 E-I 磁芯，无附加气隙；三块 4 层 PCB（中间原边板两层内层原边，上下副边板），6 oz 铜（p.4–5）；DOM（对角工作模式）与 SOM（同侧工作模式）定义见 p.4。p.8 Table III 样机电路参数列出谐振电感 63 nH（DOM）/ 19 nH（SOM），但属电路参数，未当作独立的变压器漏感实测值。
- **可验证**：550 kHz 下 3Di 矩阵平面变压器漏感的 3D 仿真基准（DOM 高于 SOM，差约 2 倍）；可与 LLC 谐振参数/漏感模型对照。
- **限制**：仅仿真（Ansys Maxwell 3D）；论文没有漏感实测数值表（Table III 是样机电路谐振电感，不等同于隔离漏感测量）；Table II 未明确标注漏感的折算边（正文用作 LLC 谐振电感，按原边折算理解）；完整 3D 绕组/过孔版图只在图中；温度未报告；单工作点。

#### 4) `wang2025_3di_secondary_rac_simulated_dom_550khz`（Wang 等，2025）
- **数值**：p.6 Table II：副边 AC 电阻 DOM = **4.2 mΩ**（SOM 2.5 mΩ）；同表原边 AC 电阻 DOM 2.9 mΩ（SOM 1.5 mΩ）、漏感 DOM 61.9 nH（SOM 30.9 nH）。入表值 4.2 mΩ。
- **工况**：同 #3：550 kHz、三块 4 层 PCB、6 oz 铜、DMR53 无附加气隙、40–48 V→5–6 V、500 W、3Di 垂直叠层结构（p.4–6、p.8）。
- **可验证**：550 kHz 3Di 矩阵平面变压器副边（含层间过孔/端接）AC 电阻仿真量级，以及 DOM/SOM 工作模式导致的绕组电阻差异。
- **限制 / 注意**：仅仿真；总交流绕组电阻包含过孔、端子和垂直 3D 互连；正文未给出每层走线长度/宽度与直流电阻（仅版图图），不能直接用一维公式复现 4.2 mΩ；温度未报告。p.9 的实测等效电阻 25 / 26.4 mΩ（DOM，40/48 V）与 54.1 / 79.6 mΩ（SOM）是损耗-电流平方曲线拟合的**变换器级等效电阻**（含其他损耗），不是变压器副边 AC 电阻，本条目未采用。

#### 5) `li2026_planar_rac_3dfem_1mhz`（Li 等，CPSS TPEA 2026）
- **数值**：p.9 Table V `Planar Transformer AC Resistance Simulation Results`：1000 kHz 行 2-D FEM 52.3 mΩ、3-D FEM **54.3 mΩ**（入表值）；100 kHz 行 44.7 / 44.8 mΩ，100 kHz–1 MHz 单调上升。
- **工况**：p.7：8 匝平面变压器样机，两块相同 4 层 PCB 串联；原边、副边各由 4 层串联组成（匝比 1:1）；交错排列；DMEGC DMR95、ECW16.8 系列跑道形中柱磁芯；每层线宽 2.56 mm、铜厚 0.08 mm；磁芯窗口 3.32 mm × 4.21 mm；PCB 截面经工业显微镜测量。p.7–8：详细 2-D 对比用 100 kHz、每层正弦电流峰值 ±1.414 A；Table V 给 100 kHz–1 MHz 的 2-D/3-D FEM 结果。
- **可验证**：1 MHz 平面变压器 AC 电阻的 2-D/3-D FEM 基准（54.3 mΩ）及 0.08 mm 铜厚、2.56 mm 线宽、DMR95 磁芯下的扫频趋势；可用于校核 2D/3D FEM 或准 3D 模型。
- **限制 / 注意**：仅仿真数值表（论文正文没有实测 AC 电阻数值表；摘要 “experiment ... lower than 8% up to 1 MHz” 未给出数值表）；Table IV 视觉标题虽为 “Impedance Analyser Rac Measurement Results”，但其列（Uniform 8-segment / 10-segment、Improved 8-segment/mΩ）与 p.9 正文所述“计算的分段方案结果”一致，**不能当作实测数据**；3D FEM 的绕组长度/端接细节在图中，100 kHz 之外 3D 扫频激励幅值正文未述；温度未报告。

#### 6) `sanusi2025_vertical_duplex_total_loss_measured_full_load`（Sanusi 等，IEEE TPEL 2025）
- **数值**：p.12 正文（Fig. 30 满载损耗分布）：实测总损耗 **59.8 W**；模型预测 57.6 W 总损耗（入表值 59.8 W）。整理者算：模型 − 实测 = −2.2 W，−2.2/59.8 = −3.68%。
- **工况**：p.11–13 满载点：Vin = 48.25 V、Vo = 0.954 V、Io = 488 A（Po ≈ 465.6 W）、fsw = 540 kHz；无栅极驱动损耗时效率 88.6%（含 3.9 W 驱动损耗时 88%）；2 只 DC 风扇约 8 CFM；p.11 实测热点 52.8 °C（靠近副边开关），平均约 45 °C。p.10–11：48:1 降压 DCX，nt = Nphs = 24，垂直双工矩阵变压器；18 层 PCB、每层 3 oz/ft² 铜、每绕组 6 层并联；DMR50 磁芯、气隙 0.07 mm，磁芯尺寸 Dc 2 / Dm 2 / Dl 42 / Dw 14 / Dt 2 / Dh 4.5 mm，Ww 3.6 / Ws 2.8 mm。
- **可验证**：48 V→约 1 V、488 A 的 48:1 DCX 样机满载总损耗（实测 59.8 W vs 模型 57.6 W，约 3.7% 偏差），适合系统级损耗模型/效率预算的量级校核。
- **限制**：p.10 明言总损耗包含磁芯损耗、绕组损耗与开关导通损耗，因此是**变换器级总损耗**，不是纯变压器损耗基准；单样机、单满载点；环境温度未报告；Fig. 30 的损耗分解为图形堆叠条（无数字表）；极端 48:1 垂直矩阵 DCX，非普通平面变压器。

#### 7) `gorecki2026_thermal_model_deviation_dc_1p5k`（Górecki，Electronics 2026）
- **数值**：p.8 正文（Fig. 3 直流供电试验）：“Deviations between the measurement and calculation results do not exceed 1.5 ◦C.”（入表值 1.5 K；PDF 原文写作 1.5 °C 差值，数值等于 1.5 K）。
- **工况**：p.4–5：6 只平面变压器 TR1–TR6；磁芯为 2 个 ELP22/6/16 磁芯半件（21.8×15.8×5.7 mm），lFe 32.5 mm、SFe 78.3 mm²、Ve 2540 mm³；材料 N49（TR1–TR3）/ N87（TR4）/ N92（TR5）/ N97（TR6）；绕组 WZ1（6 匝，0.5 mm 线宽）或 WZ2（13 匝，0.15 mm 线宽），匝间距 0.2 mm；35 µm 铜；4 块 1.6 mm PCB，总叠层 6.4 mm；TR1/TR4/TR5/TR6 变比 1:1，TR2 降压，TR3 升压。p.7：测量环境 21 °C，热源稳态温度 100–120 °C；Table 4 列出拟合热阻（TR1：RthW1 17.1、RthW2 21.05、RthC 18.1、RthW1W2 14.1、RthW1C 15.8、RthW2C 15.9 K/W）；p.8 讨论 Fig. 3 时又写环境 Ta = 20 °C。测量用 Optex PT-3S 高温计（p.8）。
- **可验证**：紧凑热模型在 6 只不同磁芯材料/绕组配置的平面变压器上、纯直流原边发热工况的实测-计算最大偏差（≤1.5 K）。
- **限制 / 注意**：仅直流励磁（Fig. 3，只有原边发热）；p.7 明确 Table 4 热阻是用同一批变压器实测温度拟合得到的，因此 1.5 K 是**标定后的模型一致性检查**，不是盲测独立验证；AC/带载工况（Fig. 4–15）仅给曲线，正文无数字误差上界；环境温度原文有 21 °C（p.7）与 20 °C（p.8）两处；单一实验室、6 只小尺寸 ELP22 变压器；不是通用误差上界。

#### 8) `ferroxcube2001_forward_pcb_temp_rise_500khz_32k`（Ferroxcube 设计指南，2001）
- **数值**：p.12（印刷页 11）热电偶实测：对 24 V→5 V 正激变压器 PCB，在相同 RMS 电流（原边 1079 mA、副边 2441 mA，取自 p.11 Table 4 的 24 V/5 V 算例）下施加 500 kHz 交流，PCB 总温升 **32 °C**（入表值 32 K）。同页：两电流同时直流时温升 20 °C（仅原边直流 12.5 °C，仅副边直流 7.5 °C）；交流使副边绕组额外升温约 7 °C（整理者算 AC 相对 DC 总增量 12 K）。与标准 E-E14 磁芯组合后的整机工况实测：PCB 温升 49 °C、磁芯热点 53 °C（中柱 49 °C、边柱 51 °C）。
- **工况**：p.11–12 设计例 2：48 V/5 V、48 V/3.3 V、24 V/5 V、24 V/3.3 V 正激，Pmax ≈ 18 W，占空比 ≈0.46，开关频率 ≈500 kHz，环境 40 °C，允许温升 50 °C；E-E14 标准磁芯（3F3；3F4 损耗更高未选）；10 层 70 µm Cu PCB（标称 2.6 mm，含走线层）；24 V 输入版原边 7 匝（两层并联）加 7 匝去磁，5 V 版副边 3 匝×2 层并联；原边线宽 178 µm、间距 300 µm，副边 5 V 线宽 810 µm（3.3 V 为 1370 µm）。
- **可验证**：500 kHz 交流电流下平面变压器 PCB 温升（32 K）及 AC 相对 DC 的额外温升（+12 K），带完整叠层/铜厚/电流/频率，可用于热设计 sanity check。
- **限制 / 注意**：Ferroxcube 厂商设计指南（2001），非同行评审；单一 PCB/正激算例的热电偶测量；32 K 是 **PCB 单独**（加 E-E14 磁芯前）的温升，环境 40 °C 为设计规格；热电偶位置与气流条件未报告；标准 E-E14 整机磁芯热点 53 °C 超过 50 °C 允许目标；无损耗分解实测；不是通用热模型验证。

#### 9) `pi2025_der1054q_secondary_winding_temp_800v_112c`（Power Integrations DER-1054Q，2025）
- **数值**：p.45 Table 9（60 °C 环境、120 W 连续输出、200/800/900 VDC 输入、10 A 负载）：`Secondary Transformer Winding (PCB)` = 109 / **112** / 112 °C（入表值 112 °C，800 VDC；整理者算 800 V 时温升 112 − 60 = 52 K）；`Primary Transformer Winding (Flex PCB)` = 102 / 104 / 106 °C；`Transformer Core` = 98.6 / 104 / 106 °C。p.45：热箱中 100% 负载稳定至少 1 h。
- **工况**：p.24 Table 5/6：120 W、200–900 VDC 输入、12 V / 10 A 输出、58 kHz、占空比 54.6%、匝比 20:1、原边 Rdc 0.84 Ω、副边 Rdc 5 mΩ、耦合电容 38.9 pF、原边电感 1420 µH（1 Vpk-pk、100 kHz、25 °C）、原边漏感 17.5 µH（节点 1–2，其余绕组短路；该行未标测试频率）、ER41 3C95 磁芯；p.19：平面变压器 Flex PCB 为 2 层、FR4、板厚 1 mm、铜重 2.5 oz；反激拓扑、InnoSwitch3-AQ INN3949FQ。
- **可验证**：800 V 汽车平面变压器副边 PCB 绕组在 60 °C 环境、800 VDC/10 A 下的实测绝对温度 112 °C（及 200/900 VDC 与磁芯/原边温度），可作为 800 V 级平面变压器温升量级/边界参考。
- **限制 / 注意**：Power Integrations 设计参考报告（DER-1054Q Rev A，2025-02-17），非同行评审；单台样机热箱测试，热电偶位置/公差未详细说明；系统级部件温度含邻近半导体加热；无损耗分解或热阻提取；Table 5 的漏感 17.5 µH 未在该行给出测试频率；不是纯变压器热模型验证。

#### 10) `ti2013_an2020_single_via_thermal_resistance_261k_per_w`（TI AN-2020 / SNVA419C，2013）
- **数值**：p.4 Table 1：典型 12 mil 过孔热阻 θVIA = **261 °C/W**（入表值 261 K/W）。条件：孔长 0.165 cm（65 mil）、0.5 oz 镀铜厚 0.00175 cm、钻孔半径 6 mil（0.01524 cm）、λCu = 4 W/(cm·°C)；Eq. (3)：θVIA = (1/λCu × Length) / [π(r² − (r − t)²)]。整理者复算：A = π[(0.01524)² − (0.01349)²] = 1.57951×10⁻⁴ cm²；R = (0.165/4) / 1.57951×10⁻⁴ = 261.16 °C/W，与 261 一致。
- **工况 / 同页延展**：一维纯铜筒导热（仅铜镀层，不含 FR4/焊盘/对流）；p.7 例：12 mil 孔 4×4 阵列 261/16 = 16.3 °C/W；镀满 8 mil 孔 128 °C/W（16 孔 8 °C/W）；12 mil 孔 1 oz 镀铜 140 °C/W（4×4 阵 8.75 °C/W）；40 孔 12 mil 阵列 261/40 = 6.525 °C/W。
- **可验证**：单过孔一维铜筒热阻公式（输入完整：孔径/孔长/镀铜厚/λCu 全给出，可直接复算 261 K/W），与 v014 Fineline 193 K/W（250 µm 孔、25 µm 镀铜、1.6 mm 板）形成不同几何的交叉核验。
- **限制 / 注意**：工程应用笔记的解析算例，非实测、非 FEA；忽略 FR4、焊盘/铜平面扩散、热界面、对流辐射与孔间耦合；阵列值为等分并联假设。p.7 “Rules of Thumb” 正文把板厚写 0.1561 cm、钻孔半径写 0.1524 cm，与 Table 1 不一致（6 mil 应为 0.01524 cm，疑为原文小数点笔误）；本条目只依据 Table 1 与复算。PDF 文本层中 Table 1 两栏交错，故 quote 为归一化后的逐字交错文本（非人工拼接）。

## 3. 未入表候选及原因（本次已回原页核对）

| # | 来源（Zotero key / attachment / 页） | 已核对内容 | 未入表原因 |
|---|---|---|---|
| N1 | `N4YUXSXM` / `7U32RTMK` p.11–13（Energies 2026，`10.3390/en19020382`） | 600 kHz 实测漏感：不对称装配（Fig. 5c）正/负半周 1.8 µH / 1.6 µH；250 W 380 V→12 V LLC 样机；PC200EE22/12/16 磁芯、4 层 1.6 mm PCB、16:1 中心抽头、原边两段 8 匝、副边 1 匝、气隙 1 mm（Table 4）；阻抗分析仪测、副边短路、含输出电容 | 受 10 条上限限制；正文未报告铜厚与原/副边电流幅值，无法完整重建；数值是绑定特定装配方式的半周不对称漏感，适用面窄；建议作为 v016 候选（实测漏感） |
| N2 | `YBEUK3DS` / `RZ5BKKIK` p.8（Hu & Sullivan，IEEE TPEL 2001，`10.1109/63.931082`） | 1 MHz、5 V→1 V、100 nH 单匝 PCB 电感设计例：FEA AC 电阻 0.655 mΩ；简化估算 0.80 mΩ（+23%）、闭式 0.738 mΩ（+13%）、含气隙 0.667 mΩ（+1.8%）；Rdc 0.345 mΩ、PCB 基板 0.5 mm、气隙 0.06 mm | 仅 FEA + 解析估算（无实测）；正文未给走线宽度/铜厚完整数值（需数字化 Fig. 15）；受 10 条上限限制，可在后续作为 fringing 解析模型验证点（须先补几何） |
| N3 | `W9A845LJ` / `MXHU3GPB` p.7 Table 5、p.9 Table 7 | 同文还有实测副边 AC/DC 电阻（PT-B Rsca 260 Ω、Rsdc 170 Ω）；Table 7 实测最高温度 PT-A 77.8 °C（Tamb 28 °C）、PT-B 65.2 °C（27 °C）、PT-B* 59.0 °C（25 °C），总损耗 11.6 / 10.4 / 10.2 W（Vin ≈350 V、Po ≈84 W、效率 87.71 / 88.93 / 89.17%） | 同一篇已入 #1/#2 两条，受 10 条上限限制；Table 7 表头把 Tmax 误写为 “Environmental temperature”，正文明确其为最高（磁芯）温度；属变换器级性能，非纯变压器损耗/热阻；可在后续补充 |
| N4 | `BQ8SJ58K` / `VD3G3ZSS` p.8 Table II（Ranjram 2019，`10.1109/COMPEL.2019.8769642`） | 原边折算短路电阻**实测**：10:1/2、6 层理想 0.56 Ω，d=20 mil 0.91 Ω（+63%），d=100 mil 1 Ω（+79%），EIC 0.72 Ω（+29%）；10:1/2、12 层 0.29 / 0.73 / 0.43 Ω；20:1、12 层 1.13 / 1.83 Ω | 同文 p.2/p.5 两条仿真已入 v014；该实验正文/图注未给出测量频率，作者注明含短路线电阻（v014 文档 A3）；不重复入表 |
| N5 | `7MENCLHT` / `9WUZLAZM` p.4–5 Table 1/2（Brooks & Adam，Signal Integrity Journal 2019） | 0.26 mm 孔、0.03 mm 镀铜、1.6 mm FR4 实测：27 mil 走线 6.65 A → 走线 114 °C、过孔 109 °C；4.75 A → 66 / 64.5 °C；200 mil 4.75 A → 30.5 / 31.5 °C；8.55 A → 40.5 / 44.5 °C；TRM 仿真 108.2 / 114.2 °C 等 | 行业杂志非同行评审；环境温度未报告；板级走线主导的过孔温度案例，非平面变压器；受 10 条上限限制（v014 A2） |
| N6 | `KJD5DU6C` / `W53XTRKI` p.12–13（Energies 2026，`10.3390/en19092049`） | 1 MHz、6 V/140 A 全载效率 97.5%（60 V 输入）/ 96.7%（48 V 输入），峰值 98.8%（48 V、50 A）；满载最高温度约 105 °C；36 层铜结构；仿真与理论损耗分析见正文 | 损耗分解（Fig. 23）与效率曲线仅在图中，正文没有独立变压器损耗/热阻数字表；为变换器级指标；受 10 条上限限制 |
| N7 | `8EFCIQTH` / `22FW3MBR` p.2、p.5、p.9（IEEE TPEL 2024，`10.1109/tpel.2023.3323298`） | 500 kHz、800 W、40–48 V→5–6 V 四相 LLC 实验样机峰值效率 98.1%，全载 >96%，无散热器额定功率下 <86 °C；FEA 称绕组交错/集成使导通损耗降低 >45%，磁芯损耗亦降低 | 实测为变换器级效率与壳温；无独立平面变压器 Rac/漏感/损耗数字表；FEA 45% 为相对量；受 10 条上限限制 |
| N8 | `Q48MY5AI` / `JTTMQ54K` p.6（TI 技术文章 SSZTD94，2025） | 1 MHz、1 kW 八分之一砖 LLC 平面变压器；式 (4) 绕组损耗公式与 Ansys 瞬态 FEA 误差在 1% 以内；介绍效率 >98%；Fig. 1/8/10 给出参数/损耗/效率曲线 | 正文只有相对误差 1%，无绝对绕组损耗/AC 电阻数值表；厂商技术文章非同行评审；受 10 条上限限制 |
| N9 | `PJXQQZNW` / `E9HZ68IE` p.9–16（Chen 等，IEEE TPEL 2016，`10.1109/TPEL.2015.2411618`） | 1:1 与 2:1 平面变压器样机（4 层，20 °C；单层计算 Rdc 44.8 mΩ），Agilent 4192A/4395A 测 10 kHz–100 MHz 的 Rac/Lac；模型/FEA/实测对比见 Fig. 16、18、21；Table I 为计算损耗，Table II 为模型提取的阻抗矩阵；Fig. 20 实测自谐振 128.31 MHz（估 162.41 MHz） | Rac/Lac 数值只在曲线图中，正文/表格没有可逐点回查的实测数字；Table II 是模型提取参数而非实测；需数字化曲线后才能入表 |
| N10 | `WK5CG3WL` / `UR4SIDAI` p.8–9（Ewald & Biela，IEEE TPEL 2024，`10.1109/TPEL.2024.3368145`） | 两个带气隙箔式电感样机（ETD 59/31/20、E 65/32/27）用 Keysight E4990A 阻抗分析仪测量，Fig. 8 对比实测与 iF2D/aF2D 模型；正文称 aF2D 精度与 iF2D 相当、计算量降低约 75% | 实测仅在 Fig. 8 曲线中，正文无数字表格/单点数值；对象为箔式电感而非平面变压器；受 10 条上限限制 |
| N11 | `D3PFZ8C3` / `X9FS8BFE` p.15–16 Table II（Shen 等，IEEE TPEL 2020，`10.1109/TPEL.2019.2915029`） | 每只 DPAK 二极管 2.8 W、16 只、红外热像测顶部壳温与等效 top-case-ambient 热阻；未填充时 0.25 mm 孔最优，焊料填充时 0.8 mm 孔最优，Pattern II 低于 Pattern I | Table II 数值位于图像化表格，PDF 文本层未可靠提取；同文解析最优孔径已入 v014；若需实测过孔热阻需人工从页面图像读取并标 ESTIMATED_DIGITIZATION；本次未凑数 |
| N12 | `3QAR6ENH` / `Q25XKDU4` p.2、p.6（Mensouri 等，GPECOM 2025，`10.1109/gpecom65896.2025.11061939`） | 五柱磁芯矩阵变压器集成漏感：FEA 得 15.33 µH；交错对角绕组使绕组损耗 −40%、AC 电阻 −31.5%、磁芯损耗 −24%；目标漏感 15 µH（DAB 270 V/28 V，300 kHz，1 kW） | 结果为 FEA 相对百分比与接近目标的漏感，未见样机实测数值表；受 10 条上限限制 |
| N13 | `A3VCNXTS` / `33QPDV43` p.7（Shimamoto 等，IEEJ JIA 2026，`10.1541/ieejjia.20250734`） | Keysight E4990A 阻抗分析仪测并联箔式绕组变压器 AC 电阻，原边短路、副边测量；Table 2 给出由磁芯数据拟合的 Steinmetz 参数；正文称计算与实测接近、>70 kHz 误差增大（Fig. 13） | AC 电阻数值仅在 Fig. 13 曲线，Table 1/2 为图像化表格，正文无实测数字可回查；不数字化不入表（v014 B5） |
| N14 | `5VPUE5IT` / `3GR7B2JY` p.10（Luo 等，IEEE TPEL 2026，`10.1109/TPEL.2026.3653171`） | “about 20% error between …” 与 Fig. 17(a) 曲线绑定；1-D 模型 >10 kHz 相对 2-D FEM 误差 >20%（Fig. 11） | 仅近似百分比且依赖目测曲线，无单一数值/频点；v014 B2 已列；不入表 |
| N15 | `2X8XUSQQ` / `NRR7EJAH`（专利“一种平面变压器通孔损耗获取的方法”） | 专利权利要求/说明书，涉及平面变压器通孔损耗获取方法 | 专利文本，无实测/仿真数值基准表；不作为基准点 |

> 说明：上述候选页均已打开原 PDF 核对；未入表不等于无价值，N1/N2/N9 等可在后续版本补几何或数字化曲线后作为新条目。OA 类摘录（`oa_benchmark_extracts_v015.jsonl` 等）由其他交付线负责，本文件未使用、未修改这些文件。

## 4. 与 v014 合并统计（仅合并两份人工整理文件）

- **总数**：v014 10 条 + v015 10 条 = **20 条**；来源为 **16 篇不同文献/文档**（Zotero 条目 8 + 8，**无重叠**；`case_id` 重叠 0）；含 DOI 的 11 篇（去重后 11 个 DOI），无 DOI 本地文档 5 篇（Fineline、Dixon、Ferroxcube、Power Integrations、TI AN-2020）。
- **按主题**（v014 / v015 / 合并 / 合并占比）：

| 主题 | v014 | v015 | 合并 | 合并占比 | 说明 |
|---|---:|---:|---:|---:|---|
| `planar_winding_ac_resistance` 平面绕组 AC 电阻 | 3 | 3 | **6** | 30% | Xie 2026 实测、Li 2023 仿真、PIM 2013 实测；v015 增 Souza 实测、Wang 3D 仿真、Li 2026 3D FEM |
| `ac_resistance_model_deviation` 模型偏差 | 1 | 0 | **1** | 5% | Xie 2026 理论 vs 实测 |
| `dowell_model_deviation` Dowell 偏差 | 1 | 0 | **1** | 5% | Shen 2026 利兹线 6%（非 PCB 箔） |
| `leakage_inductance` 漏感 | 0 | 2 | **2** | 10% | v015 新增：Souza 实测 1.98 µH；Wang 仿真 61.9 nH |
| `converter_loss` 变换器总损耗 | 0 | 1 | **1** | 5% | v015 新增：Sanusi 实测 59.8 W（含开关） |
| `planar_transformer_thermal` 平面变压器温升/热模型 | 0 | 3 | **3** | 15% | v015 新增：Górecki 偏差 1.5 K；Ferroxcube 温升 32 K；PI 112 °C |
| `via_ac_resistance` 过孔 AC 电阻 | 2 | 0 | **2** | 10% | Ranjram 2019 两条 2D 仿真 |
| `via_thermal` 过孔热阻 | 2 | 1 | **3** | 15% | Shen 2020 最优孔径、Fineline 193 K/W；v015 增 TI 261 K/W |
| `core_loss` 磁芯损耗 | 1 | 0 | **1** | 5% | Dixon 3F35 单点 |
| **合计** | **10** | **10** | **20** | **100%** | |

- **按证据类型 / 实测 vs 仿真比例**：

| source_kind | v014 | v015 | 合并 | 归并口径 | 合并占比 |
|---|---:|---:|---:|---|---:|
| `PAPER_EXPERIMENT` | 3 | 4 | **7** | 实测（论文实验） | 35% |
| `ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT` | 0 | 1 | **1** | 实测（厂商指南热电偶） | 5% |
| `MANUFACTURER_DESIGN_REPORT_MEASUREMENT` | 0 | 1 | **1** | 实测（厂商参考设计报告） | 5% |
| `PAPER_SIMULATION` | 4 | 3 | **7** | 仿真（含 FEM/3D） | 35% |
| `PAPER_ANALYTICAL_MODEL` | 1 | 0 | **1** | 解析模型 | 5% |
| `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` | 1 | 1 | **2** | 工程解析计算 | 10% |
| `ENGINEERING_PRESENTATION` | 1 | 0 | **1** | 工程演示（读曲线） | 5% |
| **合计** | **10** | **10** | **20** | | **100%** |

- **归并比例**：**实测/测量类 = 9/20（45%）**（v014 3/10=30%；v015 6/10=60%）；**仿真类 = 7/20（35%）**（v014 4/10；v015 3/10）；**解析/工程计算类 = 3/20（15%）**（v014 2/10；v015 1/10）；**工程演示 = 1/20（5%）**（v014 1/10；v015 0）。若把 `PAPER_EXPERIMENT` 中 Xie 2026 的“模型偏差”按纯实测计，实测占比 45%；若按“含实测对照”更宽口径，仍为 9 条（Fineline/TI/Dixon/解析模型不计入实测）。
- **年份分布**：v014 为 2006（1）、2013（1）、2019（2）、2020（1）、2021（1）、2023（1）、2026（3）；v015 为 2001（1）、2013（1）、2025（4）、2026（4）；合并 2001–2026，其中 2025–2026 共 11 条（55%），说明 v015 补充了较新文献，同时保留 1 条 2001 年经典设计指南。
- **工况字段覆盖**：v015 10 条全部在 `conditions`/`notes` 给出铜厚或镀层（35/90 µm、6 oz、0.08 mm、70 µm、2.5 oz、3 oz/ft²、0.5 oz 镀层）；7/10 有 `frequency_hz`（其余：PI 2025 为 58 kHz 开关频率记在 `switching_frequency_khz`；Górecki 为直流；TI AN-2020 为静态热阻）。v014 7/10 有 `frequency_hz`。合并 14/20（70%）显式给出 `frequency_hz`。
- **quote 长度**：v015 38–232 字符（全部 ≤300）；合并后 38–232 字符（v014 为 66–204）。

## 5. 对当前 Maxwell / FEMM / Dowell / 解析模型的可用性映射

> 说明：本节只是“能否/如何用于校验”的评估，**未运行** PM-DOS 模型复现这些基准。当前仓库相关能力边界（AGENTS.md §4）：`analytical/eddy.py` 为 1-D 单板 AC 因子 `Rac/Rdc = Re[z·coth(z)]`（等价 Dowell m=1 箔片，需铜厚/频率/电阻率）；FEMM 2-D AC 探针仅验证过单箔 10×0.5 mm、0/100/400 kHz（0 Hz 2-D 电流场/耦合桶模型不算 AC 涡流）；Maxwell 3-D 仅单个铜块/双箔/via 单频探索性算例；`analytical` 中没有平面变压器漏感模型、也没有平面变压器多节点热网络/热阻模型。

| # | case_id | 当前模型可直接验证？ | 理由（已有参数 / 缺口） |
|---:|---|---|---|
| 1 | `souza2026_planar_rac_measured_ptb_160khz` | **可（Dowell/1-D 多层对照，需设置层排列假设）** | 给出 160 kHz、4 层、铜厚（35 µm 规格；PT-B 约 90 µm 外层）、PSSP/PPSS 排列、Rdc 0.48 Ω 与 Rac 1.42 Ω（Rac/Rdc = 2.958）；可直接作为多层 Dowell/1-D 的实测校准点，但气隙 0.178 mm 边缘磁通、3D 对齐和逐层铜厚未知，故只能作“多层 1-D + 已知偏差量级”对照，不能直接跑 FEMM 2-D/Maxwell 3-D 精确复现，也不能用单箔 m=1 slab 公式直接算 2.958 |
| 2 | `souza2026_planar_leakage_measured_ptb_160khz` | **不可直接（仓库暂无漏感解析模型；可作未来模型/LLC 参数目标）** | 几何/匝数/频率/气隙/铜厚齐全，但 `src/planarmag` 无漏感解析/2D 提取模型；FEMM 2-D AC 探针只验证单箔 10×0.5 mm、0/100/400 kHz，且需重建 4 层交错版图；可作 LLC 谐振电感量级校核 |
| 3 | `wang2025_3di_leakage_simulated_dom_550khz` | **不可直接（仅部分：3D 仿真参考/趋势）** | 频率 550 kHz、6 oz 铜、3 块 4 层板、DMR53、无气隙已给；但 3Di 垂直互连/过孔和每层走线的完整 3D 几何只在图中，Table II 未给折算边与 Rdc；当前 FEMM 2-D/单箔探针与 Maxwell 算例不能重建该结构；61.9 nH 量级可作 LLC 仿真趋势 sanity check（注意 2D FEM 不能捕捉垂直互连与端接） |
| 4 | `wang2025_3di_secondary_rac_simulated_dom_550khz` | **不可直接（部分：铜厚/频率趋势）** | 550 kHz、6 oz 铜（约 210 µm）、多层板已给；6 oz 铜在 20 °C、550 kHz 下 h/δ ≈ 2.36（δ ≈ 89 µm，整理者按 ρ=1.724e-8 Ω·m 估算），可作为单层 slab 因子数量级参考，但总副边 AC 电阻含过孔/端子/3D 互连，缺每层长度/宽度与 Rdc，不能直接复现 4.2 mΩ；温度未报告 |
| 5 | `li2026_planar_rac_3dfem_1mhz` | **部分可（2-D/3-D FEM 基准；Dowell 仅单层近似）** | 铜厚 0.08 mm、线宽 2.56 mm、100 kHz–1 MHz、DMR95、4+4 层串联、1:1、100 kHz 激励 ±1.414 A 峰值均给出；0.08 mm 铜在 1 MHz 下 h/δ ≈ 1.21（δ ≈ 66 µm），可用单板 slab 因子作层内损耗量级校核；但总 Rac 54.3 mΩ 由 8 层串联 + 边缘效应 + 端接决定，需从 Fig. 16/21 重建 3D/FEMM 几何，且 1 MHz 超出当前 FEMM AC 探针已验证频率（0/100/400 kHz）；不能直接代入 m=1 公式得到 54.3 mΩ |
| 6 | `sanusi2025_vertical_duplex_total_loss_measured_full_load` | **不可直接（仅系统级损耗量级 sanity check）** | 59.8 W 是含开关导通损耗的变换器总损耗（p.10），Fig. 30 分项为图；当前 `core_loss`/损耗预算模型可用来做整机效率量级对照，但不能当作纯变压器绕组/磁芯损耗验证点；需先数字化 Fig. 30 才能拆出变压器部分 |
| 7 | `gorecki2026_thermal_model_deviation_dc_1p5k` | **不可直接（仓库无平面变压器热网络；可作未来热模型基准）** | 几何/材料/铜厚/温度/热电偶方式齐全，但需要 6 节点自热/互热阻矩阵（Table 4）与磁芯/绕组损耗模型；Table 4 参数本身由实测温度拟合，1.5 K 不是独立盲测；当前仓库只有过孔一维热阻/sanity 公式，没有平面变压器热网络求解器，故仅作为未来热模型标定/一致性参考（DC 条件） |
| 8 | `ferroxcube2001_forward_pcb_temp_rise_500khz_32k` | **不可直接（工程热设计 sanity check）** | 500 kHz、10 层 70 µm、走线宽/匝数/RMS 电流/环境温度齐全；但 32 K 是 PCB 在自然/未说明气流下热电偶温升，需热 CFD/热阻网络才能预测；当前无 PCB 热模型，且 32 K 对应的损耗未单独给出（需用绕组/磁芯损耗估算反推）；可作为 AC vs DC 温升增量（+12 K）和磁芯热点超标的工程对照 |
| 9 | `pi2025_der1054q_secondary_winding_temp_800v_112c` | **不可直接（800 V 级温升量级参考）** | 有 2 层/1 mm/2.5 oz、20:1、58 kHz、60 °C 环境、120 W 等；但无损耗分解/热阻网络，绝对温度受系统邻近器件加热影响；当前模型不能由这些输入算出 112 °C；可作为 800 V 车载平面变压器热设计边界参考（并注意单样机/厂商报告证据层级） |
| 10 | `ti2013_an2020_single_via_thermal_resistance_261k_per_w` | **可（一维过孔热阻公式直接复算）** | 12 mil 孔、钻孔半径 0.01524 cm、孔长 0.165 cm、0.5 oz 镀层 0.00175 cm、λCu=4 W/(cm·°C) 全部显式；R = L/(λ·π(r²−(r−t)²)) 整理者复算 261.16 °C/W，与原文 261 K/W 一致（仅 0.06% 差）；可直接做公式/单元级校验，与 v014 Fineline 193 K/W 互为正交几何校验；不能验证板级扩散/对流热仿真 |

**汇总**：v015 中**可直接进入当前解析/一维模型对照**的主要是 #1（多层 Rac/Rdc 实测，Dowell 类）、#5（部分：单层厚度/频率 + FEM 目标）、#10（过孔热阻解析复算）；#2/#3/#4 属几何/频率部分齐全但当前无对应漏感/3D 能力，#6–#9 属系统/热/实测但需热网络或数字化分项后使用。这与 v014 的格局一致：v014 中 Fineline 193 K/W 与 Dixon 45 mW/cm³ 可直接解析复算，Xie/PIM 实测 Rac 可作 Dowell/解析对照，Shen 2026 利兹线偏差与 Ranjram 2D 过孔仿真需注意对象差异。

## 6. 校验、警告与测试

1. **数据集全量校验（临时输出，未覆盖正式 artifact）**：
   - 命令：`python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v015_preview.json`
   - 结果（最终数据集版本）：**VERIFIED (exit 0)**；`datasets/` 25 个文件 / 902 条记录 / **0 failures** / 84 warnings。其中 `datasets/literature/curated_benchmark_points_v015.jsonl`：10 条 / 0 failures / 5 warnings，SHA-256 `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c`（37,308 字节）。
   - **本文件自身的 5 条 WARN 均为 `duplicate_doi`**（全库计数，含 v013 片段与同时存在于 datasets/ 的其他 v015 OA 摘录文件）：`10.18618/rep.e202623`（21 次，v015 行 1、2 与 `zotero_numeric_extracts_v013.jsonl`/`oa_benchmark_extracts_v015.jsonl` 等）、`10.1109/tpel.2025.3574041`（7 次，行 3、4 与 v013 片段）、`10.24295/cpsstpea.2026.00017`（15 次，行 5 与 v013/OA v015）、`10.1109/tpel.2025.3569233`（6 次，行 6 与 v013 片段）、`10.3390/electronics15071394`（6 次，行 7 与 v013 片段）。审阅结论：这些 DOI 在未整理片段/OA 元数据中已存在，本文件同一论文的 2 条分别对应不同物理量（AC 电阻 / 漏感；3Di 漏感 / 副边 AC 电阻），不是重复记录；无新增 warning 类别（其余为既有 `.h`/`.tab` 非 JSON `unsupported_file_type`、MKF 文件 POSIX 路径与既有重复 DOI）。
   - 说明：校验期间其他交付线同时写入了 `datasets/external/planar3d_benchmarks_v015.json`（114 条）、`datasets/literature/oa_benchmark_extracts_v015.jsonl`（48 条）、`datasets/literature/oa_benchmark_manifest_v015.json`（6 条）及 `datasets/external/planar3d/sources/**` 下 8 个 JSON（各 1 条）；因此最终全库为 25 文件/902 条/84 warnings。本次只修改本人负责的 3 个文件，未修改任何其他交付线文件，仅如实报告所见全库校验结果。
2. **测试**：`python -B -m unittest tests.test_curated_benchmark_points_v015 -v`
   - 覆盖：strict JSON / 字段类型 / `value` 与 `value_si` 严格为正且有限 / 单位白名单与换算一致性（ohm、mohm、uH、nH、W、K、degC、K/W 等）/ `source_kind` 与 `topic` 白名单 / DOI 或 `<ZOTERO_DATA>/storage/<attachment>/<filename>` 占位符 `source_url` / `zotero_key`、`attachment_key`、`pdf_sha256`（16/64 位小写十六进制）、`pdf_filename`、`page` / ISO-8601 `retrieved_at` / `verification_status` 与 `status` / `provenance` 对象与顶层定位字段一致且 `full_text_copied=false`、`pdf_modified=false` / quote 非空、单行、≤300 字符、含数字且含报告数值 / 无绝对路径与 `file://` / 每条经 `validate_record` 无 failure 且无 warning / 临时副本经 `validate_root` 为 VERIFIED / 与 v014 `case_id` 不重复 / 每个 `case_id` 在本文件出现 / 坏合成行会被拒绝（仅内存构造，不写数据集）。
   - **空文件行为**：`_require_content([])` 抛出显式 `SkipTest`（消息包含 `UNVERIFIED`、`skipped`、`synthetic rows must not be substituted`）；`_load_rows` 对空临时文件返回 `[]`，不生成任何替代/合成基准行。辅助测试直接验证该 skip 机制与空文件加载。
   - 结果：**Ran 12 tests — OK（12/12 通过）**（8 个内容测试 + 4 个辅助/空文件/坏行测试）。
3. **未做/边界**：未运行 PM-DOS 任何模型去复现这些基准；未修改 v014 数据、`artifacts/validation/*`、`artifacts/test_log.txt`、`artifacts/DELIVERY_MANIFEST.json` 或任何 v013/Zotero 文件；未做 git commit/push；测试与本文档只能证明数据/字段/引文与来源页一致，不证明模型精度或硬件可放行。

## 7. 可复现检索方式

以下命令只读；`<ZOTERO_DATA>` 指本机 Zotero 数据目录（只读挂载，不写入仓库）。

```powershell
# 1) 按 case_id 查看 v015 记录（含 quote / conditions / provenance / scope_limits）
python -X utf8 -c "import json; [print(json.dumps(json.loads(l), ensure_ascii=False, indent=1)) for l in open('datasets/literature/curated_benchmark_points_v015.jsonl', encoding='utf-8') if 'souza2026_planar_rac' in l]"

# 2) 只读回查原 PDF 页（page 为 1-based；先核对 sha256 前 16 位 = 记录中的 pdf_sha256）
python -X utf8 -c "import fitz, hashlib, re, sys; att, fn, pg = 'MXHU3GPB', 'PCB_2026_ptb_ba98d3e.pdf', 7; p = sys.argv[1] + '/storage/' + att + '/' + fn; print(hashlib.sha256(open(p, 'rb').read()).hexdigest()[:16]); text = re.sub(r'\s+', ' ', fitz.open(p)[pg - 1].get_text('text')).strip(); print('Rpca - at 160 kHz [Ohm] 1.58 1.42 1.72 3.30' in text)" "<ZOTERO_DATA>"

# 3) 测试与校验
python -B -m unittest tests.test_curated_benchmark_points_v015 -v
python -B -m unittest tests.test_curated_benchmark_points -v
python -B scripts/validate_datasets.py --output <TEMP>/datasets_validation_v015_preview.json
```

- 定位表：`zotero_numeric_manifest_v013.json` 的 `scanned_pdfs[]`（按 `zotero_key + attachment_key` 取 `pdf_filename`、`pdf_sha256`、`pages`）。
- 交叉链接：`datasets/literature/curated_benchmark_points_v014.jsonl` ↔ `docs/research/curated_benchmarks_v014.md`；`datasets/literature/zotero_numeric_extracts_v013.jsonl` ↔ `docs/research/literature_zotero_data_v013.md`；`datasets/SCHEMA.md` §3–§5。

## 8. 局限与使用边界

1. **样本偏差**：v015 的 10 条是从 496 条未整理片段与本地 114 篇 Zotero PDF 的定向检索中按主题相关性、可回查性与工作台证据层级人工挑选，**不是系统综述**；未覆盖全部平面变压器文献，也不代表领域基准分布。v015 来源年份集中在 2001、2013、2025–2026，存在检索库与年份偏差。
2. **证据层级混合**：v015 中 6 条实测/测量类（4 条论文实验 `PAPER_EXPERIMENT` + 1 条厂商指南热电偶 `ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT` + 1 条厂商设计报告 `MANUFACTURER_DESIGN_REPORT_MEASUREMENT`）、3 条仿真（`PAPER_SIMULATION`）、1 条工程解析计算（`ENGINEERING_TECHNICAL_GUIDE_CALCULATION`）。**厂商文档（Ferroxcube 2001、Power Integrations DER-1054Q、TI AN-2020）不等同于同行评审论文**；`PAPER_EXPERIMENT` 中 #7 的 1.5 K 是标定后模型一致性而非盲测。
3. **对象差异**：#3/#4 是 3Di 垂直互连矩阵 DCX 的整体绕组/漏感，不是传统单磁芯平面变压器箔片；#6 是含开关损耗的变换器级总损耗；#8 是 PCB 单独（加磁芯前）的温升；#9 是 800 V 汽车反激功率级中的平面变压器；#10 是过孔一维解析而非平面变压器本体。引用时必须连同 `scope_limits` 与 `notes`。
4. **缺参数/不可直接复现**：即使给出了几何/频率/铜厚的条目，多数仍缺完整 3D 版图（走线长度/宽度/过孔/端接）或 Rdc、温度、激励幅值等，因此不能直接由当前 m=1 slab/Dowell 公式或 FEMM 单箔探针复现绝对值（详见 §5）。任何模型对照（若后续开展）应另建校验记录，并区分模型输入、边界条件与 PASS/FAIL，不可把本文件的 `CURATED_NOT_REPRODUCED` 改写成 `VERIFIED`。
5. **文档检查边界**：本文件对 p.9 USLPJT7I 的 Table IV/V、BQ8SJ58K p.8 的实测表、A3VCNXTS 图像化表格、Shen 2020 Table II 等的判断均已回原页/渲染图核对；未来若 OCR/数字化这些图像表格，应另标 `ESTIMATED_DIGITIZATION` 并保持 `UNVERIFIED` 直到人工复核。
6. **未复现**：本文件只覆盖“文献数值与来源页、单位、工况、证据类型一致”，不覆盖“PM-DOS 模型与基准一致”。硬件仍为 `NOT_RELEASED`。
