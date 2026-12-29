# LLC16K 0.2 ms 局部窗口 53 列 `signal_1..signal_53` 真实信号映射（V0.1.8，只读离线）

日期：2026-12-29T05:25:22+00:00　schema：`plecs_signal_mapping_v018`　状态：`MAPPED_ALL_COLUMNS_READ_ONLY_OFFLINE`　硬件：`NOT_RELEASED`

> 范围声明：本轮仅只读解析源模型文本、V0.1.3 结构 JSON 与 V0.1.7 已记录的 CSV/summary/run JSON；**未调用 RPC、未启动/操作/关闭/查询 PLECS、未修改模型/注册表/首选项、未杀进程、未改旧 artifacts**。V0.1.7 部分窗口结果仍为 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM` / `PARTIAL_WINDOW_SIMULATION_UNVERIFIED`，不新增收敛、稳态、能量、精度或物理验证声明。

## 0. 结论

1. **53/53 列均已由模型结构唯一映射，未知列 0。** 53 列来自 3 个模型 Output 端口按 Output `Index` 1→3 顺序拼接：`Out`（`Measurements`，12 路 probe）+ `Logic`（`Startup_SR` 的 34 路 logic 向量）+ `Thermal`（`ThermalInputs`，7 路 probe），12+34+7=53，与 V0.1.7 CSV 的 53 个信号列一致。
2. **其中 7 列（signal_17, signal_19, signal_34, signal_38, signal_40, signal_43, signal_45）获得精确数值交叉确认**：模型初值/首 tick 算术预测与 V0.1.7 summary 全精度值逐位一致（CSV 9 位有效数字舍入后一致），包括 `signal_17` 首 tick 频率 `F/1e5=2.0736386837142513`（由 Ctl=0 首 tick 公式复算得到完全相同数值，差值 0.0）。
3. **其余 46 列为结构性映射且与全零观测一致**（`STRUCTURAL_ORDER_ZERO_CONSISTENT`）：在这 0–0.2 ms 冷启动窗口内，驱动被禁止（`t<Pdel=3.222857 ms`）、母线斜坡为 0（`t<Bus_Td=8.522857 ms`），全部 12 路电气 probe、7 路热输入 probe 与 27 路 logic lane 恒为 0 与模型一致；但相同零值不能凭数值区分各列，其确定性来自与 7 个已数值确认列相同的排序规则（Output Index 拼接、Probe 条目顺序、OutputFcn lane 索引）。
4. **无任何猜测填表**：每一列的模型行号、表达式/probe 条目、输出端口、连接、置信度和证据均在 JSON 与下表列出；如模型结构未来变化导致无法唯一映射，脚本报错退出而不产出猜测映射。

## 1. 只读来源与完整性

| 来源 | 路径 | 大小 (B) | SHA-256 | 说明 |
|---|---|---:|---|---|
| `model` | `C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs` | 100882 | `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7` | 与 V0.1.7 记录源模型哈希一致=True；mtime_utc=2026-12-23T08:27:39+00:00 |
| `structure_json` | `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_llc16k_structure.json` | 157822 | `19dae52500ddd0ceee3417030e7114410bb4f9acf85fe836480efa7e290e3b16` | schema=plecs_llc16k_structure_v013；交叉核对 ok=True |
| `waveform_csv_v017` | `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_live\llc16k_waveforms_local_v017.csv` | 139849 | `6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246` | 与 V0.1.7 记录哈希一致=True；1001 行 × 54 列 |
| `summary_v017` | `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_live\llc_sim_local_summary_v017.json` | 33813 | `d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167` | status=UNVERIFIED_LIVE_PARTIAL_WAVEFORM；window=PARTIAL_WINDOW_SIMULATION_UNVERIFIED；CSV/summary 统计交叉核对 212 项，最大相对差 3.08980123215586e-09 |
| `run_v017` | `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_live\llc_sim_run_local_v017.json` | 84837 | `5781b253059459743684ec1f6535b5930b9f3310c3a96999ca3170a51a09abc2` | run_id=20261229T021928Z_3032a0；status=UNVERIFIED；live=True；physical=UNVERIFIED |

### 1.1 结构 JSON 的缺口与本轮只读补全

V0.1.3 `plecs_llc16k_structure.json` 已包含 95 个组件、70 条连接、3 个 Terminal、PlecsProbe 的 `Probe` 条目、Scope 轴信息和 Output 组件参数；但它把 CScript 的 5 个大文本字段（`Parameters`、`Declarations`、`StartFcn`、`OutputFcn`、`UpdateFcn`）只保存为字符数/SHA-256/预览，**没有 `OutputSignal(7,k)` 的 34 路表达式和 C 代码**。本轮从 `.plecs` 文本只读解码这 5 个字段，并与结构 JSON 的字符数/SHA-256 逐一核对一致：

| 字段 | 字符数 (raw / JSON) | SHA-256 一致 | 用途 |
|---|---:|---|---|
| `Parameters` | 866 / 866 | True | 130 个参数名顺序（P(i) 索引核对） |
| `Declarations` | 810 / 810 | True | 宏定义 IN/S/P、状态别名 |
| `StartFcn` | 508 / 508 | True | 初值（REF=STARTV、F=FMX、S(72)=P(85)、S(73/77/82)=999） |
| `OutputFcn` | 882 / 882 | True | OutputSignal(port,index) 表达式与 34 路 Logic 向量顺序 |
| `UpdateFcn` | 6745 / 6745 | True | 首 tick 状态更新与 7 列数值推导来源 |

结构 JSON 交叉核对还确认：源模型 SHA-256/大小一致、Terminals 一致、组件数 95、连接数 70、9 个 PlecsProbe 的 33 条 probe 条目逐项一致、3 个 Output 组件参数一致、CScript `parameter_names` 与 `num_outputs` 一致、InitializationCommands 167 个赋值数值全部一致。

## 2. 模型输出接口解析（为什么是 53 列）

- 顶层 Header 中 3 个 `Terminal { Type Output; Index "1"｜"2"｜"3" }`（源文件行 221–232），与 Schematic 中 3 个 `Type Output` 组件按 `Index` 对应：

| Output Index | 组件（源行） | 入线连接（源行） | 来源 | 来源端口 → columns | 宽度 |
|---:|---|---|---|---|---:|
| 1 | `Out`（939–957） | Measurements[1]（3575–3581） | PlecsProbe `Measurements` | 1 → 1–12 | 12 |
| 2 | `Logic`（958–976） | Startup_SR[9]（3638–3644） | CScript `Startup_SR`（CScript 源端子 9，OutputFcn port 7，NumOutputs=[1, 1, 1, 1, 1, 1, 1, 34, 1, 1, 1, 1, 1, 1, 1]） | 7 → 13–46 | 34 |
| 3 | `Thermal`（2490–2508） | ThermalInputs[1]（3059–3065） | PlecsProbe `ThermalInputs` | 1 → 47–53 | 7 |

- `Out` ← `Measurements`（PlecsProbe，源行 870–938）：12 个 `Probe { Component, Path, Signals }` 条目按出现顺序各输出 1 个标量，共 12 列。
- `Logic` ← `Startup_SR`（CScript，源行 977–1340）端子 9：`NumOutputs = [1 1 1 1 1 1 1 34 1 1 1 1 1 1 1]`（源行 997），宽度和 48；Schematic 中以 `Startup_SR` 为源使用的端子升序为 `[2..16]`（15 个）与 15 个 OutputFcn 端口一一对应，端子 9 是第 8 个 → 0 基 port 7 → 宽度 34（`OutputSignal(7,0..33)`，源行 1117–1128）。该端口是唯一 34 宽输出，正好与 `Logic` 的 34 列吻合。
- `Thermal` ← `ThermalInputs`（PlecsProbe，源行 2446–2489）：7 个 probe 条目按顺序输出，共 7 列。
- **12 + 34 + 7 = 53**，与 V0.1.7 CSV 的 `signal_1..signal_53` 列数完全一致（见 `waveform_v017_analysis`）。
- 4 个 `Scope`（`Scope` 1474–1581、`Tank` 1601–1708、`Rectifier` 1751–1858、`Gates` 1901–2008）是 GUI 示波器，不出现在 `plecs.simulate(OutputFormat=Plain)` 的 `Values` 输出列中；本轮列出的 53 列全部来自 3 个 Output 端口。

`Startup_SR` Schematic 源端子 → OutputFcn port 对应（用于确认端子 9 = port 7 = 34 宽）：

| 源端子 | OutputFcn port | 宽度 | 连接去向（Schematic 目标） | 模型输出组件 | lane 表达式（前几路） |
|---:|---:|---:|---|---|---|
| 2 | 0 | 1 | to_GH | — | `S(16)` |
| 3 | 1 | 1 | to_GL | — | `S(17)` |
| 4 | 2 | 1 | to_GA | — | `S(20)` |
| 5 | 3 | 1 | to_GB | — | `S(28)` |
| 6 | 4 | 1 | to_ADD | — | `(CurrentTime>=P(9)&&CurrentTime<P(10))?1:0` |
| 7 | 5 | 1 | to_PFM | — | `F/1e5` |
| 8 | 6 | 1 | to_Trip | — | `LOCK` |
| 9 | 7 | 34 | Logic | Logic | `S(16)`, `S(17)`, `S(20)`, `S(28)`, `... (34 lanes total)` |
| 10 | 8 | 1 | to_BUS | — | `P(56)+(VIN-P(56))*lim((CurrentTime-P(55))/P(54),0.,1.)` |
| 11 | 9 | 1 | to_PGA | — | `S(20)&&!S(67)` |
| 12 | 10 | 1 | to_PGB | — | `S(28)&&!S(68)` |
| 13 | 11 | 1 | to_EF | — | `(!LOCK||(LOCK!=8&&LOCK!=10&&(S(47)==0||CurrentTime-S(47)<135.e-6)))?1:0` |
| 14 | 12 | 1 | to_EN30 | — | `S(93)` |
| 15 | 13 | 1 | to_SLEW | — | `S(97)` |
| 16 | 14 | 1 | to_DUMP | — | `S(96)` |

### 2.1 `Startup_SR` OutputFcn port 7 的 34 路 lane 顺序

按 `OutputFcn`（源行 1106–1131）中 `OutputSignal(7,k)` 的 k 顺序展开（其中 k=10..20 由 `for(int i=0;i<11;i++) ... S(38+i)`，k=21..33 由 `for(int j=0;j<13;j++) ... S(73+j)`）：

```text
k= 0  col=13  S(16)         gh_high_side_gate_drive_state
k= 1  col=14  S(17)         gl_low_side_gate_drive_state
k= 2  col=15  S(20)         sr_a_drive_state
k= 3  col=16  S(28)         sr_b_drive_state
k= 4  col=17  F/1e5         switching_frequency_f_over_100khz
k= 5  col=18  LOCK          fault_latch_code
k= 6  col=19  REF           voltage_reference
k= 7  col=20  HOLD          hold_alias_of_vdet
k= 8  col=21  CUT           cut_flag
k= 9  col=22  SKIP          oc_skip_flag
k=10  col=23  S(38)         peak_abs_resonant_current
k=11  col=24  S(39)         time_of_peak_abs_resonant_current
k=12  col=25  S(40)         max_output_voltage
k=13  col=26  S(41)         time_of_max_output_voltage
k=14  col=27  S(42)         telemetry_s42_max_neg_min_in2_in3
k=15  col=28  S(43)         telemetry_s43_max_in2_in3
k=16  col=29  S(44)         telemetry_s44_gate_overlap_tick_counter
k=17  col=30  S(45)         min_output_voltage
k=18  col=31  S(46)         max_vdet
k=19  col=32  S(47)         lock_timestamp
k=20  col=33  S(48)         overcurrent_trip_timestamp
k=21  col=34  S(73)         min_output_voltage_after_watch_steady
k=22  col=35  S(74)         max_output_voltage_after_watch_steady
k=23  col=36  S(75)         max_vds_a
k=24  col=37  S(76)         max_vds_b
k=25  col=38  S(77)         min_load_scaled_after_watch_step
k=26  col=39  S(78)         max_load_scaled_after_watch_step
k=27  col=40  S(79)         copy_of_s72_period_state
k=28  col=41  S(80)         copy_of_s67_sr_a_reduced_drive_latch
k=29  col=42  S(81)         copy_of_s68_sr_b_reduced_drive_latch
k=30  col=43  S(82)         min_vds_ab
k=31  col=44  S(83)         adc_measurement_state
k=32  col=45  S(84)         not_locked_flag
k=33  col=46  S(85)         copy_of_s50_vdet
```

各 lane 的 C 语义/行号引用见 JSON `columns[].c_evidence` 与下表；标注仅在表达式逐字匹配时套用，模型变化不会继承旧标注。

## 3. 53 列映射表（完整）

| Col | CSV header | Output (Index) | Source | Signal / lane | Confidence | Key evidence |
|---:|---|---|---|---|---|---|
| 1 | signal_1 | Out (1) | PlecsProbe Measurements #1 | `Lr.Inductor current` | STRUCTURAL (zero-consistent) | probe line 878; conn line 3575; observed constant_zero |
| 2 | signal_2 | Out (1) | PlecsProbe Measurements #2 | `Lm.Inductor current` | STRUCTURAL (zero-consistent) | probe line 883; conn line 3575; observed constant_zero |
| 3 | signal_3 | Out (1) | PlecsProbe Measurements #3 | `Bleed.Resistor voltage` | STRUCTURAL (zero-consistent) | probe line 888; conn line 3575; observed constant_zero |
| 4 | signal_4 | Out (1) | PlecsProbe Measurements #4 | `Cr.Capacitor voltage` | STRUCTURAL (zero-consistent) | probe line 893; conn line 3575; observed constant_zero |
| 5 | signal_5 | Out (1) | PlecsProbe Measurements #5 | `QL.Device voltage` | STRUCTURAL (zero-consistent) | probe line 898; conn line 3575; observed constant_zero |
| 6 | signal_6 | Out (1) | PlecsProbe Measurements #6 | `Lm.Inductor voltage` | STRUCTURAL (zero-consistent) | probe line 903; conn line 3575; observed constant_zero |
| 7 | signal_7 | Out (1) | PlecsProbe Measurements #7 | `RwA.Resistor current` | STRUCTURAL (zero-consistent) | probe line 908; conn line 3575; observed constant_zero |
| 8 | signal_8 | Out (1) | PlecsProbe Measurements #8 | `RwB.Resistor current` | STRUCTURAL (zero-consistent) | probe line 913; conn line 3575; observed constant_zero |
| 9 | signal_9 | Out (1) | PlecsProbe Measurements #9 | `V_dc.Source current` | STRUCTURAL (zero-consistent) | probe line 918; conn line 3575; observed constant_zero |
| 10 | signal_10 | Out (1) | PlecsProbe Measurements #10 | `SR_A.MOSFET voltage` | STRUCTURAL (zero-consistent) | probe line 923; conn line 3575; observed constant_zero |
| 11 | signal_11 | Out (1) | PlecsProbe Measurements #11 | `SR_B.MOSFET voltage` | STRUCTURAL (zero-consistent) | probe line 928; conn line 3575; observed constant_zero |
| 12 | signal_12 | Out (1) | PlecsProbe Measurements #12 | `Step_R.Resistor current` | STRUCTURAL (zero-consistent) | probe line 933; conn line 3575; observed constant_zero |
| 13 | signal_13 | Logic (2) | CScript Startup_SR out[7][0] | `S(16)` — gh_high_side_gate_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,0; term 9; observed constant_zero |
| 14 | signal_14 | Logic (2) | CScript Startup_SR out[7][1] | `S(17)` — gl_low_side_gate_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,1; term 9; observed constant_zero |
| 15 | signal_15 | Logic (2) | CScript Startup_SR out[7][2] | `S(20)` — sr_a_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,2; term 9; observed constant_zero |
| 16 | signal_16 | Logic (2) | CScript Startup_SR out[7][3] | `S(28)` — sr_b_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,3; term 9; observed constant_zero |
| 17 | signal_17 | Logic (2) | CScript Startup_SR out[7][4] | `F/1e5` — switching_frequency_f_over_100khz | CONFIRMED (structure+value) | OutputFcn 7,4; term 9; observed single_step_at_index_1; exact value match |
| 18 | signal_18 | Logic (2) | CScript Startup_SR out[7][5] | `LOCK` — fault_latch_code | STRUCTURAL (zero-consistent) | OutputFcn 7,5; term 9; observed constant_zero |
| 19 | signal_19 | Logic (2) | CScript Startup_SR out[7][6] | `REF` — voltage_reference | CONFIRMED (structure+value) | OutputFcn 7,6; term 9; observed single_step_at_index_1; exact value match |
| 20 | signal_20 | Logic (2) | CScript Startup_SR out[7][7] | `HOLD` — hold_alias_of_vdet | STRUCTURAL (zero-consistent) | OutputFcn 7,7; term 9; observed constant_zero |
| 21 | signal_21 | Logic (2) | CScript Startup_SR out[7][8] | `CUT` — cut_flag | STRUCTURAL (zero-consistent) | OutputFcn 7,8; term 9; observed constant_zero |
| 22 | signal_22 | Logic (2) | CScript Startup_SR out[7][9] | `SKIP` — oc_skip_flag | STRUCTURAL (zero-consistent) | OutputFcn 7,9; term 9; observed constant_zero |
| 23 | signal_23 | Logic (2) | CScript Startup_SR out[7][10] | `S(38)` — peak_abs_resonant_current | STRUCTURAL (zero-consistent) | OutputFcn 7,10; term 9; observed constant_zero |
| 24 | signal_24 | Logic (2) | CScript Startup_SR out[7][11] | `S(39)` — time_of_peak_abs_resonant_current | STRUCTURAL (zero-consistent) | OutputFcn 7,11; term 9; observed constant_zero |
| 25 | signal_25 | Logic (2) | CScript Startup_SR out[7][12] | `S(40)` — max_output_voltage | STRUCTURAL (zero-consistent) | OutputFcn 7,12; term 9; observed constant_zero |
| 26 | signal_26 | Logic (2) | CScript Startup_SR out[7][13] | `S(41)` — time_of_max_output_voltage | STRUCTURAL (zero-consistent) | OutputFcn 7,13; term 9; observed constant_zero |
| 27 | signal_27 | Logic (2) | CScript Startup_SR out[7][14] | `S(42)` — telemetry_s42_max_neg_min_in2_in3 | STRUCTURAL (zero-consistent) | OutputFcn 7,14; term 9; observed constant_zero |
| 28 | signal_28 | Logic (2) | CScript Startup_SR out[7][15] | `S(43)` — telemetry_s43_max_in2_in3 | STRUCTURAL (zero-consistent) | OutputFcn 7,15; term 9; observed constant_zero |
| 29 | signal_29 | Logic (2) | CScript Startup_SR out[7][16] | `S(44)` — telemetry_s44_gate_overlap_tick_counter | STRUCTURAL (zero-consistent) | OutputFcn 7,16; term 9; observed constant_zero |
| 30 | signal_30 | Logic (2) | CScript Startup_SR out[7][17] | `S(45)` — min_output_voltage | STRUCTURAL (zero-consistent) | OutputFcn 7,17; term 9; observed constant_zero |
| 31 | signal_31 | Logic (2) | CScript Startup_SR out[7][18] | `S(46)` — max_vdet | STRUCTURAL (zero-consistent) | OutputFcn 7,18; term 9; observed constant_zero |
| 32 | signal_32 | Logic (2) | CScript Startup_SR out[7][19] | `S(47)` — lock_timestamp | STRUCTURAL (zero-consistent) | OutputFcn 7,19; term 9; observed constant_zero |
| 33 | signal_33 | Logic (2) | CScript Startup_SR out[7][20] | `S(48)` — overcurrent_trip_timestamp | STRUCTURAL (zero-consistent) | OutputFcn 7,20; term 9; observed constant_zero |
| 34 | signal_34 | Logic (2) | CScript Startup_SR out[7][21] | `S(73)` — min_output_voltage_after_watch_steady | CONFIRMED (structure+value) | OutputFcn 7,21; term 9; observed constant_nonzero; exact value match |
| 35 | signal_35 | Logic (2) | CScript Startup_SR out[7][22] | `S(74)` — max_output_voltage_after_watch_steady | STRUCTURAL (zero-consistent) | OutputFcn 7,22; term 9; observed constant_zero |
| 36 | signal_36 | Logic (2) | CScript Startup_SR out[7][23] | `S(75)` — max_vds_a | STRUCTURAL (zero-consistent) | OutputFcn 7,23; term 9; observed constant_zero |
| 37 | signal_37 | Logic (2) | CScript Startup_SR out[7][24] | `S(76)` — max_vds_b | STRUCTURAL (zero-consistent) | OutputFcn 7,24; term 9; observed constant_zero |
| 38 | signal_38 | Logic (2) | CScript Startup_SR out[7][25] | `S(77)` — min_load_scaled_after_watch_step | CONFIRMED (structure+value) | OutputFcn 7,25; term 9; observed constant_nonzero; exact value match |
| 39 | signal_39 | Logic (2) | CScript Startup_SR out[7][26] | `S(78)` — max_load_scaled_after_watch_step | STRUCTURAL (zero-consistent) | OutputFcn 7,26; term 9; observed constant_zero |
| 40 | signal_40 | Logic (2) | CScript Startup_SR out[7][27] | `S(79)` — copy_of_s72_period_state | CONFIRMED (structure+value) | OutputFcn 7,27; term 9; observed single_step_at_index_1; exact value match |
| 41 | signal_41 | Logic (2) | CScript Startup_SR out[7][28] | `S(80)` — copy_of_s67_sr_a_reduced_drive_latch | STRUCTURAL (zero-consistent) | OutputFcn 7,28; term 9; observed constant_zero |
| 42 | signal_42 | Logic (2) | CScript Startup_SR out[7][29] | `S(81)` — copy_of_s68_sr_b_reduced_drive_latch | STRUCTURAL (zero-consistent) | OutputFcn 7,29; term 9; observed constant_zero |
| 43 | signal_43 | Logic (2) | CScript Startup_SR out[7][30] | `S(82)` — min_vds_ab | CONFIRMED (structure+value) | OutputFcn 7,30; term 9; observed single_step_at_index_1; exact value match |
| 44 | signal_44 | Logic (2) | CScript Startup_SR out[7][31] | `S(83)` — adc_measurement_state | STRUCTURAL (zero-consistent) | OutputFcn 7,31; term 9; observed constant_zero |
| 45 | signal_45 | Logic (2) | CScript Startup_SR out[7][32] | `S(84)` — not_locked_flag | CONFIRMED (structure+value) | OutputFcn 7,32; term 9; observed single_step_at_index_1; exact value match |
| 46 | signal_46 | Logic (2) | CScript Startup_SR out[7][33] | `S(85)` — copy_of_s50_vdet | STRUCTURAL (zero-consistent) | OutputFcn 7,33; term 9; observed constant_zero |
| 47 | signal_47 | Thermal (3) | PlecsProbe ThermalInputs #1 | `R_in.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2454; conn line 3059; observed constant_zero |
| 48 | signal_48 | Thermal (3) | PlecsProbe ThermalInputs #2 | `Cin_bus.Capacitor voltage` | STRUCTURAL (zero-consistent) | probe line 2459; conn line 3059; observed constant_zero |
| 49 | signal_49 | Thermal (3) | PlecsProbe ThermalInputs #3 | `R_ESR.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2464; conn line 3059; observed constant_zero |
| 50 | signal_50 | Thermal (3) | PlecsProbe ThermalInputs #4 | `R106_ESR.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2469; conn line 3059; observed constant_zero |
| 51 | signal_51 | Thermal (3) | PlecsProbe ThermalInputs #5 | `Cdamp.Capacitor voltage` | STRUCTURAL (zero-consistent) | probe line 2474; conn line 3059; observed constant_zero |
| 52 | signal_52 | Thermal (3) | PlecsProbe ThermalInputs #6 | `Load.Resistor voltage` | STRUCTURAL (zero-consistent) | probe line 2479; conn line 3059; observed constant_zero |
| 53 | signal_53 | Thermal (3) | PlecsProbe ThermalInputs #7 | `Load.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2484; conn line 3059; observed constant_zero |

