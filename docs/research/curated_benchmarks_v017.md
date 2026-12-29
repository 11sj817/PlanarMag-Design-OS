# 文献验证基准点人工整理（v0.1.7 / curated benchmarks v017）

- **整理 / 核对时间（UTC）**：2026-12-29，`retrieved_at = 2026-12-29T02:35:00Z`
- **结构化数据**：`datasets/literature/curated_benchmark_points_v017.jsonl`（**10 行**，40,457 字节，SHA-256 `9339c5cb7891255feba5e50cb7e7ab8a36420dd88eb9ea8499e2700ef40f20b2`）
- **测试**：`tests/test_curated_benchmark_points_v017.py`（只读校验 schema / 正数 / 单位白名单与换算 / 来源哈希与 v013 manifest 一致性 / provenance / quote / 与 v014、v015、v016 的 `case_id`、DOI+value、同源 quantity、同源 value 不重复 / v014–v016 旧文件 SHA-256 未变 / 与本文档交叉引用；空文件显式 skip 并标 UNVERIFIED）
- **上一版（未改动）**：
  - `datasets/literature/curated_benchmark_points_v014.jsonl`（10 行，SHA-256 `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5`）、`docs/research/curated_benchmarks_v014.md`
  - `datasets/literature/curated_benchmark_points_v015.jsonl`（10 行，SHA-256 `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c`）、`docs/research/curated_benchmarks_v015.md`
  - `datasets/literature/curated_benchmark_points_v016.jsonl`（10 行，SHA-256 `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`）、`docs/research/curated_benchmarks_v016.md`
- **上游未整理片段**（只读引用，不改写）：
  - `datasets/literature/zotero_numeric_extracts_v013.jsonl`（496 条，`UNVERIFIED_SNIPPET_NOT_CURATED`）
  - 只读映射：`datasets/literature/zotero_numeric_manifest_v013.json`（`scanned_pdfs[]` 给出 `zotero_key / attachment_key / pdf_filename / pdf_sha256(16 位前缀) / pages`）
- **条目状态**：10 条全部为 `verification_status = "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET"`、`status = "CURATED_NOT_REPRODUCED"`。这表示**数值、单位、工况已回到原始 Zotero PDF 指定页（1-based PDF 物理页）人工核对、引文可回查**，**不表示** PM-DOS 任何模型已复现这些基准，也不构成设计规则或硬件放行（硬件仍为 `NOT_RELEASED`）。

## 1. 方法与口径

1. **候选来源与去重**：在 v014–v016 共 30 条（23 篇来源）基础上，以 v013 的 496 条 Zotero 片段为索引，回到本地 Zotero PDF 的指定页定向核对；优先选择平面/PCB 绕组与平面变压器的实测 AC 电阻/等效电阻、3D-FEA 副边绕组 AC 电阻、实测磁芯温度、过孔-走线实测温度、平面变压器 LLC 变换器实测效率、平面 PCB 空心螺旋电感实测 Q、2D 模型 vs 2D FEM 偏差、翻边箔片边缘场解析模型 vs 实测偏差、三相平面变压器 ANSYS 绕组损耗仿真。上限 10 条；实际入表 **10 条**，来自 **8 篇不同来源**，全部为 v014–v016 未使用过的新来源（`AB67DL37`、`7MENCLHT`、`A4HMX9MM`、`5VPUE5IT`、`GVQ4LAQX`、`LWGKLRDH`、`WK5CG3WL`、`ULGKD6PN`），其中 `AB67DL37`（Prakash 2021 弗吉尼亚理工硕士论文）含 3 条独立物理量。该论文与 v016 的 `YY66EZPY`（Prakash & Li，APEC 2026 会议论文）为不同文献、不同 Zotero 条目与附件、不同物理量；`case_id`、`(DOI, value_si, unit_si)`、`(zotero_key, attachment_key, quantity)`、`(zotero_key, attachment_key, value_si, unit_si)` 与 v014–v016 均无重复。
2. **入表门槛**：数值、单位、关键工况（频率 / 几何 / 铜厚或镀层 / 材料 / 电流或功率 / 温度等）与证据类型（实测 / 仿真 / 解析计算）均可从原页确认；quote 为指定页文本层经空白归一化后的**连续原文子串**（≤300 字符；v017 实际 27–239 字符）。仅以图线给出、表格为图像、或条件缺失无法确认的候选不入结构化表（见 §3）。
3. **quote 归一化与特殊字符**：将 PDF 文本层中的连续空白（空格/换行/制表）折叠为单个空格、去首尾空白；另将中文 PDF 中出现在数字与单位之间的私用区空白字形（`U+F020`）归一化为单个空格。行末换行产生的空格保留（如中文引文中的 `达 到`、`满载效率 为`、`额定功 率`、`使 用`）；不修正原文拼写、连字或符号：`AB67DL37` p.95 的 `94 0C`/`53 0C`（度符号在文本层为 `0`）、p.32 的数学斜体 `𝑅𝑠𝑒𝑐`/`𝑚Ω`/`𝐿𝑘`，`Brooks` p.6 的 `109o C`/`44.5o C`，`Ruzicka` p.15 的 `±`，`Ewald` p.9 的 `≤15 %` 均按文本层保留。每条 `provenance.quote_normalization` 记录同一归一化口径；生成时逐条以该口径回查指定页（10/10 子串一致）。
4. **单位口径**：`value` / `unit` 保留原文报告单位（`mohm` 为 `mΩ` 的 ASCII 写法，`degC` 为 `°C`，`%` 为百分数，`1` 为无量纲）；`value_si` / `unit_si` 为换算值（1 mΩ = 1e-3 Ω；% × 0.01 = 1；degC、W 因子为 1；无量纲 `1` 因子为 1）。整理者计算的比值、差值、百分比只在 `conditions`（键名以 `curator_` 开头）和 `notes` 中给出，并标明为整理者计算。
5. **字段与 provenance**：v017 每条记录与 v016 **逐字段同 schema**（27 个顶层字段与 9 个 `provenance` 子字段，键集合一致）：`attachment_key`、`case_id`、`conditions`、`doi`、`license_note`、`notes`、`page`、`pdf_filename`、`pdf_sha256`、`provenance`、`quantity`、`quote`、`retrieved_at`、`scope_limits`、`source_kind`、`source_url`、`status`、`title`、`topic`、`unit`、`unit_si`、`usage`、`value`、`value_si`、`verification_status`、`year`、`zotero_key`；`provenance` 含 `source_type = "ZOTERO_PDF_PAGE"`、同一组定位字段、`quote_normalization`、`full_text_copied = false`、`pdf_modified = false`。未新增顶层字段。
6. **主题词表（`topic`）**：沿用 v016 的 12 个主题标签，v017 **未新增标签**。v017 覆盖 `planar_winding_ac_resistance`（3）、`ac_resistance_model_deviation`（2）、`converter_loss`（2）、`planar_transformer_thermal`（1）、`via_thermal`（1）、`winding_loss`（1）。
7. **独立量（independent_quantity）**：v017 不新增字段，直接以 `quantity` 作为独立量标识，并在每条 `notes` 中写明明示语句 “Independent quantity: …”。`AB67DL37` 的 3 条分别为：p.50 实测原边折算整变压器等效电阻（1 MHz，10 µF 输出电容）、p.95 实测满载磁芯最高温度（1 kW、400 kHz、400 LFM）、p.32 3D-FEA 改良端接后副边绕组 AC 电阻（1 MHz，同时记录 Lk 36.6 nH）——物理量、方法、页码、工况均不同，不是换名重复。
8. **`source_kind` 归类口径（锚定原则）**：数值的参照基准是**实测**（含“仿真/解析 vs 实测”的偏差）→ `PAPER_EXPERIMENT`（或对应的工程指南/厂商报告的实测类型）；参照基准是**仿真/FEA**（解析 vs FEA 或 FEA 预测）→ `PAPER_SIMULATION`；显式公式算例 → `ENGINEERING_TECHNICAL_GUIDE_CALCULATION`。据此：`ewald2024_af2d_fringing_error_le_15pct` 是解析边缘场模型相对**实测**的偏差上界，归 `PAPER_EXPERIMENT`（若按“被评估对象是模型”归入仿真，则 v017 为实测 6 / 仿真 4，见 §4 敏感性）；`luo2026_2d_winding_model_error_24p7pct_1mhz` 是本 paper 2D 方法 vs COMSOL **2D FEM**，归 `PAPER_SIMULATION`；`brooks2019...` 是技术杂志带实测验证的过孔-走线试验，归 `ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT`；`infineon2026...` 是厂商参考板用户指南的实测效率，归 `MANUFACTURER_DESIGN_REPORT_MEASUREMENT`；`ji2025...` 为 ANSYS 瞬态磁仿真，归 `PAPER_SIMULATION`。
9. **只读合规**：Zotero 库与 PDF 均未修改；PDF 仅用 PyMuPDF 只读打开核对，未复制进仓库，生成用脚本与临时渲染图仅保存在 `<TEMP>`；每条 `pdf_sha256`（16 位前缀）均与实际文件 SHA-256 及 v013 manifest 核对一致（10/10）；10/10 条 quote 在指定页归一化文本中回查为连续子串。无全文/整表/整段复制（`Ruzicka` p.15 仅取 Table 5 的 `Spiral 1` 一行短引文）。

