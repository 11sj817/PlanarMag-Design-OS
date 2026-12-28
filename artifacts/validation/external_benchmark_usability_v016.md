# 外部平面磁件参考可用性 / 可计算性评估（V0.1.6）

> 评估对象：`datasets/external/planar3d_benchmarks_v015.json`（只读；SHA-256 `1f44ebd08c3238b07c2142ce13da2088bf6b3d466ea225aa6fe2384d548705a7`，与固定值一致：True）
> 生成脚本：`scripts/analyze_external_benchmarks_v016.py`；机器可读结果：`artifacts/validation/external_benchmark_usability_v016.json`
> 所有外部记录保持 `UNVERIFIED_EXTERNAL_REFERENCE`；硬件 `NOT_RELEASED`。本评估不运行任何求解器、不联网、不修改输入；近似重算不是验证。

## 0. 结论速览

- **7 个 dataset / 114 条 case**：`L0_EXACT_RECOMPUTED` 3、`L0_APPROX_RECOMPUTED_RDC` 17、`NOT_COMPUTABLE_WITH_CURRENT_L0` 91、`INPUT_ONLY_NO_REFERENCE_RESULT` 3。
- **可复算 20/114**，且全部只是 L0 公式层面的核对或一阶近似，不是对外部数据的验证：
  - 精确（3 条 P55，无量纲 F_R）：`eddy.slab_ac_resistance_factor(h/2, f, rho)` 由已发布 Δ 重建厚度，4 个 Δ 点最大相对差 2.217e-16；`dowell_foil_factor(h, f, m=1)` 与已存单面 Dowell 值最大相对差 3.255e-16。仅解析恒等式。
  - 近似（17 条，均为走线 R_dc）：16 条 JLC PCB 8 层平面螺旋用理想均匀节距螺旋长度 + `foil_dc_resistance` 重算，vs JLC 上游解析预测 mean abs 1.69% / max abs 5.36%（kicad_jlcpcb8l__L_circle_lowDCR_25x25mm_N10）；vs FastHenry R_dc（含过孔）mean abs 1.78% / max abs 8.62%（kicad_jlcpcb8l__L_circle_lowDCR_12.5x12.5mm_N4）。
  - 近似（1 条 P67 R_dc）：理想单层方形螺旋 L=2.040 m → R_dc=0.25616 Ω，vs 实测转述 0.25 Ω +2.4650%，vs FastHenry 0.256082 Ω +0.031%。
- **不可独立重算**：过孔桶阻（缺成品孔径/有效桶长，上游记录 `R_dc+via−R_dc` 恒为 1×via R，但布局写 9 孔/7 串联）、3-D 电感、3-D/地平面/共面 AC 电阻、Litz 多股、FBW 损耗、PyETK 输入配置。
- **FBW-open（48 条）**：`.tab` 确认为第三方 ANSYS Maxwell SolidLoss 扫频输出（1–6 oz × 143 频点，0.2–10000 kHz，各 858 行）；缺维度/叠层/几何/激励/网格，**仅可作外部趋势参考**，不能直接对比 PM-DOS 3-D 或复现为 L3 验证。
- **litzgen（5 条）**：4 层 4×4 股 PCB Litz、944 个微过孔，6.78 MHz 实测/HFSS 为二手转述 + 第三方模型值；超出 L0/L1 能力，仅外部参照。
- **PyETK（4 条）**：3 个 Maxwell 3-D 输入配置 + 1 个未注明单位的 EI 绕组体积单测断言，**无任何求解结果**；仅可作未来输入模板/待确认单位的几何 sanity。
- **对 PM-DOS 当前能力**：L0 R_dc 只有近似对照（弱）；L1 Dowell 有解析恒等核对但无多层外部真值验证；L2 2D DC 过孔拥挤、L2 AC 单箔、L3 Maxwell 3D 均无同几何可复现验证数据（见 §7）。

## 1. 校验与分类口径

- 主清单 SHA-256 校验通过；共校验并读取 4 个本地辅助文件（对 `local_files` 中登记的字节数与 SHA-256 逐一核对）：
  - `planar3d/sources/FBW-open/data_README.md`（3808 B，`2a5913d6e3f8aa43c6b5f05eb48b5029e6219b483a0ce19b5bd167a9b4ccb298`）
  - `planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab`（30368 B，`28bda646353182b808053436adf2d4efd58626f233f46921172360e786c080f5`）
  - `planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab`（30388 B，`81b4cdeeafb10fae83f9f853d19bee8b9f337dab046359a39e68a5c6f3cabb0e`）
  - `planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json`（104366 B，`f9773bdc607a016154f5858726085720d7749cc488f4bf7cc5c3b8cb553a6f21`）
- 主清单登记 18 个本地文件、合计 307353 B；其余文件本评估未读取。
- 输入完备性字段：`geometry`、`material`、`frequency`、`current`、`turns`、`length`、`temperature`、`reference_result`；取值 `COMPLETE / PARTIAL / MISSING / NOT_REQUIRED`（后者表示该参考量/所尝试重算不需要该项）。
- 每条 case 的分类：
  - `L0_EXACT_RECOMPUTED`：closed-form L0 identity reproduced independently (dimensionless factor only; not validation)
  - `L0_APPROX_RECOMPUTED_RDC`：approximate idealised L0 R_dc recomputed from stated geometry (not validation; partial quantity only)
  - `NOT_COMPUTABLE_WITH_CURRENT_L0`：reference value exists but inputs are missing or the quantity/geometry is outside current L0 scope
  - `INPUT_ONLY_NO_REFERENCE_RESULT`：solver input configuration only; no reference result to compare against