列说明：`OutputFcn a,b` 指 `OutputSignal(a,b)`；`term` 指 Schematic 中 `Startup_SR` 的源端子号；PlecsProbe 的源行为 `Probe {` 块起始行。

## 4. 数值核对：7 个可区分列与模型首 tick 精确一致

推导方法（纯算术复现模型 C 代码，不是新仿真）：0–0.2 ms 窗口内 `t < Bus_Td=8.522857 ms`，母线斜坡 `OutputSignal(8,0)=0`（源行 1107），且 `t < Pdel=3.222857 ms` 时 `UpdateFcn` 强制 `PH=.5, AGE=0`、`drive=0`（源行 1267、1272），因此窗口内全部 `IN()` 为 0；`t=0` 输出为 StartFcn 初值，首个 5 ns tick 后的值在整个 0.2 ms 内保持不变。`F/1e5` 的首 tick 复算：ss=1.2，irt=2.5/Rt_min=0.001388888888888889，`F = F_scale*0.5/(6e-9/(irt+max(0,0.00181-ss/SSslow))+150e-9) = 207363.86837142514 Hz`，`F/1e5 = 2.0736386837142513`（与 summary 完全相等，差值 0.0；CSV `.9g` 为 `2.07363868`）。

- 首 tick 时间 `t=T_tick=5e-09 s`；中间量：`ss=1.2`，`irt=0.001388888888888889`，`F_raw=207363.86837142514 Hz`，`F_post=207363.86837142514 Hz`，`F_start=155000.0 Hz`。
- 绑定的 `P(i)` 索引核对（来自 CScript `Parameters` 名单，源行 1027）：P(4)=f_max=155000，P(6)=I_trip=8.903380526213448，P(54)=Bus_Tr=0.09984，P(55)=Bus_Td=0.008522857142857143，P(56)=Vinitial=0，P(66)=Watch_steady=0.474，P(67)=Watch_step=0.471，P(85)=Rmx=323，P(87)=BMhi=350000，P(89)=Pdel=0.003222857142857143，P(113)=R_o=1.425。

