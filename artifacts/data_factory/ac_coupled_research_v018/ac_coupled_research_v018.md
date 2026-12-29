# V0.1.8 独立 AC 研究 coupon 与耦合 N=20 研究数据集

- 生成时间（UTC）：`2026-12-29T06:16:57+00:00`；构建器：`scripts/build_ac_coupled_dataset_v018.py`（v0.1.8，SHA-256 `92fcb3561f9d7cb3cf90cc8235f158d41e25ae30c82f5b51a4af1956c3e14d7c`）
- 状态：**RESEARCH_ONLY_EXTRACTION_COMPLETE**（仅提取/一致性校验）；硬件状态：**NOT_RELEASED**
- 性质：**RESEARCH_ONLY** 独立研究数据集；**非生产 AC 适配器**、**非训练集**、**不与 L2 DC 数据集/固定 0 V 代理目标/主 DB/v003 混合**。
- 本次运行未调用求解器、未联网、未训练模型、未读取或修改主数据库、未修改旧 artifacts 或 `datasets/`。

## 1. 结论与规模

| 分支 | 文件 | 记录数 | 来源 artifacts | 说明 |
|---|---|---:|---:|---|
| AC 研究 coupon | `ac_foil_research_v018.jsonl` | **137** | 13 | `L2_AC_RESEARCH_COUPON` / `SEPARATE_AC_SURROGATE_RESEARCH_ONLY`；可用物理 case **56** 个；唯一数值设置 **103** 个 |
| 耦合 N=20 布局 DC 0 Hz | `coupled_n20_layout_research_v018.jsonl` | **12** | 2 | `L2_DC_COUPLED_RESEARCH` / `SEPARATE_COUPLED_N20_DC_RESEARCH_ONLY`；12 布局唯一；`contains_ac_results=false` |
| 合计（分文件保存，不拼接） | 两个独立 JSONL | **149** | 15 个只读 JSON | 不形成联合训练集 |

- AC 行中 nominal（非数值敏感性子档）**72** 条，数值敏感性/网格/空气/边界/深度子档 **65** 条；全部 `is_training_sample=false`。
- 重叠：**21** 个物理 case 组含多条记录，**30** 个数值设置组完全重复（涉及 **64** 条记录）；单记录物理 case **35** 个。
- AC 含 two-foil 0 Hz anchor **1** 条（仍在 AC 分支、标记 frequency_hz=0），不属于耦合 N=20 文件。
- 耦合 N=20 的固定 0 V 上界关系检查：**12/12** 布局通过（`fixed0v_upper_bound_checks_passed=true`）；所有布局 `frequency_hz=0.0`、`is_dc_0hz=true`、`layout_scan_only=true`。

## 2. 来源与哈希（只读 compact JSON）

