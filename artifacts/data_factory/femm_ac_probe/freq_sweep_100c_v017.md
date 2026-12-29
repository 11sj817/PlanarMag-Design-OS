# FEMM 2-D 交流单铜箔 100 °C 等温宽频扫描（freq_sweep_100c_v017，L2）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved 16/16 planned case(s) (14 primary 100 degC frequency grid + 2 mesh-noise); every recorded case passed per-case gating checks (finite positive values, R_ac >= R_dc(100 degC), non-negative loss/reactance, prescribed-current KCL, block-current KCL, power identity) and the gating frequency-monotonic trend checks (R_ac and R_ac/R_dc increasing with frequency). VERIFIED_LIVE_AC covers only this bounded 2-D single-foil 100 degC isothermal frequency-sweep model.
- 生成时间（UTC）：`2026-12-29T02:26:29.512179+00:00`；总耗时 207.8 s（case 求解阶段 31.3 s；会话/锁等待及 FEMM 启动 176.3 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；每个 case 调用真实 `ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁，未手动加锁）
- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外侧 `A = 0`；温度固定 100 °C，只通过均匀等温线性电阻率 ρ(100 °C) 进入求解，无热网络/自热；**L2 研究频扫数据，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**
- 数据：`freq_sweep_100c_v017.json`（同目录）；本文件由 `scripts/run_femm_ac_freq_sweep_100c_v017.py` 根据该 JSON 自动生成

## 扫描网格、温度模型与模型设置

- 请求网格：截面 (w × t) ∈ {10×0.5, 5×0.1} mm × 温度 T = 100 °C（固定等温）× 频率 f ∈ {25, 50, 100, 200, 400, 800, 1000} kHz → 主网格 14 个 case；另加网格噪声 2 个 case；计划共 16 个
- 实际记录：16/16（求解成功 16，通过校验 16，跳过 0）；选择规则：full requested 16-case grid executed (14 primary 100 degC frequency cases + 2 mesh-noise cases)
- 计划顺序：primary grid first: section -> frequency (ascending); then mesh-noise cases (section -> finer mesh at mesh_noise frequency)
- 几何：铜箔截面 10 × 0.5 mm, 5 × 0.1 mm，居中于 30 mm × 20 mm 空气盒（半宽 15 / 半高 10 mm）；depth = 1 m；外边界 A = 0
- ρ(T) 公式：`rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))`，ρ20 = 1.724e-08 Ω·m（20 °C），α20 = 0.00393 /K；直接复用 `planarmag.analytical.conductor.copper_resistivity(100)`；μr = 1；FEMM `Cduct` = 1/ρ(100 °C) 换算为 MS/m

| T (°C) | ρ(T)/ρ20 | ρ(T) (Ω·m) | σ(T) (MS/m) |
|---:|---:|---:|---:|
| 100 | 1.314400 | 2.2660256000e-08 | 44.1301 |

- 激励：串联单匝电路，峰值电流 1 A（实数相量）；`R_dc(100 °C) = ρ(100)·depth/(w·t)` 为 0 Hz 解析值（不另做 DC FEMM 求解）
- 网格/求解：主网格铜箔块固定 0.02 mm，空气 0.5 mm；网格噪声档 0.015 mm（100 °C / 400 kHz，每截面 1 例）；精度 1e-09，最小角 30°，acsolver=0；时间盒 240.0 s（case 求解阶段）

## 汇总：R_ac/R_dc、R_ac 与 R_dc(100 °C) 范围

- 主网格 R_ac/R_dc 总体：1.0152 - 5.1761
  - 25 kHz：1.0152 - 1.2939
  - 50 kHz：1.0509 - 1.4790
  - 100 kHz：1.1298 - 1.7616
  - 200 kHz：1.2461 - 2.2692
  - 400 kHz：1.3920 - 3.2130
  - 800 kHz：1.5765 - 4.6277
  - 1000 kHz：1.6480 - 5.1761
  - 截面 w10mm_t0p5mm：R_ac/R_dc 1.2939 - 5.1761；R_ac 0.0059 - 0.0235 Ω
  - 截面 w5mm_t0p1mm：R_ac/R_dc 1.0152 - 1.6480；R_ac 0.0460 - 0.0747 Ω
- 主网格 R_ac 总体：0.0059 - 0.0747 Ω；R_dc(100 °C)：0.0045 - 0.0453 Ω
  - 截面 w10mm_t0p5mm：R_dc(100 °C) = 4.5321 mΩ
  - 截面 w5mm_t0p1mm：R_dc(100 °C) = 45.3205 mΩ

## 逐 case 真实求解结果（FEMM 复电路读数）

| case | 截面(mm) | f(kHz) | 网格(mm) | 节点/单元 | R_dc(100°C) (mΩ) | R_ac (mΩ) | X (mΩ) | R_ac/R_dc | Re(V) (V) | Im(V) (V) | 耗时(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| w10mm_t0p5mm_f25khz_T100C | 10×0.5 | 25 | 0.020 | 21336/42424 | 4.5321 | 5.8639 | 50.4366 | 1.2939 | 0.00586392 | 0.0504366 | 2.10 |
| w10mm_t0p5mm_f50khz_T100C | 10×0.5 | 50 | 0.020 | 21336/42424 | 4.5321 | 6.7031 | 99.7221 | 1.4790 | 0.00670307 | 0.0997221 | 4.99 |
| w10mm_t0p5mm_f100khz_T100C | 10×0.5 | 100 | 0.020 | 21336/42424 | 4.5321 | 7.9837 | 197.8553 | 1.7616 | 0.00798371 | 0.197855 | 2.42 |
| w10mm_t0p5mm_f200khz_T100C | 10×0.5 | 200 | 0.020 | 21336/42424 | 4.5321 | 10.2840 | 393.2995 | 2.2692 | 0.010284 | 0.393299 | 1.81 |
| w10mm_t0p5mm_f400khz_T100C | 10×0.5 | 400 | 0.020 | 21336/42424 | 4.5321 | 14.5615 | 782.0421 | 3.2130 | 0.0145615 | 0.782042 | 3.64 |
| w10mm_t0p5mm_f800khz_T100C | 10×0.5 | 800 | 0.020 | 21336/42424 | 4.5321 | 20.9728 | 1555.6605 | 4.6277 | 0.0209728 | 1.55566 | 3.33 |
| w10mm_t0p5mm_f1000khz_T100C | 10×0.5 | 1000 | 0.020 | 21336/42424 | 4.5321 | 23.4583 | 1941.7972 | 5.1761 | 0.0234583 | 1.9418 | 1.82 |
| w5mm_t0p1mm_f25khz_T100C | 5×0.1 | 25 | 0.020 | 7376/14507 | 45.3205 | 46.0076 | 74.5986 | 1.0152 | 0.0460076 | 0.0745986 | 0.86 |
| w5mm_t0p1mm_f50khz_T100C | 5×0.1 | 50 | 0.020 | 7376/14507 | 45.3205 | 47.6252 | 148.3954 | 1.0509 | 0.0476252 | 0.148395 | 0.75 |
| w5mm_t0p1mm_f100khz_T100C | 5×0.1 | 100 | 0.020 | 7376/14507 | 45.3205 | 51.2048 | 293.6238 | 1.1298 | 0.0512048 | 0.293624 | 0.71 |
| w5mm_t0p1mm_f200khz_T100C | 5×0.1 | 200 | 0.020 | 7376/14507 | 45.3205 | 56.4718 | 580.3991 | 1.2461 | 0.0564718 | 0.580399 | 0.69 |
| w5mm_t0p1mm_f400khz_T100C | 5×0.1 | 400 | 0.020 | 7376/14507 | 45.3205 | 63.0884 | 1150.6755 | 1.3920 | 0.0630884 | 1.15068 | 1.24 |
| w5mm_t0p1mm_f800khz_T100C | 5×0.1 | 800 | 0.020 | 7376/14507 | 45.3205 | 71.4457 | 2288.2482 | 1.5765 | 0.0714457 | 2.28825 | 1.60 |
| w5mm_t0p1mm_f1000khz_T100C | 5×0.1 | 1000 | 0.020 | 7376/14507 | 45.3205 | 74.6897 | 2856.4669 | 1.6480 | 0.0746897 | 2.85647 | 1.41 |
| w10mm_t0p5mm_f400khz_T100C_mesh0p015mm | 10×0.5 | 400 | 0.015 | 32734/65219 | 4.5321 | 14.5118 | 782.1683 | 3.2020 | 0.0145118 | 0.782168 | 2.93 |
| w5mm_t0p1mm_f400khz_T100C_mesh0p015mm | 5×0.1 | 400 | 0.015 | 8805/17363 | 45.3205 | 62.9479 | 1151.1243 | 1.3889 | 0.0629479 | 1.15112 | 0.96 |

约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`；`R_ac = Re(V/I)`，`X = Im(V/I)`；表格中 Re(V)/Im(V) 为复电压（V，激励电流约 1+0j A），完整复 I/V/flux 见 JSON `cases[].circuit`。`mo_blockintegral(4)` 为时间平均电阻损耗 `0.5·Re(V·I*)`。

