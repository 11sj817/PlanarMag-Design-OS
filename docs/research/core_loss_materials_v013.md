# 软磁铁氧体 Steinmetz 参数核验报告（v013，2026-12-28）

本报告记录为 `analytical/core_loss.py` 后续接入而收集、核验公开 Steinmetz 参数的过程、结果与边界。
配套产物：

- 数据集：`datasets/core_loss/steinmetz_parameters_v013.jsonl`（41 条记录）
- 数据说明：`datasets/core_loss/README.md`
- 可复现采集脚本：`scripts/collect_core_loss_parameters.py`
- 只读校验测试：`tests/test_core_loss_dataset.py`

**总原则**：只保存实际从可核验来源读到的参数与单位；不从截图或二手博客猜值；不把合成参数或第三方拟合冒充厂商参数。
所有原始 PDF/XLS 只下载到临时目录，读取页/表并记录 SHA-256 与字节数后删除，仓库不保存大文件。

---

## 0. 结论摘要

| 来源（均为 2026-12-28 实际读取） | 材料 | 记录数 | `verification_status` | 状态 |
|---|---|---|---|---|
| Ferroxcube 官方 Steinmetz 系数工作簿 `FXCStainmetzCoefficients.xls` | 3C90、3C94、3C95、3C96、3C98、3F3、3F4、3F36 | 21 | `PRIMARY_MANUFACTURER_FILE_READ` | 已进入 JSONL |
| TDK Corporation《Mn-Zn Ferrite – Material characteristics》edition 20261123，p.6/22 | PC95（25/60/80/100/120/140 °C） | 6 | `PRIMARY_DATASHEET_READ` | 已进入 JSONL |
| TDK Ferrite Magnetic Design Tool（官方在线工具）`pl_temp` / `pl_freq` 的 N87 表 | N87（温度扫描 9 + 频率扫描 5） | 14 | `PRIMARY_MANUFACTURER_TOOL_READ` | 已进入 JSONL |
| **合计** | **10 种材料** | **41** | — | — |

- **可实际核验并进入结构化集合的**：41 条参数记录，覆盖目标材料 Ferroxcube 3C90 / 3C95 / 3F3、TDK N87、TDK PC95，
  以及同属主流平面变压器功率铁氧体的 Ferroxcube 3C94 / 3C96 / 3C98 / 3F4 / 3F36。
- **可直接用于 L0 经典 Steinmetz 计算的**：全部 41 条，在其各自适用域内用 `k_value_SI_per_m3_Hz_T`；
  但 Ferroxcube 3C90 系数与现行材料规格书明显不符（复算 764 vs 规格 ≈450 kW/m³，见 §3），**不建议在未复核前用于设计结论**。
- **可转换为 iGSE 系数 `k_i` 的**：40/41 条（`β ≥ α`）；`ferroxcube_3f36_row33`（800 kHz–1.2 MHz 段，`α=2.61053 > β=2.49772`）
  只能用于经典 Steinmetz，`core_loss.py` 的 `steinmetz_k_to_igse_ki` 会按要求抛 `ValueError`。
  注意：iGSE 仍是未用非正弦实测校准的经验模型，数值可算 ≠ 已验证可用于 L1 磁芯损耗。
- **没有进入结构化集合的**：
  - **Magnetics P / R 材料**：官方 2021 Ferrite Cores Catalog 与官网 Core Loss Calculation 页面均无铁氧体 Steinmetz 系数，
    只有 Pv 离散典型值表与曲线；未自行拟合，只记入本报告 §5。
  - **Ferroxcube 3C95F / 3F46 等固定温度行**、3F45 / 3F35 / 4F1 / 3C30 / 3C34 / 3C81 / 3C93：不在 v013 目标范围或状态为
    Obsolete/Prototype/无完整温度多项式，未纳入（§5）。
  - **PSMA/OpenMagnetics MAS 的第三方拟合**（Apache-2.0，`data/core_materials.ndjson`）：确有 N87/PC95/3C90/3C95/3F3/P/R 的
    Steinmetz 拟合，但其 provenance 标为 derived/refit（Magnetics P 更被其自身标为 `disproven`），
    **未**当作厂商报告参数收录（§5）。

---

## 1. 实际读取的来源与证据

