# Zotero 本地 PDF 数值片段定向采集（v0.1.3）

- **日期 / 数据时间戳（UTC）**：2026-12-28，`2026-12-28T03:54:38Z`
- **采集脚本**：`scripts/mine_zotero_numeric_data.py`
- **数据输出**：`datasets/literature/zotero_numeric_extracts_v013.jsonl`（496 行，310,567 字节，SHA-256 `05820f43456b2a285888708c71d02b929062615ea7d132747f46e2c48555730b`）
- **清单文件**：`datasets/literature/zotero_numeric_manifest_v013.json`
- **测试**：`tests/test_zotero_numeric_mining.py`
- **状态**：`UNVERIFIED_SNIPPET_NOT_CURATED` —— 所有片段均为**未人工整理的原文片段**，只能作为后续校验的检索线索/候选数值，**不能直接作为已验证结论或自动测试 oracle**。

## 1. 目的与方法

本数据集从本机 Zotero 库的本地 PDF 附件中，定向收集“关键词 + 数字”的短片段，用于后续校验（如 Dowell/AC resistance、漏感、磁芯损耗、过孔几何、矩阵变压器案例等）的候选对照值。脚本采用如下流程：

1. **只读访问 Zotero 数据库**：用 `Path(db).resolve().as_uri() + "?mode=ro&immutable=1"` 打开本机默认位置的 `D:\文献\ZoteroData\zotero.sqlite`（若存在；不存在时可通过配置指定），并额外执行 `PRAGMA query_only = ON`。仅执行 `SELECT` 读取 `items`、`itemAttachments`、`itemData`、`fields`、`itemDataValues`、`deletedItems`。数据库路径可通过 `--zotero-dir` / `--db` / `--storage-dir` 或环境变量 `PLANARMAG_ZOTERO_DIR` / `PLANARMAG_ZOTERO_DB` / `PLANARMAG_ZOTERO_STORAGE` 配置（优先级：显式参数 > 环境变量 > 默认值）。**写入数据清单的本机路径使用占位符**：`source.zotero_db = "<ZOTERO_DATA>/zotero.sqlite"`、`source.zotero_storage_dir = "<ZOTERO_DATA>/storage"`（数据库/存储目录文件名不同则保留文件名），`missing_pdfs` 中 `storage:` 附件的 `resolved_path` 写为 `<ZOTERO_DATA>/storage/<attachment_key>/<filename>`，外部链接附件写为 `<EXTERNAL_PATH>/<filename>`；清单不包含任何本机盘符绝对路径。
2. **读取元数据与附件路径**：取父条目的 `title`、`DOI`、`date`（解析 `19xx/20xx` 年份）与附件 `storage:<file>` 实际路径；回收站（`deletedItems`）中的附件跳过；非 PDF 附件跳过；文件缺失或 0 字节的附件进入 `missing_pdfs`。
3. **PyMuPDF 文本层定向搜索**（本机版本 `1.27.2.3`）：逐页 `page.get_text("text")`，按行归一化空白并剔除控制/格式/私用区字形（不改变可见文字）。关键词不区分大小写，19 个规范化关键词标签：
   - 英文：`Dowell`, `planar transformer`, `winding loss`, `AC resistance`, `via`, `Steinmetz`, `core loss`, `leakage inductance`, `matrix transformer`, `proximity effect`, `skin effect`, `current sharing`, `eddy current`, `interleaved winding`（`interleav*` 需在 48 字符内出现 winding/layer/coil/PCB/primary/secondary 上下文，避免把 interleaved converter 当成绕组交错）；
   - 中文：`平面变压器`, `绕组损耗`, `漏感`, `磁芯损耗`（含“铁损”）, `过孔`。
   - `via` 用词边界 `\bvias?\b`，不会匹配 previous/trivial/deviate 等。
