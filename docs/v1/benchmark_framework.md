# Studio V1 论文复现与外部基准验证框架

- **模块**：`src/planarmag/studio/benchmarks.py`
- **测试**：`tests/test_studio_benchmarks.py`
- **状态**：研究用途；**硬件 NOT_RELEASED**；本轮**未运行任何新求解器**、未联网、未读写 Zotero/PDF；所有数据只读自仓库中已有审计文件。
- **基线**：`main@7ae4939`（未执行 git 写操作）。
- **输入来源**：`artifacts/runs/PM020-OC20-20261229/tasks/T18/`（Shindo 4×2 表、Fig.17/21 数字化）、`tasks/T19/`（6 kW 事实/冲突/离线复算）、`artifacts/experiments/PM020-20261229-01a2c024/matrix6k/`（本地 6 kW 615 kHz 矩阵）、`artifacts/experiments/PM020-20261229-01a2c024/report/{summary,winding}.json`、`artifacts/validation/`（FEMM 多层、跨模型对照、Maxwell v016 验证索引）、`databases/literature/catalog.jsonl`、`datasets/literature/curated_benchmark_points_v01*.jsonl`、`docs/research/curated_benchmarks_v018.md`。文件缺失时回退到模块内嵌快照（明确标 `used_snapshot`/`embedded_snapshot_fallback` 并给出 warnings）。

## 1. 五类数据对照框架

| source_type | 层级/口径 | 本模块纳入的数据 | 禁止/不纳入 |
|---|---|---|---|
| `theory` | L0/L1 解析（算术恒等式、1-D Dowell/平板、解析参考） | `R_total = R_i + ΔR` 恒等式；L0 直通路径参考 2.487169 mΩ；L1 对称平板/Dowell 层解析 `F_R`；1-D slab 厚度代理 | 不把无几何输入的解析缩放当作论文复现；不把 0 Hz DC 公式混入 AC |
| `femm` | L2 FEMM **2-D AC**（`solvers/femm/ac_probe.py` 类孤立箔/多层箔 coupon） | PM020 5×0.5 mm 单箔多频 `R_ac/R_dc`；V0.1.6 四层箔 block/interleaved `F_R`（0.1/0.4 MHz） | **FEMM coupled barrel 为 0 Hz DC，绝不进入 AC/3-D 组**；不把 2-D 单箔当作 via/变压器 3-D |
| `maxwell` | L3 Maxwell 3-D（本地 PM020 双过孔 4 布局、SPPS 四层、6 kW 615 kHz 4 端口矩阵、v016 2via coupon） | 仅作为**本地仿真列**，逐条标注对象/频率/网格与可比性 | 不与 2-D FEMM 或 1-D 解析混名；不把简化 coupon 当论文整变压器 |
| `paper_simulation` | 论文作者自己的仿真/设计值（JMAG、2-D Maxwell、论文 FEA、论文设计折中） | Shindo Fig.17 铜损/Fig.21 副边电流；6 kW 12.2 W/~18 W/Fig.12 层电流；Ranjram COMPEL 2-D Maxwell FR；DB055 手册摘要（仅变换器级归入其对应项） | 不把设计选择（6 kW 25 µH）当作实测目标或仿真结果；不把缺定义的数字换算成可比误差 |
| `paper_experiment` | 论文实测/样机值（L4 文献值） | Shindo 4×2 1 MHz LCR 总电阻与 Fig.15 附加电阻；6 kW 实测 13 µH/85 nH/70 nH、98.75%/97.8%；DB055 手册效率（工业手册、未同行评审） | 不把文献实测当作 PM-DOS 自己的 L4 实验；平台 L4 实验仍为 0 |

**差异口径**：`difference_pct = (source_value − reference_value) / reference_value × 100`。多项条目时 `difference_pct` 为各项有符号相对差异的均值，`difference_detail` 保留逐项值；非可比条目标 `comparability = NON_COMPARABLE_*` 且 `difference_pct = null`，缺失/无能力标 `available = false`、`value = null`，**不编造差值**。所有组固定包含五个 `source_type` 键（17 组 × 5 = 85 行），便于前端按基准/指标并排展示。

## 2. 五个重点基准包（`get_benchmark_pack()`）

