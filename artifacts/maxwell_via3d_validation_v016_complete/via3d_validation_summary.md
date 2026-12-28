# Maxwell 3D 2via 双层铜 coupon 验证数据集（V0.1.6）

- 生成时间（UTC）：2026-12-28T13:50:00.592235+00:00
- run_id：`v016_20261228_resume400kfine`；campaign_complete=true
- 续跑/合并（resume）：source=`artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json` SHA-256 `45944431820d74f99cda8315db2eceb8fd5597762dd55c7b4206f99f6b83f18a`；原 run_id=`v016_20261228_mem2`；复用 case `['400k_coarse', '100k_fine']`；本轮补跑 `['400k_fine', '100k_coarse_repro']`；原清理累计 {'deleted_file_count': 88, 'total_bytes_deleted': 723384279, 'all_removed': True}。
- 续跑耗时：本轮 277.13 s + 原始 774.67 s = 累计 1051.8 s
- **状态：`VERIFIED_LIVE_BENCHMARK`** — All required cases are real solved Maxwell 3D runs; energy posterior, two-level mesh convergence (<= 0.05 at 100 kHz and 400 kHz), positive 100->400 kHz trend, optional reproduction (if executed) and process/temp cleanup all passed. Coupon benchmark only; hardware NOT_RELEASED.
- `verified_live_benchmark = true`；`hardware_release_status = NOT_RELEASED`
- 总耗时 277.13 s；总预算 580 s；单 case timebox 配置 600 s；已执行 3 / 求解成功 3 / 失败 0 / 跳过 1

> 范围：两层 12×3×0.035 mm 铜条 + 两个电镀过孔桶的简化 coupon（非变压器/绕组/完整 PCB 叠层；无捕获盘、反焊盘、介质损耗、磁芯、温升或粗糙度）。铜电导率 58 MS/m，非图形 AEDT 2026.1 + PyAEDT 1.9.0；仅 coupon 基准验证，**硬件 NOT_RELEASED**。

## 1. 求解 case 结果

| case | f (kHz) | mesh | max_len (mm) | max_el | 状态 | analyze/is_solved | 总单元 | 铜 tets | passes | 末 pass Energy err / ΔErr | SolidLoss (W) | R_ac (mΩ) | R_ac/R_dc_naive | solve s | elapsed s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `400k_coarse` | 400 | coarse | 0.2 | 150000 | **SOLVED** | true/true | 179100 | 32172 | 2 | 0.045006% / 0.10474% | 0.001280657 | 2.561313 | 1.0201 | 144.77 | 205.34 |
| `100k_fine` | 100 | fine | 0.15 | 300000 | **SOLVED** | true/true | 303938 | 52799 | 2 | 0.018533% / 0.094785% | 0.001207842 | 2.415684 | 0.96211 | 370.42 | 411.57 |
| `400k_fine` | 400 | fine | 0.15 | 300000 | **SOLVED** | true/true | 303941 | 53110 | 2 | 0.025114% / 0.09704% | 0.001280653 | 2.561307 | 1.0201 | 227.63 | 275.05 |
| `100k_coarse_repro` | 100 | coarse | 0.2 | 150000 | **SKIPPED_BUDGET** | —/— | — | — | 0 | — | — | — | — | — | — |

### `400k_coarse` (400.0 kHz, coarse, required=true)

- 网格设置：mesh_max_length=0.2 mm, mesh_max_elements=150000, operation=`Length_Copper` inside_selection=true; setup 请求 `{'Frequency': '400kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`，回读 `{'Frequency': '400kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`。
- analyze_returned=true；is_solved=true；solve_completed=true；runner_status=UNVERIFIED_LIVE；engine mesh geometry signature matches V0.1.4=true；child_cleanup_ok=true；timed_out=false。
- AEDT messages 尾部：
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success. (09:25:42 PM  Dec 28, 2026)`
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine. (09:28:04 PM  Dec 28, 2026)`
- profile adaptive passes：`[{'pass': 1, 'tetrahedra': 137227}, {'pass': 2, 'tetrahedra': 179100}]`；profile_converged_footnote=true
- 临时清理：`<TEMP>/maxwell_via_validation_tmp_v016_20261228_mem2_400k_coarse`；status=deleted_after_hash_manifest；removed=true；文件 41 个 / 268752471 bytes；逐文件 SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。

