# FEMM 2-D 交流 4 层箔：铜网格 3 档收敛与空气网格敏感性（V0.1.6）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 8/8 planned case(s); every recorded case passed its gating checks (max current residual 0.00e+00, max block-current residual 1.71e-10, max power identity residual 8.92e-10). Copper-mesh convergence (pre-registered 1.5% total F_R / 2% per-layer) and air-mesh sensitivity (1.5% / 2%) passed: block: copper [0.035, 0.02, 0.012] mm nodes [33252, 76344, 183623] elements [66104, 152289, 366852] F_R [4.9894, 4.9784, 4.9744] finest-two |dF_R|/F_R 0.079% (per-layer max 0.091%) converged=True; air 0.50 vs 0.25 mm at 0.012 mm: dF_R 0.046% within=True; finest F_R vs Dowell -29.95% | interleaved: copper [0.035, 0.02, 0.012] mm nodes [33252, 76344, 183623] elements [66104, 152289, 366852] F_R [1.8837, 1.8812, 1.8803] finest-two |dF_R|/F_R 0.047% (per-layer max 0.049%) converged=True; air 0.50 vs 0.25 mm at 0.012 mm: dF_R 0.027% within=True; finest F_R vs Dowell -20.17%. Topology trend: 100 kHz interleaved/block=0.3780. V0.1.5 overlap reproduced (max abs rel diff 0.0); V0.1.5 artifact unchanged=True. VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer mesh study.
- 生成时间（UTC）：`2026-12-28T13:41:43.638939+00:00`；总耗时 196.0 s（取锁等待 40.25 s，不计入 case 盒；求解阶段 155.4 s，case 盒上限 285.0 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型的实测网格研究，不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）
- 复用：几何/电路/求解/读数代码直接 import 自 `scripts/run_femm_ac_multilayer.py`（V0.1.5），该脚本 SHA-256 `31fdab65adf580d379eb86351b0923b4c4075bef7f4b7a86d89efb9eb45bc964`
- 数据：`multilayer_mesh_v016.json`（同目录），本文件由其自动生成

## 模型与电路（复用 V0.1.5）

- 几何：4 层铜箔，每层宽 10 mm（x）× 厚 0.5 mm（y），层间 0.2 mm 真空间隔，层中心 y（L1→L4）= -1.05, -0.35, 0.35, 1.05 mm；空气盒 30 mm × 20 mm，外边界 A = 0，depth = 1 m
- 铜：ρ = 1.724e-08 Ω·m（20 °C 固定），σ = 58.00464 MS/m，μr = 1；R_dc_layer = 0.003448 Ω，R_dc_total = 0.013792 Ω，P_dc = 0.001724 W
- 电路：4 个独立串联电路（circuittype = 1，turns = 1），每层 ±0.5 A 实数峰值电流：block = [1, 1, -1, -1]，interleaved = [1, -1, 1, -1]；净安匝为 0
- 网格扫描：铜网格 0.035, 0.02, 0.012 mm（粗→细，3 档）；空气网格标准 0.25 mm，粗档 0.5 mm 仅用于最细铜网格 0.012 mm 档的一档检查；频率 100 kHz；precision = 1e-09，min_angle = 30°，acsolver = 0
- 电阻/功率口径：R_dc_layer = rho*depth/(w*t); with all four |I_set,k| equal, total series-equivalent R_dc_total = 4*R_dc_layer, per-layer R_ac,k = P_block,k/(0.5*I_set,k^2), R_ac_total = sum_k R_ac,k, F_R,total = R_ac_total/R_dc_total = P_total_block/P_dc with P_dc = 0.5*sum_k(I_set,k^2)*R_dc_layer = 0.5*R_dc_layer. Per-layer terminal impedance Z_k = V_k/I_k (complex) is reported separately; per-layer terminal real power 0.5*Re(V_k*conj(I_k)) may differ from layer-k Joule loss because mutual fields transfer real power between layers, but the sum over all circuits must equal total block loss.
- 总复 V/I 口径：Per layer k: complex_VI are the FEMM circuit readings V_k (voltage_femm) and I_k (current_femm), peak-phasor convention, Z_k = V_k/I_k. Total complex power S_total = sum_k 0.5*V_k*conj(I_k) = P_total + j*Q_total (total_complex_power_va). The equivalent total complex impedance referenced to one layer current magnitude I_peak = 0.5 A is Z_eq,total = 2*S_total/I_peak^2 = sum_k V_k*conj(I_k)/I_peak^2; its real part equals R_ac_total (within the power-identity residual) and its imaginary part is the total equivalent reactance. sum_complex_voltage_v and sum_complex_current_a are plain phasor sums over the four layers.

