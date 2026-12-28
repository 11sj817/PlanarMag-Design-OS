# FEMM 2-D 交流双铜箔邻近效应：铜网格收敛 + 空气网格敏感性（V0.1.6）

- **状态：`VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE`** — Real FEMM 4.2 planar AC magnetics solved 9/9 planned run(s) (skipped=0, failed=0). 400 kHz copper series converged: valid levels 4/4, finest two 0.015 -> 0.01 mm change 0.0722% (threshold 1%), mesh refinement effective=True. Air-mesh check (air 0.25 vs 0.5 mm at 0.01 mm copper): 0.0351% (threshold 1%), passed=True. 100 kHz series: converged, valid 3/3, finest-two change 0.0085%. Wide-box re-check: 0.4148% change (threshold 2%), passed=True. V0.1.5 reproducibility: 3 overlapping level(s), max |rel diff| 0.000e+00, mesh counts match=True. This verdict covers only this bounded 2-D two-foil probe model and is not a 3-D accuracy or hardware-release claim.
- 生成时间（UTC）：`2026-12-28T13:39:06.921506+00:00`；总耗时 189.0 s（锁等待含会话打开 138.29 s，算例阶段 50.49 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；复用 `scripts/run_femm_ac_two_foil.py::simulate_two_foil_case`，ONE `FemmSession` 内置跨进程锁（未手动加锁）
- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），有涡流；两片实心铜箔、各自串联电路、反向峰值电流 ±1 A；**仅是本探针模型的实测结果，不是生产 AC 适配器，不是 3-D，不是对 Maxwell 记录的重新评级，也不是硬件发布（NOT_RELEASED）**
- 数据：`two_foil_convergence_v016.json`（同目录），本文件由其自动生成

## 模型与设置（与 V0.1.5 兼容）

- 几何：两片铜箔每片 5 mm（x，宽）× 0.5 mm（y，厚），y 向间隙 0.2 mm（中心距 0.7 mm）；挤出深度 20 mm（= Maxwell 箔长 20 mm；2-D 平面模型中 R_ac/R_dc 与深度无关，V0.1.5 已用 1.0 m 深度核对线性缩放，本版不重跑深度算例）
- 空气盒：基准 30 mm × 20 mm；更宽复核 60 mm × 40 mm；外边界均为 A = 0（Prescribed A, A0 = 0）
- 铜：μr = 1，ρ = 1.724e-08 Ω·m → σ = 58.0046 MS/m（`mi_addmaterial` Cduct 单位 MS/m）；每片 R_dc = ρ·depth/(w·t) = 0.00013792 Ω（0.137920 mΩ），两片合计 0.00027584 Ω
- 电路：`foil_1`（下片，y = −0.35 mm，+1 A 峰值，出纸面）与 `foil_2`（上片，y = +0.35 mm，−1 A 峰值，入纸面）；各自串联电路 turns = 1
- 铜网格：400 kHz 0.035, 0.025, 0.015, 0.01 mm（粗→细，共 4 档）；100 kHz 0.025, 0.015, 0.01 mm；空气网格基准 0.5 mm vs 检查 0.25 mm（400 kHz，铜 0.01 mm）
- 预先写明的判据：铜网格最细两档 `|R_ac_mean(最细) − R_ac_mean(次细)| / R_ac_mean(最细) <= 1%`，至少 3 档有效且每对相邻粗→细档节点数与单元数严格增加；空气网格相对变化 <= 1%；空气盒相对变化 <= 2%；与 V0.1.5 重叠档 R_ac 相对差 <= 1e-06 且节点/单元数一致。时间盒 240 s（仅算例阶段，不含锁等待）；不做 Richardson 外推。

## 真实求解结果：网格与阻抗

