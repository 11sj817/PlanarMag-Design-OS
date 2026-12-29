# Maxwell 3D EddyCurrent 2via coupon 低频/准直流电阻锚点（V0.1.7）

- 生成时间（UTC）：2026-12-29T02:33:57.394174+00:00
- run_id：`v017_live_100hz`；campaign：`V0.1.7`
- **状态：`UNVERIFIED_LIVE`** — Real 100 Hz low-frequency EddyCurrent solve completed (analyze=True, is_solved=True, normal completion, raw SolidLoss=0.001193494496 W, R_ac=2.386989 mOhm) and matched the 1-D naive/ladder plausibility bands; R_ac(100 kHz, V0.1.4 coarse) >= R_ac(100 Hz). Status stays UNVERIFIED_LIVE: this is a quasi-DC low-frequency EddyCurrent anchor, NOT a DC Conduction solve, NOT a certified R_dc, with a single coarse mesh and no terminal KCL/power-balance extraction.
- `verified_live = false`；`is_solver_result = false`；`has_live_loss_result = true`；`is_certified_rdc = false`；**硬件：`NOT_RELEASED`**
- 总耗时 318.75 s；预算 700 s，`budget_respected = true`；求解器预算上限 700 s。

> 口径声明：100 Hz 低频 EddyCurrent 是**准直流锚点**，不是 DC Conduction 求解，也不是经过认证的 `R_dc`；没有多级低频网格收敛、端子 KCL/功率平衡或端电压提取。简单 coupon（两层 12×3×0.035 mm 铜条 + 2 个电镀过孔桶），不是完整变压器/绕组/PCB。

## 1. 结论速览

| 项目 | 结果 |
|---|---|
| 100 Hz 准直流锚点 | raw SolidLoss = **0.00119349 W**；`R_ac = 2P/I_peak^2` = **2.38699 mΩ**（I_peak = 1 A） |
| vs naive 1-D 分段参考 2.51081 mΩ | ratio 0.950685，相对差 -4.93153 %（5% 带内=true） |
| vs 改进 1-D 梯形/梯形串并联参考 2.41788 mΩ | ratio 0.987224，相对差 -1.27759 %（5% 带内=true） |
| vs V0.1.4 100 kHz coarse 2.41633 mΩ | ratio 0.987858，相对差 -1.2142 %；`R_ac(100k) >= R_ac(low)` = **true** |
| vs V0.1.6 100 kHz fine 2.41568 mΩ | ratio 0.988121，相对差 -1.18786 %；100k fine >= low = true |
| vs V0.1.6 400 kHz coarse 2.56131 mΩ | ratio 0.931939，相对差 -6.80606 % |
| vs V0.1.6 400 kHz fine 2.56131 mΩ | ratio 0.931942，相对差 -6.80582 % |
| 必需后验检查失败项 | 无 |
| 独立只读校验 | `ARTIFACT_CONSISTENT`（94/94 项通过；只校验工件内部一致性，不认证 R_dc） |

## 2. 求解器、模型与设置

- 求解器：AEDT 请求 `2026.1`，运行期 `2026.1`，PyAEDT `1.9.0`，非图形 `true`；请求 `EddyCurrent`，运行期 `solution_type = AC Magnetic`。
- 几何签名 `e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815`；与 V0.1.4 匹配 = true。
- 铜 `copper_via3d`：σ 设置 5.8e+07 S/m，回读 5.8e+07 S/m；结构 `TWO_LAYER_COPPER_STRIPS_WITH_VERTICAL_PLATED_VIA_BARRELS_COUPON_NOT_A_TRANSFORMER_NO_CAPTURE_PADS`。
- 网格：`Length_Copper` max edge 0.2 mm、max elements 150000；`MaximumPasses=12`，`MinimumPasses=1`，`PercentError=1.0`，`cores=2`。
- 激励：`current_rms_a` 配置字段 = 1 A（AEDT 数值按峰值相量处理），`R_ac = 2*P_solid/I_peak^2`。

## 3. 实际求解 case 与收敛证据

| case | 频率 (Hz) | 状态 | analyze / is_solved | 总单元 | 铜 tets | passes | Energy Error (%) | Delta Energy (%) | solve (s) | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|
| `100hz_coarse` | 100 | `SOLVED` | true / true | 179096 | 31085 | 2 | 0.028213 | 0.10068 | 141.87 | 通过 |
| `1khz_coarse_optional` | 1000 | `SOLVED` | true / true | 179096 | 31085 | 2 | 0.028214 | 0.10068 | 110.8 | 通过 |

