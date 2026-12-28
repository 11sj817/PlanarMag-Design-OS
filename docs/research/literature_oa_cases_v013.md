# 开放获取文献数值片段摘录 V0.1.3（OA case extracts v013）

- **运行标识**：`retrieved_at = 2026-12-28T03:46:43+00:00`，`generated_at = 2026-12-28T03:47:24+00:00`（UTC，manifest 记录）
- **结果摘要**：OpenAlex 6/6 个查询成功；去重后 42 个候选（均满足 `is_oa=true` 且有 OA `pdf_url`）；实际下载尝试 8 次；**4 篇解析成功**（每篇 10 条片段，共 40 条）；1 篇下载成功但无可用片段（`parse_failed`）；3 篇 HTTP 403（`download_failed`）；全部 8 个临时文件已删除并校验不存在，合计删除 **17,249,942 字节**（约 16.45 MiB）。
- **数据文件**：
  - `datasets/literature/oa_case_extracts_v013.jsonl`（40 条，32,686 字节，SHA-256 `ccf1c630c748ead2362e2349bc863b04d43d17fedab6d30f51e7275a62abb444`）
  - `datasets/literature/oa_case_manifest_v013.json`（72,551 字节，SHA-256 `5d2a4875c52ae54a5ed8f232f7842d74bbff69ed34933fe3d74f2bc3b431c6db`）
- **证据状态**：JSONL 每条的 `interpretation_status` 均为 `UNVERIFIED_SNIPPET_NOT_CURATED`。这些片段是 PyMuPDF 自动抽取的原文短引用，**不是已整理数值、不是作者正式结论、不是设计规则**；任何后续对照都必须先回原文核对单位、工况、公式定义与表格上下文。

## 1. 方法

脚本：`scripts/extract_oa_literature_data.py`（仅使用 OpenAlex API；未使用 arXiv API）。

1. **查询**：调用 `GET https://api.openalex.org/works`，参数 `search=<query>`、`filter=is_oa:true`、`sort=relevance_score:desc`、`per-page=8`。实际查询主题（6 条，覆盖 4 个主题分组）：
   - `planar transformer winding loss`（`planar_transformer_winding_loss`）
   - `planar magnetics AC resistance`（`planar_magnetics_ac_resistance`）
   - `PCB via current crowding`、`via placement transformer PCB`（`pcb_via_current_crowding`）
   - `Maxwell eddy current transformer`、`planar transformer 3D FEA eddy current loss`（`maxwell_eddy_current_transformer`）
