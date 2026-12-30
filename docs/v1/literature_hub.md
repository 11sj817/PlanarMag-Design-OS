# Studio V1 文献自动检索与知识库（`literature_hub`）

- 模块：`src/planarmag/studio/literature_hub.py`
- 测试：`tests/test_studio_literature_hub.py`（32 项，全部离线只读）
- 硬件状态：**NOT_RELEASED**（研究/文献检索门面，不构成设计规则、制造或高压安全依据）
- 状态：**离线门面已实现并验证（软件行为范围）**；实时联网检索、CNKI/IEEE 全文下载、Zotero 数据库写入/刷新均**未实现**（需授权）

## 1. 定位与硬边界

`literature_hub` 为 Studio 文献页与后续研究提供**本地优先、只读、可追溯**的结构化检索门面：

- **仅读取仓库已有文件**：不发起任何网络请求（OpenAlex / Crossref / 网页均不调用），不调用求解器/RPC，不写 git。
- **不触碰 Zotero**：不打开 `zotero.sqlite`、不读取/修改附件或配置；只读取仓库内已导出的 `catalog.jsonl`、JSONL 数据集和上一轮 T18/T19 只读核对产物。
- **不复制全文**：附件只返回只读占位路径（`<ZOTERO_DATA>/storage/<attachment_key>/<filename>`）与哈希/大小；主机绝对路径被脱敏，不复制 PDF/全文进仓库。
- **不编造**：无命中返回空结果 + warning；缺失产物降级为 `pending verification`，不填数值；作者不在本地记录时明确 `count=0` 与 `coverage_note`。
- **来源分层不混用**：每条命中带 `source_kind`、`source_path`、`source_tier`、`evidence_type`、`verification_status`、`status`。

## 2. 数据来源（全部只读）

| 数据层 | 路径 | 当前记录/文件 | 说明 |
|---|---|---:|---|
| Zotero catalog 导出 | `databases/literature/catalog.jsonl` | 104 条 / 1 文件 | 99 条 `fulltext_available=true`，5 条无附件全文；仅编目层，不等于页级核实 |
| curated benchmark points | `datasets/literature/curated_benchmark_points_v014..v018.jsonl` | 50 条 / 5 文件 | 38 个 Zotero key、27 个 DOI；全部 `CURATED_NOT_REPRODUCED`（页级核对，非 PM-DOS 复现） |
| OpenAlex/OA 短摘录 | `datasets/literature/oa_benchmark_extracts_v015/v017/v018.jsonl`、`oa_case_extracts_v013.jsonl` | 184 条 / 4 文件（22 篇 distinct title） | `UNVERIFIED_SNIPPET_NOT_CURATED`，不得当作基准或设计输入 |
| Zotero PDF 数值短摘录 | `datasets/literature/zotero_numeric_extracts_v013.jsonl` | 496 条 / 1 文件（96 key/96 title） | `UNVERIFIED_SNIPPET_NOT_CURATED` |
| OpenAlex 检索元数据 | `datasets/literature/openalex_planar_records_v013.jsonl` | 108 条 / 1 文件 | 仅元数据（99 个 DOI），未核实全文 |
| 工程知识 JSONL | `databases/knowledge/engineering_knowledge.jsonl` | 14 条 / 1 文件 | `THEORY`、`ENGINEERING_ASSUMPTION`、`PAPER_*`、`SIMULATION` 等 |
| 文献抽取 JSONL | `databases/knowledge/literature_extractions.jsonl` | 10 条 / 1 文件 | `FULLTEXT_READ` 8、`REPRODUCED` 1、`ABSTRACT_ONLY` 1 |
| 外部参考基准 | `datasets/external/planar3d_benchmarks_v015.json`（114 条）、`mkf_winding_loss_reference_v013.json`（11 条） | 125 条 / 2 文件、5 个来源仓库 | `UNVERIFIED_EXTERNAL_REFERENCE` / `UNVERIFIED`，禁止直接作训练或设计输入 |
| T18 基准产物 | `artifacts/runs/PM020-OC20-20261229/tasks/T18/{report.md,result.json,shindo2025_via_resistance_4x2.csv}` | 8 行表 + 核对产物 | Shindo INTELEC 2025 4×2 过孔电阻表；只读 |
| T19 基准产物 | `artifacts/runs/PM020-OC20-20261229/tasks/T19/{report.md,result.json,paper_facts.csv}` | 42 条论文事实 | Prakash & Li APEC 2026 6 kW 800 V/50 V；只读 |
| 仓库已有 6 kW 复算文件（回退） | `artifacts/experiments/PM020-20261229-01a2c024/matrix6k/{difference.csv,recalculation.json}` | 8 行 + 复算 JSON | 仅当 T19 产物缺失时用于降级读取（标记来源） |

