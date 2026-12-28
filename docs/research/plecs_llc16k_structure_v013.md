# LLC16K.plecs 只读结构/参数提取（v013）

日期：2026-12-28　schema：`plecs_llc16k_structure_v013`

| 项 | 值 |
|---|---|
| 模型（只读，仓库外） | `C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs` |
| 模型大小 / SHA-256 | 100,882 字节 / `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7` |
| 解析脚本 | `scripts/extract_plecs_model_structure.py`（复用 `planarmag.solvers.plecs.adapter.inspect_plecs_header`） |
| 输出 JSON | `artifacts/plecs_llc16k_structure.json`（157,822 字节 < 200,000 字节） |
| 测试 | `tests/test_plecs_structure.py`（16 项，离线；不启动 PLECS、不联网、不写模型目录） |

> 路径说明：本机实际存在的是 `adapter._default_sibling_model_path()` 解析到的 `C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\...`（与 `artifacts/capability/plecs_probe_v012.json` 一致）；`PlanarMag-Design-OS\..\100W半桥同步整流LLC` 在本机不存在。

## 1. 范围、只读与未执行声明

- **只读**：模型以 `read_bytes()` 打开一次，解析后再计算一次 SHA-256 与大小，前后一致（`source.unchanged = true`，`8b416f4b…`）；测试另行核对了解析前后 mtime 未变。未复制模型或同目录文件，未向模型目录写入任何文件（脚本会拒绝 `--out` 落在模型目录内）。
- **未执行**：`executed=false`、`simulation_executed=false`、`model_modified=false`。未启动 PLECS、未调用 XML-RPC、未运行仿真。本文所有数值均来自**文件文本**或**对文件内参数做四则运算**，**不是仿真结果、不是波形、不构成模型精度/收敛/硬件放行结论**（硬件仍为 `NOT_RELEASED`）。
- 同目录 9 个文件只做 SHA-256 与少量交叉引用读取：`engine.json` 的 `plecs` 字段与 `三绕组映射.json` 的 `model` 字段都等于上述模型哈希（仅说明文件互相引用一致）。`wave248.c`（24,579 字节，`55119087…`）与 4 个 CSV、`验证与复算.md` 仅记录大小/哈希，未解析内容。

## 2. 文件格式与解析方法

- **格式**：原生 PLECS 文本，不是二进制/压缩包。首行 `Plecs {`，UTF-8（无 BOM），CRLF，共 3,738 行；顶层只有 `Plecs` 块（`}` 在第 3,738 行闭合，无尾随内容）。
- **结构**：`Plecs` 直属 47 个 `Key "value"` 字段（占第 2–220 行，其中 `InitializationCommands` 的多行字符串占第 26–198 行）、3 个 `Terminal`、1 个 `Schematic`。`Schematic` 下 95 个 `Component` 与 70 个 `Connection`。
- **方法**：自写括号/块树解析器，支持以 `"` 开头的字符串续行拼接（PLECS 把长字符串按物理行拆成多个引号片段）与 `Signals {"…"}` 行内花括号；字符串转义 `\n`、`\"`、`\\` 被解码。解析结果保留每个字段/块/参数/连接的行号与裁剪后的原始文本片段。解析诊断：0 错误、0 警告、0 未识别行。
- **复用与差异**：`inspect_plecs_header` 能解析全部 47 个键、10 个 legacy 键无缺失；但其正则在多行字符串上**只取第一物理行**，`InitializationCommands` 只得到 73 字符，而完整解码为 4,685 字符 / 173 行。JSON 的 `header.adapter_value_mismatches` 已如实记录该差异；`header.fields` 使用完整解码值（仅把 `InitializationCommands` 摘要放入 `elided_fields`，正文在 `initialization`）。

## 3. 头部与求解器设置（原文提取）

| 字段 | 值 | 字段 | 值 |
|---|---|---|---|
| `Name` | `LLC16K` | `Version` | `4.7` |
| `CircuitModel` | `ContStateSpace` | `Solver` | `radau` |
| `StartTime` | `0.0` | `TimeSpan` | `0.475`（s） |
| `MaxStep` | `2.0e-7` | `InitStep` | `1` |
| `FixedStep` | `1e-3` | `Refine` | `1` |
| `ZCStepSize` | `1e-10` | `RelTol` | `1e-6` |
| `AbsTol` | `-1` | `MaxConsecutiveZCs` | `1000` |
| `InitialState` | `1` | `TaskingMode` | `1` |
| `AlgebraicLoopMethod` | `1` | `AlgebraicLoopTolerance` | `1e-6` |
| `DiscretizationMethod` | `2` | `CodeGenTarget` | `Generic` |

