# Maxwell 3D 单铜块涡流/趋肤基准（模型 A）— `maxwell_3d_block_eddy`

- **日期（UTC）**：2026-12-28（本地运行 11:55–11:57 +08:00）
- **状态**：`UNVERIFIED_LIVE` — 真实求解完成（`analyze=True`、`setup.is_solved=True`、AEDT `Normal completion`、自适应 profile 脚注 `Adaptive Passes converged`），但**有一条后验检查未通过**：400 kHz 的 `R_ac/R_dc` 比一维孤立薄板解析高 **+41.7%**（容差 20%）。如实保留，不标 `VERIFIED_LIVE`。
- **硬件状态**：`NOT_RELEASED`（研究基准算例，不是 PCB 绕组/变压器/热/绝缘模型）
- **源数据层级**：`L3_MAXWELL_3D_LIVE`
- **紧凑数据**：`artifacts/maxwell_v012/maxwell_3d_block_eddy.json`（含全部原始量、报告量名、日志尾部、删除文件大小与 SHA-256）

## 1. 实际运行内容

| 项目 | 实测值 |
|---|---|
| 求解器 | Ansys Maxwell 3D，`solution_type="EddyCurrent"` 创建；运行期 `solution_type` 返回 **`AC Magnetic`**（AEDT 2026 R1 的同一涡流求解器） |
| 接口 | PyAEDT `ansys.aedt.core` 1.9.0，非图形会话 `non_graphical=True, new_desktop=True`，AEDT `2026.1` |
| 设计 | `EC_Block`（Python PID 10904；AEDT 进程 PID 16832，已在 `finally` 中释放并确认退出，无残留 `ansysedt.exe`） |
| 求解 | `analyze(setup="Setup_EC", cores=4)` 返回 `True`；`setup.is_solved=True`；求解耗时 **73.75 s**；耗时统计与日志见 JSON `solve` |
| 失败/异常 | 无求解异常；只有一条未通过的后验检查（见 §5） |

## 2. 几何、材料与激励约定

- **导体**：`cu_block`，`origin=[0,0,0] mm`，`sizes=[20, 5, 0.5] mm`（长 X = 电流方向，宽 Y，厚 Z）。
- **材料**：自定义 `copper_58e6`，`conductivity = 58e6 S/m`，回读 `58000000.0 S/m`。
- **空气域 `Region`**：`Absolute Offset` 偏置 `[+X=0, −X=0, +Y=6, −Y=6, +Z=6, −Z=6] mm` → 实测包围盒 `[0, −6, −6, 20, 11, 6.5] mm`。**±X 方向零偏置**是必需的：AEDT 报错 *“Illegal external terminal … must border the edge of the problem region”*，故两端面必须落在问题域边界平面上（见 §6 失败记录）。
- **激励**：两端面各加 `Current` 端子（`solid=True`，`amplitude="1A"`，`phase="0deg"`）：
  - x=0 面（face 10）：`swap_direction=False` → `Point out of terminal=False`（流入，`cu_block_I_in`）
  - x=20 面（face 12）：`swap_direction=True` → `Point out of terminal=True`（流出，`cu_block_I_out`）
  - 求解器消息 `Verify conduction path: Conduction path validate success`。
- **1 A 为峰值相量**（Maxwell AC Magnetic 约定），损耗为时间平均，故 `R_ac = 2·P/I_peak²`。该约定由 1 kHz 点与 R_dc 吻合到 **+0.10%** 佐证（若误用 RMS 约定，比值会翻倍成 2.001，明显违背 1 kHz 物理）。
- **涡流设置**：`eddy_effects_on(["cu_block"], enable_eddy_effects=True, enable_displacement_current=False)`，返回 `True`。
- **求解设置**：`Setup_EC`，`Frequency="400kHz"`（自适应网格频率）、`MaximumPasses=12`、`MinimumPasses=1`、`PercentError=1.0`、`PercentRefinement=25`、`UseHighOrderShapeFunc=False`；离散扫频 `SinglePoints`：1 kHz、10 kHz、100 kHz（`clear=False, save_all_fields=False`）；400 kHz 为 `LastAdaptive`。`cores=4`。
- **网格操作**：`skin_depth_mesh`：`skin_depth="0.105mm"`（约 400 kHz 铜趋肤深度）、`triangulation_max_length="1mm"`、`layers_number="2"`，作用于 `cu_block`。

## 3. 原始损耗与 AC 电阻结果

