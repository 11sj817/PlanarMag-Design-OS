# 开放获取文献数值片段摘录 V0.1.8（OA benchmark snippets v018）

- **运行标识**：`retrieved_at = 2026-12-29T05:24:36+00:00`，`generated_at = 2026-12-29T05:32:39+00:00`（UTC，manifest 记录；查询时间 05:24:38–05:30:17 UTC，删除时间 05:30:21–05:32:39 UTC）。
- **结果摘要**：OpenAlex **8/8** 个定向查询最终成功（6 个主题分组）；按 DOI/标题跨查询去重后 **59 个候选**（全部满足 `is_oa=true` 且有 OA `pdf_url`）；排除 **8 个** v013–v017 已处理的 DOI/OpenAlex ID、**26 个**低于评分阈值（其中含被启发式误扣的候选，见 §1.4），**25 个**进入尝试队列；实际下载尝试 **11 次**，其中 **6 篇解析成功**（每篇 8 条片段，共 **48 条**），**5 次下载失败**（2 次 HTTP 403、1 次 HTTP 404、2 次 HTTP 200 但响应体不是 PDF）；解析失败 0、删除失败 0。全部 11 个落盘文件（6 个 PDF + 5 个失败响应体，合计 **31,083,309 字节**）均已删除并校验不存在。`stop_reason = max_papers_reached`，队列其余 14 个候选 `not_attempted`。查询阶段 OpenAlex 触发 **10 次 HTTP 429 重试**（分布在 5 条查询上），全部在 5 次尝试上限内恢复。
- **数据文件**（本次新增，仅短片段与元数据，无 PDF/全文）：
  - `datasets/literature/oa_benchmark_extracts_v018.jsonl`（48 行 × 30 字段，82,990 字节，SHA-256 `df020a8bef08f644935b6cb0c1541fa74acae02b02a3520156f952628de651e7`）
  - `datasets/literature/oa_benchmark_manifest_v018.json`（157,014 字节，SHA-256 `3b9a188aceac243e134cc137534945c42cb2ff7bc4fe049a75ffd5da0a334627`）
- **脚本与测试**：
  - `scripts/extract_oa_benchmarks_v018.py`（83,621 字节，SHA-256 `faed61dc2e49e553eef63990a860db5dcacd520397e3ef7ba665b6eadef9a294`）：借鉴 v017 的 OpenAlex 查询、候选打分、OA PDF 下载解析、页短片段与清理清单逻辑，独立输出 v018；8 条定向查询、新增绝缘/局放与 EMC/寄生参数关键词及评分/扣分规则、收窄 `via` 正则避免把英文介词 “via the …” 误标为过孔；排除 v013–v017 已处理 DOI/OpenAlex ID；OpenAlex 429/5xx 最多 5 次退避重试（默认查询间隔 2.0 s），PDF 429/5xx 最多 2 次有界重试；逐行 30 字段含 `license`/`license_note`/`caution`/`warnings`/`publication_type`/`is_preprint`/`venue`/`arxiv_id`。
  - `tests/test_oa_benchmark_extraction_v018.py`（82,130 字节，SHA-256 `bcf76370b1e54057ecba3597a2e6fa66ec835ed0c980bddcf4f2d5f3c5413500`）：**33 个离线测试，全部通过**（不联网；含合成 PDF/片段解析、绝缘/EMC/局放关键词与 via 介词反例、30 字段 schema（含 `license_note`/`caution`/`warnings`/preprint）、PDF 删除清单、403/404/429/HTML-200/损坏 PDF/无文本层/无片段失败处理、429 离线 mock、v017 来源排除、持久化产物只读检查）。
- **验证器**：`python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v018_oa_preview.json` 结果 **VERIFIED**（exit 0，32 个数据文件、1,040 条记录、0 failures、97 warnings；与本轮 v018 两个新文件直接相关的 warning 为 6 条 `duplicate_doi`——同一篇论文 8 条片段共享 DOI，属 SCHEMA.md §7 预期行为；未覆盖 canonical 报告）。
- **证据状态**：JSONL 每条记录的 `interpretation_status` 均为 `UNVERIFIED_SNIPPET_NOT_CURATED`、`status = "UNVERIFIED"`。**该 JSONL 是自动抽取的原文短片段数据，不是人工复核后的基准点，不是作者结论，不是设计规则，不得直接进入模型训练/校准或冒充 `curated_benchmark_points_v0xx.jsonl` 一类的整理基准**；任何后续整理都必须回原文核对单位、工况、公式/表格上下文与页码后再单独建表。硬件状态仍为 **NOT_RELEASED**，本文不构成绝缘/热/EMC/制造放行证据。

## 1. 方法

脚本：`scripts/extract_oa_benchmarks_v018.py`（仅使用 OpenAlex API；PyMuPDF 1.27.2.3 解析文本；未使用 arXiv API）。

1. **查询**（8 条，6 个主题分组；`GET https://api.openalex.org/works`，参数 `search=<query>`、`filter=is_oa:true`、`sort=relevance_score:desc`、`per-page=10`；查询间隔 2.0 s；HTTP 429/5xx 或异常时按 `Retry-After`（上限 30 s）或 2/5/10 s 退避重试，最多 5 次；每次查询记录 `http_status`、`attempts` 与 `retry_events`）：

   | # | 查询 | 主题分组 | OpenAlex `count` | 返回 | OA 且有 `pdf_url` | 过滤掉 | 尝试次数 | 429 重试 |
   |---:|---|---|---:|---:|---:|---:|---:|---:|
   | 1 | `planar transformer thermal loss measurement` | `planar_thermal_loss_measurement` | 11,280 | 10 | 9 | 1 | 1 | 0 |
   | 2 | `planar transformer temperature rise thermal analysis` | `planar_thermal_loss_measurement` | 6,950 | 10 | 9 | 1 | 3 | 2 |
   | 3 | `PCB winding AC resistance proximity effect` | `pcb_winding_ac_resistance` | 1,418 | 10 | 10 | 0 | 3 | 2 |
   | 4 | `planar transformer insulation partial discharge` | `insulation_partial_discharge` | 1,444 | 10 | 9 | 1 | 3 | 2 |
   | 5 | `planar transformer EMC electromagnetic interference shielding` | `emc_parasitics` | 530 | 10 | 8 | 2 | 4 | 3 |
   | 6 | `planar transformer parasitic capacitance leakage inductance` | `emc_parasitics` | 2,181 | 10 | 4 | 6 | 1 | 0 |
   | 7 | `PCB via thermal current carrying capacity` | `via_thermal_current` | 25,857 | 10 | 8 | 2 | 1 | 0 |
   | 8 | `matrix planar transformer design` | `matrix_planar_transformer` | 21,474 | 10 | 6 | 4 | 2 | 1 |

   合计返回 80 条（`status = OK` 8 条，全部最终 HTTP 200），其中 OA 且有 `pdf_url` 63 条，过滤 17 条（非 OA 或无 OA PDF URL）。429 重试的 `delay_s` 均为 30.0（`Retry-After` 截断上限），重试记录完整保存在 `queries[].retry_events`。按 DOI（无 DOI 时按规范化标题）跨查询去重（4 个候选命中多查询：`W4297006795`、`W4398209732`、`W7141740563`、`W7166055021`）后得到 **59 个候选**。候选元数据（标题、作者 ≤6、年份、DOI、arXiv ID、OA URL、landing page、PDF URL、许可证、许可证说明、caution、warnings、公开类型、preprint 标志、venue、来源、主题、评分及理由）完整写入 manifest 的 `candidates`。
