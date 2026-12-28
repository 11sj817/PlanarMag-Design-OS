# 新产出数据汇总 (new_data_summary)

- 生成时间 (UTC): `2026-12-28T05:39:07+00:00`
- 统计: 共 38 项；VERIFIED 12；UNVERIFIED 24；NOT_FOUND 2（文件存在 36 项）
- 状态说明: `VERIFIED` 仅表示文件存在且其自身记录的真实求解/通过校验证据满足脚本核对规则；`UNVERIFIED` 表示存在但未求解/未通过校验/仅元数据/仅存在性；`NOT_FOUND` 表示缺失。任何阶段均为 `NOT_RELEASED`，不构成物理放行。

## 1. Maxwell 真实求解结果 (L3)

| 路径 | 状态 | 模型 | 频率 | R_ac | R_dc | 解析对比 | 真实求解/校验 | 清理 | 备注 |
|---|---|---|---|---|---|---|---|---|---|
| `artifacts/maxwell_v012/ac_crosscheck_femm2d.json` | UNVERIFIED | FEMM 2-D planar 10x0.5 mm isolated foil (depth 1 m, rho 1.724e-8 ohm*m, ac_probe default spec) | 0 Hz, 100 kHz, 400 kHz | 0.2431 mΩ | 0.1379 mΩ | r_dc_analytic_ohm=0.00013793; r_dc_analytic_ohm=0.0068966 | 求解未记录; 未通过/未验证 | 正常 | 缺少明确 solved/is_solved=true 证据; FEMM 2-D planar extrusion has no 3-D end faces, terminals or lead effects; the… |
| `artifacts/maxwell_v012/exploratory_failures.json` | UNVERIFIED | — | — | — | — | — | 求解未记录; 未通过/未验证 | 未记录 | 缺少明确 solved/is_solved=true 证据; 失败/错误字段: failures 非空(2); 缺少有效 R_ac; 未记录清理信息 |
| `artifacts/maxwell_v012/maxwell_3d_block_eddy.json` | UNVERIFIED | model_A_single_copper_block | 1 kHz, 10 kHz, 100 kHz, 400 kHz | 1 kHz: 0.1381 mΩ; 10 kHz: 0.148 mΩ; 100 kHz: 0.2336 mΩ; 400 kHz: 0.4603 mΩ | 0.1379 mΩ | max_err=44.859%; err 0.09646%@1 kHz~44.86%@100 kHz | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency… |
| `artifacts/maxwell_v012/maxwell_3d_block_eddy_coarse_100khz.json` | UNVERIFIED | model_A_single_copper_block | 1 Hz, 2 Hz, 3 Hz, 4 Hz, 5 Hz, 6 Hz, …+3 | 0.1545 mΩ | 0.1379 mΩ | analytic_isolated_ratio_error_pct=-4.1612; analytic_single_sided_ratio_error_pct=-52.434 | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; Real 100 kHz solve completed with is_solved=True, … |
| `artifacts/maxwell_v012/maxwell_3d_block_length40_control_100khz.json` | UNVERIFIED | model_A_single_copper_block | 100 kHz | 0.4624 mΩ | 0.2759 mΩ | max_err=43.391%; err 43.39%@100 kHz~43.39%@100 kHz | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency… |
| `artifacts/maxwell_v012/maxwell_3d_block_thin_control_1p6mhz.json` | UNVERIFIED | model_A_single_copper_block | 1.6 MHz | 1.168 mΩ | 0.6897 mΩ | max_err=57.911%; err 57.91%@1.6 MHz~57.91%@1.6 MHz | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency… |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | VERIFIED | model_B_two_parallel_foils | 100 kHz, 400 kHz | 100 kHz: 0.5233 mΩ; 400 kHz: 1.154 mΩ | 0.1379 mΩ | max_err=-12.571%; err -19.46%@100 kHz~-12.57%@400 kHz | 已求解; 校验通过 | 正常 | Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; H… |
| `artifacts/maxwell_v012/session_cleanup_manifest.json` | UNVERIFIED | — | — | — | — | — | 求解未记录; 未通过/未验证 | 未记录 | 缺少明确 solved/is_solved=true 证据; 缺少有效 R_ac; 未记录清理信息 |
| `artifacts/validation/maxwell_validation_summary.json` | UNVERIFIED | — | 0.5 Hz, 1 kHz, 10 kHz, 100 kHz, 400 kHz, 1.6 MHz | 20 mΩ | 0.1379 mΩ | rho_ohm_m=1.7241e-08; mu_r=1 | 求解未记录; 未通过/未验证 | 未记录 | 缺少明确 solved/is_solved=true 证据; 未记录清理信息 |

