# FEMM 2-D 交流单铜箔空气盒尺寸敏感性（airbox_sensitivity_v015，L2）

- **状态：`VERIFIED_LIVE_AC`** — Real FEMM 4.2 planar AC magnetics solved all 12/12 planned (case, box) pairs (4 cases x 3 boxes); every solve passed per-case gating checks (finite positive values, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity). Standard-box re-solve vs read-only v014: max |rel diff| = 0.000e+00. VERIFIED_LIVE_AC covers only this bounded 2-D single-foil air-box sensitivity study.
- 生成时间（UTC）：`2026-12-28T12:31:50.755931+00:00`；总耗时 91.4 s（case×box 求解阶段 68.6 s；会话/锁等待及 FEMM 启动 22.5 s）
- 求解器：FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)；pyfemm `0.1.4`；每个 case×box 调用真实 `ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁，无手动加锁）
- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外边界 `A = 0`；**同一铜/空气网格下只改变空气盒尺寸**；**L2 研究敏感性数据，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**
- 数据：`airbox_sensitivity_v015.json`（同目录）；本文件由 `scripts/run_femm_ac_airbox_sensitivity.py` 根据该 JSON 自动生成。

## 目的与设置

- 目的：检验 `foil_scan_v014`（30 mm × 20 mm 空气盒，w = 20 mm 时侧向净空仅 5 mm）中 “越宽 R_ac/R_dc 越高”的宽度趋势及数值在更大空气盒下是否保持/变化多大。
- case 选择：matched width pairs (narrow vs wide at the same thickness and frequency) on the thickest foil t = 0.5 mm at both frequencies 100 kHz and 400 kHz: in v014 these have the largest R_ac/R_dc values and the largest width gaps, and w = 20 mm has only 5 mm lateral clearance in the 30x20 mm standard box; v014 reference: t=0.5 mm, f=100 kHz: w5 R_ac/R_dc=1.7642, w20 R_ac/R_dc=2.1149 (+19.88%); t=0.5 mm, f=400 kHz: w5 R_ac/R_dc=3.3573, w20 R_ac/R_dc=4.1379 (+23.25%)
- 固定条件：铜网格 0.02 mm，空气网格 0.5 mm，depth = 1 m，ρ = 1.724e-08 Ω·m（20 °C，固定）→ σ = 58.0046 MS/m；μr = 1；串联 1 匝、峰值电流 1 A；R_dc 取 0 Hz 解析式 ρ·depth/(w·t)，与空气盒无关。
- 求解参数：precision 1e-09，最小角 30°，acsolver=0；case 阶段时间预算 180.0 s（超时则在 `skipped` 记录）。

| 空气盒 | 角色 | 外形 (mm) | 半宽×半高 (mm) | 面积 (mm²) | 窄箔侧向净空 (mm) | 宽箔侧向净空 (mm) |
|---|---|---:|---:|---:|---:|---:|
| `box30x20` | standard | 30 × 20 | 15 × 10 | 600 | 12.5 (w=5 mm) | 5 (w=20 mm) |
| `box60x40` | expanded | 60 × 40 | 30 × 20 | 2400 | 27.5 (w=5 mm) | 20 (w=20 mm) |
| `box80x50` | extra_large | 80 × 50 | 40 × 25 | 4000 | 37.5 (w=5 mm) | 30 (w=20 mm) |

## 逐 case × 空气盒真实 FEMM 结果

| case | w(mm) | t(mm) | f(kHz) | 盒 (mm) | 节点/单元 | R_ac (Ω) | X (Ω) | R_ac/R_dc | 侧向净空(mm) | KCL电流残差 | 块KCL残差 | 功率残差 | 通过 |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| w5mm_t0p5mm_f400khz | 5 | 0.5 | 400 | 30×20 | 12911/25578 | 0.0231523 | 1.08657 | 3.3573 | 12.5 | 0.0e+00 | 3.7e-11 | 1.3e-09 | True |
| w5mm_t0p5mm_f400khz | 5 | 0.5 | 400 | 60×40 | 19656/38911 | 0.0233309 | 1.43057 | 3.3832 | 27.5 | 0.0e+00 | 2.2e-11 | 3.7e-10 | True |
| w5mm_t0p5mm_f400khz | 5 | 0.5 | 400 | 80×50 | 26535/52620 | 0.0233512 | 1.54703 | 3.3862 | 37.5 | 0.0e+00 | 3.0e-11 | 3.4e-10 | True |
| w20mm_t0p5mm_f400khz | 20 | 0.5 | 400 | 30×20 | 38317/76396 | 0.00713382 | 0.475778 | 4.1379 | 5 | 0.0e+00 | 2.2e-11 | 3.8e-10 | True |
| w20mm_t0p5mm_f400khz | 20 | 0.5 | 400 | 60×40 | 45061/89728 | 0.00710723 | 0.796716 | 4.1225 | 20 | 0.0e+00 | 6.3e-11 | 2.0e-09 | True |
| w20mm_t0p5mm_f400khz | 20 | 0.5 | 400 | 80×50 | 52711/104955 | 0.00714913 | 0.908889 | 4.1468 | 30 | 0.0e+00 | 3.3e-11 | 2.8e-09 | True |
| w5mm_t0p5mm_f100khz | 5 | 0.5 | 100 | 30×20 | 12911/25578 | 0.012166 | 0.275775 | 1.7642 | 12.5 | 0.0e+00 | 2.5e-12 | 4.3e-10 | True |
| w5mm_t0p5mm_f100khz | 5 | 0.5 | 100 | 60×40 | 19656/38911 | 0.0122571 | 0.361825 | 1.7774 | 27.5 | 0.0e+00 | 5.6e-12 | 1.9e-10 | True |
| w5mm_t0p5mm_f100khz | 5 | 0.5 | 100 | 80×50 | 26535/52620 | 0.0122691 | 0.390947 | 1.7792 | 37.5 | 0.0e+00 | 6.0e-12 | 1.8e-10 | True |
| w20mm_t0p5mm_f100khz | 20 | 0.5 | 100 | 30×20 | 38317/76396 | 0.00364611 | 0.120219 | 2.1149 | 5 | 0.0e+00 | 9.7e-12 | 3.7e-09 | True |
| w20mm_t0p5mm_f100khz | 20 | 0.5 | 100 | 60×40 | 45061/89728 | 0.00363868 | 0.20044 | 2.1106 | 20 | 0.0e+00 | 3.4e-12 | 1.6e-09 | True |
| w20mm_t0p5mm_f100khz | 20 | 0.5 | 100 | 80×50 | 52711/104955 | 0.00366269 | 0.228492 | 2.1245 | 30 | 0.0e+00 | 7.0e-13 | 8.0e-10 | True |

## 与标准盒及 v014 的对比

| case | w(mm) | t(mm) | f(kHz) | 标准盒 R_ac/R_dc | v014 R_ac/R_dc | 标准 vs v014 ΔR_ac | 60×40 R_ac/R_dc | 60×40 vs 标准 ΔR_ac | 80×50 R_ac/R_dc | 80×50 vs 标准 ΔR_ac | 80×50 vs 60×40 ΔR_ac |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| w5mm_t0p5mm_f400khz | 5 | 0.5 | 400 | 3.3573 | 3.3573 | +0.000% | 3.3832 | +0.771% | 3.3862 | +0.859% | +0.087% |
| w20mm_t0p5mm_f400khz | 20 | 0.5 | 400 | 4.1379 | 4.1379 | +0.000% | 4.1225 | -0.373% | 4.1468 | +0.215% | +0.589% |
| w5mm_t0p5mm_f100khz | 5 | 0.5 | 100 | 1.7642 | 1.7642 | +0.000% | 1.7774 | +0.749% | 1.7792 | +0.848% | +0.098% |
| w20mm_t0p5mm_f100khz | 20 | 0.5 | 100 | 2.1149 | 2.1149 | +0.000% | 2.1106 | -0.204% | 2.1245 | +0.455% | +0.660% |

注：ΔR_ac = (R_ac(对比盒) − R_ac(参考盒)) / R_ac(参考盒)；因 R_dc 为解析值且与盒无关，它同时也是 R_ac/R_dc 的相对变化。

## 宽度趋势（同 t、f 的相邻宽度：宽箔 vs 窄箔）

- 定义：same (t, f), matched widths sorted ascending: wider foil higher if R_ac/R_dc(w_wide) >= R_ac/R_dc(w_narrow) * (1 - tolerance_rel)（容差 1e-06）。
- 相对差 = (R_ac/R_dc(宽) − R_ac/R_dc(窄)) / R_ac/R_dc(窄)；与 v014 的变化为两者相对差之差（百分点）。

| 数据源 | t(mm) | f(kHz) | 窄 w(mm) | 宽 w(mm) | 窄箔 R_ac/R_dc | 宽箔 R_ac/R_dc | 差值(宽−窄) | 相对差 | 宽>窄? | v014 相对差 | 相对差变化 vs v014 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
| v014 (30×20 mm) | 0.5 | 100 | 5 | 20 | 1.7642 | 2.1149 | +0.3507 | +19.88% | True | +19.88% | 0.00 pp |
| v014 (30×20 mm) | 0.5 | 400 | 5 | 20 | 3.3573 | 4.1379 | +0.7806 | +23.25% | True | +23.25% | 0.00 pp |
| `box30x20` (30×20 mm) | 0.5 | 100 | 5 | 20 | 1.7642 | 2.1149 | +0.3507 | +19.88% | True | +19.88% | +0.00 pp |
| `box30x20` (30×20 mm) | 0.5 | 400 | 5 | 20 | 3.3573 | 4.1379 | +0.7806 | +23.25% | True | +23.25% | +0.00 pp |
| `box60x40` (60×40 mm) | 0.5 | 100 | 5 | 20 | 1.7774 | 2.1106 | +0.3332 | +18.74% | True | +19.88% | -1.13 pp |
| `box60x40` (60×40 mm) | 0.5 | 400 | 5 | 20 | 3.3832 | 4.1225 | +0.7393 | +21.85% | True | +23.25% | -1.40 pp |
| `box80x50` (80×50 mm) | 0.5 | 100 | 5 | 20 | 1.7792 | 2.1245 | +0.3454 | +19.41% | True | +19.88% | -0.47 pp |
| `box80x50` (80×50 mm) | 0.5 | 400 | 5 | 20 | 3.3862 | 4.1468 | +0.7606 | +22.46% | True | +23.25% | -0.79 pp |

- v014 参考：2/2 对满足“宽箔更高”，all_pairs_wider_higher=True（可用已解 case 4 个）
- `box30x20` (30×20 mm)：2/2 对满足“宽箔更高”，all_pairs_wider_higher=True，与 v014 相对差最大变化 0.00%（2/2 对可评估）
- `box60x40` (60×40 mm)：2/2 对满足“宽箔更高”，all_pairs_wider_higher=True，与 v014 相对差最大变化 1.40%（2/2 对可评估）
- `box80x50` (80×50 mm)：2/2 对满足“宽箔更高”，all_pairs_wider_higher=True，与 v014 相对差最大变化 0.79%（2/2 对可评估）
- 结论标志：width_trend_preserved_in_all_boxes=True，width_trend_robust_to_airbox=True（匹配对总数 2）

## 结论（由数据生成）

- v014 在匹配宽度对上“越宽 R_ac/R_dc 越高”：2/2 对满足（all=True）。
- `box30x20` (30×20 mm)：宽度趋势满足 2/2 对。
- `box60x40` (60×40 mm)：宽度趋势满足 2/2 对。
- `box80x50` (80×50 mm)：宽度趋势满足 2/2 对。
- 宽度趋势判断：在所有测试空气盒中，所有匹配宽度对均保持“越宽 R_ac/R_dc 越高”。
- 扩展盒 vs 标准盒：|ΔR_ac|/R_ac 最大 0.771%（w5mm_t0p5mm_f400khz）；>1% 的 case：无；>5% 的 case：无。
- 最大盒 vs 标准盒：|ΔR_ac|/R_ac 最大 0.859%（w5mm_t0p5mm_f400khz）；>1% 的 case：无；>5% 的 case：无。
- 最大盒 vs 扩展盒：|ΔR_ac|/R_ac 最大 0.660%（w20mm_t0p5mm_f100khz）；>1% 的 case：无；>5% 的 case：无。
- 标准盒复算 vs v014：比较 4 个 case，最大 |ΔR_ac|/R_ac = 0.000%（w5mm_t0p5mm_f400khz），全部 ≤1%：True。
- 综合：v014 的“越宽 R_ac/R_dc 越高”趋势在所有测试盒尺寸下保持，空气盒尺寸对 R_ac 数值影响 <1%（最大 0.859%）。以上仅限本研究的 2-D 单箔模型、固定网格与所选 case 集。

## 校验与网格

- 逐 solve 门控：通过 12/12（已解 12/12 计划）；最大 KCL 电流残差 0.00e+00（限值 1e-05），最大块电流 KCL 残差 6.30e-11（限值 1e-05），最大功率恒等式残差 3.73e-09（限值 1e-05）
- 网格：已解 12 个，节点 12911–52711，单元 25578–104955
  - `box30x20`：4 个已解，节点 12911–38317，单元 25578–76396
  - `box60x40`：4 个已解，节点 19656–45061，单元 38911–89728
  - `box80x50`：4 个已解，节点 26535–52711，单元 52620–104955
- v014 只读校验：read_only=True，unchanged=True，sha256 前 `ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703` / 后 `ca05cc9b0c9c090fb31e86a2cbec1944e56c34d37fe6ab481e7b731b7c3af703`
- 跳过 solve：0 个（计划内全部执行）

## 原始文件与清理

- 临时目录 `D:\Temp\19863\opencode\femm_ac_airbox_tmp`（运行子目录 `run_4yc0g5c_`）：24 个 .fem/.ans 文件，共 58469068 字节（55.76 MiB）；全部删除：`True`；运行目录仍存在：`False`；临时根目录已删除：`True`；临时根目录仍存在：`False`
- 每个 solve 的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].runs[box_id].raw_files` 及 `raw_cleanup.files`。