| # | benchmark_id | 来源 / DOI | 本地可得性 | 复现状态 | 关键缺口 |
|---:|---|---|---|---|---|
| 1 | `shindo2025_via_placement` | Shindo et al., INTELEC 2025, DOI `10.1109/intelec63987.2025.11214764`（Zotero `ZEWY43E9` / 附件 `N8SJGXY8`） | 本地 Zotero 原文可得（T18 已只读核对；catalog 记录 `fulltext_available=false` 已过期但按只读约束未改） | **UNVERIFIED**（T18 仅提取/数字化范围 VERIFIED） | d=1.0 附加电阻仅导出估计；σ/温度/JMAG 频率/过孔尺寸未报；连接引脚占比 1.05–1.10% 对正文约 2% 未解 |
| 2 | `prakash2026_6kw_llc` | Prakash & Li, APEC 2026, DOI `10.1109/APEC51134.2026.11517167`（Zotero `YY66EZPY` / 附件 `XLDNN8C7`） | T19 核对元数据/事实；本地 matrix6k 存档 615 kHz 矩阵只读 | **UNVERIFIED**（T19 事实/离线复算范围 VERIFIED） | 12.2 W / ~18 W / 层电流 / 效率未复现；缺 8 层几何、端接、磁芯气隙、DMR59 复磁导率/损耗曲线、激励与求解设置 |
| 3 | `ranjram2019_planar_magnetic_terminations` | Ranjram, Acosta & Perreault, COMPEL 2019, DOI `10.1109/COMPEL.2019.8769642`（Zotero `BQ8SJ58K` / 附件 `VD3G3ZSS`） | catalog 列 PDF 存在（本轮未重读/未复制）；数值来自 curated v014 两条 | **NOT_ATTEMPTED** | 镀层厚度/孔高/板厚/温度/焊盘边界未单列；无 2-D 过孔阵列 AC 模型（FEMM coupled 仅 0 Hz DC） |
| 4 | `prakash2023_tpel_termination_optimization` | Prakash, Nabih & Li, IEEE TPEL 2023, DOI `10.1109/tpel.2022.3230639`（Zotero `EI6XA3R4`） | **不可得**：catalog `fulltext_available=false`、`attachments=[]` | **UNAVAILABLE** | 无本地全文、无可核实数值；不编造。Prakash 2021 硕士论文 `AB67DL37` 为不同来源，不替代 |
| 5 | `innoscience_db055_12kw` | Innoscience DB055-INNDDD12KA1 12 kW HVDC Demo Manual Rev 0.5（无 DOI；Zotero `T33P6IHK` / 附件 `LVJ55U7Q`；工业手册） | catalog 列 PDF 存在（未重读/未复制）；仅 `curated_benchmarks_v018.md` N6 摘要事实 | **NOT_ATTEMPTED** | 只有变换器级效率/BOM，无平面变压器损耗/温度/寄生数值表；非同行评审 |

复现状态词汇：`VERIFIED`（输入完整、带记录检查地复现） / `SOLVED_UNVERIFIED`（有本地求解/model 结果但不是论文目标的已验证复现） / `UNVERIFIED`（论文事实已核对但复现未达成） / `NOT_ATTEMPTED`（未尝试：缺能力/输入） / `UNAVAILABLE`（所需来源/数据本地不可得）。**本轮五个基准均非 `VERIFIED`，也没有新求解**；T18/T19 的 `VERIFIED` 仅指论文事实提取/审计与离线复算范围。

### 2.1 基准 1：Shindo INTELEC 2025 过孔 4 布局 × 2 间距（单位 mΩ）

理想变压器基准：单块 PCB 实测 `R_s = 251 mΩ`，`r = R_i/(4R_s) = 0.5` → `R_i = 502 mΩ`（`4R_s = 1004 mΩ`）。测量：1 MHz LCR 表 ZM2376，原边测、副边短路；P1–P4 各测 6 次平均、P5–P8 各测 5 次平均；未报误差棒/标准差。附加电阻 = 总交流电阻 − 理想变压器电阻 `R_i=502 mΩ`（Fig.15 轴标写 “AC Resistance” 但图题/正文定义为增量）。

