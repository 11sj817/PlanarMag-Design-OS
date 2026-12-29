# FEMM 2-D 交流 4 层箔：400 kHz 铜网格 3 档收敛与空气网格敏感性（V0.1.7）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 8/8 planned 400 kHz case(s); every recorded case passed its gating checks (max current residual 0.00e+00, max block-current residual 6.05e-10, max power identity residual 3.07e-09). Copper-mesh convergence at 400 kHz (pre-registered 1.5% total F_R / 2% per-layer) and air-mesh sensitivity (1.5% / 2%) passed: block: copper [0.035, 0.02, 0.012] mm nodes [33252, 76344, 183623] elements [66104, 152289, 366852] F_R [11.2582, 11.1877, 11.1617] finest-two |dF_R|/F_R 0.233% (per-layer max 0.239%) converged=True; air 0.50 vs 0.25 mm at 0.012 mm: dF_R 0.043% within=True; finest F_R vs Dowell -23.03% | interleaved: copper [0.035, 0.02, 0.012] mm nodes [33252, 76344, 183623] elements [66104, 152289, 366852] F_R [4.0422, 4.0163, 4.0069] finest-two |dF_R|/F_R 0.232% (per-layer max 0.241%) converged=True; air 0.50 vs 0.25 mm at 0.012 mm: dF_R 0.026% within=True; finest F_R vs Dowell -16.25%. Topology trend: 400 kHz interleaved/block=0.3590. V0.1.5 400 kHz 0.020 mm overlap reproduced (max abs rel diff 0.0); V0.1.5 artifact unchanged=True. VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer 400 kHz mesh study.
- 生成时间（UTC）：`2026-12-29T02:21:55.527391+00:00`；总耗时 129.3 s（取锁等待 1.24 s，不计入 case 盒；求解阶段 127.3 s，case 盒上限 285.0 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；经 `FemmSession` 内置跨进程锁调用
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型在 400 kHz 的实测网格研究，不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）
- 复用：几何/电路/求解/读数代码直接 import 自 `scripts/run_femm_ac_multilayer_mesh_v016.py`（再 import `scripts/run_femm_ac_multilayer.py`），V0.1.5 脚本 SHA-256 `31fdab65adf580d379eb86351b0923b4c4075bef7f4b7a86d89efb9eb45bc964`，V0.1.6 脚本 SHA-256 `07e2c195d7a0ac382751f5c21cf8453b1b691eee878b8623b9c4ebeb189e4c68`
- 数据：`multilayer_mesh_400k_v017.json`（同目录），本文件由其自动生成

## 模型与电路（复用 V0.1.5/V0.1.6 定义，仅频率改为 400 kHz）

- 几何：4 层铜箔，每层宽 10 mm（x）× 厚 0.5 mm（y），层间 0.2 mm 真空间隔，层中心 y（L1→L4）= -1.05, -0.35, 0.35, 1.05 mm；空气盒 30 mm × 20 mm，外边界 A = 0，depth = 1 m
- 铜：ρ = 1.724e-08 Ω·m（20 °C 固定），σ = 58.00464 MS/m，μr = 1；R_dc_layer = 0.003448 Ω，R_dc_total = 0.013792 Ω，P_dc = 0.001724 W
- 电路：4 个独立串联电路（circuittype = 1，turns = 1），每层 ±0.5 A 实数峰值电流：block = [1, 1, -1, -1]，interleaved = [1, -1, 1, -1]；净安匝为 0
- 频率与趋肤深度：f = **400 kHz**；δ = 104.49 µm；t/δ = 4.785
- 网格扫描：铜网格 0.035, 0.02, 0.012 mm（粗→细，3 档）；空气网格标准 0.25 mm，粗档 0.5 mm 仅用于最细铜网格 0.012 mm 档的一档检查；precision = 1e-09，min_angle = 30°，acsolver = 0
- 铜网格档位选取：400 kHz copper skin depth delta = sqrt(rho/(pi*f*mu0*mu_r)) ~= 104.5 um; copper mesh levels 0.035 / 0.020 / 0.012 mm give ~t/3, ~t/5, ~t/9 elements per foil thickness (~3.0 / 5.2 / 8.7 elements per delta); 0.020 mm matches the V0.1.5 400 kHz fine-mesh reference case
- 电阻/功率口径：R_dc_layer = rho*depth/(w*t); with all four |I_set,k| equal, total series-equivalent R_dc_total = 4*R_dc_layer, per-layer R_ac,k = P_block,k/(0.5*I_set,k^2), R_ac_total = sum_k R_ac,k, F_R,total = R_ac_total/R_dc_total = P_total_block/P_dc with P_dc = 0.5*sum_k(I_set,k^2)*R_dc_layer = 0.5*R_dc_layer. Per-layer terminal impedance Z_k = V_k/I_k (complex) is reported separately; per-layer terminal real power 0.5*Re(V_k*conj(I_k)) may differ from layer-k Joule loss because mutual fields transfer real power between layers, but the sum over all circuits must equal total block loss.
- 总复 V/I 口径：Per layer k: complex_VI are the FEMM circuit readings V_k (voltage_femm) and I_k (current_femm), peak-phasor convention, Z_k = V_k/I_k. Total complex power S_total = sum_k 0.5*V_k*conj(I_k) = P_total + j*Q_total (total_complex_power_va). The equivalent total complex impedance referenced to one layer current magnitude I_peak = 0.5 A is Z_eq,total = 2*S_total/I_peak^2 = sum_k V_k*conj(I_k)/I_peak^2; its real part equals R_ac_total (within the power-identity residual) and its imaginary part is the total equivalent reactance. sum_complex_voltage_v and sum_complex_current_a are plain phasor sums over the four layers.