| run_id | f (kHz) | 铜网格 (mm) | 空气网格 (mm) | 空气盒 (mm) | 节点/单元 | R_ac 箔1 (mΩ) | R_ac 箔2 (mΩ) | R_ac 均值 (mΩ) | R_ac 总串联 (mΩ) | R_ac/R_dc | X 均值 (mΩ) | 求解 (s) | 有效 |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| f400khz_cu0p035mm_air0p500mm_box30x20mm | 400 | 0.035 | 0.5 | 30×20 | 10219/20182 | 0.558093 | 0.558007 | 0.558050 | 1.116100 | 4.0462 | 1.697998 | 0.564 | 是 |
| f400khz_cu0p025mm_air0p500mm_box30x20mm | 400 | 0.025 | 0.5 | 30×20 | 15442/30628 | 0.555405 | 0.555394 | 0.555399 | 1.110799 | 4.0270 | 1.700538 | 1.059 | 是 |
| f400khz_cu0p015mm_air0p500mm_box30x20mm | 400 | 0.015 | 0.5 | 30×20 | 32600/64944 | 0.553865 | 0.553856 | 0.553861 | 1.107721 | 4.0158 | 1.702115 | 2.156 | 是 |
| f400khz_cu0p010mm_air0p500mm_box30x20mm | 400 | 0.01 | 0.5 | 30×20 | 66314/132375 | 0.553532 | 0.553389 | 0.553461 | 1.106922 | 4.0129 | 1.702721 | 5.316 | 是 |
| f400khz_cu0p010mm_air0p250mm_box30x20mm | 400 | 0.01 | 0.25 | 30×20 | 72564/144733 | 0.553654 | 0.553656 | 0.553655 | 1.107310 | 4.0143 | 1.703119 | 5.916 | 是 |
| f100khz_cu0p025mm_air0p500mm_box30x20mm | 100 | 0.025 | 0.5 | 30×20 | 15442/30628 | 0.265660 | 0.265657 | 0.265658 | 0.531316 | 1.9262 | 0.556024 | 0.813 | 是 |
| f100khz_cu0p015mm_air0p500mm_box30x20mm | 100 | 0.015 | 0.5 | 30×20 | 32600/64944 | 0.265497 | 0.265503 | 0.265500 | 0.531000 | 1.9250 | 0.556193 | 2.007 | 是 |
| f100khz_cu0p010mm_air0p500mm_box30x20mm | 100 | 0.01 | 0.5 | 30×20 | 66314/132375 | 0.265476 | 0.265479 | 0.265477 | 0.530955 | 1.9249 | 0.556302 | 5.316 | 是 |
| f400khz_cu0p010mm_air0p500mm_box60x40mm | 400 | 0.01 | 0.5 | 60×40 | 72827/145260 | 0.555726 | 0.555787 | 0.555757 | 1.111513 | 4.0296 | 1.706712 | 6.265 | 是 |

## 真实求解结果：两箔复 V/I、损耗与门控检查

