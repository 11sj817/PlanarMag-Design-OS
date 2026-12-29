# 文献验证基准点人工整理（v0.1.8 / curated benchmarks v018）

- **整理 / 核对时间（UTC）**：2026-12-29，`retrieved_at = 2026-12-29T06:00:00Z`
- **结构化数据**：`datasets/literature/curated_benchmark_points_v018.jsonl`（**10 行**，42,364 字节，SHA-256 `0895e60c90706c8f298c767b7e4002877447fffdfa664d06915949e04ab2e800`）
- **测试**：`tests/test_curated_benchmark_points_v018.py`（只读校验 schema / 正数 / 单位白名单与换算（含新增 V、MHz、pF）/ 来源哈希与 v013 manifest 一致性 / 可选本地 PDF 实际 SHA-256 前缀核对 / provenance / quote / 与 v014–v017 四版的 `case_id`、DOI+value、同源 quantity、同源 value 及来源不重复 / v014–v017 旧文件 SHA-256 未变 / 与本文档交叉引用；空文件显式 skip 并标 UNVERIFIED）
- **上一版（未改动）**：
  - `datasets/literature/curated_benchmark_points_v014.jsonl`（10 行，SHA-256 `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5`）、`docs/research/curated_benchmarks_v014.md`
  - `datasets/literature/curated_benchmark_points_v015.jsonl`（10 行，SHA-256 `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c`）、`docs/research/curated_benchmarks_v015.md`
  - `datasets/literature/curated_benchmark_points_v016.jsonl`（10 行，SHA-256 `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`）、`docs/research/curated_benchmarks_v016.md`
  - `datasets/literature/curated_benchmark_points_v017.jsonl`（10 行，SHA-256 `9339c5cb7891255feba5e50cb7e7ab8a36420dd88eb9ea8499e2700ef40f20b2`）、`docs/research/curated_benchmarks_v017.md`
- **上游未整理片段**（只读引用，不改写）：
  - `datasets/literature/zotero_numeric_extracts_v013.jsonl`（496 条，`UNVERIFIED_SNIPPET_NOT_CURATED`）
  - 只读映射：`datasets/literature/zotero_numeric_manifest_v013.json`（`scanned_pdfs[]` 共 114 条，给出 `zotero_key / attachment_key / pdf_filename / pdf_sha256(16 位前缀) / pages`）
- **条目状态**：10 条全部为 `verification_status = "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET"`、`status = "CURATED_NOT_REPRODUCED"`。这表示**数值、单位、工况已回到原始 Zotero PDF 指定页（1-based PDF 物理页）人工核对、引文可回查**，**不表示** PM-DOS 任何模型已复现这些基准，也不构成设计规则或硬件放行（硬件仍为 `NOT_RELEASED`）。

## 1. 方法与口径

1. **候选来源与去重**：在 v014–v017 共 40 条（31 篇来源）基础上，以 v013 的 496 条 Zotero 片段为索引，并对 75 组未在 v014–v017 使用的 Zotero PDF 做只读关键词检索（温升/热阻/thermal、partial discharge/creepage/clearance、common-mode/parasitic capacitance、AC resistance/winding loss、via 等），回到原 PDF 指定页定向核对。优先选择**热/温升/热阻、绝缘/局放、EMC/寄生电容/共模、平面/PCB 绕组 AC 损耗、过孔电流**等实测或仿真基准；上限 10 条；实际入表 **10 条**，来自 **7 篇全新来源**（`K3SILX3A` 3 条、`P4ZQKGRG` 2 条，`E9HZ68IE`、`9TNGQ2SG`、`LHRGSIHV`、`FTTK36PD`、`TAHBI6HW` 各 1 条），全部为 v014–v017 未使用过的新来源。`case_id`、`(DOI, value_si, unit_si)`、`(zotero_key, attachment_key, quantity)`、`(zotero_key, attachment_key, value_si, unit_si)` 与 v014–v017 均无重复。
2. **入表门槛**：数值、单位、关键工况（频率 / 几何 / 铜厚或镀层 / 材料 / 电流或功率 / 温度 / 气压高度等）与证据类型（实测 / 仿真 / 模型计算）均可从原页确认；quote 为指定页文本层经空白归一化后的**连续原文子串**（≤300 字符；v018 实际 55–225 字符）。仅以图线给出、表格为图像、相对百分比无绝对值、或条件缺失无法确认的候选不入结构化表（见 §3）。
3. **quote 归一化与特殊字符**：将 PDF 文本层中的连续空白（空格/换行/制表）折叠为单个空格、去首尾空白；另将私用区空白字形（`U+F020` 等）归一化为单个空格。不修正原文拼写、连字或符号：`K3SILX3A` p.10 的 `µH`、`℃`，`P4ZQKGRG` p.21 的 `◦C`（U+25E6 白色圆点，非度符号），`LHRGSIHV` p.10 的 `58.1◦C`，`TAHBI6HW` p.16 的 `mΩ`（U+2126 欧姆符），`N6UIL57B` p.16 的 `Ω`（U+03A9）与 `≈` 均按文本层原样保留。每条 `provenance.quote_normalization` 记录同一归一化口径；生成时逐条以该口径回查指定页（10/10 子串一致）。
4. **单位口径**：`value` / `unit` 保留原文报告单位（`mohm` 为 `mΩ` 的 ASCII 写法，`uH` 为 `µH`，`degC` 为 `°C`，`%` 为百分数，`1` 为无量纲）；`value_si` / `unit_si` 为换算值（mΩ × 1e-3 = Ω；uH × 1e-6 = H；MHz × 1e6 = Hz；pF × 1e-12 = F；V、W、degC 因子为 1）。v018 在测试白名单中新增 3 个单位：`V → V`、`MHz → Hz`、`pF → F`。整理者计算的比值、差值、百分比只在 `conditions`（键名以 `curator_` 开头）和 `notes` 中给出，并标明为整理者计算。
5. **字段与 provenance**：v018 每条记录与 v017 **逐字段同 schema**（27 个顶层字段与 9 个 `provenance` 子字段，键集合一致）：`attachment_key`、`case_id`、`conditions`、`doi`、`license_note`、`notes`、`page`、`pdf_filename`、`pdf_sha256`、`provenance`、`quantity`、`quote`、`retrieved_at`、`scope_limits`、`source_kind`、`source_url`、`status`、`title`、`topic`、`unit`、`unit_si`、`usage`、`value`、`value_si`、`verification_status`、`year`、`zotero_key`；`provenance` 含 `source_type = "ZOTERO_PDF_PAGE"`、同一组定位字段、`quote_normalization`、`full_text_copied = false`、`pdf_modified = false`。未新增顶层字段或 provenance 子字段。
6. **主题词表（`topic`）**：沿用 v016/v017 的 12 个主题标签，并为 v018 新覆盖的 6 类量新增标签：`partial_discharge`（局部放电/PDIV，1）、`common_mode_inductance`（共模扼流圈电感/共模，1）、`parasitic_capacitance`（寄生电容/自谐振，2）、`planar_winding_thermal`（平面 PCB 绕组热/温升，1）、`pcb_conductor_thermal`（PCB 导体/母排热，1）、`via_current`（过孔电流拥挤/相电阻，1）。v018 另使用 3 个既有标签：`planar_transformer_thermal`（1）、`winding_loss`（1）、`planar_winding_ac_resistance`（1）。测试白名单与本文档同步（共 18 个标签）。
7. **独立量（independent_quantity）**：不新增字段，直接以 `quantity` 作为独立量标识，并在每条 `notes` 中写明明示语句 “Independent quantity: …”。同文多条的独立量分别为：`K3SILX3A` 3 条 = 50,000 ft 低气压舱实测局放起始电压 PDIV（603 V）、100 kHz 实测共模电感（94.3 µH）、50,000 ft / 190 A 条件下热模型/优化给出的 PCB 稳态温度（108.5 °C）——物理量、方法、证据类型不同；`P4ZQKGRG` 2 条 = Ansys Q3D 提取的母排寄生电容 `CN_SW`（7.4 pF）、100 A DC 下实测母排热点温度（97.6 °C）——一条仿真、一条实测，物理量不同。不是换名重复。
8. **`source_kind` 归类口径（锚定原则）**：数值的参照基准是**实测** → `PAPER_EXPERIMENT`；数值为**仿真/FEA/模型计算**输出 → `PAPER_SIMULATION`。据此：`K3SILX3A` 的 PDIV 与共模电感为实测 → `PAPER_EXPERIMENT`；其 Table V 的 PCB 温度 108.5 °C 来自自然对流热模型/优化迭代（实测热电偶曲线仅 Fig. 31，无数值表）→ `PAPER_SIMULATION`；`E9HZ68IE` 的 128.31 MHz 为阻抗分析仪实测自谐振频率 → `PAPER_EXPERIMENT`（120.04 pF 仅为 EQS 估计，置于 `conditions`）；`P4ZQKGRG` 的 `CN_SW` 7.4 pF 为 Q3D 提取 → `PAPER_SIMULATION`，热点 97.6 °C 为 FLIR 热像实测 → `PAPER_EXPERIMENT`；`N6UIL57B` 为 ANSYS Maxwell 3D 涡流场 FEA → `PAPER_SIMULATION`；`LHRGSIHV` 58.1 °C 为热像实测 → `PAPER_EXPERIMENT`；`FTTK36PD` 4.8 W 为 Ansys Maxwell 3D 仿真 → `PAPER_SIMULATION`；`TAHBI6HW` 22.1 mΩ 为阻抗分析仪实测 → `PAPER_EXPERIMENT`。v018 归并：实测 6 / 仿真 4。
9. **只读合规**：Zotero 库与 PDF 均未修改；PDF 仅用 PyMuPDF 只读打开核对，未复制进仓库；生成用脚本仅保存在 `<TEMP>`。每条 `pdf_sha256`（16 位前缀）均与实际文件 SHA-256 及 v013 manifest 核对一致（10/10）；10/10 条 quote 在指定页归一化文本中回查为连续子串。无全文/整表/整段复制（最长摘录为 225 字符的 Table 4.2 三列数据行）。

