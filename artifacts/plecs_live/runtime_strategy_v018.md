# PLECS LLC16K 运行策略量化评估（v018）

生成时间：2026-12-29T05:34:45+00:00　schema：`plecs_runtime_strategy_v018`　状态：**UNVERIFIED_PLANNING_ONLY**（仅规划；未调用 RPC、未操作 PLECS、未修改模型）

> 硬件/制造：**NOT_RELEASED**；物理验证：**UNVERIFIED**。所有未观测窗口的耗时均为条件算术情景（I），不是仿真结果或承诺。

## 1. 结论摘要

- 唯一非零窗口实测基线（仍为 UNVERIFIED 部分窗口）：v017 `SolverOpts.TimeSpan=0.0002 s` 返回 1001 点 × 53 列，`plecs.simulate` **15.895 s**（load 0.450 + close 0.492，脚本墙钟 17.043 s）；源模型 SHA-256 `8b416f4b…e78b7` 未变。
- 0.475 s 完整窗口：2,375,000 个 MaxStep 步下界、**95,000,000 个 5 ns tick**（40×）。600 s 内跑完要求平均 ≤ 6.316 µs/tick（≥158,333 tick/s）；v017 的 0.2 ms 吞吐仅 2516.51 tick/s。
- 线性外推（固定开销 F=0…15 s 情景）：0.1 ms **7.9475–15.4475 s**，0.5 ms 17.2375–39.7375 s，完整 0.475 s **2140.625–37750.625 s**（0.595–10.486 h）。完整窗口要在 600 s 内完成需 F ≥ 15.649 s（≥98.45% 的 v017 simulate 时间都是固定开销）。
- **0.1 ms 是最高性价比的下一个窗口**：与已观测 0.2 ms 联合可分离 F 与边际斜率（F̂ = 2·t(0.1 ms) − 15.895 s）；0.5 ms 检验线性（2.5×）；1 ms/2 ms 仅在获批后作为条件性 tier B；0.2 ms 已观测不重复（除非 S2 A0 重复性基线单独批准）。
- 全部 0.1/0.2/0.5/1/2 ms 窗口均在 Pdel=3.222857 ms 之前、母线斜坡（Bus_Td=8.522857 ms 起）之前：只能验证 TimeSpan 生效、可步进性、启动数值健康与耗时缩放，**不能**证明开关、SR 时序、稳压、稳态、收敛、能量平衡或任何硬件结论。

## 2. 量化窗口表（O 输入 → I 派生）

| 窗口 | 时长 | CScript tick（Ts=5 ns） | MaxStep 步下界（2e-7 s） | 周期@f_min | 周期@f_max | 阶段 | 预计 simulate / s（F=0…15 s） |
|---|---|---|---|---|---|---|---|
| W_0p1ms | 100 µs | 20,000 | 500 | 11.5 | 15.5 | PRE_DRIVE_BUS_ZERO | [7.9475, 15.4475] |
| W_0p2ms | 200 µs | 40,000 | 1,000 | 22.9 | 31 | PRE_DRIVE_BUS_ZERO | [15.895, 15.895] |
| W_0p5ms | 500 µs | 100,000 | 2,500 | 57.3 | 77.5 | PRE_DRIVE_BUS_ZERO | [17.2375, 39.7375] |
| W_1ms | 1 ms | 200,000 | 5,000 | 114.7 | 155 | PRE_DRIVE_BUS_ZERO | [19.475, 79.475] |
| W_2ms | 2 ms | 400,000 | 10,000 | 229.4 | 310 | PRE_DRIVE_BUS_ZERO | [23.95, 158.95] |
| REF_5ms | 5 ms | 1,000,000 | 25,000 | 573.4 | 775 | DRIVE_STARTED_BUS_ZERO | — |
| REF_full_0p475s | 475 ms | 95,000,000 | 2,375,000 | 54472.5 | 73625 | FULL_MODEL_HEADER_WINDOW | — |

时间轴（O，参数/代码）：Pdel=3.222857 ms 前相位冻结、无驱动；最早可能驱动 ≈ Pdel+t_dead=3.223007 ms；Bus_Td=8.522857 ms 前母线斜坡输出 0 V；Bus_Td+Bus_Tr=0.108362857 s 斜坡到终值；Watch_step=0.471 s、Watch_steady=0.474 s、模型头 TimeSpan=0.475 s。

