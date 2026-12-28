# datasets/ 数据集目录约定（SCHEMA）

本文件约定 PlanarMag Design OS（PM-DOS）V0.1.3 本轮新采集数据的存放格式、最小 provenance 字段、单位、许可与状态口径。所有 `datasets/**` 下的 `*.jsonl` / `*.json` 在提交或复现前由 `scripts/validate_datasets.py` 检查，报告写入 `artifacts/validation/datasets_validation_v013.json`（可 `--output` 覆盖）。本约定与 `docs/interfaces/data_protocol.md`（统一数据协议）、`docs/research/`（调研文档）配套使用。

> 本目录只存**小体量、可追溯、机器可读**的数据与元数据；不放 PDF、论文全文、二进制附件或大型原始文件。物理硬件的 `NOT_RELEASED` 边界不变：数据集通过校验不代表任何硬件/制造/绝缘/热放行。

## 1. 目录、文件与跳过规则

- 允许的数据文件：`datasets/**/*.jsonl` 与 `datasets/**/*.json`（UTF-8，可带 BOM）。
- 文档：`README.md`、`SCHEMA.md` 及其他 `*.md` 由校验器跳过（列在报告 `skipped.documentation_files`，不解析）。
- 空目录跳过（列在 `skipped.empty_directories`）；以 `.` 开头的占位文件（如 `.gitkeep`）静默跳过。
- **禁止**放 `*.pdf`（校验判 FAIL `prohibited_file_type`）；**禁止**大文件：默认单文件上限 5 MiB（`--max-file-mb` 可调，超出判 FAIL `file_too_large`）。
- 其它非 JSON 文件（如 `.csv`、`.png`、`.zip`）不会通过校验：报告 `WARN unsupported_file_type` 并列入 `skipped.other_files`；数据请转成 JSONL/JSON，其他材料放 `docs/research/` 或 `artifacts/`。
- 本文件（`SCHEMA.md`）不与其它代理的 `datasets/README.md` 互相覆盖；各数据集保持原有文件，不删除、不改写他人数据。

## 2. 文件格式

### 2.1 JSONL（首选）

- **一行一条 JSON object 记录**；空行忽略；物理行号（1 起）用于定位。
- 严格 JSON：禁止注释、尾随逗号、单引号、未加引号的键。
- 禁止 `NaN`、`Infinity`、`-Infinity` 字面量；禁止溢出为无穷的数值（如 `1e999`）；数值字段不得用字符串 `"NaN"` / `"inf"` / `"Infinity"` 代替（缺失用 `null`）。违反判 FAIL `non_finite_number`。
- 每行必须是 JSON object；标量或数组行判 FAIL `invalid_record_type`。

### 2.2 JSON

顶层允许三种形态：

1. **单条记录**：一个 JSON object（不是下节的包装对象形态）。
2. **记录数组**：`[ {...}, {...} ]`。
3. **包装对象**：顶层 object 含记录数组键 `records` / `items` / `entries` / `rows` / `results` / `cases` / `literature` / `papers` / `documents` / `samples` / `data`（`data` 仅在顶层对象不含 `record_id`/`id`/`title`/`name`/`doi` 等记录标识时才当作包装数组，避免误判"记录内的 data 字段"）。包装对象上其余顶层字段视为共享上下文（如共享 `source_url`、`retrieved_at`、`license`、`usage`、`source_type`），子记录缺失对应字段时继承；共享上下文本身也会被检查 NaN/路径/字符串合法性。

顶层标量判 FAIL `invalid_structure`；数组里的非 object 元素判 FAIL `invalid_record_type`。空 JSONL / 空 JSON / 空记录数组给 `WARN empty_dataset_file`；若整个 `datasets/` 无任何可校验记录，整体状态 `UNVERIFIED`（退出码 2）。

## 3. 最小 provenance 字段（每条记录）

字段名按**大小写不敏感、宽松识别**；可放在记录顶层，也可放在 `provenance` / `source_info` / `metadata` / `source` 子对象中，或从 JSON 包装对象上下文继承。

