# GitHub 定向调研：平面变压器 / 平面绕组 / 过孔 3D FEM 与实测数值数据（V0.1.5）

- **调研日期**：2026-12-28（UTC；GitHub 元数据、文件内容与 SHA-256 均为当日读取/计算快照）。
- **目标**：为 PM-DOS V0.1.5 寻找可纳入**外部验证**的平面变压器 / 平面绕组 / 过孔 **3D FEM 或实测数值数据**；只收集 MIT / Apache-2.0 / BSD（本轮实际命中并收录的只有 MIT 与 Apache-2.0）许可证清晰、固定 commit、可追溯的小型公开数值数据。
- **性质与边界**：只读 GitHub（REST API / 固定 commit raw URL / 只读辅助脚本），未克隆仓库、未运行任何第三方代码、未启动 FEMM / Maxwell / FastHenry / HFSS / Elmer 等求解器、未修改任何既有数据文件、未写 git commit/push。GPL、无许可证、非白名单许可证（如 CC-BY-4.0 数据）只记录不复用。
- **数据集落点**：
  - `datasets/external/planar3d/`（18 个文件，307,353 B：LICENSE/README/上游文档/原始 `.tab`/provenance 包装 JSON）
  - `datasets/external/planar3d_benchmarks_v015.json`（主清单，366,082 B，`cases[]` 114 条记录；与 `planar3d/` 合计 673,435 B < 1 MB）
  - 生成脚本 `scripts/harvest_planar3d_data_v015.py`；离线测试 `tests/test_external_planar3d_data.py`
- **证据口径**：所有收录数值均为 **`UNVERIFIED_EXTERNAL_REFERENCE`** / `status: "UNVERIFIED"`——第三方仿真输出、测量转述或求解器输入配置，**不是** PM-DOS 求解结果，未经本会话复现或评审，不得直接混入 L2/L3 训练集或作为放行依据。物理硬件保持 **`NOT_RELEASED`**。

---

## 0. 结论速览

1. **核对 25 个仓库**（另有若干只在搜索/代码检索中出现、未逐仓库细读的候选未计入）。实际下载并收录 **4 个许可证兼容仓库** 的 17 个上游小文件（另有 4 个上游文件仅下载到本机内存用于解析/定位、不落盘）：
   - `johnatmorlock/kicad-pcb-magnetics`（MIT）→ 16 条 FastHenry 3D PEEC 平面螺旋基准、35 条 MHz 平面磁件验证行、6 条公开发表平面变压器/螺旋参考；
   - `woutershans/FBW-open`（MIT）→ 2 个 ANSYS Maxwell SolidLoss 扫频原始 `.tab`（各 858 行）+ 48 条精确网格点；
   - `jonahsaunders/litzgen`（MIT）→ 160 mm 5 匝 4×4 股 PCB Litz 线圈的实测/HFSS/第三方模型 L、ESR、Q、频带 ESR + 1 条过孔桶阻模型值；
   - `ansys/ansys-pyetk`（Apache-2.0）→ 3 个平面变压器求解器输入配置（EP20/EI14/RM12）+ 1 条 EI 绕组体积单测断言值。
2. **主清单共 114 条 cases**：`kicad_pcb_magnetics_jlcpcb_8l_fasthenry` 16、`kicad_pcb_magnetics_p66_p70_mhz_validation` 35、`kicad_pcb_magnetics_published_benchmarks` 6、`fbw_open_ansys_fr_vs_freq_fbw` 24、`fbw_open_ansys_fr_vs_freq_int` 24、`litzgen_paper_coil_validation` 5、`ansys_pyetk_planar_configs` 4。
3. **许可证结论**：4 个收录仓库均为宽松许可（MIT×3 + Apache-2.0×1），保留 LICENSE 原文与 commit/文件级 SHA-256。`impedora/validation` 虽有极高质量的 **PCB 过孔 3D FEM（Palace）1–50 GHz S 参数 + Touchstone + comparison.csv**，但其**数据/文档是 CC-BY-4.0**、仅代码为 MIT，不在本任务严格白名单（MIT/Apache-2.0/BSD）内，**未复制**；`Sunidhi-Satika/Planar_Transformer`（无许可证，README 报 Maxwell 3D Lm=192.7 µH、漏感 4.55 µH、Q3D C=86 pF）、`upb-lea/FEM_Magnetics_Toolbox`（GPL-3.0，含平面变压器 FEM 示例与日志夹具）、`jcarno/PowerMagProject`（无许可证，MATLAB 书配套 `.mat`/`.xlsx` 与 GPL/LGPL 库）等均只读记录、零复制。
4. **未找到项（如实说明）**：在本轮白名单许可证（MIT/Apache-2.0/BSD）下，**没有找到可收录的 PCB 过孔 3D FEM / 实测过孔电阻或电流拥挤数值数据集**；`planar3d` **不含任何过孔电流拥挤直接验证数据**（仅 litzgen 的 0.83 mΩ/过孔为第三方模型值）。也未找到带完整网格/收敛记录且被独立复现的 Maxwell 3D 平面变压器求解结果；现有 Maxwell 3D 相关条目是 **求解器输入配置**（PyETK）或**维度/设置未在仓库说明的 ANSYS Maxwell 损耗扫频**（FBW-open）。
5. **校验与测试**：`python -B scripts/validate_datasets.py --output <preview>` 对整个 `datasets/` 返回 **VERIFIED（exit 0，25 文件，902 记录，0 FAIL，84 WARN）**；本轮新增文件只带来 2 条已说明的 `unsupported_file_type` WARN（FBW 原始 `.tab`，非 JSON），全部新增 JSON（8 个文件、121 条校验记录）**0 FAIL / 0 WARN**。`tests/test_external_planar3d_data.py` 29 项离线测试全部通过（另见 §7.2 关于既有 `tests/test_external_datasets.py` 的兼容性提示）。

---

## 1. 检索方法与关键词

工具：`D:\Temp\19863\opencode\gh_search2.py`（仓库搜索）、`gh_code.py`（代码搜索）、`gh_view.py`（只读 API/raw）、自写只读探测脚本（仓库元数据/树）与 `scripts/harvest_planar3d_data_v015.py`（固定 commit 下载 + SHA-256 校验）。令牌由本机 `git credential` 只读提供，未落盘、未打印。

实际检索词（仓库搜索，GitHub Search API，按 stars 排序取前 8，2026-12-28）：

- 任务指定主题：`planar transformer Maxwell 3D eddy current`、`planar winding AC resistance measurement`、`PCB via current crowding`、`planar transformer FEM validation`、`PyAEDT planar transformer`；
- 放宽后的有效短词：`planar transformer`、`planar transformer Maxwell`、`planar winding`、`planar transformer FEM`、`planar magnetics`、`planar inductor`、`planar transformer loss`、`planar transformer measurement`、`PCB via thermal`、`PCB transformer`、`eddy current winding loss`、`Maxwell 3D transformer`、`pyaedt`、`maxwell pyaedt`、`pyfemm planar`、`AC resistance PCB`、`winding loss measurement`、`planar transformer dataset`、`FEM winding loss`、`via current density`、`org:OpenMagnetics`、`planar transformer in:name`、`PCB coil`、`maxwell 3d planar`、`PCB winding loss`、`matrix transformer`、`PCB litz`、`planar coil AC resistance`、`planar transformer PCB`、`PCB via FEM`、`magnetics loss dataset`、`winding AC loss`、`thermal via`；
- `in:readme` 限定：`planar transformer in:readme`、`planar transformer Maxwell in:readme`、`planar transformer dataset in:readme`、`planar winding loss in:readme`、`PCB via current crowding in:readme`、`planar transformer FEM in:readme`、`planar transformer measurement in:readme`、`planar transformer ANSYS in:readme`、`eddy current winding in:readme`、`AC resistance planar in:readme`、`planar transformer experiment in:readme`、`planar magnetics in:readme`、`PCB via 3D in:readme` 等；
- 代码搜索：`planar transformer FEM validation`、`PCB via current crowding`、`via current crowding FEM`、`filename:csv planar transformer`、`filename:csv planar winding`、`filename:csv via current`、`filename:json planar transformer` 等。

