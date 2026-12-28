# OpenAlex 平面变压器 / 平面磁件文献元数据采集（v013）

- **采集时间**：2026-12-28T03:42:14+00:00（UTC，`openalex_planar_summary_v013.json` 的 `generated_at`）
- **数据源**：OpenAlex Works API（`https://api.openalex.org/works`），只采集元数据与开放获取链接；**未下载、未保存任何全文 PDF**。
- **产物**：
  - `datasets/literature/openalex_planar_records_v013.jsonl`（65,168 字节，108 条唯一记录）
  - `datasets/literature/openalex_planar_summary_v013.json`（6,345 字节）
  - 两者合计 71,513 字节（< 1 MB 上限 `1,000,000` 字节）
- **脚本与测试**：`scripts/collect_openalex_planar_data.py`、`tests/test_openalex_planar_collect.py`（12 个离线单测，mock 返回、临时目录输出，全部通过）
- **复现命令**：

```powershell
python scripts/collect_openalex_planar_data.py --rows 8 --timeout 25 --attempts 3 --pause 0.3
python -m unittest discover -s tests -p "test_openalex_planar_collect.py" -v
```

## 1. 采集口径

- 每条记录只保存 14 个字段：`query, openalex_id, doi, title, year, venue, authors, cited_by_count, is_oa, oa_url, landing_page_url, type, source_api, retrieved_at`；缺失元数据记为 `null`；`authors` 最多保留前 6 位作者；`doi` 去掉 `https://doi.org/` 前缀并转小写；`source_api` 固定为 `OpenAlex`。
- OpenAlex 请求参数：`search=<query>`、`per-page=8`、`sort=relevance_score:desc`、`select=id,doi,display_name,publication_year,primary_location,best_oa_location,authorships,cited_by_count,type,open_access`。
- 重试：复用仓库 `planarmag.knowledge.openalex` 的 `OPENALEX_BASE` 与 `_get_with_retries`（超时/连接错误/HTTP 429/5xx 最多尝试 3 次，两次重试间退避 1 s、2 s；其他 4xx 立即返回）。现有高层 `search_openalex()` 的 `_work_summary` 不返回 `open_access`/`oa_url`/`landing_page_url`，因此本脚本对同一 `/works` 端点显式投影字段，未修改 `openalex.py`。
- 失败隔离：每个 query 独立 `try/except`，单条 query 失败只写入 `queries[].error` 与 `errors[]`，不中断其余 query；本次运行 14/14 成功、`errors` 为空。
- 去重：按规范化 DOI 去重；无 DOI 时回退到 `openalex_id`，再回退到 `title+year`。记录保留**首次发现 query**，后续发现该记录的 query 保存在 `summary.duplicates_merged[].also_seen_in_queries`。
- 尺寸保护：写入前检查 JSONL+summary 合计字节数必须严格小于 `1,000,000`；超限则抛 `RuntimeError` 且不写文件（本次未触发）。

## 2. 查询列表与逐 query 结果

14 个查询全部 `OK`，每个 query 请求 8 条，共返回 112 条原始结果，去重后 108 条。

| # | query | status | returned | new_unique | duplicates | error |
|---|---|---|---:|---:|---:|---|
| 1 | `planar transformer winding loss` | OK | 8 | 8 | 0 | — |
| 2 | `planar transformer AC resistance measurement` | OK | 8 | 8 | 0 | — |
| 3 | `PCB via current crowding` | OK | 8 | 8 | 0 | — |
| 4 | `matrix planar transformer LLC` | OK | 8 | 8 | 0 | — |
| 5 | `planar transformer thermal measurement` | OK | 8 | 7 | 1 | — |
| 6 | `Dowell proximity effect foil` | OK | 8 | 8 | 0 | — |
| 7 | `planar transformer leakage inductance` | OK | 8 | 8 | 0 | — |
| 8 | `core loss Steinmetz ferrite` | OK | 8 | 8 | 0 | — |
| 9 | `planar magnetics optimization surrogate` | OK | 8 | 8 | 0 | — |
| 10 | `planar transformer termination` | OK | 8 | 6 | 2 | — |
| 11 | `planar transformer via current sharing` | OK | 8 | 8 | 0 | — |
| 12 | `PCB planar inductor copper loss measurement` | OK | 8 | 8 | 0 | — |
| 13 | `planar transformer review` | OK | 8 | 8 | 0 | — |
| 14 | `planar magnetic component thermal analysis` | OK | 8 | 7 | 1 | — |

