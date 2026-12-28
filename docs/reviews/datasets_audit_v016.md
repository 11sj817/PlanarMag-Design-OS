# 数据集 / 许可证 / 来源记录独立审计（V0.1.6 / v016）

- **审计对象**：`datasets/` 下的数据集（curated v014/v015/v016、OA v015 摘录、GitHub planar3d v015 外部数据）、对应 `docs/research/` 文档，以及 canonical `artifacts/validation/datasets_validation_v013.json`。
- **审计方式与边界**：独立只读审计（subagent）。**未修改任何数据、代码、配置或 canonical 校验报告；未 git commit/push；未联网下载；未运行求解器；未打开 Zotero 数据库或 PDF 原件。** 仅写入两份外部临时预览（均在 `D:\Temp\19863\opencode\`）与本文件 `docs/reviews/datasets_audit_v016.md`。
- **两个快照（因并行代理在审计期间生成了 v016 数据）**：
  - **S1**：2026-12-28T13:21:27Z（本地 21:21 +08），`datasets/` 仅含 v014/v015 数据：25 个数据文件 / 902 条记录 / 0 FAIL / 84 WARN。
  - **S2**：2026-12-28T13:31:40Z（本地 21:31 +08），`datasets/literature/curated_benchmark_points_v016.jsonl` 已落盘（13:29:47Z 首见，13:31:31Z 重写为最终 `94422d19…`；其后至审计结束未再变化）：26 个数据文件 / 912 条记录 / 0 FAIL / 84 WARN。其研究文档 `docs/research/curated_benchmarks_v016.md` 于 13:33:12Z 出现并在审计期间持续修订（文档快照 13:34:31Z，54,111 B；数据文件不变）。
- **结论口径**：`VERIFIED` 仅指本轮在所列检查范围内观察到符合预期；`UNVERIFIED` 指本审计无法安全取得的证据；`FAILED` 指观察与预期矛盾。**来源页真伪、引文是否逐字来自原文、数值相对原始论文/PDF 的准确性，本轮未独立重取原文核验**（详见 §6）。

## 0. 结论速览

| 范围 | 本轮结论 | 关键证据 |
|---|---|---|
| `scripts/validate_datasets.py` 只读预览 | **VERIFIED（工具口径，exit 0）**：S1 25 文件/902 条/0 FAIL/84 WARN → S2 26 文件/912 条/0 FAIL/84 WARN | 两份预览均保留；S2 与磁盘 26/26 文件哈希一致；84 条 WARN 均可解释且可接受（§1） |
| canonical `artifacts/validation/datasets_validation_v013.json` | **已落后于当前数据（S1 状态）**，本审计按指令未覆盖它 | canonical（12:50:39Z）为 25 文件/902 条/84 WARN；S2 为 26/912/84；需由主会话/属主在 v016 定稿后重新生成（F-09） |
| curated v014 + v015（20 行） | **VERIFIED（内部一致性/字段/单位/哈希前缀/文档统计）**；回原文引文与数值准确性 **UNVERIFIED** | 20/20 与 `zotero_numeric_manifest_v013.json` 一致；10/10 v015 `provenance` 与顶层一致；单位换算全部通过；无重复/无缺失 provenance（§2） |
| curated v016（10 行，S2 新增） | **文件已验证通过**：10 行、0 FAIL、5 条 `duplicate_doi` WARN；内部一致性/单位/占位符/provenance/文档计数 **VERIFIED**；回原文与数值准确性 **UNVERIFIED** | 10/10 与 v013 manifest 一致；与 v015 仅复用 Souza 2026 一篇（p.9 Table 7 独立量，非重复）；三版合计 30 行 / 23 来源 / 16 DOI（§2.7） |
| OA v015（48 行片段 + manifest） | **VERIFIED（计数/哈希链/清理/占位符/许可字段）**；原始 PDF/OpenAlex 元数据真伪 **UNVERIFIED**；**1 项 Low–Medium 记录缺口**（逐行 caution 未写入 JSONL，仅存在于文档与部分 manifest 字段） | 6 篇 × 8 条 = 48；9 次下载、3 失败；清理 9 文件 10,245,352 B；绝对主机路径 0；许可逐篇/逐行记录完整（含 `null`）（§3） |
| GitHub planar3d v015 | **VERIFIED（本地文件哈希/114 cases/commit 固定/许可证原文/合规清点）**；上游原始字节与二手论文数值真伪 **UNVERIFIED** | 18 文件 307,353 B + 主清单 366,082 B = 673,435 B；7/7 包装 JSON canonical hash 通过；GPL/无许可/CC-BY 仅出现在主清单元数据，未复制文件（§4） |
| 阻断级问题（Critical/High） | **无** | 0 FAIL；无 PDF 残留；无本机绝对路径；无禁止许可证文件复制（§5） |

---

## 1. 实际执行的只读检查与 validator 结果

### 1.1 命令与产物

```powershell
# S1（v016 落盘前）
python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_audit_v016_preview.json
# Dataset validation: VERIFIED (exit 0)
# root: datasets | files: 25 | records: 902 | failures: 0 | warnings: 84