## 2. 入表条目清单（10 条；8 篇新来源，其中 1 篇 3 条独立量）

| # | case_id | 独立量 `quantity` | 主题 `topic` | 数值（原文 → SI） | 关键工况 | 来源（DOI / Zotero key / PDF 页·表） | 证据类型 `source_kind` | 可验证什么 |
|---:|---|---|---|---|---|---|---|---|
| 1 | `prakash2021_transformer_rac_measured_1mhz_642mohm` | `equivalent_transformer_resistance_referred_to_primary_measured_1MHz_10uF_output_caps` | `planar_winding_ac_resistance` | 642 mΩ → 0.642 Ω（同页 4.7 µF 为 1.41 Ω、1 µF 为 714 mΩ） | 1 MHz；800 W 400 V/12 V LLC，16:1，四柱矩阵平面变压器，4 层 PCB；原边侧阻抗分析仪测量；10 µF 输出电容（Table 2.1：实测 8.6 µF、ESR 2.0 mΩ） | 无 DOI；`AB67DL37` / `U28ZMYCT` p.50（§2.4 结论；p.43–49、p.93） | `PAPER_EXPERIMENT` | 矩阵平面变压器在 1 MHz 的实测原边折算等效电阻及其对输出滤波电容选择的强敏感性（分裂电容并联谐振） |
| 2 | `prakash2021_transformer_core_temp_measured_1kw_53c` | `transformer_core_maximum_temperature_measured_full_load_1kW_400kHz_400LFM` | `planar_transformer_thermal` | 53 °C → 53 °C（同测原边器件约 94 °C、SR 91 °C） | 1 kW 满载，400 V/12 V LLC，400 kHz，16:1，四柱矩阵平面变压器（磁芯半径 4.5 mm、绕组宽 3.9 mm）；400 LFM 从左到右风冷、无散热器；约 2 min 热稳态 | 无 DOI；`AB67DL37` / `U28ZMYCT` p.95（Table 4.6 p.93；Fig. 4.16） | `PAPER_EXPERIMENT` | 1 kW/400 kHz 平面矩阵变压器满载运行时的实测磁芯最高温度（热设计量级/参考点） |
| 3 | `prakash2021_secondary_winding_rac_fea_1p37mohm_1mhz` | `secondary_winding_AC_resistance_3D_FEA_improved_termination_1MHz` | `planar_winding_ac_resistance` | 0.00137 Ω（1.37 mΩ）；同句 Lk 36.6 nH（旧端接 p.31 为 6.81 mΩ / 176.4 nH） | 1 MHz；3D FEA 副边绕组；改良端接（副边在顶层/底层，SR 与输出电容直接放在绕组上，免连接过孔）；对象为 800 W 400 V/12 V、16:1、4 层四柱矩阵变压器 | 无 DOI；`AB67DL37` / `U28ZMYCT` p.32（旧端接 p.31） | `PAPER_SIMULATION` | 端接/换层方式对副边绕组 1 MHz AC 电阻与漏感的 3D-FEA 影响量级 |
| 4 | `brooks2019_via_temp_measured_109c_6p65a` | `via_temperature_measured_6p65A_27mil_trace_10mil_via_still_air` | `via_thermal` | 109 °C → 109 °C（同测走线 114 °C，孔/线 95.6%；仿真孔 108.2 °C） | 27 mil 宽、6 in 长走线（顶层/底层各半），6.65 A；单 10 mil 孔、1 oz 镀铜；约 60 mil FR4、0.5 oz 底铜 + 1.0 oz 镀铜；静止空气；精密热电偶测量 | 无 DOI；`7MENCLHT` / `9WUZLAZM` p.6（Table 2 p.5；Table 1 p.5） | `ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT` | 走线-单过孔耦合散热下实测过孔温度（走线热沉使孔温低于走线），以及 TRM 仿真与实测的接近程度 |
| 5 | `zhou2026_fractional_turn_llc_efficiency_96p9pct_3kw` | `converter_efficiency_measured_full_load_1quarter_turn_planar_transformer_3kW_300kHz` | `converter_loss` | 96.9 % → 0.969（半载峰值 97.7%，130 A；满载 250 A；>40 A 时均 >96%） | 3 kW、400 V→12 V、300 kHz LLC；两个 1/4 匝平面变压器 ISOP（4:0.25）；原边 4 匝内层、副边外层 SPPS，3 oz 铜；Lm 100 µH、Lr 4.7 µH | `10.13334/j.0258-8013.pcsee.250539`；`A4HMX9MM` / `EW4UJT3Q` p.8（Table 2 p.6；Fig. 19） | `PAPER_EXPERIMENT` | 3 kW 分数匝平面变压器 LLC 样机实测满载效率与半载峰值效率（变换器级基准） |
| 6 | `luo2026_2d_winding_model_error_24p7pct_1mhz` | `proposed_2D_numerical_winding_model_max_relative_error_vs_2D_FEM_at_1MHz_percent` | `ac_resistance_model_deviation` | 24.7 % → 0.247（同表 100 kHz 3.8%、500 kHz 5.5%；对比方法 [5] 在 1 MHz 为 7.4E4%） | 1 MHz；ELP 43/10/28 + I 43/4/28 N49 磁芯、2 匝、每匝 3 层（共 6 层）PCB 平面电感，气隙 0.45 mm，铜厚 70/61/61/61/61/70 µm，41 个频点；参考为 COMSOL 2D FEM（83 s vs 1.94 s） | `10.1109/TPEL.2026.3653171`；`5VPUE5IT` / `3GR7B2JY` p.9 Table II（Table I p.8） | `PAPER_SIMULATION` | 2D 数值绕组模型相对 2D FEM 的频变误差上界（1 MHz 时仍可达 24.7%），对 2D AC 探针外推的量化警示 |
| 7 | `infineon2026_ref6kw_800v12v_efficiency_97p08pct_6kw` | `converter_power_stage_efficiency_measured_6kW_800V12V_780kHz_12layer_planar_transformer` | `converter_loss` | 97.08 % → 0.9708（含辅助电源 96.97%；约 2 kW 峰值 98.21% / 含辅源 97.96%） | 6 kW、800 V→12 V/500 A、780 kHz 固定频率；堆叠半桥 LLC + ISOP；12 层 PCB 平面矩阵变压器（原边 L5–L8 3 oz、副边 L1–L3/L10–L12 2 oz、L4/L9 屏蔽 2 oz）；满功率需外部散热器/液冷；Table 2 规格 Ta = 25 °C | 无 DOI；`GVQ4LAQX` / `LZ262AV5` p.23（Table 2 p.8；p.17–18） | `MANUFACTURER_DESIGN_REPORT_MEASUREMENT` | 6 kW 800 V/12 V 高频平面矩阵变压器参考板实测功率级效率（变换器级） |
| 8 | `ruzicka2026_aircore_pcb_spiral_q_17p98_2mhz` | `quality_factor_measured_aircore_PCB_spiral_Spiral1_at_2MHz` | `planar_winding_ac_resistance` | 17.98 → 17.98（无量纲；±0.09；仿真 19.65；实测 L 2864.70 nH、Rdc 263.2 mΩ） | 2 MHz；空心（无磁芯）2 层 PCB 螺旋 Spiral 1：2×10 匝、1 mm 线宽、35+25 µm 铜、ENIG、板厚 1.6 mm、层距 1.55 mm、内径 2.1 mm、外径 26 mm、中心 1 个 1 mm 过孔；Keysight E4980A 四线夹具，3 次平均 | `10.3390/electronics15071451`；`LWGKLRDH` / `G3RSPTRL` p.15 Table 5（Tables A1/A2 p.23–24） | `PAPER_EXPERIMENT` | 空心平面 PCB 螺旋电感 2 MHz 实测 Q（配合 L、Rdc 可检验 3-D 模型；无磁芯/无气隙边缘场） |
| 9 | `ewald2024_af2d_fringing_error_le_15pct` | `aF2D_analytical_fringing_model_max_relative_error_vs_measurements_percent` | `ac_resistance_model_deviation` | 15 % → 0.15（原文为 `≤15 %` 上界，非单点值） | 两只有气隙箔片电感（ETD 59/31/22、E 65/32/27，N87，N = 18 箔片，气隙 2 / 3 mm；Table III p.7）；测量来自 [9]，Keysight E4990A；aF2D 解析边缘场模型与实测对比，误差“across all frequencies” ≤15% | `10.1109/TPEL.2024.3368145`；`WK5CG3WL` / `UR4SIDAI` p.9（p.7–8；Fig. 8） | `PAPER_EXPERIMENT`（实测锚定偏差） | 气隙箔片绕组边缘场解析损耗模型相对实测的误差上界（≤15%，精确逐频误差在 [9]） |
| 10 | `ji2025_three_phase_planar_winding_loss_sim_8p63w` | `three_phase_planar_transformer_winding_loss_ANSYS_simulated_improved_core_700kHz_600W` | `winding_loss` | 8.63 W → 8.63 W（三绕线柱磁芯对比值 9.86 W；整理者算 −12.5%） | 700 kHz、600 W；48 V→6 V 三相 LLC，4:1:1，Lr 117 nH、Lm 3.5 µH、Cr 0.44 µF；ANSYS 瞬态磁仿真；改良“加低阻边柱”三相集成平面变压器磁芯 vs 三绕线柱磁芯 | `10.13334/j.0258-8013.pcsee.241835`；`ULGKD6PN` / `JDU97A4G` p.6（Table 1 p.6；Fig. 14） | `PAPER_SIMULATION` | 三相集成平面变压器改良磁芯的 ANSYS 仿真绕组损耗（600 W / 700 kHz 量级） |