## 预注册判据（求解前固定，写入 JSON）

- 铜网格收敛（400 kHz）：最细两档总 F_R 相对变化 ≤ **1.5%**，逐层 R_ac,k 最大相对变化 ≤ **2%**；且所有计划档位已记录/求解/通过校验，相邻粗→细档节点数与单元数严格增加（mesh_refinement_effective）
- 空气网格敏感性（最细铜网格 0.012 mm，0.25 vs 0.5 mm）：总 F_R 相对变化 ≤ **1.5%**，逐层最大相对变化 ≤ **2%**，两档均需通过校验
- 规则：copper finest-two signed change = (X(finest) - X(second_finest)) / X(finest); air-mesh signed change = (X(coarse air 0.50 mm) - X(standard air 0.25 mm)) / X(standard air 0.25 mm). R_ac total series-equivalent = sum_k P_block,k/(0.5*I_set,k^2); F_R_total = R_ac_total/(4*R_dc_layer). Per-layer R_ac/R_dc = R_ac,k/R_dc_layer = F_R,k.

## 真实 FEMM 求解结果（逐 case，400 kHz）

| case | 层序 | 铜网格 (mm) | 空气网格 (mm) | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | 最大电流残差 | 净安匝残差 | 块电流残差 | 功率恒等式残差 | 耗时 setup/solve/total (s) | 通过 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| block_t0p5mm_f400khz_cu0p035_a0p25 | block | 0.035 | 0.25 | 33252/66104 | 11.2582 | 0.155274 | 0.0194092 | 0.00e+00 | 0.00e+00 | 6.05e-10 | 1.82e-10 | 0.45/9.77/14.51 | True |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25 | interleaved | 0.035 | 0.25 | 33252/66104 | 4.0422 | 0.0557498 | 0.00696872 | 0.00e+00 | 0.00e+00 | 4.51e-10 | 7.24e-10 | 0.13/3.70/5.91 | True |
| block_t0p5mm_f400khz_cu0p02_a0p25 | block | 0.02 | 0.25 | 76344/152289 | 11.1877 | 0.1543 | 0.0192875 | 0.00e+00 | 0.00e+00 | 2.10e-10 | 2.37e-10 | 0.12/6.76/10.64 | True |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25 | interleaved | 0.02 | 0.25 | 76344/152289 | 4.0163 | 0.0553921 | 0.00692402 | 0.00e+00 | 0.00e+00 | 2.72e-10 | 1.59e-10 | 0.09/8.77/12.71 | True |
| block_t0p5mm_f400khz_cu0p012_a0p25 | block | 0.012 | 0.25 | 183623/366852 | 11.1617 | 0.153942 | 0.0192428 | 0.00e+00 | 0.00e+00 | 1.05e-10 | 1.11e-10 | 0.11/14.34/21.60 | True |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25 | interleaved | 0.012 | 0.25 | 183623/366852 | 4.0069 | 0.0552637 | 0.00690797 | 0.00e+00 | 0.00e+00 | 3.61e-11 | 2.10e-10 | 0.09/15.73/23.12 | True |
| block_t0p5mm_f400khz_cu0p012_a0p5 | block | 0.012 | 0.5 | 177680/355107 | 11.1569 | 0.153876 | 0.0192345 | 0.00e+00 | 0.00e+00 | 5.95e-11 | 1.79e-10 | 0.09/12.22/19.69 | True |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5 | interleaved | 0.012 | 0.5 | 177680/355107 | 4.0059 | 0.0552492 | 0.00690615 | 0.00e+00 | 0.00e+00 | 6.23e-11 | 3.07e-09 | 0.10/11.93/19.10 | True |