| run_id | 箔 | 设定 I (A) | I 读回 (A) | V (V) | Z = R + jX (mΩ) | P_block(4) (W) | P_circuit (W) | 电流残差 | 块电流残差 | 单箔功率残差 |
|---|---|---:|---|---|---|---:|---:|---:|---:|---:|
| f400khz_cu0p035mm_air0p500mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000558093 + j0.001698403 | 0.558093 + j(1.698403) | 2.789124e-04 | 2.790464e-04 | 0.00e+00 | 2.21e-10 | 4.80e-04 |
| f400khz_cu0p035mm_air0p500mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000558007 − j0.001697594 | 0.558007 + j(1.697594) | 2.791374e-04 | 2.790033e-04 | 0.00e+00 | 2.59e-10 | 4.80e-04 |
| f400khz_cu0p025mm_air0p500mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000555405 + j0.001700565 | 0.555405 + j(1.700565) | 2.777068e-04 | 2.777026e-04 | 0.00e+00 | 1.00e-10 | 1.52e-05 |
| f400khz_cu0p025mm_air0p500mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000555394 − j0.001700512 | 0.555394 + j(1.700512) | 2.776927e-04 | 2.776969e-04 | 0.00e+00 | 4.36e-11 | 1.52e-05 |
| f400khz_cu0p015mm_air0p500mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000553865 + j0.001702492 | 0.553865 + j(1.702492) | 2.769397e-04 | 2.769325e-04 | 0.00e+00 | 5.35e-11 | 2.60e-05 |
| f400khz_cu0p015mm_air0p500mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000553856 − j0.001701738 | 0.553856 + j(1.701738) | 2.769210e-04 | 2.769282e-04 | 0.00e+00 | 2.47e-11 | 2.60e-05 |
| f400khz_cu0p010mm_air0p500mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000553532 + j0.001703392 | 0.553532 + j(1.703392) | 2.767408e-04 | 2.767662e-04 | 0.00e+00 | 7.74e-12 | 9.21e-05 |
| f400khz_cu0p010mm_air0p500mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000553389 − j0.001702050 | 0.553389 + j(1.702050) | 2.767202e-04 | 2.766947e-04 | 0.00e+00 | 9.06e-12 | 9.21e-05 |
| f400khz_cu0p010mm_air0p250mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000553654 + j0.001703257 | 0.553654 + j(1.703257) | 2.768372e-04 | 2.768269e-04 | 0.00e+00 | 3.77e-11 | 3.73e-05 |
| f400khz_cu0p010mm_air0p250mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000553656 − j0.001702981 | 0.553656 + j(1.702981) | 2.768177e-04 | 2.768280e-04 | 0.00e+00 | 4.06e-11 | 3.73e-05 |
| f100khz_cu0p025mm_air0p500mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000265660 + j0.000556032 | 0.265660 + j(0.556032) | 1.328305e-04 | 1.328299e-04 | 0.00e+00 | 3.03e-11 | 4.42e-06 |
| f100khz_cu0p025mm_air0p500mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000265657 − j0.000556016 | 0.265657 + j(0.556016) | 1.328277e-04 | 1.328283e-04 | 0.00e+00 | 3.50e-11 | 4.42e-06 |
| f100khz_cu0p015mm_air0p500mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000265497 + j0.000556287 | 0.265497 + j(0.556287) | 1.327559e-04 | 1.327485e-04 | 0.00e+00 | 1.73e-11 | 5.57e-05 |
| f100khz_cu0p015mm_air0p500mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000265503 − j0.000556099 | 0.265503 + j(0.556099) | 1.327441e-04 | 1.327515e-04 | 0.00e+00 | 1.27e-11 | 5.57e-05 |
| f100khz_cu0p010mm_air0p500mm_box30x20mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000265476 + j0.000556489 | 0.265476 + j(0.556489) | 1.327414e-04 | 1.327379e-04 | 0.00e+00 | 3.89e-12 | 2.64e-05 |
| f100khz_cu0p010mm_air0p500mm_box30x20mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000265479 − j0.000556115 | 0.265479 + j(0.556115) | 1.327358e-04 | 1.327394e-04 | 0.00e+00 | 1.57e-12 | 2.64e-05 |
| f400khz_cu0p010mm_air0p500mm_box60x40mm | foil_1 | 1 | 1.000000 + j0.000000 | 0.000555726 + j0.001706447 | 0.555726 + j(1.706447) | 2.778732e-04 | 2.778631e-04 | 0.00e+00 | 2.23e-11 | 3.64e-05 |
| f400khz_cu0p010mm_air0p500mm_box60x40mm | foil_2 | -1 | -1.000000 + j0.000000 | -0.000555787 − j0.001706976 | 0.555787 + j(1.706976) | 2.778836e-04 | 2.778937e-04 | 0.00e+00 | 1.83e-11 | 3.64e-05 |

