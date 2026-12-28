# FEMM 2-D 交流单铜箔温度/频点敏感性扫描（temperature_sweep_v016，L2）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 14/14 planned case(s) (12 primary temperature/frequency grid + 2 mesh-noise); every recorded case passed per-case gating checks (finite positive values, R_ac >= R_dc(T), non-negative loss/reactance, prescribed-current KCL, block-current KCL, power identity) and the gating trend checks (R_dc and R_ac increasing with T; R_ac increasing with frequency). VERIFIED_LIVE_AC covers only this bounded 2-D single-foil temperature study model.
- 生成时间（UTC）：`2026-12-28T13:32:50.732801+00:00`；总耗时 189.2 s（case 求解阶段 51.8 s；会话/锁等待及 FEMM 启动 136.8 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；每个 case 调用真实 `ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁，未手动加锁）
- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外侧 `A = 0`；温度只通过均匀等温线性电阻率 ρ(T) 进入求解，无热网络/自热；**L2 研究敏感性数据，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**
- 数据：`temperature_sweep_v016.json`（同目录）；本文件由 `scripts/run_femm_ac_temperature_v016.py` 根据该 JSON 自动生成

## 扫描网格、温度模型与模型设置

- 请求网格：截面 (w × t) ∈ {10×0.5, 5×0.1} mm × 温度 T ∈ {20, 60, 100} °C × 频率 f ∈ {100, 400} kHz → 主网格 12 个 case；另加网格噪声 2 个 case；计划共 14 个
- 实际记录：14/14（求解成功 14，通过校验 14，跳过 0）；选择规则：full requested 14-case grid executed (12 primary temperature/frequency cases + 2 mesh-noise cases)
- 计划顺序：primary grid first: section -> temperature -> frequency; then mesh-noise cases (section -> finer mesh at mesh_noise temperature/frequency)
- 几何：铜箔截面 10 × 0.5 mm, 5 × 0.1 mm，居中于 30 mm × 20 mm 空气盒（半宽 15 / 半高 10 mm）；depth = 1 m；外边界 A = 0
- ρ(T) 公式：`rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))`，ρ20 = 1.724e-08 Ω·m（20 °C），α20 = 0.00393 /K；直接复用 `planarmag.analytical.conductor.copper_resistivity`；μr = 1；FEMM `Cduct` = 1/ρ(T) 换算为 MS/m

| T (°C) | ρ(T)/ρ20 | ρ(T) (Ω·m) | σ(T) (MS/m) |
|---:|---:|---:|---:|
| 20 | 1.000000 | 1.724000e-08 | 58.0046 |
| 60 | 1.157200 | 1.995013e-08 | 50.1250 |
| 100 | 1.314400 | 2.266026e-08 | 44.1301 |

- 激励：串联单匝电路，峰值电流 1 A（实数相量）；`R_dc(T) = ρ(T)·depth/(w·t)` 为 0 Hz 解析值（不另做 DC FEMM 求解）
- 网格/求解：主网格铜箔块固定 0.02 mm，空气 0.5 mm；网格噪声档 0.015 mm（100 °C / 400 kHz，每截面 1 例）；精度 1e-09，最小角 30°，acsolver=0

## 汇总：R_ac/R_dc、R_ac 与 R_dc(T) 范围

- 主网格 R_ac/R_dc 总体：1.1298 - 3.7217
  - 100 kHz：1.1298 - 1.9238
  - 400 kHz：1.3920 - 3.7217
- 主网格 R_ac 总体：0.0066 - 0.0631 Ω；逐温度：
  - T = 20 °C：R_ac 0.0066 - 0.0503 Ω；R_ac/R_dc 1.1720 - 3.7217
  - T = 60 °C：R_ac 0.0073 - 0.0568 Ω；R_ac/R_dc 1.1489 - 3.4415
  - T = 100 °C：R_ac 0.0080 - 0.0631 Ω；R_ac/R_dc 1.1298 - 3.2130

## 温度/频点趋势（ρ(T) 对 R_ac/R_dc 与绝对 R_ac 的影响）

| 截面 (mm) | f (kHz) | T 范围 (°C) | R_dc 变化 | R_ac 变化 | R_ac/R_dc 变化 | 1-D 对称 F 变化 | 备注 |
|---|---:|---|---:|---:|---:|---:|---|
| 10×0.5 | 100 | 20→100 | +31.44% | +20.36% | -8.43% | -5.83% | 比值 R_ac/R_dc 0.9157× |
| 10×0.5 | 400 | 20→100 | +31.44% | +13.47% | -13.67% | -15.12% | 比值 R_ac/R_dc 0.8633× |
| 5×0.1 | 100 | 20→100 | +31.44% | +26.71% | -3.60% | -0.01% | 比值 R_ac/R_dc 0.9640× |
| 5×0.1 | 400 | 20→100 | +31.44% | +25.39% | -4.60% | -0.19% | 比值 R_ac/R_dc 0.9540× |

- R_dc(T) 随温度严格递增：8/8 对满足，all_ok=True（门控）
- 绝对 R_ac 随温度严格递增：8/8 对满足，all_ok=True（门控）
- R_ac/R_dc 随温度递减（观测方向，非门控）：8/8 对满足，all_ok=True
- 同 (截面, T) 下 R_ac 随频率递增：6/6 对满足，all_ok=True；R_ac/R_dc 随频率递增 6/6 对满足
- 最低→最高温度（20→100 °C）相对变化范围：R_dc +31.44%..+31.44%；R_ac +13.47%..+26.71%（w10mm_t0p5mm@400khz / w5mm_t0p1mm@100khz）

## 逐 case 真实求解结果（FEMM 复电路读数）

| case | 截面(mm) | T(°C) | f(kHz) | 网格(mm) | 节点/单元 | R_dc(T) (mΩ) | R_ac (mΩ) | X (mΩ) | R_ac/R_dc | vs 对称1-D | vs Dowell | Re(V) (V) | Im(V) (V) | 耗时(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| w10mm_t0p5mm_f100khz_T20C | 10×0.5 | 20 | 100 | 0.020 | 21336/42424 | 3.4480 | 6.6332 | 197.3541 | 1.9238 | +64.57% | -18.32% | 0.00663317 | 0.197354 | 6.22 |
| w10mm_t0p5mm_f400khz_T20C | 10×0.5 | 20 | 400 | 0.020 | 21336/42424 | 3.4480 | 12.8325 | 780.2744 | 3.7217 | +58.01% | -22.21% | 0.0128325 | 0.780274 | 4.49 |
| w10mm_t0p5mm_f100khz_T60C | 10×0.5 | 60 | 100 | 0.020 | 21336/42424 | 3.9900 | 7.3108 | 197.6157 | 1.8323 | +62.36% | -15.18% | 0.00731081 | 0.197616 | 5.08 |
| w10mm_t0p5mm_f400khz_T60C | 10×0.5 | 60 | 400 | 0.020 | 21336/42424 | 3.9900 | 13.7316 | 781.2084 | 3.4415 | +59.31% | -22.63% | 0.0137316 | 0.781208 | 5.37 |
| w10mm_t0p5mm_f100khz_T100C | 10×0.5 | 100 | 100 | 0.020 | 21336/42424 | 4.5321 | 7.9837 | 197.8553 | 1.7616 | +60.02% | -11.89% | 0.00798371 | 0.197855 | 6.17 |
| w10mm_t0p5mm_f400khz_T100C | 10×0.5 | 100 | 400 | 0.020 | 21336/42424 | 4.5321 | 14.5615 | 782.0421 | 3.2130 | +60.71% | -23.04% | 0.0145615 | 0.782042 | 4.89 |
| w5mm_t0p1mm_f100khz_T20C | 5×0.1 | 20 | 100 | 0.020 | 7376/14507 | 34.4800 | 40.4119 | 292.2045 | 1.1720 | +17.17% | +16.66% | 0.0404119 | 0.292204 | 1.47 |
| w5mm_t0p1mm_f400khz_T20C | 5×0.1 | 20 | 400 | 0.020 | 7376/14507 | 34.4800 | 50.3123 | 1147.7256 | 1.4592 | +45.24% | +36.08% | 0.0503123 | 1.14773 | 1.46 |
| w5mm_t0p1mm_f100khz_T60C | 5×0.1 | 60 | 100 | 0.020 | 7376/14507 | 39.9003 | 45.8397 | 292.9587 | 1.1489 | +14.86% | +14.49% | 0.0458397 | 0.292959 | 1.54 |
| w5mm_t0p1mm_f400khz_T60C | 5×0.1 | 60 | 400 | 0.020 | 7376/14507 | 39.9003 | 56.7599 | 1149.2352 | 1.4225 | +41.76% | +34.92% | 0.0567599 | 1.14924 | 1.72 |
| w5mm_t0p1mm_f100khz_T100C | 5×0.1 | 100 | 100 | 0.020 | 7376/14507 | 45.3205 | 51.2048 | 293.6238 | 1.1298 | +12.96% | +12.68% | 0.0512048 | 0.293624 | 1.63 |
| w5mm_t0p1mm_f400khz_T100C | 5×0.1 | 100 | 400 | 0.020 | 7376/14507 | 45.3205 | 63.0884 | 1150.6755 | 1.3920 | +38.83% | +33.54% | 0.0630884 | 1.15068 | 1.79 |
| w10mm_t0p5mm_f400khz_T100C_mesh0p015mm | 10×0.5 | 100 | 400 | 0.015 | 32734/65219 | 4.5321 | 14.5118 | 782.1683 | 3.2020 | +60.16% | -23.30% | 0.0145118 | 0.782168 | 7.66 |
| w5mm_t0p1mm_f400khz_T100C_mesh0p015mm | 5×0.1 | 100 | 400 | 0.015 | 8805/17363 | 45.3205 | 62.9479 | 1151.1243 | 1.3889 | +38.52% | +33.25% | 0.0629479 | 1.15112 | 2.28 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`；`R_ac = Re(V/I)`，`X = Im(V/I)`；表格中 Re(V)/Im(V) 为复电压（V，激励电流约 1+0j A），完整复 I/V/flux 见 JSON `cases[].circuit`。`mo_blockintegral(4)` 为时间平均电阻损耗 `0.5·Re(V·I*)`。