## 2. 入表条目清单（10 条；7 篇新来源，其中 2 篇各 2–3 条独立量）

| # | case_id | 独立量 `quantity` | 主题 `topic` | 数值（原文 → SI） | 关键工况 | 来源（DOI / Zotero key / PDF 页·表） | 证据类型 `source_kind` | 可验证什么 |
|---:|---|---|---|---|---|---|---|---|
| 1 | `zhao2022_cm_choke_pdiv_measured_603v_50000ft` | `partial_discharge_inception_voltage_DCplus_to_ground_measured_50000ft` | `partial_discharge`（新） | 603 V → 603 V（同测海平面 1786 V，整理者算 33.8%） | 50,000 ft 低气压舱，DC+ 对地，平面 PCB 共模扼流圈；100 kW SiC 逆变/整流，540 V/190 A，70 kHz | `10.1109/jestpe.2022.3144691`；`RLK5PW3R` / `K3SILX3A` p.10（Fig. 27–29 p.11） | `PAPER_EXPERIMENT` | 高海拔平面 PCB CM 扼流圈实测局放起始电压（绝缘/局放基准） |
| 2 | `zhao2022_cm_choke_inductance_measured_94p3uh_100khz` | `CM_inductance_measured_planar_PCB_CM_choke_100kHz` | `common_mode_inductance`（新） | 94.3 µH → 9.43e-5 H（设计目标 100.3 µH，整理者算 −5.98%） | 100 kHz；海平面与 50,000 ft 实测曲线一致；单匝平面 PCB CM 扼流圈 155 cm³，190 A DC | 同上 p.10（Fig. 26；Table V p.10；设计 p.9） | `PAPER_EXPERIMENT` | 平面 PCB CM 扼流圈 100 kHz 实测共模电感（EMC/共模） |
| 3 | `zhao2022_cm_choke_pcb_temp_model_108p5c_190a_50000ft` | `PCB_temperature_modeled_single_turn_planar_CM_choke_190A_50000ft` | `planar_winding_thermal`（新） | 108.5 °C → 108.5 °C（两匝 108.4、四匝 108.7；单匝损耗 5.1 W） | 50,000 ft、190 A DC、自然对流；PCB 32×158 mm、4×0.5 mm 铜；热模型/优化结果，约束 <110 °C | 同上 p.10 Table V（模型 p.5–6、p.9；实测验证 Fig. 31 p.11） | `PAPER_SIMULATION` | 50,000 ft 高海拔平面 PCB 绕组模型稳态温度（L0 对流热模型目标） |
| 4 | `chen2016_planar_transformer_resonant_frequency_measured_128p31mhz` | `self_resonant_frequency_measured_alternating_interleaved_1to1_planar_transformer` | `parasitic_capacitance`（新） | 128.31 MHz → 1.2831e8 Hz（EQS 估计 120.04 pF → 162.41 MHz，整理者算 +26.57%） | 1:1 交替交错 4 层平面变压器，4×1 匝 17.5 µm 铜、两层 0.787 mm FR4 + 0.14 mm 聚酰亚胺，7×ELP22 N49，20 °C | `10.1109/TPEL.2015.2411618`；`PJXQQZNW` / `E9HZ68IE` p.12（Fig. 20；几何 p.9） | `PAPER_EXPERIMENT` | 平面变压器高频自谐振频率（寄生电容/寄生 LC 上界与 EMC 基准） |
| 5 | `chen2024_busbar_capacitance_CN_SW_7p4pf_4L_NPPP` | `parasitic_capacitance_CN_SW_4L-NPPP_PCB_busbar_Q3D_extracted` | `parasitic_capacitance`（新） | 7.4 pF → 7.4e-12 F（4L-NPNP 122.2 pF，2L-NP 6.7 pF；整理者算 16.51×） | Ansys Q3D；4L-NPPP PCB 母排 4×1 oz、219×113×1.6 mm、1.2 mm 磁芯；75 kW 800 VDC/480 VAC 逆变器 | `10.3390/electronics13234758`；`FUBCD3WJ` / `P4ZQKGRG` p.21（Table 4 p.20） | `PAPER_SIMULATION` | PCB 功率母排布局对开关节点寄生电容 `CN_SW` 的影响（EMC/寄生电容） |
| 6 | `chen2024_busbar_hotspot_measured_97p6c_100a_dc` | `hot_spot_temperature_measured_4L-NPNP_PCB_busbar_100A_DC` | `pcb_conductor_thermal`（新） | 97.6 °C → 97.6 °C（2L-NP 76 °C；压降 0.264 V，热态 2.64 mΩ） | 100 A DC（两母排串联），4L-NPNP 4×1 oz，219×113×1.6 mm，1.2 mm 磁芯，FLIR E60，室温（未报数值） | 同上 p.21（Fig. 25；Fig. 21 p.19） | `PAPER_EXPERIMENT` | 大电流 PCB 母排实测热点温度/热态电阻（热/温升基准） |
| 7 | `jeon2025_pcb_stator_grid_multivia_phase_resistance_0p083ohm_fea` | `phase_resistance_FEA_PCB_stator_grid_multivia_12p57Arms` | `via_current`（新） | 0.083 Ω → 0.083 Ω（基线 0.106 Ω；未取整 0.0837 Ω；铜损 50.08→39.70 W） | 3 相 2 匝 PCB 定子 AFPM，6 层 2 oz + 25 µm 孔壁镀铜；12.57 A rms、3650 rpm、0.3 Nm、114.67 W；ANSYS Maxwell 3D 涡流场 | `10.3390/act14090424`；`N6UIL57B` / `9TNGQ2SG` p.16 Table 3（p.11、p.14–16） | `PAPER_SIMULATION` | 网格多过孔布局降低 PCB 绕组相电阻/电流拥挤（过孔电流 FEA 基准） |
| 8 | `luo2026_planar_flyback_transformer_max_temp_measured_58p1c` | `maximum_temperature_measured_137uH_planar_flyback_transformer_230VAC_65W` | `planar_transformer_thermal` | 58.1 °C → 58.1 °C | 230 V AC 输入、65 W 满载（额定 20 V/65 W）；DMR96A、8 层 PCB（每绕组 4 层）、Np 12/Ns 2、Lm 137 µH、气隙 0.12 mm；有源钳位 DCM 反激 | `10.1109/TPEL.2026.3750899`；`L748KA9Q` / `LHRGSIHV` p.10（Fig. 16b；Table I p.8、Table IV p.9） | `PAPER_EXPERIMENT` | 平面反激变压器满载实测最高温度（热设计量级基准） |
| 9 | `wang2024_llc_planar_transformer_ac_winding_loss_sim_4p8w` | `AC_winding_loss_LLC_planar_transformer_Ansys_Maxwell3D_full_load_72V_500kHz` | `winding_loss` | 4.8 W → 4.8 W（磁芯 3.1 W，合计 7.9 W；集成磁件合计 15.3 W） | 72 V 输入满载；500 kHz LLC DCX，1:1，EILP 32/6/20，12 层 PCB（2×6 层）、每绕组 3 并联层交错、2 oz、8 mm 线宽；Ansys Maxwell 3D | 无 DOI；`BWIBCCUG` / `FTTK36PD` p.58 Table 4.2（p.57、p.64–65） | `PAPER_SIMULATION` | 1 kW 级数据中心 LLC 平面变压器副边/原边 AC 绕组损耗仿真基准 |
| 10 | `ouyang2011_pcb_transformer_T1_rac_measured_22p1mohm_100khz` | `AC_resistance_T1_measured_100kHz_referred_to_primary_discrete_PCB_transformer` | `planar_winding_ac_resistance` | 22.1 mΩ → 0.0221 Ω（T2 30.8 mΩ；T1 漏感 101 nH、Lm 236.6 µH） | 100 kHz，折算至原边；EILP-64 磁芯、N87、4 匝原边、4 oz PCB 交错绕组；PSM1735 阻抗分析仪 | `10.1109/tpel.2011.2129598`；`AJVTVERR` / `TAHBI6HW` p.16 Table II（p.15） | `PAPER_EXPERIMENT` | PCB 平面变压器 100 kHz 实测 AC 电阻（阻抗分析仪基准） |

