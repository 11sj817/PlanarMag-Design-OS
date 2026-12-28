# FEMM 2-D 交流单铜箔多档铜网格收敛研究（mesh_convergence_v015，L2）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 8/8 planned copper-mesh run(s) across 2 representative case(s) (skipped=0); every recorded level passed per-level gating checks (finite positive values, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity), nodes and elements strictly grew at every adjacent coarse->fine copper-mesh level, and on the finest two executed copper meshes |dR_ac|/R_ac <= 1% for every case. VERIFIED_LIVE_AC covers only this bounded 2-D single-foil copper-mesh convergence study.
- 生成时间（UTC）：`2026-12-28T12:28:32.819211+00:00`；总耗时 131.9 s（case 求解阶段 29.3 s；会话/锁等待及 FEMM 启动 102.4 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；每个档位调用真实 `ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁）
- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外侧 `A = 0`；**L2 研究网格收敛数据，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**
- 数据：`mesh_convergence_v015.json`（同目录）；本文件由 `scripts/run_femm_ac_mesh_convergence.py` 根据该 JSON 自动生成

## 模型、网格档位与收敛判据

- 代表 case：w10mm_t0p5mm_f400khz（w = 10 mm × t = 0.5 mm，f = 400 kHz）；w5mm_t0p5mm_f400khz（w = 5 mm × t = 0.5 mm，f = 400 kHz）
- 铜箔块网格档位（粗→细，逐档细化）：0.03 / 0.02 / 0.012 / 0.008 mm；空气网格固定 0.5 mm（不参与收敛判定，所有档位相同）；FEMM automesh=0、最大单元尺寸法、最小角 30°、精度 1e-09
- 参考趋肤深度（400 kHz，ρ = 1.724e-08 Ω·m，μr = 1）：δ = 104.49 µm；各档最大单元尺寸 = 0.287δ（≈16.7 单元/厚度） / 0.191δ（≈25.0 单元/厚度） / 0.115δ（≈41.7 单元/厚度） / 0.077δ（≈62.5 单元/厚度）
- 几何：铜箔居中于 30 mm × 20 mm 空气盒；挤出深度 depth = 1 m（深度 1000 mm）；外边界 A = 0
- 材料/激励：ρ = 1.724e-08 Ω·m（20 °C 固定值，无热求解）→ σ = 58.0046 MS/m；μr = 1；串联单匝、峰值电流 1 A；R_dc 取 0 Hz 解析式 ρ·depth/(w·t)
- 预注册判据：最细两档 R_ac 相对变化 |R_ac(细) − R_ac(较粗)| / R_ac(细) ≤ 1%；网格增长有效 = 至少 3 档有效结果且每对相邻粗→细档的节点数与单元数都严格增长；converged = 该 case 所有已记录档位求解且校验通过 且 网格增长有效 且 最细两档满足阈值
- 计划/执行：计划 8 个档位运行，实际记录 8 个，跳过 0 个；时间盒 210 s（从取得 FEMM 会话后计时，锁等待单独记录）；运行顺序：case-major, copper mesh coarse->fine within each case (primary 10 x 0.5 mm case first)

## 逐档真实 FEMM 求解结果

| case | 铜网格(mm) | 节点/单元 | Re(Z)=R_ac (Ω) | Im(Z)=X (Ω) | R_ac/R_dc | 1-D 对称平板 | Dowell m=1 | vs 对称1-D | vs Dowell | KCL残差 | 功率残差 | solve(s) | total(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| w10mm_t0p5mm_f400khz | 0.03 | 12097/23947 | 0.0128553 | 0.780223 | 3.7283 | 2.3553 | 4.7846 | +58.29% | -22.08% | 0.00e+00 | 1.54e-09 | 0.52 | 1.27 |
| w10mm_t0p5mm_f400khz | 0.02 | 21336/42424 | 0.0128325 | 0.780274 | 3.7217 | 2.3553 | 4.7846 | +58.01% | -22.21% | 0.00e+00 | 3.74e-10 | 1.00 | 1.98 |
| w10mm_t0p5mm_f400khz | 0.012 | 48266/96281 | 0.0127856 | 0.780332 | 3.7081 | 2.3553 | 4.7846 | +57.43% | -22.50% | 0.00e+00 | 2.88e-10 | 4.16 | 6.11 |
| w10mm_t0p5mm_f400khz | 0.008 | 98060/195873 | 0.0127524 | 0.780457 | 3.6985 | 2.3553 | 4.7846 | +57.03% | -22.70% | 0.00e+00 | 1.56e-09 | 6.11 | 9.55 |
| w5mm_t0p5mm_f400khz | 0.03 | 8168/16092 | 0.0232113 | 1.08667 | 3.3659 | 2.3553 | 4.7846 | +42.91% | -29.65% | 0.00e+00 | 2.94e-10 | 0.41 | 1.01 |
| w5mm_t0p5mm_f400khz | 0.02 | 12911/25578 | 0.0231523 | 1.08657 | 3.3573 | 2.3553 | 4.7846 | +42.54% | -29.83% | 0.00e+00 | 1.28e-09 | 0.56 | 1.23 |
| w5mm_t0p5mm_f400khz | 0.012 | 26201/52153 | 0.0230975 | 1.0866 | 3.3494 | 2.3553 | 4.7846 | +42.20% | -30.00% | 0.00e+00 | 1.99e-09 | 1.45 | 2.52 |
| w5mm_t0p5mm_f400khz | 0.008 | 51640/103028 | 0.0230629 | 1.0868 | 3.3444 | 2.3553 | 4.7846 | +41.99% | -30.10% | 0.00e+00 | 6.99e-10 | 3.55 | 5.60 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（复相量，峰值电流 1 A）；`R_ac = Re(V/I)`，`X = Im(V/I)`；每档原始复 V/I 见 JSON 的 `cases[].levels[].circuit`。AC 下 FEMM 电阻损耗块积分（类型 4）为峰值电流对应的时间平均损耗 `0.5·Re(V·I*)`。1-D 参考为无限宽平板：对称双面场 `Re[(z/2)coth(z/2)]` 与单面 Dowell m=1 `Re[z·coth z]`，`z = (1+j)·t/δ`；仅作信息性对照，不作门控。

## 相邻档相对变化与网格增长（粗→细）

| case | 粗→细 (mm) | R_ac 粗 (Ω) | R_ac 细 (Ω) | abs(ΔR_ac)/R_ac(细) | 带符号变化 | 节点增长 | 单元增长 | 逐档增长 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| w10mm_t0p5mm_f400khz | 0.03 → 0.02 | 0.01285527 | 0.01283245 | 0.178% | -0.178% | 12097 → 21336 (×1.764) | 23947 → 42424 (×1.772) | 是 |
| w10mm_t0p5mm_f400khz | 0.02 → 0.012 | 0.01283245 | 0.01278557 | 0.367% | -0.367% | 21336 → 48266 (×2.262) | 42424 → 96281 (×2.269) | 是 |
| w10mm_t0p5mm_f400khz | 0.012 → 0.008 | 0.01278557 | 0.0127524 | 0.260% | -0.260% | 48266 → 98060 (×2.032) | 96281 → 195873 (×2.034) | 是 |
| w5mm_t0p5mm_f400khz | 0.03 → 0.02 | 0.02321131 | 0.02315226 | 0.255% | -0.255% | 8168 → 12911 (×1.581) | 16092 → 25578 (×1.589) | 是 |
| w5mm_t0p5mm_f400khz | 0.02 → 0.012 | 0.02315226 | 0.02309747 | 0.237% | -0.237% | 12911 → 26201 (×2.029) | 25578 → 52153 (×2.039) | 是 |
| w5mm_t0p5mm_f400khz | 0.012 → 0.008 | 0.02309747 | 0.02306291 | 0.150% | -0.150% | 26201 → 51640 (×1.971) | 52153 → 103028 (×1.975) | 是 |

## 收敛判定（最细两档，阈值 1%）

| case | 最细两档 (mm) | 节点 粗→细 | 单元 粗→细 | R_ac 粗 (Ω) | R_ac 细 (Ω) | 最细两档相对变化 | 满足阈值 | 网格增长有效 | 收敛 converged |
|---|---:|---:|---:|---:|---:|---:|---|---|---|
| w10mm_t0p5mm_f400khz | 0.012 → 0.008 | 48266 → 98060 | 96281 → 195873 | 0.01278557 | 0.0127524 | 0.260% | 是 | 是 | 是 |
| w5mm_t0p5mm_f400khz | 0.012 → 0.008 | 26201 → 51640 | 52153 → 103028 | 0.02309747 | 0.02306291 | 0.150% | 是 | 是 | 是 |

- 汇总：2/2 个 case 收敛（all_cases_converged=True）；网格增长有效 2/2；最细两档最大相对变化 0.260%（阈值 1%）
- w10mm_t0p5mm_f400khz：有效档位 4/4（计划 4）；相邻档 3/3 对节点与单元均严格增长（nodes_strictly_increasing=True，elements_strictly_increasing=True）；mesh_refinement_effective=True，converged=True
  - 相邻档相对变化幅度序列：0.178% → 0.367% → 0.260%（幅度严格递减=False）；R_ac 随网格细化方向一致=True（signed: -0.178% → -0.367% → -0.260%）；幅度并非严格递减，收敛判定只依据预注册的最细两档阈值与逐档网格增长，不作外推
- w5mm_t0p5mm_f400khz：有效档位 4/4（计划 4）；相邻档 3/3 对节点与单元均严格增长（nodes_strictly_increasing=True，elements_strictly_increasing=True）；mesh_refinement_effective=True，converged=True
  - 相邻档相对变化幅度序列：0.255% → 0.237% → 0.150%（幅度严格递减=True）；R_ac 随网格细化方向一致=True（signed: -0.255% → -0.237% → -0.150%）

## 与 1-D 参考的偏差（信息性，不作门控）

- w10mm_t0p5mm_f400khz（最细档 0.008 mm）：R_ac/R_dc = 3.6985；相对双面对称 1-D 平板 2.3553 偏高 +57.03%，相对单面 Dowell m=1 4.7846 偏差 -22.70%；between_1d_brackets=True
- w5mm_t0p5mm_f400khz（最细档 0.008 mm）：R_ac/R_dc = 3.3444；相对双面对称 1-D 平板 2.3553 偏高 +41.99%，相对单面 Dowell m=1 4.7846 偏差 -30.10%；between_1d_brackets=True

解读：有限宽孤立铜箔存在 2-D 边缘电流拥挤，而 1-D 平板参考假设无限宽、场沿宽度均匀，因此与 1-D 的偏差是预期现象；这些 1-D 数值只作物理合理性旁证，不参与收敛或状态判定。

## 校验汇总（决定状态的门控项）

- 已解档位逐档门控通过：2/2 个 case 收敛，all_solved_levels_passed=True（共 8 个已解档位）
- 最大 KCL 电流残差 0.00e+00（限值 1e-05）；最大块电流 KCL 残差 1.24e-10（限值 1e-05）；最大功率恒等式残差 1.99e-09（限值 1e-05）；最大 V/I 复读数一致性残差 0.00e+00
- 耗时：已解档位 FEMM solve 合计 17.75 s，单档 run total 合计 29.26 s，单档最大 total 9.55 s；会话/锁等待 102.38 s，case 阶段 29.26 s，总耗时 131.92 s
  - w10mm_t0p5mm_f400khz：solve 合计 11.79 s，run total 合计 18.90 s
  - w5mm_t0p5mm_f400khz：solve 合计 5.96 s，run total 合计 10.35 s

## 与 foil_scan_v014 的重叠复现检查（0.020 mm 档，只读）

- `foil_scan_v014.json` 只读：sha256 前/后一致 unchanged=True；v014 状态 `VERIFIED_LIVE_AC`；overlap available=True

| case | run | 网格(mm) | R_ac v015 (Ω) | R_ac v014 (Ω) | 相对差 | 节点 v015/v014 | 单元 v015/v014 | 网格计数一致 |
|---|---|---:|---:|---:|---:|---:|---:|---|
| w10mm_t0p5mm_f400khz | w10mm_t0p5mm_f400khz_mc0p020mm | 0.02 | 0.012832453 | 0.012832453 | +0.0000% | 21336/21336 | 42424/42424 | 是 |
| w5mm_t0p5mm_f400khz | w5mm_t0p5mm_f400khz_mc0p020mm | 0.02 | 0.023152262 | 0.023152262 | +0.0000% | 12911/12911 | 25578/25578 | 是 |

- 说明：same (w, t, f) and same 0.020 mm copper / 0.5 mm air mesh as foil_scan_v014; reproducibility check of the reused ac_probe model, not a convergence proof；max_abs_rel_diff = 0.000e+00，all_mesh_counts_match=True

## 原始文件与清理

- 临时目录 `D:\Temp\19863\opencode\femm_ac_mesh_conv_tmp`（运行子目录 `run_1tbyy6xh`）：16 个 .fem/.ans 文件，共 42096862 字节（40.15 MiB）；全部删除：`True`；运行目录仍存在：`False`；临时根目录已删除：`True`；临时根目录仍存在：`False`；completed：`True`
- 每个档位的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].levels[].raw_files` 及 `raw_cleanup.files`。

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.
- No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary closes the return flux, so winding-window proximity effect is not represented.
- Only the copper block mesh is refined (0.03 / 0.02 / 0.012 / 0.008 mm, coarse -> fine); the air mesh is fixed at 0.500 mm and the air-box / outer-boundary discretisation is NOT part of this convergence study. FEMM automesh (automesh=0, max element size) adapts locally, so node/element growth is not a uniform h-refinement ratio.
- Convergence threshold 1.00% on |R_ac(finest) - R_ac(second_finest)| / R_ac(finest) is a pre-registered practical study criterion, not a universal FEMM accuracy guarantee; no Richardson extrapolation or grid-convergence index (GCI) is computed, and a flat two-finest curve does not prove the exact continuum value.
- Only 2 representative single-frequency case(s) at 400 kHz / 0.5 mm thickness family (w10mm_t0p5mm_f400khz = 10 mm x 0.5 mm at 400 kHz; w5mm_t0p5mm_f400khz = 5 mm x 0.5 mm at 400 kHz); no convergence claim is made for 100 kHz, 0.1 mm thin foils, 20 mm widths or other geometries.
- R_dc is the 0 Hz analytic value rho*depth/(w*t) (rho fixed at the 20 degC copper constant); no separate FEMM 0 Hz anchor is solved per mesh level and no thermal or temperature-rise effect is modeled.
- 1-D references assume infinite width (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z]); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and the 1-D comparison is informational, not a gating condition.
- Raw .fem/.ans files for every level were hashed and deleted after the study; only the manifest in raw_cleanup (and each level's raw_files) is kept, so re-inspection needs a script rerun.
- L2_FEMM_2D_AC single-foil copper-mesh convergence study only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here), NOT 3-D, and NOT_RELEASED for hardware.