| Col | CSV | lane | 期望形态 | 期望 start → post | CSV (9g) start / second / last | Summary 全精度 start / end | CSV 匹配 | Summary 匹配 |
|---:|---|---|---|---|---|---|---|---|
| 17 | signal_17 | `F/1e5` (k=4) | single_step_at_index_1 | 1.55 → 2.0736386837142513 | 1.55 / 2.07363868 / 2.07363868 | 1.55 / 2.0736386837142513 | YES | YES |
| 19 | signal_19 | `REF` (k=6) | single_step_at_index_1 | 0 → 12.109182537414966 | 0 / 12.1091825 / 12.1091825 | 0 / 12.109182537414966 | YES | YES |
| 34 | signal_34 | `S(73)` (k=21) | constant_nonzero | 999 → 999 | 999 / 999 / 999 | 999 / 999 | YES | YES |
| 38 | signal_38 | `S(77)` (k=25) | constant_nonzero | 999 → 999 | 999 / 999 / 999 | 999 / 999 | YES | YES |
| 40 | signal_40 | `S(79)` (k=27) | single_step_at_index_1 | 0 → 323 | 0 / 323 / 323 | 0 / 323 | YES | YES |
| 43 | signal_43 | `S(82)` (k=30) | single_step_at_index_1 | 999 → 0 | 999 / 0 / 0 | 999 / 0 | YES | YES |
| 45 | signal_45 | `S(84)` (k=32) | single_step_at_index_1 | 0 → 1 | 0 / 1 / 1 | 0 / 1 | YES | YES |

