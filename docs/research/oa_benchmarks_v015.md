# 开放获取文献数值片段摘录 V0.1.5（OA benchmark snippets v015）

- **运行标识**：`retrieved_at = 2026-12-28T12:28:30+00:00`，`generated_at = 2026-12-28T12:34:07+00:00`（UTC，manifest 记录）
- **结果摘要**：OpenAlex 9/9 个定向查询成功（8 个主题分组）；去重后 62 个候选（均满足 `is_oa=true` 且有 OA `pdf_url`）；按规则排除 7 个 v013/v014 已处理 DOI、13 个低于评分阈值，42 个进入尝试队列；实际下载尝试 9 次；**6 篇解析成功**（每篇 8 条片段，共 **48 条**）；3 篇下载失败（HTTP 403 ×2、HTTP 404 ×1）；无解析失败、无删除失败；全部 9 个落盘文件（6 个 PDF + 3 个错误响应体）均已删除并校验不存在，合计删除 **10,245,352 字节**（约 9.77 MiB）。
- **数据文件**（本次新增，仅短片段与元数据，无 PDF/全文）：
  - `datasets/literature/oa_benchmark_extracts_v015.jsonl`（48 行，58,474 字节，SHA-256 `dda855c2be401b018662ce87f78d0f1cc7439be5877fa5948cc62431c3798ea8`）
  - `datasets/literature/oa_benchmark_manifest_v015.json`（115,720 字节，SHA-256 `ae10cf95d599fe37158dfe40c88e8f9d8ac2c46b4b19ee89871279bed563be86`）
- **脚本与测试**：
  - `scripts/extract_oa_benchmarks_v015.py`（可复用 `scripts/extract_oa_literature_data.py` 的 OpenAlex 查询 / OA PDF 下载 / 短片段抽取 / 清理逻辑，面向 V0.1.5 主题做了以下扩展：9 条定向查询、8 条片段上限、`core_loss` / `dowell` / `thermal` / `llc_resonant` / `leakage_inductance` 关键词类别、v013/v014 已处理 DOI 排除、OpenAlex 429/5xx 退避重试、`pages_with_text` 文本层诊断）
  - `tests/test_oa_benchmark_extraction_v015.py`（21 个离线测试，不联网）
- **证据状态**：JSONL 每条记录的 `interpretation_status` 均为 `UNVERIFIED_SNIPPET_NOT_CURATED`、`status = "UNVERIFIED"`。**该 JSONL 是自动抽取的原文短片段数据，不是人工复核后的基准点，不是作者结论，不是设计规则，不得直接进入模型训练/校准或冒充 `curated_benchmark_points_v014.jsonl` 一类的整理基准**；任何后续整理都必须回原文核对单位、工况、公式/表格上下文与页码后再单独建表。

## 1. 方法

脚本：`scripts/extract_oa_benchmarks_v015.py`（仅使用 OpenAlex API；PyMuPDF 1.27.2.3 解析文本；未使用 arXiv API）。

1. **查询**（9 条，8 个主题分组；`GET https://api.openalex.org/works`，参数 `search=<query>`、`filter=is_oa:true`、`sort=relevance_score:desc`、`per-page=10`；查询间隔 0.5 s，429/5xx 时按 `Retry-After` 或 2/5/10 s 退避重试，最多 4 次）：

   | # | 查询 | 主题分组 | OpenAlex `count` | 返回 | OA 且有 `pdf_url` | 过滤掉 |
   |---:|---|---|---:|---:|---:|---:|
   | 1 | `planar transformer winding loss measurement` | `planar_winding_loss_measurement` | 4,124 | 10 | 6 | 4 |
   | 2 | `planar transformer AC resistance` | `planar_ac_resistance` | 7,668 | 10 | 6 | 4 |
   | 3 | `matrix planar transformer LLC measurement` | `matrix_planar_llc` | 893 | 10 | 10 | 0 |
   | 4 | `PCB via current crowding thermal` | `pcb_via_current_crowding_thermal` | 1,681 | 10 | 10 | 0 |
   | 5 | `core loss ferrite planar transformer` | `core_loss_ferrite_planar` | 2,592 | 10 | 6 | 4 |
   | 6 | `Dowell foil winding loss measurement` | `dowell_foil_winding_loss` | 238 | 10 | 8 | 2 |
   | 7 | `planar transformer eddy current loss finite element` | `planar_eddy_current_fea` | 1,986 | 10 | 8 | 2 |
   | 8 | `planar transformer LLC resonant converter prototype` | `planar_llc_resonant_prototype` | 821 | 10 | 6 | 4 |
   | 9 | `gapped foil winding fringing field inductor loss` | `dowell_foil_winding_loss` | 446 | 10 | 9 | 1 |

   合计返回 90 条（`status = OK` 9 条），其中 OA 且有 `pdf_url` 69 条，过滤掉 21 条（非 OA 或无 OA PDF URL）；按 DOI（无 DOI 时按规范化标题）跨查询去重后得到 **62 个候选**。候选元数据（标题、作者≤6、年份、DOI、arXiv ID、OA URL、landing page、PDF URL、许可证、类型、来源、主题、评分及理由）完整写入 manifest 的 `candidates`。
2. **严格候选过滤**：仅当 `open_access.is_oa == true`，且 `best_oa_location`、某个 `locations[]`（`is_oa == true`）或 `primary_location`（`is_oa == true`）提供非空 `pdf_url` 时才进入候选；非 OA location 上的 PDF 链接一律不用。
3. **v013/v014 已处理 DOI 排除**（`load_prior_exclusions`，可用 `--ignore-prior-exclusions` 关闭；实际排除 7 个，均保留在 manifest 的 `excluded_known_candidates` 与 `candidates[].disposition = "excluded_prior_version"`）：
   - 已人工整理入 v014 基准（1 个）：`10.3390/electronics15102032`（Xie 2026，`W7160849916`）。
   - 已在 v013 抽取过片段（3 个）：`10.1109/ojpel.2021.3137016`、`10.1109/apec48139.2024.10509410`、`10.3390/act14090424`。
   - 在 v013 已尝试但失败（3 个，避免重复撞已知失效 URL）：`10.1109/tpel.2022.3203515`（HAL 403）、`10.1051/jp4:1997149`（HAL 403）、`10.14243/jsaem.28.128`（J-STAGE 文本层不可用）。
