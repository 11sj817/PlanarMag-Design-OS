# PlanarMag Design OS · V1.0-dev Studio 第二轮

2026-12-30，PM-V1-R2 修订 4。实验内核 0.2.0。整体 PARTIAL，硬件 NOT_RELEASED，本机实测 0 条。研究前沿 E0036 / E0115 已通过双网格二维交流和 KiCad 连通性检查。Maxwell 候选三维场与热边界仍待验证。首轮 E0141 的 0.7468 W 仅作历史筛选记录。

[研究简报与波形](docs/v1/round2.md) · [候选复算表](artifacts/v1_studio/round2/r4/validation/peak.csv) · [原始输入](projects/V1-STUDIO-DEMO/peak_screen.json) · [交付清单](artifacts/DELIVERY_MANIFEST.json) · [私有数据包](https://github.com/11sj817/PlanarMag-Design-OS/releases/tag/data-v1-r2-20261230-01a2c024)

### 运行 Studio 与真实求解

在工程根目录，用具备本项目依赖、FEMM 4.2、pyfemm 和 KiCad 10 的 Python 环境执行。Studio 中选择“端接峰值扫描”，点击“一键自动设计 · FEMM”，可点击点载入项目、加入对比、保存版本并导出所选研究板。默认教学项目与下列峰值扫描条件对应。

```powershell
python scripts/run_studio.py --port 8765 --no-browser
```

命令行直接从配置生成 144 个组合、求解前沿和反馈候选、记录结果、复排、检查研究板，并准备 Maxwell B/C。每个新实验请选独立输出目录。同目录重复执行时对配置、源码、布线和原生证据做回读。下列第二条命令独立积分原生解。

```powershell
python scripts/run_v1_design.py --config projects/V1-STUDIO-DEMO/peak_screen.json --out artifacts/local/peak1 --execute --boards
python scripts/audit_v1_design.py artifacts/local/peak1
python scripts/analyze_v1_feedback.py artifacts/local/peak1 --out artifacts/local/feedback1 --thermal-demo --wave artifacts/v1_studio/round2/plecs_guarded
```

第三条需归档波形；T1 方形参考另需原 R1.6K 绕组文件。温度结果采用演示热阻。独立 9:4:4 工况只回填匹配的支路。可替换配置为 round2.json、termination_sweep.json 或 nsga2.json。需要请求 Maxwell B 时给第一条命令追加 `--maxwell-b`，预检受阻返回 4；已落盘的二维结果可继续审计。针对实际 R1.6K 模型的 PLECS 命令为 `python scripts/run_v1_plecs_window.py --allow-live --out artifacts/local/llc1`。离线测试命令为 `python scripts/run_v1_studio_tests.py --out artifacts/local/test1/studio_tests.json`。

### 从私有归档复核

下载同一私有 Release 的 PM-V1-R2-project.zip 和 PM-V1-R2-data.zip，解压到同一个独立短目录，例如 D:/PM-R2。工程包保存原始字节，数据包补齐场解、波形与数据库。两包路径互补，分别按 project-files.json 和 files.json 校验。历史试跑与旧编号在 PM-V1-R2-history.zip，解压到独立历史目录。旧项目的 457 个文件在 Git 和本地之间存在换行差异，逐字节复核请使用工程包。

源码分支为 research/v1-r2-20261230-01a2c024。可用 git -c core.autocrlf=false clone --single-branch --branch research/v1-r2-20261230-01a2c024 https://github.com/11sj817/PlanarMag-Design-OS.git PM-R2 获取源码。下列命令回读本次已求解结果。

```powershell
python scripts/audit_v1_design.py artifacts/v1_studio/round2/r4/peak
```

## V0.2.0 历史实验

> 首轮、SPPS 和 400 kHz 专项的 Maxwell 结果及场采样文件由 R12 私有归档提供。完整回放原工程前执行 `python scripts/restore_v1_history.py --github --scope all`，完整恢复预留 20 GB。只取本轮转存的结果用 `--scope results`，只取场样本用 `--scope fields`。用 `--check` 代替 `--github` 做只读检查。已存在的文件逐件校验，差异会中止恢复。[原版 R12](https://github.com/11sj817/PlanarMag-Design-OS/releases/tag/data-pm020-r12-20261229-01a2c024) · [转存清单](artifacts/archive/PM-V1-R2/history.json)
>
> 在 Windows 上另存完整 R12 快照时，请选择短目录，例如 `D:/PM020-R12`。原版审计脚本在本机读取 260 字符的路径时报告文件缺失。短目录复核通过。[完整恢复与复算记录](artifacts/archive/PM020-20261229-01a2c024/github/full-replay.json)

PM-DOS 把平面变压器的几何、材料、端口和激励送入原生求解器，从场数据和波形独立复算电流、损耗与电感，再生成带原始证据的对照表、图和数据库。V0.2.0 以双过孔端接、四层单磁柱 SPPS 和 100 W LLC 为验证对象。硬件 **NOT_RELEASED**。

[中文研究简报](artifacts/experiments/PM020-20261229-01a2c024/report/研究简报.md) · [本轮验收](artifacts/experiments/PM020-20261229-01a2c024/validation/验收与交付.md) · [状态矩阵](docs/architecture/status_matrix.md) · [试片与实测规程](projects/EXPERIMENT-020/低能量试片与测量.md) · [交付清单](artifacts/DELIVERY_MANIFEST.json)

从工程根目录执行以下命令，使用本机 Python 3.13、AEDT 2026 R1、PyAEDT 1.9.0、FEMM 4.2 和 PLECS 4.7 的本地 RPC 接口。工作进程在 ASCII 短路径内串行求解。所有输入和结果按实验 ID 归档。

```powershell
python scripts/experiment020.py --config projects/EXPERIMENT-020/campaign.json --only all --live --replicate --report
```

| 操作 | 参数或入口 | 通过条件 |
|---|---|---|
| 预览 | 省略所有开关，或使用已安装的 `planarmag experiment` | 输出实验清单与输入哈希 |
| 单例 | `--case bare.axial.100000.fine --live`，多个工况重复传 `--case` | 原生回执和单例校验成功，跨网格验收由报告执行 |
| 分批 | `--only bare`、`landed`、`spps`、`plecs` 或 `all` | 同一签名逐文件核验，已完成的算例复用 |
| 重复与续跑 | `--replicate` 补到两次独立粗网格，`--repeat` 强制增加一次选中工况 | 重复原命令和同一 `--scratch`，恢复进程已退出、回执匹配且锁已释放的算例 |
| 重新提取 | `--report` | 从工程、场文件和原始波形重新计算，更新 CSV、JSON、图和实验库。选中项缺失、越限或独立校验报错时退出码非零 |
| 只读复核 | `python scripts/audit_experiment020.py` | 独立检查本轮完整矩阵、回执、RMS、功率、端口、网格、绕组、图文链接与数据库 |

[实验输入](projects/EXPERIMENT-020/campaign.json)和[绕组输入](projects/EXPERIMENT-020/winding.json)采用 SI，温度字段标注 ℃。改变材料、层叠、激励、布局或判据时使用新 ID 和对应的 `artifacts/experiments/<id>` 目录。运行预算单列。默认每次最多 5400 s，单例 600 s，2 个核，启动前检查可用物理内存与暂存盘。达到时限时先查 [events.jsonl](artifacts/experiments/PM020-20261229-01a2c024/events.jsonl) 和 `pending.json`，再按原命令续跑。求解器入口仅在启动前的暂态条件已解除时有限重试。

PLECS 从同一 AHB 工作区的 R1.6K 工程读取原模型与热启动参数，可用 `--llc-root` 指向包含 `04_PLECS` 和 `07_核验记录` 的目录。6 kW 按既有八层模型和本机双单元波形独立复算。16.5 kW 的孔功能、逐层连接和激励待确认。仿真与试片证据、代理模型训练集各自保留来源。

原生工程的相对路径、求解耗时、回执和提取结果列在 [native_index.csv](artifacts/experiments/PM020-20261229-01a2c024/report/native_index.csv)，路径从[实验目录](artifacts/experiments/PM020-20261229-01a2c024/)起算。本机保留原生工程、导出场量、波形、报告、数据库和失败记录。首轮端接的 `Coupon.aedtresults` 可按需恢复。编辑前复制完整算例目录，改动归档文件会使校验失效。验收和交付清单绑定生成时的快照，复跑后的派生文件具有新的生成时间和哈希。

## 400 kHz 带焊盘双孔局部加密

[窄环带输入](projects/EXPERIMENT-020/band400.json) · [网格及采样简报](artifacts/experiments/PM020-BAND-400-01a2c024/report/研究简报.md) · [实验验收](artifacts/experiments/PM020-BAND-400-01a2c024/validation/验收与交付.md) · [原生工程索引](artifacts/experiments/PM020-BAND-400-01a2c024/report/native_index.csv)

1 A 峰值、20 ℃ 的细网格结果中，纵排和横排的回路电阻分别为 2.603890 和 2.630538 mΩ，两孔电流幅值不均衡分别为 24.3167% 和 0.00150%。横排的总铜损高 13.324 µW。两种布局的采样峰值均有指标超过 5%，四目标排名为空。峰值原始值、位置及平移敏感度保存在[每孔采样表](artifacts/experiments/PM020-BAND-400-01a2c024/report/rim_samples.csv)。

~~~powershell
python scripts/experiment020.py --config projects/EXPERIMENT-020/band400.json --live --replicate --report
python scripts/audit_experiment020.py --config projects/EXPERIMENT-020/band400.json
python artifacts/experiments/PM020-BAND-400-01a2c024/validation/compare_band.py
~~~

原始端口、激励、材料、铜体和 5% 网格判据沿用 V0.2.0。背景长度上限固定 200 µm，孔壁和铜箔交界各取宽 24 µm 的面，单独指定 16、10 µm 两档长度上限。程序复核分面前后铜体积、八个面面积、端口面号及原生网格设置。配置中的 `mesh_m` 作用于局部，`rim.global_m` 作用于背景。单例预算 1150 s，启动前可用物理内存至少 5 GiB。

首条命令核对缓存并补足两次独立粗档和一次细档，生成同色标场图和实验库。`summary.json` 中 `states` 为电气检查，`peak_states` 为采样峰值，`combined_states` 记录两者合并判定。任一选中项未通过时命令返回非零。第二条命令独立核对原始回执、相量、损耗、网格及峰值判定，包括超限时退出排名的行为。若只需重建报表，使用 `--report` 并省略 `--live --replicate`。

当前归档的第一条命令预期返回 1，判据和原因见[峰值误差图](artifacts/experiments/PM020-BAND-400-01a2c024/report/checks_1.png)与[退选记录](artifacts/experiments/PM020-BAND-400-01a2c024/report/pareto.csv)。第二条复算判定本身，第三条需要同目录下原版 PM020-20261229-01a2c024 的数据，复核同坐标相量及两组损耗估算。这两项对当前归档预期返回 0。

局部网格任务超时后，调度器读取本轮独立 AEDT 会话的 PID、工程名、暂存路径、求解状态与锁，满足归属条件时通过 Windows COM 请求停止该次求解。若退出回执尚未写完或接口不可用，查看对应目录中的 `pending.json` 与 `events.jsonl`，沿用本次暂存路径恢复。

## V0.1.8 及更早版本记录

**Status: executable research platform with real Maxwell 3D / FEMM AC / literature-data increments — NOT_RELEASED for any physical hardware, PCB fabrication, or 800 V/high-power test.**

Repository: `https://github.com/11sj817/PlanarMag-Design-OS` (private; GitHub Actions CI runs the offline test subset).

PM-DOS is a traceable, modular automation platform for high-frequency planar transformers. V0.1 built the stable interfaces and real-solver data factory; V0.1.2 integrated 20 subagent audits/fixes; V0.1.3 added real Maxwell 3D eddy-current solves, a real FEMM 2-D AC magnetics probe, full 12-layout coupled FEMM results with mesh sensitivity, PLECS static model extraction, multi-source literature/external datasets, and mandatory temporary-solver-file cleanup. **V0.1.4** added a Maxwell-3D/FEMM cross-check, a real 100 kHz Maxwell 3D 2-via copper coupon solve, an 18-case FEMM AC foil scan, a core-loss material registry, and 10 page-verified literature benchmark points. **V0.1.5** added FEMM two-foil/multilayer/mesh/air-box studies, cross-model comparisons, core-material fixes, 10 more curated benchmarks, OA/GitHub external data, a real PLECS RPC transport timeout record, and an L4 plan. **V0.1.6** completes the Maxwell 3D 2via 100/400 kHz two-mesh benchmark (`VERIFIED_LIVE_BENCHMARK`, with the first partial failure honestly retained), extends FEMM 2-D AC to 3-level multilayer mesh, two-foil convergence, 1 MHz and 20/60/100 °C sweeps, exposes a real v003 in-domain gate loophole (`r1_staggered`, KI-14 OPEN), records the authorized 600 s PLECS timeout, adds L0 thermal/LLC-FHA/loss-budget modules, L4 measurement intake validation, PLECS waveform analysis, Dowell-vs-multilayer and external-benchmark analyses, 10 more curated benchmarks (30 total) and 2 L0 benchmark reproductions. **V0.1.7** adds an offline joint-feature domain-gate hardening for KI-14 (rejects degenerate `staggered=1, n_rows<=1`; TEST/VERIFY2 coverage preserved; model/DB not changed), a real Maxwell 3D 2via 100 Hz/1 kHz low-frequency EddyCurrent anchor (`UNVERIFIED_LIVE` quasi-DC, not certified R_dc), 5 additional independent `r3_staggered` held-out FEMM observation points, FEMM 2-D AC 400 kHz multilayer mesh/gap sweeps, 1 MHz 3-level mesh convergence, 100 °C 25 kHz–1 MHz sweep, the first real PLECS return of a bounded 0.2 ms partial window (1001×53, `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`, not steady state), L0 transient thermal/via-array and LLC-FHA combined budget examples, N=20 isothermal temperature scaling, 10 more curated benchmarks (40 total/31 sources), v016 L0 reproduction records (1/10 reproduced), FBW external trend analysis, OA v017 snippets with per-row license/caution, and independent V0.1.6 progress/analytical/Maxwell audits. It is **not** a finished automatic transformer designer.

**V0.1.8** upgrades the KI-14 gate to general joint-feature support, adds an isolated v004 research candidate (held-out r1_staggered max error 0.256% vs v003 4.585%, not promoted) and a 10-point 4-family real FEMM check, attempts real Maxwell DC Conduction (BLOCKED by <5 GB memory gate; no AEDT run/no R_dc), audits Maxwell terminal power balance (`INSUFFICIENT_TERMINAL_EVIDENCE`), adds a dry-run winding/core/thermal Maxwell plan, maps all 53 PLECS output columns read-only (7 value-corroborated) and evaluates bounded-window strategy without RPC, hardens loss_budget/llc/waveform_analysis/l4_measurements/thermal boundaries, adds an L4 low-energy readiness package (not executed), an L0 insulation/EMC prototype, separate AC (137 records) and coupled N=20 (12 layouts) research datasets plus a 12-point coupled research candidate (`UNVERIFIED_RESEARCH_ONLY`), 10 more curated benchmarks (50 total/38 sources), OA v018 snippets, and independent V0.1.7 progress/test-isolation audits. It is **not** a finished automatic transformer designer.

## What actually runs (cumulative through V0.1.8)

| Loop | What runs | Evidence |
|---|---|---|
| BENCHMARK-001 L0 | via barrel DC R, minimum vias, inverse diameter, 10-point scan, 4 copper-exit shapes, 81 candidates / 73 feasible / 8 rejects / 3-objective Pareto (10 points); nonuniform loss-budget assessment | `artifacts/benchmark-001/` |
| Dowell L1 | classical foil `F_R`, harmonic loss, layer-order-resolved 1-D solver (scaled basis, high-Delta stable, consistent rho), 24-run scan | `tests/test_dowell.py`, DB L1 runs |
| Real FEMM L2 (DC) | 58 real FEMM 4.2 DC solves: 46 model coupons (20 initial + 6 active + 5 VERIFY + 10 expansion + 5 unique VERIFY2) + 12 N=20 layout-scan coupons; node/element counts, rho(T), refined mesh/arc study | `artifacts/data_factory/`; `databases/simulation_factory.sqlite` |
| **Coupled barrel model** | multi-port conductance extraction (N+1=21 FEMM solves/layout) + series R_b: **all 12 N=20 layouts VERIFIED**; best-layout 2-level coupled mesh sensitivity (S/K change 0.011–0.019%) | `artifacts/data_factory/femm_coupled_probe/n20_full/`, `n20_mesh_sensitivity.json` |
| **FEMM 2-D AC magnetics (new)** | real 10×0.5 mm copper-foil 2-D AC eddy-current probe at 0/100/400 kHz with series circuit, complex V/I, power identity and two-mesh noise check: `VERIFIED_LIVE_AC` | `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`; `src/planarmag/solvers/femm/ac_probe.py` |
| **Maxwell 3D EddyCurrent (new)** | real AEDT 2026 R1 + PyAEDT 1.9 non-graphical solves: single copper block (1/10/100/400 kHz) and two parallel foils with opposite current (100/400 kHz); adaptive passes, SolidLoss raw values, independent validator | `artifacts/maxwell_v012/`; `artifacts/validation/maxwell_validation_summary.json`; `src/planarmag/solvers/maxwell/live_benchmark.py` |
| Literature & datasets (new) | OpenAlex 108 unique records; Zotero 114 PDFs → 496 raw snippets; 4 OA papers → 40 snippets; MKF (MIT) 86 R_ac/R_dc reference points + 4 MAS (Apache-2.0) samples; 41 vendor-verified Steinmetz parameter rows (10 materials); all provenance-checked | `datasets/`; `docs/research/*_v013.md`; `artifacts/validation/datasets_validation_v013.json` |
| PLECS | read-only structure extraction of `LLC16K.plecs` (95 components, 70 connections, Lr/Lm/Cr etc.); V0.1.5–V0.1.6 full-window/45 s/600 s simulate attempts timed out with no waveform; **V0.1.7 truly bounded `SolverOpts.TimeSpan=0.2 ms` returned 1001×53 partial startup-window data in 15.895 s** (`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`, not steady state); V0.1.8 read-only maps all 53/53 columns (7 numeric-corroborated) and evaluates bounded-window/runtime strategy without RPC (0.1–2 ms all pre-drive; full window extrapolation 0.6–10.5 h); source model unchanged, no config/process changes | `artifacts/plecs_llc16k_structure.json`; `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`; `artifacts/plecs_live/llc_sim_run_long_v016.json`; `artifacts/plecs_live/llc_sim_run_local_v017.json`; `artifacts/plecs_live/llc_sim_local_summary_v017.json`; `artifacts/plecs_live/signal_mapping_v018.json`; `artifacts/plecs_live/runtime_strategy_v018.json`; `docs/research/plecs_runtime_diagnosis_v017.md`; `docs/research/plecs_strategy_v018.md` |
| Data factory + fitting | physics baseline `R_dc_ideal * K_geom`; grouped FIT/VAL/TEST; active-learning 6 real FEMM points; v002 rejected by domain gate; 10-point domain expansion; v003 GPR passes TEST + unique VERIFY2 with feature+raw-parameter domain coverage; v001/v002 `CANDIDATE`, v003 `RELEASED_RESEARCH` | `artifacts/models/via-coupon-kgeom-dc/`; `artifacts/data_factory/data_factory_summary.json` |
| KiCad 10.0.3 | research coupon headless create/save/reload + DRC: **0 violations / 0 unconnected (`drc_clean=True`)**; still `NOT FOR FABRICATION` | `artifacts/capability/kicad_via_coupon.kicad_pcb`, `..._drc.json` |
| **V0.1.4 cross-check (new)** | same 5×0.5 mm cross-section: FEMM 2-D AC R_ac/R_dc=1.7628/3.3494 vs Maxwell 3-D block 1.6933/3.3372 → **+4.11% / +0.37%**, confirming +42–45% vs 1-D is finite-width edge crowding | `artifacts/maxwell_v012/ac_crosscheck_femm2d.json`; `scripts/run_ac_crosscheck.py` |
| **V0.1.4 Maxwell 3D via (new)** | real 3-D 2via double-layer copper coupon at 100 kHz: SolidLoss=1.2082e-3 W, R_ac=2.4163 mΩ, 179,101 elements, 2 adaptive passes converged, `UNVERIFIED_LIVE` (single frequency/no mesh convergence) | `artifacts/maxwell_via3d/via3d_live_summary.json`; `scripts/run_maxwell_via_live.py` |
| **V0.1.4 FEMM AC scan (new)** | 18 real 2-D foil cases (w=5/10/20 mm, t=0.1/0.35/0.5 mm, 100/400 kHz): R_ac/R_dc 1.172–2.115 @100 kHz, 1.459–4.138 @400 kHz; wider foil → larger R_ac/R_dc (opposite of naive preset; reported) | `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` |
| **V0.1.4 core/literature** | `analytical/core_materials.py` loads 41 vendor Steinmetz rows with explicit conditions/warnings; 10 page-verified literature benchmark points (`curated_benchmark_points_v014.jsonl`) | `src/planarmag/analytical/core_materials.py`; `datasets/literature/curated_benchmark_points_v014.jsonl` |
| **V0.1.5 Maxwell 3D via validation (new)** | real AEDT campaign on the 2via coupon: 3 required cases (400 kHz coarse, 100 kHz fine, 400 kHz fine) **FAILED** in `analyze` (`3dedy` abnormal termination ×2; `Memory allocation error` ×1); optional 100 kHz coarse reproduction SOLVED and exactly matched V0.1.4 (R_ac=2.416328138 mΩ, relative difference 0); overall `FAILED`, no mesh/frequency convergence claim | `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`; `artifacts/validation/maxwell_via_validation_summary.json`; `scripts/run_maxwell_via_validation.py` |
| **V0.1.5 FEMM AC studies (new)** | two-foil proximity `VERIFIED_LIVE_AC_2D_TWO_FOIL` (100/400 kHz per-foil R_ac/R_dc 1.9250/4.0158 vs Maxwell 1.8969/4.1829, +1.48%/−3.99%); 4-layer 100 kHz block F_R 4.978 vs interleaved 1.881 (−62.2%); single-foil 4-level copper mesh finest-two changes 0.260%/0.150%; air-box change ≤0.859% (width trend robust) | `artifacts/data_factory/femm_ac_probe/{two_foil_proximity,multilayer_scan,mesh_convergence,airbox_sensitivity}_v015.json` |
| **V0.1.5 comparison/OOD (new)** | matched FEMM-vs-Maxwell AC points max |rel| 4.105%, mean 2.488% (4 points; 50 non-comparable excluded); Dowell m=1 vs 18-case scan mean abs 23.49% (range −29.83%…+58.36%), symmetric 1-D +17.17%…+91.58%; r4_staggered OOD check correctly fell back to real FEMM (K_geom=1.32926) | `artifacts/validation/ac_model_comparison_v015.json`; `dowell_vs_femm_ac_scan_v015.json`; `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` |
| **V0.1.5 data/literature (new)** | 10 more page-verified benchmarks (20 total / 16 sources); 6 OA papers / 48 unverified snippets; 4 permissive GitHub sources / 114 unverified external references; 6 core-loss examples; dataset validator 25 files / 902 records / 0 failures / 84 warnings | `datasets/literature/curated_benchmark_points_v015.jsonl`; `datasets/external/planar3d_benchmarks_v015.json`; `artifacts/validation/datasets_validation_v013.json` |
| **V0.1.5 PLECS + plan/audit (new)** | RPC transport reachable; `plecs.load`/`plecs.close` succeeded on a renamed temp copy; two bounded `plecs.simulate` attempts timed out server-side (75 s / 45 s) → no waveforms (`UNVERIFIED`, no physical validation); L4 plan and independent audits are documentation only | `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`; `docs/workflows/l4_validation_plan_v015.md`; `docs/reviews/` |
| **V0.1.6 Maxwell 3D via (new)** | `--resume-from` completion of 2via validation campaign: **`VERIFIED_LIVE_BENCHMARK`** — 400 kHz coarse/fine R_ac=2.561313/2.561307 mΩ, 100 kHz fine=2.415684 mΩ; mesh changes 100 kHz −0.0267% / 400 kHz −0.00026% (0.20→0.15 mm, 179,100→303,941 elements); frequency trend +6.000%/+6.028%; first partial failure (construct) kept read-only; optional 100k coarse repro skipped on budget | `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json`; `artifacts/validation/maxwell_via_validation_v016_summary.json` |
| **V0.1.6 FEMM AC extensions (new)** | 4-layer 3-level copper mesh + air mesh (−0.0786%/−0.0466% finest-two; air −0.0465%/−0.0272%; below Dowell persists); two-foil 4-level mesh (400 kHz −0.0722%, 100 kHz −0.0085%; air +0.0351%, box +0.4148%); 1 MHz single-foil (R_ac/R_dc 1.5197/1.5005/5.8656, mesh noise ≤0.41%); 20/60/100 °C sweep (14/14, R_ac +13.5–26.7%, R_ac/R_dc decreases) | `artifacts/data_factory/femm_ac_probe/{multilayer_mesh,two_foil_convergence,foil_1mhz,temperature_sweep}_v016.json` |
| **V0.1.6 OOD loophole (new)** | independent FEMM check: unseen degenerate `r1_staggered` judged in-domain by v003 but real FEMM bias **+4.44% / +4.73%** (tolerance 2%; control 2×4 rect −0.03%) → **KI-14 OPEN/HIGH**; model/DB not modified, not retrained; must not be used on that joint feature without gate fix/revalidation | `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json`; `docs/research/independent_family_check_v016.md` |
| **V0.1.6 modules/data (new)** | L0 thermal (55 tests), LLC FHA (24), L1/L0 loss budget (32; examples 2 in-domain/1 explicit extrapolation/3 rejected), L4 intake validation (69, synthetic only), PLECS waveform analysis (63); Dowell-vs-multilayer (COMPLETED); 30 curated benchmarks/23 sources (2 L0 reproduced, 1 sanity), external usability (3 exact/17 approx/91 not computable/3 input-only); datasets 26 files/912 records/0 failures/84 warnings; V0.1.6 PLECS 600 s long simulate timed out (601.1 s, no waveform); independent audits | `artifacts/analytical/*_v016.*`; `artifacts/validation/*_v016.*`; `datasets/literature/curated_benchmark_points_v016.jsonl`; `docs/reviews/` |
| **V0.1.7 domain gate / Maxwell (new)** | KI-14 offline joint-feature gate hardening: P1/P2 `r1_staggered` now in-domain false / fallback to real simulation, P3 2×4 rect still in-domain; TEST/VERIFY2 coverage 1.0, model/DB unchanged, no retraining; 5 new `r3_staggered` held-out real FEMM observation points all in-domain, errors ≤0.967%, R²=0.9951/MAPE=0.362% (observation-only, not official VERIFY2); Maxwell 2via 100 Hz/1 kHz low-frequency EddyCurrent anchor SOLVED (`UNVERIFIED_LIVE` quasi-DC, 100 Hz R_ac=2.386989 mΩ, not certified R_dc; 536.48 MB raw cleaned); V0.1.6 2via independent audit VERIFIED_SCOPE_OK 46/0/0 | `artifacts/models/via-coupon-kgeom-dc/{domain_gate_hardening,additional_heldout_check}_v017.json`; `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json`; `artifacts/validation/maxwell_via_v016_audit.json` |
| **V0.1.7 FEMM AC extensions (new)** | 4-layer 400 kHz 3-level copper mesh+air mesh (8/8; finest-two −0.233%/−0.232%; air ≤0.0431%; 0.020 mm reproduces v015); 4-layer gap sweep 0.1/0.2/0.5/0.8 mm (8/8; block −26.39%, interleaved −14.13%; Dowell gap-independent, FEMM below); 1 MHz 3-level mesh (12/12; finest-two 0.036%/0.180%/0.0077%, 6/6 overlap reproduces v016); 100 °C 25 kHz–1 MHz sweep (16/16; R_ac/R_dc 1.0152–5.1761, strictly monotone) | `artifacts/data_factory/femm_ac_probe/{multilayer_mesh_400k,multilayer_gap_sweep,foil_1mhz_mesh,freq_sweep_100c}_v017.json` |
| **V0.1.7 PLECS partial window (new)** | genuinely bounded `SolverOpts.TimeSpan=0.2 ms`, 15.895 s simulate, 1001×53 points returned (0–0.2 ms startup only), status `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`; no steady-state/convergence/energy/signal-mapping validation; source model unchanged, 580,293 B temp cleanup; read-only runtime diagnosis | `artifacts/plecs_live/llc_sim_{run_local,local_summary}_v017.json`; `artifacts/plecs_live/llc16k_waveforms_local_v017.csv`; `docs/research/plecs_runtime_diagnosis_v017.md` |
| **V0.1.7 modules/data/audits (new)** | `analytical/thermal_dynamic.py` (39 tests; L0 transient/via-array, illustrative + curated steady-state sanity); LLC FHA+loss+thermal example (22 tests; ideal illustrative 2.574 W/97.45%, T_w 95.1 °C/T_core 99.9 °C); N=20 isothermal scaling (18 tests; 0/12 passes at 0.25 W at 20/60/100 °C); curated v017 +10 (40 rows/31 sources, all CURATED_NOT_REPRODUCED); v016 reproduction record 1 L0 reproduced (3.466942 mΩ) + 4 sanity + 5 missing inputs; FBW external trends (31 tests, dimensionless reference only); OA v017 6 papers/48 snippets with per-row license/caution and 21.0 MB PDF cleanup; datasets 29 files/976 records/0 failures/90 warnings; independent V0.1.6 progress/analytical audits | `artifacts/analytical/{thermal_dynamic,llc_fha_budget}_examples_v017.*`; `artifacts/benchmark-001/n20_coupled_temperature_v017.json`; `datasets/literature/{curated_benchmark_points,oa_benchmark_extracts}_v017.jsonl`; `artifacts/validation/{curated_benchmark_reproduction,fbw_external_trends}_v017.*`; `docs/reviews/{v016_progress_audit,analytical_modules_audit_v017}.md` |
| **V0.1.8 gate/v004/FEMM (new)** | General joint-feature support gate (pattern/regime/strict cell options; TEST/VERIFY2 coverage 1.0; P1/P2 OOD; P3/H1-H5 in-domain); isolated v004 candidate 18 real FEMM points, held-out r1_staggered max 0.256% (v003 4.585%), r3_staggered max 1.170% (v003 1.093%), `CANDIDATE_RESEARCH_ONLY`/no DB write; 10-point 4-family FEMM check (10/10 PASS, current gate coverage 4/10, old-marginal degenerate 3.09–4.58% now rejected) | `artifacts/models/via-coupon-kgeom-dc/{domain_gate_general_support_v018,multifamily_femm_check_v018}.json`; `artifacts/models/via-coupon-kgeom-dc/v004_candidate/`; `docs/research/*_v018.md` |
| **V0.1.8 Maxwell/PLECS (new)** | Maxwell real DC Conduction `BLOCKED` (free memory 3.5–4.7 GiB < 5 GB; no AEDT/no R_dc); terminal balance `INSUFFICIENT_TERMINAL_EVIDENCE` (9 solved cases lack terminal V/I); winding/core/thermal dry-run plan (115 executed=false); PLECS 53/53 structural mapping (7 numeric corroborated) + runtime strategy (0.1–2 ms all pre-drive; full-window extrapolation 0.6–10.5 h; no RPC) | `artifacts/maxwell_via3d_dc_v018/`; `artifacts/validation/maxwell_terminal_balance_v018.json`; `artifacts/maxwell_winding_core_plan_v018.json`; `artifacts/plecs_live/{signal_mapping,runtime_strategy}_v018.json` |
| **V0.1.8 hardening/data/audits (new)** | P2/P3 hardening: loss_budget/llc (92 tests total), waveform_analysis (99), l4_measurements (90; real L4=0), thermal/thermal_dynamic (110); L4 blank readiness package (7 approvals PENDING, no power); insulation/EMC L0 prototype (29 tests); AC 137 + coupled 12 research records; coupled layout candidate `UNVERIFIED_RESEARCH_ONLY`; curated +10 (50/38 sources); OA v018 6 papers/48 snippets (31.08 MB cleanup); independent V0.1.7 progress audit (maturity ~28–33%) and test isolation audit | `artifacts/validation/*_v018.*`; `artifacts/analytical/insulation_emc_examples_v018.*`; `artifacts/data_factory/ac_coupled_research_v018/`; `artifacts/models/coupled-layout-research-v018/`; `datasets/literature/*_v018.*`; `docs/reviews/{v017_progress_audit,test_isolation_audit_v018}.md` |
| Verification/CI/cleanup | 2477 unittest tests (18 skipped; see `artifacts/test_log.txt`); offline CI subset 96 modules / 2247 tests; dynamic V01/KI report; full deliverable manifest SHA-256; independent audit; artifact retention utility; V0.1.6 ~1.63 GB, V0.1.7 ~907.64 MB, V0.1.8 major recorded cleanup ~43.54 MB | `artifacts/validation/`; `.github/workflows/ci.yml`; `scripts/compact_solver_artifacts.py` |

**Not run / not verified in V0.1.8:** production-qualified Maxwell 3D transformer/full-winding model (the V0.1.6 2via simplified coupon benchmark is `VERIFIED_LIVE_BENCHMARK`, the V0.1.7 100 Hz/1 kHz anchor is quasi-DC `UNVERIFIED_LIVE` and not a certified `R_dc`; V0.1.8 real DC Conduction was **BLOCKED** before AEDT by the 5 GB memory gate (available 3.5–4.7 GiB), so no R_dc; terminal current/complex-power evidence is `INSUFFICIENT_TERMINAL_EVIDENCE`; full winding/core/thermal is dry-run plan only), PLECS full-window/steady-state waveform (only a 0.2 ms unverified startup partial window returned; V0.1.8 mapping is read-only structural and strategy is planning-only with no RPC; no convergence/energy/loss result), FEMM 3-D/core/via/termination/self-heating models, 3-D thermal/insulation/partial-discharge/EMC tests/qualification, real measurement calibration (L4 DB still empty; L4 low-energy package is blank template with approvals PENDING and no power applied; insulation/EMC prototype is L0 illustrative arithmetic only), and any manufacturing release. KI-14 remains OPEN: V0.1.8 general gate rejects the degenerate staggered joint feature and preserves TEST/VERIFY2 coverage, the isolated v004 candidate fixes held-out r1_staggered but is `CANDIDATE_RESEARCH_ONLY` (not in main DB/not promoted) and has slightly higher pointwise max error on r3_staggered; v003 itself was not retrained.

Read the run report: **`artifacts/V0_1_RUN_REPORT.md`**. Acceptance record: **`artifacts/validation/V0_1_validation.md`**. Independent audit: **`artifacts/validation/independent_audit.json`**. Module status: **`docs/architecture/status_matrix.md`**. New data summary: **`artifacts/validation/new_data_summary.md`**.

## V0.1.8 new results (honest scope)

- **KI-14 general gate, isolated v004 candidate, multi-family FEMM**: general joint-feature support framework in `experiments/domain.py` (pattern support + degenerate/active interaction support + optional strict exact-cell rule); P1/P2 and new r1_staggered OOD/fallback, P3/H1–H5/TEST/VERIFY2 preserved (coverage 1.0), v003/DB/historical artifacts unchanged. Isolated v004 candidate (18 new real FEMM points, 55 files/8.25 MB temp cleanup, main DB/v003 untouched) uses `staggered_effective` + GPR: held-out r1_staggered 4 points max **0.256%** vs frozen v003 **4.585%**; r3_staggered 18 points MAPE 0.356%/max 1.170% vs v003 0.417%/1.093%; r4_staggered OOD 100% rejected; status `CANDIDATE_RESEARCH_ONLY`, not promoted, official KI-14 still OPEN/HIGH. Multi-family FEMM check: 10/10 new designs across 4 families PASSED; current gate coverage 4/10 (r2/r3_rect in-domain max 0.26%, r1/r4 OOD); new degenerate r1 points (3.09–4.58% under old marginal gate) all rejected by V0.1.8 gate; observation-only, 4.21 MB cleanup.
- **Maxwell 3D — DC Conduction BLOCKED, terminal evidence insufficient, plan dry-run**: one managed DC Conduction attempt preflighted PyAEDT/AEDT API but free physical memory stayed 3.5–4.7 GiB (<5 GB), so no AEDT was launched (`BLOCKED`, no R_dc/current/voltage/power/energy; no temp files/processes). Terminal balance checker scans 5 summaries/15 cases: all 9 SOLVED cases lack terminal currents/voltages/complex power → `INSUFFICIENT_TERMINAL_EVIDENCE`/`UNVERIFIED` (only `R_ac=2·SolidLoss/I_peak²` independently consistent); exact export fields/formulas/thresholds documented. Full winding/core/thermal extension is a 4-stage dry-run plan (A pads/antipads, B 4-layer 2P2S winding, C E+E core, D thermal requirements; all 115 executed flags false, 32 gates; no physical spiral/core material/thermal FEA; C fine grid memory estimate exceeds host capacity). Tests: DC 24, terminal 37, winding plan 51.
- **PLECS — read-only 53/53 mapping + runtime strategy, no RPC**: model Output Index maps 12 Measurements probes (`signal_1..12`) + 34 Startup_SR OutputFcn lanes (`signal_13..46`) + 7 ThermalInputs probes (`signal_47..53`); 7 columns (17/19/34/38/40/43/45) numerically corroborated, 46 structural-only zero-consistent. Strategy: 0.475 s = 95M CScript ticks at Ts=5 ns / ≥2.375M MaxStep steps; 0.1–2 ms windows all before driver `Pdel=3.222857 ms` and bus ramp `Bus_Td=8.522857 ms` (only window/step timing); full-window extrapolation 0.6–10.5 h, 600 s requires ≤6.3 µs/tick or ≥98.5% fixed overhead; next step is an approval-gated 0.1 ms bounded window (S1 E1) plus 0.5 ms linear check; G1–G8 unmet, 0.2 ms remains `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`.
- **P2/P3 hardening (offline software only)**: `loss_budget`/`llc` extreme-input overflow/inf/zero-div rejection and relative single-foil closure (old 78 + new 14 tests); `waveform_analysis` CSV path restriction to base_dir/source dir (block `..`, absolute, UNC, symlink escape; opt-in external flag), finite-result guards, duplicate JSON key/non-standard CSV number rejection, optional fundamental phase (99 tests); `l4_measurements` explicit preflight vs strict formal acceptance (strict requires `archive_root` + all raw hashes/sizes), synthetic records quarantined unless explicit demo (old 69 + new 21 tests; real L4=0); `thermal`/`thermal_dynamic` absolute temperature >0 K, overflow/underflow/stiff-network guards (110 tests). No physical/hardware validation implied.
- **L4 readiness, insulation/EMC L0 prototype, AC/coupled data & candidate**: L4 low-energy experiment package is a blank operation manual/JSON/CSV template + offline validator (15 planned slots, 7 approvals PENDING, `contains_real_measurements=false`, no power applied; 15 tests). `analytical/insulation_emc.py` provides 6 explicit-input textbook formulas (uniform field, clearance/creepage margin, parallel-plate C, two-wire loop L, wide-sheet return L, common-mode displacement current) with 7 illustrative + 11 rejection examples (29 tests; no material/standard defaults/compliance claims). Separate research datasets: 137 AC records from 13 FEMM AC artifacts (56 unique physical cases/103 numerical settings) + 12 coupled N=20 DC layout records, not mixed with L2 DC/training. Coupled 12-layout candidate (3-factor Ridge): K_geom LOOCV MAPE 0.679%/LOFO 1.309%; interaction/quadratic models overfit LOFO and rejected; `UNVERIFIED_RESEARCH_ONLY`, release gate fails, no DB write (24 tests).
- **Literature/audits/cleanup**: curated v018 adds 10 page-verified rows from 7 new sources (6 measurement/4 simulation) → **50 rows/38 sources** (25/50 measurement, 20/50 simulation), all `CURATED_NOT_REPRODUCED`; OA v018 6 papers/48 snippets with per-row license/caution/warnings (16 null-license warnings), 11 temp files/31,083,309 B cleaned; dataset validator preview 32 files/1040 records/0 failures/97 warnings. Independent V0.1.7 progress audit (subjective maturity ~28–33%, evidence/software 72–77%, physics closure 15–20%; corrected 1 MHz finest 5.8652 and PLECS 46 zero + 2 constant-999 + 5 step columns; noted 194/765 manifest entries CRLF-dependent). Test isolation audit (114 modules; 54 high/86 medium findings: no `.gitattributes`, CRLF-dependent manifest, raw-byte hash comparisons, fixed temp paths; historical mitigations verified) — V0.1.8 fixed new-module temp paths and key cross-platform hashes; residual risks documented. V0.1.8 major recorded cleanup: v004 8,247,729 B + multi-family FEMM 4,211,030 B + OA 31,083,309 B = **43,542,068 B ≈ 43.54 MB** (plus small module temp cleanups not aggregated).

## V0.1.7 new results (honest scope)

- **KI-14 domain gate hardening (offline, no retraining)**: `experiments/domain.py` now checks joint-feature support; a degenerate `staggered=1, n_rows<=1` query is rejected as out-of-domain when that joint combination was never observed in training/validation. Replaying V0.1.6 real-FEMM evidence: P1/P2 `r1_staggered` change from in-domain to `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` (would_be_used=False), P3 2×4 rect stays in-domain; hard predictions numerically unchanged; TEST 4/4 and VERIFY2 5/5 domain coverage stay 1.0; v003 model/metadata/official evaluations/main DB/v016 artifact hashes unchanged. This is **not** a model-accuracy improvement and the rule covers only this degenerate joint combination; KI-14 remains OPEN/HIGH pending more general joint-support gating/retraining and independent family validation. See `docs/research/domain_gate_hardening_v017.md`.
- **v003 additional held-out FEMM observation (5 new points)**: five new off-grid non-degenerate `r3_staggered` physical designs (H1–H5) unique against all 82 DB samples and v015/v016 designs; all 5 real FEMM DC PASSED/KCL 2.3e-15…5.6e-14; all in v003 feature+raw domain; relative errors 0.144%/0.164%/0.967%/0.405%/0.131% (≤2% tolerance, all <1σ); independent observation R²=0.995051, MAPE=0.3622%, max rel 0.9670%, coverage 100%. **Observation only, not official VERIFY2/TEST, no model/DB/official-evaluation change, does not close KI-14**; 5 points remain the same `r3_staggered` family. 2,184,632 B temp raw cleaned.
- **Maxwell 3D 2via low-frequency anchor (`UNVERIFIED_LIVE`, real AEDT)**: 100 Hz required SOLVED (SolidLoss=0.001193494496 W, R_ac=2.386988992 mΩ, 179,096 elements/31,085 Cu tets, 2 passes, energy 0.0282%/Δ0.1007%, 141.87 s) and optional 1 kHz SOLVED (0.001193496311 W, R_ac=2.386992622 mΩ, +0.000152%); wall 318.75 s within 700 s budget. 100 Hz is within ±5% of both 1-D references (naive −4.932%, improved ladder −1.278%) and below 100 kHz V0.1.4 by 1.214%, with R_ac(100/400 kHz) ≥ low-frequency true. **But 100 Hz EddyCurrent is a quasi-DC anchor, not DC Conduction and not a certified R_dc** (`is_certified_rdc=false`), single coarse mesh/no low-frequency mesh convergence/no terminal power balance; artifact self-validation `ARTIFACT_CONSISTENT` 94/94. 82 files/536,484,779 B cleaned with per-file SHA-256; no AEDT residues, old summaries unchanged.
- **V0.1.6 Maxwell 2via benchmark independent audit**: verdict `VERIFIED_SCOPE_OK` (46 PASS / 0 CONCERN / 0 FAIL); independent recomputation matches all three required R_ac/SolidLoss/mesh/energy/frequency values; optional skip allowed; first partial preserved with matching resume source hash; cleanup reconciliation closes to 129 physical files/1,178,152,129 B (123-file campaign total + failed construct 6 files/29,802 B). Still only simplified 2via coupon record-level scope; 25 tests including tamper detection.
- **FEMM AC 400 kHz 4-layer mesh + air mesh (`VERIFIED_LIVE_AC`, 8/8)**: Cu 0.035/0.020/0.012 mm, air 0.25/0.50 mm; finest-two total F_R changes block −0.233%, interleaved −0.232% (per-layer max 0.241%, thresholds 1.5%/2%); air mesh max change 0.0431%; nodes/elements strictly increase; 0.020 mm level exactly reproduces V0.1.5; finest F_R block 11.1617/interleaved 4.0069; Dowell at 400 kHz gives 14.5015/4.7846 (FEMM lower 23.03%/16.25%); 145,614,641 B cleaned.
- **FEMM 4-layer inter-layer gap sweep (`VERIFIED_LIVE_AC`, 8/8)**: 100 kHz, gaps 0.1/0.2/0.5/0.8 mm. As gap increases, F_R falls monotonically: block 5.263904→3.874855 (−26.39%), interleaved 1.941689→1.667319 (−14.13%); block more sensitive; interleaved remains lower at all gaps (reduction 63.11%→56.97%); Dowell 1-D has no gap parameter (strictly zero change) and FEMM stays below Dowell; 0.2 mm exactly reproduces v015/v016; 93,090,651 B cleaned. (One earlier aborted attempt's temp dir was also deleted without a byte manifest, not counted.)
- **FEMM 1 MHz 3-level mesh convergence (`VERIFIED_LIVE_AC_1MHZ_MESH`)**: 12/12 real solves; finest-two R_ac changes A 0.0359%, C 0.1800%, B 0.0077% (all ≤1%); 6/6 V0.1.6 overlap points exactly reproduce; air mesh ≤0.0385%; 1 MHz R_ac/R_dc finest (0.006 mm) 1.5197/1.5005/**5.8652** (0.008 mm second-finest B cross-section is 5.8656, the V0.1.6 value); all KCL/power/complex-VI checks pass; 72,815,015 B cleaned. Li 2026 total-winding 54.3 mΩ still not reproduced.
- **FEMM 100 °C wide frequency sweep (`VERIFIED_LIVE_AC`, 16/16)**: 10×0.5 and 5×0.1 mm foils at 25/50/100/200/400/800/1000 kHz (14 primary + 2 mesh-noise at 0.015 mm), ρ(100 °C)=2.2660256e-8 Ω·m; R_ac/R_dc overall 1.0152–5.1761 strictly increasing 12/12 pairs; 25→1000 kHz ratio growth ×4.0004 (thick)/×1.6234 (thin); 6/6 v016 100 °C overlap points exactly reproduce; mesh noise 0.343%/0.223%; 35,863,389 B cleaned.
- **PLECS first real partial-window return (`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`)**: port 1080 listening; one live call on a renamed temp copy with actual `SolverOpts.TimeSpan=0.0002 s`; `plecs.load` 0.450 s / `plecs.simulate` 15.895 s (no fault) / `plecs.close` 0.492 s; 1001 time points × 53 unnamed signals, 46 constant zero, 2 constant 999 (`signal_34`/`signal_38`), 5 step once at first sample, no periodic ripple. Only 0.2 ms startup partial window, not steady state, no convergence/energy/signal-mapping/accuracy validation; **not usable for loss/thermal/stress or release**. Source model SHA unchanged; 580,293 B temp files cleaned. Read-only diagnosis confirms the V0.1.5 45 s attempt also did not set TimeSpan and infers CScript Ts=5 ns (~95M ticks for 0.475 s) + radau/MaxStep 2e-7 as main bottleneck.
- **New L0 analytical examples (not solver/experiment evidence)**: `analytical/thermal_dynamic.py` (39 tests; exact first-order step/pulse/piecewise-power recursion, tau/half-life, via array/parallel/series-parallel resistance; no built-in defaults; curated steady-state sanity Fineline 193 K/W→16/40 vias 12.0625/4.825 K/W, TI 261 K/W→16.3125/6.525 K/W matching recorded 16.3/6.525, no fabricated C_th; single-node linear only); `analytical/system_budget.py` + `run_llc_fha_budget_v017.py` (22 tests; 5 scenarios: 1 in-domain illustrative LLC16K+PC95 100 °C/125 kHz/0.1 T → total 2.573965 W, efficiency 97.4506%, explicit thermal network T_winding 95.114 °C/T_core 99.949 °C; 3 rejected for out-of-core-frequency/missing discrete temperature/capacitive region; 1 explicit extrapolation warning 20.891 W/54.69%; ideal FHA with illustrative assumptions, not PLECS/experiment/design release); N=20 coupled isothermal temperature scaling (18 tests; 12 layouts × 20/60/100 °C factors 1.0/1.1572/1.3144; barrel 0.2914–0.3608→0.3831–0.4742 W, total copper 1.4330–1.6602→1.8835–2.1822 W at 100 °C; 0.25 W pass 0/12 at all T; fixed-S N_min 24–29→27–34→31–38; no new solver, T is input not thermal prediction; 180/180 v015 cross-checks consistent).
- **Literature/external/audits**: curated v017 adds 10 page-verified rows from 8 new sources (5 DOI + 3 no-DOI; 7 measurement/3 simulation) → **40 rows/31 sources**, all `CURATED_NOT_REPRODUCED`, no duplicates; v017 reproduction of v016 10 rows: **1 REPRODUCED_L0** (Siemens via barrel DC resistance 3.466942 mΩ vs 3.47 mΩ −0.088%, vs 3.467 mΩ −0.0017%, 0.1% tolerance PASS), **4 UNIT_SANITY_ONLY** (target not reproduced), **5 NOT_REPRODUCIBLE_MISSING_INPUTS**; FBW external trend analysis parsed 2×858 rows, confirms low-frequency P∝oz⁻¹, 10 MHz normalized rise increasing with oz, 0.2 kHz INT/FBW ratio 1.091543–1.092174 (tiny but non-constant), and a near-duplicate 1 MHz grid point; only dimensionless external reference (`UNVERIFIED_EXTERNAL_REFERENCE`), not validation; OA v017 8/8 queries, 6 OA papers/48 snippets with per-row `license`/`license_note`/`caution`/`warnings`/preprint fields (30 fields), 0 failures, 6 PDFs/21,008,589 B cleaned; dataset validator **29 files/976 records/0 failures/90 warnings**. Independent audits: `docs/reviews/v016_progress_audit.md` (V0.1.6 snapshot verified, subjective maturity ~27–32%, evidence infra 70–75%, physics closure 15–20%; debt list), `docs/reviews/analytical_modules_audit_v017.md` (normal-domain VERIFIED, 243 tests; P2/P3 hardening items recorded: loss_budget extreme-input overflow, waveform summary CSV path escape/NaN-Inf, L4 default preflight non-strict, LLC edges, thermal negative absolute temperature, etc.).
- **Cleanup total**: V0.1.7 recorded deletions **907,641,989 B ≈ 907.64 MB**: Maxwell low-frequency 536,484,779 B + FEMM 4-layer 400 kHz mesh 145,614,641 B + gap sweep 93,090,651 B + 1 MHz mesh 72,815,015 B + 100 °C sweep 35,863,389 B + v003 additional held-out 2,184,632 B + PLECS local 580,293 B + OA PDFs 21,008,589 B. All hash-manifested before deletion; repo holds only compact JSON/MD/CSV. One aborted gap-sweep attempt had its temp dir deleted without a byte manifest and is not included.

## V0.1.6 new results (honest scope)

- **Maxwell 3D 2via validation — achieved `VERIFIED_LIVE_BENCHMARK` after honest retry/resume**: first V0.1.6 partial attempt solved `400k_coarse` and `100k_fine` but a manual process-cleanup interference caused `400k_fine` construct failure (kept read-only in `artifacts/maxwell_via3d_validation_v016/`). A single `--resume-from` run solved `400k_fine` on unchanged geometry/criteria: R_ac=**2.561306864 mΩ**, SolidLoss=0.001280653432 W, 303,941 elements / 53,110 copper tets, 2 adaptive passes, Energy Error 0.0251%/ΔEnergy 0.0970%. 400 kHz coarse R_ac=2.561313438 mΩ (179,100 elements/32,172 tets); 100 kHz fine R_ac=2.415683894 mΩ (303,938 elements/52,799 tets). Mesh relative changes: 100 kHz **−0.0267%**, 400 kHz **−0.00026%** (≤5%); frequency trend coarse/fine **+6.000%/+6.028%** (positive). Optional `100k_coarse_repro` skipped on budget (allowed). Independent validator: `VERIFIED`. Actual raw deletions across first+resume = **1,178,152,129 B** (88+41 files; complete campaign summary totals 123 files/1,178,122,327 B reusing two prior cleanup manifests), no leftover AEDT processes/dirs. Scope remains a simplified 2via double-layer copper coupon — no pads/antipads/core/thermal, no DC anchor/terminal power balance.
- **v003 independent-family check — real domain gate loophole found (`FAILED`, KI-14 OPEN/HIGH)**: inside v003's training/raw/feature box the only unseen family is degenerate `r1_staggered` (n_rows=1, staggered=1; hole layout equals r1_rect for same n_cols/pitch, but chosen layouts/features unobserved). Three real FEMM DC points all solved/KCL~1e-14: P1/P2 (`r1_staggered`) were judged **in-domain** and would be used by v003, but real FEMM K_geom=1.209821/1.570260 vs prediction 1.263540/1.644483 → **+4.44% / +4.73%** (>2% pre-registered tolerance); control P3 (`r2_rect` unseen combination) −0.03% passed. No DB/model changes/refit; v003 historical status remains but must not be used on that joint feature/input class; gate tightening or retraining + independent revalidation required. 1,169,648 B temp raw cleaned.
- **FEMM 4-layer mesh study (`VERIFIED_LIVE_AC`, 8/8 SOLVED)**: 100 kHz 4-layer 10×0.5 mm, copper mesh 0.035/0.020/0.012 mm; finest-two total F_R changes block **−0.0786%**, interleaved **−0.0466%** (per-layer max 0.0911%); air mesh 0.25→0.50 mm −0.0465%/−0.0272%; FEMM remains below Dowell at all meshes (block −29.95%, interleaved −20.17%) — not a mesh artifact; physical explanation (open core-less window flux spreading) remains an inference. 32 raw files / **287.94 MB** (incl. prior failed attempt 142.33 MB) cleaned.
- **FEMM two-foil convergence (`VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE`, 9/9 SOLVED)**: 400 kHz copper mesh 0.035/0.025/0.015/0.010 mm, finest-two R_ac change **0.0722%** (100 kHz 0.0085%); air mesh 0.50→0.25 mm +0.0351%; air box 30×20→60×40 +0.4148%; overlapping levels exactly reproduce v015; finest vs Maxwell 3-D per-foil 400 kHz **−4.06%**, 100 kHz **+1.47%**. 58.31 MB cleaned.
- **FEMM 1 MHz single-foil probe (`VERIFIED_LIVE_AC_1MHZ`, 12/12 SOLVED)**: 3 sections (3.6×0.07, 2.56×0.08, 10×0.5 mm) at 100/400 kHz/1 MHz; 1 MHz R_ac/R_dc = **1.5197 / 1.5005 / 5.8656**; 1 MHz copper mesh noise 0.242%/0.333%/0.407% (≤1%); all KCL/power/complex-VI checks pass. Li 2026 54.3 mΩ total-winding benchmark remains NOT reproduced (single-foil section C 126.3 mΩ/m is only a same-width/thickness reference). 70.85 MB cleaned.
- **FEMM temperature sweep (`VERIFIED_LIVE_AC`, 14/14 SOLVED)**: two sections × 20/60/100 °C × 100/400 kHz primary 12 + 2 finer-mesh noise cases; R_ac/R_dc overall **1.1298–3.7217**; 20→100 °C R_dc **+31.44%**, absolute R_ac **+13.47%…+26.71%** (8/8 pairs increase), R_ac/R_dc decreases **−3.60%…−13.67%** (8/8 pairs), consistent with ρ(T) increasing while penetration ratio decreases; uniform isothermal linear ρ(T) only (no self-heating/thermal network). 31.63 MB cleaned.
- **Dowell vs FEMM 4-layer multilayer comparison (`COMPLETED`, offline)**: 6 real cases / 24 layer records; total signed deviation **−29.89%…−16.06%** (mean −23.12%, max abs 29.89% block 100 kHz; FEMM below Dowell in 6/6); per-layer −31.13%…−14.74%; both models give interleaved < block (FEMM reductions 62.2%/64.1% vs Dowell 66.8%/67.0%). Only these fixed cases/2-D open geometry; not a design rule.
- **New L0/L1 and intake modules (offline, not solver evidence)**: `analytical/thermal.py` (55 tests; Fineline/TI single-via thermal resistances re-derived 192.915/193.008 K/W and 261.156 K/W; 4 missing-input curated records not fabricated); `analytical/llc.py` (24 tests; ideal LLC FHA gain/impedance/currents/phase criterion; illustrative, not PLECS validation); `analytical/loss_budget.py` (32 tests; Dowell copper + explicit-material Steinmetz core + via/bar DC loss, 6 examples incl. 2 in-domain/1 explicit extrapolation/3 rejection); `experiments/l4_measurements.py` (69 tests; strict SI/uncertainty/k=1/raw SHA-256/path validation + observation-only comparison; example explicitly synthetic, real L4=0); `solvers/plecs/waveform_analysis.py` (63 tests; RMS/power/harmonics/CSV/JSON parsing, SYNTHETIC_ONLY/PARSED_UNVERIFIED).
- **PLECS authorized long attempt — still timeout, no waveform**: port 1080 listening; one `plecs.load` 0.517 s, `plecs.simulate` **601.128 s** → server fault `-34000: Simulation exceeded maximum runtime of 600 seconds`, `plecs.close` 0.471 s; `live_simulation_executed=false`, status `FAILED/UNVERIFIED`; source model SHA-256 unchanged; temp copy 100,912 B + work dir 142,629 B cleaned. Do not blindly increase timeout; investigate CScript/MaxStep or a truly bounded TimeSpan first.
- **Literature/external data**: curated v016 adds 10 page-verified rows (30 total / 23 sources; all `CURATED_NOT_REPRODUCED`); `curated_benchmark_reproduction_v016`: **2 `REPRODUCED_L0`** (Fineline 193 K/W → 192.915/193.008 K/W; TI 261 K/W → 261.156 K/W), **1 `UNIT_SANITY_ONLY`** (Dixon 3F35 45 mW/cm³ = 45 kW/m³), 17 classified not reproducible (3 need FEMM, 6 need Maxwell 3D, 8 missing inputs); external benchmark usability: 114 cases → **3 L0 exact**, **17 approximate R_dc** (PCB spiral average abs error 1.69%, max 5.36% vs JLC predicted; P67 0.25616 Ω +2.47% vs measured/second-hand), **91 not computable**, **3 input-only**; FBW `.tab` is external Maxwell SolidLoss sweep missing dimension/stackup/excitation → trend reference only; PyETK only inputs; dataset validator **26 files / 912 records / 0 failures / 84 warnings**; independent audits added (`docs/reviews/v015_progress_audit.md` maturity ~25–30%, `datasets_audit_v016.md`).
- **Cleanup total**: V0.1.6 actual deletions **1,628,296,671 B ≈ 1,628.30 MB (~1.63 GB)**: Maxwell 1,178,152,129 B + FEMM multilayer mesh 287,940,268 B + 1 MHz 70,848,300 B + two-foil convergence 58,313,602 B + temperature 31,629,183 B + v003 independent family 1,169,648 B + PLECS long 243,541 B. Compact JSON/MD only in repo.

## V0.1.5 new results (honest scope)

- **Maxwell 3D 2via validation campaign — `FAILED` honestly**: real AEDT 2026 R1 campaign (4 new solves attempted, ~838.6 s): `400k_coarse`, `100k_fine`, `400k_fine` all failed inside `analyze` (`Process '3dedy' terminated abnormally...` ×2; `[error] Memory allocation error` for `400k_fine`) with 0 adaptive passes / no SolidLoss. Optional `100k_coarse_repro` solved and exactly reproduced V0.1.4: SolidLoss=0.001208164069 W, R_ac=**2.416328138 mΩ**, 179,101 elements / 31,085 copper tets, relative difference **0**. No mesh/frequency convergence could be assessed; independent validator gives overall **FAILED** (V0.1.4 file `UNVERIFIED_LIVE`, V0.1.5 file `FAILED`). 89 temp files / **268.63 MB** deleted with SHA-256 manifest; no AEDT residue. Likely related to low available memory (2.7–3.9 GB) but that is an inference, not a proven OS OOM record.
- **FEMM 2-D AC two-foil proximity (`VERIFIED_LIVE_AC_2D_TWO_FOIL`)**: two 5×0.5 mm foils, 0.2 mm gap, opposite ±1 A peak. Per-foil R_ac/R_dc = **1.9250 / 4.0158** at 100/400 kHz vs Maxwell 3-D two-foil **1.8969 / 4.1829** → **+1.48% / −3.99%** (≤10%); both lie between symmetric 1-D and one-sided Dowell m=1, consistent with finite-width edge crowding. 44/44 checks pass; 12 raw files / **28.18 MB** cleaned.
- **FEMM AC single-foil mesh convergence (`VERIFIED_LIVE_AC`)**: 10×0.5 mm and 5×0.5 mm at 400 kHz, four copper mesh levels 0.030/0.020/0.012/0.008 mm; nodes/elements grow monotonically; finest-two R_ac relative changes **0.260% / 0.150%** (≤1% pre-registered); 0.020 mm level exactly matches v014. 16 raw files / **42.10 MB** cleaned. Copper mesh only; air mesh/box not in this study.
- **FEMM AC 4-layer block vs interleaved (`VERIFIED_LIVE_AC`)**: 6/6 real solves. 100 kHz F_R,total block **4.9784** vs interleaved **1.8812** (−62.2%); 400 kHz **11.1877** vs **4.0163** (−64.1%); same direction as Dowell (7.10 vs 2.36; 14.50 vs 4.78). Absolute FEMM values are below Dowell (inferred: no core / open window return-flux spreading, not field-verified). Final 12 files / **56.41 MB** plus one earlier solved-but-hash-cleanup-failed attempt 12 files / **56.41 MB** all hashed and deleted.
- **FEMM AC air-box sensitivity**: 4 cases × 3 boxes (30×20 / 60×40 / 80×50 mm), 12/12 solves pass. Max |ΔR_ac| vs standard box **0.771%** (60×40) and **0.859%** (80×50); wider-foil → higher loss trend holds in all three boxes. 24 raw files / **58.47 MB** cleaned.
- **Cross-solver AC comparison (`VERIFIED`)**: 4 geometry-matched pairs (single 5×0.5×20 mm foil; two-foil 0.2 mm gap; 100/400 kHz) FEMM vs Maxwell max |rel| **4.105%**, mean **2.488%**; **50** non-comparable pairs explicitly excluded (`comparable=False`). 18-point foil scan vs symmetric 1-D +17.17%…+91.58% (mean +57.21%) and vs Dowell m=1 −29.83%…+58.36% (mean abs 23.49%); 10/18 between the two 1-D brackets, 8/18 above both. Observations apply only to this 18-case fixed-grid scan, not universal design rules.
- **OOD gate real check (`VERIFIED_OOD_REJECTED`)**: unseen `r4_staggered` (4×2 staggered 1.0×1.0 mm) real FEMM DC gives K_geom,total=**1.329260**; v003 feature domain `in_domain=False` (`outside_z=1.462`, `n_rows` outside) and raw-parameter domain also rejects → fallback to real simulation. Observation-only hard prediction +7.593% (`would_be_used=False`); 457,145 B temp raw cleaned. One OOD family only.
- **Core materials**: audit found and fixes addressed Ferroxcube polynomial temperature-bound risk (implementation-default conservative bound `[-40, 200] °C`, explicitly not a vendor claim, overridable by a future record `temperature_range_c`), 3C98 overlap warnings, 3F36 1 Hz gap / single-point extension diagnostics, and 3F4 inferred lower B bound. Dataset unchanged (41 rows); `artifacts/analytical/core_loss_examples_v015.json` has 6 real examples (3 in-domain, 2 explicit extrapolation, 1 rejected off-grid temperature) with provenance/warnings.
- **Literature/external data**: 10 new page-verified benchmark rows (20 total / 16 sources with v014; 9/20 measurement-type, 7/20 simulation; all `CURATED_NOT_REPRODUCED`), reproducibility assessment (1 immediately L0-reproducible, 1 partial sanity, 8 not directly reproducible), 6 OA papers / 48 `UNVERIFIED_SNIPPET_NOT_CURATED` snippets (10.25 MB PDF/GitHub downloads deleted), 25 GitHub repos screened → 4 permissive sources (MIT×3, Apache-2.0) / 114 `UNVERIFIED_EXTERNAL_REFERENCE` records (673 KB); no permissively licensed via 3D FEM dataset found. Dataset validator: **25 files / 902 records / 0 failures / 84 warnings**.
- **PLECS RPC**: port 1080 was listening; `plecs.get` returned HTTP 200 application-level fault (proof server executed the request); real `plecs.load`/`plecs.close` succeeded on a uniquely renamed temporary copy (`LLC16K_PMDOS_*`), source model SHA-256 unchanged. Bounded `plecs.simulate` attempts with 75 s (0.475 s window) and 45 s (5 ms window) both received server fault `-34000: Simulation exceeded maximum runtime`; **no waveforms** (`live_simulation_executed=false`, simulation `FAILED`, physical verification `UNVERIFIED`). Temp copies 2×100,912 B cleaned; no PLECS process/registry/preferences touched. Do not retry blindly; re-evaluate solver/sampling settings in the model with user approval or run in GUI.
- **Plans/audits**: `docs/workflows/l4_validation_plan_v015.md` (low-energy L4 calibration plan; no experiment run; all coupons NOT_RELEASED), `docs/reviews/v014_progress_audit.md` (subjective maturity ~22–27%), `docs/reviews/core_materials_audit.md`, `docs/research/via_3d_result_review_v015.md` (analytical scale check only), `artifacts/maxwell_planar3d_plan.json` (dry-run 4P4S block/interleaved Maxwell plan, 75 KB, no AEDT run).
- **Cleanup total**: V0.1.5 adds ~**521 MB** raw/temp data deleted after per-file size/SHA-256 manifests (268.63 + 28.18 + 42.10 + 112.81 + 58.47 + 0.46 + 10.25 + 0.20 MB), plus 0.29 MB GitHub scratch removed at integration; compact JSON/MD only in repo.

## V0.1.4 new results (honest scope)

- **Maxwell 3-D ↔ FEMM 2-D AC cross-check**: identical 5×0.5 mm copper cross-section, 1 A peak, rho=1.724e-8 Ω·m:
  - 100 kHz: FEMM 2-D R_ac/R_dc=**1.7628** vs Maxwell 3-D **1.6933** (+4.11% FEMM higher);
  - 400 kHz: FEMM 2-D **3.3494** vs Maxwell 3-D **3.3372** (+0.37%);
  - both are +42–51% above the infinite-width 1-D symmetric-slab reference, so the earlier 42–45% discrepancy of the Maxwell block is explained by finite-width 3-D edge current crowding, not a Maxwell solver error. 29.8 MB temp `.fem/.ans` cleaned after hashing.
- **Maxwell 3-D 2via double-layer copper coupon** (100 kHz, real AEDT 2026 R1 AC Magnetic/EddyCurrent): upper/lower copper 12×3×0.035 mm, two vias d=0.3 mm/25 µm plating/1.6 mm barrel; `analyze_returned=True`, `is_solved=True`, 2 adaptive passes converged (final energy error 0.0298%), 179,101 elements (31,085 copper tets), SolidLoss=**0.001208164069 W**, R_ac=**2.4163 mΩ** (peak-phasor convention). `UNVERIFIED_LIVE` only: single frequency, no multi-level mesh convergence, no low-frequency/DC anchor; R_dc_naive is a rough scale reference only. 268.3 MB temp project cleaned with SHA-256 manifest, no AEDT processes left. Not a production-grade via/winding model.
- **FEMM 2-D AC foil parameter scan** (`VERIFIED_LIVE_AC`): 18/18 real solves, widths 5/10/20 mm × thickness 0.1/0.35/0.5 mm × 100/400 kHz. R_ac/R_dc at 100 kHz = **1.1720–2.1149**, at 400 kHz = **1.4592–4.1379**; all above symmetric 1-D, +17.2%…+91.6%; vs single-sided Dowell m=1 −29.8%…+58.4%. Measured trend is **wider foil → higher R_ac/R_dc** (more single-sided-Dowell-like), opposite the preset naive expectation and reported as such. 49.2 MB raw `.fem/.ans` cleaned. Isolated 2-D foil only.
- **Core-loss material registry**: `analytical/core_materials.py` loads the 41-row vendor dataset; explicit material+temperature required, no default material, out-of-range conditions rejected unless `allow_extrapolation=True` with warning; marks N87 derived-k, 3C90 source discrepancy, 3C98 overlap, temperature non-interpolation, etc.
- **Curated literature benchmark points**: 10 points re-opened and verified on original Zotero PDF pages (Xie 2026 AC resistance 80.55 mΩ @1 MHz; Li 2023 4.24 mΩ @500 kHz; PIM 55.6 mΩ; Shen 2020 optimal unfilled via diameter ~0.25 mm; 3F35 45 mW/cm³ @500 kHz/40 mT; etc.) with `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`/`CURATED_NOT_REPRODUCED` status; dataset validator now **14 files / 717 records / 0 failures / 79 warnings**.
- **Cleanup total**: V0.1.4 adds ~347 MB deleted-with-hash-manifest (29.8 MB cross-check + 268.3 MB Maxwell via + 49.2 MB FEMM AC scan) on top of V0.1.3's ~520 MB; compact artifacts only in repo.

## V0.1.3 real simulation results (honest scope)

### Maxwell 3D EddyCurrent (AEDT 2026 R1 / `ansys.aedt.core` 1.9.0, non-graphical)
- Runtime `solution_type="EddyCurrent"` reports **`AC Magnetic`**; real `analyze=True`, `is_solved=True`, no solve errors; all temporary projects/results (~465 MB) deleted after recording SHA-256/size.
- **Model A single copper block** 20×5×0.5 mm, 1 A peak, 58 MS/m, reported SolidLoss (PyAEDT display mW noted):
  - 1 kHz R_ac/R_dc = **1.0010** (+0.10% vs 1-D), 10 kHz **1.0732** (+7.12%), 100 kHz **1.6933** (+44.86%), 400 kHz **3.3372** (+41.69%) vs isolated-slab 1-D `Re[(z/2)coth(z/2)]`.
  - Status `UNVERIFIED_LIVE` (highest-frequency 20% postcheck failed). Length-doubling control changed 100 kHz ratio only −1%; attributed to 3-D finite-width (5 mm) edge current crowding (inferred, no field plot exported); ~2–3% mesh sensitivity.
- **Model B two parallel foils** 2×(20×5×0.5 mm), 0.2 mm vacuum gap, opposite 1 A peak, 100/400 kHz:
  - per-foil R_ac/R_dc = **1.8969** (100 kHz) / **4.1829** (400 kHz), −19.46% / −12.57% vs Dowell m=1.
  - Status `VERIFIED_LIVE` within run-time 20% postcheck; independent validator default 15% threshold would FAIL the 19.46% point — both thresholds are reported.
- Independent validator with `--slab-tolerance 0.20`: overall **FAILED** honestly (1 VERIFIED [two-foils], 3 FAILED [block + 2 controls], 3 UNVERIFIED [aux probes/cleanup]); **no threshold was relaxed to fake a pass**.

### FEMM 2-D AC magnetics probe (`VERIFIED_LIVE_AC`)
- 10×0.5 mm copper foil, 1 m extrusion depth, 1 A peak series circuit, rho=1.724e-8 Ω·m.
- 0 Hz R_dc=**3.448 mΩ** (analytic match 5.7e-15); 100 kHz R_ac=**6.6219 mΩ** (R_ac/R_dc=**1.9205**); 400 kHz R_ac=**12.7801 mΩ** (**3.7065**); 400 kHz two-mesh copper noise **0.408%**.
- 2-D finite-width edge crowding places results between symmetric 1-D slab and single-sided Dowell m=1; 2-D probe only (no vias/terminations/core/3-D). 17.3 MB `.fem/.ans` deleted after hashing.

### FEMM coupled N=20 (DC 0 Hz 2-D, all 12 layouts)
- S=**1.2145–1.5036**, K_geom,total=**1.1468–1.3287**, R_total=0.3227–0.3739 mΩ; 66.64 A RMS/20°C barrel loss **0.2914–0.3608 W** (0/12 pass 0.25 W; fixed-S implied N_min **24–29**); old fixed-0 V upper bound was 0.793–1.086 W.
- Only 2-D DC isothermal lumped R_b(T); not AC/3-D/thermal. 16.18 MB temp raw deleted; mesh sensitivity 6209→9553 nodes, changes ≤0.022%.

### Literature / external datasets
- **OpenAlex**: 14/14 queries, 108 unique records (99 DOI, 37 OA URL).
- **Zotero local**: 114 PDFs read-only, 106 with hits, 496 raw snippets with page/DOI/PDF hash (`UNVERIFIED_SNIPPET_NOT_CURATED`); no Zotero modifications.
- **OA papers**: 4 parsed, 40 snippets; all PDFs/temp files (17.25 MB) deleted after hash.
- **GitHub external (permissive licenses only)**: MKF (MIT) 11 cases / 86 R_ac/R_dc reference points + 4 MAS (Apache-2.0) provenance-wrapped examples; no GPL/unlicensed code/data copied.
- **Core-loss Steinmetz**: 41 vendor-verified rows, 10 ferrites (Ferroxcube 8, TDK PC95/N87) from primary sources; distinctions between manufacturer-reported, derived, and unverified values are recorded.
- Dataset validator: **13 files / 707 records / 0 failures / 79 warnings** (warnings mostly repeated DOIs across snippet datasets and upstream `/home/...` comments in MKF quotes).
- Details: `docs/research/*_v013.md`, `datasets/SCHEMA.md`, and the `README.md`/manifest files inside `datasets/` subfolders.

## Repository map

```text
PlanarMag-Design-OS/
  AGENTS.md                     project rules for future agents/developers
  .github/workflows/ci.yml      GitHub Actions offline test matrix (Python 3.11 / 3.13; no solvers)
  docs/architecture/            overview + module status matrix
  docs/interfaces/              module contracts + unified data protocol
  docs/theory/formulas.md       formulas, units, assumptions and limits
  docs/workflows/               loops + artifact retention policy
  docs/research/                GitHub/literature surveys (v012, v013)
  docs/reviews/                 independent V0.1.1 evidence audit
  docs/roadmap/                 V0.2..V1.0 plan
  schemas/                      19 generated JSON Schemas
  datasets/                     provenance-checked compact literature/external/core-loss data
  src/planarmag/
    analytical/                 L0 conductor/transformer/core-loss/eddy-current reference formulas
    winding/                    connection-graph checker + layer-sequence synthesis
    geometry/                   via arrays, copper-exit polygons, spiral geometry, DRC helpers
    solvers/dowell/             classical + layer-resolved 1-D foil model
    solvers/femm/               FEMM DC current-flow + coupled barrel prototype + 2-D AC magnetics probe
    solvers/maxwell/            PyAEDT probes, models3d, live_benchmark, via3d_runner (dry-run)
    solvers/plecs/              probes, offline adapter, static structure parser
    optimization/               via scan/Pareto, nonuniform sharing loss budget
    experiments/                SQLite store, features, domain, fitting, active learning, archive
    eda/                        KiCad headless adapter (research boards, DRC clean)
    knowledge/                  Zotero read-only, OpenAlex (with retries), models, reproduction
    reporting/                  benchmark runner, figures, report support
  adapters/kicad/               bundled-python board builder (DRC-clean research coupon)
  adapters/maxwell/             UNVERIFIED scaffold
  databases/                    knowledge JSONL, literature catalog, SQLite simulation DB
  projects/BENCHMARK-001/       project spec + operating point
  artifacts/                    evidence: reports, figures, solver summaries, models, archive
  scripts/                      reproducible workflows, validators, report builder, audit, CI, cleanup
  tests/                        1635 unittest tests (13 skipped locally: opt-in live FEMM)
```

## Quick start (Windows PowerShell)

```powershell
cd "C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS"
python -m pip install -e . --no-deps

python scripts/run_v01_benchmark.py
python scripts/run_literature_learning.py
python scripts/run_capability_checks.py
python scripts/run_simulation_factory.py --fresh --budget 6   # 默认先归档旧 DB/模型/data_factory 到 artifacts/archive/
python scripts/assess_n20_loss_budget.py
python scripts/assess_n20_coupled_loss.py
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/validate_datasets.py
python scripts/summarize_new_data.py
python scripts/build_report.py
python scripts/audit_delivery.py
python scripts/run_ci_checks.py   # 离线子集，与 GitHub Actions 相同
```

Simulation/data scripts (local solvers/network; temp solver outputs are written under `D:\Temp\19863\opencode\...` and cleaned after hashing; all default to dry-run/offline where applicable):
```powershell
# V0.1.3–V0.1.4
python scripts/run_coupled_n20_full.py
python scripts/run_coupled_mesh_sensitivity.py
python -m planarmag.solvers.femm.ac_probe
python scripts/run_ac_crosscheck.py
python scripts/run_femm_ac_foil_scan.py
python scripts/run_maxwell_via_live.py --help
python scripts/validate_maxwell_results.py --slab-tolerance 0.20
python scripts/compact_solver_artifacts.py --audit D:\Temp\19863\opencode\<run_dir>

# V0.1.5 (real solvers/network only when explicitly requested; compact summaries only)
python scripts/run_maxwell_via_validation.py --execute          # launches AEDT; budgeted/timeboxed; temp cleaned
python scripts/validate_maxwell_via_results.py --via-summary artifacts/maxwell_via3d/via3d_live_summary.json --via-summary artifacts/maxwell_via3d_validation/via3d_validation_summary.json --output artifacts/validation/maxwell_via_validation_summary.json
python scripts/run_femm_ac_two_foil.py
python scripts/run_femm_ac_mesh_convergence.py
python scripts/run_femm_ac_multilayer.py
python scripts/run_femm_ac_airbox_sensitivity.py
python scripts/run_ood_family_check.py
python scripts/compare_ac_models.py
python scripts/compare_dowell_femm_scan.py
python scripts/run_core_loss_examples.py
python scripts/extract_oa_benchmarks_v015.py
python scripts/harvest_planar3d_data_v015.py --check
python -m planarmag.solvers.maxwell.planar3d_runner     # dry-run only; no AEDT
python scripts/run_plecs_llc_sim.py                     # dry-run/port probe; add --allow-rpc --execute only when authorized
python scripts/validate_datasets.py

# V0.1.6 (real solvers/network only when explicitly requested; compact summaries only)
python scripts/run_maxwell_via_validation.py --execute --outdir artifacts/maxwell_via3d_validation_v016 --cores 2 --total-budget-s 900
python scripts/run_maxwell_via_validation.py --resume-from artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json --execute --outdir artifacts/maxwell_via3d_validation_v016_complete --cores 2 --total-budget-s 580
python scripts/validate_maxwell_via_results.py --via-summary artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json --output artifacts/validation/maxwell_via_validation_v016_summary.json
python scripts/run_femm_ac_multilayer_mesh_v016.py
python scripts/run_femm_ac_two_foil_convergence_v016.py
python scripts/run_femm_ac_1mhz_probe_v016.py
python scripts/run_femm_ac_temperature_v016.py
python scripts/run_v003_independent_family_v016.py
python scripts/compare_multilayer_dowell_v016.py
python scripts/reproduce_curated_benchmarks_v016.py
python scripts/analyze_external_benchmarks_v016.py
python -m planarmag.solvers.maxwell.via_anchor_plan  # dry-run only; no AEDT
python scripts/summarize_new_data.py
```

## Key data factory result (V0.1.2 rebuild, unchanged in V0.1.3)

- v001 bootstrap ridge quadratic failed TEST (R² −0.3458, MAPE 6.27%), `CANDIDATE`.
- v002 GPR reached TEST R²=0.9983 but failed strict domain gate on VERIFY-A (0/5 in-domain), `CANDIDATE`.
- v003 GPR after 10-point domain expansion:
  - TEST (4 points): R² **0.9986**, MAPE **0.228%**, max rel error 0.366%;
  - unique VERIFY2 (5 independent `r3_staggered` points, no duplicate with VERIFY): R² **0.9892**, MAPE **0.595%**, max rel error **1.093%**, 5/5 in-domain; domain gate also rejects changes in raw geometry/material parameters (plating, barrel length, copper thickness, temperature, etc.).
  - `RELEASED_RESEARCH` for the **2-D DC fixed-0 V coupon only**; not AC/coupled/3-D/manufacturing. GPR uncertainty is not calibrated.

## Safety and scope

- All hardware and manufacturing conclusions remain **NOT_RELEASED**. DRC pass, solver convergence, Maxwell/FEMM probes, literature snippets and surrogate predictions are not hardware validation.
- Sibling projects (`100W半桥同步整流LLC`, 16.5 kW research folder, Zotero library) were only read, never modified.
- No third-party code was copied. Datasets contain only permissively licensed data or short literature snippets with provenance; see `datasets/SCHEMA.md` and `docs/research/`.
- Historical V0.1.1/V0.1.2 snapshots remain in `artifacts/archive/` (excluded from current manifest, never auto-deleted).
