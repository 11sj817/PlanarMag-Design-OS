# AC 损耗跨模型比较（v015）：FEMM 2-D / Maxwell 3-D / 1-D 参考

- 状态：`VERIFIED` — 4 geometry-matched FEMM-vs-Maxwell point(s) recomputed from saved inputs; all gating recomputation/consistency checks passed
- 硬件状态：`NOT_RELEASED`；记录类型：`auxiliary_cross_model_comparison`
- 生成时间（UTC）：`2026-12-28T12:50:39+00:00`
- 同几何匹配对照点：**4**；不可直接比较的配对数：**50**（全部 `comparable=False`，不进入匹配统计）
- 方法：只读取已有 JSON 结果（未运行 FEMM/AEDT）；所有 1-D 数值由 `planarmag.analytical.eddy` 与 `planarmag.solvers.dowell.engine` 函数按几何/频率/电阻率重算，源 JSON 中的 1-D 数值仅用于一致性复核。

## 1. 输入文件与可选新数据

| 输入 | 状态 | 路径 | 大小 (B) | SHA-256（前 16 位） | 源文档状态 |
|---|---|---|---:|---|---|
| `femm_ac_probe` | `AVAILABLE` | `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | 23031 | `17efe17738faa02c` | VERIFIED_LIVE_AC |
| `foil_scan_v014` | `AVAILABLE` | `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | 71102 | `ca05cc9b0c9c090f` | VERIFIED_LIVE_AC |
| `maxwell_block_3d` | `AVAILABLE` | `artifacts/maxwell_v012/maxwell_3d_block_eddy.json` | 38733 | `2ce11a92068ef5bd` | UNVERIFIED_LIVE |
| `maxwell_two_foils_3d` | `AVAILABLE` | `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | 36765 | `b2dadf4af33ccf29` | VERIFIED_LIVE |
| `ac_crosscheck_femm2d` | `AVAILABLE` | `artifacts/maxwell_v012/ac_crosscheck_femm2d.json` | 48160 | `820f2e68dd087883` | CROSSCHECK_COMPLETE |
| `two_foil_proximity_v015` (可选) | `AVAILABLE` | `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | 79924 | `55a31500be7fa3d7` | femm_2d_ac_two_foil_proximity_vs_maxwell_3d_and_1d；records=cases:6 |
| `mesh_convergence_v015` (可选) | `AVAILABLE` | `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | 52240 | `0a8d3a0ff35f8331` | multi_level_copper_mesh_convergence_femm_2d_planar_ac_magnetics_single_foil；records=cases:2 |
| `multilayer_scan_v015` (可选) | `AVAILABLE` | `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | 111471 | `424c9586b2006483` | bounded_scan_femm_2d_planar_ac_magnetics_multilayer_foil_proximity；records=cases:6 |
| `airbox_sensitivity_v015` (可选) | `AVAILABLE` | `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | 72985 | `00697478b9e7d21e` | compact_airbox_sensitivity_femm_2d_planar_ac_magnetics_single_foil；records=cases:4 |
| `maxwell_via3d_validation` (可选) | `AVAILABLE` | `artifacts/maxwell_via3d_validation` | — | `—` | files=2 |

- 可选 v015 数据缺失项（`NOT_AVAILABLE`，不报错）：无
- 可选文件存在时纳入登记与摘要；只有 `two_foil_proximity_v015.json` 含可配对的 FEMM 两箔-对-Maxwell 两箔数据，其余可选 FEMM 研究作为支撑证据摘要，不伪造跨模型对照点。

### 可选 v015 研究摘要

| 可选输入 | 状态 | 角色 / 纳入方式 |
|---|---|---|
| `two_foil_proximity_v015` | `VERIFIED_LIVE_AC_2D_TWO_FOIL` | canonical fine AC two-foil FEMM cases (5x0.5 mm foils, 0.2 mm gap, 20 mm depth) are paired against Maxwell 3-D two-foil rows in matched_comparisons; DC/coarse-mesh/depth-check/wide-box variants are excluded from pairing and kept for provenance |
| `mesh_convergence_v015` | `VERIFIED_LIVE_AC` | supporting optional FEMM v015 multi-level mesh-convergence study included as an evidence digest; it contains no Maxwell 3-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points |
| `multilayer_scan_v015` | `VERIFIED_LIVE_AC` | supporting optional FEMM v015 multilayer proximity scan included as an evidence digest; it contains no Maxwell 3-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points |
| `airbox_sensitivity_v015` | `VERIFIED_LIVE_AC` | supporting optional FEMM v015 air-box sensitivity study included as an evidence digest; it contains no Maxwell 3-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points |
| `maxwell_via3d_validation` | `AVAILABLE` | optional directory of Maxwell via-validation records; compact document summaries recorded when present; contains no FEMM 2-D rows, so it adds no geometry-matched FEMM-vs-Maxwell points |

- `two_foil_proximity_v015`：规范细网格 AC 算例纳入 2 个（ac_100khz_fine, ac_400khz_fine）；排除变体 dc_0hz_fine(dc_anchor_case), ac_400khz_coarse(coarse_mesh_variant), ac_400khz_depth1m_fine(depth_check_variant), ac_400khz_widebox_fine(wide_box_variant)；源记录校验全部通过：True。
- `mesh_convergence_v015`（`VERIFIED_LIVE_AC`）：cases_converged=2.0; all_cases_converged=True; all_cases_mesh_refinement_effective=True; max_finest_two_abs_rel_change=0.002600884353433243; by_case.w10mm_t0p5mm_f400khz.converged=True。
- `multilayer_scan_v015`（`VERIFIED_LIVE_AC`）：cases_recorded=6.0; cases_solved=6.0; cases_passed_checks=6.0。
- `airbox_sensitivity_v015`（`VERIFIED_LIVE_AC`）：solves_solved=12.0。
- `maxwell_via3d_validation`（`AVAILABLE`，文件数 2）：via3d_validation_summary.json（document_status=FAILED, verified_live=False, campaign_complete=True, is_solver_result=True）；不含 FEMM 2-D 行，不新增匹配对照点。

## 2. 同几何可比较：FEMM vs Maxwell（几何/拓扑/材料/激励匹配）

| 对照组 | f (kHz) | FEMM 来源 / case | Maxwell case | R_ac/R_dc FEMM | R_ac/R_dc Maxwell | FEMM vs Maxwell | R_ac FEMM (Ω) | R_ac Maxwell (Ω) | R_ac 相对差 | 双面 1-D | 单面 Dowell m=1 | FEMM vs 双面 1-D | Maxwell vs 双面 1-D | FEMM vs Dowell | Maxwell vs Dowell |
|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A 单箔-单铜板 | 100 | `ac_crosscheck_femm2d` / `w5_d20_ac_100khz_fine` | `maxwell_block_f100khz` | 1.7628 | 1.6933 | +4.11% | 0.000243149 | 0.000233561 | +4.11% | 1.1689 | 2.3552 | +50.81% | +44.86% | -25.15% | -28.10% |
| A 单箔-单铜板 | 400 | `ac_crosscheck_femm2d` / `w5_d20_ac_400khz_fine` | `maxwell_block_f400khz` | 3.3494 | 3.3372 | +0.37% | 0.000461987 | 0.000460298 | +0.37% | 2.3552 | 4.7844 | +42.21% | +41.69% | -29.99% | -30.25% |
| B 双箔-双箔 | 100 | `two_foil_proximity_v015` / `ac_100khz_fine` | `maxwell_two_foils_f100khz` | 1.9250 | 1.8969 | +1.48% | 0.0002655 | 0.00026164 | +1.48% | 1.1690 | 2.3553 | +64.68% | +62.27% | -18.27% | -19.46% |
| B 双箔-双箔 | 400 | `two_foil_proximity_v015` / `ac_400khz_fine` | `maxwell_two_foils_f400khz` | 4.0158 | 4.1829 | -3.99% | 0.000553861 | 0.000576954 | -4.00% | 2.3553 | 4.7846 | +70.50% | +77.59% | -16.07% | -12.57% |

- A 单箔-单铜板：5 × 0.5 mm 截面、电流方向 20 mm、单箔孤立双面场、σ = 58 MS/m、峰值 1 A；FEMM 为 2-D 平面挤出，Maxwell 为 3-D 端面电流端子。
- B 双箔-双箔：两片 5 × 0.5 mm 箔、间隙 0.2 mm、电流方向 20 mm、反向峰值 1 A、单面耦合场；FEMM 用 58.00464 MS/m（ρ=1.724e-8 Ω·m），Maxwell 用 58 MS/m（差异 0.008%，R_dc 相对差 -0.008% 已计入）；Maxwell 每箔值按两片相同箔等损耗拆分（仅有总 SolidLoss），FEMM 每箔值取两镜像电路均值。
- 两组均为 2-D 挤出 vs 3-D 端面端子模型；R_ac/R_dc 为主指标，Ω 量纲 R_ac 仅在长度/电导率匹配下作次要对照（A 组两者均匹配；B 组电导率差 0.008%）。


### 匹配统计（仅统计 `comparable=True` 的点）

| 指标 | n | 最大绝对相对差 | 平均绝对相对差 | 有符号范围 | 最大点 |
|---|---:|---:|---:|---|---|
| FEMM vs Maxwell（R_ac/R_dc，主指标） | 4 | 4.11% | 2.49% | -3.99% … +4.11% | 100 kHz: w5_d20_ac_100khz_fine vs maxwell_block_f100khz |
| FEMM vs Maxwell（R_ac，Ω） | 4 | 4.11% | 2.49% | -4.00% … +4.11% | 100 kHz: w5_d20_ac_100khz_fine vs maxwell_block_f100khz |
| FEMM vs Maxwell（R_dc，Ω） | 4 | 0.01% | 0.00% | -0.01% … +0.00% | 100 kHz: ac_100khz_fine vs maxwell_two_foils_f100khz |
| FEMM vs 双面对称 1-D | 4 | 70.50% | 57.05% | +42.21% … +70.50% | 400 kHz: ac_400khz_fine vs maxwell_two_foils_f400khz |
| FEMM vs 单面 Dowell m=1 | 4 | 29.99% | 22.37% | -29.99% … -16.07% | 400 kHz: w5_d20_ac_400khz_fine vs maxwell_block_f400khz |
| Maxwell vs 双面对称 1-D | 4 | 77.59% | 56.60% | +41.69% … +77.59% | 400 kHz: ac_400khz_fine vs maxwell_two_foils_f400khz |
| Maxwell vs 单面 Dowell m=1 | 4 | 30.25% | 22.60% | -30.25% … -12.57% | 400 kHz: w5_d20_ac_400khz_fine vs maxwell_block_f400khz |

按对照组分项（R_ac/R_dc 主指标，其余指标同见上表与 JSON）：

| 对照组 | n | FEMM vs Maxwell 最大绝对相对差 | FEMM vs Maxwell 平均绝对相对差 | FEMM vs 双面 1-D 最大 | Maxwell vs 双面 1-D 最大 | FEMM vs Dowell 最大 | Maxwell vs Dowell 最大 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single_foil_vs_maxwell_single_block` | 2 | 4.11% | 2.24% | 50.81% | 44.86% | 29.99% | 30.25% |
| `two_coupled_foils_vs_maxwell_two_foils` | 2 | 3.99% | 2.74% | 70.50% | 77.59% | 18.27% | 19.46% |