权威原始量为求解器 `*.sd` 文件 `EC_Block.results/DV45_SOL8_PD0_V0.sd` 中的 `SL(<W>)`（时间平均、SI 瓦特）。可用报告量（`AC Magnetic` 与 `EddyCurrent` 类别均返回）：`CoreLoss`, `SolidLoss`, `StrandedLoss`, `StrandedLossAC`, `StrandedLossR`（**无 `OhmicLoss`**）；实测非零报告量是 `SolidLoss`，`CoreLoss=0`。

- 均匀直流电阻：`R_dc = L/(σ·w·t) = 0.02/(58e6×0.005×0.0005) = 0.137931 mΩ`。

| 频率 | δ (mm) | t/δ | 原始 SolidLoss (W) | R_ac (mΩ) | R_ac/R_dc | 孤立板双面场 `Re[(z/2)coth(z/2)]` | 相对偏差 | 单面场 Dowell m=1 `Re[z coth z]` | 相对偏差 |
|---|---|---|---|---|---|---|---|---|---|
| 1 kHz | 2.0898 | 0.239 | 6.903330e-5 | 0.138067 | 1.0010 | 1.00002 | **+0.10%** | 1.00029 | +0.07% |
| 10 kHz | 0.6609 | 0.757 | 7.401266e-5 | 0.148025 | 1.0732 | 1.00182 | **+7.12%** | 1.02877 | +4.32% |
| 100 kHz | 0.2090 | 2.393 | 1.167804e-4 | 0.233561 | **1.6933** | 1.16894 | **+44.86%** | 2.35523 | −28.10% |
| 400 kHz | 0.1045 | 4.785 | 2.301492e-4 | 0.460298 | **3.3372** | 2.35523 | **+41.69%** | 4.78437 | −30.25% |

（`z=(1+j)·t/δ`；`R_ac/R_dc` 与 `R_ac` 由同一 `2·SL/I²` 得到。）

### PyAEDT 与原始文件的单位核对

`get_solution_data(expressions="SolidLoss", setup_sweep_name="Setup_EC : LastAdaptive", report_category="AC Magnetic")` 返回 `0.06903329885 / 0.07401265747 / 0.1167804199 / 0.2301492127`（1000× 于原始瓦特），即该构建下 AEDT 报告默认显示单位为 **mW**；与原始 `.sd` 的 `SL` 瓦特值逐点比值恒为 `0.001`（相对离散度 0）。同一调用中 `"Setup_EC : LastAdaptive"` 已涵盖全部 4 个频点，未出现独立的 `"Sweep"` 结果名。JSON 中同时保存了 PyAEDT 原值、原始 `.sd` 值、频率与单位核对结果；**未把 mW 数值当作 W 使用**。

### 磁场边界条件判定与解析对照分析

- **两种一维参考**（满足协调方约定）：
  1. 孤立铜板两侧对称场（H=±K/2，完整单导体 Maxwell 3D 算例）：`F_R = Re[(z/2)·coth(z/2)]`，高频极限 `Δ/2 = t/(2δ)`。
  2. 单面场（背面 H=0、正面 H=K，Dowell m=1）：`F_R = Re[z·coth(z)]`，高频极限 `Δ = t/δ`（在高频恰为孤立板的两倍）。
- **本模型的磁场类别**：完整铜块置于真空中（无高磁导率背板/镜像/对称半模型），且导体、Region（y∈[−6,11]、z∈[−6,6.5]）关于铜块中平面（y=2.5、z=0.25 mm）对称；`+x` 电流激励下中截面宽面磁场反对称（上下面等值反向），属于**孤立板双面场**类。因此主参考取 `Re[(z/2)coth(z/2)]`；单面场公式仅作对照，**不能**拿本模型直接与单面场对照后宣称“偏差 2 倍 / 100%”。
- **实测与解析对比**：1 kHz 吻合 R_dc（+0.10%），验证了单位、电流幅值约定与直流尺度；10 kHz 起开始高于孤立板一维解（+7.1%）；100 kHz 与 400 kHz 分别高 **+44.9% / +41.7%**。作为对照，FEM 值落在两种一维参考之间（100 kHz：1.169 < 1.693 < 2.355；400 kHz：2.355 < 3.337 < 4.784），并不能被单面场公式解释（仍低 28–30%）。
- **偏差来源（对照实验 + 推断）**：为区分“有限长度/端面馈电效应”和“横截面有限宽度/边缘效应”，用同一脚本跑了两个控制算例（JSON 均在 `artifacts/maxwell_v012/`，状态均为 `UNVERIFIED_LIVE`，因为同样超出 20% 解析容差）：

