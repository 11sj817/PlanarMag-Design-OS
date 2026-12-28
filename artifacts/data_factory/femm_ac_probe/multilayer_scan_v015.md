# FEMM 2-D 交流多层箔邻近效应真实扫描（4 层，block vs interleaved）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 6/6 planned case(s); every recorded case passed its gating checks (finite complex V/I, prescribed-current KCL for each layer, net ampere-turn zero, block-current KCL, total power identity, per-layer block loss > 0 and F_R,k >= 1) and the coarse/fine two-mesh noise check passed. VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer probe model. 100 kHz: FEMM F_R block 4.978 vs interleaved 1.881 (ratio 0.378); Dowell 1-D F_R block 7.101 vs interleaved 2.355 (ratio 0.332); trend_agrees=True | 400 kHz: FEMM F_R block 11.188 vs interleaved 4.016 (ratio 0.359); Dowell 1-D F_R block 14.501 vs interleaved 4.785 (ratio 0.330); trend_agrees=True. Global topology trend agrees with Dowell: True
- 生成时间（UTC）：`2026-12-28T12:37:06.041580+00:00`；总耗时 94.7 s（取锁等待 35.24 s，求解阶段 59.3 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型的实测结果，不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）
- 数据：`multilayer_scan_v015.json`（同目录），本文件由其自动生成

## 模型与电路

- 几何：4 层铜箔，每层宽 10 mm（x）× 厚 0.5 mm（y），层间绝缘 0.2 mm 真空间隔（电导率为 0），堆叠总高 2.6 mm，层中心 y（自下而上 L1→L4）= -1.05, -0.35, 0.35, 1.05 mm；空气盒 30 mm × 20 mm，外边界 A = 0，挤出深度 depth = 1 m
- 铜：ρ = 1.724e-08 Ω·m（20°C 固定），σ = 58.00464 MS/m（`mi_addmaterial` 的 Cduct 单位），μr = 1；单层直流电阻 R_dc_layer = ρ·depth/(w·t) = 0.003448 Ω，4 层串联等效 R_dc_total = 0.013792 Ω，对应直流总损耗 P_dc = 0.5·Σ I_set,k²·R_dc_layer = 0.001724 W
- 电路：每层为独立串联电路（circuittype = 1，turns = 1），施加 prescribed 实数峰值电流（L1→L4，自下而上）：block = [1, 1, -1, -1] × 0.5 A，interleaved = [1, -1, 1, -1] × 0.5 A；即正向 2 层各 +0.5 A（合计 +1 A 峰值）、反向 2 层各 −0.5 A（合计 −1 A 峰值），净安匝为 0
- 频率：100 kHz、400 kHz（主频率 100 kHz）；铜网格 fine = 0.02 mm、coarse = 0.035 mm，空气网格 0.25 mm；precision = 1e-09，min_angle = 30°，acsolver = 0
- 电阻定义：每层物理损耗取该层块积分 `mo_blockintegral(4)`，逐层 `R_ac,k = P_block,k/(0.5·I_set,k²)`、`F_R,k = R_ac,k/R_dc_layer`；总 `R_ac,total = Σ R_ac,k`（4 层同 |I| = 0.5 A 串联等效）、`F_R,total = R_ac,total/R_dc,total = P_total/P_dc`。各层 `Z_k = V_k/I_k` 为端口复阻抗；多电流源导体中单层端口实功率可与该层焦耳损耗不同（互感场功率转移），仅总和满足功率恒等式，逐层端口值与块损耗均列出

## 真实 FEMM 求解结果