- `100hz_coarse`：`analyze_calls=1`，`runner_status=UNVERIFIED_LIVE`，`solve_completed=true`；profile 收敛脚注 `true`；自适应 passes `[{'pass': 1, 'tetrahedra': 137227}, {'pass': 2, 'tetrahedra': 179096}]`。
  - AEDT 消息：['Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success. (10:29:16 AM  Dec 29, 2026)', 'Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine. (10:31:35 AM  Dec 29, 2026)']
  - 进程：pids_before `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；pids_after `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；killed `[]`；leftover `{}`；`process_cleanup_ok=true`；`desktop_released=true`；内存 before/after `6.03`/`5.964` GB。
  - 子进程退出码 `0`；timed_out `false`；timebox `600` s；最后 checkpoint `child:runner_returned`；raw 清理 `deleted_after_hash_manifest`，41 文件 / 268242286 B。
- `1khz_coarse_optional`：`analyze_calls=1`，`runner_status=UNVERIFIED_LIVE`，`solve_completed=true`；profile 收敛脚注 `true`；自适应 passes `[{'pass': 1, 'tetrahedra': 137227}, {'pass': 2, 'tetrahedra': 179096}]`。
  - AEDT 消息：['Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success. (10:32:01 AM  Dec 29, 2026)', 'Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine. (10:33:50 AM  Dec 29, 2026)']
  - 进程：pids_before `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；pids_after `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；killed `[]`；leftover `{}`；`process_cleanup_ok=true`；`desktop_released=true`；内存 before/after `6.104`/`6.089` GB。
  - 子进程退出码 `0`；timed_out `false`；timebox `505.956` s；最后 checkpoint `child:runner_returned`；raw 清理 `deleted_after_hash_manifest`，41 文件 / 268242493 B。

## 4. 与解析/一维参考及 100 kHz/400 kHz 对比

| 参考 | 值 (mΩ) | 来源/口径 |
|---|---|---|
| 100 Hz 低频 EddyCurrent 锚点 | **2.38699** | 本次 raw `.sd` SolidLoss，`2P/I_peak^2`，单粗网格 |
| V0.1.4 100 kHz coarse | 2.41633 | 只读旧 summary，同几何/同 0.20 mm 网格 |
| V0.1.6 100 kHz fine | 2.41568 | 只读旧 summary，0.15 mm 网格 |
| V0.1.6 400 kHz coarse/fine | 2.56131 / 2.56131 | 只读旧 summary |
| naive 1-D 分段参考 | 2.51081 | L0 尺度参考，非 DC 求解/非验收锚点 |
| 改进 1-D 梯形串并联参考 | 2.41788 | L0 合理性参考，非 DC 求解/非验收锚点 |

趋肤深度检查（L0，峰值/材料相同 σ=58 MS/m）：

| 频率 (Hz) | δ (mm) | 最厚铜 (mm) | t/δ |
|---|---|---|---|
| 100 | 6.60855 | 0.035 | 0.00529617 |
| 1000 | 2.08981 | 0.035 | 0.016748 |
| 100000 | 0.208981 | 0.035 | 0.16748 |
| 400000 | 0.10449 | 0.035 | 0.334959 |

- 可选 1 kHz 点：R_ac = 2.38699 mΩ；相对 100 Hz 变化 0.000152074 %（若 100 Hz 有值）；状态 `SOLVED`。

## 5. 锚点检查

| 检查 | 必需 | 通过 | 详情 |
|---|---|---|---|
| `required_100hz_lowfreq_solved` | true | true | {"case_status": "SOLVED", "solved": true, "postchecks_passed": true, "failed_postchecks": []} |
| `lowfreq_within_5pct_of_ladder_1d` | true | true | {"r_ac_lowfreq_mohm": 2.386988992, "r_dc_ladder_1d_opt_mohm": 2.4178794706187516, "ratio": 0.9872241445472686, "band_relative": 0.05, "note": "plausibility band vs improved 1-D ladder reference, NOT a DC certification"} |
| `lowfreq_within_5pct_of_naive_1d` | true | true | {"r_ac_lowfreq_mohm": 2.386988992, "r_dc_naive_mohm": 2.5108102652911644, "ratio": 0.9506847351220281, "band_relative": 0.05, "note": "plausibility band vs naive 1-D segment scale reference, NOT a DC certification"} |
| `r_ac_100khz_v014_coarse_ge_lowfreq` | true | true | {"r_ac_100khz_v014_coarse_mohm": 2.416328138, "r_ac_lowfreq_mohm": 2.386988992, "difference_mohm": 0.02933914599999987, "criterion": "R_ac(100 kHz, V0.1.4 coarse) >= R_ac(low frequency)"} |
| `r_ac_100khz_v016_fine_ge_lowfreq` | false | true | {"reference_r_ac_mohm": 2.415683894, "r_ac_lowfreq_mohm": 2.386988992} |
| `r_ac_400khz_v016_coarse_ge_lowfreq` | false | true | {"reference_r_ac_mohm": 2.561313438, "r_ac_lowfreq_mohm": 2.386988992} |
| `r_ac_400khz_v016_fine_ge_lowfreq` | false | true | {"reference_r_ac_mohm": 2.561306864, "r_ac_lowfreq_mohm": 2.386988992} |
| `optional_1khz_solved` | false | true | {"applicable": true, "case_status": "SOLVED", "reason": null} |
| `optional_1khz_within_5pct_of_ladder_1d` | false | true | {"optional_1khz_mohm": 2.3869926219999997, "r_dc_ladder_1d_opt_mohm": 2.4178794706187516} |
| `optional_1khz_ordered_100hz_le_1khz_le_100khz` | false | true | {"r_ac_100hz_mohm": 2.386988992, "r_ac_1khz_mohm": 2.3869926219999997, "r_ac_100khz_v014_mohm": 2.416328138} |
| `total_budget_respected` | true | true | {"total_budget_s": 700.0, "elapsed_s": 318.75, "hard_budget_cap_s": 700.0} |