## 2. FEMM 耦合全布局 / 网格敏感度

| 类别 | 路径 | 状态 | 数量 | 关键指标 | 备注 |
|---|---|---|---|---|---|
| 耦合全布局 | `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | VERIFIED | layouts=12 (12/12 verified) | S 1.2145–1.5036; K_geom,total 1.1468–1.3287; R_total 0.3227 mΩ–0.3739 mΩ | DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.; 2-D planar sheet only: no 3-D barr… |
| 网格敏感度 | `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | VERIFIED | levels=2 | mesh_converged=是; refinement_effective=是; max_rel_change=0.00021572; tol=0.02; K_geom,total 1.1468–1.147 | DC conduction only (0 Hz), 2-D planar, single copper layer, isothermal; no skin/proximity/eddy-current AC cop… |

## 3. FEMM AC 探针

| 路径 | 状态 | 频率 | R_ac | R_dc | R_ac/R_dc | 解析对比 | 备注 |
|---|---|---|---|---|---|---|---|
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | VERIFIED | 100 kHz, 400 kHz | 100 kHz: 6.622 mΩ; 400 kHz: 12.78 mΩ | 3.448 mΩ | 1.9205 | 100khz rel_diff_femm_vs_dowell_m1=-0.18462; 400khz rel_diff_femm_vs_dowell_m1=-0.22532 | 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or … |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | VERIFIED | 100 kHz, 400 kHz | 100 kHz: 40.41 mΩ; 400 kHz: 50.31 mΩ | 34.48 mΩ | 1.172 | baseline_width_mm=10 | — |

## 4. PLECS 实时仿真与模型结构

| 路径 | 状态 | 类型 | 执行/校验 | 模型/版本 | 说明 |
|---|---|---|---|---|---|
| `artifacts/plecs_live/probe_summary.json` | UNVERIFIED | 实时仿真 | exec=否 / verified=否/未全通过 | — | 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED, TIMEOUT, enabled; 执行标志为 fals… |
| `artifacts/plecs_llc16k_structure.json` | UNVERIFIED | 模型结构 | 非仿真结果 | LLC16K | PLECS 模型结构/只读解析信息，非实时仿真求解结果（不作为求解成功证据） |

## 5. 数据集 / 文献 / 其它文档