- `single_foil_vs_maxwell_single_block` 说明：FEMM is a 2-D planar extrusion (no end faces/terminals); Maxwell is 3-D with current terminals on both 20 mm end faces. Identical cross-section, 20 mm current-direction length and 58 MS/m conductivity make R_dc and R_ac directly comparable in ohm; the residual gap is consistent with 3-D end/terminal and discretisation differences (not separately quantified here).
- `two_coupled_foils_vs_maxwell_two_foils` 说明：FEMM is a 2-D planar extrusion of two 5 x 0.5 mm foils with 0.2 mm gap and separate +1 A / -1 A peak series circuits; Maxwell is 3-D with 1 A peak current terminals per foil in opposite directions (+x/-x). Both have 20 mm current-direction length and opposite-current single-sided pair fields; the residual gap is consistent with 3-D end/terminal and discretisation differences (not separately quantified here).
- 其余注意事项（电导率/等损耗拆分/源记录状态）见 JSON `matched_comparisons[].caveats`；本比较不改写、不重评任何源求解器记录状态。

## 3. 不可直接比较（`comparable=False`，不计入匹配统计）

- 总数：50；全部 `comparable=False`：50 == 50；`excluded_from_matched_statistics=True`
- 按 Maxwell 模型：{"maxwell_block_3d": 25, "maxwell_two_foils_3d": 25}
- 按原因代码计数：{"width_mismatch": 32, "length_mismatch": 46, "thickness_mismatch": 24, "foil_count_mismatch": 27, "field_boundary_mismatch": 27, "gap_mismatch": 27}

