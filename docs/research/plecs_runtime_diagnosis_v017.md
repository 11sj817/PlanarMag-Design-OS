# LLC16K PLECS `plecs.simulate` 运行超时只读诊断（v017）

日期：2026-12-29　文档版本：`plecs_runtime_diagnosis_v017`　诊断状态：**只读诊断完成；未执行任何新仿真**

> 范围声明：本文只读取仓库内既有记录、静态结构 JSON 与仓库外源模型文本，**不启动/操作 PLECS、不调用 RPC、不修改模型/脚本/注册表/首选项**，不改动任何既有 artifact。所有“运行耗时/吞吐/收敛/物理正确性”结论保持 `UNVERIFIED`；硬件状态仍为 `NOT_RELEASED`。文中严格区分：
>
> - **O（observation）**：本轮实际读到的文件字段、行、数值或既有运行记录；
> - **I（inference）**：由 O 经算术或已记录语义推出的解释/估算，未经本轮仿真验证；
> - **U（unknown）**：材料中没有、不能安全推断的量。

---

## 0. 结论摘要

1. **三次失败都是“完整 0.475 s 窗口的墙钟超时”，而不是求解器报错、不收敛或模型加载失败。** 75 s 与 600 s 两次明确按模型头 `TimeSpan="0.475"` 运行；45 s 那次虽然记录为“5 ms partial window”，但实际发送给 `plecs.simulate` 的 `SolverOpts` **只有 `Timeout`/`OutputTimes`/`OutputTimesOption`，没有 `TimeSpan` 字段**（O，见 §2），因此 PLECS 仍按模型头 `TimeSpan=0.475 s` 求解，只是输出点截到前 5 ms——它**不是** 5 ms 窗口实验，不能用来推断 5 ms 的耗时。
2. **最可疑的时间瓶颈是 `Startup_SR` CScript 的固定离散步长 `Ts = T_tick = 5e-9 s`（O）**：0.475 s 窗口对应 **95,000,000 次**离散 tick（I，纯算术）；每次 tick 要执行 `UpdateFcn`（6,745 字符，含控制器行为算式、`exp`/`floor`/`fmin`/`fmax` 与双通道 SR 循环）和 `OutputFcn`（882 字符，48 路标量输出）。这比 `MaxStep=2e-7 s` 所给的步数下界（2,375,000 步，I）**细 40 倍**。600 s 预算仍未跑完意味着：若这 9,500 万次 tick 都必须执行，平均每 tick 综合成本 **> 6.32 µs**（I，条件推理）。
3. **次要/叠加嫌疑（I）**：隐式刚性求解器 `radau` + `RelTol=1e-6` + `ZCStepSize=1e-10 s` + `MaxConsecutiveZCs=1000`，配合 10 个开关器件、2 个二极管、4 个电感、11 个电容、1 个变压器与 ns 级 RC 吸收支路（`Rsn1·Csn1≈0.594 ns`、`Rsn2·Csn2≈0.82 ns`，算术派生）；约 5.4 万–7.4 万个开关周期内的大量换流/过零事件会让 Radau 的接受步数远高于 2.375M 下界，并反复触发 Jacobian/Newton 开销。若 PLECS 4.7.5 还要求连续求解器在每个 5 ns 离散采样点对齐（U，未验证），连续步数下界会从 2.375M 升至与 95M 同量级。
4. **“增大超时”不是可靠修复**：耗时随 tick 数 × 每 tick 成本与步数/事件数增长，不随墙钟上限减少；75→600 s（8×）仍失败，且失败时不返回任何进度/部分波形（`result_received=false`）。在无进度数据时不能判断“再等一点就能完成”。本文仅作条件算术示意（I）：若每 tick 综合成本 10/20/50/100 µs，完整窗口约需 950/1,900/4,750/9,500 s——**这些是假设情景，不是实测预测**。
5. **安全下一步优先级（均需单独批准，本文未执行）**：
   - **P1**：用户在 PLECS GUI 手动运行一份临时副本，按墙钟节点记录可见进度/仿真时间（零模型/注册表/RPC 改动），先拿到 `Δt_sim/Δt_wall` 斜率；
   - **P2**：用 v016 脚本真正写入 `SolverOpts.TimeSpan` 的受限局部窗口（0.2 → 0.5 → 1 → 5 ms，≤30 s PLECS 超时、≤50 s RPC 超时、单次至多 4 跑），先验证 PLECS 4.7.5 是否接受 `TimeSpan`，只记录部分波形、不外推稳态；
   - **P3**：仅在临时副本上做单变量消融（CScript 桩化 / `Ts` 放大 / `MaxStep`·`RelTol` 放宽）定位成本归属，标注 `EXPLORATORY_ONLY_NOT_MODEL_VALIDATION`；
   - **P4**：降阶/平均模型 + 控制器 C 代码独立测试 + 分块验证（新文件，模型作者评审）；
   - **P5**：收敛/物理验证门槛（满足后才可谈“收敛/物理验证”，且永远不改变 `NOT_RELEASED`）。
6. **关键实验设计约束（I，源自 CScript 代码与参数）**：`Pdel=3.222857e-3 s` 之前相位冻结、门极驱动被禁止（源文件第 1267/1272 行）；`Bus_Td=8.522857e-3 s` 之前母线斜坡输出为 0，斜坡到 `Bus_Td+Bus_Tr≈0.10836 s` 才到终值（第 1107 行）；模型自己的观测窗口在 `Watch_step=0.471 s`、`Watch_steady=0.474 s`。因此 **0.2/0.5/1 ms 窗口只覆盖“无驱动、母线未起坡”的初始段**，5 ms 窗口也仅多出 ≤1.78 ms 的驱动起点、母线仍未起坡——它们只能检验“窗口是否真正生效、能否步进、启动数值健康度与耗时”，**不能**验证 LLC 调压、SR 时序或稳态，也不能外推。

---

## 1. 输入材料与只读核对

### 1.1 本轮读取的文件

| 类别 | 文件 | 说明 |
|---|---|---|
| 项目规则 | `PlanarMag-Design-OS/AGENTS.md` | 第 4 节 V0.1.5/V0.1.6 条目（第 45 行）记录 PLECS 仍为 `UNVERIFIED`、尝试 `FAILED` |
| 静态结构 | `artifacts/plecs_llc16k_structure.json` | schema `plecs_llc16k_structure_v013`，`generated_at=2026-12-28T03:48:36+00:00`，`status=PARSED`，`executed=false`，`simulation_executed=false`，`model_modified=false` |
| 结构说明 | `docs/research/plecs_llc16k_structure_v013.md` | 只读结构/参数提取说明 |
| 运行记录 | `artifacts/plecs_live/llc_sim_plan_v015.json`、`llc_sim_run_v015.json`、`llc_sim_run_partial_v015.json`、`llc_sim_live_attempt_summary_v015.json` | v015 干跑与两次失败尝试（75 s、45 s） |
| 运行记录 | `artifacts/plecs_live/llc_sim_run_long_v016.json`、`docs/research/plecs_llc_long_attempt_v016.md` | v016 600 s 失败尝试与脚本修订说明 |
| 脚本 | `scripts/run_plecs_llc_sim.py` | 只读审阅；未执行、未修改 |
| 源模型（仓库外，只读） | `C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs` | 本轮只读解析文本行；未写入 |
| 同目录旁证（只读） | `...\04_PLECS\engine.json` | 仅查看其 `count` 字段并标注含义 U，未用于任何计算 |

### 1.2 源模型只读核对（O）

