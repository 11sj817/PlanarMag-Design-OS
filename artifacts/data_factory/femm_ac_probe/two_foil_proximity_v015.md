# FEMM 2-D 交流双铜箔邻近效应 vs Maxwell 3-D 双箔 / 1-D 参考（V0.1.5）

- **状态：`VERIFIED_LIVE_AC_2D_TWO_FOIL`** — Real FEMM 4.2 2-D planar AC magnetics solved live for the opposite-current two-foil model: 0 Hz anchor, 100 kHz fine, 400 kHz fine, 400 kHz coarse mesh, depth 1.0 m scaling and wider-box checks; all gating checks passed (DC anchor, per-foil KCL/block current, total and per-foil power identity, non-negative losses, mirror symmetry, R_ac > R_dc, R_ac increasing with frequency, mesh noise <= 1%, depth invariance, wide-box <= 2%). This verifies only this bounded 2-D probe model; it says nothing by itself about 3-D accuracy or hardware release.
- 生成时间（UTC）：`2026-12-28T12:30:41.417910+00:00`；耗时 24.9 s
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用（未手动加锁）
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），有涡流；两片实心铜箔、各自串联电路、反向峰值电流 ±1 A；**仅是本探针模型的实测结果，不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）**
- 数据：`two_foil_proximity_v015.json`（同目录），本文件由其自动生成

## 模型与设置

- 几何（对应 Maxwell `maxwell_3d_two_foils.json` 截面）：两片铜箔每片 5 mm（x，宽）× 0.5 mm（y，厚），y 向间隙 0.2 mm（中心距 0.7 mm）；挤出深度 20 mm（= Maxwell 箔长 20 mm；R_ac/R_dc 与 2-D 深度无关），深度检查 1 m
- 空气盒：基准 30 mm × 20 mm（half-axes 15 × 10 mm）；更宽检查盒 60 mm × 40 mm；外边界均为 A = 0（Prescribed A, A0 = 0）
- 铜：μr = 1，ρ = 1.724e-08 Ω·m → σ = 58.0046 MS/m（`mi_addmaterial` 的 Cduct 单位为 MS/m）；每片 R_dc = ρ·depth/(w·t) = 0.00013792 Ω，两片合计 0.00027584 Ω
- 电路/激励：两片各自独立串联电路（circuittype = 1，turns = 1）：`foil_1`（foil 1 下片，y = −0.35 mm，+1 A 峰值，出纸面）与 `foil_2`（foil 2 上片，y = +0.35 mm，−1 A 峰值，入纸面）；频率 0 Hz（仅直流锚点）、100 kHz、400 kHz
- 网格：铜细网格 0.015 mm、粗网格 0.025 mm（仅最高频噪声检查），空气 0.5 mm；坐标映射：FEMM 截面 =（Maxwell 宽 x，Maxwell 叠层 z），出纸面 = Maxwell 箔长 +x

## 真实求解结果（FEMM 复电路读数，每片）

