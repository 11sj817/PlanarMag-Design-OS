# Core-loss Steinmetz parameters — dataset v013

`steinmetz_parameters_v013.jsonl` 是 PlanarMag-Design-OS 的软磁铁氧体 Steinmetz 参数小型数据集
（v013，检索日期 2026-12-28）。**共 41 条结构化记录、10 种材料**，全部由
`scripts/collect_core_loss_parameters.py` 在运行时从三个厂商一手来源解析并原子写入；没有任何数值来自记忆、
截图、二手博客或第三方拟合。原始厂商 PDF/XLS 不保存在仓库中：脚本下载到临时目录、记录 SHA-256 与字节数、
解析后即删除。

- `steinmetz_parameters_v013.jsonl`：SHA-256 `42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553`，
  125 341 字节，41 行；2026-12-28 重跑采集脚本得到逐字节相同的文件。

| 来源 | 记录数 | 材料 | `verification_status` |
|---|---|---|---|
| Ferroxcube 官方 Steinmetz 系数工作簿 `FXCStainmetzCoefficients.xls` | 21 | 3C90、3C94（3 段）、3C95（3 段）、3C96（3 段）、3C98（3 段）、3F3（3 段）、3F4（2 段）、3F36（3 段） | `PRIMARY_MANUFACTURER_FILE_READ` |
| TDK Corporation《Mn-Zn Ferrite – Material characteristics》edition 20261123，p.6/22 | 6 | PC95（25/60/80/100/120/140 °C） | `PRIMARY_DATASHEET_READ` |
| TDK Ferrite Magnetic Design Tool（官方在线工具）N87 表 | 14 | N87（温度扫描 9 条 + 频率扫描 5 条） | `PRIMARY_MANUFACTURER_TOOL_READ` |

> **定位**：这些是厂商报告/拟合的**典型正弦损耗参数**，只用于 L0/L1 研究计算与后续 `core_loss.py` 接入，
> 不是硬件放行、绝缘/热鉴定或制造签核数据。所有物理设计仍为 `NOT_RELEASED`。

## 1. 来源明细（均于 2026-12-28 实际读取）

### 1.1 Ferroxcube — Steinmetz coefficients workbook

- 页面：<https://www.ferroxcube.com/en-global/design_tool/index>（正文 “Steinmetz coefficients are avaialble
  in following file : Steinmetz coefficients”，链接 title 属性 “Stainmetz coefficients”）。
- 文件：<https://www.ferroxcube.com/upload/media/design/FXCStainmetzCoefficients.xls>
- SHA-256 `315f9a8a9bffb70f14a829ba7b631ae7687b3570e5515178cd689296b902c619`，537 088 字节。
  文档属性（LibreOffice 转换后查看）：created 2012-04-27，modified 2019-12-19；工作表 `Loss Coefficients`
  的 `Update` 列最新序列号 43818 亦为 2019-12-19。
- 工作表 `Loss Coefficients`：输入/输出约定单元格 `L2="Freq", P2=200000 Hz`、`L3="B", P3=0.15 T`、
  `L4="T", P4=100 °C`、`F4="(f in Hz, B in T, T in deg C)"`、`R2="(Sine signal)"`、表头 `P6="Pv (mw/cc)"`；
  系数列 `A..J` = Material、Status、Freq min、Freq max、Cm、x_1、y_1、Ct2_1、Ct1_1、Ct_1。
  例：`O7 = E7*freq^F7*flux^G7*(H7*temp^2-I7*temp+J7)/1000`。
- 工作簿备注文本框（原文摘录，仅作为限制，不是数值数据）：系数为未应力 toroid T25/15/10 的典型性能；标准形状
  因棱角、截面不均匀和研磨应力会略差；未计入涡流；结果大于 1000 mW/cm³ 不可靠；
  **3F46、3F45、3F4 系数仅在 ≤50 mT 或 ≤1000 mW/cm³ 内可靠**（3F4 行据此填 `b_max_t = 0.05`，其余材料
  `b_max_t = null`）；3F46、3C95F 不符合 Pv(T) 抛物线，工作簿按特定温度单独给系数（未纳入本数据集）。