| 类别 | 路径 | 状态 | 记录数/标题 | 溯源/摘要 | 备注 |
|---|---|---|---|---|---|
| 数据集 JSONL | `datasets/core_loss/steinmetz_parameters_v013.jsonl` | VERIFIED | records=41, nonempty=41 | provenance 41/41 (100.0%); fields=retrieved_at,source_type,source_url | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/curated_benchmark_points_v014.jsonl` | VERIFIED | records=10, nonempty=10 | provenance 10/10 (100.0%); fields=attachment_key,doi,pdf_sha256,retrieved_at,solver | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/oa_case_extracts_v013.jsonl` | VERIFIED | records=40, nonempty=40 | provenance 40/40 (100.0%); fields=doi,pdf_sha256,retrieved_at,source_type | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/openalex_planar_records_v013.jsonl` | VERIFIED | records=108, nonempty=108 | provenance 108/108 (100.0%); fields=doi,openalex_id,retrieved_at,source_api | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/zotero_numeric_extracts_v013.jsonl` | VERIFIED | records=496, nonempty=496 | provenance 496/496 (100.0%); fields=attachment_key,doi,pdf_sha256,retrieved_at,source_type | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSON | `datasets/external/mas_examples/copper_wire_material.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mas_examples/foil_0.02_0.0001.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mas_examples/planar_wire_schema.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mas_examples/rectangular_0.0014_0.004.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mkf_winding_loss_reference_v013.json` | VERIFIED | records=1, nonempty=1 | provenance 1/1 (100.0%); fields=generated_by,provenance,retrieved_at,source,source_type | JSON 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSON | `datasets/literature/openalex_planar_summary_v013.json` | VERIFIED | records=1, nonempty=1 | provenance 1/1 (100.0%); fields=doi,openalex_id,source_api | JSON 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 README | `datasets/README*` | NOT_FOUND | — | — | 未发现 README* |
| 数据集 manifest | `datasets/external/manifest_v013.json` | UNVERIFIED | — | keys=schema_version,manifest_id,generated_at,retrieved_at,internal,source_type | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 数据集 manifest | `datasets/literature/oa_case_manifest_v013.json` | UNVERIFIED | — | keys=schema_version,status,generated_at,retrieved_at,source_api,source_type | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 数据集 manifest | `datasets/literature/zotero_numeric_manifest_v013.json` | UNVERIFIED | — | keys=schema_version,artifact,generated_at,retrieved_at,tool,source | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 研究文档 v013 | `docs/research/core_loss_materials_v013.md` | UNVERIFIED | 软磁铁氧体 Steinmetz 参数核验报告（v013，2026-12-28） | 本报告记录为 `analytical/core_loss.py` 后续接入而收集、核验公开 Steinmetz 参数的过程、结果与边界。 配套产物： - 数据集：`datasets/core_loss/steinmet… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/github_maxwell3d_examples_v013.md` | UNVERIFIED | GitHub 上 PyAEDT 做 Maxwell 3D EddyCurrent 的实际脚本核对（v0.1.3） | - **调研日期**：2026-12-28（GitHub 元数据/文件为当日 UTC 快照；在线文档为当日读取） - **目标**：为 PM-DOS `M08_Maxwell3D` 的 Maxwell 实跑寻找并核对可… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_maxwell_benchmarks_v013.md` | UNVERIFIED | 公开文献检索：Maxwell 3D 涡流 / 平面变压器 AC 电阻 / 平面磁件端接损耗 / 过孔电流拥挤（v013） | - **调研日期**：2026-12-28（元数据与摘要快照为 UTC；主批 `2026-12-28T03:40:20Z`，补充批 `2026-12-28T03:44:42Z`，DOI 回查 `2026-12-28T0… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_oa_cases_v013.md` | UNVERIFIED | 开放获取文献数值片段摘录 V0.1.3（OA case extracts v013） | - **运行标识**：`retrieved_at = 2026-12-28T03:46:43+00:00`，`generated_at = 2026-12-28T03:47:24+00:00`（UTC，manifest… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_openalex_v013.md` | UNVERIFIED | OpenAlex 平面变压器 / 平面磁件文献元数据采集（v013） | - **采集时间**：2026-12-28T03:42:14+00:00（UTC，`openalex_planar_summary_v013.json` 的 `generated_at`） - **数据源**：Open… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_zotero_data_v013.md` | UNVERIFIED | Zotero 本地 PDF 数值片段定向采集（v0.1.3） | - **日期 / 数据时间戳（UTC）**：2026-12-28，`2026-12-28T03:54:38Z` - **采集脚本**：`scripts/mine_zotero_numeric_data.py` - **… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/plecs_llc16k_structure_v013.md` | UNVERIFIED | LLC16K.plecs 只读结构/参数提取（v013） | 日期：2026-12-28　schema：`plecs_llc16k_structure_v013` ／ 项 ／ 值 ／ ／---／---／ ／ 模型（只读，仓库外） ／ `C:\Users\19863\Desktop… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 其它产物 | `artifacts/pelec*` | NOT_FOUND | — | — | 未发现额外的 pelec*/plecs* 产物（artifacts/plecs_live 与 artifacts/plecs_llc16k_structure.json 已单独扫描） |

## 6. 未验证 / 缺失清单

### UNVERIFIED (24)

- `artifacts/maxwell_v012/ac_crosscheck_femm2d.json` — 缺少明确 solved/is_solved=true 证据; FEMM 2-D planar extrusion has no 3-D end faces, terminals or lead effects; the Maxwell 3-D block has 1 A current terminals on both 20 mm end faces, so an exact match is not expect…; FEMM air box is 30 x 20 mm with A=0 outer boundary; Maxwell air region pads are 6 mm i…
- `artifacts/maxwell_v012/exploratory_failures.json` — 缺少明确 solved/is_solved=true 证据; 失败/错误字段: failures 非空(2); 缺少有效 R_ac; 未记录清理信息
- `artifacts/maxwell_v012/maxwell_3d_block_eddy.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; Hardware remains NOT_RELEASED; no design release, fabri…
- `artifacts/maxwell_v012/maxwell_3d_block_eddy_coarse_100khz.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; Real 100 kHz solve completed with is_solved=True, but adaptive passes did NOT converge (8 passes, 306 tets total, 44 tets in copper) and only one frequency was solved without a sk…
- `artifacts/maxwell_v012/maxwell_3d_block_length40_control_100khz.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; Hardware remains NOT_RELEASED; no design release, fabri…
- `artifacts/maxwell_v012/maxwell_3d_block_thin_control_1p6mhz.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; Hardware remains NOT_RELEASED; no design release, fabri…
- `artifacts/maxwell_v012/session_cleanup_manifest.json` — 缺少明确 solved/is_solved=true 证据; 缺少有效 R_ac; 未记录清理信息
- `artifacts/validation/maxwell_validation_summary.json` — 缺少明确 solved/is_solved=true 证据; 未记录清理信息
- `artifacts/plecs_live/probe_summary.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED, TIMEOUT, enabled; 执行标志为 false: live_simulation_executed; verified 标志为 false: verified_live; 失败/错误字段: port_check.error=TimeoutError: timed out
- `artifacts/plecs_llc16k_structure.json` — PLECS 模型结构/只读解析信息，非实时仿真求解结果（不作为求解成功证据）
- `datasets/external/mas_examples/copper_wire_material.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/mas_examples/foil_0.02_0.0001.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/mas_examples/planar_wire_schema.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/mas_examples/rectangular_0.0014_0.004.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/manifest_v013.json` — 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证
- `datasets/literature/oa_case_manifest_v013.json` — 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证
- `datasets/literature/zotero_numeric_manifest_v013.json` — 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证
- `docs/research/core_loss_materials_v013.md` — 仅统计存在与标题/摘要，未逐条核验内容
- `docs/research/github_maxwell3d_examples_v013.md` — 仅统计存在与标题/摘要，未逐条核验内容
- `docs/research/literature_maxwell_benchmarks_v013.md` — 仅统计存在与标题/摘要，未逐条核验内容
- `docs/research/literature_oa_cases_v013.md` — 仅统计存在与标题/摘要，未逐条核验内容
- `docs/research/literature_openalex_v013.md` — 仅统计存在与标题/摘要，未逐条核验内容
- `docs/research/literature_zotero_data_v013.md` — 仅统计存在与标题/摘要，未逐条核验内容
- `docs/research/plecs_llc16k_structure_v013.md` — 仅统计存在与标题/摘要，未逐条核验内容