| case | f (kHz) | depth (m) | box (mm) | 铜网格 (mm) | 节点/单元 | 箔 | I 设定 (A) | R_ac (mΩ) | X (mΩ) | R_ac/R_dc | P_block(4) (W) | P_circuit (W) | 电流残差 | 功率残差 |
|---|---:|---:|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| dc_0hz_fine | 0 | 0.02 | 30×20 | 0.015 | 32600/64944 | foil_1 | 1 | 0.137920 | 0.000000 | 1.0000 | 0.00013792 | 0.00013792 | 0.00e+00 | 7.86e-16 |
| dc_0hz_fine | 0 | 0.02 | 30×20 | 0.015 | 32600/64944 | foil_2 | -1 | 0.137920 | -0.000000 | 1.0000 | 0.00013792 | 0.00013792 | 0.00e+00 | 7.86e-15 |
| ac_100khz_fine | 100 | 0.02 | 30×20 | 0.015 | 32600/64944 | foil_1 | 1 | 0.265497 | 0.556287 | 1.9250 | 0.000132756 | 0.000132748 | 0.00e+00 | 5.57e-05 |
| ac_100khz_fine | 100 | 0.02 | 30×20 | 0.015 | 32600/64944 | foil_2 | -1 | 0.265503 | 0.556099 | 1.9251 | 0.000132744 | 0.000132751 | 0.00e+00 | 5.57e-05 |
| ac_400khz_fine | 400 | 0.02 | 30×20 | 0.015 | 32600/64944 | foil_1 | 1 | 0.553865 | 1.702492 | 4.0158 | 0.00027694 | 0.000276933 | 0.00e+00 | 2.60e-05 |
| ac_400khz_fine | 400 | 0.02 | 30×20 | 0.015 | 32600/64944 | foil_2 | -1 | 0.553856 | 1.701738 | 4.0158 | 0.000276921 | 0.000276928 | 0.00e+00 | 2.60e-05 |
| ac_400khz_coarse | 400 | 0.02 | 30×20 | 0.025 | 15442/30628 | foil_1 | 1 | 0.555405 | 1.700565 | 4.0270 | 0.000277707 | 0.000277703 | 0.00e+00 | 1.52e-05 |
| ac_400khz_coarse | 400 | 0.02 | 30×20 | 0.025 | 15442/30628 | foil_2 | -1 | 0.555394 | 1.700512 | 4.0269 | 0.000277693 | 0.000277697 | 0.00e+00 | 1.52e-05 |
| ac_400khz_depth1m_fine | 400 | 1 | 30×20 | 0.015 | 32600/64944 | foil_1 | 1 | 27.693250 | 85.124593 | 4.0158 | 0.013847 | 0.0138466 | 0.00e+00 | 2.60e-05 |
| ac_400khz_depth1m_fine | 400 | 1 | 30×20 | 0.015 | 32600/64944 | foil_2 | -1 | 27.692822 | 85.086878 | 4.0158 | 0.0138461 | 0.0138464 | 0.00e+00 | 2.60e-05 |
| ac_400khz_widebox_fine | 400 | 0.02 | 60×40 | 0.015 | 39319/78244 | foil_1 | 1 | 0.556299 | 1.706335 | 4.0335 | 0.000278098 | 0.000278149 | 0.00e+00 | 1.83e-04 |
| ac_400khz_widebox_fine | 400 | 0.02 | 60×40 | 0.015 | 39319/78244 | foil_2 | -1 | 0.556088 | 1.705331 | 4.0320 | 0.000278095 | 0.000278044 | 0.00e+00 | 1.83e-04 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（f > 0 为复数相量）。每片 `R_ac = Re(V/I)`，`X = Im(V/I)`。AC 下每片电阻损耗块积分（类型 4）为峰值电流对应的时间平均损耗 `0.5·Re(V·I*)`；0 Hz 下为 `Re(V·I*) = I²R`。两片为独立电路，串联总 R_ac = 两片 R_ac 之和为后处理求和。

## 与 Maxwell 3-D 双箔 / 1-D 参考对比（每片 R_ac/R_dc）

| f (kHz) | FEMM 2-D 每片 R_ac/R_dc | Maxwell 3-D 每片 R_ac/R_dc | FEMM vs Maxwell | ≤10% | Dowell m=1 | FEMM vs Dowell | Maxwell vs Dowell | 两面对称 1-D 平板 | FEMM vs 两面对称 | 夹在 1-D 之间 |
|---:|---:|---:|---:|:---:|---:|---:|---:|---:|---:|:---:|
| 100 | 1.9250 | 1.8969 | +1.48% | 是 | 2.3553 | -18.27% | -19.46% | 1.1690 | +64.68% | 是 |
| 400 | 4.0158 | 4.1829 | -3.99% | 是 | 4.7846 | -16.07% | -12.57% | 2.3553 | +70.50% | 是 |

- `100 kHz per-foil R_ac/R_dc: FEMM 2-D 1.9250, Maxwell 3-D 1.8969 (+1.48% FEMM vs Maxwell); Dowell m=1 2.3553 (FEMM -18.27%), two-sided slab 1.1690 (FEMM +64.68%).`
- `400 kHz per-foil R_ac/R_dc: FEMM 2-D 4.0158, Maxwell 3-D 4.1829 (-3.99% FEMM vs Maxwell); Dowell m=1 4.7846 (FEMM -16.07%), two-sided slab 2.3553 (FEMM +70.50%).`

**结论（自动生成，仅限本模型）：** FEMM 2-D two-foil per-foil R_ac/R_dc vs Maxwell 3-D: 100 kHz: FEMM 1.9250 vs Maxwell 1.8969 (+1.48%); 400 kHz: FEMM 4.0158 vs Maxwell 4.1829 (-3.99%); max |rel diff| = 3.99%. Both frequencies agree within the 10% comparison threshold, so the 2-D opposite-current cross-section explains the dominant proximity effect of the 3-D foil pair; the residual gap is consistent with 3-D end/terminal effects, transverse edge crowding and discretisation differences (not separated here). vs 1-D references, FEMM differs from the matching single-sided Dowell m=1 factor by -18.27%, -16.07% and from the isolated two-sided symmetric slab by +64.68%, +70.50%.