上表 20 项之外：`Timeout`、`SystemState`、`TaskConfigurations`、`CodeGenBaseName`、`CodeGenOutputDir`、`CodeGenExtraOpts`、`CodeGenTargetSettings`、`ExternalModeSettings`、`ScriptsDialogGeometry` 共 9 个字段为空字符串；其余 17 项（告警动作、代码生成开关、矩阵精度/状态空间分裂开关等）与 `InitializationCommands` 摘要见 JSON `header.fields`、`header.elided_fields` 与 `header.field_lines`（合计 47 个键）。这些只是模型文件里的设置值，未验证 PLECS 4.7.5 实际运行时的步长/收敛行为。

## 4. 组件、端子与连接（原文提取 + 计数）

- **Terminal**：3 个，均为 `Type Output`、`Index 1/2/3`（第 221–232 行）。
- **Component 共 95 个**（无重名）：

| 类型 | 数量 | 类型 | 数量 | 类型 | 数量 | 类型 | 数量 |
|---|---:|---|---:|---|---:|---|---:|
| `Resistor` | 16 | `From` | 16 | `Goto` | 14 | `Capacitor` | 11 |
| `PlecsProbe` | 9 | `Mosfet` | 8 | `Inductor` | 4 | `Scope` | 4 |
| `Output` | 3 | `MosfetWithDiode` | 2 | `VoltageSource` | 2 | `Diode` | 2 |
| `Transformer` | 1 | `Ammeter` | 1 | `Voltmeter` | 1 | `CScript` | 1 |

- **元件参数**：95 个组件共含 201 个 `Parameter { Variable; Value }` 块。按 `kind` 统计：`numeric_literal` 92、`arithmetic_evaluated` 52、`vector_evaluated` 4、`text` 31（30 个 From/Goto 的 `Tag` 名与 T1 的 `Polarity "+"`）、`empty` 16、`symbolic` 1（T1 的 `Lm "inf"`）、`large_text_omitted` 5（`Startup_SR` 的 5 个大文本参数）。没有 `unresolved_expression`。
- **Connection 共 70 条**：`Wire` 28、`Signal` 42。其中 9 条 Wire 使用 `Branch` 树分叉（顶层 `Branch` 块 18 个、嵌套 `Branch` 节点合计 88 个，最大深度 15，单条最多 16 个目标端点，如 `SR_A.2` 所在 Wire）。展开后共 **114 个有向端点**（Wire 72、Signal 42）；所有 `SrcComponent`/`DstComponent` 引用都能在 95 个组件名中找到，无悬空引用。
- **Probe/Scope/CScript**：`PlecsProbe` 共引用 33 个 `Probe` 条目（`Feedback` 8、`Measurements` 12、`ThermalInputs` 7、`mon_Tank0..2` 各 1、`mon_Rectifier0..2` 各 1）。4 个 Scope：`Scope`（轴 `PFM, Output, Output`）、`Tank`（`iLr, iLm, Vcr`）、`Rectifier`（`I_A drain, I_B drain, Vsw`）、`Gates`（`G_A, G_B, Trip`），各有 1 个 `Fourier` 块；其 GUI 状态（`State` 372、`HeaderState` 392、`PlotPalettes` 136、`SavedViews` 12 字符的 base64）**未解码、未复制**，只留长度与行号。
- `V_dc`（307–324 行）与 `dV30`（2705–2722 行）都**没有显式 `Value` 参数**，文件里只存 `DiscretizationBehavior=2`、`StateSpaceInlining=2`；两者各有 3 号端子且分别由 Signal 连接 `from_BUS.1 → V_dc.3`、`from_SLEW.1 → dV30.3` 驱动。本文不推断其内部默认模型，仅记录文件事实。

## 5. 初始化命令（`InitializationCommands`，第 26–198 行，解码后 4,685 字符）

- 167 个赋值（167 个唯一名，无重复、无未解析、无未识别行）与 18 条 `%` 注释。其中 163 个为直接数值字面量；**4 个为简单算术表达式**，按文件顺序对前面已定义常量求值：