| 要求 | 规范字段（首选） | 宽松接受的别名 / 标记 | 缺失或非法时 |
|---|---|---|---|
| 来源（外部记录） | `source_url` / `source_doi` / `doi` / `url` 至少一个非空字符串 | `landing_page_url`、`oa_url`、`html_url`、`pdf_url`、`fulltext_url`、`openalex_id`、`api_endpoint`、`repository_url`、`repo_url` | **FAIL `missing_source`** |
| 来源（Zotero/本地文献库片段） | 本地定位键/哈希：`zotero_key`、`attachment_key`、`zotero_db_sha256`、`pdf_sha256`、`local_locator`、`source_locator` 至少一个非空 | `source_type` 含 `ZOTERO` / `local_library` / `local_pdf` / `local_snippet` / `local_attachment` / `local_file` 之一即识别为本地库记录；也可同时带 `doi`/URL | **FAIL `missing_source`**（本地库记录既无 URL/DOI 又无本地键/哈希时） |
| 来源（合成/内部数据） | `internal: true`（或 `synthetic: true`、`is_internal: true`、`is_synthetic: true`），或 `source_type` 为内部值：`synthetic`、`internal`、`generated`、`self_generated`、`computed`、`calculated`、`derived`、`local_derived`、`analytical`、`theory`、`in_house`、`合成`、`内部` 等 | 布尔字符串 `"true"`/`"yes"` 亦可；`source_type` 为内部前缀（`synthetic*`、`internal*` 等）亦可 | 免 URL/DOI；但**时间戳仍必需**。禁止把外部数据标成 internal 规避来源要求 |
| 访问/生成时间 | `retrieved_at` / `generated_at` / `recorded_at` 至少一个非空 **ISO-8601** 字符串（`YYYY-MM-DD` 或带时间/时区，UTC `Z` 或 `±HH:MM` 推荐） | `created_at`、`accessed_at`、`collected_at`、`retrieved_on`、`generated_on`、`recorded_on`、`date_retrieved`、`date_generated`、`date_recorded` | 缺失 **FAIL `missing_timestamp`**；非字符串或不可解析 **FAIL `invalid_timestamp`**（internal/本地库记录同样必需） |
| 用途/许可说明 | `license`、`usage` 或 `source_type` 至少一个非空 | `license_note`、`license_name`、`license_summary`、`license_info`、`usage_note`、`usage_terms`、`usage_restrictions`、`terms`、`terms_of_use`、`rights`、`purpose`、`intended_use`、`source_kind`、`source_database`、`source_api`、`data_origin`、`origin`、`compliance`、`copyright`、`attribution` | **WARN `missing_license_usage`**（不 FAIL，但应在提交前补全，至少写清 `license` 与 `usage`） |
| 数据状态 | `status`（或 `evidence_status`） | 建议新采集记录统一写 `"status": "UNVERIFIED"` 直到人工复核/复现；片段可加 `interpretation_status: "UNVERIFIED_SNIPPET_NOT_CURATED"` | 校验器当前不因缺少 `status` 判 FAIL，但这是本仓库的**强制书面约定**：未验证数据不得写成 `VERIFIED` |

补充口径：

- 一条记录同时出现 `internal: true` 与非内部 `source_type`（如 `web_scrape`、`ZOTERO_PDF_SNIPPET`）会得到 `WARN conflicting_source_classification`，并按显式 `internal` 标记处理。
- 外部记录若把 DOI 写在 `url` / `landing_page_url` 等字段的 `https://doi.org/...` 链接中，会被规范化后纳入 DOI 重复检查。
- JSONL 最小示例：

```json
{"record_id":"openalex-W123","title":"...","doi":"10.1234/example.2026.1","landing_page_url":"https://doi.org/10.1234/example.2026.1","retrieved_at":"2026-12-28T03:41:50+00:00","source_type":"literature_metadata","usage":"bibliometric discovery only","license":"CC0-1.0","status":"UNVERIFIED"}
```

```json
{"record_id":"zotero-snip-0001","title":"...","source_type":"ZOTERO_PDF_SNIPPET","zotero_key":"22DIPXAJ","attachment_key":"K5BRSXB9","pdf_filename":"TI_SLOA120_PowerPAD-Layout-Guidelines.pdf","pdf_sha256":"455041312fee0cee","page":2,"retrieved_at":"2026-12-28T03:46:14Z","interpretation_status":"UNVERIFIED_SNIPPET_NOT_CURATED","usage":"uncurated raw snippet; human check required before use"}
```

