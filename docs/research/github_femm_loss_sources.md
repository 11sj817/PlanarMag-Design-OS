# GitHub 开源仓库调研：FEMM / Dowell / 平面变压器损耗模型与数据来源

- 读取日期：**2026-12-28**（北京时间；仓库 `pushed_at` 为 GitHub API 返回的 UTC 时间）
- 性质：**只读调研**。本任务未修改任何代码或既有文件，未运行 FEMM，未安装/执行任何第三方仓库代码，未复制 GPL / 无许可证代码。
- 方法：GitHub REST API（仓库元数据、默认分支、`commits/{branch}`、`git/trees/{sha}?recursive=1`、raw 内容，均按 commit SHA 读取）与辅助只读脚本；所有源码引用均给出 `blob/<sha>/<path>#Lx-Ly` 链接。
- 证据口径：本文把“在源码/文档中实际读到的内容”与“源码注释或论文声称、但本任务未复现的结论”分开标注；未核实项明确写 `UNVERIFIED`。

---

## 0. 结论摘要

1. **MKF（OpenMagnetics/MKF，MIT）是最值得借鉴的平面/箔片损耗模型库，但 README 与实际代码存在明显漂移。** 以 `main@77c5c11` 为准：
   - 直流电阻：`R_dc = rho(T)/A_conducting × 长度`；平面绕组（`WireType::PLANAR`）必须有 `connections[].length`，否则直接抛错，源码注释明确“过孔电阻暂未建模”。
   - 交流趋肤：按线型默认映射为 `PLANAR → ALBACH`、`RECTANGULAR/FOIL → KUTKUT`；KutKut 在 MKF 中只用于**趋肤/2D 边缘效应**，公式为 `Fr = [1+(f/fl)^2+(f/fh)^5.5]^(1/11)`，且对平面/矩形/箔片把截面按外接椭圆半轴 `a'=min(w,h)/2, b'=max(w,h)/2` 处理。
   - 交流邻近：工厂枚举中**没有 KutKut**；箔片/平面在 `LEGACY_DEFAULT` 中走 `WANG`，在默认的 `MARTINEZ` 模型组中走 `MARTINEZ`（场排除 + 宽度分格），另有 `FERREIRA/ALBACH/DOWELL/EWALD` 等可选。`DOWELL_1D` 被源码自己标注为“Legacy baseline only … Never use it as a reference”。
   - 参考数据：`tests/testData/` 有 20+ 个平面/箔片 MAS JSON（输入+输出），但**这些 JSON 的 `outputs` 是 MKF 自身快照**；独立参考值（2D OMFEM 的 `R_ac/R_dc` 表）写在 `tests/TestWindingLosses.cpp` 里。PyOpenMagnetics 1.8.0（MIT）在 PyPI 提供含 `win_amd64`（cp310–cp314）的 wheel，但本任务未安装运行（`UNVERIFIED`）。
2. **MAS（PSMA/MAS，Apache-2.0，VERSION 3.2.0）是纯数据模型，不含损耗求解器。** 它定义 `wire/planar.json`、`wire/foil.json`、`coil`（含 `connections[].length`、`layersDescription`、`groupsDescription`、已接受的 RFC 0012 `pcb` 字段）与 `outputs.windingLosses`（`methodUsed`、`origin`、`temperature`、`currentDividerPerTurn`、逐匝/逐层/逐段/逐绕组损耗、`resistanceMatrix`、`dcResistancePerTurn`/`dcResistancePerWinding`）。注意箔片样例里 `conductingHeight=0.02 m` 是箔宽、`conductingWidth=0.0001 m` 是箔厚；MAS 铜 `1.678e-8 Ω·m @20 °C, α=0.004041` 与 PM-DOS 的 `1.724e-8, α=0.00393` 不同，交叉验证前必须对齐材料参数。
3. **Dowell 公式比对结论：**
   - 与 `power-design-toolkit/llc_design/magnetics/dowell.py`（GPL-3.0，只读）**逐项一致**：同样采用 `Δ=h/δ`、`F_R = Δ[t1(2Δ)+(2/3)(p²−1)t2(Δ)]`；额外提供谐波缩放 `Δ_n=Δ√n`、最优穿透比 `Δ_opt` 闭式解与 `termination_resistance_fraction=0.03` 工程假设。无独立标准测试向量（测试为自洽校验）。
   - 与 `FBW-open/fbwmt/toolbox/winding_loss.py::get_fr_dowell_pcb`（MIT）：**仅 m=1 等价**；`m>1` 分支系数为 `(2|m|−1)²`、前因子 `0.5ξ`，与经典多层 Dowell 数值不同（70 µm/1 MHz/铜：m=4 时 PM-DOS 3.10352 vs FBW 5.89891），其设计代码里 `m_avg=1.0` 固定并乘 `fr_fringe=1.5` 经验因子。**不可把其 m>1 分支当作经典 Dowell 参考。**
   - MKF 的 Dowell 实现拆成 `M'`（趋肤，m=1）与 `D'`（邻近函数），仅存在于 `DOWELL_1D` 遗留模型组。
   - **未找到可直接复现的“Dowell 标准箔片向量表”公开仓库**；最接近的是 MKF 测试源码中的 2D OMFEM `R_ac/R_dc` 钉值与 FBW-open 的 Ansys SolidLoss / LCR 实测数据（几何与用途不同，需适配）。
4. **15 个仓库完成元数据+内容核对**（见 §2）。除 MKF/MAS 外，其他仓库对 PM-DOS 主要价值是：FEMM 建模/后处理思路（HVplanar、Planar_Inductor_Toolbox、py_magnetic_fem、femmpy）、多端口阻抗矩阵与热/损耗验证思路（mutual_transformer、TherMOS、FBW-open）、MAS/FEMM 诚实降级模式（power-electronics-mcp）。

---

## 1. PM-DOS 当前基线（对照用，未修改）

| 项目 | 现状 | 证据 |
|---|---|---|
| Dowell 经典箔片因子 | `F_R = Δ[(sinh2Δ+sin2Δ)/(cosh2Δ−cos2Δ) + (2/3)(m²−1)(sinhΔ−sinΔ)/(coshΔ+cosΔ)]`，`Δ=h/δ`；`Δ<1e-4 → 1.0`；`Δ>20 → Δ(1+(2/3)(m²−1))`；`max(1.0, F_R)` | `src/planarmag/solvers/dowell/engine.py:60-87` |
| 层解析 1-D 箔片求解 | 给定每层底/顶边界 H（RMS 相量）解 `H''=γ²H`，对电流密度模方 `J²/σ` 积分；要求窗口安匝闭合；与经典式交叉校验（测试要求相对差 <1e-8/1e-10） | `engine.py:202-346`、`tests/test_dowell.py:25-34,72-91` |
| 自测参考点 | 70 µm 铜、1 MHz、m=2 → `F_R≈1.50615`；1 MHz/70 µm 的 `Δ≈1.060` | `tests/test_dowell.py:31-34` |
| 材料常数 | `COPPER_RHO_20_OHM_M=1.724e-8`，`COPPER_ALPHA_20_PER_K=3.93e-3`，`δ=sqrt(ρ/(π f μ0 μr))` | `src/planarmag/core/constants.py:8-13`、`src/planarmag/analytical/conductor.py:36-72` |
| FEMM 适配器 | **L2 DC 二维电流场（`csolv`，0 Hz）**：入口给定总电流，每个过孔孔壁为独立 0 V 电极，桶阻按解析式后加；不含趋肤/邻近/涡流/3-D；ASCII 暂存目录；`converged` 仅表示线性求解完成且电流平衡，网格收敛另由 `run_mesh_convergence` 检查 | `src/planarmag/solvers/femm/adapter.py`（任务开始读取时为 544 行版本；并行任务于 09:47 扩至 753 行后，DC 范围未变：L1-14 适用范围、`solve_via_coupon` L299 起、`limitations` L535-L540、`run_mesh_convergence` L570 起；`engine.py` 仍为 346 行，mtime 01:17 未变） |

> 本轮附带做了一个纯公式数值代入（不是新求解器结果）：对单层箔片，PM-DOS 的 `m=1` 公式与一维精确解 `Re[z·coth z]`（`z=(1+j)Δ`）在 100 kHz–1 MHz、35/70 µm 全部一致到 6 位小数；并得到了 §5 中与 FBW 的差异数值。

---

## 2. 仓库总表（均于 2026-12-28 读取并核对到 commit）