| 名称 | 文件表达式（原文） | 算术求值结果 | 行 |
|---|---|---:|---:|
| `Bus_Tr` | `20800*V_DC*100e-9` | 0.09984 | 111 |
| `Bus_Td` | `0.0053+(1-Ctl)*0.003222857142857143` | 0.008522857142857143 | 112 |
| `Pdel` | `(1-Ctl)*0.003222857142857143` | 0.003222857142857143 | 156 |
| `RC_OUT` | `C81/(1/82500+1/10000)` | 0.0891891891891892 | 157 |

- 第 141 行是多重赋值（`labHot = 0; ctSeed = 0; … Cd0 = 0;` 共 13 项，均在文件第 141 行）；第 26–37、140、142–143、181–183 行为注释，含 `T1 EF32 N87 9:4:4`、`Three-winding equivalent…`、`Qsec uses a linear charge-equivalent C at 24 V…` 等**原文说明**（仅注释，未独立核实）。全部 167 项及行号见 JSON `initialization.parameters`，解析后的名值对见 `initialization.resolved_values`。

**关键电气常量（字面量原文提取）**

| 名称 | 值 | 含义（按变量名/注释，未仿真验证） |
|---|---:|---|
| `V_DC` | 48 | 输入直流电压（V） |
| `R_o` | 1.425 | 负载电阻（Ω），`Load` 引用 |
| `R_pri` | 0.0151 | `QH`/`QL` 的 `Ron` 表达式因子（Ω） |
| `R_sr` | 0.0022 | 与 `Rweak` 组合出 `Qfast_A/B` 的 `Ron`（Ω） |
| `R_wp` / `R_ws` | 0.0125 / 0.00371405 | `Rpri` / `RwA,RwB` 电阻（Ω） |
| `L_ext` / `Lp3` / `L_sc` / `L_stray` | 3.33729223e-6 / 1.0658729087905526e-7 / 3.7453776352398904e-7 / 0 | 电感分量（H） |
| `L_m` / `Lmag3` | 1.1970800954476011e-5 / 1.2238751426830944e-5 | 励磁电感类参数（H）；`Lm` 元件用 `Lmag3` |
| `La3` / `Lb3` | 5.4462509007911203e-8 / 5.4337327091685004e-8 | `LsA` / `LsB` 电感（H） |
| `na3` / `nb3` | 2.2472258528184392 / 2.240889653957258 | 变压器 `n` 表达式中的分母 |
| `n_eq` | 2.1949269545224652 | 注释称仅作比较值（comparison value） |
| `C_r` / `C_pole` / `C_o` | 3.3e-7 / 1.8e-9 / 0.00066 | `Cr` / `Ceq` / `Co` 电容（F） |
| `ESR` | 0.005333333333333333 | `R_ESR` 表达式因子（Ω） |
| `Qsec` | 3.279910342671477e-9 | `CqA`/`CqB` 电荷等效电容（F） |
| `Rsn1` / `Csn1` | 1.8 / 330e-12 | 原边吸收 `SnRH/L`、`SnCH/L`（Ω, F） |
| `Rsn2` / `Csn2` | 0.5 / 1640e-12 | 副边吸收 `SnRA/B`、`SnCA/B`（Ω, F） |
| `T_tick` | 5e-9 | `Startup_SR` 的 `Ts`（s） |
| `I_trip` | 8.903380526213448 | 过流阈值类常量（A？按变量名，未验证） |
| `Cbus` / `Cdam` | 0.000112 / 0.006 | `Cin_bus` / `Cdamp`（F） |
| `Rfeed` / `Rdamp` / `ESRdam` / `Rpath` / `dumpR` / `Rbleed` | 0.077 / 0.03 / 0.002 / 0.0185 / 78.33333333333333 / 1379.702658675415 | 母线与保护支路电阻类常量（Ω） |
| `Rweak` | 0.012 | `SR_A/B` 的 `Ron`（Ω） |

`Q_factor=2.0`、`Ctl=0`、`SR_mode=1.0`、`SR_thr=0.0105`、`SR_on=1.7e-7`、`SR_off=3.5e-8`、`Kp=18000.0`、`Ki=2000000.0`、`f_min=114678.89908256881`、`f_max=155000.0`、`t_dead=1.5e-7`、`V_set=12.109182537414966`、`L_sense=0.0`、`RdAA/RdAB/RdBA/RdBB`、`MxAA/MxAB/MxBA/MxBB` 等均按原文保留在 JSON 中。

## 6. 主电路元件参数（提取值 vs 算术派生值）

下表中 `值` 为文件原字符串；带 `≈` 的数值是对文件内参数做 `+ - * / **` 四则运算的**派生结果**（`resolved`），未调用 PLECS：