统计总计（`library_stats()` 当前实测）：**16 个本地数据文件、1093 条统一检索记录**（含 2 条 T18/T19 基准产物记录）、182 个去重 DOI、约 105 个去重作品、376 个聚合作者名。`sources.files_missing=[]`。

## 3. 核实层级（`evidence_hierarchy`）

`library_stats()["evidence_hierarchy"]` 给出互斥计数（合计 = `total_local_records` = 1093），每层带 `label_zh`、`definition` 与 `components`：

| 层级 key | 中文 | 数量 | 口径 |
|---|---|---:|---|
| `abstract` | 摘要/仅元数据 | 114 | catalog 无附件全文 5 + OpenAlex 元数据 108 + `ABSTRACT_ONLY` 抽取 1 |
| `fulltext_verified` | 全文核实（页级/全文核对产物） | 13 | curated 非仿真/实测条目 9 + 行业全文抽取 1 + 工程知识行业条目 1 + T18/T19 基准产物 2 |
| `paper_simulation` | 论文仿真 | 26 | curated 20 + 文献抽取 3 + 工程知识 3 |
| `paper_experiment` | 论文实测 | 30 | curated 21 + 文献抽取 5 + 工程知识 4 |
| `self_inferred` | 自行推断/本地推导 | 6 | 工程知识 `THEORY` 3 + `ENGINEERING_ASSUMPTION` 2 + `SIMULATION` 1（T18 d=1.0 导出附加电阻 4 行在基准包内单独标注，不另算记录） |
| `catalog_fulltext_available` | 目录登记全文可得 | 99 | `fulltext_available=true`，只表示编目有附件，不等于页级核实 |
| `unverified_snippets` | 未核实短摘录 | 680 | OA 184 + Zotero 数值短摘录 496 |
| `external_references` | 外部参考数据（未验证） | 125 | planar3d 114 + MKF 11 |

每层与来源层级（`SOURCE_TIERS`，用于相关度相同时的排序）：

`0 benchmark_artifact` → `1 curated_benchmark` → `2 literature_extraction` → `3 catalog` → `4 engineering_knowledge` → `5 oa_benchmark_snippet / oa_case_snippet` → `6 external_benchmark` → `7 openalex_metadata` → `8 zotero_snippet`。

## 4. 稳定 API

模块级函数（使用仓库根目录，按文件签名自动检测变更并刷新缓存）：

```python
from planarmag.studio import literature_hub as lh

stats = lh.library_stats()
hits = lh.search_literature("via placement", {"author": "Kazuhiro Umetani", "year_from": 2025, "limit": 10})
authors = lh.list_authors(top=20)
profile = lh.author_profile("Ziwei Ouyang")
paper = lh.get_paper("10.1109/APEC51134.2026.11517167")
pack = lh.get_benchmark_pack()
plan = lh.curate_query_plan("PCB过孔")
export = lh.export_bibliography(hits, r"<temp>/biblio.jsonl")
```

测试可用 `LiteratureHub(root)` 指向隔离目录；所有 API 均返回可 `json.dumps(..., allow_nan=False)` 的纯 JSON 对象，且不修改任何输入对象。

### 4.1 `library_stats() -> dict`

返回：