## 预注册判据（求解前固定，写入 JSON）

- 铜网格收敛：最细两档总 F_R 相对变化 ≤ **1.5%**，逐层 R_ac,k 最大相对变化 ≤ **2%**；且所有计划档位已记录/求解/通过校验，相邻粗→细档节点数与单元数严格增加（mesh_refinement_effective）
- 空气网格敏感性（最细铜网格 0.012 mm，0.25 vs 0.5 mm）：总 F_R 相对变化 ≤ **1.5%**，逐层最大相对变化 ≤ **2%**，两档均需通过校验
- 规则：copper finest-two signed change = (X(finest) - X(second_finest)) / X(finest); air-mesh signed change = (X(coarse air 0.50 mm) - X(standard air 0.25 mm)) / X(standard air 0.25 mm). R_ac total series-equivalent = sum_k P_block,k/(0.5*I_set,k^2); F_R_total = R_ac_total/(4*R_dc_layer). Per-layer R_ac/R_dc = R_ac,k/R_dc_layer = F_R,k.

## 真实 FEMM 求解结果（逐 case）

| case | 层序 | 铜网格 (mm) | 空气网格 (mm) | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | 最大电流残差 | 净安匝残差 | 块电流残差 | 功率恒等式残差 | 耗时 setup/solve/total (s) | 通过 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| block_t0p5mm_f100khz_cu0p035_a0p25 | block | 0.035 | 0.25 | 33252/66104 | 4.9894 | 0.0688135 | 0.00860169 | 0.00e+00 | 0.00e+00 | 1.71e-10 | 1.25e-10 | 0.12/2.19/4.08 | True |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25 | interleaved | 0.035 | 0.25 | 33252/66104 | 1.8837 | 0.0259801 | 0.00324752 | 0.00e+00 | 0.00e+00 | 1.42e-10 | 1.34e-11 | 0.10/2.28/4.18 | True |
| block_t0p5mm_f100khz_cu0p02_a0p25 | block | 0.02 | 0.25 | 76344/152289 | 4.9784 | 0.0686614 | 0.00858268 | 0.00e+00 | 0.00e+00 | 1.03e-10 | 1.68e-10 | 0.10/8.05/12.68 | True |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25 | interleaved | 0.02 | 0.25 | 76344/152289 | 1.8812 | 0.0259452 | 0.00324315 | 0.00e+00 | 0.00e+00 | 9.29e-11 | 5.77e-11 | 0.13/5.83/11.77 | True |
| block_t0p5mm_f100khz_cu0p012_a0p25 | block | 0.012 | 0.25 | 183623/366852 | 4.9744 | 0.0686075 | 0.00857594 | 0.00e+00 | 0.00e+00 | 3.25e-11 | 2.34e-10 | 0.08/21.82/28.91 | True |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25 | interleaved | 0.012 | 0.25 | 183623/366852 | 1.8803 | 0.0259331 | 0.00324164 | 0.00e+00 | 0.00e+00 | 3.33e-11 | 2.10e-10 | 0.11/23.50/31.00 | True |
| block_t0p5mm_f100khz_cu0p012_a0p5 | block | 0.012 | 0.5 | 177680/355107 | 4.9721 | 0.0685757 | 0.00857196 | 0.00e+00 | 0.00e+00 | 3.06e-11 | 6.08e-11 | 0.10/21.42/29.02 | True |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5 | interleaved | 0.012 | 0.5 | 177680/355107 | 1.8798 | 0.0259261 | 0.00324076 | 0.00e+00 | 0.00e+00 | 1.71e-11 | 8.92e-10 | 0.09/22.61/33.75 | True |