## 2. 分类总表

| dataset | cases | exact | approx | not_computable | input_only | primary usability |
|---|---|---|---|---|---|---|
| `kicad_pcb_magnetics_jlcpcb_8l_fasthenry` | 16 | 0 | 16 | 0 | 0 | `PARTIAL_L0_APPROX_RDC_PLUS_FUTURE_3D_PEEC_REFERENCE` |
| `kicad_pcb_magnetics_p66_p70_mhz_validation` | 35 | 3 | 1 | 31 | 0 | `MIXED_EXACT_L0_FACTOR_PLUS_APPROX_RDC_PLUS_SECONDARY_TREND_REFERENCE` |
| `kicad_pcb_magnetics_published_benchmarks` | 6 | 0 | 0 | 6 | 0 | `EXTERNAL_TREND_AND_SYSTEM_LEVEL_REFERENCE_ONLY` |
| `fbw_open_ansys_fr_vs_freq_fbw` | 24 | 0 | 0 | 24 | 0 | `EXTERNAL_TREND_REFERENCE_ONLY_ANSYS_SOLIDLOSS_SWEEP` |
| `fbw_open_ansys_fr_vs_freq_int` | 24 | 0 | 0 | 24 | 0 | `EXTERNAL_TREND_REFERENCE_ONLY_ANSYS_SOLIDLOSS_SWEEP` |
| `litzgen_paper_coil_validation` | 5 | 0 | 0 | 5 | 0 | `EXTERNAL_SECONDARY_REFERENCE_ONLY_MULTISTRAND_PCB_LITZ` |
| `ansys_pyetk_planar_configs` | 4 | 0 | 0 | 1 | 3 | `SOLVER_INPUT_TEMPLATE_ONLY_NO_REFERENCE_RESULT` |

各 dataset 的用途与缺输入（详见 JSON `datasets[]`）：
- **`kicad_pcb_magnetics_jlcpcb_8l_fasthenry`**（16 条）— 可用于：`L0_RDC_APPROX_CHECK`, `FUTURE_3D_PEEC_CROSSCHECK_REFERENCE`, `EXTERNAL_TREND_REFERENCE_ONLY`；不可用于：`TRAINING_DATA_OR_SURROGATE_TARGET`, `L2_DC_SURROGATE_DATASET`, `L3_MAXWELL_VALIDATION`, `HARDWARE_FABRICATION_OR_RELEASE`, `L0_OR_L1_AC_LOSS_VALIDATION`, `L0_INDUCTANCE_VALIDATION`, `VIA_BARREL_RECOMPUTE`, `FEM_VALIDATION`。
  - 缺/限制：via finished diameter, effective barrel length and via count on the DC path (only 25 um plating and a single-via reference R are given)
  - 缺/限制：exact upstream spiral layout / inner-window convention / leads / layer transitions / corner geometry (manifest gives shape, outer size, turns, w, s, layers)
  - 缺/限制：dielectric gaps conflict between README (180/120/260/120/260/120/180 um) and results.json meta (130/260/130/260/130/260/130 um)
- **`kicad_pcb_magnetics_p66_p70_mhz_validation`**（35 条）— 可用于：`L0_SYMMETRIC_SLAB_FACTOR_EXACT_CHECK`, `L1_DOWELL_M1_FACTOR_EXACT_CHECK`, `L0_RDC_APPROX_CHECK`, `EXTERNAL_TREND_REFERENCE_ONLY`；不可用于：`TRAINING_DATA_OR_SURROGATE_TARGET`, `L2_DC_SURROGATE_DATASET`, `L3_MAXWELL_VALIDATION`, `HARDWARE_FABRICATION_OR_RELEASE`, `L0_3D_INDUCTANCE_VALIDATION`, `L0_OR_L1_WIDE_TRACE_AC_VALIDATION`, `EXPERIMENTAL_VALIDATION`。
  - 缺/限制：P67/P69/P70/P66/P68 rows are secondary paper transcriptions or repo FastHenry 3.0.1 runs (originals not re-read; paper Cu thickness/rho/temperature often absent)
  - 缺/限制：P69 S1-S5 give d1,d2,N,w,s only (no Cu thickness, stackup, temperature, current); P70/P66/P68 give no conductor geometry at all
  - 缺/限制：P64 has turns and stored ratios only; foil widths, thicknesses and layer currents needed by the L1 sequence model are not in the manifest
- **`kicad_pcb_magnetics_published_benchmarks`**（6 条）— 可用于：`EXTERNAL_TREND_REFERENCE_ONLY`, `EXTERNAL_SYSTEM_LEVEL_REFERENCE_ONLY`；不可用于：`TRAINING_DATA_OR_SURROGATE_TARGET`, `L2_DC_SURROGATE_DATASET`, `L3_MAXWELL_VALIDATION`, `HARDWARE_FABRICATION_OR_RELEASE`, `L0_OR_L1_POINTWISE_VALIDATION`, `EXPERIMENTAL_VALIDATION`。
  - 缺/限制：EPC9149/EPC9174: vendor-document secondary estimates excluding proximity/fringing loss; no winding width/length/turns layering, Cu rho/temp or core loss data
  - 缺/限制：Ouyang 2012: secondary 50 kHz impedance-analyzer values; winding sequence and 8:4 turns given but not conductor widths/lengths, primary Cu thickness, temperature or current
  - 缺/限制：spiral2l_20mm_5mhz: secondary FastHenry 3.0.1 values; spiral shape/convention, via plating/barrel length and exact stackup order are not recorded