## 与 1-D / Dowell 的偏差（解析参考，不作门控）

- 定义：signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d, with f_r = R_ac / R_dc(T); symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], z=(1+j)*t/delta, delta=sqrt(rho(T)/(pi*f*mu0*mu_r)) evaluated at the case temperature
- 相对对称双面 1-D 平板（Re[(z/2)*coth(z/2)], z=(1+j)*t/delta(rho(T))）：总体 +12.96% .. +64.57%；100 kHz +12.96% .. +64.57%；400 kHz +38.83% .. +60.71%；T=20 °C +17.17% .. +64.57%；T=60 °C +14.86% .. +62.36%；T=100 °C +12.96% .. +60.71%
- 相对单面 Dowell m=1（Re[z*coth(z)], z=(1+j)*t/delta(rho(T))）：总体 -23.04% .. +36.08%；100 kHz -18.32% .. +16.66%；400 kHz -23.04% .. +36.08%；T=20 °C -22.21% .. +36.08%；T=60 °C -22.63% .. +34.92%；T=100 °C -23.04% .. +33.54%
- 落在两个 1-D 参考之间的主网格 case：6/12（信息性指标）
- 未落在区间内的 case：w5mm_t0p1mm_f100khz_T20C, w5mm_t0p1mm_f400khz_T20C, w5mm_t0p1mm_f100khz_T60C, w5mm_t0p1mm_f400khz_T60C, w5mm_t0p1mm_f100khz_T100C, w5mm_t0p1mm_f400khz_T100C