### `100k_fine` (100.0 kHz, fine, required=true)

- 网格设置：mesh_max_length=0.15 mm, mesh_max_elements=300000, operation=`Length_Copper` inside_selection=true; setup 请求 `{'Frequency': '100kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`，回读 `{'Frequency': '100kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`。
- analyze_returned=true；is_solved=true；solve_completed=true；runner_status=UNVERIFIED_LIVE；engine mesh geometry signature matches V0.1.4=true；child_cleanup_ok=true；timed_out=false。
- AEDT messages 尾部：
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success. (09:28:56 PM  Dec 28, 2026)`
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine. (09:35:02 PM  Dec 28, 2026)`
- profile adaptive passes：`[{'pass': 1, 'tetrahedra': 232884}, {'pass': 2, 'tetrahedra': 303938}]`；profile_converged_footnote=true
- 临时清理：`<TEMP>/maxwell_via_validation_tmp_v016_20261228_mem2_100k_fine`；status=deleted_after_hash_manifest；removed=true；文件 41 个 / 454602006 bytes；逐文件 SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。

### `400k_fine` (400.0 kHz, fine, required=true)

- 网格设置：mesh_max_length=0.15 mm, mesh_max_elements=300000, operation=`Length_Copper` inside_selection=true; setup 请求 `{'Frequency': '400kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`，回读 `{'Frequency': '400kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`。
- analyze_returned=true；is_solved=true；solve_completed=true；runner_status=UNVERIFIED_LIVE；engine mesh geometry signature matches V0.1.4=true；child_cleanup_ok=true；timed_out=false。
- AEDT messages 尾部：
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success. (09:45:57 PM  Dec 28, 2026)`
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine. (09:49:42 PM  Dec 28, 2026)`
- profile adaptive passes：`[{'pass': 1, 'tetrahedra': 232884}, {'pass': 2, 'tetrahedra': 303941}]`；profile_converged_footnote=true
- 临时清理：`<TEMP>/maxwell_via_validation_tmp_v016_20261228_resume400kfine_400k_fine`；status=deleted_after_hash_manifest；removed=true；文件 41 个 / 454767850 bytes；逐文件 SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。

### `100k_coarse_repro` (100.0 kHz, coarse, required=false)

- 未执行：skipped: remaining budget 303.8 s - reserve 15 s = 288.8 s < gate 300 s

## 2. 网格收敛

- 判据：abs(R_ac_fine - R_ac_coarse)/R_ac_coarse <= 0.05 at 100 kHz and 400 kHz, with real mesh refinement；`all_passed=true`

| 频率 | 粗网格来源 | 粗 R_ac (mΩ) | 粗 总单元/铜 tets | 粗 max_len (mm) | 细网格来源 | 细 R_ac (mΩ) | 细 总单元/铜 tets | 细 max_len (mm) | 带符号变化 | 绝对相对变化 / 容差 | 网格增密 | 结果 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 100k | artifacts/maxwell_via3d/via3d_live_summary.json | 2.416328 | 179101 / 31085 | 0.2 | 100k_fine | 2.415684 | 303938 / 52799 | 0.15 | -2.666% | 0.00026662 / 0.05 | true | **PASS** |
| 400k | 400k_coarse | 2.561313 | 179100 / 32172 | 0.2 | 400k_fine | 2.561307 | 303941 / 53110 | 0.15 | -0.026% | 2.5667e-06 / 0.05 | true | **PASS** |

