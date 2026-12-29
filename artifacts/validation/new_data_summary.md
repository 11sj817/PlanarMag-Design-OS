# 新产出数据汇总 (new_data_summary)

- 生成时间 (UTC): `2026-12-29T06:39:06+00:00`
- 统计: 共 116 项；VERIFIED 46；UNVERIFIED 68；NOT_FOUND 2（文件存在 114 项）
- 状态说明: `VERIFIED` 仅表示文件存在且其自身记录的真实求解/通过校验证据满足脚本核对规则；`UNVERIFIED` 表示存在但未求解/未通过校验/仅元数据/仅存在性；`NOT_FOUND` 表示缺失（`availability=NOT_AVAILABLE`）。任何阶段均为 `NOT_RELEASED`，不构成物理放行。
- 清理记录（artifact 自报，详见 §8）: 29 项；合计 889 文件 / 3528.384 MB（3528384203 B）；先前失败尝试另计 34 文件 / 198762617 B；all_records_ok=True

## 1. Maxwell 真实求解结果 (L3)

| 路径 | 状态 | 模型 | 频率 | R_ac | R_dc | 解析对比 | 真实求解/校验 | 清理 | 备注 |
|---|---|---|---|---|---|---|---|---|---|
| `artifacts/maxwell_v012/ac_crosscheck_femm2d.json` | UNVERIFIED | FEMM 2-D planar 10x0.5 mm isolated foil (depth 1 m, rho 1.724e-8 ohm*m, ac_probe default spec) | 0 Hz, 100 kHz, 400 kHz | 0.2431 mΩ | 0.1379 mΩ | r_dc_analytic_ohm=0.00013793; r_dc_analytic_ohm=0.0068966 | 求解未记录; 未通过/未验证 | 正常 | auxiliary_crosscheck_comparison (CROSSCHECK_COMPLETE): 辅助交叉核对记录，不改变 Maxwell 主记录或校验判定；无 solved 标志故保持 UNVERIFIED; 缺少明确 solved/is_solved=true 证据; FEMM 2-D planar extrusion has no 3-D end faces, terminal… |
| `artifacts/maxwell_v012/exploratory_failures.json` | UNVERIFIED | — | — | — | — | — | 求解未记录; 未通过/未验证 | 未记录 | 缺少明确 solved/is_solved=true 证据; 失败/错误字段: failures 非空(2); 缺少有效 R_ac; 未记录清理信息 |
| `artifacts/maxwell_v012/maxwell_3d_block_eddy.json` | UNVERIFIED | model_A_single_copper_block | 1 kHz, 10 kHz, 100 kHz, 400 kHz | 1 kHz: 0.1381 mΩ; 10 kHz: 0.148 mΩ; 100 kHz: 0.2336 mΩ; 400 kHz: 0.4603 mΩ | 0.1379 mΩ | max_err=44.859%; err 0.09646%@1 kHz~44.86%@100 kHz | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, … |
| `artifacts/maxwell_v012/maxwell_3d_block_eddy_coarse_100khz.json` | UNVERIFIED | model_A_single_copper_block | 1 Hz, 2 Hz, 3 Hz, 4 Hz, 5 Hz, 6 Hz, …+3 | 0.1545 mΩ | 0.1379 mΩ | analytic_isolated_ratio_error_pct=-4.1612; analytic_single_sided_ratio_error_pct=-52.434 | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; Real 100 kHz solve completed with is_solved=True, but adaptive passes did NOT converge (8 passes, 306 tets total, 44 tets in copper) and onl… |
| `artifacts/maxwell_v012/maxwell_3d_block_length40_control_100khz.json` | UNVERIFIED | model_A_single_copper_block | 100 kHz | 0.4624 mΩ | 0.2759 mΩ | max_err=43.391%; err 43.39%@100 kHz~43.39%@100 kHz | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, … |
| `artifacts/maxwell_v012/maxwell_3d_block_thin_control_1p6mhz.json` | UNVERIFIED | model_A_single_copper_block | 1.6 MHz | 1.168 mΩ | 0.6897 mΩ | max_err=57.911%; err 57.91%@1.6 MHz~57.91%@1.6 MHz | 已求解; 未通过/未验证 | 正常 | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, … |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | VERIFIED | model_B_two_parallel_foils | 100 kHz, 400 kHz | 100 kHz: 0.5233 mΩ; 400 kHz: 1.154 mΩ | 0.1379 mΩ | max_err=-12.571%; err -19.46%@100 kHz~-12.57%@400 kHz | 已求解; 校验通过 | 正常 | Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; Hardware remains NOT_RELEASED; no design release, fabrication or energization is implied. |
| `artifacts/maxwell_v012/session_cleanup_manifest.json` | UNVERIFIED | — | — | — | — | — | 求解未记录; 未通过/未验证 | 未记录 | 缺少明确 solved/is_solved=true 证据; 缺少有效 R_ac; 未记录清理信息 |
| `artifacts/validation/maxwell_validation_summary.json` | UNVERIFIED | — | 0.5 Hz, 1 kHz, 10 kHz, 100 kHz, 400 kHz, 1.6 MHz | 20 mΩ | 0.1379 mΩ | rho_ohm_m=1.7241e-08; mu_r=1 | 求解未记录; 未通过/未验证 | 未记录 | 缺少明确 solved/is_solved=true 证据; 未记录清理信息 |

## 1b. Maxwell 3D 2via 过孔（V0.1.4 单次求解 / V0.1.5 验证 campaign / 独立校验器）

