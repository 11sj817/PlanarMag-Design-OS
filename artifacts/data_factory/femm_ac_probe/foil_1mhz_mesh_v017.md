# FEMM 2-D 交流单箔 1 MHz 多档铜网格收敛研究（V0.1.7）

- **状态：`VERIFIED_LIVE_AC_1MHZ_MESH`** — Real FEMM 4.2 planar time-harmonic magnetics solved 12/12 planned run(s) (required 10/10 passed; skipped=0); every recorded run passed finite/non-negative, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity and complex V-I consistency gating checks; all 3 sections show effective copper-mesh refinement (nodes and elements strictly increase at every adjacent coarse->fine pair) and finest-two R_ac change <= 1% (max 0.180%); V0.1.6 overlap reproduction 6/6 identical (max |rel diff| 0.000e+00); optional air-mesh sensitivity (0.5 vs 0.25 mm) passed for 2/2 thin-foil pair(s) (max 0.039%). VERIFIED_LIVE_AC_1MHZ_MESH covers only this bounded 2-D single-foil 1 MHz mesh-convergence study; it is not 3-D accuracy, not Li 2026 total winding resistance, not a production AC adapter and not surrogate training data.
- 生成时间（UTC）：`2026-12-29T02:24:26.417591+00:00`；总耗时 185.6 s（进入 FemmSession 等待锁 124.27 s；case 阶段 61.1 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用（未手动重复加锁）
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`，含涡流），单个孤立矩形铜箔，串联 1 匝、prescribed 1 A 峰值电流、复 V/I、`mo_blockintegral(4)` 时间平均损耗；1 MHz、ρ = 1.724e-08 Ω·m、depth = 1 m、空气盒 30 mm × 20 mm、外边界 A = 0
- 数据：`foil_1mhz_mesh_v017.json`（同目录，小于 250 KB），本文件由其自动生成

## 模型与设置

- 材料：铜 μr = 1，ρ = 1.724e-08 Ω·m → σ = 58.00464 MS/m（`mi_addmaterial` 的 Cduct 单位 MS/m）；空气 σ = 0；温度固定 20 °C（无热求解）
- 激励与边界：串联电路 `foil`（circuittype = 1），turns = 1，峰值电流 1 A（实数相量）；空气盒 30 mm × 20 mm（半尺寸 15 × 10 mm），外边界 A = 0；挤出深度 depth = 1 m
- 求解设置：precision = 1e-09，minangle = 30°，acsolver = 0；频率 1000 kHz；基线空气网格 0.5 mm
- 深度口径：2-D planar linear extrusion with prescribed total current: R_dc = rho*depth/(w*t) and the AC resistance both scale linearly with depth, so R_ac/R_dc is independent of depth. depth = 1 m only fixes the absolute ohm scale (R_ac for a 1 m long foil = ohm per metre).
- 预注册收敛判据（求解前固定在脚本中）：每截面铜网格至少 3 个有效档位、相邻由粗到细节点与单元数均严格增长（mesh_refinement_effective），且最细两档 `|R_ac(finest) - R_ac(second_finest)| / |R_ac(finest)| <= 1%`；空气网格敏感性（支撑项）阈值 1%；与 V0.1.6 重叠点数值容差 1e-09（节点/单元需完全一致）。

### 截面、铜网格档位与空气网格

| section | 宽×厚 (mm) | δ (µm) | t/δ | 铜网格档位 coarse→fine (mm) | 每档 mesh/δ | 每档厚度单元数 | 基线空气网格 (mm) | 空气网格敏感性 (mm) |
|---|---|---:|---:|---|---|---|---:|---|
| a_3p6x0p07 | 3.6 × 0.07 | 66.08 | 1.059 | 0.01 / 0.008 / 0.006 | 0.151 / 0.121 / 0.091 | 7.00 / 8.75 / 11.67 | 0.5 | 0.25 |
| c_li2p56x0p08 | 2.56 × 0.08 | 66.08 | 1.211 | 0.01 / 0.008 / 0.006 | 0.151 / 0.121 / 0.091 | 8.00 / 10.00 / 13.33 | 0.5 | 0.25 |
| b_10x0p5 | 10 × 0.5 | 66.08 | 7.566 | 0.015 / 0.01 / 0.008 / 0.006 | 0.227 / 0.151 / 0.121 / 0.091 | 33.33 / 50.00 / 62.50 / 83.33 | 0.5 | - |

网格说明：1 MHz、20 °C 铜的 δ = 66.08 µm。铜网格按箔厚/δ 选择：薄箔（A/C）0.010/0.008/0.006 mm = 0.151/0.121/0.091 δ；厚箔（B）0.015/0.010/0.008/0.006 mm = 0.227/0.151/0.121/0.091 δ。基线空气网格 0.5 mm 固定用于铜收敛序列；薄箔最细铜网格（0.006 mm）另加一档 0.25 mm 空气网格（可选，支撑项）。0.010 mm 与 0.006 mm（B 另含 0.008 mm）为 V0.1.6 重叠点。

## 真实 FEMM 复电路读数（每档复 V/I、损耗、R_ac、耗时）

| run_id | series | 铜网格 (mm) | 气网格 (mm) | 节点/单元 | I (A peak) | V (V) | 电阻损耗积分 (W) | R_ac=Re(V/I) (Ω) | X=Im(V/I) (Ω) | R_ac/R_dc | 耗时 setup/solve/total (s) |
|---|---|---:|---:|---:|---|---|---:|---:|---:|---:|---|
| a_3p6x0p07_f1000khz_mc0p010mm | copper | 0.01 | 0.5 | 9487/18729 | 1.000000e+00 + j0.000000e+00 | 1.042167e-01 + j3.269250e+00 | 5.210836e-02 | 0.104217 | 3.26925 | 1.5234 | 0.08/0.44/0.92 |
| a_3p6x0p07_f1000khz_mc0p008mm | copper | 0.008 | 0.5 | 12144/24042 | 1.000000e+00 + j0.000000e+00 | 1.040021e-01 + j3.270254e+00 | 5.200105e-02 | 0.104002 | 3.27025 | 1.5202 | 0.07/0.56/1.26 |
| a_3p6x0p07_f1000khz_mc0p006mm | copper | 0.006 | 0.5 | 16083/31919 | 1.000000e+00 + j0.000000e+00 | 1.039648e-01 + j3.270552e+00 | 5.198241e-02 | 0.103965 | 3.27055 | 1.5197 | 0.09/1.08/1.81 |
| c_li2p56x0p08_f1000khz_mc0p010mm | copper | 0.01 | 0.5 | 8376/16503 | 1.000000e+00 + j0.000000e+00 | 1.268271e-01 + j3.676489e+00 | 6.341355e-02 | 0.126827 | 3.67649 | 1.5066 | 0.07/0.41/0.86 |
| c_li2p56x0p08_f1000khz_mc0p008mm | copper | 0.008 | 0.5 | 10109/19969 | 1.000000e+00 + j0.000000e+00 | 1.260863e-01 + j3.679551e+00 | 6.304314e-02 | 0.126086 | 3.67955 | 1.4978 | 0.07/0.59/1.22 |
| c_li2p56x0p08_f1000khz_mc0p006mm | copper | 0.006 | 0.5 | 13633/27018 | 1.000000e+00 + j0.000000e+00 | 1.263137e-01 + j3.678900e+00 | 6.315684e-02 | 0.126314 | 3.6789 | 1.5005 | 0.09/2.52/3.63 |
| b_10x0p5_f1000khz_mc0p015mm | copper | 0.015 | 0.5 | 32734/65219 | 1.000000e+00 + j0.000000e+00 | 2.030634e-02 + j1.939240e+00 | 1.015317e-02 | 0.0203063 | 1.93924 | 5.8893 | 0.09/1.72/2.94 |
| b_10x0p5_f1000khz_mc0p010mm | copper | 0.01 | 0.5 | 66102/131955 | 1.000000e+00 + j0.000000e+00 | 2.029201e-02 + j1.939123e+00 | 1.014600e-02 | 0.020292 | 1.93912 | 5.8852 | 0.08/3.83/8.63 |
| b_10x0p5_f1000khz_mc0p008mm | copper | 0.008 | 0.5 | 98060/195873 | 1.000000e+00 + j0.000000e+00 | 2.022460e-02 + j1.939403e+00 | 1.011230e-02 | 0.0202246 | 1.9394 | 5.8656 | 0.07/7.43/10.91 |
| b_10x0p5_f1000khz_mc0p006mm | copper | 0.006 | 0.5 | 168467/336684 | 1.000000e+00 + j0.000000e+00 | 2.022304e-02 + j1.939279e+00 | 1.011152e-02 | 0.020223 | 1.93928 | 5.8652 | 0.07/13.38/25.21 |
| a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm | air_sensitivity | 0.006 | 0.25 | 22419/44442 | 1.000000e+00 + j0.000000e+00 | 1.039395e-01 + j3.274357e+00 | 5.196976e-02 | 0.10394 | 3.27436 | 1.5193 | 0.08/1.32/2.00 |
| c_li2p56x0p08_f1000khz_mc0p006mm_ma0p250mm | air_sensitivity | 0.006 | 0.25 | 20101/39802 | 1.000000e+00 + j0.000000e+00 | 1.262650e-01 + j3.684379e+00 | 6.313252e-02 | 0.126265 | 3.68438 | 1.4999 | 0.06/1.04/1.69 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（f > 0 为复相量）；`R_ac = Re(V/I)`，`X = Im(V/I)`；峰值 1 A 时 FEMM 电阻损耗块积分（类型 4）为时间平均损耗 `0.5·Re(V·I*)`。`R_dc = ρ·depth/(w·t)` 为 0 Hz 解析值；2-D 中 R_ac 与 R_dc 均正比于 depth，故 R_ac/R_dc 与深度无关；depth = 1 m 时 R_ac 数值即每米箔长欧姆数。

## 校验（复 V-I / KCL / 功率恒等 / 非负）

- 最大值：KCL 电流残差 `0.000e+00`（限 1e-05）；块电流 KCL `6.391e-11`（限 1e-05）；功率恒等 `4.326e-09`（限 1e-05）；复 V-I 一致性 `0.000e+00`（限 1e-09）
- 通过情况：solved 12/12，checks 通过 12，required 通过 10/10；`solved` 非负/正定与 `R_ac >= R_dc` 为每个 case 的门控项（见下表 passed）。
- 残差定义：KCL 电流残差 = |I_FEMM - I_set|/I_set；块 KCL = |I_block - I_FEMM|/|I_FEMM|；功率恒等 = |P_block4 - 0.5·Re(V·I*)| / |0.5·Re(V·I*)|；复 V-I 一致性 = |V/I - Z_recorded| / |V/I|（V、I 为 `mo_getcircuitproperties` 复相量，Z_recorded 为同次读回的 Re/Im 阻抗）。

| run_id | solved | passed | KCL 电流残差 | 块 KCL | 功率恒等 | 复 V-I | R_ac≥R_dc | 损耗非负 | 有限正定 |
|---|---|---|---:|---:|---:|---:|---|---|---|
| a_3p6x0p07_f1000khz_mc0p010mm | True | True | 0.00e+00 | 1.33e-11 | 2.63e-10 | 0.00e+00 | True | True | True |
| a_3p6x0p07_f1000khz_mc0p008mm | True | True | 0.00e+00 | 3.30e-12 | 3.03e-11 | 0.00e+00 | True | True | True |
| a_3p6x0p07_f1000khz_mc0p006mm | True | True | 0.00e+00 | 2.38e-12 | 8.33e-10 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f1000khz_mc0p010mm | True | True | 0.00e+00 | 1.30e-11 | 1.33e-10 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f1000khz_mc0p008mm | True | True | 0.00e+00 | 2.59e-12 | 6.99e-11 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f1000khz_mc0p006mm | True | True | 0.00e+00 | 4.59e-12 | 5.16e-11 | 0.00e+00 | True | True | True |
| b_10x0p5_f1000khz_mc0p015mm | True | True | 0.00e+00 | 6.39e-11 | 4.33e-09 | 0.00e+00 | True | True | True |
| b_10x0p5_f1000khz_mc0p010mm | True | True | 0.00e+00 | 2.31e-11 | 7.64e-11 | 0.00e+00 | True | True | True |
| b_10x0p5_f1000khz_mc0p008mm | True | True | 0.00e+00 | 2.97e-11 | 8.09e-10 | 0.00e+00 | True | True | True |
| b_10x0p5_f1000khz_mc0p006mm | True | True | 0.00e+00 | 1.82e-11 | 1.32e-09 | 0.00e+00 | True | True | True |
| a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm | True | True | 0.00e+00 | 4.97e-12 | 2.88e-10 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f1000khz_mc0p006mm_ma0p250mm | True | True | 0.00e+00 | 4.92e-12 | 5.75e-10 | 0.00e+00 | True | True | True |

## 铜网格收敛分析（预注册阈值 1%）

- 判定规则：all planned copper-mesh levels recorded, solved in real FEMM and passing per-level gating checks AND >=min_levels valid levels AND nodes and elements both strictly increase for every adjacent coarse->fine pair (mesh_refinement_effective) AND |R_ac(finest) - R_ac(second_finest)| / |R_ac(finest)| <= threshold_rel (1%)。
- 变化定义：相邻由粗到细两档 `abs_rel_change = |R_ac(fine) - R_ac(coarse)| / abs(R_ac(fine))`，`signed_rel_change = (R_ac(fine) - R_ac(coarse)) / abs(R_ac(fine))`；节点/单元增长指两档节点数与单元数均严格增加。

### 各截面逐档结果（coarse → fine）

| section | level | copper_level_index | 铜网格 (mm) | 气网格 (mm) | mesh/δ | 厚度单元数 | 节点/单元 | R_ac (Ω) | X (Ω) | R_ac/R_dc |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| a_3p6x0p07 | coarse | 0 | 0.01 | 0.5 | 0.151 | 7.00 | 9487/18729 | 0.104217 | 3.26925 | 1.5234 |
| a_3p6x0p07 | mid | 1 | 0.008 | 0.5 | 0.121 | 8.75 | 12144/24042 | 0.104002 | 3.27025 | 1.5202 |
| a_3p6x0p07 | fine | 2 | 0.006 | 0.5 | 0.091 | 11.67 | 16083/31919 | 0.103965 | 3.27055 | 1.5197 |
| c_li2p56x0p08 | coarse | 0 | 0.01 | 0.5 | 0.151 | 8.00 | 8376/16503 | 0.126827 | 3.67649 | 1.5066 |
| c_li2p56x0p08 | mid | 1 | 0.008 | 0.5 | 0.121 | 10.00 | 10109/19969 | 0.126086 | 3.67955 | 1.4978 |
| c_li2p56x0p08 | fine | 2 | 0.006 | 0.5 | 0.091 | 13.33 | 13633/27018 | 0.126314 | 3.6789 | 1.5005 |
| b_10x0p5 | coarse | 0 | 0.015 | 0.5 | 0.227 | 33.33 | 32734/65219 | 0.0203063 | 1.93924 | 5.8893 |
| b_10x0p5 | mid1 | 1 | 0.01 | 0.5 | 0.151 | 50.00 | 66102/131955 | 0.020292 | 1.93912 | 5.8852 |
| b_10x0p5 | mid2 | 2 | 0.008 | 0.5 | 0.121 | 62.50 | 98060/195873 | 0.0202246 | 1.9394 | 5.8656 |
| b_10x0p5 | fine | 3 | 0.006 | 0.5 | 0.091 | 83.33 | 168467/336684 | 0.020223 | 1.93928 | 5.8652 |

### 相邻档位相对变化与网格增长

| section | coarse→fine (mm) | 节点 粗→细 | 单元 粗→细 | 节点比 | 单元比 | mesh_grown | abs(ΔR_ac)/R_ac | 带符号 ΔR_ac/R_ac |
|---|---|---:|---:|---:|---:|---|---:|---:|
| a_3p6x0p07 | 0.01→0.008 | 9487→12144 | 18729→24042 | 1.280 | 1.284 | True | 0.2064% | -0.2064% |
| a_3p6x0p07 | 0.008→0.006 | 12144→16083 | 24042→31919 | 1.324 | 1.328 | True | 0.0359% | -0.0359% |
| c_li2p56x0p08 | 0.01→0.008 | 8376→10109 | 16503→19969 | 1.207 | 1.210 | True | 0.5876% | -0.5876% |
| c_li2p56x0p08 | 0.008→0.006 | 10109→13633 | 19969→27018 | 1.349 | 1.353 | True | 0.1800% | +0.1800% |
| b_10x0p5 | 0.015→0.01 | 32734→66102 | 65219→131955 | 2.019 | 2.023 | True | 0.0706% | -0.0706% |
| b_10x0p5 | 0.01→0.008 | 66102→98060 | 131955→195873 | 1.483 | 1.484 | True | 0.3333% | -0.3333% |
| b_10x0p5 | 0.008→0.006 | 98060→168467 | 195873→336684 | 1.718 | 1.719 | True | 0.0077% | -0.0077% |

### 各截面收敛判定

| section | 有效档/计划 | 记录/求解 | mesh 增长有效 | 节点严格增 | 单元严格增 | 最细两档 (mm) | 最细两档 abs(ΔR_ac)/R_ac | 阈值 | 满足阈值 | converged |
|---|---:|---:|---|---|---|---:|---:|---:|---|---|
| a_3p6x0p07 | 3/3 | 3/3 | True | True | True | 0.008→0.006 | 0.0359% | 1% | True | True |
| c_li2p56x0p08 | 3/3 | 3/3 | True | True | True | 0.008→0.006 | 0.1800% | 1% | True | True |
| b_10x0p5 | 4/4 | 4/4 | True | True | True | 0.008→0.006 | 0.0077% | 1% | True | True |

- 汇总：收敛截面 3/3；mesh 增长有效截面 3/3；最细两档最大相对变化 0.1800%（阈值 1%）；全部截面收敛：True。

## 与 1-D 解析/层求解器对照（Dowell / 对称平板，最细铜网格，参考不作门控）

| section | run_id | f (kHz) | δ (µm) | t/δ | FEMM R_ac/R_dc | 对称双面 1-D Re[(z/2)coth(z/2)] | L1 层求解器对称值 | 单面 Dowell m=1 Re[z·coth z] | 相对对称 1-D | 相对 Dowell m=1 | 夹在两 1-D 之间 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| a_3p6x0p07 | a_3p6x0p07_f1000khz_mc0p006mm | 1000 | 66.08 | 1.059 | 1.5197 | 1.0070 | 1.0070 | 1.1068 | +50.91% | +37.30% | False |
| c_li2p56x0p08 | c_li2p56x0p08_f1000khz_mc0p006mm | 1000 | 66.08 | 1.211 | 1.5005 | 1.0119 | 1.0119 | 1.1766 | +48.29% | +27.53% | False |
| b_10x0p5 | b_10x0p5_f1000khz_mc0p006mm | 1000 | 66.08 | 7.566 | 5.8652 | 3.7880 | 3.7880 | 7.5663 | +54.84% | -22.48% | True |

解读：1-D 参考假设无限宽箔；本模型是有限宽孤立铜箔，2-D 边缘电流拥挤使 R_ac/R_dc 通常高于对称双面 1-D 平板，可能高于或低于单面 Dowell m=1（后者边界场强为对称场的两倍）。因此“是否夹在两 1-D 之间”仅作物理参考，不作门控；偏差定义：signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d with f_r = R_ac / R_dc_analytic; symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], z = (1+j)*t/delta; 1-D slabs assume an infinite-width foil and are reference brackets only。

## 空气网格敏感性（0.5 vs 0.25 mm，最细铜网格，可选支撑项）

| section | 铜网格 (mm) | 粗气网格 (mm) | 细气网格 (mm) | 节点 粗→细 | 单元 粗→细 | R_ac 粗 (Ω) | R_ac 细 (Ω) | 相对差 | 阈值 | 网格增长 | 满足 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| a_3p6x0p07 | 0.006 | 0.5 | 0.25 | 16083→22419 | 31919→44442 | 0.103965 | 0.10394 | 0.0243% | 1% | True | True |
| c_li2p56x0p08 | 0.006 | 0.5 | 0.25 | 13633→20101 | 27018→39802 | 0.126314 | 0.126265 | 0.0385% | 1% | True | True |

- 可用对数 2/2；最大相对差 0.0385%，阈值 1%；全部可用对满足阈值：True。空气网格敏感性只在最细铜网格上单独改变空气网格，是支撑项，不替代铜网格收敛判据。

## 与 V0.1.6 的重叠点复现核对（只读）

| run_id | 铜/气 (mm) | R_ac v017 (Ω) | R_ac v016 (Ω) | R_ac 相对差 | X v017 (Ω) | X v016 (Ω) | 节点 v017/v016 | 单元 v017/v016 | 节点/单元一致 | 复现 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| a_3p6x0p07_f1000khz_mc0p010mm | 0.01/0.5 | 0.1042167281 | 0.1042167281 | +0.000e+00 | 3.269249595 | 3.269249595 | 9487/9487 | 18729/18729 | True | True |
| a_3p6x0p07_f1000khz_mc0p006mm | 0.006/0.5 | 0.1039648165 | 0.1039648165 | +0.000e+00 | 3.270552319 | 3.270552319 | 16083/16083 | 31919/31919 | True | True |
| c_li2p56x0p08_f1000khz_mc0p010mm | 0.01/0.5 | 0.1268271071 | 0.1268271071 | +0.000e+00 | 3.676488624 | 3.676488624 | 8376/8376 | 16503/16503 | True | True |
| c_li2p56x0p08_f1000khz_mc0p006mm | 0.006/0.5 | 0.1263136768 | 0.1263136768 | +0.000e+00 | 3.678899744 | 3.678899744 | 13633/13633 | 27018/27018 | True | True |
| b_10x0p5_f1000khz_mc0p010mm | 0.01/0.5 | 0.02029200595 | 0.02029200595 | +0.000e+00 | 1.939123428 | 1.939123428 | 66102/66102 | 131955/131955 | True | True |
| b_10x0p5_f1000khz_mc0p008mm | 0.008/0.5 | 0.02022459932 | 0.02022459932 | +0.000e+00 | 1.939402776 | 1.939402776 | 98060/98060 | 195873/195873 | True | True |

- 重叠点 6/6（V0.1.6 全部 1 MHz 基准点 ID：6；未纳入本计划的 V0.1.6 1 MHz 点：0）；最大相对差 0.000e+00（容差 1e-09）；节点/单元全部一致：True；全部复现：True。

## 旧 artifact 只读校验

| key | 路径 | SHA-256 前 | SHA-256 后 | 未修改 |
|---|---|---|---|---|
| v016_json | `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | `a6820561ba81c6be0e486817b23bde4d996a2ecb1a7685e22d1e58896a541344` | `a6820561ba81c6be0e486817b23bde4d996a2ecb1a7685e22d1e58896a541344` | True |
| v016_md | `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.md` | `d2d4c5895f05876e2b226a2fdb79bc671a3b5617876b4e82c7bd7112a3e5b9bb` | `d2d4c5895f05876e2b226a2fdb79bc671a3b5617876b4e82c7bd7112a3e5b9bb` | True |
| v013_probe_json | `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json` | `17efe17738faa02c324b26a353447baf2c9e4740f8f8828d26f0d10383aa1f34` | `17efe17738faa02c324b26a353447baf2c9e4740f8f8828d26f0d10383aa1f34` | True |
| v014_scan_json | `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | `ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703` | `ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703` | True |

## 原始文件与清理

- 暂存目录：`D:\Temp\19863\opencode\femm_ac_1mhz_mesh_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_1mhz_mesh_tmp\run_gpqiezvu`；共 24 个文件 / 72815015 字节；全部删除：`True`；run 子目录仍存在：`False`；临时根目录已删除：`True`；临时根目录仍存在：`False`；清理完成：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| a_3p6x0p07_f1000khz_mc0p006mm.ans | 2395589 | `730ee37aa67a16488ea8ba573b86082620f6687708ff6e98cc322cb016c9bd54` | True |
| a_3p6x0p07_f1000khz_mc0p006mm.fem | 2017 | `765fa9d0377d50bfb463b652c0be24bca8129ef8414d94762c86324e11b9b14e` | True |
| a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm.ans | 3345074 | `193f357d443f7d07f632c85f2fdba47c5e45a6ac6b10b7888264873e2f410cc2` | True |
| a_3p6x0p07_f1000khz_mc0p006mm_ma0p250mm.fem | 2018 | `0b49c9d10817b412611c3658074a028b91b6e8887a515d38348471779aa35a11` | True |
| a_3p6x0p07_f1000khz_mc0p008mm.ans | 1783908 | `a546f1aecfcba956f6053db9450b6254bff770296d34d29dcb131ddca172b9d1` | True |
| a_3p6x0p07_f1000khz_mc0p008mm.fem | 2017 | `941f62dc7a8581af67dde099291e43e680175a54012ead8872387b0409c909c5` | True |
| a_3p6x0p07_f1000khz_mc0p010mm.ans | 1375389 | `e660d0bb225261aa8e537d9e7e4527aa95c02af22ad7f4cba0a58b758c79845c` | True |
| a_3p6x0p07_f1000khz_mc0p010mm.fem | 2000 | `534406c91bea33e13eb17399a0c13e0fa9ea4c9aa2badecbdf11bb4bd3666432` | True |
| b_10x0p5_f1000khz_mc0p006mm.ans | 26235455 | `9d9965cabd3bfc8cbd285dcacd3f98da81852c7bd5d7caeb9c7912668d4bc24e` | True |
| b_10x0p5_f1000khz_mc0p006mm.fem | 1885 | `b48ed407ac4ad96ad2e9bf25d15796c4c117fc898600b8a4e9e0438d192f9075` | True |
| b_10x0p5_f1000khz_mc0p008mm.ans | 14985847 | `d81a60ec41eca1ba5689d432f3f303abb05c7b091752a9871fd67107033ed33b` | True |
| b_10x0p5_f1000khz_mc0p008mm.fem | 1885 | `8b0a08a207975b0217295824931f26fbe750d568d2aa12a64685eab536552a20` | True |
| b_10x0p5_f1000khz_mc0p010mm.ans | 10060993 | `dd4e5fcd05d2c7bc0d7049b356ea924ddd6d8ef785233fc4d800fa65fe7e1715` | True |
| b_10x0p5_f1000khz_mc0p010mm.fem | 1868 | `13b9c639b2e155d7af538b8d239159e87e20806e126972973268c9a5936133b4` | True |
| b_10x0p5_f1000khz_mc0p015mm.ans | 4931075 | `7aa42483648817d8902636330ebd04884ebffb06b09e413314a7bf7e9deea9b2` | True |
| b_10x0p5_f1000khz_mc0p015mm.fem | 1884 | `a8d4764f3355817bc64474b87ba04c6332d13ee5e3c30fee108750eaf8ab59e2` | True |
| c_li2p56x0p08_f1000khz_mc0p006mm.ans | 2015904 | `db568eba6088737261ee9a9820bb59c76471e0dd1d9fe03dc16347810ead0927` | True |
| c_li2p56x0p08_f1000khz_mc0p006mm.fem | 1961 | `d1e0f349ab90cfed7cd517a0db57216f7a783a4d7e08c89f9e72d087bbf66791` | True |
| c_li2p56x0p08_f1000khz_mc0p006mm_ma0p250mm.ans | 2984922 | `e555b1ff47e2cf8465e8de2a450c4331fb04156cbeaf539b0fc38baed1ea4222` | True |
| c_li2p56x0p08_f1000khz_mc0p006mm_ma0p250mm.fem | 1962 | `dbb59003fedbc0cbea122e7c06e3f5c312f3cbaf32a2e11230aa4133927a5833` | True |
| c_li2p56x0p08_f1000khz_mc0p008mm.ans | 1468282 | `13f4c0348ef3a15dc914c7471a66eea53c30d2e84e64afe23e94ad0bacfdaedd` | True |
| c_li2p56x0p08_f1000khz_mc0p008mm.fem | 1961 | `1d1a2e19646e7fddb7f8a945d354cc9735b938d54359b49cc42a5176b9d63b05` | True |
| c_li2p56x0p08_f1000khz_mc0p010mm.ans | 1209175 | `5d63cf2aea939757c1c105362101641254c03737873f4c47ac46a135e87d1983` | True |
| c_li2p56x0p08_f1000khz_mc0p010mm.fem | 1944 | `cb3b2b2c12c096472d90a34f466734e693339ff3b1a02318ed11559049d3b80d` | True |

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads, core or end effects.
- No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary (30 mm x 20 mm) closes the return flux, so winding-window proximity effect of a multi-layer transformer is not represented.
- Single series circuit with real prescribed peak current (1.0 A) at 1 MHz only; only the self impedance Re(V/I), Im(V/I) of this isolated extrusion is read.
- 2-D planar linear extrusion with prescribed total current: R_dc = rho*depth/(w*t) and the AC resistance both scale linearly with depth, so R_ac/R_dc is independent of depth. depth = 1 m only fixes the absolute ohm scale (R_ac for a 1 m long foil = ohm per metre).
- Copper mesh levels per section (a_3p6x0p07: 0.01 / 0.008 / 0.006 mm; c_li2p56x0p08: 0.01 / 0.008 / 0.006 mm; b_10x0p5: 0.015 / 0.01 / 0.008 / 0.006 mm): FEMM automesh (automesh=0, maximum element size) adapts locally, so node/element growth is not a uniform h-refinement ratio and no Richardson extrapolation or GCI is computed.
- Copper convergence is judged only on the executed 1 MHz levels with the pre-registered practical criterion (finest-two |dR_ac|/R_ac <= 1.00% and node/element growth at every adjacent pair); it is not a universal FEMM accuracy guarantee and says nothing about 3-D accuracy.
- Baseline air mesh is fixed at 0.50 mm for the copper convergence series; the optional 0.5 vs 0.25 mm air-mesh sensitivity is checked only at the finest copper mesh of the thin sections (A, C) and is supporting evidence, not a joint copper+air convergence study.
- Copper rho is fixed at the 20 degC value 1.724e-8 ohm*m; R_dc is the analytic 0 Hz value rho*depth/(w*t) (no separate 0 Hz FEMM anchor per level) and no thermal solve, temperature rise or temperature-dependent resistivity is modeled.
- Finite-width 2-D edge crowding is included, so R_ac/R_dc need not equal either infinite-width 1-D slab value; symmetric double-sided slab and Dowell m=1 factors are reference brackets only, not truth and not a gating condition.
- Section C (2.56 mm x 0.08 mm) is a single-foil same-width/same-thickness reference for Li 2026 only; it is not an 8-layer 8-turn winding and cannot validate the Li 2026 54.3 mOhm total winding AC resistance benchmark (which stays CURATED_NOT_REPRODUCED).
- Raw .fem/.ans files for every executed level were hashed and deleted; only the manifest in raw_cleanup (and each case's raw_files) is kept, so re-inspection needs a script rerun.
- L2_FEMM_2D_AC research probe only: NOT a production AC adapter, NOT surrogate training data and NOT_RELEASED for hardware.