## 频率趋势与 1-D / Dowell 偏差（100 °C 等温，解析参考不作门控）

- 1-D 偏差定义：signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d, with f_r = R_ac / R_dc(100 degC); symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], z=(1+j)*t/delta, delta=sqrt(rho(100 degC)/(pi*f*mu0*mu_r))
- 相对对称双面 1-D 平板（Re[(z/2)*coth(z/2)], z=(1+j)*t/delta(rho(100 degC))）：总体 +1.51% .. +67.13%；25 kHz +1.51% .. +28.54%；50 kHz +5.08% .. +44.15%；100 kHz +12.96% .. +60.02%；200 kHz +24.52% .. +67.13%；400 kHz +38.83% .. +60.71%；800 kHz +55.97% .. +56.32%；1000 kHz +56.32% .. +62.09%
- 相对单面 Dowell m=1（Re[z*coth(z)], z=(1+j)*t/delta(rho(100 degC))）：总体 -23.35% .. +35.80%；25 kHz +1.50% .. +17.53%；50 kHz +5.01% .. +8.93%；100 kHz -11.89% .. +12.68%；200 kHz -23.35% .. +23.28%；400 kHz -23.04% .. +33.54%；800 kHz -21.60% .. +35.80%；1000 kHz -21.57% .. +32.69%
- 落在两个 1-D 参考之间的主网格 case：5/14（信息性指标）
- 未落在区间内的 case：w10mm_t0p5mm_f25khz_T100C, w10mm_t0p5mm_f50khz_T100C, w5mm_t0p1mm_f25khz_T100C, w5mm_t0p1mm_f50khz_T100C, w5mm_t0p1mm_f100khz_T100C, w5mm_t0p1mm_f200khz_T100C, w5mm_t0p1mm_f400khz_T100C, w5mm_t0p1mm_f800khz_T100C, w5mm_t0p1mm_f1000khz_T100C