| run_id | P_block 总 (W) | P_circuit 总 (W) | 总功率残差 | 电阻对称残差 | 损耗对称残差 | 总电流 KCL 残差 | 门控阈值（电流/块电流/总功率/单箔功率/对称） | 门控通过 |
|---|---:|---:|---:|---:|---:|---:|---|---|
| f400khz_cu0p035mm_air0p500mm_box30x20mm | 5.580498e-04 | 5.580498e-04 | 4.13e-10 | 1.54e-04 | 8.06e-04 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f400khz_cu0p025mm_air0p500mm_box30x20mm | 5.553995e-04 | 5.553995e-04 | 5.72e-10 | 2.06e-05 | 5.09e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f400khz_cu0p015mm_air0p500mm_box30x20mm | 5.538607e-04 | 5.538607e-04 | 3.94e-11 | 1.55e-05 | 6.75e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f400khz_cu0p010mm_air0p500mm_box30x20mm | 5.534609e-04 | 5.534609e-04 | 3.05e-10 | 2.59e-04 | 7.43e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f400khz_cu0p010mm_air0p250mm_box30x20mm | 5.536549e-04 | 5.536549e-04 | 1.29e-09 | 4.07e-06 | 7.05e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f100khz_cu0p025mm_air0p500mm_box30x20mm | 2.656582e-04 | 2.656582e-04 | 2.90e-10 | 1.20e-05 | 2.08e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f100khz_cu0p015mm_air0p500mm_box30x20mm | 2.654999e-04 | 2.654999e-04 | 7.81e-11 | 2.26e-05 | 8.89e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f100khz_cu0p010mm_air0p500mm_box30x20mm | 2.654773e-04 | 2.654773e-04 | 4.49e-12 | 1.09e-05 | 4.20e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |
| f400khz_cu0p010mm_air0p500mm_box60x40mm | 5.557567e-04 | 5.557567e-04 | 4.77e-10 | 1.10e-04 | 3.75e-05 | 0.00e+00 | 1e-05/1e-05/1e-05/0.0005/0.001 | 是 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（f > 0 为复数相量）；每片 `R_ac = Re(V/I)`、`X = Im(V/I)`；AC 下每片电阻损耗块积分（类型 4）为峰值电流对应时间平均损耗 `0.5·Re(V·I*)`。两片独立电路，串联总 R_ac = 两片 R_ac 之和。

## 铜网格收敛分析（400 kHz 必做；100 kHz 可选）

### 400 kHz

| 粗→细网格 (mm) | 节点 粗→细 | 单元 粗→细 | R_ac 均值 粗→细 (mΩ) | 绝对相对变化 | 有符号变化 | 网格增长 |
|---|---|---|---|---:|---:|:---:|
| 0.035 → 0.025 | 10219 → 15442 | 20182 → 30628 | 0.558050 → 0.555399 | 0.4772% | -0.4772% | 是 |
| 0.025 → 0.015 | 15442 → 32600 | 30628 → 64944 | 0.555399 → 0.553861 | 0.2778% | -0.2778% | 是 |
| 0.015 → 0.01 | 32600 → 66314 | 64944 → 132375 | 0.553861 → 0.553461 | 0.0722% | -0.0722% | 是 |

- 档位：计划 4 档（0.035, 0.025, 0.015, 0.01 mm），记录 4，求解 4，有效 4；全部计划档位有效=`True`
- 网格增长有效性（有效档数 >= 3 且每对相邻档节点、单元均严格增加）：`True`（3/3 对增长）
- 最细两档 0.015 → 0.01 mm：R_ac 均值 0.553861 → 0.553461 mΩ，绝对相对变化 **0.0722%**（有符号 -0.0722%），阈值 1%，达标=`True`；R_ac/R_dc 4.0158 → 4.0129
- **收敛判定：`True`**

### 100 kHz

| 粗→细网格 (mm) | 节点 粗→细 | 单元 粗→细 | R_ac 均值 粗→细 (mΩ) | 绝对相对变化 | 有符号变化 | 网格增长 |
|---|---|---|---|---:|---:|:---:|
| 0.025 → 0.015 | 15442 → 32600 | 30628 → 64944 | 0.265658 → 0.265500 | 0.0596% | -0.0596% | 是 |
| 0.015 → 0.01 | 32600 → 66314 | 64944 → 132375 | 0.265500 → 0.265477 | 0.0085% | -0.0085% | 是 |

- 档位：计划 3 档（0.025, 0.015, 0.01 mm），记录 3，求解 3，有效 3；全部计划档位有效=`True`
- 网格增长有效性（有效档数 >= 3 且每对相邻档节点、单元均严格增加）：`True`（2/2 对增长）
- 最细两档 0.015 → 0.01 mm：R_ac 均值 0.265500 → 0.265477 mΩ，绝对相对变化 **0.0085%**（有符号 -0.0085%），阈值 1%，达标=`True`；R_ac/R_dc 1.9250 → 1.9249
- **收敛判定：`True`**