每行推导依据（详见 JSON `value_corroboration[].derivation`）：

- `signal_17` = `F/1e5`：StartFcn F=FMX=f_max -> F/1e5; first Ctl=0 UpdateFcn tick (v=ir=IN*=0) -> F=207363.86837142514 Hz -> F/1e5=2.0736386837142513
- `signal_19` = `REF`：StartFcn REF=STARTV=P(15)=C_v_init -> 0; Ctl=0 UpdateFcn branch line 1207 REF=VSET=P(2)=V_set
- `signal_34` = `S(73)`：StartFcn line 1092 S(73)=999; UpdateFcn line 1137 only updates S(73) when t>=P(66)=Watch_steady (0.474 s), outside 0-0.2 ms
- `signal_38` = `S(77)`：StartFcn line 1092 S(77)=999; UpdateFcn line 1139 only updates S(77) when t>=P(67)=Watch_step (0.471 s), outside 0-0.2 ms
- `signal_40` = `S(79)`：StartFcn S(72)=P(85)=Rmx=323; UpdateFcn line 1140 S(79)=S(72) each tick -> first output sample 0, then 323
- `signal_43` = `S(82)`：StartFcn line 1093 S(82)=999; UpdateFcn line 1141 S(82)=fmin(999,fmin(IN(4),IN(5)))=0 with zero inputs
- `signal_45` = `S(84)`：S(84) starts 0; UpdateFcn line 1142 S(84)=!LOCK=1 (LOCK remains 0 at cold start)

