# FEMM 2-D AC × Maxwell 3-D 单铜板/双箔交叉核对（5×0.5 mm）

- 状态：`CROSSCHECK_COMPLETE`；记录类型：`auxiliary_crosscheck_comparison`；硬件：`NOT_RELEASED`
- 生成时间（UTC）：`2026-12-28T05:08:35.856387+00:00`
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；全部算例复用同一 `FemmSession`（内置跨进程锁）
- 数据：`ac_crosscheck_femm2d.json`（同目录），本文件由其自动生成；是辅助交叉核对记录，不是 Maxwell 结果记录

## FEMM 真实算例

| case | 截面 (mm) | 深度 (mm) | f (kHz) | 铜网格 (mm) | 节点/单元 | R_dc 解析 (Ω) | R_ac (Ω) | R_ac/R_dc | KCL 电流残差 | 块电流残差 | 功率恒等残差 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| w5_d20_dc_0hz_fine | 5×0.5 | 20 | 0 | 0.015 | 18541/36842 | 0.000137931 | 0.000137931 | 1.0000 | 0.00e+00 | 7.44e-15 | 1.08e-14 |
| w5_d20_ac_100khz_fine | 5×0.5 | 20 | 100 | 0.015 | 18541/36842 | 0.000137931 | 0.000243149 | 1.7628 | 0.00e+00 | 4.08e-13 | 1.71e-11 |
| w5_d20_ac_400khz_fine | 5×0.5 | 20 | 400 | 0.015 | 18541/36842 | 0.000137931 | 0.000461987 | 3.3494 | 0.00e+00 | 2.78e-11 | 3.18e-11 |
| w5_d20_ac_400khz_coarse | 5×0.5 | 20 | 400 | 0.025 | 9752/19253 | 0.000137931 | 0.000464413 | 3.3670 | 0.00e+00 | 9.83e-12 | 2.72e-10 |
| w5_d1000_ac_400khz_fine | 5×0.5 | 1000 | 400 | 0.015 | 18541/36842 | 0.00689655 | 0.0230993 | 3.3494 | 0.00e+00 | 2.78e-11 | 3.18e-11 |
| w10_d1000_dc_0hz_fine | 10×0.5 | 1000 | 0 | 0.015 | 32734/65219 | 0.003448 | 0.003448 | 1.0000 | 0.00e+00 | 3.11e-15 | 8.93e-15 |
| w10_d1000_ac_100khz_fine | 10×0.5 | 1000 | 100 | 0.015 | 32734/65219 | 0.003448 | 0.00662187 | 1.9205 | 0.00e+00 | 2.23e-12 | 3.88e-10 |
| w10_d1000_ac_400khz_fine | 10×0.5 | 1000 | 400 | 0.015 | 32734/65219 | 0.003448 | 0.0127801 | 3.7065 | 0.00e+00 | 3.48e-12 | 6.80e-11 |
| w10_d1000_ac_400khz_coarse | 10×0.5 | 1000 | 400 | 0.025 | 15781/31313 | 0.003448 | 0.0128321 | 3.7216 | 0.00e+00 | 4.06e-11 | 7.60e-10 |

## 5×0.5 mm：FEMM 2-D（深度 20 mm）vs Maxwell 3-D 单铜板（20×5×0.5 mm，σ=58 MS/m）

| f (kHz) | FEMM R_ac/R_dc | Maxwell R_ac/R_dc | 比值相对差 | FEMM R_ac (Ω) | Maxwell R_ac (Ω) | R_ac 相对差 | 双面 1-D 对称板 | 单面 1-D Dowell m=1 | FEMM vs 双面 1-D | Maxwell vs 双面 1-D | ≤5% | ≤8% |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 100 | 1.7628 | 1.6933 | +4.11% | 0.000243149 | 0.000233561 | +4.11% | 1.1689 | 2.3552 | +50.8% | +44.9% | True | True |
| 400 | 3.3494 | 3.3372 | +0.37% | 0.000461987 | 0.000460298 | +0.37% | 2.3552 | 4.7844 | +42.2% | +41.7% | True | True |

- 结论：Finite-width 2-D transverse edge effect supported: FEMM 2-D on the same 5x0.5 mm cross-section agrees with the Maxwell 3-D block within 8% at both frequencies (100 kHz: FEMM 1.7628 vs Maxwell 1.6933 (+4.11%); 400 kHz: FEMM 3.3494 vs Maxwell 3.3372 (+0.37%)), while both sit far above the infinite-width two-sided 1-D slab (100 kHz FEMM +50.8% / Maxwell +44.9% vs two-sided 1-D; 400 kHz FEMM +42.2% / Maxwell +41.7% vs two-sided 1-D). The 42-45% 1-D deviation is therefore reproduced by finite-width 2-D physics and is not evidence of a Maxwell solver error. The residual FEMM-Maxwell gap is consistent with 3-D end/terminal and discretisation differences (not separately quantified here).