- `catalog`、`curated_benchmarks`、`oa_snippets`、`external`、`knowledge`、`other_literature`、`benchmark_artifacts`、`sources`：文件（路径/存在/字节/SHA-256）、记录数、来源数、分类计数。
- `total_local_records`、`evidence_hierarchy`（见上节）、`priority_author_coverage`。
- `known_gaps`：只读事实与缺口清单（见第 6 节）。
- `hardware_status="NOT_RELEASED"`、`network_used=False`、`read_only=True`、`warnings=[]`。

缺失文件时降级为空计数并附加 `missing_data_files:<n>` / `missing_benchmark_artifacts:<names>` 警告，不抛异常。

### 4.2 `search_literature(query, filters=None) -> dict`

- **检索字段**：title、abstract、authors、venue、year、DOI、keywords、topics、record_id/zotero_key、短 snippet。
- **覆盖来源**：本地 catalog + curated + OA/Zotero 短摘录 + OpenAlex 元数据 + 工程知识/文献抽取 + 外部参考 + T18/T19 基准产物记录。
- **`filters` 支持**：
  - `author`：字符串或字符串列表，大小写不敏感子串匹配（curated 记录的作者由本地 catalog 按 `zotero_key`/DOI/title 连接补充，不伪造）。
  - `year_from` / `year_to`：整数或数字字符串；`year_from > year_to` 返回空列表 + `invalid_year_range`。
  - `evidence_type`：字符串/列表，大小写不敏感，精确匹配（如 `PAPER_SIMULATION`、`PAPER_EXPERIMENT`、`THEORY`、`ENGINEERING_TECHNICAL_GUIDE_CALCULATION`）。
  - `has_fulltext`：布尔（或 `"true"`/`"false"`）；`True` 仅返回本地有全文/全文抽取的记录，`False` 返回其余。
  - `source_kind`：字符串/列表；别名如 `curated`→`curated_benchmark`、`oa`、`zotero`、`openalex`、`knowledge`、`external`、`benchmark` 等。
  - `limit`：默认 20，范围 1–200（越界截断并给 warning）。
- **排序**：`(-score, source_tier, source_kind, record_id)`；分数只看元数据/主题/短摘录，不搜全文。
- **返回**：`results`（每条含 `record_id/title/authors/year/venue/doi/source_kind/source_path/source_tier/evidence_type/evidence_level/verification_status/status/fulltext_available/topics/snippet/score/matched_fields/match_mode`）、`count`、`total_matches`、`truncated`、`filters`（规范化后）、`warnings`。
- **空/非法输入**：空 query → 空列表 + `empty_query`；无命中 → `no_matches_for_query_and_filters`；非 dict filters / 未知 filter key / 非法值 → 忽略非法项并给 warning；非字符串 query → `invalid_query_type:expected_string`；均不崩溃。

### 4.3 `list_authors(top=20)` / `author_profile(name)`

- 聚合口径：本地 **catalog + curated（经 catalog 补作者）+ 基准产物**，按 DOI 或规范化标题去重作品；主题来自 catalog `research_topics`、curated `topic`、基准主题。
- 当前覆盖（`paper_count`）：**Ziwei Ouyang 13**、**Qiang Li 3**、**David J. Perreault 3**、**Kazuhiro Umetani 1**、**Pranav Raj Prakash 4**、**Haruki Shindo 1**、**Charles R. Sullivan 4**；**Fred C. Lee 0**（本地无记录，返回 `count=0` 与 `coverage_note`，明确“本地覆盖、不联网、不代表没有论文”）。注意 catalog 含中文作者名与拉丁名并存，按原样分组，不做跨语言消歧。
- `author_profile(name)`：精确匹配（大小写/空白不敏感）→ 否则全部 token 子串的 partial 匹配（如 `"Ouyang"` → `Ziwei Ouyang`）；无匹配返回 `found=false, count=0, papers=[], coverage_note`。无效输入（空/None/非字符串）返回结构化空结果 + warning。

### 4.4 `get_paper(record_id_or_doi) -> dict`