## 5. V0.1.7 CSV 观测形态（53 列）

- 形状：1001 行 × 54 列（`time_s` + 53 信号）；时间 0.0 … 0.0002 s，单调非降=True，步长 1.9999999999997776e-07 … 2.0000000000000486e-07 s。
- 模式计数：{'constant_zero': 46, 'constant_nonzero': 2, 'single_step_at_index_1': 5, 'varying': 0}
- 恒 0（46 列）：signal_1, signal_2, signal_3, signal_4, signal_5, signal_6, signal_7, signal_8, signal_9, signal_10, signal_11, signal_12, signal_13, signal_14, signal_15, signal_16, signal_18, signal_20, signal_21, signal_22, signal_23, signal_24, signal_25, signal_26, signal_27, signal_28, signal_29, signal_30, signal_31, signal_32, signal_33, signal_35, signal_36, signal_37, signal_39, signal_41, signal_42, signal_44, signal_46, signal_47, signal_48, signal_49, signal_50, signal_51, signal_52, signal_53
- 恒非零（2 列）：signal_34=999, signal_38=999
- 仅在 index 0→1 单步跳变（5 列）：signal_17: 1.55→2.07363868, signal_19: 0→12.1091825, signal_40: 0→323, signal_43: 999→0, signal_45: 0→1
- 其他变化列：无