### 2.1 逐条说明（工况 / 证据 / 限制）

#### 1) `prakash2021_transformer_rac_measured_1mhz_642mohm`（Prakash，弗吉尼亚理工硕士论文，2021）
- **数值**：p.50：“when operating at 1 MHz, the measured transformer resistances for the 10µF, 4.7µF and 1µF capacitors are 642 mΩ, 1.41 Ω and 714 mΩ, respectively.” 入表值 **642 mΩ**（10 µF 电容选项）；同页指出把输出电容从 10 µF 换为 4.7 µF 会使变压器电阻（及绕组损耗）增加近 100%。
- **工况**：p.43–50 为原 CPES 400 V/12 V 四柱矩阵平面变压器（p.24 原型段写 380 V/12 V，800 W，Table 1.2：谐振频率 1 MHz、16:1、谐振电感 312 nH、Lm 25 µH；p.29：四层 PCB；p.93 Table 4.6：前代 800 W、1 MHz、16:1、每 leg 6×10 µF、磁芯半径 3.5 mm、绕组宽 4.9 mm、面积 1200 mm²）。
- **测量方法**：p.43 明确副边阻抗 ≤1 mΩ 难以直接稳定测量，因此从原边用 Keysight 4990A 阻抗分析仪 + Keysight 42941A 高带宽在线阻抗探头测量，再按 16:1 匝比折算到原边（p.45、p.49）。p.48 Table 2.1：10 µF 0805 25 V X7S 电容实测 8.6 µF、ESR 2.0 mΩ；4.7 µF 实测 4.1 µF/6.5 mΩ；1 µF 实测 0.95 µF/4.7 mΩ。p.35–50 说明上下副边层分裂输出电容通过寄生环（Ls、Rs）并联谐振，在谐振峰附近抬高变压器等效电阻，因此 1 MHz 处 642 mΩ 不能当作纯绕组 Rac。
- **可验证**：平面矩阵变压器在 1 MHz 的实测原边折算等效电阻（含端接、副边折算阻抗、磁芯损耗支路与输出电容 ESR/并联谐振效应）对输出滤波电容选择的强敏感性；适合作为未来矩阵变压器端接/阻抗模型与 3D 仿真的目标，而不是单一绕组 Rac 校验点。
- **限制 / 注意**：整变压器等效电阻而非纯绕组 AC 电阻；对输出电容选择高度敏感；单一 800 W 原型、单频点（1 MHz）与有限测量带宽（p.49–50 提到 1 kHz–100 MHz，受谐振/寄生影响）；正文未给铜厚、完整叠层与测量温度；不能当作通用矩阵变压器电阻值或设计规则。

#### 2) `prakash2021_transformer_core_temp_measured_1kw_53c`（Prakash，2021；同论文独立量）
- **数值**：p.95（印刷页 81）：“The maximum temperature on the converter is around 94 0C at the primary devices, with the SRs and transformer core showing maximum temperatures of 91 0C and 53 0C respectively.” 入表值 **53 °C**（变压器磁芯最高温度；PDF 文本层度符号为 `0C`，引文逐字保留）。
- **工况**：p.92–95：1 kW、400 V/12 V LLC，400 kHz 谐振频率，16:1，四柱矩阵平面变压器；p.93 Table 4.6：前代 800 W/1 MHz 改进为本工作 1 kW/400 kHz，磁芯半径 4.5 mm、绕组宽 3.9 mm、面积 1200 mm²、每 leg 6×10 µF、谐振电感（漏感）478 nH、Lm 80 µH；变换器 58×37×8.1 mm、940 W/in³。p.95：满载运行约 2 min 至热稳态，400 LFM 从左到右风冷、无散热器；原边器件约 94 °C、SR 91 °C、磁芯 53 °C（Fig. 4.16）。
- **可验证**：1 kW/400 kHz 平面矩阵变压器满载实测磁芯最高温度及同测器件温度，可作高密度平面变压器热设计量级与未来热网络对照。
- **限制 / 注意**：热像/热性能测量（Fig. 4.16，传感器/发射率细节未说明）；**未报告环境温度**，不能从本条目直接算出温升（K）；单原型满载点；变压器损耗未分解为磁芯/绕组；不是热模型验证或通用热限值。

#### 3) `prakash2021_secondary_winding_rac_fea_1p37mohm_1mhz`（Prakash，2021；同论文独立量）
- **数值**：p.32：“The 3D FEA simulation for the secondary windings of this improved termination at 1 MHz results in AC resistance Rsec = 1.37 𝑚Ω and leakage inductance 𝐿𝑘= 36.6𝑛𝐻.” 入表值 **1.37 mΩ**；同句记录 Lk **36.6 nH**。p.31：旧端接（副边在中层，需过孔连到顶层/底层的 SR 与输出电容）在 1 MHz 的 3D FEA 为 **Rsec = 6.81 mΩ、Lk = 176.4 nH**。
- **工况**：p.31–32：改良端接把副边放在顶层/底层，SR 与输出电容直接贴在绕组上（无需连接过孔）；对象是前 CPES 400 V/12 V 四柱矩阵平面变压器（p.29 四层 PCB、p.33 中心抽头副边端接、800 W、16:1）。
- **可验证**：端接/换层拓扑对副边绕组 1 MHz AC 电阻与漏感的 3D-FEA 影响（约 6.81→1.37 mΩ，176.4→36.6 nH）；可用作未来 3D 绕组/端接 FEA 的对比目标。
- **限制 / 注意**：**仅 3D FEA 仿真**，非直接副边测量（p.43 说明副边阻抗 ≤1 mΩ 难以直接准确测量）；论文称新值“almost one-third”旧值，整理者算 Rac 为旧值的 20.1%、Lk 为 20.7%（约五分之一），措辞为近似；正文未给线宽、铜厚、激励与网格数值；未报温度；仅两种端接方案；不能当通用端接规则。

#### 4) `brooks2019_via_temp_measured_109c_6p65a`（Brooks & Adam，Signal Integrity Journal，2019）
- **数值**：p.6 正文：“First, a 6.6 Amp current through the 27 mil wide trace results in a via temperature of 109o C while a higher current of 8.6 Amps in a larger (200 mil wide) trace results in a much lower via temperature of only 44.5o C.” 入表值 **109 °C**（p.5 Table 2 实测行：27 mil、6.65 A、走线 114 °C、过孔 109 °C、孔/线比 95.6%；p.6 正文把 6.65 A 四舍五入为 6.6 A、度符号写作 `o C`）。p.5 Table 1 仿真：走线 114.2 °C、过孔 108.2 °C。
- **工况**：p.2、p.4–5：测试板约 60 mil FR4，0.5 oz 底铜 + 1.0 oz 附加镀铜；两条 6.0 in 长走线（顶层/底层各半），27 mil 与 200 mil 宽各一，由单个 10 mil、1.0 oz 镀铜过孔连接；板四角螺钉支撑、距胶合板 2.5 in、静止空气；测试后微切片测实际尺寸（正文未列表）。Table 2 其余实测：27 mil/4.75 A 走线 66 °C、过孔 64.5 °C；200 mil/4.75 A 为 30.5/31.5 °C；200 mil/8.55 A 为 40.5/44.5 °C。精密热电偶测量。
- **可验证**：走线与单过孔耦合散热下的实测过孔温度（走线是主要热沉，孔温低于同截面走线；27 mil/6.65 A 时孔 109 °C < 走线 114 °C），以及 TRM 仿真与实测的接近程度（108.2 vs 109 °C）；可用于过孔热阻/温升量级与“走线热沉/对流未建模”的边界警示。
- **限制 / 注意**：通用 PCB 走线-单过孔测试板，不是平面变压器端接或过孔阵列；静止空气、环境温度/测量时长/微切片实际尺寸未在表中给出；正文 6.6 A vs Table 2 6.65 A；无高频 AC 过孔损耗/均流数据；技术杂志实证文章，非同行评审，不能当通用设计规则。

#### 5) `zhou2026_fractional_turn_llc_efficiency_96p9pct_3kw`（周伟 等，中国电机工程学报 2026）
- **数值**：p.8：“样机效率达 到峰值，为97.7%，此时恰好处于半载，满载效率 为96.9%；” 前文给出输出电流 130 A 时达峰值、满载 250 A，后文称输出电流 >40 A 时效率均 >96%。入表值 **96.9 %**（满载）；半载峰值 97.7% 记入 `conditions`。
- **工况**：p.1 摘要：400 V 输入、12 V 输出、额定 3 kW 的 LLC 样机，功率密度 300 W/in³，半载 97.7%、满载 96.9%；p.6 Table 2：额定功率 3 kW、输入 400 V、输出 12 V、谐振频率 300 kHz、Lm 100 µH、Lr 4.7 µH；p.4：两个 1/4 匝变压器 ISOP 连接（每台 4:0.25 原边串联、副边直流并联），SPPS 排布、原边 4 匝内层、副边外层，选 3 oz 铜；p.8 Fig. 19 给出样机实测与计算效率曲线及整数匝计算曲线；Fig. 20 损耗细分为理论计算。
- **可验证**：3 kW、400 V→12 V、300 kHz 分数匝平面变压器 LLC 样机的实测满载效率 96.9% 与半载峰值 97.7%，可作变换器级效率/损耗预算量级对照。
- **限制 / 注意**：**变换器级实测效率**，包含原副边器件、谐振电感、平面变压器、PCB 互连及其他损耗，不是变压器单独损耗；单原型、单电压/频率/功率工况；损耗细分（Fig. 20）为计算结果而非实测；正文未给磁芯牌号、完整 PCB 叠层与温度；不能当通用效率规则或硬件放行依据。

