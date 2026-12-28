# 文献验证基准点人工整理（v0.1.6 / curated benchmarks v016）

- **整理 / 核对时间（UTC）**：2026-12-28，`retrieved_at = 2026-12-28T13:35:00Z`
- **结构化数据**：`datasets/literature/curated_benchmark_points_v016.jsonl`（**10 行**，37,488 字节，SHA-256 `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`）
- **测试**：`tests/test_curated_benchmark_points_v016.py`（只读校验 schema / 正数 / 单位白名单与换算 / 来源哈希 / provenance / quote / 与 v014、v015 的 `case_id`、DOI+value、同源 quantity 不重复 / 独立量声明 / 与本文档交叉引用；空文件显式 skip 并标 UNVERIFIED）
- **上一版（未改动）**：
  - `datasets/literature/curated_benchmark_points_v014.jsonl`（10 行，SHA-256 `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5`）、`docs/research/curated_benchmarks_v014.md`
  - `datasets/literature/curated_benchmark_points_v015.jsonl`（10 行，SHA-256 `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c`）、`docs/research/curated_benchmarks_v015.md`
- **上游未整理片段**（只读引用，不改写）：
  - `datasets/literature/zotero_numeric_extracts_v013.jsonl`（496 条，`UNVERIFIED_SNIPPET_NOT_CURATED`）
  - 只读映射：`datasets/literature/zotero_numeric_manifest_v013.json`（`scanned_pdfs[]` 给出 `zotero_key / attachment_key / pdf_filename / pdf_sha256(16 位前缀) / pages`）
- **条目状态**：10 条全部为 `verification_status = "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET"`、`status = "CURATED_NOT_REPRODUCED"`。这表示**数值、单位、工况已回到原始 Zotero PDF 指定页（1-based PDF 物理页）人工核对、引文可回查**，**不表示** PM-DOS 任何模型已复现这些基准，也不构成设计规则或硬件放行（硬件仍为 `NOT_RELEASED`）。

## 1. 方法与口径

1. **候选来源与去重**：在 v014/v015 共 20 条（16 篇来源）基础上，以 v013 的 496 条 Zotero 片段为索引，回到本地 114 篇 Zotero PDF 的指定页定向核对。优先选择**平面/PCB 绕组变压器的实测 AC 电阻、漏感、绕组损耗、温升、过孔电阻、2D/3D FEM 偏差**等可验证基准；上限 10 条。v016 的 10 条来自 **8 篇不同来源**：**7 篇为 v014/v015 未用过的新来源**（`N4YUXSXM`、`YBEUK3DS`、`3QAR6ENH`、`YY66EZPY`、`VUQRYNC6`、`NSASLEZA`、`YH3S72YV`），另 1 篇 `W9A845LJ`（Souza 2026）仅在 **p.9 Table 7 的运行工况最高温度** 上新增 1 条——该量与 v015 同文两条（p.7 Table 5 的 160 kHz 小信号原边 AC 电阻 1.42 Ω、漏感 1.98 µH）的物理量、页码、工况均不同，属**独立量**（`quantity = maximum_core_temperature_measured_PT-B_operating_approx350V_84W`），不是换名重复；`case_id`、`(DOI, value_si, unit_si)`、`(zotero_key, attachment_key, quantity)` 与 v014/v015 均无重复。
2. **入表门槛**：数值、单位、关键工况（频率 / 几何 / 铜厚或镀层 / 材料 / 电流或功率 / 温度等）与证据类型（实测 / 仿真 / 解析计算）均可从原页确认；quote 为指定页文本层经空白归一化后的**连续原文子串**（≤300 字符；v016 实际 102–276 字符）。仅以图线给出、表格为图像、或条件缺失无法确认的候选不入结构化表（见 §3）。
3. **quote 归一化与特殊字符**：仅将 PDF 文本层中的连续空白（空格/换行/制表）折叠为单个空格并去首尾空白；不修正原文拼写、连字或符号。行末断词连字符保留归一化后的空格（如 `esti- mate`、`dimen- sions`）；`3QAR6ENH` p.6 表头保留 PDF 的欧姆符 `mΩ`（U+2126）、`VUQRYNC6` p.14 保留 PDF 的 `ϵr`（U+03F5）、`YH3S72YV` p.3 保留 `mΩ`（U+03A9）。`YBEUK3DS` p.8 的 PDF 文本层在 “0.655 m ,” 处丢失 Ω 字形，quote 逐字保留文本层；已渲染该页局部裁剪图确认印刷页为 “0.655 mΩ”（见 §6）。每条 quote 在生成时均用同一归一化函数回查指定页，确认是连续子串（10/10）。
4. **单位口径**：`value` / `unit` 保留原文报告单位（`uH` 为 PDF `µH` 的 ASCII 写法，`mohm` 为 `mΩ` 的 ASCII 写法，`degC` 为 `°C`）；`value_si` / `unit_si` 为换算值（1 mΩ = 1e-3 Ω；1 µH = 1e-6 H；% × 0.01 = 1；W、degC 因子为 1）。整理者计算的比值、差值、百分比只在 `conditions`（键名以 `curator_` 开头）和 `notes` 中给出，并标明为整理者计算。
5. **字段与 provenance**：v016 每条记录与 v015 **逐字段同 schema**（同样的 27 个顶层字段与 8 个 `provenance` 子字段，键名与层级一致）：`attachment_key`、`case_id`、`conditions`、`doi`、`license_note`、`notes`、`page`、`pdf_filename`、`pdf_sha256`、`provenance`、`quantity`、`quote`、`retrieved_at`、`scope_limits`、`source_kind`、`source_url`、`status`、`title`、`topic`、`unit`、`unit_si`、`usage`、`value`、`value_si`、`verification_status`、`year`、`zotero_key`；`provenance` 含 `source_type = "ZOTERO_PDF_PAGE"`、同一组定位字段、`quote_normalization`、`full_text_copied = false`、`pdf_modified = false`。未新增顶层字段。
6. **主题词表（`topic`）**：沿用 v015 的 9 个主题标签，并为 v016 中 v014/v015 未覆盖的三类量新增 3 个标签：`winding_loss`（平面绕组/端接损耗，W 级）、`transformer_loss`（变压器级总损耗，W 级）、`via_dc_resistance`（过孔 DC 桶电阻）。测试白名单与本文档同步。
7. **独立量（independent_quantity）**：v016 不新增字段，直接以 `quantity` 作为独立量标识，并在每条 `notes` 中写明明示语句 “Independent quantity: …”。同文多条的独立量分别为：`YBEUK3DS` 两条 = FEA 绝对 AC 电阻 vs 解析式相对 FEA 的误差百分比；`3QAR6ENH` 两条 = 副边 AC 电阻 vs 集成漏感。
8. **`source_kind` 归类口径（锚定原则）**：数值的参照基准是**实测**（含“仿真/解析 vs 实测”的偏差）→ `PAPER_EXPERIMENT`；参照基准是**仿真/FEA**（解析 vs FEA 或 FEA 预测）→ `PAPER_SIMULATION`；显式公式算例 → `ENGINEERING_TECHNICAL_GUIDE_CALCULATION`。据此：`taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` 的 21% 是 2D FEA 相对实测 PCB 原型的误差，归 `PAPER_EXPERIMENT`（若按“被评估对象是仿真”归入仿真，则 v016 为实测 2 / 仿真 7 / 计算 1，见 §4 注）；`hu2001...analytic_rac_error_23pct` 是解析式 vs FEA，归 `PAPER_SIMULATION`；`mukherjee2021...predicted_55w` 文中无实测损耗数字、只有“预测与实验一致”的表述，归 `PAPER_SIMULATION` 并写入 `scope_limits`。
9. **只读合规**：Zotero 库与 PDF 均未修改；PDF 仅用 PyMuPDF 只读打开核对，未复制进仓库，生成用脚本与局部裁剪图仅保存在 `<TEMP>`；每条 `pdf_sha256`（16 位前缀）均与实际文件 SHA-256 及 manifest 核对一致（10/10）；10/10 条 quote 在指定页归一化文本中回查为连续子串。无全文/整表/整段复制。

## 2. 入表条目清单（10 条；7 篇新来源 + 1 篇同源独立量）