```json
{"record_id":"syn-via-001","source_type":"synthetic","internal":true,"generated_at":"2026-12-28T00:00:00+00:00","license":"internal-use-only","usage":"unit test / method validation only","status":"UNVERIFIED","value_si":1.0e-3,"unit":"ohm"}
```

## 4. 数值、单位与“原始 vs 换算”

- **内部单位用 SI**（与 `docs/interfaces/data_protocol.md` §1 一致）：m、m²、Hz、A、V、W、Ω、K（温度另可显式标 `°C`，字段名 `_c` 或 `unit: "degC"`）。字段名优先带单位后缀：`_m`、`_m2`、`_hz`、`_a`、`_v`、`_w`、`_ohm`、`_s`、`_kg`、`_k`。
- **工程单位仅用于展示/原始记录**：必须显式带后缀或 `unit` 字段，如 `_mm`、`_um`、`_mohm`、`_khz`、`_uh`、`_mm2`；不得把 mm 值写进 `_m` 字段，不得把 kHz 写进 `_hz`，不得把 `%` 与分数混用。
- 每个物理数值应有明确单位（通过字段名后缀或 `unit` / `*_unit` 字段）；无量纲量写 `unit: "1"`。
- **原始值与换算值分开保存**：原始观测/摘录放 `value_raw` / `*_raw` + `raw_unit`（或 `value_as_reported`），换算后的 SI 值放 `value_si` / `*_si`；保存换算因子/公式/出处（`conversion`、`conversion_note`、`derived_from`、`formula`）。不得用换算值覆盖原始值，不得静默修改粘贴的原文数字。
- **PDF 片段/图表估读**：`snippet` 原文与解释出的数值分开；推断/估读数值必须标 `evidence_type: "ESTIMATED_DIGITIZATION"`（或 `digitized: true`）并带 `page` / 图表号 / 上下文定位；在人工核对前保持 `UNVERIFIED`。一个片段里出现数字不等于已确定其单位、条件或适用域。
- 禁止 `NaN`/`Infinity`（见 §2.1）；缺失值用 `null`，并在 `notes` 说明缺失原因。
- 禁止混层：文献/网页摘录不是 L4 实验数据，也不得未经说明混入 L2 训练集（见协议 §4）；如用于特征/校准必须显式记录 `tier` 与 `rationale`。

## 5. 路径、本地 Zotero 片段与隐私

- **绝对路径检测（`absolute_path`）**扫描所有字段键和值；按规则分两档，均可配置：
  - **默认 FAIL**（`--abs-path-severity fail|warn|off`，默认 `fail`）：
    - Windows 盘符/用户路径：`C:\Users\...`、`D:\Temp\...`、`D:\文献\ZoteroData\...`（规则 `windows_user_path` 若含 `\Users\`，否则 `windows_absolute_path`）；
    - UNC：`\\server\share...`（`unc_path`）；
    - `file://` / `file:///...` URI（`file_uri_path`）。
  - **默认 WARN**（`--posix-path-severity fail|warn|off`，默认 `warn`）：POSIX 用户目录 `/home/<user>...`、`/Users/<user>...`、`/root/...`（规则 `posix_user_path`）。用于避免因逐字引用上游公开源码注释中的开发机路径而误判 FAIL；需要硬门禁时设为 `fail`。