| # | 来源 / 文档 | URL | 版本、页/表 | SHA-256 / 大小 | 读取到的内容 | 进入 JSONL |
|---|---|---|---|---|---|---|
| S1 | Ferroxcube《Steinmetz coefficients》工作簿 | <https://www.ferroxcube.com/upload/media/design/FXCStainmetzCoefficients.xls>（由官方 Design Tool 页 <https://www.ferroxcube.com/en-global/design_tool/index> 链接） | 文档属性 created 2012-04-27 / modified 2019-12-19；工作表 `Loss Coefficients`、`Plots` | `315f9a8a9bffb70f14a829ba7b631ae7687b3570e5515178cd689296b902c619`，537 088 B | 每材料/频段的 `Cm, x, y, Ct2, Ct1, Ct0` 与 `Freq min/max`、`Status`、公式、备注文本框 | 是（21 条） |
| S2 | Ferroxcube 3C90 / 3C95 / 3F3 Material specification | <https://www.ferroxcube.com/upload/media/product/file/MDS/3c90.pdf>、`.../3c95.pdf`、`.../3f3.pdf` | 3C90 2008-09-01；3C95 2015-10-02；3F3 2008-09-01；各 4 页，p.2 规格表 | 3C90 `803f0da1bbc44a82a52f323ce7c0fcf631431d823334f0396ab68715e87fd9d6` 47 015 B；3C95 `21dd5bfbd5408100978696f862086e243bf79b981b44a2f4ba3f0f67dae8b227` 52 356 B；3F3 `2dd2931be058931f70d387fd117eaa8c3c5688773953c5202d28736d5b1f19fe` 47 892 B | 仅离散规格值/曲线（如 3C90 100 kHz/200 mT/100 °C ≈450 kW/m³）；用于 S1 的对照，不进入 JSONL | 否（仅对照） |
| S3 | TDK Corporation《Mn-Zn Ferrite – Material characteristics》 | <https://product.tdk.com/system/files/dam/doc/product/ferrite/ferrite/ferrite-core/catalog/ferrite_material_characteristics_en.pdf> | 封面 November 2026；页脚 `20261123 / ferrite_material_characteristics_en`；22 页；p.6/22 “PC95 series … Steinmetz constant”；p.4/22 概览表 | `ab3313f962da16de9dc3d94735582781385abc8b399c4638ee76133c3cb254d4`，474 135 B | PC95 在 6 个温度下的印刷 `k, α, β`、公式 `Pcv = k·Freq.^α·B^β`、单位与计算范围 | 是（6 条） |
| S4 | TDK Ferrite Magnetic Design Tool（在线） | <https://tools.tdk-electronics.tdk.com/mdt/index.php/help_main>；`.../pl_temp`、`.../pl_freq`、`.../pl_flux_density`；公式图 `/mdt/images/steinmetz.png` | 在线工具当前版本（页脚 © 2026 TDK Electronics AG），读取日 2026-12-28 | 动态页面；POST 响应哈希见每条记录（`pl_temp` 表 `f5a042e9…9286`，21 459 B；`pl_freq` 表 `f5692b7b…90cf`，18 974 B） | N87 表：`T / P_vsin / α / β`（f=100 kHz、B=100 mT）9 行；`f / P_vsin / α / β`（B=100 mT、T=100 °C）6 行 | 是（14 条） |
| S5 | TDK《Ferrites and accessories – SIFERRIT material N87》 | <https://www.tdk-electronics.tdk.com/download/528882/d6940b239127a8bab71b22168746021b/pdf-n87.pdf>（原链接 `…/990c299b…/pdf-n87.pdf` 重定向至此） | Date: June 2025，12 页，p.2 规格表、p.5 曲线 | `e7a16a2b14000076855b54cb62538214de2ad09606f987ac403598129bb60fbc`，437 177 B | 仅 4 个典型损耗点（25 kHz/200 mT/100 °C 57；100 kHz/200 mT/100 °C 375；300 kHz/100 mT/100 °C 390；500 kHz/50 mT/100 °C 215 kW/m³）与 3 张曲线图；**无 Steinmetz 系数** | 否（仅对照 S4） |
| S6 | TDK《Mn-Zn Ferrite Material characteristics》旧版 | 2022-05-10 英文版（Internet Archive 镜像 <https://web.archive.org/web/20251205025306id_/https://product.tdk.com/system/files/dam/doc/product/ferrite/ferrite/ferrite-core/catalog/ferrite_mn-zn_material_characteristics_en.pdf>）；2025-02-05 英文/日文版（Wayback 20250612 / 20250705 镜像） | 2022-05-10（24 页）；2025-02-05（15 页） | 2022 英文 `5369c9389f17139b66231626817d6c0d968ed0d1693782ce6a61f197b2aa2c41` 521 083 B；2025 英文 `201efb51431a55315b87f31a5f5f19a9204bac7285420b43f8017954761562c1` 362 289 B；2025 日文 `222f575103e1e52f2b69a3b93abf15efee8116f6ed98f8db41d0dc563a71303d` 407 178 B | **无 Steinmetz 常数**，仅材料表与曲线；PC95 的 Pcv 表值在 2022 版（25 °C 350 / 60 °C 空 / 100 °C 290 / 120 °C 350）与 2026 版（350/300/280/330）不同 → 说明该类参数**版本敏感**，必须锁定版次 | 否（仅说明） |
| S7 | Magnetics《2021 Ferrite Cores Catalog》 | <https://www.mag-inc.com/Media/Magnetics/File-Library/Product%20Literature/Ferrite%20Literature/Magnetics-2021-Ferrite-Catalog.pdf> | 76 页；p.6（印刷 p.3）材料表；R/P 材料页（PDF p.8/9）曲线 | `112bc3031a872e333f1b9b8d3865b1bc18856d51c5a457bdc5b64ec16edf49a1`，6 189 233 B | 全文检索无 “Steinmetz”；只有 `Power Loss (PL) Sine Wave … (typical)` 离散点表与 `CORE LOSS vs. FLUX DENSITY`、`CORE LOSS vs. TEMPERATURE` 曲线 | 否（§5） |
| S8 | Magnetics 官网《Core Loss Calculation》 | <https://www.mag-inc.com/design/design-guides/core-loss-calculation> | 网页（2026-12-28 访问） | — | 讲的是粉末磁芯的 `a, b, c` 曲线拟合与单位 (mW/cm³, T, kHz)；不提供铁氧体 P/R 的 Steinmetz 系数 | 否 |
| S9 | PSMA / OpenMagnetics《MAS》材料数据（第三方） | <https://raw.githubusercontent.com/Power-Supply-Manufacturers-Association/MAS/main/data/core_materials.ndjson>（仓库 Apache-2.0，原 OpenMagnetics/MAS） | main 分支 2026-12-28 读取，1 226 种材料 | `bab8c546243c764bf52d7629d18811e5cb12c058631c853dcbc3be3d404c6968`，12 366 572 B | 含 N87、PC95、3C90、3C95、3F3、Magnetics P/R 的 `volumetricLosses → method: steinmetz` 及 `provenance` | 否（§5） |