### NOT_FOUND (2)

- `datasets/README*` — 未发现 README*
- `artifacts/pelec*` — 未发现额外的 pelec*/plecs* 产物（artifacts/plecs_live 与 artifacts/plecs_llc16k_structure.json 已单独扫描）

## 7. 已验证指标列表

| 路径 | 指标 | 值 | 证据 |
|---|---|---|---|
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE; solved=True; cleanup_ok=True |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | r_ac_ohm | 0.5233 mΩ | status=VERIFIED_LIVE; solved=True; cleanup_ok=True |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | r_dc_ohm | 0.1379 mΩ | status=VERIFIED_LIVE; solved=True; cleanup_ok=True |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | r_ac_over_r_dc | 1.8969 | status=VERIFIED_LIVE; solved=True; cleanup_ok=True |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | r_ac_ohm@100 kHz | 0.00052328 | status=VERIFIED_LIVE; solved=True; cleanup_ok=True |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | r_ac_ohm@400 kHz | 0.0011539 | status=VERIFIED_LIVE; solved=True; cleanup_ok=True |
| `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | n_layouts | 12 | status=VERIFIED; verified=True |
| `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | sharing_factor_range | [1.2145, 1.5036] | status=VERIFIED; verified=True |
| `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | geometry_factor_total_range | [1.1468, 1.3287] | status=VERIFIED; verified=True |
| `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | geometry_factor_sheet_range | [1.1307, 1.2871] | status=VERIFIED; verified=True |
| `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | r_total_eff_ohm_range | 0.3227 mΩ–0.3739 mΩ | status=VERIFIED; verified=True |
| `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | p_total_w_range | [0.00032268, 0.00037385] | status=VERIFIED; verified=True |
| `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | n_levels | 2 | status=VERIFIED; mesh_converged=True |
| `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | max_relative_change | 0.00021572 | status=VERIFIED; mesh_converged=True |
| `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | tolerance | 0.02 | status=VERIFIED; mesh_converged=True |
| `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | mesh_converged | true | status=VERIFIED; mesh_converged=True |
| `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | sharing_factor_range | [1.2145, 1.2147] | status=VERIFIED; mesh_converged=True |
| `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | geometry_factor_total_range | [1.1468, 1.147] | status=VERIFIED; mesh_converged=True |
| `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | r_total_eff_ohm_range | 0.3227 mΩ–0.3227 mΩ | status=VERIFIED; mesh_converged=True |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | frequencies_hz | 0 Hz, 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | r_ac_ohm | 6.622 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | r_dc_ohm | 3.448 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | r_ac_over_r_dc | 1.9205 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | r_ac_ohm@100 kHz | 0.0066219 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | r_ac_ohm@400 kHz | 0.01278 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | fine_nodes | 32734 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | fine_elements | 65219 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | coarse_nodes | 15781 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_ohm | 40.41 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_dc_ohm | 34.48 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_over_r_dc | 1.172 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_ohm@100 kHz | 0.040412 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_ohm@400 kHz | 0.050312 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | record_count | 41 | records=41; nonempty=41; provenance=41 |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | nonempty_records | 41 | records=41; nonempty=41; provenance=41 |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | provenance_records | 41 | records=41; nonempty=41; provenance=41 |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | provenance_ratio | 1 | records=41; nonempty=41; provenance=41 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | record_count | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | nonempty_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | provenance_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | provenance_ratio | 1 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/oa_case_extracts_v013.jsonl` | record_count | 40 | records=40; nonempty=40; provenance=40 |
| `datasets/literature/oa_case_extracts_v013.jsonl` | nonempty_records | 40 | records=40; nonempty=40; provenance=40 |
| `datasets/literature/oa_case_extracts_v013.jsonl` | provenance_records | 40 | records=40; nonempty=40; provenance=40 |
| `datasets/literature/oa_case_extracts_v013.jsonl` | provenance_ratio | 1 | records=40; nonempty=40; provenance=40 |
| `datasets/literature/openalex_planar_records_v013.jsonl` | record_count | 108 | records=108; nonempty=108; provenance=108 |
| `datasets/literature/openalex_planar_records_v013.jsonl` | nonempty_records | 108 | records=108; nonempty=108; provenance=108 |
| `datasets/literature/openalex_planar_records_v013.jsonl` | provenance_records | 108 | records=108; nonempty=108; provenance=108 |
| `datasets/literature/openalex_planar_records_v013.jsonl` | provenance_ratio | 1 | records=108; nonempty=108; provenance=108 |
| `datasets/literature/zotero_numeric_extracts_v013.jsonl` | record_count | 496 | records=496; nonempty=496; provenance=496 |
| `datasets/literature/zotero_numeric_extracts_v013.jsonl` | nonempty_records | 496 | records=496; nonempty=496; provenance=496 |
| `datasets/literature/zotero_numeric_extracts_v013.jsonl` | provenance_records | 496 | records=496; nonempty=496; provenance=496 |
| `datasets/literature/zotero_numeric_extracts_v013.jsonl` | provenance_ratio | 1 | records=496; nonempty=496; provenance=496 |
| `datasets/external/mkf_winding_loss_reference_v013.json` | record_count | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/mkf_winding_loss_reference_v013.json` | nonempty_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/mkf_winding_loss_reference_v013.json` | provenance_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/mkf_winding_loss_reference_v013.json` | provenance_ratio | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | record_count | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | nonempty_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | provenance_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | provenance_ratio | 1 | records=1; nonempty=1; provenance=1 |