2. **严格候选过滤**：仅当 `open_access.is_oa == true`，且 `best_oa_location`、某个 `locations[]`（`is_oa == true`）或 `primary_location`（`is_oa == true`）提供非空 `pdf_url` 时才进入候选；非 OA location 上的 PDF 链接一律不用。
3. **v013–v017 已处理 DOI/OpenAlex ID 排除**（`load_prior_exclusions`，可用 `--ignore-prior-exclusions` 关闭；排除表 40 个 DOI、19 个 OpenAlex ID；本批实际命中排除 **8 个**，均保留在 manifest 的 `excluded_known_candidates` 与 `candidates[].disposition = "excluded_prior_version"`）：

   | 候选 ID | DOI | 排除原因 |
   |---|---|---|
   | `W4297006795` | `10.3390/su141911915` | 已在 `oa_benchmark_extracts_v017.jsonl` 抽取（Shen 2022，v017 已解析） |
   | `W7141740563` | `10.3390/electronics15071394` | 已在 `curated_benchmark_points_v015.jsonl` 人工整理 |
   | `W7214887010` | `10.24295/cpsstpea.2026.00017` | 已在 `curated_benchmark_points_v015.jsonl` 人工整理 |
   | `W4415672364` | `10.1109/intelec63987.2025.11214764` | v013 已尝试，`attempted_download_failed` |
   | `W3049590271` | `10.3390/electronics9081324` | 已在 `oa_benchmark_extracts_v017.jsonl` 抽取（v017 已解析） |
   | `W4301185568` | `10.1109/tpel.2022.3203515` | v013 已尝试，`attempted_download_failed`（HAL 403） |
   | `W4396593717` | `10.1109/apec48139.2024.10509410` | 已在 `oa_case_extracts_v013.jsonl` 抽取 |
   | `W7160849916` | `10.3390/electronics15102032` | 已在 `curated_benchmark_points_v014.jsonl` 人工整理 |

4. **评分与尝试顺序**：在 v017 评分规则基础上，新增与本轮主题对应的正向项——绝缘/局部放电/介电击穿/爬电 +5（`insulation_pd`）、EMC/EMI/共模噪声/屏蔽 +4（`emc`）、寄生电容/匝间电容/杂散电容 +3（`parasitics`）；新增负向项——生物医学/微反应器/DNA/微流控 −12、环境沉积物/植物修复 −12、局放 UHF/模式识别/CNN/LSTM/机器学习 −6、油浸/浇注树脂/电网/变电站 −6；并加 **磁件上下文门槛**：标题+摘要完全不含 planar/transformer/magnetics/inductor/winding/coil/ferrite 等词时再扣 −8（`no_magnetics_context_penalty`）。阈值仍为 6.0；按主题分组、组内按评分降序，轮询各主题生成队列。本次 26 个候选低于阈值（`below_score_threshold`，未下载），25 个进入队列；按队列顺序第 11 次尝试后达到 6 篇上限（`stop_reason = max_papers_reached`，`max_download_attempts = 18` 未用尽），其余 14 个 `not_attempted`。**未尝试不等于不可用**。
   - **已知启发式误伤（如实记录）**：`W7166055021`（Thermal Management of a Planar Magnetic Micro-Transformer，2026）因摘要命中 `biology_penalty`（`cells` 等词）被扣 −12，总分 0.0 未进入队列；`W3007322096`（Additive Manufacturing of Shaped Profile Windings for Minimal AC Loss，2.0）、`W3049751705`（Towards a partial discharge free insulation system…，2.0）等也因扣分/低分低于阈值。自动评分不能替代人工筛选。