### 2.1 逐条说明（工况 / 证据 / 限制）

#### 1) `zhao2022_cm_choke_pdiv_measured_603v_50000ft`（Zhao 等，IEEE JESTPE 2022）
- **数值**：p.10：“Take DC+ to ground test as an example, the PDIV on the sea level is up to 1786 V, but this value decreases to 603 V at the altitude of 50,000 ft, which is only about one third of the PDIV on the sea level.” 入表值 **603 V**（50,000 ft、DC+ 对地 PDIV）；同句给出海平面 1786 V。整理者算 603/1786 = 33.8%（原文“约三分之一”）。
- **工况**：p.1–2：100 kW SiC 三相逆变/整流器（航空应用），优化于 50,000 ft；Table I：Vdc 540 V、Idc 190 A、EMF 200 Vrms、线频 380 Hz、相电流 166 Arms、效率 >99%、MIL-STD-461 CE102；p.4–5：开关频率 70 kHz。p.7–9：单匝平面 PCB 共模扼流圈，两个 PCB 绕组并联（DC+/DC−），每个 PCB 4 层 0.5 mm 铜并联、成品板 3.5 mm（FR4 R-1766），磁芯 Hitachi FT-3M（µr 35000@10 kHz / 15000@100 kHz）接地，绕组电位 ±270 V（p.8）；由 E 场仿真得到 h1 = 3 mm、h2 = 2 mm 及 300 V/mm 设计上限（Paschen 极限 370 V/mm，p.7–8）。
- **测量**：p.10：在低气压舱中做局放测试，分别测 DC+ 对地、DC− 对地、DC+ 对 DC− 三组；PDIV 随高度升高而降低；DC+ 对地在海平面 1786 V、50,000 ft 为 603 V。p.11：Fig. 29(a) 海平面 1.4 kV 无 PD；Fig. 29(b) 50,000 ft、激励 781.6 V 发生 PD（位于屏蔽走线末端）。
- **可验证**：50,000 ft 高海拔平面 PCB CM 扼流圈实测局放起始电压（相对海平面约降至 1/3），可作为未来 Paschen/E-field/PD 建模与高海拔绝缘设计的实测锚点；同时提供同结构 50,000 ft 的 E 场设计限值 300 V/mm 与间隙 h1/h2 背景。
- **限制 / 注意**：对象为平面 PCB 共模扼流圈，不是功率变压器；只有 DC+ 对地给出正文数值（其余两接线仅 Fig. 28 图形）；低气压舱激励波形/升压速率、气压容差、温度未列表；300 V/mm 与 h1/h2 为仿真/设计值；单原型；“PD eliminated at 50,000 ft / qualified”为论文对其自身设计的结论，不是通用绝缘/安规规则，也不是任何硬件放行依据。

#### 2) `zhao2022_cm_choke_inductance_measured_94p3uh_100khz`（Zhao 等，2022；同论文独立量）
- **数值**：p.10：“Lcm at the frequency of 100 kHz is 94.3 µH, which is acceptable considering the margin left in the parameters design.” 入表值 **94.3 µH**（100 kHz）。同页：海平面与 50,000 ft 下用电感分析仪测得的曲线一致（Fig. 26）；设计目标为 100.3 µH @100 kHz（p.9；Table V p.10），整理者算偏差 −5.98%。
- **工况**：p.2 Table II：CM 滤波电容 CY 990 nF；p.8：共模扼流圈为平面 PCB 结构，两个 PCB 绕组并联置于窗口，每个 PCB 4 层 0.5 mm 铜并联，成品 3.5 mm；磁芯接地；p.9 Table V：单匝最优设计磁芯 t=5 mm、l=121 mm、w=33 mm、h=14 mm，体积 155 cm³，190 A DC，50,000 ft。
- **可验证**：平面 PCB 共模扼流圈在 100 kHz 的实测共模电感（及其对 100.3 µH 设计目标的偏差），可作为共模 EMI 滤波器/扼流圈电感建模与磁芯有效参数提取的实测锚点。
- **限制 / 注意**：单原型小信号电感；仪器型号、AC 激励电平、直流偏置依赖未给出数值（Fig. 26 为曲线）；190 A DC 为变换器运行电流而非受控偏置；未报温度；不是功率变压器的励磁/漏感，也不是通用 CM 扼流圈值。

#### 3) `zhao2022_cm_choke_pcb_temp_model_108p5c_190a_50000ft`（Zhao 等，2022；同论文独立量）
- **数值**：p.10 Table V（“Data of the CM choke” 行）：单匝列 Inductance@100kHz 100.3 µH、Power loss 5.1 W、Volume 155 cm3、PCB Temperature 108.5 ℃（两匝 108.4 ℃、四匝 108.7 ℃）。入表值 **108.5 °C**（单匝最终设计）。
- **工况 / 证据类型**：p.9：每一轮优化中自然对流换热系数与铜电阻率依赖 PCB 温度，迭代求最终温度与 PCB 损耗；所有优化结果 PCB 温度 <110 °C；体积最小者为单匝设计。p.6：PCB 绕组 32×158 mm、4 层 0.5 mm 铜 + FR4 总 1.4 mm，190 A DC，50,000 ft；COMSOL 显示 4 层叠层全场温差 <3 °C，FR4 热阻相对自然对流可忽略；Table III 给出空气物性（ρ=0.19 kg/m³、η=9.8e-5 m²/s、k=0.026 W/mK 等）。p.11：热电偶热测试（4 支热电偶、两 PCB 四个表面、有/无磁芯、多个高度、190 A DC），实测与理论曲线仅 Fig. 31；正文称误差 <10 °C（无磁芯 50,000 ft 上表面最大 15 °C），四表面平均差 <10 °C。故 **108.5 °C 是模型/优化值，不是热电偶读数**。
- **可验证**：50,000 ft、190 A DC、自然对流条件下平面 PCB 共模扼流圈单匝设计的模型稳态 PCB 温度（及 5.1 W PCB 损耗）；对实现带高度修正的自然对流 L0 热模型是少见的带全部输入参数的基准。
- **限制 / 注意**：模型输出（实测曲线无数值表，未数字化）；仅论文单匝平面 PCB CM 扼流圈（155 cm³）；未列环境温度、发射率、辐射/导热边界细节；自然对流关联式与空气物性为论文专用；5.1 W 为 PCB 绕组损耗而非变换器总损耗；不是通用热限值或热放行。

#### 4) `chen2016_planar_transformer_resonant_frequency_measured_128p31mhz`（Chen 等，IEEE TPEL 2016）
- **数值**：p.12：“The measured resonant frequency is 128.31 MHz. In comparison, the estimated cross-layer capacitance is 120.04 pF, resulting in an estimated resonant frequency of 162.41 MHz.” 入表值 **128.31 MHz**（实测自谐振频率；低于该频率呈感性、高于呈容性）。整理者算 EQS 估计 162.41 MHz 比实测高 26.57%。注意 Fig. 20 在图内标注 “128.46 MHz”，与图注/正文 128.31 MHz 相差 0.12%（在 `notes`/`conditions` 记录）。
- **工况**：p.9：4 层 1 匝平面变压器，每层 17.5 µm（half oz）铜，制作在两张 0.787 mm（31 mil）FR4 双面板上，中间 0.14 mm 聚酰亚胺（Kapton）绝缘，7 个 ELP22 N49 MnZn 铁氧体磁芯排成 120 mm 长结构；建模参数 µ0=4π×1e-7 H/m、µr=1500、σ=5.8e7 S/m；测量温度 20 °C；阻抗分析仪 Agilent 4192A（5 Hz–13 MHz）与 Agilent 4395A（100 kHz–500 MHz）。p.12 Fig. 20：1:1 “alternating” 交错（层 1&3 并联、层 2&4 并联；核心不激励的 Fig. 11a 接法）在 10–200 MHz 的阻抗幅值/相位，测得谐振 128.31 MHz。
- **可验证**：平面变压器高频自谐振频率（寄生电容与 AC 电感共同决定），是 EMC/寄生电容建模、2D/3D 准静态电容提取或 PEEC 模型的实测上界基准；配套几何与叠层较完整。
- **限制 / 注意**：仅一个 4 层 1:1 平面变压器原型（alternating 交错、7×ELP22/N49、20 °C）；采用磁芯磁通不激励的 Fig. 11a 接法，磁芯偏置/激励下容性行为可能不同；120.04 pF 是 EQS 估计而非直接测电容；图内标签 128.46 MHz 与正文 128.31 MHz 略有差异；无直流偏置、温度、湿度依赖；不是通用变压器电容值或设计规则。