| 截面 (mm) | f (kHz) | δ (µm) | t/δ | FEMM R_ac/R_dc | 1-D 对称双面 | Dowell m=1 | vs 对称 1-D | vs Dowell | 夹在 1-D 区间 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 10×0.5 | 25 | 479.16 | 1.043 | 1.2939 | 1.0066 | 1.1008 | +28.54% | +17.53% | 否 |
| 10×0.5 | 50 | 338.82 | 1.476 | 1.4790 | 1.0261 | 1.3578 | +44.15% | +8.93% | 否 |
| 10×0.5 | 100 | 239.58 | 2.087 | 1.7616 | 1.1008 | 1.9993 | +60.02% | -11.89% | 是 |
| 10×0.5 | 200 | 169.41 | 2.951 | 2.2692 | 1.3578 | 2.9604 | +67.13% | -23.35% | 是 |
| 10×0.5 | 400 | 119.79 | 4.174 | 3.2130 | 1.9993 | 4.1748 | +60.71% | -23.04% | 是 |
| 10×0.5 | 800 | 84.70 | 5.903 | 4.6277 | 2.9604 | 5.9029 | +56.32% | -21.60% | 是 |
| 10×0.5 | 1000 | 75.76 | 6.600 | 5.1761 | 3.3111 | 6.5996 | +56.32% | -21.57% | 是 |
| 5×0.1 | 25 | 479.16 | 0.209 | 1.0152 | 1.0000 | 1.0002 | +1.51% | +1.50% | 否 |
| 5×0.1 | 50 | 338.82 | 0.295 | 1.0509 | 1.0000 | 1.0007 | +5.08% | +5.01% | 否 |
| 5×0.1 | 100 | 239.58 | 0.417 | 1.1298 | 1.0002 | 1.0027 | +12.96% | +12.68% | 否 |
| 5×0.1 | 200 | 169.41 | 0.590 | 1.2461 | 1.0007 | 1.0107 | +24.52% | +23.28% | 否 |
| 5×0.1 | 400 | 119.79 | 0.835 | 1.3920 | 1.0027 | 1.0424 | +38.83% | +33.54% | 否 |
| 5×0.1 | 800 | 84.70 | 1.181 | 1.5765 | 1.0107 | 1.1608 | +55.97% | +35.80% | 否 |
| 5×0.1 | 1000 | 75.76 | 1.320 | 1.6480 | 1.0167 | 1.2420 | +62.09% | +32.69% | 否 |