约定：`mo_getcircuitproperties` 返回复相量 `[I, V, flux]`；`Z_k = V_k/I_k`；AC 下 `mo_blockintegral(4)` 为峰值电流对应的时间平均电阻损耗；块电流残差/净安匝残差为 KCL 类检查，功率恒等式残差为 `|ΣP_block − Σ0.5Re(V_k·I_k*)| / |Σ0.5Re(V_k·I_k*)|`。

### 逐层读数与总复 V/I（各已求解 case）

| case | 层 | 设定峰值 I (A) | Re(I_k) (A) | Im(I_k) (A) | Re(V_k) (V) | Im(V_k) (V) | Re(Z_k) (Ω) | Im(Z_k) (Ω) | 块损耗 (W) | R_ac,k (Ω) | F_R,k |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| block_t0p5mm_f100khz_cu0p035_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0109984 | 0.0289915 | 0.0219968 | 0.057983 | 0.000776183 | 0.00620946 | 1.8009 |
| block_t0p5mm_f100khz_cu0p035_a0p25 | L2 | +0.50 | 0.5 | 0 | 0.00620516 | 0.0147656 | 0.0124103 | 0.0295311 | 0.00352488 | 0.0281991 | 8.1784 |
| block_t0p5mm_f100khz_cu0p035_a0p25 | L3 | -0.50 | -0.5 | 0 | -0.00620498 | -0.0147654 | 0.01241 | 0.0295307 | 0.00352438 | 0.028195 | 8.1772 |
| block_t0p5mm_f100khz_cu0p035_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0109982 | -0.0289908 | 0.0219964 | 0.0579815 | 0.000776251 | 0.00621001 | 1.8010 |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.00564415 | 0.0141349 | 0.0112883 | 0.0282698 | 0.000837071 | 0.00669657 | 1.9422 |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25 | L2 | -0.50 | -0.5 | 0 | -0.000850889 | 9.07818e-05 | 0.00170178 | -0.000181564 | 0.000786692 | 0.00629353 | 1.8253 |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25 | L3 | +0.50 | 0.5 | 0 | 0.000850899 | -9.10096e-05 | 0.0017018 | -0.000182019 | 0.000786638 | 0.00629311 | 1.8251 |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.00564413 | -0.0141347 | 0.0112883 | 0.0282694 | 0.000837117 | 0.00669693 | 1.9423 |
| block_t0p5mm_f100khz_cu0p02_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0109723 | 0.0289991 | 0.0219445 | 0.0579983 | 0.000774984 | 0.00619987 | 1.7981 |
| block_t0p5mm_f100khz_cu0p02_a0p25 | L2 | +0.50 | 0.5 | 0 | 0.00619297 | 0.0147732 | 0.0123859 | 0.0295465 | 0.00351637 | 0.0281309 | 8.1586 |
| block_t0p5mm_f100khz_cu0p02_a0p25 | L3 | -0.50 | -0.5 | 0 | -0.00619303 | -0.0147738 | 0.0123861 | 0.0295476 | 0.00351634 | 0.0281307 | 8.1586 |
| block_t0p5mm_f100khz_cu0p02_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0109725 | -0.0289997 | 0.0219449 | 0.0579995 | 0.000774988 | 0.00619991 | 1.7981 |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.00563278 | 0.0141405 | 0.0112656 | 0.0282811 | 0.000835846 | 0.00668677 | 1.9393 |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25 | L2 | -0.50 | -0.5 | 0 | -0.000853454 | 8.51119e-05 | 0.00170691 | -0.000170224 | 0.000785715 | 0.00628572 | 1.8230 |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25 | L3 | +0.50 | 0.5 | 0 | 0.000853477 | -8.53821e-05 | 0.00170695 | -0.000170764 | 0.000785738 | 0.0062859 | 1.8231 |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.00563288 | -0.0141408 | 0.0112658 | 0.0282816 | 0.00083585 | 0.0066868 | 1.9393 |
| block_t0p5mm_f100khz_cu0p012_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0109632 | 0.0289998 | 0.0219264 | 0.0579996 | 0.000774782 | 0.00619825 | 1.7976 |
| block_t0p5mm_f100khz_cu0p012_a0p25 | L2 | +0.50 | 0.5 | 0 | 0.00618857 | 0.0147755 | 0.0123771 | 0.029551 | 0.00351317 | 0.0281054 | 8.1512 |
| block_t0p5mm_f100khz_cu0p012_a0p25 | L3 | -0.50 | -0.5 | 0 | -0.0061887 | -0.0147759 | 0.0123774 | 0.0295519 | 0.00351326 | 0.0281061 | 8.1514 |
| block_t0p5mm_f100khz_cu0p012_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0109633 | -0.0290008 | 0.0219266 | 0.0580016 | 0.000774732 | 0.00619786 | 1.7975 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.005629 | 0.0141413 | 0.011258 | 0.0282826 | 0.000835473 | 0.00668378 | 1.9385 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25 | L2 | -0.50 | -0.5 | 0 | -0.000854273 | 8.31765e-05 | 0.00170855 | -0.000166353 | 0.000785342 | 0.00628274 | 1.8221 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25 | L3 | +0.50 | 0.5 | 0 | 0.000854396 | -8.29598e-05 | 0.00170879 | -0.00016592 | 0.000785351 | 0.00628281 | 1.8222 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.00562889 | -0.0141417 | 0.0112578 | 0.0282835 | 0.000835472 | 0.00668377 | 1.9384 |
| block_t0p5mm_f100khz_cu0p012_a0p5 | L1 | +0.50 | 0.5 | 0 | 0.0109576 | 0.0289903 | 0.0219153 | 0.0579806 | 0.000774904 | 0.00619923 | 1.7979 |
| block_t0p5mm_f100khz_cu0p012_a0p5 | L2 | +0.50 | 0.5 | 0 | 0.0061866 | 0.0147727 | 0.0123732 | 0.0295453 | 0.00351109 | 0.0280887 | 8.1464 |
| block_t0p5mm_f100khz_cu0p012_a0p5 | L3 | -0.50 | -0.5 | 0 | -0.00618639 | -0.0147704 | 0.0123728 | 0.0295408 | 0.00351108 | 0.0280886 | 8.1464 |
| block_t0p5mm_f100khz_cu0p012_a0p5 | L4 | -0.50 | -0.5 | 0 | -0.0109572 | -0.0289882 | 0.0219144 | 0.0579763 | 0.000774885 | 0.00619908 | 1.7979 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5 | L1 | +0.50 | 0.5 | 0 | 0.00562638 | 0.0141368 | 0.0112528 | 0.0282737 | 0.00083534 | 0.00668272 | 1.9381 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5 | L2 | -0.50 | -0.5 | 0 | -0.000855208 | 8.18038e-05 | 0.00171042 | -0.000163608 | 0.000785052 | 0.00628041 | 1.8215 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5 | L3 | +0.50 | 0.5 | 0 | 0.00085538 | -8.07496e-05 | 0.00171076 | -0.000161499 | 0.000785044 | 0.00628035 | 1.8214 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5 | L4 | -0.50 | -0.5 | 0 | -0.00562606 | -0.014136 | 0.0112521 | 0.0282721 | 0.00083532 | 0.00668256 | 1.9381 |