#### 6) `luo2026_2d_winding_model_error_24p7pct_1mhz`（Luo 等，IEEE TPEL 2026 接收稿）
- **数值**：p.9 Table II `Max error at 1MHz As ref 24.7% 7.4E4%`：以 COMSOL 2D FEM 为参考，本 paper 提出的 2D 数值绕组模型最大误差 **24.7%**（1 MHz）；同表 100 kHz 为 3.8%、500 kHz 为 5.5%；对比方法 [5] 在 1 MHz 为 7.4E4%。入表值 **24.7 %**。
- **工况**：p.8 Table I：有气隙平面电感，ELP 43/10/28 + I 43/4/28 磁芯（N49 铁氧体），2 匝、每匝 3 层（共 6 层导体），PCB 铜厚 t1–t6 = 70/61/61/61/61/70 µm、绝缘 d1–d6 = 138/150/231/150/138 µm、MLT 112.5 mm，磁芯 27.9×13.6×5.4 mm、lf 11.5 mm、气隙 g 0.45 mm，dy = 4.2 mm 或 0.01 mm 两种位置；41 个频点，2D FEM 83 s vs 本方法 1.94 s（Table II）。
- **正文其他数值**：p.8：无气隙、窗口内绕组的 1D 模型在 >10 kHz 时相对 2D FEM 误差 >20%；本 2D 方法在该情形 1 MHz 达 10%；有气隙且 dy=0.01 mm 的窗口内绕组/窗口外绕组全程 <5% / 约 4%；p.9：第 4 种情形（窗口内有气隙、dy=4.2 mm）在 300 kHz 后误差渐增、1 MHz 达 24%（Table II 精确值 24.7%）。
- **可验证**：2D 数值绕组模型相对 2D FEM 的频变误差（1 MHz 仍可高达 24.7%），以及 1D Dowell 类模型在宽/多层平面绕组上的 >20% 误差警示；对 PM-DOS 的 1-D/FEMM 2D AC 探针外推是重要边界证据。
- **限制 / 注意**：**仿真 vs 仿真偏差**（Table II 参考为 2D FEM，非实测）；单 ELP43/N49/2 匝 3 层并联 PCB 电感的测试几何集合；未报温度、电导率与激励细节；p.9 Fig. 16/17 的实测曲线（Agilent 4294A，100 Hz–1 MHz）只有图形无数字表，未数字化入表；不是通用误差上界。

#### 7) `infineon2026_ref6kw_800v12v_efficiency_97p08pct_6kw`（Infineon 用户指南 UG025019，2026）
- **数值**：p.23 §4.1.4：“The peak measured power-stage efficiency was 98.21% at approximately 2 kW output power; efficiency including auxiliary power at the same test point was 97.96%. At 6-kW output power, the measured values were 97.08% and 96.97%, respectively.” 入表值 **97.08 %**（6 kW 功率级效率，不含外部辅助电源；含辅助电源为 96.97%）。
- **工况**：p.8 Table 2（规格）：800 V 标称输入、12 V 输出、最大 500 A / 6 kW，固定开关频率 780 kHz；峰值效率 98.0%（2.1 kW）、满载 97.0%（6 kW）；Ta = 25 °C（除非另有说明）；板 130×40×8 mm、>2000 W/in³。p.1/p.4/p.8/p.17–18：堆叠半桥 LLC + ISOP；12 层 PCB 平面矩阵变压器（定制 EI 磁芯，原边 L5–L8 3 oz、副边 L1–L3 与 L10–L12 2 oz、L4/L9 屏蔽 2 oz）；功率级用 CoolGaN 650 V G5、副边 OptiMOS 7。p.8–9、p.13–14：满功率需外部散热器或液冷板。
- **可验证**：6 kW、800 V→12 V、780 kHz、12 层 PCB 平面矩阵变压器参考板的实测功率级效率（6 kW 97.08%、约 2 kW 峰值 98.21%），可作高功率平面变压器变换器级损耗/效率量级基准。
- **限制 / 注意**：**厂商参考板用户指南，非同行评审**；变换器功率级效率（含原边 GaN、副边 SR、平面变压器与 PCB 互连），不是变压器单独损耗；单参考板/测试设置；满功率需外部散热/液冷；含/不含辅助电源在 6 kW 差 0.11 个百分点；正文无变压器磁芯/绕组损耗或温度数值表（p.22 热像仅给约 3 kW 无外部散热器时最高可见表面约 80 °C，且风量/环温/时长未说明）；硬件 `NOT_RELEASED`。

#### 8) `ruzicka2026_aircore_pcb_spiral_q_17p98_2mhz`（Ruzicka 等，Electronics 2026，CC BY 4.0）
- **数值**：p.15 Table 5（Q-factors of manufactured samples；列 `Qmeasured (-)`、`Qsimulated (-)`）：`Spiral 1 17.98 ± 0.09 19.65` → 实测 Q = **17.98 ± 0.09**（2 MHz），仿真 Q = 19.65（仿真比实测高约 9.3%）。入表值 **17.98**（无量纲）。
- **工况**：p.7–8、p.14–15、p.23–24：Spiral 1 为空心（无磁芯）2 层 PCB 螺旋，2×10 匝、平均线宽 1 mm、铜 35+25 µm（底箔+电镀）、ENIG、板厚 1.6 mm、绕组层距 1.55 mm、内径 2.1 mm、外径 26 mm、中心 1 个 1 mm 过孔（未填充）；p.8：Keysight E4980A LCR 表 + 四线夹具，每样测 3 次取平均，测试频率 2 MHz。p.14 Table 3：实测 L = 2864.70 ± 11.85 nH（计算 2833.77、仿真 2750.00）；p.15 Table 4：实测 Rdc = 263.2 ± 1.04 mΩ（计算 251.68、仿真 234.50）。p.14 指出 Spiral 1 的 Q 为所有平面样品中最高。
- **可验证**：空心平面 PCB 螺旋电感在 2 MHz 的实测 Q（17.98）以及配套实测 L、Rdc，几何/铜厚/频率/测试方法齐全；可作未来 3-D 电磁模型或几何 Rdc 模块的实测目标（无磁芯、无气隙边缘场）。
- **限制 / 注意**：**空心 PCB 螺旋电感，不是铁氧体磁芯平面变压器**；单频点 2 MHz 小信号四线测量，无磁芯损耗；未报温度；实测 Q 低于仿真 Q（19.65 vs 17.98）；不能代表有气隙磁芯平面变压器的绕组 AC 电阻。

#### 9) `ewald2024_af2d_fringing_error_le_15pct`（Ewald & Biela，IEEE TPEL 2024，ETH 作者版）
- **数值**：p.9：“Despite this, the error of the aF2D model remains consistently small across all frequencies (≤15 %, with precise error figures available in [9]).” 入表值 **15 %**（原文为 `≤15 %` 的误差上界，不是单点实测损耗；精确逐频误差在 [9]）。
- **工况**：p.7 Table III：两只有气隙箔片电感 ETD 59/31/22 与 E 65/32/27（N87 铁氧体，N = 18 箔片，气隙 hg = 2 / 3 mm，dx,i = 350 / 450 µm，df = 100 µm，di = 100 µm）；p.8–9：精度评估只用测量、不含 FEM；测量来自 [9]，用 Keysight E4990A 阻抗分析仪；aF2D 与 iF2D 精度相当（p.9），aF2D 计算时间约为 iF2D 的 25%（p.8）；p.8：低频偏差来自直流电阻计算误差（连接电缆、切片箔片）；p.9：样机绕组部分伸出磁芯窗口（最坏情形），而模型假设箔片从磁轭到磁轭填满窗口。
- **可验证**：气隙箔片绕组边缘场解析损耗模型（aF2D）相对实测的误差上界 ≤15%，对 PM-DOS 未来实现 fringing-field 解析模型或 FEMM 2-D 有气隙箔片对照是量级/上界参考。
- **限制 / 注意**：**只有上界语句**，精确逐频误差与实测损耗数据在 [9] 未在本页复现；对象为两只 N87 有气隙箔片电感，不是 PCB 平面变压器；模型假设箔片填满窗口而样机伸出窗口；本页未列表频率范围、温度与完整样机几何；不是通用误差界，也不是绝对实测 AC 电阻；按 v016 锚定原则以测量为参照归 `PAPER_EXPERIMENT`（按被评估模型归仿真见 §4 敏感性）。