| 元件（行号） | 类型 | 参数原文 → 解析值 |
|---|---|---|
| `QH` (239–272) / `QL` (273–306) | `MosfetWithDiode` | `Ron = R_pri*include_R` → ≈ 0.0151 Ω；`s_init=0, thermal="", Rth=0, T_init=0` |
| `Lr` (325–343) | `Inductor` | `L = L_ext+Lp3+L_stray` → ≈ 3.44388e-6 H；`i_init = Ir0` → 0 |
| `Lm` (344–362) | `Inductor` | `L = Lmag3` → 1.2238751426830944e-5 H；`i_init = Im0` → 0 |
| `T1` (363–396) | `Transformer` | `Windings = [1 2]` → [1,2]；`n = [1 1/na3 1/nb3]` → ≈ [1, 0.4449931006, 0.4462513351]；`Polarity = +`；`Lm = inf`（符号值，未数值化）；`im0 = 0` |
| `Cr` (397–415) | `Capacitor` | `C = C_r` → 3.3e-7 F；`v_init = Cr0` → 0 |
| `Rpri` (416–429) | `Resistor` | `R = R_wp` → 0.0125 Ω |
| `Ceq` (430–448) | `Capacitor` | `C = C_pole` → 1.8e-9 F；`v_init = Vs0` → 0 |
| `RwA` (487–500) / `RwB` (588–601) | `Resistor` | `R = R_ws` → 0.00371405 Ω |
| `SR_A` (501–534) / `SR_B` (602–635) | `Mosfet` | `Ron = Rweak` → 0.012 Ω |
| `DBA` (535–568) / `DBB` (636–669) | `Diode` | `Vf = 0.68` V；`Ron = 7e-3` Ω |
| `Co` (689–707) | `Capacitor` | `C = C_o` → 6.6e-4 F；`v_init = C_v_init` → 0 |
| `R_ESR` (708–721) | `Resistor` | `R = ESR*include_R` → ≈ 0.00533333 Ω |
| `Load` (731–744) | `Resistor` | `R = R_o` → 1.425 Ω |
| `Step_R` (745–758) / `Step_Q` (759–792) | `Resistor` / `Mosfet` | `R = R_extra` → 1.5999 Ω / `Ron = 1e-4` Ω |
| `SnRH,SnRL` / `SnCH,SnCL` (2066–2131) | `Resistor` / `Capacitor` | `R = Rsn1` → 1.8 Ω / `C = Csn1` → 3.3e-10 F |
| `SnRA,SnRB` / `SnCA,SnCB` (2132–2197) | `Resistor` / `Capacitor` | `R = Rsn2` → 0.5 Ω / `C = Csn2` → 1.64e-9 F |
| `Qfast_A` (2236–2269) / `Qfast_B` (2308–2341) | `Mosfet` | `Ron = Rweak*R_sr/(Rweak-R_sr)` → ≈ 0.00269388 Ω |
| `R_in` (2380–2393) / `Cin_bus` (2394–2412) | `Resistor` / `Capacitor` | `R = Rfeed-0.001` → 0.076 Ω / `C = Cbus` → 1.12e-4 F |
| `R106_ESR` (2413–2426) / `Cdamp` (2427–2445) | `Resistor` / `Capacitor` | `R = Rdamp+ESRdam` → 0.032 Ω / `C = Cdam` → 0.006 F |
| `Bleed` (2509–2522) / `R_path` (2523–2536) | `Resistor` | `R = Rbleed` → 1379.702658675415 Ω / `R = Rpath-0.0035` → 0.015 Ω |
| `Q_OFF` (2537–2570) / `Q6` (2637–2670) / `U30` (2671–2704) | `Mosfet` | `Ron = .001` / `0.04` / `0.0035` Ω（字面量） |
| `Rbus` (2609–2622) / `R120_125` (2623–2636) | `Resistor` | `R = 21000` Ω / `R = dumpR-0.04` → ≈ 78.2933 Ω |
| `LsA` (2837–2855) / `LsB` (2875–2893) | `Inductor` | `L = La3` → 5.4462509007911203e-8 H / `L = Lb3` → 5.4337327091685004e-8 H |
| `CqA` (2856–2874) / `CqB` (2894–2912) | `Capacitor` | `C = Qsec` → 3.279910342671477e-9 F；`v_init = Va0/Vb0` → 0 |

