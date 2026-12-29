# FEMM 2-D 交流 4 层箔：层间绝缘间隙 d_gap 对邻近损耗的影响（V0.1.7）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 8/8 planned case(s) (8 planned = 3 required gaps x 2 topologies + 1 optional gap x 2 topologies); every recorded case passed its gating checks (max current residual 0.00e+00, max block-current residual 1.03e-10, max power identity residual 2.12e-09). Gap trend: block: F_R 5.263904 (0.1 mm) -> 3.874855 (0.8 mm), -26.388% [decreases_with_larger_gap]; interleaved: F_R 1.941689 (0.1 mm) -> 1.667319 (0.8 mm), -14.130% [decreases_with_larger_gap]. interleaved/block reduction by gap: 0.1 mm 63.11%, 0.2 mm 62.21%, 0.5 mm 59.57%, 0.8 mm 56.97%. Dowell 1-D gap-independent=True (block F_R 7.1008, interleaved 2.3553); 0.2 mm overlap reproduced vs V0.1.5 (max abs rel diff 0.0) and V0.1.6 (0.0), both artifacts unchanged=True. VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer gap-sweep probe.
- 生成时间（UTC）：`2026-12-29T02:30:35.058923+00:00`；总耗时 97.3 s（取锁等待 0.21 s，不计入 case 盒；求解阶段 96.8 s，case 盒上限 200.0 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型的间隙扫描实测，不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）
- 复用：几何/电路/求解/读数代码直接 import 自 `scripts/run_femm_ac_multilayer.py`（V0.1.5），该脚本 SHA-256 `31fdab65adf580d379eb86351b0923b4c4075bef7f4b7a86d89efb9eb45bc964`
- 数据：`multilayer_gap_sweep_v017.json`（同目录），本文件由其自动生成

## 模型、档位与不变量

- 不变量：4 层铜箔，每层宽 10 mm（x）× 厚 0.5 mm（y），空气盒 30 mm × 20 mm，外边界 A = 0，depth = 1 m；ρ = 1.724e-08 Ω·m（20 °C 固定），σ = 58.00464 MS/m，μr = 1；频率 100 kHz；铜网格 0.02 mm（块最大单元尺寸），空气网格 0.25 mm；precision = 1e-09，min_angle = 30°，acsolver = 0
- 扫描变量：仅层间绝缘间隙 d_gap；必需档 [0.1, 0.2, 0.5] mm，可选档 [0.8] mm；间隙内为真空/空气（μr = 1，电导率 0），堆叠中心固定在 y = 0，故加大 d_gap 同时改变最外层铜箔到固定外盒的净距
- 电路：每层为独立串联电路（circuittype = 1，turns = 1），施加 prescribed 实数峰值电流（L1→L4，自下而上）：block = [1, 1, -1, -1] × 0.5 A，interleaved = [1, -1, 1, -1] × 0.5 A；净安匝为 0
- 直流基准：R_dc_layer = ρ·depth/(w·t) = 0.003448 Ω，R_dc_total = 4·R_dc_layer = 0.013792 Ω，P_dc = 0.5·Σ I_set,k²·R_dc_layer = 0.001724 W
- 电阻/功率口径：R_dc_layer = rho*depth/(w*t); with all four |I_set,k| equal, total series-equivalent R_dc_total = 4*R_dc_layer, per-layer R_ac,k = P_block,k/(0.5*I_set,k^2), R_ac_total = sum_k R_ac,k, F_R,total = R_ac_total/R_dc_total = P_total_block/P_dc with P_dc = 0.5*sum_k(I_set,k^2)*R_dc_layer = 0.5*R_dc_layer. Per-layer terminal impedance Z_k = V_k/I_k (complex) is reported separately; per-layer terminal real power 0.5*Re(V_k*conj(I_k)) may differ from layer-k Joule loss because mutual fields transfer real power between layers, but the sum over all circuits must equal total block loss.
- 总复 V/I 口径：Per layer k: complex_VI are the FEMM circuit readings V_k (voltage_femm) and I_k (current_femm), peak-phasor convention, Z_k = V_k/I_k. Total complex power S_total = sum_k 0.5*V_k*conj(I_k) = P_total + j*Q_total (total_complex_power_va). The equivalent total complex impedance referenced to one layer current magnitude I_peak = 0.5 A is Z_eq,total = 2*S_total/I_peak^2 = sum_k V_k*conj(I_k)/I_peak^2; its real part equals R_ac_total (within the power-identity residual) and its imaginary part is the total equivalent reactance. sum_complex_voltage_v and sum_complex_current_a_check are plain phasor sums over the four layers.
- 计划顺序：0.2 mm anchor gap (block, interleaved) first, then the remaining required gaps in ascending order (0.1, 0.5 mm; block, interleaved per gap), then the optional 0.8 mm pair (block, interleaved) subject to the case-phase time box. Gap order in the plan is chosen so the V0.1.5/V0.1.6 overlap reproduction and all required gaps run before the optional gap.