- **`fbw_open_ansys_fr_vs_freq_fbw`**（24 条）— 可用于：`EXTERNAL_TREND_REFERENCE_ONLY`；不可用于：`TRAINING_DATA_OR_SURROGATE_TARGET`, `L2_DC_SURROGATE_DATASET`, `L3_MAXWELL_VALIDATION`, `HARDWARE_FABRICATION_OR_RELEASE`, `DIRECT_COMPARISON_WITH_PM_DOS_3D`, `REPRODUCTION_AS_L3_VALIDATION`, `POINTWISE_LOSS_OR_RAC_COMPARISON`。
  - 缺/限制：solver dimensionality and type (2-D/3-D, planar/axisymmetric, eddy-current setup) not documented in data/README.md
  - 缺/限制：winding geometry: conductor width/thickness/length, number of layers and turns, stackup and dielectric thicknesses absent
  - 缺/限制：excitation: current/voltage amplitude, waveform, terminals and boundary conditions absent
  - 缺/限制：mesh/adaptive passes/convergence and material temperature/conductivity absent
  - 缺/限制：only copper weight (integer oz 1-6), frequency (0.2-10000 kHz) and solid_loss_w [W] are provided; loss normalisation is Fr = P(f)/P(first point) in the upstream figure script
- **`fbw_open_ansys_fr_vs_freq_int`**（24 条）— 可用于：`EXTERNAL_TREND_REFERENCE_ONLY`；不可用于：`TRAINING_DATA_OR_SURROGATE_TARGET`, `L2_DC_SURROGATE_DATASET`, `L3_MAXWELL_VALIDATION`, `HARDWARE_FABRICATION_OR_RELEASE`, `DIRECT_COMPARISON_WITH_PM_DOS_3D`, `REPRODUCTION_AS_L3_VALIDATION`, `POINTWISE_LOSS_OR_RAC_COMPARISON`。
  - 缺/限制：solver dimensionality and type (2-D/3-D, planar/axisymmetric, eddy-current setup) not documented in data/README.md
  - 缺/限制：winding geometry: conductor width/thickness/length, number of layers and turns, stackup and dielectric thicknesses absent
  - 缺/限制：excitation: current/voltage amplitude, waveform, terminals and boundary conditions absent
  - 缺/限制：mesh/adaptive passes/convergence and material temperature/conductivity absent
  - 缺/限制：only copper weight (integer oz 1-6), frequency (0.2-10000 kHz) and solid_loss_w [W] are provided; loss normalisation is Fr = P(f)/P(first point) in the upstream figure script
- **`litzgen_paper_coil_validation`**（5 条）— 可用于：`EXTERNAL_SECONDARY_REFERENCE_ONLY`；不可用于：`TRAINING_DATA_OR_SURROGATE_TARGET`, `L2_DC_SURROGATE_DATASET`, `L3_MAXWELL_VALIDATION`, `HARDWARE_FABRICATION_OR_RELEASE`, `L0_OR_L1_FOIL_COUPON_VALIDATION`, `FEMM_2D_SINGLE_FOIL_COMPARISON`, `PRIMARY_MEASUREMENT_EVIDENCE`。
  - 缺/限制：values are secondary citations of Kale & Wicht (WPTCE 2026) via LitzGen docs; paper not re-read and raw measurement/HFSS files not present
  - 缺/限制：copper temperature/resistivity, current level, and full 4x4 strand routing / 944-via layout are not in the manifest; turn_gap is null
  - 缺/限制：third-party LitzGen model couples 3-D PEEC with axisymmetric eddy current and a skin-corrected via barrel model; not reproducible with L0/L1
- **`ansys_pyetk_planar_configs`**（4 条）— 可用于：`FUTURE_MAXWELL3D_INPUT_TEMPLATE_REFERENCE`, `GEOMETRY_SANITY_REFERENCE_AFTER_UNIT_CONFIRMATION_ONLY`；不可用于：`TRAINING_DATA_OR_SURROGATE_TARGET`, `L2_DC_SURROGATE_DATASET`, `L3_MAXWELL_VALIDATION`, `HARDWARE_FABRICATION_OR_RELEASE`, `ANY_MODEL_VALIDATION_OR_CALIBRATION`, `L0_OR_L1_LOSS_COMPARISON`。
  - 缺/限制：no solved fields, losses, inductance, impedance or temperature rise are shipped in the repository fixtures
  - 缺/限制：units (mm, Hz, S/m) follow PyETK conventions but are not restated inside the JSON fields; running requires Ansys AEDT/PyETK
  - 缺/限制：expected winding volume 28.413999191615822 has no stated unit (likely mm^3) and PM-DOS has no equivalent winding-volume formula

## 3. 可复算 case 与误差（近似，不是验证）

### 3.1 精确 L0 公式核对：P55 对称双面 1-D（m=0.5）

公式：`Delta = h/delta`；对称双面 `F_R = Re[(z/2)·coth(z/2)]`，`z=(1+j)Delta`，与 `eddy.slab_ac_resistance_factor(h/2, f, rho)` 恒等；单面 Dowell m=1 用 `dowell_foil_factor(h, f, 1, rho)`。h 由清单 context 的 `delta_ratio` × `skin_depth(f, rho)` 重建，`rho` 仅用于重建 h 并在 F_R 中消去。