| case | ΣV_k 复和 (V) | S_total = P+jQ (VA) | Z_eq,total = 2S/I_peak² (Ω) | 备注 |
|---|---:|---:|---:|---|
| block_t0p5mm_f100khz_cu0p035_a0p25 | 3.876e-07 +9.253e-07j | 0.00860169 +0.0218783j | 0.0688135 +0.175026j (mag=0.188068) | Re(Z_eq)≈R_ac,total=0.0688135 |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25 | 2.950e-08 -4.137e-08j | 0.00324752 +0.00702194j | 0.0259801 +0.0561755j (mag=0.0618923) | Re(Z_eq)≈R_ac,total=0.0259801 |
| block_t0p5mm_f100khz_cu0p02_a0p25 | -2.396e-07 -1.153e-06j | 0.00858268 +0.0218865j | 0.0686614 +0.175092j (mag=0.188073) | Re(Z_eq)≈R_ac,total=0.0686614 |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25 | -7.000e-08 -5.651e-07j | 0.00324315 +0.00702771j | 0.0259452 +0.0562217j (mag=0.0619196) | Re(Z_eq)≈R_ac,total=0.0259452 |
| block_t0p5mm_f100khz_cu0p012_a0p25 | -2.392e-07 -1.406e-06j | 0.00857594 +0.021888j | 0.0686075 +0.175104j (mag=0.188065) | Re(Z_eq)≈R_ac,total=0.0686075 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25 | 2.332e-07 -2.306e-07j | 0.00324164 +0.00702923j | 0.0259331 +0.0562338j (mag=0.0619255) | Re(Z_eq)≈R_ac,total=0.0259331 |
| block_t0p5mm_f100khz_cu0p012_a0p5 | 6.335e-07 +4.374e-06j | 0.00857196 +0.0218804j | 0.0685757 +0.175043j (mag=0.187996) | Re(Z_eq)≈R_ac,total=0.0685757 |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5 | 4.885e-07 +1.846e-06j | 0.00324076 +0.00702758j | 0.0259261 +0.0562206j (mag=0.0619106) | Re(Z_eq)≈R_ac,total=0.0259261 |