## 校验、网格噪声与 v014 一致性

- 逐 case 门控：通过 14/14（已解 14，主网格 12/12）；最大 KCL 电流残差 0.00e+00（限值 1e-05），最大块电流 KCL 残差 3.32e-11（限值 1e-05），最大功率恒等式残差 1.99e-09（限值 1e-05）；R_dc 解析式最大相对偏差 0.00e+00，σ=1/ρ 最大相对偏差 0.00e+00
- 网格规模：节点 7376–32734，单元 14507–65219（14 个已解 case）
- 网格噪声说明（非门控；100 °C / 400 kHz；基准 0.02 mm vs 加密 0.015 mm；容差 1%）：最大 |ΔR_ac| = +0.343%，全部在容差内：True
  - w10mm_t0p5mm (10×0.5 mm)：R_ac 14.5615 mΩ（21336 节点）vs 14.5118 mΩ（32734 节点），相差 +0.343%
  - w5mm_t0p1mm (5×0.1 mm)：R_ac 63.0884 mΩ（7376 节点）vs 62.9479 mΩ（8805 节点），相差 +0.223%
- v014 只读参考未改动：unchanged=True（sha256 前后记录于 JSON）；重叠 20 °C 主网格 case：4 个，max |ΔR_ac| = +0.000%（一致性阈值 0.5%）
  - w10mm_t0p5mm_f100khz：v016 6.6332 mΩ（21336 节点）vs v014 6.6332 mΩ（21336 节点），Δ +0.0000%
  - w10mm_t0p5mm_f400khz：v016 12.8325 mΩ（21336 节点）vs v014 12.8325 mΩ（21336 节点），Δ +0.0000%
  - w5mm_t0p1mm_f100khz：v016 40.4119 mΩ（7376 节点）vs v014 40.4119 mΩ（7376 节点），Δ +0.0000%
  - w5mm_t0p1mm_f400khz：v016 50.3123 mΩ（7376 节点）vs v014 50.3123 mΩ（7376 节点），Δ +0.0000%