| # | case_id | 独立量 `quantity` | 主题 `topic` | 数值（原文 → SI） | 关键工况 | 来源（DOI / Zotero key / PDF 页·表） | 证据类型 `source_kind` | 可验证什么 |
|---:|---|---|---|---|---|---|---|---|
| 1 | `lin2026_asym_leakage_measured_600khz` | `leakage_inductance_measured_positive_half_cycle_asymmetric_assembly_600khz` | `leakage_inductance` | 1.8 µH → 1.8e-6 H（同测负半周 1.6 µH） | 600 kHz；380→12 V 同步整流 LLC，250 W；PC200 EE22/12/16；4 层 1.6 mm PCB；16:1 中心抽头；1 mm 气隙；Fig. 5c 非对称装配 | `10.3390/en19020382`；`N4YUXSXM` / `7U32RTMK` p.13（§5.1 / Fig. 16） | `PAPER_EXPERIMENT` | 非对称装配下正/负半周漏感实测不对称（1.8 vs 1.6 µH） |
| 2 | `hu2001_planar_inductor_rac_fea_1mhz` | `AC_resistance_planar_PCB_inductor_finite_element_1MHz` | `planar_winding_ac_resistance` | 0.655 mΩ → 6.55e-4 Ω（FEA；同页 Rdc 0.345、quick 0.80、闭式 0.738 / 0.667 mΩ） | 1 MHz；单匝 PCB 100 nH；0.5 mm 基板；0.06 mm 气隙；导体 1.51 趋肤深度厚；5→1 V、7 A DC、8 A 纹波 | `10.1109/63.931082`；`YBEUK3DS` / `RZ5BKKIK` p.8（§IV 设计例，印刷页 564） | `PAPER_SIMULATION` | 单匝平面 PCB 电感 1 MHz FEA AC 电阻及有气隙边缘磁通量级 |
| 3 | `hu2001_planar_inductor_analytic_rac_error_23pct` | `quick_analytic_AC_resistance_relative_error_vs_FEA_percent` | `ac_resistance_model_deviation` | 23 % → 0.23（quick；闭式 2%–13%） | 同 #2（1 MHz，100 nH，FEA 基准 0.655 mΩ，0.06 mm 气隙） | 同上 p.8 | `PAPER_SIMULATION` | 简化 / 闭式解析式相对 FEA 的偏差幅度（约 23% / 2%–13%） |
| 4 | `mensouri2025_matrix_secondary_rac_fea_300khz` | `secondary_winding_AC_resistance_interleaved_five_leg_matrix_FEA_300khz` | `planar_winding_ac_resistance` | 0.2 mΩ → 2e-4 Ω（分离绕组 0.5 mΩ；绕组损耗 2.99→1.79 W；磁芯损耗 22.23→25.99 W） | 300 kHz；五柱矩阵磁芯 N49；10:1；270 V RMS / 0.5 Ω；绕组厚 0.105 mm、宽 10 mm；中柱气隙 0.5 mm；Altair Flux 3D | `10.1109/gpecom65896.2025.11061939`；`3QAR6ENH` / `Q25XKDU4` p.6 Table III | `PAPER_SIMULATION` | 五柱集成漏感矩阵变压器交错前/后副边 AC 电阻（FEA） |
| 5 | `mensouri2025_matrix_integrated_leakage_fea_15p33uh` | `primary_leakage_inductance_integrated_five_leg_matrix_FEA_optimized_core` | `leakage_inductance` | 15.33 µH → 1.533e-5 H（优化前交错基线 4.95 µH） | 300 kHz；N49 五柱；10:1；优化后绕组宽 7 mm、中柱气隙 0.35 mm；磁芯损耗 −24%；Altair Flux 3D | 同上 p.6（Fig. 13/14；p.5 气隙 0.4–0.5 mm 基线） | `PAPER_SIMULATION` | 五柱矩阵变压器集成漏感的 FEA 目标值（15 µH 量级） |
| 6 | `prakash2026_planar_secondary_winding_loss_simulated_12p2w` | `secondary_PCB_winding_loss_simulated_at_100degC` | `winding_loss`（新） | 12.2 W → 12.2 W（同页端接损耗仿真约 18 W；仅副边 PCB 绕组） | 615 kHz；6 kW、800→50 V LLC DCX；8 层 PCB 四原边串联、四副边并联交错；绕组 100 °C；DMR59；双 EI 合并四柱 | `10.1109/APEC51134.2026.11517167`；`YY66EZPY` / `XLDNN8C7` p.6 | `PAPER_SIMULATION` | 6 kW 平面变压器副边 PCB 绕组损耗仿真基准（端接损耗另计） |
| 7 | `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` | `2D_FEA_copper_loss_relative_error_vs_measurement_at_5MHz_percent` | `ac_resistance_model_deviation` | 21 % → 0.21（原文 “more than 21% at 5MHz”；3D <5%，f<6 MHz） | 5 MHz；4 匝 2 层 PCB，35 µm 铜，3 mm 线宽，无磁芯；HP4294 实测 1 kHz–30 MHz（有效约 ≤8 MHz）；2D mesh ~10 µm / 3D 60 µm | `10.1049/iet-pel.2017.0086`；`VUQRYNC6` / `APBKTUNI` p.14（Fig. 8b；p.8、p.10、p.12） | `PAPER_EXPERIMENT`（实测锚定的 2D FEA 偏差） | 2D FEA 对 PCB 平面绕组高频铜损的低估/误差量级（对 2D AC 探针的边界警示） |
| 8 | `souza2026_ptb_max_temperature_measured_operating_65p2c` | `maximum_core_temperature_measured_PT-B_operating_approx350V_84W` | `planar_transformer_thermal` | 65.2 °C → 65.2 °C（Tamb 27 °C，整理者算温升 38.2 K；总损耗 10.4 W） | ~352.6 V 输入 / 83.9 W 输出，160 kHz，占空比 23%，48 V，效率 88.93%；PT-B；Tamb 27 °C | `10.18618/rep.e202623`；`W9A845LJ` / `MXHU3GPB` p.9 Table 7（同文 v015 两行在 p.7） | `PAPER_EXPERIMENT` | 平面变压器运行工况下实测最高（磁芯）温度及变换器级总损耗 |
| 9 | `mukherjee2021_mv_planar_transformer_loss_predicted_55w` | `transformer_total_loss_predicted_3D_FEM_and_iGSE_at_200khz` | `transformer_loss`（新） | 55 W → 55 W（磁芯 15 W + 导通 40 W） | 200 kHz；7.5 kW 三相模块，1000 V dc，1:1，30:30 匝，12 层，2 oz，EILP 102，5 mil RF775 聚酰亚胺，有气隙 | 无 DOI；`NSASLEZA` / `Y6H9BNCY` p.9（报告页 6；Table I 见 p.6） | `PAPER_SIMULATION` | 中压隔离平面变压器总损耗预测（3D FEM 阻抗矩阵 + iGSE/Dowell），作者称与实验一致 |
| 10 | `siemens2022_via_barrel_dc_resistance_calc_3p47mohm` | `via_barrel_DC_resistance_calculated_8mil_drill_0p7mil_plating_82mil_board` | `via_dc_resistance`（新） | 3.47 mΩ → 3.47e-3 Ω（整理者复算 3.467 mΩ；另 30 mil/2 oz/3 mil 例 8.8 µΩ；88.4 mil 例 3.737 mΩ） | DC；8 mil 钻孔，0.7 mil（0.5 oz）镀铜，82 mil 板厚，ρCu = 1.724e-8 Ω·m | 无 DOI；`YH3S72YV` / `MFTZAIJE` p.3（公式 p.2–3；另见 p.4–5） | `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` | 单过孔铜筒 DC 电阻公式直接复算（与 PM-DOS 桶电阻解析 R_b 同型） |

### 2.1 逐条说明（工况 / 证据 / 限制）