| 孔位 | d=0.125 mm（样机） | 总电阻 mΩ | 附加电阻 mΩ（Fig.15 报告） | d=1.0 mm（样机） | 总电阻 mΩ | 附加电阻 mΩ |
|---|---|---:|---:|---|---:|---:|
| Placement 1（集中） | P1 | 642.0 ± 0.5（正文精确） | 140.0 ± 0.5 | P5 | 602.0 ± 0.5（正文精确） | 未报告；导出 100.0 ± 1.5* |
| Placement 2（集中） | P2 | 626.0 ± 2.0（Fig.20 数字化） | 124.0 ± 0.5 | P6 | 594.0 ± 3.0（数字化） | 未报告；导出 92.0 ± 4.0* |
| Placement 3（分散） | P3 | 615.0 ± 2.0（数字化） | 113.0 ± 0.5 | P7 | 592.0 ± 3.0（数字化） | 未报告；导出 90.0 ± 4.0* |
| Placement 4（分散远离整流） | P4 | 602.0 ± 0.5（正文精确） | 100.0 ± 0.5 | P8 | 589.0 ± 0.5（正文精确） | 未报告；导出 87.0 ± 1.5* |

\* **d=1.0 mm 的附加电阻为导出估计**：原文没有 Fig.15 等价图/表，只能按 `总电阻(Fig.20) − 502 mΩ` 导出，并假定 `R_i=502 mΩ` 在 d=1.0 mm 不变（作者未声明）。模块中这 4 行 `additional_resistance_reported_mohm = null`、`additional_is_derived_estimate = true`、`additional_estimate_flag = "DERIVED_ESTIMATE_ASSUMES_RI_502_NOT_REPORTED"`、`derived_additional_estimate_mohm = 100/92/90/87`、`derived_uncertainty_mohm = 1.5/4.0/4.0/1.5`。d=0.125 行 `additional_reported_available = true`，`additional_estimate_flag = "REPORTED_FIG15"`。

其他原文事实：JMAG 3-D 仿真（1 Arms 正弦原边；**仿真频率未写明**）：Fig.17 铜损分层合计 P1 0.6084 W、P2 0.6049 W、P3 0.5904 W、P4 0.5941 W（各柱 ±0.001 W），Connection Pin 占比数字化 1.08/1.06/1.05/1.10%，与正文“约 2%”不一致（未解，仅记录）；Fig.21 副边 A1/A2 电流（A）：P1 4.58/7.26、P2 4.35/7.45、P3 4.20/7.60、P4 4.22/7.67、P5 5.37/6.32、P6 5.20/6.61、P7 5.12/6.67、P8 5.11/6.72（A2 占比 61.32/63.14/64.41/64.51%，d=1.0 时 54.06/55.97/56.57/56.80%）。缺失：铜电导率、温度、测量标准差、JMAG 仿真频率、过孔孔径/孔铜厚。PM-DOS 本地 Maxwell 双过孔（2 箔 2 孔 coupon，0–400 kHz）量级 2.4–2.7 mΩ，与论文 589–642 mΩ 不同对象、不同频率（约 200–260 倍差），不进行数值差比较。

### 2.2 基准 2：Prakash & Li APEC 2026 6 kW 800 V/50 V LLC

规格：800 V/50 V、6 kW（两变压器各 3 kW）、615 kHz、DMR59 Mn-Zn 铁氧体、2070 W/in³、样机 72×60×11 mm；磁芯仅给 r=5 mm、a=13 mm、c（绕组宽）=6.9 mm；8 层自上而下 `S1,P1,P2,S2,S3,P3,P4,S4`，原边 4 层串联 4 匝、副边 4 层并联，气隙位于叠层中面（长度/形状未给）。

