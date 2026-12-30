# PLECS 稳态窗口自动化与 Maxwell↔PLECS 联合仿真接口（Studio V1）

> 研究用途 · 硬件 **NOT_RELEASED**。本文档描述 `src/planarmag/studio/plecs_cosim.py` 的自动化层、现有真实证据、20+20 周期缺口、参数交换重复计入规则与真实运行授权边界。所有数值均来自现有 PLECS 4.7.5 热启动仿真后处理或离线合成测试，不是实测、不是冷启动结果、不是硬件放行证据。

## 1. 现状（只读汇总的现有真实证据）

来源（只读）：

- 运行目录 `artifacts/experiments/PM020-20261229-01a2c024/runs/plecs/86e5e229acd97900/1798527798-a9087ff1/`：`wave.npz`、`rpc.json`、`job.json`、`PM020_7512b704db10.plecs`
- 分析目录 `artifacts/experiments/PM020-20261229-01a2c024/analysis/1798527798-a9087ff1/`：`result.json`、`harmonics.json`、`cycles.csv`、`per_cycle.csv`
- 旧窗口 `artifacts/plecs_live/llc_sim_local_summary_v017.json` + `llc16k_waveforms_local_v017.csv`
- 配置 `projects/EXPERIMENT-020/campaign.json`、`artifacts/plecs_llc16k_structure.json`
- 交叉核对 `artifacts/runs/PM020-OC20-20261229/tasks/T10|T11|T12`（只读）

| 项目 | 数值 / 状态 |
|---|---|
| 工况 | 48 V `eqA48_5` 热启动（`labHot=1, Ctl=0, Pdel=0, Bus_Td=-1`，`V_DC=48`，模型头 `TimeSpan=0.475 s`） |
| 单次连续 `plecs.simulate` | 1.2 ms 仿真，`OutputTimes` 仅覆盖末 240 µs（0.96–1.2 ms，12001 点 @ 20 ns，53 列），simulate 用时 29.884 s（`SolverOpts.Timeout=150 s`） |
| 原始返回窗 | 240 µs、12001×53、30 个 GH 上升沿 → **29 个完整周期**（边沿跨度 0.96458–1.1986 ms） |
| 现有分析窗 | 取最后 17 个沿 = **16 周期**（1.06947–1.19859 ms，129.12 µs），重采样 16×256 = 4096 点 |
| 开关频率 | **123.9157 kHz**（`switching_span_hz` 123.762–124.069 kHz，20 ns 网格量化；指令频率 123.9098 kHz） |
| 绕组/支路电流 RMS（16 周期） | `Ir_A=5.2531 A`、`Im_A=2.5326 A`、`Ip_A=4.4890 A`、`Ia_A=7.1036 A`、`Ib_A=7.1580 A` |
| 功率（16 周期） | `Pin=103.9574 W`、`Pout=99.9949 W`（效率 96.188%）、`T1_in=T1_out=102.7046 W`（模型 KCL/理想变压器恒等，不是独立测量） |
| 部分损耗预算 | 已分配 6 项 2.7507 W（含 winding 0.72265 W = R_wp 0.34494 + R_ws 0.37771）、`ΔE/T=-0.004083 W`、**未分配残差 1.215834 W**（Pin 的 1.1696%，`<3%` 限值） |
| 未分配残差性质 | **不是实测损耗**；是仿真代数量，开关/SR/缓冲/辅助/磁芯/交流绕组等未分解 |
| 16 周期 8+8 半窗检查 | 最大漂移 **0.049866%**（`Ib_A` RMS），`steady_fraction<1%`，仅覆盖这 129.12 µs 热启动近稳态窗 |
| KCL 检查 | `kcl_fraction=1.27e-16`（理想变压器/KCL 构造恒等，非独立测量） |
| 谐波 | `harmonics.json` 6 信号 1–15 次带限；`Ir_A` 基波 RMS 5.2058 A、THD(2–15) 0.1343；15 次以上残差在 `Vp_V` 可达 RMS 的 18.21%（带限警告） |
| 信号映射边界 | 53 列中 8 个原始通道（扣除 Vload/Iload 由 R_o 绑定后 7 个独立序列）；映射仅部分数值印证 |

