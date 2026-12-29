# 开放获取文献数值片段摘录 V0.1.7（OA benchmark snippets v017）

- **运行标识**：`retrieved_at = 2026-12-29T02:23:07+00:00`，`generated_at = 2026-12-29T02:23:59+00:00`（UTC，manifest 记录；查询时间 02:23:09–02:23:27 UTC，删除时间 02:23:33–02:23:59 UTC）
- **结果摘要**：OpenAlex **8/8** 个定向查询成功（7 个主题分组）；按 DOI/标题跨查询去重后 **60 个候选**（全部满足 `is_oa=true` 且有 OA `pdf_url`）；排除 12 个 v013/v014/v015 已处理 DOI/OpenAlex ID、8 个低于评分阈值，**40 个进入尝试队列**；实际下载尝试 **6 次，6 篇全部解析成功**（每篇 8 条片段，共 **48 条**）；本次正式运行无 403/404/429、无解析失败、无删除失败；全部 6 个 PDF（合计 **21,008,589 字节**，约 20.04 MiB）均已删除并校验不存在。`stop_reason = max_papers_reached`，其余 34 个队列候选 `not_attempted`。
- **数据文件**（本次新增，仅短片段与元数据，无 PDF/全文）：
  - `datasets/literature/oa_benchmark_extracts_v017.jsonl`（48 行，86,919 字节，SHA-256 `4146bbd10f231bb9dac4f1e7d3ebb47bba446c3a3c006c5b6a163bcbc64c8025`）
  - `datasets/literature/oa_benchmark_manifest_v017.json`（146,004 字节，SHA-256 `ba921a1298d9eacb84eccedb9383fe6d4026db58a8cd4a767d15dcf03bb78d92`）
- **脚本与测试**：
  - `scripts/extract_oa_benchmarks_v017.py`（复用/借鉴 v015 的 OpenAlex 查询、候选打分、OA PDF 下载解析、页短片段与清理清单逻辑；面向 V0.1.7：8 条定向查询、**逐行 `license` / `license_note` / `caution` / `warnings` / `publication_type` / `is_preprint` / `venue` / `arxiv_id`**（回应 V0.1.6 数据审计 F-01）、v013/v014/v015/v016 已处理 DOI 与 v013/v015 已处理 no-DOI OpenAlex ID 排除、OpenAlex 429/5xx 重试与 PDF 429/5xx 有界重试、记录重试事件与 HTTP 状态分布）
  - `tests/test_oa_benchmark_extraction_v017.py`（32 个离线测试，不联网；含合成 PDF/片段解析、JSONL schema（含新增 `license_note`/`caution`/`warnings`/preprint 字段）、清理删除清单、403/404/429 失败处理与离线 mock、持久化产物只读检查）
- **证据状态**：JSONL 每条记录的 `interpretation_status` 均为 `UNVERIFIED_SNIPPET_NOT_CURATED`、`status = "UNVERIFIED"`。**该 JSONL 是自动抽取的原文短片段数据，不是人工复核后的基准点，不是作者结论，不是设计规则，不得直接进入模型训练/校准或冒充 `curated_benchmark_points_v0xx.jsonl` 一类的整理基准**；任何后续整理都必须回原文核对单位、工况、公式/表格上下文与页码后再单独建表。

## 1. 方法

脚本：`scripts/extract_oa_benchmarks_v017.py`（仅使用 OpenAlex API；PyMuPDF 1.27.2.3 解析文本；未使用 arXiv API）。

1. **查询**（8 条，7 个主题分组；`GET https://api.openalex.org/works`，参数 `search=<query>`、`filter=is_oa:true`、`sort=relevance_score:desc`、`per-page=10`；查询间隔 1.0 s；429/5xx 时按 `Retry-After` 或 2/5/10 s 退避重试，最多 4 次；每次查询记录 `http_status`、`attempts` 与 `retry_events`）：

   | # | 查询 | 主题分组 | OpenAlex `count` | 返回 | OA 且有 `pdf_url` | 过滤掉 | 尝试次数 |
   |---:|---|---|---:|---:|---:|---:|---:|
   | 1 | `planar transformer loss measurement` | `planar_loss_measurement` | 24,166 | 10 | 7 | 3 | 1 |
   | 2 | `planar transformer AC resistance PCB winding` | `pcb_winding_ac_resistance` | 1,327 | 10 | 8 | 2 | 1 |
   | 3 | `matrix planar transformer LLC converter` | `matrix_planar_transformer` | 698 | 10 | 9 | 1 | 1 |
   | 4 | `PCB via current density thermal analysis` | `via_current_thermal` | 44,592 | 10 | 10 | 0 | 1 |
   | 5 | `planar transformer core loss ferrite` | `planar_core_loss` | 2,592 | 10 | 6 | 4 | 1 |
   | 6 | `planar transformer LLC resonant converter prototype` | `planar_llc_prototype` | 821 | 10 | 6 | 4 | 1 |
   | 7 | `foil winding loss Dowell measurement` | `foil_winding_loss` | 238 | 10 | 8 | 2 | 1 |
   | 8 | `via array current distribution resistance` | `via_current_thermal` | 525,419 | 10 | 10 | 0 | 1 |

   合计返回 80 条（`status = OK` 8 条，全部 HTTP 200，均无重试），其中 OA 且有 `pdf_url` 64 条，过滤 16 条（非 OA 或无 OA PDF URL）；按 DOI（无 DOI 时按规范化标题）跨查询去重（4 个候选命中多查询：`W190133032`、`W7214887010`、`W2798928133`、`W3209744748`）后得到 **60 个候选**。候选元数据（标题、作者≤6、年份、DOI、arXiv ID、OA URL、landing page、PDF URL、许可证、许可证说明、caution、warnings、公开类型、preprint 标志、venue、来源、主题、评分及理由）完整写入 manifest 的 `candidates`。
2. **严格候选过滤**：仅当 `open_access.is_oa == true`，且 `best_oa_location`、某个 `locations[]`（`is_oa == true`）或 `primary_location`（`is_oa == true`）提供非空 `pdf_url` 时才进入候选；非 OA location 上的 PDF 链接一律不用。
3. **v013/v014/v015/v016 已处理 DOI 与 v013/v015 已处理 OpenAlex ID 排除**（`load_prior_exclusions`，可用 `--ignore-prior-exclusions` 关闭；实际排除 **12 个**，均保留在 manifest 的 `excluded_known_candidates` 与 `candidates[].disposition = "excluded_prior_version"`）：

   | 候选 ID | DOI | 排除原因 |
   |---|---|---|
   | `W7160849916` | `10.3390/electronics15102032` | 已在 `curated_benchmark_points_v014.jsonl` 人工整理（Xie 2026） |
   | `W2946025058` | `10.1109/tpel.2019.2915029` | 已在 v014 curated 列表中（重复 DOI 组，优先标 v014） |
   | `W4206739476` | `10.1109/ojpel.2021.3137016` | 已在 `oa_case_extracts_v013.jsonl` 抽取 |
   | `W4396593717` | `10.1109/apec48139.2024.10509410` | 已在 `oa_case_extracts_v013.jsonl` 抽取 |
   | `W4301185568` | `10.1109/tpel.2022.3203515` | v013 已尝试，`attempted_download_failed`（HAL 403） |
   | `W7214887010` | `10.24295/cpsstpea.2026.00017` | 已在 `curated_benchmark_points_v015.jsonl` 人工整理（Li 2026） |
   | `W7166848645` | `10.18618/rep.e202623` | 已在 `curated_benchmark_points_v015.jsonl` 人工整理（Souza 2026） |
   | `W7141740563` | `10.3390/electronics15071394` | 已在 `curated_benchmark_points_v015.jsonl` 人工整理 |
   | `W4384916748` | `10.25103/jestr.163.16` | 已在 `oa_benchmark_extracts_v015.jsonl` 抽取（Venugopal 2023） |
   | `W7251128378` | `10.5281/zenodo.25153994` | 已在 `oa_benchmark_extracts_v015.jsonl` 抽取（Zenodo 预印本） |
   | `W7161816732` | `10.1109/apec51134.2026.11516811` | v015 已尝试，`download_failed`（TechRxiv 403） |
   | `W4385627597` | `10.1109/access.2023.3303207` | v015 已尝试，`download_failed`（IEEE 直链 404） |

   （排除表按 `load_prior_exclusions` 的 setdefault 优先顺序显示原因；`W2946025058` 也出现在 `curated_benchmark_points_v014.jsonl` 的重复 DOI 组中。）