| 指标 | 论文值 / 口径 | 本地只读值（存档 615 kHz Maxwell 矩阵） | 判定 |
|---|---|---|---|
| Lm（每台） | 设计选择 **25 µH**（p.5 §IV，非目标）；实测 **13 µH**（p.7 §VI/Table II） | 4M 开路 **13.061084 / 13.061689 µH**；对 13 µH **+0.4699% / +0.4745%**；对 25 µH −47.756% / −47.753%（仅口径提示，非误差） | 半可比代理；25 与 13 不可混用/平均 |
| Lr / Lsc（每台） | p.7 正文 **85 nH** vs Table II **70 nH**（冲突未解）；正文 `Ln≈186`：13/85=152.94，13/70=185.71 → 算术支持 70 nH | Lsc 短路代理 **77.704184 / 77.796800 nH**；对 70 nH **+11.006% / +11.138%**；对 85 nH **−8.583% / −8.474%**；本地 `Lm_4M/Lsc` ≈ 168.087 / 167.895 | 原文冲突保留双值；Lsc 仅代理，非 3-D Lr 预测 |
| 副边绕组损耗 @100 ℃ | **12.2 W** 整机（两台合计）副边 PCB 绕组仿真；不含 SR 端接（~18 W）与磁芯；满载 97.8% → 总损耗 132 W | T1 副边 **16.191147 W** + T2 副边 **16.171943 W** = **32.363090 W**（每台值含本地 link 对象；原边合计 14.387905 W；总铜损 46.750995 W） | **不可直接比**：单台含 link vs 整机纯绕组；既有 `difference.csv` 对应行把 16.19/16.17 W 并列 12.2 W 缺“单台 vs 整机”限定（只读标记，未改文件）；32.363/12.2=2.6527 仅信息比，不是误差 |
| SR 端接损耗 @100 ℃ | **约 18 W** 整机仿真端接损耗（与 SR 器件导通约 42 W 柱分列） | 未建模/不可用（缺 via、SR 焊盘/落地、回流铜面几何） | 不可比 / UNVERIFIED |
| 副边层电流与外层占比 | Fig.12(b) 标签 iS1=25、iS2=27、iS3=27、iS4=25 A（RMS/峰值/平均、积分面/时刻、T1/T2 归属未定义）；外层占比 **48.077%**（内层略高，外/内 0.926） | T1 峰值 25.856/22.324/22.275/24.084 A，外层 **52.825%**（+4.748 pp）；T2 25.836/22.452/22.072/24.114 A，外层 **52.872%**（+4.795 pp）；外/内 1.120/1.122 | **模式相反，不可由统一幅值约定修正** |
| 样机效率 | 实测峰值 **98.75%**（约 3 kW 读图）、满载 **97.8%**（6 kW）；Fig.16 另有计算虚线 | 仅有铜损离线模型，无法给出整机效率 | 不可比 / UNVERIFIED |

本地存档模型假设（均非论文确认）：`SPPSSPPS`、原边串联/副边并联、气隙 0.32 mm、线性无损磁芯 `mu_r=1300`（DMR59_linear_mu1300）、`Cu_100C` σ=44.127 MS/m、铜厚 70 µm、pitch 0.35 mm、615 kHz 纯正弦基波（4 端口 `I_T1_P, I_T1_S, I_T2_P, I_T2_S`）；网格记录 223,854 四面体、8 次自适应（最大 9）、能量误差 0.73804%、Δ能量 0.21739%（仅存档求解记录，非本轮新求解）。SR 单周期存档波形（3519 点、615 kHz）基波代入同一矩阵：输出 49.7357 V / 5936.73 W，总铜损 46.9369 W（比额定正弦 +0.3978%）。`group16k5_interface.json` 仍为 `BLOCKED`，不用于 6 kW 结论。原文冲突编号：C1（85 vs 70 nH）、C2（25 设计 vs 13 实测）、C3（Fig.17 图题误重复效率图题）、C4（difference.csv 单台/整机口径）、C5（Fig.12 层电流模式相反）、C6（本地 μr/气隙/σ 假设非论文数据）。

### 2.3 基准 3：Ranjram et al. COMPEL 2019《Design Considerations for Planar Magnetic Terminations》

curated v014 两条（均为 `PAPER_SIMULATION`、`CURATED_NOT_REPRODUCED`，2-D ANSYS Maxwell）：

- 孤立 1×5 过孔阵列：1 MHz，a（外半径）=10 mil，s（边到边）=10 mil，N=5，总 1 A peak 正弦，**FR = R_ac/R_dc = 1.38**（等效 Ne=3.6）；薄镀层假设（典型 1 mil=25.4 µm，对应 1 MHz 下相对趋肤深度较薄，但并非零厚度）。
- 端接对（两 1×5 阵列）：1 MHz、a=s=10 mil、间距 dt=0.8 mm、每端净 1 A peak 反相，**edge FR = 2.1，broadside FR = 1.61**（edge 比 broadside 高 30.43%）。