#### 1) `lin2026_asym_leakage_measured_600khz`（Lin 等，Energies 2026，CC BY 4.0）
- **数值**：p.13 §5.1：采用 Fig. 5c 装配（E 磁芯—气隙—绕组—E 磁芯）且 Ll 直接作为谐振电感时，在 600 kHz 测得正/负半周漏感 **1.8 µH / 1.6 µH**；入表值 1.8 µH（正半周）。
- **工况**：p.12 Table 4：磁芯 PC200EE22/12/16，Vin 380 V，Vout 12 V，fs 600 kHz，Cr 33 nF，气隙 lg 1 mm；p.4 Table 1：TDK PC200 EE 22/12/16，lc 65 mm，Bs 530 mT，µr 800，Ac 79 mm²，窗口高 7 mm；p.6：4 层 FR4 PCB 总高 1.6 mm，副边正/负半周各 1 匝分置 L1/L4，原边分两段各 8 匝串联置于 L2/L3（16:1 中心抽头）；p.3：380 V–12 V 半桥 LLC；p.13：重载 250 W（轻载 50 W）。p.11 测量条件：阻抗分析仪（型号未述）、副边短路、输出滤波电容在路；同页 FEA 在 500 kHz、顶层紧贴磁芯；p.10 Table 3 一维解析给出高电流区 |Ll+−Ll−| 约 0.2 µH。
- **可验证**：中心抽头平面变压器在非对称装配（绕组偏向一侧磁柱）时正/负半周漏感不相等，可用于检验漏感对绕组在窗口内垂直位置/气隙边界敏感性的模型或 3-D FEA。
- **限制 / 注意**：单原型、单频点（600 kHz）测量；**论文未报告铜厚、线宽、铜重与测量温度**；数值绑定 Fig. 5c 非对称装配，不是通用漏感；Fig. 13 的 400 kHz / 1 MHz 五种装配曲线未数字化；本条目 `notes` 记录 1.8/1.6 µH 与 1D 解析 0.2 µH 差值，但不将其当作基准值。

#### 2) `hu2001_planar_inductor_rac_fea_1mhz`（Hu & Sullivan，IEEE TPEL 2001）
- **数值**：p.8（印刷页 564，§IV 设计例）：100 nH 单匝 PCB 平面电感，FEA 得 AC 电阻 **0.655 mΩ**（入表值 0.655 mΩ）。同页：DC 电阻 0.345 mΩ；式 (9) 快速估算 0.80 mΩ（误差 23%）；式 (3) 不含气隙计入 s 时 0.738 mΩ（误差 13%）；含气隙计入 s 时 0.667 mΩ（误差 1.8%）。PDF 文本层在 “0.655 m 、” 处丢失 Ω 字形，quote 逐字来自文本层；渲染印刷页为 “0.655 mΩ”。
- **工况**：p.7–8：VRM 设计例，1 MHz 开关，5 V 输入 / 1 V 输出，100 nH，7 A DC、8 A 峰峰值纹波（3–11 A）；单匝走线制作在 0.5 mm 厚 PCB 基板上；铁氧体磁芯围住板子，两半磁芯留 0.06 mm 小气隙以得到 100 nH；导体厚度为 1.51 个趋肤深度。p.8 另述单段周期准分布气隙仿真的适用性（Table I 误差来源分解）。
- **可验证**：单匝平面 PCB 电感在 1 MHz、有 0.06 mm 集中气隙（边缘磁通显著）下的 FEA AC 电阻量级；可用于检验含气隙边缘磁通/准分布气隙的 2-D 模型。
- **限制 / 注意**：**仅 FEA，非实测**；设计例中走线宽度、铜电导率与磁芯牌号/型号在正文未给出数值（只在图 15 中）；是单层单匝电感，不是多层平面变压器；论文的设计规则（间隙/节距比）只适用于大于一个趋肤深度的单层绕组。

#### 3) `hu2001_planar_inductor_analytic_rac_error_23pct`（Hu & Sullivan，2001）
- **数值**：p.8：简化公式 (9) 的快速估算相对 FEA 约 **23%** 误差（0.80 mΩ vs 0.655 mΩ）；更仔细的闭式 (3) 误差 **2%–13%**（0.738 mΩ 不含气隙 / 0.667 mΩ 含气隙，对应 13% / 1.8%）。整理者算：0.80/0.655 = 1.221（+22.1%）；0.738/0.655 = 1.127（+12.7%）；0.667/0.655 = 1.018（+1.8%）。
- **工况**：同 #2（1 MHz，100 nH，0.5 mm PCB 基板，0.06 mm 气隙，导体 1.51 趋肤深度厚，7 A DC / 3–11 A 纹波）。
- **可验证**：含气隙平面绕组 AC 电阻的解析近似误差幅度，以及“气隙是否计入间距参数 s”对闭式结果的影响（13% vs 1.8%）。
- **限制 / 注意**：**解析 vs FEA 的偏差，不是实测验证**；23% 原文为 “about 23%” 的约数；闭环 2%–13% 依赖气隙在参数 s 中的定义；走线宽度/电导率/磁芯细节未数值化；不能作为通用误差上界。

#### 4) `mensouri2025_matrix_secondary_rac_fea_300khz`（Mensouri 等，IEEE GPECOM 2025，HAL 开放存档）
- **数值**：p.6 Table III：分离绕组（separate winding）磁芯损耗 22.23 W、绕组损耗 2.99 W、Rac 0.5 mΩ；交错绕组（interleaved winding）磁芯损耗 25.99 W、绕组损耗 1.79 W、**Rac 0.2 mΩ**（入表值）。p.5–6 正文：交错使绕组损耗降低 40%、副边 AC 电阻降低 60%；但磁芯损耗由 22.23 W 升至 25.99 W（整理者算 +16.9%）。
- **工况**：p.2 Table I：面向 DAB 270 V/28 V 的矩阵变压器，变比 10，工作频率 300 kHz，原边最大电压 320 V、最大 RMS 电流 11 A，目标原边漏感 15 µH；p.3 Table II：N49 铁氧体，300 kHz，变比 10，绕组宽 10 mm、厚 0.105 mm，中央气隙 0.5 mm；原边串联、副边并联，五柱磁芯（四绕线柱 + 中央漏感柱）；270 V RMS 原边、0.5 Ω 负载；p.4：Altair Flux 3D FEA，磁芯损耗用 Steinmetz 积分，绕组损耗 R_AC·I²。
- **可验证**：五柱矩阵变压器交错前/后副边绕组的 AC 电阻与绕组损耗 FEA 对比，可作为 3-D FEA 或矩阵变压器绕组优化基准。
- **限制 / 注意**：**仅 FEA**（Altair Flux 3D），论文无硬件样机/实测；五柱集成漏感矩阵磁芯不是常规两柱平面变压器；单一工况点（300 kHz、270 V RMS、0.5 Ω）；表中 Rac 按正文为副边绕组；温度未报告。

#### 5) `mensouri2025_matrix_integrated_leakage_fea_15p33uh`（Mensouri 等，2025）
- **数值**：p.6：优化磁芯尺寸后（Fig. 13：柱径增大、柱高降低、绕组宽 7 mm、中央气隙 0.35 mm），FEA 得磁芯损耗降低 24%、**集成漏感 15.33 µH**（入表值 15.33 µH）。p.5：分离绕组基线在中央气隙 0.4–0.5 mm 时可达目标 15 µH；p.6：交错基线（Fig. 12）电感为 4.95 µH。
- **工况**：p.2 Table I：DAB 270 V/28 V，变比 10，300 kHz，目标原边漏感 15 µH，P 约 1 kW；p.3–4：Altair Flux 3D FEA，短路阻抗法提取 Lkp，Steinmetz 磁芯损耗。
- **可验证**：五柱矩阵变压器通过中央柱气隙/柱尺寸调节集成漏感至 15 µH 量级的 FEA 结果。
- **限制 / 注意**：**仅 FEA，无样机实测**；15.33 µH 绑定特定优化五柱几何，完整尺寸只在 Fig. 13（未列表）；温度未报告；非传统平面变压器。

#### 6) `prakash2026_planar_secondary_winding_loss_simulated_12p2w`（Prakash & Li，IEEE APEC 2026）
- **数值**：p.6：“The simulations result in a total secondary winding loss of 12.2 W at a winding temperature of 100 °C.”（入表值 12.2 W）；同页：“The total simulated termination loss under these conditions is approximately 18 W at a winding temperature of 100 °C.”（端接损耗约 18 W，未计入 12.2 W）。
- **工况**：p.5–6：两个 EI 磁芯合并为一个四柱磁芯（中柱省去），8 层 PCB，四层原边串联、四层副边经 SR 端接过孔阵列并联，原/副边完全交错，气隙位于叠层中面；p.7 Table II：输入 800 V、输出 50 V、额定 6 kW、工作频率 615 kHz、DMEGC DMR59；Table II 记 Lm/Lr = 13 µH / 70 nH，而 p.7 正文称实测 Lm = 13 µH、Lr = 85 nH（原文前后不一致，`notes`/`scope_limits` 均记录）。
- **可验证**：6 kW、800 V/50 V LLC DCX 的平面变压器副边 PCB 绕组损耗仿真量级（12.2 W）及端接损耗（约 18 W），可用于系统损耗预算/3-D 绕组损耗模型量级对照。
- **限制 / 注意**：**仅仿真**，论文无实测绕组损耗/损耗分解表；12.2 W 仅覆盖副边 PCB 绕组（不含端接 ~18 W、不含磁芯损耗）；单设计点（615 kHz、100 °C 绕组温度）；铜厚与逐层线宽/版图正文未列；p.7 Lr 85 nH 与 Table II 70 nH 矛盾。