4. **评分与尝试顺序**：按标题+摘要关键词加权评分（沿用 v015 规则并新增 `matrix` +3）：平面变压器/平面磁件 +6，绕组损耗/AC 电阻/磁芯损耗 +5，Dowell/Ferreira +4，涡流/邻近效应 +4，电流分布 +4，过孔 +4，热模型 +3，漏感 +3，LLC/谐振 +2，矩阵 +3，PCB +2，交错/并联 +3，FEA/仿真 +2，样机/实测 +2，损耗降低 +2，`loss` +1，许可证 +1（CC-BY 系再 +1），期刊/会议论文 +1；对电机/生物/无线供电/扬声器/超导/天线/电镀/LLM 基准/罗氏线圈/电迁移/光反应器/无损检测/荣誉学位论文等无关命中扣分，并保留 v015 对电机、电化学等的扣分。仅尝试评分 ≥ 6.0 的候选；按主题分组、组内按评分降序，轮询各主题生成队列。本次 8 个候选低于阈值（`below_score_threshold`，评分 ≤5.0，未下载），40 个进入队列；按队列顺序前 6 次尝试全部成功即达到 6 篇上限（`stop_reason = max_papers_reached`，`max_download_attempts = 18` 未用尽）。**未尝试（`not_attempted`，34 个）不等于不可用**。
5. **下载与哈希**：PDF 流式下载到外部临时目录 `%TEMP%\oa_pdfs_v017\`（manifest 仅记占位符 `<TEMP>/oa_pdfs_v017`，不记本机绝对路径；文件名 `<OpenAlex ID>.pdf`）；对落盘文件计算 SHA-256 与字节数并检查是否以 `%PDF-` 开头；非 200 响应（如 403/404/429 HTML）也会落盘（≤1 MiB）、记录、哈希后删除。对 HTTP 429/5xx 与传输异常做最多 2 次（1 次重试，`Retry-After` 或指数退避）的有界重试，重试事件写入 `downloads.details[].download_retry_events`。仓库内不保存 PDF。本次正式运行 6/6 下载均为 HTTP 200 且一次成功（`download_attempts = 1`，无重试事件）。
6. **文本抽取与短片段**：PyMuPDF 读取页文本块，块内空白归一化、断词连字符合并；遇到 `References` / `Bibliography` 标题即停止扫描；按句子/≤300 字符窗口切分（单条硬上限 **300 字符**，超长截断加 `...`）。仅保留“含阿拉伯数字 + 命中强关键词类别”的片段。类别（优先级顺序）为 `ac_resistance`、`core_loss`、`dowell`、`winding_loss`、`current_crowding`、`via`、`thermal`、`eddy_proximity`、`llc_resonant`、`leakage_inductance`、`frequency`、`table`、`simulation`、`experiment`、`geometry`（`geometry` 单独不算强关键词）。先按类别覆盖各取 1 条最佳，再按启发式分数（类别数、数字/单位密度等）补足，每篇最多 **8 条**，最后按物理页序输出。
7. **页码与文本层诊断**：`page` 为 1 起始的 **PDF 物理页序号**（非期刊印刷页码），最多扫描前 60 页；每篇另记 `pages_scanned`、`pages_with_text`、`stopped_at_references`。若 `pages_with_text = 0` 则记 `no extractable text layer`，与“有文本层但无匹配片段（`no numeric/keyword snippets matched`）”区分开。
8. **清理**：无论下载/解析成功与否，每次尝试后立即删除落盘文件；manifest 的 `cleanup.files[]` 记录每次尝试的 `attempt_index`、`candidate_id`、`filename`、占位符 `path`（`<TEMP>/oa_pdfs_v017/<filename>`）、`bytes`、`sha256`、`existed_before_delete`、`deleted`、`verified_absent`、`deleted_at`、`error`；运行结束再列 `remaining_files_in_work_dir` 并给出 `verified_absent_after_run`。本次 `remaining_files_in_work_dir = []`、`all_files_verified_absent = true`、`verified_absent_after_run = true`、`deleted_file_count = 6`、`total_bytes_deleted = 21,008,589`。
9. **持久化与 F-01 修复**：`oa_benchmark_extracts_v017.jsonl` 每行固定 **30 个字段**：`record_id, source_type, status, title, authors, year, doi, arxiv_id, openalex_id, openalex_url, oa_url, pdf_url, venue, license, license_note, publication_type, is_preprint, warnings, caution, page, keyword, quote, quote_char_count, pdf_sha256, pdf_bytes, pdf_deleted, retrieved_at, interpretation_status, usage, doc_ref`。相对 v015 的 23 字段新增 `arxiv_id, venue, license_note, publication_type, is_preprint, warnings, caution`：
   - `license`：OpenAlex OA location 的 `license` 原值（未给出则显式 `null`），**仅元数据照录，未独立法务核验**。
   - `license_note`：按许可证/类型生成的处理说明（如 CC-BY 署名要求；`cc-by-nc-nd` 非商业/禁止演绎、不得再分发；`null` 时按 metadata-only 处理；`other-oa` 条款未明；预印本未经同行评审等）。
   - `caution`：逐行风险提示——固定以“UNVERIFIED raw snippet, not a curated benchmark: verify units, operating conditions and page context…”开头，并按来源追加“无许可/metadata-only”“NC/ND 限制不得再分发”“other-oa 条款未核实”“预印本非同行评审、低证据等级”等句子。
   - `warnings`：机器可读告警码列表（可为空），当前码包括 `license_missing_openalex_metadata_only`、`license_restricted_cc_by_nc_nd`、`license_restricted_cc_by_sa` 等 `license_restricted_*`、`license_other_oa_terms_unverified`、`license_terms_unverified`、`preprint_not_peer_reviewed`。
   - `publication_type`：OpenAlex `type` 原值（article / conference-paper / preprint / dissertation 等）；`is_preprint`：布尔值，由 OpenAlex `type == "preprint"`、arXiv ID、venue 或 URL 的 arXiv/TechRxiv/Zenodo/Preprints/SSRN 等主机线索启发式判定；`arxiv_id`、`venue` 保留以便回查。
   - manifest 的 `papers[]` 同步携带 `license_note, caution, warnings, publication_type, is_preprint, venue, arxiv_id`，`failures[]` 也携带 `license, publication_type, is_preprint`。
   - 本批 48 行的实际分布：`license` 为 `cc-by` 24 行（3 篇）、`cc-by-nc-nd` 8 行（1 篇，`warnings = ["license_restricted_cc_by_nc_nd"]`）、`null` 16 行（2 篇，`warnings = ["license_missing_openalex_metadata_only"]`）；无预印本（`is_preprint = false` 48/48；预印本告警路径仅由离线测试覆盖，见 §5/§6）。

## 2. 实际选中的论文（6 篇，每篇 8 条片段）

许可证取自 OpenAlex 的 OA location 字段（未单独做法务核验）。所有 PDF 已在扫描后删除，下表字节数与 SHA-256 为删除前计算值；最终落地 URL 来自 `downloads.details[].final_url`。`license_note`/`caution` 写入 JSONL 每行与 manifest `papers[]`。

| # | OpenAlex ID | 标题 / 年份 / 来源 | DOI | 许可证（OpenAlex） | warnings | PDF 字节数 | 页数（总/扫描/有文本） | 片段数 |
|---|---|---|---|---|---|---:|---|---:|
| 1 | `W4297006795` | The Modeling and Simplification of a Thermal Model of a Planar Transformer Based on Internal Power Loss (2022), *Sustainability* | `10.3390/su141911915` | `cc-by` | `[]` | 5,657,105 | 20 / 19 / 19 | 8 |
| 2 | `W3049590271` | A Review and Comparison of Solid, Multi-Strands and Litz Style PCB Winding (2020), *Electronics* | `10.3390/electronics9081324` | `cc-by` | `[]` | 3,385,495 | 20 / 18 / 18 | 8 |
| 3 | `W7133880541` | A Single-Stage Three-Phase AC-DC LLC Resonant Converter with Planar Magnetics and Trajectory-Based PFM Control (2026), *Electronics* | `10.3390/electronics15051095` | `cc-by` | `[]` | 7,575,330 | 30 / 29 / 29 | 8 |
| 4 | `W4414859081` | Evaluating Joule Heating Effects and Electrical Current Flow Through Copper Layers Inside PCB Using Finite Element Analysis (2025), *Buletinul Institutului Politehnic din Iaşi, Secţia Construcţii de maşini* | `10.2478/bipcm-2025-0014` | `cc-by-nc-nd` | `["license_restricted_cc_by_nc_nd"]` | 1,121,063 | 15 / 14 / 14 | 8 |
| 5 | `W4318613411` | Investigation on Losses with Various Emerging Core and Winding Materials in a High Frequency Planar Transformer (2023), *Periodica Polytechnica Electrical Engineering and Computer Science* | `10.3311/ppee.21054` | `null`（OpenAlex 未给出） | `["license_missing_openalex_metadata_only"]` | 2,277,671 | 10 / 9 / 9 | 8 |
| 6 | `W2034564882` | LLC Resonant Converter Using A Novel Planar Transformer (2011), *The Transactions of the Korean Institute of Power Electronics* | `10.6113/tkpe.2011.16.6.627` | `null`（OpenAlex 未给出） | `["license_missing_openalex_metadata_only"]` | 991,925 | 11 / 11 / 11 | 8 |

**与 V0.1.5 候选的衔接**：`W4318613411`（v015 队列 score 20）和 `W2034564882`（v015 队列 score 14）均在 `oa_benchmark_manifest_v015.json` 中为 `not_attempted`；本批实际下载并成功解析，验证了这两个 v015 未尝试候选的 OA PDF 可访问（解析质量见 §2.5/§2.6 的如实说明）。

### 2.1 W4297006795 — The Modeling and Simplification of a Thermal Model of a Planar Transformer Based on Internal Power Loss

- **作者（≤6）**：Zhan Shen, Bingxin Xu, Chenglei Liu, Cungang Hu, Liu Bi, Zhike Xu；**主题/查询**：`planar_loss_measurement` / `planar transformer loss measurement`；**类型**：article；**评分** 19.0（`+6:planar +4:eddy_proximity +3:thermal +2:experiment +1:loss +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.mdpi.com/2071-1050/14/19/11915/pdf?version=1663767965`（最终落地 `https://mdpi-res.com/d_attachment/sustainability/sustainability-14-11915/article_deploy/sustainability-14-11915.pdf?version=1663767965`）；landing `https://doi.org/10.3390/su141911915`。
- **许可与 caution**：`license = cc-by`；`license_note`：OpenAlex license 'cc-by'，需署名；仅保存元数据与 ≤300 字符短引文，不保留全文/PDF，条款未独立核验。`caution` 仅含通用“UNVERIFIED raw snippet, not a curated benchmark…”提示，`warnings = []`。
- **PDF 指纹**：SHA-256 `f71470b870f80f6128d04f29a15d30a718481839b1484d4e11a8e41230ebe2c7`（删除前 5,657,105 字节，`application/pdf`）；共 20 页，扫描 19 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.4（`ac_resistance`，161 字符）：`The ac resistance is calculated by the classical Dowell’s equation [35] considering both the impact of the skin and proximity effect in the high-frequency range:`
  - p.9（`core_loss`，214 字符）：`The plane transformer model is shown in Figure 1, and the power loss of each component is calculated by the winding and core loss equations, as shown in Table 3. The total loss of the plane transformer is 1.6004 W.`
  - p.10（`core_loss`，232 字符）：`The transformer normally operates at fs = 1 MHz, the core cross-section area Ae is 141 mm2, the primary winding turns Np = 3, and the testing input voltage of the transformer is 123 V, so the total core loss is calculated as 1.08 w.`
  - p.10（`winding_loss`，295 字符，截断）：`In the simulation, when the ambient temperature is set at 23.4 ◦C and 50 ◦C, the thermal simulation of the original complex planar transformer is obtained by setting the losses of each component, as shown in Table 3. All the material and structure details of the windings, insulation, and air...`
  - p.16（`thermal`，165 字符）：`Experimental measurements are carried out on the MHz prototype to compare with thermal simulation and theoretical calculation and verify the simpliﬁed model [15,16].`