- **变压器变比**：`n` 的向量按元素做算术求值得到 `[1, 0.4449931006, 0.4462513351]`（`n_evaluated`），对应 `na3/nb3` 的倒数关系；这是**对文件表达式的算术求值**，不是 PLECS 对多绕组变压器端口的解析结果，也没有用波形验证。头部注释中的 `9:4:4` 仅为注释，未用于计算。
- **`Startup_SR` CScript（977–1340 行，摘要）**：`NumInputs = 8`；`NumOutputs = [1 1 1 1 1 1 1 34 1 1 1 1 1 1 1]`（15 路、宽度合计 48，算术求和）；`NumContStates = 0`、`NumDiscStates = 125`、`NumZCSignals = 0`、`DirectFeedthrough = 0`、`Ts = T_tick` → 5e-9 s、`LangStandard=2`、`GnuExtensions=2`、`RuntimeCheck=2`；`Parameters` 字符串列出 130 个参数名（仅记录名单，不判断是否与 C 代码一一对应）。5 个大文本参数在 JSON 中仅保留长度、SHA-256 与 120 字符预览：`Parameters` 866、`Declarations` 810、`StartFcn` 508、`OutputFcn` 882、`UpdateFcn` 6,745 字符；**C 代码正文未纳入 JSON、未被编译或执行**。

## 7. 明确区分：提取值、估计/派生、未提取

| 类别 | 内容 |
|---|---|
| **提取值（原文/解码后文本）** | 47 个头字段及行号；3 个 Terminal；95 个组件及其字段/坐标/方向/原始行片段；201 个 `Parameter` 的 `Variable`/`Value`/行号；`InitializationCommands` 解码后的 167 个赋值原文、18 条注释与行号；70 条 Connection 的源/目标（展开 Branch 后 114 个端点）；33 个 Probe 引用；4 个 Scope 的轴名/信号、1 个 CScript 的元数据。 |
| **算术派生（非仿真、非 README 声称）** | `initialization` 中 4 个表达式与 `resolved_values`；52 个组件参数表达式、4 个向量参数（含 T1 `n_evaluated`、CScript 输出宽度和 48）。所有派生项在 JSON 中带 `kind=arithmetic_evaluated` / `vector_evaluated` 或单独标注 `derived_by_arithmetic`。 |
| **未提取/已省略（JSON 中仅元数据）** | `Startup_SR` 的 5 个 C 正文（仅长度/SHA-256/预览）；4 个 Scope 的 base64 GUI 状态（仅长度/行号）；Connection 的布线 `Points`（仅保留行号与端点）；同目录 CSV/MD/C 内容（仅大小/SHA-256）；二进制/压缩 PLECS 文件格式（本脚本不支持，会标 `UNSUPPORTED_FORMAT`）；PLECS 运行时含义（实际端口数、编译校验、求解收敛、波形、损耗）。 |
| **未验证/风险** | 模型能否在 PLECS 4.7.5 中无错加载并运行、`Execute` 结果、`.plecs` 中未显式保存的默认参数语义（如 `V_dc`/`dV30` 的电压值）、头注释中的拓扑/匝数描述、各变量名所暗示的物理含义、`engine.json` 中 `count` 等字段含义——均未由本轮独立验证。`inspect_plecs_header` 截断多行 `InitializationCommands` 的行为已记录但未修改该适配器（不在负责文件范围）。 |

## 8. 复现与测试

```powershell
python scripts/extract_plecs_model_structure.py
python -m unittest tests.test_plecs_structure -v
```

- 脚本默认读取 `adapter._default_sibling_model_path()` 并在仓库内写 `artifacts/plecs_llc16k_structure.json`；`--no-siblings` 跳过同目录哈希扫描；`--out` 若位于模型目录内会被拒绝（退出码 4）；模型缺失返回 2 并写出 `MODEL_NOT_FOUND` 记录；损坏/二进制/非 PLECS 文本返回 1 并写 `UNSUPPORTED_FORMAT`/`PARTIAL` 记录，不崩溃。
- 测试覆盖：树解析（块、引号续行、未闭合块、杂行）、安全算术（拒绝调用/属性/除零/未知名）、合成模型的全字段提取与只读（字节/哈希/mtime 前后一致）、CScript 大文本省略与哈希、同目录引用校验、缺失文件、二进制/非 UTF-8/非 PLECS 文本、截断模型 `PARTIAL`、尾随内容、CLI 退出码、拒绝写入模型目录、真实模型与已生成 JSON 的哈希/计数一致性。**测试只证明解析器与文本契约，不证明模型可运行或仿真正确。**