#### 10) `ji2025_three_phase_planar_winding_loss_sim_8p63w`（纪国盛 等，中国电机工程学报 2025）
- **数值**：p.6：“在谐振频率700 kHz、额定功 率600 W 仿真条件下，相比较于三绕线柱磁芯，使 用带边柱的改良磁芯绕组损耗从9.86 W 减少至 8.63 W，提高了变换器总体效率。” 入表值 **8.63 W**（改良“增加低阻边柱”磁芯的 ANSYS 仿真绕组损耗；对比三绕线柱磁芯 9.86 W，整理者算 −12.5%）。该页 PDF 文本层在数值与单位间含私用区空白字形 `U+F020`，按 §1 归一化为空格后引文逐字一致（中文词内换行空格保留）。
- **工况**：p.6–7：600 W、48 V 输入、6 V 输出、700 kHz 三相 LLC 样机（56×47×7 mm、533 W/in³）；Table 1：变压器变比 4:1:1、谐振电感 117 nH、励磁电感 3.5 µH、谐振电容 0.44 µF、原边 EPC2218、副边 IQE006NE2LM5；p.6：ANSYS 瞬态磁仿真对比三绕线柱集成磁芯与增加无气隙低阻边柱的改良磁芯（Fig. 14）。
- **实测背景**：p.7 报告两种磁芯样机对比测试：48 V 输入时三绕线柱结构满载效率比加边柱结构低 1.3%，60 V 时低 1.5%；三绕线柱结构在 48 V / 60 V 输入时绕组损耗分别增加 16.2% / 19.5%（Fig. 22 损耗分布为图形，绝对数值未在正文列出）。
- **可验证**：三相集成平面变压器改良磁芯在 700 kHz、600 W 下的 ANSYS 仿真绕组损耗（8.63 W vs 9.86 W），可作三相平面变压器绕组损耗仿真量级对照。
- **限制 / 注意**：**仅 ANSYS 仿真**（非实测绕组损耗）；单频率/单功率点；样机实测只给相对百分比（1.3%/1.5% 效率差、16.2%/19.5% 绕组损耗增幅），绝对损耗图为 Fig. 22 未数字化；所查页面未列 PCB 铜厚、层数、磁芯材质与 FEA 激励/网格；8.63 W 仅为改良磁芯仿真绕组损耗，不含磁芯/器件损耗；不是通用值。

## 3. 未入表候选及原因（本次已回原页核对）

| # | 来源（Zotero key / attachment / 页） | 已核对内容 | 未入表原因 |
|---|---|---|---|
| N1 | `WE35VKUG` / `ZEMD8H4X`（Li 等，IEEE Access 2019，`10.1109/access.2019.2939274`，中文版 `QCULRVZL`）p.5、p.7、p.9 | p.9 实测热像（Fig. 18）：450 W、500 kHz LLC、5 min、150 LFM 水平风冷，热像 Max 62.9 °C / Avg 40.8 °C / Min 26.9 °C，正文“highest temperature is 62.9 °C”；同页实测峰值效率 97%（半载）；p.7 Table 2 为图像表格，显示计算漏感 Lσ = 4.3596 µH（正半周）/ 4.3212 µH（负半周）、k = 0.9665 / −0.9668 | p.9 温度正文未指明最高温属于哪个具体部件，且未报告环境温度；p.7 Table 2 为图像表格（文本层无数字），按规则不做图像数字化；97% 半载效率为另一变换器级效率点，10 条上限下未优先于本版 #5/#7；可作下一版热/漏感候选（需渲染核对并注明） |
| N2 | `GVQ4LAQX` / `LZ262AV5` p.22 热像；同系列 `Y5CN3Z2K` / `5RKCSTAK`（Infineon REF_6KW_800V_50V_HB，2026，42 页）p.8、p.26 | p.22：约 3 kW、无外部散热器/液冷、强制风冷，最高可见表面温度约 80 °C（风量/环温/时长未说明）；`Y5CN3Z2K` Table 2：800 V→50 V、6 kW、800 kHz、ML95S EI 磁芯、3 oz PCB，峰值 98.5%（3 kW）/ 满载 98.0%（6 kW），p.26 热像为热点在变压器（图形无数值表） | 热像条件不全且为可见表面温度，不入热表；`Y5CN3Z2K` 与 #7 同厂商同系列参考板且同为变换器级效率，已用 #7 的 12 V 版本（12 层 3 oz/2 oz 描述更完整、6 kW 实测 97.08%/96.97% 更精确），10 条上限下不重复纳入类似效率点；该热像可作下一版厂商热基准候选（需数值表或图像数字化） |
| N3 | `KJD5DU6C` / `W53XTRKI`（Energies 2026, 19, 2049，`10.3390/en19092049`）p.1、p.11–15 | p.1 摘要：6 V/140 A 满载效率 97.x%、4.8 V/50 A 峰值 98.8%；p.12：140 A 时最高温度约 105 °C，主要在输出面裸露铜与 MOSFET 封装；p.13：48 V 输入、50 A 峰值效率 98.8%；36 层铜结构；p.15 Table 2 汇总 | 实测温升为模块级（热点在裸露铜/MOSFET 封装，非变压器专测）；效率为模块/变换器级，与 #5/#7 同类；v016 N12 已记录其变压器损耗分解仅图形；未入表 |
| N4 | `T3885UJS` / `7TXFK62Z`（Li 等，ECCE-Asia 2021，`10.1109/ECCE-Asia49820.2021.9479302`）p.6–7 | p.6 表 II/FEA：Case IV 全交错 8 层 4:1 各层电流分布（S1/S4 1.5I、S2/S3 0.5I）；p.7 实验：2 种交错 PCB 样机（E22/6/16、70 µm 铜、2:1），Case II 电流基本均分，Case III 实测绝缘厚 tt = 0.543 mm、tb = 0.089 mm；实测 RMS 电流比仅 Fig. 15/16 曲线，正文称高配实测绝缘厚后计算与实验吻合 | 实测并联电流比只有图线、无正文/表格数字；实测绝缘厚度是几何量而非性能基准；样机为独立绕组 coupon 非完整变压器；不数字化 → 未入表（可作未来并联均流模型/图形数字化候选） |
| N5 | `2YBTUQ8B` / `NVFHRLFR`（Chakkirala，APEC 2022 工业报告，Power Integrations）p.11–18 | p.11：10 W 设计平面 vs 绕线变压器对比：漏感 12.15 µH vs 9.45 µH，原边自电容 50.4 vs 22.66 pF，原副边电容 21.2 vs 10.8 pF；p.14–18：设计规则与三个低功率反激设计例（效率曲线） | 工业演示（非实测数据表），未给 10 W 对比样机频率/匝比/磁芯/铜厚等工况；效率曲线无数字表；按规则不把演示当厂商确认或通用设计规则 → 未入表 |
| N6 | `6HYYMU4M` / `5WZHEZ8L`（Fu 等，CPSS TPEA 2026，`10.24295/cpsstpea.2026.00021`）p.1、p.3、p.6–9 | 双 2D 电磁仿真法：EE28/PC95 磁芯、14 匝 0.6 mm 圆线、1.8 mm 气隙；p.1/p.8：10 kHz–1 MHz 相对实测偏差 <5%，传统 2D 在 >0.1 MHz 相对误差 >5%；Table II 给磁势降/磁阻等；p.9 EC2834 案例 | 研究对象为单层**圆线**电感（EE28/EC2834，0.6 mm 圆线），非 PCB 平面绕组；v016 N1 已因同类原因未入表；本次仍不纳入（可作圆线 2D FEM 偏差后续候选） |
| N7 | `A4HMX9MM` 同文其他数值：p.1/p.8 半载 97.7%、p.6 Table 2 Lr 4.7 µH / Lm 100 µH；`AB67DL37` 同论文其他数值：p.96 1 kW 满载 97.5% / 峰值 98.15%、p.48 Q3D 端接环 Ls = 3.1 nH / Rs = 4.4 mΩ（0.5–1.5 MHz 平均）、p.50 1.41 Ω/714 mΩ、p.31 旧端接 6.81 mΩ/176.4 nH | 均已回原页核对 | 同一物理量/同源变体已写入对应入表条的 `conditions`/`notes`（半载效率、替代电容值、旧端接值、Q3D 端接环等），按“同源同工况不重复”不再拆条；AB67 论文已有 3 条独立量，避免过度集中于单篇 |
| N8 | `5VPUE5IT` 同文 p.8–9 实测对比（Fig. 16/17，Agilent 4294A，100 Hz–1 MHz，ELP43/N49 2 匝 3 层并联，dy = 0.01 / 4.2 mm） | 实测总电阻、提取磁芯等效电阻与绕组电阻曲线；正文称低频差异来自 PCB 过孔/连接走线寄生电阻与铜厚公差；dy = 4.2 mm 时平均电流假设在高频明显偏差 | 实测 AC 电阻仅曲线无数字表；按规则不数字化；仅 Table II 的模型 vs 2D FEM 数值（3.8%/5.5%/24.7%）入表（#6） |
| N9 | `4W3E8MYL` / `HJ2P2CWV`（易哲嫄 等，中国电机工程学报 2025，`10.13334/j.0258-8013.pcsee.241975`）；`QWHPXGDT` / `3B3X64VA`（刘开元 等，中国电机工程学报 2025，`10.13334/j.0258-8013.pcsee.241191`）；`JQ5KT5DV` / `2K7PVS84`（Papadopoulos 等，IEEE JESTIE 2025，`10.1109/jestie.2025.3564119`） | 4W3E8MYL：100 kW 高频变压器（Litz 线、非平面），53 kW、1000/750 V、21 °C 自然冷却实测绕组 91.9 °C / 磁芯 94.4 °C、效率约 97.7%；QWHPXGDT：中柱分布式气隙磁集成 UU/AM 磁芯（非平面/PCB），3 台样机 LCR 实测漏感验证（100 kHz）；JQ5KT5DV：多层矩形平面绕组电感估算，约 6000 仿真样本、实测至 50 kHz | 4W3E8MYL 与 QWHPXGDT 均为非 PCB/非平面绕组的线绕大功率变压器（Litz/铜导线），与平面变压器主题不符；JQ5KT5DV 是电感估算模型且实测只到 50 kHz、无 AC 电阻/漏感（变压器）基准；均未入表 |
| N10 | `2X8XUSQQ` / `NRR7EJAH`（中国专利 CN 119475677 A，2025）p.1–4 | 平面变压器通孔阵列 AC/DC 损耗计算方法：通孔阵列 N×M 数学模型、电流分布参数 k、Biot-Savart 计算表面切向场与 AC/DC 损耗公式 | 专利权利要求/方法公式，所查页面未见具体实测/仿真数值基准；不把方法当数据点 → 未入表 |