#### 5) `chen2024_busbar_capacitance_CN_SW_7p4pf_4L_NPPP`（Chen 等，Electronics 2024，CC BY 4.0）
- **数值**：p.21：“the parasitic capacitance CN_SW is significantly reduced to 7.4 pF.” 指 4L-NPPP PCB 母排；p.20 Table 4：CN_SW = 122.2 pF（4L-NPNP）、7.4 pF（4L-NPPP）、6.7 pF（2L-NP）；同表 CP_N = 1720.7/931.8/64.9 pF，CP_SW = 0.6/1/0.6 pF。入表值 **7.4 pF**（4L-NPPP 的开关节点对 DC− 寄生电容）。
- **工况**：p.19：三种母排同 BOARD 尺寸 219×113×1.6 mm，铜图形不同；寄生参数由 Ansys Q3D 提取（Table 4）；应用为 75 kW 800 VDC/480 VAC 三相 SiC 逆变器（IDC = 93.8 A、IAC = 90.2 A）。p.20–21：4L-NPPP 为 4 层 1 oz，第二层缩短 SW 平面、第三层 DC− 改为 DC+，1.2 mm 磁芯把 PCB 分成两半，使 DC− 与 SW 重叠被大幅分离，CN_SW 由 122.2 pF 降至 7.4 pF。整理者算 122.2/7.4 = 16.51×（原文称“easily gain 20 times”，为近似说法）。
- **可验证**：PCB 功率母排铜图形对开关节点寄生电容 `CN_SW` 的 Q3D 提取结果，可作为布局级寄生电容/EMC 优化量级基准。
- **限制 / 注意**：**仅 Ansys Q3D 仿真提取，非直接电容测量**；对象是 75 kW 逆变器 PCB 母排，不是平面变压器绕组；数值绑定特定 4L-NPPP 铜图形（铜图形仅见 Fig. 21–22）；未报频率/直流偏置/温度依赖；p.21 正文把 2L-NP 的 CN_SW 写作 “6.7 nF”，而 Table 4 为 6.7 pF（原文不一致，本表按 Table 4）；“20 倍”为约数（实为 16.5×）；不是通用 PCB 间距规则。

#### 6) `chen2024_busbar_hotspot_measured_97p6c_100a_dc`（Chen 等，2024；同论文独立量）
- **数值**：p.21：“The 4L-NPNP busbar has a 97.6 ◦C hot spot at room temperature, and 2L-NP shows its highest temperature at 76 ◦C.” 入表值 **97.6 °C**（4L-NPNP 热点）；同段：4L-NPNP 压降 0.264 V、热态直流电阻 2.64 mΩ；2L-NP 压降 0.191 V、热态 1.91 mΩ。
- **工况**：p.21：制作 4L-NPNP（4 层 1 oz）与 2L-NP（2 层 2 oz 外层）两只母排，串联使相同 100 A DC 流过两者；用 FLIR E60 热像仪测温（Fig. 25）；“room temperature” 但未给数值环温。板 219×113×1.6 mm、1.2 mm 磁芯（p.19–20）。
- **可验证**：大电流 PCB 母排 100 A DC 下实测热点温度与热态直流电阻/压降，可作为 PCB 导体焦耳热—自然对流/辐射热分析的量级基准（4L-NPNP 总损耗约 I²R = 26.4 W 可作 L0 校验）。
- **限制 / 注意**：PCB 母排（功率互连）不是平面变压器绕组或过孔；环温、风速、发射率与测温不确定度未给数值；仅一个电流点与一对原型；2L-NP 用 2 oz 外层而 4L-NPNP 用 4×1 oz，层数与铜厚同时变化；缺环温无法换算温升（K）或热阻；不是通用载流设计标准。

#### 7) `jeon2025_pcb_stator_grid_multivia_phase_resistance_0p083ohm_fea`（Jeon 等，Actuators 2025，CC BY 4.0）
- **数值**：p.16：“lowers the phase resistance from 0.106 Ω to 0.083 Ω (≈21.7%).” Table 3（3D FEA 对比，Conventional → Improvement）：Phase Resistance 0.106 → **0.083 Ω**（变化 21.7%）；Current density 42.19 → 33.45 A/mm²（20.7%）；Copper Loss 50.08 → 39.70 W（20.7%）；AC Loss 7.11 W 不变；Efficiency 66.72% → 71.01%（+4.29 个百分点）；条件为 12.57 Arms、3650 rpm、0.3 Nm、输出 114.67 W。
- **工况**：p.3–4：面向 ABS 执行器的无槽轴向磁通永磁电机（AFPM），3 相 2 匝 PCB 定子，外径 65.4 mm、内径 20.6 mm、轴向长 10.1 mm；p.6、p.9：6 层铜、2 oz 铜、过孔孔壁镀铜 25 µm；p.11：ANSYS Maxwell 3D Release 2025 R2，Eddy Current Solver 求电阻与电流密度，自适应网格最小单元 200 µm，默认边界条件；p.14–16：内层 GM-via 第 1 位 2×0.30 mm 过孔，外层第 1 位 0.40 mm + 第 2 位 0.30 mm 过孔组合给出未取整 0.0837 Ω；基线为内/外层各单个 0.30 mm 过孔。
- **正文不一致（curator 记录）**：p.16 正文同时给出未取整最优 0.0837 Ω 相对 0.1057 Ω 基线降低 20.76%，与 Table 3/引文的 0.106 → 0.083 Ω（21.7%）取整不一致；p.3 摘要称铜损降低 10.4%，而 Table 3 为 50.08 → 39.70 W（20.7%）。本表保留原文 0.083 Ω，并在 `conditions`/`notes` 记录未取整值、20.76% 与摘要差异。
- **可验证**：网格多过孔布局降低多层 PCB 绕组相电阻/峰值电流密度（过孔电流拥挤）的 3D FEA 基准，可作为过孔阵列均流/耦合桶模型与多层 PCB 绕组电阻建模的量级参照。
- **限制 / 注意**：**仅 ANSYS Maxwell 3D 仿真，无样机实测**；对象为无槽 PCB 定子 AFPM，不是平面变压器绕组；FEA 激励频率、温度、铜电导率与网格收敛未报告（仅最小单元 200 µm）；原文存在 21.7% vs 20.76%、0.083 vs 0.0837 Ω、10.4% vs 20.7% 铜损降幅的不一致；不是通用多过孔设计规则。

#### 8) `luo2026_planar_flyback_transformer_max_temp_measured_58p1c`（Luo 等，IEEE TPEL 2026 接收稿；Zotero manifest 题名为中文）
- **数值**：p.10：“137 µH transformer under 230 V AC input at full load; the maximum temperature is 58.1◦C, demonstrating good thermal stability.” 入表值 **58.1 °C**（Fig. 16(b) 热像图，230 V AC、65 W 输出满载）。
- **工况**：p.8 Table I：AC 输入 90–265 Vrms、输出 20 V、额定 65 W、匝比 5.5–6.5、开关频率 100–180 kHz、设计空间 22×9×22 mm；USB-C 充电器用有源钳位 DCM 反激变换器（p.8）。p.9：平面反激变压器采用 DMR96A 铁氧体磁芯、8 层 PCB 绕组（每绕组 4 层）；Table IV：磁芯柱宽 w = 2.5 mm、总气隙 g = 0.12 mm（1 个气隙）、Nlayer = 8、Np = 12 匝、Ns = 2 匝、Lm = 137 µH；实测使用 Agilent 4294A（1 kHz–1 MHz），实测 AC 电阻与 3D FEM 仅在 Fig. 14（曲线，未数字化）；磁芯损耗用辅助磁芯样品测量（p.9）。
- **可验证**：平面反激变压器在 230 V AC、65 W 满载运行时的热像最高温度 58.1 °C，可作为低功率平面变压器热设计量级与未来热模型对照；同时给出完整磁芯/绕组/气隙/匝数参数。
- **限制 / 注意**：单原型、单工况热像最高温度（Fig. 16(b)）；**未报环境温度、风速、发射率与热点位置**，不能换算温升（K）或热阻；温度分布/热阻未列表；实测 Rac vs 3D FEM 仅图形；不是热模型验证或通用温度限值。