### 合并的重复记录（4 条）

| dedupe_key | 标题 | kept_query | also_seen_in_queries |
|---|---|---|---|
| `doi:10.1109/tpel.2016.2602360` | LLC Converters With Planar Transformers: Issues and Mitigation | `planar transformer AC resistance measurement` | `planar transformer thermal measurement` |
| `doi:10.1109/jestpe.2016.2586964` | Design and Optimization of a 380V-12V High-Frequency, High-Current LLC Converter with GaN Devices and Planar Matrix Transformers | `matrix planar transformer LLC` | `planar transformer termination` |
| `doi:10.1109/icept50128.2020.9202430` | Research on a High-Efficiency Half-Turn Matrix Planar Transformer Structure for LLC Resonant Converter | `matrix planar transformer LLC` | `planar transformer termination` |
| `openalex:https://openalex.org/W2419235362` | Modelling of a Planar Magnetic Component for PCB-Integration | `PCB planar inductor copper loss measurement` | `planar magnetic component thermal analysis` |

## 3. 汇总统计（由 summary JSON 实测）

| 指标 | 数值 |
|---|---:|
| 计划 query 数 / 成功 / 失败 | 14 / 14 / 0 |
| 原始返回条数（含重复） | 112 |
| 唯一记录数 `total_unique_records` | 108 |
| 带 DOI 记录 `records_with_doi` | 99（91.7%） |
| 缺 DOI 记录 `records_missing_doi` | 9（8.3%） |
| 带 OpenAlex OA URL `records_with_oa_url` | 37（34.3%） |
| `is_oa=true` 记录 `records_with_is_oa_true` | 37（与带 `oa_url` 数一致；`is_oa` 无 `null`，false 71 条） |
| 带 landing page `records_with_landing_page_url` | 108（100%） |
| 缺标题 / 缺年份 / 缺引用次数 / 缺 venue | 0 / 0 / 0 / 0 |
| 缺作者 `authors=null` | 3（均为 Publons peer-review 噪音记录） |
| 作者截断为 6 人 | 16 |
| 被多个 query 发现的唯一记录 | 4 |
| 输出 JSONL 字节数 | 65,168 |
| 输出 summary 字节数 | 6,345 |
| 合计字节数（< 1,000,000） | 71,513 |

- 年份范围：1994–2026（最多为 2024 年 17 条，其次 2026 年 8 条、2017 年 7 条、2016 年 7 条）。
- 文献类型 `type`：`conference-paper` 50、`article` 45、`dissertation` 4、`peer-review` 3、`preprint` 2、`study-registration` 1、`review` 1、`book-chapter` 1、`report` 1。
- 项目内既有文献中，本轮 top-8 结果实际命中 2 条：`10.1109/tpel.2015.2411618`（Chen 2016，`planar transformer via current sharing`）与 `10.1049/iet-pel.2017.0086`（Taylor 2017，`PCB planar inductor copper loss measurement`）。

## 4. 最相关 20 条（仅基于实际返回的元数据）

筛选口径：从 108 条唯一记录中按标题/venue/主题与 PM-DOS 关注面的相关性人工挑选 20 条，覆盖绕组损耗/AC 电阻/箔片与趋肤邻近效应、平面矩阵 LLC 与端接/均流、热建模/热测量、漏感、铁氧体磁芯损耗（Steinmetz/iGSE）、PCB 平面电感铜损测量。**未读取摘要或全文**，相关性仅基于标题与 venue；引用次数与 OA 链接均为 OpenAlex 当次返回快照，未二次核验。非 OA 记录没有 OA 链接（标注 `—（is_oa=false）`），仅有 DOI/landing page。