5. **下载与哈希**：PDF 流式下载到外部临时目录 `D:\Temp\19863\opencode\v018_oa_tmp\`（manifest 仅记占位符 `<TEMP>/v018_oa_tmp`，不记本机绝对路径；文件名 `<OpenAlex ID>.pdf`）；对落盘文件计算 SHA-256 与字节数并检查是否以 `%PDF-` 开头；非 200 响应（如 403/404 HTML）也会落盘（≤1 MiB）、记录、哈希后删除。对 HTTP 429/5xx 与传输异常做最多 2 次（1 次重试）的有界重试；本次 11 次下载均为一次完成（`download_attempts = 1`、无 PDF 级重试事件；PDF 重试路径由离线测试覆盖）。本次实际 HTTP 状态：`200` 8 次、`403` 2 次、`404` 1 次。每个候选只使用 OpenAlex 选出的单个 OA `pdf_url`，**未尝试备用 OA location**。
6. **文本抽取与短片段**：PyMuPDF 读取页文本块，块内空白归一化、断词连字符合并；遇到 `References` / `Bibliography` 标题即停止扫描；按句子/≤300 字符窗口切分（单条硬上限 **300 字符**，超长截断加 `...`）。仅保留“含阿拉伯数字 + 命中强关键词类别”的片段。类别优先级为 `ac_resistance`、`insulation`、`emc_parasitics`、`core_loss`、`dowell`、`winding_loss`、`current_crowding`、`via`、`thermal`、`eddy_proximity`、`llc_resonant`、`leakage_inductance`、`frequency`、`table`、`simulation`、`experiment`、`geometry`（`geometry` 单独不算强关键词；`insulation` 与 `emc_parasitics` 为本轮新增）。先按类别覆盖各取 1 条最佳，再按启发式分数（类别数、数字/单位密度等）补足，每篇最多 **8 条**，最后按物理页序输出。`via` 正则已收窄：复数 `vias` 或带过孔语境（via hole/array/resistance/current/thermal 等）才算，不匹配英文介词 “via the …”。
7. **页码与文本层诊断**：`page` 为 1 起始的 **PDF 物理页序号**（非期刊印刷页码），最多扫描前 60 页；每篇另记 `pages_scanned`、`pages_with_text`、`stopped_at_references`。若 `pages_with_text = 0` 则记 `no extractable text layer`，与“有文本层但无匹配片段（`no numeric/keyword snippets matched`）”区分开。
8. **清理**：无论下载/解析成功与否，每次尝试后立即删除落盘文件；manifest 的 `cleanup.files[]` 记录每次尝试的 `attempt_index`、`candidate_id`、`filename`、占位符 `path`（`<TEMP>/v018_oa_tmp/<filename>`）、`bytes`、`sha256`、`existed_before_delete`、`deleted`、`verified_absent`、`deleted_at`、`error`；运行结束再列 `remaining_files_in_work_dir` 并给出 `verified_absent_after_run`。本次 `remaining_files_in_work_dir = []`、`all_files_verified_absent = true`、`verified_absent_after_run = true`、`deleted_file_count = 11`、`total_bytes_deleted = 31,083,309`（成功解析 PDF 31,045,246 字节 + 失败响应体 38,063 字节）；运行后实际检查 `D:\Temp\19863\opencode\v018_oa_tmp` 目录条目数为 0。
9. **持久化与 30 字段 schema**：`oa_benchmark_extracts_v018.jsonl` 每行固定 **30 个字段**：`record_id, source_type, status, title, authors, year, doi, arxiv_id, openalex_id, openalex_url, oa_url, pdf_url, venue, license, license_note, publication_type, is_preprint, warnings, caution, page, keyword, quote, quote_char_count, pdf_sha256, pdf_bytes, pdf_deleted, retrieved_at, interpretation_status, usage, doc_ref`。`record_id` 形如 `oa-v018-W7171980214-01`。字段口径与 v017 相同：
   - `license`：OpenAlex OA location 的 `license` 原值（未给出则显式 `null`），**仅元数据照录，未独立法务核验**。
   - `license_note`：按许可证/类型生成的处理说明（CC-BY 需署名；`cc-by-nc-nd` 等 NC/ND/SA 限制不得再分发；`null` 时按 metadata-only 处理；`other-oa` 条款未明；预印本未经同行评审等）。
   - `caution`：逐行风险提示——固定以“UNVERIFIED raw snippet, not a curated benchmark: verify units, operating conditions and page context…”开头，并按来源追加“无许可/metadata-only”“NC/ND 限制不得再分发”“other-oa 条款未核实”“预印本非同行评审、低证据等级”等句子。
   - `warnings`：机器可读告警码列表（可为空）；`publication_type` 为 OpenAlex `type` 原值；`is_preprint` 由 `type == "preprint"`、arXiv ID、venue 或 URL 主机线索启发式判定；`arxiv_id`、`venue` 保留以便回查。
   - manifest 的 `papers[]` 同步携带 `license_note, caution, warnings, publication_type, is_preprint, venue, arxiv_id`，`failures[]` 也携带 `license, publication_type, is_preprint`。
   - 本批 48 行实际分布：`license = cc-by` 32 行（4 篇，`warnings = []`）、`license = null` 16 行（2 篇，`warnings = ["license_missing_openalex_metadata_only"]`）；无 NC/ND 或 `other-oa` 选中；`is_preprint = false` 48/48（预印本告警路径仅由离线测试覆盖）。

## 2. 实际选中的论文（6 篇，每篇 8 条片段）

许可证取自 OpenAlex 的 OA location 字段（未单独做法务核验）。所有 PDF 已在扫描后删除，下表字节数与 SHA-256 为删除前计算值；最终落地 URL 来自 `downloads.details[].final_url`。`license_note`/`caution` 写入 JSONL 每行与 manifest `papers[]`。

| # | OpenAlex ID | 标题 / 年份 / 来源 | DOI | 许可证（OpenAlex） | warnings | PDF 字节数 | 页数（总/扫描/有文本） | 片段数 |
|---|---|---|---|---|---|---:|---|---:|
| 1 | `W7171980214` | Planar Integrated Magnetics Technology — A Review (2026), *IEEE Open Journal of Power Electronics* | `10.1109/ojpel.2026.3719252` | `cc-by` | `[]` | 7,507,807 | 25 / 23 / 23 | 8 |
| 2 | `W4398209732` | Magnetic and Thermal Behavior of a Planar Toroidal Transformer (2024), *Energies* | `10.3390/en17112454` | `cc-by` | `[]` | 13,495,678 | 17 / 15 / 15 | 8 |
| 3 | `W4401599270` | Splitting Conductors of Coils on PCB for AC-resistance Reduction (2024), *IEEJ Journal of Industry Applications* | `10.1541/ieejjia.l24000436` | `null`（OpenAlex 未给出） | `["license_missing_openalex_metadata_only"]` | 337,259 | 2 / 2 / 2 | 8 |
| 4 | `W2790123531` | THE INFLUENCE OF DIELECTRIC THICKNESS ON THE POWER BANDWIDTH OF PLANAR TRANSFORMERS (2018), *Progress In Electromagnetics Research C* | `10.2528/pierc17111803` | `null`（OpenAlex 未给出） | `["license_missing_openalex_metadata_only"]` | 250,794 | 15 / 14 / 14 | 8 |
| 5 | `W4399357615` | Thermal Resistance Modeling for the Optimal Design of EE and E/PLT Core-Based Planar Magnetics (2024), *Energies* | `10.3390/en17112755` | `cc-by` | `[]` | 3,469,953 | 18 / 17 / 17 | 8 |
| 6 | `W3026964829` | Optimizing AC Resistance of Solid PCB Winding (2020), *Electronics* | `10.3390/electronics9050875` | `cc-by` | `[]` | 5,983,755 | 18 / 17 / 17 | 8 |

### 2.1 W7171980214 — Planar Integrated Magnetics Technology — A Review

- **作者**：Sreejith Chakkalakkal, Ali Emadi；**主题/查询**：`insulation_partial_discharge` / `planar transformer insulation partial discharge`；**类型**：article；**评分** 20.0（`+6:planar +5:insulation_pd +4:emc +3:parasitics +3:thermal -4:offtopic_penalty +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://ieeexplore.ieee.org/ielx8/8782709/11297889/11636236.pdf?arnumber=11636236`（最终落地同 URL）；landing `https://doi.org/10.1109/ojpel.2026.3719252`。
- **许可与 caution**：`license = cc-by`；`license_note`：OpenAlex license 'cc-by'，需署名；仅保存元数据与 ≤300 字符短引文，不保留全文/PDF，条款未独立核验。`caution` 仅含通用“UNVERIFIED raw snippet, not a curated benchmark…”提示，`warnings = []`。
- **PDF 指纹**：SHA-256 `98567f86e098587eeb33ce84933231cd0b1a81b5a2051d83f25a96658d51b90c`（删除前 7,507,807 字节，`application/pdf`）；共 25 页，扫描 23 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.4（`current_crowding`，254 字符）：`In multiport current-fed converters, however, DC bias and the mutual and leakage inductances also affect port-current slopes, current sharing, and commutation currents, requiring co-design of coupling, winding polarity, air gaps, and thermal limits [27].`
  - p.10（`emc_parasitics`，286 字符）：`Table 2 complements this qualitative comparison by consolidating representative literature benchmarks for power density, efﬁciency, leakageinductance tuning, size reduction, loss, parasitic capacitance, and thermal performance across selected planar integratedmagnetics implementations.`
  - p.13（`insulation`，198 字符）：`5. Its wide copper layers, vias, insulation stack, shields, magnetic core, nearby heat spreaders, and external interconnects together form a geometry-dependent distributed electromagnetic structure.`
  - p.15（`ac_resistance`，241 字符）：`17(b)) can lower capacitive coupling, but at the expense of higher DC resistance and poorer window utilization; in non-overlapping windings, it can also increase AC proximity loss due to weaker transverse-ﬁeld cancellation and edge crowding.`
  - p.15（`emc_parasitics`，253 字符）：`This capacitance–leakage compromise is also illustrated by a 4-kW/500-kHz DAB transformer, where a low-capacitance redesign reduced the measured interwinding capacitance from 16nF to 400pF, while the leakage inductance increased from 80nH to 150nH [67].`
  - p.18（`insulation`，228 字符）：`Guo et al. investigated PD behavior in highfrequency transformer insulation under PWM pulses using litz-wire and PCB-winding samples, with adjustable voltage magnitude, slew rate, and pulse repetition frequency up to 50kHz [76].`
  - p.19（`core_loss`，294 字符，截断）：`23. Conventional lumped-loss models, such as Dowell-type winding-loss models and Steinmetz-type coreloss models, remain useful for total-loss estimation; however, they are insufﬁcient to predict localized hot spots unless the spatial loss distribution is coupled to the physical geometry and...`
  - p.19（`winding_loss`，260 字符）：`Accordingly, reduced-order thermal networks, frequency-dependent electrothermal models, and coupled 3-D FEA and CFD models are increasingly used to translate high-frequency loss maps into winding, core, and interface temperature distributions [86], [87], [89].`