本地可得性：catalog `fulltext_available=true`，列有附件 `VD3G3ZSS`（6,230,290 B）和中文保留版 `J867WDRP`；本轮未打开/未复制 PDF，数值来自 page-verified curated 行。缺失：镀层厚度与孔高/板厚未单列；温度/电导率未写；edge/broadside 几何精确定义与 dt 量测基准未知；是否含焊盘/端接铜未说明；无实测对照。Why NOT_ATTEMPTED：PM-DOS 无 2-D 过孔阵列 AC 模型（FEMM AC 仅单箔；FEMM coupled 为 0 Hz DC，不能产出 AC FR）。

### 2.4 基准 4：Prakash, Nabih & Li TPEL 2023《Termination Design Optimization of High-Current PCB-Winding Matrix Transformers》

catalog 记录 `zot-EI6XA3R4`（Zotero `EI6XA3R4`，DOI `10.1109/tpel.2022.3230639`，IEEE TPEL，2023，作者 Pranav Raj Prakash / Ahmed Nabih / Qiang Li）：`fulltext_available=false`、`attachments=[]`；仅元数据。**无本地 PDF/全文、无 curated 行、无已核实数值**；模块 `key_values.verified_numeric_values = []`，`reproduction_status = UNAVAILABLE`，未编造任何数值。注：Prakash 2021 VT 硕士论文（Zotero `AB67DL37`，curated v017 有 3 条：1 MHz 原边折算 642 mΩ、1 kW/400 kHz 磁芯最高 53 ℃、改良端接 3-D FEA 副边 1.37 mΩ/36.6 nH）是**不同来源**，不替代本文。

### 2.5 基准 5：英诺赛科 DB055-INNDDD12KA1 12 kW HVDC 演示样机手册（Rev 0.5）

catalog 记录 `zot-T33P6IHK`（Zotero `T33P6IHK`，附件 `LVJ55U7Q`，作者 Eric Meng，2026-07-10，报告类，无 DOI，全文可得=true 3,394,377 B，非同行评审工业手册）。`docs/research/curated_benchmarks_v018.md` 第 116 行（N6）摘要（引手册 p.2/p.10/p.20）：800 V 输入、两路 50 V/120 A 输出、12 kW；峰值效率 **98.63% @50% 负载**、满载 **98.18%**；BOM 列 `T_6KW` 变压器 ×2。**无平面变压器损耗/温度/寄生参数数值表**，因此不进入 curated JSONL 点；模块 `key_values.transformer_level = null`，`reproduction_status = NOT_ATTEMPTED`（变换器级、工业手册级事实仅供参考；当前铜损模型无法算整机效率）。相关拆解文章 `VPUAVJNL` 存在但未使用（`used=false`）。PDF 未在本轮重读/复制。

## 3. 五类对照矩阵（`build_comparison_matrix()`）

结构：`groups[17]` + 扁平 `rows[85]`；每组固定五个来源键，`tier` 映射为 `L0_L1_ANALYTICAL / L2_FEMM_2D_AC / L3_MAXWELL_3D / PAPER_SIMULATION_AUTHOR / PAPER_EXPERIMENT_AUTHOR`。缺失/不可比条目不会给出 `difference_pct`。