#### 7) `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz`（Taylor 等，IET Power Electronics 2017，HAL 存档稿）
- **数值**：p.14 讨论第 2 条：“3D modeling of PCB enables to compute copper losses precisely (ϵr < 5% for f < 6MHz). Same computation with 2D models can reach more than 21% at 5MHz.” 入表值 **21%**（原文为 “more than 21%” 的下界式表述）。p.10：4 匝 2 层 PCB 上用 HP4294 阻抗分析仪测 1 kHz–30 MHz，100 kHz–30 MHz 间 2D 仿真低估电阻，铜损计算误差约 10%；p.12：含磁芯 4 匝平面电感 2D vs 3D 在 4 MHz 前差 5%–10%；p.16：有磁性材料时 2D vs 3D 差异 <5%。
- **工况**：p.8：2/4/8 匝双层 PCB，铜厚 ht = 35 µm，线宽分别 7 / 3 / 1.5 mm（4 匝为 3 mm）；实测对象为 4 匝 2 层 PCB 原型（无磁芯）；电感仿真用理想无损双 E32/6/20 3F3 磁芯；p.9：1 A rms 正弦；p.12：3D 网格 60 µm、2D 约 10 µm；p.10–12：测量受寄生电容（约 80 MHz 谐振附近）限制，有效范围约 ≤8 MHz。
- **可验证**：2D FEA 在无磁芯 PCB 平面绕组高频（5 MHz）铜损上相对实测可低估 >21%，而 3D FEA 在 f<6 MHz 误差 <5%；对当前 FEMM 2-D AC 探针（仅单箔 10×0.5 mm、0/100/400 kHz 验证）是重要的外推边界警示。
- **限制 / 注意**：21% 是相对误差曲线（Fig. 8b）支持的近似上界式表述，**不是单点表格实测值**；实测对象为无磁芯 4 匝 2 层 35 µm PCB；测量仅有效到约 8 MHz；FEA 为频域小信号、不含磁芯损耗；单原型；不能当作通用误差界。

#### 8) `souza2026_ptb_max_temperature_measured_operating_65p2c`（Souza 等，Eletrônica de Potência 2026；同 v015 来源的独立量）
- **数值**：p.9 Table 7：列 PT-A / PT-B / PT-B*；Total Losses [W] = 11.6 / 10.4 / 10.2；Tamb = 28.0 / 27.0 / 25.0 °C；Tmax = 77.8 / **65.2** / 59.0 °C（入表值 PT-B 65.2 °C）。表头把 Tmax 误标为 “Environmental temperature”，p.9 正文明确 PT-A 最高磁芯温度 77.8 °C、PT-B 最高温度 65.2 °C、PT-B* 最低 59.0 °C。整理者算 PT-B 温升 = 65.2 − 27.0 = 38.2 K。
- **工况**：p.8：变换器开关频率 160 kHz、占空比 23%、输入 350 V、输出 48 V / 84 W；p.9 Table 7 PT-B 列：Vin 352.6 V、Pin 94.3 W、Po 83.9 W、效率 88.93%、总损耗 10.4 W、Tamb 27.0 °C；PT-B 为 P-S-S-P 交错垂直对齐原型（EI38、4 层 PCB、18:6、0.178 mm 气隙，几何详见 v015 #1/#2）。
- **可验证**：平面变压器在约 350 V / 84 W 实际变换器运行点的实测最高（磁芯）温度 65.2 °C（Tamb 27 °C）及变换器级总损耗 10.4 W；可与 v015 同文小信号 160 kHz 电阻/漏感联合使用，形成“小信号寄生参数—运行温升/损耗”对照。
- **限制 / 注意**：Table 7 表头误标 Tmax（正文明确为磁芯/最高温度）；热电偶位置/方法未详述；每个原型单工况点；总损耗 10.4 W 为变换器输入减输出（含开关等），未分解磁芯/绕组；与 v015 两条为同一批三只原型但物理量/页码/工况不同（独立量）；不能作为热模型验证。

#### 9) `mukherjee2021_mv_planar_transformer_loss_predicted_55w`（Mukherjee 等，NREL/APEC 2021 预印本）
- **数值**：p.9（报告页 6）：“Predicted transformer loss of approximately 55 W per transformer, with 7.5 kW three phase power processed by the converter module, is consistent with the experimental results. Out of a total loss of 55 W, 15 W is the core loss and 40 W is the conduction loss.” 入表值 55 W（预测总损耗；磁芯 15 W + 导通 40 W）。
- **工况**：p.6 Table I：P 7.5 kW，VDC,link 1000 V，n = 1，fsw 200 kHz，EILP 102 磁芯，原边 30 匝，2 oz 铜，12 层（5 匝/层）；p.6：磁芯损耗用 iGSE、交流绕组损耗用 Dowell 方程计至 11 次谐波，并对工频周期平均；p.6–7：用 Ansys Maxwell 3D 涡流仿真提取 200 kHz 阻抗矩阵（加气隙后 Eq. 2 自阻约 4.44 Ω）；p.7：5 mil Panasonic Felios RF775 聚酰亚胺（7 kV/mil），为 ZVS 引入气隙增加绕组损耗；p.8–9：7.5 kW 三相 dc–ac 模块、97% 效率、1000 V 直流母线；26 kV hipot 隔离。
- **可验证**：12 层 30:30 匝 2 oz、EILP 102 的中压隔离平面变压器在 200 kHz、7.5 kW 下的变压器级总损耗预测值（55 W，磁芯 15 W + 导通 40 W），可作高功率平面变压器损耗量级/模型对照。
- **限制 / 注意**：**论文没有给出实测损耗数字**，“consistent with the experimental results” 是作者对预测值与实验一致性的陈述；本条目按仿真预测归类为 `PAPER_SIMULATION`；55 W 为每个变压器、工频周期平均；中压隔离专用设计（5 mil 聚酰亚胺、有气隙）；绕组温度未报告；为 NREL 会议预印本（NREL/CP-5D00-79583），非最终 IEEE 排版版。

#### 10) `siemens2022_via_barrel_dc_resistance_calc_3p47mohm`（Siemens 白皮书，2022）
- **数值**：p.3：8 mil 钻孔、1/2 oz（0.7 mil）镀铜、贯穿 82 mil 板的过孔，“the resistance of that via would be **3.47 mΩ** end to end.”（入表值 3.47 mΩ）。p.2–3 公式：R = ρ·L / [π(d/2)² − π((d − 2t)/2)²]，铜电阻率 1.724e-8 Ω·m（p.2）。整理者复算：r_o = 4 mil = 0.1016 mm，r_i = (8 − 2×0.7)/2 = 3.3 mil = 0.08382 mm，A = π(r_o² − r_i²) = 0.010354 mm² = 1.0354e-8 m²，L = 82 mil = 2.0828 mm，R = 1.724e-8 × 0.0020828 / 1.0354e-8 = 3.467e-3 Ω，与 3.47 mΩ 相差 0.09%。
- **同页/他页延伸**：p.3：30 mil 钻孔、2 oz（2.7 mil）镀铜、3 mil 孔长（平面间距 3 mil）时每孔 8.8 µΩ（0.0088 mΩ）；p.5：同样 8 mil 钻孔 / 0.7 mil 镀铜但孔长 88.4 mil 时为 3.737 mΩ（整理者复算 3.738 mΩ）；p.3–4：92.1 mil 板中 5×5 短粗过孔阵列（30 mil、2 oz、孔长 3 mil）DC Drop 仿真显示各孔电流从 9.7 A 到 0.003 A，说明当孔电阻远小于平面方块电阻时位置主导均流；p.5：5×5 细长孔阵列（8 mil、0.7 mil、88.4 mil）电流较均匀，2.691 A 到 1.611 A。
- **可验证**：单过孔铜筒 DC 电阻解析公式（输入孔径、镀铜厚、板厚、电阻率全部显式），可直接与 PM-DOS 的过孔桶电阻解析 R_b 及 FEMM 耦合桶模型对照；同时提供“孔电阻 vs 平面电阻主导均流”的定性/直流量级参考。
- **限制 / 注意**：**厂商白皮书（Siemens Digital Industries Software，2022），非同行评审**；3.47 mΩ 是解析公式计算而非实测或 FEA；假设纯铜、均匀电流密度、直圆柱桶、无焊盘/铜平面扩散、无趋肤/邻近效应、无温度依赖；对象是通用 PDN 过孔而非平面变压器绕组；5×5 阵列均流为 DC 仿真，不是热/高频结果。