## 3. 固定开销 F 情景与完整窗口（I，条件算术）

| F / s | 斜率 s/s | tick 成本 µs | MaxStep 步成本 ms | 0.1 ms | 0.2 ms（观测） | 0.5 ms | 1 ms | 2 ms | 0.475 s | 0.475 s / h |
|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 79,475 | 397.4 | 15.895 | 7.9475 | 15.895 | 39.7375 | 79.475 | 158.95 | 37750.625 | 10.486 |
| 2 | 69,475 | 347.4 | 13.895 | 8.9475 | 15.895 | 36.7375 | 71.475 | 140.95 | 33002.625 | 9.167 |
| 5 | 54,475 | 272.4 | 10.895 | 10.4475 | 15.895 | 32.2375 | 59.475 | 113.95 | 25880.625 | 7.189 |
| 10 | 29,475 | 147.4 | 5.895 | 12.9475 | 15.895 | 24.7375 | 39.475 | 68.95 | 14010.625 | 3.892 |
| 15 | 4,475 | 22.4 | 0.895 | 15.4475 | 15.895 | 17.2375 | 19.475 | 23.95 | 2140.625 | 0.595 |

- v017 实测：tick 吞吐 2516.51 tick/s、62.91 步/s；若 tick 主导，每 tick 综合成本上限 397.38 µs；若步主导，每步上限 15.895 ms。单一窗口无法区分二者。
- `plecs.load` 0.450 s + `plecs.close` 0.492 s + 脚本其他 ≈ 1.148 s 为非 simulate 固定开销；F 仅指 `plecs.simulate` 内部的初始化/代码生成/编译等固定开销，未知。
- v017 返回信号呈静默样貌（46 列恒 0、2 列恒 999、5 列仅在首个输出步跳变一次）；若电路在 0–0.2 ms 确实近似静态，则 15.895 s 很可能主要由每 tick 离散任务/调度或每步固定开销主导（I），A1/A2/A3 消融可直接检验。

## 4. 参数敏感性（量化）