## 铜网格 3 档收敛（总 F_R / R_ac,total 与逐层 R_ac,k）

| 层序 | 频率 (kHz) | 铜网格 (mm) | 节点 | 单元 | F_R,total = R_ac,total/R_dc,total | 是否低于 Dowell (1-D) | 最细两档总 F_R 相对变化 | 最细两档逐层最大相对变化 | 节点/单元逐档严格增长 | 达到阈值 | 收敛 |
|---|---:|---|---:|---:|---:|---|---:|---:|---|---|---|
| block | 100 | 0.035, 0.02, 0.012 | 33252, 76344, 183623 | 66104, 152289, 366852 | 4.9894, 4.9784, 4.9744 | True | -0.079% | +0.091% | True | True | True |
| interleaved | 100 | 0.035, 0.02, 0.012 | 33252, 76344, 183623 | 66104, 152289, 366852 | 1.8837, 1.8812, 1.8803 | True | -0.047% | +0.049% | True | True | True |

- 预注册阈值：总 F_R 1.5%（位于 1–2% 区间），逐层 R_ac,k 2%
- 必需层序（主频率）全部收敛：`True`；全部计划频率收敛：`True`；最大最细两档总 F_R 相对变化：`0.0007858554675903532`
- block@100khz：0.02 → 0.012 mm，F_R 4.978352 → 4.974443（R_ac,total/R_dc,total 同值），signed Δ=-0.0786%，绝对值 0.0786%；逐层 Δ=-0.0261%, -0.0911%, -0.0877%, -0.0331%（最大在第 2 层 L2，0.0911%）；节点 76344→183623，单元 152289→366852
- interleaved@100khz：0.02 → 0.012 mm，F_R 1.881176 → 1.880300（R_ac,total/R_dc,total 同值），signed Δ=-0.0466%，绝对值 0.0466%；逐层 Δ=-0.0447%, -0.0474%, -0.0493%, -0.0452%（最大在第 3 层 L3，0.0493%）；节点 76344→183623，单元 152289→366852

## 空气网格一档敏感性（最细铜网格档，0.25 mm vs 0.50 mm）

| 层序 | 频率 (kHz) | 铜网格 (mm) | 空气标准/粗 (mm) | 节点 标准/粗 | 单元 标准/粗 | F_R 标准空气 | F_R 粗空气 | 总 F_R 相对变化 | 逐层最大相对变化 | 在阈值内 |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---|
| block | 100 | 0.012 | 0.25/0.5 | 183623/177680 | 366852/355107 | 4.974443 | 4.972133 | -0.046% | +0.062% | True |
| interleaved | 100 | 0.012 | 0.25/0.5 | 183623/177680 | 366852/355107 | 1.880300 | 1.879789 | -0.027% | +0.039% | True |

- 空气档比较固定在铜网格 0.012 mm（最细铜档），只做一档粗化检查；必需层序全部在阈值内：`True`；最大总 F_R 相对变化：`0.0004645027692228994`

## 与 Dowell 1-D 同口径对照（每档）及层序趋势