- 路径存在，不是目录；大小 **100,882 字节**；SHA-256（本轮 `Get-FileHash` 复核，大小写规范化后）`8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`；`LastWriteTimeUtc=2026-12-23T08:27:39.9967340Z`。
- 与结构 JSON 的 `source.sha256`、`source.size_bytes`、`source.mtime_utc`（`2026-12-23T08:27:39+00:00`）以及 `llc_sim_run_long_v016.json` 的 `source.sha256` 一致；说明源模型自 v013/v016 记录以来未变。
- 结构 JSON 共 3,738 行，UTF-8、CRLF，原生 PLECS 文本；`errors=[]`、`warnings=[]`、`unparsed_lines=[]`。
- 本轮对 `.plecs` 只读解码了头部（第 1–18 行等）与 `Startup_SR` 的 C 文本（第 977–1340 行）以补充结构 JSON 中按设计省略的 C 正文；未编译、未执行该 C 文本。JSON 中保存的正文 SHA-256 与结构元数据一致（`UpdateFcn` 以 `5d793663…` 开头，见 §3.2 表）。

> 说明：任务要求“若字段在 structure JSON 中没有，不要编造具体数值”。本文所有模型数值都来自结构 JSON 或 `.plecs` 原文行；任何由这些数值做的乘除/时间常数/步数均为算术派生并标 **I**。

---

## 2. 三次失败尝试的实测记录（O）与差异分析

### 2.1 实际调用与结果

| 次序 | 产物 | 请求的仿真窗口 | 实际发送的 `SolverOpts`（`rpc_calls[1].params_summary`） | 墙钟预算 / RPC 超时 | 实际耗时 | 结果 |
|---:|---|---|---|---|---|---|
| 1（v015） | `llc_sim_run_v015.json`（`generated_at=2026-12-28T12:31:18+00:00`，36 KB） | 完整窗口：`OutputTimes` 1001 点 0.0…0.475 s，`source=model_header`（`simulation_window`） | `{"Timeout":75.0,"OutputTimes":"<1001 linspace points 0.0..0.475 s>","OutputTimesOption":"specified"}`；**无 `TimeSpan`** | 75 s / 95 s | `elapsed_s=76.067` s | `FAILED` / `FAILED_RPC_SIMULATE`；XML-RPC fault `-34000`：`Simulation exceeded maximum runtime of 75 seconds.`；无 `Time`/`Values`（`live_simulation_executed=false`,`simulation_result_received=false`） |
| 2（v015 partial） | `llc_sim_run_partial_v015.json`（`generated_at=2026-12-28T12:33:29+00:00`，82 KB） | 记录为“5 ms”：`simulation_window.time_span_s=0.005`，`source=cli_override`，`OutputTimes` 2501 点 0.0…0.005 s | `{"Timeout":45.0,"OutputTimes":"<2501 linspace points 0.0..0.005 s>","OutputTimesOption":"specified"}`；**无 `TimeSpan`** | 45 s / 65 s | `elapsed_s=45.74` s | 同上，fault `-34000`：`exceeded maximum runtime of 45 seconds.`；无波形 |
| 3（v016 long） | `llc_sim_run_long_v016.json`（`generated_at=2026-12-28T13:29:06+00:00`，37 KB） | 完整窗口：`source=model_header`，`time_span_s=0.475`，`output_times_points=1001`，`covers_full_model_header_window=true` | `{"Timeout":600.0,"OutputTimes":"<1001 linspace points 0.0..0.475 s>","OutputTimesOption":"specified"}`；**无 `TimeSpan`**（与模型头 0.475 s 相同） | 600 s / 620 s（`--allow-extended-sim-timeout`） | `elapsed_s=601.128` s；`wall_elapsed_s=602.175` s | fault `-34000`：`exceeded maximum runtime of 600 seconds.`；无波形；临时副本已清理 |

三次调用中 `plecs.load` 与 `plecs.close` 均成功（`VERIFIED_LIVE`，`result=0`，耗时 0.404–0.984 s / 0.115–0.471 s），说明失败点只在 `plecs.simulate` 的求解预算，不是加载/关闭/传输层（O）。

### 2.2 45 s 那次为何不是 5 ms 实验（O + I）

- **O**：`llc_sim_run_partial_v015.json` 的 `execution.rpc_calls[1].params_summary[1].SolverOpts` 只有 `Timeout`、`OutputTimes`、`OutputTimesOption` 三键；Python 检查确认 `TimeSpan` 为缺失（`None`）。
- **O**：`docs/research/plecs_llc_long_attempt_v016.md` 第 38 行：“v015 脚本只缩短 `OutputTimes` 并在记录中标记 partial，`SolverOpts` 未包含 `TimeSpan`（v015 partial artifact 的 SolverOpts 仅有 `Timeout`/`OutputTimes`/`OutputTimesOption`）。v016 仅在显式 `--time-span` 时补发 `SolverOpts.TimeSpan`”。
- **O**：脚本 `scripts/run_plecs_llc_sim.py` 第 387–406 行 `build_simulate_options()`：仅当 `time_span_s is not None` 时才写入 `solver_opts["TimeSpan"] = float(time_span_s)`；CLI `--time-span` 定义在第 1984 行。
- **I**：按 PLECS `OutputTimesOption="specified"` 的文档语义（脚本第 35–36、149 行自述）：`OutputTimes` 只规定输出记录时刻，不改变求解终点；求解终点仍由 `TimeSpan`（此处取模型头 0.475 s）决定。故该次调用实际求解了完整 0.475 s，`Timeout=45 s` 仅比 75 s 那次预算更小，**不能**把 45 s 解读为“5 ms 需要 45 s 以上”。
- **U**：PLECS 4.7.5 是否接受并遵守 `SolverOpts.TimeSpan` 仍未经实测（v016 文档第 38 行亦如此注明）；这是 P2 实验要首先验证的事。

### 2.3 三次失败共同说明了什么

- **O**：三次 `SolverOpts.Timeout` 分别为 75、45、600 s，均被 PLECS 服务端以 `-34000` 强制中止；没有任何一次返回 `Time`/`Values` 或进度百分比。
- **I**：在模型、`TimeSpan=0.475 s`、`Solver=radau`、`MaxStep=2e-7`、CScript `Ts=5e-9` 均未变的条件下，把墙钟上限从 75 s 提到 600 s（8 倍）仍未完成，说明所需计算量远超 600 s 预算或启动/步进路径存在极端刚性；单靠再加超时不可取。由于失败时不回传任何进度，**无法**判断 600 s 时已完成的比例。

---

## 3. 只读提取的模型/求解器/电路关键设置

### 3.1 头部与求解器设置（O；`header.fields` + `.plecs` 行号）