### 各档几何（固定 30 × 20 mm 空气盒，堆叠居中）

| d_gap (mm) | 必需 | 堆叠高 (mm) | 层距 (mm) | 层中心 y：L1→L4 (mm) | 上下净距 (mm) |
|---:|---|---:|---:|---|---:|
| 0.1 | True | 2.3 | 0.6 | -0.9, -0.3, 0.3, 0.9 | 8.85 |
| 0.2 | True | 2.6 | 0.7 | -1.05, -0.35, 0.35, 1.05 | 8.7 |
| 0.5 | True | 3.5 | 1 | -1.5, -0.5, 0.5, 1.5 | 8.25 |
| 0.8 | False | 4.4 | 1.3 | -1.95, -0.65, 0.65, 1.95 | 7.8 |

## 真实 FEMM 求解结果（逐 case）

| case | 层序 | d_gap (mm) | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | P_dc (W) | 最大电流残差 | 净安匝残差 | 块电流残差 | 功率恒等式残差 | 耗时 setup/solve/total (s) | 通过 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| block_g0p2mm_t0p5mm_f100khz_cu0p02 | block | 0.2 | 76344/152289 | 4.9784 | 0.0686614 | 0.00858268 | 0.001724 | 0.00e+00 | 0.00e+00 | 1.03e-10 | 1.68e-10 | 0.11/6.87/11.41 | True |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | interleaved | 0.2 | 76344/152289 | 1.8812 | 0.0259452 | 0.00324315 | 0.001724 | 0.00e+00 | 0.00e+00 | 9.29e-11 | 5.77e-11 | 0.12/6.12/10.13 | True |
| block_g0p1mm_t0p5mm_f100khz_cu0p02 | block | 0.1 | 74079/147760 | 5.2639 | 0.0725998 | 0.00907497 | 0.001724 | 0.00e+00 | 0.00e+00 | 5.16e-11 | 5.61e-11 | 0.09/8.66/12.25 | True |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02 | interleaved | 0.1 | 74079/147760 | 1.9417 | 0.0267798 | 0.00334747 | 0.001724 | 0.00e+00 | 0.00e+00 | 8.24e-11 | 6.33e-10 | 0.11/5.47/16.17 | True |
| block_g0p5mm_t0p5mm_f100khz_cu0p02 | block | 0.5 | 77915/155435 | 4.3301 | 0.0597208 | 0.0074651 | 0.001724 | 0.00e+00 | 0.00e+00 | 6.38e-11 | 1.78e-09 | 0.11/6.20/9.98 | True |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02 | interleaved | 0.5 | 77915/155435 | 1.7507 | 0.0241462 | 0.00301828 | 0.001724 | 0.00e+00 | 0.00e+00 | 6.71e-11 | 8.96e-11 | 0.09/9.45/12.97 | True |
| block_g0p8mm_t0p5mm_f100khz_cu0p02 | block | 0.8 | 78297/156194 | 3.8749 | 0.053442 | 0.00668025 | 0.001724 | 0.00e+00 | 0.00e+00 | 7.52e-11 | 2.12e-09 | 0.09/8.45/13.70 | True |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02 | interleaved | 0.8 | 78297/156194 | 1.6673 | 0.0229957 | 0.00287446 | 0.001724 | 0.00e+00 | 0.00e+00 | 3.99e-11 | 1.36e-09 | 0.10/6.87/10.21 | True |

约定：`mo_getcircuitproperties` 返回复相量 `[I, V, flux]`；`Z_k = V_k/I_k`；AC 下 `mo_blockintegral(4)` 为峰值电流对应的时间平均电阻损耗；`F_R,total = R_ac,total/R_dc,total = P_total/P_dc`；块电流残差/净安匝残差为 KCL 类检查，功率恒等式残差为 `|ΣP_block − Σ0.5Re(V_k·I_k*)| / |Σ0.5Re(V_k·I_k*)|`。

### 逐层读数与总复 V/I（各已求解 case）