| 层序 | 频率 (kHz) | 铜网格 (mm) | FEMM F_R,total | Dowell F_R,total | FEMM 相对 Dowell | FEMM 低于 Dowell |
|---|---:|---:|---:|---:|---:|---|
| block | 100 | 0.035 | 4.9894 | 7.1008 | -29.735% | True |
| block | 100 | 0.02 | 4.9784 | 7.1008 | -29.891% | True |
| block | 100 | 0.012 | 4.9744 | 7.1008 | -29.946% | True |
| interleaved | 100 | 0.035 | 1.8837 | 2.3553 | -20.024% | True |
| interleaved | 100 | 0.02 | 1.8812 | 2.3553 | -20.131% | True |
| interleaved | 100 | 0.012 | 1.8803 | 2.3553 | -20.169% | True |

- 100 kHz：Dowell interleaved/block = 0.3317（降低 66.83%）
  - 铜网格 0.035 mm：FEMM block 4.9894 vs interleaved 1.8837，比值 0.3775（降低 62.25%），interleaved 更低 = True
  - 铜网格 0.02 mm：FEMM block 4.9784 vs interleaved 1.8812，比值 0.3779（降低 62.21%），interleaved 更低 = True
  - 铜网格 0.012 mm：FEMM block 4.9744 vs interleaved 1.8803，比值 0.3780（降低 62.20%），interleaved 更低 = True
  - 最细共同档 FEMM 降低 62.200789463331695% vs Dowell 降低 66.83%；FEMM 降低幅度小于 Dowell = True

### 观测、推断与边界

- **观测（本探针实测）**：主频率必需层序铜网格收敛 = `True`；空气网格一档检查在阈值内 = `True`；最细两档总 F_R 相对变化 = `{'block@100khz': 0.0007858554675903532, 'interleaved@100khz': 0.00046595233099067123}`；空气网格总 F_R 相对变化 = `{'block@100khz': 0.0004645027692228994, 'interleaved@100khz': 0.0002718245761819562}`；最细档 FEMM F_R 全部低于 Dowell = `True`，全部有效档均低于 Dowell = `True`；全部有效档 interleaved 更低 = `True`
  - block@100khz 最细档：FEMM F_R 4.974443 vs Dowell 7.100830，相对差 -29.946%（-29.95%），FEMM 低于 Dowell = True
  - interleaved@100khz 最细档：FEMM F_R 1.880300 vs Dowell 2.355339，相对差 -20.169%（-20.17%），FEMM 低于 Dowell = True
- **推断（未在本探针独立验证）**：Working hypothesis (not independently verified here): in the open, core-less 2-D geometry the return flux can spread around the foil edges, so the tangential field between layers is weaker than the 1-D closed-window MMF assumed by Dowell; finite-width edge crowding adds loss but appears not to close the gap. The V0.1.6 result tests whether the V0.1.5 'FEMM absolute F_R below Dowell' observation survives copper-mesh refinement and a coarser air mesh: if the finest-two F_R change is within the pre-registered 1.5% and the air-mesh change within 1.5%, the offset cannot be attributed to the tested mesh resolution. Confirming the cause still needs B/H field sampling or a core-included model; this probe does not measure the field distribution.
- **边界**：Absolute FEMM-vs-Dowell F_R offsets reflect different boundary conditions/geometry assumptions (2-D open core-less box with A = 0 outer boundary vs infinite-width 1-D closed-window Dowell) and are not a validation of either model against experiment. Convergence is demonstrated only for this 4-layer, 10 x 0.5 mm foil stack at the frequencies and mesh ranges recorded here, with an analytic R_dc reference and a single air-mesh coarsening check; it is not a universal FEMM accuracy guarantee.

## 与 V0.1.5 的重叠档复现（只读核对）

- V0.1.5 artifact 只读核对：运行前后 SHA-256 一致 = `True`；重叠 case 数 = 4；最大绝对相对差 = `0.0`；节点/单元完全一致 = `True`；在 0.1% 容差内 = `True`

| V0.1.6 case | V0.1.5 case | 铜/空气 (mm) | V0.1.6 F_R | V0.1.5 F_R | F_R 相对差 | 节点一致 | 单元一致 |
|---|---|---|---:|---:|---:|---|---|
| block_t0p5mm_f100khz_cu0p035_a0p25 | block_t0p5mm_f100khz_coarse | 0.035/0.25 | 4.989381 | 4.989381 | +0.000% | True | True |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25 | interleaved_t0p5mm_f100khz_coarse | 0.035/0.25 | 1.883711 | 1.883711 | +0.000% | True | True |
| block_t0p5mm_f100khz_cu0p02_a0p25 | block_t0p5mm_f100khz_fine | 0.02/0.25 | 4.978352 | 4.978352 | +0.000% | True | True |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25 | interleaved_t0p5mm_f100khz_fine | 0.02/0.25 | 1.881176 | 1.881176 | +0.000% | True | True |