- **可能用途（PM-DOS 推断，非作者结论）**：本批唯一同时覆盖**绝缘/局放、EMC/寄生参数、热与多端口电流**的综述入口，适合作为后续人工 curation 的**索引**：p.15 给出 4 kW/500 kHz DAB 平面变压器低电容重设计后匝间电容 16 nF → 400 pF、漏感 80 nH → 150 nH 的**二次引用**数值；p.18 给出 Guo 等对 litz-wire 与 PCB 绕组样品在 PWM 脉冲（幅值、slew rate、重复频率至 50 kHz）下局部放电行为的**二次引用**线索；p.13 明确把铜层、过孔、绝缘叠层、屏蔽、磁芯、散热片与互连视为几何相关的分布式电磁结构。
- **抽取瑕疵/核对提示**：p.15 的电容/漏感数值与 p.18 的局放描述均标注了引用编号（`[67]`、`[76]`），是**综述转述的他人结果**，不是本文实验，引用前必须追到原始论文核对工况与量测方法；p.10 的 `leakageinductance`、`integratedmagnetics`、`efﬁciency` 为 PDF 文本层连字/空格瑕疵；p.18 `highfrequency` 缺连字符；p.19 片段在 294 字符处截断且句首为孤立编号 `23.`；p.10 片段只是 Table 2 的指引，**没有表体数值**；`offtopic_penalty` 是 OpenAlex 摘要/标题中 “benchmark/survey” 类词触发的评分扣分（与内容无关）。需回原文核对 Table 2 全部行、引用 [67]/[76] 的原始出处，以及该综述对 800 V 级绝缘/局放适用边界的说明。

### 2.2 W4398209732 — Magnetic and Thermal Behavior of a Planar Toroidal Transformer

- **作者（≤6）**：Kahina Benamer, Azzedine Hamid, Eugenia Rossi di Schio, Abderrahim Mokhefi, Rabia Melati, Paolo Valdiserri；**主题/查询**：`planar_thermal_loss_measurement` / `planar transformer thermal loss measurement`（同时命中 `planar transformer temperature rise thermal analysis`）；**类型**：article；**评分** 15.0（`+6:planar +4:via +2:simulation +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.mdpi.com/1996-1073/17/11/2454/pdf?version=1716299547`（最终落地 `https://mdpi-res.com/d_attachment/energies/energies-17-02454/article_deploy/energies-17-02454-v2.pdf?version=1716457692`）；landing `https://doi.org/10.3390/en17112454`。
- **许可与 caution**：`license = cc-by`，`license_note`/`caution` 同 §2.1 的 CC-BY 通用口径，`warnings = []`。
- **PDF 指纹**：SHA-256 `9a343dbd6f424d104782691b21ef735dcc20d57905adb4babf3961ce36330e37`（删除前 13,495,678 字节，`application/pdf`）；共 17 页，扫描 15 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.3（`insulation`，172 字符）：`The electrical characteristics of the toroidal coil, substrate, and insulator are given in Table 1. As is well known, FR4 is a type of fiberglass-reinforced epoxy laminate.`
  - p.5（`ac_resistance`，95 字符）：`Width of the primary conductor: ωmoyt 5.66 mm Primary magnetic resistance: Rmagt 27.18 × 10−9 Ω`
  - p.6（`emc_parasitics`，295 字符，截断）：`Let us now present the analytical expressions for the various elements of the electrical circuit: Rst, Rsb primary and secondary coil substrate resistances; Coxt, Coxb, parasitic capacitance, and oxide capacitors; Cpn2 parasitic capacitance between the part of the core above the last foil at...`
  - p.7（`eddy_proximity`，149 字符）：`Figure 7 shows that the resistances Rst and Rsb increase as a function of frequency (skin effect) and similarly for the impedance (proximity effect).`
  - p.10（`current_crowding`，139 字符）：`By solving Maxwell’s equations, we can also visualize the electrical current density distribution in the planar toroidal transformer in 3D.`
  - p.12（`core_loss`，173 字符）：`In Equation (13), p represents the source term due to an internal heat generation [W/m3], and the subscript i corresponds to the nature of the material: copper, PCB, or air.`
  - p.13（`thermal`，183 字符）：`In Equation (15), λair is the air conductivity [W/mK)], n is the direction normal to the border [m], h0 is the air convection coefficient [W/(m2 K)], and T∞is the ambient temperature.`
- **可能用途（PM-DOS 推断，非作者结论）**：**平面环形（toroidal）变压器**的多物理场建模线索：FR4 基板/绝缘材料电特性表（p.3）、原边导体宽度 5.66 mm（p.5）、集总电路寄生电容/基板电阻表达式（p.6）、3-D Maxwell 电流密度与热方程边界条件（p.10–p.13）。可作为“非 EE/EI 磁芯的平面环形变压器”热-磁耦合建模的补充对照，但本批片段以公式/参数说明为主。
- **抽取瑕疵/核对提示**：本批 8 条片段**未包含**具体温升/损耗的数值结果；p.13 `thermal` 只是边界条件公式定义，不是热性能结果。关键词误标明显：p.5 的 `Rmagt 27.18 × 10−9 Ω` 是**磁阻**却被 `ac_resistance` 的 Ω 规则命中；p.3、p.6 的 `insulator/substrate`、p.12 的 `internal heat generation` 分别为材料表/公式，不是电气绝缘或磁芯损耗测量值；p.6 片段在 295 字符处截断；`λair is the air conductivity` 为原文热导率用词；需人工回原文 Table 1、图 7 及热结果图表核对材料参数、激励条件、仿真/实验温度与损耗数值。

### 2.3 W4401599270 — Splitting Conductors of Coils on PCB for AC-resistance Reduction

- **作者**：Shunsaku Nomoto, Shinjiro Shimura, Keisuke Kusaka, Takashi Takada；**主题/查询**：`pcb_winding_ac_resistance` / `PCB winding AC resistance proximity effect`；**类型**：article；**评分** 19.0（`+5:winding_loss +4:eddy_proximity +4:via +2:pcb +2:experiment +1:loss +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.jstage.jst.go.jp/article/ieejjia/13/6/13_L24000436/_pdf`（最终落地同 URL）；landing `https://doi.org/10.1541/ieejjia.l24000436`。
- **许可与 caution**：`license = null`（OpenAlex 未给出）；`license_note`：OpenAlex reported no license (null); publisher terms were NOT verified. Treat as metadata-only: short quote (<=300 chars), links and hashes only; no full text or PDF retained; do not redistribute。`warnings = ["license_missing_openalex_metadata_only"]`；`caution` 在通用提示外追加“No license reported by OpenAlex (null): publisher terms unverified; metadata-only, do not redistribute.”
- **PDF 指纹**：SHA-256 `17dd01b2eb9285d2f7279cee9554ae38fb6d52b2d89ecda9488c4a3261872339`（删除前 337,259 字节，`application/pdf;charset=UTF-8`）；共 2 页，扫描 2 页（第 2 页即遇到 References 标题）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.1（`via`，84 字符）：`Proposed Structure of Coils without Vias Figure 1 shows the proposed coil structure.`
  - p.2（`ac_resistance`，136 字符）：`Each AC-resistance value is obtained by dividing an equivalent series resistance measured with the LCR meter by the resistance at 1 kHz.`
  - p.2（`ac_resistance`，236 字符）：`Simulation results demonstrate that by employing the 12c coil shape and dividing the winding into three traces, the proposed approach achieves a resistance reduction of 16.7% and improves the quality factor by 11.0%, as conﬁrmed by FEM.`
  - p.2（`frequency`，95 字符）：`Table 3 shows the characteristics of the prototypes of the spiral and proposed coil at 100 kHz.`
  - p.2（`frequency`，40 字符）：`Table 3. Experimental results at 100 kHz`
  - p.2（`frequency`，84 字符）：`Table 2 shows the characteristics of the spiral and proposed coil at 100 kHz by FEM.`
  - p.2（`frequency`，31 字符）：`Table 2. FEM results at 100 kHz`
  - p.2（`ac_resistance`，65 字符）：`5. Experimental result of frequency characteristics of resistance`
