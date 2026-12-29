# LLC16K PLECS 下一步可行策略评估（V0.1.8，只读/离线）

日期：2026-12-29　文档版本：`plecs_strategy_v018`　schema：`plecs_runtime_strategy_v018`　生成时间：2026-12-29T05:34:45+00:00

> **范围与状态声明**：本文与配套 JSON/MD 为**只读/离线规划**产物。V0.1.8 未调用 RPC、未启动/关闭/修改 PLECS 或用户模型、未改注册表/首选项、未杀进程、未执行任何 live simulation、未修改旧 artifacts/主 DB；硬件与制造仍为 **NOT_RELEASED**，物理验证仍为 **UNVERIFIED**。文中严格区分：
>
> - **O（observation）**：本轮从既有 artifacts/structure JSON/脚本/源模型只读文件直接核对到的字段、数值、行号；
> - **I（inference）**：由 O 经算术或已记录语义推出的估算/解释，未经本轮仿真验证；
> - **U（unknown）**：材料中没有、不能安全推断的量。
>
> 所有未观测窗口的耗时均为条件算术情景（I），**不是**仿真结果、性能承诺或收敛/物理证据。

## 0. 结论摘要

1. **唯一非零有界窗口实测数据点仍是 v017 的 0.2 ms（UNVERIFIED 部分窗口）**：`SolverOpts.TimeSpan=0.0002 s`，返回 1001 点 × 53 列；`plecs.simulate` 15.895 s（load 0.450 s + close 0.492 s；脚本墙钟 17.043 s）。v015 75 s、v015 “5 ms” 45 s、v016 600 s 三次均未发送 `TimeSpan` 且以 `-34000` 超时失败（O）。
2. **步数/tick 下界（O 输入 → I 算术）**：完整 0.475 s = 2,375,000 个 MaxStep(2e-7 s) 步下界、95,000,000 个 CScript Ts(5 ns) tick，比值 40×；0.2 ms 窗口为 1,000 步 / 40,000 tick。600 s 完成完整窗口要求平均每 tick ≤6.316 µs（或 ≥158,333 tick/s）；v017 0.2 ms 实测 tick 吞吐仅 2,516.5 tick/s，若 tick 主导则每 tick 综合成本约 397.4 µs（含固定开销上界）。
3. **固定开销 F 与边际斜率无法从单一窗口分离**：在 t_sim(T)=F+(15.895−F)·(T/0.2 ms) 的线性模型下，取 F=0/2/5/10/15 s 情景：0.1 ms 预计 7.95–15.45 s；0.5 ms 17.24–39.74 s；1 ms 19.48–79.48 s；2 ms 23.95–158.95 s；完整 0.475 s **2,140.6–37,750.6 s（0.595–10.486 h）**。完整窗口若要在 600 s 内完成，需 F ≥ **15.649 s**（占整个 15.895 s simulate 的 ≥98.45%）——即除极端“几乎全是固定开销”情形外，线性外推均超过 600 s。**继续加大超时不可取。**
4. **0.1 ms 是最高性价比下一窗口**：t(0.1 ms) 与已观测 t(0.2 ms) 可直接解出 F̂=2·t(0.1 ms)−15.895 s 与边际斜率；0.5 ms 作为 2.5× 线性检验；1 ms/2 ms 为条件性 tier B（耗时大、信息增益低，且仍处于预驱动区）。所有 0.1/0.2/0.5/1/2 ms 窗口均满足 T < Pdel=3.222857 ms 且 < Bus_Td=8.522857 ms：**只能验证 TimeSpan 生效、可步进性、启动数值健康与耗时缩放；不能证明开关、SR 时序、稳压、稳态、收敛、能量平衡或任何设计结论。**
5. **瓶颈归因尚未完成**：v017 返回的 53 列中有 46 列恒 0、2 列恒 999、5 列只在首个输出步跳变一次，窗口内无周期开关纹波（O）。若电路在预驱动段确实近似静态，则 15.895 s 很可能主要来自 CScript/离散任务每 tick 固定成本或 Radau/调度开销（I）；需 S2 的单变量消融（A0 重复基线、A1 C 桩、A2a T_tick×10、A3a MaxStep×10）区分，均在临时副本上、需单独批准、结果为 `EXPLORATORY_ONLY_NOT_MODEL_VALIDATION`。
6. **信号映射与采样是硬门禁**：53 列无信号名，映射 `UNVERIFIED`；完整窗口 1001 点（dt=475 µs）甚至脚本上限 5000 点（dt=95 µs）都无法解析开关纹波（约每 54–74 / 11–15 个周期 1 点）。因此即使全窗口跑通，也不能直接用于稳态/收敛/能量平衡结论：必须先完成 G1 信号映射、G2 启动瞬态结束、G3 步长与采样收敛、G4 数值健康、G5 能量/功率平衡、G6 可重复性、G7 物理/模型作者评审（以及完整窗口前的 G8）。
7. **建议执行顺序（均需单独批准）**：`S0` 离线估算+ dummy 预检（本 v018 已完成）→ `S1` 真 TimeSpan tier A：E1 0.1 ms → E2 0.5 ms → `S4` GUI 手动计时（零 RPC，可并行/兜底）→ `S1` tier B（E3 1 ms → 可选 E4 2 ms）→ `S2` 消融核心（仅当需归因瓶颈）→ `S3` 降阶/平均/分块验证（离线/新文件，需模型作者输入，与前述并行）。

## 1. 只读证据与核对（O）

本轮只读取以下既有仓库文件（哈希与大小在生成时逐一核对，写入 JSON `evidence_inputs`；无写入）：

- `artifacts/plecs_llc16k_structure.json`：157,822 B，SHA-256 `19dae52500ddd0ceee3417030e7114410bb4f9acf85fe836480efa7e290e3b16`
- `artifacts/plecs_live/llc_sim_run_local_v017.json`：84,837 B，SHA-256 `5781b253059459743684ec1f6535b5930b9f3310c3a96999ca3170a51a09abc2`
- `artifacts/plecs_live/llc_sim_local_summary_v017.json`：33,813 B，SHA-256 `d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167`
- `artifacts/plecs_live/llc16k_waveforms_local_v017.csv`：139,849 B，SHA-256 `6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246`
- `artifacts/plecs_live/llc_sim_run_long_v016.json`：36,766 B，SHA-256 `de2b661d6b07383eb3895e1ae2f9d42bc9bf9241811a59ccf40b8be18d0de800`
- `artifacts/plecs_live/llc_sim_run_v015.json`：35,928 B，SHA-256 `bada58e50fac90968303f1912597a28d8b03e620347bdb6f53a21e45499d3eb3`
- `artifacts/plecs_live/llc_sim_run_partial_v015.json`：81,922 B，SHA-256 `4cfba38b2836cc15bf1aff72dd121a9055b296e0dbcead25bc849061c78ea9a7`
- `scripts/run_plecs_llc_sim.py`：98,350 B，SHA-256 `ddd25b398a2b8efe01b4f71335279c53217aabf829434bcef1923e28fded4e6f`
- 外部源模型（只读哈希，不在仓库内；产物中省略主机路径）：`LLC16K.plecs`，100,882 B，SHA-256 `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`，`mtime_utc=2026-12-23T08:27:39+00:00`。

### 1.1 既有运行记录（O）

| 运行 | 状态 | 发送 TimeSpan | PLECS Timeout / s | simulate / s | 收到波形 | 请求/实际窗口 |
|---|---|---|---|---|---|---|
| v015_full_75s | FAILED | false | 75 | 76.067 | false | OutputTimes 1001 pts 0.0..0.475 s (model header TimeSpan) |
| v015_partial_45s | FAILED | false | 45 | 45.74 | false | recorded time_span_s=0.005, OutputTimes 2501 pts 0.0..0.005 s; SolverOpts has NO TimeSpan so th |
| v016_long_600s | FAILED | false | 600 | 601.128 | false | model header TimeSpan=0.475 s, OutputTimes 1001 pts 0.0..0.475 s |
| v017_local_0p2ms | UNVERIFIED_LIVE_PARTIAL_WAVEFORM | true | 150 | 15.895 | true | explicit SolverOpts.TimeSpan=0.0002 s, OutputTimes 1001 pts 0.0..0.0002 s |