- **可能用途（PM-DOS 推断，非作者结论）**：**本批最值得优先人工核对的定量候选之一**。p.9–p.10 给出一个 **1 MHz 平面变压器** 的损耗/热模型算例：总损耗 1.6004 W、磁芯损耗 1.08 W、磁芯截面积 141 mm²、原边 3 匝、测试输入电压 123 V、环境温度 23.4 °C 与 50 °C 的热仿真，以及 p.16 的 MHz 样机热实验对照线索；可与 PM-DOS 的 `analytical/thermal.py`、损耗预算与热模型验证需求衔接，也可补 v016 curated 中 Prakash 2026（6 kW/615 kHz 仿真 12.2 W 副边损耗）和 Souza 2026（实测 65.2 °C）之外的 MHz/小功率算例。
- **抽取瑕疵/核对提示**：1.6004 W 是“由绕组和磁芯损耗方程计算的损耗”进而用于热仿真的**模型值**（p.9 原文 “is calculated by … equations, as shown in Table 3”），不是直接实测总损耗；核心表 3 的具体分项未抽到；p.10 写 `1.08 w`（小写 w）与 `◦C` 排版字符；p.10 片段在 295 字符处截断（`All the material and structure details…` 之后缺失）；“plane transformer”为原文/文本层用词；需回原文核对铁氧体材料牌号、磁芯型号、绕组层数/铜厚、风冷/自然对流与边界条件、123 V 是测试电压还是工况电压，以及热模型简化前后误差。

### 2.2 W3049590271 — A Review and Comparison of Solid, Multi-Strands and Litz Style PCB Winding

- **作者（≤6）**：Minh Huy Nguyen, Handy Fortin Blanchette；**主题/查询**：`pcb_winding_ac_resistance` / `planar transformer AC resistance PCB winding`；**类型**：article；**评分** 23.0（`+6:planar +5:ac_resistance +4:current_distribution +2:pcb +2:simulation +1:loss +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.mdpi.com/2079-9292/9/8/1324/pdf?version=1597720081`（最终落地 `https://mdpi-res.com/d_attachment/electronics/electronics-09-01324/article_deploy/electronics-09-01324-v3.pdf?version=1597720081`）；landing `https://doi.org/10.3390/electronics9081324`。
- **许可与 caution**：`license = cc-by`，`license_note`/`caution` 同 §2.1 的 CC-BY 通用口径，`warnings = []`。
- **PDF 指纹**：SHA-256 `e035d081d9ca5b7a0204e528a6eb66a7bbacb3cdec76c1e5b3d38bd120fa04e3`（删除前 3,385,495 字节，`application/pdf`）；共 20 页，扫描 18 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.1（`winding_loss`，226 字符）：`In addition, at high frequency, the skin and proximity effect become serious and winding losses account for a large portion of the total loss of a planar transformer, up to 80% in the transformer with EI64 core at 100 kHz [2].`
  - p.5（`via`，298 字符，截断）：`After that, the strands’ positions are gradually changed from the bottom to top layer and from the topmost to the bottommost side thanks to the use of two-layer PCB and vias as in Figure 4. By doing that, Litz style PCB has haft number of strands compared to two-layer multi-strands PCB with the...`
  - p.10（`ac_resistance`，210 字符）：`For solid and multi-strands winding with the same cross-sectional area, as in PCB 10 and 11, the improvement in skin ratio and skin resistance is negligible, the difference is about 5–8% at 500 kHz and 700 kHz.`
  - p.11（`ac_resistance`，147 字符）：`At 500 kHz, these values are Rskin_5 mm = 32.5 mΩand Rproximity_5 mm = 34 mΩ, the contribution of proximity resistance is equal to skin resistance.`
  - p.13（`ac_resistance`，109 字符）：`PCB 5 with track width 5 mm has the highest AC resistance because it is mostly inﬂuenced by proximity effect.`
- **可能用途（PM-DOS 推断，非作者结论）**：**本批最值得优先人工核对的 PCB 绕组 AC 电阻候选**。对象直接是平面变压器 PCB 绕组的 **solid / multi-strands / Litz-style** 对比（含双面板+过孔换层实现 Litz-style 的思路）；p.11 给出 500 kHz 下 `Rskin_5 mm = 32.5 mΩ`、`Rproximity_5 mm = 34 mΩ`（邻近电阻与集肤电阻相当），p.10 给出同截面积 solid vs multi-strands 在 500/700 kHz 差异约 5–8%，p.13 指出 5 mm 线宽 PCB 5 因邻近效应 AC 电阻最高；p.1 还给出“EI64 磁芯 100 kHz 平面变压器中绕组损耗可占总损耗 80%”的文献引用句。可作为 PM-DOS 2-D 箔/PCB 走线 AC 电阻研究中“邻近效应占主导、宽走线未必更好”的候选对照（与 v014/v015 中 400 kHz 多层交错 F_R 结果互为印证线索，但需核工况）。
- **抽取瑕疵/核对提示**：`Rskin_5 mm` / `Rproximity_5 mm` 属于哪一块 PCB（p.11 上文为 Case Study 2）、是仿真还是实测分解值、绕组并绕/层数/铜厚/激励电流、温度均需回原文 Table 3、Figure 11 与上下文核对（本批片段未含表体）；`mΩand` 缺空格、`inﬂuenced` 为连字；`haft` 疑为 `half` 的原文/OCR 瑕疵；p.5 片段在 298 字符处截断；80% 是引用文献 [2] 的数值而非本文新测量；p.11、p.13 的 `table` 片段仅抽到方法叙述与图表指引，不含表体数值。