## 空气网格与空气盒敏感性

- 空气网格（400 kHz，铜 0.01 mm，30×20 mm 空气盒）：基准空气 0.5 mm → 0.553461 mΩ（66314/132375 节点/单元），检查空气 0.25 mm → 0.553655 mΩ（72564/144733 节点/单元）；相对变化 **+0.0351%**（绝对值 0.0351%），阈值 1%，节点增长=`True`，单元增长=`True`，通过=`True`
- 空气盒（400 kHz，铜 0.01 mm，空气 0.5 mm）：30×20 mm → 0.553461 mΩ，60×40 mm → 0.555757 mΩ；相对变化 **+0.4148%**（阈值 2%），通过=`True`
- 只读引用基线：V0.1.5 两档铜网格 0.025 vs 0.015 mm 差 0.2778%（R_ac 均值 0.555399 vs 0.553861 mΩ）；V0.1.5 空气盒 60×40 vs 30×20 mm（0.015 mm 铜）变化 +0.4212%（0.556194 vs 0.553861 mΩ）。

## 与 V0.1.5 的可复现性核对（只读，未修改 v015 产物）

| v015 case | 频率 (kHz) | 铜网格 (mm) | R_ac 均值 v016 (mΩ) | R_ac 均值 v015 (mΩ) | 均值相对差 | 箔 R_ac 最大相对差 | 节点 v016/v015 | 单元 v016/v015 | 网格计数一致 |
|---|---:|---:|---:|---:|---:|---:|---|---|:---:|
| ac_400khz_coarse | 400 | 0.025 | 0.555399 | 0.555399 | +0.000e+00 | 0.000e+00 | 15442/15442 | 30628/30628 | 是 |
| ac_400khz_fine | 400 | 0.015 | 0.553861 | 0.553861 | +0.000e+00 | 0.000e+00 | 32600/32600 | 64944/64944 | 是 |
| ac_100khz_fine | 100 | 0.015 | 0.265500 | 0.265500 | +0.000e+00 | 0.000e+00 | 32600/32600 | 64944/64944 | 是 |

- 重叠档位数 3；最大均值相对差 `0.000e+00`，最大箔相对差 `0.000e+00`，X 均值最大相对差 `0.000e+00`，容差 1e-06；全部网格计数一致=`True`；**通过=`True`**

## 与 Maxwell 3-D 双箔的对比口径（只读，不重评旧结果）

| 频率 (kHz) | v016 最细档 run | 铜网格 (mm) | R_ac/R_dc FEMM | R_ac/R_dc Maxwell | R_ac/R_dc 相对差 | R_ac FEMM 均值 (mΩ) | R_ac Maxwell 每片 (mΩ) | R_ac 相对差 | ≤10% |
|---:|---|---:|---:|---:|---:|---:|---:|---:|:---:|
| 400 | f400khz_cu0p010mm_air0p500mm_box30x20mm | 0.01 | 4.0129 | 4.1829 | -4.06% | 0.553461 | 0.576954 | -4.07% | 是 |
| 100 | f100khz_cu0p010mm_air0p500mm_box30x20mm | 0.01 | 1.9249 | 1.8969 | +1.47% | 0.265477 | 0.261640 | +1.47% | 是 |

- 口径：per-foil R_ac and R_ac/R_dc; two mirror-symmetric foils with equal |I| = 1 A peak and opposite direction; Maxwell total SolidLoss split equally between the two foils; FEMM rho = 1.724e-8 ohm*m (58.0046 MS/m) vs Maxwell sigma = 58 MS/m; analytic R_dc per foil 0.13792 mOhm (FEMM) vs 0.137931 mOhm (Maxwell)。
- 说明：read-only comparison: artifacts/maxwell_v012/maxwell_3d_two_foils.json is not modified and its own recorded status / validator grade is not re-evaluated here；源文件 `artifacts/maxwell_v012/maxwell_3d_two_foils.json`，SHA-256 `b2dadf4af33ccf292623d25622e35c26476d108e2676e353f5d9e09e7a377d6c`。该对比随最细网格档更新，只用于检查 FEMM 2-D 最细档相对 Maxwell 3-D 的偏差量级，不改变 Maxwell 记录的原始状态或验证结论。