- **本地 Zotero 片段允许引用本地文件，但必须相对/哈希**：保存 `pdf_filename`（仅文件名或仓库内相对路径）、`zotero_key`、`attachment_key`、`pdf_sha256`（允许 16 位十六进制前缀，如 `455041312fee0cee`，并在 manifest 说明）；**不要**保存完整绝对路径。Zotero 数据库只读信息用 `zotero_db_sha256` 或 `file:<encoded-abs-path>` 占位符，不要写 `D:\文献\ZoteroData\zotero.sqlite` 这类真实绝对路径。
- 运行期/清理清单（如 `oa_case_manifest` 的 `cleanup.work_dir`、`cleanup.files[].path`）不要把 `D:\Temp\...` 本机临时目录写入提交产物：改为相对路径/占位符（如 `<work_dir>`）并保留 sha256、bytes、deleted 等审计字段。
- URL（`https://...`，即使路径里含 `/home/` 或 `/Users/`）不是本地路径，不会被判违规。
- 豁免：`--path-allow-regex REGEX`（可重复）对匹配的字符串/模式跳过绝对路径检测；仅在确有需要时使用并记录原因。
- 校验报告不复制命中的路径文本，只报告字段名（已脱敏）、规则名与长度；`root` 只记录相对/目录名标签，不写绝对根路径。

## 6. 外部数据许可与合规

- 默认**只存元数据与必要的事实型数值**；不复制论文全文、出版社 PDF、整本手册或大段受版权保护原文；PDF/全文仅以只读方式引用（路径/哈希）。
- 每条外部记录/数据集必须尽量写清 `license` 与 `usage`（用途）：
  - 可再分发（CC-BY-4.0、CC0、MIT、Apache-2.0、BSD、public domain 等）：写明许可证名称/SPDX、署名/版权、来源链接；第三方代码或数据另记 commit/版本（参见 `docs/research/README.md` §许可证与引用原则）。
  - 不可再分发/仅元数据（all rights reserved、无许可证、GPL 系等）：只存书目元数据、链接、短引文与哈希，`license` 写 `"metadata-only"` 或具体限制，`usage` 写明"仅内部调研/不得再分发"；禁止复制其代码、数据表或全文。
  - Zotero 片段：只读打开数据库（`mode=ro&immutable=1`），不导出/复制 PDF；片段限短摘录并保留 `zotero_key`/`attachment_key`/`pdf_filename`/`pdf_sha256`/`retrieved_at`，并在 manifest 的 `compliance` 中记录 `full_text_copied: false` 等事实；一律 `UNVERIFIED`。
  - OpenAlex/Crossref 等 API 元数据：保留 `source_api`、`api_endpoint`、`retrieved_at`、`query`；遵守速率限制，不借此下载全文许可不明的 PDF。
- 缺失 `license`/`usage`/`source_type` 等说明只是 WARN，但提交前应补全；声称外部来源却既无 URL/DOI（或本地定位键）又无时间戳的记录会判 FAIL。

## 7. 重复行与重复 DOI

- 规范 JSON 完全相同的记录（同一文件或跨文件）→ `WARN duplicate_record`，列在报告 `duplicates.records`（含 sha256、次数、位置）。
- 规范化 DOI（去 `https://doi.org/`、`doi:` 前缀，转小写）在记录间重复 → `WARN duplicate_doi`，列在 `duplicates.dois`；`doi`/`source_doi` 字段格式不合法 → `WARN malformed_doi`。
- Zotero 多片段数据同一论文的 DOI 会在多条 snippet 中出现，属预期重复但仍在报告中列出；请人工确认是否为同一文献的多页/多关键词摘录，或删除真正重复行。
- 重复只 WARN，不改变退出码；WARN 不等于通过验收，主会话/复核人应逐项审阅。

## 8. 与 `docs/research/`、现有协议/schema/数据库的关系

- `docs/research/*.md` 是**人的调研记录与论证**（来源分析、commit pin、许可证判断、只读边界、结论与局限）；`datasets/` 是其中**机器可读的数据/元数据沉淀**。数据集应有对应 `docs/research/` 文档说明其来源、检索式、筛选标准、许可与已知局限（建议在记录或 manifest 里加 `doc_ref`，如 `docs/research/xxx.md`），`docs/research/` 文档也应链接数据集相对路径。
- 文献元数据字段与 `schemas/LiteratureRecord.schema.json` / `databases/literature/catalog.jsonl` 的语义对齐：`record_id`、`title`、`authors`、`year`、`venue`、`doi`、`url`、`attachments`（`path` 用相对路径或仅 `sha256`）、`evidence_status`、`research_topics`。不复制 Zotero 完整数据库，不存全文附件。
- 知识抽取/工程知识条目遵循 `ExtractedKnowledge` / `EngineeringKnowledgeEntry` 的字段口径（来源定位、证据类型、验证状态、局限、适用范围）；复现结果遵循 `ReproductionResult`。统一字段约定见 `docs/interfaces/data_protocol.md`。
- 数据层级（L0–L4）与证据状态按协议 §4 标注；合成/内部测试数据必须 `internal`/`source_type` 标记且不得伪装为实测或材料库数据。