| f (kHz) | FEMM（来源/case，截面×长度 mm） | Maxwell 模型/case | 关系类别 | 原因代码 |
|---:|---|---|---|---|
| 100 | `ac_crosscheck_femm2d` / `w10_d1000_ac_100khz_fine`，10×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 100 | `femm_ac_probe` / `ac_100khz_fine`，10×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w10mm_t0p1mm_f100khz`，10×0.1×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w10mm_t0p35mm_f100khz`，10×0.35×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w10mm_t0p5mm_f100khz`，10×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w20mm_t0p1mm_f100khz`，20×0.1×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w20mm_t0p35mm_f100khz`，20×0.35×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w20mm_t0p5mm_f100khz`，20×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w5mm_t0p1mm_f100khz`，5×0.1×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | thickness_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w5mm_t0p35mm_f100khz`，5×0.35×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_cross_section` | thickness_mismatch, length_mismatch |
| 100 | `foil_scan_v014` / `w5mm_t0p5mm_f100khz`，5×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f100khz` | `same_cross_section_different_length` | length_mismatch |
| 100 | `two_foil_proximity_v015` / `ac_100khz_fine`，5×0.5×20 | `maxwell_block_3d` / `maxwell_block_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, gap_mismatch |
| 400 | `ac_crosscheck_femm2d` / `w10_d1000_ac_400khz_fine`，10×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 400 | `ac_crosscheck_femm2d` / `w5_d1000_ac_400khz_fine`，5×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `same_cross_section_different_length` | length_mismatch |
| 400 | `femm_ac_probe` / `ac_400khz_fine`，10×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w10mm_t0p1mm_f400khz`，10×0.1×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w10mm_t0p35mm_f400khz`，10×0.35×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w10mm_t0p5mm_f400khz`，10×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w20mm_t0p1mm_f400khz`，20×0.1×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w20mm_t0p35mm_f400khz`，20×0.35×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, thickness_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w20mm_t0p5mm_f400khz`，20×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | width_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w5mm_t0p1mm_f400khz`，5×0.1×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | thickness_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w5mm_t0p35mm_f400khz`，5×0.35×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_cross_section` | thickness_mismatch, length_mismatch |
| 400 | `foil_scan_v014` / `w5mm_t0p5mm_f400khz`，5×0.5×1000 | `maxwell_block_3d` / `maxwell_block_f400khz` | `same_cross_section_different_length` | length_mismatch |
| 400 | `two_foil_proximity_v015` / `ac_400khz_fine`，5×0.5×20 | `maxwell_block_3d` / `maxwell_block_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, gap_mismatch |
| 100 | `ac_crosscheck_femm2d` / `w10_d1000_ac_100khz_fine`，10×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 100 | `ac_crosscheck_femm2d` / `w5_d20_ac_100khz_fine`，5×0.5×20 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, gap_mismatch |
| 100 | `femm_ac_probe` / `ac_100khz_fine`，10×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w10mm_t0p1mm_f100khz`，10×0.1×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w10mm_t0p35mm_f100khz`，10×0.35×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w10mm_t0p5mm_f100khz`，10×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w20mm_t0p1mm_f100khz`，20×0.1×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w20mm_t0p35mm_f100khz`，20×0.35×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w20mm_t0p5mm_f100khz`，20×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w5mm_t0p1mm_f100khz`，5×0.1×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w5mm_t0p35mm_f100khz`，5×0.35×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 100 | `foil_scan_v014` / `w5mm_t0p5mm_f100khz`，5×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f100khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, length_mismatch, gap_mismatch |
| 400 | `ac_crosscheck_femm2d` / `w10_d1000_ac_400khz_fine`，10×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 400 | `ac_crosscheck_femm2d` / `w5_d1000_ac_400khz_fine`，5×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, length_mismatch, gap_mismatch |
| 400 | `ac_crosscheck_femm2d` / `w5_d20_ac_400khz_fine`，5×0.5×20 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, gap_mismatch |
| 400 | `femm_ac_probe` / `ac_400khz_fine`，10×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w10mm_t0p1mm_f400khz`，10×0.1×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w10mm_t0p35mm_f400khz`，10×0.35×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w10mm_t0p5mm_f400khz`，10×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w20mm_t0p1mm_f400khz`，20×0.1×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w20mm_t0p35mm_f400khz`，20×0.35×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w20mm_t0p5mm_f400khz`，20×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, width_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w5mm_t0p1mm_f400khz`，5×0.1×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w5mm_t0p35mm_f400khz`，5×0.35×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, thickness_mismatch, length_mismatch, gap_mismatch |
| 400 | `foil_scan_v014` / `w5mm_t0p5mm_f400khz`，5×0.5×1000 | `maxwell_two_foils_3d` / `maxwell_two_foils_f400khz` | `different_topology_or_field_boundary` | foil_count_mismatch, field_boundary_mismatch, length_mismatch, gap_mismatch |

代表性不匹配原因（完整列表见 JSON `unmatched_comparisons`）：

- `femm_ac_probe:ac_100khz_fine__vs__maxwell_block_3d:maxwell_block_f100khz`：
  - width_mismatch: width 10 mm vs 5 mm
  - length_mismatch: current-direction length 1000 mm vs 20 mm
- `ac_crosscheck_femm2d:w5_d1000_ac_400khz_fine__vs__maxwell_block_3d:maxwell_block_f400khz`：
  - length_mismatch: current-direction length 1000 mm vs 20 mm
- `femm_ac_probe:ac_100khz_fine__vs__maxwell_two_foils_3d:maxwell_two_foils_f100khz`：
  - foil_count_mismatch: FEMM has 1 foil(s) (isolated_single_foil_two_sided_field); Maxwell has 2 foil(s) (coupled_foil_pair_single_sided_field, gap 0.2 mm)
  - field_boundary_mismatch: FEMM field boundary 'isolated_single_foil_two_sided_field' vs Maxwell 'coupled_foil_pair_single_sided_field'
  - width_mismatch: width 10 mm vs 5 mm
  - length_mismatch: current-direction length 1000 mm vs 20 mm
  - gap_mismatch: gap n/a vs 0.2 mm
- `foil_scan_v014:w5mm_t0p5mm_f100khz__vs__maxwell_two_foils_3d:maxwell_two_foils_f100khz`：
  - foil_count_mismatch: FEMM has 1 foil(s) (isolated_single_foil_two_sided_field); Maxwell has 2 foil(s) (coupled_foil_pair_single_sided_field, gap 0.2 mm)
  - field_boundary_mismatch: FEMM field boundary 'isolated_single_foil_two_sided_field' vs Maxwell 'coupled_foil_pair_single_sided_field'
  - length_mismatch: current-direction length 1000 mm vs 20 mm
  - gap_mismatch: gap n/a vs 0.2 mm

未参与配对的模型点（无同频率 FEMM 对照）：
- `maxwell_block_3d`：maxwell_block_f1khz (1 kHz), maxwell_block_f10khz (10 kHz)

## 4. 1-D 适用范围与偏差范围（foil_scan 18 点）

定义：相对差 = (FEMM R_ac/R_dc − 1-D F_R) / 1-D F_R。双面对称 1-D 为 `Re[(z/2)coth(z/2)]`（由 `slab_ac_resistance_factor(t/2)` 重算），单面为 Dowell m=1 `Re[z coth(z)]`（由 `dowell_foil_factor(t, m=1)` 重算）。

- 相对双面对称 1-D 的偏差范围：**+17.17% … +91.58%**（最小 `w5mm_t0p1mm_f100khz`，最大 `w20mm_t0p35mm_f400khz`；平均绝对 57.21%）
- 相对单面 Dowell m=1 的偏差范围：**-29.83% … +58.36%**（最小 `w5mm_t0p5mm_f400khz`，最大 `w20mm_t0p1mm_f400khz`；平均绝对 23.49%）
- 落在 1-D 区间 [双面, 单面] 内的点数：**10/18**；落在区间外（1-D 区间不适用）：**8/18**
- 区间外算例：`w5mm_t0p1mm_f100khz`, `w5mm_t0p1mm_f400khz`, `w10mm_t0p1mm_f100khz`, `w10mm_t0p1mm_f400khz`, `w10mm_t0p35mm_f100khz`, `w20mm_t0p1mm_f100khz`, `w20mm_t0p1mm_f400khz`, `w20mm_t0p35mm_f100khz`
- 1-D applicability 失败范围（仅在区间外的 8 点上）：vs 双面 1-D +17.17% … +72.76%；vs 单面 Dowell m=1 +6.94% … +58.36%（说明：1-D 无限宽假设不适用，不是求解器失败）。

### 4.1 按宽度 / 厚度 / 频率分组的偏差范围

| 分组维度 | 取值 | n | vs 双面对称 1-D（min … max） | vs 单面 Dowell m=1（min … max） | 平均绝对（双面 / 单面） | 1-D 区间外点数 |
|---|---|---:|---|---|---|---:|
| 宽度 (mm) | 5 | 6 | +17.17% … +61.74% | -29.83% … +36.08% | 43.96% / 22.43% | 2 |
| 宽度 (mm) | 10 | 6 | +26.83% … +74.80% | -22.21% … +46.06% | 56.35% / 23.28% | 3 |
| 宽度 (mm) | 20 | 6 | +37.97% … +91.58% | -13.51% … +58.36% | 71.32% / 24.76% | 3 |
| 厚度 (mm) | 0.1 | 6 | +17.17% … +69.02% | +16.66% … +58.36% | 42.02% / 36.80% | 6 |
| 厚度 (mm) | 0.35 | 6 | +46.14% … +91.58% | -25.84% … +16.93% | 67.50% / 13.80% | 2 |
| 厚度 (mm) | 0.5 | 6 | +42.54% … +80.92% | -29.83% … -10.21% | 62.11% / 19.86% | 0 |
| 频率 (kHz) | 100 | 9 | +17.17% … +80.92% | -25.10% … +37.37% | 50.58% / 17.66% | 5 |
| 频率 (kHz) | 400 | 9 | +42.54% … +91.58% | -29.83% … +58.36% | 63.84% / 29.33% | 3 |

### 4.2 18 点明细

| case | w (mm) | t (mm) | f (kHz) | FEMM R_ac/R_dc | 双面 1-D | 单面 Dowell | FEMM vs 双面 | FEMM vs Dowell | 在 1-D 区间内 | 区间外方向 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `w5mm_t0p1mm_f100khz` | 5 | 0.1 | 100 | 1.1720 | 1.0003 | 1.0047 | +17.17% | +16.66% | False | above_one_sided_dowell_m1 |
| `w5mm_t0p1mm_f400khz` | 5 | 0.1 | 400 | 1.4592 | 1.0047 | 1.0723 | +45.24% | +36.08% | False | above_one_sided_dowell_m1 |
| `w5mm_t0p35mm_f100khz` | 5 | 0.35 | 100 | 1.5241 | 1.0429 | 1.5408 | +46.14% | -1.09% | True | — |
| `w5mm_t0p35mm_f400khz` | 5 | 0.35 | 400 | 2.4921 | 1.5408 | 3.3606 | +61.74% | -25.84% | True | — |
| `w5mm_t0p5mm_f100khz` | 5 | 0.5 | 100 | 1.7642 | 1.1690 | 2.3553 | +50.92% | -25.10% | True | — |
| `w5mm_t0p5mm_f400khz` | 5 | 0.5 | 400 | 3.3573 | 2.3553 | 4.7846 | +42.54% | -29.83% | True | — |
| `w10mm_t0p1mm_f100khz` | 10 | 0.1 | 100 | 1.2687 | 1.0003 | 1.0047 | +26.83% | +26.28% | False | above_one_sided_dowell_m1 |
| `w10mm_t0p1mm_f400khz` | 10 | 0.1 | 400 | 1.5662 | 1.0047 | 1.0723 | +55.89% | +46.06% | False | above_one_sided_dowell_m1 |
| `w10mm_t0p35mm_f100khz` | 10 | 0.35 | 100 | 1.6477 | 1.0429 | 1.5408 | +57.99% | +6.94% | False | above_one_sided_dowell_m1 |
| `w10mm_t0p35mm_f400khz` | 10 | 0.35 | 400 | 2.6934 | 1.5408 | 3.3606 | +74.80% | -19.85% | True | — |
| `w10mm_t0p5mm_f100khz` | 10 | 0.5 | 100 | 1.9238 | 1.1690 | 2.3553 | +64.57% | -18.32% | True | — |
| `w10mm_t0p5mm_f400khz` | 10 | 0.5 | 400 | 3.7217 | 2.3553 | 4.7846 | +58.01% | -22.21% | True | — |
| `w20mm_t0p1mm_f100khz` | 20 | 0.1 | 100 | 1.3801 | 1.0003 | 1.0047 | +37.97% | +37.37% | False | above_one_sided_dowell_m1 |
| `w20mm_t0p1mm_f400khz` | 20 | 0.1 | 400 | 1.6981 | 1.0047 | 1.0723 | +69.02% | +58.36% | False | above_one_sided_dowell_m1 |
| `w20mm_t0p35mm_f100khz` | 20 | 0.35 | 100 | 1.8017 | 1.0429 | 1.5408 | +72.76% | +16.93% | False | above_one_sided_dowell_m1 |
| `w20mm_t0p35mm_f400khz` | 20 | 0.35 | 400 | 2.9519 | 1.5408 | 3.3606 | +91.58% | -12.16% | True | — |
| `w20mm_t0p5mm_f100khz` | 20 | 0.5 | 100 | 2.1149 | 1.1690 | 2.3553 | +80.92% | -10.21% | True | — |
| `w20mm_t0p5mm_f400khz` | 20 | 0.5 | 400 | 4.1379 | 2.3553 | 4.7846 | +75.68% | -13.51% | True | — |

- 重算与源 JSON 一致性：R_ac/R_dc 最大差 0；双面 1-D 最大差 4.44e-16；Dowell 最大差 0；逐点相对差最大差 6.11e-16。

## 5. 一致性与重算校验

| 检查 | gating | 通过 | 数值 | 限值 | 说明 |
|---|---|---|---:|---:|---|
| `matched_comparisons_available` | True | True | 4.000e+00 | >= 1 | at least one geometry-matched FEMM-vs-Maxwell comparison point exists |
| `matched_values_finite` | True | True | True | True | all matched FEMM/Maxwell values and 1-D references are finite |
| `femm_r_ac_recomputed_from_circuit_v_over_i` | True | True | 0.000e+00 | 1e-09 | max |Re(V/I) - impedance.re_ohm| / R_ac over 7 probe/crosscheck cases |
| `maxwell_r_ac_recomputed_from_raw_solid_loss` | True | True | 0.000e+00 | 1e-09 | max |2*P_loss/I_peak^2 (per foil for two-foil model) - reported R_ac| / R_ac over 6 Maxwell points |
| `femm_r_dc_recomputed_matches_reported` | True | True | 0.000e+00 | 1e-09 | max |rho*depth/(w*t) - reported R_dc| / R_dc over 27 FEMM points |
| `two_foil_femm_r_ac_from_circuits_matches_reported` | True | True | 0.000e+00 | 1e-09 | max |mean_foils Re(V/I) - totals.r_ac_mean_per_foil_ohm| / R_ac over 2 canonical two-foil FEMM cases |
| `two_foil_femm_mirror_foil_asymmetry` | True | True | 2.256e-05 | 0.001 | max |R_foil1 - R_foil2| / R_ac_mean over canonical two-foil FEMM cases (mirror-symmetric foils) |
| `two_foil_proximity_source_validation_checks_passed` | False | True | True | True | source record 44 gating validation checks all passed (informational; source record not re-graded) |
| `one_d_recompute_matches_foil_scan_reported` | True | True | 6.106e-16 | 1e-11 | max abs diff recomputed vs saved foil_scan one_d values over 18 points |
| `one_d_recompute_matches_foil_scan_saved_summary` | True | True | 5.274e-16 | 1e-11 | recomputed overall ranges and bracket membership vs saved foil_scan summary.one_d_deviation |
| `one_d_symmetric_closed_form_vs_layer_solver` | True | True | 3.686e-14 | 1e-09 | max |slab_ac_resistance_factor(t/2) - dowell.engine.foil_layer_loss symmetric| over 18 foil scan points |
| `one_d_dowell_vs_eddy_slab_consistent` | True | True | 2.882e-16 | 1e-12 | max relative difference between analytical.eddy.slab_ac_resistance_factor(t) and dowell_foil_factor(t, m=1) |
| `required_inputs_unchanged` | True | True | True | True | SHA-256 of every required input JSON identical before/after this read-only comparison |
| `matched_diffs_reproduce_saved_crosscheck` | False | True | 0.000e+00 | 1e-09 | recomputed FEMM-vs-Maxwell relative differences vs saved ac_crosscheck_femm2d.json (informational) |
| `matched_one_d_reproduces_saved_crosscheck` | False | True | 2.220e-16 | 1e-11 | recomputed 1-D factors vs saved ac_crosscheck_femm2d.json one_d_references (informational) |
| `two_foil_matched_diffs_reproduce_saved_proximity_study` | False | True | 0.000e+00 | 1e-09 | recomputed two-foil FEMM-vs-Maxwell relative differences vs saved two_foil_proximity_v015.json maxwell_3d_comparison rows (informational) |
| `two_foil_one_d_reproduces_saved_proximity_study` | False | True | 4.441e-16 | 1e-11 | recomputed two-foil 1-D factors/deviations vs saved two_foil_proximity_v015.json one_d_reference (informational) |

## 6. 局限

- Simulation/analytical comparison only (L2/L3/L0-L1); no experimental (L4) validation is included. Hardware remains NOT_RELEASED.
- Matched comparison has 4 points in two families: (a) single isolated 5x0.5x20 mm foil, FEMM cross-check vs Maxwell single block; (b) two coupled 5x0.5x20 mm foils with 0.2 mm gap and opposite currents, FEMM two-foil proximity study vs Maxwell two-foil model (per-foil values, equal-loss split assumption on the Maxwell side). Non-canonical FEMM two-foil variants (DC, coarse mesh, depth 1 m, wide box) are excluded from matched pairing.
- Geometry-matched pairs use the strict rule in definitions.comparable_rule. Conductivity tolerance is 0.1% relative so the two-foil FEMM copper (58.00464 MS/m) is treated as the same copper as Maxwell 58 MS/m (0.008% difference; R_dc rel diff is reported).
- Foil-scan 5x0.5 mm points use a 1.0 m depth and 58.00464 MS/m conductivity vs the Maxwell block's 20 mm length and 58 MS/m, so they are excluded from matched statistics by the same-geometry rule even though the cross-section and dimensionless ratio are close.
- Even for matched points, FEMM is 2-D planar (no end faces/terminals) while Maxwell is 3-D with current terminals; residual differences are consistent with 3-D end/terminal and discretisation effects, not separately quantified here.
- 1-D slabs assume infinite width, uniform material and tangential field; 2-D finite-width edge crowding explains why FEMM foil-scan values often lie outside the 1-D bracket. Bracket membership is informational, not a pass/fail gate.
- The foil scan uses one fixed copper mesh (0.02 mm) and one fixed air box (30 x 20 mm); its points are not individually mesh-converged or air-box-swept in this comparison (separate optional v015 mesh/air-box studies exist only at selected points).
- Maxwell single-block record is UNVERIFIED_LIVE under its original 1-D postcheck; the two-foil record is VERIFIED_LIVE per its own 20% postcheck, which fails the validator's default 15% tolerance. This script does not overwrite or re-grade those statuses.
- R_ac values in ohm assume the stated effective current-direction length; R_ac/R_dc is the primary dimensionless metric.
- Optional v015 studies absent on disk are marked NOT_AVAILABLE and contribute no numbers to matched statistics; all registered optional paths were available in this run.

---
数据文件：`artifacts/validation/ac_model_comparison_v015.json`（本 Markdown 由 `scripts/compare_ac_models.py` 同步生成）。