4. **数字过滤与相邻行合并**：只保留含至少一个 ASCII 数字的候选行；若关键词与数字分别落在相邻两行（中间无空行）且任一行单独都不满足“关键词+数字”，则合并该两行作为一个候选（如 `Table II AC resistance` + `55.6 mOhm at 1 MHz`）。无数字的行一律过滤。
5. **排序、去重、截断**：启发式评分优先“数字+工程单位”（%, Ω/mΩ/Ohm, W/mW/kW, mm/µm, MHz/kHz, µH/nH, A, V, °C 等）、含 `=` 或 `Table`；参考文献条目（`[n]` 开头、IEEE Trans./Proc./vol./pp./et al./[CrossRef] 等）扣分；`via` 有直径/孔铜/间距/thermal/current 等上下文加分。全 PDF 内先按精确相同与包含关系去重；每篇先按“每关键词最多 1 条”再“最多 2 条”最后按分数补齐，**每篇最多 5 条**。片段超过 300 字符时围绕关键词截窗并加 `…`；截窗后若不再含数字则丢弃。本次 496 条最长 273 字符、最短 8 字符，无截断（0 条含 `…`）。
6. **输出**：每条 JSONL 记录含
   `source_type="ZOTERO_PDF_SNIPPET"`, `zotero_key`（父条目 key）, `title`, `doi`, `year`, `page`（1-based PDF 页码）, `keyword`, `snippet`（≤300 字符）, `pdf_sha256`（PDF 文件 SHA-256 **前 16 位十六进制**）, `retrieved_at`, `interpretation_status="UNVERIFIED_SNIPPET_NOT_CURATED"`，另附 `attachment_key` 与 `pdf_filename` 便于定位。JSONL 为 UTF-8、每行一个排序键 JSON（`ensure_ascii=True`），按 `(zotero_key, attachment_key, page)` 稳定排序。
7. **限制守卫**：`--max-snippets-per-pdf` 只允许 1..5（默认 5）；`--snippet-max-chars` 只允许 40..300（默认 300）；`--max-pdfs` 默认全部；脚本在写盘前检查 JSONL 大小必须 < 1,000,000 字节，否则报错不写。

## 2. 只读合规