- 每个记录对应工作簿中的一行（`source_page_or_table` 列出全部单元格原值）；工作簿使用
  `freq >= Freq min` 且 `freq < Freq max` 判定频段，`f_min_hz` / `f_max_hz` 保存印刷边界原值
  （如 3C90 为 20000 / 200001 Hz，即含 200 kHz；3C94 第 16 行、3F4 第 30 行为 `fmax = fmin + 1` 的单点延伸段）。
- `3F3` 在工作簿 `Status` 列为 `Obsolete`；`3C95/3C96/3C98/3F36` 为 `Design in`；`3C90/3C94/3F4` 为 `Standard`。

### 1.2 TDK Corporation — Mn-Zn Ferrite Material characteristics（PC95）

- 文件：<https://product.tdk.com/system/files/dam/doc/product/ferrite/ferrite/ferrite-core/catalog/ferrite_material_characteristics_en.pdf>
  （普通 requests UA 直连会得到 HTTP 403，脚本使用完整浏览器请求头后 200；该站点策略可能变化）。
- SHA-256 `ab3313f962da16de9dc3d94735582781385abc8b399c4638ee76133c3cb254d4`，474 135 字节，22 页；
  封面 “November 2026”，页脚 `20261123 / ferrite_material_characteristics_en`，PDF 元数据 2026-11-23/24。
- 位置：**p.6/22**，“PC95 series for switching power supplies — □Steinmetz constant”。
  印刷公式 `Pcv = k × Freq.^α × B^β`，单位声明 `Pcv: Core loss [kW/m3]`、`Freq.: Frequency [kHz]`、
  `B: Magnetic flux density [mT]`；`Calculation range: 100～300 [kHz], 50～200 [mT]`；`Test core: T20X5X10`。
  TDK 注明：超出计算范围时与实测值差异可能变大；损耗依赖形状与尺寸，计算值仅作参考。
- PC95 行原值（每温度一列）：25 °C `k=1.032E-06, α=1.587, β=2.333`；60 °C `2.003E-07, 1.746, 2.455`；
  80 °C `6.871E-08, 1.836, 2.552`；100 °C `2.735E-08, 1.903, 2.664`；120 °C `2.843E-08, 1.907, 2.684`；
  140 °C `4.174E-08, 1.897, 2.653`。
- 同文档 p.4/22 概览表 PC95 列（`100kHz, 200mT`，sinusoidal）为 25 °C 350、60 °C 300、100 °C 280、
  120 °C 330 kW/m³，仅用于对照（见 §3）。同页还有 PEL95、PEM95、PEH95，未纳入本数据集。

### 1.3 TDK Ferrite Magnetic Design Tool — N87 局部 Steinmetz 系数

- 工具入口：<https://tools.tdk-electronics.tdk.com/mdt/index.php/>；帮助页
  <https://tools.tdk-electronics.tdk.com/mdt/index.php/help_main>（“You can see ‘Steinmetz coefficients’ for power
  materials on the bottom of the page.”），公式图 `/mdt/images/steinmetz.png`：
  `P_C = K_F * V_e * p_vsin * (f / f_b)^α * (B / B_m)^β`，其中 `p_vsin` 为 `kW/m³`、`f_b` 为 `kHz`、`B_m` 为 `mT`、
  `T` 为 `°C`。在线工具材料列表共有 12 个 TDK Electronics 功率材料（N27、N41、N49、N51、N72、N87、N88、N92、
  N95、N96、N97、PC200；N87 的选项值 id=135）；**不含 PC95**（PC95 见 §1.2）。
- 表 A：POST `https://tools.tdk-electronics.tdk.com/mdt/index.php/pl_temp`，
  `pv_temp[cbMaterial]=135, pv_temp[rgParam]=0 (Pl/V [kW/m3]), pv_temp[cbFirst]=100 (kHz), pv_temp[cbSecond]=100 (mT)`；
  返回标题 `Steinmetz coefficients for material N87, f = 100 kHz and B = 100 mT`，9 行（T = 40…120 °C），
  列 `T [°C] | P_vsin [kW/m³] | α [-] | β [-]`。存入 9 条。
- 表 B：POST `https://tools.tdk-electronics.tdk.com/mdt/index.php/pl_freq`，
  `pv_freq[cbMaterial]=135, pv_freq[rgParam]=0, pv_freq[cbFirst]=100 (mT), pv_freq[cbSecond]=100 (°C)`；
  返回标题 `Steinmetz coefficients for material N87, B = 100 mT and T = 100 °C`，6 行（f = 25, 50, 100, 200, 300,
  500 kHz）。f = 100 kHz 行与表 A 的 T = 100 °C 行相同（50.7 / 1.8392 / 2.7726），只保存一次（表 A 的记录），
  表 B 另存 5 条。