#### 9) `wang2024_llc_planar_transformer_ac_winding_loss_sim_4p8w`（Wang，DTU 博士论文 2024）
- **数值**：p.57：“Ansys Maxwell 3D is used to simulate the winding losses and core losses for the comparison of discrete and integrated magnetic solutions. Table 4.2 lists the simulation results under full load at 72 V input.” p.58 Table 4.2：Coupled inductors / Transformer / Integrated magnetics 三列：Footprint 1205 / 670 / 1343 mm²；AC winding loss 2.1 / **4.8** / 8 W；Core loss 3.9 / 3.1 / 7.3 W；Total loss 6 / 7.9 / 15.3 W。入表值 **4.8 W**（离散 LLC 平面变压器 AC 绕组损耗仿真）。
- **工况**：p.2 摘要 / p.64–65：面向数据中心的两级 Boost + LLC DCX，输入 38–72 V、输出 53.5 V、最大功率 1 kW；LLC DCX 工作频率 500 kHz（p.65）；Table 4.5：变压器匝比 1:1、Lm 1.348 µH、Lr 262 nH、Cr 351 nF；p.55–57：每个变压器绕组 3 个并联层交错，两个 6 层绕组板叠成 12 层；p.64：绕组宽 8 mm、铜厚 2 oz；离散 LLC 变压器用 EILP 32/6/20 磁芯（配套耦合电感用 EILP 43/10/28）。
- **可验证**：1 kW 级、500 kHz、12 层 2 oz 交错平面变压器在 72 V 输入满载下的 Ansys Maxwell 3D AC 绕组损耗仿真基准（4.8 W；配套磁芯 3.1 W、总 7.9 W），可用于绕组损耗/交错布局模型量级对照。
- **限制 / 注意**：**仅仿真**（Ansys Maxwell 3D）；Table 4.2 未列该 72 V 满载仿真对应的精确输出功率（样机最大输出 1038 W；72 V 输入峰值效率点在 1010 W，p.65）；4.8 W 只含离散 LLC 变压器 AC 绕组损耗，不含磁芯 3.1 W、端接损耗与耦合电感；集成磁件列 8 W/15.3 W 包含两个耦合电感+变压器，不是变压器单独损耗；温度与 FEA 网格未在引用页给出；不是通用损耗值。

#### 10) `ouyang2011_pcb_transformer_T1_rac_measured_22p1mohm_100khz`（Ouyang 等，IEEE TPEL 2011；DTU Orbit 接收稿）
- **数值**：p.16 Table II（discrete magnetics）行：“AC resistance of T1 at 100 kHz (ref. to pri.) 22.1 (mΩ)”。入表值 **22.1 mΩ**（折算至原边、100 kHz）。同表：T1 漏感 101 nH、励磁电感 236.6 µH；T2 AC 电阻 30.8 mΩ、漏感 109.3 nH、励磁 190.8 µH；L1 13.1 µH、AC 电阻 34.6 mΩ、DC 电阻 3.7 mΩ；二次侧串联时 476.2 mΩ、1.9 µH、4.6 mH。
- **工况**：p.16：Table II/III 结果由阻抗分析仪 PSM1735 测得。p.15：离散变换器中 T1、T2 均用 EILP-64 磁芯；所有绕组为 PCB 结构、4 oz 铜厚；采用交错以降低 AC 电阻；离散 T2 原边 4 匝。p.2 摘要：燃料电池用混合双向 DC-DC 变换器，输入 20–40 V、输出 400 V；p.17 Table IV 在 30 V 输入/600 W 输出、400 V 输出下估算离散磁件总损耗 11.97 W（绕组 8 W + 磁芯 1.73 W）。
- **可验证**：PCB 平面变压器 100 kHz 实测 AC 电阻（折算至原边），可作为 L1/Dowell 与 2D/3D FEA 的实测基准；同为 4 oz PCB 绕组的 EILP-64/N87 结构。
- **限制 / 注意**：仅阻抗分析仪单频点（100 kHz）测量，测量温度、AC 激励电平、直流偏置、绕组宽度、副边匝数未在所查页面给出；T1 为 20–40 V→400 V 混合变换器中两只离散变压器之一，非量产平面变压器；Table IV 损耗分解为基于实测电阻与 iGSE 磁芯损耗的估算而非实测；PIM 模块 535 mΩ（折算至副边）属不同绕组配置、不可直接比较；不是通用 AC 电阻。

## 3. 未入表候选及原因（本次已回原页核对）