| case | 层 | 设定峰值 I (A) | Re(I_k) (A) | Im(I_k) (A) | Re(V_k) (V) | Im(V_k) (V) | Re(Z_k) (Ω) | Im(Z_k) (Ω) | 块损耗 (W) | R_ac,k (Ω) | F_R,k |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| block_g0p2mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.0109723 | 0.0289991 | 0.0219445 | 0.0579983 | 0.000774984 | 0.00619987 | 1.7981 |
| block_g0p2mm_t0p5mm_f100khz_cu0p02 | L2 | +0.50 | 0.5 | 0 | 0.00619297 | 0.0147732 | 0.0123859 | 0.0295465 | 0.00351637 | 0.0281309 | 8.1586 |
| block_g0p2mm_t0p5mm_f100khz_cu0p02 | L3 | -0.50 | -0.5 | 0 | -0.00619303 | -0.0147738 | 0.0123861 | 0.0295476 | 0.00351634 | 0.0281307 | 8.1586 |
| block_g0p2mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.0109725 | -0.0289997 | 0.0219449 | 0.0579995 | 0.000774988 | 0.00619991 | 1.7981 |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.00563278 | 0.0141405 | 0.0112656 | 0.0282811 | 0.000835846 | 0.00668677 | 1.9393 |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | L2 | -0.50 | -0.5 | 0 | -0.000853454 | 8.51119e-05 | 0.00170691 | -0.000170224 | 0.000785715 | 0.00628572 | 1.8230 |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | L3 | +0.50 | 0.5 | 0 | 0.000853477 | -8.53821e-05 | 0.00170695 | -0.000170764 | 0.000785738 | 0.0062859 | 1.8231 |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.00563288 | -0.0141408 | 0.0112658 | 0.0282816 | 0.00083585 | 0.0066868 | 1.9393 |
| block_g0p1mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.0116936 | 0.023813 | 0.0233871 | 0.047626 | 0.000795592 | 0.00636474 | 1.8459 |
| block_g0p1mm_t0p5mm_f100khz_cu0p02 | L2 | +0.50 | 0.5 | 0 | 0.00645663 | 0.011861 | 0.0129133 | 0.023722 | 0.00374183 | 0.0299346 | 8.6817 |
| block_g0p1mm_t0p5mm_f100khz_cu0p02 | L3 | -0.50 | -0.5 | 0 | -0.00645628 | -0.0118597 | 0.0129126 | 0.0237195 | 0.00374187 | 0.029935 | 8.6818 |
| block_g0p1mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.0116934 | -0.0238116 | 0.0233868 | 0.0476232 | 0.000795681 | 0.00636545 | 1.8461 |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.00596595 | 0.0114764 | 0.0119319 | 0.0229527 | 0.000857293 | 0.00685834 | 1.9891 |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02 | L2 | -0.50 | -0.5 | 0 | -0.000728956 | 0.000475728 | 0.00145791 | -0.000951456 | 0.000816434 | 0.00653148 | 1.8943 |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02 | L3 | +0.50 | 0.5 | 0 | 0.00072895 | -0.000475678 | 0.0014579 | -0.000951356 | 0.000816425 | 0.0065314 | 1.8943 |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.00596603 | -0.0114761 | 0.0119321 | 0.0229521 | 0.000857321 | 0.00685857 | 1.9891 |
| block_g0p5mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.00933167 | 0.0424559 | 0.0186633 | 0.0849118 | 0.000750258 | 0.00600206 | 1.7407 |
| block_g0p5mm_t0p5mm_f100khz_cu0p02 | L2 | +0.50 | 0.5 | 0 | 0.00559852 | 0.0226649 | 0.011197 | 0.0453298 | 0.00298232 | 0.0238586 | 6.9195 |
| block_g0p5mm_t0p5mm_f100khz_cu0p02 | L3 | -0.50 | -0.5 | 0 | -0.00559858 | -0.0226648 | 0.0111972 | 0.0453295 | 0.00298226 | 0.0238581 | 6.9194 |
| block_g0p5mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.00933162 | -0.0424555 | 0.0186632 | 0.0849109 | 0.000750253 | 0.00600202 | 1.7407 |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.00488484 | 0.0211421 | 0.00976969 | 0.0422842 | 0.000791484 | 0.00633188 | 1.8364 |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02 | L2 | -0.50 | -0.5 | 0 | -0.00115176 | -0.00135093 | 0.00230352 | 0.00270186 | 0.000717663 | 0.0057413 | 1.6651 |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02 | L3 | +0.50 | 0.5 | 0 | 0.0011517 | 0.00135122 | 0.00230341 | 0.00270243 | 0.000717664 | 0.00574131 | 1.6651 |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.00488482 | -0.0211418 | 0.00976964 | 0.0422835 | 0.00079147 | 0.00633176 | 1.8364 |
| block_g0p8mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.00817589 | 0.0533203 | 0.0163518 | 0.106641 | 0.000751473 | 0.00601178 | 1.7436 |
| block_g0p8mm_t0p5mm_f100khz_cu0p02 | L2 | +0.50 | 0.5 | 0 | 0.0051847 | 0.0294957 | 0.0103694 | 0.0589913 | 0.00258865 | 0.0207092 | 6.0062 |
| block_g0p8mm_t0p5mm_f100khz_cu0p02 | L3 | -0.50 | -0.5 | 0 | -0.00518461 | -0.0294971 | 0.0103692 | 0.0589941 | 0.00258869 | 0.0207096 | 6.0063 |
| block_g0p8mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.00817581 | -0.053322 | 0.0163516 | 0.106644 | 0.000751428 | 0.00601142 | 1.7435 |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02 | L1 | +0.50 | 0.5 | 0 | 0.00437008 | 0.0269211 | 0.00874017 | 0.0538422 | 0.000763877 | 0.00611101 | 1.7723 |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02 | L2 | -0.50 | -0.5 | 0 | -0.00137883 | -0.00309712 | 0.00275765 | 0.00619423 | 0.000673355 | 0.00538684 | 1.5623 |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02 | L3 | +0.50 | 0.5 | 0 | 0.00137889 | 0.00309643 | 0.00275778 | 0.00619286 | 0.000673354 | 0.00538684 | 1.5623 |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02 | L4 | -0.50 | -0.5 | 0 | -0.00437003 | -0.026922 | 0.00874006 | 0.053844 | 0.000763872 | 0.00611098 | 1.7723 |