4. **评分与尝试顺序**：按标题+摘要关键词加权评分（平面变压器/平面磁件 +6，绕组损耗/AC 电阻/磁芯损耗 +5，Dowell/Ferreira +4，涡流/邻近效应 +4，电流分布 +4，过孔 +4，热模型 +3，漏感 +3，LLC/谐振 +2，PCB +2，交错/并联 +3，FEA/仿真 +2，样机/实测 +2，损耗降低 +2，`loss` +1，许可证 +1（CC-BY 系再 +1），期刊/会议论文 +1；对电机/生物/无线供电/扬声器/超导/天线/电镀/LLM 基准/罗氏线圈/电迁移/光反应器/无损检测/荣誉学位论文等无关命中扣分）。仅尝试评分 ≥ 6.0 的候选；按主题分组、组内按评分降序，轮询各主题生成队列。本次 13 个候选低于阈值（`below_score_threshold`，评分 ≤5.0，未下载），42 个进入队列；按队列顺序尝试 9 次后达到 6 篇上限（`stop_reason = max_papers_reached`，`max_download_attempts = 18` 未用尽）。**未尝试（`not_attempted`，33 个）不等于不可用**。
5. **下载与哈希**：PDF 流式下载到外部临时目录 `%TEMP%\oa_pdfs_v015\`（manifest 仅记占位符 `<TEMP>/oa_pdfs_v015`，不记本机绝对路径；文件名 `<OpenAlex ID>.pdf`）；对落盘文件计算 SHA-256 与字节数并检查是否以 `%PDF-` 开头；非 200 响应（如 403/404 HTML）也会落盘（≤1 MiB）、记录、哈希后删除。仓库内不保存 PDF。
6. **文本抽取与短片段**：PyMuPDF 读取页文本块，块内空白归一化、断词连字符合并；遇到 `References` / `Bibliography` 标题即停止扫描；按句子/≤300 字符窗口切分（单条硬上限 **300 字符**，超长截断加 `...`）。仅保留“含阿拉伯数字 + 命中强关键词类别”的片段。类别（优先级顺序）为 `ac_resistance`、`core_loss`、`dowell`、`winding_loss`、`current_crowding`、`via`、`thermal`、`eddy_proximity`、`llc_resonant`、`leakage_inductance`、`frequency`、`table`、`simulation`、`experiment`、`geometry`（`geometry` 单独不算强关键词）。先按类别覆盖各取 1 条最佳，再按启发式分数（类别数、数字/单位密度等）补足，每篇最多 **8 条**，最后按物理页序输出。
7. **页码与文本层诊断**：`page` 为 1 起始的 **PDF 物理页序号**（非期刊印刷页码），最多扫描前 60 页；每篇另记 `pages_scanned`、`pages_with_text`、`stopped_at_references`。若 `pages_with_text = 0` 则记 `no extractable text layer`，与“有文本层但无匹配片段（`no numeric/keyword snippets matched`）”区分开。
8. **清理**：无论下载/解析成功与否，每次尝试后立即删除落盘文件；manifest 的 `cleanup.files[]` 记录每次尝试的 `attempt_index`、`candidate_id`、`filename`、占位符 `path`（`<TEMP>/oa_pdfs_v015/<filename>`）、`bytes`、`sha256`、`existed_before_delete`、`deleted`、`verified_absent`、`deleted_at`、`error`；运行结束再列 `remaining_files_in_work_dir` 并给出 `verified_absent_after_run`。本次 `remaining_files_in_work_dir = []`、`all_files_verified_absent = true`、`verified_absent_after_run = true`、`deleted_file_count = 9`、`total_bytes_deleted = 10,245,352`。
9. **持久化**：`oa_benchmark_extracts_v015.jsonl` 每行固定 23 个字段：`record_id, source_type, status, title, authors, year, doi, openalex_id, openalex_url, oa_url, pdf_url, license, page, keyword, quote, quote_char_count, pdf_sha256, pdf_bytes, pdf_deleted, retrieved_at, interpretation_status, usage, doc_ref`。其中 `quote` 为 ≤300 字符的原文短片段，`openalex_id` 为 OpenAlex 短 ID（如 `W7166848645`），`usage` 明确写“uncurated raw snippet for manual benchmark curation only; not a validated benchmark”，`doc_ref` 指向本文档。`license` 取自 OpenAlex 的 OA location（`null` 表示 OpenAlex 未给出）；不保存任何整篇论文文本或 PDF。

## 2. 实际选中的论文（6 篇，每篇 8 条片段）

许可证取自 OpenAlex 的 OA location 字段（未单独做法务核验）。所有 PDF 已在扫描后删除，下表字节数与 SHA-256 为删除前计算值；最终落地 URL 来自 `downloads.details[].final_url`。

| # | OpenAlex ID | 标题 / 年份 / 来源 | DOI | 许可证（OpenAlex） | PDF 字节数 | 页数（扫描/有文本） | 片段数 |
|---|---|---|---|---|---:|---|---:|
| 1 | `W7117370248` | Integrated decouple inductance winding planar transformer for LLC converter (2025), *Journal of Measurement Control and Automation* | `10.64032/mca.v29i4.340` | `cc-by-nc-nd` | 1,374,365 | 8 / 7 / 7 | 8 |
| 2 | `W7166848645` | Design, FEA-Based Physical Insights, and Experimental Verification of a Planar Transformer for Two-Switch Flyback Converters (2026), *Eletrônica de Potência* | `10.18618/rep.e202623` | `cc-by` | 1,146,247 | 10 / 10 / 10 | 8 |
| 3 | `W7247876727` | THERMAL ANALYSIS OF PRINTED CIRCUIT BOARDS UNDER HIGH-CURRENT OPERATING CONDITIONS (2026), *Journal of Engineering Education and Practice* | 无 DOI | `cc-by` | 824,600 | 13 / 11 / 11 | 8 |
| 4 | `W4384916748` | Finite Element Study of Core Materials of a Planar Transformer and Comparison of its Electromagnetic Properties with a High Frequency Transformer (2023), *Journal of Engineering Science and Technology Review* | `10.25103/jestr.163.16` | `cc-by` | 2,091,056 | 6 / 6 / 6 | 8 |
| 5 | `W7251128378` | Optimal Non-Uniform Foil-Layer Thicknesses and Interleaving for Planar Transformers under Arbitrary Periodic Currents: Layer-Separable Spectral Dowell–Ferreira Optimality, Asymptotic Grading Laws and Exact Large-Layer Loss-Reduction Limits (2026), Zenodo preprint | `10.5281/zenodo.25153994` | `cc-by` | 290,315 | 8 / 7 / 7 | 8 |
| 6 | `W7214887010` | An Improved Two-Dimensional Calculation Method for PCB Winding Loss of Planar Transformers (2026), *CPSS Transactions on Power Electronics and Applications* | `10.24295/cpsstpea.2026.00017` | `null`（OpenAlex 未给出，未核验） | 4,496,123 | 12 / 11 / 11 | 8 |

### 2.1 W7117370248 — Integrated decouple inductance winding planar transformer for LLC converter

- **作者（≤6）**：Duc Quach, Huy Hoang Nguyen, Duy Le, Dinh Nguyen；**主题/查询**：`planar_winding_loss_measurement` / `planar transformer winding loss measurement`；**类型**：article；**评分** 27.0。
- **链接**：OA/PDF URL `https://mca-journal.org/index.php/mca/article/download/340/175`；landing `https://doi.org/10.64032/mca.v29i4.340`。
- **许可**：`cc-by-nc-nd`（非商业、禁止演绎；仅保存短引文与元数据）。
- **PDF 指纹**：SHA-256 `4a6965707fd323089e7964ed511c257565202d8d4ec5cc53f8dbf90615756920`（删除前 1,374,365 字节）；共 8 页，扫描 7 页（在 References 处停止）。
- **代表性原文片段（原样摘录，`quote`）**：
  - p.1（`winding_loss`，295 字符）：`Experimental results at 250 kHz resonant frequency and 180 W output power demonstrate the superiority of the proposed design over traditional separate transformers and prior integrated structures with asymmetric windings, achieving improved power density, reduced losses and simplified design...`
  - p.2（`llc_resonant`）：`An experimental prototype operating at a 250 kHz resonant frequency and delivering 180 W of output power was constructed.`
  - p.6（`frequency`，截断）：`17. The measured leakage and magnetizing inductance of the proposed topology at 250 kHz obtained using an LCR GW INSTEK LCR-916 are given in Table 3. According to Table 3, the leakage and magnetizing inductance obtained by ANSYS Maxwell 2D-transient electromagnetic simulation and modeling are...`
  - p.7（`thermal`）：`22 shows the thermal performance tested under full load (180 W) after steady-state thermal is reached with no heat sink.`