- **TDK MDT 只打印 `P_vsin`、`α`、`β`，不打印 `k`**。因此 `k_value_as_reported = null`，
  `k_value_derived_source_units = P_vsin / (f_b^α · B_m^β)`（单位 `kW/m³/(kHz^α·mT^β)`）由工具自身公式直接推导，
  记录在扩展字段；每条的 POST 响应 HTML 的 SHA-256/字节数保存在 `mdt_response_sha256` / `mdt_response_size_bytes`。
- 这些是**特定参考工作点 (f_b, B_m, T) 下的局部系数**，TDK 未给局部指数发布有效范围：`f_min_hz`、`f_max_hz`、
  `b_max_t` 为 `null`，参考点写入 `reference_f_hz`、`reference_b_t`、`reference_pv_kw_per_m3`、`temp_c`。

## 2. JSONL 字段

每行一个 JSON 对象（UTF-8，`allow_nan=False`，严格 JSON，不允许 NaN/Infinity）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `record_id` | string | 唯一记录 ID（扩展字段） |
| `material` / `manufacturer` | string | 材料牌号 / 厂商 |
| `k_value_as_reported` | number \| null | 来源原单位的 k；Ferroxcube 为印刷的 `Cm`；TDK PC95 为印刷的 `k`；N87 MDT 不打印 k，为 `null` |
| `f_unit_as_reported` / `b_unit_as_reported` / `p_unit_as_reported` | string | 原单位：`Hz/T/mW/cm^3`（Ferroxcube）或 `kHz/mT/kW/m^3`（TDK） |
| `alpha`, `beta` | number | `P = k·f^α·B^β` 的指数（无量纲） |
| `k_value_SI_per_m3_Hz_T` | number | `P_v[W/m³] = k_SI·f_hz^α·B_T^β` 的 SI 系数（换算见 §3） |
| `f_min_hz`, `f_max_hz` | number \| null | 适用频率下/上界（Hz）。Ferroxcube 为工作簿印刷边界原值（上界为开区间，见 §1.1）；PC95 为 100000/300000；N87 局部系数为 `null` |
| `b_max_t` | number \| null | 适用磁密上限（T）。仅 PC95 = 0.2 与 3F4 = 0.05（工作簿备注）有来源依据，其余 `null`（未声明） |
| `temp_c` | number | 该行 k/α/β 对应的温度（°C）。Ferroxcube 行取 100 °C（工作簿默认 P4=100）；PC95 为印刷温度列；N87 为表温度行 |
| `waveform` | string | 固定 `"sinusoidal"`（三个来源均为正弦激励） |
| `source_url`, `source_title`, `source_page_or_table`, `retrieved_at` | string | 出处 URL、文档标题/版本、表/页/行、检索日期（`YYYY-MM-DD`） |
| `verification_status` | string | `PRIMARY_DATASHEET_READ` / `PRIMARY_MANUFACTURER_FILE_READ` / `PRIMARY_MANUFACTURER_TOOL_READ`（允许集合另含 `SECONDARY_VERIFIED`，v013 未使用） |
| `notes` | string | 换算推导、对照检查、厂商限制与注意事项 |
| 扩展字段 | 混合 | 用途/版权说明：`source_type`（`manufacturer_file` / `manufacturer_datasheet` / `manufacturer_tool`）、`usage_note`、`license_note`；静态来源：`source_sha256`、`source_size_bytes`；Ferroxcube：`vendor_material_status`、`vendor_formula`、`k_si_formula`、`temperature_factor{model,ct0,ct1,ct2,value_at_temp_c}`；PC95：`source_edition`、`manufacturer_formula`、`k_si_formula`、`calculation_range_hz`、`calculation_range_b_t`、`test_core`；N87：`reference_f_hz`、`reference_b_t`、`reference_pv_kw_per_m3`、`k_value_derived_source_units`、`k_si_formula`、`manufacturer_tool_formula`、`mdt_response_sha256`、`mdt_response_size_bytes` |

## 3. 单位换算（任何人工换算的公式与结果）