2. **严格候选过滤**：仅当 OpenAlex 返回 `open_access.is_oa == true`，且 `best_oa_location`、某个 `locations[]` 或 `primary_location`（`is_oa == true`）提供非空 `pdf_url` 时才进入候选。每查询返回 8 条，过滤后 6–8 条；按 DOI（或规范化标题）去重后得到 42 个候选。候选元数据（标题、作者最多 6 人、年份、DOI、arXiv ID、OA URL、PDF URL、许可证、类型、来源、相关度评分）记录在 manifest 的 `candidates` 中。
3. **选择与尝试顺序**：按主题分组、主题内按关键词相关度评分降序，轮询各主题生成下载队列；仅尝试评分 ≥ 6.0 的候选；最多选 4 篇，最多尝试 16 次。实际按轮询顺序尝试 8 次后达到 4 篇上限（`stop_reason = max_papers_reached`）。未尝试的候选在 manifest 中标记为 `not_attempted` 或 `below_score_threshold`；**未尝试不等于不可用**。
4. **下载与哈希**：PDF 下载到外部临时工作目录 `%TEMP%\oa_pdfs_v013\`（manifest 中仅记录占位符 `<TEMP>/oa_pdfs_v013`，不记录本机绝对路径；文件名 `<OpenAlex ID>.pdf`），逐块流式写入；对落盘文件计算 SHA-256 与字节数，并检查响应体是否以 `%PDF-` 开头。失败响应（例如 403 HTML 页面）也会落盘、记录，然后删除。仓库内不保存 PDF。
5. **文本抽取与短片段**：PyMuPDF 1.27.2.3 读取 PDF 文本块；块内空白归一化，在 `References` / `Bibliography` 标题处停止扫描（该标题所在块及之后不再取片段）；按句子/窗口切分，单条片段硬上限 **300 字符**（超长窗口截断并加 `...`）。仅保留同时满足“含数字”且“命中关键词类别”的片段，类别为：`ac_resistance`、`winding_loss`、`current_crowding`、`via`、`eddy_proximity`、`frequency`、`table`、`simulation`、`experiment`、`geometry`（`geometry` 单独不算强关键词）。按类别覆盖优先、再按启发式分数（命中类别数、数值与单位密度等）补足，每篇最多 10 条，最后按物理页序输出。
6. **页码**：`page` 为 1 起始的 **PDF 物理页序号**（不是期刊印刷页码），最多扫描前 60 页。
7. **清理**：无论下载/解析成功与否，每次尝试后立即删除落盘文件；在 manifest 的 `cleanup.files[]` 记录文件名、占位符路径（`<TEMP>/oa_pdfs_v013/<文件名>`，不写入本机绝对路径）、字节数、SHA-256、`deleted`、`verified_absent`、删除时间；`cleanup.work_dir` 为 `<TEMP>/oa_pdfs_v013`，`cleanup.path_convention` 说明占位符/相对路径约定；`cleanup.remaining_files_in_work_dir` 为运行结束后的残留文件列表（本次为 `[]`）。`cleanup.all_files_verified_absent = true`。
8. **持久化**：`oa_case_extracts_v013.jsonl` 每条字段固定为 `source_type, title, authors, year, doi, arxiv_id, oa_url, license, page, keyword, snippet, pdf_sha256, pdf_bytes, pdf_deleted, retrieved_at, interpretation_status`；不保存任何整篇论文文本或 PDF 文件。

## 2. 实际选中的论文（4 篇）

许可证取自 OpenAlex 的 OA location 字段（未单独做法务核验）。所有 PDF 已在扫描后删除，下表字节数与 SHA-256 为删除前计算值。

| # | OpenAlex ID | 标题 / 年份 / 来源 | DOI | 许可证（OpenAlex） | 字节数 | 片段数 |
|---|---|---|---|---|---|---:|---:|
| 1 | `W4413824501` | A Study on Reducing Loss in PCB Motor Stator Using Multi-Via Structure (2025), *Actuators* | `10.3390/act14090424` | `cc-by` | 6,499,936 | 10 |
| 2 | `W4396593717` | Interleaved PCB Winding Planar Transformer for Electric Vehicle Charging CLLC Converters (2024), APEC | `10.1109/apec48139.2024.10509410` | `other-oa` | 4,752,819 | 10 |
| 3 | `W4206739476` | Fully-Integrated Solid Shunt Planar Transformer for LLC Resonant Converters (2021), *IEEE Open Journal of Power Electronics* | `10.1109/ojpel.2021.3137016` | `cc-by` | 3,720,205 | 10 |
| 4 | `W2556299800` | Optimization design of planar transformer in DC-DC converter (2016), AEST | `10.2991/aest-16.2016.125` | `cc-by-nc` | 1,067,378 | 10 |

### 2.1 W4413824501 — A Study on Reducing Loss in PCB Motor Stator Using Multi-Via Structure

- **作者（≤6）**：Su-Bin Jeon, Do-Hyeon Choi, Hyung-Sub Han, Yun-Ha Song, Won‐Ho Kim
- **链接（OpenAlex OA URL / PDF URL）**：`https://www.mdpi.com/2076-0825/14/9/424/pdf?version=1756480732`
- **许可**：`cc-by`；**年份/来源**：2025 / *Actuators*；**主题**：`pcb_via_current_crowding`
- **PDF 指纹**：SHA-256 `e6b97bae883938f2b6b433d20b0230e44b64b32ceef21d5d69a3fc2cdc6a`（删除前 6,499,936 字节）；PDF 共 18 页，扫描 17 页（在 References 处停止）；`arxiv_id = null`
- **代表性原文片段（原样摘录）**：
  - p.12（`ac_resistance`）：`Figure 12 shows that, in the single-via configuration, a via diameter of 0.60 mm produces the lowest values—0.1008 Ωin phase resistance and 425 A/mm2 in peak current density—corresponding to reductions of approximately 4.63% and 22.73%, respectively, relative to the 0.30 mm baseline.`
  - p.15（`ac_resistance`）：`For the inner via, the GM-via arrangement identified in Figure 14—two 0.30 mm vias at the 1st position—gives the best electrical performance, yielding a phase resistance of 0.0878 Ωand a peak current density of 212 A/mm2.`
  - p.15（`ac_resistance`）：`This resistance reduction directly decreases I2R losses, with copper loss falling from 50.08 W to 39.70 W (≈20.7%), which in turn raises overall efficiency from 66.72% to 71.01%, that is, +4.29 percentage points (≈6.4%).`