## 3. 频率趋势（100 kHz → 400 kHz）

- 判据：R_ac(400 kHz) > R_ac(100 kHz) for both coarse and fine mesh (positive skin/proximity trend)；`passed=true`；direction=`increasing`

| 网格档 | R_ac 100 kHz (mΩ) | R_ac 400 kHz (mΩ) | 比值 400k/100k | 相对变化 |
|---|---|---|---|---|
| coarse | 2.416328 | 2.561313 | 1.06 | +6.000% |
| fine | 2.415684 | 2.561307 | 1.06028 | +6.028% |

## 4. 对照 V0.1.4 100 kHz 结果与可复现性

- V0.1.4 只读参考：status=`UNVERIFIED_LIVE`，run_id=`20261228T051542Z_56228`，100000 Hz，mesh_max_length=0.2 mm / max_el=150000，SolidLoss=0.001208164 W，**R_ac=2.416328 mΩ**，总单元 179101 / 铜 tets 31085，energy err / ΔErr = 0.029817% / 0.10037%。
- 来源 `artifacts/maxwell_via3d/via3d_live_summary.json` SHA-256 `b10695c68e8b38a85c2ecf093f69d45db03688fe61a7e660ac3ab16db0d155b0`；几何签名匹配 V0.1.4：true。

| case | f (kHz) | max_len (mm) | R_ac (mΩ) | 相对 V0.1.4 | 同网格 | 说明 |
|---|---|---|---|---|---|---|
| `400k_coarse` | 400 | 0.2 | 2.561313 | +6.000% | true | same coarse mesh as V0.1.4 |
| `100k_fine` | 100 | 0.15 | 2.415684 | -0.027% | false | mesh differs from V0.1.4 (mesh-convergence comparison, not exact reproducibility) |
| `400k_fine` | 400 | 0.15 | 2.561307 | +6.000% | false | mesh differs from V0.1.4 (mesh-convergence comparison, not exact reproducibility) |

- 同几何同网格复现（`100k_coarse_repro`）未执行：skipped: remaining budget 303.8 s - reserve 15 s = 288.8 s < gate 300 s。Optional same-geometry/same-mesh 100 kHz reproduction was not executed (budget); exact reproducibility vs V0.1.4 is therefore not confirmed. The 100 kHz fine vs V0.1.4 coarse difference is reported as the mesh-change comparison.

## 5. 判据清单