| f | Delta | F_R sym L0 | F_R exact stored | rel diff | Dowell m=1 L0 | Dowell m=1 stored | rel diff |
|---|---|---|---|---|---|---|---|
| 0.5 MHz | 0.741748 | 1.001680502 | 1.001680502 | -2.22e-16 | 1.026600920 | 1.026600920 | -2.16e-16 |
| 1 MHz | 1.048989 | 1.006707520 | 1.006707520 | 0.00e+00 | 1.102899288 | 1.102899288 | -2.01e-16 |
| 2 MHz | 1.483495 | 1.026600920 | 1.026600920 | -2.16e-16 | 1.364212352 | 1.364212352 | 3.26e-16 |
| 5 MHz | 2.345612 | 1.156921109 | 1.156921109 | -1.92e-16 | 2.301292268 | 2.301292268 | 0.00e+00 |

- 4 个 Δ 点（0.5/1/2/5 MHz）最大相对差均为机器精度量级；3 条 P55 case（1 MHz、5 MHz、2 MHz 中心层参考）的 `reference_value` 与重算一致。
- 2 MHz 的 `P55_PSP_Sec_FR_2MHz` 的 `reference_value` 是对称双面精确值 1.02660（已复现），但仓库 P-S-P 层序模型值 1.02072 是另一个模型，本单层 1-D 核对**不**复现它（需要层序/电流输入，清单未给）。
- 这是解析恒等式核对，不是实验/求解器验证；无量纲 F_R 可算，但缺厚度/宽度/长度/电流，不能算绝对 R_ac 或损耗。

### 3.2 JLC PCB 8 层 2 oz 平面螺旋走线 R_dc 近似（16 条）

公式（P = w+s；`rho(T)` 与 `foil_dc_resistance` 均调用 `planarmag.analytical.conductor`）：
- 矩形/方形（外边长 S）：`L_layer = 4·N·[S − w − P·(N−1)]`
- 圆形（外径 D）：`L_layer = π·N·[D − w − P·(N−1)]`
- `R_dc,trace = rho(20 °C) · 8 · L_layer / (w · 70 µm)`

假设：理想均匀节距平面螺旋，8 层相同且串联；**不含**引出线、层间过渡/过孔、拐角蚀刻、内窗偏置、趋肤/邻近效应。上游 `R_dc_pred_mohm` 仅走线；FastHenry `R_dc_fh_mohm` 含过孔（占比 ≤0.5%）。

| case | shape | size mm | N/layer | L_total m | R_L0 mΩ | R_pred mΩ | err vs pred % | R_FH mΩ | err vs FH % |
|---|---|---|---|---|---|---|---|---|---|
| `L_rect_maxL_12.5x12.5mm_N11` | rect | 12.5 | 11 | 2.9216 | 3597.95 | 3569.38 | +0.80 | 3593.99 | +0.11 |
| `L_rect_lowDCR_12.5x12.5mm_N4` | rect | 12.5 | 4 | 1.1228 | 353.64 | 339.15 | +4.27 | 351.92 | +0.49 |
| `L_circle_maxL_12.5x12.5mm_N10` | circle | 12.5 | 10 | 2.0961 | 2581.31 | 2640.36 | -2.24 | 2662.92 | -3.06 |
| `L_circle_lowDCR_12.5x12.5mm_N4` | circle | 12.5 | 4 | 0.8344 | 236.22 | 246.36 | -4.11 | 258.50 | -8.62 |
| `L_rect_maxL_25x25mm_N27` | rect | 25 | 27 | 12.4416 | 15321.83 | 15360.75 | -0.25 | 15383.90 | -0.40 |
| `L_rect_lowDCR_25x25mm_N9` | rect | 25 | 9 | 4.7693 | 1545.62 | 1531.08 | +0.95 | 1548.79 | -0.20 |
| `L_circle_maxL_25x25mm_N24` | circle | 25 | 24 | 8.8548 | 10904.65 | 11148.42 | -2.19 | 11171.50 | -2.39 |
| `L_circle_lowDCR_25x25mm_N10` | circle | 25 | 10 | 3.6015 | 1042.37 | 1101.35 | -5.36 | 1112.42 | -6.30 |
| `L_rect_maxL_50x50mm_N58` | rect | 50 | 58 | 50.1120 | 61712.93 | 61871.05 | -0.26 | 61895.20 | -0.29 |
| `L_rect_lowDCR_50x50mm_N19` | rect | 50 | 19 | 19.2584 | 6120.44 | 6111.29 | +0.15 | 6137.66 | -0.28 |
| `L_circle_maxL_50x50mm_N53` | circle | 50 | 53 | 35.8584 | 44159.61 | 44793.13 | -1.41 | 44759.60 | -1.34 |
| `L_circle_lowDCR_50x50mm_N19` | circle | 50 | 19 | 14.4641 | 4398.17 | 4501.72 | -2.30 | 4523.78 | -2.78 |
| `L_rect_maxL_100x100mm_N118` | rect | 100 | 118 | 200.1280 | 246457.63 | 246822.65 | -0.15 | 246857.00 | -0.16 |
| `L_rect_lowDCR_100x100mm_N46` | rect | 100 | 46 | 79.6470 | 24460.16 | 24537.83 | -0.32 | 24555.90 | -0.39 |
| `L_circle_maxL_100x100mm_N106` | circle | 100 | 106 | 142.7942 | 175851.04 | 177101.23 | -0.71 | 176200.00 | -0.20 |
| `L_circle_lowDCR_100x100mm_N41` | circle | 100 | 41 | 58.2128 | 17337.13 | 17602.35 | -1.51 | 17607.30 | -1.53 |