## 校验汇总（门控项决定状态）

| 检查 | 门控 | 数值 | 限值 |
|---|---|---:|---:|
| max current residual \|I_FEMM−I_set\|/\|I_set\| | 是 | 0.000e+00 | 1e-05 |
| max net ampere-turn \|ΣI\|/Σ\|I_set\| | 是 | 0.000e+00 | 1e-05 |
| max block-current \|I_block−I_circuit\|/\|I_circuit\| | 是 | 1.710e-10 | 1e-05 |
| max net block current \|ΣI_block\|/Σ\|I_set\| | 是 | 9.433e-11 | 1e-05 |
| max total power identity \|P_block−P_circuits\|/P_circuits | 是 | 8.917e-10 | 1e-05 |
| all solved cases passed per-case gating checks | 是 | True | True |
| all per-layer block loss > 0 | 是 | True | True |
| all per-layer F_R,k ≥ 1 − 1e-6 | 是 | True | True |
| required copper mesh converged (pre-registered) | 是 | True | True |
| required air mesh within threshold (pre-registered) | 是 | True | True |
| V0.1.5 overlap reproduced (read-only) | 是 | True | True |
| V0.1.5 artifact unchanged (SHA-256 before==after) | 是 | True | True |
| raw files hashed and deleted (manifest complete) | 是 | True | True |
| max abs rel diff Re(Z_eq,total) vs R_ac,total（诊断，非门控） | 否 | 8.917e-10 | — |
| max per-layer terminal real power vs own block loss（诊断，非门控） | 否 | 2.542e+00 | — |

## 原始文件与清理

- 暂存根目录：`D:\Temp\19863\opencode\femm_ac_multilayer_mesh_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_multilayer_mesh_tmp\run_nxcr1ve8`；共 16 个文件 / 145614279 字节；全部删除：`True`；运行子目录已删除：`True`；临时根目录已删除：`True`；目录已不存在：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| block_t0p5mm_f100khz_cu0p012_a0p25.ans | 28566008 | `42c93cd0aa46ae409f96422216919dac985a937c0bf7063da272ba3538886852` | True |
| block_t0p5mm_f100khz_cu0p012_a0p25.fem | 3001 | `ab90cd59bb2b04960f8b859fd5cd28bea54f0956108ca68b8973de1e3ce6dfef` | True |
| block_t0p5mm_f100khz_cu0p012_a0p5.ans | 27636851 | `82f76b056bb0ab7b6b37aeacc683f6f161c84df4cb1bfca559958844920e0e74` | True |
| block_t0p5mm_f100khz_cu0p012_a0p5.fem | 3000 | `6e1d78d983a5dfd1960f95d5e718f6994553051a72789a875fdde796c97828cb` | True |
| block_t0p5mm_f100khz_cu0p02_a0p25.ans | 11602353 | `82232d0a1981f703419b3cda53c9d5c0f41b04777cf8bcfae0cc0495bf8f4717` | True |
| block_t0p5mm_f100khz_cu0p02_a0p25.fem | 2997 | `5c3cdbe004e0f0ce0e44e2fdb3d1a57aaf87ba5731fd33777d781e05848dea06` | True |
| block_t0p5mm_f100khz_cu0p035_a0p25.ans | 4989749 | `4dcb5380011133f9e46e58ff55fa1fa5b29331cf401d55dca61f6e7f2dc8e66e` | True |
| block_t0p5mm_f100khz_cu0p035_a0p25.fem | 3061 | `8dcdebfb70a8d7744a6feb9891e3492bf9ad505b33159032fe4905eb6f2f354c` | True |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25.ans | 28566514 | `e1cf1e196b77976c0838daf91601362268d133f1d029a51a20721b8ae309923a` | True |
| interleaved_t0p5mm_f100khz_cu0p012_a0p25.fem | 3001 | `4a3ea4e8ef3e72d178b35688c25dbef650f10e725db6e781af8c7c8b83890563` | True |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5.ans | 27636796 | `bb0b800846cebe6a9817c32ef15866b8a7b0eb3bcd6480e8134da4b696e4c1fa` | True |
| interleaved_t0p5mm_f100khz_cu0p012_a0p5.fem | 3000 | `3f7a4d9409deadf23c793bb80b606ece3d2fed1f13ead9be537113c017c1f135` | True |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25.ans | 11602262 | `59214ec1cfb7c3c9d839cbbf21362bbf6c914cdb531b8c541236147b9a79a310` | True |
| interleaved_t0p5mm_f100khz_cu0p02_a0p25.fem | 2997 | `f93848c512c98f5e42b9b0c0169c1733d3aea4c7c932d323b4cdbddda28811bd` | True |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25.ans | 4989628 | `ac6c581f927c2721ec55ffc98928a9d7abece014ec48f16abbb5cce6c47e7910` | True |
| interleaved_t0p5mm_f100khz_cu0p035_a0p25.fem | 3061 | `61979deffd0cc5b54d67b7df3ff8446ac57f92baf6c007722b3fd05403d1e343` | True |

