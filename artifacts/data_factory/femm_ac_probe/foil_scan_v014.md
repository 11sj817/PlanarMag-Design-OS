# FEMM 2-D 交流单铜箔参数扫描（foil_scan_v014，L2）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 18/18 recorded case(s) (18 planned; skipped=0); every recorded case passed per-case gating checks (finite positive values, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity) and the frequency-monotonic trend check. VERIFIED_LIVE_AC covers only this bounded 2-D single-foil scan model.
- 生成时间（UTC）：`2026-12-28T05:28:06.187859+00:00`；总耗时 35.8 s（case 求解阶段 35.2 s；会话/锁等待及 FEMM 启动 0.3 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；每个 case 调用真实 `ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁）
- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外侧 `A = 0`；**L2 研究扫描数据，用于后续与 Dowell/1-D/Maxwell 对照，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**
- 数据：`foil_scan_v014.json`（同目录）；本文件由 `scripts/run_femm_ac_foil_scan.py` 根据该 JSON 自动生成

## 扫描网格与模型设置

- 请求网格：w ∈ {5, 10, 20} mm × t ∈ {0.1, 0.35, 0.5} mm × f ∈ {100, 400} kHz，共 18 个 case
- 实际记录：18/18（求解成功 18，跳过 0）；选择规则：full requested 18-case grid executed
- 计划顺序：representative cases first (narrowest and widest requested widths x all thicknesses x all frequencies), then the remaining intermediate-width cases
- 几何：铜箔 w × t（x × y）居中于 30 mm × 20 mm 空气盒；depth = 1 m；外边界 A = 0
- 材料/激励：ρ = 1.724e-08 Ω·m（20 °C 固定值，无热求解）→ σ = 58.0046 MS/m；μr = 1；串联单匝、峰值电流 1 A；R_dc 取 0 Hz 解析式 ρ·depth/(w·t)
- 网格：铜箔块固定 0.02 mm，空气 0.5 mm；精度 1e-09，最小角 30°，acsolver=0

## 汇总：R_ac/R_dc 范围

- 全部已解 case：1.1720 - 4.1379（最小/最大 case 见 JSON）
- 100 kHz：1.1720 - 2.1149
- 400 kHz：1.4592 - 4.1379

| 厚度 t (mm) | 100 kHz R_ac/R_dc 范围 | 400 kHz R_ac/R_dc 范围 | 全部频率 |
|---:|---|---|---|
| 0.1 | 1.1720 - 1.3801 | 1.4592 - 1.6981 | 1.1720 - 1.6981 |
| 0.35 | 1.5241 - 1.8017 | 2.4921 - 2.9519 | 1.5241 - 2.9519 |
| 0.5 | 1.7642 - 2.1149 | 3.3573 - 4.1379 | 1.7642 - 4.1379 |

| 宽度 w (mm) | 100 kHz R_ac/R_dc 范围 | 400 kHz R_ac/R_dc 范围 | 全部频率 |
|---:|---|---|---|
| 5 | 1.1720 - 1.7642 | 1.4592 - 3.3573 | 1.1720 - 3.3573 |
| 10 | 1.2687 - 1.9238 | 1.5662 - 3.7217 | 1.2687 - 3.7217 |
| 20 | 1.3801 - 2.1149 | 1.6981 - 4.1379 | 1.3801 - 4.1379 |

## 与 1-D 参考的偏差

- 定义：signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d, with f_r = R_ac / R_dc_analytic; symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], z=(1+j)*t/delta
- Re[(z/2)*coth(z/2)], z=(1+j)*t/delta：总体 +17.17% .. +91.58%；100 kHz +17.17% .. +80.92%；400 kHz +42.54% .. +91.58%
- Re[z*coth(z)], z=(1+j)*t/delta：总体 -29.83% .. +58.36%；100 kHz -25.10% .. +37.37%；400 kHz -29.83% .. +58.36%
- 落在两个 1-D 参考之间的 case：10/18（信息性指标，不作门控）
- 未落在区间内的 case：w5mm_t0p1mm_f100khz, w5mm_t0p1mm_f400khz, w20mm_t0p1mm_f100khz, w20mm_t0p1mm_f400khz, w20mm_t0p35mm_f100khz, w10mm_t0p1mm_f100khz, w10mm_t0p1mm_f400khz, w10mm_t0p35mm_f100khz

## 逐 case 结果

| case | w(mm) | t(mm) | f(kHz) | 节点/单元 | R_ac (Ω) | R_ac/R_dc | 1D 对称 | Dowell m=1 | vs 对称 | vs Dowell | KCL残差 | 功率残差 | raw(B) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| w5mm_t0p1mm_f100khz | 5 | 0.1 | 100 | 7376/14507 | 0.040412 | 1.1720 | 1.0003 | 1.0047 | +17.17% | +16.66% | 0.0e+00 | 3.1e-11 | 1059796 |
| w5mm_t0p1mm_f400khz | 5 | 0.1 | 400 | 7376/14507 | 0.050312 | 1.4592 | 1.0047 | 1.0723 | +45.24% | +36.08% | 0.0e+00 | 5.7e-10 | 1060282 |
| w5mm_t0p35mm_f100khz | 5 | 0.35 | 100 | 10698/21151 | 0.015014 | 1.5241 | 1.0429 | 1.5408 | +46.14% | -1.09% | 0.0e+00 | 1.6e-10 | 1555521 |
| w5mm_t0p35mm_f400khz | 5 | 0.35 | 400 | 10698/21151 | 0.024551 | 2.4921 | 1.5408 | 3.3606 | +61.74% | -25.84% | 0.0e+00 | 8.8e-10 | 1556154 |
| w5mm_t0p5mm_f100khz | 5 | 0.5 | 100 | 12911/25578 | 0.012166 | 1.7642 | 1.1690 | 2.3553 | +50.92% | -25.10% | 0.0e+00 | 4.3e-10 | 1888696 |
| w5mm_t0p5mm_f400khz | 5 | 0.5 | 400 | 12911/25578 | 0.023152 | 3.3573 | 2.3553 | 4.7846 | +42.54% | -29.83% | 0.0e+00 | 1.3e-09 | 1889281 |
| w20mm_t0p1mm_f100khz | 20 | 0.1 | 100 | 16617/32996 | 0.011897 | 1.3801 | 1.0003 | 1.0047 | +37.97% | +37.37% | 0.0e+00 | 8.7e-10 | 2469096 |
| w20mm_t0p1mm_f400khz | 20 | 0.1 | 400 | 16617/32996 | 0.014638 | 1.6981 | 1.0047 | 1.0723 | +69.02% | +58.36% | 0.0e+00 | 3.0e-09 | 2470053 |
| w20mm_t0p35mm_f100khz | 20 | 0.35 | 100 | 30400/60556 | 0.0044374 | 1.8017 | 1.0429 | 1.5408 | +72.76% | +16.93% | 0.0e+00 | 1.4e-09 | 4590099 |
| w20mm_t0p35mm_f400khz | 20 | 0.35 | 400 | 30400/60556 | 0.00727 | 2.9519 | 1.5408 | 3.3606 | +91.58% | -12.16% | 0.0e+00 | 4.6e-09 | 4591227 |
| w20mm_t0p5mm_f100khz | 20 | 0.5 | 100 | 38317/76396 | 0.0036461 | 2.1149 | 1.1690 | 2.3553 | +80.92% | -10.21% | 0.0e+00 | 3.7e-09 | 5777672 |
| w20mm_t0p5mm_f400khz | 20 | 0.5 | 400 | 38317/76396 | 0.0071338 | 4.1379 | 2.3553 | 4.7846 | +75.68% | -13.51% | 0.0e+00 | 3.8e-10 | 5778790 |
| w10mm_t0p1mm_f100khz | 10 | 0.1 | 100 | 10555/20860 | 0.021872 | 1.2687 | 1.0003 | 1.0047 | +26.83% | +26.28% | 0.0e+00 | 1.1e-10 | 1533295 |
| w10mm_t0p1mm_f400khz | 10 | 0.1 | 400 | 10555/20860 | 0.027001 | 1.5662 | 1.0047 | 1.0723 | +55.89% | +46.06% | 0.0e+00 | 3.1e-10 | 1533979 |
| w10mm_t0p35mm_f100khz | 10 | 0.35 | 100 | 17191/34131 | 0.008116 | 1.6477 | 1.0429 | 1.5408 | +57.99% | +6.94% | 0.0e+00 | 6.3e-10 | 2554695 |
| w10mm_t0p35mm_f400khz | 10 | 0.35 | 400 | 17191/34131 | 0.013267 | 2.6934 | 1.5408 | 3.3606 | +74.80% | -19.85% | 0.0e+00 | 1.5e-09 | 2555513 |
| w10mm_t0p5mm_f100khz | 10 | 0.5 | 100 | 21336/42424 | 0.0066332 | 1.9238 | 1.1690 | 2.3553 | +64.57% | -18.32% | 0.0e+00 | 1.1e-09 | 3177090 |
| w10mm_t0p5mm_f400khz | 10 | 0.5 | 400 | 21336/42424 | 0.012832 | 3.7217 | 2.3553 | 4.7846 | +58.01% | -22.21% | 0.0e+00 | 3.7e-10 | 3177958 |

## 校验与趋势

- 逐 case 门控：通过 18/18（已解 18）；最大 KCL 电流残差 0.00e+00（限值 1e-05），最大块电流 KCL 残差 4.47e-11（限值 1e-05），最大功率恒等式残差 4.64e-09（限值 1e-05）
- 频率单调性（同 w、t 下 400 kHz 的 R_ac/R_dc > 100 kHz）：9/9 对满足，all_ok=True
- 宽度趋势（同 t、f 下越窄 R_ac/R_dc 不更小，容差 1e-06）：0/12 对满足，all_ok=False
  - 未满足：t=0.1 mm, f=100 kHz, w=5 vs 10 mm: 1.1720 vs 1.2687
  - 未满足：t=0.1 mm, f=100 kHz, w=10 vs 20 mm: 1.2687 vs 1.3801
  - 未满足：t=0.1 mm, f=400 kHz, w=5 vs 10 mm: 1.4592 vs 1.5662
  - 未满足：t=0.1 mm, f=400 kHz, w=10 vs 20 mm: 1.5662 vs 1.6981
  - 未满足：t=0.35 mm, f=100 kHz, w=5 vs 10 mm: 1.5241 vs 1.6477
  - 未满足：t=0.35 mm, f=100 kHz, w=10 vs 20 mm: 1.6477 vs 1.8017
  - 未满足：t=0.35 mm, f=400 kHz, w=5 vs 10 mm: 2.4921 vs 2.6934
  - 未满足：t=0.35 mm, f=400 kHz, w=10 vs 20 mm: 2.6934 vs 2.9519
  - 未满足：t=0.5 mm, f=100 kHz, w=5 vs 10 mm: 1.7642 vs 1.9238
  - 未满足：t=0.5 mm, f=100 kHz, w=10 vs 20 mm: 1.9238 vs 2.1149
  - 未满足：t=0.5 mm, f=400 kHz, w=5 vs 10 mm: 3.3573 vs 3.7217
  - 未满足：t=0.5 mm, f=400 kHz, w=10 vs 20 mm: 3.7217 vs 4.1379
- 实际观测方向（同 t、f 下越宽 R_ac/R_dc 不更小，容差 1e-06）：12/12 对满足，all_ok=True
  - 解读：预先假设“越窄边缘拥挤越大”与本模型真实 FEMM 数据相反；固定厚度下，孤立铜箔的 2-D 场使 R_ac/R_dc 随宽度增大而增大（宽箔更接近单侧 Dowell m=1，窄箔更接近双面对称 1-D 平板）。1-D 对称解对应沿宽度均匀的反向表面场，孤立 2-D 铜箔沿宽度存在边缘拥挤，因此不能把 1-D 当作 2-D 真值；该趋势只适用于本扫描的孤立铜箔模型。
- 网格规模：节点 7376–38317，单元 14507–76396（18 个已解 case）
- V0.1.3 基准 `ac_magnetics_probe.json/.md` 只读未改动：unchanged=True（sha256 前后记录于 JSON）；重叠点（同 w、t，基准铜网格与本次不同）max |rel diff| = 4.10e-03
  - w10mm_t0p5mm_f100khz：扫描 0.00663317 Ω vs 基准 0.00662187 Ω，差 +0.17%
  - w10mm_t0p5mm_f400khz：扫描 0.0128325 Ω vs 基准 0.0127801 Ω，差 +0.41%

## 原始文件与清理

- 临时目录 `D:\Temp\19863\opencode\femm_ac_foil_scan_tmp`（运行子目录 `run_54ipwybm`）：36 个 .fem/.ans 文件，共 49219197 字节（46.94 MiB）；全部删除：`True`；运行目录仍存在：`False`；临时根目录已删除：`True`；临时根目录仍存在：`False`
- 每个 case 的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].raw_files` 及 `raw_cleanup.files`。

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.
- No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary closes the return flux, so winding-window proximity effect is not represented.
- One fixed air box (30.0 mm x 20.0 mm) for every width: lateral clearance is 5.0 mm for w = 20.0 mm but 12.5 mm for w = 5.0 mm, so width trends include this box-relative geometry and are not an infinite free-space strip.
- Single fixed copper block mesh 0.020 mm and air mesh 0.500 mm for all cases (= t/5 for t = 0.1 mm, t/25 for t = 0.5 mm); no per-case mesh-convergence study, so mesh noise is not bounded per case.
- R_dc is the 0 Hz analytic value rho*depth/(w*t) (rho fixed at the 20 degC copper constant); no separate DC FEMM solve is run for each grid point and no thermal or temperature-rise effect is modeled.
- 1-D references assume an infinite-width foil (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z]); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and 'between 1-D brackets' is informational, not a gating condition.
- Each case is one monochromatic FEMM time-harmonic solve at a single frequency (100 or 400 kHz), not a continuous frequency sweep; absolute agreement with experiment is not established here.
- L2_FEMM_2D_AC research scan for later Dowell/1-D/Maxwell comparison only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here) and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed and deleted after the scan; only the manifest in raw_cleanup (and each case.raw_files) is kept, so re-inspection needs a script rerun.
