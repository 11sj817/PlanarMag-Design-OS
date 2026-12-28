# FEMM 2-D 交流磁学/涡流可行性探针（AC magnetics probe）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved at 100 kHz and 400 kHz (plus 0 Hz DC anchor and a second mesh at 400 kHz); complex circuit V/I/flux were read back and all gating checks (DC anchor, current constraint, power identity, R_ac > R_dc, R_ac increasing with frequency, two-mesh noise <= 1%) passed. This verifies only this bounded probe model.
- 生成时间（UTC）：`2026-12-28T03:51:19.381788+00:00`；耗时 14.3 s
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），有涡流；**仅是本探针模型的实测结果，不是生产 AC 适配器，不是 3-D，也不是硬件发布**
- 数据：`ac_magnetics_probe.json`（同目录），本文件由其自动生成

## 模型与设置

- 单铜箔截面：宽 w = 10 mm（x）× 厚 t = 0.5 mm（y），挤出深度 depth = 1 m；居中于 30 mm × 20 mm 空气盒，外边界 A = 0
- 铜：μr = 1，ρ = 1.724e-08 Ω·m → σ = 58.0046 MS/m（`mi_addmaterial` 的 Cduct 单位为 MS/m）；直流解析 R_dc = ρ·depth/(w·t) = 0.003448 Ω
- 激励：串联电路 `foil`（circuittype = 1），turns = 1，峰值电流 1 A（实数相量）；频率 0 Hz（仅作直流锚点）、100 kHz、400 kHz；细网格 0.015 mm，粗网格 0.025 mm（仅最高频噪声检查），空气网格 0.5 mm

## 真实求解结果（FEMM 复电路读数）