约定：`mo_getcircuitproperties` 返回复相量 `[I, V, flux]`；`Z_k = V_k/I_k`；AC 下 `mo_blockintegral(4)` 为峰值电流对应的时间平均电阻损耗；块电流残差/净安匝残差为 KCL 类检查，功率恒等式残差为 `|ΣP_block − Σ0.5Re(V_k·I_k*)| / |Σ0.5Re(V_k·I_k*)|`。

### 逐层读数与总复 V/I（各已求解 case）

| case | 层 | 设定峰值 I (A) | Re(I_k) (A) | Im(I_k) (A) | Re(V_k) (V) | Im(V_k) (V) | Re(Z_k) (Ω) | Im(Z_k) (Ω) | 块损耗 (W) | R_ac,k (Ω) | F_R,k |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| block_t0p5mm_f400khz_cu0p035_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0252054 | 0.0818867 | 0.0504107 | 0.163773 | 0.0016048 | 0.0128384 | 3.7234 |
| block_t0p5mm_f400khz_cu0p035_a0p25 | L2 | +0.50 | 0.5 | 0 | 0.0136137 | 0.0425012 | 0.0272275 | 0.0850025 | 0.00810192 | 0.0648153 | 18.7979 |
| block_t0p5mm_f400khz_cu0p035_a0p25 | L3 | -0.50 | -0.5 | 0 | -0.0136133 | -0.0425025 | 0.0272265 | 0.085005 | 0.0080972 | 0.0647776 | 18.7870 |
| block_t0p5mm_f400khz_cu0p035_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0252044 | -0.0818851 | 0.0504089 | 0.16377 | 0.0016053 | 0.0128424 | 3.7246 |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0127645 | 0.0412993 | 0.0255289 | 0.0825987 | 0.00176961 | 0.0141569 | 4.1058 |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25 | L2 | -0.50 | -0.5 | 0 | -0.00117332 | -0.00191578 | 0.00234663 | 0.00383156 | 0.00171483 | 0.0137187 | 3.9787 |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25 | L3 | +0.50 | 0.5 | 0 | 0.00117274 | 0.00191409 | 0.00234548 | 0.00382818 | 0.00171411 | 0.0137129 | 3.9771 |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0127644 | -0.0412985 | 0.0255288 | 0.0825971 | 0.00177017 | 0.0141613 | 4.1071 |
| block_t0p5mm_f400khz_cu0p02_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0250441 | 0.082064 | 0.0500882 | 0.164128 | 0.00159408 | 0.0127526 | 3.6986 |
| block_t0p5mm_f400khz_cu0p02_a0p25 | L2 | +0.50 | 0.5 | 0 | 0.0135307 | 0.0425986 | 0.0270614 | 0.0851972 | 0.00805001 | 0.0644001 | 18.6775 |
| block_t0p5mm_f400khz_cu0p02_a0p25 | L3 | -0.50 | -0.5 | 0 | -0.0135308 | -0.0426005 | 0.0270615 | 0.0852009 | 0.00804939 | 0.0643951 | 18.6761 |
| block_t0p5mm_f400khz_cu0p02_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0250446 | -0.0820656 | 0.0500892 | 0.164131 | 0.00159406 | 0.0127525 | 3.6985 |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0126807 | 0.0413866 | 0.0253614 | 0.0827733 | 0.00175818 | 0.0140654 | 4.0793 |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25 | L2 | -0.50 | -0.5 | 0 | -0.00116713 | -0.00192229 | 0.00233426 | 0.00384458 | 0.00170378 | 0.0136302 | 3.9531 |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25 | L3 | +0.50 | 0.5 | 0 | 0.00116729 | 0.00192116 | 0.00233458 | 0.00384232 | 0.0017039 | 0.0136312 | 3.9534 |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.012681 | -0.0413873 | 0.0253619 | 0.0827746 | 0.00175816 | 0.0140652 | 4.0792 |
| block_t0p5mm_f400khz_cu0p012_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0249848 | 0.0821171 | 0.0499695 | 0.164234 | 0.00159047 | 0.0127237 | 3.6902 |
| block_t0p5mm_f400khz_cu0p012_a0p25 | L2 | +0.50 | 0.5 | 0 | 0.0134999 | 0.0426305 | 0.0269998 | 0.085261 | 0.00803082 | 0.0642466 | 18.6330 |
| block_t0p5mm_f400khz_cu0p012_a0p25 | L3 | -0.50 | -0.5 | 0 | -0.0135006 | -0.0426316 | 0.0270013 | 0.0852632 | 0.00803098 | 0.0642478 | 18.6334 |
| block_t0p5mm_f400khz_cu0p012_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0249857 | -0.0821199 | 0.0499714 | 0.16424 | 0.00159049 | 0.0127239 | 3.6902 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25 | L1 | +0.50 | 0.5 | 0 | 0.0126504 | 0.0414113 | 0.0253007 | 0.0828226 | 0.00175414 | 0.0140331 | 4.0699 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25 | L2 | -0.50 | -0.5 | 0 | -0.00116541 | -0.00192468 | 0.00233083 | 0.00384936 | 0.00169981 | 0.0135985 | 3.9439 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25 | L3 | +0.50 | 0.5 | 0 | 0.00116556 | 0.00192498 | 0.00233113 | 0.00384997 | 0.0016998 | 0.0135984 | 3.9439 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25 | L4 | -0.50 | -0.5 | 0 | -0.0126505 | -0.0414132 | 0.025301 | 0.0828265 | 0.00175423 | 0.0140338 | 4.0701 |
| block_t0p5mm_f400khz_cu0p012_a0p5 | L1 | +0.50 | 0.5 | 0 | 0.0249736 | 0.0820985 | 0.0499472 | 0.164197 | 0.00159025 | 0.012722 | 3.6897 |
| block_t0p5mm_f400khz_cu0p012_a0p5 | L2 | +0.50 | 0.5 | 0 | 0.0134961 | 0.042626 | 0.0269922 | 0.0852519 | 0.00802696 | 0.0642157 | 18.6240 |
| block_t0p5mm_f400khz_cu0p012_a0p5 | L3 | -0.50 | -0.5 | 0 | -0.0134954 | -0.0426184 | 0.0269908 | 0.0852368 | 0.00802695 | 0.0642156 | 18.6240 |
| block_t0p5mm_f400khz_cu0p012_a0p5 | L4 | -0.50 | -0.5 | 0 | -0.0249727 | -0.0820917 | 0.0499454 | 0.164183 | 0.0015903 | 0.0127224 | 3.6898 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5 | L1 | +0.50 | 0.5 | 0 | 0.0126451 | 0.0414025 | 0.0252902 | 0.082805 | 0.00175381 | 0.0140305 | 4.0692 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5 | L2 | -0.50 | -0.5 | 0 | -0.00116724 | -0.00192692 | 0.00233449 | 0.00385385 | 0.00169927 | 0.0135942 | 3.9426 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5 | L3 | +0.50 | 0.5 | 0 | 0.00116767 | 0.00193019 | 0.00233533 | 0.00386038 | 0.00169922 | 0.0135938 | 3.9425 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5 | L4 | -0.50 | -0.5 | 0 | -0.0126446 | -0.0414005 | 0.0252892 | 0.0828009 | 0.00175385 | 0.0140308 | 4.0693 |