SI 约定与 `src/planarmag/analytical/core_loss.py` 一致：`P_v[W/m³] = k_SI · f_hz^α · B_pk_T^β`，其中 `B_pk` 为正弦峰值磁密（T）。

1. **通用换算**（用于 TDK PC95 印刷 k，以及 N87 的推导 k）：
   `k_SI = k · p_scale · f_scale^(−α) · b_scale^(−β)`，
   其中 `p_scale` = 每原功率密度单位的 W/m³ 数（`kW/m³`→1000，`mW/cm³`→1000），`f_scale` = 每原频率单位的 Hz 数
   （`kHz`→1000），`b_scale` = 每原磁密单位的 T 数（`mT`→1e-3）。化简后 kHz/mT/kW/m³ 约定为
   `k_SI = k · 1000^(1 + β − α)`。
   - 算例（PC95，100 °C）：`k=2.735e-8, α=1.903, β=2.664` →
     `k_SI = 2.735e-8 · 1000^(1+2.664−1.903) = 2.735e-8 · 1000^1.761 = 2.735e-8 · 1.91866e5 = 5.247559e-3`
     （JSONL：`0.005247559005733246`）。
   - 对照：`2.735e-8 · 100^1.903 · 200^2.664 = 236.0 kW/m³ = 2.360e5 W/m³`；
     SI：`5.247559e-3 · (1e5)^1.903 · (0.2)^2.664 = 2.360e5 W/m³`，一致。
2. **Ferroxcube 温度多项式约定**（JSONL 含 `temperature_factor` 的行）：
   工作簿公式 `Pv[mW/cm³] = Cm · f[Hz]^x · B[T]^y · (ct2·T² − ct1·T + ct0) / 1000`；
   因 `1 mW/cm³ = 1 kW/m³ = 1000 W/m³`，`/1000` 与单位换算相消：
   **`k_SI(T) = Cm · (ct2·T² − ct1·T + ct0)`**，`Pv[W/m³] = k_SI(T)·f[Hz]^α·B[T]^β`。
   `k_value_as_reported` 保存印刷的 `Cm`（温度多项式前因子，**不是** mW/cm³ 公式的完整前因子）；
   每行 `k_value_SI_per_m3_Hz_T` 按 `temp_c = 100 °C`（工作簿默认温度）求值，`temperature_factor` 字段保留
   `ct0/ct1/ct2` 以便对其他温度重算。
   - 算例（3C90，`Cm=3.2, ct2=0.000165, ct1=0.031, ct0=2.45`）：100 °C 因子 `= 0.000165·10000 − 0.031·100 + 2.45 = 1.0`，
     `k_SI = 3.2`。`3.2 · (1e5)^1.46 · (0.2)^2.75 = 763 804.9 W/m³`（`volumetric_loss_steinmetz` 同值）。
   - 大多数 Ferroxcube 行 `tf(100 °C) ≈ 1`（3C94、3C96、3F3 等有 ppm 级偏差；3F36 为 0.9938/1.0023/1.0085），
     故 `k_SI(100 °C)` 与 `Cm` 接近但不总相等。
3. **N87 MDT 推导**：`k_src = P_vsin / (f_b[kHz]^α · B_m[mT]^β)`（`kW/m³/(kHz^α·mT^β)`），再按 1. 换算：
   `k_SI = k_src · 1000^(1+β−α)`。特例 100 kHz / 100 mT / 100 °C：
   `k_src = 50.7 / (100^1.8392 · 100^2.7726) = 3.029758e-8`，`k_SI = 3.029758e-8 · 1000^1.9334 = 1.912529e-2`。
   一致性：`0.01912529 · (1e5)^1.8392 · (0.1)^2.7726 = 50 700 W/m³ = 50.7 kW/m³ = P_vsin`。

## 4. 不可直接使用的边界（重要）

- **仅限正弦、无直流偏磁、典型值/参考拟合**。所有来源均为正弦激励；不含直流偏磁、非正弦波形/谐波、气隙边缘场、
  温度耦合、老化/应力历史。`core_loss.py` 的 iGSE 未用实测非正弦数据校准。