支持标识：`record_id`（如 `zot-YY66EZPY`）、Zotero key（`YY66EZPY`，大小写不敏感）、DOI（`doi:` 前缀可去，大小写不敏感）、curated `case_id`、抽取/knowledge `record_id`/`entry_id`、OA snippet `record_id`、OpenAlex id（如 `W2609007429`）、外部基准 `case_id`、以及 benchmark-only DOI（仅当对应本地产物存在）。

返回内容：

- 元数据、`source`（kind/path/evidence_status/fulltext_available）、`evidence_level`、主题/标签。
- `attachments`：只读占位路径、catalog 的 `sha256`/大小，并尽量附上 T18/T19 只读核对的 `verified_sha256`/`verified_size_bytes`/`verified_page_count` 与来源；`copied_to_repo=False`、`fulltext_copied=False`。
- 关联：`related_benchmarks`（curated 点摘要）、`related_records`（同 DOI/标题的抽取、knowledge、OA、OpenAlex）、`benchmark_pack_sections`、`reproduction_status`、`limitations`。
- **Shindo**：`catalog_stale.is_stale=true`（catalog 仍 `fulltext_available=false, attachments=[]`，T18 只读核对附件 `N8SJGXY8`，SHA-256 `39f7e150…`；catalog 未改）；`reproduction_status="UNVERIFIED"`。
- **Prakash**：附件 `XLDNN8C7` 关联 T19 核对 SHA-256 `3179766b…`；关联 curated `prakash2026_planar_secondary_winding_loss_simulated_12p2w` 与抽取 `local-prakash-li-800v-50v`；`reproduction_status="UNVERIFIED"`；列出 Lr 70/85 nH 冲突与 Lm 25/13 µH 双口径限制。
- 找不到：`found=false, status="NOT_FOUND", warnings=["record_not_found_in_local_index"]`。

### 4.5 `get_benchmark_pack() -> dict`

输出 `shindo2025`、`prakash2026_6kw`、`curated_cross_reference`、`sources`、`missing_sources`、`warnings`。

**Shindo et al., INTELEC 2025（T18，自动读 CSV/result.json）**：

- 8 行 4×2 表（4 placements × d=0.125/1.0 mm），每行含 `total_resistance_mohm`、`additional_resistance_mohm`、`additional_reported_mohm`、`additional_is_derived_estimate`、`additional_origin`、理想参考 502 mΩ、不确定度、来源说明。
- **d=0.125 mm**（Prototypes 1–4）：附加电阻为 Fig. 15 报告值 140/124/113/100 mΩ（`additional_is_derived_estimate=false`）；**d=1.0 mm**（Prototypes 5–8）：论文未报告附加电阻，`additional_resistance_mohm = total - 502` = 100/92/90/87 mΩ，`additional_reported_mohm=null`、`additional_is_derived_estimate=true`、`additional_origin="DERIVED_ESTIMATE_TOTAL_MINUS_IDEAL_502_MOHM"`，假设 R_i=502 mΩ 在 d=1.0 mm 仍成立（作者未说明）。
- 总电阻：P1 642、P2 626、P3 615、P4 602、P5 602、P6 594、P7 592、P8 589 mΩ；`internal_consistency` 校验 d=0.125 的 total−502 与报告附加一致。
- `source_status="READ_FROM_T18_ARTIFACTS"`，`reproduction_status="UNVERIFIED"`。

**Prakash & Li, APEC 2026 6 kW 800 V/50 V（T19，自动读 result.json / paper_facts.csv；缺失时回退 difference.csv / curated）**：

