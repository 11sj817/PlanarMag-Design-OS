# Maxwell 3D EddyCurrent 过孔/双层铜 coupon 实跑记录（via3d live）

- 生成时间（UTC）：2026-12-28T05:18:43.329422+00:00
- run_id：`20261228T051542Z_56228`
- **状态：`UNVERIFIED_LIVE`** — Real solve completed (analyze=True, is_solved=True, normal completion) with finite raw SolidLoss/R_ac. Status stays UNVERIFIED_LIVE: multi-level mesh convergence, terminal current/power balance and a via-specific low-frequency peak/RMS convention check were not performed.
- `verified_live = false`；`has_live_loss_result = true`；**硬件：`NOT_RELEASED`**
- 总耗时 181.18 s（timebox 900.0 s，timed_out=false）；求解耗时 131.82 s

> 范围：两层 12×3×0.035 mm 铜条 + 两个电镀过孔桶的**简化 coupon**，非变压器/绕组/完整 PCB 叠层；无捕获盘、反焊盘、介质损耗、磁芯、温升或表面粗糙度。状态最高 `UNVERIFIED_LIVE`，不是制造或绝缘放行。

## 1. 结论速览

| 项目 | 结果 |
|---|---|
| analyze / is_solved | true / true（调用 1 次，runner_status=UNVERIFIED_LIVE） |
| 正常结束消息 | true；错误消息数 0 |
| 网格/自适应 | 总单元 179101；top_copper tets 31085；自适应 pass 数 2；profile 收敛脚注 true |
| 100000 Hz | SolidLoss = **0.00120816 W**（raw `.sd`）；R_ac = **0.00241633 Ω**（峰值约定 2P/I²，I=1 A）；R_ac/R_dc_naive = 0.96237 |
| 必需后验检查失败项 | 无 |

## 2. 模型、材料与激励

- 求解器：AEDT 请求 `2026.1`，运行期 `aedt_version_id=2026.1`，PyAEDT `1.9.0`，非图形 `true`；运行期 `solution_type=AC Magnetic`（构造请求 `EddyCurrent`）。
- 铜：`copper_via3d`，σ 设置 5.8e+07 S/m，回读 5.8e+07 S/m。
- 叠层（mm）：底层 z∈[0, 0.035]，顶层 z∈[1.565, 1.6]，铜条 12×3×0.035，介质间隙 1.53。
- 过孔：layout `2via`，数量 2，中心 [[5.5, 0.0], [6.5, 0.0]] mm，成品孔径 0.3 mm，镀层 0.025 mm，外径 0.35 mm，桶长 1.6 mm。
- 区域 Region（live 覆写）：pad_type=`Absolute Offset`，pad_value_mm=`['0.0mm', '0.0mm', '6.0mm', '6.0mm', '6.0mm', '6.0mm']`（±X 为 0，使 x=0 两个端子面位于问题域边界），实测包围盒 `[0.0, -7.5, -6.0, 12.0, 7.5, 7.6]` mm。
- 联合导体对象：`top_copper`；unite 后对象 `['top_copper']`；region 后对象 `['top_copper', 'Region']`。
- 端子面 ID：`{'top_in': 10, 'bottom_out': 38}`；边界属性：`{'I_in': {'Faces': [10], 'Current': '1.0A', 'Phase': '0deg', 'IsSolid': True, 'Point out of terminal': False}, 'I_out': {'Faces': [38], 'Current': '1.0A', 'Phase': '0deg', 'IsSolid': True, 'Point out of terminal': True}}`（I_in 流入、I_out 流出，IsSolid=True）。
- 激励约定：配置字段 `current_rms_a`=1 A；实际 AEDT assign_current 幅值按**峰值相量**处理，SolidLoss 为时间平均，因此 `R_ac = 2·P_solid / I_peak²`。该约定由 block 基准 1 kHz 点验证，本轮 via 模型未做低频/RMS 复核。

## 3. 设置、求解证据与日志