| # | 年份 | 标题 | DOI | 引用次数 | 发现 query | OA 链接 |
|---|---:|---|---|---:|---|---|
| 1 | 2016 | LLC Converters With Planar Transformers: Issues and Mitigation | `10.1109/tpel.2016.2602360` | 238 | `planar transformer AC resistance measurement` | —（`is_oa=false`） |
| 2 | 2022 | AC Resistance and Leakage Inductance Estimation for Planar Transformers With Parallel-Connected Windings | `10.1109/tpel.2022.3203515` | 22 | `planar transformer AC resistance measurement` | [OpenAlex OA](https://hal.science/hal-03835216v1/document) |
| 3 | 2014 | High-Frequency Power Transformers With Foil Windings: Maximum Interleaving and Optimal Design | `10.1109/tpel.2014.2368832` | 86 | `Dowell proximity effect foil` | [OpenAlex OA](https://academica-e.unavarra.es/bitstreams/15fef148-0e47-4911-b11b-056a9dc5e915/download) |
| 4 | 2026 | Copper Loss Calculation Method Considering Circulating Currents in Parallel Foil Windings of Transformers | `10.1541/ieejjia.20250734` | 0 | `Dowell proximity effect foil` | [OpenAlex OA](https://www.jstage.jst.go.jp/article/ieejjia/advpub/0/advpub_20250734/_pdf) |
| 5 | 2010 | Foil Winding Resistance and Power Loss in Individual Layers of Inductors | `10.2478/v10177-010-0031-2` | 41 | `Dowell proximity effect foil` | [OpenAlex OA](https://journals.pan.pl/Content/86445/PDF/31-paper.pdf) |
| 6 | 2017 | High-Efficiency High-Power-Density LLC Converter With an Integrated Planar Matrix Transformer for High-Output Current Applications | `10.1109/tie.2017.2674599` | 549 | `matrix planar transformer LLC` | —（`is_oa=false`） |
| 7 | 2016 | Design and Optimization of a 380V-12V High-Frequency, High-Current LLC Converter with GaN Devices and Planar Matrix Transformers | `10.1109/jestpe.2016.2586964` | 231 | `matrix planar transformer LLC` | —（`is_oa=false`） |
| 8 | 2022 | Optimal Design of a Matrix Planar Transformer in an LLC Resonant Converter for Data Center Applications | `10.1109/jestpe.2022.3215623` | 59 | `matrix planar transformer LLC` | —（`is_oa=false`） |
| 9 | 2015 | A Systematic Approach to Modeling Impedances and Current Distribution in Planar Magnetics | `10.1109/tpel.2015.2411618` | 131 | `planar transformer via current sharing` | —（`is_oa=false`） |
| 10 | 2020 | Modelling and optimisation of planar matrix transformer for high frequency regulated LLC converter | `10.1049/iet-pel.2019.0397` | 12 | `matrix planar transformer LLC` | [OpenAlex OA](https://ietresearch.onlinelibrary.wiley.com/doi/pdfdirect/10.1049/iet-pel.2019.0397) |
| 11 | 2022 | Investigation and Solutions for High Termination Losses in Planar Matrix Transformers with Full-Bridge Rectifiers | `10.1109/apec43599.2022.9773665` | 7 | `planar transformer termination` | —（`is_oa=false`） |
| 12 | 2019 | Design Considerations for Planar Magnetic Terminations | `10.1109/compel.2019.8769642` | 22 | `planar transformer termination` | —（`is_oa=false`） |
| 13 | 2010 | Current Sharing Between Parallel Turns of a Planar Transformer: Prediction and Improvement Using a Circuit Simulation Software | `10.1109/tia.2010.2046294` | 52 | `planar transformer via current sharing` | [OpenAlex OA](https://hal.science/hal-00289169/document) |
| 14 | 2018 | Three-Dimensional Frequency-Dependent Thermal Model for Planar Transformers in LLC Resonant Converters | `10.1109/tpel.2018.2859839` | 76 | `planar magnetic component thermal analysis` | —（`is_oa=false`） |
| 15 | 2026 | Measurements of Planar Transformers Compact Thermal Model Parameters | `10.1109/tim.2026.3746818` | 0 | `planar transformer thermal measurement` | —（`is_oa=false`） |
| 16 | 2014 | Leakage Inductance Calculation for Planar Transformers With a Magnetic Shunt | `10.1109/tia.2014.2322140` | 135 | `planar transformer leakage inductance` | [OpenAlex OA](http://hdl.handle.net/10379/14528) |
| 17 | 2018 | Improved Analysis and Modeling of Leakage Inductance for Planar Transformers | `10.1109/jestpe.2018.2871968` | 50 | `planar transformer leakage inductance` | —（`is_oa=false`） |
| 18 | 2002 | Accurate prediction of ferrite core loss with nonsinusoidal waveforms using only Steinmetz parameters | `10.1109/cipe.2002.1196712` | 1438 | `core loss Steinmetz ferrite` | —（`is_oa=false`） |
| 19 | 2011 | Core Losses Under the DC Bias Condition Based on Steinmetz Parameters | `10.1109/tpel.2011.2160971` | 492 | `core loss Steinmetz ferrite` | —（`is_oa=false`） |
| 20 | 2017 | Numerical modelling of PCB planar inductors: impact of 3D modelling on high‐frequency copper loss evaluation | `10.1049/iet-pel.2017.0086` | 30 | `PCB planar inductor copper loss measurement` | [OpenAlex OA](https://hal.science/hal-01886541v1/document) |

> 注：第 4 条（2026，IEEJ JIA）与第 15 条（2026，IEEE TIM）引用次数为 0，反映 OpenAlex 当次快照；第 4 条为在线优先/advpub 记录，卷期页码未核对。

## 5. 后续文献数据采集候选

### 5.1 项目内已知但本轮查询未返回的 DOI（建议直接按 DOI 核对）

以下 DOI 来自仓库现有 `scripts/run_literature_learning.py` / `docs` 文献工作流（不是本轮 OpenAlex 搜索结果）；本轮 14 个关键词查询的 top-8 中**未出现**，因此不计入 v013 数据集，也不能据此判断 OpenAlex 是否存在该记录：

| 主题 | DOI | 说明 |
|---|---|---|
| Dowell 1966 经典箔片绕组模型 | `10.1049/piee.1966.0236` | 本轮 `Dowell proximity effect foil` 未返回原文，需直接 DOI 查询/核对 |
| 准分布气隙平面电感 AC 电阻（Hu & Sullivan 2001） | `10.1109/63.931082` | 可用于气隙边缘场/AC 电阻主题 |
| PCB 过孔与焊盘热建模（Shen 等） | `10.1109/TPEL.2019.2915029` | 本轮 `PCB via current crowding` 噪声大且未命中该文 |
| 多层平面绕组连接/损耗矩阵方法（Xie 等 2026） | `10.3390/electronics15102032` | 项目内已有复现记录，可补 OA/元数据核对 |
| 混合 Dowell-ANN 漏感优化（Wu 等 2024） | `10.1541/ieejjia.23009691` | 本轮 `Dowell proximity effect foil` 未返回 |
| 平面化与集成综述（Liu 等 2026） | `10.1109/OJIES.2026.3679790` | 本轮 `planar transformer review` 命中 ML/物理噪音，未返回该综述 |

### 5.2 本轮新发现的后续采集/精读候选（全部来自实际返回记录）

- **平面矩阵 LLC 与端接损耗**：`10.1109/tie.2017.2674599`（549 次）、`10.1109/jestpe.2016.2586964`（231 次）、`10.1109/jestpe.2022.3215623`（59 次）、`10.1109/apec43599.2022.9773665`（2022，端接损耗）、`10.1109/compel.2019.8769642`（2019，平面磁件端接）、`10.1049/iet-pel.2019.0397`（OA）。
- **绕组损耗/AC 电阻/箔片**：`10.1109/tpel.2016.2602360`（238 次）、`10.1109/tpel.2022.3203515`（OA，并联绕组 AC 电阻与漏感估计）、`10.1109/tpel.2014.2368832`（OA，箔片最大交错）、`10.1541/ieejjia.20250734`（OA，并联箔片环流铜损）、`10.2478/v10177-010-0031-2`（OA，逐层箔片损耗）、`10.1109/tmag.2016.2601066`（OA，考虑集肤/邻近效应的半解析有限元）、`10.5281/zenodo.25153994`（2026 预印本，非均匀箔层厚度/交错谱 Dowell–Ferreira 最优性；需先核验来源与质量）。
- **均流/阻抗建模**：`10.1109/tpel.2015.2411618`（项目已知）、`10.1109/tia.2010.2046294`（OA，并联匝均流电路仿真）、`10.1109/tpel.2026.3681520`（2026，并联绕组均流解析建模）、`10.1109/tmag.2003.816147`（2003，PCB 并联绕组模型与设计）。
- **热建模/热测量**：`10.1109/tpel.2018.2859839`（76 次，三维频变热模型）、`10.1109/tim.2026.3746818`（2026，紧凑热模型参数测量）、`10.1016/j.microrel.2010.07.129`（2010，热建模）、以及无 DOI 的 `Thermal loss measurements of high frequency planar transformers`（2009，EPE，见 5.4）。
- **漏感**：`10.1109/tia.2014.2322140`（OA，磁分流器漏感计算）、`10.1109/jestpe.2018.2871968`（改进漏感建模）、`10.1109/peds.2009.5385844`（OA，不同绕组布置漏感对比）、`10.1109/apec.2001.912515`（“平面变压器低漏感：事实还是神话？”）。
- **磁芯损耗**：`10.1109/cipe.2002.1196712`（iGSE，1438 次）、`10.1109/tpel.2011.2160971`（直流偏置 Steinmetz，492 次）、`10.1109/ojpel.2024.3515798`（OA，机械应力修正 Steinmetz）、`10.24295/cpsstpea.2019.00008`（OA，多气隙电感 MnZn 铁氧体磁芯损耗）。
- **PCB 平面电感铜损测量**：`10.1049/iet-pel.2017.0086`（OA，项目已知）、`10.1109/tpel.2020.3000438`（OA，GaN 高频 PCB 电感设计方法）、`10.1109/cpe.2019.8862361`（OA，平面电感 AC 电阻仿真与测量）。

以上仅用于决定“先补元数据/再读全文”的优先级；在没有精读与复现前，不得把标题中的结论升级为工程规则。

### 5.3 查询式改进候选

- **`PCB via current crowding` 精度低**：返回结果主要是 PCB 电镀（共形/声流电镀）、焊点电迁移、PCB 电感、Rogowski 线圈等；仅 `10.3390/act14090424`（2025，PCB 电机定子多过孔降损，非变压器）与 `10.17605/osf.io/tkug4`（2026，双层 PCB 绕组最优厚度，OSF study-registration）与 PCB 导体/过孔主题沾边。建议后续使用更聚焦组合：如 `"thermal via array PCB"`、`"via current sharing planar transformer"`、`"plated through hole via AC resistance"`、`"PCB via thermal resistance"`，并考虑 OpenAlex 短语/标题过滤（如 `title.search`）。
- **`planar transformer review` 精度低**：命中了 3 条 Publons 同行评审记录（ML Transformer / 平面 N=4 SYM 理论，`10.1088/2632-2153/ad743e/v1/review1` 等 3 条）以及若干非综述条目；建议改为 `"planar magnetic components review"`、`"planar transformer overview"`、`"PCB winding planar magnetics review"`，或直接按 DOI 补采综述。
- **`planar magnetics optimization surrogate` 精度低**：返回多为涡流检测/晶体取向/天线代理模型等无关条目，与平面磁件优化弱相关；建议改为 `"surrogate model magnetic component design"`、`"machine learning power transformer design optimization"`、`"Bayesian optimization inductor design"`。
- **`Dowell proximity effect foil` 未返回 Dowell 1966 原文**：该 query top-8 均为箔片/邻近效应相关论文（top 20 中的第 3、4、5 条，以及 `10.1109/tmag.2016.2601066`、`10.1108/03321641211267128`、`10.1088/1742-6596/2032/1/012001`、`10.5281/zenodo.25153994` 等），建议追加直接 DOI 查询或 `"Dowell eddy currents transformer windings"`。
- **`planar transformer thermal measurement` 以热模型为主**：对“热测量”本身仅部分命中（如 `10.1109/tim.2026.3746818` 参数测量）；如需热测量/热电偶/红外实验数据，建议追加 `"planar transformer temperature measurement experiment"`、`"planar magnetic component thermal resistance measurement"`。

### 5.4 缺失元数据与未验证 / 失败情况

- **失败情况**：本轮 14/14 query 成功，`errors=[]`，无网络超时、HTTP 错误或畸形响应；`skipped_malformed` 均为 0。脚本的失败处理路径（超时/异常/非列表返回/全失败）仅由离线 mock 单测覆盖，未在本轮真实网络中出现。
- **缺 DOI 的 9 条记录**（未编造 DOI，原样保留 `doi=null` 与 landing page）：

| 年份 | 标题 | venue | type | landing_page_url | openalex_id |
|---|---|---|---|---|---|
| 2005 | Design of Planar Pulse Transformer for High Voltage | Information and Electronic Engineering | article | https://oversea.cnki.net/kcms/detail/detail.aspx?dbcode=CJFD&filename=XXYD200504011 | https://openalex.org/W2394264371 |
| 1998 | Modelling and control of variability in PCB copper electroplating | Loughborough University Research Repository (Loughborough University) | dissertation | https://repository.lboro.ac.uk/articles/thesis/Modelling_and_control_of_variability_in_PCB_copper_electroplating/9515246 | https://openalex.org/W2292369746 |
| 2009 | Thermal loss measurements of high frequency planar transformers | European Conference on Power Electronics and Applications | conference-paper | https://ieeexplore.ieee.org/abstract/document/5278930 | https://openalex.org/W1489929816 |
| 2012 | Winding Resistance and Winding Power Loss of High-Frequency Power Inductors | CORE Scholar (Wright State University) | dissertation | https://corescholar.libraries.wright.edu/etd_all/1095 | https://openalex.org/W2263636705 |
| 2005 | CONSIDERATION FOR CURRENT SHARING AMONG PARALLEL WINDINGS IN PLANAR TRANSFORMERS | Proceedings of the CSEE | article | https://oversea.cnki.net/kcms/detail/detail.aspx?dbcode=CJFD&filename=ZGDC200514027 | https://openalex.org/W2366896056 |
| 2016 | Modelling of a Planar Magnetic Component for PCB-Integration | KTH Publication Database DiVA (KTH Royal Institute of Technology) | dissertation | http://urn.kb.se/resolve?urn=urn:nbn:se:kth:diva-187722 | https://openalex.org/W2419235362 |
| 2006 | Planar Transformer Applied to Switching Mode Power Supply | Telecom Power Technologies | article | https://oversea.cnki.net/kcms/detail/detail.aspx?dbcode=CJFD&filename=TXDY200605018 | https://openalex.org/W2390510625 |
| 2004 | A Review of Planar Magnetic Technology | Jiangsu Machine Building & Automation | review | https://oversea.cnki.net/kcms/detail/detail.aspx?dbcode=CJFD&filename=ZZHD200404000 | https://openalex.org/W2375919265 |
| 2003 | Modeling and Design of Planar Integrated Magnetic Components | VTechWorks (Virginia Tech) | dissertation | http://scholar.lib.vt.edu/theses/available/etd-08072003-141703/ | https://openalex.org/W2154888448 |

- **缺作者的 3 条记录**：均为 Publons 同行评审噪音（`10.1088/2632-2153/ad743e/v1/review2`、`.../v1/review1`、`.../v2/review1`，venue 为 `Publons reviews and discussion`，type 为 `peer-review`），`authors=null` 属原始元数据缺失。
- **未验证项**：
  - DOI、标题、venue、年份、作者、引用次数均来自 OpenAlex 单源，未与 Crossref/出版社页面逐条比对；
  - OA URL 与 landing page 仅记录 OpenAlex 返回值，**未解析/未访问/未下载**，链接有效性与许可状态未核验；
  - 相关性排序/筛选基于标题与 venue 元数据，未读摘要与全文，可能存在错误归类；
  - 引用次数为 OpenAlex 2026-12-28 快照，会随时间变化；
  - 数据集是发现/索引层，不构成任何工程规则、材料参数或设计结论；任何后续数值引用都需单独精读并核对证据等级。