## 1-D 参考（仅作合理性参考，不作门控）

| 频率 (kHz) | 最细铜网格 (mm) | FEMM R_ac/R_dc | Dowell m=1 | FEMM vs Dowell | 两面对称平板 | FEMM vs 两面对称 | 夹在 1-D 之间 |
|---:|---:|---:|---:|---:|---:|---:|:---:|
| 400 | 0.01 | 4.0129 | 4.7846 | -16.13% | 2.3553 | +70.38% | 是 |
| 100 | 0.01 | 1.9249 | 2.3553 | -18.28% | 1.1690 | +64.66% | 是 |

1-D 假设无限宽铜箔；5 mm 宽 2-D 铜箔有有限宽边缘电流拥挤，偏离 1-D 属预期，仅作旁证。

## 校验（门控项决定状态；非门控项为可选项被跳过时的说明）

| 检查 | 门控 | 通过 | 数值 | 限值 | 说明 |
|---|---|---|---:|---:|---|
| femm_environment_available | 是 | 是 | — | — | pyfemm/FEMM environment probe reported available before any solve |
| run_f400khz_cu0p035mm_air0p500mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f400khz_cu0p025mm_air0p500mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f400khz_cu0p015mm_air0p500mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f400khz_cu0p010mm_air0p500mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f400khz_cu0p010mm_air0p250mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f100khz_cu0p025mm_air0p500mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f100khz_cu0p015mm_air0p500mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f100khz_cu0p010mm_air0p500mm_box30x20mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| run_f400khz_cu0p010mm_air0p500mm_box60x40mm_solved_and_passed | 是 | 是 | — | — | solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc) |
| copper_400khz_levels_valid | 是 | 是 | 4/4 valid, 4 recorded | >= 3 valid and all planned | all planned copper levels recorded, solved and passed per-run gating checks |
| copper_400khz_mesh_refinement_effective | 是 | 是 | 3/3 pairs grown | >= 3 valid levels, nodes & elements strictly increase | mesh refinement effectiveness: node and element counts strictly increase for every adjacent coarse->fine level |
| copper_400khz_finest_two_within_threshold | 是 | 是 | 0.000722337 | 0.01 | \|R_ac_mean(finest) - R_ac_mean(second_finest)\| / R_ac_mean(finest) <= pre-registered threshold |
| copper_100khz_levels_valid | 是 | 是 | 3/3 valid, 3 recorded | >= 3 valid and all planned | all planned copper levels recorded, solved and passed per-run gating checks |
| copper_100khz_mesh_refinement_effective | 是 | 是 | 2/2 pairs grown | >= 3 valid levels, nodes & elements strictly increase | mesh refinement effectiveness: node and element counts strictly increase for every adjacent coarse->fine level |
| copper_100khz_finest_two_within_threshold | 是 | 是 | 8.54211e-05 | 0.01 | \|R_ac_mean(finest) - R_ac_mean(second_finest)\| / R_ac_mean(finest) <= pre-registered threshold |
| air_mesh_sensitivity_within_threshold | 是 | 是 | 0.000350501 | 0.01 | \|R_ac(air 0.25 mm) - R_ac(air 0.5 mm)\| / R_ac(air 0.5 mm) at 0.01 mm copper, 400 kHz, 30 x 20 mm box |
| wide_box_sensitivity_within_threshold | 是 | 是 | 0.00414808 | 0.02 | \|R_ac(60 x 40 mm box) - R_ac(30 x 20 mm box)\| / R_ac(30 x 20 mm box) at finest 400 kHz copper mesh |
| reproducibility_vs_v015_passed | 是 | 是 | 0 | 1e-06 | overlapping (frequency, copper mesh, air 0.50 mm, 30 x 20 mm box) levels match V0.1.5 node/element counts and R_ac within tolerance; v015 artifact read-only |
| raw_cleanup_complete | 是 | 是 | — | — | every staged raw .fem/.ans hashed, size-recorded and deleted; run dir and temp root confirmed absent |

## 原始文件与清理清单