- 规格：800 V / 50 V、6 kW、615 kHz、2070 W/in³、DMR59、样机 72×60×11 mm。
- **双口径电感**：`Lm` 设计选择 **25 µH**（p.5 §IV，design choice）vs 每台实测 **13 µH**（p.7 §VI，paper measurement）；`Lr` Table II **70 nH** vs 正文 **85 nH**（未解冲突，均保留；Ln≈186 算术对应 70 nH：185.714 vs 152.941）。
- **整机级损耗口径（100 °C 仿真）**：副边 PCB 绕组总损耗 **12.2 W**、SR 端接总损耗 **约 18 W**（`sr_termination_approx=true`）；均为整机两台变压器合计口径，不是单台值，不含器件/磁芯损耗；与本地离线复算（`local_offline_recalculation` 原样保留 T19 `recalculated_offline`；单台副边含本地 link、合计 32.36 W）**不可直接比较**。
- **Fig. 12(b) 层电流**：iS1=25 A、iS2=27 A、iS3=27 A、iS4=25 A；外层占比 (25+25)/104 = **48.077%**；RMS/峰值/积分面定义原文未给出。
- 实测效率：峰值 **98.75%**、满载 **97.8%**（对应整机总损耗 132 W 推导值）。
- `missing_items` 原样保留 T19 六大类缺失项；`paper_absences` 保留 F36–F42；`source_conflicts` 保留 C1–C4；`reproduction_status` 取 T19 `benchmark_reproduction_status` = **UNVERIFIED**。
- 交叉核对 `curated_cross_reference`：curated `prakash2026_planar_secondary_winding_loss_simulated_12p2w` = 12.2 W，与论文事实一致（`curated_12p2w_matches_paper_fact=true`）。
- 产物缺失时：`source_status` 明确标为 `MISSING_*_PENDING_VERIFICATION` 或 `FALLBACK_FROM_MATRIX6K_DIFFERENCE_CSV_T19_ARTIFACTS_MISSING` / `FALLBACK_FROM_CURATED_BENCHMARK_ONLY_*`，所有未取得数值保持 `null`，不编造。

### 4.6 `curate_query_plan(topic) -> dict`

针对 10 个重点领域（`高频平面变压器`、`PCB绕组`、`磁集成`、`PCB过孔`、`端接损耗`、`磁芯损耗`、`高频铜损`、`LLC`、`AIDC`、`AI磁元件优化`）及 generic 回退，输出：

- `status="PLAN_ONLY_NOT_EXECUTED"`、`plan_only=true`、`executed=false`、`network_used=false`、`external_queries_executed=0`。
- `local_search_plan`：本地检索关键词、示例 query、建议作者、本地 source kinds/文件、示例 filters。
- `external_retrieval_plan`：需授权的数据库清单（IEEE Xplore、OpenAlex、Crossref、Semantic Scholar、CNKI，状态均 `NOT_QUERIED`）、计划 query strings、全文策略。
- `evidence_extraction_template`：16 个取证字段模板 + 领域特定关注点 + 必备 provenance 字段 + 核验检查清单。

**仅生成计划，不执行检索、不访问网络、不宣称已检索到任何文献。**

### 4.7 `export_bibliography(results, path) -> dict`

- `results` 可为 `search_literature` 返回 dict 或结果列表。
- 格式由后缀决定：`.jsonl`（紧凑元数据行）、`.bib` / `.bibtex`（`@misc` 元数据条目）。
- 仅包含 `record_id/title/authors/year/venue/doi/source_kind/source_path/evidence_type/verification_status/status/url/zotero_key`，**不包含 abstract/quote/snippet 全文内容**。
- **路径授权**：仅允许 `artifacts/v1_studio/...` 或临时目录（`tempfile.gettempdir()` 与存在的 `D:\Temp\19863\opencode`）；其他路径（如 `databases/`、仓库根、`artifacts/` 其他子目录）抛 `ValueError` 拒绝，不创建文件。写入使用临时文件 + `os.replace` 原子替换。

## 5. 当前本地统计摘要（实测，2026-12-30）