### 2.3 W7133880541 — A Single-Stage Three-Phase AC-DC LLC Resonant Converter with Planar Magnetics and Trajectory-Based PFM Control

- **作者（≤6）**：Qichen Liu, Zhengquan Zhang；**主题/查询**：`matrix_planar_transformer` / `matrix planar transformer LLC converter`；**类型**：article（2026）；**评分** 19.0（`+6:planar +2:llc_resonant +3:matrix +3:parallel_or_interleaved +2:experiment +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.mdpi.com/2079-9292/15/5/1095/pdf?version=1772724279`（最终落地 `https://mdpi-res.com/d_attachment/electronics/electronics-15-01095/article_deploy/electronics-15-01095-v2.pdf?version=1772898593`）；landing `https://doi.org/10.3390/electronics15051095`。
- **许可与 caution**：`license = cc-by`，`license_note`/`caution` 同 §2.1 的 CC-BY 通用口径，`warnings = []`。
- **PDF 指纹**：SHA-256 `c60a9cf6a866682233b9b35f3f753af55e588e9a2488a169d697b84e364f3c66`（删除前 7,575,330 字节，`application/pdf`）；共 30 页，扫描 29 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.16（`ac_resistance`，194 字符）：`Thanks to this minimized equivalent series resistance (ESR) structure, the measured physical component quality factor (QL) of the fabricated planar inductor reaches approximately 120 at 500 kHz.`
  - p.16（`llc_resonant`，168 字符）：`Resonant frequency 500 kHz Resonant inductance 12.82 µH Magnetizing inductance 38.46 µH Resonant capacitance 7.9 nF Transformer turns ratio 1:1 Tank quality factor 1.42`
  - p.17（`ac_resistance`，211 字符）：`The simulation parameters are as follows: the input three-phase voltage is 100 V/50 Hz, the output DC voltage is set to 130 V, the load is set to 35 Ω, and the resonant parameters are as designed in Section 3.2.`
  - p.24（`winding_loss`，83 字符）：`The average output power is approximately 500 W, with a measured efficiency of 97%.`
- **可能用途（PM-DOS 推断，非作者结论）**：面向 **LLC 谐振变换器 + 平面磁件样机** 的候选线索：500 kHz 谐振频率、Lr 12.82 µH、Lm 38.46 µH、Cr 7.9 nF、匝比 1:1、谐振腔 Q=1.42，以及“制备的平面电感实测品质因数 QL 在 500 kHz 约 120”“平均输出约 500 W、实测效率 97%”的实验陈述；可作为 LLC 谐振参数设计/平面电感 Q 值对照候选。
- **抽取瑕疵/核对提示**：标题是“单级三相 AC-DC LLC + 平面磁件”，**并未在标题中自称 matrix planar transformer**；其 `matrix` 评分来自 OpenAlex 摘要文本命中，本批 8 条片段**不含矩阵变压器结构/损耗分布证据**，不要把它当作 matrix 拓扑基准；p.16 的 Lr/Lm/Cr/Q 为设计参数表片段（无表题），p.24 的“97%”是整机效率而非平面磁件效率；p.24 `via` 片段（`...suppressed to within 3.31% via the proposed trajectory-based PFM control...`）是英文介词 `via` 被 `via` 正则误标，与过孔无关；p.16 的 `measured capacitance approximately 7.9 nF` 是电容实测，未说明薄膜电容型号；需核对样机负载、输入电压范围、磁性元件明细（磁芯/匝数/PCB 层数/铜厚）及效率测量方法。

### 2.4 W4414859081 — Evaluating Joule Heating Effects and Electrical Current Flow Through Copper Layers Inside PCB Using Finite Element Analysis

- **作者（≤6）**：George-Gabriel Chiriac, Georgiana Prodan-Chiriac, Cătălin Gabriel Dumitraş, Dragoş-Florin Chitariu, Neculai-Eduard Bumbu, Lucian Oancea；**主题/查询**：`via_current_thermal` / `PCB via current density thermal analysis`；**类型**：article；**评分** 18.0（`+4:current_distribution +4:via +3:thermal +2:pcb +2:simulation +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://reference-global.com/download/article/10.2478/bipcm-2025-0014.pdf`（最终落地同 URL）；landing `https://doi.org/10.2478/bipcm-2025-0014`。
- **许可与 caution**：`license = cc-by-nc-nd`；`license_note`：OpenAlex license 'cc-by-nc-nd'，**非商业、禁止演绎**，需要署名；仅元数据与 ≤300 字符短引文，不保留全文/PDF，**不得再分发**；`warnings = ["license_restricted_cc_by_nc_nd"]`；`caution` 在通用提示外追加“License cc-by-nc-nd restricts reuse (non-commercial, no-derivatives): short quote and metadata only; do not redistribute.”
- **PDF 指纹**：SHA-256 `24f16b66291dbd9ed19a3fb3f4b34d7257ef515c351ab2e5de30e2b71932fee7`（删除前 1,121,063 字节，`binary/octet-stream`）；共 15 页，扫描 14 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.1（`current_crowding`，228 字符）：`This study utilizes Finite Element Analysis (FEA) with Siemens Simcenter FLOEFD to simulate current distribution, the Joule heating effect, and thermal behavior in a simplified 4-layer PCB CAD model subjected to a 7A DC current.`
  - p.2（`current_crowding`，221 字符）：`Re-simulation of the optimized model showed an increase in maximum temperature by about 8°C (a ~10% relative increase) and a ~6% rise in total dissipated power, attributed to higher current density in the remaining paths.`
  - p.6（`via`，155 字符）：`The dimensions of the vias are the used usually found in the electronic components, with the exterior diameter of 0.35 mm and the inner diameter of 0.3 mm.`
  - p.11（`thermal`，154 字符）：`The copper components have at the end of the simulation, a temperature between 82.6°C and 101.2°C, so a increase in temperature between 62.6°C and 81.2°C.`
  - p.13（`via`，96 字符）：`observed that the increase in maximum temperature is almost 8°C for both copper layers and vias.`
- **可能用途（PM-DOS 推断，非作者结论）**：面向“**PCB 铜层/过孔直流焦耳热与电流密度**”的 FEA 线索：4 层 PCB、7 A DC、热过孔外径 0.35 mm/内径 0.3 mm；优化（减少铜体积）后最高温度升高约 8 °C（约 10%）、总耗散功率升高约 6%（归因于剩余路径电流密度升高）；铜部件仿真终温 82.6–101.2 °C（相对温升 62.6–81.2 °C）。仅可作**通用 PCB 铜层/过孔热**辅助对照（非平面变压器绕组），且 `cc-by-nc-nd` 限制衍生使用。
- **抽取瑕疵/核对提示**：p.1 片段 01 是论文标题/作者页眉（非数值结论），提示 `simulation` 类别可能命中文题页；环境温度/边界条件（由 82.6−62.6=20 °C 推得温升基准，但片段未直说）、优化前后铜体积比例（Table 2 未抽到）、网格数量收敛曲线、FR4 导热参数与铝壳边界均需回原文核对；`the used usually found`、`a increase` 为原文语法瑕疵；这是通用多层 PCB CAD 简化模型，不是平面变压器过孔实测；不得据 8 °C 片段直接外推高频交流过孔行为。

### 2.5 W4318613411 — Investigation on Losses with Various Emerging Core and Winding Materials in a High Frequency Planar Transformer

- **作者（≤6）**：Arya Venugopal, Femi Robert；**主题/查询**：`planar_core_loss` / `planar transformer core loss ferrite`；**类型**：article；**评分** 20.0（`+6:planar +5:winding_loss +5:core_loss +2:simulation +1:loss +1:article_or_conference`）。本候选在 v015 manifest 中为 `not_attempted`（score 20）。
- **链接**：OpenAlex OA/PDF URL `https://pp.bme.hu/eecs/article/download/21054/9668`（最终落地同 URL）；landing `https://doi.org/10.3311/ppee.21054`。
- **许可与 caution**：`license = null`（OpenAlex 未给出许可证）；按 **metadata-only** 处理，`license_note`：不得再分发，仅短引文/链接/哈希；`warnings = ["license_missing_openalex_metadata_only"]`；`caution` 追加“No license reported by OpenAlex (null): publisher terms unverified; metadata-only, do not redistribute.”
- **PDF 指纹**：SHA-256 `cd6a0bb44d5cc7e27e6d065879482f72f6dfc7d271113a2f257b29cd112798cb`（删除前 2,277,671 字节，`application/pdf`）；共 10 页，扫描 9 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.6（`core_loss`，134 字符）：`To validate the analytical core loss results obtained in Table 8, FEM simulations were done to determine power losses in core in W/m3.`
  - p.6（`core_loss`，171 字符）：`These were multiplied with the volume of the PT core simulated (which was found to be 21.38 cm3) to obtain the final simulated core loss values in Watts, given in Table 9.`
  - p.7（`winding_loss`，157 字符）：`A working temperature of 125 °C was chosen to obtain the winding losses towards the extreme high end of possible temperature range of a medium power PT [25].`
  - p.7（`winding_loss`，167 字符）：`From the results of Table 10, it is seen that for the 2-kW PT simulated, winding losses are very less with all the five winding materials analyzed, and among them, CNT...`