> 说明：上述候选页均已只读打开原 PDF 核对（文本层检索 + 原页阅读；`WE35VKUG` p.7/p.9 与 `Ewald` p.7 另做局部渲染图核对表格/图片）。未入表不等于无价值。OA 类并行新文件（`oa_benchmark_extracts_v017.jsonl` 等）由其他交付线负责，本文件未使用、未修改这些文件。

## 4. 与 v014 + v015 + v016 合并统计（仅合并四份人工整理文件）

- **总数**：v014 10 + v015 10 + v016 10 + v017 10 = **40 条**；来源为 **31 篇不同文献/文档**（v014 8、v015 8、v016 8、v017 8）。**去重后 21 个 DOI**（v014 6、v015 5、v016 6、v017 5；跨版本无新增 DOI 交集问题，v014–v016 既有交集仅 `10.18618/rep.e202623`）+ **10 篇无 DOI 文档**（v014 2：Fineline、Dixon；v015 3：Ferroxcube、Power Integrations、TI AN-2020；v016 2：NREL 预印本 `NSASLEZA`、Siemens 白皮书 `YH3S72YV`；v017 3：Prakash 2021 硕士论文 `AB67DL37`、Brooks & Adam 2019 `7MENCLHT`、Infineon 2026 用户指南 `GVQ4LAQX`）。`case_id` 重叠 0；`(DOI, value_si, unit_si)` 重叠 0；`(zotero_key, attachment_key, quantity)` 重叠 0；`(zotero_key, attachment_key, value_si, unit_si)` 重叠 0。
- **按主题**（v014 / v015 / v016 / v017 / 合并 / 合并占比）：

| 主题 `topic` | v014 | v015 | v016 | v017 | 合并 | 合并占比 | 说明 |
|---|---:|---:|---:|---:|---:|---:|---|
| `planar_winding_ac_resistance` 平面绕组 AC 电阻 | 3 | 3 | 2 | 3 | **11** | 27.5% | v017 增 Prakash 2021 实测原边折算 1 MHz 等效电阻 642 mΩ、3D-FEA 副边 1.37 mΩ、Ruzicka 2026 空心 PCB 螺旋 2 MHz Q 17.98 |
| `ac_resistance_model_deviation` 模型偏差 | 1 | 0 | 2 | 2 | **5** | 12.5% | v017 增 Luo 2026 2D 模型 vs 2D FEM 24.7%@1 MHz、Ewald 2024 aF2D vs 实测 ≤15% |
| `dowell_model_deviation` Dowell 偏差 | 1 | 0 | 0 | 0 | **1** | 2.5% | Shen 2026 利兹线 6%（非 PCB 箔） |
| `leakage_inductance` 漏感 | 0 | 2 | 2 | 0 | **4** | 10.0% | v016 止；v017 未新增（Prakash 2021 的 36.6 nH 作为 #3 的伴随量记入 conditions，不单独计条） |
| `converter_loss` 变换器总损耗 | 0 | 1 | 0 | 2 | **3** | 7.5% | v017 增 Zhou 2026 3 kW LLC 满载 96.9%（变换器级效率）、Infineon 2026 6 kW 参考板 97.08% |
| `winding_loss` 平面绕组损耗 | 0 | 0 | 1 | 1 | **2** | 5.0% | v017 增 Ji 2025 三相平面变压器改良磁芯 ANSYS 绕组损耗 8.63 W |
| `transformer_loss` 变压器总损耗 | 0 | 0 | 1 | 0 | **1** | 2.5% | Mukherjee 2021 中压平面变压器预测 55 W |
| `planar_transformer_thermal` 平面变压器温升/热 | 0 | 3 | 1 | 1 | **5** | 12.5% | v017 增 Prakash 2021 1 kW/400 kHz 实测磁芯最高 53 °C（环温未报） |
| `via_ac_resistance` 过孔 AC 电阻 | 2 | 0 | 0 | 0 | **2** | 5.0% | Ranjram 2019 两条 2D 仿真 |
| `via_thermal` 过孔热阻/温度 | 2 | 1 | 0 | 1 | **4** | 10.0% | v017 增 Brooks 2019 实测单过孔温度 109 °C（27 mil 走线/6.65 A） |
| `via_dc_resistance` 过孔 DC 电阻 | 0 | 0 | 1 | 0 | **1** | 2.5% | Siemens 2022 桶电阻解析 3.47 mΩ |
| `core_loss` 磁芯损耗 | 1 | 0 | 0 | 0 | **1** | 2.5% | Dixon 3F35 单点 45 mW/cm³ |
| **合计** | **10** | **10** | **10** | **10** | **40** | **100%** | |

- **按证据类型 / 实测 vs 仿真比例**：

| `source_kind` | v014 | v015 | v016 | v017 | 合并 | 归并口径 | 合并占比 |
|---|---:|---:|---:|---:|---:|---|---:|
| `PAPER_EXPERIMENT` | 3 | 4 | 3 | 5 | **15** | 实测/实测锚定（论文实验） | 37.5% |
| `ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT` | 0 | 1 | 0 | 1 | **2** | 实测（厂商/技术指南，含热像/热电偶） | 5.0% |
| `MANUFACTURER_DESIGN_REPORT_MEASUREMENT` | 0 | 1 | 0 | 1 | **2** | 实测（厂商参考设计/参考板报告） | 5.0% |
| `PAPER_SIMULATION` | 4 | 3 | 6 | 3 | **16** | 仿真/预测（含 FEM/3D、解析 vs FEA、模型 vs 2D FEM） | 40.0% |
| `PAPER_ANALYTICAL_MODEL` | 1 | 0 | 0 | 0 | **1** | 解析模型 | 2.5% |
| `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` | 1 | 1 | 1 | 0 | **3** | 工程解析计算 | 7.5% |
| `ENGINEERING_PRESENTATION` | 1 | 0 | 0 | 0 | **1** | 工程演示（读曲线） | 2.5% |
| **合计** | **10** | **10** | **10** | **10** | **40** | | **100%** |

- **归并比例**：**实测/测量类 = 19/40（47.5%）**（v014 3/10 = 30%；v015 6/10 = 60%；v016 3/10 = 30%；v017 7/10 = 70%）；**仿真类 = 16/40（40.0%）**（v014 4/10；v015 3/10；v016 6/10；v017 3/10）；**解析/工程计算类 = 4/40（10.0%）**（v014 2/10；v015 1/10；v016 1/10；v017 0）；**工程演示 = 1/40（2.5%）**。
- **口径敏感性**：v017 的 `ewald2024_af2d_fringing_error_le_15pct` 数值是 aF2D 解析边缘场模型相对**实测**的偏差，归 `PAPER_EXPERIMENT`（实测锚定）；若按“被评估对象是解析模型”归入仿真，则 v017 实测/仿真 = 6/4（60%/40%），合并 = 实测 18/40（45.0%）、仿真 17/40（42.5%）、计算 4/40、演示 1/40。`luo2026...` 为模型 vs 2D FEM 始终计入仿真；`infineon2026...` 虽为厂商文档但数值为实测效率，计入实测类；`ji2025...` 为纯仿真计入仿真类。
- **年份分布**：2001（3）、2006（1）、2013（2）、2017（1）、2019（3）、2020（1）、2021（5）、2022（1）、2023（1）、2024（1）、2025（7）、2026（14）；合并 2001–2026，2025–2026 共 21 条（52.5%）。v017 跨 2019–2026（2019×1 Brooks；2021×3 Prakash；2024×1 Ewald；2025×1 Ji；2026×4 Zhou、Luo、Infineon、Ruzicka）。
- **工况字段覆盖**：显式 `frequency_hz`：v014 7/10、v015 7/10、v016 9/10、v017 8/10 → 合并 **31/40（77.5%）**；v017 无 `frequency_hz` 的 2 条为 #4 Brooks（DC/热试验走线与过孔）与 #9 Ewald（全频段误差上界，无单一频点）。铜厚/镀层：v017 明确数值的有 #1（正文未给铜厚，仅说明 4 层 PCB）、#3（未给铜厚）、#4（0.5 oz + 1.0 oz 镀铜）、#5（3 oz 铜）、#6（70/61/61/61/61/70 µm）、#7（原边 3 oz / 副边与屏蔽 2 oz）、#8（35+25 µm）、#10（未列）；#2 与 #9 同源/材料条件见上文；具体缺口逐条写入 `scope_limits`。
- **quote 长度**：v017 为 27–239 字符（全部 ≤300；最短为 #8 Table 5 单行 `Spiral 1 17.98 ± 0.09 19.65`，最长为 #7 Infineon 239 字符）；合并后 27–276 字符（v014 66–204，v015 38–232，v016 102–276）。