| # | 仓库 | 许可证 | 默认分支 | 最近 pushed (UTC) | 查看的 HEAD commit | 核心能力（实际读到的） | 对 PM-DOS 可借鉴点 | 许可证复用判断 |
|---|---|---|---|---|---|---|---|---|
| 1 | [OpenMagnetics/MKF](https://github.com/OpenMagnetics/MKF) | MIT (`LICENSE.md`) | main | 2026-12-27T23:12:36Z | [`77c5c1149ac61f7981189b4bdfab683e1567d0b4`](https://github.com/OpenMagnetics/MKF/tree/77c5c1149ac61f7981189b4bdfab683e1567d0b4)（2026-12-27） | C++ 磁件物理模型库：绕组交直流损耗、磁场/边缘场、磁芯损耗(iGSE/Steinmetz/Roshen 等)、2D PEEC、热/杂散电容；Catch2 测试 + MAS JSON 夹具 | 平面/箔片损耗模型谱系、模型组（MARTINEZ 等）、OMFEM 钉值、PEEC 思路 | **MIT**：可参考/复用，须保留版权与许可声明；建议优先按公式重写并注明来源 commit，不整段搬运 |
| 2 | [Power-Supply-Manufacturers-Association/MAS](https://github.com/Power-Supply-Manufacturers-Association/MAS) | Apache-2.0 (`LICENSE.md`) | main | 2026-12-26T23:59:22Z | [`943e049fd51f17c55aaf1052dff1176b2cd43d5f`](https://github.com/Power-Supply-Manufacturers-Association/MAS/tree/943e049fd51f17c55aaf1052dff1176b2cd43d5f)（2026-12-26）；`VERSION=3.2.0` | JSON Schema 2020-12 磁件数据模型：输入/磁体结构/输出；线型含 round/litz/rectangular/foil/planar；样例 `examples/09_planar_xfmr_er2510_3c94.json` 等 | 平面/箔片字段语义、输出 schema（逐匝/层/段/绕组损耗、`resistanceMatrix`）、`connections[].length`、RFC 0012 `pcb` | **Apache-2.0**：可复用 schema/字段（需 NOTICE/变更说明）；注意 pre-1.0 仍在演进（CHANGELOG + RFC） |
| 3 | [OpenMagnetics/PyOpenMagnetics](https://github.com/OpenMagnetics/PyOpenMagnetics)（API 查询 `PyMKF` 返回同一仓库对象） | MIT | main | 2026-12-20T22:42:52Z | [`5eb8229bed7e69a5e8893293e7abcb1eb7f504c3`](https://github.com/OpenMagnetics/PyOpenMagnetics/tree/5eb8229bed7e69a5e8893293e7abcb1eb7f504c3)（2026-12-20） | MKF 的 Python 封装（PyPI `PyOpenMagnetics 1.8.0`，2026-12-20 上传，含 cp310–cp314 `win_amd64` wheel；`PyMKF 0.9.45` 较旧，2025-11 上传） | 独立进程调用 MKF 做交叉验证；包内暴露 `__mkf_commit__`/`__mas_commit__` | MIT；本任务只查 PyPI JSON，**未安装运行**（`UNVERIFIED`） |
| 4 | [nikisalli/femmpy](https://github.com/nikisalli/femmpy) | GPL-3.0 | main | 2021-08-31T12:33:53Z | [`f94127dcaf4849236bd3645ad6b9bd66f9b60e09`](https://github.com/nikisalli/femmpy/tree/f94127dcaf4849236bd3645ad6b9bd66f9b60e09)（2021-07-07） | 面向 xfemm 的 Python 封装与多边形几何生成（`femm_file`、`polygon()`、`circuit()`、`solve()`）；README：仅笛卡尔静磁 | 跨平台 xfemm 路线；多边形/电路建模接口 | GPL-3.0：**不复制**；仅架构参考 |
| 5 | [ocspro/HVplanar](https://github.com/ocspro/HVplanar) | **无许可证文件**（API `license=None`） | master | 2022-01-03T10:09:23Z | [`464b934ff7da9b954832044492c2b982a04c03f8`](https://github.com/ocspro/HVplanar/tree/464b934ff7da9b954832044492c2b982a04c03f8)（2020-12-04） | pyfemm 建平面 PCB 变压器几何：`transformer_inductance.py` 用 FEMM 磁静/交流求解读取 `mo_getcircuitproperties` 的复数阻抗得 L、R（docstring 6.78 MHz）；`electric_field_distribution.py` 静电场 | FEMM 多端口电路属性读取 R/L 的写法；几何/护环/均压结构 | **无许可证 = 保留所有权利，禁止复制**；只读思路参考 |
| 6 | [tinix84/py_magnetic_fem](https://github.com/tinix84/py_magnetic_fem) | GPL-3.0 | master | 2026-03-18T18:34:39Z | [`f3c172565b3728cce2e81b5245c864b38c45143c`](https://github.com/tinix84/py_magnetic_fem/tree/f3c172565b3728cce2e81b5245c864b38c45143c)（2026-03-18） | 单文件 `drawEcore.py`：E/I 磁芯与 `PCBwinding` 在 FEMM 中画矩形平面绕组、电路属性；README 仅此一项 | 平面绕组 FEMM 几何参数化示例 | GPL-3.0：不复制 |
| 7 | [pascme05/TherMOS](https://github.com/pascme05/TherMOS) | 双层：仿真工具包 **MIT**；`gui/` 与 `start_gui.py` 为 PolyForm Noncommercial 1.0.0（API 识别为 NOASSERTION） | main | 2026-12-27T21:50:29Z | [`e3e927ca53abc4ea347979ba715302842f051aba`](https://github.com/pascme05/TherMOS/tree/e3e927ca53abc4ea347979ba715302842f051aba)（2026-12-27） | 热模型降阶（ROM/POD/状态空间/RC/深度学习）；含 E 型变压器 1-D 热数据（三处损耗→温度，OP1–OP3，README 报状态空间 MAE 2.02 K vs Foster 17.3 K） | 未来“损耗→温升”研究的数据/方法参考 | 只用 MIT 部分；GUI 非商业许可不得混入；未运行 |
| 8 | [yangshuai2022-star/power-design-toolkit](https://github.com/yangshuai2022-star/power-design-toolkit) | GPL-3.0 | main | 2026-11-30T02:01:54Z | [`34d151ba2bd1396046abbba8e0449998b0db2485`](https://github.com/yangshuai2022-star/power-design-toolkit/tree/34d151ba2bd1396046abbba8e0449998b0db2485)（2026-11-29） | 电力电子设计平台；`llc_design/magnetics/dowell.py`：经典 Dowell（含谐波 `Δ√n`、最优 Δ 闭式、损耗拆分、FFT 波形驱动、终止电阻 3% 假设）；Litz/FRA 等 | **Dowell 公式一致**；最优穿透比与谐波处理可借鉴概念 | GPL-3.0：**只读交叉参考，不复制代码** |
| 9 | [woutershans/FBW-open](https://github.com/woutershans/FBW-open) | MIT | main | 2026-09-16T13:15:50Z | [`252c7c85dabcaf6904393ac2c2ddeb6680109f31`](https://github.com/woutershans/FBW-open/tree/252c7c85dabcaf6904393ac2c2ddeb6680109f31)（2026-09-16） | IEEE OJPEL 2026 复现包：Dowell PCB `Fr`、Steinmetz/iGSE、热网络、Pareto；`data/` 含 Ansys SolidLoss 扫频、LCR 实测 Rs/Ls、示波器/温升/效率数据 | 公开 FEA+实测数据组织方式；MIT 数据可作为后续独立挑战集来源（需适配）；Dowell m=1 与 PM-DOS 一致 | **MIT**：可复用（保留声明）；注意其 m>1 分支与经典式不同、数据为矩阵变压器而非 PCB 平面箔片 |
| 10 | [dzimmanck/python-planar-magnetics](https://github.com/dzimmanck/python-planar-magnetics) | Apache-2.0 | main | 2025-05-05T16:14:55Z | [`1626c2940d6432e4818d3516cea5c1e323ef0b11`](https://github.com/dzimmanck/python-planar-magnetics/tree/1626c2940d6432e4818d3516cea5c1e323ef0b11)（2025-05-05） | Python 生成平面螺旋/单匝/完整的 CFFC 电感，爬电距离，`estimate_dcr`（DCR 估算），KiCad S-expr/DXF/STEP 导出；含 `cores.py` 中 Steinmetz 相关代码 | 平面绕组几何/爬电/DCR/KiCad 导出；与 PM-DOS 的 KiCad 研究 coupon 有互补性 | Apache-2.0：可复用（保留声明/NOTICE） |
| 11 | [Keilomatico/Planar_Inductor_Toolbox](https://github.com/Keilomatico/Planar_Inductor_Toolbox) | GPL-3.0 | main | 2025-11-05T12:05:31Z | [`4c0d3c3fb6e5135b80048c0b3e67ea4ca5372e7b`](https://github.com/Keilomatico/Planar_Inductor_Toolbox/tree/4c0d3c3fb6e5135b80048c0b3e67ea4ca5372e7b)（2025-11-05） | MATLAB + FEMM 平面/轴对称电感仿真：`drawPlanarInductor`、`getInductancePlanar`、`simCustomCore`；README：电压/电流谐波 FFT→复数电流逐频 FEMM 求解→每谐波铜损与各磁芯区 B(t) 重构→iGSE 磁芯损耗；`corelossSullivan.m` | 谐波复数激励 + 平面/轴对称双视图 + 逐谐波铜损/磁芯损耗流程 | GPL-3.0：不复制；仅流程参考 |
| 12 | [tinix84/mutual_transformer](https://github.com/tinix84/mutual_transformer) | LGPL-3.0 | master | 2026-03-18T09:35:24Z | [`da327024d1a2619fc4211c76b2f9feaf9941a90a`](https://github.com/tinix84/mutual_transformer/tree/da327024d1a2619fc4211c76b2f9feaf9941a90a)（2026-03-18） | MATLAB + LTspice 互阻抗变压器模型（Hesterman/Mombello）：由 LCR 开路+短路测量拟合互阻/互感；`doc/` 附三篇 PDF | 用多端口阻抗矩阵（含互阻）表征绕组交流损耗的思路，可用于 FEMM 多端口结果校验/拟合 | LGPL-3.0：不复制；思路参考 |
| 13 | [FhG-IISB/power-electronics-mcp](https://github.com/FhG-IISB/power-electronics-mcp) | EPL-2.0 | main | 2026-12-21T15:46:26Z | [`5cb0fabeca22b64a998923658ec6510ee23c26d7`](https://github.com/FhG-IISB/power-electronics-mcp/tree/5cb0fabeca22b64a998923658ec6510ee23c26d7)（2026-12-21） | 磁件/损耗/热 MCP 工具库；`backends/femm.py` 是**未实现的显式报错桩**；`backends/openmagnetics.py` 封装 PyOpenMagnetics（注释记 1.7.41）；另含 elmer/axi2d/litz/rac_ladder/coreloss 等 | “未实现就明确报错，不伪造结果”的接口模式；PyOpenMagnetics 调用方式示例 | EPL-2.0：不复制；模式参考 |
| 14 | [WurthElektronik/Ansyas](https://github.com/WurthElektronik/Ansyas) | MIT | master | 2026-06-10T07:43:24Z | [`15242a639832dd9167c278a76b973047b2525996`](https://github.com/WurthElektronik/Ansyas/tree/15242a639832dd9167c278a76b973047b2525996)（2026-04-15） | 将 MAS 描述自动化为 Ansys Maxwell / Icepak 3D FEM 的 Python 工具（几何/材料/网格/激励/求解封装） | 未来 L3 Maxwell 路线可由 MAS 输入衔接；MAS 字段的消费方示例 | MIT：可参考/复用（保留声明）；未运行 |
| 15 | [junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling](https://github.com/junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling) | **无许可证**（`license=None`） | main | 2023-09-06T12:09:28Z | [`01492ad42fec61a2c11c12e073d7278f7153a9d3`](https://github.com/junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling/tree/01492ad42fec61a2c11c12e073d7278f7153a9d3)（2023-09-06） | 平面绕组损耗知识感知 ANN（仅读了 README 与树）；含 3C94/N87 三角波/iGSE 等 CSV 数据与脚本 | 作为平面损耗 ML 数据组织的旁证；无许可证，仅作线索 | 无许可证：**不复制、不采用数据**，仅记录存在 |

---

## 3. MKF（OpenMagnetics/MKF）深入核对

### 3.1 平面/箔片直流电阻（WindingOhmicLosses）

- 电阻率来自线材材料（MAS `wire_materials` 中铜记录），单位长度直流电阻：`dcResistancePerMeter = resistivity / wireConductingArea`（[`WindingOhmicLosses.cpp#L265-L275`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingOhmicLosses.cpp#L265-L275)）；平行支路按电导并联（同文件 L362-390 附近）。
- **平面（PCB）绕组的端子连接长度**：源码注释（ABT #978）写明平面线是 PCB，其端子连接铜由 PCB 生成器（MPB）画并在 MAS `connections[].length` 写入，**MKF 没有平面线圈的引线模型，也不会自行编造**；若平面绕组缺少 `connections[].length` 会抛 `runtime_error`；并明确 “**Layer-to-layer vias are not part of this length (their resistance is not modelled here yet)**”（[L40-L66](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingOhmicLosses.cpp#L40-L66)）。
- 平/箔片导体的匝长：`calculate_turn_conductor_length` 对 `RECTANGULAR/FOIL/PLANAR`（非环形）按直线带长 `calculate_band_length(turnLength, ±extent/2)` 处理，且仅支持轴对齐角度（[L205-L245](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingOhmicLosses.cpp#L205-L245)）。

> 对 PM-DOS 的含义：PM-DOS 目前把过孔桶阻解析后加；MKF 平面模型不覆盖过孔，且要求外部给连接长度。做 DC 交叉验证时，只能比较相同口径（同匝长/含或不含端子与过孔），或只比 `R_ac/R_dc` 比值（见 §3.5）。

### 3.2 平面/箔片交流趋肤模型（WindingSkinEffectLosses）

**实际选择逻辑**（[`WindingSkinEffectLosses.cpp#L98-L123`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingSkinEffectLosses.cpp#L98-L123)）：无显式覆盖且未启用用户自定义模型时，按线型映射：

| 线型 | 趋肤模型（默认映射） | 备注 |
|---|---|---|
| ROUND / LITZ | ALBACH | 圆柱 Bessel 解（含 Litz 束内邻近项） |
| **PLANAR** | **ALBACH** | 对平面/矩形/箔片取 `wireRadius = min(conductingWidth, conductingHeight)/2` 当量圆线（[L678-L692](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingSkinEffectLosses.cpp#L678-L692)）；源码注释承认该默认把平面走线当作“直径=厚度”的圆线，在交错平面案例 2 MHz 下对 OMFEM 偏 −36%（[L343-L351](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingSkinEffectLosses.cpp#L343-L351)） |
| **RECTANGULAR / FOIL** | **KUTKUT** | 见下 |

**KutKut 模型（MKF 中仅用于趋肤/2D 边缘效应）** — [`WindingSkinEffectLossesKutkutModel::calculate_turn_losses`，L1046-L1110](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingSkinEffectLosses.cpp#L1046-L1110)：

- 源码注释引用：N. H. KutKut, “A Simple Technique to Evaluate Winding Losses Including Two-Dimensional Edge Effects,” *IEEE TPEL* 13(5), Sep. 1998, doi `10.1109/63.712308`（代码注释写作 Eq. 30/31/32/35）。
- 几何：`PLANAR/RECTANGULAR/FOIL` 取 `b' = max(conductingHeight, conductingWidth)/2`，`a' = min(...)/2`（外接椭圆半轴）；`ROUND/LITZ` 取半径。
- 公式（代码逐行）：
  - `f_l = 3.22·ρ / (8·μ0·b'·a')`
  - `f_h = π²·ρ / (4·μ0·a'²) · K(k)^(-2)`，`k = sqrt(1 − (a'/b')²)`，`K = comp_ellint_1(k)`（第一类完全椭圆积分）
  - `F_r = [1 + (f/f_l)^2 + (f/f_h)^5.5]^(1/11)`，`α=2, β=5.5, γ=11`
  - 返回增量损耗 `(F_r − 1)·P_dc_turn`
- 注释声称 2D 修正相对 1D 可增收 85%（这是源码注释的转述，本任务未复算论文/未验证）。
- 注意：该模型是**孤立导体的低/高频渐近拟合**，不含外部邻近场，不含层间耦合；源码注释在宽度分格并行支路场景下会改用 FERREIRA 以避免与分格边缘损耗重复计入（[L343-L351](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingSkinEffectLosses.cpp#L343-L351)）。

### 3.3 平面/箔片交流邻近模型（WindingProximityEffectLosses）

- 工厂/枚举中的模型（[`Models.h#L107` 起](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/Models.h#L107)，错误消息列出全集 [`WindingProximityEffectLosses.cpp#L348-L350`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingProximityEffectLosses.cpp#L348-L350)）：`ROSSMANITH, WANG, FERREIRA, ALBACH, LAMMERANER, DOWELL, XI_NAN, WOJDA, SULLIVAN, BARTOLI, VANDELAC, MARTINEZ, EWALD, WANG_STACKED` —— **没有 KUTKUT**。
- 线型默认（legacy `get_model`，[L368-L395](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingProximityEffectLosses.cpp#L368-L395)）：ROUND/LITZ → FERREIRA；**PLANAR/RECTANGULAR/FOIL → WANG**。
- 各模型来源（均以源码头注释为准）：
  - **WANG**：Xiaohui Wang, “Improved Analytical Calculation of High Frequency Winding Losses in Planar Inductors,” ECCE 2018（[`WindingProximityEffectLosses.h#L93-L110`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingProximityEffectLosses.h#L93-L110)）；宽度采样 `widthsample/fullwidthsample`，用于平面/扁平导线。
  - **MARTINEZ**：MKF 自有“场排除（field exclusion）”模型（ABT #1188），源码给出推导与验证说明（[#L205-L308](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingProximityEffectLosses.h#L205-L308)）：把导体截面的高频外问题近似为同半轴椭圆，表面场 `H_s(v)=H0(a+b)|cos v|/sqrt(a²sin²v+b²cos²v)`，`P = 1/2·(ρ/δ)∮H_s²dl`；低频为电阻受限 `ω²` 项；两段按各场分量分别用谐波平均桥接；并叠加叠层导体的“集体排除”互相反应数 `n_k`（`calculate_stack_sharing_numbers`）与宽度分格（`FlatTurnCells`）。源码注释给出的验证：对 2D FEM 体育场形截面 0.94–1.08（中位 0.99，2:1 纵横比、两方向、10 kHz–1 MHz；本任务未复核）。
  - **EWALD**：T. Ewald & J. Biela, EPE'23 ECCE Europe, doi `10.23919/epe23ecceeurope58414.2023.10264392`；闭式 `P_ext = ρ·Re[ψ_x H_x² + ψ_y H_y²]`，`ψ_x=γw·tanh(γh/2)`、`ψ_y=γh·tanh(γw/2)`、`γ=(1+i)/δ`；源码注明其“表面场均匀”简化去掉边缘拥挤，作者表 I 低估 −12%…−23%，故在 MKF 仅作 benchmark（[#L177-L203](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingProximityEffectLosses.h#L177-L203)）。
  - **FERREIRA / ALBACH / DOWELL / LAMMERANER / ROSSMANITH**：分别对应 Ferreira 1994、Albach《Induktivitäten in der Leistungselektronik》、Dowell 1966、Lammeraner《Eddy Currents》、Rossmanith 2011（见同名头文件注释与工厂实现）。
- **模型组（WindingLossesModelSets）** —— [`WindingLossesModelSets.cpp#L23-L115`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingLossesModelSets.cpp#L23-L115)：

| 模型组 | 场模型 / 边缘场 | 平面/扁平邻近 | 源码备注（摘录） |
|---|---|---|---|
| `LEGACY_DEFAULT` | 按线型（平面/箔片走 BINNS_LAWRENSON）+ ROSHEN | WANG | 历史默认；已知局限包括残余间隙无场、镜像格含净电流、扁平匝电流重复计入 |
| `MARTINEZ` | BINNS_LAWRENSON + MMF_BOUNDARY | MARTINEZ（平面/矩形/箔片） | **单窗默认组**；源码注释：2026-11-15 对 2D OMFEM 213 个值，round 5%、foil 5%、planar 9% 平均误差，73% 在 10% 内、91% 在 20% 内（未独立复核） |
| `NEUTRAL_WINDOW_WANG` | 同上 | WANG | 对照用 |
| `SULLIVAN_GAP` | LAMMERANER + SULLIVAN | —（仅 round/litz） | 未逐匝验证 |
| `AXISYMMETRIC` | ALBACH + ALBACH | —（仅 round/litz） | 未逐匝验证，ALBACH 间隙拟合常回退 ROSHEN |
| `TOROID` | BINNS_LAWRENSON + ROSHEN | MARTINEZ | 环形默认组 |
| `MULTI_WINDOW` | 每窗镜像格 + ROSHEN | MARTINEZ | 多窗默认用 MARTINEZ |
| `DOWELL_1D` | DOWELL + ROSHEN | DOWELL | 源码原文：“Legacy baseline only: a 1-D infinite-layer approximation. **Never use it as a reference.**” |
| `EWALD_BENCHMARK` | 中性窗 + EWALD | EWALD | “Benchmark only”，对 2D FEM 0.17–1.15（中位 0.44） |

- **默认模型组解析**（[`Defaults.h#L17-L35`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/Defaults.h#L17-L35)、[`WindingLossesModelSets.cpp#L288-L334`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingLossesModelSets.cpp#L288-L334)）：默认场模型 `ALBACH`、边缘场 `ROSHEN`；在默认场配置且未启用用户模型时，单矩形窗/圆柱单窗 → `MARTINEZ`，环形 → `TOROID`，多窗 → `MARTINEZ`，无窗框（drum/rod/molded 等）或存在第二跨（横柱绕组）→ `LEGACY_DEFAULT`。`Settings.cpp` 里仍保留 `_windingSkinEffectLossesModel=DOWELL`、`_windingProximityEffectLossesModel=FERREIRA`（[L54-L59](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/support/Settings.cpp#L54-L59)），但只在 `CUSTOM` 路径（启用用户自定义损耗模型，或改动默认场/边缘场配置）下生效；读代码时不能只看这一段。

### 3.4 2D PEEC 绕组损耗引擎（MKF 的 L1.5/L2 桥梁）

[`WindingLossesPeec2D.h#L10-L136`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingLossesPeec2D.h#L10-L136) 描述了一个与 FEMM 无关的解析 2D PEEC：每匝截面剖分为矩形单元，每单元一个复电流未知量；闭式 2D 部分电感耦合（发散对数项被电流约束吸收，不计算）；磁芯用 `(2M+1)(2N+1)` 镜像格（同一镜像权重与窗口边框）；功能气隙用载有每谐波气隙 MMF 的“虚拟导体”；每谐波解 `[Z, C^T; C, 0]` 系统得单元电流；损耗 `Σ 0.5·R_cell·|I_cell|²·turnLength`（峰值约定）。输出仍按 MAS 口径拆成 ohmic/skin/proximity：每匝再解一次孤立问题，`skin = isolated − dc`，`proximity = full − isolated`。
- 适用范围（源码明确，范围外抛错不回退）：仅同心窗口；ROUND/RECTANGULAR/FOIL/PLANAR（Litz 走解析）；每绕组单支路（多支路均流为 TODO）。
- 注释引用方法：Kovacevic-Badstuebner et al., “A Fast Method for the Calculation of Foil Winding Losses,” ECCE Europe 2015；注释声称原文对照 Maxwell2D −0.12%、对带气隙箔片 E 型电感量热 −6%/+2.7%/+16%（**未独立复核**）。
- 注释给出一段重要的物理局限说明：解析管线（场叠加 + 采样）不给导体未知量，邻近匝之间既不屏蔽也不重新分配电流，是“箔片贴气隙”失效的结构性原因（OMFEM R_ac/R_dc 11–21 而 kernels 仅 1.3–2.0，ABT #836）；PEEC 通过求解电流分布缓解这一点。
- 可借鉴：PM-DOS 的 L1.5 可以从“单箔片精确 1-D + KutKut 2D 边缘修正 + 宽度分格电流重分配”这一最小版本开始，不必先上完整 PEEC。

### 3.5 是否提供可独立测试的参考数据/模型

| 类型 | 实际内容 | 可用性判断 |
|---|---|---|
| 夹具（inputs+outputs） | `tests/testData/` 有大量平面/箔片 MAS JSON，例如 `planar_proximity_losses_1..3.json`、`planar_fringing_losses.json`、`planar_10_layers.json`、`Test_Winding_Losses_One_Turn_Planar_Sinusoidal_Fringing.json`（1 匝 planar 0.20879 mm × 20 mm，室温 25 °C，0.5 MHz，`outputs[0]` 含 `windingLosses: 237.598…` W 及逐层 ohmic/skin/proximity 谐波表）、`Test_Winding_Losses_Sixteen_Turns_Planar_*`、`abt2384_pq3540_dab_interleaved_foil.json`、`bug_3d_foil_2kw_ih.json` 等 | **可作输入几何/字段参照**；`outputs` 为 MKF 自身快照，源码明确说 “snapshot — tracks the model, not ground truth”（[TestWindingLosses.cpp#L1259-L1264](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/tests/TestWindingLosses.cpp#L1259-L1264)），**不能当独立真值** |
| 独立参考值（OMFEM 2D） | 直接写在测试源码里的 `R_ac/R_dc` 表。例：1 匝平面 `Test_Winding_Losses_One_Turn_Planar_Sinusoidal_Fringing` 的 20 个频点值（10 kHz `3.0706`、100 kHz `6.7460`、500 kHz `13.6169`、1 MHz `19.6974`、1.5 MHz `24.4477`…；注释：参考 OMFEM-1588 build-efa5113 的 2D OMFEM（MAS 导出、22 °C、含边缘场，1.5 mm 气隙见夹具），且按 `L+2πu` 匝长修正；[L1275-L1304](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/tests/TestWindingLosses.cpp#L1275-L1304)）；16 匝平面/箔片 E42 等更多表 | **可作 L1/L1.5 对照基准**，但必须用 MAS JSON 原几何（场/气隙/温度/铜材）在 MKF/PyOpenMagnetics 或自建模型上重算；这些测试断言的也是 `R_ac/R_dc` 而非瓦数，因为 OMFEM 2D 每匝记 2×磁芯深度而 MKF 用真实平均匝长，瓦数差匝长比 |
| Python 可执行参考模型 | PyPI `PyOpenMagnetics 1.8.0`（MIT，2026-12-20，win_amd64 cp310–cp314 wheel）；`PyMKF 0.9.45`（2025-11，较旧） | 理论上可在独立 venv 中复算 MKF 输出；本任务**未安装/未运行**（`UNVERIFIED`）；且旧 PyMKF 轮子未必包含 `main@77c5c11` 的 MARTINEZ/PEEC 最新实现，应核对 `__mkf_commit__` |
| 文档公式 | `docs/models/winding-losses.md` 的 Dowell 公式为 `F_R=(ξ/2)[(sinhξ+sinξ)/(coshξ−cosξ)]`（ξ=h/δ），对 m=1 与 PM-DOS 恒等，但该页模型选择表（“Foil: Dowell/Dowell”、“Kutkut: litz 1996”）与源码不一致 | 仅作背景，**以源码与论文为准** |

### 3.6 MKF 仓库内文档 ↔ 代码漂移（务必以 commit 源码为准）

| 项 | README / docs 说法 | `main@77c5c11` 实际代码 |
|---|---|---|
| 平面趋肤模型 | README：“Rectangular/Planar: KUTKUT” | `PLANAR → ALBACH`；`RECTANGULAR/FOIL → KUTKUT`（`WindingSkinEffectLosses.cpp:110-119`） |
| 箔片邻近模型 | README：“Foil: FERREIRA” | 邻近工厂枚举无 KUTKUT/FERREIRA 默认；`FOIL → WANG`（legacy）或 `MARTINEZ`（MARTINEZ 组） |
| 默认模型 | docs：按线型 Dowell/Dowell 等 | 单窗默认 `MARTINEZ` 模型组（MARTINEZ 场 + MARTINEZ/FERREIRA 邻近），`DOWELL_1D` 仅遗留基线 |
| KutKut 引用 | docs 写 KutKut 1996 “AC resistance of planar power inductors”（litz 段落） | 代码注释引用 KutKut 1998 TPEL 13(5) “A Simple Technique to Evaluate Winding Losses Including Two-Dimensional Edge Effects”，doi `10.1109/63.712308`；README 链接则为 doi `10.1109/63.712319` |
| Albach 文献 | docs 写 Albach “Calculating core losses in transformers”（IEEE T-Mag 2011） | 代码注释引用 Albach《Induktivitäten in der Leistungselektronik》教材 + IEEE TPEL 2011（`10.1109/tpel.2011.2143729`） |

---

## 4. MAS（PSMA/MAS，Apache-2.0，VERSION 3.2.0）平面/箔片数据模型

来源：`main@943e049`；schema 方言 JSON Schema draft 2020-12（README）；以下均为实际读取内容。

### 4.1 线材（wire）字段

- 线型枚举：`round | litz | rectangular | foil | planar`（[`schemas/magnetic/wire.json#L23-L36`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire.json#L23-L36)）。
- `basicWire.json` 公共字段（[L1-L74](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire/basicWire.json#L1-L74)）：`name`、`type`、`standard`（`IEC 60317 | NEMA MW 1000 C | IPC-6012`）、`standardName`、`manufacturerInfo`、`conductingArea`（m²，用于圆角等面积修正）、`numberConductors`、`material`（线材对象或名称）、`coating`（对象或名称）、`provenance`（可选，逐字段来源/URL/读取日期/核实程度）。必填仅 `type`。
- `planar.json`（[L1-L43](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire/planar.json#L1-L43)）：在 `basicWire` 上增加 `conductingWidth`、`conductingHeight`、`outerWidth`、`outerHeight`（均为 `dimensionWithTolerance`，单位 m）；**必填仅 `conductingHeight`**；通过 `if type=="planar" then true else false` 判别；`unevaluatedProperties:false`。
- `foil.json`（[L1-L43](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire/foil.json#L1-L43)）：字段与 planar 相同；**必填仅 `conductingWidth`**；判别 `type=="foil"`。
- **字段语义陷阱（读样例与文档得到）**：
  - 箔片样例 `samples/magnetic/wire/foil/foil_0.02_0.0001.json`：`conductingHeight.nominal=0.02 m`（箔宽 20 mm），`conductingWidth.nominal=0.0001 m`（箔厚 0.1 mm）。但 `docs/magnetic/wire.md` 对 foil 的文字条目写成“Width = 水平/A 尺寸、Height = 垂直/B 尺寸”（同一文档下方的 foil JSON 例子却是 `conductingHeight=0.02、conductingWidth=0.0001`），文字与样例/数据不一致；**以样例数值与 MKF 消费代码为准**（MKF KutKut/Wang 都取 `min/max(width,height)` 兜底，所以 MKF 内部不依赖命名方向，但 PM-DOS 读 MAS 时必须按“箔片：height=宽、width=厚”解析并记录来源）。
  - 文档“Rectangular”段写明 rectangular 可表示 strip、方线以及**平面磁性的 PCB 走线**；`planar` 是独立新线型（用于 `examples/09_planar_xfmr_er2510_3c94.json`，见 §4.2）。
  - 平面样例绕组：`Primary` 15 匝 1 并、`conductingHeight=0.00031318`、`conductingWidth=0.001`、`outerHeight/Width` 同值、`standard=IPC-6012`、`standardName="9 oz."`；`Secondary` 4 匝 3 并、`conductingArea=3.47975e-07`、`278.38 µm × 1.25 mm`、`8 oz.`（[example#L8327-L8376](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/examples/09_planar_xfmr_er2510_3c94.json#L8327-L8376)）。
- 铜材料数据（[`data/wire_materials.ndjson#L1`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/data/wire_materials.ndjson#L1)）：`resistivity {referenceValue: 1.678e-08, referenceTemperature: 20, temperatureCoefficient: 0.004041}`、`permeability≈0.999994`、`density 8890`、`specificHeat 385.2`，密度等带 NIST/CDA `provenance`。与 PM-DOS `1.724e-8 / 0.00393` 的差异必须显式对齐或记录偏差（20 °C 时电阻率差约 +2.74%）。

### 4.2 线圈（coil）与平面/PCB 描述

- `coil.json`：`functionalDescription[]`（绕组名、匝数、并数、隔离侧、导线等）；`layersDescription[]`（层名、类型、所属 section、朝向、对齐、`dimensions`、`coordinates`、填充率、绕组风格等）；`turnsDescription[]`（每匝含 `winding`、`parallel`、`layer`、中心线 `length`（m）、`coordinates`）；`groupsDescription[]`（组/PCB 窗口）。
- `turnsDescription[].length` 是中心线长度（[coil.json#L145-L148](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/coil.json#L145-L148)）；MKF 平面端子连接长度另从 `connections[].length` 读取。
- **RFC 0012（已接受，2026-09-03）`coil.groupsDescription[].pcb`**（[proposals/0012-planar-pcb.md#L1-L115](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/proposals/0012-planar-pcb.md#L1-L115)）：可选对象，仅 `group.type=="printed"` 允许；含 `vias {diameter, drillDiameter, type: through|blind|buried}`、`designRules {trackToTrack, coreToTrack, viaToVia, viaToTrack, copperToEdge?, holeToHole?, holeToCopper?}`、`outline {width, depth, cornerRadius?, coreCutoutClearance?}`、`outerDielectric {topThickness, bottomThickness, material?}`、`terminals[]`（`winding/type/diameter/metric/gender/mounting/pad...`）。这正是 PM-DOS 关心的平面过孔/间距/板框字段的官方落点。

### 4.3 输出 schema：`outputs.windingLosses`

来源：[`schemas/outputs.json#L58-L147`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/outputs.json#L58-L147) 与 [#L724-L773](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/outputs.json#L724-L773)。

- `windingLossesOutput`：`origin`、`methodUsed`（必填三项：origin、methodUsed、windingLosses）、`currentPerWinding`（operatingPoint 引用）、`currentDividerPerTurn[]`、`temperature`、`windingLosses`（总损耗 W，≥0；“无电流时为 0”）、`windingLossesPerTurn[]`、`windingLossesPerLayer[]`、`windingLossesPerSection[]`、`windingLossesPerWinding[]`、`resistanceMatrix[]`（`scalarMatrixAtFrequency` 列表）、`dcResistancePerTurn[]`、`dcResistancePerWinding[]`。
- `windingLossesPerElement`：`name`、`ohmicLosses {origin: manufacturer|measurement|simulation, methodUsed?, losses}`、`skinEffectLosses` 与 `proximityEffectLosses`（`windingLossElementPerHarmonic`，引用 PEAS `lossElementPerHarmonic.json`）。
- 与 PM-DOS 的映射建议：PM-DOS 现有 `Param(unit, provenance)`、L0–L4 tier 与 `schema_version` 可直接把 MAS `origin`（manufacturer/measurement/simulation）作为外部互操作字段；但 PM-DOS 的 L0–L4 更细，导出时应保留自身 tier，不反向降级为 MAS 三值。

---

## 5. Dowell 公式跨仓库比对

### 5.1 统一记号

令 `δ = sqrt(ρ/(π f μ0 μr))`，`Δ = h/δ`（h 为箔厚/导体厚度，单位 m），`t1(x)=(sinh x+sin x)/(cosh x−cos x)`，`t2(x)=(sinh x−sin x)/(cosh x+cos x)`。

- **PM-DOS**（`engine.py:60-87`）：`F_R = Δ[t1(2Δ) + (2/3)(m²−1)t2(Δ)]`。
- **power-design-toolkit**（`llc_design/magnetics/dowell.py:23-77`）：`_dowell_terms(Δ,n,p)` 先 `Δ_n=Δ√n`，`skin=Δ_n·t1(Δ_n)`，`proximity=Δ_n·(p²−1)/3·t2(Δ_n)`；`dowell_kpn = skin + proximity`。与 PM-DOS 逐项一致（`(2/3)(m²−1)` ≡ `2(m²−1)/3`）。额外函数：`dowell_optimum_delta(D,p,trT)`（矩形波 Eq.6.75：`Δopt=(π²D(1−D)/(3(5p²−1)/15))^0.25`；梯形波 Problem 6.4/6.7）、`dowell_stack_loss`（`termination_resistance_fraction=0.03` 默认、FFT 到 `max_harmonic=15`、按 `skin/proximity/dc/term` 拆分；[L80-L262](https://github.com/yangshuai2022-star/power-design-toolkit/blob/34d151ba2bd1396046abbba8e0449998b0db2485/llc_design/magnetics/dowell.py#L80-L262)）。
- **FBW-open**（[`winding_loss.py#L28-L49`](https://github.com/woutershans/FBW-open/blob/252c7c85dabcaf6904393ac2c2ddeb6680109f31/fbwmt/toolbox/winding_loss.py#L28-L49)）：`ξ = yt/δ`，`fr = 0.5·ξ[t1(ξ) + (2|m|−1)² t2(ξ)]`。调用处 `m_avg=1.0`、`fr_fringe=1.5`（[`design.py#L243-L247`](https://github.com/woutershans/FBW-open/blob/252c7c85dabcaf6904393ac2c2ddeb6680109f31/fbwmt/design.py#L243-L247)）。
- **MKF**（`WindingSkinEffectLosses.cpp:1149-1161`）：`M'(ζ)=ζ·t1(2ζ)`（m=1）与 `D'(ζ)=Re[2αh·tanh(αh/2)]`（`WindingProximityEffectLosses.h:329-331`），注释写 `F_R = M' + (m²−1)/3·D'`（Eq. 10）；仅在 `DOWELL_1D` 组使用。

### 5.2 数值比对（本轮纯公式代入；铜 `ρ=1.724e-8 Ω·m`、`f=1 MHz`、`h=70 µm` → `Δ≈1.0592`）

| 层数 m | PM-DOS `dowell_foil_factor` | power-design-toolkit `dowell_kpn(Δ,1,m)` | FBW `get_fr_dowell_pcb(70e-6, δ, m)` | 一维精确解（仅 m=1）`Re[z·coth z]` |
|---|---|---|---|---|
| 1 | 1.10681 | 1.10681（同式） | 1.10681 | 1.10681 |
| 2 | **1.50615** | 1.50615（同式） | 1.90549 | — |
| 3 | 2.17172 | 2.17172（同式） | 3.50286 | — |
| 4 | 3.10352 | 3.10352（同式） | 5.89891 | — |
| 8 | 9.49299 | 9.49299（同式） | 23.46995 | — |

- 代数关系：`0.5ξ[t1(ξ)+t2(ξ)] = ξ·t1(2ξ)`，故 FBW 的 m=1 与 PM-DOS m=1 恒等；m>1 时 FBW 多出的邻近项为 `2m(m−1)ξ·t2(ξ)`，而 PM-DOS/经典式为 `(2/3)(m²−1)Δ·t2(Δ)`，两者仅在 m=1 相等（m=2 时为 4 vs 2 倍系数结构）。
- 结论：**PM-DOS 与 power-design-toolkit 属同一经典 Dowell 约定（Δ=h/δ），FBW-open 的 m>1 分支不是同一约定/同一公式**。若未来看到文献/代码用 `ξ` 或 `(2m−1)²`，必须先确认 ξ 是否等于 `2Δ` 以及层数定义（物理层 vs 有效层）。
- PM-DOS 测试点 `70 µm/1 MHz/m=2 → 1.50615` 在本轮公式代入中复现（`tests/test_dowell.py:31-34`）。

### 5.3 公开测试向量/标准案例的可复现性

| 来源 | 是否标准向量 | 复现所需 | 风险/限制 |
|---|---|---|---|
| PM-DOS `tests/test_dowell.py` | 否（自测）；含精确解析性质（大 Δ 极限、与层模型一致） | 仓库内直接可跑 | 仅覆盖 1-D 经典块 |
| power-design-toolkit `llc_design/tests/test_advanced_magnetics.py:77-164` | 否；自洽（FFT 波形积分 vs `dowell_kpn`，容差 2%），另有最优厚度凹谷与 0.3 mm/100 kHz/p=4 的“>2×”弱断言 | Python + numpy | 不是独立基准；GPL 仓库本任务未执行 |
| MKF `tests/TestWindingLosses.cpp` | **部分是**：平面/箔片 `R_ac/R_dc` 表来自 2D OMFEM（外部求解器），写在断言里 | PyOpenMagnetics 或自建读取器加载同目录 MAS JSON；需匹配场/气隙/Roshen 边缘场、温度、匝长口径 | 表值散落源文件；OMFEM 本身不在仓库；默认模型组/版本变动会影响结果；夹具 `outputs` 是 MKF 快照，不能当真值 |
| FBW-open `data/` | 实验/3D FEA 数据：`ansys_fr_vs_freq_{fbw,int}.tab`（`oz, Freq[kHz], SolidLoss[W]`，各 858 行）、`exp_lrc_dut{1..3}_{int,fbw}.csv`（100 Hz–1 MHz 约 502 点 `RS[ohm], LS[H]`）、`exp_scope_*`、`exp_thermal_llc.csv`、`opt_*` 等（MIT） | 下载/克隆仓库后用 pandas 读取 | 对象是矩阵变压器/PCB 类绕组，**不是 PM-DOS 的平面铜箔 coupon**；只能作为外部挑战集/方法参考，不能直接进 PM-DOS L2 训练集 |
| junyunPE 等 | 数据集 CSV（3C94/N87 等） | — | 无许可证，不采用 |

**判断**：目前没有“拿来即用”的 Dowell 标准公开向量库；最实际的做法是 PM-DOS 自建一组可追溯向量（精确 1-D 解 + 层解析交叉 + MKF OMFEM 钉值适配），并在文档中逐条注明来源 commit。

---

## 6. FEMM 相关仓库的具体可借鉴点

- **HVplanar（无许可证）**：`transformer_inductance.py::calc_inductance` 在 FEMM 磁问题中建导体块并加电路属性，求解后 `femm.mo_getcircuitproperties('phase_prim'/'phase_sec')`，取 `circ[1].real` 作串联等效电阻、`abs(circ[2]/circ[0])` 作电感；`initial_setup` 支持 `frequency` 关键字（docstring 写 6.78 MHz）；另支持静电场算耦合电容与护环/圆角修改（`electric_field_distribution.py`）。**只读参考，不复制**。
- **Keilomatico/Planar_Inductor_Toolbox（GPL-3.0）**：README 描述“平面 + 轴对称双仿真”：先在平面磁问题里以 1.5 MHz 单位电流求自/互感和耦合系数；再按所需纹波算电流波形并 FFT；对前 n 个显著谐波依次以**复数电流幅值与频率**运行 FEMM，记录每个磁芯矩形的复数 B；逐谐波铜损求和，反 FFT 得 B(t) 后用 iGSE 算磁芯损耗；最后用直流磁密/磁导率估 Hdc。实现见 `drawPlanarInductor.m`、`getInductancePlanar.m`、`simCustomCore.m`、`corelossSullivan.m` 及 `python_toolbox/` 同名移植。
- **py_magnetic_fem（GPL-3.0）**：`drawEcore.py` 中 `Material.set_magnetic_material` 封装 `mi_addmaterial` 参数；`Ecore/Icore` 生成折线多边形，`PCBwinding.drawEwinding` 按层数、匝数、匝距、铜厚画矩形并设 `mi_addcircprop` 正/负电路；纯几何/前处理脚本，无损耗后处理（grep 未见损耗计算）。
- **femmpy（GPL-3.0）**：`femm_file.polygon(verts, mat, circuit, turns, deg)`、`circuit(name, re, im, t)`、`generate(path)`、`solve()`、`save_plot()`；README 明确仅 Cartesian magnetostatic，TODO 列“更多形状/求解类型/轴向支持”。它写的是 xfemm 输入文本并调 `fmesher/fsolver`。
- **mutual_transformer（LGPL-3.0）**：MATLAB `run_me.m`/`f_goal.m` 用 LCR 开路+短路扫频数据拟合互阻抗模型；LTspice `.asc` 对比 Zpri/Zsec 开路与漏感场景；README 称传统 L-R 等效无法同时匹配开路与短路阻抗，互阻方法可（Mombello/Hesterman）。对 PM-DOS 的启发是“多端口复阻抗矩阵（含互阻）比单端口 R_ac 更完整”。
- **TherMOS（MIT 工具包 / 非商业 GUI）**：1-D 教程数据是 E 型变压器三路损耗（primary/secondary/core）到三处温度的加热曲线，含三个 OP；README 表：状态空间 MAE 2.02 K、MSE 4.28 K²、MAX 3.06 K，Foster 17.3/336.3/22.7；明确列出已知问题（2D POD 默认 Gth/Cth 数值偏差、结构函数收敛问题、DL 不支持 seq2seq）。仅与未来热耦合相关，不含电磁损耗模型。
- **power-electronics-mcp（EPL-2.0）**：`backends/femm.py` 是未实现桩（调用即 `RunnerError("FEMM backend is not implemented ...")`），`backends/openmagnetics.py` 通过 `import PyOpenMagnetics as PyOM`、`PyOM.load_databases({})` 使用 OpenMagnetics 做核心/绕组建模（注释版本 1.7.41）；其余有 `axi2d.py`、`elmer.py`、`litz.py`、`rac_ladder.py`、`coreloss.py` 等。它示范了“缺能力明确拒绝而非编造”的契约写法。
- **Ansyas（MIT）**：MAS→Ansys Maxwell/Icepak 自动化，配置项（弧段数、初始网格 1–5、最大误差 3%、最大 passes 40 等）在 README 可查；是未来 L3 从 MAS 输入接 Maxwell 的现成参考（未运行）。

---

## 7. 对 PM-DOS 的下一步建议（按优先级）

> 以下均为**建议**，本任务未改任何 PM-DOS 代码。

| 优先级 | 建议 | 具体落点/做法 | 风险与验收 |
|---|---|---|---|
| **P0** | **锁定 Dowell 约定并建“标准向量包”** | 在 `docs/theory/formulas.md` 与测试旁注明确 `Δ=h/δ`、`t1(2Δ)` 约定；把 `Re[z·coth z]`（m=1）、“70 µm/1 MHz/m=2 → 1.50615”、高 Δ 渐近与低 Δ 展开、以及 FBW m>1 差异（m=4 3.10352 vs 5.89891）写成可追溯向量/反例；每条标来源（论文式/仓库 commit/本轮数值代入） | 低风险；验收：新增向量与现有 `engine.py` 输出逐项一致，且不改动现有公式行为；错误约定不再能通过同名“Dowell”混入 |
| **P1** | **引入 KutKut（1998）2D 边缘效应作为 L1.5 单箔片解析模型** | 仅实现孤立矩形/箔片的 `Fr=[1+(f/fl)^α+(f/fh)^β]^(1/γ)`（α=2, β=5.5, γ=11；`fl, fh` 见 §3.2），作为 L1 与 L2 之间的“单层 2D 边缘修正”标签；显式声明**不含外部邻近场、不含多层/多匝耦合**；按 MIT 来源标注 MKF commit 与 KutKut 论文，不整段复制 C++ | 中风险：渐近式为经验拟合，不能替代邻近/气隙场；验收：对 MKF 夹具（如 0.20879×20 mm 单匝 planar）比较 `R_ac/R_dc` 趋势并记录偏差，不与 Dowell 结果混写为同一模型；仅在新模块/新 tier 标签中提供，默认不替换 L1 |
| **P1** | **用 MKF/MAS 做交叉验证（独立环境、只读输入）** | 在独立 venv 安装 `PyOpenMagnetics==1.8.0`（记录 `__mkf_commit__`/`__mas_commit__`）；选 MKF `tests/testData/` 的 2–3 个平面/箔片 MAS JSON，输出统一按 `R_ac/R_dc` 与每匝/每层拆分对比；铜参数先对齐 MAS（1.678e-8，α=0.004041）或换用同一 ρ；对比表写入 `artifacts/research/` 并在文档标注 `UNVERIFIED` 直到真实跑通 | 中风险：MKF 版本漂移（README/代码/夹具不一致）、平面默认 ALBACH 圆线近似、匝长口径（`L+2πu` vs 平均匝长）、PyPI 轮子与 main 不同步；验收：固定 commit/版本，复算并记录失败输出不丢弃；结果只作 L1/L1.5 对照，不进入 L2 训练集 |
| **P1** | **建立 MAS 兼容的平面/箔片导出/导入映射（不改现有 schema）** | 新适配层：PM-DOS 几何/材料 → MAS `magnetic.coil.functionalDescription[].wire{type: planar 或 foil, ...}`、`layersDescription`、`turnsDescription[].length`、`connections[].length`、`groupsDescription[].pcb`（RFC 0012）；输出参考 MAS `outputs.windingLosses` 字段命名（`methodUsed`、`origin`、`temperature`、逐匝/逐层/逐绕组损耗、`resistanceMatrix`、`dcResistancePerTurn`），保留 PM-DOS 自身 tier/provenance；用 JSON Schema 2020-12 做离线校验 | 中风险：field 语义方向（箔片 height=宽、width=厚；planar 必填 height）、MAS 3.2.0 仍在演进、`connections[].length` 需画线器/用户提供；验收：导出→schema 校验通过 + 字节级 SHA 记录；导入时对缺 `connections.length` 的平面绕组明确拒绝/降级而非猜值 |
| **P1** | **预研 FEMM 多端口 AC 耦合求解（新 adapter，不动现有 DC 适配器）** | 2D planar AC 磁问题（频率 f>0），每个绕组/端口用 `mo_addcircprop`；逐端口单位电流激励求复阻抗矩阵 `Z(f)`（`R_ii`、`L_ii` 与互阻/互感），`P=Re(I^H Z I)`；端口/层/匝分组可参考 HVplanar 的 `mo_getcircuitproperties` 读法与 Keilomatico 的逐谐波复数激励流程；保留 ASCII 暂存、求解元数据、KCL/互易/对称性后检 | 高风险：FEMM 磁问题 AC 解与 PM-DOS 现用电流场（`csolv`）是两套物理；2-D 挤出端部/过孔/气隙边缘场需额外解析或 3-D；无许可证/GPL 代码禁止复制；验收：仅在独立分支原型上跑通至少 2 端口空载/短路例子并对 `Z` 矩阵做互易与网格收敛检查，通过前不标 AC 能力 |
| **P2** | **建立公开数据/测试向量候选库（只收录许可清晰、可追溯条目）** | 候选：MKF `TestWindingLosses.cpp` 的 OMFEM `R_ac/R_dc` 表（适配成 PM-DOS 几何/铜材后作为 L1/L1.5 对照）；FBW-open（MIT）的 Ansys `SolidLoss` 与 LCR `RS/LS` 频扫作为“带端部/实测”外部挑战集；TherMOS 1-D 热数据留给后续损耗→温升研究；每条记录来源仓库、commit、许可、适用物理与限制 | 中风险：几何不匹配（FBW 为矩阵变压器而非 PCB 平面）、数据/温度/铜厚单位需人工核对；不得为凑数据把 L3/实测/文献值混入同一训练集；验收：候选表带 SHA256/许可列与“不进入 L2 训练集”声明 |
| **P2** | **磁芯损耗与波形后处理：对齐已有实现并补“谐波→B(t)→iGSE”链路** | 参考 MKF `CoreLosses`（iGSE 为默认回退之一）、FBW `core_loss.py`（Steinmetz `Pv=ks f^α B^β`、按温度插值/外推、Curie 截断）、Keilomatico 的“逐谐波复数 FEMM → 反 FFT 得 B(t) → iGSE”流程。**注：调研期间并行任务已新增 `src/planarmag/analytical/core_loss.py`（Steinmetz/iGSE/`fit_steinmetz`）与 `tests/test_core_loss.py`（mtime 见 §8）**，故本条改为：先只读复核该实现与上述公式/边界的一致性并补可追溯向量，再考虑接入波形/材料版本与 tier 标注；不重复造轮子 | 中风险：Steinmetz/iGSE 本身对非正弦波形有 35–40% 量级偏差（MKF 文档自报），材料参数来源多版本不一；不得用单一论文/材料参数推全系；验收：独立于铜损模块，输入波形/材料版本/SHA 全记录，未验证前标 `CANDIDATE/UNVERIFIED` |
| **P2** | **许可证与来源治理落地** | 维护一份“可参考/可复用/禁止复制”仓库清单（本表可直接作为初稿）：GPL/LGPL/无许可证（power-design-toolkit、femmpy、py_magnetic_fem、Planar_Inductor_Toolbox、mutual_transformer、HVplanar、junyunPE）只读；MIT（MKF、FBW-open、TherMOS 工具包、Ansyas、PyOpenMagnetics）保留版权声明；Apache-2.0（MAS、python-planar-magnetics）附 NOTICE/变更说明；EPL-2.0（power-electronics-mcp）不混入 | 低风险；验收：任何引入的代码/数据/公式在 PR 中附来源 URL + commit + 许可证 + 读取日期；`docs/research` 与本表同步更新 |

---

## 8. 未核实项与限制

- 未运行 FEMM（遵守任务约束），因此 §6 的 FEMM 用法均来自源码/README 阅读，不代表 PM-DOS 已实测其可用性。
- 未安装/执行 PyOpenMagnetics、PyMKF、MKF C++ 测试、Ansys、TherMOS 或任何候选仓库；所有“注释声称的精度/验证数字”均标为未独立复核。
- MKF `WindingLossesModelValidation.md` 在 `Defaults.h` 注释中被引用，但 `main@77c5c11` 的 `docs/` 树中未找到该文件（raw 读取也失败）；本文未使用其内容。
- GitHub raw 偶发 503，已重试或经 API contents 读取；个别超长 JSON 只读取了所需行段，未逐行审阅全部夹具输出。
- `docs/magnetic/wire.md` 对 foil 的 Width/Height 文字描述与样例 JSON 方向不一致；本文按样例数值 + MKF 消费代码取“height=箔宽、width=箔厚”，若未来 MAS 修订以新 RFC/CHANGELOG 为准。
- 本文所列数值比对（§5.2）为本轮用 Python 对公开公式做的代入，不是新求解器验证，也未写入仓库任何测试/代码。
- 调研期间工作区存在其他并行任务的文件改动（例如 `docs/research/github_planar_sources.md`、`src/planarmag/solvers/femm/adapter.py` 09:47 后由 544 行增至 753 行、新增 `src/planarmag/solvers/femm/coupled.py`、`src/planarmag/analytical/core_loss.py` 等）；本任务只新建了本文件，未触碰这些文件，§1 的 PM-DOS 基线只代表任务开始时读取到的 `engine.py` 与适配器 DC 物理范围（现行 `adapter.py` 仍自述为 DC current-flow，见 L1-L14、L535-L540）。

---

## 9. 主要链接（读取日期均为 2026-12-28）

- MKF：<https://github.com/OpenMagnetics/MKF>（commit [`77c5c11`](https://github.com/OpenMagnetics/MKF/commit/77c5c1149ac61f7981189b4bdfab683e1567d0b4)）
  - 趋肤/直流/邻近：[`WindingSkinEffectLosses.cpp`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingSkinEffectLosses.cpp)、[`WindingProximityEffectLosses.cpp`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingProximityEffectLosses.cpp)、[`WindingProximityEffectLosses.h`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingProximityEffectLosses.h)、[`WindingOhmicLosses.cpp`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingOhmicLosses.cpp)
  - 模型组与默认：[`WindingLossesModelSets.cpp`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingLossesModelSets.cpp)、[`Defaults.h`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/Defaults.h)、[`Models.h`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/Models.h)
  - 2D PEEC：[`WindingLossesPeec2D.h`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/src/physical_models/WindingLossesPeec2D.h)
  - 测试与夹具：[`tests/TestWindingLosses.cpp`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/tests/TestWindingLosses.cpp)、[`tests/testData/`](https://github.com/OpenMagnetics/MKF/tree/77c5c1149ac61f7981189b4bdfab683e1567d0b4/tests/testData)、[`docs/models/winding-losses.md`](https://github.com/OpenMagnetics/MKF/blob/77c5c1149ac61f7981189b4bdfab683e1567d0b4/docs/models/winding-losses.md)
- MAS：<https://github.com/Power-Supply-Manufacturers-Association/MAS>（commit [`943e049`](https://github.com/Power-Supply-Manufacturers-Association/MAS/commit/943e049fd51f17c55aaf1052dff1176b2cd43d5f)）
  - 线材 schema：[`wire.json`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire.json)、[`basicWire.json`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire/basicWire.json)、[`planar.json`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire/planar.json)、[`foil.json`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/wire/foil.json)
  - 线圈/输出/提案：[`coil.json`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/magnetic/coil.json)、[`outputs.json`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/schemas/outputs.json)、[`proposals/0012-planar-pcb.md`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/proposals/0012-planar-pcb.md)、[`examples/09_planar_xfmr_er2510_3c94.json`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/examples/09_planar_xfmr_er2510_3c94.json)、[`data/wire_materials.ndjson`](https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/943e049fd51f17c55aaf1052dff1176b2cd43d5f/data/wire_materials.ndjson)
- power-design-toolkit：[`llc_design/magnetics/dowell.py`](https://github.com/yangshuai2022-star/power-design-toolkit/blob/34d151ba2bd1396046abbba8e0449998b0db2485/llc_design/magnetics/dowell.py)、[`test_advanced_magnetics.py`](https://github.com/yangshuai2022-star/power-design-toolkit/blob/34d151ba2bd1396046abbba8e0449998b0db2485/llc_design/tests/test_advanced_magnetics.py)
- FBW-open：[`README.md`](https://github.com/woutershans/FBW-open/blob/252c7c85dabcaf6904393ac2c2ddeb6680109f31/README.md)、[`winding_loss.py`](https://github.com/woutershans/FBW-open/blob/252c7c85dabcaf6904393ac2c2ddeb6680109f31/fbwmt/toolbox/winding_loss.py)、[`core_loss.py`](https://github.com/woutershans/FBW-open/blob/252c7c85dabcaf6904393ac2c2ddeb6680109f31/fbwmt/toolbox/core_loss.py)、[`data/README.md`](https://github.com/woutershans/FBW-open/blob/252c7c85dabcaf6904393ac2c2ddeb6680109f31/data/README.md)
- HVplanar：<https://github.com/ocspro/HVplanar/tree/464b934ff7da9b954832044492c2b982a04c03f8>（无许可证）
- femmpy：<https://github.com/nikisalli/femmpy/tree/f94127dcaf4849236bd3645ad6b9bd66f9b60e09>
- py_magnetic_fem：<https://github.com/tinix84/py_magnetic_fem/tree/f3c172565b3728cce2e81b5245c864b38c45143c>
- TherMOS：<https://github.com/pascme05/TherMOS/tree/e3e927ca53abc4ea347979ba715302842f051aba>（`LICENSE` 分层许可）
- Planar_Inductor_Toolbox：<https://github.com/Keilomatico/Planar_Inductor_Toolbox/tree/4c0d3c3fb6e5135b80048c0b3e67ea4ca5372e7b>
- mutual_transformer：<https://github.com/tinix84/mutual_transformer/tree/da327024d1a2619fc4211c76b2f9feaf9941a90a>
- power-electronics-mcp：[`openmagnetics.py`](https://github.com/FhG-IISB/power-electronics-mcp/blob/5cb0fabeca22b64a998923658ec6510ee23c26d7/power_electronics_mcp/engine/magnetics/backends/openmagnetics.py)、[`femm.py`](https://github.com/FhG-IISB/power-electronics-mcp/blob/5cb0fabeca22b64a998923658ec6510ee23c26d7/power_electronics_mcp/engine/magnetics/backends/femm.py)
- PyOpenMagnetics / PyMKF：<https://github.com/OpenMagnetics/PyOpenMagnetics>、PyPI `PyOpenMagnetics 1.8.0`、`PyMKF 0.9.45`（仅 JSON 元数据查询）
- python-planar-magnetics：<https://github.com/dzimmanck/python-planar-magnetics/tree/1626c2940d6432e4818d3516cea5c1e323ef0b11>
- Ansyas：<https://github.com/WurthElektronik/Ansyas/tree/15242a639832dd9167c278a76b973047b2525996>
- junyunPE：<https://github.com/junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling/tree/01492ad42fec61a2c11c12e073d7278f7153a9d3>（无许可证）