- Setup `Setup_EC_via3d`，请求 `{'Frequency': '100kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`，回读 `{'Frequency': '100kHz', 'MaximumPasses': 12, 'MinimumPasses': 1, 'PercentError': 1.0}`；网格操作 `{'enabled': True, 'name': 'Length_Copper', 'assignment': ['top_copper'], 'inside_selection': True, 'maximum_length_m': 0.0002, 'maximum_elements': 150000}`。
- 进程：启动前 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': []}`；结束后 `{'ansysedt.exe': [], 'MAXWELLCOMENGINE.exe': []}`；清理终止 PID `[]`；遗留 `{}`；process_cleanup_ok=true；owned_aedt_pid=38264；desktop_released=true。
- 子进程退出码 `0`；最后 checkpoint 阶段 `child:runner_returned`；timeout_last_stage `—`。
- AEDT 消息：
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Verify conduction path: Conduction path validate success. (01:16:17 PM  Dec 28, 2026)`
  - `Project: pmdos_via3d_coupon, Design: via3d_coupon_EC (AC Magnetic), [info]  Normal completion of simulation on server: Local Machine. (01:18:25 PM  Dec 28, 2026)`

### 3.1 原始 `.sd` 与 PyAEDT 交叉核对

- `solver raw *.sd SolidLoss SL(<watts>); SI time-average watts`；results_root_exists=true
- 100000 Hz: raw SolidLoss = 0.00120816 W，来源 `['via3d_coupon_EC.results/DV57_SOL20_PD0_V0.sd']`
- PyAEDT 交叉核对：available=true，pyaedt_value=0.00120816，raw_w=0.00120816，raw/pyaedt=1，consistent=true。raw `.sd` 为权威瓦特值。
- 原始解析备注：['ignored .sd SolidLoss entry at unrequested frequency 1.0 Hz', 'ignored .sd SolidLoss entry at unrequested frequency 2.0 Hz']
- 索引损耗表条目（非请求频率，已排除出 R_ac）：2 条。

## 4. 网格与收敛

- 总单元：179101；各对象：`{'top_copper': {'num_tets': 31085, 'min_edge_length': 0.0430116, 'max_edge_length': 0.253156, 'rms_edge_length': 0.158448, 'min_tet_vol': 8.05054e-07, 'max_tet_vol': 0.000245914, 'mean_tet_vol': 8.32374e-05}, 'Region': {'num_tets': 148016, 'min_edge_length': 0.0549368, 'max_edge_length': 5.10055, 'rms_edge_length': 0.530059, 'min_tet_vol': 1.58906e-06, 'max_tet_vol': 4.38605, 'mean_tet_vol': 0.0165213}}`
- 自适应 pass：`[{'pass': 1, 'tetrahedra': 137227}, {'pass': 2, 'tetrahedra': 179101}]`
- profile 文件：`pmdos_via3d_coupon.aedtresults/via3d_coupon_EC.results/DV57_S18_V0.profile`；所有 profile：`['pmdos_via3d_coupon.aedtresults/via3d_coupon_EC.results/DV57_S18_V0.profile']`；收敛脚注 `true`；未收敛警告存在 `false`。
- 多级网格收敛研究：本次未执行（`mesh_convergence_study_performed=false`）。

## 5. 后验检查

| 检查 | 必需 | 通过 | 详情 |
|---|---|---|---|
| `solve_completed` | true | true | analyze_returned=True, setup.is_solved=True, solve_completed=True |
| `normal_completion_message` | true | true | AEDT messages contain 'Normal completion of simulation' with no [error]/execution-error entries |
| `adaptive_mesh_converged` | true | true | No 'Adaptive Passes did not converge' warning; profile has 'Adaptive Passes converged' and >=1 pass |
| `mesh_statistics_captured` | true | true | export_mesh_stats parsed total element count and top_copper tetrahedra |
| `raw_loss_points_complete` | true | true | Raw solver .sd SolidLoss SL(<W>) present, consistent and positive for every requested frequency |
| `r_ac_finite_positive` | true | true | Derived R_ac = 2*SolidLoss/I_peak^2 finite and positive |
| `pyaedt_sd_unit_crosscheck` | false | true | {"available": true, "pyaedt_value": 0.001208164069, "raw_w": 0.001208164069, "raw_over_pyaedt_ratio": 1.0, "relative_difference": 0.0, "consistent": true, "note": "PyAEDT value requested via get_expression_data(convert_to_SI=True); raw .sd SL(<W>) is authoritative. Ratio ~1 means PyAEDT cross-check agrees in W; ratio ~0.001 indicates a mW display value."} |
| `r_ac_sanity_vs_naive_dc` | false | true | Wide sanity band 0.5 <= R_ac/R_dc_naive <= 5; scale check only, NOT model validation |

- 未执行/未覆盖：multi-level mesh convergence (>=2 refinement levels); terminal current balance / power balance extraction; via-model low-frequency or DC point to re-confirm peak-vs-RMS amplitude convention
- R_dc 仅作尺度参考（非验证模型）：0.00251081 Ω；分量 `{'kind': 'naive_1d_series_parallel_segments_not_a_validated_via_model', 'mean_via_x_from_terminal_m': 0.006, 'strip_one_way_ohm': 0.0009852216748768474, 'strips_two_way_ohm': 0.001970443349753695, 'barrel_single_ohm': 0.001080733831074939, 'barrels_parallel_ohm': 0.0005403669155374695, 'r_dc_naive_total_ohm': 0.0025108102652911645, 'formula': 'R_dc_naive = 2*R_strip(mean_via_x) + R_barrel_perforation/n_vias; R_strip=L/(sigma*w*t); R_barrel=hbarrel/(sigma*pi*(r_out^2-r_in^2)). Ignores current spreading/crowding around vias and dead-end stubs, so it is a scale reference only.', 'skin_depth': [{'frequency_hz': 100000.0, 'skin_depth_m': 0.00020898067849388921, 'strip_thickness_over_skin_depth': 0.16747959788552141}]}`

## 6. 临时文件清理与进程确认

- 临时目录：`D:\Temp\19863\opencode\maxwell_via_live_tmp_20261228T051542Z_56228`；状态 `deleted_after_hash_manifest`；removed=true；文件数 40；总字节 268257419；error=—。
- 逐文件大小与 SHA-256 清单见 `via3d_live_summary.json` 的 `raw_cleanup.deleted_files`；结束后 `ansysedt.exe`/`MAXWELLCOMENGINE.exe` 遗留 `{}`。

## 7. 限制与状态边界

- Simplified coupon only: two copper strips + two plated via barrels; NOT a transformer, winding or PCB stackup.
- No capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or roughness.
- Status is UNVERIFIED_LIVE at most: no multi-level mesh convergence study and no terminal current/power balance.
- R_dc_naive is a 1-D series/parallel segment estimate that ignores current crowding/spreading around vias; it is a sanity reference only.
- Amplitude peak-vs-RMS convention is inherited from the separately validated block benchmark (no low-frequency via point in this run).
- Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.