| case | ΣV_k 复和 (V) | S_total = P+jQ (VA) | Z_eq,total = 2S/I_peak² (Ω) | 备注 |
|---|---:|---:|---:|---|
| block_g0p2mm_t0p5mm_f100khz_cu0p02 | -2.396e-07 -1.153e-06j | 0.00858268 +0.0218865j | 0.0686614 +0.175092j (mag=0.188073) | Re(Z_eq)≈R_ac,total=0.0686614 |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | -7.000e-08 -5.651e-07j | 0.00324315 +0.00702771j | 0.0259452 +0.0562217j (mag=0.0619196) | Re(Z_eq)≈R_ac,total=0.0259452 |
| block_g0p1mm_t0p5mm_f100khz_cu0p02 | 5.146e-07 +2.678e-06j | 0.00907497 +0.0178363j | 0.0725998 +0.142691j (mag=0.160098) | Re(Z_eq)≈R_ac,total=0.0725998 |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02 | -8.368e-08 +3.539e-07j | 0.00334747 +0.00550025j | 0.0267798 +0.044002j (mag=0.0515105) | Re(Z_eq)≈R_ac,total=0.0267798 |
| block_g0p5mm_t0p5mm_f100khz_cu0p02 | -4.910e-09 +5.654e-07j | 0.0074651 +0.0325603j | 0.0597208 +0.260482j (mag=0.26724) | Re(Z_eq)≈R_ac,total=0.0597208 |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02 | -3.116e-08 +6.188e-07j | 0.00301828 +0.0112465j | 0.0241462 +0.089972j (mag=0.0931558) | Re(Z_eq)≈R_ac,total=0.0241462 |
| block_g0p8mm_t0p5mm_f100khz_cu0p02 | 1.681e-07 -3.139e-06j | 0.00668025 +0.0414088j | 0.053442 +0.33127j (mag=0.335553) | Re(Z_eq)≈R_ac,total=0.053442 |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02 | 1.205e-07 -1.602e-06j | 0.00287446 +0.0150092j | 0.0229957 +0.120073j (mag=0.122255) | Re(Z_eq)≈R_ac,total=0.0229957 |


## 间隙趋势：F_R 随 d_gap 变化（固定 0.020 mm 铜网格 / 0.25 mm 空气网格，100 kHz）

### block

| d_gap (mm) | case | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | 相对 0.2 mm 的 F_R 变化 | 逐层 F_R (L1..L4) |
|---:|---|---:|---:|---:|---:|---:|---|
| 0.1 | block_g0p1mm_t0p5mm_f100khz_cu0p02 | 74079/147760 | 5.263904 | 0.0725998 | 0.00907497 | 5.736% | 1.8459, 8.6817, 8.6818, 1.8461 |
| 0.2 | block_g0p2mm_t0p5mm_f100khz_cu0p02 | 76344/152289 | 4.978352 | 0.0686614 | 0.00858268 | 0.000% | 1.7981, 8.1586, 8.1586, 1.7981 |
| 0.5 | block_g0p5mm_t0p5mm_f100khz_cu0p02 | 77915/155435 | 4.330103 | 0.0597208 | 0.0074651 | -13.021% | 1.7407, 6.9195, 6.9194, 1.7407 |
| 0.8 | block_g0p8mm_t0p5mm_f100khz_cu0p02 | 78297/156194 | 3.874855 | 0.053442 | 0.00668025 | -22.166% | 1.7436, 6.0062, 6.0063, 1.7435 |