| # | 来源（Zotero key / attachment / 页） | 已核对内容 | 未入表原因 |
|---|---|---|---|
| N1 | `WYL4QPUG` / `TEQ9XB2L`（Lan 等，电工技术学报 2025，`10.19595/j.cnki.1000-6753.tces.240297`）p.6–8 Table 1–3 | 共模扼流圈高频模型：由实测阻抗/S 参数提取的绕组间寄生电容 C1 1.287 pF、C2 1.326 pF、C3 1.287 pF（Table 1/2）；共模分量 LC 7.22 mH、CC 9.74 pF、RC 13 200 Ω（Table 3）；WK 65120B 阻抗分析仪 + Keysight E5072A 矢量网络分析仪，100 kHz–30 MHz 验证 | 样品几何/磁芯/绕组尺寸在正文未数值化（仅 Fig. 22 照片）；数值为模型提取的集总寄生参数而非直接测得的电容；对象为通用共模扼流圈（非平面变压器/PCB 绕组）→ 不入表；可作后续 EMC 共模扼流圈高频模型候选 |
| N2 | `WE35VKUG` / `ZEMD8H4X`（Li 等，IEEE Access 2019，`10.1109/access.2019.2939274`）p.9 | 450 W、500 kHz LLC、5 min、150 LFM 水平风冷热像：最高温度 62.9 °C；计入辅助电源与控制电路后半载峰值效率 97% | 正文未说明最高温属于哪个具体部件，且未报环境温度；热像为图形（Fig. 18）无数值表（与 v017 N1 结论一致）→ 不入表 |
| N3 | `L748KA9Q` / `LHRGSIHV` 同文其他数据：p.9–10 Fig. 14–16 | 实测 AC 电阻（Agilent 4294A，1 kHz–1 MHz）与 3D FEM 对比仅 Fig. 14 曲线；Fig. 16(c)(d) 效率曲线；DFS vs 3D FEM 损耗/优化对比为图形与相对趋势（Table III 计算时间 37.1 min vs 5112.5 min） | 实测 AC 电阻/效率仅曲线无数字表，按规则不数字化；仅 p.10 的实测最高温度 58.1 °C 入表（#8） |
| N4 | `IBWUQSMJ` / `67Z4PXL3`（Infineon AN133110，2025，93 页）p.35–37 | 12 kW HFHD PSU 混合平面 LLC 变压器：PQ40、DMR59、每只 9:2（原边串联/副边并联等效 18:2）、6 层 PCB、140 µm 铜、35 µm 冷却层；Kapton 50 µm + FR4 垫片增大原副边距离以降低互容；加入 2 个冷却层使热仿真温度降低约 10%（固定 5 m/s、25 °C 进气）；损耗分解 Fig. 36 为图形 | 只有相对百分比（~10%）且为简化模型热仿真，无绝对温度/热阻数值表；损耗分解为图形；电压隔离/爬电仅定性描述（p.36），精确爬电/间隙尺寸在 Fig. 38 图形中 → 不入表 |
| N5 | `9ZINJLFI` / `M3SI59ED`（Infineon AN191821，2025，32 页）p.17、p.19–22 | 5.5 kW 三相 LLC 评估板：PQ35/35 3C95 磁芯 + 三层绝缘利兹线（405×0.05 mm），非平面绕组；效率、损耗分解（Fig. 23）、损耗计算（Fig. 24）、热电偶热测量（Fig. 25）均仅图形；外壳内 25 °C 环温 | 非平面/PCB 绕组（利兹线绕线磁件），且所有数值仅图形 → 不入表 |
| N6 | `T33P6IHK` / `LVJ55U7Q`（Innoscience DB055-INNDDD12KA1 12 kW HVDC Demo Manual，2026）p.2、p.10、p.20 | 800 V 输入、两路 50 V/120 A、12 kW；峰值效率 98.63% @50% 负载、满载 98.18%；效率曲线/测试条件 p.10；BOM 列 T_6KW 变压器 ×2 | 只有变换器级效率与 BOM，无平面变压器损耗/温度/寄生参数数字表 → 不入表 |
| N7 | `QJSC8EH2` / `V9DD5HJQ`（Zhang，Frontiers in Electronics 2026，`10.3389/felec.2026.1697781`）p.1、p.6–7 | 48 V→12 V 谐振开关电容变换器（无变压器）：峰值 98.8%、满载 96.1% @70 A；6 层 PCB 最高 84.3 °C vs 8 层 73.7 °C；优化叠层/铜浆填孔使关键功率器件温升降低 9.6 °C | 拓扑为谐振开关电容，不含平面变压器；温度为功率器件/PCB 级，属变换器热管理而非平面磁性元件基准 → 不入表 |
| N8 | `VZ57T8SF` / `E8ZCYTTL`（Baek 等，MIPS，IEEE TPEL letter，`10.1109/tpel.2023.3236152`）p.3–5 | 四相交错 MIPS 平面耦合电感：11×11×3.2 mm、Hitachi ML91S 磁芯、每绕组 2 匝 24 AWG 线、过孔半径 0.8 mm、过孔间距 5.5 mm、每相 DCR 1.5 mΩ；实测每相自感 4.646 µH、漏感 40 nH（仿真 4.276 µH/47 nH） | 正文未给测量频率/仪器/偏置条件；绕组为穿过平面磁芯过孔的 24 AWG 圆线而非 PCB 铜箔；对象为 VRM 多相耦合电感而非平面变压器 → 不入表（可作耦合电感后续候选） |
| N9 | `3WZQ5JVS` / `MGU8PLU4`（Xu 等，IEEE TPEL 2025，`10.1109/tpel.2025.3591449`）p.8–9 | 1 MHz 三端口 RDCX 平面变压器：3D FEA 绕组损耗降低 26%、250 V 输出满载效率 +0.6%；绝对损耗/损耗分解仅 Fig. 19/20 图形 | 仅相对百分比（v016 N4 已列），无绝对数值表；且该 PDF 页带“PMIC内部资料 严禁外传”水印（不宜引用）→ 不入表 |
| N10 | `A3VCNXTS` / `33QPDV43`（Shimamoto 等，IEEJ JIA 2026，`10.1541/ieejjia.20250734`）p.6–7 | 并联箔式绕组环流解析模型：给出绕组参数 Table 1、互绝缘距离 g 对环流影响（Fig. 9）、并联 vs 单箔损耗对比（Fig. 10）、计算 vs 实测 AC 电阻对比（Fig. 13） | 实测 AC 电阻仅在 Fig. 13 图中，无数字表 → 不入表（与 v016 N11 一致） |
| N11 | `E9HZ68IE` / `PJXQQZNW` 同文其他数据：p.9–13 Fig. 16/18/21、Table I | 1:1 与 2:1 平面变压器在非交错/交替/对称交错下的实测 Rac、Lac（Agilent 4192A/4395A，20 °C，10 kHz–100 MHz）仅 Fig. 16/18/21 曲线；Table I 为 10/100 MHz 分层损耗计算值 | 实测 Rac/Lac 仅曲线无数字表，不数字化；仅 p.12 实测自谐振频率 128.31 MHz 入表（#4） |
| N12 | `4KMA4IKH` / `C3GKZXAV`（ROHM，2022，PCB Layout Thermal Design Guide，18 页）p.10–12 | 显式 θJA 数值：4 层板热源居中 48.6 °C/W、靠边 56.3 °C/W、地平面开缝 52.4 °C/W；三热源相邻 31.7 / 35.7–37.4 / 39.7–41.4 °C/W；分布热源时 TJ 107.4 °C vs 三器件均分；热过孔数量/孔径仅 Fig. 17–19 图形 | 为 JEDEC 板上 IC 封装热阻（θJA）示例，不是过孔阵列/平面变压器热阻或热像；热过孔数据无正文数值表；对象与平面磁性元件差距大 → 不入表 |
| N13 | `MPU8ASEG` / `2BAQXYH5`（Jouppi，2010，The Value of IPC-2152，39 页）p.1–9 | 导体温升 vs 电流/截面积：IPC-2152/2221 图表；正文示例：两根 0.080 in 导体间距 0.10 in，各自按 10 °C 温升选型时实际温升 “a little more than 17C” | 关键数据为图形/讲课幻灯片；正文示例为模糊约数（“a little more than 17C”），非单点可复算实测基准 → 不入表 |
| N14 | `SWREKLR8` / `M2S28VI2`（Ba 等，Electronics 2026，`10.3390/electronics15112392`）p.11–13 | 26 层 9:2 极端算例 2 MHz 2D FEA：Hmax 2517.8→500.5 A/m（−80.1%）、Jmax 4.82→1.22×10⁷ A/m²；p.12 EDA 工具界面显示常规排列模拟热点 705.0 °C → GA 优化后 54.2 °C；p.13 说明极端 26 层样机尚未制作/实测 | 仅 2D FEA 场量峰值/相对降幅与工具界面投影温度，无 AC 电阻/漏感/损耗绝对值，极端算例无硬件实测（与 v016 N5 一致）→ 不入表 |
| N15 | `75W6NETG` / `T673MNH5`（Infineon AN010933，2025）；`4K7637AS` / `GZKD28IG`（TI SLYP762，2021）p.23；`68XNU4EX` / `NIIDXI3C`；`4W3E8MYL` / `HJ2P2CWV`；`6HYYMU4M` / `5WZHEZ8L`；`KJD5DU6C` / `W53XTRKI`；`Y5CN3Z2K` / `5RKCSTAK` | Infineon AN010933 为中压 GaN 器件 PCB 布局指南，正文只有 commutation loop/寄生电感/电容定性规则与器件数据，无安规间距/爬电数值表；TI SLYP762 p.23 的 UL60950-1 间隙尺寸表为图像（文本层无数字）；其余分别为三端口/圆线/中压平面损耗或模块级效率/壳温，已在 v016/v017 以相同理由未入表 | 无独立可复算的绝对数值基准/表为图像/非平面对象或模块级指标 → 不入表 |

> 说明：上述候选页均已只读打开原 PDF 核对（文本层检索 + 指定页阅读；`K3SILX3A`、`LHRGSIHV`、`N6UIL57B`、`P4ZQKGRG`、`FTTK36PD`、`TAHBI6HW` 的入表引文均逐页归一化回查）。未入表不等于无价值。OA 类并行新文件（`oa_benchmark_extracts_v018.jsonl` 等）由其他交付线负责，本文件未使用、未修改这些文件。

## 4. 与 v014 + v015 + v016 + v017 合并统计（仅合并五份人工整理文件）

- **总数**：v014 10 + v015 10 + v016 10 + v017 10 + v018 10 = **50 条**；来源为 **38 篇不同文献/文档**（v014 8、v015 8、v016 8、v017 8、v018 7，v018 的 7 篇全部为新来源）。**去重后 27 个 DOI**（v014 6、v015 5、v016 6、v017 5、v018 6；跨版本无新增 DOI 交集问题，v014–v016 既有交集仅 `10.18618/rep.e202623`）+ **11 篇无 DOI 文档**（v014 2：Fineline、Dixon；v015 3：Ferroxcube、Power Integrations、TI AN-2020；v016 2：NREL 预印本 `NSASLEZA`、Siemens 白皮书 `YH3S72YV`；v017 3：Prakash 2021 硕士论文 `AB67DL37`、Brooks & Adam 2019 `7MENCLHT`、Infineon 2026 用户指南 `GVQ4LAQX`；v018 1：Wang 2024 DTU 博士论文 `BWIBCCUG`）。含 DOI 行 37 条、无 DOI 行 13 条。`case_id` 重叠 0；`(DOI, value_si, unit_si)` 重叠 0；`(zotero_key, attachment_key, quantity)` 重叠 0；`(zotero_key, attachment_key, value_si, unit_si)` 重叠 0。
- **按主题**（v014 / v015 / v016 / v017 / v018 / 合并 / 合并占比）：