| ID | 参数 | 对时间/步数的影响（量化或 U） |
|---|---|---|
| PARAM_01_CSCRIPT_TS | Startup_SR CScript Ts = T_tick = 5e-9 s (fixed-step discrete task) | Unknown share of the 15.895 s until A1/A2 are measured. If tick-bound, 10x/100x fewer ticks predicts 1.59-15.09 s / 0.16-15.01 s across F=0..15 s; if runtime is unchanged, tick count is not the binding cost. |
| PARAM_02_MAXSTEP | Solver MaxStep = 2.0e-7 s | If accepted steps track the MaxStep cap, 10x/100x relaxation predicts 1.59-15.09 s / 0.16-15.01 s at 0.2 ms; if runtime stays near 15.9 s, the cap is not the binding cost (e.g. discrete-task alignment/sync or other overh |
| PARAM_03_SOLVER_RELTOL_ZC | Solver radau, RelTol 1e-6, AbsTol -1 (auto semantics U), ZCStepSize 1e-10 s, MaxConsecutiveZCs 1000 | UNKNOWN a priori; only A3c (RelTol) and a deferred ZC experiment can measure it, and neither can be inferred from existing data. |
| PARAM_04_SNUBBERS | Two SR snubber branches: Rsn1=1.8 ohm, Csn1=330 pF; Rsn2=0.5 ohm, Csn2=1.64 nF | Snubber corner frequencies (267.9 MHz, 194.1 MHz) are ~1.7e3-2.3e3 times the nominal switching frequency (114.7-155 kHz); their time constants 0.594/0.82 ns are 7.9e3-1.47e4 times shorter than the nominal 6.45-8.72 us sw |
| PARAM_05_CIRCUIT_EVENT_SCALE | Switched circuit scale and event budget | Event overhead scales with switching activity, which is zero in 0..0.2 ms. Any scaling law measured in pre-drive windows is therefore an optimistic lower-bound model for windows that include drive/switching (t > 3.222857 |

## 5. 输出采样与混叠（脚本上限 5000 点）

- 完整窗口 1001 点：dt=475 µs，约每 54–74 个开关周期 1 点；即使用满 5000 点 dt=95 µs，仍约每 11–15 个周期 1 点 → **完整窗口 RPC 输出无法解析开关纹波、SR 时序或 THD**。
- 仅 0.1 ms/1001 点（dt=100 ns）或 0.5 ms/5000 点（dt=100 ns）可达 ~64–87 点/周期；稳态验证需要密集子窗口或 PLECS 日志/Scope 导出。预驱动窗口无开关（I），1001 点足以做耗时缩放。

## 6. 建议策略优先级与预算

### 1. S1_BOUNDED_TIMESPAN（任务项 a；LIVE_RPC_AFTER_EXPLICIT_APPROVAL）

- **Truly bounded SolverOpts.TimeSpan scaling series (0.1 / 0.5 / 1 / 2 ms) with unchanged source model**；状态：PLANNED_NOT_EXECUTED；需用户批准：true
- 实验：E1_span_0p1ms, E2_span_0p5ms, E3_span_1ms, E4_span_2ms

### 2. S4_GUI_MANUAL_TIMING（任务项 d；GUI_MANUAL_ZERO_RPC_ZERO_AGENT_CONTROL）

- **User-run PLECS GUI timing/progress observation on a manual temp copy (zero RPC, zero agent process control)**；状态：PLANNED_NOT_EXECUTED；需用户批准：true

### 3. S2_ABLATION_TEMP_COPY（任务项 b；LIVE_RPC_ON_TEMP_COPIES_AFTER_SEPARATE_APPROVAL）

- **Single-variable temp-copy ablations at fixed 0.2 ms window (research-only cost attribution)**；状态：PLANNED_NOT_EXECUTED；需用户批准：true
- 实验：A0_repeat_baseline, A1_stub_cbody, A2a_tick_50ns, A2b_tick_500ns, A3a_maxstep_2us, A3b_maxstep_20us, A3c_reltol_1e4
- 所有消融结果标签：`EXPLORATORY_ONLY_NOT_MODEL_VALIDATION`（仅研究性成本归因，不验证模型、不用于物理结论）。

### 4. S3_REDUCED_ORDER_BLOCK（任务项 c；OFFLINE_OR_NEW_FILES_MODEL_AUTHOR_REQUIRED_NO_SOURCE_MODEL_EDIT）

- **Reduced-order / averaged models, controller C harness and block-wise verification (separate labelled deliverables)**；状态：PROPOSED_NOT_STARTED；需用户批准：true
- 需新文件/外部输入（C 编译器、网表/特征值假设、模型作者评审）；与 LLC16K 原模型结果严格分层。

**预算表（仅计划；未执行）**

| 实验 | 窗口 | 预计 simulate / s | PLECS Timeout / s | Socket / s | extended | Wrapper cap / s | 超时余量 | 需批准 |
|---|---|---|---|---|---|---|---|---|
| E1_span_0p1ms | 0.1 ms | [7.9475, 15.4475] | 45 | 70 | false | 120 | 2.91 | yes |
| E2_span_0p5ms | 0.5 ms | [17.2375, 39.7375] | 75 | 100 | false | 150 | 1.89 | yes |
| E3_span_1ms | 1 ms | [19.475, 79.475] | 120 | 150 | true | 210 | 1.51 | yes |
| E4_span_2ms | 2 ms | [23.95, 158.95] | 240 | 270 | true | 360 | 1.51 | yes |
| A0_repeat_baseline | 0.2 ms | [15.895, 15.895] | 45 | 70 | false | 120 | 2.83 | yes |
| A1_stub_cbody | 0.2 ms | [0.159, 15.895] | 45 | 70 | false | 120 | 2.83 | yes |
| A2a_tick_50ns | 0.2 ms | [1.5895, 15.895] | 30 | 50 | false | 90 | 1.89 | yes |
| A2b_tick_500ns | 0.2 ms | [0.159, 15.895] | 30 | 50 | false | 90 | 1.89 | yes |
| A3a_maxstep_2us | 0.2 ms | [1.5895, 15.895] | 45 | 70 | false | 120 | 2.83 | yes |
| A3b_maxstep_20us | 0.2 ms | [0.159, 15.895] | 45 | 70 | false | 120 | 2.83 | yes |
| A3c_reltol_1e4 | 0.2 ms | [0.5, 15.895] | 45 | 70 | false | 120 | 2.83 | yes |

## 7. 前置门禁（进入完整窗口/稳态/收敛前）

| 门禁 | 当前状态 | 要求 |
|---|---|---|
| G0_AUTHORIZATION_PROVENANCE | SATISFIED_FOR_V018_OFFLINE_ONLY / LIVE_RUNS_NOT_APPROVED | Explicit per-run authorization, provenance and containment |
| G1_SIGNAL_MAPPING | UNVERIFIED | Confirmed mapping of returned signals to named physical quantities |
| G2_STARTUP_TRANSIENT_COMPLETION | UNVERIFIED | Startup transient actually completed and periodic steady state reached |
| G3_TIMESTEP_AND_SAMPLING_CONVERGENCE | UNVERIFIED | Step-size/tolerance convergence with adequate output sampling |
| G4_NUMERICAL_HEALTH | UNVERIFIED | Numerically clean solve (no warnings/NaN/ZC-limit/step-too-small) |
| G5_ENERGY_POWER_BALANCE | UNVERIFIED | Energy/power balance closes on mapped signals over integer steady cycles |
| G6_REPEATABILITY | UNVERIFIED | Repeatability of runs and metrics |
| G7_PHYSICAL_AND_MODEL_AUTHOR_REVIEW | UNVERIFIED | Physical plausibility, tier-separated comparison and model-author sign-off |
| G8_FULL_WINDOW_ENTRY | BLOCKED_UNVERIFIED | Additional gate before attempting the full 0.475 s header window again |

**判定**：NOT_READY: full 0.475 s window, steady state and convergence remain UNVERIFIED/BLOCKED; partial pre-drive windows 0.1-2 ms can never satisfy G1-G7.

## 8. 限制

1. Only one non-zero window (0.2 ms, 15.895 s simulate) has been observed; fixed overhead F and marginal slope cannot be separated from one point; linearity beyond 0.2 ms is unverified.
2. F scenarios 0/2/5/10/15 s are illustrative; F is bounded only by [0, 15.895) s. The 0.475 s estimate range 0.595-10.486 h depends entirely on F and on constant per-tick/step cost.
3. Switching-active regime (t > Pdel=3.222857 ms) has never been simulated; switching/event overhead may be higher per unit time than the pre-drive regime, so extrapolations there are optimistic lower-bound scenarios.
4. 53 returned columns are unmapped; observed quiescent signals cannot be interpreted physically; amplitude/units unknown.
5. PLECS 4.7.5 internal scheduler semantics (whether continuous solver steps align with discrete ticks; enum meanings of SyncFixedStepTasks=2, UseSingleCommonBaseRate=2, etc.) and continuous state dimension are unknown.
6. Timeout budgets use a 1.5x margin over the F=0 worst-case linear estimate; host load or nonlinear solver cost can still exhaust them; stop rules handle such faults without retry.
7. Ablation predictions assume one-variable edits take effect without cache/compile artifacts; actual diff/compile/cleanup behavior is unverified; ablations have no model-validation value.
8. Output-sampling alias analysis uses parameter-bound nominal frequencies; even the script maximum of 5000 output points over 0.475 s gives only ~1 sample per 11-15 switching cycles, so full-window ripple/convergence metrics need a dense sub-window or log export; actual switching frequency and sampling needs are unverified until a switching-active waveform is mapped.
9. All S3 reduced-order/block work requires new files, external inputs (C compiler, netlist/eigen assumptions, model-author sign-off) that are not present in v018; nothing in S3 is a substitute for LLC16K PLECS validation.
10. Hardware remains NOT_RELEASED; no loss, thermal, stress, insulation or design-release conclusion is possible from this artifact.

完整证据字段、策略细则、逐实验批准清单与离线 dummy 预检见 `artifacts/plecs_live/runtime_strategy_v018.json`；研究说明见 `docs/research/plecs_strategy_v018.md`。