- **可能用途（PM-DOS 推断，非作者结论）**：**本批最直接的 PCB 绕组 AC 电阻基准候选之一**：在不使用过孔的 PCB 线圈中把绕组分裂为 3 条走线并采用 `12c` 线圈形状，摘要/结论片段称 FEM 确认电阻降低 **16.7%**、品质因数提高 **11.0%**；实验方法片段明确以 LCR 表测等效串联电阻并除以 1 kHz 电阻值归一化，Table 2/3 分别对比 100 kHz 下 spiral 与 proposed 线圈的 FEM 与实测特性。可与 W3026964829、v017 的 PCB 绕组片段共同构成“线宽/导体分裂/邻近效应”候选对照。
- **抽取瑕疵/核对提示**：PDF 仅 **2 页**，可能是短篇/快报，需核对是否为完整论文；本批片段**没有抽到 Table 2/3 的具体电阻数值**，只抽到表题与 16.7%/11.0% 的 FEM 结论，需人工回原文表格；`16.7%`、`11.0%` 被原文明确标为 **FEM 仿真结果**（`as conﬁrmed by FEM`），不是实测值，实测结果需查 Table 3；`without Vias` 是结构特征，不要误读为过孔电流数据；`conﬁrmed` 为连字；`12c` 线圈形状与三条走线的几何尺寸、铜厚、线圈匝数、激励电流、100 kHz 测试条件均需回原文核对；许可证为 `null`，仅可保存短引文与元数据，**不得再分发**。

### 2.4 W2790123531 — THE INFLUENCE OF DIELECTRIC THICKNESS ON THE POWER BANDWIDTH OF PLANAR TRANSFORMERS

- **作者**：Hyma Harish Vallabhapurapu, Ivan William Hofsajer；**主题/查询**：`emc_parasitics` / `planar transformer parasitic capacitance leakage inductance`；**类型**：article；**评分** 17.0（`+6:planar +3:leakage +3:parasitics +2:pcb +2:simulation +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.jpier.org/pierc/pierc80/13.17111803.pdf`（最终落地同 URL）；landing `https://doi.org/10.2528/pierc17111803`。
- **许可与 caution**：`license = null`（OpenAlex 未给出）；`license_note`/`caution` 同 §2.3 的 metadata-only / do not redistribute 口径；`warnings = ["license_missing_openalex_metadata_only"]`。
- **PDF 指纹**：SHA-256 `175586bcb2797dc68849cea070e2206ef3f9b162117b634b565dab1f79588a04`（删除前 250,794 字节，`application/pdf`）；共 15 页，扫描 14 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.1（`emc_parasitics`，189 字符）：`Several articles [8, 19, 20] state that the bulk of research is focused on the modeling and optimizing of losses and leakage inductance, with little consideration for parasitic capacitance.`
  - p.2（`insulation`，297 字符，截断）：`Trade-oﬀbetween leakage inductance, losses and stray capacitance has been investigated to some extent in [8], and in [4] the authors deﬁne a ‘ﬁgure-of-trouble’ product LC as being the product of leakage inductance and parasitic capacitance, since both quantities are dependent on the dielectric...`
  - p.10（`ac_resistance`，260 字符）：`PARAMETER VALUE (optimized) VALUE (non-optimized) μr/ϵr – 1000/5 Lmin – 2.71 µH L1 51.5 µH 44.4 µH RL – 12 Ω t 0.156 mm 0.4 mm fmax 286 MHz 58.5 MHz bw – 1 mm lw – 2.23 mm lc – 14 mm lm 12.20 mm 14.14 mm Lk 214 nH 549 nH C1 2 pF 0.75 pF Ck 10.3 pF 4 pF C2 – ≈0`
  - p.10（`insulation`，104 字符）：`9(b) & Table 5 that the bandwidth is optimized when an optimum dielectric thickness of 0.156 mm is used.`
  - p.11（`insulation`，239 字符）：`The bandwidth of the transformer (as was deﬁned in Section 3) has been described analytically as functions of the intrinsic electromagnetic parasitics (stray capacitance and leakage inductance), which are functions of dielectric thickness.`
  - p.4（`insulation`，151 字符）：`Figure 3. Simulated voltage distribution along the length of a 4-layer winding with a dielectric separation of 0.4 mm and an applied voltage of 1Vpeak.`
- **可能用途（PM-DOS 推断，非作者结论）**：**本批最值得优先人工核对的寄生参数/介电层厚度候选**。围绕平面变压器**功率带宽**与寄生电容/漏感的折中：p.2 引用“figure-of-trouble”乘积 LC；p.10 表 5 对照优化/非优化设计：介电厚度 `t = 0.156 mm` vs `0.4 mm`，`fmax = 286 MHz` vs `58.5 MHz`，漏感 `Lk = 214 nH` vs `549 nH`，电容 `C1 = 2 pF` vs `0.75 pF`、`Ck = 10.3 pF` vs `4 pF`，并给出 `μr/ϵr = 1000/5`、`L1/Lmin` 等；p.11 将带宽解析表示为介电厚度的函数。适合作为 PM-DOS 寄生参数/带宽权衡（与 EMC/绝缘厚度相关）的候选对照。
- **抽取瑕疵/核对提示**：p.10 表格文本层被压成单行，`μr/ϵr`、`Lmin`、`RL`、`C2 ≈ 0` 等列对齐与表头含义必须回原文 Table 5 核对；`t`、`bw`、`lw`、`lc`、`lm` 等符号定义需查正文；`fmax 286/58.5 MHz` 来自仿真的 2:4 变压器模型（p.5 提到 FEKO 仿真与 Table 2/3 规格），**不是实测样机带宽**；`insulation` 标签多由 `dielectric` 词命中，并非全部是绝缘耐压/局放数据；`ac_resistance` 标签是表格片段含 Ω/µH 触发，并非 AC 电阻测量；`Trade-oﬀ`/`ﬁgure`/`deﬁned` 为连字排版；许可证 `null`，metadata-only，不得再分发。

### 2.5 W4399357615 — Thermal Resistance Modeling for the Optimal Design of EE and E/PLT Core-Based Planar Magnetics