- **可能用途（PM-DOS 推断，非作者结论）**：作为 **LLC 平面变压器样机（250 kHz / 180 W）** 的候选案例：p.6 提到 250 kHz 下用 GW INSTEK LCR-916 实测漏感/励磁电感并与 ANSYS Maxwell 2D 瞬态仿真对照（Table 3），p.7 提到满载 180 W 稳态热测试（无散热器）；适合作为后续人工整理“LLC 样机实测电感/热性能”条目的入口。
- **抽取瑕疵/核对提示**：所抽片段未包含 Table 3 的具体数值（需回原文表格）；p.6、p.7 片段以 `17.`、`22 shows...` 开头，是图号/编号被文本块切开的句子中段，不能脱离原文单独引用；p.5 片段在 300 字符处截断；期刊影响力与同行评审强度未独立评估。

### 2.2 W7166848645 — Design, FEA-Based Physical Insights, and Experimental Verification of a Planar Transformer for Two-Switch Flyback Converters

- **作者（≤6）**：Naelton O. de Souza, Djonny Weinzierl, Maicon William Machado Carvalho, Rodrigo Heinrich, Sérgio Vidal Garcia Oliveira；**主题/查询**：`planar_ac_resistance` / `planar transformer AC resistance`；**类型**：article；**评分** 31.0。
- **链接**：OA/PDF URL `https://journal.sobraep.org.br/index.php/rep/article/download/1094/985`；landing `https://doi.org/10.18618/rep.e202623`。
- **许可**：`cc-by`。
- **PDF 指纹**：SHA-256 `ba98d3ee6eced6448c70a72be3fb0cbf1d12daba76231dc72259d077f06f9889`（删除前 1,146,247 字节）；共 10 页，扫描 10 页（在 References 处停止）。
- **代表性原文片段（原样摘录）**：
  - p.5（`ac_resistance`，291 字符，表体截断）：`Parameter PPSS PSSP Lm[μH] 245.6 245.7 Cpo[pF] 33.18 12.14 Cpso[pF] 47.3 249.21 Llk[μH] @ 160 kHz 2.8 0.534 Rpdc - at DC [Ohm] 1.099 1.099 Rsdc - at DC [Ohm] 113 113 Rpca - at 160 kHz [Ohm] 1.53 1.68 Rsca - at 160 kHz [Ohm] 164 181 Pc - copper losses [W] 1.55 1.62 ΔT at 40 °C environment...`
  - p.5（`current_crowding`，296 字符，表注）：`track width 0.92mm Wy - secondary's track width 3.0mm Ta - outer layer insulation thickness 0.32mm Tb - inner layer insulation thickness 0.80mm Jp - Primary current density 1356A/cm2 Js - Secondary current density 2708A/cm2 G - Length gap 0.178mm ΔB - magnetic flux density 162.9mT Pmag - core...`
  - p.5（`winding_loss`）：`6. To mitigate fringing flux losses, windings are positioned 2.2 mm away from the air gap, reducing proximity effect heating [11].`
  - p.3（`winding_loss`）：`Instead, conductor thickness must be carefully designed to satisfy ξ = h/δ < 1, ensuring that skin effect losses remain controlled.`
  - p.9（`leakage_inductance`）：`The high correlation between 3D FEA simulations and experimental data, with leakage inductance deviations below 1%, confirms that high-fidelity electromagnetic modeling is essential for the design of high-frequency magnetic components.`
- **可能用途（PM-DOS 推断，非作者结论）**：**本批最值得优先人工核对的定量候选**。p.5 表体同时给出两种绕组排布（PPSS vs PSSP）在 160 kHz 下的原/副边 AC 电阻（Rpca 1.53 vs 1.68 Ω、Rsca 164 vs 181 Ω）、DC 电阻（Rpdc 1.099 Ω、Rsdc 113 Ω）、Lm、Llk、寄生电容、铜损（1.55 vs 1.62 W）以及 40 °C 环境下的 ΔT 行首；旁侧 p.5 片段给出线宽 0.92 mm / 3.0 mm、绝缘层 0.32 / 0.80 mm、气隙长度 0.178 mm、ΔB 162.9 mT、电流密度 1356 / 2708 A/cm²、绕组距气隙 2.2 mm。这些数字可用于平面变压器 AC 电阻/铜损模型（Dowell/2-D/3-D FEA）的对照候选，与 v014 中 Li 2023（500 kHz、13 层、4.24 mΩ）和 Xie 2026（1 MHz、80.55 mΩ）形成不同功率/频率/拓扑的补充。
- **抽取瑕疵/核对提示**：表体片段以 `track width 0.92mm` 开头（前一参数 `Wx` 被切掉），且 `Rpdc/Rsdc` 表头未注明原/副边与温度；必须回原文核对：该表数值究竟是 FEA 仿真还是样机实测（论文标题同时含 FEA 与 Experimental Verification，p.9 提到 3D FEA 与实验漏感偏差 <1%）、PPSS/PSSP 各层串并联连接、160 kHz 对应工况、损耗/温升的边界条件；截断处 `ΔT at 40 °C environment...` 后的数值未知，不得补造。

### 2.3 W7247876727 — THERMAL ANALYSIS OF PRINTED CIRCUIT BOARDS UNDER HIGH-CURRENT OPERATING CONDITIONS

- **作者（≤6）**：Muhammad Taha Ilyas；**主题/查询**：`pcb_via_current_crowding_thermal` / `PCB via current crowding thermal`；**类型**：article；**评分** 12.0。
- **链接**：OA/PDF URL `https://journaleep.com/index.php/JEEP/article/download/44/48`；landing `https://journaleep.com/index.php/JEEP/article/view/44`；无 DOI。
- **许可**：`cc-by`（OpenAlex 标记）。
- **PDF 指纹**：SHA-256 `19d26bd441340bfe0228855f137a2fec7a01ed5493917a86d7f23258baf8397c`（删除前 824,600 字节）；共 13 页，扫描 11 页（在 References 处停止）。
- **代表性原文片段（原样摘录）**：
  - p.4（`via`）：`from 91.5 °C (no vias) to 65.9 °C (20 vias).`
  - p.3（`simulation`）：`simulated in Altair Simlab ElectroFlo 2024.1, where`
  - p.4（`thermal`）：`condition (Table 4) was below 65 °C, whereas the 4`
  - p.6（`ac_resistance`，实际为表题）：`Table 2. Effective thermal resistance under increasing current.`
  - p.7（`via`，表题）：`Table 5. Effect of thermal via count at 35 A.`
