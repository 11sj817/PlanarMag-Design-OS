# 公开文献检索：Maxwell 3D 涡流 / 平面变压器 AC 电阻 / 平面磁件端接损耗 / 过孔电流拥挤（v013）

- **调研日期**：2026-12-28（元数据与摘要快照为 UTC；主批 `2026-12-28T03:40:20Z`，补充批 `2026-12-28T03:44:42Z`，DOI 回查 `2026-12-28T03:47:11Z`）
- **用途**：为后续验证与文献数据采集提供公开研究基准/测量案例候选清单；不替代全文精读，不构成任何设计规则。
- **任务边界**：只通过 OpenAlex、Crossref、arXiv 公开 API 读取**元数据与公开摘要**；**未下载、未保存任何全文 PDF**；只新增本文档，未修改代码或其他文档，未执行任何 FEM/求解，未写数据 JSONL（另一代理负责 OpenAlex 数据集）。原始 API 返回 JSON 保存在仓外临时目录 `D:\Temp\19863\opencode\lit_maxwell_bench\`。
- **证据约定**：下文的“类型 / 参数 / 结论”只来自检索到的标题与摘要（OpenAlex 摘要或 Crossref 摘要）；摘要没写的记为“未给出”。凡引用数值均为**论文作者在摘要中的主张**，不是 PM-DOS 复现结果，未经本轮验证。全文均未阅读。

## 0. 结论速览

1. **检索完成度**：14 组明确查询 × 3 个公开源（OpenAlex / Crossref / arXiv）= **42 次检索请求全部 HTTP 200（成功查询 14/14 组，失败 0）**；另对 17 个 Crossref 命中 DOI 做 OpenAlex DOI 回查，17/17 成功。合计 59 次正式 GET 全部成功。返回：OpenAlex 350 行（251 个唯一作品）、Crossref 140 行（114 个唯一 DOI）、arXiv 15 行（15 个唯一 ID，**0 条与本主题相关**）。
2. **候选文献**：筛出 **25 条**最相关文献（18 条由 OpenAlex 检索直接发现，7 条由 Crossref 命中后经 OpenAlex DOI 回查补全元数据）。其中 **OA 15 条**（7 gold、8 green），**非 OA / closed 10 条**（均需机构权限）。
3. **证据类型分布（仅据摘要）**：含实测 16 条（其中多数同时含仿真/解析验证）、纯仿真或解析/建模（摘要未提实测）8 条、非同行评议预印本/技术报告记录 1 条；主表无综述，综述见 §5 扩展备选。
4. **最贴近验证需求的三类基准**：
   - **3D/Q3D FEM vs 实测**：W2979338660（Ansys Q3D + 3 个 5 kW 平面电感实测）、W2742158508（2D vs 3D FEA 铜损）、W3026964829（3D FEM + 9 个样机，至 700 kHz）、W4287889757（原位绕组损耗测量 + 3D FEA）。
   - **Dowell / 解析 vs FEM / 实测**：W2154495352（Dowell 1D vs 2D FEM + 测量验证，闭源）、W2327258885（2D/3D FEM）、W2169378674（铜损测量 + 时域 FEA，闭源）、W4378843036（Dowell 误差频率依赖）。
   - **端接 / 互连 / 并绕电流分配**：W2966777555（平面磁件端接损耗模型 + 20:1 案例 + 实验，闭源）、W4280535479（矩阵平面变压器高端接损耗 + 硬件验证，闭源）、W7160849916（互连排布阻抗矩阵模型 + 阻抗测量）、W4312997808（导体/并绕电流分布，FEA + 实测 + 代码）。
5. **过孔电流拥挤的证据缺口**：本轮查询下，直接涉及“via 电流拥挤”的只有 W4413824501（**PCB 电机定子**多过孔 3D FEA，非平面变压器）与 W3088768596（半匝矩阵平面变压器，摘要仅提及降低 termination loss 和 via loss，未提实测/未给定量数据）。**未检索到以“平面变压器过孔/端接电流拥挤”为主题、带完整实测基准的公开论文**；这是本轮查询范围的观察，不等于该研究不存在。
6. **两条关键闭源基准**：#1 W2154495352（1998，IEEE TMAG，Dowell 精度）与 #11 W2966777555（2019，IEEE COMPEL，平面磁件端接）需要机构权限；8 条优先候选中有 6 条 OA。
7. **非同行评议线索**：#24 W7203896605（Zenodo，3.3 kW 平面 LLC，Maxwell 3D/Q3D 设计记录）是作者自述技术报告，不是同行评议基准；其关联 GitHub 仓库 `Sunidhi-Satika/Planar_Transformer` 在本目录既有调研 `github_maxwell_plecs_sources.md` 中记录为**无许可证**，只能阅读、不得复制代码或当作 PM-DOS 证据。

## 1. 检索方法、查询与统计

### 1.1 接口、重试与过程事实

- **接口**：
  - OpenAlex：`GET https://api.openalex.org/works`，`search=<检索词>`，`per-page=25`，`mailto` 进入 polite pool，`select` 限定字段（含 `abstract_inverted_index`，本地按位置还原摘要）。
  - Crossref：`GET https://api.crossref.org/works`，`query.bibliographic=<检索词>`，`rows=10`，`mailto`。
  - arXiv：`GET https://export.arxiv.org/api/query`，`search_query=<检索式>`，`max_results=10`，`sortBy=relevance`。
- **客户端**：Python 3.13.13 + `requests 2.33.1`；`urllib3.Retry(total=3, connect=3, read=3, status=3, backoff_factor=1.5)`，对 429/500/502/503/504 重试，`timeout=30 s`，外层最多 3 次尝试并线性退避；统一 `User-Agent` 与 `mailto`。
- **预检失败记录**：首次无 `mailto` 的 Crossref 连通性探测返回 **HTTP 429**（响应体为空）；正式脚本加入 `mailto`/UA/重试后，全部 Crossref 查询均 HTTP 200。该预检不计入下方 42 次正式请求。
- **正式结果**：42 次检索请求 + 17 次 DOI→OpenAlex 回查请求全部 HTTP 200，**0 失败、0 超时耗尽**；arXiv 个别查询耗时 60–61 s（服务器慢，但成功）。
- **未做的事**：未访问或下载任何 `oa_url`/PDF；未读全文；未调用任何求解器；未写入项目内除本文档外的任何文件。

### 1.2 查询清单与返回统计

返回列为 `OpenAlex行数 / Crossref行数 / arXiv行数`；全部请求 HTTP 状态均为 200/200/200（不再单列）。Q1–Q8 主批检索时间 `03:40:20Z`，Q9–Q14 补充批 `03:44:42Z`（UTC，2026-12-28）。