# S2（v016 落盘后，最终数据状态）
python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_audit_v016_preview_after_v016.json
# Dataset validation: VERIFIED (exit 0)
# root: datasets | files: 26 | records: 912 | failures: 0 | warnings: 84
```

| 报告 | 字节 | SHA-256 | `generated_at` (UTC) | 覆盖 |
|---|---:|---|---|---|
| S1 预览 `datasets_audit_v016_preview.json` | 129,447 | `a25298628f2faf3a4bb9ceda90ca408e5c96ea98b0af53fe7569bab97ddf1854` | 2026-12-28T13:21:27+00:00 | 25 文件 / 902 条 / 0 FAIL / 84 WARN |
| S2 预览 `datasets_audit_v016_preview_after_v016.json` | 130,764 | `b67fcfd35c0ed268442ade3a01dc53ed1fcfa8d1efdf12f7aa4f2357aedd39ba` | 2026-12-28T13:31:40+00:00 | 26 文件 / 912 条 / 0 FAIL / 84 WARN |
| canonical `artifacts/validation/datasets_validation_v013.json`（**未修改**） | 129,447 | `39c9c85f5007a16f696b8a18a715cf915f5a186eb4643d87799ea87b4ef9a2d6` | 2026-12-28T12:50:39+00:00 | 25 文件 / 902 条 / 0 FAIL / 84 WARN（= S1） |

- S1 预览与 canonical 的 JSON 对象除 `generated_at` 外完全相等；S1 预览 `files[].sha256` 与当时磁盘 25/25 文件一致。
- S2 预览与 S2 时磁盘 26/26 个数据文件 SHA-256 一致（v016 文件 `sha256 = 94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`、37,488 B、10 条、0 FAIL、5 WARN）；S2 时磁盘上全部 `*.json/*.jsonl` 集合与报告 `files` 完全一致（26 个）。`datasets/` 总文件数 43（26 数据 + 14 文档 + 3 其他）。
- 报告根标签为相对名 `datasets`，未写绝对根路径；`skipped`（S2，与 S1 相同）：文档 14 个、其他非 JSON 文件 3 个（`external/mkf_sources/TestWindingLosses.h`、`external/planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab`、`..._int.tab`）、空目录 0 个；v016 未向 `datasets/` 新增文档或非 JSON 文件（其研究文档位于 `docs/research/`，不参与 `datasets/` 校验）。
- **注意**：canonical 报告仍停留在 12:50:39Z 的 25 文件/902 条状态，未包含 S2 的 v016；本审计按任务约束未覆盖 canonical（见 F-09）。

### 1.2 文件级结果（S2，26 个数据文件）

| 文件 | 记录 | FAIL | WARN | 字节 |
|---|---:|---:|---:|---:|
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | 41 | 0 | 0 | 125,341 |
| `datasets/external/manifest_v013.json` | 1 | 0 | 0 | 11,827 |
| `datasets/external/mas_examples/` 4 个 JSON（各 1 条） | 4 | 0 | 0 | 2,542 / 2,263 / 3,354 / 2,481 |
| `datasets/external/mkf_winding_loss_reference_v013.json` | 11 | 0 | 13 | 229,498 |
| `datasets/external/planar3d/sources/ansys-pyetk/{EI,EP,RM}_planar_rectangular.json` | 3 | 0 | 0 | 15,453 / 13,424 / 20,299 |
| `datasets/external/planar3d/sources/kicad-pcb-magnetics/{jlcpcb_8l_fasthenry_cases,jlcpcb_8l_fasthenry_results,p66_p70_mhz_validation_results}.json` | 3 | 0 | 0 | 5,573 / 104,366 / 29,117 |
| `datasets/external/planar3d/sources/litzgen/paper_coil.json` | 1 | 0 | 0 | 2,702 |
| `datasets/external/planar3d_benchmarks_v015.json` | 114 | 0 | 0 | 366,082 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | 10 | 0 | 6 | 25,267 |
| `datasets/literature/curated_benchmark_points_v015.jsonl` | 10 | 0 | 5 | 37,308 |
| `datasets/literature/curated_benchmark_points_v016.jsonl`（S2 新增） | 10 | 0 | 5 | 37,488 |
| `datasets/literature/oa_benchmark_extracts_v015.jsonl` | 48 | 0 | 3 | 58,474 |
| `datasets/literature/oa_benchmark_manifest_v015.json` | 6 | 0 | 0 | 115,720 |
| `datasets/literature/oa_case_extracts_v013.jsonl` | 40 | 0 | 4 | 32,686 |
| `datasets/literature/oa_case_manifest_v013.json` | 4 | 0 | 0 | 72,551 |
| `datasets/literature/openalex_planar_records_v013.jsonl` | 108 | 0 | 2 | 65,168 |
| `datasets/literature/openalex_planar_summary_v013.json` | 1 | 0 | 0 | 6,345 |
| `datasets/literature/zotero_numeric_extracts_v013.jsonl` | 496 | 0 | 43 | 310,567 |
| `datasets/literature/zotero_numeric_manifest_v013.json` | 1 | 0 | 0 | 54,875 |
| **合计（S2）** | **912** | **0** | **84** | — |

（上表 WARN 列合计 81 条：13 `absolute_path` + 68 `duplicate_doi`；另有 3 条 `unsupported_file_type` 属于非 JSON 文件 `TestWindingLosses.h` 与两个 `.tab`（不在 26 个数据文件之列），合计 84 条。S1 合计 902 条：除 v016 行与 `duplicate_doi` 归属变化外，其余 25 个文件的记录/FAIL/字节与上表相同。）

### 1.3 84 条 WARN 分类与三方基线对比

基线为外部临时快照 `D:\Temp\19863\opencode\datasets_validation_v015_oa_baseline.json`（12:20:34Z，14 文件 / 717 条 / 0 FAIL / 79 WARN：`duplicate_doi 65`、`absolute_path 13`、`unsupported_file_type 1`）。S2 相对基线新增 12 个数据文件（+195 条：curated v015 10、OA extracts 48、OA manifest 6、planar3d 主清单 114、planar3d 7 个包装 JSON 7、curated v016 10），WARN 净增 5 条，**`failures` 始终为 0**。v016 落盘未造成任何 FAIL、未新增 WARN 类别，也未新增 `duplicate_doi` 组数；它的 5 条 WARN 全部是既有 DOI 组因文件排序（`curated_v016` 排在 `openalex/zotero` 之前）而把“首次出现位置”移到 v016 文件。

| WARN 码 | S1 数量与归属 | S2 数量与归属（v016 落盘后） | 基线→S2 | 审阅结论 |
|---|---:|---|---|---|
| `duplicate_doi` | 68 组：zotero 47、curated v014 6、curated v015 5、oa_case_extracts_v013 4、oa extracts 3、openalex records 3 | **68 组**：zotero 43、curated v014 6、curated v015 5、**curated v016 5**、oa_case_extracts_v013 4、oa extracts 3、openalex records 2 | 65 组 → 68 组（+3 个新 DOI 组，均为 S1 中 v015 文件带来） | **可接受（预期）**：同一论文多片段/manifest 元数据共享 DOI；`duplicate_record` 恒为 0。v016 的 5 条：`10.3390/en19020382`(6 次)、`10.1109/63.931082`(7)、`10.1109/gpecom65896.2025.11061939`(7)、`10.1109/APEC51134.2026.11517167`(6)、`10.1049/iet-pel.2017.0086`(7)；Souza 组 `10.18618/rep.e202623` 由 21→22 次，首现仍在 curated v015 行 1。 |
| `absolute_path`（POSIX，WARN 级） | 13：`mkf_winding_loss_reference_v013.json` 的 `provenance.source_comments` | 13：同一文件同一字段 | 13 → 13（无新增） | **可接受**：上游 MIT 源码注释中作者公开路径 `/home/alf/OpenMagnetics/` 的逐字引文（同串亦在 `mkf_sources/TestWindingLosses.h`），非本机路径、非 Zotero/用户目录；按 SCHEMA §5 POSIX 路径默认 WARN 处理。 |
| `unsupported_file_type` | 3：MKF `.h`（v013 既有）+ FBW-open 两个 `.tab`（v015 新增） | 3：同上 | 1 → 3（+2） | **可接受**：`.tab` 为逐字保留的上游 ASCII 原始数据表（各 858 数据行），已结构化进 planar3d 主清单 48 条 cases；列为 `skipped.other_files`。 |

- 新增文件专项：v015 新增 8 个 JSON（planar3d 7 包装 + 主清单）0 FAIL/0 WARN；`planar3d/` 目录单独预览 = VERIFIED、`files: 7`（7 条包装记录）、2 条 `unsupported_file_type` WARN、0 FAIL；`oa_manifest_v015` 0 FAIL/0 WARN；curated v015 与 OA extracts 的 WARN 全为上述 `duplicate_doi`；curated v016（10 条 / 37,488 B / SHA `94422d…0cf5`）0 FAIL、5 条 `duplicate_doi`、无路径/缺失字段警告。
- **可接受性总结**：84 条 WARN 均不指向未记录来源、未脱敏本机路径、重复数据行或禁止文件类型；无新增 WARN 类别；v016 落盘后 WARN 总数不变。**WARN 可接受，但不等同于“零警告”**；同时提醒 canonical 报告需在 v016 定稿后重生成以反映 S2。

---

## 2. curated v014 + v015（+ v016）独立核对

### 2.1 v014 / v015 文件级事实（实际计算）

| 文件 | 行数 | 字节 | SHA-256 | `case_id` 唯一 | `status` | `verification_status` | quote 长度 | 含 DOI 行 / 无 DOI 行 |
|---|---:|---:|---|---|---|---|---|---|
| `curated_benchmark_points_v014.jsonl` | 10 | 25,267 | `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5` | 10/10（三文件合计 30/30 唯一） | 10/10 `CURATED_NOT_REPRODUCED` | 10/10 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` | 66–204（≤300） | 8 / 2 |
| `curated_benchmark_points_v015.jsonl` | 10 | 37,308 | `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c` | 10/10 | 10/10 同上 | 10/10 同上 | 38–232（≤300） | 7 / 3 |
| `curated_benchmark_points_v016.jsonl`（S2） | 10 | 37,488 | `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5` | 10/10 | 10/10 同上 | 10/10 同上 | 102–276（≤300） | 8 / 2 |

- 三文件字节数、SHA-256 与各自 `docs/research/curated_benchmarks_v014.md`、`_v015.md`、`_v016.md`（文档快照 13:34:31Z）头部声明一致。
- v014 的 `retrieved_at = 2026-12-28T05:25:20Z`、v015 为 `2026-12-28T12:30:37Z`、v016 为 `2026-12-28T13:35:00Z`，各自 10 条一致且与文档第 3 行一致（v016 的时间戳说明见 F-08）。

### 2.2 来源、DOI 与本地占位符

- **不同来源文档**：v014 8 篇 + v015 8 篇 + v016 8 篇；v014 与 v015 零重叠；v016 与 v014 零重叠；v016 与 v015 仅共用 `W9A845LJ`（Souza 2026，p.9 Table 7 的 PT-B 最高温度 65.2 °C，物理量/页码/工况与 v015 的 p.7 两条不同）→ 三版合计 **23 篇不同来源 / 23 个 `zotero_key`**。
- **DOI**：v014 8 行（6 个唯一 DOI）、v015 7 行（5 个唯一 DOI）、v016 8 行（6 个唯一 DOI）；三版去重后 **16 个不同 DOI**（v016 与 v015 交集仅 `10.18618/rep.e202623`），`source_url` 均为对应的 `https://doi.org/<DOI>`（大小写无关后缀匹配 23/23 带 DOI 行）；所有 DOI 形式合法。
- **无 DOI 行**：v014 2 行（Fineline、Dixon）、v015 3 行（Ferroxcube、Power Integrations、TI AN-2020）、v016 2 行（Mukherjee NREL 预印本、Siemens 白皮书）= **7 行 / 7 篇**，`doi = null`，`source_url` 均为 `<ZOTERO_DATA>/storage/<attachment_key>/<pdf_filename>`，7/7 与记录字段严格一致；无真实盘符路径、无 Zotero 完整数据库路径。
- **Zotero 定位字段**：30/30 行 `zotero_key`、`attachment_key`、`pdf_filename`、`pdf_sha256`（16 位小写十六进制）非空；**30/30** 与 `datasets/literature/zotero_numeric_manifest_v013.json` 的 `scanned_pdfs[]` 按 `(zotero_key, attachment_key)` 唯一匹配，且 `pdf_filename`、`pdf_sha256[:16]` 完全相同、`page ≤ pages`、`status = OK`。**这仅证明与本地 v013 manifest 一致，不等于本轮重新计算了原 PDF 的完整 SHA-256。**

### 2.3 quote 与可重现性（严格限定）

- 30/30 条 `quote` 非空、单行、无换行/控制字符、含阿拉伯数字；长度全部 ≤300 字符；无重复 quote。
- 三份文档均声明 quote 为指定页 PDF 文本层“空白归一化后的连续原文子串”，且生成时已回查指定页；v015/v016 的 `provenance.quote_normalization` 均记录同一说明。
- **本轮未做且不能声称已完成**：未打开 `<ZOTERO_DATA>` 下任何 PDF、未做 PyMuPDF 文本抽取、未逐字回原文比对 quote、未查看 v016 文档中提到的局部渲染裁剪图。因此 quote 的“原文逐字可重现性”在本审计中为 **UNVERIFIED（受限于不访问 Zotero 全文）**；本轮只验证了 schema、哈希前缀与字段一致性。
- 文本层异常观察：v016 #2（Hu 2001）quote 含 `0.655 m ,`（Ω 字形缺失）；v016 文档解释为 PDF 文本层缺字并声称以渲染图核对印刷页为 `0.655 mΩ`——该解释合理但本轮无法独立验证，维持 UNVERIFIED。
- 额外观察：`pdf_sha256` 只保留 16 位（64-bit）前缀（与 v013 manifest 一致），非完整 64 位哈希；属既有口径，碰撞概率极低但非零。

### 2.4 单位 / SI 换算与数值

- 全部 30 条 `value_si == value × 换算因子`（相对误差 < 1e-9），`value_si` 正且有限。单位对计数（三版）：`mohm→ohm` 9、`unit 1→1` 2、`K/W→K/W` 2、`K→K` 2、`%→1` 3（6%→0.06；23%→0.23；21%→0.21）、`mm→m` 1、`mW/cm^3→W/m^3` 1、`ohm→ohm` 1、`uH→H` 3（1.98、1.8、15.33 µH）、`nH→H` 1、`W→W` 3（59.8、12.2、55）、`degC→degC` 2（112 °C、65.2 °C）。
- 温度口径符合 SCHEMA §4：温差/温升用 `K`（1.5 K、32 K），绝对温度用 `degC` 并在 `unit_si` 显式保留 `degC`；无量纲 `F_R` 用 `unit: "1"`；百分比按分数存 `value_si`。工程单位只出现在 `value`/`unit` 原文侧，SI 在 `value_si`/`unit_si`。
- `conditions` 中 `frequency_hz`：v014 7/10、v015 7/10、v016 9/10（唯一缺省为 #10 Siemens 过孔 DC 公式，DC），合计 23/30，与三份文档一致。

### 2.5 重复 / 同值 / provenance 完整性

- 三版 30 行：精确重复行 0；`case_id` 重复 0；相同 `(value_si, unit_si)` 组 0；相同 `(quantity, value, unit)` 组 0。
- 同文档同页多条（均不同物理量，不是重复）：Souza 2026 p.7（v015 #1 Rac vs #2 Llk）、Wang 2025 p.6（v015 #3 Llk vs #4 副边 Rac）、Hu 2001 p.8（v016 #2 FEA Rac vs #3 解析误差）、Mensouri 2025 p.6（v016 #4 副边 Rac vs #5 集成漏感）。
- 每条记录均具备完整 provenance 字段（`case_id`、`title`、`year`、`doi`、`source_url`、`zotero_key`、`attachment_key`、`pdf_filename`、`pdf_sha256`、`page`、`quote`、`value`、`unit`、`value_si`、`unit_si`、`quantity`、`conditions`、`notes`、`scope_limits`、`source_kind`、`topic`、`status`、`verification_status`、`license_note`、`usage`、`retrieved_at`），无缺失/空值（`doi = null` 为明确无 DOI 情况）。
- v015、v016 各 10/10 有 `provenance` 对象（`source_type = ZOTERO_PDF_PAGE`，含定位字段、`quote_normalization`、`full_text_copied = false`、`pdf_modified = false`，共 9 个子字段），与顶层定位字段逐项一致；**v014 10 条无 `provenance` 对象**（仅顶层字段）——版本间 schema 不对称，不构成校验失败（F-02）。
- `license_note`：30/30 均非空。v014：8 条版权论文 + 2 条厂商/TI 材料；v015：6 条版权论文 + 3 条厂商文档 + 1 条 MDPI CC BY 4.0（含完整署名）；v016：Lin 2026 `CC BY 4.0 (MDPI Energies…)` 含署名、Taylor 2017 与 Mensouri 2025 标注 HAL 存档/开放存档及署名、Prakash 2026 版权 IEEE、Mukherjee 2021 标注 NREL 会议预印本、Siemens 2022 标注厂商白皮书 internal research use。`usage` 30/30 声明 research-only、非设计规则、非硬件放行证据、已核页但未复现。

### 2.6 v015 文档统计与数据一致性（逐项核对；文档未在本轮被修改）

| 文档声明（`curated_benchmarks_v015.md`） | 实际数据（S1/S2 均不变） | 结果 |
|---|---|---|
| 10 行 / 37,308 B / SHA-256 `03fb909e…f872c` | 一致 | 一致 |
| 与 v014 合计 20 条、16 篇不同来源（8+8 无重叠）、11 个 DOI、5 篇无 DOI | 20 行、16 来源、11 DOI、5 无 DOI | 一致 |
| 主题分布：planar_winding_ac_resistance 6、via_thermal 3、planar_transformer_thermal 3、leakage_inductance 2、via_ac_resistance 2，其余 4 类各 1 | 完全一致 | 一致 |
| `source_kind`：PAPER_EXPERIMENT 7、PAPER_SIMULATION 7、ENGINEERING_TECHNICAL_GUIDE_CALCULATION 2，其余 4 类各 1（合计 20） | 完全一致 | 一致 |
| 年份：v014 2006/2013/2019(2)/2020/2021/2023/2026(3)；v015 2001/2013/2025(4)/2026(4) | 完全一致 | 一致 |
| quote 长度 v015 38–232、v014 66–204；`frequency_hz` v015 7/10、v014 7/10 | 一致 | 一致 |
| 本文件 5 条 WARN 均为 `duplicate_doi`，计数 21/7/15/6/6 | S1 全部一致；S2 仅 `10.18618/rep.e202623` 因 v016 行 8 增至 22（首现仍在 v015 行 1），其余 7/15/6/6 不变 | 一致（S2 的 +1 来自 v016） |
| 20 个 `case_id` 在两文档均有出现；v015 表的 `value`/`unit`/`source_kind` 可查 | 逐条匹配 | 一致 |

### 2.7 v016（S2 新增）独立核对与文档一致性

- **文件**：10 行、37,488 B、SHA-256 `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5`；27 个顶层字段与 v015 完全同集合；10/10 `status = CURATED_NOT_REPRODUCED`、`verification_status = CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`。并行代理在 13:29:47Z 写入的首版（SHA `cd0c55…`）于 13:31:31Z 被重写为当前版本；审计结束前未再变化。
- **10 条内容一览**（DOI、来源、值）：#1 Lin 2026 `10.3390/en19020382` 1.8 µH → 1.8e-6 H（实测漏感）；#2 Hu 2001 `10.1109/63.931082` 0.655 mΩ → 6.55e-4 Ω（FEA）；#3 同文 23% → 0.23（解析 vs FEA 误差）；#4 Mensouri 2025 `10.1109/gpecom65896.2025.11061939` 0.2 mΩ → 2e-4 Ω（FEA）；#5 同文 15.33 µH → 1.533e-5 H（FEA）；#6 Prakash 2026 `10.1109/APEC51134.2026.11517167` 12.2 W；#7 Taylor 2017 `10.1049/iet-pel.2017.0086` 21% → 0.21；#8 Souza 2026 `10.18618/rep.e202623` 65.2 °C；#9 Mukherjee 2021（无 DOI，NREL 预印本）55 W；#10 Siemens 2022（无 DOI，厂商白皮书）3.47 mΩ → 0.00347 Ω。
- **单位换算**：10/10 精确（见 §2.4 计数）；`%` 按分数、`degC` 显式保留。**quote**：102–276 字符、全部 ≤300、无换行、全部含数字；`provenance` 10/10 与顶层一致且两 flag 为 false（9 个子字段）。**占位符**：2/2 无 DOI 记录的 `<ZOTERO_DATA>/storage/<attachment>/<filename>` 匹配。**manifest**：10/10 与 `scanned_pdfs[]` 的 key 对、文件名、sha16、`page ≤ pages`、`status = OK` 一致。
- **去重与版本关系**：与 v014 无来源重叠；与 v015 仅共用 Souza 2026（`W9A845LJ/MXHU3GPB`，sha `ba98d3ee6eced644`，v016 行 8 为 p.9 Table 7 Tmax 65.2 °C；v015 行 1–2 为 p.7 的 Rpca 1.42 Ω 与 Llk 1.98 µH）——物理量、页码、`value_si` 均不同，不是重复；三版 `case_id` / `(value_si, unit_si)` / `(quantity, value, unit)` 均无碰撞。`source_kind`：PAPER_SIMULATION 6、PAPER_EXPERIMENT 3、ENGINEERING_TECHNICAL_GUIDE_CALCULATION 1；`topic`：leakage_inductance 2、planar_winding_ac_resistance 2、ac_resistance_model_deviation 2、winding_loss 1、transformer_loss 1、planar_transformer_thermal 1、via_dc_resistance 1。
- **文档一致性**（对 `docs/research/curated_benchmarks_v016.md` 13:34:31Z 版本核对）：文档声明的 10 行/37,488 B/SHA `94422d…0cf5`、validator 26 文件/912 条/0 FAIL/84 WARN、v016 5 条 WARN 计数（6/7/7/6/7 与 Souza 22）、三版合计 30 条 / 23 篇来源 / 16 个 DOI / 7 篇无 DOI、主题表、`source_kind` 表（10/1/1/13/1/3/1 = 30）、年份表（2001×3…2026×10，合计 30）、`frequency_hz` 9/10→23/30、quote 102–276→38–276、全部 10 个 `case_id` 与数值在文档中出现——**均与数据一致**。文档仍在被属主修订（数据文件未变），其中将 `provenance` 写成“8 个子字段”，实际 v015/v016 均为 **9 个**（`attachment_key, full_text_copied, page, pdf_filename, pdf_modified, pdf_sha256, quote_normalization, source_type, zotero_key`）——文档笔误（F-04）；文档宣称 `Ran 14 tests — OK` 本轮未复跑、不核验（F-10）。

---

## 3. OA v015（`oa_benchmark_extracts_v015.jsonl` + `oa_benchmark_manifest_v015.json`）

### 3.1 文件与计数

| 文件 | 字节 | SHA-256 | 记录/结构 |
|---|---:|---|---|
| `oa_benchmark_extracts_v015.jsonl` | 58,474 | `dda855c2be401b018662ce87f78d0f1cc7439be5877fa5948cc62431c3798ea8` | 48 行，每行 23 字段；`record_id` 48/48 唯一 |
| `oa_benchmark_manifest_v015.json` | 115,720 | `ae10cf95d599fe37158dfe40c88e8f9d8ac2c46b4b19ee89871279bed563be86` | `schema_version 0.1.5`、`status OK`；`papers` 6 条、`failures` 3 条、`cleanup.files` 9 条；validator 将 `papers[]` 作为 6 条记录校验（0 FAIL / 0 WARN） |

- **48 行片段**：6 篇 × 每篇 8 条 = 48，逐篇与 `papers[].snippet_count` 一致；`keyword_counts` 与按 `openalex_id` 分组的片段实际类别计数 6/6 一致；`record_id` 无重复；quote 无重复、无换行/控制字符。
- **quote / 字符数**：长度 39–297 字符，全部 ≤300；`quote_char_count == len(quote)` 48/48；8 条以 `...` 结尾（截断标记），全部含阿拉伯数字（与文档 §4 一致）；全部 `status = UNVERIFIED`、`interpretation_status = UNVERIFIED_SNIPPET_NOT_CURATED`、`pdf_deleted = true`、`source_type = openalex_oa_pdf_snippet`。
- **字段一致性**：48/48 的 `openalex_id` 均属于 6 篇 `papers[]`；每篇的 `title`、`year`、`doi`（含 `null`）、`license`（含 `null`）、`pdf_sha256`（完整 64 位）、`pdf_bytes` 与 manifest 完全一致；片段 `page` 最大值 ≤ 对应 `pages_scanned ≤ page_count`。

### 3.2 查询、候选与下载/失败账目（实际重算）

- 查询 9 条、全部 `status = OK`、8 个主题分组（`dowell_foil_winding_loss` 出现 2 次）；原始 `returned` 合计 90，`oa_with_pdf` 合计 69，过滤 21（90−69=21）。
- 候选 62 = 排除 7（`excluded_prior_version`，与 `excluded_known_candidates` 7 条一一对应）+ 低于阈值 13（得分均 ≤5.0，阈值 6.0）+ 进入队列 42；队列 `attempt_queue_order` 42 个唯一 ID，前 9 个与 `downloads.details[].candidate_id` 顺序完全一致，后 33 个均为 `not_attempted`。
- 下载 9 次：HTTP 200 且解析成功 6 篇（`application/pdf` 5 + `application/octet-stream` 1）；失败 3 篇（HTTP 403 ×2：TechRxiv 预印本、MiUN DiVA 学位论文；HTTP 404 ×1：IEEE Xplore 直链），均在 `failures[]` 与 `downloads.details[]` 如实记录，无片段产出；`parse`：成功 6、失败 0、无文本层 0、无匹配片段 0、删除失败 0；`stop_reason = max_papers_reached`。
- 约束：62/62 候选 `is_oa = true` 且均有 `pdf_url`；`retrieved_at = 2026-12-28T12:28:30+00:00`、`generated_at = 2026-12-28T12:34:07+00:00` 与文档一致。

### 3.3 清理哈希 / 字节 10,245,352 与工作目录占位符

- `cleanup.files[]` 9 条：每条 `path` 均为 `<TEMP>/oa_pdfs_v015/<OpenAlex ID>.pdf`；`work_dir = <TEMP>/oa_pdfs_v015`，`remaining_files_in_work_dir = []`、`all_files_verified_absent = true`、`verified_absent_after_run = true`、`existed_before_delete/deleted/verified_absent` 均 true。
- 字节合计重算：9 条 `bytes` 之和 = **10,245,352**，等于 `total_bytes_deleted`；其中 6 篇成功解析 PDF 合计 **10,222,706**（等于 `total_pdf_bytes_successfully_parsed`、也等于 `papers[].pdf_bytes` 之和），3 个失败响应体合计 **22,646**（5,532 + 146 + 16,968）。
- 哈希链逐条核对 9/9 通过：`cleanup.files[].sha256 == downloads.details[].cleanup_sha256 == downloads.details[].downloaded_sha256`，字节数三处一致；6 篇成功解析的 `papers[].pdf_sha256/pdf_bytes` 与清理条目一致；3 个失败条目 `pdf_sha256 = null`、`stage = download_failed` 且 `cleanup_deleted = true`。清理时间戳 12:33:09–12:34:07 UTC。
- 占位符/路径：对 manifest 与 extracts 的全部字符串做 Windows 盘符、UNC、`/home|Users|root/`、`file://` 正则扫描，**命中 0**；`cleanup.files[].path` 9/9 以 `<TEMP>/oa_pdfs_v015/` 开头，无绝对主机路径。

### 3.4 许可记录与 caution（重点核查）

| 论文（OpenAlex ID） | 许可（manifest/逐行） | 类型 | 片段行数 | caution 是否保留 |
|---|---|---|---:|---|
| W7166848645、W7247876727（无 DOI）、W4384916748、W7251128378 | `cc-by` | article ×3、**preprint ×1（W7251128378，Zenodo）** | 32（各 8） | 预印本 caution **仅在文档**（`oa_benchmarks_v015.md` §2.5 第 130 行、§6.5 第 243 行：“Zenodo 预印本，未经同行评审…不得单独作为设计规则”）；manifest `papers[].type = "preprint"` 可机读；**extracts JSONL 中无 type/caution 字段** |
| W7117370248 | `cc-by-nc-nd` | article | 8 | 文档 §2.1 第 61 行、§6.5：“非商业、禁止演绎；仅保存短引文与元数据”；manifest/extracts 的 `license` 逐行 `cc-by-nc-nd` 可机读；`usage` 为全库统一通用文本 |
| W7214887010 | `null`（OpenAlex 未给出） | article | 8 | 文档 §2.6 第 136 行、§6.5：“未核验出版方条款，按 metadata-only 处理，仅保存短引文/元数据，不再分发”；manifest/extracts 的 `license = null`；**无 license_note/caution 字段** |

- **结论**：许可字段本身记录齐全（6 篇、48 行，含 `null` 显式值，无“漏填”；`license_note` 字段不存在）；三类特殊情形的 caution **在 `docs/research/oa_benchmarks_v015.md` 中均已保留且表述明确**，并在 manifest 的 `license`/`type` 字段部分机读；**但 extracts JSONL 的 48 行使用同一条通用 `usage`，没有逐行/逐篇 `license_note`、`caution` 或 `type`**（预印本信息只在 manifest `papers[].type`；无许可与 NC-ND 的“metadata-only/不得再分发”提示只在文档正文）。下游如果只读 JSONL，可能遗漏 preprint 与 metadata-only 提示 → 记为 **F-01（Low–Medium）**，建议在 v016 抽取器中为记录增加 `license_note` / `caution` / `publication_type` 等字段；v015 当前仅短片段（≤300 字符）+ 链接/哈希，未复制全文，合规风险有限。
- 另外：3 个失败尝试的 HTTP 错误响应体（HTML）曾落盘（合计 22,646 B，均 ≤1 MiB）并哈希后删除，已在文档中如实说明，属可接受且透明的记录方式。
- 文档 hash/字节/计数（48 行 58,474 B、manifest 115,720 B、10,245,352、10,222,706、22,646 等）与文件实测逐项一致。

---

## 4. GitHub planar3d v015

### 4.1 文件、字节与哈希

- `datasets/external/planar3d/` 实际 **18 个文件 = 307,353 B**（`.md` 9、`.json` 7、`.tab` 2；7 个 JSON 全部位于 `sources/`，均为 `pmdos-external-provenance-wrapper-v015` 包装对象；`.md` 含 README、4 个 LICENSE、上游说明/DESIGN.md，`.tab` 为 FBW-open 原始表）；`datasets/external/planar3d_benchmarks_v015.json` **366,082 B**；两者合计 **673,435 B**，与文档/主清单声明一致。
- 主清单 `local_files` 18 条：路径集合与磁盘 18 文件**完全相等**，每条 `bytes` 与 `sha256` 18/18 一致，`local_file_count = 18`、`local_total_bytes = 307,353`。
- `README.md` 的哈希表 17 行（不含 README 自身）字节合计 299,622、17/17 与主清单 `local_files` 一致；README 自身 7,731 B 列于主清单。
- 上游条目：`upstream_files` 17 条（10 条 `verbatim` + 7 条包装 `upstream_json_wrapped`）+ `upstream_referenced_only` 4 条（仅引用、未存本地）= 文档“21 个 upstream 条目”。`verbatim` 10 条的 `sha256/bytes` 与本地 `local_files` 一致；7 条包装的 `bytes/sha256` 指向本地包装文件且与 `local_files` 一致，`upstream_bytes/upstream_sha256` 与包装内字段及主清单 `upstream_files` 一致。
- **包装 JSON canonical hash**：对 7/7 条包装对象取 `records[0]`，以 `json.dumps(records[0], sort_keys=True, separators=(",", ":"), ensure_ascii=False/True)` 计算 SHA-256，均**精确等于** `upstream_canonical_sha256`；包装内 `commit`、`license`、`source_url`、`upstream_bytes` 与主清单一致。**未重新下载上游原始字节**，因此 `upstream_sha256` 与上游站点内容的一致性本轮为 UNVERIFIED（仅验证包装/清单内部链条自洽）。

### 4.2 114 条 cases 与 commit / 许可

| dataset_id | cases（声明=实际） | 仓库（固定 commit） | 许可 |
|---|---:|---|---|
| `kicad_pcb_magnetics_jlcpcb_8l_fasthenry` | 16 | `johnatmorlock/kicad-pcb-magnetics` @ `208a79489a2ba72296f2033d8a19f99e55ad7ccf` | MIT |
| `kicad_pcb_magnetics_p66_p70_mhz_validation` | 35 | 同上 | MIT |
| `kicad_pcb_magnetics_published_benchmarks` | 6 | 同上 | MIT |
| `fbw_open_ansys_fr_vs_freq_fbw` | 24 | `woutershans/FBW-open` @ `252c7c85dabcaf6904393ac2c2ddeb6680109f31` | MIT |
| `fbw_open_ansys_fr_vs_freq_int` | 24 | 同上 | MIT |
| `litzgen_paper_coil_validation` | 5 | `jonahsaunders/litzgen` @ `12712b55060f1d835db7b7953a0fc86cc16aa7dc` | MIT |
| `ansys_pyetk_planar_configs` | 4 | `ansys/ansys-pyetk` @ `d513c9630a547163a020e1fd29aa022741de2873` | Apache-2.0 |
| **合计** | **114**（`case_id` 114/114 唯一；各 dataset 计数与 `case_count` 全匹配） | 4 仓库，4 个 40 位十六进制 commit | MIT 110 + Apache-2.0 4 |

- 114/114 条具备 required 字段非空：`case_id`、`dataset_id`、`evidence_type`、`source_repo`、`source_path`、`source_locator`、`source_url`、`raw_url`、`commit`、`license`、`retrieved_at`、`usage`、`status`、`verification_status`、`provenance`；全部 `status = UNVERIFIED`、`verification_status = UNVERIFIED_EXTERNAL_REFERENCE`、`retrieved_at = 2026-12-28T12:39:44Z`。
- 一致性：每条 `commit` 与所属 dataset 的 commit 一致、40 位 hex、嵌入 `source_url` 与 `raw_url` 两者；`source_url` 全部为 `github.com/.../blob/<commit>/...`，`raw_url` 全部为 `raw.githubusercontent.com/.../<commit>/...`；`license`/`source_repo` 与 dataset 上下文一致；嵌套 `provenance` 的 `source_url/commit/license/retrieved_at/verification_status` 与顶层一致（mismatch 0）。
- `source_line`：60 条为整数行号、54 条为 `null`（对应 JSON 行指针/表格行等，均有 `source_locator`，如 `rows[0]`、`data/...tab:2`）。

### 4.3 LICENSE 原文与来源 commit 固定

| 本地 LICENSE 文件 | 字节 | 内容判定 | 本地 SHA-256（与主清单/README 一致） |
|---|---:|---|---|
| `planar3d/licenses/kicad-pcb-magnetics-LICENSE.md` | 1,070 | MIT 原文（Copyright (c) 2026 JohnAtMorlock） | `e5b91d665be31a4dc00ddb339a70d518f1a3138e408d99ccc005abdbcee3fd35` |
| `planar3d/licenses/FBW-open-LICENSE.md` | 1,069 | MIT 原文（Copyright (c) 2026 Hans Wouters） | `8d5fc49519e39152505561e0551c6a88db3bec11511161be437ada5a98a6a15f` |
| `planar3d/licenses/litzgen-LICENSE.md` | 1,071 | MIT 原文（Copyright (c) 2026 Jonah Saunders） | `aa4e2015ceae60f505a6154114d9ea8f2155c1e98b945fbec5b0644ce62deb3a` |
| `planar3d/licenses/ansys-pyetk-LICENSE.md` | 11,388 | Apache License 2.0 原文（含 Synopsys/ANSYS 版权行） | `8d7da2b2d97ac13d64af8a03f296204fe7c0ee771075b4abf0f44e613e001550` |

- 4 个收录仓库均在主清单 `upstream_files` 与全部打包 JSON 中固定到单一 commit（上表 4 个 40 位 hash），无分支名/浮动 URL；`repositories_checked` 25 个仓库的 HEAD 快照仅作记录。
- LICENSE 原文与上游 GitHub 文件“逐字节相同”本轮未联网重取（UNVERIFIED）；本地完整性（声明哈希/字节 vs 磁盘）已验证。

### 4.4 合规清点：GPL / 无许可 / CC-BY（impedora 等）只记录未复制

- **目录清点**：`planar3d/` 下 18 个文件仅来自 4 个许可兼容仓库（README、4 个 LICENSE、kicad 5 个源文件、FBW-open 3 个、litzgen 2 个、ansys-pyetk 3 个），不存在任何 `impedora`、`FEM_Magnetics_Toolbox`、`HaslamPCB`、`PowerMagProject`、`Planar_Transformer`、`planar-studio`、`APM_reference_plot`、`junyunPE`、`wondersure`、`magfem`、`UIMicro` 等仓库的文件；扩展名仅 `.md`/`.json`/`.tab`。
- **文本搜索**：对 `planar3d/` 18 个文件搜索 `GPL-3.0`/`GNU GENERAL PUBLIC`/`CC-BY`/`Creative Commons`/`impedora`/上述被排除仓库名，**命中 0**。相同搜索在主清单 `planar3d_benchmarks_v015.json` 中的命中全部位于 `repositories_checked`、`gaps_and_not_collected`、`upstream_referenced_only` 等**仅记录元数据**的字段（例如 `impedora/validation` 标注 CC-BY-4.0 数据未复制、`Sunidhi-Satika/Planar_Transformer` 无许可、`upb-lea/FEM_Magnetics_Toolbox` GPL-3.0 只记录不复制）；主清单 `cases[].source_repo` 只出现 4 个许可兼容仓库。
- **仅引用未落盘**的 4 个上游文件（`jlcpcb_8l_fasthenry/results.csv`、`p66_p70_mhz_validation/results.csv`、`published.py`、`test_winding.py`）均 `stored_locally = false`，本地 `planar3d/` 中无对应文件（已按文件名清点）。
- 结论：**未发现 GPL / 无许可 / CC-BY-4.0 来源的文件或代码被复制进仓库**；对它们的提及仅为 `docs/research/github_planar3d_data_v015.md` 与主清单中的记录性元数据，符合 AGENTS.md §4 与末段（第 81 行）及 SCHEMA §6。

### 4.5 绝对主机路径与本地数值抽查

- 对 `planar3d/` 18 个文件与主清单全部字符串做 Windows 盘符、UNC、POSIX 用户目录、`file://` 扫描：**命中 0**（URL 的 `https://` 路径未误报为本地路径）。`datasets/` 全部 JSON/JSONL 的解码字符串扫描中，除 MKF 上游注释 `/home/alf/OpenMagnetics/`（13 处，见 §1.3）外，Windows/UNC/`file://` 绝对路径命中 0；v016 文件无任何路径警告。
- 本地数值抽查（仅验证与仓库内本地文件一致，不证明上游论文/求解器正确）：FBW 48/48 条 cases 的 `copper_thickness_oz`、`frequency_khz`、`solid_loss_w` 与两个 `.tab`（各 859 行 = 1 行表头 + 858 行数据）对应 `tab_line` 精确一致；kicad JLC 16/16 条 cases 与包装 `results.json` 的 `rows[]` 共有数值字段全部相等（如 `L_fh_uH = 58.264873961568874`）。其余 dataset（P66–P70、published、litzgen、PyETK）未在本轮逐值重算（其文档声称由离线测试逐项回溯）。
- 文档文字瑕疵：`docs/research/github_planar3d_data_v015.md` §7.2 写 `planar3d/` 目录单独校验为“8 个文件（7 条包装记录）”，实际预览报告为 `files: 7`（7 个 JSON 包装记录、0 FAIL、2 WARN），目录内磁盘文件共 18 个（含 9 个 `.md`、2 个 `.tab`）；“8 个 JSON 文件”仅适用于“7 个包装 + 主清单”的合计。属文档措辞问题，不影响数据与门禁（F-03）。

---

## 5. 问题清单、严重度与建议

| 编号 | 严重度 | 类型 | 问题 / 观察 | 建议 |
|---|---|---|---|---|
| F-01 | **Low–Medium** | Observation（已验证） | `oa_benchmark_extracts_v015.jsonl` 48 行共用同一通用 `usage`；三类特殊来源（`cc-by-nc-nd` W7117370248、无许可 `null` W7214887010、预印本 W7251128378）的 caution 只写在 `docs/research/oa_benchmarks_v015.md`；manifest 仅有 `license`（含 `null`）与 `type=preprint`，extracts 无 `type`/`license_note`/`caution` 字段 | 在 v016 抽取器中为每行增加 `license_note`/`caution`/`publication_type`（或按论文写入 manifest `papers[].caution` 并让 JSONL 引用）；补齐前消费方必须同时读取研究文档；不需改写 v015 既有文件 |
| F-02 | Low | Observation（已验证） | curated v014 的 10 条记录只有顶层定位字段，无 v015/v016 式的 `provenance` 对象（`source_type = ZOTERO_PDF_PAGE`、`full_text_copied=false` 等），版本间 schema 不对称 | 在 v016 或 schema 说明中明确 v014 为旧格式，或未来版本以后向兼容方式补 `provenance`；不建议原地改写已交付 v014 |
| F-03 | Low（仅文档） | Observation（已验证） | `github_planar3d_data_v015.md` §7.2 把目录预览写成“8 个文件（7 条包装记录）”；实际报告 `files: 7`（7 个包装 JSON 记录）、`other_files: 2`（`.tab`）、`documentation_files: 9`（`.md`），目录内磁盘文件共 18 个 | 修订措辞为“7 个 JSON 文件（7 条包装记录，0 FAIL）+ 2 个 `.tab`（2 WARN）+ 9 个 `.md` 跳过（共 18 个文件）”，并保留预览报告为证 |
| F-04 | Low（仅文档） | Observation（已验证） | `curated_benchmarks_v016.md`（13:34:31Z 版本）第 20 行写 v015/v016 各有“8 个 `provenance` 子字段”，实际两版均为 **9 个**（`attachment_key, full_text_copied, page, pdf_filename, pdf_modified, pdf_sha256, quote_normalization, source_type, zotero_key`） | 把“8 个”改为“9 个”（数据文件无需改动） |
| F-05 | Info | Observation（已验证） | 既有 84 条 WARN 全为可解释项：`duplicate_doi` 68（同论文多片段/manifest 元数据；v016 落盘后仅归属变化，总数/组数不变）、`absolute_path` 13（MKF 上游 MIT 源码注释中作者路径 `/home/alf/OpenMagnetics/`）、`unsupported_file_type` 3（MKF `.h` + FBW 两个逐字 `.tab`）；无 `duplicate_record`、无 `missing_*`、无 Windows/UNC 路径 | 判定为可接受；若未来追求零 `unsupported_file_type`，可在 SCHEMA/validator 中为“逐字保留的 `.tab`/`.h` 上游附件”设专门规则并说明理由，不建议静默移除原始 `.tab` |
| F-06 | Info | Observation（已验证） | 研究文档命令示例含 `D:\Temp\19863\opencode\...` 本机临时路径；数据集/manifest 内无此类路径 | 允许（SCHEMA §5 只限制 `datasets/` 产物）；若对外分享文档可替换为 `<TEMP>/...` 占位符 |
| F-07 | Info | Limitation | curated 的 `pdf_sha256` 仅为 16 位十六进制前缀（64-bit），且本轮只能与 v013 manifest 交叉核对，不能排除 manifest 与 curated 同源漂移；Zotero 原 PDF 与 quote 逐字重现未重取 | 保持现状可接受；未来版本可记录完整 SHA-256 或文件字节数；如需提升证据等级另立授权任务只读回查 Zotero |
| F-08 | Info | Observation（已验证） | v016 记录 `retrieved_at = 2026-12-28T13:35:00Z` 为固定声明值，早于/晚于实际写入时间约 3.5 分钟（文件 mtime 13:31:31Z，S2 预览 13:31:40Z，文档头部同样写 13:35:00Z）；且该文件在 13:29:47Z→13:31:31Z 被重写一次、文档 13:33–13:34Z 持续修订 | 与属主确认时间戳口径（声明时间 vs 实际生成时间）；数据文件最终版已稳定并通过校验；文档定稿后以其头部 SHA 为准 |
| F-09 | Low（交付物同步） | Observation（已验证） | canonical `artifacts/validation/datasets_validation_v013.json`（12:50:39Z）仍为 25 文件/902 条/84 WARN，未包含 S2 的 curated v016（26/912）；S2 的预览仅存于外部 temp | 由主会话/属主在 v016 定稿后运行 `python -B scripts/validate_datasets.py` 重新生成 canonical（并同步后续 `artifacts/DELIVERY_MANIFEST.json` 等）；本审计按约束未写入 artifacts |
| F-10 | Info | Observation（已验证） | v016 文件 `94422d…` 与文档统计（30 条 / 23 来源 / 16 DOI / 7 无 DOI、主题/证据类型/年份/quote/频率覆盖、5 条 WARN 计数）经独立重算一致；但文档中的“14 tests OK”与渲染图核对印刷页 `0.655 mΩ` 本轮未复跑/未验图 | 文档定稿后可由 CI/属主复跑 `tests.test_curated_benchmark_points_v016`；本审计不把该测试结果计入自身证据 |

**无 Critical / High / 阻断问题；无 FAILED 检查项。**

---

## 6. 结论边界与证据分级

### 6.1 VERIFIED（本轮实际观察到且符合预期）

1. `validate_datasets.py` 预览：S1 25 文件/902 条/0 FAIL/84 WARN；S2 26 文件/912 条/0 FAIL/84 WARN（exit 0）；S2 与磁盘 26/26 文件哈希一致；84 WARN 逐项分类并确认可接受；v016 未引入 FAIL 或新 WARN 类别。
2. curated v014+v015+v016：行数 10+10+10、`case_id` 30 唯一、状态全为 `CURATED_NOT_REPRODUCED`、`verification_status` 全为 `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`；DOI/本地 `<ZOTERO_DATA>` 占位符格式与字段一致（23 带 DOI 行、7 无 DOI 行）；30/30 哈希前缀/文件名/Zotero 键对/页数/`status=OK` 与 `zotero_numeric_manifest_v013.json` 一致；单位换算 30/30 精确；无重复/同值记录；provenance 字段无缺失（v015/v016 另有 10+10 一致的 `provenance` 对象）；v015 文档与 v016 文档（13:34:31Z 快照）的统计、哈希/字节、WARN 计数均与数据一致。
3. OA v015：48 行 = 6 篇 × 8；manifest 6 篇 / 9 次下载 / 6 成功 / 3 失败（403×2、404×1）；清理 9 文件哈希链与字节合计 10,245,352 B 自洽且全部 `deleted/verified_absent`；占位符无绝对主机路径；quote 39–297 字符 ≤300 且 `quote_char_count` 48/48 一致；许可逐篇/逐行记录（含 `null`），caution 在文档中保留；仓库无 PDF 残留（全仓扫描 0 个 `.pdf`，含 `artifacts/archive` 428 个文件）。
4. planar3d v015：18 文件 307,353 B、114 cases、合计 673,435 B；本地文件哈希/字节 18/18 与主清单一致；114 cases 的 `case_id` 唯一、来源/commit/许可/状态/provenance 完整一致；4 个仓库固定 commit、4 个 LICENSE 原文存在且哈希一致；7/7 包装 payload canonical hash 通过；GPL/无许可/CC-BY 未复制（文件清点 + 文本搜索 0 命中于 `planar3d/`）；`planar3d/` 与主清单无绝对主机路径；FBW 48/48、JLC 16/16 本地数值抽查一致。

### 6.2 UNVERIFIED（本审计不能安全取得或未检查的必需证据）

1. **来源页真伪与数值准确性**：未重新获取/打开 OA 原始 PDF、Zotero PDF、原论文/厂商 PDF、Zenodo 记录、GitHub 上游仓库；因此无法独立确认：curated 引文（v014/v015/v016 共 30 条）是否逐字来自指定页、数值与工况是否准确属于原文；OA 下载 PDF 是否真为对应论文版本（仅 manifest 内 URL/哈希/字节自洽）；planar3d 上游字节是否与固定 commit 的 raw 文件一致（仅本地包装/清单哈希自洽）以及二手转述（P55–P70、EPC9149/EPC9174、Ouyang 2012、litzgen 等）与原始文献是否一致。
2. **求解器/复现**：未运行任何 FEMM/Maxwell/Dowell/分析脚本；`CURATED_NOT_REPRODUCED` 与 `UNVERIFIED_EXTERNAL_REFERENCE` 语义保持不变；数据集不构成模型精度、设计规则或硬件放行证据（硬件 `NOT_RELEASED`）。
3. **完整 64 位 PDF 哈希**：curated 记录与 v013 manifest 仅有 16 位前缀；本轮未计算 Zotero 原文件的完整 SHA-256。
4. **v016 测试与渲染图**：未运行 `tests.test_curated_benchmark_points_v016`、未查看生成期渲染裁剪图；文档自述结果不计入本审计证据。

### 6.3 观察 / 推断 / 假设 / 未知

- **Observation（直接观察）**：§1–§4 与 §2.7 的所有计数、哈希、字段、文本命中、单位换算均为本轮对磁盘文件的 Python/正则实际运行结果；两份外部预览与磁盘文件哈希一致。
- **Inference（推断）**：由内部一致性推断“未发现数据篡改、重复灌水、绝对路径泄漏或禁止许可证复制”；“文档统计与数据一致说明文档基于当前数据撰写”，但不推断原始来源内容真实。
- **Assumption（假设）**：以 S2（13:31:40Z 预览 + 13:34:31Z v016 文档快照）为最终状态；外部临时基线 `datasets_validation_v015_oa_baseline.json`（12:20:34Z）视为 v015 写入前的有效基线（其记录数与 v014 文档一致：14 文件 / 717 条 / 79 WARN）。
- **Unknown（未知）**：来源页/原文真伪与数值准确性；上游 raw 字节一致性；OA 站点当前条款与 PDF 当前可得性；v016 文档在 13:34:31Z 之后仍可能被属主继续润色（数据文件已稳定）。

---

## 7. 附：本轮只读检查命令与关键文件指纹

- 校验预览命令：S1 `python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_audit_v016_preview.json`；S2 `python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_audit_v016_preview_after_v016.json`（均 exit 0）。
- 其余检查：PowerShell 7 下以 `@' ... '@ | python -B -` 管道执行的只读内联 Python（不落盘脚本），覆盖：JSONL 逐行解析/字段/单位换算；`zotero_numeric_manifest_v013.json` 的 `scanned_pdfs[]` 交叉核对；三版 curated 跨版本去重；OA manifest 计数/哈希链/字典扫描；planar3d 本地文件 SHA-256/包装 canonical hash/cases 校验/`.tab` 行解析对比；全仓 `*.pdf` 与扩展名清点；全 `datasets/` 原始文本与解码字符串路径正则扫描；`docs/research/*` 文本引用核对。

| 关键文件 | 字节 | SHA-256 |
|---|---:|---|
| `datasets/literature/curated_benchmark_points_v014.jsonl` | 25,267 | `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5` |
| `datasets/literature/curated_benchmark_points_v015.jsonl` | 37,308 | `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c` |
| `datasets/literature/curated_benchmark_points_v016.jsonl`（S2） | 37,488 | `94422d193798bd9863f7af7d93479aa8f8ec89c0c31406a866bc400a59160cf5` |
| `datasets/literature/oa_benchmark_extracts_v015.jsonl` | 58,474 | `dda855c2be401b018662ce87f78d0f1cc7439be5877fa5948cc62431c3798ea8` |
| `datasets/literature/oa_benchmark_manifest_v015.json` | 115,720 | `ae10cf95d599fe37158dfe40c88e8f9d8ac2c46b4b19ee89871279bed563be86` |
| `datasets/external/planar3d_benchmarks_v015.json` | 366,082 | `1f44ebd08c3238b07c2142ce13da2088bf6b3d466ea225aa6fe2384d548705a7` |
| `docs/research/curated_benchmarks_v015.md` | 49,064 | `8083a639e7abc9cda8fe70176b41ce6518614428b9308edbcf9bb8646bbe1ea6` |
| `docs/research/oa_benchmarks_v015.md` | 50,668 | `91d168f4d1ee8c73ceb95d09834a243fbee8d281727d8aab43189a9311af4626` |
| `docs/research/github_planar3d_data_v015.md` | 48,858 | `d92744006132c8bb1047cf5a7fface2d5b8152a1c4dd00ef18c310eda7cc7690` |
| `docs/research/curated_benchmarks_v016.md`（审计中快照，非最终） | 54,111 | `56fcd8fd30da0017760dd35ae910de485040812b6475e61e44c9aa12fb86696c` |
| `artifacts/validation/datasets_validation_v013.json`（canonical，**未修改**，仍为 S1 状态） | 129,447 | `39c9c85f5007a16f696b8a18a715cf915f5a186eb4643d87799ea87b4ef9a2d6` |
| `D:\Temp\19863\opencode\datasets_audit_v016_preview.json`（S1 预览） | 129,447 | `a25298628f2faf3a4bb9ceda90ca408e5c96ea98b0af53fe7569bab97ddf1854` |
| `D:\Temp\19863\opencode\datasets_audit_v016_preview_after_v016.json`（S2 预览） | 130,764 | `b67fcfd35c0ed268442ade3a01dc53ed1fcfa8d1efdf12f7aa4f2357aedd39ba` |

**最终判定**：在“内部一致性、schema、哈希前缀/本地哈希、占位符、清理记录、许可字段、合规复制与文档计数”范围内 **PASS（VERIFIED，S2 含 curated v016）**；在“来源页/原文真伪与数值准确性、上游 raw 字节与求解器复现、v016 测试/渲染图”范围内 **UNVERIFIED**；未发现 **FAILED** 项。建议处理事项：F-01（OA 逐行 caution 字段，v016 抽取器）、F-09（v016 定稿后重生成 canonical 校验报告）、F-03/F-04 文档措辞、F-08 时间戳口径确认；其余为 Low/Info 级记录。