- **可能用途（PM-DOS 推断，非作者结论）**：作为多过孔几何（单孔直径、网格多孔布局）与电阻/电流密度/铜损对照的候选数值案例；可用于设计“过孔布局对照表”的字段模板，并与 PM-DOS 的过孔直流/耦合模型结果进行量级核对。注意研究对象是**PCB 电机定子**而非平面变压器，且片段中的电阻是相电阻（含绕组与过孔整体），不能直接作为 66.64 A 等基准或平面变压器过孔的设计规则。
- **抽取瑕疵提示**：`0.1008 Ωin phase resistance`、`0.0878 Ωand` 为 PDF 文本层缺失空格所致；引用时需核对原公式/表格。

### 2.2 W4396593717 — Interleaved PCB Winding Planar Transformer for Electric Vehicle Charging CLLC Converters

- **作者（≤6）**：Hans Wouters, Hassan Pervaiz, Tim Geboers, Yu Zuo, Wei-Ren Lin, Wilmar H. Martinez
- **链接（OpenAlex OA URL / PDF URL）**：`https://lirias.kuleuven.be/retrieve/a666683c-74b8-4203-a746-c771b6f896e4`
- **许可**：`other-oa`（OpenAlex 标记；具体条款未在本次流程中核验）；**年份/来源**：2024 / APEC（conference-paper）；**主题**：`maxwell_eddy_current_transformer`
- **PDF 指纹**：SHA-256 `abd5a1a0cbf7d7aaa005e047ae0702f7c256ac7b5c939dd8f5dd904e52e9df85`（删除前 4,752,819 字节）；PDF 共 8 页，扫描 8 页（在 References 处停止）；`arxiv_id = null`
- **代表性原文片段（原样摘录）**：
  - p.3（`table`）：`Based on the target converter described in Table I with a power of 4 kW, the planar E64/10/50 core is selected, with a winding of 2 oz copper (70 µm) and a width of 16 mm per turn.`
  - p.5（`winding_loss`）：`The core loss and winding loss of the antisymmetrical interleaved prototype are simulated, accounting for 19.6 W and 3.5 W, respectively.`
  - p.7（`ac_resistance`）：`Cs - Secondary Winding Capacitance (118 pF) Rac - Total AC Winding Resistance (117 mΩ)`
- **可能用途（PM-DOS 推断，非作者结论）**：作为 4 kW 级、500 kHz 附近平面变压器几何/材料参数与“磁芯损耗 19.6 W / 绕组损耗 3.5 W”仿真拆分、以及测量寄生参数（`Rac = 117 mΩ`、`Cs = 118 pF`）的候选对照入口；可用于检验 PM-DOS L1/Dowell 与 L3/2-D-3-D FEA 的工况记录字段（铜厚、线宽、频率、交错方式）。具体是仿真还是实验、以及 19.6 W/3.5 W 对应的激励条件，必须回原文表格和上下文确认，不能直接作为通用设计比例。
- **抽取瑕疵提示**：p.4 的 `7. FEA 3D Eddy Current simulation results...`、p.5 的 `9. Comparison of Ansys Maxwell FEA solutions...`、p.6 的 `1) Frequency and Turns Ratio Selection...` 与 p.7 的 `16. While termination effects...` 是图注/图编号残留或从编号处切开的句段，并非完整句子；引用时应定位原图表与段落。