## 原始文件与清理

- 临时目录 `D:\Temp\19863\opencode\femm_ac_temperature_tmp`（运行子目录 `run_8h5xmxzk`）：28 个 .fem/.ans 文件，共 31629183 字节（30.16 MiB）；全部删除：`True`；运行目录仍存在：`False`；临时根目录已删除：`True`；临时根目录仍存在：`False`；清理完成：`True`
- 每个 case 的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].raw_files` 及 `raw_cleanup.files`。

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.
- No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary (30.0 mm x 20.0 mm) closes the return flux, so winding-window proximity effect is not represented.
- Temperature enters ONLY as a uniform, isothermal, linear resistivity rho(T) = rho20*(1 + alpha20*(T - 20 degC)) with rho20 = 1.724e-08 ohm*m and alpha20 = 0.00393 /K (reused copper_resistivity). No self-heating, thermal network, temperature gradient, or temperature dependence of any other property is modeled; the 3 temperatures are prescribed isothermal model inputs, not measured or predicted winding temperatures.
- Only 2 representative cross-sections (10x0.5 mm, 5x0.1 mm) x temperatures {20/60/100} degC x frequencies {100/400} kHz are solved; other v014 grid points are not re-solved across temperature, so trends are established only for these sections.
- 1 MHz was not executed (time box); each case is one monochromatic FEMM time-harmonic solve at a single frequency, not a continuous frequency sweep.
- Primary cases use one fixed copper block mesh 0.020 mm for every section (t/25 for t = 0.5 mm, t/5 for t = 0.1 mm) and air mesh 0.500 mm; only one extra two-mesh noise indication (0.015 mm vs 0.020 mm at 100 degC / 400 kHz, one per section) is run, so mesh noise is NOT bounded per case or per temperature and the 0.02 mm mesh is relatively coarse for the 0.1 mm foil.
- R_dc(T) is the analytic 0 Hz value rho(T)*depth/(w*t); no separate DC FEMM solve is run at each temperature. R_ac/R_dc therefore comes from the FEMM 2-D eddy-current impedance at fixed frequency with temperature-adjusted conductivity (skin depth grows as sqrt(rho(T)), so penetration ratio t/delta shrinks).
- 1-D references assume an infinite-width foil (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z], evaluated at rho(T)); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and 'between 1-D brackets' is informational, not gating.
- Fixed 1 A peak current: the problem is linear so R_ac is current-independent; resistive self-heating at 1 A is negligible and not modeled. No experimental (L4) validation is performed.
- L2_FEMM_2D_AC research sensitivity study only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here) and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed (SHA-256) and deleted after the study; only the manifest in raw_cleanup (and each case.raw_files) is kept, so re-inspection needs a script rerun.