- **作者**：Reda Bakri, Xavier Margueron, Philippe Le Moigne, Nadir Idir；**主题/查询**：`planar_thermal_loss_measurement` / `planar transformer thermal loss measurement`；**类型**：article；**评分** 15.0（`+6:planar +3:thermal +2:experiment +1:loss +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.mdpi.com/1996-1073/17/11/2755/pdf?version=1718163786`（最终落地 `https://mdpi-res.com/d_attachment/energies/energies-17-02755/article_deploy/energies-17-02755-v3.pdf?version=1718163786`）；landing `http://dx.doi.org/10.3390/en17112755`。
- **许可与 caution**：`license = cc-by`，`license_note`/`caution` 同 §2.1 的 CC-BY 通用口径，`warnings = []`。
- **PDF 指纹**：SHA-256 `8de9d9aa5804d68165a11c227047fd79925ec3c0208109c0ce32e1410660dc6b`（删除前 3,469,953 字节，`application/pdf`）；共 18 页，扫描 17 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.3（`insulation`，243 字符）：`Thermal conductivities used for the FEM simulation are listed in Table 1. For the windings, copper and insulator are considered a homogenous material with two different thermal conductivities [18]: a transverse one (Kxy) and a normal one (Kz).`
  - p.4（`insulation`，125 字符）：`Three insulator thickness values (0.2 mm, 0.3 mm, and 0.4 mm) are tested (Table 2). The thermal conductivity is 380 W·m−2·K−1`
  - p.4（`core_loss`，161 字符）：`Only a quarter of the transformer is simulated thanks to the symmetry (Figure 4). The copper and core losses are both equal to 1.5 W for the transformer quarter.`
  - p.5（`insulation`，290 字符，截断）：`Based on the case 1 (Table 2), with 0.2 mm for the copper and the insulator thicknesses, three other cases have been studied: • Case 4, where the total losses are localized in the core; • Case 5, where the losses are split between the core and the winding; • Case 6, where the losses are...`
  - p.6（`ac_resistance`，193 字符）：`For E/PLT32, thermal resistance values vary from 17 ◦C/W (Rth_ZhaNgo) to 28 ◦C/W (Rth_Hur) for 1 W losses while for 4 W, models give values between 13.5 ◦C/W (Rth_ZhaNgo) and 28 ◦C/W (Rth_Hur).`
  - p.10（`ac_resistance`，294 字符，截断）：`In order to highlight the benefits of such a thermal resistance model that considers power losses and ambient temperature, the temperature differences obtained with models from the literature and results from CFD-based simulations are calculated for each value of power losses (3): Tdi f f =...`
  - p.14（`ac_resistance`，260 字符）：`For testing the validity of the thermal resistance model, the losses inside the component need to vary from 1 W to its maximal power (Table 5). In order to generate different loss values, the transformer prototype is tested with a secondary in an open circuit.`
  - p.14（`frequency`，158 字符）：`With these probes, the delay is below 9 ns and the measurement error is below 7% for a 40 V-100 kHz frequency voltage excitation applied to the planar device.`
- **可能用途（PM-DOS 推断，非作者结论）**：**本批最值得优先人工核对的平面磁件热阻建模候选**。给出 EE 与 E/PLT 磁芯平面磁件的热阻建模与实验验证线索：四分之一对称模型下铜损与磁芯损耗各 1.5 W（p.4）；E/PLT32 在 1 W 损耗时热阻 17 °C/W（`Rth_ZhaNgo`）至 28 °C/W（`Rth_Hur`），4 W 时 13.5–28 °C/W（p.6）；绝缘层厚度 0.2/0.3/0.4 mm 敏感性（p.4）；实验通过副边开路产生 1 W 至最大功率的不同损耗，并用延时 <9 ns、误差 <7% 的探头在 40 V–100 kHz 下测量（p.14）。可与 v017 curated 的热阻基准（Fineline 193 K/W、TI 261 K/W 等）共同作为热模型验证候选。
- **抽取瑕疵/核对提示**：`insulation` 标签命中的 `insulator` 是**热绝缘/灌封层**，不是电气绝缘耐压数据；`ac_resistance` 标签命中的是 `thermal resistance`（°C/W），**不是**绕组 AC 电阻；p.4 原文写热导率 `380 W·m−2·K−1`，量纲疑似排版/文本层问题，需回原文 Table 1 核对（常见应为 W·m⁻¹·K⁻¹）；p.5 与 p.10 片段分别在 290/294 字符处截断；`17–28 °C/W` 是文献热阻模型（ZhaNgo/Hur）对比值，不是单一实测值；需核对磁芯尺寸（EE、E/PLT32）、损耗施加方式、环境温度、自然/强制对流条件及样机测点位置。

### 2.6 W3026964829 — Optimizing AC Resistance of Solid PCB Winding

- **作者**：Minh Huy Nguyen, Handy Fortin Blanchette；**主题/查询**：`pcb_winding_ac_resistance` / `PCB winding AC resistance proximity effect`；**类型**：article；**评分** 19.0（`+5:ac_resistance +4:eddy_proximity +2:pcb +2:simulation +2:experiment +1:loss +1:license_present +1:cc_by +1:article_or_conference`）。
- **链接**：OpenAlex OA/PDF URL `https://www.mdpi.com/2079-9292/9/5/875/pdf?version=1590397385`（最终落地 `https://mdpi-res.com/d_attachment/electronics/electronics-09-00875/article_deploy/electronics-09-00875.pdf?version=1590397385`）；landing `http://dx.doi.org/10.3390/electronics9050875`。
- **许可与 caution**：`license = cc-by`，`license_note`/`caution` 同 §2.1 的 CC-BY 通用口径，`warnings = []`。
- **PDF 指纹**：SHA-256 `a5bbc5d83a424dec875181ee589ddd815c1b28df02745d27e9798f64335e39d1`（删除前 5,983,755 字节，`application/pdf`）；共 18 页，扫描 17 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.1（`ac_resistance`，258 字符）：`3-D ﬁnite element simulations of 3, 7 and 10-Turn windings, which are divided into 3 groups with the same footprint, are presented to investigate the lowest AC resistance when the track width varies from 3 mm to 5 mm and the frequency range is up to 700 kHz.`
  - p.1（`winding_loss`，162 字符）：`However, using very thin copper layers require windings with larger track width, which causes eddy effects and increases winding losses at high frequencies [1,2].`
  - p.3（`dowell`，157 字符）：`The skin effect occurs when the dimensions of the conductor are larger than skin depth and can be readily calculated using Dowell’s equations with 1-D model.`
  - p.7（`ac_resistance`，126 字符）：`σ = 50.65 × 106(Ω·m)−1 and dielectric relative permeability 1.5 is employed in all designs to directly compare AC resistances.`
  - p.7（`ac_resistance`，221 字符）：`It can be seen the smallest AC resistance is achieved when the track width is equal to 5 mm and its Fr deviation is between 0 to 0.1 compared to optimal values in Table 1 (the blue solid line) in all computed frequencies.`
  - p.7（`ac_resistance`，175 字符）：`At 100 kHz, all 5 windings have Fr less than the optimal value, therefore, AC resistance is largely inﬂuenced by skin effect and tends to decrease when increasing track width.`
  - p.13（`ac_resistance`，181 字符）：`The experimental results are compared to simulations showing the difference under 5% and the 4.2 mm is the lowest AC resistance winding in the range of frequency 200 kHz to 700 kHz.`