- block：d_gap 0.1 → 0.8 mm，F_R,total 5.263904 → 3.874855，有符号相对变化 **-26.388%**（绝对值 26.388%），方向 **decreases_with_larger_gap**；单调不增 = `True`，单调不减 = `False`
- block 相邻档变化：0.1→0.2 mm -5.425%；0.2→0.5 mm -13.021%；0.5→0.8 mm -10.514%
- block 逐层 F_R 变化（0.1→0.8 mm）：L1 -5.546%，L2 -30.818%，L3 -30.818%，L4 -5.562%；最大绝对变化在第 2 层（L2，30.818%）

### interleaved

| d_gap (mm) | case | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | 相对 0.2 mm 的 F_R 变化 | 逐层 F_R (L1..L4) |
|---:|---|---:|---:|---:|---:|---:|---|
| 0.1 | interleaved_g0p1mm_t0p5mm_f100khz_cu0p02 | 74079/147760 | 1.941689 | 0.0267798 | 0.00334747 | 3.217% | 1.9891, 1.8943, 1.8943, 1.9891 |
| 0.2 | interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | 76344/152289 | 1.881176 | 0.0259452 | 0.00324315 | 0.000% | 1.9393, 1.8230, 1.8231, 1.9393 |
| 0.5 | interleaved_g0p5mm_t0p5mm_f100khz_cu0p02 | 77915/155435 | 1.750743 | 0.0241462 | 0.00301828 | -6.934% | 1.8364, 1.6651, 1.6651, 1.8364 |
| 0.8 | interleaved_g0p8mm_t0p5mm_f100khz_cu0p02 | 78297/156194 | 1.667319 | 0.0229957 | 0.00287446 | -11.368% | 1.7723, 1.5623, 1.5623, 1.7723 |

- interleaved：d_gap 0.1 → 0.8 mm，F_R,total 1.941689 → 1.667319，有符号相对变化 **-14.130%**（绝对值 14.130%），方向 **decreases_with_larger_gap**；单调不增 = `True`，单调不减 = `False`
- interleaved 相邻档变化：0.1→0.2 mm -3.117%；0.2→0.5 mm -6.934%；0.5→0.8 mm -4.765%
- interleaved 逐层 F_R 变化（0.1→0.8 mm）：L1 -10.897%，L2 -17.525%，L3 -17.524%，L4 -10.900%；最大绝对变化在第 2 层（L2，17.525%）

### block vs interleaved（逐档）

| d_gap (mm) | F_R block | F_R interleaved | 比值 interleaved/block | 邻近损耗降低 (%) | interleaved 更低 | Dowell 降低 (%) |
|---:|---:|---:|---:|---:|---|---:|
| 0.1 | 5.263904 | 1.941689 | 0.3689 | 63.11 | True | 66.83 |
| 0.2 | 4.978352 | 1.881176 | 0.3779 | 62.21 | True | 66.83 |
| 0.5 | 4.330103 | 1.750743 | 0.4043 | 59.57 | True | 66.83 |
| 0.8 | 3.874855 | 1.667319 | 0.4303 | 56.97 | True | 66.83 |

- 全部已比档位 interleaved 更低 = `True`；降低幅度 63.11% (0.1 mm) → 56.97% (0.8 mm)，变化 -6.14 个百分点，方向 `reduction_decreases_with_larger_gap`；全部档位 FEMM 降幅小于 Dowell（66.83%）= `True`

## 与 Dowell / 1-D 闭合窗口对照（gap 独立性）

- 1-D 参考：planarmag.solvers.dowell.engine.FoilLayer / foil_layer_sequence_loss (1-D layer-resolved Dowell foil diffusion)
- 字段：`FoilLayer` = ['layer_id', 'thickness_m', 'width_m', 'current_rms_a']；存在 gap/pitch 参数 = `False`
- 几何/假设：Dowell 1-D closed-window reference (planarmag.solvers.dowell.engine): FoilLayer carries only (layer_id, thickness_m, width_m, current_rms_a); foil_layer_sequence_loss starts with H = 0 below the first layer and updates H += I_layer/width across each layer in list order, so adjacent foils are separated by zero-thickness insulation with continuous tangential H and no gap/fringing field; it requires sum(I_layer/width) = 0 (closed magnetic window) and raises ValueError otherwise. foil_layer_loss solves H'' = gamma^2 H across each foil thickness with prescribed bottom/top tangential H (infinite width, sinusoidal steady state, uniform material, field tangential to the foil). The engine docstring/model notes exclude ends, vias/terminations, gaps/fringing fields, 3-D current crowding and core loss. Therefore 1-D Dowell F_R has no d_gap dependence (0% change across gaps); any FEMM gap trend is a 2-D finite-gap / open-box effect outside this 1-D model.
- **结论：1-D Dowell 是否含 gap 依赖 = `gap_independent=True`**；配置档位间最大绝对差（block / interleaved）= `0.0` / `0.0`；Dowell F_R,total：block `7.100830`，interleaved `2.355339`