| case | f (kHz) | 铜网格 (mm) | 节点/单元 | Re(Z)=R_ac (Ω) | Im(Z)=X (Ω) | L_eq=X/ω (µH) | 电阻损耗积分 (W) | R_ac/R_dc | 电流残差 | 功率恒等式残差 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| dc_0hz_fine | 0 | 0.015 | 32734/65219 | 0.003448 | 0 | — | 0.003448 | 1.0000 | 0.00e+00 | 8.93e-15 |
| ac_100khz_fine | 100 | 0.015 | 32734/65219 | 0.00662187 | 0.197378 | 0.3141 | 0.00331094 | 1.9205 | 0.00e+00 | 3.88e-10 |
| ac_400khz_fine | 400 | 0.015 | 32734/65219 | 0.0127801 | 0.780409 | 0.3105 | 0.00639003 | 3.7065 | 0.00e+00 | 6.80e-11 |
| ac_400khz_coarse | 400 | 0.025 | 15781/31313 | 0.0128321 | 0.780282 | 0.3105 | 0.00641607 | 3.7216 | 0.00e+00 | 7.60e-10 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`；`R_ac = Re(V/I)`，`X = Im(V/I)`。AC 下 FEMM 电阻损耗块积分（类型 4）为峰值电流对应的时间平均损耗 `0.5·Re(V·I*)`；0 Hz 下同一积分等于 `I²R`。

## 与 1-D 解析/DC 对比（参考，不作为门控）

| f (kHz) | δ (µm) | Δ=t/δ | FEMM R_ac/R_dc | 1-D 对称场平板 Re[(z/2)coth(z/2)] | L1 层求解器同值 | Dowell m=1 Re[z·coth z] | FEMM 相对对称 1-D | FEMM 相对 Dowell m=1 | 是否夹在两者之间 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 100 kHz | 208.97 | 2.393 | 1.9205 | 1.1690 | 1.1690 | 2.3553 | +64.29% | -18.46% | True |
| 400 kHz | 104.49 | 4.785 | 3.7065 | 2.3553 | 2.3553 | 4.7846 | +57.37% | -22.53% | True |

解读：本模型是有限宽（10 mm × 0.5 mm）孤立铜箔，2-D 边缘电流拥挤使 R_ac/R_dc 高于“宽无限大、两侧对称场”的 1-D 平板值，又低于“单侧场”的 Dowell m=1 值（后者的边界场强是本模型的两倍）。两频率下 FEMM 均落在两个 1-D 参考之间；这只作为物理合理性旁证，门控见下表。

## 校验（门控项决定状态）

| 检查 | 门控 | 通过 | 数值 | 限值 | 说明 |
|---|---|---|---:|---:|---|
| dc_resistance_matches_analytic | 是 | True | 5.660e-15 | 0.001 | \|R_dc(FEMM 0 Hz) - rho*depth/(w*t)\| / R_dc_analytic |
| dc_current_matches_prescribed | 是 | True | 0.000e+00 | 1e-06 | \|I_FEMM - I_set\| / I_set at 0 Hz |
| dc_block_loss_equals_I2R | 是 | True | 8.930e-15 | 1e-05 | \|P_block - Re(V*I)\| / Re(V*I) at 0 Hz |
| ac_100khz_finite_complex_impedance | 是 | True | — | — | Re and Im of V/I are finite |
| ac_100khz_current_matches_prescribed | 是 | True | 0.000e+00 | 1e-05 | \|I_FEMM - I_set\| / I_set, prescribed peak current |
| ac_100khz_block_loss_power_identity | 是 | True | 3.880e-10 | 1e-05 | \|P_block(4) - 0.5*Re(V*I*)\| / (0.5*Re(V*I*)) |
| ac_100khz_r_ac_exceeds_r_dc | 是 | True | 1.920e+00 | 1 | R_ac / R_dc_analytic must exceed 1 (eddy-current loss raises resistance) |
| ac_400khz_finite_complex_impedance | 是 | True | — | — | Re and Im of V/I are finite |
| ac_400khz_current_matches_prescribed | 是 | True | 0.000e+00 | 1e-05 | \|I_FEMM - I_set\| / I_set, prescribed peak current |
| ac_400khz_block_loss_power_identity | 是 | True | 6.798e-11 | 1e-05 | \|P_block(4) - 0.5*Re(V*I*)\| / (0.5*Re(V*I*)) |
| ac_400khz_r_ac_exceeds_r_dc | 是 | True | 3.707e+00 | 1 | R_ac / R_dc_analytic must exceed 1 (eddy-current loss raises resistance) |
| r_ac_increases_with_frequency | 是 | True | 6.158e-03 | 0 | R_ac(400 kHz) > R_ac(100 kHz); difference in ohm |
| equivalent_inductance_stable_across_frequency | 否（参考） | True | 1.153e-02 | 0.05 | \|L(hi)-L(lo)\|/max(L); informative only (includes internal inductance) |
| ac_400khz_mesh_noise_within_1pct | 是 | True | 4.076e-03 | 0.01 | \|R_ac(mesh 0.025 mm) - R_ac(mesh 0.015 mm)\| / R_ac(fine); nodes 15781 vs 32734 |

网格噪声（400 kHz）：细网格 0.015 mm（32734 节点/65219 单元） vs 粗网格 0.025 mm（15781 节点/31313 单元），R_ac 相对差 0.408%（限值 1%）

## 原始文件与清理

- 暂存目录：`D:\Temp\19863\opencode\femm_ac_probe_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_probe_tmp\run_k3ij5gqx`；共 8 个文件 / 17319036 字节；全部删除：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| ac_100khz_fine.ans | 4929074 | `86eae0c451a1314931788ed0b784059e749eb51ed3e4944a73e7e4bb6d1c3dcd` | True |
| ac_100khz_fine.fem | 1883 | `9fe3087f6659b307e7ef4140dd50ddf47792ca515a5fbf26fa2168b5db614c10` | True |
| ac_400khz_coarse.ans | 2323635 | `8826c4ccff7c3219e134d7cd5e776f86943c0cb6fb31f9740c88ccd3e1641dd7` | True |
| ac_400khz_coarse.fem | 1883 | `7b729e5f8960bb4bcd3fed2f63fdaed142cc3767eee2fadf8c5bdb37f0737459` | True |
| ac_400khz_fine.ans | 4930661 | `2c6005b3669219a9c73a233ad7da7422b63b26cf990d8dec761060b7a7f0449d` | True |
| ac_400khz_fine.fem | 1883 | `23d61f68d7d47c636daeb376881002d856366c821172943f705eec8b5e4907b5` | True |
| dc_0hz_fine.ans | 5128139 | `867530d4c34606478a5567829e7e25e5cce9e49ed6c8c44f589d7690a1c7432b` | True |
| dc_0hz_fine.fem | 1878 | `a4ea65b464fe96b7f0382df9d441aeb6e9b7996868bd842e24e4e7f146f273a0` | True |

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.
- No magnetic core, no neighbouring turns/layers, no explicit return conductor geometry; the A = 0 air-box boundary closes the return flux, so proximity effect from a real winding window is not represented.
- Single series circuit with real prescribed peak current; only the self impedance Re(V/I), Im(V/I) of this one extrusion is read.
- FEMM AC block integral (type 4) is the time-average resistive loss 0.5*Re(V*I*) for peak current excitation; at 0 Hz the same integral equals I^2*R. Both conventions were checked against Re(V*I*).
- 1-D slab references assume infinite width; the 2-D finite-width foil (10 mm x 0.5 mm) shows extra current crowding near the edges, so agreement with 1-D is not expected to be exact and the 1-D values are reported as brackets, not truth.
- Mesh-noise check uses only two copper mesh sizes at the highest frequency; it is not a full mesh-convergence study and says nothing about 3-D accuracy.
- Feasibility probe only: NOT a production AC adapter, NOT part of the L2 data factory or surrogate training data, and NOT a hardware design release (NOT_RELEASED).