- 文件/记录：catalog 1/104（fulltext 99）；curated 5/50；OA snippets 4/184；Zotero 数值短摘录 1/496；OpenAlex 记录 1/108；知识 JSONL 2/24（工程知识 14 + 文献抽取 10）；外部参考 2/125（planar3d 114 + MKF 11）；T18/T19 基准产物 2 条检索记录；合计 **16 文件 / 1093 条**。
- 去重 DOI 182；去重作品估计 105；聚合作者 376。
- 作者覆盖：Ziwei Ouyang 13、Qiang Li 3、David J. Perreault 3、Kazuhiro Umetani 1、Pranav Raj Prakash 4、Haruki Shindo 1、Charles R. Sullivan 4、Fred C. Lee 0（本地缺失，明确标注）。

## 6. 已知缺口与只读事实（`known_gaps`）

1. `CATALOG_STALE_SHINDO2025`：`catalog.jsonl` 中 `zot-ZEWY43E9` 仍为 `fulltext_available=false, attachments=[]`；T18 只读核查发现 Zotero item 549 实际挂附件 `N8SJGXY8`（PDF 1,256,856 B，SHA-256 `39f7e150…`，7 页）。按只读约束**未刷新 catalog**。
2. `SHINDO_D1_0_ADDITIONAL_DERIVED_ESTIMATE`：d=1.0 mm 附加电阻为导出估计，不是论文报告值。
3. `PRAKASH_6KW_REPRODUCTION_UNVERIFIED`：12.2 W / ~18 W / Fig.12 层电流的独立复现为 **UNVERIFIED**；当前只有论文事实核对与离线复算。
4. `PRAKASH_LR_SOURCE_CONFLICT_70_VS_85NH`：Lr Table II 70 nH 与正文 85 nH 冲突，原文未解，两个值均保留。
5. `PRAKASH_LM_DUAL_SCOPE`：Lm 25 µH 设计选择与 13 µH 每台实测不可混用/平均。
6. `CURATED_POINTS_NOT_REPRODUCED`：50/50 curated 点均为 `CURATED_NOT_REPRODUCED`。
7. `NO_LIVE_NETWORK_RETRIEVAL`：实时 OpenAlex/Crossref 查询、CNKI/IEEE 全文下载未实现，需显式授权。
8. `NO_LIVE_ZOTERO_DATABASE_ACCESS`：不打开 Zotero 数据库；附件路径仅返回占位符。
9. `LOCAL_AUTHOR_COVERAGE_LIMITS`：作者统计仅限本地记录（如 Fred C. Lee 为 0），不做机构消歧、跨语言姓名合并或在线补全。

## 7. 未实现 / 明确排除

- 实时联网检索（OpenAlex、Crossref、Semantic Scholar、IEEE Xplore、CNKI）与在线全文获取/下载。
- Zotero 数据库读写、catalog 自动刷新、附件复制或 PDF 解析（仅读取历史 T18/T19 摘要产物）。
- 语义向量检索/LLM 摘要/自动翻译；当前为确定性关键词/字段子串检索与规则聚合。
- 作者消歧（中文名/英文名别名合并，机构作者如 `Infineon Technologies` 按原样参与计数）。
- 全文级 BM25/短语索引；仅索引元数据、主题/关键词与短摘录。
- 除 JSONL/BibTeX 以外的引用格式（如 RIS、EndNote）。

## 8. 测试与验收

`tests/test_studio_literature_hub.py` 共 32 项 `unittest`，运行：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -B -m unittest discover -s tests -p "test_studio_literature_hub.py" -v
```

覆盖：真实本地数据统计与文件内容独立一致；关键词/作者/年份/evidence_type/has_fulltext/source_kind/limit 检索；DOI 大小写；缺失作者（Fred C. Lee 等）`count=0` graceful；Shindo/Prakash/curated/抽取/knowledge/OA/OpenAlex/外部记录 `get_paper` 与不存在记录；benchmark pack 与 T18 CSV、T19 result.json、curated 12.2 W 逐项一致；缺失产物与 difference.csv 回退不编造数值；10 个领域查询计划均不执行检索/不联网；导出授权路径与拒绝路径；无网络（patch socket）下全部 API 可用；所有 API 调用前后数据文件 SHA-256 与目录清单不变；输入 filters/results 不被修改；模块 AST 导入仅标准库且源码无网络/进程/solver 关键字。