| 组（group_id 摘要） | 基准/指标 | 关键数值与差异 |
|---|---|---|
| `shindo2025_via_resistance_4x2` | Shindo 总/附加电阻 | paper_experiment 8 行（含 d=1.0 导出标记）；theory 仅算术恒等式（R_i=502）；paper_simulation Fig.17 铜损/Fig.21 电流标 NON_COMPARABLE（频率未写、铜损≠LCR 电阻）；femm 缺能力；maxwell 为本地 2via coupon 标 NON_COMPARABLE（无差值） |
| `prakash2026_6kw_Lm_per_transformer` | Lm µH | maxwell 4M 开路均值 13.061387 µH vs 实测 13 µH：**+0.4722%**（T1 +0.4699%、T2 +0.4745%）；vs 25 µH 设计选择 −47.756/−47.753%（detail，仅提示） |
| `prakash2026_6kw_Lr_or_Lsc_per_transformer` | Lr/Lsc nH | paper 冲突 85/70 nH；maxwell Lsc 77.7042/77.7968 nH：vs 70 **+11.006/+11.138%**，vs 85 **−8.583/−8.474%**；`difference_pct=null`，detail 双口径 |
| `prakash2026_6kw_secondary_winding_loss_100C` | 副边损耗 W | paper_simulation 12.2 W（整机两台合计，100 ℃）；maxwell 32.3631 W（T1 16.1911 + T2 16.1719，含 link 单台值）标 **NON_COMPARABLE_SCOPE_AND_MODEL**、`difference_pct=null`；信息比 2.6527 明确非误差；paper_experiment 无独立实测 |
| `prakash2026_6kw_sr_termination_loss_100C` | SR 端接损耗 W | paper_simulation ≈18 W；maxwell 不可用（缺 via/SR/回流网络）；femm 不适用（0 Hz DC 不混入）；theory/femm/experiment 缺失 |
| `prakash2026_6kw_secondary_layer_outer_share` | 外层占比 % | paper 48.0769%（25/27/27/25 A）；maxwell T1 52.8249% / T2 52.8718%（+4.748/+4.795 pp，相对 +9.875/+9.973%，均值 **+9.9246%**），`PATTERN_MISMATCH_NOT_FIXABLE_BY_COMMON_SCALE` |
| `prakash2026_6kw_full_load_efficiency` | 整机效率 % | paper_experiment 峰值 98.75%（约 3 kW）、满载 97.8%；maxwell/theory/femm 不可用；paper_simulation 仅计算曲线无数值 |
| `ranjram2019_via_array_and_pair_FR` | 过孔阵列 FR | paper_simulation FR=1.38（孤立 1×5）；pair edge 2.1 / broadside 1.61；femm 缺能力；maxwell 本地 400 kHz 2via FR 1.055–1.067（`NON_COMPARABLE_DIFFERENT_OBJECT_FREQUENCY_AND_TOPOLOGY`） |
| `prakash2023_tpel_termination_optimization_unavailable` | 端接优化 | 五类来源全部不可用/未尝试；无值无数值差 |
| `innoscience_db055_converter_efficiency` | 变换器效率 % | 仅 paper_experiment 工业手册摘要：峰值 98.63%（50% 负载）、满载 98.18%、12 kW、T_6KW×2；maxwell 不可用（仅铜损模型） |
| `pm020_maxwell_2via_coupon_R` | 本地双过孔 R mΩ | Maxwell DC fine 2.494658/2.533145/2.446524/2.488639；AC 100 kHz 2.525678/2.562048/2.483856/2.522843；400 kHz 2.646842/2.673082/2.61125/2.637734（FR 1.0610/1.0552/1.0673/1.0599）；L0 直通参考 H_NOM 2.487169 mΩ（与 4 布局 DC 差 −0.300%/−1.815%/+1.662%/−0.059%，均值 −0.128%）；v016 2via coupon 100 kHz fine 2.415684、400 kHz coarse/fine 2.561313/2.561307 mΩ；FEMM 缺（2-D 不等同 3-D 双孔） |
| `pm020_spps_4layer_winding` | 本地 SPPS 四层 | Maxwell coarse/fine：Lsc 19.7833/19.6577 nH、2M 0.95768/0.95606 µH、铜损 18.4617/18.4302 mW；粗细节网格差 Lsc 0.6390%、2M 0.1701%、损耗 0.1707%；无独立 L0/匹配 FEMM |
| `pm020_femm_multilayer_4layer_foil` | FEMM 4 层箔 `F_R` | 100 kHz：block FEMM 4.97835 vs Dowell 7.10083（Dowell 高 +42.63%）；interleaved 1.88118 vs 2.35534（+25.21%）；400 kHz：block 11.18767 vs 14.50147（+29.62%）；interleaved 4.01625 vs 4.78457（+19.13%）；Dowell−FEMM 均值 **+29.15%**（FEMM 相对 Dowell −16%…−30%），maxwell 无匹配 4 层模型不混入 |
| `foil_5x0.5mm_ac_{1k,10k,100k,400k}hz`（4 组） | 5×0.5 mm 截面 `R_ac/R_dc` | 以 Maxwell 单块为参考：FEMM 差 +0.0078% / +0.5580% / **+4.1052%** / +0.3668%；1-D 对称平板差 −0.0964% / −6.6498% / **−30.9673%** / −29.4242%。注：Maxwell 单块本身对 1-D 为 `UNVERIFIED_LIVE`，与 FEMM 吻合仅跨模型观察 |