| case | ΣV_k 复和 (V) | S_total = P+jQ (VA) | Z_eq,total = 2S/I_peak² (Ω) | 备注 |
|---|---:|---:|---:|---|
| block_t0p5mm_f400khz_cu0p035_a0p25 | 1.425e-06 +3.739e-07j | 0.0194092 +0.0621939j | 0.155274 +0.497551j (mag=0.521217) | Re(Z_eq)≈R_ac,total=0.155274 |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25 | -4.844e-07 -9.015e-07j | 0.00696872 +0.0216069j | 0.0557498 +0.172855j (mag=0.181623) | Re(Z_eq)≈R_ac,total=0.0557498 |
| block_t0p5mm_f400khz_cu0p02_a0p25 | -5.880e-07 -3.357e-06j | 0.0192875 +0.0623322j | 0.1543 +0.498657j (mag=0.521984) | Re(Z_eq)≈R_ac,total=0.1543 |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25 | -1.341e-07 -1.808e-06j | 0.00692402 +0.0216544j | 0.0553921 +0.173235j (mag=0.181875) | Re(Z_eq)≈R_ac,total=0.0553921 |
| block_t0p5mm_f400khz_cu0p012_a0p25 | -1.667e-06 -3.889e-06j | 0.0192428 +0.0623748j | 0.153942 +0.498998j (mag=0.522204) | Re(Z_eq)≈R_ac,total=0.153942 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25 | 1.811e-09 -1.636e-06j | 0.00690797 +0.0216686j | 0.0552637 +0.173348j (mag=0.181944) | Re(Z_eq)≈R_ac,total=0.0552637 |
| block_t0p5mm_f400khz_cu0p012_a0p5 | 1.572e-06 +1.432e-05j | 0.0192345 +0.0623586j | 0.153876 +0.498869j (mag=0.522061) | Re(Z_eq)≈R_ac,total=0.153876 |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5 | 9.517e-07 +5.307e-06j | 0.00690615 +0.021665j | 0.0552492 +0.17332j (mag=0.181913) | Re(Z_eq)≈R_ac,total=0.0552492 |