- O：`llc_sim_run_v015.json` 与 `llc_sim_run_long_v016.json` 的 `execution.rpc_calls[1].params_summary[1].SolverOpts` 仅有 `Timeout/OutputTimes/OutputTimesOption`，无 `TimeSpan`；`llc_sim_run_partial_v015.json` 虽记录 `simulation_window.time_span_s=0.005`，其 `SolverOpts` 同样没有 `TimeSpan`，实际按模型头 0.475 s 求解（诊断文档 §2.2 同结论）。
- O：`llc_sim_run_local_v017.json` 的 `simulation_window` 标记 `source=cli_override`、`time_span_s=0.0002`、`solver_opts_timespan_field_sent=true`、`solver_opts_timespan_s=0.0002`；`params_summary` 含 `SolverOpts.TimeSpan=0.0002`、`Timeout=150.0`、`OutputTimes=<1001 linspace 0..0.0002>`；status 由摘要为 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM` / `PARTIAL_WINDOW_SIMULATION_UNVERIFIED`，`validation_flags` 5 项全 false，`hardware_release=NOT_RELEASED`。
- O：v017 清理清单：临时目录 2 个文件 420,221 B（副本 100,912 B `75dd7dc6…`；原始 RPC 结果 319,309 B `090180d9…`），`deleted=true`；本地文档另记录工作目录 160,072 B 已删，合计 580,293 B。

### 1.2 源模型/结构关键事实（O；数值来自结构 JSON 与 V0.1.7 诊断/源文件行）

- 头部：`CircuitModel=ContStateSpace`，`StartTime=0.0`，`TimeSpan=0.475` s，`Timeout` 空，`Solver=radau`，`MaxStep=2e-07` s，`ZCStepSize=1e-10` s，`RelTol=1e-06`，`AbsTol=-1`（自动语义 U），`MaxConsecutiveZCs=1000`；`InitStep/FixedStep/Refine/SyncFixedStepTasks/UseSingleCommonBaseRate/TaskingMode/DiscretizationMethod/...` 原始值照录（`InitStep=1`、`FixedStep=1e-3`、`SyncFixedStepTasks=2`、`UseSingleCommonBaseRate=2`、`DiscretizationMethod=2`，枚举语义 U）。
- `Startup_SR` CScript：`NumInputs=8`，`NumOutputs=[1, 1, 1, 1, 1, 1, 1, 34, 1, 1, 1, 1, 1, 1, 1]`（宽度和 48），`NumContStates=0`，`NumDiscStates=125`，`NumZCSignals=0`，`DirectFeedthrough=0`（“Signals are latched on the next tick.”），`Ts=T_tick→5e-09 s`，参数 130 个。
- CScript 大文本（结构 JSON `large_text_fields`）：`UpdateFcn` 6,745 字符 SHA `5d7936638981c740…`；`OutputFcn` 882 字符 `65f4159a9daae5de…`；`StartFcn` 508 字符 `29bba77b063b42dc…`；`Declarations` 810 字符。
- 静态文本 token 代理（I 文本计数，非执行操作数）：`UpdateFcn` 含 `exp(`×1、`fmin`×8、`fmax`×16、`fabs`×4、`floor`×2、`for(`×1、`if(`×56、`/`×72、`*`×78；`OutputFcn` 含 2 个 `for` 循环与 26 处 `OutputSignal(` 文本调用（展开为 48 个标量输出）。每 tick 执行一次 UpdateFcn/OutputFcn（I，按固定离散任务假设）。
- 时间轴参数：`T_tick=5e-9 s`；`Pdel=0.003222857142857143 s`；`t_dead=1.5e-07 s` → 最早可能驱动 ≈ 0.003223007 s（且需 `!LOCK && !BURST && t>0.05 µs`，I）；`Bus_Td=0.008522857142857143 s`；`Bus_Tr=0.09984 s` → 斜坡到终值 0.108362857 s；`Watch_step=0.471 s`，`Watch_steady=0.474 s`；`t_add/t_remove=1.0/2.0 s`（0.475 s 内不激活）；`labHot=0`（冷启动），`Ctl=0`（模拟控制估算分支）。
- 线性参数：`V_DC=48 V`，`V_set=12.109182537414966 V`，`Vinitial=0 V`，`f_min=114678.89908256881 Hz`，`f_max=155000 Hz`，`fSeed=125000 Hz`；除 `T_tick` 外的关键时序常数：`SR_off=3.5e-08 s`、`SR_on=1.7e-07 s`、`t_dead=1.5e-07 s`、`SR_min=4.75e-07 s`、`SR_blank=6.5e-07 s`。
- 电路规模：组件 95、连接 70；类型计数 `{"Ammeter": 1, "CScript": 1, "Capacitor": 11, "Diode": 2, "From": 16, "Goto": 14, "Inductor": 4, "Mosfet": 8, "MosfetWithDiode": 2, "Output": 3, "PlecsProbe": 9, "Resistor": 16, "Scope": 4, "Transformer": 1, "VoltageSource": 2, "Voltmeter": 1}`；CScript 125 个离散状态；**连续状态维数 U**（结构 JSON 无此字段；`engine.json.count=2018726` 含义未验证，不使用）。
- 吸收支路：`Rsn1=1.8 Ω`、`Csn1=3.3e-10 F` → `τ1=5.94e-10 s`（f_c≈267.9 MHz）；`Rsn2=0.5 Ω`、`Csn2=1.64e-09 F` → `τ2=8.2e-10 s`（f_c≈194.1 MHz）；`MaxStep/τ = 336.7 / 243.9`，`Ts/τ = 8.42 / 6.10`；`Lr=3.443879520879055e-06 H`、`C_r=3.3e-07 F` → f_r≈149.3 kHz。

## 2. 量化估算（O → I）

### 2.1 步数、tick 与窗口阶段

公式：`N_step_floor = T / MaxStep`（MaxStep=2e-7 s）；`N_tick = T / Ts`（Ts=5e-9 s）；`N_cycle = T·f`（固定频率参照）。`MaxStep/Ts = 40`：每个 MaxStep 上限步长对应 40 个 CScript tick（I）。

| ID | 窗口 / s | tick 数 | MaxStep 步下界 | 周期@114.679 kHz | 周期@125 kHz | 周期@155 kHz | 阶段 | 驱动使能时长 |
|---|---|---|---|---|---|---|---|---|
| W_0p1ms | 0.0001 | 20,000 | 500 | 11.5 | 12.5 | 15.5 | PRE_DRIVE_BUS_ZERO | 0 ms |
| W_0p2ms | 0.0002 | 40,000 | 1,000 | 22.9 | 25 | 31 | PRE_DRIVE_BUS_ZERO | 0 ms |
| W_0p5ms | 0.0005 | 100,000 | 2,500 | 57.3 | 62.5 | 77.5 | PRE_DRIVE_BUS_ZERO | 0 ms |
| W_1ms | 0.001 | 200,000 | 5,000 | 114.7 | 125 | 155 | PRE_DRIVE_BUS_ZERO | 0 ms |
| W_2ms | 0.002 | 400,000 | 10,000 | 229.4 | 250 | 310 | PRE_DRIVE_BUS_ZERO | 0 ms |
| REF_5ms | 0.005 | 1,000,000 | 25,000 | 573.4 | 625 | 775 | DRIVE_STARTED_BUS_ZERO | 1.777 ms |
| REF_bus_ramp_end | 0.108363 | 21,672,571 | 541,814 | 12426.9 | 13545.4 | 16796.2 | POST_RAMP_PRE_WATCH | 105.14 ms |
| REF_watch_step | 0.471 | 94,200,000 | 2,355,000 | 54013.8 | 58875 | 73005 | WATCH_STEP_ACTIVE | 467.777 ms |
| REF_watch_steady | 0.474 | 94,800,000 | 2,370,000 | 54357.8 | 59250 | 73470 | WATCH_STEADY_ACTIVE | 470.777 ms |
| REF_full_0p475s | 0.475 | 95,000,000 | 2,375,000 | 54472.5 | 59375 | 73625 | FULL_MODEL_HEADER_WINDOW | 471.777 ms |

- 全部计划窗口 0.1/0.2/0.5/1/2 ms 均为 `PRE_DRIVE_BUS_ZERO`：`drive_enabled_any=false`、`bus_ramp_started=false`；即使 2 ms 窗口也仍距 Pdel=0.003222857142857143 s 约 1.223 ms。5 ms 参考窗也仅含 ≤1.777 ms 驱动起点、母线仍未起坡；直到 Bus_Td+Bus_Tr=0.108362857 s 母线才到终值；模型自身观察窗在 0.471/0.474 s（最后 4 ms 约 459–620 个标称周期，最后 1 ms 约 115–155 个）。
- 完整窗口有效驱动时长 = 0.475−Pdel ≈ 0.471777 s → 标称 54,103–73,125 个周期（f_min–f_max），全窗口 54,472–73,625 个周期；若每周期 4–8 次门极/SR/二极管换流边沿，则约 2.18×10^5–5.89×10^5 个开关边沿事件（I 量级估计；实际频率/事件数 U）。

### 2.2 实测基线与固定开销 F 情景

- v017 观测：0.2 ms = 40,000 tick / 1,000 MaxStep 步下界 / 15.895 s → tick 吞吐 2,516.51 tick/s、62.91 步/s；含固定开销的每 tick 成本上界 397.38 µs、每步上界 15.895 ms。
- 模型：`t_sim(T;F)=F+(15.895−F)·(T/0.0002)`，F∈[0, 15.895) s 为未知的 `plecs.simulate` 内部固定开销（编译/初始化等）；F=0/2/5/10/15 s 仅为条件情景，不是测量。

| F / s | 斜率 s/s | 每 tick µs（若 tick 主导） | 每步 ms（若步主导） | 0.1 ms 预计 / s | 0.5 ms | 1 ms | 2 ms | 0.475 s | 0.475 s / h |
|---|---|---|---|---|---|---|---|---|---|
| 0 | 79475 | 397.4 | 15.895 | 7.9475 | 39.7375 | 79.475 | 158.95 | 37750.625 | 10.486 |
| 2 | 69475 | 347.4 | 13.895 | 8.9475 | 36.7375 | 71.475 | 140.95 | 33002.625 | 9.167 |
| 5 | 54475 | 272.4 | 10.895 | 10.4475 | 32.2375 | 59.475 | 113.95 | 25880.625 | 7.189 |
| 10 | 29475 | 147.4 | 5.895 | 12.9475 | 24.7375 | 39.475 | 68.95 | 14010.625 | 3.892 |
| 15 | 4475 | 22.4 | 0.895 | 15.4475 | 17.2375 | 19.475 | 23.95 | 2140.625 | 0.595 |

- 完整窗口线性外推区间：**2140.625–37750.625 s**（0.595–10.486 h；含 wall 固定开销 1.148 s 为 2141.77–37751.77 s）。
- 600 s 阈值：`F ≥ 15.649 s`（98.45% 的 v017 simulate 时间）。只有固定开销占绝对主导、边际成本极低时才可能 600 s 内完成；否则线性外推超过 600 s（与 v016 600 s 失败一致）。
- 0.2 ms 返回信号近似静态（见 §4）提示 F 可能不小，但也可能 15.895 s 是每 tick 处理/调度成本；仅靠 0.1 ms 或消融可区分。
- v017 与 v016（600 s 失败）是不同模型设置/窗口下的记录：v016 说明完整窗口 95M tick 在 600 s 内未完成（平均吞吐 <158,333 tick/s 或连续求解器单独占满 600 s）；不能把 0.2 ms 吞吐直接当作完整窗口吞吐。

### 2.3 参数敏感性（对步数/时间的量化影响）

**PARAM_01_CSCRIPT_TS — Startup_SR CScript Ts = T_tick = 5e-9 s (fixed-step discrete task)**

- Unknown share of the 15.895 s until A1/A2 are measured. If tick-bound, 10x/100x fewer ticks predicts 1.59-15.09 s / 0.16-15.01 s across F=0..15 s; if runtime is unchanged, tick count is not the binding cost.
- 确定性计数：`{"ticks_per_ms": 200000, "ticks_0p2ms": 40000, "ticks_full_0p475s": 95000000, "maxstep_floor_steps_0p2ms": 1000, "ratio_MaxStep_over_Ts": 40.0, "note": "A MaxStep-limited continuous step spans 40 CScript ticks; total work scales linearly with T for both quantities."}`
- 消融 `A2a_TICK_50NS`：`{"id": "A2a_TICK_50NS", "new_T_tick_s": 5e-08, "tick_factor": 10, "ticks_at_0p2ms": 4000, "predicted_simulate_0p2ms_s_if_tick_bound": [1.5895, 15.0895], "unchanged_simulate_0p2ms_if_not_tick_bound_s": 15.895}`；语义注意：SR_off (35 ns) is shorter than the 50 ns tick and cannot be represented; research-only cost calibration, never a model result
- 消融 `A2b_TICK_500NS`：`{"id": "A2b_TICK_500NS", "new_T_tick_s": 5e-07, "tick_factor": 100, "ticks_at_0p2ms": 400, "predicted_simulate_0p2ms_s_if_tick_bound": [0.159, 15.009], "unchanged_simulate_0p2ms_if_not_tick_bound_s": 15.895}`；语义注意：all sub-microsecond timings collapse to 1-2 ticks; research-only cost calibration, never a model result

**PARAM_02_MAXSTEP — Solver MaxStep = 2.0e-7 s**

- If accepted steps track the MaxStep cap, 10x/100x relaxation predicts 1.59-15.09 s / 0.16-15.01 s at 0.2 ms; if runtime stays near 15.9 s, the cap is not the binding cost (e.g. discrete-task alignment/sync or other overhead dominates).
- 确定性计数：`{"step_floor_per_ms": 5000, "step_floor_0p2ms": 1000, "step_floor_full_0p475s": 2375000, "nominal_switching_period_s": [6.452e-06, 8.72e-06], "maxstep_over_switching_period": [0.02294, 0.031]}`
- 消融 `A3a_MAXSTEP_2US`：`{"id": "A3a_MAXSTEP_2US", "new_MaxStep_s": 2e-06, "maxstep_factor": 10, "maxstep_step_floor_at_0p2ms": 100, "predicted_simulate_0p2ms_s_if_step_bound": [1.5895, 15.0895], "unchanged_simulate_0p2ms_if_not_step_bound_s": 15.895}`；语义注意：MaxStep ~1/3-1/4 of nominal switching period (6.45-8.72 us); still pre-drive window; research-only cost calibration, never a model result
- 消融 `A3b_MAXSTEP_20US`：`{"id": "A3b_MAXSTEP_20US", "new_MaxStep_s": 2e-05, "maxstep_factor": 100, "maxstep_step_floor_at_0p2ms": 10, "predicted_simulate_0p2ms_s_if_step_bound": [0.159, 15.009], "unchanged_simulate_0p2ms_if_not_step_bound_s": 15.895}`；语义注意：MaxStep exceeds nominal switching period; still pre-drive window; only interpretable as cost bound; research-only cost calibration, never a model result

**PARAM_03_SOLVER_RELTOL_ZC — Solver radau, RelTol 1e-6, AbsTol -1 (auto semantics U), ZCStepSize 1e-10 s, MaxConsecutiveZCs 1000**

- UNKNOWN a priori; only A3c (RelTol) and a deferred ZC experiment can measure it, and neither can be inferred from existing data.

**PARAM_04_SNUBBERS — Two SR snubber branches: Rsn1=1.8 ohm, Csn1=330 pF; Rsn2=0.5 ohm, Csn2=1.64 nF**

- Snubber corner frequencies (267.9 MHz, 194.1 MHz) are ~1.7e3-2.3e3 times the nominal switching frequency (114.7-155 kHz); their time constants 0.594/0.82 ns are 7.9e3-1.47e4 times shorter than the nominal 6.45-8.72 us switching period, and MaxStep is 244-337x the time constants. They can drive implicit-solver stiffness and small steps when excited by switching edges. In the 0..0.2 ms pre-drive window they are probably not excited (I), so their runtime contribution there is likely small; do NOT infer that removing them is harmless or accurate.
- 消融 `A5_SNUBBER_SCALE_OR_REMOVE`：`{"id": "A5_SNUBBER_SCALE_OR_REMOVE", "status": "DEFERRED", "examples": "scale Rsn/Csn or remove branches in a temp copy", "reason": "changes circuit physics (ringing/voltage stress), unexcited in 0.2 ms pre-drive window; needs switching-active window (> 3.222857 ms) or offline eigenvalue analysis (S3) plus model-author approval"}`；语义注意：changes circuit physics (ringing/voltage stress), unexcited in 0.2 ms pre-drive window; needs switching-active window (> 3.222857 ms) or offline eigenvalue analysis (S3) plus model-author approval

**PARAM_05_CIRCUIT_EVENT_SCALE — Switched circuit scale and event budget**

- Event overhead scales with switching activity, which is zero in 0..0.2 ms. Any scaling law measured in pre-drive windows is therefore an optimistic lower-bound model for windows that include drive/switching (t > 3.222857 ms) and must not be extrapolated to steady state.

## 3. 输出采样、混叠与稳态数据可得性（O 脚本限制 → I 计算）

- 脚本限制（O，`scripts/run_plecs_llc_sim.py`）：`--output-samples` 2..5000（默认 1001）；紧凑 CSV 上限 2000 行（超出均匀抽样）；`OutputFormat=Plain` 无信号名；原始响应上限 64 MB；紧凑 CSV 只写 `.9g` 格式并仅当 <150,000 B 才保留。

| 输出点数 | 窗口 | dt_out | 点/周期 @114.679 kHz | 点/周期 @155 kHz |
|---|---|---|---|---|
| 1001 | 0.1ms | 1e-07 s | 87.2 | 64.52 |
| 1001 | 0.2ms | 2e-07 s | 43.6 | 32.26 |
| 1001 | 0.5ms | 5e-07 s | 17.44 | 12.9 |
| 1001 | 1ms | 1e-06 s | 8.72 | 6.45 |
| 1001 | 2ms | 2e-06 s | 4.36 | 3.23 |
| 1001 | 5ms | 5e-06 s | 1.74 | 1.29 |
| 1001 | 0.475s | 0.000475 s | 0.02 | 0.01 |
| 5000 | 0.1ms | 2e-08 s | 435.91 | 322.52 |
| 5000 | 0.2ms | 4.001e-08 s | 217.96 | 161.26 |
| 5000 | 0.5ms | 1e-07 s | 87.18 | 64.5 |
| 5000 | 1ms | 2e-07 s | 43.59 | 32.25 |
| 5000 | 2ms | 4.001e-07 s | 21.8 | 16.13 |
| 5000 | 5ms | 1e-06 s | 8.72 | 6.45 |
| 5000 | 0.475s | 9.502e-05 s | 0.09 | 0.07 |

- 关键结论：完整 0.475 s 用 1001 点 dt=475 µs（约每 54–74 个周期 1 点）；用满 5000 点 dt=95 µs（约每 11–15 个周期 1 点）。**完整窗口 RPC 输出无法分辨开关纹波、SR 时序、THD 或逐周期损耗**；要满足 G3/G5 需要密集的稳态子窗口（例如 ≤~250 ns 间隔，约每周期 ≥32 点）或 PLECS 日志/Scope 文件导出，且当前脚本不支持按偏移起点采样（`OutputTimes` 从 StartTime=0 到 TimeSpan），因此必须靠长跑到稳态后在末端密集输出，或新批准另一套采集方案。
- 预驱动窗口无开关（I），1001 点足以测耗时缩放；固定 1001 点使各窗口 RPC 载荷一致，但输出间隔随窗口变化（0.1 ms→100 ns，2 ms→2 µs）；若怀疑输出插值成本，可在获批后用 5000 点做一次对照。

## 4. v017 返回信号观察与信号映射（G1）

- O：53 列全部按位置命名 `signal_1..signal_53`；46 列恒 0；恒非零 2 列 [('signal_34', 999.0), ('signal_38', 999.0)]；5 列仅在索引 0→1（t=0→2e-7 s）发生一次跳变后恒定：
  - `signal_17`：1.55 → 2.0736386837142513（peak_index=1, peak_time=2.0000000000000002e-07 s）
  - `signal_19`：0.0 → 12.109182537414966（peak_index=1, peak_time=2.0000000000000002e-07 s）
  - `signal_40`：0.0 → 323.0（peak_index=1, peak_time=2.0000000000000002e-07 s）
  - `signal_43`：999.0 → 0.0（peak_index=0, peak_time=0.0 s）
  - `signal_45`：0.0 → 1.0（peak_index=1, peak_time=2.0000000000000002e-07 s）
- O：时间轴 0..0.0002 s，步长 min `1.9999999999997776e-07` s / max `2.0000000000000486e-07` s（即 OutputTimes 网格，不是内部求解步）；1001/1001 有限、单调非降=true；窗口内无周期开关纹波。
- I（仅线索，**不是映射**，不得据此赋物理量）：12 个 Measurements 探针 + Startup_SR 34 宽输出端口 + 7 个 ThermalInputs 探针 = 53，与返回列数相等，但静态 JSON 无法确认 PLECS 终端顺序/连接对应；数值巧合：`signal_19` 终值 `12.109182537414966` 与解析 `V_set` 完全相等；`signal_17` 初值 `1.55` 与 `f_max/1e5` 相等，其终值 ×1e5≈207,363.87 Hz（Ctl=0 分支 F 先限幅到 P(87)=BMhi=350 kHz 再进入下一 tick，可能合理但未证实）；`999.0` 与 `StartFcn` 哨兵 `S(73)=S(77)=S(82)=999` 及 `I_cut=999` 相同；`323` 与 `Rmx=323` 数值巧合。以上仅用于指导 G1 向模型作者核对，**不构成映射**。
- G1 需要的证据：带名称的输出（例如模型作者导出列→信号映射，或获批临时副本加命名探针/输出日志），并用独立不变量验证（母线斜坡列在 t<8.522857 ms 应为 0；门极列在 t<Pdel 应为 0；稳态 REF 应等于 V_set 等）。在 G1 之前不得做任何物理量解释、能量积分或损耗计算。

## 5. 策略 S1–S4（按优先级；全部未执行，live 需用户批准）

### 1. S1_BOUNDED_TIMESPAN（任务项 a，LIVE_RPC_AFTER_EXPLICIT_APPROVAL）

**Truly bounded SolverOpts.TimeSpan scaling series (0.1 / 0.5 / 1 / 2 ms) with unchanged source model**　状态：`PLANNED_NOT_EXECUTED`；需批准：true

- 为什么先做：Only one live window (0.2 ms, 15.895 s) exists; fixed per-call overhead F and marginal slope are confounded. The 0.1 ms window is the cheapest second point that separates them (F_hat = 2*t0.1 - 15.895). 0.5 ms then checks linearity at 2.5x; 1 ms and 2 ms are conditional tier B.
- 目的：Measure empirical wall-time vs truly bounded TimeSpan in the pre-drive regime; validate TimeSpan field is honored for each window; characterize startup numerical health and fixed overhead.
- 逐窗口顺序与预算：
  - **E1_span_0p1ms**（tier A，必做）：窗口 0.0001 s，1001 点（dt=1e-07 s）；预计 simulate [7.9475, 15.4475] s；`--plecs-timeout 45`、`--sim-rpc-timeout 70`、extended=false、wrapper cap 120 s；超时余量 2.913×；准入：First live run to approve after v017. Required before E2/E3/E4.
    - 命令模板（未执行）：`python scripts/run_plecs_llc_sim.py --allow-rpc --execute --time-span 0.0001 --output-samples 1001 --plecs-timeout 45 --sim-rpc-timeout 70 --output artifacts/plecs_live/llc_sim_run_partial_v018_span_0p1ms.json --long-summary-output artifacts/plecs_live/llc_sim_summary_partial_v018_span_0p1ms.json --long-waveform-output artifacts/plecs_live/llc16k_waveforms_v018_span_0p1ms.csv --long-waveform-max-bytes 150000 --quiet`
  - **E2_span_0p5ms**（tier A，必做）：窗口 0.0005 s，1001 点（dt=5e-07 s）；预计 simulate [17.2375, 39.7375] s；`--plecs-timeout 75`、`--sim-rpc-timeout 100`、extended=false、wrapper cap 150 s；超时余量 1.887×；准入：Requires E1 returned without fault and residual <= 20%; otherwise stop and diagnose.
    - 命令模板（未执行）：`python scripts/run_plecs_llc_sim.py --allow-rpc --execute --time-span 0.0005 --output-samples 1001 --plecs-timeout 75 --sim-rpc-timeout 100 --output artifacts/plecs_live/llc_sim_run_partial_v018_span_0p5ms.json --long-summary-output artifacts/plecs_live/llc_sim_summary_partial_v018_span_0p5ms.json --long-waveform-output artifacts/plecs_live/llc16k_waveforms_v018_span_0p5ms.csv --long-waveform-max-bytes 150000 --quiet`
  - **E3_span_1ms**（tier B，必做）：窗口 0.001 s，1001 点（dt=1e-06 s）；预计 simulate [19.475, 79.475] s；`--plecs-timeout 120`、`--sim-rpc-timeout 150`、extended=true、wrapper cap 210 s；超时余量 1.51×；准入：Requires E1 and E2 returned; E2 linearity residual <= 20%; separate user approval for extended flag.
    - 命令模板（未执行）：`python scripts/run_plecs_llc_sim.py --allow-rpc --execute --time-span 0.001 --output-samples 1001 --plecs-timeout 120 --sim-rpc-timeout 150 --allow-extended-sim-timeout --output artifacts/plecs_live/llc_sim_run_partial_v018_span_1ms.json --long-summary-output artifacts/plecs_live/llc_sim_summary_partial_v018_span_1ms.json --long-waveform-output artifacts/plecs_live/llc16k_waveforms_v018_span_1ms.csv --long-waveform-max-bytes 150000 --quiet`
  - **E4_span_2ms**（tier B，可选）：窗口 0.002 s，1001 点（dt=2e-06 s）；预计 simulate [23.95, 158.95] s；`--plecs-timeout 240`、`--sim-rpc-timeout 270`、extended=true、wrapper cap 360 s；超时余量 1.51×；准入：Requires E1/E2/E3 returned with linear scaling; separate approval; skip by default unless budget is explicitly granted.
    - 命令模板（未执行）：`python scripts/run_plecs_llc_sim.py --allow-rpc --execute --time-span 0.002 --output-samples 1001 --plecs-timeout 240 --sim-rpc-timeout 270 --allow-extended-sim-timeout --output artifacts/plecs_live/llc_sim_run_partial_v018_span_2ms.json --long-summary-output artifacts/plecs_live/llc_sim_summary_partial_v018_span_2ms.json --long-waveform-output artifacts/plecs_live/llc16k_waveforms_v018_span_2ms.csv --long-waveform-max-bytes 150000 --quiet`
- 停止规则：Any timeout/fault -> stop the series; record fault and elapsed; no timeout escalation or retry without new approval.；Timespan missing from recorded SolverOpts or returned time last != requested -> stop; record negative result.；E2 residual vs F_hat/slope_hat prediction > 20% (planning heuristic) -> stop and reassess linearity before E3/E4.；Tier B (E3/E4) only after separate approval; E4 skipped by default.
- 能证明：PLECS 4.7.5 honors SolverOpts.TimeSpan for each tested window and returns a bounded Time axis 0..T.；Empirical t_sim(T) points in 0..2 ms (pre-drive) and, with E1+E2, a measured F_hat/slope_hat for that regime.；Whether the 0.475 s linear extrapolation remains hours-scale (budget planning) - conditional on constant per-tick/step cost.
- 不能证明：Any behaviour after t = Pdel = 3.222857 ms (gate drive, switching, SR timing), bus ramp (>= 8.522857 ms), soft-start, steady state (Watch 0.471/0.474 s), convergence, accuracy, energy balance, losses, thermal or hardware readiness.；Signal identity of the 53 returned columns (mapping UNVERIFIED).；That the switching regime has the same cost per tick/step as the pre-drive regime.

### 2. S4_GUI_MANUAL_TIMING（任务项 d，GUI_MANUAL_ZERO_RPC_ZERO_AGENT_CONTROL）

**User-run PLECS GUI timing/progress observation on a manual temp copy (zero RPC, zero agent process control)**　状态：`PLANNED_NOT_EXECUTED`；需批准：true

- 为什么在此：Zero RPC and low setup cost; can run in parallel with approving S1 or as fallback if RPC is unavailable. Gives an independent t_sim vs wall-time slope and visible solver warnings for the original model settings.
- 用户手工步骤：
  - User manually copies the source model into a fresh temp folder under D:/Temp/19863/opencode/ (e.g. plecs_gui_v018_<tag>/) and records source + copy SHA-256; never open/save the source path.
  - User opens the COPY in PLECS 4.7.5 GUI, leaves solver settings unchanged (TimeSpan 0.475, radau, MaxStep 2e-7, CScript Ts=5e-9), does not enable RPC for this run.
  - User starts simulation manually and records at wall nodes 0/15/30/60/90/120 s: visible simulation time, progress %, step/event counters if shown, CPU/memory, warnings; writes 'not visible' honestly if absent.
  - User stops manually at <=120 s or earlier on any abnormal warning/memory growth. Agent never operates GUI, starts/stops/kills PLECS or any process.
- 可选第二次运行：If S1 E2 (0.5 ms RPC) is not approved or a cross-check is wanted: user makes a second temp copy whose header TimeSpan 0.475 -> 0.0005 is the ONLY change (record unified diff + variant SHA-256), runs it manually in GUI, records wall time to completion.（标签 `GUI_OBSERVATION_NOT_RPC_NOT_SOLVER_VALIDATION`）
- 预算：{"max_user_gui_wall_s_per_run": 120, "max_runs": 2, "max_user_time_min": 10, "rpc_calls": 0, "agent_gui_or_process_actions": 0}
- 安全约束：Manual user action only; no RPC; no registry/preferences edits; no PLECS process start/kill by agent; no source model save.；No unattended or full-window run > 120 s; stop manually on warnings; temp copy cleanup with path/size/SHA-256 manifest or kept only under temp root with manifest.
- 能证明：Visible GUI progress slope, approximate completion time for a GUI run, presence/absence of visible warnings (e.g. step-size/zero-crossing messages).；Independent qualitative comparison against v017 RPC throughput.
- 不能证明：Solver convergence, steady state, energy balance, signal mapping, physical validity or hardware readiness; GUI timing includes plotting overhead and differs from RPC timing.；Screenshots/notes are diagnostic observations, not verification waveforms.

### 3. S2_ABLATION_TEMP_COPY（任务项 b，LIVE_RPC_ON_TEMP_COPIES_AFTER_SEPARATE_APPROVAL）

**Single-variable temp-copy ablations at fixed 0.2 ms window (research-only cost attribution)**　状态：`PLANNED_NOT_EXECUTED`；需批准：true

- 为什么在此：Only needed if S1 scaling leaves the bottleneck ambiguous or a cheap runtime path is required. Every variant changes model semantics; none may be cited as LLC16K model validation.
- 目的：Attribute the 0.2 ms runtime among CScript C-body work (A1), discrete tick count (A2a/A2b), MaxStep/step count (A3a/A3b), error control (A3c), after measuring run-to-run variance (A0).
- 单变量规则：
  - Each variant starts from a fresh temp copy under D:/Temp/19863/opencode/; source LLC16K.plecs is never modified.
  - One variable per variant; record source SHA-256, variant SHA-256, line-numbered unified diff, purpose and semantic-change statement BEFORE running.
  - Fixed window 0.2 ms (SolverOpts.TimeSpan=0.0002, 1001 OutputTimes), fixed budget per table; any fault stops the variant.
  - All results labelled EXPLORATORY_ONLY_NOT_MODEL_VALIDATION; no convergence, loss, thermal or hardware claim.
- 变体与预算：
  - **A0_repeat_baseline**（S2_core，核心）：semantic-identical repeat: only the unique Name header/file name rename done by the existing script; no model equation/parameter change；预计 simulate [15.895, 15.895] s；PLECS 45 s / socket 70 s / wrapper 120 s；准入：First ablation run if S2 is approved; provides repeatability reference (G6 partial).
  - **A1_stub_cbody**（S2_core，核心）：replace Startup_SR UpdateFcn/OutputFcn with minimal constant-output stubs; keep Ts=5e-9, NumDiscStates=125, port widths and all other bytes unchanged；预计 simulate [0.159, 15.895] s；PLECS 45 s / socket 70 s / wrapper 120 s；准入：Requires A0 returned; same window/SolverOpts as v017.
  - **A2a_tick_50ns**（S2_core，核心）：only T_tick 5e-9 -> 5e-8 in InitializationCommands (10x coarser discrete tick); all other bytes unchanged；预计 simulate [1.5895, 15.895] s；PLECS 30 s / socket 50 s / wrapper 90 s；准入：Requires A0 and A1 reviewed; research-only.
  - **A2b_tick_500ns**（S2_optional，可选）：only T_tick 5e-9 -> 5e-7 (100x coarser discrete tick)；预计 simulate [0.159, 15.895] s；PLECS 30 s / socket 50 s / wrapper 90 s；准入：Only if A2a time <= 0.35*A0 or user explicitly requests; separate approval.
  - **A3a_maxstep_2us**（S2_core，核心）：only header MaxStep 2.0e-7 -> 2.0e-6 (10x larger cap); T_tick stays 5e-9；预计 simulate [1.5895, 15.895] s；PLECS 45 s / socket 70 s / wrapper 120 s；准入：Requires A0 and A1 reviewed; research-only.
  - **A3b_maxstep_20us**（S2_optional，可选）：only header MaxStep 2.0e-7 -> 2.0e-5 (100x larger cap; exceeds nominal switching period)；预计 simulate [0.159, 15.895] s；PLECS 45 s / socket 70 s / wrapper 120 s；准入：Only if A3a time <= 0.35*A0 or user explicitly requests; separate approval.
  - **A3c_reltol_1e4**（S2_optional，可选）：only header RelTol 1e-6 -> 1e-4 (100x looser); MaxStep unchanged；预计 simulate [0.5, 15.895] s；PLECS 45 s / socket 70 s / wrapper 120 s；准入：Only if A3a indicates step-bound behaviour or user explicitly requests; separate approval.
- 判定启发式（规划用，非统计检验）：`{"normalization": "r = t_sim(variant) / t_sim(A0 repeat baseline)", "A0_note": "timing variance is unknown until A0 is measured; if |t(A0)-15.895|/15.895 is large, widen heuristic bands before interpreting.", "A1_stub": "r < 0.5 => C-body work major; r >= 0.8 => not C-body dominated; in between => partial share.", "A2a_tick_10x": "r <= 0.35 => tick-count-driven; r >= 0.8 => not tick-count-driven.", "A3a_maxstep_10x": "r <= 0.35 => MaxStep/step-count-driven; r >= 0.8 => not MaxStep-driven.", "thresholds_are_planning_heuristics_not_tests": true}`
- 暂缓变体：
  - `A4_ZCSTEP_1E8`（DEFERRED）：ZCStepSize 1e-10 -> 1e-8 — 0.2 ms pre-drive window shows no switching ripple; zero-crossing activity expected low; defer until a switching-active window or solver event counters exist.
  - `A5_SNUBBER_SCALE_OR_REMOVE`（DEFERRED）：scale/remove Rsn1/Csn1/Rsn2/Csn2 branches — changes circuit physics; snubbers are likely unexcited in the pre-drive window; needs switching-active window (>3.222857 ms) or offline eigenvalue analysis and model-author approval.
  - `A6_LABHOT_PREDEFINED_IC`（DEFERRED_REQUIRES_MODEL_AUTHOR）：explore labHot=1 predefined steady-state initial conditions (source comment line 140) — changes initial conditions and bypasses cold-start interlocks; not a substitute for cold-start full-window validation; validity of predefined ICs must be defined by the model author before any budget is considered.
- 能证明：Empirical sensitivity of wall time to C-body, tick count, MaxStep cap or RelTol in the 0.2 ms pre-drive window (cost attribution only).；Whether the cost bottleneck is tick/sync-related or continuous-step-related.
- 不能证明：Any ablated variant is LLC16K; any physical accuracy, convergence, steady-state, losses or hardware conclusion.；Cost behaviour in switching-active windows (A4/A5 deferred).

### 4. S3_REDUCED_ORDER_BLOCK（任务项 c，OFFLINE_OR_NEW_FILES_MODEL_AUTHOR_REQUIRED_NO_SOURCE_MODEL_EDIT）

**Reduced-order / averaged models, controller C harness and block-wise verification (separate labelled deliverables)**　状态：`PROPOSED_NOT_STARTED`；需批准：true

- 为什么在此：Provides engineering insight that does not depend on making the full 0.475 s PLECS run tractable; runs offline/in parallel but requires new files, external inputs and model-author review. Never merged with LLC16K PLECS results.
- **B1_CONTROLLER_C_HARNESS — Standalone C test harness for Startup_SR logic (offline software-logic test only)**
  - 已有输入：Declarations/StartFcn/OutputFcn/UpdateFcn hashes and char counts in structure JSON；130-parameter list order；source C text lines 1046-1317 (read-only)
  - 需要的外部输入：C compiler toolchain available on the workstation (not assumed installed)；model-author-confirmed mapping of the 8 CScript inputs (Declarations comment: Ir, Vo, Ia, Ib, VdsA, VdsB, Iload, Istep) and 130-parameter values/initial conditions；expected latch/trip/gate/SR timing vectors for synthetic tests
  - 检查项：125 discrete states/StartFcn reset behaviour；Pdel=3.222857 ms phase freeze, t_dead=150 ns, SR_on=170 ns, SR_off=35 ns, SR_blank=650 ns, SR_min=475 ns, t_trip=50 ns, t_cut=45 ns, OC_delay=120 ns；OutputFcn 48-scalar output packing；tick-quantization behaviour at Ts=5 ns
  - 标签：`SOFTWARE_LOGIC_TEST_NOT_PLECS_NOT_HARDWARE`；预算：Offline; no PLECS time; author effort outside v018 live budget.；能证明：C logic consistency under synthetic inputs and 5 ns tick semantics; cannot prove PLECS codegen/execution, circuit interaction, accuracy or hardware behaviour.
- **B2_OFFLINE_STIFFNESS_EIGEN — Offline linear/eigenvalue stiffness analysis of the pre-drive network**
  - 已有输入：structure JSON component parameters/connections (95 components, 70 connections)；snubber RC 0.594/0.82 ns, Lr/Cr 149.3 kHz, Qsec/LsA ~11.9 MHz
  - 需要的外部输入：model-author-confirmed switch/diode off-state assumptions for 0 <= t < Pdel (gate drive disabled, bus ramp 0 V)；netlist extraction or model-author netlist export (structure JSON alone not validated as complete circuit netlist)；transformer/three-winding equivalent definition
  - 检查项：eigenvalue spread / stiffness ratio；which elements set fast poles (snubbers, C_pole etc.)；whether the pre-drive circuit is quiescent, consistent with v017 flat signals
  - 标签：`L0_OFFLINE_LINEAR_ANALYSIS_NOT_PLECS`；预算：Offline; no PLECS time.；能证明：Stiffness structure and candidate fast modes of the assumed linear pre-drive network; cannot prove switching-regime step sizes or PLECS internal cost.
- **B3_FHA_AVERAGED_MODEL — FHA / state-space averaged or event-driven reduced model for gain/frequency/loss trends**
  - 已有输入：resolved model parameters: V_DC=48 V, V_set=12.109182537414966 V, R_o=1.425 ohm, R_extra=1.5999 ohm, L_m~11.9708 uH, Lr~3.44388 uH, Cr=0.33 uF, f_min..f_max=114.679..155 kHz, existing V0.1.7 analytical FHA budget script
  - 需要的外部输入：frozen operating point + loss/thermal assumptions with provenance (L0/L1/L4 kept separate)；model-author review of reduced-model validity range；if calibrated against original model: mapped waveforms from a future approved switching-active run
  - 标签：`REDUCED_ORDER_L0_NOT_LLC16K_SIMULATION`；预算：Offline; no PLECS time.；能证明：Ideal/averaged trends (gain vs frequency/load, tank stress estimates, loss budget under stated assumptions); cannot replace LLC16K PLECS verification or hardware measurement.
- **B4_BLOCK_POWER_STAGE — New block-wise power-stage model with prescribed gate pulses and fixed bus**
  - 已有输入：circuit parameters/snubbers/transformer ratios from structure JSON
  - 需要的外部输入：approved new model files (separate name/path; not editing source)；prescribed gate-pulse definitions from B1 or model author；bus precharge/initial condition definition；overlap comparison only where original mapped waveform exists
  - 标签：`BLOCK_MODEL_RESEARCH_ONLY_NOT_FULL_MODEL`；预算：New files + model-author review; any later live run requires its own approval and budget.；能证明：Power-stage tank/rectifier switching and energy relations under fixed gates/bus in its own scope; cannot validate controller/interlocks or cold-start full window.
- 能证明：Scoped offline/L0/block insights with explicit provenance; cannot substitute for LLC16K PLECS convergence or hardware validation.
- 不能证明：Original LLC16K full-window behaviour, steady state, losses or hardware readiness without separate approved runs and post-checks.

## 6. 每次 live 实验的用户批准清单与预算表

### 6.1 逐实验清单（每次 RPC/GUI 运行逐项确认）

- [ ] **A1** Experiment ID, window T, exact CLI/command and output paths approved; planned JSON/MD/CSV paths are new and do not overwrite v015-v017 artifacts.
- [ ] **A2** Explicitly authorize RPC (--allow-rpc --execute); acknowledge PLECS 4.7.5 RPC port 1080 must already be listening and is never started/stopped/killed by the agent.
- [ ] **A3** Accept unique renamed temporary copy workflow: source LLC16K.plecs read-only unchanged (SHA 8b416f4b...e78b7), temp copy under D:/Temp/19863/opencode, cleanup manifest with relative path, bytes and SHA-256.
- [ ] **A4** Accept budgets: exact --plecs-timeout, --sim-rpc-timeout, extended-timeout flag (only E3/E4/A-optional when listed), wrapper hard wall cap; single simulate call, zero retries, no blind timeout increase.
- [ ] **A5** Accept stop rules: any fault/timeout (-34000 etc.), missing TimeSpan field, time-axis mismatch/NaN/non-monotonic, source hash drift or cleanup failure stops the series with no escalation.
- [ ] **A6** Accept status labels: UNVERIFIED_LIVE_PARTIAL_WAVEFORM / PARTIAL_WINDOW_SIMULATION_UNVERIFIED; no steady-state, convergence, loss, thermal, stress, accuracy or hardware-release claim; hardware NOT_RELEASED.
- [ ] **A7** For S2 ablations only: approve temp-copy mutations with recorded source SHA-256, variant SHA-256, line-numbered unified diff, semantic-change statement; accept EXPLORATORY_ONLY_NOT_MODEL_VALIDATION and zero model-validation value.
- [ ] **A8** For S4 GUI only: user performs manual run and timing records; agent never operates GUI or processes; <=120 s per run, <=10 min user time, zero RPC, no source save.
- [ ] **A9** Post-run audit accepted: inspect rpc_calls params_summary SolverOpts.TimeSpan, elapsed/wall, time grid, counts, cleanup manifest; record actual budget consumed.

### 6.2 批量批准策略

- **S1_tier_A**：Approve E1 and E2 as one bounded batch (max 6 RPC calls, PLECS timeout caps 45+75 s, wrapper caps 120+150 s). Review E1 before running E2 in the same approved batch.
- **S1_tier_B**：Separate approval after tier A: E3 and (optional) E4; both need --allow-extended-sim-timeout; E4 skipped unless explicitly granted.
- **S2_core**：Separate approval after tier A review (or concurrently if user accepts research-only mutations): A0, A1, A2a, A3a (max 12 RPC calls, caps 165 s PLECS / 450 s wrapper).
- **S2_optional**：Separate approval per optional variant based on A0/A2a/A3a outcomes.
- **S4_GUI**：User manual, zero RPC; independent of RPC approvals.
- **S3_offline**：No PLECS time; requires approval for new files/tools and model-author review; no source model edits.

### 6.3 预算表（仅计划；全部未执行）

| 实验 | 窗口 | 预计 simulate / s | PLECS Timeout / s | Socket / s | extended | Wrapper cap / s | 余量 | RPC 上限 | 需批准 |
|---|---|---|---|---|---|---|---|---|---|
| E1_span_0p1ms | 0.1 ms | [7.9475, 15.4475] | 45 | 70 | false | 120 | 2.91 | 3 | yes |
| E2_span_0p5ms | 0.5 ms | [17.2375, 39.7375] | 75 | 100 | false | 150 | 1.89 | 3 | yes |
| E3_span_1ms | 1 ms | [19.475, 79.475] | 120 | 150 | true | 210 | 1.51 | 3 | yes |
| E4_span_2ms | 2 ms | [23.95, 158.95] | 240 | 270 | true | 360 | 1.51 | 3 | yes |
| A0_repeat_baseline | 0.2 ms | [15.895, 15.895] | 45 | 70 | false | 120 | 2.83 | 3 | yes |
| A1_stub_cbody | 0.2 ms | [0.159, 15.895] | 45 | 70 | false | 120 | 2.83 | 3 | yes |
| A2a_tick_50ns | 0.2 ms | [1.5895, 15.895] | 30 | 50 | false | 90 | 1.89 | 3 | yes |
| A2b_tick_500ns | 0.2 ms | [0.159, 15.895] | 30 | 50 | false | 90 | 1.89 | 3 | yes |
| A3a_maxstep_2us | 0.2 ms | [1.5895, 15.895] | 45 | 70 | false | 120 | 2.83 | 3 | yes |
| A3b_maxstep_20us | 0.2 ms | [0.159, 15.895] | 45 | 70 | false | 120 | 2.83 | 3 | yes |
| A3c_reltol_1e4 | 0.2 ms | [0.5, 15.895] | 45 | 70 | false | 120 | 2.83 | 3 | yes |

### 6.4 汇总预算

- `S1_tier_A_E1_E2`：{"runs": 2, "expected_simulate_sum_s_if_F0_worst": 55.185, "expected_simulate_sum_s_if_F15_best": 25.185, "sum_plecs_timeout_caps_s": 120.0, "sum_wrapper_wall_caps_s": 270.0, "max_rpc_calls": 6}
- `S1_tier_B_E3_E4_optional`：{"runs": 2, "expected_simulate_sum_s_if_F0_worst": 238.425, "expected_simulate_sum_s_if_F15_best": 43.425, "sum_plecs_timeout_caps_s": 360.0, "sum_wrapper_wall_caps_s": 570.0, "max_rpc_calls": 6}
- `S2_core_A0_A1_A2a_A3a`：{"runs": 4, "sum_plecs_timeout_caps_s": 165.0, "sum_wrapper_wall_caps_s": 450.0, "max_rpc_calls": 12}
- `S2_optional_A2b_A3b_A3c`：{"runs": 3, "sum_plecs_timeout_caps_s": 120.0, "sum_wrapper_wall_caps_s": 330.0, "max_rpc_calls": 9}
- `S4_GUI_manual`：{"runs_max": 2, "rpc_calls": 0, "max_gui_wall_s_per_run": 120, "max_user_time_min": 10}
- `recommended_sequence`：["S1 tier A (E1 -> E2)", "S4 GUI optional parallel/zero-RPC cross-check", "S1 tier B only if linear and separately approved", "S2 core only if bottleneck attribution needed", "S3 offline work packages in parallel (no PLECS time)"]

### 6.5 禁止项

- No RPC, model copy or live run is performed by the v018 offline artifact itself.
- No modification of source LLC16K.plecs or sibling files; no registry/preferences changes; no PLECS launch/termination/signaling; no interaction with user-open models.
- No git commit/push; no overwriting old artifacts (v015/v016/v017) or main DB; no absolute host username paths in new artifacts.
- No hardware, manufacturing, loss, thermal, stress, insulation or design-release claims; hardware stays NOT_RELEASED.

## 7. 进入“完整窗口/稳态/收敛”前的先决门禁（全部当前 UNVERIFIED/未满足）

### G0_AUTHORIZATION_PROVENANCE — Explicit per-run authorization, provenance and containment

- 状态：**SATISFIED_FOR_V018_OFFLINE_ONLY / LIVE_RUNS_NOT_APPROVED**；适用于：any live run、ablations、GUI observation
- 要求：
  - Per-experiment user approval recorded before RPC/GUI run; bounded budget and stop rules from budget table accepted.
  - Source model SHA-256 8b416f4b...e78b7 unchanged before/after; unique renamed temp copy; temp dir under approved temp root; cleanup manifest (path, bytes, SHA-256).
  - No registry/preferences edits, no PLECS start/stop/kill, no turns on user-open models, no repo commit/push; statuses/labels reported truthfully.
- 当前证据（O/I）：
  - v018 script/artifacts are offline-only; v017 source unchanged and 580,293 B temp cleanup recorded

### G1_SIGNAL_MAPPING — Confirmed mapping of returned signals to named physical quantities

- 状态：**UNVERIFIED**；适用于：any physical interpretation、energy/power balance、steady-state assessment、convergence of physical metrics
- 要求：
  - Model-author-confirmed mapping of every returned column (currently 53 positional signal_1..signal_53) to component/probe/physical quantity and unit; no guessing by index.
  - Mapping verified by independent invariants: e.g. bus-ramp column must be 0 V before Bus_Td=8.522857 ms; gate columns 0 before Pdel=3.222857 ms; steady-state reference equals V_set=12.109182537414966 V.
- 当前证据（O/I）：
  - v017 Plain payload has no signal names; 53 columns labelled positionally.
  - Observed columns: 46 constant 0; [{'signal': 'signal_34', 'value': 999.0}, {'signal': 'signal_38', 'value': 999.0}]; 5 step once at sample index 1 and stay constant (no periodic switching ripple).
  - Unconfirmed leads only: 12+34+7=53 structural arithmetic; signal_19 end 12.109182537414966 = V_set; signal_17 start 1.55 = f_max/1e5; 999.0 matches StartFcn sentinels. Not a mapping.
- 如何满足：Obtain named-signal output (e.g. PLECS output format carrying names or model-author mapping export) without guessing; or approved temp-copy named probes; store mapping artifact with checks and model-author sign-off.

### G2_STARTUP_TRANSIENT_COMPLETION — Startup transient actually completed and periodic steady state reached

- 状态：**UNVERIFIED**；适用于：steady state、full-window claims、energy balance over steady cycles
- 要求：
  - Run covers t=0 through at least bus ramp end Bus_Td+Bus_Tr=0.108362857 s and well beyond, into a declared steady-state observation window (model Watch_step=0.471 s, Watch_steady=0.474 s).
  - Predeclared cycle-resolved metrics (output voltage mean/ripple, tank current envelope, SR conduction, switching period) show no monotonic drift over consecutive switching cycles within predeclared tolerance; startup sequence matches controller/SR design and model-author review.
- 当前证据（O/I）：
  - Only 0..0.2 ms exists; no gate drive before Pdel=3.222857 ms; bus ramp output stays 0 V until Bus_Td=8.522857 ms and reaches final at 0.108362857 s.
  - All planned v018 windows (0.1/0.2/0.5/1/2 ms) end before Pdel -> cannot satisfy G2; 5 ms would still be pre-bus-ramp.
  - Watch 0.471..0.475 s contains ~459-620 nominal cycles; 0.474..0.475 s only ~115-155 cycles (f_min..f_max) - model-author must confirm adequacy.
- 如何满足：A future approved long/full-window run plus mapped signals and transient-settling analysis; model-author confirmation of Watch window adequacy.

### G3_TIMESTEP_AND_SAMPLING_CONVERGENCE — Step-size/tolerance convergence with adequate output sampling

- 状态：**UNVERIFIED**；适用于：convergence claims、accuracy claims、loss/energy metrics
- 要求：
  - Repeat the same declared steady window with tighter settings (at minimum MaxStep 2e-7 -> 1e-7 and RelTol 1e-6 -> 1e-7; CScript Ts 5e-9 -> 2.5e-9 if feasible) and compare predeclared key metrics within predeclared tolerances (means/RMS, peaks, SR timing, switching frequency, energies/losses).
  - Output sampling resolves switching ripple in the comparison window (e.g. >= ~32 samples per switching period, predeclared) or a PLECS log-file export is used; OutputTimes spacing is not solver step size.
- 当前证据（O/I）：
  - Single run only (MaxStep 2e-7, RelTol 1e-6, Ts 5 ns); no solver accepted-step counts, no step log, no repeat/tighter setting.
  - Output sampling: with 1001 points over full 0.475 s, dt=475 us (~1 sample per 54-74 cycles); even script max 5000 points gives dt=95 us (~1 sample per 11-15 cycles) - full-window RPC output aliases switching and cannot resolve ripple/THD/SR timing.
  - Pre-drive 0.2 ms output spacing was 200 ns (1 sample per ~32-44 cycles if switching existed, but no switching observed).
- 如何满足：Tractable run path first (S1/S2), then a convergence matrix on a dense steady-state sub-window or log export; declare tolerances before runs.

### G4_NUMERICAL_HEALTH — Numerically clean solve (no warnings/NaN/ZC-limit/step-too-small)

- 状态：**UNVERIFIED**；适用于：any convergence or accuracy claim、full-window acceptance
- 要求：
  - Returned time monotone and finite; declared coverage exact; no NaN/Inf in mapped signals; no step-size-too-small, MaxConsecutiveZCs (1000), algebraic-loop or assertion warnings/errors.
- 当前证据（O/I）：
  - v017: 1001 time points finite, monotone non-decreasing, 0..0.0002 s, no fault; returned step spacing 1.9999999999997776e-7..2.0000000000000486e-7 s is the OutputTimes grid, not solver steps.
  - PLECS solver log/warning list, accepted step counts and zero-crossing counts were not captured -> cannot claim numerical health beyond transport/parse success.
- 如何满足：Capture solver log/messages or extend result summary in a future approved script revision; inspect warnings for a switching-active run.

### G5_ENERGY_POWER_BALANCE — Energy/power balance closes on mapped signals over integer steady cycles

- 状态：**UNVERIFIED**；适用于：energy/loss/efficiency claims、physical validation
- 要求：
  - Using G1-confirmed voltage/current pairs, integrate v*i over an integer number of steady-state cycles (trapezoidal with declared sampling density); compare input energy with output energy plus every modeled loss term (ESR, Rds(on), diode, snubber, transformer/other modeled losses) within a predeclared tolerance of input power.
  - Report residual and omitted loss paths explicitly; no unmodeled loss may be silently absorbed.
- 当前证据（O/I）：
  - v017 validation_flags.energy_balance_checked=false; no mapped v/i pair; no loss integration; no switching cycles observed.
- 如何满足：After G1/G2/G3/G4; use planarmag.solvers.plecs.waveform_analysis offline helpers only as calculation tools, not as evidence of convergence.

### G6_REPEATABILITY — Repeatability of runs and metrics

- 状态：**UNVERIFIED**；适用于：all quantitative claims、timing extrapolations
- 要求：
  - Repeat the same run/model/settings at least twice; key metrics agree within predeclared tolerance; timing variance recorded (used to interpret timing ablations).
  - Source/temp hashes and settings identical across repeats; any nondeterminism explained.
- 当前证据（O/I）：
  - v017 is a single 0.2 ms run; no repeat exists; run-to-run timing noise unknown (planned A0 repeat baseline under S2).
- 如何满足：A0 repeat (S2) or repeat of one S1 window with separate approval; future full-window repeats.

### G7_PHYSICAL_AND_MODEL_AUTHOR_REVIEW — Physical plausibility, tier-separated comparison and model-author sign-off

- 状态：**UNVERIFIED**；适用于：any statement of physical validation、design decisions
- 要求：
  - Startup sequence (UVLO, soft start, gate pulses at Pdel+dead-time, SR timing, protection latches) matches Startup_SR design and model-author expectation.
  - Comparison to L0 FHA/analytical or L4 bench measurement is explicitly tiered and scoped; model author signs off on scope/limitations and Watch-window adequacy.
  - Any positive result is limited to 'this model, this window, these post-checks'; hardware remains NOT_RELEASED (formal engineering review and low-energy test plan required separately).
- 当前证据（O/I）：
  - No switching waveform, no mapped signals, no comparison, no model-author sign-off in v017/v018.
- 如何满足：After G1-G6 on an approved switching/full run; document scope and reviewer.

### G8_FULL_WINDOW_ENTRY — Additional gate before attempting the full 0.475 s header window again

- 状态：**BLOCKED_UNVERIFIED**；适用于：any full-window request
- 要求：
  - S1 scaling measured at least at 0.1 ms and 0.5 ms with linearity residual within the predeclared heuristic; predicted full-window wall time from measured F_hat/slope_hat fits inside a new user-approved hard budget.
  - Cost bottleneck understood (A1/A2/A3) or budget explicitly accepted with bounded hard cap; no blind timeout increase.
  - Dense steady-state output/logging plan exists (full-window 1001 or 5000 points cannot resolve switching ripple) and G1 signal-mapping plan is defined.
  - Separate full-window approval checklist; success would still only open G2-G7 work, not verify steady state or convergence by itself.
- 当前证据（O/I）：
  - Only one non-zero window (0.2 ms, 15.895 s); fixed overhead F unknown.
  - Under constant-overhead linear model, full window estimates 2,140.6-37,750.6 s simulate (0.595-10.486 h for F=15..0 s); finishing in <=600 s would require fixed overhead F >= 15.649 s (>=98.45% of the whole v017 simulate call).
  - v016 full-window 600 s attempt failed with fault -34000 and no waveforms.
- 如何满足：Execute S1 tier A (with approval), interpret scaling, then decide; do not run full window in v018.

**完整窗口判定**：NOT_READY: full 0.475 s window, steady state and convergence remain UNVERIFIED/BLOCKED; partial pre-drive windows 0.1-2 ms can never satisfy G1-G7.

**条件性门禁组合**：`{"required_before_any_physical_interpretation": ["G0", "G1"], "required_before_steady_state_claim": ["G0", "G1", "G2", "G4", "G6", "G7"], "required_before_convergence_claim": ["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7"], "required_before_full_window_attempt": ["G0", "G8"]}`

## 8. 离线 dummy 预检（无 RPC）

- Offline dummy preflight: validates planned SolverOpts shapes, timeout margins, flag gates and ablation provenance requirements without any socket, RPC, PLECS or model access.
- 计划记录 11 条：通过校验 5 条，未通过 6 条。S1 plans and the A0 repeat baseline are expected to pass offline policy validation; each mutation ablation (A1, A2a/A2b, A3a/A3b/A3c) is expected to FAIL until real variant_sha256, unified_diff and semantic_change_statement are filled from an actual temp-copy diff (intentional fail-closed provenance gate).
  - `E1_span_0p1ms`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=true，violations=[]
  - `E2_span_0p5ms`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=true，violations=[]
  - `E3_span_1ms`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=true，violations=[]
  - `E4_span_2ms`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=true，violations=[]
  - `A0_repeat_baseline`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=true，violations=[]
  - `A1_stub_cbody`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=false，violations=['REJECTED_MISSING_VARIANT_SHA256', 'REJECTED_MISSING_UNIFIED_DIFF', 'REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT']
  - `A2a_tick_50ns`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=false，violations=['REJECTED_MISSING_VARIANT_SHA256', 'REJECTED_MISSING_UNIFIED_DIFF', 'REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT']
  - `A2b_tick_500ns`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=false，violations=['REJECTED_MISSING_VARIANT_SHA256', 'REJECTED_MISSING_UNIFIED_DIFF', 'REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT']
  - `A3a_maxstep_2us`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=false，violations=['REJECTED_MISSING_VARIANT_SHA256', 'REJECTED_MISSING_UNIFIED_DIFF', 'REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT']
  - `A3b_maxstep_20us`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=false，violations=['REJECTED_MISSING_VARIANT_SHA256', 'REJECTED_MISSING_UNIFIED_DIFF', 'REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT']
  - `A3c_reltol_1e4`：`DUMMY_OFFLINE_NOT_EXECUTED`，rpc_attempted=false，validator_ok=false，violations=['REJECTED_MISSING_VARIANT_SHA256', 'REJECTED_MISSING_UNIFIED_DIFF', 'REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT']

## 9. 限制与未验证项（U）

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

## 10. 复现（只读/离线）

```powershell
python scripts/plecs_runtime_strategy_v018.py
python -m unittest tests.test_plecs_runtime_strategy_v018 -v
```

脚本只读取 `evidence_inputs` 列出的仓库内只读文件并做哈希核对，不导入 socket/xmlrpc/http/subprocess/winreg 等模块，不访问 127.0.0.1:1080，不打开 `.plecs` 文件，不调用任何 RPC 或进程。

## 11. 参考文档

- `docs/research/plecs_runtime_diagnosis_v017.md`（v017 只读超时诊断；三次失败尝试、Step/Tick 下界、P1–P5 初版）
- `docs/research/plecs_llc_local_attempt_v017.md`（v017 0.2 ms 有界局部窗口真实返回记录）
- `docs/research/plecs_llc_long_attempt_v016.md`（v016 600 s 有界长预算失败与 TimeSpan 字段修订）
- `artifacts/plecs_live/llc_sim_run_local_v017.json`、`artifacts/plecs_live/llc_sim_local_summary_v017.json`、`artifacts/plecs_live/llc16k_waveforms_local_v017.csv`
- `artifacts/plecs_live/llc_sim_run_long_v016.json`、`artifacts/plecs_live/llc_sim_run_v015.json`、`artifacts/plecs_live/llc_sim_run_partial_v015.json`
- `artifacts/plecs_llc16k_structure.json`、`scripts/run_plecs_llc_sim.py`