- vs 上游解析预测：mean signed -0.91%，mean abs 1.69%，max abs 5.36%（`kicad_jlcpcb8l__L_circle_lowDCR_25x25mm_N10`）。
- vs FastHenry R_dc：mean signed -1.71%，mean abs 1.78%，max abs 8.62%（`kicad_jlcpcb8l__L_circle_lowDCR_12.5x12.5mm_N4`）；圆形的低匝数 lowDCR case 偏差最大（圆形理想长度假设偏短）。
  - rect（8 条）：vs pred mean abs 0.89% / max 4.27%；vs FH mean abs 0.29% / max 0.49%。
  - circle（8 条）：vs pred mean abs 2.48% / max 5.36%；vs FH mean abs 3.28% / max 8.62%。
- **过孔桶阻不可独立重算**：仅有 25 µm 孔铜与单孔参考值 1.2090443739536707 mΩ；缺成品孔径、有效桶长；上游 layout metadata 记 `n_vias=[9]`、`via_barrels_in_series=[7]`，但存储的 `R_dc_pred_plus_vias − R_dc_pred` 恒为 1.000000× via_barrel_R。
- 3 条大圆形 case（50/100 mm maxL、100 mm lowDCR）上游未给 AC 结果（manifest 中为 null）；本评估不计算 L 与 R_ac（`NOT_COMPUTABLE_WITH_CURRENT_L0`）。
- 误差是理想几何近似的残差，不是验证分数；上游自身的解析模型 vs FastHenry R_dc 平均绝对误差 0.80%（README 汇总），本近似误差更大属预期。

### 3.3 P67 单层方形螺旋 R_dc 近似（1 条，二手转述）

- 几何来自清单 dataset caveat（1 层、17 匝方形螺旋、51 mm OD、1 mm 线宽、0.25 mm 间距、140 µm Cu；upstream_notes 标 25 °C IEC 60028 Cu）。
- 理想中心线 L = 2.0400 m；rho(25 °C) = 1.75797856e-08 Ω·m；R_dc = 0.256163 Ω。
- vs 实测转述 0.25 Ω：+2.47%；vs FastHenry 0.256082 Ω：+0.031%；vs 仓库解析 0.2560841097140625 Ω：+0.031%。
- 说明：R_dc 不受地平面/趋肤效应影响，单层理想方形螺旋近似在此足够；但该行是论文 VNA 表格的二手转述，未读原论文，且 +2.47% 只是近似残差，不是验证结论。

### 3.4 明确不计算的几何歧义示例：2 层 20 mm 5 匝螺旋（`spiral2l_20mm_5mhz`）

- 状态 `NOT_COMPUTABLE_WITH_CURRENT_L0`：清单未记螺旋形状（方形或圆形）及层间端接约定，不能选唯一诚实的 L0 值。
- 仅作敏感性展示（2 oz=70 µm、25 °C、2 层）：方形约定 0.26453 Ω（+0.20% vs 参考 0.264 Ω）；圆形约定 0.20776 Ω（-21.30%）。
- 绝不能让“方形恰好接近参考值”反过来作为选择几何约定的依据。

## 4. FBW-open 专项结论（48 条 + 2 个原始 `.tab`）

确认依据：`planar3d/sources/FBW-open/data_README.md`（已校验哈希）写明 `ansys_` 前缀 = ANSYS Maxwell / Simplorer FEA simulations，并称 `ansys_fr_vs_freq_fbw.tab` / `ansys_fr_vs_freq_int.tab` 为 FBW / INT winding AC loss vs frequency + copper thickness；`.tab` 表头逐字为 `"oz []"  "Freq [kHz]"  "SolidLoss [W]"`。两文件均独立解析并与清单 24 个选取点逐行核对一致。

| dataset | rows | oz | pts/oz | freq kHz | SolidLoss W range | selected rows verified | cases |
|---|---|---|---|---|---|---|---|
| `fbw_open_ansys_fr_vs_freq_fbw` | 858 | 1–6 | 143 | 0.2–10000 | 1.0680–6.7212 | 24 | 24 |
| `fbw_open_ansys_fr_vs_freq_int` | 858 | 1–6 | 143 | 0.2–10000 | 1.1665–10.0344 | 24 | 24 |

各铜重首频点（0.2 kHz）损耗、所选频点归一化 `Fr = P(f)/P(首点)` 与 min/max：

| FBW oz | P(0.2 kHz) W | Fr@0.2 kHz | Fr@100.237 kHz | Fr@1000 kHz | Fr@10000 kHz | min W | max W @ kHz |
|---|---|---|---|---|---|---|---|
| 1 | 6.370358 | 1.0000 | 0.9994 | 1.0006 | 1.0551 | 6.366367 | 6.721232 @ 10000 kHz |
| 2 | 3.197604 | 1.0000 | 0.9996 | 1.0098 | 1.4857 | 3.195560 | 4.750769 @ 10000 kHz |
| 3 | 2.134532 | 1.0000 | 1.0000 | 1.0450 | 2.3108 | 2.133138 | 4.932488 @ 10000 kHz |
| 4 | 1.601963 | 1.0000 | 1.0011 | 1.1227 | 3.1661 | 1.600894 | 5.071923 @ 10000 kHz |
| 5 | 1.282090 | 1.0000 | 1.0033 | 1.2473 | 3.9510 | 1.281216 | 5.065556 @ 10000 kHz |
| 6 | 1.068704 | 1.0000 | 1.0072 | 1.4188 | 4.7323 | 1.067960 | 5.057408 @ 10000 kHz |