## 铜网格 3 档收敛（400 kHz，总 F_R / R_ac,total 与逐层 R_ac,k）

| 层序 | 频率 (kHz) | 铜网格 (mm) | 节点 | 单元 | F_R,total = R_ac,total/R_dc,total | 是否低于 Dowell (1-D) | 最细两档总 F_R 相对变化 | 最细两档逐层最大相对变化 | 节点/单元逐档严格增长 | 达到阈值 | 收敛 |
|---|---:|---|---:|---:|---:|---|---:|---:|---|---|---|
| block | 400 | 0.035, 0.02, 0.012 | 33252, 76344, 183623 | 66104, 152289, 366852 | 11.2582, 11.1877, 11.1617 | True | -0.233% | +0.239% | True | True | True |
| interleaved | 400 | 0.035, 0.02, 0.012 | 33252, 76344, 183623 | 66104, 152289, 366852 | 4.0422, 4.0163, 4.0069 | True | -0.232% | +0.241% | True | True | True |

- 预注册阈值：总 F_R 1.5%，逐层 R_ac,k 2%；δ = 104.49 µm
- 必需层序（400 kHz）全部收敛：`True`；全部计划频率收敛：`True`；最大最细两档总 F_R 相对变化：`0.0023270411048385876`
- block@400khz：0.02 → 0.012 mm，F_R 11.187665 → 11.161692（R_ac,total/R_dc,total 同值），signed Δ=-0.2327%，绝对值 0.2327%；逐层 Δ=-0.2270%, -0.2389%, -0.2292%, -0.2250%（最大在第 2 层 L2，0.2389%）；节点 76344→183623，单元 152289→366852
- interleaved@400khz：0.02 → 0.012 mm，F_R 4.016252 → 4.006942（R_ac,total/R_dc,total 同值），signed Δ=-0.2323%，绝对值 0.2323%；逐层 Δ=-0.2305%, -0.2337%, -0.2414%, -0.2240%（最大在第 3 层 L3，0.2414%）；节点 76344→183623，单元 152289→366852

## 空气网格一档敏感性（最细铜网格 0.012 mm 档，0.25 mm vs 0.50 mm，400 kHz）

| 层序 | 频率 (kHz) | 铜网格 (mm) | 空气标准/粗 (mm) | 节点 标准/粗 | 单元 标准/粗 | F_R 标准空气 | F_R 粗空气 | 总 F_R 相对变化 | 逐层最大相对变化 | 在阈值内 |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---|
| block | 400 | 0.012 | 0.25/0.5 | 183623/177680 | 366852/355107 | 11.161692 | 11.156878 | -0.043% | +0.050% | True |
| interleaved | 400 | 0.012 | 0.25/0.5 | 183623/177680 | 366852/355107 | 4.006942 | 4.005889 | -0.026% | +0.034% | True |