| 字段 | 值 | 源文件行 | 说明（不做超出原文的语义断言） |
|---|---|---:|---|
| `Name` / `Version` | `LLC16K` / `4.7` | 2 / 3 | 模型文本格式版本 4.7；本机 PLECS 为 4.7.5（运行记录） |
| `CircuitModel` | `ContStateSpace` | 4 | 连续状态空间模型 |
| `StartTime` / `TimeSpan` | `0.0` / `0.475` | 5 / 6 | 时间单位秒；完整窗口 0.475 s |
| `Timeout` | `""`（空） | 7 | 模型头自身不设墙钟上限；75/45/600 s 来自 `SolverOpts.Timeout` |
| `Solver` | `radau` | 8 | 隐式变步长刚性求解器（名称直读） |
| `MaxStep` | `2.0e-7` | 9 | 最大步长 200 ns |
| `InitStep` | `1` | 10 | 原始值照录；枚举/单位语义 **U**，不解释 |
| `FixedStep` | `1e-3` | 11 | 原始值照录；对 `radau` 是否生效 **U** |
| `Refine` | `1` | 12 | 原始值 |
| `ZCStepSize` | `1e-10` | 13 | 过零步长 0.1 ns |
| `RelTol` / `AbsTol` | `1e-6` / `-1` | 14 / 15 | 相对容差 1e-6；AbsTol 原值 `-1`（自动语义 **U**） |
| `TurnOnThreshold` | `0` | 16 | 原始值 |
| `SyncFixedStepTasks` / `UseSingleCommonBaseRate` | `2` / `2` | 17 / 18 | 原始枚举值；与 5 ns 离散任务的交互语义 **U** |
| `MaxConsecutiveZCs` | `1000` | 23 | 连续过零上限 |
| `TaskingMode` / `TaskConfigurations` | `1` / `""` | 201 / 202 | 原始值 |
| `DiscretizationMethod` | `2` | 215 | 原始枚举值 |
| `EnableStateSpaceSplitting` / `DisplayStateSpaceSplitting` | `2` / `1` | 213 / 214 | 原始枚举值 |
| `ExtendedMatrixPrecision` / `MatrixSignificanceCheck` | `1` / `2` | 211 / 212 | 原始枚举值 |
| `AlgebraicLoopMethod` / `AlgebraicLoopTolerance` | `1` / `1e-6` | 217 / 218 | 原始值 |
| `InitialState` | `1` | 199 | 原始值 |
| `CodeGenTarget` | `Generic` | 209 | 代码生成目标（本诊断未用） |

> 头部共 47 个字段（46 个直接值 + 多行 `InitializationCommands` 单独在 `initialization` 中）；`Timeout`/`SystemState`/`TaskConfigurations`/`CodeGenBaseName`/`CodeGenOutputDir`/`CodeGenExtraOpts`/`CodeGenTargetSettings`/`ExternalModeSettings`/`ScriptsDialogGeometry` 为空串。枚举整数的 PLECS 内部含义未在本机文档核实，统一标 **U**，不据此下结论。

### 3.2 `Startup_SR` CScript（O；结构 JSON `components[31].script` + `.plecs` 行）

| 项 | 值 | 来源 |
|---|---|---|
| 组件位置/类型 | `CScript`，名 `Startup_SR`，第 977–1340 行 | 结构 JSON `line`,`end_line`；`.plecs` 977 |
| `NumInputs` | `8` | 第 992 行；JSON `script.num_inputs` |
| `NumOutputs` | `[1 1 1 1 1 1 1 34 1 1 1 1 1 1 1]`，15 路、宽度合计 `48` | 第 997 行；JSON `num_outputs_width_sum` |
| `NumContStates` | `0` | 第 1002 行 |
| `NumDiscStates` | `125` | 第 1007 行 |
| `NumZCSignals` | `0` | 第 1012 行 |
| `DirectFeedthrough` | `0`（`Declarations` 注释第 1048 行：“Signals are latched on the next tick.”） | 第 1017、1048 行 |
| `Ts` | `"T_tick"` → `T_tick = 5e-09` s | 第 1021–1022 行；初始化第 63 行；JSON `ts_resolved=5e-9` |
| `Parameters` | 130 个参数名（866 字符） | 第 1027 行；JSON `parameter_count=130` |
| `UpdateFcn` | 6,745 字符，源文件第 1136–1317 行；SHA-256 `5d7936638981c7409dc2402ee6cacd8fc62f63b6b566936d7bfa05c24ecc76b0` | JSON `large_text_fields`；本轮只读解码 |
| `OutputFcn` | 882 字符，第 1106–1131 行；SHA-256 `65f4159a9daae5de3afa07619f757b4500d767560eebe8ea191b7b8ae1d9426f` | 同上 |
| `StartFcn` | 508 字符，第 1085–1101 行；SHA-256 `29bba77b063b42dc74d829c46bb6f7ee00af27ad70a79d8a492d53191661de65` | 同上 |
| `LangStandard` / `GnuExtensions` / `RuntimeCheck` | `2` / `2` / `2` | 第 1032/1037/1042 行（枚举语义 **U**） |
| `DerivativeFcn` 等 | 空 | 第 1322–1337 行 |

`UpdateFcn` 代码中可直接核对的重工作量特征（O）：

- 每 tick 从 `CurrentTime` 取 `t`，读取 `IN(0..7)`，执行控制器分支（默认 `Ctl=0`，第 88 行；对应模拟 UCC25600 估算分支，第 1205–1232 行）或 `Ctl=1` 数字 PFM 分支（第 1233–1252 行），其中含 `exp()`（第 1175 行）、`fmin/fmax/fabs/floor`、多个除法；
- SR 部分 `for(int k=0;k<2;k++)` 循环（第 1285–1317 行）；
- `OutputFcn`（第 1106–1131 行）写 15 路输出（展开共 48 个标量），含两个小循环（第 1127–1128 行）与门控逻辑；
- 代码按 `DT = P(0)` 做积分（如 `PH += DT*F`、`OFFTIME += DT` 等），**DT 即 5 ns**，因此 `Ts` 不能随意放大而不改变控制器/SR 时序语义（I）。

### 3.3 开关频率、时间窗与延迟参数（O；`initialization.parameters` + `.plecs` 行）

| 参数 | 值 | 源行 | 用途/原文证据 |
|---|---:|---:|---|
| `T_tick` | `5e-9` s | 63 | CScript `Ts`（第 1022 行） |
| `f_min` | `114678.89908256881` Hz | 50 | 频率下限；初始开关周期参考 |
| `f_max` | `155000.0` Hz | 51 | 频率上限；`StartFcn` 设 `F=FMX`（第 1089 行） |
| `fSeed` / `piSeed` | `125000` / `125000` | 141 | 种子频率（用于 `labHot=1` 预置，`StartFcn` 第 1101 行；默认 `labHot=0`） |
| `Ctl` | `0` | 88 | 默认走模拟控制估算分支（代码第 1205 行 `if(CTL<.5)`） |
| `t_dead` | `1.5e-7` s | 49 | 死区；代码第 1272 行 `AGE>=DEAD-…` |
| `SR_on` / `SR_off` | `1.7e-7` / `3.5e-8` s | 68 / 69 | SR 开通/关断延迟估算（代码第 1311/1312 行使用 `TON/TOFF`） |
| `SR_blank` / `SR_min` / `SR_qual` | `6.5e-7` s / `4.75e-7` s / `1.65` | 86 / 83 / 87 | SR 消隐/最小导通/电流门槛（代码第 1299–1312 行使用 `P(20)`、`P(23)`、`P(24)`） |
| `t_trip` / `t_cut` / `OC_delay` | `5e-8` / `4.5e-8` / `1.2e-7` s | 65 / 81 / 96 | 保护/过流相关定时参数 |
| `T_ADCexec` / `ADC_T` | `2e-6` / `1e-5` s | 125 / 105 | ADC 执行/周期相关参数 |
| `Start_delay` | `0.0012` s | 114 | 软启动/使能定时；代码第 1238/1246 行使用 `P(57)`（仅在 `Ctl≥0.5` 数字 PFM 分支；默认 `Ctl=0` 不执行该分支） |
| `Pdel` | `0.003222857142857143` s | 156 | `P(89)`：第 1267 行 `if(t<P(89)){PH=.5;AGE=0.;}`；第 1272 行驱动条件含 `t>=P(89)` |
| `Watch_step` | `0.471` s | 124 | `P(67)`：第 1139 行 `if(t>=P(67)){…S(77)=fmin…}` |
| `Watch_steady` | `0.474` s | 123 | `P(66)`：第 1137 行 `if(t>=P(66)){S(73)=fmin(S(73),v);…}` |
| `Bus_Td` / `Bus_Tr` | `0.008522857142857143` / `0.09984` s | 112 / 111 | 第 1107 行母线斜坡 `OutputSignal(8,0)=P(56)+(VIN-P(56))*lim((CurrentTime-P(55))/P(54),0.,1.)` |
| `Vinitial` / `V_DC` | `0.0` / `48` V | 113 / 38 | 斜坡起点 0 V、终值 48 V |
| `t_add` / `t_remove` | `1.0` / `2.0` s | 47 / 48 | 第 1114 行 `OutputSignal(4,0)=(CurrentTime>=P(9) && CurrentTime<P(10))?1:0;`（0.475 s 窗口内不激活） |
| `Q_factor` / `t_ramp` | `2.0` / `0.153` s | 180 / 79 | 其他电路/控制参数 |
| `n_eq` | `2.1949269545224652` | 56 | 注释称仅作比较值（第 182 行注释） |