### 先前失败尝试的原始文件清理记录

- 尝试：attempt_2_after_script_finalization；原因：real FEMM run completed 7/8 cases; first case block_t0p5mm_f100khz_cu0p035_a0p25 failed during readout with com_error(-2147352567, 61704) after solve; recorded as failed case, status FAILED；运行目录 `D:\Temp\19863\opencode\femm_ac_multilayer_mesh_tmp\run_atz9wn_2`；16 个文件 / 142325989 字节；全部删除：`True`；该次尝试失败后其原始文件先按 SHA-256 记录再删除，逐文件清单见 JSON `raw_cleanup.prior_failed_attempts`

## 计时

- 取锁等待（不计入 case 盒）：40.25 s；求解阶段（计入 case 盒）：155.40 s；case 盒上限：285.0 s；总耗时：195.97 s
- 已求解 case 的 solve 累计 107.69442589953542 s，case 读数总耗时累计 155.3883972002659 s，单 case 最大 total 33.74548980011605 s

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of a 4-layer foil stack; no 3-D terminations, vias, leads, core window or end effects.
- Layers are separated by 0.20 mm vacuum/air gaps and surrounded by air; the no-core return flux closes through air and the A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated.
- Finite foil width 10.0 mm x thickness 0.50 mm in a 30 mm x 20 mm core-less air box: 2-D finite-width edge crowding and open-window return flux both differ from infinite-width 1-D Dowell, so absolute F_R values are not expected to match 1-D; layer-order direction and relative benefit are the primary comparison.
- Each layer is an independent series circuit with a prescribed real peak current (+-0.50 A/layer); per-layer terminal real power and per-layer Joule loss can differ because mutual fields transfer real power between layers, while only their sum satisfies the total power identity.
- Copper mesh levels 0.035 / 0.02 / 0.012 mm (coarse -> fine) are the maximum copper block element sizes handed to FEMM automesh; FEMM adapts locally so node/element growth is not a uniform h-refinement ratio. Convergence is judged only on the finest two copper levels against pre-registered thresholds 1.5% (total F_R) and 2.0% (max per-layer R_ac,k), with no Richardson extrapolation or GCI.
- Air-mesh sensitivity is a single coarsening step (0.25 mm standard vs 0.50 mm coarse) at the finest copper level 0.012 mm only; it is not a full air-mesh convergence study and says nothing about the outer-boundary truncation (30 mm x 20 mm A = 0 box) or air-mesh refinement beyond 0.25 mm.
- Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m and R_dc = rho*depth/(w*t) is the analytic 0 Hz value; no separate FEMM 0 Hz anchor is solved per level and no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.
- Only single-frequency time-harmonic solves at 100 kHz are included; no harmonics, no transient and no experimental validation are included. If the optional 400 kHz block is enabled, those cases are extra observations, not required for the primary-frequency verification.
- L2_FEMM_2D_AC bounded research probe for mesh convergence and Dowell trend comparison only: NOT a production AC adapter, NOT surrogate training data, NOT 3-D, and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed (SHA-256) and deleted after the run; only the cleanup manifest is kept, so re-inspection requires a script rerun.