| case | 层序 | 频率 (kHz) | 网格 (mm) | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | P_dc (W) | 最大电流残差 | 净安匝残差 | 块电流残差 | 功率恒等式残差 | 通过 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| block_t0p5mm_f100khz_fine | block | 100 | 0.02 | 76344/152289 | 4.9784 | 0.0686614 | 0.00858268 | 0.001724 | 0.00e+00 | 0.00e+00 | 1.03e-10 | 1.68e-10 | True |
| interleaved_t0p5mm_f100khz_fine | interleaved | 100 | 0.02 | 76344/152289 | 1.8812 | 0.0259452 | 0.00324315 | 0.001724 | 0.00e+00 | 0.00e+00 | 9.29e-11 | 5.77e-11 | True |
| block_t0p5mm_f100khz_coarse | block | 100 | 0.035 | 33252/66104 | 4.9894 | 0.0688135 | 0.00860169 | 0.001724 | 0.00e+00 | 0.00e+00 | 1.71e-10 | 1.25e-10 | True |
| interleaved_t0p5mm_f100khz_coarse | interleaved | 100 | 0.035 | 33252/66104 | 1.8837 | 0.0259801 | 0.00324752 | 0.001724 | 0.00e+00 | 0.00e+00 | 1.42e-10 | 1.34e-11 | True |
| block_t0p5mm_f400khz_fine | block | 400 | 0.02 | 76344/152289 | 11.1877 | 0.1543 | 0.0192875 | 0.001724 | 0.00e+00 | 0.00e+00 | 2.10e-10 | 2.37e-10 | True |
| interleaved_t0p5mm_f400khz_fine | interleaved | 400 | 0.02 | 76344/152289 | 4.0163 | 0.0553921 | 0.00692402 | 0.001724 | 0.00e+00 | 0.00e+00 | 2.72e-10 | 1.59e-10 | True |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`；`Z_k = V_k/I_k`；AC 下 `mo_blockintegral(4)` 为峰值电流对应的时间平均电阻损耗 `0.5·Re(V·I*)`（总功率恒等式按 4 个电路求和校验）。

### 逐层读数（各已求解 case）

| case | 层 | 设定峰值电流 (A) | Re(Z_k) (Ω) | Im(Z_k) (Ω) | 端口实功率 (W) | 块电阻损耗 (W) | R_ac,k (Ω) | F_R,k |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| block_t0p5mm_f100khz_fine | L1 | +0.50 | 0.0219445 | 0.0579983 | 0.00274307 | 0.000774984 | 0.00619987 | 1.7981 |
| block_t0p5mm_f100khz_fine | L2 | +0.50 | 0.0123859 | 0.0295465 | 0.00154824 | 0.00351637 | 0.0281309 | 8.1586 |
| block_t0p5mm_f100khz_fine | L3 | -0.50 | 0.0123861 | 0.0295476 | 0.00154826 | 0.00351634 | 0.0281307 | 8.1586 |
| block_t0p5mm_f100khz_fine | L4 | -0.50 | 0.0219449 | 0.0579995 | 0.00274311 | 0.000774988 | 0.00619991 | 1.7981 |
| interleaved_t0p5mm_f100khz_fine | L1 | +0.50 | 0.0112656 | 0.0282811 | 0.0014082 | 0.000835846 | 0.00668677 | 1.9393 |
| interleaved_t0p5mm_f100khz_fine | L2 | -0.50 | 0.00170691 | -0.000170224 | 0.000213364 | 0.000785715 | 0.00628572 | 1.8230 |
| interleaved_t0p5mm_f100khz_fine | L3 | +0.50 | 0.00170695 | -0.000170764 | 0.000213369 | 0.000785738 | 0.0062859 | 1.8231 |
| interleaved_t0p5mm_f100khz_fine | L4 | -0.50 | 0.0112658 | 0.0282816 | 0.00140822 | 0.00083585 | 0.0066868 | 1.9393 |
| block_t0p5mm_f100khz_coarse | L1 | +0.50 | 0.0219968 | 0.057983 | 0.00274961 | 0.000776183 | 0.00620946 | 1.8009 |
| block_t0p5mm_f100khz_coarse | L2 | +0.50 | 0.0124103 | 0.0295311 | 0.00155129 | 0.00352488 | 0.0281991 | 8.1784 |
| block_t0p5mm_f100khz_coarse | L3 | -0.50 | 0.01241 | 0.0295307 | 0.00155124 | 0.00352438 | 0.028195 | 8.1772 |
| block_t0p5mm_f100khz_coarse | L4 | -0.50 | 0.0219964 | 0.0579815 | 0.00274955 | 0.000776251 | 0.00621001 | 1.8010 |
| interleaved_t0p5mm_f100khz_coarse | L1 | +0.50 | 0.0112883 | 0.0282698 | 0.00141104 | 0.000837071 | 0.00669657 | 1.9422 |
| interleaved_t0p5mm_f100khz_coarse | L2 | -0.50 | 0.00170178 | -0.000181564 | 0.000212722 | 0.000786692 | 0.00629353 | 1.8253 |
| interleaved_t0p5mm_f100khz_coarse | L3 | +0.50 | 0.0017018 | -0.000182019 | 0.000212725 | 0.000786638 | 0.00629311 | 1.8251 |
| interleaved_t0p5mm_f100khz_coarse | L4 | -0.50 | 0.0112883 | 0.0282694 | 0.00141103 | 0.000837117 | 0.00669693 | 1.9423 |
| block_t0p5mm_f400khz_fine | L1 | +0.50 | 0.0500882 | 0.164128 | 0.00626102 | 0.00159408 | 0.0127526 | 3.6986 |
| block_t0p5mm_f400khz_fine | L2 | +0.50 | 0.0270614 | 0.0851972 | 0.00338267 | 0.00805001 | 0.0644001 | 18.6775 |
| block_t0p5mm_f400khz_fine | L3 | -0.50 | 0.0270615 | 0.0852009 | 0.00338269 | 0.00804939 | 0.0643951 | 18.6761 |
| block_t0p5mm_f400khz_fine | L4 | -0.50 | 0.0500892 | 0.164131 | 0.00626115 | 0.00159406 | 0.0127525 | 3.6985 |
| interleaved_t0p5mm_f400khz_fine | L1 | +0.50 | 0.0253614 | 0.0827733 | 0.00317017 | 0.00175818 | 0.0140654 | 4.0793 |
| interleaved_t0p5mm_f400khz_fine | L2 | -0.50 | 0.00233426 | 0.00384458 | 0.000291783 | 0.00170378 | 0.0136302 | 3.9531 |
| interleaved_t0p5mm_f400khz_fine | L3 | +0.50 | 0.00233458 | 0.00384232 | 0.000291822 | 0.0017039 | 0.0136312 | 3.9534 |
| interleaved_t0p5mm_f400khz_fine | L4 | -0.50 | 0.0253619 | 0.0827746 | 0.00317024 | 0.00175816 | 0.0140652 | 4.0792 |


## FEMM 2-D 与 Dowell 1-D 同口径对照

- Dowell 口径：`planarmag.solvers.dowell.engine.FoilLayer` / `foil_layer_sequence_loss`，同厚度/宽度/频率/层序符号与 ρ；`FoilLayer` 取有效值，故每层 `I_rms = I_peak/√2`（0.5 A 峰值 → 0.353553 A RMS），两边总直流损耗完全一致（可比）

| 频率 (kHz) | 层序 | FEMM F_R,total | Dowell F_R,total | FEMM 相对 Dowell | FEMM P_total (W) | Dowell P_total (W) |
|---:|---|---:|---:|---:|---:|---:|
| 100 | block | 4.9784 | 7.1008 | -29.89% | 0.00858268 | 0.0122418 |
| 100 | interleaved | 1.8812 | 2.3553 | -20.13% | 0.00324315 | 0.0040606 |
| 400 | block | 11.1877 | 14.5015 | -22.85% | 0.0192875 | 0.0250005 |
| 400 | interleaved | 4.0163 | 4.7846 | -16.06% | 0.00692402 | 0.00824859 |

- 100 kHz：FEMM interleaved/block = 0.3779（邻近损耗降低 62.21%），Dowell interleaved/block = 0.3317（降低 66.83%）；FEMM interleaved 更低 = True，Dowell interleaved 更低 = True，趋势一致 = True；绝对值偏差：block -29.89%，interleaved -20.13%
- 400 kHz：FEMM interleaved/block = 0.3590（邻近损耗降低 64.10%），Dowell interleaved/block = 0.3299（降低 67.01%）；FEMM interleaved 更低 = True，Dowell interleaved 更低 = True，趋势一致 = True；绝对值偏差：block -22.85%，interleaved -16.06%
- 总体趋势（非门控）：预注册假设「interleaved 邻近损耗低于 block」；FEMM 全部满足 = True，Dowell 全部满足 = True，两者方向一致（全部已比频率）= True

### 观测与解释（区分实测数值与推断）

- **观测**：FEMM 中 interleaved 在全部已比频率下低于 block = `True`；Dowell 中同样成立 = `True`；FEMM 的 F_R,total 在两个层序、全部频率下都低于 Dowell = `True`；interleaved 相对降低幅度（100 kHz: FEMM 62.21% vs Dowell 66.83%；400 kHz: FEMM 64.10% vs Dowell 67.01%）全部小于 Dowell = `True`
- **推断（未在本探针独立验证）**：In this open, core-less 2-D geometry the return flux can spread around the foil edges, so the tangential field between layers is expected to be weaker than the 1-D closed-window MMF assumed by Dowell. That would lower FEMM F_R below Dowell for both layer orders and relieve the block arrangement (whose 1-D penalty comes from the strongest inner-layer field) slightly more, consistent with the observed smaller FEMM reduction (~62-64% vs ~67%). 2-D finite-width edge crowding adds loss (visible in the V0.1.4 isolated-foil scan) but appears outweighed here. This explanation is an inference, not a measured field distribution; confirming it needs B/H field sampling or a core-included model.
- **边界**：The comparable conclusions from this probe are the direction (interleaved < block) and the rough size of the relative benefit; absolute FEMM-vs-Dowell F_R offsets (-16% to -30% here) reflect the different boundary conditions/geometry assumptions and are not a validation of either model against experiment.

## 两档网格噪声检查（主频率）

| 层序 | 频率 (kHz) | 细网格 (mm) | 粗网格 (mm) | 节点 细/粗 | F_R 细 | F_R 粗 | R_ac,total 相对差 (粗 vs 细) | 逐层最大相对差 | 限值 | 在限内 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| block | 100 | 0.02 | 0.035 | 76344/33252 | 4.9784 | 4.9894 | +0.222% | 0.242% | 3% | True |
| interleaved | 100 | 0.02 | 0.035 | 76344/33252 | 1.8812 | 1.8837 | +0.135% | 0.152% | 3% | True |

两档网格均在限内：`True`（仅为两档噪声检查，不是网格收敛性证明）

## 校验（门控项决定状态）

| 检查 | 门控 | 数值 | 限值 |
|---|---|---:|---:|
| max current residual \|I_FEMM-I_set\|/\|I_set\| (per layer max) | 是 | 0.000e+00 | 1e-05 |
| max net ampere-turn \|ΣI\|/Σ\|I_set\| | 是 | 0.000e+00 | 1e-05 |
| max block-current \|I_block-I_circuit\|/\|I_circuit\| | 是 | 2.722e-10 | 1e-05 |
| max net block current \|ΣI_block\|/Σ\|I_set\| | 是 | 1.341e-10 | 1e-05 |
| max total power identity \|P_block-P_circuits\|/P_circuits | 是 | 2.366e-10 | 1e-05 |
| per-layer loss non-negative (block integral > 0) | 是 | True | True |
| per-layer F_R,k >= 1 - 1e-6 | 是 | True | True |
| two-mesh noise within tolerance | 是 | True | 3% |
| 逐层端口实功率 vs 该层块损耗最大相对差（仅诊断，非门控） | 否 | 2.928e+00 | — |

## 原始文件与清理

- 暂存根目录：`D:\Temp\19863\opencode\femm_ac_multilayer_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_multilayer_tmp\run_42cyjm7o`；共 12 个文件 / 56406826 字节；全部删除：`True`；运行子目录已删除：`True`；临时根目录已删除：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| block_t0p5mm_f100khz_coarse.ans | 4989749 | `4dcb5380011133f9e46e58ff55fa1fa5b29331cf401d55dca61f6e7f2dc8e66e` | True |
| block_t0p5mm_f100khz_coarse.fem | 3061 | `8dcdebfb70a8d7744a6feb9891e3492bf9ad505b33159032fe4905eb6f2f354c` | True |
| block_t0p5mm_f100khz_fine.ans | 11602353 | `82232d0a1981f703419b3cda53c9d5c0f41b04777cf8bcfae0cc0495bf8f4717` | True |
| block_t0p5mm_f100khz_fine.fem | 2997 | `5c3cdbe004e0f0ce0e44e2fdb3d1a57aaf87ba5731fd33777d781e05848dea06` | True |
| block_t0p5mm_f400khz_fine.ans | 11602300 | `a7025832af47c01a7315bd2c003b34d4c064cc2fcffcaaade40cb66149dcfa14` | True |
| block_t0p5mm_f400khz_fine.fem | 2997 | `b0a3fee06f8247bc2f1a836ba55f7ba3c54538877fd996dcb29d1199c261185c` | True |
| interleaved_t0p5mm_f100khz_coarse.ans | 4989628 | `ac6c581f927c2721ec55ffc98928a9d7abece014ec48f16abbb5cce6c47e7910` | True |
| interleaved_t0p5mm_f100khz_coarse.fem | 3061 | `61979deffd0cc5b54d67b7df3ff8446ac57f92baf6c007722b3fd05403d1e343` | True |
| interleaved_t0p5mm_f100khz_fine.ans | 11602262 | `59214ec1cfb7c3c9d839cbbf21362bbf6c914cdb531b8c541236147b9a79a310` | True |
| interleaved_t0p5mm_f100khz_fine.fem | 2997 | `f93848c512c98f5e42b9b0c0169c1733d3aea4c7c932d323b4cdbddda28811bd` | True |
| interleaved_t0p5mm_f400khz_fine.ans | 11602424 | `2c01dc2f79002f344239ff579ff60f4960d110f718588531afa6f1d2c50ffceb` | True |
| interleaved_t0p5mm_f400khz_fine.fem | 2997 | `1acf15a8d4c4202f57a0fb3ecb78d6ee4ddb51ea2a9ab3cd6b8b1d76c4892427` | True |

### 先前失败尝试的原始文件清理记录

- 尝试：second full run (script update with interpretation text); failed after all 6 cases solved during manifest collection with MemoryError in SHA-256 hashing under transient system memory pressure；运行目录 `D:\Temp\19863\opencode\femm_ac_multilayer_tmp\run_vimx43sh`；12 个文件 / 56406826 字节；全部删除：`True`；该次尝试失败后其原始文件先按 SHA-256 记录再删除，逐文件清单见 JSON `raw_cleanup.prior_failed_attempts`

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of a 4-layer foil stack; no 3-D terminations, vias, leads, core window or end effects.
- Layers are separated by 0.20 mm vacuum/air gaps and surrounded by air; the no-core return flux closes through air and the A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated.
- Finite foil width 10.0 mm x thickness 0.50 mm in a 30 mm x 20 mm core-less air box: 2-D finite-width edge crowding and open-window return flux (no closed magnetic window) both differ from the infinite-width 1-D closed-window Dowell assumptions, so absolute F_R values are not expected to match 1-D; the layer-order direction and relative benefit are the primary comparison.
- Each layer is an independent series circuit with a prescribed real peak current (±0.50 A/layer). Terminal complex power per layer and per-layer Joule loss (block integral) are both recorded because mutual-field power transfer can make them differ layer by layer; only their sum is the total loss identity.
- One fixed copper mesh (fine 0.020 mm / coarse 0.035 mm) and air mesh 0.250 mm per case; the coarse pair is a two-mesh noise check only (tolerance 3%), not a mesh-convergence proof.
- Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m; no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.
- Each case is one monochromatic time-harmonic solve at a single frequency; no harmonics, no transient and no experimental validation are included.
- L2_FEMM_2D_AC bounded research probe for FEMM-vs-Dowell trend comparison only: NOT a production AC adapter, NOT surrogate training data, and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed and deleted after the run; only the cleanup manifest is kept, so re-inspection requires a script rerun.