说明：Maxwell 3-D 数字只读取自 `artifacts/maxwell_v012/maxwell_3d_two_foils.json`（每片 R_ac/R_dc 由总 SolidLoss 等分假设得到）；其电导率 58 MS/m 与 FEMM 的 1/1.724e-8 = 58.0046 MS/m 差 0.008%。Dowell m=1 是反向电流双箔（每片单侧场）的匹配 1-D 参考，两面对称平板是孤立箔对照；1-D 均假设无限宽，有限宽 5 mm 箔存在边缘拥挤，偏离 1-D 属预期。

## 校验（门控项决定状态）

| 检查 | 门控 | 通过 | 数值 | 限值 | 说明 |
|---|---|---|---:|---:|---|
| dc_0hz_fine_kcl_circuit_current | 是 | True | 0.000e+00 | 1e-05 | max over both foils of \|I_circuit - I_prescribed_signed\| / I_peak (FEMM circuit readback) |
| dc_0hz_fine_kcl_block_current | 是 | True | 1.110e-15 | 1e-05 | max over both foils of \|I_block_integral - I_prescribed_signed\| / I_peak (current conservation in each solid foil) |
| dc_0hz_fine_power_identity_total | 是 | True | 4.324e-15 | 1e-05 | \|sum_foils P_block(4) - sum_foils P_circuit\| / \|sum P_circuit\|; P_circuit=0.5*Re(V I*) for f>0, Re(V I*) at 0 Hz |
| dc_0hz_fine_power_identity_per_foil | 是 | True | 7.861e-15 | 0.0005 | max over both foils of \|P_block(4) - P_circuit\| / \|P_circuit\|; mesh-asymmetry residual between the two mirror foils; pair-total identity is gated separately at 1e-5 |
| dc_0hz_fine_losses_non_negative | 是 | True | 1.379e-04 | 0 | both foils: R_ac > 0, resistive block loss >= 0, circuit real power >= 0 (values reported for min block loss and min R_ac separately) |
| dc_0hz_fine_foil_mirror_symmetry | 是 | True | 2.948e-15 | 0.001 | \|R_foil1 - R_foil2\| / mean(\|R\|): two mirror-symmetric foils with opposite currents must have equal loss |
| ac_100khz_fine_kcl_circuit_current | 是 | True | 0.000e+00 | 1e-05 | max over both foils of \|I_circuit - I_prescribed_signed\| / I_peak (FEMM circuit readback) |
| ac_100khz_fine_kcl_block_current | 是 | True | 1.733e-11 | 1e-05 | max over both foils of \|I_block_integral - I_prescribed_signed\| / I_peak (current conservation in each solid foil) |
| ac_100khz_fine_power_identity_total | 是 | True | 7.806e-11 | 1e-05 | \|sum_foils P_block(4) - sum_foils P_circuit\| / \|sum P_circuit\|; P_circuit=0.5*Re(V I*) for f>0, Re(V I*) at 0 Hz |
| ac_100khz_fine_power_identity_per_foil | 是 | True | 5.574e-05 | 0.0005 | max over both foils of \|P_block(4) - P_circuit\| / \|P_circuit\|; mesh-asymmetry residual between the two mirror foils; pair-total identity is gated separately at 1e-5 |
| ac_100khz_fine_losses_non_negative | 是 | True | 1.327e-04 | 0 | both foils: R_ac > 0, resistive block loss >= 0, circuit real power >= 0 (values reported for min block loss and min R_ac separately) |
| ac_100khz_fine_foil_mirror_symmetry | 是 | True | 2.256e-05 | 0.001 | \|R_foil1 - R_foil2\| / mean(\|R\|): two mirror-symmetric foils with opposite currents must have equal loss |
| ac_400khz_fine_kcl_circuit_current | 是 | True | 0.000e+00 | 1e-05 | max over both foils of \|I_circuit - I_prescribed_signed\| / I_peak (FEMM circuit readback) |
| ac_400khz_fine_kcl_block_current | 是 | True | 5.352e-11 | 1e-05 | max over both foils of \|I_block_integral - I_prescribed_signed\| / I_peak (current conservation in each solid foil) |
| ac_400khz_fine_power_identity_total | 是 | True | 3.937e-11 | 1e-05 | \|sum_foils P_block(4) - sum_foils P_circuit\| / \|sum P_circuit\|; P_circuit=0.5*Re(V I*) for f>0, Re(V I*) at 0 Hz |
| ac_400khz_fine_power_identity_per_foil | 是 | True | 2.603e-05 | 0.0005 | max over both foils of \|P_block(4) - P_circuit\| / \|P_circuit\|; mesh-asymmetry residual between the two mirror foils; pair-total identity is gated separately at 1e-5 |
| ac_400khz_fine_losses_non_negative | 是 | True | 2.769e-04 | 0 | both foils: R_ac > 0, resistive block loss >= 0, circuit real power >= 0 (values reported for min block loss and min R_ac separately) |
| ac_400khz_fine_foil_mirror_symmetry | 是 | True | 1.547e-05 | 0.001 | \|R_foil1 - R_foil2\| / mean(\|R\|): two mirror-symmetric foils with opposite currents must have equal loss |
| ac_400khz_coarse_kcl_circuit_current | 是 | True | 0.000e+00 | 1e-05 | max over both foils of \|I_circuit - I_prescribed_signed\| / I_peak (FEMM circuit readback) |
| ac_400khz_coarse_kcl_block_current | 是 | True | 1.003e-10 | 1e-05 | max over both foils of \|I_block_integral - I_prescribed_signed\| / I_peak (current conservation in each solid foil) |
| ac_400khz_coarse_power_identity_total | 是 | True | 5.721e-10 | 1e-05 | \|sum_foils P_block(4) - sum_foils P_circuit\| / \|sum P_circuit\|; P_circuit=0.5*Re(V I*) for f>0, Re(V I*) at 0 Hz |
| ac_400khz_coarse_power_identity_per_foil | 是 | True | 1.516e-05 | 0.0005 | max over both foils of \|P_block(4) - P_circuit\| / \|P_circuit\|; mesh-asymmetry residual between the two mirror foils; pair-total identity is gated separately at 1e-5 |
| ac_400khz_coarse_losses_non_negative | 是 | True | 2.777e-04 | 0 | both foils: R_ac > 0, resistive block loss >= 0, circuit real power >= 0 (values reported for min block loss and min R_ac separately) |
| ac_400khz_coarse_foil_mirror_symmetry | 是 | True | 2.059e-05 | 0.001 | \|R_foil1 - R_foil2\| / mean(\|R\|): two mirror-symmetric foils with opposite currents must have equal loss |
| ac_400khz_depth1m_fine_kcl_circuit_current | 是 | True | 0.000e+00 | 1e-05 | max over both foils of \|I_circuit - I_prescribed_signed\| / I_peak (FEMM circuit readback) |
| ac_400khz_depth1m_fine_kcl_block_current | 是 | True | 5.352e-11 | 1e-05 | max over both foils of \|I_block_integral - I_prescribed_signed\| / I_peak (current conservation in each solid foil) |
| ac_400khz_depth1m_fine_power_identity_total | 是 | True | 3.937e-11 | 1e-05 | \|sum_foils P_block(4) - sum_foils P_circuit\| / \|sum P_circuit\|; P_circuit=0.5*Re(V I*) for f>0, Re(V I*) at 0 Hz |
| ac_400khz_depth1m_fine_power_identity_per_foil | 是 | True | 2.603e-05 | 0.0005 | max over both foils of \|P_block(4) - P_circuit\| / \|P_circuit\|; mesh-asymmetry residual between the two mirror foils; pair-total identity is gated separately at 1e-5 |
| ac_400khz_depth1m_fine_losses_non_negative | 是 | True | 1.385e-02 | 0 | both foils: R_ac > 0, resistive block loss >= 0, circuit real power >= 0 (values reported for min block loss and min R_ac separately) |
| ac_400khz_depth1m_fine_foil_mirror_symmetry | 是 | True | 1.547e-05 | 0.001 | \|R_foil1 - R_foil2\| / mean(\|R\|): two mirror-symmetric foils with opposite currents must have equal loss |
| ac_400khz_widebox_fine_kcl_circuit_current | 是 | True | 0.000e+00 | 1e-05 | max over both foils of \|I_circuit - I_prescribed_signed\| / I_peak (FEMM circuit readback) |
| ac_400khz_widebox_fine_kcl_block_current | 是 | True | 7.195e-11 | 1e-05 | max over both foils of \|I_block_integral - I_prescribed_signed\| / I_peak (current conservation in each solid foil) |
| ac_400khz_widebox_fine_power_identity_total | 是 | True | 3.755e-10 | 1e-05 | \|sum_foils P_block(4) - sum_foils P_circuit\| / \|sum P_circuit\|; P_circuit=0.5*Re(V I*) for f>0, Re(V I*) at 0 Hz |
| ac_400khz_widebox_fine_power_identity_per_foil | 是 | True | 1.832e-04 | 0.0005 | max over both foils of \|P_block(4) - P_circuit\| / \|P_circuit\|; mesh-asymmetry residual between the two mirror foils; pair-total identity is gated separately at 1e-5 |
| ac_400khz_widebox_fine_losses_non_negative | 是 | True | 2.781e-04 | 0 | both foils: R_ac > 0, resistive block loss >= 0, circuit real power >= 0 (values reported for min block loss and min R_ac separately) |
| ac_400khz_widebox_fine_foil_mirror_symmetry | 是 | True | 3.784e-04 | 0.001 | \|R_foil1 - R_foil2\| / mean(\|R\|): two mirror-symmetric foils with opposite currents must have equal loss |
| dc_0hz_fine_per_foil_r_dc_matches_analytic | 是 | True | 2.162e-15 | 0.001 | max over both foils \|R_dc(FEMM 0 Hz) - rho*depth/(w*t)\| / analytic |
| ac_100khz_exceeds_dc | 是 | True | 1.925e+00 | 1 | mean per-foil R_ac / R_dc_analytic must exceed 1 (eddy-current loss raises resistance) |
| ac_400khz_exceeds_dc | 是 | True | 4.016e+00 | 1 | mean per-foil R_ac / R_dc_analytic must exceed 1 (eddy-current loss raises resistance) |
| r_ac_increases_with_frequency | 是 | True | 2.884e-04 | 0 | mean per-foil R_ac(400 kHz) > R_ac(100 kHz); difference in ohm |
| ac_400khz_mesh_noise_within_1pct | 是 | True | 2.778e-03 | 0.01 | \|mean R_ac(coarse copper mesh 0.025 mm) - mean R_ac(fine 0.015 mm)\| / R_ac(fine); nodes 15442 vs 32600 |
| ac_400khz_depth_scaling_linear | 是 | True | 0.000e+00 | 0.001 | \|mean R_ac(depth 1 m) - 50 * mean R_ac(depth 0.02 m)\| / expected |
| ac_400khz_depth_ratio_invariant | 是 | True | 2.212e-16 | 0.001 | \|(R_ac/R_dc at depth 1 m) - (R_ac/R_dc at 0.02 m)\| / (R_ac/R_dc at 0.02 m); R_ac/R_dc is independent of the 2-D extrusion depth |
| ac_400khz_wide_box_within_2pct | 是 | True | 4.212e-03 | 0.02 | (mean R_ac(60 x 40 mm box) - mean R_ac(30 x 20 mm box)) / baseline; wider air box (A=0 boundary moved out) sensitivity at the highest frequency |

