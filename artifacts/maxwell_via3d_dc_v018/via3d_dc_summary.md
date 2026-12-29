# Maxwell 3D 2via coupon 真实 DC Conduction 电阻锚点（V0.1.8）

- 生成时间（UTC）：2026-12-29T06:07:32.001955+00:00
- run_id：`v018_blocked_memory_gate`；campaign：`V0.1.8`
- **状态：`BLOCKED`** — Pre-flight BLOCKED before launching AEDT: available physical memory 4.177 GB < gate 5 GB
- `verified_live = false`；`is_solver_result = false`；`real_dc_conduction_solved = false`；`is_certified_rdc = false`（范围：`SIMPLIFIED_2VIA_COUPON_SINGLE_COARSE_MESH_ONLY_NOT_TRANSFORMER_NOT_MANUFACTURING_RELEASE`）；**硬件：`NOT_RELEASED`**
- 总耗时 1.17 s；预算 700 s（上限 700 s），`budget_respected = true`。
- 预检：PyAEDT `1.9.0`（1.9 可用=true）；AEDT 2026.1 可执行文件可用=true；可用物理内存 4.177 GB（门槛 5 GB，通过=false）；运行前残留进程 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；全部预检通过=false。

> 口径声明：这是 **Ansys Maxwell 3D DC Conduction（真实直流传导）** 在简化 2via 双层铜 coupon 单粗网格上的真实求解；`R_dc = P_ohmic / I^2`（I = 1 A）。不是完整变压器/绕组/PCB，未做多级网格收敛，不授权制造/绝缘/热/通电；硬件 `NOT_RELEASED`。

## 1. 结论速览

| 项目 | 结果 |
|---|---|
| 真实 DC Conduction 电阻 | 无有限结果（详见失败/阻塞证据） |
| 必需后验检查失败项 | required_dc_conduction_case_solved_and_postchecks_passed, r_dc_within_10pct_of_ladder_1d, r_dc_within_15pct_of_naive_1d, preflight_gates_passed |
| 独立只读校验 | `ARTIFACT_CONSISTENT`（70/70 项通过；只校验工件内部一致性，不认证超出 coupon 范围的结论） |

## 2. 求解器、实际 DC Conduction API/字段、模型与设置

- 求解器：AEDT 请求 `2026.1`，运行期 `—`；PyAEDT `—`；非图形 `true`；请求 `DC Conduction`，运行期 `solution_type = —`，`design_type = —`。
- 实际 API/字段（本机 PyAEDT 1.9.0 源码 + AEDT 2026 R1 自带 DC Conduction 示例 + Maxwell Help 只读核对）：构造 `Maxwell3d(solution_type='DC Conduction')` → `SolutionsMaxwell3D.DCConduction == 'DC Conduction'`；setup `create_setup(setup_type='DC Conduction')`，模板字段 `MaximumPasses/MinimumPasses/MinimumConvergedPasses/PercentError/PercentRefinement/...`（无 `Frequency`/sweep）；激励 `assign_current(Faces, Current='1A', 'Point out of terminal'=False)` + `assign_sink(Faces)`；无 `Region`（DC Conduction 示例明确一般不需要 Region，外表面默认自然/Neumann 边界）；未调用 `eddy_effects_on`。
- 几何签名 `e21f28471d34ce81e87df1cfc2720cd4f93990b6856f2dec404144ff46ff4377`；canonical/V0.1.4 几何签名 `e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815`；与 V0.1.4 几何匹配 = true。
- 几何：双层铜 0.012 × 0.003 × 3.5e-05 m（m 单位 SI；即 12×3×0.035 mm 双层）；2 via：成品孔 0.0003 m、镀层 2.5e-05 m、桶长 0.0016 m；统一铜体 `—`。
- 材料：`copper_via3d`，σ 设置 5.8e+07 S/m，回读 — S/m；模型单位回读 `—`。
- 网格：`Length_Copper` max edge — mm、max elements —；`MaximumPasses=—`、`MinimumPasses=—`、`MinimumConvergedPasses=—`、`PercentError=—`、`PercentRefinement=—`、`cores=2`；setup 回读 `{}`。
- 边界/激励：顶条 x-min 面 `I_in`（Current 1 A，`Point out of terminal` = `—`）；底条 x-min 面 `Sink_out`（Sink，0 V 参考）；面 ID `{}`；边界属性 `{}`；无 Region、无 eddy effects。

## 3. 实际求解证据（单次尝试）