> `P(i)` 是 CScript 中 `ParamRealData(i,0)` 的宏（第 1049 行）；按 `Parameters` 名单顺序核对，`P(89)` 为第 90 项 `Pdel`、`P(57)` 为 `Start_delay`、`P(66)` 为 `Watch_steady`、`P(67)` 为 `Watch_step`、`P(54)` 为 `Bus_Tr`、`P(55)` 为 `Bus_Td`（I：基于 `ParamRealData(i,0)` 按参数表 0 基索引的 PLECS 约定及 130 项名单/计数一致；本轮未编译/运行验证）。

**开启/驱动与母线时间轴（I，纯由参数与代码行推出）**：

- `0 ≤ t < 3.222857 ms`：`PH` 冻结为 0.5、`AGE=0`，`drive` 条件含 `t>=P(89)`，故 `S(16)=S(17)=0`（无原边门极脉冲）；`SR` 使能还要求 `UV` 等条件，启动初段无有效功率传输；
- `t ≥ 8.522857 ms` 母线斜坡才开始离开 0 V；到 `8.522857 ms + 99.84 ms = 0.108362857 s` 才到终值（按第 1107 行公式；v013 指出 `V_dc` 无显式 `Value`，由信号 `from_BUS` 驱动，故该斜坡经信号网络影响主功率级为 I）；
- 模型自身“稳态/阶跃”观测窗在 `0.471 s` / `0.474 s`（第 1137/1139 行），位于头部 `TimeSpan=0.475 s` 的末端，说明模型作者预期的评估窗口是完整 0.475 s。

### 3.4 电路规模与状态变量（O 计数；维数 U）

| 项 | 值 | 来源 |
|---|---|---|
| 顶层组件数 | `95` | `model_summary.component_count`；`schematic.counts.components` |
| 组件类型计数 | Resistor 16、From 16、Goto 14、Capacitor 11、PlecsProbe 9、Mosfet 8、Inductor 4、Scope 4、Output 3、MosfetWithDiode 2、VoltageSource 2、Diode 2、Transformer 1、Ammeter 1、Voltmeter 1、CScript 1 | `model_summary.component_type_counts`（v013 第 50–56 行同） |
| 连接 | `70`（Signal 42、Wire 28；展开 114 个有向端点；无悬空引用） | `model_summary.connection_count`、`connection_summary` |
| 参数块 | `201` | `model_summary.parameter_count` |
| Probe 引用 / Scope / Terminal | `33` / `4` / `3`（Output） | `model_summary`、`probes`、`terminals` |
| 初始化赋值 | `167` 个（4 个算术表达式） | `initialization.assignment_count` |
| `T1` | `Windings=[1 2]`，`n=[1, 0.4449931006, 0.4462513351]`（算术求值），`Lm="inf"`（符号值） | `model_summary.transformers`；第 363–396 行 |
| CScript 状态 | `NumContStates=0`，`NumDiscStates=125`，`NumZCSignals=0` | 第 1002/1007/1012 行 |
| 连续电路状态维数 | **U**：结构 JSON 中没有电路状态空间维数字段（`model_summary` 无该键），本轮未运行 PLECS 状态空间分析。按储能元件粗看有 4 个 `Inductor` + 11 个 `Capacitor` + 1 个 `Transformer`，但独立状态数受拓扑/理想变压器/开关影响，**不能**当作实测维数 | `components` 类型统计；**不得**当作具体数值引用 |
| 同目录 `engine.json` | `"count": 2018726`，`basecheck="exact"`，`plecs` 字段等于模型哈希 | 结构 JSON `sibling_files.recognized_references["engine.json"]`；v013 第 143 行注明其含义未验证。**U**：含义未知，不作为状态数或步数使用 |

### 3.5 快速动态/刚性证据（O 值 + I 派生）

| 参数 | 值 | 源行 | 派生指标（I，算术） |
|---|---:|---:|---|
| `Rsn1`, `Csn1` | `1.8 Ω`, `3.3e-10 F` | 195–196 | `Rsn1·Csn1 = 0.594 ns` 时间常数 |
| `Rsn2`, `Csn2` | `0.5 Ω`, `1.64e-9 F` | 197–198 | `Rsn2·Csn2 = 0.82 ns` |
| `C_pole` | `1.8e-9 F` | 62 | 与 `Lr`/`Cr` 等形成高频极点；具体模态未做特征值分析（U） |
| `C_r` | `3.3e-7 F` | 57 | 与 `Lr = L_ext+Lp3+L_stray ≈ 3.44388e-6 H`（结构 JSON `Lr` resolved）→ `1/(2π√(Lr·Cr)) ≈ 149.3 kHz` |
| `Qsec` | `3.279910342671477e-9 F` | 194 | 与 `LsA=5.44625e-8 H`（第 186 行）→ `1/(2π√(LsA·Qsec)) ≈ 11.9 MHz`（副边电荷等效谐振量级） |
| `ZCStepSize` | `1e-10 s` | 13 | 比 `MaxStep=2e-7 s` 小 2,000 倍；过零定位时的步长尺度 |
| `RelTol` / `AbsTol` | `1e-6` / `-1` | 14–15 | 隐式 Radau 误差控制；`AbsTol=-1` 的自动解释 **U** |

> 以上 RC/LC 时间常数只用于说明“存在 ns 级快模态、对隐式求解器刚性大”，**不是**收敛性/精度结论；本轮未做特征值、刚性比或误差估计。

---

## 4. 步数、事件量与耗时量级分析（区分 O/I/U）

### 4.1 确定性算术表（O 输入 → I 派生）

公式：`N_step_min = T / MaxStep`（`MaxStep=2e-7 s`）；`N_tick = T / Ts`（`Ts=5e-9 s`）；`N_cycle = T·f`（仅作固定频率量级参照）。

| 窗口 T | `N_step_min = T/2e-7`（Radau 接受步下界，I） | `N_tick = T/5e-9`（CScript 固定任务 tick，I） | 周期数 @125 kHz（I） | 周期数 @114.679 kHz（I） | 周期数 @155 kHz（I） |
|---:|---:|---:|---:|---:|---:|
| **0.475 s（完整）** | **2,375,000** | **95,000,000** | 59,375 | 54,472 | 73,625 |
| **5 ms** | 25,000 | 1,000,000 | 625 | 573 | 775 |
| **1 ms** | 5,000 | 200,000 | 125 | 115 | 155 |
| **0.5 ms** | 2,500 | 100,000 | 62 | 57 | 78 |
| **0.2 ms** | 1,000 | 40,000 | 25 | 23 | 31 |

- `N_tick / N_step_min = MaxStep / Ts = 2e-7 / 5e-9 = 40`：**每 1 个 MaxStep 上限步长对应 40 个 CScript tick**（O 数值 → I 比值）。
- 上表 `N_cycle` 只是固定频率算术参照；实际频率由控制环动态决定（且驱动在 `t<3.222857 ms` 被禁止），成功仿真前真实开关周期数 **U**。
- 若 PLECS 4.7.5 要求连续求解器在 5 ns 离散任务点对齐（**U**，内部实现未核实），则 Radau 实际接受步数下界不再是 2.375M 而是与 95M 同量级（+40 倍）。