## 9. 校验工具、报告与退出码

```powershell
# 默认：扫描 datasets/，写 artifacts/validation/datasets_validation_v013.json
python scripts/validate_datasets.py

# 临时根目录试跑（不覆盖正式报告）
python scripts/validate_datasets.py --root D:\Temp\preview_root --output D:\Temp\datasets_preview.json

# 可配置项
python scripts/validate_datasets.py --abs-path-severity warn --posix-path-severity fail --path-allow-regex "D:\\Temp\\fixture" --max-file-mb 5
python scripts/validate_datasets.py --abs-path-severity off --posix-path-severity off
python -m unittest tests.test_validate_datasets -v
```

- **退出码**：`0` = 通过且无 FAIL（`VERIFIED`，允许有 WARN）；`1` = 至少一个 FAIL（`FAILED`）；`2` = 无数据集文件或没有任何可校验记录（`UNVERIFIED`）。参数用法错误由 argparse 返回 2。
- 报告顶层键：`status`、`exit_code`、`files`（文件名/格式/大小/sha256/记录数/失败数/警告数/状态）、`records`（可校验记录总数）、`failures`、`warnings`、`duplicates`（`records`/`dois`）、`skipped`（`documentation_files`/`other_files`/`empty_directories`）、`policy`。每条 problem 含 `severity`、`code`、`message`、`file`、`line`（JSONL 行号或 null）、`record`（1 起序号或 null）、`field`（字段路径，已脱敏）、`details`。
- 主要 FAIL 码：`invalid_json`、`non_finite_number`、`invalid_record_type`、`invalid_structure`、`missing_source`、`missing_timestamp`、`invalid_timestamp`、`absolute_path`（默认）、`file_too_large`、`prohibited_file_type`、`invalid_encoding`、`invalid_string`、`not_serializable`、`file_unreadable`。
- 主要 WARN 码：`missing_license_usage`、`duplicate_record`、`duplicate_doi`、`malformed_doi`、`conflicting_source_classification`、`empty_dataset_file`、`no_dataset_files`、`no_records_validated`、`unsupported_file_type`、`absolute_path`（`--abs-path-severity warn` 或默认的 POSIX `posix_user_path`）。

## 10. 提交前检查清单

- [ ] 文件为 `*.jsonl` / `*.json`，严格 JSON，无 `NaN`/`Infinity`、无尾随逗号；JSONL 一行一条 object 记录。
- [ ] 外部记录有 `source_url`/`source_doi`/`doi`/`url`（或文献 API 的 `landing_page_url`/`openalex_id` 等别名）+ ISO-8601 `retrieved_at`/`generated_at`/`recorded_at`。
- [ ] Zotero/本地片段有 `zotero_key`/`attachment_key`/`pdf_sha256` 与 `retrieved_at`，`pdf_filename` 仅为文件名/相对路径；不存绝对路径。
- [ ] 合成/内部记录标注 `internal: true` 或内部 `source_type`，仍带生成时间；不冒充外部/实测数据。
- [ ] 写明 `license` 与 `usage`（或 `source_type`/`compliance` 等等价说明）。
- [ ] 新记录带 `"status": "UNVERIFIED"`；未复现/未人工核对的结论不得写 `VERIFIED`。
- [ ] 数值带单位且内部用 SI；原始值与换算值分开，换算过程可追溯；估读/数字化值显式标注。
- [ ] 无 PDF、无大文件、无全文/受限内容；外部数据许可与署名已记录。
- [ ] 对应 `docs/research/` 文档已说明来源、检索/筛选过程、许可与局限。
- [ ] 运行 `python scripts/validate_datasets.py`：无 FAIL；所有 WARN（重复 DOI、缺许可说明等）已审阅并说明。