**观察事实**：0–0.2 ms 窗口内没有周期开关纹波；这与驱动尚未使能（`t<Pdel`）和母线斜坡尚未开始（`t<Bus_Td`）的模型代码一致，但不构成稳态/收敛或模型正确性的验证。

CSV 与 V0.1.7 summary 逐列交叉核对（start/end/min/max，共 212 项）通过；summary 记录的 CSV SHA-256 与实际文件一致；run JSON 记录的两个结果文件 SHA-256 与实际文件一致。

## 6. 确定性口径、限制与后续确认路径

| 口径 | 数量 | 列 |
|---|---:|---|
| 结构+数值确认 `CONFIRMED_STRUCTURAL_AND_VALUE` | 7 | signal_17, signal_19, signal_34, signal_38, signal_40, signal_43, signal_45 |
| 结构确定且零值一致 `STRUCTURAL_ORDER_ZERO_CONSISTENT` | 46 | 其余 46 列（signal_1..signal_16, signal_18, signal_20..signal_33, signal_35..signal_37, signal_39, signal_41, signal_42, signal_44, signal_46..signal_53） |
| 未知/未映射 | 0 | — |

限制：

- No new PLECS run or RPC call was performed; this mapping is derived from the read-only model text, the V0.1.3 structure JSON and the recorded V0.1.7 CSV/summary.
- 7 of 53 columns are independently corroborated by exact numeric agreement (columns 17, 19, 34, 38, 40, 43, 45); the other 46 columns are structurally mapped and all-zero in the 0-0.2 ms window, so their identity rests on the same ordering rules (Output Index concatenation, probe entry order, OutputFcn lane index) rather than on distinct values.
- The ordering convention (Output Index 1->3 concatenation; PlecsProbe output vector in Probe entry order; CScript output terminal order = OutputFcn port order) is inferred from the model file and confirmed empirically at the block offsets and 7 distinctive lanes; no PLECS documentation or named-output RPC was queried in this read-only round.
- The 0.2 ms window starts at cold start and ends long before drive enable (Pdel=3.222857 ms) and bus ramp start (Bus_Td=8.522857 ms); 46 zero columns are a consequence of that truncated window, not a statement about steady state or model behavior later in the run.
- The V0.1.7 waveforms remain UNVERIFIED for convergence, steady state, energy balance and accuracy; this mapping does not interpret any column as a physical rating or design result. Hardware remains NOT_RELEASED.