- 空气档比较固定在铜网格 0.012 mm（最细铜档），只做一档粗化检查；必需层序全部在阈值内：`True`；最大总 F_R 相对变化：`0.0004312145402883787`

## 与 Dowell 1-D 同口径对照（400 kHz 重算，每档）及层序趋势

| 层序 | 频率 (kHz) | 铜网格 (mm) | FEMM F_R,total | Dowell F_R,total | FEMM 相对 Dowell | FEMM 低于 Dowell |
|---|---:|---:|---:|---:|---:|---|
| block | 400 | 0.035 | 11.2582 | 14.5015 | -22.365% | True |
| block | 400 | 0.02 | 11.1877 | 14.5015 | -22.852% | True |
| block | 400 | 0.012 | 11.1617 | 14.5015 | -23.031% | True |
| interleaved | 400 | 0.035 | 4.0422 | 4.7846 | -15.516% | True |
| interleaved | 400 | 0.02 | 4.0163 | 4.7846 | -16.058% | True |
| interleaved | 400 | 0.012 | 4.0069 | 4.7846 | -16.253% | True |

- 400 kHz：Dowell interleaved/block = 0.3299（降低 67.01%）
  - 铜网格 0.035 mm：FEMM block 11.2582 vs interleaved 4.0422，比值 0.3590（降低 64.10%），interleaved 更低 = True
  - 铜网格 0.02 mm：FEMM block 11.1877 vs interleaved 4.0163，比值 0.3590（降低 64.10%），interleaved 更低 = True
  - 铜网格 0.012 mm：FEMM block 11.1617 vs interleaved 4.0069，比值 0.3590（降低 64.10%），interleaved 更低 = True
  - 最细共同档 FEMM 降低 64.10094301191174% vs Dowell 降低 67.01%；FEMM 降低幅度小于 Dowell = True

### 观测、推断与边界

- **观测（本探针实测）**：400 kHz 铜网格收敛 = `True`；空气网格一档检查在阈值内 = `True`；最细两档总 F_R 相对变化 = `{'block@400khz': 0.0023270411048385876, 'interleaved@400khz': 0.0023233473846366514}`；空气网格总 F_R 相对变化 = `{'block@400khz': 0.0004312145402883787, 'interleaved@400khz': 0.00026282710893337934}`；最细档 FEMM F_R 全部低于 Dowell = `True`，全部有效档均低于 Dowell = `True`；全部有效档 interleaved 更低 = `True`
  - block@400khz 最细档：FEMM F_R 11.161692 vs Dowell 14.501471，相对差 -23.031%（-23.03%），FEMM 低于 Dowell = True
  - interleaved@400khz 最细档：FEMM F_R 4.006942 vs Dowell 4.784565，相对差 -16.253%（-16.25%），FEMM 低于 Dowell = True
- **推断（未在本探针独立验证）**：Working hypothesis (not independently verified here): in the open, core-less 2-D geometry the return flux can spread around the foil edges, so the tangential field between layers is weaker than the 1-D closed-window MMF assumed by Dowell; finite-width edge crowding adds loss but appears not to close the gap. V0.1.7 tests whether the V0.1.5/V0.1.6 'FEMM absolute F_R below Dowell' observation at 400 kHz survives copper-mesh refinement and a coarser air mesh: if the finest-two F_R change is within the pre-registered 1.5% and the air-mesh change within 1.5%, the offset cannot be attributed to the tested mesh resolution. Confirming the cause still needs B/H field sampling or a core-included model; this probe does not measure the field distribution.
- **边界**：Absolute FEMM-vs-Dowell F_R offsets reflect different boundary conditions/geometry assumptions (2-D open core-less box with A = 0 outer boundary vs infinite-width 1-D closed-window Dowell) and are not a validation of either model against experiment. Convergence is demonstrated only for this 4-layer, 10 x 0.5 mm foil stack at 400 kHz and the mesh ranges recorded here, with an analytic R_dc reference and a single air-mesh coarsening check; it is not a universal FEMM accuracy guarantee and does not extend to 100 kHz or other frequencies.

## 与 V0.1.5 400 kHz 0.020 mm 档重叠复现（只读核对）