## 5. 对当前 FEMM / Dowell / Maxwell / 解析模型（L0/L1）的可用性映射

> 本节只是“能否/如何用于校验”的评估，**未运行** PM-DOS 任何模型去复现这些基准。当前仓库能力边界（AGENTS.md §4、`docs/architecture/status_matrix.md`）：`analytical/eddy.py` 为 1-D 单板 AC 因子 `Rac/Rdc = Re[z·coth(z)]`（等价 Dowell m=1 箔片，需铜厚/频率/电阻率）；`analytical/thermal.py` 为稳态 1-D 导热/单过孔桶与套筒热阻（无对流/辐射/走线平面热沉/器件耦合）；`analytical/loss_budget.py` 组合 L1 箔层损耗、L0 Steinmetz 磁芯损耗与集总过孔/铜排 DC 损耗（明确不含端接、气隙边缘场、3D 集流、热反馈/冷却）；FEMM 2-D AC 探针仅验证过单箔 10×0.5 mm、0/100/400 kHz 及 V0.1.6 的 1 MHz 单箔/双箔/多层孤立 coupon（不含磁芯/过孔/端接/3-D）；Maxwell 3-D 仅有单铜块/双箔/2via 简化 coupon；无平面变压器漏感/矩阵变压器端接网络/热网络/3-D 全绕组模型。

| # | case_id | 当前模型可直接验证？ | 理由（已有参数 / 缺口 / 建议） |
|---:|---|---|---|
| 1 | `prakash2021_transformer_rac_measured_1mhz_642mohm` | **不可直接**（未来矩阵变压器阻抗/端接模型目标） | 1 MHz 超出旧 0–400 kHz 探针域（V0.1.6 单箔已到 1 MHz，但仍是单箔孤立 coupon）；对象为四柱矩阵变压器整变压器等效电阻（16:1 原边折算，含分裂输出电容 Ls/Rs 并联谐振、端接、磁芯损耗支路），仓库无矩阵变压器/分裂电容谐振/端接网络模型；缺完整绕组版图、铜厚、层叠与电容寄生参数。仅能作 1 MHz 量级参考与“输出电容选择可使电阻近翻倍”的边界警示 |
| 2 | `prakash2021_transformer_core_temp_measured_1kw_53c` | **不可直接**（热设计量级参考） | 53 °C 为带 400 LFM 风冷、无散热器的整机热像结果；仓库 `thermal.py` 仅 1-D 导热/单过孔热阻，不含对流、翅片/风道、磁芯-绕组-PCB 耦合热网络与损耗分布；正文未报环境温度、未分解磁芯/绕组损耗、未给热边界条件，无法由当前模型算出 53 °C |
| 3 | `prakash2021_secondary_winding_rac_fea_1p37mohm_1mhz` | **不可直接**（3-D FEA 目标） | 1 MHz 对象为四柱矩阵变压器副边绕组 + 改良端接（SR/电容直接贴绕组、免端接过孔），需完整 3-D 版图/端接几何；FEMM 2-D AC 探针只能做单箔/双箔/多层孤立 coupon，不能重建四柱矩阵绕组与端接；Maxwell 3-D 仅有单块/双箔/2via；缺线宽/铜厚/激励数值。可作未来 3-D 端接/winding FEA 对比目标（旧端接 6.81 mΩ → 改良 1.37 mΩ、Lk 176.4 → 36.6 nH） |
| 4 | `brooks2019_via_temp_measured_109c_6p65a` | **不可直接**（仅可做假设下的量级/敏感性检查） | 几何（10 mil 孔、约 60 mil FR4、1 oz 镀铜、27 mil 走线、6.65 A）可输入 `thermal.py` 做单过孔桶/套筒 1-D 热阻与温升估算，但该模型无对流/辐射边界、无走线平面热沉、无 FR4 导热系数/环境温度/换热系数输入（论文也未给环温与微切片实际尺寸），无法复现实测 109 °C（走线 114 °C，孔温低于走线）。可作 `thermal.py` 扩展走线-过孔耦合/对流前的边界警示与量级参考 |
| 5 | `zhou2026_fractional_turn_llc_efficiency_96p9pct_3kw` | **不可直接**（变换器级效率量级参考） | 3 kW、400 V→12 V、300 kHz LLC，两个 1/4 匝平面变压器 ISOP；96.9% 为变换器级实测效率（含器件、谐振电感、PCB 互连等）；仓库 `loss_budget.py` 可做给定完整层/电流/磁芯的箔层+磁芯+过孔损耗算术，但论文未给磁芯牌号、完整叠层、器件损耗与温度，无法由输入重建 96.9%；可作 3 kW 级 LLC/平面变压器损耗预算合理性量级对照，不能当变压器单独损耗 oracle |
| 6 | `luo2026_2d_winding_model_error_24p7pct_1mhz` | **不可直接；但高度相关的 2-D FEMM/Dowell 边界警示** | 该 24.7% 是论文自研 2D 数值方法 vs COMSOL 2D FEM 的误差，仓库未实现该 2D 模型；其几何（ELP43/N49、2 匝、每匝 3 层、6 层铜厚 70/61/61/61/61/70 µm、气隙 0.45 mm、41 频点）相对完整，可作为未来把 `ac_probe` 扩展到多导体/并联层/有气隙磁芯 2-D coupon 的建模目标；当前 FEMM 2-D AC 只验证单/双箔/多层孤立 coupon，不能直接复现 24.7%；论文同时给出 1D 模型在 >10 kHz 相对 2D FEM 误差 >20%，对 L1/Dowell 与 2-D 探针外推是直接警示 |
| 7 | `infineon2026_ref6kw_800v12v_efficiency_97p08pct_6kw` | **不可直接**（高功率变换器级效率量级参考） | 6 kW、800 V→12 V、780 kHz、12 层 PCB 平面矩阵变压器 + GaN/SR + 外部液冷；97.08% 为变换器功率级实测效率，仓库无 12 层矩阵变压器 3-D 损耗/器件损耗/液冷热模型；论文无变压器单独损耗/温度数值表；可作 6 kW 级系统损耗预算与“平面矩阵变压器高功率密度”量级参考，不能直接复算 |
| 8 | `ruzicka2026_aircore_pcb_spiral_q_17p98_2mhz` | **不可直接；但几何完整度最高，适合作为未来 3-D 实测目标** | 空心 2 层 PCB 螺旋 2×10 匝、1 mm 线宽、35+25 µm Cu、1.6 mm 板、内/外径 2.1/26 mm、层距 1.55 mm、中心 1 mm 过孔（Tables A1/A2）齐全；但 2 MHz 超出当前 FEMM 探针 1 MHz 上限，且螺旋为 3-D 全绕组（含转角、层间过孔），当前 FEMM 2-D 单箔/FEMM 多层 coupon 与 Maxwell 简化 coupon 不能重建；`geometry/spiral.py` 仅理想 Rdc/中心线长度，缺完整转角/间距定义，不能直接复算 L = 2864.70 nH、Rdc = 263.2 mΩ 与 Q = 17.98。建议作为未来 Maxwell 3-D 空心螺旋或 2-D 轴对称/多层扩展的首选实测校验包（先用 Rdc/L 校验几何，再校验 2 MHz Q） |
| 9 | `ewald2024_af2d_fringing_error_le_15pct` | **不可直接**（fringing 解析模型/气隙箔片 2-D 建模目标） | 仓库未实现 aF2D/iF2D 或其它气隙边缘场解析箔损模型；`analytical/eddy.py`/Dowell 为无气隙 1-D 单板，`loss_budget.py` 明确排除气隙边缘场；FEMM 2-D AC 探针只有 10×0.5 mm 单箔且无磁芯/气隙结构；且本条只是 ≤15% 上界，精确逐频误差在 [9]。可作未来实现 fringing 解析式或 FEMM 2-D 有气隙箔片 coupon 时的误差上界/验证方向 |
| 10 | `ji2025_three_phase_planar_winding_loss_sim_8p63w` | **不可直接**（三相平面变压器仿真量级参考） | 8.63 W 为 ANSYS 瞬态磁仿真三相集成变压器改良磁芯的绕组损耗；仓库 `loss_budget.py`+Dowell L1 可计算给定箔层/电流的绕组损耗，但论文所查页面未给 PCB 铜厚、层数、完整三相绕组与激励，且三相集成磁芯的三维磁路/共模磁通与波形非正弦，当前 L1/L2 无法重建；可作 600 W/700 kHz 三相平面变压器绕组损耗量级参考 |