- 同截面 R_ac 随频率严格递增：12/12 对满足，all_ok=True（门控）
- 同截面 R_ac/R_dc 随频率严格递增：12/12 对满足，all_ok=True（门控）

| 截面 (mm) | 最低 f (kHz) | 最高 f (kHz) | R_ac/R_dc 最低→最高 | 比值增长倍数 | R_ac/R_dc 相对变化 | R_ac 增长倍数 | R_ac 相对变化 | 1-D 对称 F 增长倍数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10×0.5 | 25 | 1000 | 1.2939 → 5.1761 | 4.0004× | +300.04% | 4.0004× | +300.04% | 3.2895× |
| 5×0.1 | 25 | 1000 | 1.0152 → 1.6480 | 1.6234× | +62.34% | 1.6234× | +62.34% | 1.0167× |

- 最低→最高频率相对变化范围：R_ac +62.34%..+300.04%（w5mm_t0p1mm@25->1000khz / w10mm_t0p5mm@25->1000khz）；R_ac/R_dc +62.34%..+300.04%（w5mm_t0p1mm@25->1000khz / w10mm_t0p5mm@25->1000khz）
  - w10mm_t0p5mm 相邻频点：25→50 kHz: R_ac +14.31%, 比值 +14.31%；50→100 kHz: R_ac +19.11%, 比值 +19.11%；100→200 kHz: R_ac +28.81%, 比值 +28.81%；200→400 kHz: R_ac +41.59%, 比值 +41.59%；400→800 kHz: R_ac +44.03%, 比值 +44.03%；800→1000 kHz: R_ac +11.85%, 比值 +11.85%
  - w5mm_t0p1mm 相邻频点：25→50 kHz: R_ac +3.52%, 比值 +3.52%；50→100 kHz: R_ac +7.52%, 比值 +7.52%；100→200 kHz: R_ac +10.29%, 比值 +10.29%；200→400 kHz: R_ac +11.72%, 比值 +11.72%；400→800 kHz: R_ac +13.25%, 比值 +13.25%；800→1000 kHz: R_ac +4.54%, 比值 +4.54%