- **可能用途（PM-DOS 推断，非作者结论）**：**本批最值得优先人工核对的 PCB 绕组 AC 电阻定量候选**。3-D FEM 扫描 3/7/10 匝、分为 3 组同占位绕组，线宽 3–5 mm、频率至 700 kHz，目标是找最低 AC 电阻；p.7 称 5 mm 线宽在全部计算频点得到最小 AC 电阻（相对 Table 1 最优值 Fr 偏差 0–0.1），100 kHz 下 AC 电阻主要受集肤效应影响并随线宽增加而下降；p.13 称实验与仿真差异 <5%，`4.2 mm` 绕组在 200–700 kHz 范围 AC 电阻最低。可与 W4401599270 及 v017 的 PCB 绕组片段形成“线宽优化/集肤-邻近效应转变”的候选对照。
- **抽取瑕疵/核对提示**：p.1 片段是摘要式方法描述，未含具体电阻数值；p.7 `Fr`（AC/DC 电阻比）、最优值/Table 1 表体未抽到；p.7 电导率单位在文本层写作 `(Ω·m)−1`（物理上应为 S/m），`dielectric relative permeability 1.5` 疑为相对介电常数（原文用词需核对）；p.13 实验与仿真 `<5%` 与 `4.2 mm` 最优需核对铜厚、绕组分组方式、激励电流/温度、LCR/阻抗分析仪测量方法；`3-D ﬁnite`/`inﬂuenced` 为连字；需人工回原文 Table 1–3、Figure 与实验章节核对量测 vs 仿真。

## 3. 最值得后续人工 curation 的候选与缺口

**优先人工核对（按本轮片段信息量排序，均为 PM-DOS 推断，非作者结论）**：

1. **W3026964829（PCB 实心绕组 AC 电阻优化）** — 3-D FEM + 实验：3/7/10 匝分组绕组、线宽 3–5 mm、至 700 kHz、5 mm 给出最小 AC 电阻、实验与仿真差 <5%、4.2 mm 在 200–700 kHz 最低。适合补 PCB 绕组 AC 电阻/线宽设计基准；需核对铜厚、激励与量测条件。
2. **W4399357615（EE / E/PLT 平面磁件热阻建模）** — 1.5 W 四分之一模型损耗、E/PLT32 在 1 W 时 17–28 °C/W、4 W 时 13.5–28 °C/W、绝缘层厚 0.2–0.4 mm、副边开路损耗扫描实验与探头指标（<9 ns、<7%、40 V–100 kHz）。适合补热阻 `R_th` 候选；需核对模型/实测区分和边界条件。
3. **W7171980214（平面集成磁件综述）** — 绝缘/局放、EMC/寄生参数、热与多端口电流的索引价值最高：p.15 4 kW/500 kHz DAB 电容 16 nF → 400 pF / 漏感 80 nH → 150 nH（引用 [67]）；p.18 PWM 脉冲下 litz/PCB 绕组局放研究（引用 [76]）。**均为二次引用**，需回原始文献建基准。
4. **W4401599270（PCB 线圈分裂导体降 AC 电阻）** — 无过孔结构、3 条走线 + `12c` 线圈，FEM 电阻降低 16.7%、Q 提升 11.0%（100 kHz）；实测 Table 3 与表体数值未抽到。短篇（2 页）且许可证 `null`（metadata-only）。
5. **W2790123531（介电层厚度 vs 功率带宽）** — 介电厚度 0.156 mm vs 0.4 mm、`fmax` 286 MHz vs 58.5 MHz、`Lk` 214 nH vs 549 nH、`C1` 2 pF vs 0.75 pF、`Ck` 10.3 pF vs 4 pF；仿真（FEKO）而非实测，许可证 `null`。
6. **W4398209732（平面环形变压器磁热行为）** — 本批片段以公式/材料表为主，定量结果未抽到；作为平面环形拓扑线索，建议人工查 Table 1、图 7 与热结果图。

**已入队但未尝试（`not_attempted`，14 个；未尝试 ≠ 不可用，许可与内容均未核验）中较值得后续考虑的候选**：

| 候选 ID | 年份 | 主题 | 评分 | OpenAlex 许可证 | DOI | 标题/去向 |
|---|---:|---|---:|---|---|---|
| `W7204226120` | 2026 | `emc_parasitics` | 15.0 | `cc-by` | `10.1109/tie.2026.3713557` | Parasitic Capacitance in Planar Transformers: Impact on Turn-off Switching Dynamics…（IEEE TIE，OA PDF `ieeexplore.ieee.org/.../11667702.pdf`） |
| `W2947705590` | 2019 | `matrix_planar_transformer` | 15.0 | `other-oa` | `10.1109/apec.2019.8722279` | Design of a Low-Capacitance Planar Transformer for a 4 kW/500 kHz DAB Converter（HAL PDF） |
| `W4200440402` | 2021 | `planar_thermal_loss_measurement` | 15.0 | `cc-by` | `10.32397/tesea.vol2.n2.1` | Construction and Simulation of a Planar Transformer Prototype |
| `W4398249780` | 2024 | `planar_thermal_loss_measurement` | 13.0 | `other-oa` | `10.1109/jestpe.2024.3404619` | A Modified Area Product-Based Design for High-Frequency Planar Transformer Including Temperature Rise（HAL PDF） |
| `W1853148486` | 2011 | `emc_parasitics` | 13.0 | `null` | `null` | Design methodology for the control of planar transformer parasitics（学位论文，Memorial University） |
| `W2162975516` | 2007 | `matrix_planar_transformer` | 13.0 | `null` | `10.2172/945896` | Planar LTCC transformers for high voltage flyback converters（OSTI 报告，命中 `insulation_pd` +5） |
| `W4386913304` | 2023 | `matrix_planar_transformer` | 13.0 | `cc-by` | `10.3390/en16186757` | Design of Planar Transformers for LLC Converters in High Power Density On-Board Chargers for EVs（Energies） |
| `W3024813830` | 2020 | `pcb_winding_ac_resistance` | 11.0 | `null` | `10.1007/s42452-020-2880-3` | A method to determine winding losses in integrated inductors and separate skin and proximity effects |
| `W7117997303` | 2025 | `planar_thermal_loss_measurement` | 11.0 | `cc-by-nc-nd` | `10.30941/cestems.2025.00038` | Three-Dimensional Thermal Network Modeling and Temperature Rise Prediction of Nanocrystalline High-Frequency Transformer（NC/ND 限制） |

（另有 `W2186319794`、`W2755008568`、`W2997526581`、`W1674641311` 等 5 个队列候选中未列入上表；全部 25 个队列候选及 26 个低于阈值候选的评分/理由/处置都在 manifest `candidates[]` 与 `attempt_queue_order` 中。）

**本批覆盖缺口（如实）**：