| 路径 | 状态 | 声明状态 | 频率/网格 | 关键数值 | 清理/失败原因 | 备注 |
|---|---|---|---|---|---|---|
| `artifacts/maxwell_via3d/via3d_live_summary.json` | UNVERIFIED | UNVERIFIED_LIVE | 100 kHz | R_ac=2.416 mΩ; SolidLoss=0.00120816 W; R_ac/R_dc_naive=0.9624; elements=179101 (copper tets 31085), passes=2, mesh_conv_study=False | 40 文件 / 268.257 MB (ok=True); 进程清理 ok=True | 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 未完成后验: multi-level mesh convergence (>=2 refinement levels); terminal current balance / power balance extraction; via-model low-frequency or… |
| `artifacts/maxwell_via3d_validation/via3d_validation_summary.json` | UNVERIFIED | FAILED | 100/400 kHz coarse/fine | executed=4 / solved=1 / failed=3 / skipped=0; 100k_coarse_repro=SOLVED: R_ac=2.416328138 mΩ, Δrel=0.0, same_mesh=True; mesh_convergence.all_passed=False; freq_trend=not_confirmed_increasing (passed=F… | 89 文件 / 268.630 MB (ok=True); 失败: 400k_coarse: Process '3dedy' terminated …; 100k_fine: Process '3dedy' terminated …; 400k_fine: Memory allocation error. (0… | 状态为失败/未验证: FAILED; verified_live 非 true; 存在失败/未求解 case: 3/4; mesh_convergence.all_passed 非 true（无网格收敛）; frequency_trend 未通过 (not_confirmed_increasing); 已执行 4 例仅 1 例求解; 失败/未求解 case: 400k_coarse (40000… |
| `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json` | UNVERIFIED | UNVERIFIED_LIVE | 100/400 kHz coarse/fine | executed=3 / solved=2 / failed=1 / skipped=1; mesh_convergence.all_passed=False; freq_trend=not_confirmed_increasing (passed=False) | 88 文件 / 723.384 MB (ok=True); 失败: 400k_fine: runner FAILED at stage 'con… | 状态为失败/未验证: UNVERIFIED_LIVE; verified_live 非 true; 存在失败/未求解 case: 1/4; mesh_convergence.all_passed 非 true（无网格收敛）; frequency_trend 未通过 (not_confirmed_increasing); 已执行 3 例仅 2 例求解; 失败/未求解 case: 400k_fine… |
| `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` | VERIFIED | VERIFIED_LIVE_BENCHMARK | 100/400 kHz coarse/fine | executed=3 / solved=3 / failed=0 / skipped=1; mesh_convergence.all_passed=True; freq_trend=increasing (passed=True) | 123 文件 / 1178.122 MB (ok=True) | 可选 case 按预算跳过（允许）: 100k_coarse_repro (SKIPPED_BUDGET); 可选 100k_coarse_repro: status=None; R_ac=None mΩ; relative_difference=None; 清理: 123 文件 / 1178122327 B (all_removed=True)；进程清理 ok=True，无残留进程=True;… |
| `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json` | UNVERIFIED | UNVERIFIED_LIVE | 100/400 kHz coarse/fine | executed=None / solved=None / failed=None / skipped=None; mesh_convergence.all_passed=None; freq_trend=None (passed=None) | 82 文件 / 536.485 MB (ok=True) | 状态为失败/未验证: UNVERIFIED_LIVE; verified_live 非 true; campaign_complete 非 true; mesh_convergence.all_passed 非 true（无网格收敛）; frequency_trend 未通过 (None); 网格/频率收敛未完成：不得声称收敛（mesh_convergence.all_passed=False;… |
| `artifacts/validation/maxwell_via_validation_summary.json` | UNVERIFIED | FAILED | 独立校验器 | VERIFIED=0 / UNVERIFIED_LIVE=1 / FAILED=1 / total=2; problems=6; via3d_live_summary.json: UNVERIFIED_LIVE (points=1); via3d_validation_summary.json: FAILED (points=1) | via3d_live_summary.json: frequency_coverage UNVERIFIED: missing required frequency point(s) [400000.0] Hz for multi-frequency validation (observed: [100000.0] Hz; required: [100000.0, 400000.0] Hz); … | 独立校验器总体状态 FAILED（VERIFIED 0 / UNVERIFIED_LIVE 1 / FAILED 1 / total 2）; problems 非空(6): via3d_live_summary.json: frequency_coverage UNVERIFIED: missing required frequency point(s) [400000.0] Hz for mu… |
| `artifacts/validation/maxwell_via_validation_v016_summary.json` | VERIFIED | VERIFIED | 独立校验器 | VERIFIED=1 / UNVERIFIED_LIVE=0 / FAILED=0 / total=1; problems=0; via3d_validation_summary.json: VERIFIED (points=3) | — | via3d_validation_summary.json: VERIFIED (points=3) |

## 2. FEMM 耦合全布局 / 网格敏感度

| 类别 | 路径 | 状态 | 数量 | 关键指标 | 备注 |
|---|---|---|---|---|---|
| 耦合全布局 | `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | VERIFIED | layouts=12 (12/12 verified) | S 1.2145–1.5036; K_geom,total 1.1468–1.3287; R_total 0.3227 mΩ–0.3739 mΩ | DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.; 2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss, magnetic/core effects.; 限制: DC cond… |
| 网格敏感度 | `artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json` | VERIFIED | levels=2 | mesh_converged=是; refinement_effective=是; max_rel_change=0.00021572; tol=0.02; K_geom,total 1.1468–1.147 | DC conduction only (0 Hz), 2-D planar, single copper layer, isothermal; no skin/proximity/eddy-current AC copper loss.; 2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielect… |

## 3. FEMM AC 探针

| 路径 | 状态 | 频率 | R_ac | R_dc | R_ac/R_dc | 解析对比 | 备注 |
|---|---|---|---|---|---|---|---|
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | VERIFIED | 100 kHz, 400 kHz | 100 kHz: 6.622 mΩ; 400 kHz: 12.78 mΩ | 3.448 mΩ | 1.9205 | 100khz rel_diff_femm_vs_dowell_m1=-0.18462; 400khz rel_diff_femm_vs_dowell_m1=-0.22532 | 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.; No magnetic core, no neighbouring turns/layers, no explicit return conductor… |

### 3b. V0.1.4 / V0.1.5 / V0.1.6 FEMM AC 专项研究（补充）

| 路径 | 状态 | 研究 | 关键结果 | 校验/清理 | 备注 |
|---|---|---|---|---|---|
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | VERIFIED | V0.1.5 空气盒敏感性 | 12/12 solves; 最大\|ΔR_ac\| 60×40=0.771%, 80×50=0.859%; width_trend_robust=True; standard_vs_v014_max_diff=0.0 | 清理 24 文件 / 58.469 MB (ok=True) | 清理: 24 文件 / 58469068 B; 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects. |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | VERIFIED | V0.1.7 1 MHz 3 档网格收敛 | cases solved 12/12 (checks passed 12) | 清理 24 文件 / 72.815 MB (ok=True) | 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads, core or end effects.; No magnetic core, no neighbouring turns/layers and no explicit return … |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | VERIFIED | V0.1.6 1 MHz 探针 | runs solved 12/12 (recorded 12); mesh_noise_gating_ok=True; freq_monotonic_all_ok=True | 清理 24 文件 / 70.848 MB (ok=True) | 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads, core or end effects.; No magnetic core, no neighbouring turns/layers and no explicit return … |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | VERIFIED | V0.1.4 单箔 18 组扫描 | 18/18 solved; R_ac/R_dc 100 kHz 1.172–2.115, 400 kHz 1.459–4.138; 宽箔更高 12/12（预注册窄箔更高 0/12）; 频率单调 9/9 | 清理 36 文件 / 49.219 MB (ok=True) | — |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | VERIFIED | V0.1.7 100°C 宽频扫描 | cases solved 16/16 (checks passed 16) | 清理 32 文件 / 35.863 MB (ok=True) | 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.; No magnetic core, no neighbouring turns/layers and no explicit return conduc… |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | VERIFIED | V0.1.5 铜网格收敛 | 2/2 cases converged (4 档铜网格); 最细两档 \|ΔR_ac\|: w10mm_t0p5mm_f400khz=0.260%, w5mm_t0p5mm_f400khz=0.150% (阈 1.0%) | 清理 16 文件 / 42.097 MB (ok=True) | 铜网格收敛: 2 case × 4 档；最细两档 \|ΔR_ac\|: w10mm_t0p5mm_f400khz=0.260%, w5mm_t0p5mm_f400khz=0.150%；阈值 0.01; 清理: 16 文件 / 42096862 B; 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; n… |
| `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | VERIFIED | V0.1.7 4 层间隙扫描 | cases solved 8/8 (checks passed 8) | 清理 16 文件 / 93.091 MB (ok=True) | — |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | VERIFIED | V0.1.7 4 层 400 kHz 铜/空气网格 | cases solved 8/8 (checks passed 8) | 清理 16 文件 / 145.615 MB (ok=True) | — |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | VERIFIED | V0.1.6 多层铜/空气网格收敛 | cases solved 8/8 (checks passed 8) | 清理 16 文件 / 145.614 MB (ok=True); 先前失败尝试 16 文件 / 142.326 MB | — |
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | VERIFIED | V0.1.5 4 层 block vs interleaved | 6/6 solved; 100 kHz block F_R=4.978 vs interleaved 1.881 (Dowell 7.101/2.355); 400 kHz block F_R=11.19 vs interleaved 4.016 (Dowell 14.5/4.785); 两档网格噪声 ≤0.242% | 清理 12 文件 / 56.407 MB (ok=True); 先前失败尝试 12 文件 / 56.407 MB | 另有 1 次先前已解算尝试在清单收集阶段 MemoryError，已哈希清理 12 文件 / 56406826 B（不影响本次 6 求解；见 raw_cleanup.prior_failed_attempts）; 100 kHz: block F_R=4.978 vs interleaved 1.881 (FEMM)；Dowell block 7.101 vs interleaved 2.355… |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | VERIFIED | V0.1.6 温度扫描探针 | cases solved 14/14 (checks passed 14) | 清理 28 文件 / 31.629 MB (ok=True) | 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.; No magnetic core, no neighbouring turns/layers and no explicit return conduc… |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | VERIFIED | V0.1.6 双箔网格/空气盒收敛 | runs solved 9/9; checks 20 failed=0; air_mesh Δ=0.035% passed=True; wide_box Δ=0.415% passed=True; repro_v015=True; maxwell max\|rel\|=4.06% within10pct=True | 清理 18 文件 / 58.314 MB (ok=True); checks=20 failed=None | L2 FEMM 2-D planar time-harmonic research probe of two 5 x 0.5 mm foils (depth 0.02 m); no 3-D end faces, terminals, leads, vias, magnetic core or thermal model. Not a production …; Copper-mesh conve… |
| `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | VERIFIED | V0.1.5 双箔邻近 vs Maxwell 3-D | 6 cases; 100 kHz: FEMM 1.925 vs Maxwell 1.897 (+1.48%); 400 kHz: FEMM 4.016 vs Maxwell 4.183 (-3.99%); checks 44 项通过, 失败=None | 清理 12 文件 / 28.182 MB (ok=True) | 校验 44/44 通过（门控失败 0）; 100 kHz: FEMM 每片 R_ac/R_dc=1.925 vs Maxwell 3-D 1.897 (+1.48%); 400 kHz: FEMM 每片 R_ac/R_dc=4.016 vs Maxwell 3-D 4.183 (-3.99%); 清理: 12 文件 / 28181610 B; 2-D planar extrusion of tw… |

## 4. PLECS 实时仿真与模型结构

| 路径 | 状态 | 类型 | 执行/校验 | 模型/版本 | 说明 |
|---|---|---|---|---|---|
| `artifacts/plecs_live/llc_sim_dryrun_v015_pre_exec.json` | UNVERIFIED | 实时仿真 | exec=否 | LLC16K | 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: BLOCKED, LISTENING; 执行标志为 false: live_simulation_executed |
| `artifacts/plecs_live/llc_sim_local_summary_v017.json` | UNVERIFIED | 实时仿真 | 无执行标志 | LLC16K_PMDOS_20261229T021928Z_3032a0 | stop=0.0002 s, elapsed_s=0.45; 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED_LIVE_PARTIAL_WAVEFORM, UNVERIFIED; Returned Time/Values prove only that a live XML-RPC s… |
| `artifacts/plecs_live/llc_sim_plan_v015.json` | UNVERIFIED | 实时仿真 | exec=否 | LLC16K | 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: BLOCKED, LISTENING; 执行标志为 false: live_simulation_executed |
| `artifacts/plecs_live/llc_sim_run_local_v017.json` | UNVERIFIED | 实时仿真 | exec=是 | LLC16K | stop=0.0002 s, elapsed_s=0.45; 状态为未验证/失败: UNVERIFIED, LISTENING; 已执行但状态/verified 未给出通过证据 |
| `artifacts/plecs_live/llc_sim_run_long_v016.json` | UNVERIFIED | 实时仿真 | exec=否 | LLC16K | stop=0.475 s, elapsed_s=0.517; 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: FAILED, LISTENING; 执行标志为 false: live_simulation_executed; 失败/错误字段: execution.error=plecs.simulate f… |
| `artifacts/plecs_live/llc_sim_run_partial_v015.json` | UNVERIFIED | 实时仿真 | exec=否 | LLC16K | stop=0.005 s, elapsed_s=0.404; 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: FAILED, LISTENING; 执行标志为 false: live_simulation_executed; 失败/错误字段: execution.error=plecs.simulate f… |
| `artifacts/plecs_live/llc_sim_run_v015.json` | UNVERIFIED | 实时仿真 | exec=否 | LLC16K | elapsed_s=0.984; 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: FAILED, LISTENING; 执行标志为 false: live_simulation_executed; 失败/错误字段: execution.error=plecs.simulate failed: XML-RPC… |
| `artifacts/plecs_live/probe_summary.json` | UNVERIFIED | 实时仿真 | exec=否 / verified=否/未全通过 | — | 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED, TIMEOUT, enabled; 执行标志为 false: live_simulation_executed; verified 标志为 false: verified_live; 失败/错误字段: port_check.error=… |
| `artifacts/plecs_live/rpc_transport_probe_v015.json` | UNVERIFIED | 实时仿真 | exec=否 / verified=否/未全通过 | — | 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED, LISTENING, enabled; 执行标志为 false: live_simulation_executed; verified 标志为 false: verified_live |
| `artifacts/plecs_live/runtime_strategy_v018.json` | UNVERIFIED | 实时仿真 | exec=否 | LLC16K | 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED_PLANNING_ONLY; 执行标志为 false: live_simulation_executed; Only one non-zero window (0.2 ms, 15.895 s simulate) has been obs… |
| `artifacts/plecs_live/signal_mapping_v018.json` | UNVERIFIED | 实时仿真 | 无执行标志 | LLC16K | 未发现 live_simulation_executed/simulation_executed=true 证据; No new PLECS run or RPC call was performed; this mapping is derived from the read-only model text, the V0.1.3 structure JSON and the recorded… |
| `artifacts/plecs_live/waveform_analysis_contract_v016.json` | UNVERIFIED | 实时仿真 | exec=否 | SYNTHETIC_EXAMPLE_NOT_SIMULATION | stop=0.0001 s, duration_s=0.0001; 未发现 live_simulation_executed/simulation_executed=true 证据; 执行标志为 false: live_simulation_executed; Offline contract for parsing, statistics, harmonics/THD estimation a… |
| `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json` | UNVERIFIED | 实时仿真尝试汇总（V0.1.5） | exec=否 / 结果=否 / FAILED | LLC16K | 失败原因: plecs.simulate fault -34000: Simulation exceeded maximum runtime of 75 seconds (full 0.475 s header window). \| plecs.simulate fault -34000: Simulation exceeded maximum runtime of 45 seconds (5… |
| `artifacts/plecs_llc16k_structure.json` | UNVERIFIED | 模型结构 | 非仿真结果 | LLC16K | PLECS 模型结构/只读解析信息，非实时仿真求解结果（不作为求解成功证据） |

## 5. 数据集 / 文献 / 其它文档

| 类别 | 路径 | 状态 | 记录数/标题 | 溯源/摘要 | 备注 |
|---|---|---|---|---|---|
| 数据集 JSONL | `datasets/core_loss/steinmetz_parameters_v013.jsonl` | VERIFIED | records=41, nonempty=41 | provenance 41/41 (100.0%); fields=retrieved_at,source_type,source_url | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/curated_benchmark_points_v014.jsonl` | VERIFIED | records=10, nonempty=10 | provenance 10/10 (100.0%); fields=attachment_key,doi,pdf_sha256,retrieved_at,solver | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/curated_benchmark_points_v015.jsonl` | VERIFIED | records=10, nonempty=10 | provenance 10/10 (100.0%); fields=attachment_key,doi,pdf_sha256,provenance,retrieved_at | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/curated_benchmark_points_v016.jsonl` | VERIFIED | records=10, nonempty=10 | provenance 10/10 (100.0%); fields=attachment_key,doi,pdf_sha256,provenance,retrieved_at | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/curated_benchmark_points_v017.jsonl` | VERIFIED | records=10, nonempty=10 | provenance 10/10 (100.0%); fields=attachment_key,doi,pdf_sha256,provenance,retrieved_at | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/curated_benchmark_points_v018.jsonl` | VERIFIED | records=10, nonempty=10 | provenance 10/10 (100.0%); fields=attachment_key,doi,pdf_sha256,provenance,retrieved_at | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/oa_benchmark_extracts_v015.jsonl` | VERIFIED | records=48, nonempty=48 | provenance 48/48 (100.0%); fields=doi,openalex_id,pdf_sha256,retrieved_at,source_type | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/oa_benchmark_extracts_v017.jsonl` | VERIFIED | records=48, nonempty=48 | provenance 48/48 (100.0%); fields=doi,openalex_id,pdf_sha256,retrieved_at,source_type | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/oa_benchmark_extracts_v018.jsonl` | VERIFIED | records=48, nonempty=48 | provenance 48/48 (100.0%); fields=doi,openalex_id,pdf_sha256,retrieved_at,source_type | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/oa_case_extracts_v013.jsonl` | VERIFIED | records=40, nonempty=40 | provenance 40/40 (100.0%); fields=doi,pdf_sha256,retrieved_at,source_type | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/openalex_planar_records_v013.jsonl` | VERIFIED | records=108, nonempty=108 | provenance 108/108 (100.0%); fields=doi,openalex_id,retrieved_at,source_api | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSONL | `datasets/literature/zotero_numeric_extracts_v013.jsonl` | VERIFIED | records=496, nonempty=496 | provenance 496/496 (100.0%); fields=attachment_key,doi,pdf_sha256,retrieved_at,source_type | JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSON | `datasets/external/mas_examples/copper_wire_material.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mas_examples/foil_0.02_0.0001.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mas_examples/planar_wire_schema.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mas_examples/rectangular_0.0014_0.004.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/mkf_winding_loss_reference_v013.json` | VERIFIED | records=1, nonempty=1 | provenance 1/1 (100.0%); fields=generated_by,provenance,retrieved_at,source,source_type | JSON 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSON | `datasets/external/planar3d/sources/ansys-pyetk/EI_planar_rectangular.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/planar3d/sources/ansys-pyetk/EP_planar_rectangular.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/planar3d/sources/ansys-pyetk/RM_planar_rectangular.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json` | VERIFIED | records=1, nonempty=1 | provenance 1/1 (100.0%); fields=origin | JSON 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSON | `datasets/external/planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_results.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/planar3d/sources/litzgen/paper_coil.json` | UNVERIFIED | records=1, nonempty=1 | provenance 0/1 (0.0%) | 缺少 provenance 字段的记录 1/1 |
| 数据集 JSON | `datasets/external/planar3d_benchmarks_v015.json` | VERIFIED | records=1, nonempty=1 | provenance 1/1 (100.0%); fields=provenance,retrieved_at,solver,source,source_type | JSON 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 JSON | `datasets/literature/openalex_planar_summary_v013.json` | VERIFIED | records=1, nonempty=1 | provenance 1/1 (100.0%); fields=doi,openalex_id,source_api | JSON 解析、非空与 provenance 覆盖检查通过（不代表物理正确） |
| 数据集 README | `datasets/README*` | NOT_FOUND | — | — | 未发现 README* |
| 数据集 manifest | `datasets/external/manifest_v013.json` | UNVERIFIED | — | keys=schema_version,manifest_id,generated_at,retrieved_at,internal,source_type | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 数据集 manifest | `datasets/literature/oa_benchmark_manifest_v015.json` | UNVERIFIED | — | keys=schema_version,status,generated_at,retrieved_at,source_api,source_type | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 数据集 manifest | `datasets/literature/oa_benchmark_manifest_v017.json` | UNVERIFIED | — | keys=schema_version,status,generated_at,retrieved_at,source_api,source_type | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 数据集 manifest | `datasets/literature/oa_benchmark_manifest_v018.json` | UNVERIFIED | — | keys=schema_version,status,generated_at,retrieved_at,source_api,source_type | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 数据集 manifest | `datasets/literature/oa_case_manifest_v013.json` | UNVERIFIED | — | keys=schema_version,status,generated_at,retrieved_at,source_api,source_type | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 数据集 manifest | `datasets/literature/zotero_numeric_manifest_v013.json` | UNVERIFIED | — | keys=schema_version,artifact,generated_at,retrieved_at,tool,source | 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证 |
| 研究文档 v013 | `docs/research/core_loss_materials_v013.md` | UNVERIFIED | 软磁铁氧体 Steinmetz 参数核验报告（v013，2026-12-28） | 本报告记录为 `analytical/core_loss.py` 后续接入而收集、核验公开 Steinmetz 参数的过程、结果与边界。 配套产物： - 数据集：`datasets/core_loss/steinmetz_parameters_v013.jsonl`（41 条记录） - 数据说明：`datasets/core_loss/README.md` - 可复现采集脚本：`scripts/… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/github_maxwell3d_examples_v013.md` | UNVERIFIED | GitHub 上 PyAEDT 做 Maxwell 3D EddyCurrent 的实际脚本核对（v0.1.3） | - **调研日期**：2026-12-28（GitHub 元数据/文件为当日 UTC 快照；在线文档为当日读取） - **目标**：为 PM-DOS `M08_Maxwell3D` 的 Maxwell 实跑寻找并核对可验证的公开 API 参考，重点是 **PyAEDT / `ansys.aedt.core` 1.9.0 + AEDT 2026 R1 + Maxwell 3D EddyCurren… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_maxwell_benchmarks_v013.md` | UNVERIFIED | 公开文献检索：Maxwell 3D 涡流 / 平面变压器 AC 电阻 / 平面磁件端接损耗 / 过孔电流拥挤（v013） | - **调研日期**：2026-12-28（元数据与摘要快照为 UTC；主批 `2026-12-28T03:40:20Z`，补充批 `2026-12-28T03:44:42Z`，DOI 回查 `2026-12-28T03:47:11Z`） - **用途**：为后续验证与文献数据采集提供公开研究基准/测量案例候选清单；不替代全文精读，不构成任何设计规则。 - **任务边界**：只通过 OpenAl… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_oa_cases_v013.md` | UNVERIFIED | 开放获取文献数值片段摘录 V0.1.3（OA case extracts v013） | - **运行标识**：`retrieved_at = 2026-12-28T03:46:43+00:00`，`generated_at = 2026-12-28T03:47:24+00:00`（UTC，manifest 记录） - **结果摘要**：OpenAlex 6/6 个查询成功；去重后 42 个候选（均满足 `is_oa=true` 且有 OA `pdf_url`）；实际下载尝试 8 次… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_openalex_v013.md` | UNVERIFIED | OpenAlex 平面变压器 / 平面磁件文献元数据采集（v013） | - **采集时间**：2026-12-28T03:42:14+00:00（UTC，`openalex_planar_summary_v013.json` 的 `generated_at`） - **数据源**：OpenAlex Works API（`https://api.openalex.org/works`），只采集元数据与开放获取链接；**未下载、未保存任何全文 PDF**。 - **产物… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/literature_zotero_data_v013.md` | UNVERIFIED | Zotero 本地 PDF 数值片段定向采集（v0.1.3） | - **日期 / 数据时间戳（UTC）**：2026-12-28，`2026-12-28T03:54:38Z` - **采集脚本**：`scripts/mine_zotero_numeric_data.py` - **数据输出**：`datasets/literature/zotero_numeric_extracts_v013.jsonl`（496 行，310,567 字节，SHA-256 `… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 研究文档 v013 | `docs/research/plecs_llc16k_structure_v013.md` | UNVERIFIED | LLC16K.plecs 只读结构/参数提取（v013） | 日期：2026-12-28　schema：`plecs_llc16k_structure_v013` ／ 项 ／ 值 ／ ／---／---／ ／ 模型（只读，仓库外） ／ `C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs` ／ ／ 模型大小 / SHA-256 ／ 100,… | 仅统计存在与标题/摘要，未逐条核验内容 |
| 其它产物 | `artifacts/pelec*` | NOT_FOUND | — | — | 未发现额外的 pelec*/plecs* 产物（artifacts/plecs_live 与 artifacts/plecs_llc16k_structure.json 已单独扫描） |

## 5b. V0.1.4 / V0.1.5 跨模型对比 / 模型域门禁 / 核心损耗示例

| 类别 | 路径 | 状态 | 数量/标识 | 关键结果 | 清理/运行性质 | 备注 |
|---|---|---|---|---|---|---|
| V0.1.5 跨模型 AC 对比（辅助） | `artifacts/validation/ac_model_comparison_v015.json` | VERIFIED | matched=4; unmatched=50 | FEMM 2-D vs Maxwell 3-D 最大\|rel\|=4.11%, 平均=2.49%; checks 17（gating 12）failed=None | 本记录无清理清单 | 辅助跨模型对比（record_type=auxiliary_cross_model_comparison；非新求解运行）: 匹配 4 点，FEMM 2-D vs Maxwell 3-D R_ac/R_dc 最大 \|rel\|=4.11%，平均 2.49%；50 个不匹配配对全部排除统计; 校验 12/12 门控通过（17 项检查，失败 0）；1-D 适用性: 18 点中 10 点在两 1-D … |
| V0.1.5 Dowell vs FEMM 离线对照 | `artifacts/validation/dowell_vs_femm_ac_scan_v015.json` | UNVERIFIED | cases=18; status=COMPLETED | FEMM vs 双面 1-D 平均 signed 57.21% (最大 \|91.58%\|); vs Dowell m=1 平均 signed 3.70%, 平均绝对 23.49%, 范围 -29.83%…58.36%; 落在 1-D 括号间 10/18, 高于两者 8 | 离线对照，无新求解/无清理清单 | 离线确定性对照（status=COMPLETED；无新求解器运行），本汇总保守保持 UNVERIFIED，不作为独立求解验证; 相对对称双面 1-D 平均 +57.21%、最大 +91.58%（全部高于双面 1-D）；相对单面 Dowell m=1 平均 signed +3.70%、平均绝对 23.49%、范围 -29.83%…+58.36%；落在两 1-D 参考之间 10/18，高于两者 8;… |
| V0.1.5 v003 OOD 门禁检查 | `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | VERIFIED | r4_staggered; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION | K_geom FEMM=1.329260051728726; feature in_domain=False (outside_z=1.4621173196318522); raw in_domain=False; fallback=True; 硬预测 1.4301959809733744 (7.593%) 仅观察 | 清理 3 文件 / 0.457 MB (ok=True) | v003 适用域门禁正确拒绝未见几何族 r4_staggered 并回退真实 FEMM（feature in_domain=False, outside_z=1.4621173196318522; raw in_domain=False, outside=['n_rows']）；FEMM K_geom=1.32926, KCL 残差=4.33e-15; 硬预测 K_pred=1.4302（wou… |
| V0.1.5 核心损耗示例 (L0) | `artifacts/analytical/core_loss_examples_v015.json` | UNVERIFIED | examples=6; dataset records=41 | in-domain 3 / 外推 2 / 拒绝 1; all_outcomes_match_expectations=True; 非验证设计输入 | 无数值求解/无清理清单 | L0 研究示例（非求解器新运行；使用 v013 厂商提取数据集，非验证设计输入、非材料数据验证、非设计放行）; 示例 6: in-domain 3 / 显式外推 2 / 拒绝 1；all_outcomes_match_expectations=True; Research-only L0 illustrations of classical sinusoidal Steinmetz evalua… |
| V0.1.7 v003 域门禁加固 (KI-14) | `artifacts/models/via-coupon-kgeom-dc/domain_gate_hardening_v017.json` | VERIFIED | P1/P2/P3 replay; TEST=1.0, VERIFY2=1.0 | P1 in_domain True→False; P2 True→False; P3 True→True; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION | 离线 gate replay；v003/DB/历史评估未改；非模型精度提升 | 离线域门禁加固重放（KI-14）；P1/P2 回退真实仿真，P3 仍域内；非模型物理精度提升，v003 未重训; 限制: Not a model accuracy improvement: the frozen v003 model, its features and its numeric predictions are unchanged (P1 K_pred=1.263540, P2 K_… |
| V0.1.7 独立 held-out 观察 (FEMM) | `artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json` | VERIFIED | n=5 (FEMM verified 5, in-domain 5) | R²=0.9950513005412046; MAPE=0.36217413258931064%; max rel=0.9670410624889001%; domain coverage=1.0 | 清理 15 文件 / 2.185 MB (ok=True) | 独立观察，非官方 VERIFY2/TEST 指标；不修改 v003 状态/评估，不能用于晋级/发布；仅 r3_staggered 同族补充点; 限制: All five new designs belong to the same held-out family r3_staggered (n_rows=3 staggered); this supplements the small-n VER… |
| V0.1.7 V0.1.6 Maxwell 2via 独立审计 | `artifacts/validation/maxwell_via_v016_audit.json` | VERIFIED | checks passed=46, concern=0, failed=0; differences=0 | verdict=VERIFIED_SCOPE_OK; scope=Independent read-only record-level audit of the V0.1.6 Maxwell 3D 2via coupon benchmark (VERIFIED_LIVE_BENCHMARK) and i… | 只读审计，无新求解；审计首轮 partial 保留与复用清理对账 | 仅审计 V0.1.6 简化 2via coupon 记录一致性（VERIFIED_SCOPE_OK），不是完整变压器验证或硬件放行 |
| V0.1.7 v016 文献基准 L0 复现记录 | `artifacts/validation/curated_benchmark_reproduction_v017.json` | UNVERIFIED | total_cases=10; by_status=REPRODUCED_L0=1, UNIT_SANITY_ONLY=4, NOT_REPRODUCIBLE_MISSING_INPUTS=5 | REPRODUCED_L0=1, UNIT_SANITY_ONLY=4, NOT_REPRODUCIBLE_MISSING_INPUTS=5; classifications=IMMEDIATE_L0=1, NEEDS_FEMM=1, NEEDS_MAXWELL_3D=5, NOT_REPRODUCIBLE_MISSING_INPUTS=3 | 离线复算，无新求解/无清理清单 | 仅 1/10 条 L0 闭式复现（Siemens 过孔桶 DC 电阻），4 条仅单位/算术 sanity，5 条缺输入未复算；不是目标量验证或设计规则; 限制: The single REPRODUCED_L0 check covers only an ideal 1-D isothermal DC copper barrel with uniform current density; pads… |
| V0.1.7 FBW 外部参考趋势分析 | `artifacts/validation/fbw_external_trends_v017.json` | UNVERIFIED | FBW rows=858, INT rows=858; 6 oz × 143 freq | 低频 P∝oz^-1；10 MHz 归一化上升随铜厚单调增；0.2 kHz INT/FBW 比值 1.0915–1.0922；所有曲线低频浅谷；1 MHz 附近近似重复频点 | 只读外部分析，无新求解；源外部数据/哈希未改 | 外部参考趋势仅无量纲/描述性分析，缺几何/激励/维度，不是 PM-DOS 验证、FEMM 复现或训练/设计放行依据; 限制: External third-party ANSYS Maxwell SolidLoss exports: not produced, rerun, reviewed or validated by PM-DOS; status stays UNVERIFIED_EXTE… |
| V0.1.7 N=20 耦合等温温度缩放 | `artifacts/benchmark-001/n20_coupled_temperature_v017.json` | VERIFIED | layouts=12; temperatures=[20.0, 60.0, 100.0]; new_solver_runs=0 | 100°C 孔壁 [0.38305382680737754, 0.47423357394929627] W, 总铜损 [1.8835137366000878, 2.1822193365669373] W, 0.25W 通过=0/12, N_min=[31, 38] | 只读温度线性缩放后处理，无新 FEMM/AEDT 求解/无清理清单 | 仅 0 Hz 2-D 等温集总 R_b 数据的均匀等温线性外推；T 为输入而非热预测，未建模自热/梯度/AC/3-D/磁芯; 限制: DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss, no frequency dependence, no core/dielectric loss.; 限制: DC … |
| V0.1.7 LLC FHA 联合预算示例 (L0) | `artifacts/analytical/llc_fha_budget_examples_v017.json` | UNVERIFIED | scenarios=5 (in-domain=1, extrapolation=1, rejected=3) | nominal f=125000.0 Hz, core=tdk_pc95_100c: P_loss=2.5739649476177706 W, eff=97.45063438165137%, T_winding=95.11361066032441 °C, T_core=99.9488605545746 °C | 离线理想 FHA + 显式 L0/L1/热示例；不调用 PLECS/FEMM/Maxwell，无清理清单 | 研究级理想解析示例 + 显式 illustrative 假设；非 PLECS 波形/实验验证、非设计放行；波形/单频 FHA/磁芯形状等失配已记录; 限制: Research-only illustrative L0/L1 coupling (V0.1.7); not a PLECS waveform reproduction, not a converged time-domain simul… |
| V0.1.7 L0 瞬态热 / 过孔阵列示例 | `artifacts/analytical/thermal_dynamic_examples_v017.json` | UNVERIFIED | curated steady-state=2; illustrative=4; defaults=0 | 一阶阶跃/脉冲/分段恒定功率精确递推 + 过孔阵列热阻示例；curated 热容编造=0, 实测/FEA 表述=0, L4 校准=0 | 离线解析/示例，无新求解/无清理清单 | 仅单节点线性恒物性集总模型；瞬态参数为显式合成，仅稳态并联为 curated sanity；非实测/FEA/热签核; 限制: Research-only L0 analytical first-order lumped thermal building blocks, steady-state via-array/series-parallel resistance combinations a… |
| V0.1.8 通用联合支持门禁 (KI-14) | `artifacts/models/via-coupon-kgeom-dc/domain_gate_general_support_v018.json` | VERIFIED | TEST=1.0, VERIFY2=1.0 | status=VERIFIED_OFFLINE_GATE_GENERALIZATION; subtype=P1_P2_V015_R4_OOD_REJECTED_P3_H1_H5_IN_DOMAIN_TEST_VERIFY2_COVERAGE_1_0; not_accuracy_improvement=True | 离线门禁重放；v003/DB/历史 artifacts 未改 | 通用 joint-feature 支持门禁；P1/P2 OOD、P3/H1-H5/TEST/VERIFY2 保持；非模型精度提升，KI-14 仍 OPEN; 限制: Not a model accuracy improvement: the frozen v003 model, its features, metadata and numeric predictions are unchange… |
| V0.1.8 隔离 v004 研究候选 | `artifacts/models/via-coupon-kgeom-dc/v004_candidate/evaluation.json` | UNVERIFIED | val_r1 max=0.2556727975278149%; test_r3 max=1.1700206285178338% | status=CANDIDATE_RESEARCH_ONLY; KI-14=FIXED_ON_HELD_OUT_VALIDATION_RESEARCH_CANDIDATE_ONLY; v003_val_max=4.584934047521494%; gate_pass=True | 真实 FEMM raw/临时 DB 55 文件 / 8247729 B 已清理；主 DB/v003 未改 | 隔离研究候选（CANDIDATE_RESEARCH_ONLY），未写主 DB/未晋级/未关闭 KI-14；仅 L2 FEMM 2-D DC，样本有限; 限制: Isolated research-candidate experiment only: the candidate is NOT inserted into the main DB, NOT promoted to RELEASED_R… |
| V0.1.8 多族独立 FEMM 验证 | `artifacts/models/via-coupon-kgeom-dc/multifamily_femm_check_v018.json` | VERIFIED | n=10, FEMM verified=10, current-gate coverage=0.4 | status=VERIFIED_MULTIFAMILY_OBSERVATION; max in-domain rel=7.291479143436565%; closes_ki14=False | 清理 30 文件 / 4.211 MB (ok=True) | 多族真实 FEMM 观察（4 族 10 点）；退化 r1_staggered 在旧边际门禁下仍有 3.09–4.58% 大偏差、当前通用门禁全拒；非官方 VERIFY2，不关闭 KI-14; 限制: Observation-only, NOT official VERIFY2: the 10 new physical designs are not in any DB split, are no… |
| V0.1.8 Maxwell DC Conduction 记录 | `artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json` | UNVERIFIED | status=BLOCKED; real_dc_solved=False; verified_live=False | reason=Pre-flight BLOCKED before launching AEDT: available physical memory 4.177 GB < gate 5 GB | 未启动 AEDT/未创建临时工程（内存门槛阻断）；无 DC 求解/无 R_dc | BLOCKED：可用物理内存 <5GB 门槛，真实 DC Conduction 未执行；无任何 R_dc/电流/功率结果；非求解失败/非验证; 限制: Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; NOT a transformer, winding or full PCB st… |
| V0.1.8 Maxwell 端子平衡证据审计 | `artifacts/validation/maxwell_terminal_balance_v018.json` | UNVERIFIED | cases total=15, solved=9, terminal PASS=0 | overall=INSUFFICIENT_TERMINAL_EVIDENCE/UNVERIFIED | 只读扫描 5 份 summary；无新求解 | 现有 V0.1.4–17 全部 9 个 SOLVED case 无端子电流/电压/复功率数据；仅 R_ac=2P/I² 可独立重算一致；端子平衡 UNVERIFIED |
| V0.1.8 Maxwell 绕组/磁芯/热 dry-run 方案 | `artifacts/maxwell_winding_core_plan_v018.json` | UNVERIFIED | status=UNVERIFIED_DRY_RUN_NOT_EXECUTED; new_live_solver_runs=0; executed=False | plan_only=True; solve_executed=False | dry-run 规划；无新求解/无清理清单 | Maxwell A 焊盘/B 绕组/C 磁芯/D 热耦合分阶段方案与预算/门限，全部 executed=False；实体螺旋/磁材/热求解均未执行; 限制: PLAN ONLY: zero new solver runs in V0.1.18; every case/operation/gate is unexecuted and evaluated=False; no design relea… |
| V0.1.8 PLECS 53 列信号映射 (只读) | `artifacts/plecs_live/signal_mapping_v018.json` | VERIFIED | mapped=53/53, unknown=0, value-corroborated=7 | status=MAPPED_ALL_COLUMNS_READ_ONLY_OFFLINE; structural_only_zero=46 | 只读解析模型/结构/CSV；未调用 RPC/未改模型/无清理 | 53 列结构映射（12 Measurements + 34 Startup_SR OutputFcn + 7 ThermalInputs），7 列数值交叉确认；46 列依赖结构顺序，仍仅为 0.2 ms 局部窗口非稳态; 限制: No new PLECS run or RPC call was performed; this mapping is derived from the read-on… |
| V0.1.8 PLECS 运行策略评估 (只读) | `artifacts/plecs_live/runtime_strategy_v018.json` | UNVERIFIED | status=UNVERIFIED_PLANNING_ONLY; live_sim_executed=False; rpc_called=False | 0.1/0.2/0.5/1/2 ms 均在驱动前/母线起坡前；完整 0.475 s 外推约 0.6–10.5 h；建议先 0.1 ms 有界窗口（需批准） | 只读/离线规划；无 RPC/无模型改动/无清理 | 仅规划与估算，非收敛/稳态/物理验证；G1–G8 门禁未满足，硬件 NOT_RELEASED; 限制: Only one non-zero window (0.2 ms, 15.895 s simulate) has been observed; fixed overhead F and marginal slope cannot be separated from one point; lin… |
| V0.1.8 L0 绝缘/EMC 原型示例 | `artifacts/analytical/insulation_emc_examples_v018.json` | UNVERIFIED | computed=7, rejected=11; status=L0_RESEARCH_PROTOTYPE_ONLY | 6 个显式输入公式（均匀场/裕量/平行板电容/双圆线/宽片回流/共模位移电流）；illustrative 合成参数 | 离线 L0 示例；无求解/无清理 | 仅 L0 教科书公式与显式合成示例，非绝缘/局放/EMC/安规签核或放行；无默认材料或标准限值; 限制: L0 research prototype only: explicit caller-supplied inputs and textbook arithmetic; not insulation coordination, not partial-discharge or dielect… |
| V0.1.8 独立 AC/耦合研究数据集 | `artifacts/data_factory/ac_coupled_research_v018/manifest.json` | UNVERIFIED | AC=137, coupled=12, combined=149 | status=RESEARCH_ONLY_EXTRACTION_COMPLETE; separate targets/no L2 DC mixing | 只读 artifacts 抽取；无新求解/无临时文件 | 独立 AC 与耦合 N=20 研究数据集（research-only，非训练集/非生产 AC 适配器）; 限制: 两个文件均为 research-only 快照；硬件状态 NOT_RELEASED，任何结果都不是可制造、绝缘合格、热合格或可安全上电的依据。; 限制: AC 行只来自孤立 2-D 平面 FEMM 时谐研究样本（单箔、两片反向电流箔、四层叠层）；不是生产 AC 适配器，不是完整变压器… |
| V0.1.8 耦合 N=20 布局研究候选 | `artifacts/models/coupled-layout-research-v018/evaluation.json` | UNVERIFIED | status=UNVERIFIED_RESEARCH_ONLY; release_gate_pass=None | 12 layouts LOOCV/LOFO; ridge 3-factor K MAPE LOOCV 0.679%/LOFO 1.309% | 只读 12 布局数据；无求解/无主 DB 写入 | 仅 12 点探索性研究候选，UNVERIFIED_RESEARCH_ONLY；无独立验证集/无 L4，不能用于设计/放行; 限制: Only 12 layouts exist, one FEMM coupled 2-D DC 0 Hz solve per layout; no replicate solves, so pure measurement/mesh/discretisation er… |
| V0.1.8 L4 低能量实验就绪包模板 | `artifacts/workflows/l4_package_template_v018.json` | UNVERIFIED | artifact_status=TEMPLATE_NOT_MEASUREMENT; contains_real_measurements=False; energization_authorized=False | 7 项审批全部 PENDING；空白模板/15 计划槽位，无任何测量数值 | 未执行实验/未加电；无清理 | L4 低能量实验就绪包（TEMPLATE_NOT_MEASUREMENT）；真实 L4=0，硬件 NOT_RELEASED; 限制: TEMPLATE_NOT_MEASUREMENT: no experiment was executed, no instrument was read, no coupon was built and no power was applied in produc… |
| V0.1.8 L4 导入模块边界加固 | `artifacts/validation/l4_hardening_v018.json` | VERIFIED | status=VERIFIED_SOFTWARE_BEHAVIOR_ONLY | tests_total=90; scope=V0.1.8 hardening of planarmag.experiments.l4_measurements: explicit strict/preflight intake modes, … | 离线软件边界加固；无新求解/无清理清单 | 仅软件边界加固/验证，不构成物理测量/热/L4/硬件验证 |
| V0.1.8 热模块边界加固 | `artifacts/validation/thermal_hardening_v018.json` | VERIFIED | status=VERIFIED_SOFTWARE_BOUNDARY_HARDENING | tests_total=None; scope=L0 analytical thermal.py / thermal_dynamic.py boundary hardening: absolute temperature, singular/no… | 离线软件边界加固；无新求解/无清理清单 | 仅软件边界加固/验证，不构成物理测量/热/L4/硬件验证; 限制: Scope is software boundary hardening of L0 analytical modules only: not a thermal design release, not FEA, not PLECS/experiment/L4 calibration, and not a substitute … |
| V0.1.8 损耗/LLC 模块边界加固 | `artifacts/validation/analytical_hardening_loss_llc_v018.json` | UNVERIFIED | status=RESEARCH_ONLY_NOT_RELEASED | evidence_status=SOFTWARE_BOUNDARY_TESTS_ONLY_L0_L1_NOT_MEASURED; is_measured=False; is_solver=False | 离线软件加固；无新求解/无清理清单 | 仅离线软件边界加固/测试记录，非实测或求解器证据 |
| V0.1.8 波形分析模块边界加固 | `artifacts/validation/waveform_hardening_v018.json` | UNVERIFIED | status=OFFLINE_SOFTWARE_HARDENING_ONLY_NOT_RELEASED | evidence_status=OFFLINE_SOFTWARE_BOUNDARY_TESTS_ONLY_SYNTHETIC_PARSED_UNVERIFIED; is_measured=False; is_solver=False | 离线软件加固；无新求解/无清理清单 | 仅离线软件边界加固/测试记录，非实测或求解器证据 |
| V0.1.8 测试隔离/可移植性审计 | `artifacts/validation/test_isolation_audit_v018.json` | UNVERIFIED | findings_total=1151, emitted=181; high=54, medium=86 | summary_status=FINDINGS; categories=float_equality=844, gitattributes=1, hardcoded_paths=87, line_endings_hash=116, repo_write=94, solver_network=5 | 只读静态审计；无新求解 | 测试隔离/可移植性审计记录（发现 CRLF/清单/硬编码路径等风险，非验证通过结论）; 限制: Static AST/taint heuristics; dynamic aliasing, helper return flows and runtime monkeypatching may evade detection.; 限制: No tests, solvers, git commands… |

## 6. 未验证 / 缺失清单

### UNVERIFIED (68)

- `artifacts/maxwell_v012/ac_crosscheck_femm2d.json` — auxiliary_crosscheck_comparison (CROSSCHECK_COMPLETE): 辅助交叉核对记录，不改变 Maxwell 主记录或校验判定；无 solved 标志故保持 UNVERIFIED; 缺少明确 solved/is_solved=true 证据; FEMM 2-D planar extrusion has no 3-D end faces, terminals or lead effects; the Maxwell 3-D block has 1 A current terminals on both 20 mm end faces, so an ex…
- `artifacts/maxwell_v012/exploratory_failures.json` — 缺少明确 solved/is_solved=true 证据; 失败/错误字段: failures 非空(2); 缺少有效 R_ac; 未记录清理信息
- `artifacts/maxwell_v012/maxwell_3d_block_eddy.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; Hardware remains NOT_RELEASED; no design release, fabri…
- `artifacts/maxwell_v012/maxwell_3d_block_eddy_coarse_100khz.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; Real 100 kHz solve completed with is_solved=True, but adaptive passes did NOT converge (8 passes, 306 tets total, 44 tets in copper) and only one frequency was solved without a sk…
- `artifacts/maxwell_v012/maxwell_3d_block_length40_control_100khz.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; Hardware remains NOT_RELEASED; no design release, fabri…
- `artifacts/maxwell_v012/maxwell_3d_block_thin_control_1p6mhz.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 失败/错误字段: failed_postchecks 非空(1) highest_frequency_within_20pct_of_analytic; Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.; Hardware remains NOT_RELEASED; no design release, fabri…
- `artifacts/maxwell_v012/session_cleanup_manifest.json` — 缺少明确 solved/is_solved=true 证据; 缺少有效 R_ac; 未记录清理信息
- `artifacts/validation/maxwell_validation_summary.json` — 缺少明确 solved/is_solved=true 证据; 未记录清理信息
- `artifacts/maxwell_via3d/via3d_live_summary.json` — 状态未通过: UNVERIFIED_LIVE; verified 标志为 false: verified_live; 未完成后验: multi-level mesh convergence (>=2 refinement levels); terminal current balance / power balance extraction; via-model low-frequency or DC point to re-confirm peak-vs-RMS amplitude convention; is_solver_result 非 true; 缺少 VERIFIED/VERIF…
- `artifacts/maxwell_via3d_validation/via3d_validation_summary.json` — 状态为失败/未验证: FAILED; verified_live 非 true; 存在失败/未求解 case: 3/4; mesh_convergence.all_passed 非 true（无网格收敛）; frequency_trend 未通过 (not_confirmed_increasing); 已执行 4 例仅 1 例求解; 失败/未求解 case: 400k_coarse (400000.0 Hz): Process '3dedy' terminated abnormally. It may have run out of memory or could have been kil…
- `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json` — 状态为失败/未验证: UNVERIFIED_LIVE; verified_live 非 true; 存在失败/未求解 case: 1/4; mesh_convergence.all_passed 非 true（无网格收敛）; frequency_trend 未通过 (not_confirmed_increasing); 已执行 3 例仅 2 例求解; 失败/未求解 case: 400k_fine (400000.0 Hz): runner FAILED at stage 'construct': Exception: Failed to start new AEDT gRPC session…
- `artifacts/plecs_live/llc_sim_dryrun_v015_pre_exec.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: BLOCKED, LISTENING; 执行标志为 false: live_simulation_executed
- `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json` — overall.live_simulation_executed=false（未产生实时仿真执行）; overall.simulation_result_received=false（无波形/结果返回）; 状态为 FAILED/UNVERIFIED: FAILED, FAILED, FAILED; 失败原因: plecs.simulate fault -34000: Simulation exceeded maximum runtime of 75 seconds (full 0.475 s header window).; plecs.simulate fault -34000: Simu…
- `artifacts/plecs_live/llc_sim_local_summary_v017.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED_LIVE_PARTIAL_WAVEFORM, UNVERIFIED; Returned Time/Values prove only that a live XML-RPC simulation response was parsed; convergence, tolerance, energy balance, model validity and physical accuracy were NOT checked.; Stat…
- `artifacts/plecs_live/llc_sim_plan_v015.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: BLOCKED, LISTENING; 执行标志为 false: live_simulation_executed
- `artifacts/plecs_live/llc_sim_run_local_v017.json` — 状态为未验证/失败: UNVERIFIED, LISTENING; 已执行但状态/verified 未给出通过证据
- `artifacts/plecs_live/llc_sim_run_long_v016.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: FAILED, LISTENING; 执行标志为 false: live_simulation_executed; 失败/错误字段: execution.error=plecs.simulate failed: XML-RPC fault -34000: Simulation error: Simulation excee…
- `artifacts/plecs_live/llc_sim_run_partial_v015.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: FAILED, LISTENING; 执行标志为 false: live_simulation_executed; 失败/错误字段: execution.error=plecs.simulate failed: XML-RPC fault -34000: Simulation error: Simulation excee…
- `artifacts/plecs_live/llc_sim_run_v015.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: FAILED, LISTENING; 执行标志为 false: live_simulation_executed; 失败/错误字段: execution.error=plecs.simulate failed: XML-RPC fault -34000: Simulation error: Simulation excee…
- `artifacts/plecs_live/probe_summary.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED, TIMEOUT, enabled; 执行标志为 false: live_simulation_executed; verified 标志为 false: verified_live; 失败/错误字段: port_check.error=TimeoutError: timed out
- `artifacts/plecs_live/rpc_transport_probe_v015.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED, LISTENING, enabled; 执行标志为 false: live_simulation_executed; verified 标志为 false: verified_live
- `artifacts/plecs_live/runtime_strategy_v018.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 状态为未验证/失败: UNVERIFIED_PLANNING_ONLY; 执行标志为 false: live_simulation_executed; Only one non-zero window (0.2 ms, 15.895 s simulate) has been observed; fixed overhead F and marginal slope cannot be separated from one point; linearity beyond 0.2 …
- `artifacts/plecs_live/signal_mapping_v018.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; No new PLECS run or RPC call was performed; this mapping is derived from the read-only model text, the V0.1.3 structure JSON and the recorded V0.1.7 CSV/summary.; 7 of 53 columns are independently corroborated by exact numeric agreement (col…
- `artifacts/plecs_live/waveform_analysis_contract_v016.json` — 未发现 live_simulation_executed/simulation_executed=true 证据; 执行标志为 false: live_simulation_executed; Offline contract for parsing, statistics, harmonics/THD estimation and trapezoidal v*i energy checks of waveform arrays/artifacts prepared for future PLECS LLC results. No PLECS R…
- `artifacts/plecs_llc16k_structure.json` — PLECS 模型结构/只读解析信息，非实时仿真求解结果（不作为求解成功证据）
- `artifacts/validation/maxwell_via_validation_summary.json` — 独立校验器总体状态 FAILED（VERIFIED 0 / UNVERIFIED_LIVE 1 / FAILED 1 / total 2）; problems 非空(6): via3d_live_summary.json: frequency_coverage UNVERIFIED: missing required frequency point(s) [400000.0] Hz for multi-frequency validation (observed: [100000.0] Hz; required: [100000.0, 400000.0] Hz); via3d_live_su…
- `artifacts/validation/dowell_vs_femm_ac_scan_v015.json` — 离线确定性对照（status=COMPLETED；无新求解器运行），本汇总保守保持 UNVERIFIED，不作为独立求解验证; 相对对称双面 1-D 平均 +57.21%、最大 +91.58%（全部高于双面 1-D）；相对单面 Dowell m=1 平均 signed +3.70%、平均绝对 23.49%、范围 -29.83%…+58.36%；落在两 1-D 参考之间 10/18，高于两者 8; 宽度趋势: 相邻宽度对 12 对中 F_R 递增 12/12；固定网格 18 点经验观察，不是通用设计规则; 1-D references (symmetric double-sided and D…
- `artifacts/analytical/core_loss_examples_v015.json` — L0 研究示例（非求解器新运行；使用 v013 厂商提取数据集，非验证设计输入、非材料数据验证、非设计放行）; 示例 6: in-domain 3 / 显式外推 2 / 拒绝 1；all_outcomes_match_expectations=True; Research-only L0 illustrations of classical sinusoidal Steinmetz evaluation from the v013 vendor dataset; they are not validated design inputs, not an accuracy claim and n…
- `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json` — 状态为失败/未验证: UNVERIFIED_LIVE; verified_live 非 true; campaign_complete 非 true; mesh_convergence.all_passed 非 true（无网格收敛）; frequency_trend 未通过 (None); 网格/频率收敛未完成：不得声称收敛（mesh_convergence.all_passed=False; frequency_trend.direction=not_confirmed_increasing）; 清理: 82 文件 / 536484779 B (all_removed=None)；进程清…
- `artifacts/validation/curated_benchmark_reproduction_v017.json` — 仅 1/10 条 L0 闭式复现（Siemens 过孔桶 DC 电阻），4 条仅单位/算术 sanity，5 条缺输入未复算；不是目标量验证或设计规则; 限制: The single REPRODUCED_L0 check covers only an ideal 1-D isothermal DC copper barrel with uniform current density; pads/planes, via arrays, skin/proximity effects and temperature d…; 限制: The single REPRODUCED_L0 check c…
- `artifacts/validation/fbw_external_trends_v017.json` — 外部参考趋势仅无量纲/描述性分析，缺几何/激励/维度，不是 PM-DOS 验证、FEMM 复现或训练/设计放行依据; 限制: External third-party ANSYS Maxwell SolidLoss exports: not produced, rerun, reviewed or validated by PM-DOS; status stays UNVERIFIED_EXTERNAL_REFERENCE and hardware NOT_RELEASED.; 限制: Solver dimensionality/type, excitation, current, term…
- `artifacts/analytical/llc_fha_budget_examples_v017.json` — 研究级理想解析示例 + 显式 illustrative 假设；非 PLECS 波形/实验验证、非设计放行；波形/单频 FHA/磁芯形状等失配已记录; 限制: Research-only illustrative L0/L1 coupling (V0.1.7); not a PLECS waveform reproduction, not a converged time-domain simulation, not experimental validation and not a design release…; 限制: FHA currents are single-frequency …
- `artifacts/analytical/thermal_dynamic_examples_v017.json` — 仅单节点线性恒物性集总模型；瞬态参数为显式合成，仅稳态并联为 curated sanity；非实测/FEA/热签核; 限制: Research-only L0 analytical first-order lumped thermal building blocks, steady-state via-array/series-parallel resistance combinations and worked examples; not a thermal design re…; 限制: The transient model is a single-node first-order l…
- `artifacts/models/via-coupon-kgeom-dc/v004_candidate/evaluation.json` — 隔离研究候选（CANDIDATE_RESEARCH_ONLY），未写主 DB/未晋级/未关闭 KI-14；仅 L2 FEMM 2-D DC，样本有限; 限制: Isolated research-candidate experiment only: the candidate is NOT inserted into the main DB, NOT promoted to RELEASED_RESEARCH, and the frozen v003 model/evaluation/history are un…; 限制: The candidate's KI-14 repair reli…
- `artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json` — BLOCKED：可用物理内存 <5GB 门槛，真实 DC Conduction 未执行；无任何 R_dc/电流/功率结果；非求解失败/非验证; 限制: Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; NOT a transformer, winding or full PCB stackup.; 限制: Single coarse mesh (0.20 mm max edge inside copper, 150k max elements) identical to V0.1…
- `artifacts/validation/maxwell_terminal_balance_v018.json` — 现有 V0.1.4–17 全部 9 个 SOLVED case 无端子电流/电压/复功率数据；仅 R_ac=2P/I² 可独立重算一致；端子平衡 UNVERIFIED
- `artifacts/maxwell_winding_core_plan_v018.json` — Maxwell A 焊盘/B 绕组/C 磁芯/D 热耦合分阶段方案与预算/门限，全部 executed=False；实体螺旋/磁材/热求解均未执行; 限制: PLAN ONLY: zero new solver runs in V0.1.18; every case/operation/gate is unexecuted and evaluated=False; no design release.; 限制: Budgets are planning estimates scaled from 2via coupon history (179100/303940 elements, 2 p…
- `artifacts/plecs_live/runtime_strategy_v018.json` — 仅规划与估算，非收敛/稳态/物理验证；G1–G8 门禁未满足，硬件 NOT_RELEASED; 限制: Only one non-zero window (0.2 ms, 15.895 s simulate) has been observed; fixed overhead F and marginal slope cannot be separated from one point; linearity beyond 0.2 ms is unverifi…; 限制: F scenarios 0/2/5/10/15 s are illustrative; F is bounded only…
- `artifacts/analytical/insulation_emc_examples_v018.json` — 仅 L0 教科书公式与显式合成示例，非绝缘/局放/EMC/安规签核或放行；无默认材料或标准限值; 限制: L0 research prototype only: explicit caller-supplied inputs and textbook arithmetic; not insulation coordination, not partial-discharge or dielectric-withstand qualification, not …; 限制: No standards/regulatory limit values, material relative perm…
- `artifacts/data_factory/ac_coupled_research_v018/manifest.json` — 独立 AC 与耦合 N=20 研究数据集（research-only，非训练集/非生产 AC 适配器）; 限制: 两个文件均为 research-only 快照；硬件状态 NOT_RELEASED，任何结果都不是可制造、绝缘合格、热合格或可安全上电的依据。; 限制: AC 行只来自孤立 2-D 平面 FEMM 时谐研究样本（单箔、两片反向电流箔、四层叠层）；不是生产 AC 适配器，不是完整变压器/绕组模型，不含磁芯/过孔/3-D/端部效应，且不定义训练划分。
- `artifacts/models/coupled-layout-research-v018/evaluation.json` — 仅 12 点探索性研究候选，UNVERIFIED_RESEARCH_ONLY；无独立验证集/无 L4，不能用于设计/放行; 限制: Only 12 layouts exist, one FEMM coupled 2-D DC 0 Hz solve per layout; no replicate solves, so pure measurement/mesh/discretisation error cannot be separated from model error.; 限制: Only 3 design factors vary (pattern rect/staggered, c…
- `artifacts/workflows/l4_package_template_v018.json` — L4 低能量实验就绪包（TEMPLATE_NOT_MEASUREMENT）；真实 L4=0，硬件 NOT_RELEASED; 限制: TEMPLATE_NOT_MEASUREMENT: no experiment was executed, no instrument was read, no coupon was built and no power was applied in producing this package.; 限制: Real L4 measurement data in the repository and primary database remain 0; eve…
- `artifacts/validation/analytical_hardening_loss_llc_v018.json` — 仅离线软件边界加固/测试记录，非实测或求解器证据
- `artifacts/validation/waveform_hardening_v018.json` — 仅离线软件边界加固/测试记录，非实测或求解器证据
- `artifacts/validation/test_isolation_audit_v018.json` — 测试隔离/可移植性审计记录（发现 CRLF/清单/硬编码路径等风险，非验证通过结论）; 限制: Static AST/taint heuristics; dynamic aliasing, helper return flows and runtime monkeypatching may evade detection.; 限制: No tests, solvers, git commands or network calls are executed by this audit.
- `datasets/external/mas_examples/copper_wire_material.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/mas_examples/foil_0.02_0.0001.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/mas_examples/planar_wire_schema.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/mas_examples/rectangular_0.0014_0.004.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/planar3d/sources/ansys-pyetk/EI_planar_rectangular.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/planar3d/sources/ansys-pyetk/EP_planar_rectangular.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/planar3d/sources/ansys-pyetk/RM_planar_rectangular.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_results.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/planar3d/sources/litzgen/paper_coil.json` — 缺少 provenance 字段的记录 1/1
- `datasets/external/manifest_v013.json` — 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证
- `datasets/literature/oa_benchmark_manifest_v015.json` — 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证
- `datasets/literature/oa_benchmark_manifest_v017.json` — 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证
- `datasets/literature/oa_benchmark_manifest_v018.json` — 清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证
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
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | subkind | ac_magnetics_probe | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | subkind | airbox_sensitivity_v015 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | solves_solved | 12 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | expanded_60x40_max_abs_rel_change_r_ac | 0.0077139 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | extra_large_80x50_max_abs_rel_change_r_ac | 0.0085921 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | width_trend_robust_to_airbox | true | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | frequencies_hz | 1 MHz | status=VERIFIED_LIVE_AC_1MHZ_MESH; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | r_ac_ohm | 104.2 mΩ | status=VERIFIED_LIVE_AC_1MHZ_MESH; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | r_dc_ohm | 68.41 mΩ | status=VERIFIED_LIVE_AC_1MHZ_MESH; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | r_ac_over_r_dc | 1.5234 | status=VERIFIED_LIVE_AC_1MHZ_MESH; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | r_ac_ohm@1 MHz | 0.10422 | status=VERIFIED_LIVE_AC_1MHZ_MESH; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | subkind | foil_1mhz_mesh_v017 | status=VERIFIED_LIVE_AC_1MHZ_MESH; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | frequencies_hz | 100 kHz, 400 kHz, 1 MHz | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | r_ac_ohm | 73.75 mΩ | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | r_dc_ohm | 68.41 mΩ | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | r_ac_over_r_dc | 1.5005 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | r_ac_ohm@100 kHz | 0.073751 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | r_ac_ohm@1 MHz | 0.10396 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | r_ac_ohm@400 kHz | 0.089111 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | fine_nodes | 16083 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | fine_elements | 31919 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | coarse_nodes | 9487 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | subkind | foil_1mhz_v016 | status=VERIFIED_LIVE_AC_1MHZ; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_ohm | 40.41 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_dc_ohm | 34.48 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_over_r_dc | 1.172 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_ohm@100 kHz | 0.040412 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_ohm@400 kHz | 0.050312 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | subkind | foil_scan_v014 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | cases_solved | 18 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_over_r_dc_range_100khz | [1.172, 2.1149] | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | r_ac_over_r_dc_range_400khz | [1.4592, 4.1379] | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | width_trend | {'pairs_checked': 12, 'narrower_higher_pairs': 0, 'wider_higher_pairs': 12, 'preregistered_hypothesis_all_ok': False, 'preregistered_hypothesis': 'narrower foil -> larger or equal edge crowding (R_ac… | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | frequency_monotonic | {'pairs_checked': 9, 'pairs_satisfied': 9, 'all_ok': True} | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | frequencies_hz | 25 kHz, 50 kHz, 100 kHz, 200 kHz, 400 kHz, 800 kHz, …+1 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | r_ac_ohm | 5.864 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | r_dc_ohm | 4.532 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | r_ac_over_r_dc | 1.2939 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | r_ac_ohm@25 kHz | 0.0058639 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | r_ac_ohm@50 kHz | 0.0067031 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | r_ac_ohm@100 kHz | 0.0079837 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | r_ac_ohm@200 kHz | 0.010284 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | subkind | freq_sweep_100c_v017 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | frequencies_hz | 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | subkind | mesh_convergence_v015 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | cases_converged | 2 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | max_finest_two_abs_rel_change | 0.0026009 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | convergence_threshold_rel | 0.01 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | by_case | [{'case_id': 'w10mm_t0p5mm_f400khz', 'levels_planned': 4, 'levels_recorded': 4, 'levels_solved': 4, 'levels_valid': 4, 'mesh_copper_levels_mm': '<list len=4>', 'nodes': '<list len=4>', 'elements': '<… | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | r_ac_ohm | 6.2 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | r_dc_ohm | 3.448 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | r_ac_over_r_dc | 1.7981 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | subkind | multilayer_gap_sweep_v017 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | frequencies_hz | 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | r_ac_ohm | 20 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | r_dc_ohm | 3.448 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | r_ac_over_r_dc | 5.8005 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | subkind | multilayer_mesh_400k_v017 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | r_ac_ohm | 20 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | r_dc_ohm | 3.448 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | r_ac_over_r_dc | 5.8005 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | subkind | multilayer_mesh_v016 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | subkind | multilayer_scan_v015 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | cases_solved | 6 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | f_r_by_frequency_khz | {'100': {'femm_block_f_r': 4.978352440603433, 'femm_interleaved_f_r': 1.8811764063250054, 'dowell_block_f_r': 7.100829831783679, 'dowell_interleaved_f_r': 2.3553389420275654, 'femm_interleaved_reduct… | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | mesh_check | {'tolerance': 0.03, 'all_within_limit': True, 'max_abs_rel_diff_per_layer_r_ac': 0.002421061942086807, 'max_rel_diff_r_ac_total_coarse_vs_fine': 0.002215293985575898} | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | r_ac_ohm | 6.633 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | r_dc_ohm | 3.448 mΩ | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | r_ac_over_r_dc | 1.9238 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | r_ac_ohm@100 kHz | 0.0066332 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | r_ac_ohm@400 kHz | 0.012832 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | subkind | temperature_sweep_v016 | status=VERIFIED_LIVE_AC; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | frequencies_hz | 100 kHz, 400 kHz, 100 MHz, 400 MHz | status=VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | r_ac_ohm | 0.5581 mΩ | status=VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | r_dc_ohm | 0.1379 mΩ | status=VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | r_ac_over_r_dc | 4.0465 | status=VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | subkind | two_foil_convergence_v016 | status=VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | frequencies_hz | 100 kHz, 400 kHz | status=VERIFIED_LIVE_AC_2D_TWO_FOIL; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | subkind | two_foil_proximity_v015 | status=VERIFIED_LIVE_AC_2D_TWO_FOIL; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | maxwell_comparison | [{'frequency_hz': 100000.0, 'femm_case_id': 'ac_100khz_fine', 'femm_r_ac_over_r_dc': 1.9250285743759141, 'maxwell_r_ac_over_r_dc': 1.8968865207249999, 'r_ac_over_r_dc_rel_diff': 0.014835918408107105,… | status=VERIFIED_LIVE_AC_2D_TWO_FOIL; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | validation_checks_total | 44 | status=VERIFIED_LIVE_AC_2D_TWO_FOIL; validation_checks_failed=None |
| `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc | 0.039949 | status=VERIFIED_LIVE_AC_2D_TWO_FOIL; validation_checks_failed=None |
| `artifacts/validation/ac_model_comparison_v015.json` | matched_count | 4 | status=VERIFIED; checks_failed=None; gating_total=12 |
| `artifacts/validation/ac_model_comparison_v015.json` | max_relative_difference | 0.041052 | status=VERIFIED; checks_failed=None; gating_total=12 |
| `artifacts/validation/ac_model_comparison_v015.json` | mean_absolute_relative_difference | 0.024876 | status=VERIFIED; checks_failed=None; gating_total=12 |
| `artifacts/validation/ac_model_comparison_v015.json` | checks_total | 17 | status=VERIFIED; checks_failed=None; gating_total=12 |
| `artifacts/validation/ac_model_comparison_v015.json` | checks_gating_total | 12 | status=VERIFIED; checks_failed=None; gating_total=12 |
| `artifacts/validation/ac_model_comparison_v015.json` | matched_comparisons | [{'pair_family': 'single_foil_vs_maxwell_single_block', 'frequency_hz': 100000.0, 'frequency_label': '100 kHz', 'femm_source': 'ac_crosscheck_femm2d', 'femm_case_id': 'w5_d20_ac_100khz_fine', 'maxwel… | status=VERIFIED; checks_failed=None; gating_total=12 |
| `artifacts/validation/ac_model_comparison_v015.json` | one_d_applicability | {'n_points': 18, 'vs_two_sided_symmetric': {'min': 0.1716963599112143, 'max': 0.9157969810069928, 'mean_abs': 0.5721020824035631, 'max_abs': 0.9157969810069928, 'min_case': 'w5mm_t0p1mm_f100khz', 'ma… | status=VERIFIED; checks_failed=None; gating_total=12 |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | ood_family | r4_staggered | status=VERIFIED_OOD_REJECTED; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION; fallback=True |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | k_geom_target_femm | 1.3293 | status=VERIFIED_OOD_REJECTED; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION; fallback=True |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | k_geom_pred_observation_only | 1.4302 | status=VERIFIED_OOD_REJECTED; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION; fallback=True |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | hard_prediction_rel_error_pct | 7.5934 | status=VERIFIED_OOD_REJECTED; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION; fallback=True |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | fallback_to_real_simulation | true | status=VERIFIED_OOD_REJECTED; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION; fallback=True |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | feature_domain | {'in_domain': False, 'outside_z': 1.4621173196318522, 'outside_z_limit': 1.0, 'outside_features': ['n_rows'], 'n_training_samples_used': 32} | status=VERIFIED_OOD_REJECTED; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION; fallback=True |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | raw_param_domain | {'in_domain': False, 'outside': ['n_rows'], 'n_outside': 1} | status=VERIFIED_OOD_REJECTED; decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION; fallback=True |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | record_count | 41 | records=41; nonempty=41; provenance=41 |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | nonempty_records | 41 | records=41; nonempty=41; provenance=41 |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | provenance_records | 41 | records=41; nonempty=41; provenance=41 |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | provenance_ratio | 1 | records=41; nonempty=41; provenance=41 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | record_count | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | nonempty_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | provenance_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v014.jsonl` | provenance_ratio | 1 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v015.jsonl` | record_count | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v015.jsonl` | nonempty_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v015.jsonl` | provenance_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v015.jsonl` | provenance_ratio | 1 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v016.jsonl` | record_count | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v016.jsonl` | nonempty_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v016.jsonl` | provenance_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v016.jsonl` | provenance_ratio | 1 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v017.jsonl` | record_count | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v017.jsonl` | nonempty_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v017.jsonl` | provenance_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v017.jsonl` | provenance_ratio | 1 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v018.jsonl` | record_count | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v018.jsonl` | nonempty_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v018.jsonl` | provenance_records | 10 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/curated_benchmark_points_v018.jsonl` | provenance_ratio | 1 | records=10; nonempty=10; provenance=10 |
| `datasets/literature/oa_benchmark_extracts_v015.jsonl` | record_count | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v015.jsonl` | nonempty_records | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v015.jsonl` | provenance_records | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v015.jsonl` | provenance_ratio | 1 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v017.jsonl` | record_count | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v017.jsonl` | nonempty_records | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v017.jsonl` | provenance_records | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v017.jsonl` | provenance_ratio | 1 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v018.jsonl` | record_count | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v018.jsonl` | nonempty_records | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v018.jsonl` | provenance_records | 48 | records=48; nonempty=48; provenance=48 |
| `datasets/literature/oa_benchmark_extracts_v018.jsonl` | provenance_ratio | 1 | records=48; nonempty=48; provenance=48 |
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
| `datasets/external/planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json` | record_count | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json` | nonempty_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json` | provenance_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json` | provenance_ratio | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/planar3d_benchmarks_v015.json` | record_count | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/planar3d_benchmarks_v015.json` | nonempty_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/planar3d_benchmarks_v015.json` | provenance_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/external/planar3d_benchmarks_v015.json` | provenance_ratio | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | record_count | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | nonempty_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | provenance_records | 1 | records=1; nonempty=1; provenance=1 |
| `datasets/literature/openalex_planar_summary_v013.json` | provenance_ratio | 1 | records=1; nonempty=1; provenance=1 |

## 8. 清理汇总（artifact 自报）与限制

- 清理清单记录: 29 项；合计 889 文件 / 3528384203 B（3528.384 MB）；先前失败尝试单列 34 文件 / 198762617 B（含先前尝试合计 3727.147 MB）；all_records_ok=True

| 路径 | 类别 | 状态 | 文件数 | 字节数 | 清理状态 | 备注 |
|---|---|---|---:|---:|---|---|
| `artifacts/maxwell_v012/ac_crosscheck_femm2d.json` | maxwell_result | UNVERIFIED | 18 | 29810157 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/maxwell_v012/maxwell_3d_block_eddy.json` | maxwell_result | UNVERIFIED | 37 | 63088586 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/maxwell_v012/maxwell_3d_block_eddy_coarse_100khz.json` | maxwell_result | UNVERIFIED | 57 | 656664 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/maxwell_v012/maxwell_3d_block_length40_control_100khz.json` | maxwell_result | UNVERIFIED | 36 | 99163706 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/maxwell_v012/maxwell_3d_block_thin_control_1p6mhz.json` | maxwell_result | UNVERIFIED | 38 | 40871795 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/maxwell_v012/maxwell_3d_two_foils.json` | maxwell_result | VERIFIED | 37 | 130762807 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/maxwell_via3d/via3d_live_summary.json` | maxwell_via3d_live | UNVERIFIED | 40 | 268257419 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/maxwell_via3d_validation/via3d_validation_summary.json` | maxwell_via3d_validation | UNVERIFIED | 89 | 268629673 | ok=True | — |
| `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` | maxwell_via3d_validation | VERIFIED | 123 | 1178122327 | ok=True | 另含先前失败尝试 6 文件 / 29802 B |
| `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | femm_ac_probe | VERIFIED | 8 | 17319036 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | femm_ac_probe | VERIFIED | 24 | 58469068 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | femm_ac_probe | VERIFIED | 24 | 72815015 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | femm_ac_probe | VERIFIED | 24 | 70848300 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | femm_ac_probe | VERIFIED | 36 | 49219197 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | femm_ac_probe | VERIFIED | 32 | 35863389 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | femm_ac_probe | VERIFIED | 16 | 42096862 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | femm_ac_probe | VERIFIED | 16 | 93090651 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | femm_ac_probe | VERIFIED | 16 | 145614641 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | femm_ac_probe | VERIFIED | 16 | 145614279 | ok=True | 另含先前失败尝试 16 文件 / 142325989 B; attempt_2_after_script_finalization |
| `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | femm_ac_probe | VERIFIED | 12 | 56406826 | ok=True | 另含先前失败尝试 12 文件 / 56406826 B; second full run (script update with interpretation text); failed after all 6 cases solved during manifest collection wit |
| `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | femm_ac_probe | VERIFIED | 28 | 31629183 | ok=True | — |
| `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | femm_ac_probe | VERIFIED | 18 | 58313602 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | femm_ac_probe | VERIFIED | 12 | 28181610 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json` | plecs_live_attempt_summary | UNVERIFIED | 2 | 201824 | ok=True; deleted_after_hash_manifest | — |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | ood_family_check | VERIFIED | 3 | 457145 | ok=True | — |
| `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json` | maxwell_via3d_validation | UNVERIFIED | 82 | 536484779 | ok=True | — |
| `artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json` | v017_additional_heldout | VERIFIED | 15 | 2184632 | ok=True | — |
| `artifacts/models/via-coupon-kgeom-dc/multifamily_femm_check_v018.json` | v018_multifamily | VERIFIED | 30 | 4211030 | ok=True | — |
| `artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json` | v018_maxwell_dc | UNVERIFIED | 0 | 0 | ok=True | — |

- 字节/文件数来自各 artifact 自身记录的清理清单（原始文件已哈希后删除，无法从本汇总重新读取或复算哈希）。
- 每个 scanned item 仅计一次；prior_failed_attempts 单列（如 multilayer_scan_v015 先前已解算尝试 MemoryError 清理）。
- PLECS attempt summary 聚合其 runs 的临时副本清理，底层 run JSON 不重复计入。
- 仅覆盖本汇总扫描到的 item；数据集下载/OA PDF/GitHub 临时目录等其它清理不在本表。

### 口径与限制

- 本汇总只读解析紧凑 JSON/JSONL/Markdown 摘要，不重跑任何 FEMM/Maxwell/PLECS 求解器，不修改任何源文件，也不覆盖除 `new_data_summary.json/.md` 之外的产物。
- `VERIFIED_LIVE`/`VERIFIED_LIVE_AC` 等源声明只按其自身证据与状态映射；`FAILED`/`UNVERIFIED_LIVE`/`UNVERIFIED`/仅离线对照不会被升级为 `VERIFIED`（例如 via3d 验证 campaign 为 `FAILED`，独立校验器总体 `FAILED`，PLECS 仿真 `FAILED`；V0.1.6 可选产物状态以各自 item 为准）。
- 所有 FEMM AC 探针/扫描均为 2-D 有限宽研究 coupon（无 3-D 端接/过孔/磁芯/热/实验校准），Maxwell 3D 为 coupon 级；任何结果均不代表硬件放行，硬件保持 `NOT_RELEASED`。
- 清理字节/文件数来自各 artifact 自报清单，原始文件已删除，无法在本汇总中重新哈希核实；`prior_failed_attempts` 与聚合来源按注释去重。
- 缺失的可选 V0.1.5/V0.1.6 产物记录为 `NOT_FOUND` 且 `availability=NOT_AVAILABLE`（如 `artifacts/maxwell_via3d_validation_v016/*.json`、`artifacts/data_factory/femm_ac_probe/*_v016.json` 等），不导致脚本失败。