| INT oz | P(0.2 kHz) W | Fr@0.2 kHz | Fr@100.237 kHz | Fr@1000 kHz | Fr@10000 kHz | min W | max W @ kHz |
|---|---|---|---|---|---|---|---|
| 1 | 6.953522 | 1.0000 | 0.9996 | 1.0042 | 1.3324 | 6.949697 | 9.264936 @ 10000 kHz |
| 2 | 3.491557 | 1.0000 | 1.0003 | 1.0626 | 2.8739 | 3.489611 | 10.034374 @ 10000 kHz |
| 3 | 2.331028 | 1.0000 | 1.0029 | 1.2834 | 4.2946 | 2.329709 | 10.010831 @ 10000 kHz |
| 4 | 1.749531 | 1.0000 | 1.0099 | 1.7130 | 5.7198 | 1.748526 | 10.007009 @ 10000 kHz |
| 5 | 1.400238 | 1.0000 | 1.0245 | 2.2418 | 7.1494 | 1.399423 | 10.010867 @ 10000 kHz |
| 6 | 1.167211 | 1.0000 | 1.0504 | 2.7506 | 8.5767 | 1.166524 | 10.010838 @ 10000 kHz |

跨表观察：首个频点处 `INT/FBW` 损耗比在 1–6 oz 上为 1.0915–1.0922（近似常数），提示两模型直流导体几何/串联匝数可能不同（仓库未说明）；因此绝对跨表比较也非同几何。随频率升高 INT 相对 FBW 的比值显著增大（高频段 INT 损耗更大）。

**缺失维度**（无法从仓库数据补齐）：ANSYS 求解维度/类型（2-D 或 3-D、planar/axisymmetric、涡流设置）、绕组几何（线宽/厚/长/层数/匝数）、完整叠层/介质、激励（电流/电压幅值、波形、端子、边界）、网格/自适应 pass/收敛、材料温度/电导率、损耗归一化定义（仅上游绘图脚本用 `Fr=P(f)/P(首点)`）。

**结论**：仅可作**外部趋势参考**（损耗随铜厚/频率变化的定性趋势、FBW vs INT 相对变化）；不能直接与 PM-DOS 3-D 结果逐点对比，不能复现为 PM-DOS L3 验证，不能入训练集。SolidLoss 是绝对损耗 [W]，缺电流与长度无法换算为 R_ac。

## 5. litzgen 专项结论（5 条）

- 对象：160.0 mm OD / 69.0 mm 内径、5 匝、4 列 × 4 层、股宽 0.8 mm / 间隙 0.2 mm、4 层 0.07 mm Cu、介质 [0.4, 0.5, 0.4] mm；过孔 drill 0.2 / pad 0.45 / plating 0.02 mm；论文报告 1140 孔，LitzGen 生成 944 个盲/埋孔。

| 来源（6.78 MHz） | L µH | ESR mΩ | Q 报告 | 2πfL/ESR | rel diff % |
|---|---|---|---|---|---|
| paper_measured | 3.44 | 425 | 344.5 | 344.81 | +0.09 |
| paper_hfss | 3.33 | 383 | 369 | 370.39 | +0.38 |
| litzgen_predicted | 3.475 | 345 | 429 | 429.09 | +0.02 |

- 频带：实测 ESR 6.4→7.2 MHz 变化 +59.1%（陈述 59.0%）；LitzGen 准静态模型 +6.3%（陈述 6.0%）。
- 单孔值 0.83 mΩ 是第三方模型值（含 Dowell 箔片趋肤修正，6.78 MHz），非实测；drill 与成品孔径约定、单孔桶长缺，`NOT_COMPUTABLE_WITH_CURRENT_L0`。
- 结论：4 层 4×4 股 PCB Litz + 944 微过孔的实测/HFSS 均为论文表格二手转述，LitzGen 值是第三方模型；ESR 频带 +59% vs 模型 +6% 说明存在自电容/自谐振等准静态外效应。仅可作**外部参照**（未来若取得原始论文/测量文件可作 L4/3D 对照）；不能当箔片/L0/L1/FEMM 2-D coupon 验证，Q 一致性只是二手表格的算术自洽检查。

## 6. PyETK 专项结论（4 条）

3 个输入配置摘要（`INPUT_ONLY_NO_REFERENCE_RESULT`，无求解结果）：

| case | core/material | layers | turns | widths mm | heights mm | sweep | passes | err % | sigma S/m |
|---|---|---|---|---|---|---|---|---|---|
| `pyetk_ep_planar_rectangular_config` | EP20 / 3F3 | 8 | 38 | 0.178/0.81/1.37 | 0.07 | 1000–1e+06 Hz × 3 | 5 | 1.0 | 58000000.0 |
| `pyetk_ei_planar_rectangular_config` | E14/3.5/5R / 3F3 | 8 | 38 | 0.178/0.81/1.37 | 0.07 | 1000–1e+06 Hz × 3 | 5 | 1.0 | 58000000.0 |
| `pyetk_rm_planar_rectangular_config` | RM12/I / 3C90 | 15 | 15 | 4.0 | 0.7 | 50000–500000 Hz × 4 | 5 | 1.0 | 58000000.0 |