### 2.3 W4206739476 — Fully-Integrated Solid Shunt Planar Transformer for LLC Resonant Converters

- **作者（≤6）**：Sajad Arab Ansari, Jonathan N. Davidson, Martin P. Foster
- **链接（OpenAlex OA URL / PDF URL）**：`https://ieeexplore.ieee.org/ielx7/8782709/9669092/09658173.pdf`
- **许可**：`cc-by`；**年份/来源**：2021 / *IEEE Open Journal of Power Electronics*（article）；**主题**：`planar_magnetics_ac_resistance`
- **PDF 指纹**：SHA-256 `25ada8c1f80bd6a5282b69ade875ab7a2edc975ae4d1f89e214f413f82ab9c62`（删除前 3,720,205 字节）；PDF 共 10 页，扫描 9 页（在 References 处停止）；`arxiv_id = null`
- **代表性原文片段（原样摘录）**：
  - p.2（`ac_resistance`）：`A lower AC resistance and controllable leakage inductance can be achieved with an interleaved or a semi-interleaved windings structure and core shape of the transformer [22], [23].`
  - p.8（`ac_resistance`）：`However, the AC resistance of the topology with inserted segmental shunt is higher than the proposed topology because of its high fringing losses (as mentioned in [32], [33]).`
  - p.8（`experiment`）：`The measurement was carried out by the precision impedance analyser Omicron Bode 100 while the windings and shunt were located inside the planar cores.`
- **可能用途（PM-DOS 推断，非作者结论）**：提供“磁分路/气隙位置—边缘磁通—交流电阻”定性线索与 200 kHz、Omicron Bode 100 测量设置引用；可用于检查 PM-DOS 对边缘场/气隙损耗的限制说明是否覆盖此类拓扑。所抽片段未包含具体交流电阻数值表（Table 2 在原文 p.8 附近），需要人工回原文补读表格后再决定是否作为定量对照。
- **抽取瑕疵提示**：p.7 的 `Table 1`/`Table 3` 片段以 `...` 结束（300 字符截断）；个别片段（如 p.8 `2, in the proposed topology...`）从句子中间开始，不能脱离原文单独引用。

### 2.4 W2556299800 — Optimization design of planar transformer in DC-DC converter

- **作者（≤6）**：Linlin Tan, Xu Yang, Dian Yuwen
- **链接（OpenAlex OA URL / PDF URL）**：`https://download.atlantis-press.com/article/25864532.pdf`
- **许可**：`cc-by-nc`（非商业）；**年份/来源**：2016 / AEST（conference-paper）；**主题**：`maxwell_eddy_current_transformer`
- **PDF 指纹**：SHA-256 `7e2c09f0d60fc4c9b56581c089bdc4953f8cfba7bf595a70166947453e416619`（删除前 1,067,378 字节）；PDF 共 6 页，扫描 5 页（在 References 处停止）；`arxiv_id = null`
- **代表性原文片段（原样摘录）**：
  - p.1（`ac_resistance`）：`But the current distribution is usually complicated and unequal because of high working frequency and the proximity effect, resulting in high AC resistance [2].`
  - p.3（`simulation`）：`Figure 3 gives a case study of 2:1:1 centre-tapped transformer’s Finite Element Analysis results to verify the advantages of parallel winding arrangement method.`
  - p.3（`current_crowding`）：`As shown in Figure 3(b) and 3(d),the current density in common arrangement can achieve 6×107A/mm2 while less than 4×107A/mm2 in parallel winding arrangement, which verify the conclusion that parallel arrangement can reduce the winding’s current density in planar transformer.`
- **可能用途（PM-DOS 推断，非作者结论）**：可用于说明“并联/交错绕组布局影响电流分布与交流电阻”的 FEA 对照场景，并作为检查 PM-DOS 文档是否记录几何、激励与求解器设置的提示案例。
- **抽取瑕疵与低置信提示**：该片段中的 `6×107A/mm2` / `4×107A/mm2` 明显丢失了上标格式（原文可能为 `×10^7` 或其他量纲写法，单位也不一定是 A/mm² 的正确表达）；**不得直接引用该数值作为物理量**，必须核对原文图 3 的色标/坐标轴与单位。该文为 2016 年会议论文，片段选取不代表对其方法严谨性的背书。