| 层序 | d_gap (mm) | FEMM F_R,total | Dowell F_R,total | FEMM 相对 Dowell | FEMM 低于 Dowell |
|---|---:|---:|---:|---:|---|
| block | 0.1 | 5.263904 | 7.100830 | -25.869% | True |
| block | 0.2 | 4.978352 | 7.100830 | -29.891% | True |
| block | 0.5 | 4.330103 | 7.100830 | -39.020% | True |
| block | 0.8 | 3.874855 | 7.100830 | -45.431% | True |
| interleaved | 0.1 | 1.941689 | 2.355339 | -17.562% | True |
| interleaved | 0.2 | 1.881176 | 2.355339 | -20.131% | True |
| interleaved | 0.5 | 1.750743 | 2.355339 | -25.669% | True |
| interleaved | 0.8 | 1.667319 | 2.355339 | -29.211% | True |

## 观测、推断与边界

- **观测（本探针实测）**：必需档完整 = `True`；可选档已求解 = `['block_g0p8mm_t0p5mm_f100khz_cu0p02', 'interleaved_g0p8mm_t0p5mm_f100khz_cu0p02']`；两层序间隙方向一致 = `True`；Dowell 1-D gap 独立 = `True`；FEMM interleaved 全档更低 = `True`；FEMM F_R 全部低于 Dowell = `True`
  - block：0.1→0.8 mm，F_R 5.263904 → 3.874855，相对变化 -26.388%，方向 `decreases_with_larger_gap`
  - interleaved：0.1→0.8 mm，F_R 1.941689 → 1.667319，相对变化 -14.130%，方向 `decreases_with_larger_gap`
- **推断（未在本探针独立验证）**：Dowell 1-D assumes zero-thickness insulation between foils and a closed magnetic window (H returns to zero across the stack), so its F_R has no geometric gap dependence. In the core-less FEMM 2-D box the inter-layer gaps are real vacuum regions of finite height and the 30 mm x 20 mm A = 0 outer boundary is fixed: changing d_gap moves the four foils relative to the box and changes how return flux spreads between the foils and around the foil edges. A larger gap is expected to alter inter-layer magnetic coupling and finite-width edge crowding, but the sign and size are read from the measured numbers above, not assumed; confirming the mechanism would need B/H field sampling inside the gaps or a core-included model, which this probe does not do.
- **边界**：The comparable conclusions are the measured FEMM gap trends at the fixed 0.020 mm copper / 0.25 mm air mesh and 100 kHz, the block-vs-interleaved ordering, and the fact that 1-D Dowell cannot express any gap dependence. Absolute FEMM-vs-Dowell offsets reflect different boundary conditions and geometry assumptions (2-D open core-less box vs infinite-width 1-D closed-window zero-gap model) and are not a validation of either model against experiment. Mesh convergence was established in V0.1.6 only at d_gap = 0.2 mm; it is not re-proven at other gaps.

## V0.1.5 / V0.1.6 0.2 mm 重叠点复现（只读核对）

- 0.2 mm 重叠点复现：两参考 artifact 均可用 = `True`；全部在容差内 = `True`；全部未改动 = `True`；最大绝对相对差 = `0.0`；容差 = 0.1%
- V0.1.5（`artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json`）：参考 gap = 0.2 mm，gap 匹配 0.2 mm = `True`；SHA-256 前/后 = `424c9586b2006483b22b451c940a9db00d2324e3b389b6a7eb068fdad27d2972` / `424c9586b2006483b22b451c940a9db00d2324e3b389b6a7eb068fdad27d2972`，未改动 = `True`；重叠 case 数 = 2，最大绝对相对差 = `0.0`，节点/单元一致 = `True`，在容差内 = `True`
- V0.1.6（`artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json`）：参考 gap = 0.2 mm，gap 匹配 0.2 mm = `True`；SHA-256 前/后 = `5f96c110b2a3b00524d8cca3babe3ee67bb08177ae7481bad29d37ae6f355838` / `5f96c110b2a3b00524d8cca3babe3ee67bb08177ae7481bad29d37ae6f355838`，未改动 = `True`；重叠 case 数 = 2，最大绝对相对差 = `0.0`，节点/单元一致 = `True`，在容差内 = `True`