**观察**：长查询式（任务原始关键词串）在 GitHub 仓库搜索常返回 0 结果；`in:readme` 排序靠前多为 awesome 列表，真正命中的代码/数据仓库主要来自短词、`filename:csv` 代码搜索和 `org:` 检索（`impedora/validation`、`UIMicro/schematic-lens-pcb`、`gerhardmalberg/pcb-thermal-lab`、`jonahsaunders/litzgen`、`ansys/ansys-pyetk` 等）。

---

## 2. 仓库核对总表（25 个）

许可证以仓库 `LICENSE` 实读为准，括号内为 API `license.spdx_id` 差异；commit 为默认分支 HEAD（2026-12-28 UTC 快照）。

| # | 仓库 | 许可证 | 默认分支 / HEAD commit | 最近 pushed（UTC） | 实读文件 | 数值数据 / 可复用判断 |
|---|---|---|---|---|---|---|
| 1 | [johnatmorlock/kicad-pcb-magnetics](https://github.com/johnatmorlock/kicad-pcb-magnetics) | MIT | `main` / `208a79489a2ba72296f2033d8a19f99e55ad7ccf` | 2026-12-25T13:08:33Z | LICENSE、两个 benchmark 的 README/results.json/results.csv、cases.json、`planar_engine/benchmarks/published.py` | **已收录（COLLECTED）**：16 条 JLCPCB 8 层 2 oz PCB 平面螺旋 FastHenry 3.0.1 vs 解析基准（含 `via_barrel_R_mohm`、R_dc/R_ac@100 kHz/1 MHz/5 MHz）；35 行 P55–P70 MHz 验证表；6 条发表参考（EPC9149/EPC9174、Ouyang 2012×3、2L 20 mm 螺旋）。作者自跑的 FastHenry/xfemm + 二手论文转述，未复现；README 与 results.json meta 的介质厚度有出入（见 §3.1）。 |
| 2 | [woutershans/FBW-open](https://github.com/woutershans/FBW-open) | MIT | `main` / `252c7c85dabcaf6904393ac2c2ddeb6680109f31` | 2026-09-16T13:15:50Z | LICENSE、README、`data/README.md`、`data/ansys_fr_vs_freq_{fbw,int}.tab`、`code/fig09_*.py`、`code/fig11_*.py`、`fbwmt/design.py`、`exp_all_v3.csv`、`exp_lrc_dut1_fbw.csv` | **部分收录（COLLECTED_PARTIAL）**：2 个 ANSYS Maxwell SolidLoss 扫频 `.tab`（各 858 行，0.2–10000 kHz × 1–6 oz）逐字保留并结构化 48 个精确网格点。**未收录** `exp_lrc_dut*.csv`：`fig11_litz_wire_fr.py` docstring 明确写为 Litz-wire AC resistance/leakage inductance measurements，不是 PCB 平面绕组，避免误标。`exp_thermal_llc.csv` 488 KB >200 KB 且为变换器级热瞬态。 |
| 3 | [jonahsaunders/litzgen](https://github.com/jonahsaunders/litzgen) | MIT | `main` / `12712b55060f1d835db7b7953a0fc86cc16aa7dc` | 2026-09-25T18:50:23Z | LICENSE、README、`docs/DESIGN.md`、`examples/paper_coil.json` | **已收录（COLLECTED）**：160 mm 5 匝 4×4 股 0.8 mm PCB Litz 线圈（4 层 70 µm Cu，944 个盲/埋孔）在 6.78 MHz 的实测 L=3.44 µH / ESR=425 mΩ / Q=344.5、HFSS L=3.33 µH / 383 mΩ / 369、LitzGen 预测 3.475 µH / 345 mΩ / 429；6.4→7.2 MHz 实测 ESR 347→552 mΩ(+59%) 与模型 335→356 mΩ(+6%)；及模型过孔阻 0.83 mΩ/孔。均为二手转述/第三方模型。 |
| 4 | [ansys/ansys-pyetk](https://github.com/ansys/ansys-pyetk) | Apache-2.0 | `main` / `d513c9630a547163a020e1fd29aa022741de2873` | 2026-12-27T21:06:25Z | LICENSE、tree（211 blob）、`tests/backend/json_files/{EP,EI,RM}_planar_rectangular.json`、`test_winding.py`、`test_whole_model.py` | **已收录（COLLECTED）**：3 个平面变压器 Maxwell 3D 输入配置（EP20/3F3 8 层、EI E14/3.5/5R 8 层、RM12/I 3C90 15 层；含层宽/厚/匝数/频率扫频/材料）及 EI 绕组体积单测断言 28.413999191615822。**仅输入/几何单测，无求解结果**。 |
| 5 | [impedora/validation](https://github.com/impedora/validation) | **数据/文档 CC-BY-4.0，代码 MIT**（API `CC-BY-4.0`；`LICENSE-MIT` 另存） | `main` / `30e23c5e58441ec6ac533a0107921cb37255cf0c` | 2026-11-28T15:32:56Z | README、tree（44 blob）、`fullwave/cases.json`、`impedora/comparison.csv` 头部、`impedora/*.s2p` 列表 | **未复制（EXCLUDED_LICENSE）**。极高质量的 **PCB 过孔/走线 3D FEM（Palace）与 S 参数**证据：20+ Touchstone 文件、1–50 GHz、粗/细/边网格、`comparison.csv` 62 KB、`fullwave/cases.json` 15 KB、独立 `reference/*_fem.py` 校核。但数据/文档为 CC-BY-4.0，不在 MIT/Apache/BSD 严格白名单内。**建议：若主会话批准 CC-BY-4.0，本仓库是最优先的过孔 3D FEM 外部验证来源**（保留 "Impedora validation data, impedora.com" 署名）。 |
| 6 | [Charlies993/PyECSim](https://github.com/Charlies993/PyECSim) | MIT | `main` / `4eb3e29c74bee65612042e90cef2ded459460d54` | 2025-09-18T03:57:31Z | README、tree（5 文件） | 仅 Maxwell 3D 涡流（平面螺旋/矩形线圈、Litz、TMR、平板缺陷）建模 Python 脚本，无数据文件；仅作脚本参考。 |
| 7 | [WurthElektronik/Ansyas](https://github.com/WurthElektronik/Ansyas) | MIT | `master` / `15242a639832dd9167c278a76b973047b2525996` | 2026-06-10T07:43:24Z | LICENSE、tree（52 文件）、`tests/mas_files/*.json` 列表 | 52 个文件；MAS 输入夹具（2.4–2.5 KB）与 examples（最大 3.4 MB），无求解数值；未运行。 |
| 8 | [kform-danish-office/Kicad-Planar-Magnetics-generator](https://github.com/kform-danish-office/Kicad-Planar-Magnetics-generator) | MIT | `main` / `0c5006c416f223328f9c4fefe7b430c93512e7a4` | 2026-06-18T20:31:11Z | README、`designs/topology_comparison.txt`、`designs/wirewound_to_planar.txt` | 仅工具自身解析估算（如 220 W/150 kHz 拓扑电流；线绕转平面 DCR ≈384.6/10.4 mΩ），非独立 FEM/实测参考；不收录。 |
| 9 | [thalesmaoa/magfem](https://github.com/thalesmaoa/magfem) | MIT（LICENSE 文件；API `NOASSERTION`） | `main` / `d4291cb9ac66d90608e723a4ebb4d07c39a86c0c` | 2026-09-27T15:48:39Z | LICENSE、tree（239 blob）、`web/src/data/femm-matlib.json` 标注 | 通用磁/热 FEM 应用，无平面变压器/过孔数据；唯一数据文件 `femm-matlib.json` 来自 FEMM 材料库（Aladdin 许可，非 MIT），不复制。 |
| 10 | [UIMicro/schematic-lens-pcb](https://github.com/UIMicro/schematic-lens-pcb) | Apache-2.0 | `main` / `ef8baf656232bdb59aef3ab7dfe8e0af992108dc` | 2026-07-26T19:40:26Z | LICENSE、README、tree（21 blob）、`examples/synthetic-two-layer-bus.json` | 2D DC 片状 FEM + 单个通孔耦合，用例明确声明为 synthetic（无真实板数据）；`web/example-result.json` 363 KB >200 KB；非 3D/AC/实测，不收录。 |
| 11 | [gerhardmalberg/pcb-thermal-lab](https://github.com/gerhardmalberg/pcb-thermal-lab) | Apache-2.0 | `main` / `df0f63b753a11d865cbe7128c5cdfece37c38258` | 2026-11-15T16:45:52Z | README、`docs/cases.md`、`docs/validation.md`、`examples/layered-via/case.json`、tree（78 blob） | Elmer FEM PCB 热仿真；layered-via 是 0.1 W 合成验证板，验证仅 CPU/CUDA 一致性（8.64e-7 °C）与瞬态后端一致性；**无实测过孔/平面温升参考**，不收录。 |
| 12 | [jonahsaunders/planar-studio](https://github.com/jonahsaunders/planar-studio) | MIT | `main` / `e3ac18772a52aea8a5be1343e3c0fca703572d37` | 2026-12-25T02:18:29Z | README、tree 过滤、`examples/validation/README.md`、`examples/measured-inductor/{impedance,reactance}.csv`、`measurement.template.json` | 验证记录里的已发表测量数值注记为 **CC-BY-4.0 改编**（Pacurar 2025、Kaziz 2023、Sensors 2022）；`measured-inductor` 示例仅 6 行图读点；不作为白名单数据收录。 |
| 13 | [Sunidhi-Satika/Planar_Transformer](https://github.com/Sunidhi-Satika/Planar_Transformer) | **无许可证**（API `null`） | `main` / `2c30093df581b1f131aecf438c26b0724dc02987` | 2026-12-07T10:32:00Z | 前期 V0.1.3/V0.1.4 已读 README/tree/`maxwell_q3d/maxwell_template.py` 关键行 | 3.3 kW 平面 LLC：README 报 Maxwell 3D `Lm=192.7 µH`、漏感 `4.55 µH`、Q3D `C(P,S)=86 pF`；`.aedt` 工程体积大/结果未入库。**无许可证，只记录不复制**。 |
| 14 | [jcarno/PowerMagProject](https://github.com/jcarno/PowerMagProject) | **无许可证**（API `null`） | `main` / `3ecdba01e4f25019686856cc366512e45f9f2691` | 2025-04-04T17:12:48Z | tree（512 blob），`Planar Transformer/Core Type Transformer Design/`、大量 `.mat`/`.xlsx`/`.TXT` | MATLAB 磁件教材配套代码/矩阵（含平面变压器设计实验/FEA/测量 `.mat`，单文件可达 6.5 MB），但无许可证且混有 GPL/LGPL 库；**不复制**。 |
| 15 | [OpenMagnetics/MKF](https://github.com/OpenMagnetics/MKF) | MIT | `main` / `2c075e97255ef3c99ef0435aed32417e57b9116c`（HEAD 已移动） | 2026-12-28T11:38:33Z | 元数据 + 树；v013 已固定 `77c5c1149ac61f7981189b4bdfab683e1567d0b4` 并解析 `tests/TestWindingLosses.cpp` | 2D OMFEM 平面/箔片 `R_ac/R_dc` 已在 V0.1.3 收录（11 组/86 点，`datasets/external/mkf_winding_loss_reference_v013.json`）；**无 3D 数据集**，本轮不重复复制，旧数据未动。 |
| 16 | [OpenMagnetics/PyOpenMagnetics](https://github.com/OpenMagnetics/PyOpenMagnetics) | MIT | `main` / `5eb8229bed7e69a5e8893293e7abcb1eb7f504c3` | 2026-12-20T22:42:52Z | tree（95 blob） | MKF 的 Python 绑定与示例，无独立 3D/实测数值表；未安装未运行。 |
| 17 | [OpenMagnetics/MVB](https://github.com/OpenMagnetics/MVB) | MIT | `main` / `65a45b2c0d2247b15cb1dcd6bf5b805d7b4fdfa4` | 2026-09-13T09:55:17Z | tree（81 blob） | 磁件 FreeCAD 建模输入（MAS JSON，多 >200 KB），无求解结果。 |
| 18 | [upb-lea/FEM_Magnetics_Toolbox](https://github.com/upb-lea/FEM_Magnetics_Toolbox) | **GPL-3.0** | `main` / `260f8f584ef4ba699f34975fe5fdc411168e380e` | 2026-12-22T08:18:44Z | LICENSE、tree（717 blob）：`femmt/examples/PCB_planar/planar_transformer.py`、`basic_planar_transformer*.py`、`tests/integration/fixtures/{geometry,log,thermal}_planar_transformer_interleaved.json` | 有平面变压器 FEM 示例与自身工具日志夹具（箔/平面示例），但 **GPL-3.0 强著佐权，只记录不复制**。 |
| 19 | [magnetic-trowel/HaslamPCB](https://github.com/magnetic-trowel/HaslamPCB) | GPL-3.0 | `main` / `9c666db8f1cdf51e7f0e5b48f3149a9ca0d2d89a` | 2026-12-28T12:30:35Z | 元数据（代码搜索命中 `tools/research/physics/pw_peec.py`） | GPL-3.0，未发现可复用平面变压器/过孔数值表；不复制。 |
| 20 | [junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling](https://github.com/junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling) | **无许可证**（API `null`） | `main` / `01492ad42fec61a2c11c12e073d7278f7153a9d3` | 2023-09-06T12:09:28Z | 元数据 + 前期 V0.1.3 复核 | 平面绕组损耗 ANN 与 CSV 数据存在，但无许可证，**不复制**。 |
| 21 | [wondersure/Magnetic-Field-Simulation-Planar-Coil](https://github.com/wondersure/Magnetic-Field-Simulation-Planar-Coil) | **无许可证**（API `null`） | `master` / `e6bd8f6176a26b20f6740469bbc30034fa589299` | 2024-02-25T09:54:36Z | 搜索命中元数据 | 小型 Biot–Savart 平面线圈磁场脚本，无数据集，无许可证；不复制。 |
| 22 | [Fierceman26/PhyHarness](https://github.com/Fierceman26/PhyHarness) | MIT | `main` / `9f0e7dc6a1c0a4fb0fa9a676c58be42b9b4f35c8` | 2026-12-23T04:05:29Z | 树过滤 planar/transformer/via/eddy/winding/maxwell（109 blob，0 命中） | 通用物理多智能体框架，无相关数据。 |
| 23 | [XiangZhangPE/APM_reference_plot](https://github.com/XiangZhangPE/APM_reference_plot) | **无许可证**（API `null`） | `master` / `05f93cdaf8c6c83908c1a28e51176f1d983cafff` | 2025-04-03T20:09:58Z | tree（77 blob：`data/llc.csv`、`fbps.csv`、`APM_review_*.csv`、bib） | 变换器级效率/功率密度文献统计 CSV，不是平面变压器部件级数值，且无许可证；不复制。 |
| 24 | [dzimmanck/python-planar-magnetics](https://github.com/dzimmanck/python-planar-magnetics) | Apache-2.0 | `main` / `1626c2940d6432e4818d3516cea5c1e323ef0b11` | 2025-05-05T16:14:55Z | 元数据 + 前期 V0.1.3 复核 | 几何/DCR/KiCad 生成器，无数值验证集。 |
| 25 | [upb-lea/kicad_planar_winding_generator](https://github.com/upb-lea/kicad_planar_winding_generator) | MIT | `main` / `527b2a225ed1987dcb38fd09c97043b79a764d82` | 2026-07-22T00:55:12Z | 元数据 + 前期 V0.1.3 复核 | pcbnew 平面绕组几何插件，无数值验证集。 |

另有早期文档已复核但本轮未新增细读的仓库（如 `Power-Supply-Manufacturers-Association/MAS`（Apache-2.0，冻结在 `943e049f...`，数据为 schema/样例而非 3D 数值）、`woutershans/FBW-open` 之外无）、以及搜索中出现但未细读的候选（`woutershans/MatlabFigs`、`hmp30072003-byte/skill-pyaedt-maxwell-winding-setup`、`Fierceman…` 等），不计入 25 个核对仓库。

---

## 3. 已收录数据详解（来源、数值、限制）

### 3.1 `kicad_pcb_magnetics_jlcpcb_8l_fasthenry`（MIT，16 条）

- **来源**：`johnatmorlock/kicad-pcb-magnetics@208a7948…` 的 `benchmarks/jlcpcb_8l_fasthenry/{results.json,cases.json,README.md}`（SHA-256 `9f9dfbbc…d60441` / `e562e30e…a6853d` / `2043dc36…60d65`）。
- **结构**：JLCPCB 8 层、全层 2 oz（70 µm）铜、25 µm 过孔镀层的 PCB 平面螺旋（rect/circle，12.5–100 mm，4–118 匝/层，`maxL` 与 `lowDCR` 两族）；作者解析模型 vs **FastHenry 3.0.1（3D 磁准静态 PEEC，不是 FEM、不是实测）**，含 DC/1 kHz、100 kHz、1 MHz、5 MHz。
- **关键数值**（`cases` 中完整保留 16 行；下表为摘要/抽查）：

| 用例（`results.json` 键） | L_pred / L_FH (µH) | R_dc+via pred / FH (mΩ) | R_ac@100 kHz pred / FH (mΩ) | R_ac@1 MHz pred / FH (mΩ) | R_ac@5 MHz pred / FH (mΩ) |
|---|---:|---:|---:|---:|---:|
| `L_rect_maxL_12.5x12.5mm_N11` | 59.34 / 58.26 | 3570.59 / 3593.99※ | 3648.87 / 3639.46 | 11419.3 / 7354.5 | 154509 / 25587 |
| `L_rect_lowDCR_25x25mm_N9` | 87.71 / 87.95 | 1532.29 / 1548.79※ | 1616.50 / 2359.42 | 9811.8 / 9858.8 | 120978 / 19030 |
| `L_circle_maxL_50x50mm_N53` | 3479.8 / 3459.0 | 44794.3 / 44759.6※ | —（跳过） | —（跳过） | —（跳过） |
| `L_circle_maxL_100x100mm_N106` | 28255 / 27156 | 177102 / 176200※ | —（跳过） | —（跳过） | —（跳过） |

（※原表 `R_dc_pred_plus_vias_mohm` 与 `R_dc_fh_mohm` 分列，单孔桶阻 `via_barrel_R_mohm = 1.209044… mΩ`；`—` 为上游 `ac_*_status = "AC skipped: exceeds 3D PEEC memory/time budget"`，清单保留为 `null`。）
- **汇总统计（原 JSON `summary`，写入数据集 context）**：L 平均 |err| 0.78%（最大 4.05%）；R_dc(含 via) 0.80%；R_ac@100 kHz 18.74%、@1 MHz 31.48%、@5 MHz 567.94%（1D Dowell 严重高估）。
- **限制**：
  1. FastHenry 3D PEEC 是作者自跑结果，未在本机复跑；无铁氧体磁芯、无气隙边缘场；不能当作 Maxwell/FEMM 结果。
  2. **堆叠厚度矛盾**：`README.md` 写介质间隙 `180/120/260/120/260/120/180 µm`，而 `results.json` 的 `meta.stackup_dielectric_gaps_um = [130,260,130,260,130,260,130]`；两处都照录到 context，未擅自裁定。
  3. 3 个 50–100 mm 高匝数圆形用例没有 AC 结果。
- **可验证模型**：3D 多层层叠平面螺旋的 L、R_dc+过孔、R_ac 频率趋势；可用于给 PM-DOS 的 3D 绕组/过孔桶阻近似做外部挑战，但**不适用于磁芯/气隙/铁损**。

### 3.2 `kicad_pcb_magnetics_p66_p70_mhz_validation`（MIT，35 条）+ `kicad_pcb_magnetics_published_benchmarks`（MIT，6 条）

- **来源**：`benchmarks/p66_p70_mhz_validation/{results.json,README.md}`（`dd7e061d…d41910d`、`c21f68e6…67029b2`）与 `planar_engine/benchmarks/published.py`（`2af77ff3…19962a7`，仅解析不落盘，行号锚定）。
- **P55–P70 的 35 行**（`cases` 逐行保留 `reference_value`、`fasthenry_or_fem_value`、`repo_analytic_engine_value`、误差与 `ref_source`）：

| 证据类型 | 行数 | 说明 |
|---|---:|---|
| `PAPER_SECONDARY_TRANSCRIPTION` | 19 | 二手转述论文表/正文（P67×9、P69×10）；未重读原论文 |
| `3D_PEEC_SIMULATION_EXTERNAL` | 12 | FastHenry 3.0.1 参考（P67×1、P69×2、P70×5、P66×3、P68×1） |
| `ANALYTICAL_1D_REFERENCE` | 3 | P55 精确 1D 双面 m=0.5 |
| `EXTERNAL_REFERENCE_ROW` | 1 | P64 相对 uniform 基线比值 |

- **抽查数值**（均可在 `cases` 中按 `case_id` 检索）：
  - **P67**（Galioto 2026, MDPI Electronics 15(24) 5838，单层 17 匝方形螺旋 51 mm OD、1 mm 线宽、0.25 mm 间距、4 oz/140 µm 铜、1.3 mm FR-4、底下连续铜地）：论文 VNA `L_plane = 2.30 µH @1 MHz`、`R_dc = 0.250 Ω`、`R_ac(ESR) = 1.10 Ω @1 MHz`、`SRF ≈ 20 MHz`；`L_free = 8.73 µH`、`M_img = 6.5 µH`、`C_p = 26 pF`；同几何自由空间 FastHenry `F_R = 1.683`。本项目 doc 与 manifest 均标注：**论文值来自仓库转述，未读原论文**；且该螺旋带地平面，与 PM-DOS 10×0.5 mm 单箔片探针非同几何。
  - **P69**（Papadopoulos & Antonopoulos, arXiv:2507.16982）：5 个矩形螺旋（100×150 mm 至 210×297 mm，N=6–10，w=3–5 mm，s=0.1–1.0 mm）@50 kHz 实测 `L_lab = 6.174 / 8.402 / 13.478 / 14.396 / 32.015 µH`（S1–S5；几何字段 `d1_mm,d2_mm,N,w_mm,s_mm` 存于数据集 context 的 `p69`，并含 `l_fem_uh`、`l_fh_50k_uh`）；S1/S3 另有 FastHenry `F_R@1 MHz = 1.7845 / 1.6036`。
  - **P70**（Matiushkin 2025, MDPI Appl. Sci. 15(16) 8820，空心 2-PCB 谐振变压器）：论文目标 `L_p=0.44 µH、L_s=24.68 µH、M=2.80 µH、k=0.850`（仅 README）；清单收录的是同规格 FastHenry 3.0.1 2-PCB 交叉值：`L_p=0.7214 µH、L_s=23.02 µH、M=3.267 µH @1.05 MHz`，`F_R_pri=2.165`、`F_R_sec=1.228`。
  - **P66/P54**（Kale & Wicht WPTCE 2026；Wu 2026，6.78 MHz 4 层双束 PCB Litz）：README 头条 `Q=344.5、1 kW 时 97.8%`（论文付费墙，无完整尺寸）；清单收录的是代表性 4 层 60 mm 实心走线探针 FastHenry 值（L=20.05 µH，F_R=4.714，Q=271.2 @6.78 MHz），**不是论文线圈几何**。
  - **P55**：精确 1D 双面（m=0.5）`F_R@1 MHz=1.00671`、`@5 MHz=1.15692`、`P55_PSP_Sec_FR@2 MHz=1.02660`；**P64**（Yu 2022 TPEL，6 匝 E22/6/16、0.5 mm 气隙、2 oz，金字塔 [1,2,3] vs uniform [2,2,2]）：`R_ac` 比 0.970 @1 MHz。
- **published.py 6 条**（SI 数值；来源行号在 `cases` 中）：

| case_id | 类型 / 来源 | 关键数值 |
|---|---|---|
| `kicad_published__epc9149` | 厂商文档二手（EPC9149-EPC9174 Overview pp.2,6,9,11-12 & How2AppNote022） | 48 V→12 V、1 kW、1 MHz、14 层 2 oz PCB 矩阵变压器；`Lm=2.2 µH`、`Llk=6.4 nH`、`P_cu=4.7 W`、`P_core=1.0 W`、`P_total=5.7 W`（仓库注释：EPC 估算不含邻近/边缘场损耗） |
| `kicad_published__epc9174` | 厂商文档二手（pp.3,11,13） | 1.2 kW、1 MHz；`Lm=1.8 µH`、`Llk=6.4 nH`、`P_cu=6.7 W`、`P_core=1.1 W`、`P_total=7.8 W` |
| `kicad_published__ouyang2012_non_interleaved` | 论文实测二手（Ouyang 2012 IEEE TIE 59(7) Tables I–II；EELP64/N87，8:4，50 kHz） | `Rdc=6.55 mΩ`、`Rac=32.2 mΩ`、`Llk=324 nH`、`C=1.15 nF`；序 `PPPPSSSS` |
| `kicad_published__ouyang2012_psps` | 同上 | `Rdc=6.14 mΩ`、`Rac=9.14 mΩ`、`Llk=43.8 nH`、`C=9.41 nF`；序 `PSPSPSPS` |
| `kicad_published__ouyang2012_pssp` | 同上 | `Rdc=6.21 mΩ`、`Rac=10.1 mΩ`、`Llk=47.4 nH`、`C=4.24 nF`；序 `PSSPPSSP` |
| `kicad_published__spiral2l_20mm_5mhz` | FastHenry 参考二手（Mohan JSSC 1999 对照） | 2 层 20 mm 5 匝/层、0.6 mm 线宽、0.3 mm 间距、2 oz、1.5 mm FR-4（εr=4.2）、via 0.4 mm；`Lm=2.201 µH @100 kHz`、`Rdc=0.264 Ω`、`Rac=0.607 Ω @5 MHz` |

- **限制**：P55–P70 的行、EPC、Ouyang 和螺旋参考均来自第三方仓库作者的转述或自跑；原论文/厂商文档未在本任务复核；铜材常数（kicad 用 `rho=1.7241e-8 Ω·m @20 °C`、`α=0.00393`）与 PM-DOS/其它数据源不同，比较前需对齐。
- **可验证模型**：PCB 平面变压器/螺旋的 L、R_dc、R_ac/ESR、漏感、匝间/层间电容、SRF、以及交错顺序对 50 kHz–6.78 MHz 损耗的影响（对照 L1 Dowell / L1.5 / FEMM 2D AC 与 3D 模型的上界/趋势）。**不适用**铁芯磁损、热或高压绝缘校核。

### 3.3 `fbw_open_ansys_fr_vs_freq_fbw` 与 `fbw_open_ansys_fr_vs_freq_int`（MIT，各 24 条 + 原始 `.tab` 各 858 行）

- **来源**：`woutershans/FBW-open@252c7c85…` 的 `data/ansys_fr_vs_freq_fbw.tab`（SHA-256 `28bda646…6c080f5`）、`data/ansys_fr_vs_freq_int.tab`（`81b4cdee…cabb0e`）、`data/README.md`（`2a5913d6…ccb298`）。数据 README 说明：`ansys_` 前缀表示 ANSYS Maxwell FEA 仿真导出；这两个文件为 “FBW winding AC loss vs frequency + copper thickness” / “INT winding AC loss vs frequency + copper thickness”，`code/fig09_fr_vs_frequency.py` 用 `Fr = P(f)/P(首点)` 按 `oz` 分组归一化。
- **表格形态（逐字保留原始 `.tab`，两文件均校验）**：表头 `"oz []"  "Freq [kHz]"  "SolidLoss [W]"`；每个文件 858 个数值行 = **6 个铜重（1–6 oz）× 143 个频点（0.2–10000 kHz，对数网格）**（`oz` 列是整数 1…6，不是只有 README 图例里的 1–3）。清单把每铜重的 4 个精确网格点（首点 0.2 kHz、最接近 100 kHz 的 100.237446725454 kHz、1000 kHz、10000 kHz，共 48 条）转成 `cases`，其余行保留在 `.tab` 原文中并由测试逐行解析核对。

| oz | FBW 0.2 kHz / 1 MHz / 10 MHz（W） | INT 0.2 kHz / 1 MHz / 10 MHz（W） |
|---:|---|---|
| 1 | 6.3703575 / 6.3739795 / 6.7212318 | 6.9535216 / 6.9825656 / 9.2649360 |
| 2 | 3.1976036 / 3.2289747 / 4.7507685 | 3.4915569 / 3.7099810 / 10.0343741 |
| 3 | 2.1345318 / 2.2305092 / 4.9324879 | 2.3310280 / 2.9916871 / 10.0108307 |
| 4 | 1.6019628 / 1.7985511 / 5.0719231 | 1.7495309 / 2.9968888 / 10.0070091 |
| 5 | 1.2820901 / 1.5991593 / 5.0655560 | 1.4002377 / 3.1390211 / 10.0108672 |
| 6 | 1.0687035 / 1.5162791 / 5.0574084 | 1.1672107 / 3.2104975 / 10.0108377 |

- **限制（重要）**：
  1. 仓库 `data/README.md` **没有**说明 ANSYS Maxwell 的维度（2D/3D）、求解器类型、激励电流、网格/收敛设置或完整叠层；仅从 `fbwmt/design.py` 可见 PCB 风格 4 层铜（`get_fr_dowell_pcb`）与 1 oz=35 µm 约定、`rho_ref=1.724e-8 Ω·m`、`α=3.93e-3`；仓库关键词含 PCB windings / planar magnetics，但不能据此把 `.tab` 直接标成“Maxwell 3D 已验证”。
  2. 两文件 `SolidLoss` 为不同铜重（1–6 oz）与频率下的总绕组损耗；不同 oz 的激励/回流条件未文档化，不能直接把跨 oz 差异解释为纯几何效应。
  3. FBW 资料把 `exp_lrc_dut*_fbw/int.csv` 称为 Litz-wire 测量（`fig11_litz_wire_fr.py` docstring），**未**收录到 `planar3d`。
- **可验证模型**：Dowell 类 1D 层模型与 2D/3D 绕组 AC 损耗随铜厚/频率的变化趋势（低频 ~恒定、随频率上升），以及 FBW（场平衡）vs INT（交错）绕组损耗对比；适合作为**趋势/量级外部参照**，不适合作为与 PM-DOS 具体算例逐点对齐的基准（除非另建同几何）。

### 3.4 `litzgen_paper_coil_validation`（MIT，5 条）

- **来源**：`jonahsaunders/litzgen@12712b55…` 的 `docs/DESIGN.md`（`19e83cd2…cc9365`，行号锚定）与 `examples/paper_coil.json`（`ccbb679a…b8e54`，包装保存）。参数文件：160 mm OD、d_in=69 mm、5 匝、4 列 4 层 0.8 mm 股宽/0.2 mm 股距、4 层 70 µm Cu、介质 0.4/0.5/0.4 mm、0.2 mm 钻孔/0.45 mm 焊盘/0.02 mm 镀层过孔（LitzGen 生成 944 个盲/埋孔）。原始线圈来自 Kale & Wicht, WPTCE 2026（DOI `10.1109/WPTCE66920.2026.11691238`）。
- **数值**（DESIGN.md L119–L122、L92；均写入 `cases` 并附 `source_row_text`）：

| 量（6.78 MHz） | 论文计算 | 论文 HFSS | 论文实测 | LitzGen 模型预测 |
|---|---:|---:|---:|---:|
| 电感 L (µH) | 3.25 | 3.33 | **3.44** | 3.475 |
| ESR (mΩ) | – | 383 | **425** | 345 |
| Q | – | 369 | **344.5** | 429 |

| 频带 | 论文实测 | LitzGen 模型 |
|---|---|---|
| ESR @6.4 → 7.2 MHz | 347 → 552 mΩ（+59%） | 335 → 356 mΩ（+6%） |
| 单过孔桶阻（模型） | – | 0.83 mΩ / via（DESIGN.md L92，Dowell 箔片趋肤修正） |

- **限制**：
  1. 实测/HFSS/论文计算值由 LitzGen 文档转述，本任务未读原论文、未复算；LitzGen 预测是第三方模型（Python 3D PEEC + 轴对称涡流），未运行。
  2. 对象是 **4 层 4×4 PCB Litz 线圈 + 944 个微过孔**，不是普通单/多层箔片 coupon；不能直接当 Dowell 1D 标准向量。
  3. 仓库自己也指出：实测 ESR 在 12% 频带内上升 59% 而准静态模型仅 +6%，说明存在自电容/自谐振效应，超出准静态模型假设；论文 Table I 的 `d_in` 与匝间距存在不自洽（DESIGN.md 指出）。
- **可验证模型**：PCB 多层/多股绕组的交流电阻（ESR）量级、Q、趋肤/邻近/股间环流与过孔桶阻影响，以及“准静态模型在高频自谐振附近的失效”；只宜作外部参照。

### 3.5 `ansys_pyetk_planar_configs`（Apache-2.0，4 条）

- **来源**：`ansys/ansys-pyetk@d513c963…` 的 `tests/backend/json_files/{EP,EI,RM}_planar_rectangular.json`（分别 9,569 / 11,192 / 15,252 B，SHA-256 见清单）与 `tests/backend/tests_backend_api/test_winding.py` L37（仅解析定位）。
- **配置摘要**：
  - `EP_planar_rectangular.json`：EP20 / 3F3 / 气隙 0；`winding.layer_type = "Planar"`；8 层矩形铜（0.07 mm 厚；宽度 0.178/0.81/1.37 mm；匝数 7,7,3,2,2,3,7,7；间距 0.3 mm）；`analysis_setup.adaptive_frequency=500 kHz`，扫频 1 kHz–1 MHz 3 点对数，5 passes，1% 误差，`region_offset=50`；铜电导率 `58 MS/m`；材料含 3F3/4F1 的 `mu_vs_freq` 与损耗参数。
  - `EI_planar_rectangular.json`：EI E14/3.5/5R / 3F3，同为 8 层、同一铜箔层宽/厚/匝数布局与 1 kHz–1 MHz 扫频。
  - `RM_planar_rectangular.json`：RM12/I / 3C90；15 层矩形铜均 4.0 mm 宽 × 0.7 mm 厚、每层 1 匝；扫频 50 kHz–500 kHz 4 点，5 passes，1% 误差。
  - `pyetk_ei_planar_winding_volume_expected`：`test_winding.py` L37 断言 `round(abs(winding.volume - 28.413999191615822), 4) < 1e-5`（EI planar 配置的绕组体积；测试未写单位，清单标 `unit_note: UNVERIFIED`）。
- **限制**：**只有输入配置和几何断言，没有任何已求解的场、损耗、电感、阻抗或温升数值**；测试需要 Ansys AEDT/PyETK 后端，本任务未运行。`test_whole_model.py` 的 Maxwell3D `AC Magnetic`/5 passes 测试用的是 `RM_wound_circular.json`（非平面），不能把这些平面配置当作已验证求解案例。配置字段单位（mm、Hz、S/m）来自 PU 版 config 的领域约定（EP20 的 `D_1=24.0` 等），JSON 内未逐个写单位，采用前需在 PyETK/AEDT 中核对。
- **可验证模型**：为 PM-DOS `solvers/maxwell/` 生成 Maxwell 3D（或 2D 轴对称近似）平面变压器算例提供现成的**几何/材料/激励/扫频模板**，以及一个几何体积 sanity check；本身不提供答案数值。

---

## 4. 许可证结论与合规处理

| 仓库 / 来源 | 许可证（实读） | 本轮动作 | 依据 |
|---|---|---|---|
| `johnatmorlock/kicad-pcb-magnetics` | MIT | 收录（上游 JSON 包装、README/ LICENSE 原文、数值抽取并标注行号） | 保留版权与许可声明；文件级 `upstream_sha256`/`sha256` |
| `woutershans/FBW-open` | MIT | 部分收录（2 个 `.tab` 原文 + README/LICENSE 原文；Litz LCR CSV 未收录） | 保留声明；Litz 数据不属于平面绕组 |
| `jonahsaunders/litzgen` | MIT | 收录（`DESIGN.md` 原文、`paper_coil.json` 包装、数值抽取） | 保留声明 |
| `ansys/ansys-pyetk` | Apache-2.0 | 收录（3 个配置 JSON 包装、LICENSE 原文、单测断言值提取） | 保留 LICENSE；未复制源代码；无 NOTICE 文件（tree 中未见 NOTICE） |
| `impedora/validation` | 数据/文档 CC-BY-4.0，代码 MIT | **只记录不复制** | 不在 MIT/Apache-2.0/BSD 白名单内；若后续批准 CC-BY-4.0，可按署名要求引入 |
| `upb-lea/FEM_Magnetics_Toolbox`、`magnetic-trowel/HaslamPCB` | GPL-3.0 | **只记录不复制** | 强著佐权 |
| `Sunidhi-Satika/Planar_Transformer`、`jcarno/PowerMagProject`、`junyunPE/...`、`wondersure/...`、`XiangZhangPE/APM_reference_plot` | 无许可证 | **只记录不复制** | 无许可证即默认保留全部权利 |
| `jonahsaunders/planar-studio` 内的已发表验证记录 | 仓库 MIT；改编数值注记 CC-BY-4.0 | 未收录 | 原数值为 CC-BY-4.0 改编 |
| `thalesmaoa/magfem` | 代码 MIT；`web/src/data/femm-matlib.json` 为 FEMM 材料库（Aladdin 许可） | 未收录该文件 | 第三方数据许可不兼容 |
| 其它 MIT/Apache 仓库（OpenMagnetics、Ansyas、kform、PyECSim、schematic-lens-pcb、pcb-thermal-lab、PhyHarness、dzimmanck、upb-lea kicad generator） | MIT / Apache-2.0 | 只读核对，未收录 | 无相关数值数据，或仅合成/自洽/输入/生成器数据 |

**合规实现**：
- `datasets/external/planar3d/` 不含 GPL、无许可证或 CC-BY-4.0 仓库的任何文件；所有文件名/SHA-256 均在 `scripts/harvest_planar3d_data_v015.py` 与主清单中登记。
- 上游 JSON 包装（`pmdos-external-provenance-wrapper-v015`）：`records[0]` 为上游对象原样（语义不变），顶层保存 `source_repo`/`source_url`（固定 commit raw）/`upstream_url`/`source_path`/`commit`/`license`/`license_file`/`usage`/`retrieved_at`/`upstream_bytes`/`upstream_sha256`/`upstream_canonical_sha256`/`status`。
- 上游 Python 源码（`published.py`、`test_winding.py`）只在生成时下载到内存用于取常量和行号，未落入 `datasets/`；清单仅记其 URL/commit/SHA-256/字节数与用途。

---

## 5. 可用于验证哪类模型（按 PM-DOS 证据层级说明）

> 下表全部是**外部参考/外部仿真**，不是 PM-DOS L2/L3/L4 证据；任何对照必须同几何、同材料、同口径重新计算，且不得未经评审进入训练集。

| PM-DOS 模型 / 适配器 | 可参考的本轮数据 | 适用方式与边界 |
|---|---|---|
| **L1 Dowell（`analytical` / `solvers/dowell`）** | FBW `.tab`（3.3）；kicad P69 `F_R@1 MHz` 与 5 MHz 误差（3.1/3.2）；litzgen Dowell/ESR 数值（3.4）；P55 精确 1D 双面 m=0.5（3.2） | 观察趋势与失效区间：kicad 1D Dowell 在 5 MHz 高估 +316–981%；FBW 数据可用于比较铜厚/频率趋势，但缺激励/叠层说明，不宜逐点校准；P55 的 m=0.5 属“双面场平衡”精确 1D，不是 PM-DOS 当前经典多层 Dowell 口径。 |
| **FEMM 2D AC 磁探针**（当前仅 10×0.5 mm 单箔 0/100/400 kHz，`ac_probe.py`） | kicad JLC 平面螺旋 AC 电阻（3.1）；P67/P69/P70（3.2）；litzgen 的 ESR（3.4） | 这些数据的几何（多匝方形/圆形螺旋、有地平面、多股 Litz、过孔）**不是**单箔 10×0.5 mm section；只能作为趋势/量级外部独立参考，或驱动建立新 FEMM 2D 切面几何做独立交叉检查。Dowell/2D AC 模型在 100 kHz–1 MHz 宽走线的偏差方向可与 kicad README 对照。 |
| **Maxwell 3D 涡流 / 3D 绕组（`solvers/maxwell/`）** | PyETK EP/EI/RM 平面变压器配置（3.5）；litzgen `paper_coil.json` + 实测/HFSS 表（3.4）；kicad JLC 3D PEEC 基准（3.1）；P67 地平面螺旋 VNA 与 P70 2-PCB 参考（3.2）；FBW `.tab`（3.3，维度未明） | PyETK 配置可直接作为 Maxwell 3D 建模输入模板/自检（几何/材料/扫频），但不含期望结果；litzgen 的 4 层 Litz 线圈实测 3.44 µH/425 mΩ @6.78 MHz 是少见的 PCB 平面类实验参照（仅二手）；kicad 的 FastHenry 3D PEEC 可用于校验 3D 绕组/过孔桶阻近似的量级；这些**不能**替代 PM-DOS 自己的网格/收敛求解验证。 |
| **L2 2D DC 电流场 / 过孔电流拥挤** | **无直接可收录数据** | 唯一高度相关的是 CC-BY-4.0 的 `impedora/validation`（未复制）；`UIMicro/schematic-lens-pcb` 只有合成 2D 示例。本轮无法为过孔电流拥挤提供白名单外部验证数值。 |
| **热 / 温升模型** | **无** | FBW 的 `exp_thermal_llc.csv` 488 KB 且为变换器级瞬态；`pcb-thermal-lab` 为合成热验证；`planar-studio` 有测点但属其他对象；均未收录。 |
| **平面变压器 L/Llk/C/P 损耗系统级** | EPC9149/EPC9174、Ouyang 2012 三序、P67/P69/P70（3.2）；FBW FBW vs INT（3.3） | 可用于校核解析/Pareto 模型的量级与交错趋势（例如 Ouyang 交错后 Rac 从 32.2 mΩ 降到 9.14 mΩ、漏感 324→43.8 nH）；注意 EPC 为厂商估算（不含邻近/边缘场损耗）、Ouyang 为二手实测转述、材料常数需对齐。 |

---

## 6. 未找到项与明确缺口

1. **过孔 3D FEM / 实测过孔电阻-电流拥挤数据（MIT/Apache/BSD）**：未找到。最接近的 `impedora/validation` 数据是 CC-BY-4.0；`UIMicro/schematic-lens-pcb` 是合成 2D DC；`gerhardmalberg/pcb-thermal-lab` 是合成热板；`litzgen` 只给 0.83 mΩ/孔的模型值。
2. **带完整网格/收敛与求解器设置的 Maxwell 3D 平面变压器结果**：未找到。`ansys/pyaedt-examples`（前期 V0.1.3/V0.1.4 已核对，MIT）的涡流示例是 2D reduced-matrix 或 TEAM 7 导体板，不是平面变压器；`ansys-pyetk` 只提供输入配置与几何断言。
3. **Maxwell 3D 结果与实测对照的平面变压器完整公开包**：`Sunidhi-Satika/Planar_Transformer` 最接近（README 报 `Lm=192.7 µH`、漏感 `4.55 µH`、`C=86 pF`，含 `.aedt`/脚本），但**无许可证**，不能复制或当证据；`jcarno/PowerMagProject` 无许可证。
4. **Dowell 标准箔片向量表 / 带完整边界条件的公开基准**：仍未找到（V0.1.3 已有结论）；本轮新增的是 PCB 平面螺旋/变压器与 Litz 线圈参考，不是箔片标准向量。
5. **温升/热实测**：未找到合格白名单的小型数据。
6. **过孔/平面绕组的直接实测文件（带原始频率扫描与几何）**：litzgen 的数值是论文表格的二手转述而非原始扫描 CSV；kicad P67 亦为论文表格转述；PM-DOS 若需要原始扫描数据，可考虑向 `impedora`（CC-BY-4.0）或后续论文补充材料扩展。

---

## 7. 数据文件与校验结果

### 7.1 文件清单（`datasets/external/` 下；完整 SHA-256 见主清单 `local_files` 与 `planar3d/README.md`）

| 文件 | 字节 | 说明 |
|---|---:|---|
| `planar3d/licenses/kicad-pcb-magnetics-LICENSE.md` | 1,070 | MIT 原文 |
| `planar3d/licenses/FBW-open-LICENSE.md` | 1,069 | MIT 原文 |
| `planar3d/licenses/litzgen-LICENSE.md` | 1,071 | MIT 原文 |
| `planar3d/licenses/ansys-pyetk-LICENSE.md` | 11,388 | Apache-2.0 原文 |
| `planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_{README.md,cases.json,results.json}` | 5,701 / 5,573 / 104,366 | README 原文；cases/results 包装 JSON（上游 2,962 / 77,562 B） |
| `planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_{README.md,results.json}` | 9,857 / 29,117 | README 原文；results 包装 JSON（上游 24,249 B） |
| `planar3d/sources/FBW-open/{data_README.md,ansys_fr_vs_freq_fbw.tab,ansys_fr_vs_freq_int.tab}` | 3,808 / 30,368 / 30,388 | README 原文；两个 `.tab` 逐字原文（858 行数据） |
| `planar3d/sources/litzgen/{DESIGN.md,paper_coil.json}` | 13,968 / 2,702 | DESIGN 原文；paper_coil.json 包装（上游 863 B） |
| `planar3d/sources/ansys-pyetk/{EP,EI,RM}_planar_rectangular.json` | 13,424 / 15,453 / 20,299 | 包装 JSON（上游 9,569 / 11,192 / 15,252 B） |
| `planar3d/README.md` | 7,731 | 本目录说明与清单表（自身哈希在 manifest） |
| `planar3d_benchmarks_v015.json` | 366,082 | 主清单：7 个 dataset context、21 个 upstream 条目、4 个 referenced-only、25 个仓库核对、6 条 gaps、8 条 limitations、114 条 `cases` |

`planar3d/` 18 个文件合计 **307,353 B**，主清单 366,082 B，总计 **673,435 B**（<1 MB）；`planar3d/` 内单文件最大 104,366 B（<200 KB）。主清单 114 条 cases 每条都带 `source_url`（固定 commit blob + 行/JSON 指针）、`raw_url`、`commit`、`license`、`retrieved_at`、`usage`、`status: "UNVERIFIED"`、`verification_status: "UNVERIFIED_EXTERNAL_REFERENCE"` 及 `provenance` 嵌套对象。

### 7.2 校验器输出（本轮实际运行）

```text
python -B scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v015_planar3d_preview.json
→ Dataset validation: VERIFIED (exit 0)
  root: datasets | files: 25 | records: 902 | failures: 0 | warnings: 84
```

- 基线（同轮其他 V0.1.5 任务修改前快照 `datasets_validation_v015_oa_baseline.json`）为 `717` 记录 / `79` WARN；本轮新增 185 记录（其中本任务 121 条：114 cases + 7 个包装 JSON 记录）与 5 条 WARN：本任务 **2 条** `unsupported_file_type`（`planar3d/sources/FBW-open/ansys_fr_vs_freq_{fbw,int}.tab`，逐字原文 ASCII `.tab`，校验器不解析非 JSON），其余 3 条来自并行任务的 `duplicate_doi`。
- **本轮新增的 8 个 JSON 文件（7 个包装 + 主清单）均为 0 FAIL / 0 WARN**；`planar3d/` 目录单独校验（`--root datasets/external/planar3d`）= VERIFIED、8 个文件（7 条包装记录）、2 条 `unsupported_file_type` WARN、0 FAIL。
- 离线测试（`python -B -m unittest tests.test_external_planar3d_data -v`）：29 项全部通过，覆盖 manifest 结构/严格 JSON/有限数、目录与 SHA-256/大小、包装 payload canonical hash、每条 case 过 `validate_record`（0 FAIL/0 WARN）与临时目录整文件校验（VERIFIED/0 WARN）、114 条数值逐项回溯到本地上游文件（FastHenry 行、P66–P70 行、published.py 6 条、FBW `.tab` 逐行重解析、DESIGN.md 行文本与 paper_coil、PyETK 配置与体积断言）以及政策/文档交叉引用。
- **兼容性提示（需父会话处理）**：既有 `tests/test_external_datasets.py`（V0.1.3）把 `datasets/external/` 目录文件集合硬编码为 `manifest_v013.json` 的条目，并假设整个目录 <= v013 的 `total_bytes`/300 KB 单文件；本轮按要求在 `datasets/external/` 下新增 `planar3d/` 与 `planar3d_benchmarks_v015.json` 后，该旧测试有 2 项失败（目录多出文件、主清单 366 KB > 300 KB 阈值）。本任务只允许修改 `tests/test_external_planar3d_data.py`，未改动旧测试；父会话需要把 `tests/test_external_datasets.py` 的目录/大小断言限定到 v013 资产或显式纳入 v015 文件。

---

## 8. 限制与风险（必读）

1. **未复现**：未运行 FastHenry、xfemm、ANSYS Maxwell、HFSS、Palace、Elmer、FEMM、LitzGen 或任何第三方代码；所有“结果/精度/收敛”均来自仓库文件文本或作者自述。
2. **二手数值**：P55–P70 行（19 条论文转述 + 12 条 FastHenry 参考 + 3 条精确 1D + 1 条基线）、EPC9149/EPC9174（厂商文档转述）、Ouyang 2012（论文实测转述）、litzgen 表（Kale & Wicht WPTCE 2026 的论文计算/HFSS/实测）、2L 20 mm 螺旋（FastHenry 参考）均未回读原始论文/厂商文档；引用时请用 `source_url`/`raw_url`/行号回查。
3. **来源内部不一致**：kicad README 与 results.json meta 的介质间隙不同；kicad 2026 仓库很新（创建于 2026-12-20 前后，alpha）且其 README 自述的校准可能随后续版本变化；本清单只固定 `208a7948…` 版本。FBW 的 `.tab` 未说明求解维度/叠层/激励。
4. **对象不完全匹配 PM-DOS 现状**：FEMM 2D AC 探针目前只验证过 10×0.5 mm 单箔；本轮数据多为多匝 PCB 螺旋/多股 Litz/带过孔结构，几何不同，不可直接混为同几何对照。PM-DOS 训练/验证集不因这些外部数据自动扩展，任何纳入须走 `UNVERIFIED → 人工复核` 流程。
5. **材料/单位口径**：kicad 用 `rho=1.7241e-8 Ω·m @20 °C, α=0.00393`；FBW design.py 用 `1.724e-8 @20 °C, α=3.93e-3`；PyETK copper 58 MS/m；MAS 铜（v013）为 `1.678e-8 @20 °C, α=0.004041`；PM-DOS 内置 `1.724e-8, 3.93e-3`。引用前必须对齐。单位以字段后缀或 `*_mm`/`*_w`/`*_mohm`/`*_khz` 等显式记录；PyETK 配置的 mm/Hz 单位约定和 `winding.volume` 单位未在文件中逐个写明，已标注为需核对。
6. **物理结论边界**：这些数据不构成 AC 铜损、绝缘、热或制造验证；所有硬件仍 `NOT_RELEASED`。

---

## 9. 复现与交接

```powershell
# 1) 重新下载并校验（raw.githubusercontent.com 固定 commit；任何 SHA/字节不匹配即中止且不写输出）
python scripts/harvest_planar3d_data_v015.py
# 可选：固定时间戳 / 仅下载校验不写文件
python scripts/harvest_planar3d_data_v015.py --retrieved-at 2026-12-28T12:39:44Z
python scripts/harvest_planar3d_data_v015.py --check

# 2) 离线测试（只读、不访问网络）
python -m unittest tests.test_external_planar3d_data -v

# 3) 数据集校验（本轮产出为 VERIFIED / exit 0 / 0 FAIL）
python scripts/validate_datasets.py --output D:\Temp\19863\opencode\datasets_validation_v015_planar3d_preview.json
python scripts/validate_datasets.py --root datasets\external\planar3d --output D:\Temp\19863\opencode\datasets_validation_v015_planar3d_dir_preview.json
```

**后续建议**：
- 若主会话允许 CC-BY-4.0，优先评估 `impedora/validation`（`fullwave/cases.json` + `impedora/comparison.csv` + 小 `.s2p`，均为 <200 KB 文件中的小文件/中等文件；需遵守 CC-BY-4.0 署名）以补上“过孔 3D FEM”的空白；是否将 `fullwave/results.json`（1.27 MB）或 `case.json` 切分提取由主会话决定。
- 在把任何一轮外部数值用于 L2/L3 误差评估前，先在 PM-DOS 内建立同几何/同材料/同口径算例（例如用 PyETK EP20/EI14 配置做 Maxwell 3D 输入草稿），并分别保存求解器设置、网格、收敛与原始输出。
- 若需要原始实测扫描（而非论文表格转述），考虑直接联系/检索论文补充材料或 Zenodo/OSF 数据集；本轮 GitHub 白名单内未找到。