说明：

- S3 直连时普通 `requests` UA 返回 HTTP 403，改用完整浏览器请求头后 200；S4 为官方在线工具 POST 表单（参数见 §2.3 与 JSONL 的
  `source_page_or_table`）。S6 的旧版 PDF 只通过 Internet Archive 镜像读取。
- S1 的公式与备注文本框用 `xlrd` 读单元格 + LibreOffice 转 xlsx 后核对 XML（公式 `O7`、drawing 文本框）；备注原文见
  `datasets/core_loss/README.md` §1.1。
- S4 的 MDT 帮助页原文：“You can see ‘Steinmetz coefficients’ for power materials on the bottom of the page.”
  公式图给出 `P_C = K_F * V_e * p_vsin * (f/f_b)^α * (B/B_m)^β`；帮助文本明确 `f` 单位 kHz、`B` 单位 mT、`p_vsin` 单位 kW/m³。
- S4 在线工具材料下拉列表只有 12 个 TDK Electronics（EPCOS 线）功率材料：N27、N41、N49、N51、N72、N87、N88、N92、N95、
  N96、N97、PC200；**PC95 不在其中**，PC95 的系数来自 S3（TDK Corporation 2026-11-23 材料特性 PDF）。
- 除 JSONL 内的记录外，S4 还查询了若干表用于交叉核对（不进入 JSONL）：`pl_flux_density`（f=100 kHz、T=100 °C：B=25/50/100/200 mT
  对应 `P_vsin/α/β` = 1.21/2.2965/2.7726、7.82/1.9638/2.7726、50.7/1.8392/2.7726、392.92/1.5184/2.7726）；
  `pl_temp`（f=100 kHz、B=200 mT：T=100 °C 为 392.92/1.5184/2.7726）；`pl_freq`（B=200 mT、T=100 °C：25/50/100/200/300 kHz
  → 60.36/141.18/392.92/1200/2650 kW/m³）。这些值只用于 §3 对照与确认表结构。

---

## 2. 实际核验到的参数（41 条）

完整精度见 JSONL；下表为便于阅读的摘要（`k_SI` 单位 `W/m³/(Hz^α·T^β)`，`temp_c` 单位 °C）。

### 2.1 Ferroxcube（S1，`Loss Coefficients` 工作表，21 条）

约定：`k_value_as_reported = Cm`（印刷列 E），`f` 单位 Hz、`B` 单位 T、Pv 单位 mW/cm³（表头 P6 `Pv (mw/cc)`）；
工作簿公式 `Pv[mW/cm³] = Cm·f[Hz]^x·B[T]^y·(ct2·T² − ct1·T + ct0)/1000`；换算后 `k_SI(T) = Cm·(ct2·T² − ct1·T + ct0)`。
下表 `f 范围` 为工作簿印刷边界（判定规则 `min ≤ f < max`，原样存入 `f_min_hz/f_max_hz`）；`k_SI(100 °C)` 为 `temp_c=100` 的值。

| 记录（行） | 材料 | f 范围 (Hz) | α | β | `Cm` | 100 °C 因子 | `k_SI(100 °C)` | 工作簿 Status | `b_max_t` |
|---|---|---|---|---|---|---|---|---|---|
| `ferroxcube_3c90_row7` | 3C90 | 20 000–200 001 | 1.46 | 2.75 | 3.2 | 1.0 | 3.2 | Standard | null |
| `ferroxcube_3c94_row14` | 3C94 | 20 000–150 000 | 1.419999968 | 2.884999936 | 3.530102481 | 1.000003547 | 3.53011500227 | Standard | null |
| `ferroxcube_3c94_row15` | 3C94 | 150 000–400 000 | 2.124999953 | 2.70499994 | 0.000588 | 1.0 | 0.000588 | Standard | null |
| `ferroxcube_3c94_row16` | 3C94 | 400 000–400 001（单点段） | 2.6 | 2.75 | 2.1e-06 | 1.0 | 2.1e-06 | Standard | null |
| `ferroxcube_3c95_row17` | 3C95 | 20 000–150 000 | 1.045 | 2.44 | 92.1664345263209 | 1.0 | 92.1664345263 | Design in | null |
| `ferroxcube_3c95_row18` | 3C95 | 150 000–300 000 | 1.955 | 3.07 | 0.00747061809845703 | 1.0 | 0.00747061809846 | Design in | null |
| `ferroxcube_3c95_row19` | 3C95 | 300 000–400 001 | 2.055 | 2.535 | 0.000786960124969482 | 1.0 | 0.000786960124969 | Design in | null |
| `ferroxcube_3c96_row20` | 3C96 | 20 000–100 000 | 1.33999997 | 2.66499994 | 5.120544636 | 1.000000522 | 5.12054730892 | Design in | null |
| `ferroxcube_3c96_row21` | 3C96 | 100 000–200 000 | 1.719999962 | 2.804999937 | 0.082700122 | 0.999997647 | 0.0826999274066 | Design in | null |
| `ferroxcube_3c96_row22` | 3C96 | 200 000–400 001 | 2.21999995 | 2.464999945 | 9.17e-05 | 0.99999936 | 9.1699941312e-05 | Design in | null |
| `ferroxcube_3c98_row26` | 3C98 | 25 000–100 001 | 1.4 | 2.85 | 2.5 | 1.0 | 2.5 | Design in | null |
| `ferroxcube_3c98_row27` | 3C98 | 100 000–300 001 | 1.85 | 2.6 | 0.00927411518726985 | 1.0 | 0.00927411518727 | Design in | null |
| `ferroxcube_3c98_row28` | 3C98 | 300 000–600 000 | 2.1 | 2.3 | 0.000195042558460605 | 1.0 | 0.000195042558461 | Design in | null |
| `ferroxcube_3f4_row29` | 3F4 | 500 000–3 000 000 | 0.032 | 3.18547495615291 | 1932000000.0 | 1.0 | 1.932e+09 | Standard | 0.05 |
| `ferroxcube_3f4_row30` | 3F4 | 3 000 000–3 000 001（单点段） | 0.032 | 3.18547495615291 | 1680000000.0 | 1.0 | 1.68e+09 | Standard | 0.05 |
| `ferroxcube_3f36_row31` | 3F36 | 100 000–499 999 | 1.43902 | 3.26718 | 6.83 | 0.993825465 | 6.78782792595 | Design in | null |
| `ferroxcube_3f36_row32` | 3F36 | 500 000–799 999 | 2.19515 | 2.71986 | 0.000112499 | 1.00230855 | 0.000112758709566 | Design in | null |
| `ferroxcube_3f36_row33` | 3F36 | 800 000–1 200 000 | 2.61053 | 2.49772 | 2.23928e-07 | 1.008516573 | 2.25835099159e-07 | Design in | null |
| `ferroxcube_3f3_row45` | 3F3 | 20 000–100 000 | 2.009999955 | 3.004999933 | 0.020005432 | 1.000003367 | 0.0200054993583 | **Obsolete** | null |
| `ferroxcube_3f3_row46` | 3F3 | 100 000–300 000 | 1.509999966 | 2.399999946 | 0.605541056 | 1.000003077 | 0.60554291925 | **Obsolete** | null |
| `ferroxcube_3f3_row47` | 3F3 | 300 000–500 001 | 1.509999966 | 2.399999946 | 0.693612776 | 1.000000472 | 0.693613103385 | **Obsolete** | null |