### 4.2 每 tick 成本与 600 s 预算的含义（I）

- 假定完整窗口的 95,000,000 个 CScript tick 均需执行，则要在墙钟 `B` 秒内完成，平均每 tick 全部综合成本（C 代码、输入锁存、输出写入、与连续求解器同步、分摊的 Radau 步开销）必须低于 `B/95,000,000`：

| 墙钟预算 B | 要完成 0.475 s 所需 tick 速率 | 折合每 tick 允许总成本 |
|---:|---:|---:|
| 45 s | 2.11 M tick/s | 0.474 µs |
| 75 s | 1.27 M tick/s | 0.789 µs |
| 600 s | 158.3 k tick/s | **6.32 µs** |

- **O**：600 s 预算仍被服务端中止且无波形；**I**：因此全窗口的有效综合吞吐低于 158.3 k tick/s（等价地，每 tick 综合成本 > 6.32 µs），或者连续求解器单独占了远超 600 s，而 tick 只占一部分。两种情形都一致指向“固定任务过密 + 每 tick 工作量大 + 隐式步进/事件开销”，但**无法区分各自占比（U）**。
- **条件情景（纯算术，不是预测）**：若每 tick 综合成本落在 10 / 20 / 50 / 100 µs，则完整 0.475 s 窗口需约 950 / 1,900 / 4,750 / 9,500 s；对应 5 ms 窗口约 10 / 20 / 50 / 100 s；1 ms 约 2 / 4 / 10 / 20 s；0.5 ms 约 1 / 2 / 5 / 10 s；0.2 ms 约 0.4 / 0.8 / 2 / 4 s。**这些数只用于说明“重复加超时”风险与为何先测 0.2–5 ms 小窗口，不是实测耗时或完成时间预测**；小窗口还会被脚本/模型加载、CScript 代码生成/编译与初始化等固定开销主导（固定开销大小 **U**）。

### 4.3 为什么最可能是 CScript 固定步长主导（I，按可疑度排序）

1. **CScript `Ts=5 ns` 固定任务量**：完整窗口 9,500 万次 tick，每次执行 6,745 字符 `UpdateFcn`（含 `exp`、多个除法、`fmin/fmax`、双通道循环）与 882 字符 `OutputFcn`（48 路标量输出）；`DirectFeedthrough=0` 还意味着每 tick 输入输出锁存（第 1048 行注释）。即使 C 代码经 PLECS 生成并优化，95M 次 ×（数十至数百条浮点/分支操作 + 调度开销）在 600 s 内完成要求平均每次 < 6.32 µs，这与“6.7 KB 行为级 C 代码每 5 ns 调一次”的量级不相称（I）。
2. **Radau 隐式求解器 + 200 ns 上限 + ns 级快模态**：`radau` 每步需 Jacobian/Newton 迭代；`RelTol=1e-6`；`ZCStepSize=1e-10`；吸收支路 0.59–0.82 ns 时间常数、副边 ≈12 MHz 谐振量级、原边 ≈149 kHz 谐振；10 个场控开关（8 Mosfet + 2 MosfetWithDiode）+ 2 Diode 在每周期多次换流。`N_step_min=2.375M` 只是下界，真实步数可能显著更大（U），且每个开关沿/过零会触发步长回退、Jacobian 更新与重启（I）。
3. **事件量级**：按 §4.1 周期数 5.4 万–7.4 万，每周期假定 4–8 次门极/SR/二极管换流边沿 → 全窗口约 2×10^5–6×10^5 个开关边沿事件；再加谐振电流过零、保护/软启动阈值穿越。步长在事件邻域可能远小于 2e-7 s（I，实际事件数与步长分布 **U**）。
4. **`OutputTimes` 不是瓶颈**：三次请求只要求 1001 或 2501 个输出时刻（O），相对 9,500 万 tick 可忽略；缩小输出点或改输出密度不会减少 tick 与求解步（I）。
5. **模型设置细节**：`InitStep="1"`、`FixedStep="1e-3"`、`SyncFixedStepTasks="2"`、`UseSingleCommonBaseRate="2"`、`TaskingMode="1"`、`DiscretizationMethod="2"`、`EnableStateSpaceSplitting="2"` 等原始值均在头部，但因枚举语义未核实（U），本文不把它们列为已证原因；建议由模型作者在 PLECS 4.7.5 中核对“固定步长任务与连续求解器同步/基率”设置是否导致 5 ns 任务进一步约束连续步长。

### 4.4 为什么“继续加大超时”可能无效

- 超时只限制“墙钟等待多久”，不减少 tick 数、步数或事件；在未改变 `TimeSpan`/`Ts`/`MaxStep`/求解器前，75 s→600 s 的 8 倍提升仍未完成（O）。
- 失败时不返回进度/部分结果（O：三次 `result_received=false`、无 `Time`/`Values`），所以外部无法判断 600 s 时是 5%、50% 还是 95%；再次加大超时属于无信息重复（I）。
- 若耗时近似线性于窗口长度（仅当固定开销小、每 tick 成本平稳时成立，**U**），则 600 s 内未完成的完整窗口意味着所需时间是 600 s 的未知倍数；条件算术（§4.2）给出可能为数倍到十余倍（I，非预测）。
- 更安全、信息量更高的做法是：先用**真正生效的短 `TimeSpan`**（P2）与**GUI 进度斜率**（P1）测量成本曲线，再决定是否值得为完整窗口投入更长时间或改造模型（P3/P4）。

---

## 5. 按优先级排列的可审计实验方案（均未执行；需用户/模型作者批准）

> 通用证据规则：每次实验固定记录：PLECS 版本（4.7.5）、模型/副本 SHA-256、`SolverOpts` 完整内容、开始/结束 UTC 时间、墙钟耗时、返回状态/fault code、`Time`/`Values` 是否返回、临时目录清理清单（相对路径、字节数、SHA-256，写后删或保留均记录）。任何结果只证明所测范围，不自动成为“收敛/物理验证”。硬件始终 `NOT_RELEASED`。

### P1（最高优先级，零改动、零 RPC）：PLECS GUI 手动运行并记录进度/耗时