| 判据 | 必需 | 通过 | 详情 |
|---|---|---|---|
| `reference_v014_valid` | true | true | V0.1.4 read-only 100 kHz coarse reference valid=True, R_ac=2.416328138 mOhm |
| `no_explicit_solver_errors` | true | true | cases with explicit solver error messages: [] |
| `required_cases_all_solved` | true | true | required=['400k_coarse', '100k_fine', '400k_fine'], missing=[], unsolved=[] |
| `required_case_postchecks_passed` | true | true | failed required postchecks: {} |
| `energy_posterior_all_passed` | true | true | final-pass Energy Error/Delta Energy <= PercentError for all required cases: {'400k_coarse': {'passed': True, 'energy_error_pct': 0.045006, 'delta_energy_pct': 0.10474, 'criterion': 'final adaptive pass Energy Error (%) <= 1 AND Delta Energy (%) <= 1', 'problems': []}, '100k_fine': {'passed': True, 'energy_error_pct': 0.018533, 'delta_energy_pct': 0.094785, 'criterion': 'final adaptive pass Energy Error (%) <= 1 AND Delta Energy (%) <= 1', 'problems': []}, '400k_fine': {'passed': True, 'energy_e |
| `mesh_refinement_real` | true | true | {"100k": {"coarse_total": 179101, "coarse_tets": 31085, "fine_total": 303938, "fine_tets": 52799, "coarse_max_len_mm": 0.2, "fine_max_len_mm": 0.15}, "400k": {"coarse_total": 179100, "coarse_tets": 32172, "fine_total": 303941, "fine_tets": 53110, "coarse_max_len_mm": 0.2, "fine_max_len_mm": 0.15}} |
| `mesh_convergence_100k` | true | true | {"abs_relative_change": 0.000266621072638462, "tolerance": 0.05, "problems": []} |
| `mesh_convergence_400k` | true | true | {"abs_relative_change": 2.5666518990685297e-06, "tolerance": 0.05, "problems": []} |
| `frequency_trend_positive` | true | true | {"coarse_ratio_400k_over_100k": 1.0600023224163604, "fine_ratio_400k_over_100k": 1.0602822953622757, "criterion": "R_ac(400 kHz) > R_ac(100 kHz) for both coarse and fine mesh (positive skin/proximity trend)"} |
| `reproducibility_100k_coarse` | false | true | optional 100k_coarse_repro not executed; not required for VERIFIED |
| `process_and_temp_cleanup` | true | true | {"problems": []} |

- `criteria.all_passed = true`；失败判据：无

## 6. 临时文件清理与进程确认

| case | workdir | 文件数 | 字节 | removed | status |
|---|---|---|---|---|---|
| `400k_coarse` | `<TEMP>/maxwell_via_validation_tmp_v016_20261228_mem2_400k_coarse` | 41 | 268752471 | true | deleted_after_hash_manifest |
| `100k_fine` | `<TEMP>/maxwell_via_validation_tmp_v016_20261228_mem2_100k_fine` | 41 | 454602006 | true | deleted_after_hash_manifest |
| `400k_fine` | `<TEMP>/maxwell_via_validation_tmp_v016_20261228_resume400kfine_400k_fine` | 41 | 454767850 | true | deleted_after_hash_manifest |

- 合计：文件 123 个，1178122327 bytes（1178.1 MB），all_removed=true；临时工程根 `<TEMP>`（D:\Temp\19863\opencode），结束后残留目录 `[]`。
- 进程快照：campaign 前 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': []}`；最终 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': []}`；新增终止 PID `[]`；遗留 `{}`；cleanup_ok=true，temp_cleanup_ok=true。
- 内存快照（物理内存 GB）：start=可用 4.990 GB / 总 15.788 GB；end=可用 6.197 GB / 总 15.788 GB；memory_gate_gb=5；stop_after_first_memory_failure=true。
  - `400k_coarse`：before=可用 4.222 GB / 总 15.788 GB；after=可用 5.078 GB / 总 15.788 GB
  - `100k_fine`：before=可用 5.096 GB / 总 15.788 GB；after=可用 5.861 GB / 总 15.788 GB
  - `400k_fine`：before=可用 4.990 GB / 总 15.788 GB；after=可用 6.202 GB / 总 15.788 GB

## 8. 限制与边界

- Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; NOT a transformer, winding or PCB stackup.
- No capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or surface roughness.
- Mesh convergence is checked with two mesh levels at 100 kHz and 400 kHz (coarse 0.20 mm + fine default 0.15 mm max edge inside copper), not a formal asymptotic multi-level grid study.
- R_ac uses the peak-phasor convention R_ac = 2*P_solid/I_peak^2 inherited from the separately validated block benchmark; no DC/low-frequency anchor on the via coupon itself.
- R_dc_naive is a 1-D series/parallel segment scale reference, not a validated via model.
- Terminal current balance / power balance extraction and field exports are not performed; the energy posterior is the adaptive-pass Energy Error/Delta Energy from convergence.prop.
- Raw .aedt/.aedtresults files are deleted after per-file SHA-256/size manifests; only compact key evidence is retained in the JSON/MD summary.
- The optional exact-mesh 100 kHz reproduction is only run when the total budget allows; 100 kHz fine vs V0.1.4 coarse is a mesh-change comparison, not exact reproducibility.
- Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.