- V0.1.5 artifact 只读核对：运行前后 SHA-256 一致 = `True`；重叠 case 数 = 2；最大绝对相对差 = `0.0`；节点/单元完全一致 = `True`；在 0.1% 容差内 = `True`

| V0.1.7 case | V0.1.5 case | 铜/空气 (mm) | V0.1.7 F_R | V0.1.5 F_R | F_R 相对差 | 节点一致 | 单元一致 |
|---|---|---|---:|---:|---:|---|---|
| block_t0p5mm_f400khz_cu0p02_a0p25 | block_t0p5mm_f400khz_fine | 0.02/0.25 | 11.187665 | 11.187665 | +0.000% | True | True |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25 | interleaved_t0p5mm_f400khz_fine | 0.02/0.25 | 4.016252 | 4.016252 | +0.000% | True | True |

## 校验汇总（门控项决定状态）

| 检查 | 门控 | 数值 | 限值 |
|---|---|---:|---:|
| max current residual \|I_FEMM−I_set\|/\|I_set\| | 是 | 0.000e+00 | 1e-05 |
| max net ampere-turn \|ΣI\|/Σ\|I_set\| | 是 | 0.000e+00 | 1e-05 |
| max block-current \|I_block−I_circuit\|/\|I_circuit\| | 是 | 6.050e-10 | 1e-05 |
| max net block current \|ΣI_block\|/Σ\|I_set\| | 是 | 1.416e-10 | 1e-05 |
| max total power identity \|P_block−P_circuits\|/P_circuits | 是 | 3.066e-09 | 1e-05 |
| all solved cases passed per-case gating checks | 是 | True | True |
| all per-layer block loss > 0 | 是 | True | True |
| all per-layer F_R,k ≥ 1 − 1e-6 | 是 | True | True |
| required 400 kHz copper mesh converged (pre-registered) | 是 | True | True |
| required air mesh within threshold (pre-registered) | 是 | True | True |
| V0.1.5 400 kHz 0.020 mm overlap reproduced (read-only) | 是 | True | True |
| V0.1.5 artifact unchanged (SHA-256 before==after) | 是 | True | True |
| raw files hashed and deleted (manifest complete, temp dir absent) | 是 | True | True |
| max abs rel diff Re(Z_eq,total) vs R_ac,total（诊断，非门控） | 否 | 3.066e-09 | — |
| max per-layer terminal real power vs own block loss（诊断，非门控） | 否 | 2.928e+00 | — |

## 原始文件与清理

- 暂存根目录：`D:\Temp\19863\opencode\femm_ac_multilayer_400k_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_multilayer_400k_tmp\run_wujj5aka`；共 16 个文件 / 145614641 字节；全部删除：`True`；运行子目录已删除：`True`；临时根目录已删除：`True`；目录已不存在：`True`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| block_t0p5mm_f400khz_cu0p012_a0p25.ans | 28566224 | `c20e8e340e7071727f9710096283989f57e9f650c704fb012935f5c2eff699cb` | True |
| block_t0p5mm_f400khz_cu0p012_a0p25.fem | 3001 | `80060106090cfe7148faabaa3a9e606862615084828f3fe8eb0b7e06ce7fd680` | True |
| block_t0p5mm_f400khz_cu0p012_a0p5.ans | 27636802 | `26de822f25bd750d3e41b2d085af0b0ab326c0a713da0b83961bebb887e11634` | True |
| block_t0p5mm_f400khz_cu0p012_a0p5.fem | 3000 | `fef4acd837967a8174b2006ec4fddf3f9033f886705b1b4799d8c06fd9c293c5` | True |
| block_t0p5mm_f400khz_cu0p02_a0p25.ans | 11602300 | `a7025832af47c01a7315bd2c003b34d4c064cc2fcffcaaade40cb66149dcfa14` | True |
| block_t0p5mm_f400khz_cu0p02_a0p25.fem | 2997 | `b0a3fee06f8247bc2f1a836ba55f7ba3c54538877fd996dcb29d1199c261185c` | True |
| block_t0p5mm_f400khz_cu0p035_a0p25.ans | 4989784 | `f62fb644fd9e6fe8b5b848ca94e2d62ffb88de5343f6b79dcde991fd7774b6f1` | True |
| block_t0p5mm_f400khz_cu0p035_a0p25.fem | 3061 | `c40d26cadcaa8508d74d64b856c63d9f474d1074f32c0efc8042d0809417088f` | True |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25.ans | 28566678 | `58b947a4e506af6075cf3fb12a80b76bcdbf35139fdeadaeead820aa2ad61909` | True |
| interleaved_t0p5mm_f400khz_cu0p012_a0p25.fem | 3001 | `b8220f0e1551eaa529702635bfb7636194e199dfb36fef999133bf0d6052c0b6` | True |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5.ans | 27636612 | `24d74ed9f2a0c27fa5787900e3daab91b4d2def202196dd8aa81f11371f02b29` | True |
| interleaved_t0p5mm_f400khz_cu0p012_a0p5.fem | 3000 | `944b211e971af804966e9b05e9a15f4743445840482cd19ca0dfcaf99450f815` | True |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25.ans | 11602424 | `2c01dc2f79002f344239ff579ff60f4960d110f718588531afa6f1d2c50ffceb` | True |
| interleaved_t0p5mm_f400khz_cu0p02_a0p25.fem | 2997 | `1acf15a8d4c4202f57a0fb3ecb78d6ee4ddb51ea2a9ab3cd6b8b1d76c4892427` | True |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25.ans | 4989699 | `cb88dff2562027711e192284adacccc5def164b9b19ca0b601ff6f7f337f7125` | True |
| interleaved_t0p5mm_f400khz_cu0p035_a0p25.fem | 3061 | `d63ea5a2aceb9266392d0e6d75e8d977e3db47c07d63f7407fcf4a803be94f62` | True |