- **不写 Zotero**：SQLite 以 `mode=ro&immutable=1` + `PRAGMA query_only=ON` 打开；测试用合成库验证只读连接拒绝 `CREATE TABLE`，且扫描前后库文件 SHA-256、mtime 不变、不产生 `-wal/-shm/-journal`。
- **清单路径可移植**：`source.zotero_db` / `source.zotero_storage_dir` 仅使用 `<ZOTERO_DATA>/...` 占位符（附 `source.path_placeholders` 说明），不写本机用户名/盘符/目录；`zotero_db_sha256`、计数、扫描明细等审计字段保留。测试检查 manifest 原始 JSON 不含盘符路径（`[A-Za-z]:\`）与 `ZoteroData` 字样。
- **不复制全文**：每条记录只保留 ≤300 字符的片段；PDF 仅以文件名、路径元数据和 16 位 SHA-256 前缀引用，未复制 PDF、未导出页全文（本次共扫描 2,199 页 / 5,512,727 字符的文本层，但落盘的只有 496 条短片段）。代码仓库中不写入 PDF 文件。
- **本轮数据库未被修改**：清单记录扫描时 `zotero_db_sha256 = c125e94c2335b164cfecf612ad9ef090f29219f200207c57b6320e3eecad65fd`，扫描后复核一致；回收站中 1 条附件（已删除条目下的 PDF）在正式采集中被跳过，未生成任何片段。
- **未联网、未调用外部服务、未修改 Zotero 设置/条目**。

## 3. 实际运行结果

命令：`python scripts/mine_zotero_numeric_data.py`（2026-12-28 运行成功，退出码 0）。

| 项目 | 数值 |
|---|---:|
| Zotero `itemAttachments` 行数 / 全部附件 | 115 |
| 回收站跳过 / 非 PDF 跳过 | 1 / 0 |
| 库内非回收站 PDF 附件 | 114 |
| 实际找到文件（located） | 114 |
| 缺失/空文件（`missing_pdfs`） | 0 |
| 尝试扫描（attempted） | 114 |
| 成功解析文本层（scanned） | 114 |
| 加密或损坏失败 / 部分页错误 | 0 / 0 |
| 有命中 PDF / 无命中 PDF | 106 / 8 |
| 扫描页数 / 文本层字符数 | 2,199 / 5,512,727 |
| **命中片段总数（snippets_total）** | **496** |
| **错误数（errors_total）** | **0** |
| 每篇片段数分布（0/1/2/3/4/5 条） | 8 / 4 / 3 / 3 / 3 / 93 |
| 含 DOI 记录 / 含年份记录 / 含标题记录 | 333 / 486 / 496 |
| JSONL 大小 / 限额 | 310,567 字节 / 1,000,000 字节 |
| 唯一片段来源附件 / 唯一父条目 | 106 / 96 |

各关键词命中片段数（`by_keyword`）：

| 关键词 | 片段数 | 关键词 | 片段数 | 关键词 | 片段数 |
|---|---:|---|---:|---|---:|
| via | 107 | core loss | 47 | planar transformer | 42 |
| leakage inductance | 36 | winding loss | 33 | matrix transformer | 29 |
| 漏感 | 28 | AC resistance | 24 | current sharing | 24 |
| eddy current | 20 | Dowell | 18 | 绕组损耗 | 16 |
| Steinmetz | 15 | proximity effect | 15 | interleaved winding | 13 |
| skin effect | 9 | 过孔 | 8 | 平面变压器 | 6 |
| 磁芯损耗 | 6 | | | | |

**文本来源页回查（仅证明片段确实来自所记录页码，不证明其语义/数值正确）**：本轮用脚本同一空白归一化函数对全部 496 条片段在对应 PDF 的对应页重新抽取文本并做子串比对，同时核对 `pdf_sha256[:16]` 与文件实际 SHA-256 前缀，结果 496/496 一致、0 条不一致。该回查脚本为一次性本地核验，不落盘全文；`tests/test_zotero_numeric_mining.py` 对持久化产物做 8 篇抽样的同类回查。

## 4. 代表性真实片段（全部为未整理原文）

以下片段逐字取自 JSONL（空白归一化后的原文）；页码为 PDF 页序号。标题/DOI/年份来自 Zotero 条目元数据原样保留（个别英文论文在库中标题为中文译名）。

| 主题（keyword） | Zotero key / 标题 | DOI / 年份 | 文件（attachment_key） / 页 | 片段原文 |
|---|---|---|---|---|
| AC resistance | `6SQ9CVMQ` Optimal Design of a Matrix Planar Transformer in an LLC Resonant Converter for Data Center Applications | 10.1109/JESTPE.2022.3215623 / 2023 | `Li_2023_JESTPE_Optimal-Design-Matrix-Planar-Transformer.pdf` (`YIQDS8L9`) p.7 | `difference at 500 kHz is 0.005 mΩ, which only accounts to 0.12 % of the AC resistance for the winding layout using the winding` |
| AC resistance | `68XNU4EX` Analysis and Design of Fully Integrated Planar Magnetics for Primary–Parallel Isolated Boost Converter | 10.1109/tie.2012.2186777 / 2013 | `C67SBK6R-zh-RetainPDF.pdf` (`NIIDXI3C`) p.10 | `AC Resistance (Ω) 55.6 mΩ` |
| AC resistance | `BWIBCCUG` High-Efficiency and High-Power-Density DC/DC Converters for Data Center Application | 库中无 DOI / 2024 | `Wang_2024_DTU_PhD_High-Efficiency-DC-DC-Converters-Data-Center.pdf` (`FTTK36PD`) p.166 | `configuration, the AC resistance at different input voltages is almost the same, which is 25 mΩ and 26.4 mΩ at 40 V and 48` |
| leakage inductance | `2YBTUQ8B` Planar Transformer Design – Options, Design Rules and Tools | 库中无 DOI / 2022 | `Chakkirala_2022_APEC_Planar-Transformer-Design-Rules.pdf` (`NVFHRLFR`) p.11 | `Leakage inductance 12.15 μH` |
| Dowell | `9XATYKQF` 分布气隙变压器的利兹线绕组损耗计算方法研究 | 10.13234/j.issn.2095-2805.2026.1.10 / 2026 | `HF08.pdf` (`TH8RPQJV`) p.10 | `对比，Dowell 模型与Bessel 函数法的绕组ESR 计 算结果最大相对误差分别为6%、30%，得出Bessel` |
| core loss | `TLFQ9RWZ` Designing Planar Magnetics (Topic 4) | 库中无 DOI / 2006 | `Dixon_TI_Topic4_Designing-Planar-Magnetics.pdf` (`2897VZG3`) p.19 | `for 3F35 at 40mT, core loss is 45mW/cm3, result-` |
| core loss | `AI6RJRY4` MagNet Challenge for Data-Driven Power Magnetics Modeling | 10.1109/ojpel.2024.3469916 / 2025 | `2025_Chen_challenge_3469916.pdf` (`4T8EVBZM`) p.6 | `core loss is 113.64 kW/m3 under zero dc bias. Over 2,000,000 data points` |
| via | `D3PFZ8C3` Thermal Modeling and Design Optimization of PCB Vias and Pads | 10.1109/TPEL.2019.2915029 / 2020 | `Shen_2020_TPEL_Thermal-Modeling-PCB-Vias-Pads.pdf` (`X9FS8BFE`) p.6 | `optimal via diameter is about 0.25 mm; if = 0.8 mm is` |
| via | `7MENCLHT` Vias Are Cooler Than We Think | 库中无 DOI / 2019 | `Brooks_Adam_2019_SIJ_Vias-Are-Cooler-Than-We-Think.pdf` (`9WUZLAZM`) p.2 | `either side of a board connected by a 0.26 mm (10 mil) diameter, 0.03 mm (approx. 1.0 Oz.) plated via. The via has about the same conducting cross-sectional area as the trace. The board is a few` |
| 过孔 | `A4HMX9MM` 高变比大电流输出LLC分数匝变压器优化设计 | 10.13334/j.0258-8013.pcsee.250539 / 2026 | `2026_周伟_中国电机工程学报_高变比大电流输出LLC分数匝变压器优化设计.pdf` (`EW4UJT3Q`) p.4 | `更快，但在300kHz 频率时，SPPS 排布的交流电阻 系数相比PSSP 的差异并不大。过孔会导致较大的` |
| interleaved winding | `9ZINJLFI` 5.5 kW three-phase interleaved LLC converter with 650 V CoolSiC TOLT (EVAL_5K5W_3PH_LLC_SIC2) | 库中无 DOI / 2025 | `Infineon_AN191821_5k5kW-3ph-LLC-EVAL-5K5W.pdf` (`M3SI59ED`) p.17 | `405 strands x 0.05 mm diameter is used for the windings. The primary windings have been interleaved with the secondary windings for minimum leakage inductance` |

说明：表中部分片段是“半句话”（行边界截断或前文/后文缺失），例如 `...is 25 mΩ and 26.4 mΩ at 40 V and 48`、`...过孔会导致较大的`、`if = 0.8 mm is`。这正体现了片段采集的定位性质：**必须打开对应 PDF 页/表核对完整条件后才能使用**。

## 5. 哪些数据可用于哪些验证（均需人工复核）

| 用途 | 候选片段/来源（示例） | 复核门槛与限制 |
|---|---|---|
| AC resistance / Dowell 模型误差对照 | Li 2023 p.7（500 kHz 下 0.005 mΩ、占 0.12%）；`68XNU4EX` p.10 表格 `55.6 mΩ`；HF08 p.10（Dowell vs Bessel 最大相对误差 6%/30%）；Wang 2024 博士论文 p.166（40 V/48 V 输入下 25/26.4 mΩ）；Xie 2026 p.18（Table 3 的 1 MHz 对比） | 需核对：是仿真-实测差异还是两种模型差异、AC resistance 定义（副边短路/反射阻抗/单层或整绕组）、频率、层数/铜厚/叠层、并联连接方式。HF08 研究对象为**利兹线**分布气隙变压器，不能直接当作 PCB 平面绕组验证点。 |
| 漏感 | Chakkirala 2022 p.11 `12.15 μH`；Mensouri 2025 p.2 `15 µH`；Li 2026 ZPEC p.7 `100 µH`；MI21 p.4 `4.646 µH / 40...` | 需核对：变压器匝比/拓扑、漏感测量方法（副边短路、频率、仪器）、是否含外部谐振电感；行业演示（Chakkirala）不能当厂商确认的通用设计规则。 |
| 磁芯损耗 / Steinmetz | Dixon p.19（3F35、40 mT、45 mW/cm³）；Chen 2025 p.6（零直流偏置 113.64 kW/m³、200 万+数据点，MagNet Challenge）；Shimamoto 2026 p.7 指向 Table 2 的 Steinmetz 参数来源 | 需核对：频率、波形/占空比、温度、直流偏置、材料牌号与体积；`45mW/cm3` 行未含频率，不能直接拟合参数。Shimamoto 片段本身只有“Table 2”字样，需人工翻到同页表 2 读取系数。不能把文献片段当作 `core_loss.py` 的材料参数库。 |
| 过孔几何/热设计 | Shen 2020 p.6（热最优孔径约 0.25 mm）；Brooks 2019 p.2（0.26 mm 直径、0.03 mm 镀铜）；TI PowerPAD p.3（0.3 mm、间距 1 mm）；ROHM 2022 p.8/p.16（0.3 mm 热过孔） | 过孔热优化结果不等于电气 AC 电阻/均流最优；需核对孔径、孔铜、板厚、填充与散热边界。Brooks/TI/ROHM 为应用指南或行业文章，只能作几何合理性对照，不能作为平面变压器端接验证。 |
| 平面变压器系统/案例条件 | Li 2023（500 kHz、矩阵平面变压器 LLC）；Infineon AN p.17（405 strands × 0.05 mm 线径，原边-副边交错）；周伟 2026 p.4（300 kHz、SPPS/PSSP 对比、过孔影响） | 用于梳理案例边界条件/研究空白；具体数值须查正文/表格，不能从片段直接生成设计规则或验收阈值。 |

**复核流程建议**：对每条拟使用片段，记录 `zotero_key`/`attachment_key`/页码 → 打开对应 PDF 检查所在段落或表格上下文 → 补齐单位、测试条件、实验/仿真属性 → 在后续 curated 数据集或测试向量中单列“来源片段 + 复核人 + 采用/弃用理由”。未完成上述步骤前，`interpretation_status` 必须保持 `UNVERIFIED_SNIPPET_NOT_CURATED`。

## 6. 未解决、失败与限制

- **错误 / 缺失**：本次实际扫描 `errors = []`、`missing_pdfs = []`；无加密、损坏或空文本 PDF。但脚本已实现并测试了加密（`ENCRYPTED_PDF`）、损坏/无法打开（`PDF_OPEN_ERROR`）、页面文本抽取异常（`PARTIAL_PAGE_ERROR`）的记录路径。
- **被有意跳过的 1 条附件**：位于 `deletedItems` 回收站条目下，未纳入扫描也不出现在缺失列表；清单 `counts.attachments_trashed_skipped = 1` 披露该差异（附件表总行数 115 → 有效 PDF 附件 114）。这是 `catalog_summary.json` 中更早的统计口径之外的新事实，不应被误读为“丢失 1 篇 PDF”。
- **8 篇未命中 PDF**（`scanned_pdfs` 中 `snippets=0`，均成功解析文本层）：`HF02.pdf`、`HF02_zh_RetainPDF.pdf`（同步整流 Class E，同一论文双语版本）、`HF04.pdf`、`HF04_zh_RetainPDF.pdf`（GaN SEPIC PFC，同一论文双语版本）、`2026_Li_APEC_Multi-Port Operation of Modular Bridge Rectifier Sol.pdf`、`2025_TI_SLVT224_PMP23630_30kW_HVDC.pdf`、`Innoscience_2026_DB055_INNDDD12KA1_12kW-HVDC-Demo-Manual.pdf`、`Jouppi_2010_IPC-2152-Current-Carrying-Capacity.pdf`。它们未包含当前关键词与数字同行的候选（或主题不在关键词表内），属于保守词表的已知漏检边界，未为凑数而放宽。
- **关键词词表边界**：仅覆盖上述 19 个标签；未覆盖如“transformer winding capacitance”“common-mode”“PCB copper thickness”“fringing field”等领域词；中文仅有 5 个标签。英文/中文双语版本可能对同一论文各产出一批片段（跨 PDF 不去重，仅单 PDF 内去重）。
- **片段噪声**：`via` 有 107 条，其中仍可能包含介词 via（如“via electromagnetic coupling”）或与平面变压器无关的 PCB 热设计指南；`Dowell` 仅 18 条且个别 PDF 中只能命中参考文献行；中文 PDF 中全角字符、私有区数学字形（已在归一化时剔除私用区字符）和公式提取为 `$...$` 形式可能损失语义；多栏/跨行表格只能合并相邻两行，不重建表格列结构；无 OCR，纯图片页不会被识别。
- **元数据原样**：163/496 条记录 `doi=null`（演示文稿、学位论文、应用笔记、专利、白皮书等库中本就无 DOI），10 条 `year=null`；部分条目标题在 Zotero 中为中文译名或截断名，均未擅自改写。
- **未做**：未对片段做单位换算、数值解析、表格结构化、图线数字化或人工逐条审核；未验证任何片段对应结论的正确性；未将其提升为 `K-*` 工程知识或设计规则；硬件仍为 `NOT_RELEASED`。

## 7. 复现与测试

```powershell
# 重新采集（默认只读 D:\文献\ZoteroData，输出覆盖本周数据集）
python scripts/mine_zotero_numeric_data.py