## 校验、网格噪声与复现对比

- 逐 case 门控：通过 16/16（已解 16，主网格 14/14）；最大 KCL 电流残差 0.00e+00（限值 1e-05），最大块电流 KCL 残差 1.63e-10（限值 1e-05），最大功率恒等式残差 1.99e-09（限值 1e-05）；R_dc 解析式最大相对偏差 0.00e+00，σ=1/ρ 最大相对偏差 0.00e+00
- 网格规模：节点 7376–32734，单元 14507–65219（16 个已解 case）
- 网格噪声说明（非门控；100 °C / 400 kHz；基准 0.02 mm vs 加密 0.015 mm；容差 1%）：最大 |ΔR_ac| = +0.343%，全部在容差内：True
  - w10mm_t0p5mm (10×0.5 mm)：R_ac 14.5615 mΩ（21336 节点）vs 14.5118 mΩ（32734 节点），相差 +0.343%
  - w5mm_t0p1mm (5×0.1 mm)：R_ac 63.0884 mΩ（7376 节点）vs 62.9479 mΩ（8805 节点），相差 +0.223%

- 与 v016（100 °C，100/400 kHz）复现：v016 只读参考未改动：unchanged=True（sha256 前后记录于 JSON）；重叠主网格 case：4 个，max |ΔR_ac| = +0.0000%（一致性阈值 0.5%）
  - v016 设置核对：0.02 mm 网格=True，0.5 mm 空气=True，depth 1 m=True，1 A peak=True，30×20 mm 盒=True，ρ(100 °C)=True（v016 2.2660256e-08 vs v017 2.2660256000e-08 Ω·m）
  - 主网格 w10mm_t0p5mm_f100khz_T100C：v017 7.9837 mΩ（21336 节点）vs v016 7.9837 mΩ（21336 节点），ΔR_ac +0.0000%，Δ(R_ac/R_dc) +0.0000%
  - 主网格 w10mm_t0p5mm_f400khz_T100C：v017 14.5615 mΩ（21336 节点）vs v016 14.5615 mΩ（21336 节点），ΔR_ac +0.0000%，Δ(R_ac/R_dc) +0.0000%
  - 主网格 w5mm_t0p1mm_f100khz_T100C：v017 51.2048 mΩ（7376 节点）vs v016 51.2048 mΩ（7376 节点），ΔR_ac +0.0000%，Δ(R_ac/R_dc) +0.0000%
  - 主网格 w5mm_t0p1mm_f400khz_T100C：v017 63.0884 mΩ（7376 节点）vs v016 63.0884 mΩ（7376 节点），ΔR_ac +0.0000%，Δ(R_ac/R_dc) +0.0000%
  - 网格噪声 w10mm_t0p5mm_f400khz_T100C_mesh0p015mm：v017 14.5118 mΩ（32734 节点）vs v016 14.5118 mΩ（32734 节点），ΔR_ac +0.0000%
  - 网格噪声 w5mm_t0p1mm_f400khz_T100C_mesh0p015mm：v017 62.9479 mΩ（8805 节点）vs v016 62.9479 mΩ（8805 节点），ΔR_ac +0.0000%
  - 网格噪声复现重叠：2 个，max |ΔR_ac| = +0.0000%

- 与 v014（20 °C 同截面 100→400 kHz 趋势）对比：v014 只读参考未改动：unchanged=True；可对比截面 2 个；趋势方向一致：True
  - v014 设置核对：ρ20 常数=True，0.02 mm 网格=True，0.5 mm 空气=True，depth 1 m=True，1 A peak=True