- **可能用途（PM-DOS 推断，非作者结论）**：**高频平面变压器磁芯损耗/材料对照候选**（与同作者 v015 已抽取的 `W4384916748` 同属 2 kW / 100 kHz 平面变压器研究线）：解析磁芯损耗（Table 8）与 FEM 体损耗密度×磁芯体积 21.38 cm³（Table 9）互验；125 °C 下 5 种绕组材料（含 CNT）的 2 kW 平面变压器绕组损耗比较（Table 10）；可与 PM-DOS 的 Steinmetz/磁芯损耗与绕组材料假设衔接。
- **抽取瑕疵/核对提示**：Table 8/9/10 的**具体数值本批未抽到**（只抽到表题/方法句），若要入基准需重新获取 PDF 并定位表格；p.7 片段在 `among them, CNT...` 处截断，无法得知 CNT 是表现最好还是最差；`W/m3`、`cm3` 为文本层平写（缺上标）；125 °C 是作者为“中功率 PT 可能温度范围高端”设定的绕组温度假设；`license = null`，仅可 metadata-only 引用，不得再分发原文。

### 2.6 W2034564882 — LLC Resonant Converter Using A Novel Planar Transformer

- **作者（≤6）**：Seungmin Lee, Young-Jae Noh, Cheol-Ha Kang, Sang-Ho Jang, Eun-Soo Kim, Bong-Gun Chung；**主题/查询**：`planar_llc_prototype` / `planar transformer LLC resonant converter prototype`；**类型**：article；**评分** 14.0（`+6:planar +3:leakage +2:llc_resonant +2:experiment +1:article_or_conference`）。本候选在 v015 manifest 中为 `not_attempted`（score 14）。
- **链接**：OpenAlex OA/PDF URL `https://koreascience.or.kr/article/JAKO201110334672348.pdf`（最终落地同 URL）；landing `https://doi.org/10.6113/tkpe.2011.16.6.627`。
- **许可与 caution**：`license = null`（OpenAlex 未给出许可证）；按 **metadata-only** 处理，`warnings = ["license_missing_openalex_metadata_only"]`，`license_note`/`caution` 同 §2.5 的无许可口径；**不得再分发**。
- **PDF 指纹**：SHA-256 `d84064fe0a637be9715844e003d7ad3003986334d441363e543b0dcc0c10ce6b`（删除前 991,925 字节，`application/pdf;charset=UTF-8`）；共 11 页，扫描 11 页，**`stopped_at_references = false`**（未识别到 References 标题）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.1（`experiment`，96 字符）：`Modeling and analysis of a novel planar transformer are discussed in detail and a prototype 200W`
  - p.1（`llc_resonant`，279 字符，韩文原文）：`하지만평면변압기를적용한LLC 공진컨버터는1차측 권선과2차측권선이기존변압기에비해매우밀착되 어있는구조를가지기때문에누설자속이적어높은 결합계수를가지게된다. 따라서원하는공진특성을 얻기위해서그림1과같이외부에별도의인덕터를 사용하지만별도의인덕터사용에따라부피증가와단 가증가와같은문제점을갖는다. 이러한문제점을개 선하고자그림2와같이변압기(TR)와공진을위한 인덕터(Lr)가하나로결합되어있는코어형상을가지 는새로운평면변압기를제안하였다.[5] 새로운코어형 상을갖는제안된평면변압기를200W LLC 공진컨버 터에적용, 실험하였다.`
  - p.4（`experiment`，42 字符）：`7 Winding method for parameter measurement`
  - p.10（`winding_loss`，51 字符）：`20 Efficiency of each load condition for 360Vdc and`
  - p.11（`llc_resonant`，152 字符，**参考文献泄漏**）：`Sasagawa, "1MHz-lkW LLC Resonant Converter with Integrated Magnetics", IEEE PESC 2007, pp955-961, 2007 [3] Yan Liang, Wenduo Liu, Bing Lu, J.D. van Wyk,`
  - p.11（`llc_resonant`，225 字符，**参考文献泄漏**）：`“Design of Integrated Passive Component for a 1MHz 1kW Half-bridge LLC Resonant Converter“, IEEE IAS 2005, pp.2223-2228, 2005 [4] Ionel Jitaru, "High Power Planar Transformer", Rompower Inc., Patent No : US6,211,767 B1, 2001.`
- **可能用途（PM-DOS 推断，非作者结论）**：线索价值有限：从 p.1 片段可知是 **200 W LLC 谐振变换器 + 集成谐振电感的新型平面变压器**（韩文，提到原副边紧耦合导致漏感小、需额外谐振电感，因而提出将变压器与谐振电感合并的磁芯结构，并仿真/实验），p.10 提到 360 Vdc 各负载效率、p.4 提到参数测量绕组接法。若需使用，须找英文版/译文并重新按正确参考文献标题抽取；**不建议直接基于本批 8 条片段做人工 curation**。
- **抽取瑕疵/核对提示**：**本批质量最差的一篇**：① 第 11 页是参考文献页，但 `References` 标题未被识别（韩文期刊可能用 `참고문헌` 或英文标题被排版拆分），`stopped_at_references = false`，2 条片段（-07、-08）是参考文献条目而非论文正文；② 正文主体为韩文，按英文关键词/数字规则只能抽到韩文句（-02）和少量英文图表标题/半句，无法据片段判断内容；③ p.1 `a prototype 200W` 在句中被截断，p.10 `Efficiency of each load condition for 360Vdc and` 缺少后续数值；④ `kW` 被文本层写成 `lkW`。该篇反映的抽取器局限见 §6。

## 3. 失败、不可达与未尝试记录（如实列出）

### 3.1 下载失败（manifest `failures[]` / `downloads.details[]`：0 项）

- **本次正式运行没有下载失败**：6 次尝试均 HTTP 200、正文以 `%PDF-` 开头且成功解析；`downloads.failed = 0`，`http_status_counts = {"200": 6}`；6 次下载均 `download_attempts = 1`、无重试事件。无 403、无 404、无 429 发生在正式运行中（未隐瞒；确实没遇到）。
- **429/403/404 处理仅通过离线 mock 测试验证**：`tests/test_oa_benchmark_extraction_v017.py::TestRetryAndHttpFailures` 用 mock 的 `requests.get` 验证了 OpenAlex 查询 429→429→200 重试并记录 `retry_events`、全部 429 记 `FAILED` 且 `http_status=429`；PDF 429→200 重试成功、403/404 不重试并落盘/哈希、429 重试耗尽后记录最后状态与最终响应体 hash；200 HTML 不重试。**离线测试只证明代码分支行为，不等于真实站点遇到过这些响应。**

### 3.2 解析/文本层/删除失败

- `parse_failed = 0`、`no_text_layer = 0`、`no_matching_snippets = 0`、`delete_failed = 0`；6 篇下载成功的 PDF 均抽到 8 条片段（`pages_with_text` 分别为 19、18、29、14、9、11，均为整份 PDF 范围的可读文本页；`stopped_at_references = true` 5/6，`W2034564882` 为 `false` 并发生参考文献泄漏，见 §2.6）。
- **抽取质量缺陷（非解析崩溃，但必须如实记录）**：① `W2034564882` 参考文献页未截断（2 条片段为文献条目）；② `W7133880541` 的 `via` 片段为英文介词误标；③ `W4414859081` 片段 01 是标题/作者页眉；④ `W4318613411` 多条片段为表题/方法句，未含 Table 8/9/10 表体；⑤ `ac_resistance` 正则含单独 `Ω`，使 `W7133880541` 的负载参数句（含 35 Ω）被归为 `ac_resistance`；⑥ 多篇双栏/表格块顺序导致半句与表体断裂（如 `W4318613411` 表 10 句尾 `CNT...`、`W4414859081` p.13 以 `observed` 开头）。

### 3.3 已排除的 v013/v014/v015 已知候选（12 个，未进入下载队列）

见 §1 第 3 步表格（7 个 DOI 重复组只显示一次；含 3 个 v013/v015 已抽取、3 个 v015 已整理、3 个 v013/v014 curated、3 个 v013/v015 失败尝试）。这些排除避免重复抽取或重复撞已知失效 URL，但不评价被排除论文本身的质量。

### 3.4 未尝试候选（34 个 `not_attempted`，非“不可用”）

40 个候选进入尝试队列，前 6 个全部成功即达到 6 篇上限，其余 34 个按队列顺序未尝试。其中评分较高或与任务主题高度相关者（仅记录线索，**本批未下载、未解析、无片段**）：