## 10×0.5 mm：FEMM 2-D（ac_probe 默认规格）复现与 Maxwell 3-D 双箔（仅背景，不等同）

| f (kHz) | FEMM R_ac/R_dc | 现有探针 R_ac/R_dc | 复现相对差 | 双面 1-D | 单面 1-D Dowell m=1 | Maxwell 双箔每片 R_ac/R_dc | 相对差（仅背景） |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 1.9205 | 1.9205 | +0.00% | 1.1690 | 2.3553 | 1.8969 | +1.24% |
| 400 | 3.7065 | 3.7065 | +0.00% | 2.3553 | 4.7846 | 4.1829 | -11.39% |

- 说明：10×0.5 mm FEMM 是孤立 10 mm 宽铜箔、双面场；Maxwell 双箔每片 5 mm 宽、反向电流、单面场，宽度与边界均不同，不能直接等同。

## FEMM 内部校验

| 检查 | 通过 | 数值 | 限值 |
|---|---|---:|---:|
| w5_d20_dc_0hz_fine_matches_analytic_rdc | True | 2.358e-15 | 0.001 |
| w10_d1000_dc_0hz_fine_matches_analytic_rdc | True | 5.660e-15 | 0.001 |
| w5_d20_dc_0hz_fine_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w5_d20_dc_0hz_fine_kcl_block_current | True | 7.438e-15 | 1e-05 |
| w5_d20_dc_0hz_fine_power_identity | True | 1.081e-14 | 1e-05 |
| w5_d20_ac_100khz_fine_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w5_d20_ac_100khz_fine_kcl_block_current | True | 4.076e-13 | 1e-05 |
| w5_d20_ac_100khz_fine_power_identity | True | 1.711e-11 | 1e-05 |
| w5_d20_ac_400khz_fine_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w5_d20_ac_400khz_fine_kcl_block_current | True | 2.779e-11 | 1e-05 |
| w5_d20_ac_400khz_fine_power_identity | True | 3.176e-11 | 1e-05 |
| w5_d20_ac_400khz_coarse_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w5_d20_ac_400khz_coarse_kcl_block_current | True | 9.829e-12 | 1e-05 |
| w5_d20_ac_400khz_coarse_power_identity | True | 2.723e-10 | 1e-05 |
| w5_d1000_ac_400khz_fine_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w5_d1000_ac_400khz_fine_kcl_block_current | True | 2.779e-11 | 1e-05 |
| w5_d1000_ac_400khz_fine_power_identity | True | 3.176e-11 | 1e-05 |
| w10_d1000_dc_0hz_fine_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w10_d1000_dc_0hz_fine_kcl_block_current | True | 3.109e-15 | 1e-05 |
| w10_d1000_dc_0hz_fine_power_identity | True | 8.930e-15 | 1e-05 |
| w10_d1000_ac_100khz_fine_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w10_d1000_ac_100khz_fine_kcl_block_current | True | 2.225e-12 | 1e-05 |
| w10_d1000_ac_100khz_fine_power_identity | True | 3.880e-10 | 1e-05 |
| w10_d1000_ac_400khz_fine_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w10_d1000_ac_400khz_fine_kcl_block_current | True | 3.480e-12 | 1e-05 |
| w10_d1000_ac_400khz_fine_power_identity | True | 6.798e-11 | 1e-05 |
| w10_d1000_ac_400khz_coarse_kcl_circuit_current | True | 0.000e+00 | 1e-05 |
| w10_d1000_ac_400khz_coarse_kcl_block_current | True | 4.060e-11 | 1e-05 |
| w10_d1000_ac_400khz_coarse_power_identity | True | 7.602e-10 | 1e-05 |
| w5_d20_ac_100khz_exceeds_dc | True | 1.763e+00 | 1.001 |
| w5_d20_ac_400khz_exceeds_dc | True | 3.349e+00 | 1.001 |
| w5_d20_r_ac_increases_with_frequency | True | 2.188e-04 | 0 |
| w10_d1000_ac_100khz_exceeds_dc | True | 1.920e+00 | 1.001 |
| w10_d1000_ac_400khz_exceeds_dc | True | 3.707e+00 | 1.001 |
| w10_d1000_r_ac_increases_with_frequency | True | 6.158e-03 | 0 |
| w5_d20_ac_400khz_mesh_noise | True | 5.251e-03 | 0.01 |
| w10_d1000_ac_400khz_mesh_noise | True | 4.076e-03 | 0.01 |
| w5_depth_scaling_linear_400khz | True | 3.004e-16 | 0.001 |
| w5_ratio_depth_invariant_400khz | True | 2.652e-16 | 0.001 |
| w10_rerun_reproduces_existing_probe | True | 0.000e+00 | 0.001 |

## 原始文件哈希与清理

