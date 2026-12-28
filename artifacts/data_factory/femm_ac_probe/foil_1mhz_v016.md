# FEMM 2-D 交流单箔 1 MHz 扩展探针（V0.1.6）

- **状态：`VERIFIED_LIVE_AC_1MHZ`** — Real FEMM 4.2 planar time-harmonic magnetics solved 12/12 planned run(s) (required 6/6 passed; skipped=0); every recorded run passed finite/non-negative, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity and complex V-I consistency gating checks; 1 MHz mesh-noise check passed for all available pairs and fine-mesh R_ac/R_dc increased monotonically with frequency. VERIFIED_LIVE_AC_1MHZ covers only this bounded 2-D single-foil research probe at the executed sections/frequencies, not Li 2026 8-layer total winding resistance.
- 生成时间（UTC）：`2026-12-28T13:37:51.851658+00:00`；总耗时 120.4 s（进入 FemmSession 等待锁 66.33 s；case 阶段 53.8 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用（未手动重复加锁）
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`，含涡流），单个孤立矩形铜箔，串联 1 匝、prescribed 1 A 峰值电流、复 V/I、`mo_blockintegral(4)` 时间平均损耗
- 数据：`foil_1mhz_v016.json`（同目录，小于 250 KB），本文件由其自动生成

## 模型与设置

- 材料：铜 μr = 1，ρ = 1.724e-08 Ω·m → σ = 58.00464 MS/m（`mi_addmaterial` 的 Cduct 单位 MS/m）；空气 σ = 0；温度固定 20 °C（无热求解）
- 激励与边界：串联电路 `foil`（circuittype = 1），turns = 1，峰值电流 1 A；空气盒 30 mm × 20 mm（半尺寸 15 × 10 mm），外边界 A = 0；挤出深度 depth = 1 m
- 求解设置：precision = 1e-09，minangle = 30°，acsolver = 0；空气网格 0.5 mm；频率 100 kHz、400 kHz、1000 kHz
- 深度口径：2-D planar linear extrusion with prescribed total current: R_dc = rho*depth/(w*t) and the AC resistance both scale linearly with depth, so R_ac/R_dc is independent of depth. depth = 1 m only fixes the absolute ohm scale (R_ac for a 1 m long foil = ohm per metre).

### 代表截面与网格相对趋肤深度

| section | 宽×厚 (mm) | 角色 | 细网格 (mm) | 粗网格 (mm) | f (kHz) | δ (µm) | t/δ | 细网格/δ | 细网格穿过厚度单元数 | 粗网格/δ |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| a_3p6x0p07 | 3.6 × 0.07 | required representative section: 3.6 mm x 0.07 mm, identical to the Xie 2026 Section 2.2 single-foil coupon and same order of magnitude as one Li 2026 PCB layer | 0.006 | 0.01 | 100 | 208.97 | 0.335 | 0.029 | 11.67 | 0.048 |
| a_3p6x0p07 | 3.6 × 0.07 | required representative section: 3.6 mm x 0.07 mm, identical to the Xie 2026 Section 2.2 single-foil coupon and same order of magnitude as one Li 2026 PCB layer | 0.006 | 0.01 | 400 | 104.49 | 0.670 | 0.057 | 11.67 | 0.096 |
| a_3p6x0p07 | 3.6 × 0.07 | required representative section: 3.6 mm x 0.07 mm, identical to the Xie 2026 Section 2.2 single-foil coupon and same order of magnitude as one Li 2026 PCB layer | 0.006 | 0.01 | 1000 | 66.08 | 1.059 | 0.091 | 11.67 | 0.151 |
| b_10x0p5 | 10 × 0.5 | required representative section: 10 mm x 0.5 mm, same geometry as the V0.1.3 probe and V0.1.4/V0.1.5 scans; high aspect/thickness stress case at 1 MHz | 0.008 | 0.01 | 100 | 208.97 | 2.393 | 0.038 | 62.50 | 0.048 |
| b_10x0p5 | 10 × 0.5 | required representative section: 10 mm x 0.5 mm, same geometry as the V0.1.3 probe and V0.1.4/V0.1.5 scans; high aspect/thickness stress case at 1 MHz | 0.008 | 0.01 | 400 | 104.49 | 4.785 | 0.077 | 62.50 | 0.096 |
| b_10x0p5 | 10 × 0.5 | required representative section: 10 mm x 0.5 mm, same geometry as the V0.1.3 probe and V0.1.4/V0.1.5 scans; high aspect/thickness stress case at 1 MHz | 0.008 | 0.01 | 1000 | 66.08 | 7.566 | 0.121 | 62.50 | 0.151 |
| c_li2p56x0p08 | 2.56 × 0.08 | supporting Li 2026 single-layer same-width/same-thickness reference: 2.56 mm x 0.08 mm as reported on p.7; isolated single foil only, not an 8-layer winding | 0.006 | 0.01 | 100 | 208.97 | 0.383 | 0.029 | 13.33 | 0.048 |
| c_li2p56x0p08 | 2.56 × 0.08 | supporting Li 2026 single-layer same-width/same-thickness reference: 2.56 mm x 0.08 mm as reported on p.7; isolated single foil only, not an 8-layer winding | 0.006 | 0.01 | 400 | 104.49 | 0.766 | 0.057 | 13.33 | 0.096 |
| c_li2p56x0p08 | 2.56 × 0.08 | supporting Li 2026 single-layer same-width/same-thickness reference: 2.56 mm x 0.08 mm as reported on p.7; isolated single foil only, not an 8-layer winding | 0.006 | 0.01 | 1000 | 66.08 | 1.211 | 0.091 | 13.33 | 0.151 |

网格说明：1 MHz、20 °C 铜的 δ = 66.08 µm。细网格 0.006 mm（A/C）= 0.091δ（约 11 个单元/δ，0.07 mm 箔厚约 11.7 层单元），0.008 mm（B）= 0.121δ（约 8.3 个单元/δ，0.5 mm 箔约 62.5 层单元）；1 MHz 粗网格 0.010 mm = 0.151δ（约 6.6 个单元/δ）。

## 真实 FEMM 复电路读数（复 V/I、损耗、R_ac）

| run_id | level | f (kHz) | 铜网格 (mm) | 节点/单元 | I (A peak) | V (V) | 电阻损耗积分 (W) | R_ac=Re(V/I) (Ω) | X=Im(V/I) (Ω) | R_ac/R_dc |
|---|---|---:|---:|---:|---|---|---:|---:|---:|---:|
| a_3p6x0p07_f100khz_mc0p006mm | fine | 100 | 0.006 | 16083/31919 | 1.000000e+00 + j0.000000e+00 | 7.375112e-02 + j3.363575e-01 | 3.687556e-02 | 0.0737511 | 0.336358 | 1.0780 |
| a_3p6x0p07_f1000khz_mc0p006mm | fine | 1000 | 0.006 | 16083/31919 | 1.000000e+00 + j0.000000e+00 | 1.039648e-01 + j3.270552e+00 | 5.198241e-02 | 0.103965 | 3.27055 | 1.5197 |
| a_3p6x0p07_f1000khz_mc0p010mm | coarse | 1000 | 0.01 | 9487/18729 | 1.000000e+00 + j0.000000e+00 | 1.042167e-01 + j3.269250e+00 | 5.210836e-02 | 0.104217 | 3.26925 | 1.5234 |
| b_10x0p5_f100khz_mc0p008mm | fine | 100 | 0.008 | 98060/195873 | 1.000000e+00 + j0.000000e+00 | 6.616217e-03 + j1.973853e-01 | 3.308108e-03 | 0.00661622 | 0.197385 | 1.9189 |
| b_10x0p5_f1000khz_mc0p008mm | fine | 1000 | 0.008 | 98060/195873 | 1.000000e+00 + j0.000000e+00 | 2.022460e-02 + j1.939403e+00 | 1.011230e-02 | 0.0202246 | 1.9394 | 5.8656 |
| b_10x0p5_f1000khz_mc0p010mm | coarse | 1000 | 0.01 | 66102/131955 | 1.000000e+00 + j0.000000e+00 | 2.029201e-02 + j1.939123e+00 | 1.014600e-02 | 0.020292 | 1.93912 | 5.8852 |
| a_3p6x0p07_f400khz_mc0p006mm | fine | 400 | 0.006 | 16083/31919 | 1.000000e+00 + j0.000000e+00 | 8.911092e-02 + j1.318802e+00 | 4.455546e-02 | 0.0891109 | 1.3188 | 1.3025 |
| b_10x0p5_f400khz_mc0p008mm | fine | 400 | 0.008 | 98060/195873 | 1.000000e+00 + j0.000000e+00 | 1.275240e-02 + j7.804572e-01 | 6.376199e-03 | 0.0127524 | 0.780457 | 3.6985 |
| c_li2p56x0p08_f100khz_mc0p006mm | fine | 100 | 0.006 | 13633/27018 | 1.000000e+00 + j0.000000e+00 | 8.910913e-02 + j3.779572e-01 | 4.455457e-02 | 0.0891091 | 0.377957 | 1.0586 |
| c_li2p56x0p08_f400khz_mc0p006mm | fine | 400 | 0.006 | 13633/27018 | 1.000000e+00 + j0.000000e+00 | 1.072200e-01 + j1.484330e+00 | 5.361002e-02 | 0.10722 | 1.48433 | 1.2737 |
| c_li2p56x0p08_f1000khz_mc0p006mm | fine | 1000 | 0.006 | 13633/27018 | 1.000000e+00 + j0.000000e+00 | 1.263137e-01 + j3.678900e+00 | 6.315684e-02 | 0.126314 | 3.6789 | 1.5005 |
| c_li2p56x0p08_f1000khz_mc0p010mm | coarse | 1000 | 0.01 | 8376/16503 | 1.000000e+00 + j0.000000e+00 | 1.268271e-01 + j3.676489e+00 | 6.341355e-02 | 0.126827 | 3.67649 | 1.5066 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（f > 0 为复相量）；`R_ac = Re(V/I)`，`X = Im(V/I)`；峰值 1 A 时 FEMM 电阻损耗块积分（类型 4）为时间平均损耗 `0.5·Re(V·I*)`。`R_dc = ρ·depth/(w·t)` 为 0 Hz 解析值；2-D 中 R_ac 与 R_dc 均正比于 depth，故 R_ac/R_dc 与深度无关；depth = 1 m 时 R_ac 数值即每米箔长欧姆数。

## 校验（复 V-I / KCL / 功率恒等 / 非负）

- 最大值：KCL 电流残差 `0.000e+00`（限 1e-05）；块电流 KCL `1.537e-10`（限 1e-05）；功率恒等 `2.185e-09`（限 1e-05）；复 V-I 一致性 `0.000e+00`（限 1e-09）
- 通过情况：solved 12/12，checks 通过 12，required 通过 6/6；`solved` 非负/正定与 `R_ac >= R_dc` 为每个 case 的门控项（见下表 passed）。
- 残差定义：KCL 电流残差 = |I_FEMM - I_set|/I_set；块 KCL = |I_block - I_FEMM|/|I_FEMM|；功率恒等 = |P_block4 - 0.5·Re(V·I*)| / |0.5·Re(V·I*)|；复 V-I 一致性 = |V/I - Z_recorded| / |V/I|（V、I 为 `mo_getcircuitproperties` 复相量，Z_recorded 为同次读回的 Re/Im 阻抗）。

| run_id | solved | passed | KCL 电流残差 | 块 KCL | 功率恒等 | 复 V-I | R_ac≥R_dc | 损耗非负 | 有限正定 |
|---|---|---|---:|---:|---:|---:|---|---|---|
| a_3p6x0p07_f100khz_mc0p006mm | True | True | 0.00e+00 | 9.25e-11 | 3.67e-11 | 0.00e+00 | True | True | True |
| a_3p6x0p07_f1000khz_mc0p006mm | True | True | 0.00e+00 | 2.38e-12 | 8.33e-10 | 0.00e+00 | True | True | True |
| a_3p6x0p07_f1000khz_mc0p010mm | True | True | 0.00e+00 | 1.33e-11 | 2.63e-10 | 0.00e+00 | True | True | True |
| b_10x0p5_f100khz_mc0p008mm | True | True | 0.00e+00 | 6.20e-13 | 2.19e-09 | 0.00e+00 | True | True | True |
| b_10x0p5_f1000khz_mc0p008mm | True | True | 0.00e+00 | 2.97e-11 | 8.09e-10 | 0.00e+00 | True | True | True |
| b_10x0p5_f1000khz_mc0p010mm | True | True | 0.00e+00 | 2.31e-11 | 7.64e-11 | 0.00e+00 | True | True | True |
| a_3p6x0p07_f400khz_mc0p006mm | True | True | 0.00e+00 | 8.92e-13 | 2.87e-10 | 0.00e+00 | True | True | True |
| b_10x0p5_f400khz_mc0p008mm | True | True | 0.00e+00 | 2.53e-12 | 1.56e-09 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f100khz_mc0p006mm | True | True | 0.00e+00 | 1.54e-10 | 1.38e-10 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f400khz_mc0p006mm | True | True | 0.00e+00 | 6.09e-12 | 2.06e-10 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f1000khz_mc0p006mm | True | True | 0.00e+00 | 4.59e-12 | 5.16e-11 | 0.00e+00 | True | True | True |
| c_li2p56x0p08_f1000khz_mc0p010mm | True | True | 0.00e+00 | 1.30e-11 | 1.33e-10 | 0.00e+00 | True | True | True |

## 与 1-D 解析/层求解器对照（参考，不作为门控）

| run_id | f (kHz) | δ (µm) | t/δ | FEMM R_ac/R_dc | 对称双面 1-D Re[(z/2)coth(z/2)] | L1 层求解器对称值 | 单面 Dowell m=1 Re[z·coth z] | 相对对称 1-D | 相对 Dowell m=1 | 夹在两 1-D 之间 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| a_3p6x0p07_f100khz_mc0p006mm | 100 | 208.97 | 0.335 | 1.0780 | 1.0001 | 1.0001 | 1.0011 | +7.80% | +7.68% | False |
| a_3p6x0p07_f1000khz_mc0p006mm | 1000 | 66.08 | 1.059 | 1.5197 | 1.0070 | 1.0070 | 1.1068 | +50.91% | +37.30% | False |
| a_3p6x0p07_f1000khz_mc0p010mm | 1000 | 66.08 | 1.059 | 1.5234 | 1.0070 | 1.0070 | 1.1068 | +51.28% | +37.63% | False |
| b_10x0p5_f100khz_mc0p008mm | 100 | 208.97 | 2.393 | 1.9189 | 1.1690 | 1.1690 | 2.3553 | +64.15% | -18.53% | True |
| b_10x0p5_f1000khz_mc0p008mm | 1000 | 66.08 | 7.566 | 5.8656 | 3.7880 | 3.7880 | 7.5663 | +54.85% | -22.48% | True |
| b_10x0p5_f1000khz_mc0p010mm | 1000 | 66.08 | 7.566 | 5.8852 | 3.7880 | 3.7880 | 7.5663 | +55.36% | -22.22% | True |
| a_3p6x0p07_f400khz_mc0p006mm | 400 | 104.49 | 0.670 | 1.3025 | 1.0011 | 1.0011 | 1.0178 | +30.11% | +27.98% | False |
| b_10x0p5_f400khz_mc0p008mm | 400 | 104.49 | 4.785 | 3.6985 | 2.3553 | 2.3553 | 4.7846 | +57.03% | -22.70% | True |
| c_li2p56x0p08_f100khz_mc0p006mm | 100 | 208.97 | 0.383 | 1.0586 | 1.0001 | 1.0001 | 1.0019 | +5.84% | +5.65% | False |
| c_li2p56x0p08_f400khz_mc0p006mm | 400 | 104.49 | 0.766 | 1.2737 | 1.0019 | 1.0019 | 1.0302 | +27.13% | +23.64% | False |
| c_li2p56x0p08_f1000khz_mc0p006mm | 1000 | 66.08 | 1.211 | 1.5005 | 1.0119 | 1.0119 | 1.1766 | +48.29% | +27.53% | False |
| c_li2p56x0p08_f1000khz_mc0p010mm | 1000 | 66.08 | 1.211 | 1.5066 | 1.0119 | 1.0119 | 1.1766 | +48.89% | +28.05% | False |

解读：1-D 参考假设无限宽箔；本模型是有限宽孤立铜箔，2-D 边缘电流拥挤使 R_ac/R_dc 通常高于对称双面 1-D 平板，可能高于或低于单面 Dowell m=1（后者边界场强为对称场的两倍）。因此“是否夹在两 1-D 之间”仅作物理参考，不作门控；偏差定义：signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d with f_r = R_ac / R_dc_analytic; symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], z = (1+j)*t/delta; 1-D slabs assume an infinite-width foil and are reference brackets only。

## 1 MHz 两档铜网格噪声

| section | f (kHz) | 细网格 (mm) | 细网格/δ | 粗网格 (mm) | 粗网格/δ | 细 节点/单元 | 粗 节点/单元 | R_ac 细 (Ω) | R_ac 粗 (Ω) | 相对差 | 限值 | 满足 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| a_3p6x0p07 | 1000 | 0.006 | 0.091 | 0.01 | 0.151 | 16083/31919 | 9487/18729 | 0.103965 | 0.104217 | 0.242% | 1% | True |
| b_10x0p5 | 1000 | 0.008 | 0.121 | 0.01 | 0.151 | 98060/195873 | 66102/131955 | 0.0202246 | 0.020292 | 0.333% | 1% | True |
| c_li2p56x0p08 | 1000 | 0.006 | 0.091 | 0.01 | 0.151 | 13633/27018 | 8376/16503 | 0.126314 | 0.126827 | 0.406% | 1% | True |

- 细-粗网格差定义 `|R_ac(fine) - R_ac(coarse)| / R_ac(fine)`；最大相对差 0.406%，限值 1%；required 截面均有成对网格：True；门控结果：True（两档网格噪声检查，不是多级收敛研究）。
- 细网格频率单调性：检查 6 对（同截面相邻频率 R_ac/R_dc 严格递增），满足 6 对，all_ok=True。

## 与 Li 2026 基准的口径关系

- 基准条目：`li2026_planar_rac_3dfem_1mhz`，1 MHz 3-D FEM 总绕组 R_ac = 54.3 mΩ（2-D FEM 52.3 mΩ）；状态 `CURATED_NOT_REPRODUCED`（PAPER_SIMULATION）；DOI `10.24295/cpsstpea.2026.00017` p.9；线宽 2.56 mm × 铜厚 0.08 mm；8-turn planar transformer (primary 4 layers in series, secondary 4 layers in series, 1:1)；two identical 4-layer PCBs connected in series; interleaved winding arrangement
- 同宽同厚单箔参照（section C，`c_li2p56x0p08_f1000khz_mc0p006mm`）：1 MHz、2.56 mm × 0.08 mm、细网格 0.006 mm、1 m 挤出：R_dc = 0.0841797 Ω，R_ac = 0.126314 Ω，R_ac/R_dc = 1.5005；1-D 对称 1.0119，Dowell m=1 1.1766。
- 口径解释：R_ac of one isolated 2.56 mm x 0.08 mm foil with 1 m extrusion (numerically ohm per metre of foil length); it is a per-layer single-foil reference, not a transformer winding resistance。
- section A 说明：Section A (3.6 mm x 0.07 mm) is the single-foil coupon size of Xie 2026 Section 2.2 and the task's order-of-magnitude Li 2026 layer proxy. The curated Li 2026 row states layer width 2.56 mm and copper thickness 0.08 mm (p.7), so section C (2.56 mm x 0.08 mm) is added as the exact same-width/same-thickness single-foil reference. Neither section A nor section C is an 8-layer transformer.
- 关系结论：Only a single isolated foil coupon reference at the same layer width/copper thickness (section C) or same order of magnitude (section A). The Li 2026 54.3 mOhm (3-D FEM) / 52.3 mOhm (2-D FEM) values are total AC resistance of an 8-turn, 8-layer (two 4-layer PCBs) planar transformer winding in an ECW16.8 core window and include multi-layer proximity, core/window, terminations and 3-D effects. This probe has no core, no adjacent layers, no vias/terminations and no winding length, so it cannot validate or reproduce 54.3 mOhm and does not alter the benchmark status CURATED_NOT_REPRODUCED.
- 不能声称：cannot reproduce or validate Li 2026 total winding R_ac = 54.3 mOhm (3-D FEM) or 52.3 mOhm (2-D FEM)
- 不能声称：cannot substitute for multi-layer proximity / core-window / termination / 3-D modelling
- 不能声称：benchmark point remains CURATED_NOT_REPRODUCED and research-only; not a design rule or hardware release evidence

## 旧 artifact 未修改（只读校验）

| 文件 | SHA-256 前 | SHA-256 后 | 未修改 |
|---|---|---|---|
| v013_probe_json | `17efe17738faa02c324b26a353447baf2c9e4740f8f8828d26f0d10383aa1f34` | `17efe17738faa02c324b26a353447baf2c9e4740f8f8828d26f0d10383aa1f34` | True |
| v014_scan_json | `ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703` | `ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703` | True |
| li2026_curated_jsonl | `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c` | `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c` | True |

## 原始文件与清理

- 暂存目录：`D:\Temp\19863\opencode\femm_ac_1mhz_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_1mhz_tmp\run_nxs_gffe`；共 24 个文件 / 70848300 字节；全部删除：`True`；run 子目录仍存在：`False`；临时根目录已删除：`True`；临时根目录仍存在：`False`；清理完成：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| a_3p6x0p07_f1000khz_mc0p006mm.ans | 2395589 | `730ee37aa67a16488ea8ba573b86082620f6687708ff6e98cc322cb016c9bd54` | True |
| a_3p6x0p07_f1000khz_mc0p006mm.fem | 2017 | `765fa9d0377d50bfb463b652c0be24bca8129ef8414d94762c86324e11b9b14e` | True |
| a_3p6x0p07_f1000khz_mc0p010mm.ans | 1375389 | `e660d0bb225261aa8e537d9e7e4527aa95c02af22ad7f4cba0a58b758c79845c` | True |
| a_3p6x0p07_f1000khz_mc0p010mm.fem | 2000 | `534406c91bea33e13eb17399a0c13e0fa9ea4c9aa2badecbdf11bb4bd3666432` | True |
| a_3p6x0p07_f100khz_mc0p006mm.ans | 2393335 | `e0e5c730011a1df5193e66d1ceb8c4b67d81c9c6eafb3e50e757fe9d44d9515f` | True |
| a_3p6x0p07_f100khz_mc0p006mm.fem | 2016 | `95f0db98a1e7bffd05d63e4a28421dca8354ee47fb07d16c8d75bbe99c722866` | True |
| a_3p6x0p07_f400khz_mc0p006mm.ans | 2394734 | `635fd8bd23642fca543c91f1cf8c4dbb20d0c2deb1b86bc2deca49085736f92c` | True |
| a_3p6x0p07_f400khz_mc0p006mm.fem | 2016 | `8c369f18d21c46cb87c3e4d8f57044ca84d7fc5860873fe755d6c5252b866f6b` | True |
| b_10x0p5_f1000khz_mc0p008mm.ans | 14985847 | `d81a60ec41eca1ba5689d432f3f303abb05c7b091752a9871fd67107033ed33b` | True |
| b_10x0p5_f1000khz_mc0p008mm.fem | 1885 | `8b0a08a207975b0217295824931f26fbe750d568d2aa12a64685eab536552a20` | True |
| b_10x0p5_f1000khz_mc0p010mm.ans | 10060993 | `dd4e5fcd05d2c7bc0d7049b356ea924ddd6d8ef785233fc4d800fa65fe7e1715` | True |
| b_10x0p5_f1000khz_mc0p010mm.fem | 1868 | `13b9c639b2e155d7af538b8d239159e87e20806e126972973268c9a5936133b4` | True |
| b_10x0p5_f100khz_mc0p008mm.ans | 14980146 | `c7b6962e6fef2a13b8e97ec5b23c793fd63bc3a80eb2d24e5ee8df169293dc39` | True |
| b_10x0p5_f100khz_mc0p008mm.fem | 1884 | `d0c20cfe1a92eef67fcf2266a0086ab7f12563efe3c4603c4c83215089bdcead` | True |
| b_10x0p5_f400khz_mc0p008mm.ans | 14984575 | `404a214f27c090b92a7d48861bb0cc2a73fe2fd2405e5ac99d80a9bb51e59f5e` | True |
| b_10x0p5_f400khz_mc0p008mm.fem | 1884 | `f777a5cbfa4ce59ac1d0c75e0633c0db8580be0b77663737042cd7c86644c377` | True |
| c_li2p56x0p08_f1000khz_mc0p006mm.ans | 2015904 | `db568eba6088737261ee9a9820bb59c76471e0dd1d9fe03dc16347810ead0927` | True |
| c_li2p56x0p08_f1000khz_mc0p006mm.fem | 1961 | `d1e0f349ab90cfed7cd517a0db57216f7a783a4d7e08c89f9e72d087bbf66791` | True |
| c_li2p56x0p08_f1000khz_mc0p010mm.ans | 1209175 | `5d63cf2aea939757c1c105362101641254c03737873f4c47ac46a135e87d1983` | True |
| c_li2p56x0p08_f1000khz_mc0p010mm.fem | 1944 | `cb3b2b2c12c096472d90a34f466734e693339ff3b1a02318ed11559049d3b80d` | True |
| c_li2p56x0p08_f100khz_mc0p006mm.ans | 2014087 | `6b7d9536aa9188140b4ee8ee1ec4285bbd51fd5ed6e1261ff6a2bccb5b47fbea` | True |
| c_li2p56x0p08_f100khz_mc0p006mm.fem | 1960 | `74ab8055b683cf0538470effddcc02e7beae8c50592a9cb14343531fc4276808` | True |
| c_li2p56x0p08_f400khz_mc0p006mm.ans | 2015131 | `0bd50a211ef7f6edab5b8958013876cb64d5bd7494d83c99da56ae032b82d5e7` | True |
| c_li2p56x0p08_f400khz_mc0p006mm.fem | 1960 | `45847cc854de6f4864535d247766e8dd31a4b334b7eab15012d210dfe3a074f5` | True |

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads, core or end effects.
- No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary (30 mm x 20 mm) closes the return flux, so winding-window proximity effect of a real multi-layer transformer is not represented.
- Single series circuit with real prescribed peak current (1 A); only the self impedance Re(V/I), Im(V/I) of this isolated extrusion is read.
- 2-D planar linear extrusion with prescribed total current: R_dc = rho*depth/(w*t) and the AC resistance both scale linearly with depth, so R_ac/R_dc is independent of depth. depth = 1 m only fixes the absolute ohm scale (R_ac for a 1 m long foil = ohm per metre).
- Finite-width edge crowding is included in 2-D, so the 2-D R_ac/R_dc need not equal either infinite-width 1-D slab value; the 1-D factors are reference brackets only, not truth and not a gating condition.
- Mesh-noise check is two copper mesh levels at 1 MHz per section with a fixed 0.5 mm air mesh; it is not a multi-level convergence study and says nothing about 3-D accuracy.
- 1 MHz is at the upper edge of this first 1 MHz FEMM AC extension: results are verified only for the executed cases, meshes and geometry recorded here; no claim is made for other sections/frequencies.
- Section C (2.56 mm x 0.08 mm) is a single-foil same-width/same-thickness reference for Li 2026 only; it is not an 8-layer 8-turn winding and cannot validate the Li 2026 54.3 mOhm total winding AC resistance benchmark (which stays CURATED_NOT_REPRODUCED).
- Copper rho is fixed at the 20 degC value 1.724e-8 ohm*m; no thermal solve, temperature rise or temperature-dependent resistivity is modeled.
- L2_FEMM_2D_AC research probe only: NOT a production AC adapter, NOT surrogate training data and NOT_RELEASED for hardware.