| 参考 | 参考 case | V0.1.7 case | 层序 | 铜/空气 (mm) | 参考 F_R | V0.1.7 F_R | F_R 相对差 | R_ac 相对差 | P 相对差 | 节点一致 | 单元一致 |
|---|---|---|---|---|---:|---:|---:|---:|---:|---|---|
| V0.1.5 | block_t0p5mm_f100khz_fine | block_g0p2mm_t0p5mm_f100khz_cu0p02 | block | 0.02/0.25 | 4.978352 | 4.978352 | +0.000% | +0.000% | +0.000% | True | True |
| V0.1.5 | interleaved_t0p5mm_f100khz_fine | interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | interleaved | 0.02/0.25 | 1.881176 | 1.881176 | +0.000% | +0.000% | +0.000% | True | True |
| V0.1.6 | block_t0p5mm_f100khz_cu0p02_a0p25 | block_g0p2mm_t0p5mm_f100khz_cu0p02 | block | 0.02/0.25 | 4.978352 | 4.978352 | +0.000% | +0.000% | +0.000% | True | True |
| V0.1.6 | interleaved_t0p5mm_f100khz_cu0p02_a0p25 | interleaved_g0p2mm_t0p5mm_f100khz_cu0p02 | interleaved | 0.02/0.25 | 1.881176 | 1.881176 | +0.000% | +0.000% | +0.000% | True | True |

## 校验汇总（门控项决定状态）

| 检查 | 门控 | 数值 | 限值 |
|---|---|---:|---:|
| max current residual \|I_FEMM−I_set\|/\|I_set\| | 是 | 0.000e+00 | 1e-05 |
| max net ampere-turn \|ΣI\|/Σ\|I_set\| | 是 | 0.000e+00 | 1e-05 |
| max block-current \|I_block−I_circuit\|/\|I_circuit\| | 是 | 1.032e-10 | 1e-05 |
| max net block current \|ΣI_block\|/Σ\|I_set\| | 是 | 3.701e-11 | 1e-05 |
| max total power identity \|P_block−P_circuits\|/P_circuits | 是 | 2.124e-09 | 1e-05 |
| all solved cases passed per-case gating checks | 是 | True | True |
| all per-layer block loss > 0 | 是 | True | True |
| all per-layer F_R,k ≥ 1 − 1e-6 | 是 | True | True |
| required gaps complete (0.1/0.2/0.5 mm x 2 topologies) | 是 | True | True |
| Dowell 1-D gap-independent | 是 | True | True |
| V0.1.5 0.2 mm overlap reproduced (read-only) | 是 | True | True |
| V0.1.6 0.2 mm overlap reproduced (read-only) | 是 | True | True |
| V0.1.5 artifact unchanged (SHA-256 before==after) | 是 | True | True |
| V0.1.6 artifact unchanged (SHA-256 before==after) | 是 | True | True |
| raw files hashed and deleted (manifest complete, temp dir absent) | 是 | True | True |
| max abs rel diff Re(Z_eq,total) vs R_ac,total（诊断，非门控） | 否 | 2.124e-09 | — |
| max per-layer terminal real power vs own block loss（诊断，非门控） | 否 | 2.674e+00 | — |

## 原始文件与清理