- **可能用途（PM-DOS 推断，非作者结论）**：主题 4（PCB 过孔电流/热）本批唯一命中的可解析论文，可作为“**热过孔数量对高电流 PCB 温升影响**”的候选线索（p.4 片段称无过孔 91.5 °C → 20 个过孔 65.9 °C；p.7 Table 5 标题为 35 A 下热过孔数量影响；工具为 Altair Simlab ElectroFlo 2024.1）。它是一般高电流 PCB 热分析，**不是平面变压器**；若入基准只能用于过孔热阻/温升的辅助对照（与 v014 的 Shen 2020 解析最优孔径、Fineline 单孔热阻并列），且必须核对测试/仿真属性、板厚、铜厚、过孔尺寸、环境温度与电流条件。
- **抽取瑕疵/核对提示**：该文文本层可读，但双栏排版被 PyMuPDF 切块后片段高度碎片化（`simulated in Altair Simlab...`、`condition (Table 4) was below 65 °C, whereas the 4`、`vias were added in figure 5. Table 5 shows an` 均为半句）；`Table 2` 表题被 `resistance` 正则误标为 `ac_resistance`；具体数值需回原文表格/图 5 核对。无 DOI、期刊较冷门，需谨慎评估证据分量。

### 2.4 W4384916748 — Finite Element Study of Core Materials of a Planar Transformer and Comparison of its Electromagnetic Properties with a High Frequency Transformer

- **作者（≤6）**：Arya Venugopal, Femi Robert；**主题/查询**：`core_loss_ferrite_planar` / `core loss ferrite planar transformer`；**类型**：article；**评分** 21.0。
- **链接**：OpenAlex 记录的 OA/PDF URL 为 `http://dx.doi.org/10.25103/jestr.163.16`，实际重定向落盘 URL `https://www.jestr.org/downloads/Volume16Issue3/fulltext161632023.pdf`；landing `https://doi.org/10.25103/jestr.163.16`。
- **许可**：`cc-by`。
- **PDF 指纹**：SHA-256 `fa79b6e0d88c36379e0ac737e7618a11d977665c500ff81c2f6e1cca12231185`（删除前 2,091,056 字节）；共 6 页，扫描 6 页（在 References 处停止）。
- **代表性原文片段（原样摘录）**：
  - p.1（`frequency`）：`Using finite element analysis on a 2 kW, 100 kHz transformer, six soft magnetic core materials studied in this work are: cobalt-iron alloy, cold-rolled grainoriented steel, carbon steel, koolmu powder, mu-metal and ferrite.`
  - p.1（`core_loss`）：`The relative permeability of ferrite material was found to be of a moderate value of about 17000, which aids in decreasing the required magnetizing current and excess core losses due to eddy current generation.`
  - p.1（`winding_loss`）：`Also, when current density distributions were studied, it was observed that losses due to skin effects were lesser in PT by more than 60 % when compared to HFT.`
  - p.2（`ac_resistance`，实为规格表）：`Specification Value Input Voltage 100 V Load Rating 2 kW, 50 Ω Frequency 100 kHz Turns Ratio 2 : 3 Winding material Copper PCB material Polyamide Insulator material Porcelain 2.1.`
  - p.4（`frequency`）：`With a frequency of 100 kHz, area of 351 mm2 [21], voltage of 100 V, and 2 primary windings, the calculated value of Bmax was found to be 0.32 T.`
- **可能用途（PM-DOS 推断，非作者结论）**：作为 **2 kW / 100 kHz 平面变压器（100 V 输入、2:3、351 mm² 磁芯面积、Bmax 0.32 T）** 的工况与磁芯材料对照线索：六种软磁材料（钴铁、冷轧取向硅钢、碳钢、Kool Mu 粉芯、坡莫合金、铁氧体）的 FEA 比较；p.1 给出“平面变压器集肤效应损耗比高频变压器（HFT）低 60% 以上”的定性-半定量结论，可用于核对 PM-DOS 对 2-D/3-D 磁芯损耗与绕组损耗适用范围说明；若需磁芯损耗数值基准，应回原文 Table 2 核对各材料损耗值（本批片段未抽到表体数字）。
- **抽取瑕疵/核对提示**：`grainoriented` 为 PDF 断词/连字符处理后的连写瑕疵；`about 17000` 的相对磁导率对常规功率铁氧体而言异常偏高（疑为原文笔误或特定定义/单位），**不得直接引用该数值**，必须核对原文；Table 2 片段只抽到表题；本批片段不包含可用于 Steinmetz/Pv(B,f,T) 拟合的具体磁芯损耗数值。

### 2.5 W7251128378 — Optimal Non-Uniform Foil-Layer Thicknesses and Interleaving for Planar Transformers under Arbitrary Periodic Currents（Zenodo 预印本）

- **作者（≤6）**：I-Wei Tseng；**主题/查询**：`dowell_foil_winding_loss` / `Dowell foil winding loss measurement`；**类型**：preprint；**评分** 31.0。
- **链接**：OA/PDF URL `https://zenodo.org/records/25173842/files/b175_paper_v2.pdf`；landing `https://doi.org/10.5281/zenodo.25153994`。
- **许可**：`cc-by`（Zenodo 记录）。
- **PDF 指纹**：SHA-256 `212c8a5586594c5040d0b144f58603b831c8309f6645c0ff106b6c67c31e2933`（删除前 290,315 字节）；共 8 页，扫描 7 页（在 References 处停止）。
- **代表性原文片段（原样摘录）**：
  - p.1（`llc_resonant`）：`Planar transformers in GaN and SiC converters (buck-derived isolated stages, dual active bridges (DAB), LLC resonant converters) run at 100 kHz–5 MHz with strongly non-sinusoidal currents.`
  - p.1（`ac_resistance`）：`Dowell’s one-dimensional (1D) solution gives the AC resistance of uniform multilayer windings [1], and Ferreira showed that skin and proximity losses are orthogonal [2].`
  - p.6（`frequency`）：`Take a 500 kHz DAB (phase shift 0.3π, voltage ratio 1.2) with an 8-layer non-interleaved 4:4 winding in copper at 20 ◦C.`
  - p.7（`current_crowding`，截断）：`The field model is 1D: edge, fringing, air-gap and termination effects, finite layer width, 2D current crowding at PCB track edges, the magnetizing current (which [14] shows changes the optimal arrangement), interlayer capacitance, temperature-dependent conductivity and thermal limits are not...`
  - p.5（`table`）：`Table 1: Verification summary (all CPU; relative errors).`
  - p.1（`winding_loss`，公式片段，排版/上标已失真）：`If the current derivative has a finite RMS value, a pointwise majorant makes the low-frequency loss functional a certified upper bound, and the optimal thickness of deep layers tends to h∗ k = δ(feﬀ) (60/(1 + 15ρk))1/4 with ρk = (sk/dk)2 and feﬀ= f1 √ψ, a layer-resolved form of Hurley’s...`
- **可能用途（PM-DOS 推断，非作者结论）**：面向 **Dowell/Ferreira 1-D 箔绕组模型** 的理论候选来源：给出任意周期电流下非均匀箔层厚度与交错的最优性结论、500 kHz DAB 8 层 4:4 非交错算例（20 °C 铜），并在 p.7 明确列出 1-D 模型不覆盖的效应（边缘/气隙/端接、有限层宽、PCB 走线边缘 2-D 电流拥挤、励磁电流、层间电容、温度相关电导率与热限制）。p.7 的限制清单可直接用于核对 PM-DOS 文档对 L1/Dowell 适用边界的表述；500 kHz DAB 算例可作为后续复算候选。
- **抽取瑕疵/核对提示**：**Zenodo 预印本，未经同行评审**，证据等级低，不得单独作为设计规则；公式片段丢失上下标/希腊字母排版（`feﬀ`、`h∗ k`、`(60/(1 + 15ρk))1/4`），**不可直接当公式引用**；Table 1 的验证误差数值未被片段捕获（仅抽到表题）；正式运行前的试运行曾遇到 Zenodo HTTP 500，正式运行成功下载（瞬时服务不稳定）。