- 单测断言 `pyetk_ei_planar_winding_volume_expected`：EI planar 配置 `winding.volume = 28.413999191615822`，容差 `round(abs(winding.volume - expected), 4) < 1e-5`；winding.volume is in PyETK backend model units; the test does not state the unit (likely mm^3 for the mm config) - UNVERIFIED → `NOT_COMPUTABLE_WITH_CURRENT_L0`。
- 3 个配置只有输入（层宽/厚/匝数/间距、磁芯尺寸与材料、电压激励、扫频/自适应设置、58 MS/m 铜、3F3/3C90 等）；仓库无任何已求解场/损耗/电感/阻抗结果，需 AEDT/PyETK 才能运行。单位（mm/Hz/S/m）来自约定而非 JSON 字段自述。
- 结论：`INPUT_ONLY_NO_REFERENCE_RESULT`（配置）+ `NOT_COMPUTABLE_WITH_CURRENT_L0`（体积断言）；仅可作未来 Maxwell 3-D 输入模板/单位确认后的几何 sanity，**不能作任何验证数值**。

## 7. 与 PM-DOS L0–L4 能力对齐

| PM-DOS 能力 | 层级 | 可用外部 case 数 | 用途 | 边界/局限 |
|---|---|---|---|---|
| `L0_conductor_R_dc (foil + spiral-length approximation)` | L0 | 17 | 16 JLCPCB 8-layer spiral traces (ideal uniform-pitch length + foil_dc_resistance) and 1 P67 single-layer square spiral; approximate geometry check only | no via barrels (diameter/barrel length missing); ideal length ignores leads/transitions/etching; errors are idealisation errors, not validation of external data |
| `L0_symmetric_slab_F_R and L1_Dowell_m1_factor` | L0/L1 | 3 | 3 P55 exact 1-D rows (1 MHz, 5 MHz, 2 MHz centre-layer reference) reproduce to machine precision via eddy.slab_ac_resistance_factor(h/2,f,rho); 4 P55 context rows also reproduce Dowell m=1 via dowell_foil_factor | dimensionless closed-form identity only; no absolute R_ac/loss (no thickness/width/length/current); not experimental evidence |
| `L1_Dowell multi-layer / arbitrary layer sequence` | L1 | 0 | none pointwise; P64 layer-sequence ratio and FBW vs INT interleaving trend are reference-only motivation | P64 lacks foil widths/thicknesses/layer currents in the manifest; FBW lacks geometry/current/dimension; kicad multi-layer spirals are 3-D PEEC with AC skipped or known 1-D failure |
| `L2_FEMM_2D_DC_current_flow_and_via_crowding` | L2 | 0 | none: planar3d contains no qualifying PCB-via 3-D FEM or measured via current-crowding dataset | litzgen 0.83 mOhm/via is a third-party model value with skin correction, not crowding data; JLC via geometry missing |
| `L2_FEMM_2D_AC_single_foil_probe` | L2 | 0 | none same-geometry; kicad P67/P69/P70 AC rows and litzgen ESR are different geometries (spirals/ground plane/Litz) and are external trend/motivation only | no external single-foil 10x0.5 mm coupon at 0/100/400 kHz; FBW lacks geometry |
| `L3_Maxwell_3D_eddy_current/3D_winding` | L3 | 0 | none as reproducible validation; FBW-open .tab are third-party ANSYS SolidLoss sweeps with undocumented dimension/stackup/excitation/mesh; PyETK gives input configs only; litzgen values are secondary | no same-geometry Maxwell 3-D benchmark with settings/mesh/convergence; do not label any of these as L3 validation |
| `L4_experiment` | L4 | 0 | secondary citations only: litzgen ESR/L/Q table (paper + HFSS + third-party model), P67 VNA / Ouyang 2012 impedance-analyzer transcriptions | no primary raw measurement files; values remain UNVERIFIED_EXTERNAL_REFERENCE |
| `Future_FastHenry_3D_PEEC_crosscheck` | future 3-D PEEC (not PM-DOS tier) | 16 | 16 JLCPCB air-core 8-layer spirals (L, R_dc, R_ac at 100 kHz/1 MHz/5 MHz where available) as geometry seeds for an independent 3-D PEEC cross-check after resolving via geometry/stackup discrepancies | PEEC not FEM/measurement; external values not re-run; not applicable to cores/gaps/core loss |
| `Future_Maxwell_3D_input_template` | future L3 setup | 3 | PyETK EP20 / EI14 / RM12 planar-rectangular input configs (layers, widths, turns, sweep, conductivity, materials) as a starting point for solver-neutral geometry | input templates only; units inferred; no solved results; requires explicit PM-DOS solver settings/mesh/convergence before any claim |

说明：“可用外部 case 数”只是计数与用途，不代表误差门槛通过或验证成立；`L0/L1/L2/L3/L4` 证据层级不因外部数据自动扩展。

## 8. 不可计算原因汇总

| reason code | case count (multi-label, NOT_COMPUTABLE cases only) |
|---|---|
| `MISSING_MATERIAL_TEMPERATURE` | 80 |
| `MISSING_GEOMETRY` | 62 |
| `MISSING_CONDUCTOR_LENGTH_OR_LAYOUT` | 59 |
| `MISSING_CURRENT_EXCITATION` | 50 |
| `MISSING_SOLVER_DIMENSION_SETUP_MESH` | 48 |
| `SECONDARY_TRANSCRIPTION_OR_VENDOR_ESTIMATE` | 28 |
| `NO_PM_DOS_L0_MODEL_FOR_QUANTITY` | 26 |
| `BEYOND_L0_SCOPE_3D_OR_AC` | 15 |
| `BEYOND_L0_SCOPE_MULTISTRAND_MICROVIAS` | 5 |
| `AMBIGUOUS_SPIRAL_SHAPE_OR_CONVENTION` | 1 |
| `MISSING_LAYER_SEQUENCE_INPUTS_FOR_L1` | 1 |
| `MISSING_UNIT_OR_DEFINITION` | 1 |
| `MISSING_VIA_DIAMETER_AND_BARREL_LENGTH` | 1 |