- 临时目录 `D:\Temp\19863\opencode\femm_ac_crosscheck_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_crosscheck_tmp\run_20261228T050811Z_p38976`；文件数 18，总字节 29810157；全部删除：`True`；状态：`deleted_after_hash_manifest`
- `w10_d1000_ac_100khz_fine.ans` — 4929074 B — `86eae0c451a1314931788ed0b784059e749eb51ed3e4944a73e7e4bb6d1c3dcd`
- `w10_d1000_ac_100khz_fine.fem` — 1883 B — `9fe3087f6659b307e7ef4140dd50ddf47792ca515a5fbf26fa2168b5db614c10`
- `w10_d1000_ac_400khz_coarse.ans` — 2323635 B — `8826c4ccff7c3219e134d7cd5e776f86943c0cb6fb31f9740c88ccd3e1641dd7`
- `w10_d1000_ac_400khz_coarse.fem` — 1883 B — `7b729e5f8960bb4bcd3fed2f63fdaed142cc3767eee2fadf8c5bdb37f0737459`
- `w10_d1000_ac_400khz_fine.ans` — 4930661 B — `2c6005b3669219a9c73a233ad7da7422b63b26cf990d8dec761060b7a7f0449d`
- `w10_d1000_ac_400khz_fine.fem` — 1883 B — `23d61f68d7d47c636daeb376881002d856366c821172943f705eec8b5e4907b5`
- `w10_d1000_dc_0hz_fine.ans` — 5128139 B — `867530d4c34606478a5567829e7e25e5cce9e49ed6c8c44f589d7690a1c7432b`
- `w10_d1000_dc_0hz_fine.fem` — 1878 B — `a4ea65b464fe96b7f0382df9d441aeb6e9b7996868bd842e24e4e7f146f273a0`
- `w5_d1000_ac_400khz_fine.ans` — 2755403 B — `52dd4923c934ad5ae58c93b6834721bf3b2a38c2c08ea8a69578a8e51d561c9f`
- `w5_d1000_ac_400khz_fine.fem` — 1891 B — `364ceaa95a5716cc454aa23d1d9c97cfb73115cb3c0acb3ce63f2a15f2a93b62`
- `w5_d20_ac_100khz_fine.ans` — 2754373 B — `3dafa19b59a794fe1c763674be44d8690ac945d75e3992348755f33ea6b8571f`
- `w5_d20_ac_100khz_fine.fem` — 1889 B — `3107c136e8e78ccdabf75ab52750f8823c4b5c1ebefde518850198e444f4352e`
- `w5_d20_ac_400khz_coarse.ans` — 1403531 B — `412c4fe6f811676b41cc17ddb4a2f43ffa669ecc87ab82d476701f1329c79fe7`
- `w5_d20_ac_400khz_coarse.fem` — 1889 B — `f4590067cfbd7dd66ed988e89aa7844acee704387a00ce036cec45b061a988f3`
- `w5_d20_ac_400khz_fine.ans` — 2755401 B — `f72bcae3c854c7ce1aed4e5ca84825676ee6eb063e4a770908138586dc83c8a6`
- `w5_d20_ac_400khz_fine.fem` — 1889 B — `ab9f6a268fd8a51f911b038000cf531f89fbb8cbd8bd11d555a9bc45f5525fde`
- `w5_d20_dc_0hz_fine.ans` — 2812971 B — `1a89b160ad53f81fc45eea1f6c442d651b998561fc98b267c54b5c7254b2eab2`
- `w5_d20_dc_0hz_fine.fem` — 1884 B — `6f3434da7244c75c8992afc7c9f81981553e4c75be7b1615f2184b8ff835ebfb`

## 局限

- FEMM 2-D planar extrusion has no 3-D end faces, terminals or lead effects; the Maxwell 3-D block has 1 A current terminals on both 20 mm end faces, so an exact match is not expected.
- FEMM air box is 30 x 20 mm with A=0 outer boundary; Maxwell air region pads are 6 mm in y/z and 0 mm in x. Outer-boundary placement differs and is not swept here.
- FEMM 2-D uses one series circuit with prescribed peak current (single solid conductor); Maxwell 3-D uses solid current terminals with eddy effects enabled. Both conventions are peak 1 A, time-average loss, so R_ac = Re(V/I) in FEMM equals 2*P/I_peak^2 in Maxwell.
- Two-mesh noise check (0.015 vs 0.025 mm copper mesh at 400 kHz) is a coarse/fine indicator, not a full convergence or Richardson-extrapolation study.
- Depth check (20 mm vs 1.0 m) only verifies the exact linear depth scaling of the 2-D planar formulation; it does not validate 3-D physics.
- 10x0.5 mm FEMM vs Maxwell 3-D two foils is context only: width (10 vs 5 mm), field boundary (two-sided vs single-sided) and dimensionality differ; no equivalence is claimed.
- The Maxwell 3-D block record remains UNVERIFIED_LIVE for its original 1-D postcheck; this cross-check does not change, overwrite or re-grade any Maxwell artifact or validation summary.
- Raw .fem/.ans files are hashed and deleted; only hashes/sizes are retained, so they cannot be re-inspected from the JSON later (re-run the script to regenerate).
- Research coupon comparison only; NOT_RELEASED.