- 未执行/未覆盖：real DC Conduction solve for a certified R_dc (V0.1.6 plan only; not executed); multi-level mesh convergence at 100 Hz / 1 kHz; terminal current balance (KCL), via current split and terminal voltage/power balance extraction; RMS-vs-peak excitation confirmation by an independent DC Conduction power comparison; separate fine-mesh low-frequency point (0.15 mm mesh)

## 6. 临时文件清理、无残留进程与旧 summary 只读证明

- 临时目录：`<TEMP>/maxwell_via_lowfreq_tmp_*`；尝试 case 2 个，全部清理 `all_removed=true`；删除文件 82 个，共 **536484779 B**。逐文件相对路径/大小/SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。
- 进程检查名单：`['ansysedt.exe', 'MAXWELLCOMENGINE.exe', '3dedy.exe', '3dedy']`；运行前 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；运行后 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': [], '3dedy.exe': [], '3dedy': []}`；遗留新进程 `{}`；`no_residual_aedt_processes=true`；`process_cleanup_ok=true`。
- 旧 summary 只读：`unchanged=true`；未并入旧 campaign（`merged_into_old_campaign_status=false`）；旧状态 V0.1.4 `UNVERIFIED_LIVE` / V0.1.6 `VERIFIED_LIVE_BENCHMARK` 保持只读。
  - `artifacts/maxwell_via3d/via3d_live_summary.json`：39391 B，SHA-256 `b10695c68e8b38a85c2ecf093f69d45db03688fe61a7e660ac3ab16db0d155b0`
  - `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`：134025 B，SHA-256 `e5c343dcf01f597d438552ea7f6b4ea199dce4b7d9f9171a693c727acab0a75f`
  - `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json`：121323 B，SHA-256 `45944431820d74f99cda8315db2eceb8fd5597762dd55c7b4206f99f6b83f18a`
  - `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`：141585 B，SHA-256 `47c023e6beee02a0c73149e57fa05d6f4477ce953162576f5b6045771cbef99e`
  - `artifacts/maxwell_via_anchor_plan_v016.json`：108907 B，SHA-256 `425297ef5930d4c9d48b2784de4c2a62adc2b2be5b093e559bde1af2b28529e4`

## 7. 限制与状态边界

- Low-frequency EddyCurrent at 100 Hz is a quasi-DC anchor only: it is NOT a DC Conduction solve and NOT a certified R_dc.
- At 100 Hz the skin depth is ~6.61 mm vs 0.035 mm copper thickness (t/delta ~0.0053); eddy/proximity effects are physically tiny but nonzero, and solver numerical rounding limits how small a frequency trend can be resolved.
- Single coarse mesh (0.20 mm max edge inside copper, 150k max elements) identical to V0.1.4; no multi-level mesh convergence at low frequency, so R_ac(100 Hz) inherits coarse-mesh discretization error.
- R_ac = 2*P_solid/I_peak^2 uses the peak-phasor convention; the low-frequency point is consistent with the 1-D DC-scale references (supports, does not prove) the convention. No DC Conduction solve, terminal voltage/KCL or power-balance extraction was performed.
- Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; no capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or surface roughness.
- Optional 1 kHz is attempted only if 100 Hz solved and remaining total budget/memory permit; it is never retried. A 100 Hz failure stops the run without retry.
- Old V0.1.4/V0.1.5/V0.1.6 summaries are read-only and unchanged; this V0.1.7 low-frequency anchor is not merged into the V0.1.6 campaign status.
- Raw .aedt/.aedtresults files are deleted after per-file SHA-256/size manifests; only compact evidence remains in this JSON/MD summary.
- Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.