## 3. 未能访问 / 下载失败 / 无可用片段（如实记录）

以下 4 项均出现在 manifest 的 `downloads.details[]` 与 `failures[]` 中，且对应临时文件均已删除：

| 尝试序号 | 候选 ID | 标题 | DOI | 失败阶段 | HTTP / 错误 | 删除文件字节 | 删除文件 SHA-256（前 16 位） |
|---:|---|---|---|---|---|---:|---|
| 1 | `W3124868365` | Copper Loss Reduction in Planar Transformer for LLC Resonant Converter Using Interleaved Winding | `10.14243/jsaem.28.128` | `parse_failed`（`no numeric/keyword snippets matched`） | HTTP 200，PDF 已下载 | 1,208,499 | `ed83847162ca20b6…` |
| 2 | `W4301185568` | AC Resistance and Leakage Inductance Estimation for Planar Transformers With Parallel-Connected Windings | `10.1109/tpel.2022.3203515` | `download_failed` | HTTP 403 | 93 | `0d3e98ca727fc120…` |
| 5 | `W2023900454` | Determination of Winding Losses of Low-Profile Planar-Type Transformer | `10.1051/jp4:1997149` | `download_failed` | HTTP 403 | 93 | `0d3e98ca727fc120…` |
| 7 | `W4415672364` | Vias Placement Strategy for High Power Transformers with Vertically Stacked PCBs | `10.1109/intelec63987.2025.11214764` | `download_failed` | HTTP 403 | 919 | `9e3f79e7be406f84…` |

- **尝试 1（J-STAGE PDF）**：URL `https://www.jstage.jst.go.jp/article/jsaem/28/2/28_128/_pdf`，HTTP 200，PDF 大小 1,208,499 字节，SHA-256 `ed83847162ca20b612140cc3c2219a1b02c7193973e43a9014c2f3022ebc2f5a`；PyMuPDF 能打开（6 页），但未产出任何满足“数字 + 关键词”的片段，按 `parse_failed` 拒绝。人工复核时重新下载到单独临时路径并核对了同一 SHA-256：PyMuPDF 抽取结果为乱码（自定义字体编码/非 Unicode 字形，夹有控制字符），英文标题与数字无法可靠还原，因此不是片段筛选器误删，而是该 PDF 的文本层对当前抽取方式不可用；复核用临时文件同样已删除（非 manifest 记录）。
- **尝试 2（HAL）**：`https://hal.science/hal-03835216v1/document` 返回 HTTP 403 + 93 字节 HTML（两个 HAL 403 响应体哈希相同），未得到 PDF。
- **尝试 5（HAL）**：`https://hal.science/jpa-00255096v1/file/ajp-jp4199707C149.pdf` 返回 HTTP 403 + 93 字节 HTML，未得到 PDF。
- **尝试 7（九州大学目录）**：`https://catalog.lib.kyushu-u.ac.jp/opac_download_md/7443576/7443576.pdf` 返回 HTTP 403 + 919 字节 HTML，未得到 PDF。
- **其余候选**：42 个去重候选中只有 8 个进入下载队列；其余 34 个因达到 4 篇上限而标记为 `not_attempted` 或因评分低于阈值标记为 `below_score_threshold`。其中包含与主题高度相关的条目（例如 `W7160849916` Xie 等 2026 MDPI `cc-by`、`W4318613411`、`W7214887010` 等），但本次**未尝试、未解析、无片段**，不能据此判断其可访问性或质量。
- **运行前轻量可达性探测（非 manifest 记录，仅供说明）**：脚本正式运行前的人工探测还观察到 IEEE TPEL 直链（如 `10.1109/tpel.2023.3244846`）返回 404、Wiley `10.1049/pel2.12261` 返回 403、Nature `s41598-022-24006-x` 返回 503；这些 URL 未被最终脚本下载，未计入本次清理统计，也不能作为稳定可访问性的结论。

## 4. 数据与清理核对