### 2.6 W7214887010 — An Improved Two-Dimensional Calculation Method for PCB Winding Loss of Planar Transformers

- **作者（≤6）**：Jinjiang Li；**主题/查询**：`planar_winding_loss_measurement` / `planar transformer winding loss measurement`；**类型**：article；**评分** 15.0。
- **链接**：OpenAlex 记录的 OA/PDF URL 为 `https://doi.org/10.24295/cpsstpea.2026.00017`，实际重定向落盘 URL `https://tpea.cpss.org.cn/uploads/allimg/260930/10.24295CPSSTPEA.2026.00017.pdf`；landing `https://doi.org/10.24295/cpsstpea.2026.00017`。
- **许可**：OpenAlex 未给出（`null`）；**未核验出版方条款，按 metadata-only 处理，仅保存短引文/元数据，不再分发**。
- **PDF 指纹**：SHA-256 `ac4279a6f3aa80d53b91237b58ddeb18d17253a79e13c9f28a26a3cf773f1128`（删除前 4,496,123 字节）；共 12 页，扫描 11 页（在 References 处停止）。
- **代表性原文片段（原样摘录）**：
  - p.2（`dowell`）：`1, the theoretical calculation of winding losses is based on the Dowell model, which employs a 1-D eddy-current formulation.`
  - p.4（`current_crowding`）：`This edge-induced current crowding, in turn, leads to a pronounced deviation between 1-D analytical results and 2-D numerical simulations.`
  - p.8（`ac_resistance`）：`The AC resistance of the planar transformer in the frequency range from 100 kHz to 1 MHz was calculated using the 2-D winding loss model.`
  - p.10（`winding_loss`）：`proved winding segmentation loss model and the 3-D finite ele ment simulation results is within 6% up to 1 MHz.`
  - p.10（`ac_resistance`）：`25(a) compares AC resistance of the planar transformer obtained from the uniform segmentation model, the improved segmentation model, the FEM simulations, and the experimental measurements over the frequency range from 100 kHz to 1 MHz.`
  - p.11（`via`）：`In addition, the actual winding contains 3-D structures such as interlayer vias and terminal leads.`
- **可能用途（PM-DOS 推断，非作者结论）**：**模型偏差类高价值候选**：p.10 片段显示“改进的分段绕组损耗模型 vs 3-D 有限元”在 1 MHz 以内误差在 6% 以内；p.10 还提到 Fig. 25(a) 在 100 kHz–1 MHz 范围对比了均匀分段模型、改进分段模型、FEM 与实验测量的 AC 电阻；p.4 指出 PCB 走线边缘引起的电流拥挤导致 1-D 解析与 2-D 数值结果明显偏差，p.11 指出实际绕组含层间过孔与端子引线等 3-D 结构。这些与 PM-DOS 关心的“1-D Dowell vs 2-D/3-D、边缘电流拥挤、过孔/端子 3-D 效应”直接对口，可作为后续人工核对（或数字化 Fig. 25(a)）的优先入口；与 v014 条目 5（Dowell vs 2D FEM 6%，但对象是利兹线）形成“PCB 平面绕组”语境下的重要区别。
- **抽取瑕疵/核对提示**：p.10 `proved winding segmentation loss model ...` 片段从单词中间开始（疑为 `improved` 被切），`ele ment` 因连字符处理断裂；6% 的完整主语、误差定义（幅值/相位、频点/全频段最大值）、对应样机与温度条件必须回原文 p.10 及上下文核对；AC 电阻的实测数值仅在图 25(a) 曲线中，本批片段未含具体数字；许可未知。

## 3. 失败、不可达与未尝试记录（如实列出）

### 3.1 下载失败（manifest `failures[]` / `downloads.details[]`，3 项）

| 尝试序号 | 候选 ID | 标题 | DOI | 失败阶段 | HTTP / 错误 | 删除文件字节 | 删除文件 SHA-256 |
|---:|---|---|---|---|---|---:|---|
| 3 | `W7161816732` | Forced Cooling Thermal Model for 1-MHz, 5-kW LLC Converter Planar Transformer | `10.1109/apec51134.2026.11516811` | `download_failed` | HTTP 403（TechRxiv 预印本 PDF，`text/html; charset=UTF-8`） | 5,532 | `971de38456a927513113c347ff049fe79670e5270a34cd0a4cd410c402ffd0b5` |
| 7 | `W81917801` | High Frequency (MHz) Planar Transformers for Next Generation Switch Mode Power Supplies | 无 DOI | `download_failed` | HTTP 403（MiUN DiVA 学位论文全文） | 146 | `32f2fa940d4b4fe19aca1e53a24e5aac29c57b7c5ee78588325b87f1b649c864` |
| 8 | `W4385627597` | High-Frequency Planar Transformer Based on Interleaved Serpentine Winding Method With Low Parasitic Capacitance for High-Current Input LLC Resonant Converter | `10.1109/access.2023.3303207` | `download_failed` | HTTP 404（IEEE Xplore 直链 `ielx7/.../10210576.pdf`） | 16,968 | `db867e64fd4f9c9b3cb0f85c11fc6f0eec830181e023d3338a4634aaf1478ce5` |

- 尝试 3（`https://www.techrxiv.org/doi/pdf/10.36227/techrxiv.176774072.20398345`）：主题 3（`matrix_planar_llc`）的高分候选（1 MHz / 5 kW LLC 平面变压器强制风冷热模型），OpenAlex 标 `cc-by`，但 PDF 请求返回 403 HTML（5,532 字节），未得到 PDF；仅凭摘要不能作为数值基准。
- 尝试 7（`https://miun.diva-portal.org/smash/get/diva2:665725/FULLTEXT01.pdf`）：主题 7 候选（MHz 平面变压器学位论文），返回 403 HTML（146 字节）。主题分组标为 `other-oa`。
- 尝试 8（`https://ieeexplore.ieee.org/ielx7/6287639/6514899/10210576.pdf`）：主题 8（LLC 谐振样机）高分候选（交错蛇形绕组高频平面变压器，OpenAlex 标 `cc-by-nc-nd`），直链返回 404 HTML（16,968 字节）。
- 三次失败响应体均已落盘、计算 SHA-256、删除并校验不存在（见 `cleanup.files[]` 尝试 3/7/8），未产出任何片段；**失败未被隐瞒，也未用摘要/记忆补造片段**。

### 3.2 解析/文本层/删除失败

- `parse_failed` 0 篇、`delete_failed` 0 篇；6 篇下载成功的 PDF 均抽到 8 条片段（`pages_with_text` 分别为 7、10、11、6、7、11，均为整份 PDF 的可读文本页；`stopped_at_references = true` 6/6）。

### 3.3 已排除的 v013/v014 已知 DOI（7 个，未进入下载队列）