## 4. 6 kW 参数敏感性（`sensitivity_6kw(params=None)`）

- **状态固定**：`UNVERIFIED_ANALYTICAL_SENSITIVITY_ONLY`；`new_solver_run=false`；`NO_3D_PREDICTION`。仅以本地存档 615 kHz 矩阵为锚点做解析缩放，**不声称重新求解**。
- **参数输入**：`params` 为 `None`、`{}` 或 `{参数名: [min, max]}` / `{参数名: {"min":…, "max":…, "steps":…}}`；`base` 由存档基线固定（若显式给出须等于基线，否则 `ValueError`）。非法范围（`min >= max`、非正物理量、`mu_r <= 1`、SR 端接损耗 `<0`、base 不在区间、未知键、NaN/inf、非整数 steps/超出 2..51、非映射参数）一律 `ValueError`。
- **基线与假设**：Lm 4M 开路 13.061084/13.061689 µH（均值 13.061387）；Lsc 77.704184/77.796800 nH（均值 77.750492）；Ln 代理 168.087/167.895（均值 167.991）；总铜损 46.750995 W；副边铜损 32.363090 W；外层占比 T1 52.8249%、T2 52.8718%（论文 48.0769%）。

| 参数 | 基线 | 默认范围（步数） | 公式 / 代理 | 弹性（base） | 端点结果 | 范围摆幅 % | 排序 |
|---|---:|---|---|---:|---|---:|---:|
| `copper_thickness_um` | 70 µm | 35–140（5） | `P∝(F_R(t)/t)/(F_R(t0)/t0)`，1-D 单侧平板 `Re[z coth z]` @615 kHz | −0.9063 | 91.429 → 30.494 W（35→140 µm） | 199.82 | 1 |
| `sr_termination_loss_w` | 0 W | 0–18（4） | `32.363090 + w`（加性口径场景，用论文 ~18 W 仅作上限参考） | n/a | 32.363 → 50.363 W | 55.62 | 2 |
| `mu_r` | 1300 | 1100–1500（5） | `Lm = Lm_base × μr/1300`（线性、上界代理） | +1.00 | Lm 11.052 → 15.071 µH；Ln 142.15 → 193.84 | 36.36 | 3 |
| `gap_mm` | 0.32 mm | 0.28–0.36（5） | `Lm = Lm_base × 0.32/gap`（忽略磁芯磁阻底/边缘磁通） | −1.00 | Lm 14.927 → 11.610 µH；Ln 191.99 → 149.33 | 28.57 | 4 |
| `frequency_khz` | 615 kHz | 500–700（5） | `P = P_base × sqrt(f/f0)`（高频趋肤渐近代理） | +0.50 | 42.154 → 49.877 W | 18.32 | 5 |
| `copper_sigma_ms_m` | 44.127 MS/m | 41.64–46.93（5） | `P = P_base × σ0/σ`；范围为由 58 MS/m@20 ℃ + α=0.00393/K 推得 120 ℃/80 ℃ 包络 | −1.00 | 49.543（41.64）→ 43.959 W（46.93） | 12.70 | 6 |
| `amplitude_factor` | 1.0 | 0.5–2.0（5） | 四层电流同乘 k → 外层占比不变；层电流线性缩放 | 0.00 | 外层占比恒 52.8249% / 52.8718% | 0.00 | 7 |

**不变量**：均匀幅值因子（如 RMS/峰值换算）在外层占比中严格抵消——T1 52.8249%、T2 52.8718% 不随 k∈[0.5,2] 改变，仍与论文 48.0769% 相差约 +4.75/+4.80 pp；因此“统一幅值约定”不能解释 Fig.12 的内层高（论文）与本地外层高（52.8%）的顺序冲突。**排序说明**：按主指标在指定假设范围内的相对摆幅 `(max−min)/min×100` 降序；厚度代理排第一是因为 35 µm 下端使 1-D 平板代理损耗增至 1.956 倍且假设范围较宽，属代理上限敏感度，不是 3-D 预测。**敏感性限制**：气隙/μr 忽略磁芯磁阻底、边缘磁通、DMR59 非线性；电导率/频率/厚度忽略多层邻近效应、谐波、磁场分布与过孔/端接铜；SR 场景仅为论文 ~18 W 的加性算术，不验证也不复现 18 W；12.2 W/~18 W 缺几何/激励，不给出直接误差%。