| 主题 `topic` | v014 | v015 | v016 | v017 | v018 | 合并 | 合并占比 | 说明 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `planar_winding_ac_resistance` 平面绕组 AC 电阻 | 3 | 3 | 2 | 3 | 1 | **12** | 24.0% | v018 增 Ouyang 2011 PCB 变压器 T1 100 kHz 实测 22.1 mΩ |
| `planar_transformer_thermal` 平面变压器温升/热 | 0 | 3 | 1 | 1 | 1 | **6** | 12.0% | v018 增 Luo 2026 平面反激变压器 230 V AC/65 W 满载实测最高 58.1 °C |
| `ac_resistance_model_deviation` 模型偏差 | 1 | 0 | 2 | 2 | 0 | **5** | 10.0% | 止于 v017 |
| `leakage_inductance` 漏感 | 0 | 2 | 2 | 0 | 0 | **4** | 8.0% | 止于 v016 |
| `via_thermal` 过孔热阻/温度 | 2 | 1 | 0 | 1 | 0 | **4** | 8.0% | 止于 v017 |
| `converter_loss` 变换器总损耗/效率 | 0 | 1 | 0 | 2 | 0 | **3** | 6.0% | 止于 v017 |
| `winding_loss` 平面绕组损耗 | 0 | 0 | 1 | 1 | 1 | **3** | 6.0% | v018 增 Wang 2024 LLC 平面变压器 500 kHz Maxwell 3D AC 绕组损耗 4.8 W |
| `parasitic_capacitance` 寄生电容/自谐振（新） | 0 | 0 | 0 | 0 | 2 | **2** | 4.0% | v018 新增主题：Chen 2016 实测自谐振 128.31 MHz；Chen 2024 母排 Q3D CN_SW 7.4 pF |
| `via_ac_resistance` 过孔 AC 电阻 | 2 | 0 | 0 | 0 | 0 | **2** | 4.0% | 止于 v014 |
| `partial_discharge` 局部放电/PDIV（新） | 0 | 0 | 0 | 0 | 1 | **1** | 2.0% | v018 新增主题：Zhao 2022 50,000 ft 实测 PDIV 603 V |
| `common_mode_inductance` 共模电感（新） | 0 | 0 | 0 | 0 | 1 | **1** | 2.0% | v018 新增主题：Zhao 2022 100 kHz 实测 94.3 µH |
| `planar_winding_thermal` 平面 PCB 绕组热（新） | 0 | 0 | 0 | 0 | 1 | **1** | 2.0% | v018 新增主题：Zhao 2022 50,000 ft/190 A 热模型 PCB 温度 108.5 °C |
| `pcb_conductor_thermal` PCB 导体/母排热（新） | 0 | 0 | 0 | 0 | 1 | **1** | 2.0% | v018 新增主题：Chen 2024 母排 100 A DC 实测热点 97.6 °C |
| `via_current` 过孔电流拥挤/相电阻（新） | 0 | 0 | 0 | 0 | 1 | **1** | 2.0% | v018 新增主题：Jeon 2025 网格多过孔 PCB 定子 FEA 相电阻 0.083 Ω |
| `dowell_model_deviation` Dowell 偏差 | 1 | 0 | 0 | 0 | 0 | **1** | 2.0% | Shen 2026 利兹线 6%（非 PCB 箔） |
| `transformer_loss` 变压器总损耗 | 0 | 0 | 1 | 0 | 0 | **1** | 2.0% | Mukherjee 2021 中压平面变压器预测 55 W |
| `core_loss` 磁芯损耗 | 1 | 0 | 0 | 0 | 0 | **1** | 2.0% | Dixon 3F35 单点 45 mW/cm³ |
| `via_dc_resistance` 过孔 DC 电阻 | 0 | 0 | 1 | 0 | 0 | **1** | 2.0% | Siemens 2022 桶电阻解析 3.47 mΩ |
| **合计** | **10** | **10** | **10** | **10** | **10** | **50** | **100%** | |

- **按证据类型 / 实测 vs 仿真比例**：

| `source_kind` | v014 | v015 | v016 | v017 | v018 | 合并 | 归并口径 | 合并占比 |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| `PAPER_EXPERIMENT` | 3 | 4 | 3 | 5 | 6 | **21** | 实测/实测锚定（论文实验） | 42.0% |
| `ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT` | 0 | 1 | 0 | 1 | 0 | **2** | 实测（厂商/技术指南，含热像/热电偶） | 4.0% |
| `MANUFACTURER_DESIGN_REPORT_MEASUREMENT` | 0 | 1 | 0 | 1 | 0 | **2** | 实测（厂商参考设计/参考板报告） | 4.0% |
| `PAPER_SIMULATION` | 4 | 3 | 6 | 3 | 4 | **20** | 仿真/预测（含 FEM/3D、解析 vs FEA、模型 vs 2D FEM、热模型输出） | 40.0% |
| `PAPER_ANALYTICAL_MODEL` | 1 | 0 | 0 | 0 | 0 | **1** | 解析模型 | 2.0% |
| `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` | 1 | 1 | 1 | 0 | 0 | **3** | 工程解析计算 | 6.0% |
| `ENGINEERING_PRESENTATION` | 1 | 0 | 0 | 0 | 0 | **1** | 工程演示（读曲线） | 2.0% |
| **合计** | **10** | **10** | **10** | **10** | **10** | **50** | | **100%** |

- **归并比例**：**实测/测量类 = 25/50（50.0%）**（v014 3/10；v015 6/10；v016 3/10；v017 7/10；v018 6/10 = 60%）；**仿真类 = 20/50（40.0%）**（v014 4/10；v015 3/10；v016 6/10；v017 3/10；v018 4/10 = 40%）；**解析/工程计算类 = 4/50（8.0%）**（v014 2/10；v015 1/10；v016 1/10；v017 0；v018 0）；**工程演示 = 1/50（2.0%）**。
- **v018 对象构成（解释用）**：10 条中 7 条为平面磁性元件本身（`K3SILX3A` 平面 PCB 共模扼流圈 ×3、`E9HZ68IE` 平面变压器 ×1、`LHRGSIHV` 平面反激变压器 ×1、`FTTK36PD` LLC 平面变压器 ×1、`TAHBI6HW` PCB 平面变压器 ×1），3 条为相邻 PCB 功率部件（`P4ZQKGRG` 逆变器母排 ×2、`N6UIL57B` PCB 定子 ×1），用于补齐热/寄生电容/过孔电流主题；引用时须注意对象差别，不把母排/电机定子结果当作平面变压器基准。
- **年份分布**：2001（3）、2006（1）、2011（1）、2013（2）、2016（1）、2017（1）、2019（3）、2020（1）、2021（5）、2022（4）、2023（1）、2024（4）、2025（8）、2026（15）；合并 2001–2026，2022–2026 共 32 条（64.0%）。v018 跨 2011–2026（2011×1 Ouyang；2016×1 Chen；2022×3 Zhao；2024×3 Chen、Wang；2025×1 Jeon；2026×1 Luo）。
- **工况字段覆盖**：显式 `frequency_hz`：v014 7/10、v015 7/10、v016 9/10、v017 8/10、v018 4/10 → 合并 **35/50（70.0%）**；v018 有 `frequency_hz` 的 4 条为 #2（100 kHz）、#4（128.31 MHz）、#9（500 kHz）、#10（100 kHz）；其余 6 条为直流/热/局放/电容/3D-FEA 电阻，未报单一 AC 频率（部分在 `conditions` 中给出频率范围/开关频率范围文本）。铜厚/镀层：v018 明确数值的有 #1/#2/#3（4×0.5 mm Cu 并联 + 3.5 mm PCB）、#4（17.5 µm 铜）、#5/#6（4×1 oz 或 2×2 oz）、#7（2 oz 铜 + 25 µm 孔壁镀铜）、#9（2 oz）、#10（4 oz）；#8 仅说明 8 层 PCB（铜厚未在所查页给出）。
- **quote 长度**：v018 为 55–225 字符（全部 ≤300；最短为 #10 Table II 行 55 字符，最长为 #9 Table 4.2 摘录 225 字符）；合并后 27–276 字符（v014 66–204，v015 38–232，v016 102–276，v017 27–239）。
- **单位新增**：v018 在测试白名单新增 `V`、`MHz`、`pF`（分别对应 #1、#4、#5）；其余入表值沿用 `mohm`、`uH`、`degC`、`ohm`、`W`。

## 5. 对当前 FEMM / Dowell / Maxwell / 解析模型（L0/L1）的可用性映射

> 本节只是“能否/如何用于校验”的评估，**未运行** PM-DOS 任何模型去复现这些基准。当前仓库能力边界（AGENTS.md §4、`docs/architecture/status_matrix.md`）：`analytical/eddy.py` 为 1-D 单板 AC 因子 `Rac/Rdc = Re[z·coth(z)]`（等价 Dowell m=1 箔片，需铜厚/频率/电阻率）；`analytical/thermal.py` 为稳态 1-D 导热/单过孔桶与套筒热阻（无对流/辐射/走线平面热沉/器件耦合）；`analytical/loss_budget.py` 组合 L1 箔层损耗、L0 Steinmetz 磁芯损耗与集总过孔/铜排 DC 损耗；FEMM 2-D AC 探针仅验证过单箔 10×0.5 mm、0/100/400 kHz 及 V0.1.6 的 1 MHz 单箔/双箔/多层孤立 coupon（不含磁芯/过孔/端接/3-D）；Maxwell 3-D 仅有单铜块/双箔/2via 简化 coupon；无平面变压器漏感、矩阵变压器端接网络、共模扼流圈、寄生电容/谐振或自然对流/高海拔热网络/3-D 全绕组模型。