- `W4287889757`（score 23，2022，`10.1109/ojia.2022.3193584`，`cc-by`，IEEE Xplore 直链）：In-Situ Measurement and Investigation of Winding Loss in High-Frequency Cored Transformers…——按标题是**绕组损耗实测**方向的最高分未尝试候选（v016 结果中的高频磁芯变压器绕组损耗原位测量）。
- `W2263636705`（score 21，2012，无 DOI，`license=null`，Wright State 学位论文）：Winding Resistance and Winding Power Loss of High-Frequency Power Inductors。
- `W3026964829`（score 19，2020，`10.3390/electronics9050875`，`cc-by`，MDPI）：Optimizing AC Resistance of Solid PCB Winding——与 §2.2 同一 MDPI 期刊的 PCB 实心绕组 AC 电阻优化。
- `W2994634666`（score 19，2020，`10.1049/iet-pel.2019.0397`，`license=null`，Wiley）：Modelling and optimisation of planar matrix transformer for high frequency regulated LLC converter——**真正命中“matrix planar transformer”标题的候选**，本批未尝试。
- `W7214116416`（score 19，2026，`10.1038/s41598-026-72169-8`，`cc-by`）：Mitigating common-mode noise in high frequency LLC resonant converters: a parallel interleaved…；注意 OpenAlex `pdf_url` 指向 `..._reference.pdf`（疑似参考文献/附件页而非正文），若后续尝试需先核实。
- `W4415748023`（score 17，2025，`10.1109/tpel.2025.3626813`，`license=null`，Mondragon 机构库）：Steady-State Temperature Calculation Tool for Multilayer PCBs。
- `W3209744748`（score 16，2021，`10.1109/access.2021.3125262`，`cc-by`）：Analysis and Design of an Integrated Magnetics Planar Transformer for High Power Density LLC Resonant Converter；`W2971535912`（score 16，2019，`10.1109/access.2019.2939274`，`cc-by`）：A Magnetic Integration Half-Turn Planar Transformer and its Analysis for LLC Resonant DC-DC Converters。
- `W1502815543`（score 16，2013，无 DOI，`license=null`，Virginia Tech 学位论文）：High Frequency Magnetic Core Loss Study。
- `W4398209732`（score 15，2024，`10.3390/en17112454`，`cc-by`）：Magnetic and Thermal Behavior of a Planar Toroidal Transformer；`W4200440402`（score 15，2021，`10.32397/tesea.vol2.n2.1`，`cc-by`）：Construction and Simulation of a Planar Transformer Prototype。
- `W4313514623`（score 14，2022，`10.7836/kses.2022.42.6.127`，`cc-by-nc`）：Thermal Analysis of PCB Structures for Improving Heat Dissipation Efficiency of GaN-FET…；`W4312846156`（score 14，2022，`10.1109/tmag.2022.3221803`，`other-oa`）：Improved Winding Losses Calculation Based on Bessel Functions。
- `W7170144957`（score 13，2026，`10.1541/ieejjia.20250734`，`license=null`，J-STAGE）：Copper Loss Calculation Method Considering Circulating Currents in Parallel Foil Windings…；`W4386913304`（score 13，2023，`10.3390/en16186757`，`cc-by`）：Design of Planar Transformers for LLC Converters in High Power Density On-Board Chargers for Electric Vehicles；`W2798928133`（score 13，2018，`10.1109/apec.2018.8341395`，`other-oa`，DTU Orbit）：High frequency LLC resonant converter with magnetic shunt integrated planar transformer；`W4391991735`（score 8，2024，`10.1109/tpel.2024.3368145`，`other-oa`，ETH）：Analytical Fringing Field Model for Efficient Winding Loss Calculation in Gapped Foil Inductors；`W1525445101`（score 10，2015，`10.1541/ieejjia.4.301`，`license=null`，J-STAGE）：Semi-Numerical Method for Calculation of Loss in Foil Windings Exposed to an Air-Gap Field。
- 完整 34 个 ID/标题/DOI/许可证/评分见 manifest 的 `candidates[]`（`disposition = "not_attempted"`）。**注意**：评分阈值 6.0 偏松，34 个未尝试候选中混有若干明显无关条目（如 `W3032116819` PCB 污染沉积物、`W4293733579` 忆阻器、`W3164394337` RRAM、`W4361013511` 纤维增强热塑性塑料、`W7252703322` 电迁移寿命）；同时 8 个低于阈值候选中也包含 `W4400667470`（油冷中频箔绕组变压器，score 1）。这说明关键词评分对跨领域词（PCB/via/thermal/array）仍有误召回，主题覆盖与排序需人工把关。

### 3.5 限流与瞬时失败

- 正式运行 8 条查询均一次成功（`attempts = 1`，无 `retry_events`），6 次 PDF 下载均一次成功（`download_attempts = 1`，无重试）。运行前仅做过 1 次 `per-page=1` 的 OpenAlex 连通性探测（HTTP 200，未写入正式 manifest）；未进行额外的试运行或重跑。OpenAlex 对该请求提示无 API key 时共享同网络 IP 每日 $0.10 免费预算；这次未触发 429，但未来共享 IP 耗尽预算仍可能 429，由脚本重试并如实记 `FAILED`。

## 4. 数据与清理核对

- **查询**：8 条，`status = OK` 8 条；原始返回 80 条，其中 OA 且有 `pdf_url` 64 条，过滤 16 条，去重（4 个多查询候选）后 60 个候选；排除 v013/v014/v015 已知 12 个、低于阈值 8 个、进入尝试队列 40 个、实际尝试 6 个、未尝试 34 个。`12 + 8 + 40 = 60`；`6 + 34 = 40`。
- **下载/解析**：尝试 6 次（HTTP 200 且为有效 PDF 6 次，无 403/404/429、无重试）；解析成功 6 篇、输出 48 条片段；`parse_failed = 0`、`delete_failed = 0`；`stop_reason = max_papers_reached`。
- **清理**：6 个落盘 PDF 全部删除并校验不存在（**21,008,589 字节** = `total_bytes_deleted` = `total_pdf_bytes_successfully_parsed`），外部临时目录 `<TEMP>/oa_pdfs_v017` 运行后为空（`remaining_files_in_work_dir = []`，`verified_absent_after_run = true`；实际运行后再次核对目录存在且条目为空、6 个文件名均不存在）。每个文件的完整 SHA-256/字节数/删除时间见 manifest 的 `cleanup.files[]` 与 `downloads.details[]`：

  | 尝试 | 文件（占位符路径 `<TEMP>/oa_pdfs_v017/…`） | 字节数 | SHA-256 | 最终落地 URL | 阶段 | 删除/校验 |
  |---:|---|---:|---|---|---|---|
  | 1 | `W4297006795.pdf` | 5,657,105 | `f71470b870f80f6128d04f29a15d30a718481839b1484d4e11a8e41230ebe2c7` | `https://mdpi-res.com/d_attachment/sustainability/sustainability-14-11915/article_deploy/sustainability-14-11915.pdf?version=1663767965` | parsed | deleted / verified_absent |
  | 2 | `W3049590271.pdf` | 3,385,495 | `e035d081d9ca5b7a0204e528a6eb66a7bbacb3cdec76c1e5b3d38bd120fa04e3` | `https://mdpi-res.com/d_attachment/electronics/electronics-09-01324/article_deploy/electronics-09-01324-v3.pdf?version=1597720081` | parsed | deleted / verified_absent |
  | 3 | `W7133880541.pdf` | 7,575,330 | `c60a9cf6a866682233b9b35f3f753af55e588e9a2488a169d697b84e364f3c66` | `https://mdpi-res.com/d_attachment/electronics/electronics-15-01095/article_deploy/electronics-15-01095-v2.pdf?version=1772898593` | parsed | deleted / verified_absent |
  | 4 | `W4414859081.pdf` | 1,121,063 | `24f16b66291dbd9ed19a3fb3f4b34d7257ef515c351ab2e5de30e2b71932fee7` | `https://reference-global.com/download/article/10.2478/bipcm-2025-0014.pdf` | parsed | deleted / verified_absent |
  | 5 | `W4318613411.pdf` | 2,277,671 | `cd6a0bb44d5cc7e27e6d065879482f72f6dfc7d271113a2f257b29cd112798cb` | `https://pp.bme.hu/eecs/article/download/21054/9668` | parsed | deleted / verified_absent |
  | 6 | `W2034564882.pdf` | 991,925 | `d84064fe0a637be9715844e003d7ad3003986334d441363e543b0dcc0c10ce6b` | `https://koreascience.or.kr/article/JAKO201110334672348.pdf` | parsed | deleted / verified_absent |