## 3. 未入表候选及原因（本次已回原页核对）

| # | 来源（Zotero key / attachment / 页） | 已核对内容 | 未入表原因 |
|---|---|---|---|
| N1 | `6HYYMU4M` / `5WZHEZ8L` p.1、p.3 Table I、p.7–9（Fu 等，CPSS TPEA 2026，`10.24295/cpsstpea.2026.00021`） | 双层 2D 电磁仿真法：EE28/PC95 磁芯、14 匝 0.6 mm 圆线、1.8 mm 气隙，以及分布气隙/EC2834 变体；摘要称 10 kHz–1 MHz 相对实测偏差 <5%；p.8：传统 2D 在 f>0.1 MHz 相对误差 >5%，所提双 2D 最大 <5%，无磁势补偿的双 2D 在 100 kHz–1 MHz 误差 >20%；p.9：EC2834 案例；Table III 给出 2D/双 2D/3D 时间与网格数 | 研究对象为**单层圆线电感**（EE28/EC2834，0.6 mm 圆线；另有 0.065 mm 铜箔等效气隙），不是 PCB 平面变压器；已满 10 条；可作后续 `ac_resistance_model_deviation`（FEM 2D 偏差）候选，但需将其与平面 PCB 对象区分 |
| N2 | `L748KA9Q` / `LHRGSIHV` p.7、p.9（Luo 等，IEEE TPEL 2026，`10.1109/TPEL.2026.3750899`） | p.7：200 个不同磁芯窗口/气隙/绕组几何上，DFS 解析涡流损耗法相对 2D FEM 的误差“generally below 30%”，Spearman 0.993；10% 膝点频率偏差可致 21% 损耗偏差；p.9：8 层 PCB 平面变压器实测 Rac 与 3D FEM 对比仅在 Fig. 14 曲线，正文只作定性“100 kHz 一致、高频差归于 ~1 MHz 谐振” | 可入表的数字只有模型对模型的宽泛误差界（<30%），不是平面变压器实测/单点绝对基准；实测 Rac 只在曲线中，未数字化 → 不入表；可作后续模型偏差候选 |
| N3 | `FHFI3WJ4` / `V865A6LV`（Wu 等，IEEJ JIA 2024，`10.1541/ieejjia.23009691`）与 `IQM83K9V` / `HVBKFDAI`（Wu 等，IEEJ JIA 2023，`10.1541/ieejjia.22007452`） | Hybrid Dowell + ANN 泄漏电感建模：p.4–5 称 HDANN 预测漏感误差 <20%（“one third conditions in high resolution data (66754/99800)” 原文数字自相矛盾）、HDM 误差更大；对比对象是通用变压器（圆线/利兹线，非 PCB 平面变压器）的 3D FEM 漏感 | 非平面/PCB 绕组对象；误差是统计百分比而非某具体工况的可复算单点；原文 66754/99800 ≠ 1/3，不能直接作为干净基准 → 不入表 |
| N4 | `3WZQ5JVS` / `MGU8PLU4` p.1、p.8–9（Xu 等，IEEE TPEL 2025，`10.1109/TPEL.2025.3591449`） | 1 MHz 三端口 RDCX 平面变压器 PCB 绕组排布；250 V 输出满载效率 +0.6%、绕组损耗相对 FEA 降低 26%（3D FEA）；核心损耗用差损法实验测得 | p.1/p.9 只有相对百分比（26%/+0.6%），绝对绕组损耗/损耗分解只出现在 Fig. 19/20 图中，无数字表格；不适合作为单点基准 → 不入表 |
| N5 | `SWREKLR8` / `M2S28VI2` p.9–11（Electronics 2026，`10.3390/electronics15112392`） | 2 MHz 2D FEA（Maxwell Eddy Current）对比 GA 优化前后：3:2 案例 Hmax 1302.3→574.4 A/m（−55.9%），Jmax 3.52→1.34×10⁷ A/m²；26 层 9:2 案例 Hmax 2517.8→500.5 A/m（−80.1%），Jmax 4.82→1.22×10⁷ A/m² | 结果只有磁场/电流密度峰值与相对降幅，无 AC 电阻、漏感或损耗绝对值；纯 2D FEA 无样机实测 → 不入表 |
| N6 | `T6G5PKQZ` / `UYY4BGIY` p.8 Table、p.13–14（Holguín 等，Electronics 2021，`10.3390/electronics10141683`） | p.8：5 个近气隙圆导线位置（A–E），500 kHz 时解析 vs FEA 等效电阻：5.50/5.75（−4.35%）、3.94/4.19（−5.97%）、4.02/4.31（−6.73%）、3.52/4.00（−12.00%）、4.49/4.74（−5.27%）；p.14 Table 4：T1–T3 回扫变压器实测 vs 计算绕组损耗（0.62/0.60 W 等） | 对象为圆导线/绕线回扫变压器（RM8/I、RM10 磁芯），非 PCB 平面绕组 → 不入表；可作圆线气隙 fringing 解析偏差的独立候选 |
| N7 | `Q48MY5AI` / `JTTMQ54K` p.6（TI 技术文章 SSZTD94，2025） | 1 MHz、1 kW LLC 平面变压器：式 (4) 绕组损耗与 Ansys 瞬态 FEA 匹配“within 1%” | 仅相对误差 1%，正文无绝对绕组损耗/Rac 数值表；厂商技术文章非同行评审 → 不入表（与 v015 N8 结论一致） |
| N8 | `W9A845LJ` / `MXHU3GPB` p.7 Table 5 | 同文 160 kHz 实测原边/副边 AC/DC 电阻与漏感（PT-B 的 1.42 Ω / 1.98 µH 等） | 与 v015 #1/#2 **同来源同工况**，按去重规则不得重复入表；仅采用 p.9 Table 7 运行工况最高温度作为独立量（本版 #8） |
| N9 | `BQ8SJ58K` / `VD3G3ZSS` p.8 Table II | 原边折算短路电阻实测（10:1/2、6 层：理想 0.56 Ω、d=20 mil 0.91 Ω、d=100 mil 1 Ω、EIC 0.72 Ω 等） | v015 §3 N4 已列：实验正文/图注未给测量频率，且注明含短路线电阻 → 不入表 |
| N10 | `D3PFZ8C3` / `X9FS8BFE` p.15–16 Table II | 每只 DPAK 2.8 W、16 只、红外热像测壳温与 top-case-ambient 热阻 | 表格为图像化，PDF 文本层未可靠提取；v015 N11 已列，本次未做图像数字化 → 不入表 |
| N11 | `W9A845LJ` 的 p.9 结论句；`A3VCNXTS` / `33QPDV43` p.7；`PJXQQZNW` / `E9HZ68IE` p.9–16；`WK5CG3WL` / `UR4SIDAI` p.8–9 | 分别为与 p.7 矛盾的 “leakage deviations below 1%”；并联箔式绕组 Rac 只给 Fig. 13 曲线且 Table 1/2 为图像；平面变压器 Rac/Lac 实测只在 Fig. 16/18/21 曲线；带气隙箔式电感实测只在 Fig. 8 曲线 | 无数字表格/正文单点数值或原文自相矛盾；v014/v015 已记录，本次不重复列，也不数字化 → 不入表 |
| N12 | `8EFCIQTH` / `22FW3MBR`；`KJD5DU6C` / `W53XTRKI`；`YH3S72YV` / `MFTZAIJE` p.5 3.737 mΩ 与 p.3 8.8 µΩ | 前两者为变换器级效率/壳温/损耗图，无独立变压器损耗/热阻数字表；后者为同一白皮书的第二个过孔算例 | 前两者为变换器级或图线指标；后者与 #10 同源同物理量（过孔 DC 电阻），已把 8.8 µΩ / 3.737 mΩ 写入 #10 的 `conditions`/`notes`，不再拆成重复 entry |

> 说明：上述候选页均已只读打开原 PDF 核对（部分页面用文本层检索 + 原页文本阅读；`YBEUK3DS` p.8 另做了局部渲染裁剪图核对 Ω 字形）；未入表不等于无价值。OA 类摘录（`oa_benchmark_extracts_v015.jsonl` 等）由其他交付线负责，本文件未使用、未修改这些文件。