| # | case_id | 当前模型可直接验证？ | 理由（已有参数 / 缺口 / 建议） |
|---:|---|---|---|
| 1 | `zhao2022_cm_choke_pdiv_measured_603v_50000ft` | **不可直接**（未来 Paschen/E-field/PD 目标） | 仓库无局放起始电压或 3-D 静电场模型；论文给出 50,000 ft Paschen 极限 370 V/mm（设计取 300 V/mm）、h1/h2、磁芯与 PCB 叠层，但完整 3-D 铜图形/屏蔽走线/腔体气压容差与 PD 判据未给；当前仅能把 Paschen 极限 370 V/mm 作 L0 量级核对（603 V 对应约 1.6 mm 特征距离），不能复现 603 V。 |
| 2 | `zhao2022_cm_choke_inductance_measured_94p3uh_100khz` | **不可直接**（缺磁芯有效参数/复磁导率） | 已有 100 kHz、µr=15000、磁芯外形 t/l/w/h 与单匝结构，但缺磁芯有效截面积 Ae、有效磁路长度 le、纳米晶 FT-3M 的复数磁导率/损耗数据与实测夹具模型；仓库无共模扼流圈/纳米晶磁芯 L0 模型；仅可作量级参照。 |
| 3 | `zhao2022_cm_choke_pcb_temp_model_108p5c_190a_50000ft` | **不可直接；但参数最全，最适合扩展 L0 对流热模型** | 论文给出自然对流关联式所需全部空气物性（Table III）、PCB 尺寸 32×158 mm、4×0.5 mm 铜 + 1.4 mm FR4、5.1 W PCB 损耗、50,000 ft 与 190 A DC；仓库 `thermal.py` 仅 1-D 导热/单过孔热阻，无自然对流/高度修正/辐射；实现后可复算 108.5 °C 并与 Fig. 31 实测（仅图形）对照，当前不能直接验证。 |
| 4 | `chen2016_planar_transformer_resonant_frequency_measured_128p31mhz` | **不可直接**（未来准静态电容/PEEC 或 Maxwell 3D 静电场目标） | 几何/叠层（4×(17.5 µm Cu + 0.787 mm FR4) + 0.14 mm 聚酰亚胺、7×ELP22/N49、120 mm、20 °C）较完整；但仓库无 EQS 电容提取（FEMM 2-D AC 是 MQS，不能算层间电容），Maxwell 3-D 仅简化 coupon；需要完整铜图形/端接模型才能复现 128.31 MHz，EQS 估计 120.04 pF→162.41 MHz 本身偏高 26.6%，不能当精确解。 |
| 5 | `chen2024_busbar_capacitance_CN_SW_7p4pf_4L_NPPP` | **不可直接**（未来 Q3D/Maxwell 3D 静电场目标） | Ansys Q3D 提取的布局级电容；板尺寸、层数、铜厚、磁芯厚度明确，但完整铜图形只在 Fig. 21–22，仓库无静电场/寄生电容提取器；可作未来 Maxwell 3D Electrostatic/Q3D 或 2-D 截面电容估算的对照，不能由现有 FEMM MQS 探针复算。 |
| 6 | `chen2024_busbar_hotspot_measured_97p6c_100a_dc` | **不可直接；L0 损耗量级可核** | 由热态电阻 2.64 mΩ、100 A 得总损耗约 26.4 W（L0 焦耳损耗可直接算）；但无环温、风速/发射率与热阻，仓库无 3-D 焦耳热+对流/辐射耦合模型，无法由 26.4 W 推出 97.6 °C；可作为未来 PCB 导体电-热耦合模型的实测目标。 |
| 7 | `jeon2025_pcb_stator_grid_multivia_phase_resistance_0p083ohm_fea` | **不可直接**（3-D 多层 PCB 过孔电流拥挤目标） | 需要 6 层 2 oz 三相 2 匝定子完整走线版图（宽度/长度/端部形状仅 Fig. 1–6）与 3-D 涡流场；仓库 FEMM 仅 2-D 平面电流流 coupon（固定 0 V 过孔壁近似）、无 3-D 多层绕组；与现有耦合桶模型主题相关（过孔均流），但几何/激励不足以复算 0.083 Ω。 |
| 8 | `luo2026_planar_flyback_transformer_max_temp_measured_58p1c` | **不可直接**（热像量级参考） | 58.1 °C 为带未知环温/风速/发射率的热像最高温，未给磁芯/绕组损耗分解与热边界；仓库无平面变压器损耗-热耦合模型；磁芯/绕组/气隙参数完整，可作为未来 3-D FEA+热模型目标，当前只能作量级对照。 |
| 9 | `wang2024_llc_planar_transformer_ac_winding_loss_sim_4p8w` | **不可直接；L1/FEMM 2-D 可做有限量级检查但缺层电流/版图** | 已有 500 kHz、2 oz、每绕组 3 并联层交错、12 层、1:1、Lm/Lr/Cr；但缺逐层电流波形/幅值、完整绕组版图（Fig. 4.9）、磁芯牌号/损耗参数与温度；`loss_budget.py`/Dowell 仅能对简化单层箔做量级估算，不能复现含端接/交错/磁芯的 3-D Maxwell 4.8 W。 |
| 10 | `ouyang2011_pcb_transformer_T1_rac_measured_22p1mohm_100khz` | **不可直接；L1 Dowell 需补齐几何后才可做量级核对** | 已知 100 kHz、4 oz 铜（≈140 µm，100 kHz 铜趋肤深度约 206 µm）、EILP-64/N87、4 匝原边；缺绕组宽度/每匝平均长度 MLT、完整层叠/交错顺序、副边匝数与测量温度；`analytical/eddy.py` 可算单箔 Rac/Rdc 因子（该厚度下接近 1），但无 Rdc 几何与邻近/交错项，不能由现有模型得到 22.1 mΩ。 |

## 6. 局限、合规与清理

- 所有 10 条保持 `CURATED_NOT_REPRODUCED`：本轮**未运行**任何 FEMM/Dowell/Maxwell/L0 模型去复现这些基准；§5 只是可验证性评估。全部物理设计/硬件仍为 `NOT_RELEASED`。
- 本版 7 篇来源中，`K3SILX3A` 占 3 条、`P4ZQKGRG` 占 2 条（均已用 `notes` 的 “Independent quantity” 说明物理量/方法/工况独立，且 4 个去重键无重复）；10 条中 3 条对象为 PCB 母排/PCB 电机定子（非平面变压器），已在 `scope_limits` 与 §4 对象构成中注明，不应把其数值当作平面变压器通用基准。
- 4 条为仿真/模型输出（#3 热模型优化温度、#5 Q3D 电容、#7 3D FEA 相电阻、#9 Maxwell 3D 绕组损耗），其中 #3 的实测验证仅图形、#7 原文存在 21.7% vs 20.76%、0.083 vs 0.0837 Ω、10.4% vs 20.7% 铜损降幅的内部不一致、#5 原文存在 2L-NP “6.7 nF” vs Table 4 “6.7 pF” 不一致、#4 图内标签 128.46 MHz vs 正文 128.31 MHz 不一致，均已在 `conditions`/`notes`/`scope_limits` 记录并按表格/正文主值入表。
- 多条实测点缺环境温度/测量频率/仪器型号/激励条件（#1 激励波形、#2 仪器型号与偏置、#6 环温、#8 环温/热点位置、#10 测量温度/线宽/副边匝数），因此不能换算温升（K）、热阻或通用误差界。
- 只读合规：Zotero 数据库与 PDF 均未修改；PDF 仅只读打开核对，未复制进仓库；生成脚本与临时文件仅位于 `<TEMP>` 并在完成后清理；未修改旧数据集、旧脚本、旧 artifacts、主 DB、桌面/用户文件或注册表。
- 验证：`python -B scripts/validate_datasets.py --output <TEMP>/datasets_validation_v018_curated_preview.json` 对包含本文件的 `datasets/` 通过（0 failures；本文件的 6 条 WARN 均为同文/跨文件重复 DOI 提示，在 v014–v017 中同类存在，属预期）；`tests/test_curated_benchmark_points_v018.py` 全部通过（含空文件显式 skip 不假造与旧四版哈希未变检查）。canonical 验证报告未被本任务覆盖。