- **Ferroxcube 系数是“典型 toroid + 未计涡流”的拟合**，不是保证上限；工作簿明确 >1000 mW/cm³ 不可靠、3F4 上限 50 mT。
  3C90 官方系数与 2008 版 3C90 材料规格书不一致：100 kHz/200 mT/100 °C 公式给 **764 kW/m³** 而规格书典型值 **≈450**
  （100 kHz/100 mT/100 °C 公式 **114** vs 规格 `≤80`）；3C95 公式 354/305 kW/m³（100 kHz/200 mT，25/100 °C）对照规格书
  `≈350/≈290`；3F3 公式 85.5 kW/m³（100 kHz/100 mT/100 °C，规格 `≤80`）与 150.6 kW/m³（400 kHz/50 mT/100 °C，
  规格 `≤150`）。使用前须按目标工况复核，**不得把 3C90 系数当作已验证设计数据**。
- **Ferroxcube 温度多项式未见工作簿声明的适用温度范围**（`Plots` 表只列 20–120 °C）；`temp_c` 只是本次求值点。
  3F3 在工作簿中为 `Obsolete`；3F36 第 33 行（800 kHz–1.2 MHz）`α=2.61053 > β=2.49772`，可代入经典 Steinmetz，
  但**不能**转换为 iGSE 的 `k_i`（模块要求 `β ≥ α`，会抛 `ValueError`）；3C94 第 16 行（400 kHz）与 3F4 第 30 行
  （3 MHz）是工作簿的单点延伸段（`fmax = fmin + 1`），不要当宽频段外推。
- **PC95 常数是参考拟合**：在 100 kHz/200 mT 处复算得 25 °C 359.7（表 350，+2.8%）、60 °C 277.1（表 300，−7.6%）、
  100 °C 236.0（表 280，−15.7%）、120 °C 277.8（表 330，−15.8%）、80/140 °C 240.6/330.5（表无对应值）kW/m³；
  仅可在印刷计算范围 100–300 kHz、50–200 mT、25–140 °C 内以“参考估计”使用，超出范围外推未经验证。
- **N87 MDT 系数是局部工作点系数**，不是带频段/磁密范围的整体拟合；`α`、`β` 只在参考点 (f_b, B_m, T) 附近有意义，
  例如 pl_freq 表中 `α` 恒为 1.8392 而 `β` 随 f 从 3.0699 变到 2.2193。不同参考点的行不可混用于大范围外推。
  100 kHz/200 mT/100 °C 处 MDT 给 392.92 kW/m³，N87 数据表（2025-06，p.2）典型值 375（+4.8%）；属正常的典型值差异。
- **单位陷阱**：不要将 `k_value_as_reported` 直接代入 `core_loss.py`（`Cm`/PC95 `k` 都不是 SI 约定；N87 没有印刷 k）。
  只能使用 `k_value_SI_per_m3_Hz_T`（Ferroxcube 需按目标温度用 `temperature_factor` 重算，不能固定用 100 °C 值）。
- 数据集不含：Magnetics P/R 的 Steinmetz 系数（厂商目录无此系数，见研究文档）、Ferroxcube 3C95F/3F46（分温度且
  无多项式）、PSMA/OpenMagnetics MAS 的第三方拟合（provenance 标为 derived/refit，Magnetics P 甚至被其标为 disproven）。
- 任何用于变压器总损耗、热模型或硬件设计的结论均需额外实测/审查；本数据集不授权放行。

## 5. 复现与校验

```powershell
python scripts/collect_core_loss_parameters.py --retrieved-at 2026-12-28
python -m unittest tests.test_core_loss_dataset -v
```

- 脚本需要开发期依赖 `requests`、`xlrd`（读 .xls）、`PyMuPDF`（读 PDF 文本）；读取数据集与运行测试不需要它们。
- 重新运行时，在线来源若已改版/改数，脚本会因表头、版本号或已知对照值不匹配而报错退出，不会静默写入新值。
- `tests/test_core_loss_dataset.py` 只读校验：严格 JSON、必填字段与类型、无 NaN/Infinity、来源与状态字段、
  `k_SI` 与单位换算一致（含手算样例）、每行可被 `core_loss.py` 的经典 Steinmetz 求值、iGSE 转换仅在 `β ≥ α` 时成立；
  若数据集为空则显式 skip 并声明 `UNVERIFIED`，绝不补造条目。
- 仓库级数据集校验 `python scripts/validate_datasets.py --root datasets/core_loss`（其他任务的脚本，2026-12-28 运行）：
  `VERIFIED`，41 条记录，0 failure / 0 warning。
- 研究文档与未纳入原因见 `docs/research/core_loss_materials_v013.md`。