| 候选 ID | DOI | 排除原因 |
|---|---|---|
| `W7160849916` | `10.3390/electronics15102032` | 已在 `curated_benchmark_points_v014.jsonl` 人工整理（Xie 2026） |
| `W4206739476` | `10.1109/ojpel.2021.3137016` | 已在 `oa_case_extracts_v013.jsonl` 抽取 |
| `W4396593717` | `10.1109/apec48139.2024.10509410` | 已在 `oa_case_extracts_v013.jsonl` 抽取 |
| `W4413824501` | `10.3390/act14090424` | 已在 `oa_case_extracts_v013.jsonl` 抽取 |
| `W4301185568` | `10.1109/tpel.2022.3203515` | v013 已尝试，HAL HTTP 403 |
| `W2023900454` | `10.1051/jp4:1997149` | v013 已尝试，HAL HTTP 403 |
| `W3124868365` | `10.14243/jsaem.28.128` | v013 已尝试，无可用文本层片段 |

### 3.4 未尝试候选（33 个 `not_attempted`，非“不可用”）

42 个候选进入尝试队列，9 个被实际尝试后即达到 6 篇上限，其余 33 个按队列顺序未尝试。其中评分较高或与主题高度相关者包括（仅记录线索，**未下载、未解析、无片段**）：

- `W3202626220`（score 21，2021，`10.1109/tie.2021.3116574`，Whiterose eprint，许可证 OpenAlex 未给出）：Fully-Integrated Planar Transformer With a Segmental Shunt for LLC Resonant Converters。
- `W2263636705`（score 21，2012，无 DOI，Wright State 学位论文）：Winding Resistance and Winding Power Loss of High-Frequency Power Inductors。
- `W2067869797`（score 21，2013，`10.1109/lmag.2013.2284767`，Griffith 机构库）：Improved High-Frequency Planar Transformer for Line Level Control (LLC) Resonant Converters。
- `W4406325481`（score 21，2025，`10.3390/electronics14020298`，`cc-by`）：High-Frequency High-Magnetic Flux Variation Foil Winding AC Inductor Design…。
- `W4318613411`（score 20，2023，`10.3311/ppee.21054`）：Investigation on Losses with Various Emerging Core and Winding Materials in a High Frequency Planar Transformer。
- `W2904550355`（score 17，2018，无 DOI，DTU Orbit）：Improved Analysis and Modelling of Leakage Inductance for Planar Transformers。
- `W4321022095`（score 17，2023，`10.1109/tpel.2023.3244846`，`cc-by`）：Integrated Fractional-Turn Planar Transformer for MHz and High-Current Applications。
- `W2971535912`（score 16，2019，`10.1109/access.2019.2939274`，`cc-by`）：A Magnetic Integration Half-Turn Planar Transformer and its Analysis for LLC Resonant DC-DC Converters；`W3209744748`（score 16，2021，`10.1109/access.2021.3125262`，`cc-by`）：Analysis and Design of an Integrated Magnetics Planar Transformer for High Power Density LLC Resonant Converter。
- `W4386913304`（score 13，2023，`10.3390/en16186757`，`cc-by`）：Design of Planar Transformers for LLC Converters in High Power Density On-Board Chargers for Electric Vehicles。
- `W4391991735`（score 8，2024，`10.1109/tpel.2024.3368145`，ETH 机构库）：Analytical Fringing Field Model for Efficient Winding Loss Calculation in Gapped Foil Inductors；`W1525445101`（score 10，2015，`10.1541/ieejjia.4.301`，J-STAGE）：Semi-Numerical Method for Calculation of Loss in Foil Windings Exposed to an Air-Gap Field；另有 `W7170144957`、`W4285367737`、`W3016870998`、`W2013102850`、`W2302995175`、`W4405883617`、`W4415523058` 等同属 `dowell_foil_winding_loss` 主题的未尝试候选。
- 完整 33 个 ID/标题/DOI/评分见 manifest 的 `candidates[]`（`disposition = "not_attempted"`）。

### 3.5 运行过程中的真实限流/瞬时失败（未进入最终 manifest，仅作方法透明度记录）

- **OpenAlex HTTP 429**：首次写入仓库的正式运行中，9 条查询有 4 条因 OpenAlex 匿名共享每日预算/IP 限流返回 HTTP 429（脚本当时仅重试 1 次、间隔 1 s）；随后为检索函数加入 `Retry-After`/指数退避重试（最多 4 次）并把查询间隔调至 0.5 s，重跑后 9/9 查询成功（即本文档对应的 manifest 版本）。OpenAlex 对无 API key 请求提示“与同网络 IP 共享 $0.10/日免费预算”。
- **试运行（未入库、独立临时输出，已删除）**：正式运行前同参数试运行观察到 Zenodo `W7251128378` 返回 HTTP 500、TechRxiv `W7161816732` 403、MiUN `W81917801` 403、IEEE `W4385627597` 404，而 Whiterose `W3202626220` 可下载解析；正式运行时 Zenodo 成功、`W3202626220` 因队列轮转未进入前 9 次尝试。说明部分 OA 站点的 403/404/5xx 具有瞬时性或与请求方式/顺序有关，**`not_attempted` 候选的可访问性未经本次运行验证**。

## 4. 数据与清理核对