| ID | OpenAlex 检索词 | Crossref 检索词 | arXiv 检索式 | 返回 OA/CR/arXiv | 进入主表的条目（未标 Cr 者来自 OpenAlex 命中） |
|---|---|---|---|---|---|
| Q1 | Maxwell 3D planar transformer eddy current loss | Maxwell 3D planar transformer eddy current loss | `all:"planar transformer" AND all:"eddy current"` | 25 / 10 / 0 | #4, #14, #15, #22, #24 |
| Q2 | planar transformer AC winding resistance measurement | planar transformer AC winding resistance measurement | `all:"planar transformer" AND all:"resistance"` | 25 / 10 / 0 | #5, #9, #13, #15, #22 |
| Q3 | planar transformer via termination loss | planar transformer via termination loss | `all:"planar transformer" AND all:via AND all:loss` | 25 / 10 / 1 | #11, #12, #14, #25；Cr→#20, #25 |
| Q4 | Dowell foil measurement validation | Dowell foil winding loss measurement validation | `all:Dowell AND all:foil` | 25 / 10 / 0 | #1, #17；Cr→#6, #10, #16, #19 |
| Q5 | matrix planar transformer loss measurement | matrix planar transformer loss measurement | `all:"planar transformer" AND all:"matrix"` | 25 / 10 / 0 | #8, #14, #15, #20, #22；Cr→#3 |
| Q6 | planar transformer via current crowding PCB winding | via current crowding PCB winding loss planar | `all:via AND all:"current crowding" AND all:winding` | 25 / 10 / 0 | #13, #18, #24；Cr→#7 |
| Q7 | planar magnetic component termination loss | planar magnetic component termination loss AC resistance | `all:"planar magnetic" AND all:loss` | 25 / 10 / 0 | 主表无；命中综述 W4316660914、W7171980214（§5） |
| Q8 | eddy current loss PCB via FEA measurement | eddy current loss PCB via finite element measurement | `all:"via" AND all:"eddy current" AND all:"PCB"` | 25 / 10 / 0 | #4 |
| Q9 | planar transformer termination via loss measurement | planar transformer termination via loss | `abs:"planar transformer"` | 25 / 10 / 4 | #5, #14；Cr→#20 |
| Q10 | PCB via current crowding eddy current winding loss | PCB via current crowding winding loss | `abs:"planar transformer" AND abs:"winding loss"` | 25 / 10 / 0 | #13, #18, #21 |
| Q11 | planar transformer AC resistance finite element measurement validation | planar transformer AC resistance finite element measurement | `abs:"Dowell" AND abs:"winding"` | 25 / 10 / 0 | #15, #22, #23；Cr→#2 |
| Q12 | matrix transformer loss measurement LLC high current | matrix transformer loss measurement LLC | `abs:"matrix transformer"` | 25 / 10 / 10 | 主表无（arXiv 10 条为“矩阵变换”数学/机器学习噪声） |
| Q13 | PCB winding loss 3D finite element Maxwell eddy current | PCB winding loss 3D finite element eddy current | `abs:"PCB winding" AND abs:"loss"` | 25 / 10 / 0 | #4, #13, #21, #22 |
| Q14 | calorimetric AC winding loss measurement high frequency transformer | calorimetric winding loss measurement high frequency transformer | `abs:"AC resistance" AND abs:"planar"` | 25 / 10 / 0 | #17；Cr→#10 |
| **合计** | 14 组 | 14 组 | 14 组 | **350 / 140 / 15** | 25 条主表 |

**去重与回查统计（脚本计算）**：

- OpenAlex：350 行 → **251** 个唯一 OpenAlex ID；Crossref：140 行 → **114** 个唯一 DOI；arXiv：15 行 → 15 个唯一 arXiv ID。
- Crossref 命中的 17 个 DOI 逐个做 OpenAlex DOI 回查（`/works/https://doi.org/<doi>`），17/17 HTTP 200；与 OpenAlex 检索结果重叠 4 个，合并后共 **264** 个唯一 OpenAlex 作品。
- 17 个回查 DOI 中，**7 个**进入主表且仅由 Crossref 发现（#2、#3、#6、#7、#10、#16、#19）；其余回查条目因相关性较弱未入主表，其中部分列于 §5 扩展备选。
- arXiv 汇总：15 条命中全部为无关结果（Q3 1 条光学“planar transformation media”；Q9 4 条与 Q12 10 条为图像/文本/矩阵变换或“matrix transformer”机器学习论文），**相关命中 0**。

### 1.3 筛选规则

- **纳入**：(i) 平面变压器 / 平面磁件 / PCB 绕组的 AC 电阻、高频铜损/涡流、端接/互连/并绕电流分配/过孔电流拥挤；(ii) 含 FEM（有限元）或解析/数值建模，且摘要明确给出验证方式（实测/2D/3D FEA/硬件）或为经典方法学对比；(iii) 元数据完整（有标题、年份、DOI 或 OpenAlex ID、摘要可判定类型）。
- **排除**：电力变压器油箱/结构件涡流、涡流 NDT 探头、电机本体（除直接研究 PCB 过孔电流拥挤的 #21 作为旁证保留）、纯拓扑/控制类平面变压器论文（无损耗/电阻/端接证据）、与电磁无关的“transformer”噪声（机器学习/光学）。
- **未使用**引用数或影响因子作为筛选门槛；引用数仅作为 OpenAlex 快照记录。

## 2. 主表：25 条相关文献元数据

列定义：`被引` = OpenAlex `cited_by_count`（2026-12-28 快照）；`OA` = OpenAlex `open_access.is_oa` 及 `oa_status`；`OA URL` = OpenAlex 返回的 `oa_url` 原值（本轮**未访问、未下载、未验证可达性与许可证**）；`查询` 中 `Qn` 为 OpenAlex 检索命中，`Qn(Crossref)` 为 Crossref 命中，`DOI→OpenAlex` 表示经 DOI 回查补全元数据；`获取时间` 为 UTC（该行首次被本批检索记录的批次时间）。`venue` 保留 OpenAlex 返回原文（个别为冗长或带省略号的原始字符串）。