`INPUT_ONLY_NO_REFERENCE_RESULT`（3 条 PyETK 输入配置，不计入上表）：`MISSING_MATERIAL_TEMPERATURE`×3、`MISSING_REFERENCE_RESULT`×3、`MISSING_UNIT_OR_DEFINITION`×3。

- `kicad_pcb_magnetics_p66_p70_mhz_validation`：`NO_PM_DOS_L0_MODEL_FOR_QUANTITY`×25、`MISSING_MATERIAL_TEMPERATURE`×22、`SECONDARY_TRANSCRIPTION_OR_VENDOR_ESTIMATE`×18、`BEYOND_L0_SCOPE_3D_OR_AC`×15、`MISSING_GEOMETRY`×9、`MISSING_CURRENT_EXCITATION`×2、`MISSING_LAYER_SEQUENCE_INPUTS_FOR_L1`×1
- `kicad_pcb_magnetics_published_benchmarks`：`MISSING_CONDUCTOR_LENGTH_OR_LAYOUT`×6、`MISSING_GEOMETRY`×5、`MISSING_MATERIAL_TEMPERATURE`×5、`SECONDARY_TRANSCRIPTION_OR_VENDOR_ESTIMATE`×5、`AMBIGUOUS_SPIRAL_SHAPE_OR_CONVENTION`×1、`MISSING_VIA_DIAMETER_AND_BARREL_LENGTH`×1
- `fbw_open_ansys_fr_vs_freq_fbw`：`MISSING_CONDUCTOR_LENGTH_OR_LAYOUT`×24、`MISSING_CURRENT_EXCITATION`×24、`MISSING_GEOMETRY`×24、`MISSING_MATERIAL_TEMPERATURE`×24、`MISSING_SOLVER_DIMENSION_SETUP_MESH`×24
- `fbw_open_ansys_fr_vs_freq_int`：`MISSING_CONDUCTOR_LENGTH_OR_LAYOUT`×24、`MISSING_CURRENT_EXCITATION`×24、`MISSING_GEOMETRY`×24、`MISSING_MATERIAL_TEMPERATURE`×24、`MISSING_SOLVER_DIMENSION_SETUP_MESH`×24
- `litzgen_paper_coil_validation`：`BEYOND_L0_SCOPE_MULTISTRAND_MICROVIAS`×5、`MISSING_CONDUCTOR_LENGTH_OR_LAYOUT`×5、`MISSING_MATERIAL_TEMPERATURE`×5、`SECONDARY_TRANSCRIPTION_OR_VENDOR_ESTIMATE`×5
- `ansys_pyetk_planar_configs`：`MISSING_UNIT_OR_DEFINITION`×1、`NO_PM_DOS_L0_MODEL_FOR_QUANTITY`×1

主要不可计算原因：① FBW 48 条只有铜重/频率/SolidLoss，无几何/激励/维度/网格；② P66–P70 多为二手论文/FastHenry 转述或缺少 Cu 厚度、几何、温度、电流；③ JLC 的 L / R_ac / 过孔桶阻超出 L0 能力或缺过孔直径/桶长；④ litzgen 为多股 Litz + 944 微过孔且为二手值；⑤ published 6 条只有系统级/二手值或缺几何；⑥ PyETK 无求解结果。

## 9. 限制与不声称

- This is a formula/input audit only: no FEMM, Maxwell/AEDT, FastHenry, HFSS or LitzGen run was performed; no external value was independently reproduced by its original solver.
- L0 R_dc recomputations for the 16 JLCPCB spirals and the P67 row are idealised-geometry approximations (uniform pitch, no leads/vias/corners); reported errors are approximation residuals, not validation scores or pass/fail tolerances.
- P55 recomputation is an exact dimensionless 1-D analytical identity; it does not validate any external measurement, solver or absolute loss.
- Via barrel resistance cannot be recomputed from the manifest (no finished/drilled diameter or effective barrel length); the upstream JLCPCB stored total adds 1x via_barrel_R while the layout metadata lists 9 vias / 7 in series.
- FBW-open tables lack dimensionality, stackup, excitation, winding geometry, mesh and convergence; they cannot be turned into PM-DOS L3 validation or compared pointwise with PM-DOS 3-D results.
- Secondary transcriptions (P66-P70, EPC, Ouyang, litzgen) were not re-read against original papers/vendor documents; litzgen ESR frequency-band rise (+59% vs model +6%) suggests self-resonance outside quasi-static models.
- P67/P69/P70/P66/P68 rows depend on a third-party repository's analytic/FastHenry runs and transcriptions; no original solver or paper was re-read.

**不声称**：
- That any external reference is verified, converged, reproducible or validated by PM-DOS.
- That PM-DOS L0/L1/L2/L3 models agree with any external measurement or 3-D solver.
- That any dataset is suitable for training, calibration, surrogate targets or hardware release.
- That the FBW-open sweep is a Maxwell 3-D model; its dimensionality is undocumented.

## 10. 复现

```powershell
python scripts/analyze_external_benchmarks_v016.py
python -m unittest tests.test_analyze_external_benchmarks_v016 -v
```