若后续需要把 46 个零列也做成独立数值确认（均未在本轮执行，需单独批准/授权）：

- Read-only: if PLECS exposes named model outputs through an approved read-only query/exporter for a uniquely renamed temporary copy, compare the exported name list with this 53-row table (not executed here).
- With separate explicit authorization: a bounded later window that crosses Pdel=3.222857 ms and Bus_Td=8.522857 ms would make additional lanes non-zero and independently checkable; it remains a partial window unless full-run validation criteria are met.
- With separate explicit authorization: a temporary-copy channel-ID experiment (writing distinct marker values to selected probe/signal lanes) could resolve all 53 lanes; it modifies only a temp copy and is not a model-validity run.
- No registry/preferences/process changes, no source-model edits and no RPC are authorized or required for the present static mapping.

## 7. 复现

```powershell
python scripts/map_plecs_signals_v018.py
python -m unittest tests.test_map_plecs_signals_v018 -v
```

脚本仅使用 Python 标准库，默认读取 `artifacts/plecs_llc16k_structure.json`、`artifacts/plecs_live/llc16k_waveforms_local_v017.csv`、`artifacts/plecs_live/llc_sim_local_summary_v017.json`、`artifacts/plecs_live/llc_sim_run_local_v017.json` 与仓库外只读 `LLC16K.plecs`；不写入模型/旧 artifacts，仅写出本轮负责的 3 个 v018 报告与（由测试/脚本写出的）本文件。