**汇总**：v017 的 10 条中**没有 1 条可由当前 PM-DOS 现有 L0/1-D/FEMM/Maxwell 模型直接精确复算**；相对最接近“部分可用/未来可扩展”的是 #8 Ruzicka（几何/铜厚/测试条件完整，适合作为未来 3-D Maxwell 或几何 Rdc 模块的实测目标，但当前模型不能直接给出 Q）、#6 Luo（对 2-D FEM/Dowell 外推的量化警示，几何可作未来多导体 2-D coupon）、#4 Brooks（可用 `thermal.py` 在补充假设下做单过孔 1-D 热阻量级/敏感性检查，但缺环温、FR4 k、对流与走线热沉而不能复现 109 °C）、#9 Ewald（fringing 模型缺失的上界参考）、#10 Ji（loss_budget 可做假定性量级检查但缺层/铜厚/磁芯参数）。合并 40 条中，可直接进入当前 L0 解析复算的仍只有 v014/v015/v016 已识别的少数工程计算/热阻点（Fineline 193 K/W、TI AN-2020 261 K/W、Dixon 3F35 45 mW/cm³、Siemens 2022 过孔桶 DC 电阻 3.47 mΩ，以及 v016 `curated_benchmark_reproduction_v016` 中 `REPRODUCED_L0` 的 Fineline/TI 两条）；v017 未新增可直接 L0 复算的点，这与本轮优先选取实测/仿真平面变压器与模型偏差基准（多为 3-D、多物理场或变换器级）的口径一致。其余合并条目属需 3-D FEA/热网络/矩阵变压器端接模型或缺失几何参数，只能作量级/方向参考；硬件仍为 `NOT_RELEASED`。

## 6. 校验、警告与测试

1. **数据集全量校验（临时输出，未覆盖正式 artifact）**：
   - 命令：`python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v017_curated_preview.json`
   - 结果（本次实际运行）：**VERIFIED (exit 0)**；`datasets/` **29 个文件 / 976 条记录 / 0 failures / 90 warnings**。其中 `datasets/literature/curated_benchmark_points_v017.jsonl`：**10 条 / 0 failures / 5 warnings / VERIFIED**，SHA-256 `9339c5cb7891255feba5e50cb7e7ab8a36420dd88eb9ea8499e2700ef40f20b2`（40,457 字节）；v014（`ce8eda8a…38e5`，6 warnings）、v015（`03fb909e…872c`，5 warnings）、v016（`94422d19…0cf5`，5 warnings）哈希与内容未变。
   - **并行新文件（未修改，仅报告）**：本次校验时 `datasets/` 相对 v016 交付时（26 文件 / 912 条 / 84 warnings）出现并行交付线新文件 `datasets/literature/oa_benchmark_extracts_v017.jsonl`（48 条，0 failures / 6 warnings，均 duplicate_doi）与 `datasets/literature/oa_benchmark_manifest_v017.json`（6 条，0 warnings）；加上本文件 10 条后为 29 文件 / 976 条（26 + 2 + 1）。本任务只写负责的 3 个文件，未修改这些并行文件、旧 v014–v016 数据或任何 v013/Zotero 文件。
   - **本文件自身的 5 条 WARN 均为 `duplicate_doi`**（全库计数，含 v013 片段）：`10.13334/j.0258-8013.pcsee.250539`（行 5，全库 6 次）、`10.1109/tpel.2026.3653171`（行 6，6 次）、`10.3390/electronics15071451`（行 8，6 次）、`10.1109/tpel.2024.3368145`（行 9，6 次）、`10.13334/j.0258-8013.pcsee.241835`（行 10，6 次）。审阅结论：这些 DOI 已存在于未整理的 `zotero_numeric_extracts_v013.jsonl` 片段（每条 5 条片段）；v017 每条对应 1 条独立人工整理基准，同文多条（仅 AB67DL37 3 条）分别对应不同物理量/方法/页码/工况，**不是重复记录**。全库其余 warnings 为既有 `duplicate_doi`（v013 片段/OpenAlex 等）、`absolute_path`（13 条，均为 MKF 文件既有 POSIX 注释路径，v017 无路径警告）、`unsupported_file_type`（3 条，既有 `.h`/`.tab` 非 JSON 文件）及并行 OA v017 摘录文件的重复 DOI；无 FAIL，无新增非 JSON 文件。
2. **测试**：`python -B -m unittest tests.test_curated_benchmark_points_v017 -v`（结果见下）
   - 覆盖：strict JSON / 字段类型 / `value` 与 `value_si` 严格为正且有限 / 单位白名单与换算一致性（mohm、degC、%、W、无量纲 1）/ `source_kind` 与 `topic` 白名单 / DOI 或 `<ZOTERO_DATA>/storage/<attachment>/<filename>` 占位符 `source_url` / `zotero_key`、`attachment_key`、`pdf_sha256`（16/64 位小写十六进制）、`pdf_filename`、`page` / ISO-8601 `retrieved_at` / `verification_status` 与 `status` / `provenance` 对象 9 个键与顶层定位字段一致且 `full_text_copied=false`、`pdf_modified=false`、`quote_normalization` 口径一致 / quote 非空、单行、≤300 字符、含数字且含报告数值 / `notes` 显式包含 “Independent quantity” / 无绝对路径与 `file://` / 每条经 `validate_record` 无 failure 且无 warning / 临时副本经 `validate_root` 为 VERIFIED / 来源 `pdf_sha256` 与 `pdf_filename` 与只读 v013 manifest 一致 / v014、v015、v016 旧文件 SHA-256 未变 / 与 v014–v016：`case_id`、`(DOI, value_si, unit_si)`、`(zotero_key, attachment_key, quantity)`、`(zotero_key, attachment_key, value_si, unit_si)` 均不重复 / v017 内部 quantity、DOI+value、同源 value 唯一 / 每个 `case_id` 在本文件出现 / 坏合成行会被拒绝（仅内存构造，不写数据集）。
   - **空文件行为**：`_require_content([])` 抛出显式 `SkipTest`（消息包含 `UNVERIFIED`、`skipped`、`synthetic rows must not be substituted`）；`_load_rows` 对空临时文件返回 `[]`，不生成任何替代/合成基准行。
   - 结果：**Ran 16 tests — OK（16/16 通过）**（11 个内容测试：范围/只读、schema/单位/quote、唯一性与 locator、来源哈希与 v013 manifest 一致、v014–v016 未变、跨版本不重复、v017 内部独立量唯一、主题/证据类型覆盖、逐条 `validate_record` 无 warning、临时副本整体 VERIFIED、文档交叉引用；5 个辅助测试：单位换算、主题/无量纲单位白名单、空行 skip 消息、空临时文件加载、坏合成行拒绝）。
3. **生成期回查（一次性，脚本在 `<TEMP>`，未入仓库）**：10/10 条实际文件 SHA-256 前 16 位与记录/manifest 一致；10/10 条 quote 在指定页归一化文本中为连续子串；10 条值/单位/quote 长度（27–239）自检通过；`Zhou`/`Ji` 两条中文引文按 §1 私用区空白字形 `U+F020 → 空格` 归一化后逐字一致；`WE35VKUG` p.7/p.9、`Ewald` p.7 仅作候选核对渲染，未入结构化数据。
4. **未做/边界**：未运行 PM-DOS 任何模型去复现这些基准；未修改 v014–v016 数据、`artifacts/validation/*`、`artifacts/test_log.txt`、`artifacts/DELIVERY_MANIFEST.json`、并行 OA v017 文件或任何 v013/Zotero 文件；未做 git commit/push；测试与本文档只能证明数据/字段/引文与来源页一致，不证明模型精度或硬件可放行。

## 7. 可复现检索方式

以下命令只读；`<ZOTERO_DATA>` 指本机 Zotero 数据目录（只读，不写入仓库）。

```powershell
# 1) 按 case_id 查看 v017 记录（含 quote / conditions / provenance / scope_limits）
python -X utf8 -c "import json; [print(json.dumps(json.loads(l), ensure_ascii=False, indent=1)) for l in open('datasets/literature/curated_benchmark_points_v017.jsonl', encoding='utf-8') if 'ruzicka2026_aircore_pcb_spiral_q_17p98_2mhz' in l]"

# 2) 只读回查原 PDF 页（page 为 1-based；先核对 sha256 前 16 位 = 记录中的 pdf_sha256）
python -X utf8 -c "import fitz, hashlib, re, sys; att, fn, pg = 'G3RSPTRL', 'PCB_2026_toroid_a6a02a2.pdf', 15; p = sys.argv[1] + '/storage/' + att + '/' + fn; print(hashlib.sha256(open(p, 'rb').read()).hexdigest()[:16]); text = re.sub(r'\s+', ' ', fitz.open(p)[pg - 1].get_text('text')).strip(); print('Spiral 1 17.98 ± 0.09 19.65' in text)" "<ZOTERO_DATA>"

# 3) 测试与校验（临时输出，不覆盖 artifacts/validation/）
python -B -m unittest tests.test_curated_benchmark_points_v017 -v
python -B -m unittest tests.test_curated_benchmark_points_v016 -v
python -B -m unittest tests.test_curated_benchmark_points_v015 -v
python -B -m unittest tests.test_curated_benchmark_points -v
python -B scripts/validate_datasets.py --output <TEMP>/datasets_validation_v017_curated_preview.json
```

- 定位表：`zotero_numeric_manifest_v013.json` 的 `scanned_pdfs[]`（按 `zotero_key + attachment_key` 取 `pdf_filename`、`pdf_sha256`、`pages`）。