- **矩阵平面变压器（matrix planar transformer）**：本轮 **0 篇选中**。两个高相关候选下载失败——`W2994634666`（Modelling and optimisation of planar matrix transformer for high frequency regulated LLC converter，DOI `10.1049/iet-pel.2019.0397`，Wiley/ietresearch 直链 **HTTP 403**）与 `W4321022095`（Integrated Fractional-Turn Planar Transformer for MHz and High-Current Applications，DOI `10.1109/tpel.2023.3244846`，IEEE 直链 **HTTP 404**）；`W2947705590`、`W2162975516`、`W4386913304` 在队列中因 6 篇上限未尝试。脚本未尝试备用 OA location，需下一轮或人工从其他合法 OA 入口获取。
- **平面变压器绝缘/局部放电**：查询 4 返回 9 个 OA 且有 PDF 的候选，但多数是油浸/浇注树脂/电网变压器局放诊断或 UHF 传感/模式识别（经新增扣分后低于阈值或 7–10 分），本批仅选中综述 `W7171980214`；其中局放段落（p.18，Guo 等，引用 [76]）是**二次引用**，**没有抽到平面变压器一次实验的局部放电起始电压/寿命/绝缘厚度定量基准**。`W2162975516`（LTCC 高压反激平面变压器）未尝试。
- **EMC/EMI/屏蔽**：EMC 主题两条查询最终选中 `W2790123531`（寄生参数/功率带宽，仍是仿真）与综述中的电容/屏蔽叙述；**没有抽到平面变压器传导/辐射 EMI 实测频谱或屏蔽效能数值**。`W1674641311`（EMI 滤波器与屏蔽）与 `W4411494948`（EV PCB EMI 综述）在评分后低于阈值/未进入队列，`W2997526581`（非隔离 DC-DC 传导 EMI 综述）在队列未尝试。
- **过孔热/电流（via thermal/current）**：查询 7 返回 8 个 OA 且有 PDF 的候选，但多数是通用 PCB 热/嵌入式无源件/生物微反应器等非磁件论文，被新增的磁件上下文/生物医学扣分压到阈值以下（如 `W4406170884` TLPS 浆料 5.0 分、`W4313898453` DNA 微反应器 −11.0 分、`W3032116819` PCB 沉积物 −13.0 分）；本轮 **0 篇过孔专题论文选中**，48 条片段中没有过孔电流承载/热阻定量基准，仅在综述（p.13 提到 vias）和 W4401599270（`without Vias` 结构）出现定性提及。
- **已覆盖较好的方向**：PCB 绕组 AC 电阻（`W4401599270`、`W3026964829` + 综述）、平面磁件热阻/热建模（`W4399357615`、`W4398209732`）、寄生参数/介电层厚度（`W2790123531` + 综述）。

**其他限制**：

- 自动关键词/数字启发式可能**误标**（例如把磁阻/热阻/表格中的 Ω 标成 `ac_resistance`，把热绝缘 `insulator` 或 `dielectric` 标成 `insulation`）或**漏选**表格正文；每篇最多 8 条、每条 ≤300 字符，长句会被截断（`...`）。
- `page` 是 PDF 物理页序号，不是期刊印刷页码；扫描版无文本层的 PDF 会记为 `no extractable text layer`（本轮未遇到，解析失败 0）。
- 评分启发式可能**误伤**相关论文（如 §1.4 的 `W7166055021`），低于阈值 ≠ 无关；未尝试 ≠ 不可用。
- 许可证信息仅按 OpenAlex 元数据照录，未做法务核验；`license = null` 的 2 篇（W4401599270、W2790123531）按 metadata-only 处理，仅保留 ≤300 字符短引文与哈希/元数据，不得再分发；本仓库不保存任何 PDF/全文。
- 本批结果仅代表 2026-12-29 UTC 一次 OpenAlex 查询快照；OpenAlex 存在 429 限流、OA 直链可能 403/404/返回 HTML，换时间或换入口结果可能不同。

## 4. 下载/解析失败与 429 重试（如实记录）

### 4.1 下载失败（5 次；均已落盘哈希、删除并校验不存在）

| 尝试 # | 候选 ID | 标题 | DOI | 主题 | HTTP | 失败原因 | 落盘字节 / SHA-256（删除前） | 清理 |
|---:|---|---|---|---|---:|---|---|---|
| 1 | `W2528279108` | Developments for the high frequency power transformer design and implementation（dissertation, 2003） | `null` | `planar_thermal_loss_measurement` | 200 | 响应体不以 `%PDF-` 开头（Aalto 下载页 HTML） | 7,492 B / `e73a670e79549f2af16f9e37c1f9d4e8fa9e862daada6fc0ea5e469faa85bcf1` | 已删除、`verified_absent=true` |
| 2 | `W2768437074` | Application of extremum co-energy principle for homogenizing current distribution in parallel-connected windings in transformers…（conference-paper） | `10.23919/epe17ecceeurope.2017.8099115` | `pcb_winding_ac_resistance` | 403 | HTTP 403（九州大学机构库直链） | 919 B / `42665d9982e6e33963705092cfdf54731d37402dc4ca744a17f7667a89281e41` | 已删除、`verified_absent=true` |
| 4 | `W7214071596` | A Novel High-Flexibility PCB-Based Planar Transformer with Split Cores: Design Methodology for Independent Inductance and Capacitance Control（article, cc-by） | `10.1109/tpel.2026.3735781` | `emc_parasitics` | 200 | 响应体不以 `%PDF-` 开头（`oa.upm.es` 重定向页 HTML） | 7,100 B / `5d3ed299fd0c5df5debe99ce0cce495aa376b27e8f844e68874af64c4a695f0f` | 已删除、`verified_absent=true` |
| 5 | `W2994634666` | Modelling and optimisation of planar matrix transformer for high frequency regulated LLC converter | `10.1049/iet-pel.2019.0397` | `matrix_planar_transformer` | 403 | HTTP 403（Wiley `pdfdirect`） | 5,584 B / `e2543fc5244e763769a445b85e1d8f00c14c2c89edeec6c83db8472d2aae9576` | 已删除、`verified_absent=true` |
| 9 | `W4321022095` | Integrated Fractional-Turn Planar Transformer for MHz and High-Current Applications（article, cc-by） | `10.1109/tpel.2023.3244846` | `matrix_planar_transformer` | 404 | HTTP 404（IEEE 直链） | 16,968 B / `db867e64fd4f9c9b3cb0f85c11fc6f0eec830181e023d3338a4634aaf1478ce5` | 已删除、`verified_absent=true` |

- 解析失败 **0**（6 篇下载成功均解析出 8 条片段，无 `no text layer`、无 `no numeric/keyword snippets`）；删除失败 **0**；无 PDF 级 429（`downloads.details[].download_retry_events` 全部为空）。
- 失败尝试的响应体同样落盘、计算 SHA-256 并删除，计入 `cleanup.total_bytes_deleted`（38,063 字节）。

### 4.2 查询阶段 429 重试（共 10 次，全部最终成功）

| 查询 | 尝试次数 | 429 重试次数 | 退避（s） | 最终状态 |
|---|---:|---:|---|---|
| `planar transformer temperature rise thermal analysis` | 3 | 2 | 30.0, 30.0 | OK 200 |
| `PCB winding AC resistance proximity effect` | 3 | 2 | 30.0, 30.0 | OK 200 |
| `planar transformer insulation partial discharge` | 3 | 2 | 30.0, 30.0 | OK 200 |
| `planar transformer EMC electromagnetic interference shielding` | 4 | 3 | 30.0, 30.0, 30.0 | OK 200 |
| `matrix planar transformer design` | 2 | 1 | 30.0 | OK 200 |

其余 3 条查询 1 次成功。完整重试历史（含每次 429 错误文本）在 manifest `queries[].retry_events`。