- **查询**：9 条，`status = OK` 9 条；原始返回 90 条，其中 OA 且有 `pdf_url` 69 条，按 DOI/标题去重后 62 个候选；排除 v013/v014 已知 7 个、低于阈值 13 个、进入尝试队列 42 个、实际尝试 9 个、未尝试 33 个。
- **下载/解析**：尝试 9 次（HTTP 200 且为有效 PDF 6 次；HTTP 403 2 次；HTTP 404 1 次）；解析成功 6 篇、输出 48 条片段；`parse_failed` 0、`delete_failed` 0；`stop_reason = max_papers_reached`。
- **清理**：9 个落盘文件全部删除并校验不存在（6 个成功解析 PDF 共 **10,222,706 字节** + 3 个失败响应体共 22,646 字节 = **10,245,352 字节**），外部临时目录 `%TEMP%\oa_pdfs_v015\` 运行后为空（`remaining_files_in_work_dir = []`，代码另以 `verified_absent_after_run = true` 复核）。每个文件的完整 SHA-256/字节数/删除时间见 manifest 的 `cleanup.files[]` 与 `downloads.details[]`：

  | 尝试 | 文件（占位符路径 `<TEMP>/oa_pdfs_v015/…`） | 字节数 | SHA-256 | 阶段 | 删除/校验 |
  |---:|---|---:|---|---|---|
  | 1 | `W7117370248.pdf` | 1,374,365 | `4a6965707fd323089e7964ed511c257565202d8d4ec5cc53f8dbf90615756920` | parsed | deleted / verified_absent |
  | 2 | `W7166848645.pdf` | 1,146,247 | `ba98d3ee6eced6448c70a72be3fb0cbf1d12daba76231dc72259d077f06f9889` | parsed | deleted / verified_absent |
  | 3 | `W7161816732.pdf` | 5,532 | `971de38456a927513113c347ff049fe79670e5270a34cd0a4cd410c402ffd0b5` | download_failed (403) | deleted / verified_absent |
  | 4 | `W7247876727.pdf` | 824,600 | `19d26bd441340bfe0228855f137a2fec7a01ed5493917a86d7f23258baf8397c` | parsed | deleted / verified_absent |
  | 5 | `W4384916748.pdf` | 2,091,056 | `fa79b6e0d88c36379e0ac737e7618a11d977665c500ff81c2f6e1cca12231185` | parsed | deleted / verified_absent |
  | 6 | `W7251128378.pdf` | 290,315 | `212c8a5586594c5040d0b144f58603b831c8309f6645c0ff106b6c67c31e2933` | parsed | deleted / verified_absent |
  | 7 | `W81917801.pdf` | 146 | `32f2fa940d4b4fe19aca1e53a24e5aac29c57b7c5ee78588325b87f1b649c864` | download_failed (403) | deleted / verified_absent |
  | 8 | `W4385627597.pdf` | 16,968 | `db867e64fd4f9c9b3cb0f85c11fc6f0eec830181e023d3338a4634aaf1478ce5` | download_failed (404) | deleted / verified_absent |
  | 9 | `W7214887010.pdf` | 4,496,123 | `ac4279a6f3aa80d53b91237b58ddeb18d17253a79e13c9f28a26a3cf773f1128` | parsed | deleted / verified_absent |

- **片段统计**：48 条；`quote` 长度 39–297 字符（均 ≤300，全部含阿拉伯数字）；类别计数：`winding_loss` 9、`ac_resistance` 6、`via` 5、`core_loss` 4、`llc_resonant` 4、`table` 4、`frequency` 4、`thermal` 3、`current_crowding` 3、`dowell` 3、`leakage_inductance` 1、`simulation` 1、`experiment` 1；作者均 ≤6；全部 `pdf_deleted = true`、`status = UNVERIFIED`、`interpretation_status = UNVERIFIED_SNIPPET_NOT_CURATED`；`record_id` 唯一；`doc_ref = docs/research/oa_benchmarks_v015.md`。仓库 `datasets/` 下无任何 `*.pdf` 文件；manifest/JSONL 中无本机绝对路径（驱动器路径正则检查为空）。
- **数量核对**：6 篇 × 8 条 = 48 条 ✓；清理字节 10,222,706 + 22,646 = 10,245,352 ✓；候选 7 + 13 + 6 + 3 + 33 = 62 ✓。

## 5. 测试、校验与警告

1. **离线单元测试**：`python -B -m unittest tests.test_oa_benchmark_extraction_v015 -v`
   - 结果：**Ran 21 tests — OK（21/21 通过）**，不联网、不写仓库产物（除对已持久化 v015 输出的只读 schema 检查）。
   - 覆盖：OpenAlex 候选解析（强制 `is_oa=true` 且有 OA `pdf_url`；非 OA location 的 PDF 不用；`locations[]` 回退；DOI 规范化与 arXiv ID；主题评分/无关命中扣分；`Retry-After`/指数退避延迟）；v013/v014 已知 DOI 排除加载（临时目录 fixture + 缺失目录）；合成 PDF 抽取（页码 1 起始、≤300 字符截断/窗口、`Table N.` 标签保护、`References` 处停止、`max_snippets=8` 默认上限与显式上限、`core_loss`/`dowell`/`thermal` 主类别、`max_pages`、空白 PDF 的 `pages_with_text=0` 诊断）；端到端离线运行（JSONL 精确 23 字段与任务必含字段、`quote_char_count`、`record_id` 唯一、`openalex_id`/`openalex_url`、`interpretation_status`、固定 `retrieved_at`、无驱动器绝对路径、manifest 计数/停止原因/输出标签、`papers` 与 `cleanup.files` 哈希字节一一对应、不存在的文件残留）；已知 DOI 候选被标 `excluded_prior_version` 且不触发下载；失败处理（403、HTTP 200 HTML、损坏 `%PDF-`、无文本层空白 PDF、有文本层但无匹配片段、全部下载失败 `NO_DATA` + 空 JSONL、搜索异常如实记录、删除失败 `delete_failed` 阻止入选并在 manifest 暴露残留文件）；跨查询去重与预算上限。
2. **持久化产物只读检查**（包含在 21 个测试中）：`test_persisted_outputs_schema_if_present` 对真实 `oa_benchmark_extracts_v015.jsonl`（48 条）与 `oa_benchmark_manifest_v015.json` 检查 schema 0.1.5、计数自洽、每篇 ≤8 条且 `snippet_count` 与 JSONL 分组一致、`quote ≤300` 且字符数一致、`pdf_sha256` 64 位十六进制、`retrieved_at` 为带时区 ISO-8601、`cleanup` 全部 `deleted/verified_absent` 且 `total_bytes_deleted == sum(bytes)`、占位符路径 `<TEMP>/oa_pdfs_v015/...`、无绝对路径、`datasets/` 下无 PDF。
3. **数据集校验（预览输出，未覆盖正式 artifact）**：
   - 命令：`python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v015_oa_preview.json`
   - **本任务两份文件落库后、`datasets/` 尚无其他并行新增时的结果**：**VERIFIED（退出码 0）**；`datasets/` 16 个文件 / **771 条记录**（本任务新增 2 文件、54 条：JSONL 48 条 + manifest 的 `papers` 6 条）/ **0 failures** / **82 warnings**。
   - 与新增前基线（14 文件 / 717 条 / 0 failures / 79 warnings：duplicate_doi 65、absolute_path 13、unsupported_file_type 1）对比：warnings 仅新增 3 条 `duplicate_doi` 分组（65 → 68；其余类型数量不变 13 + 1）。本批 5 个 DOI 在 `oa_benchmark_extracts_v015.jsonl` 与 manifest `papers[]` 间重复，属预期的“同一论文多页/多片段 + manifest 元数据”重复，均已在报告中列出：
     - 新出现的重复 DOI 组（3 个，基线不存在该重复组）：`10.64032/mca.v29i4.340`（9 次：8 片段 + 1 paper）、`10.25103/jestr.163.16`（9 次：8 片段 + 1 paper）、`10.5281/zenodo.25153994`（10 次：8 片段 + 1 paper + v013 OpenAlex 元数据 1 条）。
     - 既有重复 DOI 组计数增加（2 个，基线已有同名组）：`10.18618/rep.e202623`（19 次：本批 9 次 + v013 Zotero 片段 10 条）、`10.24295/cpsstpea.2026.00017`（14 次：本批 9 次 + v013 Zotero 片段 5 条）。
     - `W7247876727` 无 DOI，不产生 DOI 重复警告；本批两份文件均无 `absolute_path`、`missing_timestamp`、`malformed_doi` 等其它警告；`failures = []`。
   - 说明：`oa_benchmark_manifest_v015.json` 顶层含 `papers` 数组（6 条），校验器的包装对象规则将其作为 6 条可校验记录（继承顶层 `retrieved_at` / `source_type`），每条均有标题、DOI 或 OA URL、许可证（`null` 时由共享 `source_type` 兜底）、哈希与状态，无 failure。
   - **并行新增后的复跑**（仅作现状记录）：写作本文件期间，其他并行任务又向 `datasets/` 增加了 v015 文件（如 `datasets/external/planar3d_benchmarks_v015.json`、`datasets/literature/curated_benchmark_points_v015.jsonl` 等，均非本任务产物）。同一预览命令复跑结果为 **VERIFIED（退出码 0）**：`datasets/` 25 个文件 / 902 条记录 / **0 failures** / **84 warnings**（duplicate_doi 68、absolute_path 13、unsupported_file_type 3）；本批 5 个 DOI 仍全部落在 `duplicate_doi` 分组中（计数随并行整理文件增加而变化），本任务两份文件未出现任何 failure 或 absolute_path 等其它 warning。全库统计会随并行任务继续变化，引用时应以当时的报告文件为准。

## 6. 局限与使用边界

1. **只是未整理片段，不是基准点**：48 条 `quote` 由启发式规则抽取，可能包含表题、半句、图注残留、断词/上标丢失、被截断的表格（如 `...` 结尾）、`Table 2` 类表题被误标为 `ac_resistance`（`resistance` 正则过宽）等抽取瑕疵。它们不是作者结论，**不得直接作为 PM-DOS 的模型输入、训练/校准标签、验收阈值或设计规则**。若要把其中某条转为 V0.1.5 人工整理基准，必须重新获取原文（本次 PDF 已删除，manifest 仅保留哈希/字节/URL）、回指定页核对单位/工况/表列顺序、区分仿真/实测/解析，并以单独的 curated 数据集与文档落库（参见 `curated_benchmarks_v014.md` 的字段口径）。
2. **优先人工核对候选（非入表结论）**：① `W7166848645` p.5 PPSS/PSSP 的 160 kHz AC 电阻/铜损/温升表体；② `W7214887010` p.10 “1 MHz 内 6%” 与 Fig. 25(a) 100 kHz–1 MHz AC 电阻对照（需核对主语、误差定义与许可）；③ `W4384916748` p.2 规格 + p.4 Bmax 0.32 T、2 kW/100 kHz/2:3（Table 2 磁芯损耗数值待补读，`17000` 相对磁导率须核实）；④ `W7117370248` p.6 250 kHz LCR-916 实测电感 vs ANSYS Maxwell 2D（Table 3 数值待补读）；⑤ `W7251128378` p.6 500 kHz DAB 8 层 4:4 算例与 p.7 1-D 模型边界（预印本，低证据等级）；⑥ `W7247876727` p.4 热过孔 91.5 °C → 65.9 °C（通用 PCB，非平面变压器，片段零碎）。
3. **检索与样本偏差**：OpenAlex 关键词检索返回按相关度排序的前 10 条/查询，不是系统综述；本次仅 9 次下载尝试、6 篇入选，33 个候选未尝试、13 个低于阈值，不能据此评价未尝试论文的质量或可访问性；`matrix planar transformer LLC measurement`、`PCB via current crowding thermal` 等查询的命中里混有非平面变压器/通用 PCB 论文，说明 OpenAlex 相关度排序与主题词并不精确，主题覆盖存在偏斜（如真正的“matrix planar transformer”论文本次未进入前 6 篇）。
4. **文本层与抽取覆盖**：6 篇成功论文 `pages_with_text` 均 >0，`References` 启发式停止均触发；但 PyMuPDF 对双栏/表格的块顺序会导致半句与表格断裂（`W7247876727` 最明显），每篇最多 8 条且按类别覆盖优先意味着大量数值（尤其表格具体数字、图线数据）未被捕获；`page` 是 PDF 物理页序号，与期刊印刷页码可能不同；断词合并（`gword-\\nword`）可能产生连写（如 `grainoriented`）或切分异常。
5. **元数据与许可来自 OpenAlex**：年份、作者、许可证、PDF URL 可能有索引错误或变化；本次 `W7214887010` 的 OpenAlex 许可证为空，按 metadata-only 处理；`cc-by-nc-nd`（`W7117370248`）非商业且禁止演绎；`W7251128378` 为 Zenodo 预印本未经同行评审；`W7247876727` 无 DOI。复用短引文/链接前请核对原文与出版方条款。
6. **限流与瞬时可用性**：OpenAlex 匿名配额为共享每日预算，首次正式运行出现 429（已在脚本加入重试后重跑）；TechRxiv/Zenodo/MiUN/IEEE 直链的 403/404/500 可能是站点策略或瞬时故障，不代表论文不存在或永久不可获取。
7. **删除与路径口径**：manifest 的 `cleanup.work_dir` 与 `cleanup.files[].path` 用 `<TEMP>/oa_pdfs_v015` 占位符，不含本机绝对路径；清理审计以 `bytes`、`sha256`、`deleted`、`verified_absent`、`verified_absent_after_run` 与 `remaining_files_in_work_dir = []` 为准；运行结束已实际核对 `%TEMP%\oa_pdfs_v015\` 为空目录、`datasets/` 下无 `*.pdf`。
8. **无数据情形与不构成硬件结论**：若未来重跑得到 0 篇成功解析，脚本写出空 JSONL 与 `status = NO_DATA` 的 manifest；少于 `min_papers` 为 `INSUFFICIENT_PAPERS`，`main()` 返回非零。本摘录仅用于文献线索与后续人工核对，不改变任何硬件/模型状态；所有物理设计仍为 `NOT_RELEASED`。

## 7. 可复现检索与命令

```powershell
# 1) 运行 V0.1.5 定向 OA 片段抽取（默认写入 datasets/literature/，临时 PDF 落在 %TEMP%\oa_pdfs_v015 并删除）
python -B scripts/extract_oa_benchmarks_v015.py