## 原始文件与清理

- 暂存目录：`D:\Temp\19863\opencode\femm_ac_two_foil_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_two_foil_tmp\run_cyakzyzu`；共 12 个文件 / 28181610 字节；全部删除：`True`；暂存根目录已移除：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| ac_100khz_fine.ans | 4925571 | `ddce745f2813616fd1edb8061e6ce3bd25714a75f0b39b3935c4af8371d215f8` | True |
| ac_100khz_fine.fem | 2361 | `afa20e72bcbf5466fd0ab7a7e924a2216c5f5bb3efa0ab3656e877a47ee3725a` | True |
| ac_400khz_coarse.ans | 2283867 | `8e4484fcf053764d0e7e4233a5afda21bc1f0c91edf0ded368bfa8489a56b007` | True |
| ac_400khz_coarse.fem | 2361 | `105626b41f35af58daba74908e786213fe95d044d7e83776e37aa625bbcb7311` | True |
| ac_400khz_depth1m_fine.ans | 4925652 | `a7287d725a783b5cb149882c2f575c0668e221ad9cb3a78d8f9421c5b8a244fb` | True |
| ac_400khz_depth1m_fine.fem | 2363 | `6ec5c05a119f6dd0412265e3120140d33837a98f6ad39756a6e7f7c8a5e06ae9` | True |
| ac_400khz_fine.ans | 4925650 | `2844558eba59659bfb951168a50018978e210fb89fd1f742e4e3e3f97617b8fd` | True |
| ac_400khz_fine.fem | 2361 | `c48b394cfc587d3efbfe1885fc3e6ec129e6725fbd84b3b315c58ca8327ac3f8` | True |
| ac_400khz_widebox_fine.ans | 5937125 | `1ea400d2fbc585ff82b1e419ea46e5115c126317332a1979b0eada1652d6f0ac` | True |
| ac_400khz_widebox_fine.fem | 2361 | `23f01183a9cac31affbc218e589a6ff0d94a6f11920d5b3160337b7b3210f40a` | True |
| dc_0hz_fine.ans | 5169582 | `ca54e94cb1a7b11c4b1e4a4b033fe03f56f7194ca2b9720ca18bead367d4377e` | True |
| dc_0hz_fine.fem | 2356 | `0fd65c3ce66a6f9903b39c4f82c96a513618c19af49111fdf8015124f9cd31e8` | True |