| 截面 (mm) | 来源 | T (°C) | R_ac/R_dc @100 kHz | R_ac/R_dc @400 kHz | 比值 400/100 | R_ac 增长 100→400 kHz | 1-D 对称 F 400/100 |
|---|---|---:|---:|---:|---:|---:|---:|
| 10×0.5 | v014 | 20 | 1.9238 | 3.7217 | 1.9346× | +93.46% | 2.0149× |
| 10×0.5 | v017 | 100 | 1.7616 | 3.2130 | 1.8239× | +82.39% | 1.8161× |
| 5×0.1 | v014 | 20 | 1.1720 | 1.4592 | 1.2450× | +24.50% | 1.0044× |
| 5×0.1 | v017 | 100 | 1.1298 | 1.3920 | 1.2321× | +23.21% | 1.0025× |

  - w10mm_t0p5mm：比值增长 400/100 倍 v014 1.9346× vs v017 1.8239×，相对差 -5.72%；R_ac 增长 400/100 倍相对差 -5.72%；1-D 对称 F 400/100 倍相对差 -9.86%；方向一致=True
  - w5mm_t0p1mm：比值增长 400/100 倍 v014 1.2450× vs v017 1.2321×，相对差 -1.04%；R_ac 增长 400/100 倍相对差 -1.04%；1-D 对称 F 400/100 倍相对差 -0.18%；方向一致=True

## 原始文件与清理

- 临时目录 `D:\Temp\19863\opencode\femm_ac_freq100c_tmp`（运行子目录 `run_t21d5mkl`）：32 个 .fem/.ans 文件，共 35863389 字节（34.20 MiB）；全部删除：`True`；运行目录仍存在：`False`；临时根目录已删除：`True`；临时根目录仍存在：`False`；清理完成：`True`
- 每个 case 的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].raw_files` 及 `raw_cleanup.files`。

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.
- No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary (30.0 mm x 20.0 mm) closes the return flux, so winding-window proximity effect is not represented.
- Temperature is fixed at 100 degC and enters ONLY as a uniform, isothermal, linear resistivity rho(T) = rho20*(1 + alpha20*(T - 20 degC)) = 2.2660256e-08 ohm*m (factor 1.3144 vs 20 degC; reused copper_resistivity). No self-heating, thermal network, temperature gradient, or temperature dependence of any other property is modeled; 100 degC is a prescribed isothermal model input, not a measured or predicted winding temperature.
- Only 2 representative cross-sections (10x0.5 mm, 5x0.1 mm) x frequencies {25/50/100/200/400/800/1000} kHz at 100 degC are solved; each case is one monochromatic FEMM time-harmonic solve at a single frequency, not a continuous sweep, and other sections/frequencies are not covered.
- Primary cases use one fixed copper block mesh 0.020 mm for every section and frequency (t/25 for t = 0.5 mm, t/5 for t = 0.1 mm) and air mesh 0.500 mm; only one extra two-mesh noise indication (0.015 mm vs 0.020 mm at 100 degC / 400 kHz, one per section) is run, so mesh noise is NOT bounded per case or per frequency and the 0.02 mm mesh is relatively coarse for the 0.1 mm foil.
- R_dc(100 degC) is the analytic 0 Hz value rho(100)*depth/(w*t); no separate DC FEMM solve is run. R_ac/R_dc therefore comes from the FEMM 2-D eddy-current impedance at fixed frequency with the 100 degC conductivity (skin depth grows as sqrt(rho(100)), so the penetration ratio t/delta shrinks vs 20 degC).
- 1-D references assume an infinite-width foil (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z], evaluated at rho(100 degC)); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and 'between 1-D brackets' is informational, not gating.
- Fixed 1 A peak current: the problem is linear so R_ac is current-independent; resistive self-heating at 1 A is negligible and not modeled. No experimental (L4) validation is performed.
- L2_FEMM_2D_AC research frequency-sweep study only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here) and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed (SHA-256) and deleted after the study; only the manifest in raw_cleanup (and each case.raw_files) is kept, so re-inspection needs a script rerun.