备注：

- 工作簿对 3C94 第 16 行（400 kHz 单点）、3F4 第 30 行（3 MHz 单点）是延伸段；`f_max_hz = f_min_hz + 1` 仅用于表示“包含该频点”，
  不是有意义的频段宽度。
- 3C95/3C96/3C98/3F36 的 `Status` 为 `Design in`，3F3 为 `Obsolete`；这些是工作簿标注，供选材时留意。
- `b_max_t` 仅 3F4 填 0.05（工作簿备注明确“3F46、3F45、3F4 coefficients are reliable up to 50 mT or up to 1000mW/cm3”），
  其余材料工作簿未给具体上限（只给 >1000 mW/cm³ 不可靠），故为 `null`。
- 3F36 第 33 行 `β < α`（2.49772 < 2.61053），不能做 iGSE 转换；记录 `notes` 已注明。

### 2.2 TDK PC95（S3，p.6/22，6 条）

印刷公式 `Pcv[kW/m³] = k · Freq.[kHz]^α · B[mT]^β`；计算范围 100–300 kHz、50–200 mT；测试磁芯 T20X5X10；
温度列 25 / 60 / 80 / 100 / 120 / 140 °C。`k_SI = k · 1000^(1+β−α)`。

| 记录 | T (°C) | `k`（印刷） | α | β | `k_SI` | 100 kHz/200 mT 复算 (kW/m³) | 同文档 p.4/22 概览表 (kW/m³) | 偏差 |
|---|---|---|---|---|---|---|---|---|
| `tdk_pc95_25c` | 25 | 1.032E-06 | 1.587 | 2.333 | 0.178517048 | 359.7 | 350 | +2.8% |
| `tdk_pc95_60c` | 60 | 2.003E-07 | 1.746 | 2.455 | 0.026833724 | 277.1 | 300 | −7.6% |
| `tdk_pc95_80c` | 80 | 6.871E-08 | 1.836 | 2.552 | 0.00966095254 | 240.6 | 无该温度值 | — |
| `tdk_pc95_100c` | 100 | 2.735E-08 | 1.903 | 2.664 | 0.00524755901 | 236.0 | 280 | −15.7% |
| `tdk_pc95_120c` | 120 | 2.843E-08 | 1.907 | 2.684 | 0.00609223798 | 277.8 | 330 | −15.8% |
| `tdk_pc95_140c` | 140 | 4.174E-08 | 1.897 | 2.653 | 0.007736641 | 330.5 | 无该温度值 | — |

每条记录的 `f_min_hz=100000`、`f_max_hz=300000`、`b_max_t=0.2`、`temp_c` 为表列温度；`notes` 记录上面复算对照。
**PC95 的印刷常数是其自身的参考拟合，在 100 kHz/200 mT 处并不精确复现同文档概览表（尤其 100/120 °C 低约 16%）。**

### 2.3 TDK N87（S4 在线 MDT，14 条）

MDT 表列：`T [°C] | P_vsin [kW/m³] | α [-] | β [-]`（pl_temp）或 `f [kHz] | P_vsin | α | β`（pl_freq）。
TDK MDT **不打印 k**：JSONL 中 `k_value_as_reported = null`，`k_value_derived_source_units = P_vsin/(f_b^α·B_m^β)`，
`k_SI = k_src·1000^(1+β−α)`，参考点存 `reference_f_hz/reference_b_t/temp_c/reference_pv_kw_per_m3`；
`f_min_hz/f_max_hz/b_max_t` 为 `null`（局部系数无公布范围）。