## 2. 16 周期 vs 任务书 20+20 周期：差距与判定

- 任务书判据：**连续两个各含 20 个完整开关周期的窗口**（共 **40 周期**），均值及绕组电流 RMS 相对变化均 `<1%`。
- 40 周期所需时间：`40 / 123.915737 kHz = **322.79 µs**`（若窗口起点相位任意，最坏情况保证 40 完整周期需 41 个周期 ≈ **330.87 µs**）。
- 现有原始返回窗只有 **240 µs / 29 完整周期**，缺 **11 周期**（约 88.8 µs）；因此：
  - `task_20plus20.evaluable = false`
  - `task_20plus20.satisfied = false`
  - `task_20plus20.unsatisfiable_with_current_evidence = true`
  - `task_20plus20_status = "UNVERIFIED"`，整体 `status = "UNVERIFIED"`
- 现有 16 周期 8+8 检查（0.0499% 漂移）**不是** 20+20，不能替代、不能外推到 323 µs 跨度，也不能外推到冷启动/长期热稳态。
- 旧 V0.1.7 0–0.2 ms 返回窗：**REJECTED / UNVERIFIED**。依据：`llc_sim_local_summary_v017.json` 为 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`；CSV 1001×54 中 GH 上升沿 **0**、46 列恒 0、仅 7 列初始/哨兵常量；`Pin=Pout=0 W`；窗终点 0.2 ms 远早于冷启动 `Pdel=3.222857 ms`、`Bus_Td=8.522857 ms`（`Bus_Tr=0.09984 s`）。只看“漂移”会因全零信号得到 0% 的假稳态。
- 冷启动（`labHot=0`，0–0.475 s）：**UNVERIFIED**。现有全窗/长时尝试（v015 75 s、v015 partial 45 s 未发 `TimeSpan`、v016 600 s）均以 fault `-34000` 超时且无波形；不存在成功冷启动波形。

## 3. 稳定 API（`src/planarmag/studio/plecs_cosim.py`）

| API | 行为 / 默认状态 |
|---|---|
| `preflight_plecs() -> dict` | 只读预检：PLECS 可执行/版本、模型 SHA（基线 `8b416f4b…e78b7`）、种子 SHA/eqA48_5 工况（基线 `4cf5aae8…5362d`）、`127.0.0.1:1080` TCP connect+close（**不发 RPC 字节**）、只读进程列表（`tasklist`/`ps`）、未决 `pending.json`、内存/磁盘、RPC 首选项只读状态、已有分析。绝不发 RPC/启停进程/写文件/写注册表。返回 `ok/status/checks/diagnostics/...`；缺失或失败 → `ok=false, status="BLOCKED"`，不抛环境异常；全部通过 → `status="READY_FOR_AUTHORIZED_LIVE_RUN"`。支持注入 `socket_factory/process_lister/install_roots/memory_reader/disk_reader/model_path/seed_path/expected_*` 供离线测试。 |
| `catalog_plecs_evidence() -> dict` | 只读汇总现有真实证据（§1/§2 数值），返回 `hot_start`、`old_startup_window`、`old_startup_window_rejected=true`、`cold_start(status=UNVERIFIED, verified=false)`、`gaps`、`task_20plus20_status`；文件缺失/不可读 graceful：`missing` 列表 + 对应字段 `None`/`MISSING`，不抛异常；`status` 为 `COMPLETE/PARTIAL/MISSING`。 |
| `validate_waveform_arrays(t, values, ...)` / `assess_steady_window(window, cycles=16, samples_per_cycle=256)` | 离线独立评估：自带滞回上升沿检测（数字门极 0.4/0.6，单正弦自动过零+2% 滞回）、周期切片、均匀重采样、均值/RMS、半窗漂移、Pin/Pout/T1 功率、LLC KCL、FFT 1–15 次谐波复相量/THD、20+20 双窗判据。`window` 可为数组 dict、原始 PLECS `{"Time","Values"}`、现有分析 `result.json`（自动链接原始 `wave.npz` 独立重算；仅给摘要 dict 时标注 `source_kind="analysis_summary"`）、`wave.npz`、CSV 或目录。非法输入抛 `ValueError`（缺失路径 `FileNotFoundError`）。 |
| `build_cosim_exchange(project, maxwell_result=None, plecs_result=None) -> dict` | 生成双向接口文档：`plecs_to_maxwell`（Ir/Ia/Ib RMS、直流、基波+2–15 次复相量、频率、温度/工况、来源/限制）与 `maxwell_to_plecs`（Lm、漏感、绕组 R_dc/R_ac/F_R、端口、来源、单位归一化），并输出 `duplicate_risk` 重复计入审计与 `joint_validation` 检查。默认复用现有热启动证据；缺数据 → `UNVERIFIED`。 |
| `plan_steady_window_run(project=None, target_cycles=40, ...) -> dict` | 生成 20+20 热启动运行计划/规格，默认 `executed=false, rpc_called=false, status="PLANNED"`；模型/种子缺失或哈希不符 → `PLANNED_BLOCKED` + `blocking_issues`。 |
| `run_hot_start_window(spec, out_dir, allow_live=False, ...) -> dict` | 默认 dry-run：校验规格、返回 `PLANNED_DRY_RUN`，**不调用 RPC、不探测端口、不创建 out_dir、不写文件**。只有 `allow_live=True`（**必须由主控/用户授权**）才走受控 RPC 路径。见 §6。 |

评估输出关键字段：`status`（`PASS/FAIL/UNVERIFIED/REJECTED`）、`task_20plus20_status`、`available_complete_cycles`、`cycles_used`、`max_half_window_drift_pct`、`old_startup_window_rejected`、`rejection_reasons`、`signals`、`power`、`kcl`、`harmonics`、`task_20plus20`。**不足 40 完整周期一律 `task_20plus20_status="UNVERIFIED"` 且 `evaluable=false, satisfied=false, unsatisfiable=true`**，即使 16 周期半窗漂移 <1%。0 边沿/零功率启动偏窗、或 `Pdel>0` 且窗终点早于使能时刻 → `status="REJECTED", old_startup_window_rejected=true`。

## 4. 热启动边界（不能越过的声明）

- 仅支持 **48 V `eqA48_5` 热启动**（`labHot=1`，预置 `Vinitial/C_v_init/Cr0/CsA0/CsB0/Cd0/Ir0/Im0` 与控制器种子，`Pdel=0, Bus_Td=-1`）的近稳态数值窗口；**不是冷启动**，也没有证明启动暂态完成或长期热稳态。
- 现有返回窗只有 1.2 ms 仿真的最后 240 µs；0–0.96 ms 未返回；16 周期窗只是这 240 µs 的最后 129.12 µs。
- 256 点/周期为重采样网格（原生 20 ns ≈ 403.5 点/周期）；峰值相对原始 20 ns 采样最多低约 8.07%，15 次谐波幅度偏差 ≤0.90%；15 次以上分量未包含（`Vp` 残差可达 RMS 18.21%）。峰值/高频不能当高精度计量。
- 1.2158 W 未分配残差是仿真代数残差，**不是实测损耗**，不能标为开关/缓冲/辅助/磁芯实测损耗；L4 实测为 0。
- 温度 20 °C 是项目材料输入假设（`campaign.json.material.temperature_c`），不是实测温度；模型无热网络/温漂。
- 谐波复相量约定：`x(t) ≈ dc + √2 Re[ Σ_k X_rms[k] e^{j·2π·k·f0·(t−t_start)} ]`，`phase_rad = angle(X_rms[k])`，相位参考为分析窗起点 `t_start`。旧 `harmonics.json`（`y_k ~ A_k cos(2πkf0(t−t0) − phase_rad)`）转换为 `X_rms = amplitude_rms·e^{−j·phase_rad}`；它缺少基波相位 → 基波复相量 `None`，激励状态 `UNVERIFIED`（默认优先用原始 `wave.npz` 重算，基波复相量完整）。
- 所有输出标 `hardware="NOT_RELEASED"`；物理/硬件结论保持 `UNVERIFIED`。

## 5. Maxwell↔PLECS 参数交换与重复计入规则

### 5.1 PLECS → Maxwell 激励

由 `build_cosim_exchange` 的 `plecs_to_maxwell` 给出：`excitation_currents`（至少 `Ir_A/Ia_A/Ib_A`，含 `rms_a`、`dc_a`、`fundamental`、`harmonics_2_to_15`、`thd_2_15`、`fft_rms_a`；每阶含 `complex_rms {re,im}`、`rms_a`、`phase_rad`、`frequency_hz`）、`frequency_hz`、`temperature_c`、`operating_condition`（48 V、eqA48_5 热启动、驱动频率、负载等）、来源与带限/相位参考限制。完整性要求：三个电流的 RMS、基波复相量与 2–15 次全部复相量 + 频率均存在才 `AVAILABLE`，否则 `UNVERIFIED` 并列出 `missing`。

### 5.2 Maxwell → PLECS 参数回填

`maxwell_to_plecs.parameters` 归一化：`Lm`（H）、`leakage_inductance`（H）、`windings.<primary|secondary_a|secondary_b>` 的 `R_dc`（Ω）、`R_ac`（Ω）、`F_R`（-）、`frequency_hz`（Hz）、`ports`、`source`、`units="SI"`。支持 `{"value","unit"}` 单位换算（H/mH/uH/nH、ohm/mohm/kohm、Hz/kHz/MHz；`R_dc_mohm` 键后缀自动按 mΩ）。缺数据/未提供 → `UNVERIFIED`（仅部分 → `PARTIAL`）。**注意**：现有 Maxwell 证据是 via/foil coupon（如 2via R_ac≈2.4 mΩ），不是 LLC 变压器 Lm/漏感/绕组提取，不得当作变压器绕组参数回填；未提供 `maxwell_result` 时明确保持 `UNVERIFIED`。

### 5.3 重复计入检查（必须遵守）

PLECS `LLC16K.plecs` 模型已包含（从源模型只读解析，回退常量同值）：

| Maxwell 常见提取量 | PLECS 内建变量/路径 | 当前值（热启动模型） | PLECS 内已计损耗/作用 |
|---|---|---|---|
| `Lm` 磁化电感 | `Lmag3`（另有 `L_m` 参数） | `Lmag3=1.2238751426830944e-05 H`（`L_m=1.1970800954476011e-05 H`） | 励磁支路电感 |
| 漏感/串联电感 | `L_ext + Lp3 + L_stray` | `3.33729223e-06 + 1.0658729087905526e-07 + 0 = 3.443879520879055e-06 H`（≈谐振电感 `Lr`） | 已在实际串联/谐振路径中 |
| 原边绕组电阻 `R_dc/R_ac/F_R` | `R_wp` | `0.0125 Ω` | `R_wp·rms(Ir_A)²` ≈ 0.34494 W |
| 副边绕组电阻（A/B 共用） | `R_ws` | `0.00371405 Ω` | `R_ws·(rms(Ia_A)²+rms(Ib_A)²)` ≈ 0.37771 W |

记录的热启动 16 周期 winding 损耗合计 **0.72265 W**（`result.json.losses_w.winding`）。

规则（`duplicate_risk.policy = "override_or_loss_post_process_never_add"`）：

1. **禁止直接相加**：不得在保留 PLECS 内建 `Lmag3 / L_ext+Lp3+L_stray / R_wp / R_ws` 的同时，把 Maxwell 提取的 Lm、漏感或绕组铜损（`R_ac·I_rms²` / `F_R·R_dc·I_rms²`）再加到 PLECS 电路或损耗预算上。若这么做，反例显示会重复计入 0.72265 W（原边 0.34494 W + 副边 0.37771 W，winding 损耗被计两次）；若把 Maxwell Lm 作为额外磁化电感并联/串联叠加，则重复计入励磁电流与磁化能量。
2. **允许方式 A — `override_modelvar`**：通过 `ModelVars` 或已记录单变量差异的临时副本覆盖 `Lmag3`、`L_ext`（及 `Lp3/L_stray` 路径作为一组）、`R_wp`、`R_ws`（单个 `R_ws` 同时覆盖副边 A/B；若要区分 A/B 需模型改动/单独评审）。覆盖后 PLECS 输出损耗已包含新参数，**不得**再加 Maxwell 损耗；记录新 SHA/差异。
3. **允许方式 B — `loss_postprocess`**：保留原模型，用 PLECS 导出的绕组电流 RMS 计算 Maxwell 铜损，并**替换**损耗预算中对应的 `R_wp·rms(Ir)²` / `R_ws·(rms(Ia)²+rms(Ib)²)` 项；禁止把 Maxwell 铜损加到原 `winding` 项上。需注明被替换项与残余未分配损耗，不得把 1.2158 W 残差标为实测损耗。
4. **不得同时使用 A 与 B**（否则计两次）。
5. `duplicate_risk` 始终列出 `plecs_model_already_contains`；当提供了 Lm/漏感/绕组电阻时 `present=true, level="HIGH"` 并逐项给出 `already_in_plecs_model=true, naive_add_double_counts=true, recommended_mode`；未提供 Maxwell 参数时 `level="UNVERIFIED"`。
6. `joint_validation` 仅检查接口完整性、频率一致性（5% 带）、温度一致性（±1 °C）与重复计入政策声明；不验证 Maxwell 求解收敛或 PLECS 准确性，不产生物理/硬件放行结论。

## 6. 20+20 热启动运行计划（`plan_steady_window_run`，默认 `PLANNED`）

默认只读真实计划（`plan_hash=a9db84a0c6b815a81a45fb133c68ba12fd54b942e5b9c51f7579027335a5765d`，相同输入下可复现）：

| 项目 | 默认值 |
|---|---|
| 工况 | 48 V `eqA48_5` 热启动（`labHot=1, Ctl=0, Pdel=0, Bus_Td=-1`），仍为 1.2 ms 单次仿真（`SolverOpts.TimeSpan=0.0012 s`），原模型不改 |
| 输出窗 | **0.8–1.2 ms**（0.4 ms），**OutputTimes = 20001 点 @ 20 ns**（`linspace(0.0008, 0.0012, 20001)`，inclusive endpoints，`OutputTimesOption="specified"`） |
| 周期估算 | 标称周期 8.07 µs；期望完整周期 ≈ **49**（0.4 ms / 8.07 µs = 49.57 → 49）；最坏相位仍保证 ≥ **48** 完整周期（≥40，余量 ≥8 周期）；40 周期纯跨度 322.80 µs，最坏相位保证需 41 周期 = 330.87 µs |
| 备选窗口 | 0.76–1.2 ms（0.44 ms，**22001 点**，期望 54 / 最小保证 53 完整周期）；紧凑 41 周期窗（起点 ≈0.86913 ms，非整数 20 ns 网格，仅参考） |
| 超时 | 默认 `plecs_timeout_s=150.0`（来自 `campaign.json.plecs.timeout_s`；无项目配置时回退 180 s，可显式覆盖）；`rpc_timeout_s=max(195, solver+15)=195.0 s`；load/close 5 s；仅 1 次 `plecs.simulate`，失败不自动重试、不升级超时 |
| 代价估算（规划区间，非承诺） | 基线 simulate 29.884 s / 12001 点；新窗输出行数 +67%（20001 点，约 106 万数值）；预计 simulate **29.88–44.83 s**、wall **31.08–47.33 s**；Plain XML-RPC 响应体大小未实测，需核对 64 MB 响应上限 |
| 哈希/规格 | `source_model.sha256_expected=8b416f4b…e78b7`、`seed.sha256_expected=4cf5aae8…5362d`；`OutputTimes` 规格哈希、`plan_hash`；种子 `eqA48_5` 参数完整写入 `simulate.model_vars` |
| 临时副本/清理 | 唯一改名副本 `PM020_STEADY_<12hex>`，仅改顶层 `Name "..."` 一行；原模型永不写；临时目录总是在结束后删除并生成 `cleanup_manifest.json`（相对路径、字节数、SHA-256） |
| 失败保留 | `out_dir` 保留 `result.json`、`rpc.json`、`run.log`、`cleanup_manifest.json`（有效波形时 `wave.npz` + `assessment.json`）；真实记录故障码/耗时/错误，不伪造波形 |
| 验收门槛 | 3 次 RPC 顺序 load→simulate→close 全部 `VERIFIED_LIVE`；simulate 仅 1 次；源模型前后 SHA 不变；副本还原 SHA == 源；波形形状 `(20001, 53)`、全有限、时间 0.0008–0.0012 s、均匀 20 ns；可用完整周期 ≥40；20+20 双窗 PASS（均值与绕组 RMS 相对变化 <1%）；半窗漂移 <1%；KCL≤0.02（可得时）；临时目录已删。通过状态仅 `PASS_20PLUS20_HOT_START_NUMERICS_ONLY`（仅 48 V 热启动 20+20 数值判据；冷启动/长期热稳态/容差收敛仍 UNVERIFIED；1.2158 W 非实测；硬件 NOT_RELEASED） |

## 7. `run_hot_start_window`：dry-run 与受控真实运行

- **默认 dry-run（`allow_live=False`）**：仅校验 spec 与 `plan_hash`，返回 `status="PLANNED_DRY_RUN"`、`executed=false`、`rpc_called=false`；不调用 RPC、不探测端口、不创建 `out_dir`、不写任何文件、不触碰模型/PLECS。
- **`allow_live=True`（仅主控/用户授权后）**：
  1. 门卫（不通过则 `BLOCKED`，不发 RPC）：out_dir 必须无既有 `result.json`；源模型存在且 SHA-256 == spec 期望；种子存在、SHA 一致、`seed.model == 源模型 SHA`、`eqA48_5` 存在且 1.2 ms / `V_DC=48, labHot=1, Ctl=0`；`127.0.0.1:1080` 只读 TCP 探测正在监听（可注入 `port_checker`）；否则 `BLOCKED_MODEL_NOT_FOUND / BLOCKED_MODEL_SHA_MISMATCH / BLOCKED_SEED_* / BLOCKED_PORT_NOT_LISTENING / BLOCKED_OUT_DIR_NOT_FRESH`。
  2. 在临时根目录（默认 `D:\Temp\19863\opencode`，可用 `PMDOS_PLECS_TEMP_ROOT` 或 spec/参数覆盖）创建 `plecs_hot_window_<run_id>_<hex>/`，写入唯一改名副本，校验“仅 Name 行变化、还原 SHA==源 SHA”。
  3. 仅一次 `plecs.load(<临时副本绝对路径>)`、一次 `plecs.simulate(<唯一临时模型名>, optStruct)`、`plecs.close(<唯一临时模型名>)`（仅 load 成功后；不针对用户原模型 `LLC16K`）。`optStruct = {"OutputFormat":"Plain","ModelVars":<种子参数>,"SolverOpts":{"Timeout":<timeout>,"TimeSpan":0.0012,"OutputTimes":[...20001点...],"OutputTimesOption":"specified"}}`。load/close 走 `plecs_adapter.call_plecs_rpc`；simulate 走 `scripts/run_plecs_llc_sim._local_bounded_rpc_call`（不可用时回退适配器并受 5 s 上限约束）；仅 loopback。
  4. 成功后保存 `wave.npz`（`t`,`values`，原子替换）、运行独立离线评估 `assessment.json`、`rpc.json`、`run.log`、`result.json`、`cleanup_manifest.json`。finally 中关闭临时模型、复核源模型 SHA 未变、清理临时目录并记录清单；任何异常/超时/形状错误返回真实 `FAILED`（`FAILED_RPC_LOAD* / FAILED_RPC_SIMULATE* / FAILED_WAVEFORM_SHAPE / FAILED_INTERNAL_ERROR` 等），保留记录，不自动重试。
  5. 运行状态：`WAVEFORM_RETURNED` 仅表示收到并解析了波形；`acceptance.status` 另行判定（全部门槛通过 → `PASS_20PLUS20_HOT_START_NUMERICS_ONLY`；KCL 不可得时 → `PASS_20PLUS20_NUMERICS_KCL_UNVERIFIED`；否则 `FAILED_ACCEPTANCE`）。

## 8. 真实运行授权与安全约束

- **本子代理未调用 `run_hot_start_window(..., allow_live=True)`，未发任何 XML-RPC/网络请求，未启停/终止任何 PLECS 进程，未写注册表/首选项/原模型，未做 git 写操作，未触碰外部 PM020 工作区或运行中的 AEDT PID 20600。**
- 2026-12-29T18:50:06Z 执行 `preflight_plecs()` 只读结果：`ok=true, status=READY_FOR_AUTHORIZED_LIVE_RUN`；PLECS 4.7.5 `D:\PLECS\PLECS.exe`；模型 SHA 与种子 SHA 均匹配基线；端口 1080 正在监听（只读 connect+close，无 RPC 负载）；`tasklist` 只读观察到 PLECS.exe PID 7856、24132（未操作）；无未决 `pending.json`；内存可用 3.74 GiB（≥3 GiB，接近门槛）；磁盘 project 59.31 GiB / temp 73.91 GiB；`.writer` 文件存在（仅存在性，未加锁/未写）。该端口监听属于现有用户 PLECS 会话，不代表已授权运行。
- 真实运行必须先获得主控/用户明确授权，并由主控确认：(a) 无并发 PM020/其他 worker 使用 PLECS；(b) 不与其他子代理并行操作 1080 端口；(c) 接受 150 s solver / 195 s RPC 超时与单次尝试、不盲目升级超时；(d) 明确本运行只针对热启动 20+20 数值判据，不扩展为冷启动/热稳态/硬件放行。任何来源模型哈希不符、端口未监听、未决锁或内存不足都应返回 `BLOCKED`，不得绕过门卫。
- 失败/不满足时必须保留真实 `FAILED/BLOCKED/UNVERIFIED` 记录；不得把 `PASS_20PLUS20_HOT_START_NUMERICS_ONLY` 表述为冷启动/长期稳态/逐器件损耗闭合/实测效率/制造或安全放行。硬件始终 **NOT_RELEASED**。
- 临时文件政策：真实运行仅在临时根下创建唯一改名副本与临时原始结果，结束后全部删除并在 `out_dir/cleanup_manifest.json` 记录每个文件相对路径/大小/SHA-256；仓库内不写入 `.plecs` 副本或原始大文件。

## 9. 测试（全离线）

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -B -m unittest tests.test_studio_plecs_cosim -v
```