- 暂存目录：`D:\Temp\19863\opencode\femm_ac_two_foil_conv_tmp`；运行子目录 `D:\Temp\19863\opencode\femm_ac_two_foil_conv_tmp\run_457hn8hz`；运行前已有条目：[]
- 共 18 个文件 / **58313602 字节**；全部删除：`True`；运行子目录清理后仍存在：`False`；暂存根目录已移除：`True`；暂存根目录清理后仍存在：`False`；清理完成：`True`；状态：`deleted_after_hash_manifest`

| 文件 | 字节 | SHA-256 | 已删除 |
|---|---:|---|---|
| f100khz_cu0p010mm_air0p500mm_box30x20mm.ans | 10118503 | `fb7349b61126dd72921d29c799a9e2606e88196d6c18a3db998067473a7b7f08` | 是 |
| f100khz_cu0p010mm_air0p500mm_box30x20mm.fem | 2329 | `96d3d42f3f0ec859648f190aafdd63477a68a9abdd592718e3a7df433040a762` | 是 |
| f100khz_cu0p015mm_air0p500mm_box30x20mm.ans | 4925571 | `ddce745f2813616fd1edb8061e6ce3bd25714a75f0b39b3935c4af8371d215f8` | 是 |
| f100khz_cu0p015mm_air0p500mm_box30x20mm.fem | 2361 | `afa20e72bcbf5466fd0ab7a7e924a2216c5f5bb3efa0ab3656e877a47ee3725a` | 是 |
| f100khz_cu0p025mm_air0p500mm_box30x20mm.ans | 2283871 | `58619c1cf18ef1aac4eba11f2be07298948085c0f901d9e181231374ece992b9` | 是 |
| f100khz_cu0p025mm_air0p500mm_box30x20mm.fem | 2361 | `b13d75213308df201f9ab241a9d5d131414e19605211a40eb1f938deaf6ffd4f` | 是 |
| f400khz_cu0p010mm_air0p250mm_box30x20mm.ans | 11059824 | `9cae2793d34ebc64b93274749215b387115ec1ef11809ed9c1323e7e4b21392b` | 是 |
| f400khz_cu0p010mm_air0p250mm_box30x20mm.fem | 2330 | `aa129262d0c48024b96974de962d16b8cef3394bab6a9c02b2aebb84b695b1f3` | 是 |
| f400khz_cu0p010mm_air0p500mm_box30x20mm.ans | 10118560 | `7483f71b4e581481d5f78f4a4eb6b1b9117a10f80711e7e86441988718b8613e` | 是 |
| f400khz_cu0p010mm_air0p500mm_box30x20mm.fem | 2329 | `033974063834b62763277ddd71f94ebbdfe24f824f3665a74b3432750a320767` | 是 |
| f400khz_cu0p010mm_air0p500mm_box60x40mm.ans | 11096922 | `cc9a6c6f31dbf2b3e56b4eac5ae03cda3f5f6656286f19444abe20c6054528d9` | 是 |
| f400khz_cu0p010mm_air0p500mm_box60x40mm.fem | 2329 | `bb76bd983868d9007d2e40e4a1903739c0f2aa0951c3c62d85aee2121ec6c4f1` | 是 |
| f400khz_cu0p015mm_air0p500mm_box30x20mm.ans | 4925650 | `2844558eba59659bfb951168a50018978e210fb89fd1f742e4e3e3f97617b8fd` | 是 |
| f400khz_cu0p015mm_air0p500mm_box30x20mm.fem | 2361 | `c48b394cfc587d3efbfe1885fc3e6ec129e6725fbd84b3b315c58ca8327ac3f8` | 是 |
| f400khz_cu0p025mm_air0p500mm_box30x20mm.ans | 2283867 | `8e4484fcf053764d0e7e4233a5afda21bc1f0c91edf0ded368bfa8489a56b007` | 是 |
| f400khz_cu0p025mm_air0p500mm_box30x20mm.fem | 2361 | `105626b41f35af58daba74908e786213fe95d044d7e83776e37aa625bbcb7311` | 是 |
| f400khz_cu0p035mm_air0p500mm_box30x20mm.ans | 1479712 | `8e9a42796342e3d86ca5de2d669aca2dc839e31c8aeaf0b480c2f643eaaf2162` | 是 |
| f400khz_cu0p035mm_air0p500mm_box30x20mm.fem | 2361 | `4d7c829015ae1191a425e2526f9e9d88e3f05b5fcbf8c5d9f4eaa1628f1e3480` | 是 |