**表 A：`pl_temp`，材料 N87，f = 100 kHz，B = 100 mT（查询 `cbFirst=100 kHz, cbSecond=100 mT`）**

| 记录 | T (°C) | P_vsin (kW/m³) | α | β | `k_SI` |
|---|---|---|---|---|---|
| `tdk_n87_mdt_ftemp_f100k_b100m_t40c` | 40 | 108.96 | 1.4768 | 2.5003 | 1.42418725 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t50c` | 50 | 94.29 | 1.5571 | 2.5481 | 0.545840349 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t60c` | 60 | 79.83 | 1.614 | 2.5757 | 0.255779733 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t70c` | 70 | 69.67 | 1.6672 | 2.6387 | 0.139876839 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t80c` | 80 | 61.15 | 1.7176 | 2.6778 | 0.0751962982 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t90c` | 90 | 50.7 | 1.7865 | 2.7113 | 0.0304654754 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t100c` | 100 | 50.7 | 1.8392 | 2.7726 | 0.0191252869 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t110c` | 110 | 51.05 | 1.858 | 2.8002 | 0.0165270654 |
| `tdk_n87_mdt_ftemp_f100k_b100m_t120c` | 120 | 56.52 | 1.849 | 2.8354 | 0.0220090934 |

**表 B：`pl_freq`，材料 N87，B = 100 mT，T = 100 °C（查询 `cbFirst=100 mT, cbSecond=100 °C`）**

| 记录 | f (kHz) | P_vsin (kW/m³) | α | β | `k_SI` |
|---|---|---|---|---|---|
| `tdk_n87_mdt_ffreq_b100m_t100c_f25k` | 25 | 6.32 | 1.8392 | 3.0699 | 0.060523748 |
| `tdk_n87_mdt_ffreq_b100m_t100c_f50k` | 50 | 17.48 | 1.8392 | 2.9104 | 0.0324037891 |
| （f100k = 表 A T=100 °C 行，不重复保存） | 100 | 50.7 | 1.8392 | 2.7726 | 0.0191252869 |
| `tdk_n87_mdt_ffreq_b100m_t100c_f200k` | 200 | 175 | 1.8392 | 2.5334 | 0.0106361311 |
| `tdk_n87_mdt_ffreq_b100m_t100c_f300k` | 300 | 374.77 | 1.8392 | 2.4544 | 0.00900831174 |
| `tdk_n87_mdt_ffreq_b100m_t100c_f500k` | 500 | 1097.14 | 1.8392 | 2.2193 | 0.0059981375 |

表 B 中 α 恒为 1.8392，β 随参考频率从 3.0699 变到 2.2193，说明这是每个参考工作点处的局部指数，不是跨频段常数。

---

## 3. 单位换算、对照检查与一致性

### 3.1 换算公式

- SI 约定（`analytical/core_loss.py`）：`P_v[W/m³] = k_SI · f_hz^α · B_pk_T^β`，`B_pk` 为正弦峰值（T）。
- 通用：`k_SI = k · p_scale · f_scale^(−α) · b_scale^(−β)`；
  `kW/m³ → 1000 W/m³`、`mW/cm³ → 1000 W/m³`、`kHz → 1000 Hz`、`mT → 1e-3 T`。
  对 kHz/mT/kW/m³ 约定化简为 `k_SI = k · 1000^(1+β−α)`。
- Ferroxcube：`k_SI(T) = Cm · (ct2·T² − ct1·T + ct0)`（工作簿的 `/1000` 与 mW/cm³→W/m³ 的 ×1000 相消）。
- N87 MDT：`k_src = P_vsin/(f_b[kHz]^α·B_m[mT]^β)`，`k_SI = k_src · 1000^(1+β−α)`。

手算样例（同时写在 `tests/test_core_loss_dataset.py`）：

| 样例 | 计算 | 结果 |
|---|---|---|
| 通用换算 (a) | `k=1, α=2, β=3, kHz/mT/kW/m³`：`1·1000·1000^-2·(1e-3)^-3 = 1000·1e-6·1e9` | `1.0e6`；物理核对：100 kHz/0.1 T 下 `1·100²·100³ kW/m³ = 1e13 W/m³ = 1e6·(1e5)²·0.1³` ✓ |
| 通用换算 (b) | `k=2, α=1.5, β=2.5, Hz/T/mW/cm³`：`2·1000` | `2000` |
| 通用换算 (c) | `k=3, α=1.4, β=2.8, kHz/mT/kW/m³`：`3·1000^(1−1.4+2.8) = 3·1000^2.4` | `3·1.5848931924611125e7 = 4.754679577383337e7` |
| PC95 100 °C | `2.735e-8·1000^(1+2.664−1.903) = 2.735e-8·1000^1.761` | `5.247559005733238e-3`（JSONL `0.005247559005733246`） |
| 3C90 100 °C 因子 | `0.000165·10000 − 0.031·100 + 2.45 = 1.65 − 3.10 + 2.45` | `1.0` → `k_SI = 3.2` |
| 3C90 100 kHz/200 mT/100 °C | `3.2·(1e5)^1.46·(0.2)^2.75` | `763 804.946 W/m³`（`volumetric_loss_steinmetz` 同值） |

### 3.2 与同厂商数据表/概览表的对照（用于限制说明，不修改源数据）

| 材料/来源 | 工况 | 系数公式/工具复算 | 厂商数据表/概览表 | 偏差 | 判断 |
|---|---|---|---|---|---|
| 3C90（S1 对 S2） | 100 kHz, 200 mT, 100 °C | 764 kW/m³ | ≈450 kW/m³（S2 p.2） | ×1.70 | **明显偏高，谨慎使用** |
| 3C90（S1 对 S2） | 100 kHz, 100 mT, 100 °C | 114 kW/m³ | ≤80 kW/m³（S2 p.2） | 高于上限 | 同上 |
| 3C90（S1 对 S2） | 25 kHz, 200 mT, 100 °C | 100.9 kW/m³ | ≤80 kW/m³（S2 p.2） | 高于上限 | 同上 |
| 3C95（S1 对 S2） | 100 kHz, 200 mT, 25 °C | 354 kW/m³ | ≈350 kW/m³（S2 p.2） | +1.3% | 与数据表一致 |
| 3C95（S1 对 S2） | 100 kHz, 200 mT, 100 °C | 305 kW/m³ | ≈290 kW/m³（S2 p.2） | +5.1% | 可接受的典型值差异 |
| 3F3（S1 对 S2） | 100 kHz, 100 mT, 100 °C | 85.5 kW/m³ | ≤80 kW/m³（S2 p.2） | 略高于上限 | 与典型值同量级 |
| 3F3（S1 对 S2） | 400 kHz, 50 mT, 100 °C | 150.6 kW/m³ | ≤150 kW/m³（S2 p.2） | +0.4% | 与数据表一致 |
| PC95（S3 常数对 S3 p.4） | 100 kHz, 200 mT, 25 °C | 359.7 kW/m³ | 350 kW/m³ | +2.8% | 参考拟合 |
| PC95（S3 常数对 S3 p.4） | 100 kHz, 200 mT, 60 °C | 277.1 kW/m³ | 300 kW/m³ | −7.6% | 参考拟合 |
| PC95（S3 常数对 S3 p.4） | 100 kHz, 200 mT, 100 °C | 236.0 kW/m³ | 280 kW/m³ | −15.7% | 偏差较大，仅参考 |
| PC95（S3 常数对 S3 p.4） | 100 kHz, 200 mT, 120 °C | 277.8 kW/m³ | 330 kW/m³ | −15.8% | 偏差较大，仅参考 |
| N87（S4 对 S5） | 25 kHz, 200 mT, 100 °C | 60.36 kW/m³（MDT `pl_freq` 表 B=200 mT/T=100 °C 的 f=25 kHz 行） | 57 kW/m³（S5 p.2） | +5.9% | 典型值一致 |
| N87（S4 对 S5） | 100 kHz, 200 mT, 100 °C | 392.92 kW/m³ | 375 kW/m³ | +4.8% | 典型值一致 |
| N87（S4 对 S5） | 300 kHz, 100 mT, 100 °C | 374.77 kW/m³ | 390 kW/m³ | −3.9% | 典型值一致 |
| N87（S4 对 S5） | 500 kHz, 50 mT, 100 °C | 1097.14·0.5^2.2193 = 235.6 kW/m³ | 215 kW/m³ | +9.6% | 典型值一致（N87 数据表 500 kHz/50 mT 栏） |

（S2 未给 3C90 在 25 °C、100 kHz/200 mT 等点的典型值，故未列；3C90 的对照说明该行虽然来自官方工作簿，
但只应视为“来源报告值”，不能直接当已验证设计参数。）

### 3.3 软件侧校验（本轮实际运行）

- `python -m unittest tests.test_core_loss_dataset -v`：**8 tests OK**（严格 JSON/无 NaN、字段类型、来源与状态、单位换算一致、
  手算样例、41 条均可被 `volumetric_loss_steinmetz` 求值、β≥α 的 40 条可做 iGSE 且 720 点正弦 iGSE 与经典 Steinmetz 相对差
  < 1e-3（实测最大约 5e-5）、3F36 第 33 行按预期触发 `ValueError`、目标材料覆盖）。
- 空数据集行为另行验证：临时指向 0 行文件时整套测试以明确消息 skip（“v013 dataset has 0 entries … remain UNVERIFIED”），
  不补造条目；含 `NaN` 的行被严格 JSON 解析拒绝。
- 测试只读数据集，不联网、不写文件。
- 仓库级数据集校验（`scripts/validate_datasets.py --root datasets/core_loss`，输出写到临时目录后删除）：
  `VERIFIED`，1 个文件、41 条记录，0 failure / 0 warning（每条记录含 `source_type`、`usage_note`、`license_note`）。
- 重跑采集脚本到临时文件与仓库内 JSONL 比较：逐字节一致（SHA-256 `42c40c8e…5553`）。

---

## 4. 哪些参数可用于 L0 / L1 计算（注明来源与条件）

### 4.1 L0 经典 Steinmetz（`volumetric_loss_steinmetz` / `core_loss_w`）

全部 41 条在其适用域内可用，输入为 `k_value_SI_per_m3_Hz_T`、`alpha`、`beta`、`f_hz`、`b_pk_t`：

- **Ferroxcube 3C95 / 3C94 / 3C96 / 3C98 / 3F3 / 3F4 / 3F36**（S1，21 条中的 20 条，除 3C90）：按 `f_min_hz ≤ f < f_max_hz`
  选频段；**温度不是常数**，必须用记录中的 `temperature_factor` 重算
  `k_SI(T) = Cm·(ct2·T² − ct1·T + ct0)`，不能把 `temp_c=100 °C` 的 `k_SI` 用于其他温度。3F3 在工作簿标 `Obsolete`；
  3F36 第 33 行只可经典 Steinmetz；3F4 仅 ≤50 mT / ≤1000 mW/cm³（`b_max_t=0.05`）；单点延伸段（3C94 row16、3F4 row30）不得外推。
  与数据表对照：3C95、3F3 与规格书一致（§3.2）；3C94/3C96/3C98/3F36/3F4 本轮未取得独立规格书对照，仅“来源报告值”。
- **Ferroxcube 3C90**（S1 row7）：数值可代入，但与 2008 版 3C90 规格书明显不一致（764 vs ≈450 kW/m³，§3.2）。
  **在未做独立复核前不应作为设计计算依据**；可仅用于说明“官方工作簿系数也会与现行数据表冲突”。
- **TDK PC95**（S3，6 条）：适用域 100–300 kHz、50–200 mT、温度取 6 个表列值（中间温度需插值，未验证）；仅作参考估计
  （常数复算比同文档概览表低至 −15.8%）；测试磁芯 T20X5X10。
- **TDK N87**（S4，14 条）：只能在对应参考工作点附近作局部使用（如 100 kHz/100 mT/100 °C、25–500 kHz/100 mT/100 °C、
  100 kHz/100 mT/40–120 °C）；无公布有效范围，不应把某一行外推到整频段/磁密范围。

### 4.2 L0 iGSE（`igse_core_loss_w` / `steinmetz_k_to_igse_ki`）

- 40/41 条满足 `β ≥ α`，可调用 `steinmetz_k_to_igse_ki(k_SI, α, β)` 得到 `k_i`；测试确认在纯正弦 720 点采样下 iGSE 与
  经典 Steinmetz 相对差 < 1e-3。`ferroxcube_3f36_row33`（`β < α`）不可转换。
- iGSE 的 `ΔB^(β−α)` 量纲一致性以及经验波形修正均**未**用任何实测非正弦（梯形/矩形/LLC 谐振）数据验证；
  三个来源的系数本身也只由正弦数据拟合。因此：**L1 级“非正弦磁芯损耗已验证”不成立**，iGSE 仅可作为 L0 数值工具
  配合这些系数做敏感性尝试，不能对外宣称精度或用于热/效率保证。

### 4.3 明确不成立的说法

- 不能把上述任何参数称为“厂商保证上限”或“硬件放行数据”；S1 明确是典型非应力 toroid、未计涡流；S3 明确“reference values only”。
- 不能把 Ferroxcube 工作簿的 toroid（T25/15/10）数据、TDK PC95 的 T20X5X10 数据不加修正地当作具体平面磁芯（平面 E/ER 等）
  的损耗——工作簿备注说明标准形状会因棱角、截面不均匀和研磨应力略差，MDT 帮助给出形状因子 `K_F`，TDK 材料特性 PDF
  也注明损耗依赖形状与尺寸。本数据集不含 `K_F`/形状修正系数。

---

## 5. 只有曲线/离散点或未纳入的材料与原因

1. **Magnetics P / R 材料（未获取 Steinmetz 系数）**
   - 2021 Ferrite Cores Catalog（S7）全文无 “Steinmetz”；p.6（印刷 p.3）只有 `Power Loss (PL) Sine Wave … (typical)` 的
     mW/cm³ 离散表和材料参数，R/P 材料页只有 `CORE LOSS vs. FLUX DENSITY` 与 `CORE LOSS vs. TEMPERATURE` 曲线。
   - 官网《Core Loss Calculation》（S8）是针对粉末磁芯的 `a, b, c` 曲线拟合说明与工具，不提供铁氧体 P/R 系数。
   - 因此没有可“按原值记录”的 k/α/β；我们也没有从图上自行取点拟合（那将是人工推导数据而非厂商报告值）。
     若后续需要，应：向 Magnetics 索取系数/数据，或以公开曲线做有记录的数字化 + 拟合，并标注为派生数据与不确定度。
2. **Ferroxcube 工作簿中未纳入的行**
   - `3C95F /25°C、/60°C、/100°C`（3 个频段）、`3F46 /25°C、/100°C`、`3F45 /25°C、/100°C`、`3F4 /30°C、/100°C`：
     工作簿备注说明这类材料不符合 Pv(T) 抛物线，按特定温度单独给系数（`Ct2/Ct1/Ct` 为 `-`）。它们不是“没有系数”，
     而是**按温度分列的固定温度系数**；v013 为控制范围仅纳入带完整温度多项式的目标材料行。若后续需要，可按
     “固定温度、`tf=1`”另加 schema 版本纳入。
   - `3C30、3C34、3C81、3C93、3F35、3F45`（Obsolete）、`4F1`（Prototype，3–10 MHz，超出平面变压器常用范围）未纳入。
   - 3C94 第 16 行、3F4 第 30 行是单点延伸段（已纳入但已明确标注，不应外推）。
3. **TDK MDT 中未提取的材料**：N27、N41、N49、N51、N72、N88、N92、N95、N96、N97、PC200 与 N87 同为在线工具
   可查的 TDK Electronics 功率材料，但不在 v013 目标清单内；格式与 N87 相同（`P_vsin, α, β` 局部表），后续可用同一脚本扩展。
   PC95 不在 MDT 材料列表，其系数来自 S3。
4. **TDK N87 数据表（S5）**：只有 4 个典型损耗值 + 3 张曲线图，无 Steinmetz 系数；N87 的系数来自 MDT（S4）。
5. **PSMA / OpenMagnetics MAS 第三方数据（S9）**：读取了 `data/core_materials.ndjson`（Apache-2.0）中 N87、PC95、3C90、3C95、3F3、
   Magnetics P、R 的条目与 `provenance`：
   - PC95 的 Steinmetz 范围 provenance 标为 `source: derived`（“least-squares fit to the manufacturer's loss points”，含残差说明）；
   - 3C90/3C95/3F3/N87 等条目为 MAS 的 refit/digitized 管线或数值核对结果，非厂商印刷系数；
   - Magnetics P 的 provenance 甚至标为 `verification: disproven`（模型与目录表值相差 ×1.00–×2.88），R 为 refit。
   - 结论：这些是**第三方派生拟合**，与“实际从厂商来源读到的报告参数”不同，**未纳入 v013**。如未来需要，可另建
     `SECONDARY_VERIFIED` 层：固定 commit、保留 provenance 全文与残差、注明非厂商参数。本次未复制其数值。
6. **截图/二手博客/不明来源表格**：一律未采用。搜索阶段出现的某些“N87 全频段大表”在真实 2025-06 PDF 中并不存在
   （实际只有 p.2 的 4 个典型值和 p.5 曲线），这也说明必须回到原始 PDF 核对。

---

## 6. 后续需要什么

1. **更全面的主来源参数**：TDK 2026-11-23 材料特性 PDF 同版还含 PC47/PC44/PC40/PC90/PC50 等的 Steinmetz 常数
   （p.11/14/18）；TDK MDT 还有 11 个功率材料；Ferroxcube 工作簿还有 3C95F/3F46 等固定温度行。可按同一 schema
   在后续版本（v014+）分批纳入，每批保持“版本/页/哈希”可追溯。
2. **平面磁芯专属修正**：现有系数都来自小 toroid（T25/15/10、T20X5X10）或以其为基准。平面 E/ER/EQ 磁芯的棱角、截面、
   研磨应力与叠片结构会改变损耗（Ferroxcube 备注、TDK `K_F`）。需要针对实际平面磁芯的实测或厂商形状修正因子。
3. **工况扩展数据**：直流偏磁（DC bias）、温度耦合（-40…140 °C 连续）、非正弦/谐振波形（LLC）、谐波叠加、
   以及高频（>500 kHz，3F36/3F4 的适用段）在**目标平面磁芯**上的实测；这些是把 iGSE 从“可算”提升到“可验证 L1”的必要证据。
4. **对 3C90 系数的处置**：要么找到其对应的旧版 3C90 数据表/条件说明，要么在 `core_loss.py` 接入时把
   `ferroxcube_3c90_row7` 标为复核前禁用/仅警示；同时向厂商确认工作簿是否仍维护 3C90 行。
5. **数据接入（后续任务，不在本次范围）**：`core_loss.py` 仍保持“无内置材料参数”；加载器应
   - 按 `material + manufacturer` 取记录，并强制检查适用域（`f_min_hz/f_max_hz`、`b_max_t`、`temp_c`）；
   - Ferroxcube：用 `temperature_factor` 在目标温度重算 `k_SI(T)`，处理 `f_max` 的 `<` 规则与单点段；
   - N87：按参考点匹配/就近使用，明确拒绝远离参考点的外推；
   - PC95：域 100–300 kHz、50–200 mT、25–140 °C，温度插值需先验证；
   - iGSE：仅对 `β ≥ α` 的行转 `k_i`，并提示未验证非正弦精度。
6. **第三方拟合策略**：如决定使用 PSMA/MAS 的派生拟合，需另立 `SECONDARY_VERIFIED` 层、固定仓库 commit 与许可证说明，
   并保留其残差与“disproven”等标记；不可与厂商报告值混在同一层。
7. **许可/条款**：Ferroxcube 工作簿与 TDK 材料特性 PDF 为公开可下载的厂商资料；TDK MDT 为官方在线工具（页脚标注 TDK 版权与
   Terms of usage），对外再分发前应确认其条款。本数据集只存数值与出处，不再分发原始文件。

---

## 7. 产物、复现与验证状态

| 文件 | 作用 |
|---|---|
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | 41 条参数（v013，2026-12-28）；SHA-256 `42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553`，125 341 字节；重跑采集脚本逐字节一致 |
| `datasets/core_loss/README.md` | 来源、字段、换算公式、不可直接使用的边界 |
| `scripts/collect_core_loss_parameters.py` | 可复现采集：下载到临时目录 → 记录 SHA-256/大小 → 解析 → 原子写 JSONL → 自动删除临时文件 |
| `tests/test_core_loss_dataset.py` | 只读校验（schema、单位换算、core_loss 可用性、空数据集显式 skip） |
| `docs/research/core_loss_materials_v013.md` | 本报告 |

复现命令：

```powershell
python scripts/collect_core_loss_parameters.py --retrieved-at 2026-12-28
python -m unittest tests.test_core_loss_dataset -v
```

本轮验证状态（区分观察与推断）：

- **已观察（VERIFIED for v013）**：三个在线来源在 2026-12-28 实际返回预期版次/表结构；脚本解析写入 41 条；JSONL 通过 8 项只读测试；
  手算样例与换算测试通过；与同厂商 PDF/数据表的对照复算如上表。
- **未验证/限制**：没有对任何真实平面磁芯做过损耗实测或仿真对照；未验证非正弦/iGSE 精度；未验证 3C94/3C96/3C98/3F4/3F36
  与对应材料规格书的独立一致性；未验证 N87 局部系数在其参考点之外的行为；未验证 PC95 温度插值；Magnetics P/R 无系数可入表。
- 因此本数据集与报告只证明“参数被正确读取、换算并标注了来源与限制”，不构成对任何材料模型精度的验证，更不构成硬件放行。