- **片段统计**：48 条；`quote` 长度 42–298 字符（均 ≤300，全部含阿拉伯数字，无换行，6 条以 `...` 结尾截断）；`record_id` 与 `quote` 均 48 唯一；类别计数：`ac_resistance` 9、`winding_loss` 7、`via` 6、`core_loss` 5、`table` 4、`llc_resonant` 4、`thermal` 3、`simulation` 3、`leakage_inductance` 2、`current_crowding` 2、`experiment` 2、`frequency` 1（合计 48）；作者均 ≤6；全部 `pdf_deleted = true`、`status = UNVERIFIED`、`interpretation_status = UNVERIFIED_SNIPPET_NOT_CURATED`、`source_type = "openalex_oa_pdf_snippet"`、`doc_ref = docs/research/oa_benchmarks_v017.md`。仓库 `datasets/` 下无任何 `*.pdf` 文件；manifest/JSONL 中无本机绝对路径（驱动器路径正则检查为空）。
- **F-01 字段核对**：48/48 行含 `license_note`（非空）、`caution`（非空，含“not a curated benchmark”）、`warnings`（list）、`publication_type`（48 行均为 `article`）、`is_preprint`（bool，48 行 false）、`venue`、`arxiv_id`（均 null）；`license` 分布 `cc-by` 24 / `cc-by-nc-nd` 8 / `null` 16；`warnings` 分布 `[]` 24 行、`["license_restricted_cc_by_nc_nd"]` 8 行、`["license_missing_openalex_metadata_only"]` 16 行；manifest `counts.warnings_total = 24`、`counts.snippets_with_caution_flags = 24`；6/6 `papers[]` 与对应 8 行 JSONL 的 `license/license_note/caution/warnings/publication_type/is_preprint/venue` 逐项一致。
- **数量核对**：6 篇 × 8 条 = 48 条 ✓；清理字节 21,008,589 = 5,657,105 + 3,385,495 + 7,575,330 + 1,121,063 + 2,277,671 + 991,925 ✓；候选 12 + 8 + 6 + 34 = 60 ✓；队列 6 + 34 = 40 ✓。

## 5. 测试、校验与警告

1. **离线单元测试**：`python -B -m unittest tests.test_oa_benchmark_extraction_v017 -v`
   - 结果：**Ran 32 tests — OK（32/32 通过，0 skipped；真实 v017 产物落盘后 `test_persisted_outputs_schema_if_present` 由 skip 转为通过）**，不联网、不写仓库产物（除对已持久化 v017 输出的只读 schema 检查）。
   - 覆盖：OpenAlex 候选解析（强制 `is_oa=true` 且有 OA `pdf_url`；非 OA location 的 PDF 不用；`locations[]` 回退；DOI 规范化与 arXiv ID；主题评分/无关命中扣分；`Retry-After`/指数退避延迟）；**许可证/caution 元数据**（CC-BY 无告警；`null` → metadata-only；`cc-by-nc-nd`/`cc-by-sa` 限制；`other-oa` 条款未核验；`preprint` 按 OpenAlex type/venue/arXiv ID/URL 判定并加 `preprint_not_peer_reviewed`）；**离线 mock HTTP 重试**（OpenAlex 429→429→200 记录 `attempts=3`/2 条 `retry_events`/`Retry-After` 延迟；全部 429 记 `FAILED`+状态 429；PDF 429→200 重试成功并哈希；PDF 403/404 不重试且记 HTTP 状态与响应体哈希；429 耗尽记最后状态与最终响应体 body hash；200 HTML 不重试）；v013/v014/v015/v016 已知 DOI 与 no-DOI OpenAlex ID 排除加载（临时目录 fixture + 缺失目录）；合成 PDF 抽取（页码 1 起始、≤300 字符截断/窗口、`Table N.` 标签保护、`References` 处停止、`max_snippets=8` 默认上限与显式上限、`core_loss`/`dowell`/`thermal` 主类别、`max_pages`、空白 PDF 的 `pages_with_text=0` 诊断）；端到端离线运行（JSONL 精确 **30 字段**与任务必含字段、`license_note`/`caution`/`warnings`/`publication_type`/`is_preprint`、`quote_char_count`、`record_id` 唯一、`openalex_id`/`openalex_url`、`interpretation_status`、固定 `retrieved_at`、无驱动器绝对路径、manifest 计数/停止原因/输出标签、`warnings_total`/`snippets_with_caution_flags`、`papers` 与 `cleanup.files` 哈希字节一一对应、清理后目录为空）；无许可与 NC-ND 逐行记录；已知 DOI/ID 候选被标 `excluded_prior_version` 且不触发下载；失败处理（403、429、HTTP 200 HTML、损坏 `%PDF-`、无文本层空白 PDF、有文本层但无匹配片段、全部下载失败 `NO_DATA` + 空 JSONL、搜索异常如实记录、删除失败 `delete_failed` 阻止入选并在 manifest 暴露残留文件）；跨查询去重与预算上限。
2. **持久化产物只读检查**（包含在 32 个测试中）：对真实 `oa_benchmark_extracts_v017.jsonl`（48 条）与 `oa_benchmark_manifest_v017.json` 检查 schema 0.1.7、计数自洽、每篇 ≤8 条且 `snippet_count` 与 JSONL 分组一致、`quote ≤300` 且字符数一致、`pdf_sha256` 64 位十六进制、`retrieved_at` 为带时区 ISO-8601、`cleanup` 全部 `deleted/verified_absent` 且 `total_bytes_deleted == sum(bytes)`、占位符路径 `<TEMP>/oa_pdfs_v017/...`、无绝对路径、`papers[]` 与 JSONL 的 F-01 字段一致、无预印本时 `is_preprint=false`、无许可行必带 `license_missing_openalex_metadata_only`、`datasets/` 下无 PDF。
3. **数据集校验（预览输出，未覆盖 canonical）**：
   - 命令：`python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v017_oa_preview.json`
   - 结果：**VERIFIED（退出码 0）**；`datasets/` **28 个数据文件 / 966 条记录 / 0 failures / 90 warnings**（预览报告 143,021 字节，SHA-256 `08ff06ea81bd2a9ee4c54b36efe57d7cbcbb3de485f5efca6ee80afbba790f95`，`generated_at = 2026-12-29T02:26:40+00:00`；同一内容重复运行仅 `generated_at` 变化）。
   - 本次新增两份文件：`oa_benchmark_extracts_v017.jsonl` 48 条 / 0 failures / 6 warnings（`status = VERIFIED`）；`oa_benchmark_manifest_v017.json` 6 条（`papers[]`）/ 0 failures / 0 warnings（`status = VERIFIED`）。
   - 警告构成：`duplicate_doi` 74（v016 审计快照为 68，+6 全部来自本批 6 篇 DOI 作为新重复组首现：每篇 8 片段 + manifest `papers[]` 1 条 = 9 次）、`absolute_path`（POSIX WARN）13（仍是 v013/v015 既有的 MKF 上游 MIT 源码注释 `/home/alf/OpenMagnetics/`，非本任务文件）、`unsupported_file_type` 3（既有的 MKF `.h` 与 FBW 两个 `.tab`）。本任务两份文件无 `missing_*`、无 Windows/UNC 绝对路径、无 `malformed_doi`、无 `duplicate_record`。6 条 `duplicate_doi` 是“同一论文多片段 + manifest 元数据”的预期重复，逐条已在报告 `duplicates.dois` 列出（每条计数 9）。
   - 相对 v016 审计 S2（26 文件 / 912 条 / 0 FAIL / 84 WARN）的变化：文件 +2、记录 +54（48 + 6）、WARN +6（均为本批 `duplicate_doi`）；未触碰任何既有数据文件或 canonical `artifacts/validation/datasets_validation_v013.json`。

## 6. 局限与使用边界