`tests/test_studio_plecs_cosim.py` 共 37 项测试，全部离线：不连接 1080、不发 RPC、不启动/终止 PLECS；preflight/runner 均注入假 socket/进程列表/假 RPC 并在临时目录使用合成模型/种子夹具；真实证据测试仅只读读取仓库文件。覆盖：

- preflight 结构/就绪/端口关闭/模型缺失/哈希不符/pending 锁/非法参数/不调用 RPC；
- catalog 真实数值（29 完整周期、20+20 UNVERIFIED、旧 0.2 ms 拒收、冷启动 UNVERIFIED）、缺文件 graceful、部分证据回退；
- 波形评估：50 周期纯正弦自动过零 → ≥40 完整周期 20+20 PASS；29 完整周期 → UNVERIFIED 不可满足；16 周期 RMS/均值/功率/KCL 手算核对；KCL 非零反例；谐波复相量与 THD（5 sin + 1 sin(3ω+0.5) → 基波 5/√2、3 次 1/√2、THD 0.2）；半窗漂移手算与 FAIL；20+20 振幅阶跃 FAIL；0 边沿/零功率/冷启动 Pdel 门卫 REJECT；非法输入拒绝；真实 `result.json`（链接 wave.npz）独立重算漂移 0.049866%、谐波与 `harmonics.json` 一致、旧 CSV 拒收；
- cosim：现有热启动证据激励、合成 Maxwell 参数/单位换算/谐波复相量/重复计入 HIGH + 0.7226 W 反例、缺数据 UNVERIFIED、旧 `harmonics.json` 相位换算与基波复相量缺失标记、频率不一致 FAIL；
- 计划：默认窗口/点数/周期/代价/超时/哈希/验收门槛/`executed=false`、项目覆盖、非法参数、缺模型 `PLANNED_BLOCKED`；
- runner：dry-run 不写不调用；门卫 BLOCKED 且不调用 RPC；mock 成功全契约（唯一改名副本、单次 simulate、OptionTimes 20001、KCL、20+20 PASS、staging/cleanup/源 SHA 不变）；load 失败、simulate 超时 fault `-34000`、错误形状、注入异常均真实 FAILED 且保留记录/清理临时；全部公开输出严格 JSON（`allow_nan=False`）。

测试结果（2026-12-30 本机离线运行）：**37 tests, OK**（日志见 `artifacts/v1_studio/subagents/T13/report.md`）。