## 只读源产物哈希（运行前后）

- `maxwell_two_foils` (`artifacts/maxwell_v012/maxwell_3d_two_foils.json`): unchanged=`True`，sha256=`b2dadf4af33ccf292623d25622e35c26476d108e2676e353f5d9e09e7a377d6c`
- `femm_ac_single_foil_probe` (`artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`): unchanged=`True`，sha256=`17efe17738faa02c324b26a353447baf2c9e4740f8f8828d26f0d10383aa1f34`
- `femm2d_maxwell3d_crosscheck_v014` (`artifacts/maxwell_v012/ac_crosscheck_femm2d.json`): unchanged=`True`，sha256=`820f2e68dd087883ed7079dede6201c00df50f82d4ac810eecd5087b26a71765`

## 局限与边界

- 2-D planar extrusion of two isolated rectangular foils (depth 0.020 m); no 3-D end faces, current terminals, leads, vias or finite-length effects. The Maxwell 3-D benchmark has 1 A peak current terminals on both 20 mm end faces.
- No magnetic core; the proximity field comes only from the opposite-current foil pair. The A = 0 air-box boundary closes the small external dipole field.
- The two foils are separate FEMM series circuits with real prescribed peak currents +1 A / -1 A; the derived series R_ac (= R_foil1 + R_foil2) and total loss are post-processing sums. Mutual flux linkage is included in each circuit voltage.
- Copper resistivity: FEMM uses rho = 1.724e-08 ohm*m (58.0046 MS/m) as specified for this probe; the Maxwell source record used sigma = 58 MS/m (rho = 1.7241379e-8 ohm*m). The 0.008% conductivity difference slightly shifts R_ac in ohm; R_ac/R_dc is unaffected.
- Mesh-noise check is a two-mesh indicator only (copper 0.025 mm vs 0.015 mm at 400 kHz, air mesh fixed at 0.5 mm); it is not a full convergence or Richardson-extrapolation study.
- Air-box check is a single wider box (60 x 40 mm vs 30 x 20 mm, same A = 0 boundary and meshes) at the highest frequency only.
- Depth check (20 mm vs 1.0 m) only confirms the exact linear scaling of the 2-D planar formulation; it does not validate 3-D physics.
- Per-foil FEMM block-integral (type 4) versus 0.5*Re(V I*) shows an antisymmetric residual of ~3e-5 (baseline fine meshes) up to ~2e-4 (wider-box mesh) between the two mirror foils, consistent with the mesh-induced top/bottom asymmetry; the pair total identity is < 1e-9 and is gated at 1e-5, while the per-foil identity is gated at 5e-4.
- 1-D references assume an infinite-width foil; the 5 mm wide 2-D foils carry finite-width edge crowding and gap fringing, so deviation from Dowell m=1 is expected and the 1-D values are plausibility references, not gating truth.
- This is an L2 FEMM 2-D probe only: not a production AC adapter, not surrogate training data, not a re-grading of the Maxwell record, and hardware remains NOT_RELEASED.
- Raw .fem/.ans files are SHA-256 hashed, size-recorded and deleted; only hashes/sizes remain, so raw files cannot be re-inspected from the JSON (re-run the script to regenerate).