## 4. 与 v014 + v015 合并统计（仅合并三份人工整理文件）

- **总数**：v014 10 条 + v015 10 条 + v016 10 条 = **30 条**；来源为 **23 篇不同文献/文档**（v014 8、v015 8、v016 8；v016 新增 7 篇来源，另 1 篇 `W9A845LJ` 与 v015 共用但物理量/工况独立）。**去重后 16 个 DOI**（v014 6、v015 5、v016 6，交集仅 `10.18618/rep.e202623`）+ **7 篇无 DOI 文档**（v014 2：Fineline、Dixon；v015 3：Ferroxcube、Power Integrations、TI AN-2020；v016 2：NREL 预印本 `NSASLEZA`、Siemens 白皮书 `YH3S72YV`）。`case_id` 重叠 0；`(DOI, value_si, unit_si)` 重叠 0；`(zotero_key, attachment_key, quantity)` 重叠 0。
- **按主题**（v014 / v015 / v016 / 合并 / 合并占比）：

| 主题 `topic` | v014 | v015 | v016 | 合并 | 合并占比 | 说明 |
|---|---:|---:|---:|---:|---:|---|
| `planar_winding_ac_resistance` 平面绕组 AC 电阻 | 3 | 3 | 2 | **8** | 26.7% | v016 增 Hu 2001 单匝 PCB 电感 FEA 0.655 mΩ、Mensouri 2025 五柱矩阵副边 FEA 0.2 mΩ |
| `ac_resistance_model_deviation` 模型偏差 | 1 | 0 | 2 | **3** | 10.0% | v016 增 Hu 2001 解析 vs FEA 23%（闭式 2%–13%）、Taylor 2017 2D FEA vs 实测 21%@5 MHz |
| `dowell_model_deviation` Dowell 偏差 | 1 | 0 | 0 | **1** | 3.3% | Shen 2026 利兹线 6%（非 PCB 箔） |
| `leakage_inductance` 漏感 | 0 | 2 | 2 | **4** | 13.3% | v016 增 Lin 2026 实测非对称 1.8 µH、Mensouri 2025 FEA 集成 15.33 µH |
| `converter_loss` 变换器总损耗 | 0 | 1 | 0 | **1** | 3.3% | Sanusi 2025 实测 59.8 W（含开关） |
| `winding_loss` 平面绕组损益（新） | 0 | 0 | 1 | **1** | 3.3% | v016 新增主题：Prakash 2026 副边 PCB 绕组仿真 12.2 W |
| `transformer_loss` 变压器总损耗（新） | 0 | 0 | 1 | **1** | 3.3% | v016 新增主题：Mukherjee 2021 中压平面变压器预测 55 W（磁芯 15 + 导通 40） |
| `planar_transformer_thermal` 平面变压器温升/热模型 | 0 | 3 | 1 | **4** | 13.3% | v016 增 Souza 2026 PT-B 运行最高温度 65.2 °C（温升 38.2 K） |
| `via_ac_resistance` 过孔 AC 电阻 | 2 | 0 | 0 | **2** | 6.7% | Ranjram 2019 两条 2D 仿真 |
| `via_thermal` 过孔热阻 | 2 | 1 | 0 | **3** | 10.0% | Shen 2020 最优孔径、Fineline 193 K/W、TI 261 K/W |
| `via_dc_resistance` 过孔 DC 电阻（新） | 0 | 0 | 1 | **1** | 3.3% | v016 新增主题：Siemens 2022 过孔桶电阻 3.47 mΩ 解析算例 |
| `core_loss` 磁芯损耗 | 1 | 0 | 0 | **1** | 3.3% | Dixon 3F35 单点 |
| **合计** | **10** | **10** | **10** | **30** | **100%** | |

- **按证据类型 / 实测 vs 仿真比例**：

| `source_kind` | v014 | v015 | v016 | 合并 | 归并口径 | 合并占比 |
|---|---:|---:|---:|---:|---|---:|
| `PAPER_EXPERIMENT` | 3 | 4 | 3 | **10** | 实测/实测锚定（论文实验） | 33.3% |
| `ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT` | 0 | 1 | 0 | **1** | 实测（厂商指南热电偶） | 3.3% |
| `MANUFACTURER_DESIGN_REPORT_MEASUREMENT` | 0 | 1 | 0 | **1** | 实测（厂商参考设计报告） | 3.3% |
| `PAPER_SIMULATION` | 4 | 3 | 6 | **13** | 仿真/预测（含 FEM/3D，及解析 vs FEA） | 43.3% |
| `PAPER_ANALYTICAL_MODEL` | 1 | 0 | 0 | **1** | 解析模型 | 3.3% |
| `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` | 1 | 1 | 1 | **3** | 工程解析计算 | 10.0% |
| `ENGINEERING_PRESENTATION` | 1 | 0 | 0 | **1** | 工程演示（读曲线） | 3.3% |
| **合计** | **10** | **10** | **10** | **30** | | **100%** |

- **归并比例**：**实测/测量类 = 12/30（40.0%）**（v014 3/10 = 30%；v015 6/10 = 60%；v016 3/10 = 30%）；**仿真类 = 13/30（43.3%）**（v014 4/10；v015 3/10；v016 6/10）；**解析/工程计算类 = 4/30（13.3%）**（v014 2/10；v015 1/10；v016 1/10）；**工程演示 = 1/30（3.3%）**。
- **口径敏感性**：v016 的 `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` 数值是 2D FEA 相对实测的偏差，归 `PAPER_EXPERIMENT`（实测锚定）；若按“被评估对象是 FEA”归入仿真，则 v016 实测/仿真/计算 = 2/7/1，合并 = 实测 11/30（36.7%）、仿真 14/30（46.7%）、计算 4/30、演示 1/30。`hu2001...analytic_rac_error_23pct` 为解析 vs FEA，始终计入仿真类；`mukherjee2021...predicted_55w` 为模型预测（作者称与实验一致、无实测数字），计入仿真类。
- **年份分布**：2001（3）、2006（1）、2013（2）、2017（1）、2019（2）、2020（1）、2021（2）、2022（1）、2023（1）、2025（6）、2026（10）；合并 2001–2026，2025–2026 共 16 条（53.3%）。v016 跨 2001–2026（2001×2、2017×1、2021×1、2022×1、2025×2、2026×3），兼顾经典平面电感文献与新近 GaN/矩阵变压器文献。
- **工况字段覆盖**：显式 `frequency_hz`：v014 7/10、v015 7/10、v016 9/10 → 合并 **23/30（76.7%）**；v016 唯一无 `frequency_hz` 的是 #10 过孔 DC 公式算例（DC），#8 的 160 kHz 开关频率已写入 `conditions.frequency_hz`。铜厚/镀层：v016 明确数值的有 #4/#5（0.105 mm）、#7（35 µm）、#10（0.7 mil，另 2.7 mil 例子）；#2/#3 以 1.51 趋肤深度表示；#9 为 2 oz；#8 引用同文 PT-B（几何见 v015，规格 35 µm、实测外层约 90 µm）；**#1（Lin 2026）与 #6（Prakash 2026）正文未报告铜厚**（已在 `scope_limits` 注明）。
- **quote 长度**：v016 为 102–276 字符（全部 ≤300）；合并后 38–276 字符（v014 66–204，v015 38–232）。

## 5. 对当前 FEMM / Dowell / Maxwell / 解析模型（L0）的可用性映射

> 本节只是“能否/如何用于校验”的评估，**未运行** PM-DOS 任何模型去复现这些基准。当前仓库能力边界（AGENTS.md §4）：`analytical/eddy.py` 为 1-D 单板 AC 因子 `Rac/Rdc = Re[z·coth(z)]`（等价 Dowell m=1 箔片，需铜厚/频率/电阻率）；FEMM 2-D AC 探针仅验证过单箔 10×0.5 mm、0/100/400 kHz；0 Hz 2-D 电流场/耦合桶模型（`solvers/femm/coupled.py` 原型与固定 0 V 代理目标）中桶电阻 `R_b(T)` 为解析添加；Maxwell 3-D 仅有单铜块/双箔/单频 via 探索算例；`analytical` 中没有平面变压器漏感模型，也没有平面变压器热网络/热阻模型。