- **目的**：在不发送 RPC、不改任何文件的前提下，获取 `仿真时间 vs 墙钟` 的实际进度曲线、步数/事件指示（若界面提供），判断是启动即卡死、近似线性慢，还是在某段事件密集区停滞。
- **做法**：
  1. 用户手工复制源模型到 `D:\Temp\19863\opencode\plecs_gui_v017\`（记录源与副本 SHA-256；**不打开/保存源文件**），在 PLECS 4.7.5 GUI 中打开副本；
  2. 保持模型头设置不变（`TimeSpan=0.475 s`、`radau`、`MaxStep=2e-7`、CScript `Ts=5e-9`），不改求解器/步长，不启用 RPC；
  3. 手动开始仿真，在墙钟节点 0/15/30/60/120/300/600 s 记录界面可见的仿真时间/进度/步数/CPU/内存（若界面不显示则如实写“不可见”）；到 600 s 或用户不耐时手动停止；
  4. 记录是否出现警告/零交叉过多/步长过小提示（如有）。
- **预算/边界**：仅占用用户 GUI 时间 ≤10 min；不写仓库模型，不操作注册表/首选项；停止由用户手动完成，不由代理杀进程。
- **判据**：若得到 `t_sim(t_wall)` 斜率及停滞位置 → 量化成本与瓶颈区段；若界面无进度信息 → 记为无结论，转 P2。**任何 GUI 截图/日志只是诊断观察，不是验证波形。**

### P2（高优先级，最小真窗口实验）：真正设置 `SolverOpts.TimeSpan` 的受限局部窗口

- **目的**：验证 PLECS 4.7.5 是否接受 `SolverOpts.TimeSpan`；测量 0.2/0.5/1/5 ms 小窗口是否能在短预算内返回，从而得到“固定开销 + 每 tick 成本”的第一段真实数据；仅记录部分波形。
- **前置条件**：`127.0.0.1:1080` 在监听（只读 TCP 探测）；用户明确授权 `--allow-rpc --execute`；脚本使用唯一改名临时副本（v016 行为：顶层 `Name` 与文件名改为 `LLC16K_PMDOS_<run_id>`，`plecs.close` 只针对该唯一名）；运行前后核对源模型 SHA-256 不变；临时目录由脚本清理并记录清单。
- **顺序与预算**（每次单跑，前一次返回或明确失败后再决定是否继续；**不启用** `--allow-extended-sim-timeout`，总调用上限 4 次）：

| 步骤 | `--time-span` | 预期 tick 数（I） | 预期 MaxStep 下界步数（I） | `--plecs-timeout` | `--sim-rpc-timeout` | 备注 |
|---:|---:|---:|---:|---:|---:|---|
| 1 | `0.0002` s | 40,000 | 1,000 | 30 s | 50 s | 先做“TimeSpan 是否生效”的冒烟测试 |
| 2 | `0.0005` s | 100,000 | 2,500 | 30 s | 50 s | 仅当步骤 1 返回波形 |
| 3 | `0.001` s | 200,000 | 5,000 | 30 s | 50 s | 仅当步骤 2 返回波形 |
| 4 | `0.005` s | 1,000,000 | 25,000 | 30 s | 50 s | 仅当步骤 3 返回且用户同意；开始含驱动起点后 ≤1.78 ms，但母线仍未起坡 |

- **命令模板（仅在获得授权后由授权执行者运行；本文未运行）**：

```powershell
python scripts/run_plecs_llc_sim.py --allow-rpc --execute --time-span 0.0002 --plecs-timeout 30 --sim-rpc-timeout 50 --output artifacts/plecs_live/llc_sim_run_partial_v017_0p2ms.json
```

（后续步骤仅替换 `--time-span 0.0005|0.001|0.005` 与 `--output` 文件名。）

- **每步必须核查的审计点**：
  1. 运行 JSON 的 `planned_calls`/`execution.rpc_calls[1].params_summary` 中 `SolverOpts` 是否真的出现 `TimeSpan: 0.0002`（或对应值）——**不能再出现“记录写了 partial、实际没发 TimeSpan”**；
  2. 返回结果（若有）的 `Time` 轴是否只到 `0.0002 s`（等于请求值）且单调、有限；`Time`/`Values` 点数与输出采样设置一致；
  3. 若 PLECS 对 `TimeSpan` 报参数错误/忽略（例如实际仍按 0.475 s 或返回时间轴超出请求）→ 如实记录为“PLECS 4.7.5 不接受/忽略 `SolverOpts.TimeSpan`”的阴性结果，**不重试升级**；如确需短窗口，只能走 P3（临时副本改模型头 `TimeSpan`，需单独批准）；
  4. 任一步在 30 s 内超时 → 记录 fault `-34000` 与实际 elapsed，停止后续更长窗口；不再追加预算；
  5. 返回的波形只标注 `UNVERIFIED_LIVE_PARTIAL_WINDOW`（或等价明确状态），**不可**外推稳态、调压、SR 时序或硬件性能。
- **物理解释边界（I，源自 §3.3）**：步骤 1–3（0.2/0.5/1 ms）全部早于 `Pdel=3.222857 ms` 驱动使能，且早于 `Bus_Td=8.522857 ms` 母线起坡 → 预期观察到初始偏置/无门极驱动/母线 0 V 的静态或极弱瞬态，只用于确认“窗口真正生效 + 启动可步进 + 固定开销与 tick 成本量级”；步骤 4（5 ms）驱动使能最多 1.78 ms，母线仍为 0 V 斜坡前 → 仍远非 LLC 工作点或稳态。若目标是观察驱动初段，可在预算允许且前 4 步通过后另行批准 3.5 ms 或 4 ms（仍须标注部分窗口，不外推）。

### P3（研究性，需单独批准）：临时副本上的受控消融实验（仅定位成本，不验证模型）

- **原则**：绝不改源模型；每个变体在 `D:\Temp\19863\opencode\plecs_ablation_v017_*` 新建独立临时副本；记录源 SHA-256、变体 SHA-256、**逐行 unified diff（变更行号+原文+新文）**、变体目的与“语义已改变”声明；运行前设定短窗口（若 P2 证明 `SolverOpts.TimeSpan` 生效则用 0.2 ms 或适配的短窗口；否则副本头部改短 `TimeSpan`，diff 中体现）与 `Timeout ≤ 30 s`；结束后保留 diff/哈希文件（临时模型按清单清理）。所有结果标注 `EXPLORATORY_ONLY_NOT_MODEL_VALIDATION`。
- **建议的单变量消融**（一次只改一项）：
  - **A1（隔离 C 正文成本）**：仅把 `Startup_SR` 的 `UpdateFcn`/`OutputFcn` 替换为最小桩（如恒置 0 或常量输出；保留 `Ts=5e-9`、`NumDiscStates` 等其余设置与 `radau`/`MaxStep` 不变）。若耗时大幅下降 → C 正文每 tick 计算是主因；若几乎不变 → 固定任务调用/与连续求解器同步开销是主因（I）。
  - **A2（tick 数量缩放）**：保持 C 正文与电路，仅把 `T_tick` 从 `5e-9` 改为 `5e-8` 或 `5e-7`（10×/100× 变粗）。测耗时对 tick 数的斜率。**语义严重改变**：35–170 ns 的 `SR_off`/`SR_on`、150 ns 死区等无法在粗 tick 下表示，结果只能用于成本标定，绝不能当作原模型或改参模型的物理结果。
  - **A3（连续求解器/步长敏感性）**：保持 CScript 与电路，在短窗口（0.2 ms）上分别单独调整副本头部 `MaxStep`（如 `2e-6` 或 `2e-5`）与 `RelTol`（如 `1e-4`），测耗时变化。语义/精度已变，仅用于回答“Radau 步进是否占主导”；不作为收敛性证据。
- **审计输出**：每个变体一份 `ablation_record.json`（源/变体哈希、diff 摘要、窗口、`SolverOpts`、耗时、fault、结论归属）+ 清理清单；不改仓库内既有模型或 artifacts。

### P4（中期，需模型作者评审）：降阶/平均模型、控制器 C 独立测试与分块验证

- **目的**：在原模型全窗口计算可行性未解决前，用可审计的拆分/降阶路径获得部分物理洞察，同时避免把“降阶模型结果”冒充“LLC16K 原模型验证”。
- **做法**：
  1. **控制器/SR 逻辑独立测试**：将 `Startup_SR` 的 C 代码（Declarations/StartFcn/OutputFcn/UpdateFcn，哈希见 §3.2）在独立 C harness（仓库内新测试或脚本）中用合成输入序列编译运行，核对状态位、门极/SR 输出、故障锁存、延时计数（含 5 ns tick 语义）；这是软件逻辑测试，不是 PLECS 或硬件验证，也不能证明 C 代码在 PLECS 中的生成/执行行为。
  2. **分块验证**：在**新文件**中建立 (a) 仅功率级 + 固定预定义门极脉冲（不含 5 ns CScript 或使用粗采样）短窗模型，核对谐振腔/同步整流换流与能量关系；(b) 控制器+C 代码离线/数字侧验证（见 1）；(c) 在重叠的短时间窗（如驱动开始后的 3.3–5 ms）比较分块组合与 P2 得到的原模型部分波形（若存在），只比较实际重叠区间。
  3. **平均/降阶模型**：另建 FHA/状态空间平均或事件驱动开关模型（明确标注 `REDUCED_ORDER`、参数来源与适用范围），用于调压/趋势研究；其结论不得回填为 LLC16K 原模型结果。
- **验收**：只有模型作者评审通过、每个分块/降阶模型的适用范围与误差来源写清、与原模型的重叠区间对照有边界声明，才可赋予内部研究状态；硬件仍 `NOT_RELEASED`。

### P5（验收门槛，不是仿真实验）：何时才可称“收敛/物理验证”

在以下全部满足前，不得使用“收敛/精度已验证/物理验证通过”等表述：

1. **真实完整运行返回**：在获批预算内，原模型（或经明确批准的等价副本）按声明窗口返回 `Time`/`Values`；`Time` 轴覆盖声明的起止范围（如完整 0.475 s 的 0→0.475 s）、有限、单调，输出点数与 `OutputTimes` 设置一致；`status`/fault 记录无异常。
2. **数值收敛证据**：在改变 `MaxStep`（如减半至 `1e-7`）与收紧 `RelTol`（如 `1e-7`）的重复运行间，关键量（如输出电压纹波/RMS、谐振电流峰值/RMS、SR 导通时序、开关频率、损耗）差异落在预先声明的容差内；检查步长/容差敏感度、能量或功率平衡（输入功率 vs 输出功率+损耗）在声明容差内闭合；无异常代数环/过零超限/步长过小告警。
3. **物理合理性与模型作者评审**：启动顺序（UVLO、软启动、门极与 SR 时序、保护阈值）与 `Startup_SR` 行为设计一致；`Watch_step=0.471 s`、`Watch_steady=0.474 s`（模型自带观察窗）有足够开关周期且进入稳态/周期稳态；与解析/FHA 或台架数据在声明范围内可对照（若用台架数据，须走 L4 记录，不混层级）。
4. **状态用语边界**：即满足 1–3，也只可声明“该模型该窗口的 PLECS 仿真结果通过指定后检（`VERIFIED_LIVE` 限定范围）”；**部分窗口（0.2/0.5/1/5 ms）永远不满足稳态/调压/物理验证**；任何硬件放行仍为 `NOT_RELEASED`，需独立工程评审与低能量实验（AGENTS.md 第 1、4、5 节）。

---

## 6. 证据表（文件 / 字段或行 / 值 / 来源 / 类别）

| # | 文件 | 字段 / 行 | 值 | 类别 |
|---:|---|---|---|---|
| 1 | `artifacts/plecs_llc16k_structure.json` | `header.fields.Solver`；`header.field_lines.Solver=[8,8]`；源 `.plecs` 第 8 行 | `radau` | O |
| 2 | 同上 | `header.fields.TimeSpan`/`MaxStep`/`InitStep`/`FixedStep`/`ZCStepSize`/`RelTol`/`AbsTol`（第 6/9/10/11/13/14/15 行） | `0.475` / `2.0e-7` / `1` / `1e-3` / `1e-10` / `1e-6` / `-1` | O |
| 3 | 同上 | `header.fields.SyncFixedStepTasks`/`UseSingleCommonBaseRate`/`MaxConsecutiveZCs`/`TaskingMode`/`DiscretizationMethod`（第 17/18/23/201/215 行） | `2` / `2` / `1000` / `1` / `2` | O（语义 U） |
| 4 | 同上 | `header.fields.Timeout`（第 7 行） | `""` | O |
| 5 | 同上；`.plecs` 第 63 行 | `initialization.resolved_values.T_tick` | `5e-09` s | O |
| 6 | 同上；`.plecs` 第 50/51/141 行 | `f_min` / `f_max` / `fSeed`, `piSeed` | `114678.89908256881` / `155000.0` / `125000` | O |
| 7 | 同上；`.plecs` 第 49/68/69/86/83/87 行 | `t_dead` / `SR_on` / `SR_off` / `SR_blank` / `SR_min` / `SR_qual` | `1.5e-7` / `1.7e-7` / `3.5e-8` / `6.5e-7` / `4.75e-7` / `1.65` | O |
| 8 | 同上；`.plecs` 第 111/112/114/123/124/156 行 | `Bus_Tr` / `Bus_Td` / `Start_delay` / `Watch_steady` / `Watch_step` / `Pdel` | `0.09984` / `0.008522857142857143` / `0.0012` / `0.474` / `0.471` / `0.003222857142857143` s | O |
| 9 | 同上；`.plecs` 第 38/88/113/47/48 行 | `V_DC` / `Ctl` / `Vinitial` / `t_add` / `t_remove` | `48` / `0` / `0.0` / `1.0` / `2.0` | O |
| 10 | 同上；`schematic.components[31].script`；`.plecs` 第 977–1340 行 | `Startup_SR` 元数据 | `NumInputs=8`；`NumOutputs` 宽度和 48；`NumContStates=0`；`NumDiscStates=125`；`NumZCSignals=0`；`DirectFeedthrough=0`；`Ts=T_tick=5e-9`；130 参数 | O |
| 11 | 同上 `large_text_fields`；`.plecs` 第 1136–1317 / 1106–1131 行 | `UpdateFcn` / `OutputFcn` | 6,745 字符（sha256 `5d793663…`）/ 882 字符（sha256 `65f4159a…`）；C 正文本轮只读解码未编译 | O（成本影响为 I） |
| 12 | 同上 `model_summary` | 规模计数 | 组件 95、连接 70、参数 201、Probe 33、Scope 4、CScript 1、Terminal 3；Mosfet 8、MosfetWithDiode 2、Diode 2、Inductor 4、Capacitor 11、Transformer 1、VoltageSource 2、Resistor 16 | O |
| 13 | 同上 `schematic.connection_summary` | 连接类型/端点 | Signal 42、Wire 28；有向端点 114；悬空引用 0 | O |
| 14 | 同上 `model_summary.transformers[0]` | `T1` | `n=[1,0.44499310060260033,0.44625133514899695]`（算术求值），`Lm="inf"` | O（派生为算术） |
| 15 | 同上 `model_summary`（无状态维数字段）；`sibling_files.recognized_references["engine.json"]` | 连续状态维数；`engine.json.count=2018726` | 维数不在 JSON 中（U）；`count` 含义未验证（U），不用于计算 | U |
| 16 | 源 `.plecs` 第 1048/1049/1089/1107/1114/1137/1139/1246/1267/1272 行 | CScript 代码行 | 锁存注释；`#define P(i) ParamRealData(i,0)`；`F=FMX`；母线斜坡输出；`t_add/t_remove` 门控；`t>=Watch_steady`/`Watch_step` 观测窗；`TPI` 对 `Start_delay`；`t<Pdel` 相位冻结；驱动含 `t>=Pdel` | O（索引对应为 I） |
| 17 | `artifacts/plecs_live/llc_sim_run_v015.json` | `execution.rpc_calls[1]`（`plecs.simulate`）；`params_summary`；`elapsed_s=76.067`；`fault_code=-34000` | `Timeout=75.0`、`OutputTimes` 1001 点 0..0.475、`specified`、无 `TimeSpan`；fault 文本 “exceeded maximum runtime of 75 seconds.”；`result_received=false` | O |
| 18 | `artifacts/plecs_live/llc_sim_run_partial_v015.json` | `simulation_window`（`time_span_s=0.005`,`source=cli_override`,`output_times_points=2501`）vs `execution.rpc_calls[1].params_summary[1].SolverOpts` | 记录窗口 5 ms，但实际 `SolverOpts={"Timeout":45.0,"OutputTimes":"<2501 … 0.0..0.005 s>","OutputTimesOption":"specified"}`，**无 `TimeSpan`**；`elapsed_s=45.74`；fault `-34000` 45 s；`result_received=false` | O |
| 19 | `artifacts/plecs_live/llc_sim_run_long_v016.json` | `simulation_window`；`execution.rpc_calls[1]` | `source=model_header`,`time_span_s=0.475`,`output_times_points=1001`；`SolverOpts Timeout=600.0`、`OutputTimes` 1001 点 0..0.475、无 `TimeSpan`；`elapsed_s=601.128`；`wall_elapsed_s=602.175`；fault `-34000` 600 s；`result_received=false`；`source_sha256_after=8b416f4b…` | O |
| 20 | `docs/research/plecs_llc_long_attempt_v016.md` | 第 38 行（及第 5–9、32 行） | 明确 v015 未发 `TimeSpan`；v016 仅显式 `--time-span` 时补发且“仍需实测验证 PLECS 4.7.5 是否接受该选项”；600 s 尝试无波形 | O |
| 21 | `scripts/run_plecs_llc_sim.py` | 第 387–406 行 `build_simulate_options`；第 1984 行 CLI `--time-span` | 仅 `time_span_s is not None` 时加入 `SolverOpts["TimeSpan"]`；默认不加（保持 v015 形状） | O |
| 22 | 源模型（本轮只读复核） | `Get-FileHash` / 文件属性 | 100,882 字节；SHA-256 `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`；mtime `2026-12-23T08:27:39.996734Z`；与结构 JSON `source` 一致 | O |
| 23 | 本文 §4.1–4.2 | 算术公式与表格 | 2.375M 步下界、95M tick、40× 比值、周期数、`B/N_tick`、条件成本情景 | I（输入为 O；结果未仿真验证） |