- 暂存根目录：`D:\Temp\19863\opencode\femm_ac_multilayer_gap_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_multilayer_gap_tmp\run_yfjwzl5r`；共 16 个文件 / 93090651 字节；全部删除：`True`；运行子目录已删除：`True`；临时根目录已删除：`True`；目录已不存在：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| block_g0p1mm_t0p5mm_f100khz_cu0p02.ans | 11263668 | `442d6dd4b495ed7a84af4032ba7092e3e0a05ff00090ff8fc36e278ea44e6ef8` | True |
| block_g0p1mm_t0p5mm_f100khz_cu0p02.fem | 2999 | `fa270ac3e3e2c3519d9801d9da0b4ff8ffffc47e1b6bf4290ee5ce5cd7f0e852` | True |
| block_g0p2mm_t0p5mm_f100khz_cu0p02.ans | 11602353 | `82232d0a1981f703419b3cda53c9d5c0f41b04777cf8bcfae0cc0495bf8f4717` | True |
| block_g0p2mm_t0p5mm_f100khz_cu0p02.fem | 2997 | `5c3cdbe004e0f0ce0e44e2fdb3d1a57aaf87ba5731fd33777d781e05848dea06` | True |
| block_g0p5mm_t0p5mm_f100khz_cu0p02.ans | 11783450 | `d766126835fa5691decb3f57b6a1007bfa95cf6dce0c88c826ba6e2e9b50adaa` | True |
| block_g0p5mm_t0p5mm_f100khz_cu0p02.fem | 2695 | `f93f1389d8af380c0fd0439eacfc50762c545d6094b66d7f8249407e692df690` | True |
| block_g0p8mm_t0p5mm_f100khz_cu0p02.ans | 11884244 | `87519ac0e2d34eace2d723265e7ebef3cc38ba7b8575ba339d67520c28a133d3` | True |
| block_g0p8mm_t0p5mm_f100khz_cu0p02.fem | 2989 | `9cc37045e83f1290ab66481916d462c32bbda9a1559805f52e9234b6987e7ecc` | True |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02.ans | 11263646 | `2bd8c5523b9a509faec4cff461cb080cf1200d8b673f8c28828a8c94bbe7be42` | True |
| interleaved_g0p1mm_t0p5mm_f100khz_cu0p02.fem | 2999 | `5a35990842648b68e7290643a5be3f9a558f9d72c410012a2f39671fb63b44c9` | True |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02.ans | 11602262 | `59214ec1cfb7c3c9d839cbbf21362bbf6c914cdb531b8c541236147b9a79a310` | True |
| interleaved_g0p2mm_t0p5mm_f100khz_cu0p02.fem | 2997 | `f93848c512c98f5e42b9b0c0169c1733d3aea4c7c932d323b4cdbddda28811bd` | True |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02.ans | 11783497 | `ed1df5c3dd3149c63c25cf6aee7b899b424f5eedb5621cd6a86f00d2a177eb08` | True |
| interleaved_g0p5mm_t0p5mm_f100khz_cu0p02.fem | 2695 | `097f3f58a70ebc70419887eee9a93d07c86ffa3750419f60d7abc1ce230daa63` | True |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02.ans | 11884171 | `08cf25fed1ee855620d815311fdc49599f821ac78f6edd6da318ad27906240db` | True |
| interleaved_g0p8mm_t0p5mm_f100khz_cu0p02.fem | 2989 | `04e34f13a36ce58fa0680889151cbf5325ff4bad1533498563322b340844cc5e` | True |

## 计时

- 取锁等待（不计入 case 盒）：0.21 s；求解阶段（计入 case 盒）：96.82 s；case 盒上限：200.0 s；总耗时：97.30 s
- 已求解 case 的 solve 累计 58.09086659969762 s，case 读数总耗时累计 96.80617029964924 s，单 case 最大 total 16.167104799998924 s

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of a 4-layer foil stack; no 3-D terminations, vias, leads, core window or end effects.
- Layers are separated by vacuum/air gaps d_gap in 0.1, 0.2, 0.5 mm (required) / 0.8 mm (optional) and surrounded by air; no core material, no dielectric loss, no thermal model. The return flux closes through air and the fixed A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated.
- Only d_gap is varied. Foil width/thickness (10.0 mm x 0.50 mm), air box (30 mm x 20 mm), depth, rho, current distribution and frequency (100 kHz) are held fixed; moving the foils with d_gap also changes their clearance to the fixed outer box (see gap_variants), so the open-box return path changes together with the gap.
- Single fixed mesh per case: copper block maximum element size 0.020 mm, air mesh 0.25 mm. V0.1.6 copper-mesh convergence (0.035/0.020/0.012 mm) and air-mesh sensitivity (0.25/0.50 mm) were established only at d_gap = 0.2 mm; mesh convergence is not re-proven at 0.1/0.5/0.8 mm, so small gap-induced F_R changes should be read against that V0.1.6 mesh noise (~0.05-0.08% total F_R at 0.020 mm vs 0.012 mm).
- Each layer is an independent series circuit with prescribed real peak current (+-0.50 A/layer); per-layer terminal real power and per-layer Joule loss can differ because mutual fields transfer real power between layers, while only their sum satisfies the total power identity.
- Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m and R_dc = rho*depth/(w*t) is the analytic 0 Hz value; no separate FEMM 0 Hz anchor is solved and no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.
- One time-harmonic frequency (100 kHz) only; no harmonics, no transient and no experimental validation. Dowell 1-D F_R is gap-independent by construction (zero-thickness insulation, closed-window tangential field); it cannot predict any d_gap effect and is reported only as the 1-D reference.
- L2_FEMM_2D_AC bounded research probe for gap-trend and Dowell-scope study only: NOT a production AC adapter, NOT surrogate training data, NOT 3-D, and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed (SHA-256) with sizes and deleted after the run; only the cleanup manifest is kept, so re-inspection requires a script rerun.