1. **只是未整理片段，不是基准点**：48 条 `quote` 由启发式规则抽取，可能包含表题、半句、图注残留、断词/上标丢失、被截断的表格（如 `CNT...`）、参考文献泄漏（`W2034564882`）、英文介词/符号误标（`via`、`Ω`）、标题/作者页眉（`W4414859081` 片段 01）等抽取瑕疵。它们不是作者结论，**不得直接作为 PM-DOS 的模型输入、训练/校准标签、验收阈值或设计规则**。若要把其中某条转为 curated 基准，必须重新获取原文（本次 PDF 已删除，manifest 仅保留哈希/字节/URL）、回指定页核对单位/工况/表列顺序、区分仿真/实测/解析，并以单独的 curated 数据集与文档落库。
2. **优先人工核对候选（非入表结论，按价值排序）**：① `W3049590271` §2.2 p.11 500 kHz `Rskin_5 mm=32.5 mΩ`/`Rproximity_5 mm=34 mΩ` 与 p.10 5–8% 对比（需回原文 Table 3/Figure 11 核对 PCB 编号、仿真 vs 实测、工况）；② `W4297006795` §2.1 p.9–10 1 MHz 平面变压器总损耗 1.6004 W、磁芯损耗 1.08 W、Ae=141 mm²、Np=3、123 V、23.4/50 °C 热仿真与 p.16 样机实验（需核对 Table 3 分项、材料、边界条件与模型值属性）；③ `W4318613411` §2.5 磁芯损耗解析 vs FEM 体积 21.38 cm³、125 °C 五种绕组材料 2 kW 算例（需重新下载读 Table 8/9/10；`license=null` 仅 metadata-only）；④ `W7133880541` §2.3 500 kHz LLC 平面磁件样机 QL≈120、Lr/Lm/Cr/Q 与 500 W/97% 实测效率（非 matrix 变压器证据；需核对样机与工况）；⑤ `W4414859081` §2.4 4 层 PCB/7 A DC/过孔 0.35/0.3 mm 的 FLOEFD 焦耳热算例（通用 PCB，非平面变压器；`cc-by-nc-nd` 限制衍生）；⑥ `W2034564882` §2.6 不建议直接 curation，仅作为“200 W LLC + 集成谐振电感平面变压器（韩文）”线索，需英文版/重新抽取。
3. **主题缺口与下一轮候选**：本批虽按 `matrix planar transformer` 查询，但选中的 6 篇中**没有真正以 matrix planar transformer 为主题的论文**（`W7133880541` 只是摘要命中 `matrix` 的单级三相 LLC 平面磁件样机；真正标题含 matrix 的 `W2994634666` 排在第 17 位队列、本批未尝试）；`foil winding loss Dowell measurement` 查询无入选（队列中 `W4312846156`、`W7170144957`、`W4391991735`、`W1525445101` 等相关候选均未尝试）；**绕组损耗实测**最高分候选 `W4287889757`（score 23）未尝试。下一轮若继续，建议以 `rows_per_query` 覆写或直接按 `not_attempted` 候选（manifest 已保留 URL/license）定向尝试，并优先 `W4287889757`、`W3026964829`、`W2994634666`、`W4415748023`、`W4312846156`、`W7170144957`；其中 `W7214116416` 的 `pdf_url` 疑似参考文件页，需先验证。
4. **预印本字段未在真实批次出现**：本批 6 篇 `publication_type` 均为 `article`、`is_preprint=false`、无预印本 `warnings`；preprint 标记与 caution 逻辑仅在离线单元测试中验证（按 `type=preprint`、venue `TechRxiv`/`arXiv`/`Zenodo` 与 arXiv DOI/URL 三条路径）。`other-oa`/`cc-by-sa`/`cc0` 分支同理只在离线测试覆盖，未在本批真实数据出现。`license`/`type`/`venue` 全部照录 OpenAlex，未做出版方条款核验；`license_note`/`caution` 是处理提示而非法律意见。
5. **检索与样本偏差**：OpenAlex 关键词检索返回按相关度排序的前 10 条/查询，不是系统综述；8 条查询共返回 80 条、过滤后 60 个候选，6 次下载即达 6 篇上限，34 个候选未尝试、8 个低于阈值，不能据此评价未尝试论文的质量或可访问性；查询 4/8（`PCB via current density thermal analysis`、`via array current distribution resistance`）命中大量通用 PCB/LED/电迁移文献（count 44,592/525,419），4 个候选（如 `W4414859081`）中仅 1 个进入前 6 篇，说明宽词检索噪声大；阈值 6.0 下仍有无关候选进入队列（见 §3.4 末段）。
6. **文本层与抽取覆盖**：双栏/表格块顺序可能导致半句与表体断裂；每篇最多 8 条且按类别覆盖优先意味着大量数值（尤其表格具体数字、图线数据）未被捕获；`W2034564882` 的韩文正文与未识别参考文献标题暴露了“仅英文正则 + 英文 References 标题”的局限（后续可考虑多语言标题与韩文/中文参考文献正则，但需测试避免误截）；`page` 是 PDF 物理页序号，与期刊印刷页码可能不同；断词合并可能产生连写或切分异常；`ac_resistance` 正则含裸 `Ω`、`via` 正则命中英文介词，都是已知启发式误标来源。
7. **限流与瞬时可用性**：OpenAlex 匿名配额为共享每日预算，本次正式运行未触发 429（8 查询 + 6 下载均一次成功），但同一网络 IP 的其他使用可能使未来运行 429；`Retry-After` 最多等 30 s、OpenAlex 查询最多 4 次、PDF 下载 1 次重试；耗尽后记录 `FAILED`/`download_failed` 并在 manifest 暴露，不会伪造数据。所选 MDPI/KoreaScience/PP 等直链未来可能变化；本次 `pdf_bytes`/`pdf_sha256` 仅对本次下载有效。
8. **删除与路径口径**：manifest 的 `cleanup.work_dir` 与 `cleanup.files[].path` 用 `<TEMP>/oa_pdfs_v017` 占位符，不含本机绝对路径；清理审计以 `bytes`、`sha256`、`deleted`、`verified_absent`、`verified_absent_after_run` 与 `remaining_files_in_work_dir = []` 为准；运行结束已实际核对 `%TEMP%\oa_pdfs_v017\` 为空目录（6 个文件名均不存在）、`datasets/` 下无 `*.pdf`。
9. **无数据情形与不构成硬件结论**：若未来重跑得到 0 篇成功解析，脚本写出空 JSONL 与 `status = NO_DATA` 的 manifest；少于 `min_papers` 为 `INSUFFICIENT_PAPERS`，`main()` 返回非零。本摘录仅用于文献线索与后续人工核对，不改变任何硬件/模型状态；所有物理设计仍为 `NOT_RELEASED`。

## 7. 可复现检索与命令

```powershell
# 1) 运行 V0.1.7 定向 OA 片段抽取（默认写入 datasets/literature/，临时 PDF 落在 %TEMP%\oa_pdfs_v017 并删除）
python -B scripts/extract_oa_benchmarks_v017.py

# 可选参数：--out-dir / --work-dir / --rows-per-query 10 / --max-papers 6 / --min-papers 3 /
#           --max-snippets 8 / --max-download-attempts 18 / --min-candidate-score 6.0 /
#           --ignore-prior-exclusions / --pause-between-queries 1.0

# 2) 离线测试（32 个，不联网）
python -B -m unittest tests.test_oa_benchmark_extraction_v017 -v

# 3) 数据集校验（预览输出，不覆盖正式 artifact）
python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v017_oa_preview.json

# 4) 只读查看 v017 片段（按论文/类别过滤）
python -X utf8 -c "import json; rows=[json.loads(l) for l in open('datasets/literature/oa_benchmark_extracts_v017.jsonl',encoding='utf-8') if l.strip()]; [print(r['openalex_id'], 'p.'+str(r['page']), r['keyword'], r['license'], r['warnings'], '::', r['quote']) for r in rows if r['openalex_id']=='W4297006795']"

# 5) 只读查看 manifest 中的查询、失败、警告与清理清单
python -X utf8 -c "import json; m=json.load(open('datasets/literature/oa_benchmark_manifest_v017.json',encoding='utf-8')); print(m['counts']); print(m['failures']); print([(q['query'], q['status'], q['http_status'], q['attempts']) for q in m['queries']]); print(m['cleanup']['work_dir'], m['cleanup']['total_bytes_deleted'], m['cleanup']['all_files_verified_absent'], m['cleanup']['remaining_files_in_work_dir'])"
```

- 重新获取原文：使用 manifest `papers[].pdf_url` / `doi` / `oa_url`（或 OpenAlex `https://openalex.org/<ID>`），下载到仓库之外的临时目录并先核对 `pdf_sha256` 与 `pdf_bytes`；本次 PDF 均已删除，本仓库不保留全文。
- 与整理基准的关系及文件边界：`datasets/literature/curated_benchmark_points_v014/v015/v016.jsonl`（各 10 行，`CURATED_NOT_REPRODUCED`）、`oa_benchmark_extracts_v015.jsonl`/`oa_benchmark_manifest_v015.json` 等既有文件保持不变、未被本批数据改写或覆盖。本任务只负责并仅新增 5 个文件：`scripts/extract_oa_benchmarks_v017.py`、`datasets/literature/oa_benchmark_extracts_v017.jsonl`、`datasets/literature/oa_benchmark_manifest_v017.json`、`docs/research/oa_benchmarks_v017.md`、`tests/test_oa_benchmark_extraction_v017.py`；`datasets/` 下其他并行 v017 文件若出现（如 FEMM 相关脚本/产物，不在 `datasets/` 本批校验范围内）不属于本任务产物。本任务未修改 `artifacts/` 下任何正式报告/校验 artifact（canonical 未覆盖），未执行 git commit/push。