- **查询**：6 条，`status = OK` 6 条；原始返回 48 条（6 × 8），其中 OA 且有 `pdf_url` 的 43 条，按 DOI 去重后 42 个候选。
- **下载/解析**：
  - 下载尝试 8 次（`http_status = 200` 5 次，其中 4 次为有效 PDF、1 次为可打开但无可用片段的 PDF；`http_status = 403` 3 次）；
  - 解析成功 4 篇、输出 40 条片段；`parse_failed` 1 篇（无匹配片段）；`delete_failed` 0 篇。
- **清理**：8 个落盘文件全部删除并校验不存在（4 个成功解析的 PDF 16,040,338 字节 + 1 个解析失败 PDF 1,208,499 字节 + 3 个 403 响应体 1,105 字节 = **17,249,942 字节**）；外部临时目录 `%TEMP%\oa_pdfs_v013\` 当前为空目录，没有任何 PDF 留存。每个文件的完整 SHA-256/字节数在 manifest 的 `cleanup.files[]` 与 `downloads.details[]`；manifest 的 `cleanup.work_dir` 与 `cleanup.files[].path` 只保存 `<TEMP>/oa_pdfs_v013/...` 占位符（不保存本机绝对临时路径），`deleted`/`verified_absent`/`bytes`/`sha256` 字段保持不变。
- **片段统计**：40 条；长度 81–297 字符（均 ≤300）；均含阿拉伯数字；类别计数：`ac_resistance` 14、`winding_loss` 7、`frequency` 4、`current_crowding` 4、`eddy_proximity` 3、`simulation` 3、`experiment` 2、`table` 2、`via` 1；作者均 ≤6；全部 `pdf_deleted = true`、`interpretation_status = UNVERIFIED_SNIPPET_NOT_CURATED`。
- **测试**：`python -B -m unittest tests.test_oa_case_extraction -v` → **12 个测试全部通过**（含合成 PDF 的片段截断/页码/`References` 停止、JSONL schema、删除后 manifest 记录与占位符路径、全部下载失败与搜索失败分支、持久化产物只读 schema 与无绝对路径核对）；测试不联网。

## 5. 局限与使用边界

1. **仅为未整理的原始片段**：片段由启发式规则抽取，可能包含图注、表格截断、句子中间开始、缺失空格/上标、连字或 OCR/字体编码伪影。它们不是作者正式结论，也不能直接作为 PM-DOS 的模型输入、训练标签或设计规则。
2. **页码含义**：`page` 是 PDF 物理页序号（1 起始），与期刊印刷页码、论文内“p. x”可能不同；引用时应同时给出标题/DOI/章节或图表号。
3. **文本层与抽取覆盖**：PyMuPDF 对扫描件、自定义编码字体或复杂表格可能无可用文本；`References` 标题启发式可能提前停止或错过未识别标题；每篇最多 10 条、每段最多 4 个窗口意味着会遗漏部分数值。需要更完整数据时应人工回原文逐表整理，并另行记录整理状态。
4. **候选与许可证信息来自 OpenAlex**：年份、作者、许可证、PDF URL 可能存在索引错误或变更；`other-oa` 的具体条款未核验，`cc-by-nc` 仅限非商业使用。复用片段或链接前请查原文与出版方条款。
5. **清理路径为占位符**：manifest 不记录本机绝对临时路径；`cleanup.work_dir = "<TEMP>/oa_pdfs_v013"`，`cleanup.files[].path = "<TEMP>/oa_pdfs_v013/<filename>"`。清理审计以 `bytes`、`sha256`、`deleted`、`verified_absent` 为准；外部临时目录的实际位置由运行环境决定。
6. **无数据情形**：若未来重跑得到 0 篇成功解析，脚本会写出空的 `oa_case_extracts_v013.jsonl`、manifest `status = NO_DATA` 并记录失败原因；此时应明确说明“无数据”，不得补造片段。少于 `min_papers`（默认 2）篇时 manifest 为 `INSUFFICIENT_PAPERS`，`main()` 返回非零。
7. **不构成硬件结论**：本摘录仅用于文献线索与后续人工核对，不改变任何硬件状态；所有物理设计仍为 `NOT_RELEASED`。