| 控制算例 | 几何 / 频率 | 原始 SolidLoss (W) | R_ac/R_dc | vs 孤立板双面场 | vs 单面场 Dowell m=1 | 说明 |
|---|---|---|---|---|---|---|
| 基线 A | 20×5×0.5 mm, 100 kHz | 1.167804e-4 | 1.6933 | +44.86% | −28.10% | 长度 20 mm |
| 长度加倍 `maxwell_3d_block_length40_control_100khz` | 40×5×0.5 mm, 100 kHz | 2.311936e-4 | 1.6762 | +43.39% | −28.83% | 长度加倍仅使比值 −1.0% → **长度/端面效应很小，不是主因** |
| 减薄 5× `maxwell_3d_block_thin_control_1p6mhz` | 20×5×0.1 mm, 1.6 MHz（Δ=1.914） | 5.838695e-4 | 1.6932 | +57.91% | −5.88% | w/t=50；Δ 不同，不能直接与基线数值并列 |

  - 长度加倍几乎不改变比值（1.693→1.676），说明 +42–45% 的超出不是 20 mm 有限长度/端面馈电造成，而是**横截面二维效应**（5 mm 有限宽度、w/t=10 的导体自场在宽度方向上的边缘电流集中 / edge effect，加上一维薄板解忽略横向场分量）。减薄控制（w/t=50）在 Δ=1.914 下仍得到 1.693（比孤立板解 +58%，但贴近单面场解 −5.9%），说明两种一维公式在有限宽度下都不能精确描述该算例，且该算例处于两者之间、更接近孤立板绝对量级。
  - **证据边界**：未导出表面电流密度场图，因此“边缘电流集中是主因”属于基于两个控制算例的**推断**，不是直接观测；本任务不把它标成已验证机理解释。`UNVERIFIED_LIVE` 的原因正是“真实求解完成，但与孤立板一维参考的偏差超过预设 20% 容差”，而不是求解失败或结果不可用。

## 4. 网格、收敛与日志

| 项目 | 值 |
|---|---|
| 最终网格（`export_mesh_stats`） | 总单元 **26131**；`cu_block` **11981** tets，`Region` 14150 tets；铜内最小边长 0.238 mm、RMS 0.701 mm |
| 自适应迭代（`*.profile`，`EC_Block.results/DV45_S6_V0.profile`） | Pass 1→5 四面体数：10544 → 13233 → 16607 → 20832 → **26131** |
| 收敛判据 | AEDT 无 `Adaptive Passes did not converge` 警告；profile 脚注 `Adaptive Passes converged`；`PercentError=1.0`（能量类判据） |
| 索引型 `*.sd` 损耗表（`DV45_SOL7_PD0_V0.sd`，首列 1..N 是解/迭代索引而非频率，原值记录于 JSON `indexed_loss_table_entries`） | 1.88814e-4 → 2.05881e-4 → 2.14227e-4 → 2.25002e-4 W（单调上升），第 5 行 1.16780e-4 W 等于 100 kHz 扫频解；最终 400 kHz 解 **2.30149e-4 W** 比前一个 400 kHz 量级值（2.25002e-4 W）仍高约 **+2.3%** → 求解器自适应判据（能量类）收敛，但**损耗量本身仍有约 2–3% 量级的网格敏感度**；该不确定度远小于 +42–45% 的解析偏差。索引行与 adaptive pass 的一一对应关系未由官方文档确认，仅按原始值记录 |
| 可用报告量 | `CoreLoss`=0，`SolidLoss`=非零（唯一实际损耗报告量）；`OhmicLoss` 不存在（`get_solution_data` 返回不可用） |
| 日志尾部 | 见 JSON `solve.log_tail` 与 `solve.aedt_messages` |

## 5. 后验检查