| 角色 | 来源 artifact（相对路径） | 记录 | 状态 | 限制数 | 大小 (B) | SHA-256 |
|---|---|---:|---|---:|---:|---|
| ac_case_source | `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` | 18 | `VERIFIED_LIVE_AC` | 9 | 71102 | `ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json` | 6 | `VERIFIED_LIVE_AC` | 9 | 111471 | `424c9586b2006483b22b451c940a9db00d2324e3b389b6a7eb068fdad27d2972` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json` | 6 | `VERIFIED_LIVE_AC_2D_TWO_FOIL` | 11 | 79924 | `55a31500be7fa3d73dd43ac30420910467a2811db7e96b4eda9e636fcccc4450` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json` | 8 | `VERIFIED_LIVE_AC` | 9 | 52240 | `0a8d3a0ff35f83317feff966f0792678538d5d26c8fe29cf5e6dbd1679558d3d` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json` | 12 | `VERIFIED_LIVE_AC` | 11 | 72985 | `00697478b9e7d21ef01970b2a9380855165a4e748e423bae58a356ac1856b0a8` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json` | 8 | `VERIFIED_LIVE_AC` | 10 | 166964 | `5f96c110b2a3b00524d8cca3babe3ee67bb08177ae7481bad29d37ae6f355838` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json` | 9 | `VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE` | 11 | 102378 | `2e1dddb3c381d4ac636d0440c43fb6a218ee2a6b4674214a812ffc0a83b0009f` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json` | 12 | `VERIFIED_LIVE_AC_1MHZ` | 10 | 87727 | `a6820561ba81c6be0e486817b23bde4d996a2ecb1a7685e22d1e58896a541344` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/temperature_sweep_v016.json` | 14 | `VERIFIED_LIVE_AC` | 11 | 94446 | `82bcdea88dbed66d86960ae7f5017230bba92f970b60b033bc34a1b7582876fb` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json` | 8 | `VERIFIED_LIVE_AC` | 10 | 161601 | `9650a7d0f3e631e41caea84d1695ed1589e768d33f9a86c44258e0358ec108e7` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.json` | 8 | `VERIFIED_LIVE_AC` | 9 | 172602 | `b5c428963bfd1d86dd57b5d75756d09f4013e185c45ac73a3ec578f6dea826b8` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/foil_1mhz_mesh_v017.json` | 12 | `VERIFIED_LIVE_AC_1MHZ_MESH` | 12 | 118608 | `7a2c49eb92726b7c45c1776ecec1a3843f566317240789d392af313d6ea00c88` |
| ac_case_source | `artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json` | 16 | `VERIFIED_LIVE_AC` | 10 | 124883 | `33c2cc740539db44f5a603e9cd46c4f173ab42dc82733fd7c96dd72adfb3c014` |
| coupled_primary_source | `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | 12 | `VERIFIED` | 8 | 191138 | `88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc` |
| coupled_crosscheck_source | `artifacts/benchmark-001/n20_coupled_loss_summary.json` | 0 | `VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE` | 0 | 19929 | `c40c99d8c3a9d761952b35aa0566ac2831f2597a1cf7eb94b575a81d2ed6c9fa` |

耦合交叉核对（`benchmark-001/n20_coupled_loss_summary.json` 对主汇总）：
- 12/12 布局匹配：`all_matched=true`，匹配字段包括 coupled S/K_geom_total/P_sheet/P_barrel/P_total、fixed-0 V 参考 S/K_geom_total/P_barrel/P_total、66.64 A 预算 20 °C 数据及设计参数；最大相对差 `0.000e+00`（容差 `1.0e-09`）。60 °C 桶损/通过标志/N_min 仅记录在 benchmark-001 汇总中，按原字段显式复制，不宣称与主汇总交叉核对。

## 3. AC 分组、字段与重叠

| 维度 | 计数 |
|---|---|
| family | `multilayer=30, single_foil=92, two_foil=15` |
| topology | `block=15, interleaved=15, single_foil_isolated=92, two_foil_opposite_current=15` |
| sensitivity_axis | `air_box=10, air_mesh=7, copper_mesh=47, depth=1, none=72` |
| frequency_hz | `0.0=1, 100000.0=50, 1000000.0=20, 200000.0=2, 25000.0=2, 400000.0=58, 50000.0=2, 800000.0=2` |
| temperature_c | `100.0=22, 20.0=96, 60.0=4, null=15` |
| study_role | `ac_fine=2, air_mesh_check=7, airbox_sensitivity=8, airbox_standard=4, copper_level=7, copper_mesh_level=31, dc_anchor=1, depth_check=1, foil_grid_case=18, mesh_check=2, mesh_noise_check=7, optional_gap=2, primary=37, required_gap=6, secondary_frequency=2, wide_box_check=2` |

按来源 artifact 的 AC 记录分布：

| 来源 artifact | 记录数 | 状态 | SHA-256（前 12 位） |
|---|---:|---|---|
| `foil_scan_v014` | 18 | `VERIFIED_LIVE_AC` | `ca05cc9b0c9c` |
| `multilayer_scan_v015` | 6 | `VERIFIED_LIVE_AC` | `424c9586b200` |
| `two_foil_proximity_v015` | 6 | `VERIFIED_LIVE_AC_2D_TWO_FOIL` | `55a31500be7f` |
| `mesh_convergence_v015` | 8 | `VERIFIED_LIVE_AC` | `0a8d3a0ff35f` |
| `airbox_sensitivity_v015` | 12 | `VERIFIED_LIVE_AC` | `00697478b9e7` |
| `multilayer_mesh_v016` | 8 | `VERIFIED_LIVE_AC` | `5f96c110b2a3` |
| `two_foil_convergence_v016` | 9 | `VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE` | `2e1dddb3c381` |
| `foil_1mhz_v016` | 12 | `VERIFIED_LIVE_AC_1MHZ` | `a6820561ba81` |
| `temperature_sweep_v016` | 14 | `VERIFIED_LIVE_AC` | `82bcdea88dbe` |
| `multilayer_mesh_400k_v017` | 8 | `VERIFIED_LIVE_AC` | `9650a7d0f3e6` |
| `multilayer_gap_sweep_v017` | 8 | `VERIFIED_LIVE_AC` | `b5c428963bfd` |
| `foil_1mhz_mesh_v017` | 12 | `VERIFIED_LIVE_AC_1MHZ_MESH` | `7a2c49eb9272` |
| `freq_sweep_100c_v017` | 16 | `VERIFIED_LIVE_AC` | `33c2cc740539` |

关键 AC 字段非空覆盖（全部 137 条；完整逐字段覆盖见 `manifest.json`）：

| 字段 | 单位 | 非空/总数 | 覆盖率 |
|---|---|---:|---:|
| `width_mm` | mm | 137/137 | 100.0% |
| `thickness_mm` | mm | 137/137 | 100.0% |
| `n_layers` | 1 | 137/137 | 100.0% |
| `layer_gap_mm` | mm | 45/137 | 32.85% |
| `frequency_hz` | Hz | 137/137 | 100.0% |
| `temperature_c` | degC | 122/137 | 89.05% |
| `rho_ohm_m` | ohm*m | 137/137 | 100.0% |
| `mesh_copper_mm` | mm | 137/137 | 100.0% |
| `mesh_air_mm` | mm | 137/137 | 100.0% |
| `mesh_nodes` | 1 | 137/137 | 100.0% |
| `mesh_elements` | 1 | 137/137 | 100.0% |
| `air_box_width_mm` | mm | 111/137 | 81.02% |
| `air_box_height_mm` | mm | 111/137 | 81.02% |
| `r_dc_ohm` | ohm | 137/137 | 100.0% |
| `r_ac_ohm` | ohm | 137/137 | 100.0% |
| `r_ac_over_r_dc` | 1 | 137/137 | 100.0% |
| `f_r` | 1 | 137/137 | 100.0% |
| `x_ohm` | ohm | 116/137 | 84.67% |
| `loss_w` | W | 137/137 | 100.0% |
| `r_ac_mean_per_foil_ohm` | ohm | 15/137 | 10.95% |
| `r_ac_total_series_equiv_ohm` | ohm | 30/137 | 21.9% |
| `checks` |  | 137/137 | 100.0% |
| `one_d_reference` |  | 131/137 | 95.62% |
| `limitations` |  | 137/137 | 100.0% |

覆盖说明：`temperature_c` 缺失 15 条（`two_foil_proximity_v015` 6 条与 `two_foil_convergence_v016` 9 条均未显式记录温度，保持 null，rho 原样保存）；`solved` 缺失 6 条（`two_foil_proximity_v015` 未逐 case 记录 solved，保持 null）；其余缺失按字段语义为 null（如单层无 gap、非多层无 per_layer、非两层无 per_foil、两层无多层总计字段、非温度扫描无 rho_factor_vs_20c）。

### 3.1 分组/去重/可复现规则

- **物理 case 键 `physical_case_key`**：规范物理签名的 SHA-256 前缀：family、topology、n_layers、width_mm、thickness_mm、layer_gap_mm、frequency_hz、temperature_c、rho_ohm_m 与带符号的 current_peak_pattern_a；刻意不包含网格、空气网格、空气盒和深度。
- **数值设置键 `solve_setup_key`**：物理签名 + mesh_copper_mm + mesh_air_mm + air_box_width_mm + air_box_height_mm + depth_m 的 SHA-256 前缀；仅当全尺寸缺失时，在该分组键内部由显式半尺寸计算全尺寸（不回写记录）。
- **完全重复**：多条记录共享同一 solve_setup_key 即完全重复；所有来源均保留并在 overlap 字段列出。
- **规范代表 `canonical_record_id`**：仅用于计数/分组：每个 physical_case_key 内优先非敏感性（nominal）记录，其次按固定 artifact 顺序（v014 -> v017），最后按源内顺序选取 canonical_record_id。
- **敏感性标记**：每个网格/空气网格/空气盒标准-扩展/深度敏感性行均满足 sensitivity_axis != none、is_numerical_sensitivity_variant=true、is_nominal_case=false、is_training_sample=false；没有任何行是独立训练样本。
- **重叠保留**：不删除重叠行：每行保留自己的 source_artifact/SHA-256/JSON locator，且同一重叠组的所有行都带完整的 overlap_record_ids 与 canonical_record_id。

### 3.2 多记录物理 case 重叠组

| physical_case_key | 记录数 | 唯一数值设置 | 规范代表 | 敏感性轴 | 来源 artifacts |
|---|---:|---:|---|---|---|
| `acphys_c426803116ae7859` | 10 | 8 | `ac_v018::two_foil_proximity_v015::ac_400khz_fine` | air_box, air_mesh, copper_mesh, depth, none | `two_foil_proximity_v015`, `two_foil_convergence_v016` |
| `acphys_fd3a4dbcf736b6c0` | 8 | 6 | `ac_v018::foil_scan_v014::w5mm_t0p5mm_f400khz` | air_box, copper_mesh, none | `foil_scan_v014`, `mesh_convergence_v015`, `airbox_sensitivity_v015` |
| `acphys_41dd78a6ab604e81` | 7 | 4 | `ac_v018::multilayer_scan_v015::interleaved_t0p5mm_f100khz_fine` | air_mesh, copper_mesh, none | `multilayer_scan_v015`, `multilayer_mesh_v016`, `multilayer_gap_sweep_v017` |
| `acphys_a4f69b306b99fe88` | 7 | 4 | `ac_v018::multilayer_scan_v015::block_t0p5mm_f100khz_fine` | air_mesh, copper_mesh, none | `multilayer_scan_v015`, `multilayer_mesh_v016`, `multilayer_gap_sweep_v017` |
| `acphys_fdc31ea43e5e8cfc` | 7 | 4 | `ac_v018::foil_scan_v014::w10mm_t0p5mm_f400khz` | copper_mesh, none | `foil_scan_v014`, `mesh_convergence_v015`, `foil_1mhz_v016`, `temperature_sweep_v016` |
| `acphys_5ee6a56bb6d8409d` | 6 | 4 | `ac_v018::foil_1mhz_v016::b_10x0p5_f1000khz_mc0p008mm` | copper_mesh, none | `foil_1mhz_v016`, `foil_1mhz_mesh_v017` |
| `acphys_995fd75c45bba968` | 6 | 4 | `ac_v018::foil_1mhz_v016::c_li2p56x0p08_f1000khz_mc0p006mm` | air_mesh, copper_mesh, none | `foil_1mhz_v016`, `foil_1mhz_mesh_v017` |
| `acphys_9e24894181d1dbfe` | 6 | 4 | `ac_v018::foil_1mhz_v016::a_3p6x0p07_f1000khz_mc0p006mm` | air_mesh, copper_mesh, none | `foil_1mhz_v016`, `foil_1mhz_mesh_v017` |
| `acphys_19bc4c015916f93a` | 5 | 4 | `ac_v018::multilayer_scan_v015::block_t0p5mm_f400khz_fine` | air_mesh, copper_mesh, none | `multilayer_scan_v015`, `multilayer_mesh_400k_v017` |
| `acphys_8856158cc912cd86` | 5 | 4 | `ac_v018::multilayer_scan_v015::interleaved_t0p5mm_f400khz_fine` | air_mesh, copper_mesh, none | `multilayer_scan_v015`, `multilayer_mesh_400k_v017` |
| `acphys_24f1ad4746ec320c` | 4 | 3 | `ac_v018::foil_scan_v014::w20mm_t0p5mm_f100khz` | air_box, none | `foil_scan_v014`, `airbox_sensitivity_v015` |
| `acphys_5f02024e65385cf6` | 4 | 2 | `ac_v018::temperature_sweep_v016::w10mm_t0p5mm_f400khz_T100C` | copper_mesh, none | `temperature_sweep_v016`, `freq_sweep_100c_v017` |
| `acphys_8bfa40083dc394a7` | 4 | 3 | `ac_v018::foil_scan_v014::w5mm_t0p5mm_f100khz` | air_box, none | `foil_scan_v014`, `airbox_sensitivity_v015` |
| `acphys_938ead5ba3e14268` | 4 | 2 | `ac_v018::temperature_sweep_v016::w5mm_t0p1mm_f400khz_T100C` | copper_mesh, none | `temperature_sweep_v016`, `freq_sweep_100c_v017` |
| `acphys_9937aa1402722768` | 4 | 3 | `ac_v018::two_foil_proximity_v015::ac_100khz_fine` | copper_mesh, none | `two_foil_proximity_v015`, `two_foil_convergence_v016` |
| `acphys_d60ce9bd121b971f` | 4 | 3 | `ac_v018::foil_scan_v014::w20mm_t0p5mm_f400khz` | air_box, none | `foil_scan_v014`, `airbox_sensitivity_v015` |
| `acphys_7decc3f54e2c6059` | 3 | 2 | `ac_v018::foil_scan_v014::w10mm_t0p5mm_f100khz` | none | `foil_scan_v014`, `foil_1mhz_v016`, `temperature_sweep_v016` |
| `acphys_15974880b1cb6a5a` | 2 | 1 | `ac_v018::temperature_sweep_v016::w5mm_t0p1mm_f100khz_T100C` | none | `temperature_sweep_v016`, `freq_sweep_100c_v017` |
| `acphys_67c9d30a82923bb2` | 2 | 1 | `ac_v018::temperature_sweep_v016::w10mm_t0p5mm_f100khz_T100C` | none | `temperature_sweep_v016`, `freq_sweep_100c_v017` |
| `acphys_688139f1a7a65b40` | 2 | 1 | `ac_v018::foil_scan_v014::w5mm_t0p1mm_f400khz` | none | `foil_scan_v014`, `temperature_sweep_v016` |
| `acphys_d243a42899c097a3` | 2 | 1 | `ac_v018::foil_scan_v014::w5mm_t0p1mm_f100khz` | none | `foil_scan_v014`, `temperature_sweep_v016` |

## 4. 耦合 N=20 布局（DC 0 Hz，12 条）

| coupon_id | 布局 (rows×cols, pattern, pitch) | S 耦合 | S 固定 0 V | K_total 耦合 | K_total 固定 0 V | P_total@1A 耦合 (W) | P_total@1A 固定 0 V (W) | I_via max/mean 耦合 | 桶损@66.64A 20°C (W) | N_min 20°C / 60°C |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `layout20-r5c4-rect-p1.0` | 5×4 rect 1×1 mm | 1.2145 | 3.3052 | 1.1468 | 1.4628 | 3.2268e-04 | 4.1160e-04 | 1.7981 | 0.2914 | 24 / 27 |
| `layout20-r5c4-rect-p1.2` | 5×4 rect 1.2×1.2 mm | 1.2841 | 3.4708 | 1.1606 | 1.4837 | 3.2655e-04 | 4.1747e-04 | 1.8743 | 0.3081 | 25 / 29 |
| `layout20-r5c4-rect-p1.4` | 5×4 rect 1.4×1.4 mm | 1.3496 | 3.5401 | 1.1799 | 1.4973 | 3.3198e-04 | 4.2129e-04 | 1.9748 | 0.3238 | 26 / 30 |
| `layout20-r4c5-rect-p1.0` | 4×5 rect 1×1 mm | 1.2976 | 3.6433 | 1.2141 | 1.5654 | 3.4162e-04 | 4.4045e-04 | 2.0221 | 0.3113 | 25 / 29 |
| `layout20-r5c4-staggered-p1.0` | 5×4 staggered 1×1 mm | 1.2336 | 3.792 | 1.1911 | 1.5842 | 3.3513e-04 | 4.4574e-04 | 1.9555 | 0.296 | 24 / 28 |
| `layout20-r4c5-rect-p1.2` | 4×5 rect 1.2×1.2 mm | 1.3904 | 3.899 | 1.2292 | 1.5975 | 3.4588e-04 | 4.4950e-04 | 2.1539 | 0.3336 | 27 / 31 |
| `layout20-r5c4-staggered-p1.2` | 5×4 staggered 1.2×1.2 mm | 1.3052 | 3.9245 | 1.2142 | 1.608 | 3.4165e-04 | 4.5244e-04 | 2.0592 | 0.3132 | 26 / 29 |
| `layout20-r5c4-staggered-p1.4` | 5×4 staggered 1.4×1.4 mm | 1.3707 | 3.8982 | 1.2432 | 1.6147 | 3.4979e-04 | 4.5433e-04 | 2.2195 | 0.3289 | 27 / 31 |
| `layout20-r4c5-rect-p1.4` | 4×5 rect 1.4×1.4 mm | 1.48 | 4.0916 | 1.2466 | 1.624 | 3.5076e-04 | 4.5696e-04 | 2.2623 | 0.3551 | 29 / 33 |
| `layout20-r4c5-staggered-p1.0` | 4×5 staggered 1×1 mm | 1.3121 | 4.0009 | 1.2735 | 1.6812 | 3.5832e-04 | 4.7305e-04 | 2.2225 | 0.3148 | 26 / 30 |
| `layout20-r4c5-staggered-p1.2` | 4×5 staggered 1.2×1.2 mm | 1.4095 | 4.2954 | 1.3 | 1.7298 | 3.6579e-04 | 4.8672e-04 | 2.3871 | 0.3382 | 28 / 32 |
| `layout20-r4c5-staggered-p1.4` | 4×5 staggered 1.4×1.4 mm | 1.5036 | 4.5268 | 1.3287 | 1.7727 | 3.7385e-04 | 4.9879e-04 | 2.527 | 0.3608 | 29 / 34 |

- 耦合 `K_geom_total`/S 与固定 0 V 参考不是同一目标：固定 0 V 参考是总电阻/总损耗的保守上界，所有 12 布局的 `physics_total_resistance_bound_ok`、`physics_coupling_reduces_sharing_ok`、`physics_sheet_loss_increases_ok` 均为 true；耦合模型只表示 DC 0 Hz 片阻+集总桶阻，不含 AC。
- 66.64 A RMS 仅是 via-group 教学假设，不是 DC 输出电流/厂商参数；`barrel_budget_0p25w_pass` 在 20/60 °C 均为 false（0/12 通过）；`N_min` 假设 S 随 N 不变，仅为数量级教学估计，不是设计规则。

关键耦合字段非空覆盖：

| 字段 | 非空/12 | 覆盖率 |
|---|---:|---:|
| `n_rows` | 12/12 | 100.0% |
| `n_cols` | 12/12 | 100.0% |
| `n_vias` | 12/12 | 100.0% |
| `pattern` | 12/12 | 100.0% |
| `pitch_x_mm` | 12/12 | 100.0% |
| `pitch_y_mm` | 12/12 | 100.0% |
| `pad_width_mm` | 12/12 | 100.0% |
| `sharing_factor_s_coupled` | 12/12 | 100.0% |
| `k_geom_total_coupled` | 12/12 | 100.0% |
| `p_sheet_w_coupled_1a` | 12/12 | 100.0% |
| `p_barrel_w_coupled_1a` | 12/12 | 100.0% |
| `p_total_w_coupled_1a` | 12/12 | 100.0% |
| `sharing_factor_s_fixed0v_upper_bound` | 12/12 | 100.0% |
| `k_geom_total_fixed0v` | 12/12 | 100.0% |
| `p_sheet_w_fixed0v_1a` | 12/12 | 100.0% |
| `p_barrel_w_fixed0v_1a` | 12/12 | 100.0% |
| `p_total_w_fixed0v_1a` | 12/12 | 100.0% |
| `comparison_vs_fixed0v` | 12/12 | 100.0% |
| `loss_budget_66p64a_20c` | 12/12 | 100.0% |
| `mesh_nodes` | 12/12 | 100.0% |
| `mesh_elements` | 12/12 | 100.0% |
| `frequency_hz` | 12/12 | 100.0% |
| `contains_ac_results` | 12/12 | 100.0% |
| `limitations` | 12/12 | 100.0% |

## 5. 不混合声明（Non-mixing declaration）

AC 研究 coupon 文件与耦合 N=20 DC 文件是两条独立研究分支：不拼接为训练集、不互相混合、不与 L2 DC 固定 0 V 代理目标或 v003 训练/评估数据混合，两个文件都不定义训练/测试划分。

- 禁止：把 AC 与耦合 JSONL 拼接为同一训练/评估数据集。
- 禁止：把 AC 行混入 L2 DC v003 代理目标数据。
- 禁止：把耦合 K_geom/S 行混入固定 0 V L2 DC 代理目标。
- 禁止：把网格/空气/边界/深度敏感性行当作独立训练样本。
- 禁止：未经真实仿真与评审，将任一文件用于 AC 损耗、热、耦合桶阻或制造放行决策。

## 6. 限制与清理

- 两个文件均为 research-only 快照；硬件状态 NOT_RELEASED，任何结果都不是可制造、绝缘合格、热合格或可安全上电的依据。
- AC 行只来自孤立 2-D 平面 FEMM 时谐研究样本（单箔、两片反向电流箔、四层叠层）；不是生产 AC 适配器，不是完整变压器/绕组模型，不含磁芯/过孔/3-D/端部效应，且不定义训练划分。
- 耦合 N=20 行仅为 0 Hz DC 片阻+集总桶阻耦合结果（2-D 平面、等温）；不含 AC 集肤/邻近/涡流结果，属于 LAYOUT_SCAN 工程研究样本，不能进入训练/评估数据。
- AC 与耦合 N=20 记录分存于两个 JSONL，evidence_tier/usage 不同；两者不得互相混合，也不得与 L2 DC 固定 0 V 代理目标或 v003 训练/评估数据混合。
- 66.64 A RMS via-group 只是 BENCHMARK-001 教学假设，不是 DC 输出电流、也不是厂商参数；固定 S 的 N_min 仅为数量级教学估计，不是设计规则。
- AC 文件中的网格、空气网格、空气盒和深度子档是同一物理 case 的数值敏感性变体；已用 sensitivity_axis/physical_case_key/overlap 元数据显式标记，不得计为独立训练样本。
- 源字段缺失一律写 JSON null，不插值、不编造。特别地，two-foil v015/v016 artifacts 未显式记录 temperature_c，且 two_foil_proximity_v015 未逐 case 记录 solved 标志。
- 原始求解器文件已由原研究删除；本构建器只读 compact JSON artifacts，不创建求解器原始文件、不调用求解器/联网/训练模型，也不修改旧 artifacts、datasets/、数据库或声明输出之外的文档。
- AC 文件中唯一的 two-foil DC 0 Hz anchor 行来自 AC artifact 的 0 Hz 孤立两箔锚点，不是 N=20 耦合模型，也不是 DC 代理训练行。

- 清理：`NO_TEMP_FILES_CREATED_NOTHING_TO_CLEAN`；构建器临时文件/目录：0；未使用外部临时目录；不创建/删除求解器原始文件；仅写出 2 个 JSONL、本 Markdown（artifact 副本 + docs/research）、`manifest.json`。
- 可复现：给定 `generated_at` 时输出确定；复核命令 `python scripts/build_ac_coupled_dataset_v018.py --check --generated-at 2026-12-29T06:16:57+00:00`。完整逐字段覆盖、字段单位/说明、全部重叠组、来源哈希与不混合声明见 `manifest.json`。