## 计时

- 取锁等待（不计入 case 盒）：1.24 s；求解阶段（计入 case 盒）：127.30 s；case 盒上限：285.0 s；总耗时：129.28 s
- 已求解 case 的 solve 累计 83.22096099960618 s，case 读数总耗时累计 127.27408260013908 s，单 case 最大 total 23.120223799953237 s

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of a 4-layer foil stack at 400 kHz; no 3-D terminations, vias, leads, core window or end effects.
- Layers are separated by 0.20 mm vacuum/air gaps and surrounded by air; the no-core return flux closes through air and the A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated.
- Finite foil width 10.0 mm x thickness 0.50 mm in a 30 mm x 20 mm core-less air box: 2-D finite-width edge crowding and open-window return flux both differ from infinite-width 1-D Dowell, so absolute F_R values are not expected to match 1-D; layer-order direction and relative benefit are the primary comparison.
- Each layer is an independent series circuit with a prescribed real peak current (+-0.50 A/layer); per-layer terminal real power and per-layer Joule loss can differ because mutual fields transfer real power between layers, while only their sum satisfies the total power identity.
- 400 kHz skin depth delta = 104.49 um (thickness/delta = 4.785). Copper mesh levels 0.035 / 0.02 / 0.012 mm (coarse -> fine) are the maximum copper block element sizes handed to FEMM automesh; FEMM adapts locally so node/element growth is not a uniform h-refinement ratio. Convergence is judged only on the finest two copper levels against pre-registered thresholds 1.5% (total F_R) and 2.0% (max per-layer R_ac,k), with no Richardson extrapolation or GCI.
- Air-mesh sensitivity is a single coarsening step (0.25 mm standard vs 0.50 mm coarse) at the finest copper level 0.012 mm only; it is not a full air-mesh convergence study and says nothing about the outer-boundary truncation (30 mm x 20 mm A = 0 box) or air-mesh refinement beyond 0.25 mm.
- Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m and R_dc = rho*depth/(w*t) is the analytic 0 Hz value; no separate FEMM 0 Hz anchor is solved per level and no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.
- Only single-frequency time-harmonic solves at 400 kHz are included; no harmonics, no transient and no experimental validation are included. This study does not re-solve 100 kHz (see V0.1.6 multilayer_mesh_v016.json) and covers only this 4-layer 10 x 0.5 mm foil stack.
- L2_FEMM_2D_AC bounded research probe for 400 kHz mesh convergence and Dowell trend comparison only: NOT a production AC adapter, NOT surrogate training data, NOT 3-D, and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed (SHA-256) and deleted after the run under the dedicated 400 kHz temp root; only the cleanup manifest is kept, so re-inspection requires a script rerun.