| # | 标题 (年份) | 作者 (≤4) | 期刊/会议 venue | DOI | OpenAlex ID | 被引 | OA | OA URL | 查询 | 获取时间 (UTC) |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Ohmic losses calculation in SMPS transformers: numerical study of Dowell's approach accuracy (1998) | F. Robert; Pierre Mathys; J.-P. Schauwers | IEEE Transactions on Magnetics | [10.1109/20.706513](https://doi.org/10.1109/20.706513) | [W2154495352](https://openalex.org/W2154495352) | 80 | 否 (closed) | — | Q4 | 2026-12-28T03:40:20Z |
| 2 | Determination of winding losses of high frequency planar-type transformer using finite-element method (1996) | Chek Fok Foo | International Conference on Power Electronics and Variable Speed Drives (PEVD) | [10.1049/cp:19960961](https://doi.org/10.1049/cp:19960961) | [W2327258885](https://openalex.org/W2327258885) | 8 | 否 (closed) | — | Q11(Crossref), DOI→OpenAlex | 2026-12-28T03:47:11Z |
| 3 | A Practical Copper Loss Measurement Method for the Planar Transformer in High-Frequency Switching Converters (2007) | Yongtao Han; Wilson Eberle; Yan-Fei Liu | IEEE Transactions on Industrial Electronics | [10.1109/tie.2007.899877](https://doi.org/10.1109/tie.2007.899877) | [W2169378674](https://openalex.org/W2169378674) | 57 | 否 (closed) | — | Q5(Crossref), DOI→OpenAlex | 2026-12-28T03:47:11Z |
| 4 | Numerical modelling of PCB planar inductors: impact of 3D modelling on high-frequency copper loss evaluation (2017) | Laurent Taylor; Xavier Margueron; Yvonnick Le Menach; Philippe Le Moigne | IET Power Electronics | [10.1049/iet-pel.2017.0086](https://doi.org/10.1049/iet-pel.2017.0086) | [W2742158508](https://openalex.org/W2742158508) | 30 | 是 (green) | <https://hal.science/hal-01886541v1/document> | Q1, Q8, Q13 | 2026-12-28T03:40:20Z |
| 5 | Simulation and measurement of AC resistance for a high power planar inductor design (2019) | Christian Østergaard; Claus S. Kjeldsen; Morten Nymand; Rakesh Chandran Ramachandran | IEEE International Conference on Compatibility, Power Electronics and Power Engineering | [10.1109/cpe.2019.8862361](https://doi.org/10.1109/cpe.2019.8862361) | [W2979338660](https://openalex.org/W2979338660) | 8 | 是 (green) | <https://portal.findresearcher.sdu.dk/da/publications/51266cc3-aec1-4262-9794-6a1acdc2cc50> | Q2, Q9 | 2026-12-28T03:40:20Z |
| 6 | Foil Winding Resistance and Power Loss in Individual Layers of Inductors (2010) | Marian Kazimierz Kazimierczuk; Rafal P. Wojda | International Journal of Electronics and Telecommunications | [10.2478/v10177-010-0031-2](https://doi.org/10.2478/v10177-010-0031-2) | [W1965953041](https://openalex.org/W1965953041) | 41 | 是 (gold) | <https://journals.pan.pl/Content/86445/PDF/31-paper.pdf> | Q4(Crossref), DOI→OpenAlex | 2026-12-28T03:47:11Z |
| 7 | Model and design of PCB parallel winding for planar transformer (2003) | Wei Chen; Yipeng Yan; Yuequan Hu; Qing Lu | IEEE Transactions on Magnetics | [10.1109/tmag.2003.816147](https://doi.org/10.1109/tmag.2003.816147) | [W2063720837](https://openalex.org/W2063720837) | 150 | 否 (closed) | — | Q6(Crossref), DOI→OpenAlex | 2026-12-28T03:47:11Z |
| 8 | Current Sharing Between Parallel Turns of a Planar Transformer: Prediction and Improvement Using a Circuit Simulation Software (2010) | Xavier Margueron; Abdelhadi Besri; Yves Lembeye; J.P. Keradec | IEEE Transactions on Industry Applications | [10.1109/tia.2010.2046294](https://doi.org/10.1109/tia.2010.2046294) | [W4319654297](https://openalex.org/W4319654297) | 52 | 是 (green) | <https://hal.science/hal-00289169/document> | Q5 | 2026-12-28T03:40:20Z |
| 9 | Analysis of planar E+I and ER+I transformers for low-voltage high-current DC/DC converters with focus on winding losses and leakage inductance (2012) | Riccardo Pittini; Zhe Zhang; Ziwei Ouyang; Michael A. E. Andersen | International Power Electronics and Motion Control Conference (IPEMC) | [10.1109/ipemc.2012.6258778](https://doi.org/10.1109/ipemc.2012.6258778) | [W2001681770](https://openalex.org/W2001681770) | 19 | 是 (green) | <https://orbit.dtu.dk/en/publications/8fa620be-f46a-4394-9cbb-dce83abe2413> | Q2 | 2026-12-28T03:40:20Z |
| 10 | Calorimetric medium frequency loss measurement of the foil inductor winding (2021) | Filip Grecki; Uwe Drofenik | International Power Electronics and Motion Control Conference (EPE-PEMC) | [10.1109/pemc48073.2021.9432598](https://doi.org/10.1109/pemc48073.2021.9432598) | [W3165619131](https://openalex.org/W3165619131) | 7 | 否 (closed) | — | Q4(Crossref), Q14(Crossref), DOI→OpenAlex | 2026-12-28T03:47:11Z |
| 11 | Design Considerations for Planar Magnetic Terminations (2019) | Mike Kavian Ranjram; Pedro L. Acosta; David John Perreault | IEEE ... Workshop on Control and Modeling for Power Electronics | [10.1109/compel.2019.8769642](https://doi.org/10.1109/compel.2019.8769642) | [W2966777555](https://openalex.org/W2966777555) | 22 | 否 (closed) | — | Q3 | 2026-12-28T03:40:20Z |
| 12 | Investigation and Solutions for High Termination Losses in Planar Matrix Transformers with Full-Bridge Rectifiers (2022) | Pranav Raj Prakash; Ahmed Nabih; Qiang Li | Conference proceedings/Conference proceedings - IEEE Applied Power Electronics Conference and Exposition | [10.1109/apec43599.2022.9773665](https://doi.org/10.1109/apec43599.2022.9773665) | [W4280535479](https://openalex.org/W4280535479) | 7 | 否 (closed) | — | Q3 | 2026-12-28T03:40:20Z |
| 13 | Optimizing AC Resistance of Solid PCB Winding (2020) | Minh Huy Nguyen; Handy Fortin Blanchette | Electronics | [10.3390/electronics9050875](https://doi.org/10.3390/electronics9050875) | [W3026964829](https://openalex.org/W3026964829) | 19 | 是 (gold) | <https://www.mdpi.com/2079-9292/9/5/875/pdf?version=1590397385> | Q2, Q6, Q10, Q13 | 2026-12-28T03:40:20Z |
| 14 | Discovery of the Nearly Zero Flux Between Two Parallel Conductors in Planar Transformers (2021) | Mingxiao Li; Ziwei Ouyang; Michael A. E. Andersen | IEEE Transactions on Power Electronics | [10.1109/tpel.2021.3093171](https://doi.org/10.1109/tpel.2021.3093171) | [W3175946031](https://openalex.org/W3175946031) | 24 | 是 (green) | <https://backend.orbit.dtu.dk/ws/files/262633686/Zero_flux_TPEL1_revised1.pdf> | Q1, Q3, Q5, Q9 | 2026-12-28T03:40:20Z |
| 15 | AC Resistance and Leakage Inductance Estimation for Planar Transformers With Parallel-Connected Windings (2022) | Lucas Pniak; Loïc Quéval; Bertrand Revol; Jean Sylvio Ngoua Teu Magambo | IEEE Transactions on Power Electronics | [10.1109/tpel.2022.3203515](https://doi.org/10.1109/tpel.2022.3203515) | [W4301185568](https://openalex.org/W4301185568) | 22 | 是 (green) | <https://hal.science/hal-03835216v1/document> | Q1, Q2, Q5, Q11 | 2026-12-28T03:40:20Z |
| 16 | Frequency-Dependent Inductance and Winding Loss Model for Gapped Foil Inductors (2022) | Thomas Ewald; Jurgen Biela | IEEE Transactions on Power Electronics | [10.1109/tpel.2022.3169620](https://doi.org/10.1109/tpel.2022.3169620) | [W4225982993](https://openalex.org/W4225982993) | 23 | 是 (green) | <http://hdl.handle.net/20.500.11850/544650> | Q4(Crossref), DOI→OpenAlex | 2026-12-28T03:47:11Z |
| 17 | In-Situ Measurement and Investigation of Winding Loss in High-Frequency Cored Transformers Under Large-Signal Condition (2022) | Navid Rasekh; Jun Wang; Xibo Yuan | IEEE Open Journal of Industry Applications | [10.1109/ojia.2022.3193584](https://doi.org/10.1109/ojia.2022.3193584) | [W4287889757](https://openalex.org/W4287889757) | 21 | 是 (gold) | <https://ieeexplore.ieee.org/ielx7/8782707/8920119/09839507.pdf> | Q4, Q14 | 2026-12-28T03:40:20Z |
| 18 | Modeling Current Distribution Within Conductors and Between Parallel Conductors in High-Frequency Magnetics (2022) | Michael Solomentsev; Alex J. Hanson | IEEE Open Journal of Power Electronics | [10.1109/ojpel.2022.3212903](https://doi.org/10.1109/ojpel.2022.3212903) | [W4312997808](https://openalex.org/W4312997808) | 8 | 是 (gold) | <https://ieeexplore.ieee.org/ielx7/8782709/8932554/09913643.pdf> | Q6, Q10 | 2026-12-28T03:40:20Z |
| 19 | An Implementation of Dowell model with Neural Network to Foil Winding Transformer (2023) | Yu-Hsin Wu; Koichi Shigematsu; Yasumichi Omoto; Yoshihiro Ikushima | Conference proceedings/Conference proceedings - IEEE Applied Power Electronics Conference and Exposition | [10.1109/apec43580.2023.10131441](https://doi.org/10.1109/apec43580.2023.10131441) | [W4378843036](https://openalex.org/W4378843036) | 1 | 否 (closed) | — | Q4(Crossref), DOI→OpenAlex | 2026-12-28T03:47:11Z |
| 20 | Analysis of Connection Optimization in Planar Transformer Winding Loss (2023) | Mou He; Jingyi Xie; Lei Yang; Wei Chen | IEEE International Power Electronics and Application Symposium (PEAS) | [10.1109/peas58692.2023.10395115](https://doi.org/10.1109/peas58692.2023.10395115) | [W4391236997](https://openalex.org/W4391236997) | 4 | 否 (closed) | — | Q5, Q3(Crossref), Q9(Crossref), DOI→OpenAlex | 2026-12-28T03:40:20Z |
| 21 | A Study on Reducing Loss in PCB Motor Stator Using Multi-Via Structure (2025) | Su-Bin Jeon; Do-Hyeon Choi; Hyung-Sub Han; Yun-Ha Song | Actuators | [10.3390/act14090424](https://doi.org/10.3390/act14090424) | [W4413824501](https://openalex.org/W4413824501) | 2 | 是 (gold) | <https://www.mdpi.com/2076-0825/14/9/424/pdf?version=1756480732> | Q10, Q13 | 2026-12-28T03:44:42Z |
| 22 | Investigation and Architectural Design of Optimal Interconnections Pertaining to Losses in Planar Transformer Windings (2026) | Xie jingyi; Mou He; Subin Lin; Wei Chen | Electronics | [10.3390/electronics15102032](https://doi.org/10.3390/electronics15102032) | [W7160849916](https://openalex.org/W7160849916) | 0 | 是 (gold) | <https://www.mdpi.com/2079-9292/15/10/2032/pdf?version=1778409918> | Q1, Q2, Q5, Q11, Q13 | 2026-12-28T03:40:20Z |
| 23 | Design, FEA-Based Physical Insights, and Experimental Verification of a Planar Transformer for Two-Switch Flyback Converters (2026) | Naelton O. de Souza; Djonny Weinzierl; Maicon William Machado Carvalho; Rodrigo Heinrich | Eletrônica de Potência | [10.18618/rep.e202623](https://doi.org/10.18618/rep.e202623) | [W7166848645](https://openalex.org/W7166848645) | 0 | 是 (gold) | <https://journal.sobraep.org.br/index.php/rep/article/download/1094/985> | Q11 | 2026-12-28T03:44:42Z |
| 24 | 3.3 kW Planar LLC Transformer with Integrated Resonant Inductor for EV On-Board Chargers: Design, 3D FEA (Maxwell/Q3D), and Converter Co-Simulation (2026) | Sunidhi Satika | Zenodo (CERN European Organization for Nuclear Research) | [10.5281/zenodo.22043331](https://doi.org/10.5281/zenodo.22043331) | [W7203896605](https://openalex.org/W7203896605) | 0 | 是 (green) | <https://zenodo.org/records/24631342/files/report.pdf> | Q1, Q6 | 2026-12-28T03:40:20Z |
| 25 | Research on a High-Efficiency Half-Turn Matrix Planar Transformer Structure for LLC Resonant Converter (2020) | Saijuan Zhu; Qinsong Qian; Qi Liu; Tingying Wang | International Conference on Electronic Packaging Technology (ICEPT) | [10.1109/icept50128.2020.9202430](https://doi.org/10.1109/icept50128.2020.9202430) | [W3088768596](https://openalex.org/W3088768596) | 8 | 否 (closed) | — | Q3, Q3(Crossref) | 2026-12-28T03:40:20Z |

**主表元数据备注**：

- OA 计数：**15 是 / 10 否**；`oa_status` 分布：gold 7（#6、#13、#17、#18、#21、#22、#23），green 8（#4、#5、#8、#9、#14、#15、#16、#24），closed 10（#1、#2、#3、#7、#10、#11、#12、#19、#20、#25）。
- #5 的 OA 链接是南丹麦大学机构门户页面（可能需再点附件），#16 是 ETH 机构库 handle；二者均未访问确认 PDF 可达性。
- #24 的 OpenAlex `oa_url` 指向 `zenodo.org/records/24631342/...`，与 DOI 编号 `22043331` 不同（可能是版本/概念 DOI 映射）；原样记录，未访问核实。
- #22 作者名 `Xie jingyi` 为 OpenAlex 返回原文（同一作者在 #20 显示为 `Jingyi Xie`）；#11 venue 中的 `IEEE ...` 为 OpenAlex 原文。
- 摘要完整性：主表 25 条在 OpenAlex 中均有非空摘要；扩展备选中的 W7214887010 摘要为空（见 §5）。

## 3. 候选分类与摘要证据（表 2）

说明：本表只复述**摘要明确写出**的类型、条件与结论；“未给出”表示摘要未提供，需读全文。**不要**把本表数值当作已核实数据或通用设计规则。

| # | 简称（年份） | 证据类型（仅据摘要） | 摘要明确给出的条件 / 结论 | 读全文时应提取的数据点 |
|---|---|---|---|---|
| 1 | Dowell vs 2D FEM 精度 (1998) | 仿真+实测验证的数值研究 | 比较 Dowell 1D 与 2D FEM（经测量验证）；Dowell 对箔式绕组基频损耗低估、谐波损耗总体高估（取决于导体类型）；高漏感变压器差异更明显。频率/功率/几何未给出。 | 导体类型；误差-频率/谐波谱；漏感水平；2D FEM 设置与测量条件。 |
| 2 | 平面绕组 2D/3D FEM (1996) | 仿真（2D、3D FEM） | 高频平面型低剖面变压器；研究不同绕组排布的绕组 AC 电阻与漏感；用 2D/3D FEM 分析窗区磁通密度与导体电流密度分布。频率/功率/实测未给出。 | 绕组排布；R_ac；L_leak；2D vs 3D 差异；网格与边界。 |
| 3 | 平面变压器铜损测量法 (2007) | 实测+仿真（时域 FEA 瞬态求解器） | 高频 SMPS 平面变压器铜损测量方法，输出含全部场效应的等效绕组 AC 电阻；含详细误差分析；高频 DC/DC 变换器平面变压器实测；用时域 FEA 瞬态求解器验证、吻合良好。具体频率/功率未给出。 | 测量电路与流程；等效 R_ac；误差分析；FEA 模型/网格；R_ac–频率关系。 |
| 4 | PCB 平面电感 2D vs 3D FEA (2017) | 仿真对比（摘要未提实测） | 平面电感铜损计算中 2D 与 3D 仿真定量比较；比较仿真性能与精度；指出高频（可达数 MHz 需求）下 3D FEA 研究仍有限。具体几何/频率未给出。 | 2D/3D 铜损对比；频率范围；计算时间/DOF/网格；精度差异；正文确认是否含实测。 |
| 5 | Q3D vs 实测 5 kW 平面电感 (2019) | 仿真（Ansys Q3D）+实测 | 两种 PCB 绕组结构；3 个 **5 kW** 平面电感；Ansys Q3D 仿真 R_ac；3 个样机实测验证、吻合良好；并联连接高度对 R_ac 几乎无影响（即使 R_dc 降低 1/3）。 | 三种设计几何（层数、铜厚、线宽、并联连接高度）；R_dc、R_ac(f)；Q3D 设置/网格；实测偏差；结论适用条件。 |
| 6 | 箔绕组逐层损耗解析 (2010) | 解析 | 计及趋肤/邻近效应的箔式电感逐层高频电阻与损耗估算；给出逐层损耗近似式与各层最优箔厚；电阻随频率与层号增大；总电阻随层数增加。未提实测。 | 逐层 R_ac(f) 近似式；最优厚度；层数影响；与 Dowell/实测对比条件。 |
| 7 | PCB 并绕平面变压器模型 (2003) | 解析/一维场建模+软件预测（未提实测） | 低压大电流并绕；层排布/连接不当导致并联层电流分配不均；一维场模型；软件预测电流密度分布与 AC 损耗；分析影响因素。频率/功率未给出。 | 并绕层连接方式；各层电流分配；AC 损耗；不同排布对比。 |
| 8 | 并绕层环流电路仿真 (2010) | 解析+电路仿真（Pspice/PSIM；未提实测） | 并联 PCB 层环流导致局部附加热点与电流分配严重不均；用电路仿真求各层电流；比 FEM 快速直观；给出建模扩展。几何/频率未给出。 | 层数/并联方式；各层电流与环流；损耗；与 FEM/实测对比。 |
| 9 | E+I vs ER+I 平面变压器 (2012) | 仿真（FEA）+实测（实验室样机） | 低压大电流 DC/DC（燃料电池/电解槽）用 E+I 与 ER+I 平面变压器；PCB 绕组 1:1、不交错；ER 低频绕组电阻更低（平均匝长短），但高频涡流损耗增加更多；漏感计算/仿真无显著差异；**E64** 平面磁芯样机；实测表明 FEM 对绕组 AC 电阻更真实。 | 两种磁芯 R_dc、R_ac(f)、L_leak；E64 样机实测；FEA 设置；频率范围。 |
| 10 | 箔绕组量热法测量 (2021) | 实测（量热/热法） | 量热法测中频电感绕组损耗；可分离铁损与绕组损耗，适合材料数据有限场景。频率/功率/几何未给出。 | 量热装置与流程；损耗分离；箔绕组损耗数据；不确定度。 |
| 11 | 平面磁件端接损耗 (2019) | 简化建模+实测 | 大电流高频平面磁件端接损耗重要；阐明损耗机理；给出简化估算模型；**20:1** 平面变压器案例；实验结果展示端接效应重要性并比较缓解策略。频率/功率未给出。 | 20:1 变压器几何/电流/频率；端接损耗模型；实测端接损耗；缓解策略对比；占绕组损耗比例。 |
| 12 | 矩阵平面变压器高端接损耗 (2022) | 分析+硬件验证 | 全桥副边整流（SR）平面矩阵变压器端接技术；SR 与滤波电容直接放副边绕组可缩短端接回路；分布在上/下副边层会引发并联谐振与环流，在接近开关频率时造成高端接 AC 电阻；方案经硬件验证。频率/功率未给出。 | 端接布局；谐振频率；端接 AC 电阻/损耗；硬件实测；抑制措施。 |
| 13 | 优化固态 PCB 绕组 AC 电阻 (2020) | 3D FEM 仿真+实测（9 样机） | 近似电磁法得 F_proximity = F_skin/3 时 AC 电阻最低；3D FEM 研究 **3/7/10 匝**（同占位 3 组）、**线宽 3–5 mm**、**频率至 700 kHz**；3 组共 **9 个样机**实验与仿真吻合好；最优线宽在 **200–700 kHz** 降低 R_ac 最高 **16.5%**。 | 各样机几何/铜厚/线宽；R_ac(f) 3–700 kHz；FEA 设置；最优线宽；测量方法。 |
| 14 | 并绕导体间近零磁通 (2021) | 理论证明+实验验证 | 并联导体电流分配从中频（MF）起恒定并延续到更高频；绝缘厚度影响电流分配；两并联导体间磁通在并联电流与频率无关时趋近零，理论证明并实验验证；由安培定律即可推电流分配，无需复杂仿真。 | 导体/绝缘厚度；并绕电流分配 vs 频率；磁通验证；起始频率界定。 |
| 15 | 并绕平面变压器 R_ac/L_leak 解析 (2022) | 解析+实测+2D FEA 验证 | 频率解析模型计算并绕绕组电流分布、AC 电阻与漏感；用实测与 2D FEA 全面验证；给出设计准则。频率/功率未给出。 | 模型公式；R_ac、L_leak、电流分配；实测/2D FEA 对比；频率与几何范围。 |
| 16 | 气隙箔式电感频率相关模型 (2022) | 解析+实测验证 | 中柱气隙 2D 边缘场下气隙箔式电感的电感与附加涡流损耗解析模型；闭式损耗/电感公式；实测验证；讨论箔屏蔽导致的电感频率依赖。 | 气隙/箔厚；L(f)；涡流损耗 vs 频率；实测对比。 |
| 17 | 原位绕组损耗测量+3D FEA (2022) | 实测方法+3D FEA 对比 | 基于无功电压抵消的原位测量，含磁芯与副边负载，大信号下完整绕组损耗；降低探头相位偏差敏感度；与常见经验方法及 3D FEA 对比验证；测得绕组 AC 电阻与负载水平相关；提出 total loss map。频率/功率/磁芯未给出。 | 测试电路；磁芯/绕组几何与功率等级；R_ac vs 负载；3D FEA 设置与误差；loss map 数据。 |
| 18 | 高频导体/并绕电流分布建模 (2022) | 解析/数值建模+FEA+实测 | 高频极限 Maxwell 方程化为线性代数方程，快速求电流与磁场分布，预测损耗与漏感；适用于 1D/2D 电流分布；与 FEA 和实验测量高度吻合；附多个软件实现。 | 算例几何/频率/导体与并绕；损耗/漏感；FEA/实测偏差；代码仓库与许可证。 |
| 19 | Dowell+ANN 箔绕组 (2023) | 数值/半解析建模（未提实测） | 研究 Dowell 模型（DM）精度并构建箔式变压器漏感半解析建模；发现 DM 建模误差具频率依赖性；分析频率与几何依赖。 | DM 误差-频率/几何；漏感；ANN 结构与训练/验证数据。 |
| 20 | 连接优化降低平面绕组损耗 (2023) | 建模+实测验证 | 基于阻抗矩阵与电路方程的绕组损耗计算；高频下阻抗矩阵参数意义与获取；对电路方程分类得约束；建立单拓扑损耗优化模型与通用求解；实验测量验证。 | 阻抗矩阵提取；连接排布；损耗对比；实测数据；频率范围。 |
| 21 | 多过孔降低 PCB 定子损耗 (2025) | 3D FEA 仿真（摘要未提实测）；**PCB 电机定子，非平面变压器** | 无槽 AFPM 的 PCB 定子过孔区电流集中；过孔位置/直径作设计变量做灵敏度分析；3D FEA 评估电流密度分散与铜损降低；多过孔改善电流路径均匀性；过孔过大/过多不必然最优，可能造成局部电流峰值。 | 过孔数量/直径/位置；电流密度分布；相电阻与铜损；FEA 设置；向平面变压器迁移的适用性评估。 |
| 22 | 平面变压器最优互连架构 (2026) | 建模+阻抗测量+对比仿真 | 针对低压大电流并绕层的层间连接排布；基于阻抗矩阵的损耗模型以连接排布为显式变量，单次评估时间降至常规方法的约 **1%**；转为数学规划求全局最优；经阻抗测量与对比仿真验证。频率/功率/层数未给出。 | 层数/连接排布；阻抗矩阵模型；损耗与耗时；阻抗测量与仿真偏差；与 #20 的关系。 |
| 23 | 双开关反激平面变压器 FEA+实验 (2026) | 多物理场 FEA+实验验证 | 通过不同 PCB 绕组排布平衡漏感、AC 电阻与寄生电容；电磁/热 FEA 与实验验证；优化构型**漏感降低 80%、AC 电阻降低 57%、效率 89.2%**。频率/功率/几何未给出。 | 绕组排布；R_ac、L_leak、C_p；温升；效率；实验与 FEA 条件。 |
| 24 | 3.3 kW 平面 LLC Maxwell/Q3D 记录 (2026) | 预印本/技术报告记录（非同行评议；作者自述） | 作者自述：**3.3 kW、120 kHz** 平面 LLC，EV OBC 250–450 V、65 °C 液冷；E64/10/50+plate 3C97、0.57 mm 中柱气隙；12 层 4 oz（0.14 mm）PCB、12:12 匝（2 匝/层、8 mm 线宽）、P6\|S6 分组；Maxwell 3D：Lr=4.55 µH、Lm=192.7 µH；Q3D：C_P,S=86 pF、总共模电容约 120 pF；约 31 W 变压器损耗、360 V/3.3 kW 约 99.06%；热 CFD 进行中。 | **不作为验证基准**；仅作 Maxwell 3D/Q3D 建模配置线索。如需参考：核对报告/AEDT 模型、损耗分解与求解设置；关联 GitHub 仓库无许可证（只读，不复制）。 |
| 25 | 半匝矩阵平面变压器 (2020) | 设计/仿真分析（摘要未提实测） | 面向半桥 LLC；最小匝比由 n:1 变为 0.5n:0.5；初次级 AC 损耗降至原来一半；磁通抵消降低铁损；副边与 SR 端接更方便，降低端接损耗与 **via loss**；比较不同半匝矩阵结构。频率/功率未给出。 | 结构对比；绕组 AC 损耗；端接/via 损耗；铁损。 |

**表 2 计数核对**：含实测（摘要明确出现 measurement/experimental/hardware/prototype/实测验证等）= 16 条（#1、#3、#5、#9、#10、#11、#12、#13、#14、#15、#16、#17、#18、#20、#22、#23）；仅仿真/解析/建模 = 8 条（#2、#4、#6、#7、#8、#19、#21、#25）；预印本记录 = 1 条（#24）。其中只有 #5、#13、#24 的摘要明确同时给出频率/功率/几何中的多项；其余多数需读全文才能知道具体频率、功率、尺寸、材料与误差数值。

## 4. 优先候选（8 个）及访问状态

选择标准：与 PM-DOS 的 L3（Maxwell 3D/Q3D 涡流）AC 电阻/损耗验证、Dowell 1D 对照、端接/互连损耗、并绕电流拥挤四类需求直接相关；优先摘要已给出验证方式（实测/3D FEA）且能补全几何/频率信息者。

| 优先级 | 文献 | 为什么优先 | 访问状态（2026-12-28 元数据） | 下一步：读全文 / 提取数据点 |
|---|---|---|---|---|
| P1 | #5 [W2979338660](https://openalex.org/W2979338660)（2019，DOI [10.1109/cpe.2019.8862361](https://doi.org/10.1109/cpe.2019.8862361)） | 摘要直接写 **Ansys Q3D 仿真 + 3 个 5 kW 平面电感实测验证**；与 PM-DOS 用 Maxwell 3D/Q3D 算平面绕组 R_ac 的场景最接近。 | **OA green**：SDU 机构门户页面 <https://portal.findresearcher.sdu.dk/da/publications/51266cc3-aec1-4262-9794-6a1acdc2cc50>（非直接 PDF 链接，需确认附件）。 | 两种 PCB 绕组几何（层数、铜厚、线宽、并联连接高度）；3 个设计的 R_dc 与 R_ac(f)；Q3D 求解设置/网格/边界；实测装置与偏差；“并联高度对 R_ac 几乎无影响、R_dc 降 1/3”的适用条件。 |
| P2 | #4 [W2742158508](https://openalex.org/W2742158508)（2017，DOI [10.1049/iet-pel.2017.0086](https://doi.org/10.1049/iet-pel.2017.0086)） | 直接定量比较 **2D 与 3D FEA** 对 PCB 平面电感高频铜损的精度与计算成本，可作为“何时必须用 3D”的方法学依据。 | **OA green**：HAL PDF <https://hal.science/hal-01886541v1/document>。 | 平面电感几何/材料；频率范围；2D/3D 铜损与偏差；计算时间/DOF/网格；正文确认是否含实测数据（摘要未提）。 |
| P3 | #13 [W3026964829](https://openalex.org/W3026964829)（2020，DOI [10.3390/electronics9050875](https://doi.org/10.3390/electronics9050875)） | 摘要给出可直接复现的实验矩阵（3/7/10 匝、线宽 3–5 mm、至 700 kHz、9 个样机），**3D FEM 与实测吻合好**。 | **OA gold**：MDPI PDF <https://www.mdpi.com/2079-9292/9/5/875/pdf?version=1590397385>。 | 各样机几何/铜厚/线宽；R_ac(f) 3–700 kHz 与 R_dc；FEA 工具/边界/网格；最优线宽及 16.5% 降幅的基准；测量仪器与去嵌。 |
| P4 | #17 [W4287889757](https://openalex.org/W4287889757)（2022，DOI [10.1109/ojia.2022.3193584](https://doi.org/10.1109/ojia.2022.3193584)） | 大信号、含磁芯/副边负载的原位绕组损耗测量，并与 **3D FEA** 对比；可校准“实测 R_ac 与负载相关”的验证观。 | **OA gold**：IEEE PDF <https://ieeexplore.ieee.org/ielx7/8782707/8920119/09839507.pdf>。 | 测试频率/功率/磁芯与绕组；R_ac vs 负载；与 3D FEA 及经验方法的偏差；loss map 的数据结构与样例。 |
| P5 | #1 [W2154495352](https://openalex.org/W2154495352)（1998，DOI [10.1109/20.706513](https://doi.org/10.1109/20.706513)） | 经典 **Dowell 1D vs 2D FEM（经测量验证）** 精度研究；箔式基频低估/谐波高估的定量边界，对应 PM-DOS L1 与 L3 的对照。 | **闭源**：需机构权限（IEEE TMAG；OpenAlex `oa_status=closed`）。 | 导体类型（箔/圆线等）；几何与频率/谐波谱；Dowell/FEM/实测损耗与误差比；高漏感条件如何定义。 |
| P6 | #11 [W2966777555](https://openalex.org/W2966777555)（2019，DOI [10.1109/compel.2019.8769642](https://doi.org/10.1109/compel.2019.8769642)） | 目前最贴近“平面磁件端接损耗”的同行评议基准：机理 + 简化模型 + **20:1** 平面变压器案例 + 实验。 | **闭源**：需机构权限（IEEE COMPEL；`closed`）。 | 20:1 变压器几何/电流/频率/端接结构；端接损耗模型公式；实测端接损耗；缓解策略相对效果；端接损耗占绕组总损耗比例。 |
| P7 | #22 [W7160849916](https://openalex.org/W7160849916)（2026，DOI [10.3390/electronics15102032](https://doi.org/10.3390/electronics15102032)） | 以“连接排布”为显式变量的阻抗矩阵损耗模型（单次评估时间为常规方法的约 1%），经**阻抗测量 + 对比仿真**验证；直接覆盖并绕层间互连/端接排布优化。 | **OA gold**：MDPI PDF <https://www.mdpi.com/2079-9292/15/10/2032/pdf?version=1778409918>。 | 阻抗矩阵构造与求解；层数/连接排布案例；评估精度与耗时；阻抗测量设置；与 #20（同组前期工作）的差异和递进。 |
| P8 | #18 [W4312997808](https://openalex.org/W4312997808)（2022，DOI [10.1109/ojpel.2022.3212903](https://doi.org/10.1109/ojpel.2022.3212903)） | 高频极限下的导体/并绕电流分布快速模型，结果与 **FEA 和实验测量**高度吻合且附软件实现；适用于电流拥挤/并联电流分配验证。 | **OA gold**：IEEE PDF <https://ieeexplore.ieee.org/ielx7/8782709/8932554/09913643.pdf>。 | 各算例频率/导体与并绕几何；损耗与漏感；与 FEA/实测偏差；软件仓库地址与许可证（复制代码前必须核对）。 |

**备选（未列入前 8，但建议进入全文精读候选池）**：#3 W2169378674（铜损实用测量 + 时域 FEA，闭源）、#12 W4280535479（矩阵平面变压器高端接损耗 + 硬件验证，闭源）、#15 W4301185568（并绕 R_ac/L_leak 频率解析模型 + 实测 + 2D FEA，OA green）、#16 W4225982993（气隙箔式电感解析模型 + 实测验证，OA green）、#14 W3175946031（并绕导体近零磁通理论 + 实验，OA green）。

**重要限制**：截至本报告，上述 8 个优先候选**均未读全文**；表中“为什么优先”和“数据点”仅基于标题与摘要。读全文前不得把任何摘要数值写入 PM-DOS 参数库或验证结论。

## 5. 扩展备选（未列入 25 条主表）

以下条目同样来自本轮 API 返回，因主题偏综述/屏蔽/热或非平面变压器未进入主表，供后续扩展检索：

| 文献 | 年份 / venue | DOI / OpenAlex | 被引 | OA | 摘要要点（仅摘要） |
|---|---|---|---|---|---|
| Overview of Planar Magnetics for High-frequency Resonant Converters（综述） | 2022, Chinese Journal of Electrical Engineering | [10.23919/cjee.2022.000039](https://doi.org/10.23919/cjee.2022.000039) / [W4316660914](https://openalex.org/W4316660914) | 30 | 是 (diamond) | 综述高频谐振变换器平面磁件：PCB 绕组平面磁件、磁集成、损耗优化策略与共模噪声抑制。 |
| Planar Integrated Magnetics Technology — A Review（综述） | 2026, IEEE Open Journal of Power Electronics | [10.1109/ojpel.2026.3719252](https://doi.org/10.1109/ojpel.2026.3719252) / [W7171980214](https://openalex.org/W7171980214) | 0 | 是 (gold) | 平面磁件与磁集成综述：设计原则、宽禁带高频分布效应、寄生电容、EMC、热、绝缘/PD、可制造性。 |
| An Improved Two-Dimensional Calculation Method for PCB Winding Loss of Planar Transformers | 2026, CPSS Transactions on Power Electronics and Applications | [10.24295/cpsstpea.2026.00017](https://doi.org/10.24295/cpsstpea.2026.00017) / [W7214887010](https://openalex.org/W7214887010) | 0 | 是 (diamond) | OpenAlex 摘要为空（长度 0），类型/内容未知，需直接读 OA 全文确认。 |
| Trade-Off Design of AC Resistance and Parasitic Capacitance in Planar Transformer | 2023, IEEE PEDG | [10.1109/pedg56097.2023.10215309](https://doi.org/10.1109/pedg56097.2023.10215309) / [W4386072340](https://openalex.org/W4386072340) | 3 | 否 (closed) | 基于 AC 电阻与共模寄生电容解析模型的并绕权衡设计，经 FEM 仿真与实验验证。 |
| Low-Loss Segmented Shielding Technique for PCB-Winding Planar Transformers | 2022, IEEE Transactions on Power Electronics | [10.1109/tpel.2022.3190931](https://doi.org/10.1109/tpel.2022.3190931) / [W4285504953](https://openalex.org/W4285504953) | 35 | 否 (closed) | 屏蔽层涡流损耗机理；分段屏蔽降低涡流损耗；**300 kHz、1000 W/28 V** 输出谐振变换器实验，满载效率提升 0.15%。 |
| A Two-Dimensional Winding Model for Planar Inductors Balancing Accuracy and Computational Speed | 2026, IEEE Transactions on Power Electronics | [10.1109/tpel.2026.3653171](https://doi.org/10.1109/tpel.2026.3653171) / [W7123340590](https://openalex.org/W7123340590) | 1 | 否 (closed) | 平面电感二维绕组模型（Green 函数 + 高斯求积）；针对电感非零总电流与气隙边缘场的 2D 场问题。 |
| Design and Optimization of a 380V-12V High-Frequency, High-Current LLC Converter with GaN Devices and Planar Matrix Transformers | 2016, IEEE JESTPE | [10.1109/jestpe.2016.2586964](https://doi.org/10.1109/jestpe.2016.2586964) / [W2461298332](https://openalex.org/W2461298332) | 231 | 否 (closed) | 1 MHz、1 kW LLC + GaN + 平面矩阵变压器；变压器设计与输出电容端接优化并验证；峰值效率 >97%、700 W/in³。 |
| Forced Cooling Thermal Model for 1-MHz, 5-kW LLC Converter Planar Transformer | 2026, IEEE APEC | [10.1109/apec51134.2026.11516811](https://doi.org/10.1109/apec51134.2026.11516811) / [W7161816732](https://openalex.org/W7161816732) | 0 | 是 (green), <https://www.techrxiv.org/doi/pdf/10.36227/techrxiv.176774072.20398345> | Ansys Maxwell+Icepak FEA 与 11 节点热网络；1 MHz、1 kW 实验 + 红外热像验证，最大节点偏差 <4 °C；可用于温升验证线索引，非 AC 电阻主证据。 |

## 6. 对后续验证与文献数据采集的建议

1. **先补全文、再入数据**：对 §4 的 6 条 OA 优先候选（P1–P4、P7、P8）按 DOI/OA 链接获取全文；闭源 P5/P6（及备选 #3/#12）走机构权限。任何从全文提取的数值都要登记：来源表/图/页、提取方式（原表/读图/作者正文陈述）、温度/频率/激励条件、`paper experiment` 或 `paper simulation` 证据等级，并与作者摘要主张分开存放。
2. **建议提取字段（全文阶段）**：频率 `f`、激励/电流 `I_rms` 或功率 `P`、匝数/层数/并绕数、铜厚（oz/µm）、线宽/线距、磁芯型号与气隙、绕组排布与端接/过孔几何、`R_dc`、`R_ac(f)`、`R_ac/R_dc`、`L_leak`、`L_m`、`C_p`、`P_core`/`P_winding`/`P_total`、温升/温度、测量方法（阻抗分析仪/量热/原位/短路法 + 去嵌）、FEM 工具与版本/网格/DOF/边界、仿真-实测偏差。全部 SI 入库，工程单位仅展示并标注；摘要已给出与全文提取、估算/读图值必须分层标记。
3. **验证对照建议**：
   - L3（Maxwell 3D/Q3D）AC 电阻：优先用 P1（Q3D+实测）、P3（3D FEM+9 样机）、P2（2D vs 3D）搭外部对照；P4 用于大信号/负载相关性的测量方法学对照。
   - L1（Dowell）误差边界：用 P5（Dowell vs 2D FEM+实测）与 #19（Dowell 频率依赖误差）界定适用域，而不是把 Dowell 当作真值。
   - 端接/互连：P6、#12、P7、#20 分别覆盖端接模型+实验（P6）、端接硬件验证（#12）、互连排布优化+阻抗测量（P7、#20）；先统一端接损耗的定义（接触/过孔/引线/整流回路）再比对。
   - 并绕电流分配/电流拥挤：P8、#14、#15、#8 给出解析/FEA/实测组合，可用于验证并绕层电流不均与环流。
4. **过孔电流拥挤缺口**：本轮唯一 3D FEA 直接文献 #21 是 PCB 电机定子，不能迁移为平面变压器规则。下一轮应专门检索 “PCB via AC resistance high frequency”“through-hole via current crowding power magnetics”“via array winding loss”等词；同时把 via coupon 的 Maxwell 3D 涡流仿真列为自建验证项（本轮未执行任何仿真）。
5. **不要做的事**：不把 #24（Zenodo，自述、非同行评议、关联仓库无许可证）的数值当作基准；不把摘要中的单篇数值（如 16.5%、80%、57%、99.06%）当作通用设计规则；不在未读全文时在 PM-DOS 数据集中填“具体参数”。

## 7. 未验证与限制（如实记录）

1. **未读全文**：全部判断仅基于 OpenAlex/Crossref 返回的元数据与摘要；没有下载或阅读任何 PDF 全文。因此对频率、功率、几何、误差、温升等绝大多数具体数值**未知**，摘要未明确给出的均未填写。
2. **OA 链接未验证**：`oa_url` 为 OpenAlex 2026-12-28 快照字段，本轮未访问；可达性、版本（接收稿/预印本/出版版）、许可证均未确认。IEEE 的 OA PDF 链接可能受访问策略影响，P1 的 SDU 门户链接可能需再点附件。
3. **闭源障碍**：P5（W2154495352，1998 IEEE TMAG）与 P6（W2966777555，2019 IEEE COMPEL），以及 #2、#3、#7、#10、#12、#19、#20、#25 共 10 条主表文献为 closed，需机构订阅/文献传递；本轮未获取其全文或全文页。
4. **arXiv 无相关命中**：arXiv 14 个检索式返回 15 行、0 条相关；本主题可靠文献集中在 IEEE/Elsevier/MDPI/Wiley/IET 等 Crossref/OpenAlex 收录源。arXiv 的缺失不代表文献不存在，只说明其不是本主题主要载体且关键词被 ML/光学噪声占据。
5. **Crossref 噪声**：Crossref 114 个唯一 DOI 中只有 7 个进入主表；部分条目年份缺失（OpenAlex 回查已补全进入主表者）。
6. **引用与 OA 状态是快照**：`cited_by_count`、`is_oa`、`oa_status` 均为 OpenAlex 2026-12-28 返回值，随后可能变化；主表被引最高为 #7（150 次）、#1（80 次）、#3（57 次），仅作记录，不作为质量结论。
7. **未做验证**：本轮没有运行 Maxwell/FEMM/PLECS 或任何代码测试，没有复现任何论文结果；#24 的 Maxwell/Q3D 数值为作者在 Zenodo 摘要中的自述，未核对报告或模型。
8. **未写数据 JSONL**：按要求不写数据 JSONL，避免与另一代理的 OpenAlex 数据集文件冲突；仅在本文档给出候选表。原始 JSON 与筛选脚本位于仓外临时目录 `D:\Temp\19863\opencode\lit_maxwell_bench\`（`raw_metadata.json`、`raw_metadata_supp.json`、`enriched_doi_lookup.json`、`selected25.json`）。

## 附录 A：检索审计与筛选计数

| 指标 | 数值 | 说明 |
|---|---|---|
| 明确查询组数 | 14（Q1–Q14） | Q1–Q8 主批，Q9–Q14 补充批（加强端接/过孔/量热/矩阵变压器） |
| 检索源 | 3（OpenAlex、Crossref、arXiv） | 每个查询组三源各 1 次 GET |
| 正式检索请求 | 42 | 全部 HTTP 200，0 失败 |
| DOI→OpenAlex 回查 | 17 | 全部 HTTP 200；与 OpenAlex 检索结果重叠 4，净新增 13，合并唯一作品 264 |
| OpenAlex 返回 / 唯一 | 350 / 251 | 251 = 350 行去重后的 OpenAlex ID 数 |
| Crossref 返回 / 唯一 DOI | 140 / 114 | 每查询 rows=10 |
| arXiv 返回 / 唯一 / 相关 | 15 / 15 / **0** | 全部为 ML/光学/数学噪声 |
| 主表候选数 | **25** | 18 条 OpenAlex 检索 + 7 条 Crossref→DOI 回查；#20、#25 同时出现在两源 |
| 主表 OA 数 | **15**（60%） | 7 gold + 8 green |
| 主表 closed 数 | **10**（40%） | 均需机构权限 |
| 主表证据类型 | 含实测 16；纯仿真/解析/建模 8；预印本 1 | 仅据摘要文字分类；主表无综述 |
| 优先候选 | 8（P1–P8） | 6 OA + 2 closed；均未读全文 |
| 扩展备选 | 8（含 2 综述、1 热模型、1 屏蔽涡流） | 未计入 25 条主表 |

**查询复现说明**：Q1–Q14 的完整 OpenAlex/Crossref 检索词与 arXiv 检索式见 §1.2 表；URL 模板分别为 `https://api.openalex.org/works?search=<OA 检索词>&per-page=25&mailto=...`、`https://api.crossref.org/works?query.bibliographic=<Crossref 检索词>&rows=10&mailto=...`、`https://export.arxiv.org/api/query?search_query=<arXiv 检索式>&max_results=10`。Q1–Q8 主批的完整返回行数与耗时在仓外 `raw_metadata.json`，Q9–Q14 在 `raw_metadata_supp.json`。