## 5. 稳定 API 与导出策略

| API | 说明 |
|---|---|
| `get_benchmark_pack(root=None) -> dict` | 5 基准对象：`source`/`doi`、`local_availability`、`paper_facts`、`key_values`、`scope_conflicts`、`reproduction_status`、`missing_materials`、`evidence_paths`、`data_sources`；`benchmarks` 有序列表 + `benchmarks_by_id`；顶层 `hardware=NOT_RELEASED`、`new_solver_run=false`。`root` 仅用于测试/只读加载替换根目录。 |
| `build_comparison_matrix(root=None) -> dict` | 17 组 ×5 来源 = 85 行；`groups[].sources` 固定五键，`rows[]` 扁平；`difference_convention`、`comparability_legend`、`l2_dc_not_mixed`、`local_sources`。 |
| `sensitivity_6kw(params=None, root=None) -> dict` | 上述 7 参数默认假设范围、假设说明、结果行（34 行）、排序、不变量、限制、`unverified_flags`；只接受有限合法范围，非法抛 `ValueError`。 |
| `reproduction_status_summary(root=None) -> dict` | 每基准复现状态/理由/证据路径/缺失输入/关键冲突；`new_solver_run=false`；`counts = {VERIFIED:0, SOLVED_UNVERIFIED:0, UNVERIFIED:2, NOT_ATTEMPTED:2, UNAVAILABLE:1}`。 |
| `write_benchmark_csv(out_path, root=None) -> dict` | 可选导出扁平矩阵 CSV；仅允许写入 `<root>/artifacts/v1_studio/` 下 `.csv` 文件（拒绝其他路径/非 csv/目录本身且不创建任何目录）；同目录临时文件 + `os.replace` 原子写；返回 path/rows/bytes/sha256。读 API 永不写文件。 |

执行边界（已由测试强制）：模块不导入 `socket/requests/urllib/http/subprocess/pyfemm/pyaedt/win32com/sqlite3`；无 `os.system/popen`；写打开仅出现在 `write_benchmark_csv`；读 API 调用前后输入文件 SHA-256 不变；`socket.socket` 被禁用时四个读 API 仍正常返回。

## 6. 未决问题与缺口（诚实清单）

1. **Shindo**：d=1.0 mm 附加电阻只有假设 `R_i=502 mΩ` 下的导出值；Fig.17 连接引脚占比数字化 1.05–1.10% 与正文“约 2%”不一致；σ/温度/JMAG 频率/过孔尺寸缺失；catalog `ZEWY43E9` 记录过期（未改）。
2. **6 kW**：Lr 85 vs 70 nH 原文冲突未解（保留双值）；12.2 W 按“整机两台合计、仅副边绕组仿真”解读但缺逐项数值表；~18 W 端接不可复现；Fig.12 层电流定义缺失且模式与本地相反；本地模型含 link、无完整 SR 端接/磁芯损耗/热场，μr=1300/气隙 0.32 mm/σ=44.127 MS/m 均为本地假设；`difference.csv` 单台/整机口径仅标记未改；16.5 kW 接口仍 BLOCKED。
3. **Ranjram 2019**：镀层厚度/孔高/温度/焊盘边界缺失，无 2-D 过孔阵列 AC 能力，未尝试复现；catalog PDF 未重读。
4. **Prakash 2023 TPEL**：本地无全文/附件，状态 `UNAVAILABLE`，无数值；不得用 2021 硕士论文代替。
5. **Innoscience DB055**：仅工业手册目录级变换器效率/BOM 摘要，无变压器数值表；非同行评审；未重读 PDF。
6. **敏感性**：全部为解析缩放代理，非新求解/非 3-D 预测；厚度/频率/电导率代理尤其粗略，不能作为设计裕量或许可依据。
7. **硬件**：所有结果研究用途，**NOT_RELEASED**；未做绝缘/热/安规/制造签核。