---

## 7. 用户批准清单（逐项勾选后才可执行对应动作）

- [ ] **已确认本文只读**：未执行新仿真、未调用 RPC、未启动/操作 PLECS、未修改源模型/脚本/注册表/首选项；源模型 SHA-256 仍为 `8b416f4b…e78b7`。
- [ ] **批准 P1（GUI 手动）**：用户自行复制模型到 `D:\Temp\19863\opencode\plecs_gui_v017\` 并在 PLECS 4.7.5 GUI 中手动运行，记录 0/15/30/60/120/300/600 s 可见进度/仿真时间/警告；不保存源模型；代理不操作 GUI/RPC/进程。
- [ ] **批准 P2（有界 RPC，真正 `TimeSpan`）**：明确授权 `--allow-rpc --execute`，最多 4 次串行调用：`--time-span` 依次 `0.0002`→`0.0005`→`0.001`→`0.005` s；每次 `--plecs-timeout 30`、`--sim-rpc-timeout 50`、不启用 `--allow-extended-sim-timeout`；输出写入 `artifacts/plecs_live/llc_sim_run_partial_v017_*.json`；运行前确认 1080 端口监听且无其他冲突；接受“部分窗口、不外推稳态、返回仅标 UNVERIFIED_LIVE_PARTIAL_WINDOW”；任一超时/`TimeSpan` 被拒即停止追加。
- [ ] **批准 P3（临时副本消融）**：另行批准后可创建临时副本并修改 `UpdateFcn`/`OutputFcn`（A1）、`T_tick`（A2）、`MaxStep`/`RelTol`（A3）；接受所有结果为 `EXPLORATORY_ONLY_NOT_MODEL_VALIDATION`（不得当作原模型验证），要求保存源/变体 SHA-256、unified diff、运行参数、清理清单；不修改源模型目录。
- [ ] **批准 P4（降阶/分块）**：另行批准新增降阶/平均/分块模型与独立 C 测试文件；由模型作者评审适用范围与差异；与 LLC16K 原模型严格分层命名。
- [ ] **接受 P5 门槛**：在 P5 全部门槛满足前不声称“收敛/物理验证”；任何部分窗口结果不得外推；硬件保持 `NOT_RELEASED`。
- [ ] **禁止项确认**：不修改 `LLC16K.plecs` 及同目录文件、不写注册表/PLECS 首选项、不启动/杀死 PLECS 进程、不进行无界或重复加超时的运行、不将临时波形/副本提交入库（仅保留紧凑 JSON/MD/CSV 摘要与哈希清理清单）。

---

## 8. 限制与未验证项（U）

1. **未执行任何新仿真**；本文所有耗时/吞吐结论均为基于静态文本与既有失败记录的条件推断（I），无本轮实测波形或进度。
2. **连续状态空间维数未知**：结构 JSON 无该字段；未运行 PLECS，也未从拓扑手工推算独立状态数（避免编造）。
3. **PLECS 4.7.5 内部调度语义未知**：`Ts=5 ns` 离散任务是否强制连续求解器每 tick 对齐、`SyncFixedStepTasks=2`/`UseSingleCommonBaseRate=2`/`InitStep=1`/`DiscretizationMethod=2` 等枚举的确切含义未在本机核实；4.7.5 是否接受并遵守 `SolverOpts.TimeSpan` 未实测。
4. **CScript C 代码未编译/未执行**：仅只读文本审阅与哈希核对；`P(i)` 索引对应按参数名单顺序推断（130 项一致）。成本归因（C 正文 vs 任务同步 vs Radau）需 P1–P3 实测区分。
5. **先前失败的进度未知**：三次超时均未返回 `Time`/`Values` 或进度，无法判断实际完成比例；不能把 600 s 失败解释为“接近完成”或“永远不可完成”。
6. **条件耗时情景不是预测**：§4.2 的 10–100 µs/tick 情景仅用于说明量级与实验预算设计；固定开销（加载/代码生成/初始化）未知，小窗口线性缩放假设未验证。
7. **`engine.json.count=2018726` 含义未验证**（v013 已注明），本文未用于任何计算或状态数推断。
8. **硬件与物理结论缺失**：无任何波形、收敛、损耗、热、绝缘或稳压/瞬态结论；硬件 `NOT_RELEASED`。

---

## 9. 复现本文数字的只读核对命令（本轮已执行；不写模型/不调用 RPC）

```powershell
# 源模型只读哈希/大小/时间（未修改）
$p = 'C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs'
(Get-Item $p) | Select-Object Length, LastWriteTimeUtc
(Get-FileHash -Algorithm SHA256 $p).Hash

# 既有运行记录中的 SolverOpts 键检查（只读）
# 见 artifacts/plecs_live/llc_sim_run_v015.json、llc_sim_run_partial_v015.json、llc_sim_run_long_v016.json
#   execution.rpc_calls[1].params_summary[1].SolverOpts 的键均为
#   Timeout / OutputTimes / OutputTimesOption（无 TimeSpan）

# 算术复核（Python，只做整数/浮点运算，不调用 PLECS）
#   0.475/2e-7 = 2375000；0.475/5e-9 = 95000000；比值 40
#   0.475*125000 = 59375；600/95000000 = 6.316e-6 s
```

---

## 10. 参考文档（仓库内）

- `docs/research/plecs_llc16k_structure_v013.md`（只读结构与参数提取，v013）
- `docs/research/plecs_llc_long_attempt_v016.md`（600 s 有界长预算尝试与脚本修订，v016）
- `artifacts/plecs_live/llc_sim_plan_v015.json`（干跑计划；`status=BLOCKED`, `block_code=BLOCKED_DRY_RUN`, `live_simulation_executed=false`）
- `AGENTS.md` 第 4 节 V0.1.5/V0.1.6 条目（第 45 行）