| # | case_id | 当前模型可直接验证？ | 理由（已有参数 / 缺口 / 建议） |
|---:|---|---|---|
| 1 | `lin2026_asym_leakage_measured_600khz` | **不可直接**（可作未来漏感/3-D FEA 目标） | 几何、匝数、频率（600 kHz）、气隙（1 mm）、原副边布置齐全，但**缺铜厚/线宽**，且漏感随绕组在窗口内垂直位置/气隙边界变化，需 3-D 版图；仓库无漏感解析/2-D 提取模型。可作 LLC 谐振电感/非对称漏感量级参考（1.8 vs 1.6 µH；1D 解析差值约 0.2 µH） |
| 2 | `hu2001_planar_inductor_rac_fea_1mhz` | **部分可（需补假设，且超出当前 FEMM 探针已验证范围）** | 1 MHz、单匝 100 nH、0.5 mm 基板、0.06 mm 气隙、导体 1.51 趋肤深度厚（1 MHz 下 δ≈66 µm，可估铜厚≈100 µm）；但**缺线宽、铜电导率、磁芯牌号**，0.655 mΩ 含气隙边缘磁通与 3-D 端接效应；当前 FEMM 2-D AC 探针只验证 10×0.5 mm 单箔 0–400 kHz，1 MHz/有气隙/有限长走线均超域。不能直接用 L0 m=1 单板公式复算 0.655 mΩ，仅可作 fringing/间隙模型扩展后的对照目标 |
| 3 | `hu2001_planar_inductor_analytic_rac_error_23pct` | **不可直接（可作未来 fringing 解析式的回归目标）** | 23% 是作者式 (9) 简化式 vs 其 FEA 的偏差；仓库 L0 只有单板 m=1 slab 因子，不含准分布气隙/边缘磁通闭合式与参数 s/g 定义，无法直接复算 23% 或 0.738 vs 0.667 mΩ；需先实现 fringing 模型。可作“解析 vs FEA 允许偏差量级”参考，不能当通用误差上界 |
| 4 | `mensouri2025_matrix_secondary_rac_fea_300khz` | **不可直接（3-D 矩阵变压器 FEA 基准）** | 300 kHz 虽在探针 0–400 kHz 内，但对象是五柱矩阵磁芯 + 系列原边/并联副边 + 0.5 mm 中柱气隙，需完整 3-D 几何与材料；当前 FEMM 单箔 2-D 探针或 Maxwell 单块/双箔算例不能重建；可作 3-D 优化/未知量级对照（0.5 → 0.2 mΩ；磁芯损耗同时 +17%） |
| 5 | `mensouri2025_matrix_integrated_leakage_fea_15p33uh` | **不可直接** | 同 #4；15.33 µH 绑定未列表的 Fig. 13 优化五柱几何；仓库无漏感提取/3-D 矩阵变压器模型。仅作目标量级（15 µH 量级）参考 |
| 6 | `prakash2026_planar_secondary_winding_loss_simulated_12p2w` | **不可直接（3-D 多层集成平面变压器损耗基准）** | 6 kW、8 层 4 并/4 串、四柱集成结构、615 kHz、100 °C；缺逐层铜厚/版图/损耗分项，12.2 W 只是副边绕组且端接另约 18 W；当前模型不能由输入直接得到 12.2 W。可作高功率密度平面变压器绕组损耗量级/未来 3-D 模型对照 |
| 7 | `taylor2017_pcb_planar_2d_fea_error_21pct_5mhz` | **不可直接对照（重要边界警示）** | 4 匝 2 层 35 µm、3 mm 线宽、无磁芯、5 MHz，远超当前 FEMM AC 探针验证域（单箔 10×0.5 mm、0–400 kHz）；它说明 2-D FEA 在无磁芯 PCB 端接/边缘区可低估 >21%（3-D <5% @ f<6 MHz）。可用于论证“2-D AC 探针不得外推到高频/端接/三维结构”，并指导未来 3-D vs 2-D PCB coupon 验证方案 |
| 8 | `souza2026_ptb_max_temperature_measured_operating_65p2c` | **不可直接（热设计量级参考）** | 仓库无平面变压器热网络/CFD，只有过孔一维热阻；65.2 °C / 10.4 W 为变换器级运行结果，损耗未分解为磁芯/绕组。可与 v015 同文 160 kHz 电阻/漏感联合做系统级 sanity check，不能由当前模型算出 65.2 °C |
| 9 | `mukherjee2021_mv_planar_transformer_loss_predicted_55w` | **不可直接（高功率中压平面变压器损耗量级参考）** | 55 W 来自 3-D FEM 阻抗矩阵 + 多谐波 Dowell + 工频周期平均 iGSE；仓库只有单板 1-D 因子与单箔 FEMM，缺完整 3-D 几何/电流波形/磁芯损耗参数；且无实测损耗数字。可作 7.5 kW/200 kHz/12 层/30:30/2 oz 的量级与“磁芯 15 W + 导通 40 W”比例参考 |
| 10 | `siemens2022_via_barrel_dc_resistance_calc_3p47mohm` | **可（L0 桶电阻公式直接复算）** | 8 mil 钻孔（r_o=0.1016 mm）、0.7 mil 镀铜（r_i=0.08382 mm）、82 mil 板厚（2.0828 mm）、ρ=1.724e-8 Ω·m 全部显式；R=ρL/[π(r_o²−r_i²)] = 3.467 mΩ（与原文 3.47 差 0.09%）。与 FEMM 耦合桶模型解析 R_b(T) 同型，可直接做 barrel R 单元校核（DC、等温、无焊盘/平面扩散）；不能验证 3-D 电流分布/热/趋肤效应 |

**汇总**：v016 中**可直接进入当前 L0 解析复算的仅 #10（过孔桶 DC 电阻）**；#2/#3 需补走线宽/电导率/磁芯并实现 fringing 解析式（且 1 MHz 超出当前 FEMM AC 探针验证域），只能作部分对照或未来扩展目标；#7 是 2-D FEA 外推风险的关键警示（非直接对照）；其余 #1/#4/#5/#6/#8/#9 属需 3-D FEM/热网络或缺失几何、只能作量级/方向参考。这与 v014/v015 的格局一致：v014 的 Fineline 193 K/W、Dixon 45 mW/cm³ 与 v015 的 TI 261 K/W 可直接解析复算，Souza 160 kHz Rac/Rdc = 2.958、Xie/PIM/Li 2023 Rac 可作 Dowell/1D 多层或 FEM 对照；本版没有新增可直接代入现有 1-D slab 公式的平面变压器实测 AC 电阻。

## 6. 校验、警告与测试

1. **数据集全量校验（临时输出，未覆盖正式 artifact）**：
   - 命令：`python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v016_curated_preview.json`
   - 结果（最终数据集版本）：**VERIFIED (exit 0)**；`datasets/` **26 个文件 / 912 条记录 / 0 failures / 84 warnings**。其中 `datasets/literature/curated_benchmark_points_v016.jsonl`：10 条 / 0 failures / 5 warnings / VERIFIED，SHA-256 `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`（37,488 字节）；v014（`ce8eda8a…38e5`，6 warnings）与 v015（`03fb909e…872c`，5 warnings）哈希与内容未变。
   - **本文件自身的 5 条 WARN 均为 `duplicate_doi`**（全库计数，含 v013 片段/OpenAlex 记录）：`10.3390/en19020382`（行 1，全库 6 次）、`10.1109/63.931082`（行 2–3，7 次）、`10.1109/gpecom65896.2025.11061939`（行 4–5，7 次）、`10.1109/APEC51134.2026.11517167`（行 6，6 次）、`10.1049/iet-pel.2017.0086`（行 7，7 次）。行 8 复用 `10.18618/rep.e202623` 的 duplicate_doi 警告由校验器归并挂在本库首次出现处（v015 行 1，全库 22 次，含 v013 片段、v015 行 1–2 与本文件行 8）。审阅结论：这些 DOI 在未整理片段/OpenAlex 元数据中已存在；本文件同文两条分别对应不同物理量（FEA 绝对 AC 电阻 vs 解析误差；副边 Rac vs 集成漏感），W9A845LJ 行 8 与 v015 两条的物理量/页码/工况不同，**不是重复记录**。全库其余 warning 为既有 `absolute_path`（13 条，均为 MKF 文件既有 POSIX 注释路径，v016 无路径警告）、`unsupported_file_type`（3 条，既有 `.h`/`.tab` 非 JSON 文件）及既有重复 DOI；无 FAIL，无非 JSON 文件新增。
   - 说明：本次校验时 `datasets/` 相对 v015 时只新增了本文件（25→26 文件，902→912 条），未发现其他并行交付线修改；本次只修改本人负责的 3 个文件，未修改任何其他数据集或交付物。