## 局限与边界

- 2-D planar extrusion (depth = 1.000 m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects.
- No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary closes the return flux. Larger boxes reduce the boundary effect but are still an artificial A = 0 boundary, not infinite free space, and do not represent winding-window proximity effect.
- Only 4 representative cases are tested (w5/t0.5/400kHz, w20/t0.5/400kHz, w5/t0.5/100kHz, w20/t0.5/100kHz); other v014 grid points (w = 10 mm, t = 0.1/0.35 mm) are not re-solved for box sensitivity, so inference beyond these cases is not established.
- Identical copper block mesh 0.020 mm and air mesh 0.500 mm are used for every case and box; only box half-widths change. No per-box mesh-convergence study is run, so mesh noise is not separately bounded; larger boxes contain more air elements at the same nominal air mesh.
- Box-refinement sequence: 30x20 mm (standard) -> 60x40 mm (expanded) -> 80x50 mm (extra_large). Differences between consecutive boxes are measured, but convergence to an infinite free-space strip is not proven.
- R_dc is the box-independent analytic 0 Hz value rho*depth/(w*t) (rho fixed at the 20 degC copper constant); no separate DC FEMM solve and no thermal or temperature-rise effect is modeled.
- 1-D references assume an infinite-width foil (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z]); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and 'between 1-D brackets' is informational, not a gating condition.
- Each (case, box) is one monochromatic FEMM time-harmonic solve at a single frequency (100 or 400 kHz), not a continuous frequency sweep; absolute agreement with experiment is not established here.
- The 1% (minor) and 5% (material) relative-change thresholds used in the summary flags are reporting conventions of this study, not validated accuracy limits.
- L2_FEMM_2D_AC research sensitivity study only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here) and NOT_RELEASED for hardware.
- Raw .fem/.ans files were hashed (SHA-256) and deleted after the study; only the manifest in raw_cleanup (and each case.runs[box_id].raw_files) is kept, so re-inspection needs a script rerun.

## 复现

```powershell
python scripts/run_femm_ac_airbox_sensitivity.py
python -m unittest tests.test_femm_ac_airbox_sensitivity -v
```