## 只读源产物哈希（运行前后）

- `v015_two_foil_json` (`artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json`): exists=`True`，unchanged=`True`，sha256=`55a31500be7fa3d73dd43ac30420910467a2811db7e96b4eda9e636fcccc4450` → `55a31500be7fa3d73dd43ac30420910467a2811db7e96b4eda9e636fcccc4450`
- `v015_two_foil_md` (`artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.md`): exists=`True`，unchanged=`True`，sha256=`376dc273419b0096811483debc18da8d1b59b58cdb62234971ae48aed83a19d2` → `376dc273419b0096811483debc18da8d1b59b58cdb62234971ae48aed83a19d2`
- `maxwell_two_foils_json` (`artifacts/maxwell_v012/maxwell_3d_two_foils.json`): exists=`True`，unchanged=`True`，sha256=`b2dadf4af33ccf292623d25622e35c26476d108e2676e353f5d9e09e7a377d6c` → `b2dadf4af33ccf292623d25622e35c26476d108e2676e353f5d9e09e7a377d6c`

## 局限与边界

- L2 FEMM 2-D planar time-harmonic research probe of two 5 x 0.5 mm foils (depth 0.02 m); no 3-D end faces, terminals, leads, vias, magnetic core or thermal model. Not a production AC adapter, not surrogate training data, not a re-grading of the Maxwell 3-D record; hardware remains NOT_RELEASED.
- Copper-mesh convergence series refine only the copper block maximum element size (0.035 / 0.025 / 0.015 / 0.01 mm at 400 kHz; 0.025 / 0.015 / 0.01 mm at 100 kHz) with FEMM automesh=0; node/element growth is not a uniform h-refinement ratio and no Richardson extrapolation / GCI is computed.
- Convergence threshold 1.00% on |R_ac_mean(finest) - R_ac_mean(second_finest)| / R_ac_mean(finest) is a pre-registered practical criterion of this study, not a universal FEMM accuracy guarantee; a flat finest-two pair does not prove the exact continuum value.
- Air-mesh sensitivity is a single check at 400 kHz on the 0.010 mm copper mesh (0.50 vs 0.25 mm air mesh, baseline 30 x 20 mm box); it does not cover other frequencies/geometries.
- Wider-box re-check (60 x 40 mm vs 30 x 20 mm, same A = 0 boundary) is run at the finest 400 kHz copper mesh only and is informational (V0.1.5 threshold 2%); it does not establish convergence to infinite free space.
- The 20 mm depth matches the Maxwell foil length; in the 2-D planar formulation R_ac/R_dc is depth invariant, and V0.1.5 verified 20 mm vs 1.0 m linear scaling exactly (see two_foil_proximity_v015.json); no depth case is re-solved here.
- Per-foil FEMM block-integral loss (type 4) versus 0.5*Re(V I*) keeps the same mesh-asymmetry residual as V0.1.5; pair-total power identity is gated at 1e-5 and per-foil identity at 5e-4, mirror symmetry at 1e-3.
- The 100 kHz copper series is an optional time-permitting extension (3 levels); if skipped under the time budget the study is PARTIAL and no 100 kHz convergence claim is made.
- 1-D Dowell m=1 and two-sided slab values are plausibility references for infinite-width foils only; the 5 mm wide 2-D foils carry finite-width edge crowding, so deviation from 1-D is expected and not gated.
- R_dc is the analytic 0 Hz value rho*depth/(w*t) with rho = 1.724e-8 ohm*m fixed at the 20 degC copper constant; no separate 0 Hz anchor is re-solved per level (V0.1.5 solved one and matched analytic to 2e-15).
- Raw .fem/.ans files were SHA-256 hashed, size-recorded and deleted; re-inspection requires re-running this script.