2. **测试**：`python -B -m unittest tests.test_curated_benchmark_points_v016 -v`（结果见下）
   - 覆盖：strict JSON / 字段类型 / `value` 与 `value_si` 严格为正且有限 / 单位白名单与换算一致性（uH、mohm、%、W、degC）/ `source_kind` 与 `topic` 白名单 / DOI 或 `<ZOTERO_DATA>/storage/<attachment>/<filename>` 占位符 `source_url` / `zotero_key`、`attachment_key`、`pdf_sha256`（16/64 位小写十六进制）、`pdf_filename`、`page` / ISO-8601 `retrieved_at` / `verification_status` 与 `status` / `provenance` 对象与顶层定位字段一致且 `full_text_copied=false`、`pdf_modified=false` / quote 非空、单行、≤300 字符、含数字且含报告数值 / `notes` 显式包含 “Independent quantity” / 无绝对路径与 `file://` / 每条经 `validate_record` 无 failure 且无 warning / 临时副本经 `validate_root` 为 VERIFIED / 与 v014、v015：`case_id`、`(DOI, value_si, unit_si)`、`(zotero_key, attachment_key, quantity)` 均不重复 / v016 内部 `quantity` 与 `(DOI, value_si, unit_si)` 唯一 / 每个 `case_id` 在本文件出现 / 坏合成行会被拒绝（仅内存构造，不写数据集）。
   - **空文件行为**：`_require_content([])` 抛出显式 `SkipTest`（消息包含 `UNVERIFIED`、`skipped`、`synthetic rows must not be substituted`）；`_load_rows` 对空临时文件返回 `[]`，不生成任何替代/合成基准行。
   - 结果：**Ran 14 tests — OK（14/14 通过）**（9 个内容测试：范围/只读、schema/单位/quote、唯一性与 locator、跨版本不重复、v016 内部独立量唯一、主题/证据类型覆盖、逐条 `validate_record` 无 warning、临时副本整体 VERIFIED、文档交叉引用；5 个辅助测试：单位换算、新主题白名单、空行 skip 消息、空临时文件加载、坏合成行拒绝）。
3. **生成期回查（一次性，脚本在 `<TEMP>`，未入仓库）**：10/10 条实际文件 SHA-256 前 16 位与记录/manifest 一致；10/10 条 quote 在指定页归一化文本中为连续子串；10 条值/单位/quotes 长度与报告值 token 自检通过；`YBEUK3DS` p.8 经局部渲染图确认印刷页 “0.655 mΩ / 0.738 mΩ / 0.667 mΩ”。
4. **未做/边界**：未运行 PM-DOS 任何模型去复现这些基准；未修改 v014/v015 数据、`artifacts/validation/*`、`artifacts/test_log.txt`、`artifacts/DELIVERY_MANIFEST.json` 或任何 v013/Zotero 文件；未做 git commit/push；测试与本文档只能证明数据/字段/引文与来源页一致，不证明模型精度或硬件可放行。

## 7. 可复现检索方式

以下命令只读；`<ZOTERO_DATA>` 指本机 Zotero 数据目录（只读，不写入仓库）。

```powershell
# 1) 按 case_id 查看 v016 记录（含 quote / conditions / provenance / scope_limits）
python -X utf8 -c "import json; [print(json.dumps(json.loads(l), ensure_ascii=False, indent=1)) for l in open('datasets/literature/curated_benchmark_points_v016.jsonl', encoding='utf-8') if 'hu2001_planar_inductor_rac_fea_1mhz' in l]"

# 2) 只读回查原 PDF 页（page 为 1-based；先核对 sha256 前 16 位 = 记录中的 pdf_sha256）
python -X utf8 -c "import fitz, hashlib, re, sys; att, fn, pg = 'RZ5BKKIK', '2001_Hu_hu_931082.pdf', 8; p = sys.argv[1] + '/storage/' + att + '/' + fn; print(hashlib.sha256(open(p, 'rb').read()).hexdigest()[:16]); text = re.sub(r'\s+', ' ', fitz.open(p)[pg - 1].get_text('text')).strip(); print('an ac resistance of 0.655 m , we see that the errors are 23%' in text)" "<ZOTERO_DATA>"

# 3) 测试与校验（临时输出，不覆盖 artifacts/validation/）
python -B -m unittest tests.test_curated_benchmark_points_v016 -v
python -B -m unittest tests.test_curated_benchmark_points_v015 -v
python -B -m unittest tests.test_curated_benchmark_points -v
python -B scripts/validate_datasets.py --output <TEMP>/datasets_validation_v016_curated_preview.json
```

- 定位表：`zotero_numeric_manifest_v013.json` 的 `scanned_pdfs[]`（按 `zotero_key + attachment_key` 取 `pdf_filename`、`pdf_sha256`、`pages`）。
- 交叉链接：`datasets/literature/curated_benchmark_points_v014.jsonl` ↔ `docs/research/curated_benchmarks_v014.md`；`datasets/literature/curated_benchmark_points_v015.jsonl` ↔ `docs/research/curated_benchmarks_v015.md`；`datasets/literature/zotero_numeric_extracts_v013.jsonl` ↔ `docs/research/literature_zotero_data_v013.md`；`datasets/SCHEMA.md` §3–§5。

## 8. 局限与使用边界

1. **样本偏差**：v016 的 10 条是在 v014/v015 已用 16 篇来源之外、以 v013 496 条片段与本地 114 篇 PDF 定向检索后，按主题相关性、可回查性与工作台证据层级人工挑选，**不是系统综述**；受 10 条上限约束，多条同等可用的候选未入表（§3）。v016 年份跨 2001–2026，偏向平面/矩阵变压器与 FEM 方法论文。
2. **证据层级混合**：v016 中 3 条实测/实测锚定（`PAPER_EXPERIMENT`：#1 Lin 2026 实测漏感；#7 Taylor 2017 2D FEA vs 实测偏差；#8 Souza 2026 实测最高温度），6 条仿真/预测（`PAPER_SIMULATION`：#2–#6、#9，其中 #2/#3/#4/#5 为纯 FEA，#6 为仿真，#9 为模型预测且作者称与实验一致），1 条厂商白皮书解析计算（#10 Siemens）。**厂商文档（Siemens 2022）、NREL 会议预印本（Mukherjee 2021）、HAL 存档稿（Mensouri 2025、Taylor 2017）不等同于最终同行评审排版版**；引用时连同 `license_note` 与 `scope_limits`。
3. **对象差异**：#4/#5 是五柱矩阵磁芯变压器（非传统两柱平面变压器）；#6 是 6 kW 集成四柱平面变压器副边绕组损耗（不含端接/磁芯）；#2/#3 是单匝单层 PCB 平面电感（非多层变压器）；#9 是中压隔离 12 层 30:30 平面变压器；#10 是通用 PCB 电源分配过孔而非平面变压器绕组；#8 与 v015 #1/#2 同文但为运行工况温度/变换器级损耗。引用时必须连同 `scope_limits` 与 `notes`。
4. **缺参数/不可直接复现**：#1 缺铜厚/线宽/温度；#2/#3 缺线宽/电导率/磁芯牌号且 1 MHz 超出当前 FEMM 探针域；#4/#5 的完整五柱几何只在图中；#6 无逐层版图/铜厚；#7 的 21% 是曲线支持的近似界而非单点表值；#8 损耗未分项；#9 无实测损耗数字；#10 无焊盘/平面扩散/热/高频。详见 §5。
5. **文档检查边界**：#2/#3 的 Ω 字形缺失仅影响 PDF 文本层，本文件以文本层逐字 quote 保持可回查，同时用渲染图核对印刷页；#7 的 `ϵr`（U+03F5）与 #4 表头的 `mΩ`（U+2126）为原文字符；#6 的 Lr 70 vs 85 nH、#8 的 Table 7 表头误标均已明示。未来若 OCR/数字化图像表格（如 #3 Shen 2020 Table II、#7 Fig. 8b 曲线），应另标 `ESTIMATED_DIGITIZATION` 并保持 `UNVERIFIED` 直到人工复核。
6. **未复现**：本文件只覆盖“文献数值与来源页、单位、工况、证据类型一致”，不覆盖“PM-DOS 模型与基准一致”。硬件仍为 `NOT_RELEASED`。
