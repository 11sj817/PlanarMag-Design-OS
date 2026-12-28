# datasets/external — 公开数值参考数据（v013）

> 本目录只收录许可证清晰（MIT / Apache-2.0 / BSD-2-Clause）、固定 commit、可追溯的小型公开数据。
> 全部文件由 `scripts/harvest_github_numeric_data.py` 下载/解析/生成；不含 GPL、LGPL 或无许可证仓库的代码或数据。
> 生成时间（UTC）：`2026-12-28T03:56:40Z`；清单：`manifest_v013.json`；离线测试：`python -m unittest tests.test_external_datasets -v`；数据集校验：`python scripts/validate_datasets.py --root datasets/external --output <report.json>`（预期 exit 0，无 FAIL；WARN 说明见 §6）。
> 本版本（v013 修订）按 `datasets/SCHEMA.md` 为 4 个 MAS 样例加了 provenance 包装（上游对象原样保存在 `records[0]`），并为 `manifest_v013.json` 增加顶层来源/用途字段；详见 §3、§4。

## 1. 来源与许可证

| 仓库 | 固定 commit | 许可证 | 本目录保留的文件 | 用途 |
|---|---|---|---|---|
| [OpenMagnetics/MKF](https://github.com/OpenMagnetics/MKF) | `77c5c1149ac61f7981189b4bdfab683e1567d0b4` | MIT（© 2023-2026 OpenMagnetics，`licenses/MKF-LICENSE.md`） | `mkf_winding_loss_reference_v013.json`、`mkf_sources/TestWindingLosses.h`、`licenses/MKF-LICENSE.md` | 平面/箔片绕组 2D OMFEM `R_ac/R_dc` 测试钉值 + 箔片夹具配置源码 |
| [Power-Supply-Manufacturers-Association/MAS](https://github.com/Power-Supply-Manufacturers-Association/MAS) | `943e049fd51f17c55aaf1052dff1176b2cd43d5f`（VERSION 3.2.0） | Apache-2.0（`licenses/MAS-LICENSE.md`） | `mas_examples/*.json`（4 个 provenance 包装，每个 < 4 KB）、`licenses/MAS-LICENSE.md` | 箔片/矩形导线与铜材料样例、planar 导线 schema（字段语义与材料常数对照） |

## 2. MKF 平面/箔片 `R_ac/R_dc` 参考表（`mkf_winding_loss_reference_v013.json`）

数据从 `tests/TestWindingLosses.cpp`（commit `77c5c1149ac61f7981189b4bdfab683e1567d0b4`，MIT）**按行解析**得到：共 **11 组 / 86 个点**，每个点都带 `geometry`、`conditions`、`wire_type`、`frequency_hz`、`r_ac_over_r_dc`、`source_file`、`source_line`、`source_commit`、`license`、`source_kind`、`comment_lines`。数值全部来自源码中的测试钉值/字面量/注释，没有手抄或推算。

| case_id | wire | 测试用例（TEST_CASE） | 点数 | 频率 (Hz) | 温度 / 容差 | 源码行（表/钉值） |
|---|---|---|---|---|---|---|
| `mkf_planar_one_turn_fringing` | planar | `Test_Winding_Losses_One_Turn_Planar_Sinusoidal_Fringing` | 20 | 10,000 – 1,500,000 | 22 °C / 30 % | L1298–1301 |
| `mkf_planar_sixteen_turns_no_fringing` | planar | `Test_Winding_Losses_Sixteen_Turns_Planar_Sinusoidal_No_Fringing` | 4 | 20,000 – 2,000,000 | 22 °C / 35 % | L1393 |
| `mkf_planar_sixteen_turns_fringing_close` | planar | `Test_Winding_Losses_Sixteen_Turns_Planar_Sinusoidal_Fringing_Close` | 4 | 20,000 – 2,000,000 | 100 °C / 30 % | L1412 |
| `mkf_planar_sixteen_turns_fringing_far` | planar | `Test_Winding_Losses_Sixteen_Turns_Planar_Sinusoidal_Fringing_Far` | 4 | 20,000 – 2,000,000 | 100 °C / 30 % | L1431 |
| `mkf_planar_wang_stacked_16_traces_100khz` | planar | `Test_Winding_Losses_Wang_Stacked_Planar_Parallel_Stack_Vs_OMFEM` | 1 | 100,000 | 25 °C / 见注释/CHECK | L3858 |
| `mkf_foil_one_turn_gapped_fringing` | foil | `Test_Winding_Losses_One_Turn_Foil_Sinusoidal` | 4 | 50,000 – 500,000 | 20 °C / 30 % | L703 |
| `mkf_foil_ih_transformer_40khz` | foil | `Test_Winding_Losses_Foil_IH_Transformer_Vs_OMFEM` | 5 | 40,000 | 25 °C / 30 % | L784–828 |
| `mkf_foil_e42_stack_vs_omfem` | foil | `Test_Winding_Losses_Foil_Width_Cells_E42_Foil_Stacks_Vs_OMFEM` | 12 | 50,000 – 500,000 | 20 °C / 25 % | L4852–4853 |
| `mkf_foil_e42_second_foil_vs_omfem` | foil | `Test_Winding_Losses_Foil_Width_Cells_E42_Second_Foil_Vs_OMFEM` | 6 | 50,000 – 500,000 | 20 °C / 25 % | L4873–4874 |
| `mkf_foil_e42_ungapped_every_foil_vs_omfem` | foil | `Test_Winding_Losses_Foil_Width_Cells_E42_Ungapped_Every_Foil_Vs_OMFEM` | 24 | 50,000 – 500,000 | 20 °C / 30 % | L4893–4895 |
| `mkf_foil_e42_stack_200khz_ref2_comment` | foil | `Test_Winding_Losses_Martinez_E42_Foil_Stack_Screens_The_Gap_Field` | 2 | 200,000 | 20 °C / 见注释/CHECK | L4802 |

### 必读注意事项

- **不是 PM-DOS 的求解结果。** 这些是 MKF 测试源码写明的 2D OMFEM 参考（或由 OMFEM 派生的测试字面量），本平台未运行 OMFEM/MKF，也未独立复现；它们是外部参考，**不是 PM-DOS L2 FEMM 数据集**，未经评审不得混入训练集。
- **单匝平面用例的长度口径（ABT #2384）。** `mkf_planar_one_turn_fringing` 的钉值是 OMFEM a9e87fc 场 dump 按每单元自身长度 `(L + 2πu)/L` 重新记账后的值；同一注释给出的等长度 OMFEM `R_ac/R_dc` 为 `4.113 … 12.442 … 34.958`（旧 efa5113 钉值 `4.140 … 12.567 … 33.778`）。与单长度模型比较前必须对齐口径。
- **钉值是测试通过带，不是高精度标定。** 容差 25 %（E42 箔片叠层/第二箔两组）、30 %（多数，含 E42 全箔片逐箔表与 1 匝/16 匝用例）、35 %（16 匝无边缘场 4 点表）；`Test_Winding_Losses_Wang_Stacked_Planar_Parallel_Stack_Vs_OMFEM` 为 `[0.8, 1.25] × OMFEM`；`mkf_foil_e42_stack_200khz_ref2_comment` 两条为仅注释引用（测试只断言比值 ≥ 50）。
- **OMFEM 不能直接扫 FOIL。** 相关测试注释说明箔片以“同截面矩形导体”导出到 OMFEM。
- **夹具 `outputs` 不是真值。** `tests/testData/*.json` 的 `outputs` 是 MKF 自身快照（源码注释：`snapshot — tracks the model, not ground truth`）。脚本只把 5 个夹具下载到临时目录、解析几何/工况字段后删除，未保留夹具文件，也未使用其 `outputs`。
- **`TestWindingLosses.cpp` 未保留副本。** 文件 445,329 B，超过 300 KB 上限；以 URL + commit + SHA-256 固定（`7292201f2950e07596b04201ae297a96a94267a7562a7f1b1d2a62bbc67c0ef9`）。`tests/TestWindingLosses.h`（76,903 B，SHA-256 `2c07b6096c5780fe394a98167428fa47f7456625cb966de45517fcae070be5e2`）保留为 `mkf_sources/TestWindingLosses.h`，因为 `createOneTurnFoilSinusoidalConfig()` 的几何/温度定义在其中。
- **注释口径的历史差异。** 同一 E42 箔片夹具在 200 kHz 有两次 OMFEM 记录：较早的 `ref2`（`mkf_foil_e42_stack_200khz_ref2_comment`，仅注释，gap-side 1970.5 / outermost 1.28）与较新的 efa5113 表（`mkf_foil_e42_stack_vs_omfem`，innermost 1371.298）；两组都保留并标注，不得静默混用。
- **材料常数需显式对齐。** MAS 铜样例为 `1.678e-8 Ω·m @ 20 °C`、`α = 0.004041 /K`；PM-DOS 内置为 `1.724e-8`、`3.93e-3 /K`。

## 3. MAS 示例（`mas_examples/`，Apache-2.0，commit `943e049fd51f17c55aaf1052dff1176b2cd43d5f`）

| 原仓库路径 | 本地文件（provenance 包装） | 包装大小 (B) | 上游原始字节 (B) | 用途 |
|---|---|---|---|---|
| `samples/magnetic/wire/foil/foil_0.02_0.0001.json` | `mas_examples/foil_0.02_0.0001.json` | 2263 | 451 | MAS foil wire sample: type=foil, conductingHeight nominal 0.02 m (foil width), conductingWidth nominal 0.0001 m (foil thickness), tolerances, bare coating. |
| `schemas/magnetic/wire/planar.json` | `mas_examples/planar_wire_schema.json` | 3354 | 1574 | MAS JSON Schema for wire type 'planar' (no planar wire sample JSON exists in MAS at the pinned commit): conductingWidth/conductingHeight/outerWidth/outerHeight, required conductingHeight. |
| `samples/magnetic/wire/material/copper.json` | `mas_examples/copper_wire_material.json` | 2542 | 780 | MAS copper wire material sample: resistivity 1.678e-8 ohm*m at 20 C, temperature coefficient 0.004041 /K, relative permeability 0.999994, thermal conductivity table. |
| `samples/magnetic/wire/rectangular/rectangular_0.0014_0.004.json` | `mas_examples/rectangular_0.0014_0.004.json` | 2481 | 619 | MAS rectangular wire sample (1.4 mm x 4 mm nominal, enamelled grade 1); MAS docs allow 'rectangular' for flat/PCB-trace conductors, so it complements foil/planar. |

- **provenance 包装（`pmdos-external-provenance-wrapper-v013`）**：为满足 `datasets/SCHEMA.md` 的 provenance 契约（每条 JSON 记录需有来源、时间戳、许可/用途），同时不改动上游数据语义，4 个 MAS 文件均写成 JSON 包装对象：`records` 数组恰有 1 个元素，即上游 JSON 对象**原样**（字段/数值/嵌套结构不变）；顶层其余字段是 PM-DOS 添加的 `schema_version`、`wrapper_note`、`source_repo`、`source_url`（固定 commit 的 raw URL）、`upstream_url`（GitHub blob 链接）、`source_path`、`commit`、`license`、`license_file`、`usage`、`source_type`、`retrieved_at`、`upstream_bytes`、`upstream_sha256`（上游原始下载字节的 SHA-256，可重下载核对）、`upstream_canonical_sha256`（对 `records[0]` 规范化序列化后的 SHA-256，可离线复算证明载荷未被改动）、`status`。校验器将其识别为 wrapper 对象，`records[0]` 继承顶层 provenance；删除包装顶层字段即可还原上游文档。
- **未收录 `examples/09_planar_xfmr_er2510_3c94.json`**：499,422 B，超过单文件 200 KB 上限；它是 MAS 中唯一带 `planar` 实际绕组的完整示例，需要时请按 commit 自行获取。
- **MAS 在该 commit 没有 `planar` 导线的 JSON 样例**（只有 schema），因此收录 `schemas/magnetic/wire/planar.json` 作为 `planar_wire_schema.json`；`foil` 导线的实际样例为 `foil_0.02_0.0001.json`。
- **含 `outputs` 的 MAS 示例只是快照**：本次收录的 4 个文件（`records[0]` 内）均为输入侧样例/schema/材料，不含 `outputs`，不作为独立真值。
- **箔片字段方向**：MAS `foil` 样例中 `conductingHeight = 0.02 m` 是箔宽、`conductingWidth = 0.0001 m` 是箔厚（与 `docs/magnetic/wire.md` 的文字描述不一致，按样例与 MKF 消费代码读取）。
- **`rectangular_0.0014_0.004.json`**：MAS 文档允许 `rectangular` 表示平面磁性件的 PCB 走线；`copper_wire_material.json` 给出铜电阻率/温度系数/导热表，用作对照。

## 4. 文件清单（`manifest_v013.json` 中除本 README 外的全部条目）

| 文件 | 角色 | 大小 (B) | 许可证 | 源 commit | SHA-256（前 16 位） |
|---|---|---|---|---|---|
| `licenses/MAS-LICENSE.md` | license_text | 10688 | Apache-2.0 | `943e049fd51f17c55aaf1052dff1176b2cd43d5f` | `de6ac902edb2dab8` |
| `licenses/MKF-LICENSE.md` | license_text | 1075 | MIT | `77c5c1149ac61f7981189b4bdfab683e1567d0b4` | `84bd6c2f4c5271df` |
| `mas_examples/copper_wire_material.json` | mas_example | 2542 | Apache-2.0 | `943e049fd51f17c55aaf1052dff1176b2cd43d5f` | `66b83fbb7f25310d` |
| `mas_examples/foil_0.02_0.0001.json` | mas_example | 2263 | Apache-2.0 | `943e049fd51f17c55aaf1052dff1176b2cd43d5f` | `086ff9e4ee9c4cfa` |
| `mas_examples/planar_wire_schema.json` | mas_example | 3354 | Apache-2.0 | `943e049fd51f17c55aaf1052dff1176b2cd43d5f` | `7da3965d0696ef16` |
| `mas_examples/rectangular_0.0014_0.004.json` | mas_example | 2481 | Apache-2.0 | `943e049fd51f17c55aaf1052dff1176b2cd43d5f` | `6e27956cb9247399` |
| `mkf_sources/TestWindingLosses.h` | verbatim_source_copy | 76903 | MIT | `77c5c1149ac61f7981189b4bdfab683e1567d0b4` | `2c07b6096c5780fe` |
| `mkf_winding_loss_reference_v013.json` | structured_data | 229498 | MIT | `77c5c1149ac61f7981189b4bdfab683e1567d0b4` | `01159b5b026c29a6` |

上表 8 个文件合计 328804 字节；加上本 `README.md` 与 `manifest_v013.json` 后总计仍 < 2 MB（精确值见 `manifest_v013.json` 的 `file_count` / `total_bytes`；本 README 自身也在其中登记 SHA-256 与大小）。

- **`manifest_v013.json` 顶层 provenance**：带 `internal: true`、`source_type: "internal"`、`source_url: https://github.com/11sj817/PlanarMag-Design-OS`、`generated_at`/`retrieved_at`、`usage`、`license`、`status: "UNVERIFIED"`，以满足 `datasets/SCHEMA.md` 对内部生成清单的来源/时间戳/用途要求（它不是外部测量记录，也不用于规避外部来源要求）；`files[]` 中每个第三方文件仍逐项记录 `source_url`/`commit`/`license`/`sha256`/`size`/`retrieved_at`/`provenance`，MAS 条目另含 `packaging`/`upstream_url`/`upstream_sha256`/`upstream_bytes`/`upstream_canonical_sha256`/`wrapper_records_path`。
- **`mkf_winding_loss_reference_v013.json` 顶层 provenance**：带 `source_url`（固定 commit 的 `TestWindingLosses.cpp` raw URL）、`generated_at`/`retrieved_at`、`source_type`、`usage`、`license`、`status: "UNVERIFIED"`；校验器把它当作以 `cases[]` 为记录数组的 wrapper。

## 5. 未收录与未获取

- **FBW-open（MIT，commit `252c7c85dabcaf6904393ac2c2ddeb6680109f31`）**：可选来源，本次未下载。该仓库公开数据是矩阵变压器的 Ansys SolidLoss / LCR 扫频（对象不是平面箔片 coupon），本轮已由 MKF 参考表 + MAS 样例满足需求，且未实际下载，故不收录。
- **GPL / LGPL / 无许可证仓库（只记录，不复制）**：`power-design-toolkit`（GPL-3.0）、`HVplanar`（无许可证）、`femmpy`（GPL-3.0）、`py_magnetic_fem`（GPL-3.0）、`Planar_Inductor_Toolbox`（GPL-3.0）、`mutual_transformer`（LGPL-3.0）、`junyunPE/knowledge-aware-ANN-...`（无许可证）、`Sunidhi-Satika/Planar_Transformer`（无许可证）等；依据见 `docs/research/github_femm_loss_sources.md` 与 `docs/research/github_planar_sources.md`。
- **MKF 测试中未收录的数值**：圆线/利兹线/矩形线用例（含 E42 矩形线 gap-adjacent `F_R = 557.8936`）、仅有瓦数的 OMFEM 引脚（依赖匝长口径）、以及箔片 IH 变压器的利兹副边（1.051）。完整列表见 `mkf_winding_loss_reference_v013.json` 的 `not_collected`。
- **本目录不含任何求解器可执行文件或第三方代码依赖**；`TestWindingLosses.h` 仅作夹具定义出处留档，不被导入或编译。

## 6. 复现与离线校验

```powershell
python scripts/harvest_github_numeric_data.py
python -m unittest tests.test_external_datasets -v
python scripts/validate_datasets.py --root datasets/external --output <report.json>
```

脚本仅访问 `raw.githubusercontent.com` 的固定 commit URL，不读取/输出任何令牌；下载的夹具 JSON 写入系统临时目录并在解析后立即删除。若网络或解析失败，脚本抛错退出且不改写数据文件（`manifest_v013.json` 仅在全部解析成功后原子写入）。离线测试只读本目录，不访问网络。

**`scripts/validate_datasets.py` 预期结果**：`exit 0`、无 FAIL。仍需人工审阅的 WARN（按 `datasets/SCHEMA.md` §5 默认策略不构成失败）：

- `unsupported_file_type`：`mkf_sources/TestWindingLosses.h` —— 为核对 `createOneTurnFoilSinusoidalConfig()` 等夹具定义而保留的 MIT 头文件原文（非 JSON 数据记录，校验器跳过并在 `skipped.other_files` 列出）。
- `absolute_path`（`posix_user_path`）：`mkf_winding_loss_reference_v013.json` 的 `cases[*].provenance.source_comments` 逐字保留了 MKF 测试注释，其中含上游作者工作目录（`/home/...`）；这些是上游公开源码引文，不是本机路径，为保持可回查性未做删改（校验器默认只 WARN；如需硬门禁可显式传 `--posix-path-severity fail` 并另加豁免规则）。

## 7. 局限

- 仅覆盖 MKF 测试源码中 `PLANAR` 与 `FOIL` 线型的 `R_ac/R_dc` 参考；测试期望的 OMFEM 版本/空气盒/网格设置以源码注释为准（本环境没有 OMFEM 可执行文件或日志可复核）。
- 源码注释中的工作目录路径（如 `/home/alf/OpenMagnetics/.mkf-triage-runs/...`）属于 MKF 作者环境，本平台不可访问，仅作为出处线索保留在 `source_comments`。
- 数值有效性与适用范围受 MKF 测试源码约束；引用到 PM-DOS 报告时请使用 `source_url`/`commit`/`source_line` 逐点回查。