# 仅扫描指定库 / 输出到其他位置 / 限制规模
python scripts/mine_zotero_numeric_data.py --db "D:\文献\ZoteroData\zotero.sqlite" --out-jsonl D:\Temp\out.jsonl --out-manifest D:\Temp\out.json --max-pdfs 60

# 本模块测试（合成 SQLite/PDF + 真实库存在性跳过 + 持久化产物校验）
python -m unittest tests.test_zotero_numeric_mining -v
```

脚本行为测试覆盖：纯函数（空白/字形归一化、关键词词界、无数字过滤、相邻行合并、≤300 字符截断且保留数字、精确/包含去重、每篇 5 条上限与关键词多样性、评分、只读 URI、路径优先级、限制校验）；合成 Zotero 库端到端（只读连接拒绝写、库文件哈希/mtime 不变、元数据/年份/DOI 空值、独立附件、回收站/非 PDF 跳过、加密/损坏/缺失附件记录、JSONL schema、清单计数与输出哈希一致、`--max-pdfs` 限制、关键词子集）；真实库检查（仅在默认库存在时运行，只读元数据 + 字节不变）；持久化产物检查（schema、计数自洽、大小 <1 MB、单篇去重、8 篇真实 PDF 页面回查 + SHA 前 16 位比对）。