| 检查 | 结果 |
|---|---|
| `solve_completed` | 通过（`analyze=True`，`is_solved=True`） |
| `normal_completion_message` | 通过（`Normal completion of simulation`，无 `[error]`） |
| `adaptive_mesh_converged` | 通过（无未收敛警告；profile 脚注为真；5 个 pass 记录） |
| `mesh_statistics_captured` | 通过（总 26131 单元，`cu_block` 11981 tets） |
| `raw_loss_points_complete` | 通过（4 个频点齐全，原始 `SL` 正值且一致） |
| `pyaedt_sd_unit_crosscheck` | 通过（PyAEDT 值 = 原始 W × 1000，mW 显示单位） |
| `r_ac_non_decreasing_with_frequency` | 通过（R_ac 单调上升） |
| `low_frequency_dc_scale_consistency` | 通过（1 kHz：1.00098 vs 1.00002，+0.096%，容差 10%） |
| **`highest_frequency_within_20pct_of_analytic`** | **未通过**（400 kHz：FEM 3.3372 vs 孤立板一维 2.3552，**+41.69%**，容差 20%） |

按状态规则：求解完成但后验检查未全部通过 → `UNVERIFIED_LIVE`，`verified_live=false`，`failed_postchecks=["highest_frequency_within_20pct_of_analytic"]`。

## 6. 探索过程记录（真实失败与粗网格探针）

1. **首次 100 kHz 探针（`probe_a2`）求解失败**：AEDT 报错
   `Illegal external terminal 'I_in': An external terminal must border the edge of the problem region and coincides with the surface of a 3D object.`（`I_out` 同）→ `analyze=False`、`is_solved=False`。原因：Region 在 ±X 有 6 mm 偏置，端面位于域内部。修正：±X 偏置设为 0，使端面与 Region 边界重合；随后求解成功。失败消息原文、探针时间与因果说明见 `exploratory_failures.json`（原始临时文件已删，哈希清单见 `session_cleanup_manifest.json`；探索脚本在 `D:\Temp\19863\opencode\maxwell_live_probe\`）。
2. **无皮肤深度网格的粗网格探针（`probe_a4`，100 kHz 单频）**：真实求解 `is_solved=True`、`SolidLoss=7.726201161e-5 W`（R_ac=0.15452 mΩ，R_ac/R_dc=1.1203，−4.16% vs 孤立板解），但网格仅 **306 单元（铜内 44 tets）**，8 个自适应 pass 后 AEDT 报 `Adaptive Passes did not converge` 警告 → 记 `UNVERIFIED_LIVE`，仅作粗网格敏感性证据；比最终收敛网格低估 100 kHz 损耗约 **33.8%**。紧凑记录见 `maxwell_3d_block_eddy_coarse_100khz.json`。

## 7. 原始文件清理

- `raw_cleanup.status = deleted_after_hash_manifest`：临时目录 `D:\Temp\19863\opencode\maxwell_live_20261228_114041_a_final` 已删除；**37 个文件、63,088,586 字节**（`.aedt`、`.aedtresults`、网格/场文件等），每个文件的相对路径、大小与 SHA-256 见 JSON `raw_cleanup.deleted_files`。
- 仓库内未保留任何 `.aedt`、`.aedtresults` 或网格文件。
- 会话级额外清理（探索探针目录 57 文件/656,664 字节、被替代的首轮模型 B 目录 37 文件/130,762,808 字节）见 `session_cleanup_manifest.json`。

## 8. 复现命令

```powershell
python -m planarmag.solvers.maxwell.live_benchmark --model A `
  --workdir D:\Temp\19863\opencode\maxwell_live_<timestamp> `
  --out-prefix maxwell_3d_block_eddy --freqs 1000,10000,100000,400000 --adaptive-freq 400000 `
  --max-passes 12 --percent-error 1.0 --percent-refinement 25 `
  --skin-depth-mm 0.105 --tri-max-mm 1.0 --cleanup
```

（长度 40 mm 控制：附加 `--length-mm 40 --freqs 100000 --adaptive-freq 100000 --out-prefix maxwell_3d_block_length40_control_100khz`；减薄控制：`--thickness-mm 0.1 --freqs 1600000 --adaptive-freq 1600000 --skin-depth-mm 0.052 --skin-layers 1 --out-prefix maxwell_3d_block_thin_control_1p6mhz`。）

## 9. 限制

- 仅研究基准算例；不构成 PCB 绕组、过孔、绝缘、热、工艺或制造验证；硬件 `NOT_RELEASED`。
- 只有总 `SolidLoss` 原始输出；没有导出表面电流密度/场图，偏差机理属于推断。
- 求解器自适应判据收敛但损耗在最后一轮仍变化约 2–3%；未做更细多档网格或二阶形函数对照。
- 一维解析参考为无限宽/无限长薄板解，忽略宽度方向边缘效应和端部效应；有限宽度修正需要二维/三维场分析，不属于本基准的验证结论。