# 可选参数：--out-dir / --work-dir / --max-papers 6 / --min-papers 3 / --max-snippets 8 /
#           --max-download-attempts 18 / --min-candidate-score 6.0 / --ignore-prior-exclusions

# 2) 离线测试
python -B -m unittest tests.test_oa_benchmark_extraction_v015 -v

# 3) 数据集校验（预览输出，不覆盖正式 artifact）
python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v015_oa_preview.json

# 4) 只读查看 v015 片段（按论文/类别过滤）
python -X utf8 -c "import json; rows=[json.loads(l) for l in open('datasets/literature/oa_benchmark_extracts_v015.jsonl',encoding='utf-8') if l.strip()]; [print(r['openalex_id'], 'p.'+str(r['page']), r['keyword'], '::', r['quote']) for r in rows if r['openalex_id']=='W7166848645']"

# 5) 只读查看 manifest 中的失败与清理清单
python -X utf8 -c "import json; m=json.load(open('datasets/literature/oa_benchmark_manifest_v015.json',encoding='utf-8')); print(m['counts']); print(m['failures']); print(m['cleanup']['work_dir'], m['cleanup']['total_bytes_deleted'], m['cleanup']['all_files_verified_absent'], m['cleanup']['remaining_files_in_work_dir'])"
```

- 重新获取原文：使用 manifest `papers[].pdf_url` / `doi` / `oa_url`（或 OpenAlex `https://openalex.org/<ID>`），下载到仓库之外的临时目录并先核对 `pdf_sha256` 与 `pdf_bytes`；本次 PDF 均已删除，本仓库不保留全文。
- 与整理基准的关系及文件边界：`datasets/literature/curated_benchmark_points_v014.jsonl`（10 行，`CURATED_NOT_REPRODUCED`）保持不变、未被本批数据改写或覆盖。本任务只负责并仅新增 5 个文件：`scripts/extract_oa_benchmarks_v015.py`、`datasets/literature/oa_benchmark_extracts_v015.jsonl`、`datasets/literature/oa_benchmark_manifest_v015.json`、`docs/research/oa_benchmarks_v015.md`、`tests/test_oa_benchmark_extraction_v015.py`；`datasets/` 下其他并行任务新增的 v015 文件（如 `curated_benchmark_points_v015.jsonl`、`planar3d_benchmarks_v015.json`）不属于本任务产物，其人工核对/验收由对应任务负责。本任务未修改 `artifacts/` 下任何正式报告/校验 artifact，未执行 git commit/push。