| case | 状态 | analyze / is_solved | analyze 调用 | 运行期解类型 | 总单元 | 铜 tets | passes | Energy Error (%) | Delta Energy (%) | 求解耗时 (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| `dc_1a_coarse` | `BLOCKED_PREFLIGHT` | — / — | — | `—` | — | — | 0 | — | — | — |

- case 结果：`analyze_calls=None`，`analyze_returned=—`，`is_solved=—`，`solve_completed=—`，`runner_status=—`；`postchecks_passed=—`；失败后验 `[]`；`failure_reason=Pre-flight BLOCKED before launching AEDT: available physical memory 4.177 GB < gate 5 GB`。
- AEDT 消息尾部：None
- 收敛：`completed_passes=—` / `max_passes=—`；adaptive passes `None`；profile 收敛脚注 `—`；能量后验通过 `—`（Energy Error — %，Delta Energy — %，目标 ≤ — %，最终 total energy — J）。
- 后处理来源：`—` / `—`；候选 `[]`；交叉校验 `None`。
- 端电压：V = — V（来源 `—`，P/I 导出值 — V）；电流 I = — A（施加值）；功率 P_ohmic = — W；`R_dc = — Ω = — mΩ`。
- 进程/时间：pids_before `None`；pids_after `None`；killed `None`；leftover `None`；`process_cleanup_ok=—`；`desktop_released=—`；子进程退出码 `—`；timed_out `—`；timebox `—` s；最后 checkpoint `—`；内存 before/after `—`/`—` GB。
- 原始清理：`None`，None 文件 / None B（`removed=—`）。
- 未执行/未覆盖（`postchecks_not_performed`）：multi-level DC mesh convergence (second finer mesh level) - only one DC Conduction attempt allowed in V0.1.8; independent terminal-current surface integral ∫J·n dS over terminal faces (applied 1 A current is exact input); full transformer/winding/core/dielectric/thermal model or experimental (L4) validation; separate fine-mesh DC point (0.15 mm) and RMS/peak AC convention cross-check (not applicable to DC Conduction)

## 4. 与解析/一维参考及 V0.1.4/V0.1.7 对比

| 参考 | 值 (mΩ) | 口径/来源 |
|---|---|---|
| V0.1.8 真实 DC Conduction `R_dc = P/I²` | **—** | 本次真实 DC Conduction 求解，单粗网格 0.20 mm / 150k / cores=2 |
| V0.1.7 100 Hz EddyCurrent 准直流锚点 | 2.38699 | 只读旧 summary `UNVERIFIED_LIVE`，同几何/粗网格，EddyCurrent 非 DC |
| V0.1.7 可选 1 kHz | 2.38699 | 只读旧 summary |
| V0.1.4 100 kHz coarse | 2.41633 | 只读旧 summary `UNVERIFIED_LIVE`，同几何/0.20 mm 网格 |
| naive 1-D 分段参考 | 2.51081 | L0 尺度参考，非 DC 求解/非验收锚点 |
| 改进 1-D 梯形串并联参考 | 2.41788 | L0 合理性参考（±10% 作为合理性带），非验收锚点 |

说明：DC 是无频散稳态传导；100 Hz/100 kHz/400 kHz 的 EddyCurrent 结果包含（微小到显著的）涡流/邻近效应与不同网格/边界（Region）设置，因此 `R_dc` 略低于 V0.1.7 100 Hz / V0.1.4 100 kHz 是物理上预期的方向；1-D 参考只作量级/合理性检查。

## 5. 后验与锚点检查

| 检查 | 必需 | 通过 | 详情 |
|---|---|---|---|
| `required_dc_conduction_case_solved_and_postchecks_passed` | true | false | {"case_status": "BLOCKED_PREFLIGHT", "solved": false, "postchecks_passed": null, "failed_postchecks": [], "runtime_solution_type": null} |
| `r_dc_within_10pct_of_ladder_1d` | true | false | {"r_dc_mohm": null, "r_dc_ladder_1d_opt_mohm": 2.41787947062, "ratio": null, "band_relative": 0.1, "note": "plausibility band vs improved 1-D ladder reference, NOT a certification of transformer/manufacturing accuracy"} |
| `r_dc_within_15pct_of_naive_1d` | true | false | {"r_dc_mohm": null, "r_dc_naive_mohm": 2.51081026529, "ratio": null, "band_relative": 0.15, "note": "wide plausibility band vs naive 1-D segment reference"} |
| `ordering_r_dc_le_v017_100hz` | false | false | {"r_dc_mohm": null, "reference_mohm": null, "criterion": "R_dc <= reference (vs_v017_100hz)"} |
| `ordering_r_dc_le_v014_100khz` | false | false | {"r_dc_mohm": null, "reference_mohm": null, "criterion": "R_dc <= reference (vs_v014_100khz_coarse)"} |
| `total_budget_respected` | true | true | {"total_budget_s": 700.0, "elapsed_s": 1.17, "hard_budget_cap_s": 700.0} |
| `preflight_gates_passed` | true | false | {"pyaedt_1_9_available": true, "aedt_2026_1_available": true, "memory_gate_passed": false, "memory_available_gb": 4.177, "memory_gate_gb": 5.0, "no_residual_aedt_processes_before": true} |
| `raw_cleanup_complete` | true | true | {"attempted_case_count": 0, "solved_case_count": 0, "failed_case_count": 0, "not_run_case_count": 1, "executed_cases_with_cleanup": 0, "deleted_file_count": 0, "total_bytes_deleted": 0, "all_removed": true, "per_case": []} |
| `no_residual_aedt_processes` | true | true | {"process_names_checked": ["ansysedt.exe", "MAXWELLCOMENGINE.exe", "3dedy.exe", "3dedy"], "pids_before_run": {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": [], "3dedy.exe": [], "3dedy": []}, "pids_after_run": {"ansysedt.exe": [], "MAXWELLCOMENGINE.exe": [], "3dedy.exe": [], "3dedy": []}, "leftover_pid |
| `old_summaries_unchanged` | true | true | {"unchanged": true, "count": 8} |

## 6. 临时文件清理、无残留进程与旧 summary 只读证明

- 临时目录：`<TEMP>/v018_maxwell_dc_tmp`（唯一允许的临时工程/结果目录）；尝试 case 0 个，清理完成 `all_removed=true`；删除文件 **0** 个，共 **0 B**。逐文件相对路径/大小/SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。
- 进程检查名单：`['ansysedt.exe', 'MAXWELLCOMENGINE.exe', '3dedy.exe', '3dedy']`；运行前 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；运行后 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；遗留新进程 `{}`；`no_residual_aedt_processes=true`；`process_cleanup_ok=true`；`all_workdirs_removed=true`。
- 旧 summary 只读：`unchanged=true`；未并入旧 campaign（`merged_into_old_campaign_status=false`）；旧状态 V0.1.4 `UNVERIFIED_LIVE` / V0.1.7 `UNVERIFIED_LIVE`；主 DB/v003 未触碰（`main_db_touched=false`）。
  - `artifacts/maxwell_via3d/via3d_live_summary.json`：39391 B，SHA-256 `b10695c68e8b38a85c2ecf093f69d45db03688fe61a7e660ac3ab16db0d155b0`
  - `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`：134025 B，SHA-256 `e5c343dcf01f597d438552ea7f6b4ea199dce4b7d9f9171a693c727acab0a75f`
  - `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json`：121323 B，SHA-256 `45944431820d74f99cda8315db2eceb8fd5597762dd55c7b4206f99f6b83f18a`
  - `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`：141585 B，SHA-256 `47c023e6beee02a0c73149e57fa05d6f4477ce953162576f5b6045771cbef99e`
  - `artifacts/maxwell_via_anchor_plan_v016.json`：108907 B，SHA-256 `425297ef5930d4c9d48b2784de4c2a62adc2b2be5b093e559bde1af2b28529e4`
  - `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json`：135220 B，SHA-256 `78b4ffbeb3288278df7d22afbe19f07b6f13c203e49ef47929a0f2abf60a3f71`
  - `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.md`：12285 B，SHA-256 `2921536ac1118165f0571a4ca107d896a9d997144752417cf3a87407e467d04b`
  - `artifacts/validation/maxwell_via_validation_v016_summary.json`：22930 B，SHA-256 `d276001b6df03cf923aed53e365b71226ae500ff4573f0556ca54ddb081c9ab8`

## 7. 限制与状态边界

- Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; NOT a transformer, winding or full PCB stackup.
- Single coarse mesh (0.20 mm max edge inside copper, 150k max elements) identical to V0.1.4/V0.1.7 copper mesh; no multi-level mesh convergence was run (only one DC Conduction attempt allowed).
- DC Conduction model has no Region/eddy-effect boundary/sweep; outer copper faces use default natural/Neumann boundaries per AEDT 2026 R1 DC Conduction example/help.
- No capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or surface roughness.
- R_dc = P_ohmic / I^2 uses applied 1 A current and total Ohmic loss; independent terminal voltage is only available if the Fields Calculator Voltage expression is present on this build (otherwise V = P/I is derived). No independent terminal-current surface integral was probed.
- Only one DC Conduction solve was attempted; no retry and no separate fine-mesh DC point. Results are a simplified-coupon anchor only.
- Old V0.1.4/V0.1.5/V0.1.6/V0.1.7 artifacts are read-only and unchanged; this V0.1.8 DC anchor is not merged into their statuses or validators.
- Raw .aedt/.aedtresults/.fld files are deleted after per-file SHA-256/size manifests; only compact evidence remains in this JSON/MD summary.
- Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.

